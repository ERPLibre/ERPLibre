#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Cœur pur de script/tryton/ : aucune sortie, aucune commande lancée.

Tryton ne se récupère pas par Google Repo : le serveur trytond et ses
modules viennent de PyPI, le client web sao d'une archive de
downloads.tryton.org, Python de uv et Node de nvm. L'épinglage tient donc
dans un seul fichier, conf/supported_version_tryton.json : une entrée par
série (« 8.0 »), et sous « tools » les outils partagés par toutes les
séries. Ajouter une série, c'est ajouter une entrée.

Les URL ne sont pas dans le fichier : elles se déduisent des versions par
les gabarits ci-dessous, si bien qu'une version et son adresse ne peuvent
pas se contredire. Chaque archive téléchargée porte son empreinte sha256,
vérifiée avant d'être ouverte.

Ce module ne dépend que de la bibliothèque standard et de script/erp_common :
l'installateur tourne sous le python3 du système de l'invité, avant
qu'aucun venv n'existe.
"""

import json
import os
import re

from script.erp_common import instances as common_instances
from script.erp_common.db import db_name
from script.erp_common.instances import (  # noqa: F401
    RegistryError,
    free_port,
    parse_port,
)

# Nom d'ERP que les fonctions de script/erp_common reçoivent d'ici.
ERP = "tryton"

PIN_JSON = os.path.join("conf", "supported_version_tryton.json")

# Interpréteur des scripts d'outillage : celui du système. L'installateur
# pose lui-même le Python de Tryton, il ne peut pas en dépendre.
PYTHON = "python3"

# Port du serveur intégré de trytond, celui que sa configuration prend par
# défaut.
DEFAULT_PORT = 8000

# Identifiant de l'administrateur : trytond-admin crée toujours « admin ».
ADMIN_LOGIN = "admin"

# Le mot de passe saisi voyage par l'environnement, jamais par argv :
# /proc/<pid>/cmdline est lisible par tout compte de la machine.
ENV_ADMIN_PASSWORD = "EL_TRYTON_ADMIN_PASSWORD"

# Gabarits des téléchargements, remplis par les versions épinglées.
SAO_URL = "https://downloads.tryton.org/{series}/tryton-sao-{version}.tgz"
UV_URL = (
    "https://github.com/astral-sh/uv/releases/download/{version}/"
    "uv-x86_64-unknown-linux-gnu.tar.gz"
)
NVM_URL = "https://raw.githubusercontent.com/nvm-sh/nvm/{version}/nvm.sh"

# Systèmes reçus : (ID de /etc/os-release, plus petite VERSION_ID admise,
# plus grande ou None sans borne). Debian se limite à sa version 13, Ubuntu
# s'ouvre à partir de la 24.04.
SUPPORTED_SYSTEMS = {
    "debian": ((13,), (13,)),
    "ubuntu": ((24, 4), None),
}
SUPPORTED_MACHINES = ("x86_64", "amd64")

# Clés i18n des refus ; l'appelant les traduit par t() et les remplit.
REFUSE_MACHINE = "Tryton installs on amd64 (x86_64) only, not on %s."
REFUSE_SYSTEM = (
    "Tryton installs on Debian 13 or Ubuntu 24.04 and later only, not on %s."
)

_SERIES = re.compile(r"^[0-9]+\.[0-9]+$")
_VERSION = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_MODULE = re.compile(r"^[a-z][a-z0-9_]*$")
_NODE_MAJOR = re.compile(r"^[0-9]+$")
_NVM_VERSION = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+$")

# Production : racines du code (venv, sao, Python d'uv), des données et de
# la configuration ; chaque instance y prend un sous-dossier à son nom.
# Le Python d'uv est partagé par les instances, sous PROD_PYTHON_DIR.
PROD_ROOTS = {
    "code": "/opt/erplibre-tryton",
    "data": "/var/lib/erplibre-tryton",
    "etc": "/etc/erplibre-tryton",
}
PROD_PYTHON_DIR = ".python"

# Accès web d'une instance de production : « proxy », gunicorn sur la
# boucle locale derrière nginx, qui transmet les en-têtes X-Forwarded-* ;
# « direct », gunicorn sur toutes les interfaces, sans mandataire.
WEB_PROXY = "proxy"
WEB_DIRECT = "direct"
WEB_MODES = (WEB_PROXY, WEB_DIRECT)


class PinError(Exception):
    """L'épinglage est absent, illisible ou incohérent."""


def _need(cond, message):
    if not cond:
        raise PinError(f"{PIN_JSON}: {message}")


def _digest(entry, where):
    """(version, sha256) d'une entrée {"version", "sha256"}, vérifiés."""
    _need(isinstance(entry, dict), f"{where} is not an object")
    version, sha = entry.get("version"), entry.get("sha256")
    _need(isinstance(version, str) and version, f"{where}: no version")
    _need(isinstance(sha, str) and _SHA256.match(sha), f"{where}: bad sha256")
    return version, sha


