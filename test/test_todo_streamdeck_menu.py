#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les actions du menu ERPLibre Home de TODO.

Chaque action se joue sur un TODO sans __init__, sous un HOME temporaire :
le lanceur est un double qui retient les commandes, les sondes muettes
rendent ce qu'on leur fixe, les réponses au clavier viennent d'une liste.
Aucune commande ne part.

Ce que ces tests gardent :

- les trois questions de l'installation Stream Deck deviennent des
  options, le programme et la relance toujours explicites, leurs défauts
  pris dans les réglages en place, la commande s'affiche une fois, par
  l'annonce du lanceur, et 0 n'installe rien ;
- une réponse hors liste est signalée et la question reposée ;
- service, autostart et programme disent quoi installer sans unité, et
  appellent systemctl --user sinon ; le programme change le réglage et ne
  redémarre l'unité que si elle tournait ;
- chaque désinstallation sait ce qu'elle retire, demande seulement
  confirmation, et son échec se dit comme tel ;
- chaque commande lancée s'affiche une seule fois : par l'annonce du
  lanceur, ou par la question de confirmation de la désinstallation, et
  jamais une seconde fois sous « Executed » ;
- Ctrl-C quitte le journal en direct, ou l'invite de sudo des extensions
  suggérées, sans quitter le menu ;
- l'extension se recharge par make, ses préférences par gnome-extensions ;
- les extensions GNOME suggérées s'affichent avant confirmation, et un
  « oui » lance une seule fois le bloc partagé avec les VM QEMU ;
- l'état affiche ce que rend erplibre_home_status, le diagnostic ce que
  rend erplibre_home_doctor ;
- chaque libellé a ses deux langues, les valeurs passées aux commandes
  restant celles de systemctl et des réglages ;
- l'entrée d'Exécution et le sous-menu présentent le Stream Deck comme un
  outil de bureau : seule la section Jeux, la dernière, parle de jeux.
"""

import contextlib
import io
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.argv = ["todo.py"]

from script.execute import execute  # noqa: E402
from script.execute.execute import Execute  # noqa: E402
from script.todo import streamdeck_menu, todo_i18n  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

UNITE = "erplibre-home-streamdeck.service"
INSTALLATEUR = "./script/install/install_erplibre_home.sh"


class ExecuteFactice:
    """Retient chaque commande ; rend (code, []) quand on lui demande code
    et lignes, comme exec_command_live, et `code` sinon."""

    def __init__(self, code=0):
        self.commandes = []
        self.options = []
        self.code = code

    def exec_command_live(self, cmd, **kwargs):
        self.commandes.append(cmd)
        self.options.append(kwargs)
        if kwargs.get("return_status_and_output"):
            return self.code, []
        return self.code


class ProcessusVide:
    """Un processus déjà fini, sans sortie, qui rend `code`."""

    def __init__(self, code):
        lecture, ecriture = os.pipe()
        os.close(ecriture)
        self.stdout = os.fdopen(lecture, "rb")
        self.returncode = code

    def wait(self):
        return self.returncode


class ExecuteBannieres(Execute):
    """Le vrai exec_command_live, bannières comprises, sur un Popen
    remplacé : la commande est retenue, aucun processus ne part. Compter
    la commande dans la sortie compte donc ce que le lanceur affiche
    réellement, en plus de ce que le menu affiche lui-même."""

    def __init__(self, code=0):
        with mock.patch("shutil.which", return_value=None):
            super().__init__()
        self.commandes = []
        self.code = code

    def exec_command_live(self, cmd, **kwargs):
        self.commandes.append(cmd)
        processus = []

        def popen(_commande, **_kw):
            processus.append(ProcessusVide(self.code))
            return processus[-1]

        try:
            with mock.patch.object(execute.subprocess, "Popen", popen):
                return super().exec_command_live(cmd, **kwargs)
        finally:
            for p in processus:
                p.stdout.close()


class ExecuteInterrompu(ExecuteFactice):
    """Retient la commande puis lève KeyboardInterrupt, comme un Ctrl-C
    pendant une commande en direct."""

    def exec_command_live(self, cmd, **kwargs):
        self.commandes.append(cmd)
        raise KeyboardInterrupt


class Menu(unittest.TestCase):
    def setUp(self):
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.home = Path(dossier.name)
        environ = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        environ.start()
        self.addCleanup(environ.stop)
        os.environ.pop("XDG_CONFIG_HOME", None)
        os.environ.pop("XDG_STATE_HOME", None)
        self.reglages = self.home / ".config/erplibre-home/streamdeck.conf"
        self.sondes = []
        self.reponses_sondes = {}

    def unite(self):
        fichier = self.home / ".config/systemd/user" / UNITE
        fichier.parent.mkdir(parents=True)
        fichier.write_text("[Unit]\n")

    def jouer(self, methode, reponses, execute=None):
        """Lance `methode` avec `reponses` au clavier et `execute` pour
        lanceur, un ExecuteFactice par défaut. Rend (commandes lancées,
        sortie, valeur rendue)."""
        todo = TODO.__new__(TODO)
        todo.execute = execute or ExecuteFactice()

        def sonde(argv):
            self.sondes.append(tuple(argv))
            return self.reponses_sondes.get(tuple(argv), (1, ""))

        todo._streamdeck_probe = sonde
        sortie = io.StringIO()
        with (
            contextlib.redirect_stdout(sortie),
            mock.patch("builtins.input", side_effect=list(reponses)),
        ):
            rendu = getattr(todo, methode)()
        return todo.execute.commandes, sortie.getvalue(), rendu


class LInstallationStreamDeck(Menu):
    def test_each_answer_becomes_an_option(self):
        """Trois questions, le programme, le démarrage automatique et la
        relance après un jeu : celle des outils facultatifs, l'installateur
        la pose lui-même, avec la commande du système. Une quatrième
        question épuiserait les réponses et lèverait StopIteration."""
        cas = (
            (("", "", ""), " --deck-program=tiler --restart-after-game"),
            (
                ("2", "y", "n"),
                " --deck-program=controller --autostart --no-restart-after-game",
            ),
            (
                ("3", "", ""),
                " --deck-program=none --restart-after-game",
            ),
            (
                ("1", "o", ""),
                " --deck-program=tiler --autostart --restart-after-game",
            ),
        )
        for reponses, options in cas:
            with self.subTest(reponses=reponses):
                commandes, sortie, rendu = self.jouer(
                    "_erplibre_home_streamdeck_install_local",
                    reponses,
                    ExecuteBannieres(),
                )
                commande = f"{INSTALLATEUR} --stream-deck{options}"
                self.assertEqual([commande], commandes)
                self.assertEqual(1, sortie.count(commande), sortie)
                self.assertNotIn("extras", commande)
                self.assertIs(rendu, False)

    def test_enter_keeps_the_settings_in_place(self):
        self.reglages.parent.mkdir(parents=True)
        self.reglages.write_text("DECK_PROGRAM=controller\nRESTART_AFTER_GAME=no\n")
        cas = (
            (
                ("", "", ""),
                " --deck-program=controller --no-restart-after-game",
            ),
            (
                ("1", "", "y"),
                " --deck-program=tiler --restart-after-game",
            ),
        )
        for reponses, options in cas:
            with self.subTest(reponses=reponses):
                commandes, sortie, _ = self.jouer(
                    "_erplibre_home_streamdeck_install_local", reponses
                )
                self.assertEqual([f"{INSTALLATEUR} --stream-deck{options}"], commandes)
                self.assertIn("[2] Controller *", sortie)

    def test_an_unknown_restart_value_has_no_default(self):
        """RESTART_AFTER_GAME vaut yes ou no à la lettre, comme pour la
        passation : une autre valeur se montre avec la question, sans
        défaut, et Entrée la repose jusqu'à une réponse explicite."""
        self.reglages.parent.mkdir(parents=True)
        self.reglages.write_text(
            "DECK_PROGRAM=tiler\nRESTART_AFTER_GAME=Yes\n"
        )
        for reponse, option in (
            ("n", "--no-restart-after-game"),
            ("y", "--restart-after-game"),
        ):
            with self.subTest(reponse=reponse):
                questions = []
                reponses = iter(("", "", "", "", reponse))

                def clavier(question=""):
                    questions.append(question)
                    return next(reponses)

                todo = TODO.__new__(TODO)
                with (
                    contextlib.redirect_stdout(io.StringIO()),
                    mock.patch("builtins.input", clavier),
                ):
                    options = todo._erplibre_home_streamdeck_options()
                self.assertEqual(
                    ["--deck-program=tiler", option], options, questions
                )
                relance = questions[2:]
                self.assertEqual(3, len(relance), questions)
                for question in relance:
                    self.assertIn("'Yes' (invalid)", question)
                    self.assertIn("(y/n)", question)

    def test_zero_installs_nothing(self):
        commandes, _sortie, rendu = self.jouer(
            "_erplibre_home_streamdeck_install_local", ("0",)
        )
        self.assertEqual([], commandes)
        self.assertIs(rendu, False)


