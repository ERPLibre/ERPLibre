#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""script/odoo/mail_retry.py : liste en lecture seule, masquage, causes,
sélection, renvoi par le shell d'Odoo.

Aucune commande réelle n'est lancée : `FauxSysteme` répond à systemctl,
rend un JSON fabriqué à la requête psql et une sortie fabriquée au shell
d'Odoo ; chaque appel est noté avec son environnement. Données inventées :
unité `erplibre_demo.service`, compte `demo`, base `base_essai`, adresses
sous example.org et example.net.
"""

import ast
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import time
import types
import unittest
import unittest.mock

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from profil_isole import profil_isole, tearDownModule  # noqa: E402,F401

from script.lib_ops import profil  # noqa: E402
from script.odoo import mail_retry as mr  # noqa: E402


def setUpModule():
    # Les profils de production de ce module vivent dans un dossier
    # temporaire ; le vrai `private/production` reste intouché.
    profil_isole()


UNITE = "erplibre_demo.service"
T0 = 1772366400
R452 = (
    "Mail Delivery Failed\nMail delivery failed via SMTP server 'None'.\n"
    "SMTPDataError: (452, b'4.4.5 Maximum number of messages per session"
    " exceeded')"
)
R452_FR = (
    "Échec de l'envoi\nÉchec de l'envoi de l'e-mail via le serveur SMTP"
    " 'None'.\nSMTPDataError: (452, b'4.4.5 Maximum number of messages per"
    " session exceeded')"
)
R421 = (
    "Mail Delivery Failed\nMail delivery failed via SMTP server 'None'.\n"
    "SMTPDataError: (421, b'4.7.0 Try again later')"
)
R503 = (
    "Mail Delivery Failed\nMail delivery failed via SMTP server 'None'.\n"
    "SMTPSenderRefused: (503, b'5.5.1 Multiple MAIL commands not allowed',"
    " 'admin@example.org')"
)
R550 = (
    "Mail Delivery Failed\nMail delivery failed via SMTP server 'None'.\n"
    "SMTPDataError: (550, b'You are not allowed to send emails as"
    ' "a@example.org" (header From) while using "b@example.org" as'
    " envelope sender')"
)


AVERTISSEMENT_SESSION = (
    "{count} mail(s) refused by the per-session message limit of the SMTP"
    " server; largest recipient group: {recipients};"
    " mail.session.batch.size: {value}. One session carries up to that many"
    " mails (1000 when unset) and one message per recipient of each: the"
    " server counts the sum. Before any resend, lower"
    " mail.session.batch.size so that it times the largest group stays under"
    " the limit, or raise the server limit when one mail's group alone"
    " exceeds it: a resend before that fails again and may deliver twice to"
    " the first recipients."
)
AVERTISSEMENT_LOT = (
    "{count} mails and mail.session.batch.size is {value}: a server limit of"
    " messages per connection may refuse part of the resend; set it to 10 or"
    " 20 first."
)


def echec(mid, decalage, sujet, destinataires, raison, type_echec=None):
    return {
        "id": mid,
        "date": T0 + decalage,
        "subject": sujet,
        "recipients": destinataires,
        "reason": raison,
        "failure_type": type_echec,
    }


ECHECS = [
    echec(7171, -86400 * 20, "Invitation", "x@example.net", R550),
    echec(7404, 0, "Bienvenue", "jean.dupont@example.org", R452),
    echec(7405, 60, "Bienvenue", "marie@example.org", R452_FR),
    echec(
        7406,
        120,
        "Votre inscription",
        "alex@example.org, sam@example.org",
        R452,
    ),
    echec(7500, 180, "Rappel", "", ""),
]


SERVEUR = {
    "id": 1,
    "host": "smtp.example.org",
    "port": 587,
    "encryption": "starttls",
    "from_filter": "example.org",
    "active": True,
    "sequence": 10,
}


class FauxSysteme(mr.Systeme):
    def __init__(self, wd):
        # La trace de repli va sous le dossier temporaire du test, jamais
        # dans /var/lib.
        super().__init__(
            interactif=False,
            demander=self._demander,
            dossier_trace=os.path.join(wd, ".trace"),
        )
        self.wd = wd
        self.appels = []
        self.requetes = []
        self.shells = []
        self.euid_valeur = 0
        self.courant = "root"
        self.donnees = {
            "version": "18.0.1.3",
            "batch_size": None,
            "counts": {"sent": 120, "exception": 5},
            "servers": [dict(SERVEUR)],
            "failures": [dict(e) for e in ECHECS],
        }
        self.psql = None
        self.reponse_shell = None
        self.code_shell = 0
        self.reponses = []
        self.questions = []
        self.odoo_bin = True
        self.dossier_accessible = True
        # `logger` réussit par défaut ; `code_sudo` répond à la sonde
        # `setsid -w sudo -n -u COMPTE -- true`.
        self.code_logger = 0
        self.code_sudo = 1
        self.traces = []
        # `--all-databases` : les bases du serveur, celles qui ont la
        # table mail_mail, et leurs comptes.
        self.bases = ["base_essai", "postgres"]
        self.bases_odoo = ["base_essai"]
        self.comptes = {"base_essai": {"failed": 5, "queued": 0}}
        # L'argv[] de l'ExecStart de l'unité ; `{wd}` est le dossier de
        # travail.
        self.execstart = "/bin/bash {wd}/run.sh"

    def _demander(self, question):
        self.questions.append(question)
        if not self.reponses:
            raise EOFError
        reponse = self.reponses.pop(0)
        if isinstance(reponse, BaseException):
            raise reponse
        return reponse

    def euid(self):
        return self.euid_valeur

    def utilisateur_courant(self):
        return self.courant

    def lanceur(self, argv, timeout=60):
        self.appels.append(list(argv))
        if argv[:2] == ["systemctl", "show"]:
            return 0, (
                "LoadState=loaded\nActiveState=active\nUser=demo\n"
                f"WorkingDirectory={self.wd}\n"
                "ExecStart={ path=/bin/bash ; argv[]="
                + self.execstart.format(wd=self.wd)
                + " ; ignore_errors=no }\n"
                "Environment=LANG=C.UTF-8\n"
            )
        if argv[:1] == ["logger"]:
            self.traces.append(argv[-1])
            return self.code_logger, ""
        if argv[:4] == ["setsid", "-w", "sudo", "-n"]:
            return self.code_sudo, ""
        return 1, "commande inattendue"

    def requete(self, argv, env, delai=0):
        self.requetes.append({"argv": list(argv), "env": env})
        if self.psql is not None:
            return self.psql
        sql = argv[-1]
        base = argv[argv.index("-d") + 1]
        if sql == mr.REQUETE_BASES:
            return 0, json.dumps({"databases": self.bases}) + "\n", ""
        if sql == mr.REQUETE_ODOO:
            return 0, json.dumps({"odoo": base in self.bases_odoo}), ""
        if "'queued'" in sql:
            compte = self.comptes.get(base)
            if compte is None:
                return 2, "", f'permission denied for database "{base}"'
            return 0, json.dumps(compte) + "\n", ""
        return 0, json.dumps(self.donnees) + "\n", ""

    def shell_odoo(self, argv, cwd, source, delai):
        self.shells.append(
            {"argv": list(argv), "cwd": cwd, "source": source, "delai": delai}
        )
        if self.reponse_shell is not None:
            return self.reponse_shell
        ids = ast.literal_eval(source.split("\n", 1)[0].split("=", 1)[1])
        bilan = {
            "requested": ids,
            "requeued": ids,
            "skipped": [],
            "method": "action_retry",
        }
        sortie = "\n".join(
            ["bruit d'Odoo", mr.DEBUT_JSON, json.dumps(bilan), mr.FIN_JSON]
        )
        return self.code_shell, sortie, "journal d'Odoo\n"

    def existe(self, chemin):
        return self.odoo_bin

    def accessible(self, dossier):
        return self.dossier_accessible


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.bac = os.path.realpath(d.name)
        self.wd = os.path.join(self.bac, "odoo")
        os.makedirs(self.wd)
        with open(os.path.join(self.wd, "run.sh"), "w") as f:
            f.write("#!/bin/bash\n")
        with open(os.path.join(self.wd, "config.conf"), "w") as f:
            f.write("[options]\ndb_name = base_essai\ndb_password = secret-demo\n")
        self.systeme = FauxSysteme(self.wd)

    def lancer(self, *options):
        argv = ["--service", UNITE] + list(options)
        flux, erreurs = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            code = mr.main(argv, self.systeme, None, flux)
        self.sortie, self.erreurs = flux.getvalue(), erreurs.getvalue()
        return code

    def ids_envoyes(self):
        (shell,) = self.systeme.shells
        return ast.literal_eval(shell["source"].split("\n", 1)[0].split("=", 1)[1])


class TestListe(Base):
    def test_r1_lecture_seule_sous_le_compte(self):
        self.assertEqual(self.lancer(), mr.CODE_RESTE, self.erreurs)
        (requete,) = self.systeme.requetes
        argv, env = requete["argv"], requete["env"]
        self.assertEqual(argv[:4], ["runuser", "-u", "demo", "--"])
        self.assertIn("default_transaction_read_only=on", env.get("PGOPTIONS", ""))
        self.assertNotIn("PGOPTIONS", " ".join(argv))
        self.assertEqual(env.get("PGPASSWORD"), "secret-demo")
        self.assertNotIn("secret-demo", " ".join(argv))
        sql = argv[-1]
        self.assertIn("(now() AT TIME ZONE 'UTC') - interval '30 days'", sql)
        for mot in ("UPDATE ", "INSERT ", "DELETE "):
            self.assertNotIn(mot, sql.upper())
        self.assertEqual(self.systeme.shells, [])
        self.lancer("--days", "7")
        self.assertIn("interval '7 days'", self.systeme.requetes[-1]["argv"][-1])

    def test_r1_aucun_echec(self):
        self.systeme.donnees["failures"] = None
        self.assertEqual(self.lancer(), mr.CODE_OK)
        self.assertIn(
            mr.t("No failed mail in the last {days} day(s).").format(days=30),
            self.sortie,
        )

    def test_r2_masquage(self):
        self.assertEqual(mr.masquer("jean.dupont@example.org"), "j***@example.org")
        masque = mr.masquer('"Jean Dupont" <jean@example.org>')
        self.assertEqual(masque, "J*** <j***@example.org>")
        self.assertEqual(
            mr.masquer("a@example.org, b@example.net; c@example.org"),
            "a***@example.org, b***@example.net, c***@example.org",
        )
        self.assertEqual(mr.masquer(""), "")
        self.lancer()
        self.assertNotIn("jean.dupont", self.sortie)
        self.assertIn("j***@example.org", self.sortie)
        self.assertIn(mr.t("(no recipient recorded)"), self.sortie)
        self.lancer("--details")
        self.assertIn("jean.dupont@example.org", self.sortie)

    def test_r3_causes(self):
        self.lancer()
        lignes = self.sortie.splitlines()

        def ligne_de(mid):
            rang = next(i for i, ligne in enumerate(lignes) if f"#{mid} " in ligne)
            return lignes[rang + 1]

        self.assertIn(mr.t("PERMANENT"), ligne_de(7404))
        self.assertIn(mr.t("PERMANENT"), ligne_de(7171))
        self.assertIn(mr.t("unknown cause"), ligne_de(7500))
        self.assertNotIn(mr.t("transient"), ligne_de(7500))
        self.assertNotIn(mr.t("PERMANENT"), ligne_de(7500))
        self.assertEqual(
            ligne_de(7405).split("—", 1)[1], ligne_de(7404).split("—", 1)[1]
        )

    def test_r3_type_d_echec(self):
        self.systeme.donnees["failures"] = [
            echec(1, 0, "S", "x@example.org", "", "mail_email_invalid"),
            echec(2, 0, "S", "y@example.org", R452, None),
        ]
        code, donnees = self.json()
        self.assertEqual(code, 1)
        par_id = {f["id"]: f for f in donnees["failures"]}
        self.assertEqual(par_id[1]["class"], "invalid_address")
        self.assertTrue(par_id[1]["permanent"])
        self.assertEqual(par_id[2]["class"], "session_limit")
        self.assertTrue(par_id[2]["permanent"])
        self.systeme.donnees["failures"] = [
            echec(3, 0, "S", "y@example.org", R421, None),
        ]
        self.lancer()
        self.assertIn(mr.t("transient"), self.sortie)

    def test_r4_avertissements(self):
        self.lancer()
        self.assertIn("[ATTN]", self.sortie)
        # Odoo 18 lu dans `base` : le réglage nomme le filtre « De ».
        self.assertIn("from_filter", self.sortie)
        douze = [echec(8000 + i, i, "S", "x@example.org", R421) for i in range(12)]
        for valeur, attendu in ((None, True), ("10", False), ("500", True)):
            with self.subTest(valeur=valeur):
                self.systeme.donnees["failures"] = douze
                self.systeme.donnees["batch_size"] = valeur
                self.lancer()
                present = "mail.session.batch.size" in self.sortie
                self.assertEqual(present, attendu)
                if valeur == "500":
                    self.assertIn("500", self.sortie)

    def avertissement_de_session(self):
        marque = mr.t(AVERTISSEMENT_SESSION).split("{count}")[1]
        marque = marque.split("{recipients}")[0]
        lignes = [
            ligne
            for ligne in self.sortie.splitlines()
            if "[ATTN]" in ligne and marque in ligne
        ]
        return lignes[0] if lignes else ""

    def avertissement_de_lot_present(self):
        return mr.t(AVERTISSEMENT_LOT).split("{value}")[1] in self.sortie

    def test_r4_limite_de_session_quel_que_soit_le_lot(self):
        """Un refus par la limite de messages par session avertit avant
        tout renvoi, même avec un mail.session.batch.size bas et peu de
        courriels, et nomme la valeur du lot : une session porte un lot
        de courriels, un message par destinataire de chacun. Le plus
        grand groupe est donné."""
        for valeur, montree in (
            (None, mr.t("unset")),
            ("5", "5"),
            ("500", "500"),
        ):
            with self.subTest(valeur=valeur):
                self.systeme.donnees["batch_size"] = valeur
                self.lancer()
                self.assertIn(
                    mr.t(AVERTISSEMENT_SESSION).format(
                        count=3, recipients=2, value=montree
                    ),
                    self.avertissement_de_session(),
                )
                self.assertFalse(self.avertissement_de_lot_present())

    def test_r4_limite_de_session_et_lot_trop_grand(self):
        """Plus de SEUIL_LOT refus par la limite de session avec un lot
        absent ou trop grand : l'avertissement du lot paraît à côté de
        celui de la session, car un lot plus petit réduit la somme des
        destinataires d'une session ; un lot sûr le fait taire."""
        self.systeme.donnees["failures"] = [
            echec(8000 + i, i, "S", "x@example.org", R452)
            for i in range(mr.SEUIL_LOT + 2)
        ]
        for valeur, attendu in ((None, True), ("500", True), ("10", False)):
            with self.subTest(valeur=valeur):
                self.systeme.donnees["batch_size"] = valeur
                self.lancer()
                self.assertIn(
                    mr.t(AVERTISSEMENT_SESSION).format(
                        count=mr.SEUIL_LOT + 2,
                        recipients=1,
                        value=valeur or mr.t("unset"),
                    ),
                    self.avertissement_de_session(),
                )
                self.assertEqual(self.avertissement_de_lot_present(), attendu)

    def test_r4_groupe_coupe_par_la_requete(self):
        """La requête coupe les destinataires à 300 caractères : le groupe
        se dit alors « au moins N ». Le 503 qui suit le 452 compte avec
        lui."""
        adresses = ", ".join(f"dest{i:03d}@example.org" for i in range(40))
        self.systeme.donnees["failures"] = [
            echec(1, 0, "Lettre", adresses[:300], R452),
            echec(2, 1, "Lettre", "a@example.org", R503),
        ]
        self.systeme.donnees["batch_size"] = "10"
        self.lancer()
        nombre = len(mr.RE_ADRESSE.findall(adresses[:300]))
        self.assertGreater(nombre, 10)
        self.assertIn(
            mr.t(AVERTISSEMENT_SESSION).format(
                count=2,
                recipients=mr.t("at least {count}").format(count=nombre),
                value="10",
            ),
            self.avertissement_de_session(),
        )
        echecs = [mr.Echec(e) for e in self.systeme.donnees["failures"]]
        self.assertEqual(echecs[0].nombre_destinataires(), (nombre, True))
        self.assertEqual(echecs[1].nombre_destinataires(), (1, False))
        self.assertIn("300", mr.requete_liste(30))

    def test_r4_une_liste_coupee_garde_le_au_moins(self):
        """Une liste coupée dit « au moins » même quand une liste entière
        compte plus d'adresses lisibles : la coupée en cache peut-être
        bien davantage."""
        longues = ", ".join(f"destinataire.long.{i:03d}@example.org" for i in range(40))
        coupee = longues[:300]
        lues = len(mr.RE_ADRESSE.findall(coupee))
        entiere = ", ".join(f"d{i}@example.org" for i in range(lues + 1))
        self.assertLess(len(entiere), 300)
        self.systeme.donnees["failures"] = [
            echec(1, 0, "Lettre", coupee, R452),
            echec(2, 1, "Lettre", entiere, R452),
        ]
        self.systeme.donnees["batch_size"] = "10"
        self.lancer()
        self.assertIn(
            mr.t(AVERTISSEMENT_SESSION).format(
                count=2,
                recipients=mr.t("at least {count}").format(count=lues + 1),
                value="10",
            ),
            self.avertissement_de_session(),
        )

    def test_r4_groupe_inconnu(self):
        self.systeme.donnees["failures"] = [echec(1, 0, "S", "", R452)]
        self.lancer()
        self.assertIn(mr.t("unknown"), self.avertissement_de_session())

    def json(self, *options):
        code = self.lancer("--json", *options)
        donnees = json.loads(self.sortie)
        self.assertEqual(donnees["exit_code"], code)
        return code, donnees

    def test_r13_json(self):
        code, donnees = self.json()
        self.assertEqual(
            list(donnees),
            [
                "database",
                "days",
                "failures",
                "counts",
                "batch_size",
                "servers",
                "resend",
                "exit_code",
            ],
        )
        self.assertEqual(code, 1)
        self.assertIsNone(donnees["resend"])
        self.assertNotIn("jean.dupont", self.sortie)
        self.assertEqual(
            list(donnees["failures"][0]),
            [
                "id",
                "date",
                "subject",
                "recipients",
                "cause",
                "class",
                "permanent",
                "document",
                "suspicious_addresses",
            ],
        )
        _code, donnees = self.json("--details")
        self.assertIn("jean.dupont@example.org", self.sortie)


