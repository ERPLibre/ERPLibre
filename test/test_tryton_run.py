#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""run.py de Tryton : l'unité systemd --user et la page de sao, simulées.

Ce qui se garde :
- start passe par systemctl --user et attend que la page de sao réponde ;
  une unité qui tourne sans page est dite, avec le chemin des journaux ;
- restart remplace le processus même quand la page répond déjà, puis
  attend la page comme start ;
- status distingue « arrêtée », « démarrée sans page » et « sert » ;
- une instance inconnue ou un registre illisible sont refusés ;
- XDG_RUNTIME_DIR est fourni à systemctl quand la session n'en a pas.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.tryton import lib_tryton, run  # noqa: E402

PAGE = '<script src="dist/tryton-sao.js"></script>'


class FauxSysteme:
    def __init__(self):
        self.actif = False
        self.page = ""
        self.echec_start = False
        self.appels = []
        # Processus principal de l'unité : chaque (re)démarrage en pose un
        # nouveau.
        self.pid = 0

    def call(self, argv):
        self.appels.append(list(argv))
        if "is-active" in argv:
            return (0, "") if self.actif else (3, "")
        if "start" in argv or "restart" in argv:
            if self.echec_start:
                return 1, "Unit not found."
            if "restart" in argv or not self.actif:
                self.pid += 1
            self.actif = True
            self.page = PAGE
        if "stop" in argv:
            self.actif = False
            self.page = ""
        return 0, ""

    def http_get(self, url):
        return self.page


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.racine = self.tmp.name
        self.log = os.path.join(self.racine, "trytond.log")
        registre = Path(self.racine, lib_tryton.REGISTRY)
        registre.parent.mkdir(parents=True)
        registre.write_text(
            json.dumps(
                {
                    "instances": {
                        "demo": {
                            "mode": "dev",
                            "unit": "erplibre-tryton-demo.service",
                            "url": "http://127.0.0.1:8000",
                            "log": self.log,
                            "version": "8.0.15",
                        }
                    }
                }
            )
        )
        self.systeme = FauxSysteme()
        p = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/run/user/1"})
        p.start()
        self.addCleanup(p.stop)

    def lancer(self, *argv):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = run.main(
                list(argv),
                root=self.racine,
                system=self.systeme,
                sleep=lambda _s: None,
            )
        return code, sortie.getvalue()


class TestRun(Base):
    def test_start_puis_status_puis_stop(self):
        code, texte = self.lancer("start", "--instance", "demo")
        self.assertEqual(code, 0, texte)
        self.assertIn(
            ["systemctl", "--user", "start", "erplibre-tryton-demo.service"],
            self.systeme.appels,
        )
        self.assertIn("8.0.15", texte)
        code, texte = self.lancer("status")
        self.assertIn("http://127.0.0.1:8000", texte)
        code, texte = self.lancer("stop", "--instance", "demo")
        self.assertEqual(code, 0)
        self.assertFalse(self.systeme.actif)

    def test_deja_lancee(self):
        self.systeme.actif, self.systeme.page = True, PAGE
        code, _texte = self.lancer("start", "--instance", "demo")
        self.assertEqual(code, 0)
        self.assertFalse(any("start" in a for a in self.systeme.appels))

    def test_restart_remplace_un_serveur_qui_repond(self):
        self.systeme.actif, self.systeme.page = True, PAGE
        self.systeme.pid = 41
        code, texte = self.lancer("restart", "--instance", "demo")
        self.assertEqual(code, 0, texte)
        self.assertIn(
            ["systemctl", "--user", "restart", "erplibre-tryton-demo.service"],
            self.systeme.appels,
        )
        self.assertEqual(self.systeme.pid, 42)
        self.assertNotIn(run.t("Already running: %s") % "", texte)
        self.assertIn("8.0.15", texte)

    def test_restart_d_une_unite_arretee(self):
        code, _texte = self.lancer("restart", "--instance", "demo")
        self.assertEqual(code, 0)
        self.assertTrue(self.systeme.actif)

    def test_restart_sans_page(self):
        self.systeme.call = self._unite_muette(self.systeme.call)
        code, texte = self.lancer("restart", "--instance", "demo")
        self.assertEqual(code, 1)
        self.assertIn("logs --instance demo", texte)

    def test_restart_en_echec(self):
        self.systeme.echec_start = True
        code, texte = self.lancer("restart", "--instance", "demo")
        self.assertEqual(code, 1)
        self.assertIn("Unit not found.", texte)

    def test_unite_sans_page(self):
        self.systeme.call = self._unite_muette(self.systeme.call)
        code, texte = self.lancer("start", "--instance", "demo")
        self.assertEqual(code, 1)
        self.assertIn("logs --instance demo", texte)
        _code, texte = self.lancer("status", "--instance", "demo")
        self.assertIn(run.t(run.STATE_LABELS["starting"]), texte)

    def _unite_muette(self, appel):
        def muette(argv):
            code, out = appel(argv)
            self.systeme.page = ""
            return code, out

        return muette

    def test_echec_de_l_unite(self):
        self.systeme.echec_start = True
        code, texte = self.lancer("start", "--instance", "demo")
        self.assertEqual(code, 1)
        self.assertIn("Unit not found.", texte)

    def test_logs(self):
        Path(self.log).write_text("a\nb\nc\n")
        code, texte = self.lancer("logs", "--instance", "demo", "--lines", "2")
        self.assertEqual(code, 0)
        self.assertIn("b\nc", texte)
        self.assertNotIn("a\n", texte.split("<==", 1)[1])

    def test_instance_inconnue(self):
        code, _texte = self.lancer("start", "--instance", "autre")
        self.assertEqual(code, 2)

    def test_registre_illisible(self):
        Path(self.racine, lib_tryton.REGISTRY).write_text("{")
        code, _texte = self.lancer("status")
        self.assertEqual(code, 2)

    def test_runtime_dir_absent(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            argv = run.systemctl("start", "u")
        self.assertEqual(argv[0], "env")
        self.assertTrue(argv[1].startswith("XDG_RUNTIME_DIR=/run/user/"))
        self.assertEqual(argv[2:], ["systemctl", "--user", "start", "u"])


if __name__ == "__main__":
    unittest.main()
