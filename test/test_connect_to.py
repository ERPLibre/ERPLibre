#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""script/lib_ops/connect_to.py : la forme `HOTE[:PORT]` et le détour.

Le détour se joue sur le faux Odoo HTTP local (`fake_odoo_http`,
127.0.0.1) : une URL au nom inventé y arrive sans résolution DNS, et
l'en-tête Host garde ce nom. Aucun accès au réseau extérieur.
"""

import os
import socket
import ssl
import sys
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fake_odoo_http import FauxOdoo  # noqa: E402

from script.lib_ops import connect_to  # noqa: E402


class TestForme(unittest.TestCase):
    def test_formes_admises(self):
        for valeur, attendu in (
            ("127.0.0.1", ("127.0.0.1", None)),
            ("127.0.0.1:8443", ("127.0.0.1", 8443)),
            ("proxy.example.org", ("proxy.example.org", None)),
            ("proxy.example.org.:80", ("proxy.example.org", 80)),
            ("[::1]:443", ("::1", 443)),
            ("[::1]", ("::1", None)),
            ("::1", ("::1", None)),
            (" 192.0.2.10 ", ("192.0.2.10", None)),
        ):
            with self.subTest(valeur=valeur):
                self.assertEqual(connect_to.analyser(valeur), attendu)

    def test_formes_refusees(self):
        for valeur in (
            "",
            "a b",
            "127.0.0.1:0",
            "127.0.0.1:65536",
            "hote:port",
            "[::1",
            "[pas-une-ipv6]:80",
            "[::1]x",
            "-hote",
            "hote/chemin",
        ):
            with self.subTest(valeur=valeur):
                with self.assertRaises(ValueError):
                    connect_to.analyser(valeur)

    def test_affichage(self):
        self.assertEqual(connect_to.joindre("127.0.0.1"), "127.0.0.1")
        self.assertEqual(connect_to.joindre("::1", 443), "[::1]:443")
        self.assertEqual(connect_to.joindre("h.example.org", 80), "h.example.org:80")


class TestDetour(unittest.TestCase):
    def test_adresse(self):
        detour = connect_to.Detour("192.0.2.10", 8443, {"Odoo.Example.org": 443})
        self.assertEqual(detour.adresse("odoo.example.org", 443), ("192.0.2.10", 8443))
        # Même nom, autre port : le port est gardé.
        self.assertEqual(detour.adresse("odoo.example.org", 80), ("192.0.2.10", 80))
        self.assertIsNone(detour.adresse("autre.example.net", 443))
        sans_port = connect_to.Detour("192.0.2.10", None, {"odoo.example.org": 443})
        self.assertEqual(
            sans_port.adresse("odoo.example.org", 443), ("192.0.2.10", 443)
        )

    def test_meme_nom_deux_ports(self):
        # Deux URL d'un même nom : chacune de leurs connexions prend PORT.
        detour = connect_to.Detour(
            "192.0.2.10",
            8443,
            [("odoo.example.org", 443), ("odoo.example.org", 80)],
        )
        for port in (443, 80):
            self.assertEqual(
                detour.adresse("odoo.example.org", port), ("192.0.2.10", 8443)
            )
        self.assertEqual(detour.adresse("odoo.example.org", 8069), ("192.0.2.10", 8069))

    def test_host_garde_le_nom(self):
        with FauxOdoo({"/x": (200, {}, "ok")}) as serveur:
            detour = connect_to.Detour(
                "127.0.0.1", serveur.port, {"odoo.example.org": 80}
            )
            ouvreur = urllib.request.build_opener(
                urllib.request.ProxyHandler({}), *detour.gestionnaires()
            )
            with ouvreur.open("http://odoo.example.org/x", timeout=5) as rep:
                self.assertEqual(rep.read(), b"ok")
            requete = serveur.requetes[0]
        self.assertEqual(requete.entetes["host"], "odoo.example.org")

    def ouvrir_https(self, contexte):
        """Ouvre https://odoo.example.org/x par le détour, sans réseau :
        (adresses TCP, (contexte, server_hostname) de chaque TLS)."""
        connexions, tls = [], []

        class Arret(OSError):
            pass

        def creer(adresse, *args, **kwargs):
            connexions.append(adresse)
            return mock.Mock(spec=socket.socket)

        def envelopper(ctx, brut, server_hostname=None, **kwargs):
            tls.append((ctx, server_hostname))
            raise Arret()

        detour = connect_to.Detour("192.0.2.10", 8443, {"odoo.example.org": 443})
        ouvreur = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), *detour.gestionnaires(contexte)
        )
        with (
            mock.patch.object(socket, "create_connection", creer),
            mock.patch.object(ssl.SSLContext, "wrap_socket", envelopper),
        ):
            with self.assertRaises(urllib.error.URLError) as erreur:
                ouvreur.open("https://odoo.example.org/x", timeout=5)
        self.assertIsInstance(erreur.exception.reason, Arret)
        return connexions, tls

    def test_https_detourne_garde_le_sni(self):
        contexte = ssl.create_default_context()
        connexions, tls = self.ouvrir_https(contexte)
        self.assertEqual(connexions, [("192.0.2.10", 8443)])
        self.assertEqual(tls, [(contexte, "odoo.example.org")])
        self.assertTrue(contexte.check_hostname)

    def test_https_garde_le_contexte_sans_verification(self):
        # Le contexte CERT_NONE de l'appelant passe tel quel.
        contexte = ssl.create_default_context()
        contexte.check_hostname = False
        contexte.verify_mode = ssl.CERT_NONE
        connexions, tls = self.ouvrir_https(contexte)
        self.assertEqual(connexions, [("192.0.2.10", 8443)])
        self.assertIs(tls[0][0], contexte)
        self.assertFalse(tls[0][0].check_hostname)
        self.assertEqual(tls[0][1], "odoo.example.org")


if __name__ == "__main__":
    unittest.main()
