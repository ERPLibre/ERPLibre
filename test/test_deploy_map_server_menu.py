#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Entrée « serveur de cartes » du menu Deploy : libellé, dispatch, commande."""

import contextlib
import io
import shlex
import unittest
from unittest import mock

from script.todo import todo as todo_module
from script.todo import todo_i18n

SOURCE = open("script/todo/todo.py", encoding="utf-8").read()
LABEL = "Deploy - Install map server (tiles, OSRM)"


def run_handler(reponses):
    """Exécute _deploy_map_server avec ces réponses ; rend (commande, sortie)."""
    obj = todo_module.TODO.__new__(todo_module.TODO)
    obj.execute = mock.Mock()
    sortie = io.StringIO()
    with mock.patch("builtins.input", side_effect=list(reponses)):
        with contextlib.redirect_stdout(sortie):
            obj._deploy_map_server()
    appels = obj.execute.exec_command_live.call_args_list
    commande = appels[0].args[0] if appels else None
    return commande, sortie.getvalue()


class TestMapServerMenu(unittest.TestCase):
    def test_label_in_both_languages(self):
        entree = todo_i18n.TRANSLATIONS[LABEL]
        self.assertEqual(
            "🗺️ Déployer - Installer le serveur de cartes (tuiles, OSRM)",
            entree["fr"],
        )
        self.assertEqual("🗺️ Deploy - Install map server (tiles, OSRM)", entree["en"])

    def test_entry_sits_after_call_infra_and_dispatches(self):
        self.assertLess(
            SOURCE.index('"Deploy - Call infrastructure"'),
            SOURCE.index(f'"{LABEL}"'),
        )
        self.assertIn(
            'elif status == "9":\n                self._deploy_map_server()',
            SOURCE,
        )

    def test_command_with_cert_and_osrm(self):
        commande, _ = run_handler(
            [
                "https://download.example.org/zone-latest.osm.pbf",
                "",  # nom par défaut
                "https://cartes.example.org:8443",
                "",  # port par défaut
                "/etc/ssl/c.crt",
                "/etc/ssl/c.key",
                "y",
                "",  # profils par défaut
            ]
        )
        mots = shlex.split(commande)
        self.assertEqual(["sudo"], mots[:1])
        self.assertEqual("bash", mots[-2])
        self.assertTrue(mots[-1].endswith("install_map_server.sh"))
        env = dict(m.split("=", 1) for m in mots[1:-2])
        self.assertEqual(
            {
                "MAP_PBF_URL": "https://download.example.org/zone-latest.osm.pbf",
                "MAP_NAME": "region",
                "MAP_BASE_URL": "https://cartes.example.org:8443",
                "MAP_PORT": "8443",
                "MAP_CERT_FILE": "/etc/ssl/c.crt",
                "MAP_KEY_FILE": "/etc/ssl/c.key",
                "MAP_WITH_OSRM": "1",
                "OSRM_PROFILES": "car bicycle foot",
            },
            env,
        )

    def test_behind_proxy_without_osrm(self):
        commande, _ = run_handler(
            [
                "https://download.example.org/zone-latest.osm.pbf",
                "zone",
                "https://example.org/cartes",
                "9000",
                "",  # pas de certificat : mandataire TLS en amont
                "n",
            ]
        )
        env = dict(m.split("=", 1) for m in shlex.split(commande)[1:-2])
        self.assertEqual("1", env["MAP_BEHIND_PROXY"])
        self.assertEqual("zone", env["MAP_NAME"])
        self.assertEqual("9000", env["MAP_PORT"])
        self.assertEqual("0", env["MAP_WITH_OSRM"])
        self.assertNotIn("MAP_CERT_FILE", env)
        self.assertNotIn("OSRM_PROFILES", env)

    def test_osrm_profiles_typed_are_kept(self):
        commande, _ = run_handler(
            [
                "https://download.example.org/zone-latest.osm.pbf",
                "",
                "https://cartes.example.org:8443",
                "",
                "/etc/ssl/c.crt",
                "/etc/ssl/c.key",
                "y",
                "  car   foot ",
            ]
        )
        env = dict(m.split("=", 1) for m in shlex.split(commande)[1:-2])
        self.assertEqual("car foot", env["OSRM_PROFILES"])

    def test_profiles_label_in_both_languages(self):
        entree = todo_i18n.TRANSLATIONS[
            "OSRM profiles among car, bicycle, foot (default: car bicycle foot): "
        ]
        self.assertEqual(
            "Profils OSRM parmi car, bicycle, foot (défaut : car bicycle foot) : ",
            entree["fr"],
        )

    def test_missing_url_runs_nothing(self):
        commande, _ = run_handler([""])
        self.assertIsNone(commande)


if __name__ == "__main__":
    unittest.main()
