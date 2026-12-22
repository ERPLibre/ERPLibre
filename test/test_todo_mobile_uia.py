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
- un scénario qui écrit — sur le serveur ou sur le téléphone — ne part
  que sur un oui, Entrée refuse, et la confirmation nomme ce que chacun
  écrit ; le scénario en lecture seule ne demande rien ;
- le scénario semi-automatique de la carte NFC n'entre dans aucun run
  sans nom ; sa commande dit qu'une personne tient une carte de test
  réécrite, loin du téléphone jusqu'à la consigne, et que le scénario
  attend d'abord Entrée ; elle ne part que sur un oui, n'allume
  UIA_NFC_CARD que pour son propre processus, sans écrire le fichier de
  configuration, et run.py lit son entrée sur le terminal du TODO ;
- les clés du clavardage et du banc s'écrivent par le même menu ; un
  secret se tape par getpass et ne s'affiche jamais, ni à la relecture ni
  dans la confirmation ;
- chaque lancement de run.py, --list compris, porte UIA_LANG à la langue
  du TODO, qui l'emporte sur une UIA_LANG héritée ;
- run.py absent, application absente : une ligne, et rien ne part ;
- chaque code de sortie a sa ligne ; Ctrl+C revient au menu ;
- un UIA_CONFIG relatif se lit depuis le dépôt de l'application, comme
  run.py ; une ligne sans `=` est nommée et rien n'est réécrit ;
- une écriture interrompue laisse l'ancien fichier entier ;
- le rapport Gradle : sa ligne de commande dans `android/`, gradlew absent
  dit en une ligne, Ctrl+C revient au menu, le code de sortie a sa ligne
  et les usages situés se comptent par fichier ;
- la vérification des types : `npm run typecheck` dans le dépôt de
  l'application, rien ne part sans le script dans package.json ni sans
  node_modules, Ctrl+C revient au menu, le code de sortie a sa ligne.
