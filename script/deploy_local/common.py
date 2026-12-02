#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Contrat partagé du moteur de déploiement local.

Tout ce que plusieurs modules du paquet échangent est défini ici, et nulle
part ailleurs : les erreurs, le secret qui ne s'affiche jamais, les ports
d'un workspace, les faits d'un hôte et le marqueur de workspace. Les autres
modules importent d'ici ; ce module n'importe aucun d'eux.

Compatible Python 3.8 : il s'exécute aussi sur un hôte distant, avec le
python3 du système.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

# Le nom pleinement qualifié : podman en `short-name-mode=enforcing` et sans
# terminal refuse un nom court, Docker accepte les deux formes. HUB_REPO est
# le chemin du même dépôt dans l'API de Docker Hub.
DEFAULT_IMAGE_REPO = "docker.io/technolibre/erplibre"
HUB_REPO = "technolibre/erplibre"
DEFAULT_DB_IMAGE = "docker.io/postgis/postgis:18-3.6-alpine"
DEFAULT_ODOO_VERSION = "18.0"
DEFAULT_GIT_URL = "https://github.com/erplibre/erplibre"

# Le marqueur qu'un déploiement écrit à la racine du workspace. La découverte
# s'en sert pour lever une ambiguïté (un checkout git qui porte aussi un
# docker-compose.yml) ; elle ne s'y fie jamais pour un réglage qu'un vrai
# fichier de configuration porte.
WORKSPACE_MARKER = ".erplibre-deploy.json"

# Ce qu'affiche un secret, partout où il serait sinon imprimé.
REDACTED = "********"

# Un secret plus court n'est pas cherché dans un texte à masquer : « a » ou
# « 1 » remplacerait la moitié d'un journal sans rien protéger.
REDACT_MIN_LEN = 4

PORT_ROLES = ("http", "longpolling", "xmlrpcs")


# --------------------------------------------------------------------------- #
# Erreurs et messages
# --------------------------------------------------------------------------- #
class DeployLocalError(Exception):
    """Erreur du moteur, porteuse d'une clé de message et de ses paramètres.

    `key` est une phrase anglaise avec des champs `{nom}` : c'est aussi la
    clé i18n que le menu traduit (`t(err.key).format(**err.params)`). `str()`
    rend la phrase anglaise remplie, pour un journal ou une sortie --json.
    """

    def __init__(self, key: str, **params):
        self.key = key
        self.params = params
        super().__init__(self.render())

    def render(self, translate: Callable[[str], str] = None) -> str:
        """La phrase, traduite par `translate` quand il est fourni.

        Un champ manquant ne lève pas : la clé brute vaut mieux qu'une trace
        au milieu d'un message d'erreur.
        """
        text = translate(self.key) if translate else self.key
        try:
            return text.format(**self.params)
        except (KeyError, IndexError, ValueError):
            return text

    def to_dict(self) -> dict:
        return {
            "error": type(self).__name__,
            "key": self.key,
            "params": {k: str(v) for k, v in self.params.items()},
            "message": self.render(),
        }


class ValidationError(DeployLocalError):
    """Une saisie refusée : port, domaine, taille, combinaison d'options."""


class MissingDependency(DeployLocalError):
    """Un module ou une commande facultatif manque ; `hint` dit l'installer."""


class ProbeError(DeployLocalError):
    """Une sonde n'a pas pu lire ce qu'elle cherchait."""


class StepFailed(DeployLocalError):
    """Une étape d'un plan a rendu un code non nul."""


@dataclass
class Message:
    """Un message affichable, non traduit : clé anglaise et paramètres.

    Les avertissements d'un plan et les notes d'un calcul de workers en sont
    faits, pour que le menu les traduise comme les erreurs.
    """

    key: str
    params: Dict[str, object] = field(default_factory=dict)

    def render(self, translate: Callable[[str], str] = None) -> str:
        text = translate(self.key) if translate else self.key
        try:
            return text.format(**self.params)
        except (KeyError, IndexError, ValueError):
            return text

    def to_dict(self) -> dict:
        return {"key": self.key, "params": dict(self.params)}

    @classmethod
    def from_dict(cls, data: dict) -> "Message":
        return cls(data["key"], dict(data.get("params") or {}))


