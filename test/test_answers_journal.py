#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le journal des réponses aux invites (ERPLIBRE_ANSWERS_FILE).

auto_ask y ajoute une ligne JSON par invite, et todo_upgrade le pose dans
le checkout puis l'archive avec la progression. Les réponses passent par de
vrais descripteurs : `select` ne sait pas lire un faux objet.
"""

import inspect
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)

from script.todo import auto_ask  # noqa: E402
from script.todo import todo_upgrade  # noqa: E402
from script.todo.todo_upgrade import TodoUpgrade  # noqa: E402

ENV = (
    auto_ask.ENV_ENABLED,
    auto_ask.ENV_DELAY,
    auto_ask.ENV_AUTO_FILE,
    auto_ask.ENV_PROMPT_FILE,
    auto_ask.ENV_ANSWERS_FILE,
)


class JournalCase(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="answers_journal_")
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
        self.journal = os.path.join(self.dossier, "sous", "answers.jsonl")
        os.environ[auto_ask.ENV_ANSWERS_FILE] = self.journal
        self.stdin_original = sys.stdin
        self.addCleanup(setattr, sys, "stdin", self.stdin_original)

    def lignes(self):
        with open(self.journal, encoding="utf-8") as handle:
            return [json.loads(ligne) for ligne in handle]

    def stdin(self, texte, fermer=True):
        """Un vrai tube comme stdin, qui porte `texte`."""
        lecture, ecriture = os.pipe()
        os.write(ecriture, texte.encode())
        if fermer:
            os.close(ecriture)
        else:
            self.addCleanup(os.close, ecriture)
        sys.stdin = os.fdopen(lecture)
        self.addCleanup(sys.stdin.close)


class TestInteractive(JournalCase):
    def test_a_typed_answer_is_typed(self):
        with mock.patch("builtins.input", return_value="2"):
            self.assertEqual(auto_ask.ask("Choix : ", default="1"), "2")
        (ligne,) = self.lignes()
        self.assertEqual(ligne["answer"], "2")
        self.assertEqual(ligne["default"], "1")
        self.assertEqual(ligne["how"], "typed")
        self.assertEqual(ligne["prompt"], "Choix :")
        self.assertIn("T", ligne["time"])

    def test_enter_takes_the_default_and_says_so(self):
        with mock.patch("builtins.input", return_value=""):
            self.assertEqual(auto_ask.ask("Q ? ", default="y"), "y")
        self.assertEqual(self.lignes()[0]["how"], "enter")
        self.assertEqual(self.lignes()[0]["answer"], "y")

    def test_colour_codes_do_not_reach_the_journal(self):
        with mock.patch("builtins.input", return_value="x"):
            auto_ask.ask("\x1b[1;34mBleu\x1b[0m : ")
        self.assertEqual(self.lignes()[0]["prompt"], "Bleu :")

    def test_each_prompt_appends_one_line(self):
        with mock.patch("builtins.input", side_effect=["a", "", "c"]):
            for _ in range(3):
                auto_ask.ask("Q : ", default="d")
        self.assertEqual(
            [ligne["how"] for ligne in self.lignes()],
            ["typed", "enter", "typed"],
        )

    def test_no_file_no_journal(self):
        os.environ.pop(auto_ask.ENV_ANSWERS_FILE)
        with mock.patch("builtins.input", return_value="x"):
            auto_ask.ask("Q : ")
        self.assertFalse(os.path.exists(self.journal))

    def test_an_unwritable_journal_never_stops_the_answer(self):
        os.environ[auto_ask.ENV_ANSWERS_FILE] = self.dossier  # un dossier
        with mock.patch("builtins.input", return_value="x"):
            self.assertEqual(auto_ask.ask("Q : "), "x")


class TestAutoMode(JournalCase):
    def setUp(self):
        super().setUp()
        os.environ[auto_ask.ENV_ENABLED] = "1"

    def test_the_countdown_is_auto(self):
        self.stdin("", fermer=False)
        self.assertEqual(auto_ask.ask("Q : ", default="n", seconds=0.05), "n")
        self.assertEqual(self.lignes()[0]["how"], "auto")

    def test_a_closed_stdin_is_auto(self):
        self.stdin("")
        self.assertEqual(auto_ask.ask("Q : ", default="y", seconds=5), "y")
        self.assertEqual(self.lignes()[0]["how"], "auto")

    def test_enter_during_the_countdown_is_enter(self):
        self.stdin("\n")
        self.assertEqual(auto_ask.ask("Q : ", default="y", seconds=5), "y")
        self.assertEqual(self.lignes()[0]["how"], "enter")

    def test_typing_during_the_countdown_is_typed(self):
        self.stdin("3\n")
        self.assertEqual(auto_ask.ask("Q : ", default="1", seconds=5), "3")
        self.assertEqual(self.lignes()[0]["how"], "typed")

    def test_the_file_driven_countdown_is_auto_too(self):
        drapeau = os.path.join(self.dossier, "auto")
        auto_ask.set_auto(drapeau, True)
        os.environ[auto_ask.ENV_AUTO_FILE] = drapeau
        self.stdin("", fermer=False)
        with mock.patch.object(auto_ask, "POLL", 0.02):
            self.assertEqual(
                auto_ask.ask("Q : ", default="k", seconds=0.05), "k"
            )
        self.assertEqual(self.lignes()[0]["how"], "auto")


class TestTheMigrationOwnsTheJournal(unittest.TestCase):
    def test_it_lives_next_to_the_progression(self):
        self.assertEqual(
            os.path.dirname(todo_upgrade.UPGRADE_ANSWERS_FILE),
            os.path.dirname(todo_upgrade.UPGRADE_DATABASE_CONFIG_LOG),
        )
        self.assertEqual(
            os.path.basename(todo_upgrade.UPGRADE_ANSWERS_FILE),
            "answers.jsonl",
        )

    def test_the_migration_sets_it_before_the_first_prompt(self):
        source = inspect.getsource(TodoUpgrade.execute_odoo_upgrade)
        pose = source.index("auto_ask.ENV_ANSWERS_FILE")
        self.assertLess(pose, source.index("self.prompt_auto_execute()"))
        self.assertIn("os.path.abspath(", source[pose : pose + 120])


class TestArchive(unittest.TestCase):
    def setUp(self):
        self.precedent = os.getcwd()
        self.dossier = tempfile.mkdtemp(prefix="answers_archive_")
        self.addCleanup(shutil.rmtree, self.dossier, True)
        os.chdir(self.dossier)
        self.addCleanup(os.chdir, self.precedent)

    def ecrire_journal(self):
        os.makedirs(os.path.dirname(todo_upgrade.UPGRADE_ANSWERS_FILE))
        with open(todo_upgrade.UPGRADE_ANSWERS_FILE, "w") as handle:
            handle.write('{"answer": "y"}\n')

    def test_a_new_migration_takes_the_journal_with_the_progression(self):
        self.ecrire_journal()
        with mock.patch("builtins.print"):
            chemin = TodoUpgrade.archive_progression(
                {"config_database_name": "wfa_base", "state_0_x": True},
                "restart_from_zero",
            )
        archive = os.path.splitext(chemin)[0] + ".answers.jsonl"
        self.assertTrue(os.path.isfile(archive))
        self.assertFalse(os.path.exists(todo_upgrade.UPGRADE_ANSWERS_FILE))
        with open(archive) as handle:
            self.assertIn('"y"', handle.read())

    def test_without_journal_nothing_is_created(self):
        self.assertIsNone(TodoUpgrade.archive_answers("x/y"))

    def test_the_answers_of_the_new_session_stay_with_it(self):
        self.ecrire_journal()
        offset = TodoUpgrade.answers_size(todo_upgrade.UPGRADE_ANSWERS_FILE)
        with open(todo_upgrade.UPGRADE_ANSWERS_FILE, "a") as handle:
            handle.write('{"answer": "n"}\n')
        chemin = TodoUpgrade.archive_answers(
            "ancienne", source=todo_upgrade.UPGRADE_ANSWERS_FILE, offset=offset
        )
        with open(chemin) as handle:
            self.assertEqual(handle.read(), '{"answer": "y"}\n')
        with open(todo_upgrade.UPGRADE_ANSWERS_FILE) as handle:
            self.assertEqual(handle.read(), '{"answer": "n"}\n')

    def test_a_journal_opened_by_this_session_is_not_archived(self):
        self.ecrire_journal()
        self.assertIsNone(
            TodoUpgrade.archive_answers(
                "ancienne", source=todo_upgrade.UPGRADE_ANSWERS_FILE, offset=0
            )
        )
        self.assertTrue(os.path.isfile(todo_upgrade.UPGRADE_ANSWERS_FILE))

    def test_the_restart_passes_the_session_offset(self):
        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.answers_offset = 7
        with mock.patch.object(TodoUpgrade, "archive_progression") as archiver:
            obj.apply_resume_answer({"x": 1}, "n", {"versions": []})
        self.assertEqual(archiver.call_args.kwargs["answers_offset"], 7)


if __name__ == "__main__":
    unittest.main()
