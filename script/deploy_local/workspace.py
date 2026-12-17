#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Découverte des workspaces ERPLibre d'un hôte, sans registre.

Un workspace est un répertoire qui porte une instance Odoo : un checkout
git d'ERPLibre (run.sh, config.conf) ou un répertoire docker
(docker-compose.yml, .env). La découverte relit chaque fois les VRAIS
fichiers — config.conf, docker-compose.yml, .env, odoo.conf, les vhosts
nginx, les unités systemd — et n'enregistre rien nulle part. Le marqueur
`.erplibre-deploy.json` ne sert qu'à lever une ambiguïté (mode, méthode de
configuration, unité) ; un réglage qu'un vrai fichier porte vient toujours
du fichier.

Toutes les entrées-sorties passent par une `Probe` : par défaut elle lit la
machine locale, `Probe.from_runner` la fait passer par un exécuteur (local
ou SSH), et les tests lui donnent un système de fichiers en mémoire. Le
texte saisi par l'utilisateur (chemin, motif) n'entre jamais dans le texte
d'un script shell : il n'y est qu'un argument positionnel.

Rien ici ne demande de mot de passe : une lecture qui exige root passe par
`sudo -n`, qui échoue au lieu d'interroger le terminal.
"""

from __future__ import annotations

import glob as _glob
import json
import os
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from . import (
    certificate,
    compose,
    dockerhub,
    fail2ban,
    firewall,
    nginx_vhost,
    odoo_conf,
)
from .common import (
    DEFAULT_ODOO_VERSION,
    PORT_ROLES,
    WORKSPACE_MARKER,
    Capture,
    HostFacts,
    Message,
    ValidationError,
    compose_project_name,
    json_safe,
    odoo_major,
    parse_listening_ports,
    parse_marker,
    run_capture,
)

# Les racines cherchées quand l'appelant n'en donne pas, dans cet ordre.
DEFAULT_ROOT_GLOBS = ("~/erplibre*", "~/git/erplibre*")
DEFAULT_ROOT_GLOB = DEFAULT_ROOT_GLOBS[0]
# Un checkout trouvé SEULEMENT par l'un de ces motifs par défaut, et sans
# marqueur de déploiement, est un clone de travail : listé, jamais compté
# ni configuré (voir `managed`).
UNMANAGED_GLOBS = ("~/git/erplibre*",)
NGINX_DIRS = ("/etc/nginx/sites-enabled", "/etc/nginx/conf.d")
UNIT_DIRS = ("/etc/systemd/system", "~/.config/systemd/user")

# Les noms qu'un projet compose donne à son fichier, dans l'ordre où
# `docker compose` les cherche lui-même.
COMPOSE_FILES = (
    "compose.yaml",
    "compose.yml",
    "docker-compose.yml",
    "docker-compose.yaml",
)
LIMIT_KEYS = (
    "limit_memory_soft",
    "limit_memory_hard",
    "limit_time_cpu",
    "limit_time_real",
    "limit_request",
)
# Ce que compose.summarize lit du compose et du .env sans champ dédié dans
# WorkspaceRecord. Aucun n'est un secret : POSTGRES_PASSWORD n'en fait pas
# partie.
COMPOSE_SETTINGS = (
    "image_display",
    "mount_addons",
    "selinux_label",
    "db_image",
    "pip_extra_odoo",
    "pip_extra_erplibre",
    "init_cmd",
    "env_refs",
    "log_driver",
)
MODES = ("docker", "git")
ODOO_DIR_RE = re.compile(r"^odoo\d+\.\d+$")
# Au-delà, un fichier lu n'est plus une configuration : la lecture locale
# s'arrête là plutôt que de charger un journal égaré dans sites-enabled.
MAX_READ = 1024 * 1024

# Le globbing du shell distant : `$p` SANS guillemets, exprès, pour que le
# shell développe le motif ; le motif lui-même n'entre jamais dans le texte
# du script, il n'est que l'argument positionnel qui suit « sh ». Un « ~/ »
# de tête, que la sonde n'a pas pu développer faute de HOME connu, devient
# celui du shell distant. Un répertoire est imprimé par son chemin PHYSIQUE
# (`pwd -P`) : un `~/git` qui est un lien symbolique et une racine donnée
# par son vrai chemin désignent le même workspace, sous la même clé.
GLOB_SCRIPT = (
    'p=$1; case $p in "~/"*) p=$HOME/${p#"~/"};; esac; '
    'for f in $p; do [ -e "$f" ] || continue; '
    'if [ -d "$f" ]; then (CDPATH= cd -- "$f" 2>/dev/null && pwd -P) '
    '|| printf "%s\\n" "$f"; else printf "%s\\n" "$f"; fi; done'
)
# Le chemin physique d'un répertoire ; le chemin n'est qu'un argument.
REALPATH_SCRIPT = 'CDPATH= cd -- "$1" 2>/dev/null && pwd -P'


# --------------------------------------------------------------------------- #
# Sonde
# --------------------------------------------------------------------------- #
def _read_local(path: str) -> Optional[str]:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read(MAX_READ)
    except (OSError, ValueError):
        return None


def _listdir_local(path: str) -> List[str]:
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


class Probe:
    """Toutes les entrées-sorties de la découverte, injectables.

    Chaque primitive est remplaçable au constructeur ; les défauts lisent
    la machine locale. `home` développe le « ~ » des motifs et des
    répertoires d'unités : celui de l'hôte SONDÉ, pas forcément celui du
    processus. `sudo_n` autorise l'essai `sudo -n` d'une lecture refusée
    (un certificat sous /etc/letsencrypt) ; `facts` donne la commande de
    conteneurs et celle de compose, None les laisse inconnues.

    `realpath` rend le chemin physique d'un répertoire : par défaut
    `os.path.realpath` quand la sonde lit la machine locale (ni `isdir`
    ni `glob` injectés), l'identité sinon. `glob_physical` dit que `glob`
    rend déjà des chemins physiques (GLOB_SCRIPT) : la découverte ne les
    repasse alors pas par `realpath`.
    """

    def __init__(
        self,
        capture: Capture = run_capture,
        read_file: Optional[Callable[[str], Optional[str]]] = None,
        listdir: Optional[Callable[[str], List[str]]] = None,
        isdir: Optional[Callable[[str], bool]] = None,
        isfile: Optional[Callable[[str], bool]] = None,
        glob: Optional[Callable[[str], List[str]]] = None,
        home: Optional[str] = None,
        sudo_n: bool = True,
        facts: Optional[HostFacts] = None,
        realpath: Optional[Callable[[str], str]] = None,
        glob_physical: bool = False,
    ):
        if realpath is None:
            local = isdir is None and glob is None
            realpath = os.path.realpath if local else (lambda path: path)
        self._realpath = realpath
        self.glob_physical = glob_physical
        self._capture = capture
        self._read = read_file or _read_local
        self._listdir = listdir or _listdir_local
        self._isdir = isdir or os.path.isdir
        self._isfile = isfile or os.path.isfile
        self._glob = glob or _glob.glob
        if home is None:
            home = (facts.home if facts and facts.home else "") or (
                os.path.expanduser("~")
            )
        self.home = (home.rstrip("/") or "/") if home else None
        self.sudo_n = sudo_n
        self.facts = facts

    def expand(self, path: str) -> str:
        """`path` où un « ~ » de tête devient `self.home` (s'il est connu)."""
        if not self.home:
            return path
        if path == "~":
            return self.home
        if path.startswith("~/"):
            return self.home.rstrip("/") + path[1:]
        return path

    def read(self, path: str) -> Optional[str]:
        """Le texte du fichier, None s'il est absent ou illisible."""
        try:
            return self._read(path)
        except Exception:  # noqa: BLE001 — une sonde ne lève jamais
            return None

    def ls(self, path: str) -> List[str]:
        """Les noms du répertoire (fichiers cachés compris), [] s'il manque."""
        try:
            return list(self._listdir(path) or [])
        except Exception:  # noqa: BLE001
            return []

    def is_dir(self, path: str) -> bool:
        try:
            return bool(self._isdir(path))
        except Exception:  # noqa: BLE001
            return False

    def is_file(self, path: str) -> bool:
        try:
            return bool(self._isfile(path))
        except Exception:  # noqa: BLE001
            return False

    def glob(self, pattern: str) -> List[str]:
        """Les chemins existants qui répondent au motif, triés."""
        try:
            found = self._glob(self.expand(pattern)) or []
        except Exception:  # noqa: BLE001
            return []
        return sorted(set(found))

    def physical(self, path: str) -> str:
        """Le chemin physique de `path` ; `path` normalisé si la résolution
        échoue (répertoire absent, hôte injoignable)."""
        try:
            return _norm(self._realpath(path) or path)
        except Exception:  # noqa: BLE001
            return _norm(path)

    def run(self, argv: List[str], timeout: float = 10) -> Tuple[int, str]:
        """(code, sortie) de `argv` ; ne lève jamais."""
        try:
            return self._capture(argv, timeout=timeout)
        except Exception as err:  # noqa: BLE001
            return 127, str(err)

    def file_mode(self, path: str) -> Optional[int]:
        """Les bits de permission du fichier (0o600…), None si inconnus."""
        rc, out = self.run(["stat", "-c", "%a", "--", path])
        text = (out or "").strip().splitlines()
        if rc != 0 or not text or not re.match(r"^[0-7]{3,4}$", text[-1]):
            return None
        return int(text[-1], 8)

    @classmethod
    def from_runner(cls, runner) -> "Probe":
        """Une sonde dont chaque primitive est un `runner.capture(argv)`.

        Le chemin ou le motif n'est jamais qu'un argument de l'argv : ni
        `cat`, ni `ls`, ni `test` ne le voient dans un texte de shell, et le
        globbing passe par GLOB_SCRIPT. Les faits viennent de
        `runner.facts()` (mis en cache par l'exécuteur), le « ~ » du
        motif est le HOME de l'hôte cible ; inconnu, il reste « ~ » et le
        shell distant le développe.
        """

        def capture(argv, timeout=10):
            return runner.capture(list(argv), timeout=timeout)

        def read_file(path):
            rc, out = capture(["cat", "--", path])
            return out if rc == 0 else None

        def listdir(path):
            rc, out = capture(["ls", "-1A", "--", path])
            if rc != 0:
                return []
            return [line for line in out.splitlines() if line]

        def isdir(path):
            return capture(["test", "-d", path])[0] == 0

        def isfile(path):
            return capture(["test", "-f", path])[0] == 0

        def glob(pattern):
            rc, out = capture(["sh", "-c", GLOB_SCRIPT, "sh", pattern])
            if rc != 0:
                return []
            return [line for line in out.splitlines() if line]

        def realpath(path):
            rc, out = capture(["sh", "-c", REALPATH_SCRIPT, "sh", path])
            lines = [line for line in (out or "").splitlines() if line]
            if rc != 0 or not lines or not lines[-1].startswith("/"):
                return path
            return lines[-1]

        try:
            facts = runner.facts()
        except Exception:  # noqa: BLE001 — sans faits, l'état reste inconnu
            facts = None
        return cls(
            capture=capture,
            read_file=read_file,
            listdir=listdir,
            isdir=isdir,
            isfile=isfile,
            glob=glob,
            home=(facts.home if facts else None) or "",
            facts=facts,
            realpath=realpath,
            glob_physical=True,
        )


# --------------------------------------------------------------------------- #
# Enregistrement
# --------------------------------------------------------------------------- #
def _empty_ports() -> Dict[str, Optional[int]]:
    return {role: None for role in PORT_ROLES}


def _empty_limits() -> Dict[str, Optional[int]]:
    return {key: None for key in LIMIT_KEYS}


def _empty_queue_job() -> Dict[str, object]:
    return {"enabled": False, "channels": None, "host": None, "port": None}


def _empty_live() -> Dict[str, object]:
    return {
        "listening": {},
        "containers": None,
        "service_active": None,
        "service_enabled": None,
    }


@dataclass
class WorkspaceRecord:
    """Ce que la découverte sait d'un workspace, lu dans ses fichiers.

    None veut dire « indéterminé ». Les ports sont ceux de l'HÔTE : publiés
    en docker, d'écoute d'Odoo en git. `warnings` porte des Message non
    traduits ; `to_dict()` rend un dict sérialisable en JSON.
    """

    path: str
    name: str = ""
    mode: str = "unknown"
    mode_source: str = "files"
    # Faux pour un clone de travail sans marqueur trouvé par un seul motif
    # de UNMANAGED_GLOBS : listé, mais exclu de tout ce qui compte ou
    # configure les workspaces (voir `managed`).
    managed: bool = True
    odoo_version: Optional[str] = None
    erplibre_version: Optional[str] = None
    # git : la branche de .git/HEAD ; None en HEAD détachée ou illisible.
    git_branch: Optional[str] = None
    image: Optional[str] = None
    image_tag: Optional[str] = None
    config_method: Optional[str] = None
    config_path: Optional[str] = None
    compose_project: Optional[str] = None
    compose_managed: Optional[bool] = None
    ports: Dict[str, Optional[int]] = field(default_factory=_empty_ports)
    bind: Optional[str] = None
    workers: Optional[int] = None
    max_cron_threads: Optional[int] = None
    limits: Dict[str, Optional[int]] = field(default_factory=_empty_limits)
    queue_job: Dict[str, object] = field(default_factory=_empty_queue_job)
    dbfilter: Optional[str] = None
    list_db: Optional[bool] = None
    proxy_mode: Optional[bool] = None
    db_name: Optional[str] = None
    # `--without-demo` (ou `without_demo` de odoo.conf) posé : un
    # redéploiement le reporte avec `db_name` (plan_deploy)
    without_demo: bool = False
    run_mode: Optional[str] = None
    service: Optional[Dict[str, object]] = None
    # Journal d'Odoo (config.conf, odoo.conf, ou arguments en méthode
    # compose) : d'où la prison fail2ban du workspace lit ses échecs.
    logfile: Optional[str] = None
    log_level: Optional[str] = None
    log_handler: List[str] = field(default_factory=list)
    syslog: Optional[bool] = None
    nginx: List[Dict[str, object]] = field(default_factory=list)
    domains: List[str] = field(default_factory=list)
    certificates: List[Dict[str, object]] = field(default_factory=list)
    ssl_mode: Optional[str] = None
    live: Dict[str, object] = field(default_factory=_empty_live)
    # docker seulement : les choix structurels et les réglages du .env qui
    # ne sont pas des champs ci-dessus (COMPOSE_SETTINGS), pour qu'une
    # reconfiguration les reprenne au lieu de les remettre à leur défaut.
    compose_settings: Dict[str, object] = field(default_factory=dict)
    warnings: List[Message] = field(default_factory=list)

    def __post_init__(self):
        if not self.name:
            self.name = os.path.basename(self.path.rstrip("/")) or self.path

    def warn(self, key: str, **params) -> None:
        """Ajoute un avertissement, sans doublon."""
        message = Message(key, params)
        if message not in self.warnings:
            self.warnings.append(message)

    def declared_ports(self) -> List[int]:
        return [p for p in self.ports.values() if p]

    def to_dict(self) -> dict:
        data = {
            name: getattr(self, name)
            for name in self.__dataclass_fields__
            if name != "warnings"
        }
        data["warnings"] = [m.to_dict() for m in self.warnings]
        return json_safe(data)

    @classmethod
    def from_dict(cls, data: dict) -> "WorkspaceRecord":
        known = set(cls.__dataclass_fields__)
        kwargs = {k: v for k, v in data.items() if k in known}
        kwargs["warnings"] = [
            Message.from_dict(m) for m in data.get("warnings") or []
        ]
        ports = _empty_ports()
        for role, value in (data.get("ports") or {}).items():
            ports[role] = _to_int(value)
        kwargs["ports"] = ports
        kwargs["log_handler"] = [str(h) for h in data.get("log_handler") or []]
        if "managed" in kwargs:
            kwargs["managed"] = kwargs["managed"] is not False
        return cls(**kwargs)


# --------------------------------------------------------------------------- #
# Petits lecteurs
# --------------------------------------------------------------------------- #
def _to_int(value) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _to_bool(value) -> Optional[bool]:
    if value is None or isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return None


def _join(directory: str, name: str) -> str:
    return directory.rstrip("/") + "/" + name


def _norm(path: str) -> str:
    return os.path.normpath(path) if path else path


def _first_line(text: Optional[str]) -> Optional[str]:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return None


def _read_marker(path: str, probe: Probe) -> Optional[dict]:
    text = probe.read(_join(path, WORKSPACE_MARKER))
    return parse_marker(text) if text is not None else None


def _compose_file(path: str, probe: Probe) -> Optional[str]:
    for name in COMPOSE_FILES:
        candidate = _join(path, name)
        if probe.is_file(candidate):
            return candidate
    return None


def _odoo_dirs(path: str, probe: Probe) -> List[str]:
    """Les répertoires odoo<version> qui portent un odoo-bin."""
    return [
        name
        for name in probe.ls(path)
        if ODOO_DIR_RE.match(name)
        and probe.is_file(_join(path, name + "/odoo/odoo-bin"))
    ]


# --------------------------------------------------------------------------- #
# Reconnaissance
# --------------------------------------------------------------------------- #
def _detect(
    path: str, probe: Probe
) -> Tuple[str, str, Optional[dict], Optional[str]]:
    """(mode, source, marqueur, fichier compose) d'un répertoire."""
    marker = _read_marker(path, probe)
    compose_path = None
    if marker and marker.get("mode") in MODES:
        if marker["mode"] == "docker":
            compose_path = _compose_file(path, probe)
        return marker["mode"], "marker", marker, compose_path
    if probe.is_file(_join(path, "run.sh")) and (
        probe.is_file(_join(path, ".odoo-version"))
        or probe.is_file(_join(path, "config.conf"))
        or _odoo_dirs(path, probe)
    ):
        return "git", "files", marker, None
    compose_path = _compose_file(path, probe)
    if compose_path and _compose_is_erplibre(path, compose_path, probe):
        return "docker", "files", marker, compose_path
    return "unknown", "files", marker, compose_path


def _compose_is_erplibre(path: str, compose_path: str, probe: Probe) -> bool:
    """Vrai si le service Odoo du compose tourne une image ERPLibre.

    L'image d'un compose généré est « ${ERPLIBRE_IMAGE} » : elle est
    d'abord interpolée avec le .env du workspace, puis comparée.
    """
    text = probe.read(compose_path)
    if not text:
        return False
    try:
        info = compose.parse_compose(text)
        service = info.odoo_service()
    except Exception:  # noqa: BLE001 — un compose illisible n'est pas le nôtre
        return False
    if service is None or not service.image:
        return False
    env = compose.parse_env(probe.read(_join(path, ".env")) or "")
    try:
        image = compose.substitute(service.image, env)
    except Exception:  # noqa: BLE001
        image = service.image
    return "erplibre" in (image or service.image).lower()


def detect_mode(path: str, probe: Probe) -> Tuple[str, str]:
    """(mode, source) : le marqueur d'abord, puis les fichiers.

    1. marqueur valide → (son mode, "marker") ;
    2. run.sh avec odoo*/odoo/odoo-bin, .odoo-version ou config.conf →
       ("git", "files") ;
    3. un compose dont le service Odoo tourne une image ERPLibre →
       ("docker", "files") ;
    4. sinon ("unknown", "files").
    """
    mode, source, _marker, _compose = _detect(_norm(path), probe)
    return mode, source


def is_workspace(path: str, probe: Probe) -> bool:
    """Vrai si `path` est un répertoire que detect_mode reconnaît."""
    path = _norm(path)
    return probe.is_dir(path) and detect_mode(path, probe)[0] != "unknown"


def default_roots(probe: Probe) -> List[str]:
    """Les répertoires qui répondent aux motifs de DEFAULT_ROOT_GLOBS sur
    l'hôte sondé, motif par motif dans cet ordre, chemins physiques, sans
    doublon."""
    found: List[str] = []
    for pattern in DEFAULT_ROOT_GLOBS:
        for path in _expand_roots([pattern], probe):
            if path not in found and probe.is_dir(path):
                found.append(path)
    return found


def managed(records) -> list:
    """Les enregistrements gérés : ceux que la découverte n'a pas marqués
    `managed=False`. Un objet sans l'attribut (config, ancien record)
    compte pour géré."""
    return [r for r in records or [] if getattr(r, "managed", True)]


# --------------------------------------------------------------------------- #
# Index nginx et systemd
# --------------------------------------------------------------------------- #
def index_nginx(probe: Probe) -> List[nginx_vhost.VhostInfo]:
    """Les vhosts de NGINX_DIRS, lus par nginx_vhost.parse_vhost.

    Un fichier caché, illisible ou que le parseur refuse est sauté ; dans
    conf.d, seuls les « *.conf » comptent, les seuls que nginx inclut. Une
    sauvegarde « .bak-<horodatage> » ou un fichier temporaire « .tmp. » de
    l'écriture n'est pas un vhost du workspace, même là où nginx l'inclut.
    """
    index = []
    for directory in NGINX_DIRS:
        for name in sorted(probe.ls(directory)):
            if name.startswith(".") or ".bak-" in name or ".tmp." in name:
                continue
            if directory.endswith("conf.d") and not name.endswith(".conf"):
                continue
            path = _join(directory, name)
            text = probe.read(path)
            if not text:
                continue
            try:
                index.extend(nginx_vhost.parse_vhost(text, path))
            except Exception:  # noqa: BLE001
                continue
    return index


def _unit_value(text: str, key: str) -> Optional[str]:
    """La première valeur active de `key=` dans la section [Service]."""
    section = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            continue
        if section != "Service" or "=" not in line:
            continue
        name, value = line.split("=", 1)
        if name.strip() == key and value.strip():
            return value.strip()
    return None


def index_units(probe: Probe) -> List[Dict[str, str]]:
    """Les unités « *.service » de UNIT_DIRS et ce qu'elles lancent.

    Chaque entrée : unit, path, working_directory, exec_start, scope
    ("system" ou "user", d'où vient le `--user` de systemctl). Le préfixe
    « - » de WorkingDirectory (répertoire facultatif) est retiré.
    """
    index = []
    for directory in UNIT_DIRS:
        scope = "user" if directory.startswith("~") else "system"
        directory = probe.expand(directory)
        for name in sorted(probe.ls(directory)):
            if not name.endswith(".service") or name.startswith("."):
                continue
            path = _join(directory, name)
            text = probe.read(path)
            if not text:
                continue
            working = _unit_value(text, "WorkingDirectory") or ""
            working = working.lstrip("-").strip()
            index.append(
                {
                    "unit": name,
                    "path": path,
                    "working_directory": _norm(working) if working else "",
                    "exec_start": _unit_value(text, "ExecStart") or "",
                    "scope": scope,
                }
            )
    return index


def unit_for(path: str, units_index: List[Dict]) -> Optional[Dict]:
    """L'unité qui lance ce workspace, None s'il n'y en a pas.

    Elle le lance si son WorkingDirectory est `path`, ou si son ExecStart
    nomme `path`/run.sh comme mot entier (un workspace voisin dont le nom
    prolonge celui-ci ne compte pas).
    """
    path = _norm(path)
    run_sh = re.compile(
        r"(^|[\s'\"=])" + re.escape(path + "/run.sh") + r"($|[\s'\";])"
    )
    for entry in units_index or []:
        if entry.get("working_directory") == path:
            return entry
    for entry in units_index or []:
        if run_sh.search(entry.get("exec_start") or ""):
            return entry
    return None


def match_vhosts(
    ports: Dict[str, Optional[int]], nginx_index
) -> List[nginx_vhost.VhostInfo]:
    """Les vhosts dont un upstream vise le port http ou longpolling HÔTE."""
    wanted = {ports.get("http"), ports.get("longpolling")} - {None}
    return [
        vhost
        for vhost in nginx_index or []
        if wanted.intersection(vhost.upstream_ports or [])
    ]


# --------------------------------------------------------------------------- #
# Certificats
# --------------------------------------------------------------------------- #
def cert_status(cert_path: str, probe: Probe, now=None) -> Dict[str, object]:
    """L'échéance d'un certificat, lue par openssl.

    Une lecture directe d'abord ; refusée (un certificat sous
    /etc/letsencrypt est réservé à root), elle est retentée par `sudo -n`
    si la sonde le permet : jamais d'invite. Un échec rend readable False
    et des échéances None. `now` fixe l'instant de référence (tests).
    """
    status = {
        "path": cert_path,
        "not_after": None,
        "days_left": None,
        "readable": False,
    }
    argv = certificate.expiry_argv(cert_path)
    rc, out = probe.run(argv)
    if rc != 0 and probe.sudo_n:
        rc, out = probe.run(["sudo", "-n"] + argv)
    if rc != 0:
        return status
    not_after = certificate.parse_enddate(out)
    if not_after is None:
        return status
    status["readable"] = True
    status["not_after"] = not_after.isoformat()
    status["days_left"] = certificate.days_left(not_after, now)
    return status


def _infer_ssl_mode(vhosts, probe: Probe) -> Optional[str]:
    """Le mode SSL qu'on lit dans les vhosts d'un workspace.

    Un certificat sous /etc/letsencrypt/live/<nom>/ vient de certbot ; son
    fichier de renouvellement (lisible par tous) dit lequel :
    `authenticator = dns-cloudflare` → certbot_dns, sinon certbot_nginx.
    server.crt sous /etc/ssl/erplibre → internal_ca, fullchain.pem au même
    endroit → selfsigned, tout autre → existing. Aucun vhost TLS → none ;
    aucun vhost → None.
    """
    if not vhosts:
        return None
    tls = [v for v in vhosts if v.tls and v.cert_path]
    if not tls:
        return "none"
    cert = tls[0].cert_path
    live = certificate.LE_LIVE.rstrip("/") + "/"
    if cert.startswith(live):
        name = cert[len(live) :].split("/", 1)[0]
        text = probe.read(_join(certificate.LE_RENEWAL, name + ".conf")) or ""
        found = re.search(r"^\s*authenticator\s*=\s*(\S+)", text, re.M)
        if found and found.group(1) == "dns-cloudflare":
            return "certbot_dns"
        return "certbot_nginx"
    ssl_dir = certificate.SSL_DIR.rstrip("/") + "/"
    if cert.startswith(ssl_dir):
        if cert.endswith("/server.crt"):
            return "internal_ca"
        return "selfsigned"
    return "existing"


# --------------------------------------------------------------------------- #
# État réel
# --------------------------------------------------------------------------- #
def _json_items(text: str) -> List[dict]:
    """Les objets d'une sortie `ps --format json` : tableau ou lignes.

    Les lignes qui ne sont pas du JSON (un avertissement sur stderr,
    fusionné à la sortie) sont ignorées.
    """
    text = (text or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            data = json.loads(text)
            return [item for item in data if isinstance(item, dict)]
        except ValueError:
            pass
    items = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] not in "[{":
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict):
            items.append(data)
        elif isinstance(data, list):
            items.extend(item for item in data if isinstance(item, dict))
    return items


