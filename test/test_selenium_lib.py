#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La logique de SeleniumLib, sans navigateur.

Le pilote et ses éléments sont des simulacres. WebDriverWait est remplacé
par une attente qui évalue sa condition UNE fois : les vraies conditions
de Selenium (expected_conditions) tournent donc contre le simulacre, et un
élément absent ou caché lève TimeoutException comme au bout du délai.
time.sleep, ActionChains et print sont neutralisés. Les fichiers écrits
vont dans un dossier temporaire propre à chaque test.

Les noms, adresses et chemins sont inventés.
"""

import argparse
import base64
import datetime
import itertools
import json
import os
import re
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)

from selenium.common.exceptions import (  # noqa: E402
    ElementClickInterceptedException,
    NoSuchElementException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By  # noqa: E402
from selenium.webdriver.common.keys import Keys  # noqa: E402
from selenium.webdriver.remote.webelement import WebElement  # noqa: E402

from script.selenium import selenium_lib  # noqa: E402

GRILLE = "http://grille.invalid:4444"
SERVEUR = "http://odoo.demo.invalid"


def config_par_defaut(*argv):
    """La configuration que donne fill_parser pour ces arguments."""
    parser = argparse.ArgumentParser()
    selenium_lib.fill_parser(parser)
    return parser.parse_args(["--url", SERVEUR, *argv])


def element(texte="", **attributs):
    """Un WebElement simulé, affiché et actif."""
    ele = mock.MagicMock(spec=WebElement)
    ele.text = texte
    ele.is_displayed.return_value = attributs.pop("affiche", True)
    ele.is_enabled.return_value = True
    ele.configure_mock(**attributs)
    return ele


class AttenteImmediate:
    """Remplace WebDriverWait : évalue la condition une fois et lève
    TimeoutException si elle est fausse. Note chaque délai demandé."""

    def __init__(self, journal, driver, timeout, *args, **kwargs):
        self.driver = driver
        journal.append(timeout)

    def until(self, condition, message=""):
        valeur = condition(self.driver)
        if not valeur:
            raise TimeoutException(message)
        return valeur


class BaseOutil(unittest.TestCase):
    """Un SeleniumLib monté sans __init__, sur un pilote simulé."""

    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="test_selenium_lib_")
        self.addCleanup(shutil.rmtree, self.dossier, True)
        self.print = self.patch(mock.patch("builtins.print"))
        self.sleep = self.patch(mock.patch.object(selenium_lib.time, "sleep"))
        self.delais = []
        self.patch(
            mock.patch.object(
                selenium_lib,
                "WebDriverWait",
                lambda *a, **k: AttenteImmediate(self.delais, *a, **k),
            )
        )
        self.actions = self.patch(
            mock.patch.object(selenium_lib, "ActionChains")
        )

    def patch(self, patcheur):
        objet = patcheur.start()
        self.addCleanup(patcheur.stop)
        return objet

    def outil(self, *argv, version="18.0"):
        outil = selenium_lib.SeleniumLib.__new__(selenium_lib.SeleniumLib)
        outil.config = config_par_defaut(*argv)
        outil.driver = mock.MagicMock()
        outil.defaut_timeout = 60
        outil.odoo_version = version
        outil.wait_human_time = False
        outil.default_download_dir_path = self.dossier
        outil.kdbx = None
        outil.video_recorder = None
        outil.filename_recording = "./screencasts/video_demo.webm"
        outil.dirname_recording = os.path.join(self.dossier, "screencasts")
        return outil

    def dans_le_dossier(self):
        """Place le répertoire courant dans le dossier du test."""
        ancien = os.getcwd()
        os.chdir(self.dossier)
        self.addCleanup(os.chdir, ancien)


class TestConstructeur(BaseOutil):
    def construire(self, *argv):
        self.patch(
            mock.patch.object(
                selenium_lib.tempfile, "mkdtemp", return_value=self.dossier
            )
        )
        return selenium_lib.SeleniumLib(config_par_defaut(*argv))

    def test_lit_la_version_odoo_du_repertoire_courant(self):
        """La version Odoo vient du .odoo-version du répertoire courant."""
        self.dans_le_dossier()
        with open(".odoo-version", "w") as fichier:
            fichier.write("16.0")
        self.assertEqual(self.construire().odoo_version, "16.0")

    def test_sans_fichier_de_version_la_version_est_18(self):
        """Sans .odoo-version, la version par défaut est 18.0."""
        self.dans_le_dossier()
        self.assertEqual(self.construire().odoo_version, "18.0")

    @unittest.expectedFailure
    def test_une_fin_de_ligne_ne_change_pas_la_version(self):
        """DÉFAUT : __init__ lit .odoo-version sans strip(). Un fichier
        écrit par « echo 16.0 > .odoo-version » donne « 16.0\\n », qu'aucune
        comparaison de version (odoo_web_click_principal_menu,
        odoo_fill_widget_char, odoo_fill_widget_date) ne reconnaît."""
        self.dans_le_dossier()
        with open(".odoo-version", "w") as fichier:
            fichier.write("16.0\n")
        self.assertEqual(self.construire().odoo_version, "16.0")

    def test_nom_de_la_video_et_dossier_de_telechargement(self):
        """Le suffixe vidéo entre dans le nom du .webm, rangé sous
        screencasts ; le téléchargement va dans le dossier temporaire."""
        self.dans_le_dossier()
        outil = self.construire("--video_suffix", "demo")
        self.assertRegex(
            outil.filename_recording,
            r"^\./screencasts/video_demo_\d{4}_\d\d_\d\d-\d\d_\d\d_\d\d\.webm$",
        )
        self.assertEqual(outil.default_download_dir_path, self.dossier)
        self.assertEqual(outil.defaut_timeout, 60)
        self.assertIsNone(outil.driver)

    def test_sans_suffixe_la_video_n_en_porte_pas(self):
        """Sans --video_suffix, le nom commence par video_ suivi de la date."""
        self.dans_le_dossier()
        nom = os.path.basename(self.construire().filename_recording)
        self.assertRegex(nom, r"^video_\d{4}_")

    def test_chrome_desactive_firefox(self):
        """--use_chrome_driver remet use_firefox_driver à faux."""
        self.dans_le_dossier()
        outil = self.construire("--use_chrome_driver")
        self.assertFalse(outil.config.use_firefox_driver)
        self.assertTrue(self.construire().config.use_firefox_driver)


class TestGetArgs(unittest.TestCase):
    def test_chrome_remet_firefox_a_faux(self):
        """get_args désactive Firefox quand Chrome est demandé."""
        parser = mock.Mock()
        parser.parse_args.return_value = argparse.Namespace(
            use_chrome_driver=True, use_firefox_driver=True
        )
        self.assertFalse(selenium_lib.get_args(parser).use_firefox_driver)

    def test_sans_chrome_firefox_reste(self):
        """Sans Chrome, use_firefox_driver est laissé tel quel."""
        parser = mock.Mock()
        parser.parse_args.return_value = argparse.Namespace(
            use_chrome_driver=False, use_firefox_driver=True
        )
        self.assertTrue(selenium_lib.get_args(parser).use_firefox_driver)

    def test_valeurs_par_defaut_du_parseur(self):
        """fill_parser donne Firefox, le mode privé et la conversion mp4."""
        config = config_par_defaut()
        self.assertTrue(config.use_firefox_driver)
        self.assertFalse(config.use_chrome_driver)
        self.assertFalse(config.not_private_mode)
        self.assertTrue(config.selenium_video_auto_convert_mp4)
        self.assertEqual(config.selenium_default_delay, 0.4)
        self.assertEqual(config.selenium_video_time_waiting_end, 5)


class TestConfigure(BaseOutil):
    """configure() choisit le pilote et ses options ; les pilotes sont
    simulés, aucun navigateur ne démarre."""

    def setUp(self):
        super().setUp()
        webdriver = selenium_lib.webdriver
        self.firefox = self.patch(mock.patch.object(webdriver, "Firefox"))
        self.remote = self.patch(mock.patch.object(webdriver, "Remote"))
        self.patch(mock.patch.object(webdriver, "FirefoxProfile"))
        self.subprocess = self.patch(
            mock.patch.object(selenium_lib, "subprocess")
        )
        self.path = self.patch(mock.patch.object(selenium_lib, "Path"))
        self.path.return_value.exists.return_value = True

    def options(self, pilote):
        return pilote.call_args.kwargs["options"]

    def test_firefox_local_recoit_ses_options(self):
        """Mode privé, taille de fenêtre, headless et dossier de
        téléchargement ; la page /web s'ouvre ensuite."""
        outil = self.outil("--window_size", "1280,720", "--headless")
        outil.configure()
        options = self.options(self.firefox)
        for argument in ("--private", "--width=1280", "--height=720"):
            self.assertIn(argument, options.arguments)
        self.assertIn("--headless", options.arguments)
        self.assertEqual(
            options.preferences["browser.download.dir"], self.dossier
        )
        self.assertIs(outil.driver, self.firefox.return_value)
        outil.driver.get.assert_called_once_with(f"{SERVEUR}/web")
        self.remote.assert_not_called()

    def test_sans_headless_ni_taille(self):
        """Sans --headless ni --window_size, aucune de ces options."""
        self.outil().configure(ignore_open_web=True)
        arguments = self.options(self.firefox).arguments
        self.assertNotIn("--headless", arguments)
        self.assertFalse([a for a in arguments if a.startswith("--width")])

    @unittest.expectedFailure
    def test_binaire_firefox_donne(self):
        """DÉFAUT : configure() importe Service DANS la fonction (branches
        Chrome et Firefox) ; Service y devient une variable locale. Le
        Service(executable_path=firefox_binary_path) du début de la
        fonction lève alors UnboundLocalError : --firefox_binary_path ne
        peut jamais ouvrir Firefox."""
        outil = self.outil("--firefox_binary_path", "/opt/demo/firefox")
        outil.configure(ignore_open_web=True)
        self.assertEqual(
            self.options(self.firefox).binary_location, "/opt/demo/firefox"
        )

    def test_firefox_local_installe_les_deux_extensions(self):
        """Dark Reader et odoo_debug s'installent avec l'accès privé."""
        outil = self.outil()
        outil.configure(ignore_open_web=True)
        installs = [
            c
            for c in self.firefox.return_value.execute.call_args_list
            if c.args[0] == "INSTALL_ADDON"
        ]
        self.assertEqual(len(installs), 2)
        for appel in installs:
            self.assertIs(appel.args[1]["allowPrivateBrowsing"], True)
            self.assertIs(appel.args[1]["temporary"], True)
        outil.driver.get.assert_not_called()

    def test_sans_mode_sombre_aucune_extension(self):
        """--no_dark_mode n'installe aucune extension."""
        outil = self.outil("--no_dark_mode")
        outil.configure(ignore_open_web=True)
        self.firefox.return_value.execute.assert_not_called()

    def test_hors_mode_prive_l_onglet_de_dark_reader_est_ferme(self):
        """Hors mode privé, l'onglet qu'ouvre Dark Reader est fermé et le
        premier onglet reprend la main ; l'accès privé n'est pas demandé."""
        outil = self.outil("--not_private_mode")
        pilote = self.firefox.return_value
        pilote.window_handles = ["onglet_0", "onglet_1"]
        outil.configure(ignore_open_web=True)
        self.assertNotIn("--private", self.options(self.firefox).arguments)
        self.assertEqual(
            [c.args[0] for c in pilote.switch_to.window.call_args_list],
            ["onglet_1", "onglet_0"],
        )
        pilote.close.assert_called_once_with()
        appel = pilote.execute.call_args_list[0]
        self.assertIs(appel.args[1]["allowPrivateBrowsing"], False)

    def test_firefox_snap_prefere_quand_il_existe(self):
        """Sans binaire donné, le Firefox snap est pris s'il existe."""
        outil = self.outil()
        outil.configure(ignore_open_web=True)
        self.assertEqual(
            self.options(self.firefox).binary_location,
            "/snap/firefox/current/usr/lib/firefox/firefox",
        )
        self.subprocess.check_output.assert_not_called()

    def test_sans_snap_le_binaire_vient_de_which(self):
        """Sans snap, le binaire est celui que rend « which firefox »."""
        self.path.return_value.exists.return_value = False
        self.subprocess.check_output.return_value = "/opt/demo/firefox\n"
        outil = self.outil()
        outil.configure(ignore_open_web=True)
        self.subprocess.check_output.assert_called_once_with(
            ["which", "firefox"], text=True
        )
        self.assertEqual(
            self.options(self.firefox).binary_location, "/opt/demo/firefox"
        )

    def test_firefox_par_le_reseau_passe_par_la_grille(self):
        """--use_network ouvre un pilote distant sur /wd/hub, sans
        extension ni recherche de binaire local."""
        outil = self.outil("--use_network", GRILLE)
        outil.configure()
        self.firefox.assert_not_called()
        kwargs = self.remote.call_args.kwargs
        self.assertEqual(kwargs["command_executor"], f"{GRILLE}/wd/hub")
        options = kwargs["options"]
        self.assertEqual(
            options.to_capabilities()["se:name"], "ERPLibre selenium"
        )
        self.remote.return_value.execute.assert_not_called()
        self.path.assert_not_called()

    def test_chrome_par_le_reseau_passe_par_la_grille(self):
        """Chrome sur une grille : pilote distant, options Chrome."""
        outil = self.outil("--use_chrome_driver", "--use_network", GRILLE)
        outil.bidi = True
        outil.configure(ignore_open_web=True)
        kwargs = self.remote.call_args.kwargs
        self.assertEqual(kwargs["command_executor"], f"{GRILLE}/wd/hub")
        options = kwargs["options"]
        self.assertIn(
            f"--window-size={selenium_lib.CHROME_WINDOW_SIZE_DEFAULT}",
            options.arguments,
        )
        self.assertTrue(options.enable_bidi)
        self.firefox.assert_not_called()

    def test_bidi_est_demande_a_firefox(self):
        """L'attribut bidi pose enable_bidi sur les options Firefox."""
        outil = self.outil("--no_dark_mode")
        outil.bidi = True
        outil.configure(ignore_open_web=True)
        self.assertTrue(self.options(self.firefox).enable_bidi)

    def test_un_pilote_qui_ne_demarre_pas_remonte_son_erreur(self):
        """L'erreur de création du pilote remonte à l'appelant."""
        self.firefox.side_effect = WebDriverException("absent")
        with self.assertRaises(WebDriverException):
            self.outil().configure()

    def test_mode_enregistrement_cree_le_dossier_et_l_enregistreur(self):
        """--record_mode crée le dossier des vidéos et un VideoRecorder."""
        video = types.ModuleType("script.selenium.selenium_video")
        video.VideoRecorder = mock.Mock()
        self.patch(
            mock.patch.dict(
                sys.modules, {"script.selenium.selenium_video": video}
            )
        )
        outil = self.outil("--record_mode", "--no_dark_mode")
        outil.configure(ignore_open_web=True)
        self.assertTrue(os.path.isdir(outil.dirname_recording))
        video.VideoRecorder.assert_called_once_with(
            outil.driver, filename=outil.filename_recording
        )
        self.assertIs(outil.video_recorder, video.VideoRecorder.return_value)

    @unittest.expectedFailure
    def test_geckodriver_donne_sans_option_debug(self):
        """DÉFAUT : avec --gecko_binary_path, configure() lit
        config.debug, que fill_parser ne déclare pas. Tout script qui
        s'en tient à fill_parser (web_login.py) lève AttributeError au
        lieu d'ouvrir Firefox."""
        self.patch(mock.patch("selenium.webdriver.firefox.service.Service"))
        outil = self.outil(
            "--gecko_binary_path", "/opt/demo/geckodriver", "--no_dark_mode"
        )
        outil.configure(ignore_open_web=True)
        self.firefox.assert_called_once()


