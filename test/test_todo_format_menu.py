#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu Code › formatage complet : le choix des dépôts dans les manifestes
locaux, et les deux commandes format_addon.py qu'il construit.

Les manifestes sont factices, sous un dossier temporaire. format_addon.py
n'est jamais lancé : `execute` et les réponses sont remplacés, si bien
qu'aucun outil ne s'installe et que rien ne passe par le réseau.
"""

import os
import shlex
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import format_menu, todo_i18n  # noqa: E402

PYTHON = "./.venv.erplibre/bin/python"
SCRIPT = "script/maintenance/format_addon.py"

MANIFESTE_PRINCIPAL = """<?xml version="1.0" encoding="UTF-8"?>
<manifest>
  <remote name="exemple" fetch="https://exemple.invalid/"/>
  <project name="depot_un.git" path="odoo18.0/addons/depot_un" remote="exemple"/>
  <project name="absent.git" path="odoo18.0/addons/absent" remote="exemple"/>
  <!-- <project name="commente.git" path="odoo18.0/addons/commente"/> -->
  <project name="outil_sans_chemin" remote="exemple"/>
</manifest>
"""

# Lu AVANT erplibre_manifest.xml, dans l'ordre alphabétique de repo : son
# doublon garde donc le premier rang, et l'autre déclaration est ignorée.
MANIFESTE_AJOUTE = """<?xml version="1.0" encoding="UTF-8"?>
<manifest>
  <project name="extension.git" path="script/extension_fictive" remote="x"/>
  <project name="depot_un.git" path="odoo18.0/addons/depot_un" remote="x"/>