def _labels(value) -> Dict[str, str]:
    """Les étiquettes d'un conteneur : dict (podman) ou « a=b,c=d » (docker)."""
    if isinstance(value, dict):
        return {str(k): str(v) for k, v in value.items()}
    labels = {}
    for part in str(value or "").split(","):
        if "=" in part:
            key, val = part.split("=", 1)
            labels[key.strip()] = val.strip()
    return labels


def parse_containers(text: str) -> List[Dict[str, str]]:
    """[{name, service, state}] lus dans une sortie `ps --format json`.

    docker compose : Name, Service, State ; podman : Names (liste), State,
    Labels["com.docker.compose.service"] ; docker ps : Names (texte) et
    Labels « a=b,c=d ».
    """
    containers = []
    for item in _json_items(text):
        name = item.get("Name") or item.get("Names") or ""
        if isinstance(name, list):
            name = name[0] if name else ""
        labels = _labels(item.get("Labels"))
        service = item.get("Service") or labels.get(
            "com.docker.compose.service", ""
        )
        state = str(item.get("State") or "").lower()
        containers.append(
            {"name": str(name), "service": str(service), "state": state}
        )
    return containers


def _engine_prefix(facts: HostFacts, probe: Probe) -> Optional[List[str]]:
    """Le préfixe d'une commande de conteneurs : sudo -n, DOCKER_HOST.

    None quand le moteur exige sudo et que la sonde ne l'autorise pas.
    """
    prefix = []
    if facts.engine_sudo:
        if not probe.sudo_n:
            return None
        prefix += ["sudo", "-n"]
    if getattr(facts, "docker_host", None):
        prefix += ["env", "DOCKER_HOST=" + facts.docker_host]
    return prefix