"""

import contextlib
import io
import json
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
from script.todo import textual_setup  # noqa: E402
from script.todo import todo_i18n  # noqa: E402
from script.todo import todo_journal  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

ADB = "/opt/invented/platform-tools/adb"
SERIE_A = "UIATEST0001"
SERIE_B = "UIATEST0002"
SERVEUR = "https://sync.example.com"
SERVEUR_CHAT = "https://chat.example.com"
MOT_DE_PASSE_SOI = "invented-self-secret"
MOT_DE_PASSE_PAIR = "invented-peer-secret"
LIEN_NTFY = "erplibre-ntfy:setup?v=1&token=inventedtoken"
SECRETS = (MOT_DE_PASSE_SOI, MOT_DE_PASSE_PAIR, LIEN_NTFY)
#: Une configuration complète du clavardage et du banc, valeurs inventées.
CLAVARDAGE = {
    "UIA_CHAT_SERVER": SERVEUR_CHAT,
    "UIA_CHAT_DB": "invented_db",
    "UIA_SELF_LOGIN": "invented_self",
    "UIA_SELF_PASSWORD": MOT_DE_PASSE_SOI,
    "UIA_PEER_LOGIN": "invented_peer",
    "UIA_PEER_PASSWORD": MOT_DE_PASSE_PAIR,
    "UIA_NTFY_LINK": LIEN_NTFY,
}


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

    def jouer(self, action, reponses=(), appareils=(), adb=ADB, secrets=()):
        """La sortie de l'action, `reponses` servant input() et `secrets`
        getpass ; le double de getpass reste dans self.getpass."""
        with contextlib.ExitStack() as pile:
            pile.enter_context(
                mock.patch.object(mobile_adb, "adb_path", return_value=adb)
            )
            pile.enter_context(
                mock.patch.object(mobile_adb, "devices", return_value=list(appareils))
            )
            pile.enter_context(mock.patch("builtins.input", side_effect=list(reponses)))
            self.getpass = pile.enter_context(
                mock.patch.object(
                    mobile_menu.getpass, "getpass", side_effect=list(secrets)
                )
            )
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
        sortie = self.jouer("_mobile_uia_configure", (SERVEUR, "Projet test", ""))
        self.assertIn(str(self.config()), sortie)
        self.assertEqual(
            {"UIA_SYNC_SERVER": SERVEUR, "UIA_SYNC_PROJECT": "Projet test"},
            mobile_uia.read_file(self.config()),
        )
        # Entrée garde les valeurs, « - » vide le projet.
        self.jouer("_mobile_uia_configure", ("", "-", "n"))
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
            sortie = self.jouer("_mobile_uia_configure", ("", "", ""))
        self.assertIn("UIA_SYNC_SERVER l'emporte", sortie)

    def test_the_menu_entry_shows_the_card_key_without_asking_it(self):
        self.config().parent.mkdir(parents=True, exist_ok=True)
        self.config().write_text("UIA_NFC_CARD=1\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"UIA_NFC_CARD": "0"}):
            sortie = self.jouer("_mobile_uia_configure", (SERVEUR, "", "n"))
        self.assertIn("UIA_NFC_CARD=1", sortie)
        self.assertIn("UIA_NFC_CARD l'emporte", sortie)
        self.assertEqual("1", mobile_uia.read_file(self.config())["UIA_NFC_CARD"])

    def chat_inputs(self):
        """Les réponses input() de Configurer, clés du clavardage comprises,
        dans l'ordre de CLES_CLAVARDAGE ; les secrets passent par getpass."""
        reponses = {
            "UIA_CHAT_SERVER": SERVEUR_CHAT,
            "UIA_CHAT_DB": "invented_db",
            "UIA_CHAT_LABEL": "",
            "UIA_CHAT_CHANNEL": "42",
            "UIA_SELF_LOGIN": "invented_self",
            "UIA_PEER_LOGIN": "invented_peer",
            "UIA_CHAT_WAIT_HOURLY": "",
            "UIA_BENCH_SETUP": "1",
            "UIA_ALLOW_HTTP": "0",
        }
        return [
            reponses[c]
            for c in mobile_uia.CLES_CLAVARDAGE
            if c not in mobile_uia.SECRETS
        ]

    def test_the_menu_entry_saves_the_chat_keys_and_hides_the_secrets(self):
        sortie = self.jouer(
            "_mobile_uia_configure",
            (SERVEUR, "", "o", *self.chat_inputs()),
            secrets=(MOT_DE_PASSE_SOI, MOT_DE_PASSE_PAIR, LIEN_NTFY),
        )
        valeurs = mobile_uia.read_file(self.config())
        self.assertEqual(
            {
                "UIA_SYNC_SERVER": SERVEUR,
                "UIA_SYNC_PROJECT": "",
                **CLAVARDAGE,
                "UIA_CHAT_LABEL": "",
                "UIA_CHAT_CHANNEL": "42",
                "UIA_CHAT_WAIT_HOURLY": "",
                "UIA_BENCH_SETUP": "1",
                "UIA_ALLOW_HTTP": "0",
            },
            valeurs,
        )
        self.assertEqual(0o600, stat.S_IMODE(os.stat(self.config()).st_mode))
        # Une ligne d'aide par clé, dans la langue du menu.
        self.assertIn("pour les connexions JSON-RPC du PC", sortie)
        self.assertIn("erplibre-ntfy:", sortie)
        self.assertEqual(3, self.getpass.call_count)
        # Entrée garde tout : chaque secret se relit masqué, jamais en clair,
        # ni dans les valeurs montrées ni dans les invites de getpass.
        sortie = self.jouer(
            "_mobile_uia_configure",
            ("", "", "o", *[""] * 9),
            secrets=("", "", ""),
        )
        self.assertIn("UIA_SELF_PASSWORD=***", sortie)
        self.assertIn("UIA_NTFY_LINK=***", sortie)
        self.assertIn("UIA_CHAT_DB=invented_db", sortie)
        invites = " ".join(str(c) for c in self.getpass.call_args_list)
        self.assertIn("[***]", invites)
        for secret in SECRETS:
            self.assertNotIn(secret, sortie)
            self.assertNotIn(secret, invites)
            self.assertNotIn("token=inventedtoken", sortie)
        self.assertEqual(valeurs, mobile_uia.read_file(self.config()))

    def test_without_the_chat_question_no_chat_key_is_written(self):
        self.jouer("_mobile_uia_configure", (SERVEUR, "", ""))
        self.assertEqual(
            {"UIA_SYNC_SERVER": SERVEUR, "UIA_SYNC_PROJECT": ""},
            mobile_uia.read_file(self.config()),
        )
        self.getpass.assert_not_called()

    def test_a_refused_chat_value_saves_nothing_and_echoes_no_secret(self):
        for cle, mauvaise in (
            ("UIA_CHAT_SERVER", "chat.example.com"),
            ("UIA_CHAT_CHANNEL", "zero"),
            ("UIA_BENCH_SETUP", "peut-être"),
            ("UIA_NTFY_LINK", "https://ntfy.example.com/invented-topic"),
            ("UIA_NTFY_LINK", "erplibre-ntfy:invented"),
        ):
            with self.subTest(cle=cle):
                reponses = dict(
                    zip(
                        [
                            c
                            for c in mobile_uia.CLES_CLAVARDAGE
                            if c not in mobile_uia.SECRETS
                        ],
                        self.chat_inputs(),
                    )
                )
                secrets = {
                    "UIA_SELF_PASSWORD": MOT_DE_PASSE_SOI,
                    "UIA_PEER_PASSWORD": MOT_DE_PASSE_PAIR,
                    "UIA_NTFY_LINK": LIEN_NTFY,
                }
                (secrets if cle in secrets else reponses)[cle] = mauvaise
                sortie = self.jouer(
                    "_mobile_uia_configure",
                    (SERVEUR, "", "o", *reponses.values()),
                    secrets=list(secrets.values()),
                )
                self.assertIn(cle, sortie)
                self.assertIn("rien n'est enregistré", sortie)
                self.assertFalse(self.config().exists())
                if cle in secrets:
                    self.assertNotIn(mauvaise, sortie)
                if cle == "UIA_NTFY_LINK":
                    self.assertIn("erplibre-ntfy:setup?", sortie)

    def test_each_chat_key_has_its_help_and_each_refusal_its_message(self):
        self.assertEqual(
            set(mobile_uia.CLES_CLAVARDAGE), set(mobile_menu.AIDES_CLAVARDAGE)
        )
        self.assertEqual({"url", "integer", "flag", "ntfy"}, set(mobile_menu.REFUS))
        # Vide est un choix valide, qui retire l'application du banc.
        self.assertIn(
            "bench_setup adds no application",
            mobile_menu.AIDES_CLAVARDAGE["UIA_CHAT_SERVER"],
        )

    def test_secrets_flags_and_values_follow_the_app(self):
        self.assertEqual("***", mobile_uia.shown("UIA_PEER_PASSWORD", "x"))
        self.assertEqual("", mobile_uia.shown("UIA_SELF_PASSWORD", ""))
        self.assertEqual("invented_db", mobile_uia.shown("UIA_CHAT_DB", "invented_db"))
        for cle, valeur, raison in (
            ("UIA_CHAT_SERVER", SERVEUR_CHAT, None),
            ("UIA_CHAT_SERVER", "", None),
            ("UIA_CHAT_SERVER", "chat.example.com", "url"),
            ("UIA_SYNC_SERVER", "sync.example.com", "url"),
            ("UIA_CHAT_CHANNEL", "12", None),
            ("UIA_CHAT_CHANNEL", "0", "integer"),
            ("UIA_CHAT_CHANNEL", "-3", "integer"),
            ("UIA_BENCH_SETUP", "1", None),
            ("UIA_BENCH_SETUP", "oui", None),
            ("UIA_ALLOW_HTTP", "", None),
            ("UIA_CHAT_WAIT_HOURLY", "2", "flag"),
            ("UIA_NFC_CARD", "oui", None),
            ("UIA_NFC_CARD", "peut-etre", "flag"),
            ("UIA_NTFY_LINK", LIEN_NTFY, None),
            ("UIA_NTFY_LINK", "https://ntfy.example.com/t", "ntfy"),
            # Configurer de bench_setup ne prend que le lien setup? entier.
            ("UIA_NTFY_LINK", "erplibre-ntfy:invented?v=1", "ntfy"),
            ("UIA_NTFY_LINK", "erplibre-ntfy:setup", "ntfy"),
            ("UIA_CHAT_DB", "n'importe quoi", None),
        ):
            with self.subTest(cle=cle, valeur=valeur):
                self.assertEqual(raison, mobile_uia.invalid(cle, valeur))
        self.assertEqual("erplibre-ntfy:setup?", mobile_uia.PREFIXE_NTFY)
        self.assertTrue(mobile_uia.is_on("Yes"))
        self.assertFalse(mobile_uia.is_on("0"))
        # UIA_CHAT_SERVER retombe sur UIA_SYNC_SERVER, comme chat_config.
        self.assertEqual(
            SERVEUR, mobile_uia.chat_server({"UIA_SYNC_SERVER": SERVEUR})
        )
        self.assertEqual(
            ("UIA_CHAT_DB", "UIA_PEER_PASSWORD"),
            mobile_uia.chat_missing(
                {
                    "UIA_SYNC_SERVER": SERVEUR,
                    "UIA_SELF_LOGIN": "s",
                    "UIA_SELF_PASSWORD": "p",
                    "UIA_PEER_LOGIN": "q",
                }
            ),
        )
        # application_du_banc lit UIA_CHAT_SERVER sans repli.
        self.assertEqual(
            ("UIA_CHAT_SERVER", "UIA_SELF_LOGIN"),
            mobile_uia.bench_missing({"UIA_SYNC_SERVER": SERVEUR}),
        )
        self.assertEqual((), mobile_uia.bench_missing(CLAVARDAGE))
        # Les vérifications qui la suivent lisent chat_config, repli
        # compris : sans UIA_CHAT_SERVER, elles écrivent sur le compte du
        # serveur de synchro, si le login est réglé.
        sync_http = "http://sync.example.com"
        repli = {"UIA_SYNC_SERVER": sync_http, "UIA_SELF_LOGIN": "s"}
        self.assertEqual(sync_http, mobile_uia.bench_fallback(repli))
        self.assertEqual("", mobile_uia.bench_fallback({"UIA_SYNC_SERVER": SERVEUR}))
        self.assertEqual("", mobile_uia.bench_fallback(CLAVARDAGE))
        self.assertTrue(mobile_uia.http_option({**repli, "UIA_ALLOW_HTTP": "1"}))
        self.assertFalse(mobile_uia.http_option(repli))
        self.assertFalse(
            mobile_uia.http_option(
                {**repli, "UIA_CHAT_SERVER": SERVEUR_CHAT, "UIA_ALLOW_HTTP": "1"}
            )
        )
        self.assertTrue(
            mobile_uia.http_option(
                {"UIA_CHAT_SERVER": " http://chat.example.com", "UIA_ALLOW_HTTP": "1"}
            )
        )