class TestCauseMasquee(Base):
    """La raison d'un refus de destinataire nomme l'adresse : sans
    `--details`, elle ne sort ni au texte ni en JSON."""

    REFUS_554 = (
        "SMTPRecipientsRefused: {'marie.curie@example.org': (554, b'5.7.0 policy')}"
    )
    REFUS_550 = (
        "SMTPRecipientsRefused: {'jean.dupont@example.org': (550,"
        " b'5.1.1 <jean.dupont@example.org>: user unknown')}"
    )

    def setUp(self):
        super().setUp()
        self.systeme.donnees["failures"] = [
            echec(1, 0, "S", "marie.curie@example.org", self.REFUS_554),
            echec(2, 60, "S", "jean.dupont@example.org", self.REFUS_550),
        ]

    def test_texte_et_json_sans_details(self):
        self.assertEqual(self.lancer(), mr.CODE_RESTE)
        for nom in ("marie.curie", "jean.dupont"):
            self.assertNotIn(nom, self.sortie)
        self.assertIn("{'m***@example.org': (554", self.sortie)
        self.assertEqual(self.sortie.count("{'m***@example.org'"), 2)
        self.lancer("--json")
        for nom in ("marie.curie", "jean.dupont"):
            self.assertNotIn(nom, self.sortie)
        donnees = json.loads(self.sortie)
        par_id = {f["id"]: f for f in donnees["failures"]}
        self.assertIn("m***@example.org", par_id[1]["cause"])
        self.assertIn("j***@example.org", par_id[2]["cause"])

    def test_details_montre_tout(self):
        self.lancer("--details")
        self.assertIn("{'marie.curie@example.org': (554", self.sortie)
        self.lancer("--json", "--details")
        donnees = json.loads(self.sortie)
        self.assertIn("marie.curie@example.org", donnees["failures"][0]["cause"])
        self.assertIn("jean.dupont@example.org", donnees["failures"][1]["cause"])

    def test_masquer_texte(self):
        self.assertEqual(
            mr.masquer_texte("a jean@example.org, <b@example.net> fin"),
            "a j***@example.org, <b***@example.net> fin",
        )
        self.assertEqual(mr.masquer_texte(""), "")


