#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""L'auto-réponse pilotée par un fichier, et l'invite publiée en attente.

Une interface qui fait tourner la migration ailleurs (une session tmux)
coche ou décoche l'auto-réponse en écrivant `ERPLIBRE_AUTO_FILE`, et sait
qu'une invite attend par `ERPLIBRE_PROMPT_FILE`. Ces tests passent par de
vrais descripteurs : `select` ne sait pas lire un faux objet.
"""

import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)

from script.todo import auto_ask  # noqa: E402

ENV = (
    auto_ask.ENV_ENABLED,
    auto_ask.ENV_DELAY,
    auto_ask.ENV_AUTO_FILE,
    auto_ask.ENV_PROMPT_FILE,
)


class LiveCase(unittest.TestCase):
    """Un dossier temporaire, l'environnement rendu tel quel, stdin réel."""

    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="auto_ask_live_")
        self.addCleanup(shutil.rmtree, self.dossier, True)
        avant = {cle: os.environ.get(cle) for cle in ENV}

        def remettre():
            for cle, valeur in avant.items():
                if valeur is None:
                    os.environ.pop(cle, None)
                else:
                    os.environ[cle] = valeur

        self.addCleanup(remettre)
        for cle in ENV:
            os.environ.pop(cle, None)
        self.drapeau = os.path.join(self.dossier, "auto")
        self.invite = os.path.join(self.dossier, "prompt.json")
        self.stdin_original = sys.stdin
        self.addCleanup(setattr, sys, "stdin", self.stdin_original)
        poll = mock.patch.object(auto_ask, "POLL", 0.05)
        poll.start()
        self.addCleanup(poll.stop)

    def stdin_ouvert(self):
        """Un tuyau OUVERT : rien à lire tant qu'on n'écrit pas."""
        lecture, ecriture = os.pipe()
        handle = os.fdopen(lecture)
        self.addCleanup(handle.close)
        sys.stdin = handle
        return ecriture

    def stdin_ferme(self):
        lecture, ecriture = os.pipe()
        os.close(ecriture)
        handle = os.fdopen(lecture)
        self.addCleanup(handle.close)
        sys.stdin = handle

    def plus_tard(self, secondes, action):
        fil = threading.Timer(secondes, action)
        fil.start()
        self.addCleanup(fil.cancel)

    def demander(self, *args, **kwargs):
        sortie = io.StringIO()
        reel = sys.stdout
        sys.stdout = sortie
        try:
            return auto_ask.ask(*args, **kwargs), sortie.getvalue()
        finally:
            sys.stdout = reel


class TestTheFlagFile(LiveCase):
    def test_set_then_read(self):
        auto_ask.set_auto(self.drapeau, True)
        self.assertTrue(auto_ask.read_auto(self.drapeau))
        auto_ask.set_auto(self.drapeau, False)
        self.assertFalse(auto_ask.read_auto(self.drapeau))
        # Écriture atomique : aucun fichier temporaire ne reste à côté.
        self.assertEqual(os.listdir(self.dossier), ["auto"])

    def test_a_missing_flag_reads_as_off(self):
        self.assertFalse(auto_ask.read_auto(self.drapeau))

    def test_the_file_overrides_the_environment(self):
        os.environ[auto_ask.ENV_AUTO_FILE] = self.drapeau
        os.environ[auto_ask.ENV_ENABLED] = "1"
        self.assertFalse(auto_ask.enabled())
        auto_ask.set_auto(self.drapeau, True)
        self.assertTrue(auto_ask.enabled())

    def test_export_off_keeps_both_files(self):
        os.environ[auto_ask.ENV_AUTO_FILE] = self.drapeau
        os.environ[auto_ask.ENV_PROMPT_FILE] = self.invite
        auto_ask.export(False)
        self.assertEqual(os.environ[auto_ask.ENV_AUTO_FILE], self.drapeau)
        self.assertEqual(os.environ[auto_ask.ENV_PROMPT_FILE], self.invite)


