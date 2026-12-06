#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les doublons qu'une contrainte UNIQUE de la version cible rencontre,
renommés avant le palier.

Les contraintes se lisent dans le code de la cible ; seule une contrainte
d'un module installé, que la base ne tient pas encore, est comptée. Les
lignes après la première de chaque groupe reçoivent « [2] », « [3] »…
Le pilote pose sa question oui par défaut, juste avant OpenUpgrade, et
garde ce qu'il a fait pour le rapport. Quand PostgreSQL répond, le
renommage s'exerce sur une petite base inventée. Les modèles x.tag,
x.link et leurs valeurs sont inventés.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.odoo.migration import report_migration as rm
from script.odoo.migration import unique_constraint_duplicates as ucd
from script.todo import todo_upgrade as tu
from script.todo.todo_upgrade import TodoUpgrade

PILOTE = Path(__file__).resolve().parent.parent / "script" / "todo" / "todo_upgrade.py"

SOURCE = """
from odoo import fields, models


class Tag(models.Model):
    _name = "x.tag"

    _sql_constraints = [
        ("unique_name", "UNIQUE(name)", "The name must be unique"),
        ("code_company_uniq", "unique (code, company_id)", "!"),
        ("check_size", "CHECK(size > 0)", "!"),
        ("lower_name", "unique(lower(name))", "!"),
    ]


class Link(models.Model):
    _inherit = ["x.link", "x.mixin"]
    _table = "x_link_rel"

    _pair_uniq = models.Constraint("UNIQUE(a_id, b_id)", "!")
    _ref_idx = models.UniqueIndex("(ref)")
    _partial_idx = models.UniqueIndex("(ref) WHERE active")
"""


MIXIN = """
class Revision(models.AbstractModel):
    _name = "x.revision"
    _sql_constraints = [("ref_uniq", "unique(ref, rev)", "!")]
"""

CONCRET = """
class Order(models.Model):
    _inherit = ["x.order", "x.revision"]
"""


def entree(module, colonnes, cle="login_key", table="x_user"):
    return {
        "module": module,
        "via": module,
        "table": table,
        "constraint": cle,
        "columns": colonnes,
    }


class TestEffective(unittest.TestCase):
    GRAPHE = {"base": set(), "site": {"base"}, "autre": {"base"}}

    def test_the_depending_module_wins(self):
        lst = [entree("base", ["login"]), entree("site", ["login", "site_id"])]
        retenues, ambigues = ucd.effective(lst, {"base", "site"}, self.GRAPHE)
        self.assertEqual([r["columns"] for r in retenues], [["login", "site_id"]])
        self.assertEqual(ambigues, [])

    def test_without_the_override_the_base_form_stays(self):
        lst = [entree("base", ["login"]), entree("site", ["login", "site_id"])]
        retenues, _ = ucd.effective(lst, {"base"}, self.GRAPHE)
        self.assertEqual([r["columns"] for r in retenues], [["login"]])

    def test_a_check_override_removes_the_constraint(self):
        lst = [entree("base", ["login"]), entree("site", None)]
        retenues, ambigues = ucd.effective(lst, {"base", "site"}, self.GRAPHE)
        self.assertEqual((retenues, ambigues), ([], []))

    def test_unrelated_overrides_are_not_guessed(self):
        lst = [entree("site", ["login", "a"]), entree("autre", ["login", "b"])]
        retenues, ambigues = ucd.effective(lst, {"site", "autre"}, self.GRAPHE)
        self.assertEqual(retenues, [])
        self.assertEqual(ambigues, [{"table": "x_user", "constraint": "login_key"}])

    def test_the_inheriting_module_is_required(self):
        e = dict(entree("base", ["ref"]), via="site")
        self.assertEqual(ucd.effective([e], {"base"}, self.GRAPHE), ([], []))


