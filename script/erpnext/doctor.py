#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Bilan de santé des instances ERPNext inscrites au registre.

    python3 script/erpnext/doctor.py --instance erpnext
    python3 script/erpnext/doctor.py --all

Chaque vérification rend ok, warn ou fail, avec ce qui la fonde ; un seul
fail et le code de sortie vaut 1. Rien n'est modifié, rien ne demande de
mot de passe : ce qui ne se lit que sous sudo passe par « sudo -n », et
avertit sans lui.

- services : l'unité --user de « bench start » en développement ; en
  production, chacune des sept unités du système active ;
- redis : les deux redis du bench écoutent sur 127.0.0.1, aux ports
  redis_cache et redis_queue de la fiche ;
- mariadb : le service mariadb actif, et la base de l'instance jointe par
  son compte d'administration (mot de passe de secrets.env, dans un
  fichier d'options 0600) ;
- page : /api/method/ping rend « pong » à l'adresse de la fiche ;
- site par défaut : common_site_config.json nomme le site de la fiche
  (default_site), sans quoi 127.0.0.1:<port> ne le sert pas ;
- apps, commits : ceux d'integrity.py, le bench et ses clones contre
  l'épinglage ;
- secrets : secrets.env en 0600 au compte courant ; site_config.json,
  qui porte le mot de passe de la base, en 0600 au compte qui fait
  tourner frappe ;
- disque : l'espace libre du système de fichiers du bench ;
- planificateur (production) : enable_scheduler de System Settings, lu
  dans la base ; un site neuf l'a coupé et install_native l'active en
  production seulement ;
- nginx (production derrière nginx) : nginx actif, et un site qui mène à
  127.0.0.1:<port>.
"""

import argparse
import os
import sys

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.erp_common import report  # noqa: E402
from script.erp_common.report import Result  # noqa: E402
from script.erp_common.steps import t  # noqa: E402
from script.erpnext import integrity, lib_erpnext, ops, run  # noqa: E402

ROOT = new_path

LABELS = {
    "services": "Services",
    "redis": "redis",
    "mariadb": "MariaDB",
    "served": "Served page",
    "default_site": "Default site",
    **integrity.LABELS,
    "secrets": "Secrets",
    "site_config": "site_config.json",
    "disk": "Disk",
    "scheduler": "Scheduler",
    "nginx": "nginx",
}

# Espace libre sous lequel le disque du bench échoue, puis avertit, en
# octets : une sauvegarde, une restauration et une montée (dépendances,
# ressources) écrivent à côté du bench.
DISK_FAIL = 1024**3
DISK_WARN = 4 * 1024**3


class System(ops.System):
    """Commandes, HTTP, ports et disque réels ; les tests en passent un
    factice."""


def check_services(inst, system):
    inactive = []
    for unit in inst.units:
        argv = (
            run.system_systemctl("is-active", "--quiet", unit)
            if inst.prod
            else run.systemctl("is-active", "--quiet", unit)
        )
        code, _out = system.call(argv)
        if code:
            inactive.append(unit)
    if inactive:
        return Result(
            "services", "fail", t("inactive: %s") % ", ".join(inactive)
        )
    return Result("services", "ok", ", ".join(inst.units))


def check_redis(entry, system):
    ports = entry.get("ports") or {}
    wanted = [(k, ports.get(k)) for k in lib_erpnext.REDIS_KEYS]
    closed = [
        f"{k} 127.0.0.1:{p}"
        for k, p in wanted
        if not p or not system.port_open(int(p))
    ]
    if closed:
        return Result(
            "redis", "fail", t("nothing listens on %s") % ", ".join(closed)
        )
    return Result(
        "redis", "ok", ", ".join(f"{k} 127.0.0.1:{p}" for k, p in wanted)
    )


def check_mariadb(name, entry, system):
    code, _out = system.run(["systemctl", "is-active", "--quiet", "mariadb"])
    if code:
        return Result(
            "mariadb", "fail", t("the mariadb service is not active")
        )
    try:
        exists = ops.database_exists(name, entry, system)
    except ops.OpsError as e:
        return Result("mariadb", "fail", str(e))
    if not exists:
        return Result(
            "mariadb", "fail", t("no database %s") % entry["db_name"]
        )
    return Result("mariadb", "ok", entry["db_name"])


def check_served(inst, system):
    if run.answers(system.http_get(inst.url + run.PING_PATH)):
        return Result("served", "ok", f"ERPNext {inst.version} — {inst.url}")
    return Result("served", "fail", t("no ping answer at %s") % inst.url)


def check_default_site(entry, system):
    conf = os.path.join(entry["bench"], "sites", "common_site_config.json")
    found = ops.read_json(entry, system, conf).get("default_site")
    if found != entry.get("site"):
        return Result(
            "default_site",
            "fail",
            t("%s, %s expected") % (found or "?", entry.get("site")),
        )
    return Result("default_site", "ok", found)


def _mode_of(path):
    """(mode, uid) de `path`, None s'il ne se lit pas."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mode & 0o777, st.st_uid


