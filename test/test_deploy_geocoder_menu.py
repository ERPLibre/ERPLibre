#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Entrée « géocodeur » du menu Deploy : libellé, dispatch, commande.

Les fichiers du serveur de cartes (extrait et site nginx) sont posés dans un
dossier temporaire, vers lequel pointent MAP_DATA_ROOT et MAP_NGINX_CONF.
"""

import contextlib
import io
import os
import shlex
import tempfile
import unittest
from unittest import mock

from script.todo import geocoder_menu, todo_i18n
from script.todo import todo as todo_module

SOURCE = open("script/todo/todo.py", encoding="utf-8").read()
LABEL = "Deploy - Install geocoder (Nominatim)"
LABEL_CARTE = "Deploy - Install map server (tiles, OSRM)"

CONF_AVEC_TLS = (
    "server {\n"
    "    listen 8443 ssl;\n"
    "    ssl_certificate /etc/ssl/geo.crt;\n"
    "    ssl_certificate_key /etc/ssl/geo.key;\n"
    "    }\n"
)
CONF_SANS_TLS = "server {\n    listen 8443;\n    }\n"


def poser_carte(dossier):
    """Pose l'extrait « region » et un site nginx avec certificat."""
    racine = os.path.join(dossier, "map")
    os.makedirs(os.path.join(racine, "region"))
    with open(os.path.join(racine, "region", "region.osm.pbf"), "wb") as f:
        f.write(b"pbf")
    with open(os.path.join(dossier, "erplibre-map.conf"), "w") as f:
        f.write(CONF_AVEC_TLS)


def run_handler(reponses, secret=None, carte=None):
    """Exécute _deploy_geocoder avec ces réponses.

    Rend (commande, sortie, secret vu) : le secret vu est la valeur de
    GEO_SECRET dans os.environ au moment de l'exécution de la commande.
    """
    vu = {}

    def executer(cmd, **kwargs):
        vu["GEO_SECRET"] = os.environ.get("GEO_SECRET")
        return 0

    obj = todo_module.TODO.__new__(todo_module.TODO)
    obj.execute = mock.Mock()
    obj.execute.exec_command_live.side_effect = executer
    sortie = io.StringIO()
    with tempfile.TemporaryDirectory() as dossier:
        if carte:
            poser_carte(dossier)
        with (
            mock.patch.object(
                geocoder_menu, "MAP_DATA_ROOT", os.path.join(dossier, "map")
            ),
            mock.patch.object(
                geocoder_menu,
                "MAP_NGINX_CONF",
                os.path.join(dossier, "erplibre-map.conf"),
            ),
            mock.patch("builtins.input", side_effect=list(reponses)),
            mock.patch("getpass.getpass", return_value=secret or ""),
            contextlib.redirect_stdout(sortie),
        ):
            obj._deploy_geocoder()
    appels = obj.execute.exec_command_live.call_args_list
    commande = appels[0].args[0] if appels else None
    return commande, sortie.getvalue(), vu.get("GEO_SECRET")


def variables(commande):
    """Les affectations GEO_*=… de la commande, en dictionnaire."""
    mots = shlex.split(commande)
    return dict(m.split("=", 1) for m in mots[1:-2] if not m.startswith("--"))


