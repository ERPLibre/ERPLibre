#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""La vérification de santé : des verdicts justes, sans faux échec.

Les verdicts sont épinglés sur des fonctions pures (réponses fabriquées,
dates de certificat, sorties de dig et de host) ; le parcours entier sur
un faux Odoo HTTP local (`fake_odoo_http`), sur 127.0.0.1. Le TLS ne
contacte aucun serveur : le connecteur est remplacé. Le DNS passe par un
lanceur remplacé : ni dig ni host ne sont lancés. Les noms d'hôte sont
inventés (example.org, example.net).
"""

import contextlib
import io
import json
import os
import re
import ssl
import sys
import tempfile
import time
import unittest
import urllib.request
from unittest import mock

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)
sys.path.insert(0, os.path.join(RACINE, "test"))

from fake_odoo_http import (  # noqa: E402
    ENTETES_CONNEXION,
    FauxOdoo,
    connexion_oauth,
)
from profil_isole import profil_isole, tearDownModule  # noqa: E402,F401

from script.odoo import health_check as hc  # noqa: E402

DOSSIER_PROFILS = None


def setUpModule():
    """Les profils de tout le module vivent dans un dossier temporaire ;
    le vrai `private/production` n'est jamais touché."""
    global DOSSIER_PROFILS
    DOSSIER_PROFILS = profil_isole()


MAINTENANT = hc.epoque_expiration("Jan  1 00:00:00 2030 GMT")
VERSION_18 = (
    200,
    {"Content-Type": "application/json"},
    '{"jsonrpc": "2.0", "id": 1, "result": {"server_version_info":'
    ' [18, 0, 0, "final", 0, ""]}}',
)
DESACTIVE = (
    '<div class="o_database_list"><div class="alert">'
    "The database manager has been disabled by the administrator</div>"
)
FORMULAIRE = (
    '<div class="o_database_list"><form action="/web/database/backup">'
    '<input name="master_pwd"/></form>'
)


def dig(*enregistrements, statut="NOERROR", nom="example.org.", type_="TXT"):
    """La sortie de `dig +noall +comments +answer TYPE nom` : l'en-tête
    porte le statut, la section réponse un enregistrement `type_` par
    donnée."""
    lignes = [
        ";; Got answer:",
        f";; ->>HEADER<<- opcode: QUERY, status: {statut}, id: 4242",
        f";; flags: qr rd ra; QUERY: 1, ANSWER: {len(enregistrements)},"
        " AUTHORITY: 0, ADDITIONAL: 0",
        "",
    ]
    if enregistrements:
        lignes.append(";; ANSWER SECTION:")
        lignes += [f"{nom}\t\t300\tIN\t{type_}\t{e}" for e in enregistrements]
    return 0, "\n".join(lignes) + "\n\n"


def rep(statut=200, corps="", erreur="", **entetes):
    return hc.Reponse(
        statut,
        {k.replace("_", "-"): v for k, v in entetes.items()},
        corps,
        erreur,
    )


class FauxSysteme(hc.Systeme):
    """Binaires, DNS, TLS, horloges et systemctl de théâtre ; HTTP réel
    vers le faux Odoo, ou réponses servies par `reponses`."""

    def __init__(self):
        super().__init__()
        self.binaires = {"dig"}
        self.dns = {}
        self.appels = []
        self.cert = {"notAfter": "Jun  1 00:00:00 2030 GMT"}
        self.der = None
        self.instant = MAINTENANT
        self.horloges = []
        self.reponses = None
        self.wd = ""
        self.unite = "erplibre_demo.service"
        # psql de théâtre : aucune requête réelle, même sous root.
        self.psql = (2, "", "psql inventé indisponible")
        self.requetes = []
        self.euid_valeur = None
        # Arguments ajoutés après run.sh dans l'ExecStart de l'unité.
        self.argv_unite = ""
        # Fichiers que `existe` voit : jamais le vrai /etc du poste.
        self.fichiers = set()
        self.actives = set()
        # Contenus que `lire_texte` rend, par chemin ; None ailleurs.
        self.textes = {}

    def requete(self, argv, env, delai=0):
        self.requetes.append({"argv": list(argv), "env": env})
        return self.psql

    def euid(self):
        if self.euid_valeur is None:
            return super().euid()
        return self.euid_valeur

    def quel(self, nom):
        return f"/usr/bin/{nom}" if nom in self.binaires else None

    def existe(self, chemin):
        return chemin in self.fichiers

    def lire_texte(self, chemin, limite=hc.CRON_MAX):
        return self.textes.get(chemin)

    def lanceur(self, argv, timeout=60):
        """dig et host lisent `dns`, par (type, nom) puis par nom seul ;
        `systemctl is-active` répond « active » pour une unité de
        `actives`."""
        self.appels.append(list(argv))
        if argv[0] in ("dig", "host"):
            defaut = dig() if argv[0] == "dig" else (0, "")
            return self.dns.get((argv[-2], argv[-1]), self.dns.get(argv[-1], defaut))
        if argv[:2] == ["systemctl", "is-active"]:
            if argv[2] in self.actives:
                return 0, "active\n"
            return 3, "inactive\n"
        if argv[:2] == ["systemctl", "show"]:
            return 0, (
                "LoadState=loaded\nActiveState=active\nUser=demo\n"
                f"WorkingDirectory={self.wd}\n"
                "ExecStart={ path=/bin/bash ; argv[]=/bin/bash"
                f" {self.wd}/run.sh {self.argv_unite} ; ignore_errors=no }}\n"
                "Environment=\n"
            )
        return 1, "commande inattendue"

    def certificat(self, hote, port, delai):
        self.appels.append(["tls", hote, port])
        if isinstance(self.cert, Exception):
            raise self.cert
        return self.cert

    def certificat_brut(self, hote, port, delai):
        return self.der

    def maintenant(self):
        return self.instant

    def horloge(self):
        return self.horloges.pop(0) if self.horloges else 0.0

    def ressources(self):
        # Fixées : le verdict `odoo_conf` ne dépend pas du poste de test.
        return 4, 8192

    def ouvrir(self, url, delai, donnees=None, entetes=None):
        if self.reponses is None:
            return super().ouvrir(url, delai, donnees, entetes)
        self.appels.append(["http", url])
        return self.reponses.get(url, rep(404))


def refus_tls(code, message):
    erreur = ssl.SSLCertVerificationError(1, "certificate verify failed")
    erreur.verify_code = code
    erreur.verify_message = message
    return erreur


class TestTls(unittest.TestCase):
    def test_jours_restants(self):
        fin = hc.epoque_expiration("Jun  1 00:00:00 2030 GMT")
        self.assertEqual(hc.jours_restants(fin, MAINTENANT), 151)
        self.assertEqual(hc.jours_restants(fin, fin + 3600), -1)
        self.assertEqual(hc.jours_restants(fin, fin - 3600), 0)

    def test_bornes_de_l_expiration(self):
        for jours, attendu in (
            (21, hc.OK),
            (20, hc.ATTN),
            (7, hc.ATTN),
            (6, hc.FAIL),
            (0, hc.FAIL),
            (-1, hc.FAIL),
        ):
            with self.subTest(jours=jours):
                self.assertEqual(hc.classer_expiration(jours), attendu)

    def test_cause_d_un_refus(self):
        for code, mot in (
            (62, "host name"),
            (10, "expired"),
            (18, "self-signed"),
            (19, "self-signed"),
            (20, "unknown issuer"),
        ):
            with self.subTest(code=code):
                self.assertIn(mot, hc.classer_erreur_tls(code, "x"))
        self.assertIn("{reason}", hc.classer_erreur_tls(99, "x"))

    def test_date_d_un_der(self):
        der = (
            b"\x30\x82\x01\x00junk\x17\x0d250101000000Z"
            b"\x17\x0d300601000000Z\xa3extensions"
        )
        self.assertEqual(
            hc.fin_validite_der(der),
            hc.epoque_expiration("Jun  1 00:00:00 2030 GMT"),
        )
        long_ = b"\x18\x0f20250101000000Z\x18\x0f20500101000000Z"
        self.assertEqual(
            hc.fin_validite_der(long_),
            hc.epoque_expiration("Jan  1 00:00:00 2050 GMT"),
        )
        self.assertIsNone(hc.fin_validite_der(b"\x17\x0d250101000000Z"))
        self.assertIsNone(hc.fin_validite_der(None))

    def cible(self):
        return hc.normaliser_url("https://www.example.org")

    def test_certificat_valide(self):
        systeme = FauxSysteme()
        resultat = hc.verifier_tls(self.cible(), systeme, 5)
        self.assertEqual(resultat.statut, hc.OK)
        self.assertEqual(resultat.donnees["days_left"], 151)
        self.assertIn(["tls", "www.example.org", 443], systeme.appels)

    def test_certificat_bientot_expire(self):
        systeme = FauxSysteme()
        systeme.cert = {"notAfter": "Jan 11 00:00:00 2030 GMT"}
        resultat = hc.verifier_tls(self.cible(), systeme, 5)
        self.assertEqual(resultat.statut, hc.ATTN)
        self.assertIn("10", resultat.message())
        systeme.cert = {"notAfter": "Dec 30 00:00:00 2029 GMT"}
        resultat = hc.verifier_tls(self.cible(), systeme, 5)
        self.assertEqual(resultat.statut, hc.FAIL)
        self.assertIn("expired", resultat.message())

    def test_certificat_refuse_date_lue_sans_openssl(self):
        systeme = FauxSysteme()
        systeme.binaires = set()
        systeme.cert = refus_tls(62, "Hostname mismatch")
        systeme.der = b"\x17\x0d250101000000Z\x17\x0d300601000000Z"
        resultat = hc.verifier_tls(self.cible(), systeme, 5)
        self.assertEqual(resultat.statut, hc.FAIL)
        self.assertIn("host name", resultat.message())
        self.assertEqual(resultat.donnees["not_after"], "2030-06-01")
        self.assertIn("www.example.org", resultat.conseil())

    def test_certificat_refuse_sans_date(self):
        systeme = FauxSysteme()
        systeme.cert = refus_tls(20, "unable to get local issuer")
        systeme.der = b""
        resultat = hc.verifier_tls(self.cible(), systeme, 5)
        self.assertEqual(resultat.statut, hc.FAIL)
        self.assertNotIn("not_after", resultat.donnees)

    def test_date_illisible(self):
        systeme = FauxSysteme()
        for cert in ({}, {"notAfter": "bientôt"}):
            with self.subTest(cert=cert):
                systeme.cert = cert
                resultat = hc.verifier_tls(self.cible(), systeme, 5)
                self.assertEqual(resultat.statut, hc.ATTN)
                self.assertIn("unreadable", resultat.message())

    def test_connexion_impossible(self):
        systeme = FauxSysteme()
        systeme.cert = ConnectionRefusedError(111, "Connection refused")
        resultat = hc.verifier_tls(self.cible(), systeme, 5)
        self.assertEqual(resultat.statut, hc.FAIL)
        self.assertIn("443", resultat.conseil())


class TestRedirectionEtHsts(unittest.TestCase):
    def test_redirection(self):
        hote = "www.example.org"
        for reponse, attendu in (
            (rep(301, location="https://www.example.org/x"), hc.OK),
            (rep(308, location="https://www.example.org/"), hc.OK),
            (rep(301, location="https://other.example.net/"), hc.ATTN),
            (rep(302, location="http://www.example.org/"), hc.ATTN),
            (rep(200), hc.FAIL),
            (rep(0, erreur="Connection refused"), hc.ATTN),
            (rep(404), hc.ATTN),
        ):
            with self.subTest(statut=reponse.statut, loc=reponse.entetes):
                resultat = hc.classer_redirection(reponse, hote)
                self.assertEqual(resultat.statut, attendu)
                resultat.conseil()

    def test_hsts(self):
        self.assertEqual(hc.classer_hsts("").statut, hc.ATTN)
        self.assertEqual(hc.classer_hsts("max-age=300").statut, hc.ATTN)
        self.assertEqual(
            hc.classer_hsts("max-age=31536000; includeSubDomains").statut,
            hc.OK,
        )

    def test_hsts_cite_le_gabarit_nginx_du_depot(self):
        """Le conseil renvoie au gabarit nginx d'Odoo 18 du dépôt, qui
        pose l'en-tête : le chemin cité doit exister."""
        conseil = hc.classer_hsts("").conseil()
        trouve = re.search(r"script/nginx/\S+\.txt", conseil)
        self.assertIsNotNone(trouve)
        chemin = os.path.join(RACINE, trouve.group(0))
        self.assertTrue(os.path.isfile(chemin), chemin)
        with open(chemin, encoding="utf-8") as f:
            self.assertIn("Strict-Transport-Security", f.read())