def parse_pin(data, series=None):
    """L'épinglage de `series` (la série « default » si None), à plat.

    `data` est le contenu JSON déjà chargé. Clés rendues : series, trytond,
    modules (liste), sao_version, sao_url, sao_sha256, python, node,
    uv_version, uv_url, uv_sha256, nvm_version, nvm_url, nvm_sha256. Lève
    PinError pour tout défaut : une version hors de sa série, une empreinte
    qui n'est pas un sha256, un nom de module qu'un argv ou un nom de
    paquet n'accepterait pas.
    """
    _need(isinstance(data, dict), "not a JSON object")
    all_series = data.get("series")
    _need(isinstance(all_series, dict) and all_series, "no series")
    series = series or data.get("default")
    _need(
        isinstance(series, str) and series in all_series,
        f"unknown series {series!r}",
    )
    _need(_SERIES.match(series), f"series {series!r} is not <major>.<minor>")
    entry = all_series[series]
    _need(isinstance(entry, dict), f"series {series} is not an object")

    trytond = entry.get("trytond")
    _need(
        isinstance(trytond, str) and _VERSION.match(trytond),
        f"{series}: trytond is not x.y.z",
    )
    _need(
        trytond.startswith(series + "."),
        f"{series}: trytond {trytond} is outside the series",
    )
    sao_version, sao_sha = _digest(entry.get("sao"), f"{series}: sao")
    _need(
        _VERSION.match(sao_version) and sao_version.startswith(series + "."),
        f"{series}: sao {sao_version} is outside the series",
    )
    python = entry.get("python")
    _need(
        isinstance(python, str) and _SERIES.match(python),
        f"{series}: python is not <major>.<minor>",
    )
    node = entry.get("node")
    _need(
        isinstance(node, str) and _NODE_MAJOR.match(node),
        f"{series}: node is not a major version",
    )
    gunicorn = entry.get("gunicorn")
    _need(
        isinstance(gunicorn, str) and _VERSION.match(gunicorn),
        f"{series}: gunicorn is not x.y.z",
    )
    modules = entry.get("modules")
    _need(isinstance(modules, list) and modules, f"{series}: no modules")
    for name in modules:
        _need(
            isinstance(name, str) and _MODULE.match(name),
            f"{series}: bad module name {name!r}",
        )

    tools = data.get("tools")
    _need(isinstance(tools, dict), "no tools")
    uv_version, uv_sha = _digest(tools.get("uv"), "tools: uv")
    _need(_VERSION.match(uv_version), "tools: uv is not x.y.z")
    nvm_version, nvm_sha = _digest(tools.get("nvm"), "tools: nvm")
    _need(_NVM_VERSION.match(nvm_version), "tools: nvm is not vX.Y.Z")

    return {
        "series": series,
        "trytond": trytond,
        "modules": list(modules),
        "sao_version": sao_version,
        "sao_url": SAO_URL.format(series=series, version=sao_version),
        "sao_sha256": sao_sha,
        "python": python,
        "node": node,
        "gunicorn": gunicorn,
        "uv_version": uv_version,
        "uv_url": UV_URL.format(version=uv_version),
        "uv_sha256": uv_sha,
        "nvm_version": nvm_version,
        "nvm_url": NVM_URL.format(version=nvm_version),
        "nvm_sha256": nvm_sha,
    }


