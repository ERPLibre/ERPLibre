#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les menus dont l'action vise un enregistrement disparu, ramenés à des
dossiers après chaque palier.

La référence « modèle,id » est vérifiée dans la table de son modèle ; une
valeur mal formée ou un modèle inconnu est listé sans être touché. Le
pilote répare sans question et inscrit chaque menu dans `module_actions`.
Quand PostgreSQL répond, le relevé et la réparation s'exercent sur une
petite base inventée. Les modules x_mod, y_mod et leurs menus sont
inventés.
"""

import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from script.odoo.migration import menu_action_repair as mar
from script.odoo.migration import report_migration as rm
from script.todo.todo_upgrade import TodoUpgrade

PILOTE = Path(__file__).resolve().parent.parent / "script" / "todo" / "todo_upgrade.py"
TOUTES = set(mar.ACTION_TABLES.values())


def menu(**extra):
    r = {
        "id": 41,
        "action": "ir.actions.act_window,907",
        "name": "Réglages",
        "xmlid": "x_mod.menu_settings",
        "missing": True,
    }
    r.update(extra)
    return r


class TestParse(unittest.TestCase):
    def test_reference(self):
        self.assertEqual(
            mar.parse_action("ir.actions.act_window,907"),
            ("ir.actions.act_window", 907),
        )
        self.assertEqual(
            mar.parse_action(" ir.actions.server , 12 "), ("ir.actions.server", 12)
        )

    def test_malformed(self):
        for valeur in (
            "",
            None,
            "ir.actions.act_window",
            "x,abc",
            ",12",
            "a,1,2",
            "ir.actions.act_window,0907",
            "ir.actions.act_window,\t907",
        ):
            self.assertIsNone(mar.parse_action(valeur), valeur)


class TestSql(unittest.TestCase):
    def test_only_present_tables_are_checked(self):
        sql = mar.scan_sql({"ir_act_window"})
        self.assertIn("FROM ir_act_window a", sql)
        self.assertNotIn("ir_act_server", sql)
        self.assertIn("m.name::text", sql)

    def test_no_table_gives_null(self):
        self.assertIn("NULL::boolean", mar.scan_sql(set()))

    def test_jsonb_name(self):
        self.assertIn("m.name->>'en_US'", mar.scan_sql(TOUTES, name_jsonb=True))

    def test_both_report_models_share_one_table(self):
        sql = mar.scan_sql(TOUTES)
        self.assertIn("WHEN 'ir.actions.report' THEN", sql)
        self.assertIn("WHEN 'ir.actions.report.xml' THEN", sql)

    def test_apply_keeps_the_read_value(self):
        sql = mar.apply_sql([menu(), menu(id=42, action="ir.actions.server,3")])
        self.assertEqual(
            sql,
            "UPDATE ir_ui_menu SET action = NULL WHERE"
            " (id = 41 AND action = 'ir.actions.act_window,907')"
            " OR (id = 42 AND action = 'ir.actions.server,3');",
        )

    def test_quote_is_escaped(self):
        self.assertIn("'a''b,1'", mar.apply_sql([menu(action="a'b,1")]))


class TestClassify(unittest.TestCase):
    def test_kinds(self):
        menus = [
            menu(),
            menu(id=42, missing=False),
            menu(id=43, action="x.unknown,5", missing=None),
            menu(id=44, action="garbage", missing=None),
            menu(id=45, action="ir.actions.client,8", missing=None),
        ]
        lignes, non_traites = mar.classify(menus, TOUTES - {"ir_act_client"})
        self.assertEqual([r["id"] for r in lignes], [41])
        self.assertEqual(
            [(r["id"], r["reason"]) for r in non_traites],
            [(43, "unknown_model"), (44, "malformed"), (45, "unknown_model")],
        )

    def test_label(self):
        self.assertEqual(mar.label(menu()), "x_mod.menu_settings « Réglages »")
        self.assertEqual(mar.label(menu(xmlid=None, name="")), "#41")


class TestScan(unittest.TestCase):
    def test_no_action_column_reads_nothing_more(self):
        sortie = '{"action": false, "name_type": "character varying", "tables": []}'
        with mock.patch.object(mar, "_psql", return_value=(sortie, "")) as psql:
            rapport = mar.scan("x_base")
        self.assertEqual(rapport, {"rows": [], "unhandled": [], "error": ""})
        psql.assert_called_once()

    def test_error_is_reported(self):
        with mock.patch.object(mar, "_psql", return_value=(None, "boom")):
            self.assertEqual(mar.scan("x_base")["error"], "boom")


class FauxPilote:
    def __init__(self):
        self.dct_progression = {}
        self.lst_command_executed = []

    def write_config(self):
        pass

    note_module_action = TodoUpgrade.note_module_action


class TestPilot(unittest.TestCase):
    def lancer(self, obj, scan, fait=None):
        with (
            mock.patch.object(mar, "scan", return_value=scan),
            mock.patch.object(mar, "apply", return_value=fait) as apply,
            mock.patch("builtins.print"),
        ):
            rendu = TodoUpgrade.repair_menu_actions(obj, "x_base", 9)
        return rendu, apply

    def test_repairs_without_question_and_notes_each_menu(self):
        obj = FauxPilote()
        rendu, apply = self.lancer(
            obj,
            {"rows": [menu()], "unhandled": [], "error": ""},
            {"cleared": [41], "error": ""},
        )
        apply.assert_called_once()
        self.assertEqual(len(rendu), 1)
        self.assertEqual(
            obj.dct_progression["module_actions"],
            [
                {
                    "step": "9.0",
                    "action": "menu_action_cleared",
                    "module": "x_mod",
                    "detail": "x_mod.menu_settings « Réglages » :"
                    " ir.actions.act_window,907",
                }
            ],
        )

    def test_menus_of_one_module_share_one_entry(self):
        obj = FauxPilote()
        self.lancer(
            obj,
            {
                "rows": [
                    menu(),
                    menu(id=42, xmlid="x_mod.menu_other", name="Autre"),
                    menu(id=43, xmlid=None, name="Sans"),
                ],
                "unhandled": [],
                "error": "",
            },
            {"cleared": [41, 42, 43], "error": ""},
        )
        entrees = {
            e["module"]: e["detail"] for e in obj.dct_progression["module_actions"]
        }
        self.assertEqual(set(entrees), {"x_mod", ""})
        self.assertIn("x_mod.menu_settings", entrees["x_mod"])
        self.assertIn("x_mod.menu_other", entrees["x_mod"])
        self.assertIn("#43", entrees[""])

    def test_nothing_to_do(self):
        obj = FauxPilote()
        rendu, apply = self.lancer(
            obj, {"rows": [], "unhandled": [menu(reason="malformed")], "error": ""}
        )
        apply.assert_not_called()
        self.assertEqual(rendu, [])
        self.assertNotIn("module_actions", obj.dct_progression)

    def test_failures(self):
        obj = FauxPilote()
        rendu, _ = self.lancer(obj, {"rows": [], "unhandled": [], "error": "boom"})
        self.assertIs(rendu, False)
        rendu, _ = self.lancer(
            obj,
            {"rows": [menu()], "unhandled": [], "error": ""},
            {"cleared": [], "error": "boom"},
        )
        self.assertIs(rendu, False)
        self.assertNotIn("module_actions", obj.dct_progression)


class TestWiringAndReport(unittest.TestCase):
    def test_run_by_the_repairs_of_every_hop(self):
        corps = PILOTE.read_text(encoding="utf-8").split(
            "    def post_upgrade_repairs(", 1
        )[1]
        corps = corps.split("\n    def ", 1)[0]
        self.assertIn(
            "self.repair_menu_actions(database_name_upgrade, next_version)", corps
        )

    def test_report_label_and_messages_are_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        libelle = rm.MODULE_ACTION_LABEL["menu_action_cleared"]
        lignes = rm.module_action_rows(
            {
                "module_actions": [
                    {"step": "9.0", "action": "menu_action_cleared", "module": "x_mod"}
                ]
            }
        )
        self.assertEqual(lignes[0]["label"], libelle)
        for cle in (
            libelle,
            "Cannot check the menu actions of",
            "is a menu action the tool cannot check",
            "Menu action repair failed, nothing changed",
            "no longer exists, the menu becomes a folder",
        ):
            self.assertIn(cle, TRANSLATIONS)
            self.assertEqual(set(TRANSLATIONS[cle]), {"fr", "en"})


def _psql_disponible():
    try:
        return (
            subprocess.run(
                ["psql", "-X", "-w", "-d", "postgres", "-tAc", "SELECT 1"],
                capture_output=True,
                timeout=10,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


SCHEMA = """
CREATE TABLE ir_act_window (id int PRIMARY KEY);
CREATE TABLE ir_act_server (id int PRIMARY KEY);
CREATE TABLE ir_act_report_xml (id int PRIMARY KEY);
INSERT INTO ir_act_window VALUES (901);
INSERT INTO ir_act_server VALUES (902);
INSERT INTO ir_act_report_xml VALUES (903);
CREATE TABLE ir_ui_menu (id int PRIMARY KEY, name {name_type}, action varchar);
INSERT INTO ir_ui_menu VALUES
    (1, {n1}, 'ir.actions.act_window,901'),
    (2, {n2}, 'ir.actions.act_window,907'),
    (3, {n3}, 'ir.actions.server,908'),
    (4, {n4}, 'ir.actions.report.xml,903'),
    (5, {n5}, 'ir.actions.client,9'),
    (6, {n6}, 'not a reference'),
    (7, {n7}, NULL),
    (8, {n8}, 'ir.actions.report,909'),
    (9, {n9}, 'ir.actions.act_window,0901');
