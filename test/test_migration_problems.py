#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le détecteur de problèmes du journal de session d'une migration.

Les journaux sont inventés, construits ligne à ligne comme le pilote et
Odoo les écrivent ; la base x_base et les modules x_* sont inventés.
"""

import os
import re
import tempfile
import unittest
from unittest import mock

from script.todo import migration_problems as mp

JOURNAL = """\
⟦erplibre:attempt⟧
➤ Migration de la base x_base : /x/wt
🔷 1 - Import database from zip
2026-01-01 10:00:00,123 4242 ERROR x_base_neutralize odoo.modules.loading: Some modules are not loaded: ['x_mod']
❌ Sans leur code, Odoo n'a pas retiré : x_mod
🔹 4.0.J - Migrate database
2026-01-01 11:00:00,456 777 WARNING x_base_neutralize_upgrade_13 odoo.modules.graph: module x_mod: not installable, skipped
2026-01-01 11:00:01,456 778 WARNING x_base_neutralize_upgrade_13 odoo.modules.graph: module x_mod: not installable, skipped
⚠️ 3 vue(s) COW à revoir
🔷 6 - Migration finished
Traceback (most recent call last):
  File "x.py", line 1, in <module>
    boom()
ValueError: first

During handling of the above exception, another exception occurred:

Traceback (most recent call last):
  File "x.py", line 2, in <module>
