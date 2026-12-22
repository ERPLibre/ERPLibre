#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""La palette du site d'avant la 14 est reportée à chaque palier 14+.

OpenUpgrade convertit les classes de couleur des blocs sans convertir la
palette : sans report, les blocs prennent les couleurs par défaut d'Odoo.
"""

import os
import sys
import unittest
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)
sys.path.insert(
    0,
    os.path.normpath(
        os.path.join(
            os.path.dirname(__file__), "..", "script", "odoo", "migration"
        )
    ),
)

import report_migration as report  # noqa: E402
import theme_palette_repair as repair  # noqa: E402

PALETTE_12 = {"alpha": "#f15928", "beta": "#280353", "menu": "#280353"}


class TestTheRepair(unittest.TestCase):
    def lancer(self, version, palette=PALETTE_12, apply=True, rendu=None):
        with mock.patch.object(
            report, "database_version", return_value=version
        ), mock.patch.object(
            report, "read_settings", return_value={}
        ), mock.patch.object(
            report, "read_palette", return_value=palette
        ), mock.patch.object(
            report, "uses_alpha_classes", return_value=False
        ), mock.patch.object(
            report, "read_user_values", return_value={}
        ), mock.patch.object(
            report, "theme_pending", return_value=False
        ), mock.patch.object(
            report, "apply_theme", return_value=rendu
        ) as apply_theme:
            code = repair.repair("src", "db", apply=apply)
        return code, apply_theme

    def test_before_14_the_palette_is_still_read(self):
        code, apply_theme = self.lancer("13.0")
        self.assertEqual(code, 0)
        apply_theme.assert_not_called()

    def test_no_custom_palette_writes_nothing(self):
        code, apply_theme = self.lancer("18.0", palette={})
        self.assertEqual(code, 0)
        apply_theme.assert_not_called()

    def test_the_dry_run_writes_nothing(self):
        code, apply_theme = self.lancer("18.0", apply=False)
        self.assertEqual(code, 1)
        apply_theme.assert_not_called()

    def test_the_palette_only_the_header_stays(self):
        code, apply_theme = self.lancer(
            "18.0", rendu={"palette": True, "views": []}
        )
        self.assertEqual(code, 1)
        base, version, plan, _settings = apply_theme.call_args.args
        self.assertEqual((base, version), ("db", "18.0"))
        self.assertEqual(plan["o-color-1"], "#f15928")
        self.assertEqual(plan["menu"], "3")
        self.assertFalse(apply_theme.call_args.kwargs.get("headers", False))

    def test_a_failed_shell_is_a_failure(self):
        code, _ = self.lancer("18.0", rendu=None)
        self.assertEqual(code, 2)

    def test_the_assets_model_of_each_version(self):
        # web_editor.assets jusqu'à la 18, website.assets depuis la 19.
        self.assertIn(
            '"website.assets" if "website.assets" in env', report.THEME_SCRIPT
        )
        self.assertIn('"web_editor.assets"', report.THEME_SCRIPT)

    def test_a_palette_left_by_an_older_version_is_dropped_first(self):
        # Une règle « replace » d'un ancien format d'URL, ou d'un autre
        # bundle, fait répondre 500 à toutes les pages en 17+.
        script = report.THEME_SCRIPT
        self.assertIn("_get_related_bundle(", script)
        self.assertIn("r.path == url_custom and r.bundle == attendu", script)
        self.assertLess(
            script.index("perimees.unlink()"),
            script.index("Assets.make_scss_customization("),
        )
        # Le script passe par « % » : il doit rester formatable.
        self.assertIn("ERPLIBRE_THEME", script % {"data": "{}"})


class TestTheMigrationRunsIt(unittest.TestCase):
    def test_every_hop_from_14_runs_the_repair(self):
        chemin = os.path.join(
            os.path.dirname(__file__),
            "..",
            "script",
            "todo",
            "todo_upgrade.py",
        )
        with open(chemin, encoding="utf-8") as fichier:
            source = fichier.read()
        bloc = source.split("if next_version >= 14:", 1)[1][:400]
        self.assertIn("theme_palette_repair.py", bloc)
        self.assertIn("-s {database_name} -d {database_name_upgrade}", bloc)
        self.assertIn("--apply", bloc)


if __name__ == "__main__":
    unittest.main()