def _containers(record: WorkspaceRecord, probe: Probe):
    """Les conteneurs du projet compose, None si l'état est inconnu."""
    facts = probe.facts
    if facts is None or not record.compose_project:
        return None
    prefix = _engine_prefix(facts, probe)
    if prefix is None:
        return None
    project = record.compose_project
    compose_path = _compose_file(record.path, probe) or _join(
        record.path, "docker-compose.yml"
    )
    if facts.compose_cmd:
        argv = prefix + list(facts.compose_cmd)
        argv += ["-f", compose_path, "-p", project]
        rc, out = probe.run(argv + ["ps", "--all", "--format", "json"])
        if rc == 0:
            return parse_containers(out)
    container_cmd = getattr(facts, "container_cmd", None)
    if not container_cmd:
        return None
    found = None
    for label in ("com.docker.compose.project", "io.podman.compose.project"):
        argv = prefix + list(container_cmd)
        argv += ["ps", "-a", "--format", "json"]
        argv += ["--filter", "label=" + label + "=" + project]
        rc, out = probe.run(argv)
        if rc != 0:
            continue
        found = parse_containers(out)
        if found:
            return found
    return found


def _systemctl(service: Dict[str, object]) -> List[str]:
    if service.get("scope") == "user":
        return ["systemctl", "--user"]
    return ["systemctl"]


