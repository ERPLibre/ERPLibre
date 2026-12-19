#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le fichier des compteurs de navigation du TODO : où il est, comment il
s'écrit.

Chaque menu affiché appelle record(), qui relit le fichier puis le réécrit.
Deux TODO ouverts en même temps, ou une suite de tests lancée pendant qu'on
navigue, se croisent donc sur ce fichier. Une écriture en place laisse voir
un fichier à moitié écrit ; load() le lit comme vide, et le record() suivant
réécrit des compteurs vides par-dessus tout l'historique.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.todo import todo_telemetry as tt


class LEmplacement(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.addCleanup(self.dossier.cleanup)

    def test_the_variable_replaces_the_file(self):
        """Le lanceur unitaire la pose : les menus que les tests affichent
        n'atteignent pas ~/.erplibre."""
        cible = Path(self.dossier.name) / "sous" / "compteurs.json"
        with mock.patch.dict(os.environ, {tt.ENV_FICHIER: str(cible)}):
            self.assertEqual(cible, tt._path())
        self.assertTrue(cible.parent.is_dir())

    def test_without_the_variable_the_file_is_in_the_home(self):
        maison = Path(self.dossier.name)
        env = {"HOME": str(maison)}
        with mock.patch.dict(os.environ, env):
            os.environ.pop(tt.ENV_FICHIER, None)
            self.assertEqual(maison / ".erplibre" / "todo_telemetry.json", tt._path())


class LEcriture(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.dossier = Path(dossier.name)
        self.fichier = self.dossier / "todo_telemetry.json"
        patch = mock.patch.object(tt, "_path", lambda: self.fichier)
        patch.start()
        self.addCleanup(patch.stop)
        tt._save({"paths": {"TODO › Ancien": 7}})

    def test_an_interrupted_write_keeps_the_previous_counters(self):
        """L'écriture passe par un fichier voisin : si le remplacement
        échoue, le fichier en place garde l'ancien contenu entier."""
        with mock.patch.object(tt.os, "replace", side_effect=OSError):
            tt._save({"paths": {}})
        self.assertEqual({"paths": {"TODO › Ancien": 7}}, tt.load())

    def test_nothing_is_left_beside_the_file(self):
        with mock.patch.object(tt.os, "replace", side_effect=OSError):
            tt._save({"paths": {}})
        tt._save({"paths": {"TODO › Nouveau": 1}})
        self.assertEqual(["todo_telemetry.json"], os.listdir(self.dossier))
        self.assertEqual(
            {"paths": {"TODO › Nouveau": 1}},
            json.loads(self.fichier.read_text()),
        )


if __name__ == "__main__":
    unittest.main()
