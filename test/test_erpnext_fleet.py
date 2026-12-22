#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le parc d'instances ERPNext : les lister, en retirer une.

Un système simulé joue systemctl, MariaDB, rm et userdel. Ce qui se garde :
- rien ne part sans --confirm égal au nom ; --dry-run montre les étapes
  sans rien lancer ni toucher au registre ;
- en développement : l'unité --user désactivée et effacée, la base et les
  comptes MariaDB (celui du site et celui d'administration, sur chaque
  hôte), le dossier d'état ; puis l'entrée du registre ;
- en production : les sept unités, leurs fichiers, la base, le code et le
  dossier personnel, le compte système ; le site nginx et les sauvegardes
  sont nommés, jamais retirés ;
- une étape qui échoue garde l'entrée du registre.
"""

import sys
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from erpnext_ops_bench import Banc  # noqa: E402

from script.erpnext import fleet  # noqa: E402


class Parc(Banc):
    def retirer(self, *argv):
        return self.sortie_de(
            fleet.main,
            ["remove", "--instance", "demo", *argv],
            root=str(self.racine),
            system=self.sys,
        )


class LigneDeCommande(Parc):
    """Les refus de main, avant toute commande."""

    def lancer(self, *argv):
        return self.sortie_de(
            fleet.main, list(argv), root=str(self.racine), system=self.sys
        )

    def casser_registre(self):
        registre = self.racine / "private" / "erpnext" / "instances.json"
        registre.write_text("{pas du json")

    def test_instance_inconnue(self):
        code, sortie = self.lancer(
            "remove", "--instance", "inconnue", "--confirm", "inconnue"
        )
        self.assertEqual(code, 2)
        self.assertIn("inconnue", sortie)
        self.assertEqual(self.sys.appels, [])
        self.assertTrue(self.bench.exists())

    def test_registre_illisible(self):
        self.casser_registre()
        for argv in (
            ["list"],
            ["remove", "--instance", "demo", "--confirm", "demo"],
        ):
            with self.subTest(argv=argv):
                code, sortie = self.lancer(*argv)
                self.assertEqual(code, 2)
                self.assertIn("instances.json", sortie)
        self.assertEqual(self.sys.appels, [])
        self.assertTrue(self.bench.exists())


class EnDeveloppement(Parc):
    def test_confirmation(self):
        code, _sortie = self.retirer("--confirm", "autre")
        self.assertEqual(code, 2)
        self.assertEqual(self.sys.appels, [])
        self.assertIn("demo", self.registre())

    def test_essai_a_blanc(self):
        code, sortie = self.retirer("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("DROP DATABASE IF EXISTS `erpnext_demo`", sortie)
        self.assertEqual(self.sys.appels, [])
        self.assertTrue(self.etat.exists())

    def test_retrait(self):
        code, sortie = self.retirer("--confirm", "demo")
        self.assertEqual(code, 0, sortie)
        self.assertNotIn("demo", self.registre())
        self.assertFalse(self.etat.exists())
        sql = self.sys.appel(lambda a: "mariadb" in a)["argv"][-1]
        for compte in ("erpnext_demo", "erpnext_demo_admin"):
            for hote in ("localhost", "127.0.0.1", "%"):
                self.assertIn(f"'{compte}'@'{hote}'", sql)
        desactive = self.sys.appel(lambda a: "disable" in a)["argv"]
        self.assertIn("--user", desactive)
        self.assertIn("erplibre-erpnext-demo.service", desactive)

    def test_echec_garde_le_registre(self):
        self.sys.echecs["DROP"] = (1, "Access denied")
        code, sortie = self.retirer("--confirm", "demo")
        self.assertEqual(code, 1)
        self.assertIn("demo", self.registre())

    def test_liste(self):
        code, sortie = self.sortie_de(
            fleet.main, ["list"], root=str(self.racine), system=self.sys
        )
        self.assertEqual(code, 0)
        self.assertIn("demo", sortie)
        self.assertIn("http://127.0.0.1:8000", sortie)


class EnProduction(Parc):
    prod = True

    def test_retrait(self):
        self.sys.sites_nginx = ["/etc/nginx/sites-enabled/demo"]
        self.sauvegardes().mkdir(parents=True)
        (self.sauvegardes() / "demo-20261201-010101.tar.gz").write_text("x")
        code, sortie = self.retirer("--confirm", "demo")
        self.assertEqual(code, 0, sortie)
        argvs = self.sys.argvs()
        desactive = next(a for a in argvs if "disable" in a)
        self.assertEqual(
            desactive[:4], ["sudo", "systemctl", "disable", "--now"]
        )
        self.assertEqual(len(desactive), 11)
        rm = next(a for a in argvs if a[:3] == ["sudo", "rm", "-rf"])
        self.assertEqual(
            rm[3:],
            [str(self.tmp / "opt" / "demo"), str(self.tmp / "var" / "demo")],
        )
        self.assertIn(["sudo", "userdel", "erpnext_demo"], argvs)
        self.assertIn("/etc/nginx/sites-enabled/demo", sortie)
        self.assertIn("backups", sortie)
        self.assertTrue(
            (self.sauvegardes() / "demo-20261201-010101.tar.gz").exists()
        )
        self.assertNotIn("demo", self.registre())


if __name__ == "__main__":
    unittest.main()
