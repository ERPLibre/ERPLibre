#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La catégorie « Renseignement passif » : la fiche crt.sh et son pilote.

Trois parties :

- le pilote conf/external_tools/crtsh/crtsh.py, chargé depuis son chemin :
  le filtre des noms, la lecture HTTPS (seul un 200 en JSON est admis),
  la commande psql et son environnement, le dédoublonnage, l'analyse, le
  repli d'une source à l'autre et les codes de sortie. Aucun appel réseau :
  l'ouverture d'URL et psql sont remplacés ;
- la fiche : les arguments en local et en conteneur, l'exécutable, le
  résumé relu par `apres`, l'image et sa version ;
- la cible « domaine ».

Les domaines sont ceux que les RFC réservent aux essais (.test).
"""

import datetime
import http.client
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from script.todo import external_tools as et
from script.todo import external_tools_moteur as mo
from script.todo import external_tools_spec as spec
from script.todo.external_tools_specs import renseignement

RACINE = Path(et.RACINE)
CONF = RACINE / "conf" / "external_tools" / "crtsh"
FICHE = renseignement.CRTSH
PYTHON = mo.mode_par_nom(FICHE, "python")
IMAGE = mo.mode_par_nom(FICHE, "local-image")
DOMAINE = "exemple.test"
MAINTENANT = datetime.datetime(2030, 6, 1, 12, 0, 0)


def _charger_pilote():
    chargeur = importlib.util.spec_from_file_location(
        "crtsh_pilote", CONF / "crtsh.py"
    )
    module = importlib.util.module_from_spec(chargeur)
    chargeur.loader.exec_module(module)
    return module


crtsh = _charger_pilote()


def _ligne_json(ident, serie, noms, debut, fin, emetteur="AC Essai", ca=7):
    """Une ligne de l'API JSON, telle que crt.sh la rend."""
    return {
        "issuer_ca_id": ca,
        "issuer_name": emetteur,
        "common_name": noms[0],
        "name_value": "\n".join(noms),
        "id": ident,
        "not_before": debut,
        "not_after": fin,
        "serial_number": serie,
        "result_count": len(noms),
    }


class _Reponse(io.BytesIO):
    """Une réponse d'urlopen : statut, en-têtes, corps, gestionnaire de
    contexte."""

    def __init__(self, corps, statut=200, genre="application/json"):
        super().__init__(corps)
        self.status = statut
        self.headers = {"Content-Type": genre}


def _ouvreur(*reponses):
    """Un urlopen qui rend `reponses` dans l'ordre ; une exception est
    levée plutôt que rendue. Les requêtes reçues s'accumulent dans
    .requetes."""
    restantes = list(reponses)

    def ouvrir(requete, timeout=None):
        ouvrir.requetes.append((requete, timeout))
        reponse = restantes.pop(0)
        if isinstance(reponse, Exception):
            raise reponse
        return reponse

    ouvrir.requetes = []
    return ouvrir


# ----------------------------------------------------------------------
# Le pilote : les noms


class TestNoms(unittest.TestCase):
    def test_le_domaine_et_ses_sous_domaines_sont_couverts(self):
        for nom, attendu in (
            ("exemple.test", "exemple.test"),
            ("WWW.Exemple.Test.", "www.exemple.test"),
            ("*.exemple.test", "*.exemple.test"),
            ("a.b.exemple.test", "a.b.exemple.test"),
        ):
            with self.subTest(nom=nom):
                self.assertEqual(crtsh.nom_couvert(nom, DOMAINE), attendu)

    def test_un_nom_qui_contient_seulement_le_domaine_est_refuse(self):
        """crt.sh rend aussi ce qui CONTIENT le domaine : un autre domaine,
        un courriel, le nom d'une autorité."""
        for nom in (
            "autreexemple.test",
            "m.autreexemple.test",
            "postmaster@exemple.test",
            "AC Essai - exemple.test",
            "exemple.test.autre",
            "",
            None,
        ):
            with self.subTest(nom=nom):
                self.assertIsNone(crtsh.nom_couvert(nom, DOMAINE))

    def test_un_joker_ailleurs_qu_en_tete_est_refuse(self):
        self.assertIsNone(crtsh.nom_couvert("a.*.exemple.test", DOMAINE))

    def test_noms_couverts_trie_et_dedoublonne(self):
        self.assertEqual(
            crtsh.noms_couverts(
                ["www.exemple.test", "WWW.exemple.test", "autre.test"],
                DOMAINE,
            ),
            ["www.exemple.test"],
        )

    def test_valider_domaine(self):
        self.assertEqual(crtsh.valider_domaine(" Exemple.Test. "), DOMAINE)
        for texte in ("exemple", "-x.test", "a b.test", "a_b.test", "", None):
            with self.subTest(texte=texte):
                self.assertIsNone(crtsh.valider_domaine(texte))