def read_pin(root, series=None):
    """parse_pin du fichier PIN_JSON sous la racine du dépôt `root`.

    Lève PinError, et seulement PinError : l'appelant n'a qu'une exception
    à rattraper pour dire pourquoi Tryton n'est pas proposé.
    """
    try:
        with open(os.path.join(root, PIN_JSON), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise PinError(f"{PIN_JSON}: {e}") from e
    return parse_pin(data, series)


def requirements(pin, prod=False):
    """Les spécifications pip de la série : trytond à sa version exacte,
    avec le pilote PostgreSQL, proteus et chaque module à « <série>.* ».
    `prod` y ajoute gunicorn à sa version exacte, le serveur WSGI de la
    production.

    Chaque module verrouille lui-même sa série (trytond>=8.0,<8.1) : la
    contrainte « <série>.* » suffit à ne jamais en sortir.
    """
    series = pin["series"]
    out = [f"trytond[postgresql]=={pin['trytond']}", f"proteus=={series}.*"]
    out += [f"trytond_{m}=={series}.*" for m in pin["modules"]]
    if prod:
        out.append(f"gunicorn=={pin['gunicorn']}")
    return out


def system_support(os_id, version_id, machine):
    """(True, "") si ce système reçoit Tryton, sinon (False, raison).

    `os_id` et `version_id` sont ID et VERSION_ID de /etc/os-release,
    `machine` est platform.machine(). La raison est déjà remplie, en
    anglais : une clé i18n à %s, que l'appelant traduit par
    refusal_text().
    """
    if (machine or "").lower() not in SUPPORTED_MACHINES:
        return False, (REFUSE_MACHINE, machine or "?")
    shown = f"{os_id or '?'} {version_id or ''}".strip()
    bounds = SUPPORTED_SYSTEMS.get((os_id or "").lower())
    version = _version_tuple(version_id)
    if bounds is None or version is None:
        return False, (REFUSE_SYSTEM, shown)
    low, high = bounds
    if version < low or (high is not None and version[: len(high)] > high):
        return False, (REFUSE_SYSTEM, shown)
    return True, ""


def refusal_text(reason, t=lambda key: key):
    """Le texte d'un refus de system_support, traduit par `t`."""
    key, value = reason
    return t(key) % value


def _version_tuple(text):
    """(24, 4) pour « 24.04 », (13,) pour « 13 », None si illisible."""
    parts = (text or "").strip().split(".")
    if not all(p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def read_os_release(path="/etc/os-release"):
    """(ID, VERSION_ID) de `path`, ("", "") s'il ne se lit pas."""
    values = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if "=" in line:
                    key, value = line.rstrip("\n").split("=", 1)
                    values[key] = value.strip().strip('"')
    except OSError:
        return "", ""
    return values.get("ID", "").lower(), values.get("VERSION_ID", "")


def valid_instance_name(name):
    """Vrai si `name` peut nommer une base, une unité et un dossier.

    Le compte de base « tryton_<nom> » borne le nom à 25 caractères.
    """
    return common_instances.valid_instance_name(ERP, name)


def render_trytond_conf(
    db_user,
    db_password,
    port,
    sao_root,
    data_path,
    language,
    host="127.0.0.1",
    num_proxies=0,
    queue_worker=False,
):
    """trytond.conf d'une instance.

    Le serveur écoute sur `host`, 127.0.0.1 par défaut ; [web] root désigne
    sao, que l'application WSGI de trytond sert elle-même. `num_proxies`
    pose [web] num_proxies : trytond lit alors, par ProxyFix, l'adresse du
    client, le schéma et l'hôte dans les X-Forwarded-* d'autant de
    mandataires ; à 0 la ligne est absente et ces en-têtes sont ignorés.
    `queue_worker` pose [queue] worker = True : les tâches différées vont
    à trytond-worker au lieu de s'exécuter dans la requête. Le mot de passe
    de la base entre dans l'URI tel quel : generate_secret ne rend que des
    lettres et des chiffres, rien qu'une URI aurait à échapper. Lève
    ValueError pour tout autre caractère.
    """
    if not re.fullmatch(r"[A-Za-z0-9]+", db_password or ""):
        raise ValueError("the database password must be [A-Za-z0-9]+")
    text = (
        "[database]\n"
        f"uri = postgresql://{db_user}:{db_password}@127.0.0.1:5432/\n"
        f"path = {data_path}\n"
        f"language = {language}\n"
        "\n"
        "[web]\n"
        f"listen = {host}:{port}\n"
        f"root = {sao_root}\n"
    )
    if num_proxies:
        text += f"num_proxies = {int(num_proxies)}\n"
    if queue_worker:
        text += "\n[queue]\nworker = True\n"
    return text


def prod_layout(instance, roots=None):
    """Chemins et compte d'une instance de production `instance`.

    Clés : user, le compte système qui fait tourner les services, du même
    nom que le compte de la base ; code, le dossier du venv et de sao, lu
    par ce compte sans pouvoir l'écrire ; python, le Python d'uv partagé
    par les instances ; venv, sao ; data, le dossier [database] path, à ce
    compte seul ; etc, le dossier de trytond.conf ; config ; passfile, le
    fichier de TRYTONPASSFILE, le temps d'un trytond-admin. `roots` vaut
    PROD_ROOTS par défaut.
    """
    roots = roots or PROD_ROOTS
    code = os.path.join(roots["code"], instance)
    etc = os.path.join(roots["etc"], instance)
    return {
        "user": db_name(ERP, instance),
        "code": code,
        "python": os.path.join(roots["code"], PROD_PYTHON_DIR),
        "venv": os.path.join(code, "venv"),
        "sao": os.path.join(code, "sao"),
        "data": os.path.join(roots["data"], instance),
        "etc": etc,
        "config": os.path.join(etc, "trytond.conf"),
        "passfile": os.path.join(etc, "admin.pass"),
    }


def render_passfile(password):
    """Le contenu du fichier que lit TRYTONPASSFILE : une seule ligne.

    trytond-admin lit « password, = passfile.read().splitlines() » : deux
    lignes ou aucune font échouer la lecture, et il se rabat alors sur
    getpass(), qui attend une saisie et bloque une installation sans
    terminal. Lève ValueError pour un mot de passe vide ou qui porte un
    saut de ligne.
    """
    if not password or password.splitlines() != [password]:
        raise ValueError("the admin password must be one non-empty line")
    return password + "\n"


def passfile_ok(text):
    """Vrai si `text` est lu par trytond-admin comme un mot de passe."""
    lines = (text or "").splitlines()
    return len(lines) == 1 and bool(lines[0])


# Registre des instances, relatif à la racine : private/tryton/.
REGISTRY = common_instances.registry_path(ERP)


def load_registry(root):
    """Instances connues, {nom: fiche}. {} s'il n'y a pas de registre.

    Un registre illisible lève RegistryError (common_instances.load_registry).
    """
    return common_instances.load_registry(ERP, root)
