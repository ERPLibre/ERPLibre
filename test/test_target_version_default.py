#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""« Vers quelle version migrer ? » : un choix du port, la plus haute par
défaut.

Migrer, c'est presque toujours aller au bout : Entrée vise la version la
plus haute du catalogue, celle que l'écran marque comme le défaut. Elle se
trouve en COMPARANT les versions, pas en lisant le bout de la liste :
l'ordre du catalogue n'est pas une garantie, et « 9.0 » se trie après
« 18.0 » en chaînes. Une version de plus au catalogue déplace le défaut
sans que personne ne touche au code.

[0] et Ctrl+D arrêtent la migration (MigrationStop) avant d'écrire
`target_odoo_version` ; une sauvegarde déjà à la plus haute version n'a
que [0], et l'échéance du mode automatique l'arrête au lieu de reposer la
question sans fin.
"""

import contextlib
import io
import os
import sys
import types
import unittest
from unittest import mock

from script.todo import auto_ask, todo_i18n, todo_upgrade, ui
from script.todo.todo_upgrade import MigrationStop, TodoUpgrade
from script.todo.ui.port import ScriptedPort

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from closed_input import closed_after  # noqa: E402

QUESTION = "Which version do you want to upgrade to?"


class TargetCase(unittest.TestCase):
    def setUp(self):
        self.addCleanup(
            setattr, todo_i18n, "_current_lang", todo_i18n._current_lang
        )
        todo_i18n.use_lang("en")
        self.addCleanup(auto_ask.export, False)

    def upgrade(self, catalogue, auto=False, actual="16.0", **progression):
        """(migration, run, écritures) : une migration qui part d'Odoo
        `actual`, le catalogue `catalogue` ; chaque `write_config` note la
        progression qu'il écrit."""
        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = dict(progression)
        writes = []
        upgrade.write_config = lambda: writes.append(
            dict(upgrade.dct_progression)
        )
        if auto:
            upgrade.auto_execute = True
        run = types.SimpleNamespace(odoo_actual_version=actual)
        versions = ([{"odoo_version": v} for v in catalogue], [], "odoo16.0")
        self.enterContext(
            mock.patch.object(
                todo_upgrade, "get_odoo_version", return_value=versions
            )
        )
        return upgrade, run, writes

    def play(self, answers, catalogue=("17.0", "18.0"), auto=False):
        """(version visée ou MigrationStop, écritures) après `answers`,
        données au port scripté, qui doit toutes les lire ; ses questions
        `choose` dans `self.asked`, ses `notice` dans `self.notices`."""
        upgrade, run, writes = self.upgrade(catalogue, auto)
        with (
            mock.patch("builtins.input", side_effect=AssertionError),
            contextlib.redirect_stdout(io.StringIO()),
            ui.bind(ScriptedPort(list(answers))) as port,
        ):
            try:
                upgrade._upgrade_target(run)
                outcome = run.odoo_target_version
            except MigrationStop:
                outcome = MigrationStop
        self.assertEqual(port.answers, [])
        self.asked = [e for e in port.events if e.get("kind") == "choose"]
        self.notices = [e["text"] for e in port.events if "level" in e]
        return outcome, writes


class TestTheChoice(TargetCase):
    def test_enter_takes_the_highest(self):
        outcome, writes = self.play([""])
        self.assertEqual(outcome, "18.0")
        self.assertEqual(writes, [{"target_odoo_version": "18.0"}])

    def test_a_number_takes_its_version(self):
        outcome, writes = self.play(["1"])
        self.assertEqual(outcome, "17.0")
        self.assertEqual(writes, [{"target_odoo_version": "17.0"}])

    def test_the_shown_name_takes_it_too(self):
        outcome, _ = self.play(["17.0"])
        self.assertEqual(outcome, "17.0")

    def test_the_question_lists_the_versions_and_its_default(self):
        self.play([""])
        (asked,) = self.asked
        self.assertEqual(asked["prompt"], f"💬 {QUESTION}")
        self.assertEqual([o["key"] for o in asked["options"]], ["1", "2", "0"])
        self.assertEqual(asked["default"], "2")
        self.assertIn("18.0", asked["options"][1]["label"])
        self.assertNotIn("timeout_s", asked)

    def test_a_typo_asks_again(self):
        outcome, _ = self.play(["7", "x", "2"])
        self.assertEqual(outcome, "18.0")
        self.assertEqual(len(self.asked), 3)
        self.assertEqual(len(self.notices), 2)

    def test_back_and_ctrl_d_stop_before_writing(self):
        for answer in ("0", EOFError()):
            with self.subTest(answer=answer):
                outcome, writes = self.play([answer])
                self.assertIs(outcome, MigrationStop)
                self.assertEqual(writes, [])

    def test_a_closed_input_stops_without_looping(self):
        with closed_after(1):
            outcome, writes = self.play([])
        self.assertIs(outcome, MigrationStop)
        self.assertEqual(writes, [])