# --------------------------------------------------------------------------- #
# Secrets
# --------------------------------------------------------------------------- #
class Secret:
    """Une valeur qui ne s'imprime jamais.

    Ce n'est PAS une sous-classe de str : `json.dumps`, une concaténation ou
    un f-string qui l'atteindraient par mégarde lèvent ou rendent REDACTED,
    au lieu de recopier la valeur. Seul `reveal()` la donne, et chaque appel
    se repère à la lecture du code.
    """

    __slots__ = ("_value", "label")

    def __init__(self, value: str, label: str = "secret"):
        if isinstance(value, Secret):
            value = value.reveal()
        self._value = "" if value is None else str(value)
        self.label = label

    def reveal(self) -> str:
        return self._value

    def __str__(self) -> str:
        return REDACTED

    def __repr__(self) -> str:
        return f"Secret({self.label!r})"

    def __format__(self, spec) -> str:
        return REDACTED

    def __bool__(self) -> bool:
        return bool(self._value)

    def __eq__(self, other) -> bool:
        return isinstance(other, Secret) and other._value == self._value

    __hash__ = None

    def to_ref(self) -> dict:
        """Ce qu'une sérialisation écrit à la place de la valeur."""
        return {"secret": self.label}


def redact(text: str, secrets) -> str:
    """`text` où chaque valeur de `secrets` est remplacée par REDACTED.

    `secrets` mêle des Secret et des chaînes. Les plus longues passent
    d'abord : un secret qui en contient un autre est masqué entier.
    """
    if not text:
        return text
    values = []
    for item in secrets or ():
        value = item.reveal() if isinstance(item, Secret) else item
        if value and len(value) >= REDACT_MIN_LEN:
            values.append(value)
    for value in sorted(set(values), key=len, reverse=True):
        text = text.replace(value, REDACTED)
    return text