class TestInstallAddon(BaseOutil):
    def extension(self):
        chemin = os.path.join(self.dossier, "demo.xpi")
        with open(chemin, "wb") as fichier:
            fichier.write(b"contenu-demo")
        return chemin

    def test_extension_envoyee_en_base64_avec_l_acces_prive(self):
        """Le fichier part en base64, avec allowPrivateBrowsing ; la
        valeur rendue est l'identifiant de l'extension."""
        outil = self.outil()
        outil.driver.execute.return_value = {"value": "demo@extension"}
        chemin = self.extension()
        self.assertEqual(outil._install_addon(chemin, True), "demo@extension")
        commande, parametres = outil.driver.execute.call_args.args
        self.assertEqual(commande, "INSTALL_ADDON")
        self.assertEqual(
            base64.b64decode(parametres["addon"]), b"contenu-demo"
        )
        self.assertIs(parametres["allowPrivateBrowsing"], True)

    def test_un_geckodriver_qui_refuse_le_champ_installe_sans(self):
        """Un refus de la commande retombe sur install_addon, sans accès
        privé, avec un avertissement."""
        outil = self.outil()
        outil.driver.execute.side_effect = WebDriverException("inconnu")
        outil.driver.install_addon.return_value = "demo@extension"
        chemin = self.extension()
        with self.assertLogs(selenium_lib._logger, "WARNING"):
            resultat = outil._install_addon(chemin, True)
        self.assertEqual(resultat, "demo@extension")
        outil.driver.install_addon.assert_called_once_with(
            chemin, temporary=True
        )


class TestCoffreKdbx(BaseOutil):
    def setUp(self):
        super().setUp()
        self.keepass = self.patch(mock.patch.object(selenium_lib, "PyKeePass"))
        self.getpass = self.patch(
            mock.patch.object(selenium_lib.getpass, "getpass")
        )

    def outil_avec(self, valeurs):
        outil = self.outil()
        outil.config_file = mock.Mock()
        outil.config_file.get_config_value.side_effect = lambda cles: (
            valeurs.get(cles[1])
        )
        return outil

    def test_coffre_deja_ouvert_est_rendu_tel_quel(self):
        """Un coffre déjà ouvert est rendu sans relire la configuration."""
        outil = self.outil_avec({})
        outil.kdbx = coffre = object()
        self.assertIs(outil.get_kdbx(), coffre)
        outil.config_file.get_config_value.assert_not_called()

    def test_chemin_et_mot_de_passe_de_la_configuration(self):
        """Chemin et mot de passe configurés ouvrent le coffre sans
        question, et le coffre est gardé."""
        outil = self.outil_avec(
            {"path": "/demo/coffre.kdbx", "password": "demo_secret"}
        )
        coffre = outil.get_kdbx()
        self.keepass.assert_called_once_with(
            "/demo/coffre.kdbx", password="demo_secret"
        )
        self.assertIs(coffre, self.keepass.return_value)
        self.assertIs(outil.kdbx, coffre)
        self.getpass.assert_not_called()

    def test_sans_mot_de_passe_il_est_demande(self):
        """Sans mot de passe configuré, il est demandé au terminal."""
        self.getpass.return_value = "demo_saisi"
        outil = self.outil_avec({"path": "/demo/coffre.kdbx"})
        outil.get_kdbx()
        self.keepass.assert_called_once_with(
            "/demo/coffre.kdbx", password="demo_saisi"
        )

    def test_sans_chemin_ni_tkinter_rien_n_est_ouvert(self):
        """Sans chemin et sans tkinter, l'erreur est journalisée."""
        self.patch(mock.patch.object(selenium_lib, "tk", None))
        outil = self.outil_avec({})
        with self.assertLogs(selenium_lib._logger, "ERROR"):
            self.assertIsNone(outil.get_kdbx())
        self.keepass.assert_not_called()

    def test_selecteur_annule_rien_n_est_ouvert(self):
        """Un sélecteur de fichier fermé sans choix n'ouvre rien."""
        self.patch(mock.patch.object(selenium_lib, "tk"))
        dialogue = self.patch(mock.patch.object(selenium_lib, "filedialog"))
        dialogue.askopenfilename.return_value = ""
        self.assertIsNone(self.outil_avec({}).get_kdbx())
        self.keepass.assert_not_called()


