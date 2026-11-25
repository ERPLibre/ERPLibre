#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""L'écran de reprise doit dire ce qui a eu lieu, pas ce qu'il croit.

Une base venant d'une vieille version se met à jour AVANT la neutralisation :
l'outil le propose au tout début. Ce travail est celui de l'étape 2, fait plus
tôt — mais il n'était enregistré que sous `state_1_update_all`, et l'écran
cherchait `state_2_*`.

Deux conséquences, l'une visible et l'autre chère : l'étape restait « non
démarrée » alors qu'elle venait de tourner, et la reprise suivante relançait
`update_addons_all` sur une base déjà à jour.
"""

import os
import sys
import unittest

from script.todo import todo_i18n
from script.todo.todo_upgrade import MIGRATION_STEP, TodoUpgrade

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from closed_input import closed_after  # noqa: E402


class StatusCase(unittest.TestCase):
    def setUp(self):
        # PAS set_lang() : il persiste la langue dans env_var.sh, suivi par
        # git. On écrit la mémoïsation, et on la rend.
        self.addCleanup(
            setattr, todo_i18n, "_current_lang", todo_i18n._current_lang
        )
        todo_i18n._current_lang = "en"


class TestUpdateAllStatus(StatusCase):
    def status(self, dct):
        return TodoUpgrade.step_status(dct, 2)

    def test_an_old_log_knows_only_the_early_flag(self):
        # Un journal qui ne porte que le drapeau précoce : l'étape a bien eu
        # lieu, il ne faut pas la dire « non démarrée ».
        icon, detail = self.status({"state_1_update_all": True})
        self.assertEqual(icon, "✅")
        self.assertIn("early", detail)

    def test_a_new_log_says_when_it_happened(self):
        icon, detail = self.status(
            {
                "state_1_update_all": True,
                "state_2_update_all": True,
                "state_2_done_early": True,
            }
        )
        self.assertEqual(icon, "✅")
        self.assertIn("early", detail)

    def test_done_at_its_normal_place_says_only_done(self):
        icon, detail = self.status({"state_2_update_all": True})
        self.assertEqual(icon, "✅")
        self.assertNotIn("early", detail)

    def test_really_not_started(self):
        icon, detail = self.status({"state_0_install_odoo": True})
        self.assertEqual(icon, "⬜")
        self.assertIn("not started", detail)

    def test_the_other_steps_are_untouched(self):
        # Le correctif ne vaut que pour l'étape 2 : les autres gardent leur
        # règle, sinon un drapeau d'une étape en éclairerait une autre.
        dct = {"state_1_update_all": True}
        for step, _ in MIGRATION_STEP:
            if step in (1, 2):
                continue
            icon, _ = TodoUpgrade.step_status(dct, step)
            self.assertEqual(icon, "⬜", f"étape {step}")


class TestNeedsUpdateAll(unittest.TestCase):
    """Ce qui décide de relancer, ou non, une mise à jour de plusieurs heures."""

    def test_nothing_done_yet(self):
        self.assertTrue(TodoUpgrade.needs_update_all({}))

    def test_its_own_flag_is_enough(self):
        self.assertFalse(
            TodoUpgrade.needs_update_all({"state_2_update_all": True})
        )

    def test_the_early_flag_survives_a_resume(self):
        # LE défaut : la variable de session repart à False à la reprise, et
        # seule la trace écrite subsiste. Sans la lire, on relançait tout.
        self.assertFalse(
            TodoUpgrade.needs_update_all({"state_1_update_all": True})
        )

    def test_the_session_variable_still_counts(self):
        self.assertFalse(TodoUpgrade.needs_update_all({}, True))

    def test_an_unrelated_flag_does_not_count(self):
        self.assertTrue(
            TodoUpgrade.needs_update_all({"state_1_restore_database": True})
        )


class TestRewindReallyReplays(StatusCase):
    """Rembobiner doit REJOUER l'étape, pas seulement effacer sa trace.

    Un journal venant d'une vieille base porte `state_1_update_all` : la mise
    à jour précoce, offerte avant la neutralisation. Le travail est celui de
    l'étape 2, seul le nom dit 1. Rembobiner à l'étape 2 gardait donc ce
    drapeau — son préfixe le rangeait dans l'étape 1 — et l'étape sautait
    alors qu'on venait de demander à la rejouer.

    Effacer les clés ne suffit pas à le prouver : il faut interroger les
    gardes qui décident du travail.
    """

    def journal(self):
        """La forme d'un vrai journal ayant fait la mise à jour précoce."""
        return {
            "config_database_name": "db",
            "state_0_install_odoo": True,
            "state_0_search_missing_module": True,
            "state_1_restore_database": True,
            "state_1_update_all": True,
            "state_1_neutralize_database": True,
            "state_3_clean_database": True,
            "state_4_upgrade_odoo_lst": [True, False],
        }

    def rewind(self, step):
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()):
            return TodoUpgrade.rewind_progression(self.journal(), step)

    def test_going_back_to_step_2_runs_the_update_again(self):
        # Rembobiner à une étape la rejoue : sans cela, la migration continue
        # en ignorant l'étape choisie et saute en silence une mise à jour de
        # plusieurs heures.
        self.assertTrue(
            TodoUpgrade.needs_update_all(self.rewind(2)),
            "rembobiner à l'étape 2 doit rejouer la mise à jour",
        )

    def test_the_earlier_steps_replay_it_too(self):
        for step in (0, 1):
            self.assertTrue(
                TodoUpgrade.needs_update_all(self.rewind(step)),
                f"étape {step}",
            )

    def test_going_back_to_a_later_step_leaves_it_done(self):
        # Le symétrique : reculer à l'étape 3 ne doit PAS relancer l'étape 2.
        for step in (3, 4):
            self.assertFalse(
                TodoUpgrade.needs_update_all(self.rewind(step)),
                f"étape {step}",
            )

    def test_no_work_guard_of_the_chosen_step_or_later_survives(self):
        # Les gardes sont lues dans la SOURCE : une garde ajoutée plus tard
        # sera couverte sans que ce test soit retouché.
        import ast

        from script.todo import todo_upgrade

        guards = set()
        with open(todo_upgrade.__file__) as handle:
            tree = ast.parse(handle.read())
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.If) and isinstance(node.test, ast.UnaryOp)
            ):
                continue
            for sub in ast.walk(node.test):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "get"
                    and sub.args
                    and isinstance(sub.args[0], ast.Constant)
                    and str(sub.args[0].value).startswith("state_")
                ):
                    guards.add(str(sub.args[0].value))
        self.assertTrue(
            guards, "aucune garde trouvée : le test ne prouve rien"
        )
        for step, _ in MIGRATION_STEP:
            kept = self.rewind(step)
            still_closed = [
                key
                for key in sorted(guards)
                if todo_upgrade.flag_step(key) >= step and kept.get(key)
            ]
            self.assertEqual(still_closed, [], f"étape {step}")