class LeChoix(Menu):
    def test_an_answer_out_of_the_list_is_asked_again(self):
        self.unite()
        commandes, sortie, _ = self.jouer("_streamdeck_service", ("9", "x", "1"))
        self.assertEqual([f"systemctl --user start {UNITE}"], commandes)
        self.assertEqual(2, sortie.count("Invalid selection!"))


class LeService(Menu):
    def test_without_the_unit_it_names_the_install(self):
        for methode in (
            "_streamdeck_service",
            "_streamdeck_program",
            "_streamdeck_autostart",
        ):
            with self.subTest(methode=methode):
                commandes, sortie, _ = self.jouer(methode, ())
                self.assertEqual([], commandes)
                self.assertIn("make erplibre_home_streamdeck_install", sortie)

    def test_each_action_calls_systemctl_user(self):
        self.unite()
        attendus = {
            "1": f"systemctl --user start {UNITE}",
            "2": f"systemctl --user stop {UNITE}",
            "3": f"systemctl --user restart {UNITE}",
            "4": f"journalctl --user -u {UNITE} -f",
        }
        for reponse, commande in attendus.items():
            with self.subTest(reponse=reponse):
                commandes, _, _ = self.jouer("_streamdeck_service", (reponse,))
                self.assertEqual([commande], commandes)

    def test_systemctl_gets_the_user_bus_fallback(self):
        """Sous su ou sudo -u, systemctl --user reçoit les variables du bus
        que rend user_bus_env, comme l'installateur les pose."""
        self.unite()
        repli = {"XDG_RUNTIME_DIR": "/exemple/run"}
        execute = ExecuteFactice()
        with mock.patch.object(
            streamdeck_menu.service, "user_bus_env", return_value=repli
        ):
            commandes, _, _ = self.jouer("_streamdeck_service", ("3",), execute)
        self.assertEqual([f"systemctl --user restart {UNITE}"], commandes)
        self.assertEqual(repli, execute.options[0].get("new_env"))

    def test_ctrl_c_leaves_the_live_log_only(self):
        self.unite()
        execute = ExecuteInterrompu()
        commandes, _, rendu = self.jouer("_streamdeck_service", ("4",), execute)
        self.assertEqual([f"journalctl --user -u {UNITE} -f"], commandes)
        self.assertIsNone(rendu)

    def test_autostart_enables_or_disables(self):
        self.unite()
        self.reponses_sondes[("systemctl", "--user", "is-enabled", UNITE)] = (
            1,
            "disabled\n",
        )
        for reponse, verbe in (("1", "enable"), ("2", "disable")):
            with self.subTest(verbe=verbe):
                commandes, sortie, _ = self.jouer("_streamdeck_autostart", (reponse,))
                self.assertEqual([f"systemctl --user {verbe} {UNITE}"], commandes)
                self.assertIn("Autostart: disabled", sortie)