class TestGenerateurs(BaseOutil):
    def test_mot_francais_sans_espace_ni_accent(self):
        """Les mots à espace ou accent sont écartés jusqu'au premier
        mot fait de lettres simples."""
        mots = iter([{"word": "deux mots"}, {"word": "été"}, {"word": "zz"}])
        with mock.patch.object(selenium_lib, "RandomWordFr") as generateur:
            generateur.return_value.get.side_effect = lambda: next(mots)
            mot = selenium_lib.SeleniumLib.get_french_word_no_space_no_accent()
        self.assertEqual(mot, "zz")

    def test_code_postal_quebec(self):
        """Le code postal suit le gabarit LCL CLC d'une lettre G, H ou J."""
        for _ in range(50):
            self.assertRegex(
                self.outil().generer_code_postal_quebec(),
                r"^[GHJ]\d[A-Z] \d[A-Z]\d$",
            )

    def test_numero_de_telephone_quebec(self):
        """Le numéro porte un indicatif du Québec et sept chiffres."""
        for _ in range(50):
            numero = self.outil().generer_numero_telephone_quebec()
            correspondance = re.fullmatch(r"\((\d{3})\) \d{3}-\d{4}", numero)
            self.assertIsNotNone(correspondance, numero)
            self.assertIn(
                correspondance.group(1),
                {"418", "438", "450", "514", "579", "581", "819", "873"},
            )

    def test_date_de_naissance_respecte_l_age_minimum(self):
        """La date est au format ISO, d'une année d'au plus maintenant
        moins l'âge minimum, et d'un jour qui existe chaque mois."""
        annee_max = datetime.datetime.now().year - 30
        for _ in range(50):
            texte = self.outil().generer_date_naissance(age_minimum=30)
            date = datetime.datetime.strptime(texte, "%Y-%m-%d")
            self.assertTrue(1900 <= date.year <= annee_max)
            self.assertLessEqual(date.day, 28)


class TestAttentes(BaseOutil):
    """Les lectures d'éléments, avec les vraies conditions de Selenium."""

    def test_get_element_rend_le_premier_visible(self):
        """Par défaut, le premier élément AFFICHÉ est rendu."""
        outil = self.outil()
        cache, visible = element(affiche=False), element()
        outil.driver.find_elements.return_value = [cache, visible]
        self.assertIs(outil.get_element(By.ID, "demo"), visible)
        outil.driver.find_elements.assert_called_with(By.ID, "demo")
        self.assertEqual(self.delais, [60])

    def test_get_element_sans_element_visible_expire(self):
        """Aucun élément affiché : TimeoutException."""
        outil = self.outil()
        outil.driver.find_elements.return_value = [element(affiche=False)]
        with self.assertRaises(TimeoutException):
            outil.get_element(By.ID, "demo", timeout=3)
        self.assertEqual(self.delais, [3])

    def test_get_element_cliquable_rend_l_element_lui_meme(self):
        """wait_clickable rend l'élément trouvé, pas une liste."""
        outil = self.outil()
        bouton = element()
        outil.driver.find_element.return_value = bouton
        self.assertIs(
            outil.get_element(By.NAME, "demo", wait_clickable=True), bouton
        )

    def test_get_element_present_sans_etre_visible(self):
        """is_visible=False rend l'élément présent, même caché."""
        outil = self.outil()
        cache = element(affiche=False)
        outil.driver.find_element.return_value = cache
        self.assertIs(
            outil.get_element(By.NAME, "demo", is_visible=False), cache
        )

    @unittest.expectedFailure
    def test_attendre_la_disparition_d_un_element(self):
        """DÉFAUT : get_element(is_visible=False, wait_is_invisible=True)
        indexe le retour de invisibility_of_element_located, qui vaut
        True (élément absent) ou l'élément caché : « True[0] » lève
        TypeError dès que l'attente réussit."""
        outil = self.outil()
        outil.driver.find_element.side_effect = NoSuchElementException()
        outil.get_element(
            By.ID, "demo", is_visible=False, wait_is_invisible=True
        )

    def test_get_text_from_element(self):
        """Le texte rendu est celui du premier élément visible."""
        outil = self.outil()
        outil.driver.find_elements.return_value = [element("Demo")]
        self.assertEqual(outil.get_text_from_element(By.ID, "x"), "Demo")

    def test_get_all_element_exige_que_tous_soient_visibles(self):
        """get_all_element rend la liste si tous sont affichés, et expire
        si un seul est caché."""
        outil = self.outil()
        tous = [element(), element()]
        outil.driver.find_elements.return_value = tous
        self.assertEqual(outil.get_all_element(By.CLASS_NAME, "x"), tous)
        outil.driver.find_elements.return_value = [
            element(),
            element(affiche=False),
        ]
        with self.assertRaises(TimeoutException):
            outil.get_all_element(By.CLASS_NAME, "x")

    def test_lectures_sans_visibilite(self):
        """Les variantes « not_visible » rendent les éléments présents,
        cachés compris."""
        outil = self.outil()
        cache = element(affiche=False)
        outil.driver.find_element.return_value = cache
        outil.driver.find_elements.return_value = [cache]
        self.assertIs(outil.get_element_not_visible(By.ID, "x"), cache)
        self.assertEqual(outil.get_elements_not_visible(By.ID, "x"), [cache])
        outil.driver.find_elements.return_value = []
        with self.assertRaises(TimeoutException):
            outil.get_elements_not_visible(By.ID, "x")

    def test_get_elements_rend_les_visibles(self):
        """get_elements rend les seuls éléments affichés."""
        outil = self.outil()
        visible = element()
        outil.driver.find_elements.return_value = [
            element(affiche=False),
            visible,
        ]
        self.assertEqual(outil.get_elements(By.ID, "x"), [visible])

    def test_click_attend_un_bouton_cliquable(self):
        """click() clique le bouton trouvé par son XPath et le rend."""
        outil = self.outil()
        bouton = element()
        outil.driver.find_element.return_value = bouton
        self.assertIs(outil.click("//button", timeout=5), bouton)
        outil.driver.find_element.assert_called_with(By.XPATH, "//button")
        bouton.click.assert_called_once_with()
        self.assertEqual(self.delais, [5])

    def test_wait_new_element_reessaie_apres_un_delai_expire(self):
        """Un délai expiré relance la recherche après delay_wait."""
        outil = self.outil()
        trouve = element()
        with mock.patch.object(
            outil, "get_element", side_effect=[TimeoutException(), trouve]
        ):
            self.assertIs(
                outil.wait_new_element(By.ID, "x", delay_wait=2), trouve
            )
        self.assertEqual(self.sleep.call_args_list, [mock.call(2)] * 2)

    def test_wait_add_new_element_attend_un_element_de_plus(self):
        """L'attente dure tant que le nombre d'éléments ne change pas, puis
        rend le dernier."""
        outil = self.outil()
        a, b = element(), element()
        with mock.patch.object(
            outil, "get_all_element", side_effect=[[a], [a], [a, b]]
        ):
            self.assertIs(outil.wait_add_new_element(By.ID, "x"), b)
        self.assertEqual(self.sleep.call_count, 2)

    def test_wait_increment_number_text_and_click(self):
        """L'attente dure jusqu'à ce que le nombre affiché augmente de un,
        puis le premier élément est cliqué."""
        outil = self.outil()
        depart = element("3")
        with (
            mock.patch.object(
                outil,
                "get_element",
                side_effect=[depart, element("3"), element("4")],
            ),
            mock.patch.object(outil, "click_with_mouse_move") as clic,
        ):
            self.assertIs(
                outil.wait_increment_number_text_and_click(By.ID, "x"),
                depart,
            )
        clic.assert_called_once_with(element=depart, no_scroll=True)
        self.assertEqual(self.sleep.call_count, 2)

    def test_attendre_puis_cliquer(self):
        """Les variantes « and_click » cliquent l'élément attendu sans
        défilement ; inject_cursor n'est posé que sur demande."""
        outil = self.outil()
        nouveau = element()
        with (
            mock.patch.object(outil, "wait_new_element", return_value=nouveau),
            mock.patch.object(
                outil, "wait_add_new_element", return_value=nouveau
            ),
            mock.patch.object(outil, "click_with_mouse_move") as clic,
            mock.patch.object(outil, "inject_cursor") as curseur,
        ):
            outil.wait_new_element_and_click(By.ID, "x", inject_cursor=True)
            outil.wait_add_new_element_and_click(By.ID, "x")
        curseur.assert_called_once_with()
        self.assertEqual(
            clic.call_args_list,
            [mock.call(element=nouveau, no_scroll=True)] * 2,
        )


