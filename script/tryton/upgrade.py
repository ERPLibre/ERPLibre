#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Monter une instance Tryton au dernier correctif épinglé de sa série.

    python3 script/tryton/upgrade.py --instance tryton [--refresh-pin]

La cible est l'épinglage de la série de l'instance
(conf/supported_version_tryton.json) ; --refresh-pin le relève d'abord par
pin.py update --apply, sur PyPI et downloads.tryton.org. Une série reste
une série : --series qui en nomme une autre est refusé, car Tryton migre
le schéma d'une série à l'autre et peut demander des actions manuelles ;
descendre aussi. Même trytond et même sao que l'épinglage : rien à faire.
Les modules et proteus, épinglés à la série seule, ne font pas une cible :
leurs correctifs publiés à part arrivent avec la montée suivante de
trytond ou de sao, où uv pip install les remonte tous (--upgrade-package).

Une sauvegarde précède tout (pre-upgrade-<date>, backup.py) ; son échec
arrête tout. L'état du venv est gardé par « uv pip freeze ». Puis, services
arrêtés : uv pip install des paquets de la série (install_native, roues
seules), sao remplacé quand sa version change (archive vérifiée par
sha256), en production le code relu par le compte de l'instance (uv écrit
sous l'umask de l'appelant), trytond-admin -d <base> --all, que Tryton
exige à chaque correctif, puis les services relancés et la page de sao
attendue.

Un échec défait ce qui a changé : « uv pip sync » remet le venv à son état
gardé, l'ancien sao revient, l'épinglage relevé reprend son contenu, et la
sauvegarde est restaurée dès que trytond-admin a touché la base. Toute
erreur passe par ce chemin, pas seulement celles que la montée prévoit.
Quand « uv pip sync » échoue, la base n'est pas restaurée et les services
restent arrêtés : restaurée puis relancée sur le nouveau code, trytond-admin
la remigrerait ; le message nomme l'état gardé et la sauvegarde. Un sync
qui rend 0 sans remettre trytond à la version gardée, sondée dans le venv,
compte comme un échec. Une restauration de retour arrière qui échoue
laisse aussi les services arrêtés et nomme la sauvegarde à restaurer à la
main : la base peut porter encore le schéma du nouveau code. Le registre
et le témoin de la base ne changent qu'après une montée réussie.
L'état gardé du venv reste dans private/tryton/upgrades/<instance>-<date>
.freeze, en 0600.
"""

import argparse
import json
import os
import shutil
import sys
import time

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.erp_common.native import version_tuple  # noqa: E402
from script.erp_common.steps import Runner, StepError  # noqa: E402
from script.tryton import backup, integrity, lib_tryton, run  # noqa: E402

ROOT = new_path
UPGRADES = os.path.join("private", lib_tryton.ERP, "upgrades")

t = backup.t


class UpgradeError(Exception):
    """La montée ne peut pas continuer ; le message dit pourquoi."""


def context(name, entry, pin):
    """Le contexte d'install_native de l'instance : uv, son
    environnement, packages_argv et step_sao s'en servent. Les chemins de
    la fiche priment sur ceux qu'il déduit."""
    from script.tryton import install_native

    argv = ["--instance", name, "--port", str(entry.get("port") or 8000)]
    argv += ["--series", pin["series"], "--mode", entry.get("mode", "dev")]
    if entry.get("mode") == "prod":
        argv += ["--web", entry.get("web", lib_tryton.WEB_PROXY)]
    args = install_native.build_parser().parse_args(argv)
    ctx = install_native.Context(args, {}, pin)
    ctx.venv = entry["venv"]
    ctx.python = os.path.join(ctx.venv, "bin", "python")
    ctx.config = entry["config"]
    ctx.data = backup.data_dir(entry)
    ctx.state = entry["state_dir"]
    ctx.db_stamp = os.path.join(ctx.state, "database.json")
    ctx.sao = integrity.sao_dir(name, entry)
    if ctx.prod:
        ctx.code = os.path.dirname(ctx.venv)
    return ctx


def _run(system, label, argv, env=None):
    code, out = system.run(argv, env=env)
    if code:
        raise UpgradeError(f"{t(label)} — {out.strip()[-500:]}")
    return out


