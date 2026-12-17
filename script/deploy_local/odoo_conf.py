#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Lecture et modification d'un fichier de configuration d'Odoo.

Le fichier est `config.conf` d'un workspace git, ou `odoo.conf` d'un
workspace Docker configuré par fichier. `OdooConf` l'édite LIGNE À LIGNE :
`configparser.write` perdrait les commentaires, l'ordre et la mise en
forme qu'un opérateur y a laissés. Une ligne qu'aucune modification ne
vise ressort octet pour octet.

La lecture suit la sémantique de `configparser`, celle qu'Odoo emploie :
clés insensibles à la casse, délimiteur « = » ou « : » (le premier des
deux), commentaire en début de ligne par « # » ou « ; », ligne plus
indentée que sa clé = suite de la valeur, dernière occurrence gagnante.

`ConfEdit` décrit un changement sans le texte du fichier : un plan le
construit d'avance et l'affiche, `apply_edit` l'applique au moment de
l'écriture sur le fichier tel qu'il est alors.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .common import (
    Ports,
    ProbeError,
    Secret,
    ValidationError,
    check_abs_path,
    check_ip,
    check_line_value,
    odoo_major,
)
from .tuning import QUEUE_JOB_MODULES, Tuning

OPTIONS = "options"
QUEUE_JOB = "queue_job"

DEFAULT_HTTP_PORT = 8069
DEFAULT_LONGPOLLING_PORT = 8072

# Les anciennes clés qu'Odoo lit encore à la place de la clé canonique.
# Modifier la clé canonique modifie l'alias QUAND il est déjà présent, et
# retirer l'une retire l'autre : deux valeurs divergentes laisseraient la
# dernière ligne du fichier décider, ou Odoo refuser de démarrer.
ALIASES = {
    "http_port": ("xmlrpc_port",),
    "gevent_port": ("longpolling_port",),
    "http_interface": ("xmlrpc_interface",),
}

_KEY_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")
_SECTION_RE = re.compile(r"^\[(?P<name>.+)\]")
# Clé, délimiteur et valeur d'une ligne active, sans sa fin de ligne. La
# clé s'arrête au PREMIER « = » ou « : », comme dans configparser.
_OPTION_RE = re.compile(
    r"^(?P<indent>[ \t]*)(?P<key>[^=:\s](?:[^=:]*[^=:\s])?)"
    r"(?P<sep>[ \t]*[=:][ \t]*)(?P<value>.*?)[ \t]*$"
)

PASSLIB_PREFIX = "$pbkdf2-sha512$"


# --------------------------------------------------------------------------- #
# Éditeur ligne à ligne
# --------------------------------------------------------------------------- #
@dataclass
class _Line:
    """Le rôle d'une ligne, recalculé après chaque modification.

    kind : "section", "option", "cont" (suite d'une valeur), "comment",
    "blank" ou "other" (illisible, ou clé hors de toute section).
    `owner` est, pour une suite, l'index de la ligne de sa clé.
    """

    kind: str
    section: Optional[str] = None
    key: Optional[str] = None
    value: str = ""
    owner: Optional[int] = None


def _split_eol(raw: str) -> Tuple[str, str]:
    """(contenu, fin de ligne) ; la fin vaut "" sur une dernière ligne nue."""
    if raw.endswith("\r\n"):
        return raw[:-2], "\r\n"
    if raw.endswith("\n") or raw.endswith("\r"):
        return raw[:-1], raw[-1]
    return raw, ""


