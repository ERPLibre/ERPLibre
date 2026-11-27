#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les deux clients Python d'une instance Odoo distante.

`script/database/download_remote.py` demande une sauvegarde à
/web/database/backup et l'écrit sous OUTPUT_FILE_NAME. Il refuse une
réponse dont le type n'est pas celui d'une archive, dont le corps est
vide, ou dont le corps commence par « < » (la page HTML qu'Odoo rend avec
un code 200 quand il refuse la sauvegarde), et quitte alors en code 1 sans
écrire de fichier.
Une erreur de requête est journalisée, sans exception qui remonte.
`test/test_download_remote.py` vise le script shell voisin, d'où l'absence
de mesure de ce module-ci sans le présent fichier.

`script/database/list_remote.py` liste les bases par XML-RPC
(/xmlrpc/db, méthode list). Une erreur rend une liste vide et s'écrit sur
la sortie d'erreur : en --raw, la sortie standard ne porte que des noms de
bases, une par ligne, ce que `DatabaseManager.download_database_backup_cli`
compte pour choisir la base.

Le réseau est remplacé : requests.post rend un vrai `requests.Response`
dont le corps est un flux en mémoire, et xmlrpc.client.ServerProxy est un
mock. Les URL, noms de bases et mots de passe sont inventés.
"""

import contextlib
import io
import logging
import os
import runpy
import shutil
import sys
import tempfile
import unittest
import xmlrpc.client
from pathlib import Path
from unittest import mock

import requests
import urllib3
from click.testing import CliRunner

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

# download_remote.py écrit un avertissement sur stdout et journalise une
# erreur dès l'import : les deux sont gardés hors de la sortie des tests.
with (
    contextlib.redirect_stdout(io.StringIO()),
    contextlib.redirect_stderr(io.StringIO()),
):
    from script.database import download_remote as dr  # noqa: E402
from script.database import list_remote as lr  # noqa: E402

URL = "https://odoo.exemple.invalid"
BASE = "demo_sauvegarde"
MOT_DE_PASSE = "mdp_essai ; & ' \""

# Un début de zip (signature PK) suivi d'assez d'octets pour que le
# téléchargement lise plusieurs morceaux de 8 192 octets après le premier.
ZIP = b"PK\x03\x04" + bytes(range(256)) * 80

PAGE_REFUS = (
    b'<html><body><div class="alert">'
    b"Database backup error: Access Denied</div></body></html>"
)


def reponse(corps, type_contenu="application/zip", statut=200):
    """Une vraie réponse de requests, au corps lu depuis la mémoire comme
    depuis la socket d'un appel stream=True."""
    rendu = requests.Response()
    rendu.status_code = statut
    rendu.url = f"{URL}/web/database/backup"
    rendu.encoding = "utf-8"
    if type_contenu is not None:
        rendu.headers["Content-Type"] = type_contenu
    rendu.raw = io.BytesIO(corps)
    return rendu


class FluxCoupe:
    """Le flux urllib3 d'une connexion fermée par le serveur au milieu du
    transfert : il livre `avant`, puis lève l'erreur de protocole qu'urllib3
    lève alors, et que requests traduit en ChunkedEncodingError."""

    def __init__(self, avant):
        self.avant = avant

    def stream(self, taille, decode_content=True):
        for debut in range(0, len(self.avant), taille):
            yield self.avant[debut : debut + taille]
        raise urllib3.exceptions.ProtocolError("Connection broken")


class FluxFermeAuRamassage:
    """Le flux d'une réponse en morceaux (chunked) : un générateur de
    lecture abandonné ferme la connexion quand il est ramassé, et toute
    lecture suivante ne rend plus rien."""

    def __init__(self, corps):
        self.corps = corps
        self.position = 0
        self.ferme = False

    def stream(self, taille, decode_content=True):
        try:
            while not self.ferme and self.position < len(self.corps):
                morceau = self.corps[self.position : self.position + taille]
                self.position += len(morceau)
                yield morceau
        finally:
            self.ferme = True


