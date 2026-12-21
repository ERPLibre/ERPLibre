#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Installer Tryton en natif : trytond, sao et PostgreSQL, sans Odoo.

    python3 script/tryton/install_native.py --instance tryton \\
        [--port 8000] [--series 8.0] [--lang fr] \\
        [--mode dev|prod] [--web proxy|direct] \\
        [--admin-email ADRESSE] [--no-demo] [--yes] [--dry-run]

Amorce légère : ce script ne demande que le python3 du système (Debian 13,
Ubuntu 24.04 et suivantes, amd64), aucune dépendance hors de la
bibliothèque standard. Il pose lui-même le reste, à des versions épinglées
par conf/supported_version_tryton.json :

- PostgreSQL et quelques paquets apt ;
- uv, qui installe le Python de la série et crée le venv de l'instance ;
- trytond, proteus et les modules de la série, par uv pip, roues seules ;
- nvm, qui installe Node pour le client web sao ;
- sao, archive vérifiée par sha256, puis « npm install --production
  --legacy-peer-deps » pour ses node_modules ;
- la base, initialisée par trytond-admin, puis les données de
  démonstration de demo_data.py (société en CAD, plan comptable universel
  en français, exercice courant, taxes TPS et TVQ) ;
- une unité systemd --user, et linger pour qu'elle démarre avec la
  machine.

--mode prod installe la même instance en production (native_prod.py) :
un compte système à son nom, le code sous /opt/erplibre-tryton, les
données sous /var/lib/erplibre-tryton, trytond.conf sous
/etc/erplibre-tryton, et trois services du système — gunicorn, qui sert
l'application WSGI de trytond et sao, trytond-cron et trytond-worker.
--web proxy (défaut) lie gunicorn à 127.0.0.1 derrière un nginx qui
transmet les X-Forwarded-* ; --web direct le lie à toutes les interfaces,
sans mandataire.

Chaque téléchargement passe par curl, uv, nvm ou npm en HTTPS vers son
adresse publique : le cache de téléchargement d'ERPLibre le sert, en
ligne comme hors ligne, et les outils approuvent l'autorité du cache par
le magasin de certificats du système. Les archives d'uv, de nvm.sh et de
sao se vérifient par leur somme, trytond et les modules par leur version ;
les autres dépendances Python, les paquets npm de sao et le correctif de
Node se résolvent par les index que le cache garde et rejoue.

Le mot de passe de l'administrateur vient de EL_TRYTON_ADMIN_PASSWORD ;
absent, il est généré. Saisi à la relance d'une installation finie, il
est posé dans la base par trytond-admin -p. Les secrets passent par des
fichiers 0600, jamais par argv : /proc/<pid>/cmdline est lisible par
tout compte.

Les étapes sont numérotées et chacune constate avant d'agir : relancer
reprend là où une installation s'est arrêtée, et relancer une installation
finie ne refait rien. La première qui échoue arrête tout et dit pourquoi ;
rien n'est défait.
"""

import argparse
import getpass
import hashlib
import json
import os
import platform
import shlex
import shutil
import sys
import tarfile
import time

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.erp_common import archive as common_archive  # noqa: E402
from script.erp_common import db as common_db  # noqa: E402
from script.erp_common import process as common_process  # noqa: E402
from script.erp_common import steps as common_steps  # noqa: E402
from script.erp_common.db import postgresql_role_sql  # noqa: E402
from script.erp_common.db import psql as _psql  # noqa: E402
from script.erp_common.steps import (  # noqa: E402
    Runner,
    StepError,
    generate_secret,
    read_secrets,
    t,
    tail,
)
from script.tryton import lib_tryton, units  # noqa: E402

ROOT = new_path

# Paquets du système. Aucun en-tête de compilation : uv pip n'installe que
# des roues (--only-binary), et psycopg en pur Python n'a besoin que de
# libpq. xz-utils ouvre l'archive de Node que nvm télécharge ; libatomic1
# est une dépendance dynamique du binaire de Node 26, absente de l'image
# cloud minimale d'Ubuntu (node s'arrête alors au chargement de
# libatomic.so.1).
APT_PACKAGES = (
    "postgresql",
    "libpq5",
    "curl",
    "ca-certificates",
    "xz-utils",
    "libatomic1",
)

# Faisceau de certificats du système Debian et Ubuntu, où le déploiement
# QEMU dépose l'autorité du cache de téléchargement.
SYSTEM_CA_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"

# Courriel de l'administrateur que pose trytond-admin. Il en faut un : sans
# --email, une base neuve fait poser la question par input().
DEFAULT_ADMIN_EMAIL = "admin@example.com"

# Longueur de chaque secret d'une instance.
SECRET_LENGTHS = {"DB_PASSWORD": 32, "ADMIN_PASSWORD": 20}

# Secondes d'attente du gestionnaire systemd du compte, que logind démarre
# de façon asynchrone après enable-linger.
USER_MANAGER_WAIT = 10

# Ce que la page d'accueil de sao porte, et que la sonde de la production
# attend sur le port de gunicorn ; tentatives d'une seconde.
SAO_SIGNATURE = "tryton-sao"
PAGE_TRIES = 60

# Le script des données de démonstration, à côté de celui-ci.
DEMO_SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "demo_data.py"
)

# Ligne témoin que demo_data.py écrit en dernier.
DEMO_MARKER = "ERPLIBRE_DEMO "

# Fichier que sao doit porter après npm install : index.html le charge en
# premier, son absence dit des node_modules incomplets.
SAO_MARKER = os.path.join("node_modules", "jquery", "dist", "jquery.js")

# bash -c qui charge nvm sans activer de version (--no-use) : sur une
# machine sans Node, l'activation automatique échoue et ferait échouer la
# ligne. Le premier argument est la version majeure de Node.
NVM_INSTALL = '. "$NVM_DIR/nvm.sh" --no-use; nvm install "$1"'
NVM_WHICH = '. "$NVM_DIR/nvm.sh" --no-use; nvm which "$1"'
NPM_INSTALL = (
    '. "$NVM_DIR/nvm.sh" --no-use; nvm use --silent "$1"'
    " && npm install --production --legacy-peer-deps"
)

# Versions installées dans le venv, rendues en JSON par l'interpréteur du
# venv : {nom de distribution: version}, les absentes omises.
PROBE_VERSIONS = (
    "import importlib.metadata as m, json, sys\n"
    "out = {}\n"
    "for name in sys.argv[1:]:\n"
    "    try:\n"
    "        out[name] = m.version(name)\n"
    "    except m.PackageNotFoundError:\n"
    "        pass\n"
    "print(json.dumps(out))\n"
)


def state_dir(instance):
    """~/.local/share/ERPLibre/tryton/<instance>, XDG_DATA_HOME respecté."""
    return common_steps.state_dir(lib_tryton.ERP, instance)


def tools_dir():
    """Outils partagés par les instances : uv, nvm, archives téléchargées.

    Un dossier « .tools » à côté des instances : un nom d'instance commence
    par une lettre, il ne peut pas le prendre.
    """
    return os.path.join(os.path.dirname(state_dir("x")), ".tools")


def user_unit_dir():
    """~/.config/systemd/user, XDG_CONFIG_HOME respecté."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config"
    )
    return os.path.join(base, "systemd", "user")