class LeProgramme(Menu):
    def test_it_rewrites_the_setting_and_restarts_an_active_unit(self):
        self.unite()
        self.reponses_sondes[("systemctl", "--user", "is-active", UNITE)] = (
            0,
            "active\n",
        )
        commandes, _, _ = self.jouer("_streamdeck_program", ("2",))
        self.assertEqual("DECK_PROGRAM=controller\n", self.reglages.read_text())
        self.assertEqual([f"systemctl --user restart {UNITE}"], commandes)

    def test_a_stopped_unit_stays_stopped(self):
        self.unite()
        commandes, _, _ = self.jouer("_streamdeck_program", ("3",))
        self.assertEqual("DECK_PROGRAM=none\n", self.reglages.read_text())
        self.assertEqual([], commandes)

    def test_the_same_program_changes_nothing(self):
        self.unite()
        self.reglages.parent.mkdir(parents=True)
        self.reglages.write_text("DECK_PROGRAM=tiler\n")
        commandes, sortie, _ = self.jouer("_streamdeck_program", ("",))
        self.assertEqual([], commandes)
        self.assertIn("Unchanged.", sortie)
        self.assertNotIn(("systemctl", "--user", "is-active", UNITE), self.sondes)

    def test_a_settings_file_outside_utf8_is_read_and_kept(self):
        """Un fichier de réglages qui n'est pas en UTF-8 montre son
        programme, comme le service le lit, et ses autres octets restent
        tels quels quand le programme change."""
        self.unite()
        self.reglages.parent.mkdir(parents=True)
        commentaire = "# réglé à la main\n".encode("latin-1")
        self.reglages.write_bytes(commentaire + b"DECK_PROGRAM=none\n")
        commandes, sortie, _ = self.jouer("_streamdeck_program", ("1",))
        self.assertIn("Deck program: No program", sortie)
        self.assertIn("Deck program: Tiler", sortie)
        self.assertNotIn("Unchanged.", sortie)
        self.assertEqual(
            commentaire + b"DECK_PROGRAM=tiler\n", self.reglages.read_bytes()
        )
        self.assertEqual([], commandes)

    def test_the_default_creates_no_settings_file(self):
        """Sans réglages, Entrée garde le défaut, que l'installateur et le
        service prennent déjà : aucun fichier ne se crée pour le redire."""
        self.unite()
        commandes, sortie, _ = self.jouer("_streamdeck_program", ("",))
        self.assertFalse(self.reglages.exists())
        self.assertFalse(self.reglages.parent.exists())
        self.assertEqual([], commandes)
        self.assertIn("Unchanged.", sortie)

    def test_an_invalid_value_is_shown_and_needs_an_explicit_choice(self):
        """Une valeur hors PROGRAMS se dit invalide ; aucune option ne
        porte l'étoile, et Entrée repose la question au lieu de remplacer
        la valeur en silence."""
        self.unite()
        self.reglages.parent.mkdir(parents=True)
        self.reglages.write_text("DECK_PROGRAM=exemple\n")
        _, sortie, _ = self.jouer("_streamdeck_program", ("", "0"))
        self.assertIn("Deck program: exemple (invalid)", sortie)
        self.assertNotIn("*", sortie)
        self.assertIn("Invalid selection!", sortie)
        self.assertEqual("DECK_PROGRAM=exemple\n", self.reglages.read_text())
        self.jouer("_streamdeck_program", ("", "2"))
        self.assertEqual("DECK_PROGRAM=controller\n", self.reglages.read_text())

    def test_an_invalid_value_needs_an_explicit_choice_to_install(self):
        self.reglages.parent.mkdir(parents=True)
        self.reglages.write_text("DECK_PROGRAM=exemple\n")
        commandes, sortie, _ = self.jouer(
            "_erplibre_home_streamdeck_install_local", ("", "3", "", "", "")
        )
        self.assertIn("Deck program: exemple (invalid)", sortie)
        self.assertNotIn("*", sortie)
        self.assertEqual(1, sortie.count("Invalid selection!"))
        self.assertEqual(
            [f"{INSTALLATEUR} --stream-deck --deck-program=none --restart-after-game"],
            commandes,
        )


# Les deux désinstallations : la méthode de l'entrée, les options de
# l'installateur qu'elle passe.
DESINSTALLATIONS = (
    ("_streamdeck_uninstall", "--uninstall --stream-deck"),
    ("_erplibre_home_uninstall_all", "--uninstall"),
)


