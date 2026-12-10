#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les tables de modèle sans clé primaire, réparées avant que le palier
ne crée une clé étrangère vers elles.

Le pilote pose sa question oui par défaut et garde ce qu'il a fait pour
le rapport. Quand PostgreSQL répond, l'outil s'exerce sur une petite base
inventée. Les tables x_*, y_* sont inventées.
"""

import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from script.odoo.migration import missing_primary_keys as mpk
from script.odoo.migration import report_migration as rm
from script.todo import todo_upgrade as tu
from script.todo.todo_upgrade import TodoUpgrade

PILOTE = Path(tu.__file__)


def ligne(table="x_msg", nulls=0, duplicates=0, copies=0):
    return {
        "table": table,
        "nulls": nulls,
        "duplicates": duplicates,
        "copies": copies,
        "repairable": not nulls,
    }


class TestSql(unittest.TestCase):
    def test_only_repairable_tables_in_one_transaction(self):
        sql = mpk.apply_sql([ligne(), ligne("y_null", nulls=2)])
        self.assertEqual(
            sql, 'BEGIN;\nALTER TABLE "x_msg" ADD PRIMARY KEY (id);\nCOMMIT;'
        )
        self.assertEqual(mpk.apply_sql([ligne("y_dup", nulls=1)]), "")

    def test_repeated_ids_are_undone_before_the_key(self):
        sql = mpk.apply_sql([ligne("y_dup", duplicates=2)])
        dedoublonnage = "\n".join(mpk.dedupe_sql("y_dup"))
        self.assertIn(dedoublonnage, sql)
        self.assertLess(
            sql.index(dedoublonnage),
            sql.index('ALTER TABLE "y_dup" ADD PRIMARY KEY (id);'),
        )

    def test_a_strange_table_name_is_refused(self):
        with self.assertRaises(ValueError):
            mpk.ident('x"; DROP TABLE y; --')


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
    def lancer(self, obj, lignes, fait=None, erreur=""):
        with (
            mock.patch.object(
                mpk, "scan", return_value={"rows": lignes, "error": erreur}
            ),
            mock.patch.object(mpk, "apply", return_value=fait) as apply,
            mock.patch("builtins.print"),
        ):
            rendu = TodoUpgrade.restore_missing_primary_keys(obj, "x_base")
        return rendu, apply

    def rec(self, obj):
        return obj.dct_progression["primary_keys_restored"]["x_base"]

    def test_yes_by_default_adds_and_keeps_the_trace(self):
        obj = FauxPilote(reponse=None)
        rendu, apply = self.lancer(
            obj, [ligne()], {"added": ["x_msg"], "error": ""}
        )
        self.assertEqual(obj.questions[0][1], "y")
        apply.assert_called_once()
        self.assertEqual(rendu[0]["action"], "added")
        lignes = rm.primary_key_rows(obj.dct_progression)
        self.assertEqual([r["action"] for r in lignes], ["added"])
        self.assertNotIn("s-modified", rm.primary_key_row_html(lignes[0]))

    def test_null_ids_are_reported_without_question(self):
        obj = FauxPilote()
        rendu, apply = self.lancer(obj, [ligne("y_null", nulls=2)])
        self.assertEqual(obj.questions, [])
        apply.assert_not_called()
        self.assertEqual(rendu[0]["action"], "manual")
        lignes = rm.primary_key_rows(obj.dct_progression)
        self.assertIn("2 null id", lignes[0]["detail"])
        self.assertIn("s-modified", rm.primary_key_row_html(lignes[0]))

    def test_repeated_ids_are_asked_then_repaired(self):
        obj = FauxPilote(reponse=None)
        rendu, apply = self.lancer(
            obj,
            [ligne("y_dup", duplicates=3, copies=1)],
            {"added": ["y_dup"], "error": ""},
        )
        self.assertEqual(obj.questions[0][1], "y")
        apply.assert_called_once()
        self.assertEqual(rendu[0]["action"], "added")
        lignes = rm.primary_key_rows(obj.dct_progression)
        self.assertEqual(
            lignes[0]["detail"], "1 exact copy deleted, 2 renumbered"
        )

    def test_declined_changes_nothing(self):
        obj = FauxPilote(reponse="n")
        rendu, apply = self.lancer(obj, [ligne()])
        apply.assert_not_called()
        self.assertEqual(rendu[0]["action"], "declined")

    def test_failure_marks_every_table(self):
        obj = FauxPilote()
        rendu, _ = self.lancer(
            obj, [ligne(), ligne("x_b")], {"added": [], "error": "boom"}
        )
        self.assertEqual({r["action"] for r in rendu}, {"failed"})

    def test_a_resume_keeps_what_the_first_pass_did(self):
        obj = FauxPilote()
        self.lancer(obj, [ligne()], {"added": ["x_msg"], "error": ""})
        self.assertIsNone(self.lancer(obj, [])[0])
        self.assertEqual(self.rec(obj)["rows"][0]["action"], "added")

    def test_check_failure_is_kept_and_blocks_the_step(self):
        obj = FauxPilote()
        rendu, _ = self.lancer(obj, [], erreur="boom")
        self.assertIs(rendu, False)
        lignes = rm.primary_key_rows(obj.dct_progression)
        self.assertEqual([r["action"] for r in lignes], ["check_failed"])


class TestWiring(unittest.TestCase):
    def test_before_the_foreign_keys_at_step_1_and_each_clone(self):
        texte = PILOTE.read_text(encoding="utf-8")
        for base in ("database_name", "last_database_name"):
            cle = texte.index(f"self.restore_missing_primary_keys({base})")
            etrangeres = texte.index(
                f"self.repair_missing_foreign_keys({base})", cle
            )
            self.assertLess(etrangeres - cle, 200, base)

    def test_again_right_before_the_update_of_step_2(self):
        texte = PILOTE.read_text(encoding="utf-8")
        debut = texte.index("if self.needs_update_all(self.dct_progression")
        cle = texte.index(
            "self.restore_missing_primary_keys(database_name)", debut
        )
        mise_a_jour = texte.index("update_addons_all.sh", debut)
        self.assertLess(cle, mise_a_jour)

    def test_a_rewind_forgets_it(self):
        self.assertIn("primary_keys_restored", tu.STEP_OWNED_KEY[1])

    def test_messages_are_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        cles = [
            tu.MSG_PRIMARY_KEYS_ASK,
            rm.PRIMARY_KEYS_INTRO,
            "Primary keys restored",
            "Cannot check the primary keys of",
            "Adding the primary keys failed, nothing changed",
            "Every model table has its primary key",
            "null id(s)",
            "duplicate id(s)",
            "exact copy(ies) to delete",
            "row(s) to renumber",
            "Table",
        ] + list(rm.PRIMARY_KEYS_ACTION.values())
        for cle in cles:
            self.assertIn(cle, TRANSLATIONS)

    def test_section_in_the_report(self):
        html = rm.decisions_html(
            {
                "decisions": {
                    "primary_keys_restored": rm.primary_key_rows(
                        {
                            "primary_keys_restored": {
                                "x_base": {"rows": [ligne()], "error": ""}
                            }
                        }
                    )
                }
            }
        )
        self.assertIn(rm.t("Primary keys restored"), html)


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
CREATE TABLE x_msg (id serial NOT NULL, a_text varchar);
INSERT INTO x_msg (a_text) VALUES ('a'), ('b');
CREATE TABLE x_ok (id serial PRIMARY KEY);
CREATE TABLE x_uniq (id serial NOT NULL);
CREATE UNIQUE INDEX x_uniq_id ON x_uniq (id);
CREATE TABLE y_dup (id serial NOT NULL, a_text varchar, a_json json);
INSERT INTO y_dup VALUES (1, 'a', '{}'), (1, 'a', '{}'), (1, 'b', '{}'),
    (2, 'c', NULL), (3, 'd', NULL), (3, 'e', NULL);
SELECT setval('y_dup_id_seq', 1);
CREATE SEQUENCE y_null_seq;
CREATE TABLE y_null (id int DEFAULT nextval('y_null_seq'));
INSERT INTO y_null VALUES (1), (NULL);
CREATE TABLE y_rel (a_id int, b_id int);
CREATE TABLE y_noseq (id int NOT NULL);
CREATE TABLE x_child (id serial PRIMARY KEY, msg_id int);
"""


