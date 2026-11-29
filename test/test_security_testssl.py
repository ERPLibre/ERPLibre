#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""testssl.sh de TODO › Execute › Security.

testssl.sh n'est jamais lancé ni téléchargé : les commandes se vérifient en
listes d'arguments, et l'audit du menu est simulé par un lanceur qui écrit
un JSON fictif là où `--jsonfile` l'aurait écrit. Le JSON suit la forme du
tableau plat de testssl.sh ; ses noms d'hôte, ses constats et ses dates
sont inventés, et aucune adresse IP n'y figure.
"""

import datetime
import io
import json
import os
import shutil
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from script.todo import security_testssl as ts
from script.todo import security_tools as st

HOTE = "serveur-tls-fictif.invalid"
AUTRE = "autre-site-tls-fictif.invalid"
IP = f"{HOTE}/adresse-fictive"
MAINTENANT = datetime.datetime(2030, 1, 1, 0, 0)


def _c(identifiant, severite, texte, cve="", cwe=""):
    return {
        "id": identifiant,
        "ip": IP,
        "port": "443",
        "severity": severite,
        "cve": cve,
        "cwe": cwe,
        "finding": texte,
    }


# Le pied du tableau plat d'un scan interrompu.
INTERROMPU = {
    "id": "scanTime",
    "severity": "WARN",
    "finding": "Scan interrupted",
}

CONSTATS = [
    _c("service", "INFO", "HTTP"),
    _c("TLS1", "LOW", "offered (deprecated)"),
    _c("TLS1_3", "OK", "offered with final"),
    _c("cert_notAfter", "OK", "2030-01-21 10:00"),
    _c("cert_expirationStatus", "MEDIUM", "expires < 30 days (20)"),
    _c("cert_notAfter <hostCert#2>", "OK", "2031-01-01 00:00"),
    _c("cert_expirationStatus <hostCert#2>", "OK", ">= 60 days"),
    _c(
        "BREACH",
        "HIGH",
        "potentially VULNERABLE, gzip HTTP compression detected",
        cve="CVE-0000-91001",
        cwe="CWE-0001",
    ),
    _c("overall_grade", "MEDIUM", "B"),
    _c("final_score", "INFO", "82"),
    _c("scanProblem", "WARN", "avertissement de scan inventé"),
    {"id": "scanTime", "severity": "INFO", "finding": "42"},
]

# Un site tel que script/nginx/ le pose, son domaine inventé.
NGINX = f"""
upstream erplibre_site {{
  server localhost:8069;
}}
server {{
    server_name {HOTE} {AUTRE};
    # listen 9999 ssl;  un commentaire n'est pas une directive
    location / {{
        proxy_pass http://erplibre_site;
        listen 7777 ssl;
    }}
    listen 443 ssl; # managed by Certbot
    listen [::]:8443 ssl ipv6only=on;
}}
server {{
    if ($host = {HOTE}) {{
        return 301 https://$host$request_uri;
    }}
    listen 80;
    server_name {HOTE};
    return 404;
}}
server {{
    listen 443 ssl default_server;
    server_name _ *.joker-fictif.invalid ~^regex$;
}}
"""


class TestCodes(unittest.TestCase):
    def test_les_codes_documentes(self):
        self.assertIn("ERR_CONNECT", ts.libelle_code(246))
        self.assertEqual(
            ts.libelle_code(0),
            ts.t("finished without error nor ambiguous result"),
        )
        self.assertIn("3", ts.libelle_code(3))
        self.assertEqual(
            ts.libelle_code(127), ts.t("testssl.sh could not be started")
        )


class TestInstallation(unittest.TestCase):
    def test_les_deux_noms_du_binaire(self):
        vus = []

        def binaire(nom, which=None, base=None):
            vus.append(nom)
            return "/opt/fictif/testssl.sh" if nom == "testssl.sh" else None

        with patch.object(st, "binaire", binaire):
            self.assertEqual(ts.trouver_binaire(), "/opt/fictif/testssl.sh")
        self.assertEqual(vus, ["testssl", "testssl.sh"])

    def test_paquets_et_brew_seulement(self):
        linux = ts.installation(plateforme="linux", famille="apt-get")
        self.assertEqual(linux.binaire, "testssl")
        self.assertEqual(linux.paquets["apt-get"], ["testssl.sh"])
        self.assertEqual(linux.paquets["dnf"], ["testssl"])
        self.assertIsNone(linux.release)
        self.assertIsNone(linux.pip)
        self.assertEqual(linux.url, ts.URL_PROJET)
        mac = ts.installation(plateforme="darwin")
        self.assertEqual((mac.binaire, mac.brew), ("testssl.sh", "testssl"))

    def test_le_nom_du_binaire_selon_la_famille(self):
        for famille, attendu in (
            ("apt-get", "testssl"),
            ("dnf", "testssl"),
            ("pacman", "testssl"),
            ("zypper", "testssl.sh"),
        ):
            with self.subTest(famille=famille):
                installation = ts.installation(
                    plateforme="linux", famille=famille
                )
                self.assertEqual(installation.binaire, attendu)
                self.assertTrue(installation.paquets[famille])

    def test_version_de_la_banniere_et_non_d_openssl(self):
        texte = (
            "\x1b[1m\n    testssl.sh version 3.2.5 from https://testssl.sh/\n"
            " Using OpenSSL 3.0.99 [~99 ciphers]\n"
        )
        self.assertEqual(ts.version_depuis_banniere(texte), (3, 2, 5))
        self.assertIsNone(ts.version_depuis_banniere("OpenSSL 3.0.1\n"))
        self.assertIsNone(ts.version_depuis_banniere(""))


class TestCible(unittest.TestCase):
    def test_formes_acceptees(self):
        self.assertEqual(ts.analyser_cible(HOTE), (HOTE, 443))
        self.assertEqual(ts.analyser_cible(f"{HOTE}:8443"), (HOTE, 8443))
        self.assertEqual(
            ts.analyser_cible("[v6:fictive]:8443"), ("v6:fictive", 8443)
        )
        self.assertEqual(ts.hote_port("v6:fictive", 443), "[v6:fictive]:443")

    def test_formes_refusees(self):
        for texte in (
            "",
            "-oj=/tmp/x",
            f"{HOTE} --phone-out",
            f"{HOTE}:0",
            f"{HOTE}:70000",
            f"{HOTE}:abc",
        ):
            with self.subTest(texte=texte), self.assertRaises(ValueError):
                ts.analyser_cible(texte)


class TestNginx(unittest.TestCase):
    def test_seuls_les_blocs_tls_et_les_noms_visables(self):
        self.assertEqual(
            ts.candidats_nginx(NGINX),
            [(HOTE, 443), (HOTE, 8443), (AUTRE, 443), (AUTRE, 8443)],
        )

    def test_ancienne_directive_ssl_on(self):
        texte = f"server {{ listen 8443; ssl on; server_name {HOTE}; }}"
        self.assertEqual(ts.candidats_nginx(texte), [(HOTE, 8443)])

    def test_bloc_server_dans_http(self):
        texte = f"http {{ server {{ listen 443 ssl; server_name {HOTE}; }} }}"
        self.assertEqual(ts.candidats_nginx(texte), [(HOTE, 443)])

    def test_le_gabarit_ssl_d_erplibre(self):
        racine = os.path.join(os.path.dirname(__file__), "..")
        chemin = os.path.join(
            racine, "script", "nginx", "template_nginx_ssl_odoo_18.0.txt"
        )
        with open(chemin, encoding="utf-8") as f:
            texte = f.read().replace("DOMAIN", HOTE)
        self.assertEqual(ts.candidats_nginx(texte), [(HOTE, 443)])

    def test_fichiers_illisibles_sautes(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(tmp, "site-a"), "w") as f:
            f.write(NGINX)
        with open(os.path.join(tmp, "site-b.conf"), "w") as f:
            f.write(f"server {{ listen 443 ssl; server_name {HOTE}; }}")
        os.mkdir(os.path.join(tmp, "dossier"))
        os.symlink(
            os.path.join(tmp, "absent"), os.path.join(tmp, "lien-casse")
        )
        cibles = ts.cibles_nginx(
            (os.path.join(tmp, "*"), os.path.join(tmp, "*.conf"))
        )
        self.assertEqual(cibles[0], (HOTE, 443))
        self.assertEqual(len(cibles), len(set(cibles)))
        self.assertEqual(ts.cibles_nginx((os.path.join(tmp, "x*"),)), [])


class TestCommande(unittest.TestCase):
    def test_audit_complet(self):
        self.assertEqual(
            ts.commande_audit("/usr/bin/testssl", HOTE, 443, "/r/t.json"),
            [
                "/usr/bin/testssl",
                "--quiet",
                "--warnings",
                "batch",
                "--color",
                "0",
                "--jsonfile",
                "/r/t.json",
                f"{HOTE}:443",
            ],
        )

    def test_audit_rapide_et_ipv6(self):
        commande = ts.commande_audit(
            "testssl", "v6:fictive", 8443, "/r/t.json", mode=ts.MODE_RAPIDE
        )
        self.assertEqual(
            commande[-6:], ["-p", "-s", "-S", "-U", "-6", "[v6:fictive]:8443"]
        )
        commande = ts.commande_audit("testssl", HOTE, 443, "f", ipv6=True)
        self.assertEqual(commande[-2:], ["-6", f"{HOTE}:443"])

    def test_refus(self):
        for hote, port, mode in (
            ("-oj", 443, ts.MODE_COMPLET),
            (HOTE, 0, ts.MODE_COMPLET),
            (HOTE, 443, "--phone-out"),
            ("", 443, ts.MODE_COMPLET),
        ):
            with self.subTest(hote=hote), self.assertRaises(ValueError):
                ts.commande_audit("testssl", hote, port, "f", mode=mode)


class TestAudit(unittest.TestCase):
    def setUp(self):
        self.audit = ts.Audit(
            ts.lire_constats(CONSTATS),
            dossier="/x/20300101-000000_cible",
            manifeste={"cible": f"{HOTE}:443", "mode": "full", "code": 2},
        )

    def test_lecture(self):
        audit = self.audit
        self.assertEqual(audit.cible, f"{HOTE}:443")
        self.assertEqual(audit.note, "B")
        self.assertEqual(audit.score, "82")
        self.assertEqual(audit.code, 2)
        self.assertEqual(audit.adresses, [IP])
        self.assertEqual(
            audit.comptes(),
            {
                "CRITICAL": 0,
                "HIGH": 1,
                "MEDIUM": 2,
                "LOW": 1,
                "WARN": 1,
                "FATAL": 0,
            },
        )
        self.assertEqual(
            [c.id for c in audit.problemes],
            ["BREACH", "cert_expirationStatus", "overall_grade", "TLS1"],
        )
        self.assertFalse(audit.interrompu)

    def test_cible_sans_manifeste(self):
        audit = ts.Audit(ts.lire_constats(CONSTATS))
        self.assertEqual(audit.cible, f"{HOTE}:443")

    def test_filtre_par_severite(self):
        self.assertEqual(
            [c.id for c in self.audit.filtrer("HIGH")], ["BREACH"]
        )
        self.assertEqual(len(self.audit.filtrer("LOW")), 4)
        self.assertEqual(
            [c.id for c in self.audit.filtrer("WARN")],
            ["scanProblem"],
        )

    def test_certificats_et_jours_restants(self):
        (premier, jours1), (second, jours2) = self.audit.certificats(
            MAINTENANT
        )
        self.assertEqual(premier.suffixe, "")
        self.assertEqual(premier.fin, "2030-01-21 10:00")
        self.assertEqual(premier.severite, "MEDIUM")
        self.assertEqual(jours1, 20)
        self.assertEqual(second.suffixe, "<hostCert#2>")
        self.assertEqual(jours2, 365)
        self.assertEqual(ts.jours_restants("2029-12-30 00:00", MAINTENANT), -2)
        self.assertIsNone(ts.jours_restants("illisible", MAINTENANT))
        self.assertIn("2", ts.libelle_jours(-2))

    def test_forme_pretty(self):
        donnees = {
            "Invocation": "testssl",
            "scanResult": [
                {
                    "targetHost": HOTE,
                    "ip": "adresse-fictive",
                    "port": "443",
                    "protocols": [
                        {"id": "TLS1", "severity": "LOW", "finding": "x"}
                    ],
                    "rating": [
                        {
                            "id": "overall_grade",
                            "severity": "OK",
                            "finding": "A",
                        }
                    ],
                }
            ],
            "scanTime": "Scan interrupted",
        }
        audit = ts.Audit(ts.lire_constats(donnees))
        self.assertEqual(audit.note, "A")
        self.assertEqual(audit.adresses, [IP])
        self.assertTrue(audit.interrompu)
        self.assertEqual(ts.lire_constats("pas un objet"), [])

    def test_audit_complet(self):
        constats = ts.lire_constats(CONSTATS)
        self.assertTrue(ts.audit_complet(constats, 2))
        self.assertFalse(ts.audit_complet(constats, 246))
        self.assertFalse(ts.audit_complet(constats, 127))
        self.assertFalse(ts.audit_complet([], 0))
        seuls = ts.lire_constats(
            [{"id": "scanProblem", "severity": "WARN", "finding": "x"}]
        )
        self.assertFalse(ts.audit_complet(seuls, 0))
        # Une adresse injoignable parmi plusieurs : FATAL, et le scan
        # poursuit avec les autres adresses.
        fatal = constats + ts.lire_constats(
            [{"id": "scanProblem", "severity": "FATAL", "finding": "x"}]
        )
        self.assertTrue(ts.audit_complet(fatal, 1))
        self.assertFalse(ts.audit_complet(fatal, 246))
        # Ctrl-C ou SIGTERM : testssl.sh sort en 0, le pied le dit.
        coupe = constats[:-1] + ts.lire_constats([INTERROMPU])
        self.assertFalse(ts.audit_complet(coupe, 0))
        # Tué par un signal sans pied.
        self.assertFalse(ts.audit_complet(constats, -9))
        self.assertFalse(ts.audit_complet(constats, None))

    def test_comparaison(self):
        nouveau = ts.Audit(
            ts.lire_constats(
                [c for c in CONSTATS if c["id"] != "BREACH"]
                + [_c("TLS1_1", "LOW", "offered (deprecated)")]
                + [dict(_c("TLS1", "LOW", "offered (deprecated)"), ip="b")]
            )
        )
        ecart = ts.comparer(self.audit, nouveau)
        self.assertEqual([c.id for c in ecart["apparus"]], ["TLS1_1"])
        self.assertEqual([c.id for c in ecart["resolus"]], ["BREACH"])

    def test_markdown(self):
        texte = ts.en_markdown(self.audit, maintenant=MAINTENANT)
        self.assertIn(f"# testssl.sh — {self.audit.nom}", texte)
        self.assertIn("| 0 | 1 | 2 | 1 | 1 | 0 |", texte)
        self.assertIn("<hostCert#2>", texte)
        self.assertIn("CVE-0000-91001", texte)
        self.assertIn("avertissement de scan inventé", texte)

    def test_etat_au_tableau(self):
        self.assertEqual(
            ts.etat_tableau(self.audit, MAINTENANT), st.ETAT_CRITIQUE
        )
        sain = [
            _c("TLS1_3", "OK", "offered"),
            _c("cert_notAfter", "OK", "2031-01-01 00:00"),
            _c("overall_grade", "OK", "A+"),
        ]
        audit = ts.Audit(ts.lire_constats(sain))
        self.assertEqual(ts.etat_tableau(audit, MAINTENANT), st.ETAT_OK)
        proche = sain + [
            _c("cert_notAfter <hostCert#2>", "OK", "2030-01-10 00:00")
        ]
        audit = ts.Audit(ts.lire_constats(proche))
        self.assertEqual(ts.etat_tableau(audit, MAINTENANT), st.ETAT_ATTENTION)
        echu = [_c("cert_notAfter", "OK", "2029-12-01 00:00")]
        audit = ts.Audit(ts.lire_constats(echu))
        self.assertEqual(ts.etat_tableau(audit, MAINTENANT), st.ETAT_CRITIQUE)
        plafonne = [_c("overall_grade", "OK", "T")]
        audit = ts.Audit(ts.lire_constats(plafonne))
        self.assertEqual(ts.etat_tableau(audit, MAINTENANT), st.ETAT_CRITIQUE)
        coupe = sain + [INTERROMPU]
        audit = ts.Audit(ts.lire_constats(coupe))
        self.assertEqual(ts.etat_tableau(audit, MAINTENANT), st.ETAT_INCONNU)
        injoignable = sain + [
            {"id": "scanProblem", "severity": "FATAL", "finding": "x"}
        ]
        audit = ts.Audit(ts.lire_constats(injoignable))
        self.assertEqual(ts.etat_tableau(audit, MAINTENANT), st.ETAT_ATTENTION)

    def test_note_m_attendue_sur_localhost(self):
        constats = ts.lire_constats([_c("overall_grade", "CRITICAL", "M")])
        local = ts.Audit(constats, manifeste={"cible": "localhost:443"})
        self.assertTrue(local.note_attendue_en_local)
        distant = ts.Audit(constats, manifeste={"cible": f"{HOTE}:443"})
        self.assertFalse(distant.note_attendue_en_local)


class TestTableauDeBord(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def _ranger(self, nom, texte, manifeste=None):
        dossier = os.path.join(self.tmp, "private", "security", "testssl", nom)
        os.makedirs(dossier)
        with open(os.path.join(dossier, ts.NOM_JSON), "w") as f:
            f.write(texte)
        if manifeste:
            with open(os.path.join(dossier, ts.NOM_MANIFESTE), "w") as f:
                json.dump(manifeste, f)
        return dossier

    def test_jamais(self):
        ligne = ts.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_JAMAIS)
        self.assertEqual(ligne["cle"], "testssl")

    def test_le_dernier_audit_seulement(self):
        self._ranger("20300101-000000_a", json.dumps([]))
        dossier = self._ranger(
            "20300102-000000_b",
            json.dumps(CONSTATS),
            manifeste={"cible": f"{HOTE}:443", "mode": "full", "code": 2},
        )
        ligne = ts.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_CRITIQUE)
        self.assertEqual(ligne["dossier"], dossier)
        self.assertEqual(ligne["date"], "2030-01-02 00:00")
        self.assertIn(HOTE, ligne["titre"])
        self.assertIn("B", ligne["titre"])
        self.assertIn("HIGH 1", ligne["details"][0])
        self.assertTrue(any("2030-01-21 10:00" in d for d in ligne["details"]))

    def test_rapport_illisible(self):
        self._ranger("20300101-000000_a", "{ tronqué")
        ligne = ts.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_INCONNU)

    def test_localhost_note_m_expliquee(self):
        self._ranger(
            "20300101-000000_localhost_443",
            json.dumps([_c("overall_grade", "CRITICAL", "M")]),
            manifeste={"cible": "localhost:443", "mode": "full", "code": 1},
        )
        ligne = ts.resume_tableau_de_bord(base=self.tmp)
        self.assertIn(ts.message_note_locale(), ligne["details"])

    def test_ne_leve_jamais(self):
        with patch.object(ts.Audit, "lire", side_effect=RuntimeError("x")):
            self._ranger("20300101-000000_a", json.dumps(CONSTATS))
            ligne = ts.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_INCONNU)


class _Menu(ts.TestsslMenuMixin):
    def __init__(self, ecrit, code, interrompre=False):
        self.ecrit = ecrit
        self.code = code
        self.interrompre = interrompre
        self.commandes = []
        self.execute = None

    def _testssl_lancer(self, commande):
        self.commandes.append(commande)
        fichier = commande[commande.index("--jsonfile") + 1]
        if self.ecrit is not None:
            with open(fichier, "w") as f:
                f.write(self.ecrit)
        if self.interrompre:
            raise KeyboardInterrupt
        return self.code

    def _testssl_sortie(self, commande):
        self.commandes.append(commande)
        return 0, "testssl.sh version 3.2.5 from https://testssl.sh/\n"

    @staticmethod
    def _is_yes(reponse):
        return reponse.strip().lower() in ("y", "o")

    @staticmethod
    def _is_yes_default_yes(reponse):
        return reponse.strip().lower() in ("", "y", "o")


class TestLeMenu(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        for module, cible, valeur in (
            (st, "racine", lambda: self.tmp),
            (ts, "trouver_binaire", lambda *a, **k: "/usr/bin/testssl"),
        ):
            patcher = patch.object(module, cible, valeur)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _lancer(self, appel, reponses, ecrit=None, code=2):
        menu = _Menu(json.dumps(CONSTATS) if ecrit is None else ecrit, code)
        sortie = io.StringIO()
        with patch(
            "builtins.input", side_effect=list(reponses)
        ), redirect_stdout(sortie):
            appel(menu)
        return menu, sortie.getvalue()

    def _audits(self):
        return st.executions_connues(ts.OUTIL, ts.NOM_JSON)

    def _audits_lances(self, menu):
        return [c for c in menu.commandes if "--jsonfile" in c]

    def test_un_audit_local_est_range_et_resume(self):
        menu, texte = self._lancer(
            lambda m: m.execute_testssl_audit(ts.CIBLE_LOCALE),
            ["8443", "", "y"],
        )
        (commande,) = self._audits_lances(menu)
        self.assertEqual(commande[-1], "localhost:8443")
        self.assertNotIn("-6", commande)
        (dossier,) = self._audits()
        self.assertTrue(dossier.endswith("_localhost_8443"))
        self.assertEqual(stat.S_IMODE(os.stat(dossier).st_mode), 0o700)
        for nom in (ts.NOM_JSON, ts.NOM_MANIFESTE):
            chemin = os.path.join(dossier, nom)
            self.assertEqual(stat.S_IMODE(os.stat(chemin).st_mode), 0o600)
        manifeste = st.lire_json(os.path.join(dossier, ts.NOM_MANIFESTE))
        self.assertEqual(
            manifeste,
            {
                "cible": "localhost:8443",
                "mode": "full",
                "code": 2,
                "version": "3.2.5",
            },
        )
        self.assertIn("BREACH", texte)
        self.assertIn(ts.t("testssl.sh connects to %s: TLS")[:10], texte)

    def test_une_cible_saisie_rappelle_la_responsabilite(self):
        menu, texte = self._lancer(
            lambda m: m.execute_testssl_audit(ts.CIBLE_SAISIE),
            [f"{HOTE}:8443", "2", "y", "n"],
        )
        self.assertIn(
            ts.t(
                "Audit only servers you are responsible for, or that you are"
                " allowed in writing to test."
            ),
            texte,
        )
        self.assertEqual(self._audits_lances(menu), [])
        self.assertEqual(self._audits(), [])

    def test_mode_rapide_et_ipv6(self):
        menu, _ = self._lancer(
            lambda m: m.execute_testssl_audit(ts.CIBLE_SAISIE),
            [HOTE, "2", "y", ""],
        )
        (commande,) = self._audits_lances(menu)
        self.assertEqual(
            commande[-6:], ["-p", "-s", "-S", "-U", "-6", f"{HOTE}:443"]
        )

    def test_une_cible_invalide_ne_lance_rien(self):
        menu, texte = self._lancer(
            lambda m: m.execute_testssl_audit(ts.CIBLE_SAISIE),
            ["--phone-out"],
        )
        self.assertEqual(self._audits_lances(menu), [])
        self.assertIn(ts.t("Invalid target:"), texte)

    def test_une_cible_nginx(self):
        with patch.object(
            ts, "cibles_nginx", return_value=[(HOTE, 443), (AUTRE, 8443)]
        ):
            menu, _ = self._lancer(
                lambda m: m.execute_testssl_audit(ts.CIBLE_NGINX),
                ["2", "1", "n", ""],
            )
        (commande,) = self._audits_lances(menu)
        self.assertEqual(commande[-1], f"{AUTRE}:8443")

    def test_aucune_cible_nginx(self):
        with patch.object(ts, "cibles_nginx", return_value=[]):
            menu, texte = self._lancer(
                lambda m: m.execute_testssl_audit(ts.CIBLE_NGINX), []
            )
        self.assertEqual(self._audits_lances(menu), [])
        self.assertIn("/etc/nginx/sites-enabled/*", texte)

    def test_une_erreur_de_connexion_ne_laisse_pas_de_dossier(self):
        ecrit = json.dumps(
            [
                {
                    "id": "scanProblem",
                    "severity": "FATAL",
                    "finding": "connexion refusée inventée",
                }
            ]
        )
        _, texte = self._lancer(
            lambda m: m.execute_testssl_audit(ts.CIBLE_LOCALE),
            ["", "", "y"],
            ecrit=ecrit,
            code=246,
        )
        self.assertIn("connexion refusée inventée", texte)
        self.assertIn("ERR_CONNECT", texte)
        self.assertEqual(
            os.listdir(
                os.path.join(self.tmp, "private", "security", "testssl")
            ),
            [],
        )

    def test_un_scan_interrompu_ne_laisse_pas_de_dossier(self):
        ecrit = json.dumps(CONSTATS[:-1] + [INTERROMPU])
        _, texte = self._lancer(
            lambda m: m.execute_testssl_audit(ts.CIBLE_LOCALE),
            ["", "", "y"],
            ecrit=ecrit,
            code=0,
        )
        self.assertIn(ts.t("The scan was interrupted."), texte)
        self.assertEqual(self._audits(), [])

    def test_ctrl_c_ne_laisse_pas_de_dossier(self):
        menu = _Menu(json.dumps(CONSTATS), 0, interrompre=True)
        sortie = io.StringIO()
        with patch(
            "builtins.input", side_effect=["", "", "y"]
        ), redirect_stdout(sortie):
            menu.execute_testssl_audit(ts.CIBLE_LOCALE)
        self.assertEqual(self._audits(), [])
        self.assertIn(ts.t("The scan was interrupted."), sortie.getvalue())

    def test_localhost_annonce_la_note_m(self):
        _, texte = self._lancer(
            lambda m: m.execute_testssl_audit(ts.CIBLE_LOCALE),
            ["", "", "n"],
        )
        self.assertIn(ts.message_note_locale(), texte)

    def test_etat_du_binaire_et_des_rapports(self):
        _, texte = self._lancer(lambda m: m.execute_testssl_status(), [])
        self.assertIn("/usr/bin/testssl", texte)
        self.assertIn("3.2.5", texte)

    def test_un_json_absent_ne_laisse_pas_de_dossier(self):
        menu = _Menu(None, 0)
        sortie = io.StringIO()
        with patch(
            "builtins.input", side_effect=["", "", "y"]
        ), redirect_stdout(sortie):
            menu.execute_testssl_audit(ts.CIBLE_LOCALE)
        self.assertEqual(self._audits(), [])

    def test_analyse_filtre_comparaison_et_export(self):
        noms = iter(["20300101-000000_a", "20300102-000000_a"])
        for _ in range(2):
            with patch.object(
                st,
                "nom_dossier",
                lambda suffixe, maintenant=None: next(noms),
            ):
                self._lancer(
                    lambda m: m.execute_testssl_audit(ts.CIBLE_LOCALE),
                    ["", "", "y"],
                )
        self.assertEqual(len(self._audits()), 2)
        _, texte = self._lancer(
            lambda m: m.execute_testssl_findings(), ["", "2"]
        )
        self.assertIn("BREACH", texte)
        self.assertNotIn("TLS1:", texte)
        _, texte = self._lancer(
            lambda m: m.execute_testssl_findings(), ["", ""]
        )
        self.assertIn("cert_expirationStatus", texte)
        _, texte = self._lancer(lambda m: m.execute_testssl_summary(), [""])
        self.assertIn("B (82)", texte)
        self.assertIn("20", texte)
        _, texte = self._lancer(
            lambda m: m.execute_testssl_compare(), ["", ""]
        )
        self.assertIn(f"{ts.t('New findings')} (0)", texte)
        _, texte = self._lancer(lambda m: m.execute_testssl_export(), [""])
        export = os.path.join(self._audits()[0], ts.NOM_MARKDOWN)
        self.assertEqual(stat.S_IMODE(os.stat(export).st_mode), 0o600)
        self.assertIn(export, texte)

    def test_sans_audit(self):
        _, texte = self._lancer(lambda m: m.execute_testssl_summary(), [])
        self.assertIn(ts.t("Audit this machine (localhost:443)"), texte)


if __name__ == "__main__":
    unittest.main()
