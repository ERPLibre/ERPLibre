#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""run.py d'ERPNext : l'unité systemd --user et le ping de frappe, simulés.

Ce qui se garde :
- start passe par systemctl --user et attend que le ping réponde ; une
  unité qui tourne sans réponse est dite, avec la commande des journaux ;
- restart remplace les processus même quand le site répond déjà ;
- status distingue « arrêtée », « démarrée sans réponse » et « sert » ;
- une instance inconnue ou un registre illisible sont refusés.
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

from script.erpnext import lib_erpnext, run  # noqa: E402

PONG = '{"message":"pong"}'


class FauxSysteme:
    def __init__(self):
        self.actif = False
        self.repond = True
        self.echec_start = False
        self.appels = []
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
        if "stop" in argv:
            self.actif = False
        return 0, ""

    def http_get(self, url):
        self.url = url
        return PONG if self.actif and self.repond else ""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.racine = Path(self.tmp.name)
        registre = self.racine / lib_erpnext.REGISTRY
        registre.parent.mkdir(parents=True)
        self.log = self.racine / "bench.log"
        registre.write_text(
            json.dumps(
                {
                    "instances": {
                        "demo": {
                            "mode": "dev",
                            "unit": "erplibre-erpnext-demo.service",
                            "url": "http://127.0.0.1:8000",
                            "log": str(self.log),
                            "version": "v16.64.0",
                        }
                    }
                }
            )
        )
        self.systeme = FauxSysteme()
        patch = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/run/x"})
        patch.start()
        self.addCleanup(patch.stop)

    def lancer(self, *argv):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = run.main(
                list(argv),
                root=str(self.racine),
                system=self.systeme,
                sleep=lambda s: None,
            )
        self.texte = sortie.getvalue()
        return code


class TestRun(Base):
    def test_start_attend_le_ping(self):
        self.assertEqual(self.lancer("start", "--instance", "demo"), 0)
        self.assertIn(
            ["systemctl", "--user", "start", "erplibre-erpnext-demo.service"],
            self.systeme.appels,
        )
        self.assertTrue(self.systeme.url.endswith("/api/method/ping"))
        self.assertIn("v16.64.0", self.texte)

    def test_start_laisse_un_serveur_qui_repond(self):
        self.systeme.actif = True
        self.assertEqual(self.lancer("start", "--instance", "demo"), 0)
        self.assertEqual(self.systeme.pid, 0)

    def test_restart_remplace_toujours(self):
        self.systeme.actif = True
        self.assertEqual(self.lancer("restart", "--instance", "demo"), 0)
        self.assertEqual(self.systeme.pid, 1)

    def test_unite_sans_reponse(self):
        self.systeme.repond = False
        self.assertEqual(self.lancer("start", "--instance", "demo"), 1)
        self.assertIn("run.py logs --instance demo", self.texte)

    def test_echec_de_l_unite(self):
        self.systeme.echec_start = True
        self.assertEqual(self.lancer("start", "--instance", "demo"), 1)
        self.assertIn("Unit not found.", self.texte)

    def test_status(self):
        self.lancer("status")
        self.assertIn(run.t(run.STATE_LABELS["stopped"]), self.texte)
        self.systeme.actif = True
        self.systeme.repond = False
        self.lancer("status", "--instance", "demo")
        self.assertIn(run.t(run.STATE_LABELS["starting"]), self.texte)
        self.systeme.repond = True
        self.lancer("status")
        self.assertIn("http://127.0.0.1:8000", self.texte)

    def test_stop(self):
        self.systeme.actif = True
        self.assertEqual(self.lancer("stop", "--instance", "demo"), 0)
        self.assertFalse(self.systeme.actif)

    def test_logs(self):
        self.assertEqual(self.lancer("logs", "--instance", "demo"), 0)
        self.log.write_text("ligne 1\nligne 2\n")
        self.lancer("logs", "--instance", "demo", "--lines", "1")
        self.assertIn("ligne 2", self.texte)
        self.assertNotIn("ligne 1", self.texte)

    def test_refus(self):
        self.assertEqual(self.lancer("start", "--instance", "autre"), 2)
        (self.racine / lib_erpnext.REGISTRY).write_text("{")
        self.assertEqual(self.lancer("status"), 2)

    def test_xdg_runtime_dir_fourni(self):
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}):
            argv = run.systemctl("start", "u")
        self.assertEqual(argv[0], "env")
        self.assertTrue(argv[1].startswith("XDG_RUNTIME_DIR=/run/user/"))


if __name__ == "__main__":
    unittest.main()
