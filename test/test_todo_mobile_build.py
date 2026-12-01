#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""TODO › Exécution › Run › Mobile : les sources du code que l'APK embarque.

Aucun npm, npx, gradle ni adb ne part : la commande finale de la compilation
passe par un exécuteur remplacé, et `compile_and_run.sh` tourne dans un
workspace temporaire où npm, npx et le vérificateur sont des bouchons qui
notent leurs arguments. Les noms de dépôts, de remotes et d'URL sont
inventés.

Ce que ces tests gardent :

- le manifeste réduit garde les `<remote>` de ses projets et le `<default>`,
  copie les `<project>` tels quels, refuse un chemin inconnu ;
- il s'écrit deux niveaux sous la racine, ce dont la compilation web déduit
  la racine des dépôts ;
- chacun des quatre choix produit son préfixe d'environnement, qui retire
  les variables des sources qu'il ne pose pas, et le livereload n'en reçoit
  aucun ;
- le questionnaire redemande sur un chemin inconnu ou absent du disque,
  prend le jeu de test selon `.odoo-version`, ramène au choix des sources sur
  « 0 » ou sur Entrée sans jeu de test, et l'ancienne question de la
  personnalisation a disparu ;
- `compile_and_run.sh` saute le vérificateur sous BUNDLE_SKIP_REPOS=1 et
  l'abaisse à un fichier sous ERPLIBRE_MANIFEST_PATH.
"""

import contextlib
import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.argv = ["todo.py"]

from script.todo import mobile_build  # noqa: E402
from script.todo import todo_i18n  # noqa: E402
from script.todo import todo as todo_module  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

MANIFESTE = """<?xml version="1.0" encoding="UTF-8"?>
<manifest>
  <remote name="alpha" fetch="https://forge.invalid/alpha/"/>
  <remote name="beta" fetch="https://forge.invalid/beta/"/>
  <remote name="gamma" fetch="https://forge.invalid/gamma/"/>
  <remote name="delta" fetch="https://forge.invalid/delta/"/>
  <default remote="delta" revision="main"/>
  <project name="outil.git" path="script/outil_factice" remote="alpha" revision="main"/>
  <project name="addons.git" path="odoo17.0/addons/Factice_addons" remote="beta" revision="17.0" groups="addons">
    <linkfile src="a" dest="b"/>
  </project>
  <project name="autre.git" path="odoo17.0/addons/Autre_addons" remote="gamma" revision="17.0"/>
  <project name="sans_chemin.git" remote="gamma"/>
