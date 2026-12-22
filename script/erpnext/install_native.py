#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Installer ERPNext en natif : un bench frappe sur MariaDB, sans Odoo.

    python3 script/erpnext/install_native.py --instance erpnext \\
        [--port 8000] [--series 16] [--apps hrms,crm,payments] \\
        [--lang fr] [--mode dev|prod] [--web proxy|direct] \\
        [--no-demo] [--yes] [--dry-run]

Amorce légère : ce script ne demande que le python3 du système (Debian 13,
Ubuntu 24.04 et suivantes, amd64), aucune dépendance hors de la
bibliothèque standard. Il pose lui-même le reste, à des versions épinglées
par conf/supported_version_erpnext.json :

- MariaDB, redis, les en-têtes de compilation de mysqlclient et les
  bibliothèques de Chromium, par apt ;
- MariaDB réglé pour frappe (utf8mb4) et un compte d'administration propre
  à l'instance, par lequel bench new-site crée la base ;
- uv, qui installe le Python de la série et le venv de frappe-bench ;
- nvm, qui installe Node, puis yarn ;
- « bench init » sur l'étiquette épinglée de frappe, « bench get-app »
  d'erpnext et des applications optionnelles choisies par --apps, chacune
  sur son étiquette, chaque clone vérifié par son commit ;
- les cinq ports du bench, que --port décale ensemble ;
- Chromium, que frappe télécharge pour ses PDF, essayé une fois posé ;
- une unité systemd --user qui lance « bench start », et linger pour
  qu'elle démarre avec la machine ;
- le site « <instance>.localhost », ses applications, désigné site par
  défaut pour que 127.0.0.1:<port> le serve sans en-tête Host, puis les
  données de démonstration de demo_data.py (assistant de configuration
  terminé : société en CAD, Canada, langue, exercice courant ; modèle de
  taxes TPS et TVQ sur deux comptes distincts).

--mode prod installe la même instance en production (native_prod.py) :
un compte système à son nom, son bench sous /opt/erplibre-erpnext, les
outils partagés (uv et son Python, nvm et Node, frappe-bench) sous
/opt/erplibre-erpnext aussi, son dossier personnel sous
/var/lib/erplibre-erpnext ; chaque commande bench tourne sous ce compte.
Les ressources sont construites une fois, en mode production ; sept
services du système remplacent « bench start » : gunicorn, socketio, deux
ouvriers, le planificateur et les deux redis du bench. --web proxy (défaut)
lie gunicorn à 127.0.0.1 derrière un nginx qui sert /assets, /files et
/socket.io ; --web direct le lie à toutes les interfaces, et gunicorn sert
lui-même /assets et /files, sans temps réel.

Chaque téléchargement passe par curl, uv, nvm, npm, yarn, git ou requests
en HTTPS vers son adresse publique : le cache de téléchargement d'ERPLibre
le sert, en ligne comme hors ligne, et ces outils approuvent son autorité
par le magasin de certificats du système. Hors ligne, les dépôts git
(lib_erpnext.git_repositories) se servent depuis le miroir du cache.

Le mot de passe de l'administrateur vient de EL_ERPNEXT_ADMIN_PASSWORD ;
absent, il est généré. Saisi à la relance d'une installation finie, il est
reposé sur le site. Les secrets vivent dans secrets.env (0600) et ne
passent jamais par argv : bench new-site les lit dans
common_site_config.json, le temps de la commande seulement.

