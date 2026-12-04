#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le constructeur commun des plans système, sur une arborescence fabriquée
sous un répertoire temporaire."""

import os
import shutil
import sys
import tempfile
import unittest

sys.argv = ["todo.py"]
from script.todo import system_plan as sp  # noqa: E402

CLES = {"ok", "reason", "details", "plan", "files", "warnings", "nix"}
DEST = "/etc/exemple/appli.conf"


class TestResultat(unittest.TestCase):
    def test_rend_les_sept_cles_par_defaut(self):
        res = sp.resultat()
        self.assertEqual(set(res), CLES)
        self.assertEqual(
            res,
            {
                "ok": True,
                "reason": None,
                "details": {},
                "plan": [],
                "files": {},
                "warnings": [],
                "nix": None,
            },
        )

    def test_garde_les_valeurs_donnees(self):
        details = {"soft": 1024}
        res = sp.resultat(
            False,
            "nixos",
            details=details,
            plan=[["true"]],
            files={"/srv/exemple/a": "x"},
            warnings=[{"code": "relogin"}],
            nix="extrait",
        )
        self.assertEqual(set(res), CLES)
        self.assertIs(res["details"], details)
        self.assertEqual(res["plan"], [["true"]])
        self.assertEqual(res["files"], {"/srv/exemple/a": "x"})
        self.assertEqual(res["warnings"], [{"code": "relogin"}])
        self.assertEqual(res["nix"], "extrait")
        self.assertIs(res["ok"], False)
        self.assertEqual(res["reason"], "nixos")

    def test_listes_et_dict_neufs_a_chaque_appel(self):
        a, b = sp.resultat(), sp.resultat()
        for cle in ("details", "plan", "files", "warnings"):
            self.assertIsNot(a[cle], b[cle], cle)
        a["plan"].append(["true"])
        a["details"]["x"] = 1
        self.assertEqual(sp.resultat()["plan"], [])
        self.assertEqual(sp.resultat()["details"], {})


class TestRefus(unittest.TestCase):
    def test_refus_rend_un_plan_vide(self):
        res = sp.refus("pid-1")
        self.assertEqual(set(res), CLES)
        self.assertIs(res["ok"], False)
        self.assertEqual(res["reason"], "pid-1")
        self.assertEqual(res["plan"], [])
        self.assertEqual(res["files"], {})
        self.assertEqual(res["warnings"], [])
        self.assertEqual(res["details"], {})
        self.assertIsNone(res["nix"])

    def test_refus_garde_details_et_avertissements(self):
        details = {"max": 4096}
        res = sp.refus("above", details, [{"code": "w"}])
        self.assertIs(res["details"], details)
        self.assertEqual(res["warnings"], [{"code": "w"}])

    def test_refus_neufs_a_chaque_appel(self):
        a, b = sp.refus("x"), sp.refus("x")
        for cle in ("details", "plan", "files", "warnings"):
            self.assertIsNot(a[cle], b[cle], cle)


class TestFichiers(unittest.TestCase):
    def setUp(self):
        self.racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.racine)
        self.etat = {"racine": self.racine}

    def poser(self, chemin):
        complet = sp.sous(self.racine, chemin)
        os.makedirs(os.path.dirname(complet), exist_ok=True)
        with open(complet, "w") as f:
            f.write("ancien\n")

    def test_sous_place_le_chemin_absolu_sous_la_racine(self):
        self.assertEqual(
            sp.sous("/srv/exemple", "/etc/a.conf"), "/srv/exemple/etc/a.conf"
        )
        self.assertEqual(sp.sous("/", "/etc/a.conf"), "/etc/a.conf")

    def test_existe_lit_sous_la_racine_et_voit_un_lien_casse(self):
        self.assertFalse(sp.existe(self.etat, DEST))
        lien = sp.sous(self.racine, "/etc/lien")
        os.makedirs(os.path.dirname(lien), exist_ok=True)
        os.symlink("/srv/exemple/absent", lien)
        self.assertTrue(sp.existe(self.etat, "/etc/lien"))
        self.poser(DEST)
        self.assertTrue(sp.existe(self.etat, DEST))

    def test_installer_fichier_sans_fichier_existant(self):
        plan, files = sp.installer_fichier(
            self.etat, "/srv/exemple/tmp", "appli.conf", DEST, "x=1\n", "S"
        )
        self.assertEqual(
            plan,
            [
                [
                    "sudo",
                    "install",
                    "-D",
                    "-m",
                    "0644",
                    "/srv/exemple/tmp/appli.conf",
                    DEST,
                ]
            ],
        )
        self.assertEqual(files, {"/srv/exemple/tmp/appli.conf": "x=1\n"})

    def test_installer_fichier_sauve_le_fichier_existant(self):
        self.poser(DEST)
        plan, files = sp.installer_fichier(
            self.etat, "/srv/exemple/tmp", "appli.conf", DEST, "x=1\n", "S"
        )
        self.assertEqual(plan[0], ["sudo", "cp", "-a", DEST, f"{DEST}.bak-S"])
        self.assertEqual(
            plan[1],
            [
                "sudo",
                "install",
                "-D",
                "-m",
                "0644",
                "/srv/exemple/tmp/appli.conf",
                DEST,
            ],
        )
        self.assertEqual(len(plan), 2)
        self.assertEqual(files, {"/srv/exemple/tmp/appli.conf": "x=1\n"})

    def test_racine_par_defaut(self):
        self.assertTrue(sp.existe({}, "/"))


class TestAlias(unittest.TestCase):
    def test_system_swap_garde_ses_noms_prives_en_alias(self):
        from script.todo import system_swap

        self.assertIs(system_swap._sous, sp.sous)
        self.assertIs(system_swap._existe, sp.existe)
        self.assertIs(system_swap._installer_fichier, sp.installer_fichier)


if __name__ == "__main__":
    unittest.main()
