#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Lancer, arrêter, surveiller une instance Tryton de développement.

    python3 script/tryton/run.py start   --instance tryton
    python3 script/tryton/run.py restart --instance tryton
    python3 script/tryton/run.py stop    --instance tryton
    python3 script/tryton/run.py status [--instance tryton]
    python3 script/tryton/run.py logs   --instance tryton [--lines 40]

Le serveur trytond d'une instance tourne dans une unité systemd --user
qu'install_native.py a écrite et activée ; linger la relance au démarrage
de la machine. start, restart et stop passent par systemctl --user,
status croise l'état de l'unité et la réponse de la page de sao, logs
relit le fichier où l'unité écrit sa sortie.

start laisse en place un serveur qui répond déjà ; restart remplace
toujours le processus, qu'il tourne ou non, puis attend la page de sao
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

from script.erp_common.process import System, tail_file  # noqa: E402
from script.tryton import lib_tryton  # noqa: E402

ROOT = new_path

# Tentatives d'une seconde pour que la page réponde après start : trytond
# charge ses modules avant d'écouter.
START_TRIES = 30

# Ce que la page d'accueil de sao porte, et qu'aucune autre page servie
# sur le port ne porterait.
SAO_SIGNATURE = "tryton-sao"

# État de l'unité -> libellé affiché (clé i18n).
STATE_LABELS = {
    "running": "serving",
    "starting": "started, the page does not answer yet",
    "stopped": "instance not running",
}


def t(key):
    """Traduction si l'outillage TODO est là ; la clé sinon."""
    try:
        from script.todo.todo_i18n import t as _t
    except Exception:
        return key
    return _t(key)


def user_env():
    """XDG_RUNTIME_DIR de systemctl --user quand la session n'en a pas."""
    if os.environ.get("XDG_RUNTIME_DIR"):
        return {}
    return {"XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}


def systemctl(*args):
    """argv de systemctl --user, précédé de env si XDG_RUNTIME_DIR manque."""
    env = user_env()
    prefix = ["env"] + [f"{k}={v}" for k, v in env.items()] if env else []
    return prefix + ["systemctl", "--user", *args]


def serves_sao(html):
    """Vrai si `html` est la page d'accueil de sao."""
    return SAO_SIGNATURE in (html or "")


class Instance:
    """Une instance de développement, tirée du registre."""

    def __init__(self, name, entry):
        self.name = name
        self.entry = entry
        self.unit = entry["unit"]
        self.url = entry["url"]
        self.log = entry["log"]
        self.version = entry.get("version") or "?"


def state(inst, system):
    """running, starting ou stopped, selon l'unité puis la page."""
    code, _out = system.call(systemctl("is-active", "--quiet", inst.unit))
    if code:
        return "stopped"
    if serves_sao(system.http_get(inst.url + "/")):
        return "running"
    return "starting"


def cmd_start(inst, system, sleep=time.sleep):
    if state(inst, system) == "running":
        print(t("Already running: %s") % inst.url)
        return 0
    return _launch(inst, system, "start", sleep)


def cmd_restart(inst, system, sleep=time.sleep):
    """systemctl --user restart : un nouveau processus principal, que
    l'unité tourne ou non ; rend 0 quand la page de sao répond ensuite."""
    return _launch(inst, system, "restart", sleep)


def _launch(inst, system, verb, sleep):
    """Lance `verb` (start ou restart) sur l'unité, puis attend la page de
    sao START_TRIES fois au plus ; rend 0 quand elle répond, 1 sinon."""
    code, out = system.call(systemctl(verb, inst.unit))
    if code:
        print(t("The unit does not start:"))
        print(out.strip())
        return 1
    for attempt in range(START_TRIES):
        if attempt:
            sleep(1)
        if serves_sao(system.http_get(inst.url + "/")):
            print(t("Tryton %s serves %s") % (inst.version, inst.url))
            return 0
    print(t("The unit runs, but %s does not answer.") % inst.url)
    print(
        t("See: %s")
        % f"python3 script/tryton/run.py logs --instance {inst.name}"
    )
    return 1


def cmd_stop(inst, system):
    code, out = system.call(systemctl("stop", inst.unit))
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
            line += f" — {inst.url}, Tryton {inst.version}"
        print(line)
    return 0


def cmd_logs(inst, lines):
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


def _dev_instances(root):
    known = lib_tryton.load_registry(root)
    return {n: e for n, e in known.items() if e.get("mode") == "dev"}


def main(argv=None, root=None, system=None, sleep=time.sleep):
    args = build_parser().parse_args(argv)
    root = root or ROOT
    system = system or System()
    try:
        dev = _dev_instances(root)
    except lib_tryton.RegistryError as e:
        print(t("Tryton registry unreadable: %s") % e)
        return 2
    if args.action == "status" and not args.instance:
        if not dev:
            print(t("No development Tryton instance."))
        return cmd_status(
            [Instance(n, e) for n, e in sorted(dev.items())], system
        )
    if args.instance not in dev:
        print(t("No development instance named %s.") % args.instance)
        return 2
    inst = Instance(args.instance, dev[args.instance])
    if args.action == "status":
        return cmd_status([inst], system)
    if args.action == "logs":
        return cmd_logs(inst, args.lines)
    if args.action == "start":
        return cmd_start(inst, system, sleep)
    if args.action == "restart":
        return cmd_restart(inst, system, sleep)
    return cmd_stop(inst, system)


if __name__ == "__main__":
    sys.exit(main())