Les étapes sont numérotées et chacune constate avant d'agir : relancer
reprend là où une installation s'est arrêtée, et relancer une installation
finie ne refait rien. La première qui échoue arrête tout et dit pourquoi ;
rien n'est défait.
"""

import argparse
import contextlib
import getpass
import hashlib
import json
import os
import platform
import sys
import time

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.erp_common import archive as common_archive  # noqa: E402
from script.erp_common import db as common_db  # noqa: E402
from script.erp_common import native  # noqa: E402
from script.erp_common import process as common_process  # noqa: E402
from script.erp_common import steps as common_steps  # noqa: E402
from script.erp_common.native import (  # noqa: E402
    PROBE_VERSIONS,  # noqa: F401
    SYSTEM_CA_BUNDLE,
    default_lang,
    mkdirs,
    user_unit_dir,
    wait_user_manager,
)
from script.erp_common.steps import (  # noqa: E402
    Runner,
    StepError,
    generate_secret,
    read_secrets,
    t,
    tail,
)
from script.erpnext import lib_erpnext, units  # noqa: E402

ROOT = new_path

# Paquets du système. mysqlclient, que frappe demande, n'a pas de roue
# Linux : il se compile, d'où build-essential, pkg-config et
# libmariadb-dev ; bench refuse d'installer frappe v16 sans pkg-config.
# redis-server fournit le binaire des deux redis que bench lance lui-même.
# xz-utils ouvre l'archive de Node que nvm télécharge ; libatomic1 est une
# dépendance dynamique du binaire de Node, absente de l'image cloud
# minimale d'Ubuntu. Les suivants sont les bibliothèques partagées que
# chrome-headless-shell, le Chromium des PDF de frappe, demande au
# chargement (ses entrées NEEDED), sous leurs noms de Debian 13 et
# d'Ubuntu 24.04, et une police pour le texte des PDF.
APT_PACKAGES = (
    "mariadb-server",
    "mariadb-client",
    "redis-server",
    "git",
    "curl",
    "ca-certificates",
    "xz-utils",
    "libatomic1",
    "build-essential",
    "pkg-config",
    "libmariadb-dev",
    "libnss3",
    "libnspr4",
    "libdbus-1-3",
    "libatk1.0-0t64",
    "libatk-bridge2.0-0t64",
    "libatspi2.0-0t64",
    "libglib2.0-0t64",
    "libexpat1",
    "libx11-6",
    "libxcb1",
    "libxcomposite1",
    "libxdamage1",
    "libxext6",
    "libxfixes3",
    "libxrandr2",
    "libxkbcommon0",
    "libgbm1",
    "libudev1",
    "libasound2t64",
    "fonts-liberation",
)

# Fichier de configuration de MariaDB, lu après ceux du paquet (ordre
# alphabétique de /etc/mysql/mariadb.conf.d/).
MARIADB_CONF = "/etc/mysql/mariadb.conf.d/99-erplibre-frappe.cnf"

# Version du serveur MariaDB, lue par root sur sa socket : une ligne,
# « 11.8.3-MariaDB-0+deb13u1 » par exemple.
MARIADB_VERSION = ["sudo", "mariadb", "-N", "-B", "-e", "SELECT VERSION()"]

# Le client MariaDB, lancé sans sudo par le compte qui installe : il juge
# le compte d'administration de l'instance par son propre mot de passe
# (mariadb_account_ready). La version du serveur, puis ses droits.
MARIADB_CLIENT = "mariadb"
MARIADB_ACCOUNT_SQL = "SELECT VERSION(); SHOW GRANTS FOR CURRENT_USER()"
# Les deux voies par lesquelles le compte se joint, une par hôte de
# mariadb_admin_sql : la socket (localhost) et TCP sur 127.0.0.1.
MARIADB_ROUTES = (
    ("--protocol=socket",),
    ("--protocol=tcp", "--host=127.0.0.1"),
)

# Longueur de chaque secret d'une instance.
SECRET_LENGTHS = {"DB_ROOT_PASSWORD": 32, "ADMIN_PASSWORD": 20}

# Dossier du bench, dans le dossier d'état de l'instance.
BENCH_DIR = "frappe-bench"

# Réponse de /api/method/ping (frappe.ping, ouvert aux invités) : elle ne
# vient que d'un site frappe servi. Tentatives d'une seconde.
PING_PATH = "/api/method/ping"
PING_SIGNATURE = '"pong"'
PAGE_TRIES = 120

# Tentatives d'une seconde pour que les deux redis du bench écoutent après
# le démarrage de l'unité : bench new-site les demande.
REDIS_TRIES = 60

# Chromium de frappe, sous le bench (frappe.utils.print_utils,
# EXECUTABLE_PATHS de Linux).
CHROMIUM = os.path.join("chromium", "chrome-linux", "headless_shell")

# Le script des données de démonstration, à côté de celui-ci.
DEMO_SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "demo_data.py"
)

# Ligne témoin que demo_data.py écrit en dernier.
DEMO_MARKER = "ERPLIBRE_DEMO "

# bash -c qui active le Node de la version majeure reçue en premier
# argument, puis rend la version de yarn ; et celui qui installe la version
# de yarn reçue en second argument.
YARN_VERSION = (
    '. "$NVM_DIR/nvm.sh" --no-use; nvm use --silent "$1" && yarn --version'
)
YARN_INSTALL = (
    '. "$NVM_DIR/nvm.sh" --no-use; nvm use --silent "$1"'
    ' && npm install -g "yarn@$2"'
)

# Programmes lancés par le Python du bench, depuis son dossier sites/, le
# site en premier argument. INSTALLED_APPS rend en JSON les applications
# installées sur le site ; SET_PASSWORD pose le mot de passe de
# l'administrateur, lu sur l'entrée standard, jamais sur argv.
INSTALLED_APPS = (
    "import json, sys\n"
    "import frappe\n"
    "frappe.init(site=sys.argv[1], sites_path='.')\n"
    "frappe.connect()\n"
    "print(json.dumps(frappe.get_installed_apps()))\n"
    "frappe.destroy()\n"
)
SET_PASSWORD = (
    "import sys\n"
    "import frappe\n"
    "from frappe.utils.password import update_password\n"
    "password = sys.stdin.read().rstrip('\\n')\n"
    "frappe.init(site=sys.argv[1], sites_path='.')\n"
    "frappe.connect()\n"
    "update_password('Administrator', password)\n"
    "frappe.db.commit()\n"
    "frappe.destroy()\n"
)


def state_dir(instance):
    """~/.local/share/ERPLibre/erpnext/<instance>, XDG_DATA_HOME respecté."""
    return common_steps.state_dir(lib_erpnext.ERP, instance)


def tools_dir():
    """Outils partagés par les instances : uv, nvm, frappe-bench,
    archives téléchargées.

    Un dossier « .tools » à côté des instances : un nom d'instance commence
    par une lettre, il ne peut pas le prendre.
    """
    return os.path.join(os.path.dirname(state_dir("x")), ".tools")


# ---------------------------------------------------------------------------
# Contexte
# ---------------------------------------------------------------------------


# Variables d'autorité de certification que la commande distante exporte
# (qemu_install._qemu_ca_exports) et que bench, git, pip, uv et Node lisent :
# Context.account_env les transmet au compte de l'instance.
FORWARDED_CA_VARS = (
    "SSL_CERT_FILE",
    "CURL_CA_BUNDLE",
    "GIT_SSL_CAINFO",
    "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
    "PIP_CERT",
)


class Context:
    """Ce que les étapes partagent. Rien ici n'est affiché tel quel."""

    def __init__(self, args, facts, pin):
        self.args = args
        self.facts = facts
        self.pin = pin
        self.instance = args.instance
        self.port = args.port
        self.ports = lib_erpnext.bench_ports(args.port)
        self.apps = ["erpnext", *args.apps]
        self.prod = args.mode == "prod"
        self.state = state_dir(args.instance)
        self.tools = tools_dir()
        self.bench = os.path.join(self.state, BENCH_DIR)
        # Production : le compte système et son dossier personnel, les
        # outils et le Python d'uv partagés sous /opt, le bench du compte,
        # les unités du système, et l'adresse où gunicorn écoute.
        self.user = None
        self.home = None
        self.code = None
        self.python_dir = None
        self.host = "127.0.0.1"
        if self.prod:
            layout = lib_erpnext.prod_layout(args.instance)
            self.user = layout["user"]
            self.home = layout["data"]
            self.code = layout["code"]
            self.tools = layout["tools"]
            self.python_dir = layout["python"]
            self.bench = layout["bench"]
            if args.web == lib_erpnext.WEB_DIRECT:
                self.host = "0.0.0.0"
        self.downloads = os.path.join(self.tools, "downloads")
        self.uv = os.path.join(self.tools, f"uv-{pin['uv_version']}", "uv")
        self.nvm_dir = os.path.join(self.tools, f"nvm-{pin['nvm_version']}")
        self.bench_cli = os.path.join(self.tools, f"bench-{pin['bench']}")
        self.bench_bin = os.path.join(self.bench_cli, "bin", "bench")
        self.sites = os.path.join(self.bench, "sites")
        self.common_conf = os.path.join(self.sites, "common_site_config.json")
        self.bench_python = os.path.join(self.bench, "env", "bin", "python")
        self.site = lib_erpnext.site_name(args.instance)
        self.site_config = os.path.join(
            self.sites, self.site, "site_config.json"
        )
        self.secrets_file = os.path.join(self.state, "secrets.env")
        self.site_stamp = os.path.join(self.state, "site.json")
        self.log = os.path.join(self.state, "bench.log")
        self.unit = units.unit_name(args.instance)
        self.unit_path = os.path.join(user_unit_dir(), self.unit)
        self.units = (self.unit,)
        if self.prod:
            self.log = None
            self.units = units.prod_unit_names(args.instance)
            self.unit = self.units[0]
            self.unit_path = None
        self.db_name = common_db.db_name(lib_erpnext.ERP, args.instance)
        self.db_admin = lib_erpnext.mariadb_admin(args.instance)
        self.url = f"http://127.0.0.1:{args.port}"
        # Le Python d'uv et le dossier de Node, que les étapes uv et nvm
        # constatent ; à blanc, sans sonde concluante, un chemin indicatif.
        self.python_path = None
        self.node_dir = None
        self.secrets = {}
        # Vrai dès qu'une étape change ce que le serveur de développement a
        # chargé (unité, ports, applications, site par défaut) : il repart
        # avant la vérification.
        self.restart = False

    def path(self):
        """PATH des commandes bench : Node et yarn, uv, frappe-bench, puis
        celui du système. bench appelle uv, yarn, node et honcho par leur
        nom."""
        parts = [
            self.node_bin_dir(),
            os.path.dirname(self.uv),
            os.path.join(self.bench_cli, "bin"),
            "/usr/local/bin",
            "/usr/bin",
            "/bin",
        ]
        return ":".join(parts)

    def node_bin_dir(self):
        """Le dossier du binaire de Node, constaté par step_node ; à blanc,
        celui que nvm donnerait à la version majeure épinglée."""
        return self.node_dir or os.path.join(
            self.nvm_dir, "versions", "node", f"v{self.pin['node']}", "bin"
        )

    def env(self):
        """Environnement des commandes uv, nvm, npm, yarn et bench.

        uv et Node embarquent leurs propres autorités et ignorent le
        magasin du système : UV_SYSTEM_CERTS et NODE_EXTRA_CA_CERTS les y
        renvoient, REQUESTS_CA_BUNDLE fait de même pour requests, par qui
        frappe télécharge Chromium ; l'autorité du cache de téléchargement
        est ainsi approuvée comme par curl et git. L'audit de npm interroge
        un service qu'aucun cache ne rejoue : il est coupé. En production,
        uv pose son Python sous python_dir, que le compte de l'instance
        traverse, et copie les fichiers dans les venvs au lieu de les lier
        à son cache.
        """
        env = {
            "PATH": self.path(),
            "UV_SYSTEM_CERTS": "1",
            "UV_NO_PROGRESS": "1",
            "NVM_DIR": self.nvm_dir,
            "NPM_CONFIG_AUDIT": "false",
            "NPM_CONFIG_FUND": "false",
            "NPM_CONFIG_UPDATE_NOTIFIER": "false",
        }
        if os.path.exists(SYSTEM_CA_BUNDLE):
            if not os.environ.get("NODE_EXTRA_CA_CERTS"):
                env["NODE_EXTRA_CA_CERTS"] = SYSTEM_CA_BUNDLE
            if not os.environ.get("REQUESTS_CA_BUNDLE"):
                env["REQUESTS_CA_BUNDLE"] = SYSTEM_CA_BUNDLE
        if self.prod:
            env["UV_PYTHON_INSTALL_DIR"] = self.python_dir
            env["UV_LINK_MODE"] = "copy"
        return env

    def as_account(self, argv, **env):
        """`argv`, lancé sous le compte de l'instance en production, `env`
        posé par env : sudo ne transmet pas l'environnement ; tel quel en
        développement."""
        if not self.prod:
            return list(argv)
        pairs = [f"{k}={v}" for k, v in sorted(env.items())]
        return ["sudo", "-u", self.user, "env", *pairs, *argv]

    def account_env(self):
        """env() et HOME, le dossier personnel du compte de l'instance, où
        uv, yarn et Chromium gardent leurs caches, plus les autorités de
        certification que l'environnement de l'installateur nomme
        (FORWARDED_CA_VARS) : sudo les retire, et un clone ou un
        téléchargement à travers un cache qui les exige échouerait."""
        env = {
            k: os.environ[k] for k in FORWARDED_CA_VARS if os.environ.get(k)
        }
        env.update(self.env(), HOME=self.home)
        return env

    def run_bench(self, runner, *args, cwd=None):
        """Lance la commande bench `args` dans `cwd` (le bench par défaut),
        l'entrée standard vide (bench_argv) : sous le compte de l'instance
        en production, sous celui qui installe en développement."""
        argv = self.bench_argv(*args)
        cwd = cwd or self.bench
        if self.prod:
            argv = self.as_account(argv, **self.account_env())
            return runner.run(argv, input="", cwd=cwd)
        return runner.run(argv, input="", cwd=cwd, env=self.env())

    def read_json(self, runner, path):
        """Le JSON de `path` (read_conf) ; en production, lu sous sudo : les
        fichiers du bench appartiennent au compte de l'instance, et
        common_site_config.json passe à 0600 le temps de bench new-site."""
        if not self.prod:
            return read_conf(path)
        text = common_steps.sudo_read(runner, path)
        try:
            data = json.loads(text) if text else {}
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def write_json(self, runner, path, conf, mode):
        """Écrit `conf` dans `path` au format de bench (write_conf) ; en
        production, sous sudo, au compte de l'instance."""
        if not self.prod:
            write_conf(path, conf, mode)
            return
        runner.write(
            path,
            lib_erpnext.dump_conf(conf),
            mode=mode,
            sudo=True,
            owner=self.user,
            group=self.user,
        )

    def bench_argv(self, *args):
        """argv d'une commande bench. Les étapes la lancent avec une entrée
        standard vide : une question de bench reçoit la fin de fichier et
        échoue, au lieu d'attendre une réponse que personne ne tapera."""
        return [self.bench_bin, *args]