class TestEveryKeyBelongsToSomeone(unittest.TestCase):
    """Aucune clé du journal ne doit échapper au classement.

    Rembobiner ne gardait que ce qui ne commençait pas par « state_ ». Vingt-
    cinq clés passaient donc au travers, dont les réponses par palier de
    l'étape 4 : l'étape choisie se rejouait, les suivantes repartaient sur les
    décisions de la course précédente et ne demandaient plus rien.

    Ce test lit les clés dans la SOURCE. Une clé ajoutée demain sans être
    classée le fera échouer, au lieu de survivre en silence au rembobinage.
    """

    def keys_in_source(self):
        import ast

        from script.todo import todo_upgrade

        with open(todo_upgrade.__file__) as handle:
            tree = ast.parse(handle.read())
        keys = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (
                        isinstance(target, ast.Subscript)
                        and isinstance(target.value, ast.Attribute)
                        and target.value.attr == "dct_progression"
                        and isinstance(target.slice, ast.Constant)
                    ):
                        keys.add(str(target.slice.value))
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and node.args
                and isinstance(node.args[0], ast.Constant)
            ):
                owner = node.func.value
                name = getattr(owner, "attr", getattr(owner, "id", ""))
                if "progression" in str(name):
                    keys.add(str(node.args[0].value))
        return keys

    def test_no_key_is_left_unclassified(self):
        from script.todo import todo_upgrade

        keys = self.keys_in_source()
        self.assertGreater(len(keys), 30, "l'extraction n'a rien trouvé")
        orphans = sorted(
            key
            for key in keys
            if key not in todo_upgrade.GLOBAL_PROGRESSION_KEY
            and todo_upgrade.flag_step(key) is None
        )
        self.assertEqual(
            orphans, [], "à classer : global, ou à quelle étape ?"
        )

    def test_a_key_is_never_both_global_and_owned(self):
        from script.todo import todo_upgrade

        for key in sorted(todo_upgrade.GLOBAL_PROGRESSION_KEY):
            self.assertIsNone(todo_upgrade.flag_step(key), key)


