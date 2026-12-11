#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les vues héritées qu'un module installé ne déclare plus, désactivées
avant une mise à jour de tous les modules.

Les id déclarés se lisent dans les XML et CSV des sources ; seule une vue
héritée active, non noupdate, d'un module installé qui a des sources, est
relevée. Le pilote pose sa question oui par défaut avant chaque mise à
jour complète et garde ce qu'il a fait pour le rapport. Quand PostgreSQL
répond, la désactivation s'exerce sur une petite base inventée. Les
modules x_mod, y_mod et leurs vues sont inventés.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.odoo.migration import orphan_views as ov
from script.odoo.migration import report_migration as rm
from script.todo import todo_upgrade as tu
from script.todo.todo_upgrade import TodoUpgrade

PILOTE = Path(__file__).resolve().parent.parent / "script" / "todo" / "todo_upgrade.py"

XML = """<?xml version="1.0"?>
<odoo>
    <record id="view_kept" model="ir.ui.view"><field name="name">k</field></record>
    <template id="tpl_kept" inherit_id="y_mod.page"/>
    <record id="y_mod.view_declared_elsewhere" model="ir.ui.view"/>
    <menuitem id="menu_kept"/>
</odoo>
"""


def ligne(**extra):
    r = {"id": 12, "module": "x_mod", "name": "view_gone", "parent": 7}
    r.update(extra)
    return r


class TestDeclared(unittest.TestCase):
    def test_bare_and_qualified_ids(self):
        self.assertEqual(
            ov.ids_in_xml(XML, "x_mod"),
            {
                ("x_mod", "view_kept"),
                ("x_mod", "tpl_kept"),
                ("y_mod", "view_declared_elsewhere"),
                ("x_mod", "menu_kept"),
            },
        )

    def test_csv_ids(self):
        texte = '"id","name"\nrule_a,A\ny_mod.rule_b,B\n'
        self.assertEqual(
            ov.ids_in_csv(texte, "x_mod"), {("x_mod", "rule_a"), ("y_mod", "rule_b")}
        )

    def test_broken_xml_gives_nothing(self):
        self.assertEqual(ov.ids_in_xml("<odoo><record", "x_mod"), set())

    def test_declared_walks_the_version(self):
        with tempfile.TemporaryDirectory() as racine:
            module = Path(racine, "odoo12.0", "addons", "repo", "x_mod")
            (module / "views").mkdir(parents=True)
            (module / "__manifest__.py").write_text("{}")
            (module / "views" / "v.xml").write_text(XML)
            (module / "static" / "src").mkdir(parents=True)
            (module / "static" / "src" / "t.xml").write_text(
                '<templates><template id="not_a_record"/></templates>'
            )
            modules, ids = ov.declared("12.0", racine)
        self.assertEqual(modules, {"x_mod"})
        self.assertIn(("x_mod", "view_kept"), ids)
        self.assertNotIn(("x_mod", "not_a_record"), ids)


class TestScan(unittest.TestCase):
    def test_only_undeclared_views_of_modules_with_sources(self):
        lignes = [
            ligne(),
            ligne(id=13, name="view_kept"),
            ligne(id=14, module="z_gone", name="view_z"),
        ]
        sortie = __import__("json").dumps(lignes)
        with (
            mock.patch.object(
                ov, "declared", return_value=({"x_mod"}, {("x_mod", "view_kept")})
            ),
            mock.patch.object(ov, "_psql", return_value=(sortie, "")),
        ):
            rapport = ov.scan("x_base", "12.0")
        self.assertEqual([r["id"] for r in rapport["rows"]], [12])

    def test_reloaded_follows_the_dependents(self):
        aretes = [["y_mod", "x_mod"], ["z_mod", "y_mod"], ["w_mod", "base"]]
        self.assertEqual(
            ov.reloaded(["x_mod"], aretes), {"x_mod", "y_mod", "z_mod"}
        )

    def test_modules_keep_only_the_views_the_update_reloads(self):
        json = __import__("json")
        lignes = [
            ligne(),
            ligne(id=13, module="y_mod", name="view_y"),
            ligne(id=14, module="w_mod", name="view_w"),
        ]
        sorties = [
            (json.dumps(lignes), ""),
            (json.dumps([["y_mod", "x_mod"], ["w_mod", "base"]]), ""),
        ]
        with (
            mock.patch.object(
                ov, "declared", return_value=({"x_mod", "y_mod", "w_mod"}, set())
            ),
            mock.patch.object(ov, "_psql", side_effect=sorties),
        ):
            rapport = ov.scan("x_base", "12.0", modules=["x_mod"])
        self.assertEqual([r["id"] for r in rapport["rows"]], [12, 13])

    def test_apply_deactivates_never_deletes(self):
        sql = ov.apply_sql([ligne(), ligne(id=13)])
        self.assertEqual(sql, "UPDATE ir_ui_view SET active = false WHERE id IN (12, 13);")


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


