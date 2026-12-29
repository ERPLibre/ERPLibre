#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""TODO › Exécution › Run › Mobile : les sources du code que l'APK embarque.

Aucun npm, npx, gradle ni adb ne part : la commande finale de la compilation
passe par un exécuteur remplacé, les appareils adb sont doublés, et les
scripts de compilation tournent dans un workspace temporaire où npm, npx,
adb, gradlew et le vérificateur sont des bouchons qui notent leurs
arguments. Les noms de dépôts, de remotes, d'URL et les numéros de série
sont inventés.

Ce que ces tests gardent :

- le manifeste réduit garde les `<remote>` de ses projets et le `<default>`,
  copie les `<project>` tels quels, refuse un chemin inconnu ;
- il s'écrit deux niveaux sous la racine, ce dont la compilation web déduit
  la racine des dépôts ;
- chacun des cinq choix produit son préfixe d'environnement, qui retire
  les variables des sources qu'il ne pose pas, et le livereload n'en reçoit
  aucun ; « aucune source » exclut Bundle › ERPLibre, « Bundle › ERPLibre »
  le garde, et seuls les choix qui embarquent la source de l'application
  posent la question de Bundle › ERPLibre ;
- le questionnaire redemande sur un chemin inconnu ou absent du disque,
  prend le jeu de test selon `.odoo-version`, ramène au choix des sources sur
  « 0 » ou sur Entrée sans jeu de test, et l'ancienne question de la
  personnalisation a disparu ;
- `compile_and_run.sh` saute le vérificateur sous BUNDLE_SKIP_REPOS=1 et
  l'abaisse à un fichier sous ERPLIBRE_MANIFEST_PATH ;
- l'appareil prêt, seul ou choisi, devient CAP_TARGET ; 0, ou un non quand
  aucun appareil n'est prêt, annule la compilation, et sans adb elle part
  sans cible ; une entrée pas prête à côté de la cible est nommée ;
- avec CAP_TARGET, `compile_and_run.sh` construit par gradle et installe
  par `adb -s`, sans `cap run`, adb pris du PATH ou du SDK ; le livereload
  passe la série à `cap run android --target` après l'avoir trouvée dans la
  liste des cibles de Capacitor, et s'arrête en le disant sinon ;
- le livereload démarre le serveur Vite, attend que son port réponde avant
  `cap run`, refuse un port déjà pris ou que Vite n'a pas pu prendre, abandonne
  passé LIVERELOAD_WAIT, et arrête ce serveur-là à sa sortie, Ctrl+C et
  SIGTERM compris ;
- `--call-probe` passe CALL_SPIKE=1 à la seule compilation web et
  `-PcallSpike` à gradle, construit par gradle même sans série, et se
  combine avec `--bench` ; un argument inconnu arrête le script ;
- CALL_VOICE=1 from the environment requires --bench, reaches the web
  build only, beside CALL_SPIKE, and turns it into `npm run build:dev`;
  any other value builds without voice calls, by `npm run build`;
- la réponse au débogage passe VITE_DEBUG_DEV=true ou false par
  l'environnement de la commande, livereload compris, et
  `src/.env.production`, suivi par le git de l'application, n'est jamais
  réécrit pour lui : un true resté dans le fichier ne décide plus ; sans
  personnalisation le fichier reste intact, et elle n'y écrit que ce
  qu'elle change ;
- `--bench` ajoute `-PtrustUserCa` à `-PlanCleartext` ; une application
  signée par une autre clé arrête le script en 3, sans rien désinstaller ni
  lancer, et un autre échec de l'installation sort en 1.
