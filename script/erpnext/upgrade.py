#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Monter une instance ERPNext aux étiquettes épinglées de sa série.

    python3 script/erpnext/upgrade.py --instance erpnext [--refresh-pin]

La cible est l'épinglage de la série de l'instance
(conf/supported_version_erpnext.json) : l'étiquette et le commit de
frappe, d'erpnext et de chaque application optionnelle du bench.
--refresh-pin le relève d'abord par pin.py update --apply, sur GitHub. Une
série reste une série : --series qui en nomme une autre est refusé, car
frappe migre le schéma d'une version majeure à l'autre par des correctifs
qu'aucun retour arrière ne défait ; descendre aussi. Chaque clone déjà à
son commit épinglé : rien à faire.

Une sauvegarde précède tout (pre-upgrade-<date>, backup.py) ; son échec
arrête tout. Le commit de chaque clone est gardé. Puis, services de frappe
arrêtés et redis du bench servis (ops.Services) : chaque clone qui change
reçoit son étiquette (« git fetch --depth 1 upstream tag <étiquette> »,
le dépôt distant que bench nomme « upstream ») et passe à son commit, que
HEAD doit ensuite porter ; « bench setup requirements » installe les
dépendances Python et JavaScript du nouveau code, « bench --site <site>
migrate » remet le schéma au code, « bench build --force » (et
--production en production) construit les ressources sur place ; les
services repartent et le ping de frappe doit répondre.

