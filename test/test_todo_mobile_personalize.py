#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""TODO › Exécution › Run › Mobile : la personnalisation de l'application.

Aucune commande ne part : l'exécuteur est un Mock qui retient ce qu'on lui
passe, shutil.which et la famille de paquets sont doublés.

Ce que ces tests gardent :

- rsync et perl, qu'appelle rename_android.sh, se vérifient avant la
  première question ; un outil absent se propose à l'installation, la
  commande affichée avant la question, et un refus arrête tout sans rien
  lancer ;
- un renommage en échec arrête l'installation là : ni image, ni
  compilation, ni écriture de `src/.env.production` ; la commande qui remet
  le dépôt s'affiche et ne s'exécute pas ;
- l'image vient d'un chemin tapé, du navigateur de fichiers (repli sur la
  saisie quand urwid manque ou qu'on en sort sans rien) ou d'Android Studio ;
  un fichier absent ou qui n'est pas une image est nommé et redemandé ;
  ImageMagick absent se propose à l'installation, et un refus garde l'image ;
- les icônes produites : leurs tailles par densité, l'extension du fichier
  présent gardée, la SVG rasterisée d'abord (Inkscape ou ImageMagick), les
  logos recopiés et les XML adaptatifs repointés sur `@mipmap/` ; une
  commande en échec laisse l'application intacte et arrête la compilation.
"""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.argv = ["todo.py"]

from script.todo import (
    mobile_adb,  # noqa: E402
    mobile_icon,  # noqa: E402
    todo_i18n,  # noqa: E402
    todo_install,  # noqa: E402
)
from script.todo import todo as todo_module  # noqa: E402
from script.todo.todo import TODO  # noqa: E402


def _which(presents):
    """Un shutil.which qui ne trouve que les binaires de `presents`, un
    ensemble que le test peut remplir pendant l'appel."""
    return lambda binaire: f"/usr/bin/{binaire}" if binaire in presents else None


class LesOutilsDuRenommage(unittest.TestCase):
    def setUp(self):
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)
        self.todo = TODO.__new__(TODO)
        self.todo.execute = mock.Mock()
        self.todo.execute.exec_command_live.return_value = 0

    def _verifier(self, presents, reponses):
        """(rendu, input doublé, sortie) de _mobile_rename_preflight."""
        sortie = io.StringIO()
        with (
            mock.patch.object(
                todo_module.shutil, "which", side_effect=_which(presents)
            ),
            mock.patch.object(todo_install, "family", return_value="apt-get"),
            mock.patch("builtins.input", side_effect=reponses) as entree,
            contextlib.redirect_stdout(sortie),
        ):
            rendu = self.todo._mobile_rename_preflight()
        return rendu, entree, sortie.getvalue()

    def test_both_present_asks_nothing(self):
        rendu, entree, _ = self._verifier({"rsync", "perl"}, [])
        self.assertTrue(rendu)
        entree.assert_not_called()
        self.todo.execute.exec_command_live.assert_not_called()

    def test_a_refusal_installs_nothing_and_stops(self):
        rendu, entree, sortie = self._verifier({"perl"}, ["n"])
        self.assertFalse(rendu)
        self.assertEqual(1, entree.call_count)
        self.todo.execute.exec_command_live.assert_not_called()
        # La commande s'affiche AVANT la question, et seul l'outil absent
        # s'installe.
        self.assertIn("Will execute: sudo apt-get install -y rsync", sortie)
        self.assertIn("needs these missing tools: rsync", sortie)
        self.assertIn("the app is left as it is: rsync", sortie)

    def test_a_yes_installs_both_and_goes_on(self):
        presents = set()

        def installer(commande, **_kw):
            if "install" in commande:
                presents.update({"rsync", "perl"})
            return 0

        self.todo.execute.exec_command_live.side_effect = installer
        rendu, _, sortie = self._verifier(presents, ["y"])
        self.assertTrue(rendu)
        lances = [a[0][0] for a in self.todo.execute.exec_command_live.call_args_list]
        self.assertEqual(
            ["sudo apt-get update", "sudo apt-get install -y rsync perl"],
            lances,
        )
        self.assertNotIn("left as it is", sortie)

    def test_a_failed_install_stops(self):
        self.todo.execute.exec_command_live.return_value = 100
        rendu, _, sortie = self._verifier(set(), ["y"])
        self.assertFalse(rendu)
        self.assertIn("the app is left as it is: rsync, perl", sortie)

    def test_the_menu_stops_before_any_question_or_command(self):
        with (
            mock.patch.object(todo_module.dotenv, "find_dotenv"),
            mock.patch.object(todo_module.dotenv, "get_key", return_value=""),
            mock.patch.object(todo_module, "STRINGS_FILE", "/nulle/part"),
            mock.patch.object(TODO, "_mobile_rename_preflight", return_value=False),
            mock.patch("builtins.input") as entree,
        ):
            self.todo.callback_make_mobile_home({})
        entree.assert_not_called()
        self.todo.execute.exec_command_live.assert_not_called()


