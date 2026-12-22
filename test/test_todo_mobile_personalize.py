#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""TODO › Exécution › Run › Mobile : la personnalisation de l'application.

Aucune commande ne part : l'exécuteur est un Mock qui retient ce qu'on lui
passe, shutil.which et la famille de paquets sont doublés.

Ce que ces tests gardent :

- rsync et perl, qu'appelle rename_android.sh, se vérifient avant la
  première question ; un outil absent se propose à l'installation, la
  commande affichée avant la question, et un refus arrête tout sans rien
  lancer ;
- un renommage en échec arrête l'installation là : ni image, ni
  compilation, ni écriture de `src/.env.production` ; la commande qui remet
  le dépôt s'affiche et ne s'exécute pas ;
"""

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.argv = ["todo.py"]

from script.todo import mobile_adb  # noqa: E402
from script.todo import todo_i18n  # noqa: E402
from script.todo import todo_install  # noqa: E402
from script.todo import todo as todo_module  # noqa: E402
from script.todo.todo import TODO  # noqa: E402


def _which(presents):
    """Un shutil.which qui ne trouve que les binaires de `presents`, un
    ensemble que le test peut remplir pendant l'appel."""
    return lambda binaire: f"/usr/bin/{binaire}" if binaire in presents else None


class LesOutilsDuRenommage(unittest.TestCase):
    def setUp(self):
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)
        self.todo = TODO.__new__(TODO)
        self.todo.execute = mock.Mock()
        self.todo.execute.exec_command_live.return_value = 0

    def _verifier(self, presents, reponses):
        """(rendu, input doublé, sortie) de _mobile_rename_preflight."""
        sortie = io.StringIO()
        with (
            mock.patch.object(
                todo_module.shutil, "which", side_effect=_which(presents)
            ),
            mock.patch.object(todo_install, "family", return_value="apt-get"),
            mock.patch("builtins.input", side_effect=reponses) as entree,
            contextlib.redirect_stdout(sortie),
        ):
            rendu = self.todo._mobile_rename_preflight()
        return rendu, entree, sortie.getvalue()

    def test_both_present_asks_nothing(self):
        rendu, entree, _ = self._verifier({"rsync", "perl"}, [])
        self.assertTrue(rendu)
        entree.assert_not_called()
        self.todo.execute.exec_command_live.assert_not_called()

    def test_a_refusal_installs_nothing_and_stops(self):
        rendu, entree, sortie = self._verifier({"perl"}, ["n"])
        self.assertFalse(rendu)
        self.assertEqual(1, entree.call_count)
        self.todo.execute.exec_command_live.assert_not_called()
        # La commande s'affiche AVANT la question, et seul l'outil absent
        # s'installe.
        self.assertIn("Will execute: sudo apt-get install -y rsync", sortie)
        self.assertIn("needs these missing tools: rsync", sortie)
        self.assertIn("the app is left as it is: rsync", sortie)

    def test_a_yes_installs_both_and_goes_on(self):
        presents = set()

        def installer(commande, **_kw):
            if "install" in commande:
                presents.update({"rsync", "perl"})
            return 0

        self.todo.execute.exec_command_live.side_effect = installer
        rendu, _, sortie = self._verifier(presents, ["y"])
        self.assertTrue(rendu)
        lances = [
            a[0][0] for a in self.todo.execute.exec_command_live.call_args_list
        ]
        self.assertEqual(
            ["sudo apt-get update", "sudo apt-get install -y rsync perl"],
            lances,
        )
        self.assertNotIn("left as it is", sortie)

    def test_a_failed_install_stops(self):
        self.todo.execute.exec_command_live.return_value = 100
        rendu, _, sortie = self._verifier(set(), ["y"])
        self.assertFalse(rendu)
        self.assertIn("the app is left as it is: rsync, perl", sortie)

    def test_the_menu_stops_before_any_question_or_command(self):
        with (
            mock.patch.object(todo_module.dotenv, "find_dotenv"),
            mock.patch.object(todo_module.dotenv, "get_key", return_value=""),
            mock.patch.object(todo_module, "STRINGS_FILE", "/nulle/part"),
            mock.patch.object(
                TODO, "_mobile_rename_preflight", return_value=False
            ),
            mock.patch("builtins.input") as entree,
        ):
            self.todo.callback_make_mobile_home({})
        entree.assert_not_called()
        self.todo.execute.exec_command_live.assert_not_called()


class UnRenommageEnEchec(unittest.TestCase):
    def setUp(self):
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)
        self.todo = TODO.__new__(TODO)
        self.todo.execute = mock.Mock()

    def _lancer(self, reponses, statut):
        """(commandes lancées, input doublé, set_key doublé, sortie)."""
        self.todo.execute.exec_command_live.return_value = statut
        sortie = io.StringIO()
        with (
            mock.patch.object(todo_module.dotenv, "find_dotenv"),
            mock.patch.object(todo_module.dotenv, "get_key", return_value=""),
            mock.patch.object(todo_module.dotenv, "set_key") as ecrire,
            mock.patch.object(todo_module, "STRINGS_FILE", "/nulle/part"),
            mock.patch.object(
                TODO, "_mobile_rename_preflight", return_value=True
            ),
            mock.patch.object(mobile_adb, "adb_path", return_value=None),
            mock.patch("builtins.input", side_effect=reponses) as entree,
            contextlib.redirect_stdout(sortie),
        ):
            self.todo.callback_make_mobile_home({})
        lances = [
            a[0][0] for a in self.todo.execute.exec_command_live.call_args_list
        ]
        return lances, entree, ecrire, sortie.getvalue()

    def test_the_failure_stops_before_the_picture_and_the_build(self):
        # Personnalisation : nom, paquet, site, sujet changé, débogage,
        # whisper, ABI, livereload, image oui.
        reponses = ["y", "", "", "", "Fiche", "", "", "", "", "y"]
        lances, entree, ecrire, sortie = self._lancer(reponses, 1)
        self.assertEqual(1, len(lances))
        self.assertIn("./rename_android.sh", lances[0])
        self.assertEqual(len(reponses), entree.call_count)
        ecrire.assert_not_called()
        self.assertIn("Renaming the app failed (exit code 1)", sortie)
        self.assertIn("half-renamed", sortie)
        self.assertIn("git -C mobile/erplibre_home_mobile restore .", sortie)
        self.assertIn("git -C mobile/erplibre_home_mobile status --short", sortie)

    def test_the_restore_command_is_never_run(self):
        lances, _, _, _ = self._lancer([""], 127)
        self.assertFalse(any("restore" in c for c in lances), lances)

    def test_a_success_goes_on_to_the_build_questions(self):
        lances, entree, _, sortie = self._lancer(["", "1", ""], 0)
        self.assertEqual(2, len(lances))
        self.assertTrue(lances[-1].endswith("./mobile/compile_and_run.sh"))
        self.assertNotIn("Renaming the app failed", sortie)


if __name__ == "__main__":
    unittest.main()