def json_safe(obj):
    """`obj` rendu sérialisable en JSON, chaque Secret remplacé par sa ref.

    Les dataclasses passent par `to_dict()` quand elles en ont un, sinon par
    leurs champs.
    """
    if isinstance(obj, Secret):
        return obj.to_ref()
    if hasattr(obj, "to_dict") and callable(obj.to_dict):
        return json_safe(obj.to_dict())
    if hasattr(obj, "__dataclass_fields__"):
        return json_safe(
            {k: getattr(obj, k) for k in obj.__dataclass_fields__}
        )
    if isinstance(obj, dict):
        return {str(k): json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [json_safe(v) for v in obj]
    return obj


# --------------------------------------------------------------------------- #
# Lancement de commandes de sonde
# --------------------------------------------------------------------------- #
Capture = Callable[..., Tuple[int, str]]


def run_capture(
    argv: List[str],
    timeout: Optional[float] = 10,
    input: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    cwd: Optional[str] = None,
) -> Tuple[int, str]:
    """Lance `argv` et rend (code, stdout+stderr). Ne lève jamais.

    Un binaire absent rend 127, un délai dépassé 124 : la forme des codes
    de `timeout(1)` et du shell, que l'appelant traite comme un refus.
    `env` s'ajoute à l'environnement courant au lieu de le remplacer.
    """
    full_env = None
    if env:
        full_env = dict(os.environ)
        full_env.update(env)
    try:
        done = subprocess.run(
            argv,
            input=input,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            env=full_env,
            cwd=cwd,
        )
        return done.returncode, done.stdout or ""
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except OSError as err:
        return 127, str(err)


# --------------------------------------------------------------------------- #
# Ports
# --------------------------------------------------------------------------- #
@dataclass
class Ports:
    """Les ports d'un workspace, côté HÔTE.

    En Docker, ce sont les ports publiés ; les ports internes du conteneur
    restent 8069/8072 et ne changent jamais. En git clone, ce sont les ports
    d'écoute d'Odoo lui-même. `xmlrpcs` vaut None par défaut : Odoo 12 à 18
    n'a aucune option xmlrpcs, 8071 n'est que l'EXPOSE de l'image officielle.
    Le rôle reste pour lire un ancien compose qui le publie.
    """

    http: int = 8069
    longpolling: int = 8072
    xmlrpcs: Optional[int] = None

    def as_dict(self) -> Dict[str, Optional[int]]:
        return {role: getattr(self, role) for role in PORT_ROLES}

    def values(self) -> List[int]:
        return [p for p in self.as_dict().values() if p]

    def to_dict(self) -> dict:
        return self.as_dict()

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "Ports":
        data = data or {}
        kwargs = {}
        for role in PORT_ROLES:
            if role in data:
                value = data[role]
                kwargs[role] = None if value in (None, "") else int(value)
        return cls(**kwargs)

    def validate(self) -> "Ports":
        """Rend self si chaque port est valide et distinct, sinon lève."""
        seen = {}
        for role, port in self.as_dict().items():
            if port is None and role == "xmlrpcs":
                continue
            if not is_valid_port(port):
                raise ValidationError(
                    "Invalid port for {role}: {port}", role=role, port=port
                )
            if port in seen:
                raise ValidationError(
                    "Port {port} is used twice ({first} and {second})",
                    port=port,
                    first=seen[port],
                    second=role,
                )
            seen[port] = role
        return self


def is_valid_port(value) -> bool:
    """Un entier de 1 à 65535 (une chaîne de chiffres est acceptée)."""
    try:
        port = int(value)
    except (TypeError, ValueError):
        return False
    if isinstance(value, float) and value != port:
        return False
    return 1 <= port <= 65535


def parse_listening_ports(ss_output: str) -> List[int]:
    """Les ports TCP en écoute, triés, lus dans la sortie de `ss -ltnH`.

    La 4e colonne est l'adresse locale : « 0.0.0.0:8069 », « [::]:8072 »,
    « 127.0.0.1%lo:53 » ou « *:80 ». Le port suit le dernier deux-points.
    Une ligne d'en-tête ou mal formée est ignorée.
    """
    ports = set()
    for line in (ss_output or "").splitlines():
        cols = line.split()
        if len(cols) < 4:
            continue
        local = cols[3]
        if ":" not in local:
            continue
        tail = local.rsplit(":", 1)[1]
        if tail.isdigit():
            ports.add(int(tail))
    return sorted(ports)


# --------------------------------------------------------------------------- #
# Noms
# --------------------------------------------------------------------------- #
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")


def is_valid_domain(name: str, allow_wildcard: bool = True) -> bool:
    """Un nom DNS d'au moins deux étiquettes, en minuscules.

    `*.` n'est accepté qu'en tête et seulement si `allow_wildcard` : c'est la
    seule forme qu'un certificat et un server_name nginx comprennent tous
    deux. Une adresse IP n'est pas un domaine.
    """
    if not name or len(name) > 253 or name != name.strip():
        return False
    name = name.lower().rstrip(".")
    if name.startswith("*."):
        if not allow_wildcard:
            return False
        name = name[2:]
    labels = name.split(".")
    if len(labels) < 2:
        return False
    if all(label.isdigit() for label in labels):
        return False
    return all(_LABEL.match(label) for label in labels)


def is_wildcard(name: str) -> bool:
    return bool(name) and name.startswith("*.")


def base_domain(name: str) -> str:
    """Le domaine sans son « *. » de tête : « *.example.test » → example.test."""
    return name[2:] if is_wildcard(name) else name


def slug(name: str) -> str:
    """Identifiant sûr pour un nom d'unité, d'upstream ou de fichier.

    Minuscules, chiffres et « _ » seulement ; « *. » de tête retiré ; jamais
    vide (« workspace » par défaut).
    """
    text = base_domain((name or "").strip().lower())
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text or "workspace"


def odoo_major(version) -> int:
    """« 18.0 » → 18. Lève ValidationError sur une version illisible."""
    match = re.match(r"^\s*(\d+)", str(version or ""))
    if not match:
        raise ValidationError(
            "Invalid Odoo version: {version}", version=version
        )
    return int(match.group(1))


def strip_registry(image: str) -> str:
    """`image` sans « docker.io/ » ni « docker.io/library/ » de tête.

    Sert à l'affichage et aux comparaisons : `docker.io/postgis/postgis:18`
    et `postgis/postgis:18` désignent la même image.
    """
    image = image or ""
    for prefix in ("docker.io/library/", "docker.io/"):
        if image.startswith(prefix):
            return image[len(prefix) :]
    return image


def compose_project_name(name: str) -> str:
    """Le nom de projet que compose dérive d'un nom de répertoire.

    La normalisation de compose lui-même (minuscules, `[a-z0-9_-]` gardés,
    le reste retiré), et non `slug` : la découverte retrouve ainsi le projet
    d'un compose lancé à la main depuis ce répertoire.
    """
    text = re.sub(r"[^a-z0-9_-]", "", (name or "").lower())
    return text or "workspace"


def pop_env_secret(
    name: str, environ: Optional[dict] = None, label: Optional[str] = None
) -> Optional[Secret]:
    """La variable `name` retirée de `environ` (os.environ par défaut).

    Rend un Secret, ou None si la variable est absente ou vide. La retirer
    empêche un processus enfant de l'hériter et un journal de l'afficher.
    """
    env = os.environ if environ is None else environ
    value = env.pop(name, None)
    if not value:
        return None
    return Secret(value, label=label or name)


# --------------------------------------------------------------------------- #
# Validateurs de saisie
# --------------------------------------------------------------------------- #
# Chacun rend la valeur normalisée ou lève ValidationError. Ils gardent tout
# texte libre avant qu'il n'atteigne un fichier, un argv ou un shell ; un
# constructeur de plan les rappelle même quand un menu a déjà posé la
# question.
_WORKSPACE_PATH = re.compile(r"^[A-Za-z0-9._/@+-]+$")
_ABS_PATH_FORBIDDEN = re.compile(r"[\s;{}\"'#\\$`\x00]")
_UNIT_NAME = re.compile(r"^[A-Za-z0-9_.@-]+$")
_USER_NAME = re.compile(r"^[a-z_][a-z0-9_-]*\$?$")
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SIZE = re.compile(r"^\d+[kKmMgG]?$")
_SSH_HOST = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]*$")
_SSH_HOST_V6 = re.compile(r"^\[[0-9A-Fa-f:.]+\]$")
_SSH_USER = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _fullmatch(pattern, value) -> bool:
    # `$` d'une regex accepte un « \n » final : fullmatch le refuse.
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def check_workspace_path(path) -> str:
    """Un chemin absolu, normalisé, fait de caractères sûrs pour un shell.

    Refuse `~`, une composante `..` et la racine elle-même.
    """
    error = ValidationError("Invalid workspace path: {path}", path=path)
    if not isinstance(path, str) or not path.startswith("/"):
        raise error
    if "~" in path or ".." in path.split("/"):
        raise error
    norm = os.path.normpath(path)
    if norm.startswith("//"):
        norm = "/" + norm.lstrip("/")
    if norm == "/" or not _fullmatch(_WORKSPACE_PATH, norm):
        raise error
    return norm