class TestGestionnaireDeBases(unittest.TestCase):
    def test_pages(self):
        for reponse, page, publique, attendu in (
            (rep(200, DESACTIVE), "manager", True, hc.OK),
            (rep(200, FORMULAIRE), "manager", True, hc.FAIL),
            (rep(200, FORMULAIRE), "manager", False, hc.ATTN),
            (
                rep(200, "your Odoo database manager is not protected"),
                "manager",
                True,
                hc.FAIL,
            ),
            (rep(403), "manager", True, hc.OK),
            (rep(404), "manager", True, hc.OK),
            (rep(303, location="/web/login"), "manager", True, hc.OK),
            (rep(500), "manager", True, hc.ATTN),
            (rep(0, erreur="timeout"), "manager", True, hc.ATTN),
            (rep(200, FORMULAIRE), "selector", True, hc.ATTN),
            (rep(200, DESACTIVE), "selector", True, hc.OK),
            (rep(200, "<html>a website page</html>"), "manager", True, hc.OK),
        ):
            with self.subTest(page=page, statut=reponse.statut):
                resultat = hc.classer_gestionnaire(reponse, page, publique)
                self.assertEqual(resultat.statut, attendu)
                self.assertEqual(
                    resultat.ident,
                    "db_manager" if page == "manager" else "db_selector",
                )

    def test_list_db(self):
        self.assertEqual(hc.classer_list_db(None).statut, hc.ATTN)
        self.assertEqual(hc.classer_list_db("False").statut, hc.OK)
        self.assertEqual(hc.classer_list_db("True").statut, hc.ATTN)
        self.assertIn("True by default", hc.classer_list_db("").message())

    def test_list_db_absent_traduit_en_entier(self):
        """Absent, le message a son propre modèle : aucun fragment anglais
        ne passe par une valeur dans la phrase traduite."""
        from script.todo import todo_i18n

        resultat = hc.classer_list_db(None)
        self.assertEqual(resultat.valeurs["value"], "")
        self.assertIsNone(resultat.json()["data"]["value"])
        francais = todo_i18n.TRANSLATIONS[resultat.modele]["fr"]
        self.assertEqual(resultat.message(lambda cle: francais), francais)
        self.assertNotIn("default", francais)
        self.assertIn("True", hc.classer_list_db("True").message())


class TestBus(unittest.TestCase):
    def test_verdicts(self):
        self.assertEqual(hc.classer_bus(rep(400), "/websocket").statut, hc.OK)
        self.assertEqual(hc.classer_bus(rep(426), "/websocket").statut, hc.OK)
        self.assertEqual(hc.classer_bus(rep(404), "/websocket").statut, hc.ATTN)
        self.assertEqual(hc.classer_bus(rep(502), "/websocket").statut, hc.FAIL)

    def test_chemin_selon_la_version(self):
        self.assertEqual(hc.chemin_bus(15), "/longpolling/poll")
        self.assertEqual(hc.chemin_bus(12), "/longpolling/poll")
        self.assertEqual(hc.chemin_bus(16), "/websocket")
        self.assertEqual(hc.chemin_bus(None), "/websocket")

    def test_version_inconnue_essaie_l_autre_chemin(self):
        systeme = FauxSysteme()
        cible = hc.normaliser_url("https://www.example.org")
        systeme.reponses = {
            "https://www.example.org/websocket": rep(404),
            "https://www.example.org/longpolling/poll": rep(200),
        }
        resultat = hc.verifier_bus(cible, systeme, 5)
        self.assertEqual(resultat.statut, hc.OK)
        self.assertEqual(resultat.donnees["path"], "/longpolling/poll")
        cible.version = 15
        systeme.appels = []
        hc.verifier_bus(cible, systeme, 5)
        self.assertEqual(
            systeme.appels,
            [["http", "https://www.example.org/longpolling/poll"]],
        )


class TestRobots(unittest.TestCase):
    def test_verdicts(self):
        site = "User-agent: *\nSitemap: https://www.example.org/sitemap.xml"
        self.assertEqual(hc.classer_robots(rep(200, site)).statut, hc.OK)
        # Le gabarit de website quand l'URL n'est pas le domaine du site.
        decale = (
            "User-agent: *\nDisallow: /\nSitemap: https://www.example.org/sitemap.xml\n"
        )
        self.assertEqual(hc.classer_robots(rep(200, decale)).statut, hc.ATTN)
        odoo18 = "User-agent: *\nDisallow: /\nAllow: /web/"
        resultat = hc.classer_robots(rep(200, odoo18))
        self.assertEqual(resultat.statut, hc.OK)
        self.assertIn("no public website", resultat.message())
        self.assertEqual(hc.classer_robots(rep(404)).statut, hc.SKIP)
        self.assertEqual(hc.classer_robots(rep(500)).statut, hc.ATTN)
        partiel = "User-agent: *\nDisallow: /web/\nSitemap: /sitemap.xml"
        self.assertEqual(hc.classer_robots(rep(200, partiel)).statut, hc.OK)

    def test_le_sitemap_n_est_pas_demande(self):
        with FauxOdoo(routes_saines()) as serveur:
            hc.verifier_cible(hc.normaliser_url(serveur.url), FauxSysteme(), 5)
            chemins = serveur.chemins()
        self.assertIn("/robots.txt", chemins)
        self.assertNotIn("/sitemap.xml", chemins)


class TestSante(unittest.TestCase):
    def test_verdicts(self):
        self.assertEqual(hc.classer_sante(rep(200, '{"status": "pass"}')).statut, hc.OK)
        self.assertEqual(
            hc.classer_sante(rep(500, '{"status": "fail"}')).statut, hc.FAIL
        )
        self.assertEqual(hc.classer_sante(rep(404)).statut, hc.SKIP)
        self.assertEqual(
            hc.classer_sante(rep(0, erreur="Connection refused")).statut,
            hc.FAIL,
        )
        self.assertEqual(hc.classer_sante(rep(200, "<html>")).statut, hc.ATTN)


class TestPageDeConnexion(unittest.TestCase):
    def cible(self, url="https://www.example.org"):
        return hc.normaliser_url(url)

    def verifier(self, reponses, horloges=(0.0, 0.2), url=None):
        systeme = FauxSysteme()
        systeme.reponses = reponses
        systeme.horloges = list(horloges)
        cible = self.cible(url or "https://www.example.org")
        resultats = hc.verifier_cible(cible, systeme, 5)
        self.systeme = systeme
        return {r.ident: r for r in resultats}

    def test_la_redirection_https_sonde_le_port_80_du_meme_hote(self):
        r = self.verifier(
            {
                "https://www.example.org/web/login": rep(200),
                "http://www.example.org/": rep(
                    301, location="https://www.example.org/"
                ),
            }
        )
        self.assertEqual(r["http_redirect"].statut, hc.OK)
        self.assertIn(["http", "http://www.example.org/"], self.systeme.appels)
        r = self.verifier(
            {
                "https://www.example.org:8443/web/login": rep(200),
                "http://www.example.org/": rep(
                    301, location="https://www.example.org:8443/"
                ),
            },
            url="https://www.example.org:8443",
        )
        self.assertEqual(r["http_redirect"].statut, hc.OK)

    def test_un_refus_de_la_page_de_connexion_est_un_fail(self):
        for statut in (403, 404):
            with self.subTest(statut=statut):
                resultat = hc.classer_login(rep(statut), "", "", 0.1)
                self.assertEqual(resultat.statut, hc.FAIL)

    def test_200_avec_la_duree(self):
        r = self.verifier({"https://www.example.org/web/login": rep(200)})
        self.assertEqual(r["http_login"].statut, hc.OK)
        self.assertEqual(r["http_login"].donnees["seconds"], 0.2)
        self.assertIn("0.20", r["http_login"].message())

    def test_lente(self):
        r = self.verifier({"https://www.example.org/web/login": rep(200)}, (0.0, 6.0))
        self.assertEqual(r["http_login"].statut, hc.ATTN)

    def test_selecteur_de_bases(self):
        r = self.verifier(
            {
                "https://www.example.org/web/login": rep(
                    303, location="/web/database/selector"
                )
            }
        )
        self.assertEqual(r["http_login"].statut, hc.ATTN)
        self.assertIn("selector", r["http_login"].message())

    def test_retour_au_clair(self):
        r = self.verifier(
            {
                "https://www.example.org/web/login": rep(
                    303, location="http://www.example.org/odoo"
                )
            }
        )
        self.assertEqual(r["http_login"].statut, hc.ATTN)
        self.assertIn("proxy_mode", r["http_login"].conseil())

    def test_redirection_suivie_sur_le_meme_hote(self):
        r = self.verifier(
            {
                "https://www.example.org/web/login": rep(303, location="/fr/web/login"),
                "https://www.example.org/fr/web/login": rep(
                    200, strict_transport_security="max-age=31536000"
                ),
            }
        )
        self.assertEqual(r["http_login"].statut, hc.OK)
        self.assertEqual(r["hsts"].statut, hc.OK)

    def test_502_et_refus(self):
        r = self.verifier({"https://www.example.org/web/login": rep(502)})
        self.assertEqual(r["http_login"].statut, hc.FAIL)
        self.assertEqual(r["hsts"].statut, hc.SKIP)
        r = self.verifier(
            {"https://www.example.org/web/login": rep(0, erreur="refused")}
        )
        self.assertEqual(r["http_login"].statut, hc.FAIL)

    def test_delai_borne(self):
        def lent(_requete):
            time.sleep(1.5)
            return 200, {}, "tard"

        with FauxOdoo({"/web/login": lent}) as serveur:
            debut = time.monotonic()
            reponse = hc.ouvrir_http(serveur.url + "/web/login", 0.3)
            self.assertLess(time.monotonic() - debut, 1.2)
        self.assertEqual(reponse.statut, 0)
        self.assertEqual(hc.classer_login(reponse, "", "", 0.3).statut, hc.FAIL)


class TestOuvrirHttp(unittest.TestCase):
    """`ouvrir_http` sur de vraies sockets : aucune redirection suivie,
    aucun proxy de l'environnement, aucun cookie gardé. Un second faux
    serveur, nommé `localhost`, tient lieu d'« autre hôte » : une
    redirection suivie par erreur y arriverait, sans quitter la machine."""

    def test_une_redirection_est_rendue_telle_quelle(self):
        with FauxOdoo() as autre:
            ailleurs = f"http://localhost:{autre.port}/"
            routes = {"/": (301, {"Location": ailleurs}, "")}
            with FauxOdoo(routes) as serveur:
                reponse = hc.ouvrir_http(serveur.url + "/", 5)
                requetes = serveur.requetes
            self.assertEqual(autre.requetes, [])
        self.assertEqual(reponse.statut, 301)
        self.assertEqual(reponse.entete("location"), ailleurs)
        self.assertEqual(len(requetes), 1)

    def test_une_redirection_vers_un_autre_hote_n_est_pas_suivie(self):
        with FauxOdoo() as autre:
            ailleurs = f"http://localhost:{autre.port}/web/login"
            routes = routes_saines()
            routes["/web/login"] = (303, {"Location": ailleurs}, "")
            with FauxOdoo(routes) as serveur:
                cible = hc.normaliser_url(serveur.url)
                resultats = hc.verifier_cible(cible, FauxSysteme(), 5)
                chemins = serveur.chemins()
            self.assertEqual(autre.requetes, [])
        login = {r.ident: r for r in resultats}["http_login"]
        self.assertEqual(login.statut, hc.ATTN)
        self.assertEqual(login.donnees["url"], ailleurs)
        self.assertIn("redirects to", login.message())
        self.assertEqual(chemins.count("/web/login"), 1)

    def test_trop_de_redirections(self):
        routes = {
            "/web/login": (303, {"Location": "/r1"}, ""),
            "/r1": (303, {"Location": "/r2"}, ""),
            "/r2": (303, {"Location": "/r3"}, ""),
            "/r3": (303, {"Location": "/r4"}, ""),
            "/r4": (200, {}, "fin"),
        }
        with FauxOdoo(routes) as serveur:
            cible = hc.normaliser_url(serveur.url)
            reponse, finale, raison = hc.suivre(
                serveur.url + "/web/login", cible, FauxSysteme(), 5
            )
            chemins = serveur.chemins()
        self.assertEqual(raison, "too_many")
        self.assertEqual(reponse.statut, 303)
        self.assertEqual(chemins, ["/web/login", "/r1", "/r2", "/r3"])
        resultat = hc.classer_login(reponse, finale, raison, 0.1)
        self.assertEqual(resultat.statut, hc.ATTN)

    def test_le_proxy_de_l_environnement_est_ignore(self):
        variables = {
            "http_proxy": "http://127.0.0.1:9",
            "HTTP_PROXY": "http://127.0.0.1:9",
            "no_proxy": "",
            "NO_PROXY": "",
        }
        with FauxOdoo({"/web/login": (200, {}, "ok")}) as serveur:
            with mock.patch.dict(os.environ, variables):
                reponse = hc.ouvrir_http(serveur.url + "/web/login", 5)
            requetes = serveur.requetes
        self.assertEqual(reponse.statut, 200)
        self.assertEqual(len(requetes), 1)

    def test_aucun_cookie_n_est_garde(self):
        """Chaque requête a son propre ouvreur : sans HTTPCookieProcessor,
        un Set-Cookie ne revient jamais."""
        vrai = urllib.request.build_opener
        gestionnaires = []

        def espion(*args):
            gestionnaires.extend(args)
            return vrai(*args)

        routes = {"/web/login": (200, {"Set-Cookie": "s=1; Path=/"}, "ok")}
        with FauxOdoo(routes) as serveur:
            with mock.patch.object(urllib.request, "build_opener", espion):
                hc.ouvrir_http(serveur.url + "/web/login", 5)
                hc.ouvrir_http(serveur.url + "/web/login", 5)
            requetes = serveur.requetes
        self.assertTrue(gestionnaires)
        for gestionnaire in gestionnaires:
            self.assertNotIsInstance(gestionnaire, urllib.request.HTTPCookieProcessor)
        self.assertNotIn("cookie", requetes[1].entetes)


