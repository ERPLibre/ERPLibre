#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les automatisations qui retiennent un modèle disparu, telles que le
pilote les retire avant la mise à jour d'un palier.

Le script du shell se compile dans ses deux modes ; la question vaut oui
par défaut et s'efface quand rien ne retient ; ce qui a été fait est
gardé dans la progression et montré par le rapport ; et le retrait est
réellement appelé avant la mise à jour qui suit OpenUpgrade.
"""

import ast
import unittest
from pathlib import Path
from unittest import mock

from script.odoo.migration import obsolete_model_refs as omr
from script.odoo.migration import report_migration as rm
from script.todo import todo_upgrade as tu
from script.todo.todo_upgrade import TodoUpgrade

PILOTE = (
    Path(__file__).resolve().parent.parent
    / "script"
    / "todo"
    / "todo_upgrade.py"
)


def ligne(**extra):
    r = {
        "table": "base_automation",
        "id": 7,
        "kind": "automated_action",
        "name": "x_refresh_rule",
        "model": "x_gone.model",
        "owner": "x_refresh",
        "active": True,
        "reasons": ["model_gone", "owner_no_code"],
    }
    r.update(extra)
    return r


class FauxPilote:
    def __init__(self, reponse="y"):
        self.reponse = reponse
        self.questions = []
        self.dct_progression = {}
        self.lst_command_executed = []

    def ask(self, prompt, default=""):
        self.questions.append((prompt, default))
        return self.reponse if self.reponse is not None else default

    def write_config(self):
        pass


class TestShellScript(unittest.TestCase):
    def test_both_modes_compile(self):
        compile(omr.build_script(), "scan", "exec")
        script = omr.build_script([("ir_cron", "3")])
        compile(script, "apply", "exec")
        self.assertIn("[['ir_cron', 3]]", script)

    def test_the_script_stays_python_2(self):
        # Odoo 8 à 10 l'exécutent en Python 2.7 : ni f-string, ni
        # annotation.
        script = omr.build_script()
        arbre = ast.parse(script)
        self.assertFalse(
            [n for n in ast.walk(arbre) if isinstance(n, ast.JoinedStr)]
        )
        self.assertIn("from __future__ import print_function", script)

    def test_only_known_tables_are_targets(self):
        self.assertEqual(
            omr.targets_of(
                [
                    ligne(),
                    ligne(table="x_custom_table", id=2),
                    ligne(table="ir_cron", id=4),
                    "illisible",
                ]
            ),
            [("base_automation", 7), ("ir_cron", 4)],
        )


class TestRemoveObsoleteModelRefs(unittest.TestCase):
    def lancer(self, obj, scan, applique=None):
        with mock.patch.object(
            omr, "scan", return_value=scan
        ), mock.patch.object(
            omr, "apply", return_value=applique
        ) as apply, mock.patch(
            "builtins.print"
        ):
            rendu = TodoUpgrade.remove_obsolete_model_refs(
                obj, "x_base_13", "13.0"
            )
        return rendu, apply

    def test_nothing_held_asks_nothing(self):
        obj = FauxPilote()
        rendu, apply = self.lancer(obj, {"rows": [], "unhandled": []})
        self.assertIsNone(rendu)
        self.assertEqual(obj.questions, [])
        apply.assert_not_called()
        # Le contrôle laisse une trace même vide : le rapport le montre.
        rec = obj.dct_progression["obsolete_model_refs"]["x_base_13"]
        self.assertEqual(
            rec, {"version": "13.0", "rows": [], "unhandled": [], "error": ""}
        )
        self.assertIn("0/0 removed", obj.lst_command_executed[-1])

    def test_rows_are_removed_by_default_and_recorded(self):
        obj = FauxPilote(reponse=None)
        rendu, apply = self.lancer(
            obj,
            {"rows": [ligne(), ligne(table="ir_cron", id=9)], "unhandled": []},
            {"removed": [["base_automation", 7], ["ir_cron", 9]]},
        )
        self.assertEqual(obj.questions[0][1], "y")
        apply.assert_called_once_with(
            "x_base_13", [("base_automation", 7), ("ir_cron", 9)]
        )
        self.assertEqual([r["action"] for r in rendu], ["removed", "removed"])
        rec = obj.dct_progression["obsolete_model_refs"]["x_base_13"]
        self.assertEqual(rec["version"], "13.0")
        self.assertEqual(len(rec["rows"]), 2)
        self.assertIn("2/2 removed", obj.lst_command_executed[-1])

    def test_a_refusal_is_recorded_and_nothing_is_removed(self):
        obj = FauxPilote(reponse="n")
        rendu, apply = self.lancer(obj, {"rows": [ligne()], "unhandled": []})
        apply.assert_not_called()
        self.assertEqual(rendu[0]["action"], "declined")

    def test_a_row_another_key_holds_is_failed_with_its_error(self):
        obj = FauxPilote()
        rendu, _apply = self.lancer(
            obj,
            {"rows": [ligne(), ligne(table="ir_cron", id=9)], "unhandled": []},
            {
                "removed": [["base_automation", 7]],
                "errors": [["ir_cron", 9, "RestrictViolation"]],
            },
        )
        self.assertEqual(rendu[1]["action"], "failed")
        self.assertEqual(rendu[1]["error"], "RestrictViolation")

    def test_a_failed_check_is_said_not_hidden(self):
        obj = FauxPilote()
        with mock.patch.object(
            omr, "scan", side_effect=RuntimeError("no report")
        ), mock.patch("builtins.print"):
            self.assertFalse(
                TodoUpgrade.remove_obsolete_model_refs(
                    obj, "x_base_13", "13.0"
                )
            )
        rec = obj.dct_progression["obsolete_model_refs"]["x_base_13"]
        self.assertEqual(rec["error"], "no report")

    def test_an_unhandled_table_is_recorded_without_a_question(self):
        obj = FauxPilote()
        bloque = {
            "table": "x_custom_table",
            "column": "model_id",
            "target": "ir_model",
            "rows": 2,
        }
        rendu, apply = self.lancer(obj, {"rows": [], "unhandled": [bloque]})
        self.assertIsNone(rendu)
        self.assertEqual(obj.questions, [])
        self.assertEqual(
            obj.dct_progression["obsolete_model_refs"]["x_base_13"][
                "unhandled"
            ],
            [bloque],
        )


class TestWiring(unittest.TestCase):
    def test_removed_before_the_update_that_follows_openupgrade(self):
        texte = PILOTE.read_text(encoding="utf-8")
        retrait = texte.index("self.remove_obsolete_model_refs(")
        mise_a_jour = texte.index(
            "./script/addons/update_addons_all.sh {database_name_upgrade}"
        )
        openupgrade = texte.index("lst_upgrade_odoo[index] = cmd_upgrade")
        self.assertLess(openupgrade, retrait)
        self.assertLess(retrait, mise_a_jour)

    def test_messages_are_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        for cle in [tu.MSG_OBSOLETE_REFS, tu.MSG_OBSOLETE_REFS_ASK]:
            self.assertIn(cle, TRANSLATIONS)
        for cle in list(omr.KIND_LABEL.values()) + list(
            omr.REASON_LABEL.values()
        ):
            self.assertIn(cle, TRANSLATIONS)
        for cle in list(rm.OBSOLETE_REF_ACTION.values()) + [
            rm.OBSOLETE_REFS_INTRO
        ]:
            self.assertIn(cle, TRANSLATIONS)


class TestReport(unittest.TestCase):
    def test_rows_and_section(self):
        progression = {
            "obsolete_model_refs": {
                "x_base_13": {
                    "version": "13.0",
                    "rows": [dict(ligne(), action="removed"), "illisible"],
                    "unhandled": [
                        {
                            "table": "x_custom_table",
                            "column": "model_id",
                            "target": "ir_model",
                            "rows": 2,
                        }
                    ],
                    "error": "",
                }
            }
        }
        lignes = rm.obsolete_model_ref_rows(progression)
        self.assertEqual(
            [r["action"] for r in lignes], ["removed", "unhandled"]
        )
        self.assertEqual(lignes[0]["kind"], "Automated action")
        self.assertEqual(lignes[0]["name"], "#7 x_refresh_rule")
        html = rm.decisions_html(
            {"decisions": {"obsolete_model_refs": lignes}}
        )
        self.assertIn(
            rm.esc(rm.t("Automations removed before the update")), html
        )
        self.assertIn("x_gone.model", html)
        self.assertIn("x_custom_table.model_id", html)

    def test_a_failed_check_is_a_row(self):
        lignes = rm.obsolete_model_ref_rows(
            {
                "obsolete_model_refs": {
                    "x_base_13": {"version": "13.0", "error": "no report"}
                }
            }
        )
        self.assertEqual(lignes[0]["action"], "check_failed")

    def test_an_empty_check_is_a_row_that_counts_for_nothing(self):
        lignes = rm.obsolete_model_ref_rows(
            {
                "obsolete_model_refs": {
                    "x_base_13": {
                        "version": "13.0",
                        "rows": [],
                        "unhandled": [],
                        "error": "",
                    }
                }
            }
        )
        self.assertEqual([r["action"] for r in lignes], ["nothing_found"])
        html = rm.decisions_html(
            {"decisions": {"obsolete_model_refs": lignes}}
        )
        self.assertIn(
            rm.esc(rm.t("Automations removed before the update")) + " (0)",
            html,
        )
        self.assertIn(rm.esc(rm.t("Checked: nothing to remove")), html)
        self.assertNotIn("s-modified", html)

    def test_decisions_carry_the_rows(self):
        self.assertIn(
            '"obsolete_model_refs": obsolete_model_ref_rows(progression)',
            Path(rm.__file__).read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
