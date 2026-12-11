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
            "state_4_after_upgrade_lst": [True, True, False],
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

    def test_the_suite_of_the_replayed_bumps_is_cleared(self):
        # La suite du palier I se rejoue avec OpenUpgrade : gardée finie,
        # la relance qui suit un arrêt dans la suite la sauterait.
        kept = TodoUpgrade.rewind_version_bump(self.journal(), 1)
        self.assertEqual(
            kept["state_4_after_upgrade_lst"], [True, False, False]
        )


class TestBackGate(unittest.TestCase):
    """Revenir à une étape précédente depuis une pause de la migration
    (`pause` et les lettres de `gate_letters`), joué sur le port scripté.

    « b » choisit l'étape, la confirme, rembobine la progression, l'écrit
    et lève MigrationRewind ; y renoncer repose la même pause, qui
    continue ensuite.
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
        """(a arrêté ?, valeur rendue, progression) après ces réponses,
        qui doivent toutes être lues."""
        import contextlib
        import io
        from unittest import mock

        from script.todo import ui
        from script.todo.todo_upgrade import MigrationRewind
        from script.todo.ui.port import ScriptedPort

        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = {
            "config_database_name": "db",
            "state_0_install_odoo": True,
            "state_1_restore_database": True,
            "state_2_update_all": True,
            "state_3_clean_database": True,
        }
        upgrade.lst_command_executed = []
        stopped, returned = False, None
        with (
            mock.patch("builtins.input", side_effect=AssertionError),
            contextlib.redirect_stdout(io.StringIO()),
            ui.bind(ScriptedPort(list(answers))) as port,
        ):
            try:
                returned = upgrade.pause("? ", letters=upgrade.gate_letters())
            except MigrationRewind:
                stopped = True
        self.assertEqual(port.answers, [], "réponse non lue")
        return stopped, returned, upgrade.dct_progression

    def test_continuing_passes_straight_through(self):
        for answer in ("", "c"):
            with self.subTest(answer=answer):
                stopped, returned, _ = self.gate([answer])
                self.assertFalse(stopped)
                self.assertEqual(returned, "")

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
        # Renoncer au retour en arrière n'arrête pas la migration : la
        # même pause revient, exactement là où l'on était.
        stopped, returned, progression = self.gate(["b", "", ""])
        self.assertFalse(stopped)
        self.assertEqual(returned, "")
        self.assertIn("state_3_clean_database", progression)

    def test_a_step_not_confirmed_is_not_a_rewind(self):
        # Une étape choisie, puis une réponse vide à la confirmation : rien
        # n'est rembobiné, et la pause reprend.
        stopped, returned, progression = self.gate(["b", "3", "", ""])
        self.assertFalse(stopped)
        self.assertEqual(returned, "")
        self.assertIn("state_3_clean_database", progression)

    def test_an_unknown_step_is_not_a_rewind(self):
        # « zzz » est dit invalide et la question revient ; la réponse vide
        # qui suit renonce, et la pause reprend.
        stopped, returned, progression = self.gate(["b", "zzz", "", ""])
        self.assertFalse(stopped)
        self.assertEqual(returned, "")
        self.assertIn("state_3_clean_database", progression)

    def test_the_answer_is_case_insensitive(self):
        stopped, _, _ = self.gate(["B", "1", "y"])
        self.assertTrue(stopped)


class TestStep1KeepsTheNeutralizedName(StatusCase):
    """L'étape 1 suffixe « _neutralize » une seule fois, et neutralise la
    base qu'elle a restaurée.

    `config_database_name` porte le suffixe, `config_database_suffixed`
    le dit et `config_state_1_neutralize` garde la réponse de la porte,
    avant que `state_1_neutralize_database` ne soit écrit : un arrêt entre
    les deux laisse ce drapeau faux, et la relance reprend la réponse
    gardée sans reposer la question.
    """

    SUFFIXED = {
        "config_database_name": "forged_pause_db_neutralize",
        "config_database_suffixed": True,
        "config_state_1_neutralize": True,
    }

    def step1(self, progression, answer="", default="forged_pause_db"):
        """(nom de travail, commandes lancées, progression) après le nom,
        la porte, la restauration et la neutralisation de l'étape 1, la
        porte recevant `answer` du port scripté, aucune réponse quand
        `answer` vaut None, le nom proposé valant `default` et accepté
        d'une réponse vide."""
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
            ui.bind(ScriptedPort([] if answer is None else [answer])) as port,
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
            {**self.SUFFIXED, "state_1_restore_database": True}, answer=None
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

    def test_a_relaunch_after_a_no_keeps_the_restored_base(self):
        # Non, puis la restauration sous le nom nu : la relance ne repose
        # pas la question, ne suffixe pas et ne neutralise rien.
        restored = {
            "config_database_name": "forged_pause_db",
            "config_state_1_neutralize": False,
            "state_1_restore_database": True,
        }
        name, commands, progression = self.step1(restored, answer=None)
        self.assertEqual(name, "forged_pause_db")
        self.assertEqual(
            progression["config_database_name"], "forged_pause_db"
        )
        self.assertEqual(commands, [])
        self.assertTrue(progression["state_1_neutralize_database"])

    def test_a_relaunch_without_the_answer_keeps_the_restored_name(self):
        # Une progression qui n'a pas gardé la réponse repose la question,
        # mais la base restaurée garde son nom : oui la neutralise.
        restored = {
            "config_database_name": "forged_pause_db_neutralize",
            "state_1_restore_database": True,
        }
        name, commands, progression = self.step1(restored)
        self.assertEqual(name, "forged_pause_db_neutralize")
        self.assertEqual(
            commands,
            [
                "./script/addons/update_prod_to_dev.sh"
                " forged_pause_db_neutralize"
            ],
        )
        self.assertTrue(progression["config_state_1_neutralize"])

    def test_a_relaunch_without_the_answer_follows_the_restored_name(self):
        # Sans réponse gardée, la base restaurée sous le nom nu dit un non :
        # la question revient avec non par défaut, que prend une réponse
        # vide.
        restored = {
            "config_database_name": "forged_pause_db",
            "state_1_restore_database": True,
        }
        name, commands, progression = self.step1(restored)
        self.assertEqual(name, "forged_pause_db")
        self.assertEqual(commands, [])
        self.assertIs(progression["config_state_1_neutralize"], False)

    def test_a_relaunch_before_the_restore_restores_under_the_same_name(self):
        name, commands, _ = self.step1(dict(self.SUFFIXED), answer=None)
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
        self.assertIs(progression["config_state_1_neutralize"], False)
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
        self.assertEqual(
            self.writes,
            [{**self.FRESH, "config_state_1_neutralize": False}],
        )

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

    def test_a_progression_without_a_file_asks_for_one(self):
        # `migration_file` vide se traite comme absent : le chemin est
        # redemandé, au lieu d'ouvrir un zip sans nom.
        progression = self.typed(
            "_upgrade_backup_file", {"migration_file": None}
        )
        self.assertEqual(
            (progression, self.writes), ({"migration_file": None}, [])
        )

    def test_leaving_the_browser_without_a_file_stops(self):
        # Le navigateur quitté sans choix ne rappelle pas `on_file_selected` :
        # aucun chemin, la migration s'arrête sans rien écrire.
        import contextlib
        import io
        import types
        from unittest import mock

        from script.todo import todo_upgrade
        from script.todo.todo_upgrade import MigrationStop

        opened = []

        class Browser:
            def __init__(self, directory, callback, *args, **kwargs):
                opened.append(directory)

            def run_main_frame(self):
                pass

        upgrade = self.upgrade({})
        upgrade.file_path = None
        run = types.SimpleNamespace(default_database_name="forged_pause_db")
        with (
            mock.patch("builtins.input", return_value=""),
            mock.patch.object(
                todo_upgrade.todo_file_browser, "FileBrowser", Browser
            ),
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(MigrationStop),
        ):
            upgrade._upgrade_backup_file(run)
        self.assertEqual(len(opened), 1)
        self.assertEqual((upgrade.dct_progression, self.writes), ({}, []))