class TestRewindDropsTheAnswersToo(StatusCase):
    """« Il faut aussi revert les variables mises à jour entre les étapes. »"""

    def journal(self):
        return {
            "config_database_name": "db",
            "target_odoo_version": "18.0",
            "migration_file": "a.zip",
            "config_state_1_install_module": ["sale"],
            "config_state_4_install_module": [False, ["stock"]],
            "config_state_4_uninstall_module": [False, False],
            "config_state_4_module_to_migrate_code": [[], ["m"]],
            "dct_module_exist": {"sale": "1.0"},
            "state_0_install_odoo": True,
            "state_2_update_all": True,
        }

    def rewind(self, step):
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()):
            return TodoUpgrade.rewind_progression(self.journal(), step)

    def test_the_step_4_answers_go_when_step_4_is_replayed(self):
        # Rembobiner oublie aussi les réponses des étapes suivantes : sinon
        # l'étape rejouée repart, mais les suivantes reprennent d'anciens
        # choix.
        kept = self.rewind(2)
        for key in (
            "config_state_4_install_module",
            "config_state_4_uninstall_module",
            "config_state_4_module_to_migrate_code",
        ):
            self.assertNotIn(key, kept, key)

    def test_the_step_1_answers_stay_when_step_1_is_kept(self):
        # Le symétrique : rembobiner à 2 ne doit pas re-demander l'étape 1.
        self.assertIn("config_state_1_install_module", self.rewind(2))
        self.assertNotIn("config_state_1_install_module", self.rewind(1))

    def test_the_step_0_module_search_output_goes_with_step_0(self):
        # `dct_module_exist` ne nomme aucune étape mais est produit par la 0,
        # et relu par la 4 : le garder après un rembobinage à 0 ferait juger
        # la 4 sur un inventaire périmé.
        self.assertNotIn("dct_module_exist", self.rewind(0))
        self.assertIn("dct_module_exist", self.rewind(1))

    def test_the_decisions_survive_every_rewind(self):
        # Sans elles on ne saurait plus QUELLE base on migre : le rembobinage
        # deviendrait une autre migration.
        for step, _ in MIGRATION_STEP:
            kept = self.rewind(step)
            for key in ("config_database_name", "target_odoo_version"):
                self.assertIn(key, kept, f"{key} à l'étape {step}")


class TestRewindOneVersionBump(unittest.TestCase):
    """Rejouer un palier de l'étape 4 doit aussi rendre ses réponses."""

    def journal(self):
        return {
            "state_4_clone_odoo_lst": [True, True, True],
            "state_4_uninstall_module": [True, True, False],
            "config_state_4_install_module": [["sale"], ["stock"], False],
            "config_state_4_module_to_migrate_code": [["m1"], ["m2"], []],
            "state_4_lst_module_missing": ["a", "b"],
            "state_4_len_lst_module_missing": 40,
        }

    def test_the_answers_of_the_replayed_bumps_are_cleared(self):
        kept = TodoUpgrade.rewind_version_bump(self.journal(), 1)
        self.assertEqual(
            kept["config_state_4_install_module"][1:], [[], False]
        )
        self.assertEqual(kept["config_state_4_install_module"][0], ["sale"])

    def test_a_list_entry_stays_a_list(self):
        # Le code fait .append() sur cette entrée sans l'avoir revue : un
        # False à sa place ferait planter le palier qu'on vient de rejouer.
        kept = TodoUpgrade.rewind_version_bump(self.journal(), 1)
        for entry in kept["config_state_4_module_to_migrate_code"]:
            self.assertIsInstance(entry, list)

    def test_a_flat_list_is_not_a_per_bump_list(self):
        # `state_4_lst_module_missing` est une liste de modules, pas un
        # tableau par palier : la tronquer perdrait l'inventaire.
        kept = TodoUpgrade.rewind_version_bump(self.journal(), 1)
        self.assertEqual(kept["state_4_lst_module_missing"], ["a", "b"])
        self.assertEqual(kept["state_4_len_lst_module_missing"], 40)

    def test_the_earlier_bumps_are_untouched(self):
        kept = TodoUpgrade.rewind_version_bump(self.journal(), 2)
        self.assertEqual(kept["state_4_clone_odoo_lst"], [True, True, False])