class OdooConf:
    """Un fichier de configuration INI d'Odoo, modifiable sans perte."""

    def __init__(self, lines: List[str]):
        self._lines = list(lines)
        first_eol = _split_eol(self._lines[0])[1] if self._lines else ""
        self._eol = "\r\n" if first_eol == "\r\n" else "\n"
        self._scan()

    @classmethod
    def parse(cls, text: str) -> "OdooConf":
        return cls((text or "").splitlines(keepends=True))

    # -- lecture ---------------------------------------------------------- #
    def _scan(self) -> None:
        """Classe chaque ligne de `_lines` dans `_info`.

        Une ligne plus indentée que la clé qui la précède (lignes vides et
        commentaires compris entre les deux) prolonge sa valeur : c'est la
        règle de configparser, et la seule qui relise un `addons_path`
        réparti sur plusieurs lignes.
        """
        info: List[_Line] = []
        section = None
        owner = None
        owner_indent = 0
        for raw in self._lines:
            content = _split_eol(raw)[0]
            stripped = content.strip()
            if not stripped:
                info.append(_Line("blank", section))
                continue
            if stripped[0] in "#;":
                info.append(_Line("comment", section))
                continue
            indent = len(content) - len(content.lstrip())
            if owner is not None and indent > owner_indent:
                info.append(
                    _Line(
                        "cont",
                        section,
                        info[owner].key,
                        stripped,
                        owner,
                    )
                )
                continue
            match = _SECTION_RE.match(stripped)
            if match:
                section = match.group("name")
                owner = None
                info.append(_Line("section", section))
                continue
            match = _OPTION_RE.match(content)
            if match and section is not None:
                owner = len(info)
                owner_indent = indent
                info.append(
                    _Line(
                        "option",
                        section,
                        match.group("key").strip().lower(),
                        match.group("value"),
                    )
                )
                continue
            owner = None
            info.append(_Line("other", section))
        self._info = info

    def _options(self, section: str, key: str) -> List[int]:
        key = key.lower()
        return [
            i
            for i, line in enumerate(self._info)
            if line.kind == "option"
            and line.section == section
            and line.key == key
        ]

    def _continuations(self, index: int) -> List[int]:
        return [
            i
            for i, line in enumerate(self._info)
            if line.kind == "cont" and line.owner == index
        ]

    def get(self, section: str, key: str, default=None) -> Optional[str]:
        """La valeur de la dernière occurrence active, ou `default`.

        Les suites d'une valeur se joignent par un saut de ligne, comme
        dans configparser.
        """
        found = self._options(section, key)
        if not found:
            return default
        index = found[-1]
        parts = [self._info[index].value]
        parts += [self._info[i].value for i in self._continuations(index)]
        return "\n".join(parts).strip()

    def has(self, section: str, key: str) -> bool:
        return bool(self._options(section, key))

    def sections(self) -> List[str]:
        names: List[str] = []
        for line in self._info:
            if line.kind == "section" and line.section not in names:
                names.append(line.section)
        return names

    def items(self, section: str) -> Dict[str, str]:
        """Les clés de `section` dans l'ordre de leur première apparition."""
        keys: List[str] = []
        for line in self._info:
            if (
                line.kind == "option"
                and line.section == section
                and line.key not in keys
            ):
                keys.append(line.key)
        return {key: self.get(section, key) for key in keys}

    # -- écriture --------------------------------------------------------- #
    def _delete(self, indexes) -> None:
        for index in sorted(set(indexes), reverse=True):
            del self._lines[index]

    def _ensure_eol(self, index: int) -> None:
        """Termine la ligne `index` avant qu'une autre ne la suive."""
        content, eol = _split_eol(self._lines[index])
        if not eol:
            self._lines[index] = content + self._eol

    def set(self, section: str, key: str, value) -> None:
        """Fixe `key` dans `section`.

        La dernière occurrence active garde sa place, son indentation et
        l'espacement de son délimiteur ; les occurrences précédentes et
        les suites de valeur disparaissent. Une clé absente s'ajoute après
        la dernière ligne active de la section, une section absente en fin
        de fichier. Une ligne commentée n'est jamais décommentée.

        Un retour à la ligne dans la valeur créerait une seconde clé
        (« admin_passwd = … ») : la valeur passe par check_line_value.
        """
        if not _KEY_NAME_RE.match(str(key or "")):
            raise ValidationError("Invalid option name: {name}", name=key)
        if not _KEY_NAME_RE.match(str(section or "")):
            raise ValidationError("Invalid section name: {name}", name=section)
        if isinstance(value, Secret):
            raise ValidationError("A secret cannot go into an Odoo config")
        if isinstance(value, bool):
            value = "True" if value else "False"
        value = check_line_value(str(value))
        found = self._options(section, key)
        if found:
            self._replace(found[-1], value)
            doomed = []
            for index in found[:-1]:
                doomed.append(index)
                doomed += self._continuations(index)
            doomed += self._continuations(found[-1])
            self._delete(doomed)
        else:
            self._append(section, key.lower(), value)
        self._scan()

    def _replace(self, index: int, value: str) -> None:
        content, eol = _split_eol(self._lines[index])
        match = _OPTION_RE.match(content)
        sep = match.group("sep")
        if not match.group("value") and value and not sep.endswith(" "):
            sep = sep + " " if sep.startswith(" ") else sep
        self._lines[index] = (
            match.group("indent") + match.group("key") + sep + value + eol
        )

    def _append(self, section: str, key: str, value: str) -> None:
        line = f"{key} = {value}{self._eol}"
        headers = [
            i
            for i, info in enumerate(self._info)
            if info.kind == "section" and info.section == section
        ]
        if not headers:
            block = []
            if self._lines:
                self._ensure_eol(len(self._lines) - 1)
                block.append(self._eol)
            block += [f"[{section}]{self._eol}", line]
            self._lines.extend(block)
            return
        # Dans le DERNIER bloc de la section : de son en-tête jusqu'au
        # prochain en-tête, la dernière ligne de clé ou de suite.
        start = headers[-1]
        anchor = start
        for i in range(start + 1, len(self._info)):
            if self._info[i].kind == "section":
                break
            if self._info[i].kind in ("option", "cont"):
                anchor = i
        self._ensure_eol(anchor)
        self._lines.insert(anchor + 1, line)

    def unset(self, section: str, key: str) -> bool:
        """Retire toutes les occurrences actives de `key` ; True si une."""
        found = self._options(section, key)
        if not found:
            return False
        doomed = []
        for index in found:
            doomed.append(index)
            doomed += self._continuations(index)
        self._delete(doomed)
        self._scan()
        return True

    def render(self) -> str:
        return "".join(self._lines)


