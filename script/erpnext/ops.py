# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Mécanique partagée par les outils d'exploitation d'ERPNext.

backup, restore, upgrade, doctor, integrity et fleet agissent sur une
instance inscrite au registre private/erpnext/instances.json. Ce module
leur donne :

- System, le seul point qui lance une commande, lit une page, un port ou
  l'espace disque ; les tests en passent un factice aux mêmes méthodes ;
- context, le contexte d'install_native.py rebâti depuis la fiche : les
  chemins du bench, des outils et des secrets, le PATH que bench attend ;
- bench_argv et bench_python_argv, qui lancent bench ou le Python du bench
  dans son dossier, sous le compte de l'instance en production (env -C,
  sans dépendre du dossier courant de l'appelant) ;
- head_commit, le commit d'un clone lu dans ses fichiers, sans git ni
  sudo ;
- mariadb_query, une requête par le compte d'administration MariaDB de
  l'instance, son mot de passe dans un fichier d'options 0600, jamais sur
  argv ;
- Services, l'arrêt et la relance des services qui écrivent dans la base
  pendant une restauration ou une montée. bench migrate exige le redis de
  cache (frappe.migrate.SiteMigration.required_services_running) et
  enfile un travail sur le redis des files : les deux redis du bench
  restent servis pendant l'arrêt. En production, ce sont leurs unités du
  système, qui ne s'arrêtent pas ; en développement, « bench start » les
  porte avec le reste, et deux unités --user transitoires
  (systemd-run --user) les servent le temps de l'opération.
"""

import contextlib
import glob
import json
import os
import re
import shutil
import socket
import tempfile
import time

from script.erp_common import archive as common_archive
from script.erp_common import db as common_db
from script.erp_common import native
from script.erp_common import process as common_process
from script.erp_common.steps import read_secrets, t
from script.erpnext import lib_erpnext, run, units

# Tentatives d'une seconde pour que les deux redis du bench écoutent après
# leur démarrage.
REDIS_TRIES = 30

# Dossiers des sites nginx, des deux dispositions que pose le kit nginx
# (sites-enabled sur Debian et Ubuntu, conf.d ailleurs).
NGINX_DIRS = ("/etc/nginx/sites-enabled", "/etc/nginx/conf.d")

_SHA = re.compile(r"^[0-9a-f]{40}$")


class OpsError(Exception):
    """L'opération ne peut pas continuer ; le message dit pourquoi."""


class System(common_archive.System):
    """Commandes, HTTP, ports et disque réels ; les tests en passent un
    factice.

    run et run_to_file sont ceux d'erp_common.archive : (code, sortie),
    127 quand la commande ne se lance pas. call est le run sans
    environnement que run.py attend.
    """

    def call(self, argv):
        return self.run(argv)

    def http_get(self, url):
        return common_process.System().http_get(url)

    def port_open(self, port):
        """Vrai si un serveur accepte une connexion sur 127.0.0.1:`port`."""
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=3):
                return True
        except OSError:
            return False

    def disk_free(self, path):
        """Octets libres du système de fichiers de `path`, ou de son plus
        proche parent qui existe ; None s'il ne se lit pas."""
        while path and not os.path.exists(path):
            path = os.path.dirname(path)
        try:
            return shutil.disk_usage(path or "/").free
        except OSError:
            return None

    def nginx_sites(self, port):
        """Les fichiers de site nginx lisibles qui mènent à
        127.0.0.1:`port` (« server 127.0.0.1:<port> » d'un upstream ou
        « proxy_pass http://127.0.0.1:<port> »)."""
        mark = re.compile(r"127\.0\.0\.1:%d(?![0-9])" % port)
        found = []
        for directory in NGINX_DIRS:
            for path in sorted(glob.glob(os.path.join(directory, "*"))):
                try:
                    with open(path, encoding="utf-8", errors="replace") as f:
                        if mark.search(f.read()):
                            found.append(path)
                except OSError:
                    continue
        return found


def secrets_path(entry):
    """Le chemin de secrets.env, que la fiche note « file:<chemin> »."""
    return entry.get("secrets", "").removeprefix("file:")


def secrets(entry):
    """{NOM: valeur} de secrets.env de l'instance, {} sans fichier."""
    return read_secrets(secrets_path(entry))


def app_names(entry):
    """Les applications du bench de l'instance, frappe d'abord, dans
    l'ordre d'installation : frappe, erpnext, puis les optionnelles de la
    fiche."""
    chosen = set(entry.get("apps") or ())
    return ["frappe", "erpnext"] + [
        a for a in lib_erpnext.OPTIONAL_APPS if a in chosen
    ]