</manifest>
"""


def fausse_racine(dossier, manifestes, dossiers):
    """Pose les `manifestes` ({nom: texte}) sous .repo/local_manifests et
    crée les `dossiers` (chemins relatifs) sous `dossier`."""
    locaux = os.path.join(dossier, ".repo", "local_manifests")
    os.makedirs(locaux)
    for nom, texte in manifestes.items():
        with open(os.path.join(locaux, nom), "w", encoding="utf-8") as fh:
            fh.write(texte)
    for chemin in dossiers:
        os.makedirs(os.path.join(dossier, chemin))


class Racine(unittest.TestCase):
    def setUp(self):
        self.racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.racine)
        fausse_racine(
            self.racine,
            {
                "erplibre_manifest.xml": MANIFESTE_PRINCIPAL,
                "ajout.xml": MANIFESTE_AJOUTE,
                "casse.xml": "<manifest><project",
            },
            [
                "odoo18.0/addons/depot_un",
                "odoo18.0/addons/commente",
                "outil_sans_chemin",
                "script/extension_fictive",
            ],
        )


class TestDepotsDuManifesteLocal(Racine):
    def test_existing_projects_in_load_order(self):
        depots, _ = format_menu.depots_du_manifeste_local(self.racine)
        self.assertEqual(
            depots,
            [
                "script/extension_fictive",
                "odoo18.0/addons/depot_un",
                "outil_sans_chemin",
            ],
        )

    def test_a_path_absent_from_disk_is_not_offered(self):
        depots, _ = format_menu.depots_du_manifeste_local(self.racine)
        self.assertNotIn("odoo18.0/addons/absent", depots)

    def test_a_commented_project_is_not_a_project(self):
        depots, _ = format_menu.depots_du_manifeste_local(self.racine)
        self.assertNotIn("odoo18.0/addons/commente", depots)

    def test_an_unreadable_manifest_is_reported_and_skipped(self):
        depots, illisibles = format_menu.depots_du_manifeste_local(self.racine)
        self.assertEqual(illisibles, [".repo/local_manifests/casse.xml"])
        self.assertTrue(depots)

    def test_no_local_manifest_offers_nothing(self):
        with tempfile.TemporaryDirectory() as vide:
            self.assertEqual(format_menu.depots_du_manifeste_local(vide), ([], []))


class TestCommandeFormat(unittest.TestCase):
    def test_the_preview_explains_and_checks(self):
        self.assertEqual(
            format_menu.commande_format(["a", "b"], apercu=True),
            [PYTHON, SCRIPT, "--explain", "--check", "a", "b"],
        )

    def test_the_run_writes(self):
        self.assertEqual(
            format_menu.commande_format(["a"]),
            [PYTHON, SCRIPT, "a"],
        )


class TestLeMenu(Racine):
    """La méthode du menu, de la liste affichée au second appel."""

    def setUp(self):
        super().setUp()
        ancienne = todo_i18n._current_lang
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", ancienne)

    def lancer(self, saisies, codes=(1, 0)):
        """Rend (valeur de retour, commandes lancées, texte affiché, nombre
        de questions posées)."""
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        todo.execute = mock.Mock()
        todo.execute.exec_command_live.side_effect = list(codes)
        imprime = []
        with (
            mock.patch.object(format_menu, "RACINE", self.racine),
            mock.patch("builtins.input", side_effect=saisies) as question,
            mock.patch(
                "builtins.print",
                side_effect=lambda *a, **k: imprime.append(" ".join(map(str, a))),
            ),
        ):
            rendu = todo._code_format_depots()
        lancees = [c.args[0] for c in todo.execute.exec_command_live.call_args_list]
        return rendu, lancees, "\n".join(imprime), question.call_count

    def test_one_repository_previews_then_formats_it(self):
        rendu, lancees, _, _ = self.lancer(["2", "y"])
        self.assertEqual(
            lancees,
            [
                shlex.join(
                    [PYTHON, SCRIPT, "--explain", "--check", "odoo18.0/addons/depot_un"]
                ),
                shlex.join([PYTHON, SCRIPT, "odoo18.0/addons/depot_un"]),
            ],
        )
        self.assertEqual(rendu, 0)

    def test_all_previews_each_repository_then_formats_those_that_change(self):
        """Un aperçu par dépôt ; un seul formatage, des seuls dépôts dont
        l'aperçu annonce un changement."""
        _, lancees, texte, _ = self.lancer(["all", "y"], codes=(1, 0, 1, 0))
        self.assertEqual(
            lancees[:3],
            [
                shlex.join([PYTHON, SCRIPT, "--explain", "--check", chemin])
                for chemin in (
                    "script/extension_fictive",
                    "odoo18.0/addons/depot_un",
                    "outil_sans_chemin",
                )
            ],
        )
        self.assertEqual(
            lancees[3:],
            [
                shlex.join(
                    [PYTHON, SCRIPT, "script/extension_fictive", "outil_sans_chemin"]
                )
            ],
        )
        self.assertIn("script/extension_fictive, outil_sans_chemin", texte)

    def test_a_refused_repository_does_not_block_the_others(self):
        """format_addon.py refuse tout un appel dès qu'un chemin est refusé
        (un dossier sans dépôt propre, sous ERPLibre) : son dépôt est dit
        laissé tel quel, les autres sont formatés."""
        rendu, lancees, texte, questions = self.lancer(["all", "y"], codes=(1, 2, 1, 0))
        self.assertIn("odoo18.0/addons/depot_un", texte)
        self.assertIn("code 2", texte)
        self.assertEqual(questions, 2)
        self.assertEqual(
            lancees[3],
            shlex.join(
                [PYTHON, SCRIPT, "script/extension_fictive", "outil_sans_chemin"]
            ),
        )
        self.assertEqual(rendu, 0)

    def test_the_list_shows_each_repository_with_its_number(self):
        _, _, texte, _ = self.lancer([""])
        self.assertIn("[1] script/extension_fictive", texte)
        self.assertIn("[3] outil_sans_chemin", texte)
        self.assertIn(".repo/local_manifests/casse.xml", texte)

    def test_nothing_is_written_without_a_yes(self):
        for refus in ("", "n", "non"):
            with self.subTest(refus=refus):
                rendu, lancees, _, _ = self.lancer(["1", refus])
                self.assertIsNone(rendu)
                self.assertEqual(len(lancees), 1)
                self.assertIn("--check", lancees[0])

    def test_a_clean_preview_asks_nothing_more(self):
        """Rien à changer : aucune question, et le message ne prétend pas
        qu'un dépôt sans norme déclarée a été jugé en entier."""
        rendu, lancees, texte, questions = self.lancer(["1"], codes=(0,))
        self.assertEqual(rendu, 0)
        self.assertEqual(len(lancees), 1)
        self.assertEqual(questions, 1)
        self.assertIn(
            todo_i18n.t(
                "Nothing to format in what the norm of these repositories judges."
            ),
            texte,
        )
        self.assertIn("never formatted whole", texte)

    def test_only_failed_previews_ask_nothing_and_return_their_code(self):
        rendu, lancees, texte, questions = self.lancer(["1"], codes=(2,))
        self.assertIn("code 2", texte)
        self.assertEqual(questions, 1)
        self.assertEqual(len(lancees), 1)
        self.assertEqual(rendu, 2)

    def test_an_empty_or_wrong_choice_runs_nothing(self):
        for saisie in ("", "9", "deux"):
            with self.subTest(saisie=saisie):
                rendu, lancees, _, _ = self.lancer([saisie])
                self.assertIsNone(rendu)
                self.assertEqual(lancees, [])

    def test_no_repository_on_disk_asks_nothing(self):
        with tempfile.TemporaryDirectory() as vide:
            with mock.patch.object(self, "racine", vide):
                rendu, lancees, texte, questions = self.lancer([])
        self.assertIsNone(rendu)
        self.assertEqual((lancees, questions), ([], 0))
        self.assertIn(
            todo_i18n.t("No repository of the local manifests exists on disk."), texte
        )

    def test_french_prompt_accepts_oui(self):
        todo_i18n._current_lang = "fr"
        _, lancees, _, _ = self.lancer(["1", "oui"])
        self.assertEqual(len(lancees), 2)


if __name__ == "__main__":
    unittest.main()