# --------------------------------------------------------------------------- #
# Clés selon la version d'Odoo
# --------------------------------------------------------------------------- #
def port_keys(odoo_version: str) -> Dict[str, Tuple[str, ...]]:
    """Par rôle de port, la clé canonique puis les alias lus et modifiés.

    Odoo 16 renomme `longpolling_port` en `gevent_port` ; Odoo 18 n'accepte
    plus l'ancien nom. Aucune version n'a d'option xmlrpcs : le rôle est
    absent.
    """
    keys = {"http": ("http_port", "xmlrpc_port")}
    if odoo_major(odoo_version) >= 16:
        keys["longpolling"] = ("gevent_port", "longpolling_port")
    else:
        keys["longpolling"] = ("longpolling_port",)
    return keys


def interface_keys() -> Tuple[str, ...]:
    """L'interface d'écoute HTTP, puis l'alias qu'Odoo lit à sa place."""
    return ("http_interface", "xmlrpc_interface")


def _first_port(conf: OdooConf, keys: Tuple[str, ...], default: int) -> int:
    for key in keys:
        value = conf.get(OPTIONS, key)
        if value is not None and value.strip().isdigit():
            port = int(value.strip())
            if 1 <= port <= 65535:
                return port
    return default


def read_ports(conf: OdooConf, odoo_version: str) -> Ports:
    """Les ports lus : clé canonique, sinon premier alias, sinon défaut."""
    keys = port_keys(odoo_version)
    return Ports(
        http=_first_port(conf, keys["http"], DEFAULT_HTTP_PORT),
        longpolling=_first_port(
            conf, keys["longpolling"], DEFAULT_LONGPOLLING_PORT
        ),
        xmlrpcs=None,
    )


def read_interface(conf: OdooConf) -> Optional[str]:
    for key in interface_keys():
        value = conf.get(OPTIONS, key)
        if value:
            return value
    return None


def merge_server_wide_modules(
    existing: Optional[str], add=QUEUE_JOB_MODULES
) -> str:
    """`existing` complété des modules de `add` qui y manquent.

    L'ordre existant est gardé, les doublons retirés, les absents ajoutés
    en fin : « web » → « web,base,queue_job ». Une valeur vide, « None »
    ou « False » se lit comme absente, à la façon d'Odoo.
    """
    modules: List[str] = []
    text = (existing or "").strip()
    if text in ("None", "False"):
        text = ""
    for name in list(text.split(",")) + list(add):
        name = name.strip()
        if name and name not in modules:
            modules.append(name)
    return ",".join(modules)


# --------------------------------------------------------------------------- #
# Mot de passe maître
# --------------------------------------------------------------------------- #
def _ab64(data: bytes) -> str:
    """Le base64 « adapté » de passlib : « + » → « . », sans « = »."""
    return base64.b64encode(data).decode("ascii").replace("+", ".").rstrip("=")