class TestPilot(unittest.TestCase):
    def lancer(self, obj, scan, fait=None):
        with (
            mock.patch.object(ov, "scan", return_value=scan),
            mock.patch.object(ov, "apply", return_value=fait) as apply,
            mock.patch("builtins.print"),
        ):
            rendu = TodoUpgrade.deactivate_orphan_views(obj, "x_base", 12)
        return rendu, apply

    def rec(self, obj):
        return obj.dct_progression["orphan_views"]["x_base"]

    def test_yes_by_default_deactivates_and_keeps_the_trace(self):
        obj = FauxPilote(reponse=None)
        rendu, apply = self.lancer(
            obj,
            {"rows": [ligne()], "error": ""},
            {"deactivated": ["x_mod.view_gone"], "error": ""},
        )
        self.assertEqual(obj.questions[0][1], "y")
        apply.assert_called_once()
        self.assertEqual(rendu[0]["action"], "deactivated")
        self.assertEqual(self.rec(obj)["version"], "12.0")

    def test_declined_changes_nothing(self):
        obj = FauxPilote(reponse="n")
        rendu, apply = self.lancer(obj, {"rows": [ligne()], "error": ""})
        apply.assert_not_called()
        self.assertEqual(rendu[0]["action"], "declined")

    def test_failure_marks_every_view(self):
        obj = FauxPilote()
        rendu, _ = self.lancer(
            obj,
            {"rows": [ligne(), ligne(id=13)], "error": ""},
            {"deactivated": [], "error": "boom"},
        )
        self.assertEqual({r["action"] for r in rendu}, {"failed"})

    def test_a_resume_keeps_what_the_first_pass_did(self):
        obj = FauxPilote()
        self.lancer(
            obj,
            {"rows": [ligne()], "error": ""},
            {"deactivated": ["x_mod.view_gone"], "error": ""},
        )
        self.lancer(obj, {"rows": [], "error": ""})
        self.assertEqual(self.rec(obj)["rows"][0]["action"], "deactivated")

    def test_a_second_scan_keeps_the_views_of_the_first(self):
        obj = FauxPilote()
        self.lancer(
            obj,
            {"rows": [ligne()], "error": ""},
            {"deactivated": ["x_mod.view_gone"], "error": ""},
        )
        self.lancer(
            obj,
            {"rows": [ligne(id=13, name="view_other")], "error": ""},
            {"deactivated": ["x_mod.view_other"], "error": ""},
        )
        self.assertEqual(
            [(r["id"], r["action"]) for r in self.rec(obj)["rows"]],
            [(12, "deactivated"), (13, "deactivated")],
        )

    def test_modules_reach_the_scan(self):
        obj = FauxPilote()
        with (
            mock.patch.object(
                ov, "scan", return_value={"rows": [], "error": ""}
            ) as scan,
            mock.patch("builtins.print"),
        ):
            TodoUpgrade.deactivate_orphan_views(
                obj, "x_base", 12, modules=["x_mod"]
            )
        scan.assert_called_once_with("x_base", 12, modules=["x_mod"])

    def test_check_failure_is_kept(self):
        obj = FauxPilote()
        rendu, _ = self.lancer(obj, {"rows": [], "error": "boom"})
        self.assertIs(rendu, False)
        self.assertEqual(self.rec(obj)["error"], "boom")


class TestWiring(unittest.TestCase):
    def test_before_both_updates_of_all_modules(self):
        texte = PILOTE.read_text(encoding="utf-8")
        etape2 = texte.index("self.deactivate_orphan_views(database_name, start_version)")
        maj2 = texte.index("self.update_all_addons(\n                database_name,", etape2)
        # La mise à jour qui suit la désactivation est bien la suivante.
        self.assertEqual(texte.index("self.update_all_addons(", etape2), maj2)
        palier = texte.index(
            "self.deactivate_orphan_views(\n                        database_name_upgrade"
        )
        maj4 = texte.index("self.update_all_addons(database_name_upgrade)", palier)
        self.assertLess(maj4 - palier, 400)

    def test_before_the_update_of_the_code_ahead(self):
        """Les vues des modules en avance sont désactivées avant leur
        premier « -u »."""
        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.dct_progression = {}
        obj.lst_command_executed = []
        ordre = []
        obj.write_config = lambda: None
        obj.purge_transient_records = lambda *a: None
        obj.module_states = lambda *a: {}
        obj.restore_pending = lambda *a: {}
        obj.note_module_action = lambda *a: None
        obj.deactivate_orphan_views = lambda *a, **k: ordre.append(
            ("orphans", a, k)
        )
        obj.todo_upgrade_execute = lambda cmd, **k: ordre.append(("-u", cmd)) or (
            0,
            "",
        )
        avance = {
            "x_mod": {
                "db_version": "12.0.1.0.0",
                "code_version": "12.0.2.0.0",
                "missing_depends": [],
            }
        }
        obj.code_ahead = mock.Mock(side_effect=[avance, {}])
        with (
            mock.patch.object(tu, "module_code_versions", return_value={}),
            mock.patch("builtins.print"),
        ):
            TodoUpgrade.update_code_ahead(obj, "x_base", 12)
        self.assertEqual(
            ordre[0], ("orphans", ("x_base", 12), {"modules": ["x_mod"]})
        )
        self.assertEqual(ordre[1][0], "-u")

    def test_a_rewind_forgets_it(self):
        self.assertIn("orphan_views", tu.STEP_OWNED_KEY[1])

    def test_messages_are_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        cles = [
            tu.MSG_ORPHAN_VIEWS_ASK,
            rm.ORPHAN_VIEWS_INTRO,
            "Views no longer declared, deactivated",
            "Cannot check the orphan views of",
            "No inherited view left without its declaration",
            "Deactivating the views failed, nothing changed",
            "View",
        ] + list(rm.ORPHAN_VIEWS_ACTION.values())
        for cle in cles:
            self.assertIn(cle, TRANSLATIONS)


