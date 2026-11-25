#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Choisir une copie à réinitialiser dans une LISTE, pas de mémoire.

L'aide affichée après une erreur disait « --reset <key> --apply » et laissait
retrouver la clé dans un diff de mille lignes. On la recopie, on se trompe
d'un caractère, et la commande ne fait RIEN sans le dire — une clé qui ne
correspond à aucune copie n'est pas une erreur pour l'outil.

D'où l'option [3] : elle demande les clés à l'outil, les numérote, et lit
« tout ». Ces tests portent sur ce que chaque réponse lance.
"""

import os
import subprocess
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "test"))

from closed_input import closed_after  # noqa: E402

from script.todo import todo_i18n  # noqa: E402
from script.todo.todo_upgrade import TodoUpgrade  # noqa: E402


class PromptCase(unittest.TestCase):
    def setUp(self):
        self.addCleanup(
            setattr, todo_i18n, "_current_lang", todo_i18n._current_lang
        )
        todo_i18n.use_lang("en")

    def run_prompt(self, answers, lst_key=None, auto=False):
        """(commandes lancées, ce que rend la question) après `answers`,
        données au port scripté, qui doit toutes les lire ; ses questions
        `choose` dans `self.asked`, ses `notice` dans `self.notices`. Avec
        `auto`, en mode automatique ; « b » refuse le retour en arrière,
        « t » note l'état montré dans `self.shown`."""
        import contextlib
        import io
        from unittest import mock

        from script.todo import auto_ask, ui
        from script.todo.ui.port import ScriptedPort

        if lst_key is None:
            lst_key = ["website_sale.product", "web.layout", "website_blog.x"]
        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.auto_execute = auto
        upgrade.dct_progression = {}
        upgrade.lst_command_executed = []
        upgrade.write_config = lambda: None
        upgrade.stale_cow_keys = lambda db: lst_key
        self.shown = []
        upgrade.show_migration_status = lambda: self.shown.append(1)
        upgrade.rewind_to_chosen_step = lambda: False
        lst_cmd = []
        upgrade.run_captured = lambda cmd: lst_cmd.append(cmd) or 0
        self.addCleanup(auto_ask.export, False)
        with (
            mock.patch("builtins.input", side_effect=AssertionError),
            contextlib.redirect_stdout(io.StringIO()),
            ui.bind(ScriptedPort(list(answers))) as port,
        ):
            rendu = upgrade.prompt_reset_stale_cow_views("db")
        self.assertEqual(port.answers, [])
        self.asked = [e for e in port.events if e.get("kind") == "choose"]
        self.notices = [e["text"] for e in port.events if "level" in e]
        return lst_cmd, rendu


class TestTheMenu(PromptCase):
    def test_every_key_is_numbered(self):
        # C'est tout l'objet : on ne connaît pas les clés de tête.
        self.run_prompt([""])
        (asked,) = self.asked
        self.assertEqual(
            [(o["key"], o["label"]) for o in asked["options"]][:3],
            [
                ("1", "website_sale.product"),
                ("2", "web.layout"),
                ("3", "website_blog.x"),
            ],
        )

    def test_it_is_a_multiple_choice_without_default(self):
        # Un choix multiple n'a pas de défaut : Entrée ne remet rien.
        self.run_prompt([""])
        (asked,) = self.asked
        self.assertTrue(asked["multi"])
        self.assertIsNone(asked["default"])
        self.assertEqual(
            [o["key"] for o in asked["options"]][3:], ["b", "t", "0"]
        )

    def test_nothing_drifted_asks_nothing(self):
        lst_cmd, rendu = self.run_prompt([], lst_key=[])
        self.assertEqual(lst_cmd, [])
        self.assertFalse(rendu)


