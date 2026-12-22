#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Bilan de santé des instances Tryton inscrites au registre.

    python3 script/tryton/doctor.py --instance tryton
    python3 script/tryton/doctor.py --all

Chaque vérification rend ok, warn ou fail, avec ce qui la fonde ; un seul
fail et le code de sortie vaut 1. Rien n'est modifié.

- services : l'unité --user en développement ; en production, gunicorn,
  trytond-cron et trytond-worker, chacune active ;
- port : un serveur écoute sur 127.0.0.1:<port> ;
- page : la page d'accueil de sao répond à l'adresse de la fiche ;
- base : jointe par le compte de l'instance comme trytond la joint (TCP,
  mot de passe de secrets.env), à la série de l'instance
  (ir_configuration.series, que trytond-admin pose) ;
- versions et sao : ceux d'integrity.py, venv et client web contre
  l'épinglage ;
- secrets : secrets.env en 0600 au compte courant ; trytond.conf en 0600
  en développement, root:<compte de l'instance> en 0640 en production,
  vérifié par « sudo -n stat », qui ne demande jamais de mot de passe ;
- disque : l'espace libre du système de fichiers des données ;
- nginx (production derrière nginx) : nginx actif, et un site qui mène à
  127.0.0.1:<port>.
"""

import argparse
import glob
import os
import shutil
import socket
import subprocess
import sys

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.erp_common import process as common_process  # noqa: E402
from script.erp_common import report  # noqa: E402
from script.erp_common.report import Result  # noqa: E402
from script.tryton import backup, integrity, lib_tryton, run  # noqa: E402

ROOT = new_path

LABELS = {
    "services": "Services",
    "port": "Port",
    "served": "Served page",
    "database": "Database",
    **integrity.LABELS,
    "secrets": "Secrets",
    "conf": "trytond.conf",
    "disk": "Disk",
    "nginx": "nginx",
}

# Espace libre sous lequel le disque des données échoue, puis avertit, en
# octets : pg_restore, une montée et une sauvegarde écrivent à côté de la
# base.
DISK_FAIL = 512 * 1024**2
DISK_WARN = 2 * 1024**3

# Dossiers des sites nginx, des deux dispositions que pose le kit nginx
# (sites-enabled sur Debian et Ubuntu, conf.d ailleurs).
NGINX_DIRS = ("/etc/nginx/sites-enabled", "/etc/nginx/conf.d")


def t(key):
    """Traduction si l'outillage TODO est là ; la clé sinon."""
    try:
        from script.todo.todo_i18n import t as _t
    except Exception:
        return key
    return _t(key)


class System:
    """Commandes, HTTP, ports et disque réels ; les tests en passent un
    factice."""

    def run(self, argv, env=None):
        full = dict(os.environ, **env) if env else None
        try:
            r = subprocess.run(
                argv, capture_output=True, text=True, timeout=60, env=full
            )
        except (OSError, subprocess.SubprocessError) as e:
            return 127, str(e)
        return r.returncode, (r.stdout or "") + (r.stderr or "")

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
        """Les fichiers de site nginx lisibles qui nomment
        127.0.0.1:`port`."""
        found = []
        for directory in NGINX_DIRS:
            for path in sorted(glob.glob(os.path.join(directory, "*"))):
                try:
                    with open(path, encoding="utf-8", errors="replace") as f:
                        if f"127.0.0.1:{port};" in f.read():
                            found.append(path)
                except OSError:
                    continue
        return found


def check_services(inst, system):
    inactive = []
    for unit in inst.units:
        argv = (
            run.systemctl("is-active", "--quiet", unit)
            if not inst.prod
            else run.system_systemctl("is-active", "--quiet", unit)
        )
        code, _out = system.call(argv)
        if code:
            inactive.append(unit)
    if inactive:
        return Result(
            "services", "fail", t("inactive: %s") % ", ".join(inactive)
        )
    return Result("services", "ok", ", ".join(inst.units))


def check_port(entry, system):
    port = int(entry.get("port") or 0)
    if system.port_open(port):
        return Result("port", "ok", f"127.0.0.1:{port}")
    return Result("port", "fail", t("nothing listens on 127.0.0.1:%s") % port)


def check_served(inst, system):
    if run.serves_sao(system.http_get(inst.url + "/")):
        return Result("served", "ok", f"Tryton {inst.version} — {inst.url}")
    return Result("served", "fail", t("no sao page at %s") % inst.url)


