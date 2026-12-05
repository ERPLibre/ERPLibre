#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les codes de langue qu'une version renomme ou retire, réparés avant
OpenUpgrade.

Le plan se lit dans la table et dans l'xmlid que garde le CSV de la cible ;
une langue retirée sans correspondance est signalée, jamais touchée. Le
pilote pose sa question oui par défaut, juste avant OpenUpgrade, et garde
ce qu'il a fait pour le rapport. Quand PostgreSQL répond, la réparation
s'exerce sur une petite base inventée : renommage, fusion, clé restaurée.
Les codes de la table de l'outil sont réels ; xx_OLD et xx_NEW sont
inventés.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.odoo.migration import lang_code_repair as lcr
from script.odoo.migration import report_migration as rm
from script.todo import todo_upgrade as tu
from script.todo.todo_upgrade import TodoUpgrade

PILOTE = Path(__file__).resolve().parent.parent / "script" / "todo" / "todo_upgrade.py"


def langue(code, id_=1, active=False, xmlids=None):
    return {
        "id": id_,
        "code": code,
        "iso_code": code.split("_")[0],
        "active": active,
        "xmlids": xmlids if xmlids is not None else [],
    }


CIBLE_13 = {
    "en_US": {"xmlid": "base.lang_en", "iso_code": "en"},
    "ar_001": {"xmlid": "base.lang_ar", "iso_code": "ar"},
    "fil_PH": {"xmlid": "base.lang_fil", "iso_code": "fil"},
}


class TestPlan(unittest.TestCase):
    def test_the_table_renames_what_the_version_renames(self):
        paires, non_resolus = lcr.plan(
            [
                langue("ar_AA", 3, True, ["base.lang_ar"]),
                langue("fil", 4, False, ["base.lang_fil"]),
                langue("en_US", 1, True, ["base.lang_en"]),
            ],
            "13.0",
            CIBLE_13,
        )
        self.assertEqual(
            [(p["old"], p["new"], p["merge"], p["source"]) for p in paires],
            [("ar_AA", "ar_001", False, "table"), ("fil", "fil_PH", False, "table")],
        )
        self.assertEqual(paires[0]["new_xmlid"], "base.lang_ar")
        self.assertEqual(paires[0]["new_iso"], "ar")
        self.assertTrue(paires[0]["active"])
        self.assertEqual(non_resolus, [])

    def test_an_existing_new_code_means_a_merge(self):
        paires, _ = lcr.plan(
            [langue("fil_PH", 4), langue("tl_PH", 9)],
            "14.0",
            {"tl_PH": {"xmlid": "base.lang_tl", "iso_code": "tl"}},
        )
        self.assertEqual(len(paires), 1)
        self.assertTrue(paires[0]["merge"])
        self.assertEqual(paires[0]["new_xmlid"], "base.lang_tl")

    def test_a_future_rename_is_found_by_the_xmlid_of_the_target(self):
        # Une version inventée qui garde base.lang_xx sous un autre code.
        paires, non_resolus = lcr.plan(
            [langue("xx_OLD", 5, True, ["base.lang_xx"])],
            "77.0",
            {"xx_NEW": {"xmlid": "base.lang_xx", "iso_code": "xx"}},
        )
        self.assertEqual(
            [(p["old"], p["new"], p["source"]) for p in paires],
            [("xx_OLD", "xx_NEW", "xmlid")],
        )
        self.assertEqual(non_resolus, [])

    def test_a_language_dropped_without_replacement_is_only_reported(self):
        paires, non_resolus = lcr.plan(
            [langue("xx_OLD", 5, True, ["base.lang_xx"])],
            "77.0",
            {"en_US": {"xmlid": "base.lang_en", "iso_code": "en"}},
        )
        self.assertEqual(paires, [])
        self.assertEqual(
            non_resolus,
            [{"code": "xx_OLD", "active": True, "xmlids": ["base.lang_xx"]}],
        )

    def test_a_custom_language_without_base_xmlid_is_left_alone(self):
        paires, non_resolus = lcr.plan(
            [langue("xx_OLD", 5, True, ["x_module.lang_xx"])],
            "77.0",
            {"en_US": {"xmlid": "base.lang_en", "iso_code": "en"}},
        )
        self.assertEqual((paires, non_resolus), ([], []))

    def test_without_the_target_list_only_the_table_counts(self):
        paires, non_resolus = lcr.plan(
            [langue("km_KM", 2, False, ["base.lang_km"]), langue("xx_OLD")],
            "12.0",
            None,
        )
        self.assertEqual([p["new"] for p in paires], ["km_KH"])
        self.assertEqual(paires[0]["new_xmlid"], "")
        self.assertEqual(non_resolus, [])