class TestDns(unittest.TestCase):
    def verifier(self, zone, selecteur=None, binaires=("dig",)):
        systeme = FauxSysteme()
        systeme.binaires = set(binaires)
        systeme.dns = zone
        resultats = hc.verifier_courriel("example.org", selecteur, systeme, 5)
        return {r.ident: r for r in resultats}, systeme

    def test_spf(self):
        for sortie, attendu in (
            (dig('"v=spf1 mx -all"'), hc.OK),
            (dig('"v=spf1 mx ~all"'), hc.OK),
            (dig('"v=spf1 mx -all"', '"v=spf1 a -all"'), hc.FAIL),
            (dig('"google-site-verification=abc"'), hc.FAIL),
            (dig('"v=spf1 +all"'), hc.FAIL),
            (dig('"v=spf1 mx ?all"'), hc.ATTN),
            (dig(statut="NXDOMAIN"), hc.FAIL),
        ):
            with self.subTest(sortie=sortie):
                r, _ = self.verifier({"example.org": sortie})
                self.assertEqual(r["mail_spf"].statut, attendu)

    def test_txt_en_plusieurs_morceaux(self):
        self.assertEqual(
            hc.joindre_txt('"v=spf1 include:a.example.net " "-all"'),
            "v=spf1 include:a.example.net -all",
        )
        r, _ = self.verifier({"example.org": dig('"v=spf1 mx " "-all"')})
        self.assertEqual(r["mail_spf"].statut, hc.OK)

    def test_dmarc(self):
        r, _ = self.verifier({"_dmarc.example.org": dig('"v=DMARC1; p=reject"')})
        self.assertEqual(r["mail_dmarc"].statut, hc.OK)
        self.assertIn("reject", r["mail_dmarc"].message())
        r, _ = self.verifier({})
        self.assertEqual(r["mail_dmarc"].statut, hc.ATTN)

    def test_dkim(self):
        nom = "s1._domainkey.example.org"
        r, _ = self.verifier({nom: dig('"v=DKIM1; k=rsa; p=MIIBIj"')}, "s1")
        self.assertEqual(r["mail_dkim"].statut, hc.OK)
        r, _ = self.verifier({}, "s1")
        self.assertEqual(r["mail_dkim"].statut, hc.FAIL)
        r, _ = self.verifier({nom: dig('"v=DKIM1; p="')}, "s1")
        self.assertEqual(r["mail_dkim"].statut, hc.FAIL)
        self.assertIn("revoked", r["mail_dkim"].message())
        r, _ = self.verifier({})
        self.assertNotIn("mail_dkim", r)

    def test_recherche_en_echec_n_est_pas_une_absence(self):
        r, _ = self.verifier(
            {
                "example.org": (
                    9,
                    ";; connection timed out; no servers could be reached\n",
                )
            }
        )
        self.assertEqual(r["mail_spf"].statut, hc.SKIP)
        self.assertIn("failed", r["mail_spf"].message())

    def test_dig_rend_0_sur_un_serveur_en_echec(self):
        """dig rend 0 pour toute réponse reçue : un SERVFAIL ou un REFUSED
        n'a qu'une section réponse vide, et seul le statut de l'en-tête le
        distingue d'un nom sans enregistrement."""
        nom = "s1._domainkey.example.org"
        for statut in ("SERVFAIL", "REFUSED"):
            with self.subTest(statut=statut):
                zone = {
                    "example.org": dig(statut=statut),
                    "_dmarc.example.org": dig(statut=statut),
                    nom: dig(statut=statut),
                }
                r, systeme = self.verifier(zone, "s1")
                self.assertEqual([x.statut for x in r.values()], [hc.SKIP] * 4)
                self.assertIsNone(hc.lire_txt("dig", 0, zone[nom][1]))
        commande = systeme.appels[0]
        self.assertNotIn("+short", commande)
        self.assertIn("+comments", commande)
        self.assertEqual(commande[-2:], ["TXT", "example.org"])

    def test_sortie_de_dig(self):
        self.assertEqual(hc.lire_txt("dig", 0, dig()[1]), [])
        self.assertEqual(hc.lire_txt("dig", 0, dig(statut="NXDOMAIN")[1]), [])
        self.assertEqual(
            hc.lire_txt("dig", 0, dig('"v=spf1 mx " "-all"', '"x"')[1]),
            ["v=spf1 mx -all", "x"],
        )
        # Un CNAME de la section réponse n'est pas un TXT.
        cname = dig()[1] + (
            ";; ANSWER SECTION:\n"
            "_dmarc.example.org.\t300\tIN\tCNAME\tdmarc.example.net.\n"
        )
        self.assertEqual(hc.lire_txt("dig", 0, cname), [])
        # Sans en-tête (sortie tronquée, option ignorée), rien n'est sûr.
        self.assertIsNone(hc.lire_txt("dig", 0, ""))
        self.assertIsNone(hc.lire_txt("dig", 0, '"v=spf1 -all"\n'))
        # Un premier serveur muet, puis un second qui répond : le dernier
        # statut tranche.
        reprise = (
            ";; communications error to 127.0.0.1#53: timed out\n"
            + dig('"v=spf1 -all"')[1]
        )
        self.assertEqual(hc.lire_txt("dig", 0, reprise), ["v=spf1 -all"])

    def test_ni_dig_ni_host(self):
        r, systeme = self.verifier({}, "s1", binaires=())
        self.assertEqual([x.statut for x in r.values()], [hc.SKIP] * 4)
        self.assertIn("mail_mx", r)
        self.assertEqual(systeme.appels, [])

    def test_sortie_de_host(self):
        sortie = (
            'example.org descriptive text "v=spf1 mx " "-all"\n'
            'example.org descriptive text "other"\n'
        )
        self.assertEqual(hc.lire_txt("host", 0, sortie), ["v=spf1 mx -all", "other"])
        self.assertEqual(
            hc.lire_txt("host", 1, "Host x.example.org not found: 3(NXDOMAIN)\n"),
            [],
        )
        self.assertIsNone(hc.lire_txt("host", 1, ";; connection timed out\n"))
        r, systeme = self.verifier({"example.org": (0, sortie)}, binaires=("host",))
        self.assertEqual(r["mail_spf"].statut, hc.OK)
        self.assertEqual(systeme.appels[0][:4], ["host", "-W", "3", "-t"])

    def test_mx(self):
        """Le MX du domaine d'envoi : ATTN sans MX ou avec le MX nul,
        jamais FAIL ; une recherche en échec est un SKIP."""
        mx = ("MX", "example.org")
        for sortie, attendu in (
            (
                dig("10 mx1.example.org.", "20 mx2.example.org.", type_="MX"),
                hc.OK,
            ),
            (dig(type_="MX"), hc.ATTN),
            (dig(statut="NXDOMAIN", type_="MX"), hc.ATTN),
            (dig("0 .", type_="MX"), hc.ATTN),
            (dig(statut="SERVFAIL", type_="MX"), hc.SKIP),
        ):
            with self.subTest(sortie=sortie):
                r, systeme = self.verifier({mx: sortie})
                self.assertEqual(r["mail_mx"].statut, attendu)
                self.assertEqual(r["mail_mx"].cible, "example.org")
        self.assertEqual(systeme.appels[-1][-2:], ["MX", "example.org"])
        r, _ = self.verifier(
            {mx: dig("20 mx2.example.org.", "10 mx1.example.org.", type_="MX")}
        )
        self.assertEqual(
            r["mail_mx"].message(),
            "MX of example.org: 10 mx1.example.org, 20 mx2.example.org.",
        )
        r, _ = self.verifier({mx: dig("0 .", type_="MX")})
        self.assertIn("null MX", r["mail_mx"].message())
        self.assertEqual(r["mail_mx"].donnees["records"], ["0 ."])

    def test_sortie_mx_de_host(self):
        sortie = (
            "example.org mail is handled by 20 mx2.example.org.\n"
            "example.org mail is handled by 10 mx1.example.org.\n"
        )
        self.assertEqual(
            hc.lire_mx("host", 0, sortie),
            [(20, "mx2.example.org"), (10, "mx1.example.org")],
        )
        self.assertEqual(hc.lire_mx("host", 0, "example.org has no MX record\n"), [])
        self.assertEqual(
            hc.lire_mx("host", 1, "Host x.example.org not found: 3(NXDOMAIN)"),
            [],
        )
        self.assertIsNone(hc.lire_mx("host", 1, ";; connection timed out\n"))
        r, systeme = self.verifier(
            {("MX", "example.org"): (0, sortie)}, binaires=("host",)
        )
        self.assertEqual(r["mail_mx"].statut, hc.OK)
        self.assertEqual(
            systeme.appels[-1], ["host", "-W", "3", "-t", "MX", "example.org"]
        )

    def test_message_mx_traduit(self):
        from script.todo import todo_i18n

        r, _ = self.verifier({("MX", "example.org"): dig(type_="MX")})
        for langue in ("fr", "en"):
            with self.subTest(langue=langue):
                with mock.patch.object(todo_i18n, "_current_lang", langue):
                    attendu = hc.t(
                        "No MX record for {domain}: replies and bounces sent"
                        " to it may be lost."
                    ).format(domain="example.org")
                    self.assertEqual(r["mail_mx"].message(hc.t), attendu)
        self.assertIn("No MX record", r["mail_mx"].json()["message"])

    def test_noms_refuses_avant_tout_appel(self):
        systeme = FauxSysteme()
        for argv in (
            ["--url", "example.org", "--mail-domain=-f/etc/passwd"],
            ["--url", "example.org", "--mail-domain", "-f/etc/passwd"],
            [
                "--url",
                "example.org",
                "--mail-domain",
                "example.org",
                "--dkim-selector",
                "a;b",
            ],
            ["--url", "example.org", "--dkim-selector", "s1"],
        ):
            with self.subTest(argv=argv):
                with (
                    contextlib.redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as fin,
                ):
                    hc.main(argv, systeme=systeme, flux=io.StringIO())
                self.assertEqual(fin.exception.code, 2)
        self.assertEqual(systeme.appels, [])


class TestUrl(unittest.TestCase):
    def test_normalisation(self):
        self.assertEqual(hc.normaliser_url("example.org").url, "https://example.org")
        self.assertEqual(
            hc.normaliser_url("https://example.org/web?x=1").url,
            "https://example.org",
        )
        self.assertEqual(
            hc.normaliser_url("http://example.org:8069").url,
            "http://example.org:8069",
        )
        self.assertEqual(
            hc.normaliser_url("https://example.org:443").url,
            "https://example.org",
        )
        cible = hc.normaliser_url("http://[2001:db8::1]:8069")
        self.assertEqual(cible.url, "http://[2001:db8::1]:8069")
        self.assertEqual(cible.hote, "2001:db8::1")

    def test_refus(self):
        for texte in (
            "ftp://example.org",
            "https://u:p@example.org",
            "https://u@example.org",
            "https://",
            "",
            "https://example.org:99999",
        ):
            with self.subTest(texte=texte):
                with self.assertRaises(ValueError):
                    hc.normaliser_url(texte)

    def test_ligne_de_commande(self):
        for argv in (["--url", "ftp://x"], ["--url", "https://u:p@x"], []):
            with self.subTest(argv=argv):
                with (
                    contextlib.redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as fin,
                ):
                    hc.analyser(argv)
                self.assertEqual(fin.exception.code, 2)


def routes_saines():
    """Un Odoo 18 derrière rien : gestionnaire désactivé, bus relayé."""
    return {
        "/web/webclient/version_info": VERSION_18,
        "/web/login": (
            200,
            dict(ENTETES_CONNEXION, **{"Set-Cookie": "session_id=abc; Path=/"}),
            "<html>login</html>",
        ),
        "/web/health": (200, {}, '{"status": "pass"}'),
        "/web/database/manager": (200, {}, DESACTIVE),
        "/web/database/selector": (200, {}, DESACTIVE),
        "/websocket": (400, {}, "Bad Request"),
        "/robots.txt": (200, {}, "User-agent: *\nDisallow: /\nAllow: /web/"),
    }