CREATE TABLE ir_model_data (id int PRIMARY KEY, module varchar, name varchar,
    model varchar, res_id int);
INSERT INTO ir_model_data VALUES
    (1, 'x_mod', 'menu_kept', 'ir.ui.menu', 1),
    (2, 'x_mod', 'menu_stale', 'ir.ui.menu', 2),
    (3, 'y_mod', 'menu_server', 'ir.ui.menu', 3);
"""


def _schema(jsonb):
    noms = {}
    for i in range(1, 10):
        nom = f"Menu {i}"
        noms[f"n{i}"] = f"""'{{"en_US": "{nom}"}}'""" if jsonb else f"'{nom}'"
    return SCHEMA.format(name_type="jsonb" if jsonb else "varchar", **noms)


@unittest.skipUnless(_psql_disponible(), "PostgreSQL absent")
class TestOnARealDatabase(unittest.TestCase):
    """Une base inventée, créée et détruite par le test."""

    def creer(self, sql):
        self.base = f"test_menu_action_repair_{os.getpid()}"
        subprocess.run(
            ["dropdb", "--if-exists", self.base],
            check=True,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(["createdb", self.base], check=True)
        self.addCleanup(
            subprocess.run,
            ["dropdb", "--if-exists", self.base],
            stderr=subprocess.DEVNULL,
        )
        sortie, erreur = mar._psql(self.base, sql, read_only=False)
        self.assertIsNotNone(sortie, erreur)

    def verifier(self, jsonb):
        self.creer(_schema(jsonb))
        rapport = mar.scan(self.base)
        self.assertEqual(rapport["error"], "")
        self.assertEqual(
            [(r["id"], r["xmlid"], r["name"]) for r in rapport["rows"]],
            [
                (2, "x_mod.menu_stale", "Menu 2"),
                (3, "y_mod.menu_server", "Menu 3"),
                (8, None, "Menu 8"),
            ],
        )
        self.assertEqual(
            [(r["id"], r["reason"]) for r in rapport["unhandled"]],
            [(5, "unknown_model"), (6, "malformed"), (9, "malformed")],
        )
        fait = mar.apply(self.base, rapport["rows"])
        self.assertEqual(fait, {"cleared": [2, 3, 8], "error": ""})
        sortie, _ = mar._psql(
            self.base,
            "SELECT string_agg(id::text, ',' ORDER BY id) FROM ir_ui_menu"
            " WHERE action IS NULL",
        )
        self.assertEqual(sortie.strip(), "2,3,7,8")
        self.assertEqual(mar.scan(self.base)["rows"], [])

    def test_varchar_names(self):
        self.verifier(jsonb=False)

    def test_jsonb_names(self):
        self.verifier(jsonb=True)

    def test_without_action_column(self):
        self.creer("CREATE TABLE ir_ui_menu (id int PRIMARY KEY, name varchar);")
        self.assertEqual(
            mar.scan(self.base), {"rows": [], "unhandled": [], "error": ""}
        )


if __name__ == "__main__":
    unittest.main()
