#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le flux sudo commun : « sudo -v », puis le programme passé sur l'entrée
standard de « sudo -n -- python3 -I - », et le classement de ce qu'il
rend. Un faux lanceur note chaque argv sans rien exécuter ; rien ne
s'écrit jamais sur la sortie d'erreur."""

import io
import json
import subprocess
import sys
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import system_sudo  # noqa: E402

TRACE = 'Traceback (most recent call last):\n  File "<stdin>", line 1\nX\n'
INTERRUPTION = "Traceback (most recent call last):\n...\nKeyboardInterrupt\n"


def lanceur(retour=0, sortie="", erreur="", auth=0, exc=None):
    """Un subprocess.run factice et la liste des (argv, kwargs) reçus.
    `exc` = (« auth » ou « lire », exception) lève à cette étape."""
    appels = []

    def faux(args, **kwargs):
        appels.append((args, kwargs))
        if args == ["sudo", "-v"]:
            if exc is not None and exc[0] == "auth":
                raise exc[1]
            return subprocess.CompletedProcess(args, auth, None, None)
        if exc is not None and exc[0] == "lire":
            raise exc[1]
        return subprocess.CompletedProcess(args, retour, sortie, erreur)

    return faux, appels


class TestProgrammeRoot(unittest.TestCase):
    def setUp(self):
        self.err = io.StringIO()
        p = mock.patch.object(sys, "stderr", self.err)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        # Rien n'est jamais écrit tel quel sur la sortie d'erreur.
        self.assertEqual(self.err.getvalue(), "")

    def test_the_two_steps_and_their_arguments(self):
        faux, appels = lanceur(sortie='{"a": 1}')
        res = system_sudo.programme_root(
            "print(1)", ["5", "/proc"], delai=35, lancer=faux
        )
        self.assertEqual(res, ({"a": 1}, None))
        self.assertEqual(appels[0], (["sudo", "-v"], {}))
        args, kwargs = appels[1]
        self.assertEqual(args, ["sudo", "-n", "--", "python3", "-I", "-", "5", "/proc"])
        self.assertEqual(kwargs["input"], "print(1)")
        self.assertEqual(kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(kwargs["stderr"], subprocess.PIPE)
        self.assertTrue(kwargs["text"])
        self.assertEqual(kwargs["errors"], "replace")
        self.assertEqual(kwargs["timeout"], 35)
        self.assertEqual(len(appels), 2)

    def test_default_delay_and_no_arguments(self):
        faux, appels = lanceur(sortie="[]")
        self.assertEqual(system_sudo.programme_root("x", lancer=faux), ([], None))
        self.assertEqual(appels[1][0], ["sudo", "-n", "--", "python3", "-I", "-"])
        self.assertEqual(appels[1][1]["timeout"], 30)

    def test_authentication_refused_or_cut_runs_nothing_else(self):
        for faux_appels in (
            lanceur(auth=1),
            lanceur(exc=("auth", KeyboardInterrupt())),
            lanceur(exc=("auth", FileNotFoundError("sudo"))),
        ):
            faux, appels = faux_appels
            with self.subTest(appels=appels):
                self.assertEqual(
                    system_sudo.programme_root("x", lancer=faux), (None, None)
                )
                self.assertEqual(len(appels), 1)

    def test_a_failed_run_is_a_refusal(self):
        for exc in (
            KeyboardInterrupt(),
            OSError("sudo"),
            subprocess.TimeoutExpired(["sudo"], 30),
            UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
        ):
            with self.subTest(exc=type(exc).__name__):
                faux, _ = lanceur(exc=("lire", exc))
                self.assertEqual(
                    system_sudo.programme_root("x", lancer=faux), (None, None)
                )

    def test_a_refusal_or_a_ctrl_c_gives_nothing(self):
        for retour, erreur in (
            (1, "sudo: a password is required\n"),
            (1, ""),
            (-2, ""),
            (130, ""),
            (-2, INTERRUPTION),
            (130, INTERRUPTION),
            (1, INTERRUPTION),
        ):
            with self.subTest(retour=retour, erreur=erreur):
                faux, _ = lanceur(retour=retour, erreur=erreur)
                self.assertEqual(
                    system_sudo.programme_root("x", lancer=faux), (None, None)
                )

    def test_a_python_trace_is_returned(self):
        for erreur in (
            TRACE,
            '  File "<stdin>", line 3\n    x =\n       ^\n',
            "SyntaxError: invalid syntax\n",
        ):
            with self.subTest(erreur=erreur):
                faux, _ = lanceur(retour=1, erreur=erreur)
                self.assertEqual(
                    system_sudo.programme_root("x", lancer=faux),
                    (None, erreur),
                )

    def test_a_trace_after_a_partial_output_is_still_a_trace(self):
        faux, _ = lanceur(retour=1, sortie='{"a"', erreur=TRACE)
        self.assertEqual(system_sudo.programme_root("x", lancer=faux), (None, TRACE))

    def test_an_output_that_is_not_json_gives_nothing(self):
        faux, _ = lanceur(sortie="pas du json", erreur="[sudo] mot")
        self.assertEqual(system_sudo.programme_root("x", lancer=faux), (None, None))

    def test_the_json_output_is_decoded(self):
        sortie = json.dumps({"processus": [1, 2], "nom": "appli"})
        faux, _ = lanceur(sortie=sortie, erreur="[sudo] mot")
        self.assertEqual(
            system_sudo.programme_root("x", lancer=faux),
            ({"processus": [1, 2], "nom": "appli"}, None),
        )


if __name__ == "__main__":
    unittest.main()
