#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Proposer de retirer un thème SEULEMENT quand il est en cause.

La propriété qui porte tout : deux conditions, jamais une seule. Un
thème doit être installé — sinon il n'y a rien à retirer — ET son nom
doit figurer dans ce que la commande vient d'écrire. Offrir la
désinstallation à chaque échec reviendrait à proposer de casser le
design du site pour une panne qui n'a rien à voir.

La question se pose à chaque échec, et non une seule fois à l'étape 1 :
un thème devient incompatible à un PALIER précis, des heures plus tard,
et une question posée au départ ne le voit pas venir.
"""

import io
import os
import shutil
import sys
import tempfile
import unittest

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_error_retry_loop import THEME, error_menu  # noqa: E402

from script.todo import todo_i18n  # noqa: E402
from script.todo.todo_upgrade import TodoUpgrade  # noqa: E402


class TestTheDetection(unittest.TestCase):
    def setUp(self):
        self.obj = TodoUpgrade.__new__(TodoUpgrade)
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)
        self.obj.log_dir = lambda: self.dossier
        self.obj.current_step = "4.5.J - Migrate database"
        self.obj.step_slug = staticmethod(lambda msg: "etape")
        self.obj.installed_theme = lambda base: ["theme_buzzy"]

    def journal(self, texte):
        with io.open(
            os.path.join(self.dossier, "etape.log"), "w", encoding="utf-8"
        ) as handle:
            handle.write(texte)

    def test_a_theme_named_by_the_error_is_blamed(self):
        self.journal(
            "ERROR ... /addons/odoo_design-themes/theme_buzzy/data/x.xml"
        )
        self.assertEqual(
            self.obj.theme_blamed_by_the_error("db"), ["theme_buzzy"]
        )

    def test_an_error_that_never_mentions_it_blames_nothing(self):
        # C'est LA protection : une erreur de compte ne doit pas faire
        # proposer d'effacer le design du site.
        self.journal("ERROR relation discuss_channel does not exist")
        self.assertEqual(self.obj.theme_blamed_by_the_error("db"), [])

    def test_no_theme_installed_blames_nothing(self):
        self.obj.installed_theme = lambda base: []
        self.journal("theme_buzzy partout dans le journal")
        self.assertEqual(self.obj.theme_blamed_by_the_error("db"), [])

    def test_no_theme_installed_never_even_reads_the_log(self):
        # Le garde n'est pas décoratif : sans lui on ouvrirait et lirait
        # 64 ko à CHAQUE erreur d'une migration, pour une liste vide.
        lectures = []
        self.obj.installed_theme = lambda base: []
        self.obj.step_log_tail = lambda *a, **k: lectures.append(1) or ""
        self.obj.theme_blamed_by_the_error("db")
        self.assertEqual(lectures, [])

    def test_no_log_blames_nothing(self):
        # Sans journal on ne SAIT pas : accuser au hasard serait pire
        # que se taire.
        self.assertEqual(self.obj.theme_blamed_by_the_error("db"), [])

    def test_no_database_blames_nothing(self):
        self.journal("theme_buzzy")
        self.assertEqual(self.obj.theme_blamed_by_the_error(""), [])

    def test_only_the_themes_actually_named_are_returned(self):
        self.obj.installed_theme = lambda base: ["theme_buzzy", "theme_zap"]
        self.journal("erreur dans theme_zap/data/ir_asset.xml")
        self.assertEqual(
            self.obj.theme_blamed_by_the_error("db"), ["theme_zap"]
        )


class TestReadingTheTail(unittest.TestCase):
    def setUp(self):
        self.obj = TodoUpgrade.__new__(TodoUpgrade)
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)
        self.obj.log_dir = lambda: self.dossier
        self.obj.current_step = "etape"
        self.obj.step_slug = staticmethod(lambda msg: "etape")

    def test_it_reads_from_the_END(self):
        # Une mise à jour de modules écrit des dizaines de milliers de
        # lignes : charger tout le fichier pour en lire vingt coûterait
        # plus que l'erreur qu'on cherche.
        with io.open(
            os.path.join(self.dossier, "etape.log"), "w", encoding="utf-8"
        ) as handle:
            handle.write("debut\n" + ("x" * 100000) + "\nLA_FIN\n")
        fin = self.obj.step_log_tail(octets=1000)
        self.assertIn("LA_FIN", fin)
        self.assertNotIn("debut", fin)
        self.assertLessEqual(len(fin), 1100)

    def test_a_missing_log_is_empty_not_a_crash(self):
        self.assertEqual(self.obj.step_log_tail(), "")

    def test_no_step_is_empty(self):
        self.obj.current_step = ""
        self.assertEqual(self.obj.step_log_tail(), "")

    def test_broken_bytes_do_not_stop_it(self):
        # Un journal de migration mêle les encodages : refuser de le lire
        # ferait perdre la détection au moment où elle sert.
        with open(os.path.join(self.dossier, "etape.log"), "wb") as handle:
            handle.write(b"avant \xff\xfe theme_buzzy apres")
        self.assertIn("theme_buzzy", self.obj.step_log_tail())


class TestTheMenu(unittest.TestCase):
    """L'entrée du menu d'erreur (`_prompt_on_error`), jouée par le port
    scripté (`error_menu`) : ses actions sont des doubles."""

    def test_the_entry_is_conditional(self):
        # Affichée sans condition, elle proposerait de retirer le thème
        # à chaque erreur, quelle qu'elle soit.
        sans = error_menu(["c"]).events[0]["options"]
        avec = error_menu(["c"], themes=[THEME]).events[0]["options"]
        self.assertEqual(len(avec), len(sans) + 1)
        self.assertEqual(avec[5]["key"], "6")
        self.assertIn(THEME, avec[5]["label"])

    def test_the_branch_requires_a_blamed_theme(self):
        menu = error_menu(["6", "c"])
        self.assertEqual(menu.acts, [])
        self.assertEqual(menu.result, ("", False))

    def test_the_detection_runs_once_outside_the_loop(self):
        # La boucle peut tourner huit fois ; la détection lit un journal
        # et interroge la base.
        menu = error_menu(["2", "4", "c"], themes=[THEME])
        self.assertEqual(menu.detected, 1)

    def test_uninstalling_asks_for_a_retry(self):
        menu = error_menu(["6"], themes=[THEME])
        self.assertEqual(menu.result, ("1", True))

    def test_it_goes_through_the_real_terminal(self):
        # `uninstall_addons_theme.sh` finit par poser une question ; un
        # tube la rendrait invisible et l'on répondrait à l'aveugle.
        # `run_captured` fabrique un pseudo-terminal : l'invite s'affiche
        # comme sur un vrai, et le journal de désinstallation est gardé.
        menu = error_menu(["6"], themes=[THEME, f"{THEME}_web"])
        self.assertEqual(
            menu.acts,
            [
                (
                    "run_captured",
                    f"./script/addons/uninstall_addons_theme.sh db {theme}",
                )
                for theme in (THEME, f"{THEME}_web")
            ],
        )

    def test_the_label_is_translated(self):
        self.assertIn(
            "Uninstall the theme(s) the error names", todo_i18n.TRANSLATIONS
        )


if __name__ == "__main__":
    unittest.main()