class LaLigneDeCommande(unittest.TestCase):
    def test_each_scenario_with_and_without_serial(self):
        for scenarios in (
            [mobile_uia.LECTURE_SEULE],
            [mobile_uia.CREE_ET_SYNCHRONISE],
            [mobile_uia.ETOILES],
            [mobile_uia.CLAVARDAGE],
            [mobile_uia.BANC],
            [mobile_uia.NFC_UI],
            [mobile_uia.NFC_CARD],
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
        self.assertTrue(mobile_uia.writes(["chat_push"]))
        self.assertTrue(mobile_uia.writes(["bench_setup"]))
        self.assertTrue(mobile_uia.writes([]))
        self.assertTrue(mobile_uia.writes(["nfc_ui"]))
        self.assertTrue(mobile_uia.writes(["nfc_card"]))
        # Tous, sauf le semi-automatique, que run.py ne lance que nommé.
        self.assertEqual(
            [
                "create_and_sync",
                "sync_stars",
                "chat_push",
                "bench_setup",
                "nfc_ui",
                "qr_generate",
                "note_share",
                "maps",
            ],
            mobile_uia.writers([]),
        )
        self.assertEqual(["nfc_card"], mobile_uia.writers(["nfc_card"]))
        self.assertEqual(
            ["chat_push"],
            mobile_uia.writers([mobile_uia.LECTURE_SEULE, "chat_push"]),
        )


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

    def test_chat_push_names_its_server_posts_and_hides_the_secrets(self):
        run = self.poser_run_py()
        mobile_uia.write_file(self.racine, self.config(), CLAVARDAGE)
        sortie = self.jouer(
            "_mobile_uia_chat", ("",), appareils=[appareil(SERIE_A)]
        )
        self.assertIn(f"Serveur du clavardage : {SERVEUR_CHAT}", sortie)
        self.assertIn("invented_peer", sortie)
        self.assertIn("publie des messages", sortie)
        self.assertIn("réglages du téléphone", sortie)
        self.assertIn("« Marquer lu » ne l'est pas", sortie)
        self.assertIn("discuss.channel.channel_get", sortie)
        self.assertIn("conversation directe avec invented_self", sortie)
        self.assertNotIn("vers ce serveur", sortie)
        self.assertNotIn("bench_setup", sortie)
        self.assertIn("Tests annulés", sortie)
        self.assertEqual([], self.todo.execute.commandes)
        for secret in SECRETS:
            self.assertNotIn(secret, sortie)
        self.jouer("_mobile_uia_chat", ("o",), appareils=[appareil(SERIE_A)])
        self.assertEqual(
            self.attendue(run, "chat_push", "--serial", SERIE_A),
            self.commande(),
        )

    def test_chat_push_with_a_channel_creates_no_direct_chat(self):
        self.poser_run_py()
        mobile_uia.write_file(
            self.racine,
            self.config(),
            {**CLAVARDAGE, mobile_uia.CANAL: "12"},
        )
        sortie = self.jouer(
            "_mobile_uia_chat", ("",), appareils=[appareil(SERIE_A)]
        )
        self.assertIn("publie des messages", sortie)
        self.assertNotIn("channel_get", sortie)

    def test_chat_push_names_the_missing_keys(self):
        self.poser_run_py()
        mobile_uia.write_file(
            self.racine, self.config(), {mobile_uia.SERVEUR: SERVEUR}
        )
        sortie = self.jouer(
            "_mobile_uia_chat", ("",), appareils=[appareil(SERIE_A)]
        )
        self.assertIn(f"Serveur du clavardage : {SERVEUR}", sortie)
        self.assertIn("UIA_CHAT_DB, UIA_SELF_LOGIN", sortie)
        self.assertIn("chaque vérification est ignorée", sortie)
        self.assertNotIn("publie des messages", sortie)

    def test_bench_setup_names_the_phone_application(self):
        run = self.poser_run_py()
        mobile_uia.write_file(self.racine, self.config(), CLAVARDAGE)
        sortie = self.jouer(
            "_mobile_uia_bench", ("",), appareils=[appareil(SERIE_A)]
        )
        self.assertIn("UIA_BENCH_SETUP", sortie)
        self.assertIn("n'écrit rien", sortie)
        self.assertEqual([], self.todo.execute.commandes)
        mobile_uia.write_file(
            self.racine, self.config(), {"UIA_BENCH_SETUP": "1"}
        )
        sortie = self.jouer(
            "_mobile_uia_bench", ("o",), appareils=[appareil(SERIE_A)]
        )
        self.assertIn("ajoute sur le téléphone l'application", sortie)
        self.assertIn(SERVEUR_CHAT, sortie)
        self.assertIn("invented_self", sortie)
        self.assertIn("colle le lien ntfy", sortie)
        self.assertNotIn("Autoriser http", sortie)
        self.assertNotIn("Serveur de synchro", sortie)
        for secret in SECRETS:
            self.assertNotIn(secret, sortie)
        self.assertEqual(
            self.attendue(run, "bench_setup", "--serial", SERIE_A),
            self.commande(),
        )

    def test_bench_setup_names_the_global_http_option(self):
        self.poser_run_py()
        http = "http://chat.example.com"
        mobile_uia.write_file(
            self.racine,
            self.config(),
            {**CLAVARDAGE, "UIA_CHAT_SERVER": http, "UIA_BENCH_SETUP": "1"},
        )
        sortie = self.jouer(
            "_mobile_uia_bench", ("",), appareils=[appareil(SERIE_A)]
        )
        self.assertIn(http, sortie)
        self.assertNotIn("Autoriser http", sortie)
        mobile_uia.write_file(
            self.racine, self.config(), {"UIA_ALLOW_HTTP": "1"}
        )
        sortie = self.jouer(
            "_mobile_uia_bench", ("",), appareils=[appareil(SERIE_A)]
        )
        self.assertIn("« Autoriser http »", sortie)
        self.assertIn("Options › Synchronisation Odoo", sortie)
        self.assertIn("toute l'application", sortie)
        self.assertIn("colle le lien ntfy", sortie)
        self.assertEqual([], self.todo.execute.commandes)

    def test_bench_setup_names_the_missing_keys(self):
        self.poser_run_py()
        # Sans UIA_SELF_LOGIN, aucune ligne d'application ne répond aux
        # vérifications suivantes : rien n'est écrit, même en http.
        mobile_uia.write_file(
            self.racine,
            self.config(),
            {
                mobile_uia.SERVEUR: "http://sync.example.com",
                "UIA_NTFY_LINK": LIEN_NTFY,
                "UIA_ALLOW_HTTP": "1",
                "UIA_BENCH_SETUP": "1",
            },
        )
        sortie = self.jouer(
            "_mobile_uia_bench", ("",), appareils=[appareil(SERIE_A)]
        )
        self.assertIn("UIA_CHAT_SERVER, UIA_SELF_LOGIN", sortie)
        self.assertIn("l'application n'est pas ajoutée", sortie)
        self.assertNotIn("ajoute sur le téléphone", sortie)
        self.assertNotIn(" pour ,", sortie)
        self.assertNotIn("colle le lien ntfy", sortie)
        self.assertNotIn("Autoriser http", sortie)
        self.assertNotIn(LIEN_NTFY, sortie)
        self.assertEqual([], self.todo.execute.commandes)

    def test_bench_setup_names_what_it_writes_on_the_sync_server(self):
        self.poser_run_py()
        sync_http = "http://sync.example.com"
        config = {k: v for k, v in CLAVARDAGE.items() if k != "UIA_CHAT_SERVER"}
        mobile_uia.write_file(
            self.racine,
            self.config(),
            {
                **config,
                mobile_uia.SERVEUR: sync_http,
                "UIA_ALLOW_HTTP": "1",
                "UIA_BENCH_SETUP": "1",
            },
        )
        sortie = self.jouer(
            "_mobile_uia_bench", ("",), appareils=[appareil(SERIE_A)]
        )
        self.assertIn("UIA_CHAT_SERVER manquent", sortie)
        self.assertIn("l'application n'est pas ajoutée", sortie)
        self.assertNotIn("ajoute sur le téléphone", sortie)
        self.assertIn(f"passent tout de même sur {sync_http}", sortie)
        self.assertIn("invented_self", sortie)
        self.assertIn("colle le lien ntfy", sortie)
        self.assertIn("« Autoriser http »", sortie)
        self.assertIn("toute l'application", sortie)
        for secret in SECRETS:
            self.assertNotIn(secret, sortie)
        self.assertEqual([], self.todo.execute.commandes)

    def test_bench_setup_without_a_link_pastes_none(self):
        self.poser_run_py()
        config = {k: v for k, v in CLAVARDAGE.items() if k != "UIA_NTFY_LINK"}
        mobile_uia.write_file(
            self.racine, self.config(), {**config, "UIA_BENCH_SETUP": "1"}
        )
        sortie = self.jouer(
            "_mobile_uia_bench", ("",), appareils=[appareil(SERIE_A)]
        )
        self.assertIn("ajoute sur le téléphone l'application", sortie)
        self.assertIn("UIA_NTFY_LINK est vide", sortie)
        self.assertNotIn("colle le lien ntfy", sortie)

    def test_every_scenario_names_what_each_one_writes(self):
        self.poser_run_py()
        mobile_uia.write_file(
            self.racine,
            self.config(),
            {mobile_uia.SERVEUR: SERVEUR, **CLAVARDAGE},
        )
        sortie = self.jouer("_mobile_uia_all", ("",), appareils=[appareil(SERIE_A)])
        self.assertIn("vers ce serveur", sortie)
        self.assertIn("chat_push", sortie)
        self.assertIn("bench_setup", sortie)
        self.assertIn("n'écrit rien", sortie)
        for secret in SECRETS:
            self.assertNotIn(secret, sortie)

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


class LeSemiAutomatique(Base):
    """TODO › Exécution › Mobile › Tests semi-automatiques (carte NFC)."""

    def lancement(self):
        """(commande, options) de l'unique lancement retenu."""
        ((commande, kw),) = self.todo.execute.commandes
        self.assertIs(False, kw.get("source_erplibre"))
        return commande, kw

    def attendue(self, run):
        dossier = self.racine / mobile_uia.APP_MOBILE
        argv = [sys.executable, str(run), "nfc_card", "--serial", SERIE_A]
        return f"cd {shlex.quote(str(dossier))} && {shlex.join(argv)}"

    def test_the_card_scenarios_are_never_in_a_normal_run(self):
        self.assertEqual(("nfc_card", "nfc_read_actions"), mobile_uia.SEMI_AUTO)
        self.assertNotIn("nfc_card", mobile_uia.writers([]))
        self.assertNotIn("nfc_read_actions", mobile_uia.writers([]))
        self.poser_run_py()
        for action in (
            "_mobile_uia_history",
            "_mobile_uia_create_and_sync",
            "_mobile_uia_stars",
            "_mobile_uia_chat",
            "_mobile_uia_bench",
            "_mobile_uia_all",
        ):
            with self.subTest(action=action):
                self.todo.execute = FauxExecute()
                sortie = self.jouer(action, ("o",), appareils=[appareil(SERIE_A)])
                commande, kw = self.lancement()
                self.assertNotIn("nfc_card", commande)
                self.assertNotIn("nfc_read_actions", commande)
                self.assertEqual({"UIA_LANG": "fr"}, kw["new_env"])
                self.assertNotIn("carte NFC de test", sortie)
        # Tous les scénarios : run.py sans nom, et chaque scénario qui
        # écrit sur le téléphone le dit.
        sortie = self.jouer("_mobile_uia_all", ("",), appareils=[appareil(SERIE_A)])
        self.assertIn("nfc_ui : crée un modèle de carte NFC", sortie)
        self.assertIn("qr_generate : ajoute des lignes « QR généré »", sortie)
        self.assertIn("note_share : crée une note sur le téléphone", sortie)
        self.assertIn("maps : change la source de carte active", sortie)
        self.assertNotIn("nfc_read_actions", sortie)
        self.assertEqual([], self.todo.execute.commandes[1:])

    def test_what_each_nfc_scenario_writes(self):
        self.assertEqual("phone", mobile_uia.ECRIT["nfc_ui"])
        self.assertEqual("card", mobile_uia.ECRIT["nfc_card"])
        self.assertEqual("card", mobile_uia.ECRIT["nfc_read_actions"])
        for nom in ("qr_generate", "note_share", "maps"):
            with self.subTest(nom=nom):
                self.assertEqual("phone", mobile_uia.ECRIT[nom])
        self.assertEqual(set(mobile_uia.ECRIVENT), set(mobile_uia.ECRIT))
        self.assertEqual("UIA_NFC_CARD", mobile_uia.CARTE_NFC_ACTIVE)
        self.assertEqual(60, mobile_uia.DELAI_CARTE)

    def test_the_environment_of_one_run(self):
        self.assertEqual(
            {"PYTHONUNBUFFERED": "1"}, mobile_uia.semi_auto_env(False)
        )
        self.assertEqual(
            {"PYTHONUNBUFFERED": "1", "UIA_NFC_CARD": "1"},
            mobile_uia.semi_auto_env(True),
        )

    def test_a_refused_confirmation_runs_nothing(self):
        self.poser_run_py()
        mobile_uia.write_file(
            self.racine, self.config(), {mobile_uia.CARTE_NFC_ACTIVE: "1"}
        )
        for reponse in ("", "n"):
            with self.subTest(reponse=reponse):
                sortie = self.jouer(
                    "_mobile_uia_semi_auto",
                    ("1", reponse),
                    appareils=[appareil(SERIE_A)],
                )
                self.assertIn("une personne tient une carte NFC de test", sortie)
                self.assertIn("loin du téléphone jusqu'à ce que le terminal", sortie)
                self.assertIn("un choix d'app", sortie)
                self.assertIn("attend d'abord la touche Entrée", sortie)
                self.assertIn("au dos du téléphone 60 s au plus", sortie)
                self.assertIn("la carte est réécrite", sortie)
                self.assertIn("jamais verrouillée ni effacée", sortie)
                self.assertIn("Tests annulés", sortie)
                self.assertEqual([], self.todo.execute.commandes)

    def test_the_flag_on_runs_the_card_scenario_by_name(self):
        run = self.poser_run_py()
        mobile_uia.write_file(
            self.racine, self.config(), {mobile_uia.CARTE_NFC_ACTIVE: "1"}
        )
        avant = self.config().read_text()
        self.todo.execute = FauxExecute(code=1)
        # Une seule réponse : aucune question sur la clé, déjà allumée.
        sortie = self.jouer(
            "_mobile_uia_semi_auto", ("1", "o"), appareils=[appareil(SERIE_A)]
        )
        commande, kw = self.lancement()
        self.assertEqual(self.attendue(run), commande)
        self.assertEqual(
            {"UIA_LANG": "fr", "PYTHONUNBUFFERED": "1"}, kw["new_env"]
        )
        self.assertIn("une vérification a échoué", sortie)
        self.assertEqual(avant, self.config().read_text())

    def test_the_flag_from_the_environment_counts(self):
        run = self.poser_run_py()
        with mock.patch.dict(os.environ, {"UIA_NFC_CARD": " Oui "}):
            self.jouer(
                "_mobile_uia_semi_auto", ("1", "o"), appareils=[appareil(SERIE_A)]
            )
        commande, kw = self.lancement()
        self.assertEqual(self.attendue(run), commande)
        self.assertNotIn("UIA_NFC_CARD", kw["new_env"])

    def test_the_flag_off_is_turned_on_for_this_run_only(self):
        run = self.poser_run_py()
        sortie = self.jouer(
            "_mobile_uia_semi_auto", ("1", "o", "o"), appareils=[appareil(SERIE_A)]
        )
        self.assertIn("UIA_NFC_CARD ne vaut pas 1", sortie)
        self.assertIn("UIA_NFC_CARD=1 pour ce lancement seulement", sortie)
        commande, kw = self.lancement()
        self.assertEqual(self.attendue(run), commande)
        self.assertEqual(
            {"UIA_LANG": "fr", "PYTHONUNBUFFERED": "1", "UIA_NFC_CARD": "1"},
            kw["new_env"],
        )
        self.assertIn("rien n'a échoué", sortie)
        # Le fichier de configuration n'est ni créé ni réécrit.
        self.assertFalse(self.config().exists())

    def test_the_flag_off_and_no_override_runs_nothing(self):
        self.poser_run_py()
        mobile_uia.write_file(
            self.racine, self.config(), {mobile_uia.CARTE_NFC_ACTIVE: "0"}
        )
        avant = self.config().read_text()
        for reponse in ("", "n"):
            with self.subTest(reponse=reponse):
                sortie = self.jouer(
                    "_mobile_uia_semi_auto",
                    ("1", "o", reponse),
                    appareils=[appareil(SERIE_A)],
                )
                self.assertIn("nfc_card ignorerait chaque vérification", sortie)
                self.assertIn("Tests annulés", sortie)
                self.assertEqual([], self.todo.execute.commandes)
                self.assertEqual(avant, self.config().read_text())

    def test_the_prompts_in_english(self):
        todo_i18n._current_lang = "en"
        self.poser_run_py()
        sortie = self.jouer(
            "_mobile_uia_semi_auto", ("1", "o", ""), appareils=[appareil(SERIE_A)]
        )
        self.assertIn("a person holds a test NFC card", sortie)
        self.assertIn("away from the phone until the terminal says", sortie)
        self.assertIn("first waits for Enter", sortie)
        self.assertIn("waits up to 60 s", sortie)
        self.assertIn("never locked nor erased", sortie)
        self.assertIn("UIA_NFC_CARD is not 1", sortie)
        self.assertIn("Tests cancelled.", sortie)

    def test_the_read_actions_scenario_is_chosen_by_its_number(self):
        run = self.poser_run_py()
        mobile_uia.write_file(
            self.racine, self.config(), {mobile_uia.CARTE_NFC_ACTIVE: "1"}
        )
        sortie = self.jouer(
            "_mobile_uia_semi_auto", ("2", "o"), appareils=[appareil(SERIE_A)]
        )
        self.assertIn("1. nfc_card : écrit un texte sur la carte", sortie)
        self.assertIn("2. nfc_read_actions : écrit un réseau Wi-Fi", sortie)
        self.assertIn(
            "nfc_read_actions : la carte est réécrite avec un réseau Wi-Fi", sortie
        )
        self.assertIn("nfc_read_actions : semi-automatique", sortie)
        self.assertNotIn("nfc_card : la carte est réécrite", sortie)
        commande, kw = self.lancement()
        dossier = self.racine / mobile_uia.APP_MOBILE
        argv = [sys.executable, str(run), "nfc_read_actions", "--serial", SERIE_A]
        self.assertEqual(
            f"cd {shlex.quote(str(dossier))} && {shlex.join(argv)}", commande
        )
        self.assertEqual({"UIA_LANG": "fr", "PYTHONUNBUFFERED": "1"}, kw["new_env"])

    def test_the_read_actions_flag_off_names_it(self):
        self.poser_run_py()
        sortie = self.jouer(
            "_mobile_uia_semi_auto", ("2", "o", ""), appareils=[appareil(SERIE_A)]
        )
        self.assertIn("nfc_read_actions ignorerait chaque vérification", sortie)
        self.assertEqual([], self.todo.execute.commandes)

    def test_no_number_runs_nothing(self):
        self.poser_run_py()
        for reponse in ("", "3", "nfc_card"):
            with self.subTest(reponse=reponse):
                sortie = self.jouer(
                    "_mobile_uia_semi_auto", (reponse,), appareils=[appareil(SERIE_A)]
                )
                self.assertIn("Tests annulés", sortie)
                self.assertEqual([], self.todo.execute.commandes)

    def test_ctrl_c_returns_to_the_menu(self):
        self.poser_run_py()

        def interrompre(commande, **kw):
            raise KeyboardInterrupt

        self.todo.execute.exec_command_live = interrompre
        sortie = self.jouer(
            "_mobile_uia_semi_auto", ("1", "o", "o"), appareils=[appareil(SERIE_A)]
        )
        self.assertIn("Tests uiautomator interrompus (Ctrl+C)", sortie)


class LEntreeDuTerminal(Base):
    """run.py lit la touche Entrée sur l'entrée du TODO : _mobile_uia_exec
    passe par le vrai Execute, dont le processus hérite du descripteur 0.

    Un pseudo-terminal remplace ce descripteur le temps du test : le
    processus lancé doit le voir comme un terminal et y lire la ligne que
    le test y a tapée."""

    def setUp(self):
        super().setUp()
        from script.execute.execute import Execute

        self.todo.execute = Execute()
        (self.racine / mobile_uia.APP_MOBILE).mkdir(parents=True)

    def test_the_launched_process_reads_the_todo_terminal(self):
        import pty

        maitre, esclave = pty.openpty()
        self.addCleanup(os.close, maitre)
        sauve = os.dup(0)
        self.addCleanup(os.close, sauve)
        os.dup2(esclave, 0)
        os.close(esclave)
        try:
            os.write(maitre, b"\n")
            lire = (
                "import sys; "
                "print('tty' if sys.stdin.isatty() else 'pas-tty'); "
                "print('lu:' + repr(sys.stdin.readline()))"
            )
            sortie = io.StringIO()
            with contextlib.redirect_stdout(sortie):
                code = self.todo._mobile_uia_exec([sys.executable, "-c", lire])
        finally:
            os.dup2(sauve, 0)
        self.assertEqual(0, code)
        self.assertIn("\ntty\n", sortie.getvalue())
        self.assertIn("lu:'\\n'", sortie.getvalue())


class LaLangue(Base):
    """run.py parle la langue du TODO : UIA_LANG dans l'environnement de
    chacun de ses lancements."""

    def langue_du_lancement(self):
        ((_commande, kw),) = self.todo.execute.commandes
        return kw["new_env"]["UIA_LANG"]

    def test_lang_env(self):
        self.assertEqual("UIA_LANG", mobile_uia.LANGUE)
        self.assertEqual({"UIA_LANG": "fr"}, mobile_uia.lang_env("fr"))
        self.assertEqual({"UIA_LANG": "en"}, mobile_uia.lang_env("en"))
        # Une langue que run.py ne parle pas : son défaut, le français.
        for langue in ("de", "", None):
            with self.subTest(langue=langue):
                self.assertEqual({"UIA_LANG": "fr"}, mobile_uia.lang_env(langue))

    def test_every_launch_carries_the_todo_language(self):
        self.poser_run_py()
        mobile_uia.write_file(
            self.racine, self.config(), {mobile_uia.CARTE_NFC_ACTIVE: "1"}
        )
        for langue, oui in (("fr", "o"), ("en", "y")):
            todo_i18n._current_lang = langue
            for action, reponses, kw in (
                ("_mobile_uia_history", (), {"appareils": [appareil(SERIE_A)]}),
                ("_mobile_uia_all", (oui,), {"appareils": [appareil(SERIE_A)]}),
                (
                    "_mobile_uia_semi_auto",
                    ("1", oui),
                    {"appareils": [appareil(SERIE_A)]},
                ),
                ("_mobile_uia_list", (), {"adb": None}),
            ):
                with self.subTest(langue=langue, action=action):
                    self.todo.execute = FauxExecute()
                    self.jouer(action, reponses, **kw)
                    self.assertEqual(langue, self.langue_du_lancement())

    def test_the_todo_language_wins_over_an_inherited_one(self):
        self.poser_run_py()
        todo_i18n._current_lang = "fr"
        with mock.patch.dict(os.environ, {"UIA_LANG": "en"}):
            self.jouer("_mobile_uia_history", (), appareils=[appareil(SERIE_A)])
        self.assertEqual("fr", self.langue_du_lancement())

    def test_the_configuration_file_is_not_written(self):
        self.poser_run_py()
        todo_i18n._current_lang = "en"
        self.jouer("_mobile_uia_history", (), appareils=[appareil(SERIE_A)])
        self.assertFalse(self.config().exists())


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
                    "[7] 📞 Mobile - Compiler la sonde d'appel (banc)",
                    "── Tests uiautomator ──",
                    "[8] 🗃️ Lancer le test de l'historique des migrations",
                    "[11] 💬 Lancer les notifications du clavardage app fermée"
                    " (écrit sur le serveur)",
                    "[12] 🧪 Lancer la mise en place de l'application du banc"
                    " d'essai (écrit sur le téléphone)",
                    "[14] 🪪 Tests semi-automatiques (carte NFC)",
                    "[16] 📋 Lister les scénarios",
                    "── Diagnostic ──",
                    "[17] 🔧 Avertissements de dépréciation Gradle",
                    "── Banc d'essai ──",
                    "[20] 🧪 Banc d'essai mobile (TUI)",
                    "── Vérifications du code ──",
                    "[36] 🔎 Mobile - Vérifier les types (npm run typecheck)",
                ),
            ),
            (
                "en",
                (
                    "[5] 📜 Show the phone logs",
                    "── Mobile app ──",
                    "[6] 📱 Mobile - Compile and run software",
                    "[7] 📞 Mobile - Compile the call probe (bench)",
                    "── uiautomator tests ──",
                    "[10] ⭐ Run the sync ⭐ checks (writes to the server)",
                    "[11] 💬 Run the chat notifications, app closed"
                    " (writes to the server)",
                    "[12] 🧪 Run the bench application setup"
                    " (writes to the phone)",
                    "[13] ▶️ Run every scenario (writes to the server and the phone)",
                    "[14] 🪪 Semi-automatic tests (NFC card)",
                    "[15] ⚙️ Configure the tests (sync server, project, chat)",
                    "── Diagnostic ──",
                    "[17] 🔧 Gradle deprecation warnings (before a Gradle upgrade)",
                    "── Test bench ──",
                    "[20] 🧪 Mobile test bench (TUI)",
                    "── Code checks ──",
                    "[36] 🔎 Mobile - Check the types (npm run typecheck)",
                ),
            ),
        ):
            with self.subTest(langue=langue):
                todo_i18n._current_lang = langue
                with (
                    mock.patch.object(
                        mobile_menu.click,
                        "prompt",
                        side_effect=["7", "14", "16", "17", "20", "36", "0"],
                    ) as invite,
                    mock.patch.object(TODO, "_menu_header", return_value=""),
                    mock.patch.object(TODO, "_mobile_call_probe_build") as sonde,
                    mock.patch.object(TODO, "_mobile_uia_semi_auto") as semi,
                    mock.patch.object(TODO, "_mobile_uia_list") as lister,
                    mock.patch.object(TODO, "_mobile_gradle_warnings") as gradle,
                    mock.patch.object(TODO, "_mobile_bench_tui") as banc,
                    mock.patch.object(TODO, "_mobile_typecheck") as types,
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    self.assertIs(False, self.todo.prompt_execute_mobile())
                sonde.assert_called_once_with()
                semi.assert_called_once_with()
                lister.assert_called_once_with()
                gradle.assert_called_once_with()
                banc.assert_called_once_with()
                types.assert_called_once_with()
                menu = invite.call_args_list[0][0][0]
                for ligne in lignes:
                    self.assertIn(ligne, menu)


class LeBanc(Base):
    """L'entrée [20] ouvre l'écran du banc dans son propre processus."""

    def lancer(self, textual=True, code=0):
        with (
            mock.patch.object(
                textual_setup, "ensure", return_value=textual
            ) as ensure,
            mock.patch.object(
                todo_journal,
                "lancer_au_terminal",
                return_value=mock.Mock(returncode=code),
            ) as lancer,
        ):
            rendu = self.todo._mobile_bench_tui()
        ensure.assert_called_once_with()
        return rendu, lancer

    def test_the_tui_runs_out_of_process_until_the_end(self):
        rendu, lancer = self.lancer(code=3)
        self.assertEqual(3, rendu)
        lancer.assert_called_once_with(
            [sys.executable, "script/todo/mobile_bench_tui.py"],
            check=False,
            jusqu_au_bout=True,
        )

    def test_without_textual_nothing_runs(self):
        rendu, lancer = self.lancer(textual=False)
        self.assertIsNone(rendu)
        lancer.assert_not_called()

    def test_the_launched_script_exists(self):
        script = Path(mobile_menu.__file__).with_name("mobile_bench_tui.py")
        self.assertTrue(script.is_file(), script)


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


class LaVerificationDesTypes(Base):
    def poser_app(self, scripts=None, node_modules=True, tsc=True):
        """Le dépôt de l'application, son package.json déclarant `scripts`
        (typecheck par défaut), node_modules quand demandé, et son
        .bin/tsc quand demandé aussi."""
        app = self.racine / mobile_uia.APP_MOBILE
        app.mkdir(parents=True)
        if scripts is None:
            scripts = {"typecheck": "tsc -b"}
        (app / "package.json").write_text(json.dumps({"scripts": scripts}))
        if node_modules:
            (app / "node_modules").mkdir()
            if tsc:
                (app / "node_modules" / ".bin").mkdir()
                (app / "node_modules" / ".bin" / "tsc").write_text("")
        return app

    def test_the_command_runs_npm_typecheck_in_the_app(self):
        app = self.poser_app()
        self.todo.execute = FauxExecuteSortie(0, [])
        sortie = self.jouer("_mobile_typecheck")
        ((commande, kw),) = self.todo.execute.commandes
        self.assertEqual(f"cd {shlex.quote(str(app))} && npm run typecheck", commande)
        self.assertIs(False, kw.get("source_erplibre"))
        self.assertIs(True, kw.get("return_status_and_output"))
        self.assertIn("rien n'est construit ni installé", sortie)
        self.assertIn(
            "✓ Aucune erreur de type dans l'application ni dans ses tests.",
            sortie,
        )

    def test_the_exit_code_is_returned(self):
        self.poser_app()
        self.todo.execute = FauxExecuteSortie(0, [])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(0, self.todo._mobile_typecheck())
        self.todo.execute = FauxExecuteSortie(2, [])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(2, self.todo._mobile_typecheck())

    def test_a_failure_names_its_code(self):
        self.poser_app()
        self.todo.execute = FauxExecuteSortie(2, [])
        sortie = self.jouer("_mobile_typecheck")
        self.assertIn("⚠ La vérification des types a échoué avec le code 2", sortie)
        self.assertNotIn("Aucune erreur de type", sortie)

    def test_a_branch_without_the_script_runs_nothing(self):
        self.poser_app(scripts={"build": "vite build"})
        sortie = self.jouer("_mobile_typecheck")
        self.assertIn("⚠ Aucun script typecheck", sortie)
        self.assertIn("erplibre_home_mobile/package.json", sortie)
        self.assertEqual([], self.todo.execute.commandes)

    def test_a_missing_app_runs_nothing(self):
        sortie = self.jouer("_mobile_typecheck")
        self.assertIn("⚠ Aucun script typecheck", sortie)
        self.assertEqual([], self.todo.execute.commandes)

    def test_missing_node_modules_runs_nothing(self):
        self.poser_app(node_modules=False)
        sortie = self.jouer("_mobile_typecheck")
        self.assertIn("⚠ tsc manque dans", sortie)
        self.assertEqual([], self.todo.execute.commandes)

    def test_without_tsc_it_points_at_the_healthcheck_fix(self):
        """Un npm install d'une branche plus ancienne retire tsc : la ligne
        dit que les dépendances ne suivent pas le verrou et nomme la
        résolution du bilan de santé, au lieu de lancer une commande qui
        finirait sur « tsc: not found »."""
        self.poser_app(tsc=False)
        sortie = self.jouer("_mobile_typecheck")
        self.assertIn("erplibre_home_mobile/node_modules/.bin", sortie)
        self.assertIn("ne suivent pas son verrou", sortie)
        self.assertIn(
            "→ 🩺 Bilan de santé › Installer les dépendances npm de l'application mobile",
            sortie,
        )
        self.assertEqual([], self.todo.execute.commandes)

    def test_ctrl_c_returns_to_the_menu(self):
        self.poser_app()

        def interrompre(commande, **kw):
            raise KeyboardInterrupt

        self.todo.execute.exec_command_live = interrompre
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            self.assertIsNone(self.todo._mobile_typecheck())
        self.assertIn("Vérification des types interrompue (Ctrl+C)", sortie.getvalue())
        self.assertNotIn("Aucune erreur de type", sortie.getvalue())
        self.assertNotIn("a échoué", sortie.getvalue())


if __name__ == "__main__":
    unittest.main()