def live_state(
    record: WorkspaceRecord, probe: Probe, listening: Optional[List[int]]
) -> Dict[str, object]:
    """L'état réel : ports écoutés, conteneurs, service actif.

    `listening` None : `ss -ltnH` est lancé ici ; un échec laisse chaque
    port à None. En docker, le service est actif si un conteneur autre que
    la base tourne ; en git, `systemctl is-active` de l'unité trouvée.
    """
    if listening is None:
        listening = _listening(probe)
    state = _empty_live()
    state["listening"] = {
        role: (None if listening is None else port in listening)
        for role, port in record.ports.items()
        if port
    }
    if record.mode == "docker":
        containers = _containers(record, probe)
        state["containers"] = containers
        if containers is not None:
            state["service_active"] = any(
                c["state"] == "running" and c["service"] != compose.DB_SERVICE
                for c in containers
            )
    elif record.service and record.service.get("unit"):
        unit = str(record.service["unit"])
        base = _systemctl(record.service)
        rc, out = probe.run(base + ["is-active", unit])
        word = _first_line(out)
        if word == "active":
            state["service_active"] = True
        elif word in ("inactive", "failed", "deactivating"):
            state["service_active"] = False
        rc, out = probe.run(base + ["is-enabled", unit])
        word = _first_line(out)
        if word in ("enabled", "enabled-runtime", "static", "alias"):
            state["service_enabled"] = True
        elif word in ("disabled", "masked", "masked-runtime", "indirect"):
            state["service_enabled"] = False
    return state