class LaDesinstallation(Menu):
    def test_each_entry_runs_its_options_after_confirmation(self):
        for methode, options in DESINSTALLATIONS:
            with self.subTest(options=options):
                commandes, sortie, _ = self.jouer(methode, ("y",))
                self.assertEqual([f"{INSTALLATEUR} {options}"], commandes)
                self.assertIn("ERPLibre Home uninstalled.", sortie)

    def test_no_question_asks_what_to_uninstall(self):
        """Chaque entrée sait ce qu'elle retire : la seule question est la
        confirmation, et un « oui » suffit à lancer la commande."""
        for methode, _options in DESINSTALLATIONS:
            with self.subTest(methode=methode):
                commandes, sortie, _ = self.jouer(methode, ("y",))
                self.assertEqual(1, len(commandes))
                self.assertNotIn("[1]", sortie)

    def test_a_failed_uninstall_says_uninstall(self):
        _, sortie, _ = self.jouer(
            "_erplibre_home_uninstall_all", ("y",), ExecuteFactice(code=1)
        )
        self.assertIn(
            "❌ ERPLibre Home uninstall failed, see the output above.", sortie
        )
        self.assertNotIn("installation failed", sortie)

    def test_the_command_shows_once_in_the_question(self):
        """La question de confirmation porte la commande ; le lanceur ne
        la répète ni avant ni après."""
        for methode, options in DESINSTALLATIONS:
            with self.subTest(options=options):
                commande = f"{INSTALLATEUR} {options}"
                commandes, sortie, _ = self.jouer(methode, ("y",), ExecuteBannieres())
                self.assertEqual([commande], commandes)
                self.assertEqual(1, sortie.count(commande), sortie)
                self.assertIn(f"Will execute: {commande}\n", sortie)

    def test_no_confirmation_no_uninstall(self):
        for methode, _options in DESINSTALLATIONS:
            with self.subTest(methode=methode):
                commandes, _, _ = self.jouer(methode, ("",))
                self.assertEqual([], commandes)


class LesExtensionsSuggerees(Menu):
    """Le lot d'extensions GNOME du développeur, posé sur ce poste par le
    bloc shell de l'installation QEMU."""

    def jouer_avec(self, gestionnaires, reponse, execute=None):
        """Joue l'entrée, `gestionnaires` étant les seuls binaires que
        shutil.which trouve."""

        def which(nom):
            return f"/usr/bin/{nom}" if nom in gestionnaires else None

        with mock.patch.object(streamdeck_menu.shutil, "which", which):
            return self.jouer(
                "_erplibre_home_suggested_extensions", (reponse,), execute
            )

    def test_no_confirmation_runs_nothing(self):
        commandes, sortie, _ = self.jouer_avec({"dnf"}, "")
        self.assertEqual([], commandes)
        self.assertIn("gnome-extensions-app", sortie)

    def test_yes_runs_the_shared_block_once_after_sudo(self):
        commandes, _, _ = self.jouer_avec({"apt-get"}, "y")
        self.assertEqual(1, len(commandes))
        todo = TODO.__new__(TODO)
        self.assertIn(todo._qemu_gnome_ext_remote_cmd(), commandes[0])
        self.assertTrue(commandes[0].startswith("sudo -v && { "))

    def test_the_list_follows_the_shell_order(self):
        """apt-get passe avant dnf, comme dans le bloc shell : la liste
        affichée est celle qui s'installe."""
        _, sortie, _ = self.jouer_avec({"dnf", "apt-get"}, "")
        self.assertIn("(apt) :", sortie)
        self.assertIn("gnome-shell-extension-dashtodock", sortie)
        self.assertNotIn("(dnf)", sortie)
        for uuid in TODO._QEMU_GNOME_EXT_UUIDS:
            self.assertIn(uuid, sortie)
        self.assertIn("sudo asks for its password", sortie)

    def test_without_package_manager_no_sudo(self):
        commandes, sortie, _ = self.jouer_avec(set(), "y")
        self.assertEqual(1, len(commandes))
        self.assertFalse(commandes[0].startswith("sudo -v"))
        self.assertIn("site extensions only", sortie)
        self.assertNotIn("sudo asks", sortie)

    def test_a_refused_sudo_says_so(self):
        _, sortie, _ = self.jouer_avec({"apt-get"}, "y", ExecuteFactice(1))
        self.assertIn("sudo refused: nothing was installed.", sortie)

    def test_ctrl_c_at_the_sudo_prompt_stays_in_the_menu(self):
        """Ctrl-C à l'invite de mot de passe annule l'entrée sans quitter
        TODO ni annoncer un refus de sudo."""
        commandes, sortie, _ = self.jouer_avec({"apt-get"}, "y", ExecuteInterrompu())
        self.assertEqual(1, len(commandes))
        self.assertNotIn("sudo refused", sortie)

    def test_the_submenu_offers_the_entry(self):
        todo = TODO.__new__(TODO)
        with (
            mock.patch.object(TODO, "_erplibre_home_suggested_extensions") as entree,
            mock.patch.object(streamdeck_menu.click, "prompt", side_effect=["3", "0"]),
            mock.patch.object(TODO, "fill_help_info", return_value=""),
        ):
            todo.prompt_execute_streamdeck()
        entree.assert_called_once_with()


class LExtension(Menu):
    def test_reload_and_preferences(self):
        for reponse, commande in (
            ("1", "make erplibre_home_reload"),
            ("2", "gnome-extensions prefs erplibre-home@technolibre.ca"),
        ):
            with self.subTest(commande=commande):
                commandes, _, _ = self.jouer("_streamdeck_extension", (reponse,))
                self.assertEqual([commande], commandes)


