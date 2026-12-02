#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Une seule migration à la fois par checkout.

Le checkout n'a qu'une version d'Odoo active et qu'un fichier de
progression : une seconde migration refuse de démarrer tant que la
première tient le verrou, et le verrou part avec le processus qui le tient.
"""

import os
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.append(RACINE)

from script.todo import todo_i18n, todo_upgrade  # noqa: E402

TENIR = """
import sys, time
sys.path.insert(0, {racine!r})
from script.todo.todo_upgrade import migration_lock
with migration_lock({chemin!r}):
    print("tenu", flush=True)
    time.sleep(60)
"""


class TestTheLock(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.chemin = os.path.join(self.dossier.name, "sous", "m.lock")

    def tearDown(self):
        self.dossier.cleanup()

    def tenir_ailleurs(self):
        proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                TENIR.format(racine=RACINE, chemin=self.chemin),
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        self.assertEqual(proc.stdout.readline().strip(), "tenu")
        return proc

    def test_a_second_process_is_refused_and_told_who(self):
        proc = self.tenir_ailleurs()
        try:
            with self.assertRaises(todo_upgrade.MigrationBusy) as ctx:
                with todo_upgrade.migration_lock(self.chemin):
                    pass
            self.assertTrue(ctx.exception.args[0].startswith(str(proc.pid)))
        finally:
            proc.kill()
            proc.wait()

    def test_a_killed_holder_leaves_no_stale_lock(self):
        proc = self.tenir_ailleurs()
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait()
        with todo_upgrade.migration_lock(self.chemin):
            pass

    def test_the_lock_is_released_after_an_exception(self):
        with self.assertRaises(todo_upgrade.MigrationRewind):
            with todo_upgrade.migration_lock(self.chemin):
                raise todo_upgrade.MigrationRewind()
        with todo_upgrade.migration_lock(self.chemin):
            pass


class TestTheMigrationTakesIt(unittest.TestCase):
    def test_a_busy_checkout_does_not_start_the_migration(self):
        upgrade = todo_upgrade.TodoUpgrade.__new__(todo_upgrade.TodoUpgrade)
        corps = mock.Mock()
        with (
            mock.patch.object(
                todo_upgrade,
                "migration_lock",
                side_effect=todo_upgrade.MigrationBusy("123 2026-01-01"),
            ),
            mock.patch("builtins.print"),
        ):
            self.assertFalse(upgrade.run_locked(corps))
        corps.assert_not_called()

    def test_both_entry_points_go_through_the_lock(self):
        for nom in ("execute_odoo_upgrade", "execute_module_upgrade"):
            upgrade = todo_upgrade.TodoUpgrade.__new__(
                todo_upgrade.TodoUpgrade
            )
            with mock.patch.object(
                todo_upgrade.TodoUpgrade, "run_locked", return_value=False
            ) as run_locked:
                getattr(upgrade, nom)()
            run_locked.assert_called_once()

    def test_the_messages_are_translated(self):
        for cle in (
            "Another migration is already running in this checkout",
            "process and start",
            "One checkout runs one migration at a time: use another"
            " checkout to migrate in parallel.",
        ):
            entree = todo_i18n.TRANSLATIONS.get(cle)
            self.assertTrue(entree and entree["fr"] and entree["en"], cle)


if __name__ == "__main__":
    unittest.main()
