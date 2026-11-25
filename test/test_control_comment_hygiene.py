#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Aucune donnée identifiante dans les commentaires du pilotage.

Le pilotage du Stream Deck par un Odoo vit dans trois dépôts : les
scripts d'ERPLibre Home d'ERPLibre (TODO et installateur), l'extension
GNOME et le module erplibre_streamdeck. script/analyse/check_comment_hygiene.py
lit leurs commentaires ; ce test le lance sur chacun de leurs fichiers et
échoue sur toute trouvaille de la famille « identifiant » (adresse,
courriel, chemin de compte, terme du fichier privé). Les familles « récit »
et « nom » restent des signaux à relire : l'outil ne les tranche pas, ce
test non plus.

L'outil lit les commentaires « # » et les docstrings : les fichiers
Python et shell de chaque dépôt. Le JavaScript de l'extension, dont les
commentaires s'ouvrent par « // », lui échappe.

L'extension et le module peuvent manquer d'un checkout : chacun est alors
sauté, et le dit.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "script/analyse"))
import check_comment_hygiene as hygiene  # noqa: E402

EXTENSION = RACINE / "script/gnome-extension/erplibre_home"
# Le module, sous chaque version d'Odoo du checkout qui l'a.
MODULES = sorted(
    RACINE.glob("odoo*/addons/ERPLibre_erplibre_addons/erplibre_streamdeck")
)
SUFFIXES = (".py", ".sh")


def fichiers_erplibre():
    """Les scripts d'ERPLibre Home d'ERPLibre et le test du pilotage."""
    return sorted(
        [
            *(RACINE / "script/todo").glob("erplibre_home_*.py"),
            RACINE / "script/todo/streamdeck_menu.py",
            *(RACINE / "script/install").glob("*erplibre_home*.sh"),
            RACINE / "test/test_erplibre_home_pilot.py",
        ]
    )


def fichiers_sous(dossier):
    """Les fichiers Python et shell sous `dossier`, dépendances exclues."""
    return sorted(
        chemin
        for chemin in dossier.rglob("*")
        if chemin.suffix in SUFFIXES
        and chemin.is_file()
        and "node_modules" not in chemin.parts
        and "__pycache__" not in chemin.parts
    )


def identifiants(fichiers):
    """« chemin:ligne motif » de chaque trouvaille identifiante."""
    termes = hygiene.termes_interdits()
    return [
        "%s:%s %s" % (t["file"], t["line"], t["pattern"])
        for fichier in fichiers
        for t in hygiene.inspect(str(fichier), termes=termes)
        if t["kind"] == "identifiant"
    ]


class LePilotage(unittest.TestCase):
    def test_the_sweep_sees_an_account_path(self):
        """Le balayage n'est pas vide de sens : un chemin de compte inventé,
        dans un commentaire, en sort."""
        with tempfile.TemporaryDirectory() as dossier:
            fichier = Path(dossier, "exemple.py")
            fichier.write_text(
                "# lu sous /home/poste-fictif/.config\nx = 1\n",
                encoding="utf-8",
            )
            self.assertEqual(
                ["%s:1 compte" % fichier], identifiants([fichier])
            )

    def test_the_erplibre_scripts_carry_no_identifying_data(self):
        fichiers = fichiers_erplibre()
        self.assertTrue(all(os.path.isfile(f) for f in fichiers))
        self.assertEqual([], identifiants(fichiers))

    @unittest.skipUnless(
        (EXTENSION / "metadata.json").is_file(),
        "script/gnome-extension/erplibre_home absent :"
        " make erplibre_home_install_extension",
    )
    def test_the_extension_carries_no_identifying_data(self):
        fichiers = fichiers_sous(EXTENSION)
        self.assertTrue(fichiers)
        self.assertEqual([], identifiants(fichiers))

    @unittest.skipUnless(MODULES, "module erplibre_streamdeck absent")
    def test_the_erplibre_streamdeck_module_carries_no_identifying_data(
        self,
    ):
        for module in MODULES:
            with self.subTest(module=str(module.relative_to(RACINE))):
                fichiers = fichiers_sous(module)
                self.assertTrue(fichiers)
                self.assertEqual([], identifiants(fichiers))


if __name__ == "__main__":
    unittest.main()
