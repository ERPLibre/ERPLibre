#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les champs stockés que le code déclare sans colonne dans la base,
mis à jour avec les modules dont le code devance la base.

Le relevé passe par le shell Odoo ; ici sa sortie est inventée. Les
modules x_mod, y_mod et leurs tables sont inventés.
"""

import json
import subprocess
import unittest
from unittest import mock

from script.odoo.migration import schema_behind_code as sbc
from script.todo import todo_upgrade as tu
from script.todo.todo_upgrade import TodoUpgrade

LIGNES = [
    {"model": "x.page", "table": "x_page", "column": "a_col", "module": "x_mod"},
    {"model": "x.page", "table": "x_page", "column": "b_col", "module": "x_mod"},
    {"model": "y.new", "table": "y_new", "column": "", "module": "y_mod"},
    {"model": "z.orphan", "table": "z_t", "column": "c", "module": ""},
]


class TestParse(unittest.TestCase):
    def test_marker_line_among_the_shell_noise(self):
        sortie = "a log line\n" + sbc.MARKER + json.dumps(LIGNES) + "\n>>> "
        self.assertEqual(sbc.parse_output(sortie), LIGNES)

    def test_no_marker_or_broken_json_is_none(self):
        self.assertIsNone(sbc.parse_output("Traceback ..."))
        self.assertIsNone(sbc.parse_output(sbc.MARKER + "[oops"))

    def test_by_module_skips_rows_without_module(self):
        self.assertEqual(
            sbc.by_module(LIGNES),
            {"x_mod": ["x_page.a_col", "x_page.b_col"], "y_mod": ["y_new"]},
        )

    def test_the_script_reads_and_never_commits(self):
        self.assertNotIn("commit", sbc.SHELL_SCRIPT)
        self.assertIn("information_schema.columns", sbc.SHELL_SCRIPT)


class TestScan(unittest.TestCase):
    def test_before_odoo_10_no_column_type_and_is_skipped(self):
        with mock.patch.object(sbc.subprocess, "run") as run:
            for version in ("8.0", "9.0"):
                self.assertEqual(
                    sbc.scan("x_base", version), {"rows": [], "error": ""}
                )
        run.assert_not_called()

    def lancer(self, stdout, stderr=""):
        fait = subprocess.CompletedProcess([], 0, stdout, stderr)
        with (
            mock.patch.object(sbc.rm, "shell_argv", return_value=["x"]),
            mock.patch.object(sbc.rm, "read_settings", return_value={}),
            mock.patch.object(sbc.subprocess, "run", return_value=fait),
        ):
            return sbc.scan("x_base", "12.0")

    def test_rows_come_from_the_shell(self):
        rendu = self.lancer(sbc.MARKER + json.dumps(LIGNES[:1]))
        self.assertEqual(rendu, {"rows": LIGNES[:1], "error": ""})

    def test_a_shell_that_fails_gives_its_last_line(self):
        rendu = self.lancer("", "Traceback\nKeyError: 'x'")
        self.assertEqual(rendu, {"rows": [], "error": "KeyError: 'x'"})


class TestMerge(unittest.TestCase):
    def test_a_module_level_with_its_version_joins_with_equal_versions(self):
        rendu = tu.merge_missing_columns(
            {},
            {"x_mod": ["x_page.a_col"], "y_gone": ["y_t.c"]},
            {"x_mod": "12.0.1.0"},
        )
        self.assertEqual(
            rendu,
            {
                "x_mod": {
                    "db_version": "12.0.1.0",
                    "code_version": "12.0.1.0",
                    "missing_depends": [],
                    "missing_columns": ["x_page.a_col"],
                }
            },
        )

    def test_a_module_already_ahead_keeps_its_entry(self):
        avance = {
            "x_mod": {
                "db_version": "12.0.1.0",
                "code_version": "12.0.2.0",
                "missing_depends": [],
            }
        }
        rendu = tu.merge_missing_columns(
            avance, {"x_mod": ["x_page.a_col"]}, {"x_mod": "12.0.1.0"}
        )
        self.assertEqual(rendu["x_mod"]["code_version"], "12.0.2.0")
        self.assertEqual(rendu["x_mod"]["missing_columns"], ["x_page.a_col"])
        self.assertNotIn("missing_columns", avance["x_mod"])


class TestPilot(unittest.TestCase):
    def test_code_ahead_adds_the_modules_missing_a_column(self):
        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.psql_lines = lambda *a, **k: ["x_mod|installed|12.0.1.0"]
        obj.source_manifests = lambda lst, version: {
            "x_mod": {"version": "1.0", "depends": []}
        }
        with mock.patch.object(
            sbc, "scan", return_value={"rows": LIGNES[:1], "error": ""}
        ) as scan:
            rendu = TodoUpgrade.code_ahead(obj, "x_base", 12)
        scan.assert_called_once_with("x_base", "12.0")
        self.assertEqual(rendu["x_mod"]["missing_columns"], ["x_page.a_col"])

    def test_a_failed_scan_is_said_and_leaves_the_step_to_redo(self):
        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.psql_lines = lambda *a, **k: ["x_mod|installed|12.0.1.0"]
        obj.source_manifests = lambda lst, version: {
            "x_mod": {"version": "2.0", "depends": []}
        }
        with (
            mock.patch.object(
                sbc, "scan", return_value={"rows": [], "error": "boom"}
            ),
            mock.patch("builtins.print") as imprime,
        ):
            rendu = TodoUpgrade.code_ahead(obj, "x_base", 12)
        self.assertIsNone(rendu)
        self.assertIn("boom", str(imprime.call_args))

    def test_a_missed_check_after_the_update_is_not_updated(self):
        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.dct_progression = {}
        obj.lst_command_executed = []
        obj.write_config = lambda: None
        obj.purge_transient_records = lambda *a: None
        obj.deactivate_orphan_views = lambda *a, **k: None
        obj.module_states = lambda *a: {}
        obj.restore_pending = lambda *a: {}
        obj.todo_upgrade_execute = lambda *a, **k: (0, "")
        notes = []
        obj.note_module_action = lambda *a: notes.append(a)
        avant = tu.merge_missing_columns(
            {}, {"x_mod": ["x_page.a_col"]}, {"x_mod": "12.0.1.0"}
        )
        obj.code_ahead = mock.Mock(side_effect=[avant, None])
        with (
            mock.patch.object(tu, "module_code_versions", return_value={}),
            mock.patch("builtins.print"),
        ):
            rendu = TodoUpgrade.update_code_ahead(obj, "x_base", 12)
        self.assertEqual(rendu["x_mod"]["status"], "failed")
        self.assertIn("missing columns: x_page.a_col", rendu["x_mod"]["detail"])
        self.assertEqual(notes[0][1], "update_failed")

    def test_messages_are_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        for cle in (
            "Cannot compare the stored fields with the columns of",
            "Every stored field has its column",
        ):
            self.assertIn(cle, TRANSLATIONS)


if __name__ == "__main__":
    unittest.main()
