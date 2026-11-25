#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Réparer puis rejouer — et savoir s'arrêter.

Le motif d'échec le plus fréquent d'une migration est une copie COW en
retard sur sa vue module : « Element <xpath …> cannot be located in parent
view ». La réparation est connue, et c'est presque toujours ce qu'on allait
faire. D'où la remise des copies COW par défaut, et le rejeu automatique
derrière.

Mais un défaut qui agit doit savoir s'arrêter, et à deux titres :

- réinitialiser quand il n'y a RIEN à réinitialiser puis reproposer la même
  chose tournerait sans fin sur « Aucune copie COW n'a dérivé » ;
- une réparation qui ne suffit pas relancerait la commande indéfiniment.
  Trois tentatives, puis on rend la main : une migration lancée en
  auto-exécution tournerait sinon toute la nuit sur le même échec.

Ces tests comptent les tours. C'est la seule façon de prouver qu'une
boucle se termine. Le menu est une question du port : ses réponses
viennent d'un port scripté, et ses événements sont vérifiés.
"""

import io
import os
import sys
import types
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "test"))

from closed_input import closed_after  # noqa: E402

from script.execute.execute import Execute  # noqa: E402
from script.todo import todo_i18n  # noqa: E402
from script.todo.todo_upgrade import MigrationStop, TodoUpgrade  # noqa: E402

THEME = "theme_forged_choice_module"


def chooses(events):
    """Les questions `choose` parmi les événements d'un port scripté."""
    return [e for e in events if e.get("kind") == "choose"]


def error_menu(answers, database="db", themes=(), auto=False, **keep):
    """Le menu d'erreur (`_prompt_on_error`) joué sur `answers`, que le
    port scripté doit toutes lire, en anglais. Rend un espace de noms :
    `result`, ce qu'il rend, ou MigrationStop quand il la lève ; `acts`,
    les actions lancées dans l'ordre, (nom, *arguments) ; `detected`, le
    nombre de détections de thème ; `events`, ceux du port. Chaque action
    est un double qui rend False (0 pour une commande), ou la valeur de
    `keep` sous son nom ; `keys`, dans `keep`, donne au contraire les
    copies COW qui ont dérivé à la VRAIE `prompt_reset_stale_cow_views`.
    `themes` : les thèmes que l'erreur nomme. Avec `auto`, en mode
    automatique."""
    from script.todo import auto_ask, ui
    from script.todo.ui.port import ScriptedPort

    menu = types.SimpleNamespace(acts=[], detected=0)
    obj = TodoUpgrade.__new__(TodoUpgrade)
    obj.auto_execute = auto
    obj.dct_progression = {}
    obj.lst_command_executed = []
    obj.write_config = lambda: None

    def detect(base):
        menu.detected += 1
        return list(themes)

    def act(name, result):
        def double(*args):
            menu.acts.append((name, *args))
            return keep.get(name, result)

        return double

    obj.theme_blamed_by_the_error = detect
    for name in ("check_stale_cow_views", "prompt_fix_view_type"):
        setattr(obj, name, act(name, False))
    for name in ("run_on_terminal", "run_captured"):
        setattr(obj, name, act(name, 0))
    if "keys" in keep:
        obj.stale_cow_keys = lambda base: keep["keys"]
    else:
        obj.prompt_reset_stale_cow_views = act(
            "prompt_reset_stale_cow_views", False
        )
    obj.todo_upgrade_execute = act("todo_upgrade_execute", (0, ""))
    lang = todo_i18n._current_lang
    todo_i18n.use_lang("en")
    try:
        with (
            patch("builtins.input", side_effect=AssertionError),
            redirect_stdout(io.StringIO()) as out,
            ui.bind(ScriptedPort(list(answers))) as port,
        ):
            try:
                menu.result = obj._prompt_on_error(database)
            except MigrationStop:
                menu.result = MigrationStop
    finally:
        todo_i18n._current_lang = lang
        auto_ask.export(False)
    assert port.answers == [], f"answers left: {port.answers}"
    menu.events = port.events
    menu.text = out.getvalue()
    return menu


