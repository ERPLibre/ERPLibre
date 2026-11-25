#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""L'étape 2 annonce des copies COW cassées, et ne demandait rien.

Le message disait le problème, invitait à arbitrer, puis passait à la suite :
« la migration proposera de neutraliser au palier ». Des dizaines de minutes
plus tard, donc — alors que REGARDER n'écrit rien, et que neutraliser ici vaut
pour tous les paliers, chaque base de palier étant un clone de celle-ci.

Ces tests portent sur ce que chaque réponse déclenche réellement, pas sur le
texte de l'invite.
"""

import contextlib
import io
import os
import sys
import unittest

from script.todo import todo_i18n
from script.todo.todo_upgrade import TodoUpgrade

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from closed_input import closed_after  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class PromptCase(unittest.TestCase):
    def setUp(self):
        # PAS set_lang() : il persiste la langue dans env_var.sh, suivi par
        # git. On écrit la mémoïsation, et on la rend.
        self.addCleanup(
            setattr, todo_i18n, "_current_lang", todo_i18n._current_lang
        )
        todo_i18n._current_lang = "en"

    def run_prompt(self, answers, database="db", version=13, auto=False):
        """(commandes lancées, texte affiché) après ces réponses, données
        au port scripté, qui doit toutes les lire ; ses questions
        `confirm` dans `self.asked`, ses messages `notice` dans
        `self.notices`. Avec `auto`, en mode automatique."""
        from unittest import mock

        from script.todo import auto_ask, ui
        from script.todo.ui.port import ScriptedPort

        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = {}
        upgrade.lst_command_executed = []
        lst_cmd = []
        upgrade.todo_upgrade_execute = lambda cmd, **kw: (
            lst_cmd.append(cmd),
            (False, cmd),
        )[1]
        # Les afficheurs ne passent PLUS par todo_upgrade_execute : il capture
        # la sortie par un tube, et un plein écran refuse de s'ouvrir sur un
        # stdout qui n'est pas un terminal. Sans ce bouchon, ces tests
        # lanceraient les vraies commandes.
        upgrade.run_on_terminal = lambda cmd: lst_cmd.append(cmd) or 0
        if auto:
            upgrade.auto_execute = True
        self.addCleanup(auto_ask.export, False)
        out = io.StringIO()
        with (
            mock.patch("builtins.input", side_effect=AssertionError),
            contextlib.redirect_stdout(out),
            ui.bind(ScriptedPort(list(answers))) as port,
        ):
            upgrade.prompt_cow_prediction(database, version)
        self.assertEqual(port.answers, [])
        self.asked = [e for e in port.events if e.get("kind") == "confirm"]
        self.notices = [e["text"] for e in port.events if "level" in e]
        return lst_cmd, out.getvalue()


class TestWhatEachAnswerRuns(PromptCase):
    def test_enter_neutralizes_now(self):
        # Entrée neutralise : c'est réversible — l'arch est conservée — et
        # ce qu'on neutralise ici vaut pour TOUS les paliers, au lieu
        # d'attendre des dizaines de minutes pour redécider à chaque fois.
        lst_cmd, _text = self.run_prompt([""])
        self.assertEqual(len(lst_cmd), 1)
        self.assertIn("--apply", lst_cmd[0])

    def test_n_runs_nothing_and_says_so(self):
        # Le défaut ne retire pas le choix : il ne fait qu'en proposer un.
        lst_cmd, text = self.run_prompt(["n"])
        self.assertEqual(lst_cmd, [])
        self.assertIn("version bump", text)

    def test_v_shows_what_the_copies_hold(self):
        lst_cmd, _ = self.run_prompt(["v", "n"])
        self.assertEqual(len(lst_cmd), 1)
        self.assertIn("cow_drift.py", lst_cmd[0])
        self.assertIn("-d db -t odoo13.0", lst_cmd[0])
        self.assertNotIn("--shape", lst_cmd[0])

    def test_s_shows_why_it_breaks(self):
        lst_cmd, _ = self.run_prompt(["s", "n"])
        self.assertTrue(lst_cmd[0].endswith("--shape"))

    def test_w_opens_the_full_screen_view(self):
        lst_cmd, _ = self.run_prompt(["w", "n"])
        self.assertTrue(lst_cmd[0].endswith("--tui"))

    def test_looking_does_not_answer_the_question(self):
        # LE piège de l'invite précédente : montrer puis passer à la suite.
        # Après avoir regardé, on doit pouvoir encore choisir.
        lst_cmd, _ = self.run_prompt(["v", "s", "w", "y"])
        self.assertEqual(len(lst_cmd), 4)
        self.assertIn("--apply", lst_cmd[-1])
        self.assertEqual(self.asked, [self.asked[0]] * 4)

    def test_the_question_says_its_default_and_its_letters(self):
        self.run_prompt([""])
        (asked,) = self.asked
        self.assertEqual(
            asked["prompt"],
            f"💬 {todo_i18n.t('Neutralize these COW copies now? (reversible)')}",
        )
        self.assertEqual(asked["default"], "y")
        self.assertEqual(
            [(o["key"], o["label"]) for o in asked["options"]],
            [
                ("v", todo_i18n.t("what each copy holds")),
                ("s", todo_i18n.t("why it breaks")),
                ("w", todo_i18n.t("full screen")),
            ],
        )
        self.assertNotIn("timeout_s", asked)

    def test_a_typo_is_said_and_asked_again(self):
        # Une faute décidait « rien » : elle est dite, puis la question
        # revient.
        lst_cmd, _ = self.run_prompt(["a", "x", "n"])
        self.assertEqual(lst_cmd, [])
        self.assertEqual(len(self.asked), 3)
        self.assertEqual(
            self.notices,
            [f"{todo_i18n.t('Answer yes or no: ')}{faute}" for faute in "ax"],
        )

    def test_ctrl_d_decides_nothing(self):
        for answers in ([EOFError()], ["v", EOFError()]):
            with self.subTest(answers=answers):
                lst_cmd, text = self.run_prompt(answers)
                self.assertEqual([c for c in lst_cmd if "--apply" in c], [])
                self.assertIn("version bump", text)
        with closed_after(1):
            lst_cmd, _ = self.run_prompt([])
        self.assertEqual(lst_cmd, [])

    def test_in_auto_mode_the_deadline_neutralizes(self):
        # À rebours, Ctrl+D vaut Entrée, comme l'échéance.
        for answers in ([""], [EOFError()]):
            with self.subTest(answers=answers):
                lst_cmd, _ = self.run_prompt(answers, auto=True)
                self.assertEqual(len(lst_cmd), 1)
                self.assertIn("--apply", lst_cmd[0])
                self.assertEqual(
                    self.asked[0]["timeout_s"], TodoUpgrade.AUTO_DELAY
                )


class TestNeutralizingNow(PromptCase):
    def test_yes_applies_and_stops_asking(self):
        lst_cmd, _ = self.run_prompt(["y"])
        self.assertEqual(len(lst_cmd), 1)
        self.assertIn("neutralize_cow_views.py", lst_cmd[0])
        self.assertIn("-d db -t odoo13.0 --apply", lst_cmd[0])

    def test_the_way_back_is_printed_and_is_valid(self):
        # `--restore` refuse `-t` : une commande d'annulation qu'on ne peut
        # pas coller est une commande d'annulation qui n'existe pas.
        _, text = self.run_prompt(["y"])
        self.assertIn("--restore", text)
        ligne = [x for x in text.splitlines() if "--restore" in x][0]
        self.assertIn("-d db", ligne)
        self.assertNotIn("-t odoo", ligne)

    def test_applying_says_nothing_about_deciding_later(self):
        _, text = self.run_prompt(["y"])
        self.assertNotIn("ask again", text)


class TestTheFullScreenViewGetsARealTerminal(PromptCase):
    """« w » réaffichait le rapport texte au lieu d'ouvrir le plein écran.

    `todo_upgrade_execute` capture la sortie par un tube pour que le pilote
    puisse la relire. La TUI y voit un stdout qui n'est PAS un terminal,
    renonce — c'est son repli délibéré — et retombe sur le même rapport que
    « v » venait d'afficher. Aucune erreur, aucune trace : deux touches
    différentes donnant le même écran.
    """

    def test_the_viewers_do_not_go_through_the_piped_executor(self):
        import inspect

        from script.todo.todo_upgrade import TodoUpgrade

        source = inspect.getsource(TodoUpgrade.show_cow_drift)
        self.assertNotIn("todo_upgrade_execute", source)
        self.assertIn("self.run_on_terminal(", source)

    def test_run_on_terminal_does_not_capture_anything(self):
        # Capturer, c'est justement ce qui referme le plein écran.
        import inspect

        from script.todo.todo_upgrade import TodoUpgrade

        source = inspect.getsource(TodoUpgrade.run_on_terminal)
        self.assertNotIn("PIPE", source)
        self.assertNotIn("capture_output", source)
        self.assertIn("subprocess.call(", source)

    def test_the_tui_refuses_a_pipe_and_accepts_a_terminal(self):
        # La raison même du défaut, vérifiée sur le code qui décide.
        import sys

        sys.path.insert(0, os.path.join(REPO, "script", "odoo", "migration"))
        self.addCleanup(sys.path.remove, sys.path[0])
        from cow_drift_tui import run_tui

        finding = {
            "id": 1,
            "key": "k",
            "website_id": 1,
            "reason": "r",
            "module_id": 2,
            "module_arch": "a",
            "copy_arch": "b",
            "decl_current": None,
            "decl_target": None,
            "current_version": "odoo12.0",
            "target_version": "odoo13.0",
        }

        # Un vrai objet fichier : run_tui ÉCRIT maintenant la raison de son
        # refus, et un faux sans write() ne mesurait plus le comportement mais
        # sa propre incomplétude.
        class FakeStdout(io.StringIO):
            def __init__(self, tty):
                super().__init__()
                self.tty = tty

            def isatty(self):
                return self.tty

        real = sys.stdout
        self.addCleanup(setattr, sys, "stdout", real)
        sys.stdout = piped = FakeStdout(False)
        refused = run_tui([finding], run_app=False)
        sys.stdout = real
        self.assertFalse(refused)
        self.assertIn("terminal", piped.getvalue())

        sys.stdout = FakeStdout(True)
        opened = run_tui([finding], run_app=False)
        sys.stdout = real
        self.assertTrue(opened)


class TestTheBumpPromptSharesTheSameView(PromptCase):
    """Les deux invites doivent montrer la même chose, sans se dupliquer."""

    def test_show_cow_drift_builds_the_three_modes(self):
        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = {}
        upgrade.lst_command_executed = []
        lst_cmd = []
        upgrade.run_on_terminal = lambda cmd: lst_cmd.append(cmd) or 0
        for mode in ("diff", "shape", "tui"):
            upgrade.show_cow_drift("db", 13, mode)
        self.assertNotIn("--", lst_cmd[0].split("odoo13.0")[1])
        self.assertTrue(lst_cmd[1].endswith("--shape"))
        self.assertTrue(lst_cmd[2].endswith("--tui"))

    def test_the_bump_prompt_no_longer_builds_its_own_command(self):
        # Sans cela les deux invites peuvent diverger en silence.
        import inspect

        source = inspect.getsource(TodoUpgrade.neutralize_cow_views)
        self.assertNotIn("cow_drift.py", source)
        self.assertIn("self.show_cow_drift(", source)


class TestTheBumpQuestion(PromptCase):
    """« Neutraliser ces copies ? » au palier, une question oui/non de
    `TodoUpgrade.confirm`, oui par défaut : « v » et « w » montrent les
    copies, puis la même question revient."""

    def bump(self, answers):
        """(commandes lancées, modes montrés, questions posées) après
        `neutralize_cow_views` sur `answers`, toutes lues."""
        from script.todo import ui
        from script.todo.ui.port import ScriptedPort

        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = {}
        upgrade.lst_command_executed = []
        lst_cmd, drift = [], []
        upgrade.todo_upgrade_execute = lambda cmd, **kw: (
            lst_cmd.append(cmd) or (0 if "--apply" in cmd else 1, cmd, [])
        )
        upgrade.show_cow_drift = lambda db, v, mode: drift.append(mode)
        with (
            contextlib.redirect_stdout(io.StringIO()),
            ui.bind(ScriptedPort(list(answers))) as port,
        ):
            upgrade.neutralize_cow_views("db", 13)
        self.assertEqual(port.answers, [])
        confirms = [e for e in port.events if e.get("kind") == "confirm"]
        return [c for c in lst_cmd if "--apply" in c], drift, confirms

    def test_v_and_w_show_the_copies_then_ask_again(self):
        for fin, applique in (["n"], 0), (["o"], 1), ([""], 1):
            with self.subTest(fin=fin):
                appliques, drift, confirms = self.bump(["v", "w", *fin])
                self.assertEqual(len(appliques), applique)
                self.assertEqual(drift, ["diff", "shape", "tui"])
                self.assertEqual(confirms, [confirms[0]] * 3)

    def test_a_closed_input_ends_the_question(self):
        with closed_after(1):
            appliques, drift, confirms = self.bump([])
        self.assertEqual((appliques, drift, len(confirms)), ([], [], 1))

    def test_only_a_yes_neutralizes(self):
        # « non » et une faute valaient oui : seule « n » refusait.
        for answers in (["non"], ["no"], ["x", "n"], [EOFError()]):
            with self.subTest(answers=answers):
                self.assertEqual(self.bump(answers)[0], [])


if __name__ == "__main__":
    unittest.main()
