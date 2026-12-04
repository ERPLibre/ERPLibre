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
        pile.callback(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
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
            [["prlimit", "--pid", "42", "--nofile=2048:"]] if cmds is None else cmds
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
                side_effect=lambda *a, **k: self.vus.append(" ".join(map(str, a))),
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
        return [c.args[0] for c in self.todo.execute.exec_command_live.call_args_list]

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
    def test_oui_reads_yes_and_defaults_to_no(self):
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

    def test_abandon_is_returned_on_eof_and_ctrl_c_only(self):
        for reponse, attendu in (
            ("o", True),
            ("n", False),
            ("", False),
            (EOFError(), None),
            (KeyboardInterrupt(), None),
        ):
            with (
                self.subTest(reponse=reponse),
                mock.patch("builtins.input", side_effect=[reponse]),
            ):
                self.assertIs(spm.oui(self.todo, "? ", abandon=None), attendu)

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
            self.lances(),
            ["sudo -v", "sudo cp -a /etc/x /etc/x.bak", "true"],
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


class TestLesGrosFichiers(Banc):
    """Un fichier de plus de LIGNES_AFFICHEES lignes ne s'affiche que par
    son chemin, son nombre de lignes et son sha256 ; « v » le montre."""

    def gros(self, n=50):
        import hashlib

        tmp = os.path.join(self.tmp.name, "copie.py")
        contenu = "".join(f"ligne {i}\n" for i in range(1, n + 1))
        return tmp, contenu, hashlib.sha256(contenu.encode()).hexdigest()

    def avant_chaque_question(self, res, reponses):
        """Ce qui est affiché au moment de chaque question."""
        vus = []
        reponses = list(reponses)

        def repondre(invite):
            vus.append((invite, list(self.vus)))
            return reponses.pop(0)

        with mock.patch("builtins.input", side_effect=repondre):
            ok = spm.appliquer(self.todo, res, RAISONS, ALERTES)
        return ok, vus

    def test_a_big_file_is_summarized_before_the_question(self):
        tmp, contenu, sha = self.gros()
        petit = os.path.join(self.tmp.name, "a.conf")
        res = plan(files={tmp: contenu, petit: "[Unit]\nX=1\n"})
        ok, vus = self.avant_chaque_question(res, ["n"])
        self.assertFalse(ok)
        invite, avant = vus[0]
        avant = "\n".join(avant)
        self.assertNotIn("ligne 50", avant)
        self.assertIn(tmp, avant)
        self.assertIn("50 lignes", avant)
        self.assertIn(sha, avant)
        # Les petits fichiers restent affichés en entier.
        self.assertIn("│ X=1", avant)
        self.assertIn("v", invite)
        self.assertEqual(self.lances(), [])

    def test_a_file_of_exactly_the_limit_is_shown(self):
        tmp, contenu, _ = self.gros(spm.LIGNES_AFFICHEES)
        self.appliquer(plan(files={tmp: contenu}), ["n"])
        self.assertIn(f"│ ligne {spm.LIGNES_AFFICHEES}", self.texte())

    def test_v_shows_the_file_then_asks_again(self):
        tmp, contenu, _ = self.gros()
        ok, vus = self.avant_chaque_question(plan(files={tmp: contenu}), ["v", "n"])
        self.assertFalse(ok)
        self.assertEqual(len(vus), 2)
        self.assertIn("│ ligne 50", "\n".join(vus[1][1]))
        self.assertEqual(self.lances(), [])
        self.assertFalse(os.path.exists(tmp))

    def test_v_then_yes_writes_and_runs(self):
        tmp, contenu, _ = self.gros()
        self.assertTrue(self.appliquer(plan(files={tmp: contenu}), ["v", "o"]))
        self.assertEqual(len(self.lances()), 1)
        with open(tmp, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), contenu)

    def test_v_is_not_an_answer_without_a_summarized_file(self):
        self.assertFalse(self.appliquer(plan(), ["v"]))
        self.assertEqual(self.lances(), [])

    def test_warnings_are_repeated_in_one_line_before_the_question(self):
        tmp, contenu, _ = self.gros()
        res = plan(
            files={tmp: contenu},
            warnings=[{"code": "benin"}, {"code": "grave", "path": "/x"}],
        )
        _ok, vus = self.avant_chaque_question(res, ["v", "n"])
        for _invite, avant in vus:
            self.assertIn("Mild note.", avant[-1])
            self.assertIn("Grave risk on /x.", avant[-1])

    def test_no_repetition_without_a_summarized_file(self):
        res = plan(warnings=[{"code": "benin"}])
        _ok, vus = self.avant_chaque_question(res, ["n"])
        self.assertEqual(sum("Mild note." in ligne for ligne in vus[0][1]), 1)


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
        ok = self.appliquer(self.res(), ["o", "o"], deux_fois=frozenset({"grave"}))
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
        ok = self.appliquer(res, ["o"], avant_execution=mock.Mock(return_value=False))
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


