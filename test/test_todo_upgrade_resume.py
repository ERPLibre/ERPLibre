#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Reprendre une migration : sans s'arrêter en auto, sur la bonne version.

L'écran de reprise attendait une frappe même en auto-exécution. Et une
reprise après un arrêt en plein palier trouvait le checkout sur la version
de ce palier, alors que les étapes 2 et 3 ouvrent la base d'origine.
"""

import inspect
import os
import sys
import unittest
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)

from script.todo.todo_upgrade import TodoUpgrade  # noqa: E402


class TestTheResumeScreen(unittest.TestCase):
    def test_enter_continues_through_the_auto_aware_reader(self):
        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        progression = {"state_0_install_odoo": True}
        with (
            mock.patch.object(
                upgrade, "resume_context", return_value={"versions": []}
            ),
            mock.patch.object(upgrade, "print_resume"),
            mock.patch.object(upgrade, "ask", return_value="c") as ask,
            mock.patch("builtins.input") as saisie,
        ):
            resultat = upgrade.prompt_resume(progression)
        self.assertEqual(resultat, (progression, False))
        self.assertEqual(ask.call_args.kwargs["default"], "c")
        saisie.assert_not_called()


class TestStepTwoRunsOnTheBaseVersion(unittest.TestCase):
    def test_the_checkout_switches_back_before_step_two(self):
        source = inspect.getsource(TodoUpgrade.execute_odoo_upgrade)
        etape = source.index('msg = "2 - Succeed update all addons"')
        bascule = source.index("self.switch_odoo(odoo_actual_version)", etape)
        # Avant le premier outil de l'étape 2 qui ouvre la base.
        self.assertLess(bascule, source.index("self.update_all_addons(", etape))
        self.assertLess(bascule - etape, 600)


if __name__ == "__main__":
    unittest.main()