# ----------------------------------------------------------------------
# Le pilote : HTTPS


class TestHttps(unittest.TestCase):
    def test_l_url_exclut_les_expires_sauf_historique(self):
        url = crtsh.url_https(DOMAINE, historique=False)
        self.assertTrue(url.startswith("https://crt.sh/?"))
        self.assertIn("q=exemple.test", url)
        self.assertIn("output=json", url)
        self.assertIn("exclude=expired", url)
        self.assertNotIn("exclude", crtsh.url_https(DOMAINE, historique=True))

    def test_un_200_json_rend_les_lignes(self):
        lignes = [_ligne_json(1, "0a", ["exemple.test"], "x", "y")]
        ouvrir = _ouvreur(_Reponse(json.dumps(lignes).encode()))
        self.assertEqual(crtsh.lire_https(DOMAINE, False, ouvrir), lignes)
        requete, delai = ouvrir.requetes[0]
        self.assertEqual(delai, crtsh.DELAI_HTTPS)
        self.assertTrue(
            requete.get_header("User-agent").startswith("erplibre-crtsh/")
        )

    def test_un_200_json_vide_est_un_succes(self):
        """« [] » : un domaine sans certificat, pas une panne."""
        ouvrir = _ouvreur(_Reponse(b"[]"))
        self.assertEqual(crtsh.lire_https(DOMAINE, False, ouvrir), [])

    def test_tout_le_reste_est_un_echec(self):
        """La page 404 d'Apache (base surchargée), un 502, un autre statut
        rendu sans exception, un 200 en HTML, un JSON qui n'est pas une
        liste, un réseau injoignable, une réponse coupée en route, une ligne
        d'état illisible."""

        class _Coupee(_Reponse):
            def read(self, *args):
                raise http.client.IncompleteRead(b"[{", 10)

        cas = {
            "404": urllib.error.HTTPError("u", 404, "Not Found", {}, None),
            "502": urllib.error.HTTPError("u", 502, "Bad Gateway", {}, None),
            "203": _Reponse(b"[]", statut=203),
            "coupee": _Coupee(b""),
            "etat": http.client.BadStatusLine(""),
            "html": _Reponse(b"<html>", genre="text/html"),
            "objet": _Reponse(b"{}"),
            "illisible": _Reponse(b"[1,"),
            "reseau": urllib.error.URLError("refused"),
            "delai": TimeoutError("timed out"),
        }
        for nom, reponse in cas.items():
            with self.subTest(cas=nom):
                with self.assertRaises(crtsh.EchecSource) as attrape:
                    crtsh.lire_https(DOMAINE, False, _ouvreur(reponse))
                self.assertTrue(str(attrape.exception))

    def test_les_certificats_ne_gardent_que_les_noms_couverts(self):
        ligne = _ligne_json(
            5,
            "0B",
            ["exemple.test", "www.exemple.test", "x@exemple.test"],
            "2030-01-01T00:00:00",
            "2031-01-01T00:00:00",
        )
        (cert,) = crtsh.certificats_https([ligne, "parasite"], DOMAINE)
        self.assertEqual(cert["names"], ["exemple.test", "www.exemple.test"])
        self.assertEqual(cert["serial_number"], "0b")
        self.assertEqual(cert["id"], 5)


# ----------------------------------------------------------------------
# Le pilote : PostgreSQL