</manifest>
"""

OUTIL = "script/outil_factice"
ADDONS = "odoo17.0/addons/Factice_addons"


class LeManifesteReduit(unittest.TestCase):
    def test_only_the_remotes_of_the_kept_projects_and_the_default(self):
        reduit = ET.fromstring(
            mobile_build.reduce_manifest(MANIFESTE, [OUTIL])
        )
        self.assertEqual(
            ["alpha", "delta"],
            [r.get("name") for r in reduit.findall("remote")],
        )
        self.assertEqual("delta", reduit.find("default").get("remote"))
        self.assertEqual(
            [OUTIL], [p.get("path") for p in reduit.findall("project")]
        )

    def test_projects_are_copied_as_they_are(self):
        """Attributs et enfants (linkfile) suivent le projet : repo et la
        compilation web lisent le même élément que dans la source."""
        reduit = ET.fromstring(
            mobile_build.reduce_manifest(MANIFESTE, [ADDONS, OUTIL])
        )
        source = {
            p.get("path"): p for p in ET.fromstring(MANIFESTE).iter("project")
        }
        projets = reduit.findall("project")
        # Ordre de la source, pas de la saisie.
        self.assertEqual([OUTIL, ADDONS], [p.get("path") for p in projets])
        for projet in projets:
            origine = source[projet.get("path")]
            self.assertEqual(origine.attrib, projet.attrib)
            self.assertEqual(
                [(e.tag, e.attrib) for e in origine],
                [(e.tag, e.attrib) for e in projet],
            )

    def test_the_vite_parser_reads_it(self):
        """La compilation web lit `<project …>` par expression régulière et
        exige name, path et remote sur la balise ouvrante."""
        texte = mobile_build.reduce_manifest(MANIFESTE, [ADDONS])
        self.assertTrue(texte.startswith('<?xml version="1.0"'))
        self.assertIn(
            '<project name="addons.git" path="' + ADDONS + '" remote="beta"',
            texte,
        )

    def test_an_unknown_path_is_refused_and_named(self):
        with self.assertRaises(ValueError) as erreur:
            mobile_build.reduce_manifest(MANIFESTE, [OUTIL, "nulle/part"])
        self.assertIn("nulle/part", str(erreur.exception))
        self.assertEqual(
            ["nulle/part"],
            mobile_build.unknown_paths(MANIFESTE, [OUTIL, "nulle/part"]),
        )

    def test_a_project_without_path_cannot_be_chosen(self):
        """La compilation web ignore un projet sans `path` : le choisir
        promettrait un dépôt qu'aucune archive ne porterait."""
        self.assertEqual(
            ["sans_chemin.git"],
            mobile_build.unknown_paths(MANIFESTE, ["sans_chemin.git"]),
        )

    def test_no_path_is_refused(self):
        with self.assertRaises(ValueError):
            mobile_build.reduce_manifest(MANIFESTE, [])

    def test_paths_are_normalized(self):
        self.assertEqual(
            [OUTIL, ADDONS],
            mobile_build.parse_paths(f" ./{OUTIL}/ , {ADDONS},,{OUTIL}"),
        )
        self.assertEqual([], mobile_build.parse_paths(" , . ,"))
        self.assertEqual(
            [], mobile_build.unknown_paths(MANIFESTE, [f"./{OUTIL}/"])
        )

    def test_the_test_set_follows_the_odoo_version(self):
        self.assertEqual(
            [
                "script/gnome-extension/erplibre_home",
                "odoo17.0/addons/ERPLibre_erplibre_addons",
            ],
            mobile_build.default_paths("17.0\n"),
        )

    def test_it_is_written_two_levels_under_the_root(self):
        """La compilation web prend dirname(manifeste)/../.. pour racine des
        dépôts : écrit ailleurs, il désignerait des chemins inexistants."""
        with tempfile.TemporaryDirectory() as d:
            source = Path(d, mobile_build.WORKSPACE_MANIFEST)
            source.parent.mkdir(parents=True)
            source.write_text(MANIFESTE, encoding="utf-8")
            cible = mobile_build.write_reduced_manifest(d, [OUTIL])
            self.assertTrue(os.path.isabs(cible))
            self.assertEqual(
                os.path.realpath(d),
                os.path.realpath(
                    os.path.join(os.path.dirname(cible), "..", "..")
                ),
            )
            self.assertEqual(
                [OUTIL],
                [
                    p.get("path")
                    for p in ET.parse(cible).getroot().iter("project")
                ],
            )