class TestTheMissingModulesOfABump(Step1Case):
    """Palier F : les modules manquants de la version, un choix simple —
    tous les supprimer (par défaut), en choisir, n'en supprimer aucun et
    migrer leur code —, joué sur le port scripté avec la suppression qui
    suit (`_bump_missing_choice` puis `_bump_delete_missing`). Rien n'est
    lancé : chaque commande est notée dans `self.commands`, chaque liste
    désinstallée dans `self.uninstalled`."""

    MISSING = ["forged_choice_module", "forged_choice_module_web"]
    # Ce que le passage à 15 et à 17 retire toujours, avec les choisis.
    BUMP_15 = [
        "users_default_groups",
        "web_editor_backend_context",
        "website_google_analytics_fixed",
    ]
    BUMP_17 = ["export_delete_login_log"]
    CHOICE = "What to do with the missing modules?"
    PICK = "Which missing modules to delete?"
    MORE = "Add other module names to delete?"
    DELETE = "Delete these modules from the bump database:"
    OTHERS = (
        "The others have their code migrated, which writes in the addons"
        " repositories:"
    )

    def bump_f(self, answers, version=17, auto=False, typed=""):
        """(issue, bump) du palier F vers `version`, joué sur `answers` ;
        `typed`, ce que rendent les noms tapés, une exception levée."""
        import types

        bump = types.SimpleNamespace(
            lst_module_missing_next_version=list(self.MISSING),
            lst_module_to_delete=[],
            lst_module_to_migrate=["forged_stale_entry"],
            lst_module_to_install=[],
            database_name_upgrade="forged_pause_db_upgrade",
            last_database_name="forged_pause_db",
            is_delete_all=None,
        )
        self.uninstalled, self.typed_asks = [], []

        def ask(prompt, default=""):
            self.typed_asks.append(prompt)
            if isinstance(typed, BaseException):
                raise typed
            return typed

        def step(run):
            self.played._bump_missing_choice(bump, version)
            self.played._bump_delete_missing(run, bump, 0, version)

        issue, _run = self.play(
            "forged_bump_f",
            answers,
            {},
            auto,
            ask=ask,
            add_comment_progression=lambda message: None,
            switch_odoo=lambda odoo_version: None,
            uninstall_list_for=lambda v, db, chosen: list(chosen),
            uninstall_from_database=lambda modules, db, v: (
                self.uninstalled.append(modules)
            ),
            install_from_database=lambda modules, db, v: None,
            forged_bump_f=step,
        )
        return issue, bump

    def upgrade(self, progression, auto=False):
        """La migration de `Step1Case`, gardée dans `self.played`."""
        self.played = super().upgrade(progression, auto)
        return self.played

    def dropped(self):
        return [c for c in self.commands if "--only_drop" in c]

    def asked_text(self, needle):
        return [e for e in self.asked if needle in e.get("prompt", "")]

    def test_the_choice_and_its_default(self):
        self.bump_f([""])
        (choice,) = self.asked
        self.assertEqual(choice["kind"], "choose")
        self.assertEqual(choice["prompt"], f"💬 {self.CHOICE}")
        self.assertEqual(choice["default"], "1")
        self.assertEqual(
            [o["key"] for o in choice["options"]], ["1", "2", "3", "0"]
        )
        self.assertIn("(default)", choice["options"][0]["label"])
        self.assertIn("writes", choice["options"][2]["label"])
        self.assertIsNone(choice.get("timeout_s"))

    def test_enter_deletes_them_all_and_those_of_the_bump(self):
        for version, always in ((15, self.BUMP_15), (17, self.BUMP_17)):
            with self.subTest(version=version):
                self.commands.clear()
                issue, bump = self.bump_f([""], version=version)
                self.assertIsNone(issue)
                self.assertTrue(bump.is_delete_all)
                self.assertEqual(bump.lst_module_to_migrate, [])
                self.assertEqual(self.uninstalled, [[*self.MISSING, *always]])
                self.assertEqual(len(self.dropped()), 1)
                # La liste des manquants n'est pas la liste supprimée.
                self.assertEqual(
                    bump.lst_module_missing_next_version, self.MISSING
                )

    def test_in_auto_mode_the_deadline_deletes_them_all(self):
        # L'échéance, et l'annulation du compte à rebours (Ctrl+D comme le
        # journal des tâches), prennent le défaut : tous.
        for answers in ([""], [EOFError()]):
            with self.subTest(answers=answers):
                self.commands.clear()
                issue, bump = self.bump_f(answers, auto=True)
                self.assertIsNone(issue)
                (choice,) = self.asked
                self.assertEqual(choice["timeout_s"], TodoUpgrade.AUTO_DELAY)
                self.assertTrue(bump.is_delete_all)
                self.assertEqual(
                    self.uninstalled, [[*self.MISSING, *self.BUMP_17]]
                )

    def test_3_deletes_none_and_migrates_their_code(self):
        issue, bump = self.bump_f(["3"])
        self.assertIsNone(issue)
        self.assertFalse(bump.is_delete_all)
        self.assertEqual(bump.lst_module_to_delete, [])
        self.assertEqual((self.dropped(), self.uninstalled), ([], []))

    def test_pick_one_names_it_and_no_asks_the_choice_again(self):
        issue, _bump = self.bump_f(["2", "1", "", "n", "0"])
        self.assertEqual(issue, "MigrationStop")
        (pick,) = self.asked_text(self.PICK)
        self.assertTrue(pick["multi"])
        self.assertIsNone(pick["default"])
        self.assertEqual(
            [o["label"] for o in pick["options"][:2]],
            [f"{module} - None" for module in self.MISSING],
        )
        (delete,) = self.asked_text(self.DELETE)
        self.assertEqual(delete["default"], "n")
        # Ce qui part, puis le manquant non coché, dont le code est migré.
        self.assertEqual(
            delete["prompt"],
            f"💬 {self.DELETE} {self.MISSING[0]}, {self.BUMP_17[0]}?"
            f" {self.OTHERS} {self.MISSING[1]}.",
        )
        self.assertEqual(len(self.asked_text(self.CHOICE)), 2)
        self.assertEqual((self.commands, self.uninstalled), ([], []))

    def test_pick_one_then_yes_deletes_it_and_those_of_the_bump(self):
        issue, bump = self.bump_f(["2", "1", "", "y"])
        self.assertIsNone(issue)
        self.assertFalse(bump.is_delete_all)
        self.assertEqual(self.uninstalled, [[self.MISSING[0], *self.BUMP_17]])
        (more,) = self.asked_text(self.MORE)
        self.assertEqual(more["default"], "n")
        self.assertEqual(self.typed_asks, [])

    def test_pick_none_then_a_name_deletes_only_that_name(self):
        typed = "forged_choice_module_extra"
        issue, bump = self.bump_f(["2", "", "y", "y"], typed=f" {typed} ,")
        self.assertIsNone(issue)
        self.assertFalse(bump.is_delete_all)
        self.assertEqual(self.uninstalled, [[*self.BUMP_17, typed]])
        self.assertEqual(len(self.typed_asks), 1)
        (delete,) = self.asked_text(self.DELETE)
        self.assertTrue(
            delete["prompt"].endswith(
                f" {self.OTHERS} {', '.join(self.MISSING)}."
            )
        )

    def test_pick_all_deletes_them_all(self):
        for every in ("tout", "all", "*"):
            with self.subTest(every=every):
                issue, bump = self.bump_f(["2", every, "", "y"])
                self.assertIsNone(issue)
                self.assertTrue(bump.is_delete_all)
                (delete,) = self.asked_text(self.DELETE)
                self.assertNotIn(self.OTHERS, delete["prompt"])
                self.assertEqual(
                    self.uninstalled, [[*self.MISSING, *self.BUMP_17]]
                )

    def test_ctrl_d_at_the_names_adds_none(self):
        issue, _bump = self.bump_f(["2", "1", "y", "y"], typed=EOFError())
        self.assertIsNone(issue)
        self.assertEqual(self.uninstalled, [[self.MISSING[0], *self.BUMP_17]])

    def test_back_or_ctrl_d_in_the_list_asks_the_choice_again(self):
        for answer in ("0", EOFError()):
            with self.subTest(answer=answer):
                self.commands.clear()
                issue, _bump = self.bump_f(["2", answer, "3"])
                self.assertIsNone(issue)
                self.assertEqual(len(self.asked_text(self.CHOICE)), 2)
                self.assertEqual(self.asked_text(self.MORE), [])
                self.assertEqual(self.dropped(), [])

    def test_ctrl_d_at_the_deletion_asks_the_choice_again(self):
        issue, _bump = self.bump_f(["2", "1", "", EOFError(), "3"])
        self.assertIsNone(issue)
        self.assertEqual(len(self.asked_text(self.CHOICE)), 2)
        self.assertEqual((self.dropped(), self.uninstalled), ([], []))

    def test_nothing_to_delete_asks_the_choice_again(self):
        # Le passage à 16 ne retire rien de lui-même : une liste vide sans
        # nom ajouté ne demande pas de confirmer une suppression vide.
        issue, _bump = self.bump_f(["2", "", "", "3"], version=16)
        self.assertIsNone(issue)
        self.assertEqual(self.asked_text(self.DELETE), [])
        self.assertEqual(len(self.asked_text(self.CHOICE)), 2)
        self.assertEqual(self.dropped(), [])

    def test_a_typo_asks_again_and_runs_nothing(self):
        for answers in (["x", "3"], ["2", "x", "0", "3"], ["1,e", "3"]):
            with self.subTest(answers=answers):
                self.commands.clear()
                issue, _bump = self.bump_f(answers)
                self.assertIsNone(issue)
                self.assertEqual(len(self.notices), 1)
                self.assertEqual(self.dropped(), [])

    def test_back_and_ctrl_d_stop_the_migration(self):
        for answer in ("0", EOFError()):
            with self.subTest(answer=answer):
                self.commands.clear()
                issue, _bump = self.bump_f([answer])
                self.assertEqual(issue, "MigrationStop")
                self.assertEqual((self.commands, self.writes), ([], []))

    def test_a_closed_input_stops_without_looping(self):
        with closed_after(1):
            issue, _bump = self.bump_f([])
        self.assertEqual(issue, "MigrationStop")
        self.assertEqual(self.commands, [])