class Harness(unittest.TestCase):
    """Un pilote dont la commande échoue toujours, et qu'on observe."""

    def setUp(self):
        self.addCleanup(
            setattr, todo_i18n, "_current_lang", todo_i18n._current_lang
        )
        todo_i18n.use_lang("en")

    def upgrade(self, lst_answer=None, resets=None, echec=True, auto=True):
        """`resets` : ce que la réinitialisation rend, tour après tour ;
        `lst_answer` : les réponses du port scripté, après lesquelles
        l'entrée est fermée. En mode automatique (`auto`), une entrée
        fermée prend le défaut, comme l'échéance du compte à rebours."""
        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.auto_execute = auto
        obj.dct_progression = {}
        obj.lst_command_executed = []
        obj.write_config = lambda: None
        obj.database_from_command = lambda cmd: "db"
        self.lst_run = []
        self.lst_reset = []
        self.answers = list(lst_answer or [])

        class FauxExecute:
            def exec_command_live(_self, cmd, **kw):
                # Une interrogation de service — la détection de thème —
                # n'est pas un rejeu de la commande : l'inscrire dans
                # `lst_run` doublerait tous les comptes de cette suite.
                if "ir_module_module" in cmd:
                    if kw.get("return_status_and_output_and_command"):
                        return 0, cmd, []
                    return 0, cmd
                self.lst_run.append(cmd)
                # Toujours en échec : c'est le cas qu'on veut borner.
                statut = 1 if echec else 0
                # La FORME du retour suit les drapeaux, comme le vrai :
                # un faux qui rend toujours deux valeurs casse dès qu'un
                # appelant demande la sortie.
                if kw.get("return_status_and_output_and_command"):
                    return statut, cmd, []
                if kw.get("return_status_and_output"):
                    return statut, []
                return statut, cmd

        obj.execute = FauxExecute()
        suite = iter(resets if resets is not None else [])

        def faux_reset(database):
            self.lst_reset.append(database)
            try:
                return next(suite)
            except StopIteration:
                return False

        obj.prompt_reset_stale_cow_views = faux_reset
        obj.check_stale_cow_views = lambda db: None
        obj.run_captured = lambda cmd: 0
        return obj

    def executer(self, obj):
        """La sortie de la commande en échec jouée par `obj`, ses
        questions répondues par le port scripté, qui doit toutes les lire
        quand la commande rend ; ses événements dans `self.events`."""
        from script.todo import auto_ask, ui
        from script.todo.ui.port import ScriptedPort

        self.addCleanup(auto_ask.export, False)
        out = io.StringIO()
        with (
            patch("builtins.input", side_effect=AssertionError),
            redirect_stdout(out),
            ui.bind(ScriptedPort(self.answers)) as port,
        ):
            try:
                obj.todo_upgrade_execute(
                    "./script/addons/update_addons_all.sh db"
                )
            finally:
                self.events = port.events
        self.assertEqual(port.answers, [], "scripted answers left unread")
        return out.getvalue()


class TestRepairingThenReplaying(Harness):
    def test_the_default_repairs(self):
        # Sans réponse, on répare : c'est le geste qu'on allait faire.
        obj = self.upgrade(resets=[True, False])
        self.executer(obj)
        self.assertTrue(self.lst_reset)

    def test_a_successful_repair_replays_the_command(self):
        obj = self.upgrade(resets=[True, False])
        self.executer(obj)
        self.assertGreaterEqual(len(self.lst_run), 2)

    def test_a_repair_that_changed_nothing_does_NOT_replay(self):
        # Rejouer sans avoir rien changé donnerait le même échec.
        obj = self.upgrade(resets=[False])
        self.executer(obj)
        self.assertEqual(len(self.lst_run), 1)