def default_lang():
    try:
        from script.todo.todo_i18n import get_lang

        return "en" if get_lang() == "en" else "fr"
    except Exception:
        return "fr"


# ---------------------------------------------------------------------------
# Contexte
# ---------------------------------------------------------------------------


class Context:
    """Ce que les étapes partagent. Rien ici n'est affiché tel quel."""

    def __init__(self, args, facts, pin):
        self.args = args
        self.facts = facts
        self.pin = pin
        self.instance = args.instance
        self.port = args.port
        self.prod = args.mode == "prod"
        self.state = state_dir(args.instance)
        self.tools = tools_dir()
        self.downloads = os.path.join(self.tools, "downloads")
        self.uv = os.path.join(self.tools, f"uv-{pin['uv_version']}", "uv")
        self.nvm_dir = os.path.join(self.tools, f"nvm-{pin['nvm_version']}")
        self.venv = os.path.join(self.state, "venv")
        self.python = os.path.join(self.venv, "bin", "python")
        self.sao = os.path.join(self.state, "sao")
        self.data = os.path.join(self.state, "data")
        self.config = os.path.join(self.state, "trytond.conf")
        self.secrets_file = os.path.join(self.state, "secrets.env")
        self.passfile = os.path.join(self.state, "admin.pass")
        self.db_stamp = os.path.join(self.state, "database.json")
        self.log = os.path.join(self.state, "trytond.log")
        self.unit = units.unit_name(args.instance)
        self.unit_path = os.path.join(user_unit_dir(), self.unit)
        self.units = (self.unit,)
        self.db_name = common_db.db_name(lib_tryton.ERP, args.instance)
        self.db_user = self.db_name
        self.url = f"http://127.0.0.1:{args.port}"
        # Production : le compte système, le Python d'uv partagé, les
        # chemins de prod_layout, les unités du système, et l'adresse où
        # gunicorn écoute avec le nombre de mandataires que trytond croit.
        self.user = None
        self.python_dir = None
        self.host = "127.0.0.1"
        self.num_proxies = 0
        if self.prod:
            layout = lib_tryton.prod_layout(args.instance)
            self.user = layout["user"]
            self.code = layout["code"]
            self.python_dir = layout["python"]
            self.venv = layout["venv"]
            self.python = os.path.join(self.venv, "bin", "python")
            self.sao = layout["sao"]
            self.data = layout["data"]
            self.etc = layout["etc"]
            self.config = layout["config"]
            self.passfile = layout["passfile"]
            self.log = None
            self.units = units.prod_unit_names(args.instance)
            self.unit = self.units[0]
            self.unit_path = None
            if args.web == lib_tryton.WEB_DIRECT:
                self.host = "0.0.0.0"
            else:
                self.num_proxies = 1
        self.secrets = {}
        # Vrai dès qu'une étape change ce que le serveur a chargé (venv,
        # sao, trytond.conf, schéma de la base, unité) : step_unit le
        # relance alors s'il tourne.
        self.restart = False

    def env(self):
        """Environnement des commandes uv, nvm et npm.

        uv et Node embarquent leurs propres autorités et ignorent le
        magasin du système : UV_SYSTEM_CERTS et NODE_EXTRA_CA_CERTS les y
        renvoient, pour que l'autorité du cache de téléchargement soit
        approuvée comme par curl. L'audit de npm interroge un service
        qu'aucun cache ne rejoue : il est coupé. En production, uv pose son
        Python sous python_dir, que le compte de l'instance traverse, et
        copie les fichiers dans le venv au lieu de les lier à son cache,
        sous le dossier personnel du compte qui installe.
        """
        env = {
            "UV_SYSTEM_CERTS": "1",
            "UV_NO_PROGRESS": "1",
            "NVM_DIR": self.nvm_dir,
            "NPM_CONFIG_AUDIT": "false",
            "NPM_CONFIG_FUND": "false",
            "NPM_CONFIG_UPDATE_NOTIFIER": "false",
        }
        if not os.environ.get("NODE_EXTRA_CA_CERTS") and os.path.exists(
            SYSTEM_CA_BUNDLE
        ):
            env["NODE_EXTRA_CA_CERTS"] = SYSTEM_CA_BUNDLE
        if self.prod:
            env["UV_PYTHON_INSTALL_DIR"] = self.python_dir
            env["UV_LINK_MODE"] = "copy"
        return env

    def uv_probe(self, *args):
        """argv d'une sonde uv : une sonde ne reçoit pas d'environnement,
        UV_PYTHON_INSTALL_DIR passe alors par env en production."""
        prefix = []
        if self.prod:
            prefix = ["env", f"UV_PYTHON_INSTALL_DIR={self.python_dir}"]
        return [*prefix, self.uv, *args]

    def as_instance(self, argv, **env):
        """`argv` lancé sous le compte de l'instance de production, `env`
        posé par env : sudo ne transmet pas l'environnement."""
        pairs = [f"{k}={v}" for k, v in sorted(env.items())]
        return ["sudo", "-u", self.user, "env", *pairs, *argv]


