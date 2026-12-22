#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Intégrité d'une instance Tryton contre son épinglage.

Ce qui se garde :
- versions : trytond à sa version exacte, proteus et les modules dans la
  série, gunicorn exact en production ; un trytond en retard avertit, une
  distribution d'une autre série ou absente échoue ;
- un venv qui ne répond pas, ou une distribution absente, échoue ;
- sao : package.json à la version épinglée, et l'archive gardée à
  l'empreinte de l'épinglage ; une archive absente avertit ; un sao
  absent, ou sans les dépendances de npm, échoue ;
- files : la sonde des RECORD tourne pour de vrai, sur un site-packages
  inventé, et voit un fichier modifié ou absent ; les chemins hors du
  site-packages ne se vérifient pas ; un écart rend un fail ;
- main : une instance inconnue rend 2, un fail rend 1, une instance saine
  0, avec --instance comme avec --all.
"""

import base64
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from tryton_ops_bench import Banc  # noqa: E402

from script.erp_common.archive import sha256_file  # noqa: E402
from script.erp_common.native import PROBE_VERSIONS  # noqa: E402
from script.tryton import integrity, lib_tryton  # noqa: E402

PIN = lib_tryton.read_pin(str(RACINE))


def jeu(trytond=PIN["trytond"]):
    out = {"trytond": trytond, "proteus": "8.0.3"}
    out.update(
        {f"trytond-{m}".replace("_", "-"): "8.0.2" for m in PIN["modules"]}
    )
    out["gunicorn"] = PIN["gunicorn"]
    return out


class TestVersions(unittest.TestCase):
    def test_at_the_pin_nothing_is_missing(self):
        self.assertEqual(
            integrity.version_gaps(jeu(), PIN, True), ([], [], [])
        )

    def test_a_trytond_behind_is_behind(self):
        _m, _f, retard = integrity.version_gaps(jeu("8.0.1"), PIN, False)
        self.assertEqual(len(retard), 1)
        self.assertIn("8.0.1", retard[0])

    def test_another_series_is_foreign(self):
        found = jeu()
        found["trytond-sale"] = "7.0.40"
        _m, etrangers, _r = integrity.version_gaps(found, PIN, False)
        self.assertEqual(etrangers, ["trytond-sale 7.0.40"])

    def test_gunicorn_counts_in_production_only(self):
        found = jeu()
        del found["gunicorn"]
        self.assertEqual(integrity.version_gaps(found, PIN, False)[0], [])
        self.assertEqual(
            integrity.version_gaps(found, PIN, True)[0], ["gunicorn"]
        )


class Venv:
    """Le venv simulé : la sonde des versions rend `versions`, celle des
    RECORD rend `fichiers` ; `muet` fait échouer l'interpréteur."""

    def __init__(self, versions):
        self.versions = versions
        self.fichiers = {
            "trytond": {"version": "8.0.15", "modified": [], "missing": []}
        }
        self.muet = None

    def run(self, argv):
        if self.muet:
            return self.muet
        if PROBE_VERSIONS in argv:
            return 0, json.dumps(self.versions)
        if integrity.PROBE_FILES in argv:
            return 0, json.dumps(self.fichiers)
        return 127, "commande inattendue"


class TestVerdicts(unittest.TestCase):
    entree = {"venv": "/srv/invente/venv", "mode": "dev"}

    def test_a_silent_venv_fails(self):
        for muet in ((1, "Traceback"), (0, "pas du JSON")):
            with self.subTest(muet=muet):
                venv = Venv(jeu())
                venv.muet = muet
                r = integrity.check_versions(self.entree, PIN, venv)
                self.assertEqual(r.level, "fail")
                self.assertEqual(
                    integrity.check_files(self.entree, PIN, venv).level,
                    "fail",
                )

    def test_a_missing_module_fails(self):
        versions = jeu()
        module = "trytond-" + PIN["modules"][0].replace("_", "-")
        del versions[module]
        r = integrity.check_versions(self.entree, PIN, Venv(versions))
        self.assertEqual(r.level, "fail")
        self.assertIn(module, r.detail)

    def test_at_the_pin_versions_are_ok(self):
        r = integrity.check_versions(self.entree, PIN, Venv(jeu()))
        self.assertEqual(r.level, "ok")

    def test_a_modified_or_missing_file_fails(self):
        for cle in ("modified", "missing"):
            with self.subTest(cle=cle):
                venv = Venv(jeu())
                venv.fichiers["trytond"][cle] = ["trytond/a.py"]
                r = integrity.check_files(self.entree, PIN, venv)
                self.assertEqual(r.level, "fail")
                self.assertIn("trytond/a.py", r.detail)
        r = integrity.check_files(self.entree, PIN, Venv(jeu()))
        self.assertEqual(r.level, "ok")


