#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Trouver les installations Tryton : la sonde tourne pour de vrai.

detect_probe.sh parcourt un arbre temporaire où vivent un venv à trytond,
un trytond.conf lisible et un autre fermé. Ce qui se garde :
- le venv rend sa version de trytond, le trytond.conf son adresse
  d'écoute, son dossier de données et l'hôte de la base ;
- le mot de passe et le compte de l'URI ne sortent jamais de la sonde ;
- un trytond.conf fermé est dit illisible, sans plus ;
- en local, chaque trouvaille se compare au registre : celle d'une
  instance inscrite la nomme, les autres sont hors du registre ;
- le rapport est écrit sous private/tryton/inventory/ en 0600 ;
- un hôte SSH injoignable est dit tel, son rapport est écrit quand même,
  il n'est pas comparé au registre et main rend 1.
"""

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from tryton_ops_bench import MDP_BASE, Banc  # noqa: E402

from script.tryton import detect  # noqa: E402


class Sonder(Banc):
    def setUp(self):
        super().setUp()
        self.arbre = self.tmp / "arbre"
        site = self.arbre / "srv" / "venv" / "lib" / "python3.14"
        site = site / "site-packages" / "trytond"
        site.mkdir(parents=True)
        (site / "__init__.py").write_text('__version__ = "8.0.15"\n')
        (self.arbre / "srv" / "venv" / "pyvenv.cfg").write_text("home = x\n")
        autre = self.arbre / "srv" / "trytond.conf"
        autre.write_text(
            "[database]\n"
            f"uri = postgresql://compte_invente:{MDP_BASE}@198.51.100.73:5432/\n"
            "path = /srv/donnees\n"
            "[web]\n"
            "listen = 0.0.0.0:8001\n"
        )
        ferme = self.arbre / "ferme" / "trytond.conf"
        ferme.parent.mkdir()
        ferme.write_text("x")
        ferme.chmod(0o000)
        self.addCleanup(ferme.chmod, 0o600)
        self.ferme = ferme

    def sonde(self, *racines):
        argv = ["sh", "-s", "--", "9", *[str(r) for r in racines]]
        return detect.run_probe(argv)

    def detecter(self, *racines):
        argv = ["--local"]
        for r in racines:
            argv += ["--root", str(r)]
        return self.sortie_de(detect.main, argv, root=str(self.racine))


class TestSonde(Sonder):
    def test_the_venv_and_the_conf_are_found_without_the_password(self):
        code, sortie = self.sonde(self.arbre)
        self.assertEqual(code, 0, sortie)
        self.assertNotIn(MDP_BASE, sortie)
        self.assertNotIn("compte_invente", sortie)
        rapport = detect.parse_probe(sortie)
        self.assertEqual(rapport["status"], "yes")
        par_chemin = {i["path"]: i for i in rapport["installs"]}
        venv = par_chemin[str(self.arbre / "srv" / "venv")]
        self.assertEqual((venv["kind"], venv["version"]), ("venv", "8.0.15"))
        conf = par_chemin[str(self.arbre / "srv" / "trytond.conf")]
        self.assertEqual(conf["kind"], "conf")
        self.assertEqual(conf["listen"], "0.0.0.0:8001")
        self.assertEqual(conf["data"], "/srv/donnees")
        self.assertEqual(conf["db_host"], "198.51.100.73:5432")

    @unittest.skipIf(os.geteuid() == 0, "root lit un fichier 0000")
    def test_a_closed_conf_is_unreadable(self):
        _code, sortie = self.sonde(self.arbre)
        rapport = detect.parse_probe(sortie)
        par_chemin = {i["path"]: i for i in rapport["installs"]}
        self.assertEqual(par_chemin[str(self.ferme)]["kind"], "unreadable")

    def test_an_empty_tree_finds_nothing(self):
        vide = self.tmp / "vide"
        vide.mkdir()
        _code, sortie = self.sonde(vide)
        self.assertEqual(detect.parse_probe(sortie)["status"], "no")


class TestRegistre(Sonder):
    def test_registered_installs_are_named_the_others_are_outside(self):
        self.entree["venv"] = str(self.arbre / "srv" / "venv")
        self.ecrire_registre({"demo": self.entree})
        code, sortie = self.detecter(self.arbre)
        self.assertEqual(code, 0, sortie)
        rapport_chemin = self.racine / "private/tryton/inventory/local.json"
        self.assertEqual(os.stat(rapport_chemin).st_mode & 0o777, 0o600)
        rapport = json.loads(rapport_chemin.read_text())["report"]
        par_chemin = {i["path"]: i for i in rapport["installs"]}
        self.assertEqual(
            par_chemin[str(self.arbre / "srv" / "venv")]["instance"], "demo"
        )
        self.assertEqual(
            par_chemin[str(self.arbre / "srv" / "trytond.conf")]["instance"],
            "",
        )
        self.assertNotIn(MDP_BASE, rapport_chemin.read_text())

    def test_an_unreachable_host_is_reported_and_fails(self):
        sonde = (
            255,
            "ssh: connect to host hote-invente port 22: Connection refused",
        )
        with mock.patch.object(
            detect, "remote_argv", return_value=["ssh", "hote-invente"]
        ):
            code, sortie = self.sortie_de(
                detect.main,
                ["--ssh", "hote-invente"],
                root=str(self.racine),
                probe=lambda argv: sonde,
            )
        self.assertEqual(code, 1)
        self.assertIn(detect.t(detect._STATE_LABELS["net"]), sortie)
        self.assertNotIn(detect.t("not in the registry"), sortie)
        self.assertNotIn(detect.t("registered: %s") % "", sortie)
        chemin = self.racine / "private/tryton/inventory/hote-invente.json"
        self.assertEqual(os.stat(chemin).st_mode & 0o777, 0o600)
        rapport = json.loads(chemin.read_text())
        self.assertEqual((rapport["state"], rapport["report"]), ("net", None))

    def test_no_target_is_refused(self):
        code, _s = self.sortie_de(detect.main, [], root=str(self.racine))
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