class TestMoved(unittest.TestCase):
    def test_tables_moved_aside_by_openupgrade(self):
        texte = """
from openupgradelib import openupgrade

_models = [("x.old", "x.new")]


@openupgrade.migrate()
def migrate(env, version):
    openupgrade.rename_tables(env.cr, [("x_tour", None)])
    openupgrade.rename_models(env.cr, _models)
    openupgrade.rename_columns(env.cr, {"x_keep": [("a", "b")]})
"""
        self.assertEqual(ucd.moved_in_source(texte), {"x_tour", "x_old"})

    def test_moved_reads_only_the_target_pre_scripts(self):
        with tempfile.TemporaryDirectory() as racine:
            base = Path(racine, "odoo18.0", "OCA_OpenUpgrade", "scripts", "x_mod")
            for dossier, table in (("18.0.1.0", "x_now"), ("17.0.1.0", "x_before")):
                Path(base, dossier).mkdir(parents=True)
                Path(base, dossier, "pre-migration.py").write_text(
                    f"openupgrade.rename_tables(env.cr, [('{table}', None)])"
                )
            Path(base, "18.0.1.0", "post-migration.py").write_text(
                "openupgrade.rename_tables(env.cr, [('x_post', None)])"
            )
            self.assertEqual(ucd.moved("18.0", racine), {"x_now"})


class TestCleanError(unittest.TestCase):
    def test_no_value_leaves_the_tool(self):
        texte = (
            'ERROR:  duplicate key value violates unique constraint "x_key"\n'
            "DETAIL:  Key (name)=(valeur inventee) already exists.\n"
        )
        propre = ucd._clean_error(texte)
        self.assertIn("x_key", propre)
        self.assertNotIn("inventee", propre)
        self.assertNotIn("inventee", ucd._clean_error("ERROR: Key (a)=(inventee)"))


def ligne(**extra):
    r = {
        "module": "x_mod",
        "table": "x_tag",
        "constraint": "x_tag_unique_name",
        "columns": ["name"],
        "types": ["character varying"],
        "column": "name",
        "length": None,
        "groups": 2,
        "rows": 5,
    }
    r.update(extra)
    return r


class TestDeclared(unittest.TestCase):
    def test_every_key_is_kept_unique_or_not(self):
        trouves = ucd.declared_in_source(SOURCE, "x_mod")
        self.assertEqual(
            sorted(
                (c["table"], c["constraint"], tuple(c["columns"] or ()))
                for c in trouves
            ),
            [
                ("x_link_rel", "pair_uniq", ("a_id", "b_id")),
                ("x_link_rel", "partial_idx", ()),
                ("x_link_rel", "ref_idx", ("ref",)),
                ("x_tag", "check_size", ()),
                ("x_tag", "code_company_uniq", ("code", "company_id")),
                ("x_tag", "lower_name", ()),
                ("x_tag", "unique_name", ("name",)),
            ],
        )
        self.assertEqual({c["module"] for c in trouves}, {"x_mod"})

    def test_a_mixin_constraint_reaches_its_inheritors(self):
        classes = ucd.classes_in_source(MIXIN, "m_mod") + ucd.classes_in_source(
            CONCRET, "c_mod"
        )
        trouves = ucd.resolve(classes)
        sur_x = [c for c in trouves if c["table"] == "x_order"]
        self.assertEqual(
            [(c["constraint"], c["columns"], c["module"], c["via"]) for c in sur_x],
            [("ref_uniq", ["ref", "rev"], "m_mod", "c_mod")],
        )

    def test_columns_of(self):
        self.assertEqual(ucd.columns_of('UNIQUE("name")'), ["name"])
        self.assertIsNone(ucd.columns_of("UNIQUE(name) NULLS NOT DISTINCT"))
        self.assertIsNone(ucd.columns_of("unique(lower(name))"))
        self.assertIsNone(ucd.columns_of("CHECK(a > 0)"))
        self.assertEqual(ucd.columns_of("(a, b)", index=True), ["a", "b"])

    def test_unparsable_source_gives_nothing(self):
        self.assertEqual(ucd.declared_in_source("_sql_constraints = ("), [])

    def test_declared_walks_the_version_and_names_the_module(self):
        with tempfile.TemporaryDirectory() as racine:
            module = Path(racine, "odoo16.0", "addons", "x_mod")
            (module / "models").mkdir(parents=True)
            (module / "__manifest__.py").write_text("{}")
            (module / "models" / "tag.py").write_text(SOURCE)
            (module / "tests").mkdir()
            (module / "tests" / "test_tag.py").write_text(
                SOURCE.replace("x.tag", "x.test")
            )
            trouves = ucd.declared("16.0", racine)
        self.assertEqual(len(trouves), 7)
        self.assertEqual({c["module"] for c in trouves}, {"x_mod"})
        self.assertNotIn("x_test", {c["table"] for c in trouves})