class UnRenommageEnEchec(unittest.TestCase):
    def setUp(self):
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)
        self.todo = TODO.__new__(TODO)
        self.todo.execute = mock.Mock()

    def _lancer(self, reponses, statut):
        """(commandes lancées, input doublé, set_key doublé, sortie)."""
        self.todo.execute.exec_command_live.return_value = statut
        sortie = io.StringIO()
        with (
            mock.patch.object(todo_module.dotenv, "find_dotenv"),
            mock.patch.object(todo_module.dotenv, "get_key", return_value=""),
            mock.patch.object(todo_module.dotenv, "set_key") as ecrire,
            mock.patch.object(todo_module, "STRINGS_FILE", "/nulle/part"),
            mock.patch.object(TODO, "_mobile_rename_preflight", return_value=True),
            mock.patch.object(mobile_adb, "adb_path", return_value=None),
            mock.patch("builtins.input", side_effect=reponses) as entree,
            contextlib.redirect_stdout(sortie),
        ):
            self.todo.callback_make_mobile_home({})
        lances = [a[0][0] for a in self.todo.execute.exec_command_live.call_args_list]
        return lances, entree, ecrire, sortie.getvalue()

    def test_the_failure_stops_before_the_picture_and_the_build(self):
        # Personnalisation : nom, paquet, site, sujet changé, débogage,
        # whisper, ABI, livereload, image oui par Android Studio.
        reponses = ["y", "", "", "", "Fiche", "", "", "", "", "y", "3"]
        lances, entree, ecrire, sortie = self._lancer(reponses, 1)
        self.assertEqual(1, len(lances))
        self.assertIn("./rename_android.sh", lances[0])
        self.assertEqual(len(reponses), entree.call_count)
        ecrire.assert_not_called()
        self.assertIn("Renaming the app failed (exit code 1)", sortie)
        self.assertIn("half-renamed", sortie)
        self.assertIn("git -C mobile/erplibre_home_mobile restore .", sortie)
        self.assertIn("git -C mobile/erplibre_home_mobile status --short", sortie)

    def test_the_restore_command_is_never_run(self):
        lances, _, _, _ = self._lancer([""], 127)
        self.assertFalse(any("restore" in c for c in lances), lances)

    def test_a_success_goes_on_to_the_build_questions(self):
        lances, entree, _, sortie = self._lancer(["", "1", ""], 0)
        self.assertEqual(2, len(lances))
        self.assertTrue(lances[-1].endswith("./mobile/compile_and_run.sh"))
        self.assertNotIn("Renaming the app failed", sortie)


PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 16
SVG = b'<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg"/>\n'
ADAPTATIVE = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
    '    <background android:drawable="@color/ic_launcher_background"/>\n'
    '    <foreground android:drawable="@drawable/ic_launcher_foreground"/>\n'
    "</adaptive-icon>\n"
)


def _fichier(dossier, nom, contenu):
    chemin = os.path.join(dossier, nom)
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "wb") as fh:
        fh.write(contenu)
    return chemin