selenium.common.exceptions.NoSuchDriverException: Message: Unable to obtain driver for firefox
"""


def scanner(texte=JOURNAL, connues=()):
    sc = mp.Scanner("x_base", connues=list(connues))
    sc.feed_text(texte)
    return sc


def par_signature(sc):
    return {p["signature"]: p for p in mp.problems(sc.state)}


class TestScan(unittest.TestCase):
    def test_each_kind_with_its_step(self):
        items = par_signature(scanner())
        erreur = items["odoo.modules.loading: Some modules are not loaded: …"]
        self.assertEqual((erreur["severity"], erreur["step"]), ("error", "1 - Import database from zip"))
        outil = next(p for s, p in items.items() if s.startswith("❌"))
        self.assertEqual(outil["kind"], "tool")
        avertissement = items["odoo.modules.graph: module …: not installable, skipped"]
        self.assertEqual(
            (avertissement["severity"], avertissement["count"], avertissement["step"]),
            ("warning", 2, "4.0.J - Migrate database"),
        )
        self.assertTrue(any(s.startswith("⚠") for s in items))

    def test_chained_tracebacks_give_each_exception(self):
        items = par_signature(scanner())
        self.assertIn("ValueError: first", items)
        selenium = next(s for s in items if "NoSuchDriverException" in s)
        self.assertEqual(items[selenium]["step"], "6 - Migration finished")
        self.assertNotIn("Traceback (most recent call last):", items)

    def test_names_vary_but_the_family_is_one(self):
        self.assertEqual(
            mp.signature("OpenUpgrade: Not dropping the column x_a in table x_b"),
            mp.signature("OpenUpgrade: Not dropping the column y_c in table y_d"),
        )
        self.assertEqual(
            mp.signature("odoo.modules.graph: module x_mod: not installable"),
            "odoo.modules.graph: module …: not installable",
        )

    def test_a_plain_name_is_known_by_its_place(self):
        """Un nom sans séparateur se remplace après « field », « model »… ;
        les mots de liaison qui suivent ces noms restent."""
        self.assertEqual(
            mp.signature("OpenUpgrade: Not dropping the column of field date of model x"),
            mp.signature("OpenUpgrade: Not dropping the column of field qty of model y"),
        )
        self.assertEqual(
            mp.signature("OpenUpgrade: Not dropping the column of field date of model x"),
            "OpenUpgrade: Not dropping the column of field … of model …",
        )
        self.assertEqual(
            mp.signature("odoo.modules.graph: module xa-xb-addons: not installable"),
            "odoo.modules.graph: module …: not installable",
        )

    def test_the_versioned_known_list_compiles_and_matches_its_families(self):
        connues = mp.read_known()
        with open(mp.KNOWN_FILE, encoding="utf-8") as fh:
            actives = [
                ligne for ligne in fh if ligne.strip() and not ligne.lstrip().startswith("#")
            ]
        self.assertEqual(len(connues), len(actives))
        self.assertTrue(all(raison for _motif, raison in connues))
        lignes = [
            "OpenUpgrade: Module x_mod: Not dropping the column of field date of model x.y",
            "odoo.modules.module: Missing 'license' key in manifest for 'x_mod', defaulting to LGPL-3",
            "odoo.addons.user_test.hooks: User test is installed, don't forget to uninstall it.",
            "OpenUpgrade: Failed to clean transient table x_wizard",
        ]
        for ligne in lignes:
            self.assertTrue(mp.known_reason(mp.signature(ligne), connues), ligne)
        for ligne in (
            "odoo.modules.loading: Some modules are not loaded, some dependencies or manifest may be missing: ['x_mod']",
            "odoo.schema: Table 'x_t': unable to set NOT NULL on column 'x_c'",
        ):
            self.assertFalse(mp.known_reason(mp.signature(ligne), connues), ligne)

    def test_numbers_and_database_are_normalized(self):
        self.assertEqual(
            mp.signature("x_base_neutralize_upgrade_13 took 3600 seconds", "x_base"),
            "<db> took N seconds",
        )

    def test_a_new_attempt_starts_empty_a_resume_does_not(self):
        sc = scanner()
        sc.feed_text("⟦erplibre:resume⟧\n❌ xafterresume\n")
        self.assertIn("❌ xafterresume", par_signature(sc))
        self.assertTrue(len(sc.state["problems"]) > 1)
        sc.feed_text("➤ Migration of the database x_base : /x/wt\n")
        self.assertEqual(sc.state["problems"], {})
        self.assertEqual(sc.state["attempts"], 2)

    def test_a_bad_query_keeps_its_table(self):
        """odoo.sql_db garde le nom de table de la requête refusée, avec ou
        sans guillemets ; les identifiants et chiffres restent remplacés."""
        a = mp.signature('odoo.sql_db: bad query: DELETE FROM "x_view" WHERE id IN (12)')
        self.assertEqual(a, "odoo.sql_db: bad query: DELETE FROM x_view WHERE id IN (N)")
        self.assertEqual(
            a, mp.signature("odoo.sql_db: bad query: DELETE FROM x_view WHERE id IN (3)")
        )
        self.assertNotEqual(
            a, mp.signature("odoo.sql_db: bad query: DELETE FROM x_model WHERE id IN (3)")
        )
        # Ailleurs, la table reste remplacée.
        self.assertEqual(
            mp.signature("odoo.x_logger: bad query: DELETE FROM x_view WHERE id IN (3)"),
            "odoo.x_logger: bad query: DELETE FROM … WHERE id IN (N)",
        )

    def test_a_traceback_under_unable_to_delete_is_not_an_error(self):
        """Odoo journalise en INFO « Unable to delete », avec sa trace, une
        exception qu'il a interceptée ; ses traces enchaînées ne comptent
        pas non plus. Une trace sous une autre ligne INFO ou DEBUG — un
        plantage après la dernière ligne de progression — compte."""
        sc = scanner(
            "🔷 4 - Upgrade\n"
            "2026-01-01 10:00:00,123 42 INFO x_base x.ir_model: Unable to delete 3@x.menu\n"
            "Traceback (most recent call last):\n"
            '  File "x.py", line 1, in f\n'
            "KeyError: 3\n"
            "\n"
            "During handling of the above exception, another exception occurred:\n"
            "\n"
            "Traceback (most recent call last):\n"
            '  File "x.py", line 2, in g\n'
            "x.exceptions.MissingError: x_missing\n"
            "2026-01-01 10:00:01,123 42 DEBUG x_base x.x_logger: x_debug\n"
            "Traceback (most recent call last):\n"
            '  File "x.py", line 3, in h\n'
            "ValueError: x_quiet\n"
            "x_other_line\n"
            "Traceback (most recent call last):\n"
            '  File "x.py", line 4, in i\n'
            "ValueError: x_loud\n",
        )
        self.assertEqual(list(par_signature(sc)), ["ValueError: …"])
        self.assertEqual(par_signature(sc)["ValueError: …"]["count"], 2)

    def test_a_tool_line_cut_inside_a_traceback_takes_its_exception(self):
        sc = scanner(
            "❌ , line 129, in run\n"
            "    self.x_shell()\n"
            '  File "<string>", line 87, in <module>\n'
            "KeyError: 'x.model'\n"
            '❌ x_dir/x.py", line 5, in shell\n'
            "✅ x_done\n"
            "❌ x_real failure\n"
        )
        items = par_signature(sc)
        self.assertIn("KeyError: …", items)
        self.assertEqual(items["KeyError: …"]["kind"], "traceback")
        # Un morceau sans trace qui le suit reste une ligne de l'outil.
        self.assertIn('❌ …", line N, in shell', items)
        self.assertIn("❌ … failure", items)
        self.assertEqual(len(items), 3)

    def test_old_logs_take_the_step_from_the_prompt(self):
        sc = scanner(
            "💬 Appuyez pour continuer 4.2.C - Uninstall module (b = …) : \n❌ xfail\n"
        )
        self.assertEqual(par_signature(sc)["❌ xfail"]["step"], "4.2.C - Uninstall module")


class TestLimits(unittest.TestCase):
    def test_warnings_never_evict_an_error(self):
        with mock.patch.dict(mp.MAX_PROBLEMS, {"warning": 2}):
            sc = scanner("⚠ xa\n⚠ xb\n⚠ xc\n❌ xerror\n")
        severites = [p["severity"] for p in mp.problems(sc.state)]
        self.assertEqual(severites.count("warning"), 2)
        self.assertIn("error", severites)
        self.assertEqual(sc.state["dropped"], {"warning": 1})


class TestKnownAndStatus(unittest.TestCase):
    def test_known_signatures_stay_listed_but_do_not_count(self):
        connues = [(re.compile(r"not installable, skipped"), "x_reason")]
        sc = scanner(connues=connues)
        connu = par_signature(sc)["odoo.modules.graph: module …: not installable, skipped"]
        self.assertEqual(connu["known"], "x_reason")
        resume = mp.summary(sc.state)
        self.assertEqual(resume["known"], 1)
        self.assertTrue(mp.detected(sc.state))
        self.assertFalse(mp.detected(mp.empty_state()))

    def test_known_file_format(self):
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".txt") as fh:
            fh.write("# commentaire\n\n^x_sig   # raison x\n[bad(regex # ignorée\n")
        self.addCleanup(os.remove, fh.name)
        connues = mp.read_known(fh.name)
        self.assertEqual(len(connues), 1)
        self.assertEqual(connues[0][1], "raison x")

    def test_the_versioned_list_parses(self):
        self.assertIsInstance(mp.read_known(), list)


class TestIncremental(unittest.TestCase):
    def test_reads_only_what_was_added_and_waits_for_a_full_line(self):
        with tempfile.TemporaryDirectory() as dossier:
            log = os.path.join(dossier, "x.log")
            with open(log, "w") as fh:
                fh.write("🔷 2 - Update all\n❌ xone\n❌ xpart")
            etat = mp.update(log, "x_base", connues=[])
            self.assertEqual(list(par_signature(mp.Scanner(state=etat, connues=[]))), ["❌ xone"])
            with open(log, "a") as fh:
                fh.write("ial\n❌ xone\n")
            etat = mp.update(log, "x_base", connues=[])
            items = {p["signature"]: p for p in mp.problems(etat)}
            self.assertEqual(items["❌ xone"]["count"], 2)
            self.assertIn("❌ xpartial", items)
            # Un journal remplacé, plus court : relu depuis le début.
            with open(log, "w") as fh:
                fh.write("❌ xnew\n")
            etat = mp.update(log, "x_base", connues=[])
            self.assertEqual([p["signature"] for p in mp.problems(etat)], ["❌ xnew"])

    def test_a_missing_log_gives_an_empty_state(self):
        self.assertEqual(mp.update("/x_none/x.log")["problems"], {})


class TestMarkers(unittest.TestCase):
    def test_driver_marks_numbered_substeps_only(self):
        from script.todo.todo_upgrade import TodoUpgrade

        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.lst_command_executed = []
        obj.dct_progression = {}
        obj.write_config = lambda: None
        obj.open_step_log = lambda msg: None
        with mock.patch("builtins.print") as imprime:
            TodoUpgrade.add_comment_progression(obj, "4.2.C - Uninstall module")
            TodoUpgrade.add_comment_progression(obj, "uninstall - no code for: x_mod")
        sorties = [c.args[0] for c in imprime.call_args_list]
        self.assertEqual(sorties, ["🔹 4.2.C - Uninstall module"])

    def test_batch_sessions_write_the_attempt_and_resume_marks(self):
        import inspect

        from script.todo import migration_batch as mb

        source = inspect.getsource(mb.run)
        self.assertIn("{ATTEMPT_MARK}", source)
        self.assertIn("{RESUME_MARK}", source)


if __name__ == "__main__":
    unittest.main()
