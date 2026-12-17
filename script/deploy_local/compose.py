#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le docker-compose.yml et le .env d'un workspace Docker.

Le docker-compose.yml généré est STATIQUE : il ne dépend que des choix de
structure (méthode de configuration, montage des addons, étiquette SELinux,
publication de xmlrpcs, version d'Odoo pour le chemin des addons). Tout
réglage — image, ports, arguments d'Odoo, canaux queue_job, extras pip,
INIT_CMD — vit dans le `.env` voisin, que compose interpole. Reconfigurer
revient donc à réécrire des lignes du `.env` puis `compose up -d` : une
retouche manuelle du docker-compose.yml survit.

Le texte YAML s'écrit à la main, pour un rendu déterministe. `yaml` ne sert
qu'à LIRE un compose existant, importé à la demande ; sans lui, un lecteur
par indentation couvre les formes que le dépôt emploie.

Le `$` : le docker-compose.yml n'en porte aucun hors des interpolations.
Une valeur qui en contient un (dbfilter `^%d$`) va dans le `.env` entre
apostrophes, que compose-go, python-dotenv et podman-compose n'interpolent
pas ; compose ne réinterpole pas non plus une valeur déjà interpolée. Un `$`
littéral du compose s'écrirait `$$`, que `substitute` et `parse_flags`
rendent en `$`.

`command:` sous forme de chaîne est découpé à la manière d'un shell par
compose APRÈS l'interpolation : chaque argument d'Odoo est donc borné par
ODOO_ARG_RE, sans espace, guillemet ni `|;&<>`.
"""

from __future__ import annotations

import re
import secrets
import shlex
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Dict, List, Optional, Tuple

from .common import (
    DEFAULT_DB_IMAGE,
    Ports,
    ProbeError,
    Secret,
    ValidationError,
    check_identifier,
    check_ip,
    check_line_value,
    compose_project_name,
    strip_registry,
)

if TYPE_CHECKING:  # pragma: no cover - annotations seulement
    from .tuning import Tuning

# Les ports du conteneur ne changent jamais : seuls les ports publiés sur
# l'hôte bougent, par le .env.
CONTAINER_PORTS = {"http": 8069, "longpolling": 8072, "xmlrpcs": 8071}
ODOO_SERVICE = "ERPLibre"
DB_SERVICE = "db"
CONTAINER_CONF = "/etc/odoo/odoo.conf"
MANAGED_HEADER = (
    "# Généré par ERPLibre deploy_local — structure seulement, "
    "réglages dans .env"
)
ODOO_ARG_RE = re.compile(
    r"^--[a-z][a-z0-9-]*(=[A-Za-z0-9_.,:%^$*+?\[\]/@=-]*)?$"
)

# L'image que le runner remplace, au moment d'appliquer, par celle que la
# construction locale vient de produire. validate() l'accepte telle quelle.
IMAGE_PLACEHOLDER = "@image"
# Pilotes de journal qu'écrit render_compose : None garde celui du moteur.
LOG_DRIVERS = (None, "journald")

# Un dépôt d'image en minuscules (un port de registre compris), puis une
# étiquette où Docker admet les majuscules (« 1.8.0_ALPHA_odoo_18.0_… »),
# puis un condensé facultatif. Jamais de « - » de tête : la référence finit
# dans un argv.
_IMAGE_RE = re.compile(
    r"^[a-z0-9][a-z0-9./_:-]*"
    r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?"
    r"(?:@sha256:[0-9a-f]{64})?$"
)

# Une valeur faite de ces seuls caractères s'écrit nue dans le .env ; toute
# autre s'écrit entre apostrophes.
_ENV_BARE_RE = re.compile(r"^[A-Za-z0-9_./:@,+=-]*$")
_ENV_FORBIDDEN = ("'", "\r", "\n", "\0")
_ENV_LINE_RE = re.compile(
    r"^(?P<export>\s*export\s+)?\s*(?P<key>[A-Za-z_][A-Za-z0-9_]*)\s*="
)

# La clé du .env que set_env_values ne réécrit jamais : le mot de passe de
# PostgreSQL est celui avec lequel la base a été créée.
_PASSWORD_KEY = "POSTGRES_PASSWORD"

# Les options d'Odoo qui ne prennent pas de valeur : « --proxy-mode odoo »
# ne doit pas lire « odoo » comme la valeur de --proxy-mode.
_BARE_FLAGS = frozenset(
    (
        "proxy-mode",
        "no-database-list",
        "no-http",
        "stop-after-init",
        "i18n-overwrite",
        "no-xmlrpc",
        "no-xmlrpcs",
        "no-netrpc",
        "debug",
        "save",
        "test-enable",
        "unaccent",
    )
)
_SHORT_FLAGS = {"-d": "database", "-c": "config", "-i": "init", "-u": "update"}

_VAR_RE = re.compile(
    r"\$(?:(?P<dollar>\$)"
    r"|\{(?P<braced>[A-Za-z_][A-Za-z0-9_]*)"
    r"(?:(?P<op>:?[-+?])(?P<arg>(?:\$\{[^}]*\}|[^}])*))?\}"
    r"|(?P<bare>[A-Za-z_][A-Za-z0-9_]*))"
)


# --------------------------------------------------------------------------- #
# Spécification d'un workspace
# --------------------------------------------------------------------------- #
@dataclass
class ComposeSpec:
    """Ce que le docker-compose.yml et le .env d'un workspace décrivent.

    `odoo_args` et les réglages `queue_job_*` ne servent qu'à la méthode
    « compose » ; en méthode « conf », Odoo lit le odoo.conf du workspace
    monté en lecture seule sur /etc/odoo/odoo.conf. L'hôte et le port du
    jobrunner passent par ODOO_QUEUE_JOB_HOST et ODOO_QUEUE_JOB_PORT, que
    queue_job lit avant sa section de configuration ; vides, il prend
    l'interface et le port HTTP d'Odoo dans le conteneur.
    """

    project: str
    image: str
    odoo_version: str = "18.0"
    ports: Ports = field(default_factory=Ports)
    bind: str = "127.0.0.1"
    config_method: str = "compose"
    odoo_args: List[str] = field(default_factory=list)
    queue_job_channels: Optional[str] = None
    queue_job_host: Optional[str] = None
    queue_job_port: Optional[int] = None
    db_image: str = DEFAULT_DB_IMAGE
    pip_extra_odoo: str = ""
    pip_extra_erplibre: str = ""
    init_cmd: str = ""
    mount_addons: bool = True
    selinux_label: bool = False
    log_driver: Optional[str] = None

    def validate(self) -> "ComposeSpec":
        """Rend self si chaque champ peut aller dans un fichier, sinon lève.

        Le nom de projet doit déjà être sous la forme que compose lui
        donnerait, sinon les volumes préfixés ne porteraient pas le nom
        attendu. Chaque valeur du .env passe par env_quote, qui refuse
        l'apostrophe et les fins de ligne.
        """
        if not self.project or self.project != compose_project_name(
            self.project
        ):
            raise ValidationError(
                "Invalid compose project name: {name}", name=self.project
            )
        if self.image != IMAGE_PLACEHOLDER:
            check_image(self.image)
        check_image(self.db_image)
        if self.config_method not in ("compose", "conf"):
            raise ValidationError(
                "Invalid configuration method: {method}",
                method=self.config_method,
            )
        if not re.match(r"^\d+\.\d+$", str(self.odoo_version or "")):
            raise ValidationError(
                "Invalid Odoo version: {version}", version=self.odoo_version
            )
        self.ports.validate()
        self.bind = check_ip(self.bind)
        if self.log_driver not in LOG_DRIVERS:
            raise ValidationError(
                "Invalid log driver: {driver}", driver=self.log_driver
            )
        for arg in self.odoo_args:
            check_odoo_arg(arg)
        for value in env_values(self).values():
            if value is not None:
                env_quote(check_line_value(value))
        return self

    def structure(self) -> Dict[str, object]:
        """Les seuls champs dont dépend le texte du docker-compose.yml."""
        return {
            "odoo_version": self.odoo_version,
            "config_method": self.config_method,
            "mount_addons": self.mount_addons,
            "selinux_label": self.selinux_label,
            "xmlrpcs": self.ports.xmlrpcs is not None,
            "log_driver": self.log_driver,
        }

    def to_dict(self) -> dict:
        return {
            "project": self.project,
            "image": self.image,
            "odoo_version": self.odoo_version,
            "ports": self.ports.to_dict(),
            "bind": self.bind,
            "config_method": self.config_method,
            "odoo_args": list(self.odoo_args),
            "queue_job_channels": self.queue_job_channels,
            "queue_job_host": self.queue_job_host,
            "queue_job_port": self.queue_job_port,
            "db_image": self.db_image,
            "pip_extra_odoo": self.pip_extra_odoo,
            "pip_extra_erplibre": self.pip_extra_erplibre,
            "init_cmd": self.init_cmd,
            "mount_addons": self.mount_addons,
            "selinux_label": self.selinux_label,
            "log_driver": self.log_driver,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ComposeSpec":
        data = dict(data or {})
        if "ports" in data and not isinstance(data["ports"], Ports):
            data["ports"] = Ports.from_dict(data["ports"])
        if "odoo_args" in data:
            data["odoo_args"] = list(data["odoo_args"] or [])
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in known})


def check_image(image: str) -> str:
    """Rend la référence d'image si elle est sûre dans un argv et un .env."""
    if not isinstance(image, str) or not _IMAGE_RE.match(image):
        raise ValidationError("Invalid image: {image}", image=image)
    return image


def check_odoo_arg(arg: str) -> str:
    """Rend l'argument d'Odoo s'il survit au découpage shell de compose."""
    if not isinstance(arg, str) or not ODOO_ARG_RE.match(arg):
        raise ValidationError("Invalid Odoo argument: {arg}", arg=arg)
    return arg


# --------------------------------------------------------------------------- #
# Rendu
# --------------------------------------------------------------------------- #
def _bind_env(bind: str) -> str:
    """Une adresse IPv6 s'écrit entre crochets dans un port publié."""
    return "[%s]" % bind if ":" in bind else bind


def render_compose(spec: ComposeSpec) -> str:
    """Le docker-compose.yml du workspace, MANAGED_HEADER en 1re ligne.

    Le texte ne dépend que de `spec.structure()` : deux specs de même
    structure rendent le même fichier, quels que soient leurs réglages.
    """
    spec.validate()
    conf = spec.config_method == "conf"
    ver = spec.odoo_version
    ro = ":ro,z" if spec.selinux_label else ":ro"
    rw = ":z" if spec.selinux_label else ""
    bind = "${ERPLIBRE_BIND:-127.0.0.1}"
    lines = [
        MANAGED_HEADER,
        "services:",
        "  %s:" % ODOO_SERVICE,
        "    image: ${ERPLIBRE_IMAGE}",
        "    ports:",
        '      - "%s:${ERPLIBRE_HTTP_PORT:-8069}:8069"' % bind,
        '      - "%s:${ERPLIBRE_LONGPOLLING_PORT:-8072}:8072"' % bind,
    ]
    if spec.ports.xmlrpcs is not None:
        lines.append('      - "%s:${ERPLIBRE_XMLRPCS_PORT}:8071"' % bind)
    lines += [
        "    environment:",
        "      HOST: %s" % DB_SERVICE,
        "      USER: odoo",
        "      PASSWORD: ${POSTGRES_PASSWORD}",
        "      POSTGRES_DB: postgres",
        '      STOP_BEFORE_INIT: "False"',
        '      DB_NAME: ""',
        '      UPDATE_ALL_DB: "False"',
        "      PIP_EXTRA_REQUIREMENTS_ODOO: ${PIP_EXTRA_REQUIREMENTS_ODOO:-}",
        "      PIP_EXTRA_REQUIREMENTS_ERPLIBRE: "
        "${PIP_EXTRA_REQUIREMENTS_ERPLIBRE:-}",
        "      INIT_CMD: ${INIT_CMD:-}",
    ]
    if not conf:
        lines += [
            "      ODOO_QUEUE_JOB_CHANNELS: ${ODOO_QUEUE_JOB_CHANNELS:-root:1}",
            "      ODOO_QUEUE_JOB_HOST: ${ODOO_QUEUE_JOB_HOST:-}",
            "      ODOO_QUEUE_JOB_PORT: ${ODOO_QUEUE_JOB_PORT:-}",
        ]
    lines += [
        "    # root installe les extras pip, puis l'entrypoint passe à odoo.",
        "    user: root",
        '    entrypoint: ["/entrypoint_pip_extra.sh"]',
        "    cap_drop: [ALL]",
        "    cap_add: [SETUID, SETGID]",
        "    security_opt:",
        "      - no-new-privileges:true",
        "    depends_on:",
        "      - %s" % DB_SERVICE,
    ]
    if conf:
        lines.append('    command: ["odoo"]')
    else:
        lines.append("    # Arguments d'Odoo : ERPLIBRE_ODOO_ARGS du .env.")
        lines.append("    command: odoo ${ERPLIBRE_ODOO_ARGS:-}")
    lines += [
        "    volumes:",
        "      - erplibre_data_dir:/home/odoo/.local/share/Odoo",
    ]
    if spec.mount_addons:
        lines.append(
            "      - ./odoo%s/addons/addons:/ERPLibre/odoo%s/addons/addons%s"
            % (ver, ver, rw)
        )
    lines.append(
        "      - ./entrypoint_pip_extra.sh:/entrypoint_pip_extra.sh%s" % ro
    )
    if conf:
        lines.append("      - ./odoo.conf:%s%s" % (CONTAINER_CONF, ro))
    lines.append("    restart: unless-stopped")
    if spec.log_driver == "journald":
        # Le journal de l'hôte reçoit les lignes d'Odoo sous une étiquette
        # par projet : la prison fail2ban du workspace la filtre par
        # CONTAINER_TAG.
        lines += [
            "    logging:",
            "      driver: journald",
            "      options:",
            '        tag: "erplibre-${COMPOSE_PROJECT_NAME}"',
        ]
    lines += [
        "  %s:" % DB_SERVICE,
        "    image: ${POSTGRES_IMAGE:-%s}" % DEFAULT_DB_IMAGE,
        "    environment:",
        "      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}",
        "      POSTGRES_USER: odoo",
        "      POSTGRES_DB: postgres",
        "      PGDATA: /var/lib/postgresql/pgdata",
        "    volumes:",
        "      - erplibre-db-data:/var/lib/postgresql/pgdata",
        "    restart: unless-stopped",
        "volumes:",
        "  erplibre_data_dir:",
        "  erplibre-db-data:",
    ]
    return "\n".join(lines) + "\n"


def env_values(spec: ComposeSpec) -> Dict[str, Optional[str]]:
    """Chaque clé non secrète du .env de la spec, dans l'ordre du fichier.

    Une clé qui ne s'applique pas à la spec vaut None (xmlrpcs non publié,
    arguments d'Odoo en méthode conf, queue_job sans canaux) :
    set_env_values retire alors la ligne qu'une configuration précédente
    aurait laissée.
    """
    compose = spec.config_method == "compose"
    ports = spec.ports
    return {
        "COMPOSE_PROJECT_NAME": spec.project,
        "ERPLIBRE_IMAGE": spec.image,
        "ERPLIBRE_BIND": _bind_env(spec.bind),
        "ERPLIBRE_HTTP_PORT": str(ports.http),
        "ERPLIBRE_LONGPOLLING_PORT": str(ports.longpolling),
        "ERPLIBRE_XMLRPCS_PORT": (
            None if ports.xmlrpcs is None else str(ports.xmlrpcs)
        ),
        "ERPLIBRE_ODOO_ARGS": " ".join(spec.odoo_args) if compose else None,
        "ODOO_QUEUE_JOB_CHANNELS": (
            spec.queue_job_channels
            if compose and spec.queue_job_channels
            else None
        ),
        "ODOO_QUEUE_JOB_HOST": (
            spec.queue_job_host if compose and spec.queue_job_host else None
        ),
        "ODOO_QUEUE_JOB_PORT": (
            str(spec.queue_job_port)
            if compose and spec.queue_job_port
            else None
        ),
        "POSTGRES_IMAGE": spec.db_image,
        "PIP_EXTRA_REQUIREMENTS_ODOO": spec.pip_extra_odoo,
        "PIP_EXTRA_REQUIREMENTS_ERPLIBRE": spec.pip_extra_erplibre,
        "INIT_CMD": spec.init_cmd,
    }


def render_env(spec: ComposeSpec, db_password: Secret) -> Secret:
    """Le .env complet, rendu comme un Secret : il porte le mot de passe.

    Le fichier s'écrit en 0600. Le mot de passe suit le projet et l'image,
    à la place que lui donne l'ordre documenté du fichier.
    """
    spec.validate()
    lines = ["# ERPLibre deploy_local : réglages du workspace (0600)."]
    for key, value in env_values(spec).items():
        if value is not None:
            lines.append("%s=%s" % (key, env_quote(value)))
        if key == "POSTGRES_IMAGE":
            lines.append(
                "%s=%s" % (_PASSWORD_KEY, env_quote(db_password.reveal()))
            )
    return Secret("\n".join(lines) + "\n", label="compose_env")


def generate_db_password() -> Secret:
    """Un mot de passe PostgreSQL neuf, sûr nu dans un .env."""
    return Secret(secrets.token_urlsafe(24), label="postgres_password")


def env_quote(value: str) -> str:
    """La valeur telle qu'elle s'écrit après « CLÉ= » dans un .env.

    Nue si elle ne porte que des caractères sans effet ; sinon entre
    apostrophes, à l'intérieur desquelles aucun lecteur de .env n'interpole.
    Le message d'erreur ne cite pas la valeur : elle peut être un secret.
    """
    value = "" if value is None else str(value)
    if any(c in value for c in _ENV_FORBIDDEN):
        raise ValidationError(
            "A .env value cannot contain a single quote or a line break"
        )
    if _ENV_BARE_RE.match(value):
        return value
    return "'%s'" % value


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def parse_env(text: str) -> Dict[str, str]:
    """Les paires d'un .env : commentaires et lignes illisibles ignorés.

    « export » de tête accepté ; un niveau d'apostrophes ou de guillemets
    retiré ; sur une valeur nue, un « # » précédé d'une espace ouvre un
    commentaire. La dernière occurrence d'une clé l'emporte.
    """
    result = {}
    for line in (text or "").splitlines():
        match = _ENV_LINE_RE.match(line)
        if not match:
            continue
        value = line[match.end() :].strip()
        if value[:1] in ("'", '"'):
            end = value.find(value[0], 1)
            value = value[1:end] if end > 0 else value[1:]
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        result[match.group("key")] = value
    return result


def set_env_values(text: str, values: Dict[str, Optional[str]]) -> str:
    """Le .env avec `values` appliquées, toute autre ligne intacte.

    Une clé présente est réécrite à la place de sa DERNIÈRE occurrence (les
    précédentes, ignorées par compose, disparaissent) ; une clé absente
    s'ajoute en fin de fichier ; une valeur None retire la clé.
    POSTGRES_PASSWORD n'est jamais réécrit : la base a été créée avec.
    """
    wanted = {}
    for key, value in values.items():
        check_identifier(key)
        if key == _PASSWORD_KEY:
            continue
        wanted[key] = None if value is None else env_quote(str(value))
    lines = (text or "").splitlines()
    last = {}
    for i, line in enumerate(lines):
        match = _ENV_LINE_RE.match(line)
        if match and match.group("key") in wanted:
            last[match.group("key")] = i
    out = []
    for i, line in enumerate(lines):
        match = _ENV_LINE_RE.match(line)
        key = match.group("key") if match else None
        if key not in wanted:
            out.append(line)
            continue
        if last[key] != i or wanted[key] is None:
            continue
        out.append("%s%s=%s" % (match.group("export") or "", key, wanted[key]))
    for key, value in wanted.items():
        if key not in last and value is not None:
            out.append("%s=%s" % (key, value))
    if not out:
        return ""
    return "\n".join(out) + "\n"


def substitute(value: str, env: Dict[str, str]) -> str:
    """L'interpolation de compose sur une chaîne, en une seule passe.

    ${VAR}, $VAR ; ${VAR:-déf} (absente ou vide), ${VAR-déf} (absente) ;
    ${VAR:+alt}, ${VAR+alt} ; ${VAR:?msg} et ${VAR?msg} rendent la valeur
    ou "" ; $$ → $. Une variable absente vaut "". Le résultat n'est pas
    réinterpolé : un « $ » venu d'une valeur reste tel quel.
    """
    if value is None:
        return None
    env = env or {}

    def repl(match):
        if match.group("dollar"):
            return "$"
        name = match.group("braced") or match.group("bare")
        op = match.group("op")
        arg = match.group("arg") or ""
        present = name in env
        current = env.get(name, "")
        if op == ":-":
            return current if current else substitute(arg, env)
        if op == "-":
            return current if present else substitute(arg, env)
        if op == ":+":
            return substitute(arg, env) if current else ""
        if op == "+":
            return substitute(arg, env) if present else ""
        return current

    return _VAR_RE.sub(repl, str(value))


def odoo_args(
    *,
    tuning: Optional["Tuning"],
    proxy_mode: bool,
    dbfilter: Optional[str],
    list_db: bool,
    db_name: Optional[str] = None,
    without_demo: bool = False,
    log_handler: Optional[List[str]] = None,
) -> List[str]:
    """Les arguments d'Odoo de la méthode compose (ERPLIBRE_ODOO_ARGS).

    queue_job n'y figure que par « --load » (tuning) : ses canaux, son hôte
    et son port passent par les variables ODOO_QUEUE_JOB_* de la spec.
    `log_handler` donne un « --log-handler=… » par entrée, dans l'ordre :
    Odoo les applique l'un après l'autre.
    """
    args = list(tuning.cli_flags()) if tuning is not None else []
    if proxy_mode:
        args.append("--proxy-mode")
    if dbfilter:
        arg = "--db-filter=%s" % dbfilter
        if not ODOO_ARG_RE.match(arg):
            raise ValidationError(
                "This database filter needs the odoo.conf method: {value}",
                value=dbfilter,
            )
        args.append(arg)
    if not list_db:
        args.append("--no-database-list")
    if db_name:
        arg = "--database=%s" % db_name
        if not ODOO_ARG_RE.match(arg):
            raise ValidationError(
                "Invalid database name: {name}", name=db_name
            )
        args.append(arg)
    if without_demo:
        args.append("--without-demo=all")
    for handler in log_handler or []:
        args.append("--log-handler=%s" % handler)
    for arg in args:
        check_odoo_arg(arg)
    return args


def seed_conf_argv(container_cmd: List[str], image: str) -> List[str]:
    """L'argv qui imprime le odoo.conf généré dans l'image de production."""
    return list(container_cmd) + [
        "run",
        "--rm",
        "--entrypoint",
        "cat",
        check_image(image),
        "/odoo.conf",
    ]


def is_managed(compose_text: str) -> bool:
    """Vrai si la 1re ligne est MANAGED_HEADER (BOM ignoré) : le fichier
    peut alors être réécrit."""
    first = (compose_text or "").lstrip("\ufeff").split("\n", 1)[0]
    return first.rstrip("\r") == MANAGED_HEADER


# --------------------------------------------------------------------------- #
# Lecture d'un compose existant
# --------------------------------------------------------------------------- #
@dataclass
class ServiceInfo:
    """Un service lu dans un compose, valeurs brutes (non interpolées).

    `ports` : (ip_hôte, port_hôte_brut, port_conteneur) ; le port hôte peut
    porter « ${VAR:-déf} ». `command_is_text` distingue « command: odoo -x »
    (chaîne, découpée par compose) de la forme liste.
    """

    name: str
    image: Optional[str] = None
    build: Optional[str] = None
    ports: List[Tuple[Optional[str], Optional[str], int]] = field(
        default_factory=list
    )
    environment: Dict[str, str] = field(default_factory=dict)
    command: List[str] = field(default_factory=list)
    volumes: List[str] = field(default_factory=list)
    command_is_text: bool = False
    log_driver: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "image": self.image,
            "build": self.build,
            "ports": [list(p) for p in self.ports],
            "environment": dict(self.environment),
            "command": list(self.command),
            "volumes": list(self.volumes),
            "command_is_text": self.command_is_text,
            "log_driver": self.log_driver,
        }