def check_database(entry, system):
    if not backup.db_password(entry):
        return Result("database", "fail", backup.missing_password(entry))
    code, out = system.run(
        backup.db_argv("psql", entry)
        + [
            "-d",
            entry["db_name"],
            "-Atc",
            "SELECT series FROM ir_configuration",
        ],
        env=backup.db_env(entry),
    )
    if code:
        return Result(
            "database",
            "fail",
            t("%s does not answer: %s")
            % (entry["db_name"], out.strip()[-200:]),
        )
    series = out.strip().splitlines()[-1] if out.strip() else ""
    if series != entry.get("series"):
        return Result(
            "database",
            "fail",
            t("the database is at series %s, the instance at %s")
            % (series or "?", entry.get("series")),
        )
    return Result(
        "database", "ok", t("%s, series %s") % (entry["db_name"], series)
    )


def _mode_of(path):
    """(mode, uid) de `path`, None s'il ne se lit pas."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mode & 0o777, st.st_uid


def check_secrets(entry):
    path = backup.secrets_path(entry)
    found = _mode_of(path)
    if found is None:
        return Result("secrets", "fail", t("absent: %s") % path)
    mode, uid = found
    problem = report.private_file_problem(mode, uid)
    if problem:
        return Result("secrets", "fail", problem)
    return Result("secrets", "ok", f"secrets.env {mode:o}")


def check_conf(entry, system):
    path = entry["config"]
    if entry.get("mode") != "prod":
        found = _mode_of(path)
        if found is None:
            return Result("conf", "fail", t("absent: %s") % path)
        mode, uid = found
        problem = report.private_file_problem(mode, uid)
        if problem:
            return Result("conf", "fail", problem)
        return Result("conf", "ok", f"{mode:o}")
    code, out = system.run(["sudo", "-n", "stat", "-c", "%a %U %G", path])
    if code:
        return Result("conf", "warn", t("cannot check %s without sudo") % path)
    wanted = f"640 root {entry.get('user')}"
    if out.strip() != wanted:
        return Result(
            "conf", "fail", t("%s, %s expected") % (out.strip(), wanted)
        )
    return Result("conf", "ok", wanted)


def _size(n):
    return f"{n / 1024**3:.1f} GiB"


def check_disk(entry, system):
    free = system.disk_free(backup.data_dir(entry))
    if free is None:
        return Result("disk", "warn", t("cannot read the free space"))
    if free < DISK_FAIL:
        return Result("disk", "fail", t("%s free") % _size(free))
    if free < DISK_WARN:
        return Result("disk", "warn", t("%s free") % _size(free))
    return Result("disk", "ok", t("%s free") % _size(free))


def check_nginx(entry, system):
    code, _out = system.run(["systemctl", "is-active", "--quiet", "nginx"])
    if code:
        return Result("nginx", "fail", t("nginx is not active"))
    sites = system.nginx_sites(int(entry.get("port") or 0))
    if not sites:
        return Result(
            "nginx",
            "fail",
            t("no nginx site leads to 127.0.0.1:%s") % entry.get("port"),
        )
    return Result("nginx", "ok", ", ".join(sites))


def check_instance(name, entry, pin, system, tools):
    """Les vérifications de l'instance `name`, dans l'ordre d'affichage."""
    inst = run.Instance(name, entry)
    prod = entry.get("mode") == "prod"
    results = [
        check_services(inst, system),
        check_port(entry, system),
        check_served(inst, system),
        check_database(entry, system),
        integrity.check_versions(entry, pin, system),
        integrity.check_sao(name, entry, pin, tools),
        check_secrets(entry),
        check_conf(entry, system),
        check_disk(entry, system),
    ]
    if prod and entry.get("web", lib_tryton.WEB_PROXY) == lib_tryton.WEB_PROXY:
        results.append(check_nginx(entry, system))
    return results


def build_parser():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
    )
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--instance")
    which.add_argument("--all", action="store_true")
    return parser


def main(argv=None, root=None, system=None, tools=None):
    args = build_parser().parse_args(argv)
    root = root or ROOT
    system = system or System()
    try:
        known = lib_tryton.load_registry(root)
    except lib_tryton.RegistryError as e:
        print(t("Tryton registry unreadable: %s") % e)
        return 2
    if args.instance and args.instance not in known:
        print(t("No Tryton instance named %s.") % args.instance)
        return 2
    names = [args.instance] if args.instance else sorted(known)
    if not names:
        print(t("No Tryton instance."))
    tools = tools or integrity.tools_dir()
    failed = False
    for name in names:
        entry = known[name]
        print(f"== {name}")
        try:
            pin = lib_tryton.read_pin(root, entry.get("series"))
        except lib_tryton.PinError as e:
            print(t("Tryton pin unreadable: %s") % e)
            failed = True
            continue
        results = check_instance(name, entry, pin, system, tools)
        failed = report.show(results, LABELS) or failed
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
