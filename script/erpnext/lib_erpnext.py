#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Cœur pur de script/erpnext/ : aucune sortie, aucune commande lancée.

ERPNext vit dans un « bench », le dossier que l'outil frappe-bench crée et
mène : le framework frappe, l'application erpnext et les applications
optionnelles y sont des clones git, épinglés ensemble sur des étiquettes de
leur série. L'épinglage tient dans conf/supported_version_erpnext.json :
une entrée par série (« 16 »), et sous « tools » les outils partagés par
toutes les séries, uv et nvm, chacun avec son empreinte sha256. Chaque
étiquette porte le commit qu'elle désigne : un clone dont HEAD diffère
d'une étiquette déplacée en amont est refusé.

Les URL ne sont pas dans le fichier : elles se déduisent des noms de
dépôts par les gabarits ci-dessous. « git_dependencies » nomme les dépôts
que l'installation clone en plus des applications (dépendances git de
pyproject.toml et de yarn.lock), ceux qu'un miroir hors ligne doit tenir.
Une application optionnelle porte les siens sous sa propre clé
« git_dependencies », clonés seulement quand elle est choisie : la
construction du frontal de crm clone frappe/whatsapp, à l'étiquette que
nomme WHATSAPP_TAG dans crm/frontend/whatsapp-ui.js.
« tarball_dependencies » nomme les dépendances yarn « github:org/nom#commit »,
que yarn télécharge en archive par codeload.github.com et non par git :
le cache de téléchargement doit les tenir comme toute autre archive.