class TestClicAvecSouris(BaseOutil):
    def test_element_donne_est_clique_sans_defilement(self):
        """Un élément passé tel quel est cliqué et rendu ; no_scroll évite
        tout défilement. La pause est selenium_default_delay."""
        outil = self.outil()
        bouton = element()
        self.assertIs(
            outil.click_with_mouse_move(element=bouton, no_scroll=True),
            bouton,
        )
        bouton.click.assert_called_once_with()
        self.actions.assert_not_called()
        self.sleep.assert_called_once_with(0.4)

    def test_clic_intercepte_defile_puis_reclique(self):
        """Un clic intercepté amène l'élément à l'écran et reclique."""
        outil = self.outil()
        bouton = element()
        bouton.click.side_effect = [
            ElementClickInterceptedException("masqué"),
            None,
        ]
        outil.click_with_mouse_move(element=bouton, no_scroll=True)
        outil.driver.execute_script.assert_called_once_with(
            "arguments[0].scrollIntoView(true);", bouton
        )
        self.assertEqual(bouton.click.call_count, 2)

    def test_deux_interceptions_cliquent_en_javascript(self):
        """Deux interceptions de suite : le clic passe par JavaScript."""
        outil = self.outil()
        bouton = element()
        bouton.click.side_effect = ElementClickInterceptedException("masqué")
        outil.click_with_mouse_move(element=bouton, no_scroll=True)
        self.assertEqual(
            outil.driver.execute_script.call_args_list[-1],
            mock.call("arguments[0].click();", bouton),
        )

    def test_plusieurs_candidats_le_premier_qui_accepte_est_rendu(self):
        """support_multiple_click essaie chaque bouton et rend le premier
        dont le clic passe."""
        outil = self.outil()
        refus, accepte = element(), element()
        refus.click.side_effect = RuntimeError("non")
        outil.driver.find_elements.return_value = [refus, accepte]
        resultat = outil.click_with_mouse_move(
            By.CLASS_NAME, "demo", no_scroll=True, support_multiple_click=True
        )
        self.assertIs(resultat, accepte)
        accepte.click.assert_called_once_with()

    def test_with_index_clique_l_element_de_ce_rang(self):
        """with_index clique l'élément de rang index_of_list."""
        outil = self.outil()
        premier, second = element(), element()
        outil.driver.find_elements.return_value = [premier, second]
        resultat = outil.click_with_mouse_move(
            By.CLASS_NAME,
            "demo",
            no_scroll=True,
            with_index=True,
            index_of_list=1,
        )
        self.assertIs(resultat, second)
        second.click.assert_called_once_with()
        premier.click.assert_not_called()

    def test_defilement_jusqu_a_l_element_puis_survol(self):
        """Sans no_scroll, l'élément est amené à l'écran dans son conteneur
        puis survolé avant le clic."""
        outil = self.outil()
        bouton, conteneur = element(), element()
        outil.driver.find_elements.side_effect = [[bouton], [conteneur]]
        outil.driver.find_element.return_value = bouton
        with mock.patch.object(outil, "scrollto_element") as defile:
            outil.click_with_mouse_move(
                By.ID, "demo", viewport_ele_value="conteneur"
            )
        defile.assert_called_once_with(bouton, viewport_ele=conteneur)
        self.actions.return_value.move_to_element.assert_called_once_with(
            bouton
        )
        bouton.click.assert_called_once_with()


class TestDefilement(BaseOutil):
    def outil_page(self, defilement, hauteur_vue, rect):
        outil = self.outil()
        outil.driver.execute_script.side_effect = [defilement, hauteur_vue]
        outil.driver.get_window_size.return_value = {"height": hauteur_vue}
        return outil, element(rect=rect)

    def deplacements(self):
        chaine = self.actions.return_value
        return [c.args[2] for c in chaine.scroll_from_origin.call_args_list]

    def test_element_deja_a_l_ecran_ne_defile_pas(self):
        """Un élément dans la fenêtre visible ne provoque aucun défilement."""
        outil, ele = self.outil_page(0, 800, {"y": 300, "height": 20})
        outil.scrollto_element(ele)
        self.actions.assert_not_called()

    def test_defilement_direct_centre_l_element(self):
        """Sans défilement doux, un seul déplacement centre l'élément."""
        outil, ele = self.outil_page(0, 800, {"y": 2000, "height": 100})
        outil.scrollto_element(ele, smooth_scroll=False)
        self.assertEqual(self.deplacements(), [1650])

    def test_defilement_doux_vers_le_haut(self):
        """Vers un élément au-dessus de la fenêtre, le défilement doux
        remonte par pas négatifs jusqu'au centre."""
        outil, ele = self.outil_page(2000, 800, {"y": 500, "height": 0})
        outil.scrollto_element(ele)
        pas = self.deplacements()
        self.assertTrue(all(p < 0 for p in pas))
        self.assertEqual(sum(pas), -1900)

    @unittest.expectedFailure
    def test_defilement_doux_parcourt_exactement_la_distance(self):
        """DÉFAUT : au dernier pas du défilement doux, scrollto_element
        défile du DÉPASSEMENT (actual_pos - target) au lieu du reste
        (target - position d'avant). Pour une cible à 620 px et des pas
        de 50, il défile 600 + 30 = 630 px : l'élément n'est pas centré
        dès que la distance n'est pas un multiple du pas."""
        outil, ele = self.outil_page(0, 800, {"y": 1020, "height": 0})
        outil.scrollto_element(ele)
        self.assertEqual(sum(self.deplacements()), 620)

    def test_conteneur_donne_sert_d_origine(self):
        """Un conteneur donné sert d'origine au défilement."""
        outil, ele = self.outil_page(0, 800, {"y": 2000, "height": 100})
        conteneur = element()
        outil.scrollto_element(
            ele, smooth_scroll=False, viewport_ele=conteneur
        )
        origine = self.actions.return_value.scroll_from_origin.call_args[0][0]
        self.assertIs(origine.origin, conteneur)

    def test_scrollto_xpath_retire_le_demi_ecran(self):
        """scrollto_xpath défile jusqu'à 400 px au-dessus de l'élément."""
        outil = self.outil()
        outil.driver.find_element.return_value = element(rect={"y": 1000})
        outil.scrollto_xpath("//footer", smooth_scroll=False)
        self.assertEqual(self.deplacements(), [600])
        outil.driver.find_element.assert_called_with(By.XPATH, "//footer")

    def test_scrollto_xpath_doux_avance_par_pas(self):
        """En défilement doux, scrollto_xpath avance par pas fixes."""
        outil = self.outil()
        outil.driver.find_element.return_value = element(rect={"y": 1000})
        outil.scrollto_xpath("//footer", smooth_speed=100)
        self.assertEqual(self.deplacements(), [100] * 6)


