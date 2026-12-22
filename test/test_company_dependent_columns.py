#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les colonnes laissées par un champ devenu company_dependent, écartées
avant le palier vers 18.

Les champs se lisent dans le code de la cible ; seule la colonne non jsonb
d'un champ que la base déclare non stocké est renommée. Le pilote pose sa
question oui par défaut, juste avant OpenUpgrade, et garde ce qu'il a fait
pour le rapport. Quand PostgreSQL répond, le renommage s'exerce sur une
petite base inventée. Les modèles x.thing et leurs champs sont inventés.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.odoo.migration import company_dependent_columns as cdc
from script.odoo.migration import report_migration as rm
from script.todo import todo_upgrade as tu
from script.todo.todo_upgrade import TodoUpgrade

PILOTE = Path(__file__).resolve().parent.parent / "script" / "todo" / "todo_upgrade.py"

SOURCE = """
from odoo import fields, models


class Thing(models.Model):
    _name = "x.thing"

    a_id = fields.Many2one("x.other", company_dependent=True)
    b = fields.Char(company_dependent=False)
    c = fields.Char()


class Partner(models.Model):
    _inherit = ["res.partner", "x.mixin"]

    d_id = fields.Many2one("x.other", company_dependent=True)
"""


def ligne(**extra):
    r = {
        "model": "x.thing",
        "field": "a_id",
        "table": "x_thing",
        "type": "integer",
        "legacy": "openupgrade_legacy_18_0_a_id",
    }
    r.update(extra)
    return r


class TestDeclared(unittest.TestCase):
    def test_fields_tied_to_name_or_each_inherit(self):
        self.assertEqual(
            cdc.declared_in_source(SOURCE),
            {
                ("x.thing", "a_id"),
                ("res.partner", "d_id"),
                ("x.mixin", "d_id"),
            },
        )

    def test_unparsable_source_gives_nothing(self):
        self.assertEqual(cdc.declared_in_source("company_dependent = ("), set())

    def test_walks_the_target_sources(self):
        with tempfile.TemporaryDirectory() as racine:
            dossier = Path(racine, "odoo18.0", "addons", "x", "models")
            dossier.mkdir(parents=True)
            (dossier / "thing.py").write_text(SOURCE)
            (dossier / "other.py").write_text("x = 1\n")
            self.assertIn(("x.thing", "a_id"), cdc.declared("18.0", racine))
            self.assertEqual(cdc.declared("17.0", racine), set())

    def test_before_18_nothing_is_scanned(self):
        with mock.patch.object(cdc, "declared") as declared:
            self.assertEqual(cdc.scan("x_base", "17.0")["rows"], [])
        declared.assert_not_called()


class TestSql(unittest.TestCase):
    def test_read_only_schema_and_unstored_fields(self):
        sql = cdc.read_sql({("x.thing", "a_id"), ("o'k.x", "f")})
        self.assertIn("('x.thing', 'a_id')", sql)
        self.assertIn("('o''k.x', 'f')", sql)
        self.assertIn("data_type <> 'jsonb'", sql)
        self.assertIn("NOT f.store", sql)

    def test_rename_never_drops(self):
        sql = cdc.apply_sql([ligne()])
        self.assertEqual(
            sql,
            'ALTER TABLE "x_thing" RENAME COLUMN "a_id"'
            ' TO "openupgrade_legacy_18_0_a_id";',
        )
        self.assertNotIn("DROP", sql.upper())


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
    def lancer(self, obj, scan, fait=None, version=18):
        with (
            mock.patch.object(cdc, "scan", return_value=scan),
            mock.patch.object(cdc, "apply", return_value=fait) as apply,
            mock.patch("builtins.print"),
        ):
            rendu = TodoUpgrade.set_aside_company_dependent_columns(
                obj, "x_base_18", version
            )
        return rendu, apply

    def rec(self, obj):
        return obj.dct_progression["company_dependent_columns"]["x_base_18"]

    def test_before_18_does_nothing(self):
        obj = FauxPilote()
        rendu, apply = self.lancer(obj, {"rows": [ligne()], "error": ""}, version=17)
        self.assertIsNone(rendu)
        self.assertEqual(obj.dct_progression, {})
        apply.assert_not_called()

    def test_yes_by_default_renames_and_keeps_the_trace(self):
        obj = FauxPilote(reponse=None)
        rendu, apply = self.lancer(
            obj,
            {"rows": [ligne()], "error": ""},
            {"renamed": ["x.thing.a_id"], "error": ""},
        )
        self.assertEqual(obj.questions[0][1], "y")
        apply.assert_called_once()
        self.assertEqual(rendu[0]["action"], "renamed")
        self.assertEqual(self.rec(obj)["rows"][0]["action"], "renamed")

    def test_declined_changes_nothing(self):
        obj = FauxPilote(reponse="n")
        rendu, apply = self.lancer(obj, {"rows": [ligne()], "error": ""})
        apply.assert_not_called()
        self.assertEqual(rendu[0]["action"], "declined")

    def test_failure_marks_every_column(self):
        obj = FauxPilote()
        rendu, _ = self.lancer(
            obj,
            {"rows": [ligne(), ligne(field="e")], "error": ""},
            {"renamed": [], "error": "column already exists"},
        )
        self.assertEqual({r["action"] for r in rendu}, {"failed"})

    def test_a_resume_keeps_what_the_first_pass_did(self):
        obj = FauxPilote()
        self.lancer(
            obj,
            {"rows": [ligne()], "error": ""},
            {"renamed": ["x.thing.a_id"], "error": ""},
        )
        self.lancer(obj, {"rows": [], "error": ""})
        self.assertEqual(self.rec(obj)["rows"][0]["action"], "renamed")

    def test_a_stored_field_is_reported_untouched(self):
        obj = FauxPilote()
        rendu, apply = self.lancer(
            obj, {"rows": [], "stored": [ligne(field="b_id")], "error": ""}
        )
        self.assertIsNone(rendu)
        apply.assert_not_called()
        self.assertEqual(obj.questions, [])
        self.assertEqual(self.rec(obj)["stored"][0]["field"], "b_id")
        lignes = rm.company_dependent_column_rows(obj.dct_progression)
        self.assertEqual([r["action"] for r in lignes], ["stored"])
        html = rm.company_dependent_column_row_html(lignes[0])
        self.assertIn("s-modified", html)

    def test_check_failure_is_kept(self):
        obj = FauxPilote()
        rendu, _ = self.lancer(obj, {"rows": [], "error": "boom"})
        self.assertIs(rendu, False)
        self.assertEqual(self.rec(obj)["error"], "boom")