class LePrefixeDEnvironnement(unittest.TestCase):
    def test_each_choice(self):
        attendus = {
            mobile_build.NONE: (
                "env -u ORG_GRADLE_PROJECT_slimApk -u ERPLIBRE_MANIFEST_PATH"
                " -u BUNDLE_SKIP_ERPLIBRE BUNDLE_SKIP_REPOS=1 "
            ),
            mobile_build.APP: (
                "env -u ERPLIBRE_MANIFEST_PATH -u BUNDLE_SKIP_ERPLIBRE"
                " BUNDLE_SKIP_REPOS=1 ORG_GRADLE_PROJECT_slimApk=false "
            ),
            mobile_build.ALL: (
                "env -u BUNDLE_SKIP_REPOS -u ERPLIBRE_MANIFEST_PATH"
                " -u BUNDLE_SKIP_ERPLIBRE ORG_GRADLE_PROJECT_slimApk=false "
            ),
        }
        for choix, attendu in attendus.items():
            with self.subTest(choix=choix):
                self.assertEqual(attendu, mobile_build.env_prefix(choix))
        self.assertEqual(
            "env -u BUNDLE_SKIP_REPOS -u BUNDLE_SKIP_ERPLIBRE"
            " ORG_GRADLE_PROJECT_slimApk=false"
            " ERPLIBRE_MANIFEST_PATH='/espace factice/m.xml' ",
            mobile_build.env_prefix(
                mobile_build.SELECTED, "/espace factice/m.xml"
            ),
        )

    def test_without_the_erplibre_bundle(self):
        """Non à Bundle › ERPLibre pose BUNDLE_SKIP_ERPLIBRE=1, quel que soit
        le choix des sources ; le livereload n'en reçoit rien."""
        for choix in (mobile_build.NONE, mobile_build.APP, mobile_build.ALL):
            with self.subTest(choix=choix):
                prefixe = mobile_build.env_prefix(
                    choix, include_erplibre=False
                )
                self.assertIn(" BUNDLE_SKIP_ERPLIBRE=1 ", " " + prefixe)
                self.assertNotIn("-u BUNDLE_SKIP_ERPLIBRE", prefixe)
        self.assertEqual(
            "", mobile_build.env_prefix(None, include_erplibre=False)
        )

    def test_an_inherited_variable_never_contradicts_the_choice(self):
        """Le préfixe passe par un vrai shell, dont l'environnement porte
        les trois variables avec la valeur qui contredit chaque choix : seul
        le choix doit en sortir."""
        manifeste = "/espace factice/m.xml"
        herite = {
            "BUNDLE_SKIP_REPOS": "1",
            "ORG_GRADLE_PROJECT_slimApk": "false",
            "ERPLIBRE_MANIFEST_PATH": "/ailleurs/herite.xml",
            "BUNDLE_SKIP_ERPLIBRE": "1",
        }
        attendus = {
            mobile_build.NONE: {"BUNDLE_SKIP_REPOS": "1"},
            mobile_build.APP: {
                "BUNDLE_SKIP_REPOS": "1",
                "ORG_GRADLE_PROJECT_slimApk": "false",
            },
            mobile_build.SELECTED: {
                "ORG_GRADLE_PROJECT_slimApk": "false",
                "ERPLIBRE_MANIFEST_PATH": manifeste,
            },
            mobile_build.ALL: {"ORG_GRADLE_PROJECT_slimApk": "false"},
        }
        environ = dict(os.environ, **herite)
        for choix, attendu in attendus.items():
            with self.subTest(choix=choix):
                prefixe = mobile_build.env_prefix(
                    choix,
                    manifest_path=(
                        manifeste if choix == mobile_build.SELECTED else None
                    ),
                )
                fini = subprocess.run(
                    ["bash", "-c", prefixe + "env"],
                    env=environ,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                vu = dict(
                    ligne.split("=", 1)
                    for ligne in fini.stdout.splitlines()
                    if ligne.split("=", 1)[0] in herite
                )
                self.assertEqual(attendu, vu)

    def test_selected_needs_an_absolute_manifest(self):
        for chemin in (None, "mobile/.bundle/manifest.xml"):
            with self.subTest(chemin=chemin):
                with self.assertRaises(ValueError):
                    mobile_build.env_prefix(mobile_build.SELECTED, chemin)

    def test_livereload_gets_no_bundle_variable(self):
        self.assertEqual("", mobile_build.env_prefix(None))
        self.assertEqual(
            "BUNDLE_SKIP_WHISPER=1 ALL_ABIS=1 ",
            mobile_build.env_prefix(None, skip_whisper=True, all_abis=True),
        )

    def test_an_unknown_choice_raises(self):
        with self.assertRaises(ValueError):
            mobile_build.env_prefix("9")


def _workspace(d, version="17.0", sur_disque=(OUTIL, ADDONS)):
    """Un workspace factice : manifeste, `.odoo-version`, dossiers."""
    source = Path(d, mobile_build.WORKSPACE_MANIFEST)
    source.parent.mkdir(parents=True)
    source.write_text(MANIFESTE, encoding="utf-8")
    Path(d, ".odoo-version").write_text(version, encoding="utf-8")
    for chemin in sur_disque:
        Path(d, chemin).mkdir(parents=True)


class LeQuestionnaire(unittest.TestCase):
    def setUp(self):
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)
        self.todo = TODO.__new__(TODO)

    def _demander(self, reponses, workspace="."):
        sortie = io.StringIO()
        with (
            mock.patch("builtins.input", side_effect=reponses) as entree,
            contextlib.redirect_stdout(sortie),
        ):
            rendu = self.todo._ask_mobile_sources(workspace)
        return rendu, sortie.getvalue(), entree

    def test_enter_takes_none_and_says_what_is_lost(self):
        rendu, sortie, _ = self._demander([""])
        self.assertEqual((mobile_build.NONE, None), rendu)
        self.assertIn("Code › Git URL will be unavailable", sortie)

    def test_the_options_name_every_code_tool_source(self):
        _, sortie, _ = self._demander(["2"])
        for attendu in (
            "Always present: 🧪 Bundle › Test; 🖥 SSH Path",
            "[1] ⚡ No extra source",
            "[2] 📱 Bundle › Mobile",
            "[3] 🔗 Bundle › Mobile + Git URL",
            "[4] 📚 Bundle › Mobile + Git URL",
        ):
            self.assertIn(attendu, sortie)

    def test_application_source_only(self):
        rendu, _, _ = self._demander(["2"])
        self.assertEqual((mobile_build.APP, None), rendu)

    def test_every_repository_warns_and_asks(self):
        rendu, sortie, entree = self._demander(["4", "", "4", "o"])
        self.assertEqual((mobile_build.ALL, None), rendu)
        self.assertEqual(2, sortie.count("over 1 GB"))
        self.assertEqual(4, entree.call_count)

    def test_an_unknown_choice_asks_again(self):
        rendu, sortie, _ = self._demander(["7", "2"])
        self.assertEqual((mobile_build.APP, None), rendu)
        self.assertIn("Unknown choice: 7", sortie)

    def test_enter_on_the_paths_takes_the_test_set(self):
        """Le jeu de test suit `.odoo-version` : sur une autre version, le
        dépôt d'addons change de dossier."""
        defauts = mobile_build.default_paths("17.0")
        with tempfile.TemporaryDirectory() as d:
            _workspace(d)
            manifeste = MANIFESTE.replace(OUTIL, defauts[0]).replace(
                ADDONS, defauts[1]
            )
            Path(d, mobile_build.WORKSPACE_MANIFEST).write_text(manifeste)
            for chemin in defauts:
                Path(d, chemin).mkdir(parents=True)
            rendu, _, entree = self._demander(["3", ""], d)
            choix, cible = rendu
            self.assertEqual(mobile_build.SELECTED, choix)
            self.assertEqual(
                os.path.abspath(os.path.join(d, mobile_build.BUNDLE_MANIFEST)),
                cible,
            )
            self.assertEqual(
                defauts,
                [
                    p.get("path")
                    for p in ET.parse(cible).getroot().iter("project")
                ],
            )
        # L'invite des chemins annonce le jeu de test.
        self.assertIn(", ".join(defauts), entree.call_args_list[1][0][0])

    def test_unknown_then_missing_paths_are_named_and_asked_again(self):
        with tempfile.TemporaryDirectory() as d:
            _workspace(d, sur_disque=(OUTIL,))
            rendu, sortie, _ = self._demander(
                ["3", "nulle/part", ADDONS, OUTIL], d
            )
            self.assertEqual(mobile_build.SELECTED, rendu[0])
            self.assertTrue(os.path.isfile(rendu[1]))
        self.assertIn("Not in", sortie)
        self.assertIn("nulle/part", sortie)
        self.assertIn(f"Not on disk: {ADDONS}", sortie)

    def test_zero_on_the_paths_returns_to_the_choice(self):
        """« 0 » sort de la question des dépôts, même quand le jeu de test
        manque sur le disque, et les options sont réaffichées."""
        with tempfile.TemporaryDirectory() as d:
            _workspace(d, sur_disque=())
            rendu, sortie, _ = self._demander(["3", "", "0", "2"], d)
            self.assertFalse(
                os.path.exists(os.path.join(d, mobile_build.BUNDLE_MANIFEST))
            )
        self.assertEqual((mobile_build.APP, None), rendu)
        self.assertEqual(2, sortie.count("[3] 🔗 Bundle › Mobile + Git URL"))

    def test_enter_without_a_test_set_returns_to_the_choice(self):
        """Sans `.odoo-version`, pas de jeu de test : Entrée ne peut que
        ramener au choix, et non reposer la même question."""
        with tempfile.TemporaryDirectory() as d:
            _workspace(d)
            os.remove(os.path.join(d, ".odoo-version"))
            rendu, sortie, entree = self._demander(["3", "", "1"], d)
        self.assertEqual((mobile_build.NONE, None), rendu)
        self.assertIn("No repository given.", sortie)
        self.assertEqual(3, entree.call_count)

    def test_a_refused_full_build_shows_the_options_again(self):
        _, sortie, _ = self._demander(["4", "n", "2"])
        self.assertEqual(2, sortie.count("[1] ⚡ No extra source"))

    def test_no_workspace_manifest_returns_to_the_choice(self):
        with tempfile.TemporaryDirectory() as d:
            rendu, sortie, _ = self._demander(["3", "2"], d)
        self.assertEqual((mobile_build.APP, None), rendu)
        self.assertIn("No manifest to reduce", sortie)


