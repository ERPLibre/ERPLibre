#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Où le moniteur QEMU garde son historique de durées, et où les tests.

Deux défaillances à empêcher. Le moniteur qui crée un `.venv.erplibre` vide
à la racine d'un dépôt sans venv : il y passe pour un venv installé. Un
test qui ouvre le moniteur et ajoute ses installations fictives à
l'historique réel : les moyennes et l'ETA en sont faussées.
"""

import glob
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

import historique_qemu_isole as hqi  # noqa: E402

from script.todo import qemu_install_monitor as mon  # noqa: E402


class Racine(unittest.TestCase):
    """Le moniteur posé dans un dépôt temporaire, sans variable."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.depot = Path(tmp.name) / "depot"
        self.session = Path(tmp.name) / "session"
        self.session.mkdir()
        faux = self.depot / "script" / "todo" / "qemu_install_monitor.py"
        for patch in (
            mock.patch.object(mon, "__file__", str(faux)),
            mock.patch.object(mon, "session_dir", lambda: self.session),
            mock.patch.dict(os.environ),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop(hqi.VARIABLE, None)


class TestTheStatsPath(Racine):
    def test_no_venv_falls_back_and_creates_none(self):
        self.depot.mkdir()
        self.assertEqual(mon._stats_path(), self.session / "stats.json")
        self.assertFalse((self.depot / ".venv.erplibre").exists())

    def test_recording_without_a_venv_creates_none(self):
        self.depot.mkdir()
        mon.record_duration("debian", "13", "amd64", 60)
        self.assertFalse((self.depot / ".venv.erplibre").exists())
        self.assertEqual(len(mon.all_runs()), 1)

    def test_an_existing_venv_holds_the_history(self):
        (self.depot / ".venv.erplibre").mkdir(parents=True)
        self.assertEqual(
            mon._stats_path(),
            self.depot / ".venv.erplibre" / "qemu_install_stats.json",
        )

    def test_the_variable_wins_over_the_venv(self):
        (self.depot / ".venv.erplibre").mkdir(parents=True)
        fichier = self.session / "ailleurs.json"
        os.environ[hqi.VARIABLE] = str(fichier)
        self.assertEqual(mon._stats_path(), fichier)
        mon.record_duration("debian", "13", "amd64", 60)
        self.assertTrue(fichier.exists())
        self.assertEqual(os.listdir(self.depot / ".venv.erplibre"), [], "venv touché")


class TestTheTestHelper(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)

    def test_it_redirects_into_a_temporary_directory_then_removes_it(self):
        os.environ.pop(hqi.VARIABLE, None)
        hqi.setUpModule()
        fichier = os.environ[hqi.VARIABLE]
        repertoire = os.path.dirname(fichier)
        self.assertTrue(os.path.isdir(repertoire))
        self.assertFalse(fichier.startswith(str(RACINE) + os.sep))
        self.assertEqual(mon._stats_path(), Path(fichier))
        hqi.tearDownModule()
        self.assertNotIn(hqi.VARIABLE, os.environ)
        self.assertFalse(os.path.exists(repertoire))

    def test_it_restores_a_value_set_before(self):
        os.environ[hqi.VARIABLE] = "/nulle/part.json"
        hqi.setUpModule()
        self.assertNotEqual(os.environ[hqi.VARIABLE], "/nulle/part.json")
        hqi.tearDownModule()
        self.assertEqual(os.environ[hqi.VARIABLE], "/nulle/part.json")


# Ce qui, dans un fichier de tests, ouvre le moniteur ou touche son
# historique : l'appel direct, ou une classe de base reprise d'un autre
# fichier de tests du moniteur.
OUVRE_LE_MONITEUR = re.compile(
    r"run_monitor\(|\.Monitor\(|record_duration\(|reset_stats\("
    r"|load_stats\(|from test_qemu_monitor_\w+ import"
)


class TestEveryMonitorTestIsIsolated(unittest.TestCase):
    def test_each_file_that_opens_the_monitor_imports_the_helper(self):
        oublies = []
        concernes = 0
        for chemin in sorted(glob.glob(str(RACINE / "test" / "test_*.py"))):
            if os.path.basename(chemin) == os.path.basename(__file__):
                continue
            with open(chemin, encoding="utf-8") as handle:
                source = handle.read()
            if not OUVRE_LE_MONITEUR.search(source):
                continue
            concernes += 1
            if not re.search(
                r"^from historique_qemu_isole import setUpModule,"
                r" tearDownModule",
                source,
                re.MULTILINE,
            ):
                oublies.append(os.path.basename(chemin))
        self.assertGreater(concernes, 0, "le motif ne voit plus rien")
        self.assertEqual(oublies, [], "historique réel exposé")


if __name__ == "__main__":
    unittest.main()