class TestThePublishedPrompt(LiveCase):
    def test_absent_or_invalid_reads_as_none(self):
        self.assertIsNone(auto_ask.read_prompt(self.invite))
        with open(self.invite, "w") as handle:
            handle.write("{pas du json")
        self.assertIsNone(auto_ask.read_prompt(self.invite))

    def test_it_exists_while_waiting_then_disappears(self):
        os.environ[auto_ask.ENV_PROMPT_FILE] = self.invite
        vu = {}

        def frappe(prompt=""):
            vu.update(auto_ask.read_prompt(self.invite) or {})
            return "z"

        with mock.patch("builtins.input", frappe):
            reponse, _ = self.demander("\x1b[1mQ ?\x1b[0m ", default="d")
        self.assertEqual(reponse, "z")
        self.assertEqual(vu["prompt"], "Q ? ")
        self.assertEqual(vu["default"], "d")
        self.assertFalse(vu["auto"])
        self.assertIsInstance(vu["since"], float)
        self.assertFalse(os.path.exists(self.invite))

    def test_it_is_removed_even_on_error(self):
        os.environ[auto_ask.ENV_PROMPT_FILE] = self.invite
        with mock.patch("builtins.input", side_effect=EOFError):
            with self.assertRaises(EOFError):
                self.demander("Q ? ")
        self.assertFalse(os.path.exists(self.invite))


class TestTheLiveRead(LiveCase):
    def setUp(self):
        super().setUp()
        os.environ[auto_ask.ENV_AUTO_FILE] = self.drapeau
        os.environ[auto_ask.ENV_PROMPT_FILE] = self.invite

    def test_flag_off_waits_for_the_answer(self):
        ecriture = self.stdin_ouvert()
        self.addCleanup(os.close, ecriture)
        auto_ask.set_auto(self.drapeau, False)
        self.plus_tard(0.3, lambda: os.write(ecriture, b"tape\n"))
        reponse, _ = self.demander("Q ? ", default="d", seconds=0.1)
        self.assertEqual(reponse, "tape")

    def test_ticking_the_box_answers_a_waiting_prompt(self):
        ecriture = self.stdin_ouvert()
        self.addCleanup(os.close, ecriture)
        auto_ask.set_auto(self.drapeau, False)
        vu = {}

        def cocher():
            vu["avant"] = auto_ask.read_prompt(self.invite)
            auto_ask.set_auto(self.drapeau, True)

        self.plus_tard(0.2, cocher)
        debut = time.monotonic()
        reponse, sortie = self.demander("Q ? ", default="d", seconds=0.2)
        self.assertEqual(reponse, "d")
        self.assertLess(time.monotonic() - debut, 3)
        self.assertFalse(vu["avant"]["auto"])
        self.assertIn("⏱", sortie)
        self.assertFalse(os.path.exists(self.invite))

    def test_flag_on_counts_down_to_the_default(self):
        ecriture = self.stdin_ouvert()
        self.addCleanup(os.close, ecriture)
        auto_ask.set_auto(self.drapeau, True)
        vu = {}
        self.plus_tard(
            0.1, lambda: vu.update(auto_ask.read_prompt(self.invite) or {})
        )
        reponse, sortie = self.demander("Q ? ", default="d", seconds=0.3)
        self.assertEqual(reponse, "d")
        self.assertTrue(vu["auto"])
        self.assertTrue(sortie.startswith("⏱0.3s Q ? "))

    def test_unticking_cancels_the_countdown(self):
        ecriture = self.stdin_ouvert()
        self.addCleanup(os.close, ecriture)
        auto_ask.set_auto(self.drapeau, True)
        self.plus_tard(0.1, lambda: auto_ask.set_auto(self.drapeau, False))
        self.plus_tard(0.8, lambda: os.write(ecriture, b"x\n"))
        reponse, _ = self.demander("Q ? ", default="d", seconds=0.4)
        self.assertEqual(reponse, "x")

    def test_an_empty_answer_is_the_default(self):
        ecriture = self.stdin_ouvert()
        self.addCleanup(os.close, ecriture)
        os.write(ecriture, b"\n")
        reponse, _ = self.demander("Q ? ", default="d")
        self.assertEqual(reponse, "d")

    def test_end_of_input_without_auto_raises_like_input(self):
        self.stdin_ferme()
        with self.assertRaises(EOFError):
            self.demander("Q ? ", default="d")
        self.assertFalse(os.path.exists(self.invite))

    def test_end_of_input_with_auto_gives_the_default(self):
        self.stdin_ferme()
        auto_ask.set_auto(self.drapeau, True)
        reponse, _ = self.demander("Q ? ", default="d")
        self.assertEqual(reponse, "d")

    def test_the_messages_are_translated(self):
        from script.todo import todo_i18n

        for cle in (
            "Auto-answer on",
            "Auto-answer off, waiting for an answer",
        ):
            self.assertTrue(cle in todo_i18n.TRANSLATIONS, cle)


if __name__ == "__main__":
    unittest.main()