"""

import contextlib
import io
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.argv = ["todo.py"]

from script.todo import (
    mobile_adb,  # noqa: E402
    mobile_build,  # noqa: E402
    todo_i18n,  # noqa: E402
)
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

ADB = "/opt/invented/platform-tools/adb"
MENU_SANS_CIBLE = (
    "Still no ready device: quit (q), scan again (r, Enter) or use the emulators (e)? "
)
SERIE_USB = "MOBTEST0001"
SERIE_WIFI = "192.0.2.10:5555"
TELEPHONE_USB = mobile_adb.Appareil(SERIE_USB, "device", "usb", "TESTPHONE_A")
TELEPHONE_WIFI = mobile_adb.Appareil(SERIE_WIFI, "device", "wifi", "TESTPHONE_A")


class LeManifesteReduit(unittest.TestCase):
    def test_only_the_remotes_of_the_kept_projects_and_the_default(self):
        reduit = ET.fromstring(mobile_build.reduce_manifest(MANIFESTE, [OUTIL]))
        self.assertEqual(
            ["alpha", "delta"],
            [r.get("name") for r in reduit.findall("remote")],
        )
        self.assertEqual("delta", reduit.find("default").get("remote"))
        self.assertEqual([OUTIL], [p.get("path") for p in reduit.findall("project")])

    def test_projects_are_copied_as_they_are(self):
        """Attributs et enfants (linkfile) suivent le projet : repo et la
        compilation web lisent le même élément que dans la source."""
        reduit = ET.fromstring(mobile_build.reduce_manifest(MANIFESTE, [ADDONS, OUTIL]))
        source = {p.get("path"): p for p in ET.fromstring(MANIFESTE).iter("project")}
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
        self.assertEqual([], mobile_build.unknown_paths(MANIFESTE, [f"./{OUTIL}/"]))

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
                os.path.realpath(os.path.join(os.path.dirname(cible), "..", "..")),
            )
            self.assertEqual(
                [OUTIL],
                [p.get("path") for p in ET.parse(cible).getroot().iter("project")],
            )


class LePrefixeDEnvironnement(unittest.TestCase):
    def test_each_choice(self):
        attendus = {
            mobile_build.NONE: (
                "env -u ORG_GRADLE_PROJECT_slimApk -u ERPLIBRE_MANIFEST_PATH"
                " -u CAP_TARGET BUNDLE_SKIP_REPOS=1 BUNDLE_SKIP_ERPLIBRE=1"
                " VITE_DEBUG_DEV=false "
            ),
            mobile_build.ERPLIBRE_ONLY: (
                "env -u ORG_GRADLE_PROJECT_slimApk -u ERPLIBRE_MANIFEST_PATH"
                " -u BUNDLE_SKIP_ERPLIBRE -u CAP_TARGET BUNDLE_SKIP_REPOS=1"
                " VITE_DEBUG_DEV=false "
            ),
            mobile_build.APP: (
                "env -u ERPLIBRE_MANIFEST_PATH -u BUNDLE_SKIP_ERPLIBRE"
                " -u CAP_TARGET"
                " BUNDLE_SKIP_REPOS=1 ORG_GRADLE_PROJECT_slimApk=false"
                " VITE_DEBUG_DEV=false "
            ),
            mobile_build.ALL: (
                "env -u BUNDLE_SKIP_REPOS -u ERPLIBRE_MANIFEST_PATH"
                " -u BUNDLE_SKIP_ERPLIBRE -u CAP_TARGET"
                " ORG_GRADLE_PROJECT_slimApk=false VITE_DEBUG_DEV=false "
            ),
        }
        for choix, attendu in attendus.items():
            with self.subTest(choix=choix):
                self.assertEqual(attendu, mobile_build.env_prefix(choix))
        self.assertEqual(
            "env -u BUNDLE_SKIP_REPOS -u BUNDLE_SKIP_ERPLIBRE -u CAP_TARGET"
            " ORG_GRADLE_PROJECT_slimApk=false"
            " ERPLIBRE_MANIFEST_PATH='/espace factice/m.xml'"
            " VITE_DEBUG_DEV=false ",
            mobile_build.env_prefix(mobile_build.SELECTED, "/espace factice/m.xml"),
        )

    def test_without_the_erplibre_bundle(self):
        """Non à Bundle › ERPLibre pose BUNDLE_SKIP_ERPLIBRE=1 pour chaque
        choix qui pose la question ; le livereload n'en reçoit rien."""
        for choix in (mobile_build.APP, mobile_build.SELECTED, mobile_build.ALL):
            with self.subTest(choix=choix):
                self.assertTrue(mobile_build.asks_erplibre(choix))
                prefixe = mobile_build.env_prefix(
                    choix, "/espace/m.xml", include_erplibre=False
                )
                self.assertIn(" BUNDLE_SKIP_ERPLIBRE=1 ", " " + prefixe)
                self.assertNotIn("-u BUNDLE_SKIP_ERPLIBRE", prefixe)
        self.assertEqual(
            "env -u CAP_TARGET VITE_DEBUG_DEV=false ",
            mobile_build.env_prefix(None, include_erplibre=False),
        )

    def test_none_and_erplibre_only_decide_the_erplibre_bundle(self):
        """Aucune source exclut Bundle › ERPLibre, Bundle › ERPLibre le
        garde : `include_erplibre` n'y change rien, et la question n'est pas
        posée."""
        for include in (True, False):
            with self.subTest(include=include):
                aucune = mobile_build.env_prefix(
                    mobile_build.NONE, include_erplibre=include
                )
                self.assertIn(" BUNDLE_SKIP_ERPLIBRE=1 ", " " + aucune)
                self.assertIn("BUNDLE_SKIP_REPOS=1", aucune)
                racine = mobile_build.env_prefix(
                    mobile_build.ERPLIBRE_ONLY, include_erplibre=include
                )
                self.assertIn("-u BUNDLE_SKIP_ERPLIBRE ", racine)
                self.assertNotIn("BUNDLE_SKIP_ERPLIBRE=1", racine)
                self.assertIn("BUNDLE_SKIP_REPOS=1", racine)
        for choix in (mobile_build.NONE, mobile_build.ERPLIBRE_ONLY, None):
            with self.subTest(choix=choix):
                self.assertFalse(mobile_build.asks_erplibre(choix))

    def test_the_choices_follow_the_menu(self):
        self.assertEqual(("1", "2", "3", "4", "5"), mobile_build.CHOICES)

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
            mobile_build.NONE: {
                "BUNDLE_SKIP_REPOS": "1",
                "BUNDLE_SKIP_ERPLIBRE": "1",
            },
            mobile_build.ERPLIBRE_ONLY: {"BUNDLE_SKIP_REPOS": "1"},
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
        self.assertEqual(
            "env -u CAP_TARGET VITE_DEBUG_DEV=false ",
            mobile_build.env_prefix(None),
        )
        self.assertEqual(
            "env -u CAP_TARGET BUNDLE_SKIP_WHISPER=1 ALL_ABIS=1 VITE_DEBUG_DEV=false ",
            mobile_build.env_prefix(None, skip_whisper=True, all_abis=True),
        )

    def test_debug_dev_is_always_set(self):
        """true ou false : la réponse décide, jamais le fichier de
        l'application ni le shell de TODO."""
        self.assertEqual(
            f"ALL_ABIS=1 VITE_DEBUG_DEV=true CAP_TARGET={SERIE_USB} ",
            mobile_build.env_prefix(
                None, all_abis=True, target=SERIE_USB, debug_dev=True
            ),
        )
        self.assertEqual(
            "env -u CAP_TARGET VITE_DEBUG_DEV=false ",
            mobile_build.env_prefix(None, debug_dev=False),
        )

    def test_an_unknown_choice_raises(self):
        with self.assertRaises(ValueError):
            mobile_build.env_prefix("9")

    def test_the_target_closes_the_prefix_in_both_modes(self):
        self.assertEqual(
            "env -u ORG_GRADLE_PROJECT_slimApk -u ERPLIBRE_MANIFEST_PATH"
            " BUNDLE_SKIP_REPOS=1 BUNDLE_SKIP_ERPLIBRE=1"
            f" VITE_DEBUG_DEV=false CAP_TARGET={SERIE_WIFI} ",
            mobile_build.env_prefix(mobile_build.NONE, target=SERIE_WIFI),
        )
        self.assertEqual(
            f"ALL_ABIS=1 VITE_DEBUG_DEV=false CAP_TARGET={SERIE_USB} ",
            mobile_build.env_prefix(None, all_abis=True, target=SERIE_USB),
        )
        self.assertEqual(
            "VITE_DEBUG_DEV=false CAP_TARGET='serie factice' ",
            mobile_build.env_prefix(None, target="serie factice"),
        )

    def test_no_target_drops_an_inherited_cap_target(self):
        """Sans cible choisie, un CAP_TARGET exporté dans le shell de TODO
        n'atteint pas le script : il désignerait un appareil que TODO n'a
        pas choisi. Une cible choisie l'emporte sur la valeur héritée."""
        environ = dict(os.environ, CAP_TARGET="serie-heritee")
        for prefixe, attendu in (
            (mobile_build.env_prefix(None), []),
            (mobile_build.env_prefix(mobile_build.NONE), []),
            (
                mobile_build.env_prefix(None, target=SERIE_USB),
                [f"CAP_TARGET={SERIE_USB}"],
            ),
        ):
            with self.subTest(prefixe=prefixe):
                fini = subprocess.run(
                    ["bash", "-c", prefixe + "env"],
                    env=environ,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                vu = [
                    ligne
                    for ligne in fini.stdout.splitlines()
                    if ligne.startswith("CAP_TARGET=")
                ]
                self.assertEqual(attendu, vu)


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
        self.assertIn(
            "Code › Bundle › ERPLibre, Code › Bundle › Mobile and Code › Git"
            " URL will be unavailable",
            sortie,
        )

    def test_erplibre_only_says_what_is_lost(self):
        rendu, sortie, _ = self._demander(["2"])
        self.assertEqual((mobile_build.ERPLIBRE_ONLY, None), rendu)
        self.assertIn(
            "Code › Bundle › Mobile and Code › Git URL will be unavailable",
            sortie,
        )
        self.assertNotIn("Code › Bundle › ERPLibre, ", sortie)

    def test_the_options_name_every_code_tool_source(self):
        _, sortie, _ = self._demander(["3"])
        for attendu in (
            "Always present: 🧪 Bundle › Test; 🖥 SSH Path",
            "[1] ⚡ No extra source, without Bundle › ERPLibre",
            "[2] 🏠 Bundle › ERPLibre: workspace root",
            "[3] 📱 Bundle › Mobile",
            "[4] 🔗 Bundle › Mobile + Git URL",
            "[5] 📚 Bundle › Mobile + Git URL",
        ):
            self.assertIn(attendu, sortie)

    def test_application_source_only(self):
        rendu, _, _ = self._demander(["3"])
        self.assertEqual((mobile_build.APP, None), rendu)

    def test_every_repository_warns_and_asks(self):
        rendu, sortie, entree = self._demander(["5", "", "5", "o"])
        self.assertEqual((mobile_build.ALL, None), rendu)
        self.assertEqual(2, sortie.count("over 1 GB"))
        self.assertEqual(4, entree.call_count)

    def test_an_unknown_choice_asks_again(self):
        rendu, sortie, _ = self._demander(["7", "3"])
        self.assertEqual((mobile_build.APP, None), rendu)
        self.assertIn("Unknown choice: 7", sortie)

    def test_enter_on_the_paths_takes_the_test_set(self):
        """Le jeu de test suit `.odoo-version` : sur une autre version, le
        dépôt d'addons change de dossier."""
        defauts = mobile_build.default_paths("17.0")
        with tempfile.TemporaryDirectory() as d:
            _workspace(d)
            manifeste = MANIFESTE.replace(OUTIL, defauts[0]).replace(ADDONS, defauts[1])
            Path(d, mobile_build.WORKSPACE_MANIFEST).write_text(manifeste)
            for chemin in defauts:
                Path(d, chemin).mkdir(parents=True)
            rendu, _, entree = self._demander(["4", ""], d)
            choix, cible = rendu
            self.assertEqual(mobile_build.SELECTED, choix)
            self.assertEqual(
                os.path.abspath(os.path.join(d, mobile_build.BUNDLE_MANIFEST)),
                cible,
            )
            self.assertEqual(
                defauts,
                [p.get("path") for p in ET.parse(cible).getroot().iter("project")],
            )
        # L'invite des chemins annonce le jeu de test.
        self.assertIn(", ".join(defauts), entree.call_args_list[1][0][0])

    def test_unknown_then_missing_paths_are_named_and_asked_again(self):
        with tempfile.TemporaryDirectory() as d:
            _workspace(d, sur_disque=(OUTIL,))
            rendu, sortie, _ = self._demander(["4", "nulle/part", ADDONS, OUTIL], d)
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
            rendu, sortie, _ = self._demander(["4", "", "0", "3"], d)
            self.assertFalse(
                os.path.exists(os.path.join(d, mobile_build.BUNDLE_MANIFEST))
            )
        self.assertEqual((mobile_build.APP, None), rendu)
        self.assertEqual(2, sortie.count("[4] 🔗 Bundle › Mobile + Git URL"))

    def test_enter_without_a_test_set_returns_to_the_choice(self):
        """Sans `.odoo-version`, pas de jeu de test : Entrée ne peut que
        ramener au choix, et non reposer la même question."""
        with tempfile.TemporaryDirectory() as d:
            _workspace(d)
            os.remove(os.path.join(d, ".odoo-version"))
            rendu, sortie, entree = self._demander(["4", "", "1"], d)
        self.assertEqual((mobile_build.NONE, None), rendu)
        self.assertIn("No repository given.", sortie)
        self.assertEqual(3, entree.call_count)

    def test_a_refused_full_build_shows_the_options_again(self):
        _, sortie, _ = self._demander(["5", "n", "3"])
        self.assertEqual(2, sortie.count("[1] ⚡ No extra source"))

    def test_no_workspace_manifest_returns_to_the_choice(self):
        with tempfile.TemporaryDirectory() as d:
            rendu, sortie, _ = self._demander(["4", "3"], d)
        self.assertEqual((mobile_build.APP, None), rendu)
        self.assertIn("No manifest to reduce", sortie)


class LaCommandeDuMenu(unittest.TestCase):
    """callback_make_mobile_home de bout en bout, l'exécuteur et dotenv
    remplacés : seule la commande finale est regardée."""

    def setUp(self):
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)

    def _lancer(self, reponses, adb=None, appareils=(), relectures=()):
        """(commande finale, input doublé, sortie). La commande vaut None
        quand la compilation ne part pas : seul le renommage a tourné. Par
        défaut adb manque, et la compilation part sans cible.

        `appareils` est ce que rend le premier balayage d'adb, chaque liste
        de `relectures` ce que rend le balayage suivant."""
        todo = TODO.__new__(TODO)
        todo.execute = mock.Mock()
        todo.execute.exec_command_live.return_value = 0
        sortie = io.StringIO()
        with (
            mock.patch.object(todo_module.dotenv, "find_dotenv"),
            mock.patch.object(todo_module.dotenv, "get_key", return_value=""),
            mock.patch.object(todo_module.dotenv, "set_key"),
            mock.patch.object(todo_module, "STRINGS_FILE", "/nulle/part"),
            mock.patch.object(TODO, "_mobile_rename_preflight", return_value=True),
            mock.patch.object(mobile_adb, "adb_path", return_value=adb),
            mock.patch.object(
                mobile_adb,
                "devices",
                side_effect=[list(appareils), *map(list, relectures)],
            ) as lister,
            mock.patch("builtins.input", side_effect=reponses) as entree,
            contextlib.redirect_stdout(sortie),
        ):
            todo.callback_make_mobile_home({})
        if adb:
            self.assertEqual(
                [mock.call(adb)] * (1 + len(relectures)), lister.call_args_list
            )
        else:
            lister.assert_not_called()
        appels = todo.execute.exec_command_live.call_args_list
        self.assertIn("npx cap init", appels[0][0][0])
        commande = appels[-1][0][0] if len(appels) > 1 else None
        return commande, entree, sortie.getvalue()

    def test_the_choice_reaches_compile_and_run(self):
        # Pas de personnalisation, source seule, Bundle › ERPLibre gardé,
        # pas de HTTP en clair.
        commande, entree, sortie = self._lancer(["", "3", "", ""])
        self.assertEqual(
            "env -u ERPLIBRE_MANIFEST_PATH -u BUNDLE_SKIP_ERPLIBRE"
            " -u CAP_TARGET"
            " BUNDLE_SKIP_REPOS=1 ORG_GRADLE_PROJECT_slimApk=false"
            " VITE_DEBUG_DEV=false ./mobile/compile_and_run.sh",
            commande,
        )
        self.assertEqual(4, entree.call_count)
        self.assertIn("Capacitor will choose the target itself", sortie)

    def test_no_to_the_erplibre_bundle_reaches_compile_and_run(self):
        commande, _, _ = self._lancer(["", "3", "n", ""])
        self.assertEqual(
            "env -u ERPLIBRE_MANIFEST_PATH -u CAP_TARGET"
            " BUNDLE_SKIP_REPOS=1 ORG_GRADLE_PROJECT_slimApk=false"
            " BUNDLE_SKIP_ERPLIBRE=1"
            " VITE_DEBUG_DEV=false ./mobile/compile_and_run.sh",
            commande,
        )

    def test_none_and_erplibre_only_never_ask_the_erplibre_bundle(self):
        """[1] et [2] décident de Bundle › ERPLibre : après le choix vient
        directement le HTTP en clair. Pas de personnalisation, pas de HTTP
        en clair."""
        question = "🏠 Include Bundle › ERPLibre"
        for choix, attendu in (
            (
                "1",
                "env -u ORG_GRADLE_PROJECT_slimApk -u ERPLIBRE_MANIFEST_PATH"
                " -u CAP_TARGET BUNDLE_SKIP_REPOS=1 BUNDLE_SKIP_ERPLIBRE=1"
                " VITE_DEBUG_DEV=false ./mobile/compile_and_run.sh",
            ),
            (
                "2",
                "env -u ORG_GRADLE_PROJECT_slimApk -u ERPLIBRE_MANIFEST_PATH"
                " -u BUNDLE_SKIP_ERPLIBRE -u CAP_TARGET BUNDLE_SKIP_REPOS=1"
                " VITE_DEBUG_DEV=false ./mobile/compile_and_run.sh",
            ),
        ):
            with self.subTest(choix=choix):
                commande, entree, _ = self._lancer(["", choix, ""])
                self.assertEqual(attendu, commande)
                self.assertEqual(3, entree.call_count)
                for appel in entree.call_args_list:
                    self.assertNotIn(question, appel[0][0])

    def test_the_source_choices_ask_the_erplibre_bundle(self):
        commande, entree, _ = self._lancer(["", "3", "", ""])
        self.assertIn("🏠 Include Bundle › ERPLibre", entree.call_args_list[2][0][0])
        self.assertNotIn("BUNDLE_SKIP_ERPLIBRE=1", commande)

    def test_livereload_is_not_asked_the_sources(self):
        # Personnalisation : nom, paquet, site, sujet, débogage, whisper,
        # ABI, livereload, image. Aucune question des sources ne suit.
        reponses = ["y", "", "", "", "", "", "y", "", "y", ""]
        commande, entree, _ = self._lancer(reponses)
        self.assertEqual(
            "env -u CAP_TARGET BUNDLE_SKIP_WHISPER=1"
            " VITE_DEBUG_DEV=false ./mobile/compile_and_run_livereload.sh",
            commande,
        )
        self.assertEqual(len(reponses), entree.call_count)

    def test_the_only_ready_device_is_the_target(self):
        """Un appareil prêt est pris sans question ; celui qui ne l'est pas
        ne compte pas."""
        non_autorise = mobile_adb.Appareil("MOBTEST0002", "unauthorized", "usb")
        commande, entree, sortie = self._lancer(
            ["", "1", ""], ADB, [non_autorise, TELEPHONE_USB]
        )
        self.assertEqual(
            "env -u ORG_GRADLE_PROJECT_slimApk -u ERPLIBRE_MANIFEST_PATH"
            " BUNDLE_SKIP_REPOS=1 BUNDLE_SKIP_ERPLIBRE=1"
            f" VITE_DEBUG_DEV=false CAP_TARGET={SERIE_USB}"
            " ./mobile/compile_and_run.sh",
            commande,
        )
        self.assertEqual(3, entree.call_count)
        self.assertIn(f"📱 Target: {SERIE_USB} [USB] TESTPHONE A", sortie)
        self.assertIn("⚠ MOBTEST0002 (unauthorized) : ", sortie)

    def test_usb_and_wifi_ask_and_enter_takes_usb(self):
        """Le même téléphone par USB et par Wi-Fi : deux appareils prêts.
        L'invite donne le numéro du premier en USB, que prend Entrée."""
        commande, entree, sortie = self._lancer(
            ["", "1", "", ""], ADB, [TELEPHONE_WIFI, TELEPHONE_USB]
        )
        self.assertTrue(
            commande.endswith(f" CAP_TARGET={SERIE_USB} ./mobile/compile_and_run.sh"),
            commande,
        )
        self.assertEqual(
            "Device number, Enter for 2, 0 to cancel: ",
            entree.call_args_list[-1][0][0],
        )
        self.assertIn(f"[1] {SERIE_WIFI} [Wi-Fi]", sortie)
        self.assertIn(f"[2] {SERIE_USB} [USB]", sortie)

    def test_a_number_picks_the_wifi_device(self):
        commande, _, sortie = self._lancer(
            ["", "1", "", "7", "2"], ADB, [TELEPHONE_USB, TELEPHONE_WIFI]
        )
        self.assertIn(f" CAP_TARGET={SERIE_WIFI} ", commande)
        self.assertIn("Unknown choice: 7", sortie)

    def test_zero_cancels_the_build(self):
        commande, _, sortie = self._lancer(
            ["", "1", "", "0"], ADB, [TELEPHONE_USB, TELEPHONE_WIFI]
        )
        self.assertIsNone(commande)
        self.assertIn("Build cancelled.", sortie)

    def test_none_ready_and_no_checks_the_phones_again(self):
        """Non, la réponse par défaut, relit adb avant tout : le téléphone
        branché entre-temps devient la cible, sans autre question."""
        non_autorise = mobile_adb.Appareil(SERIE_USB, "unauthorized", "usb")
        for reponse in ("", "n"):
            with self.subTest(reponse=reponse):
                commande, entree, sortie = self._lancer(
                    ["", "1", "", reponse], ADB, [non_autorise], [[TELEPHONE_USB]]
                )
                self.assertTrue(
                    commande.endswith(
                        f" CAP_TARGET={SERIE_USB} ./mobile/compile_and_run.sh"
                    ),
                    commande,
                )
                self.assertEqual(
                    "Continue without a target? Capacitor will list its"
                    " emulators (y/N): ",
                    entree.call_args_list[-1][0][0],
                )
                self.assertIn(f"{SERIE_USB} [USB] (unauthorized)", sortie)
                self.assertIn("RSA key fingerprint", sortie)
                self.assertIn("Checking the devices again", sortie)
                self.assertIn(f"📱 Target: {SERIE_USB} [USB] TESTPHONE A", sortie)

    def test_the_second_scan_offers_the_chooser(self):
        commande, entree, _ = self._lancer(
            ["", "1", "", "", "2"], ADB, [], [[TELEPHONE_USB, TELEPHONE_WIFI]]
        )
        self.assertIn(f" CAP_TARGET={SERIE_WIFI} ", commande)
        self.assertEqual(
            "Device number, Enter for 1, 0 to cancel: ",
            entree.call_args_list[-1][0][0],
        )

    def test_still_none_ready_and_quit_cancels_the_build(self):
        non_autorise = mobile_adb.Appareil(SERIE_USB, "unauthorized", "usb")
        commande, entree, sortie = self._lancer(
            ["", "1", "", "", "q"], ADB, [non_autorise], [[non_autorise]]
        )
        self.assertIsNone(commande)
        self.assertIn("Build cancelled.", sortie)
        self.assertEqual(MENU_SANS_CIBLE, entree.call_args_list[-1][0][0])
        self.assertEqual(2, sortie.count("RSA key fingerprint"))

    def test_reload_scans_until_a_phone_is_ready(self):
        """r et Entrée relisent adb et reposent la question tant qu'aucun
        appareil n'est prêt ; une réponse inconnue la repose sans relire."""
        commande, entree, sortie = self._lancer(
            ["", "1", "", "", "x", "r", ""],
            ADB,
            [],
            [[], [], [TELEPHONE_USB]],
        )
        self.assertTrue(
            commande.endswith(f" CAP_TARGET={SERIE_USB} ./mobile/compile_and_run.sh"),
            commande,
        )
        invites = [appel[0][0] for appel in entree.call_args_list]
        self.assertEqual([MENU_SANS_CIBLE] * 3, invites[4:])
        self.assertIn("Unknown choice: x", sortie)
        self.assertEqual(3, sortie.count("No device found."))

    def test_still_none_ready_and_emulators_builds_without_a_target(self):
        commande, _, _ = self._lancer(["", "1", "", "", "e"], ADB, [], [[]])
        self.assertEqual(
            "env -u ORG_GRADLE_PROJECT_slimApk -u ERPLIBRE_MANIFEST_PATH"
            " -u CAP_TARGET BUNDLE_SKIP_REPOS=1 BUNDLE_SKIP_ERPLIBRE=1"
            " VITE_DEBUG_DEV=false ./mobile/compile_and_run.sh",
            commande,
        )

    def test_no_device_and_yes_builds_without_a_target(self):
        commande, _, sortie = self._lancer(["", "1", "", "y"], ADB, [])
        self.assertEqual(
            "env -u ORG_GRADLE_PROJECT_slimApk -u ERPLIBRE_MANIFEST_PATH"
            " -u CAP_TARGET BUNDLE_SKIP_REPOS=1 BUNDLE_SKIP_ERPLIBRE=1"
            " VITE_DEBUG_DEV=false ./mobile/compile_and_run.sh",
            commande,
        )
        self.assertIn("No device found.", sortie)

    def test_cleartext_without_adb_builds_nothing(self):
        """Sous --lan-cleartext, adb installe l'APK : sans adb, rien ne se
        construit, et Capacitor n'est pas annoncé comme recours."""
        commande, entree, sortie = self._lancer(["", "1", "y"])
        self.assertIsNone(commande)
        self.assertEqual(3, entree.call_count)
        self.assertIn("this APK is installed by adb, nothing is built", sortie)
        self.assertNotIn("Capacitor", sortie)

    def test_cleartext_without_a_ready_device_builds_nothing(self):
        """Sous --lan-cleartext, aucun appareil prêt : rien ne se construit,
        et la question qui renvoie au menu de Capacitor n'est pas posée."""
        non_autorise = mobile_adb.Appareil(SERIE_USB, "unauthorized", "usb")
        for appareils in ([], [non_autorise]):
            with self.subTest(appareils=appareils):
                commande, entree, sortie = self._lancer(["", "1", "y"], ADB, appareils)
                self.assertIsNone(commande)
                self.assertEqual(3, entree.call_count)
                self.assertIn("on a ready device: nothing is built", sortie)
                self.assertNotIn("Capacitor", sortie)

    def test_cleartext_with_a_ready_device_installs_on_it(self):
        commande, _, _ = self._lancer(["", "1", "y"], ADB, [TELEPHONE_USB])
        self.assertTrue(
            commande.endswith(
                f" CAP_TARGET={SERIE_USB} ./mobile/compile_and_run.sh --lan-cleartext"
            ),
            commande,
        )

    def test_livereload_gets_the_target(self):
        # Personnalisation avec livereload, puis Entrée au choix de
        # l'appareil.
        reponses = ["y", "", "", "", "", "", "", "", "y", "", ""]
        commande, _, _ = self._lancer(reponses, ADB, [TELEPHONE_WIFI, TELEPHONE_USB])
        self.assertEqual(
            f"VITE_DEBUG_DEV=false CAP_TARGET={SERIE_USB}"
            " ./mobile/compile_and_run_livereload.sh",
            commande,
        )

    def test_debug_reaches_the_environment(self):
        """Personnalisation, débogage oui, le reste par défaut."""
        reponses = ["y", "", "", "", "", "y", "", "", "", "", "1", ""]
        commande, entree, _ = self._lancer(reponses)
        self.assertEqual(
            "env -u ORG_GRADLE_PROJECT_slimApk -u ERPLIBRE_MANIFEST_PATH"
            " -u CAP_TARGET BUNDLE_SKIP_REPOS=1 BUNDLE_SKIP_ERPLIBRE=1"
            " VITE_DEBUG_DEV=true ./mobile/compile_and_run.sh",
            commande,
        )
        self.assertEqual(len(reponses), entree.call_count)

    def test_debug_reaches_livereload(self):
        reponses = ["y", "", "", "", "", "y", "", "", "y", ""]
        commande, _, _ = self._lancer(reponses)
        self.assertEqual(
            "env -u CAP_TARGET VITE_DEBUG_DEV=true"
            " ./mobile/compile_and_run_livereload.sh",
            commande,
        )

    def test_the_old_personalization_question_is_gone(self):
        """Une seule source de vérité : les variables des dépôts ne
        s'écrivent plus que dans mobile_build."""
        source = (RACINE / "script" / "todo" / "todo.py").read_text(encoding="utf-8")
        self.assertNotIn("Skip manifest repos bundling", source)
        self.assertNotIn("BUNDLE_SKIP_REPOS", source)