class TestSudoAvantLaVerification(Banc):
    """Un plan qui passe par sudo lance d'abord `sudo -v`, affiché avec les
    commandes : le mot de passe se tape avant la vérification de dernière
    minute, et non entre elle et la commande qu'elle protège."""

    def res(self):
        return plan(cmds=[["sudo", "--", "prlimit", "--pid", "42"], ["true"]])

    def test_sudo_v_is_shown_before_the_question(self):
        vus = []

        def repondre(_invite):
            vus.extend(self.vus)
            return "n"

        with mock.patch("builtins.input", side_effect=repondre):
            spm.appliquer(self.todo, self.res(), RAISONS, ALERTES)
        affichees = [v for v in vus if "Va exécuter" in v]
        self.assertTrue(affichees[0].endswith(" sudo -v"))
        self.assertEqual(self.lances(), [])

    def test_order_sudo_v_then_the_check_then_the_commands(self):
        ordre = []
        self.todo.execute.exec_command_live.side_effect = lambda c, **k: (
            ordre.append(c) or 0
        )

        def avant():
            ordre.append("avant")
            return True

        self.assertTrue(self.appliquer(self.res(), ["o"], avant_execution=avant))
        self.assertEqual(
            ordre, ["sudo -v", "avant", "sudo -- prlimit --pid 42", "true"]
        )
        self.assertEqual(
            self.todo.execute.exec_command_live.call_args_list[0].kwargs,
            {"source_erplibre": False},
        )

    def test_a_refused_or_interrupted_sudo_v_runs_nothing(self):
        for issue in (1, KeyboardInterrupt()):
            with self.subTest(issue=issue):
                self.todo.execute.exec_command_live.reset_mock()
                self.todo.execute.exec_command_live.side_effect = [issue]
                avant = mock.Mock(return_value=True)
                tmp = os.path.join(self.tmp.name, "a.conf")
                res = self.res()
                res["files"] = {tmp: "x\n"}
                self.assertFalse(self.appliquer(res, ["o"], avant_execution=avant))
                self.assertEqual(self.lances(), ["sudo -v"])
                avant.assert_not_called()
                self.assertFalse(os.path.exists(tmp))

    def test_no_sudo_v_without_sudo(self):
        self.assertTrue(self.appliquer(plan(cmds=[["true"]]), ["o"]))
        self.assertEqual(self.lances(), ["true"])
        self.assertNotIn("sudo -v", self.texte())


class TestAfficherDetails(Banc):
    def test_called_after_the_warnings_and_before_files_and_commands(self):
        tmp = os.path.join(self.tmp.name, "a.conf")
        res = plan(files={tmp: "x\n"}, warnings=[{"code": "benin"}])
        vus = []

        def details(r):
            self.assertIs(r, res)
            vus.extend(self.vus)
            print("DETAILS")

        self.appliquer(res, ["n"], afficher_details=details)
        self.assertIn("Mild note.", "\n".join(vus))
        self.assertNotIn("Contenu à écrire", "\n".join(vus))
        self.assertNotIn("Va exécuter", "\n".join(vus))
        self.assertIn("Contenu à écrire", self.texte())

    def test_not_called_on_a_refusal(self):
        details = mock.Mock()
        res = plan(ok=False, reason="trop-haut", cmds=[])
        self.appliquer(res, [], afficher_details=details)
        details.assert_not_called()

    def test_shown_with_a_nix_snippet_too(self):
        details = mock.Mock()
        res = plan(reason="nixos", cmds=[], nix="x = 1;")
        self.appliquer(res, [], afficher_details=details)
        details.assert_called_once_with(res)