class TestTelechargementOdoo(unittest.TestCase):
    """download_odoo_db : la requête, la validation, l'écriture."""

    def setUp(self):
        self.dossier = Path(tempfile.mkdtemp(prefix="essai_dl_remote_"))
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)
        self.sortie = self.dossier / f"{BASE}_backup.zip"
        for nom, valeur in (
            ("ODOO_URL", URL),
            ("DATABASE_NAME", BASE),
            ("MASTER_PASSWORD", MOT_DE_PASSE),
            ("OUTPUT_FILE_NAME", str(self.sortie)),
        ):
            rustine = mock.patch.object(dr, nom, valeur)
            rustine.start()
            self.addCleanup(rustine.stop)

    def telecharger(self, rendu):
        """Lance download_odoo_db contre `rendu` ; rend le mock de post et
        le journal du module."""
        with (
            mock.patch.object(dr.requests, "post", return_value=rendu) as post,
            self.assertLogs(dr.logger, "INFO") as journal,
        ):
            dr.download_odoo_db()
        return post, "\n".join(journal.output)

    def refuser(self, rendu):
        """Lance download_odoo_db qui doit quitter en code 1 ; rend le
        journal."""
        with (
            mock.patch.object(dr.requests, "post", return_value=rendu),
            self.assertLogs(dr.logger, "INFO") as journal,
            self.assertRaises(SystemExit) as sortie,
        ):
            dr.download_odoo_db()
        self.assertEqual(1, sortie.exception.code)
        self.assertFalse(self.sortie.exists())
        return "\n".join(journal.output)

    def test_la_requete_vise_le_point_de_sauvegarde_en_flux(self):
        """POST sur <url>/web/database/backup, formulaire portant le mot de
        passe maître tel quel, le nom de la base et le format zip ; le corps
        est lu en flux, pas chargé d'un bloc."""
        post, _journal = self.telecharger(reponse(ZIP))
        post.assert_called_once_with(
            f"{URL}/web/database/backup",
            data={
                "master_pwd": MOT_DE_PASSE,
                "name": BASE,
                "backup_format": "zip",
            },
            stream=True,
        )

    def test_l_archive_ecrite_est_le_corps_entier(self):
        """Le premier morceau, lu pour reconnaître une page HTML, est écrit
        avant le reste : le fichier est le corps à l'octet près."""
        _post, journal = self.telecharger(reponse(ZIP))
        self.assertEqual(ZIP, self.sortie.read_bytes())
        self.assertIn("Download successful", journal)
        self.assertIn(str(self.sortie.resolve()), journal)

    def test_une_reponse_en_morceaux_est_ecrite_en_entier(self):
        """Un générateur de lecture abandonné ferme la connexion d'une
        réponse en morceaux : lu par deux itérateurs, le corps s'arrêterait
        après le premier, et l'archive tronquée serait renommée comme
        complète."""
        rendu = reponse(b"")
        rendu.raw = FluxFermeAuRamassage(ZIP)
        self.telecharger(rendu)
        self.assertEqual(self.sortie.read_bytes(), ZIP)

    def test_un_corps_plus_court_qu_un_morceau_est_ecrit(self):
        corps = b"PK\x05\x06" + bytes(18)
        self.telecharger(reponse(corps))
        self.assertEqual(corps, self.sortie.read_bytes())

    def test_les_types_d_archive_acceptes(self):
        """application/zip et application/octet-stream sont acceptés, avec
        ou sans paramètre après le point-virgule."""
        for type_contenu in (
            "application/zip",
            "application/octet-stream",
            "application/octet-stream; charset=binary",
        ):
            with self.subTest(type_contenu=type_contenu):
                self.sortie.unlink(missing_ok=True)
                self.telecharger(reponse(ZIP, type_contenu))
                self.assertEqual(ZIP, self.sortie.read_bytes())

    def test_un_autre_type_quitte_sans_fichier(self):
        for type_contenu in ("text/html; charset=utf-8", "", None):
            with self.subTest(type_contenu=type_contenu):
                journal = self.refuser(reponse(ZIP, type_contenu))
                self.assertIn("Expected one of", journal)
                self.assertIn("master password", journal)

    def test_une_page_html_typee_archive_quitte_sans_fichier(self):
        """Un corps qui commence par « < » est une page, même annoncé
        application/octet-stream."""
        journal = self.refuser(reponse(PAGE_REFUS, "application/octet-stream"))
        self.assertIn("HTML page instead of a database file", journal)

    def test_le_journal_cite_le_debut_de_la_page_refusee(self):
        """L'extrait « Server Response (First 200 chars) » part du premier
        octet de la page, y compris le premier morceau de 128 octets déjà
        tiré du flux : une page courte y paraît en entier, une page longue
        y paraît par son début."""
        journal = self.refuser(reponse(PAGE_REFUS, "application/octet-stream"))
        self.assertIn("Access Denied", journal)
        self.assertIn(PAGE_REFUS.decode(), journal)
        longue = b"<html>" + b"x" * 400 + b"</html>"
        journal = self.refuser(reponse(longue, "application/octet-stream"))
        self.assertIn("<html>" + "x" * 194, journal)
        self.assertNotIn("x" * 195, journal)

    def test_une_erreur_http_est_journalisee_sans_fichier(self):
        """Un code 500 lève dans raise_for_status : l'erreur est
        journalisée, rien n'est écrit, aucune exception ne remonte."""
        _post, journal = self.telecharger(reponse(b"", statut=500))
        self.assertIn("connecting to the Odoo server", journal)
        self.assertIn("500 Server Error", journal)
        self.assertFalse(self.sortie.exists())

    def test_une_connexion_refusee_est_journalisee(self):
        with (
            mock.patch.object(
                dr.requests,
                "post",
                side_effect=requests.exceptions.ConnectionError("refusée"),
            ),
            self.assertLogs(dr.logger, "ERROR") as journal,
        ):
            dr.download_odoo_db()
        self.assertIn("refusée", "\n".join(journal.output))
        self.assertFalse(self.sortie.exists())

    def test_un_dossier_absent_est_journalise(self):
        """Une écriture impossible passe par le filet générique : journal,
        pas d'exception."""
        absent = self.dossier / "absent" / "essai.zip"
        with mock.patch.object(dr, "OUTPUT_FILE_NAME", str(absent)):
            _post, journal = self.telecharger(reponse(ZIP))
        self.assertIn("unexpected error", journal)
        self.assertFalse(absent.exists())

    def test_un_transfert_coupe_est_journalise(self):
        """La coupure lève ChunkedEncodingError pendant l'écriture ; elle
        est journalisée comme une erreur de connexion."""
        rendu = reponse(b"")
        rendu.raw = FluxCoupe(ZIP[:300])
        _post, journal = self.telecharger(rendu)
        self.assertIn("Connection broken", journal)
        self.assertNotIn("Download successful", journal)

    def test_un_transfert_coupe_ne_laisse_pas_d_archive(self):
        """Le corps est écrit dans un fichier provisoire voisin, renommé
        sous le nom final au seul succès : une coupure ne laisse ni archive
        tronquée sous ce nom, ni fichier provisoire, comme le script shell
        voisin."""
        rendu = reponse(b"")
        rendu.raw = FluxCoupe(ZIP[:300])
        self.telecharger(rendu)
        self.assertFalse(self.sortie.exists())
        self.assertEqual([], list(self.dossier.iterdir()))

    def test_un_transfert_coupe_garde_la_sauvegarde_deja_la(self):
        self.sortie.write_bytes(b"ancienne sauvegarde")
        rendu = reponse(b"")
        rendu.raw = FluxCoupe(ZIP[:300])
        self.telecharger(rendu)
        self.assertEqual(b"ancienne sauvegarde", self.sortie.read_bytes())
        self.assertEqual([self.sortie], list(self.dossier.iterdir()))

    def test_l_archive_prend_le_mode_du_umask_sans_reste(self):
        """Le fichier provisoire naît 0600 ; l'archive finale reçoit le
        mode que le umask donne à tout nouveau fichier."""
        ancien = os.umask(0o022)
        self.addCleanup(os.umask, ancien)
        self.telecharger(reponse(ZIP))
        self.assertEqual(0o644, self.sortie.stat().st_mode & 0o777)
        self.assertEqual([self.sortie], list(self.dossier.iterdir()))

    def test_un_corps_vide_n_est_pas_une_sauvegarde(self):
        """Un code 200 typé application/zip au corps vide quitte en code 1,
        sans fichier de 0 octet ni « Download successful »."""
        journal = self.refuser(reponse(b""))
        self.assertIn("empty response", journal)
        self.assertNotIn("Download successful", journal)
        self.assertEqual([], list(self.dossier.iterdir()))