class TestGeocoderMenu(unittest.TestCase):
    def test_label_in_both_languages(self):
        entree = todo_i18n.TRANSLATIONS[LABEL]
        self.assertEqual(
            "📍 Déployer - Installer le géocodeur (Nominatim)", entree["fr"]
        )
        self.assertEqual("📍 Deploy - Install geocoder (Nominatim)", entree["en"])

    def test_entry_follows_map_server_and_dispatches(self):
        self.assertLess(SOURCE.index(f'"{LABEL_CARTE}"'), SOURCE.index(f'"{LABEL}"'))
        self.assertIn(
            'elif status == "10":\n                self._deploy_geocoder()',
            SOURCE,
        )

    def test_reuses_map_extract_and_certificate(self):
        commande, _, _ = run_handler(
            [
                "",  # nom par défaut
                "",  # l'extrait du serveur de cartes
                "https://geo.example.org:8444",
                "",  # port par défaut
                "",  # reprendre le certificat de la carte
                "",  # mode open
            ],
            carte=True,
        )
        mots = shlex.split(commande)
        self.assertEqual("sudo", mots[0])
        self.assertEqual("bash", mots[-2])
        self.assertTrue(mots[-1].endswith("install_geocoder.sh"))
        self.assertNotIn("--preserve-env=GEO_SECRET", mots)
        self.assertEqual(
            {
                "GEO_NAME": "region",
                "GEO_BASE_URL": "https://geo.example.org:8444",
                "GEO_PORT": "8444",
                "GEO_CERT_FILE": "/etc/ssl/geo.crt",
                "GEO_KEY_FILE": "/etc/ssl/geo.key",
                "GEO_ACCESS": "open",
            },
            variables(commande),
        )

    def test_typed_secret_never_in_the_command(self):
        avant = os.environ.pop("GEO_SECRET", None)
        try:
            commande, sortie, vu = run_handler(
                [
                    "",
                    "https://download.example.org/zone-latest.osm.pbf",
                    "https://geo.example.org:8444",
                    "",
                    "/etc/ssl/c.crt",
                    "/etc/ssl/c.key",
                    "secret",
                ],
                secret="E" * 43,
            )
            self.assertIn("--preserve-env=GEO_SECRET", shlex.split(commande))
            self.assertNotIn("E" * 43, commande)
            self.assertNotIn("E" * 43, sortie)
            self.assertEqual("E" * 43, vu)
            self.assertNotIn("GEO_SECRET", os.environ)
            self.assertEqual("secret", variables(commande)["GEO_ACCESS"])
            self.assertIn("sudo cat /etc/erplibre-geocoder/secret", sortie)
        finally:
            if avant is not None:
                os.environ["GEO_SECRET"] = avant

    def test_blank_secret_keeps_or_generates(self):
        commande, sortie, _ = run_handler(
            [
                "",
                "https://download.example.org/zone-latest.osm.pbf",
                "https://geo.example.org:8444",
                "",
                "/etc/ssl/c.crt",
                "/etc/ssl/c.key",
                "secret",
            ],
        )
        self.assertNotIn("--preserve-env=GEO_SECRET", shlex.split(commande))
        self.assertNotIn("GEO_SECRET", variables(commande))
        self.assertIn("sudo cat /etc/erplibre-geocoder/secret", sortie)

    def test_allowlist_behind_proxy(self):
        commande, _, _ = run_handler(
            [
                "zone",
                "https://download.example.org/zone-latest.osm.pbf",
                "https://example.org/geo",
                "9444",
                "",  # pas de certificat : mandataire TLS en amont
                "",  # adresse du mandataire par défaut
                "allowlist",
                "192.0.2.0/24 2001:db8::/32",
            ]
        )
        env = variables(commande)
        self.assertEqual("1", env["GEO_BEHIND_PROXY"])
        self.assertEqual("127.0.0.1", env["GEO_PROXY_FROM"])
        self.assertEqual("allowlist", env["GEO_ACCESS"])
        self.assertEqual("192.0.2.0/24 2001:db8::/32", env["GEO_ALLOW"])
        self.assertEqual(
            "https://download.example.org/zone-latest.osm.pbf", env["GEO_PBF_URL"]
        )
        self.assertNotIn("GEO_CERT_FILE", env)

    def test_missing_extract_runs_nothing(self):
        commande, sortie, _ = run_handler(["", ""])
        self.assertIsNone(commande)
        self.assertIn(todo_i18n.t("An extract URL is required."), sortie)

    def test_unknown_mode_runs_nothing(self):
        commande, sortie, _ = run_handler(
            [
                "",
                "",
                "https://geo.example.org:8444",
                "",
                "",
                "ferme",
            ],
            carte=True,
        )
        self.assertIsNone(commande)
        self.assertIn("ferme", sortie)

    def test_allowlist_without_addresses_runs_nothing(self):
        commande, sortie, _ = run_handler(
            ["", "", "https://geo.example.org:8444", "", "", "allowlist", ""],
            carte=True,
        )
        self.assertIsNone(commande)
        self.assertIn(todo_i18n.t("An address list is required."), sortie)

    def test_map_server_tls_paths(self):
        with tempfile.TemporaryDirectory() as dossier:
            conf = os.path.join(dossier, "erplibre-map.conf")
            with open(conf, "w") as f:
                f.write(CONF_AVEC_TLS)
            self.assertEqual(
                ("/etc/ssl/geo.crt", "/etc/ssl/geo.key"),
                geocoder_menu.map_server_tls_paths(conf),
            )
            with open(conf, "w") as f:
                f.write(CONF_SANS_TLS)
            self.assertIsNone(geocoder_menu.map_server_tls_paths(conf))
            self.assertIsNone(
                geocoder_menu.map_server_tls_paths(os.path.join(dossier, "absent"))
            )

    def test_map_extract_path(self):
        with tempfile.TemporaryDirectory() as dossier:
            poser_carte(dossier)
            racine = os.path.join(dossier, "map")
            self.assertEqual(
                os.path.join(racine, "region", "region.osm.pbf"),
                geocoder_menu.map_extract_path("region", racine),
            )
            self.assertIsNone(geocoder_menu.map_extract_path("zone", racine))
            self.assertIsNone(geocoder_menu.map_extract_path("../region", racine))
            open(os.path.join(racine, "region", "region.osm.pbf"), "w").close()
            self.assertIsNone(geocoder_menu.map_extract_path("region", racine))


if __name__ == "__main__":
    unittest.main()
