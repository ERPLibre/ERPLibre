#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Intégrité d'une instance ERPNext contre son épinglage.

    python3 script/erpnext/integrity.py --instance erpnext
    python3 script/erpnext/integrity.py --all

ERPNext vit dans des clones git, épinglés chacun sur une étiquette et le
commit qu'elle nomme (conf/supported_version_erpnext.json). Trois
vérifications, chacune ok, warn ou fail :

- apps : sites/apps.txt du bench déclare frappe, erpnext et exactement les
  applications optionnelles de la fiche, et l'épinglage de la série les
  connaît toutes ;
- commits : le HEAD de chaque clone, lu dans ses fichiers .git, est le
  commit épinglé de son application. Un clone en retard sur l'épinglage
  quand la fiche note une étiquette plus ancienne se monte (upgrade.py) :
  warn ; tout autre écart (étiquette déplacée en amont, autre commit
  extrait à la main) : fail ;
- changes : « git status --porcelain --untracked-files=no » de chaque
  clone ne rend rien, aucun fichier suivi modifié. Les fichiers non suivis
  (ressources construites, caches) ne comptent pas. En production, git
  tourne sous le compte de l'instance par « sudo -n », qui ne demande
  jamais de mot de passe : sans sudo, la vérification avertit.

Rien n'est modifié.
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
from script.erpnext import lib_erpnext, ops  # noqa: E402

ROOT = new_path

LABELS = {
    "apps": "Bench apps",
    "commits": "App commits",
    "changes": "Local changes",
}

# Au-delà, une liste d'écarts se résume.
SHOWN = 5


class System(ops.System):
    """Commandes réelles ; les tests en passent un factice."""


def _listed(items):
    shown = ", ".join(items[:SHOWN])
    more = len(items) - SHOWN
    return shown + (f" (+{more})" if more > 0 else "")


def bench_apps(entry):
    """Les applications que sites/apps.txt déclare au bench, None sans
    fichier lisible."""
    path = os.path.join(entry["bench"], "sites", "apps.txt")
    try:
        with open(path, encoding="utf-8") as f:
            return [x.strip() for x in f if x.strip()]
    except OSError:
        return None


def check_apps(entry, pin):
    found = bench_apps(entry)
    if found is None:
        return Result("apps", "fail", t("absent: %s") % "sites/apps.txt")
    wanted = ops.app_names(entry)
    unpinned = [
        a
        for a in wanted
        if a not in ("frappe", "erpnext") and a not in pin["apps"]
    ]
    if unpinned:
        return Result(
            "apps",
            "fail",
            t("not pinned in series %s: %s")
            % (pin["series"], _listed(unpinned)),
        )
    missing = [a for a in wanted if a not in found]
    extra = [a for a in found if a not in wanted]
    if missing:
        return Result("apps", "fail", t("missing: %s") % _listed(missing))
    if extra:
        return Result(
            "apps", "fail", t("not in the registry: %s") % _listed(extra)
        )
    return Result("apps", "ok", ", ".join(found))


def _behind(entry, pin):
    """Vrai si la fiche note, pour frappe ou erpnext, une étiquette plus
    ancienne que celle de l'épinglage : la montée n'a pas encore eu
    lieu."""
    for app, key in (("frappe", "frappe_version"), ("erpnext", "version")):
        have = ops.tag_tuple(entry.get(key))
        want = ops.tag_tuple(lib_erpnext.app_ref(pin, app)["tag"])
        if have and want and have < want:
            return True
    return False


def commit_gaps(entry, pin):
    """[(application, HEAD, commit épinglé)] des clones qui s'écartent de
    l'épinglage ; HEAD vaut "" pour un clone illisible, le commit épinglé
    "" pour une application que l'épinglage n'a pas."""
    gaps = []
    for app in ops.app_names(entry):
        head = ops.head_commit(ops.app_dir(entry, app))
        try:
            want = lib_erpnext.app_ref(pin, app)["commit"]
        except KeyError:
            want = ""
        if head != want:
            gaps.append((app, head, want))
    return gaps


def check_commits(entry, pin):
    gaps = commit_gaps(entry, pin)
    if not gaps:
        return Result(
            "commits",
            "ok",
            t("%d clones at their pinned commit (frappe %s, erpnext %s)")
            % (
                len(ops.app_names(entry)),
                pin["frappe"]["tag"],
                pin["erpnext"]["tag"],
            ),
        )
    shown = [
        f"{app} {head[:7] or '?'} ≠ {want[:7] or '?'}"
        for app, head, want in gaps
    ]
    if all(head for _a, head, _w in gaps) and _behind(entry, pin):
        return Result(
            "commits",
            "warn",
            t("%s: upgrade it (upgrade.py)") % _listed(shown),
        )
    return Result("commits", "fail", _listed(shown))


def status_argv(entry, path):
    """argv de git status du clone `path`, sous le compte de l'instance
    par « sudo -n » en production."""
    argv = ["git", "-C", path, "status", "--porcelain", "--untracked-files=no"]
    if entry.get("mode") == "prod":
        return ["sudo", "-n", "-u", entry["user"], "env", "-C", "/", *argv]
    return argv


def check_changes(entry, system):
    changed, unchecked = [], []
    for app in ops.app_names(entry):
        path = ops.app_dir(entry, app)
        code, out = system.run(status_argv(entry, path))
        if code:
            unchecked.append(app)
            continue
        changed += [
            f"{app}/{line[3:].strip()}"
            for line in out.splitlines()
            if line.strip()
        ]
    if changed:
        return Result("changes", "fail", t("modified: %s") % _listed(changed))
    if unchecked:
        level = "warn" if entry.get("mode") == "prod" else "fail"
        return Result(
            "changes",
            level,
            t("git status does not answer for %s") % _listed(unchecked),
        )
    return Result("changes", "ok", t("no tracked file modified"))


def check_instance(name, entry, pin, system):
    """Les vérifications de l'instance `name`, dans l'ordre d'affichage."""
    return [
        check_apps(entry, pin),
        check_commits(entry, pin),
        check_changes(entry, system),
    ]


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