class TestSql(unittest.TestCase):
    def test_apply_renames_then_checks(self):
        sql = ucd.apply_sql([ligne(length=64)])
        self.assertIn('PARTITION BY x."name" ORDER BY x.id', sql)
        self.assertIn("WHERE rang > 1", sql)
        self.assertIn("left(ligne.orig, 64 - length(' [' || n || ']'))", sql)
        self.assertIn('NOT EXISTS (\n        SELECT 1 FROM "x_tag"', sql)
        self.assertIn("RAISE EXCEPTION 'duplicates remain in x_tag_unique_name'", sql)
        self.assertNotIn("DELETE", sql.upper())

    def test_count_skips_null_rows(self):
        sql = ucd.count_sql([(0, "x_tag", ["code", "company_id"])])
        self.assertIn('"code" IS NOT NULL AND "company_id" IS NOT NULL', sql)
        self.assertIn("HAVING count(*) > 1", sql)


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
            mock.patch.object(ucd, "scan", return_value=scan),
            mock.patch.object(ucd, "apply", return_value=fait) as apply,
            mock.patch("builtins.print"),
        ):
            rendu = TodoUpgrade.dedupe_unique_constraints(obj, "x_base_16", 16)
        return rendu, apply

    def rec(self, obj):
        return obj.dct_progression["unique_duplicates"]["x_base_16"]

    def test_yes_by_default_renames_and_keeps_the_trace(self):
        obj = FauxPilote(reponse=None)
        rendu, apply = self.lancer(
            obj,
            {"rows": [ligne()], "manual": [], "error": ""},
            {"renamed": ["x_tag_unique_name"], "error": ""},
        )
        self.assertEqual(obj.questions[0][1], "y")
        apply.assert_called_once()
        self.assertEqual(rendu[0]["action"], "renamed")
        self.assertEqual(self.rec(obj)["version"], "16.0")

    def test_declined_changes_nothing(self):
        obj = FauxPilote(reponse="n")
        rendu, apply = self.lancer(obj, {"rows": [ligne()], "error": ""})
        apply.assert_not_called()
        self.assertEqual(rendu[0]["action"], "declined")

    def test_failure_marks_every_constraint(self):
        obj = FauxPilote()
        rendu, _ = self.lancer(
            obj,
            {"rows": [ligne(), ligne(constraint="x_tag_b")], "error": ""},
            {"renamed": [], "error": "value too long"},
        )
        self.assertEqual({r["action"] for r in rendu}, {"failed"})

    def test_a_resume_keeps_what_the_first_pass_did(self):
        obj = FauxPilote()
        self.lancer(
            obj,
            {"rows": [ligne()], "error": ""},
            {"renamed": ["x_tag_unique_name"], "error": ""},
        )
        self.lancer(obj, {"rows": [], "error": ""})
        self.assertEqual(self.rec(obj)["rows"][0]["action"], "renamed")

    def test_a_manual_constraint_is_reported_untouched(self):
        obj = FauxPilote()
        manuelle = ligne(columns=["a_id", "b_id"], column="", groups=1, rows=3)
        rendu, apply = self.lancer(obj, {"rows": [], "manual": [manuelle], "error": ""})
        self.assertIsNone(rendu)
        apply.assert_not_called()
        self.assertEqual(obj.questions, [])
        lignes = rm.unique_duplicate_rows(obj.dct_progression)
        self.assertEqual([r["action"] for r in lignes], ["manual"])
        self.assertEqual(lignes[0]["detail"], "1 / 3")
        self.assertIn("s-modified", rm.unique_duplicate_row_html(lignes[0]))

    def test_check_failure_is_kept(self):
        obj = FauxPilote()
        rendu, _ = self.lancer(obj, {"rows": [], "error": "boom"})
        self.assertIs(rendu, False)
        self.assertEqual(self.rec(obj)["error"], "boom")