def _listening(probe: Probe) -> Optional[List[int]]:
    rc, out = probe.run(["ss", "-ltnH"])
    if rc != 0:
        return None
    return parse_listening_ports(out)


# --------------------------------------------------------------------------- #
# Lecture d'un workspace
# --------------------------------------------------------------------------- #
def _apply_conf_summary(record: WorkspaceRecord, summary: dict) -> None:
    """Recopie dans `record` ce qu'odoo_conf.summary a lu (hors ports)."""
    record.workers = _to_int(summary.get("workers"))
    record.max_cron_threads = _to_int(summary.get("max_cron_threads"))
    limits = summary.get("limits") or {}
    record.limits = {key: _to_int(limits.get(key)) for key in LIMIT_KEYS}
    queue_job = _empty_queue_job()
    queue_job.update(summary.get("queue_job") or {})
    queue_job["enabled"] = bool(queue_job.get("enabled"))
    queue_job["port"] = _to_int(queue_job.get("port"))
    record.queue_job = queue_job
    record.dbfilter = summary.get("dbfilter")
    record.list_db = _to_bool(summary.get("list_db"))
    record.proxy_mode = _to_bool(summary.get("proxy_mode"))
    record.db_name = summary.get("db_name") or None
    record.without_demo = _demo_off(summary.get("without_demo"))
    record.logfile = summary.get("logfile") or None
    record.log_level = summary.get("log_level") or None
    record.log_handler = list(summary.get("log_handler") or [])
    record.syslog = _to_bool(summary.get("syslog"))


def _demo_off(value) -> bool:
    """`without_demo` d'Odoo : une liste de modules ou « all » le pose ;
    absent, vide ou « False » le laisse."""
    return str(value or "").strip().lower() not in ("", "false", "0", "none")


def _check_admin_passwd(
    record: WorkspaceRecord, summary: dict, path: str, probe: Probe
) -> None:
    if summary.get("admin_passwd") != "plain":
        return
    mode = probe.file_mode(path)
    if mode is not None and mode & 0o004:
        record.warn(
            "admin_passwd is in plain text in a world-readable file: {path}",
            path=path,
        )


def _read_conf(
    record: WorkspaceRecord, path: str, probe: Probe
) -> Optional[dict]:
    """odoo_conf.summary du fichier `path`, None s'il manque ou échoue."""
    text = probe.read(path)
    if text is None:
        record.warn("Cannot read {path}", path=path)
        return None
    record.config_path = path
    try:
        summary = odoo_conf.summary(
            text, record.odoo_version or DEFAULT_ODOO_VERSION
        )
    except Exception as err:  # noqa: BLE001
        record.warn("Cannot parse {path}: {error}", path=path, error=str(err))
        return None
    _apply_conf_summary(record, summary)
    _check_admin_passwd(record, summary, path, probe)
    return summary


def _git_versions(record: WorkspaceRecord, marker, probe: Probe) -> None:
    path = record.path
    odoo = _first_line(probe.read(_join(path, ".odoo-version")))
    couple = _first_line(probe.read(_join(path, ".erplibre-version")))
    semver = _first_line(probe.read(_join(path, ".erplibre-semver-version")))
    if not odoo and couple:
        # .erplibre-version porte le couple « odoo18.0_python3.12.16 ».
        found = re.match(r"^odoo(\d+\.\d+)", couple)
        odoo = found.group(1) if found else None
    if not odoo:
        dirs = _odoo_dirs(path, probe)
        odoo = dirs[0][len("odoo") :] if len(dirs) == 1 else None
    if not odoo and marker:
        odoo = marker.get("odoo_version")
    record.odoo_version = odoo or None
    record.erplibre_version = semver or couple or None
    record.git_branch = _head_branch(probe.read(_join(path, ".git/HEAD")))