def check_abs_path(path) -> str:
    """Un chemin absolu sûr dans une directive nginx, un .ini ou un argv.

    Ni blanc, ni `;{}"'#\\$` ni accent grave, ni NUL, CR ou LF.
    """
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or _ABS_PATH_FORBIDDEN.search(path)
    ):
        raise ValidationError("Invalid path: {path}", path=path)
    return path


def check_unit_name(name) -> str:
    """Un nom d'unité systemd : `[A-Za-z0-9_.@-]`, 100 caractères au plus."""
    if (
        not _fullmatch(_UNIT_NAME, name)
        or len(name) > 100
        or name.startswith("-")
    ):
        raise ValidationError("Invalid unit name: {name}", name=name)
    return name


def check_user_name(name) -> str:
    """Un nom de compte POSIX, 32 caractères au plus."""
    if not _fullmatch(_USER_NAME, name) or len(name) > 32:
        raise ValidationError("Invalid user name: {name}", name=name)
    return name


def check_identifier(name) -> str:
    """Un identifiant : nom de variable d'environnement, titre KeePass."""
    if not _fullmatch(_IDENTIFIER, name):
        raise ValidationError("Invalid identifier: {name}", name=name)
    return name


def check_size(size) -> str:
    """Une taille nginx : chiffres et une unité k, m ou g facultative."""
    size = str(size) if isinstance(size, int) else size
    if not _fullmatch(_SIZE, size):
        raise ValidationError("Invalid size: {value}", value=size)
    return size


