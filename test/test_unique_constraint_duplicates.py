#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les doublons qu'une contrainte UNIQUE de la version cible rencontre,
réparés avant le palier.

Les contraintes se lisent dans le code de la cible ; seule une contrainte
d'un module installé, que la base ne tient pas encore, est comptée. Les
lignes après la première de chaque groupe reçoivent « [2] », « [3] »…,
le prochain code court libre, ou perdent un lien qu'Odoo ne permet que
sur un enregistrement. Le pilote pose sa question oui par défaut, juste
avant OpenUpgrade, garde des comptes pour le rapport et les valeurs dans
un fichier à part. Quand PostgreSQL répond, la réparation s'exerce sur
une petite base inventée, où account_journal et hr_employee ne reprennent
que la forme des tables d'Odoo. Les modèles x.tag, x.link et toutes les
valeurs sont inventés.
"""

import json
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
        self.assertIn(
            "left((ligne.old->>'name'), 64 - length(' [' || n || ']'))", sql
        )
        self.assertIn('NOT EXISTS (\n        SELECT 1 FROM "x_tag"', sql)
        self.assertIn("RAISE EXCEPTION 'duplicates remain in x_tag_unique_name'", sql)
        self.assertNotIn("DELETE", sql.upper())

    def test_count_skips_null_rows(self):
        sql = ucd.count_sql([(0, "x_tag", ["code", "company_id"])])
        self.assertIn('"code" IS NOT NULL AND "company_id" IS NOT NULL', sql)
        self.assertIn("HAVING count(*) > 1", sql)

    def test_every_change_is_recorded_and_returned(self):
        sql = ucd.apply_sql([ligne(length=64)])
        self.assertTrue(sql.startswith("CREATE TEMP TABLE ucd_change"))
        self.assertIn("ON COMMIT DROP", sql)
        self.assertIn("INSERT INTO ucd_change", sql)
        self.assertIn("UPDATE ucd_change SET new", sql)
        self.assertTrue(sql.rstrip().endswith("FROM ucd_change;"))
        # Un dernier bloc recompte chaque contrainte après toutes les
        # réparations.
        fin = ucd.apply_sql([ligne(length=64), ligne_code()]).rsplit("DO $$", 1)[1]
        self.assertIn("duplicates remain in x_tag_unique_name", fin)
        self.assertIn("duplicates remain in x_journal_code_uniq", fin)

    def test_short_code_stays_within_its_company(self):
        sql = ucd.apply_sql([ligne_code()])
        self.assertIn(
            "left(coalesce(nullif(regexp_replace((ligne.old->>'code'),"
            " '[0-9]+$', ''), ''), (ligne.old->>'code')), 5 - length(n::text)) || n",
            sql,
        )
        self.assertIn(
            "to_jsonb(y.\"company_id\") = ligne.old->'company_id'", sql
        )
        self.assertNotIn("to_jsonb(y.\"code\")", sql)
        self.assertIn("IF length(n::text) > 5 THEN", sql)
        self.assertIn(
            "RAISE EXCEPTION 'no free short code in x_journal_code_uniq'", sql
        )
        self.assertNotIn("DELETE", sql.upper())

    def test_unlink_clears_the_link_and_its_related_column(self):
        sql = ucd.apply_sql([ligne_lien()])
        self.assertIn('UPDATE "x_employee" SET "user_id" = NULL WHERE id = ligne.id', sql)
        self.assertIn(
            'UPDATE "x_resource" y SET "user_id" = NULL FROM "x_employee" e', sql
        )
        self.assertIn('y."user_id" = e."user_id"', sql)
        self.assertNotIn("DELETE", sql.upper())
        seul = ucd.apply_sql([ligne_lien(related=None)])
        self.assertIn('UPDATE "x_employee" SET "user_id" = NULL', seul)
        self.assertNotIn("x_resource", seul)

    def test_members_only_reads(self):
        sql = ucd.members_sql([ligne(), ligne_code()])
        self.assertNotIn("UPDATE", sql.upper())
        self.assertIn("'new', NULL", sql)
        self.assertIn("UNION ALL", sql)


def ligne_code(**extra):
    """Une contrainte (code, company_id) à code court, inventée."""
    return ligne(
        table="x_journal",
        constraint="x_journal_code_uniq",
        columns=["company_id", "code"],
        types=["integer", "character varying"],
        strategy="short_code",
        column="code",
        length=5,
        **extra,
    )


def ligne_lien(**extra):
    """Une contrainte (user_id, company_id) qu'« unlink » répare, inventée."""
    r = ligne(
        table="x_employee",
        constraint="x_employee_user_uniq",
        columns=["user_id", "company_id"],
        types=["integer", "integer"],
        strategy="unlink",
        column="user_id",
        length=None,
        model="x.employee",
        related={
            "through": "resource_id",
            "table": "x_resource",
            "column": "user_id",
            "model": "x.resource",
        },
    )
    r.update(extra)
    return r


