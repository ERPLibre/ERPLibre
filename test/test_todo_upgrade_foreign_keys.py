#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""La réparation des clés étrangères, telle que le pilote l'appelle.

Trois choses : la question vaut oui par défaut et s'efface quand rien
ne manque ; ce qui a été fait est gardé dans la progression, pour le
rapport ; et la réparation est réellement appelée aux deux endroits —
après la restauration, avant chaque clone de palier. Ce dernier point se
lit dans l'arbre syntaxique : un outil écrit et jamais appelé ne fait
rien échouer.
"""

import ast
import os
import unittest
from pathlib import Path
from unittest import mock

from script.odoo.migration import report_migration as rm
from script.todo.todo_upgrade import TodoUpgrade, flag_step

PILOTE = (
    Path(__file__).resolve().parent.parent
    / "script"
    / "todo"
    / "todo_upgrade.py"
)


def cle(**extra):
    fk = {
        "table": "x_lot",
        "column": "cible_id",
        "target": "x_cible",
        "ondelete": "cascade",
        "orphans": 3,
        "removed": 0,
        "action": "delete",
        "applied": False,
    }
    fk.update(extra)
    return fk


class FauxPilote:
    """Un pilote qui répond aux questions et rend des rapports choisis."""

    def __init__(self, scan, applique=None, reponse=None):
        self.scan = scan
        self.applique = applique
        self.reponse = reponse
        self.questions = []
        self.appels = []
        self.dct_progression = {}
        self.lst_command_executed = []
        self.ecritures = 0

    def foreign_keys_report(self, database_name, apply=False):
        self.appels.append((database_name, apply))
        return self.applique if apply else self.scan

    def ask(self, prompt, default=""):
        self.questions.append((prompt, default))
        return default if self.reponse is None else self.reponse

    def write_config(self):
        self.ecritures += 1


class TestTheQuestion(unittest.TestCase):
    def lancer(self, faux):
        with mock.patch("builtins.print"):
            return TodoUpgrade.repair_missing_foreign_keys(faux, "base_x")

    def test_nothing_missing_asks_nothing(self):
        faux = FauxPilote({"missing": []})
        self.assertIsNone(self.lancer(faux))
        self.assertEqual(faux.questions, [])
        self.assertNotIn("foreign_keys_repaired", faux.dct_progression)

    def test_unreadable_report_asks_nothing_and_is_recorded(self):
        faux = FauxPilote(None)
        faux.dct_progression["foreign_keys_repaired"] = {"base_w": []}
        self.assertIs(self.lancer(faux), False)
        self.assertEqual(faux.questions, [])
        dct = faux.dct_progression["foreign_keys_repaired"]
        self.assertEqual(sorted(dct), ["base_w", "base_x"])
        ((ligne,),) = [dct["base_x"]]
        self.assertEqual(ligne["action"], "check_failed")
        self.assertFalse(ligne["applied"])
        self.assertTrue(
            any("check failed" in c for c in faux.lst_command_executed)
        )
        (rangee,) = rm.foreign_key_rows(faux.dct_progression)
        html = rm.foreign_key_row_html(rangee)
        self.assertIn(rm.t("check failed, keys not verified"), html)
        self.assertIn("—", html)

    def test_a_tool_without_json_leaves_an_event(self):
        """L'outil tombé (code 2) n'écrit pas de JSON : le passage à vide
        doit laisser un événement, sinon rien ne dit qu'il a échoué."""
        faux = mock.Mock()
        faux.run_captured.return_value = 2
        base = "base_inventee_sans_rapport"
        self.assertFalse(
            os.path.exists(f"private/migration/foreign_keys_{base}.json")
        )
        with mock.patch("os.path.isfile", return_value=True):
            rapport = TodoUpgrade.foreign_keys_report(faux, base)
        self.assertIsNone(rapport)
        faux.record_event.assert_called_once()
        args = faux.record_event.call_args.args
        self.assertEqual(args[1:3], ("repair_missing_foreign_keys", 2))
        faux.run_tool.assert_not_called()

    def test_default_is_yes_and_the_repair_is_recorded(self):
        applique = {"missing": [cle(removed=3, applied=True)]}
        faux = FauxPilote({"missing": [cle()]}, applique=applique)
        lst = self.lancer(faux)
        ((prompt, defaut),) = faux.questions
        self.assertEqual(defaut, "y")
        self.assertIn(rm.t("Repair them? (Y/n)"), prompt)
        self.assertEqual(faux.appels, [("base_x", False), ("base_x", True)])
        self.assertEqual(
            faux.dct_progression["foreign_keys_repaired"]["base_x"], lst
        )
        self.assertEqual(lst[0]["removed"], 3)
        self.assertTrue(lst[0]["applied"])
        self.assertTrue(
            any(
                "Foreign keys on base_x" in c
                for c in faux.lst_command_executed
            )
        )
        self.assertGreater(faux.ecritures, 0)

    def test_declining_touches_nothing_and_is_recorded(self):
        faux = FauxPilote({"missing": [cle()]}, reponse="n")
        lst = self.lancer(faux)
        self.assertEqual(faux.appels, [("base_x", False)])
        self.assertEqual(lst[0]["action"], "declined")
        self.assertFalse(lst[0]["applied"])

    def test_a_second_database_keeps_the_first(self):
        faux = FauxPilote(
            {"missing": [cle()]}, applique={"missing": [cle(applied=True)]}
        )
        faux.dct_progression["foreign_keys_repaired"] = {"base_w": []}
        self.lancer(faux)
        self.assertEqual(
            sorted(faux.dct_progression["foreign_keys_repaired"]),
            ["base_w", "base_x"],
        )

    def test_the_key_belongs_to_step_1(self):
        self.assertEqual(flag_step("foreign_keys_repaired"), 1)
        self.assertEqual(flag_step("state_1_foreign_keys"), 1)