class TestSelection(Base):
    def test_r5_tous(self):
        self.assertEqual(self.lancer("--resend", "all", "--yes"), mr.CODE_OK)
        self.assertEqual(self.ids_envoyes(), [7171, 7404, 7405, 7406, 7500])

    def test_r5_les_plus_anciens(self):
        self.lancer("--resend", "oldest", "2", "--yes")
        self.assertEqual(self.ids_envoyes(), [7171, 7404])

    def test_r5_ids(self):
        self.assertEqual(
            self.lancer("--resend", "ids", "7405,7406", "--yes"), mr.CODE_OK
        )
        self.assertEqual(self.ids_envoyes(), [7405, 7406])

    def test_r5_id_absent_de_la_liste(self):
        self.assertEqual(
            self.lancer("--resend", "ids", "99999", "--yes"), mr.CODE_RESTE
        )
        self.assertEqual(self.systeme.shells, [])
        self.assertIn("#99999", self.sortie)
        self.assertEqual(
            self.lancer("--resend", "ids", "7404,99999", "--yes"),
            mr.CODE_RESTE,
        )
        self.assertEqual(self.ids_envoyes(), [7404])

    def test_r5_ids_invalides(self):
        for valeur in (["ids", "x,1"], ["oldest", "0"], ["toutes"]):
            with self.subTest(valeur=valeur):
                with self.assertRaises(SystemExit) as fin:
                    self.lancer("--resend", *valeur)
                self.assertEqual(fin.exception.code, 2)

    def test_r6_sans_yes_hors_terminal(self):
        self.assertEqual(self.lancer("--resend", "all"), mr.CODE_RESTE)
        self.assertEqual(self.systeme.shells, [])
        self.assertIn("--yes", self.sortie)
        self.assertEqual(self.lancer("--yes"), mr.CODE_RESTE)
        self.assertEqual(self.systeme.shells, [])

    def test_r7_menu(self):
        self.systeme.interactif = True
        for reponses, attendus in (
            (["a"], [7171, 7404, 7405, 7406, 7500]),
            (["o", "3"], [7171, 7404, 7405]),
            (["i", "7404, 7406"], [7404, 7406]),
        ):
            with self.subTest(reponses=reponses):
                self.systeme.shells = []
                self.systeme.reponses = list(reponses)
                self.lancer()
                self.assertEqual(self.ids_envoyes(), attendus)
        for reponses in (
            [""],
            ["n"],
            [],
            [KeyboardInterrupt()],
            ["o", "0"],
            ["o", "-2"],
            ["i", "x"],
        ):
            with self.subTest(reponses=reponses):
                self.systeme.shells = []
                self.systeme.reponses = list(reponses)
                self.assertEqual(self.lancer(), mr.CODE_RESTE)
                self.assertEqual(self.systeme.shells, [])
                self.assertIn(mr.t("No mail resent."), self.sortie)

    def test_confirmation_de_resend_au_terminal(self):
        self.systeme.interactif = True
        question = mr.t("Resend {count} mail(s)? [y/N] ").format(count=5)
        for reponses in (["n"], [""], []):
            with self.subTest(reponses=reponses):
                self.systeme.shells, self.systeme.questions = [], []
                self.systeme.reponses = list(reponses)
                self.assertEqual(self.lancer("--resend", "all"), mr.CODE_RESTE)
                self.assertEqual(self.systeme.shells, [])
                self.assertEqual(self.systeme.questions, [question])
                self.assertIn(mr.t("No mail resent."), self.sortie)
        self.systeme.questions = []
        self.systeme.reponses = ["y"]
        self.assertEqual(self.lancer("--resend", "oldest", "2"), mr.CODE_OK)
        self.assertEqual(self.ids_envoyes(), [7171, 7404])
        self.assertEqual(
            self.systeme.questions,
            [mr.t("Resend {count} mail(s)? [y/N] ").format(count=2)],
        )

    def test_json_au_terminal_ne_demande_rien(self):
        self.systeme.interactif = True
        for options in ([], ["--resend", "all"]):
            with self.subTest(options=options):
                self.systeme.reponses = ["a"]
                self.systeme.questions = []
                self.assertEqual(self.lancer("--json", *options), 1)
                self.assertEqual(self.systeme.questions, [])
                self.assertEqual(self.systeme.shells, [])
                json.loads(self.sortie)

    def test_list_et_resend_s_excluent(self):
        with self.assertRaises(SystemExit) as fin:
            self.lancer("--list", "--resend", "all")
        self.assertEqual(fin.exception.code, 2)

    def test_list_ne_demande_rien(self):
        self.systeme.interactif = True
        self.systeme.reponses = ["a"]
        self.assertEqual(self.lancer("--list"), mr.CODE_RESTE)
        self.assertEqual(self.systeme.shells, [])

    def test_r8_simulation(self):
        self.assertEqual(
            self.lancer("--dry-run", "--resend", "all", "--yes"), mr.CODE_RESTE
        )
        self.assertEqual(self.systeme.shells, [])
        self.assertIn("runuser -u demo -- env", self.sortie)
        self.assertIn("bash ./odoo_bin.sh shell -c", self.sortie)
        self.assertIn("action_retry", self.sortie)
        self.assertIn("IDS = [7171, 7404, 7405, 7406, 7500]", self.sortie)


class TestRenvoi(Base):
    def test_r9_commande_et_script(self):
        self.lancer("--resend", "ids", "7404", "--yes")
        (shell,) = self.systeme.shells
        argv = shell["argv"]
        self.assertEqual(argv[:5], ["runuser", "-u", "demo", "--", "env"])
        conf = os.path.join(self.wd, "config.conf")
        self.assertIn(f"ODOO_RC={conf}", argv)
        self.assertIn("LANG=C.UTF-8", argv)
        self.assertTrue(any(a.startswith("HOME=") for a in argv))
        # Le shell passe par l'interpréteur de l'unité et par le
        # odoo_bin.sh que lance run.sh.
        fin = argv[argv.index("/bin/bash") :]
        self.assertEqual(
            fin,
            [
                "/bin/bash",
                "./odoo_bin.sh",
                "shell",
                "-c",
                conf,
                "-d",
                "base_essai",
                "--no-http",
                "--workers=0",
                "--max-cron-threads=0",
            ],
        )
        self.assertEqual(shell["cwd"], self.wd)
        source = shell["source"]
        self.assertTrue(source.startswith("IDS = [7404]\n"))
        for morceau in (
            "action_retry",
            "write({'state': 'outgoing'})",
            ".filtered(lambda m: m.state == 'exception')",
            "exists()",
            "env.cr.commit()",
        ):
            self.assertIn(morceau, source)
        self.assertNotIn("UPDATE", source.upper().replace("UPDATE_", ""))
        for requete in self.systeme.requetes:
            self.assertNotIn("UPDATE ", requete["argv"][-1].upper())

    def bilan(self, donnees, code=0, stderr=""):
        sortie = "\n".join([mr.DEBUT_JSON, json.dumps(donnees), mr.FIN_JSON])
        self.systeme.reponse_shell = (code, sortie, stderr)

    def test_r10_une_partie_ignoree(self):
        self.bilan({"requeued": [7171, 7405], "skipped": [7404], "method": "write"})
        code = self.lancer("--resend", "ids", "7171,7404,7405", "--yes")
        self.assertEqual(code, mr.CODE_RESTE)
        self.assertIn("#7171, #7405", self.sortie)
        self.assertIn("#7404", self.sortie)

    def test_r13_json_du_renvoi(self):
        code = self.lancer("--json", "--resend", "ids", "7404,99999", "--yes")
        renvoi = json.loads(self.sortie)["resend"]
        self.assertEqual(code, mr.CODE_RESTE)
        self.assertEqual(
            renvoi,
            {
                "requested": [7404],
                "requeued": [7404],
                "skipped": [],
                "not_listed": [99999],
                "method": "action_retry",
                "interval": 0,
                "send_now": False,
                "outcomes": {},
                "dry_run": False,
                "trace": "journal",
            },
        )
        self.systeme.shells = []
        self.lancer("--json", "--dry-run", "--resend", "oldest", "2", "--yes")
        renvoi = json.loads(self.sortie)["resend"]
        self.assertEqual(self.systeme.shells, [])
        self.assertTrue(renvoi["dry_run"])
        self.assertEqual(renvoi["requested"], [7171, 7404])
        self.assertEqual(renvoi["requeued"], [])

    def test_ordre_de_la_liste(self):
        """`oldest N` prend les N premiers : l'ordre vient de la requête."""
        self.lancer("--list")
        sql = self.systeme.requetes[0]["argv"][-1]
        self.assertIn("json_agg(f ORDER BY f.date, f.id)", sql)

    def test_r10_tous_remis(self):
        self.assertEqual(self.lancer("--resend", "all", "--yes"), mr.CODE_OK)
        self.assertIn("Mail: Email Queue Manager", self.sortie)

    def test_r10_sans_sentinelle_ou_delai(self):
        self.systeme.reponse_shell = (1, "pas de JSON", "Traceback\nboom\n")
        self.assertEqual(self.lancer("--resend", "all", "--yes"), mr.CODE_REFUS)
        self.assertIn("boom", self.sortie)
        self.systeme.shells = []
        self.systeme.reponse_shell = (124, "", "timeout")
        self.assertEqual(self.lancer("--resend", "all", "--yes"), mr.CODE_REFUS)
        # Une validation a pu précéder l'arrêt : le message le dit.
        self.assertIn(
            mr.t(
                "The Odoo shell exceeded {seconds} s and was stopped: whether"
                " the mails were requeued is unknown; list them again."
            ).format(seconds=mr.DELAI_SHELL),
            self.sortie,
        )

    def test_les_options_de_l_unite_suivent_le_shell(self):
        """Défaut d'un shell qui perd l'`--addons-path` de l'unité : les
        modules du shell ne seraient plus ceux du serveur. Les options de
        run.sh propres à ERPLibre sont retirées, la base de l'unité
        aussi."""
        self.systeme.execstart = (
            "/bin/bash {wd}/run.sh --auto-erplibre"
            " --addons-path=/srv/exemple/addons -d autre_db"
        )
        self.lancer("--resend", "ids", "7404", "--yes")
        (shell,) = self.systeme.shells
        argv = shell["argv"]
        fin = argv[argv.index("./odoo_bin.sh") :]
        self.assertEqual(
            fin[:3],
            ["./odoo_bin.sh", "shell", "--addons-path=/srv/exemple/addons"],
        )
        self.assertNotIn("--auto-erplibre", argv)
        # La base de l'unité, retirée de ses options, revient une seule
        # fois, après `-c`.
        self.assertEqual(argv.count("-d"), 1)
        self.assertEqual(argv[argv.index("-d") + 1], "autre_db")

    def test_odoo_bin_direct_et_son_fichier_verifie(self):
        self.systeme.execstart = (
            "/srv/exemple/venv/bin/python /srv/exemple/odoo/odoo-bin"
            " --addons-path=/srv/exemple/addons"
        )
        self.lancer("--resend", "ids", "7404", "--yes")
        (shell,) = self.systeme.shells
        argv = shell["argv"]
        fin = argv[argv.index("/srv/exemple/venv/bin/python") :]
        self.assertEqual(
            fin[:4],
            [
                "/srv/exemple/venv/bin/python",
                "/srv/exemple/odoo/odoo-bin",
                "shell",
                "--addons-path=/srv/exemple/addons",
            ],
        )

    def test_sans_lanceur_la_liste_reste_le_renvoi_refuse(self):
        self.systeme.execstart = "/bin/sh -c 'cd /srv/exemple && ./run.sh'"
        conf = os.path.join(self.wd, "config.conf")
        self.assertEqual(self.lancer("--list", "--odoo-conf", conf), mr.CODE_RESTE)
        self.assertEqual(
            self.lancer("--resend", "all", "--yes", "--odoo-conf", conf),
            mr.CODE_REFUS,
        )
        self.assertEqual(self.systeme.shells, [])
        self.assertIn("ExecStart", self.erreurs)

    def test_r10_odoo_bin_absent(self):
        self.systeme.odoo_bin = False
        self.assertEqual(self.lancer("--resend", "all", "--yes"), mr.CODE_REFUS)
        self.assertEqual(self.systeme.requetes, [])
        self.assertIn("odoo_bin.sh", self.erreurs)

    def test_r11_droits(self):
        self.systeme.euid_valeur = 1000
        self.systeme.courant = "autre"
        self.assertEqual(self.lancer(), mr.CODE_REFUS)
        self.assertIn("sudo", self.erreurs)
        self.assertEqual(self.systeme.requetes, [])
        self.assertEqual(self.lancer("--dry-run"), mr.CODE_OK)
        self.assertIn("psql", self.sortie)
        self.assertEqual(self.systeme.requetes, [])
        self.systeme.courant = "demo"
        self.lancer("--resend", "all", "--yes")
        self.assertEqual(self.systeme.requetes[-1]["argv"][0], "psql")
        self.assertEqual(self.systeme.shells[-1]["argv"][0], "env")

    def test_r11_psql_en_echec(self):
        self.systeme.psql = (2, "", 'database "base_essai" does not exist')
        self.assertEqual(self.lancer(), mr.CODE_REFUS)
        self.assertIn("does not exist", self.erreurs)

    def test_r12_base_invalide(self):
        for base in ("-x", "a" * 64, "a;b"):
            with self.subTest(base=base):
                with self.assertRaises(SystemExit) as fin:
                    self.lancer("--db", base)
                self.assertEqual(fin.exception.code, 2)