class TestTheBumpSuiteResumes(StatusCase):
    """La suite du palier I (`_bump_after_upgrade`) se rejoue à la relance
    quand un arrêt l'a coupée après qu'OpenUpgrade a réussi, sans relancer
    OpenUpgrade. Rien n'est lancé : chaque commande et chaque étape doublée
    est notée ; la mise à jour de tous les modules lève MigrationStop au
    premier passage, comme [0] au menu de son erreur."""

    UPGRADE_ALL = "./script/addons/update_addons_all.sh"
    CONFIG = (
        "./script/git/git_repo_update_group.py && ./script/generate_config.sh"
    )

    def setUp(self):
        super().setUp()
        from script.todo import auto_ask

        self.addCleanup(auto_ask.export, False)

    def bump_i(self, progression, answers, stop_at=None, fail_at=None):
        """(commandes et étapes notées, issue) du palier I d'une migration
        de 16 vers 17 sur `progression`, que les écritures modifient en
        place, les questions recevant `answers` ; l'issue vaut le nom de
        l'exception levée, None sinon. Une commande qui contient
        `stop_at` lève MigrationStop ; une qui contient `fail_at` rend
        le code 1."""
        import contextlib
        import io
        import types
        from unittest import mock

        from script.todo import ui
        from script.todo.todo_upgrade import MigrationStop
        from script.todo.ui.port import ScriptedPort

        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = progression
        upgrade.write_config = lambda: None
        upgrade.add_comment_progression = lambda message: None
        done = []

        def execute(command, **kwargs):
            done.append(command)
            if stop_at and stop_at in command:
                raise MigrationStop()
            if fail_at and fail_at in command:
                return 1, command
            return 0, command

        upgrade.todo_upgrade_execute = execute
        for name in (
            "run_on_terminal",
            "run_captured",
            "snapshot_cow_views",
            "diff_cow_views",
            "neutralize_cow_views",
            "repair_cow_render",
            "prompt_database_cleanup",
            "drop_duplicate_index",
            "restore_config_defaults",
            "prompt_smoke_public_url",
            "run_tool",
        ):
            setattr(
                upgrade,
                name,
                lambda *args, name=name, **kwargs: done.append(name),
            )
        run = types.SimpleNamespace(
            start_version=16, end_version=17, database_name="forged_pause_db"
        )
        issue = None
        with (
            mock.patch("builtins.input", side_effect=AssertionError),
            contextlib.redirect_stdout(io.StringIO()),
            ui.bind(ScriptedPort(list(answers))) as port,
        ):
            bump = upgrade._bump_state(run)
            bump.database_name_upgrade = bump.lst_database_name_upgrade[0]
            try:
                upgrade._bump_migrate_database(bump, 0, 17)
            except MigrationStop as error:
                issue = type(error).__name__
        self.assertEqual(port.answers, [])
        return done, issue

    def test_a_stop_in_the_suite_is_replayed_on_relaunch(self):
        import copy

        # La pause avant OpenUpgrade, puis oui à la mise à jour de tous
        # les modules, qui s'arrête.
        progression = {}
        done, issue = self.bump_i(
            progression, ["", "y"], stop_at=self.UPGRADE_ALL
        )
        self.assertEqual(issue, "MigrationStop")
        self.assertNotIn(self.CONFIG, done)
        upgraded = [c for c in done if "--upgrade-path=" in c]
        self.assertEqual(len(upgraded), 1, done)
        # La relance, sur la progression relue : la suite tourne, et
        # OpenUpgrade ne se relance pas.
        saved = copy.deepcopy(progression)
        done, issue = self.bump_i(saved, ["y", ""])
        self.assertIsNone(issue)
        self.assertEqual([c for c in done if "--upgrade-path=" in c], [])
        for step in (
            f"{self.UPGRADE_ALL} forged_pause_db_upgrade_17",
            self.CONFIG,
            "prompt_database_cleanup",
            "prompt_smoke_public_url",
        ):
            with self.subTest(step=step):
                self.assertIn(step, done)
        self.assertEqual(saved["state_4_after_upgrade_lst"], [True])
        # Une fois la suite finie, une autre relance ne fait plus rien.
        done, issue = self.bump_i(copy.deepcopy(saved), [])
        self.assertEqual((done, issue), ([], None))

    def test_a_replayed_bump_replays_its_suite_after_a_stop(self):
        import copy

        # Un palier fini, rejoué depuis la reprise (4.V), qui s'arrête
        # dans sa suite : la relance doit finir la suite.
        progression = {}
        self.assertEqual(self.bump_i(progression, ["", "y", ""])[1], None)
        rewound = TodoUpgrade.rewind_version_bump(progression, 0)
        done, issue = self.bump_i(rewound, ["", "y"], stop_at=self.UPGRADE_ALL)
        self.assertEqual(issue, "MigrationStop")
        self.assertEqual(
            len([c for c in done if "--upgrade-path=" in c]), 1, done
        )
        done, issue = self.bump_i(copy.deepcopy(rewound), ["y", ""])
        self.assertIsNone(issue)
        for step in (self.CONFIG, "prompt_database_cleanup"):
            with self.subTest(step=step):
                self.assertIn(step, done)

    def test_a_failed_upgrade_resets_what_the_clone_needs(self):
        # Le clone reconstruit est en version précédente : la bascule E,
        # la recherche F et la suite du palier sont à refaire sur lui.
        progression = {
            "state_4_clone_odoo_lst": [True],
            "state_4_switch_odoo_lst": [True],
            "state_4_search_missing_module": [True],
            "state_4_after_upgrade_lst": [True],
        }
        _done, issue = self.bump_i(
            progression, [""], fail_at="--upgrade-path="
        )
        self.assertIsNone(issue)
        for key in (
            "state_4_clone_odoo_lst",
            "state_4_switch_odoo_lst",
            "state_4_search_missing_module",
            "state_4_after_upgrade_lst",
        ):
            with self.subTest(key=key):
                self.assertEqual(progression[key], [False])

    def test_a_progression_without_the_list_has_its_suite_done(self):
        # Une progression écrite avant la liste de la suite : un palier
        # migré l'a finie.
        progression = {"state_4_upgrade_odoo_lst": ["forged OpenUpgrade run"]}
        done, issue = self.bump_i(progression, [])
        self.assertEqual((done, issue), ([], None))


if __name__ == "__main__":
    unittest.main()