class TestWiring(unittest.TestCase):
    def test_dedupe_right_before_openupgrade(self):
        texte = PILOTE.read_text(encoding="utf-8")
        dedoublonne = texte.index(
            "self.dedupe_unique_constraints(\n                    database_name_upgrade"
        )
        purge = texte.index("self.purge_transient_records(database_name_upgrade)")
        openupgrade = texte.index("lst_upgrade_odoo[index] = cmd_upgrade")
        self.assertLess(dedoublonne, purge)
        self.assertLess(purge, openupgrade)

    def test_a_rewind_forgets_it(self):
        self.assertIn("unique_duplicates", tu.STEP_OWNED_KEY[4])

    def test_messages_are_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        cles = [
            tu.MSG_UNIQUE_DUPLICATES_ASK,
            ucd.MSG_MANUAL,
            rm.UNIQUE_DUPLICATES_INTRO,
            "Duplicates renamed under a unique constraint",
            "Cannot check the unique constraints of",
            "No duplicate under a unique constraint",
            "Renaming the duplicates failed, nothing changed",
            "Constraint",
        ] + list(rm.UNIQUE_DUPLICATES_ACTION.values())
        for cle in cles:
            self.assertIn(cle, TRANSLATIONS)


class TestReport(unittest.TestCase):
    def test_rows_and_section_without_values(self):
        progression = {
            "unique_duplicates": {
                "x_base_16": {
                    "version": "16.0",
                    "rows": [dict(ligne(), action="renamed")],
                    "error": "",
                },
                "y_base_16": {"version": "16.0", "rows": [], "error": ""},
            }
        }
        lignes = rm.unique_duplicate_rows(progression)
        self.assertEqual([r["action"] for r in lignes], ["renamed", "nothing_found"])
        self.assertEqual(lignes[0]["constraint"], "x_tag_unique_name (name)")
        self.assertEqual(lignes[0]["detail"], "2 / 5")
        self.assertNotIn("s-modified", rm.unique_duplicate_row_html(lignes[0]))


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
CREATE TABLE x_tag (id int PRIMARY KEY, name varchar(16), code varchar,
    company_id int);
INSERT INTO x_tag VALUES
    (1, 'alpha', 'c', 1), (2, 'alpha', 'c', 1), (3, 'alpha', 'c', NULL),
    (4, 'alpha [2]', 'd', 1), (5, 'abcdefghijklmnop', 'e', 1),
    (6, 'abcdefghijklmnop', 'f', 1),
    (7, 'beta', 'g', 1);
CREATE TABLE x_link (id int PRIMARY KEY, a_id int, b_id int);
INSERT INTO x_link VALUES (1, 1, 1), (2, 1, 1);
CREATE TABLE x_done (id int PRIMARY KEY, name varchar UNIQUE);
CREATE TABLE x_country (id int PRIMARY KEY, name varchar, code varchar(2));
INSERT INTO x_country VALUES (1, 'Pays', 'AA'), (2, 'Pays', 'AB'),
    (3, 'Autre', 'CC'), (4, 'Encore', 'CC');