# ---------------------------------------------------------------------------
# Aides
# ---------------------------------------------------------------------------


def git_head(runner, path, prefix=()):
    """Le commit de HEAD du clone `path`, "" sans clone lisible. `prefix`
    lance git sous le compte propriétaire du clone (Context.as_account) :
    git refuse un dépôt qui appartient à un autre compte."""
    if not os.path.isdir(os.path.join(path, ".git")):
        return ""
    res = runner.probe([*prefix, "git", "-C", path, "rev-parse", "HEAD"])
    if not res or res[0]:
        return ""
    return res[1].strip()


def read_conf(path):
    """Le JSON de `path`, {} s'il manque ou ne se lit pas."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_conf(path, conf, mode):
    """Écrit `conf` dans `path` au format de bench, au mode `mode`, par un
    fichier voisin qui prend sa place : un lecteur concurrent (le serveur
    qui tourne) ne voit jamais un JSON à moitié écrit."""
    part = path + ".part"
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(lib_erpnext.dump_conf(conf))
    os.chmod(part, mode)
    os.replace(part, path)


def bench_apps(ctx):
    """Les applications que sites/apps.txt déclare au bench."""
    try:
        with open(os.path.join(ctx.sites, "apps.txt"), encoding="utf-8") as f:
            return [x.strip() for x in f if x.strip()]
    except OSError:
        return []


def site_python(ctx, runner, code, *args, input=None):
    """Lance `code` par le Python du bench depuis sites/, le site en
    premier argument, sous le compte de l'instance en production, seul à
    lire site_config.json ; rend (code, sortie)."""
    argv = [ctx.bench_python, "-c", code, ctx.site, *args]
    if ctx.prod:
        argv = ctx.as_account(argv)
        if input is None:
            res = runner.probe(argv, cwd=ctx.sites)
            return res if res else (1, "")
        return runner.run(argv, input=input, cwd=ctx.sites)
    if input is None:
        res = runner.probe(argv, cwd=ctx.sites)
        return res if res else (1, "")
    return runner.run(argv, input=input, cwd=ctx.sites, env=ctx.env())


def installed_site_apps(ctx, runner):
    """Applications installées sur le site, ou None s'il ne répond pas."""
    if not os.path.exists(ctx.site_config):
        return None
    code, out = site_python(ctx, runner, INSTALLED_APPS)
    if code:
        return None
    try:
        apps = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None
    return apps if isinstance(apps, list) else None


def read_stamp(path):
    """Le témoin du site : {"admin_password_sha256": empreinte}, {} sans
    fichier lisible."""
    return read_conf(path)


def password_sum(password):
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Étapes
# ---------------------------------------------------------------------------


