#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Écriture atomique de todo_prefs : un échec au milieu de l'écriture laisse
le fichier précédent lisible et ne sème aucun fichier temporaire."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.todo import todo_prefs


class TestPrefsAtomic(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fichier = Path(self._tmp.name) / "todo_prefs.json"
        patcher = mock.patch.object(todo_prefs, "_path", return_value=self.fichier)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_roundtrip(self):
        todo_prefs.set("cle", "valeur")
        self.assertEqual(todo_prefs.get("cle"), "valeur")
        self.assertEqual(os.listdir(self._tmp.name), ["todo_prefs.json"])

    def test_replace_failure_keeps_previous_file(self):
        todo_prefs.set("cle", "avant")
        with mock.patch.object(todo_prefs.os, "replace", side_effect=OSError("disque")):
            todo_prefs.set("cle", "apres")
        self.assertEqual(todo_prefs.load(), {"cle": "avant"})
        self.assertEqual(os.listdir(self._tmp.name), ["todo_prefs.json"])

    def test_write_failure_keeps_previous_file(self):
        todo_prefs.set("cle", "avant")
        with mock.patch.object(todo_prefs.os, "fsync", side_effect=OSError("disque")):
            todo_prefs.set("cle", "apres")
        self.assertEqual(todo_prefs.load(), {"cle": "avant"})
        self.assertEqual(os.listdir(self._tmp.name), ["todo_prefs.json"])


if __name__ == "__main__":
    unittest.main()
