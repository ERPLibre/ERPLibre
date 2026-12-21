#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""La restauration de l'étape 1 lit la sauvegarde là où elle est.

image_db/ est un clone du dépôt public d'images : la sauvegarde d'un client
n'y est jamais copiée. La commande passe le chemin absolu de l'archive, que
db_restore.py lit tel quel, et cite chaque valeur pour bash.
"""

import inspect
import os
import shlex
import unittest

from script.database.db_restore import chemin_image
from script.todo.todo_upgrade import PYTHON_BIN, TodoUpgrade


def valeur(lst, option):
    return lst[lst.index(option) + 1]


class TestRestoreCommand(unittest.TestCase):
    def args(self, file_path, database="exemple_base", neutralize=False):
        """Les arguments que bash passe à db_restore.py."""
        return shlex.split(
            TodoUpgrade.restore_command(
                database, file_path, "/var/tmp/etat/restore.json", neutralize
            )
        )

    def test_the_image_is_the_absolute_path(self):
        lst = self.args("sauvegardes/exemple.zip")
        image = valeur(lst, "--image")
        self.assertEqual(image, os.path.abspath("sauvegardes/exemple.zip"))
        # db_restore.py lit un chemin tel quel, hors de image_db/.
        self.assertEqual(chemin_image(image), image)

    def test_a_path_with_spaces_and_quotes_stays_one_argument(self):
        chemin = "/srv/archive d'essai/copie (1).zip"
        lst = self.args(chemin, database="base d'essai")
        self.assertEqual(valeur(lst, "--image"), chemin)
        self.assertEqual(valeur(lst, "--database"), "base d'essai")

    def test_existing_options_are_kept(self):
        lst = self.args("/srv/a.zip", neutralize=True)
        self.assertEqual(lst[:2], [PYTHON_BIN, "./script/database/db_restore.py"])
        self.assertIn("--ignore_cache", lst)
        self.assertIn("--neutralize", lst)
        self.assertEqual(valeur(lst, "--filestore_json"), "/var/tmp/etat/restore.json")
        self.assertNotIn("--neutralize", self.args("/srv/a.zip"))

    def test_the_step_copies_nothing_into_image_db(self):
        # L'étape construit sa commande par restore_command et ne copie
        # pas l'archive : aucune écriture dans image_db/.
        source = inspect.getsource(TodoUpgrade.execute_odoo_upgrade)
        self.assertIn("self.restore_command(", source)
        self.assertNotIn('os.path.join("image_db"', source)
        self.assertNotIn("shutil.copy(self.file_path", source)


if __name__ == "__main__":
    unittest.main()