def check_ip(value, version: Optional[int] = None) -> str:
    """Une adresse IP, rendue sous sa forme canonique.

    `version` (4 ou 6), quand il est donné, impose la famille.
    """
    try:
        ip = ipaddress.ip_address(str(value).strip())
    except ValueError:
        raise ValidationError(
            "Invalid IP address: {value}", value=value
        ) from None
    if version and ip.version != int(version):
        raise ValidationError("Invalid IP address: {value}", value=value)
    return str(ip)


def check_line_value(value) -> str:
    """Une valeur tenue sur une ligne : ni CR, ni LF, ni NUL.

    Garde les valeurs d'un odoo.conf, d'un .env, d'un dbfilter ou d'une
    ligne pip, où un saut de ligne ajouterait une clé.
    """
    if value is None:
        raise ValidationError("A value cannot be empty")
    text = str(value)
    if any(c in text for c in "\r\n\x00"):
        # La valeur n'est pas recopiée : elle peut porter un secret.
        raise ValidationError("A value cannot contain a line break")
    return text


def check_ssh_host(host) -> str:
    """Un hôte SSH : nom, IPv4, IPv6 nue ou entre crochets.

    Jamais de « - » de tête, que ssh lirait comme une option.
    """
    if _fullmatch(_SSH_HOST, host) or _fullmatch(_SSH_HOST_V6, host):
        return host
    raise ValidationError("Invalid SSH host: {host}", host=host)


def check_ssh_user(user) -> str:
    if not _fullmatch(_SSH_USER, user):
        raise ValidationError("Invalid SSH user: {user}", user=user)
    return user


def check_email(email) -> str:
    """Une adresse de courriel, sans « , » ni « ; » qui en ajouteraient."""
    if not _fullmatch(_EMAIL, email) or "," in email or ";" in email:
        raise ValidationError("Invalid email: {email}", email=email)
    return email


# --------------------------------------------------------------------------- #
# Marqueur de workspace
# --------------------------------------------------------------------------- #
MARKER_FIELDS = (
    "mode",
    "config_method",
    "compose_project",
    "run_mode",
    "service",
    "odoo_version",
    "domains",
    "ssl_mode",
    "cert_name",
)