# ---------------------------------------------------------------------------
# Aides
# ---------------------------------------------------------------------------


def mkdirs(runner, *paths, mode=0o700):
    """Crée chaque dossier absent de `paths` au mode `mode` ; à blanc,
    l'annonce. Un dossier qui existe garde ses droits : ~/.config/systemd/user
    appartient au compte, pas à l'instance."""
    for path in paths:
        if os.path.isdir(path):
            continue
        if runner.dry_run:
            runner.out(f"      [dry-run] mkdir {path} ({oct(mode)})")
            continue
        os.makedirs(path, mode=mode, exist_ok=True)
        os.chmod(path, mode)


def sha256_of(path):
    """Empreinte sha256 hexadécimale du fichier `path`, None s'il manque."""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
    except OSError:
        return None
    return h.hexdigest()


def download(runner, url, dest, sha256):
    """Pose `url` en `dest`, vérifié par `sha256` ; vrai s'il a fallu tirer.

    Un fichier déjà là et conforme n'est pas retéléchargé. Le
    téléchargement va dans « <dest>.part » et ne prend son nom qu'une fois
    la somme vérifiée : un fichier à son nom est toujours le bon. Une somme
    fausse lève StepError et efface la copie.
    """
    if sha256_of(dest) == sha256:
        return False
    part = dest + ".part"
    code, out = runner.run(["curl", "-fsSL", "--retry", "3", "-o", part, url])
    if code:
        raise StepError(t("Cannot download %s.") % url, tail(out))
    if runner.dry_run:
        return True
    got = sha256_of(part)
    if got != sha256:
        try:
            os.remove(part)
        except OSError:
            pass
        raise StepError(
            t("Checksum mismatch for %s: expected %s, got %s.")
            % (url, sha256, got),
            resumable=False,
        )
    os.replace(part, dest)
    return True


def _typed_yes(answer):
    """Un oui tapé, rien d'autre : une réponse vide vaut non."""
    return (answer or "").strip().lower() in ("y", "yes", "o", "oui")


