#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le reecrivain de style MapLibre du serveur de cartes.

Un style publie doit ne pointer que vers le serveur local, avec exactement
une barre oblique entre les morceaux d'URL, et ne reclamer que des polices
effectivement telechargees : sinon la carte s'affiche sans etiquettes.
"""

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(RACINE, "script/install/map_style_rewrite.py")
sys.path.insert(0, os.path.join(RACINE, "script/install"))

import map_style_rewrite  # noqa: E402

STYLE = {
    "version": 8,
    "sprite": "https://tiles.example.net/sprites/liberty",
    "glyphs": "https://tiles.example.net/fonts/{fontstack}/{range}.pbf",
    "sources": {
        "openmaptiles": {"type": "vector", "url": "https://x.example.net/t"},
        "photos": {"type": "raster", "tiles": ["https://x.example.net/p"]},
    },
    "layers": [
        {"id": "fond", "type": "background"},
        {
            "id": "noms",
            "type": "symbol",
            "source": "openmaptiles",
            "source-layer": "place",
            "layout": {"text-font": ["Noto Sans Regular"]},
        },
        {"id": "photo", "type": "raster", "source": "photos"},
    ],
}


class TestReecritureDuStyle(unittest.TestCase):
    def test_urls_locales_et_sources_etrangeres_retirees(self):
        """Les trois URLs pointent vers la base ; la source raster tombe."""
        sortie = map_style_rewrite.rewrite_style(
            STYLE, "https://example.org/map", "demo"
        )
        self.assertEqual(
            sortie["sources"]["openmaptiles"]["url"],
            "https://example.org/map/tiles/demo",
        )
        self.assertEqual(
            sortie["glyphs"],
            "https://example.org/map/fonts/{fontstack}/{range}.pbf",
        )
        self.assertEqual(sortie["sprite"], "https://example.org/map/sprites/demo")
        self.assertNotIn("photos", sortie["sources"])
        self.assertEqual([c["id"] for c in sortie["layers"]], ["fond", "noms"])

    def test_entree_non_modifiee(self):
        """Le style fourni n'est pas muté."""
        avant = copy.deepcopy(STYLE)
        map_style_rewrite.rewrite_style(STYLE, "https://example.org/map", "demo")
        self.assertEqual(STYLE, avant)

    def test_barre_finale_ou_prefixe_donnent_les_memes_urls(self):
        """Une base avec ou sans barre finale produit le même style."""
        a = map_style_rewrite.rewrite_style(STYLE, "https://example.org/map/", "d")
        b = map_style_rewrite.rewrite_style(STYLE, "https://example.org/map", "d")
        c = map_style_rewrite.rewrite_style(STYLE, "https://example.org/map//", "d")
        self.assertEqual(a, b)
        self.assertEqual(b, c)
        self.assertNotIn("//tiles", json.dumps(a).replace("https://", ""))

    def test_piles_de_polices(self):
        self.assertEqual(map_style_rewrite.font_stacks(STYLE), ["Noto Sans Regular"])


class TestLigneDeCommande(unittest.TestCase):
    def _lancer(self, dossier_polices):
        with tempfile.TemporaryDirectory() as tmp:
            entree = os.path.join(tmp, "in.json")
            sortie = os.path.join(tmp, "out.json")
            with open(entree, "w", encoding="utf-8") as f:
                json.dump(STYLE, f)
            polices = os.path.join(tmp, "fonts")
            os.makedirs(polices)
            for pile in dossier_polices:
                os.makedirs(os.path.join(polices, pile))
            res = subprocess.run(
                [
                    sys.executable,
                    SCRIPT,
                    entree,
                    sortie,
                    "https://example.org/map",
                    "demo",
                    "--fonts-dir",
                    polices,
                ],
                capture_output=True,
                text=True,
            )
            return res, os.path.exists(sortie)

    def test_police_absente_sortie_2_et_nommee(self):
        res, ecrit = self._lancer([])
        self.assertEqual(res.returncode, 2)
        self.assertIn("Noto Sans Regular", res.stderr)
        self.assertFalse(ecrit)

    def test_polices_presentes_style_ecrit(self):
        res, ecrit = self._lancer(["Noto Sans Regular"])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(ecrit)


if __name__ == "__main__":
    unittest.main()