def check_secrets(entry):
    path = ops.secrets_path(entry)
    found = _mode_of(path)
    if found is None:
        return Result("secrets", "fail", t("absent: %s") % path)
    mode, uid = found
    if mode != 0o600 or uid != os.getuid():
        return Result(
            "secrets", "fail", t("mode %o, %o expected") % (mode, 0o600)
        )
    return Result("secrets", "ok", f"secrets.env {mode:o}")


def site_config_path(entry):
    return os.path.join(
        entry["bench"], "sites", entry.get("site") or "", "site_config.json"
    )


def check_site_config(entry, system):
    path = site_config_path(entry)
    if entry.get("mode") != "prod":
        found = _mode_of(path)
        if found is None:
            return Result("site_config", "fail", t("absent: %s") % path)
        mode, uid = found
        if mode != 0o600 or uid != os.getuid():
            return Result(
                "site_config",
                "fail",
                t("mode %o, %o expected") % (mode, 0o600),
            )
        return Result("site_config", "ok", f"{mode:o}")
    code, out = system.run(["sudo", "-n", "stat", "-c", "%a %U", path])
    if code:
        return Result(
            "site_config", "warn", t("cannot check %s without sudo") % path
        )
    wanted = f"600 {entry.get('user')}"
    if out.strip() != wanted:
        return Result(
            "site_config", "fail", t("%s, %s expected") % (out.strip(), wanted)
        )
    return Result("site_config", "ok", wanted)


def _size(n):
    return f"{n / 1024**3:.1f} GiB"


def check_disk(entry, system):
    free = system.disk_free(entry["bench"])
    if free is None:
        return Result("disk", "warn", t("cannot read the free space"))
    if free < DISK_FAIL:
        return Result("disk", "fail", t("%s free") % _size(free))
    if free < DISK_WARN:
        return Result("disk", "warn", t("%s free") % _size(free))
    return Result("disk", "ok", t("%s free") % _size(free))


def check_scheduler(name, entry, system):
    db = entry["db_name"]
    code, out = ops.mariadb_query(
        name,
        entry,
        system,
        f"SELECT IFNULL(MAX(value), '0') FROM `{db}`.`tabSingles`"
        " WHERE doctype = 'System Settings' AND field = 'enable_scheduler'",
    )
    if code:
        return Result(
            "scheduler",
            "fail",
            t("%s does not answer: %s") % (db, out.strip()[-200:]),
        )
    value = out.strip().splitlines()[-1:] or ["0"]
    if value[0].strip() != "1":
        return Result(
            "scheduler",
            "fail",
            t("disabled: scheduled jobs never run (bench enable-scheduler)"),
        )
    return Result("scheduler", "ok", t("enabled"))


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


def check_instance(name, entry, pin, system):
    """Les vérifications de l'instance `name`, dans l'ordre d'affichage."""
    inst = run.Instance(name, entry)
    prod = entry.get("mode") == "prod"
    results = [
        check_services(inst, system),
        check_redis(entry, system),
        check_mariadb(name, entry, system),
        check_served(inst, system),
        check_default_site(entry, system),
        integrity.check_apps(entry, pin),
        integrity.check_commits(entry, pin),
        check_secrets(entry),
        check_site_config(entry, system),
        check_disk(entry, system),
    ]
    if prod:
        results.append(check_scheduler(name, entry, system))
        if entry.get("web", lib_erpnext.WEB_PROXY) == lib_erpnext.WEB_PROXY:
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


def main(argv=None, root=None, system=None):
    args = build_parser().parse_args(argv)
    root = root or ROOT
    system = system or System()
    try:
        known = lib_erpnext.load_registry(root)
    except lib_erpnext.RegistryError as e:
        print(t("ERPNext registry unreadable: %s") % e)
        return 2
    if args.instance and args.instance not in known:
        print(t("No ERPNext instance named %s.") % args.instance)
        return 2
    names = [args.instance] if args.instance else sorted(known)
    if not names:
        print(t("No ERPNext instance."))
    failed = False
    for name in names:
        entry = known[name]
        print(f"== {name}")
        try:
            pin = lib_erpnext.read_pin(root, entry.get("series"))
        except lib_erpnext.PinError as e:
            print(t("ERPNext pin unreadable: %s") % e)
            failed = True
            continue
        results = check_instance(name, entry, pin, system)
        failed = report.show(results, LABELS) or failed
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