def probe_versions(ctx, runner, names):
    """{distribution: version} installées dans le venv, {} sans venv."""
    if not os.path.exists(ctx.python):
        return {}
    res = runner.probe([ctx.python, "-c", PROBE_VERSIONS, *names])
    if not res or res[0]:
        return {}
    try:
        return json.loads(res[1].strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {}


def distributions(pin):
    """Noms de distribution du venv : trytond, proteus, chaque module."""
    return ["trytond", "proteus"] + [f"trytond_{m}" for m in pin["modules"]]


def _normalize(name):
    return name.replace("_", "-").lower()


# ---------------------------------------------------------------------------
# Étapes
# ---------------------------------------------------------------------------


def step_preflight(ctx, runner):
    ok, reason = lib_tryton.system_support(
        ctx.facts["os_id"], ctx.facts["version_id"], ctx.facts["machine"]
    )
    if not ok:
        raise StepError(lib_tryton.refusal_text(reason, t), resumable=False)
    if not ctx.facts["has_systemd"]:
        raise StepError(
            t("Tryton needs systemd: its server runs as a user unit."),
            resumable=False,
        )
    try:
        known = lib_tryton.load_registry(ROOT)
    except lib_tryton.RegistryError as e:
        raise StepError(
            t("Tryton registry unreadable: %s") % e, resumable=False
        )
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
    for name, other in sorted(known.items()):
        if name != ctx.instance and int(other.get("port") or 0) == ctx.port:
            raise StepError(
                t("Port %s is already used by instance %s.")
                % (ctx.port, name),
                resumable=False,
            )
    if not ctx.facts["port_free"](ctx.port) and not unit_active(ctx, runner):
        raise StepError(
            t("Port %s is already taken on 127.0.0.1: choose another --port.")
            % ctx.port,
            resumable=False,
        )
    if ctx.facts["registry_committable"]:
        raise StepError(
            t(
                "%s is not ignored by git: add /%s/ to the .gitignore at the"
                " root of the repository before installing."
            )
            % (lib_tryton.REGISTRY, os.path.dirname(lib_tryton.REGISTRY)),
            resumable=False,
        )
    return t("ok")


def unit_active(ctx, runner):
    """Vrai si l'unité du serveur de l'instance tourne : le port qu'elle
    tient est alors celui de son propre serveur, et relancer l'installation
    le garde. En développement, l'unité systemd --user, XDG_RUNTIME_DIR
    passé par env quand la session n'en a pas ; en production, l'unité du
    système."""
    if ctx.prod:
        res = runner.probe(["systemctl", "is-active", "--quiet", ctx.unit])
        return bool(res) and res[0] == 0
    env = user_bus_env(ctx.facts["uid"]) or {}
    prefix = ["env", *(f"{k}={v}" for k, v in env.items())] if env else []
    res = runner.probe(
        [*prefix, "systemctl", "--user", "is-active", "--quiet", ctx.unit]
    )
    return bool(res) and res[0] == 0


def installed_packages(runner, names):
    """Les paquets apt de `names` déjà installés (sondes sans sudo)."""
    found = []
    for name in names:
        res = runner.probe(["dpkg-query", "-W", "-f=${Status}", name])
        if res and res[0] == 0 and "install ok installed" in res[1]:
            found.append(name)
    return found


def step_packages(ctx, runner):
    from script.todo import todo_install

    present = installed_packages(runner, APT_PACKAGES)
    missing = [p for p in APT_PACKAGES if p not in present]
    if not missing:
        return t("already done")
    commands = [
        todo_install.refresh_command("apt-get"),
        todo_install.install_command(missing, "apt-get"),
    ]
    for cmd in commands:
        runner.out(f"      {t('Will execute:')} {shlex.join(cmd)}")
    if not ctx.args.yes and not runner.dry_run:
        if not _typed_yes(
            input(f"      {t('Install these packages? (y/N): ')}")
        ):
            raise StepError(t("Packages refused, nothing installed."))
    for cmd in commands:
        code, out = runner.run(cmd)
        if code:
            raise StepError(t("Package installation failed."), tail(out))
    return t("ok")


def step_db_service(ctx, runner):
    res = runner.probe(["systemctl", "is-active", "--quiet", "postgresql"])
    if res and res[0] == 0:
        return t("already done")
    code, out = runner.run(
        ["sudo", "systemctl", "enable", "--now", "postgresql"]
    )
    if code:
        raise StepError(t("Database server does not start."), tail(out))
    return t("ok")


def ensure_secrets(ctx, runner):
    """Complète ctx.secrets et les écrit dans secrets.env (0600).

    Relancée après un échec, l'installation reprend les MÊMES valeurs : le
    rôle de la base est réaligné sur le mot de passe du fichier, et
    trytond-admin reçoit le même mot de passe d'administrateur.
    """
    for name, length in SECRET_LENGTHS.items():
        if not ctx.secrets.get(name):
            ctx.secrets[name] = generate_secret(length)
    mkdirs(runner, ctx.state)
    lines = "".join(f"{k}={v}\n" for k, v in sorted(ctx.secrets.items()))
    runner.write(ctx.secrets_file, lines, mode=0o600)


def step_database(ctx, runner):
    ensure_secrets(ctx, runner)
    code, out = runner.run(
        _psql(["-q"]),
        input=postgresql_role_sql(ctx.db_user, ctx.secrets["DB_PASSWORD"]),
    )
    if code:
        raise StepError(t("Cannot create the database."), tail(out))
    res = runner.probe(
        _psql(
            [
                "-Atc",
                f"SELECT 1 FROM pg_database WHERE datname = '{ctx.db_name}'",
            ]
        )
    )
    if res and res[0] == 0 and res[1].strip() == "1":
        return t("ok")
    code, out = runner.run(
        _psql(["-q"]),
        input=(
            f"CREATE DATABASE {ctx.db_name} OWNER {ctx.db_user}"
            " ENCODING 'UTF8' TEMPLATE template0;\n"
        ),
    )
    if code:
        raise StepError(t("Cannot create the database."), tail(out))
    return t("ok")


def step_uv(ctx, runner):
    version = ctx.pin["uv_version"]
    if os.path.exists(ctx.uv):
        res = runner.probe([ctx.uv, "--version"])
        if res and res[0] == 0 and version in res[1].split():
            return t("already done")
    mkdirs(runner, ctx.tools, ctx.downloads, os.path.dirname(ctx.uv))
    archive = os.path.join(ctx.downloads, f"uv-{version}.tar.gz")
    download(runner, ctx.pin["uv_url"], archive, ctx.pin["uv_sha256"])
    if runner.dry_run:
        runner.out(f"      [dry-run] extract uv from {archive}")
        return t("ok")
    with tarfile.open(archive) as tar:
        member = next(
            (m for m in tar.getmembers() if m.name.endswith("/uv")), None
        )
        if member is None or not member.isfile():
            raise StepError(t("No uv binary in %s.") % archive)
        src = tar.extractfile(member)
        part = ctx.uv + ".part"
        with open(part, "wb") as f:
            shutil.copyfileobj(src, f)
    os.chmod(part, 0o755)
    os.replace(part, ctx.uv)
    return f"uv {version}"


def step_python(ctx, runner):
    python = ctx.pin["python"]
    res = runner.probe(
        ctx.uv_probe("python", "find", "--managed-python", python)
    )
    if res and res[0] == 0:
        return t("already done")
    code, out = runner.run(
        [ctx.uv, "python", "install", "--no-bin", python], env=ctx.env()
    )
    if code:
        raise StepError(t("uv cannot install Python %s.") % python, tail(out))
    return f"Python {python}"


def step_venv(ctx, runner):
    python = ctx.pin["python"]
    if os.path.exists(ctx.python):
        res = runner.probe(
            [
                ctx.python,
                "-c",
                "import sys; print('%d.%d' % sys.version_info[:2])",
            ]
        )
        if res and res[0] == 0 and res[1].strip() == python:
            return t("already done")
    code, out = runner.run(
        [
            ctx.uv,
            "venv",
            "--managed-python",
            "--python",
            python,
            "--clear",
            ctx.venv,
        ],
        env=ctx.env(),
    )
    if code:
        raise StepError(t("Cannot create the virtualenv."), tail(out))
    return t("ok")


def step_python_packages(ctx, runner):
    names = distributions(ctx.pin)
    probed = names + (["gunicorn"] if ctx.prod else [])
    found = {
        _normalize(k): v
        for k, v in probe_versions(ctx, runner, probed).items()
    }
    series = ctx.pin["series"] + "."
    complete = found.get("trytond") == ctx.pin["trytond"] and all(
        (found.get(_normalize(n)) or "").startswith(series) for n in names
    )
    if ctx.prod and found.get("gunicorn") != ctx.pin["gunicorn"]:
        complete = False
    if complete:
        return t("already done")
    code, out = runner.run(packages_argv(ctx), env=ctx.env())
    if code:
        raise StepError(t("Cannot install the Tryton packages."), tail(out))
    ctx.restart = True
    return f"trytond {ctx.pin['trytond']}"


def packages_argv(ctx):
    """argv de uv pip install pour le venv de l'instance.

    Les modules et proteus ne sont épinglés qu'à la série (==8.0.*), que
    toute version déjà installée satisfait : sans --upgrade-package, uv
    les garderait au correctif de la première installation pendant que
    trytond suit l'épinglage exact. Chaque distribution de la série est
    donc remontée à son dernier correctif à chaque passage. En
    production, gunicorn s'y ajoute à sa version exacte.
    """
    upgrade = []
    for name in distributions(ctx.pin):
        upgrade += ["--upgrade-package", name]
    return [
        ctx.uv,
        "pip",
        "install",
        "--python",
        ctx.python,
        "--only-binary",
        ":all:",
        *upgrade,
        *lib_tryton.requirements(ctx.pin, prod=ctx.prod),
    ]


def step_node(ctx, runner):
    node = ctx.pin["node"]
    mkdirs(runner, ctx.tools, ctx.nvm_dir)
    download(
        runner,
        ctx.pin["nvm_url"],
        os.path.join(ctx.nvm_dir, "nvm.sh"),
        ctx.pin["nvm_sha256"],
    )
    # Une sonde ne reçoit pas d'environnement : NVM_DIR passe par env.
    res = runner.probe(
        [
            "env",
            f"NVM_DIR={ctx.nvm_dir}",
            "bash",
            "-c",
            NVM_WHICH,
            "bash",
            node,
        ]
    )
    if res and res[0] == 0:
        return t("already done")
    code, out = runner.run(
        ["bash", "-c", NVM_INSTALL, "bash", node], env=ctx.env()
    )
    if code:
        raise StepError(t("nvm cannot install Node %s.") % node, tail(out))
    return f"Node {node}"


def sao_version(path):
    """La version que déclare package.json de sao, None sans fichier."""
    try:
        with open(os.path.join(path, "package.json"), encoding="utf-8") as f:
            return json.load(f).get("version")
    except (OSError, ValueError, AttributeError):
        return None


def step_sao(ctx, runner):
    version = ctx.pin["sao_version"]
    same = sao_version(ctx.sao) == version
    if same and os.path.exists(os.path.join(ctx.sao, SAO_MARKER)):
        return t("already done")
    if not same:
        mkdirs(runner, ctx.tools, ctx.downloads)
        archive = os.path.join(ctx.downloads, f"tryton-sao-{version}.tgz")
        download(runner, ctx.pin["sao_url"], archive, ctx.pin["sao_sha256"])
        _unpack_sao(ctx, runner, archive)
    code, out = runner.run(
        ["bash", "-c", NPM_INSTALL, "bash", ctx.pin["node"]],
        cwd=ctx.sao,
        env=ctx.env(),
    )
    if code:
        raise StepError(
            t("npm cannot install the sao dependencies."), tail(out)
        )
    if not runner.dry_run and not os.path.exists(
        os.path.join(ctx.sao, SAO_MARKER)
    ):
        raise StepError(
            t("npm finished, but sao has no %s.") % SAO_MARKER, tail(out)
        )
    ctx.restart = True
    return f"sao {version}"


def _unpack_sao(ctx, runner, archive):
    """Remplace ctx.sao par le dossier « package/ » de `archive`.

    L'extraction se fait à côté, sous un nom temporaire, et ne prend la
    place de l'ancien sao qu'une fois complète. Un membre qui sortirait du
    dossier lève avant toute écriture.
    """
    if runner.dry_run:
        runner.out(f"      [dry-run] extract {archive} -> {ctx.sao}")
        return
    work = ctx.sao + ".new"
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, mode=0o700)
    try:
        with tarfile.open(archive) as tar:
            common_archive.extract(tar, work)
    except (tarfile.TarError, OSError) as e:
        raise StepError(t("Cannot unpack %s.") % archive, str(e))
    package = os.path.join(work, "package")
    if not os.path.isfile(os.path.join(package, "index.html")):
        raise StepError(t("No sao in %s.") % archive)
    shutil.rmtree(ctx.sao, ignore_errors=True)
    os.replace(package, ctx.sao)
    shutil.rmtree(work, ignore_errors=True)


