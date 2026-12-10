#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Un échec de la mise à jour de tous les modules ne passe pas en silence.

Sans surveillance, l'invite d'erreur répond « continuer » : la migration
poursuit avec des modules non mis à jour. `update_all_addons` l'annonce par
une ligne « ❌ », que le détecteur de problèmes relève, et le retient comme
événement d'échec, que le rapport HTML liste.
"""

import contextlib
import io
import os
import re
import unittest

from script.todo import migration_problems, todo_i18n
from script.todo.todo_upgrade import TodoUpgrade

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class UpdateAllCase(unittest.TestCase):
    def setUp(self):
        # PAS set_lang() : il persiste la langue dans env_var.sh, suivi par
        # git. On écrit la mémoïsation, et on la rend.
        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "en"

    def run_update(self, status):
        """(valeur rendue, texte affiché, progression, commandes lancées)."""
        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = {"config_database_name": "test_db"}
        upgrade.lst_command_executed = []
        upgrade.write_config = lambda: None
        upgrade.append_event_file = lambda event: None
        upgrade.note_step_log = lambda texte: None
        lst_cmd = []

        def execute(cmd, **kw):
            lst_cmd.append((cmd, kw))
            return status, cmd

        upgrade.todo_upgrade_execute = execute
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rendu = upgrade.update_all_addons("test_db", single_source_odoo=True)
        return rendu, out.getvalue(), upgrade.dct_progression, lst_cmd

    def test_failure_prints_a_problem_line(self):
        _rendu, texte, _dct, _cmd = self.run_update(1)
        lignes = [ligne for ligne in texte.splitlines() if ligne.startswith("❌")]
        self.assertEqual(len(lignes), 1)
        self.assertIn("test_db", lignes[0])
        detecteur = migration_problems.Scanner(database="test_db")
        detecteur.feed_text(texte)
        self.assertTrue(migration_problems.problems(detecteur.state))

    def test_failure_is_recorded_as_a_failed_event(self):
        rendu, _texte, dct, _cmd = self.run_update(1)
        self.assertEqual(rendu[0], 1)
        lst = dct.get("lst_event") or []
        self.assertEqual(len(lst), 1)
        self.assertEqual(lst[0]["status"], 1)
        self.assertIn("update_addons_all", lst[0]["name"])
        self.assertIn("test_db", lst[0]["name"])

    def test_missing_status_counts_as_failure(self):
        _rendu, texte, dct, _cmd = self.run_update(None)
        self.assertIn("❌", texte)
        self.assertEqual(dct["lst_event"][0]["status"], 1)

    def test_success_stays_quiet(self):
        rendu, texte, dct, lst_cmd = self.run_update(0)
        self.assertEqual(rendu[0], 0)
        self.assertNotIn("❌", texte)
        self.assertFalse(dct.get("lst_event"))
        self.assertEqual(len(lst_cmd), 1)
        self.assertIn("update_addons_all.sh test_db", lst_cmd[0][0])
        self.assertTrue(lst_cmd[0][1].get("single_source_odoo"))


class TestEveryFullUpdateGoesThroughTheHelper(unittest.TestCase):
    def test_no_direct_call_left(self):
        # Une mise à jour complète lancée à côté de `update_all_addons`
        # échouerait de nouveau sans ligne « ❌ » ni événement.
        with open(
            os.path.join(REPO, "script", "todo", "todo_upgrade.py"), encoding="utf-8"
        ) as handle:
            source = handle.read()
        appels = re.findall(r'f"\./script/addons/update_addons_all\.sh ', source)
        self.assertEqual(len(appels), 1)


if __name__ == "__main__":
    unittest.main()