def hash_admin_passwd(
    plain, rounds: int = 600000, salt: Optional[bytes] = None
) -> str:
    """Le mot de passe maître haché au format pbkdf2_sha512 de passlib.

    « $pbkdf2-sha512$<rounds>$<sel>$<empreinte> », sel de 16 octets et
    empreinte de 64, en base64 adapté : le format qu'Odoo 12 et plus
    vérifient pour `admin_passwd`. Le résultat n'est pas un secret, et un
    odoo.conf lisible par le conteneur (0644) peut le porter.
    """
    value = plain.reveal() if isinstance(plain, Secret) else plain
    if not value:
        raise ValidationError("The master password is empty")
    rounds = int(rounds)
    if rounds < 1:
        raise ValidationError(
            "{name} must be at least {minimum}", name="rounds", minimum=1
        )
    salt = os.urandom(16) if salt is None else bytes(salt)
    digest = hashlib.pbkdf2_hmac(
        "sha512", str(value).encode("utf-8"), salt, rounds, 64
    )
    return f"{PASSLIB_PREFIX}{rounds}${_ab64(salt)}${_ab64(digest)}"


# --------------------------------------------------------------------------- #
# addons_path de l'image
# --------------------------------------------------------------------------- #
def replace_addons_path(text: str, image_conf_text: str) -> str:
    """`text` dont [options] addons_path prend la valeur de l'image.

    Une valeur répartie sur plusieurs lignes se recompose en une seule,
    les chemins séparés par des virgules. Toute autre ligne reste
    intacte.
    """
    value = OdooConf.parse(image_conf_text).get(OPTIONS, "addons_path")
    paths = [p.strip() for p in re.split(r"[,\n]", value or "") if p.strip()]
    if not paths:
        raise ProbeError("The image configuration has no addons_path")
    conf = OdooConf.parse(text)
    conf.set(OPTIONS, "addons_path", ",".join(paths))
    return conf.render()


# --------------------------------------------------------------------------- #
# Changement décrit d'avance
# --------------------------------------------------------------------------- #
@dataclass
class ConfEdit:
    """Ce qu'un plan change dans un fichier de configuration d'Odoo."""

    set_options: Dict[str, str] = field(default_factory=dict)
    unset_options: List[str] = field(default_factory=list)
    set_sections: Dict[str, Dict[str, str]] = field(default_factory=dict)
    unset_sections: Dict[str, List[str]] = field(default_factory=dict)
    add_server_wide: List[str] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not (
            self.set_options
            or self.unset_options
            or any(self.set_sections.values())
            or any(self.unset_sections.values())
            or self.add_server_wide
        )

    def describe(self) -> List[str]:
        """Une ligne par changement, pour l'affichage d'un plan.

        `admin_passwd` s'affiche « <hash> » : même haché, il n'a rien à
        faire dans un écran ou un journal.
        """
        lines = []
        for key, value in self.set_options.items():
            if key == "admin_passwd":
                value = "<hash>"
            lines.append(f"[{OPTIONS}] {key} = {value}")
        if self.add_server_wide:
            lines.append(
                f"[{OPTIONS}] server_wide_modules += "
                + ",".join(self.add_server_wide)
            )
        for key in self.unset_options:
            lines.append(f"[{OPTIONS}] -{key}")
        for section, values in self.set_sections.items():
            for key, value in values.items():
                lines.append(f"[{section}] {key} = {value}")
        for section, keys in self.unset_sections.items():
            for key in keys:
                lines.append(f"[{section}] -{key}")
        return lines

    def to_dict(self) -> dict:
        return {
            "set_options": dict(self.set_options),
            "unset_options": list(self.unset_options),
            "set_sections": {s: dict(v) for s, v in self.set_sections.items()},
            "unset_sections": {
                s: list(v) for s, v in self.unset_sections.items()
            },
            "add_server_wide": list(self.add_server_wide),
        }

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "ConfEdit":
        data = data or {}
        return cls(
            set_options={
                str(k): str(v)
                for k, v in (data.get("set_options") or {}).items()
            },
            unset_options=[str(k) for k in data.get("unset_options") or ()],
            set_sections={
                str(s): {str(k): str(v) for k, v in values.items()}
                for s, values in (data.get("set_sections") or {}).items()
            },
            unset_sections={
                str(s): [str(k) for k in keys]
                for s, keys in (data.get("unset_sections") or {}).items()
            },
            add_server_wide=[
                str(m) for m in data.get("add_server_wide") or ()
            ],
        )


