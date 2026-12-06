#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""TODO › Exécution › Mobile : les tests uiautomator, la compilation et
le rapport des dépréciations Gradle.

Aucun adb ni run.py ne part : mobile_adb.devices est doublé, et
l'exécution passe par un faux `execute` qui retient la commande. La racine
est un dossier temporaire où run.py n'est qu'un fichier vide ; les numéros
de série et l'URL (domaine réservé example.com) sont inventés.

Ce que ces tests gardent :

- la configuration écrite garde les autres lignes du fichier, ajoute les
  clés absentes, en 0600 dans un dossier en 0700 ;
- la lecture suit run.py : guillemets, `export`, environnement par-dessus ;
- la ligne de commande de chaque scénario, avec et sans --serial ;
- un scénario qui écrit sur le serveur ne part que sur un oui, Entrée
  refuse ; le scénario en lecture seule ne demande rien ;
- run.py absent, application absente : une ligne, et rien ne part ;
- chaque code de sortie a sa ligne ; Ctrl+C revient au menu ;
- un UIA_CONFIG relatif se lit depuis le dépôt de l'application, comme
  run.py ; une ligne sans `=` est nommée et rien n'est réécrit ;
- une écriture interrompue laisse l'ancien fichier entier ;
- le rapport Gradle : sa ligne de commande dans `android/`, gradlew absent
  dit en une ligne, Ctrl+C revient au menu, le code de sortie a sa ligne
  et les usages situés se comptent par fichier.
"""

import contextlib
import io
import os
import shlex
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.argv = ["todo.py"]

from script.todo import mobile_adb  # noqa: E402
from script.todo import mobile_gradle  # noqa: E402
from script.todo import mobile_menu  # noqa: E402
from script.todo import mobile_uia  # noqa: E402
from script.todo import todo_i18n  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

ADB = "/opt/invented/platform-tools/adb"
SERIE_A = "UIATEST0001"
SERIE_B = "UIATEST0002"
SERVEUR = "https://sync.example.com"


def appareil(serie, etat="device"):
    return mobile_adb.Appareil(serie, etat, "usb", model="TESTPHONE")


class FauxExecute:
    """Retient chaque commande et rend `code`."""

    def __init__(self, code=0):
        self.code = code
        self.commandes = []

    def exec_command_live(self, commande, **kw):
        self.commandes.append((commande, kw))
        return self.code


class Base(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "fr"
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.racine = Path(dossier.name)
        pile = contextlib.ExitStack()
        self.addCleanup(pile.close)
        pile.enter_context(mock.patch.object(mobile_menu, "RACINE", str(self.racine)))
        # Ni UIA_CONFIG ni une clé UIA_* de l'environnement réel ne
        # doivent changer ce que les tests lisent.
        propre = {k: v for k, v in os.environ.items() if not k.startswith("UIA_")}
        pile.enter_context(mock.patch.dict(os.environ, propre, clear=True))
        self.todo = TODO.__new__(TODO)
        self.todo.execute = FauxExecute()

    def poser_run_py(self):
        run = self.racine / mobile_uia.APP_MOBILE / mobile_uia.RUN_PY
        run.parent.mkdir(parents=True)
        run.write_text("")
        return run

    def config(self):
        return self.racine / "private" / "mobile" / "uiautomator.env"

    def jouer(self, action, reponses=(), appareils=(), adb=ADB):
        """La sortie de l'action, `reponses` servant input()."""
        with contextlib.ExitStack() as pile:
            pile.enter_context(
                mock.patch.object(mobile_adb, "adb_path", return_value=adb)
            )
            pile.enter_context(
                mock.patch.object(mobile_adb, "devices", return_value=list(appareils))
            )
            pile.enter_context(mock.patch("builtins.input", side_effect=list(reponses)))
            sortie = io.StringIO()
            pile.enter_context(contextlib.redirect_stdout(sortie))
            getattr(self.todo, action)()
        return sortie.getvalue()