class LeChoixDeLImage(unittest.TestCase):
    def setUp(self):
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)
        self.todo = TODO.__new__(TODO)
        self.todo.execute = mock.Mock()
        self.todo.execute.exec_command_live.return_value = 0
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.dossier = os.path.realpath(dossier.name)
        self.image = _fichier(self.dossier, "logo.png", PNG)
        self.texte = _fichier(self.dossier, "notes.txt", b"pas une image\n")

    def _demander(self, reponses, magick=("magick",), navigateur=None):
        """(rendu, input doublé, sortie) de _ask_mobile_picture."""
        sortie = io.StringIO()
        with (
            mock.patch.object(
                mobile_icon,
                "imagemagick",
                return_value=list(magick) if magick else None,
            ),
            mock.patch.object(TODO, "_mobile_file_browser", return_value=navigateur),
            mock.patch.object(todo_install, "family", return_value="apt-get"),
            mock.patch("builtins.input", side_effect=reponses) as entree,
            contextlib.redirect_stdout(sortie),
        ):
            rendu = self.todo._ask_mobile_picture()
        return rendu, entree, sortie.getvalue()

    @staticmethod
    def _navigateur(choix):
        """Un module de navigateur dont le parcours choisit `choix`, ou
        rien quand `choix` est None."""
        demarrages = []

        class FileBrowser:
            def __init__(self, depart, rappel):
                demarrages.append(depart)
                self.rappel = rappel

            def run_main_frame(self):
                if choix is not None:
                    self.rappel(choix)

        module = mock.Mock(FileBrowser=FileBrowser)
        module.demarrages = demarrages
        return module

    def test_enter_types_a_path(self):
        rendu, entree, _ = self._demander(["", self.image])
        self.assertEqual((TODO.MOBILE_PICTURE_FILE, self.image), rendu)
        self.assertEqual(2, entree.call_count)
        self.todo.execute.exec_command_live.assert_not_called()

    def test_a_bad_path_is_named_and_asked_again(self):
        absent = os.path.join(self.dossier, "absent.png")
        rendu, entree, sortie = self._demander(["1", absent, self.texte, self.image])
        self.assertEqual((TODO.MOBILE_PICTURE_FILE, self.image), rendu)
        self.assertIn(f"No such file: {absent}", sortie)
        self.assertIn(f"Not a PNG, JPEG, SVG or WebP image: {self.texte}", sortie)
        self.assertEqual(4, entree.call_count)

    def test_an_empty_path_keeps_the_picture(self):
        rendu, _, sortie = self._demander(["1", ""])
        self.assertIsNone(rendu)
        self.assertIn("The app picture stays as it is.", sortie)

    def test_the_browser_picks_the_file(self):
        navigateur = self._navigateur(self.image)
        rendu, entree, _ = self._demander(["2"], navigateur=navigateur)
        self.assertEqual((TODO.MOBILE_PICTURE_FILE, self.image), rendu)
        self.assertEqual(1, entree.call_count)
        self.assertEqual([os.path.expanduser("~")], navigateur.demarrages)

    def test_without_urwid_the_path_is_typed(self):
        rendu, entree, sortie = self._demander(["2", self.image])
        self.assertEqual((TODO.MOBILE_PICTURE_FILE, self.image), rendu)
        self.assertIn("needs urwid: type the path instead", sortie)
        self.assertIn("Image path", entree.call_args_list[-1][0][0])

    def test_leaving_the_browser_or_a_bad_pick_falls_back_to_typing(self):
        for choix in (None, self.texte):
            with self.subTest(choix=choix):
                rendu, entree, _ = self._demander(
                    ["2", self.image], navigateur=self._navigateur(choix)
                )
                self.assertEqual((TODO.MOBILE_PICTURE_FILE, self.image), rendu)
                self.assertEqual(2, entree.call_count)

    def test_three_is_android_studio_and_zero_keeps(self):
        self.assertEqual((TODO.MOBILE_PICTURE_STUDIO, None), self._demander(["3"])[0])
        rendu, _, sortie = self._demander(["9", "0"])
        self.assertIsNone(rendu)
        self.assertIn("Unknown choice: 9", sortie)

    def test_without_imagemagick_a_refusal_keeps_the_picture(self):
        rendu, entree, sortie = self._demander(["1", self.image, "n"], magick=None)
        self.assertIsNone(rendu)
        self.todo.execute.exec_command_live.assert_not_called()
        self.assertIn("Will execute: sudo apt-get install -y imagemagick", sortie)
        self.assertIn("ImageMagick is still missing", sortie)
        self.assertEqual(
            "Install ImageMagick? (y/N): ", entree.call_args_list[-1][0][0]
        )

    def test_without_imagemagick_a_yes_installs_it(self):
        presents = []

        def installer(commande, **_kw):
            if "install" in commande:
                presents.append("magick")
            return 0

        self.todo.execute.exec_command_live.side_effect = installer
        sortie = io.StringIO()
        with (
            mock.patch.object(
                mobile_icon,
                "imagemagick",
                side_effect=lambda: ["magick"] if presents else None,
            ),
            mock.patch.object(todo_install, "family", return_value="apt-get"),
            mock.patch("builtins.input", side_effect=["1", self.image, "y"]),
            contextlib.redirect_stdout(sortie),
        ):
            rendu = self.todo._ask_mobile_picture()
        self.assertEqual((TODO.MOBILE_PICTURE_FILE, self.image), rendu)
        self.assertEqual(
            ["sudo apt-get update", "sudo apt-get install -y imagemagick"],
            [a[0][0] for a in self.todo.execute.exec_command_live.call_args_list],
        )