class LAffichageUnique(Menu):
    """Chaque commande lancée par le menu s'affiche une fois, par
    l'annonce du lanceur, et non une seconde fois sous « Executed »."""

    def test_each_command_shows_once(self):
        self.unite()
        self.reponses_sondes[("systemctl", "--user", "is-active", UNITE)] = (
            0,
            "active\n",
        )
        systemctl = "systemctl --user"
        cas = (
            ("_streamdeck_service", ("1",), f"{systemctl} start {UNITE}"),
            (
                "_streamdeck_service",
                ("4",),
                f"journalctl --user -u {UNITE} -f",
            ),
            ("_streamdeck_autostart", ("1",), f"{systemctl} enable {UNITE}"),
            ("_streamdeck_program", ("2",), f"{systemctl} restart {UNITE}"),
            ("_streamdeck_extension", ("1",), "make erplibre_home_reload"),
            ("_erplibre_home_install_local", (), INSTALLATEUR),
        )
        for methode, reponses, commande in cas:
            with self.subTest(methode=methode, commande=commande):
                commandes, sortie, _ = self.jouer(methode, reponses, ExecuteBannieres())
                self.assertEqual([commande], commandes)
                self.assertEqual(1, sortie.count(commande + "\n"), sortie)
                self.assertNotIn("Executed", sortie)


class LeJeuLanceUneFois(Menu):
    """Le jeu choisi s'affiche une fois, comme les autres commandes."""

    def test_the_game_command_shows_once(self):
        jeu = {"name": "g", "path": "script/stream_deck/game_g.py"}
        todo_mod = sys.modules[TODO.__module__]
        with (
            mock.patch.object(todo_mod.os, "access", return_value=True),
            # Les jeux sont un dépôt à part, que le checkout peut ne pas
            # avoir : leur témoin pointe sur un fichier qui existe.
            mock.patch.object(todo_mod, "STREAMDECK_GAMES_CLI", __file__),
            mock.patch.object(
                TODO,
                "_scan_streamdeck_games",
                return_value=[dict(jeu, description="g")],
            ),
            mock.patch.object(todo_mod.click, "prompt", side_effect=["1", "0"]),
        ):
            commandes, sortie, _ = self.jouer(
                "prompt_execute_streamdeck_games", (), ExecuteBannieres()
            )
        (commande,) = commandes
        self.assertEqual(1, sortie.count(commande + "\n"), sortie)
        self.assertNotIn("Executed", sortie)


class LEtatEtLeDiagnostic(Menu):
    FAITS = {"exemple": True}

    def test_status_prints_the_status_lines(self):
        with (
            mock.patch.object(
                streamdeck_menu.statut, "collect", return_value=self.FAITS
            ) as collect,
            mock.patch.object(
                streamdeck_menu.statut,
                "status_lines",
                return_value=["Level: base", "Deck lock: free"],
            ),
        ):
            _, sortie, _ = self.jouer("_streamdeck_status", ())
        self.assertEqual("  Level: base\n  Deck lock: free\n", sortie)
        self.assertEqual(streamdeck_menu.RACINE, collect.call_args[0][1])

    def test_diagnosis_prints_the_doctor_report_or_nothing_to_fix(self):
        """Le diagnostic est celui du docteur, le catalogue que lit le
        deck : un problème ouvert et sa réparation, ou rien à corriger."""
        rapport = {
            "version": 1,
            "root": streamdeck_menu.RACINE,
            "problems": [
                {
                    "id": "no_deck_plugged",
                    "title": "No Stream Deck plugged in",
                    "detail": "",
                    "probe_ok": False,
                    "repairs": [{"label": "Plug", "command": "plug it in"}],
                },
                {
                    "id": "unit_stopped",
                    "title": "The deck service is not running",
                    "detail": "",
                    "probe_ok": True,
                    "repairs": [],
                },
            ],
        }
        with mock.patch.object(
            streamdeck_menu.docteur, "diagnose", return_value=rapport
        ) as diagnose:
            _, sortie, _ = self.jouer("_streamdeck_diagnosis", ())
        self.assertEqual("❌ No Stream Deck plugged in\n   → plug it in\n", sortie)
        self.assertEqual(streamdeck_menu.RACINE, diagnose.call_args[0][1])
        rapport["problems"][0]["probe_ok"] = True
        with mock.patch.object(
            streamdeck_menu.docteur, "diagnose", return_value=rapport
        ):
            _, sortie, _ = self.jouer("_streamdeck_diagnosis", ())
        self.assertEqual("✅ Nothing to fix.\n", sortie)


class LesLibelles(Menu):
    def test_choices_show_translated_labels_and_pass_raw_values(self):
        todo_i18n._current_lang = "fr"
        self.unite()
        commandes, sortie, _ = self.jouer("_streamdeck_service", ("2",))
        self.assertEqual([f"systemctl --user stop {UNITE}"], commandes)
        self.assertIn("[1] 🟢 Démarrer", sortie)
        _, sortie, _ = self.jouer("_streamdeck_program", ("2",))
        self.assertIn("Programme du deck : Tiler", sortie)
        self.assertIn("[2] Contrôleur", sortie)
        self.assertIn("[3] Aucun programme", sortie)
        self.assertEqual("DECK_PROGRAM=controller\n", self.reglages.read_text())
        commandes, sortie, _ = self.jouer("_streamdeck_autostart", ("1",))
        self.assertEqual([f"systemctl --user enable {UNITE}"], commandes)
        self.assertIn("[2] Désactiver", sortie)