def marker_content(**fields_) -> str:
    """Le texte JSON du marqueur. Refuse un champ inconnu ou un Secret.

    Le marqueur est lisible par tous (0644) : rien n'y entre qui ne figure
    pas dans MARKER_FIELDS.
    """
    unknown = sorted(set(fields_) - set(MARKER_FIELDS))
    if unknown:
        raise ValidationError(
            "Unknown workspace marker field: {name}", name=", ".join(unknown)
        )
    for value in fields_.values():
        if isinstance(value, Secret):
            raise ValidationError("A secret cannot go into the marker")
    data = {"schema": 1}
    data.update({k: v for k, v in fields_.items() if v is not None})
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def parse_marker(text: str) -> Optional[dict]:
    """Le marqueur lu, ou None s'il est illisible ou d'un autre schéma."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("schema") != 1:
        return None
    return {k: data[k] for k in MARKER_FIELDS if k in data}


# --------------------------------------------------------------------------- #
# Faits d'un hôte
# --------------------------------------------------------------------------- #
FACT_COMMANDS = (
    "docker",
    "podman",
    "nginx",
    "certbot",
    "systemctl",
    "journalctl",
    "openssl",
    "git",
    "make",
    "ss",
    "curl",
    "snap",
)

# `uname -m` → le nom d'architecture des manifestes d'image.
ARCH_ALIASES = {"x86_64": "amd64", "aarch64": "arm64"}


@dataclass
class HostFacts:
    """Ce qu'on sait de l'hôte cible, local ou distant.

    Rempli par `parse_facts` à partir de la sortie de FACTS_SCRIPT ; un
    champ que la sonde n'a pas rempli garde sa valeur par défaut : None
    signifie « indéterminé », jamais « non ».

    `container_runtime` est docker si `docker info` répond (socket système
    ou rootless), sinon podman si `podman info` répond, sinon le binaire
    présent. `container_cmd` et `compose_cmd` sont ceux de ce runtime.
    `docker_without_sudo` dit que CE runtime répond sans sudo. `docker_host`
    n'est rempli que pour un Docker rootless dont seul le socket de
    l'utilisateur répond.
    """

    target: str = "local"
    user: str = ""
    group: Optional[str] = None
    home: str = ""
    uid: Optional[int] = None
    cpu_count: int = 1
    ram_mb: int = 0
    arch: Optional[str] = None
    os_id: str = ""
    os_like: List[str] = field(default_factory=list)
    os_version: str = ""
    python3: Optional[str] = None
    ipv6: Optional[bool] = None
    selinux: Optional[str] = None
    listening: List[int] = field(default_factory=list)
    commands: Dict[str, bool] = field(default_factory=dict)
    container_runtime: Optional[str] = None
    container_cmd: Optional[List[str]] = None
    docker_without_sudo: Optional[bool] = None
    rootless: Optional[bool] = None
    docker_host: Optional[str] = None
    compose_cmd: Optional[List[str]] = None
    sudo_nopasswd: Optional[bool] = None
    postgresql_unit: Optional[bool] = None
    nginx_version: Optional[str] = None
    nginx_layout: Optional[str] = None
    nginx_includes: List[str] = field(default_factory=list)
    certbot_path: Optional[str] = None
    certbot_version: Optional[str] = None
    certbot_plugins: List[str] = field(default_factory=list)
    certbot_timer: Optional[str] = None

    @property
    def is_root(self) -> bool:
        return self.uid == 0

    @property
    def engine_sudo(self) -> bool:
        """Le moteur de conteneurs se lance-t-il sous sudo ?

        Seul un Docker système qui ne répond pas sans sudo y a droit. Un
        podman ou un Docker rootless n'y passe jamais : le stockage de root
        est un autre magasin d'images et de conteneurs.
        """
        return (
            self.container_runtime == "docker"
            and not self.rootless
            and self.docker_without_sudo is not True
        )

    def has(self, command: str) -> bool:
        return bool(self.commands.get(command))

    def to_dict(self) -> dict:
        data = asdict(self)
        data["is_root"] = self.is_root
        data["engine_sudo"] = self.engine_sudo
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "HostFacts":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in known})


# Un script POSIX, une ligne « clé=valeur » par fait ; une clé répétée
# (nginx_include, listen, certbot_plugin) forme une liste. Un seul
# aller-retour suffit ainsi à décrire un hôte distant, sans rien y
# installer : ni python, ni le dépôt. Il part sur stdin (`sh -s`), jamais
# en argument. Chaque sonde est bornée par `timeout` quand il existe, et
# aucune ne demande de mot de passe (sudo -n). Le PATH reçoit les
# répertoires sbin et /snap/bin : nginx vit dans /usr/sbin, absent du PATH
# d'un utilisateur ordinaire comme de celui d'une session ssh non
# interactive, et `command -v nginx` l'y dirait absent alors qu'il tourne.
FACTS_SCRIPT = r"""
PATH="$PATH:/usr/local/sbin:/usr/sbin:/sbin:/snap/bin"; export PATH
t() { if command -v timeout >/dev/null 2>&1; then timeout 5 "$@"; else "$@"; fi; }
t10() { if command -v timeout >/dev/null 2>&1; then timeout 10 "$@"; else "$@"; fi; }
has() { command -v "$1" >/dev/null 2>&1; }
echo "user=$(id -un 2>/dev/null)"
echo "group=$(id -gn 2>/dev/null)"
echo "uid=$(id -u 2>/dev/null)"
echo "home=$HOME"
echo "cpu=$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null)"
echo "mem_kb=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo 2>/dev/null)"
echo "arch=$(uname -m 2>/dev/null)"
if [ -r /etc/os-release ]; then
  ( . /etc/os-release
    echo "os_id=$ID"; echo "os_like=$ID_LIKE"; echo "os_version=$VERSION_ID" )
