#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Intégrité d'une instance ERPNext contre son épinglage.

Les clones du banc portent leur HEAD dans des fichiers .git ; git status
est simulé. Ce qui se garde :
- clones aux commits épinglés, apps.txt conforme, rien de modifié : ok ;
- un HEAD lu dans une référence ou dans packed-refs compte aussi ;
- un clone en retard quand la fiche note une étiquette plus ancienne :
  warn ; tout autre écart : fail ;
- une application de apps.txt hors de la fiche, ou absente : fail ;
- un fichier suivi modifié : fail ; en production, git status passe par
  sudo -n sous le compte de l'instance, et son silence avertit.
"""

import sys
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from erpnext_ops_bench import Banc  # noqa: E402

from script.erpnext import integrity  # noqa: E402

AUTRE = "fedcba9876543210fedcba9876543210fedcba98"


class Verifier(Banc):
    def niveaux(self):
        return {
            r.key: r.level
            for r in integrity.check_instance(
                "demo", self.entree, self.pin, self.sys
            )
        }

    def lancer(self):
        return self.sortie_de(
            integrity.main,
            ["--instance", "demo"],
            root=str(self.racine),
            system=self.sys,
        )


class EnDeveloppement(Verifier):
    def test_tout_va(self):
        self.assertEqual(
            self.niveaux(), {"apps": "ok", "commits": "ok", "changes": "ok"}
        )
        code, sortie = self.lancer()
        self.assertEqual(code, 0, sortie)

    def test_head_par_reference(self):
        git = self.bench / "apps" / "erpnext" / ".git"
        (git / "HEAD").write_text("ref: refs/heads/version-16\n")
        (git / "packed-refs").write_text(
            f"# pack-refs\n{self.commit_epingle('erpnext')} "
            "refs/heads/version-16\n"
        )
        self.assertEqual(self.niveaux()["commits"], "ok")

    def test_en_retard(self):
        self.poser_head("frappe", AUTRE)
        self.entree["frappe_version"] = "v16.1.0"
        self.assertEqual(self.niveaux()["commits"], "warn")

    def test_commit_inconnu(self):
        self.poser_head("frappe", AUTRE)
        self.assertEqual(self.niveaux()["commits"], "fail")
        code, sortie = self.lancer()
        self.assertEqual(code, 1)
        self.assertIn(AUTRE[:7], sortie)

    def test_application_hors_fiche(self):
        (self.bench / "sites" / "apps.txt").write_text(
            "frappe\nerpnext\ncrm\n"
        )
        self.assertEqual(self.niveaux()["apps"], "fail")

    def test_application_absente(self):
        (self.bench / "sites" / "apps.txt").write_text("frappe\n")
        self.assertEqual(self.niveaux()["apps"], "fail")

    def test_fichier_modifie(self):
        self.sys.git_status["erpnext"] = " M erpnext/hooks.py\n"
        niveaux = self.niveaux()
        self.assertEqual(niveaux["changes"], "fail")


class EnProduction(Verifier):
    prod = True
    apps = ("payments",)

    def test_sous_le_compte(self):
        self.assertEqual(self.niveaux()["changes"], "ok")
        status = [a for a in self.sys.argvs() if "status" in a]
        self.assertEqual(len(status), 3)
        for argv in status:
            self.assertEqual(
                argv[:5], ["sudo", "-n", "-u", "erpnext_demo", "env"]
            )

    def test_sans_sudo(self):
        self.sys.echecs["status"] = (1, "sudo: a password is required")
        self.assertEqual(self.niveaux()["changes"], "warn")


if __name__ == "__main__":
    unittest.main()