def _head_branch(text: Optional[str]) -> Optional[str]:
    """La branche d'un `.git/HEAD` (« ref: refs/heads/<nom> ») ; None pour
    une HEAD détachée (un sha), un `.git` fichier de worktree ou rien."""
    found = re.match(r"^ref:\s*refs/heads/(\S+)\s*$", _first_line(text) or "")
    return found.group(1) if found else None


def _read_git(
    record: WorkspaceRecord,
    marker: Optional[dict],
    probe: Probe,
    units_index: List[Dict],
) -> None:
    path = record.path
    _git_versions(record, marker, probe)
    conf_path = _join(path, "config.conf")
    summary = None
    if probe.is_file(conf_path):
        summary = _read_conf(record, conf_path, probe)
    else:
        record.warn("config.conf is missing: Odoo uses its default ports")
    ports = _empty_ports()
    if summary:
        for role, value in (summary.get("ports") or {}).items():
            if role in ports and role != "xmlrpcs":
                ports[role] = _to_int(value)
        record.bind = summary.get("http_interface") or None
        major = _major(record.odoo_version)
        if major and major >= 16 and not summary.get("has_gevent_port"):
            record.warn(
                "config.conf has no gevent_port: websocket will not work;"
                " run Ports again"
            )
    ports["http"] = ports["http"] or 8069
    ports["longpolling"] = ports["longpolling"] or 8072
    record.ports = ports

    unit = unit_for(path, units_index)
    if unit:
        record.run_mode = "systemd"
        record.service = {
            "unit": unit["unit"],
            "path": unit["path"],
            "scope": unit.get("scope", "system"),
            "active": None,
            "enabled": None,
        }
    elif (
        marker
        and marker.get("run_mode") == "systemd"
        and marker.get("service")
    ):
        # L'unité nommée par le marqueur n'est pas dans les répertoires
        # indexés (unité d'un autre répertoire de systemd) : son état se
        # demande quand même à systemctl.
        record.run_mode = "systemd"
        record.service = {
            "unit": str(marker["service"]),
            "path": None,
            "scope": "system",
            "active": None,
            "enabled": None,
        }
    else:
        record.run_mode = "foreground"


def _major(version: Optional[str]) -> Optional[int]:
    try:
        return odoo_major(version) if version else None
    except Exception:  # noqa: BLE001
        return None


def _read_docker(
    record: WorkspaceRecord,
    marker: Optional[dict],
    compose_path: Optional[str],
    probe: Probe,
) -> None:
    path = record.path
    record.run_mode = "compose"
    if marker and marker.get("odoo_version"):
        record.odoo_version = str(marker["odoo_version"])
    if not compose_path:
        record.warn("No docker-compose.yml in {path}", path=path)
        return
    env_path = _join(path, ".env")
    env = {}
    if probe.is_file(env_path):
        env_text = probe.read(env_path)
        if env_text is None:
            record.warn("Cannot read {path}", path=env_path)
        else:
            env = compose.parse_env(env_text)
        mode = probe.file_mode(env_path)
        if mode is not None and mode & 0o077:
            record.warn(
                ".env is readable by other users (mode {mode}): chmod 600"
                " {path}",
                mode=format(mode, "o"),
                path=env_path,
            )
    text = probe.read(compose_path)
    if text is None:
        record.warn("Cannot read {path}", path=compose_path)
        return
    try:
        summary = compose.summarize(compose.parse_compose(text), env)
    except Exception as err:  # noqa: BLE001
        record.warn(
            "Cannot parse {path}: {error}", path=compose_path, error=str(err)
        )
        return

    record.image = summary.get("image")
    record.image_tag = summary.get("image_tag")
    record.compose_managed = bool(summary.get("managed"))
    record.compose_project = (
        summary.get("project")
        or (marker or {}).get("compose_project")
        or compose_project_name(record.name)
    )
    record.bind = summary.get("bind")
    record.compose_settings = {
        key: summary.get(key) for key in COMPOSE_SETTINGS if key in summary
    }
    ports = _empty_ports()
    for role, value in (summary.get("ports") or {}).items():
        if role in ports:
            ports[role] = _to_int(value)
    record.ports = ports

    parsed = dockerhub.TAG_RE.match(record.image_tag or "")
    if parsed:
        record.erplibre_version = parsed.group("erplibre")
        if parsed.group("odoo"):
            record.odoo_version = parsed.group("odoo")

    record.config_method = summary.get("config_method") or "compose"
    if record.config_method == "conf":
        _read_conf(record, _join(path, "odoo.conf"), probe)
    else:
        flags = summary.get("flags") or {}
        record.workers = _to_int(summary.get("workers"))
        record.max_cron_threads = _to_int(flags.get("max_cron_threads"))
        record.limits = {key: _to_int(flags.get(key)) for key in LIMIT_KEYS}
        queue_job = _empty_queue_job()
        queue_job.update(summary.get("queue_job") or {})
        queue_job["enabled"] = bool(queue_job.get("enabled"))
        queue_job["port"] = _to_int(queue_job.get("port"))
        record.queue_job = queue_job
        record.dbfilter = summary.get("dbfilter")
        record.list_db = _to_bool(summary.get("list_db"))
        record.proxy_mode = _to_bool(summary.get("proxy_mode"))
        record.db_name = flags.get("database") or flags.get("d") or None
        record.without_demo = _demo_off(flags.get("without_demo"))
        record.logfile = flags.get("logfile") or None
        record.log_level = flags.get("log_level") or None
        record.log_handler = list(summary.get("log_handler") or [])
        record.syslog = True if "syslog" in flags else None

    if not record.compose_managed:
        record.warn(
            "docker-compose.yml was edited by hand: reconfigure only changes"
            " .env"
        )


def _read_web(
    record: WorkspaceRecord, marker, probe: Probe, nginx_index
) -> None:
    """Vhosts, domaines, certificats et mode SSL du workspace."""
    vhosts = match_vhosts(record.ports, nginx_index)
    record.nginx = [v.to_dict() for v in vhosts]
    domains = []
    for vhost in vhosts:
        for name in vhost.server_names or []:
            if name not in domains and name != "_":
                domains.append(name)
    record.domains = domains
    seen = set()
    certificates = []
    for vhost in vhosts:
        if vhost.tls and vhost.cert_path and vhost.cert_path not in seen:
            seen.add(vhost.cert_path)
            certificates.append(cert_status(vhost.cert_path, probe))
    record.certificates = certificates
    marked = (marker or {}).get("ssl_mode")
    record.ssl_mode = marked or _infer_ssl_mode(vhosts, probe)