class TestPsql(unittest.TestCase):
    def test_la_commande_isole_psql_et_passe_le_domaine_en_variable(self):
        cmd = crtsh.commande_psql("/usr/bin/psql", DOMAINE)
        for drapeau in ("-X", "-w", "--csv"):
            self.assertIn(drapeau, cmd)
        self.assertIn("domaine=exemple.test", cmd)
        self.assertIn("ON_ERROR_STOP=1", cmd)
        self.assertEqual(cmd[-2:], ["-f", "-"])
        connexion = cmd[cmd.index("-d") + 1]
        self.assertIn("user=guest", connexion)
        # Ni certificat client, ni autorité racine, ni ~/.pgpass du compte.
        for cle in ("sslcert=", "sslkey=", "sslrootcert=", "passfile="):
            self.assertIn(cle + crtsh._FICHIER_ABSENT, connexion)
        self.assertFalse(os.path.exists(crtsh._FICHIER_ABSENT))

    def test_la_requete_ne_porte_jamais_le_domaine(self):
        for historique in (False, True):
            texte = crtsh.sql(historique)
            self.assertNotIn(DOMAINE, texte)
            self.assertIn(":'domaine'", texte)
        self.assertIn("now() AT TIME ZONE", crtsh.sql(False))
        self.assertNotIn("now() AT TIME ZONE", crtsh.sql(True))

    def test_l_environnement_perd_toute_variable_pg(self):
        env = crtsh.environnement_psql(
            {
                "PGHOST": "ailleurs.test",
                "PGPASSWORD": "secret",
                "PGSERVICEFILE": "/x",
                "LANG": "C.UTF-8",
            }
        )
        self.assertEqual(env["LANG"], "C.UTF-8")
        self.assertEqual(env["PGCONNECT_TIMEOUT"], crtsh.DELAI_CONNEXION_PSQL)
        self.assertEqual(
            sorted(k for k in env if k.startswith("PG")),
            ["PGCONNECT_TIMEOUT"],
        )

    def _executer(self, code=0, sortie="", erreur=""):
        def executer(cmd, **options):
            executer.appels.append((cmd, options))
            return subprocess.CompletedProcess(cmd, code, sortie, erreur)

        executer.appels = []
        return executer

    def test_le_csv_devient_des_lignes(self):
        sortie = (
            "id,issuer_ca_id,issuer_name,common_name,san_dns,not_before,"
            "not_after,serial_number\n"
            "9,7,AC Essai,exemple.test,exemple.test www.exemple.test"
            " autre.test,2030-01-01T00:00:00,2031-01-01T00:00:00,0c\n"
        )
        executer = self._executer(sortie=sortie)
        lignes = crtsh.lire_psql(DOMAINE, False, "/bin/psql", executer)
        ((cmd, options),) = executer.appels
        self.assertEqual(options["input"], crtsh.sql(False))
        self.assertNotIn("PGHOST", options["env"])
        (cert,) = crtsh.certificats_psql(lignes, DOMAINE)
        self.assertEqual(cert["names"], ["exemple.test", "www.exemple.test"])
        self.assertEqual(cert["issuer_ca_id"], 7)

    def test_les_lignes_d_identite_viennent_de_la_requete(self):
        lignes = [{"identity_rows": "10000"}, {"identity_rows": "10000"}]
        self.assertEqual(crtsh.identites_psql(lignes), 10000)
        self.assertEqual(crtsh.identites_psql([]), 0)
        self.assertEqual(crtsh.identites_psql([{"x": 1}]), 1)
        self.assertIn("AS identity_rows", crtsh.sql(False))

    def test_un_echec_rend_la_derniere_ligne_d_erreur(self):
        executer = self._executer(
            code=1,
            erreur="note\nERROR: canceling statement due to statement"
            " timeout\n",
        )
        with self.assertRaises(crtsh.EchecSource) as attrape:
            crtsh.lire_psql(DOMAINE, False, "/bin/psql", executer)
        self.assertIn("statement timeout", str(attrape.exception))

    def test_psql_absent_ou_trop_lent(self):
        with mock.patch.object(crtsh.shutil, "which", return_value=None):
            with self.assertRaises(crtsh.EchecSource) as attrape:
                crtsh.lire_psql(DOMAINE, False)
        self.assertEqual(str(attrape.exception), "psql")

        def lent(cmd, **options):
            raise subprocess.TimeoutExpired(cmd, 1)

        with self.assertRaises(crtsh.EchecSource):
            crtsh.lire_psql(DOMAINE, False, "/bin/psql", lent)


# ----------------------------------------------------------------------
# Le pilote : l'analyse


def _cert(ident, serie, noms, debut, fin, emetteur="AC Essai", ca=7):
    return crtsh.certificats_https(
        [_ligne_json(ident, serie, noms, debut, fin, emetteur, ca)], DOMAINE
    )[0]


