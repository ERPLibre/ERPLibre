#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le sous-menu Surveillance en arrière-plan : l'entrée [14] du menu
Système, l'état lu de system_watch_service, et les quatre actions
(installer ou régénérer, régler, tester maintenant, désinstaller).

Aucune commande ne se lance : system_watch_service.etat et choisir_python
sont remplacés, execute.exec_command_live est un Mock, et subprocess.run
est interdit sauf là où un test l'attend (la passe à blanc de « Tester
maintenant »). Les chemins des unités, de la copie et des réglages sont
sous un dossier temporaire.
"""

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import (  # noqa: E402
    system_aide,
    system_plan_menu,
    system_watch,
    todo_i18n,
)
from script.todo import system_watch_copie as swc  # noqa: E402
from script.todo import system_watch_menu as swm  # noqa: E402
from script.todo import system_watch_service as sws  # noqa: E402

_PILE = contextlib.ExitStack()

PYTHON = "/usr/bin/python3"


def setUpModule():
    global _PILE
    with contextlib.ExitStack() as pile:
        pile.callback(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "fr"
        _PILE = pile.pop_all()


def tearDownModule():
    _PILE.close()


def environnement(racine):
    return {
        "HOME": racine,
        "XDG_DATA_HOME": os.path.join(racine, "data"),
        "XDG_CONFIG_HOME": os.path.join(racine, "config"),
        "XDG_STATE_HOME": os.path.join(racine, "state"),
    }


def etat_watch(racine, **autres):
    """Un état de system_watch_service.etat, ses chemins sous `racine`."""
    etat = {
        "chemins": sws.chemins(environnement(racine)),
        "service_present": False,
        "timer_present": False,
        "actif": False,
        "dernier": {"fin": None, "code": None, "resultat": None},
        "copie_presente": False,
        "copie_perimee": None,
        "exec_start": None,
        "python": None,
        "python_present": None,
        "linger": True,
        "systemd_utilisateur": True,
        "nix": False,
        "alertes": [],
    }
    etat.update(autres)
    return etat


def installe(racine, **autres):
    c = sws.chemins(environnement(racine))
    valeurs = {
        "service_present": True,
        "timer_present": True,
        "actif": True,
        "dernier": {
            "fin": "Sun 2026-03-01 10:00:00 UTC",
            "code": 0,
            "resultat": "success",
            "duree_s": 0.42,
        },
        "copie_presente": True,
        "copie_perimee": False,
        "exec_start": sws.exec_start(PYTHON, c["copie"]),
        "python": PYTHON,
        "python_present": True,
    }
    valeurs.update(autres)
    return etat_watch(racine, **valeurs)


class Banc(unittest.TestCase):
    """Un TODO sans __init__, un execute factice, print/input captés, et
    un état de la surveillance sous un dossier temporaire."""

    def setUp(self):
        from script.todo.todo import TODO

        self.TODO = TODO
        self.todo = TODO.__new__(TODO)
        self.todo.execute = mock.Mock()
        self.todo.execute.exec_command_live.return_value = 0
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.racine = self.tmp.name
        self.vus = []
        self.run = mock.Mock(side_effect=AssertionError("subprocess.run inattendu"))
        for patch in (
            mock.patch(
                "builtins.print",
                side_effect=lambda *a, **k: self.vus.append(" ".join(map(str, a))),
            ),
            mock.patch("subprocess.run", self.run),
            mock.patch("subprocess.Popen", side_effect=AssertionError),
            mock.patch("script.todo.todo_telemetry.record", return_value=None),
            mock.patch.dict(os.environ, environnement(self.racine)),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.etat = self.patcher(sws, "etat", return_value=etat_watch(self.racine))
        self.python = self.patcher(sws, "choisir_python", return_value=PYTHON)
        self.generer = self.patcher(swc, "generer", return_value="# copie de test\n")

    def patcher(self, cible, nom, **kw):
        p = mock.patch.object(cible, nom, **kw)
        objet = p.start()
        self.addCleanup(p.stop)
        return objet

    def lancer(self, methode, reponses, *args, **kw):
        with mock.patch("builtins.input", side_effect=list(reponses)):
            return getattr(self.todo, methode)(*args, **kw)

    def lances(self):
        return [c.args[0] for c in self.todo.execute.exec_command_live.call_args_list]

    def texte(self):
        return "\n".join(self.vus)

    def chemins(self):
        return sws.chemins(environnement(self.racine))


class TestLaNavigation(Banc):
    def test_entry_14_opens_the_watch(self):
        with (
            mock.patch.object(self.TODO, "_system_watch") as watch,
            mock.patch("click.prompt", side_effect=["14", "0"]),
        ):
            self.todo.prompt_execute_system()
        watch.assert_called_once_with()

    def test_the_watch_follows_journals_and_the_cheat_sheet_moves_to_15(
        self,
    ):
        with mock.patch("click.prompt", side_effect=["0"]) as invite:
            self.todo.prompt_execute_system()
        texte = invite.call_args.args[0]
        self.assertIn("[13] 📜 Journaux", texte)
        self.assertIn("[14] 🛎 Surveillance en arrière-plan", texte)
        self.assertIn("[15] 📋", texte)
        self.assertLess(texte.index("[13] "), texte.index("[14] "))
        self.assertLess(texte.index("[14] "), texte.index("[15] "))
        # [16] est l'audit de performance, ajouté après l'aide-mémoire.
        self.assertLess(texte.index("[15] "), texte.index("[16] "))
        self.assertNotIn("[17] ", texte)

    def test_entry_15_prints_the_cheat_sheet_with_the_watch_commands(self):
        with mock.patch("click.prompt", side_effect=["15", "0"]):
            self.todo.prompt_execute_system()
        texte = self.texte()
        self.assertIn(todo_i18n.t("Cheat sheet: background watch"), texte)
        self.assertIn("systemctl --user status erplibre-system-watch.timer", texte)

    def test_each_submenu_entry_calls_its_action(self):
        attendus = {
            "1": "_system_watch_etat",
            "2": "_system_watch_installer",
            "3": "_system_watch_regler",
            "4": "_system_watch_tester",
            "5": "_system_watch_desinstaller",
        }
        for touche, methode in attendus.items():
            with (
                self.subTest(touche=touche),
                mock.patch.object(self.TODO, methode) as action,
                mock.patch("click.prompt", side_effect=[touche, "0"]),
            ):
                self.todo._system_watch()
            action.assert_called_once_with()

    def test_the_breadcrumb_names_the_watch(self):
        with mock.patch("click.prompt", side_effect=["0"]) as invite:
            self.todo._system_watch()
        self.assertIn("Background watch", invite.call_args.args[0])
        self.assertIn("[5] ", invite.call_args.args[0])
        self.assertNotIn("[6] ", invite.call_args.args[0])

    def test_an_unknown_entry_is_refused(self):
        with mock.patch("click.prompt", side_effect=["9", "0"]):
            self.todo._system_watch()
        self.assertIn(todo_i18n.t("Command not found !"), self.texte())


class TestLEtat(Banc):
    def lignes(self, etat, candidat=PYTHON):
        return "\n".join(swm.lignes_etat(etat, candidat))

    def test_installed_and_active_with_its_last_pass(self):
        texte = self.lignes(installe(self.racine))
        self.assertIn(todo_i18n.t("Installed, and its timer is active."), texte)
        self.assertIn("Sun 2026-03-01 10:00:00 UTC", texte)
        self.assertIn("0 (success), durée 0.4 s", texte)
        self.assertIn(todo_i18n.t("Copy: up to date."), texte)
        self.assertIn(PYTHON, texte)

    def test_not_installed_names_the_interpreter_install_would_use(self):
        texte = self.lignes(etat_watch(self.racine))
        self.assertIn(todo_i18n.t("Not installed."), texte)
        self.assertIn(PYTHON, texte)
        self.assertNotIn("success", texte)

    def test_not_installed_without_python_says_it_cannot_be_installed(self):
        texte = self.lignes(etat_watch(self.racine), candidat=None)
        self.assertIn(
            todo_i18n.t(
                "No system Python 3.8 or newer outside $HOME, a venv or a version manager: the watch cannot be installed."
            ),
            texte,
        )

    def test_a_stale_copy_and_a_missing_interpreter_are_flagged(self):
        texte = self.lignes(
            installe(self.racine, copie_perimee=True, python_present=False)
        )
        self.assertIn(
            todo_i18n.t(
                "Copy: out of date (code or language changed), Install or regenerate updates it."
            ),
            texte,
        )
        self.assertIn(
            todo_i18n.t("Interpreter missing: {python}").format(python=PYTHON),
            texte,
        )

    def test_inactive_timer_and_partial_install(self):
        self.assertIn(
            todo_i18n.t("Installed, but its timer is not active."),
            self.lignes(installe(self.racine, actif=False)),
        )
        self.assertIn(
            todo_i18n.t("Partly installed: regenerate or uninstall it."),
            self.lignes(installe(self.racine, timer_present=False)),
        )
        self.assertIn(
            todo_i18n.t("Partly installed: regenerate or uninstall it."),
            self.lignes(installe(self.racine, service_present=False)),
        )

    def test_a_copy_alone_is_not_installed(self):
        texte = self.lignes(
            etat_watch(self.racine, copie_presente=True, copie_perimee=True)
        )
        self.assertIn(todo_i18n.t("Not installed."), texte)

    def test_an_unknown_duration_is_a_question_mark(self):
        etat = installe(self.racine)
        etat["dernier"] = dict(etat["dernier"], duree_s=None)
        self.assertIn("0 (success), durée ? s", self.lignes(etat))

    def test_never_run_and_unanswered_last_pass(self):
        self.assertIn(
            todo_i18n.t("Last pass: none yet."),
            self.lignes(installe(self.racine, dernier={"fin": None})),
        )
        self.assertIn(
            todo_i18n.t("Last pass: systemctl does not answer."),
            self.lignes(installe(self.racine, dernier=None)),
        )

    def test_linger_off_and_no_user_systemd_warn(self):
        texte = self.lignes(
            etat_watch(self.racine, linger=False, systemd_utilisateur=False)
        )
        self.assertIn(
            todo_i18n.t(
                "Linger is off: the timer runs only while a session of this account is open."
            ),
            texte,
        )
        self.assertIn(
            todo_i18n.t(
                "No systemd user manager answers here (WSL, container, no user session): the watch cannot run."
            ),
            texte,
        )

    def test_the_last_alerts_are_dated_and_made_printable(self):
        etat = installe(
            self.racine,
            alertes=[
                {"temps_us": 1_772_359_200_000_000, "message": "a\x1b[2Jb"},
                {"temps_us": None, "message": "c"},
            ],
        )
        texte = self.lignes(etat)
        self.assertIn("a?[2Jb", texte)
        self.assertNotIn("\x1b", texte)
        self.assertIn("? c", texte)

    def test_no_alert_has_its_sentence(self):
        self.assertIn(
            todo_i18n.t("No line of the watch in the journal."),
            self.lignes(installe(self.racine)),
        )

    def test_the_equivalent_commands_are_shown(self):
        self.assertIn(
            "journalctl --user -t erplibre-system-watch -n 10",
            self.lignes(installe(self.racine)),
        )

    def test_the_action_reads_the_state_and_probes_python_only_if_needed(
        self,
    ):
        self.etat.return_value = installe(self.racine)
        self.lancer("_system_watch_etat", [])
        self.python.assert_not_called()
        self.etat.return_value = etat_watch(self.racine)
        self.lancer("_system_watch_etat", [])
        self.python.assert_called_once_with()
        self.assertIn(todo_i18n.t("Not installed."), self.texte())


class TestInstaller(Banc):
    def test_install_runs_the_dry_run_then_enables_the_timer(self):
        self.lancer("_system_watch_installer", ["o"])
        lances = self.lances()
        c = self.chemins()
        self.assertEqual(len(lances), 6)
        self.assertIn("--once --dry-run", lances[0])
        self.assertTrue(lances[0].startswith(PYTHON + " -I "))
        self.assertIn(c["service"], lances[2])
        self.assertEqual(
            lances[-1],
            "systemctl --user enable --now erplibre-system-watch.timer",
        )
        self.assertIn(todo_i18n.t("Will execute:"), self.texte())

    def test_an_installed_watch_is_regenerated_and_restarted(self):
        self.etat.return_value = installe(self.racine)
        self.lancer("_system_watch_installer", ["o"])
        self.assertEqual(
            self.lances()[-1],
            "systemctl --user try-restart erplibre-system-watch.timer",
        )
        self.assertIn("ExecStart", self.texte())

    def test_without_a_timer_unit_install_enables_it(self):
        # La régénération laisse l'activation du minuteur à l'utilisateur ;
        # sans unité minuteur, il n'y a pas d'activation à garder.
        self.etat.return_value = installe(self.racine, timer_present=False)
        self.lancer("_system_watch_installer", ["o"])
        self.assertEqual(
            self.lances()[-1],
            "systemctl --user enable --now erplibre-system-watch.timer",
        )
        self.etat.return_value = installe(self.racine, service_present=False)
        self.lancer("_system_watch_installer", ["o"])
        self.assertEqual(
            self.lances()[-1],
            "systemctl --user try-restart erplibre-system-watch.timer",
        )

    def test_the_copy_is_generated_in_the_language_of_todo(self):
        self.lancer("_system_watch_installer", ["n"])
        self.assertEqual(self.generer.call_args.args[1], "fr")
        todo_i18n._current_lang = "en"
        try:
            self.lancer("_system_watch_installer", ["n"])
        finally:
            todo_i18n._current_lang = "fr"
        self.assertEqual(self.generer.call_args.args[1], "en")

    def test_files_and_commands_are_shown_before_the_question(self):
        vus_a_la_question = []

        def repondre(_invite):
            vus_a_la_question.append("\n".join(self.vus))
            return "n"

        with mock.patch("builtins.input", side_effect=repondre):
            self.todo._system_watch_installer()
        avant = vus_a_la_question[0]
        self.assertIn("# copie de test", avant)
        self.assertIn("OnUnitInactiveSec=60s", avant)
        self.assertIn("enable --now", avant)
        self.todo.execute.exec_command_live.assert_not_called()

    def test_a_generated_copy_is_summarized_and_warnings_repeated(self):
        # Une vraie copie dépasse mille lignes : elle ne s'affiche que par
        # son sha256, et la mise en garde reste visible à la question.
        self.generer.return_value = "".join(f"# ligne {i}\n" for i in range(100))
        self.etat.return_value = etat_watch(self.racine, linger=False)
        vus = []

        def repondre(_invite):
            vus.append(list(self.vus))
            return "n"

        with mock.patch("builtins.input", side_effect=repondre):
            self.todo._system_watch_installer()
        avant = "\n".join(vus[0])
        self.assertNotIn("# ligne 99", avant)
        self.assertIn("100 lignes", avant)
        # Les unités, petites, restent affichées.
        self.assertIn("OnUnitInactiveSec=60s", avant)
        self.assertIn(
            todo_i18n.t(
                "Linger is off: the timer runs only while a session of this account is open."
            ),
            vus[0][-1],
        )

    def test_no_means_nothing_runs(self):
        self.lancer("_system_watch_installer", ["n"])
        self.todo.execute.exec_command_live.assert_not_called()
        self.lancer("_system_watch_installer", [EOFError])
        self.todo.execute.exec_command_live.assert_not_called()

    def test_refused_without_python(self):
        self.python.return_value = None
        self.lancer("_system_watch_installer", [])
        self.todo.execute.exec_command_live.assert_not_called()
        self.assertIn(
            todo_i18n.t(
                "No system Python 3.8 or newer outside $HOME, a venv or a version manager: the watch cannot be installed."
            ),
            self.texte(),
        )

    def test_refused_without_user_systemd(self):
        self.etat.return_value = etat_watch(self.racine, systemd_utilisateur=False)
        self.lancer("_system_watch_installer", [])
        self.todo.execute.exec_command_live.assert_not_called()

    def test_a_failed_dry_run_stops_the_plan_and_writes_no_unit(self):
        self.todo.execute.exec_command_live.return_value = 1
        self.lancer("_system_watch_installer", ["o"])
        lances = self.lances()
        self.assertEqual(len(lances), 1)
        self.assertIn("--dry-run", lances[0])
        c = self.chemins()
        for cle in ("service", "timer", "copie"):
            self.assertFalse(os.path.exists(c[cle]), cle)
        self.assertIn(todo_i18n.t("Not run:"), self.texte())

    def test_nixos_writes_the_copy_then_shows_the_snippet(self):
        self.etat.return_value = etat_watch(self.racine, nix=True)
        self.assertTrue(self.lancer("_system_watch_installer", ["o"]))
        lances = self.lances()
        c = self.chemins()
        self.assertEqual(len(lances), 2)
        self.assertIn("--once --dry-run", lances[0])
        self.assertTrue(lances[1].startswith("install -D -m 0755 "))
        self.assertTrue(lances[1].endswith(c["copie"]))
        texte = self.texte()
        # L'extrait vient après le plan qui a écrit la copie.
        self.assertIn("systemd.user.services", texte)
        self.assertLess(
            texte.index(todo_i18n.t("Done.")),
            texte.index("systemd.user.services"),
        )
        self.assertIn(
            todo_i18n.t(
                "NixOS is configured declaratively: add this to /etc/nixos/configuration.nix, then rebuild."
            ),
            texte,
        )

    def test_nixos_no_writes_nothing_and_shows_no_snippet(self):
        self.etat.return_value = etat_watch(self.racine, nix=True)
        self.assertFalse(self.lancer("_system_watch_installer", ["n"]))
        self.todo.execute.exec_command_live.assert_not_called()
        self.assertNotIn("systemd.user.services", self.texte())

    def test_linger_off_is_a_warning_of_the_plan(self):
        self.etat.return_value = etat_watch(self.racine, linger=False)
        self.lancer("_system_watch_installer", ["n"])
        self.assertIn(
            todo_i18n.t(
                "Linger is off: the timer runs only while a session of this account is open."
            ),
            self.texte(),
        )

    def test_install_and_uninstall_go_through_appliquer(self):
        appliquer = self.patcher(system_plan_menu, "appliquer", return_value=True)
        self.lancer("_system_watch_installer", [])
        res = appliquer.call_args.args[1]
        self.assertIs(appliquer.call_args.args[0], self.todo)
        self.assertEqual(res["plan"][-1][-2:], ["--now", sws.TIMER])
        self.assertIs(appliquer.call_args.args[2], swm.RAISONS_WATCH)
        self.etat.return_value = installe(self.racine)
        self.lancer("_system_watch_desinstaller", ["n"])
        res = appliquer.call_args.args[1]
        self.assertEqual(
            res["plan"][0][:4], ["systemctl", "--user", "disable", "--now"]
        )
        self.assertEqual(appliquer.call_count, 2)


class TestVersion(unittest.TestCase):
    def test_the_version_comes_from_package_json(self):
        with tempfile.TemporaryDirectory() as racine:
            with open(os.path.join(racine, "package.json"), "w") as fh:
                json.dump({"version": "9.9.9"}, fh)
            self.assertEqual(swm.version_erplibre(racine), "9.9.9")

    def test_an_unreadable_version_is_a_question_mark(self):
        with tempfile.TemporaryDirectory() as racine:
            self.assertEqual(swm.version_erplibre(racine), "?")
            with open(os.path.join(racine, "package.json"), "w") as fh:
                fh.write("[")
            self.assertEqual(swm.version_erplibre(racine), "?")


class TestLesPaliers(unittest.TestCase):
    def test_three_increasing_tiers_from_50_to_99(self):
        self.assertEqual(swm.lire_paliers("80 90 95"), [80, 90, 95])
        self.assertEqual(swm.lire_paliers(" 50, 70,99 "), [50, 70, 99])

    def test_invalid_tiers(self):
        for saisie in (
            "",
            "80 90",
            "80 90 95 97",
            "90 80 95",
            "80 80 95",
            "49 80 90",
            "80 90 100",
            "80 90 x",
            "80 90 9²",
            "-80 90 95",
        ):
            with self.subTest(saisie=saisie):
                self.assertIsNone(swm.lire_paliers(saisie))


class TestRegler(Banc):
    def reglages(self):
        with open(self.chemins()["reglages"], encoding="utf-8") as fh:
            return json.load(fh)

    def test_valid_answers_are_written_after_a_yes(self):
        self.lancer(
            "_system_watch_regler",
            ["2 4", "70 85 95", "35", "alertes@exemple.invalid", "o"],
        )
        lu = self.reglages()
        self.assertEqual(lu["paliers"], [70, 85, 95])
        self.assertEqual(lu["seuil_io"], 35)
        self.assertFalse(lu["crash"])
        self.assertFalse(lu["io"])
        self.assertTrue(lu["fd"])
        self.assertTrue(lu["oom"])
        self.assertEqual(lu["courriel"], "alertes@exemple.invalid")
        self.assertEqual(os.stat(self.chemins()["reglages"]).st_mode & 0o777, 0o600)

    def test_enter_keeps_the_current_settings_and_writes_nothing(self):
        self.lancer("_system_watch_regler", ["", "", "", ""])
        self.assertFalse(os.path.exists(self.chemins()["reglages"]))
        self.assertIn(todo_i18n.t("Nothing to do."), self.texte())

    def test_the_current_settings_are_the_defaults_of_each_question(self):
        system_watch.ecrire_json_atomique(
            self.chemins()["reglages"],
            dict(
                system_watch.REGLAGES_DEFAUT,
                paliers=[60, 70, 80],
                seuil_io=40.0,
                courriel="alertes@exemple.invalid",
            ),
        )
        self.lancer("_system_watch_regler", ["1", "", "", "-", "o"])
        lu = self.reglages()
        self.assertFalse(lu["fd"])
        self.assertEqual(lu["paliers"], [60, 70, 80])
        self.assertEqual(lu["seuil_io"], 40.0)
        self.assertEqual(lu["courriel"], "")

    def test_no_at_the_confirmation_writes_nothing(self):
        self.lancer("_system_watch_regler", ["1", "", "", "", "n"])
        self.assertFalse(os.path.exists(self.chemins()["reglages"]))

    def test_invalid_settings_write_nothing(self):
        ecrire = self.patcher(sws, "ecrire_reglages")
        for reponses in (
            ["5"],
            ["x"],
            ["1 1x"],
            ["", "80 90"],
            ["", "95 90 80"],
            ["", "40 80 90"],
            ["", "80 90 100"],
            ["", "", "0"],
            ["", "", "101"],
            ["", "", "2.5"],
            ["", "", "", "pas une adresse"],
            ["", "", "", "a@b.c, d@e.f"],
            [EOFError],
            ["", KeyboardInterrupt],
            ["", "", EOFError],
            ["", "", "", EOFError],
            ["1", "", "", "", EOFError],
        ):
            with self.subTest(reponses=reponses):
                self.lancer("_system_watch_regler", reponses)
        ecrire.assert_not_called()
        self.assertFalse(os.path.exists(self.chemins()["reglages"]))

    def test_a_write_error_is_shown(self):
        self.patcher(sws, "ecrire_reglages", side_effect=OSError(28, "No space"))
        self.lancer("_system_watch_regler", ["1", "", "", "", "o"])
        self.assertIn("No space", self.texte())


class TestTester(Banc):
    def test_the_installed_copy_runs_once_verbose_dry_run(self):
        self.etat.return_value = installe(self.racine)
        self.run.side_effect = None
        self.run.return_value = subprocess.CompletedProcess(
            [], 0, stdout="Surveillance : 12 processus\n", stderr="x\x07\n"
        )
        self.lancer("_system_watch_tester", ["o"])
        argv = self.run.call_args.args[0]
        self.assertEqual(
            argv,
            [
                PYTHON,
                "-I",
                self.chemins()["copie"],
                "--once",
                "--verbose",
                "--dry-run",
            ],
        )
        self.assertIn("timeout", self.run.call_args.kwargs)
        texte = self.texte()
        self.assertIn(todo_i18n.t("Will execute:"), texte)
        self.assertIn("Surveillance : 12 processus", texte)
        self.assertIn("x?", texte)
        self.assertNotIn("\x07", texte)
        self.python.assert_not_called()

    def test_the_command_is_shown_before_the_question(self):
        self.etat.return_value = installe(self.racine)
        self.lancer("_system_watch_tester", ["n"])
        self.run.assert_not_called()
        self.assertIn("--once --verbose --dry-run", self.texte())

    def test_without_an_installed_copy_a_fresh_one_is_tested(self):
        vu = {}

        def run(argv, **kw):
            with open(argv[2], encoding="utf-8") as fh:
                vu["copie"] = fh.read()
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        self.run.side_effect = run
        self.lancer("_system_watch_tester", ["o"])
        self.assertEqual(vu["copie"], "# copie de test\n")
        self.assertEqual(self.run.call_args.args[0][0], PYTHON)
        self.assertFalse(os.path.exists(self.run.call_args.args[0][2]))

    def test_refused_without_python(self):
        self.python.return_value = None
        self.lancer("_system_watch_tester", [])
        self.run.assert_not_called()

    def test_a_missing_installed_interpreter_falls_back_to_the_probe(self):
        self.etat.return_value = installe(self.racine, python_present=False)
        self.python.return_value = None
        self.lancer("_system_watch_tester", [])
        self.run.assert_not_called()
        self.python.assert_called_once_with()

    def test_the_dry_pass_has_the_time_of_the_service(self):
        self.assertEqual(swm.DELAI_TEST, 60)
        self.assertIn("TimeoutStartSec=60s\n", sws.texte_service(PYTHON, "/srv/x.py"))

    def test_a_timeout_and_a_failure_are_reported(self):
        self.etat.return_value = installe(self.racine)
        self.run.side_effect = subprocess.TimeoutExpired(["p"], 30)
        self.lancer("_system_watch_tester", ["o"])
        self.assertIn(
            todo_i18n.t("The pass did not finish within {s} s.").format(
                s=swm.DELAI_TEST
            ),
            self.texte(),
        )
        self.run.side_effect = None
        self.run.return_value = subprocess.CompletedProcess(
            [], 3, stdout="", stderr="Traceback\n"
        )
        self.lancer("_system_watch_tester", ["o"])
        self.assertIn(todo_i18n.t("Exit code: {code}").format(code=3), self.texte())
        self.assertIn("Traceback", self.texte())


class TestDesinstaller(Banc):
    def test_the_state_and_settings_are_kept_by_default(self):
        self.etat.return_value = installe(self.racine)
        self.lancer("_system_watch_desinstaller", ["", "o"])
        lances = self.lances()
        c = self.chemins()
        self.assertEqual(
            lances[0],
            "systemctl --user disable --now erplibre-system-watch.timer",
        )
        self.assertFalse(any(c["reglages"] in cmd for cmd in lances))

    def test_yes_erases_the_state_and_settings_too(self):
        self.etat.return_value = installe(self.racine)
        self.lancer("_system_watch_desinstaller", ["o", "o"])
        c = self.chemins()
        self.assertTrue(
            any(c["reglages"] in cmd and c["etat"] in cmd for cmd in self.lances())
        )

    def test_an_interrupted_question_or_a_no_runs_nothing(self):
        self.etat.return_value = installe(self.racine)
        self.lancer("_system_watch_desinstaller", [EOFError])
        self.lancer("_system_watch_desinstaller", [KeyboardInterrupt])
        self.lancer("_system_watch_desinstaller", ["n", "n"])
        self.todo.execute.exec_command_live.assert_not_called()

    def test_nothing_installed_asks_nothing(self):
        self.lancer("_system_watch_desinstaller", [])
        self.todo.execute.exec_command_live.assert_not_called()
        self.assertIn(todo_i18n.t("The watch is not installed."), self.texte())


class TestLesTraductions(unittest.TestCase):
    def test_every_code_has_its_sentence_in_both_languages(self):
        cles = list(swm.RAISONS_WATCH.values())
        cles += list(swm.ALERTES_WATCH.values())
        cles += [cle for _code, cle in swm.VERIFICATIONS]
        cles += list(system_aide.THEMES)
        for cle in cles:
            self.assertIn(cle, todo_i18n.TRANSLATIONS, cle)
            self.assertTrue(todo_i18n.TRANSLATIONS[cle]["fr"], cle)
            self.assertTrue(todo_i18n.TRANSLATIONS[cle]["en"], cle)

    def test_the_plan_codes_are_all_translated(self):
        self.assertEqual(
            set(swm.RAISONS_WATCH),
            {"no-python", "no-user-systemd", "bad-path"},
        )
        self.assertEqual(set(swm.ALERTES_WATCH), {"no-linger", "replace"})


if __name__ == "__main__":
    unittest.main()