class FauxCourriels:
    """Un jeu d'enregistrements `mail.mail` réduit à ce que lit le script
    du shell : `etats` est partagé {id: état}, un id absent est un
    courriel supprimé."""

    def __init__(self, etats, ids=()):
        self.etats = etats
        self.ids = list(ids)

    def _avec(self, ids):
        return type(self)(self.etats, ids)

    def sudo(self):
        return self

    def browse(self, ids):
        return self._avec(ids)

    def exists(self):
        return self._avec([i for i in self.ids if i in self.etats])

    def filtered(self, test):
        return self._avec(
            [i for i in self.ids if test(types.SimpleNamespace(state=self.etats[i]))]
        )

    def write(self, valeurs):
        for i in self.ids:
            self.etats[i] = valeurs["state"]


class FauxCourrielsRetry(FauxCourriels):
    def action_retry(self):
        for i in self.ids:
            self.etats[i] = "outgoing"


class FauxCourrielsRetryPartiel(FauxCourriels):
    """`action_retry` qui laisse le courriel 3 en échec : le bilan ne
    doit compter que ce qui est réellement passé à `outgoing`."""

    def action_retry(self):
        for i in self.ids:
            if i != 3:
                self.etats[i] = "outgoing"


class TestScriptDuShell(unittest.TestCase):
    """Le script donné à `odoo shell`, exécuté sur un faux `env`."""

    def executer(self, classe):
        etats = {1: "exception", 2: "sent", 3: "exception"}
        valides = []

        class Env(dict):
            cr = types.SimpleNamespace(commit=lambda: valides.append(1))

        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            exec(
                mr.script_renvoi([1, 2, 3, 99]),
                {"env": Env({"mail.mail": classe(etats)})},
            )
        self.assertEqual(valides, [1])
        return mr.lire_bilan(sortie.getvalue()), etats

    def test_avec_action_retry(self):
        bilan, etats = self.executer(FauxCourrielsRetry)
        self.assertEqual(bilan["method"], "action_retry")
        self.assertEqual(bilan["requeued"], [1, 3])
        self.assertEqual(bilan["skipped"], [2, 99])
        self.assertEqual(bilan["requested"], [1, 2, 3, 99])
        self.assertEqual(etats, {1: "outgoing", 2: "sent", 3: "outgoing"})

    def test_bilan_lu_apres_la_remise(self):
        bilan, etats = self.executer(FauxCourrielsRetryPartiel)
        self.assertEqual(bilan["requeued"], [1])
        self.assertEqual(bilan["skipped"], [2, 3, 99])
        self.assertEqual(etats[3], "exception")

    def test_sans_action_retry(self):
        bilan, etats = self.executer(FauxCourriels)
        self.assertEqual(bilan["method"], "write")
        self.assertEqual(bilan["requeued"], [1, 3])
        self.assertEqual(bilan["skipped"], [2, 99])
        self.assertEqual(etats[2], "sent")


class TestShellReel(unittest.TestCase):
    """`Systeme.shell_odoo` sur de vrais processus : au délai dépassé, le
    petit-enfant (le python d'Odoo derrière runuser et bash) meurt aussi
    et ne valide rien."""

    def test_delai_tue_le_groupe(self):
        with tempfile.TemporaryDirectory() as dossier:
            marque = os.path.join(dossier, "valide")
            petit_enfant = (
                "import sys, time; sys.stdin.read(); time.sleep(1.0);"
                f" open({marque!r}, 'w').write('commit')"
            )
            enfant = (
                "import subprocess, sys;"
                f" subprocess.run([sys.executable, '-c', {petit_enfant!r}])"
            )
            systeme = mr.Systeme(interactif=False)
            debut = time.monotonic()
            code, sortie, erreurs = systeme.shell_odoo(
                [sys.executable, "-c", enfant], dossier, "IDS = [1]\n", 0.3
            )
            self.assertEqual((code, sortie, erreurs), (124, "", "timeout"))
            self.assertLess(time.monotonic() - debut, 1.0)
            time.sleep(1.2)
            self.assertFalse(os.path.exists(marque))

    def test_reponse_normale(self):
        systeme = mr.Systeme(interactif=False)
        code, sortie, _erreurs = systeme.shell_odoo(
            [sys.executable, "-c", "import sys; print(sys.stdin.read())"],
            None,
            "bonjour",
            10,
        )
        self.assertEqual((code, sortie.strip()), (0, "bonjour"))
        code, _sortie, _erreurs = systeme.shell_odoo(
            ["/chemin/absent/odoo_bin"], None, "", 10
        )
        self.assertEqual(code, 127)


class TestInterruptionEtImprevu(Base):
    def test_ctrl_c_rend_130(self):
        def interrompre(*_a, **_k):
            raise KeyboardInterrupt

        self.systeme.requete = interrompre
        self.assertEqual(self.lancer(), mr.CODE_INTERROMPU)

    def test_erreur_imprevue_rend_2(self):
        self.systeme.donnees["failures"] = [{"id": "pas un nombre"}]
        self.assertEqual(self.lancer(), mr.CODE_REFUS)
        self.assertIn("pas un nombre", self.erreurs)
        self.assertEqual(self.lancer("--json"), mr.CODE_REFUS)
        self.assertEqual(json.loads(self.sortie), {"exit_code": 2})


def champ_base(base, origine):
    """Le motif de la seule ligne du champ Database qui porte `base
    (origine)`, ancré : la ligne de détail `--db base (profile)` ne le
    satisfait pas."""
    return re.compile(
        r"^  "
        + re.escape(mr.t("Database"))
        + r" +"
        + re.escape(f"{base} ({origine})")
        + r"$",
        re.M,
    )