class TestTargetList(unittest.TestCase):
    def test_read_from_the_checkout_of_the_target(self):
        with tempfile.TemporaryDirectory() as racine:
            chemin = os.path.join(racine, "odoo77.0", lcr.LANG_CSV)
            os.makedirs(os.path.dirname(chemin))
            with open(chemin, "w", encoding="utf-8") as fichier:
                fichier.write(
                    '"id","name","code","iso_code"\n"base.lang_xx","Xx","xx_NEW","xx"\n'
                )
            self.assertEqual(
                lcr.target_languages("77.0", racine),
                {"xx_NEW": {"xmlid": "base.lang_xx", "iso_code": "xx"}},
            )
            self.assertIsNone(lcr.target_languages("9.0", racine))


class TestSql(unittest.TestCase):
    def test_keys_dropped_before_the_repair_and_restored_after(self):
        sql = lcr.apply_sql(
            [{"old": "ar_AA", "new": "ar_001", "new_xmlid": "", "new_iso": ""}],
            CIBLE_13,
        )
        leve = sql.index("DROP CONSTRAINT")
        repare = sql.index("pg_temp.erplibre_lang('ar_AA'")
        remet = sql.index("ADD CONSTRAINT")
        self.assertLess(leve, repare)
        self.assertLess(repare, remet)
        self.assertIn("'base.lang_ar'", sql)
        self.assertIn("pg_temp.", sql)

    def test_a_quote_cannot_escape_its_literal(self):
        sql = lcr.apply_sql(
            [{"old": "x'y", "new": "z", "new_xmlid": "", "new_iso": ""}]
        )
        self.assertIn("'x''y'", sql)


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


def paire(**extra):
    p = {
        "old": "ar_AA",
        "new": "ar_001",
        "merge": False,
        "active": True,
        "source": "table",
        "new_xmlid": "base.lang_ar",
        "new_iso": "ar",
    }
    p.update(extra)
    return p