class TestItAlwaysStops(Harness):
    """La propriété qui compte le plus : la boucle se termine."""

    def test_nothing_to_reset_does_not_loop_forever(self):
        # Une remise qui ne trouve rien fait passer le défaut à [c] : il
        # ne repropose pas la même remise.
        obj = self.upgrade(resets=[False, False, False, False, False])
        self.executer(obj)
        self.assertLessEqual(len(self.lst_reset), 2)

    def test_a_repair_that_never_helps_stops_after_three(self):
        obj = self.upgrade(resets=[True] * 20)
        self.executer(obj)
        self.assertEqual(len(self.lst_run), TodoUpgrade.MAX_ERROR_RETRY)

    def test_giving_up_says_so_out_loud(self):
        # S'arrêter en silence ferait croire que c'est réparé.
        obj = self.upgrade(resets=[True] * 20)
        text = self.executer(obj)
        self.assertIn("needs a developer", text)

    def test_the_loop_is_bounded_STRUCTURALLY(self):
        """Même si la bascule du défaut disparaissait un jour.

        Deux protections pour la même panne, et c'est délibéré : celle-ci
        ne dépend d'aucune logique métier. Une boucle infinie dans une
        migration lancée sans surveillance coûte une nuit, et la seule
        preuve qu'une boucle se termine est de compter ses tours.

        Hors mode automatique, et juste assez de « 2 » (regarder, qui
        repose la question) pour atteindre la borne : sans elle, la
        question suivante lit l'entrée fermée et lève MigrationStop au
        lieu de continuer. En mode automatique, l'entrée fermée prendrait
        les défauts et finirait la boucle sans la borne.
        """
        tours = TodoUpgrade.MAX_ERROR_TURNS
        obj = self.upgrade(lst_answer=["2"] * tours, resets=[], auto=False)
        self.executer(obj)
        self.assertEqual(len(chooses(self.events)), tours)
        self.assertEqual(len(self.lst_run), 1)

    def test_the_turn_bound_says_so(self):
        tours = TodoUpgrade.MAX_ERROR_TURNS
        obj = self.upgrade(lst_answer=["2"] * tours, resets=[], auto=False)
        text = self.executer(obj)
        self.assertIn("Too many turns", text)

    def test_the_bound_is_three(self):
        self.assertEqual(TodoUpgrade.MAX_ERROR_RETRY, 3)

    def test_ctrl_c_stops_the_migration_without_its_error_menu(self):
        # Un Ctrl+C n'est pas un échec à réparer : en mode auto, le défaut
        # rejouerait la commande qu'on vient d'arrêter.
        obj = self.upgrade(resets=[True] * 20)
        with patch.object(Execute, "interrupted", True):
            with self.assertRaises(KeyboardInterrupt):
                self.executer(obj)
        self.assertEqual(len(self.lst_run), 1)
        self.assertEqual(self.lst_reset, [])
        statuts = [e["status"] for e in obj.dct_progression["lst_event"]]
        self.assertEqual(statuts, [1])

    def test_a_command_that_succeeds_never_asks(self):
        obj = self.upgrade(echec=False)
        self.executer(obj)
        self.assertEqual(self.lst_reset, [])
        self.assertEqual(len(self.lst_run), 1)
        self.assertEqual(self.events, [])


class TestTheHumanKeepsTheWheel(Harness):
    def test_typing_one_replays_without_consuming_the_budget(self):
        # Le plafond borne le rejeu AUTOMATIQUE. Quelqu'un qui tape « 1 »
        # sait ce qu'il fait, et se voir refuser un quatrième essai serait
        # une surprise désagréable.
        obj = self.upgrade(lst_answer=["1", "1", "1", "1", ""])
        self.executer(obj)
        self.assertEqual(len(self.lst_run), 5)

    def test_typing_c_continues_without_repairing(self):
        obj = self.upgrade(lst_answer=["c"], auto=False)
        self.executer(obj)
        self.assertEqual(self.lst_reset, [])
        self.assertEqual(len(self.lst_run), 1)

    def test_a_typo_asks_again_and_runs_nothing(self):
        # « x », « n » ou « 7 » continuaient après l'échec, comme si
        # l'on avait choisi de ne rien réparer.
        for faute in ("x", "n", "7"):
            with self.subTest(faute=faute):
                obj = self.upgrade(lst_answer=[faute, "c"], auto=False)
                self.executer(obj)
                premiere, seconde = chooses(self.events)
                self.assertEqual(premiere, seconde)
                notices = [e["text"] for e in self.events if "level" in e]
                self.assertEqual(notices, [f"Invalid choice: {faute}"])
                self.assertEqual(self.lst_reset, [])
                self.assertEqual(len(self.lst_run), 1)

    def test_zero_and_ctrl_d_stop_the_migration(self):
        for reponse in ("0", EOFError()):
            with self.subTest(reponse=reponse):
                obj = self.upgrade(lst_answer=[reponse], auto=False)
                with self.assertRaises(MigrationStop):
                    self.executer(obj)
                self.assertEqual(self.lst_reset, [])
                self.assertEqual(len(self.lst_run), 1)
                # L'échec est inscrit AVANT la question : un arrêt le garde.
                statuts = [
                    e["status"] for e in obj.dct_progression["lst_event"]
                ]
                self.assertEqual(statuts, [1])

    def test_without_a_database_the_default_is_to_continue(self):
        # Les entrées des copies COW ne s'affichent pas : proposer la
        # remise viserait une base que la commande ne nomme pas.
        obj = self.upgrade()
        obj.database_from_command = lambda cmd: None
        self.executer(obj)
        self.assertEqual(self.lst_reset, [])
        self.assertEqual(len(self.lst_run), 1)