def step_config(ctx, runner):
    """trytond.conf de l'instance.

    En production, [queue] worker = True confie la file à trytond-worker,
    num_proxies suit le mode web ; le fichier, qui porte le mot de passe de
    la base, est root:<compte de l'instance> en 0640, lu et écrit sous
    sudo."""
    if not ctx.prod:
        mkdirs(runner, ctx.data)
    text = lib_tryton.render_trytond_conf(
        ctx.db_user,
        ctx.secrets["DB_PASSWORD"],
        ctx.port,
        ctx.sao,
        ctx.data,
        ctx.args.lang,
        host=ctx.host,
        num_proxies=ctx.num_proxies,
        queue_worker=ctx.prod,
    )
    if ctx.prod:
        if common_steps.sudo_read(runner, ctx.config) == text:
            return t("already done")
        runner.write(
            ctx.config,
            text,
            mode=0o640,
            sudo=True,
            owner="root",
            group=ctx.user,
        )
        ctx.restart = True
        return t("ok")
    try:
        with open(ctx.config, encoding="utf-8") as f:
            if f.read() == text:
                return t("already done")
    except OSError:
        pass
    runner.write(ctx.config, text, mode=0o600)
    ctx.restart = True
    return t("ok")


def activated_modules(ctx, runner):
    """Modules activés dans la base, ou None si la base ne répond pas."""
    res = runner.probe(
        _psql(
            [
                "-d",
                ctx.db_name,
                "-Atc",
                "SELECT name FROM ir_module WHERE state = 'activated'",
            ]
        )
    )
    if not res or res[0]:
        return None
    return {line.strip() for line in res[1].splitlines() if line.strip()}