def _bool_text(value: bool) -> str:
    return "True" if value else "False"


def _check_interface(value: str) -> str:
    value = value.strip()
    if value == "localhost":
        return value
    return check_ip(value)


def build_edit(
    *,
    odoo_version: str,
    ports: Optional[Ports] = None,
    tuning: Optional[Tuning] = None,
    proxy_mode: Optional[bool] = None,
    http_interface: Optional[str] = None,
    dbfilter: Optional[str] = None,
    list_db: Optional[bool] = None,
    admin_passwd_hash: Optional[str] = None,
    db_name: Optional[str] = None,
    without_demo: bool = False,
    docker_internal: bool = False,
    logfile: Optional[str] = None,
    log_handler: Optional[List[str]] = None,
) -> ConfEdit:
    """Le ConfEdit d'un ensemble de réglages ; None laisse une clé intacte.

    Une chaîne vide retire la clé (`http_interface`, `dbfilter`,
    `db_name`). Les ports s'écrivent sous leur clé canonique, et
    `apply_edit` suit les alias présents (ALIASES) ; le port xmlrpcs n'est
    jamais écrit. `docker_internal` ignore ports et interface : dans un
    conteneur, Odoo écoute toujours sur 8069/8072, seuls les ports publiés
    changent. Un queue_job désactivé ne retire rien : le module peut venir
    de l'opérateur. `logfile` est un chemin absolu (« "" » retire la
    clé) ; `log_handler` est la liste COMPLÈTE, écrite telle quelle,
    séparée par des virgules : l'appelant y ajoute ce qu'il veut à la
    liste actuelle.
    """
    odoo_major(odoo_version)
    edit = ConfEdit()
    options = edit.set_options

    if ports is not None and not docker_internal:
        ports.validate()
        keys = port_keys(odoo_version)
        options[keys["http"][0]] = str(int(ports.http))
        options[keys["longpolling"][0]] = str(int(ports.longpolling))

    if http_interface is not None and not docker_internal:
        if http_interface.strip() == "":
            edit.unset_options.append(interface_keys()[0])
        else:
            options[interface_keys()[0]] = _check_interface(
                check_line_value(http_interface)
            )

    if tuning is not None:
        options.update(tuning.options())
        if tuning.queue_job is not None and tuning.queue_job.enabled:
            tuning.queue_job.validate()
            edit.add_server_wide = list(QUEUE_JOB_MODULES)
            edit.set_sections[QUEUE_JOB] = tuning.queue_job.conf_section()

    if proxy_mode is not None:
        options["proxy_mode"] = _bool_text(proxy_mode)

    if dbfilter is not None:
        if dbfilter == "":
            edit.unset_options.append("dbfilter")
        else:
            check_line_value(dbfilter)
            try:
                re.compile(dbfilter)
            except re.error:
                raise ValidationError(
                    "Invalid database filter: {value}", value=dbfilter
                ) from None
            options["dbfilter"] = dbfilter

    if list_db is not None:
        options["list_db"] = _bool_text(list_db)

    if admin_passwd_hash is not None:
        if isinstance(admin_passwd_hash, Secret) or not str(
            admin_passwd_hash
        ).startswith("$"):
            raise ValidationError("The master password must be hashed")
        options["admin_passwd"] = check_line_value(admin_passwd_hash)

    if db_name is not None:
        if db_name.strip() == "":
            edit.unset_options.append("db_name")
        else:
            options["db_name"] = check_line_value(db_name.strip())

    if without_demo:
        options["without_demo"] = "all"

    if logfile is not None:
        if logfile.strip() == "":
            edit.unset_options.append("logfile")
        else:
            options["logfile"] = check_abs_path(check_line_value(logfile))

    if log_handler is not None:
        handlers = [check_line_value(str(h)).strip() for h in log_handler]
        if any("," in h or not h for h in handlers):
            raise ValidationError(
                "Invalid log handler: {value}", value=",".join(handlers)
            )
        options["log_handler"] = ",".join(handlers)

    for value in options.values():
        check_line_value(value)
    return edit


