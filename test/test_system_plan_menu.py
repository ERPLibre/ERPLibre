#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le protocole commun des plans du menu Système : rien ne s'écrit ni ne se
lance sans un oui, une mise en garde grave en demande un second, la
vérification de dernière minute peut tout annuler, et l'exécution s'arrête
à la première commande qui échoue.

Les plans sont fabriqués ; les commandes passent par un execute factice et
subprocess.run est interdit : un test n'exécute rien.
"""

import ast
import contextlib
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import system_plan_menu as spm  # noqa: E402
from script.todo import todo_i18n  # noqa: E402

_PILE = contextlib.ExitStack()


def setUpModule():
    global _PILE
    with contextlib.ExitStack() as pile:
        pile.callback(
            setattr, todo_i18n, "_current_lang", todo_i18n._current_lang
        )
        todo_i18n._current_lang = "fr"
        _PILE = pile.pop_all()


def tearDownModule():
    _PILE.close()


RAISONS = {"trop-haut": "{soft} exceeds {max}."}
ALERTES = {"grave": "Grave risk on {path}.", "benin": "Mild note."}


def plan(ok=True, reason=None, details=None, cmds=None, files=None, **kw):
    res = {
        "ok": ok,
        "reason": reason,
        "details": details or {},
        "plan": (
            [["prlimit", "--pid", "42", "--nofile=2048:"]]
            if cmds is None
            else cmds
        ),
        "files": files or {},
        "warnings": [],
        "nix": None,
    }
    res.update(kw)
    return res


class Banc(unittest.TestCase):
    """Un TODO sans __init__, un execute factice, et print/input captés."""

    def setUp(self):
        from script.todo.todo import TODO

        self.todo = TODO.__new__(TODO)
        self.todo.execute = mock.Mock()
        self.todo.execute.exec_command_live.return_value = 0
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vus = []
        for patch in (
            mock.patch(
                "builtins.print",
                side_effect=lambda *a, **k: self.vus.append(
                    " ".join(map(str, a))
                ),
            ),
            mock.patch(
                "subprocess.run",
                side_effect=AssertionError("subprocess.run inattendu"),
            ),
            mock.patch("script.todo.todo_telemetry.record", return_value=None),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def appliquer(self, res, reponses, **kw):
        with mock.patch("builtins.input", side_effect=list(reponses)):
            return spm.appliquer(self.todo, res, RAISONS, ALERTES, **kw)

    def lances(self):
        return [
            c.args[0]
            for c in self.todo.execute.exec_command_live.call_args_list
        ]

    def texte(self):
        return "\n".join(self.vus)


class TestLeRefus(Banc):
    def test_refusal_prints_reason_and_asks_nothing(self):
        res = plan(
            ok=False,
            reason="trop-haut",
            details={"soft": 2097152, "max": 1048576},
            cmds=[],
        )
        self.assertFalse(self.appliquer(res, []))
        self.assertIn("2097152 exceeds 1048576.", self.texte())
        self.assertEqual(self.lances(), [])

    def test_numbers_are_not_turned_into_sizes(self):
        # Un nombre de descripteurs n'est pas une taille : « max » reste
        # 1048576, et non « 1.0 Mio ».
        res = plan(ok=False, reason="trop-haut", details={"max": 1048576})
        self.appliquer(res, [])
        self.assertNotIn("Mio", self.texte())

    def test_unknown_code_is_shown_as_is(self):
        res = plan(ok=False, reason="inconnu", cmds=[])
        self.assertFalse(self.appliquer(res, []))
        self.assertIn("inconnu", self.texte())


class TestNixEtPlanVide(Banc):
    def test_nix_snippet_is_shown_and_nothing_runs(self):
        res = plan(
            reason="nixos",
            cmds=[],
            nix='systemd.user.extraConfig = "X=1";',
            warnings=[{"code": "benin"}],
        )
        self.assertFalse(self.appliquer(res, []))
        self.assertIn('systemd.user.extraConfig = "X=1";', self.texte())
        self.assertIn("Mild note.", self.texte())
        self.assertEqual(self.lances(), [])

    def test_empty_plan_does_nothing(self):
        self.assertFalse(self.appliquer(plan(cmds=[]), []))
        self.assertEqual(self.lances(), [])


class TestLaConfirmation(Banc):
    def test_oui_is_the_single_confirmation_of_the_system_menu(self):
        for reponse, attendu in (
            ("o", True),
            ("n", False),
            ("", False),
            (EOFError(), False),
            (KeyboardInterrupt(), False),
        ):
            with (
                self.subTest(reponse=reponse),
                mock.patch("builtins.input", side_effect=[reponse]),
            ):
                self.assertIs(spm.oui(self.todo, "? "), attendu)
        from script.todo.todo import TODO

        for ancien in ("_system_fd_oui", "_system_journal_oui"):
            self.assertFalse(hasattr(TODO, ancien), ancien)

    def test_shows_warnings_files_and_commands_before_asking(self):
        tmp = os.path.join(self.tmp.name, "a.conf")
        res = plan(
            cmds=[["sudo", "install", tmp, "/etc/exemple.conf"]],
            files={tmp: "[Manager]\nX=1\n"},
            warnings=[{"code": "benin"}],
        )
        vus_avant = []

        def repondre(invite):
            vus_avant.extend(self.vus)
            return "n"

        with mock.patch("builtins.input", side_effect=repondre):
            spm.appliquer(self.todo, res, RAISONS, ALERTES)
        avant = "\n".join(vus_avant)
        self.assertIn("Mild note.", avant)
        self.assertIn("│ [Manager]", avant)
        self.assertIn(f"sudo install {tmp} /etc/exemple.conf", avant)

    def test_no_means_nothing_written_nor_run(self):
        tmp = os.path.join(self.tmp.name, "a.conf")
        res = plan(files={tmp: "x\n"})
        self.assertFalse(self.appliquer(res, ["n"]))
        self.assertEqual(self.lances(), [])
        self.assertFalse(os.path.exists(tmp))

    def test_default_is_no(self):
        self.assertFalse(self.appliquer(plan(), [""]))
        self.assertEqual(self.lances(), [])

    def test_eof_at_the_question_runs_nothing(self):
        self.assertFalse(self.appliquer(plan(), [EOFError()]))
        self.assertEqual(self.lances(), [])

    def test_ctrl_c_at_the_question_runs_nothing(self):
        self.assertFalse(self.appliquer(plan(), [KeyboardInterrupt()]))
        self.assertEqual(self.lances(), [])

    def test_yes_writes_files_then_runs_each_command(self):
        tmp = os.path.join(self.tmp.name, "a.conf")
        res = plan(
            cmds=[["sudo", "cp", "-a", "/etc/x", "/etc/x.bak"], ["true"]],
            files={tmp: "contenu\n"},
        )
        self.assertTrue(self.appliquer(res, ["o"]))
        self.assertEqual(
            self.lances(), ["sudo cp -a /etc/x /etc/x.bak", "true"]
        )
        with open(tmp, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "contenu\n")

    def test_stops_at_first_failure(self):
        self.todo.execute.exec_command_live.side_effect = [0, 1, 0]
        res = plan(cmds=[["un"], ["deux"], ["trois"]])
        self.assertFalse(self.appliquer(res, ["o"]))
        self.assertEqual(self.lances(), ["un", "deux"])
        self.assertIn("trois", self.texte())

    def test_ctrl_c_during_a_command_stops_the_plan(self):
        self.todo.execute.exec_command_live.side_effect = [
            KeyboardInterrupt(),
            0,
        ]
        res = plan(cmds=[["un"], ["deux"]])
        self.assertFalse(self.appliquer(res, ["o"]))
        self.assertEqual(self.lances(), ["un"])


class TestLaSecondeConfirmation(Banc):
    def res(self):
        return plan(warnings=[{"code": "grave", "path": "/etc/exemple"}])

    def test_second_no_runs_nothing(self):
        avant = mock.Mock(return_value=True)
        ok = self.appliquer(
            self.res(),
            ["o", "n"],
            deux_fois=frozenset({"grave"}),
            avant_execution=avant,
        )
        self.assertFalse(ok)
        self.assertEqual(self.lances(), [])
        avant.assert_not_called()

    def test_second_yes_runs(self):
        ok = self.appliquer(
            self.res(), ["o", "o"], deux_fois=frozenset({"grave"})
        )
        self.assertTrue(ok)
        self.assertEqual(len(self.lances()), 1)

    def test_second_question_names_the_risk(self):
        invites = []

        def repondre(invite):
            invites.append((invite, list(self.vus)))
            return "o"

        with mock.patch("builtins.input", side_effect=repondre):
            spm.appliquer(
                self.todo,
                self.res(),
                RAISONS,
                ALERTES,
                deux_fois=frozenset({"grave"}),
            )
        self.assertEqual(len(invites), 2)
        _invite, vus = invites[1]
        self.assertIn("Grave risk on /etc/exemple.", vus[-1])

    def test_without_the_risky_code_one_yes_suffices(self):
        ok = self.appliquer(plan(), ["o"], deux_fois=frozenset({"grave"}))
        self.assertTrue(ok)


class TestAvantExecution(Banc):
    def test_false_aborts_before_writing(self):
        tmp = os.path.join(self.tmp.name, "a.conf")
        res = plan(files={tmp: "x\n"})
        ok = self.appliquer(
            res, ["o"], avant_execution=mock.Mock(return_value=False)
        )
        self.assertFalse(ok)
        self.assertEqual(self.lances(), [])
        self.assertFalse(os.path.exists(tmp))

    def test_called_after_yes_and_before_files_and_commands(self):
        tmp = os.path.join(self.tmp.name, "a.conf")
        ordre = []

        def avant():
            ordre.append(("avant", os.path.exists(tmp)))
            return True

        self.todo.execute.exec_command_live.side_effect = lambda *a, **k: (
            ordre.append(("lance", os.path.exists(tmp))) or 0
        )
        res = plan(files={tmp: "x\n"})
        self.assertTrue(self.appliquer(res, ["o"], avant_execution=avant))
        self.assertEqual(ordre, [("avant", False), ("lance", True)])


class TestLesTraductions(unittest.TestCase):
    def test_every_message_is_translated(self):
        with open(spm.__file__, encoding="utf-8") as fh:
            arbre = ast.parse(fh.read())
        cles = [
            n.args[0].value
            for n in ast.walk(arbre)
            if isinstance(n, ast.Call)
            and getattr(n.func, "id", None) == "t"
            and n.args
            and isinstance(n.args[0], ast.Constant)
        ]
        self.assertTrue(cles)
        manquantes = sorted(
            {c for c in cles if c not in todo_i18n.TRANSLATIONS}
        )
        self.assertEqual(manquantes, [])


if __name__ == "__main__":
    unittest.main()