class TestProfil(Base):
    """Le profil JSON de l'instance (groupe `mail_retry`, alias
    `instance.db`) : valeurs appliquées et montrées, la ligne de commande
    gagne, les options exclues ne s'y persistent pas."""

    DOC = {
        "version": 1,
        "service": UNITE,
        "instance": {"db": "exemple_db"},
        "mail_retry": {"days": 14, "timeout": 120},
    }

    def ecrire_profil(self, doc=None, groupe=None):
        doc = json.loads(json.dumps(self.DOC if doc is None else doc))
        if groupe is not None:
            doc["mail_retry"].update(groupe)
        chemin = os.path.join(profil.RACINE_PROFILS, f"{UNITE}.json")
        with open(chemin, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        os.chmod(chemin, 0o644)
        self.addCleanup(os.remove, chemin)
        return chemin

    def ligne(self, option, valeur):
        return mr.t("{option} {value} (profile)").format(option=option, value=valeur)

    def test_construire_parseur_sans_analyse(self):
        parser = mr.construire_parseur()
        dests = {action.dest for action in parser._actions}
        self.assertTrue({"days", "timeout", "verbose", "db"} <= dests)
        self.assertNotIn("profile", dests)
        args = parser.parse_args(["--list", "--resend", "all"])
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as fin:
                mr.valider(parser, args)
        self.assertEqual(fin.exception.code, 2)

    def test_valeurs_appliquees_et_montrees(self):
        self.ecrire_profil()
        args = mr.analyser(["--service", UNITE])
        self.assertEqual((args.days, args.timeout), (14, 120))
        self.assertEqual(args.db, "exemple_db")
        self.assertEqual(args.profil.origine("days"), "profil")
        self.assertEqual(args.profil.origine("verbose"), "defaut")
        self.lancer("--list")
        self.assertIn("interval '14 days'", self.systeme.requetes[-1]["argv"][-1])
        self.assertIn(self.ligne("--days", 14), self.sortie)
        self.assertEqual(
            self.lancer("--dry-run", "--resend", "all", "--yes"),
            mr.CODE_RESTE,
            self.erreurs,
        )
        # `--resend` renvoie ce que liste `--days` : la fenêtre du profil
        # est écartée, le défaut s'applique.
        self.assertIn(
            f"interval '{mr.JOURS_PAR_DEFAUT} days'",
            self.systeme.requetes[-1]["argv"][-1],
        )
        self.assertNotIn(self.ligne("--days", 14), self.sortie)
        self.assertIn(
            mr.t("{option} from the profile ignored: {reason}").format(
                option="--days",
                reason=mr.t("--resend selects from the list: give --days explicitly"),
            ),
            self.sortie,
        )
        self.assertIn(mr.t("Profile"), self.sortie)
        for option, valeur in (
            ("--timeout", 120),
            ("--db", "exemple_db"),
        ):
            self.assertIn(self.ligne(option, valeur), self.sortie)
        # En simulation, les valeurs du profil précèdent les commandes.
        self.assertLess(
            self.sortie.index(self.ligne("--timeout", 120)),
            self.sortie.index("(simulation)"),
        )
        self.assertEqual(self.systeme.shells, [])

    def test_champ_base_dit_son_origine(self):
        """Le champ Database dit « profile » pour une base du profil, et
        `--db` pour une base tapée ; la ligne de détail du profil ne
        suffit pas à le satisfaire."""
        self.ecrire_profil()
        self.lancer("--list")
        self.assertRegex(self.sortie, champ_base("exemple_db", mr.t("profile")))
        self.lancer("--list", "--db", "base_essai")
        self.assertRegex(self.sortie, champ_base("base_essai", "--db"))

    def test_delai_du_profil_pour_le_shell(self):
        self.ecrire_profil()
        self.assertEqual(self.lancer("--resend", "ids", "7404", "--yes"), mr.CODE_OK)
        self.assertEqual(self.systeme.shells[-1]["delai"], 120)

    def test_intervalle_du_profil_jusqu_au_shell(self):
        """`mail_retry.interval` du profil fait le script espacé ;
        `--interval 0` l'écarte, et le renvoi se fait en file."""
        self.ecrire_profil(groupe={"interval": 12})
        nombre = len(ECHECS)
        self.assertEqual(self.lancer("--resend", "all", "--yes"), mr.CODE_OK)
        shell = self.systeme.shells[-1]
        self.assertIn("INTERVAL = 12\n", shell["source"])
        self.assertIn("SEND_NOW = False\n", shell["source"])
        self.assertEqual(shell["delai"], 120 + nombre * (12 + mr.DELAI_SMTP))
        self.lancer("--resend", "all", "--yes", "--interval", "0")
        shell = self.systeme.shells[-1]
        self.assertIn("INTERVAL = 0\n", shell["source"])
        self.assertIn("SEND_NOW = False\n", shell["source"])
        self.assertEqual(shell["delai"], 120)

    def test_send_now_ecarte_l_intervalle_du_profil(self):
        self.ecrire_profil(groupe={"interval": 12})
        nombre = len(ECHECS)
        self.assertEqual(
            self.lancer("--resend", "all", "--yes", "--send-now"), mr.CODE_OK
        )
        shell = self.systeme.shells[-1]
        self.assertIn("INTERVAL = 0\n", shell["source"])
        self.assertIn("SEND_NOW = True\n", shell["source"])
        self.assertEqual(shell["delai"], 120 + nombre * mr.DELAI_SMTP)
        self.assertIn(
            mr.t("{option} from the profile ignored: {reason}").format(
                option="--interval",
                reason=mr.t("--send-now sends in one batch, without spacing"),
            ),
            self.sortie,
        )

    def test_send_now_et_intervalle_tapes_refuses(self):
        for profil_ in (None, {"interval": 12}):
            with self.subTest(profil=profil_):
                if profil_ is not None:
                    self.ecrire_profil(groupe=profil_)
                with contextlib.redirect_stderr(io.StringIO()) as erreurs:
                    with self.assertRaises(SystemExit) as fin:
                        mr.analyser(
                            [
                                "--service",
                                UNITE,
                                "--resend",
                                "all",
                                "--yes",
                                "--interval",
                                "5",
                                "--send-now",
                            ]
                        )
                self.assertEqual(fin.exception.code, 2)
                self.assertIn(
                    mr.t(
                        "--send-now sends in one batch: it cannot be combined"
                        " with --interval greater than 0."
                    ),
                    erreurs.getvalue(),
                )
        args = mr.analyser(
            ["--service", UNITE, "--resend", "all", "--interval", "0"] + ["--send-now"]
        )
        self.assertTrue(args.send_now)

    def test_la_ligne_de_commande_gagne(self):
        self.ecrire_profil()
        args = mr.analyser(["--service", UNITE, "--days", "7"])
        self.assertEqual((args.days, args.timeout), (7, 120))
        self.assertEqual(args.profil.origine("days"), "cli")
        self.lancer("--days", "7", "--db", "base_essai")
        self.assertIn("interval '7 days'", self.systeme.requetes[-1]["argv"][-1])
        self.assertNotIn(self.ligne("--days", 14), self.sortie)
        self.assertIn(
            mr.t("{option}: the command line wins over the profile").format(
                option="--days"
            ),
            self.sortie,
        )
        self.assertIn("base_essai", self.sortie)

    def test_no_profile_et_profile_unset(self):
        self.ecrire_profil()
        args = mr.analyser(["--service", UNITE, "--no-profile"])
        self.assertFalse(args.profil.actif)
        self.assertEqual((args.days, args.timeout), (30, mr.DELAI_SHELL))
        self.assertIsNone(args.db)
        self.lancer("--no-profile")
        self.assertNotIn(mr.t("Profile"), self.sortie)
        self.assertIn("interval '30 days'", self.systeme.requetes[-1]["argv"][-1])
        args = mr.analyser(["--service", UNITE, "--profile-unset", "days"])
        self.assertEqual((args.days, args.timeout), (30, 120))

    def test_options_exclues_jamais_appliquees(self):
        # Vie privée, objet, sécurité, mode, format : aucune ne s'applique
        # depuis le profil, chacune est écartée avec un ATTN.
        exclues = {
            "details": True,
            "resend": ["all"],
            "yes": True,
            "list": True,
            "dry_run": True,
            "json": True,
            "user": "autre",
        }
        self.ecrire_profil(groupe=exclues)
        args = mr.analyser(["--service", UNITE])
        self.assertFalse(args.details or args.yes or args.list)
        self.assertFalse(args.dry_run or args.json)
        self.assertIsNone(args.resend)
        self.assertIsNone(args.user)
        self.assertEqual(sorted(e.dest for e in args.profil.ecartees), sorted(exclues))
        self.assertNotIn("details", args.profil.valeurs)
        # `yes` du profil ne confirme pas un `--resend` tapé.
        self.assertEqual(self.lancer("--resend", "all"), mr.CODE_RESTE)
        self.assertEqual(self.systeme.shells, [])
        self.assertNotIn("jean.dupont", self.sortie)
        self.assertIn(
            mr.t("{key} is not a profile setting ({reason}), ignored").format(
                key="mail_retry.details",
                reason=mr.t(profil.RAISONS["vie_privee"]),
            ),
            self.sortie,
        )

    def test_cle_inconnue_et_alias_dans_son_groupe(self):
        self.ecrire_profil(groupe={"db": "autre_db", "jours": 3})
        args = mr.analyser(["--service", UNITE])
        self.assertEqual(args.db, "exemple_db")
        self.assertEqual(args.profil.inconnues, ["mail_retry.db", "mail_retry.jours"])
        self.lancer()
        for cle in ("mail_retry.db", "mail_retry.jours"):
            self.assertIn(
                mr.t("unknown key {key}, ignored").format(key=cle),
                self.sortie,
            )

    def test_valeur_invalide_refusee_en_code_2(self):
        chemin = self.ecrire_profil(groupe={"days": 0})
        erreurs = io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            with self.assertRaises(SystemExit) as fin:
                mr.main(["--service", UNITE], self.systeme, None, io.StringIO())
        self.assertEqual(fin.exception.code, 2)
        self.assertIn(chemin, erreurs.getvalue())
        self.assertIn("mail_retry.days", erreurs.getvalue())
        self.assertEqual(self.systeme.requetes, [])

    def test_profile_explicite_nomme_le_service(self):
        chemin = self.ecrire_profil()
        flux, erreurs = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            code = mr.main(["--profile", chemin], self.systeme, None, flux)
        self.assertEqual(code, mr.CODE_RESTE, erreurs.getvalue())
        show = [a for a in self.systeme.appels if a[:2] == ["systemctl", "show"]]
        self.assertTrue(show)
        self.assertTrue(all(UNITE in a for a in show))
        self.assertIn("interval '14 days'", self.systeme.requetes[-1]["argv"][-1])

    def test_json_porte_le_profil_et_avertit_sur_stderr(self):
        chemin = self.ecrire_profil(groupe={"details": True})
        code = self.lancer("--json")
        donnees = json.loads(self.sortie)
        self.assertEqual(donnees["exit_code"], code)
        self.assertEqual(list(donnees)[-2:], ["profile", "exit_code"])
        self.assertEqual(donnees["profile"]["path"], chemin)
        self.assertEqual(
            donnees["profile"]["values"],
            {"--days": 14, "--timeout": 120, "--db": "exemple_db"},
        )
        self.assertEqual(
            [i["key"] for i in donnees["profile"]["ignored"]],
            ["mail_retry.details"],
        )
        self.assertNotIn("jean.dupont", self.sortie)
        self.assertIn("[ATTN]", self.erreurs)
        self.assertIn("mail_retry.details", self.erreurs)

    def test_json_sans_liste_porte_le_profil(self):
        self.ecrire_profil()
        self.systeme.psql = (2, "", "connexion refusée")
        code = self.lancer("--json")
        self.assertEqual(code, mr.CODE_REFUS)
        donnees = json.loads(self.sortie)
        self.assertEqual(list(donnees), ["profile", "exit_code"])

    def test_json_sans_profil_sans_cle(self):
        _code = self.lancer("--json")
        self.assertNotIn("profile", json.loads(self.sortie))


class FauxCurseur:
    """Le curseur d'un faux `env` : `commit`, `rollback`, et la lecture
    des états par SQL que fait `etats()` dans le script du shell."""

    def __init__(self, etats):
        self.etats = etats
        self.valides = 0
        self.annules = 0
        self.lus = []

    def commit(self):
        self.valides += 1

    def rollback(self):
        self.annules += 1

    def execute(self, sql, parametres):
        assert sql.startswith("SELECT id, state FROM mail_mail"), sql
        self.lus = [(i, self.etats[i]) for i in parametres[0] if i in self.etats]

    def fetchall(self):
        return list(self.lus)


class FauxCourrielsEnvoi(FauxCourriels):
    """Des `mail.mail` qui s'envoient : `issues` dit ce que devient
    chaque id à l'envoi — `sent`, `deleted` (ligne supprimée, comme
    `auto_delete`), `exception`, ou `raise` (le shell lève)."""

    issues = {}
    envois = []

    def browse(self, ids):
        return self._avec([ids] if isinstance(ids, int) else ids)

    def __len__(self):
        return len(self.ids)

    @property
    def state(self):
        (i,) = self.ids
        return self.etats[i]

    def mark_outgoing(self):
        self.write({"state": "outgoing"})

    def _envoyer(self, ids):
        for i in ids:
            if self.etats.get(i) != "outgoing":
                continue
            issue = self.issues.get(i, "sent")
            if issue == "raise":
                raise RuntimeError("panne inventée")
            if issue == "deleted":
                del self.etats[i]
            else:
                self.etats[i] = issue

    def send(self, auto_commit=False):
        assert auto_commit is True
        type(self).envois.append(list(self.ids))
        self._envoyer(self.ids)

    def process_email_queue(self, ids=None):
        type(self).envois.append(sorted(ids))
        self._envoyer(ids)

    def action_retry(self):
        for i in self.ids:
            self.etats[i] = "outgoing"


class TestScriptEnvoi(unittest.TestCase):
    """Les scripts `--send-now` et `--interval`, exécutés sur un faux
    `env` : chaque courriel est rapporté envoyé, supprimé, en échec ou en
    erreur ; un courriel déjà renvoyé est ignoré ; l'attente sépare deux
    envois et jamais un courriel ignoré."""

    def executer(self, intervalle, envoyer, issues, etats=None, pendant_attente=None):
        etats = etats or {
            1: "exception",
            2: "exception",
            3: "exception",
            4: "sent",
            5: "exception",
        }
        curseur = FauxCurseur(etats)

        class Courriels(FauxCourrielsEnvoi):
            pass

        Courriels.issues = issues
        Courriels.envois = []

        class Env(dict):
            cr = curseur

        attentes = []

        def attendre(secondes):
            attentes.append(secondes)
            if pendant_attente is not None:
                pendant_attente(curseur, etats)

        sortie = io.StringIO()
        with (
            contextlib.redirect_stdout(sortie),
            unittest.mock.patch("time.sleep", attendre),
        ):
            exec(
                mr.script_renvoi([1, 2, 3, 4, 5, 99], intervalle, envoyer),
                {"env": Env({"mail.mail": Courriels(etats)})},
            )
        return mr.lire_bilan(sortie.getvalue()), Courriels.envois, attentes

    def test_espace_un_par_un(self):
        bilan, envois, attentes = self.executer(
            7, False, {2: "deleted", 3: "exception", 5: "raise"}
        )
        self.assertEqual(bilan["method"], "send")
        self.assertEqual(envois, [[1], [2], [3], [5]])
        self.assertEqual(attentes, [7, 7, 7])
        self.assertEqual(bilan["requeued"], [1, 2, 3, 5])
        self.assertEqual(bilan["skipped"], [4, 99])
        self.assertEqual(
            bilan["outcomes"],
            {"1": "sent", "2": "deleted", "3": "exception", "5": "error"},
        )
        self.assertEqual(bilan["errors"], {"5": "RuntimeError"})

    def test_espace_attend_hors_transaction_et_relit_apres(self):
        """Chaque attente suit la fin de la transaction, et le courriel
        suivant est relu après elle : renvoyé depuis Odoo pendant
        l'attente, il est ignoré, sans erreur."""
        annules = []

        def pendant(curseur, etats):
            annules.append(curseur.annules)
            if len(annules) == 1:
                etats[2] = "sent"

        bilan, envois, attentes = self.executer(7, False, {}, pendant_attente=pendant)
        self.assertEqual(annules, [1, 2, 3])
        self.assertEqual(envois, [[1], [3], [5]])
        self.assertEqual(bilan["requeued"], [1, 3, 5])
        self.assertEqual(bilan["skipped"], [2, 4, 99])
        self.assertEqual(bilan["errors"], {})
        self.assertNotIn("2", bilan["outcomes"])

    def test_envoi_immediat_apres_la_file(self):
        bilan, envois, attentes = self.executer(0, True, {1: "deleted", 3: "exception"})
        self.assertEqual(bilan["method"], "action_retry+process_email_queue")
        self.assertEqual(envois, [[1, 2, 3, 5]])
        self.assertEqual(attentes, [])
        self.assertEqual(
            bilan["outcomes"],
            {"1": "deleted", "2": "sent", "3": "exception", "5": "sent"},
        )

    def test_sans_envoi_aucune_issue(self):
        bilan, envois, _attentes = self.executer(0, False, {})
        self.assertEqual(envois, [])
        self.assertEqual(bilan["outcomes"], {})
        self.assertEqual(bilan["requeued"], [1, 2, 3, 5])


class TestEnvoiParLeShell(Base):
    """Le renvoi qui envoie (`--send-now`, `--interval`) : script, délai
    proportionnel au nombre de courriels, issues rapportées et code."""

    def bilan(self, issues, ignores=()):
        demandes = sorted(int(i) for i in issues)
        donnees = {
            "requested": demandes + list(ignores),
            "requeued": demandes,
            "skipped": list(ignores),
            "method": "send",
            "outcomes": {str(k): v for k, v in issues.items()},
            "errors": {},
        }
        sortie = "\n".join([mr.DEBUT_JSON, json.dumps(donnees), mr.FIN_JSON])
        self.systeme.reponse_shell = (0, sortie, "")

    def test_intervalle_et_delai(self):
        self.bilan({7171: "sent", 7404: "deleted", 7405: "sent"})
        code = self.lancer("--resend", "oldest", "3", "--yes", "--interval", "5")
        self.assertEqual(code, mr.CODE_OK)
        (shell,) = self.systeme.shells
        self.assertIn("INTERVAL = 5\n", shell["source"])
        self.assertIn("mail.send(auto_commit=True)", shell["source"])
        self.assertEqual(shell["delai"], mr.DELAI_SHELL + 3 * (5 + 60))
        self.assertIn(
            mr.t("{count} mail(s) sent ({ids}).").format(count=2, ids="#7171, #7405"),
            self.sortie,
        )
        self.assertNotIn("--send-now", self.sortie)

    def test_envoi_immediat_et_nouvel_echec(self):
        self.bilan({7404: "sent", 7405: "exception"})
        code = self.lancer("--resend", "ids", "7404,7405", "--yes", "--send-now")
        self.assertEqual(code, mr.CODE_RESTE)
        (shell,) = self.systeme.shells
        self.assertIn("SEND_NOW = True", shell["source"])
        self.assertIn("process_email_queue(ids=requeued)", shell["source"])
        self.assertEqual(shell["delai"], mr.DELAI_SHELL + 2 * 60)
        self.assertIn(
            mr.t("{count} mail(s) failed again ({ids}): list them again.").format(
                count=1, ids="#7405"
            ),
            self.sortie,
        )

    def test_file_seule_explique_l_envoi_immediat(self):
        self.assertEqual(self.lancer("--resend", "all", "--yes"), mr.CODE_OK)
        (shell,) = self.systeme.shells
        self.assertEqual(shell["delai"], mr.DELAI_SHELL)
        self.assertIn("SEND_NOW = False", shell["source"])
        self.assertIn(
            mr.t(
                "The scheduled action 'Mail: Email Queue Manager' sends them"
                " at its next run, every hour by default in Odoo 18. To send"
                " now: --send-now, or in Odoo, Settings > Technical >"
                " Scheduled Actions > Mail: Email Queue Manager > Run"
                " Manually. Run this tool again to see what failed again."
            ),
            self.sortie,
        )

    def test_simulation_montre_le_delai(self):
        self.lancer("--dry-run", "--resend", "all", "--yes", "--interval", "2")
        self.assertEqual(self.systeme.shells, [])
        self.assertIn(
            mr.t("Odoo shell time limit: {seconds} s").format(
                seconds=mr.DELAI_SHELL + 5 * 62
            ),
            self.sortie,
        )

    def test_valeurs_refusees(self):
        for options in (
            ["--interval", "-1"],
            ["--interval", "3601"],
            ["--interval", "x"],
            ["--sent", "0"],
            ["--list", "--send-now"],
            ["--all-databases", "--resend", "all"],
            ["--all-databases", "--send-now"],
        ):
            with self.subTest(options=options):
                with self.assertRaises(SystemExit) as fin:
                    self.lancer(*options)
                self.assertEqual(fin.exception.code, 2)


class TestTrace(Base):
    """Chaque renvoi lancé laisse une trace : `logger`, sinon le fichier
    de repli, sinon un avertissement. Jamais d'adresse ni de sujet."""

    def test_trace_par_logger(self):
        with unittest.mock.patch.dict(os.environ, {"SUDO_USER": "operateur"}):
            self.lancer("--resend", "ids", "7404,7405", "--yes")
        (trace,) = self.systeme.traces
        for morceau in (
            "user=operateur",
            "account=demo",
            f"unit={UNITE}",
            "database=base_essai",
            "mode=queue",
            "requested=7404,7405",
            "method=action_retry",
            "requeued=7404,7405",
            "exit=0",
        ):
            self.assertIn(morceau, trace)
        self.assertNotIn("@", trace)
        self.assertNotIn("Bienvenue", trace)
        self.assertIn(
            mr.t("Resend traced in the system journal ({tag}).").format(
                tag=mr.ETIQUETTE_TRACE
            ),
            self.sortie,
        )
        self.assertFalse(os.path.exists(self.systeme.dossier_trace))

    def test_repli_sur_le_fichier(self):
        self.systeme.code_logger = 127
        self.lancer("--resend", "ids", "7404", "--yes", "--interval", "3")
        chemin = os.path.join(self.systeme.dossier_trace, mr.FICHIER_TRACE)
        with open(chemin, encoding="utf-8") as fichier:
            contenu = fichier.read()
        self.assertIn("mode=interval=3", contenu)
        self.assertIn("requested=7404", contenu)
        self.assertNotIn("@", contenu)
        self.assertIn(mr.t("Resend traced in {path}.").format(path=chemin), self.sortie)

    def test_trace_impossible_avertit(self):
        self.systeme.code_logger = 1
        # Un fichier ordinaire à la place du dossier : rien ne s'y crée.
        with open(self.systeme.dossier_trace, "w") as fichier:
            fichier.write("")
        self.lancer("--resend", "all", "--yes")
        self.assertIn(
            mr.t(
                "The resend trace could not be written: logger failed and"
                " {path} is not writable; note the resend yourself."
            ).format(path=os.path.join(self.systeme.dossier_trace, mr.FICHIER_TRACE)),
            self.sortie,
        )

    def test_shell_sans_reponse_trace_l_inconnu(self):
        self.systeme.reponse_shell = (124, "", "timeout")
        self.assertEqual(self.lancer("--resend", "all", "--yes"), mr.CODE_REFUS)
        (trace,) = self.systeme.traces
        self.assertIn("result=unknown", trace)
        self.assertIn("exit=2", trace)

    def test_simulation_ne_trace_rien(self):
        self.lancer("--dry-run", "--resend", "all", "--yes")
        self.assertEqual(self.systeme.traces, [])


class TestMenuEtShell(Base):
    """Le menu n'est offert que si le shell se lance (défaut : un
    `odoo_bin.sh` absent rendait le code 127 après la sélection) ; [c]
    choisit un par un ; l'avertissement de lot suit la sélection."""

    def test_menu_retire_sans_odoo_bin(self):
        self.systeme.interactif = True
        self.systeme.odoo_bin = False
        self.systeme.reponses = ["a"]
        self.assertEqual(self.lancer(), mr.CODE_RESTE)
        self.assertEqual(self.systeme.questions, [])
        self.assertEqual(self.systeme.shells, [])
        self.assertIn("odoo_bin.sh", self.sortie)
        programme = os.path.join(self.wd, "odoo_bin.sh")
        self.assertIn(
            mr.t("No resend offered: {reason}").format(
                reason=mr.t("{path} is missing: the Odoo shell cannot be run.").format(
                    path=programme
                )
            ),
            self.sortie,
        )

    def test_menu_retire_sans_lanceur(self):
        self.systeme.interactif = True
        self.systeme.execstart = "/bin/sh -c 'cd /srv/exemple && ./run.sh'"
        conf = os.path.join(self.wd, "config.conf")
        self.systeme.reponses = ["a"]
        self.assertEqual(self.lancer("--odoo-conf", conf), mr.CODE_RESTE)
        self.assertEqual(self.systeme.questions, [])
        self.assertIn("ExecStart", self.sortie)

    def test_choisir_un_par_un(self):
        self.systeme.interactif = True
        self.systeme.reponses = ["c", "y", "n", "oui", "", "q", "y"]
        self.lancer()
        self.assertEqual(self.ids_envoyes(), [7171, 7405])
        questions = self.systeme.questions[1:]
        self.assertEqual(len(questions), 6)
        self.assertTrue(questions[0].startswith("#7171 "))
        # Masqué, et sans sujet sans --details.
        self.assertIn("j***@example.org", questions[1])
        self.assertNotIn("Bienvenue", questions[1])
        # `q` garde la sélection, sous réserve d'un dernier accord.
        self.assertEqual(
            questions[-1],
            mr.t("Resend {count} mail(s)? [y/N] ").format(count=2),
        )

    def test_choisir_un_par_un_ctrl_c_annule_tout(self):
        """Ctrl-C ou la fin de l'entrée après un « y » n'envoie rien : ce
        sont les touches de l'abandon, comme au menu."""
        self.systeme.interactif = True
        for fin in (KeyboardInterrupt(), EOFError()):
            with self.subTest(fin=type(fin).__name__):
                self.systeme.shells, self.systeme.questions = [], []
                self.systeme.traces = []
                self.systeme.reponses = ["c", "y", fin]
                self.assertEqual(self.lancer(), mr.CODE_RESTE)
                self.assertEqual(self.systeme.shells, [])
                self.assertEqual(self.systeme.traces, [])

    def test_choisir_un_par_un_refus_final(self):
        self.systeme.interactif = True
        for reponses in (
            ["c", "y", "y", "y", "y", "y", "n"],
            ["c", "y", "q", ""],
            ["c", "y", "q", KeyboardInterrupt()],
        ):
            with self.subTest(reponses=reponses):
                self.systeme.shells, self.systeme.questions = [], []
                self.systeme.reponses = list(reponses)
                self.assertEqual(self.lancer(), mr.CODE_RESTE)
                self.assertEqual(self.systeme.shells, [])

    def test_choisir_un_par_un_rien_choisi(self):
        self.systeme.interactif = True
        for reponses in (["c", "n", "n", "n", "n", "n"], ["c", "q"], ["c"]):
            with self.subTest(reponses=reponses):
                self.systeme.shells, self.systeme.questions = [], []
                self.systeme.reponses = list(reponses)
                self.assertEqual(self.lancer(), mr.CODE_RESTE)
                self.assertEqual(self.systeme.shells, [])

    def test_avec_details_le_sujet_est_montre(self):
        self.systeme.interactif = True
        self.systeme.reponses = ["c", "q"]
        self.lancer("--details")
        self.assertIn("Invitation", self.systeme.questions[1])
        self.assertIn("x@example.net", self.systeme.questions[1])

    def douze_echecs(self):
        self.systeme.donnees["failures"] = [
            echec(8000 + i, i * 60, "Rappel", f"p{i}@example.org", R421)
            for i in range(12)
        ]

    def avertissement_lot(self, nombre):
        return mr.t(AVERTISSEMENT_LOT).format(count=nombre, value=mr.t("unset"))

    def test_lot_compte_la_selection(self):
        self.douze_echecs()
        self.lancer("--resend", "oldest", "5", "--yes")
        self.assertNotIn(
            self.avertissement_lot(5),
            self.sortie,
        )
        self.assertNotIn(
            self.avertissement_lot(12),
            self.sortie,
        )
        self.systeme.shells = []
        self.lancer("--resend", "oldest", "11", "--yes")
        self.assertIn(
            self.avertissement_lot(11),
            self.sortie,
        )
        # Liste seule : tous les courriels comptent.
        self.lancer("--list")
        self.assertIn(
            self.avertissement_lot(12),
            self.sortie,
        )
        # Envoi espacé : une session par courriel, aucun avertissement.
        self.systeme.shells = []
        self.lancer("--resend", "all", "--yes", "--interval", "1")
        self.assertNotIn(
            self.avertissement_lot(12),
            self.sortie,
        )

    def test_lot_suit_le_choix_du_menu(self):
        self.douze_echecs()
        self.systeme.interactif = True
        self.systeme.reponses = ["o", "3"]
        self.lancer()
        self.assertNotIn(
            self.avertissement_lot(12),
            self.sortie,
        )
        self.assertNotIn(
            self.avertissement_lot(3),
            self.sortie,
        )
        self.systeme.shells = []
        self.systeme.reponses = ["a"]
        self.lancer()
        self.assertEqual(
            self.sortie.count(self.avertissement_lot(12)),
            1,
        )


class TestServeursEtAdresses(Base):
    """Serveurs sortants (lecture seule), adresses invalides ou mal
    tapées et document lié, envoyés récents."""

    def test_serveurs_listes(self):
        self.systeme.donnees["servers"].append(
            dict(
                SERVEUR,
                id=2,
                host="relais.example.net",
                from_filter="envoi@example.net",
                active=False,
            )
        )
        self.lancer("--list")
        self.assertIn("#1 smtp.example.org:587 · starttls", self.sortie)
        self.assertIn("e***@example.net", self.sortie)
        self.assertNotIn("envoi@example.net", self.sortie)
        self.assertNotIn(mr.t(mr.mail_diagnostic.REGLAGE_SANS_SERVEUR), self.sortie)
        sql = self.systeme.requetes[0]["argv"][-1]
        self.assertIn("FROM ir_mail_server s", sql)
        self.assertNotIn("smtp_pass", sql)
        self.assertNotIn("smtp_user", sql)
        self.lancer("--list", "--details")
        self.assertIn("envoi@example.net", self.sortie)
        self.assertIn("smtp_user", self.systeme.requetes[-1]["argv"][-1])

    def test_aucun_serveur_actif(self):
        self.systeme.donnees["servers"] = None
        self.lancer("--list")
        self.assertIn(mr.t(mr.mail_diagnostic.REGLAGE_SANS_SERVEUR), self.sortie)
        self.systeme.donnees["servers"] = [dict(SERVEUR, active=False)]
        self.lancer("--list")
        self.assertIn(mr.t(mr.mail_diagnostic.REGLAGE_SANS_SERVEUR), self.sortie)

    def test_adresse_mal_tapee(self):
        refus = (
            "Mail Delivery Failed\nSMTPRecipientsRefused:"
            " {'exemple.inexistant@gmial.com': (550, b'5.1.1 unknown user')}"
        )
        self.systeme.donnees["failures"] = [
            dict(
                echec(9001, 0, "Rappel", "exemple.inexistant@gmial.com", refus),
                model="event.registration",
                res_id=42,
            ),
            echec(9002, 60, "Rappel", "alex@example.org, dom@example", ""),
            # La limite de session reste la cause : une adresse suspecte
            # ne la remplace pas.
            echec(9003, 120, "Rappel", "autre.inexistant@gmial.com", R452),
        ]
        code, donnees = self.json()
        un, deux, trois = donnees["failures"]
        self.assertEqual(un["class"], "invalid_address")
        self.assertEqual(un["document"], {"model": "event.registration", "res_id": 42})
        self.assertEqual(
            un["suspicious_addresses"],
            [
                {
                    "address": "e***@gmial.com",
                    "reason": "probable typo in the domain",
                    "suggestion": "e***@gmail.com",
                }
            ],
        )
        self.assertEqual(deux["class"], "invalid_address")
        self.assertEqual(
            deux["suspicious_addresses"][0]["reason"], "domain without a dot"
        )
        self.assertIsNone(deux["suspicious_addresses"][0]["suggestion"])
        self.assertEqual(trois["class"], "session_limit")
        self.assertEqual(len(trois["suspicious_addresses"]), 1)
        self.assertNotIn("exemple.inexistant", self.sortie)
        self.lancer("--list")
        self.assertIn(
            mr.t(
                "Linked document: {document} — correct the address there"
                " or on its contact, then resend."
            ).format(document="event.registration #42"),
            self.sortie,
        )
        self.assertIn(
            mr.t("Suspicious address: {address} — {reason}").format(
                address="e***@gmial.com",
                reason=mr.t("probable typo in the domain"),
            ),
            self.sortie,
        )
        self.assertNotIn("exemple.inexistant", self.sortie)
        self.lancer("--list", "--details")
        self.assertIn(
            mr.t("suggestion: {address}").format(
                address="exemple.inexistant@gmail.com"
            ),
            self.sortie,
        )

    def test_nom_cite_avec_virgule(self):
        """Un nom affiché cité qui contient une virgule, comme le produit
        `formataddr`, ne coupe pas l'adresse en deux."""
        destinataires = (
            '"Exemple, Inc." <ventes@example.org>; "Doe, Jo" <jo@example.net>'
        )
        self.assertEqual(
            mr.adresses_de(destinataires),
            ["ventes@example.org", "jo@example.net"],
        )
        self.assertEqual(
            mr.masquer(destinataires),
            "E*** <v***@example.org>, D*** <j***@example.net>",
        )
        for raison in ("", R550):
            with self.subTest(raison=raison):
                echec_ = mr.Echec(
                    {"id": 1, "recipients": destinataires, "reason": raison}
                )
                self.assertEqual(echec_.suspectes, [])
                self.assertNotEqual(echec_.classe, mr.mail_diagnostic.ADRESSE_INVALIDE)
        self.assertEqual(
            mr.decouper('"a \\" b, c" <x@example.org>, y@example.org'),
            ['"a \\" b, c" <x@example.org>', "y@example.org"],
        )

    def test_liste_coupee_n_accuse_pas_sa_derniere_adresse(self):
        adresses = ", ".join(f"pers{i}@example.org" for i in range(40))
        coupee = adresses[: mr.LONGUEUR_DESTINATAIRES]
        self.systeme.donnees["failures"] = [echec(9100, 0, "Lot", coupee, R452)]
        _code, donnees = self.json()
        self.assertEqual(donnees["failures"][0]["suspicious_addresses"], [])

    def test_envoyes_recents(self):
        self.systeme.donnees["sent"] = [
            {
                "id": 9300,
                "date": T0,
                "subject": "Confirmation",
                "recipients": "lou@example.org",
            }
        ]
        self.lancer("--list", "--sent", "2")
        sql = self.systeme.requetes[0]["argv"][-1]
        self.assertIn("WHERE m.state = 'sent'", sql)
        self.assertIn("LIMIT 2", sql)
        self.assertIn("#9300", self.sortie)
        self.assertIn("l***@example.org", self.sortie)
        self.assertNotIn("Confirmation", self.sortie)
        self.assertNotIn("lou@", self.sortie)
        _code, donnees = self.json("--sent", "2")
        self.assertEqual(list(donnees["sent"][0]), ["id", "date", "recipients"])
        _code, donnees = self.json("--sent", "2", "--details")
        self.assertEqual(donnees["sent"][0]["subject"], "Confirmation")
        self.lancer("--list")
        self.assertNotIn("LIMIT", self.systeme.requetes[-1]["argv"][-1])

    def json(self, *options):
        code = self.lancer("--json", *options)
        return code, json.loads(self.sortie)


class TestToutesLesBases(Base):
    """`--all-databases` : le compte par base, en lecture seule, sans
    renvoi ; une base introuvable n'arrête que le détail."""

    def test_compte_par_base(self):
        self.systeme.bases = [
            "autre_db",
            "base_essai",
            "interdite",
            "postgres",
        ]
        self.systeme.bases_odoo = ["autre_db", "base_essai", "interdite"]
        self.systeme.comptes["autre_db"] = {"failed": 2, "queued": 7}
        self.assertEqual(self.lancer("--all-databases"), mr.CODE_RESTE)
        self.assertEqual(self.systeme.shells, [])
        self.assertIn(
            mr.t("{database}: {failed} failed, {queued} queued").format(
                database="autre_db", failed=2, queued=7
            ),
            self.sortie,
        )
        self.assertIn(
            mr.t("{database}: {failed} failed, {queued} queued").format(
                database="base_essai", failed=5, queued=0
            )
            + " "
            + mr.t("(this instance)"),
            self.sortie,
        )
        self.assertIn("interdite", self.sortie)
        self.assertNotIn("postgres:", self.sortie)
        for requete in self.systeme.requetes:
            self.assertIn(
                "default_transaction_read_only=on",
                requete["env"].get("PGOPTIONS", ""),
            )
        code = self.lancer("--all-databases", "--json")
        bases = json.loads(self.sortie)["databases"]
        self.assertEqual(
            [b["name"] for b in bases], ["autre_db", "base_essai", "interdite"]
        )
        self.assertTrue(bases[1]["current"])
        self.assertIn("permission denied", bases[2]["error"])

    def test_sans_base_connue(self):
        with open(os.path.join(self.wd, "config.conf"), "w") as f:
            f.write("[options]\ndb_password = secret-demo\n")
        self.systeme.interactif = True
        self.assertEqual(self.lancer("--all-databases"), mr.CODE_RESTE)
        self.assertEqual(self.systeme.questions, [])
        self.assertIn("base_essai", self.sortie)
        self.assertIn(mr.t("none found: every database only"), self.sortie)
        self.assertEqual(self.systeme.shells, [])
        self.assertEqual(self.lancer("--list"), mr.CODE_REFUS)

    def test_bases_bornees(self):
        self.systeme.bases = [f"b{i:03}" for i in range(mr.BASES_MAX + 5)]
        self.systeme.bases_odoo = list(self.systeme.bases)
        for base in self.systeme.bases:
            self.systeme.comptes[base] = {"failed": 0, "queued": 0}
        self.lancer("--all-databases", "--json")
        bases = json.loads(self.sortie)["databases"]
        self.assertEqual([b["name"] for b in bases], self.systeme.bases[: mr.BASES_MAX])
        self.lancer("--all-databases")
        self.assertIn(
            mr.t("Only the first {count} databases are read.").format(
                count=mr.BASES_MAX
            ),
            self.sortie,
        )

    def test_liste_des_bases_illisible_est_un_refus(self):
        """La liste des bases qui ne se lit pas sort en 2, même quand la
        base de l'instance a des échecs."""
        requete = self.systeme.requete

        def refuser_bases(argv, env, delai=0):
            if argv[-1] == mr.REQUETE_BASES:
                return 2, "", "connexion refusée"
            return requete(argv, env, delai)

        self.systeme.requete = refuser_bases
        self.assertEqual(self.lancer("--all-databases"), mr.CODE_REFUS)
        self.assertEqual(self.lancer("--all-databases", "--json"), mr.CODE_REFUS)
        self.assertEqual(json.loads(self.sortie)["exit_code"], mr.CODE_REFUS)

    def test_aucune_base_en_echec(self):
        self.systeme.comptes["base_essai"] = {"failed": 0, "queued": 0}
        self.systeme.donnees["failures"] = None
        self.assertEqual(self.lancer("--all-databases"), mr.CODE_OK)


class TestSudo(Base):
    """Hors root, sous un autre compte : `sudo -n -u COMPTE --` quand une
    règle NOPASSWD le permet, jamais avec le mot de passe de la base sur
    la ligne de commande."""

    def setUp(self):
        super().setUp()
        self.systeme.euid_valeur = 1000
        self.systeme.courant = "operateur"

    def sans_mot_de_passe(self):
        with open(os.path.join(self.wd, "config.conf"), "w") as f:
            f.write("[options]\ndb_name = base_essai\ndb_user = demo\n")

    def test_sudo_refuse_reste_un_refus(self):
        self.sans_mot_de_passe()
        self.assertEqual(self.lancer(), mr.CODE_REFUS)
        self.assertEqual(self.systeme.requetes, [])

    def test_sudo_sans_mot_de_passe(self):
        self.sans_mot_de_passe()
        self.systeme.code_sudo = 0
        self.assertEqual(self.lancer("--resend", "all", "--yes"), mr.CODE_OK)
        argv = self.systeme.requetes[0]["argv"]
        self.assertEqual(argv[:6], ["sudo", "-n", "-u", "demo", "--", "env"])
        self.assertTrue(
            any(
                a.startswith("PGOPTIONS=-c default_transaction_read_only=on")
                for a in argv
            )
        )
        self.assertIn("PGUSER=demo", argv)
        (shell,) = self.systeme.shells
        self.assertEqual(shell["argv"][:6], ["sudo", "-n", "-u", "demo", "--", "env"])
        self.assertIn("sudo -n -u demo", self.sortie)
        # La sonde tourne sans terminal, comme le shell.
        self.assertIn(
            ["setsid", "-w", "sudo", "-n", "-u", "demo", "--", "true"],
            self.systeme.appels,
        )

    def test_dossier_de_travail_inaccessible(self):
        self.sans_mot_de_passe()
        self.systeme.code_sudo = 0
        self.systeme.dossier_accessible = False
        raison = mr.t(
            "{path} cannot be reached by the current account: run as root"
            " (sudo) to resend."
        ).format(path=self.wd)
        self.assertEqual(self.lancer("--resend", "all", "--yes"), mr.CODE_REFUS)
        self.assertIn(raison, self.erreurs + self.sortie)
        self.assertEqual(self.systeme.shells, [])
        self.systeme.interactif = True
        self.systeme.reponses = ["a"]
        self.assertEqual(self.lancer(), mr.CODE_RESTE)
        self.assertEqual(self.systeme.questions, [])
        self.assertIn(
            mr.t("No resend offered: {reason}").format(reason=raison),
            self.sortie,
        )

    def test_trace_ne_croit_pas_sudo_user_hors_root(self):
        self.sans_mot_de_passe()
        self.systeme.code_sudo = 0
        with unittest.mock.patch.dict(os.environ, {"SUDO_USER": "autre"}):
            self.lancer("--resend", "ids", "7404", "--yes")
        (trace,) = self.systeme.traces
        self.assertIn("user=operateur", trace)
        self.assertNotIn("user=autre", trace)

    def test_mot_de_passe_jamais_sur_la_ligne(self):
        self.systeme.code_sudo = 0
        self.assertEqual(self.lancer(), mr.CODE_REFUS)
        self.assertEqual(self.systeme.requetes, [])
        self.assertIn(
            mr.t(
                "The configuration has a database password, which sudo"
                " cannot pass without showing it: run as root (sudo) or"
                " as {user}."
            ).format(user="demo"),
            self.erreurs,
        )
        self.assertNotIn("secret-demo", self.sortie + self.erreurs)


class TestEmailCheck(unittest.TestCase):
    """`lib_ops.email_check` : syntaxe, fautes de domaine, redirections ;
    adresses inventées."""

    def test_valides(self):
        from script.lib_ops import email_check

        for adresse in (
            "jean.exemple@example.org",
            "a+b@sous.example.net",
            "exemple.inexistant@gmail.com",
            "exemple.inexistant@duck.com",
            "z@exemple.xn--p1ai",
        ):
            with self.subTest(adresse=adresse):
                self.assertEqual(email_check.verifier(adresse), (None, None))

    def test_invalides_et_suggestions(self):
        from script.lib_ops import email_check

        for adresse, raison, suggestion in (
            ("", email_check.VIDE, None),
            (
                "jean exemple@example.org",
                email_check.ESPACE,
                "jeanexemple@example.org",
            ),
            ("jean.example.org", email_check.SANS_AROBASE, None),
            ("a@b@example.org", email_check.PLUSIEURS_AROBASES, None),
            ("@example.org", email_check.LOCALE_VIDE, None),
            ("a..b@example.org", email_check.LOCALE_INVALIDE, None),
            ("jean@", email_check.DOMAINE_VIDE, None),
            ("jean@exemple", email_check.DOMAINE_SANS_POINT, None),
            ("jean@exemple.1", email_check.TLD_INVALIDE, None),
            ("jean@-exemple.org", email_check.DOMAINE_INVALIDE, None),
            (
                "exemple.inexistant@gmail'com",
                email_check.DOMAINE_SANS_POINT,
                "exemple.inexistant@gmail.com",
            ),
            (
                "exemple.inexistant@gmail,com",
                email_check.DOMAINE_SANS_POINT,
                "exemple.inexistant@gmail.com",
            ),
            (
                "exemple.inexistant@gmial.com",
                email_check.FAUTE_DOMAINE,
                "exemple.inexistant@gmail.com",
            ),
            (
                "exemple.inexistant@gmail.con",
                email_check.FAUTE_DOMAINE,
                "exemple.inexistant@gmail.com",
            ),
            (
                "exemple.inexistant@hotmial.com",
                email_check.FAUTE_DOMAINE,
                "exemple.inexistant@hotmail.com",
            ),
            (
                "exemple.inexistant@outlok.com",
                email_check.FAUTE_DOMAINE,
                "exemple.inexistant@outlook.com",
            ),
        ):
            with self.subTest(adresse=adresse):
                self.assertEqual(email_check.verifier(adresse), (raison, suggestion))

    def test_domaine_court_proche_pas_corrige(self):
        from script.lib_ops import email_check

        # `msm.co` est à deux lettres de `msn.com`, mais d'une autre
        # extension ; `aon.com` et `ge.com`, à une lettre d'`aol.com` et de
        # `me.com`, ont un nom trop court pour une correction.
        self.assertEqual(email_check.distance("msm.co", "msn.com"), 2)
        for domaine in ("msm.co", "aon.com", "ge.com"):
            with self.subTest(domaine=domaine):
                self.assertEqual(
                    email_check.verifier("exemple.inexistant@" + domaine),
                    (None, None),
                )
        self.assertEqual(email_check.distance("gmial.com", "gmail.com"), 1)
        self.assertEqual(email_check.distance("abc", "abcdef"), 3)

    def test_domaines_de_pays_et_voisins_reels_jamais_corriges(self):
        """Un domaine de pays d'un fournisseur ne devient pas `.com`, et un
        vrai domaine à une lettre d'un fournisseur reste tel quel."""
        from script.lib_ops import email_check

        for domaine in (
            "hotmail.ca",
            "hotmail.cl",
            "outlook.ca",
            "protonmail.ch",
            "live.ca",
            "gmail.co.uk",
            "mail.com",
            "email.com",
            "ymail.com",
        ):
            with self.subTest(domaine=domaine):
                self.assertEqual(
                    email_check.verifier("exemple.inexistant@" + domaine),
                    (None, None),
                )

    def test_nom_mal_tape_sous_la_meme_extension(self):
        from script.lib_ops import email_check

        self.assertEqual(
            email_check.verifier("exemple.inexistant@prtonmail.com"),
            (email_check.FAUTE_DOMAINE, "exemple.inexistant@protonmail.com"),
        )
        # Une extension de pays n'a pas de correction par distance.
        self.assertEqual(
            email_check.verifier("exemple.inexistant@hotmial.ca"),
            (None, None),
        )

    def test_chaque_raison_a_sa_traduction(self):
        from script.lib_ops import email_check
        from script.todo.todo_i18n import TRANSLATIONS

        for nom in dir(email_check):
            valeur = getattr(email_check, nom)
            if nom.isupper() and isinstance(valeur, str) and " " in valeur:
                with self.subTest(nom=nom):
                    self.assertTrue(valeur in TRANSLATIONS, valeur)


class TestPython36(unittest.TestCase):
    def test_r14_script_du_shell(self):
        """Le script envoyé au shell d'Odoo se lit en 3.6, sans rien qui
        dépende de l'interpréteur de l'instance. Le fichier lui-même est
        couvert par test/test_ops_py37.py."""
        for intervalle, envoyer in ((0, False), (0, True), (5, False)):
            ast.parse(
                mr.script_renvoi([1, 2], intervalle, envoyer),
                feature_version=(3, 6),
            )


if __name__ == "__main__":
    unittest.main()