def admin_argv(ctx, update=True, new_db=True):
    """argv de trytond-admin sur la base de l'instance.

    `update` active les modules de la série et leurs dépendances, et met à
    jour tous les modules activés : « --all » suit la liste de -u, dont
    l'action remplacerait sinon les modules ir et res qu'il ajoute. Sans
    `update`, seul -p joue : il pose le mot de passe de l'administrateur
    sur une base initialisée. `new_db` ajoute --email, qu'une base neuve
    demanderait sinon par input() ; ailleurs il réécrirait le courriel de
    l'administrateur à chaque mise à jour.

    -p est toujours là : une initialisation interrompue avant la pose du
    mot de passe le laisserait sans, et une base déjà créée ne le reçoit
    plus sans -p.
    """
    argv = [
        os.path.join(ctx.venv, "bin", "trytond-admin"),
        "-c",
        ctx.config,
        "-d",
        ctx.db_name,
    ]
    if update:
        argv += [
            "-u",
            *ctx.pin["modules"],
            "--all",
            "--activate-dependencies",
            "-l",
            ctx.args.lang,
        ]
    if new_db:
        argv += ["--email", ctx.args.admin_email]
    argv.append("-p")
    return argv


def read_db_stamp(path):
    """Ce que la base a reçu au dernier trytond-admin réussi : {"versions":
    {distribution: version}, "admin_password_sha256": empreinte}, {} sans
    fichier lisible."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def step_init(ctx, runner):
    """Initialise la base, la met à jour, ou réaligne le mot de passe.

    Le témoin database.json garde les versions du venv et l'empreinte du
    mot de passe de l'administrateur du dernier passage réussi. Des
    versions qui ont changé (pin.py update, puis relance) demandent la
    mise à jour de la base, que Tryton exige à chaque version, correctifs
    compris. secrets.env reçoit le mot de passe avant cette étape
    (ensure_secrets) ; un mot de passe dont l'empreinte diffère du témoin
    (EL_TRYTON_ADMIN_PASSWORD à la relance, ou un passage précédent qui a
    échoué ici) passe seul par -p. Le témoin ne s'écrit qu'après succès :
    tant que la base n'a pas reçu le mot de passe de secrets.env, chaque
    relance le lui pose.
    """
    active = activated_modules(ctx, runner)
    versions = probe_versions(ctx, runner, distributions(ctx.pin))
    stamp = read_db_stamp(ctx.db_stamp)
    password_sum = hashlib.sha256(
        ctx.secrets["ADMIN_PASSWORD"].encode("utf-8")
    ).hexdigest()
    initialized = active is not None and set(ctx.pin["modules"]) <= active
    update = not initialized or stamp.get("versions") != versions
    password = stamp.get("admin_password_sha256") != password_sum
    if not update and not password:
        return t("already done")
    text = lib_tryton.render_passfile(ctx.secrets["ADMIN_PASSWORD"])
    try:
        write_passfile(ctx, runner, text)
        argv = admin_argv(ctx, update=update, new_db=not active)
        if ctx.prod:
            argv = ctx.as_instance(argv, TRYTONPASSFILE=ctx.passfile)
            code, out = runner.run(argv, input="", cwd="/")
        else:
            env = dict(ctx.env(), TRYTONPASSFILE=ctx.passfile)
            code, out = runner.run(argv, input="", env=env)
        if code:
            raise StepError(t("trytond-admin failed."), tail(out))
    finally:
        remove_passfile(ctx, runner)
    stamp = {"versions": versions, "admin_password_sha256": password_sum}
    runner.write(
        ctx.db_stamp, json.dumps(stamp, indent=2, sort_keys=True) + "\n"
    )
    if not update:
        return t("admin password set")
    ctx.restart = True
    if initialized:
        return t("database updated")
    return t("ok")


def write_passfile(ctx, runner, text):
    """Pose le fichier de TRYTONPASSFILE, puis le relit.

    Sans fichier lisible d'une seule ligne, trytond-admin attendrait une
    saisie au clavier : mieux vaut échouer ici. En production, le fichier
    va au compte de l'instance, sous qui trytond-admin tourne, et se relit
    sous sudo."""
    if ctx.prod:
        runner.write(
            ctx.passfile,
            text,
            mode=0o600,
            sudo=True,
            owner=ctx.user,
            group=ctx.user,
        )
        if runner.dry_run:
            return
        if not lib_tryton.passfile_ok(
            common_steps.sudo_read(runner, ctx.passfile)
        ):
            raise StepError(t("%s is unreadable.") % ctx.passfile)
        return
    runner.write(ctx.passfile, text, mode=0o600)
    if not runner.dry_run:
        with open(ctx.passfile, encoding="utf-8") as f:
            if not lib_tryton.passfile_ok(f.read()):
                raise StepError(t("%s is unreadable.") % ctx.passfile)


def remove_passfile(ctx, runner):
    """Retire le fichier de TRYTONPASSFILE, même après un échec."""
    if runner.dry_run:
        return
    if ctx.prod:
        runner.run(["sudo", "rm", "-f", ctx.passfile])
        return
    try:
        os.remove(ctx.passfile)
    except OSError:
        pass


def demo_argv(ctx):
    return [
        ctx.python,
        os.path.join(ROOT, "script", "tryton", "demo_data.py"),
        "-c",
        ctx.config,
        "-d",
        ctx.db_name,
    ]


def step_demo(ctx, runner):
    """Les données de démonstration de demo_data.py.

    En production, le script tourne sous le compte de l'instance, qui lit
    trytond.conf et écrit dans les données ; il lui arrive par l'entrée
    standard, le clone ERPLibre pouvant vivre dans un dossier personnel
    que ce compte ne traverse pas."""
    if ctx.args.no_demo:
        return t("skipped")
    if ctx.prod:
        with open(DEMO_SCRIPT, encoding="utf-8") as f:
            script = f.read()
        argv = ctx.as_instance(
            [ctx.python, "-", "-c", ctx.config, "-d", ctx.db_name]
        )
        code, out = runner.run(argv, input=script, cwd="/")
    else:
        code, out = runner.run(demo_argv(ctx), env=ctx.env())
    if runner.dry_run:
        return t("ok")
    marker = [x for x in out.splitlines() if x.startswith(DEMO_MARKER)]
    if code or not marker:
        raise StepError(t("Demo data failed."), tail(out))
    done = marker[-1][len(DEMO_MARKER) :].strip()
    return t("already done") if done == "-" else done


def step_unit(ctx, runner):
    text = units.render_user_unit(ctx.instance, ctx.venv, ctx.config, ctx.log)
    current = None
    try:
        with open(ctx.unit_path, encoding="utf-8") as f:
            current = f.read()
    except OSError:
        pass
    if current != text:
        mkdirs(runner, os.path.dirname(ctx.unit_path), mode=0o755)
        runner.write(ctx.unit_path, text, mode=0o644)
        ctx.restart = True
    user = ctx.facts["user"]
    res = runner.probe(
        ["loginctl", "show-user", user, "--property=Linger", "--value"]
    )
    if not (res and res[0] == 0 and res[1].strip() == "yes"):
        code, out = runner.run(["sudo", "loginctl", "enable-linger", user])
        if code:
            raise StepError(
                t("Cannot enable linger for %s.") % user, tail(out)
            )
    if not runner.dry_run and not wait_user_manager(ctx.facts["uid"]):
        raise StepError(
            t("The systemd manager of %s does not start: no socket in %s.")
            % (user, user_runtime_dir(ctx.facts["uid"]))
        )
    env = user_bus_env(ctx.facts["uid"])
    commands = [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", ctx.unit],
    ]
    # Un serveur qui tourne garde en mémoire le code, sao et la
    # configuration qu'il a chargés : il repart sur ceux de ce passage.
    # try-restart ne démarre pas une unité arrêtée.
    if ctx.restart:
        commands.append(["systemctl", "--user", "try-restart", ctx.unit])
    for argv in commands:
        code, out = runner.run(argv, env=env)
        if code:
            raise StepError(
                t("systemctl --user does not answer: %s") % shlex.join(argv),
                tail(out),
            )
    return ctx.unit


def user_runtime_dir(uid):
    """Dossier d'exécution du compte : XDG_RUNTIME_DIR, /run/user/<uid>
    à défaut."""
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{uid}"


def wait_user_manager(
    uid, tries=USER_MANAGER_WAIT, exists=os.path.exists, sleep=time.sleep
):
    """Vrai dès que le gestionnaire systemd du compte écoute.

    logind ne fait que mettre en file le démarrage de user@<uid>.service :
    sans session de connexion (sudo -u, cron, cloud-init), enable-linger
    rend la main avant que le gestionnaire n'ouvre ses sockets, et
    systemctl --user échoue faute de bus. La sonde attend, une seconde à
    la fois et `tries` fois au plus, la socket privée de systemd ou le bus
    du compte.
    """
    runtime = user_runtime_dir(uid)
    sockets = (
        os.path.join(runtime, "systemd", "private"),
        os.path.join(runtime, "bus"),
    )
    for attempt in range(tries):
        if any(exists(path) for path in sockets):
            return True
        if attempt + 1 < tries:
            sleep(1)
    return False


def user_bus_env(uid):
    """XDG_RUNTIME_DIR que systemctl --user exige, quand il manque.

    Une session ouverte par sudo ou su n'en hérite pas, et systemctl
    --user ne trouve alors pas le gestionnaire du compte.
    """
    if os.environ.get("XDG_RUNTIME_DIR"):
        return None
    return {"XDG_RUNTIME_DIR": f"/run/user/{uid}"}


def step_check(ctx, runner):
    res = runner.probe(
        [ctx.python, "-c", "import trytond; print(trytond.__version__)"]
    )
    if runner.dry_run:
        return t("ok")
    version = res[1].strip() if res and res[0] == 0 else ""
    if version != ctx.pin["trytond"]:
        raise StepError(
            t("trytond answers %s, the pin is %s.")
            % (version or "?", ctx.pin["trytond"]),
            tail(res[1] if res else ""),
        )
    if not os.path.isfile(os.path.join(ctx.sao, "index.html")):
        raise StepError(t("sao is missing from %s.") % ctx.sao)
    if ctx.prod and not page_answers(ctx):
        raise StepError(
            t("gunicorn runs, but %s does not serve sao.") % ctx.url,
            t("See: %s") % f"sudo journalctl -u {ctx.unit} -n 40",
        )
    return f"Tryton {version}, sao {sao_version(ctx.sao)}"


def page_answers(ctx, tries=None):
    """Vrai dès que la page d'accueil de ctx.url porte la signature de sao,
    demandée une fois par seconde, `tries` (PAGE_TRIES) fois au plus :
    gunicorn charge les modules et la base avant de servir."""
    get = ctx.facts["http_get"]
    sleep = ctx.facts.get("sleep", time.sleep)
    for attempt in range(tries or PAGE_TRIES):
        if attempt:
            sleep(1)
        if SAO_SIGNATURE in (get(ctx.url + "/") or ""):
            return True
    return False


def step_record(ctx, runner):
    entry = record_fields(ctx)

    def known():
        try:
            return lib_tryton.load_registry(ROOT)
        except lib_tryton.RegistryError as e:
            raise StepError(t("Tryton registry unreadable: %s") % e)

    registry = os.path.join(ROOT, lib_tryton.REGISTRY)
    return common_steps.record_entry(
        runner, registry, known, ctx.instance, entry
    )


def record_fields(ctx):
    """La fiche du registre de l'instance. En production, « units » nomme
    les trois unités du système, le serveur d'abord, et la sortie va au
    journal : la fiche n'a pas de « log »."""
    if ctx.prod:
        return {
            "mode": "prod",
            "runtime": "native",
            "db": "postgresql",
            "db_name": ctx.db_name,
            "host": "local",
            "url": ctx.url,
            "port": ctx.port,
            "web": ctx.args.web,
            "bind": ctx.host,
            "series": ctx.pin["series"],
            "version": ctx.pin["trytond"],
            "sao_version": ctx.pin["sao_version"],
            "state_dir": ctx.state,
            "venv": ctx.venv,
            "config": ctx.config,
            "data": ctx.data,
            "user": ctx.user,
            "unit": ctx.unit,
            "units": list(ctx.units),
            "admin_login": lib_tryton.ADMIN_LOGIN,
            "secrets": f"file:{ctx.secrets_file}",
        }
    return {
        "mode": "dev",
        "runtime": "native",
        "db": "postgresql",
        "db_name": ctx.db_name,
        "host": "local",
        "url": ctx.url,
        "port": ctx.port,
        "series": ctx.pin["series"],
        "version": ctx.pin["trytond"],
        "sao_version": ctx.pin["sao_version"],
        "state_dir": ctx.state,
        "venv": ctx.venv,
        "config": ctx.config,
        "log": ctx.log,
        "unit": ctx.unit,
        "admin_login": lib_tryton.ADMIN_LOGIN,
        "secrets": f"file:{ctx.secrets_file}",
    }


