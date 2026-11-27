#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le correctif de palier 18 → 19, exécuté contre un vrai PostgreSQL.

En 19, le rapport des sessions de Live Chat ne passe plus par une vue : la
vue de la 18 survivrait au saut et retiendrait une colonne que la 19 n'a
plus. Le correctif la retire ; seule l'exécution prouve qu'il libère la
colonne et qu'il se rejoue.
"""

import os
import shutil
import subprocess
import unittest

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
SQL = os.path.join(
    RACINE,
    "script",
    "odoo",
    "migration",
    "fix_migration_odoo180_to_odoo190.sql",
)


class TestVueRapportLivechat(unittest.TestCase):
    BASE = "tmp_fix_180_190_test"

    @classmethod
    def setUpClass(cls):
        if not shutil.which("psql") or not shutil.which("createdb"):
            raise unittest.SkipTest("PostgreSQL absent")
        subprocess.run(
            ["dropdb", "-w", "--if-exists", cls.BASE], capture_output=True
        )
        if subprocess.run(
            ["createdb", "-w", cls.BASE], capture_output=True
        ).returncode:
            raise unittest.SkipTest("createdb impossible")

    @classmethod
    def tearDownClass(cls):
        subprocess.run(
            ["dropdb", "-w", "--if-exists", cls.BASE], capture_output=True
        )

    def sql(self, requete):
        fait = subprocess.run(
            ["psql", "-X", "-w", "-q", "-d", self.BASE, "-tAc", requete],
            capture_output=True,
            text=True,
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        return fait.stdout.strip()

    def appliquer(self):
        fait = subprocess.run(
            ["psql", "-X", "-w", "-v", "ON_ERROR_STOP=1", "-d", self.BASE]
            + ["-f", SQL],
            capture_output=True,
            text=True,
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)

    def setUp(self):
        self.sql("DROP VIEW IF EXISTS im_livechat_report_channel")
        self.sql("DROP TABLE IF EXISTS discuss_channel")
        self.sql(
            "CREATE TABLE discuss_channel (id serial PRIMARY KEY,"
            " anonymous_name varchar)"
        )
        self.sql(
            "CREATE VIEW im_livechat_report_channel AS SELECT id,"
            " CASE WHEN anonymous_name IS NULL THEN 0 ELSE 1 END AS anonyme"
            " FROM discuss_channel"
        )

    def test_la_vue_part_et_libere_la_colonne(self):
        self.appliquer()
        self.assertEqual(
            self.sql(
                "SELECT count(*) FROM pg_class"
                " WHERE relname = 'im_livechat_report_channel'"
            ),
            "0",
        )
        self.sql("ALTER TABLE discuss_channel DROP COLUMN anonymous_name")

    def test_il_se_rejoue(self):
        self.appliquer()
        self.appliquer()

    def test_sans_la_vue_il_ne_fait_rien_de_mal(self):
        self.sql("DROP VIEW im_livechat_report_channel")
        self.appliquer()


if __name__ == "__main__":
    unittest.main()