class TestParcoursComplet(unittest.TestCase):
    """`--url http://127.0.0.1:P` sur le faux Odoo : TLS, redirection et
    HSTS sautés, un ATTN « pas en HTTPS »."""

    CLES = {"id", "target", "status", "message", "hint", "data"}

    def lancer(self, serveur, *options):
        sortie = io.StringIO()
        with contextlib.redirect_stderr(io.StringIO()):
            code = hc.main(
                ["--url", serveur.url] + list(options),
                systeme=FauxSysteme(),
                flux=sortie,
            )
        return code, sortie.getvalue()

    def test_sain_rend_0_avec_un_attn(self):
        with FauxOdoo(routes_saines()) as serveur:
            code, texte = self.lancer(serveur)
            requetes = serveur.requetes
        self.assertEqual(code, hc.CODE_OK, texte)
        self.assertIn("[ATTN]", texte)
        self.assertIn("OK ", texte)
        self.assertIn("SKIP 3", texte)
        for requete in requetes:
            self.assertNotIn("authorization", requete.entetes)
            self.assertNotIn("cookie", requete.entetes)
            self.assertEqual(requete.entetes.get("user-agent"), "ERPLibre-health-check")

    def test_json_stable(self):
        with FauxOdoo(routes_saines()) as serveur:
            code, texte = self.lancer(serveur, "--json")
        resume = json.loads(texte)
        self.assertEqual(
            set(resume),
            {
                "tool",
                "odoo_version",
                "targets",
                "checks",
                "summary",
                "exit_code",
            },
        )
        self.assertEqual(resume["tool"], "health_check")
        self.assertEqual(resume["odoo_version"], 18)
        self.assertEqual(resume["exit_code"], code)
        self.assertEqual(set(resume["summary"]), {"ok", "attn", "fail", "skip"})
        self.assertEqual(set(resume["targets"][0]), {"kind", "url", "odoo_version"})
        statuts = set()
        for verdict in resume["checks"]:
            self.assertEqual(set(verdict), self.CLES)
            statuts.add(verdict["status"])
        self.assertLessEqual(statuts, set(hc.STATUTS))
        idents = {v["id"]: v["status"] for v in resume["checks"]}
        self.assertEqual(idents["https"], "ATTN")
        self.assertEqual(idents["tls_certificate"], "SKIP")
        self.assertEqual(idents["db_manager"], "OK")
        self.assertEqual(idents["websocket"], "OK")
        self.assertEqual(idents["robots"], "OK")

    def test_version_inconnue(self):
        """Sans version lisible (route absente, ou corps qui n'est pas du
        JSON), le bus essaie /websocket puis /longpolling/poll."""
        for version in (None, (200, {}, "<html>pas du json</html>")):
            with self.subTest(version=version):
                routes = routes_saines()
                del routes["/web/webclient/version_info"]
                if version:
                    routes["/web/webclient/version_info"] = version
                del routes["/websocket"]
                routes["/longpolling/poll"] = (400, {}, "Bad Request")
                with FauxOdoo(routes) as serveur:
                    code, texte = self.lancer(serveur, "--json")
                    chemins = serveur.chemins()
                resume = json.loads(texte)
                self.assertIsNone(resume["odoo_version"])
                bus = [c for c in resume["checks"] if c["id"] == "websocket"]
                self.assertEqual(bus[0]["status"], "OK")
                self.assertEqual(bus[0]["data"]["path"], "/longpolling/poll")
                self.assertLess(
                    chemins.index("/websocket"),
                    chemins.index("/longpolling/poll"),
                )

    def test_web_health_demande_l_etat_de_postgresql(self):
        with FauxOdoo(routes_saines()) as serveur:
            self.lancer(serveur)
            chemins = serveur.chemins()
        self.assertIn("/web/health?db_server_status=1", chemins)

    def test_le_delai_est_transmis_a_chaque_requete(self):
        delais = []

        class Compteur(FauxSysteme):
            def ouvrir(self, url, delai, donnees=None, entetes=None):
                delais.append(delai)
                return super().ouvrir(url, delai, donnees, entetes)

        with FauxOdoo(routes_saines()) as serveur:
            with contextlib.redirect_stderr(io.StringIO()):
                hc.main(
                    ["--url", serveur.url, "--timeout", "7"],
                    systeme=Compteur(),
                    flux=io.StringIO(),
                )
        self.assertTrue(delais)
        self.assertEqual(set(delais), {7.0})

    def test_erreur_imprevue_rend_2_et_ctrl_c_130(self):
        class Panne(FauxSysteme):
            def __init__(self, erreur):
                super().__init__()
                self.erreur = erreur

            def ouvrir(self, url, delai, donnees=None, entetes=None):
                raise self.erreur

        sortie, erreurs = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            code = hc.main(
                ["--url", "example.org", "--json"],
                systeme=Panne(RuntimeError("boom")),
                flux=sortie,
            )
        self.assertEqual(code, hc.CODE_REFUS)
        resume = json.loads(sortie.getvalue())
        self.assertEqual(resume["exit_code"], hc.CODE_REFUS)
        self.assertIn("boom", resume["error"])
        self.assertIn("boom", erreurs.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            code = hc.main(
                ["--url", "example.org"],
                systeme=Panne(KeyboardInterrupt()),
                flux=io.StringIO(),
            )
        self.assertEqual(code, hc.CODE_INTERROMPU)

    def test_gestionnaire_expose_rend_1(self):
        routes = routes_saines()
        routes["/web/database/manager"] = (200, {}, FORMULAIRE)
        with FauxOdoo(routes) as serveur:
            code, texte = self.lancer(serveur)
        self.assertEqual(code, hc.CODE_FAIL)
        self.assertIn("[FAIL]", texte)
        self.assertIn("db_manager (FAIL)", texte)

    def test_mail_avec_le_parcours(self):
        systeme = FauxSysteme()
        systeme.dns = {
            "example.org": dig('"v=spf1 mx -all"'),
            ("MX", "example.org"): dig("10 mx.example.org.", type_="MX"),
        }
        sortie = io.StringIO()
        with FauxOdoo(routes_saines()) as serveur:
            code = hc.main(
                [
                    "--url",
                    serveur.url,
                    "--mail-domain",
                    "example.org",
                    "--json",
                ],
                systeme=systeme,
                flux=sortie,
            )
        resume = json.loads(sortie.getvalue())
        mails = [c for c in resume["checks"] if c["id"].startswith("mail_")]
        self.assertEqual(
            [(c["id"], c["status"]) for c in mails],
            [("mail_spf", "OK"), ("mail_dmarc", "ATTN"), ("mail_mx", "OK")],
        )
        self.assertEqual(mails[0]["target"], "example.org")
        self.assertEqual(code, hc.CODE_OK)


class TestModeLocal(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.wd = d.name
        with open(os.path.join(self.wd, "run.sh"), "w") as f:
            f.write("#!/bin/bash\n")

    def config(self, port, extra=""):
        chemin = os.path.join(self.wd, "config.conf")
        with open(chemin, "w") as f:
            f.write(f"[options]\nhttp_port = {port}\ndb_name = base1\n{extra}")
        return chemin

    def systeme(self):
        systeme = FauxSysteme()
        systeme.wd = self.wd
        return systeme

    def test_sonde_l_adresse_de_la_configuration(self):
        with FauxOdoo(routes_saines()) as serveur:
            self.config(serveur.port, "list_db = False\n")
            avant = sorted(os.listdir(self.wd))
            sortie = io.StringIO()
            code = hc.main(
                ["--local", "--service", "erplibre_demo", "--json"],
                systeme=self.systeme(),
                flux=sortie,
            )
            chemins = serveur.chemins()
        self.assertEqual(code, hc.CODE_OK, sortie.getvalue())
        self.assertIn("/web/login?db=base1", chemins)
        self.assertNotIn("/robots.txt", chemins)
        self.assertEqual(sorted(os.listdir(self.wd)), avant)
        resume = json.loads(sortie.getvalue())
        idents = {c["id"]: c["status"] for c in resume["checks"]}
        self.assertEqual(idents["list_db"], "OK")
        self.assertEqual(idents["websocket"], "SKIP")
        self.assertEqual(resume["targets"][0]["kind"], "local")

    def test_gestionnaire_joignable_en_local_n_echoue_pas(self):
        routes = routes_saines()
        routes["/web/database/manager"] = (200, {}, FORMULAIRE)
        with FauxOdoo(routes) as serveur:
            self.config(serveur.port)
            version, resultats = hc.verifier_local(
                "127.0.0.1", serveur.port, "base1", None, 5, self.systeme()
            )
        idents = {r.ident: r.statut for r in resultats}
        self.assertEqual(version, 18)
        self.assertEqual(idents["db_manager"], hc.ATTN)
        self.assertEqual(idents["list_db"], hc.ATTN)
        self.assertNotIn(hc.FAIL, idents.values())

    def lancer_illisible(self, euid, argv_unite):
        """Un passage `--local --json` dont la configuration existe mais
        ne se lit pas (PermissionError, comme un fichier 0600 d'un autre
        compte), sous `euid` : (code, checks, stderr)."""
        systeme = self.systeme()
        systeme.euid_valeur = euid
        systeme.argv_unite = argv_unite
        sortie, erreurs = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(
                hc.odoo_instance,
                "lire_config",
                side_effect=PermissionError(13, "Permission denied"),
            ),
            contextlib.redirect_stderr(erreurs),
        ):
            code = hc.main(
                ["--local", "--service", "erplibre_demo", "--json"],
                systeme=systeme,
                flux=sortie,
            )
        resume = json.loads(sortie.getvalue())
        checks = {c["id"]: c for c in resume.get("checks", [])}
        return code, checks, erreurs.getvalue()

    def test_configuration_illisible_sans_root_sonde_l_execstart(self):
        """Hors root, port et base viennent de l'ExecStart ; ce qui lit la
        configuration rend un SKIP qui nomme le fichier."""
        with FauxOdoo(routes_saines()) as serveur:
            chemin = self.config(1)
            code, checks, _err = self.lancer_illisible(
                1000, f"--http-port {serveur.port} -d base_exec"
            )
            chemins = serveur.chemins()
        self.assertEqual(code, hc.CODE_OK)
        self.assertIn("/web/login?db=base_exec", chemins)
        self.assertEqual(checks["http_login"]["status"], "OK")
        for ident in ("list_db", "odoo_conf", "mail_session_limit"):
            with self.subTest(ident=ident):
                self.assertEqual(checks[ident]["status"], "SKIP")
                self.assertIn(chemin, checks[ident]["message"])
                self.assertIn("sudo", checks[ident]["hint"])
        self.assertEqual(checks["addons_path"]["status"], "SKIP")
        self.assertIn(str(serveur.port), checks["odoo_conf"]["message"])

    def test_configuration_illisible_message_traduit(self):
        from script.todo import todo_i18n

        cible = hc.cible_locale("127.0.0.1", 8069)
        cible.config_illisible = "/srv/exemple/odoo.conf"
        resultat = hc.saut_sans_config("list_db", cible)
        for langue in ("fr", "en"):
            with self.subTest(langue=langue):
                with mock.patch.object(todo_i18n, "_current_lang", langue):
                    attendu = hc.t(
                        "{check}: not read, {path} is unreadable without root."
                    ).format(check="list_db", path="/srv/exemple/odoo.conf")
                    self.assertEqual(resultat.message(hc.t), attendu)

    def test_configuration_illisible_sous_root_rend_2_avec_sudo(self):
        self.config(1)
        code, checks, erreurs = self.lancer_illisible(0, "--http-port 8070")
        self.assertEqual(code, hc.CODE_REFUS)
        self.assertEqual(checks, {})
        self.assertIn("sudo", erreurs)

    def test_configuration_illisible_sans_port_dans_l_execstart_rend_2(self):
        """Le port réel est dans le fichier illisible : 8069 n'est pas
        sondé, l'instance qui y écoute peut être une autre."""
        self.config(1)
        systeme = self.systeme()
        systeme.reponses = {}
        systeme.euid_valeur = 1000
        systeme.argv_unite = "-d base_exec"
        erreurs = io.StringIO()
        with (
            mock.patch.object(
                hc.odoo_instance,
                "lire_config",
                side_effect=PermissionError(13, "Permission denied"),
            ),
            contextlib.redirect_stderr(erreurs),
        ):
            code = hc.main(
                ["--local", "--service", "erplibre_demo", "--json"],
                systeme=systeme,
                flux=io.StringIO(),
            )
        self.assertEqual(code, hc.CODE_REFUS)
        self.assertIn("sudo", erreurs.getvalue())
        self.assertEqual(
            [a for a in systeme.appels if a[0] == "http"], [], systeme.appels
        )

    def test_strict_config_refuse_hors_root(self):
        """`--strict-config` (le menu TODO) garde le code 2, auquel le
        menu répond par l'offre de sudo."""
        self.config(1)
        systeme = self.systeme()
        systeme.reponses = {}
        systeme.euid_valeur = 1000
        systeme.argv_unite = "--http-port 8070 -d base_exec"
        with (
            mock.patch.object(
                hc.odoo_instance,
                "lire_config",
                side_effect=PermissionError(13, "Permission denied"),
            ),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            code = hc.main(
                [
                    "--local",
                    "--strict-config",
                    "--service",
                    "erplibre_demo",
                    "--json",
                ],
                systeme=systeme,
                flux=io.StringIO(),
            )
        self.assertEqual(code, hc.CODE_REFUS)
        self.assertEqual([a for a in systeme.appels if a[0] == "http"], [])

    def test_strict_config_sans_local_refuse(self):
        with (
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            hc.analyser(["--url", "example.org", "--strict-config"])

    @unittest.skipIf(os.geteuid() == 0, "root traverse tout dossier")
    def test_dossier_non_traversable_sans_root_sonde_l_execstart(self):
        """Un fichier qu'un dossier non traversable cache est illisible,
        pas absent : SKIP qui nomme le fichier, jamais un `list_db` jugé
        sur une configuration vide."""
        cache = os.path.join(self.wd, "cache")
        os.mkdir(cache)
        chemin = os.path.join(cache, "odoo.conf")
        with open(chemin, "w") as f:
            f.write("[options]\nlist_db = False\n")
        os.chmod(cache, 0)
        self.addCleanup(os.chmod, cache, 0o700)
        with FauxOdoo(routes_saines()) as serveur:
            systeme = self.systeme()
            systeme.euid_valeur = 1000
            systeme.argv_unite = f"-c {chemin} --http-port {serveur.port} -d base_exec"
            sortie = io.StringIO()
            code = hc.main(
                ["--local", "--service", "erplibre_demo", "--json"],
                systeme=systeme,
                flux=sortie,
            )
        checks = {c["id"]: c for c in json.loads(sortie.getvalue())["checks"]}
        self.assertEqual(code, hc.CODE_OK, sortie.getvalue())
        for ident in ("list_db", "odoo_conf"):
            with self.subTest(ident=ident):
                self.assertEqual(checks[ident]["status"], "SKIP")
                self.assertIn(chemin, checks[ident]["message"])

    def test_config_absente_n_est_pas_illisible(self):
        """Un `-c` vers un fichier absent se lit comme Odoo le lit : des
        valeurs par défaut, sans SKIP « illisible » ni refus."""
        absent = os.path.join(self.wd, "absent.conf")
        systeme = self.systeme()
        systeme.euid_valeur = 1000
        systeme.argv_unite = f"-c {absent} --http-port 8070"
        cible = hc.detecter_locale("erplibre_demo.service", systeme, sans_config=True)
        self.assertEqual(cible.config_illisible, "")
        self.assertEqual(cible.config, {})
        self.assertEqual(cible.config_path, absent)

    def test_detecter_locale_refuse_par_defaut(self):
        """Sans `sans_config`, une configuration illisible refuse, même
        hors root et avec un port dans l'ExecStart."""
        self.config(1)
        systeme = self.systeme()
        systeme.euid_valeur = 1000
        systeme.argv_unite = "--http-port 8070"
        with mock.patch.object(
            hc.odoo_instance,
            "lire_config",
            side_effect=PermissionError(13, "Permission denied"),
        ):
            with self.assertRaises(hc.Refus):
                hc.detecter_locale("erplibre_demo.service", systeme)

    def test_service_sans_local_refuse(self):
        with (
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            hc.analyser(["--url", "example.org", "--service", "x"])

    def lancer_json(self, serveur):
        systeme = self.systeme()
        sortie = io.StringIO()
        code = hc.main(
            ["--local", "--service", "erplibre_demo", "--json"],
            systeme=systeme,
            flux=sortie,
        )
        resume = json.loads(sortie.getvalue())
        return code, {c["id"]: c for c in resume["checks"]}

    def test_odoo_conf_valide(self):
        with FauxOdoo(routes_saines()) as serveur:
            self.config(serveur.port, "list_db = False\nworkers = 2\n")
            code, checks = self.lancer_json(serveur)
        self.assertEqual(code, hc.CODE_OK)
        conf = checks["odoo_conf"]
        self.assertEqual(conf["status"], "OK")
        self.assertEqual(conf["data"]["odoo_version"], 18)
        self.assertEqual(conf["data"]["path"], os.path.join(self.wd, "config.conf"))
        # Les conseils de workers et de mémoire vont dans data.
        self.assertIn("gevent_unset", [f["code"] for f in conf["data"]["findings"]])

    def test_odoo_conf_refuse_est_un_fail(self):
        with FauxOdoo(routes_saines()) as serveur:
            self.config(serveur.port, "list_db = False\nworkers = 2\nworkers = 3\n")
            code, checks = self.lancer_json(serveur)
        self.assertEqual(code, hc.CODE_FAIL)
        conf = checks["odoo_conf"]
        self.assertEqual(conf["status"], "FAIL")
        # JSON en anglais, constat compris.
        self.assertIn("line 6, workers: Key given twice", conf["message"])
        self.assertIn("odoo_conf_check.py --file", conf["hint"])

    def test_odoo_conf_avertissement_est_un_attn(self):
        with FauxOdoo(routes_saines()) as serveur:
            self.config(serveur.port, "list_db = False # masque\n")
            code, checks = self.lancer_json(serveur)
        self.assertEqual(code, hc.CODE_OK)
        self.assertEqual(checks["odoo_conf"]["status"], "ATTN")

    def test_odoo_conf_version_du_checkout(self):
        """Le .odoo-version du dossier de l'unité l'emporte sur la version
        annoncée : gevent_port n'est pas typé en 15."""
        with open(os.path.join(self.wd, ".odoo-version"), "w") as f:
            f.write("15.0\n")
        with FauxOdoo(routes_saines()) as serveur:
            self.config(serveur.port, "list_db = False\ngevent_port = non\n")
            _code, checks = self.lancer_json(serveur)
        self.assertEqual(checks["odoo_conf"]["status"], "OK")
        self.assertEqual(checks["odoo_conf"]["data"]["odoo_version"], 15)

    def test_verifier_local_sans_odoo_conf(self):
        """L'API d'update_module ne relit pas la configuration : la
        mise à jour l'a validée avant l'arrêt."""
        with FauxOdoo(routes_saines()) as serveur:
            self.config(serveur.port)
            _version, resultats = hc.verifier_local(
                "127.0.0.1", serveur.port, "base1", None, 5, self.systeme()
            )
        self.assertNotIn("odoo_conf", [r.ident for r in resultats])

    def test_message_traduit_constat_compris(self):
        """En français, le constat cité est traduit dans le texte et reste
        anglais dans le JSON, quelle que soit la langue du poste."""
        from script.lib_ops import odoo_conf
        from script.todo import todo_i18n

        verification = odoo_conf.verifier_texte(
            "[options]\nworkers = 2\nworkers = 3\n", 18, chemin="/srv/e.conf"
        )
        resultat = hc.classer_odoo_conf(verification)
        self.assertEqual(resultat.statut, hc.FAIL)
        constat = verification.erreurs()[0]
        with mock.patch.object(todo_i18n, "_current_lang", "fr"):
            self.assertNotEqual(constat.decrire(hc.t), constat.decrire())
            self.assertIn(constat.decrire(hc.t), resultat.message(hc.t))
            self.assertIn(constat.decrire(), resultat.json()["message"])
            self.assertNotIn(constat.decrire(hc.t), resultat.json()["message"])


def ecrire_profil(cas, groupe, service="odoo-exemple.service", dossier=None):
    """Écrit `<dossier>/<service>.json` (version 1, groupe `health_check`
    = `groupe`), retiré à la fin du test `cas` ; rend son chemin."""
    chemin = os.path.join(dossier or DOSSIER_PROFILS, f"{service}.json")
    doc = {"version": 1, "service": service, "health_check": groupe}
    with open(chemin, "w", encoding="utf-8") as fichier:
        json.dump(doc, fichier)
    os.chmod(chemin, 0o644)
    cas.addCleanup(os.remove, chemin)
    return chemin


def analyser_muet(argv, **options):
    """`hc.analyser(argv)`, stderr avalé."""
    with contextlib.redirect_stderr(io.StringIO()):
        return hc.analyser(argv, **options)


class TestProfil(unittest.TestCase):
    """Le groupe `health_check` du profil : valeurs posées, ligne de
    commande gagnante, options exclues, origine affichée."""

    def test_valeurs_du_profil_appliquees(self):
        chemin = ecrire_profil(
            self,
            {
                "url": ["example.org", "http://example.net:8069"],
                "mail_domain": "example.org",
                "dkim_selector": "s1",
                "timeout": 4,
            },
        )
        args = analyser_muet(["--profile", chemin])
        self.assertEqual(
            [c.url for c in args.url],
            ["https://example.org", "http://example.net:8069"],
        )
        self.assertEqual(args.mail_domain, "example.org")
        self.assertEqual(args.dkim_selector, "s1")
        self.assertEqual(args.timeout, 4.0)
        self.assertEqual(args.profil.origine("timeout"), "profil")
        self.assertEqual(args.profil.origine("verbose"), "defaut")
        # Sans --local, aucun service n'est posé : valider refuserait
        # « --service requires --local ».
        self.assertIsNone(args.service)
        self.assertFalse(args.local)

    def test_la_ligne_de_commande_gagne(self):
        chemin = ecrire_profil(
            self, {"url": ["example.org", "example.com"], "timeout": 4}
        )
        args = analyser_muet(
            ["--profile", chemin, "--url", "example.net", "--timeout", "7"]
        )
        self.assertEqual([c.url for c in args.url], ["https://example.net"])
        self.assertEqual(args.timeout, 7.0)
        self.assertEqual(args.profil.origine("url"), "cli")
        self.assertEqual(args.profil.origine("timeout"), "cli")
        raisons = {e.cle: e.raison for e in args.profil.ecartees}
        self.assertEqual(
            raisons,
            {"health_check.url": "cli", "health_check.timeout": "cli"},
        )
        avertissements = "\n".join(args.profil.avertissements(hc.t))
        self.assertIn("2", avertissements)
        self.assertIn("--url", avertissements)

    def test_options_exclues_ignorees(self):
        chemin = ecrire_profil(
            self,
            {
                "url": ["example.org"],
                "local": True,
                "service": "odoo-autre.service",
                "json": True,
            },
        )
        args = analyser_muet(["--profile", chemin])
        self.assertFalse(args.local)
        self.assertFalse(args.json)
        self.assertIsNone(args.service)
        self.assertEqual(
            sorted(e.cle for e in args.profil.ecartees),
            [
                "health_check.json",
                "health_check.local",
                "health_check.service",
            ],
        )
        self.assertEqual({e.raison for e in args.profil.ecartees}, {"exclue"})

    def test_dkim_sans_domaine_ecarte_sans_refus(self):
        """`dkim_selector` dépend de `mail_domain` : sans lui, il est
        écarté avec un ATTN, et valider ne refuse pas."""
        chemin = ecrire_profil(
            self,
            {
                "url": ["example.org"],
                "mail_domain": "example.org",
                "dkim_selector": "s1",
            },
        )
        args = analyser_muet(["--profile", chemin, "--profile-unset", "mail-domain"])
        self.assertIsNone(args.mail_domain)
        self.assertIsNone(args.dkim_selector)
        raisons = {e.cle: e.raison for e in args.profil.ecartees}
        self.assertEqual(raisons["health_check.dkim_selector"], "dependance")

    def test_no_profile(self):
        ecrire_profil(self, {"url": ["example.org"]})
        args = analyser_muet(["--local", "--service", "odoo-exemple", "--no-profile"])
        self.assertFalse(args.profil.actif)
        self.assertEqual(args.url, [])
        args = analyser_muet(["--local", "--service", "odoo-exemple"])
        self.assertTrue(args.profil.actif)
        self.assertEqual([c.url for c in args.url], ["https://example.org"])

    def test_profile_et_local_posent_le_service(self):
        chemin = ecrire_profil(self, {"timeout": 4})
        args = analyser_muet(["--profile", chemin, "--local"])
        self.assertEqual(args.service, "odoo-exemple.service")
        self.assertEqual(args.timeout, 4.0)

    def test_valeur_invalide_rend_2(self):
        chemin = ecrire_profil(self, {"url": ["ftp://example.org"]})
        erreurs = io.StringIO()
        with (
            contextlib.redirect_stderr(erreurs),
            self.assertRaises(SystemExit) as fin,
        ):
            hc.analyser(["--profile", chemin])
        self.assertEqual(fin.exception.code, 2)
        self.assertIn("health_check.url", erreurs.getvalue())

    def test_sans_url_ni_local_refuse_apres_le_profil(self):
        """valider voit les valeurs posées : un profil sans URL, sans
        --local, laisse le refus d'usage."""
        chemin = ecrire_profil(self, {"timeout": 4})
        with (
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as fin,
        ):
            hc.analyser(["--profile", chemin])
        self.assertEqual(fin.exception.code, 2)

    def test_texte_affiche_l_origine_avant_les_sondes(self):
        with FauxOdoo(routes_saines()) as serveur:
            chemin = ecrire_profil(self, {"url": [serveur.url], "inconnue": 1})
            sortie = io.StringIO()
            systeme = FauxSysteme()
            with contextlib.redirect_stderr(io.StringIO()):
                code = hc.main(["--profile", chemin], systeme=systeme, flux=sortie)
        texte = sortie.getvalue()
        self.assertEqual(code, hc.CODE_OK, texte)
        ligne = hc.t("{option} {value} (profile)").format(
            option="--url", value=serveur.url
        )
        self.assertIn(chemin, texte)
        self.assertIn(ligne, texte)
        self.assertIn("health_check.inconnue", texte)
        self.assertLess(texte.index(ligne), texte.index("▶"))
        self.assertFalse([a for a in systeme.appels if a[:1] == ["systemctl"]])

    def test_json_porte_la_cle_profile_et_attn_sur_stderr(self):
        with FauxOdoo(routes_saines()) as serveur:
            chemin = ecrire_profil(
                self, {"url": [serveur.url], "timeout": 4, "json": True}
            )
            sortie, erreurs = io.StringIO(), io.StringIO()
            with contextlib.redirect_stderr(erreurs):
                hc.main(
                    ["--profile", chemin, "--json"],
                    systeme=FauxSysteme(),
                    flux=sortie,
                )
        resume = json.loads(sortie.getvalue())
        self.assertEqual(resume["profile"]["path"], chemin)
        self.assertEqual(
            resume["profile"]["values"],
            {"--url": [serveur.url], "--timeout": 4},
        )
        self.assertEqual(
            resume["profile"]["ignored"],
            [
                {
                    "key": "health_check.json",
                    "option": "--json",
                    "reason": "exclue",
                }
            ],
        )
        self.assertIn("[ATTN]", erreurs.getvalue())
        self.assertIn("health_check.json", erreurs.getvalue())


R452 = (
    "Mail delivery failed via SMTP server 'None'.\n"
    "SMTPDataError: (452, b'4.4.5 Maximum number of messages per session"
    " exceeded')"
)


def echec_courriel(mid, destinataires, raison):
    return {
        "id": mid,
        "date": 1772366400,
        "subject": "Rappel",
        "recipients": destinataires,
        "reason": raison,
        "failure_type": None,
        "model": None,
        "res_id": None,
    }


class TestLimiteDeSession(unittest.TestCase):
    """`mail_session_limit` en `--local` : la requête en lecture seule de
    mail_retry, un FAIL sans adresse, SKIP quand PostgreSQL ne se lit pas,
    rien avec `--mail-days 0`."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.wd = d.name
        with open(os.path.join(self.wd, "run.sh"), "w") as f:
            f.write("#!/bin/bash\n")

    def lancer(self, serveur, *options, root=True, psql=None, systeme=None, extra=""):
        with open(os.path.join(self.wd, "config.conf"), "w") as f:
            f.write(
                f"[options]\nhttp_port = {serveur.port}\n"
                "db_name = exemple_db\nlist_db = False\n" + extra
            )
        systeme = systeme or FauxSysteme()
        systeme.wd = self.wd
        systeme.euid_valeur = 0 if root else 1000
        if psql is not None:
            systeme.psql = psql
        sortie = io.StringIO()
        code = hc.main(
            ["--local", "--service", "erplibre_demo", "--json"] + list(options),
            systeme=systeme,
            flux=sortie,
        )
        resume = json.loads(sortie.getvalue())
        checks = {c["id"]: c for c in resume["checks"]}
        return code, checks, systeme, sortie.getvalue()

    def reponse(self, echecs, lot=None):
        donnees = {"batch_size": lot, "failures": echecs, "servers": None}
        return 0, json.dumps(donnees) + "\n", ""

    def test_limite_atteinte_est_un_fail_sans_adresse(self):
        echecs = [
            echec_courriel(1, "a@example.org, b@example.org, c@example.org", R452),
            echec_courriel(2, "d@example.org", "SMTPDataError: (421, b'x')"),
        ]
        with FauxOdoo(routes_saines()) as serveur:
            code, checks, systeme, texte = self.lancer(
                serveur, "--mail-days", "3", psql=self.reponse(echecs, "50")
            )
        self.assertEqual(code, hc.CODE_FAIL)
        limite = checks["mail_session_limit"]
        self.assertEqual(limite["status"], "FAIL")
        self.assertEqual(
            limite["data"],
            {
                "days": 3,
                "failed": 2,
                "session_limit": 1,
                "batch_size": "50",
                "largest_group": 3,
                "at_least": False,
            },
        )
        self.assertNotIn("@", texte)
        (requete,) = systeme.requetes
        sql = requete["argv"][-1]
        self.assertIn("interval '3 days'", sql)
        self.assertIn("default_transaction_read_only=on", requete["env"]["PGOPTIONS"])
        self.assertIn("exemple_db", requete["argv"])

    def test_sans_refus_ok(self):
        with FauxOdoo(routes_saines()) as serveur:
            code, checks, _s, _t = self.lancer(serveur, psql=self.reponse([]))
        self.assertEqual(code, hc.CODE_OK)
        self.assertEqual(checks["mail_session_limit"]["status"], "OK")
        self.assertEqual(checks["mail_session_limit"]["data"]["days"], 7)

    def test_skip_quand_la_base_ne_se_lit_pas(self):
        with FauxOdoo(routes_saines()) as serveur:
            code, checks, _s, _t = self.lancer(serveur)
            self.assertEqual(code, hc.CODE_OK)
            self.assertEqual(checks["mail_session_limit"]["status"], "SKIP")
            # Ni root ni le compte de l'unité, sudo refusé : rien n'est lu.
            code, checks, systeme, _t = self.lancer(
                serveur, root=False, psql=self.reponse([])
            )
        self.assertEqual(checks["mail_session_limit"]["status"], "SKIP")
        self.assertEqual(systeme.requetes, [])
        self.assertIn("demo", checks["mail_session_limit"]["message"])

    def test_zero_desactive(self):
        with FauxOdoo(routes_saines()) as serveur:
            _code, checks, systeme, _t = self.lancer(
                serveur, "--mail-days", "0", psql=self.reponse([])
            )
        self.assertNotIn("mail_session_limit", checks)
        self.assertEqual(systeme.requetes, [])

    def test_message_traduit_groupe_coupe(self):
        echec = hc.mail_retry.Echec(echec_courriel(1, "x" * 290 + "@example.org", R452))
        from script.todo import todo_i18n

        resultat = hc.classer_limite_session([echec], None, 7)
        self.assertEqual(resultat.statut, hc.FAIL)
        self.assertEqual(resultat.valeurs["recipients"], "≥1")
        modele = (
            "{count} mail(s) refused by the per-session limit of the SMTP"
            " server in the last {days} day(s); largest recipient group:"
            " {recipients}; mail.session.batch.size: {value}."
        )
        for langue in ("fr", "en"):
            with (
                self.subTest(langue=langue),
                mock.patch.object(todo_i18n, "_current_lang", langue),
            ):
                self.assertEqual(
                    resultat.message(hc.t),
                    hc.t(modele).format(
                        count=1, days=7, recipients="≥1", value=hc.t("unset")
                    ),
                )
                # JSON reste en anglais, lot brut dans `data`.
                self.assertIn("unset", resultat.json()["message"])
                self.assertIsNone(resultat.json()["data"]["batch_size"])
        with mock.patch.object(todo_i18n, "_current_lang", "fr"):
            self.assertNotIn("unset", resultat.message(hc.t))
        lu = hc.classer_limite_session([], "50", 7)
        self.assertIn("50", lu.message(hc.t))
        self.assertIn("50", lu.json()["message"])

    def test_mot_de_passe_de_base_avec_sudo_seul(self):
        """sudo possible, mot de passe de base dans la configuration : le
        SKIP nomme le mot de passe, pas un sudo manquant."""

        class AvecSudo(FauxSysteme):
            def lanceur(self, argv, timeout=60):
                if argv[:4] == ["setsid", "-w", "sudo", "-n"]:
                    self.appels.append(list(argv))
                    return 0, ""
                return super().lanceur(argv, timeout)

        with FauxOdoo(routes_saines()) as serveur:
            _code, checks, systeme, _t = self.lancer(
                serveur,
                root=False,
                psql=self.reponse([]),
                systeme=AvecSudo(),
                extra="db_password = mdp-invente\n",
            )
        limite = checks["mail_session_limit"]
        self.assertEqual(limite["status"], "SKIP")
        self.assertIn(["setsid", "-w", "sudo", "-n"], [a[:4] for a in systeme.appels])
        self.assertEqual(
            limite["message"],
            # `--json` garde le modèle anglais, quelle que soit la langue.
            (
                "Mails not read: the configuration has a database password,"
                " which sudo cannot pass without showing it: run as root or"
                " as {user}."
            ).format(user="demo"),
        )
        self.assertNotIn("mdp-invente", json.dumps(checks))
        self.assertEqual(systeme.requetes, [])

    def lancer_avec_profil(self, jours):
        ecrire_profil(self, {"mail_days": jours}, service="erplibre_demo.service")
        with FauxOdoo(routes_saines()) as serveur:
            _code, checks, systeme, _t = self.lancer(serveur, psql=self.reponse([]))
        return checks, systeme

    def test_fenetre_du_profil(self):
        """`health_check.mail_days` du profil fixe la fenêtre de la
        requête."""
        checks, systeme = self.lancer_avec_profil(3)
        (requete,) = systeme.requetes
        self.assertIn("interval '3 days'", requete["argv"][-1])
        self.assertEqual(checks["mail_session_limit"]["data"]["days"], 3)

    def test_fenetre_du_profil_a_zero(self):
        """`health_check.mail_days` à 0 dans le profil retire la
        vérification."""
        checks, systeme = self.lancer_avec_profil(0)
        self.assertNotIn("mail_session_limit", checks)
        self.assertEqual(systeme.requetes, [])


class TestProfilDevine(unittest.TestCase):
    """`--local` sans `--service` : le profil de l'unité devinée, qui
    sert aussi à la détection sans second appel à systemctl."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.wd = d.name
        with open(os.path.join(self.wd, "run.sh"), "w") as f:
            f.write("#!/bin/bash\n")

    def systeme(self):
        class Devinette(FauxSysteme):
            def lanceur(self, argv, timeout=60):
                if argv[:2] == ["systemctl", "list-units"]:
                    self.appels.append(list(argv))
                    return 0, ("odoo-exemple.service loaded active running Odoo\n")
                return super().lanceur(argv, timeout)

        systeme = Devinette()
        systeme.wd = self.wd
        return systeme

    def test_unite_devinee_reprise(self):
        ecrire_profil(self, {"timeout": 4})
        systeme = self.systeme()
        with FauxOdoo(routes_saines()) as serveur:
            with open(os.path.join(self.wd, "config.conf"), "w") as f:
                f.write(
                    f"[options]\nhttp_port = {serveur.port}\n"
                    "db_name = exemple_db\nlist_db = False\n"
                )
            sortie = io.StringIO()
            with contextlib.redirect_stderr(io.StringIO()):
                code = hc.main(["--local", "--json"], systeme=systeme, flux=sortie)
        self.assertEqual(code, hc.CODE_OK, sortie.getvalue())
        resume = json.loads(sortie.getvalue())
        self.assertEqual(resume["profile"]["values"], {"--timeout": 4})
        self.assertEqual(resume["targets"][0]["kind"], "local")
        listes = [a for a in systeme.appels if a[1:2] == ["list-units"]]
        self.assertEqual(len(listes), 1)

    def test_analyser_seul_ne_devine_pas(self):
        ecrire_profil(self, {"timeout": 4})
        args = analyser_muet(["--local"])
        self.assertFalse(args.profil.actif)
        self.assertEqual(args.timeout, hc.DELAI_PAR_DEFAUT)


class TestMessages(unittest.TestCase):
    def test_traduction_qui_nomme_une_valeur_absente(self):
        resultat = hc.Resultat("x", hc.OK, "a {absent} b")
        self.assertEqual(resultat.message(), "a {absent} b")

    def test_json_en_anglais(self):
        resultat = hc.Resultat(
            "x", hc.ATTN, "Login page: HTTP {status}.", {"status": 500}
        )
        resultat.cible = "https://example.org"
        self.assertEqual(resultat.json()["message"], "Login page: HTTP 500.")


class TestConnectTo(unittest.TestCase):
    """`--connect-to HOTE[:PORT]` (HC-19) : les connexions vers le nom de
    l'URL partent vers l'adresse donnée ; l'en-tête Host, le SNI et le
    certificat gardent le nom public. Refusé sans URL."""

    def lancer(self, *argv):
        sortie, erreurs = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            try:
                code = hc.main(list(argv), systeme=FauxSysteme(), flux=sortie)
            except SystemExit as fin:
                code = fin.code
        return code, sortie.getvalue(), erreurs.getvalue()

    def test_refused_without_url(self):
        code, _sortie, erreurs = self.lancer("--local", "--connect-to", "127.0.0.1")
        self.assertEqual(code, hc.CODE_REFUS)
        self.assertIn(hc.t("--connect-to requires --url."), erreurs)
        code, _sortie, _erreurs = self.lancer(
            "--url", "https://www.example.org", "--connect-to", "a b"
        )
        self.assertEqual(code, hc.CODE_REFUS)

    def test_the_whole_run_goes_to_the_address(self):
        with FauxOdoo(routes_saines()) as serveur:
            url = f"http://odoo.example.org:{serveur.port}"
            code, texte, _erreurs = self.lancer(
                "--url", url, "--connect-to", "127.0.0.1"
            )
            requetes = serveur.requetes
        self.assertEqual(code, hc.CODE_OK, texte)
        self.assertTrue(requetes)
        self.assertEqual(
            {r.entetes.get("host") for r in requetes},
            {f"odoo.example.org:{serveur.port}"},
        )
        self.assertIn(
            hc.t("Connected to {address}, name kept for Host and TLS").format(
                address="127.0.0.1"
            ),
            texte,
        )

    def test_tls_keeps_the_public_name(self):
        """Le certificat est demandé à l'adresse donnée, avec le SNI et la
        vérification sur le nom de l'URL."""
        from script.lib_ops import connect_to

        connexions, noms = [], []

        class FausseConnexion:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        class FauxTls(FausseConnexion):
            def getpeercert(self, binary_form=False):
                return {"notAfter": "Jun  1 00:00:00 2030 GMT"}

        def creer(adresse, timeout=None):
            connexions.append(adresse)
            return FausseConnexion()

        def envelopper(contexte, brut, server_hostname=None):
            noms.append((server_hostname, contexte.check_hostname))
            return FauxTls()

        systeme = hc.Systeme()
        systeme.detour = connect_to.Detour(
            "192.0.2.10", 8443, {"odoo.example.org": 443}
        )
        with (
            mock.patch.object(hc.socket, "create_connection", creer),
            mock.patch.object(ssl.SSLContext, "wrap_socket", envelopper),
        ):
            systeme.certificat("odoo.example.org", 443, 5)
            systeme.certificat("autre.example.net", 443, 5)
        self.assertEqual(connexions, [("192.0.2.10", 8443), ("autre.example.net", 443)])
        self.assertEqual(
            noms, [("odoo.example.org", True), ("autre.example.net", True)]
        )

    def test_profile_value_needs_an_url(self):
        """`connect_to` du profil n'est retenu qu'avec une URL : seul, il
        est écarté, et `--local` reste valide."""
        chemin = ecrire_profil(self, {"connect_to": "127.0.0.1"})
        args = analyser_muet(["--local", "--profile", chemin])
        self.assertIsNone(args.connect_to)
        args = analyser_muet(["--url", "https://www.example.org", "--profile", chemin])
        self.assertEqual(args.connect_to, "127.0.0.1")


class SystemeBases(FauxSysteme):
    """psql de théâtre par requête : la liste des bases, puis les modules
    installés de chacune (`installes` : {base: noms}, None pour une base
    sans `ir_module_module`)."""

    def __init__(self, installes):
        super().__init__()
        self.installes = installes

    def requete(self, argv, env, delai=0):
        self.requetes.append({"argv": list(argv), "env": env})
        sql = argv[-1]
        base = argv[argv.index("-d") + 1]
        if sql == hc.postgres.REQUETE_BASES:
            return 0, "".join(f"{nom}\n" for nom in self.installes), ""
        if sql == hc.postgres.REQUETE_MODULES_CHARGES:
            noms = self.installes.get(base)
            if noms is None:
                return 1, "", 'ERROR: relation "ir_module_module" absente'
            modules = {nom: "18.0.1.0" for nom in noms}
            return 0, json.dumps({"modules": modules}) + "\n", ""
        return 2, "", "requête inattendue"


class TestAddonsPath(unittest.TestCase):
    """`addons_path` en `--local` : dossiers sans module installé, lus en
    lecture seule ; rien n'est écrit. Arbre et bases inventés."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.wd = d.name
        with open(os.path.join(self.wd, "run.sh"), "w") as f:
            f.write("#!/bin/bash\n")
        self.chemins = {}
        for dossier, modules in (
            ("noyau", ("web",)),
            ("depot_a", ("module_a1", "module_a2")),
            ("depot_b", ("module_b1",)),
            ("vide", ()),
        ):
            chemin = os.path.join(self.wd, dossier)
            os.makedirs(chemin)
            for module in modules:
                os.makedirs(os.path.join(chemin, module))
                with open(os.path.join(chemin, module, "__manifest__.py"), "w") as f:
                    f.write("{}")
            self.chemins[dossier] = chemin

    def lancer(self, serveur, installes, extra="", db_name="exemple_db"):
        valeur = ",".join(self.chemins[n] for n in sorted(self.chemins))
        with open(os.path.join(self.wd, "config.conf"), "w") as f:
            f.write(
                f"[options]\nhttp_port = {serveur.port}\nlist_db = False\n"
                f"addons_path = {valeur}\n" + extra
            )
            if db_name:
                f.write(f"db_name = {db_name}\n")
        systeme = SystemeBases(installes)
        systeme.wd = self.wd
        systeme.euid_valeur = 0
        avant = sorted(os.listdir(self.wd))
        sortie = io.StringIO()
        code = hc.main(
            ["--local", "--service", "erplibre_demo", "--json"],
            systeme=systeme,
            flux=sortie,
        )
        self.assertEqual(sorted(os.listdir(self.wd)), avant)
        checks = {c["id"]: c for c in json.loads(sortie.getvalue())["checks"]}
        return code, checks.get("addons_path"), systeme

    def test_dossiers_sans_module_installe_attn(self):
        with FauxOdoo(routes_saines()) as serveur:
            code, verdict, systeme = self.lancer(
                serveur, {"exemple_db": ["base", "web", "module_a1"]}
            )
        self.assertEqual(code, hc.CODE_OK)
        self.assertEqual(verdict["status"], "ATTN")
        self.assertEqual(
            verdict["data"]["unused_paths"],
            [self.chemins["depot_b"], self.chemins["vide"]],
        )
        self.assertEqual(verdict["data"]["unused_modules"], 1)
        self.assertEqual(verdict["data"]["databases"], ["exemple_db"])
        self.assertIn("--trim", verdict["hint"])
        (requete,) = [
            r
            for r in systeme.requetes
            if r["argv"][-1] == hc.postgres.REQUETE_MODULES_CHARGES
        ]
        self.assertIn("default_transaction_read_only=on", requete["env"]["PGOPTIONS"])

    def test_chaque_dossier_porte_un_module_installe(self):
        installes = ["base", "web", "module_a1", "module_b1"]
        with FauxOdoo(routes_saines()) as serveur:
            _code, verdict, _s = self.lancer(serveur, {"exemple_db": installes})
            # Un dossier vide reste inutile : sans lui, OK.
            os.rmdir(self.chemins.pop("vide"))
            _code, verdict, _s = self.lancer(serveur, {"exemple_db": installes})
        self.assertEqual(verdict["status"], "OK")
        self.assertFalse(verdict["data"]["preload"])

    def test_sans_db_name_chaque_base_d_odoo_du_serveur(self):
        installes = {
            "postgres": None,
            "base_un": ["base", "module_a1"],
            "autre_appli": None,
            "base_deux": ["base", "module_b1"],
        }
        with FauxOdoo(routes_saines()) as serveur:
            _code, verdict, systeme = self.lancer(serveur, installes, db_name="")
        self.assertEqual(verdict["status"], "ATTN")
        self.assertEqual(verdict["data"]["unused_paths"], [self.chemins["vide"]])
        self.assertEqual(verdict["data"]["databases"], ["base_deux", "base_un"])
        bases = [r["argv"][r["argv"].index("-d") + 1] for r in systeme.requetes]
        self.assertNotIn("postgres", bases[1:])

    def test_dbfilter_chaque_base_meme_avec_db_name(self):
        """Avec `dbfilter`, Odoo sert toute base qui lui répond, quel que
        soit `db_name` : chaque base d'Odoo du serveur est lue."""
        installes = {
            "exemple_db": ["base", "web", "module_a1"],
            "exemple_db2": ["base", "module_b1"],
        }
        for extra in ("dbfilter = ^exemple_db.*$\n", "dbfilter = %d\n"):
            with (
                self.subTest(extra=extra),
                FauxOdoo(routes_saines()) as serveur,
            ):
                _code, verdict, _s = self.lancer(serveur, installes, extra)
                self.assertEqual(
                    verdict["data"]["databases"], ["exemple_db", "exemple_db2"]
                )
                self.assertEqual(
                    verdict["data"]["unused_paths"], [self.chemins["vide"]]
                )
        with FauxOdoo(routes_saines()) as serveur:
            _code, verdict, _s = self.lancer(serveur, installes, "dbfilter = False\n")
        self.assertEqual(verdict["data"]["databases"], ["exemple_db"])

    def test_modules_charges_par_odoo_comptent_comme_installes(self):
        """Odoo charge à chaque démarrage un module à désinstaller tant que
        la désinstallation n'est pas appliquée, et la prochaine mise à jour
        charge un module à installer : leur dossier reste."""
        requete = hc.postgres.REQUETE_MODULES_CHARGES
        for etat in ("installed", "to upgrade", "to remove", "to install"):
            with self.subTest(etat=etat):
                self.assertIn(f"'{etat}'", requete)

    def test_module_installe_introuvable_attn(self):
        with FauxOdoo(routes_saines()) as serveur:
            _code, verdict, _s = self.lancer(
                serveur, {"exemple_db": ["base", "web", "module_disparu"]}
            )
        self.assertEqual(verdict["status"], "ATTN")
        self.assertEqual(verdict["data"]["installed_not_found"], ["module_disparu"])

    def test_base_illisible_skip(self):
        with FauxOdoo(routes_saines()) as serveur:
            _code, verdict, _s = self.lancer(serveur, {"exemple_db": None})
        self.assertEqual(verdict["status"], "SKIP")
        self.assertIn("exemple_db", verdict["message"])

    def test_sans_addons_path_rien_a_juger(self):
        with FauxOdoo(routes_saines()) as serveur:
            with open(os.path.join(self.wd, "config.conf"), "w") as f:
                f.write(f"[options]\nhttp_port = {serveur.port}\n")
            systeme = SystemeBases({})
            systeme.wd = self.wd
            sortie = io.StringIO()
            hc.main(
                ["--local", "--service", "erplibre_demo", "--json"],
                systeme=systeme,
                flux=sortie,
            )
        ids = [c["id"] for c in json.loads(sortie.getvalue())["checks"]]
        self.assertNotIn("addons_path", ids)
        self.assertEqual(systeme.requetes, [])

    def test_prechargement_actif_et_message_traduit(self):
        from script.todo import todo_i18n

        prechargement = hc.addons_path.PRECHARGEMENT
        os.makedirs(os.path.join(self.chemins["noyau"], prechargement))
        with open(
            os.path.join(self.chemins["noyau"], prechargement, "__manifest__.py"),
            "w",
        ) as f:
            f.write("{}")
        os.rmdir(self.chemins.pop("vide"))
        with FauxOdoo(routes_saines()) as serveur:
            _code, verdict, _s = self.lancer(
                serveur,
                {"exemple_db": ["base", "web", "module_a1", "module_b1"]},
                extra=f"server_wide_modules = base,web,{prechargement}\n",
            )
        self.assertEqual(verdict["status"], "OK")
        self.assertTrue(verdict["data"]["preload"])
        analyse = hc.addons_path.analyser(
            self.chemins["noyau"],
            self.wd,
            {"base"},
            ["base", "web", prechargement],
        )
        resultat = hc.classer_addons_path(analyse, ["exemple_db"], 18)
        modele = (
            "Each of the {paths} addons_path directories holds an installed"
            " module; static folders listed once at start (server-wide"
            " {module})."
        )
        for langue in ("fr", "en"):
            with (
                self.subTest(langue=langue),
                mock.patch.object(todo_i18n, "_current_lang", langue),
            ):
                self.assertEqual(
                    resultat.message(hc.t),
                    hc.t(modele).format(paths=1, module=prechargement),
                )

    def test_conseil_vise_l_unite_quand_elle_passe_les_options(self):
        """`--addons-path` ou `--load` de l'unité l'emportent sur le
        fichier, et `--trim` ou `--preload` les refusent : le conseil vise
        alors l'ExecStart de l'unité."""
        prechargement = hc.addons_path.PRECHARGEMENT
        os.makedirs(os.path.join(self.chemins["noyau"], prechargement))
        with open(
            os.path.join(self.chemins["noyau"], prechargement, "__manifest__.py"),
            "w",
        ) as f:
            f.write("{}")
        inutiles = hc.addons_path.analyser(
            ",".join(self.chemins.values()),
            self.wd,
            {"base", "web"},
            ["base", "web"],
        )
        resultat = hc.classer_addons_path(inutiles, [], 18, "argv", "config")
        self.assertEqual(
            resultat.conseil(hc.t),
            hc.t(
                "Remove them from the --addons-path of the unit's ExecStart,"
                " which wins over the configuration file that"
                " odoo_conf_check.py --trim edits."
            ),
        )
        resultat = hc.classer_addons_path(inutiles, [], 18, "config", "argv")
        self.assertNotIn("--preload", resultat.conseil(hc.t))
        utiles = hc.addons_path.analyser(
            self.chemins["noyau"], self.wd, {"base"}, ["base", "web"]
        )
        resultat = hc.classer_addons_path(utiles, [], 18, "config", "argv")
        self.assertEqual(resultat.statut, hc.OK)
        self.assertEqual(
            resultat.conseil(hc.t),
            hc.t(
                "List the static folders once at start: add {module} to the"
                " --load of the unit's ExecStart."
            ).format(module=prechargement),
        )
        self.assertIn("--preload", hc.classer_addons_path(utiles, [], 18).conseil(hc.t))

    def test_conseil_du_prechargement_seulement_des_odoo_16(self):
        prechargement = hc.addons_path.PRECHARGEMENT
        os.makedirs(os.path.join(self.chemins["noyau"], prechargement))
        with open(
            os.path.join(self.chemins["noyau"], prechargement, "__manifest__.py"),
            "w",
        ) as f:
            f.write("{}")
        analyse = hc.addons_path.analyser(
            ",".join(self.chemins.values()),
            self.wd,
            {"base", "web"},
            ["base", "web"],
        )
        self.assertIn("--preload", hc.classer_addons_path(analyse, [], 16).conseil())
        self.assertNotIn("--preload", hc.classer_addons_path(analyse, [], 15).conseil())


class TestCadreEtOauth(unittest.TestCase):
    """`frame_headers` et `oauth_redirect`, jugés sur ce que le proxy
    laisse passer de /web/login. Hôtes et fournisseur inventés."""

    def lancer(self, routes, *options, url=None):
        sortie = io.StringIO()
        with FauxOdoo(routes) as serveur:
            with contextlib.redirect_stderr(io.StringIO()):
                code = hc.main(
                    ["--url", url or serveur.url, "--json"] + list(options),
                    systeme=FauxSysteme(),
                    flux=sortie,
                )
        resume = json.loads(sortie.getvalue())
        return code, {c["id"]: c for c in resume["checks"]}

    def test_entetes_de_cadre(self):
        for entetes, attendu in (
            ({"x_frame_options": "SAMEORIGIN"}, hc.OK),
            ({"content_security_policy": "frame-ancestors 'self'"}, hc.OK),
            (
                {
                    "content_security_policy": (
                        "default-src 'self'; frame-ancestors 'none'"
                    )
                },
                hc.OK,
            ),
            ({"content_security_policy": "default-src 'self'"}, hc.ATTN),
            ({}, hc.ATTN),
        ):
            with self.subTest(entetes=entetes):
                resultat = hc.classer_cadre(rep(200, **entetes))
                self.assertEqual(resultat.statut, attendu)
        resultat = hc.classer_cadre(
            rep(200, content_security_policy="frame-ancestors 'self'")
        )
        self.assertEqual(
            resultat.message(),
            "Login page: framing restricted (frame-ancestors 'self').",
        )
        self.assertIn("proxy_hide_header", hc.classer_cadre(rep(200)).conseil())

    def test_proxy_qui_retire_les_entetes(self):
        routes = routes_saines()
        routes["/web/login"] = (200, {}, "<html>login</html>")
        code, checks = self.lancer(routes)
        self.assertEqual(checks["frame_headers"]["status"], "ATTN")
        self.assertEqual(code, hc.CODE_OK)
        _code, checks = self.lancer(routes_saines())
        self.assertEqual(checks["frame_headers"]["status"], "OK")
        self.assertNotIn("oauth_redirect", checks)

    def test_skip_en_local_et_sans_200(self):
        cible = hc.cible_locale("127.0.0.1", 8069)
        (resultat,) = hc.verifier_cadre_et_oauth(cible, rep(200))
        self.assertEqual(resultat.statut, hc.SKIP)
        cible = hc.normaliser_url("https://erp.example.org")
        (resultat,) = hc.verifier_cadre_et_oauth(cible, rep(502))
        self.assertEqual(resultat.statut, hc.SKIP)

    def test_liens_oauth(self):
        corps = (
            '<a href="https://accounts.example.org/auth?client_id=x&amp;'
            "redirect_uri=https%3A%2F%2Ferp.example.org%2Fauth_oauth%2Fsignin"
            '&amp;scope=openid">A</a>'
            "<a href='/web/reset_password'>R</a>"
            '<a href="https://id.example.net/?redirect_uri=https%3A%2F%2Ferp'
            '.example.org%2Fautre">B</a>'
        )
        self.assertEqual(
            hc.liens_oauth(corps),
            ["https://erp.example.org/auth_oauth/signin"],
        )
        self.assertEqual(hc.liens_oauth("<html>login</html>"), [])

    def test_verdict_oauth(self):
        cible = hc.normaliser_url("https://erp.example.org")
        self.assertIsNone(hc.classer_oauth([], cible))
        for uri, attendu in (
            ("https://erp.example.org/auth_oauth/signin", hc.OK),
            ("https://ERP.example.org:443/auth_oauth/signin", hc.OK),
            ("http://erp.example.org/auth_oauth/signin", hc.FAIL),
            ("http://127.0.0.1:8069/auth_oauth/signin", hc.FAIL),
            ("https://erp.example.org:8443/auth_oauth/signin", hc.FAIL),
            ("https://autre.example.org/auth_oauth/signin", hc.FAIL),
            ("https://erp.example.org:x/auth_oauth/signin", hc.FAIL),
        ):
            with self.subTest(uri=uri):
                self.assertEqual(hc.classer_oauth([uri], cible).statut, attendu)
        resultat = hc.classer_oauth(["http://127.0.0.1:8069/auth_oauth/signin"], cible)
        self.assertIn("proxy_mode", resultat.conseil())
        self.assertEqual(
            resultat.donnees["expected"],
            "https://erp.example.org/auth_oauth/signin",
        )

    def test_verdict_oauth_d_apres_l_url_finale(self):
        """Une --url en http que le proxy fait passer en https : la page
        vient de https, le redirect_uri d'Odoo aussi."""
        cible = hc.normaliser_url("http://erp.example.org")
        uri = "https://erp.example.org/auth_oauth/signin"
        finale = "https://erp.example.org/web/login"
        self.assertEqual(hc.classer_oauth([uri], cible).statut, hc.FAIL)
        resultat = hc.classer_oauth([uri], cible, finale)
        self.assertEqual(resultat.statut, hc.OK)
        self.assertEqual(resultat.donnees["expected"], uri)
        self.assertEqual(
            hc.classer_oauth(
                ["http://erp.example.org/auth_oauth/signin"], cible, finale
            ).statut,
            hc.FAIL,
        )

    def test_parcours_http_redirige_vers_https(self):
        cible = hc.normaliser_url("http://erp.example.org")
        corps = (
            '<a href="https://accounts.example.org/auth?client_id=x&amp;'
            "redirect_uri=https%3A%2F%2Ferp.example.org%2Fauth_oauth%2Fsignin"
            '&amp;scope=openid">A</a>'
        )
        systeme = FauxSysteme()
        systeme.reponses = {
            "http://erp.example.org/web/login": rep(
                301, location="https://erp.example.org/web/login"
            ),
            "https://erp.example.org/web/login": rep(
                200, corps, x_frame_options="DENY"
            ),
        }
        resultats = hc.verifier_cible(cible, systeme, 5)
        oauth = {r.ident: r for r in resultats}["oauth_redirect"]
        self.assertEqual(oauth.statut, hc.OK, oauth.message())

    def test_parcours_avec_le_faux_odoo(self):
        """Le faux Odoo bâtit le redirect_uri sur l'en-tête Host reçu :
        juste pour l'URL sondée, faux quand la racine est fixée ailleurs
        (proxy_mode absent derrière un proxy)."""
        routes = routes_saines()
        routes["/web/login"] = connexion_oauth()
        code, checks = self.lancer(routes)
        self.assertEqual(checks["oauth_redirect"]["status"], "OK")
        self.assertEqual(code, hc.CODE_OK)
        routes["/web/login"] = connexion_oauth("http://192.0.2.10:8069/")
        code, checks = self.lancer(routes)
        self.assertEqual(checks["oauth_redirect"]["status"], "FAIL")
        self.assertIn("192.0.2.10", checks["oauth_redirect"]["message"])
        self.assertEqual(code, hc.CODE_FAIL)

    def test_la_cible_locale_ne_juge_pas_l_oauth(self):
        routes = routes_saines()
        routes["/web/login"] = connexion_oauth("https://erp.example.org/")
        with FauxOdoo(routes) as serveur:
            _version, resultats = hc.verifier_local(
                "127.0.0.1", serveur.port, systeme=FauxSysteme()
            )
        idents = {r.ident: r.statut for r in resultats}
        self.assertNotIn("oauth_redirect", idents)
        self.assertEqual(idents["frame_headers"], hc.SKIP)

    def test_messages_traduits(self):
        from script.todo import todo_i18n

        cible = hc.normaliser_url("https://erp.example.org")
        resultat = hc.classer_oauth(["http://192.0.2.10/auth_oauth/signin"], cible)
        for langue in ("fr", "en"):
            with self.subTest(langue=langue):
                with mock.patch.object(todo_i18n, "_current_lang", langue):
                    attendu = hc.t(
                        "OAuth link: redirect_uri {uri} instead of {expected}."
                    ).format(
                        uri="http://192.0.2.10/auth_oauth/signin",
                        expected="https://erp.example.org/auth_oauth/signin",
                    )
                    self.assertEqual(resultat.message(hc.t), attendu)
        self.assertIn("instead of", resultat.json()["message"])


PAGE_ASSETS = (
    '<html><link rel="stylesheet"'
    ' href="/web/assets/1a2b/web.assets_frontend.min.css"/>'
    '<script src="/web/assets/1a2b/web.assets_frontend_lazy.min.js"></script>'
    '<img src="/web/content/42/photo.png"/></html>'
)


class TestAssets(unittest.TestCase):
    """`assets` (`--assets`) : chaque paquet cité par /web/login."""

    def lancer(self, routes, *options):
        sortie = io.StringIO()
        with FauxOdoo(routes) as serveur:
            with contextlib.redirect_stderr(io.StringIO()):
                code = hc.main(
                    ["--url", serveur.url, "--json"] + list(options),
                    systeme=FauxSysteme(),
                    flux=sortie,
                )
            chemins = serveur.chemins()
        resume = json.loads(sortie.getvalue())
        return code, {c["id"]: c for c in resume["checks"]}, chemins

    def routes(self, css=(200, {}, "a{}"), js=(200, {}, "1;")):
        routes = routes_saines()
        routes["/web/login"] = (200, dict(ENTETES_CONNEXION), PAGE_ASSETS)
        routes["/web/assets/1a2b/web.assets_frontend.min.css"] = css
        routes["/web/assets/1a2b/web.assets_frontend_lazy.min.js"] = js
        return routes

    def test_facultatif(self):
        _code, checks, chemins = self.lancer(self.routes())
        self.assertNotIn("assets", checks)
        self.assertFalse([c for c in chemins if c.startswith("/web/assets")])

    def test_paquets_sains(self):
        code, checks, chemins = self.lancer(self.routes(), "--assets")
        self.assertEqual(code, hc.CODE_OK)
        self.assertEqual(checks["assets"]["status"], "OK")
        self.assertEqual(checks["assets"]["data"]["cited"], 2)
        # Une pièce jointe de /web/content n'est pas un paquet.
        self.assertNotIn("/web/content/42/photo.png", chemins)

    def test_paquet_en_echec(self):
        for css in ((500, {}, "erreur"), (404, {}, "absent")):
            with self.subTest(statut=css[0]):
                code, checks, _ = self.lancer(self.routes(css=css), "--assets")
                self.assertEqual(code, hc.CODE_FAIL)
                verdict = checks["assets"]
                self.assertEqual(verdict["status"], "FAIL")
                self.assertIn("web.assets_frontend.min.css", verdict["message"])
                self.assertIn(str(css[0]), verdict["message"])

    def test_redirection_suivie_sur_le_meme_hote(self):
        routes = self.routes(
            css=(
                301,
                {"Location": "/web/assets/3c4d/web.assets_frontend.min.css"},
                "",
            )
        )
        routes["/web/assets/3c4d/web.assets_frontend.min.css"] = (
            200,
            {},
            "a{}",
        )
        _code, checks, _ = self.lancer(routes, "--assets")
        self.assertEqual(checks["assets"]["status"], "OK")

    def test_skip(self):
        routes = routes_saines()
        _code, checks, _ = self.lancer(routes, "--assets")
        self.assertEqual(checks["assets"]["status"], "SKIP")
        routes["/web/login"] = (502, {}, "")
        _code, checks, _ = self.lancer(routes, "--assets")
        self.assertEqual(checks["assets"]["status"], "SKIP")
        routes = self.routes(css=(303, {"Location": "/web/database/selector"}, ""))
        _code, checks, _ = self.lancer(routes, "--assets")
        self.assertEqual(checks["assets"]["status"], "SKIP")

    def test_le_nombre_de_paquets_est_borne(self):
        page = "".join(
            f'<script src="/web/assets/{i}/web.assets_x.min.js"></script>'
            for i in range(hc.ASSETS_MAX + 5)
        )
        systeme = FauxSysteme()
        systeme.reponses = {}
        cible = hc.normaliser_url("https://erp.example.org")
        resultat = hc.verifier_assets(cible, systeme, 5, rep(200, page))
        self.assertEqual(len(systeme.appels), hc.ASSETS_MAX)
        self.assertEqual(resultat.donnees["cited"], hc.ASSETS_MAX + 5)

    def test_profil(self):
        chemin = ecrire_profil(
            self, {"assets": True, "url": ["https://erp.example.org"]}
        )
        args = analyser_muet(["--profile", chemin])
        self.assertTrue(args.assets)

    def test_message_traduit(self):
        from script.todo import todo_i18n

        resultat = hc.Resultat(
            "assets",
            hc.OK,
            "{count} asset bundle(s) cited by /web/login answer HTTP 200.",
            {"count": 2},
        )
        with mock.patch.object(todo_i18n, "_current_lang", "fr"):
            self.assertEqual(
                resultat.message(hc.t),
                hc.t(
                    "{count} asset bundle(s) cited by /web/login answer HTTP 200."
                ).format(count=2),
            )
            self.assertNotEqual(resultat.message(hc.t), resultat.message())


class TestRenouvellementCertbot(unittest.TestCase):
    """`certbot_renewal` en `--local` : systemctl is-active et fichiers de
    théâtre, rien du poste n'est lu."""

    def verifier(self, actives=(), fichiers=(), binaires=()):
        systeme = FauxSysteme()
        systeme.actives = set(actives)
        systeme.fichiers = set(fichiers)
        systeme.binaires = set(binaires)
        return hc.verifier_renouvellement(systeme, 5), systeme

    def test_verdicts(self):
        for actives, fichiers, binaires, attendu in (
            (("certbot.timer",), (), ("certbot",), hc.OK),
            (("snap.certbot.renew.timer",), (), (), hc.OK),
            ((), (hc.CERTBOT_CRON,), ("certbot",), hc.OK),
            ((), (), ("certbot",), hc.ATTN),
            ((), (hc.CERTBOT_RENOUVELLEMENT,), (), hc.ATTN),
            ((), (), (), hc.SKIP),
        ):
            with self.subTest(actives=actives, fichiers=fichiers):
                resultat, _ = self.verifier(actives, fichiers, binaires)
                self.assertEqual(resultat.statut, attendu)

    def test_cron_du_paquet_inerte_sous_systemd(self):
        """Le cron du paquet Debian se garde de tourner sous systemd : la
        minuterie inactive, rien ne renouvelle."""
        garde = (
            "# commentaire qui cite certbot renew\n"
            "SHELL=/bin/sh\n"
            "0 */12 * * * root test -x /usr/bin/certbot -a \\! -d"
            " /run/systemd/system && certbot -q renew\n"
        )
        libre = "0 3 * * * root certbot -q renew\n"
        for fichiers, texte, attendu in (
            ((hc.CERTBOT_CRON, hc.SYSTEMD_ACTIF), garde, hc.ATTN),
            ((hc.CERTBOT_CRON,), garde, hc.OK),
            ((hc.CERTBOT_CRON, hc.SYSTEMD_ACTIF), libre, hc.OK),
            ((hc.CERTBOT_CRON, hc.SYSTEMD_ACTIF), "# vide\n", hc.ATTN),
        ):
            with self.subTest(fichiers=fichiers, texte=texte):
                systeme = FauxSysteme()
                systeme.fichiers = set(fichiers)
                systeme.binaires = {"certbot"}
                systeme.textes = {hc.CERTBOT_CRON: texte}
                resultat = hc.verifier_renouvellement(systeme, 5)
                self.assertEqual(resultat.statut, attendu)
                if attendu == hc.ATTN:
                    self.assertEqual(
                        resultat.message(hc.t),
                        hc.t(
                            "certbot is installed and nothing renews the"
                            " certificates ({names} inactive, {cron} inert"
                            " under systemd)."
                        ).format(
                            names=", ".join(hc.CERTBOT_MINUTERIES),
                            cron=hc.CERTBOT_CRON,
                        ),
                    )

    def test_lecture_seule(self):
        _resultat, systeme = self.verifier()
        for appel in systeme.appels:
            self.assertEqual(appel[:2], ["systemctl", "is-active"])
        resultat, _ = self.verifier(binaires=("certbot",))
        self.assertIn("certbot.timer", resultat.conseil())

    def test_message_traduit(self):
        from script.todo import todo_i18n

        resultat, _ = self.verifier(actives=("certbot.timer",))
        for langue in ("fr", "en"):
            with self.subTest(langue=langue):
                with mock.patch.object(todo_i18n, "_current_lang", langue):
                    attendu = hc.t("Certificate renewal scheduled by {name}.").format(
                        name="certbot.timer"
                    )
                    self.assertEqual(resultat.message(hc.t), attendu)

    def test_en_local_avec_le_parcours(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        with open(os.path.join(d.name, "run.sh"), "w") as f:
            f.write("#!/bin/bash\n")
        with FauxOdoo(routes_saines()) as serveur:
            with open(os.path.join(d.name, "config.conf"), "w") as f:
                f.write(f"[options]\nhttp_port = {serveur.port}\nlist_db = False\n")
            systeme = FauxSysteme()
            systeme.wd = d.name
            systeme.binaires = {"certbot"}
            sortie = io.StringIO()
            hc.main(
                ["--local", "--service", "erplibre_demo", "--json"],
                systeme=systeme,
                flux=sortie,
            )
        checks = {c["id"]: c for c in json.loads(sortie.getvalue())["checks"]}
        self.assertEqual(checks["certbot_renewal"]["status"], "ATTN")
        self.assertEqual(checks["frame_headers"]["status"], "SKIP")
        # Une URL seule ne juge pas le renouvellement de ce poste.
        with FauxOdoo(routes_saines()) as serveur:
            sortie = io.StringIO()
            hc.main(
                ["--url", serveur.url, "--json"],
                systeme=FauxSysteme(),
                flux=sortie,
            )
        ids = [c["id"] for c in json.loads(sortie.getvalue())["checks"]]
        self.assertNotIn("certbot_renewal", ids)


if __name__ == "__main__":
    unittest.main()