class TestTheQuestion(unittest.TestCase):
    """Ce que le menu demande, et ce que chaque réponse lance."""

    def test_with_a_database_it_offers_the_repairs(self):
        menu = error_menu(["c"])
        (asked,) = chooses(menu.events)
        self.assertEqual(asked["prompt"], "💬 Error detected: what to do?")
        self.assertEqual(
            [o["key"] for o in asked["options"]],
            ["1", "2", "3", "4", "5", "c", "0"],
        )
        self.assertEqual(asked["options"][1]["label"][-5:], " (db)")
        self.assertEqual(asked["default"], "3")
        self.assertEqual(
            asked["options"][5]["label"], "Continue without repairing"
        )
        self.assertNotIn("timeout_s", asked)
        self.assertEqual(menu.result, ("", False))

    def test_without_a_database_it_offers_redo_and_continue(self):
        menu = error_menu([""], database="")
        (asked,) = chooses(menu.events)
        self.assertEqual([o["key"] for o in asked["options"]], ["1", "c", "0"])
        self.assertEqual(asked["default"], "c")
        self.assertEqual(menu.result, ("", False))
        self.assertEqual(menu.acts, [])

    def test_enter_with_a_database_opens_the_list_of_copies(self):
        menu = error_menu(["", "c"])
        self.assertEqual(menu.acts, [("prompt_reset_stale_cow_views", "db")])

    def test_a_repair_that_changed_nothing_makes_continue_the_default(self):
        menu = error_menu(["3", ""])
        premiere, seconde = chooses(menu.events)
        self.assertEqual((premiere["default"], seconde["default"]), ("3", "c"))
        self.assertEqual(menu.result, ("", False))

    def test_a_repair_that_worked_replays(self):
        for reponse, action in (
            ("3", "prompt_reset_stale_cow_views"),
            ("5", "prompt_fix_view_type"),
        ):
            with self.subTest(action=action):
                menu = error_menu([reponse], **{action: True})
                self.assertEqual(menu.result, ("1", True))
                self.assertEqual(menu.acts, [(action, "db")])

    def test_one_replays_without_a_repair(self):
        menu = error_menu(["1"])
        self.assertEqual(menu.result, ("1", False))
        self.assertEqual(menu.acts, [])

    def test_looking_asks_the_same_question_again(self):
        menu = error_menu(["2", "4", "c"])
        premiere, seconde, troisieme = chooses(menu.events)
        self.assertEqual(premiere, seconde)
        self.assertEqual(seconde, troisieme)
        self.assertEqual(
            [nom for nom, *_ in menu.acts],
            ["check_stale_cow_views", "run_on_terminal"],
        )

    def test_zero_and_ctrl_d_stop(self):
        for reponse in ("0", EOFError()):
            with self.subTest(reponse=reponse):
                menu = error_menu([reponse])
                self.assertIs(menu.result, MigrationStop)
                self.assertEqual(menu.acts, [])

    def test_a_closed_input_stops_without_looping(self):
        with closed_after(1):
            menu = error_menu([])
        self.assertIs(menu.result, MigrationStop)

    def test_the_turns_are_bounded(self):
        menu = error_menu(["2"] * TodoUpgrade.MAX_ERROR_TURNS)
        self.assertEqual(
            len(chooses(menu.events)), TodoUpgrade.MAX_ERROR_TURNS
        )
        self.assertIn("Too many turns", menu.text)
        self.assertEqual(menu.result, ("", False))

    def test_the_theme_entry_is_six_only_with_a_theme(self):
        menu = error_menu(["6"], themes=[THEME])
        (asked,) = chooses(menu.events)
        self.assertEqual(
            [o["key"] for o in asked["options"]],
            ["1", "2", "3", "4", "5", "6", "c", "0"],
        )
        self.assertTrue(asked["options"][5]["label"].endswith(f" : {THEME}"))
        self.assertEqual(menu.result, ("1", True))
        # Sans thème, « 6 » est une faute : la question revient.
        menu = error_menu(["6", "c"])
        self.assertEqual(len(chooses(menu.events)), 2)
        self.assertEqual(menu.acts, [])

    def test_the_theme_is_detected_once(self):
        # La boucle peut tourner huit fois ; la détection lit un journal
        # et interroge la base.
        menu = error_menu(["2", "2", "c"], themes=[THEME])
        self.assertEqual(menu.detected, 1)

    def test_a_choice_without_its_repair_is_refused(self):
        # Une option du menu sans sa branche lèverait au lieu de se lire
        # comme une réparation, qui relancerait la commande ; sans thème
        # nommé, « theme » ne répare rien.
        obj = TodoUpgrade.__new__(TodoUpgrade)
        acts = []
        obj.run_captured = acts.append
        for choice in ("redo", "c", "drift", "browse", "forged_choice"):
            with self.subTest(choice=choice):
                with self.assertRaises(ValueError):
                    obj._repair_after_error(choice, "db", [THEME])
        self.assertFalse(obj._repair_after_error("theme", "db", []))
        self.assertEqual(acts, [])