class LaConfiguration(Base):
    def test_write_keeps_other_lines_and_sets_permissions(self):
        chemin = self.config()
        chemin.parent.mkdir(parents=True)
        os.chmod(chemin.parent, 0o755)
        chemin.write_text(
            "# commentaire gardé\n"
            "UIA_SERIAL=SERIE_GARDEE\n"
            'export UIA_SYNC_SERVER="https://old.example.com"\n'
            "AUTRE=valeur\n"
        )
        os.chmod(chemin, 0o644)
        mobile_uia.write_file(
            self.racine,
            chemin,
            {mobile_uia.SERVEUR: SERVEUR, mobile_uia.PROJET: "Projet test"},
        )
        self.assertEqual(
            "# commentaire gardé\n"
            "UIA_SERIAL=SERIE_GARDEE\n"
            f"UIA_SYNC_SERVER={SERVEUR}\n"
            "AUTRE=valeur\n"
            "UIA_SYNC_PROJECT=Projet test\n",
            chemin.read_text(),
        )
        self.assertEqual(0o600, stat.S_IMODE(os.stat(chemin).st_mode))
        self.assertEqual(0o700, stat.S_IMODE(os.stat(chemin.parent).st_mode))
        self.assertEqual(
            {
                "UIA_SERIAL": "SERIE_GARDEE",
                "UIA_SYNC_SERVER": SERVEUR,
                "AUTRE": "valeur",
                "UIA_SYNC_PROJECT": "Projet test",
            },
            mobile_uia.read_file(chemin),
        )

    def test_write_creates_the_private_directory(self):
        chemin = self.config()
        mobile_uia.write_file(self.racine, chemin, {mobile_uia.SERVEUR: ""})
        self.assertEqual("UIA_SYNC_SERVER=\n", chemin.read_text())
        self.assertEqual(0o600, stat.S_IMODE(os.stat(chemin).st_mode))
        self.assertEqual(0o700, stat.S_IMODE(os.stat(chemin.parent).st_mode))

    def test_a_value_with_a_line_break_is_refused(self):
        with self.assertRaises(ValueError):
            mobile_uia.write_file(
                self.racine, self.config(), {mobile_uia.PROJET: "a\nB=c"}
            )
        self.assertFalse(self.config().exists())

    def test_an_interrupted_write_keeps_the_old_file(self):
        chemin = self.config()
        mobile_uia.write_file(
            self.racine,
            chemin,
            {mobile_uia.SERVEUR: SERVEUR, mobile_uia.SERIE: SERIE_A},
        )
        avant = chemin.read_text()
        with mock.patch.object(
            mobile_uia.os, "replace", side_effect=KeyboardInterrupt
        ):
            with self.assertRaises(KeyboardInterrupt):
                mobile_uia.write_file(
                    self.racine, chemin, {mobile_uia.PROJET: "Projet test"}
                )
        self.assertEqual(avant, chemin.read_text())
        # Le fichier temporaire ne reste pas à côté.
        self.assertEqual([chemin.name], os.listdir(chemin.parent))

    def test_a_line_without_equals_is_found_and_refused(self):
        chemin = self.config()
        chemin.parent.mkdir(parents=True)
        texte = "# commentaire\n\nUIA_SERIAL=S\nexport\nLIGNE_SANS_EGAL\n"
        chemin.write_text(texte)
        self.assertEqual([4, 5], mobile_uia.lines_without_equals(chemin))
        self.assertEqual([], mobile_uia.lines_without_equals(chemin.parent / "x"))
        with self.assertRaises(ValueError):
            mobile_uia.write_file(self.racine, chemin, {mobile_uia.SERVEUR: SERVEUR})
        self.assertEqual(texte, chemin.read_text())

    def test_the_menu_entry_names_a_line_without_equals_and_saves_nothing(self):
        chemin = self.config()
        chemin.parent.mkdir(parents=True)
        texte = "UIA_SERIAL=S\nLIGNE_SANS_EGAL\n"
        chemin.write_text(texte)
        sortie = self.jouer("_mobile_uia_configure", ())
        self.assertIn("La ligne 2 n'a pas de « = »", sortie)
        self.assertIn("rien n'est enregistré", sortie)
        self.assertEqual(texte, chemin.read_text())

    def test_a_relative_uia_config_is_read_from_the_mobile_repository(self):
        # run.py part du dépôt de l'application : le chemin relatif s'y lit.
        env = {"UIA_CONFIG": "conf/uia.env"}
        self.assertEqual(
            self.racine / mobile_uia.APP_MOBILE / "conf" / "uia.env",
            mobile_uia.config_path(self.racine, env),
        )
        with mock.patch.dict(os.environ, env):
            chemin, _fichier, _config = self.todo._mobile_uia_config()
        self.assertEqual(
            self.racine / mobile_uia.APP_MOBILE / "conf" / "uia.env", chemin
        )

    def test_a_relative_uia_config_into_private_mobile_keeps_0700(self):
        (self.racine / mobile_uia.APP_MOBILE).mkdir(parents=True)
        prive = self.racine / "private" / "mobile"
        prive.mkdir(parents=True)
        os.chmod(prive, 0o755)
        chemin = mobile_uia.config_path(
            self.racine, {"UIA_CONFIG": "../../private/mobile/uia.env"}
        )
        mobile_uia.write_file(self.racine, chemin, {mobile_uia.SERVEUR: SERVEUR})
        self.assertEqual(0o700, stat.S_IMODE(os.stat(prive).st_mode))
        self.assertEqual(0o600, stat.S_IMODE(os.stat(prive / "uia.env").st_mode))

    def test_uia_config_names_another_file_and_the_environment_wins(self):
        autre = self.racine / "ailleurs" / "uia.env"
        env = {"UIA_CONFIG": str(autre), "UIA_SYNC_SERVER": SERVEUR}
        self.assertEqual(autre, mobile_uia.config_path(self.racine, env))
        self.assertEqual(self.config(), mobile_uia.config_path(self.racine, {}))
        valeurs = mobile_uia.effective(
            {"UIA_SYNC_SERVER": "https://file.example.com", "UIA_SERIAL": "S"},
            env,
        )
        self.assertEqual(SERVEUR, valeurs["UIA_SYNC_SERVER"])
        self.assertEqual("S", valeurs["UIA_SERIAL"])
        self.assertNotIn("UIA_CONFIG", valeurs)

    def test_the_menu_entry_saves_server_and_project(self):
        sortie = self.jouer("_mobile_uia_configure", (SERVEUR, "Projet test"))
        self.assertIn(str(self.config()), sortie)
        self.assertEqual(
            {"UIA_SYNC_SERVER": SERVEUR, "UIA_SYNC_PROJECT": "Projet test"},
            mobile_uia.read_file(self.config()),
        )
        # Entrée garde les valeurs, « - » vide le projet.
        self.jouer("_mobile_uia_configure", ("", "-"))
        self.assertEqual(
            {"UIA_SYNC_SERVER": SERVEUR, "UIA_SYNC_PROJECT": ""},
            mobile_uia.read_file(self.config()),
        )

    def test_the_menu_entry_refuses_a_value_that_is_not_a_url(self):
        sortie = self.jouer("_mobile_uia_configure", ("sync.example.com",))
        self.assertIn("rien n'est enregistré", sortie)
        self.assertFalse(self.config().exists())

    def test_the_menu_entry_names_an_overriding_variable(self):
        with mock.patch.dict(os.environ, {"UIA_SYNC_SERVER": SERVEUR}):
            sortie = self.jouer("_mobile_uia_configure", ("", ""))
        self.assertIn("UIA_SYNC_SERVER l'emporte", sortie)


