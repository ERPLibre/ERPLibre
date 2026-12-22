#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Lancer, arrêter, surveiller une instance ERPNext.

    python3 script/erpnext/run.py start   --instance erpnext
    python3 script/erpnext/run.py restart --instance erpnext
    python3 script/erpnext/run.py stop    --instance erpnext
    python3 script/erpnext/run.py status [--instance erpnext]
    python3 script/erpnext/run.py logs   --instance erpnext [--lines 40]

Le serveur de développement d'une instance, « bench start », tourne dans
une unité systemd --user qu'install_native.py a écrite et activée ; linger
la relance au démarrage de la machine. start, restart et stop passent par
systemctl --user, logs relit le fichier où l'unité écrit sa sortie.

Une instance de production (--mode prod) a sept unités du système
(gunicorn, socketio, deux ouvriers, le planificateur, deux redis), que sa
fiche nomme dans « units » : start, restart et stop les mènent ensemble
par sudo systemctl, logs relit le journal de gunicorn. Dans les deux
modes, status croise l'état des unités et la réponse de /api/method/ping.

start laisse en place un serveur qui répond déjà ; restart remplace
toujours les processus, qu'ils tournent ou non, puis attend la réponse
comme start.
"""

import argparse
import os
import sys
import time

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.erp_common import native  # noqa: E402
from script.erp_common.process import System, tail_file  # noqa: E402
from script.erp_common.steps import t  # noqa: E402
from script.erpnext import lib_erpnext  # noqa: E402

ROOT = new_path

# Tentatives d'une seconde pour que le site réponde après start : bench
# start lance redis, le serveur web et les ouvriers avant de servir.
START_TRIES = 90

# Point de frappe ouvert aux invités, et ce qu'il répond : seul un site
# frappe servi le dit.
PING_PATH = "/api/method/ping"
PING_SIGNATURE = '"pong"'

# État de l'unité -> libellé affiché (clé i18n).
STATE_LABELS = {
    "running": "serving",
    "starting": "started, the page does not answer yet",
    "stopped": "instance not running",
}


def systemctl(*args):
    """argv de systemctl --user du compte courant, précédé de env si
    XDG_RUNTIME_DIR manque (native.user_systemctl)."""
    return native.user_systemctl(os.getuid(), *args)


def system_systemctl(verb, *units):
    """argv de systemctl pour les unités du système : sudo pour agir, rien
    pour lire leur état."""
    sudo = [] if verb == "is-active" else ["sudo"]
    return [*sudo, "systemctl", verb, *units]


def answers(body):
    """Vrai si `body` est la réponse de frappe.ping."""
    return PING_SIGNATURE in (body or "")


class Instance:
    """Une instance, tirée du registre. `units` nomme ses unités, celle du
    serveur web d'abord ; `log` est le fichier de sortie d'une instance de
    développement, None en production, dont la sortie va au journal."""

    def __init__(self, name, entry):
        self.name = name
        self.entry = entry
        self.prod = entry.get("mode") == "prod"
        self.unit = entry["unit"]
        self.units = list(entry.get("units") or [self.unit])
        self.url = entry["url"]
        self.log = None if self.prod else entry["log"]
        self.version = entry.get("version") or "?"

    def systemctl(self, verb, *args):
        """argv de systemctl `verb` sur toutes les unités de l'instance."""
        if not self.prod:
            return systemctl(verb, *args, self.unit)
        return system_systemctl(verb, *args, *self.units)

    def active(self, system):
        """Vrai si chaque unité de l'instance tourne.

        systemctl is-active rend 0 dès qu'UNE des unités nommées tourne :
        chacune est donc lue à part, et une instance de production dont un
        ouvrier ou un redis est tombé se dit arrêtée, que start relance."""
        if not self.prod:
            code, _out = system.call(
                systemctl("is-active", "--quiet", self.unit)
            )
            return code == 0
        return all(
            system.call(system_systemctl("is-active", "--quiet", u))[0] == 0
            for u in self.units
        )