class TestWhatEachAnswerRuns(PromptCase):
    def test_a_number_resets_that_key(self):
        lst_cmd, _ = self.run_prompt(["2"])
        self.assertEqual(len(lst_cmd), 1)
        self.assertIn("--reset web.layout", lst_cmd[0])
        self.assertIn("--apply", lst_cmd[0])
        self.assertNotIn("website_sale", lst_cmd[0])

    def test_several_numbers_and_a_range_reset_several_keys(self):
        lst_cmd, _ = self.run_prompt(["1,3"])
        self.assertIn("--reset website_sale.product", lst_cmd[0])
        self.assertIn("--reset website_blog.x", lst_cmd[0])
        self.assertNotIn("web.layout", lst_cmd[0])
        lst_cmd, _ = self.run_prompt(["1-2"])
        self.assertIn("--reset website_sale.product", lst_cmd[0])
        self.assertIn("--reset web.layout", lst_cmd[0])
        self.assertNotIn("website_blog", lst_cmd[0])

    def test_all_resets_them_all(self):
        for mot in ("tout", "all", "*", "1-3"):
            with self.subTest(mot=mot):
                lst_cmd, rendu = self.run_prompt([mot])
                self.assertEqual(len(lst_cmd), 1)
                self.assertIn("--reset all --apply", lst_cmd[0])
                self.assertTrue(rendu)

    def test_enter_resets_nothing(self):
        # Une remise écrase des vues : seul un choix tapé la lance.
        lst_cmd, rendu = self.run_prompt([""])
        self.assertEqual(lst_cmd, [])
        self.assertFalse(rendu)

    def test_zero_and_ctrl_d_reset_nothing(self):
        for reponse in ("0", EOFError()):
            with self.subTest(reponse=reponse):
                lst_cmd, rendu = self.run_prompt([reponse])
                self.assertEqual(lst_cmd, [])
                self.assertFalse(rendu)

    def test_an_invalid_answer_asks_again(self):
        # « a » et « n » étaient « toutes » et « aucune » ; un numéro hors
        # de la liste ne tombe ni sur « toutes » ni sur la première clé.
        for faute in ("a", "n", "99", "zzz"):
            with self.subTest(faute=faute):
                lst_cmd, _ = self.run_prompt([faute, "2"])
                premiere, seconde = self.asked
                self.assertEqual(premiere, seconde)
                self.assertEqual(self.notices, [f"Invalid choice: {faute}"])
                self.assertEqual(len(lst_cmd), 1)
                self.assertIn("--reset web.layout", lst_cmd[0])

    def test_b_and_t_are_the_gate_letters(self):
        lst_cmd, _ = self.run_prompt(["t", "b", ""])
        self.assertEqual(self.shown, [1])
        self.assertEqual(len(self.asked), 3)
        self.assertEqual(lst_cmd, [])


class TestInAutoMode(PromptCase):
    """L'échéance, et l'annulation de la page, valent Entrée : rien."""

    def test_the_deadline_resets_nothing(self):
        with closed_after(1):
            lst_cmd, rendu = self.run_prompt([], auto=True)
        (asked,) = self.asked
        self.assertEqual(asked["timeout_s"], TodoUpgrade.AUTO_DELAY)
        self.assertEqual(lst_cmd, [])
        self.assertFalse(rendu)

    def test_a_cancelled_countdown_resets_nothing(self):
        lst_cmd, rendu = self.run_prompt([""], auto=True)
        self.assertEqual(lst_cmd, [])
        self.assertFalse(rendu)


class TestTheKeysComeFromTheTool(unittest.TestCase):
    """La liste est demandée à l'outil, pas devinée."""

    def test_list_keys_prints_only_keys(self):
        script = os.path.join(
            REPO, "script", "odoo", "migration", "reset_stale_cow_views.py"
        )
        with open(script) as handle:
            source = handle.read()
        self.assertIn("--list-keys", source)
        self.assertIn('print(cow_view["key"])', source)

    def test_a_dead_database_yields_no_key(self):
        # Sans ce garde-fou, un menu vide se lirait comme « rien n'a dérivé ».
        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = {}
        upgrade.lst_command_executed = []
        upgrade.write_config = lambda: None
        upgrade.todo_upgrade_execute = lambda cmd, **kw: (2, cmd, [])
        self.assertEqual(upgrade.stale_cow_keys("nope"), [])

    def test_the_error_prompt_offers_it(self):
        import inspect

        # Le menu d'erreur vit dans `_prompt_on_error`, extrait de
        # `todo_upgrade_execute` quand celui-ci a passé le seuil de
        # complexité. Lire les deux : c'est le CHEMIN d'erreur qu'on
        # éprouve, pas une méthode en particulier.
        source = inspect.getsource(
            TodoUpgrade.todo_upgrade_execute
        ) + inspect.getsource(TodoUpgrade._prompt_on_error)
        self.assertIn("prompt_reset_stale_cow_views", source)
        self.assertIn("Reset one of them onto its module view", source)


class TestTheToolAcceptsWhatWeSend(unittest.TestCase):
    def test_reset_can_be_repeated_and_accepts_all(self):
        done = subprocess.run(
            [
                sys.executable,
                "./script/odoo/migration/reset_stale_cow_views.py",
                "--help",
            ],
            capture_output=True,
            text=True,
            cwd=REPO,
        )
        self.assertEqual(done.returncode, 0)
        self.assertIn("--list-keys", done.stdout)
        self.assertIn("--reset", done.stdout)


if __name__ == "__main__":
    unittest.main()