class TestPilot(unittest.TestCase):
    def lancer(self, obj, scan, fait=None):
        with (
            mock.patch.object(lcr, "scan", return_value=scan),
            mock.patch.object(lcr, "apply", return_value=fait) as apply,
            mock.patch("builtins.print"),
        ):
            rendu = TodoUpgrade.repair_lang_codes(obj, "x_base_13", 13)
        return rendu, apply

    def test_nothing_to_repair_asks_nothing(self):
        obj = FauxPilote()
        rendu, apply = self.lancer(obj, {"rows": [], "unresolved": [], "error": ""})
        self.assertIsNone(rendu)
        self.assertEqual(obj.questions, [])
        apply.assert_not_called()
        rec = obj.dct_progression["lang_code_repair"]["x_base_13"]
        self.assertEqual((rec["version"], rec["rows"]), ("13.0", []))

    def test_yes_by_default_repairs_and_keeps_the_trace(self):
        obj = FauxPilote(reponse=None)
        rendu, apply = self.lancer(
            obj,
            {"rows": [paire()], "unresolved": [], "error": ""},
            {"actions": {"ar_AA": "renamed"}, "error": ""},
        )
        self.assertEqual(obj.questions[0][1], "y")
        apply.assert_called_once()
        self.assertEqual(rendu[0]["action"], "renamed")
        rec = obj.dct_progression["lang_code_repair"]["x_base_13"]
        self.assertEqual(rec["rows"][0]["action"], "renamed")
        self.assertIn("1/1 repaired", obj.lst_command_executed[-1])

    def test_declined_changes_nothing(self):
        obj = FauxPilote(reponse="n")
        rendu, apply = self.lancer(
            obj, {"rows": [paire()], "unresolved": [], "error": ""}
        )
        apply.assert_not_called()
        self.assertEqual(rendu[0]["action"], "declined")

    def test_a_failed_transaction_marks_every_language(self):
        obj = FauxPilote()
        rendu, _ = self.lancer(
            obj,
            {
                "rows": [paire(), paire(old="fil", new="fil_PH")],
                "unresolved": [],
                "error": "",
            },
            {"actions": {}, "error": "ERROR: deadlock"},
        )
        self.assertEqual({r["action"] for r in rendu}, {"failed"})
        self.assertIn("deadlock", rendu[0]["error"])

    def test_a_resume_keeps_what_the_first_pass_repaired(self):
        obj = FauxPilote()
        self.lancer(
            obj,
            {"rows": [paire()], "unresolved": [], "error": ""},
            {"actions": {"ar_AA": "renamed"}, "error": ""},
        )
        self.lancer(obj, {"rows": [], "unresolved": [], "error": ""})
        rec = obj.dct_progression["lang_code_repair"]["x_base_13"]
        self.assertEqual([r["action"] for r in rec["rows"]], ["renamed"])

    def test_a_failed_check_is_kept_for_the_report(self):
        obj = FauxPilote()
        rendu, apply = self.lancer(
            obj, {"rows": [], "unresolved": [], "error": "psql: refused"}
        )
        self.assertIs(rendu, False)
        apply.assert_not_called()
        rec = obj.dct_progression["lang_code_repair"]["x_base_13"]
        self.assertEqual(rec["error"], "psql: refused")


class TestWiring(unittest.TestCase):
    def test_repaired_right_before_openupgrade(self):
        texte = PILOTE.read_text(encoding="utf-8")
        reparation = texte.index("self.repair_lang_codes(database_name_upgrade")
        purge = texte.index("self.purge_transient_records(database_name_upgrade)")
        openupgrade = texte.index("lst_upgrade_odoo[index] = cmd_upgrade")
        self.assertLess(reparation, purge)
        self.assertLess(purge, openupgrade)

    def test_a_rewind_forgets_it(self):
        self.assertIn("lang_code_repair", tu.STEP_OWNED_KEY[4])

    def test_messages_are_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        cles = [
            tu.MSG_LANG_REPAIR_ASK,
            rm.LANG_REPAIR_INTRO,
            "Language codes repaired before OpenUpgrade",
            "merged into",
            "merged into an existing language",
            "found by the xmlid of the target",
            "leaves the target version without a replacement",
        ] + list(rm.LANG_REPAIR_ACTION.values())
        for cle in cles:
            self.assertIn(cle, TRANSLATIONS)


class TestReport(unittest.TestCase):
    def test_rows_and_section(self):
        progression = {
            "lang_code_repair": {
                "x_base_13": {
                    "version": "13.0",
                    "rows": [
                        dict(paire(), action="renamed"),
                        dict(
                            paire(old="fil_PH", new="tl_PH", merge=True),
                            action="merged",
                        ),
                    ],
                    "unresolved": [
                        {"code": "xx_OLD", "active": True, "xmlids": ["base.lang_xx"]}
                    ],
                    "error": "",
                },
                "x_base_14": {
                    "version": "14.0",
                    "rows": [],
                    "unresolved": [],
                    "error": "",
                },
            }
        }
        lignes = rm.lang_code_repair_rows(progression)
        self.assertEqual(
            [r["action"] for r in lignes],
            ["renamed", "merged", "unresolved", "nothing_found"],
        )
        page = rm.decisions_html({"decisions": {"lang_code_repair": lignes}})
        self.assertIn("ar_AA → ar_001", page)
        self.assertIn("(3)", page)
        self.assertEqual(page.count("s-modified"), 1)
        with mock.patch.object(rm, "t", side_effect=lambda x: f"<{x}>"):
            rendu = rm.lang_code_repair_row_html(lignes[1])
        self.assertIn("&lt;merged into an existing language&gt;", rendu)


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
CREATE TABLE res_lang (id serial PRIMARY KEY, code varchar UNIQUE NOT NULL,
    iso_code varchar, active boolean);