def apply_edit(text: str, edit: ConfEdit) -> str:
    """`text` modifié par `edit` ; les lignes non visées restent intactes.

    Une clé fixée ou retirée entraîne ses alias présents (ALIASES).
    `server_wide_modules` est fusionné avec la valeur existante, jamais
    remplacé.
    """
    conf = OdooConf.parse(text)
    for key, value in edit.set_options.items():
        conf.set(OPTIONS, key, value)
        for alias in ALIASES.get(key.lower(), ()):
            if conf.has(OPTIONS, alias):
                conf.set(OPTIONS, alias, value)
    for key in edit.unset_options:
        conf.unset(OPTIONS, key)
        for alias in ALIASES.get(key.lower(), ()):
            conf.unset(OPTIONS, alias)
    if edit.add_server_wide:
        conf.set(
            OPTIONS,
            "server_wide_modules",
            merge_server_wide_modules(
                conf.get(OPTIONS, "server_wide_modules"),
                edit.add_server_wide,
            ),
        )
    for section, values in edit.set_sections.items():
        for key, value in values.items():
            conf.set(section, key, value)
    for section, keys in edit.unset_sections.items():
        for key in keys:
            conf.unset(section, key)
    return conf.render()


# --------------------------------------------------------------------------- #
# Résumé pour la découverte
# --------------------------------------------------------------------------- #
def _read_int(conf: OdooConf, section: str, key: str) -> Optional[int]:
    value = conf.get(section, key)
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _read_bool(conf: OdooConf, key: str) -> Optional[bool]:
    value = (conf.get(OPTIONS, key) or "").strip().lower()
    if value in ("true", "1", "yes", "on"):
        return True
    if value in ("false", "0", "no", "off"):
        return False
    return None


def _read_text(conf: OdooConf, key: str) -> Optional[str]:
    """La valeur, None si absente, vide ou « False » (le « rien » d'Odoo)."""
    value = conf.get(OPTIONS, key)
    if value is None or value.strip() in ("", "False", "None"):
        return None
    return value


def summary(text: str, odoo_version: str) -> Dict[str, object]:
    """Ce qu'un fichier de configuration dit du workspace, sans secret.

    `admin_passwd` se résume à "hashed", "plain" ou "absent", jamais à sa
    valeur. queue_job est « enabled » quand `server_wide_modules` le
    charge.
    """
    conf = OdooConf.parse(text)
    modules_text = _read_text(conf, "server_wide_modules") or ""
    modules = [m.strip() for m in modules_text.split(",") if m.strip()]
    passwd = conf.get(OPTIONS, "admin_passwd")
    if not passwd:
        passwd_state = "absent"
    elif passwd.startswith("$"):
        passwd_state = "hashed"
    else:
        passwd_state = "plain"
    return {
        "ports": read_ports(conf, odoo_version).to_dict(),
        "workers": _read_int(conf, OPTIONS, "workers"),
        "max_cron_threads": _read_int(conf, OPTIONS, "max_cron_threads"),
        "limits": {
            key: _read_int(conf, OPTIONS, key)
            for key in (
                "limit_memory_soft",
                "limit_memory_hard",
                "limit_time_cpu",
                "limit_time_real",
                "limit_request",
            )
        },
        "dbfilter": _read_text(conf, "dbfilter"),
        "list_db": _read_bool(conf, "list_db"),
        "proxy_mode": _read_bool(conf, "proxy_mode"),
        "http_interface": read_interface(conf),
        "db_name": _read_text(conf, "db_name"),
        "without_demo": _read_text(conf, "without_demo"),
        "server_wide_modules": modules,
        "queue_job": {
            "enabled": "queue_job" in modules,
            "channels": conf.get(QUEUE_JOB, "channels") or None,
            "host": conf.get(QUEUE_JOB, "host") or None,
            "port": _read_int(conf, QUEUE_JOB, "port"),
        },
        "has_gevent_port": conf.has(OPTIONS, "gevent_port"),
        "admin_passwd": passwd_state,
        "logfile": _read_text(conf, "logfile"),
        "log_level": _read_text(conf, "log_level"),
        "log_handler": [
            h.strip()
            for h in (_read_text(conf, "log_handler") or "").split(",")
            if h.strip()
        ],
        "syslog": _read_bool(conf, "syslog"),
    }