def step_preflight(ctx, runner):
    ok, reason = lib_erpnext.system_support(
        ctx.facts["os_id"], ctx.facts["version_id"], ctx.facts["machine"]
    )
    if not ok:
        raise StepError(lib_erpnext.refusal_text(reason, t), resumable=False)
    if not ctx.facts["has_systemd"]:
        raise StepError(
            t("ERPNext needs systemd: its server runs as a user unit."),
            resumable=False,
        )
    if ctx.facts["uid"] == 0:
        raise StepError(
            t(
                "ERPNext installs under a regular account with sudo:"
                " bench refuses to run as root."
            ),
            resumable=False,
        )
    try:
        known = lib_erpnext.load_registry(ROOT)
    except lib_erpnext.RegistryError as e:
        raise StepError(
            t("ERPNext registry unreadable: %s") % e, resumable=False
        ) from e
    entry = known.get(ctx.instance)
    mode = "prod" if ctx.prod else "dev"
    if entry and (entry.get("mode") or "dev") != mode:
        raise StepError(
            t("Instance %s already exists in %s mode.")
            % (ctx.instance, entry.get("mode") or "dev"),
            resumable=False,
        )
    if entry and int(entry.get("port") or 0) != ctx.port:
        raise StepError(
            t("Instance %s already exists on port %s.")
            % (ctx.instance, entry.get("port")),
            resumable=False,
        )
    if entry:
        # Une application installée par un passage précédent reste dans
        # la liste : la vérification et la fiche la couvrent encore.
        kept = set(ctx.apps) | set(entry.get("apps") or ())
        ctx.apps = [
            a for a in ("erpnext", *lib_erpnext.OPTIONAL_APPS) if a in kept
        ]
    ours = set(ctx.ports.values())
    for name, other in sorted(known.items()):
        if name == ctx.instance:
            continue
        theirs = lib_erpnext.bench_ports(int(other.get("port") or 0)) or {}
        if ours & set(theirs.values()):
            raise StepError(
                t("Port %s is already used by instance %s.")
                % (ctx.port, name),
                resumable=False,
            )
    if not unit_active(ctx, runner):
        for key, port in sorted(ctx.ports.items()):
            if not ctx.facts["port_free"](port):
                raise StepError(
                    t(
                        "Port %s (%s) is already taken on 127.0.0.1:"
                        " choose another --port."
                    )
                    % (port, key),
                    resumable=False,
                )
    if ctx.facts["registry_committable"]:
        raise StepError(
            t(
                "%s is not ignored by git: add /%s/ to the .gitignore at the"
                " root of the repository before installing."
            )
            % (lib_erpnext.REGISTRY, os.path.dirname(lib_erpnext.REGISTRY)),
            resumable=False,
        )
    if lib_erpnext.ram_warning(ctx.facts.get("mem_mb")):
        runner.out(
            "      "
            + t("Warning: %s MB of RAM, ERPNext recommends %s MB.")
            % (ctx.facts["mem_mb"], lib_erpnext.RAM_RECOMMENDED_MB)
        )
    return t("ok")


def unit_active(ctx, runner):
    """Vrai si l'unité de l'instance tourne : les ports qu'elle tient sont
    alors ceux de son propre bench, et relancer l'installation les garde.
    En développement, l'unité systemd --user ; en production, les unités
    du système, dont l'une suffit à tenir un port."""
    if ctx.prod:
        res = runner.probe(["systemctl", "is-active", "--quiet", *ctx.units])
        return bool(res) and res[0] == 0
    return native.user_unit_active(runner, ctx.facts["uid"], ctx.unit)


def step_packages(ctx, runner):
    return native.install_packages(
        runner, APT_PACKAGES, ctx.args.yes, ask=input
    )


def step_db_service(ctx, runner):
    res = runner.probe(["systemctl", "is-active", "--quiet", "mariadb"])
    if res and res[0] == 0:
        return t("already done")
    code, out = runner.run(["sudo", "systemctl", "enable", "--now", "mariadb"])
    if code:
        raise StepError(t("Database server does not start."), tail(out))
    return t("ok")


def ensure_secrets(ctx, runner):
    """Complète ctx.secrets et les écrit dans secrets.env (0600).

    Relancée après un échec, l'installation reprend les MÊMES valeurs : le
    compte d'administration de MariaDB est réaligné sur le mot de passe du
    fichier, et le site reçoit le même mot de passe d'administrateur.
    """
    for name, length in SECRET_LENGTHS.items():
        if not ctx.secrets.get(name):
            ctx.secrets[name] = generate_secret(length)
    mkdirs(runner, ctx.state)
    lines = "".join(f"{k}={v}\n" for k, v in sorted(ctx.secrets.items()))
    runner.write(ctx.secrets_file, lines, mode=0o600)


