#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Plans de déploiement : des étapes décrites, jamais exécutées ici.

Un `Plan` est une liste d'`Step` : une commande (`run`), une commande dont
la sortie devient un fichier (`capture`), une écriture de fichier
(`write`), une action que l'exécuteur réalise en Python (`action`), ou un
simple message. Les constructeurs (`plan_deploy`, `plan_configure`,
`plan_web`…) sont purs : ils prennent les réponses de l'utilisateur
(`DeployConfig`) et les faits de l'hôte (`HostFacts`) et rendent un plan,
sans lancer quoi que ce soit. `runner.py` exécute ensuite le même plan sur
cette machine ou sur un hôte SSH.

Ce qui dépend des fichiers présents sur la cible au moment d'appliquer (le
config.conf qu'un `make install` vient de générer, le .env existant) n'est
pas précalculé : c'est une action (`odoo_conf.edit`, `env.update`) que
l'exécuteur résout sur place.

Un secret (`common.Secret`) ne s'affiche jamais : `Step.display()` et
`Plan.display_lines()` rendent REDACTED, et `Plan.to_json()` remplace
chaque secret par une référence `EL_DEPLOY_SECRET_<n>` dont la valeur part
dans l'ENVIRONNEMENT du processus enfant, jamais dans son argv.

Compatible Python 3.8, bibliothèque standard seulement.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
from dataclasses import dataclass, field, fields, replace
from typing import TYPE_CHECKING, Dict, List, Optional, Tuple, Union

from . import (
    certificate,
    compose,
    dns_record,
    dockerhub,
    fail2ban,
    firewall,
    nginx_vhost,
    odoo_conf,
    tuning,
)
from .common import (
    DEFAULT_DB_IMAGE,
    DEFAULT_GIT_URL,
    DEFAULT_ODOO_VERSION,
    REDACTED,
    DeployLocalError,
    Message,
    MissingDependency,
    Ports,
    Secret,
    ValidationError,
    base_domain,
    check_abs_path,
    check_email,
    check_ip,
    check_line_value,
    check_unit_name,
    check_user_name,
    check_workspace_path,
    compose_project_name,
    is_valid_domain,
    is_wildcard,
    marker_content,
    odoo_major,
    pop_env_secret,
    redact,
    slug,
)

if TYPE_CHECKING:  # pragma: no cover - annotations seulement
    from .common import HostFacts
    from .workspace import HostSecurity

# La racine du checkout qui porte ce moteur : script/deploy_local/plan.py.
ENGINE_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
ENTRYPOINT_REL = "docker/entrypoint_pip_extra.sh"
BUILD_SCRIPT_REL = "script/docker/docker_build.sh"
# Les étapes du plan web qu'un déploiement complet lance avant le workspace :
# les installations (préfixes de WEB_INSTALLS, « certbot-install-2 »…),
# puis les vérifications de WEB_PRECHECKS.
WEB_PRECHECKS = ("nginx-test-before", "cf-ini-check")
WEB_INSTALLS = (
    "nginx-install",
    "nginx-enable",
    "certbot-install",
    "certbot-timer",
)
BUILD_ONLY_FLAG = "--build_only"

STEP_KINDS = ("run", "write", "capture", "action", "message")
SECRET_REF = "secret_ref"
SECRET_ENV_PREFIX = "EL_DEPLOY_SECRET_"
SERVICE_ACTIONS = (
    "start",
    "stop",
    "restart",
    "status",
    "logs",
    "enable",
    "disable",
)
MODES = ("docker", "git")
CONFIG_METHODS = ("compose", "conf")
RUN_MODES = ("systemd", "foreground")

NGINX_TEST = ["nginx", "-t"]
# reload-or-restart démarre nginx quand l'unité est arrêtée, là où
# « reload » échoue.
NGINX_RELOAD = ["systemctl", "reload-or-restart", "nginx"]
UNIT_DIR = "/etc/systemd/system"
# Une émission certbot attend la propagation DNS et l'autorité : une
# borne large, mais une borne.
CERTBOT_TIMEOUT = 900

_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
_DB_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}$")
_GIT_URL_RE = re.compile(r"^(https://|git@)[^\s'\"\\]+$")

# Unité systemd d'un workspace git. Même forme que celle de
# script/systemd/install_daemon.py (bash explicite devant run.sh : le
# script n'est qu'une donnée lue, ce qui écarte les échecs « 203/EXEC »
# d'un bit x absent, d'un /home noexec ou de SELinux), avec Group= et la
# dépendance à PostgreSQL rendue seulement quand l'hôte en a l'unité.
UNIT_TEMPLATE = """[Unit]
Description=ERPLibre {workspace}
{requires}After=network.target network-online.target{after_pg}

[Service]
Type=simple
SyslogIdentifier={ident}
PermissionsStartOnly=true
User={user}
Group={group}
Restart=always
RestartSec=5
PIDFile={workspace}/.venv.erplibre/service.pid
ExecStart=/bin/bash {workspace}/run.sh
WorkingDirectory={workspace}
StandardOutput=journal+console

[Install]
WantedBy=multi-user.target
"""


# --------------------------------------------------------------------------- #
# Sérialisation des secrets
# --------------------------------------------------------------------------- #
def _walk_secrets(value, out: List[Secret]) -> None:
    """Ajoute à `out` chaque Secret de `value` (dict, liste), unique par id().

    Un Secret n'est pas hachable : l'unicité se tient par identité.
    """
    if isinstance(value, Secret):
        if all(s is not value for s in out):
            out.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            _walk_secrets(item, out)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _walk_secrets(item, out)


def _encode(value, refs: Optional[Dict[int, str]]):
    """`value` prêt pour JSON, chaque Secret remplacé par sa référence.

    Un secret absent de `refs` est une erreur de programmation : ValueError,
    plutôt qu'un JSON qui le perdrait ou le recopierait.
    """
    if isinstance(value, Secret):
        name = (refs or {}).get(id(value))
        if name is None:
            raise ValueError("secret without a reference")
        return {SECRET_REF: name, "label": value.label}
    if isinstance(value, dict):
        return {str(k): _encode(v, refs) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_encode(v, refs) for v in value]
    return value


