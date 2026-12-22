#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Trouver les benchs ERPNext d'une machine.

La sonde tourne pour de vrai, sous sh, sur une arborescence inventée : un
bench avec frappe et erpnext, un dossier sites/ sans apps/frappe. Ce qui se
garde :
- le bench se rapporte avec les versions de frappe et d'erpnext, le site
  par défaut et le port web ; le faux bench, non ;
- aucun secret de common_site_config.json ne sort de la sonde ;
- avec --local, un bench inscrit nomme son instance, les autres sont dits
  hors du registre ; le rapport s'écrit en 0600 sous private/ ;
- une sortie sans en-tête classe l'hôte en erreur ; aucune cible : code 2.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.erpnext import detect  # noqa: E402

SECRET = "MotInvente4z"


def poser_bench(racine, frappe="16.67.1", erpnext="16.64.0"):
    bench = racine / "frappe-bench"
    sites = bench / "sites"
    sites.mkdir(parents=True)
    (sites / "common_site_config.json").write_text(
        "{\n"
        ' "default_site": "demo.localhost",\n'
        f' "root_password": "{SECRET}",\n'
        ' "webserver_port": 8000\n'
        "}\n"
    )
    for app, version in (("frappe", frappe), ("erpnext", erpnext)):
        paquet = bench / "apps" / app / app
        paquet.mkdir(parents=True)
        (paquet / "__init__.py").write_text(f'__version__ = "{version}"\n')
    return bench


class Sonde(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.bench = poser_bench(self.tmp / "maison" / "u")
        faux = self.tmp / "maison" / "autre" / "sites"
        faux.mkdir(parents=True)
        (faux / "common_site_config.json").write_text("{}")

    def sonder(self):
        with open(detect.PROBE, "rb") as f:
            fini = subprocess.run(
                ["sh", "-s", "--", "9", str(self.tmp / "maison")],
                input=f.read(),
                capture_output=True,
            )
        return fini.returncode, fini.stdout.decode()

    def test_bench_trouve(self):
        code, sortie = self.sonder()
        self.assertEqual(code, 0)
        rapport = detect.parse_probe(sortie)
        self.assertEqual(rapport["status"], "yes")
        self.assertEqual(len(rapport["installs"]), 1)
        trouve = rapport["installs"][0]
        self.assertEqual(trouve["path"], str(self.bench))
        self.assertEqual(trouve["frappe"], "16.67.1")
        self.assertEqual(trouve["erpnext"], "16.64.0")
        self.assertEqual(trouve["site"], "demo.localhost")
        self.assertEqual(trouve["port"], "8000")
        self.assertNotIn(SECRET, sortie)

    def test_registre_et_rapport(self):
        racine = self.tmp / "depot"
        registre = racine / "private" / "erpnext" / "instances.json"
        registre.parent.mkdir(parents=True)
        registre.write_text(
            json.dumps({"instances": {"demo": {"bench": str(self.bench)}}})
        )
        code, sortie = self.sortie(
            ["--local", "--root", str(self.tmp / "maison")], racine
        )
        self.assertEqual(code, 0, sortie)
        self.assertIn("demo", sortie)
        inventaire = racine / "private" / "erpnext" / "inventory"
        rapports = list(inventaire.iterdir())
        self.assertEqual(len(rapports), 1)
        self.assertEqual(rapports[0].stat().st_mode & 0o777, 0o600)
        self.assertNotIn(SECRET, rapports[0].read_text())

    def test_hors_registre(self):
        racine = self.tmp / "depot"
        code, sortie = self.sortie(
            ["--local", "--root", str(self.tmp / "maison")], racine
        )
        self.assertEqual(code, 0, sortie)
        self.assertIn(str(self.bench), sortie)

    def sortie(self, argv, racine):
        import contextlib
        import io

        tampon = io.StringIO()

        def sonde(cmd):
            with open(detect.PROBE, "rb") as f:
                fini = subprocess.run(cmd, input=f.read(), capture_output=True)
            return fini.returncode, fini.stdout.decode()

        with contextlib.redirect_stdout(tampon):
            code = detect.main(argv, root=str(racine), probe=sonde)
        return code, tampon.getvalue()

    def test_sans_en_tete(self):
        self.assertEqual(detect.classify(1, "bash: sh: not found"), "error")
        self.assertIsNone(detect.parse_probe("rien"))

    def test_sans_cible(self):
        code, sortie = self.sortie([], self.tmp / "depot")
        self.assertEqual(code, 2)

    def test_profondeur_par_defaut(self):
        chemin = os.path.join(
            "home",
            "u",
            ".local",
            "share",
            "ERPLibre",
            "erpnext",
            "demo",
            "frappe-bench",
            "sites",
            "common_site_config.json",
        )
        self.assertLessEqual(len(Path(chemin).parts) - 1, detect.DEFAULT_DEPTH)


if __name__ == "__main__":
    unittest.main()