class TestReport(unittest.TestCase):
    def test_rows_and_html(self):
        progression = {
            "orphan_views": {
                "x_base": {
                    "version": "12.0",
                    "rows": [dict(ligne(), action="deactivated")],
                    "error": "",
                },
                "y_base": {"version": "13.0", "rows": [], "error": ""},
            }
        }
        lignes = rm.orphan_view_rows(progression)
        self.assertEqual([r["action"] for r in lignes], ["deactivated", "nothing_found"])
        self.assertEqual(lignes[0]["view"], "x_mod.view_gone")
        self.assertEqual(lignes[0]["detail"], "#12 → #7")
        self.assertNotIn("s-modified", rm.orphan_view_row_html(lignes[0]))
        refus = dict(lignes[0], action="declined")
        self.assertIn("s-modified", rm.orphan_view_row_html(refus))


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
CREATE TABLE ir_module_module (id int PRIMARY KEY, name varchar, state varchar);
INSERT INTO ir_module_module VALUES
    (1, 'x_mod', 'installed'), (2, 'y_mod', 'uninstalled');
CREATE TABLE ir_ui_view (id int PRIMARY KEY, inherit_id int, active boolean);
INSERT INTO ir_ui_view VALUES
    (7, NULL, true), (12, 7, true), (13, 7, true), (14, NULL, true),
    (15, 7, true), (16, 7, false), (17, 7, true);
CREATE TABLE ir_model_data (id int PRIMARY KEY, module varchar, name varchar,
    model varchar, res_id int, noupdate boolean);
INSERT INTO ir_model_data VALUES
    (1, 'x_mod', 'view_gone', 'ir.ui.view', 12, false),
    (2, 'x_mod', 'view_kept', 'ir.ui.view', 13, false),
    (3, 'x_mod', 'primary_gone', 'ir.ui.view', 14, false),
    (4, 'x_mod', 'kept_noupdate', 'ir.ui.view', 15, true),
    (5, 'x_mod', 'already_off', 'ir.ui.view', 16, false),
    (6, 'y_mod', 'not_installed', 'ir.ui.view', 17, false);
CREATE TABLE ir_module_module_dependency (id int PRIMARY KEY, module_id int,
    name varchar);
INSERT INTO ir_module_module_dependency VALUES (1, 1, 'base');
"""


@unittest.skipUnless(_psql_disponible(), "PostgreSQL absent")
class TestOnARealDatabase(unittest.TestCase):
    """Une base inventée, créée et détruite par le test."""

    def setUp(self):
        self.base = f"test_orphan_views_{os.getpid()}"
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
        sortie, erreur = ov._psql(self.base, SCHEMA, read_only=False)
        self.assertIsNotNone(sortie, erreur)

    def scan(self, modules=None):
        declares = ({"x_mod", "y_mod"}, {("x_mod", "view_kept")})
        with mock.patch.object(ov, "declared", return_value=declares):
            return ov.scan(self.base, "12.0", modules=modules)

    def test_an_update_of_base_reaches_its_dependents(self):
        self.assertEqual(
            [r["name"] for r in self.scan(["base"])["rows"]], ["view_gone"]
        )
        self.assertEqual(self.scan(["y_mod"])["rows"], [])

    def test_only_the_inherited_undeclared_view_then_nothing_left(self):
        rapport = self.scan()
        self.assertEqual(rapport["error"], "")
        self.assertEqual([r["name"] for r in rapport["rows"]], ["view_gone"])
        fait = ov.apply(self.base, rapport["rows"])
        self.assertEqual(fait, {"deactivated": ["x_mod.view_gone"], "error": ""})
        sortie, _ = ov._psql(
            self.base, "SELECT string_agg(id::text, ',' ORDER BY id) FROM ir_ui_view"
        )
        self.assertEqual(sortie.strip(), "7,12,13,14,15,16,17")
        self.assertEqual(self.scan()["rows"], [])


if __name__ == "__main__":
    unittest.main()