@dataclass
class ComposeInfo:
    """Un compose lu : `name` est le « name: » de tête quand il existe."""

    name: Optional[str] = None
    managed: bool = False
    services: Dict[str, ServiceInfo] = field(default_factory=dict)

    def odoo_service(self) -> Optional[ServiceInfo]:
        """Le service ERPLibre, sinon le 1er dont l'image nomme erplibre."""
        if ODOO_SERVICE in self.services:
            return self.services[ODOO_SERVICE]
        for service in self.services.values():
            if service.image and "erplibre" in service.image.lower():
                return service
        return None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "managed": self.managed,
            "services": {k: v.to_dict() for k, v in self.services.items()},
        }


def parse_compose(text: str) -> ComposeInfo:
    """Lit un compose par yaml s'il s'importe, sinon par le lecteur de repli.

    ProbeError si le texte n'est pas un compose lisible.
    """
    try:
        import yaml
    except ImportError:
        yaml = None
    if yaml is not None:
        try:
            data = yaml.safe_load(text or "")
        except yaml.YAMLError as err:
            raise ProbeError(
                "Unreadable compose file: {reason}",
                reason=str(err).splitlines()[0] if str(err) else "yaml",
            )
    else:
        data = parse_yaml_subset(text or "")
    return _info_from_data(data, is_managed(text))