CREATE TABLE ir_model_data (id serial PRIMARY KEY, module varchar,
    name varchar, model varchar, res_id integer, noupdate boolean,
    UNIQUE (module, name));
CREATE TABLE ir_model_fields (id serial PRIMARY KEY, name varchar,
    model varchar, ttype varchar, translate boolean);
CREATE TABLE ir_default (id serial PRIMARY KEY, field_id integer,
    json_value text);
CREATE TABLE ir_translation (id serial PRIMARY KEY,
    lang varchar REFERENCES res_lang(code), type varchar, name varchar,
    res_id integer, src text, value text);
CREATE TABLE res_partner (id serial PRIMARY KEY, lang varchar);
CREATE TABLE website (id serial PRIMARY KEY,
    default_lang_id integer REFERENCES res_lang(id));
CREATE TABLE website_lang_rel (website_id integer,
    lang_id integer REFERENCES res_lang(id) ON DELETE CASCADE,
    PRIMARY KEY (website_id, lang_id));
INSERT INTO res_lang (id, code, iso_code, active) VALUES
    (1, 'en_US', 'en', true), (5, 'xx_OLD', 'xx', true),
    (6, 'yy_OLD', 'yy', true), (7, 'yy_NEW', 'yy', false);
INSERT INTO ir_model_data (module, name, model, res_id) VALUES
    ('base', 'lang_en', 'res.lang', 1), ('base', 'lang_xx', 'res.lang', 5),
    ('base', 'lang_yy_old', 'res.lang', 6),
    ('base', 'lang_yy', 'res.lang', 7);
INSERT INTO ir_model_fields (id, name, model, ttype) VALUES
    (40, 'lang', 'res.partner', 'selection');
INSERT INTO ir_default (field_id, json_value) VALUES (40, '"xx_OLD"');
INSERT INTO ir_translation (lang, type, name, res_id, src, value) VALUES
    ('xx_OLD', 'model', 'res.partner,name', 1, 'a', 'b'),
    ('yy_OLD', 'model', 'res.partner,name', 1, 'a', 'old'),
    ('yy_NEW', 'model', 'res.partner,name', 1, 'a', 'new');
