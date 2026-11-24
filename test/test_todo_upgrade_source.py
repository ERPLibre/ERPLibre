#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""`todo_upgrade_source` : le déroulé lu par étape, et ce qu'il atteint.

Les tests qui lisent la migration de base passent par cette aide : elle
doit rendre tout le déroulé, dans son ordre, et rien de plus.
"""

import inspect
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "test"))

from todo_upgrade_source import (  # noqa: E402
    reachable_methods,
    run_methods,
    run_source,
)

from script.todo.todo_upgrade import TodoUpgrade  # noqa: E402


class ForgedRun:
    """Un déroulé inventé : deux étapes, une aide qui n'en est pas une,
    une étape appelée deux fois et une étape que seule l'aide appelle."""

    def execute_odoo_upgrade(self):
        self._upgrade_head()
        self.helper()
        self._step1_forged()

    def _upgrade_head(self):
        self._begin_step("0 - forged")
        self._bump_forged()

    def _begin_step(self, label):
        print(label)

    def _bump_forged(self):
        return "forged_choice_module"

    def _step1_forged(self):
        self._upgrade_head()
        self.ask("forged_pause_db")

    def helper(self):
        self._bump_behind_helper()

    def _bump_behind_helper(self):
        return None


class ForgedWhole:
    """Un déroulé d'un seul tenant, comme avant tout découpage."""

    def execute_odoo_upgrade(self):
        self.helper()
        return "forged_pause_db"

    def helper(self):
        return None


class TestTheRunOfAForgedClass(unittest.TestCase):
    def test_the_steps_come_in_the_order_of_their_first_call(self):
        self.assertEqual(
            run_methods(ForgedRun),
            [
                "execute_odoo_upgrade",
                "_upgrade_head",
                "_begin_step",
                "_bump_forged",
                "_step1_forged",
            ],
        )

    def test_each_step_is_read_where_it_is_first_called(self):
        # L'étape s'insère devant la ligne de son premier appel : le texte
        # suit l'ordre de l'exécution, pas celui du fichier.
        source = run_source(ForgedRun)
        rangs = [source.index(f"def {nom}(") for nom in run_methods(ForgedRun)]
        self.assertEqual(rangs, sorted(rangs))
        self.assertEqual(source.count("def _upgrade_head("), 1)
        self.assertLess(rangs[-2], source.index("self.helper()"))
        self.assertLess(source.index("self.helper()"), rangs[-1])
        self.assertNotIn("def helper", source)

    def test_a_whole_run_reads_as_its_function(self):
        self.assertEqual(run_methods(ForgedWhole), ["execute_odoo_upgrade"])
        self.assertEqual(
            run_source(ForgedWhole),
            inspect.getsource(ForgedWhole.execute_odoo_upgrade),
        )

    def test_what_is_reachable_crosses_the_helpers(self):
        # `self.ask` n'est pas une méthode de la classe : un attribut
        # qu'une instance reçoit n'en fait pas partie.
        self.assertEqual(
            reachable_methods(cls=ForgedRun),
            {*run_methods(ForgedRun), "helper", "_bump_behind_helper"},
        )


class TestTheRunOfTheMigration(unittest.TestCase):
    def test_the_source_holds_every_step_once(self):
        source = run_source()
        self.assertEqual(run_methods()[0], "execute_odoo_upgrade")
        for nom in run_methods():
            with self.subTest(nom=nom):
                self.assertEqual(source.count(f"def {nom}("), 1)
                corps = inspect.getsource(getattr(TodoUpgrade, nom))
                for ligne in corps.splitlines():
                    self.assertIn(ligne, source)

    def test_the_seven_step_markers_read_in_order(self):
        # `journal_by_step` et la reprise relisent ces libellés : le
        # déroulé les porte tous, dans l'ordre des étapes.
        source = run_source()
        rangs = [
            source.index(marqueur)
            for marqueur in (
                '"0 - Inspect zip"',
                '"1 - Import database from zip"',
                '"2 - Succeed update all addons"',
                '"3 - Clean up database before data migration"',
                '"4 - Upgrade version with OpenUpgrade"',
                '"5 - Cleaning up database after upgrade"',
                '"6 - Migration finished"',
            )
        ]
        self.assertEqual(rangs, sorted(rangs))

    def test_the_questions_beside_the_run_are_reached_not_read(self):
        # Le déroulé APPELLE la remise en ordre de la base et la mesure
        # des pages publiques ; leur corps n'en fait pas partie.
        atteint = reachable_methods()
        source = run_source()
        for nom in ("prompt_database_cleanup", "prompt_smoke_public_url"):
            with self.subTest(nom=nom):
                self.assertIn(nom, atteint)
                self.assertIn(f"self.{nom}(", source)
                self.assertNotIn(f"def {nom}(", source)


if __name__ == "__main__":
    unittest.main()