class LesIcones(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.app = os.path.realpath(dossier.name)
        self.staging = os.path.join(self.app, "staging")

    def test_the_kind_comes_from_the_content(self):
        cas = {
            "a.png": (PNG, "png"),
            "a.jpg": (b"\xff\xd8\xff\xe0" + b"\0" * 8, "jpeg"),
            "a.webp": (b"RIFF\0\0\0\0WEBPVP8L", "webp"),
            "a.svg": (SVG, "svg"),
            "png.txt": (PNG, "png"),
            "faux.png": (b"texte\n", None),
        }
        for nom, (contenu, attendu) in cas.items():
            with self.subTest(nom=nom):
                chemin = _fichier(self.app, nom, contenu)
                self.assertEqual(attendu, mobile_icon.image_kind(chemin))
        self.assertIsNone(mobile_icon.image_kind(os.path.join(self.app, "x")))

    def test_magick_then_convert_then_nothing(self):
        for presents, attendu in (
            ({"magick", "convert"}, ["magick"]),
            ({"convert"}, ["convert"]),
            (set(), None),
        ):
            with self.subTest(presents=presents):
                self.assertEqual(attendu, mobile_icon.imagemagick(_which(presents)))

    def test_the_plan_keeps_the_extension_on_disk(self):
        res = os.path.join(self.app, mobile_icon.RES_DIR)
        _fichier(res, "mipmap-mdpi/ic_launcher.webp", b"")
        _fichier(res, "mipmap-hdpi/ic_launcher.png", b"")
        icones = mobile_icon.plan(self.app)
        self.assertEqual(16, len(icones))
        attendu = {
            "mipmap-mdpi/ic_launcher.webp": (48, 48),
            "mipmap-mdpi/ic_launcher_round.png": (48, 48),
            "mipmap-mdpi/ic_launcher_foreground.png": (66, 108),
            "mipmap-hdpi/ic_launcher.png": (72, 72),
            "mipmap-hdpi/ic_launcher_foreground.png": (99, 162),
            "mipmap-xhdpi/ic_launcher_round.png": (96, 96),
            "mipmap-xhdpi/ic_launcher_foreground.png": (132, 216),
            "mipmap-xxhdpi/ic_launcher.png": (144, 144),
            "mipmap-xxhdpi/ic_launcher_foreground.png": (198, 324),
            "mipmap-xxxhdpi/ic_launcher.png": (192, 192),
            "mipmap-xxxhdpi/ic_launcher_foreground.png": (264, 432),
        }
        lus = {os.path.relpath(r, mobile_icon.RES_DIR): (c, t) for r, c, t in icones}
        for relatif, tailles in attendu.items():
            self.assertEqual(tailles, lus[relatif], relatif)
        self.assertEqual((mobile_icon.PLAYSTORE, 512, 512), icones[-1])

    def test_the_commands_of_a_raster_picture(self):
        icones = [
            ("res/mipmap-mdpi/ic_launcher.webp", 48, 48),
            ("res/mipmap-mdpi/ic_launcher_foreground.png", 66, 108),
        ]
        self.assertEqual(
            [
                [
                    "magick",
                    "/img/logo.png",
                    "-background",
                    "none",
                    "-resize",
                    "48x48",
                    "-gravity",
                    "center",
                    "-extent",
                    "48x48",
                    "-define",
                    "webp:lossless=true",
                    "/stage/res/mipmap-mdpi/ic_launcher.webp",
                ],
                [
                    "magick",
                    "/img/logo.png",
                    "-background",
                    "none",
                    "-resize",
                    "66x66",
                    "-gravity",
                    "center",
                    "-extent",
                    "108x108",
                    "/stage/res/mipmap-mdpi/ic_launcher_foreground.png",
                ],
            ],
            mobile_icon.commands(
                "/img/logo.png",
                "png",
                "/stage",
                icones,
                ["magick"],
                "/usr/bin/inkscape",
            ),
        )

    def test_an_svg_is_rasterized_first(self):
        icones = [("res/a.png", 48, 48)]
        avec = mobile_icon.commands(
            "/img/logo.svg",
            "svg",
            "/stage",
            icones,
            ["convert"],
            "/usr/bin/inkscape",
        )
        self.assertEqual(
            [
                "/usr/bin/inkscape",
                "/img/logo.svg",
                "--export-type=png",
                "--export-filename=/stage/source.png",
                "--export-width=1024",
            ],
            avec[0],
        )
        sans = mobile_icon.commands(
            "/img/logo.svg", "svg", "/stage", icones, ["convert"]
        )
        self.assertEqual(
            [
                "convert",
                "-background",
                "none",
                "-density",
                "300",
                "/img/logo.svg",
                "-resize",
                "1024x1024",
                "/stage/source.png",
            ],
            sans[0],
        )
        for etapes in (avec, sans):
            self.assertEqual("/stage/source.png", etapes[1][1])

    def test_install_copies_the_logos_and_points_the_xml_to_mipmap(self):
        icones = mobile_icon.plan(self.app)
        for relatif, _c, _t in icones:
            _fichier(self.staging, relatif, relatif.encode())
        for relatif in mobile_icon.ADAPTIVE_XML:
            _fichier(self.app, relatif, ADAPTATIVE.encode())
        ecrits = mobile_icon.install(self.staging, self.app, icones)
        self.assertEqual(16 + 2 + 2, len(ecrits))
        for relatif in mobile_icon.ASSET_COPIES:
            with open(os.path.join(self.app, relatif), "rb") as fh:
                self.assertEqual(mobile_icon.PLAYSTORE.encode(), fh.read())
        for relatif in mobile_icon.ADAPTIVE_XML:
            with open(os.path.join(self.app, relatif), encoding="utf-8") as fh:
                texte = fh.read()
            self.assertIn('android:drawable="@mipmap/ic_launcher_foreground"', texte)
            self.assertIn('android:drawable="@color/ic_launcher_background"', texte)
            self.assertNotIn("@drawable/ic_launcher_foreground", texte)


class LaPoseDeLImage(unittest.TestCase):
    def setUp(self):
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)
        self.todo = TODO.__new__(TODO)
        self.todo.execute = mock.Mock()
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.image = _fichier(os.path.realpath(dossier.name), "logo.png", PNG)

    def _poser(self, statuts):
        """(rendu, commandes lancées, install doublé, sortie)."""
        self.todo.execute.exec_command_live.side_effect = statuts
        sortie = io.StringIO()
        with (
            mock.patch.object(mobile_icon, "imagemagick", return_value=["magick"]),
            mock.patch.object(todo_module.shutil, "which", return_value=None),
            mock.patch.object(mobile_icon, "install", return_value=["a", "b"]) as poser,
            contextlib.redirect_stdout(sortie),
        ):
            rendu = self.todo._apply_mobile_picture(self.image)
        lances = [a[0][0] for a in self.todo.execute.exec_command_live.call_args_list]
        return rendu, lances, poser, sortie.getvalue()

    def test_every_icon_is_made_then_installed(self):
        rendu, lances, poser, sortie = self._poser([0] * 16)
        self.assertTrue(rendu)
        self.assertEqual(16, len(lances))
        self.assertTrue(all(c.startswith("magick ") for c in lances))
        self.assertIn("ic_launcher-playstore.png", lances[-1])
        poser.assert_called_once()
        self.assertIn(f"App picture set from {self.image}: 2 files written.", sortie)

    def test_a_failed_command_installs_nothing(self):
        rendu, lances, poser, sortie = self._poser([0, 1])
        self.assertFalse(rendu)
        self.assertEqual(2, len(lances))
        poser.assert_not_called()
        self.assertIn("Making the icons failed (exit code 1)", sortie)

    def test_the_menu_applies_the_picture_after_the_rename(self):
        """Personnalisation, image par fichier : la pose vient après le
        renommage, et son échec arrête la compilation."""
        reponses = ["y", "", "", "", "", "", "", "", "", "y", "", ""]
        for pose, attendu in ((True, 2), (False, 1)):
            with self.subTest(pose=pose):
                self.todo.execute = mock.Mock()
                self.todo.execute.exec_command_live.return_value = 0
                with (
                    mock.patch.object(todo_module.dotenv, "find_dotenv"),
                    mock.patch.object(todo_module.dotenv, "get_key", return_value=""),
                    mock.patch.object(todo_module.dotenv, "set_key"),
                    mock.patch.object(todo_module, "STRINGS_FILE", "/nulle/part"),
                    mock.patch.object(
                        TODO, "_mobile_rename_preflight", return_value=True
                    ),
                    mock.patch.object(
                        TODO,
                        "_ask_mobile_picture",
                        return_value=(TODO.MOBILE_PICTURE_FILE, self.image),
                    ),
                    mock.patch.object(
                        TODO, "_apply_mobile_picture", return_value=pose
                    ) as appliquer,
                    mock.patch.object(mobile_adb, "adb_path", return_value=None),
                    mock.patch("builtins.input", side_effect=reponses),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    self.todo.callback_make_mobile_home({})
                appliquer.assert_called_once_with(self.image)
                lances = self.todo.execute.exec_command_live.call_args_list
                self.assertEqual(attendu, len(lances))
                self.assertIn("./rename_android.sh", lances[0][0][0])


if __name__ == "__main__":
    unittest.main()