INSERT INTO res_partner (lang) VALUES ('xx_OLD'), ('yy_OLD');
INSERT INTO website (id, default_lang_id) VALUES (1, 6);
INSERT INTO website_lang_rel VALUES (1, 6), (1, 7), (2, 6);
"""


@unittest.skipUnless(_psql_disponible(), "PostgreSQL absent")
class TestOnARealDatabase(unittest.TestCase):
    """Une base inventée, créée et détruite par le test."""

    def setUp(self):
        self.base = f"test_lang_code_repair_{os.getpid()}"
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
        sortie, erreur = lcr._psql(self.base, requete, read_only=False)
        self.assertIsNotNone(sortie, erreur)
        return sortie.strip()

    def test_rename_and_merge_in_one_transaction(self):
        cible = {
            "en_US": {"xmlid": "base.lang_en", "iso_code": "en"},
            "xx_NEW": {"xmlid": "base.lang_xx", "iso_code": "xx"},
            "yy_NEW": {"xmlid": "base.lang_yy", "iso_code": "yy"},
        }
        paires, _ = lcr.plan(lcr.read_languages(self.base), "77.0", cible)
        paires.append(
            dict(
                old="yy_OLD",
                new="yy_NEW",
                merge=True,
                active=True,
                source="table",
                new_xmlid="base.lang_yy",
                new_iso="yy",
            )
        )
        with mock.patch.object(lcr, "target_languages", return_value=cible):
            fait = lcr.apply(self.base, paires, "77.0")
        self.assertEqual(
            fait, {"actions": {"xx_OLD": "renamed", "yy_OLD": "merged"}, "error": ""}
        )
        self.assertEqual(
            self.sql(
                "SELECT string_agg(code || ':' || active, ',' ORDER BY id) FROM res_lang"
            ),
            "en_US:true,xx_NEW:true,yy_NEW:true",
        )
        self.assertEqual(
            self.sql("SELECT string_agg(lang, ',' ORDER BY id) FROM res_partner"),
            "xx_NEW,yy_NEW",
        )
        # La traduction déjà présente dans la nouvelle langue l'emporte.
        self.assertEqual(
            self.sql(
                "SELECT string_agg(lang || ':' || value, ',' ORDER BY id) FROM ir_translation"
            ),
            "xx_NEW:b,yy_NEW:new",
        )
        self.assertEqual(self.sql("SELECT json_value FROM ir_default"), '"xx_NEW"')
        self.assertEqual(self.sql("SELECT default_lang_id FROM website"), "7")
        self.assertEqual(
            self.sql(
                "SELECT string_agg(website_id || '-' || lang_id, ',' ORDER BY 1) FROM website_lang_rel"
            ),
            "1-7,2-7",
        )
        # Ce que la cible ne charge plus est retiré : la mise à jour ne
        # supprime pas la langue qui reste.
        self.assertEqual(
            self.sql(
                "SELECT string_agg(name || '>' || res_id, ',' ORDER BY name) FROM ir_model_data"
            ),
            "lang_en>1,lang_xx>5,lang_yy>7",
        )
        self.assertEqual(
            self.sql(
                "SELECT count(*) FROM pg_constraint WHERE contype = 'f'"
                " AND conrelid = 'ir_translation'::regclass"
            ),
            "1",
        )
        paires, _ = lcr.plan(lcr.read_languages(self.base), "77.0", cible)
        self.assertEqual(paires, [])

    def test_translated_jsonb_keys_follow_whatever_the_table(self):
        # Dès 16 : un _table qui ne se déduit pas du modèle, et une table
        # ir_translation restée après la conversion.
        self.sql(
            "CREATE TABLE ir_act_window (id serial PRIMARY KEY, name jsonb);"
            "INSERT INTO ir_act_window (name) VALUES"
            ' (\'{"en_US": "A", "xx_OLD": "S"}\'),'
            ' (\'{"xx_OLD": "vieux", "xx_NEW": "neuf"}\');'
            "INSERT INTO ir_model_fields (name, model, ttype, translate)"
            " VALUES ('name', 'ir.actions.act_window', 'char', true)"
        )
        fait = lcr.apply(
            self.base,
            [{"old": "xx_OLD", "new": "xx_NEW", "new_xmlid": "", "new_iso": ""}],
            "77.0",
        )
        self.assertEqual(fait["error"], "")
        self.assertEqual(
            self.sql(
                "SELECT string_agg(name::text, '|' ORDER BY id) FROM ir_act_window"
            ),
            '{"en_US": "A", "xx_NEW": "S"}|{"xx_NEW": "neuf"}',
        )

    def test_a_failure_changes_nothing(self):
        # Une contrainte qui refuse le nouveau code : la transaction tombe
        # au milieu, après la levée des clés.
        self.sql(
            "ALTER TABLE res_partner ADD CONSTRAINT x_refus CHECK (lang <> 'xx_NEW')"
        )
        fait = lcr.apply(
            self.base,
            [{"old": "xx_OLD", "new": "xx_NEW", "new_xmlid": "", "new_iso": ""}],
            "77.0",
        )
        self.assertIn("x_refus", fait["error"])
        self.assertEqual(self.sql("SELECT code FROM res_lang WHERE id = 5"), "xx_OLD")
        self.assertEqual(
            self.sql(
                "SELECT count(*) FROM pg_constraint WHERE contype = 'f'"
                " AND conrelid = 'ir_translation'::regclass"
            ),
            "1",
        )


if __name__ == "__main__":
    unittest.main()