class TestBackGate(unittest.TestCase):
    """Revenir à une étape précédente depuis une invite en cours de route.

    Ces invites ne demandaient qu'à continuer. S'apercevoir à ce moment-là
    qu'une étape antérieure méritait un autre choix n'avait qu'une issue :
    Ctrl+C, qui laisse la progression telle quelle et oblige à retrouver
    l'écran de reprise. « b » fait le travail proprement.
    """

    def setUp(self):
        import os
        import shutil
        import tempfile

        # Enregistré avant le retour au répertoire d'origine : les nettoyages
        # s'exécutent à rebours, on quitte le répertoire avant de l'effacer.
        workdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, workdir, ignore_errors=True)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(workdir)
        os.makedirs(".venv.erplibre", exist_ok=True)
        self.addCleanup(
            setattr, todo_i18n, "_current_lang", todo_i18n._current_lang
        )
        todo_i18n._current_lang = "en"

    def gate(self, answers):
        """(a arrêté ?, valeur rendue, progression) après ces réponses."""
        import builtins
        import contextlib
        import io

        from script.todo.todo_upgrade import MigrationRewind

        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = {
            "config_database_name": "db",
            "state_0_install_odoo": True,
            "state_1_restore_database": True,
            "state_2_update_all": True,
            "state_3_clean_database": True,
        }
        upgrade.lst_command_executed = []
        seq = iter(answers)
        original = builtins.input
        builtins.input = lambda *a: next(seq)
        self.addCleanup(setattr, builtins, "input", original)
        stopped, returned = False, None
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                returned = upgrade.ask_gate("? ")
        except MigrationRewind:
            stopped = True
        self.assertEqual(next(seq, None), None, "réponse non lue")
        return stopped, returned, upgrade.dct_progression

    def test_a_normal_answer_passes_straight_through(self):
        stopped, returned, _ = self.gate(["y"])
        self.assertFalse(stopped)
        self.assertEqual(returned, "y")

    def test_b_then_a_step_rewinds_and_stops(self):
        # L'étape 2, par le numéro que la liste affiche, [3], ou par son
        # nom, puis confirmée.
        for answer in ("3", "Step 2"):
            with self.subTest(answer=answer):
                stopped, _, progression = self.gate(["b", answer, "y"])
                self.assertTrue(stopped)
                # L'étape choisie et les suivantes sont effacées, les
                # précédentes non.
                self.assertIn("state_1_restore_database", progression)
                self.assertNotIn("state_2_update_all", progression)
                self.assertNotIn("state_3_clean_database", progression)

    def test_cancelling_the_rewind_does_not_stop_the_migration(self):
        # Renoncer au retour en arrière n'arrête pas la migration : on
        # revient à la même invite, exactement là où l'on était.
        stopped, returned, progression = self.gate(["b", "", "y"])
        self.assertFalse(stopped)
        self.assertEqual(returned, "y")
        self.assertIn("state_3_clean_database", progression)

    def test_a_step_not_confirmed_is_not_a_rewind(self):
        # Une étape choisie, puis une réponse vide à la confirmation : rien
        # n'est rembobiné, et l'invite reprend.
        stopped, returned, progression = self.gate(["b", "3", "", "y"])
        self.assertFalse(stopped)
        self.assertEqual(returned, "y")
        self.assertIn("state_3_clean_database", progression)

    def test_an_unknown_step_is_not_a_rewind(self):
        # « zzz » est dit invalide et la question revient ; la réponse vide
        # qui suit renonce, et l'invite reprend.
        stopped, returned, progression = self.gate(["b", "zzz", "", ""])
        self.assertFalse(stopped)
        self.assertEqual(returned, "")
        self.assertIn("state_3_clean_database", progression)

    def test_the_answer_is_case_insensitive(self):
        stopped, _, _ = self.gate(["B", "1", "y"])
        self.assertTrue(stopped)