fi
echo "python3=$(python3 -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null)"
if [ -s /proc/net/if_inet6 ]; then echo "ipv6=1"; else echo "ipv6=0"; fi
if has getenforce; then echo "selinux=$(getenforce 2>/dev/null)"; fi
for c in docker podman nginx certbot systemctl journalctl openssl git make ss curl snap; do
  if has "$c"; then echo "cmd_$c=1"; else echo "cmd_$c=0"; fi
done
if has ss; then
  ss -ltnH 2>/dev/null | awk '{print "listen=" $4}'
fi
docker_sys=0; docker_rl=0; podman_ok=0; runtime=
rl_sock=
if [ -n "$XDG_RUNTIME_DIR" ]; then rl_sock="$XDG_RUNTIME_DIR/docker.sock"; fi
if has docker; then
  if t docker info >/dev/null 2>&1; then docker_sys=1; fi
  if [ -n "$rl_sock" ] && [ -S "$rl_sock" ]; then
    if t env DOCKER_HOST="unix://$rl_sock" docker info >/dev/null 2>&1; then docker_rl=1; fi
  fi
fi
if [ "$docker_sys" = 1 ] || [ "$docker_rl" = 1 ]; then runtime=docker
elif has podman && t podman info >/dev/null 2>&1; then runtime=podman; podman_ok=1
elif has docker; then runtime=docker
elif has podman; then runtime=podman
fi
case "$runtime" in
  docker)
    echo "runtime=docker"
    if [ "$docker_sys" = 1 ] || [ "$docker_rl" = 1 ]; then echo "docker_ok=1"; else echo "docker_ok=0"; fi
    if [ "$docker_sys" = 0 ] && [ "$docker_rl" = 1 ]; then
      echo "rootless=1"; echo "docker_host=unix://$rl_sock"
    elif [ "$docker_sys" = 1 ]; then
      if t docker info --format '{{.SecurityOptions}}' 2>/dev/null | grep -q rootless; then echo "rootless=1"; else echo "rootless=0"; fi
    fi
    if docker compose version >/dev/null 2>&1; then echo "compose=docker compose"
    elif has docker-compose; then echo "compose=docker-compose"
    fi ;;
  podman)
    echo "runtime=podman"; echo "docker_ok=$podman_ok"
    if [ "$(id -u 2>/dev/null)" = 0 ]; then echo "rootless=0"; else echo "rootless=1"; fi
    if t podman compose version >/dev/null 2>&1; then echo "compose=podman compose"
    elif has podman-compose; then echo "compose=podman-compose"
    fi ;;
esac
if sudo -n true >/dev/null 2>&1; then echo "sudo_nopasswd=1"; else echo "sudo_nopasswd=0"; fi
if has systemctl; then
  if [ -n "$(systemctl list-unit-files 'postgresql*.service' --no-legend 2>/dev/null)" ]; then
    echo "postgresql_unit=1"; else echo "postgresql_unit=0"; fi
fi
if has nginx; then
  echo "nginx_version=$(nginx -v 2>&1 | sed -n 's|.*nginx/\([0-9][0-9.]*\).*|\1|p')"
fi
if [ -d /etc/nginx/sites-enabled ]; then echo "nginx_layout=debian"
elif [ -d /etc/nginx/conf.d ]; then echo "nginx_layout=confd"
fi
if [ -r /etc/nginx/nginx.conf ]; then
  sed -n 's/^[[:space:]]*include[[:space:]]\{1,\}\([^;]*\);.*/nginx_include=\1/p' /etc/nginx/nginx.conf
fi
plugins=
if has certbot; then
  echo "certbot_path=$(command -v certbot)"
  echo "certbot_version=$(t certbot --version 2>&1 | awk '/^certbot / {print $2; exit}')"
  d=$(mktemp -d 2>/dev/null)
  if [ -n "$d" ]; then
    plugins=$(t10 certbot plugins --text --config-dir "$d/c" --work-dir "$d/w" --logs-dir "$d/l" 2>/dev/null | sed -n 's/^\* \([a-z0-9-]\{1,\}\)$/certbot_plugin=\1/p')
    rm -rf "$d"
  fi