class TestSao(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.venv = self.tmp / "demo" / "venv"
        sao = self.tmp / "demo" / "sao"
        (sao / "node_modules" / "jquery" / "dist").mkdir(parents=True)
        (sao / "node_modules" / "jquery" / "dist" / "jquery.js").write_text("")
        (sao / "index.html").write_text("")
        (sao / "package.json").write_text(
            json.dumps({"version": PIN["sao_version"]})
        )
        self.archive = Path(integrity.sao_archive(PIN, str(self.tmp)))
        self.archive.parent.mkdir(parents=True)
        self.archive.write_bytes(b"sao invente")
        self.entree = {"venv": str(self.venv)}

    def verdict(self, pin=None):
        return integrity.check_sao(
            "demo", self.entree, pin or PIN, str(self.tmp)
        )

    def test_the_archive_checksum_is_compared_to_the_pin(self):
        self.assertEqual(self.verdict().level, "fail")
        pin = dict(PIN, sao_sha256=sha256_file(self.archive))
        self.assertEqual(self.verdict(pin).level, "ok")

    def test_a_missing_archive_warns(self):
        self.archive.unlink()
        self.assertEqual(self.verdict().level, "warn")

    def test_another_version_warns(self):
        pin = dict(PIN, sao_version="8.0.99")
        self.assertEqual(self.verdict(pin).level, "warn")

    def test_an_absent_sao_fails(self):
        (self.tmp / "demo" / "sao" / "index.html").unlink()
        self.assertEqual(self.verdict().level, "fail")

    def test_an_incomplete_npm_install_fails(self):
        marqueur = self.tmp / "demo" / "sao" / integrity.SAO_MARKER
        marqueur.unlink()
        verdict = self.verdict()
        self.assertEqual(verdict.level, "fail")
        self.assertIn(integrity.SAO_MARKER, verdict.detail)


class TestMain(Banc):
    """main sur le registre et l'épinglage du banc ; l'archive de sao
    n'est pas gardée, ce qui avertit sans échouer."""

    def setUp(self):
        super().setUp()
        marqueur = self.sao / integrity.SAO_MARKER
        marqueur.parent.mkdir(parents=True)
        marqueur.write_text("")
        (self.sao / "index.html").write_text("")
        pin = lib_tryton.read_pin(str(self.racine))
        (self.sao / "package.json").write_text(
            json.dumps({"version": pin["sao_version"]})
        )
        self.venv_simule = Venv(jeu())
        self.outils = self.tmp / "outils"

    def verifier(self, *argv):
        return self.sortie_de(
            integrity.main,
            list(argv),
            root=str(self.racine),
            system=self.venv_simule,
            tools=str(self.outils),
        )

    def test_an_unknown_instance_gives_2(self):
        code, _sortie = self.verifier("--instance", "inconnue")
        self.assertEqual(code, 2)

    def test_a_healthy_instance_gives_0(self):
        code, sortie = self.verifier("--instance", "demo", "--files")
        self.assertEqual(code, 0, sortie)
        self.assertIn("== demo", sortie)

    def test_any_fail_gives_1(self):
        self.venv_simule.fichiers["trytond"]["modified"] = ["trytond/a.py"]
        code, sortie = self.verifier("--instance", "demo", "--files")
        self.assertEqual(code, 1, sortie)
        self.assertIn("trytond/a.py", sortie)

    def test_all_checks_every_instance(self):
        autre = dict(self.entree, venv=str(self.tmp / "autre" / "venv"))
        self.ecrire_registre({"demo": self.entree, "autre": autre})
        code, sortie = self.verifier("--all")
        self.assertEqual(code, 1, sortie)
        self.assertIn("== autre", sortie)
        self.assertIn("== demo", sortie)


def enregistrer(site, nom, version, fichiers):
    """Une distribution inventée dans `site`, avec son RECORD."""
    info = site / f"{nom}-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {nom}\nVersion: {version}\n"
    )
    lignes = []
    for chemin, contenu in fichiers.items():
        cible = site / chemin
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_bytes(contenu)
        digest = base64.urlsafe_b64encode(hashlib.sha256(contenu).digest())
        lignes.append(f"{chemin},sha256={digest.rstrip(b'=').decode()},1")
    lignes.append("../../bin/outil,sha256=AAAA,1")
    lignes.append(f"{info.name}/RECORD,,")
    (info / "RECORD").write_text("\n".join(lignes) + "\n")


class TestFichiers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.site = Path(tmp.name) / "site-packages"
        enregistrer(
            self.site,
            "trytond",
            "8.0.15",
            {"trytond/__init__.py": b"x = 1\n", "trytond/a.py": b"a\n"},
        )

    def sonder(self):
        fini = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                integrity.PROBE_FILES,
                str(self.site),
                "trytond",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(fini.stdout.strip().splitlines()[-1])["trytond"]

    def test_an_intact_distribution_has_no_gap(self):
        vu = self.sonder()
        self.assertEqual(
            vu, {"version": "8.0.15", "modified": [], "missing": []}
        )

    def test_a_modified_and_a_missing_file_are_seen(self):
        (self.site / "trytond" / "a.py").write_bytes(b"b\n")
        (self.site / "trytond" / "__init__.py").unlink()
        vu = self.sonder()
        self.assertEqual(vu["modified"], ["trytond/a.py"])
        self.assertEqual(vu["missing"], ["trytond/__init__.py"])


if __name__ == "__main__":
    unittest.main()