class TestWiring(unittest.TestCase):
    def test_set_aside_right_before_openupgrade(self):
        texte = PILOTE.read_text(encoding="utf-8")
        ecart = texte.index(
            "self.set_aside_company_dependent_columns(\n"
            "                    database_name_upgrade"
        )
        purge = texte.index("self.purge_transient_records(database_name_upgrade)")
        openupgrade = texte.index("lst_upgrade_odoo[index] = cmd_upgrade")
        self.assertLess(ecart, purge)
        self.assertLess(purge, openupgrade)

    def test_a_rewind_forgets_it(self):
        self.assertIn("company_dependent_columns", tu.STEP_OWNED_KEY[4])

    def test_messages_are_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        cles = [
            tu.MSG_COMPANY_DEPENDENT_ASK,
            cdc.MSG_STORED,
            rm.COMPANY_DEPENDENT_INTRO,
            "Company-dependent columns set aside",
            "Cannot check the company-dependent columns of",
            "No company-dependent column to set aside",
            "Setting the columns aside failed, nothing changed",
        ] + list(rm.COMPANY_DEPENDENT_ACTION.values())
        for cle in cles:
            self.assertIn(cle, TRANSLATIONS)


class TestReport(unittest.TestCase):
    def test_rows_and_section(self):
        progression = {
            "company_dependent_columns": {
                "x_base_18": {
                    "version": "18.0",
                    "rows": [dict(ligne(), action="renamed")],
                    "error": "",
                },
                "y_base_18": {"version": "18.0", "rows": [], "error": ""},
            }
        }
        lignes = rm.company_dependent_column_rows(progression)
        self.assertEqual([r["action"] for r in lignes], ["renamed", "nothing_found"])
        self.assertEqual(
            lignes[0]["column"], "x_thing.a_id → openupgrade_legacy_18_0_a_id"
        )
        html = rm.company_dependent_column_row_html(lignes[0])
        self.assertIn("openupgrade_legacy_18_0_a_id", html)
        self.assertNotIn("s-modified", html)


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
CREATE TABLE ir_model (id int PRIMARY KEY, model varchar);
CREATE TABLE ir_model_fields (
    id int PRIMARY KEY, model_id int, name varchar, store boolean);
INSERT INTO ir_model VALUES (1, 'x.thing');
INSERT INTO ir_model_fields VALUES
    (1, 1, 'a_id', false), (2, 1, 'b_id', true), (3, 1, 'c_id', false);
CREATE TABLE x_thing (id int, a_id int, b_id int, c_id jsonb);
INSERT INTO x_thing VALUES (1, 7, 8, '{"1": 9}');
"""

PAIRES = {("x.thing", "a_id"), ("x.thing", "b_id"), ("x.thing", "c_id")}


@unittest.skipUnless(_psql_disponible(), "PostgreSQL absent")
class TestOnARealDatabase(unittest.TestCase):
    """Une base inventée, créée et détruite par le test."""

    def setUp(self):
        self.base = f"test_company_dependent_{os.getpid()}"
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
        self.sql(SCHEMA)

    def sql(self, requete):
        sortie, erreur = cdc._psql(self.base, requete, read_only=False)
        self.assertIsNotNone(sortie, erreur)
        return sortie.strip()

    def scan(self):
        with mock.patch.object(cdc, "declared", return_value=PAIRES):
            return cdc.scan(self.base, "18.0")

    def test_only_the_stale_column_is_renamed_then_nothing_left(self):
        rapport = self.scan()
        self.assertEqual(rapport["error"], "")
        self.assertEqual([r["field"] for r in rapport["rows"]], ["a_id"])
        self.assertEqual([r["field"] for r in rapport["stored"]], ["b_id"])
        fait = cdc.apply(self.base, rapport["rows"])
        self.assertEqual(fait, {"renamed": ["x.thing.a_id"], "error": ""})
        self.assertEqual(
            self.sql("SELECT openupgrade_legacy_18_0_a_id, b_id FROM x_thing"),
            "7|8",
        )
        self.assertEqual(self.scan()["rows"], [])

    def test_a_taken_name_changes_nothing(self):
        self.sql("ALTER TABLE x_thing ADD COLUMN openupgrade_legacy_18_0_a_id int")
        rapport = self.scan()
        lignes = rapport["rows"] + [dict(rapport["rows"][0], field="id", legacy="z_id")]
        fait = cdc.apply(self.base, list(reversed(lignes)))
        self.assertTrue(fait["error"])
        self.assertEqual(
            self.sql(
                "SELECT count(*) FROM information_schema.columns"
                " WHERE table_name = 'x_thing'"
                " AND column_name IN ('id', 'a_id')"
            ),
            "2",
        )


if __name__ == "__main__":
    unittest.main()