class TestActionsDePage(BaseOutil):
    def test_inject_cursor_reessaie_apres_une_seconde(self):
        """Un premier échec d'injection attend 1 s et réessaie."""
        outil = self.outil()
        outil.driver.execute_script.side_effect = [RuntimeError(), None]
        outil.inject_cursor()
        self.assertEqual(outil.driver.execute_script.call_count, 2)
        self.sleep.assert_called_once_with(1)

    def test_inject_cursor_deux_echecs_attendent_trois_secondes(self):
        """Deux échecs mènent à une troisième tentative après 3 s."""
        outil = self.outil()
        outil.driver.execute_script.side_effect = [
            RuntimeError(),
            RuntimeError(),
            None,
        ]
        outil.inject_cursor()
        self.assertEqual(outil.driver.execute_script.call_count, 3)
        self.assertEqual(
            self.sleep.call_args_list, [mock.call(1), mock.call(3)]
        )

    def test_saisie_clique_vide_puis_ecrit(self):
        """click_before et clear_before cliquent, vident, recliquent, puis
        écrivent ; delay_after donne la pause finale."""
        outil = self.outil()
        champ = element()
        outil.driver.find_elements.return_value = [champ]
        outil.input_text_with_mouse_move(
            By.NAME,
            "login",
            "demo",
            no_scroll=True,
            clear_before=True,
            click_before=True,
            delay_after=2,
        )
        self.assertEqual(
            [c[0] for c in champ.method_calls if c[0] != "is_displayed"],
            ["click", "clear", "click", "send_keys"],
        )
        champ.send_keys.assert_called_once_with("demo")
        self.assertEqual(self.sleep.call_args_list[-1], mock.call(2))

    def test_saisie_simple_defile_et_attend_le_delai_par_defaut(self):
        """Sans option, la saisie défile jusqu'au champ et attend
        selenium_default_delay."""
        outil = self.outil()
        champ = element()
        outil.driver.find_elements.return_value = [champ]
        with mock.patch.object(outil, "scrollto_element") as defile:
            outil.input_text_with_mouse_move(By.NAME, "login", "demo")
        defile.assert_called_once_with(champ, viewport_ele=None)
        champ.clear.assert_not_called()
        self.assertEqual(self.sleep.call_args_list, [mock.call(0.4)])

    def test_dessin_d_un_carre_sur_le_canevas(self):
        """La forme « carre » trace quatre côtés entre appui et relâche."""
        outil = self.outil()
        toile = element()
        outil.driver.find_elements.return_value = [toile]
        outil.click_canvas_form(By.ID, "toile")
        chaine = self.actions.return_value
        chaine.move_to_element_with_offset.assert_called_once_with(
            toile, -50, -50
        )
        self.assertEqual(
            [c.args for c in chaine.move_by_offset.call_args_list],
            [(50, 0), (0, 50), (-50, 0), (0, -50)],
        )
        chaine.release.assert_called_once_with()
        chaine.perform.assert_called_once_with()

    def test_autre_forme_ne_trace_rien(self):
        """Une forme inconnue appuie et relâche sans tracer."""
        outil = self.outil()
        outil.driver.find_elements.return_value = [element()]
        outil.click_canvas_form(By.ID, "toile", form="cercle")
        self.actions.return_value.move_by_offset.assert_not_called()

    def test_ouvrir_un_onglet(self):
        """open_tab ouvre un onglet, y passe et charge l'adresse."""
        outil = self.outil()
        outil.driver.window_handles = ["onglet_0", "onglet_1"]
        outil.open_tab(f"{SERVEUR}/web")
        outil.driver.execute_script.assert_called_once_with("window.open('');")
        outil.driver.switch_to.window.assert_called_once_with("onglet_1")
        outil.driver.get.assert_called_once_with(f"{SERVEUR}/web")
        outil.switch_tab(0)
        outil.driver.switch_to.window.assert_called_with("onglet_0")

    def test_rechargement_attend_le_document_complet(self):
        """refresh(wait_ready=True) attend readyState « complete »."""
        outil = self.outil()
        outil.driver.execute_script.return_value = "complete"
        outil.refresh(wait_ready=True)
        outil.driver.refresh.assert_called_once_with()
        self.assertEqual(self.delais, [15])
        outil.driver.execute_script.return_value = "loading"
        with self.assertRaises(TimeoutException):
            outil.refresh(wait_ready=True)

    def test_rechargement_sans_attente(self):
        """refresh() sans wait_ready ne lit pas readyState."""
        outil = self.outil()
        outil.refresh()
        outil.driver.execute_script.assert_not_called()
        outil.quit()
        outil.driver.quit.assert_called_once_with()

    def test_capture_d_ecran_dans_le_dossier_screenshots(self):
        """scenario_screenshot crée screenshots/ et y nomme la capture
        d'après le scénario."""
        self.dans_le_dossier()
        outil = self.outil()
        outil.config.scenario_screenshot = True
        outil.config.scenario = "demo"
        outil.do_screenshot()
        self.assertTrue(os.path.isdir("screenshots"))
        chemin = outil.driver.save_screenshot.call_args.args[0]
        self.assertRegex(chemin, r"^\./screenshots/demo_\d+\.png$")

    def test_sans_option_aucune_capture(self):
        """Sans scenario_screenshot, aucune capture n'est prise."""
        outil = self.outil()
        outil.config.scenario_screenshot = False
        outil.do_screenshot()
        outil.driver.save_screenshot.assert_not_called()

    def test_fermeture_du_robot_de_clavardage_absent(self):
        """Sans robot de clavardage, rien n'est cliqué ni levé."""
        outil = self.outil()
        outil.driver.find_element.side_effect = NoSuchElementException()
        with mock.patch.object(outil, "click") as clic:
            outil.check_bot_chat_and_close()
        clic.assert_not_called()

    @unittest.expectedFailure
    def test_fermeture_du_robot_de_clavardage_present(self):
        """DÉFAUT : check_bot_chat_and_close appelle
        self.click(self.driver, xpath) ; le pilote prend la place du XPath
        et le XPath celle du délai. Le clic échoue toujours, l'exception
        est avalée, et le robot n'est jamais fermé."""
        outil = self.outil()
        with mock.patch.object(outil, "click") as clic:
            outil.check_bot_chat_and_close()
        self.assertEqual(
            clic.call_args.args[0], "/html/body/div[3]/div[1]/span[2]/a[2]"
        )

    def test_creation_de_compte_au_hasard(self):
        """Le courriel joint le premier et le troisième mot tirés, le mot
        de passe est le premier mot en minuscules ; le rappel passe avant
        le clic d'envoi."""
        outil = self.outil()
        ordre = mock.Mock()
        with (
            mock.patch.object(
                outil,
                "get_french_word_no_space_no_accent",
                side_effect=["Zzdemo", "Essai", "Zzexemple"],
            ),
            mock.patch.object(
                outil, "input_text_with_mouse_move", ordre.saisie
            ),
            mock.patch.object(outil, "click_with_mouse_move", ordre.clic),
            mock.patch.object(outil, "inject_cursor", ordre.curseur),
        ):
            outil.scenario_create_new_account_with_random_user(
                show_cursor=True, def_action_before_submit=ordre.rappel
            )
        saisies = {c.args[1]: c.args[2] for c in ordre.saisie.call_args_list}
        self.assertEqual(saisies["login"], "zzdemo@zzexemple.com")
        self.assertEqual(saisies["name"], "Zzdemo Essai")
        self.assertEqual(saisies["password"], "zzdemo")
        self.assertEqual(saisies["confirm_password"], "zzdemo")
        noms = [c[0] for c in ordre.mock_calls]
        self.assertEqual(noms.count("curseur"), 2)
        self.assertEqual(noms[-2:], ["rappel", "clic"])


class TestMessageDuRobot(BaseOutil):
    def script(self, outil):
        return outil.driver.execute_script.call_args_list[0].args[0]

    def test_chaque_ligne_devient_un_bloc_et_l_apostrophe_est_echappee(self):
        """Chaque ligne du message a son bloc ; l'apostrophe est échappée
        pour la chaîne JavaScript entre apostrophes."""
        outil = self.outil()
        outil.odoo_show_robot_message("L'essai\nDeuxième ligne")
        script = self.script(outil)
        self.assertIn("textElement_0.textContent = 'L\\'essai';", script)
        self.assertIn("textElement_1.textContent = 'Deuxième ligne';", script)
        self.assertIn("svgContent", script)
        self.assertEqual(outil.driver.execute_script.call_count, 1)

    def test_image_base64_remplace_le_robot_svg(self):
        """Une image fournie remplace le SVG intégré."""
        outil = self.outil()
        outil.odoo_show_robot_message(
            "demo", robot_base64="data:image/png;base64,ZGVtbw=="
        )
        script = self.script(outil)
        self.assertIn("img.src = 'data:image/png;base64,ZGVtbw==';", script)
        self.assertNotIn("svgContent", script)

    def test_masquage_apres_un_delai(self):
        """hide_message_after_x_seconds attend puis retire l'overlay."""
        outil = self.outil()
        outil.odoo_show_robot_message("demo", hide_message_after_x_seconds=4)
        self.sleep.assert_called_once_with(4)
        retrait = outil.driver.execute_script.call_args_list[1].args[0]
        self.assertIn("getElementById('uniqueOverlay')", retrait)

    def test_sans_message_aucun_texte(self):
        """Un message vide n'ajoute aucun bloc de texte."""
        outil = self.outil()
        outil.odoo_show_robot_message("")
        self.assertNotIn("textElement_", self.script(outil))

    @unittest.expectedFailure
    def test_une_barre_oblique_inverse_survit_au_message(self):
        """DÉFAUT : odoo_show_robot_message n'échappe que l'apostrophe. Une
        barre oblique inverse du message entre telle quelle dans la chaîne
        JavaScript : « C:\\demo » s'affiche « C:demo », et un message qui
        finit par elle échappe l'apostrophe fermante — le script entier
        est alors invalide."""
        outil = self.outil()
        outil.odoo_show_robot_message("C:\\demo")
        self.assertIn("textContent = 'C:\\\\demo';", self.script(outil))