# Un mot de jeu, dans l'une ou l'autre langue.
MOT_DE_JEU = re.compile(r"\bgames?\b|\bjeux?\b", re.IGNORECASE)


def rendre_menus():
    """(sous-menu ERPLibre Home, section ERPLibre Home du menu
    Exécution), tels qu'ils s'affichent dans la langue courante : chaque
    menu est ouvert puis quitté par 0, sans fil d'Ariane."""
    todo = TODO.__new__(TODO)
    with (
        mock.patch.object(streamdeck_menu.click, "prompt", return_value="0") as invite,
        mock.patch.object(TODO, "_menu_header", return_value=""),
        contextlib.redirect_stdout(io.StringIO()),
    ):
        todo.prompt_execute_streamdeck()
        sous_menu = invite.call_args[0][0]
        todo.prompt_execute()
        execution = invite.call_args[0][0]
    debut = execution.index("── %s ──" % todo_i18n.t("🏠 ERPLibre Home"))
    fin = execution.index("\n", execution.index("[25] ", debut))
    return sous_menu, execution[debut:fin]


class LesJeuxRestentDansLeurSection(unittest.TestCase):
    """Le Stream Deck est un outil de bureau : ni l'entrée d'Exécution ni
    une section autre que Jeux ne le décrivent par ses jeux, et Jeux est la
    dernière section du sous-menu."""

    def setUp(self):
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)

    def test_only_the_games_section_mentions_games(self):
        for langue in ("fr", "en"):
            with self.subTest(langue=langue):
                todo_i18n._current_lang = langue
                sous_menu, execution = rendre_menus()
                self.assertIsNone(MOT_DE_JEU.search(execution), execution)
                titre = "── %s ──" % todo_i18n.t("Games")
                self.assertEqual(1, sous_menu.count(titre), sous_menu)
                avant, apres = sous_menu.split(titre)
                self.assertIsNone(MOT_DE_JEU.search(avant), avant)
                self.assertNotIn("── ", apres, "Jeux n'est pas la dernière")
                self.assertEqual(
                    2, len(re.findall(r"^\[[1-9]\d*\] ", apres, re.M)), apres
                )

    def test_each_section_holds_five_entries_at_most(self):
        todo_i18n._current_lang = "en"
        sous_menu, _ = rendre_menus()
        sections = sous_menu.split("\n── ")[1:]
        self.assertEqual(5, len(sections))
        for section in sections:
            with self.subTest(section=section.splitlines()[0]):
                entrees = re.findall(r"^\[[1-9]\d*\] ", section, re.M)
                self.assertTrue(1 <= len(entrees) <= 5, section)


class LesTraductions(unittest.TestCase):
    def test_every_label_has_fr_and_en(self):
        source = Path(streamdeck_menu.__file__).read_text(encoding="utf-8")
        cles = set(re.findall(r'(?<![\w.])t\(\s*"([^"]+)"\s*\)', source))
        cles |= {
            "".join(morceaux)
            for morceaux in re.findall(
                r'(?<![\w.])t\(\s*\n\s*"([^"]+)"\s*\n\s*"([^"]+)"', source
            )
        }
        self.assertGreater(len(cles), 20)
        for cle in sorted(cles):
            with self.subTest(cle=cle):
                entree = todo_i18n.TRANSLATIONS.get(cle)
                self.assertIsNotNone(entree, cle)
                self.assertTrue(entree.get("fr") and entree.get("en"))


# Le sous-menu ERPLibre Home, entrée par entrée : le numéro tapé, le début du
# libellé affiché sous ce numéro, l'action qu'il lance.
POSITIONS = (
    (
        "1",
        "Install the GNOME extension (local)",
        "_erplibre_home_install_local",
    ),
    ("2", "Extension - ", "_streamdeck_extension"),
    (
        "3",
        "Suggested GNOME extensions - ",
        "_erplibre_home_suggested_extensions",
    ),
    (
        "4",
        "Uninstall everything (extension included)",
        "_erplibre_home_uninstall_all",
    ),
    (
        "5",
        "Install the Stream Deck (adds the extension if needed)",
        "_erplibre_home_streamdeck_install_local",
    ),
    ("6", "Uninstall the Stream Deck level", "_streamdeck_uninstall"),
    ("7", "Service - ", "_streamdeck_service"),
    ("8", "Deck program - ", "_streamdeck_program"),
    ("9", "Autostart - ", "_streamdeck_autostart"),
    ("10", "Plugins on/off - ", "_streamdeck_plugins_setting"),
    ("11", "Session refresh - ", "_streamdeck_session_refresh_setting"),
    ("12", "Status - ", "_streamdeck_status"),
    ("13", "Diagnosis - ", "_streamdeck_diagnosis"),
    ("14", "Games - ", "prompt_execute_streamdeck_games"),
    ("15", "Games on/off - ", "_streamdeck_games_setting"),
)