STEPS = (
    ("Checks", step_preflight),
    ("System packages", step_packages),
    ("Database server", step_db_service),
    ("Database and account", step_database),
    ("uv", step_uv),
    ("Python", step_python),
    ("Virtualenv", step_venv),
    ("Tryton packages", step_python_packages),
    ("Node through nvm", step_node),
    ("sao web client", step_sao),
    ("Tryton configuration", step_config),
    ("Database initialization", step_init),
    ("Demo data", step_demo),
    ("systemd user unit", step_unit),
    ("Check", step_check),
    ("Instance record", step_record),
)


def host_facts():
    os_id, version_id = lib_tryton.read_os_release()
    registry = os.path.join(ROOT, lib_tryton.REGISTRY)
    return {
        "os_id": os_id,
        "version_id": version_id,
        "machine": platform.machine(),
        "has_systemd": os.path.isdir("/run/systemd/system"),
        "user": getpass.getuser(),
        "uid": os.getuid(),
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
            from script.tryton import native_prod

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
    parser.add_argument("--port", type=int, default=lib_tryton.DEFAULT_PORT)
    parser.add_argument("--series", default=None)
    parser.add_argument("--lang", choices=("fr", "en"), default=None)
    parser.add_argument("--mode", choices=("dev", "prod"), default="dev")
    parser.add_argument(
        "--web", choices=lib_tryton.WEB_MODES, default=lib_tryton.WEB_PROXY
    )
    parser.add_argument("--admin-email", default=DEFAULT_ADMIN_EMAIL)
    parser.add_argument("--no-demo", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv=None, facts=None, runner=None):
    args = build_parser().parse_args(argv)
    if not lib_tryton.valid_instance_name(args.instance):
        print(
            t(
                "Invalid name: lowercase letters, digits and _,"
                " starting with a letter."
            )
        )
        return 2
    if lib_tryton.parse_port(str(args.port), None) is None:
        print(t("Invalid port: a number from 1024 to 65535."))
        return 2
    if not valid_email(args.admin_email):
        print(t("Invalid email address: %s") % args.admin_email)
        return 2
    args.lang = args.lang or default_lang()
    try:
        pin = lib_tryton.read_pin(ROOT, args.series)
    except lib_tryton.PinError as e:
        print(t("Tryton pin unreadable: %s") % e)
        return 2
    runner = runner or Runner(dry_run=args.dry_run)
    ctx = Context(args, facts or host_facts(), pin)
    ctx.secrets = read_secrets(ctx.secrets_file)
    typed = os.environ.get(lib_tryton.ENV_ADMIN_PASSWORD)
    if typed:
        try:
            lib_tryton.render_passfile(typed)
        except ValueError:
            print(t("The admin password must be a single non-empty line."))
            return 2
        ctx.secrets["ADMIN_PASSWORD"] = typed
    status = run_steps(ctx, runner)
    if status == 0 and not args.dry_run:
        print()
        print(t("Tryton %s installed: %s") % (pin["trytond"], ctx.url))
        print(
            t("Login: %s — password in %s")
            % (lib_tryton.ADMIN_LOGIN, ctx.secrets_file)
        )
        if ctx.prod:
            print(t("Services: %s") % ", ".join(ctx.units))
        else:
            print(
                t("Start it: %s")
                % f"python3 script/tryton/run.py start --instance {ctx.instance}"
            )
    return status


def valid_email(email):
    """Vrai pour une adresse qui passe telle quelle dans argv : ASCII
    imprimable sans espace, une arobase entre deux parties non vides, et
    rien qui ressemble à une option."""
    email = email or ""
    local, at, domain = email.partition("@")
    return (
        bool(at and local and "." in domain)
        and not email.startswith("-")
        and all(33 <= ord(c) < 127 for c in email)
    )


if __name__ == "__main__":
    sys.exit(main())
