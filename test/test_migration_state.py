#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""L'état d'une migration appartient au checkout, pas au venv.

Un checkout de travail lie souvent le `.venv.erplibre` du principal : y
garder la progression et le verrou les partagerait entre deux migrations.
"""

import os
import subprocess
import sys
import tempfile
import unittest

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.append(RACINE)

from script.analyse import check_migration_quality  # noqa: E402
from script.todo import migration_state, migration_status  # noqa: E402
from script.todo import todo_upgrade  # noqa: E402


class TestTheLegacyFileMoves(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.racine = self.dossier.name

    def tearDown(self):
        self.dossier.cleanup()

    def ecrire(self, chemin, texte="{}"):
        chemin = os.path.join(self.racine, chemin)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w") as fichier:
            fichier.write(texte)
        return chemin

    def test_a_running_migration_keeps_its_progression(self):
        ancien = self.ecrire(migration_state.LEGACY_PROGRESSION, '{"a": 1}')
        neuf = migration_state.adopt_legacy(self.racine)
        self.assertFalse(os.path.exists(ancien))
        with open(neuf) as fichier:
            self.assertEqual(fichier.read(), '{"a": 1}')

    def test_an_existing_new_file_wins(self):
        ancien = self.ecrire(migration_state.LEGACY_PROGRESSION, '{"a": 1}')
        self.ecrire(migration_state.PROGRESSION, '{"b": 2}')
        self.assertIsNone(migration_state.adopt_legacy(self.racine))
        self.assertTrue(os.path.exists(ancien))

    def test_a_linked_venv_belongs_to_another_checkout(self):
        autre = tempfile.TemporaryDirectory()
        self.addCleanup(autre.cleanup)
        os.makedirs(os.path.join(autre.name, ".venv.erplibre"))
        with open(
            os.path.join(autre.name, migration_state.LEGACY_PROGRESSION), "w"
        ) as fichier:
            fichier.write("{}")
        os.symlink(
            os.path.join(autre.name, ".venv.erplibre"),
            os.path.join(self.racine, ".venv.erplibre"),
        )
        self.assertIsNone(migration_state.adopt_legacy(self.racine))
        self.assertFalse(
            os.path.exists(
                os.path.join(self.racine, migration_state.PROGRESSION)
            )
        )


class TestEveryToolReadsTheSameFile(unittest.TestCase):
    def test_the_three_readers_agree(self):
        self.assertEqual(
            todo_upgrade.UPGRADE_DATABASE_CONFIG_LOG,
            migration_state.PROGRESSION,
        )
        self.assertEqual(
            migration_status.DEFAULT_PATH, migration_state.PROGRESSION
        )
        self.assertEqual(
            check_migration_quality.DEFAULT_PROGRESSION,
            migration_state.PROGRESSION,
        )
        self.assertEqual(todo_upgrade.UPGRADE_LOCK, migration_state.LOCK)

    def test_nothing_lives_in_the_venv_any_more(self):
        for chemin in (migration_state.PROGRESSION, migration_state.LOCK):
            self.assertTrue(chemin.startswith("private" + os.sep), chemin)

    def test_git_ignores_the_state(self):
        ignore = subprocess.run(
            ["git", "check-ignore", "-q", migration_state.PROGRESSION],
            cwd=RACINE,
        )
        self.assertEqual(ignore.returncode, 0)


if __name__ == "__main__":
    unittest.main()
