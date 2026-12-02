#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""La migration dit quelles bases existantes elle va écraser.

Elle restaure la base de travail et recrée une copie par palier, en
supprimant ce qui porte déjà le nom. À l'invite du nom, ces bases sont
listées ; Entrée les écrase, le défaut, ou un autre nom est proposé.
"""

import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)

from script.todo import todo_i18n, todo_upgrade  # noqa: E402
from script.todo.todo_upgrade import (  # noqa: E402
    TodoUpgrade,
    names_written_by_migration,
)


def psql_disponible():
    try:
        return not subprocess.run(
            ["psql", "-X", "-w", "-d", "postgres", "-tAc", "SELECT 1"],
            capture_output=True,
            timeout=10,
        ).returncode
    except (OSError, subprocess.SubprocessError):
        return False


class TestTheNames(unittest.TestCase):
    def test_both_neutralize_branches_and_every_hop(self):
        self.assertEqual(
            names_written_by_migration("b", 12, 14),
            [
                "b",
                "b_upgrade_13",
                "b_upgrade_14",
                "b_neutralize",
                "b_neutralize_upgrade_13",
                "b_neutralize_upgrade_14",
            ],
        )


class TestThePrompt(unittest.TestCase):
    def demander(self, reponses, existe):
        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = {}
        with (
            mock.patch.object(upgrade, "ask", side_effect=reponses) as ask,
            mock.patch.object(
                TodoUpgrade,
                "existing_databases",
                side_effect=lambda lst: [n for n in lst if n in existe],
            ),
            mock.patch("builtins.print") as imprime,
        ):
            nom = upgrade.ask_database_name("defaut", 12, 14)
        texte = " ".join(
            str(a) for c in imprime.call_args_list for a in c.args
        )
        return nom, ask.call_count, texte

    def test_a_free_name_asks_nothing_more(self):
        nom, nb, texte = self.demander([""], existe=())
        self.assertEqual((nom, nb), ("defaut", 1))
        self.assertNotIn("defaut_upgrade_13", texte)

    def test_enter_overwrites_by_default(self):
        nom, nb, texte = self.demander(
            ["", ""], existe=("defaut_neutralize_upgrade_14",)
        )
        self.assertEqual((nom, nb), ("defaut", 2))
        self.assertIn("defaut_neutralize_upgrade_14", texte)

    def test_another_name_is_checked_in_turn(self):
        nom, nb, _ = self.demander(
            ["", "autre", ""], existe=("defaut", "autre_upgrade_13")
        )
        self.assertEqual((nom, nb), ("autre", 3))

    def test_the_messages_are_translated(self):
        for cle in (
            "These databases already exist and the migration will drop and"
            " recreate them",
            "Enter = overwrite them, or type another database name",
        ):
            entree = todo_i18n.TRANSLATIONS.get(cle)
            self.assertTrue(entree and entree["fr"] and entree["en"], cle)


@unittest.skipUnless(psql_disponible(), "pas de PostgreSQL joignable")
class TestTheServer(unittest.TestCase):
    BASE = "_erplibre_ecrase_x_upgrade_13"

    def setUp(self):
        subprocess.run(["createdb", self.BASE], capture_output=True)

    def tearDown(self):
        subprocess.run(
            ["dropdb", "--if-exists", self.BASE], capture_output=True
        )

    def test_only_the_existing_ones_come_back(self):
        lst = names_written_by_migration("_erplibre_ecrase_x", 12, 14)
        self.assertEqual(
            todo_upgrade.TodoUpgrade.existing_databases(lst), [self.BASE]
        )

    def test_a_dubious_name_never_reaches_the_query(self):
        self.assertEqual(
            TodoUpgrade.existing_databases(["x'; DROP DATABASE y; --"]), []
        )


if __name__ == "__main__":
    unittest.main()