def _write_private(path, text):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def _record(root, name, **fields):
    registry = os.path.join(root, lib_tryton.REGISTRY)
    known = lib_tryton.load_registry(root)
    known[name].update(fields)
    _write_private(
        registry,
        json.dumps({"instances": known}, indent=4, sort_keys=True) + "\n",
    )


def _readable(version):
    """Le tuple de `version` ; lève UpgradeError quand il ne se lit pas
    (absente, ou suffixe comme « .post1 ») : sans lui, rien ne dit si
    l'épinglage monte ou descend."""
    parsed = version_tuple(version)
    if parsed is None:
        raise UpgradeError(
            t("Version %s unreadable: it cannot be compared.") % version
        )
    return parsed


def target_of(entry, pin, found):
    """« same » quand trytond et sao sont déjà à l'épinglage, sinon
    « up » ; lève UpgradeError pour une descente ou une version illisible.
    Les modules et proteus n'entrent pas dans la comparaison : la série
    seule les épingle."""
    have = found.get("trytond") or entry.get("version") or ""
    sao = entry.get("sao_version")
    if _readable(pin["trytond"]) < _readable(have):
        raise UpgradeError(
            t("The pin (%s) is older than the instance (%s): no downgrade.")
            % (pin["trytond"], have)
        )
    if _readable(pin["sao_version"]) < _readable(sao):
        raise UpgradeError(
            t("The pin (%s) is older than the instance (%s): no downgrade.")
            % (pin["sao_version"], sao)
        )
    same = have == pin["trytond"] and sao == pin["sao_version"]
    return "same" if same else "up"


class Work:
    """Ce que la montée a changé, pour le défaire dans l'ordre inverse."""

    def __init__(self, name, entry, pin, ctx, system, runner, root, stamp):
        self.name, self.entry, self.pin, self.ctx = name, entry, pin, ctx
        self.system, self.runner, self.root = system, runner, root
        self.inst = run.Instance(name, entry)
        self.prod = entry.get("mode") == "prod"
        self.freeze = os.path.join(root, UPGRADES, f"{name}-{stamp}.freeze")
        self.sao_prev = ctx.sao + ".prev"
        self.stopped = False
        self.venv_changed = False
        self.sao_moved = False
        self.db_touched = False

    def keep_venv(self):
        out = _run(
            self.system,
            "Virtualenv state kept",
            [self.ctx.uv, "pip", "freeze", "--python", self.ctx.python],
            env=self.ctx.env(),
        )
        _write_private(self.freeze, out)

    def stop(self):
        code, out = self.system.call(self.inst.systemctl("stop"))
        if code:
            raise UpgradeError(f"{t('Services stopped')} — {out.strip()}")
        self.stopped = True

    def packages(self):
        from script.tryton import install_native

        self.venv_changed = True
        _run(
            self.system,
            "Tryton packages",
            install_native.packages_argv(self.ctx),
            env=self.ctx.env(),
        )
        found = integrity.installed_versions(self.entry, self.pin, self.system)
        got = (found or {}).get("trytond")
        if got != self.pin["trytond"]:
            raise UpgradeError(
                t("trytond answers %s, the pin is %s.")
                % (got or "?", self.pin["trytond"])
            )

    def sao(self):
        """Le nouveau sao, l'ancien gardé à côté le temps de la montée. Un
        sao absent s'installe, sans rien à garder."""
        from script.tryton import install_native

        if integrity.sao_version(self.ctx.sao) == self.pin["sao_version"]:
            return
        try:
            shutil.rmtree(self.sao_prev, ignore_errors=True)
            if os.path.isdir(self.ctx.sao):
                os.replace(self.ctx.sao, self.sao_prev)
                self.sao_moved = True
            install_native.step_sao(self.ctx, self.runner)
        except StepError as e:
            raise UpgradeError(f"{e} {e.detail}".strip())
        except OSError as e:
            raise UpgradeError(f"{t('sao web client')} — {e}")

    def permissions(self):
        """En production, le code et le Python d'uv réalignés pour le
        compte de l'instance (native_prod.step_permissions) : uv et sao
        écrivent sous l'umask de l'appelant, qu'un umask 027 ou 077
        fermerait à trytond-admin et aux services."""
        from script.tryton import native_prod

        if not self.prod:
            return
        try:
            native_prod.step_permissions(self.ctx, self.runner)
        except StepError as e:
            raise UpgradeError(f"{e} {e.detail}".strip())

    def admin(self):
        """trytond-admin --all : le schéma et les données de chaque module
        activé, au code installé. Sans -p ni base neuve, il ne lit pas de
        mot de passe."""
        e = self.entry
        argv = [
            os.path.join(e["venv"], "bin", "trytond-admin"),
            "-c",
            e["config"],
            "-d",
            e["db_name"],
            "--all",
        ]
        if self.prod:
            argv = ["sudo", "-u", e["user"], "env", "-C", "/", *argv]
        self.db_touched = True
        _run(self.system, "Database updated", argv)

    def start(self, sleep):
        self.stopped = False
        if run.cmd_start(self.inst, self.system, sleep):
            raise UpgradeError(t("The services do not serve sao."))

    def done(self):
        shutil.rmtree(self.sao_prev, ignore_errors=True)

    def venv_matches_freeze(self):
        """Vrai quand trytond, sondé dans le venv, est à la version que
        l'état gardé note. Un code 0 de « uv pip sync » ne le prouve pas, et
        trytond-admin --all de la restauration migrerait la base au code
        resté en place ; une version absente de l'état gardé ou que le venv
        ne donne pas ne prouve rien non plus, et rend faux."""
        want = frozen_version(self.freeze, "trytond")
        found = integrity.installed_versions(self.entry, self.pin, self.system)
        got = (found or {}).get("trytond")
        if want and got == want:
            return True
        print(
            f"{t('Virtualenv not put back')} — "
            + t("trytond answers %s, the kept state has %s.")
            % (got or "?", want or "?")
        )
        return False

    def rollback(self):
        """Le venv et sao reviennent ; la base revient à part (upgrade).
        Rend faux quand « uv pip sync » n'a pas remis le venv, ou que
        trytond n'y est pas revenu à la version gardée : le nouveau code est
        encore en place. Chaque échec s'affiche ; aucun ne lève."""
        venv_back = True
        if self.venv_changed:
            code, out = self.system.run(
                [
                    self.ctx.uv,
                    "pip",
                    "sync",
                    "--python",
                    self.ctx.python,
                    "--only-binary",
                    ":all:",
                    self.freeze,
                ],
                env=self.ctx.env(),
            )
            if code:
                venv_back = False
                print(f"{t('Virtualenv not put back')} — {out.strip()[-500:]}")
            else:
                venv_back = self.venv_matches_freeze()
        if self.sao_moved and os.path.isdir(self.sao_prev):
            try:
                shutil.rmtree(self.ctx.sao, ignore_errors=True)
                os.replace(self.sao_prev, self.ctx.sao)
            except OSError as e:
                print(f"{t('sao web client')} — {e}")
        if self.venv_changed or self.sao_moved:
            try:
                self.permissions()
            except Exception as e:
                print(e)
        return venv_back