def colonne(type_="integer", length=None, nullable=True):
    return {"type": type_, "length": length, "nullable": nullable}


class TestStrategies(unittest.TestCase):
    """Le choix d'une stratégie et le calcul d'un code court, sans base."""

    def test_short_code_value(self):
        self.assertEqual(ucd.short_code_value("BNK1", 2, 5), "BNK2")
        self.assertEqual(ucd.short_code_value("ABCDE", 1, 5), "ABCD1")
        self.assertEqual(ucd.short_code_value("ABCDE", 12, 5), "ABC12")
        self.assertEqual(ucd.short_code_value("12", 3, 5), "123")
        self.assertEqual(ucd.short_code_value("", 1, 5), "1")
        self.assertEqual(ucd.short_code_value("QZ", 1234, 5), "Q1234")
        self.assertIsNone(ucd.short_code_value("QZ", 10, 1))

    def test_a_long_single_text_column_takes_the_suffix(self):
        choix = ucd.choose(
            "x_tag", ["name"], {"name": colonne("character varying", 64)}, True
        )
        self.assertEqual(choix["strategy"], "suffix")
        self.assertEqual(choix["column"], "name")

    def test_a_short_code_needs_a_rule(self):
        trouvees = {
            "code": colonne("character varying", 5),
            "company_id": colonne(),
        }
        choix = ucd.choose("account_journal", ["company_id", "code"], trouvees, True)
        self.assertEqual(
            (choix["strategy"], choix["column"], choix["length"]),
            ("short_code", "code", 5),
        )
        self.assertIsNone(ucd.choose("x_country", ["code", "company_id"], trouvees, True))
        self.assertIsNone(ucd.choose("account_journal", ["code", "company_id"], trouvees, False))

    def test_unlink_needs_a_nullable_column_and_a_rule(self):
        trouvees = {"user_id": colonne(), "company_id": colonne()}
        choix = ucd.choose("hr_employee", ["user_id", "company_id"], trouvees, True)
        self.assertEqual(choix["strategy"], "unlink")
        self.assertEqual(choix["model"], "hr.employee")
        self.assertEqual(choix["related"]["table"], "resource_resource")
        requis = dict(trouvees, user_id=colonne(nullable=False))
        self.assertIsNone(ucd.choose("hr_employee", ["user_id", "company_id"], requis, True))
        self.assertIsNone(ucd.choose("x_link", ["user_id", "company_id"], trouvees, True))

    def test_values_are_grouped_and_merged_by_constraint(self):
        membres = [
            {"constraint": "c1", "table": "t", "group": 1, "id": 1, "old": {"a": "v"}, "new": None},
            {"constraint": "c1", "table": "t", "group": 1, "id": 4, "old": {"a": "v"}, "new": {"a": "w"}},
            {"constraint": "c1", "table": "u", "group": 1, "id": 9, "old": {"b": 2}, "new": {"b": None}},
        ]
        groupes = ucd.group_members(membres)
        self.assertEqual(list(groupes), ["c1"])
        self.assertEqual(groupes["c1"][0]["kept"], 1)
        self.assertEqual([r["id"] for r in groupes["c1"][0]["rows"]], [1, 4, 9])
        with tempfile.TemporaryDirectory() as racine:
            chemin = ucd.values_path("x_base", "16.0", racine)
            self.assertTrue(chemin.startswith(os.path.join(racine, "private")))
            ucd.save_values(
                chemin, "16.0", [dict(ligne(constraint="c0"), action="renamed")], []
            )
            ucd.save_values(
                chemin, "16.0", [dict(ligne(constraint="c1"), action="renamed")], membres
            )
            data = json.loads(Path(chemin).read_text(encoding="utf-8"))
        self.assertEqual([c["constraint"] for c in data["constraints"]], ["c0", "c1"])
        self.assertEqual(data["constraints"][1]["groups"][0]["rows"][1]["new"], {"a": "w"})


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