class TestWhereItIsCalled(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        arbre = ast.parse(PILOTE.read_text(encoding="utf-8"))
        cls.methode = next(
            n
            for n in ast.walk(arbre)
            if isinstance(n, ast.FunctionDef)
            and n.name == "execute_odoo_upgrade"
        )

    def appels(self, nom):
        return [
            n
            for n in ast.walk(self.methode)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == nom
        ]

    def ligne_du_texte(self, fragment):
        for n in ast.walk(self.methode):
            if isinstance(n, ast.Constant) and fragment in str(n.value):
                return n.lineno
        self.fail(fragment)

    def test_after_the_restore_before_the_update(self):
        appels = self.appels("repair_missing_foreign_keys")
        args = {a.args[0].id: a.lineno for a in appels}
        self.assertIn("database_name", args)
        self.assertGreater(
            args["database_name"],
            self.ligne_du_texte("db_restore.py --database"),
        )
        premiere = min(n.lineno for n in self.appels("update_all_addons"))
        self.assertLess(args["database_name"], premiere)

    def test_step_1_is_marked_done_only_when_the_check_ran(self):
        (si,) = [
            n
            for n in ast.walk(self.methode)
            if isinstance(n, ast.If)
            and isinstance(n.test, ast.Compare)
            and isinstance(n.test.left, ast.Call)
            and getattr(n.test.left.func, "attr", "")
            == "repair_missing_foreign_keys"
        ]
        self.assertIsInstance(si.test.ops[0], ast.IsNot)
        self.assertIs(si.test.comparators[0].value, False)
        self.assertIn("state_1_foreign_keys", ast.unparse(si.body[0]))

    def test_before_each_clone_on_the_cloned_database(self):
        appels = self.appels("repair_missing_foreign_keys")
        args = {a.args[0].id: a.lineno for a in appels}
        self.assertIn("last_database_name", args)
        self.assertLess(
            args["last_database_name"], self.ligne_du_texte("db duplicate")
        )


class TestTheReport(unittest.TestCase):
    PROGRESSION = {
        "foreign_keys_repaired": {
            "base_x": [cle(removed=3, applied=True)],
            "base_x_upgrade_17": [cle(action="report", table="x_autre")],
        }
    }

    def test_rows_are_flattened_per_database(self):
        lignes = rm.foreign_key_rows(self.PROGRESSION)
        self.assertEqual(
            [r["database"] for r in lignes], ["base_x", "base_x_upgrade_17"]
        )
        self.assertEqual(rm.foreign_key_rows({}), [])

    def test_decisions_carry_them(self):
        with mock.patch.object(
            rm, "header_demo_chain", return_value=([], [])
        ), mock.patch.object(rm, "is_neutralized", return_value=False):
            d = rm.decisions(self.PROGRESSION, [], [], "src", "dst", 18, [])
        self.assertEqual(len(d["foreign_keys"]), 2)

    def test_the_decisions_section_shows_them(self):
        html = rm.decisions_html(
            {
                "decisions": {
                    "foreign_keys": rm.foreign_key_rows(self.PROGRESSION)
                }
            }
        )
        self.assertIn(rm.t("Foreign keys repaired"), html)
        self.assertIn("x_lot.cible_id", html)
        self.assertIn("x_autre.cible_id", html)
        self.assertIn("class='s-modified'", html, "non créée : surlignée")


if __name__ == "__main__":
    unittest.main()