def frozen_version(path, name):
    """La version de `name` que le fichier `path` de « uv pip freeze »
    note (ligne « <name>==<version> », nom comparé sous sa forme
    normalisée) ; None quand le fichier ne se lit pas ou ne la porte pas."""
    want = integrity.normalize(name)
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    for line in lines:
        left, sep, version = line.strip().partition("==")
        if sep and integrity.normalize(left.strip()) == want:
            return version.strip() or None
    return None


def write_stamp(work):
    """Le témoin database.json reçoit les versions du venv : relancer
    install_native.py ne refait pas la mise à jour que la montée vient de
    jouer. L'empreinte du mot de passe ne change pas."""
    from script.tryton import install_native

    found = integrity.installed_versions(work.entry, work.pin, work.system)
    names = install_native.distributions(work.pin)
    found = found or {}
    stamp = install_native.read_db_stamp(work.ctx.db_stamp)
    # Les clés du témoin sont les noms qu'install_native sonde, tels quels.
    stamp["versions"] = {
        n: found[integrity.normalize(n)]
        for n in names
        if found.get(integrity.normalize(n))
    }
    _write_private(
        work.ctx.db_stamp, json.dumps(stamp, indent=2, sort_keys=True) + "\n"
    )


def upgrade(
    name,
    entry,
    root,
    system,
    stamp,
    runner=None,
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
                "Tryton %s to %s is a series change: the schema migrates and"
                " may need manual steps, it is not done in place. Install an"
                " instance of series %s and move the data there."
            )
            % (current, series, series)
        )
        return 1
    pin_path = os.path.join(root, lib_tryton.PIN_JSON)
    saved_pin = None
    if refresh:
        from script.tryton import pin as pin_tool

        with open(pin_path, encoding="utf-8") as f:
            saved_pin = f.read()
        try:
            old = lib_tryton.read_pin(root, current)
        except lib_tryton.PinError as e:
            print(t("Tryton pin unreadable: %s") % e)
            return 1
        code = pin_tool.cmd_update(root, old, net or pin_tool.Network(), True)
        if code:
            return 1

    def restore_pin():
        if saved_pin is not None:
            with open(pin_path, "w", encoding="utf-8") as f:
                f.write(saved_pin)
            print(t("Pin restored: %s") % lib_tryton.PIN_JSON)

    try:
        pin = lib_tryton.read_pin(root, current)
    except lib_tryton.PinError as e:
        print(t("Tryton pin unreadable: %s") % e)
        restore_pin()
        return 1
    found = integrity.installed_versions(entry, pin, system)
    if found is None:
        print(t("The venv does not answer: %s") % entry["venv"])
        restore_pin()
        return 1
    try:
        if target_of(entry, pin, found) == "same":
            print(
                t("Already at trytond %s, sao %s.")
                % (pin["trytond"], pin["sao_version"])
            )
            print(
                t(
                    "Module patch releases come with the next trytond or sao"
                    " release."
                )
            )
            return 0
    except UpgradeError as e:
        print(t("Upgrade stopped: %s") % e)
        restore_pin()
        return 1
    ctx = context(name, entry, pin)
    work = Work(name, entry, pin, ctx, system, runner or Runner(), root, stamp)
    sleep = sleep or time.sleep
    dest = os.path.join(root, backup.BACKUPS, name)
    backup_path = None
    try:
        if not os.path.exists(ctx.uv):
            raise UpgradeError(
                t("uv %s is missing: run install_native.py again first.")
                % pin["uv_version"]
            )
        backup_path = backup.create(
            name, entry, system, dest, f"pre-upgrade-{stamp}"
        )
        if not backup_path:
            raise UpgradeError(t("The backup failed: nothing was upgraded."))
        print(t("Backup before the upgrade: %s") % backup_path)
        print(
            t("Upgrading %s from %s to %s.")
            % (name, found.get("trytond") or "?", pin["trytond"])
        )
        work.keep_venv()
        work.stop()
        work.packages()
        work.sao()
        work.permissions()
        work.admin()
        work.start(sleep)
    except Exception as e:
        # Toute erreur, prévue ou non, défait ce qui a changé et relance.
        reason = (
            e if isinstance(e, UpgradeError) else f"{type(e).__name__}: {e}"
        )
        print(t("Upgrade stopped: %s") % reason)
        venv_back = work.rollback()
        restore_pin()
        if not venv_back:
            print(
                t(
                    "The services stay stopped and the database is not"
                    " restored: sync the virtualenv by hand (uv pip sync %s),"
                    " then restore %s before starting them."
                )
                % (work.freeze, backup_path or "?")
            )
            return 1
        if work.db_touched and backup_path:
            print(t("Rolling back to the backup…"))
            from script.tryton import restore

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
                print(
                    t(
                        "The rollback restore failed: the services stay"
                        " stopped and the database may still be migrated"
                        " by the new code. Restore %s by hand before"
                        " starting them."
                    )
                    % backup_path
                )
        elif work.stopped or work.venv_changed:
            run.cmd_start(work.inst, system, sleep)
        return 1
    work.done()
    write_stamp(work)
    _record(root, name, version=pin["trytond"], sao_version=pin["sao_version"])
    print(t("Tryton %s upgraded to %s.") % (name, pin["trytond"]))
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


def main(argv=None, root=None, system=None, runner=None, net=None, now=None):
    args = build_parser().parse_args(argv)
    root = root or ROOT
    try:
        known = lib_tryton.load_registry(root)
    except lib_tryton.RegistryError as e:
        print(t("Tryton registry unreadable: %s") % e)
        return 2
    if args.instance not in known:
        print(t("No Tryton instance named %s.") % args.instance)
        return 2
    return upgrade(
        args.instance,
        known[args.instance],
        root,
        system or backup.System(),
        (now or backup._now)(),
        runner=runner,
        refresh=args.refresh_pin,
        series=args.series,
        net=net,
    )


if __name__ == "__main__":
    sys.exit(main())