class LaCommandeDuMenu(unittest.TestCase):
    """callback_make_mobile_home de bout en bout, l'exécuteur et dotenv
    remplacés : seule la commande finale est regardée."""

    def setUp(self):
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)

    def _lancer(self, reponses):
        todo = TODO.__new__(TODO)
        todo.execute = mock.Mock()
        with (
            mock.patch.object(todo_module.dotenv, "find_dotenv"),
            mock.patch.object(todo_module.dotenv, "get_key", return_value=""),
            mock.patch.object(todo_module.dotenv, "set_key"),
            mock.patch.object(todo_module, "STRINGS_FILE", "/nulle/part"),
            mock.patch("builtins.input", side_effect=reponses) as entree,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            todo.callback_make_mobile_home({})
        commande = todo.execute.exec_command_live.call_args_list[-1][0][0]
        return commande, entree

    def test_the_choice_reaches_compile_and_run(self):
        # Pas de personnalisation, source seule, Bundle › ERPLibre gardé,
        # pas de HTTP en clair.
        commande, entree = self._lancer(["", "2", "", ""])
        self.assertEqual(
            "env -u ERPLIBRE_MANIFEST_PATH -u BUNDLE_SKIP_ERPLIBRE"
            " BUNDLE_SKIP_REPOS=1 ORG_GRADLE_PROJECT_slimApk=false"
            " ./mobile/compile_and_run.sh",
            commande,
        )
        self.assertEqual(4, entree.call_count)

    def test_no_to_the_erplibre_bundle_reaches_compile_and_run(self):
        commande, _ = self._lancer(["", "1", "n", ""])
        self.assertEqual(
            "env -u ORG_GRADLE_PROJECT_slimApk -u ERPLIBRE_MANIFEST_PATH"
            " BUNDLE_SKIP_REPOS=1 BUNDLE_SKIP_ERPLIBRE=1"
            " ./mobile/compile_and_run.sh",
            commande,
        )

    def test_livereload_is_not_asked_the_sources(self):
        # Personnalisation : nom, paquet, site, sujet, débogage, whisper,
        # ABI, livereload, image. Aucune question des sources ne suit.
        reponses = ["y", "", "", "", "", "", "y", "", "y", ""]
        commande, entree = self._lancer(reponses)
        self.assertEqual(
            "BUNDLE_SKIP_WHISPER=1 ./mobile/compile_and_run_livereload.sh",
            commande,
        )
        self.assertEqual(len(reponses), entree.call_count)

    def test_the_old_personalization_question_is_gone(self):
        """Une seule source de vérité : les variables des dépôts ne
        s'écrivent plus que dans mobile_build."""
        source = (RACINE / "script" / "todo" / "todo.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("Skip manifest repos bundling", source)
        self.assertNotIn("BUNDLE_SKIP_REPOS", source)


BOUCHON = """#!/usr/bin/env bash
echo "$(basename "$0") $*" >> "{journal}"
"""


class LeScriptDeCompilation(unittest.TestCase):
    """compile_and_run.sh dans un workspace factice : npm, npx et le
    vérificateur sont des bouchons qui notent leurs arguments."""

    def _lancer(self, env):
        with tempfile.TemporaryDirectory() as d:
            racine = Path(d)
            journal = racine / "journal"
            (racine / "mobile" / "erplibre_home_mobile").mkdir(parents=True)
            shutil.copy(
                RACINE / "mobile" / "compile_and_run.sh",
                racine / "mobile" / "compile_and_run.sh",
            )
            bouchons = [
                racine / "bin" / "npm",
                racine / "bin" / "npx",
                racine / "script" / "mobile" / "check_bundle_transfer.py",
            ]
            for bouchon in bouchons:
                bouchon.parent.mkdir(parents=True, exist_ok=True)
                bouchon.write_text(BOUCHON.format(journal=journal))
                bouchon.chmod(bouchon.stat().st_mode | stat.S_IXUSR)
            environ = {
                k: v
                for k, v in os.environ.items()
                if k not in ("BUNDLE_SKIP_REPOS", "ERPLIBRE_MANIFEST_PATH")
            }
            environ.update(env)
            environ["PATH"] = f"{racine / 'bin'}{os.pathsep}{environ['PATH']}"
            fini = subprocess.run(
                ["bash", "mobile/compile_and_run.sh"],
                cwd=racine,
                env=environ,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(0, fini.returncode, fini.stderr + fini.stdout)
            lignes = journal.read_text().splitlines()
        return lignes, fini.stdout

    def _verificateur(self, lignes):
        return [
            ligne
            for ligne in lignes
            if ligne.startswith("check_bundle_transfer.py")
        ]

    def test_skip_repos_skips_the_verifier_and_says_why(self):
        lignes, sortie = self._lancer({"BUNDLE_SKIP_REPOS": "1"})
        self.assertEqual([], self._verificateur(lignes))
        self.assertIn("BUNDLE_SKIP_REPOS=1", sortie)
        self.assertIn("npx cap run android", lignes)

    def test_a_reduced_manifest_lowers_the_threshold(self):
        lignes, _ = self._lancer(
            {"ERPLIBRE_MANIFEST_PATH": "/espace/factice/manifest.xml"}
        )
        (ligne,) = self._verificateur(lignes)
        self.assertTrue(ligne.endswith("--min-files 1"), ligne)

    def test_the_full_manifest_keeps_the_default_threshold(self):
        lignes, _ = self._lancer({})
        (ligne,) = self._verificateur(lignes)
        self.assertNotIn("--min-files", ligne)
        self.assertIn("--workspace", ligne)


class LesTraductions(unittest.TestCase):
    def test_every_new_label_has_both_languages(self):
        cles = [
            "Code sources embedded in the APK (Code tool):",
            "Always present: 🧪 Bundle › Test; 🖥 SSH Path does not depend on the APK.",
            "⚡ No extra source: fast build (default)",
            "📱 Bundle › Mobile: application source",
            "🔗 Bundle › Mobile + Git URL: chosen repositories",
            "📚 Bundle › Mobile + Git URL: every repository of the manifest",
            "🏠 Include Bundle › ERPLibre (workspace root, over 100 MB), default Yes (N): ",
            "Choice [1]: ",
            "Unknown choice: {choice}",
            "Build it anyway? (y/N): ",
            (
                "Repository paths, separated by commas, default {paths},"
                " 0 to go back: "
            ),
            "No repository given.",
            "Not in {manifest}: {paths}",
            "Not on disk: {paths}",
            "No manifest to reduce: {path}",
            "Reduced manifest: {path}",
        ]
        for cle in cles:
            with self.subTest(cle=cle):
                entree = todo_i18n.TRANSLATIONS[cle]
                self.assertTrue(entree["fr"].strip())
                self.assertTrue(entree["en"].strip())


if __name__ == "__main__":
    unittest.main()
