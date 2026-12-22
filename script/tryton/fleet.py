#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le parc d'instances Tryton : les lister, en retirer une.

    python3 script/tryton/fleet.py list
    python3 script/tryton/fleet.py remove --instance tryton --dry-run
    python3 script/tryton/fleet.py remove --instance tryton --confirm tryton

Retirer défait ce que l'installation a posé, selon le mode :
- développement : l'unité systemd --user arrêtée, désactivée et effacée,
  la base et son compte, le dossier d'état de l'instance (venv, sao,
  trytond.conf, données, secrets) ;
- production : les trois unités du système arrêtées, désactivées et
  effacées, la base et son compte, le code sous /opt/erplibre-tryton, les
  données, la configuration sous /etc/erplibre-tryton, le dossier d'état,
  le compte système.

Restent : les outils partagés (uv, nvm, archives téléchargées) et le
Python d'uv de la production, que d'autres instances emploient ; les
sauvegardes de private/tryton/backups/ ; un site nginx qui menait à
l'instance, nommé à la fin avec son chemin, car il porte le domaine et
peut servir d'autres sites.

Rien ne part sans --confirm égal au nom ; --dry-run montre chaque étape.
Chaque commande est rejouable : un retrait interrompu se relance, et
l'entrée du registre ne part que lorsque tout a réussi. backup.py create
sauvegarde l'instance avant, s'il le faut.

Le pilote du retrait et les étapes communes viennent de
script/erp_common/fleet ; ce module fournit le plan propre à Tryton.
"""

import argparse
import os
import sys

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.erp_common import fleet as common_fleet  # noqa: E402
from script.erp_common.fleet import Step  # noqa: E402
from script.erp_common.native import user_unit_dir  # noqa: E402
from script.tryton import backup, doctor, lib_tryton, run  # noqa: E402

ROOT = new_path
SYSTEMD_DIR = "/etc/systemd/system"

t = backup.t


class System(doctor.System):
    """Commandes et HTTP réels ; les tests en passent un factice."""


def _db(entry):
    """La fiche telle que common_fleet.drop_database la lit : PostgreSQL,
    une base et un compte du même nom."""
    return dict(entry, db="postgresql")


def plan(name, entry, system, root):
    """Les étapes du retrait de `name`, dans l'ordre, et un avis final."""
    inst = run.Instance(name, entry)
    notice = []
    if entry.get("mode") != "prod":
        unit = entry["unit"]
        steps = [
            Step(run.systemctl("disable", "--now", unit)),
            common_fleet.remove_file(os.path.join(user_unit_dir(), unit)),
            Step(run.systemctl("daemon-reload")),
            *common_fleet.drop_database(_db(entry), []),
            common_fleet.remove_tree(entry["state_dir"]),
        ]
    else:
        layout = lib_tryton.prod_layout(name)
        steps = [
            Step(["sudo", "systemctl", "disable", "--now", *inst.units]),
            Step(
                ["sudo", "rm", "-f"]
                + [os.path.join(SYSTEMD_DIR, u) for u in inst.units]
            ),
            Step(["sudo", "systemctl", "daemon-reload"]),
            *common_fleet.drop_database(_db(entry), []),
            Step(
                ["sudo", "rm", "-rf"]
                + [layout["code"], entry["data"], layout["etc"]]
            ),
            common_fleet.remove_tree(entry["state_dir"]),
            Step(["sudo", "userdel", entry["user"]]),
        ]
        sites = system.nginx_sites(int(entry.get("port") or 0))
        if sites:
            notice.append(
                t("Kept, the nginx site that led to this instance: %s")
                % ", ".join(sites)
            )
    saved = backup.archives(root, name)
    if saved:
        notice.append(
            t("Kept, its backups: %s")
            % os.path.dirname(os.path.relpath(saved[0], root))
        )
    return steps, "\n".join(notice) or None


def remove(name, entry, confirm, dry_run, system, root):
    """Retire `name` selon plan ; le pilote vient de erp_common.fleet."""
    return common_fleet.remove(
        lib_tryton.ERP, name, entry, confirm, dry_run, system, root, plan
    )


def show(known, system):
    for name in sorted(known):
        entry = known[name]
        inst = run.Instance(name, entry)
        state = run.state(inst, system)
        print(
            f"{name:24} {entry.get('mode', '?'):5}"
            f" {t(run.STATE_LABELS[state]):36} {entry.get('version', '?'):8}"
            f" {entry.get('url', '')}"
        )
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
    )
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list")
    p = sub.add_parser("remove")
    p.add_argument("--instance", required=True)
    p.add_argument("--confirm", default="")
    p.add_argument("--dry-run", action="store_true")
    return parser


def main(argv=None, root=None, system=None):
    args = build_parser().parse_args(argv)
    root = root or ROOT
    system = system or System()
    try:
        known = lib_tryton.load_registry(root)
    except lib_tryton.RegistryError as e:
        print(t("Tryton registry unreadable: %s") % e)
        return 2
    if args.action == "list":
        if not known:
            print(t("No Tryton instance."))
        return show(known, system)
    if args.instance not in known:
        print(t("No Tryton instance named %s.") % args.instance)
        return 2
    return remove(
        args.instance,
        known[args.instance],
        args.confirm,
        args.dry_run,
        system,
        root,
    )


if __name__ == "__main__":
    sys.exit(main())