def state(inst, system):
    """running, starting ou stopped, selon les unités puis le ping."""
    if not inst.active(system):
        return "stopped"
    if answers(system.http_get(inst.url + PING_PATH)):
        return "running"
    return "starting"


def cmd_start(inst, system, sleep=time.sleep):
    if state(inst, system) == "running":
        print(t("Already running: %s") % inst.url)
        return 0
    return _launch(inst, system, "start", sleep)


def cmd_restart(inst, system, sleep=time.sleep):
    """systemctl restart (--user en développement) : de nouveaux
    processus, que les unités tournent ou non ; rend 0 quand le site
    répond ensuite."""
    return _launch(inst, system, "restart", sleep)


def _launch(inst, system, verb, sleep):
    """Lance `verb` (start ou restart) sur l'unité, puis attend le ping
    START_TRIES fois au plus ; rend 0 quand il répond, 1 sinon."""
    code, out = system.call(inst.systemctl(verb))
    if code:
        print(t("The unit does not start:"))
        print(out.strip())
        return 1
    for attempt in range(START_TRIES):
        if attempt:
            sleep(1)
        if answers(system.http_get(inst.url + PING_PATH)):
            print(t("ERPNext %s serves %s") % (inst.version, inst.url))
            return 0
    print(t("The unit runs, but %s does not answer.") % inst.url)
    print(
        t("See: %s")
        % f"python3 script/erpnext/run.py logs --instance {inst.name}"
    )
    return 1


def cmd_stop(inst, system):
    code, out = system.call(inst.systemctl("stop"))
    if code:
        print(out.strip())
        return 1
    print(t("Stopped: %s") % inst.name)
    return 0


def cmd_status(instances, system):
    for inst in instances:
        st = state(inst, system)
        line = f"{inst.name}: {t(STATE_LABELS[st])}"
        if st == "running":
            line += f" — {inst.url}, ERPNext {inst.version}"
        print(line)
    return 0


def cmd_logs(inst, lines, system=None):
    """La fin de la sortie du serveur : le fichier où l'unité --user écrit
    celle de bench start en développement, le journal de gunicorn en
    production."""
    if inst.prod:
        code, out = (system or System()).call(
            [
                "sudo",
                "journalctl",
                "-u",
                inst.unit,
                "-n",
                str(lines),
                "--no-pager",
            ]
        )
        print(out.rstrip())
        return 1 if code else 0
    content = tail_file(inst.log, lines)
    if content is None:
        print(t("No log yet: %s") % inst.log)
        return 0
    print(f"==> {inst.log} <==")
    for line in content:
        print(line)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
    )
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("start", "restart", "stop", "logs"):
        p = sub.add_parser(action)
        p.add_argument("--instance", required=True)
        if action == "logs":
            p.add_argument("--lines", type=int, default=40)
    p = sub.add_parser("status")
    p.add_argument("--instance")
    return parser


def _instances(root):
    """Les instances de développement et de production du registre."""
    known = lib_erpnext.load_registry(root)
    return {n: e for n, e in known.items() if e.get("mode") in ("dev", "prod")}


def main(argv=None, root=None, system=None, sleep=time.sleep):
    args = build_parser().parse_args(argv)
    root = root or ROOT
    system = system or System()
    try:
        known = _instances(root)
    except lib_erpnext.RegistryError as e:
        print(t("ERPNext registry unreadable: %s") % e)
        return 2
    if args.action == "status" and not args.instance:
        if not known:
            print(t("No ERPNext instance."))
        return cmd_status(
            [Instance(n, e) for n, e in sorted(known.items())], system
        )
    if args.instance not in known:
        print(t("No ERPNext instance named %s.") % args.instance)
        return 2
    inst = Instance(args.instance, known[args.instance])
    if args.action == "status":
        return cmd_status([inst], system)
    if args.action == "logs":
        return cmd_logs(inst, args.lines, system)
    if args.action == "start":
        return cmd_start(inst, system, sleep)
    if args.action == "restart":
        return cmd_restart(inst, system, sleep)
    return cmd_stop(inst, system)


if __name__ == "__main__":
    sys.exit(main())