Ce module ne dépend que de la bibliothèque standard et de script/erp_common :
l'installateur tourne sous le python3 du système de l'invité, avant
qu'aucun venv n'existe.
"""

import json
import os
import re

from script.erp_common import instances as common_instances
from script.erp_common import native
from script.erp_common.db import db_name
from script.erp_common.instances import (  # noqa: F401
    RegistryError,
    free_port,
    parse_port,
)
from script.erp_common.native import (  # noqa: F401
    read_os_release,
    refusal_text,
)

# Nom d'ERP que les fonctions de script/erp_common reçoivent d'ici.
ERP = "erpnext"

PIN_JSON = os.path.join("conf", "supported_version_erpnext.json")

# Interpréteur des scripts d'outillage : celui du système. L'installateur
# pose lui-même le Python de Frappe, il ne peut pas en dépendre.
PYTHON = "python3"

# Identifiant de l'administrateur que frappe crée sur chaque site.
ADMIN_LOGIN = "Administrator"

# Le mot de passe saisi voyage par l'environnement, jamais par argv :
# /proc/<pid>/cmdline est lisible par tout compte de la machine.
ENV_ADMIN_PASSWORD = "EL_ERPNEXT_ADMIN_PASSWORD"

# Ports d'un bench, ceux que frappe-bench attribue au premier bench d'une
# machine (bench/config/common_site_config.py, make_ports). Le serveur web
# prend DEFAULT_PORT ; chaque autre port se décale d'autant que le port web
# choisi s'écarte du sien, si bien qu'un seul --port fixe les cinq.
DEFAULT_PORT = 8000
BASE_PORTS = {
    "webserver_port": 8000,
    "socketio_port": 9000,
    "file_watcher_port": 6787,
    "redis_queue": 11000,
    "redis_cache": 13000,
}
# Clés de common_site_config.json qui portent une URL redis plutôt qu'un
# numéro ; redis_socketio suit redis_cache, comme bench le pose.
REDIS_KEYS = ("redis_queue", "redis_cache")

# Gabarit de l'URL d'un dépôt « <organisation>/<nom> » : celle que bench
# clone, et que le miroir git du cache de téléchargement sert hors ligne.
GIT_URL = "https://github.com/{repo}.git"
# Gabarit de l'archive d'un commit « <organisation>/<nom> », l'URL que
# yarn.lock résout pour une dépendance « github:<organisation>/<nom>#<sha> ».
CODELOAD_URL = "https://codeload.github.com/{repo}/tar.gz/{commit}"
APP_REPO = "frappe/{app}"

# Applications optionnelles, dans l'ordre où elles s'installent : hrms
# déclare erpnext dans required_apps, il vient donc après lui ; aucune autre
# ne dépend d'une optionnelle.
OPTIONAL_APPS = ("hrms", "crm", "payments")

# Systèmes reçus : (ID de /etc/os-release, plus petite VERSION_ID admise,
# plus grande ou None sans borne). Frappe v16 demande Debian 13 ou Ubuntu
# 24.04 et suivantes ; Debian se limite à sa version 13.
SUPPORTED_SYSTEMS = {
    "debian": ((13,), (13,)),
    "ubuntu": ((24, 4), None),
}

# Clés i18n des refus ; l'appelant les traduit par t() et les remplit.
REFUSE_MACHINE = "ERPNext installs on amd64 (x86_64) only, not on %s."
REFUSE_SYSTEM = (
    "ERPNext installs on Debian 13 or Ubuntu 24.04 and later only, not on"
    " %s: Frappe v16 asks for these systems."
)

# Mémoire de la machine, en Mo. frappe_docker recommande d'accorder au
# moins 4 Go à son environnement de développement ; la construction des
# ressources JavaScript (bench build) en est le pic. RAM_RECOMMENDED_MB
# laisse MariaDB, les deux redis, les ouvriers et le serveur de
# développement tourner ensemble, et sert de seuil à l'avertissement.
RAM_MIN_MB = 4096
RAM_RECOMMENDED_MB = 6144

# Racines d'une instance de production (prod_layout) : le code et le bench
# sous /opt, le dossier personnel du compte de l'instance sous /var/lib. Les
# outils (uv, nvm et Node, frappe-bench, archives) et le Python d'uv sont
# partagés par les instances, sous PROD_TOOLS_DIR et PROD_PYTHON_DIR de la
# racine du code : les services du compte de l'instance lancent Node et le
# Python du bench, qu'un dossier personnel de l'installateur cacherait.
PROD_ROOTS = {
    "code": "/opt/erplibre-erpnext",
    "data": "/var/lib/erplibre-erpnext",
}
PROD_TOOLS_DIR = ".tools"
PROD_PYTHON_DIR = ".python"

# Accès web d'une instance de production : « proxy », gunicorn sur la
# boucle locale derrière nginx, qui sert les ressources et le temps réel ;
# « direct », gunicorn sur toutes les interfaces, qui sert lui-même /assets
# et /files, sans mandataire ni temps réel.
WEB_PROXY = "proxy"
WEB_DIRECT = "direct"
WEB_MODES = (WEB_PROXY, WEB_DIRECT)

# Clés que bench new-site lit dans common_site_config.json faute
# d'options : le compte d'administration de MariaDB et son mot de passe
# (frappe.database.mariadb.setup_db.get_root_connection), et le mot de
# passe de l'administrateur du site (frappe.utils.install.
# get_admin_password). Elles n'y restent que le temps de la commande.
TEMP_CONF_KEYS = ("root_login", "root_password", "admin_password")

_SERIES = re.compile(r"^[0-9]+$")
_TAG = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_VERSION = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
_PY_SERIES = re.compile(r"^[0-9]+\.[0-9]+$")
_NODE_MAJOR = re.compile(r"^[0-9]+$")
_NVM_VERSION = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+$")
_REPO = re.compile(r"^[a-z0-9][a-z0-9_.-]*/[a-z0-9][a-z0-9_.-]*$")
_TARBALL = re.compile(
    r"^[a-z0-9][a-z0-9_.-]*/[a-z0-9][a-z0-9_.-]*#[0-9a-f]{40}$"
)
_SECRET = re.compile(r"^[A-Za-z0-9]+$")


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


def _ref(entry, where, series):
    """{"tag", "commit"} d'un dépôt, vérifié : une étiquette vX.Y.Z de la
    série `series`, un commit de 40 chiffres hexadécimaux."""
    _need(isinstance(entry, dict), f"{where} is not an object")
    tag, commit = entry.get("tag"), entry.get("commit")
    _need(isinstance(tag, str) and _TAG.match(tag), f"{where}: bad tag")
    _need(
        tag.startswith(f"v{series}."),
        f"{where}: tag {tag} is outside the series",
    )
    _need(
        isinstance(commit, str) and _COMMIT.match(commit),
        f"{where}: commit is not a 40-hex sha",
    )
    return {"tag": tag, "commit": commit}


def _repos(deps, where):
    """La liste `deps` de dépôts « organisation/nom », vérifiée ; [] si
    absente."""
    deps = deps or []
    _need(isinstance(deps, list), f"{where}: git_dependencies is not a list")
    for repo in deps:
        _need(
            isinstance(repo, str) and _REPO.match(repo),
            f"{where}: bad git dependency {repo!r}",
        )
    return list(deps)


def parse_pin(data, series=None):
    """L'épinglage de `series` (la série « default » si None), à plat.

    `data` est le contenu JSON déjà chargé. Clés rendues : series, frappe
    et erpnext ({"tag", "commit"}), apps ({nom: {"tag", "commit"}} des
    applications optionnelles), git_dependencies (dépôts
    « organisation/nom »), app_git_dependencies ({application optionnelle:
    ses dépôts « organisation/nom »}), tarball_dependencies (archives
    « organisation/nom#commit »), bench, python, mariadb (la version
    majeur.mineur sur laquelle la série est testée en amont), node, yarn,
    uv_version, uv_url, uv_sha256, nvm_version, nvm_url, nvm_sha256.
    Lève PinError pour tout défaut : une étiquette hors de sa série, un
    commit qui n'est pas un sha complet, une application que OPTIONAL_APPS
    ne connaît pas.
    """
    _need(isinstance(data, dict), "not a JSON object")
    all_series = data.get("series")
    _need(isinstance(all_series, dict) and all_series, "no series")
    series = series or data.get("default")
    _need(
        isinstance(series, str) and series in all_series,
        f"unknown series {series!r}",
    )
    _need(_SERIES.match(series), f"series {series!r} is not a major")
    entry = all_series[series]
    _need(isinstance(entry, dict), f"series {series} is not an object")

    frappe = _ref(entry.get("frappe"), f"{series}: frappe", series)
    erpnext = _ref(entry.get("erpnext"), f"{series}: erpnext", series)
    apps = entry.get("apps") or {}
    _need(isinstance(apps, dict), f"{series}: apps is not an object")
    for name in apps:
        _need(name in OPTIONAL_APPS, f"{series}: unknown app {name!r}")
    # Les applications satellites suivent leur propre numérotation, mais
    # leur branche version-<série> porte des étiquettes v<série>.*.
    app_deps = {
        name: _repos(apps[name].get("git_dependencies"), f"{series}: {name}")
        for name in OPTIONAL_APPS
        if name in apps and isinstance(apps[name], dict)
    }
    apps = {
        name: _ref(apps[name], f"{series}: {name}", series)
        for name in OPTIONAL_APPS
        if name in apps
    }
    deps = _repos(entry.get("git_dependencies"), series)
    tarballs = entry.get("tarball_dependencies") or []
    _need(
        isinstance(tarballs, list),
        f"{series}: tarball_dependencies is not a list",
    )
    for spec in tarballs:
        _need(
            isinstance(spec, str) and _TARBALL.match(spec),
            f"{series}: bad tarball dependency {spec!r}",
        )
    bench = entry.get("bench")
    _need(
        isinstance(bench, str) and _VERSION.match(bench),
        f"{series}: bench is not x.y.z",
    )
    python = entry.get("python")
    _need(
        isinstance(python, str) and _PY_SERIES.match(python),
        f"{series}: python is not <major>.<minor>",
    )
    mariadb = entry.get("mariadb")
    _need(
        isinstance(mariadb, str) and _PY_SERIES.match(mariadb),
        f"{series}: mariadb is not <major>.<minor>",
    )
    node = entry.get("node")
    _need(
        isinstance(node, str) and _NODE_MAJOR.match(node),
        f"{series}: node is not a major version",
    )
    yarn = entry.get("yarn")
    _need(
        isinstance(yarn, str) and _VERSION.match(yarn),
        f"{series}: yarn is not x.y.z",
    )

    tools = data.get("tools")
    _need(isinstance(tools, dict), "no tools")
    uv_version, uv_sha = _digest(tools.get("uv"), "tools: uv")
    _need(_VERSION.match(uv_version), "tools: uv is not x.y.z")
    nvm_version, nvm_sha = _digest(tools.get("nvm"), "tools: nvm")
    _need(_NVM_VERSION.match(nvm_version), "tools: nvm is not vX.Y.Z")

    return {
        "series": series,
        "frappe": frappe,
        "erpnext": erpnext,
        "apps": apps,
        "git_dependencies": deps,
        "app_git_dependencies": app_deps,
        "tarball_dependencies": list(tarballs),
        "bench": bench,
        "python": python,
        "mariadb": mariadb,
        "node": node,
        "yarn": yarn,
        "uv_version": uv_version,
        "uv_url": native.UV_URL.format(version=uv_version),
        "uv_sha256": uv_sha,
        "nvm_version": nvm_version,
        "nvm_url": native.NVM_URL.format(version=nvm_version),
        "nvm_sha256": nvm_sha,
    }


def read_pin(root, series=None):
    """parse_pin du fichier PIN_JSON sous la racine du dépôt `root`.

    Lève PinError, et seulement PinError : l'appelant n'a qu'une exception
    à rattraper pour dire pourquoi ERPNext n'est pas proposé.
    """
    try:
        with open(os.path.join(root, PIN_JSON), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise PinError(f"{PIN_JSON}: {e}") from e
    return parse_pin(data, series)


def parse_apps(text, pin):
    """Les applications optionnelles de `text` (« hrms,crm »), dans l'ordre
    d'OPTIONAL_APPS et sans doublon. Lève ValueError pour un nom inconnu
    ou que la série `pin` n'épingle pas."""
    wanted = {a.strip() for a in (text or "").split(",") if a.strip()}
    for name in sorted(wanted):
        if name not in pin["apps"]:
            raise ValueError(name)
    return [name for name in OPTIONAL_APPS if name in wanted]


