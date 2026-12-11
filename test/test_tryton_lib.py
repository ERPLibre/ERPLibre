#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le cœur pur de script/tryton/ : épinglage, systèmes, rendus.

Ce qui se garde :
- l'épinglage du dépôt se lit, et un épinglage incohérent (version hors
  de sa série, somme qui n'est pas un sha256, nom de module douteux) est
  refusé plutôt que rendu ;
- seuls Debian 13 et Ubuntu 24.04 et suivantes, en amd64, reçoivent
  Tryton, et un refus nomme le système ;
- le fichier de TRYTONPASSFILE tient toujours en une ligne, sans quoi
  trytond-admin attendrait une saisie ;
- l'unité systemd et trytond.conf portent ce qu'il faut, et refusent ce
  qu'une ligne couperait.
"""

import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.tryton import lib_tryton, units  # noqa: E402

SHA = "0" * 64


def donnees():
    """Un épinglage valide, indépendant du fichier du dépôt."""
    return {
        "default": "8.0",
        "series": {
            "8.0": {
                "trytond": "8.0.7",
                "sao": {"version": "8.0.3", "sha256": SHA},
                "python": "3.14",
                "node": "24",
                "gunicorn": "23.0.0",
                "modules": ["party", "account_invoice"],
            }
        },
        "tools": {
            "uv": {"version": "0.1.2", "sha256": SHA},
            "nvm": {"version": "v0.9.9", "sha256": SHA},
        },
    }


class TestPin(unittest.TestCase):
    def test_epinglage_du_depot(self):
        pin = lib_tryton.read_pin(str(RACINE))
        self.assertEqual(pin["series"], "8.0")
        self.assertTrue(pin["trytond"].startswith("8.0."))
        self.assertTrue(pin["sao_url"].startswith("https://downloads.tryton"))
        self.assertIn("account_invoice_stock", pin["modules"])

    def test_aplati_et_urls(self):
        pin = lib_tryton.parse_pin(donnees())
        self.assertEqual(
            pin["sao_url"],
            "https://downloads.tryton.org/8.0/tryton-sao-8.0.3.tgz",
        )
        self.assertIn("/download/0.1.2/", pin["uv_url"])
        self.assertIn("/v0.9.9/nvm.sh", pin["nvm_url"])

    def test_refus(self):
        cas = {
            "version hors série": ("trytond", "8.2.1"),
            "sao hors série": ("sao", {"version": "8.2.0", "sha256": SHA}),
            "somme courte": ("sao", {"version": "8.0.3", "sha256": "abc"}),
            "module douteux": ("modules", ["party", "-x"]),
            "node": ("node", "24.1"),
            "python": ("python", "3"),
        }
        for nom, (cle, valeur) in cas.items():
            with self.subTest(nom):
                data = copy.deepcopy(donnees())
                data["series"]["8.0"][cle] = valeur
                with self.assertRaises(lib_tryton.PinError):
                    lib_tryton.parse_pin(data)

    def test_serie_inconnue(self):
        with self.assertRaises(lib_tryton.PinError):
            lib_tryton.parse_pin(donnees(), "7.0")

    def test_fichier_illisible(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "conf"))
            Path(d, lib_tryton.PIN_JSON).write_text("{")
            with self.assertRaises(lib_tryton.PinError):
                lib_tryton.read_pin(d)

    def test_requirements(self):
        req = lib_tryton.requirements(lib_tryton.parse_pin(donnees()))
        self.assertEqual(
            req,
            [
                "trytond[postgresql]==8.0.7",
                "proteus==8.0.*",
                "trytond_party==8.0.*",
                "trytond_account_invoice==8.0.*",
            ],
        )

    def test_une_serie_de_plus_est_une_entree(self):
        data = donnees()
        data["series"]["8.2"] = dict(
            data["series"]["8.0"],
            trytond="8.2.1",
            sao={"version": "8.2.0", "sha256": SHA},
        )
        self.assertEqual(lib_tryton.parse_pin(data, "8.2")["trytond"], "8.2.1")


class TestSysteme(unittest.TestCase):
    def test_matrice(self):
        cas = [
            ("debian", "13", "x86_64", True),
            ("debian", "12", "x86_64", False),
            ("debian", "14", "x86_64", False),
            ("debian", "", "x86_64", False),
            ("ubuntu", "24.04", "x86_64", True),
            ("ubuntu", "26.04", "amd64", True),
            ("ubuntu", "22.04", "x86_64", False),
            ("fedora", "43", "x86_64", False),
            ("debian", "13", "aarch64", False),
        ]
        for os_id, version, machine, attendu in cas:
            with self.subTest(os_id=os_id, version=version, machine=machine):
                ok, raison = lib_tryton.system_support(os_id, version, machine)
                self.assertEqual(ok, attendu)
                if not ok:
                    self.assertTrue(lib_tryton.refusal_text(raison))

    def test_le_refus_nomme_le_systeme(self):
        _ok, raison = lib_tryton.system_support("ubuntu", "22.04", "x86_64")
        self.assertIn("ubuntu 22.04", lib_tryton.refusal_text(raison))
        _ok, raison = lib_tryton.system_support("debian", "13", "aarch64")
        self.assertIn("aarch64", lib_tryton.refusal_text(raison))

    def test_os_release(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "os-release")
            p.write_text('NAME="Ubuntu"\nID=ubuntu\nVERSION_ID="24.04"\n')
            self.assertEqual(
                lib_tryton.read_os_release(str(p)), ("ubuntu", "24.04")
            )
        self.assertEqual(lib_tryton.read_os_release("/nulle/part"), ("", ""))


class TestRendus(unittest.TestCase):
    def test_passfile_une_ligne(self):
        self.assertEqual(lib_tryton.render_passfile("Abc123"), "Abc123\n")
        self.assertTrue(lib_tryton.passfile_ok("Abc123\n"))
        for mauvais in ("", "a\nb", "a\r", "\n"):
            with self.subTest(mauvais=mauvais):
                with self.assertRaises(ValueError):
                    lib_tryton.render_passfile(mauvais)
        self.assertFalse(lib_tryton.passfile_ok("a\nb\n"))
        self.assertFalse(lib_tryton.passfile_ok(""))

    def test_configuration(self):
        text = lib_tryton.render_trytond_conf(
            "tryton_x", "Pw12", 8001, "/s/sao", "/s/data", "fr"
        )
        self.assertIn("uri = postgresql://tryton_x:Pw12@127.0.0.1:5432/", text)
        self.assertIn("listen = 127.0.0.1:8001", text)
        self.assertIn("root = /s/sao", text)
        self.assertIn("language = fr", text)
        with self.assertRaises(ValueError):
            lib_tryton.render_trytond_conf(
                "tryton_x", "p@ss", 8001, "/s", "/d", "fr"
            )

    def test_unite(self):
        text = units.render_user_unit(
            "demo", "/h/venv", "/h/trytond.conf", "/h/trytond.log"
        )
        self.assertIn("ExecStart=/h/venv/bin/trytond -c /h/trytond.conf", text)
        self.assertIn("Restart=on-failure", text)
        self.assertIn("StandardOutput=append:/h/trytond.log", text)
        self.assertIn("WantedBy=default.target", text)
        self.assertEqual(
            units.unit_name("demo"), "erplibre-tryton-demo.service"
        )
        with self.assertRaises(ValueError):
            units.render_user_unit("demo", "/h a/venv", "/c", "/l")

    def test_noms(self):
        self.assertTrue(lib_tryton.valid_instance_name("tryton"))
        self.assertFalse(lib_tryton.valid_instance_name("Tryton"))
        self.assertFalse(lib_tryton.valid_instance_name("a" * 26))

    def test_fichier_du_depot_est_du_json_propre(self):
        texte = Path(RACINE, lib_tryton.PIN_JSON).read_text()
        self.assertEqual(texte, json.dumps(json.loads(texte), indent=4) + "\n")


if __name__ == "__main__":
    unittest.main()
