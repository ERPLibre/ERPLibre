#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Écrire le .env d'un compose ERP depuis son modèle.

Ce qui se garde :
- chaque « NOM_PASSWORD= » vide reçoit un secret neuf, hexadécimal, et
  toute autre ligne passe telle quelle ;
- le fichier naît en 0600, jamais plus ouvert ;
- un fichier présent n'est jamais réécrit : ses mots de passe sont ceux
  des volumes déjà créés ;
- la sortie nomme les variables générées, jamais leurs valeurs.
"""

import contextlib
import io
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.docker import compose_env  # noqa: E402

MODELE = (
    "# commentaire\n"
    "EXEMPLE_BIND=127.0.0.1\n"
    "EXEMPLE_DB_PASSWORD=\n"
    "EXEMPLE_ADMIN_PASSWORD=\r\n"
    "EXEMPLE_FIXE_PASSWORD=deja-choisi\n"
    "EXEMPLE_PASSWORD_HINT=\n"
)


def lancer(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = compose_env.main(argv)
    return code, out.getvalue()


class TestFill(unittest.TestCase):
    def test_seuls_les_mots_de_passe_vides(self):
        valeurs = iter(("aaa", "bbb"))
        text, noms = compose_env.fill(MODELE, lambda: next(valeurs))
        self.assertEqual(
            noms, ["EXEMPLE_DB_PASSWORD", "EXEMPLE_ADMIN_PASSWORD"]
        )
        self.assertEqual(
            text,
            MODELE.replace("DB_PASSWORD=\n", "DB_PASSWORD=aaa\n").replace(
                "ADMIN_PASSWORD=\r\n", "ADMIN_PASSWORD=bbb\r\n"
            ),
        )

    def test_secret_par_defaut(self):
        text, _noms = compose_env.fill("A_PASSWORD=\nB_PASSWORD=\n")
        a, b = (line.split("=", 1)[1] for line in text.splitlines())
        self.assertRegex(a, r"^[0-9a-f]{32}$")
        self.assertNotEqual(a, b)

    def test_output_path(self):
        self.assertEqual(
            compose_env.output_path("docker/x.env.example"), "docker/x.env"
        )
        self.assertIsNone(compose_env.output_path("docker/x.env"))
        self.assertIsNone(compose_env.output_path(".example"))


class TestMain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.modele = Path(self.tmp.name) / "exemple.env.example"
        self.modele.write_bytes(MODELE.encode("utf-8"))
        self.cible = Path(self.tmp.name) / "exemple.env"

    def test_ecrit_en_0600(self):
        code, out = lancer([str(self.modele)])
        self.assertEqual(code, 0)
        mode = stat.S_IMODE(os.stat(self.cible).st_mode)
        self.assertEqual(mode, 0o600)
        text = self.cible.read_text(encoding="utf-8")
        self.assertIn("EXEMPLE_BIND=127.0.0.1\n", text)
        self.assertIn("EXEMPLE_DB_PASSWORD", out)
        for line in text.splitlines():
            if line.startswith("EXEMPLE_DB_PASSWORD="):
                secret = line.split("=", 1)[1]
        self.assertRegex(secret, r"^[0-9a-f]{32}$")
        self.assertNotIn(secret, out)
        # Les fins de ligne du modèle sont gardées, CRLF compris.
        self.assertRegex(
            self.cible.read_bytes(),
            rb"EXEMPLE_ADMIN_PASSWORD=[0-9a-f]{32}\r\n",
        )

    def test_ne_reecrit_jamais(self):
        self.cible.write_text("EXEMPLE_DB_PASSWORD=ancien\n", encoding="utf-8")
        code, _out = lancer([str(self.modele)])
        self.assertEqual(code, 1)
        self.assertEqual(
            self.cible.read_text(encoding="utf-8"),
            "EXEMPLE_DB_PASSWORD=ancien\n",
        )

    def test_lien_present_refuse(self):
        os.symlink(Path(self.tmp.name) / "ailleurs", self.cible)
        code, _out = lancer([str(self.modele)])
        self.assertEqual(code, 1)
        self.assertFalse((Path(self.tmp.name) / "ailleurs").exists())

    def test_modele_sans_suffixe(self):
        code, _out = lancer([str(self.cible)])
        self.assertEqual(code, 1)

    def test_sortie_egale_au_modele(self):
        code, _out = lancer([str(self.modele), "--output", str(self.modele)])
        self.assertEqual(code, 1)
        self.assertEqual(self.modele.read_bytes(), MODELE.encode("utf-8"))

    def test_modele_illisible(self):
        code, _out = lancer([str(self.modele) + ".absent.example"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