class LaLigneDeCommande(unittest.TestCase):
    def test_each_scenario_with_and_without_serial(self):
        for scenarios in (
            [mobile_uia.LECTURE_SEULE],
            [mobile_uia.CREE_ET_SYNCHRONISE],
            [mobile_uia.ETOILES],
            [],
        ):
            with self.subTest(scenarios=scenarios):
                self.assertEqual(
                    ["/py", "/r/run.py", *scenarios],
                    mobile_uia.argv("/py", "/r/run.py", scenarios),
                )
                self.assertEqual(
                    ["/py", "/r/run.py", *scenarios, "--serial", SERIE_A],
                    mobile_uia.argv("/py", "/r/run.py", scenarios, serial=SERIE_A),
                )
        self.assertEqual(
            ["/py", "/r/run.py", "--list"],
            mobile_uia.argv("/py", "/r/run.py", lister=True),
        )

    def test_which_scenarios_write(self):
        self.assertFalse(mobile_uia.writes([mobile_uia.LECTURE_SEULE]))
        self.assertTrue(mobile_uia.writes([mobile_uia.CREE_ET_SYNCHRONISE]))
        self.assertTrue(mobile_uia.writes([mobile_uia.ETOILES]))
        self.assertTrue(mobile_uia.writes([]))


class LeLancement(Base):
    def commande(self):
        ((commande, kw),) = self.todo.execute.commandes
        self.assertIs(False, kw.get("source_erplibre"))
        return commande

    def attendue(self, run, *args):
        dossier = self.racine / mobile_uia.APP_MOBILE
        argv = [sys.executable, str(run), *args]
        return f"cd {shlex.quote(str(dossier))} && {shlex.join(argv)}"

    def test_read_only_runs_on_the_single_device_without_asking(self):
        run = self.poser_run_py()
        sortie = self.jouer("_mobile_uia_history", (), appareils=[appareil(SERIE_A)])
        self.assertEqual(
            self.attendue(run, "migration_history", "--serial", SERIE_A),
            self.commande(),
        )
        self.assertIn("rien n'a échoué", sortie)

    def test_writing_scenarios_refuse_by_default(self):
        self.poser_run_py()
        mobile_uia.write_file(self.racine, self.config(), {mobile_uia.SERVEUR: SERVEUR})
        for action in (
            "_mobile_uia_create_and_sync",
            "_mobile_uia_stars",
            "_mobile_uia_all",
        ):
            for reponse in ("", "n"):
                with self.subTest(action=action, reponse=reponse):
                    sortie = self.jouer(
                        action, (reponse,), appareils=[appareil(SERIE_A)]
                    )
                    self.assertIn(f"Serveur de synchro : {SERVEUR}", sortie)
                    self.assertIn("vers ce serveur", sortie)
                    self.assertNotIn("Sans serveur", sortie)
                    self.assertIn("Tests annulés", sortie)
                    self.assertEqual([], self.todo.execute.commandes)

    def test_writing_scenarios_run_on_yes(self):
        run = self.poser_run_py()
        for action, args in (
            ("_mobile_uia_create_and_sync", ["create_and_sync"]),
            ("_mobile_uia_stars", ["sync_stars"]),
            ("_mobile_uia_all", []),
        ):
            with self.subTest(action=action):
                self.todo.execute = FauxExecute(code=1)
                sortie = self.jouer(action, ("o",), appareils=[appareil(SERIE_A)])
                self.assertIn("Aucun serveur de synchro configuré", sortie)
                self.assertIn("Sans serveur, rien n'est écrit", sortie)
                self.assertNotIn("vers ce serveur", sortie)
                self.assertEqual(
                    self.attendue(run, *args, "--serial", SERIE_A),
                    self.commande(),
                )
                self.assertIn("une vérification a échoué", sortie)

    def test_several_devices_offer_the_configured_serial(self):
        run = self.poser_run_py()
        mobile_uia.write_file(self.racine, self.config(), {mobile_uia.SERIE: SERIE_B})
        sortie = self.jouer(
            "_mobile_uia_history",
            ("",),
            appareils=[appareil(SERIE_A), appareil(SERIE_B)],
        )
        self.assertIn(f"[2] {SERIE_B} [USB]", sortie)
        # Entrée prend UIA_SERIAL, que l'invite propose.
        self.assertEqual(
            self.attendue(run, "migration_history", "--serial", SERIE_B),
            self.commande(),
        )

    def test_no_ready_device_gives_the_advice(self):
        self.poser_run_py()
        sortie = self.jouer(
            "_mobile_uia_history",
            (),
            appareils=[appareil(SERIE_A, "unauthorized")],
        )
        self.assertIn("Aucun appareil prêt", sortie)
        self.assertIn("empreinte", sortie)
        self.assertEqual([], self.todo.execute.commandes)

    def test_missing_run_py_is_said_and_nothing_runs(self):
        for action in (
            "_mobile_uia_history",
            "_mobile_uia_create_and_sync",
            "_mobile_uia_list",
        ):
            with self.subTest(action=action):
                sortie = self.jouer(action, (), appareils=[appareil(SERIE_A)])
                self.assertIn(
                    "Aucun test uiautomator dans l'application mobile", sortie
                )
                self.assertIn("test-uiautomator/run.py manque", sortie)
                self.assertEqual([], self.todo.execute.commandes)

    def test_ctrl_c_returns_to_the_menu(self):
        self.poser_run_py()

        def interrompre(commande, **kw):
            raise KeyboardInterrupt

        self.todo.execute.exec_command_live = interrompre
        for action in ("_mobile_uia_history", "_mobile_uia_list"):
            with self.subTest(action=action):
                sortie = self.jouer(action, (), appareils=[appareil(SERIE_A)])
                self.assertIn("Tests uiautomator interrompus (Ctrl+C)", sortie)
                self.assertNotIn("rien n'a échoué", sortie)
                self.assertNotIn("avec le code", sortie)

    def test_list_needs_no_device(self):
        run = self.poser_run_py()
        self.jouer("_mobile_uia_list", (), adb=None)
        self.assertEqual(self.attendue(run, "--list"), self.commande())

    def test_each_exit_code_has_its_line(self):
        for code, attendu in (
            (0, "rien n'a échoué"),
            (1, "une vérification a échoué"),
            (2, "n'ont pas pu démarrer"),
            (130, "avec le code 130"),
        ):
            with self.subTest(code=code):
                sortie = io.StringIO()
                with contextlib.redirect_stdout(sortie):
                    TODO._mobile_uia_report(code)
                self.assertIn(attendu, sortie.getvalue())