class TestIdentitesHttps(unittest.TestCase):
    def test_result_count_par_certificat_une_a_defaut(self):
        lignes = [
            {"result_count": 3},
            {"result_count": None},
            {"result_count": "x"},
            {},
            "parasite",
        ]
        self.assertEqual(crtsh.identites_https(lignes), 6)


class TestAnalyse(unittest.TestCase):
    def test_precertificat_et_certificat_n_en_font_qu_un(self):
        uniques = crtsh.dedoublonner(
            [
                _cert(20, "0a", ["exemple.test"], "a", "b"),
                _cert(10, "0A", ["www.exemple.test"], "a", "b"),
                _cert(30, "0a", ["exemple.test"], "a", "b", ca=8),
            ]
        )
        self.assertEqual(len(uniques), 2)
        fusion = next(c for c in uniques if c["issuer_ca_id"] == 7)
        self.assertEqual(fusion["id"], 10)
        self.assertEqual(fusion["names"], ["exemple.test", "www.exemple.test"])

    def test_validite_echeances_et_emetteurs(self):
        certificats = [
            # Expire dans 10 jours.
            _cert(
                1,
                "01",
                ["exemple.test"],
                "2030-01-01T00:00:00",
                "2030-06-11T12:00:00",
                "AC Une",
            ),
            # Expire dans 200 jours.
            _cert(
                2,
                "02",
                ["www.exemple.test"],
                "2030-01-01T00:00:00",
                "2030-12-18T12:00:00",
                "AC Une",
            ),
            # Expiré.
            _cert(
                3,
                "03",
                ["ancien.exemple.test"],
                "2029-01-01T00:00:00",
                "2030-01-01T00:00:00",
                "AC Deux",
            ),
            # Pas encore valide.
            _cert(
                4,
                "04",
                ["futur.exemple.test"],
                "2030-07-01T00:00:00",
                "2031-01-01T00:00:00",
                "AC Deux",
            ),
            # Une autorité qui cite le domaine sans le couvrir.
            _cert(
                5,
                "05",
                ["AC Essai - exemple.test"],
                "2030-01-01T00:00:00",
                "2031-01-01T00:00:00",
            ),
        ]
        resume = crtsh.analyser(certificats, MAINTENANT, 30)
        self.assertEqual([c["id"] for c in resume["valid"]], [1, 2])
        self.assertEqual([c["id"] for c in resume["expiring"]], [1])
        self.assertEqual(resume["valid"][0]["days_left"], 10)
        self.assertEqual(resume["issuers"], [("AC Une", 2)])
        self.assertEqual(
            resume["names"],
            [
                "ancien.exemple.test",
                "exemple.test",
                "futur.exemple.test",
                "www.exemple.test",
            ],
        )
        self.assertNotIn(5, [c["id"] for c in resume["certificates"]])

    def test_une_date_illisible_n_est_jamais_valide(self):
        resume = crtsh.analyser(
            [_cert(1, "01", ["exemple.test"], "?", "2031-01-01T00:00:00")],
            MAINTENANT,
            30,
        )
        self.assertEqual(resume["valid"], [])
        self.assertEqual(resume["names"], ["exemple.test"])


# ----------------------------------------------------------------------
# Le pilote : le lancement