def _decode(value, secrets: Optional[Dict[str, object]]):
    """L'inverse de `_encode` : chaque référence redevient un Secret."""
    if isinstance(value, dict):
        if SECRET_REF in value and set(value) <= {SECRET_REF, "label"}:
            name = value[SECRET_REF]
            if not secrets or name not in secrets or secrets[name] is None:
                raise ValidationError("Secret {name} missing", name=name)
            found = secrets[name]
            raw = found.reveal() if isinstance(found, Secret) else found
            return Secret(raw, label=value.get("label") or "secret")
        return {k: _decode(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [_decode(v, secrets) for v in value]
    return value


def quote_argv(argv: List[str]) -> str:
    """L'argv en une ligne de shell lisible (chaque mot cité au besoin)."""
    return " ".join(shlex.quote(str(a)) for a in argv)


# --------------------------------------------------------------------------- #
# Modèle d'étape
# --------------------------------------------------------------------------- #
@dataclass
class FileWrite:
    """Un fichier à écrire sur la cible, d'un bloc et avec son mode final.

    `backup` copie un fichier existant en `<path>.bak-<horodatage>` (au
    mode de l'original) avant de le remplacer. `mkdir_mode` crée les
    répertoires parents manquants ; None vaut 0o755, ou 0o700 quand le
    fichier lui-même n'est lisible que par son propriétaire.
    """

    path: str
    content: Union[str, Secret]
    mode: int = 0o644
    owner: Optional[str] = None
    sudo: bool = False
    backup: bool = True
    mkdir_mode: Optional[int] = None
    unless_exists: bool = False

    def effective_mkdir_mode(self) -> int:
        if self.mkdir_mode is not None:
            return self.mkdir_mode
        return 0o700 if self.mode & 0o077 == 0 else 0o755

    def describe(self) -> str:
        """« write <path> (0644 root:root, 12 lines) » ; un secret ne se
        compte même pas."""
        details = ["%04o" % self.mode]
        if self.owner:
            details.append(self.owner)
        if isinstance(self.content, Secret):
            details.append("secret")
        else:
            details.append("%d lines" % len((self.content or "").splitlines()))
        if self.unless_exists:
            details.append("if absent")
        return "write %s (%s)" % (self.path, ", ".join(details))

    def to_dict(self, refs: Optional[Dict[int, str]] = None) -> dict:
        return {
            "path": self.path,
            "content": _encode(self.content, refs),
            "mode": self.mode,
            "owner": self.owner,
            "sudo": self.sudo,
            "backup": self.backup,
            "mkdir_mode": self.mkdir_mode,
            "unless_exists": self.unless_exists,
        }

    @classmethod
    def from_dict(cls, data: dict, secrets=None) -> "FileWrite":
        data = dict(data)
        data["content"] = _decode(data.get("content", ""), secrets)
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class Step:
    """Une étape d'un plan. `description` est une clé i18n anglaise.

    `env` : une valeur ordinaire part en préfixe `env K=V` ; un Secret, par
    stdin (l'exécuteur l'enveloppe). `skip_if` est un argv sondé avant
    l'étape : code 0, l'étape est sautée. `on_failure` liste les étapes de
    retour arrière lancées quand CELLE-CI échoue.
    """

    id: str
    description: str
    params: Dict[str, object] = field(default_factory=dict)
    kind: str = "run"
    argv: Optional[List[str]] = None
    cwd: Optional[str] = None
    env: Dict[str, Union[str, Secret]] = field(default_factory=dict)
    stdin: Optional[Union[str, Secret]] = None
    needs_sudo: bool = False
    write: Optional[FileWrite] = None
    action: Optional[str] = None
    action_args: Dict[str, object] = field(default_factory=dict)
    check: bool = True
    timeout: Optional[float] = None
    interactive: bool = False
    skip_if: Optional[List[str]] = None
    skip_if_sudo: bool = False
    on_failure: List["Step"] = field(default_factory=list)

    def uses_sudo(self) -> bool:
        return bool(
            self.needs_sudo
            or self.skip_if_sudo
            or (self.write is not None and self.write.sudo)
        )

    def display(self) -> str:
        """Une ligne, sans secret : « $ sudo nginx -t », une écriture, une
        action et ses arguments simples, ou le message."""
        if self.kind == "write" and self.write is not None:
            return self.write.describe()
        if self.kind == "message":
            data = self.action_args.get("message") or {}
            try:
                return "message: " + Message.from_dict(data).render()
            except (KeyError, TypeError):
                return "message"
        if self.kind == "action":
            summary = _args_summary(self.action_args)
            text = "action %s" % self.action
            return text + (" " + summary if summary else "")
        parts = []
        if self.cwd:
            parts.append("cd %s &&" % shlex.quote(self.cwd))
        if self.needs_sudo:
            parts.append("sudo")
        if self.env:
            pairs = []
            for key, value in self.env.items():
                shown = REDACTED if isinstance(value, Secret) else value
                pairs.append(shlex.quote("%s=%s" % (key, shown)))
            parts.append("env " + " ".join(pairs))
        parts.append(quote_argv(self.argv or []))
        line = "$ " + " ".join(parts)
        if isinstance(self.stdin, Secret):
            line += " < (secret)"
        elif self.stdin is not None:
            line += " < (%d lines)" % len(self.stdin.splitlines())
        if self.kind == "capture" and self.write is not None:
            line += " > " + self.write.path
        return line

    def secrets(self) -> List[Secret]:
        found: List[Secret] = []
        _walk_secrets(self.env, found)
        _walk_secrets(self.stdin, found)
        _walk_secrets(self.action_args, found)
        if self.write is not None:
            _walk_secrets(self.write.content, found)
        return found

    def all_steps(self) -> List["Step"]:
        """Cette étape puis ses étapes de retour arrière, récursivement."""
        out = [self]
        for sub in self.on_failure:
            out.extend(sub.all_steps())
        return out

    def to_dict(self, refs: Optional[Dict[int, str]] = None) -> dict:
        return {
            "id": self.id,
            "description": self.description,
            "params": dict(self.params),
            "kind": self.kind,
            "argv": list(self.argv) if self.argv is not None else None,
            "cwd": self.cwd,
            "env": _encode(self.env, refs),
            "stdin": _encode(self.stdin, refs),
            "needs_sudo": self.needs_sudo,
            "write": self.write.to_dict(refs) if self.write else None,
            "action": self.action,
            "action_args": _encode(self.action_args, refs),
            "check": self.check,
            "timeout": self.timeout,
            "interactive": self.interactive,
            "skip_if": list(self.skip_if) if self.skip_if else None,
            "skip_if_sudo": self.skip_if_sudo,
            "on_failure": [s.to_dict(refs) for s in self.on_failure],
        }

    @classmethod
    def from_dict(cls, data: dict, secrets=None) -> "Step":
        data = dict(data)
        data["env"] = _decode(data.get("env") or {}, secrets)
        data["stdin"] = _decode(data.get("stdin"), secrets)
        data["action_args"] = _decode(data.get("action_args") or {}, secrets)
        if data.get("write"):
            data["write"] = FileWrite.from_dict(data["write"], secrets)
        data["on_failure"] = [
            cls.from_dict(s, secrets) for s in data.get("on_failure") or []
        ]
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def _args_summary(args: Dict[str, object], limit: int = 160) -> str:
    """Les arguments simples d'une action, en une ligne bornée.

    Une liste de scalaires se joint par des virgules ; un dict ne s'affiche
    pas (une ConfEdit passe par sa clé « describe »). Un Secret rend
    REDACTED par son str().
    """
    parts = []
    for key, value in args.items():
        if key == "describe" and isinstance(value, list):
            parts.append("(" + "; ".join(str(v) for v in value) + ")")
        elif isinstance(value, (str, int, float, Secret)) and not isinstance(
            value, bool
        ):
            parts.append(str(value))
        elif isinstance(value, list) and all(
            isinstance(v, (str, int)) for v in value
        ):
            parts.append(",".join(str(v) for v in value))
    text = " ".join(parts)
    return text if len(text) <= limit else text[: limit - 1] + "…"


@dataclass
class Plan:
    """Un plan ordonné et ses avertissements, prêt à afficher ou appliquer."""

    title: str
    target: str
    steps: List[Step]
    warnings: List[Message] = field(default_factory=list)
    config: Optional[dict] = None

    def all_steps(self) -> List[Step]:
        out: List[Step] = []
        for step in self.steps:
            out.extend(step.all_steps())
        return out

    def validate(self) -> "Plan":
        """Rend self ; lève sur un id répété, une étape mal formée, ou une
        étape interactive porteuse d'un secret (le terminal hérité ne peut
        pas recevoir un stdin)."""
        seen = set()
        for step in self.all_steps():
            if not _ID_RE.match(step.id or ""):
                raise ValidationError("Invalid step id {id}", id=step.id)
            if step.id in seen:
                raise ValidationError("Duplicate step id {id}", id=step.id)
            seen.add(step.id)
            if step.kind not in STEP_KINDS:
                raise ValidationError(
                    "Unknown step kind {kind}: {id}",
                    kind=step.kind,
                    id=step.id,
                )
            if step.kind in ("run", "capture") and not step.argv:
                raise ValidationError(
                    "Step without a command: {id}", id=step.id
                )
            if step.kind in ("write", "capture") and step.write is None:
                raise ValidationError("Step without a file: {id}", id=step.id)
            if step.kind == "action" and not step.action:
                raise ValidationError(
                    "Step without an action: {id}", id=step.id
                )
            if step.interactive and step.secrets():
                raise ValidationError(
                    "An interactive step cannot carry a secret: {id}",
                    id=step.id,
                )
        return self

    def secrets(self) -> List[Secret]:
        found: List[Secret] = []
        for step in self.all_steps():
            for secret in step.secrets():
                _walk_secrets(secret, found)
        return found

    def needs_sudo(self) -> bool:
        return any(step.uses_sudo() for step in self.all_steps())

    def interactive(self) -> bool:
        return any(step.interactive for step in self.all_steps())

    def display_lines(self, translate=None) -> List[str]:
        """« [3] (sudo) Test the nginx configuration — $ nginx -t »…

        Chaque ligne passe par `redact` avec les secrets du plan, en plus du
        REDACTED que `display()` met déjà à leur place.
        """
        secrets = self.secrets()
        lines = []
        for index, step in enumerate(self.steps, 1):
            lines.append("[%d] %s" % (index, _step_line(step, translate)))
            for sub in step.on_failure:
                text = Message(
                    "On failure: {step}",
                    {"step": _step_line(sub, translate)},
                ).render(translate)
                lines.append("    " + text)
        return [redact(line, secrets) for line in lines]

    def to_json(self) -> Tuple[str, Dict[str, str]]:
        """(texte JSON sans aucune valeur secrète, {variable: valeur}).

        L'appelant passe le dict en ENVIRONNEMENT du processus qui relira le
        plan (`from_json`), jamais en argv.
        """
        refs: Dict[int, str] = {}
        values: Dict[str, str] = {}
        for secret in self.secrets():
            name = "%s%d" % (SECRET_ENV_PREFIX, len(refs) + 1)
            refs[id(secret)] = name
            values[name] = secret.reveal()
        data = {
            "schema": 1,
            "title": self.title,
            "target": self.target,
            "steps": [s.to_dict(refs) for s in self.steps],
            "warnings": [w.to_dict() for w in self.warnings],
            "config": self.config,
        }
        return json.dumps(data, indent=2, sort_keys=True), values

    @classmethod
    def from_json(cls, text: str, environ=None) -> "Plan":
        """Le plan relu ; chaque EL_DEPLOY_SECRET_<n> est RETIRÉ de
        `environ` (os.environ par défaut) à la lecture."""
        try:
            data = json.loads(text)
        except ValueError:
            raise ValidationError("Invalid plan file") from None
        if not isinstance(data, dict) or data.get("schema") != 1:
            raise ValidationError("Invalid plan file")
        names: List[str] = []
        _collect_refs(data.get("steps"), names)
        secrets: Dict[str, Secret] = {}
        for name in names:
            secret = pop_env_secret(name, environ, label=name)
            if secret is not None:
                secrets[name] = secret
        steps = [Step.from_dict(s, secrets) for s in data.get("steps") or []]
        plan = cls(
            title=data.get("title") or "",
            target=data.get("target") or "local",
            steps=steps,
            warnings=[
                Message.from_dict(w) for w in data.get("warnings") or []
            ],
            config=data.get("config"),
        )
        return plan.validate()


def _collect_refs(value, out: List[str]) -> None:
    if isinstance(value, dict):
        if SECRET_REF in value and isinstance(value[SECRET_REF], str):
            if value[SECRET_REF] not in out:
                out.append(value[SECRET_REF])
            return
        for item in value.values():
            _collect_refs(item, out)
    elif isinstance(value, list):
        for item in value:
            _collect_refs(item, out)


def _step_line(step: Step, translate=None) -> str:
    """« (sudo) Description — commande », suivie, au besoin, de la sonde
    qui la saute et de la mention du terminal."""
    desc = Message(step.description, dict(step.params)).render(translate)
    prefix = "(sudo) " if step.uses_sudo() else ""
    line = "%s%s — %s" % (prefix, desc, step.display())
    if step.skip_if:
        line += " " + Message(
            "[skipped if: {command}]", {"command": quote_argv(step.skip_if)}
        ).render(translate)
    if step.interactive:
        line += " " + Message("[in the terminal]").render(translate)
    return line


# --------------------------------------------------------------------------- #
# Réponses de l'utilisateur
# --------------------------------------------------------------------------- #
_UNSET = object()


@dataclass
class DeployConfig:
    """Toutes les réponses d'un déploiement ; l'entrée JSON de la CLI.

    None vaut « défaut » : `normalized(facts)` le remplit selon l'hôte,
    `validate(facts)` vérifie chaque champ par son validateur de `common`
    et rend les avertissements.
    """

    workspace: str
    mode: str = "docker"
    odoo_version: str = DEFAULT_ODOO_VERSION
    # docker
    image: Optional[str] = None
    build_local: bool = False
    checkout_root: Optional[str] = None
    config_method: str = "compose"
    compose_project: Optional[str] = None
    pip_extra_odoo: str = ""
    pip_extra_erplibre: str = ""
    init_cmd: str = ""
    mount_addons: bool = True
    db_image: str = DEFAULT_DB_IMAGE
    bind: Optional[str] = None
    # git
    git_url: str = DEFAULT_GIT_URL
    git_branch: Optional[str] = None
    run_mode: str = "systemd"
    service_name: Optional[str] = None
    service_user: Optional[str] = None
    install: bool = True
    # `install_os` : avec `install`, l'étape « install-os » (make
    # install_os) pose les dépendances système de compilation avant
    # l'installation d'Odoo ; faux par défaut, l'assistant et le menu
    # le proposent selon la sonde host.build
    install_os: bool = False
    db_name: Optional[str] = None
    # `without_demo` : la base qu'Odoo crée à son démarrage ne reçoit pas
    # les données de démonstration (« --without-demo=all », ou
    # `without_demo = all` dans odoo.conf) ; vrai pour `first_database()`
    without_demo: bool = False
    # réglages d'Odoo
    ports: Ports = field(default_factory=lambda: Ports(xmlrpcs=None))
    tuning: Optional[tuning.Tuning] = None
    proxy_mode: Optional[bool] = None
    dbfilter: Optional[str] = None
    list_db: Optional[bool] = None
    admin_passwd: Optional[Secret] = None
    # nginx / ssl / dns ; `install_nginx` : nginx sondé absent, le plan
    # l'installe (faux : un avertissement seulement)
    nginx: bool = False
    install_nginx: bool = True
    domains: List[str] = field(default_factory=list)
    ssl_mode: str = "none"
    cert_email: Optional[str] = None
    cert_staging: bool = False
    cert_path: Optional[str] = None
    key_path: Optional[str] = None
    cloudflare: Optional[certificate.CloudflareCredential] = None
    # jeton tapé pour écrire le .ini d'une source « ini » : le plan crée
    # (ou remplace) le fichier au lieu de le vérifier. Jamais sérialisé.
    cloudflare_token: Optional[Secret] = None
    dns_propagation_seconds: int = certificate.PROPAGATION_SECONDS
    dns_record: bool = False
    dns_ipv4: Optional[str] = None
    dns_ipv6: Optional[str] = None
    dns_proxied: bool = False
    # journal d'Odoo : `log_driver` en docker (None | "journald"),
    # `logfile` en git ; `log_handler` None laisse la clé intacte
    log_driver: Optional[str] = None
    logfile: Optional[str] = None
    log_handler: Optional[List[str]] = None
    # sécurité de l'hôte : None n'y touche pas
    firewall: Optional[firewall.FirewallConfig] = None
    fail2ban: Optional[fail2ban.Fail2banConfig] = None

    # -- défauts --------------------------------------------------------- #
    def normalized(
        self, facts: Optional["HostFacts"] = None
    ) -> "DeployConfig":
        """Une copie aux défauts remplis ; appeler deux fois ne change rien.

        « ~ » se développe avec le HOME de l'hôte cible (`facts.home`) :
        celui du moteur n'a pas de sens sur un hôte SSH.
        """
        cfg = replace(
            self,
            domains=[
                d.strip().lower().rstrip(".") for d in self.domains or []
            ],
            ports=(
                Ports.from_dict(self.ports.to_dict())
                if isinstance(self.ports, Ports)
                else Ports.from_dict(self.ports)
            ),
        )
        home = (getattr(facts, "home", "") or "") if facts else ""
        workspace = (cfg.workspace or "").strip()
        if workspace == "~" or workspace.startswith("~/"):
            if not home:
                raise ValidationError(
                    "Invalid workspace path: {path}", path=workspace
                )
            workspace = home.rstrip("/") + workspace[1:]
        cfg.workspace = check_workspace_path(workspace)
        name = posixpath.basename(cfg.workspace)
        target = (
            (getattr(facts, "target", "local") or "local")
            if facts
            else "local"
        )
        if cfg.mode == "docker":
            if not cfg.compose_project:
                cfg.compose_project = compose_project_name(name)
            if not cfg.checkout_root and target == "local":
                cfg.checkout_root = ENGINE_ROOT
            if not cfg.image and not cfg.build_local:
                cfg.image = dockerhub.default_image_for(
                    ENGINE_ROOT, cfg.odoo_version
                )
            if cfg.bind is None:
                cfg.bind = "127.0.0.1" if cfg.nginx else "0.0.0.0"
        if cfg.mode == "git":
            if not cfg.service_name:
                cfg.service_name = "erplibre_" + slug(name)
            if not cfg.service_user and facts is not None:
                cfg.service_user = getattr(facts, "user", None) or None
        if cfg.proxy_mode is None and cfg.nginx:
            cfg.proxy_mode = True
        if cfg.list_db is None:
            cfg.list_db = cfg.database_list()
        if cfg.ssl_mode == "certbot_dns" and cfg.cloudflare is None:
            cfg.cloudflare = certificate.CloudflareCredential()
        cfg._normalize_security()
        return cfg

    def _normalize_security(self) -> None:
        """Les corrections que le pare-feu et fail2ban demandent au
        workspace déployé, appliquées à sa propre config (décision 13).

        Pare-feu : Docker derrière nginx publié sur 127.0.0.1. fail2ban
        (prison Odoo) : proxy_mode derrière nginx, pilote journald en
        Docker, logfile en git premier plan ; un DNS mandaté (CDN) rend
        l'adresse vue par nginx inutilisable. Les sous-configs sont
        copiées : la config de l'appelant ne change pas.
        """
        if self.firewall is not None:
            self.firewall = firewall.FirewallConfig.from_dict(
                self.firewall.to_dict()
            )
            if (
                self.mode == "docker"
                and self.nginx
                and self.firewall.docker_bind_loopback
                and not firewall.is_loopback(self.bind)
            ):
                self.bind = "127.0.0.1"
        if self.fail2ban is None:
            return
        f2b = fail2ban.Fail2banConfig.from_dict(self.fail2ban.to_dict())
        self.fail2ban = f2b
        if self.dns_proxied:
            f2b.behind_cdn = True
        if not f2b.odoo:
            return
        if f2b.fix_proxy_mode and self.nginx:
            self.proxy_mode = True
        if not f2b.fix_log_source:
            return
        if self.mode == "docker":
            self.log_driver = "journald"
        elif self.run_mode == "foreground" and not self.logfile:
            self.logfile = fail2ban.default_logfile(self.workspace)

    def database_list(self) -> bool:
        """`list_db`, ou son défaut quand il vaut None.

        Le défaut est False en Docker méthode compose : le gestionnaire de
        bases y garderait le mot de passe maître de l'image. Ailleurs, il
        vaut True quand un mot de passe maître est donné ou qu'Odoo n'est
        pas exposé, False sinon : sans mot de passe à soi, le gestionnaire
        garderait celui de config.conf (« admin ») ou de l'image, et
        `validate` refuse cette combinaison dès qu'Odoo est exposé.
        """
        if self.list_db is not None:
            return bool(self.list_db)
        if self.mode == "docker" and self.config_method == "compose":
            return False
        return self.admin_passwd is not None or not self.exposed()

    def first_database(self) -> Optional[str]:
        """Le nom de la base qu'Odoo crée au premier démarrage d'un
        workspace Docker neuf, ou None.

        Un conteneur PostgreSQL neuf ne porte aucune base. Sans
        gestionnaire de bases (`database_list()` faux), sans `db_name` ni
        `dbfilter`, Odoo y démarrerait sans base et sans moyen d'en créer
        une. Le nom vient du répertoire du workspace ; « --database » (ou
        `db_name` de odoo.conf) fait créer la base absente par Odoo au
        démarrage. Le gestionnaire reste masqué : il garderait le mot de
        passe maître de l'image ou de odoo.conf.
        """
        if self.mode != "docker" or self.db_name or self.dbfilter:
            return None
        if self.database_list():
            return None
        return slug(posixpath.basename(self.workspace))[:63]

    def exposed(self) -> bool:
        """Vrai quand Odoo répond à d'autres que cette machine.

        nginx publie Odoo ; en Docker sans nginx, le port est publié sur
        `bind` (None vaut 0.0.0.0, le défaut de `normalized`) ; en git sans
        nginx, Odoo écoute sur toutes les interfaces (config.conf ne fixe
        pas http_interface).
        """
        if self.nginx:
            return True
        if self.mode == "docker":
            return (self.bind or "0.0.0.0") not in ("127.0.0.1", "::1")
        return True

    # -- vérification ---------------------------------------------------- #
    def validate(
        self, facts: Optional["HostFacts"] = None, strict_exposure: bool = True
    ) -> List[Message]:
        """Lève ValidationError sur une erreur, rend les avertissements.

        Chaque champ libre passe par son validateur avant d'atteindre un
        fichier, un argv ou un shell, même si un menu l'a déjà demandé.
        `strict_exposure=False` rend avertissement, et non erreur, le
        gestionnaire de bases exposé en méthode compose : une
        reconfiguration qui ne touche pas à list_db ne l'aggrave pas.
        """
        warnings: List[Message] = []
        check_workspace_path(self.workspace)
        if self.mode not in MODES:
            raise ValidationError(
                "Unknown deployment mode: {mode}", mode=self.mode
            )
        odoo_major(self.odoo_version)
        if not re.match(r"^\d+\.\d+$", str(self.odoo_version)):
            raise ValidationError(
                "Invalid Odoo version: {version}", version=self.odoo_version
            )
        self.ports.validate()
        target = (
            (getattr(facts, "target", "local") or "local")
            if facts
            else "local"
        )
        is_ssh = target.startswith("ssh:")
        if self.mode == "docker":
            self._validate_docker(facts, is_ssh, warnings, strict_exposure)
        else:
            self._validate_git(facts, warnings)
        if self.db_name is not None and self.db_name != "":
            if not _DB_NAME_RE.match(self.db_name):
                raise ValidationError(
                    "Invalid database name: {name}", name=self.db_name
                )
        if self.dbfilter is not None:
            check_line_value(self.dbfilter)
        if self.tuning is not None and self.tuning.queue_job is not None:
            self.tuning.queue_job.validate()
        if self.admin_passwd is not None and not isinstance(
            self.admin_passwd, Secret
        ):
            raise ValidationError("The master password must be a secret")
        if self.admin_passwd is not None:
            check_line_value(self.admin_passwd.reveal())
        if self.cloudflare_token is not None:
            if not isinstance(self.cloudflare_token, Secret):
                raise ValidationError("Invalid Cloudflare token")
            certificate.ini_content(self.cloudflare_token)
        self._validate_web(facts, warnings)
        self._validate_exposure(warnings, strict_exposure)
        self._validate_security()
        return warnings

    def _validate_security(self) -> None:
        if self.log_driver not in compose.LOG_DRIVERS:
            raise ValidationError(
                "Invalid log driver: {driver}", driver=self.log_driver
            )
        if self.logfile:
            check_abs_path(self.logfile)
        for handler in self.log_handler or []:
            check_line_value(str(handler))
        if self.firewall is not None:
            self.firewall.validate()
        if self.fail2ban is not None:
            self.fail2ban.validate()

    def _validate_exposure(self, warnings, strict_exposure: bool) -> None:
        """git et Docker méthode conf : un gestionnaire de bases sans mot de
        passe maître à soi garde celui de config.conf (« admin ») ou le
        défaut d'Odoo. Exposé, c'est une erreur (un avertissement quand
        `strict_exposure` est faux) ; local, un avertissement."""
        if not (
            self.database_list()
            and self.admin_passwd is None
            and (self.mode == "git" or self.config_method == "conf")
        ):
            return
        if self.exposed() and strict_exposure:
            raise ValidationError(
                "The database manager would be reachable with the"
                " default master password: set a master password or"
                " disable the database list"
            )
        warnings.append(
            Message(
                "The database manager is enabled without a master"
                " password of your own"
            )
        )

    def _validate_docker(
        self, facts, is_ssh: bool, warnings, strict_exposure: bool = True
    ) -> None:
        if self.config_method not in CONFIG_METHODS:
            raise ValidationError(
                "Invalid configuration method: {method}",
                method=self.config_method,
            )
        project = self.compose_project
        if project is not None and project != compose_project_name(project):
            raise ValidationError(
                "Invalid compose project name: {name}", name=project
            )
        if not self.build_local:
            self._validate_image()
        compose.check_image(self.db_image)
        for value in (
            self.pip_extra_odoo,
            self.pip_extra_erplibre,
            self.init_cmd,
        ):
            check_line_value(value or "")
        if self.bind is not None:
            check_ip(self.bind)
        if self.checkout_root is not None:
            check_workspace_path(self.checkout_root)
        if self.config_method == "compose":
            if self.admin_passwd is not None:
                raise ValidationError(
                    "The master password needs the odoo.conf method"
                )
            exposed = self.nginx or (self.bind or "127.0.0.1") != "127.0.0.1"
            if self.database_list() and exposed:
                key = (
                    "The database manager would be reachable with the image's"
                    " default master password: use the odoo.conf method or"
                    " disable the database list"
                )
                if strict_exposure:
                    raise ValidationError(key)
                warnings.append(Message(key))
        runtime = getattr(facts, "container_runtime", None) if facts else None
        if self.build_local:
            if facts is not None and runtime != "docker":
                raise ValidationError(
                    "A local build needs Docker on the target"
                )
            if is_ssh and not self.checkout_root:
                raise ValidationError(
                    "A local build on an SSH host needs the path of its"
                    " ERPLibre checkout"
                )
            warnings.append(
                Message("The local build refuses an unpublished commit")
            )
        if facts is not None and not getattr(facts, "compose_cmd", None):
            raise ValidationError("No compose command on the target")
        if runtime == "podman" and getattr(facts, "rootless", None):
            warnings.append(
                Message(
                    "restart: unless-stopped needs podman-restart.service"
                    " enabled and user lingering"
                )
            )

    def _validate_image(self) -> None:
        """Une image est donnée, sûre dans un argv, et son étiquette ne
        nomme pas une autre version d'Odoo que celle du workspace."""
        if not self.image:
            raise ValidationError(
                "No Docker image for Odoo {version}: choose a tag",
                version=self.odoo_version,
            )
        compose.check_image(self.image)
        if not dockerhub.image_matches(self.image, self.odoo_version):
            raise ValidationError(
                "The image {image} is built for Odoo {image_version},"
                " not {version}",
                image=self.image,
                image_version=dockerhub.image_odoo_version(self.image),
                version=self.odoo_version,
            )

    def _validate_git(self, facts, warnings) -> None:
        url = check_line_value(self.git_url or "")
        if not _GIT_URL_RE.match(url):
            raise ValidationError("Invalid git URL: {url}", url=url)
        if self.git_branch is not None:
            if not _BRANCH_RE.match(
                self.git_branch
            ) or self.git_branch.startswith("-"):
                raise ValidationError(
                    "Invalid git branch: {branch}", branch=self.git_branch
                )
        if self.run_mode not in RUN_MODES:
            raise ValidationError(
                "Invalid run mode: {mode}", mode=self.run_mode
            )
        if self.service_name is not None:
            check_unit_name(self.service_name)
        if self.service_user is not None:
            check_user_name(self.service_user)
            user = getattr(facts, "user", None) if facts else None
            if user and self.service_user != user:
                raise ValidationError(
                    "The service user must be the connecting user: {user}",
                    user=user,
                )
            if self.service_user == "root":
                warnings.append(Message("The service runs as root"))
        if (
            facts is not None
            and self.run_mode == "systemd"
            and getattr(facts, "postgresql_unit", None) is False
        ):
            warnings.append(
                Message(
                    "No PostgreSQL unit: the service will not wait for the"
                    " database"
                )
            )

    def _validate_web(self, facts, warnings) -> None:
        for domain in self.domains:
            if not is_valid_domain(domain):
                raise ValidationError(
                    "Invalid domain: {domain}", domain=domain
                )
        if self.ssl_mode not in nginx_vhost.SSL_MODES:
            raise ValidationError(
                "Unknown SSL mode: {mode}", mode=self.ssl_mode
            )
        if self.ssl_mode != "none" and not self.nginx:
            raise ValidationError("A certificate needs the nginx vhost")
        if self.nginx and not self.domains:
            raise ValidationError("At least one domain is required")
        if self.cert_email:
            check_email(self.cert_email)
        for path in (self.cert_path, self.key_path):
            if path is not None:
                check_abs_path(path)
        if self.cloudflare is not None:
            self.cloudflare.validate()
        seconds = self.dns_propagation_seconds
        if not isinstance(seconds, int) or not 0 <= seconds <= 3600:
            raise ValidationError(
                "Invalid propagation delay: {value}", value=seconds
            )
        if self.dns_record:
            if self.cloudflare is None:
                raise ValidationError(
                    "A DNS record needs a Cloudflare credential"
                )
            if not self.domains:
                raise ValidationError("At least one domain is required")
        if self.dns_ipv4:
            check_ip(self.dns_ipv4, 4)
        if self.dns_ipv6 and self.dns_ipv6 != "auto":
            check_ip(self.dns_ipv6, 6)
        if self.nginx:
            vhost_spec(self, facts)
        if self.ssl_mode != "none":
            _cert_request(self).validate()
            if facts is not None:
                warnings.extend(
                    certificate.certbot_warnings(facts, self.ssl_mode)
                )

    # -- sérialisation --------------------------------------------------- #
    def to_dict(self) -> dict:
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        data["ports"] = self.ports.to_dict()
        data["tuning"] = self.tuning.to_dict() if self.tuning else None
        data["cloudflare"] = (
            self.cloudflare.to_dict() if self.cloudflare else None
        )
        data["admin_passwd"] = (
            self.admin_passwd.to_ref() if self.admin_passwd else None
        )
        data["cloudflare_token"] = None
        data["domains"] = list(self.domains)
        data["log_handler"] = (
            None if self.log_handler is None else list(self.log_handler)
        )
        data["firewall"] = self.firewall.to_dict() if self.firewall else None
        data["fail2ban"] = self.fail2ban.to_dict() if self.fail2ban else None
        return data

    @classmethod
    def from_dict(
        cls, data: dict, secrets: Optional[Dict[str, Secret]] = None
    ):
        """La config lue d'un dict JSON. Un secret n'y figure jamais en
        clair : `admin_passwd` vient de `secrets["admin_passwd"]`."""
        data = dict(data or {})
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValidationError(
                "Unknown configuration field: {name}", name=", ".join(unknown)
            )
        if "workspace" not in data or not data["workspace"]:
            raise ValidationError("The workspace path is required")
        passwd = data.pop("admin_passwd", None)
        if passwd is not None and not (
            isinstance(passwd, dict) and "secret" in passwd
        ):
            raise ValidationError(
                "A secret cannot be given in the configuration: {name}",
                name="admin_passwd",
            )
        data["admin_passwd"] = (secrets or {}).get("admin_passwd")
        if data.pop("cloudflare_token", None) is not None:
            raise ValidationError(
                "A secret cannot be given in the configuration: {name}",
                name="cloudflare_token",
            )
        if "ports" in data:
            data["ports"] = (
                data["ports"]
                if isinstance(data["ports"], Ports)
                else Ports.from_dict(
                    {"xmlrpcs": None, **(data["ports"] or {})}
                )
            )
        if isinstance(data.get("tuning"), dict):
            data["tuning"] = tuning.Tuning.from_dict(data["tuning"])
        if isinstance(data.get("cloudflare"), dict):
            data["cloudflare"] = certificate.CloudflareCredential.from_dict(
                data["cloudflare"]
            )
        if "domains" in data:
            data["domains"] = list(data["domains"] or [])
        if isinstance(data.get("firewall"), dict):
            data["firewall"] = firewall.FirewallConfig.from_dict(
                data["firewall"]
            )
        if isinstance(data.get("fail2ban"), dict):
            data["fail2ban"] = fail2ban.Fail2banConfig.from_dict(
                data["fail2ban"]
            )
        if data.get("log_handler") is not None:
            data["log_handler"] = [str(h) for h in data["log_handler"]]
        return cls(**data)


def suggest_domains(domains: List[str]) -> List[str]:
    """Les domaines, l'apex ajouté après chaque « *.X » dont X manque.

    C'est la réponse par défaut des menus : un joker ne couvre pas son
    apex, et l'utilisateur peut encore le retirer.
    """
    out: List[str] = []
    for domain in domains:
        domain = domain.strip().lower()
        if domain and domain not in out:
            out.append(domain)
        if is_wildcard(domain):
            apex = base_domain(domain)
            if apex not in domains and apex not in out:
                out.append(apex)
    return out


# --------------------------------------------------------------------------- #
# Vérifications croisées
# --------------------------------------------------------------------------- #
def check_ports(
    ports: Ports,
    facts: "HostFacts",
    others: Optional[Dict[int, str]],
    own: Optional[Ports] = None,
) -> List[Message]:
    """Les conflits : un port déjà écouté sur la cible (hors ceux du
    workspace lui-même, `own`) ou déclaré par un autre workspace."""
    mine = set(own.values()) if own is not None else set()
    listening = set(getattr(facts, "listening", None) or [])
    messages = []
    for role, port in ports.as_dict().items():
        if port is None:
            continue
        if port in (others or {}):
            messages.append(
                Message(
                    "Port {port} ({role}) is already declared by {path}",
                    {"port": port, "role": role, "path": others[port]},
                )
            )
        elif port in listening and port not in mine:
            messages.append(
                Message(
                    "Port {port} ({role}) is already listening on the target",
                    {"port": port, "role": role},
                )
            )
    return messages


def _raise_conflicts(messages: List[Message]) -> None:
    if messages:
        first = messages[0]
        raise ValidationError(first.key, **first.params)


def _own_ports(record) -> Optional[Ports]:
    if record is None:
        return None
    values = dict(getattr(record, "ports", None) or {})
    try:
        return Ports.from_dict({"xmlrpcs": None, **values})
    except (TypeError, ValueError):
        return None


def _check_same_mode(cfg: DeployConfig, record) -> None:
    """Lève quand `record` (le workspace déjà présent à ce chemin) est d'un
    autre mode que `cfg`.

    Les ports d'un workspace existant sont exemptés de `check_ports` : sans
    ce refus, un déploiement Docker par-dessus un checkout git réécrirait
    son docker-compose.yml suivi et son marqueur (que `detect_mode` lit en
    premier) avant que compose up n'échoue sur les ports du service git.
    Un mode inconnu ou absent ne lève pas.
    """
    existing = getattr(record, "mode", None) if record is not None else None
    if existing in MODES and existing != cfg.mode:
        raise ValidationError(
            "The workspace {path} is already a {mode} deployment: choose"
            " another directory",
            path=cfg.workspace,
            mode=existing,
        )


def check_names(cfg: DeployConfig, names: Dict[str, Dict[str, str]]) -> None:
    """Lève quand le projet compose, l'unité ou le nom nginx du workspace
    est déjà pris par un autre (`workspace.collect_names(…, exclude=ws)`)."""
    wanted = []
    if cfg.mode == "docker" and cfg.compose_project:
        wanted.append(("project", cfg.compose_project))
    if cfg.mode == "git" and cfg.run_mode == "systemd" and cfg.service_name:
        unit = cfg.service_name
        wanted.append(("unit", unit))
        wanted.append(("unit", unit + ".service"))
    if cfg.nginx and cfg.domains:
        wanted.append(("nginx", slug(cfg.domains[0])))
    for kind, name in wanted:
        path = (names or {}).get(kind, {}).get(name)
        if path and path != cfg.workspace:
            raise ValidationError(
                "{kind} name {name} is already used by {path}",
                kind=kind,
                name=name,
                path=path,
            )


def queue_job_warnings(cfg: DeployConfig, records) -> List[Message]:
    """Deux jobrunners sur le même PostgreSQL traitent les mêmes bases :
    un workspace git avec queue_job et sans db_name le signale."""
    if cfg.mode != "git" or cfg.db_name:
        return []
    if cfg.tuning is None or not cfg.tuning.queue_job_enabled:
        return []
    for record in records or []:
        if record.path == cfg.workspace or record.mode != "git":
            continue
        if (record.queue_job or {}).get("enabled"):
            return [
                Message(
                    "Several queue_job runners watch the same PostgreSQL:"
                    " set db_name"
                )
            ]
    return []


# --------------------------------------------------------------------------- #
# Petits constructeurs
# --------------------------------------------------------------------------- #
def engine_sudo(facts) -> bool:
    """Vrai quand le moteur de conteneurs ne répond qu'avec sudo.

    `HostFacts.engine_sudo` quand la sonde le fournit ; sinon, Docker qui a
    refusé l'utilisateur. Podman et Docker sans root n'ont jamais sudo :
    leur magasin root est un autre magasin.
    """
    value = getattr(facts, "engine_sudo", None)
    if value is not None:
        return bool(value)
    if getattr(facts, "rootless", None):
        return False
    runtime = getattr(facts, "container_runtime", None)
    if runtime not in (None, "docker"):
        return False
    return getattr(facts, "docker_without_sudo", None) is False


def _ident(obj) -> Dict[str, object]:
    """Les champs qu'un constructeur de service tire d'une config ou d'un
    enregistrement de workspace."""
    if isinstance(obj, DeployConfig):
        return {
            "path": obj.workspace,
            "mode": obj.mode,
            "project": obj.compose_project,
            "unit": obj.service_name,
            "user_scope": False,
            "run_mode": obj.run_mode,
            "http": obj.ports.http,
        }
    service = getattr(obj, "service", None) or {}
    unit = service.get("unit") if isinstance(service, dict) else None
    scope = service.get("scope") if isinstance(service, dict) else None
    ports = getattr(obj, "ports", None) or {}
    return {
        "path": obj.path,
        "mode": obj.mode,
        "project": getattr(obj, "compose_project", None),
        "unit": unit,
        "user_scope": scope == "user",
        "run_mode": getattr(obj, "run_mode", None)
        or ("systemd" if unit else "foreground"),
        "http": ports.get("http"),
    }


def compose_argv(cfg_or_record, facts, *args) -> List[str]:
    """`<compose> -f docker-compose.yml -p <projet> <args>`, lancé avec
    cwd=<workspace> (podman-compose n'a pas --project-directory)."""
    info = _ident(cfg_or_record)
    cmd = getattr(facts, "compose_cmd", None)
    if not cmd:
        raise ValidationError("No compose command on the target")
    project = info["project"] or compose_project_name(
        posixpath.basename(str(info["path"]))
    )
    return list(cmd) + ["-f", "docker-compose.yml", "-p", project] + list(args)


def engine_env(facts) -> Dict[str, str]:
    """L'environnement d'une commande qui parle au moteur de conteneurs :
    DOCKER_HOST quand la sonde en a trouvé un (Docker sans root dont seul
    le socket de l'utilisateur répond), rien sinon. Va de pair avec
    `engine_sudo`."""
    docker_host = getattr(facts, "docker_host", None)
    return {"DOCKER_HOST": docker_host} if docker_host else {}


def _compose_step(step_id, description, obj, facts, *args, **kw) -> Step:
    return Step(
        id=step_id,
        description=description,
        argv=compose_argv(obj, facts, *args),
        cwd=_ident(obj)["path"],
        env=engine_env(facts),
        needs_sudo=engine_sudo(facts),
        **kw,
    )


def _message_step(step_id: str, key: str, **params) -> Step:
    return Step(
        id=step_id,
        description=key,
        params=dict(params),
        kind="message",
        action_args={"message": Message(key, dict(params)).to_dict()},
    )


def render_unit(
    *, user: str, group: str, workspace: str, postgresql: bool
) -> str:
    """Le texte de l'unité systemd d'un workspace git."""
    check_user_name(user)
    check_user_name(group)
    workspace = check_workspace_path(workspace)
    return UNIT_TEMPLATE.format(
        workspace=workspace,
        user=user,
        group=group,
        ident="erplibre_" + slug(posixpath.basename(workspace)),
        requires="Requires=postgresql.service\n" if postgresql else "",
        after_pg=" postgresql.service" if postgresql else "",
    )


def read_engine_file(relative: str) -> str:
    """Un fichier du checkout du MOTEUR (pas de la cible), lu au plan."""
    path = os.path.join(ENGINE_ROOT, relative)
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        from .common import ProbeError

        raise ProbeError("Cannot read {path}", path=path) from None


def _admin_hash(cfg: DeployConfig) -> Optional[str]:
    if cfg.admin_passwd is None:
        return None
    return odoo_conf.hash_admin_passwd(cfg.admin_passwd)


def _queue_job_channels(tun) -> Optional[str]:
    if tun is not None and tun.queue_job_enabled:
        return tun.queue_job.channels
    return None


def _compose_spec(cfg: DeployConfig, facts, image: str) -> compose.ComposeSpec:
    odoo_args: List[str] = []
    channels = None
    qj_host = qj_port = None
    if cfg.config_method == "compose":
        odoo_args = compose.odoo_args(
            tuning=cfg.tuning,
            proxy_mode=bool(cfg.proxy_mode),
            dbfilter=cfg.dbfilter,
            list_db=cfg.database_list(),
            db_name=cfg.db_name,
            without_demo=cfg.without_demo,
            log_handler=cfg.log_handler,
        )
        channels = _queue_job_channels(cfg.tuning)
        if channels is not None:
            qj_host = cfg.tuning.queue_job.host or None
            qj_port = cfg.tuning.queue_job.port or None
    return compose.ComposeSpec(
        project=cfg.compose_project,
        image=image,
        odoo_version=cfg.odoo_version,
        ports=cfg.ports,
        bind=cfg.bind or "127.0.0.1",
        config_method=cfg.config_method,
        odoo_args=odoo_args,
        queue_job_channels=channels,
        queue_job_host=qj_host,
        queue_job_port=qj_port,
        db_image=cfg.db_image,
        pip_extra_odoo=cfg.pip_extra_odoo,
        pip_extra_erplibre=cfg.pip_extra_erplibre,
        init_cmd=cfg.init_cmd,
        mount_addons=cfg.mount_addons,
        selinux_label=getattr(facts, "selinux", None) == "enforcing",
        log_driver=cfg.log_driver,
    ).validate()


def _seed_argv(facts, image: str) -> List[str]:
    """L'argv qui imprime le odoo.conf de l'image.

    Une image construite sur place n'a de nom qu'à l'application :
    l'argv porte alors IMAGE_PLACEHOLDER, que l'exécuteur remplace par
    ctx["image"]. seed_conf_argv refuse ce marqueur, d'où un nom
    provisoire remplacé ensuite à sa place (l'avant-dernier mot).
    """
    cmd = getattr(facts, "container_cmd", None) or ["docker"]
    if image != compose.IMAGE_PLACEHOLDER:
        return compose.seed_conf_argv(cmd, image)
    argv = compose.seed_conf_argv(cmd, "erplibre")
    argv[-2] = compose.IMAGE_PLACEHOLDER
    return argv


def _marker_step(cfg: DeployConfig) -> Step:
    common_fields = {
        "mode": cfg.mode,
        "odoo_version": cfg.odoo_version,
        "domains": list(cfg.domains) or None,
        "ssl_mode": cfg.ssl_mode,
        "cert_name": (
            nginx_vhost.cert_name(cfg.domains)
            if cfg.domains and cfg.ssl_mode in nginx_vhost.CERTBOT_MODES
            else None
        ),
    }
    if cfg.mode == "docker":
        common_fields.update(
            config_method=cfg.config_method,
            compose_project=cfg.compose_project,
        )
    else:
        common_fields.update(
            run_mode=cfg.run_mode,
            service=cfg.service_name if cfg.run_mode == "systemd" else None,
        )
    return Step(
        id="marker-write",
        description="Write the workspace marker",
        kind="write",
        write=FileWrite(
            path=cfg.workspace + "/.erplibre-deploy.json",
            content=marker_content(**common_fields),
            mode=0o644,
        ),
    )


# --------------------------------------------------------------------------- #
# Workspace Docker
# --------------------------------------------------------------------------- #
def plan_workspace_docker(cfg: DeployConfig, facts, record=None) -> List[Step]:
    """Les étapes d'un workspace Docker, jusqu'à `compose up -d`.

    `record` (workspace déjà présent) : un docker-compose.yml modifié à la
    main n'est jamais réécrit, le constructeur refuse.
    """
    ws = cfg.workspace
    if (
        record is not None
        and getattr(record, "compose_managed", None) is False
    ):
        raise ValidationError(
            "docker-compose.yml was edited by hand: reconfigure only changes"
            " .env"
        )
    image = compose.IMAGE_PLACEHOLDER if cfg.build_local else cfg.image
    spec = _compose_spec(cfg, facts, image)
    addons = "%s/odoo%s/addons/addons" % (ws, cfg.odoo_version)
    steps = [
        Step(
            id="ws-mkdir",
            description="Create the workspace {path}",
            params={"path": ws},
            argv=["mkdir", "-p", ws, addons],
        )
    ]
    if cfg.build_local:
        checkout = cfg.checkout_root
        # --build_only : ni réécriture du docker-compose.yml suivi du
        # checkout, ni « docker compose up -d » de sa pile par défaut, qui
        # prendrait les ports publiés sur toutes les interfaces. Un
        # docker_build.sh qui ne connaît pas l'option l'ignorerait en
        # silence : l'étape qui précède le vérifie. Le script appelle
        # « docker » lui-même : il reçoit le sudo et le DOCKER_HOST des
        # étapes compose, faute de quoi il parlerait à un autre démon ou
        # serait refusé sur son socket.
        script = "./" + BUILD_SCRIPT_REL
        steps.append(
            Step(
                id="docker-build-check",
                description="Check that {path} builds without starting its"
                " own containers",
                params={"path": checkout},
                argv=["grep", "-qF", "--", BUILD_ONLY_FLAG, script],
                cwd=checkout,
            )
        )
        steps.append(
            Step(
                id="docker-build",
                description="Build the Docker image from {path}",
                params={"path": checkout},
                argv=[
                    script,
                    "--odoo_%d" % odoo_major(cfg.odoo_version),
                    BUILD_ONLY_FLAG,
                ],
                cwd=checkout,
                env=engine_env(facts),
                needs_sudo=engine_sudo(facts),
                interactive=True,
            )
        )
        steps.append(
            Step(
                id="build-image-ref",
                description="Name the locally built image",
                kind="action",
                action="build.image_ref",
                action_args={
                    "checkout": checkout,
                    "odoo_version": cfg.odoo_version,
                },
            )
        )
    steps.append(
        Step(
            id="entrypoint-copy",
            description="Copy the pip extras entrypoint",
            kind="write",
            write=FileWrite(
                path=ws + "/entrypoint_pip_extra.sh",
                content=read_engine_file(ENTRYPOINT_REL),
                mode=0o755,
            ),
        )
    )
    steps.append(
        Step(
            id="env-write",
            description="Create .env with a new database password",
            kind="write",
            write=FileWrite(
                path=ws + "/.env",
                content=compose.render_env(
                    spec, compose.generate_db_password()
                ),
                mode=0o600,
                backup=False,
                unless_exists=True,
            ),
        )
    )
    steps.append(
        Step(
            id="env-update",
            description="Update the settings in .env",
            kind="action",
            action="env.update",
            action_args={
                "path": ws + "/.env",
                "values": compose.env_values(spec),
            },
        )
    )
    steps.append(
        Step(
            id="compose-write",
            description="Write docker-compose.yml",
            kind="write",
            write=FileWrite(
                path=ws + "/docker-compose.yml",
                content=compose.render_compose(spec),
                mode=0o644,
            ),
        )
    )
    steps.append(_marker_step(cfg))
    if not cfg.build_local:
        steps.append(
            _compose_step(
                "compose-pull",
                "Pull the Docker images",
                cfg,
                facts,
                "pull",
                timeout=None,
            )
        )
    if cfg.config_method == "conf":
        steps.append(
            Step(
                id="conf-seed",
                description="Copy the image's odoo.conf into the workspace",
                kind="capture",
                argv=_seed_argv(facts, image),
                env=engine_env(facts),
                needs_sudo=engine_sudo(facts),
                write=FileWrite(
                    path=ws + "/odoo.conf",
                    content="",
                    mode=0o644,
                    unless_exists=True,
                ),
            )
        )
        edit = odoo_conf.build_edit(
            odoo_version=cfg.odoo_version,
            tuning=cfg.tuning,
            proxy_mode=cfg.proxy_mode,
            dbfilter=cfg.dbfilter,
            list_db=cfg.database_list(),
            admin_passwd_hash=_admin_hash(cfg),
            db_name=cfg.db_name,
            without_demo=cfg.without_demo,
            docker_internal=True,
            log_handler=cfg.log_handler,
        )
        steps.append(_conf_edit_step(ws + "/odoo.conf", edit))
    steps.append(
        _compose_step(
            "compose-up", "Start the containers", cfg, facts, "up", "-d"
        )
    )
    return steps


def _conf_edit_step(path: str, edit, step_id: str = "conf-edit") -> Step:
    return Step(
        id=step_id,
        description="Edit {path}",
        params={"path": path},
        kind="action",
        action="odoo_conf.edit",
        action_args={
            "path": path,
            "edit": edit.to_dict(),
            "describe": edit.describe(),
        },
    )


def _logfile_steps(logfile: str, user: str, group: Optional[str]):
    """Le répertoire puis le fichier du journal d'Odoo, à l'utilisateur
    du service, avant qu'Odoo ne démarre.

    Un répertoire qui existe déjà n'est pas touché (`install -d` en
    changerait le mode et le propriétaire) ; le fichier est créé vide
    pour que `fail2ban-client -t` trouve la source de la prison avant le
    premier démarrage.
    """
    logfile = check_abs_path(logfile)
    user = check_user_name(user)
    group = check_user_name(group or user)
    directory = posixpath.dirname(logfile)
    return [
        Step(
            id="logdir",
            description="Create the Odoo log directory",
            argv=[
                "install",
                "-d",
                "-m",
                "0750",
                "-o",
                user,
                "-g",
                group,
                directory,
            ],
            needs_sudo=True,
            skip_if=["test", "-d", directory],
        ),
        Step(
            id="logfile-touch",
            description="Create the Odoo log file",
            argv=[
                "install",
                "-m",
                "0640",
                "-o",
                user,
                "-g",
                group,
                "/dev/null",
                logfile,
            ],
            needs_sudo=True,
            skip_if=["test", "-e", logfile],
        ),
    ]


# --------------------------------------------------------------------------- #
# Workspace git
# --------------------------------------------------------------------------- #
# Passage d'un workspace git existant sur une branche : la branche est
# d'abord ramenée d'origin par une refspec explicite (un clone
# `--single-branch` ne la connaît pas), puis `git switch` vers la branche
# locale, ou crée celle-ci depuis origin. Sur un tel clone, `--track`
# refuse une branche distante hors de sa refspec : le suivi est posé par
# `git config` (branch.<nom>.remote/merge), que `git pull` relit. Un
# changement local que la branche écraserait fait échouer `git switch` :
# le plan s'arrête sans rien toucher (ni --force ni remisage). Le chemin
# et la branche ne sont que des arguments positionnels.
SWITCH_SCRIPT = (
    'git -C "$1" fetch -- origin "+refs/heads/$2:refs/remotes/origin/$2"'
    ' && { git -C "$1" switch -- "$2" 2>/dev/null'
    ' || { git -C "$1" switch --no-track -c "$2" "origin/$2"'
    ' && git -C "$1" config "branch.$2.remote" origin'
    ' && git -C "$1" config "branch.$2.merge" "refs/heads/$2"; }; }'
)
# Déjà sur la branche (un clone neuf fait avec --branch) : rien à faire.
SWITCH_DONE_SCRIPT = (
    'test "$(git -C "$1" symbolic-ref --short -q HEAD)" = "$2"'
)


def _git_prompt_kw(url: str) -> Dict[str, object]:
    """Les options d'une étape git qui contacte `url`.

    git et ssh lisent une invite sur /dev/tty, pas sur stdin : lancée
    sous l'écran de l'assistant, elle s'écrirait par-dessus. Une URL git@
    passe par ssh, qui peut demander une phrase de passe ou faire
    accepter une clé d'hôte : l'étape est interactive, donc lancée au
    terminal. Une URL https ne demande rien au terminal
    (GIT_TERMINAL_PROMPT=0) : un dépôt privé échoue au lieu d'attendre,
    et un assistant d'identification configuré sert encore.
    """
    if (url or "").startswith("git@"):
        return {"interactive": True}
    return {"env": {"GIT_TERMINAL_PROMPT": "0"}}


# La commande de la cible « make install_os »
# (conf/make.installation.Makefile), lancée par python3 sans make : sur un
# hôte sans make, c'est elle qui le pose avant « make install_odoo_N ».
# python3 est déjà exigé par le mode git.
INSTALL_OS_ARGV = (
    "python3",
    "./script/version/update_env_version.py",
    "--install",
)


def plan_workspace_git(cfg: DeployConfig, facts, record=None) -> List[Step]:
    """Les étapes d'un workspace git clone, jusqu'au service démarré.

    `record` (workspace déjà présent) : le service, peut-être déjà actif,
    est activé puis redémarré (`systemctl restart`), pour qu'Odoo relise
    config.conf et le code ; `enable --now` ne touche pas une unité qui
    tourne. Sans `record`, `enable --now` le démarre.

    Avec `cfg.git_branch`, l'étape « git-switch » suit le clone : un
    workspace existant passe sur la branche demandée, et l'installation
    qui suit le reconstruit pour elle. Avec `cfg.install` et
    `cfg.install_os`, « install-os » (ce que lance make install_os, sans
    make) précède « install » : pip compile ce qu'aucun wheel ne fournit
    pour l'hôte.
    """
    ws = cfg.workspace
    major = odoo_major(cfg.odoo_version)
    clone = ["git", "clone"]
    if cfg.git_branch:
        clone += ["--branch", cfg.git_branch]
    clone += ["--", cfg.git_url, ws]
    steps = [
        Step(
            id="git-clone",
            description="Clone ERPLibre into {path}",
            params={"path": ws},
            argv=clone,
            skip_if=["test", "-e", ws + "/.git"],
            **_git_prompt_kw(cfg.git_url),
        )
    ]
    if cfg.git_branch:
        branch = cfg.git_branch
        steps.append(
            Step(
                id="git-switch",
                description="Switch {path} to branch {branch}",
                params={"path": ws, "branch": branch},
                argv=["sh", "-c", SWITCH_SCRIPT, "sh", ws, branch],
                skip_if=["sh", "-c", SWITCH_DONE_SCRIPT, "sh", ws, branch],
                **_git_prompt_kw(cfg.git_url),
            )
        )
    if cfg.install and cfg.install_os:
        # Les scripts de distribution appellent sudo eux-mêmes : l'étape
        # passe au terminal, où sudo peut demander son mot de passe.
        # INSTALL_OS_ARGV est ce que lance la cible make install_os, sans
        # passer par make : make fait partie des outils que l'étape pose.
        steps.append(
            Step(
                id="install-os",
                description=(
                    "Install the system build dependencies (make install_os)"
                ),
                argv=list(INSTALL_OS_ARGV),
                cwd=ws,
                interactive=True,
                timeout=None,
            )
        )
    if cfg.install:
        steps.append(
            Step(
                id="install",
                description="Install Odoo {version}",
                params={"version": cfg.odoo_version},
                argv=["make", "install_odoo_%d" % major],
                cwd=ws,
                interactive=True,
                timeout=None,
            )
        )
    edit = odoo_conf.build_edit(
        odoo_version=cfg.odoo_version,
        ports=cfg.ports,
        tuning=cfg.tuning,
        proxy_mode=cfg.proxy_mode,
        http_interface="127.0.0.1" if cfg.nginx else None,
        dbfilter=cfg.dbfilter,
        list_db=cfg.database_list(),
        admin_passwd_hash=_admin_hash(cfg),
        db_name=cfg.db_name,
        without_demo=cfg.without_demo,
        logfile=cfg.logfile or None,
        log_handler=cfg.log_handler,
    )
    if cfg.logfile:
        steps.extend(
            _logfile_steps(
                cfg.logfile,
                cfg.service_user or getattr(facts, "user", ""),
                getattr(facts, "group", None),
            )
        )
    steps.append(_conf_edit_step(ws + "/config.conf", edit))
    steps.append(_marker_step(cfg))
    if cfg.run_mode == "systemd":
        unit = cfg.service_name
        user = cfg.service_user or getattr(facts, "user", "")
        group = getattr(facts, "group", None) or user
        steps.append(
            Step(
                id="unit-write",
                description="Write the systemd unit {unit}",
                params={"unit": unit},
                kind="write",
                write=FileWrite(
                    path="%s/%s.service" % (UNIT_DIR, unit),
                    content=render_unit(
                        user=user,
                        group=group,
                        workspace=ws,
                        postgresql=bool(
                            getattr(facts, "postgresql_unit", False)
                        ),
                    ),
                    mode=0o644,
                    owner="root:root",
                    sudo=True,
                ),
            )
        )
        steps.append(
            Step(
                id="unit-reload",
                description="Reload systemd",
                argv=["systemctl", "daemon-reload"],
                needs_sudo=True,
            )
        )
        if record is None:
            steps.append(
                Step(
                    id="unit-enable",
                    description="Enable and start {unit}",
                    params={"unit": unit},
                    argv=["systemctl", "enable", "--now", unit],
                    needs_sudo=True,
                )
            )
        else:
            steps.append(
                Step(
                    id="unit-enable",
                    description="Enable {unit}",
                    params={"unit": unit},
                    argv=["systemctl", "enable", unit],
                    needs_sudo=True,
                )
            )
            steps.append(
                Step(
                    id="service-restart",
                    description="Restart {unit}",
                    params={"unit": unit},
                    argv=["systemctl", "restart", unit],
                    needs_sudo=True,
                )
            )
    return steps


# --------------------------------------------------------------------------- #
# Déploiement complet
# --------------------------------------------------------------------------- #
def plan_deploy(
    cfg: DeployConfig,
    facts,
    others: Optional[Dict[int, str]] = None,
    names=None,
    token: Optional[Secret] = None,
    record=None,
    nginx_index=None,
    security: Optional["HostSecurity"] = None,
    records: Optional[list] = None,
    defer_security: bool = False,
) -> Plan:
    """Le plan d'un nouveau workspace (ou d'un redéploiement par-dessus).

    Un port en conflit lève, sauf s'il appartient déjà au workspace
    (`record.ports`, quand il existe). Un `record` d'un autre mode lève
    aussi (`_check_same_mode`). Sans `record`, un workspace Docker sans
    gestionnaire de bases reçoit `first_database()` pour `db_name`, que
    les avertissements annoncent. `token` : le jeton Cloudflare résolu
    par l'appelant pour les sources kdbx et env. `cfg.firewall` et
    `cfg.fail2ban` ajoutent, après le web, le pare-feu puis fail2ban :
    ils exigent `security` (l'état de l'hôte lu avec sudo) et `records`
    (les autres workspaces, seulement signalés s'ils ont une correction à
    faire).

    `defer_security` : l'aperçu d'un écran qui ne peut pas demander le mot
    de passe sudo. Sans état lu avec sudo, le pare-feu et fail2ban y sont
    remplacés par une étape interactive qui l'annonce : le plan part au
    terminal, qui relit l'état avec sudo et reconstruit le plan complet.
    """
    deferred = (
        defer_security
        and bool(cfg.firewall or cfg.fail2ban)
        and (security is None or security.firewall.privileged is not True)
    )
    if (cfg.firewall or cfg.fail2ban) and security is None and not deferred:
        raise ValidationError("Read the host security state first")
    cfg = cfg.normalized(facts)
    first = cfg.first_database() if record is None else None
    if first:
        cfg.db_name = first
        cfg.without_demo = True
    elif record is not None and cfg.mode == "docker" and not cfg.db_name:
        # Un redéploiement garde la base que le workspace nomme déjà, et sa
        # démo désactivée : une reprise après un premier déploiement arrêté
        # avant le démarrage d'Odoo crée encore cette base, sans démo.
        cfg.db_name = getattr(record, "db_name", None) or None
        cfg.without_demo = cfg.without_demo or bool(
            getattr(record, "without_demo", False)
        )
    warnings = cfg.validate(facts)
    if first:
        warnings.append(
            Message(
                "Odoo creates the database {name} at its first start, without"
                " demo data; its login is admin, password admin: change it at"
                " the first login. The database manager stays hidden",
                {"name": first},
            )
        )
    _check_same_mode(cfg, record)
    _raise_conflicts(check_ports(cfg.ports, facts, others, _own_ports(record)))
    if names:
        check_names(cfg, names)
    if cfg.mode == "docker":
        steps = plan_workspace_docker(cfg, facts, record=record)
    else:
        steps = plan_workspace_git(cfg, facts, record=record)
        if cfg.run_mode == "foreground":
            steps.append(
                _message_step(
                    "start-hint", "Foreground mode: start Odoo with Start"
                )
            )
    if cfg.nginx:
        web = plan_web(cfg, facts, token=token, nginx_index=nginx_index)
        # Les vérifications qui ne dépendent pas du workspace passent en
        # tête : une configuration nginx déjà cassée ou un .ini Cloudflare
        # absent arrête le plan avant qu'Odoo soit déployé, au lieu de le
        # laisser déployé sans vhost ni certificat.
        early = [s for s in web if _web_early(s)]
        steps = early + steps + [s for s in web if not _web_early(s)]
        warnings.extend(web_warnings(cfg, facts, nginx_index))
    ruleset = None
    if deferred:
        steps.append(
            Step(
                id="security-deferred",
                description="Plan the firewall and fail2ban with sudo",
                kind="message",
                interactive=True,
                action_args={
                    "message": Message(
                        "The firewall and fail2ban steps need the host state"
                        " read with sudo: they are planned and shown in the"
                        " terminal before anything runs"
                    ).to_dict()
                },
            )
        )
    elif cfg.firewall is not None:
        more, notes, ruleset = firewall_steps(
            cfg.firewall,
            facts,
            security,
            records,
            pending=cfg,
            fix_others=False,
        )
        steps += more
        warnings += notes
    if cfg.fail2ban is not None and not deferred:
        more, notes = fail2ban_steps(
            cfg.fail2ban,
            facts,
            security,
            records,
            pending=cfg,
            fix_others=False,
            backend=ruleset.backend if ruleset is not None else None,
            ruleset=ruleset,
        )
        steps += more
        warnings += notes
    return Plan(
        title="Deploy a workspace",
        target=getattr(facts, "target", "local") or "local",
        steps=steps,
        warnings=warnings,
        config=cfg.to_dict(),
    ).validate()


# --------------------------------------------------------------------------- #
# Reconfiguration
# --------------------------------------------------------------------------- #
def config_from_record(record) -> DeployConfig:
    """La config qu'un workspace découvert décrit, pour le reconfigurer.

    Seuls les champs que l'enregistrement connaît sont repris ; les autres
    gardent leur défaut, et `plan_configure` ne touche qu'à ce qui change.
    """
    if record.mode not in MODES:
        raise ValidationError(
            "Unknown workspace mode: {mode}", mode=record.mode
        )
    ports = dict(getattr(record, "ports", None) or {})
    service = getattr(record, "service", None) or {}
    unit = service.get("unit") if isinstance(service, dict) else None
    if unit and unit.endswith(".service"):
        unit = unit[: -len(".service")]
    vhosts = list(getattr(record, "nginx", None) or [])
    first = vhosts[0] if vhosts else {}
    ssl_mode = getattr(record, "ssl_mode", None) or "none"
    # Un vhost écrit à la main peut servir « localhost » ou une adresse IP :
    # seuls les noms DNS valides passent, sinon `validate` refuserait toute
    # reconfiguration, même celle qui ne touche pas au vhost.
    domains = [
        d for d in getattr(record, "domains", None) or [] if is_valid_domain(d)
    ]
    web = bool(vhosts) and bool(domains)
    # Les choix structurels du .env et du compose, que la découverte range
    # dans `compose_settings` : sans eux, un redéploiement les remettrait à
    # leur défaut (image de la base, extras pip, montage des addons).
    settings = dict(getattr(record, "compose_settings", None) or {})

    def setting(name, default):
        value = settings.get(name)
        if value is None:
            value = getattr(record, name, None)
        return default if value is None else value

    cfg = DeployConfig(
        workspace=record.path,
        mode=record.mode,
        odoo_version=record.odoo_version or DEFAULT_ODOO_VERSION,
        image=getattr(record, "image", None),
        config_method=getattr(record, "config_method", None) or "compose",
        compose_project=getattr(record, "compose_project", None),
        pip_extra_odoo=setting("pip_extra_odoo", ""),
        pip_extra_erplibre=setting("pip_extra_erplibre", ""),
        init_cmd=setting("init_cmd", ""),
        mount_addons=setting("mount_addons", True) is not False,
        db_image=setting("db_image", "") or DEFAULT_DB_IMAGE,
        bind=getattr(record, "bind", None),
        run_mode=getattr(record, "run_mode", None)
        or ("systemd" if unit else "foreground"),
        service_name=unit,
        install=False,
        db_name=getattr(record, "db_name", None),
        ports=Ports.from_dict(
            {
                "http": ports.get("http") or 8069,
                "longpolling": ports.get("longpolling") or 8072,
                "xmlrpcs": ports.get("xmlrpcs"),
            }
        ),
        tuning=_tuning_from_record(record),
        proxy_mode=getattr(record, "proxy_mode", None),
        dbfilter=getattr(record, "dbfilter", None),
        list_db=getattr(record, "list_db", None) is not False,
        nginx=web,
        domains=domains,
        ssl_mode=ssl_mode if web else "none",
        cert_path=first.get("cert_path")
        if web and ssl_mode == "existing"
        else None,
        key_path=first.get("key_path")
        if web and ssl_mode == "existing"
        else None,
        log_driver=settings.get("log_driver") or None
        if record.mode == "docker"
        else None,
        logfile=getattr(record, "logfile", None) or None
        if record.mode == "git"
        else None,
        log_handler=list(getattr(record, "log_handler", None) or []) or None,
    )
    if cfg.ssl_mode == "certbot_dns":
        cfg.cloudflare = certificate.CloudflareCredential()
    return cfg


def _tuning_from_record(record) -> Optional[tuning.Tuning]:
    """Le Tuning que l'enregistrement décrit, ou None s'il n'en dit rien.

    En méthode compose, ERPLIBRE_ODOO_ARGS se réécrit en entier : sans ce
    Tuning repris, reconfigurer l'image effacerait les workers.
    """
    values: Dict[str, object] = {}
    workers = getattr(record, "workers", None)
    if workers is not None:
        values["workers"] = workers
    if getattr(record, "max_cron_threads", None) is not None:
        values["max_cron_threads"] = record.max_cron_threads
    for key, value in (getattr(record, "limits", None) or {}).items():
        if value is not None:
            values[key] = value
    qj = dict(getattr(record, "queue_job", None) or {})
    queue_job = None
    if qj.get("enabled"):
        queue_job = tuning.QueueJobSettings(
            enabled=True,
            channels=qj.get("channels") or "root:1",
            host=qj.get("host"),
            port=qj.get("port"),
        )
    if not values and queue_job is None:
        return None
    try:
        return tuning.validate_free(
            values,
            odoo_version=record.odoo_version or DEFAULT_ODOO_VERSION,
            queue_job=queue_job,
        )
    except ValidationError:
        return None


def _vhost_infos(record, nginx_index) -> List[Dict[str, object]]:
    """Les vhosts du workspace, en dicts (`VhostInfo.to_dict()`)."""
    if nginx_index is None:
        return [dict(v) for v in getattr(record, "nginx", None) or []]
    old = {
        p
        for p in (
            (record.ports or {}).get("http"),
            (record.ports or {}).get("longpolling"),
        )
        if p
    }
    out = []
    for info in nginx_index:
        data = info.to_dict() if hasattr(info, "to_dict") else dict(info)
        if old & set(data.get("upstream_ports") or []):
            out.append(data)
    return out


def plan_configure(
    cfg: DeployConfig,
    facts,
    record,
    ports: Optional[Ports] = None,
    tuning: Optional["tuning.Tuning"] = None,
    dbfilter=...,
    list_db=...,
    image: Optional[str] = None,
    nginx_index=None,
    others: Optional[Dict[int, str]] = None,
    proxy_mode=...,
    bind: Optional[str] = None,
    log_driver=...,
    logfile=...,
    log_handler=...,
) -> Plan:
    """Le plan qui ne change QUE ce qui diffère, puis redémarre.

    `...` (dbfilter, list_db, proxy_mode, log_driver, logfile,
    log_handler) et None (ports, tuning, image, bind) laissent le réglage
    tel qu'il est ; `dbfilter=""` retire le filtre, `logfile=""` le
    fichier de journal, `log_driver=None` revient au pilote du moteur.
    `bind` est l'adresse d'écoute d'Odoo : ERPLIBRE_BIND en Docker,
    http_interface en git (« 127.0.0.1 » derrière nginx). Docker :
    .env, puis odoo.conf en méthode conf, puis `up -d` (qui recrée le
    conteneur quand .env change). git : config.conf puis redémarrage du
    service. Des ports qui changent réécrivent chaque vhost GÉRÉ qui
    pointait sur les anciens.
    """
    cfg = cfg.normalized(facts)
    old_ports = _own_ports(record) or cfg.ports
    new = replace(cfg)
    if ports is not None:
        new.ports = ports
    if tuning is not None:
        new.tuning = tuning
    if dbfilter is not ...:
        new.dbfilter = dbfilter or None
    if list_db is not ...:
        new.list_db = bool(list_db)
    if image is not None:
        new.image = image
    if proxy_mode is not ...:
        new.proxy_mode = bool(proxy_mode)
    if bind is not None:
        new.bind = check_ip(bind)
    if log_driver is not ...:
        new.log_driver = log_driver
    if logfile is not ...:
        new.logfile = logfile or None
    if log_handler is not ...:
        new.log_handler = None if log_handler is None else list(log_handler)
    warnings = new.validate(facts, strict_exposure=list_db is not ...)

    ports_changed = (
        ports is not None and ports.as_dict() != old_ports.as_dict()
    )
    if ports_changed:
        _raise_conflicts(check_ports(ports, facts, others, old_ports))
    image_changed = image is not None and image != getattr(
        record, "image", None
    )
    change = _Change(
        old_ports=old_ports,
        ports_changed=ports_changed,
        image=image if image_changed else None,
        tuning=tuning,
        dbfilter=dbfilter,
        list_db=list_db,
        proxy_mode=proxy_mode,
        bind=bind,
        log_driver=log_driver,
        logfile=logfile,
        log_handler=log_handler,
    )
    if new.mode == "docker":
        steps = _configure_docker_steps(new, facts, record, change, warnings)
    else:
        steps = _configure_git_steps(new, change, facts)

    if ports_changed:
        steps.extend(
            _rewrite_vhosts(
                new, facts, record, nginx_index, old_ports, warnings
            )
        )
    if not steps:
        warnings.append(Message("Nothing to change"))
    return Plan(
        title="Reconfigure a workspace",
        target=getattr(facts, "target", "local") or "local",
        steps=steps,
        warnings=warnings,
        config=new.to_dict(),
    ).validate()


@dataclass
class _Change:
    """Ce qu'une reconfiguration change : `...` (dbfilter, list_db,
    proxy_mode, log_driver, logfile, log_handler) et None (tuning, image,
    bind) laissent le réglage en place ; `image` n'est donné que s'il
    diffère de celui du workspace."""

    old_ports: Ports
    ports_changed: bool = False
    image: Optional[str] = None
    tuning: Optional["tuning.Tuning"] = None
    dbfilter: object = ...
    list_db: object = ...
    proxy_mode: object = ...
    bind: Optional[str] = None
    log_driver: object = ...
    logfile: object = ...
    log_handler: object = ...

    def settings_changed(self) -> bool:
        return (
            self.tuning is not None
            or self.dbfilter is not ...
            or self.list_db is not ...
            or self.proxy_mode is not ...
            or self.log_handler is not ...
        )

    def conf_edit(self, cfg: DeployConfig, **kw) -> odoo_conf.ConfEdit:
        """Le ConfEdit des seuls réglages changés (config.conf, odoo.conf)."""
        return odoo_conf.build_edit(
            odoo_version=cfg.odoo_version,
            tuning=self.tuning,
            proxy_mode=None
            if self.proxy_mode is ...
            else bool(self.proxy_mode),
            dbfilter=None if self.dbfilter is ... else self.dbfilter,
            list_db=None if self.list_db is ... else bool(self.list_db),
            admin_passwd_hash=_admin_hash(cfg),
            log_handler=None
            if self.log_handler is ...
            else list(self.log_handler or []),
            **kw,
        )


def _configure_env_values(new, facts, record, change) -> Dict[str, object]:
    """Les clés de .env qu'une reconfiguration Docker réécrit."""
    values: Dict[str, Optional[str]] = {}
    if change.ports_changed:
        values["ERPLIBRE_HTTP_PORT"] = str(new.ports.http)
        values["ERPLIBRE_LONGPOLLING_PORT"] = str(new.ports.longpolling)
        values["ERPLIBRE_XMLRPCS_PORT"] = (
            None if new.ports.xmlrpcs is None else str(new.ports.xmlrpcs)
        )
    if change.image:
        values["ERPLIBRE_IMAGE"] = compose.check_image(change.image)
    if change.bind is not None and new.bind != getattr(record, "bind", None):
        values["ERPLIBRE_BIND"] = compose._bind_env(new.bind)
    if new.config_method == "compose" and change.settings_changed():
        spec = _compose_spec(new, facts, new.image or "erplibre")
        env = compose.env_values(spec)
        for key in (
            "ERPLIBRE_ODOO_ARGS",
            "ODOO_QUEUE_JOB_CHANNELS",
            "ODOO_QUEUE_JOB_HOST",
            "ODOO_QUEUE_JOB_PORT",
        ):
            values[key] = env[key]
    _check_env_refs(record, values)
    return values


def _configure_docker_steps(
    new, facts, record, change, warnings: List[Message]
) -> List[Step]:
    """.env, docker-compose.yml si sa structure change (xmlrpcs, pilote de
    journal), image tirée, odoo.conf en méthode conf, puis `up -d`.

    Un pilote de journal à changer dans un compose écrit à la main n'est
    qu'un avertissement : le reste de la reconfiguration passe."""
    ws = new.workspace
    steps: List[Step] = []
    values = _configure_env_values(new, facts, record, change)
    if values:
        steps.append(
            Step(
                id="env-update",
                description="Update the settings in .env",
                kind="action",
                action="env.update",
                action_args={
                    "path": ws + "/.env",
                    "values": values,
                    # Aucune de ces clés n'est un secret : l'affichage du
                    # plan les montre (POSTGRES_PASSWORD n'y est jamais).
                    "describe": [
                        "%s=%s" % (k, v) if v is not None else "-" + k
                        for k, v in values.items()
                    ],
                },
            )
        )
    old_ports = change.old_ports
    structural = change.ports_changed and (
        (new.ports.xmlrpcs is None) != (old_ports.xmlrpcs is None)
    )
    settings = dict(getattr(record, "compose_settings", None) or {})
    driver_changed = change.log_driver is not ... and (
        new.log_driver or None
    ) != (settings.get("log_driver") or None)
    if driver_changed and not structural:
        if getattr(record, "compose_managed", None) is True:
            structural = True
        else:
            warnings.append(
                Message(
                    "docker-compose.yml was edited by hand: reconfigure only"
                    " changes .env"
                )
            )
    if structural:
        if getattr(record, "compose_managed", None) is not True:
            raise ValidationError(
                "docker-compose.yml was edited by hand: reconfigure only"
                " changes .env"
            )
        spec = _compose_spec(new, facts, new.image or "erplibre")
        steps.append(
            Step(
                id="compose-write",
                description="Write docker-compose.yml",
                kind="write",
                write=FileWrite(
                    path=ws + "/docker-compose.yml",
                    content=compose.render_compose(spec),
                    mode=0o644,
                ),
            )
        )
    if change.image:
        steps.append(
            _compose_step(
                "compose-pull",
                "Pull the Docker images",
                new,
                facts,
                "pull",
                timeout=None,
            )
        )
        if new.config_method == "conf":
            steps.append(
                Step(
                    id="conf-addons-path",
                    description="Take addons_path from the new image",
                    kind="action",
                    action="odoo_conf.addons_path",
                    action_args={
                        "path": ws + "/odoo.conf",
                        "image": change.image,
                        "argv": _seed_argv(facts, change.image),
                        "sudo": engine_sudo(facts),
                        "docker_host": getattr(facts, "docker_host", None),
                    },
                    needs_sudo=engine_sudo(facts),
                )
            )
    if new.config_method == "conf":
        edit = change.conf_edit(new, docker_internal=True)
        if not edit.is_empty():
            steps.append(_conf_edit_step(ws + "/odoo.conf", edit))
    if steps:
        steps.append(
            _compose_step(
                "compose-up",
                "Apply the new settings",
                new,
                facts,
                "up",
                "-d",
            )
        )
    return steps


def _configure_git_steps(new, change, facts=None) -> List[Step]:
    """config.conf, puis le redémarrage du service (ou son rappel en
    premier plan) quand il a changé. Un nouveau logfile fait d'abord
    créer son répertoire et le fichier."""
    logfile = None if change.logfile is ... else (change.logfile or "")
    edit = change.conf_edit(
        new,
        ports=new.ports if change.ports_changed else None,
        http_interface=new.bind if change.bind is not None else None,
        logfile=logfile,
    )
    if edit.is_empty():
        return []
    steps: List[Step] = []
    if logfile:
        steps.extend(
            _logfile_steps(
                logfile,
                new.service_user or getattr(facts, "user", ""),
                getattr(facts, "group", None),
            )
        )
    steps.append(_conf_edit_step(new.workspace + "/config.conf", edit))
    if new.run_mode == "systemd" and new.service_name:
        steps.append(
            Step(
                id="service-restart",
                description="Restart {unit}",
                params={"unit": new.service_name},
                argv=["systemctl", "restart", new.service_name],
                needs_sudo=True,
            )
        )
    else:
        steps.append(
            _message_step(
                "restart-hint",
                "Foreground mode: restart Odoo to apply the changes",
            )
        )
    return steps


def _check_env_refs(record, values: Dict[str, Optional[str]]) -> None:
    """Lève quand `values` écrirait dans .env une variable qu'un compose
    écrit à la main ne lit pas.

    Un tel compose (ports « 8069:8069 », image fixe) ignorerait la valeur :
    les conteneurs garderaient l'ancien réglage pendant que le plan
    annoncerait un succès, et un vhost réécrit sur de nouveaux ports
    pointerait dans le vide. Les variables lues sont celles que la
    découverte a relevées (`compose_settings["env_refs"]`) ; un
    enregistrement qui ne les connaît pas n'en lit aucune.
    """
    if getattr(record, "compose_managed", None) is True:
        return
    settings = dict(getattr(record, "compose_settings", None) or {})
    refs = set(settings.get("env_refs") or [])
    missing = sorted(
        key for key, value in values.items() if value and key not in refs
    )
    if missing:
        raise ValidationError(
            "docker-compose.yml was edited by hand and does not read"
            " {names}: change it by hand",
            names=", ".join(missing),
        )


def _rewrite_vhosts(cfg, facts, record, nginx_index, old_ports, warnings):
    """Les vhosts gérés re-rendus sur les nouveaux ports, puis un test et
    un rechargement ; un vhost écrit à la main n'est qu'un avertissement."""
    steps: List[Step] = []
    rollbacks: List[Step] = []
    old = [p for p in (old_ports.http, old_ports.longpolling) if p]
    for index, info in enumerate(_vhost_infos(record, nginx_index), 1):
        path = info.get("path")
        if not info.get("managed") or not info.get("base"):
            for port in info.get("upstream_ports") or []:
                if port in old:
                    warnings.append(
                        Message(
                            "nginx vhost {path} still points to port {port}",
                            {"path": path, "port": port},
                        )
                    )
                    break
            continue
        tls = bool(info.get("tls"))
        mode = cfg.ssl_mode if tls and cfg.ssl_mode != "none" else None
        if mode is None:
            mode = "existing" if tls else "none"
        spec = nginx_vhost.VhostSpec(
            domains=list(info.get("server_names") or cfg.domains),
            http_port=cfg.ports.http,
            **_chat_ports(cfg),
            odoo_version=cfg.odoo_version,
            ssl_mode=mode,
            cert_path=info.get("cert_path") if tls else None,
            key_path=info.get("key_path") if tls else None,
            name=info.get("base"),
            nginx_version=getattr(facts, "nginx_version", None),
            ipv6=_ipv6(facts),
        ).validate()
        suffix = "" if index == 1 else "-%d" % index
        check_abs_path(path)
        path, link = _vhost_target(path)
        steps.append(
            Step(
                id="vhost-write" + suffix,
                description="Write the nginx vhost {path}",
                params={"path": path},
                kind="write",
                write=FileWrite(
                    path=path,
                    content=nginx_vhost.render_vhost(spec),
                    mode=0o644,
                    owner="root:root",
                    sudo=True,
                ),
            )
        )
        if link:
            steps.append(
                Step(
                    id="vhost-enable" + suffix,
                    description="Enable the nginx vhost",
                    argv=["ln", "-sfn", path, link],
                    needs_sudo=True,
                )
            )
        rollbacks.append(_restore_step("nginx-rollback" + suffix, path, None))
    if not steps:
        return []
    rollbacks.append(_retest_step("nginx-test-rollback"))
    steps.append(
        Step(
            id="nginx-test",
            description="Test the nginx configuration",
            argv=list(NGINX_TEST),
            needs_sudo=True,
            on_failure=rollbacks,
        )
    )
    steps.append(_reload_step("nginx-reload"))
    return steps


def _vhost_target(path: str) -> Tuple[str, Optional[str]]:
    """(fichier à écrire, lien à poser) d'un vhost géré relu à `path`.

    Sur la disposition Debian, la découverte lit sites-enabled, où un
    vhost géré n'est qu'un lien vers sites-available (`vhost_paths`).
    L'écriture vise le fichier de sites-available, et sa sauvegarde
    « .bak-<horodatage> » y reste : sites-enabled est inclus en entier
    (`include sites-enabled/*`), et une copie y définirait une seconde
    fois l'amont du vhost. Le lien est reposé sur le fichier écrit.
    """
    enabled_dir = nginx_vhost.NGINX_DIR + "/sites-enabled"
    if posixpath.dirname(path) != enabled_dir:
        return path, None
    name = posixpath.basename(path)
    return nginx_vhost.NGINX_DIR + "/sites-available/" + name, path


# --------------------------------------------------------------------------- #
# nginx, certificat et DNS
# --------------------------------------------------------------------------- #
def _ipv6(facts) -> bool:
    value = getattr(facts, "ipv6", None)
    return True if value is None else bool(value)


def _chat_ports(cfg: DeployConfig) -> Dict[str, Optional[int]]:
    """Les ports de l'amont temps réel du vhost, selon les workers.

    Sans workers (mode threadé), Odoo sert /websocket et /longpolling sur
    son port HTTP : l'amont y pointe. Avec des workers, il pointe sur le
    port longpolling. Sans réglage connu (`tuning` None), config.conf ou
    l'image décident : le port longpolling d'abord, le port HTTP en
    secours, que nginx prend quand le premier refuse la connexion.
    """
    workers = cfg.tuning.workers if cfg.tuning else None
    if workers == 0:
        return {"longpolling_port": cfg.ports.http, "chat_backup_port": None}
    return {
        "longpolling_port": cfg.ports.longpolling,
        "chat_backup_port": cfg.ports.http if workers is None else None,
    }


def vhost_spec(cfg: DeployConfig, facts=None) -> nginx_vhost.VhostSpec:
    """Le VhostSpec du workspace ; `_chat_ports` choisit l'amont temps
    réel."""
    return nginx_vhost.VhostSpec(
        domains=list(cfg.domains),
        http_port=cfg.ports.http,
        **_chat_ports(cfg),
        odoo_version=cfg.odoo_version,
        ssl_mode=cfg.ssl_mode,
        cert_path=cfg.cert_path,
        key_path=cfg.key_path,
        nginx_version=getattr(facts, "nginx_version", None),
        ipv6=_ipv6(facts),
    ).validate()


def _cert_request(cfg: DeployConfig) -> certificate.CertRequest:
    return certificate.CertRequest(
        domains=list(cfg.domains),
        mode=cfg.ssl_mode,
        email=cfg.cert_email or None,
        staging=cfg.cert_staging,
        propagation_seconds=cfg.dns_propagation_seconds,
        credential=cfg.cloudflare if cfg.ssl_mode == "certbot_dns" else None,
        cert_path=cfg.cert_path,
        key_path=cfg.key_path,
    )


def _reload_step(step_id: str, **kw) -> Step:
    return Step(
        id=step_id,
        description="Reload nginx",
        argv=list(NGINX_RELOAD),
        needs_sudo=True,
        **kw,
    )


def _retest_step(step_id: str) -> Step:
    return Step(
        id=step_id,
        description="Test the nginx configuration again",
        argv=list(NGINX_TEST),
        needs_sudo=True,
        check=False,
    )


def _restore_step(
    step_id: str, path: str, link: Optional[str], keep_new: bool = False, **kw
) -> Step:
    """Retour arrière d'un vhost : la sauvegarde de cette application est
    remise en place, ou, sans sauvegarde (fichier neuf), le fichier et son
    lien sont retirés ; `keep_new` les laisse en place. Action
    « file.restore » de l'exécuteur."""
    args = {"path": path, "link": link, "sudo": True}
    if keep_new:
        args["keep_new"] = True
    return Step(
        id=step_id,
        description="Restore the previous nginx vhost {path}",
        params={"path": path},
        kind="action",
        action="file.restore",
        action_args=args,
        needs_sudo=True,
        check=False,
        **kw,
    )


def _vhost_steps(
    spec: nginx_vhost.VhostSpec,
    facts,
    *,
    tls: Optional[bool],
    suffix: str,
    skip_if: Optional[List[str]] = None,
    acme_only: bool = False,
) -> List[Step]:
    """Écrire, activer, tester (retour arrière sur échec), recharger.

    `acme_only` écrit le vhost d'amorçage de certbot --nginx, qui ne sert
    que les défis ACME (`render_acme_vhost`).
    """
    available, enabled = nginx_vhost.vhost_paths(
        getattr(facts, "nginx_layout", None), spec
    )
    extra = {"skip_if": skip_if, "skip_if_sudo": True} if skip_if else {}
    content = (
        nginx_vhost.render_acme_vhost(spec)
        if acme_only
        else nginx_vhost.render_vhost(spec, tls=tls)
    )
    steps = [
        Step(
            id="vhost%s-write" % suffix,
            description="Write the nginx vhost {path}",
            params={"path": available},
            kind="write",
            write=FileWrite(
                path=available,
                content=content,
                mode=0o644,
                owner="root:root",
                sudo=True,
            ),
            **extra,
        )
    ]
    if enabled:
        steps.append(
            Step(
                id="vhost%s-enable" % suffix,
                description="Enable the nginx vhost",
                argv=["ln", "-sfn", available, enabled],
                needs_sudo=True,
                **extra,
            )
        )
    steps.append(
        Step(
            id="nginx-test%s" % suffix,
            description="Test the nginx configuration",
            argv=list(NGINX_TEST),
            needs_sudo=True,
            on_failure=[
                _restore_step("nginx-rollback%s" % suffix, available, enabled),
                _retest_step("nginx-test-rollback%s" % suffix),
            ],
            **extra,
        )
    )
    steps.append(_reload_step("nginx-reload%s" % suffix, **extra))
    return steps


def _dns_steps(cfg: DeployConfig) -> List[Step]:
    """Adresse publique détectée SUR la cible au besoin, puis l'upsert.

    Le jeton n'est pas dans le plan : `runner.apply(plan,
    secrets={"cloudflare": jeton})`.
    """
    if not cfg.domains:
        raise ValidationError("At least one domain is required")
    records = dns_record.records_for(cfg.domains)
    steps: List[Step] = []
    a = cfg.dns_ipv4
    if not a:
        steps.append(
            Step(
                id="public-ip-4",
                description="Detect the public IPv4 address",
                kind="action",
                action="dns.public_ip",
                action_args={"version": 4},
            )
        )
        a = "@public-ip-4"
    aaaa = None
    if cfg.dns_ipv6 == "auto":
        steps.append(
            Step(
                id="public-ip-6",
                description="Detect the public IPv6 address",
                kind="action",
                action="dns.public_ip",
                action_args={"version": 6},
            )
        )
        aaaa = "@public-ip-6"
    elif cfg.dns_ipv6:
        aaaa = check_ip(cfg.dns_ipv6, 6)
    steps.append(
        Step(
            id="dns-upsert",
            description="Update the Cloudflare DNS records {records}",
            params={"records": ", ".join(records)},
            kind="action",
            action="dns.upsert",
            action_args={
                "records": records,
                "a": a,
                "aaaa": aaaa,
                "proxied": bool(cfg.dns_proxied),
            },
        )
    )
    return steps


def _cloudflare_ini_steps(
    cred: certificate.CloudflareCredential, token: Secret
) -> List[Step]:
    """Répertoire 0700 root, s'il manque, puis fichier .ini 0600 root:root
    (contenu secret).

    Le chemin du .ini est libre : son répertoire peut être /etc ou un
    répertoire personnel. `install -d` changerait le mode et le
    propriétaire d'un répertoire existant ; l'étape est donc sautée dès
    qu'il existe. Le .ini remplacé n'est pas sauvegardé : la copie
    garderait l'ancien jeton, au mode de l'ancien fichier, sans fin.
    """
    cred.validate()
    directory = posixpath.dirname(cred.ini_path)
    return [
        Step(
            id="cf-dir",
            description="Create {path} (0700 root)",
            params={"path": directory},
            skip_if=["test", "-d", directory],
            skip_if_sudo=True,
            argv=[
                "install",
                "-d",
                "-m",
                "0700",
                "-o",
                "root",
                "-g",
                "root",
                directory,
            ],
            needs_sudo=True,
        ),
        Step(
            id="cf-ini-write",
            description="Write the Cloudflare credentials {path}",
            params={"path": cred.ini_path},
            kind="write",
            write=FileWrite(
                path=cred.ini_path,
                content=certificate.ini_content(token),
                mode=0o600,
                owner="root:root",
                sudo=True,
                backup=False,
                mkdir_mode=0o700,
            ),
        ),
    ]


def _credential_steps(
    cfg: DeployConfig, token: Optional[Secret]
) -> List[Step]:
    """certbot DNS : écrire le .ini (jeton tapé `cfg.cloudflare_token`,
    toute source ; jeton kdbx/env fourni) ou le vérifier (source ini sans
    jeton tapé, ou kdbx/env sans jeton : le .ini écrit à la première
    émission)."""
    cred = cfg.cloudflare or certificate.CloudflareCredential()
    if cfg.cloudflare_token is not None:
        return _cloudflare_ini_steps(cred, cfg.cloudflare_token)
    if cred.source == "ini" or token is None:
        return [
            Step(
                id="cf-ini-check",
                description="Check the Cloudflare credentials {path}",
                params={"path": cred.ini_path},
                kind="action",
                action="cert.ini_mode",
                action_args={"path": cred.ini_path},
                needs_sudo=True,
            )
        ]
    return _cloudflare_ini_steps(cred, token)


def _issuance_steps(
    cfg: DeployConfig, spec: nginx_vhost.VhostSpec, skip_existing: bool = True
) -> List[Step]:
    """Les étapes qui obtiennent le certificat du mode de `cfg`."""
    mode = cfg.ssl_mode
    if mode == "none":
        return []
    crt, key = nginx_vhost.cert_paths(spec)
    if mode in nginx_vhost.CERTBOT_MODES:
        req = _cert_request(cfg).validate()
        if mode == "certbot_nginx":
            argv = certificate.certbot_nginx_argv(req)
        else:
            argv = certificate.certbot_dns_argv(req, cfg.cloudflare.ini_path)
        return [
            Step(
                id="cert-staging-check",
                description="Check whether the certificate is a staging one",
                kind="action",
                action="cert.staging_lineage",
                action_args={"cert_name": req.cert_name()},
                needs_sudo=True,
            ),
            Step(
                id="certbot",
                description="Obtain the certificate for {domains}",
                params={"domains": ", ".join(spec.domains)},
                argv=argv,
                needs_sudo=True,
                timeout=CERTBOT_TIMEOUT,
                action_args={"force_renewal_if_staging": not cfg.cert_staging},
            ),
        ]
    if mode == "existing":
        return [
            Step(
                id="cert-check",
                description="Check that the certificate matches its key",
                argv=certificate.check_pair_argv(crt, key),
                needs_sudo=True,
            )
        ]
    directory = posixpath.dirname(crt)
    skip = (
        {"skip_if": ["test", "-e", crt], "skip_if_sudo": True}
        if skip_existing
        else {}
    )
    steps = [
        Step(
            id="ssl-dir",
            description="Create {path} (0700)",
            params={"path": directory},
            argv=["install", "-d", "-m", "0700", directory],
            needs_sudo=True,
        )
    ]
    if mode == "selfsigned":
        steps.append(
            Step(
                id="cert-selfsigned",
                description="Create a self-signed certificate",
                argv=certificate.selfsigned_argv(spec.domains, crt, key),
                needs_sudo=True,
                **skip,
            )
        )
        steps.append(
            Step(
                id="key-chmod",
                description="Restrict the private key to root",
                argv=["chmod", "600", key],
                needs_sudo=True,
            )
        )
    else:
        steps.append(
            Step(
                id="cert-internal-ca",
                description="Issue the certificate from the internal authority",
                argv=["python3", "-"],
                stdin=certificate.internal_ca_script(spec.domains, directory),
                needs_sudo=True,
                **skip,
            )
        )
        steps.append(
            Step(
                id="ca-publish",
                description="Publish the authority certificate {path}",
                params={"path": certificate.PUBLIC_CA_CERT},
                argv=certificate.publish_ca_argv(),
                needs_sudo=True,
            )
        )
    return steps


def web_warnings(cfg: DeployConfig, facts, nginx_index=None) -> List[Message]:
    """Ce que le plan web ne corrige pas lui-même : nginx absent quand
    `cfg.install_nginx` est faux, inclusion manquante, nom servi par un
    autre vhost, minuteur de renouvellement, autorité interne à importer ;
    puis les notes des installations du plan (EPEL sur RHEL)."""
    warnings: List[Message] = []
    spec = vhost_spec(cfg, facts)
    if not cfg.install_nginx and certificate.nginx_missing(facts):
        hint = certificate.nginx_install_hint(facts)
        warnings.append(
            Message(
                "nginx is not installed: {command}",
                {"command": " ; ".join(quote_argv(a) for a in hint)},
            )
            if hint
            else Message("nginx is not installed")
        )
    if facts is not None:
        layout = nginx_vhost.layout_warning(facts)
        if layout is not None:
            warnings.append(layout)
    for info in nginx_vhost.same_names(spec, nginx_index or []):
        warnings.append(
            Message(
                "nginx vhost {path} already serves {names}",
                {"path": info.path, "names": " ".join(info.server_names)},
            )
        )
    if cfg.ssl_mode in nginx_vhost.CERTBOT_MODES and facts is not None:
        timer = certificate.timer_hint(facts)
        if timer:
            warnings.append(
                Message(
                    "Enable the certbot renewal timer: {command}",
                    {"command": quote_argv(timer)},
                )
            )
    if cfg.ssl_mode == "internal_ca":
        warnings.append(
            Message(
                "Import {path} in the browsers that must trust this site",
                {"path": certificate.PUBLIC_CA_CERT},
            )
        )
    try:
        _steps, notes = web_install_steps(cfg, facts)
    except DeployLocalError:
        notes = []
    for note in notes:
        if note not in warnings:
            warnings.append(note)
    return warnings


def _web_early(step: Step) -> bool:
    """L'étape web passe-t-elle avant le workspace (WEB_INSTALLS,
    WEB_PRECHECKS) ?"""
    return step.id in WEB_PRECHECKS or step.id.startswith(WEB_INSTALLS)


def web_install_steps(
    cfg: DeployConfig, facts
) -> Tuple[List[Step], List[Message]]:
    """(étapes, notes) des paquets que le plan web installe avant de s'en
    servir.

    nginx, sondé absent et `cfg.install_nginx` vrai : son paquet, puis son
    activation au démarrage quand systemd est là (le paquet de Debian
    l'active, pas ceux de Fedora, Arch ni openSUSE) ; sous pacman, une note
    dit d'ajouter l'inclusion du répertoire des vhosts. certbot et le greffon
    du mode SSL (`certificate.SSL_PLUGINS`) manquants : `certbot_install`,
    puis, quand certbot lui-même manquait, le minuteur de renouvellement
    de son paquet. Rien de ce qui n'a pas été sondé absent. Lève
    MissingDependency quand un paquet manque et qu'aucun gestionnaire
    connu ne peut l'installer.
    """
    steps: List[Step] = []
    notes: List[Message] = []
    if facts is None or not cfg.nginx:
        return steps, notes
    systemd = facts.has("systemctl")
    if cfg.install_nginx and certificate.nginx_missing(facts):
        steps += _install_steps(
            facts, "nginx-install", [certificate.NGINX_PACKAGE], notes
        )
        if firewall.package_manager(facts) == "pacman":
            # Le nginx.conf du paquet d'Arch n'inclut aucun des deux
            # répertoires où le vhost s'écrit.
            notes.append(
                Message(
                    "nginx.conf includes neither {a} nor {b}: add the"
                    " include line",
                    {
                        "a": nginx_vhost.NGINX_DIR + "/sites-enabled",
                        "b": nginx_vhost.NGINX_DIR + "/conf.d",
                    },
                )
            )
        if systemd:
            steps.append(
                _sudo_run(
                    "nginx-enable",
                    "Enable nginx at boot",
                    ["systemctl", "enable", "nginx"],
                    skip_if=["systemctl", "is-enabled", "--quiet", "nginx"],
                )
            )
    plugin = certificate.SSL_PLUGINS.get(cfg.ssl_mode)
    if plugin is None:
        return steps, notes
    missing = certificate.certbot_missing(facts, (plugin,))
    argvs, packages = certificate.certbot_install(facts, (plugin,))
    notes.extend(firewall.install_notes(facts, packages))
    label = " ".join(packages) or "certbot-" + plugin
    for n, argv in enumerate(argvs, 1):
        steps.append(
            Step(
                id="certbot-install" if n == 1 else "certbot-install-%d" % n,
                description="Install {packages}",
                params={"packages": label},
                argv=argv,
                needs_sudo=True,
                timeout=900,
            )
        )
    timer = certificate.renewal_timer(facts)
    if argvs and "certbot" in missing and timer and systemd:
        steps.append(
            _sudo_run(
                "certbot-timer",
                "Enable the certbot renewal timer",
                ["systemctl", "enable", "--now", timer],
                check=False,
            )
        )
    return steps, notes


def plan_web(
    cfg: DeployConfig,
    facts,
    token: Optional[Secret] = None,
    nginx_index=None,
) -> List[Step]:
    """nginx, DNS et certificat, dans l'ordre qui les rend possibles.

    0. Les paquets manquants (`web_install_steps`) : nginx, certbot et son
       greffon, installés avant leur premier usage.
    1. `nginx -t` avant tout : une configuration déjà cassée arrête le plan.
    2. DNS avant l'émission : le défi HTTP-01 a besoin de l'enregistrement.
    3. certbot nginx : tant que le certificat n'existe pas, un vhost du
       port 80 sert le défi et rend 503 partout ailleurs (étapes sautées
       dès que `live` existe) : une émission qui échoue ne laisse pas Odoo
       publié en clair. Quand ce vhost en a remplacé un autre (un site
       déjà servi en HTTP), un certbot en échec remet l'ancien en place et
       recharge nginx ; un vhost d'amorçage neuf reste.
    4. Émission, puis le vhost final, testé (retour arrière sur échec),
       puis `reload-or-restart`.
    """
    cfg = cfg.normalized(facts)
    if not cfg.nginx:
        raise ValidationError("A certificate needs the nginx vhost")
    spec = vhost_spec(cfg, facts)
    steps, _notes = web_install_steps(cfg, facts)
    steps += [
        Step(
            id="nginx-test-before",
            description="Test the current nginx configuration",
            argv=list(NGINX_TEST),
            needs_sudo=True,
        )
    ]
    if cfg.dns_record:
        steps.extend(_dns_steps(cfg))
    if cfg.ssl_mode == "certbot_dns":
        steps.extend(_credential_steps(cfg, token))
    issuance = _issuance_steps(cfg, spec, skip_existing=True)
    if cfg.ssl_mode == "certbot_nginx":
        live, _key = nginx_vhost.cert_paths(spec)
        acme = _vhost_steps(
            spec,
            facts,
            tls=False,
            suffix="-http",
            skip_if=["test", "-e", live],
            acme_only=True,
        )
        steps.extend(acme)
        _certbot_rollback(issuance, acme, live)
    steps.extend(issuance)
    steps.extend(_vhost_steps(spec, facts, tls=None, suffix=""))
    return steps


def _certbot_rollback(
    issuance: List[Step], acme: List[Step], live: str
) -> None:
    """Attache à l'étape « certbot » de `issuance` le retour arrière du
    vhost d'amorçage `acme` : la sauvegarde du vhost qu'il a remplacé
    revient (`keep_new` : un vhost neuf reste), puis nginx est testé et
    rechargé. Les trois étapes sont sautées, comme celles de `acme`, quand
    le certificat `live` existe : rien n'a alors été remplacé."""
    write = next(s for s in acme if s.kind == "write").write
    enable = next((s for s in acme if s.id == "vhost-http-enable"), None)
    link = enable.argv[-1] if enable is not None else None
    skip = {"skip_if": ["test", "-e", live], "skip_if_sudo": True}
    rollback = [
        _restore_step(
            "cert-rollback-http", write.path, link, keep_new=True, **skip
        ),
        replace(_retest_step("cert-rollback-test-http"), **skip),
        _reload_step("cert-rollback-reload-http", check=False, **skip),
    ]
    for step in issuance:
        if step.id == "certbot":
            step.on_failure = rollback


def _web_plan(title: str, cfg, facts, token, nginx_index) -> Plan:
    cfg = replace(cfg, nginx=True).normalized(facts)
    warnings = cfg.validate(facts)
    steps = plan_web(cfg, facts, token=token, nginx_index=nginx_index)
    warnings.extend(web_warnings(cfg, facts, nginx_index))
    return Plan(
        title=title,
        target=getattr(facts, "target", "local") or "local",
        steps=steps,
        warnings=warnings,
        config=cfg.to_dict(),
    ).validate()


def plan_nginx(cfg: DeployConfig, facts, nginx_index=None) -> Plan:
    """Le vhost du workspace avec son mode SSL actuel, sans jeton fourni."""
    return _web_plan("Configure nginx", cfg, facts, None, nginx_index)


def plan_ssl(
    cfg: DeployConfig, facts, token: Optional[Secret] = None, nginx_index=None
) -> Plan:
    """Le certificat et le vhost. `token` : le jeton Cloudflare que
    l'appelant a résolu (sources kdbx et env) ; None pour la source ini."""
    return _web_plan(
        "Configure the SSL certificate", cfg, facts, token, nginx_index
    )


def plan_dns(cfg: DeployConfig, facts) -> Plan:
    """Les enregistrements DNS Cloudflare seuls."""
    cfg = cfg.normalized(facts)
    if cfg.cloudflare is None:
        cfg.cloudflare = certificate.CloudflareCredential()
    cfg.dns_record = True
    _validate_dns(cfg)
    return Plan(
        title="Update the DNS records",
        target=getattr(facts, "target", "local") or "local",
        steps=_dns_steps(cfg),
        config=cfg.to_dict(),
    ).validate()


def _validate_dns(cfg: DeployConfig) -> None:
    """Les seuls champs dont dépendent les enregistrements DNS : le reste
    de la config (mode, ports, gestionnaire de bases) n'y joue pas."""
    if not cfg.domains:
        raise ValidationError("At least one domain is required")
    for domain in cfg.domains:
        if not is_valid_domain(domain):
            raise ValidationError("Invalid domain: {domain}", domain=domain)
    cfg.cloudflare.validate()
    if cfg.dns_ipv4:
        check_ip(cfg.dns_ipv4, 4)
    if cfg.dns_ipv6 and cfg.dns_ipv6 != "auto":
        check_ip(cfg.dns_ipv6, 6)


def plan_cloudflare_ini(
    cred: certificate.CloudflareCredential, token: Secret
) -> Plan:
    """Le fichier d'identifiants que certbot relit à chaque renouvellement."""
    if not isinstance(token, Secret) or not token:
        raise ValidationError("The Cloudflare token is empty")
    return Plan(
        title="Store the Cloudflare API key",
        target="local",
        steps=_cloudflare_ini_steps(cred, token),
    ).validate()


# --------------------------------------------------------------------------- #
# Service et renouvellement
# --------------------------------------------------------------------------- #
_SERVICE_TITLES = {
    "start": "Start the workspace",
    "stop": "Stop the workspace",
    "restart": "Restart the workspace",
    "status": "Workspace status",
    "logs": "Workspace logs",
    "enable": "Enable the service at boot",
    "disable": "Disable the service at boot",
}


def plan_service(record_or_cfg, action: str, facts) -> Plan:
    """Démarrer, arrêter, redémarrer, état, journaux, (dés)activer.

    Docker : `restart` est `up -d --force-recreate`, qui relit .env (un
    `compose restart` l'ignorerait). git systemd : systemctl/journalctl.
    git premier plan : `./run.sh` dans le terminal, arrêt par le port.
    """
    if action not in SERVICE_ACTIONS:
        raise ValidationError(
            "Unknown service action: {action}", action=action
        )
    obj = record_or_cfg
    if isinstance(obj, DeployConfig):
        obj = obj.normalized(facts)
    info = _ident(obj)
    ws = check_workspace_path(str(info["path"]))
    steps: List[Step] = []
    if info["mode"] == "docker":
        if action in ("enable", "disable"):
            raise ValidationError("Not available in docker mode")
        args = {
            "start": ("up", "-d"),
            "stop": ("stop",),
            "restart": ("up", "-d", "--force-recreate", compose.ODOO_SERVICE),
            "status": ("ps", "--all"),
            "logs": ("logs", "-f", "--tail", "200", compose.ODOO_SERVICE),
        }[action]
        steps.append(
            _compose_step(
                "service-" + action,
                _SERVICE_TITLES[action],
                obj,
                facts,
                *args,
                interactive=action == "logs",
                check=action != "status",
            )
        )
    elif info["mode"] == "git" and info["run_mode"] == "systemd":
        unit = info["unit"]
        if not unit:
            raise ValidationError("No systemd unit for {path}", path=ws)
        check_unit_name(str(unit))
        # Une unité de ~/.config/systemd/user se pilote par --user, sans
        # sudo : elle appartient à l'utilisateur.
        user_scope = bool(info.get("user_scope"))
        scope = ["--user"] if user_scope else []
        if action == "logs":
            steps.append(
                Step(
                    id="service-logs",
                    description=_SERVICE_TITLES[action],
                    argv=["journalctl"]
                    + scope
                    + ["-u", unit, "-f", "-n", "200"],
                    needs_sudo=not user_scope,
                    interactive=True,
                )
            )
        else:
            argv = ["systemctl"] + scope + [action, unit]
            if action == "status":
                argv.append("--no-pager")
            steps.append(
                Step(
                    id="service-" + action,
                    description=_SERVICE_TITLES[action],
                    argv=argv,
                    needs_sudo=not user_scope,
                    check=action != "status",
                )
            )
    elif info["mode"] == "git":
        port = info["http"] or 8069
        start = Step(
            id="service-start",
            description=_SERVICE_TITLES["start"],
            argv=["./run.sh"],
            cwd=ws,
            interactive=True,
        )
        stop = Step(
            id="service-stop",
            description=_SERVICE_TITLES["stop"],
            kind="action",
            action="process.stop_port",
            action_args={"port": int(port)},
        )
        if action == "start":
            steps.append(start)
        elif action == "stop":
            steps.append(stop)
        elif action == "restart":
            steps.extend([stop, start])
        elif action == "status":
            steps.append(
                Step(
                    id="service-status",
                    description=_SERVICE_TITLES[action],
                    argv=["ss", "-ltnpH", "sport = :%d" % int(port)],
                    check=False,
                )
            )
        elif action == "logs":
            steps.append(
                _message_step(
                    "service-logs",
                    "Foreground mode: logs are in the terminal that runs Odoo",
                )
            )
        else:
            raise ValidationError("Not available in foreground mode")
    else:
        raise ValidationError(
            "Unknown workspace mode: {mode}", mode=info["mode"]
        )
    return Plan(
        title=_SERVICE_TITLES[action],
        target=getattr(facts, "target", "local") or "local",
        steps=steps,
    ).validate()


def plan_renew(
    facts,
    cert_name: Optional[str] = None,
    dry_run: bool = False,
    record=None,
) -> Plan:
    """certbot renew (le hook de déploiement de la lignée recharge nginx),
    ou, pour un certificat auto-signé ou d'autorité interne, sa
    réémission ; puis test et rechargement de nginx.

    `dry_run` ne s'applique qu'à certbot (« renew --dry-run ») : une
    réémission locale n'a pas de mode d'essai, et la demander lève plutôt
    que de remplacer le certificat. Un certificat fourni (« existing »)
    n'a pas de lignée certbot : il se renouvelle là où il a été émis.
    """
    steps: List[Step] = []
    ssl_mode = (
        getattr(record, "ssl_mode", None) if record is not None else None
    )
    if ssl_mode == "existing":
        raise ValidationError(
            "This certificate is not managed here: renew it where it was"
            " issued, then reload nginx"
        )
    if ssl_mode == "none":
        raise ValidationError(
            "No certificate to renew for {path}", path=record.path
        )
    if ssl_mode in ("selfsigned", "internal_ca"):
        if dry_run:
            raise ValidationError(
                "A dry run only applies to certbot certificates: this one"
                " is issued again"
            )
        cfg = config_from_record(record).normalized(facts)
        steps.extend(
            _issuance_steps(cfg, vhost_spec(cfg, facts), skip_existing=False)
        )
    else:
        if cert_name is None and record is not None and record.domains:
            cert_name = nginx_vhost.cert_name(record.domains)
        steps.append(
            Step(
                id="certbot-renew",
                description="Renew the certificates",
                argv=certificate.renew_argv(cert_name, dry_run),
                needs_sudo=True,
                timeout=CERTBOT_TIMEOUT,
            )
        )
    steps.append(
        Step(
            id="nginx-test",
            description="Test the nginx configuration",
            argv=list(NGINX_TEST),
            needs_sudo=True,
        )
    )
    steps.append(_reload_step("nginx-reload"))
    return Plan(
        title="Renew the certificates",
        target=getattr(facts, "target", "local") or "local",
        steps=steps,
    ).validate()


# --------------------------------------------------------------------------- #
# Sécurité de l'hôte : pare-feu et fail2ban
# --------------------------------------------------------------------------- #
# Le paquet de chaque outil de pare-feu.
FIREWALL_PACKAGES = {
    "ufw": "ufw",
    "firewalld": "firewalld",
    "nftables": "nftables",
}
_UFW_DEFAULTS = "/etc/default/ufw"


def security_fix_warning(path: str) -> Message:
    """Un autre workspace qu'un déploiement ne corrige pas lui-même."""
    return Message(
        "{path} needs a security fix: run Deploy - Firewall or fail2ban",
        {"path": path},
    )


def prefix_steps(steps: List[Step], prefix: str) -> List[Step]:
    """Des copies dont l'id devient « <prefix>-<id> », étapes de retour
    arrière comprises (récursivement) : deux workspaces corrigés dans un
    même plan gardent des id distincts."""
    return [
        replace(
            step,
            id="%s-%s" % (prefix, step.id),
            on_failure=prefix_steps(step.on_failure, prefix),
        )
        for step in steps
    ]


def security_prep_steps(
    record,
    facts,
    prefix: str,
    *,
    bind_loopback: bool = False,
    proxy_mode: bool = False,
    log_driver: Optional[str] = None,
    logfile: Optional[str] = None,
    log_handler: Optional[List[str]] = None,
) -> Tuple[List[Step], List[Message]]:
    """Un workspace mis en règle pour le pare-feu ou fail2ban, en UN seul
    redémarrage à la fin.

    C'est `plan_configure` sur la config du workspace, limité à ce qui
    est demandé : ERPLIBRE_BIND=127.0.0.1 (`bind_loopback`), proxy_mode
    (vrai seulement), pilote de journal, logfile, log_handler (None : non
    touchés). Les id prennent le préfixe `prefix` (« fw-ws1 »,
    « f2b-ws2 ») : un plan combiné porte les deux.
    """
    kw: Dict[str, object] = {}
    if bind_loopback:
        kw["bind"] = "127.0.0.1"
    if proxy_mode:
        kw["proxy_mode"] = True
    if log_driver is not None:
        kw["log_driver"] = log_driver
    if logfile is not None:
        kw["logfile"] = logfile
    if log_handler is not None:
        kw["log_handler"] = list(log_handler)
    built = plan_configure(config_from_record(record), facts, record, **kw)
    warnings = [w for w in built.warnings if w.key != "Nothing to change"]
    return prefix_steps(built.steps, prefix), warnings


def _same_path(a: Optional[str], b: Optional[str]) -> bool:
    return bool(a and b) and a.rstrip("/") == b.rstrip("/")


def _security_items(records, pending) -> List[Tuple[object, object]]:
    """[(enregistrement, None) | (None, config)] des workspaces docker et
    git GÉRÉS (un enregistrement `managed=False` est sauté, comme le fait
    workspace.managed), dans l'ordre des enregistrements ; la config
    déployée (`pending`) remplace l'enregistrement de même chemin, ou
    s'ajoute à la fin."""
    path = getattr(pending, "workspace", None) if pending else None
    items: List[Tuple[object, object]] = []
    placed = False
    for record in records or []:
        if getattr(record, "mode", None) not in MODES:
            continue
        if not getattr(record, "managed", True):
            continue
        if _same_path(record.path, path):
            if not placed:
                items.append((None, pending))
                placed = True
            continue
        items.append((record, None))
    if pending is not None and not placed:
        items.append((None, pending))
    return items


def _guard_fire_steps(n: int) -> List[Step]:
    """Le retour arrière immédiat d'un pare-feu dont une étape gardée a
    échoué, par le script de remise en état lancé directement : il marche
    aussi quand le minuteur a déjà tiré. Si sudo -n échoue, le minuteur
    encore armé le fera."""
    return [
        Step(
            id="fw-guard-fire-%d" % n,
            description="Roll the firewall back now",
            argv=firewall.guard_fire_argv(),
            needs_sudo=True,
            check=False,
        ),
        _message_step(
            "fw-guard-fired-%d" % n,
            "The firewall is being rolled back by the SSH guard",
        ),
    ]


def _guarded(steps: List[Step]) -> List[Step]:
    """Chaque étape reçoit, après ses propres retours arrière, le
    déclenchement de la garde (n = rang de l'étape protégée)."""
    return [
        replace(step, on_failure=list(step.on_failure) + _guard_fire_steps(n))
        for n, step in enumerate(steps, 1)
    ]


def _root_write(
    step_id: str,
    description: str,
    path: str,
    content: str,
    mode: int = 0o644,
    backup: bool = True,
    **params,
) -> Step:
    return Step(
        id=step_id,
        description=description,
        params=dict(params),
        kind="write",
        write=FileWrite(
            path=path,
            content=content,
            mode=mode,
            owner="root:root",
            sudo=True,
            backup=backup,
            mkdir_mode=0o755,
        ),
    )


def _sudo_run(step_id: str, description: str, argv, **kw) -> Step:
    return Step(
        id=step_id,
        description=description,
        argv=list(argv),
        needs_sudo=True,
        **kw,
    )


def _file_restore(step_id: str, description: str, path: str) -> Step:
    """La sauvegarde de cette application remise en place, ou le fichier
    neuf retiré (action « file.restore »)."""
    return Step(
        id=step_id,
        description=description,
        params={"path": path},
        kind="action",
        action="file.restore",
        action_args={"path": path, "link": None, "sudo": True},
        needs_sudo=True,
        check=False,
    )


def _guard_setup_steps(backend: str, minutes: int) -> List[Step]:
    """Scripts, unité de démarrage, instantané, puis le minuteur armé :
    rien du pare-feu n'a encore changé."""
    return [
        _root_write(
            "fw-snapshot-script",
            "Write the firewall snapshot script",
            firewall.SNAPSHOT_SCRIPT_PATH,
            firewall.render_snapshot_script(backend),
            mode=0o700,
            backup=False,
        ),
        _root_write(
            "fw-guard-script",
            "Write the firewall rollback script",
            firewall.ROLLBACK_SCRIPT_PATH,
            firewall.render_rollback_script(backend),
            mode=0o700,
            backup=False,
        ),
        _root_write(
            "fw-guard-boot-unit",
            "Write the boot unit of the SSH guard",
            firewall.GUARD_BOOT_UNIT_PATH,
            firewall.render_guard_boot_unit(),
        ),
        _sudo_run(
            "fw-guard-daemon-reload",
            "Reload systemd",
            ["systemctl", "daemon-reload"],
        ),
        _sudo_run(
            "fw-guard-boot-enable",
            "Enable the SSH guard at boot",
            ["systemctl", "enable", firewall.GUARD_BOOT_UNIT],
        ),
        _sudo_run(
            "fw-snapshot",
            "Snapshot the firewall configuration",
            ["/bin/sh", firewall.SNAPSHOT_SCRIPT_PATH],
        ),
        _sudo_run(
            "fw-guard-reset",
            "Clear a previous SSH guard",
            firewall.guard_reset_argv(),
            check=False,
        ),
        Step(
            id="fw-guard-arm",
            description="Arm the SSH guard ({minutes} min)",
            params={"minutes": minutes},
            argv=firewall.guard_arm_argv(minutes),
            needs_sudo=True,
        ),
    ]


def _guard_check_step() -> Step:
    """Arrête le plan, AVANT tout changement de l'outil, quand la garde a
    déjà tiré (GUARD_PENDING retiré par la remise en état) : appliquer la
    suite se ferait sans garde. Gardée comme les autres, son échec relance
    la remise en état, qui repasse le même instantané."""
    return _sudo_run(
        "fw-guard-armed",
        "Check that the SSH guard is still armed",
        firewall.guard_check_argv(),
        on_failure=[
            _message_step(
                "fw-guard-expired",
                "The SSH guard expired before the firewall changed: run"
                " the configuration again",
            )
        ],
    )


def _guard_confirm_steps(fw, mode: str) -> List[Step]:
    """La confirmation par une connexion SSH NEUVE, puis le désarmement ;
    un désarmement qui trouve la garde déjà déclenchée arrête le plan."""
    return [
        Step(
            id="fw-guard-confirm",
            description="Confirm SSH access through a new connection",
            kind="action",
            action="firewall.confirm_ssh",
            action_args={
                "mode": mode,
                "attempts": 3,
                "delay": 5,
                "timeout": 10,
                "family": firewall.address_family(fw.ssh_server_addr),
            },
            interactive=mode == "prompt",
        ),
        Step(
            id="fw-guard-disarm",
            description="Disarm the SSH guard",
            argv=firewall.guard_disarm_argv(),
            needs_sudo=True,
            on_failure=[
                _message_step(
                    "fw-guard-late",
                    "The SSH guard already rolled the firewall back",
                )
            ],
        ),
    ]


def _status_steps(backend: Optional[str]) -> List[Step]:
    """L'état de l'outil : « fw-status », ou « fw-status-<n> » quand il
    faut plusieurs commandes (firewalld)."""
    if backend not in firewall.BACKENDS:
        return []
    argvs = firewall.status_argv(backend)
    return [
        _sudo_run(
            "fw-status" if len(argvs) == 1 else "fw-status-%d" % n,
            "Show the firewall status",
            argv,
            check=False,
        )
        for n, argv in enumerate(argvs, 1)
    ]


def _guard_warnings(cfg_guard: bool, mode: str, sec) -> List[Message]:
    fw = sec.firewall
    warnings = []
    if not cfg_guard and mode != "none":
        warnings.append(
            Message(
                "Without the SSH guard, a wrong rule can lock you out of"
                " the host"
            )
        )
    if (
        mode == "ssh"
        and fail2ban.ignores(sec.fail2ban, "sshd", fw.ssh_client) is False
    ):
        warnings.append(
            Message(
                "fail2ban's sshd jail does not ignore {ip}: failed SSH"
                " checks may ban you (fail2ban Configure adds it)",
                {"ip": fw.ssh_client},
            )
        )
    return warnings


def _install_steps(
    facts, step_id: str, packages: List[str], warnings: List[Message]
) -> List[Step]:
    warnings.extend(firewall.install_notes(facts, packages))
    return [
        Step(
            id=step_id,
            description="Install {packages}",
            params={"packages": " ".join(packages)},
            argv=firewall.install_argv(facts, packages),
            needs_sudo=True,
            timeout=900,
        )
    ]


def firewall_steps(
    cfg: "firewall.FirewallConfig",
    facts,
    sec: "HostSecurity",
    records,
    pending=None,
    fix_others: bool = True,
) -> Tuple[List[Step], List[Message], "firewall.RuleSet"]:
    """(étapes, avertissements, règles) du pare-feu.

    Tout se vérifie avant la première étape : faits lus avec sudo, pas de
    garde en attente, config, verrouillage SSH, conflit ufw, délai de la
    garde. Puis : corrections Docker (avant la garde, elles ne touchent
    pas au pare-feu), règles affichées, installation (hors de la fenêtre
    de la garde : un apt lent la ferait expirer), garde armée, garde
    vérifiée encore armée, outil, confirmation par une connexion neuve,
    activation au démarrage, état enregistré, état affiché. Exception :
    firewalld par apt, que le paquet démarre ; sa politique et son
    installation restent dans la fenêtre. Chaque étape entre l'armement
    et la confirmation déclenche la garde si elle échoue. `pending` : la
    config déployée, qui remplace l'enregistrement de même chemin.
    `fix_others` faux : un autre workspace à corriger n'est qu'un
    avertissement. Les ports Odoo fermés d'un workspace que la recherche
    ne voit plus restent fermés (firewall.carried_closed), sauf ceux de
    `cfg.forget`.
    """
    fw = sec.firewall
    target = getattr(facts, "target", "local") or "local"
    firewall.require_privileged(fw)
    firewall.require_no_pending_guard(fw)
    cfg = firewall.FirewallConfig.from_dict(cfg.to_dict()).validate()
    backend, warnings = firewall.detect_backend(fw, facts, cfg.backend)
    mode = firewall.guard_mode(target, fw)
    firewall.check_lockout(cfg, fw, mode, backend)
    ssh, notes = firewall.ssh_ports(fw, cfg.ssh_ports or None)
    warnings += notes
    items = _security_items(records, pending)
    exposures = [
        firewall.WorkspaceExposure.from_record(rec, facts)
        if rec is not None
        else firewall.WorkspaceExposure.from_config(conf, facts)
        for rec, conf in items
    ]
    carried, notes = firewall.carried_closed(
        fw.state, exposures, cfg.forget, list(ssh) + list(firewall.WEB_PORTS)
    )
    warnings += notes
    ruleset, notes = firewall.build_rules(
        cfg, fw, backend, exposures, ssh, carried=carried
    )
    warnings += notes
    kept: List[str] = []
    if backend == "ufw":
        _send, kept_lines = firewall.ufw_partition(
            firewall.parse_ufw_added("\n".join(fw.ufw_added)), ruleset.rules
        )
        kept = [line.spec for line in kept_lines]
    guard = cfg.ssh_guard and mode != "none"
    minutes = firewall.guard_delay(cfg, facts, mode) if guard else 0
    if guard and not fw.systemd_run:
        raise ValidationError("The SSH guard needs systemd-run on the host")
    warnings += _guard_warnings(cfg.ssh_guard, mode, sec)

    # 1. Docker publié sur 127.0.0.1 derrière nginx.
    steps: List[Step] = []
    fixes = (
        firewall.docker_bind_targets(exposures)
        if cfg.docker_bind_loopback
        else []
    )
    by_path = {rec.path: rec for rec, _conf in items if rec is not None}
    for k, exposure in enumerate(fixes, 1):
        record = by_path.get(exposure.path)
        if record is None:
            continue
        if not fix_others:
            warnings.append(security_fix_warning(record.path))
            continue
        prep, notes = security_prep_steps(
            record, facts, "fw-ws%d" % k, bind_loopback=True
        )
        steps += prep
        warnings += notes
    # 2. Les règles, lisibles avant tout changement.
    steps.append(
        Step(
            id="fw-rules",
            description="Show the firewall rules",
            kind="message",
            action_args={
                "message": Message(
                    "Firewall rules ({backend}): {rules}",
                    {
                        "backend": backend,
                        "rules": "; ".join(ruleset.lines()),
                    },
                ).to_dict()
            },
        )
    )
    running = fw.firewalld_running is True
    policy = None
    if backend == "firewalld":
        policy = firewall.render_firewalld_policy(ruleset)
    early_policy = (
        backend == "firewalld"
        and not firewall.installed(fw, backend)
        and firewall.package_manager(facts) == "apt"
    )
    install: List[Step] = []
    if not firewall.installed(fw, backend):
        package = FIREWALL_PACKAGES[backend]
        if not cfg.install:
            raise MissingDependency(
                "{packages} not installed and no known package manager:"
                " install it first",
                packages=package,
            )
        install = _install_steps(facts, "fw-install", [package], warnings)
    # 3. L'installation, sauf quand le paquet démarre le pare-feu.
    if not early_policy:
        steps += install
    # 4. La garde, armée avant le premier changement.
    if guard:
        steps += _guard_setup_steps(backend, minutes)
    guarded: List[Step] = []
    if early_policy:
        # Le paquet démarre firewalld à l'installation : la politique
        # doit déjà être là.
        guarded.append(_firewalld_policy_step(policy))
        guarded += install
    # 5-6. L'outil, tant que la garde n'a pas tiré.
    if guard:
        guarded.append(_guard_check_step())
    if backend == "ufw":
        guarded += _ufw_steps(ruleset)
    elif backend == "firewalld":
        same = firewall.installed(fw, backend) and running
        guarded += _firewalld_steps(
            policy, running, skip_policy=early_policy, unchanged=same
        )
        if getattr(facts, "container_runtime", None) == "docker" or (
            getattr(facts, "commands", None) or {}
        ).get("docker"):
            warnings.append(
                Message(
                    "Docker runs on this host: restart Docker if containers"
                    " lose their network after firewalld starts or reloads"
                )
            )
    else:
        guarded += _nft_steps(ruleset, fw.nft_path)
    # 7. Confirmation par une connexion neuve, puis désarmement.
    if guard:
        confirm, disarm = _guard_confirm_steps(fw, mode)
        steps += _guarded(guarded + [confirm])
        steps.append(disarm)
    else:
        steps += guarded
    # 8-10. Activation au démarrage, état, état affiché. Démarrée
    # aussi : PartOf et ReloadPropagatedFrom n'atteignent qu'une unité
    # active, et seule une unité active recharge notre table après un
    # `flush ruleset` du nftables de la distribution.
    if backend == "nftables":
        steps.append(
            _sudo_run(
                "fw-nft-enable",
                "Enable the ERPLibre firewall unit at boot",
                ["systemctl", "enable", "--now", firewall.NFT_UNIT],
            )
        )
    elif backend == "ufw":
        # `ufw enable` pose ENABLED=yes, mais seul ufw.service le relit au
        # démarrage ; Debian et Ubuntu l'activent à l'installation, pas
        # Arch, Fedora ni openSUSE.
        steps.append(
            _sudo_run(
                "fw-ufw-boot",
                "Enable ufw at boot",
                ["systemctl", "enable", "ufw"],
                skip_if=["systemctl", "is-enabled", "--quiet", "ufw"],
            )
        )
    steps.append(
        _root_write(
            "fw-state",
            "Record the firewall state",
            firewall.STATE_PATH,
            firewall.state_content(ruleset, fw, kept),
            backup=False,
        )
    )
    steps += _status_steps(backend)
    return steps, warnings, ruleset


def _firewalld_policy_step(content: str, **kw) -> Step:
    return _root_write(
        "fw-firewalld-policy",
        "Write the firewalld ERPLibre policy",
        firewall.FIREWALLD_POLICY_PATH,
        content,
        **kw,
    )


def _ufw_steps(ruleset) -> List[Step]:
    return [
        Step(
            id="fw-ufw-sync",
            description="Synchronise the ERPLibre ufw rules",
            kind="action",
            action="firewall.ufw_sync",
            action_args={"rules": [r.to_dict() for r in ruleset.rules]},
            needs_sudo=True,
        ),
        _sudo_run(
            "fw-ufw-default",
            "Deny incoming connections by default",
            ["ufw", "default", "deny", "incoming"],
            skip_if=[
                "grep",
                "-q",
                '^DEFAULT_INPUT_POLICY="DROP"',
                _UFW_DEFAULTS,
            ],
        ),
        # ufw traduit « Status: active » : la sonde le lit en LC_ALL=C.
        _sudo_run(
            "fw-ufw-enable",
            "Enable ufw",
            ["ufw", "--force", "enable"],
            skip_if=[
                "sh",
                "-c",
                "LC_ALL=C ufw status | grep -q '^Status: active'",
            ],
            skip_if_sudo=True,
        ),
    ]


def _firewalld_steps(
    policy: str, running: bool, *, skip_policy: bool, unchanged: bool
) -> List[Step]:
    """Politique écrite, vérifiée (retour arrière sur échec), puis
    rechargée avec fail2ban redémarré (un rechargement perd les
    bannissements en mémoire), ou firewalld démarré. firewalld installé
    et actif : une politique inchangée saute tout, rechargement compris."""
    skip = (
        {
            "skip_if": firewall.unchanged_argv(
                policy, firewall.FIREWALLD_POLICY_PATH
            ),
            "skip_if_sudo": True,
        }
        if unchanged
        else {}
    )
    steps: List[Step] = []
    if not skip_policy:
        policy_step = _firewalld_policy_step(policy)
        if skip:
            policy_step = replace(policy_step, **skip)
        steps.append(policy_step)
    check = (
        ["firewall-cmd", "--check-config"]
        if running
        else ["firewall-offline-cmd", "--check-config"]
    )
    steps.append(
        _sudo_run(
            "fw-firewalld-check",
            "Check the firewalld configuration",
            check,
            on_failure=[
                _file_restore(
                    "fw-firewalld-restore",
                    "Restore the previous firewalld policy",
                    firewall.FIREWALLD_POLICY_PATH,
                )
            ],
            **skip,
        )
    )
    if running:
        steps.append(
            _sudo_run(
                "fw-firewalld-reload",
                "Reload firewalld",
                ["firewall-cmd", "--reload"],
                **skip,
            )
        )
        steps.append(
            _sudo_run(
                "fw-firewalld-f2b",
                "Restart fail2ban to restore its bans",
                ["systemctl", "try-restart", "fail2ban"],
                **skip,
            )
        )
    else:
        steps.append(
            _sudo_run(
                "fw-firewalld-start",
                "Start firewalld",
                ["systemctl", "enable", "--now", "firewalld"],
            )
        )
    return steps


def _nft_steps(ruleset, nft_path: Optional[str]) -> List[Step]:
    return [
        _root_write(
            "fw-nft-file",
            "Write the nftables ERPLibre table",
            firewall.NFT_FILE,
            firewall.render_nftables(ruleset),
        ),
        _sudo_run(
            "fw-nft-check",
            "Check the nftables table",
            ["nft", "-c", "-f", firewall.NFT_FILE],
            on_failure=[
                _file_restore(
                    "fw-nft-restore",
                    "Restore the previous nftables table",
                    firewall.NFT_FILE,
                )
            ],
        ),
        _sudo_run(
            "fw-nft-load",
            "Load the nftables table",
            ["nft", "-f", firewall.NFT_FILE],
        ),
        _root_write(
            "fw-nft-unit",
            "Write the ERPLibre firewall unit",
            firewall.NFT_UNIT_PATH,
            firewall.render_nft_unit(nft_path or "/usr/sbin/nft"),
        ),
        _sudo_run(
            "fw-nft-daemon-reload",
            "Reload systemd",
            ["systemctl", "daemon-reload"],
        ),
    ]


def _security_plan(title: str, facts, steps, warnings, config=None) -> Plan:
    return Plan(
        title=title,
        target=getattr(facts, "target", "local") or "local",
        steps=steps,
        warnings=warnings,
        config=config,
    ).validate()


def plan_firewall(
    cfg: "firewall.FirewallConfig", facts, sec: "HostSecurity", records
) -> Plan:
    """Le pare-feu de l'hôte configuré pour tous ses workspaces."""
    steps, warnings, _ruleset = firewall_steps(cfg, facts, sec, records)
    return _security_plan(
        "Configure the firewall",
        facts,
        steps,
        warnings,
        {"firewall": cfg.to_dict()},
    )


def _keeps_ssh(fw, backend: str, state: dict, ssh: List[int]) -> bool:
    """Le retrait garde-t-il nos règles ssh ? Oui quand l'outil reste
    actif après lui (nous ne l'avons pas activé), que l'entrée reste
    refusée par défaut et qu'aucune règle étrangère n'ouvre déjà SSH à
    tous : sans elles, le refus par défaut fermerait SSH."""
    if backend == "nftables":
        return False
    if state.get("enabled_by_us"):
        return False
    if backend == "firewalld":
        if fw.firewalld_running is not True:
            return False
        if (fw.firewalld_zone_target or "").upper() == "ACCEPT":
            return False
    if backend == "ufw":
        previous = state.get("previous_default_incoming")
        if previous not in (None, "deny", "reject"):
            return False
    return firewall.foreign_ssh_open(fw, backend, ssh) is not True


def plan_firewall_remove(facts, sec: "HostSecurity") -> Plan:
    """Nos règles retirées, l'outil remis comme nous l'avons trouvé, sous
    la même garde SSH que la configuration."""
    fw = sec.firewall
    firewall.require_privileged(fw)
    firewall.require_no_pending_guard(fw)
    state = dict(fw.state or {})
    backend = state.get("backend")
    warnings: List[Message] = []
    if backend not in firewall.BACKENDS:
        backend, warnings = firewall.detect_backend(fw, facts, "auto")
        state = {}
    target = getattr(facts, "target", "local") or "local"
    mode = firewall.guard_mode(target, fw)
    guard = mode != "none"
    minutes = 0
    if guard:
        minutes = firewall.guard_delay(firewall.FirewallConfig(), facts, mode)
        if not fw.systemd_run:
            raise ValidationError(
                "The SSH guard needs systemd-run on the host"
            )
    ssh = [int(p) for p in state.get("ssh_ports") or []]
    if not ssh:
        ssh, _notes = firewall.ssh_ports(fw)
    ssh_rules = [r for r in firewall.state_rules(state) if r.role == "ssh"]
    keep = bool(ssh_rules) and _keeps_ssh(fw, backend, state, ssh)
    if keep:
        warnings.append(
            Message(
                "SSH stays open by the ERPLibre rule; remove it by hand if"
                " another rule covers it"
            )
        )
    kept = firewall.RuleSet(backend, ssh, ssh_rules, web=False)
    steps: List[Step] = []
    if guard:
        steps += _guard_setup_steps(backend, minutes)
    guarded: List[Step] = []
    enabled_by_us = bool(state.get("enabled_by_us"))
    if backend == "ufw":
        guarded.append(
            Step(
                id="fw-ufw-delete",
                description="Remove the ERPLibre ufw rules",
                kind="action",
                action="firewall.ufw_sync",
                action_args={
                    "rules": [r.to_dict() for r in ssh_rules] if keep else []
                },
                needs_sudo=True,
            )
        )
        previous = state.get("previous_default_incoming")
        if previous and previous != "deny":
            guarded.append(
                _sudo_run(
                    "fw-ufw-default-restore",
                    "Restore the default incoming policy",
                    ["ufw", "default", str(previous), "incoming"],
                )
            )
        if enabled_by_us:
            guarded.append(
                _sudo_run(
                    "fw-ufw-disable",
                    "Disable ufw",
                    ["ufw", "--force", "disable"],
                )
            )
    elif backend == "firewalld":
        if keep:
            guarded.append(
                _firewalld_policy_step(firewall.render_firewalld_policy(kept))
            )
        else:
            guarded.append(
                _sudo_run(
                    "fw-firewalld-remove",
                    "Remove the firewalld ERPLibre policy",
                    ["rm", "-f", "--", firewall.FIREWALLD_POLICY_PATH],
                )
            )
        if enabled_by_us:
            guarded.append(
                _sudo_run(
                    "fw-firewalld-stop",
                    "Stop firewalld",
                    ["systemctl", "disable", "--now", "firewalld"],
                )
            )
        elif fw.firewalld_running is True:
            guarded.append(
                _sudo_run(
                    "fw-firewalld-reload",
                    "Reload firewalld",
                    ["firewall-cmd", "--reload"],
                )
            )
            guarded.append(
                _sudo_run(
                    "fw-firewalld-f2b",
                    "Restart fail2ban to restore its bans",
                    ["systemctl", "try-restart", "fail2ban"],
                )
            )
    else:
        guarded += [
            _sudo_run(
                "fw-nft-disable",
                "Disable the ERPLibre firewall unit",
                ["systemctl", "disable", "--now", firewall.NFT_UNIT],
                check=False,
            ),
            _sudo_run(
                "fw-nft-delete",
                "Delete the nftables table",
                ["nft", "delete", "table", "inet", firewall.NFT_TABLE],
                check=False,
            ),
            _sudo_run(
                "fw-nft-remove",
                "Remove the nftables files",
                ["rm", "-f", "--", firewall.NFT_FILE, firewall.NFT_UNIT_PATH],
            ),
            _sudo_run(
                "fw-nft-daemon-reload",
                "Reload systemd",
                ["systemctl", "daemon-reload"],
            ),
        ]
    if guard:
        confirm, disarm = _guard_confirm_steps(fw, mode)
        steps += _guarded(guarded + [confirm])
        steps.append(disarm)
        steps += [
            _sudo_run(
                "fw-guard-boot-disable",
                "Disable the SSH guard at boot",
                ["systemctl", "disable", firewall.GUARD_BOOT_UNIT],
                check=False,
            ),
            _sudo_run(
                "fw-guard-boot-remove",
                "Remove the SSH guard files",
                [
                    "rm",
                    "-f",
                    "--",
                    firewall.GUARD_BOOT_UNIT_PATH,
                    firewall.SNAPSHOT_SCRIPT_PATH,
                    firewall.ROLLBACK_SCRIPT_PATH,
                ],
            ),
            _sudo_run(
                "fw-guard-daemon-reload-end",
                "Reload systemd",
                ["systemctl", "daemon-reload"],
            ),
        ]
    else:
        steps += guarded
    if keep:
        steps.append(
            _root_write(
                "fw-state",
                "Record the firewall state",
                firewall.STATE_PATH,
                firewall.state_content(kept, fw, []),
                backup=False,
            )
        )
    else:
        steps.append(
            _sudo_run(
                "fw-state-remove",
                "Remove the firewall state",
                ["rm", "-f", "--", firewall.STATE_PATH],
            )
        )
    return _security_plan(
        "Remove the ERPLibre firewall rules", facts, steps, warnings
    )


def plan_firewall_rollback(facts, sec: "HostSecurity") -> Plan:
    """La remise en état d'une garde en attente, tout de suite.

    Le script lancé directement marche même quand l'unité transitoire a
    disparu (redémarrage) ; le marqueur `fired` prouve qu'il a tourné.
    """
    fw = sec.firewall
    firewall.require_privileged(fw)
    if fw.rollback_armed is not True and fw.guard_pending is not True:
        raise ValidationError("No SSH guard is pending")
    steps = [
        _sudo_run(
            "fw-guard-fire",
            "Roll the firewall back now",
            ["/bin/sh", firewall.ROLLBACK_SCRIPT_PATH],
        ),
        _sudo_run(
            "fw-guard-stop",
            "Stop the SSH guard timer",
            ["systemctl", "stop", firewall.GUARD_UNIT + ".timer"],
            check=False,
        ),
        _sudo_run(
            "fw-guard-check",
            "Check that the firewall was rolled back",
            ["test", "-e", firewall.GUARD_FIRED],
        ),
    ]
    steps += _status_steps(firewall.shown_backend(fw))
    return _security_plan("Roll the firewall back now", facts, steps, [])


# fail2ban ------------------------------------------------------------------ #
def odoo_ports_closed(target, fw, ruleset=None) -> bool:
    """Les ports Odoo de `target` (OdooTarget) sont-ils injoignables sans
    nginx ? La décision 15, partagée par le plan, le menu et l'assistant.

    Fermés : Odoo en boucle locale, ou chaque port refusé par nos règles
    actives (`fw`) ou par celles du même plan (`ruleset`). Une publication
    Docker rootful passe à côté du pare-feu : ses règles ne la ferment
    pas.
    """
    if not target.public_bind:
        return True
    if target.mode == "docker" and target.rootless is not True:
        return False
    ports = set(target.ports)
    if not ports:
        return False
    planned = set()
    if ruleset is not None:
        planned = {
            r.port
            for r in ruleset.rules
            if r.role == "odoo-closed" and r.action == "deny"
        }
    return ports <= set(firewall.closed_ports(fw)) or ports <= planned


def _f2b_targets(records, pending, facts, sec, ruleset, taken=()):
    """[(cible, enregistrement ou None)] des workspaces ; `ports_closed`
    posé par odoo_ports_closed. `taken` : noms de prison déjà pris (ceux
    des prisons gardées), qu'aucune cible ne peut reprendre."""
    taken = list(taken)
    out = []
    for rec, conf in _security_items(records, pending):
        if rec is not None:
            target = fail2ban.OdooTarget.from_record(rec, facts, taken)
        else:
            target = fail2ban.OdooTarget.from_config(conf, facts, taken)
        taken.append(target.name)
        target.ports_closed = odoo_ports_closed(target, sec.firewall, ruleset)
        out.append((target, rec))
    return out


_F2B_WRITES = {
    fail2ban.ODOO_FILTER_PATH: (
        "f2b-filter",
        "Write the Odoo fail2ban filter",
    ),
    fail2ban.HOST_JAIL_PATH: (
        "f2b-jail-host",
        "Write the host fail2ban jails",
    ),
    fail2ban.SERVER_LOCAL_PATH: (
        "f2b-local",
        "Write the fail2ban database setting",
    ),
}


def _f2b_write_steps(files) -> List[Step]:
    steps = []
    odoo = 0
    for managed in files:
        if managed.path in _F2B_WRITES:
            step_id, description = _F2B_WRITES[managed.path]
            steps.append(
                _root_write(
                    step_id, description, managed.path, managed.content
                )
            )
            continue
        odoo += 1
        steps.append(
            _root_write(
                "f2b-jail-odoo-%d" % odoo,
                "Write the fail2ban jail {jail}",
                managed.path,
                managed.content,
                jail=(managed.jails or [posixpath.basename(managed.path)])[0],
            )
        )
    return steps


def fail2ban_steps(
    cfg: "fail2ban.Fail2banConfig",
    facts,
    sec: "HostSecurity",
    records,
    pending=None,
    fix_others: bool = True,
    backend: Optional[str] = None,
    ruleset: Optional["firewall.RuleSet"] = None,
) -> Tuple[List[Step], List[Message]]:
    """(étapes, avertissements) de fail2ban.

    `backend`/`ruleset` : le pare-feu configuré dans le même plan (choix
    de la banaction, ports Odoo fermés). La prison d'un workspace que la
    recherche ne voit plus est gardée (fail2ban.carried_jails, chemin lu
    dans son en-tête), sauf pour `cfg.forget` ou un journal disparu ; son
    nom reste réservé pour que nulle cible ne l'écrase. Ordre :
    corrections des workspaces, fichiers écrits AVANT les paquets (le
    paquet démarre le
    service à l'installation), python3-systemd avant fail2ban, journal de
    recidive créé, `fail2ban-client -t` (retour arrière des fichiers sur
    échec), activation, rechargement, état.
    """
    cfg = fail2ban.Fail2banConfig.from_dict(cfg.to_dict()).validate()
    f2b = sec.fail2ban
    fw = sec.firewall
    fail2ban.check_version(f2b)
    pair, extra, warnings = fail2ban.choose_banaction(cfg, f2b, fw, backend)
    ssh, _notes = firewall.ssh_ports(fw)
    pending_path = getattr(pending, "workspace", None) if pending else None
    seen_paths = {
        posixpath.normpath(rec.path if rec is not None else conf.workspace)
        for rec, conf in _security_items(records, pending)
    }
    existing = dict(f2b.jail_files or {})

    def log_exists(path: str) -> bool:
        # Inconnu (répertoire non traversable sans sudo) : la prison reste.
        return (f2b.log_exists or {}).get(path, True)

    kept, _kept_notes = fail2ban.carried_jails(
        existing, seen_paths, log_exists, cfg.forget
    )
    reserved = (
        [posixpath.basename(p)[: -len(".conf")] for p in kept]
        if cfg.odoo
        else []
    )
    steps: List[Step] = []
    targets = []
    untouched: List[str] = []
    k = 0
    for target, record in _f2b_targets(
        records, pending, facts, sec, ruleset, taken=reserved
    ):
        source = (
            fail2ban.odoo_source(cfg, target, f2b)
            if cfg.odoo
            else fail2ban.LogSource("none")
        )
        needs = source.kind != "none" and bool(source.fixes)
        if not needs or _same_path(target.path, pending_path):
            targets.append(target)
            continue
        if record is None:
            continue
        if not fix_others:
            # Sa prison actuelle, s'il en a une, reste telle quelle.
            warnings.append(security_fix_warning(target.path))
            untouched.append("%s/%s.conf" % (fail2ban.JAIL_DIR, target.jail()))
            continue
        k += 1
        targets.append(target)
        prep, notes = security_prep_steps(
            record,
            facts,
            "f2b-ws%d" % k,
            proxy_mode="proxy_mode" in source.fixes,
            log_driver="journald" if "log_driver" in source.fixes else None,
            logfile=source.logpath if "logfile" in source.fixes else None,
            log_handler=list(target.log_handler) + [fail2ban.ODOO_LOG_HANDLER]
            if "log_handler" in source.fixes
            else None,
        )
        steps += prep
        warnings += notes
    nginx_planned = bool(getattr(pending, "nginx", None))
    files, stale, notes = fail2ban.build_files(
        cfg,
        f2b,
        pair,
        targets,
        ssh,
        firewall.operator_ip(fw),
        nginx_planned=nginx_planned,
        existing=existing,
        seen_paths=seen_paths,
        log_exists=log_exists,
        forget=cfg.forget,
    )
    warnings += notes
    stale = [p for p in stale if p not in untouched]
    written = _f2b_write_steps(files)
    steps += written
    if stale:
        steps.append(
            _sudo_run(
                "f2b-prune",
                "Remove stale ERPLibre fail2ban files",
                ["rm", "-f", "--"] + list(stale),
            )
        )
    journal = any("backend = systemd" in f.content for f in files)
    if journal and f2b.systemd_module is not True and cfg.install:
        steps += _install_steps(
            facts, "f2b-install-journal", ["python3-systemd"], warnings
        )
    if not f2b.installed:
        if not cfg.install:
            raise MissingDependency(
                "{packages} not installed and no known package manager:"
                " install it first",
                packages="fail2ban",
            )
        steps += _install_steps(
            facts, "f2b-install", ["fail2ban"] + list(extra), warnings
        )
    elif extra and cfg.install:
        steps += _install_steps(facts, "f2b-install", list(extra), warnings)
    logpath = fail2ban.recidive_logpath(cfg, f2b)
    if logpath is not None:
        steps.append(
            _sudo_run(
                "f2b-recidive-log",
                "Create the fail2ban log file",
                [
                    "sh",
                    "-c",
                    '[ -e "$1" ] || { install -m 0600 /dev/null "$1" && {'
                    " command -v restorecon >/dev/null && restorecon"
                    ' "$1" || true; }; }',
                    "sh",
                    logpath,
                ],
            )
        )
    host_jails = next(
        (f.jails for f in files if f.path == fail2ban.HOST_JAIL_PATH), []
    )
    if nginx_planned and "nginx-botsearch" in host_jails:
        # nginx crée le journal d'erreur du vhost à son rechargement ; un
        # fichier vide garantit que le motif désigne quelque chose.
        steps.append(
            _sudo_run(
                "f2b-nginx-log",
                "Create the nginx error log",
                [
                    "sh",
                    "-c",
                    'for f in $1; do [ -e "$f" ] && exit 0; done;'
                    ' mkdir -p "${2%/*}" && install -m 0640 /dev/null "$2"',
                    "sh",
                    fail2ban.NGINX_ERROR_LOG,
                    "/var/log/nginx/error.log",
                ],
            )
        )
    steps.append(
        _sudo_run(
            "f2b-test",
            "Test the fail2ban configuration",
            fail2ban.test_argv(),
            on_failure=[
                _file_restore(
                    "f2b-restore-%d" % n,
                    "Restore {path}",
                    step.write.path,
                )
                for n, step in enumerate(written, 1)
            ],
        )
    )
    steps.append(
        _sudo_run(
            "f2b-enable",
            "Enable fail2ban at boot",
            ["systemctl", "enable", "fail2ban"],
        )
    )
    steps.append(
        _sudo_run(
            "f2b-reload",
            "Reload fail2ban",
            ["systemctl", "reload-or-restart", "fail2ban"],
        )
    )
    steps.append(_f2b_status_step())
    return steps, warnings


def _f2b_status_step() -> Step:
    return _sudo_run(
        "f2b-status",
        "Show the fail2ban status",
        ["fail2ban-client", "status"],
        check=False,
    )


def plan_fail2ban(
    cfg: "fail2ban.Fail2banConfig", facts, sec: "HostSecurity", records
) -> Plan:
    """Les prisons de l'hôte et de chaque workspace."""
    steps, warnings = fail2ban_steps(cfg, facts, sec, records)
    return _security_plan(
        "Configure fail2ban",
        facts,
        steps,
        warnings,
        {"fail2ban": cfg.to_dict()},
    )


def plan_fail2ban_remove(facts, sec: "HostSecurity") -> Plan:
    """Nos fichiers retirés, la configuration testée puis rechargée."""
    f2b = sec.fail2ban
    managed = list(f2b.managed_files or [])
    warnings: List[Message] = []
    if not managed:
        steps = [
            _message_step(
                "f2b-nothing", "No ERPLibre fail2ban file on the host"
            )
        ]
        return _security_plan(
            "Remove the ERPLibre fail2ban jails", facts, steps, warnings
        )
    if (
        fail2ban.HOST_JAIL_PATH in managed
        and f2b.auth_log is None
        and f2b.journal
    ):
        warnings.append(
            Message(
                "The stock sshd jail reads a log file that does not exist"
                " here: fail2ban may not start; keep the ERPLibre sshd jail"
            )
        )
    steps = [
        _sudo_run(
            "f2b-remove",
            "Remove the ERPLibre fail2ban files",
            ["rm", "-f", "--"] + managed,
        ),
        _sudo_run(
            "f2b-test", "Test the fail2ban configuration", fail2ban.test_argv()
        ),
        _sudo_run(
            "f2b-reload",
            "Reload fail2ban",
            ["systemctl", "reload-or-restart", "fail2ban"],
        ),
    ]
    return _security_plan(
        "Remove the ERPLibre fail2ban jails", facts, steps, warnings
    )


def plan_unban(facts, ip: str, jail: Optional[str] = None) -> Plan:
    """`ip` débannie de toutes les prisons, ou de la seule `jail`."""
    argv = fail2ban.unban_argv(ip, jail)
    steps = [
        Step(
            id="f2b-unban",
            description="Unban {ip}",
            params={"ip": argv[-1]},
            argv=argv,
            needs_sudo=True,
        ),
        _f2b_status_step(),
    ]
    return _security_plan("Unban an IP address", facts, steps, [])