class LaCompilation(Base):
    def test_missing_app_is_said(self):
        with mock.patch.object(TODO, "callback_make_mobile_home") as compiler:
            sortie = self.jouer("_mobile_compile_and_run")
        compiler.assert_not_called()
        self.assertIn("n'est pas clonée", sortie)

    def test_the_build_of_run_mobile_is_called(self):
        (self.racine / mobile_uia.APP_MOBILE).mkdir(parents=True)
        with mock.patch.object(TODO, "callback_make_mobile_home") as compiler:
            self.jouer("_mobile_compile_and_run")
        compiler.assert_called_once_with({})


class LeMenu(Base):
    def test_new_entries_follow_the_existing_ones(self):
        for langue, lignes in (
            (
                "fr",
                (
                    "[5] 📜 Afficher les journaux du téléphone",
                    "── Application mobile ──",
                    "[6] 📱 Mobile - Compiler et exécuter le logiciel",
                    "── Tests uiautomator ──",
                    "[7] 🗃️ Lancer le test de l'historique des migrations",
                    "[12] 📋 Lister les scénarios",
                    "── Diagnostic ──",
                    "[13] 🔧 Avertissements de dépréciation Gradle",
                ),
            ),
            (
                "en",
                (
                    "[5] 📜 Show the phone logs",
                    "── Mobile app ──",
                    "[6] 📱 Mobile - Compile and run software",
                    "── uiautomator tests ──",
                    "[9] ⭐ Run the sync ⭐ checks (writes to the server)",
                    "[11] ⚙️ Configure the tests (sync server, project)",
                    "── Diagnostic ──",
                    "[13] 🔧 Gradle deprecation warnings (before a Gradle upgrade)",
                ),
            ),
        ):
            with self.subTest(langue=langue):
                todo_i18n._current_lang = langue
                with (
                    mock.patch.object(
                        mobile_menu.click,
                        "prompt",
                        side_effect=["12", "13", "0"],
                    ) as invite,
                    mock.patch.object(TODO, "_menu_header", return_value=""),
                    mock.patch.object(TODO, "_mobile_uia_list") as lister,
                    mock.patch.object(TODO, "_mobile_gradle_warnings") as gradle,
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    self.assertIs(False, self.todo.prompt_execute_mobile())
                lister.assert_called_once_with()
                gradle.assert_called_once_with()
                menu = invite.call_args_list[0][0][0]
                for ligne in lignes:
                    self.assertIn(ligne, menu)


class FauxExecuteSortie(FauxExecute):
    """Retient chaque commande et rend (`code`, `lignes`), la forme de
    return_status_and_output."""

    def __init__(self, code=0, lignes=()):
        super().__init__(code)
        self.lignes = list(lignes)

    def exec_command_live(self, commande, **kw):
        self.commandes.append((commande, kw))
        return self.code, self.lignes


class LeRapportGradle(Base):
    def poser_gradlew(self):
        gradlew = self.racine / mobile_uia.APP_MOBILE / "android" / "gradlew"
        gradlew.parent.mkdir(parents=True)
        gradlew.write_text("")
        return gradlew

    def sortie_gradle(self, base):
        """Une sortie de configuration inventée : deux usages dans un
        plugin sous node_modules, un dans le projet, un hors de l'app."""
        plugin = base / "node_modules" / "@invented" / "plugin" / "android"
        return [
            "> Configure project :invented-plugin",
            f"Build file '{plugin}/build.gradle': line 12",
            "The Invented.convention method has been deprecated.",
            f"Build file '{plugin}/build.gradle': line 40",
            "The Invented.convention method has been deprecated.",
            f"Script '{base}/android/app/../invented.variables.gradle': line 3",
            f"Build file '{base}/android/app/build.gradle': line 7",
            "Build file '/opt/invented/init.gradle': line 1",
            "BUILD SUCCESSFUL in 4s",
        ]

    def test_the_command_runs_gradle_help_in_android(self):
        self.poser_gradlew()
        self.todo.execute = FauxExecuteSortie(0, [])
        sortie = self.jouer("_mobile_gradle_warnings")
        ((commande, kw),) = self.todo.execute.commandes
        dossier = self.racine / mobile_uia.APP_MOBILE / "android"
        self.assertEqual(
            f"cd {shlex.quote(str(dossier))} && "
            "./gradlew help --warning-mode all",
            commande,
        )
        self.assertIs(False, kw.get("source_erplibre"))
        self.assertIs(True, kw.get("return_status_and_output"))
        self.assertIn("rien n'est compilé", sortie)
        self.assertIn("Rapport Gradle affiché", sortie)
        self.assertIn("Aucun usage déprécié situé", sortie)

    def test_missing_gradlew_is_said_and_nothing_runs(self):
        sortie = self.jouer("_mobile_gradle_warnings")
        self.assertIn("Aucun wrapper Gradle", sortie)
        self.assertIn("erplibre_home_mobile/android/gradlew manque", sortie)
        self.assertEqual([], self.todo.execute.commandes)

    def test_ctrl_c_returns_to_the_menu(self):
        self.poser_gradlew()

        def interrompre(commande, **kw):
            raise KeyboardInterrupt

        self.todo.execute.exec_command_live = interrompre
        sortie = self.jouer("_mobile_gradle_warnings")
        self.assertIn("Rapport Gradle interrompu (Ctrl+C)", sortie)
        self.assertNotIn("Rapport Gradle affiché", sortie)
        self.assertNotIn("a échoué", sortie)

    def test_a_failure_names_its_code_and_counts_nothing(self):
        self.poser_gradlew()
        base = self.racine / mobile_uia.APP_MOBILE
        self.todo.execute = FauxExecuteSortie(1, self.sortie_gradle(base))
        sortie = self.jouer("_mobile_gradle_warnings")
        self.assertIn("Gradle a échoué avec le code 1", sortie)
        self.assertIn("npm ci", sortie)
        self.assertNotIn("Usages dépréciés situés", sortie)

    def test_located_usages_are_counted_by_file(self):
        self.poser_gradlew()
        base = self.racine / mobile_uia.APP_MOBILE
        self.todo.execute = FauxExecuteSortie(0, self.sortie_gradle(base))
        todo_i18n._current_lang = "en"
        sortie = self.jouer("_mobile_gradle_warnings")
        self.assertIn("Deprecated usages located: 5, in 4 file(s):", sortie)
        lignes = [ligne.strip() for ligne in sortie.splitlines()]
        debut = lignes.index("Deprecated usages located: 5, in 4 file(s):")
        self.assertEqual(
            [
                "2  node_modules/@invented/plugin/android/build.gradle",
                "1  /opt/invented/init.gradle",
                "1  android/app/build.gradle",
                "1  android/invented.variables.gradle",
            ],
            lignes[debut + 1 : debut + 5],
        )

    def test_by_file_ignores_lines_that_locate_nothing(self):
        self.assertEqual(
            [],
            mobile_gradle.by_file(
                [
                    "Deprecated Gradle features were used in this build.",
                    "Build file 'x.gradle' line: 3",
                ],
                self.racine,
            ),
        )


if __name__ == "__main__":
    unittest.main()