fi
if [ -n "$plugins" ]; then
  echo "$plugins"
else
  python3 -c 'import certbot_nginx' >/dev/null 2>&1 && echo "certbot_plugin=nginx"
  python3 -c 'import certbot_dns_cloudflare' >/dev/null 2>&1 && echo "certbot_plugin=dns-cloudflare"
  if [ -x /snap/bin/certbot ]; then
    echo "certbot_plugin=nginx"
    snap list 2>/dev/null | grep -q '^certbot-dns-cloudflare ' && echo "certbot_plugin=dns-cloudflare"
  fi
fi
timer=
if has systemctl; then
  for u in certbot.timer certbot-renew.timer snap.certbot.renew.timer; do
    if systemctl is-enabled "$u" >/dev/null 2>&1 || systemctl is-active "$u" >/dev/null 2>&1; then
      timer="$u"; break
    fi
  done
fi
if [ -z "$timer" ] && [ -e /etc/cron.d/certbot ]; then timer=cron; fi
if [ -n "$timer" ]; then echo "certbot_timer=$timer"; fi
true
"""


def _int(value, default=None):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _flag(single: dict, key: str) -> Optional[bool]:
    """« 1 » → True, toute autre valeur → False, clé absente → None."""
    if key not in single:
        return None
    return single[key] == "1"


def parse_facts(text: str, target: str = "local") -> HostFacts:
    """HostFacts lus dans la sortie de FACTS_SCRIPT. Ne lève jamais."""
    single = {}
    multi = {"listen": [], "nginx_include": [], "certbot_plugin": []}
    for line in (text or "").splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key in multi:
            if value:
                multi[key].append(value)
        else:
            single[key] = value

    facts = HostFacts(target=target)
    facts.user = single.get("user", "")
    facts.group = single.get("group") or None
    facts.home = single.get("home", "")
    facts.uid = _int(single.get("uid"))
    facts.cpu_count = max(1, _int(single.get("cpu"), 1) or 1)
    facts.ram_mb = (_int(single.get("mem_kb"), 0) or 0) // 1024
    arch = single.get("arch") or None
    facts.arch = ARCH_ALIASES.get(arch, arch)
    facts.os_id = single.get("os_id", "")
    facts.os_like = single.get("os_like", "").split()
    facts.os_version = single.get("os_version", "")
    facts.python3 = single.get("python3") or None
    facts.ipv6 = _flag(single, "ipv6")
    facts.selinux = (single.get("selinux") or "").lower() or None
    facts.commands = {
        name: single.get(f"cmd_{name}") == "1" for name in FACT_COMMANDS
    }
    facts.listening = parse_listening_ports(
        "\n".join(f"x x x {addr}" for addr in multi["listen"])
    )
    runtime = single.get("runtime") or None
    if runtime not in ("docker", "podman"):
        runtime = None
    if runtime is None and "docker_ok" in single:
        # Sortie d'une sonde v1 : seul Docker y était interrogé.
        runtime = "docker"
    facts.container_runtime = runtime
    facts.container_cmd = [runtime] if runtime else None
    facts.docker_without_sudo = _flag(single, "docker_ok")
    facts.rootless = _flag(single, "rootless")
    facts.docker_host = single.get("docker_host") or None
    if single.get("compose"):
        facts.compose_cmd = single["compose"].split()
    facts.sudo_nopasswd = _flag(single, "sudo_nopasswd")
    facts.postgresql_unit = _flag(single, "postgresql_unit")
    facts.nginx_version = single.get("nginx_version") or None
    facts.nginx_layout = single.get("nginx_layout") or None
    facts.nginx_includes = [v.strip() for v in multi["nginx_include"]]
    facts.certbot_path = single.get("certbot_path") or None
    facts.certbot_version = single.get("certbot_version") or None
    facts.certbot_plugins = sorted(set(multi["certbot_plugin"]))
    facts.certbot_timer = single.get("certbot_timer") or None
    return facts
