#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""pin.py de Tryton, sur un réseau simulé.

Ce qui se garde :
- la plus haute version d'une série se lit sans confondre 8.0.9 et 8.0.10,
  ni prendre une autre série ou une préversion ;
- update ne touche au fichier qu'avec --apply, et écrit une somme
  calculée sur l'archive de sao ;
- un module sans version dans la série, ou un réseau muet, refusent.
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.tryton import lib_tryton, pin  # noqa: E402

SHA = "a" * 64


class FauxReseau:
    def __init__(self, trytond, sao, sans=()):
        self.trytond = trytond
        self.sao = sao
        self.sans = set(sans)
        self.telecharges = []

    def releases(self, name):
        if name in self.sans:
            return ["8.2.0"]
        if name == "trytond":
            return ["7.0.1", "8.0.9", self.trytond, "8.0.99rc1", "8.2.4"]
        return ["8.0.0", "8.0.3"]

    def listing(self, series):
        return (
            '<a href="tryton-sao-8.0.9.tgz">x</a>'
            f'<a href="tryton-sao-{self.sao}.tgz">x</a>'
            f'<a href="tryton-sao-{self.sao}.tgz.sig">x</a>'
            '<a href="tryton-sao-8.2.0.tgz">x</a>'
        )

    def sha256(self, url):
        self.telecharges.append(url)
        return SHA


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.makedirs(os.path.join(self.tmp.name, "conf"))
        self.json = Path(self.tmp.name, lib_tryton.PIN_JSON)
        shutil.copy(Path(RACINE, lib_tryton.PIN_JSON), self.json)
        self.actuel = lib_tryton.read_pin(self.tmp.name)

    def lancer(self, net, *argv):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = pin.main(list(argv), root=self.tmp.name, net=net)
        return code, sortie.getvalue()


class TestPin(Base):
    def test_derniere_version(self):
        self.assertEqual(
            pin.latest_in_series(["8.0.9", "8.0.10", "8.2.1"], "8.0"), "8.0.10"
        )
        self.assertIsNone(pin.latest_in_series(["8.2.1"], "8.0"))
        self.assertEqual(
            pin.sao_versions(
                FauxReseau("8.0.10", "8.0.12").listing("8.0"), "8.0"
            ),
            ["8.0.9", "8.0.12"],
        )

    def test_update_montre_sans_ecrire(self):
        avant = self.json.read_text()
        code, texte = self.lancer(FauxReseau("8.0.50", "8.0.40"), "update")
        self.assertEqual(code, pin.PENDING)
        self.assertIn("8.0.50", texte)
        self.assertEqual(self.json.read_text(), avant)

    def test_update_apply(self):
        net = FauxReseau("8.0.50", "8.0.40")
        code, _texte = self.lancer(net, "update", "--apply")
        self.assertEqual(code, 0)
        nouveau = lib_tryton.read_pin(self.tmp.name)
        self.assertEqual(nouveau["trytond"], "8.0.50")
        self.assertEqual(nouveau["sao_version"], "8.0.40")
        self.assertEqual(nouveau["sao_sha256"], SHA)
        self.assertEqual(net.telecharges, [nouveau["sao_url"]])
        self.assertEqual(nouveau["uv_sha256"], self.actuel["uv_sha256"])

    def test_deja_epingle(self):
        net = FauxReseau(self.actuel["trytond"], self.actuel["sao_version"])
        code, _texte = self.lancer(net, "update", "--apply")
        self.assertEqual(code, 0)
        self.assertEqual(net.telecharges, [])

    def test_module_hors_serie(self):
        net = FauxReseau("8.0.50", "8.0.40", sans=["trytond_sale"])
        code, texte = self.lancer(net, "update", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("trytond_sale", texte)

    def test_reseau_muet(self):
        class Muet(FauxReseau):
            def releases(self, name):
                return None

        code, _texte = self.lancer(Muet("", ""), "update")
        self.assertEqual(code, 1)

    def test_show(self):
        code, texte = self.lancer(FauxReseau("8.0.50", "8.0.40"), "show")
        self.assertEqual(code, 0)
        self.assertIn("8.0.50", texte)

    def test_versions_retirees_ecartees(self):
        donnees = {
            "releases": {
                "8.0.14": [{"yanked": False}],
                "8.0.15": [{"yanked": True}, {"yanked": True}],
                "8.0.16": [],
                "8.0.17": [{"yanked": True}, {"yanked": False}],
            }
        }
        reseau = pin.Network()
        with mock.patch.object(
            reseau, "_get", return_value=json.dumps(donnees).encode()
        ):
            versions = reseau.releases("trytond")
        self.assertEqual(versions, ["8.0.14", "8.0.17"])
        self.assertEqual(pin.latest_in_series(["8.0.14"], "8.0"), "8.0.14")

    def test_epinglage_illisible(self):
        self.json.write_text(json.dumps({"series": {}}))
        code, _texte = self.lancer(FauxReseau("8.0.1", "8.0.1"), "show")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