def _port_warnings(record: WorkspaceRecord) -> None:
    """Un port déclaré que personne n'écoute alors que le service tourne.

    Le port longpolling n'est vérifié qu'avec des workers : en mode
    threadé, Odoo sert /websocket sur le port http et n'ouvre pas l'autre.
    """
    if record.live.get("service_active") is not True:
        return
    listening = record.live.get("listening") or {}
    roles = ["http"]
    if record.workers:
        roles.append("longpolling")
    for role in roles:
        if listening.get(role) is False:
            record.warn(
                "Port {port} ({role}) is declared but nothing listens on it",
                port=record.ports[role],
                role=role,
            )


def _inspect(
    path: str,
    probe: Probe,
    live: bool,
    nginx_index,
    units_index,
    listening: Optional[List[int]],
) -> WorkspaceRecord:
    record = WorkspaceRecord(path=path)
    if not probe.is_dir(path):
        record.warn("Not a directory: {path}", path=path)
        return record
    mode, source, marker, compose_path = _detect(path, probe)
    record.mode = mode
    record.mode_source = source
    if mode == "git":
        _read_git(record, marker, probe, units_index)
    elif mode == "docker":
        if marker and marker.get("config_method") in ("compose", "conf"):
            record.config_method = marker["config_method"]
        _read_docker(record, marker, compose_path, probe)
    else:
        record.warn("Not an ERPLibre workspace: {path}", path=path)
        return record
    _read_web(record, marker, probe, nginx_index)
    if live:
        record.live = live_state(record, probe, listening)
        if record.service is not None:
            record.service["active"] = record.live["service_active"]
            record.service["enabled"] = record.live["service_enabled"]
        _port_warnings(record)
    return record


def inspect(
    path: str,
    probe: Optional[Probe] = None,
    live: bool = True,
    nginx_index: Optional[List] = None,
    units_index: Optional[List[Dict]] = None,
    listening: Optional[List[int]] = None,
) -> WorkspaceRecord:
    """Le WorkspaceRecord d'un répertoire, lu dans ses fichiers.

    Les index nginx et systemd sont construits ici quand l'appelant ne les
    donne pas ; `live` False ne lance aucune sonde d'état (ss, compose ps,
    systemctl). Ne lève pas : une lecture ratée devient un avertissement
    et un répertoire inconnu rend le mode « unknown ».
    """
    probe = probe or Probe()
    path = _norm(probe.expand(path))
    if nginx_index is None:
        nginx_index = index_nginx(probe)
    if units_index is None:
        units_index = index_units(probe)
    try:
        return _inspect(path, probe, live, nginx_index, units_index, listening)
    except Exception as err:  # noqa: BLE001 — un workspace cassé reste listé
        record = WorkspaceRecord(path=path)
        record.warn(
            "Cannot inspect {path}: {error}", path=path, error=str(err)
        )
        return record


# --------------------------------------------------------------------------- #
# Découverte
# --------------------------------------------------------------------------- #
def _expand_roots(roots: List[str], probe: Probe) -> List[str]:
    """Les racines développées : « ~ » de l'hôte sondé, motifs glob, puis
    chemins physiques (GLOB_SCRIPT les rend déjà tels quels)."""
    found = []
    for root in roots:
        root = probe.expand(root)
        if any(ch in root for ch in "*?["):
            matches = probe.glob(root)
            if not probe.glob_physical:
                matches = [probe.physical(m) for m in matches]
            found.extend(matches)
        else:
            found.append(probe.physical(root))
    return found


def _candidates(root: str, probe: Probe, depth: int) -> List[str]:
    """Les workspaces sous `root` : lui-même, sinon ses descendants.

    La descente s'arrête à un workspace (un checkout n'en contient pas
    d'autre à lister) et à `depth` niveaux ; les répertoires cachés
    (.git, .venv…) ne sont jamais parcourus.
    """
    if not probe.is_dir(root):
        return []
    if is_workspace(root, probe):
        return [root]
    found = []
    level = [root]
    for _ in range(max(0, depth)):
        nxt = []
        for directory in level:
            for name in sorted(probe.ls(directory)):
                if name.startswith("."):
                    continue
                child = _join(directory, name)
                if not probe.is_dir(child):
                    continue
                if is_workspace(child, probe):
                    found.append(child)
                else:
                    nxt.append(child)
        level = nxt
    return found


def discover(
    roots: Optional[List[str]] = None,
    probe: Optional[Probe] = None,
    live: bool = True,
    depth: int = 1,
    listening: Optional[List[int]] = None,
    exclude: Iterable[str] = (),
    extra_roots: Iterable[str] = (),
) -> List[WorkspaceRecord]:
    """Les workspaces sous `roots` (défaut : DEFAULT_ROOT_GLOBS), triés.

    Une racine qui est un workspace est lue ; sinon ses enfants jusqu'à
    `depth` niveaux. nginx, systemd et `ss` ne sont sondés qu'une fois
    pour tous. Les avertissements croisés (port, projet, unité ou vhost
    partagé ; plusieurs queue_job sur la même base) s'ajoutent une fois
    tous les enregistrements lus.

    `exclude` : chemins physiques sautés (le checkout qui fait tourner ce
    moteur, sur une cible locale). Un workspace que seuls les motifs de
    UNMANAGED_GLOBS trouvent et qui n'a pas de marqueur sort avec
    `managed=False`, que ces motifs viennent des racines par défaut ou
    soient donnés explicitement (comparés une fois « ~ » développé) :
    répéter les racines par défaut ne fait pas d'un clone de travail une
    cible du pare-feu ni de fail2ban. Toute autre racine explicite (le
    répertoire parent, le chemin du clone lui-même) garde tout ce qu'elle
    trouve géré.

    `extra_roots` s'ajoute aux racines par défaut sans les rendre
    explicites : un clone que seuls les motifs par défaut trouvent reste
    non géré, un chemin qu'une racine ajoutée trouve aussi est géré.
    """
    probe = probe or Probe()
    by_default = roots is None
    patterns = list(DEFAULT_ROOT_GLOBS) if by_default else list(roots)
    implicit = set(patterns) if by_default else set()
    for pattern in extra_roots or ():
        if pattern and pattern not in patterns:
            patterns.append(pattern)
    skipped = {_norm(p) for p in exclude or () if p}
    paths: List[str] = []
    origins: Dict[str, Set[str]] = {}
    for pattern in patterns:
        for root in _expand_roots([pattern], probe):
            if pattern in implicit and not probe.is_dir(root):
                continue
            for path in _candidates(_norm(root), probe, depth):
                path = _norm(path)
                if path in skipped:
                    continue
                origins.setdefault(path, set()).add(pattern)
                if path not in paths:
                    paths.append(path)
    if not paths:
        return []
    nginx_index = index_nginx(probe)
    units_index = index_units(probe)
    if live and listening is None:
        listening = _listening(probe)
    records = [
        inspect(path, probe, live, nginx_index, units_index, listening)
        for path in sorted(paths)
    ]
    unmanaged = {probe.expand(p) for p in UNMANAGED_GLOBS}
    for record in records:
        found = {probe.expand(p) for p in origins.get(record.path) or ()}
        if found and found <= unmanaged:
            marker = _join(record.path, WORKSPACE_MARKER)
            record.managed = probe.is_file(marker)
    cross_warnings(records)
    return records