class TestLancement(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier)
        self.souche = os.path.join(self.dossier, "exemple.test_1")
        self.attentes = []
        self.sortie = io.StringIO()
        self.addCleanup(mock.patch.stopall)
        mock.patch("sys.stdout", self.sortie).start()

    def _lancer(self, *options, https=None, psql=None):
        return crtsh.principal(
            [DOMAINE, "--sortie", self.souche, "--langue", "fr", *options],
            maintenant=MAINTENANT,
            attendre=self.attentes.append,
            lire_https=https or self._echec,
            lire_psql=psql or self._echec,
        )

    @staticmethod
    def _echec(domaine, historique):
        raise crtsh.EchecSource("HTTP 404")

    @staticmethod
    def _lignes(fin):
        def lire(domaine, historique):
            return [
                _ligne_json(
                    1, "01", ["exemple.test"], "2030-01-01T00:00:00", fin
                )
            ]

        return lire

    def _rapports(self):
        return sorted(
            p for p in os.listdir(self.dossier) if p.startswith("exemple")
        )

    def test_https_qui_repond_ecrit_trois_rapports_en_0600(self):
        code = self._lancer(https=self._lignes("2031-01-01T00:00:00"))
        self.assertEqual(code, 0)
        self.assertEqual(
            self._rapports(),
            [
                "exemple.test_1.csv",
                "exemple.test_1.json",
                "exemple.test_1.txt",
            ],
        )
        for nom in self._rapports():
            mode = os.stat(os.path.join(self.dossier, nom)).st_mode
            self.assertEqual(stat.S_IMODE(mode), 0o600, nom)
        with open(self.souche + ".json", encoding="utf-8") as fichier:
            rapport = json.load(fichier)
        self.assertEqual(rapport["source"], "https")
        self.assertEqual(rapport["domain"], DOMAINE)
        self.assertEqual(self.attentes, [])

    def test_une_echeance_proche_rend_le_code_de_constat(self):
        code = self._lancer(https=self._lignes("2030-06-05T00:00:00"))
        self.assertEqual(code, crtsh.CODE_CONSTAT)
        with open(self.souche + ".txt", encoding="utf-8") as fichier:
            texte = fichier.read()
        self.assertIn("Expirent d'ici 30 jours (1)", texte)

    def test_https_en_echec_reprend_une_fois_puis_passe_a_psql(self):
        appels = []

        def psql(domaine, historique):
            appels.append(historique)
            return [
                {
                    "id": "1",
                    "issuer_ca_id": "7",
                    "issuer_name": "AC Essai",
                    "common_name": "exemple.test",
                    "san_dns": "exemple.test",
                    "not_before": "2030-01-01T00:00:00",
                    "not_after": "2031-01-01T00:00:00",
                    "serial_number": "01",
                }
            ]

        code = self._lancer("--historique", psql=psql)
        self.assertEqual(code, 0)
        self.assertEqual(self.attentes, [crtsh.ATTENTE_HTTPS])
        self.assertEqual(appels, [True])
        with open(self.souche + ".json", encoding="utf-8") as fichier:
            self.assertEqual(json.load(fichier)["source"], "postgresql")

    def test_https_vide_est_un_succes_sans_reprise_ni_psql(self):
        def interdit(domaine, historique):
            raise AssertionError("psql")

        code = self._lancer(https=lambda d, h: [], psql=interdit)
        self.assertEqual(code, 0)
        self.assertEqual(len(self._rapports()), 3)
        self.assertEqual(self.attentes, [])

    def test_une_reponse_coupee_reprend_puis_passe_a_psql(self):
        """IncompleteRead, hors d'OSError, suit la reprise et le repli."""
        essais = []

        class _Coupee(_Reponse):
            def read(self, *args):
                raise http.client.IncompleteRead(b"[{", 10)

        def https(domaine, historique):
            essais.append(1)
            return crtsh.lire_https(
                domaine, historique, _ouvreur(_Coupee(b""))
            )

        code = self._lancer(
            https=https, psql=self._lignes("2031-01-01T00:00:00")
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(essais), crtsh.ESSAIS_HTTPS)
        self.assertEqual(self.attentes, [crtsh.ATTENTE_HTTPS])

    def test_un_rapport_psql_se_dit_non_authentifie(self):
        self._lancer(
            "--source",
            "postgresql",
            psql=lambda d, h: [
                {
                    "id": "1",
                    "issuer_ca_id": "7",
                    "issuer_name": "AC Essai",
                    "common_name": "exemple.test",
                    "san_dns": "exemple.test",
                    "not_before": "2030-01-01T00:00:00",
                    "not_after": "2031-01-01T00:00:00",
                    "serial_number": "01",
                    "identity_rows": "10000",
                }
            ],
        )
        with open(self.souche + ".json", encoding="utf-8") as fichier:
            rapport = json.load(fichier)
        self.assertFalse(rapport["authenticated"])
        self.assertTrue(rapport["capped"])
        with open(self.souche + ".txt", encoding="utf-8") as fichier:
            texte = fichier.read()
        self.assertIn("non authentifié", texte)
        self.assertIn("plafonne", texte)

    def test_un_rapport_https_est_authentifie_et_non_plafonne(self):
        self._lancer(https=self._lignes("2031-01-01T00:00:00"))
        with open(self.souche + ".json", encoding="utf-8") as fichier:
            rapport = json.load(fichier)
        self.assertTrue(rapport["authenticated"])
        self.assertFalse(rapport["capped"])

    def test_une_ecriture_en_echec_ne_laisse_aucun_rapport(self):
        """Le .json s'écrit, le .csv bute sur un dossier : le .json part,
        et le code n'est pas celui d'un constat."""
        os.mkdir(self.souche + ".csv")
        code = self._lancer(https=self._lignes("2030-06-05T00:00:00"))
        self.assertEqual(code, crtsh.CODE_ECRITURE)
        self.assertEqual(self._rapports(), ["exemple.test_1.csv"])
        self.assertTrue(os.path.isdir(self.souche + ".csv"))

    def test_la_source_choisie_est_la_seule_essayee(self):
        def interdit(domaine, historique):
            raise AssertionError("source non choisie")

        code = self._lancer(
            "--source",
            "postgresql",
            https=interdit,
            psql=self._lignes("2031-01-01T00:00:00"),
        )
        self.assertEqual(code, 0)
        code = self._lancer("--source", "https", psql=interdit)
        self.assertEqual(code, crtsh.CODE_AUCUNE_SOURCE)

    def test_aucune_source_aucun_rapport(self):
        self.assertEqual(self._lancer(), crtsh.CODE_AUCUNE_SOURCE)
        self.assertEqual(self._rapports(), [])
        self.assertIn("aucun rapport écrit", self.sortie.getvalue())

    def test_un_domaine_refuse_rend_le_code_d_arguments(self):
        code = crtsh.principal(["exemple", "--sortie", self.souche])
        self.assertEqual(code, crtsh.CODE_ARGUMENTS)
        self.assertEqual(self._rapports(), [])