Un échec défait ce qui a changé : chaque clone revient à son commit gardé,
puis bench setup requirements et bench build refont l'environnement de
l'ancien code ; l'épinglage relevé reprend son contenu, et la sauvegarde
est restaurée dès que bench migrate a touché la base. Toute erreur passe
par ce chemin, pas seulement celles que la montée prévoit. Quand un clone
ne revient pas à son commit, la base n'est pas restaurée et les services
restent arrêtés : relancée sur le nouveau code, la base restaurée serait
remigrée ; le message nomme les commits gardés et la sauvegarde. Une
restauration de retour arrière qui échoue laisse aussi les services
arrêtés et nomme la sauvegarde à restaurer à la main : la base peut porter
encore le schéma du nouveau code, que l'ancien ne sert pas. Sur ces deux
chemins, les unités de frappe qu'une relance a démarrées sans que le ping
réponde s'arrêtent aussi (ops.Services.release). Le registre et le
témoin des ressources ne changent qu'après une montée réussie.
"""

import argparse
import json
import os
import sys
import time

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.erp_common.steps import t  # noqa: E402
from script.erpnext import backup, lib_erpnext, ops  # noqa: E402

ROOT = new_path

# Nom du dépôt distant de chaque clone du bench : bench clone par
# « git clone <url> --branch <étiquette> --depth 1 --origin upstream ».
REMOTE = "upstream"


class UpgradeError(Exception):
    """La montée ne peut pas continuer ; le message dit pourquoi."""


def _record(root, name, **fields):
    registry = os.path.join(root, lib_erpnext.REGISTRY)
    known = lib_erpnext.load_registry(root)
    known[name].update(fields)
    ops.write_private(
        registry,
        json.dumps({"instances": known}, indent=4, sort_keys=True) + "\n",
    )


def plan_of(entry, pin):
    """[(application, commit actuel, {"tag", "commit"} épinglé)] de chaque
    clone du bench. Lève UpgradeError pour un clone illisible, une
    application que l'épinglage n'a pas, ou une étiquette épinglée plus
    ancienne que celle que la fiche note pour frappe ou erpnext."""
    out = []
    for app in ops.app_names(entry):
        head = ops.head_commit(ops.app_dir(entry, app))
        if not head:
            raise UpgradeError(
                t("%s has no readable clone in the bench.") % app
            )
        try:
            ref = lib_erpnext.app_ref(pin, app)
        except KeyError as e:
            raise UpgradeError(
                t("The pin of series %s has no %s.") % (pin["series"], app)
            ) from e
        out.append((app, head, ref))
    for app, key in (("frappe", "frappe_version"), ("erpnext", "version")):
        have, want = entry.get(key), lib_erpnext.app_ref(pin, app)["tag"]
        parsed = [ops.tag_tuple(v) for v in (have, want)]
        if None in parsed:
            raise UpgradeError(
                t("Version %s unreadable: it cannot be compared.")
                % (have if parsed[0] is None else want)
            )
        if parsed[1] < parsed[0]:
            raise UpgradeError(
                t(
                    "The pin (%s) is older than the instance (%s): no downgrade."
                )
                % (want, have)
            )
    return out


class Work:
    """Ce que la montée a changé, pour le défaire dans l'ordre inverse."""

    def __init__(self, name, entry, pin, ctx, system, sleep):
        self.name, self.entry, self.pin, self.ctx = name, entry, pin, ctx
        self.system = system
        self.services = ops.Services(name, entry, system, sleep)
        self.moved = []
        self.db_touched = False

    def bench(self, message, *args):
        """Lance la commande bench `args` ; lève UpgradeError, `message`
        (déjà traduit) suivi de la fin de la sortie, sur un code non nul."""
        code, out = self.system.run(ops.bench_argv(self.ctx, *args))
        if code:
            raise UpgradeError(f"{message} — {out.strip()[-500:]}")

    def git(self, message, path, *args):
        code, out = self.system.run(ops.git_argv(self.ctx, path, *args))
        if code:
            raise UpgradeError(f"{message} — {out.strip()[-500:]}")

    def checkout(self, app, commit, tag=None):
        """Le clone de `app` à `commit`, son étiquette `tag` récupérée
        d'abord quand elle est donnée ; HEAD doit ensuite le porter."""
        path = ops.app_dir(self.entry, app)
        label = t("Checkout of %s") % app
        if tag:
            self.git(label, path, "fetch", "--depth", "1", REMOTE, "tag", tag)
        self.git(
            label,
            path,
            "-c",
            "advice.detachedHead=false",
            "checkout",
            "--quiet",
            "--detach",
            commit,
        )
        head = ops.head_commit(path)
        if head != commit:
            raise UpgradeError(
                t("%s is at commit %s, the pin %s is commit %s.")
                % (path, head or "?", tag or "-", commit)
            )

    def apps(self, plan):
        for app, head, ref in plan:
            if head == ref["commit"]:
                continue
            self.moved.append((app, head))
            self.checkout(app, ref["commit"], ref["tag"])

    def requirements(self):
        self.bench(
            t("bench setup requirements failed."), "setup", "requirements"
        )

    def migrate(self):
        self.db_touched = True
        self.bench(
            t("bench migrate failed."), "--site", self.ctx.site, "migrate"
        )

    def build(self):
        args = ["build", "--force"]
        if self.ctx.prod:
            args.insert(1, "--production")
        self.bench(t("bench build failed."), *args)

    def rollback(self):
        """Les clones reviennent à leurs commits gardés, puis
        l'environnement et les ressources de l'ancien code ; rend faux
        quand un clone ne revient pas. Chaque échec s'affiche ; aucun ne
        lève."""
        back = True
        for app, commit in reversed(self.moved):
            try:
                self.checkout(app, commit)
            except UpgradeError as e:
                back = False
                print(f"{t('Code not put back')} — {e}")
        if back and self.moved:
            for step in (self.requirements, self.build):
                try:
                    step()
                except UpgradeError as e:
                    print(e)
        return back


def write_assets_stamp(work):
    """En production, le témoin des ressources (native_prod.assets_stamp)
    reçoit les étiquettes du bench : relancer install_native.py ne refait
    pas la construction que la montée vient de jouer."""
    from script.erpnext import native_prod

    if not work.ctx.prod:
        return
    ops.write_private(
        native_prod.assets_stamp(work.ctx),
        json.dumps(
            native_prod.assets_wanted(work.ctx), indent=2, sort_keys=True
        )
        + "\n",
    )


