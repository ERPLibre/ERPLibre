#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Monter une instance Tryton au dernier correctif épinglé de sa série.

Le venv, uv, PostgreSQL et systemctl sont simulés ; la sauvegarde,
l'épinglage, le registre et le témoin de la base sont de vrais fichiers.
Ce qui se garde :
- un autre --series est refusé avec sa raison, une descente aussi, et
  une instance déjà à l'épinglage ne fait rien ;
- l'ordre : sauvegarde, état du venv gardé, services arrêtés, uv pip
  install, trytond-admin --all sans mot de passe, services relancés ;
  le registre et le témoin suivent la montée ;
- une sauvegarde préalable qui échoue n'arrête rien et ne pose rien ;
- un échec de trytond-admin remet le venv (uv pip sync de l'état gardé)
  et restaure la sauvegarde ; un échec de uv pip install remet le venv
  et relance sans toucher la base ; le registre ne change pas ;
- une erreur imprévue suit le même chemin, sans trace de pile ;
- un « uv pip sync » qui échoue laisse la base et les services arrêtés,
  et nomme l'état gardé ;
- une version illisible est refusée avant la sauvegarde ;
- sao ne change que si sa version change, et l'ancien revient sur échec ;
  un sao absent s'installe ;
- --refresh-pin relève l'épinglage, et un échec lui rend son contenu ;
- en production, trytond-admin tourne sous le compte de l'instance, après
  le réalignement des droits du code, même quand sao ne change pas.
"""

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from tryton_ops_bench import Banc, Systeme  # noqa: E402

from script.erp_common.native import PROBE_VERSIONS  # noqa: E402
from script.tryton import install_native, lib_tryton, upgrade  # noqa: E402

DATE = "20261222-081500"


class Venv(Systeme):
    """Le système simulé, plus un venv dont uv pip install monte trytond
    et que uv pip sync remet à l'état gardé."""

    def __init__(self, pin, trytond):
        super().__init__()
        self.pin = pin
        self.versions = self.jeu(trytond)
        self.garde = None

    def jeu(self, trytond):
        series = self.pin["series"]
        out = {"trytond": trytond, "proteus": f"{series}.3"}
        out.update(
            {f"trytond_{m}": f"{series}.2" for m in self.pin["modules"]}
        )
        out["gunicorn"] = self.pin["gunicorn"]
        return out

    def run(self, argv, env=None, stdin_path=None):
        code, out = super().run(argv, env=env, stdin_path=stdin_path)
        if code:
            return code, out
        if PROBE_VERSIONS in argv:
            noms = argv[argv.index(PROBE_VERSIONS) + 1 :]
            return 0, json.dumps(
                {n: self.versions[n] for n in noms if n in self.versions}
            )
        if argv[1:3] == ["pip", "freeze"]:
            self.garde = dict(self.versions)
            return 0, f"trytond=={self.versions['trytond']}\n"
        if argv[1:3] == ["pip", "install"]:
            self.versions = self.jeu(self.pin["trytond"])
        if argv[1:3] == ["pip", "sync"]:
            self.versions = dict(self.garde)
        return 0, out


class Monter(Banc):
    trytond = "8.0.14"

    def setUp(self):
        super().setUp()
        self.pin = lib_tryton.read_pin(str(self.racine))
        self.sys = Venv(self.pin, self.trytond)
        self.sys.echecs_uniques = True
        self.entree["version"] = self.trytond
        self.ecrire_registre({"demo": self.entree})
        self.sao.mkdir(parents=True, exist_ok=True)
        (self.sao / "package.json").write_text(
            json.dumps({"version": self.entree["sao_version"]})
        )
        uv = Path(install_native.tools_dir()) / "uv-0.13.8" / "uv"
        uv.parent.mkdir(parents=True)
        uv.write_text("")
        self.uv = str(uv)
        # Le Runner des étapes d'install_native (chmod de production) note
        # ses appels dans le même journal que le système simulé.
        self.runner = mock.Mock(dry_run=False)
        self.runner.run.side_effect = self.par_runner

    def par_runner(self, argv, **kw):
        self.sys.appels.append({"argv": list(argv), "env": {}, "stdin": None})
        return 0, ""

    def monter(self, *argv, net=None):
        with mock.patch("time.sleep"):
            return self.sortie_de(
                upgrade.main,
                ["--instance", "demo", *argv],
                root=str(self.racine),
                system=self.sys,
                runner=self.runner,
                net=net,
                now=lambda: DATE,
            )

    def gel(self):
        return self.racine / "private/tryton/upgrades" / f"demo-{DATE}.freeze"

    def indice(self, predicat):
        return self.sys.premier(predicat)

    def uv_pip(self, verbe):
        return lambda a: a[:3] == [self.uv, "pip", verbe]


class TestRefus(Monter):
    def test_another_series_is_refused_with_its_reason(self):
        code, sortie = self.monter("--series", "8.2")
        self.assertEqual(code, 1)
        self.assertIn("8.2", sortie)
        self.assertEqual(self.sys.appels, [])

    def test_a_downgrade_is_refused(self):
        self.sys.versions["trytond"] = "8.0.20"
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIn("8.0.20", sortie)
        self.assertIsNone(self.indice(lambda a: "pg_dump" in a))

    def test_an_unreadable_version_is_refused_before_the_backup(self):
        del self.entree["sao_version"]
        self.ecrire_registre({"demo": self.entree})
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIn("None", sortie)
        self.assertIsNone(self.indice(lambda a: "pg_dump" in a))

    def test_target_of_refuses_an_unreadable_version(self):
        for version in (None, "8.0.15.post1"):
            with self.subTest(version=version):
                with self.assertRaises(upgrade.UpgradeError):
                    upgrade.target_of(
                        dict(self.entree, sao_version=version),
                        self.pin,
                        {"trytond": "8.0.14"},
                    )


class TestLigneDeCommande(Monter):
    """Les refus de main, avant toute commande."""

    def lancer(self, *argv):
        return self.sortie_de(
            upgrade.main,
            list(argv),
            root=str(self.racine),
            system=self.sys,
            runner=self.runner,
            now=lambda: DATE,
        )

    def test_an_unknown_instance_is_refused(self):
        code, sortie = self.lancer("--instance", "inconnue")
        self.assertEqual(code, 2)
        self.assertIn("inconnue", sortie)
        self.assertEqual(self.sys.appels, [])

    def test_an_unreadable_registry_is_refused(self):
        registre = self.racine / "private" / "tryton" / "instances.json"
        registre.write_text("{pas du json")
        code, sortie = self.lancer("--instance", "demo")
        self.assertEqual(code, 2)
        self.assertIn("instances.json", sortie)
        self.assertEqual(self.sys.appels, [])


class TestDejaLa(Monter):
    trytond = "8.0.15"

    def test_nothing_to_do_at_the_pin(self):
        code, sortie = self.monter()
        self.assertEqual(code, 0, sortie)
        self.assertIn("8.0.15", sortie)
        self.assertIsNone(self.indice(lambda a: "pg_dump" in a))
        self.assertIsNone(self.indice(lambda a: "stop" in a))


class TestMontee(Monter):
    def test_the_order_and_the_record(self):
        code, sortie = self.monter()
        self.assertEqual(code, 0, sortie)
        sauvegarde = self.indice(lambda a: a[0] == "pg_dump")
        garde = self.indice(self.uv_pip("freeze"))
        arret = self.indice(lambda a: "stop" in a)
        pose = self.indice(self.uv_pip("install"))
        admin = self.indice(lambda a: a[0].endswith("trytond-admin"))
        depart = self.indice(lambda a: "start" in a)
        self.assertTrue(sauvegarde < garde < arret < pose < admin < depart)
        argv = self.sys.appels[admin]["argv"]
        self.assertEqual(argv[-1], "--all")
        self.assertNotIn("-p", argv)
        self.assertIn("--only-binary", self.sys.appels[pose]["argv"])
        self.assertEqual(self.registre()["demo"]["version"], "8.0.15")
        temoin = json.loads((self.etat / "database.json").read_text())
        self.assertEqual(temoin["versions"]["trytond"], "8.0.15")
        self.assertNotIn("gunicorn", temoin["versions"])
        gel = self.racine / "private" / "tryton" / "upgrades"
        gel = gel / f"demo-{DATE}.freeze"
        self.assertEqual(os.stat(gel).st_mode & 0o777, 0o600)
        self.assertTrue(
            (self.sauvegardes() / f"demo-pre-upgrade-{DATE}.tar.gz").exists()
        )

    def test_a_failed_admin_resyncs_the_venv_and_restores(self):
        self.sys.echecs = {"--all": (1, "trytond-admin: invented error")}
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIn("invented error", sortie)
        synchro = self.indice(self.uv_pip("sync"))
        self.assertIsNotNone(synchro)
        self.assertEqual(
            self.sys.appels[synchro]["argv"][-1],
            str(
                self.racine / "private/tryton/upgrades" / f"demo-{DATE}.freeze"
            ),
        )
        self.assertGreater(self.indice(lambda a: "pg_restore" in a), synchro)
        self.assertEqual(self.sys.versions["trytond"], "8.0.14")
        self.assertEqual(self.registre()["demo"]["version"], "8.0.14")
        self.assertIn(str(self.sauvegardes() / "demo-pre-upgrade-"), sortie)
        self.assertTrue(self.sys.actif)

    def test_a_failed_install_resyncs_and_restarts_without_the_database(self):
        self.sys.echecs = {"install": (1, "uv: no solution")}
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIn("no solution", sortie)
        self.assertIsNotNone(self.indice(self.uv_pip("sync")))
        self.assertIsNone(self.indice(lambda a: "pg_restore" in a))
        self.assertIsNone(
            self.indice(lambda a: a[0].endswith("trytond-admin"))
        )
        self.assertTrue(self.sys.actif)

    def test_a_failed_backup_stops_before_anything(self):
        self.sys.echecs = {"pg_dump": (1, "pg_dump: invented error")}
        code, _sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIsNone(self.indice(lambda a: "stop" in a))
        self.assertIsNone(self.indice(self.uv_pip("install")))
        self.assertEqual(self.registre()["demo"]["version"], "8.0.14")

    def test_an_unexpected_error_rolls_back_and_restarts(self):
        with mock.patch.object(
            upgrade.Work, "admin", side_effect=RuntimeError("invented")
        ):
            code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIn("RuntimeError: invented", sortie)
        self.assertNotIn("Traceback", sortie)
        self.assertIsNotNone(self.indice(self.uv_pip("sync")))
        self.assertEqual(self.sys.versions["trytond"], "8.0.14")
        self.assertTrue(self.sys.actif)
        self.assertEqual(self.registre()["demo"]["version"], "8.0.14")

    def test_a_failed_sync_leaves_the_database_and_services_alone(self):
        self.sys.echecs = {
            "--all": (1, "trytond-admin: invented error"),
            "sync": (1, "uv: invented index error"),
        }
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIn("invented index error", sortie)
        self.assertIn(str(self.gel()), sortie)
        self.assertIn(str(self.sauvegardes() / "demo-pre-upgrade-"), sortie)
        self.assertIsNone(self.indice(lambda a: "pg_restore" in a))
        self.assertIsNone(self.indice(lambda a: "start" in a))
        self.assertFalse(self.sys.actif)
        self.assertEqual(self.registre()["demo"]["version"], "8.0.14")

    def test_a_sync_that_leaves_the_new_trytond_restores_nothing(self):
        # « uv pip sync » rend 0 sans remettre trytond : trytond-admin --all
        # de la restauration migrerait la base au nouveau code.
        self.sys.echecs = {"--all": (1, "trytond-admin: invented error")}
        run = self.sys.run

        def sync_tetu(argv, env=None, stdin_path=None):
            code, out = run(argv, env=env, stdin_path=stdin_path)
            if argv[1:3] == ["pip", "sync"]:
                self.sys.versions["trytond"] = self.pin["trytond"]
            return code, out

        self.sys.run = sync_tetu
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIsNotNone(self.indice(self.uv_pip("sync")))
        self.assertIn(f"{self.pin['trytond']}, ", sortie)
        self.assertIn("8.0.14", sortie)
        self.assertIn(str(self.gel()), sortie)
        self.assertIsNone(self.indice(lambda a: "pg_restore" in a))
        self.assertIsNone(self.indice(lambda a: "start" in a))
        self.assertFalse(self.sys.actif)

    def test_a_failed_rollback_restore_says_so_and_names_the_backup(self):
        # trytond-admin --all échoue aussi sur l'ancien code : la
        # restauration de retour arrière échoue à son tour.
        self.sys.echecs_uniques = False
        self.sys.echecs = {"--all": (1, "trytond-admin: invented error")}
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIsNotNone(self.indice(lambda a: "pg_restore" in a))
        sauvegarde = self.sauvegardes() / f"demo-pre-upgrade-{DATE}.tar.gz"
        attendu = upgrade.t(
            "The rollback restore failed: the services stay stopped and the"
            " database may still be migrated by the new code. Restore %s by"
            " hand before starting them."
        ) % (sauvegarde,)
        self.assertIn(attendu, sortie)
        self.assertTrue(sortie.rstrip().endswith(attendu), sortie)
        self.assertFalse(self.sys.actif)
        dernier = [a for a in self.sys.argvs() if "systemctl" in a][-1]
        self.assertIn("stop", dernier)
        self.assertEqual(self.registre()["demo"]["version"], "8.0.14")

    def test_frozen_version_reads_the_normalized_name(self):
        gel = self.tmp / "gel.freeze"
        gel.write_text("Proteus==8.0.3\ntrytond == 8.0.14\n")
        self.assertEqual(upgrade.frozen_version(gel, "trytond"), "8.0.14")
        self.assertEqual(upgrade.frozen_version(gel, "proteus"), "8.0.3")
        self.assertIsNone(upgrade.frozen_version(gel, "gunicorn"))
        self.assertIsNone(upgrade.frozen_version(self.tmp / "absent", "x"))

    def test_a_missing_uv_stops_before_anything(self):
        os.remove(self.uv)
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIn("install_native.py", sortie)
        self.assertIsNone(self.indice(lambda a: "stop" in a))


class TestSao(Monter):
    def setUp(self):
        super().setUp()
        self.entree["sao_version"] = "8.0.13"
        self.ecrire_registre({"demo": self.entree})
        (self.sao / "package.json").write_text('{"version": "8.0.13"}')

    def nouveau_sao(self, ctx, runner):
        os.makedirs(ctx.sao)
        Path(ctx.sao, "package.json").write_text('{"version": "8.0.14"}')
        return "sao 8.0.14"

    def test_a_new_sao_replaces_the_old_one(self):
        with mock.patch.object(
            install_native, "step_sao", side_effect=self.nouveau_sao
        ):
            code, sortie = self.monter()
        self.assertEqual(code, 0, sortie)
        self.assertIn("8.0.14", (self.sao / "package.json").read_text())
        self.assertFalse(Path(str(self.sao) + ".prev").exists())
        self.assertEqual(self.registre()["demo"]["sao_version"], "8.0.14")

    def test_the_old_sao_comes_back_on_failure(self):
        self.sys.echecs = {"--all": (1, "invented")}
        with mock.patch.object(
            install_native, "step_sao", side_effect=self.nouveau_sao
        ):
            code, _sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIn("8.0.13", (self.sao / "package.json").read_text())

    def test_a_missing_sao_is_installed(self):
        for f in self.sao.iterdir():
            f.unlink()
        self.sao.rmdir()
        with mock.patch.object(
            install_native, "step_sao", side_effect=self.nouveau_sao
        ):
            code, sortie = self.monter()
        self.assertEqual(code, 0, sortie)
        self.assertIn("8.0.14", (self.sao / "package.json").read_text())

    def test_a_failed_move_of_sao_rolls_back(self):
        reel = os.replace

        def deplacer(source, cible):
            if source == str(self.sao):
                raise PermissionError(13, "invented", source)
            return reel(source, cible)

        with mock.patch("os.replace", side_effect=deplacer):
            code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIn("invented", sortie)
        self.assertNotIn("Traceback", sortie)
        self.assertIsNotNone(self.indice(self.uv_pip("sync")))
        self.assertIsNone(self.indice(lambda a: "pg_restore" in a))
        self.assertTrue(self.sys.actif)
        self.assertIn("8.0.13", (self.sao / "package.json").read_text())


class Reseau:
    """PyPI et downloads.tryton.org simulés : trytond 8.0.16 publié."""

    def releases(self, name):
        return ["8.0.0", "8.0.16"] if name == "trytond" else ["8.0.0"]

    def listing(self, series):
        return "tryton-sao-8.0.14.tgz"

    def sha256(self, url):
        return None


class TestRafraichir(Monter):
    trytond = "8.0.15"

    def fichier(self):
        return self.racine / lib_tryton.PIN_JSON

    def test_the_pin_is_refreshed_then_reached(self):
        self.sys.pin = dict(self.sys.pin, trytond="8.0.16")
        code, sortie = self.monter("--refresh-pin", net=Reseau())
        self.assertEqual(code, 0, sortie)
        self.assertIn('"trytond": "8.0.16"', self.fichier().read_text())
        self.assertEqual(self.registre()["demo"]["version"], "8.0.16")

    def test_a_failure_gives_the_pin_back(self):
        avant = self.fichier().read_text()
        self.sys.echecs = {"--all": (1, "invented")}
        self.sys.pin = dict(self.sys.pin, trytond="8.0.16")
        code, _sortie = self.monter("--refresh-pin", net=Reseau())
        self.assertEqual(code, 1)
        self.assertEqual(self.fichier().read_text(), avant)

    def test_an_unexpected_error_gives_the_pin_back(self):
        avant = self.fichier().read_text()
        self.sys.pin = dict(self.sys.pin, trytond="8.0.16")
        with mock.patch.object(
            upgrade.Work, "admin", side_effect=RuntimeError("invented")
        ):
            code, _sortie = self.monter("--refresh-pin", net=Reseau())
        self.assertEqual(code, 1)
        self.assertEqual(self.fichier().read_text(), avant)
        self.assertTrue(self.sys.actif)


class TestProduction(Monter):
    prod = True

    def test_admin_runs_as_the_instance_from_root(self):
        code, sortie = self.monter()
        self.assertEqual(code, 0, sortie)
        admin = self.sys.appel(lambda a: "--all" in a)["argv"]
        self.assertEqual(
            admin[:6], ["sudo", "-u", "tryton_demo", "env", "-C", "/"]
        )
        arret = self.sys.appel(lambda a: "stop" in a)["argv"]
        self.assertEqual(arret[:3], ["sudo", "systemctl", "stop"])

    def test_the_code_is_made_readable_before_admin_without_new_sao(self):
        code, sortie = self.monter()
        self.assertEqual(code, 0, sortie)
        droits = self.indice(lambda a: a[0] == "chmod")
        self.assertIsNotNone(droits)
        self.assertLess(self.indice(self.uv_pip("install")), droits)
        self.assertLess(droits, self.indice(lambda a: "--all" in a))
        self.assertIn(str(self.code), self.sys.appels[droits]["argv"])

    def test_the_rollback_makes_the_code_readable_again(self):
        self.sys.echecs = {"install": (1, "uv: no solution")}
        code, _sortie = self.monter()
        self.assertEqual(code, 1)
        synchro = self.indice(self.uv_pip("sync"))
        droits = [i for i, a in enumerate(self.sys.argvs()) if a[0] == "chmod"]
        self.assertTrue(droits)
        self.assertGreater(droits[-1], synchro)


if __name__ == "__main__":
    unittest.main()