class TestSelecteursOdoo(BaseOutil):
    """Les méthodes odoo_* : le sélecteur qu'elles cliquent."""

    def setUp(self):
        super().setUp()
        self.instance = self.outil()
        self.clic = self.patch(
            mock.patch.object(self.instance, "click_with_mouse_move")
        )

    def selecteur(self, rang=-1):
        appel = self.clic.call_args_list[rang]
        args = list(appel.args) + [None, None]
        return (
            args[0] or appel.kwargs.get("by"),
            args[1] or appel.kwargs.get("value"),
        )

    def test_menus_vides_sont_refuses(self):
        """Un libellé vide lève une exception au lieu de cliquer."""
        with self.assertRaises(Exception):
            self.instance.odoo_website_menu_click("")
        with self.assertRaises(Exception):
            self.instance.odoo_web_principal_menu_click_root_menu("")
        self.clic.assert_not_called()

    def test_menus_par_texte_de_lien(self):
        """Les menus se cliquent par le texte de leur lien."""
        self.instance.odoo_website_menu_click("Boutique demo")
        self.clic.assert_called_with(By.LINK_TEXT, "Boutique demo", timeout=60)
        self.instance.odoo_web_principal_menu_click_root_menu("Ventes demo")
        self.clic.assert_called_with(By.LINK_TEXT, "Ventes demo")

    def test_menu_principal_selon_la_version(self):
        """Le bouton des applications dépend de la version d'Odoo."""
        self.instance.odoo_web_click_principal_menu()
        by, valeur = self.selecteur()
        self.assertEqual(by, By.XPATH)
        self.assertIn("oi-apps", valeur)
        self.instance.odoo_version = "14.0"
        self.instance.odoo_web_click_principal_menu()
        self.assertEqual(
            self.selecteur(),
            (By.CSS_SELECTOR, "a.full[data-toggle='dropdown']"),
        )

    def test_ligne_de_liste_hors_bornes_prend_la_derniere(self):
        """Un rang au-delà de la liste clique la dernière ligne."""
        lignes = [element(), element()]
        with mock.patch.object(
            self.instance, "get_all_element", return_value=lignes
        ) as lecture:
            self.instance.odoo_web_click_item_list(index=5, field_name="ref")
            self.clic.assert_called_with(element=lignes[-1])
            self.instance.odoo_web_click_item_list(index=0)
            self.clic.assert_called_with(element=lignes[0])
        self.assertIn(
            "@name, 'ref'", lecture.call_args_list[0].kwargs["value"]
        )

    def test_statusbar_retombe_sur_le_texte_exact(self):
        """Si le bouton « contient » échoue, le bouton au texte exact est
        cliqué à sa place."""
        bouton = element()
        self.clic.side_effect = [TimeoutException(), bouton]
        resultat = self.instance.odoo_web_form_click_statusbar_button_status(
            "Confirmé"
        )
        self.assertIs(resultat, bouton)
        self.assertIn("contains(text(), 'Confirmé')", self.selecteur(0)[1])
        self.assertIn("text()='Confirmé'", self.selecteur(1)[1])

    def test_variantes_de_statusbar(self):
        """La variante flottante vise un span, la variante « plus » le
        texte exact d'un bouton."""
        self.instance.odoo_web_form_click_statusbar_button_status_floating(
            "Brouillon"
        )
        self.assertIn(
            "//span[contains(@class, 'o_arrow_button')", self.selecteur()[1]
        )
        self.instance.odoo_web_form_click_statusbar_button_status_plus("Fait")
        self.assertIn("text()='Fait'", self.selecteur()[1])
        self.instance.odoo_web_form_click_button_statusbar(
            "Valider", btn_class="btn-secondary"
        )
        self.assertIn("'btn-secondary'", self.selecteur()[1])
        self.assertIn("'Valider'", self.selecteur()[1])

    def test_changement_de_vue(self):
        """Une vue connue clique son bouton ; une vue inconnue est
        journalisée et rend None, ou lève sur demande."""
        self.instance.odoo_web_change_view("kanban")
        self.assertIn("o_kanban", self.selecteur()[1])
        with self.assertLogs(selenium_lib._logger, "ERROR"):
            self.assertIsNone(self.instance.odoo_web_change_view("pivot"))
        with self.assertRaises(Exception):
            self.instance.odoo_web_change_view("pivot", raise_error=True)
        self.assertEqual(self.clic.call_count, 1)

    def test_boutons_par_nom_et_par_classe(self):
        """Les actions de formulaire visent un nom ou une classe."""
        self.instance.odoo_web_form_click_save_action()
        self.assertEqual(
            self.selecteur(), (By.CLASS_NAME, "o_form_button_save")
        )
        self.instance.odoo_web_form_click_web_publish_action()
        self.assertEqual(self.selecteur(), (By.NAME, "website_publish_button"))
        self.instance.odoo_web_action_button_new()
        self.assertEqual(
            self.selecteur(), (By.CLASS_NAME, "o-kanban-button-new")
        )

    def test_kanban_onglet_et_recherche(self):
        """Carte kanban, bouton kanban, onglet et recherche visent leur
        libellé."""
        self.instance.odoo_web_kanban_card("Carte demo")
        self.assertIn("o_kanban_record", self.selecteur()[1])
        self.assertIn("'Carte demo'", self.selecteur()[1])
        self.instance.odoo_web_kanban_click("Éditer", btn_class="btn-link")
        self.assertIn("'btn btn-link o_kanban_edit'", self.selecteur()[1])
        self.instance.odoo_web_form_notebook_tab_click("Notes")
        self.assertEqual(self.selecteur(), (By.XPATH, "//a[text()='Notes']"))
        self.instance.odoo_web_click_open_search()
        self.assertIn("o_searchview_dropdown_toggler", self.selecteur()[1])

    def test_recherche_simple_valide_par_entree(self):
        """Sans sélection, la recherche se valide par Entrée."""
        champ = element()
        self.clic.return_value = champ
        self.instance.odoo_fill_search_input("demo")
        self.assertEqual(
            champ.send_keys.call_args_list,
            [mock.call("demo"), mock.call(Keys.ENTER)],
        )
        self.assertEqual(self.clic.call_count, 1)

    def test_recherche_avec_selection_clique_la_proposition(self):
        """Avec une sélection, la proposition de ce libellé est cliquée."""
        champ = element()
        self.clic.return_value = champ
        self.instance.odoo_fill_search_input("demo", "Étiquette")
        champ.send_keys.assert_called_once_with("demo")
        self.assertIn("normalize-space(.)='Étiquette'", self.selecteur()[1])

    def test_regroupement_personnalise(self):
        """Le regroupement choisit l'option de cette valeur ; le mode
        humain marque une pause."""
        self.instance.wait_human_time = True
        liste = element()
        with (
            mock.patch.object(
                self.instance, "get_element", return_value=liste
            ),
            mock.patch.object(selenium_lib, "Select") as select,
        ):
            self.instance.odoo_web_click_open_search_add_group_custom("demo")
        select.assert_called_once_with(liste)
        select.return_value.select_by_value.assert_called_once_with("demo")
        self.sleep.assert_called_once_with(1)

    def test_filtre_avec_conditions(self):
        """Chaque condition choisit sa valeur, une entrée sans condition
        est journalisée, et le dialogue se confirme."""
        with mock.patch.object(selenium_lib, "Select") as select:
            with self.assertLogs(selenium_lib._logger, "ERROR"):
                self.instance.odoo_web_click_open_search_filter(
                    "Filtre demo",
                    "Option demo",
                    [{"condition": "demo_val"}, {"autre": 1}],
                )
        select.return_value.select_by_value.assert_called_once_with("demo_val")
        self.assertIn("'Filtre demo'", self.selecteur(0)[1])
        self.assertIn("'Option demo'", self.selecteur(1)[1])
        self.assertIn("'Filtre demo: Option demo'", self.selecteur(2)[1])
        self.assertIn("Confirmer", self.selecteur()[1])

    def test_filtre_sans_libelle_ne_clique_rien(self):
        """Sans libellé ni condition, aucun clic n'est fait."""
        self.instance.odoo_web_click_open_search_filter()
        self.clic.assert_not_called()

    def test_menu_profil_bascule_selon_l_etat(self):
        """Une case déjà dans l'état voulu referme le menu ; sinon elle
        est cliquée."""
        tour = element(**{"is_selected.return_value": False})
        sombre = element(**{"is_selected.return_value": False})
        with mock.patch.object(
            self.instance, "get_element", side_effect=[tour, sombre]
        ):
            self.instance.odoo_profile_click(
                enable_dark_mode=True, enable_tour=False
            )
        valeurs = [self.selecteur(i)[1] for i in range(4)]
        self.assertIn("o_user_menu", valeurs[0])
        self.assertIn("o_user_menu", valeurs[1])
        self.assertIn("o_user_menu", valeurs[2])
        self.assertIn('data-menu="color_scheme.switch"', valeurs[3])


class TestWidgets(BaseOutil):
    def test_champ_texte_en_14_par_nom_en_16_par_id(self):
        """En 14.0 le champ se trouve par son nom, en 16.0 par son id."""
        for version, by in (("14.0", By.NAME), ("16.0", By.ID)):
            outil = self.outil(version=version)
            champ = element()
            outil.driver.find_element.return_value = champ
            self.assertIs(outil.odoo_fill_widget_char("demo", "texte"), champ)
            outil.driver.find_element.assert_called_with(by, "demo")
            champ.send_keys.assert_called_once_with("texte")

    @unittest.expectedFailure
    def test_champ_texte_en_18(self):
        """DÉFAUT : la seconde définition de odoo_fill_widget_char, qui
        masque la première, ne traite que 14.0 et 16.0. Sur 17.0 et 18.0 —
        la version par défaut — text_field n'est jamais assigné :
        UnboundLocalError."""
        outil = self.outil(version="18.0")
        champ = element()
        outil.driver.find_element.return_value = champ
        outil.odoo_fill_widget_char("demo", "texte")
        champ.send_keys.assert_called_once_with("texte")

    def checkbox(self, outil, selected):
        case = element(**{"get_attribute.return_value": selected})
        outil.driver.find_element.return_value.find_element.return_value = case
        return case

    def test_case_deja_dans_l_etat_voulu_n_est_pas_cliquee(self):
        """Une case cochée qu'on veut cochée, ou décochée qu'on veut
        décochée, n'est pas cliquée."""
        outil = self.outil()
        for selected, valeur in (("true", True), (None, False)):
            case = self.checkbox(outil, selected)
            self.assertIs(outil.odoo_fill_widget_boolean("demo", valeur), case)
            case.find_element.assert_not_called()

    def test_case_a_changer_est_cliquee_par_son_parent(self):
        """Une case à basculer est cliquée par son élément parent."""
        outil = self.outil()
        case = self.checkbox(outil, "true")
        outil.odoo_fill_widget_boolean("demo", False)
        case.find_element.assert_called_once_with(By.XPATH, "..")
        case.find_element.return_value.click.assert_called_once_with()
        outil.driver.find_element.assert_called_with(
            By.XPATH, "//div[@name='demo']"
        )

    def test_many2one_ecrit_puis_valide(self):
        """Un many2one reçoit le texte puis Entrée ; la sélection passe
        par le même chemin."""
        outil = self.outil()
        bloc = element()
        outil.driver.find_element.return_value = bloc
        champ = bloc.find_element.return_value
        self.assertIs(outil.odoo_fill_widget_selection("demo", "x"), champ)
        bloc.find_element.assert_called_once_with(By.XPATH, ".//input")
        self.assertEqual(
            champ.send_keys.call_args_list,
            [mock.call("x"), mock.call(Keys.ENTER)],
        )

    def test_date_en_18_passe_par_le_selecteur_de_date(self):
        """En 18.0, la date se choisit par select_date."""
        outil = self.outil(version="18.0")
        jour = element()
        date = datetime.date(2030, 1, 5)
        with mock.patch.object(outil, "select_date", return_value=jour) as sd:
            self.assertIs(outil.odoo_fill_widget_date("demo", date), jour)
        sd.assert_called_once_with(outil.driver, date)
        jour.click.assert_called_once_with()

    def test_date_en_14_clique_la_cellule_du_jour(self):
        """Avant 17.0, la cellule data-day du jour ISO est cliquée."""
        outil = self.outil(version="14.0")
        widget = element()
        outil.driver.find_element.return_value = widget
        outil.odoo_fill_widget_date("demo", datetime.date(2030, 1, 5))
        widget.find_element.assert_called_once_with(
            By.XPATH, "//td[@data-day='2030-01-05']"
        )
        widget.find_element.return_value.click.assert_called_once_with()