def read_text(path):
    """Le texte de `path` lu sans sudo, ou None s'il ne se lit pas."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def mariadb_account_ready(ctx, runner):
    """(prêt, version du serveur) du compte d'administration de
    l'instance, jugé sans sudo.

    Prêt quand le client MariaDB s'y connecte par chacune des
    MARIADB_ROUTES avec le mot de passe de secrets.env et que
    SHOW GRANTS y montre ce que mariadb_admin_sql accorde
    (lib_erpnext.mariadb_admin_granted). Le compte et le mot de passe
    passent par un fichier d'options 0600 du dossier d'état, retiré
    ensuite, jamais par la ligne de commande. (False, "") à blanc ou au
    premier écart."""
    if runner.dry_run:
        return False, ""
    options = os.path.join(ctx.state, "mariadb-probe.cnf")
    runner.write(
        options,
        "[client]\n"
        f"user={ctx.db_admin}\n"
        f"password={ctx.secrets['DB_ROOT_PASSWORD']}\n",
        mode=0o600,
    )
    version = ""
    try:
        for route in MARIADB_ROUTES:
            res = runner.probe(
                [
                    MARIADB_CLIENT,
                    f"--defaults-extra-file={options}",
                    *route,
                    "-N",
                    "-B",
                    "-e",
                    MARIADB_ACCOUNT_SQL,
                ]
            )
            if not res or res[0]:
                return False, ""
            lines = res[1].strip().splitlines()
            if not lines or not lib_erpnext.mariadb_admin_granted(lines[1:]):
                return False, ""
            version = lines[0].strip()
    finally:
        with contextlib.suppress(OSError):
            os.remove(options)
    return True, version


def step_mariadb(ctx, runner):
    """Règle MariaDB pour frappe : utf8mb4 (render_mariadb_conf), le
    serveur relancé quand ce fichier change ; un avertissement si sa
    version est sous celle que frappe teste ; puis le compte
    d'administration de l'instance, créé ou réaligné sur secrets.env par
    « sudo mariadb », le SQL et son mot de passe passant par l'entrée
    standard.

    Une installation finie ne demande pas sudo : quand le fichier, lisible
    de tous (0644), est déjà celui-là et que le compte répond par son mot
    de passe avec ses droits (mariadb_account_ready), l'étape est déjà
    faite. Tout autre cas reprend le chemin sous sudo, qui pose les deux."""
    ensure_secrets(ctx, runner)
    text = lib_erpnext.render_mariadb_conf()
    current = ctx.facts.get("read_text", read_text)(MARIADB_CONF)
    if current == text:
        ready, version = mariadb_account_ready(ctx, runner)
        if ready:
            warn_mariadb_version(ctx, runner, version)
            return t("already done")
    if current is None:
        current = common_steps.sudo_read(runner, MARIADB_CONF)
    changed = current != text
    if changed:
        runner.write(MARIADB_CONF, text, mode=0o644, sudo=True, owner="root")
        code, out = runner.run(["sudo", "systemctl", "restart", "mariadb"])
        if code:
            raise StepError(
                t("MariaDB does not restart with %s.") % MARIADB_CONF,
                tail(out),
            )
    warn_mariadb_version(ctx, runner)
    sql = lib_erpnext.mariadb_admin_sql(
        ctx.db_admin, ctx.secrets["DB_ROOT_PASSWORD"]
    )
    code, out = runner.run(["sudo", "mariadb"], input=sql)
    if code:
        raise StepError(
            t("Cannot create the MariaDB account %s.") % ctx.db_admin,
            tail(out),
        )
    return t("ok")


def warn_mariadb_version(ctx, runner, text=None):
    """Avertit, sans refuser, quand le serveur MariaDB de la distribution
    est sous la version sur laquelle frappe teste la série (pin
    « mariadb ») : Ubuntu 24.04 livre la 10.11, que frappe accepte sans
    rien dire. `text` est la version déjà lue ; None la lit par
    MARIADB_VERSION, sous sudo. Une version illisible, ou l'essai à blanc,
    ne dit rien."""
    if text is None:
        res = runner.probe(MARIADB_VERSION)
        if not res or res[0]:
            return
        text = res[1].strip().splitlines()[-1] if res[1].strip() else ""
    if lib_erpnext.mariadb_below_pin(text, ctx.pin):
        runner.out(
            "      "
            + t(
                "Warning: MariaDB %s is older than %s, the version Frappe"
                " v%s is tested on."
            )
            % (text, ctx.pin["mariadb"], ctx.pin["series"])
        )


def step_uv(ctx, runner):
    return native.install_uv(
        runner,
        ctx.uv,
        ctx.pin["uv_version"],
        ctx.pin["uv_url"],
        ctx.pin["uv_sha256"],
        ctx.downloads,
    )


def step_python(ctx, runner):
    python = ctx.pin["python"]
    find = [ctx.uv, "python", "find", "--managed-python", python]
    if ctx.prod:
        # Une sonde ne reçoit pas d'environnement : le dossier du Python
        # d'uv passe par env.
        find = ["env", f"UV_PYTHON_INSTALL_DIR={ctx.python_dir}", *find]
    res = runner.probe(find)
    if res and res[0] == 0 and res[1].strip():
        ctx.python_path = res[1].strip().splitlines()[-1]
        return t("already done")
    code, out = runner.run(
        [ctx.uv, "python", "install", "--no-bin", python], env=ctx.env()
    )
    if code:
        raise StepError(t("uv cannot install Python %s.") % python, tail(out))
    res = runner.probe(find)
    if res and res[0] == 0 and res[1].strip():
        ctx.python_path = res[1].strip().splitlines()[-1]
    elif not runner.dry_run:
        raise StepError(t("uv cannot install Python %s.") % python)
    return f"Python {python}"


def step_node(ctx, runner):
    result = native.install_node(
        runner,
        ctx.nvm_dir,
        ctx.pin["nvm_url"],
        ctx.pin["nvm_sha256"],
        ctx.pin["node"],
        ctx.env(),
    )
    res = runner.probe(
        [
            "env",
            f"NVM_DIR={ctx.nvm_dir}",
            "bash",
            "-c",
            native.NVM_WHICH,
            "bash",
            ctx.pin["node"],
        ]
    )
    if res and res[0] == 0 and res[1].strip():
        ctx.node_dir = os.path.dirname(res[1].strip().splitlines()[-1])
    elif not runner.dry_run:
        raise StepError(t("nvm cannot install Node %s.") % ctx.pin["node"])
    return result


def step_yarn(ctx, runner):
    node, yarn = ctx.pin["node"], ctx.pin["yarn"]
    res = runner.probe(
        [
            "env",
            f"NVM_DIR={ctx.nvm_dir}",
            "bash",
            "-c",
            YARN_VERSION,
            "bash",
            node,
        ]
    )
    if res and res[0] == 0 and res[1].strip().endswith(yarn):
        return t("already done")
    code, out = runner.run(
        ["bash", "-c", YARN_INSTALL, "bash", node, yarn], env=ctx.env()
    )
    if code:
        raise StepError(t("npm cannot install yarn %s.") % yarn, tail(out))
    return f"yarn {yarn}"


def step_bench_cli(ctx, runner):
    """frappe-bench à sa version épinglée, dans un venv à lui sous les
    outils, créé par uv avec le Python de la série."""
    version = ctx.pin["bench"]
    python = os.path.join(ctx.bench_cli, "bin", "python")
    found = native.probe_versions(runner, python, ["frappe-bench"])
    if found.get("frappe-bench") == version and os.path.exists(ctx.bench_bin):
        return t("already done")
    commands = [
        [
            ctx.uv,
            "venv",
            "--managed-python",
            "--python",
            ctx.pin["python"],
            "--clear",
            ctx.bench_cli,
        ],
        [
            ctx.uv,
            "pip",
            "install",
            "--python",
            python,
            f"frappe-bench=={version}",
        ],
    ]
    for argv in commands:
        code, out = runner.run(argv, env=ctx.env())
        if code:
            raise StepError(
                t("Cannot install frappe-bench %s.") % version, tail(out)
            )
    return f"frappe-bench {version}"


def check_clone(ctx, runner, app):
    """Vrai si apps/<app> est le clone épinglé ; faux sans clone. Lève
    StepError (non reprenable) pour un clone à un autre commit : une
    étiquette déplacée en amont, ou un bench d'un autre épinglage, qu'une
    installation ne met pas à jour."""
    ref = lib_erpnext.app_ref(ctx.pin, app)
    path = os.path.join(ctx.bench, "apps", app)
    head = git_head(runner, path, ctx.as_account([]))
    if not head:
        if os.path.exists(path):
            raise StepError(
                t(
                    "%s exists but is not a git clone: remove it,"
                    " then run again."
                )
                % path,
                resumable=False,
            )
        return False
    if head != ref["commit"]:
        raise StepError(
            t("%s is at commit %s, the pin %s is commit %s.")
            % (path, head, ref["tag"], ref["commit"]),
            resumable=False,
        )
    return True


def step_bench(ctx, runner):
    """« bench init » sur l'étiquette épinglée de frappe.

    --rollback efface un bench dont l'initialisation échoue, et bench sort
    alors sur 0 : un code nul sans clone ni dossier est un échec
    reprenable, la relance repartant d'un dossier absent. Un dossier
    présent sans clone de frappe ni
    Python (une initialisation tuée en cours de route) est refusé en le
    nommant, faute de savoir ce qu'il porte. En production, bench init
    tourne dans le dossier du compte de l'instance, sans construire les
    ressources : native_prod.step_assets les construit une fois."""
    if os.path.isdir(ctx.bench):
        complete = os.path.exists(ctx.bench_python) and "frappe" in bench_apps(
            ctx
        )
        if not complete:
            raise StepError(
                t("%s is an incomplete bench: remove it, then run again.")
                % ctx.bench,
                resumable=False,
            )
        check_clone(ctx, runner, "frappe")
        return t("already done")
    python = ctx.python_path or ctx.pin["python"]
    args = [
        "init",
        "--frappe-branch",
        ctx.pin["frappe"]["tag"],
        "--python",
        python,
        "--no-backups",
        "--rollback",
    ]
    if ctx.prod:
        args.append("--skip-assets")
    args.append(BENCH_DIR)
    code, out = ctx.run_bench(runner, *args, cwd=ctx.code or ctx.state)
    if code:
        raise StepError(t("bench init failed."), tail(out))
    if not runner.dry_run and not check_clone(ctx, runner, "frappe"):
        # Avec --rollback, bench init rattrape l'erreur, affiche sa trace,
        # efface le dossier et sort sur 0 : sans dossier, c'est un échec
        # que la relance reprend en refaisant l'initialisation.
        if not os.path.isdir(ctx.bench):
            raise StepError(t("bench init failed."), tail(out))
        # Le dossier reste, sans clone : la relance le refuserait comme
        # bench incomplet, d'où un refus qui le dit tout de suite.
        incomplete = (
            t("%s is an incomplete bench: remove it, then run again.")
            % ctx.bench
        )
        raise StepError(
            t("bench init left no frappe clone."),
            "\n".join(x for x in (tail(out), incomplete) if x),
            resumable=False,
        )
    return f"frappe {ctx.pin['frappe']['tag']}"


def step_get_apps(ctx, runner):
    """« bench get-app » d'erpnext puis des applications choisies, chacune
    sur son étiquette, dans l'ordre où leurs dépendances l'exigent."""
    fetched = []
    for app in ctx.apps:
        cloned = check_clone(ctx, runner, app)
        if cloned and app in bench_apps(ctx):
            continue
        ref = lib_erpnext.app_ref(ctx.pin, app)
        args = ["get-app", "--branch", ref["tag"], lib_erpnext.app_url(app)]
        if ctx.prod:
            args.insert(1, "--skip-assets")
        # Un clone que bench n'a pas inscrit (get-app interrompu) se
        # reprend par --overwrite, sans la question que get-app poserait.
        if cloned:
            args.append("--overwrite")
        code, out = ctx.run_bench(runner, *args)
        if code:
            raise StepError(t("bench get-app %s failed.") % app, tail(out))
        if not runner.dry_run and not check_clone(ctx, runner, app):
            raise StepError(t("bench get-app left no %s clone.") % app)
        fetched.append(f"{app} {ref['tag']}")
        ctx.restart = True
    return ", ".join(fetched) if fetched else t("already done")


def step_ports(ctx, runner):
    """Les cinq ports du bench (lib_erpnext.bench_ports) dans
    common_site_config.json ; s'ils changent, bench régénère la
    configuration de ses redis et son Procfile, qui les portent.

    S'y ajoute webserver_host, 127.0.0.1 : le serveur socketio authentifie
    chaque connexion par un appel à frappe, qu'il fait alors sur la boucle
    locale au port du serveur web (realtime/utils.js get_url) au lieu de
    l'adresse de la page (l'en-tête Origin). Celle-ci est injoignable
    depuis la VM quand la page passe par un tunnel dont le port local
    n'est pas celui du serveur web, en développement, ou derrière un
    certificat auto-signé ou un mandataire TLS d'amont, en production.

    Quand bench échoue, le fichier reprend ses anciens ports : la relance
    voit encore l'écart et régénère les deux."""
    wanted = lib_erpnext.ports_config(ctx.ports)
    wanted["webserver_host"] = "127.0.0.1"
    conf = ctx.read_json(runner, ctx.common_conf)
    if all(conf.get(k) == v for k, v in wanted.items()):
        return t("already done")
    previous = dict(conf)
    if runner.dry_run:
        runner.out(f"      [dry-run] ports {ctx.ports} -> {ctx.common_conf}")
    else:
        conf.update(wanted)
        ctx.write_json(runner, ctx.common_conf, conf, 0o644)
    for args in (("setup", "redis"), ("setup", "procfile", "--yes")):
        code, out = ctx.run_bench(runner, *args)
        if code:
            if not runner.dry_run:
                ctx.write_json(runner, ctx.common_conf, previous, 0o644)
            raise StepError(t("bench %s failed.") % " ".join(args), tail(out))
    ctx.restart = True
    return t("ok")