class TestStep1KeepsTheNeutralizedName(StatusCase):
    """L'étape 1 suffixe « _neutralize » une seule fois.

    `config_database_name` porte le suffixe, et `config_database_suffixed`
    le dit, avant que `state_1_neutralize_database` ne soit écrit : un
    arrêt entre les deux laisse ce drapeau faux, et la relance repose la
    question de la porte sur un nom déjà suffixé.
    """

    SUFFIXED = {
        "config_database_name": "forged_pause_db_neutralize",
        "config_database_suffixed": True,
    }

    def step1(self, progression, answer="", default="forged_pause_db"):
        """(nom de travail, commandes lancées, progression) après le nom,
        la porte, la restauration et la neutralisation de l'étape 1, la
        porte recevant `answer` du port scripté, le nom proposé valant
        `default` et accepté d'une réponse vide."""
        import contextlib
        import io
        import types

        from script.todo import ui
        from script.todo.ui.port import ScriptedPort

        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = dict(progression)
        upgrade.file_path = "forged_pause_db.zip"
        upgrade.write_config = lambda: None
        upgrade.ask = lambda prompt: ""
        upgrade.copy_to_image_db = lambda path: True
        commands = []

        def execute(command, **kwargs):
            commands.append(command)
            return 0, command

        upgrade.todo_upgrade_execute = execute
        run = types.SimpleNamespace(
            default_database_name=default, start_version=16
        )
        with (
            contextlib.redirect_stdout(io.StringIO()),
            ui.bind(ScriptedPort([answer])) as port,
        ):
            upgrade._step1_database_name(run)
            upgrade._step1_neutralize_gate(run)
            upgrade._step1_restore(run)
            upgrade._step1_neutralize(run)
        self.assertEqual(port.answers, [])
        return run.database_name, commands, upgrade.dct_progression

    def test_a_relaunch_after_the_restore_neutralizes_the_same_base(self):
        # La restauration a réussi, la neutralisation non : la relance la
        # rejoue sur la base restaurée, pas sur un nom suffixé deux fois.
        name, commands, progression = self.step1(
            {**self.SUFFIXED, "state_1_restore_database": True}
        )
        self.assertEqual(name, "forged_pause_db_neutralize")
        self.assertEqual(
            progression["config_database_name"], "forged_pause_db_neutralize"
        )
        self.assertEqual(
            commands,
            [
                "./script/addons/update_prod_to_dev.sh"
                " forged_pause_db_neutralize"
            ],
        )
        self.assertTrue(progression["state_1_neutralize_database"])

    def test_a_relaunch_before_the_restore_restores_under_the_same_name(self):
        name, commands, _ = self.step1(dict(self.SUFFIXED))
        self.assertEqual(name, "forged_pause_db_neutralize")
        self.assertIn("--database forged_pause_db_neutralize ", commands[0])

    def test_a_first_run_suffixes_once(self):
        name, commands, progression = self.step1(
            {"config_database_name": "forged_pause_db"}
        )
        self.assertEqual(name, "forged_pause_db_neutralize")
        self.assertEqual(
            progression["config_database_name"], "forged_pause_db_neutralize"
        )
        self.assertIn("--database forged_pause_db_neutralize ", commands[0])
        self.assertTrue(progression["config_database_suffixed"])

    def test_a_first_run_suffixes_a_name_that_ends_like_the_suffix(self):
        # Le nom proposé d'une sauvegarde « …_neutralize.zip » finit déjà
        # par le suffixe : restaurer sous lui supprimerait la base qui le
        # porte, la restauration vise donc le nom suffixé.
        name, commands, progression = self.step1(
            {}, default="forged_pause_db_neutralize"
        )
        self.assertEqual(name, "forged_pause_db_neutralize_neutralize")
        self.assertIn(
            "--database forged_pause_db_neutralize_neutralize ", commands[0]
        )
        self.assertTrue(progression["config_database_suffixed"])

    def test_skipping_the_neutralization_keeps_the_name(self):
        name, commands, progression = self.step1(
            {"config_database_name": "forged_pause_db"}, answer="n"
        )
        self.assertEqual(name, "forged_pause_db")
        self.assertNotIn("config_database_suffixed", progression)
        self.assertEqual(len(commands), 1, commands)
        self.assertTrue(progression["state_1_neutralize_database"])


