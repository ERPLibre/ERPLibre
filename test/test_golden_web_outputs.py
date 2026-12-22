#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les sorties d'Odoo et de Tryton comparées à leur état figé.

golden_web_outputs.outputs rend, depuis le code du dépôt, les sites nginx,
les commandes distantes et les guides de connexion d'une VM Odoo et d'une
VM Tryton ; fixtures/golden_web_outputs.json garde les mêmes sorties,
rendues par le même module depuis l'arbre d'un commit antérieur à ERPNext.
Une sortie qui change sans être voulue y apparaît par sa clé et son diff.
Un changement voulu se fige à nouveau par :

    python3 -I test/golden_web_outputs.py . \
        test/fixtures/golden_web_outputs.json
"""

import difflib
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import golden_web_outputs as golden  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


class TestLesSortiesFigees(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fige = golden.unpack(
            json.loads(golden.GOLDEN.read_text(encoding="utf-8"))
        )
        ici = os.getcwd()
        try:
            os.chdir(REPO)
            cls.rendu = golden.outputs(REPO)
        finally:
            os.chdir(ici)

    def test_the_same_keys(self):
        self.assertEqual(sorted(self.fige), sorted(self.rendu))

    def test_every_output_matches_its_frozen_text(self):
        for cle, attendu in sorted(self.fige.items()):
            with self.subTest(cle):
                obtenu = self.rendu.get(cle, "")
                if obtenu != attendu:
                    diff = "".join(
                        difflib.unified_diff(
                            attendu.splitlines(True),
                            obtenu.splitlines(True),
                            "figé",
                            "rendu",
                            n=1,
                        )
                    )
                    self.fail(f"{cle}\n{diff[:4000]}")

    def test_every_erp_mode_and_lang_is_covered(self):
        prefixes = {cle.rsplit("/", 1)[0] for cle in self.fige}
        for attendu in (
            "nginx/odoo-12.0",
            "nginx/odoo-18.0",
            "nginx/tryton",
            "remote/odoo18/prod",
            "remote/tryton/prod",
            "motd/odoo/en/prod",
            "motd/tryton/fr/prod",
        ):
            self.assertIn(attendu, prefixes)
        for mode in ("none", "direct", "selfsigned", "http", "letsencrypt"):
            self.assertIn(f"remote/tryton/prod/{mode}", self.fige)

    def test_the_kit_is_masked_and_no_site_failed(self):
        for cle, texte in self.fige.items():
            with self.subTest(cle):
                self.assertFalse(texte.startswith("exit "), texte[:200])
                if cle.startswith("remote/") and "base64 -d" in texte:
                    self.assertIn(f"printf %s {golden.KIT} | base64", texte)


if __name__ == "__main__":
    unittest.main()