MOIS = {v: k for k, v in selenium_lib.MONTHS_FR.items() if "é" not in k}
MOIS[2], MOIS[8], MOIS[12] = "février", "août", "décembre"


class Calendrier:
    """Un sélecteur de date Odoo simulé : son en-tête affiche le mois
    courant, ses boutons o_next/o_previous le changent."""

    def __init__(self, mois, annee, bloque=False):
        self.mois, self.annee, self.bloque = mois, annee, bloque
        self.text = ""
        self.clics = []
        self.xpath_jour = None
        self.jour = element()

    def is_displayed(self):
        return True

    def deplace(self, sens):
        self.clics.append(sens)
        if self.bloque:
            return
        index = self.annee * 12 + self.mois - 1 + sens
        self.annee, self.mois = divmod(index, 12)
        self.mois += 1

    def find_element(self, by, value):
        if value.endswith("o_header_part"):
            return types.SimpleNamespace(
                text=f"{MOIS[self.mois].capitalize()} {self.annee}"
            )
        if value.endswith("o_next"):
            return mock.Mock(click=lambda: self.deplace(1))
        if value.endswith("o_previous"):
            return mock.Mock(click=lambda: self.deplace(-1))
        self.xpath_jour = value
        return self.jour


class TestSelecteurDeDate(BaseOutil):
    def choisir(self, calendrier, date):
        outil = self.outil()
        outil.driver.find_element.return_value = calendrier
        return outil.select_date(outil.driver, date)

    def test_avance_jusqu_au_mois_voulu(self):
        """Un mois plus loin se rejoint par o_next ; le jour se vise sans
        zéro en tête."""
        calendrier = Calendrier(10, 2030)
        jour = self.choisir(calendrier, datetime.date(2031, 1, 5))
        self.assertIs(jour, calendrier.jour)
        self.assertEqual(calendrier.clics, [1, 1, 1])
        self.assertIn("normalize-space(text())='5'", calendrier.xpath_jour)

    def test_recule_jusqu_au_mois_voulu(self):
        """Un mois passé se rejoint par o_previous."""
        calendrier = Calendrier(3, 2030)
        self.choisir(calendrier, datetime.date(2029, 12, 25))
        self.assertEqual(calendrier.clics, [-1, -1, -1])

    def test_mois_courant_ne_clique_rien(self):
        """Le mois affiché est le bon : aucun bouton n'est cliqué."""
        calendrier = Calendrier(8, 2030)
        self.choisir(calendrier, datetime.date(2030, 8, 15))
        self.assertEqual(calendrier.clics, [])

    def test_plus_de_deux_ans_d_ecart_est_refuse(self):
        """Au-delà de 24 changements de mois, RuntimeError est levée."""
        with self.assertRaises(RuntimeError):
            self.choisir(Calendrier(1, 2030), datetime.date(2033, 1, 1))

    def test_en_tete_qui_ne_change_pas_expire(self):
        """Un clic qui ne change pas l'en-tête fait expirer l'attente."""
        with self.assertRaises(TimeoutException):
            self.choisir(
                Calendrier(1, 2030, bloque=True), datetime.date(2030, 5, 1)
            )

    def test_lecture_de_l_en_tete_francais(self):
        """L'en-tête est lu sans égard à la casse, accents compris."""
        outil = self.outil()
        for texte, attendu in (
            ("Février 2031", (2, 2031)),
            ("aout 2030", (8, 2030)),
            ("DÉCEMBRE 2029", (12, 2029)),
        ):
            entete = types.SimpleNamespace(text=texte)
            picker = mock.Mock(**{"find_element.return_value": entete})
            mois, annee, brut = outil._get_visible_month_year(picker)
            self.assertEqual((mois, annee), attendu)
            self.assertEqual(brut, texte)


SVG_SOMBRE = (
    '<svg width="10" data-darkreader-inline-fill="#000"'
    ' style="--darkreader-inline-fill: #000; fill: red">'
    '<style class="darkreader darkreader--sync">.x{}</style><g/></svg>'
)


class TestSvg(BaseOutil):
    def test_svg_autonome_nettoie_dark_reader(self):
        """Les attributs, variables et styles de Dark Reader sont retirés ;
        le namespace et la déclaration XML sont ajoutés."""
        outil = self.outil()
        svg = outil._svg_autonome(SVG_SOMBRE)
        self.assertTrue(svg.startswith('<?xml version="1.0"'))
        self.assertNotIn("darkreader", svg)
        self.assertIn('<svg xmlns="http://www.w3.org/2000/svg" ', svg)
        self.assertIn("fill: red", svg)
        self.assertIn("<g/>", svg)

    def test_namespace_deja_present_n_est_pas_double(self):
        """Un SVG qui a déjà son namespace n'en reçoit pas un second."""
        outil = self.outil()
        svg = outil._svg_autonome(
            '<svg xmlns="http://www.w3.org/2000/svg" width="1"></svg>'
        )
        self.assertEqual(svg.count("xmlns="), 1)

    def test_extraction(self):
        """Le SVG du conteneur est extrait et rendu autonome ; absent ou
        en erreur, rien n'est rendu."""
        outil = self.outil()
        outil.driver.execute_script.return_value = "<svg ><g/></svg>"
        svg = outil.extraire_svg_graphique_by_3d("demo_conteneur")
        self.assertIn("xmlns", svg)
        self.assertEqual(
            outil.driver.execute_script.call_args.args[1], "demo_conteneur"
        )
        outil.driver.execute_script.return_value = None
        self.assertIsNone(outil.extraire_svg_graphique_by_3d())
        outil.driver.execute_script.side_effect = WebDriverException()
        self.assertIsNone(outil.extraire_svg_graphique_by_3d())

    def test_telechargement_ecrit_le_fichier(self):
        """Le SVG est écrit, le dossier créé au besoin."""
        outil = self.outil()
        outil.driver.execute_script.return_value = "<svg ><g/></svg>"
        chemin = os.path.join(self.dossier, "sous", "demo.svg")
        self.assertTrue(outil.telecharger_svg_graphique(chemin))
        with open(chemin, encoding="utf-8") as fichier:
            self.assertIn("<g/>", fichier.read())

    def test_graphique_absent_rien_n_est_ecrit(self):
        """Sans graphique, rien n'est écrit et le retour est faux."""
        outil = self.outil()
        outil.driver.execute_script.return_value = None
        chemin = os.path.join(self.dossier, "demo.svg")
        self.assertFalse(outil.telecharger_svg_graphique(chemin))
        self.assertFalse(os.path.exists(chemin))

    def test_conversion_png_par_capture(self):
        """Le conteneur est centré puis capturé ; introuvable, la
        conversion rend faux."""
        outil = self.outil()
        cible = element()
        chemin = os.path.join(self.dossier, "demo.png")
        with mock.patch.object(outil, "get_element", return_value=cible):
            self.assertTrue(
                outil.convertir_svg_en_png_via_selenium("c", chemin)
            )
        cible.screenshot.assert_called_once_with(chemin)
        with mock.patch.object(
            outil, "get_element", side_effect=TimeoutException()
        ):
            self.assertFalse(
                outil.convertir_svg_en_png_via_selenium("c", chemin)
            )
        with mock.patch.object(outil, "get_element", return_value=None):
            self.assertFalse(
                outil.convertir_svg_en_png_via_selenium("c", chemin)
            )