CREATE TABLE x_chain (id int PRIMARY KEY, name varchar);
INSERT INTO x_chain SELECT g, 'X [' || g || ']' FROM generate_series(2, 11) g;
INSERT INTO x_chain VALUES (20, 'X'), (21, 'X');
"""

CONTRAINTES = [
    {"module": "x_mod", "table": "x_tag", "constraint": "unique_name", "columns": ["name"]},
    {"module": "x_mod", "table": "x_country", "constraint": "name_uniq", "columns": ["name"]},
    {"module": "x_mod", "table": "x_country", "constraint": "code_uniq", "columns": ["code"]},
    {"module": "x_mod", "table": "x_chain", "constraint": "name_uniq", "columns": ["name"]},
    {
        "module": "x_mod",
        "table": "x_tag",
        "constraint": "code_company_uniq",
        "columns": ["code", "company_id"],
    },
    {"module": "x_mod", "table": "x_link", "constraint": "pair_uniq", "columns": ["a_id", "b_id"]},
    {"module": "y_mod", "table": "x_tag", "constraint": "other", "columns": ["code"]},
    {"module": "x_mod", "table": "x_done", "constraint": "done", "columns": ["name"]},
    {"module": "x_mod", "table": "x_absent", "constraint": "gone", "columns": ["name"]},
]


@unittest.skipUnless(_psql_disponible(), "PostgreSQL absent")
class TestOnARealDatabase(unittest.TestCase):
    """Une base inventée, créée et détruite par le test."""

    def setUp(self):
        self.base = f"test_unique_duplicates_{os.getpid()}"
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
        sortie, erreur = ucd._psql(self.base, requete, read_only=False)
        self.assertIsNotNone(sortie, erreur)
        return sortie.strip()

    def scan(self):
        with (
            mock.patch.object(ucd, "declared", return_value=CONTRAINTES),
            mock.patch.object(ucd, "dependencies", return_value={}),
            mock.patch.object(ucd, "moved", return_value={"x_done"}),
        ):
            return ucd.scan(self.base, "16.0")

    def test_scan_counts_only_what_will_be_enforced(self):
        rapport = self.scan()
        self.assertEqual(rapport["error"], "")
        self.assertEqual(
            sorted((r["constraint"], r["groups"], r["rows"]) for r in rapport["rows"]),
            [
                ("x_chain_name_uniq", 1, 2),
                ("x_country_name_uniq", 1, 2),
                ("x_tag_code_company_uniq", 1, 2),
                ("x_tag_unique_name", 2, 5),
            ],
        )
        self.assertEqual(
            sorted(r["constraint"] for r in rapport["manual"]),
            ["x_country_code_uniq", "x_link_pair_uniq"],
        )

    def test_apply_suffixes_truncates_and_leaves_nothing(self):
        rapport = self.scan()
        lignes = [r for r in rapport["rows"] if r["constraint"] == "x_tag_unique_name"]
        fait = ucd.apply(self.base, lignes)
        self.assertEqual(fait["error"], "")
        self.assertEqual(
            self.sql("SELECT string_agg(name, ',' ORDER BY id) FROM x_tag"),
            "alpha,alpha [3],alpha [4],alpha [2],abcdefghijklmnop,abcdefghijkl [2],beta",
        )
        self.assertNotIn(
            "x_tag_unique_name", [r["constraint"] for r in self.scan()["rows"]]
        )
        self.sql("CREATE UNIQUE INDEX x_tag_name_check ON x_tag (name)")

    def test_two_constraints_of_one_table_stay_apart(self):
        rapport = self.scan()
        fait = ucd.apply(self.base, rapport["rows"])
        self.assertEqual(fait["error"], "")
        self.assertEqual(
            self.sql("SELECT string_agg(name || '|' || code, ',' ORDER BY id) FROM x_country"),
            "Pays|AA,Pays [2]|AB,Autre|CC,Encore|CC",
        )
        self.assertEqual(self.scan()["rows"], [])

    def test_a_chain_of_taken_numbers_is_skipped(self):
        rapport = self.scan()
        lignes = [r for r in rapport["rows"] if r["constraint"] == "x_chain_name_uniq"]
        self.assertEqual(ucd.apply(self.base, lignes)["error"], "")
        self.assertEqual(self.sql("SELECT name FROM x_chain WHERE id = 21"), "X [12]")

    def test_a_failure_changes_nothing(self):
        lignes = [ligne(column="absent_column")]
        fait = ucd.apply(self.base, lignes)
        self.assertTrue(fait["error"])
        self.assertEqual(self.sql("SELECT count(*) FROM x_tag WHERE name LIKE '%[%'"), "1")


if __name__ == "__main__":
    unittest.main()
