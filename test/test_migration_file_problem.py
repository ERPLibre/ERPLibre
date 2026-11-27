#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le fichier de sauvegarde d'une migration, vérifié avant d'être retenu.

Annuler le navigateur de fichiers rendait None, et un chemin tapé de
travers passait tel quel : les deux tombaient dans zipfile sur une trace
Python, et le chemin fautif, déjà enregistré, revenait à chaque reprise.
"""

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.todo.todo_upgrade import migration_file_problem  # noqa: E402


class TestFichierDeMigration(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dossier = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_le_navigateur_annule(self):
        self.assertIsNotNone(migration_file_problem(None))

    def test_une_saisie_vide(self):
        self.assertIsNotNone(migration_file_problem(""))

    def test_un_fichier_absent(self):
        absent = str(self.dossier / "absent.zip")
        probleme = migration_file_problem(absent)
        self.assertIsNotNone(probleme)
        self.assertIn(absent, probleme)

    def test_un_dossier_n_est_pas_un_fichier(self):
        self.assertIsNotNone(migration_file_problem(str(self.dossier)))

    def test_un_fichier_qui_n_est_pas_un_zip(self):
        texte = self.dossier / "sauvegarde.zip"
        texte.write_text("pas une archive")
        self.assertIsNotNone(migration_file_problem(str(texte)))

    def test_une_archive_zip_sert(self):
        archive = self.dossier / "sauvegarde.zip"
        with zipfile.ZipFile(archive, "w") as fichier:
            fichier.writestr("manifest.json", "{}")
        self.assertIsNone(migration_file_problem(str(archive)))


if __name__ == "__main__":
    unittest.main()
