#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""La ligne qui suit la recherche des modules manquants, à l'étape 0.

Une liste vide n'imprime aucune ligne « ❌ », que les lecteurs du journal
prennent pour un échec. Une liste non vide imprime une ligne « ⚠️ » qui
nomme les modules et dit ce que l'étape 1 en fait.

Les tests conduisent `execute_odoo_upgrade` jusqu'au début de l'étape 1
avec un lanceur de commandes simulé : rien ne s'exécute, aucune base n'est
lue.
"""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

from script.todo import todo_i18n, todo_upgrade
from script.todo.todo_upgrade import TodoUpgrade


class _Etape1(Exception):
    """Levée par l'annonce de l'étape 1."""


class MissingModuleLineCase(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "en"
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.zip_path = os.path.join(self.tmp, "sauvegarde_inventee.zip")
        with zipfile.ZipFile(self.zip_path, "w") as zf:
            zf.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "version": "8.0",
                        "modules": {"base": "1.0", "module_invente": "1.0"},
                    }
                ),
            )

    def lancer(self, lst_missing, reprise=False):
        """Conduit l'étape 0, recherche comprise, jusqu'à l'étape 1.

        check_addons_exist rend lst_missing comme modules sans code. Avec
        reprise, la recherche est déjà faite et lst_missing vient de
        dct_progression. Rend la sortie imprimée.
        """
        obj = TodoUpgrade(todo=mock.MagicMock())
        obj.dct_progression = {
            "migration_file": self.zip_path,
            "target_odoo_version": "18.0",
            "state_0_install_odoo": True,
        }
        if reprise:
            obj.dct_progression["state_0_search_missing_module"] = True
            obj.dct_progression["lst_module_missing"] = list(lst_missing)

        def exec_command_live(cmd, **kwargs):
            if kwargs.get("return_status_and_output_and_command"):
                return 0, cmd, []
            return 0, cmd

        obj.execute = mock.MagicMock()
        obj.execute.exec_command_live.side_effect = exec_command_live

        def print_step(msg):
            if msg.startswith("1 -"):
                raise _Etape1()

        obj.print_step = print_step
        patches = [
            mock.patch.object(
                todo_upgrade,
                "UPGRADE_DATABASE_CONFIG_LOG",
                os.path.join(self.tmp, "absent.json"),
            ),
            mock.patch.object(
                todo_upgrade,
                "get_odoo_version",
                return_value=(
                    [{"odoo_version": "18.0"}],
                    ["odoo8.0", "odoo18.0"],
                    "odoo8.0",
                ),
            ),
            mock.patch.object(
                TodoUpgrade, "ask_ui", staticmethod(lambda preset=None: "cli")
            ),
            mock.patch.object(obj, "prompt_auto_execute"),
            mock.patch.object(obj, "write_config"),
            mock.patch.object(obj, "add_comment_progression"),
            mock.patch.object(obj, "record_event"),
            mock.patch.object(obj, "switch_odoo"),
            mock.patch.object(obj, "print_back_at_target"),
            mock.patch.object(
                obj,
                "check_addons_exist",
                return_value=(list(lst_missing), [], [], []),
            ),
            mock.patch.object(obj, "ask", side_effect=lambda p, default="": default),
            mock.patch.object(
                obj, "ask_gate", side_effect=lambda p, default="": default
            ),
        ]
        with contextlib.ExitStack() as pile:
            for p in patches:
                pile.enter_context(p)
            sortie = io.StringIO()
            with contextlib.redirect_stdout(sortie):
                with self.assertRaises(_Etape1):
                    obj.execute_odoo_upgrade()
        return sortie.getvalue()


class TestTheLineAfterTheSearch(MissingModuleLineCase):
    def test_an_empty_list_prints_no_failure(self):
        sortie = self.lancer([])
        self.assertIn("Search missing modules", sortie)
        self.assertNotIn("❌", sortie)
        self.assertNotIn("⚠️ -> Modules without code", sortie)

    def test_a_missing_module_is_named_as_a_warning(self):
        sortie = self.lancer(["module_invente"])
        self.assertNotIn("❌", sortie)
        lignes = [
            ligne
            for ligne in sortie.splitlines()
            if ligne.startswith("⚠️ -> Modules without code")
        ]
        self.assertEqual(len(lignes), 1, sortie)
        self.assertIn("module_invente", lignes[0])
        self.assertIn("step 1", lignes[0])

    def test_a_resume_names_the_modules_of_the_first_search(self):
        sortie = self.lancer(["module_invente"], reprise=True)
        self.assertNotIn("❌", sortie)
        lignes = [
            ligne
            for ligne in sortie.splitlines()
            if ligne.startswith("⚠️ -> Modules without code")
        ]
        self.assertEqual(len(lignes), 1, sortie)
        self.assertIn("module_invente", lignes[0])

    def test_a_resume_with_an_empty_list_prints_nothing(self):
        sortie = self.lancer([], reprise=True)
        self.assertIn("Search missing modules", sortie)
        self.assertNotIn("❌", sortie)
        self.assertNotIn("⚠️ -> Modules without code", sortie)


if __name__ == "__main__":
    unittest.main()