def step_chromium(ctx, runner):
    """Chromium, que frappe télécharge pour rendre ses PDF, posé par
    « bench setup-chrome » puis essayé : une bibliothèque partagée qui
    manque se nomme ici, au lieu d'échouer au premier PDF."""
    exe = os.path.join(ctx.bench, CHROMIUM)
    probe = [exe, "--version"]
    if os.path.exists(exe):
        res = runner.probe(probe)
        if res and res[0] == 0:
            return t("already done")
    else:
        code, out = ctx.run_bench(runner, "setup-chrome")
        if code:
            raise StepError(t("bench setup-chrome failed."), tail(out))
    if runner.dry_run:
        return t("ok")
    res = runner.probe(probe)
    if res and res[0] == 0:
        return res[1].strip().splitlines()[-1] if res[1].strip() else t("ok")
    ldd = runner.probe(["ldd", exe])
    missing = [
        line.split()[0]
        for line in (ldd[1] if ldd else "").splitlines()
        if "not found" in line
    ]
    raise StepError(
        t("Chromium does not run: %s") % (", ".join(missing) or exe),
        tail(res[1] if res else ""),
    )


def step_unit(ctx, runner):
    """L'unité systemd --user de « bench start », écrite si elle change,
    puis démarrée (relancée si elle a changé) : bench new-site a besoin
    des redis du bench, que seule l'unité lance."""
    text = units.render_user_unit(
        ctx.instance, ctx.bench, ctx.bench_bin, ctx.path(), ctx.log
    )
    current = None
    try:
        with open(ctx.unit_path, encoding="utf-8") as f:
            current = f.read()
    except OSError:
        pass
    changed = current != text
    if changed:
        mkdirs(runner, os.path.dirname(ctx.unit_path), mode=0o755)
        runner.write(ctx.unit_path, text, mode=0o644)
    action = "restart" if (changed or ctx.restart) else "start"
    native.enable_user_unit(
        runner,
        ctx.facts["user"],
        ctx.facts["uid"],
        ctx.unit,
        action=action,
        wait=wait_user_manager,
    )
    ctx.restart = False
    if not runner.dry_run and not wait_redis(ctx):
        raise StepError(
            t("The redis of the bench do not answer on ports %s and %s.")
            % (ctx.ports["redis_queue"], ctx.ports["redis_cache"]),
            t("See: %s") % ctx.log,
        )
    return ctx.unit


def wait_redis(ctx, tries=REDIS_TRIES):
    """Vrai dès que les deux ports redis du bench sont tenus, sondés une
    fois par seconde, `tries` fois au plus."""
    sleep = ctx.facts.get("sleep", time.sleep)
    ports = (ctx.ports["redis_queue"], ctx.ports["redis_cache"])
    for attempt in range(tries):
        if attempt:
            sleep(1)
        if not any(ctx.facts["port_free"](p) for p in ports):
            return True
    return False


@contextlib.contextmanager
def new_site_secrets(ctx, runner):
    """Pose dans common_site_config.json, le temps du bloc, le compte et
    le mot de passe d'administration de MariaDB et celui de
    l'administrateur du site, que bench new-site lit faute d'options. Le
    fichier passe à 0600 pendant ce temps ; ensuite, relu, il perd ces
    seules clés et reprend son mode, même quand le bloc lève. En
    production, il se lit et s'écrit sous sudo (Context.read_json)."""
    if runner.dry_run:
        runner.out(
            f"      [dry-run] secrets for new-site in {ctx.common_conf}"
        )
        yield
        return
    try:
        mode = os.stat(ctx.common_conf).st_mode & 0o777
    except OSError:
        mode = 0o644
    conf = lib_erpnext.with_temp_conf(
        ctx.read_json(runner, ctx.common_conf),
        {
            "root_login": ctx.db_admin,
            "root_password": ctx.secrets["DB_ROOT_PASSWORD"],
            "admin_password": ctx.secrets["ADMIN_PASSWORD"],
        },
    )
    ctx.write_json(runner, ctx.common_conf, conf, 0o600)
    try:
        yield
    finally:
        clean = lib_erpnext.without_temp_conf(
            ctx.read_json(runner, ctx.common_conf)
        )
        ctx.write_json(runner, ctx.common_conf, clean, mode)


def write_stamp(ctx, runner):
    stamp = {
        "admin_password_sha256": password_sum(ctx.secrets["ADMIN_PASSWORD"])
    }
    runner.write(
        ctx.site_stamp, json.dumps(stamp, indent=2, sort_keys=True) + "\n"
    )


def step_site(ctx, runner):
    """Le site de l'instance, sur la base « erpnext_<instance> ».

    Le témoin site.json ne s'écrit qu'après un bench new-site réussi : un
    dossier de site sans témoin vient d'une création interrompue, que
    --force reprend en recréant la base. Le fichier du site, qui porte le
    mot de passe de sa base, passe à 0600."""
    if os.path.exists(ctx.site_stamp) and os.path.exists(ctx.site_config):
        harden_site_config(ctx, runner)
        return t("already done")
    args = ["new-site", ctx.site, "--db-name", ctx.db_name]
    if os.path.isdir(os.path.dirname(ctx.site_config)):
        args.append("--force")
    with new_site_secrets(ctx, runner):
        code, out = ctx.run_bench(runner, *args)
    if code:
        raise StepError(t("bench new-site failed."), tail(out))
    harden_site_config(ctx, runner)
    write_stamp(ctx, runner)
    ctx.restart = True
    return ctx.site