class TestDownloadRemoteCommeScript(unittest.TestCase):
    """Le bloc __main__ de download_remote.py."""

    def test_un_script_non_regle_s_arrete_avant_toute_requete(self):
        """ODOO_URL et DATABASE_NAME valent "" dans le fichier : le garde
        les trouve vides et quitte en code 1, sans envoyer de requête à
        l'URL relative « /web/database/backup »."""
        chemin = RACINE / "script/database/download_remote.py"
        with (
            mock.patch.object(logging, "basicConfig"),
            mock.patch.object(
                requests,
                "post",
                side_effect=requests.exceptions.MissingSchema("relative"),
            ) as post,
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            try:
                runpy.run_path(str(chemin), run_name="__main__")
                code = 0
            except SystemExit as sortie:
                code = sortie.code
        self.assertEqual(1, code)
        post.assert_not_called()


class TestListeBasesXmlrpc(unittest.TestCase):
    """get_db_list_xmlrpc : l'appel XML-RPC et ses deux échecs."""

    def setUp(self):
        rustine = mock.patch.object(lr.xmlrpc.client, "ServerProxy")
        self.proxy = rustine.start()
        self.addCleanup(rustine.stop)

    def test_les_bases_viennent_de_db_list(self):
        self.proxy.return_value.list.return_value = ["demo_a", "demo_b"]
        self.assertEqual(["demo_a", "demo_b"], lr.get_db_list_xmlrpc(URL))
        self.proxy.assert_called_once_with(f"{URL}/xmlrpc/db")
        self.proxy.return_value.list.assert_called_once_with()

    def test_une_faute_xmlrpc_rend_une_liste_vide(self):
        """Une Fault (liste des bases désactivée côté serveur) rend [] et
        écrit son code et son texte sur la sortie d'erreur, rien sur la
        sortie standard."""
        self.proxy.return_value.list.side_effect = xmlrpc.client.Fault(
            3, "Access Denied"
        )
        erreur, sortie = io.StringIO(), io.StringIO()
        with (
            contextlib.redirect_stderr(erreur),
            contextlib.redirect_stdout(sortie),
        ):
            self.assertEqual([], lr.get_db_list_xmlrpc(URL))
        self.assertIn("XML-RPC Error: 3 - Access Denied", erreur.getvalue())
        self.assertEqual("", sortie.getvalue())

    def test_une_connexion_impossible_rend_une_liste_vide(self):
        self.proxy.return_value.list.side_effect = ConnectionRefusedError(
            111, "Connection refused"
        )
        erreur = io.StringIO()
        with contextlib.redirect_stderr(erreur):
            self.assertEqual([], lr.get_db_list_xmlrpc(URL))
        self.assertIn("Connection Error:", erreur.getvalue())
        self.assertIn("Connection refused", erreur.getvalue())


class TestListeBasesCli(unittest.TestCase):
    """La commande list_databases, en mode lisible et en --raw."""

    def lancer(self, *arguments, bases=()):
        with mock.patch.object(
            lr, "get_db_list_xmlrpc", return_value=list(bases)
        ) as liste:
            resultat = CliRunner().invoke(lr.list_databases, list(arguments))
        self.assertEqual(0, resultat.exit_code, resultat.output)
        return resultat, liste

    def test_l_url_par_defaut_est_l_instance_locale(self):
        _resultat, liste = self.lancer("--raw", bases=["demo_a"])
        liste.assert_called_once_with("http://localhost:8069")

    def test_l_url_donnee_est_transmise(self):
        _resultat, liste = self.lancer("--odoo-url", URL, bases=["demo_a"])
        liste.assert_called_once_with(URL)

    def test_le_mode_lisible_annonce_puis_liste(self):
        resultat, _liste = self.lancer(
            "--odoo-url", URL, bases=["demo_a", "demo_b"]
        )
        self.assertEqual(
            [
                f"Attempting to connect to Odoo at: {URL}",
                "",
                "Available databases:",
                "- demo_a",
                "- demo_b",
            ],
            resultat.stdout.splitlines(),
        )

    def test_le_mode_brut_ne_rend_que_les_noms(self):
        """Une base par ligne, sans en-tête ni puce : l'appelant compte les
        lignes pour choisir la base."""
        resultat, _liste = self.lancer("--raw", bases=["demo_a", "demo_b"])
        self.assertEqual("demo_a\ndemo_b\n", resultat.stdout)

    def test_un_echec_lisible_le_dit(self):
        resultat, _liste = self.lancer("--odoo-url", URL)
        self.assertIn("Failed to retrieve the database list.", resultat.stdout)
        self.assertNotIn("Available databases", resultat.stdout)

    def test_un_echec_brut_laisse_la_sortie_vide(self):
        """En --raw, l'erreur de connexion reste sur la sortie d'erreur :
        la sortie standard est vide, et l'appelant passe à la saisie du nom
        de la base."""
        with mock.patch.object(lr.xmlrpc.client, "ServerProxy") as proxy:
            proxy.return_value.list.side_effect = OSError("injoignable")
            resultat = CliRunner().invoke(lr.list_databases, ["--raw"])
        self.assertEqual(0, resultat.exit_code)
        self.assertEqual("", resultat.stdout)
        self.assertIn("Connection Error: injoignable", resultat.stderr)

    def test_le_fichier_s_execute_avec_python(self):
        """list_remote.py est exécutable et sa ligne shebang nomme Python :
        lancé directement (./list_remote.py), c'est Python qui l'interprète.
        L'appel du dépôt passe par python3 et n'en dépend pas."""
        chemin = RACINE / "script/database/list_remote.py"
        self.assertTrue(os.access(chemin, os.X_OK))
        premiere = chemin.read_text(encoding="utf-8").splitlines()[0]
        self.assertIn("python", premiere)


if __name__ == "__main__":
    unittest.main()