def app_dir(entry, app):
    return os.path.join(entry["bench"], "apps", app)


def head_commit(path):
    """Le commit de HEAD du clone `path`, lu dans .git sans lancer git :
    un clone d'un autre compte (la production) se lit sans sudo ni
    safe.directory. "" sans clone lisible."""
    gitdir = os.path.join(path, ".git")
    try:
        with open(os.path.join(gitdir, "HEAD"), encoding="utf-8") as f:
            head = f.read().strip()
    except OSError:
        return ""
    if _SHA.match(head):
        return head
    if not head.startswith("ref: "):
        return ""
    ref = head[len("ref: ") :].strip()
    try:
        with open(os.path.join(gitdir, ref), encoding="utf-8") as f:
            sha = f.read().strip()
        return sha if _SHA.match(sha) else ""
    except OSError:
        pass
    try:
        with open(os.path.join(gitdir, "packed-refs"), encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if (
                    len(parts) == 2
                    and parts[1] == ref
                    and _SHA.match(parts[0])
                ):
                    return parts[0]
    except OSError:
        pass
    return ""


def tag_tuple(tag):
    """(16, 64, 0) pour « v16.64.0 », None si illisible."""
    return native.version_tuple((tag or "").removeprefix("v"))


def _node_dir(nvm_dir, major):
    """Le dossier bin du Node `major` le plus récent que nvm a posé sous
    `nvm_dir`, None sans lui."""
    found = []
    pattern = os.path.join(nvm_dir, "versions", "node", f"v{major}.*")
    for path in glob.glob(pattern):
        parsed = tag_tuple(os.path.basename(path))
        if parsed and os.path.isdir(os.path.join(path, "bin")):
            found.append((parsed, os.path.join(path, "bin")))
    return max(found)[1] if found else None


def context(name, entry, pin):
    """Le contexte d'install_native de l'instance `name`, ses chemins pris
    à la fiche : le bench, le site, le dossier d'état et ses secrets. Les
    outils partagés sont ceux de l'épinglage `pin` : à côté du dossier
    d'état en développement, sous /opt en production. Node est celui que
    nvm a posé pour la version majeure épinglée."""
    from script.erpnext import install_native

    prod = entry.get("mode") == "prod"
    argv = ["--instance", name, "--port", str(entry.get("port") or 8000)]
    argv += ["--series", pin["series"], "--mode", "prod" if prod else "dev"]
    if prod:
        argv += ["--web", entry.get("web") or lib_erpnext.WEB_PROXY]
    args = install_native.build_parser().parse_args(argv)
    args.apps = [a for a in app_names(entry) if a in lib_erpnext.OPTIONAL_APPS]
    ctx = install_native.Context(args, {}, pin)
    ctx.state = entry["state_dir"]
    if not prod:
        ctx.tools = os.path.join(os.path.dirname(ctx.state), ".tools")
        ctx.downloads = os.path.join(ctx.tools, "downloads")
        ctx.uv = os.path.join(ctx.tools, f"uv-{pin['uv_version']}", "uv")
        ctx.nvm_dir = os.path.join(ctx.tools, f"nvm-{pin['nvm_version']}")
        ctx.bench_cli = os.path.join(ctx.tools, f"bench-{pin['bench']}")
        ctx.bench_bin = os.path.join(ctx.bench_cli, "bin", "bench")
    ctx.bench = entry["bench"]
    ctx.sites = os.path.join(ctx.bench, "sites")
    ctx.common_conf = os.path.join(ctx.sites, "common_site_config.json")
    ctx.bench_python = os.path.join(ctx.bench, "env", "bin", "python")
    ctx.site = entry.get("site") or lib_erpnext.site_name(name)
    ctx.site_config = os.path.join(ctx.sites, ctx.site, "site_config.json")
    ctx.secrets_file = secrets_path(entry)
    ctx.site_stamp = os.path.join(ctx.state, "site.json")
    ctx.node_dir = _node_dir(ctx.nvm_dir, pin["node"])
    ctx.secrets = read_secrets(ctx.secrets_file)
    return ctx


def _pairs(env):
    return [f"{k}={v}" for k, v in sorted(env.items())]


def as_account(ctx, cwd, argv, account_env=True):
    """`argv` lancé dans `cwd` par env -C : sous le compte de l'instance
    en production, avec l'environnement de son compte (HOME, autorités de
    certification) ; sous le compte courant en développement, avec le
    PATH des outils. `account_env` faux ne pose que le dossier."""
    if ctx.prod:
        pairs = _pairs(ctx.account_env()) if account_env else []
        return ["sudo", "-u", ctx.user, "env", "-C", cwd, *pairs, *argv]
    pairs = _pairs(ctx.env()) if account_env else []
    return ["env", "-C", cwd, *pairs, *argv]


def bench_argv(ctx, *args):
    """argv de la commande bench `args`, lancée dans le bench : bench ne
    se reconnaît que depuis son dossier."""
    return as_account(ctx, ctx.bench, [ctx.bench_bin, *args])


def site_argv(ctx, *args):
    """bench_argv de la commande `args` sur le site de l'instance."""
    return bench_argv(ctx, "--site", ctx.site, *args)


def bench_python_argv(ctx, code, *args):
    """argv du programme `code` lancé par le Python du bench depuis
    sites/, le site en premier argument (install_native.site_python)."""
    return as_account(
        ctx,
        ctx.sites,
        [ctx.bench_python, "-c", code, ctx.site, *args],
        account_env=False,
    )


def git_argv(ctx, path, *args):
    """argv de git sur le clone `path`, sous le compte qui le possède :
    git refuse un dépôt d'un autre compte."""
    return as_account(ctx, "/", ["git", "-C", path, *args])


def read_conf_text(entry, system, path):
    """Le texte de `path` lu sans sudo, sinon par « sudo -n cat » ; None
    s'il ne se lit ni d'une façon ni de l'autre."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None
    except OSError:
        pass
    if entry.get("mode") != "prod":
        return None
    code, out = system.run(["sudo", "-n", "cat", path])
    return out if code == 0 else None


def read_json(entry, system, path):
    """Le JSON de `path` (read_conf_text), {} s'il manque ou ne se lit
    pas."""
    text = read_conf_text(entry, system, path)
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def write_private(path, text):
    """Écrit `text` dans `path` en 0600, son dossier créé en 0700."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


@contextlib.contextmanager
def _options_file(name, password):
    """Un fichier d'options [client] 0600 du compte d'administration de
    l'instance `name`, dans un dossier temporaire 0700 retiré ensuite."""
    work = tempfile.mkdtemp(prefix="erplibre-erpnext-")
    path = os.path.join(work, "client.cnf")
    try:
        write_private(
            path,
            "[client]\n"
            f"user={lib_erpnext.mariadb_admin(name)}\n"
            f"password={password}\n",
        )
        yield path
    finally:
        shutil.rmtree(work, ignore_errors=True)


def mariadb_query(name, entry, system, sql):
    """(code, sortie) de `sql` par le compte d'administration MariaDB de
    l'instance, par TCP sur 127.0.0.1, sortie brute (-N -B). Son mot de
    passe, DB_ROOT_PASSWORD de secrets.env, passe par un fichier
    d'options 0600 ; (1, message) quand secrets.env ne le porte pas."""
    password = secrets(entry).get("DB_ROOT_PASSWORD")
    if not password:
        return 1, t("secrets.env holds no DB_ROOT_PASSWORD.")
    with _options_file(name, password) as options:
        return system.run(
            [
                "mariadb",
                f"--defaults-extra-file={options}",
                "--protocol=tcp",
                "--host=127.0.0.1",
                "-N",
                "-B",
                "-e",
                sql,
            ]
        )


def database_exists(name, entry, system):
    """Vrai si la base de l'instance existe ; lève OpsError quand MariaDB
    ne répond pas au compte d'administration, ou que sa réponse ne se lit
    pas (common_db.exists_answer). Un doute ne vaut jamais « absente » : la
    restauration sauterait --force et la sauvegarde de sûreté."""
    db = entry["db_name"]
    code, out = mariadb_query(
        name,
        entry,
        system,
        f"SELECT CONCAT('{common_db.EXISTS_MARK}', COUNT(*))"
        f" FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = '{db}'",
    )
    if code:
        raise OpsError(t("MariaDB does not answer: %s") % out.strip()[-300:])
    answer = common_db.exists_answer(out)
    if answer is None:
        raise OpsError(
            t("No readable answer on whether the database %s exists: %s")
            % (db, out.strip()[-300:])
        )
    return answer


def user_command(*argv):
    """`argv` d'une commande du gestionnaire systemd du compte courant,
    précédé de « env XDG_RUNTIME_DIR=… » quand la session n'en a pas
    (native.user_systemctl)."""
    env = native.user_bus_env(os.getuid()) or {}
    prefix = ["env", *_pairs(env)] if env else []
    return [*prefix, *argv]


def ops_redis_units(name):
    """(cache, file) : les unités --user transitoires qui servent les deux
    redis d'une instance de développement le temps d'une opération."""
    base = f"erplibre-erpnext-{name}-ops"
    return tuple(
        f"{base}-{suffix}.service" for suffix, _c in units.REDIS_CONFS
    )


class Services:
    """Les services qui écrivent dans la base, arrêtés puis relancés ; les
    deux redis du bench servis entre les deux (voir le docstring du
    module)."""

    def __init__(self, name, entry, system, sleep=None):
        self.name, self.entry, self.system = name, entry, system
        self.inst = run.Instance(name, entry)
        self.prod = self.inst.prod
        self.sleep = sleep or time.sleep
        self.stopped = False
        self.started = False
        self.transient = False

    def frappe_units(self):
        """Les unités de production de frappe : toutes sauf les redis."""
        redis = set(units.redis_unit_names(self.name))
        return [u for u in self.inst.units if u not in redis]

    def redis_ports(self):
        ports = self.entry.get("ports") or {}
        return [ports.get("redis_cache"), ports.get("redis_queue")]

    def wait_redis(self):
        """Vrai dès que les deux ports redis de la fiche sont tenus, sondés
        une fois par seconde, REDIS_TRIES fois au plus."""
        ports = [p for p in self.redis_ports() if p]
        for attempt in range(REDIS_TRIES):
            if attempt:
                self.sleep(1)
            if all(self.system.port_open(int(p)) for p in ports):
                return True
        return False

    def stop_argv(self):
        """argv qui arrête les unités de frappe : en production toutes sauf
        les redis, en développement l'unité de bench start."""
        if self.prod:
            return ["sudo", "systemctl", "stop", *self.frappe_units()]
        return self.inst.systemctl("stop")

    def stop(self):
        """Arrête les services de frappe et sert les deux redis ; lève
        OpsError quand l'arrêt échoue ou qu'un redis ne répond pas."""
        code, out = self.system.call(self.stop_argv())
        if code:
            raise OpsError(f"{t('Services stopped')} — {out.strip()[-300:]}")
        self.stopped = True
        if self.prod:
            redis = units.redis_unit_names(self.name)
            code, out = self.system.call(
                ["sudo", "systemctl", "start", *redis]
            )
            if code:
                raise OpsError(f"{t('redis services')} — {out.strip()[-300:]}")
        else:
            self._start_transient_redis()
        if not self.wait_redis():
            raise OpsError(
                t("The redis of the bench do not answer on ports %s and %s.")
                % tuple(self.redis_ports())
            )

    def _start_transient_redis(self):
        bench = self.entry["bench"]
        self._stop_transient_redis()
        self.transient = True
        for unit, (_suffix, conf) in zip(
            ops_redis_units(self.name), units.REDIS_CONFS, strict=True
        ):
            code, out = self.system.call(
                user_command(
                    "systemd-run",
                    "--user",
                    "--quiet",
                    "--collect",
                    f"--unit={unit}",
                    f"--working-directory={bench}",
                    units.REDIS_SERVER,
                    os.path.join(bench, "config", conf),
                )
            )
            if code:
                raise OpsError(f"{t('redis services')} — {out.strip()[-300:]}")

    def _stop_transient_redis(self):
        """Arrête les redis transitoires ; une unité absente n'est pas une
        erreur."""
        self.system.call(
            user_command(
                "systemctl", "--user", "stop", *ops_redis_units(self.name)
            )
        )
        self.transient = False

    def start(self):
        """Relance l'instance (run.cmd_start) et attend le ping ; lève
        OpsError quand le site ne répond pas. Les unités démarrent avant
        le ping : un ping muet les laisse tourner, d'où `started`."""
        if not self.prod:
            self._stop_transient_redis()
        self.stopped = False
        self.started = True
        if run.cmd_start(self.inst, self.system, self.sleep):
            raise OpsError(t("The services do not serve the site."))

    def release(self):
        """Sur une erreur qui doit laisser frappe arrêté, sans lever :
        arrête les unités de frappe que start a relancées, puis les redis
        transitoires du développement. Un arrêt refusé s'affiche."""
        if self.started:
            self.started = False
            code, out = self.system.call(self.stop_argv())
            if code:
                print(f"{t('Services stopped')} — {out.strip()[-300:]}")
        if self.transient:
            self._stop_transient_redis()

    def recover(self):
        """Sur une erreur : relance ce que stop a arrêté, sans lever."""
        if self.transient:
            self._stop_transient_redis()
        if self.stopped:
            self.stopped = False
            run.cmd_start(self.inst, self.system, self.sleep)