def upgrade(
    name,
    entry,
    root,
    system,
    stamp,
    refresh=False,
    series=None,
    net=None,
    sleep=None,
):
    """Monte `name` à l'épinglage de sa série ; 0 (fait ou rien à faire)
    ou 1."""
    current = entry.get("series")
    if series and series != current:
        print(
            t(
                "ERPNext %s to %s is a series change: frappe migrates the"
                " schema with patches no rollback undoes, it is not done in"
                " place. Install an instance of series %s and restore a"
                " backup there once it is supported."
            )
            % (current, series, series)
        )
        return 1
    pin_path = os.path.join(root, lib_erpnext.PIN_JSON)
    saved_pin = None
    if refresh:
        from script.erpnext import pin as pin_tool

        with open(pin_path, encoding="utf-8") as f:
            saved_pin = f.read()
        code = pin_tool.cmd_update(
            root, current, net or pin_tool.Network(), True
        )
        if code:
            return 1

    def restore_pin():
        if saved_pin is not None:
            with open(pin_path, "w", encoding="utf-8") as f:
                f.write(saved_pin)
            print(t("Pin restored: %s") % lib_erpnext.PIN_JSON)

    try:
        pin = lib_erpnext.read_pin(root, current)
        plan = plan_of(entry, pin)
    except lib_erpnext.PinError as e:
        print(t("ERPNext pin unreadable: %s") % e)
        restore_pin()
        return 1
    except UpgradeError as e:
        print(t("Upgrade stopped: %s") % e)
        restore_pin()
        return 1
    if all(head == ref["commit"] for _a, head, ref in plan):
        print(
            t("Already at frappe %s, erpnext %s.")
            % (pin["frappe"]["tag"], pin["erpnext"]["tag"])
        )
        return 0
    ctx = ops.context(name, entry, pin)
    sleep = sleep or time.sleep
    work = Work(name, entry, pin, ctx, system, sleep)
    dest = os.path.join(root, backup.BACKUPS, name)
    backup_path = None
    try:
        if not os.path.exists(ctx.bench_bin):
            raise UpgradeError(
                t(
                    "frappe-bench %s is missing: run install_native.py again first."
                )
                % pin["bench"]
            )
        backup_path = backup.create(
            name, entry, system, dest, f"pre-upgrade-{stamp}", root=root
        )
        if not backup_path:
            raise UpgradeError(t("The backup failed: nothing was upgraded."))
        print(t("Backup before the upgrade: %s") % backup_path)
        print(
            t("Upgrading %s from erpnext %s to %s.")
            % (name, entry.get("version") or "?", pin["erpnext"]["tag"])
        )
        work.services.stop()
        work.apps(plan)
        work.requirements()
        work.migrate()
        work.build()
        work.services.start()
    except Exception as e:
        # Toute erreur, prévue ou non, défait ce qui a changé et relance.
        reason = (
            e
            if isinstance(e, (UpgradeError, ops.OpsError))
            else f"{type(e).__name__}: {e}"
        )
        print(t("Upgrade stopped: %s") % reason)
        code_back = work.rollback()
        restore_pin()
        if not code_back:
            work.services.release()
            kept = ", ".join(f"{a} {c}" for a, c in work.moved)
            print(
                t(
                    "The services stay stopped and the database is not"
                    " restored: put the clones back by hand (%s), then"
                    " restore %s before starting them."
                )
                % (kept, backup_path or "?")
            )
            return 1
        if work.db_touched and backup_path:
            print(t("Rolling back to the backup…"))
            from script.erpnext import restore

            restored = restore.restore(
                name,
                entry,
                backup_path,
                name,
                system,
                root,
                stamp,
                force=True,
                sleep=sleep,
                restart_on_error=False,
            )
            if restored:
                work.services.release()
                print(
                    t(
                        "The rollback restore failed: the services stay"
                        " stopped and the database may still be migrated"
                        " by the new code. Restore %s by hand before"
                        " starting them."
                    )
                    % backup_path
                )
        else:
            work.services.recover()
        return 1
    write_assets_stamp(work)
    _record(
        root,
        name,
        version=pin["erpnext"]["tag"],
        frappe_version=pin["frappe"]["tag"],
    )
    print(t("ERPNext %s upgraded to %s.") % (name, pin["erpnext"]["tag"]))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
    )
    parser.add_argument("--instance", required=True)
    parser.add_argument("--refresh-pin", action="store_true")
    parser.add_argument("--series")
    return parser


def main(argv=None, root=None, system=None, net=None, now=None, sleep=None):
    args = build_parser().parse_args(argv)
    root = root or ROOT
    try:
        known = lib_erpnext.load_registry(root)
    except lib_erpnext.RegistryError as e:
        print(t("ERPNext registry unreadable: %s") % e)
        return 2
    if args.instance not in known:
        print(t("No ERPNext instance named %s.") % args.instance)
        return 2
    return upgrade(
        args.instance,
        known[args.instance],
        root,
        system or backup.System(),
        (now or backup._now)(),
        refresh=args.refresh_pin,
        series=args.series,
        net=net,
        sleep=sleep,
    )


if __name__ == "__main__":
    sys.exit(main())