def app_ref(pin, app):
    """{"tag", "commit"} de l'application `app` : frappe, erpnext ou une
    optionnelle de la série."""
    if app in ("frappe", "erpnext"):
        return pin[app]
    return pin["apps"][app]


def git_url(repo):
    """URL https d'un dépôt « organisation/nom »."""
    return GIT_URL.format(repo=repo)


def app_url(app):
    """URL du dépôt de l'application `app` de l'organisation frappe."""
    return git_url(APP_REPO.format(app=app))


# Ce que frappe-bench demande à PyPI après chaque commande de sa ligne de
# commande (bench.utils.check_latest_version, inscrite par atexit), pour
# annoncer une version plus récente. Seuls une version « dev » de bench et
# FRAPPE_DOCKER_BUILD l'en dispensent ; celle-ci change aussi la
# construction des ressources (le cache redis d'assets_json n'est plus
# mis à jour) : la requête reste, et le cache de téléchargement la rejoue
# hors ligne.
BENCH_UPDATE_URL = "https://pypi.org/pypi/frappe-bench/json"


def git_repositories(pin, apps=()):
    """Les URL des dépôts qu'une installation clone : frappe, erpnext, les
    applications `apps`, les dépendances git de la série, puis celles de
    chaque application de `apps`."""
    urls = [app_url(a) for a in ("frappe", "erpnext", *apps)]
    repos = list(pin["git_dependencies"])
    for app in apps:
        repos += pin["app_git_dependencies"].get(app, [])
    urls += [git_url(repo) for repo in repos]
    return urls