class TestNothingHigher(TargetCase):
    """La sauvegarde est déjà à la plus haute version du catalogue : la
    liste n'a que [0], et rien ne la fait boucler."""

    def test_enter_stops(self):
        outcome, writes = self.play([""], catalogue=("16.0",))
        self.assertIs(outcome, MigrationStop)
        self.assertEqual(writes, [])
        (asked,) = self.asked
        self.assertEqual([o["key"] for o in asked["options"]], ["0"])
        self.assertIsNone(asked["default"])

    def test_the_deadline_stops_instead_of_asking_again(self):
        with closed_after(1):
            outcome, writes = self.play([], catalogue=("16.0",), auto=True)
        self.assertIs(outcome, MigrationStop)
        self.assertEqual(writes, [])


class TestTheCountdown(TargetCase):
    def test_in_auto_mode_the_deadline_takes_the_highest(self):
        with closed_after(1):
            outcome, writes = self.play([], auto=True)
        self.assertEqual(outcome, "18.0")
        self.assertEqual(writes, [{"target_odoo_version": "18.0"}])
        (asked,) = self.asked
        self.assertEqual(asked["timeout_s"], TodoUpgrade.AUTO_DELAY)


class TestAResumeKeepsItsTarget(TargetCase):
    def test_nothing_is_asked(self):
        upgrade, run, writes = self.upgrade(
            ("17.0", "18.0"), target_odoo_version="17.0"
        )
        with ui.bind(ScriptedPort([])) as port:
            upgrade._upgrade_target(run)
        self.assertEqual(run.odoo_target_version, "17.0")
        self.assertEqual((port.events, writes), ([], []))


class TestTheRankItself(TargetCase):
    """Le défaut, joué sur des catalogues : Entrée vise la plus haute,
    comparée en nombres, quel que soit l'ordre du catalogue."""

    def highest(self, catalogue, actual="16.0"):
        upgrade, run, _writes = self.upgrade(catalogue, actual=actual)
        with (
            contextlib.redirect_stdout(io.StringIO()),
            ui.bind(ScriptedPort([""])) as port,
        ):
            upgrade._upgrade_target(run)
        self.assertEqual(port.answers, [])
        return run.odoo_target_version

    def test_a_base_in_12_goes_to_18(self):
        catalogue = ("13.0", "14.0", "15.0", "16.0", "17.0", "18.0")
        self.assertEqual(self.highest(catalogue, actual="12.0"), "18.0")

    def test_it_follows_a_new_version(self):
        # Le jour où 19.0 entre au catalogue, le défaut la suit sans que
        # personne ne touche au code.
        self.assertEqual(self.highest(("17.0", "18.0", "19.0")), "19.0")

    def test_an_unsorted_list_points_at_the_highest(self):
        self.assertEqual(self.highest(("18.0", "17.0")), "18.0")

    def test_versions_compare_as_numbers(self):
        # « 9.0 » se trie après « 18.0 » en chaînes : la comparaison
        # numérique est ce qui évite de proposer une version antérieure.
        self.assertEqual(self.highest(("9.0", "18.0"), actual="8.0"), "18.0")

    def test_a_single_choice(self):
        self.assertEqual(self.highest(("17.0",)), "17.0")


if __name__ == "__main__":
    unittest.main()