MEMBRES = [
    {"constraint": "x_tag_unique_name", "table": "x_tag", "group": 3, "id": 3,
     "old": {"name": "valeur inventee"}, "new": None},
    {"constraint": "x_tag_unique_name", "table": "x_tag", "group": 3, "id": 8,
     "old": {"name": "valeur inventee"}, "new": {"name": "valeur inventee [2]"}},
]


class TestPilot(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.fichier = os.path.join(dossier.name, "private", "valeurs.json")
        self.lu = {"members": [], "error": ""}
        self.affiche = []

    def lancer(self, obj, scan, fait=None):
        with (
            mock.patch.object(ucd, "scan", return_value=scan),
            mock.patch.object(ucd, "apply", return_value=fait) as apply,
            mock.patch.object(ucd, "members", return_value=self.lu) as members,
            mock.patch.object(
                ucd, "values_path", return_value=self.fichier
            ) as chemin,
            mock.patch(
                "builtins.print",
                side_effect=lambda *a, **k: self.affiche.append(" ".join(map(str, a))),
            ),
        ):
            rendu = TodoUpgrade.dedupe_unique_constraints(obj, "x_base_16", 16)
        self.members = members
        self.chemin = chemin
        return rendu, apply

    def test_the_file_goes_to_the_folder_of_the_migration(self):
        """Le dossier est celui de la base d'origine, pas celui du palier."""
        obj = FauxPilote()
        obj.dct_progression["config_database_name"] = "x_base"
        self.lancer(
            obj,
            {"rows": [ligne()], "manual": [], "error": ""},
            {"renamed": ["x_tag_unique_name"], "members": MEMBRES, "error": ""},
        )
        self.chemin.assert_called_once_with("x_base", 16)

    def test_values_go_to_the_file_never_to_the_console(self):
        obj = FauxPilote()
        self.lancer(
            obj,
            {"rows": [ligne()], "manual": [], "error": ""},
            {"renamed": ["x_tag_unique_name"], "members": MEMBRES, "error": ""},
        )
        self.assertNotIn("inventee", "\n".join(self.affiche))
        self.assertNotIn("inventee", json.dumps(obj.dct_progression))
        self.assertEqual(self.rec(obj)["values_file"], os.path.abspath(self.fichier))
        data = json.loads(Path(self.fichier).read_text(encoding="utf-8"))
        self.assertEqual(data["constraints"][0]["action"], "renamed")
        self.assertEqual(
            data["constraints"][0]["groups"][0]["rows"][1]["new"],
            {"name": "valeur inventee [2]"},
        )
        # La contrainte réparée a rendu ses valeurs : rien à relire.
        self.assertEqual(self.members.call_args[0][1], [])
        lignes = rm.unique_duplicate_rows(obj.dct_progression)
        html = rm.unique_duplicate_row_html(lignes[0])
        self.assertIn("x_tag #8", html)
        self.assertIn("valeur inventee [2]", html)
        self.assertIn("<details>", html)

    def test_a_declined_or_manual_constraint_is_read_without_change(self):
        obj = FauxPilote(reponse="n")
        manuelle = ligne(columns=["a_id", "b_id"], column="", constraint="x_link_pair")
        self.lu = {"members": MEMBRES[:1], "error": ""}
        self.lancer(obj, {"rows": [ligne()], "manual": [manuelle], "error": ""})
        lues = self.members.call_args[0][1]
        self.assertEqual([r["constraint"] for r in lues], ["x_tag_unique_name", "x_link_pair"])
        data = json.loads(Path(self.fichier).read_text(encoding="utf-8"))
        self.assertEqual(
            [(c["constraint"], c["action"]) for c in data["constraints"]],
            [("x_tag_unique_name", "declined"), ("x_link_pair", "manual")],
        )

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
            "Duplicates repaired under a unique constraint",
            "Cannot check the unique constraints of",
            "No duplicate under a unique constraint",
            "Repairing the duplicates failed, nothing changed",
            "Cannot read the duplicate groups",
            "Duplicate groups and their values",
            "Constraint",
            "kept",
        ] + list(rm.UNIQUE_DUPLICATES_ACTION.values()) + list(ucd.STRATEGY_LABEL.values())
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
        self.assertEqual(lignes[0]["strategy"], "suffix")
        self.assertEqual(lignes[0]["groups"], [])
        html = rm.unique_duplicate_row_html(lignes[0])
        self.assertNotIn("s-modified", html)
        self.assertNotIn("<details>", html)

    def test_groups_come_from_the_values_file(self):
        with tempfile.TemporaryDirectory() as racine:
            chemin = os.path.join(racine, "valeurs.json")
            lien = dict(ligne_lien(), action="renamed")
            ucd.save_values(
                chemin,
                "15.0",
                [lien],
                [
                    {"constraint": "x_employee_user_uniq", "table": "x_employee",
                     "group": 2, "id": 2, "old": {"user_id": 7, "company_id": 1}, "new": None},
                    {"constraint": "x_employee_user_uniq", "table": "x_employee",
                     "group": 2, "id": 5, "old": {"user_id": 7, "company_id": 1},
                     "new": {"user_id": None}},
                ],
            )
            progression = {
                "unique_duplicates": {
                    "x_base_15": {
                        "version": "15.0",
                        "rows": [lien],
                        "error": "",
                        "values_file": chemin,
                    }
                }
            }
            lignes = rm.unique_duplicate_rows(progression)
        self.assertEqual(lignes[0]["strategy"], "unlink")
        self.assertEqual(len(lignes[0]["groups"]), 1)
        html = rm.unique_duplicate_row_html(lignes[0])
        self.assertIn("x_employee #5 : user_id=7, company_id=1 → user_id=null", html)
        self.assertIn("x_employee #2 : user_id=7, company_id=1 (", html)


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
CREATE TABLE ir_model_fields (id serial PRIMARY KEY, model varchar,
    name varchar, ttype varchar);