class LesPositionsDuSousMenu(Menu):
    def test_each_entry_keeps_its_number(self):
        """Un numéro tapé de mémoire lance toujours la même action : deux
        entrées échangées avec leur dispatch changeraient ce qu'il fait."""
        todo = TODO.__new__(TODO)
        for numero, libelle, methode in POSITIONS:
            with (
                self.subTest(numero=numero),
                mock.patch.object(TODO, methode) as entree,
                mock.patch.object(
                    streamdeck_menu.click,
                    "prompt",
                    side_effect=[numero, "0"],
                ) as invite,
                mock.patch.object(TODO, "_menu_header", return_value=""),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                todo.prompt_execute_streamdeck()
                entree.assert_called_once_with()
                ligne = [
                    ligne
                    for ligne in invite.call_args[0][0].splitlines()
                    if ligne.startswith("[%s] " % numero)
                ]
                self.assertEqual(1, len(ligne), ligne)
                self.assertIn(libelle, ligne[0])


class LeReglageDesJeux(Menu):
    def test_it_writes_off_without_the_unit_and_restarts_nothing(self):
        commandes, _, _ = self.jouer("_streamdeck_games_setting", ("2",))
        self.assertEqual("GAMES=off\n", self.reglages.read_text())
        self.assertEqual([], commandes)
        self.assertEqual([], self.sondes)

    def test_keeping_the_current_value_writes_nothing(self):
        _, sortie, _ = self.jouer("_streamdeck_games_setting", ("",))
        self.assertFalse(self.reglages.exists())
        self.assertIn("Unchanged.", sortie)

    def test_an_invalid_value_needs_an_explicit_choice(self):
        self.reglages.parent.mkdir(parents=True)
        self.reglages.write_text("GAMES=peut-etre\n")
        _, sortie, _ = self.jouer("_streamdeck_games_setting", ("", "1"))
        self.assertIn("invalid", sortie)
        self.assertEqual("GAMES=on\n", self.reglages.read_text())

    def test_enter_does_not_replace_an_invalid_value(self):
        """Une valeur invalide n'a pas de défaut : Entrée est hors liste,
        aucune option n'est marquée, et seul le choix tapé s'écrit."""
        self.reglages.parent.mkdir(parents=True)
        self.reglages.write_text("GAMES=peut-etre\n")
        _, sortie, _ = self.jouer("_streamdeck_games_setting", ("", "2"))
        self.assertIn("Invalid selection!", sortie)
        self.assertNotIn(" *", sortie)
        self.assertEqual("GAMES=off\n", self.reglages.read_text())

    def test_the_entry_shows_the_current_value(self):
        for texte, attendu in (
            (None, "Games: Enabled"),
            ("GAMES=on\n", "Games: Enabled"),
            ("GAMES=off\n", "Games: Disabled"),
        ):
            with self.subTest(texte=texte):
                if texte is None:
                    if self.reglages.exists():
                        self.reglages.unlink()
                else:
                    self.reglages.parent.mkdir(parents=True, exist_ok=True)
                    self.reglages.write_text(texte)
                _, sortie, _ = self.jouer("_streamdeck_games_setting", ("0",))
                self.assertEqual(attendu, sortie.splitlines()[0])

    def test_the_submenu_offers_the_entry(self):
        todo = TODO.__new__(TODO)
        with (
            mock.patch.object(TODO, "_streamdeck_games_setting") as entree,
            mock.patch.object(streamdeck_menu.click, "prompt", side_effect=["15", "0"]),
            mock.patch.object(TODO, "fill_help_info", return_value=""),
        ):
            todo.prompt_execute_streamdeck()
        entree.assert_called_once_with()


class LeReglageDesPlugins(Menu):
    def setUp(self):
        super().setUp()
        racine = self.home / "depot"
        plugins = racine / "script/stream_deck/deck/erplibre_streamdeck/plugins"
        plugins.mkdir(parents=True)
        for nom in ("sound", "tiling"):
            (plugins / f"{nom}.py").write_text("")
        patch = mock.patch.object(streamdeck_menu, "RACINE", str(racine))
        patch.start()
        self.addCleanup(patch.stop)

    def test_it_lists_the_ids_with_their_state(self):
        self.reglages.parent.mkdir(parents=True)
        self.reglages.write_text("DECK_PLUGINS_OFF=tiling\n")
        _, sortie, _ = self.jouer("_streamdeck_plugins_setting", ("0",))
        self.assertIn("[1] sound: on", sortie)
        self.assertIn("[2] tiling: off", sortie)

    def test_choosing_an_id_turns_it_off_and_writes_the_setting(self):
        commandes, sortie, _ = self.jouer("_streamdeck_plugins_setting", ("2",))
        self.assertEqual("DECK_PLUGINS_OFF=tiling\n", self.reglages.read_text())
        self.assertIn("tiling: off", sortie)
        self.assertEqual([], commandes)

    def test_choosing_an_off_id_turns_it_on_and_keeps_the_others(self):
        self.reglages.parent.mkdir(parents=True)
        self.reglages.write_text("GAMES=off\nDECK_PLUGINS_OFF=tiling,ghost,sound\n")
        self.jouer("_streamdeck_plugins_setting", ("2",))
        self.assertEqual(
            "GAMES=off\nDECK_PLUGINS_OFF=ghost,sound\n",
            self.reglages.read_text(),
        )

    def test_back_writes_nothing(self):
        self.jouer("_streamdeck_plugins_setting", ("0",))
        self.assertFalse(self.reglages.exists())

    def test_an_active_unit_is_restarted(self):
        """Une unité active se relance quand la question l'accepte, Entrée
        comprise : le plugin basculé ne compte qu'au démarrage du deck."""
        self.reponses_sondes[("systemctl", "--user", "is-active", UNITE)] = (
            0,
            "active\n",
        )
        for reponse in ("", "y", "o"):
            with self.subTest(reponse=reponse):
                commandes, _, _ = self.jouer(
                    "_streamdeck_plugins_setting", ("1", reponse)
                )
                self.assertEqual(
                    [f"systemctl --user restart {UNITE}"], commandes
                )

    def test_an_active_unit_declined_is_not_restarted(self):
        """Refuser laisse le deck tourner tel quel, le réglage écrit, et
        dit qu'il comptera au prochain démarrage."""
        self.reponses_sondes[("systemctl", "--user", "is-active", UNITE)] = (
            0,
            "active\n",
        )
        commandes, sortie, _ = self.jouer(
            "_streamdeck_plugins_setting", ("1", "n")
        )
        self.assertEqual([], commandes)
        self.assertEqual("DECK_PLUGINS_OFF=sound\n", self.reglages.read_text())
        self.assertIn("applies at the next start of the deck", sortie)

    def test_a_stopped_unit_stays_stopped(self):
        """Sans unité active, rien à relancer : aucune question, la seule
        réponse est le choix du plugin."""
        commandes, _, _ = self.jouer("_streamdeck_plugins_setting", ("1",))
        self.assertEqual([], commandes)

    def test_without_plugins_it_says_so(self):
        with mock.patch.object(
            streamdeck_menu.service, "deck_plugin_ids", return_value=[]
        ):
            _, sortie, _ = self.jouer("_streamdeck_plugins_setting", ())
        self.assertIn("No deck plugins found.", sortie)

    def test_the_submenu_offers_the_entry(self):
        todo = TODO.__new__(TODO)
        with (
            mock.patch.object(TODO, "_streamdeck_plugins_setting") as entree,
            mock.patch.object(streamdeck_menu.click, "prompt", side_effect=["10", "0"]),
            mock.patch.object(TODO, "fill_help_info", return_value=""),
        ):
            todo.prompt_execute_streamdeck()
        entree.assert_called_once_with()


class LeReglageDeLaPeriode(Menu):
    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)

    def test_it_shows_the_value_and_accepts_a_valid_period(self):
        for langue in ("fr", "en"):
            with self.subTest(langue=langue):
                todo_i18n._current_lang = langue
                if self.reglages.exists():
                    self.reglages.unlink()
                commandes, sortie, _ = self.jouer(
                    "_streamdeck_session_refresh_setting", (" 2 ",)
                )
                self.assertIn(
                    (
                        "Rafraîchissement des sessions : 1 s"
                        if langue == "fr"
                        else "Session refresh: 1 s"
                    ),
                    sortie,
                )
                self.assertEqual(
                    "DECK_SESSION_REFRESH_SEC=2\n",
                    self.reglages.read_text(),
                )
                self.assertEqual([], commandes)

    def test_a_decimal_comma_is_read_and_written_with_a_dot(self):
        todo_i18n._current_lang = "fr"
        self.jouer("_streamdeck_session_refresh_setting", ("0,5",))
        self.assertEqual("DECK_SESSION_REFRESH_SEC=0.5\n", self.reglages.read_text())

    def test_entry_refuses_out_of_range(self):
        for langue, bornes in (
            ("fr", "de 0.5 à 60 secondes"),
            ("en", "0.5 to 60 seconds"),
        ):
            for reponse in ("0.1", "abc", "61", "1e1"):
                with self.subTest(langue=langue, reponse=reponse):
                    todo_i18n._current_lang = langue
                    self.reglages.parent.mkdir(parents=True, exist_ok=True)
                    self.reglages.write_text("GAMES=off\nDECK_SESSION_REFRESH_SEC=3\n")
                    commandes, sortie, _ = self.jouer(
                        "_streamdeck_session_refresh_setting", (reponse,)
                    )
                    self.assertEqual(
                        "GAMES=off\nDECK_SESSION_REFRESH_SEC=3\n",
                        self.reglages.read_text(),
                    )
                    self.assertIn(bornes, sortie)
                    self.assertEqual([], commandes)
                    self.assertEqual([], self.sondes)

    def test_an_empty_answer_keeps_the_value(self):
        todo_i18n._current_lang = "en"
        _, sortie, _ = self.jouer("_streamdeck_session_refresh_setting", ("",))
        self.assertFalse(self.reglages.exists())
        self.assertIn("Unchanged.", sortie)

    def test_an_invalid_value_in_the_file_shows_as_invalid(self):
        todo_i18n._current_lang = "en"
        self.reglages.parent.mkdir(parents=True)
        self.reglages.write_text("DECK_SESSION_REFRESH_SEC=abc\n")
        _, sortie, _ = self.jouer("_streamdeck_session_refresh_setting", ("",))
        self.assertIn("'abc' (invalid) s", sortie)

    def test_an_active_unit_is_restarted(self):
        self.reponses_sondes[("systemctl", "--user", "is-active", UNITE)] = (
            0,
            "active\n",
        )
        commandes, _, _ = self.jouer("_streamdeck_session_refresh_setting", ("0.5",))
        self.assertEqual([f"systemctl --user restart {UNITE}"], commandes)

    def test_a_stopped_unit_stays_stopped(self):
        commandes, _, _ = self.jouer("_streamdeck_session_refresh_setting", ("0.5",))
        self.assertEqual([], commandes)
        self.assertEqual("DECK_SESSION_REFRESH_SEC=0.5\n", self.reglages.read_text())

    def test_the_submenu_offers_the_entry(self):
        todo = TODO.__new__(TODO)
        with (
            mock.patch.object(TODO, "_streamdeck_session_refresh_setting") as entree,
            mock.patch.object(streamdeck_menu.click, "prompt", side_effect=["11", "0"]),
            mock.patch.object(TODO, "fill_help_info", return_value=""),
        ):
            todo.prompt_execute_streamdeck()
        entree.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