class Step1Case(StatusCase):
    """Les questions du début de l'étape 1, jouées sur le port scripté,
    dont chaque réponse doit être lue. Rien n'est lancé : chaque commande
    de `todo_upgrade_execute` est notée dans `self.commands` et réussit ;
    chaque `write_config`, la progression qu'il écrit, dans
    `self.writes`."""

    def setUp(self):
        super().setUp()
        from script.todo import auto_ask

        self.addCleanup(auto_ask.export, False)
        self.commands, self.writes = [], []

    def upgrade(self, progression, auto=False):
        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = dict(progression)
        upgrade.lst_command_executed = []
        upgrade.write_config = lambda: self.writes.append(
            dict(upgrade.dct_progression)
        )

        def execute(command, **kwargs):
            self.commands.append(command)
            return 0, command

        upgrade.todo_upgrade_execute = execute
        if auto:
            upgrade.auto_execute = True
        return upgrade

    def play(self, step, answers, progression, auto=False, **doubles):
        """(issue, run) de la méthode `step` jouée sur `answers` ; l'issue
        vaut le nom de l'exception levée, None sinon. `doubles` remplacent
        des méthodes de la migration. Les questions du port dans
        `self.asked`, ses `notice` dans `self.notices`."""
        import contextlib
        import io
        import types
        from unittest import mock

        from script.todo import ui
        from script.todo.todo_upgrade import MigrationRewind, MigrationStop
        from script.todo.ui.port import ScriptedPort

        upgrade = self.upgrade(progression, auto)
        for name, double in doubles.items():
            setattr(upgrade, name, double)
        run = types.SimpleNamespace(
            database_name="forged_pause_db",
            default_database_name="forged_pause_db",
        )
        issue = None
        with (
            mock.patch("builtins.input", side_effect=AssertionError),
            contextlib.redirect_stdout(io.StringIO()),
            ui.bind(ScriptedPort(list(answers))) as port,
        ):
            try:
                getattr(upgrade, step)(run)
            except (MigrationStop, MigrationRewind) as error:
                issue = type(error).__name__
        self.assertEqual(port.answers, [])
        self.asked = [e for e in port.events if "kind" in e]
        self.notices = [e["text"] for e in port.events if "level" in e]
        return issue, run


class TestTheNeutralizationGate(Step1Case):
    """« Neutraliser la base ? », oui par défaut : oui ajoute
    « _neutralize » au nom de travail, non le garde, Ctrl+D arrête la
    migration avant d'écrire quoi que ce soit."""

    FRESH = {"config_database_name": "forged_pause_db"}

    def gate(self, answers, auto=False, **doubles):
        return self.play(
            "_step1_neutralize_gate", answers, self.FRESH, auto, **doubles
        )

    def test_enter_and_yes_neutralize(self):
        for answer in ("", "y", " Y ", "o"):
            with self.subTest(answer=answer):
                self.writes.clear()
                issue, run = self.gate([answer])
                self.assertIsNone(issue)
                self.assertTrue(run.do_neutralize)
                self.assertEqual(
                    run.database_name, "forged_pause_db_neutralize"
                )
                self.assertEqual(
                    self.writes[-1]["config_database_name"],
                    "forged_pause_db_neutralize",
                )

    def test_no_keeps_the_name(self):
        issue, run = self.gate(["n"])
        self.assertIsNone(issue)
        self.assertFalse(run.do_neutralize)
        self.assertEqual(run.database_name, "forged_pause_db")
        self.assertEqual(self.writes, [])

    def test_the_old_1_is_a_typo(self):
        issue, run = self.gate(["1", "n"])
        self.assertIsNone(issue)
        self.assertEqual(len(self.asked), 2)
        self.assertEqual(len(self.notices), 1)
        self.assertEqual(run.database_name, "forged_pause_db")

    def test_ctrl_d_stops_and_writes_nothing(self):
        issue, run = self.gate([EOFError()])
        self.assertEqual(issue, "MigrationStop")
        self.assertEqual(self.writes, [])
        self.assertEqual(run.database_name, "forged_pause_db")

    def test_the_question_says_its_default_and_its_letters(self):
        self.gate([""])
        (asked,) = self.asked
        self.assertEqual(asked["kind"], "confirm")
        self.assertEqual(asked["prompt"], "💬 Neutralize the database?")
        self.assertEqual(asked["default"], "y")
        self.assertTrue(asked["back"])
        self.assertEqual([o["key"] for o in asked["options"]], ["b", "t"])
        self.assertNotIn("timeout_s", asked)

    def test_t_shows_the_state_then_asks_again(self):
        shown = []
        issue, run = self.gate(
            ["t", "n"], show_migration_status=lambda: shown.append(1)
        )
        self.assertIsNone(issue)
        self.assertEqual(shown, [1])
        self.assertEqual(self.asked, [self.asked[0]] * 2)

    def test_b_rewinds_or_asks_again(self):
        issue, _run = self.gate(["b"], rewind_to_chosen_step=lambda: True)
        self.assertEqual(issue, "MigrationRewind")
        self.assertEqual(self.writes, [])
        issue, _run = self.gate(
            ["b", "n"], rewind_to_chosen_step=lambda: False
        )
        self.assertIsNone(issue)

    def test_the_deadline_neutralizes(self):
        with closed_after(1):
            issue, run = self.gate([], auto=True)
        self.assertIsNone(issue)
        self.assertTrue(run.do_neutralize)
        (asked,) = self.asked
        self.assertEqual(asked["timeout_s"], TodoUpgrade.AUTO_DELAY)

    def test_once_neutralized_nothing_is_asked(self):
        issue, run = self.play(
            "_step1_neutralize_gate",
            [],
            {**self.FRESH, "state_1_neutralize_database": True},
        )
        self.assertIsNone(issue)
        self.assertFalse(run.do_neutralize)
        self.assertEqual(self.asked, [])