def _scalar_text(value) -> Optional[str]:
    """Une valeur YAML rendue en chaîne comme compose la passerait."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _split_colons(text: str) -> List[str]:
    """Coupe aux « : » hors de ${…} et de […] (IPv6 entre crochets)."""
    parts, depth, current = [], 0, ""
    for c in text:
        if c in "{[":
            depth += 1
        elif c in "}]" and depth:
            depth -= 1
        if c == ":" and depth == 0:
            parts.append(current)
            current = ""
            continue
        current += c
    parts.append(current)
    return parts


def _parse_port(entry) -> Optional[Tuple[Optional[str], Optional[str], int]]:
    """Un port de compose → (ip, port hôte brut, port conteneur), ou None.

    Formes courtes « 8069 », « 8069:8069 », « 127.0.0.1:8069:8069/tcp »,
    « [::1]:8069:8069 », « ${BIND}:${PORT:-8069}:8069 » ; forme longue
    {target, published, host_ip}. Une plage de ports est ignorée.
    """
    if isinstance(entry, dict):
        target = str(entry.get("target", "")).split("/")[0]
        if not target.isdigit():
            return None
        published = entry.get("published")
        return (
            _scalar_text(entry.get("host_ip")),
            None if published in (None, "") else str(published),
            int(target),
        )
    text = _scalar_text(entry)
    if not text:
        return None
    parts = _split_colons(text)
    container = parts[-1].split("/")[0]
    if not container.isdigit():
        return None
    host = parts[-2] if len(parts) >= 2 else None
    ip = ":".join(parts[:-2]) if len(parts) >= 3 else None
    if ip and ip.startswith("[") and ip.endswith("]"):
        ip = ip[1:-1]
    return (ip or None, host or None, int(container))


def _parse_volume(entry) -> Optional[str]:
    if isinstance(entry, dict):
        source = entry.get("source") or ""
        target = entry.get("target") or ""
        text = "%s:%s" % (source, target) if source else str(target)
        if entry.get("read_only"):
            text += ":ro"
        return text
    return _scalar_text(entry)


def _info_from_data(data, managed: bool) -> ComposeInfo:
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ProbeError(
            "Unreadable compose file: {reason}", reason="not a mapping"
        )
    info = ComposeInfo(
        name=_scalar_text(data.get("name")), managed=managed, services={}
    )
    services = data.get("services") or {}
    if not isinstance(services, dict):
        return info
    for name, raw in services.items():
        raw = raw if isinstance(raw, dict) else {}
        service = ServiceInfo(name=str(name))
        service.image = _scalar_text(raw.get("image"))
        build = raw.get("build")
        if isinstance(build, dict):
            build = build.get("context") or "."
        service.build = _scalar_text(build)
        for entry in raw.get("ports") or []:
            port = _parse_port(entry)
            if port:
                service.ports.append(port)
        env = raw.get("environment") or {}
        if isinstance(env, dict):
            for key, value in env.items():
                text = _scalar_text(value)
                service.environment[str(key)] = "" if text is None else text
        elif isinstance(env, list):
            for item in env:
                key, _, value = str(item).partition("=")
                service.environment[key] = value
        command = raw.get("command")
        if isinstance(command, list):
            service.command = [_scalar_text(x) or "" for x in command]
        elif command is not None:
            service.command = [_scalar_text(command)]
            service.command_is_text = True
        for entry in raw.get("volumes") or []:
            volume = _parse_volume(entry)
            if volume:
                service.volumes.append(volume)
        logging = raw.get("logging")
        if isinstance(logging, dict):
            service.log_driver = _scalar_text(logging.get("driver"))
        info.services[service.name] = service
    return info


# --------------------------------------------------------------------------- #
# Lecteur YAML de repli
# --------------------------------------------------------------------------- #
def _strip_comment(line: str) -> str:
    """Retire un commentaire « # » hors guillemets, précédé d'une espace.

    Entre guillemets doubles, « \\" » n'en ferme pas.
    """
    quote = None
    escaped = False
    for i, c in enumerate(line):
        if quote:
            if escaped:
                escaped = False
            elif c == "\\" and quote == '"':
                escaped = True
            elif c == quote:
                quote = None
        elif c in "'\"":
            quote = c
        elif c == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
    return line.rstrip()


def _split_top(text: str, sep: str) -> List[str]:
    """Coupe à `sep` hors guillemets, crochets et accolades."""
    parts, depth, quote, current = [], 0, None, ""
    for c in text:
        if quote:
            if c == quote:
                quote = None
        elif c in "'\"":
            quote = c
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
        elif c == sep and depth == 0:
            parts.append(current)
            current = ""
            continue
        current += c
    parts.append(current)
    return parts


def _find_key_colon(text: str) -> int:
    """Position du « : » qui sépare une clé de sa valeur, -1 sinon."""
    quote, depth = None, 0
    for i, c in enumerate(text):
        if quote:
            if c == quote:
                quote = None
        elif c in "'\"" and i == 0:
            quote = c
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
        elif c == ":" and depth == 0:
            if i + 1 == len(text) or text[i + 1] in " \t":
                return i
    return -1


def _scalar(text: str):
    """Un scalaire YAML : guillemets, liste ou mapping en ligne, entier,
    booléen, null ; sinon la chaîne telle quelle."""
    text = text.strip()
    if not text:
        return None
    if text[0] == '"' and text.endswith('"') and len(text) >= 2:
        body = text[1:-1]
        return re.sub(
            r"\\(.)",
            lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)),
            body,
        )
    if text[0] == "'" and text.endswith("'") and len(text) >= 2:
        return text[1:-1].replace("''", "'")
    if text[0] == "[" and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_scalar(item) for item in _split_top(inner, ",")]
    if text[0] == "{" and text.endswith("}"):
        inner = text[1:-1].strip()
        result = {}
        for item in _split_top(inner, ",") if inner else []:
            at = _find_key_colon(item.strip())
            if at < 0:
                result[_scalar(item)] = None
            else:
                item = item.strip()
                result[_scalar(item[:at])] = _scalar(item[at + 1 :])
        return result
    if text in ("~", "null", "Null", "NULL"):
        return None
    if text in ("true", "True", "TRUE"):
        return True
    if text in ("false", "False", "FALSE"):
        return False
    if re.match(r"^[-+]?\d+$", text):
        return int(text)
    return text


def parse_yaml_subset(text: str):
    """Le sous-ensemble de YAML qu'emploient les compose du dépôt.

    Mappings et listes par indentation (« - » au même retrait que la clé
    parente compris), listes et mappings en ligne, scalaires entre
    guillemets, commentaires. Ni ancre, ni bloc littéral, ni multi-document.
    """
    lines = []
    for raw in (text or "").splitlines():
        if raw.strip() in ("---", "..."):
            continue
        stripped = _strip_comment(raw)
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        lines.append((indent, stripped.strip()))
    if not lines:
        return None
    value, _ = _parse_block(lines, 0, lines[0][0])
    return value


def _is_item(content: str) -> bool:
    return content == "-" or content.startswith("- ")


def _parse_block(lines, i, indent):
    if _is_item(lines[i][1]):
        return _parse_seq(lines, i, indent)
    return _parse_map(lines, i, indent)


def _parse_value_after(lines, i, indent, rest, parent_is_map):
    """La valeur d'une clé ou d'un élément : en ligne, ou le bloc suivant."""
    if rest:
        return _scalar(rest), i + 1
    nxt = i + 1
    if nxt < len(lines):
        n_indent, n_content = lines[nxt]
        if n_indent > indent:
            return _parse_block(lines, nxt, n_indent)
        if parent_is_map and n_indent == indent and _is_item(n_content):
            return _parse_seq(lines, nxt, indent)
    return None, nxt


def _parse_map(lines, i, indent):
    result = {}
    while i < len(lines):
        cur_indent, content = lines[i]
        if cur_indent < indent or _is_item(content):
            break
        if cur_indent > indent:
            i += 1
            continue
        at = _find_key_colon(content)
        if at < 0:
            i += 1
            continue
        key = _scalar(content[:at])
        rest = content[at + 1 :].strip()
        value, i = _parse_value_after(lines, i, indent, rest, True)
        result[key] = value
    return result, i


def _parse_seq(lines, i, indent):
    result = []
    while i < len(lines):
        cur_indent, content = lines[i]
        if cur_indent != indent or not _is_item(content):
            break
        rest = content[1:].strip()
        at = _find_key_colon(rest) if rest else -1
        if rest and at >= 0 and rest[0] not in "'\"[{":
            # « - clé: valeur » ouvre un mapping dont les clés suivantes
            # s'alignent sur le texte qui suit le tiret.
            inner = indent + (len(content) - len(rest))
            sub = [(inner, rest)]
            j = i + 1
            while j < len(lines) and lines[j][0] > indent:
                sub.append(lines[j])
                j += 1
            value, _ = _parse_map(sub, 0, inner)
            result.append(value)
            i = j
            continue
        value, i = _parse_value_after(lines, i, indent, rest, False)
        result.append(value)
    return result, i


# --------------------------------------------------------------------------- #
# Résumé pour la découverte
# --------------------------------------------------------------------------- #
def parse_flags(command) -> Dict[str, str]:
    """Les options d'une ligne de commande d'Odoo, tirets → soulignés.

    Accepte la liste ou la chaîne. « --x=v » et « --x v » rendent v ; une
    option nue rend "True" ; « $$ » redevient « $ ». Les mots qui ne sont
    pas des options (« odoo ») sont ignorés.
    """
    if command is None:
        return {}
    if isinstance(command, str):
        argv = _shell_split(command)
    else:
        argv = [str(x) for x in command]
    return _flags([a.replace("$$", "$") for a in argv])


def _shell_split(text: str) -> List[str]:
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def _flags(argv: List[str]) -> Dict[str, str]:
    flags = {}
    i = 0
    while i < len(argv):
        arg = argv[i]
        i += 1
        if arg in _SHORT_FLAGS:
            if i < len(argv):
                flags[_SHORT_FLAGS[arg]] = argv[i]
                i += 1
            continue
        if not arg.startswith("--") or len(arg) == 2:
            continue
        name, eq, value = arg[2:].partition("=")
        key = name.replace("-", "_")
        if eq:
            flags[key] = value
        elif (
            name not in _BARE_FLAGS
            and i < len(argv)
            and not argv[i].startswith("-")
        ):
            flags[key] = argv[i]
            i += 1
        else:
            flags[key] = "True"
    return flags


def _log_handlers(argv: List[str]) -> List[str]:
    """Chaque valeur de « --log-handler », option qu'Odoo cumule (là où
    `_flags` ne garde que la dernière), virgules dépliées."""
    out: List[str] = []
    words = list(argv)
    for i, arg in enumerate(words):
        value = None
        if arg.startswith("--log-handler="):
            value = arg.split("=", 1)[1]
        elif arg == "--log-handler" and i + 1 < len(words):
            value = words[i + 1]
        for item in (value or "").split(","):
            if item.strip():
                out.append(item.strip())
    return out


def _int_or_none(value) -> Optional[int]:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _image_tag(image: Optional[str]) -> Optional[str]:
    """L'étiquette d'une référence d'image, None sans étiquette ou digest."""
    if not image or "@" in image:
        return None
    last = image.rsplit("/", 1)[-1]
    if ":" not in last:
        return None
    return last.rsplit(":", 1)[1] or None


