#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les rapports du menu Système : où ils tombent, avec quels droits."""

import os
import stat
import sys
import tempfile
import unittest
from datetime import datetime

sys.argv = ["todo.py"]
from script.todo import system_rapport  # noqa: E402

MAINTENANT = datetime(2026, 1, 2, 3, 4, 5)


class TestSauver(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name

    def test_file_is_0600_and_dir_0700(self):
        chemin = system_rapport.sauver(
            "diagnostic", ["a", "b"], racine=self.tmp, maintenant=MAINTENANT
        )
        self.assertEqual(
            chemin,
            os.path.join(
                self.tmp,
                "private",
                "diagnostic",
                "diagnostic_2026-01-02_030405.txt",
            ),
        )
        self.assertEqual(stat.S_IMODE(os.stat(chemin).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(chemin)).st_mode), 0o700)
        with open(chemin, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "a\nb\n")

    def test_same_second_does_not_overwrite(self):
        un = system_rapport.sauver("x", ["1"], racine=self.tmp, maintenant=MAINTENANT)
        deux = system_rapport.sauver("x", ["2"], racine=self.tmp, maintenant=MAINTENANT)
        trois = system_rapport.sauver(
            "x", ["3"], racine=self.tmp, maintenant=MAINTENANT
        )
        self.assertTrue(deux.endswith("x_2026-01-02_030405_2.txt"))
        self.assertTrue(trois.endswith("x_2026-01-02_030405_3.txt"))
        with open(un, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "1\n")

    def test_an_existing_dir_is_set_back_to_0700(self):
        dossier = os.path.join(self.tmp, "private", "diagnostic")
        os.makedirs(dossier)
        os.chmod(dossier, 0o755)
        system_rapport.sauver("x", ["1"], racine=self.tmp, maintenant=MAINTENANT)
        self.assertEqual(stat.S_IMODE(os.stat(dossier).st_mode), 0o700)

    def test_default_root_is_checkout_not_cwd(self):
        self.assertTrue(
            os.path.isfile(
                os.path.join(
                    system_rapport.racine_checkout(),
                    "script",
                    "todo",
                    "todo.py",
                )
            )
        )


if __name__ == "__main__":
    unittest.main()
