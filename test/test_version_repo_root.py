#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le catalogue des versions se lit-il depuis n'importe quel dossier ?

version_manager, get_version.py, update_env_version.py, container_menu et
todo_etat situent conf/supported_version_erplibre.json (et, pour
version_manager, .odoo-version et .repo/installed_odoo_version.txt) depuis la
racine du dépôt qui les porte, et non depuis le répertoire courant.
Un chemin relatif au répertoire courant rend « No such file or directory » à
tout appelant lancé ailleurs qu'à la racine.

Chaque test se place dans un dossier jetable qui porte un FAUX catalogue et
un faux .odoo-version : la réponse doit rester celle du dépôt, pas celle du
leurre.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

from script.todo import container_menu, todo_etat  # noqa: E402
from script.todo import version_manager as vm  # noqa: E402

GET_VERSION = RACINE / "script" / "version" / "get_version.py"
UPDATE_ENV = RACINE / "script" / "version" / "update_env_version.py"
CATALOGUE = RACINE / "conf" / "supported_version_erplibre.json"

# Une version inventée, absente du vrai catalogue : la voir dans une
# réponse prouverait que le leurre du dossier courant a été lu.
LEURRE = "odoo77.0_python3.77.7"


class DossierAilleurs(unittest.TestCase):
    """Un dossier courant jetable, hors du dépôt, garni de leurres."""

    def setUp(self):
        self.ancien = os.getcwd()
        self.ailleurs = tempfile.TemporaryDirectory(prefix="el_version_")
        self.addCleanup(self.ailleurs.cleanup)
        racine = Path(self.ailleurs.name)
        (racine / "conf").mkdir()
        (racine / "conf" / "supported_version_erplibre.json").write_text(
            json.dumps({LEURRE: {"odoo_version": "77.0"}}), encoding="utf-8"
        )
        (racine / ".odoo-version").write_text("77.0\n", encoding="utf-8")
        (racine / ".repo").mkdir()
        (racine / ".repo" / "installed_odoo_version.txt").write_text(
            "odoo77.0\n", encoding="utf-8"
        )
        os.chdir(racine)
        self.addCleanup(os.chdir, self.ancien)


class TestVersionManager(DossierAilleurs):
    def test_les_chemins_partent_de_la_racine_du_depot(self):
        self.assertEqual(Path(vm.REPO_ROOT).resolve(), RACINE)
        for chemin in (
            vm.VERSION_DATA_FILE,
            vm.INSTALLED_ODOO_VERSION_FILE,
            vm.ODOO_VERSION_FILE,
        ):
            with self.subTest(chemin=chemin):
                self.assertTrue(os.path.isabs(chemin))
                self.assertTrue(
                    Path(chemin).resolve().is_relative_to(RACINE), chemin
                )

    def test_le_catalogue_se_lit_hors_de_la_racine(self):
        versions, installees, active = vm.get_odoo_version()
        attendues = set(json.loads(CATALOGUE.read_text(encoding="utf-8")))
        self.assertEqual(attendues, {v["erplibre_version"] for v in versions})
        self.assertNotIn("odoo77.0", installees)
        self.assertNotEqual("odoo77.0", active)

    def test_meme_reponse_qu_a_la_racine(self):
        ailleurs = vm.get_odoo_version()
        os.chdir(RACINE)
        self.assertEqual(vm.get_odoo_version(), ailleurs)


class TestGetVersion(DossierAilleurs):
    def lancer(self, *args, cwd=None):
        return subprocess.run(
            [sys.executable, str(GET_VERSION), *args],
            cwd=cwd or self.ailleurs.name,
            capture_output=True,
            text=True,
        )

    def test_le_triplet_se_lit_hors_de_la_racine(self):
        odoo = json.loads(CATALOGUE.read_text(encoding="utf-8"))
        odoo = next(iter(odoo.values()))["odoo_version"]
        ailleurs = self.lancer("--odoo_version", odoo)
        self.assertEqual(0, ailleurs.returncode, ailleurs.stderr)
        racine = self.lancer("--odoo_version", odoo, cwd=RACINE)
        self.assertEqual(racine.stdout, ailleurs.stdout)
        self.assertEqual(odoo, ailleurs.stdout.split()[0])

    def test_la_liste_ignore_le_catalogue_du_dossier_courant(self):
        sortie = self.lancer("--list")
        self.assertEqual(0, sortie.returncode, sortie.stderr)
        self.assertNotIn(LEURRE, sortie.stdout)
        for cle in json.loads(CATALOGUE.read_text(encoding="utf-8")):
            self.assertIn(cle, sortie.stdout)


class TestUpdateEnvVersion(DossierAilleurs):
    """update_env_version.py travaille dans le checkout qui le porte : lancé
    d'ailleurs, il s'y place avant de lire quoi que ce soit."""

    def lancer(self, cwd):
        return subprocess.run(
            [sys.executable, str(UPDATE_ENV), "--list"],
            cwd=cwd,
            capture_output=True,
            text=True,
        )

    def test_la_liste_se_lit_hors_de_la_racine(self):
        ailleurs = self.lancer(self.ailleurs.name)
        self.assertEqual(0, ailleurs.returncode, ailleurs.stderr)
        self.assertNotIn(LEURRE, ailleurs.stdout)
        for cle in json.loads(CATALOGUE.read_text(encoding="utf-8")):
            self.assertIn(cle, ailleurs.stdout)
        self.assertIn(f"Work on directory {RACINE}", ailleurs.stderr)
        self.assertEqual(self.lancer(RACINE).stdout, ailleurs.stdout)


class TestContainerMenu(DossierAilleurs):
    def test_le_catalogue_part_de_la_racine(self):
        self.assertEqual(Path(container_menu.CATALOGUE), CATALOGUE)

    def test_les_versions_se_lisent_hors_de_la_racine(self):
        versions = container_menu.ContainerMenuMixin._container_versions_odoo(
            None
        )
        self.assertNotIn("77.0", versions)
        attendues = {
            cle.split("_")[0].removeprefix("odoo")
            for cle in json.loads(CATALOGUE.read_text(encoding="utf-8"))
        }
        self.assertEqual(attendues, set(versions))


class TestTodoEtat(DossierAilleurs):
    """todo_etat lit sous la racine qu'on lui donne : le leurre du dossier
    courant n'y entre pas."""

    def test_meme_bilan_qu_a_la_racine(self):
        ailleurs = todo_etat.versions_odoo(str(RACINE))
        self.assertNotIn("77.0", [v[0] for v in ailleurs])
        os.chdir(RACINE)
        self.assertEqual(todo_etat.versions_odoo(str(RACINE)), ailleurs)

    def test_la_racine_donnee_decide_seule(self):
        os.chdir(RACINE)
        leurre = todo_etat.versions_odoo(self.ailleurs.name)
        self.assertEqual("77.0", leurre[0][0])


if __name__ == "__main__":
    unittest.main()