INSERT INTO ir_model_fields (model, name, ttype) VALUES
    ('hr.employee', 'user_id', 'many2one'),
    ('hr.employee', 'resource_id', 'many2one'),
    ('resource.resource', 'user_id', 'many2one');
CREATE TABLE account_journal (id int PRIMARY KEY, code varchar(5) NOT NULL,
    company_id int);
INSERT INTO account_journal VALUES
    (1, 'QRT1', 1), (2, 'QRT1', 1), (3, 'QRT1', 2), (4, 'QRT2', 1),
    (5, 'QRT1', 1), (6, 'ZYXWV', 1), (7, 'ZYXWV', 1);
CREATE TABLE resource_resource (id int PRIMARY KEY, user_id int);
INSERT INTO resource_resource VALUES (11, 7), (12, 7), (13, 7), (14, 8),
    (15, 9);
CREATE TABLE hr_employee (id int PRIMARY KEY, resource_id int NOT NULL,
    user_id int, company_id int);
INSERT INTO hr_employee VALUES (1, 11, 7, 1), (2, 12, 7, 1), (3, 13, 7, 2),
    (4, 14, 8, 1), (5, 15, 7, 1);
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
    {
        "module": "x_mod",
        "table": "account_journal",
        "constraint": "code_company_uniq",
        "columns": ["company_id", "code"],
    },
    {
        "module": "x_mod",
        "table": "hr_employee",
        "constraint": "user_uniq",
        "columns": ["user_id", "company_id"],
    },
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
                ("account_journal_code_company_uniq", 2, 5),
                ("hr_employee_user_uniq", 1, 3),
                ("x_chain_name_uniq", 1, 2),
                ("x_country_name_uniq", 1, 2),
                ("x_tag_code_company_uniq", 1, 2),
                ("x_tag_unique_name", 2, 5),
            ],
        )
        self.assertEqual(
            {r["constraint"]: r["strategy"] for r in rapport["rows"]}[
                "account_journal_code_company_uniq"
            ],
            "short_code",
        )
        self.assertEqual(
            sorted(r["constraint"] for r in rapport["manual"]),
            ["x_country_code_uniq", "x_link_pair_uniq"],
        )

    def ligne_de(self, nom):
        return [r for r in self.scan()["rows"] if r["constraint"] == nom]

    def test_short_codes_take_the_next_free_code_of_the_company(self):
        lignes = self.ligne_de("account_journal_code_company_uniq")
        fait = ucd.apply(self.base, lignes)
        self.assertEqual(fait["error"], "")
        self.assertEqual(
            self.sql("SELECT string_agg(code, ',' ORDER BY id) FROM account_journal"),
            "QRT1,QRT3,QRT1,QRT2,QRT4,ZYXWV,ZYXW1",
        )
        self.sql(
            "ALTER TABLE account_journal ADD CONSTRAINT account_journal_code_company_uniq"
            " UNIQUE (company_id, code)"
        )
        changes = {(m["table"], m["id"]): m for m in fait["members"]}
        self.assertEqual(len(changes), 5)
        self.assertEqual(changes[("account_journal", 1)]["new"], None)
        self.assertEqual(changes[("account_journal", 2)]["old"], {"code": "QRT1", "company_id": 1})
        self.assertEqual(changes[("account_journal", 2)]["new"], {"code": "QRT3"})
        self.assertEqual(changes[("account_journal", 5)]["group"], 1)

    def test_the_sql_short_code_matches_the_python_one(self):
        for orig, n, longueur in (
            ("QRT1", 2, 5), ("ZYXWV", 1, 5), ("ZYXWV", 12, 5), ("12", 3, 5), ("", 1, 5),
        ):
            expression = ucd.short_code_sql(f"'{orig}'::text", str(n), longueur)
            self.assertEqual(
                self.sql(f"SELECT {expression}"),
                ucd.short_code_value(orig, n, longueur),
            )

    def test_unlink_keeps_the_first_employee_and_its_resource(self):
        lignes = self.ligne_de("hr_employee_user_uniq")
        self.assertEqual(lignes[0]["related"]["table"], "resource_resource")
        fait = ucd.apply(self.base, lignes)
        self.assertEqual(fait["error"], "")
        self.assertEqual(
            self.sql(
                "SELECT string_agg(id || ':' || coalesce(user_id::text, '-'), ','"
                " ORDER BY id) FROM hr_employee"
            ),
            "1:7,2:-,3:7,4:8,5:-",
        )
        # La ressource suit l'employé quand elle porte le même utilisateur.
        self.assertEqual(
            self.sql(
                "SELECT string_agg(id || ':' || coalesce(user_id::text, '-'), ','"
                " ORDER BY id) FROM resource_resource"
            ),
            "11:7,12:-,13:7,14:8,15:9",
        )
        self.sql(
            "ALTER TABLE hr_employee ADD CONSTRAINT hr_employee_user_uniq"
            " UNIQUE (user_id, company_id)"
        )
        tables = sorted((m["table"], m["id"]) for m in fait["members"] if m["new"])
        self.assertEqual(
            tables, [("hr_employee", 2), ("hr_employee", 5), ("resource_resource", 12)]
        )

    def test_unlink_needs_a_many2one(self):
        self.sql("DELETE FROM ir_model_fields WHERE model = 'hr.employee' AND name = 'user_id'")
        rapport = self.scan()
        self.assertIn("hr_employee_user_uniq", [r["constraint"] for r in rapport["manual"]])
        self.assertNotIn("hr_employee_user_uniq", [r["constraint"] for r in rapport["rows"]])

    def test_an_unconfirmed_related_column_is_left_alone(self):
        self.sql("DELETE FROM ir_model_fields WHERE model = 'resource.resource'")
        lignes = self.ligne_de("hr_employee_user_uniq")
        self.assertIsNone(lignes[0]["related"])
        self.assertEqual(ucd.apply(self.base, lignes)["error"], "")
        self.assertEqual(self.sql("SELECT count(*) FROM resource_resource WHERE user_id IS NULL"), "0")
        self.assertEqual(self.sql("SELECT count(*) FROM hr_employee WHERE user_id IS NULL"), "2")

    def test_members_read_an_unrepaired_shape_without_change(self):
        manuelle = [r for r in self.scan()["manual"] if r["constraint"] == "x_link_pair_uniq"]
        lu = ucd.members(self.base, manuelle)
        self.assertEqual(lu["error"], "")
        self.assertEqual(
            [(m["id"], m["group"], m["old"], m["new"]) for m in lu["members"]],
            [(1, 1, {"a_id": 1, "b_id": 1}, None), (2, 1, {"a_id": 1, "b_id": 1}, None)],
        )
        self.assertEqual(self.sql("SELECT count(*) FROM x_link"), "2")

    def test_no_free_short_code_rolls_everything_back(self):
        self.sql(
            "CREATE TABLE x_short (id int PRIMARY KEY, code varchar(1), company_id int);"
            " INSERT INTO x_short SELECT g, 'Q', 1 FROM generate_series(1, 11) g;"
        )
        courte = ligne(
            table="x_short",
            constraint="x_short_code_uniq",
            columns=["code", "company_id"],
            strategy="short_code",
            column="code",
            length=1,
        )
        nom = [r for r in self.scan()["rows"] if r["constraint"] == "x_tag_unique_name"]
        fait = ucd.apply(self.base, nom + [courte])
        self.assertIn("no free short code in x_short_code_uniq", fait["error"])
        self.assertEqual(self.sql("SELECT count(DISTINCT code) FROM x_short"), "1")
        self.assertEqual(self.sql("SELECT count(*) FROM x_tag WHERE name LIKE '%[%'"), "1")

    def test_a_later_block_cannot_break_an_earlier_constraint(self):
        # Le code que reçoit la ligne 2 sous (code, company_id) est libre
        # dans sa société mais double la ligne 3 sous (code, flag).
        self.sql(
            "CREATE TABLE x_two (id int PRIMARY KEY, code varchar(5),"
            " company_id int, flag int);"
            " INSERT INTO x_two VALUES (1, 'QK1', 1, 1), (2, 'QK1', 1, 2),"
            " (3, 'QK2', 2, 2);"
        )
        commun = {"table": "x_two", "strategy": "short_code", "column": "code"}
        fait = ucd.apply(
            self.base,
            [
                ligne(constraint="x_two_flag_uniq", columns=["code", "flag"],
                      length=5, **commun),
                ligne(constraint="x_two_company_uniq",
                      columns=["code", "company_id"], length=5, **commun),
            ],
        )
        self.assertIn("duplicates remain in x_two_flag_uniq", fait["error"])
        self.assertEqual(
            self.sql("SELECT string_agg(code, ',' ORDER BY id) FROM x_two"),
            "QK1,QK1,QK2",
        )

    def test_members_pass_a_table_without_id(self):
        self.sql(
            "CREATE TABLE x_noid (a_id int, b_id int);"
            " INSERT INTO x_noid VALUES (1, 1), (1, 1);"
        )
        sans_id = {
            "module": "x_mod",
            "table": "x_noid",
            "constraint": "pair_uniq",
            "columns": ["a_id", "b_id"],
        }
        with (
            mock.patch.object(ucd, "declared", return_value=CONTRAINTES + [sans_id]),
            mock.patch.object(ucd, "dependencies", return_value={}),
            mock.patch.object(ucd, "moved", return_value={"x_done"}),
        ):
            manuelles = ucd.scan(self.base, "16.0")["manual"]
        self.assertIn("x_noid_pair_uniq", [r["constraint"] for r in manuelles])
        lu = ucd.members(self.base, manuelles)
        self.assertEqual(lu["error"], "")
        self.assertEqual(
            sorted({m["table"] for m in lu["members"]}), ["x_country", "x_link"]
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