# --------------------------------------------------------------------------- #
# Vues croisées
# --------------------------------------------------------------------------- #
def collect_ports(
    records: List[WorkspaceRecord], exclude: Optional[str] = None
) -> Dict[int, str]:
    """{port: chemin} de chaque port HÔTE déclaré, qu'il tourne ou non, des
    seuls workspaces gérés (`managed`)."""
    exclude = _norm(exclude) if exclude else None
    ports = {}
    for record in managed(records):
        if _norm(record.path) == exclude:
            continue
        for port in record.declared_ports():
            ports.setdefault(port, record.path)
    return ports


def _names_of(record: WorkspaceRecord) -> Dict[str, List[str]]:
    names = {"project": [], "unit": [], "nginx": []}
    if record.mode == "docker" and record.compose_project:
        names["project"].append(record.compose_project)
    if record.service and record.service.get("unit"):
        names["unit"].append(str(record.service["unit"]))
    for vhost in record.nginx:
        base = vhost.get("base")
        if vhost.get("managed") and base and base not in names["nginx"]:
            names["nginx"].append(base)
    return names


def collect_names(
    records: List[WorkspaceRecord], exclude: Optional[str] = None
) -> Dict[str, Dict[str, str]]:
    """{"project": {nom: chemin}, "unit": {…}, "nginx": {base: chemin}}.

    Ce sont les noms qui doivent rester uniques parmi les workspaces d'un
    hôte : un projet compose (il préfixe les volumes), une unité systemd,
    la base d'un vhost géré (elle nomme son fichier et ses upstreams).
    """
    exclude = _norm(exclude) if exclude else None
    result = {"project": {}, "unit": {}, "nginx": {}}
    for record in records:
        if _norm(record.path) == exclude:
            continue
        for kind, names in _names_of(record).items():
            for name in names:
                result[kind].setdefault(name, record.path)
    return result


_SHARED_KEYS = {
    "project": "Compose project {name} is also used by {path}",
    "unit": "Systemd unit {name} is also used by {path}",
    "nginx": "nginx vhost {name} is also used by {path}",
}


def cross_warnings(records: List[WorkspaceRecord]) -> None:
    """Ajoute à chaque enregistrement ce qu'il partage avec un autre.

    Un port, un projet compose, une unité ou une base de vhost déclarés par
    deux workspaces ; et, en git, un queue_job sans db_name quand un autre
    workspace git a aussi queue_job : chaque jobrunner surveille alors
    toutes les bases du même PostgreSQL.
    """
    for record in records:
        for other in records:
            if other is record:
                continue
            for port in record.declared_ports():
                if port in other.declared_ports():
                    record.warn(
                        "Port {port} is also declared by {path}",
                        port=port,
                        path=other.path,
                    )
            mine = _names_of(record)
            theirs = _names_of(other)
            for kind, key in _SHARED_KEYS.items():
                for name in mine[kind]:
                    if name in theirs[kind]:
                        record.warn(key, name=name, path=other.path)

    git_queue = [
        r for r in records if r.mode == "git" and r.queue_job.get("enabled")
    ]
    if len(git_queue) >= 2:
        for record in git_queue:
            if not record.db_name:
                record.warn(
                    "Several queue_job runners watch the same PostgreSQL:"
                    " set db_name"
                )


# --------------------------------------------------------------------------- #
# Sécurité de l'hôte
# --------------------------------------------------------------------------- #
@dataclass
class HostSecurity:
    """Le pare-feu et fail2ban de l'hôte, lus une fois pour tous les
    workspaces.

    `backend` : l'outil que `detect_backend` choisirait (None quand il
    refuse : deux pare-feu actifs, rien d'installable). `active` : cet
    outil filtre-t-il (None : indéterminé). `alerts` : les ports Odoo
    joignables sans nginx alors que nginx est devant.
    """

    firewall: "firewall.FirewallFacts"
    fail2ban: "fail2ban.Fail2banFacts"
    backend: Optional[str] = None
    active: Optional[bool] = None
    alerts: List[Message] = field(default_factory=list)

    def lines(self) -> List[Message]:
        """L'état du pare-feu, celui de fail2ban, puis les alertes."""
        return (
            firewall.status_lines(self.firewall)
            + fail2ban.status_lines(self.fail2ban)
            + list(self.alerts)
        )

    def to_dict(self) -> dict:
        return json_safe(
            {
                "firewall": self.firewall.to_dict(),
                "fail2ban": self.fail2ban.to_dict(),
                "backend": self.backend,
                "active": self.active,
                "alerts": [m.to_dict() for m in self.alerts],
                "lines": [m.to_dict() for m in self.lines()],
            }
        )


def exposure_alerts(
    records: List[WorkspaceRecord],
    fw: "firewall.FirewallFacts",
    facts: Optional[HostFacts] = None,
) -> List[Message]:
    """Un message par port Odoo exposé d'un workspace derrière nginx.

    Docker publié hors bouclage par un moteur rootful : la publication
    passe à côté du pare-feu, l'alerte vaut quel que soit son état. git, ou
    moteur rootless : une écoute hors bouclage sur un port du workspace
    que nos règles actives ne ferment pas. Chaque message porte `path`,
    pour qu'une vue n'affiche que ceux de son workspace.
    """
    closed = set(firewall.closed_ports(fw))
    alerts: List[Message] = []
    for record in managed(records):
        if record.mode not in MODES or not record.nginx:
            continue
        exposure = firewall.WorkspaceExposure.from_record(record, facts)
        if exposure.mode == "docker" and exposure.bypasses_firewall():
            if not exposure.public():
                continue
            for port in exposure.ports:
                alerts.append(
                    Message(
                        "Odoo port {port} of {path} is published on"
                        " {address} although nginx is in front (the"
                        " container engine bypasses the firewall)",
                        {
                            "port": port,
                            "path": record.path,
                            "address": exposure.bind or "0.0.0.0",
                        },
                    )
                )
            continue
        seen = set()
        for address, port in fw.listen or []:
            if port not in exposure.ports or port in closed:
                continue
            if firewall.is_loopback(address) or (address, port) in seen:
                continue
            seen.add((address, port))
            alerts.append(
                Message(
                    "Odoo port {port} of {path} listens on {address}"
                    " although nginx is in front",
                    {"port": port, "path": record.path, "address": address},
                )
            )
    return alerts


def host_security(
    runner,
    records: List[WorkspaceRecord],
    facts: HostFacts,
    privileged: bool = False,
) -> HostSecurity:
    """Les sondes du pare-feu et de fail2ban, puis les alertes.

    `privileged` lance les sondes sous sudo (menu et CLI qui vont
    configurer) ; sans lui, rien ne demande de mot de passe et ce qui
    exige root reste None.
    """
    fw = firewall.gather(runner, privileged=privileged)
    f2b = fail2ban.gather(runner, privileged=privileged)
    try:
        backend, _notes = firewall.detect_backend(fw, facts, "auto")
    except ValidationError:
        backend = None
    return HostSecurity(
        firewall=fw,
        fail2ban=f2b,
        backend=backend,
        active=firewall.is_active(fw, backend) if backend else None,
        alerts=exposure_alerts(records, fw, facts),
    )