def harden_site_config(ctx, runner):
    """site_config.json en 0600. En production, sous sudo, et les dossiers
    privés du site et les journaux en 0700 : nginx sert sites/ et ne doit
    y lire que les ressources et les fichiers publics."""
    if runner.dry_run or not os.path.exists(ctx.site_config):
        return
    if not ctx.prod:
        os.chmod(ctx.site_config, 0o600)
        return
    site = os.path.dirname(ctx.site_config)
    private = [
        p
        for p in (
            os.path.join(site, "private"),
            os.path.join(site, "logs"),
            os.path.join(ctx.bench, "logs"),
        )
        if os.path.isdir(p)
    ]
    for argv in (
        ["sudo", "chmod", "600", ctx.site_config],
        ["sudo", "chmod", "700", *private] if private else None,
    ):
        if argv:
            common_steps.run_or_fail(
                runner, argv, t("Cannot set the permissions of %s.") % site
            )


def step_site_apps(ctx, runner):
    """« bench install-app » de chaque application du bench que le site
    n'a pas encore, dans l'ordre de ctx.apps."""
    if runner.dry_run:
        for app in ctx.apps:
            argv = ctx.bench_argv("--site", ctx.site, "install-app", app)
            runner.run(ctx.as_account(argv))
        return t("ok")
    installed = installed_site_apps(ctx, runner)
    if installed is None:
        raise StepError(t("The site %s does not answer.") % ctx.site)
    added = []
    for app in ctx.apps:
        if app in installed:
            continue
        code, out = ctx.run_bench(
            runner, "--site", ctx.site, "install-app", app
        )
        if code:
            raise StepError(t("bench install-app %s failed.") % app, tail(out))
        added.append(app)
    if not added:
        return t("already done")
    ctx.restart = True
    return ", ".join(added)


def step_default_site(ctx, runner):
    """Le site désigné par défaut : « bench serve » le sert alors à toute
    requête, sans en-tête Host, et le serveur socketio le prend pour une
    connexion à 127.0.0.1 (realtime/middlewares/authenticate.js). Le
    serveur lit ce choix au démarrage.

    Le choix est jugé dans les fichiers, pas au code de sortie : « bench
    use » d'un site sans site_config.json écrit « Site … does not exist »
    et sort en 0 sans rien changer (frappe.commands.site.use). Il tient
    quand common_site_config.json nomme le site et que le site_config.json
    de celui-ci se lit."""

    def pose():
        return ctx.read_json(runner, ctx.common_conf).get(
            "default_site"
        ) == ctx.site and bool(ctx.read_json(runner, ctx.site_config))

    if pose():
        return t("already done")
    code, out = ctx.run_bench(runner, "use", ctx.site)
    if code:
        raise StepError(t("bench use failed."), tail(out))
    if not runner.dry_run and not pose():
        raise StepError(
            t("bench use did not make %s the default site.") % ctx.site,
            tail(out),
        )
    ctx.restart = True
    return ctx.site


def step_admin_password(ctx, runner):
    """Le mot de passe de l'administrateur suit secrets.env.

    Le témoin site.json garde l'empreinte du dernier mot de passe posé ;
    une empreinte qui diffère (EL_ERPNEXT_ADMIN_PASSWORD à la relance, ou
    un passage précédent qui a échoué ici) le repose par SET_PASSWORD, le
    mot de passe passant par l'entrée standard."""
    wanted = password_sum(ctx.secrets["ADMIN_PASSWORD"])
    if read_stamp(ctx.site_stamp).get("admin_password_sha256") == wanted:
        return t("already done")
    code, out = site_python(
        ctx, runner, SET_PASSWORD, input=ctx.secrets["ADMIN_PASSWORD"] + "\n"
    )
    if code:
        raise StepError(t("Cannot set the admin password."), tail(out))
    write_stamp(ctx, runner)
    return t("admin password set")


def demo_argv(ctx):
    return [
        ctx.bench_python,
        DEMO_SCRIPT,
        "--site",
        ctx.site,
        "--lang",
        ctx.args.lang,
    ]


def step_demo(ctx, runner):
    """Les données de démonstration de demo_data.py, lancé par le Python du
    bench depuis sites/. En production, le script tourne sous le compte de
    l'instance et lui arrive par l'entrée standard, le clone ERPLibre
    pouvant vivre dans un dossier personnel que ce compte ne traverse
    pas."""
    if ctx.args.no_demo:
        return t("skipped")
    if ctx.prod:
        with open(DEMO_SCRIPT, encoding="utf-8") as f:
            script = f.read()
        argv = ctx.as_account(
            [
                ctx.bench_python,
                "-",
                "--site",
                ctx.site,
                "--lang",
                ctx.args.lang,
            ],
            HOME=ctx.home,
        )
        code, out = runner.run(argv, input=script, cwd=ctx.sites)
    else:
        code, out = runner.run(demo_argv(ctx), cwd=ctx.sites, env=ctx.env())
    if runner.dry_run:
        return t("ok")
    marker = [x for x in out.splitlines() if x.startswith(DEMO_MARKER)]
    if code or not marker:
        raise StepError(t("Demo data failed."), tail(out))
    done = marker[-1][len(DEMO_MARKER) :].strip()
    return t("already done") if done == "-" else done


def step_serve(ctx, runner):
    """Relance le serveur de développement quand une étape a changé ce
    qu'il a chargé, puis attend que le site réponde sur 127.0.0.1."""
    restarted = False
    if ctx.restart:
        code, out = runner.run(
            ["systemctl", "--user", "restart", ctx.unit],
            env=native.user_bus_env(ctx.facts["uid"]),
        )
        if code:
            raise StepError(
                t("systemctl --user does not answer: %s")
                % f"systemctl --user restart {ctx.unit}",
                tail(out),
            )
        ctx.restart = False
        restarted = True
    if runner.dry_run:
        return t("ok")
    if not page_answers(ctx):
        raise StepError(
            t("The unit runs, but %s does not answer.") % ctx.url,
            t("See: %s") % ctx.log,
        )
    return t("restarted") if restarted else t("ok")


def page_answers(ctx, tries=None):
    """Vrai dès que PING_PATH répond « pong » sur ctx.url, demandé une fois
    par seconde, `tries` (PAGE_TRIES) fois au plus : le serveur charge
    frappe et le site avant de servir."""
    get = ctx.facts["http_get"]
    sleep = ctx.facts.get("sleep", time.sleep)
    for attempt in range(tries or PAGE_TRIES):
        if attempt:
            sleep(1)
        if PING_SIGNATURE in (get(ctx.url + PING_PATH) or ""):
            return True
    return False