class TestTheUpdateBeforeNeutralizing(Step1Case):
    """« Mettre à jour tous les modules avant la neutralisation (déjà
    neutralisée par Odoo si pris en charge) ? », non par défaut : seul un
    oui, « y » ou « o », lance `update_addons_all.sh`."""

    UPDATE = "./script/addons/update_addons_all.sh forged_pause_db"

    def update(self, answers, auto=False):
        return self.play("_step1_update_before", answers, {}, auto)

    def test_enter_and_no_run_nothing(self):
        for answer in ("", "n", EOFError()):
            with self.subTest(answer=answer):
                issue, run = self.update([answer])
                self.assertIsNone(issue)
                self.assertEqual(self.commands, [])
                self.assertFalse(run.already_update_state_1)
                self.assertEqual(self.writes, [])

    def test_yes_updates(self):
        for answer in ("y", "o"):
            with self.subTest(answer=answer):
                self.commands.clear()
                self.writes.clear()
                issue, run = self.update([answer])
                self.assertIsNone(issue)
                self.assertEqual(self.commands, [self.UPDATE])
                self.assertTrue(run.already_update_state_1)
                self.assertTrue(self.writes[-1]["state_1_update_all"])

    def test_the_old_1_is_a_typo(self):
        issue, _run = self.update(["1", "n"])
        self.assertIsNone(issue)
        self.assertEqual(self.commands, [])
        self.assertEqual(len(self.asked), 2)
        self.assertEqual(len(self.notices), 1)

    def test_the_question_says_its_default(self):
        self.update([""])
        (asked,) = self.asked
        self.assertEqual(asked["kind"], "confirm")
        self.assertEqual(
            asked["prompt"],
            "💬 Update all addons before neutralizing (already neutralized"
            " by Odoo if supported)?",
        )
        self.assertEqual(asked["default"], "n")


class TestCtrlDAtTheTypedValues(Step1Case):
    """Ctrl+D au chemin de la sauvegarde ou au nom de la base arrête la
    migration (MigrationStop) sans rien écrire dans la progression."""

    def typed(self, step, progression=None):
        import contextlib
        import io
        import types
        from unittest import mock

        from script.todo.todo_upgrade import MigrationStop

        upgrade = self.upgrade(progression or {})
        run = types.SimpleNamespace(default_database_name="forged_pause_db")
        with (
            mock.patch("builtins.input", side_effect=EOFError),
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(MigrationStop),
        ):
            getattr(upgrade, step)(run)
        return upgrade.dct_progression

    def test_at_the_backup_file(self):
        progression = self.typed("_upgrade_backup_file")
        self.assertEqual((progression, self.writes), ({}, []))

    def test_at_the_database_name(self):
        progression = self.typed("_step1_database_name")
        self.assertEqual((progression, self.writes), ({}, []))


if __name__ == "__main__":
    unittest.main()