def tarball_urls(pin):
    """Les URL codeload des archives git que yarn télécharge pour la série
    `pin`, une par entrée de tarball_dependencies."""
    urls = []
    for spec in pin["tarball_dependencies"]:
        repo, commit = spec.split("#", 1)
        urls.append(CODELOAD_URL.format(repo=repo, commit=commit))
    return urls


def system_support(os_id, version_id, machine):
    """(True, "") si ce système reçoit ERPNext, sinon (False, raison).

    `os_id` et `version_id` sont ID et VERSION_ID de /etc/os-release,
    `machine` est platform.machine(). La raison est une clé i18n à %s et
    sa valeur, que l'appelant traduit par refusal_text().
    """
    return native.system_support(
        os_id,
        version_id,
        machine,
        SUPPORTED_SYSTEMS,
        REFUSE_MACHINE,
        REFUSE_SYSTEM,
    )


def valid_instance_name(name):
    """Vrai si `name` peut nommer une base, une unité et un dossier.

    La base « erpnext_<nom> » borne le nom à 24 caractères.
    """
    return common_instances.valid_instance_name(ERP, name)


def bench_ports(port):
    """{clé de common_site_config.json: numéro} des cinq ports d'un bench
    dont le serveur web écoute sur `port`, chacun décalé de BASE_PORTS
    d'autant que `port` l'est de DEFAULT_PORT. None si l'un sort de 1024
    à 65535."""
    offset = port - DEFAULT_PORT
    ports = {key: base + offset for key, base in BASE_PORTS.items()}
    if not all(1024 <= p <= 65535 for p in ports.values()):
        return None
    return ports


