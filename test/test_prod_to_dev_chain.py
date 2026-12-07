#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""make db_restore_prod_client et migrate_prod_to_test.sh suivent la chaîne
de TODO › Execute › Database › Restore from backup (.zip) :
db_restore.py --ignore_cache (et --neutralize à partir d'Odoo 16), puis
update_prod_to_dev.sh.

« make -n » seulement : aucune base n'est touchée.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]


def make(*args):
    return subprocess.run(
        ["make", "--no-print-directory", *args],
        cwd=RACINE,
        capture_output=True,
        text=True,
        check=False,
    )


@unittest.skipUnless(shutil.which("make"), "make absent")
class TestRestoreProdClient(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.mkdtemp(prefix="el_prod_")
        self.addCleanup(shutil.rmtree, dossier, True)
        self.sauvegarde = os.path.join(dossier, "client.zip")
        Path(self.sauvegarde).write_text("")

    def test_the_chain_of_todo_on_a_path(self):
        res = make("-n", "db_restore_prod_client", f"BACKUP={self.sauvegarde}")
        self.assertEqual(res.returncode, 0, res.stderr)
        lignes = [ligne for ligne in res.stdout.splitlines() if "./script/" in ligne]
        self.assertEqual(len(lignes), 2, res.stdout)
        restore, dev = lignes
        self.assertIn("db_restore.py --database prod_client_neutralize", restore)
        self.assertIn(f'--image "$(realpath "{self.sauvegarde}")" ', restore)
        self.assertIn("--ignore_cache", restore)
        self.assertIn("supporte_neutralisation", restore)
        self.assertEqual(
            dev.strip(), "./script/addons/update_prod_to_dev.sh prod_client_neutralize"
        )

    def test_a_path_with_spaces_stays_one_argument(self):
        sauvegarde = os.path.join(os.path.dirname(self.sauvegarde), "a b.zip")
        Path(sauvegarde).write_text("")
        res = make("-n", "db_restore_prod_client", f"BACKUP={sauvegarde}")
        restore = next(
            ligne for ligne in res.stdout.splitlines() if "db_restore" in ligne
        )
        image = restore.split("--image ", 1)[1].split(" --ignore_cache", 1)[0]
        # Le mot du shell, tel que bash le passera à db_restore.py.
        sortie = subprocess.run(
            ["bash", "-c", f'for mot in {image}; do echo "$mot"; done'],
            cwd=RACINE,
            capture_output=True,
            text=True,
        )
        self.assertEqual(sortie.stdout.splitlines(), [sauvegarde])

    def test_the_database_name_is_chosen(self):
        res = make("-n", "db_restore_prod_client", f"BACKUP={self.sauvegarde}", "DB=x")
        self.assertIn("--database x_neutralize", res.stdout)
        self.assertIn("update_prod_to_dev.sh x_neutralize", res.stdout)

    def test_no_backup_restores_nothing(self):
        for args in ((), ("BACKUP=/absent/client.zip",)):
            with self.subTest(args=args):
                res = make("db_restore_prod_client", *args)
                self.assertNotEqual(res.returncode, 0)
                self.assertNotIn("db_restore.py", res.stdout)


class TestMigrateProdToTest(unittest.TestCase):
    SCRIPT = RACINE / "script" / "database" / "migrate_prod_to_test.sh"

    def test_it_hands_over_to_update_prod_to_dev(self):
        texte = self.SCRIPT.read_text()
        self.assertIn('exec ./script/addons/update_prod_to_dev.sh "$1"', texte)
        self.assertNotIn("--dev prod", texte)

    def test_a_missing_database_is_refused(self):
        res = subprocess.run(
            ["bash", str(self.SCRIPT)], cwd=RACINE, capture_output=True, text=True
        )
        self.assertEqual(res.returncode, 1)
        self.assertIn("Usage", res.stdout)


if __name__ == "__main__":
    unittest.main()
