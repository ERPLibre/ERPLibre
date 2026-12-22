#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""``odoo-bin --save`` writes ``install_theme = None``: the line must go.

The Odoo 13 and 14 forks read the string ``None`` as a theme name and log
``Cannot find theme name "None"`` at every start with ``-d``.
"""

import os
import re
import sys
import tempfile
import unittest

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.append(ROOT)

from script.config import drop_none_options as mod  # noqa: E402

SAVED = """[options]
addons_path = /x/addons
install_theme = None
uninstall = None
workers = 0
db_password = False

[x_section]
x_key = None
"""


class TestDropNoneOptions(unittest.TestCase):
    def test_drops_none_lines_of_options_only(self):
        text, dropped = mod.drop_none_options(SAVED)
        self.assertEqual(dropped, ["install_theme", "uninstall"])
        self.assertNotIn("install_theme", text)
        self.assertNotIn("uninstall", text)
        self.assertIn("workers = 0\n", text)
        self.assertIn("db_password = False\n", text)
        self.assertIn("[x_section]\nx_key = None\n", text)

    def test_keeps_value_containing_none(self):
        text, dropped = mod.drop_none_options("[options]\nx_mod = None_theme\n")
        self.assertEqual(dropped, [])
        self.assertEqual(text, "[options]\nx_mod = None_theme\n")

    def test_main_rewrites_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.conf")
            with open(path, "w") as f:
                f.write(SAVED)
            self.assertEqual(mod.main([path]), 0)
            with open(path) as f:
                self.assertNotIn("install_theme", f.read())

    def test_main_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(mod.main([os.path.join(tmp, "absent.conf")]), 0)

    def test_every_save_target_cleans_after(self):
        with open(os.path.join(ROOT, "Makefile")) as f:
            lines = f.read().splitlines()
        saves = [
            i
            for i, line in enumerate(lines)
            if re.search(r"--save\b", line) and "run.sh" in line
        ]
        self.assertTrue(saves)
        for i in saves:
            self.assertIn("drop_none_options.py", lines[i + 1], lines[i])


if __name__ == "__main__":
    unittest.main()