def _volume_target(volume: str) -> Tuple[str, str, str]:
    """« src:cible:opts » → (src, cible, opts) ; anonyme → ("", cible, "")."""
    parts = volume.split(":")
    if len(parts) == 1:
        return "", parts[0], ""
    return parts[0], parts[1], ":".join(parts[2:])


_REF_RE = re.compile(
    r"\$\$|\$\{([A-Za-z_][A-Za-z0-9_]*)|\$([A-Za-z_][A-Za-z0-9_]*)"
)


def env_refs(service: ServiceInfo) -> List[str]:
    """Les variables du .env que le service lit, triées : celles de son
    image, de ses ports publiés, de sa commande et de son environnement.

    Une reconfiguration n'écrit dans .env que ces variables : une autre
    n'aurait aucun effet sur un compose écrit à la main. « $$ » est un
    dollar littéral, pas une variable.
    """
    texts = [service.image or ""]
    for ip, host, _container in service.ports:
        texts.extend([ip or "", host or ""])
    texts.extend(service.command)
    texts.extend(service.environment.values())
    names = set()
    for text in texts:
        for match in _REF_RE.finditer(str(text)):
            name = match.group(1) or match.group(2)
            if name:
                names.add(name)
    return sorted(names)


def summarize(info: ComposeInfo, env: Dict[str, str]) -> Dict[str, object]:
    """Ce que le compose et son .env disent du workspace.

    Les ports hôte sont interpolés contre le .env puis rattachés à leur rôle
    par le port du conteneur (8069, 8072, 8071). La commande est interpolée
    puis découpée comme compose le fait. Méthode « conf » dès qu'un volume
    cible /etc/odoo/odoo.conf ; les réglages viennent alors de ce fichier,
    et ceux que la commande ne porte pas valent None ici.
    """
    env = dict(env or {})
    service = info.odoo_service()
    result = {
        "image": None,
        "image_display": None,
        "image_tag": None,
        "ports": {role: None for role in CONTAINER_PORTS},
        "bind": None,
        "config_method": "compose",
        "flags": {},
        "workers": None,
        "dbfilter": None,
        "list_db": None,
        "proxy_mode": None,
        "queue_job": {
            "enabled": False,
            "channels": None,
            "host": None,
            "port": None,
        },
        "project": env.get("COMPOSE_PROJECT_NAME") or info.name or None,
        "managed": info.managed,
        "mount_addons": False,
        "selinux_label": False,
        "db_image": None,
        "pip_extra_odoo": "",
        "pip_extra_erplibre": "",
        "init_cmd": "",
        "env_refs": [],
        "log_driver": None,
        "log_handler": [],
    }
    db = info.services.get(DB_SERVICE)
    if db is not None and db.image:
        result["db_image"] = substitute(db.image, env)
    if service is None:
        return result
    result["env_refs"] = env_refs(service)
    result["log_driver"] = service.log_driver
    if service.image:
        image = substitute(service.image, env)
        result["image"] = image or None
        result["image_display"] = strip_registry(image) if image else None
        result["image_tag"] = _image_tag(image)
    by_container = {v: k for k, v in CONTAINER_PORTS.items()}
    for ip, host_raw, container in service.ports:
        role = by_container.get(container)
        if role is None:
            continue
        host = substitute(host_raw, env) if host_raw else None
        result["ports"][role] = _int_or_none(host)
        bind = substitute(ip, env) if ip else None
        if bind and bind.startswith("[") and bind.endswith("]"):
            bind = bind[1:-1]
        if role == "http" or result["bind"] is None:
            result["bind"] = bind or None
    for volume in service.volumes:
        _src, target, opts = _volume_target(volume)
        if target == CONTAINER_CONF:
            result["config_method"] = "conf"
        if re.match(r"^/ERPLibre/odoo[0-9.]+/addons/addons/?$", target):
            result["mount_addons"] = True
        if "z" in opts.lower().split(","):
            result["selinux_label"] = True
    if service.command_is_text:
        argv = _shell_split(substitute(service.command[0], env))
    else:
        argv = [substitute(x, env) for x in service.command]
    flags = _flags(argv)
    result["flags"] = flags
    result["log_handler"] = _log_handlers(argv)
    compose_method = result["config_method"] == "compose"
    result["workers"] = _int_or_none(flags.get("workers"))
    result["dbfilter"] = flags.get("db_filter")
    if "no_database_list" in flags:
        result["list_db"] = False
    elif compose_method:
        result["list_db"] = True
    if "proxy_mode" in flags:
        result["proxy_mode"] = flags["proxy_mode"].lower() not in (
            "false",
            "0",
        )
    elif compose_method:
        result["proxy_mode"] = False
    environment = {
        k: substitute(v, env) for k, v in service.environment.items()
    }
    loaded = [m.strip() for m in flags.get("load", "").split(",")]
    queue_job = result["queue_job"]
    queue_job["enabled"] = "queue_job" in loaded
    queue_job["channels"] = environment.get("ODOO_QUEUE_JOB_CHANNELS") or None
    queue_job["host"] = environment.get("ODOO_QUEUE_JOB_HOST") or None
    queue_job["port"] = _int_or_none(environment.get("ODOO_QUEUE_JOB_PORT"))
    result["pip_extra_odoo"] = environment.get(
        "PIP_EXTRA_REQUIREMENTS_ODOO", ""
    )
    result["pip_extra_erplibre"] = environment.get(
        "PIP_EXTRA_REQUIREMENTS_ERPLIBRE", ""
    )
    result["init_cmd"] = environment.get("INIT_CMD", "")
    return result
