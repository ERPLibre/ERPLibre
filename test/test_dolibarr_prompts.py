#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les questions texte de la configuration Dolibarr."""

import contextlib
import io
import sys
import unittest

sys.argv = ["todo.py"]
from script.dolibarr import setup_config  # noqa: E402
from script.todo import dolibarr_prompts as dp  # noqa: E402


def run(answers, func, *args):
    """Lance func(*args, ask=...) ; rend (résultat, sortie, questions posées)."""
    suite = iter(answers)
    asked = []

    def ask(prompt=""):
        asked.append(prompt)
        return next(suite)

    with contextlib.redirect_stdout(io.StringIO()) as out:
        result = func(*args, ask=ask)
    return result, out.getvalue(), asked


class TestAskConfig(unittest.TestCase):
    def test_enter_keeps_every_default(self):
        initial = setup_config.normalize(setup_config.FICTIVE)
        result, _out, asked = run([""] * 40, dp.ask_config, initial)
        self.assertEqual(setup_config.normalize(initial), result)
        self.assertGreater(len(asked), 10)

    def test_invalid_currency_is_asked_again(self):
        initial = setup_config.normalize(setup_config.FICTIVE)
        # démo, 7 coordonnées, pays, région, puis devise refusée puis bonne.
        answers = [""] * 10 + ["ca", "CAD"] + [""] * 20
        result, out, _ = run(answers, dp.ask_config, initial)
        self.assertEqual("CAD", result["currency"])
        self.assertIn("currency", out)

    def test_official_demo_skips_company_questions(self):
        initial = setup_config.normalize(setup_config.FICTIVE)
        # initiale « none », on choisit « official » (n° 3) : société sautée.
        _r, _o, normal = run([""] * 40, dp.ask_config, initial)
        result, out, asked = run(["3"] + [""] * 40, dp.ask_config, initial)
        self.assertLess(len(asked), len(normal))
        self.assertEqual("official", result["demo"])
        self.assertIn("official", out.lower())

    def test_leaving_official_asks_company_again(self):
        initial = dict(
            setup_config.normalize(setup_config.FICTIVE), demo="official"
        )
        result, _o, asked = run(
            ["1", "Neuve inc."] + [""] * 40, dp.ask_config, initial
        )
        self.assertEqual("none", result["demo"])
        self.assertEqual("Neuve inc.", result["company"]["name"])
        self.assertGreater(len(asked), 10)

    def test_back_returns_none(self):
        initial = setup_config.normalize(setup_config.FICTIVE)
        answers = ["0"]
        result, _o, _a = run(answers, dp.ask_config, initial)
        self.assertIsNone(result)


class TestOverrides(unittest.TestCase):
    def test_override_for_one_vm(self):
        common = setup_config.normalize(setup_config.FICTIVE)
        # oui, VM n°2, le nom puis 15 Entrée, puis non.
        answers = ["y", "2", "", "Autre inc."] + [""] * 15 + ["n"]
        result, _o, _a = run(answers, dp.ask_overrides, ["a", "b"], common)
        self.assertEqual(["b"], list(result))
        self.assertEqual("Autre inc.", result["b"]["company"]["name"])

    def test_invalid_vm_number_is_asked_again(self):
        common = setup_config.normalize(setup_config.FICTIVE)
        answers = ["y", "9", "1", "", "Un inc."] + [""] * 15 + ["n"]
        result, _o, _a = run(answers, dp.ask_overrides, ["a", "b"], common)
        self.assertEqual("Un inc.", result["a"]["company"]["name"])

    def test_no_override_by_default(self):
        common = setup_config.normalize(setup_config.FICTIVE)
        result, _o, _a = run([""], dp.ask_overrides, ["a", "b"], common)
        self.assertEqual({}, result)


if __name__ == "__main__":
    unittest.main()