@unittest.skipUnless(_psql_disponible(), "PostgreSQL absent")
class TestOnARealDatabase(unittest.TestCase):
    """Une base inventée, créée et détruite par le test."""

    def setUp(self):
        self.base = f"test_missing_primary_keys_{os.getpid()}"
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
        sortie, erreur = mpk._psql(self.base, SCHEMA, read_only=False)
        self.assertIsNotNone(sortie, erreur)

    def test_adds_the_key_then_a_foreign_key_to_it_works(self):
        rapport = mpk.scan(self.base)
        self.assertEqual(rapport["error"], "")
        self.assertEqual(
            rapport["rows"],
            [
                ligne(),
                ligne("y_dup", duplicates=3, copies=1),
                ligne("y_null", nulls=1),
            ],
        )
        _s, erreur = mpk._psql(
            self.base,
            "ALTER TABLE x_child ADD FOREIGN KEY (msg_id) REFERENCES x_msg(id)",
            read_only=False,
        )
        self.assertIn("no unique constraint", erreur)
        self.assertEqual(
            mpk.apply(self.base, rapport["rows"]),
            {"added": ["x_msg", "y_dup"], "error": ""},
        )
        self.assertEqual(
            mpk.main(["-d", self.base]), 1, "y_null reste signalée"
        )
        sortie, erreur = mpk._psql(
            self.base,
            "ALTER TABLE x_child ADD FOREIGN KEY (msg_id) REFERENCES x_msg(id)",
            read_only=False,
        )
        self.assertEqual(erreur, "")
        sortie, _ = mpk._psql(
            self.base,
            "SELECT conname FROM pg_constraint"
            " WHERE conrelid = 'x_msg'::regclass AND contype = 'p'",
        )
        self.assertEqual(sortie.strip(), "x_msg_pkey")

    def test_repeated_ids_keep_the_first_row_and_renumber_the_others(self):
        mpk.apply(self.base, mpk.scan(self.base)["rows"])
        sortie, _ = mpk._psql(
            self.base, "SELECT id, a_text FROM y_dup ORDER BY id"
        )
        self.assertEqual(
            sortie.split(), ["1|a", "2|c", "3|d", "4|b", "5|e"]
        )
        sortie, _ = mpk._psql(
            self.base,
            "SELECT count(*) FROM pg_constraint"
            " WHERE conrelid = 'y_dup'::regclass AND contype = 'p'",
        )
        self.assertEqual(sortie.strip(), "1")


if __name__ == "__main__":
    unittest.main()