def redis_url(port):
    """URL redis de la boucle locale que bench pose pour `port`."""
    return f"redis://127.0.0.1:{port}"


def ports_config(ports):
    """Les valeurs de common_site_config.json qui fixent les ports
    `ports` (bench_ports) : numéros pour le web, socketio et l'observateur
    de fichiers, URL pour redis, redis_socketio sur redis_cache."""
    conf = {}
    for key, port in ports.items():
        conf[key] = redis_url(port) if key in REDIS_KEYS else port
    conf["redis_socketio"] = redis_url(ports["redis_cache"])
    return conf


def site_name(instance):
    """Nom du site frappe de l'instance : « <instance>.localhost », qu'un
    navigateur résout sur la boucle locale sans DNS."""
    return f"{instance}.localhost"


def prod_layout(instance, roots=None):
    """Chemins et compte d'une instance de production `instance`.

    Clés : user, le compte système qui fait tourner les services, du même
    nom que la base ; code, son dossier sous /opt, à ce compte ; bench, le
    bench frappe qu'il porte, à ce compte aussi, frappe écrivant dans
    sites/, logs/ et config/ ; sites ; tools et python, les outils et le
    Python d'uv partagés, au compte qui installe et lisibles de tous ;
    data, le dossier personnel du compte (caches d'uv, de yarn et de
    Chromium), à lui seul. `roots` vaut PROD_ROOTS par défaut.
    """
    roots = roots or PROD_ROOTS
    code = os.path.join(roots["code"], instance)
    bench = os.path.join(code, "frappe-bench")
    return {
        "user": db_name(ERP, instance),
        "code": code,
        "bench": bench,
        "sites": os.path.join(bench, "sites"),
        "tools": os.path.join(roots["code"], PROD_TOOLS_DIR),
        "python": os.path.join(roots["code"], PROD_PYTHON_DIR),
        "data": os.path.join(roots["data"], instance),
    }


def mariadb_admin(instance):
    """Compte MariaDB d'administration de l'instance : celui par lequel
    bench new-site crée la base et son compte. root reste intouché, et
    garde son authentification unix_socket."""
    return f"{db_name(ERP, instance)}_admin"


def mariadb_admin_sql(user, password):
    """SQL idempotent qui crée ou réaligne le compte `user`, avec tous les
    droits et celui de les donner, sur localhost et 127.0.0.1.

    frappe se connecte en TCP à 127.0.0.1 : selon que MariaDB résout ou non
    les noms (skip-name-resolve), le compte reconnu est l'un ou l'autre
    hôte, d'où les deux. Le mot de passe entre tel quel entre apostrophes :
    generate_secret ne rend que des lettres et des chiffres. Lève
    ValueError pour tout autre caractère, dans le compte comme dans le mot
    de passe.
    """
    if not _SECRET.match(password or ""):
        raise ValueError("the MariaDB password must be [A-Za-z0-9]+")
    if not re.fullmatch(r"[a-z][a-z0-9_]*", user or ""):
        raise ValueError(f"bad MariaDB account name {user!r}")
    lines = []
    for host in ("localhost", "127.0.0.1"):
        account = f"'{user}'@'{host}'"
        lines += [
            f"CREATE USER IF NOT EXISTS {account} IDENTIFIED BY '{password}';",
            f"ALTER USER {account} IDENTIFIED BY '{password}';",
            f"GRANT ALL PRIVILEGES ON *.* TO {account} WITH GRANT OPTION;",
        ]
    lines.append("FLUSH PRIVILEGES;")
    return "\n".join(lines) + "\n"