class TestLesChamps(Banc):
    def test_the_caller_formats_the_fields_of_its_sentences(self):
        def champs(details):
            return {k: f"<{v}>" for k, v in details.items()}

        res = plan(
            ok=False,
            reason="trop-haut",
            details={"soft": 1, "max": 2},
            cmds=[],
        )
        self.appliquer(res, [], champs=champs)
        self.assertIn("<1> exceeds <2>.", self.texte())

    def test_warnings_use_them_too(self):
        res = plan(warnings=[{"code": "grave", "path": "/etc/exemple"}])
        self.appliquer(res, ["n"], champs=lambda d: {"path": d["path"].upper()})
        self.assertIn("Grave risk on /ETC/EXEMPLE.", self.texte())


class TestApresEchec(Banc):
    def test_gets_the_index_of_the_failed_command(self):
        self.todo.execute.exec_command_live.side_effect = [0, 1]
        echec = mock.Mock(side_effect=lambda i: print("REPRISE"))
        res = plan(cmds=[["un"], ["deux"], ["trois"]])
        self.assertFalse(self.appliquer(res, ["o"], apres_echec=echec))
        echec.assert_called_once_with(1)
        # Après la liste de ce qui n'a pas été lancé.
        self.assertEqual(self.vus[-1], "REPRISE")
        self.assertIn("trois", self.vus[-2])

    def test_gets_the_index_of_an_interrupted_command(self):
        self.todo.execute.exec_command_live.side_effect = KeyboardInterrupt
        echec = mock.Mock()
        self.appliquer(plan(), ["o"], apres_echec=echec)
        echec.assert_called_once_with(0)

    def test_not_called_on_success_nor_without_a_yes(self):
        echec = mock.Mock()
        self.assertTrue(self.appliquer(plan(), ["o"], apres_echec=echec))
        self.assertFalse(self.appliquer(plan(), ["n"], apres_echec=echec))
        echec.assert_not_called()


class TestLeNumero(Banc):
    def numero(self, reponse, maximum=3, defaut=None):
        with mock.patch("builtins.input", side_effect=[reponse]):
            return spm.numero(self.todo, "? ", maximum, defaut)

    def test_a_number_of_the_list(self):
        self.assertEqual(self.numero("1"), 1)
        self.assertEqual(self.numero(" 3 "), 3)
        self.assertEqual(self.texte(), "")

    def test_enter_gives_the_default(self):
        self.assertIsNone(self.numero(""))
        self.assertEqual(self.numero("", defaut=2), 2)
        self.assertEqual(self.texte(), "")

    def test_zero_is_back_without_a_message(self):
        for reponse in ("0", " 0 ", "00"):
            with self.subTest(reponse=reponse):
                self.assertIsNone(self.numero(reponse))
                self.assertIsNone(self.numero(reponse, defaut=2))
        self.assertEqual(self.texte(), "")

    def test_out_of_bounds_says_so(self):
        for reponse in ("4", "99"):
            with self.subTest(reponse=reponse):
                self.assertIsNone(self.numero(reponse))
                self.assertIn(f"Choix invalide : {reponse}", self.vus[-1])

    def test_not_a_number_says_so(self):
        # « ² » passe str.isdigit() mais pas int().
        for reponse in ("x", "-1", "²", "1\x1b[2J"):
            with self.subTest(reponse=reponse):
                self.assertIsNone(self.numero(reponse))
                self.assertIn("Choix invalide :", self.vus[-1])
                self.assertNotIn("\x1b", self.vus[-1])

    def test_eof_and_ctrl_c_give_none(self):
        for reponse in (EOFError(), KeyboardInterrupt()):
            with self.subTest(reponse=reponse):
                self.assertIsNone(self.numero(reponse, defaut=2))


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
        manquantes = sorted({c for c in cles if c not in todo_i18n.TRANSLATIONS})
        self.assertEqual(manquantes, [])


if __name__ == "__main__":
    unittest.main()
