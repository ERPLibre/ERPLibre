#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""`./todo.sh migration` répond d'avance aux invites, et rend la main à la
TUI du lot après la libération du verrou.

Les préréglages servent à lancer une migration par base sans que personne
ne tape rien jusqu'à la restauration : chaque invite concernée doit les
prendre SANS demander. `pending_tui` est l'écran de la TUI du lot à
ouvrir une fois le verrou du checkout rendu.
"""

import contextlib
import io
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)

from script.todo import auto_ask, todo_upgrade  # noqa: E402
from script.todo.todo_upgrade import (  # noqa: E402
    TodoUpgrade,
    parse_migration_args,
    target_from_preset,
)


def upgrade(preset=None, **attrs):
    obj = TodoUpgrade.__new__(TodoUpgrade)
    obj.preset = dict(preset or {})
    obj.pending_tui = None
    obj.dct_progression = {}
    for cle, valeur in attrs.items():
        setattr(obj, cle, valeur)
    return obj


class TestTheArguments(unittest.TestCase):
    def test_production_or_neutralize(self):
        self.assertIs(parse_migration_args(["--production"])["neutralize"], False)
        self.assertIs(parse_migration_args(["--neutralize"])["neutralize"], True)
        self.assertNotIn("neutralize", parse_migration_args([]))
        with self.assertRaises(SystemExit):
            parse_migration_args(["--production", "--neutralize"])

    def test_the_gate_takes_the_preset_before_asking(self):
        import inspect

        from script.todo.todo_upgrade import TodoUpgrade

        source = inspect.getsource(TodoUpgrade)
        preset = source.index('preset = self.preset.get("neutralize")')
        question = source.index(
            't("Neutralize the database? Enter = yes, n = no")'
        )
        self.assertLess(preset, question)
        # La production ne passe jamais par l'archivage des envois.
        self.assertIn(
            'self.dct_progression.get("config_neutralize") is not False',
            source,
        )

    def test_every_option(self):
        self.assertEqual(
            parse_migration_args(
                [
                    "--file",
                    "image_db/b.zip",
                    "--database",
                    "b",
                    "--target",
                    "18.0",
                    "--auto",
                    "--ui",
                    "cli",
                    "--resume",
                    "c",
                    "--dashboard",
                ]
            ),
            {
                "file": "image_db/b.zip",
                "database": "b",
                "target": "18.0",
                "auto": True,
                "ui": "cli",
                "resume": "c",
                "dashboard": True,
            },
        )

    def test_nothing_given_presets_nothing(self):
        self.assertEqual(parse_migration_args([]), {})

    def test_no_auto_is_an_explicit_false(self):
        self.assertEqual(parse_migration_args(["--no-auto"]), {"auto": False})

    def test_bad_arguments_stop(self):
        for argv in (
            ["--auto", "--no-auto"],
            ["--ui", "web"],
            ["--inconnu"],
        ):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit, msg=argv):
                    parse_migration_args(argv)


class TestTheTarget(unittest.TestCase):
    def test_numbers_compare_as_numbers(self):
        lst = ["16.0", "17.0", "18.0"]
        self.assertEqual(target_from_preset("18", lst), "18.0")
        self.assertEqual(target_from_preset("18.0", lst), "18.0")
        self.assertIsNone(target_from_preset("15.0", lst))
        self.assertIsNone(target_from_preset("abc", lst))


class TestThePrompts(unittest.TestCase):
    def setUp(self):
        avant = {
            cle: os.environ.get(cle)
            for cle in (
                auto_ask.ENV_ENABLED,
                auto_ask.ENV_DELAY,
                auto_ask.ENV_AUTO_FILE,
                auto_ask.ENV_ANSWERS_FILE,
            )
        }

        def remettre():
            for cle, valeur in avant.items():
                if valeur is None:
                    os.environ.pop(cle, None)
                else:
                    os.environ[cle] = valeur

        self.addCleanup(remettre)
        os.environ.pop(auto_ask.ENV_AUTO_FILE, None)
        self.dossier = tempfile.mkdtemp(prefix="migration_presets_")
        self.addCleanup(shutil.rmtree, self.dossier, True)

    def test_ask_ui_takes_the_preset(self):
        with mock.patch.object(auto_ask, "ask") as ask:
            self.assertEqual(TodoUpgrade.ask_ui({"ui": "cli"}), "cli")
            self.assertEqual(TodoUpgrade.ask_ui({"ui": "tui"}), "tui")
        ask.assert_not_called()

    def test_auto_preset_asks_nothing(self):
        obj = upgrade({"auto": True})
        with (
            mock.patch.object(auto_ask, "ask") as ask,
            mock.patch("builtins.print"),
        ):
            obj.prompt_auto_execute()
        ask.assert_not_called()
        self.assertTrue(obj.auto_execute)
        self.assertEqual(os.environ.get(auto_ask.ENV_ENABLED), "1")

    def test_auto_preset_is_written_to_a_missing_flag(self):
        drapeau = os.path.join(self.dossier, "auto")
        os.environ[auto_ask.ENV_AUTO_FILE] = drapeau
        obj = upgrade({"auto": True})
        with (
            mock.patch.object(auto_ask, "ask") as ask,
            mock.patch("builtins.print"),
        ):
            obj.prompt_auto_execute()
        ask.assert_not_called()
        self.assertTrue(auto_ask.read_auto(drapeau))

    def test_an_existing_flag_wins_over_the_preset(self):
        """La case cochée dans le tableau de bord avant que la migration
        n'atteigne cette question n'est pas décochée par le préréglage."""
        drapeau = os.path.join(self.dossier, "auto")
        os.environ[auto_ask.ENV_AUTO_FILE] = drapeau
        obj = upgrade({"auto": False})
        auto_ask.set_auto(drapeau, True)
        with (
            mock.patch.object(auto_ask, "ask") as ask,
            mock.patch("builtins.print"),
        ):
            obj.prompt_auto_execute()
        ask.assert_not_called()
        self.assertTrue(obj.auto_execute)
        self.assertTrue(auto_ask.read_auto(drapeau))

    def test_without_preset_the_flag_answers(self):
        drapeau = os.path.join(self.dossier, "auto")
        os.environ[auto_ask.ENV_AUTO_FILE] = drapeau
        auto_ask.set_auto(drapeau, True)
        obj = upgrade()
        with (
            mock.patch.object(auto_ask, "ask") as ask,
            mock.patch("builtins.print"),
        ):
            obj.prompt_auto_execute()
        ask.assert_not_called()
        self.assertTrue(obj.auto_execute)

    def test_resume_preset_asks_nothing(self):
        obj = upgrade({"resume": "c"})
        progression = {"state_0_install_odoo": True}
        with (
            mock.patch.object(TodoUpgrade, "resume_context", return_value={}),
            mock.patch.object(TodoUpgrade, "print_resume"),
            mock.patch.object(TodoUpgrade, "resume_tui") as tui,
            mock.patch.object(TodoUpgrade, "ask") as ask,
            mock.patch.object(
                TodoUpgrade,
                "apply_resume_answer",
                side_effect=lambda old, answer, ctx: (old, answer),
            ),
            mock.patch("builtins.print"),
        ):
            self.assertEqual(
                obj.prompt_resume(progression, use_tui=True),
                (progression, "c"),
            )
        tui.assert_not_called()
        ask.assert_not_called()

    def test_resume_tui_answers_open_the_batch_tui(self):
        for reponse, ecran in todo_upgrade.RESUME_TUI_SCREEN.items():
            obj = upgrade()
            with (
                mock.patch.object(
                    TodoUpgrade, "resume_context", return_value={}
                ),
                mock.patch.object(
                    TodoUpgrade, "resume_tui", return_value=reponse
                ),
                mock.patch.object(TodoUpgrade, "apply_resume_answer") as app,
            ):
                self.assertIsNone(obj.prompt_resume({"a": 1}, use_tui=True))
            app.assert_not_called()
            self.assertEqual(obj.pending_tui, dict(ecran, auto=False))

    def nommer(self, preset, existe=(), pris=()):
        obj = upgrade(preset)
        with (
            mock.patch.object(obj, "ask", side_effect=["autre"]) as ask,
            mock.patch.object(
                TodoUpgrade,
                "existing_databases",
                side_effect=lambda lst: [n for n in lst if n in existe],
            ),
            mock.patch.object(
                TodoUpgrade,
                "names_on_system_server",
                side_effect=lambda nom: [nom] if nom in pris else [],
            ),
            mock.patch("builtins.print"),
        ):
            nom = obj.ask_database_name("defaut", 12, 14)
        return nom, ask.call_count

    def test_database_preset_overwrites_without_asking(self):
        self.assertEqual(
            self.nommer({"database": "b"}, existe=("b", "b_upgrade_13")),
            ("b", 0),
        )

    def test_database_preset_taken_on_the_system_falls_back(self):
        self.assertEqual(
            self.nommer({"database": "b"}, pris=("b",)), ("autre", 1)
        )


class TestThePendingTui(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="migration_presets_")
        self.addCleanup(shutil.rmtree, self.dossier, True)

    def test_tui_without_progression_opens_prepare(self):
        self.ouvrir(False)

    def test_the_auto_answer_given_before_becomes_the_tui_default(self):
        self.ouvrir(True)

    def ouvrir(self, auto):
        obj = upgrade({"ui": "tui"})

        def accepter(self_):
            self_.auto_execute = auto

        with (
            mock.patch.object(
                todo_upgrade,
                "migration_lock",
                return_value=contextlib.nullcontext(),
            ),
            mock.patch.object(TodoUpgrade, "prompt_auto_execute", accepter),
            mock.patch.object(
                todo_upgrade,
                "UPGRADE_DATABASE_CONFIG_LOG",
                "/nonexistent/progression.json",
            ),
            mock.patch.object(TodoUpgrade, "ask") as ask,
            mock.patch("builtins.print"),
            # La migration pose le journal des réponses dans l'environnement
            # du processus : rendu tel quel après le test, et dirigé hors du
            # checkout, pour qu'aucune invite d'un autre test n'y écrive.
            mock.patch.dict(os.environ),
            mock.patch.object(
                todo_upgrade,
                "UPGRADE_ANSWERS_FILE",
                os.path.join(self.dossier, "answers.jsonl"),
            ),
        ):
            obj.execute_odoo_upgrade()
        ask.assert_not_called()
        self.assertEqual(obj.pending_tui, {"screen": "prepare", "auto": auto})


class TestTodoRunsItAfterTheLock(unittest.TestCase):
    """`_update_odoo_migration` ouvre la TUI après execute_odoo_upgrade."""

    def setUp(self):
        from script.todo import todo as module_todo

        self.module_todo = module_todo
        self.todo = module_todo.TODO.__new__(module_todo.TODO)
        self.lancements = []
        self.ordre = []
        self.retour = [None]
        self.fini = False

        test = self

        class FakeUpgrade:
            def __init__(self, todo, preset=None):
                self.preset = dict(preset or {})
                self.pending_tui = None
                self.auto_execute = True
                test.lancements.append(self.preset)

            def execute_odoo_upgrade(self):
                test.ordre.append("execute")
                if self.preset.get("ui") != "cli":
                    self.pending_tui = {"screen": "prepare"}
                self.finished = test.fini

            def archive_session(self, rewound=False):
                return None

            def print_final_backup(self):
                return None

        def run(pending):
            self.ordre.append(("tui", pending))
            return self.retour.pop(0) if self.retour else None

        self.fake_tui = types.SimpleNamespace(run=run)
        faux = types.SimpleNamespace(
            TodoUpgrade=FakeUpgrade,
            MigrationRewind=type("Rembobine", (Exception,), {}),
        )
        import script.todo

        for patcher in (
            mock.patch.object(module_todo, "todo_upgrade", faux, create=True),
            mock.patch.dict(
                sys.modules,
                {"script.todo.migration_batch_tui": self.fake_tui},
            ),
            mock.patch.object(
                script.todo,
                "migration_batch_tui",
                self.fake_tui,
                create=True,
            ),
            mock.patch("builtins.print"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_dashboard_starts_no_migration(self):
        self.todo._update_odoo_migration(preset={"dashboard": True})
        self.assertEqual(self.ordre, [("tui", {"screen": "dashboard"})])

    def test_the_tui_opens_after_the_migration_returns(self):
        self.todo._update_odoo_migration(preset={})
        self.assertEqual(
            self.ordre, ["execute", ("tui", {"screen": "prepare"})]
        )

    def test_a_returned_preset_continues_in_cli(self):
        self.retour = [{"file": "image_db/b.zip"}]
        self.todo._update_odoo_migration(preset={})
        self.assertEqual(
            self.lancements[-1],
            {"file": "image_db/b.zip", "ui": "cli", "auto": True},
        )
        self.assertEqual(self.ordre[-1], "execute")

    def test_the_result_says_whether_the_migration_finished(self):
        """Le code de sortie d'une session du lot en découle : un arrêt
        anticipé rend False, l'étape finale atteinte rend True."""
        self.assertFalse(
            self.todo._update_odoo_migration(preset={"ui": "cli"})
        )
        self.fini = True
        self.assertTrue(self.todo._update_odoo_migration(preset={"ui": "cli"}))

    def test_a_cli_continuation_returns_its_own_result(self):
        self.retour = [{"file": "image_db/b.zip"}]
        self.assertFalse(self.todo._update_odoo_migration(preset={}))
        self.assertTrue(
            self.todo._update_odoo_migration(preset={"dashboard": True})
        )

    def test_the_answers_journal_does_not_outlive_the_migration(self):
        # La migration pose le journal ; les invites suivantes du menu ne
        # doivent plus y écrire.
        cle = auto_ask.ENV_ANSWERS_FILE
        with mock.patch.dict(os.environ):
            os.environ.pop(cle, None)
            with mock.patch.object(
                self.module_todo.todo_upgrade.TodoUpgrade,
                "execute_odoo_upgrade",
                lambda obj: os.environ.__setitem__(cle, "/journal/invente"),
            ):
                self.todo._update_odoo_migration(preset={"ui": "cli"})
            self.assertNotIn(cle, os.environ)


if __name__ == "__main__":
    unittest.main()