def step_check(ctx, runner):
    """Chaque clone à son commit épinglé, et aucun secret resté dans
    common_site_config.json. new_site_secrets retire ses clés même quand
    bench new-site échoue, et une création interrompue se reprend à
    l'étape du site : une clé restée ici vient d'ailleurs, qu'aucune
    relance ne retire, d'où un refus non reprenable qui nomme les clés,
    jamais leurs valeurs."""
    if runner.dry_run:
        return t("ok")
    for app in ("frappe", *ctx.apps):
        if not check_clone(ctx, runner, app):
            raise StepError(t("%s is missing from the bench.") % app)
    conf = ctx.read_json(runner, ctx.common_conf)
    left = set(conf) & set(lib_erpnext.TEMP_CONF_KEYS)
    if left:
        raise StepError(
            t("%s still holds %s: remove them, then run again.")
            % (ctx.common_conf, ", ".join(sorted(left))),
            resumable=False,
        )
    if ctx.prod and not page_answers(ctx):
        raise StepError(
            t("The services run, but %s does not answer.") % ctx.url,
            t("See: %s") % f"sudo journalctl -u {ctx.unit} -n 40",
        )
    return "frappe %s, erpnext %s" % (
        ctx.pin["frappe"]["tag"],
        ctx.pin["erpnext"]["tag"],
    )


def step_record(ctx, runner):
    entry = record_fields(ctx)

    def known():
        try:
            return lib_erpnext.load_registry(ROOT)
        except lib_erpnext.RegistryError as e:
            raise StepError(t("ERPNext registry unreadable: %s") % e) from e

    registry = os.path.join(ROOT, lib_erpnext.REGISTRY)
    return common_steps.record_entry(
        runner, registry, known, ctx.instance, entry
    )


def record_fields(ctx):
    """La fiche du registre de l'instance. En production, « units » nomme
    les sept unités du système, le serveur web d'abord, et la sortie va au
    journal : la fiche n'a pas de « log »."""
    if ctx.prod:
        return {
            "mode": "prod",
            "runtime": "native",
            "db": "mariadb",
            "db_name": ctx.db_name,
            "host": "local",
            "url": ctx.url,
            "port": ctx.port,
            "ports": dict(ctx.ports),
            "web": ctx.args.web,
            "bind": ctx.host,
            "series": ctx.pin["series"],
            "version": ctx.pin["erpnext"]["tag"],
            "frappe_version": ctx.pin["frappe"]["tag"],
            "apps": list(ctx.apps),
            "site": ctx.site,
            "bench": ctx.bench,
            "state_dir": ctx.state,
            "user": ctx.user,
            "unit": ctx.unit,
            "units": list(ctx.units),
            "admin_login": lib_erpnext.ADMIN_LOGIN,
            "secrets": f"file:{ctx.secrets_file}",
        }
    return {
        "mode": "dev",
        "runtime": "native",
        "db": "mariadb",
        "db_name": ctx.db_name,
        "host": "local",
        "url": ctx.url,
        "port": ctx.port,
        "ports": dict(ctx.ports),
        "series": ctx.pin["series"],
        "version": ctx.pin["erpnext"]["tag"],
        "frappe_version": ctx.pin["frappe"]["tag"],
        "apps": list(ctx.apps),
        "site": ctx.site,
        "bench": ctx.bench,
        "state_dir": ctx.state,
        "log": ctx.log,
        "unit": ctx.unit,
        "admin_login": lib_erpnext.ADMIN_LOGIN,
        "secrets": f"file:{ctx.secrets_file}",
    }


STEPS = (
    ("Checks", step_preflight),
    ("System packages", step_packages),
    ("Database server", step_db_service),
    ("MariaDB for Frappe", step_mariadb),
    ("uv", step_uv),
    ("Python", step_python),
    ("Node through nvm", step_node),
    ("yarn", step_yarn),
    ("frappe-bench", step_bench_cli),
    ("Bench and frappe", step_bench),
    ("ERPNext and apps", step_get_apps),
    ("Bench ports", step_ports),
    ("Chromium for PDF", step_chromium),
    ("systemd user unit", step_unit),
    ("Site", step_site),
    ("Apps on the site", step_site_apps),
    ("Default site", step_default_site),
    ("Admin password", step_admin_password),
    ("Demo data", step_demo),
    ("Development server", step_serve),
    ("Check", step_check),
    ("Instance record", step_record),
)


def mem_total_mb(path="/proc/meminfo"):
    """MemTotal de `path` en Mo, None s'il ne se lit pas."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def host_facts():
    os_id, version_id = lib_erpnext.read_os_release()
    registry = os.path.join(ROOT, lib_erpnext.REGISTRY)
    return {
        "os_id": os_id,
        "version_id": version_id,
        "machine": platform.machine(),
        "has_systemd": os.path.isdir("/run/systemd/system"),
        "user": getpass.getuser(),
        "uid": os.getuid(),
        "mem_mb": mem_total_mb(),
        "registry_committable": common_archive.committable(registry),
        # port -> vrai si un serveur peut y écouter sur 127.0.0.1.
        "port_free": common_process.port_is_free,
        # url -> corps de la page, "" si elle ne répond pas.
        "http_get": common_process.System().http_get,
    }


def run_steps(ctx, runner, steps=None):
    """Joue les étapes, celles de native_prod.STEPS en production ; rend 0,
    ou 1 à la première qui échoue."""
    if steps is None:
        if ctx.prod:
            from script.erpnext import native_prod

            steps = native_prod.STEPS
        else:
            steps = STEPS
    return common_steps.run_steps(ctx, runner, steps)


def build_parser():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
    )
    parser.add_argument("--instance", required=True)
    parser.add_argument("--port", type=int, default=lib_erpnext.DEFAULT_PORT)
    parser.add_argument("--series", default=None)
    parser.add_argument("--apps", default="")
    parser.add_argument("--lang", choices=("fr", "en"), default=None)
    parser.add_argument("--mode", choices=("dev", "prod"), default="dev")
    parser.add_argument(
        "--web", choices=lib_erpnext.WEB_MODES, default=lib_erpnext.WEB_PROXY
    )
    parser.add_argument("--no-demo", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv=None, facts=None, runner=None):
    args = build_parser().parse_args(argv)
    if not lib_erpnext.valid_instance_name(args.instance):
        print(
            t(
                "Invalid name: lowercase letters, digits and _,"
                " starting with a letter."
            )
        )
        return 2
    if (
        lib_erpnext.parse_port(str(args.port), None) is None
        or lib_erpnext.bench_ports(args.port) is None
    ):
        print(t("Invalid port: a number from 1024 to 65535."))
        return 2
    args.lang = args.lang or default_lang()
    try:
        pin = lib_erpnext.read_pin(ROOT, args.series)
    except lib_erpnext.PinError as e:
        print(t("ERPNext pin unreadable: %s") % e)
        return 2
    try:
        args.apps = lib_erpnext.parse_apps(args.apps, pin)
    except ValueError as e:
        print(
            t("Unknown app: %s (choose among %s).")
            % (e, ", ".join(sorted(pin["apps"])))
        )
        return 2
    runner = runner or Runner(dry_run=args.dry_run)
    ctx = Context(args, facts or host_facts(), pin)
    ctx.secrets = read_secrets(ctx.secrets_file)
    typed = os.environ.get(lib_erpnext.ENV_ADMIN_PASSWORD)
    if typed:
        if typed.splitlines() != [typed]:
            print(t("The admin password must be a single non-empty line."))
            return 2
        ctx.secrets["ADMIN_PASSWORD"] = typed
    status = run_steps(ctx, runner)
    if status == 0 and not args.dry_run:
        print()
        print(t("ERPNext %s installed: %s") % (pin["erpnext"]["tag"], ctx.url))
        print(
            t("Login: %s — password in %s")
            % (lib_erpnext.ADMIN_LOGIN, ctx.secrets_file)
        )
        if ctx.prod:
            print(t("Services: %s") % ", ".join(ctx.units))
        else:
            print(
                t("Start it: %s")
                % f"python3 script/erpnext/run.py start --instance {ctx.instance}"
            )
    return status


if __name__ == "__main__":
    sys.exit(main())
