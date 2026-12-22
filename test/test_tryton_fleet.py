#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le parc d'instances Tryton : lister, retirer, système simulé.

Ce qui se garde :
- rien ne part sans --confirm égal au nom, et --dry-run n'exécute rien ni
  ne touche au registre ;
- en développement : l'unité --user désactivée et effacée, la base et son
  compte, le dossier d'état ; en production : les trois unités du
  système, la base, le code, les données, la configuration, le compte ;
- une étape qui échoue garde l'entrée du registre, et une commande qui
  répond que l'objet n'existe plus compte comme faite ;
- un site nginx vers le port et les sauvegardes restent, nommés.
"""

import os
import sys
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from tryton_ops_bench import Banc, Systeme  # noqa: E402

from script.tryton import fleet  # noqa: E402


class Parc(Systeme):
    def __init__(self):
        super().__init__()
        self.sites = []

    def nginx_sites(self, port):
        return self.sites


class Retirer(Banc):
    def setUp(self):
        super().setUp()
        self.sys = Parc()
        self.config_home = self.tmp / "config"
        unites = self.config_home / "systemd" / "user"
        unites.mkdir(parents=True)
        self.unite = unites / "erplibre-tryton-demo.service"
        self.unite.write_text("[Unit]\n")
        os.environ["XDG_CONFIG_HOME"] = str(self.config_home)
        self.addCleanup(os.environ.pop, "XDG_CONFIG_HOME", None)

    def retirer(self, *argv):
        return self.sortie_de(
            fleet.main,
            ["remove", "--instance", "demo", *argv],
            root=str(self.racine),
            system=self.sys,
        )


class TestLigneDeCommande(Retirer):
    """Les refus de main, avant toute commande."""

    def lancer(self, *argv):
        return self.sortie_de(
            fleet.main, list(argv), root=str(self.racine), system=self.sys
        )

    def test_an_unknown_instance_is_refused(self):
        code, sortie = self.lancer(
            "remove", "--instance", "inconnue", "--confirm", "inconnue"
        )
        self.assertEqual(code, 2)
        self.assertIn("inconnue", sortie)
        self.assertEqual(self.sys.appels, [])
        self.assertTrue(self.unite.exists())

    def test_an_unreadable_registry_is_refused(self):
        registre = self.racine / "private" / "tryton" / "instances.json"
        registre.write_text("{pas du json")
        for argv in (
            ["list"],
            ["remove", "--instance", "demo", "--confirm", "demo"],
        ):
            with self.subTest(argv=argv):
                code, sortie = self.lancer(*argv)
                self.assertEqual(code, 2)
                self.assertIn("instances.json", sortie)
        self.assertEqual(self.sys.appels, [])
        self.assertTrue(self.unite.exists())


class TestConfirmation(Retirer):
    def test_without_the_name_nothing_goes(self):
        code, _s = self.retirer("--confirm", "autre")
        self.assertEqual(code, 2)
        self.assertEqual(self.sys.appels, [])
        self.assertTrue(self.etat.exists())

    def test_dry_run_runs_nothing(self):
        code, sortie = self.retirer("--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(self.sys.appels, [])
        self.assertIn("dropdb --if-exists tryton_demo", sortie)
        self.assertIn("demo", self.registre())


class TestDeveloppement(Retirer):
    def test_unit_database_and_state_go(self):
        code, sortie = self.retirer("--confirm", "demo")
        self.assertEqual(code, 0, sortie)
        argvs = self.sys.argvs()
        self.assertIn(
            [
                "systemctl",
                "--user",
                "disable",
                "--now",
                "erplibre-tryton-demo.service",
            ],
            argvs,
        )
        self.assertIn(
            ["sudo", "-u", "postgres", "dropdb", "--if-exists", "tryton_demo"],
            argvs,
        )
        self.assertIn(
            [
                "sudo",
                "-u",
                "postgres",
                "dropuser",
                "--if-exists",
                "tryton_demo",
            ],
            argvs,
        )
        self.assertFalse(self.unite.exists())
        self.assertFalse(self.etat.exists())
        self.assertNotIn("demo", self.registre())

    def test_a_failed_step_keeps_the_record(self):
        self.sys.echecs = {"dropdb": (1, "dropdb: error: invented")}
        code, sortie = self.retirer("--confirm", "demo")
        self.assertEqual(code, 1)
        self.assertIn("invented", sortie)
        self.assertIn("demo", self.registre())

    def test_an_object_already_gone_counts_as_removed(self):
        self.sys.echecs = {
            "disable": (
                1,
                "Unit file erplibre-tryton-demo.service does not exist.",
            )
        }
        code, sortie = self.retirer("--confirm", "demo")
        self.assertEqual(code, 0, sortie)

    def test_backups_are_kept_and_named(self):
        self.sauvegardes().mkdir(parents=True)
        (self.sauvegardes() / "demo-20261221-070000.tar.gz").write_bytes(b"x")
        code, sortie = self.retirer("--confirm", "demo")
        self.assertEqual(code, 0, sortie)
        self.assertIn("private/tryton/backups/demo", sortie)
        self.assertTrue(self.sauvegardes().exists())


class TestProduction(Retirer):
    prod = True

    def test_units_code_data_conf_and_account_go(self):
        self.sys.sites = ["/etc/nginx/sites-available/erplibre"]
        code, sortie = self.retirer("--confirm", "demo")
        self.assertEqual(code, 0, sortie)
        argvs = self.sys.argvs()
        unites = self.entree["units"]
        self.assertIn(
            ["sudo", "systemctl", "disable", "--now", *unites], argvs
        )
        self.assertIn(
            ["sudo", "rm", "-f"]
            + [f"/etc/systemd/system/{u}" for u in unites],
            argvs,
        )
        self.assertIn(
            [
                "sudo",
                "rm",
                "-rf",
                "/opt/erplibre-tryton/demo",
                str(self.donnees),
                "/etc/erplibre-tryton/demo",
            ],
            argvs,
        )
        self.assertIn(["sudo", "userdel", "tryton_demo"], argvs)
        self.assertIn("/etc/nginx/sites-available/erplibre", sortie)
        self.assertNotIn("demo", self.registre())


class TestListe(Retirer):
    def test_list_shows_state_and_version(self):
        code, sortie = self.sortie_de(
            fleet.main, ["list"], root=str(self.racine), system=self.sys
        )
        self.assertEqual(code, 0)
        self.assertIn("demo", sortie)
        self.assertIn("8.0.15", sortie)
        self.assertIn("http://127.0.0.1:8000", sortie)


if __name__ == "__main__":
    unittest.main()