class TestInAutoMode(unittest.TestCase):
    """À rebours, l'échéance — comme Ctrl+D et l'annulation de la page —
    prend le défaut : avec une base, la liste des copies s'ouvre, n'en
    remet aucune, puis le menu continue après l'échec."""

    def test_the_deadline_resets_no_copy_then_continues(self):
        with closed_after(3):
            menu = error_menu([], auto=True, keys=["web.layout"])
        menu_erreur, liste, encore = chooses(menu.events)
        self.assertEqual(menu_erreur["timeout_s"], TodoUpgrade.AUTO_DELAY)
        self.assertTrue(liste["multi"])
        self.assertEqual(liste["timeout_s"], TodoUpgrade.AUTO_DELAY)
        self.assertEqual(encore["default"], "c")
        self.assertEqual(menu.acts, [])
        self.assertEqual(menu.result, ("", False))

    def test_a_cancelled_countdown_resets_no_copy(self):
        menu = error_menu(["", "", ""], auto=True, keys=["web.layout"])
        self.assertEqual(menu.acts, [])
        self.assertEqual(menu.result, ("", False))


class TestTheResetReportsWhatItDid(unittest.TestCase):
    """Sans verdict, on ne peut pas décider de rejouer."""

    def reset(self, answers, keys=("web.layout",), status=0):
        """Ce que rend `prompt_reset_stale_cow_views("db")` après
        `answers`, que le port scripté doit toutes lire."""
        from script.todo import ui
        from script.todo.ui.port import ScriptedPort

        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.dct_progression = {}
        obj.write_config = lambda: None
        obj.stale_cow_keys = lambda db: list(keys)
        obj.run_captured = lambda cmd: status
        with (
            redirect_stdout(io.StringIO()),
            ui.bind(ScriptedPort(list(answers))) as port,
        ):
            rendu = obj.prompt_reset_stale_cow_views("db")
        self.assertEqual(port.answers, [])
        return rendu

    def test_nothing_drifted_is_False(self):
        self.assertFalse(self.reset([], keys=[]))

    def test_choosing_none_is_False(self):
        for reponse in ("", "0", EOFError()):
            with self.subTest(reponse=reponse):
                self.assertFalse(self.reset([reponse]))

    def test_a_reset_that_ran_is_True(self):
        self.assertTrue(self.reset(["tout"]))

    def test_a_reset_that_FAILED_is_False(self):
        # Rejouer derrière une réinitialisation qui a échoué, c'est brûler
        # une tentative sur un état inchangé.
        self.assertFalse(self.reset(["1"], status=2))


if __name__ == "__main__":
    unittest.main()