def mariadb_admin_granted(lines):
    """Vrai si les lignes `lines` de SHOW GRANTS FOR CURRENT_USER() portent
    ce que mariadb_admin_sql accorde : tous les droits sur *.*, avec celui
    de les donner."""
    return any(
        line.strip().startswith("GRANT ALL PRIVILEGES ON *.* TO ")
        and line.strip().endswith("WITH GRANT OPTION")
        for line in lines or ()
    )


def render_mariadb_conf():
    """Fichier de configuration MariaDB des bases frappe : utf8mb4 et la
    collation utf8mb4_unicode_ci que frappe donne à ses tables, imposés au
    serveur quel que soit le jeu de caractères qu'un client annonce, et
    utf8mb4 au client mariadb en ligne de commande.

    innodb_snapshot_isolation, actif par défaut depuis MariaDB 11.6.2, fait
    refuser par InnoDB la lecture verrouillante d'une ligne qu'une autre
    transaction a changée depuis le début de l'instantané : des
    enregistrements concurrents de frappe (web, workers, planificateur)
    échouent alors par intermittence. Il est coupé, comme le fait le
    service MariaDB de frappe_docker (--innodb-snapshot-isolation=OFF).
    Le préfixe « loose- » fait ignorer l'option par un serveur qui ne la
    connaît pas (MariaDB 10.11), au lieu de l'empêcher de démarrer."""
    return (
        "# ERPLibre : jeu de caractères des bases frappe (ERPNext).\n"
        "[mysqld]\n"
        "character-set-client-handshake = FALSE\n"
        "character-set-server = utf8mb4\n"
        "collation-server = utf8mb4_unicode_ci\n"
        "loose-innodb-snapshot-isolation = OFF\n"
        "\n"
        "[mysql]\n"
        "default-character-set = utf8mb4\n"
    )


def with_temp_conf(conf, values):
    """Copie de `conf` (common_site_config.json chargé) qui porte en plus
    `values`, des clés de TEMP_CONF_KEYS. Lève ValueError pour toute autre
    clé : seules celles-là sont retirées ensuite."""
    unknown = set(values) - set(TEMP_CONF_KEYS)
    if unknown:
        raise ValueError(f"not a temporary key: {sorted(unknown)}")
    out = dict(conf)
    out.update(values)
    return out


def without_temp_conf(conf):
    """Copie de `conf` sans aucune clé de TEMP_CONF_KEYS."""
    return {k: v for k, v in conf.items() if k not in TEMP_CONF_KEYS}


def dump_conf(conf):
    """Texte d'un common_site_config.json, au format que bench écrit
    (indentation 1, clés triées)."""
    return json.dumps(conf, indent=1, sort_keys=True)


def mariadb_version(text):
    """(majeur, mineur) de la version que rend « SELECT VERSION() »
    (« 10.11.7-MariaDB-2ubuntu2 » rend (10, 11)), None si illisible."""
    m = re.match(r"\s*([0-9]+)\.([0-9]+)\.", text or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def mariadb_below_pin(text, pin):
    """Vrai si la version de MariaDB `text` est sous pin["mariadb"], celle
    sur laquelle frappe teste la série ; faux pour une version illisible.
    frappe n'avertit lui-même que sous 10.6, sans bloquer."""
    found = mariadb_version(text)
    wanted = tuple(int(x) for x in pin["mariadb"].split("."))
    return found is not None and found < wanted


def ram_warning(mem_mb):
    """Vrai si `mem_mb` (MemTotal, en Mo) est sous RAM_RECOMMENDED_MB ;
    faux aussi quand la mémoire est inconnue (None)."""
    return mem_mb is not None and mem_mb < RAM_RECOMMENDED_MB


# Registre des instances, relatif à la racine : private/erpnext/.
REGISTRY = common_instances.registry_path(ERP)


def load_registry(root):
    """Instances connues, {nom: fiche}. {} s'il n'y a pas de registre.

    Un registre illisible lève RegistryError (common_instances.load_registry).
    """
    return common_instances.load_registry(ERP, root)