ENV_PRODUCTION = (
    "VITE_LABEL_NOTE='Note'\n"
    "VITE_LOGO_KEY=white\n"
    "VITE_WEBSITE_URL='https://site.invalid'\n"
    "VITE_TITLE='ERPLibre'\n"
    "VITE_DEBUG_DEV=false\n"
)


class LeFichierDeLApplication(unittest.TestCase):
    """callback_make_mobile_home sur un vrai `src/.env.production` dans un
    dossier temporaire, dotenv non doublé : le fichier, suivi par le git
    de l'application, ne change que par la personnalisation."""

    def setUp(self):
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.app = os.path.realpath(dossier.name)
        self.fichier = Path(self.app, "src", ".env.production")
        self.fichier.parent.mkdir()
        self.fichier.write_text(ENV_PRODUCTION, encoding="utf-8")

    def _lancer(self, reponses):
        """La commande finale de la compilation, adb absent."""
        todo = TODO.__new__(TODO)
        todo.execute = mock.Mock()
        todo.execute.exec_command_live.return_value = 0
        with (
            mock.patch.object(todo_module, "MOBILE_HOME_PATH", self.app),
            mock.patch.object(todo_module, "STRINGS_FILE", "/nulle/part"),
            mock.patch.object(TODO, "_mobile_rename_preflight", return_value=True),
            mock.patch.object(mobile_adb, "adb_path", return_value=None),
            mock.patch("builtins.input", side_effect=reponses),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            todo.callback_make_mobile_home({})
        return todo.execute.exec_command_live.call_args_list[-1][0][0]

    def test_debug_goes_through_the_environment_not_the_file(self):
        reponses = ["y", "", "", "", "", "y", "", "", "", "", "1", ""]
        commande = self._lancer(reponses)
        self.assertIn(" VITE_DEBUG_DEV=true ./mobile/compile_and_run.sh", commande)
        self.assertEqual(ENV_PRODUCTION, self.fichier.read_text(encoding="utf-8"))

    def test_a_true_left_in_the_file_no_longer_decides(self):
        """Sans personnalisation, donc sans débogage, la commande pose
        VITE_DEBUG_DEV=false même quand le fichier porte true, et le
        fichier n'est pas réécrit."""
        texte = ENV_PRODUCTION.replace("VITE_DEBUG_DEV=false", "VITE_DEBUG_DEV=true")
        self.fichier.write_text(texte, encoding="utf-8")
        commande = self._lancer(["", "1", ""])
        self.assertIn(" VITE_DEBUG_DEV=false ./mobile/compile_and_run.sh", commande)
        self.assertEqual(texte, self.fichier.read_text(encoding="utf-8"))

    def test_personalization_writes_only_what_it_changes(self):
        """Un nouveau sujet s'écrit, et rien d'autre."""
        reponses = ["y", "", "", "", "Fiche", "", "", "", "", "", "1", ""]
        commande = self._lancer(reponses)
        self.assertIn(" VITE_DEBUG_DEV=false ", commande)
        self.assertEqual(
            ENV_PRODUCTION.replace("'Note'", "'Fiche'"),
            self.fichier.read_text(encoding="utf-8"),
        )


# Le bouchon note son nom et ses arguments, suivis de « [CALL_SPIKE=…] »
# quand la variable lui parvient, puis de « [CALL_VOICE=…] » de même. Sur
# `--list`, il rend BOUCHON_LISTE : la liste des cibles que
# `npx cap run android --list --json` imprime. La commande qui commence par
# BOUCHON_ECHEC écrit BOUCHON_SORTIE sur l'erreur standard, comme adb dit
# son refus, et sort en 3.
BOUCHON = """#!/usr/bin/env bash
echo "$(basename "$0") $*${{CALL_SPIKE:+ [CALL_SPIKE=$CALL_SPIKE]}}\
${{CALL_VOICE:+ [CALL_VOICE=$CALL_VOICE]}}" >> "{journal}"
if [[ "$(basename "$0") $1" == "npx vite" && -n "${{BOUCHON_VITE:-}}" ]]; then
  exec python3 "$BOUCHON_VITE" "{journal}" "$@"
fi
if [[ -n "${{BOUCHON_ATTENTE:-}}" \\
  && "$(basename "$0") $*" == "$BOUCHON_ATTENTE"* ]]; then
  echo "attente" >> "{journal}"
  sleep 30
fi
if [[ " $* " == *" --list "* ]]; then
  printf '%s\\n' "${{BOUCHON_LISTE:-[]}}"
fi
if [[ -n "${{BOUCHON_ECHEC:-}}" && "$(basename "$0") $*" == "$BOUCHON_ECHEC"* ]]; then
  if [[ -n "${{BOUCHON_SORTIE:-}}" ]]; then
    printf '%s\\n' "$BOUCHON_SORTIE" >&2
  fi
  exit 3
fi
"""


class BancDeScript(unittest.TestCase):
    """Un script de `mobile/` dans un workspace factice : npm, npx, adb,
    gradlew et le vérificateur sont des bouchons qui notent leurs
    arguments. SCRIPT nomme le script ; la classe ne porte aucun test.

    `bin_systeme`, une liste de dossiers, remplace le PATH hérité derrière
    les bouchons, et `sans_adb` retire le bouchon adb de `bin/` ; `sdk`,
    un chemin relatif au workspace, y reçoit `platform-tools/adb` en
    bouchon et devient ANDROID_SDK_ROOT. `gradle` est le texte de
    `android/app/build.gradle`, absent sinon. `code` est le code de sortie
    attendu. `interrompre`, un signal, est envoyé au groupe du script dès
    que le bouchon que nomme BOUCHON_ATTENTE est bloqué (_interrompre)."""

    SCRIPT = None

    def _lancer(
        self,
        env,
        arguments=(),
        code=0,
        bin_systeme=None,
        sans_adb=False,
        sdk=None,
        gradle=None,
        interrompre=None,
    ):
        with tempfile.TemporaryDirectory() as d:
            racine = Path(d)
            journal = racine / "journal"
            mobile = racine / "mobile" / "erplibre_home_mobile"
            mobile.mkdir(parents=True)
            if gradle is not None:
                fichier = mobile / "android" / "app" / "build.gradle"
                fichier.parent.mkdir(parents=True)
                fichier.write_text(gradle)
            shutil.copy(
                RACINE / "mobile" / self.SCRIPT,
                racine / "mobile" / self.SCRIPT,
            )
            # Les bibliothèques que compile_and_run.sh source. Sans
            # android/tools/build-host-tools.sh ni install-android.sh dans
            # l'application factice, les gardes des outils hôtes et du SDK
            # passent sans rien dire.
            for lib in (
                "script/install/lib_non_interactive.sh",
                "script/mobile/lib_host_tools.sh",
                "script/mobile/lib_android_sdk.sh",
            ):
                (racine / lib).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(RACINE / lib, racine / lib)
            bouchons = [
                racine / "bin" / "npm",
                racine / "bin" / "npx",
                mobile / "android" / "gradlew",
                racine / "script" / "mobile" / "check_bundle_transfer.py",
            ]
            if not sans_adb:
                bouchons.append(racine / "bin" / "adb")
            if sdk:
                bouchons.append(racine / sdk / "platform-tools" / "adb")
            for bouchon in bouchons:
                bouchon.parent.mkdir(parents=True, exist_ok=True)
                bouchon.write_text(BOUCHON.format(journal=journal))
                bouchon.chmod(bouchon.stat().st_mode | stat.S_IXUSR)
            environ = {
                k: v
                for k, v in os.environ.items()
                if k
                not in (
                    "BUNDLE_SKIP_REPOS",
                    "ERPLIBRE_MANIFEST_PATH",
                    "CAP_TARGET",
                    "LIVERELOAD_HOST",
                    "LIVERELOAD_PORT",
                    "ANDROID_SDK_ROOT",
                    "ANDROID_HOME",
                    "BOUCHON_LISTE",
                    "BOUCHON_ECHEC",
                    "BOUCHON_SORTIE",
                    "BOUCHON_VITE",
                    "BOUCHON_ATTENTE",
                    "FAUX_VITE_DELAI",
                    "FAUX_VITE_ECHEC",
                    "LIVERELOAD_WAIT",
                    "ALL_ABIS",
                    "CALL_SPIKE",
                    "CALL_VOICE",
                )
            }
            environ.update(env)
            # HOME pointe dans le workspace : ~/Android/Sdk n'y existe pas.
            # TMPDIR aussi : le journal du serveur de dev y reste.
            environ["HOME"] = str(racine)
            environ["TMPDIR"] = str(racine)
            if sdk:
                environ["ANDROID_SDK_ROOT"] = str(racine / sdk)
            chemin = (
                environ["PATH"] if bin_systeme is None else os.pathsep.join(bin_systeme)
            )
            environ["PATH"] = f"{racine / 'bin'}{os.pathsep}{chemin}"
            if interrompre is None:
                fini = subprocess.run(
                    ["bash", f"mobile/{self.SCRIPT}", *arguments],
                    cwd=racine,
                    env=environ,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                retour, sortie, erreur = (
                    fini.returncode,
                    fini.stdout,
                    fini.stderr,
                )
            else:
                retour, sortie, erreur = self._interrompre(
                    ["bash", f"mobile/{self.SCRIPT}", *arguments],
                    racine,
                    environ,
                    journal,
                    interrompre,
                )
            self.assertEqual(code, retour, erreur + sortie)
            # Un script arrêté avant tout bouchon n'écrit pas le journal.
            lignes = journal.read_text().splitlines() if journal.exists() else []
        return lignes, sortie

    @staticmethod
    def _interrompre(commande, racine, environ, journal, signal_):
        """Lance `commande` dans son propre groupe de processus, attend que
        le journal note « attente » (le bouchon bloqué), puis envoie
        `signal_` à tout le groupe, comme Ctrl+C au terminal. Rend (code,
        sortie, erreur)."""
        processus = subprocess.Popen(
            commande,
            cwd=racine,
            env=environ,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            limite = time.monotonic() + 30
            while time.monotonic() < limite:
                if journal.exists() and "attente" in journal.read_text():
                    break
                time.sleep(0.05)
            os.killpg(processus.pid, signal_)
            sortie, erreur = processus.communicate(timeout=30)
        finally:
            if processus.poll() is None:
                os.killpg(processus.pid, signal.SIGKILL)
                processus.wait()
        return processus.returncode, sortie, erreur


class LeScriptDeCompilation(BancDeScript):
    SCRIPT = "compile_and_run.sh"

    def _verificateur(self, lignes):
        return [
            ligne for ligne in lignes if ligne.startswith("check_bundle_transfer.py")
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

    def test_the_app_launches_under_the_package_of_build_gradle(self):
        """rename_android.sh réécrit applicationId : monkey lance ce
        paquet-là, et ca.erplibre.home quand build.gradle n'en dit rien."""
        for gradle, paquet in (
            (
                'android {\n    applicationId "org.example.renamed"\n}\n',
                "org.example.renamed",
            ),
            (None, "ca.erplibre.home"),
        ):
            lignes, _ = self._lancer(
                {"BUNDLE_SKIP_REPOS": "1", "CAP_TARGET": SERIE_USB},
                gradle=gradle,
            )
            monkey = [l for l in lignes if " shell monkey " in l]
            self.assertEqual(1, len(monkey), lignes)
            self.assertIn(f" monkey -p {paquet} ", monkey[0])

    def test_cap_target_installs_through_adb_without_cap_run(self):
        """Le déployeur de `cap run` relit `adb devices` lui-même et peut
        perdre l'appareil que le TODO a vu prêt : avec une série, gradle
        construit et `adb -s` installe, sans `cap run`."""
        lignes, sortie = self._lancer(
            {"BUNDLE_SKIP_REPOS": "1", "CAP_TARGET": SERIE_WIFI}
        )
        self.assertIn("gradlew :app:assembleDebug", lignes)
        adb = [ligne for ligne in lignes if ligne.startswith("adb ")]
        self.assertEqual(2, len(adb), lignes)
        self.assertTrue(adb[0].startswith(f"adb -s {SERIE_WIFI} install -r "), adb[0])
        self.assertTrue(adb[1].startswith(f"adb -s {SERIE_WIFI} shell monkey "), adb[1])
        self.assertFalse(any(ligne.startswith("npx cap run") for ligne in lignes))
        self.assertNotIn("DEMONSTRATION", sortie)

    def test_adb_outside_the_path_comes_from_the_sdk(self):
        """Comme mobile_adb.adb_path : le PATH d'abord, puis platform-tools
        sous $ANDROID_SDK_ROOT."""
        systeme = ["/usr/bin", "/bin"]
        if shutil.which("adb", path=os.pathsep.join(systeme)):
            self.skipTest("adb is installed in /usr/bin or /bin")
        lignes, _ = self._lancer(
            {"BUNDLE_SKIP_REPOS": "1", "CAP_TARGET": SERIE_USB},
            bin_systeme=systeme,
            sans_adb=True,
            sdk="sdk_factice",
        )
        adb = [ligne for ligne in lignes if ligne.startswith("adb ")]
        self.assertEqual(2, len(adb), lignes)
        self.assertTrue(adb[0].startswith(f"adb -s {SERIE_USB} install -r "), adb[0])

    def test_without_any_adb_the_script_stops_and_says_so(self):
        systeme = ["/usr/bin", "/bin"]
        if shutil.which("adb", path=os.pathsep.join(systeme)):
            self.skipTest("adb is installed in /usr/bin or /bin")
        lignes, sortie = self._lancer(
            {"BUNDLE_SKIP_REPOS": "1", "CAP_TARGET": SERIE_USB},
            code=1,
            bin_systeme=systeme,
            sans_adb=True,
        )
        self.assertIn("adb introuvable", sortie)
        self.assertIn("gradlew :app:assembleDebug", lignes)

    def test_a_failing_cap_run_fails_the_script(self):
        """L'échec de `npx cap run android` est le code de sortie du
        script : TODO ne l'annonce pas comme réussi."""
        lignes, _ = self._lancer(
            {"BUNDLE_SKIP_REPOS": "1", "BOUCHON_ECHEC": "npx cap run"},
            code=1,
        )
        self.assertIn("npx cap run android", lignes)

    def test_without_cap_target_capacitor_chooses(self):
        lignes, _ = self._lancer({"BUNDLE_SKIP_REPOS": "1"})
        self.assertIn("npx cap run android", lignes)
        self.assertFalse(any("--target" in ligne for ligne in lignes))

    def test_lan_cleartext_sends_adb_to_the_target(self):
        """Sous --lan-cleartext, la pose et le lancement passent par
        `adb -s` : adb refuse sans série dès qu'il voit deux appareils."""
        lignes, _ = self._lancer(
            {"BUNDLE_SKIP_REPOS": "1", "CAP_TARGET": SERIE_USB},
            ["--lan-cleartext"],
        )
        adb = [ligne for ligne in lignes if ligne.startswith("adb ")]
        self.assertEqual(2, len(adb), lignes)
        self.assertTrue(adb[0].startswith(f"adb -s {SERIE_USB} install -r "), adb[0])
        self.assertTrue(adb[1].startswith(f"adb -s {SERIE_USB} shell monkey "), adb[1])
        self.assertIn("gradlew :app:assembleDebug -PlanCleartext", lignes)
        self.assertFalse(any(ligne.startswith("npx cap run") for ligne in lignes))

    def test_lan_cleartext_without_target_keeps_plain_adb(self):
        lignes, _ = self._lancer({"BUNDLE_SKIP_REPOS": "1"}, ["--lan-cleartext"])
        adb = [ligne for ligne in lignes if ligne.startswith("adb ")]
        self.assertTrue(adb[0].startswith("adb install -r "), adb)
        self.assertTrue(adb[1].startswith("adb shell monkey "), adb)

    def test_bench_builds_the_cleartext_and_user_ca_variant(self):
        """--bench : l'APK tolère le HTTP en clair et fait confiance aux
        autorités que l'utilisateur installe, et le dit."""
        lignes, sortie = self._lancer(
            {"BUNDLE_SKIP_REPOS": "1", "CAP_TARGET": SERIE_USB},
            ["--bench"],
        )
        self.assertIn("gradlew :app:assembleDebug -PlanCleartext -PtrustUserCa", lignes)
        self.assertIn("DEMONSTRATION", sortie)
        self.assertIn("-PtrustUserCa", sortie)
        adb = [ligne for ligne in lignes if ligne.startswith("adb ")]
        self.assertTrue(adb[0].startswith(f"adb -s {SERIE_USB} install -r "), adb)
        self.assertTrue(adb[1].startswith(f"adb -s {SERIE_USB} shell monkey "), adb)

    def test_call_probe_reaches_the_web_build_and_gradle(self):
        """--bench --call-probe : CALL_SPIKE=1 pour la seule compilation
        web, -PcallSpike après les propriétés du banc, et la pose par
        `adb -s`."""
        lignes, sortie = self._lancer(
            {"BUNDLE_SKIP_REPOS": "1", "CAP_TARGET": SERIE_USB},
            ["--bench", "--call-probe"],
        )
        self.assertIn("npm run build [CALL_SPIKE=1]", lignes)
        self.assertIn("npm install", lignes)
        self.assertIn(
            "gradlew :app:assembleDebug -PlanCleartext -PtrustUserCa -PcallSpike",
            lignes,
        )
        self.assertIn("-PcallSpike", sortie)
        adb = [ligne for ligne in lignes if ligne.startswith("adb ")]
        self.assertTrue(adb[0].startswith(f"adb -s {SERIE_USB} install -r "), adb)

    def test_call_probe_alone_builds_through_gradle(self):
        """Sans série ni banc, --call-probe construit quand même par gradle :
        `npx cap run android` ne passerait pas la propriété."""
        lignes, sortie = self._lancer({"BUNDLE_SKIP_REPOS": "1"}, ["--call-probe"])
        self.assertIn("gradlew :app:assembleDebug -PcallSpike", lignes)
        self.assertFalse(any(ligne.startswith("npx cap run") for ligne in lignes))
        self.assertNotIn("DEMONSTRATION", sortie)
        adb = [ligne for ligne in lignes if ligne.startswith("adb ")]
        self.assertTrue(adb[0].startswith("adb install -r "), adb)

    def test_without_call_probe_nothing_carries_the_probe(self):
        lignes, _ = self._lancer(
            {"BUNDLE_SKIP_REPOS": "1", "CAP_TARGET": SERIE_USB},
            ["--bench"],
        )
        self.assertIn("npm run build", lignes)
        self.assertFalse(any("CALL_SPIKE" in ligne for ligne in lignes))
        self.assertFalse(any("-PcallSpike" in ligne for ligne in lignes))

    def test_call_voice_reaches_the_web_build_only(self):
        """CALL_VOICE=1 from the environment: the web build alone gets it,
        in development mode (build:dev, which keeps the [call] lines), npm
        install and gradle do not, and the output says so."""
        lignes, sortie = self._lancer(
            {
                "BUNDLE_SKIP_REPOS": "1",
                "CAP_TARGET": SERIE_USB,
                "CALL_VOICE": "1",
            },
            ["--bench"],
        )
        self.assertEqual(
            ["npm run build:dev [CALL_VOICE=1]"],
            [ligne for ligne in lignes if "CALL_VOICE" in ligne],
        )
        self.assertNotIn("npm run build", lignes)
        self.assertIn("npm install", lignes)
        self.assertIn("CALL_VOICE=1", sortie)
        self.assertIn("npm run build:dev", sortie)
        self.assertFalse(any("-PcallSpike" in ligne for ligne in lignes))

    def test_call_voice_without_bench_stops_before_npm(self):
        """CALL_VOICE=1 left in the environment of an ordinary build, or of
        the demo APK, stops the script before npm runs: voice calls on are
        for a bench build only."""
        for arguments in ([], ["--lan-cleartext"], ["--call-probe"]):
            with self.subTest(arguments=arguments):
                lignes, sortie = self._lancer(
                    {
                        "BUNDLE_SKIP_REPOS": "1",
                        "CAP_TARGET": SERIE_USB,
                        "CALL_VOICE": "1",
                    },
                    arguments,
                    code=1,
                )
                self.assertEqual([], lignes)
                self.assertIn("--bench", sortie)

    def test_call_voice_combines_with_the_call_probe(self):
        lignes, _ = self._lancer(
            {
                "BUNDLE_SKIP_REPOS": "1",
                "CAP_TARGET": SERIE_USB,
                "CALL_VOICE": "1",
            },
            ["--bench", "--call-probe"],
        )
        self.assertIn("npm run build:dev [CALL_SPIKE=1] [CALL_VOICE=1]", lignes)

    def test_another_call_voice_value_builds_without_voice(self):
        for valeur in ("0", "yes", ""):
            with self.subTest(valeur=valeur):
                lignes, sortie = self._lancer(
                    {
                        "BUNDLE_SKIP_REPOS": "1",
                        "CAP_TARGET": SERIE_USB,
                        "CALL_VOICE": valeur,
                    },
                    ["--bench"],
                )
                self.assertIn("npm run build", lignes)
                self.assertFalse(
                    any("CALL_VOICE" in ligne for ligne in lignes)
                )
                self.assertNotIn("CALL_VOICE=1", sortie)

    def test_an_unknown_argument_stops_before_any_build(self):
        """Une faute de frappe sur l'option produirait sinon un APK sans
        la sonde en croyant l'avoir demandée."""
        lignes, sortie = self._lancer(
            {"BUNDLE_SKIP_REPOS": "1"}, ["--bench", "--call-prob"], code=1
        )
        self.assertIn("argument inconnu : --call-prob", sortie)
        self.assertEqual([], lignes)

    def test_another_signature_exits_3_and_never_uninstalls(self):
        """Une application signée par une autre clé ne s'installe qu'après
        une désinstallation, qui efface ses données : le script s'arrête
        en 3, sans lancer l'application, et ne désinstalle rien."""
        lignes, sortie = self._lancer(
            {
                "BUNDLE_SKIP_REPOS": "1",
                "CAP_TARGET": SERIE_USB,
                "BOUCHON_ECHEC": f"adb -s {SERIE_USB} install",
                "BOUCHON_SORTIE": (
                    "adb: failed to install app-debug.apk: Failure"
                    " [INSTALL_FAILED_UPDATE_INCOMPATIBLE: Package"
                    " ca.erplibre.home signatures do not match]"
                ),
            },
            ["--bench"],
            code=3,
        )
        adb = [ligne for ligne in lignes if ligne.startswith("adb ")]
        self.assertEqual(1, len(adb), lignes)
        self.assertFalse(any("uninstall" in ligne for ligne in lignes))
        self.assertFalse(any(" pm clear" in ligne for ligne in lignes))
        self.assertIn("INSTALL_FAILED_UPDATE_INCOMPATIBLE", sortie)
        self.assertIn("ne désinstalle jamais", sortie)

    def test_another_install_failure_exits_1(self):
        lignes, sortie = self._lancer(
            {
                "BUNDLE_SKIP_REPOS": "1",
                "CAP_TARGET": SERIE_USB,
                "BOUCHON_ECHEC": f"adb -s {SERIE_USB} install",
                "BOUCHON_SORTIE": ("Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]"),
            },
            code=1,
        )
        self.assertIn("INSTALL_FAILED_INSUFFICIENT_STORAGE", sortie)
        self.assertNotIn("ne désinstalle jamais", sortie)
        self.assertFalse(any(" shell monkey " in ligne for ligne in lignes))


# `npx cap run android --list --json` : un objet par cible, sans espace.
LISTE_CAPACITOR = (
    f'[{{"name":"TESTPHONE A","api":"API 30","id":"{SERIE_USB}"}},'
    '{"name":"Emulator (emulator)","api":"API 35","id":"AVD_T"}]'
)


# Le faux serveur Vite que lance le bouchon `npx vite` : il lit --port et
# --host, écrit « vite écoute <hôte>:<port> pid <pid> » au journal dès qu'il
# écoute, et « vite arrêté » sur SIGTERM. FAUX_VITE_DELAI retarde l'écoute,
# FAUX_VITE_ECHEC le fait sortir comme `--strictPort` sur un port pris.
FAUX_VITE = """import os, signal, socket, sys, time
journal, args = sys.argv[1], sys.argv[3:]
port = int(args[args.index("--port") + 1])
hote = args[args.index("--host") + 1]


def noter(texte):
    with open(journal, "a") as f:
        f.write(texte + "\\n")


def arreter(*_):
    noter("vite arrêté")
    sys.exit(0)


signal.signal(signal.SIGTERM, arreter)
if os.environ.get("FAUX_VITE_ECHEC"):
    print("error when starting dev server:")
    print(f"Error: Port {port} is already in use")
    sys.exit(1)
time.sleep(float(os.environ.get("FAUX_VITE_DELAI", "0")))
serveur = socket.socket()
serveur.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
serveur.bind((hote, port))
serveur.listen()
noter(f"vite écoute {hote}:{port} pid {os.getpid()}")
while True:
    connexion, _ = serveur.accept()
    connexion.close()
"""


def _port_libre(hote="127.0.0.1"):
    with socket.socket() as s:
        s.bind((hote, 0))
        return s.getsockname()[1]


def _repond(hote, port):
    try:
        with socket.create_connection((hote, port), timeout=1):
            return True
    except OSError:
        return False


class LeScriptDeLivereload(BancDeScript):
    """Le script démarre le serveur Vite, attend qu'il réponde, lance
    `cap run`, puis arrête ce serveur-là à sa sortie. Chaque test prend un
    port libre ; le mode Wi-Fi écoute sur 127.0.0.2, une adresse de
    bouclage qui n'est ni localhost ni 127.0.0.1."""

    SCRIPT = "compile_and_run_livereload.sh"

    @classmethod
    def setUpClass(cls):
        dossier = tempfile.TemporaryDirectory()
        cls.addClassCleanup(dossier.cleanup)
        cls.faux_vite = Path(dossier.name) / "faux_vite.py"
        cls.faux_vite.write_text(FAUX_VITE)

    def _lancer(self, env, **kwargs):
        env = dict(env)
        env.setdefault("LIVERELOAD_PORT", str(_port_libre()))
        env["BOUCHON_VITE"] = str(self.faux_vite)
        self.port = int(env["LIVERELOAD_PORT"])
        return super()._lancer(env, **kwargs)

    @staticmethod
    def _cap_run(lignes):
        return [
            ligne
            for ligne in lignes
            if ligne.startswith("npx cap run") and "--list" not in ligne
        ]

    def _arrete(self, lignes, hote="127.0.0.1"):
        """Le faux serveur a reçu SIGTERM, son processus a disparu et son
        port ne répond plus."""
        self.assertEqual("vite arrêté", lignes[-1], lignes)
        (ecoute,) = [ligne for ligne in lignes if ligne.startswith("vite écoute ")]
        pid = int(ecoute.rsplit(" ", 1)[1])
        limite = time.monotonic() + 5
        while time.monotonic() < limite:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            self.fail(f"le serveur {pid} tourne encore")
        self.assertFalse(_repond(hote, self.port))

    def test_cap_target_reaches_both_modes(self):
        for hote, ecoute in (("localhost", "127.0.0.1"), ("127.0.0.2",) * 2):
            with self.subTest(hote=hote):
                lignes, _ = self._lancer(
                    {
                        "CAP_TARGET": SERIE_USB,
                        "LIVERELOAD_HOST": hote,
                        "BOUCHON_LISTE": LISTE_CAPACITOR,
                    }
                )
                p = self.port
                attendu = (
                    f"--forwardPorts={p}:{p}"
                    if hote == "localhost"
                    else f"--host={hote} --port={p}"
                )
                self.assertIn("npx cap run android --list --json", lignes)
                self.assertIn(
                    f"npx vite --port {p} --strictPort --host {ecoute}", lignes
                )
                (ligne,) = self._cap_run(lignes)
                self.assertTrue(
                    ligne.startswith(
                        f"npx cap run android --target {SERIE_USB} --live-reload "
                    ),
                    ligne,
                )
                self.assertTrue(ligne.endswith(attendu), ligne)
                self._arrete(lignes, ecoute)

    def test_a_target_capacitor_does_not_list_stops_before_cap_run(self):
        """Le déployeur de `cap run` perd tous les téléphones dès qu'une
        entrée de `adb devices` ne répond pas : la série absente de sa
        liste arrête le script, qui le dit, avant le serveur de dev."""
        autre = '[{"name":"Emulator (emulator)","api":"API 35","id":"AVD_T"}]'
        lignes, sortie = self._lancer(
            {"CAP_TARGET": SERIE_USB, "BOUCHON_LISTE": autre}, code=1
        )
        self.assertEqual(
            ["npx cap run android --list --json"],
            [ligne for ligne in lignes if ligne.startswith("npx ")],
        )
        self.assertIn(f"does not list {SERIE_USB}", sortie)
        self.assertIn("compile_and_run.sh", sortie)
        self.assertIn(autre, sortie)

    def test_without_cap_target_no_target(self):
        lignes, _ = self._lancer({})
        (ligne,) = self._cap_run(lignes)
        self.assertTrue(ligne.startswith("npx cap run android --live-reload "), ligne)

    def test_the_dev_server_answers_before_cap_run_and_stops_after(self):
        """`cap run --live-reload` ne démarre aucun serveur : le script
        lance Vite, attend que son port réponde, et l'arrête à sa sortie."""
        lignes, sortie = self._lancer({"FAUX_VITE_DELAI": "1"})
        vite = lignes.index(
            f"npx vite --port {self.port} --strictPort --host 127.0.0.1"
        )
        (ecoute,) = [
            i for i, ligne in enumerate(lignes) if ligne.startswith("vite écoute ")
        ]
        (cap,) = [lignes.index(ligne) for ligne in self._cap_run(lignes)]
        self.assertLess(vite, ecoute)
        self.assertLess(ecoute, cap)
        self._arrete(lignes)
        self.assertIn("erplibre_livereload_vite.", sortie)
        self.assertIn("dev server stopped", sortie)

    def test_a_busy_port_is_refused_before_the_dev_server(self):
        with socket.socket() as occupant:
            occupant.bind(("127.0.0.1", 0))
            occupant.listen()
            port = occupant.getsockname()[1]
            lignes, sortie = self._lancer({"LIVERELOAD_PORT": str(port)}, code=1)
        self.assertFalse(any(ligne.startswith("npx vite") for ligne in lignes))
        self.assertEqual([], self._cap_run(lignes))
        self.assertIn(f"port {port} is already in use", sortie)
        self.assertIn(f"LIVERELOAD_PORT={port + 1}", sortie)

    def test_a_strict_port_failure_is_reported(self):
        """Vite sort sur un port pris entre la sonde et son démarrage : le
        script le dit, cite son journal et ne lance pas `cap run`."""
        lignes, sortie = self._lancer({"FAUX_VITE_ECHEC": "1"}, code=1)
        self.assertEqual([], self._cap_run(lignes))
        self.assertIn(f"port {self.port} is already in use", sortie)
        self.assertIn(f"Error: Port {self.port} is already in use", sortie)

    def test_a_dev_server_that_never_answers_times_out(self):
        lignes, sortie = self._lancer(
            {"FAUX_VITE_DELAI": "20", "LIVERELOAD_WAIT": "1"}, code=1
        )
        self.assertEqual([], self._cap_run(lignes))
        self.assertIn("within 1 s (LIVERELOAD_WAIT)", sortie)
        self.assertEqual("vite arrêté", lignes[-1], lignes)

    def test_ctrl_c_or_term_during_cap_run_stops_the_dev_server(self):
        """Le serveur vit dans son propre groupe de processus : le signal
        envoyé au groupe du script ne l'atteint pas, c'est le script qui
        l'arrête en sortant."""
        for signal_, code in ((signal.SIGINT, 130), (signal.SIGTERM, 143)):
            with self.subTest(signal=signal_.name):
                lignes, _ = self._lancer(
                    {"BOUCHON_ATTENTE": "npx cap run android --live-reload"},
                    code=code,
                    interrompre=signal_,
                )
                self.assertEqual(1, len(self._cap_run(lignes)))
                self._arrete(lignes)


class LesTraductions(unittest.TestCase):
    def test_every_new_label_has_both_languages(self):
        cles = [
            "Code sources embedded in the APK (Code tool):",
            "Always present: 🧪 Bundle › Test; 🖥 SSH Path does not depend on the APK.",
            "⚡ No extra source, without Bundle › ERPLibre: fast build (default)",
            "🏠 Bundle › ERPLibre: workspace root, over 100 MB",
            "📱 Bundle › Mobile: application source",
            "🔗 Bundle › Mobile + Git URL: chosen repositories",
            "📚 Bundle › Mobile + Git URL: every repository of the manifest",
            "🏠 Include Bundle › ERPLibre (workspace root, over 100 MB), default Yes (N): ",
            "Choice [1]: ",
            "Unknown choice: {choice}",
            (
                "Code › Bundle › ERPLibre, Code › Bundle › Mobile and"
                " Code › Git URL will be unavailable in this APK."
            ),
            (
                "Code › Bundle › Mobile and Code › Git URL will be"
                " unavailable in this APK."
            ),
            "Build it anyway? (y/N): ",
            ("Repository paths, separated by commas, default {paths}, 0 to go back: "),
            "No repository given.",
            "Not in {manifest}: {paths}",
            "Not on disk: {paths}",
            "No manifest to reduce: {path}",
            "Reduced manifest: {path}",
            "adb is not installed: Capacitor will choose the target itself.",
            "Target:",
            "Several devices are ready, install on:",
            "Device number, Enter for {number}, 0 to cancel: ",
            "No device ready to install the APK.",
            ("Continue without a target? Capacitor will list its emulators (y/N): "),
            "Checking the devices again…",
            MENU_SANS_CIBLE,
            "Build cancelled.",
            (
                "Use Capacitor livereload — the script starts a Vite dev"
                " server on this machine and the phone WebView loads src/"
                " from it, hot-reload on every TS/SCSS save; Ctrl+C stops"
                " it. Over USB through adb reverse by default, Wi-Fi only"
                " with LIVERELOAD_HOST (same network). Native"
                " (Java/Gradle/migrations) changes still need a regular"
                " rebuild. default No (Y) : "
            ),
        ]
        for cle in cles:
            with self.subTest(cle=cle):
                entree = todo_i18n.TRANSLATIONS[cle]
                self.assertTrue(entree["fr"].strip())
                self.assertTrue(entree["en"].strip())


if __name__ == "__main__":
    unittest.main()