class TestTelechargements(BaseOutil):
    def creer(self, nom):
        with open(os.path.join(self.dossier, nom), "w") as fichier:
            fichier.write("demo")

    def test_liste_initiale_locale(self):
        """La liste initiale est le contenu du dossier, vide s'il manque."""
        outil = self.outil()
        self.creer("ancien.pdf")
        self.assertEqual(outil.get_init_list_file_unique(), {"ancien.pdf"})
        outil.default_download_dir_path = os.path.join(self.dossier, "absent")
        self.assertEqual(outil.get_init_list_file_unique(), set())

    def test_liste_initiale_par_le_reseau(self):
        """Sur une grille, la liste vient du pilote."""
        outil = self.outil("--use_network", GRILLE)
        outil.driver.get_downloadable_files.return_value = ["a.pdf", "a.pdf"]
        self.assertEqual(outil.get_init_list_file_unique(), {"a.pdf"})

    def test_un_fichier_part_est_attendu_jusqu_a_la_fin(self):
        """Un .part n'est pas un fichier fini : l'attente dure jusqu'à ce
        qu'il porte son nom final, qui est retenu."""
        outil = self.outil()
        self.creer("ancien.pdf")
        self.creer("rapport_demo.pdf.part")

        def fin_du_telechargement(_):
            os.rename(
                os.path.join(self.dossier, "rapport_demo.pdf.part"),
                os.path.join(self.dossier, "rapport_demo.pdf"),
            )

        self.sleep.side_effect = fin_du_telechargement
        documents = {}
        connus = outil.download_file_unique(
            {"ancien.pdf"}, set(), documents, "demo"
        )
        self.assertEqual(connus, {"rapport_demo.pdf"})
        self.assertEqual(
            documents["demo"], os.path.join(self.dossier, "rapport_demo.pdf")
        )
        self.assertEqual(self.sleep.call_count, 1)

    def test_un_fichier_deja_retenu_n_est_pas_repris(self):
        """Un fichier déjà attribué à un document précédent est ignoré."""
        outil = self.outil()
        self.creer("premier.pdf")

        def second_arrive(_):
            self.creer("second.pdf")

        self.sleep.side_effect = second_arrive
        documents = {}
        connus = outil.download_file_unique(
            set(), {"premier.pdf"}, documents, "deux"
        )
        self.assertEqual(connus, {"premier.pdf", "second.pdf"})
        self.assertTrue(documents["deux"].endswith("second.pdf"))

    def test_par_le_reseau_le_fichier_est_rapatrie(self):
        """Sur une grille, le nouveau fichier est rapatrié dans le dossier
        de téléchargement."""
        outil = self.outil("--use_network", GRILLE)
        outil.driver.get_downloadable_files.return_value = ["a.pdf", "b.pdf"]
        documents = {}
        outil.download_file_unique({"a.pdf"}, set(), documents, "demo")
        outil.driver.download_file.assert_called_once_with(
            "b.pdf", target_directory=self.dossier
        )

    def test_sans_fichier_l_attente_abandonne_apres_une_heure(self):
        """Sans nouveau fichier, l'attente abandonne après 3600 relevés et
        rend un ensemble vide."""
        outil = self.outil()
        documents = {}
        self.assertEqual(
            outil.download_file_unique(set(), set(), documents, "demo"), set()
        )
        self.assertEqual(self.sleep.call_count, 3599)
        self.assertEqual(documents, {})

    def test_impression_des_documents_en_json(self):
        """Les documents s'impriment en JSON entre =DATA= et =ENDDATA=."""
        outil = self.outil()
        outil.print_download_file_unique({"demo": "/demo/a.pdf"}, True)
        lignes = [
            c.args[0] if c.args else "" for c in self.print.call_args_list
        ]
        debut = lignes.index("=DATA=")
        self.assertEqual(lignes[debut + 2], "=ENDDATA=")
        self.assertEqual(
            json.loads(lignes[debut + 1]),
            {"document": {"demo": "/demo/a.pdf"}, "has_error": True},
        )


class TestEnregistrement(BaseOutil):
    def outil_enregistreur(self, *argv):
        outil = self.outil("--record_mode", *argv)
        outil.video_recorder = mock.Mock()
        return outil

    def test_sans_mode_enregistrement_rien_ne_demarre(self):
        """Sans --record_mode, start_record ne fait rien."""
        self.outil().start_record()
        self.sleep.assert_not_called()

    def test_demarrage_apres_le_delai_demande(self):
        """Le délai de départ est attendu, puis l'enregistreur démarre."""
        outil = self.outil_enregistreur("--record_wait_before_start_time", "2")
        outil.start_record()
        self.sleep.assert_called_once_with(2)
        outil.video_recorder.start.assert_called_once_with()

    def test_synchro_incomplete_demarre_sans_ecrire(self):
        """Un seul des deux fichiers de synchro : l'erreur est dite, aucun
        fichier n'est écrit, et l'enregistrement démarre quand même."""
        for option in ("--sync_file_record_read", "--sync_file_record_write"):
            outil = self.outil_enregistreur(option, "demo")
            with mock.patch("builtins.open") as ouvre:
                outil.start_record()
            ouvre.assert_not_called()
            outil.video_recorder.start.assert_called_once_with()

    def test_synchro_ecrit_puis_attend_l_autre_fichier(self):
        """Avec les deux fichiers, le sien est écrit, puis l'attente dure
        jusqu'à ce que l'autre existe."""
        outil = self.outil_enregistreur(
            "--sync_file_record_write",
            "A",
            "--sync_file_record_read",
            "B",
        )
        reponses = iter([False, True])
        guettes = []
        vrai_exists = os.path.exists

        def existe(chemin):
            if not str(chemin).startswith("/tmp/erplibre_sync_temp_file"):
                return vrai_exists(chemin)
            guettes.append(chemin)
            return next(reponses)

        with (
            mock.patch("builtins.open", mock.mock_open()) as ouvre,
            mock.patch.object(
                selenium_lib.os.path, "exists", side_effect=existe
            ),
        ):
            outil.start_record()
        ouvre.assert_called_once_with("/tmp/erplibre_sync_temp_fileA", "w")
        self.assertEqual(guettes, ["/tmp/erplibre_sync_temp_fileB"] * 2)
        self.sleep.assert_called_once_with(0.001)
        outil.video_recorder.start.assert_called_once_with()

    def test_arret_convertit_en_mp4_et_lit_le_mp4(self):
        """L'arrêt convertit le .webm en .mp4 et lit le .mp4."""
        outil = self.outil_enregistreur("--selenium_video_auto_play_video")
        with mock.patch.object(selenium_lib.os, "popen") as popen:
            outil.stop_record()
        outil.video_recorder.stop.assert_called_once_with()
        conversion, lecture = [c.args[0] for c in popen.call_args_list]
        self.assertTrue(conversion.startswith("ffmpeg -i "))
        self.assertIn("video_demo.webm", conversion)
        self.assertTrue(conversion.endswith("video_demo.mp4"))
        self.assertEqual(lecture, "vlc ./screencasts/video_demo.mp4")
        self.assertEqual(
            self.sleep.call_args_list, [mock.call(2), mock.call(5)]
        )

    def test_arret_sans_conversion_lit_le_webm(self):
        """Sans conversion, la lecture porte sur le .webm."""
        outil = self.outil_enregistreur("--selenium_video_auto_play_video")
        outil.config.selenium_video_auto_convert_mp4 = False
        with mock.patch.object(selenium_lib.os, "popen") as popen:
            outil.stop_record()
        popen.assert_called_once_with("vlc ./screencasts/video_demo.webm")

    def test_arret_sans_enregistrement_ne_lance_rien(self):
        """Sans --record_mode, stop_record ne fait que sa pause."""
        with mock.patch.object(selenium_lib.os, "popen") as popen:
            self.outil().stop_record()
        popen.assert_not_called()
        self.sleep.assert_called_once_with(2)


class TestOnboarding(BaseOutil):
    def test_couper_vide_l_etat_puis_ecrit_faux(self):
        """La coupure vide l'état de tour puis écrit False."""
        outil = self.outil()
        outil.driver.execute_async_script.return_value = {"ok": True}
        self.assertEqual(
            outil.odoo_disable_onboarding(), (True, "Onboarding coupé")
        )
        outil.driver.execute_script.assert_called_once_with(
            selenium_lib._JS_TOUR_ETAT_EFFACE
        )
        self.assertIs(
            outil.driver.execute_async_script.call_args.args[1], False
        )

    def test_etat_non_vide_n_ecrit_rien(self):
        """Si l'état de tour ne se vide pas, rien n'est écrit en base."""
        outil = self.outil()
        outil.driver.execute_script.side_effect = WebDriverException("bloqué")
        self.assertEqual(
            outil.odoo_disable_onboarding(),
            (False, "état de tour non vidé : bloqué"),
        )
        outil.driver.execute_async_script.assert_not_called()

    def test_ecriture_refusee_ou_vide(self):
        """Une réponse vide, un refus ou une exception rendent faux avec
        leur message."""
        outil = self.outil()
        appel = outil.driver.execute_async_script
        appel.return_value = None
        self.assertEqual(outil.odoo_set_onboarding(1), (False, "réponse vide"))
        self.assertIs(appel.call_args.args[1], True)
        appel.return_value = {"ok": False, "message": "refus demo"}
        self.assertEqual(outil.odoo_set_onboarding(0), (False, "refus demo"))
        appel.side_effect = WebDriverException("coupé")
        ok, message = outil.odoo_set_onboarding(True)
        self.assertFalse(ok)
        self.assertIn("coupé", message)

    def test_lecture(self):
        """La lecture rend un booléen, ou None quand la session ne
        répond pas."""
        outil = self.outil()
        appel = outil.driver.execute_async_script
        appel.return_value = {"ok": True, "valeur": 1}
        self.assertIs(outil.odoo_read_onboarding(), True)
        appel.return_value = {"ok": True, "valeur": 0}
        self.assertIs(outil.odoo_read_onboarding(), False)
        appel.return_value = {"ok": False, "message": "x"}
        self.assertIsNone(outil.odoo_read_onboarding())
        appel.side_effect = WebDriverException()
        self.assertIsNone(outil.odoo_read_onboarding())

    def test_registre_des_tours_jamais_pret(self):
        """Un client web qui ne finit pas de charger rend None avec la
        dernière étape vue."""
        outil = self.outil()
        outil.driver.execute_script.side_effect = WebDriverException()
        horloge = itertools.chain([0, 0], itertools.repeat(1000))
        with mock.patch.object(
            selenium_lib.time, "time", side_effect=lambda: next(horloge)
        ):
            ok, message = outil.odoo_wait_tour_registry("demo_tour", 10)
        self.assertIsNone(ok)
        self.assertIn("non prêt en 10 s", message)
        self.assertIn("page en chargement", message)
        self.sleep.assert_called_once_with(0.5)


if __name__ == "__main__":
    unittest.main()