# ----------------------------------------------------------------------
# La fiche


class AvecDossier(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier)
        self.souche = os.path.join(
            et.chemin_rapports(FICHE.cle, self.dossier), "exemple.test_1"
        )

    def _ctx(self, mode, options=None, langue="fr"):
        valeurs = spec.plafonner(
            FICHE, {**spec.defauts(FICHE), **(options or {})}
        )
        ctx, montages = mo.contexte(
            FICHE,
            mode,
            DOMAINE,
            valeurs,
            self.souche,
            racine=self.dossier,
            langue=langue,
        )
        return ctx, montages


class TestFiche(AvecDossier):
    def test_la_fiche_est_valide_et_passive(self):
        self.assertEqual(spec.valider_outil(FICHE), [])
        self.assertFalse(FICHE.intrusif)
        self.assertEqual(FICHE.cible, "domaine")
        self.assertNotIn(FICHE.categorie, spec.CATEGORIES_INTRUSIVES)

    def test_en_local_le_python_de_todo_lance_le_pilote_isole(self):
        ctx, montages = self._ctx(PYTHON, {"historique": True}, "en")
        args, env = FICHE.arguments(ctx)
        self.assertEqual(args[:2], ["-I", str(CONF / "crtsh.py")])
        self.assertEqual(args[2], DOMAINE)
        self.assertEqual(args[args.index("--sortie") + 1], self.souche)
        self.assertEqual(args[args.index("--langue") + 1], "en")
        self.assertIn("--historique", args)
        self.assertEqual(env, {})
        cmd, _, _ = mo.commande_lancement(FICHE, PYTHON, ctx, montages)
        self.assertEqual(cmd[0], sys.executable)

    def test_en_conteneur_le_pilote_est_l_entree_de_l_image(self):
        ctx, _ = self._ctx(IMAGE, {"jours": 90, "source": "postgresql"})
        args, _ = FICHE.arguments(ctx)
        self.assertEqual(args[0], DOMAINE)
        self.assertNotIn("--historique", args)
        self.assertEqual(args[args.index("--jours") + 1], "90")
        self.assertEqual(args[args.index("--source") + 1], "postgresql")
        sortie = args[args.index("--sortie") + 1]
        self.assertTrue(sortie.startswith(IMAGE.rapports + "/"), sortie)

    def test_les_plafonds_bornent_les_jours(self):
        ctx, _ = self._ctx(PYTHON, {"jours": 100000})
        args, _ = FICHE.arguments(ctx)
        self.assertEqual(args[args.index("--jours") + 1], "365")

    def test_l_executable_suit_la_presence_du_pilote(self):
        self.assertEqual(renseignement._crtsh_executable("/x"), sys.executable)
        with mock.patch.object(
            renseignement, "CRTSH_PILOTE", os.path.join(self.dossier, "absent")
        ):
            self.assertIsNone(renseignement._crtsh_executable("/x"))

    def test_l_image_porte_le_pilote_a_la_version_de_la_fiche(self):
        self.assertEqual(crtsh.VERSION, renseignement.CRTSH_VERSION)
        self.assertEqual(IMAGE.version, renseignement.CRTSH_VERSION)
        dockerfile = (CONF / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY crtsh.py /opt/crtsh/crtsh.py", dockerfile)
        self.assertIn(
            'ENTRYPOINT ["python3", "-I", "/opt/crtsh/crtsh.py"]', dockerfile
        )
        self.assertIn("postgresql-client", dockerfile)


class TestApres(AvecDossier):
    def _rapport(self, fin):
        os.makedirs(os.path.dirname(self.souche), exist_ok=True)
        with mock.patch("sys.stdout", io.StringIO()):
            return crtsh.principal(
                [DOMAINE, "--sortie", self.souche],
                maintenant=MAINTENANT,
                lire_https=lambda d, h: [
                    _ligne_json(
                        4,
                        "04",
                        ["www.exemple.test"],
                        "2030-01-01T00:00:00",
                        fin,
                    )
                ],
            )

    def test_le_resume_relit_le_rapport_du_pilote(self):
        code = self._rapport("2030-06-10T00:00:00")
        ctx, _ = self._ctx(PYTHON)
        lignes = FICHE.apres(ctx, code)
        self.assertIn("1 certificats valides", lignes[0])
        self.assertIn("www.exemple.test", lignes[1])
        self.assertTrue(lignes[1].startswith("⚠ 2030-06-10"))
        self.assertIn("AC Essai (1)", lignes[-1])

    def test_l_emetteur_affiche_se_reduit_a_son_cn(self):
        self.assertEqual(
            renseignement._nom_court("C=XX, O=Essai, CN=AC Essai R1"),
            "AC Essai R1",
        )
        self.assertEqual(
            renseignement._nom_court("Issuer Not Found"), "Issuer Not Found"
        )

    def test_sans_rapport_aucune_ligne(self):
        ctx, _ = self._ctx(PYTHON)
        self.assertEqual(FICHE.apres(ctx, crtsh.CODE_AUCUNE_SOURCE), [])

    def test_un_rapport_abime_aucune_ligne(self):
        os.makedirs(os.path.dirname(self.souche), exist_ok=True)
        with open(self.souche + ".json", "w", encoding="utf-8") as fichier:
            fichier.write('{"valid": 3}')
        ctx, _ = self._ctx(PYTHON)
        self.assertEqual(FICHE.apres(ctx, 0), [])


class TestCibleDomaine(unittest.TestCase):
    def test_un_nom_de_deux_etiquettes_ou_plus(self):
        for texte, attendu in (
            ("exemple.test", "exemple.test"),
            (" WWW.Exemple.Test. ", "www.exemple.test"),
            ("*.exemple.test", "exemple.test"),
            ("%.exemple.test", "exemple.test"),
        ):
            with self.subTest(texte=texte):
                self.assertEqual(et.valider_domaine(texte), attendu)

    def test_ni_adresse_ni_etiquette_seule(self):
        for texte in (
            "192.0.2.1",
            "192.0.2.1.",
            "192.1",
            "10.0.1",
            "0x7f.1",
            "exemple.0x",
            "2001:db8::1",
            "localhost",
            "exemple",
            "-x.test",
            "a_b.test",
            "*",
            "",
            None,
        ):
            with self.subTest(texte=texte):
                self.assertIsNone(et.valider_domaine(texte))


class TestReseauDomaine(unittest.TestCase):
    def test_une_cible_domaine_ne_propose_jamais_le_reseau_de_l_hote(self):
        """« dev.localhost » passe pour la boucle locale, mais crt.sh ne la
        contacte jamais : aucune question, aucune option de réseau."""
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        self.assertTrue(mo.cible_boucle_locale("dev.localhost"))
        with mock.patch.object(
            TODO, "_ext_oui", side_effect=AssertionError("question posée")
        ):
            options = todo._ext_reseau_boucle(
                FICHE,
                IMAGE,
                {"moteur": "podman", "sans_sudo": True},
                "dev.localhost",
            )
        self.assertEqual(options, ())


if __name__ == "__main__":
    unittest.main()
