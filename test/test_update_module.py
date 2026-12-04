#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""script/odoo/update_module.py : ordre des étapes, filet, détection.

Le programme arrête et démarre un service : aucun de ces tests ne doit
atteindre un vrai systemctl. `FauxSysteme` remplace chaque effet de bord
de `Systeme` — systemctl, journalctl, port, /proc, horloge, processus
longs — et tient l'état du service comme le ferait systemd : `stop` le
rend inactif, `start` actif, et ActiveState suit. Chaque appel est noté
dans `appels`, ce qui permet de vérifier l'ordre arrêt < sauvegarde <
odoo < démarrage. `start` avance l'horloge : une époque lue après lui se
distingue d'une époque lue avant.

La sauvegarde est celle d'odoo_backup, appelée en fonction : `requete`
répond à la requête des faits de la base, `flux` joue pg_dump en écrivant
un dump inventé, `espace_libre` rend l'espace demandé. Aucun psql ni
pg_dump réel n'est lancé : une commande non prévue rend un code d'erreur.

Seule la classe `TestLancerLong` lance de vrais processus : des python
qui dorment, ignorent TERM ou lancent un petit-enfant, pour éprouver le
délai, l'interruption et l'arrêt du groupe. `TestSignauxReels` pose les
vrais gestionnaires de signaux, sans processus.
"""

import ast
import contextlib
import errno
import io
import json
import os
import re
import signal
import sys
import tempfile
import threading
import time
import types
import unittest
import zipfile
from unittest import mock

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from profil_isole import profil_isole, tearDownModule  # noqa: E402,F401

from script.lib_ops import lock, postgres, profil, report, service  # noqa: E402
from script.odoo import health_check, warmup_http  # noqa: E402
from script.odoo import update_module as um  # noqa: E402

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))


def setUpModule():
    # Aucun test de ce module ne lit ni n'écrit le vrai
    # private/production : la couture des profils vise un dossier
    # temporaire pour tout le module.
    profil_isole()


LIGNE_ERREUR = (
    "2026-01-31 12:00:00,123 4242 ERROR demo_db odoo.modules.loading:"
    " Failed to load module"
)
LIGNE_AVERTISSEMENT = (
    "2026-01-31 12:00:00,123 4242 WARNING demo_db odoo.models: attention"
)
TRACE_KEYERROR = (
    LIGNE_ERREUR + "\nTraceback (most recent call last):\n"
    '  File "/srv/odoo/odoo/modules/loading.py", line 1, in load\n'
    "KeyError: 'x'\n"
)
TRACE_VALUEERROR = (
    "2026-01-31 12:00:01,000 4242 ERROR demo_db odoo.modules.registry:"
    " Failed to load registry\nTraceback (most recent call last):\n"
    '  File "/srv/odoo/odoo/modules/registry.py", line 2, in new\n'
    "ValueError: y\n"
)
DUMP = b"-- dump\n-- PostgreSQL database dump complete\n"
FAITS = {
    "base": "18.0.1.3",
    "modules": {
        "base": "18.0.1.3",
        "my_module_a": "18.0.1.0",
        "my_module_b": "18.0.1.0",
    },
    "server_version_num": 160004,
    "size": 1000,
    "stored_attachments": 1,
}
# Les réponses de `postgres.REQUETE_ACTIVITE` : un site calme, une
# requête en cours, une transaction finie dans la fenêtre.
ACTIVITE_CALME = {"role": "demo", "active": None, "recent": 0, "hidden": 0}
ACTIVITE_REQUETE = {
    "role": "demo",
    "active": [{"pid": 4242, "user": "demo", "application": "", "state": "active"}],
    "recent": 0,
    "hidden": 0,
}
ACTIVITE_RECENTE = {"role": "demo", "active": None, "recent": 2, "hidden": 1}
RE_SAUVEGARDE = re.compile(r"demo_db_\d{4}-\d{2}-\d{2}_\d{2}h\d{2}m\d{2}s\.zip")


class FauxSysteme(um.Systeme):
    """Un systemd et un Odoo de théâtre. Voir l'en-tête du fichier."""

    def __init__(self, wd, dossier_verrou):
        super().__init__(interactif=False, dossier_verrou=dossier_verrou)
        self.wd = wd
        self.appels = []
        self.etat = "active"
        self.unite = "erplibre_demo.service"
        self.proprietes = {
            "LoadState": "loaded",
            "ActiveState": "active",
            "User": "demo",
            "WorkingDirectory": wd,
            "ExecStart": (
                "{ path=/bin/bash ; argv[]=/bin/bash "
                + os.path.join(wd, "run.sh")
                + " -d demo_db ; ignore_errors=no ; pid=0 }"
            ),
            "Environment": "",
        }
        self.liste_unites = ""
        self.workdirs = {}
        self.horloge = 1800000000.0
        self.euid_valeur = 0
        self.port_apres_arret = False
        self.ecoute_apres_demarrage = True
        self.arret_sans_effet = False
        self.arret_code = 0
        self.etat_apres_arret = "inactive"
        # Réponses servies, une par lecture, à `systemctl show -p
        # ActiveState` avant l'état réel : (code, sortie).
        self.reponses_etat = []
        self.demarrage_code = 0
        self.logfile_au_demarrage = ""
        # Dossiers où `inscriptible` répond non ; tous les autres, oui.
        self.non_inscriptibles = set()
        self.verrou_tenu = None
        # Le code HTTP de la première réponse ; 0 : aucune réponse.
        self.sonde = 200
        self.processus_liste = []
        # {pid: dossier courant} des processus de `processus_liste`.
        self.dossiers_processus = {}
        # {pid: uid} ; un pid absent est au compte qui lance les tests,
        # celui que rend `uid` pour le compte de l'unité.
        self.uids_processus = {}
        self.journal_texte = ""
        # Les textes servis aux lectures successives du journal ; épuisés,
        # `journal_texte` les remplace.
        self.journal_textes = []
        self.epoques_journal = []
        # Les sessions servies à chaque lecture de pg_stat_activity ;
        # épuisées, aucune. `sessions_erreur` fait échouer psql.
        self.sessions_lectures = []
        self.sessions_erreur = ""
        self.lectures_sessions = 0
        # Les réponses servies à chaque lecture de l'activité de la base
        # avant l'arrêt : un dict rendu en JSON, ou une chaîne, l'erreur
        # d'un psql en échec. Épuisées, un site calme.
        self.activite_lectures = []
        self.lectures_activite = 0
        self.modules_erreur = ""
        self.dormi = []
        self.epoque_journal = None
        self.horloge_au_demarrage = None
        self.odoo_issue = um.Issue(0, False, False)
        self.odoo_sortie = "fin\n"
        self.odoo_logfile = None
        self.odoo_ajout_logfile = ""
        # pg_dump joué par `flux` : ce qu'il écrit, puis (code, stderr, tué).
        self.dump_contenu = DUMP
        self.dump_issue = (0, "", False)
        self.faits = dict(FAITS)
        self.libre = 10**12
        self.chowns = []
        self.verrou_pendant_sauvegarde = None
        self.lever = {}
        # Levées APRÈS que l'étape a écrit son fichier.
        self.lever_apres = {}
        self.vu = {}
        # Après la relance : le bilan du préchauffage et les verdicts de la
        # santé servis, et si le verrou de la base était libre à ce moment.
        self.bilan = warmup_http.Bilan()
        self.resultats_sante = [
            health_check.Resultat("http_login", health_check.OK, "login ok")
        ]
        self.verrou_libre_apres = None
        # Les modules installés que lit la base après le `-u` : None, ceux
        # d'avant.
        self.modules_apres = None
        # Le shell d'Odoo (`--update-list`) : chaque appel noté, ses
        # réponses (code, stdout, stderr) servies dans l'ordre ; épuisées,
        # un bilan vide. Le verrou de la base est sondé à chaque appel.
        self.shells = []
        self.reponses_shell = []
        self.verrou_pendant_shell = []
        # Les réponses aux questions oui/non, et les questions posées.
        self.reponses_oui = []
        self.questions = []
        # Les uid à l'écoute sur le port de l'instance : None, le compte de
        # l'unité (`uid`). Les signaux armés : le nombre de shells lancés
        # à chaque `proteger_signaux`.
        self.uids_ecoute = None
        self.signaux_armes = []

    def _lever(self, etape):
        erreur = self.lever.get(etape)
        if erreur is not None:
            raise erreur

    def lanceur(self, argv, timeout=60):
        self.appels.append(" ".join(argv))
        if argv[:2] == ["systemctl", "show"]:
            unite = argv[-1]
            noms = [argv[i + 1] for i, a in enumerate(argv) if a == "-p"]
            if noms == ["ActiveState"] and self.reponses_etat:
                return self.reponses_etat.pop(0)
            if unite == self.unite:
                props = dict(self.proprietes, ActiveState=self.etat)
            elif unite in self.workdirs:
                props = {
                    "LoadState": "loaded",
                    "WorkingDirectory": self.workdirs[unite],
                }
            else:
                props = {"LoadState": "not-found"}
            return 0, "".join(f"{n}={props.get(n, '')}\n" for n in noms)
        if argv[:2] == ["systemctl", "list-units"]:
            return 0, self.liste_unites
        if argv[:2] == ["systemctl", "is-active"]:
            return (0 if self.etat == "active" else 3), self.etat + "\n"
        if argv[:2] == ["systemctl", "stop"]:
            if not self.arret_sans_effet:
                self.etat = self.etat_apres_arret
            self._lever("stop")
            return self.arret_code, ""
        if argv[:2] == ["systemctl", "start"]:
            self.horloge += 10
            self.horloge_au_demarrage = self.horloge
            if self.demarrage_code:
                return self.demarrage_code, "Job failed"
            self.etat = "active"
            if self.odoo_logfile and self.logfile_au_demarrage:
                with open(self.odoo_logfile, "a") as f:
                    f.write(self.logfile_au_demarrage)
            return 0, ""
        return 1, "commande inattendue"

    def journal(self, unite, epoque, namespace=""):
        self.appels.append("journalctl")
        self.epoque_journal = epoque
        self.epoques_journal.append(epoque)
        self.namespace_journal = namespace
        if self.journal_textes:
            return self.journal_textes.pop(0)
        return self.journal_texte

    def euid(self):
        return self.euid_valeur

    def utilisateur_courant(self):
        return "demo"

    def home(self, utilisateur):
        return os.path.join(self.wd, "home_" + utilisateur)

    def port_ecoute(self, hote, port):
        self.appels.append(f"port {hote}:{port}")
        self._lever("port")
        if self.etat == "active":
            return self.horloge_au_demarrage is None or (self.ecoute_apres_demarrage)
        return self.port_apres_arret

    def processus(self):
        self._lever("processus")
        return self.processus_liste

    def dossier_processus(self, pid):
        return self.dossiers_processus.get(pid, "")

    def uid_processus(self, pid):
        return self.uids_processus.get(pid, os.getuid())

    def uids_a_l_ecoute(self, port):
        self.appels.append(f"ecoute {port}")
        self._lever("ecoute")
        if self.uids_ecoute is None:
            return {os.getuid()}
        return set(self.uids_ecoute)

    def pids_exclus(self):
        return ()

    def maintenant(self):
        return self.horloge

    def dormir(self, secondes):
        self.dormi.append(secondes)
        self.horloge += secondes

    def sonder(self, cible, delai):
        self.appels.append(f"sonde {cible}")
        return self.sonde

    def _verrou_libre(self):
        sonde = lock.Verrou("erplibre-db-demo_db", self.dossier_verrou)
        try:
            sonde.acquerir()
        except lock.VerrouPris:
            return False
        sonde.relacher()
        return True

    def prechauffer(self, plan):
        self.appels.append(f"prechauffage {plan.hote}:{plan.port}")
        self.vu["prechauffage"] = (plan.warmup_login, plan.cle_warmup)
        self.verrou_libre_apres = self._verrou_libre()
        self._lever("prechauffage")
        return self.bilan

    def sante(self, plan):
        self.appels.append(f"sante {plan.hote}:{plan.port} {plan.list_db}")
        self.verrou_libre_apres = self._verrou_libre()
        self._lever("sante")
        return 18, list(self.resultats_sante)

    def inscriptible(self, dossier, utilisateur):
        return dossier not in self.non_inscriptibles

    def _dans_le_bac(self, chemin):
        """Garde : rien ne se crée hors du dossier temporaire du test."""
        bac = os.path.dirname(self.wd)
        if not os.path.abspath(chemin).startswith(bac + os.sep):
            raise AssertionError(f"création hors du test : {chemin}")

    def creer_dossier(self, dossier, utilisateur, mode=0o750):
        self.appels.append(f"mkdir {dossier} {utilisateur}")
        self._dans_le_bac(dossier)
        self._lever("mkdir")
        os.mkdir(dossier, mode)

    def mkdir(self, dossier, mode):
        self.appels.append(f"mkdir {dossier}")
        self._dans_le_bac(dossier)
        self._lever("mkdir")
        os.mkdir(dossier, mode)

    def chown(self, chemin, utilisateur):
        self.chowns.append((os.path.basename(chemin), utilisateur))

    def fchown(self, fd, utilisateur):
        chemin = os.readlink(f"/proc/self/fd/{fd}")
        self.chowns.append((os.path.basename(chemin), utilisateur))

    def uid(self, utilisateur):
        return os.getuid()

    def espace_libre(self, chemin):
        return self.libre

    def requete(self, argv, env, delai=60):
        self.appels.append("requete " + " ".join(argv))
        self.vu["requete"] = {"argv": list(argv), "env": dict(env)}
        psql = any(os.path.basename(a) == "psql" for a in argv)
        if psql and argv[-1] == postgres.REQUETE_SESSIONS:
            self.appels.append("sessions")
            self.lectures_sessions += 1
            if self.sessions_erreur:
                return 2, "", self.sessions_erreur
            sessions = self.sessions_lectures.pop(0) if self.sessions_lectures else []
            return 0, json.dumps({"sessions": sessions or None}) + "\n", ""
        if psql and argv[-1] == postgres.REQUETE_ACTIVITE:
            self.appels.append("activite")
            self.lectures_activite += 1
            reponse = (
                self.activite_lectures.pop(0)
                if self.activite_lectures
                else ACTIVITE_CALME
            )
            if isinstance(reponse, str):
                return 2, "", reponse
            return 0, json.dumps(reponse) + "\n", ""
        if psql and argv[-1] == postgres.REQUETE_MODULES:
            self.appels.append("modules")
            if self.modules_erreur:
                return 2, "", self.modules_erreur
            reponse = {
                "modules": self.faits["modules"],
                "to_upgrade": self.faits.get("to_upgrade"),
            }
            return 0, json.dumps(reponse) + "\n", ""
        if psql and "json_build_object" in argv[-1]:
            return 0, json.dumps(self.faits) + "\n", ""
        return 1, "", "commande inattendue"

    def flux(self, argv, env, recevoir, delai):
        self.appels.append(f"backup {' '.join(argv)}")
        self.vu["backup"] = {
            "argv": list(argv),
            "env": dict(env),
            "etat": self.etat,
            "delai": delai,
        }
        sonde = lock.Verrou("erplibre-db-demo_db", self.dossier_verrou)
        try:
            sonde.acquerir()
        except lock.VerrouPris:
            self.verrou_pendant_sauvegarde = True
        else:
            self.verrou_pendant_sauvegarde = False
            sonde.relacher()
        self._lever("backup")
        recevoir(self.dump_contenu)
        erreur = self.lever_apres.get("backup")
        if erreur is not None:
            raise erreur
        return self.dump_issue

    def proteger_signaux(self):
        self.signaux_armes.append(len(self.shells))
        return lambda: None

    def ignorer_interruptions(self):
        return lambda: None

    def lancer_long(self, argv, cwd, env, journal, delai):
        nature = "odoo"
        self.appels.append(f"{nature} {' '.join(argv)}")
        self.vu[nature] = {
            "argv": list(argv),
            "cwd": cwd,
            "etat": self.etat,
            "delai": delai,
        }
        self._lever(nature)
        sonde = lock.Verrou("erplibre-db-demo_db", self.dossier_verrou)
        try:
            sonde.acquerir()
        except lock.VerrouPris:
            self.verrou_tenu = True
        else:
            self.verrou_tenu = False
            sonde.relacher()
        with open(journal, "a") as f:
            f.write(self.odoo_sortie)
        if self.modules_apres is not None:
            self.faits["modules"] = dict(self.modules_apres)
        if self.odoo_logfile:
            with open(self.odoo_logfile, "a") as f:
                f.write(self.odoo_ajout_logfile)
        return self.odoo_issue

    def shell_odoo(self, argv, cwd, source, delai):
        self.appels.append("shell " + " ".join(argv))
        self.shells.append(
            {"argv": list(argv), "cwd": cwd, "source": source, "delai": delai}
        )
        self.verrou_pendant_shell.append(not self._verrou_libre())
        self._lever("shell")
        if self.reponses_shell:
            return self.reponses_shell.pop(0)
        return 0, bilan_shell({}), ""

    def confirmer(self, question):
        self.questions.append(question)
        return self.reponses_oui.pop(0) if self.reponses_oui else False


def bilan_shell(donnees, avant="bruit d'Odoo\n"):
    """La sortie d'un shell qui rend `donnees` entre les sentinelles."""
    return "\n".join([avant, um.DEBUT_JSON, json.dumps(donnees), um.FIN_JSON, ""])


def ecrire(chemin, texte=""):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "w") as f:
        f.write(texte)
    return chemin


class Base(unittest.TestCase):
    """Un checkout fabriqué : run.sh, config.conf, addons, un filestore ;
    les dossiers de sauvegarde et d'état dans le dossier temporaire."""

    CONFIG = (
        "[options]\naddons_path = addons,custom\nxmlrpc_port = 10000\ndata_dir = data\n"
    )

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = d.name
        self.wd = os.path.join(self.tmp, "odoo")
        ecrire(os.path.join(self.wd, "run.sh"), "#!/bin/bash\n")
        self.filestore = os.path.join(self.wd, "data", "filestore", "demo_db")
        ecrire(os.path.join(self.filestore, "ab", "f0"), "piece jointe")
        self.dest = os.path.join(self.tmp, "sauvegardes")
        self.etat = os.path.join(self.tmp, "etat")
        os.makedirs(self.dest)
        os.makedirs(self.etat)
        # Les valeurs par défaut des options visent /var : chaque appel de
        # main, même sans --backup-dest, reste dans le dossier temporaire.
        # Elles visent d'AUTRES dossiers que ceux que `lancer` passe : une
        # option perdue en route écrirait là, et se verrait.
        self.dest_defaut = os.path.join(self.tmp, "dest_par_defaut")
        self.etat_defaut = os.path.join(self.tmp, "etat_par_defaut")
        for nom, valeur in (
            ("DEST_PAR_DEFAUT", self.dest_defaut),
            ("ETAT_PAR_DEFAUT", self.etat_defaut),
        ):
            rustine = mock.patch.object(um.odoo_backup, nom, valeur)
            rustine.start()
            self.addCleanup(rustine.stop)
        self.dossier = os.path.join(self.dest, "demo_db")
        self.conf = ecrire(os.path.join(self.wd, "config.conf"), self.CONFIG)
        for nom in ("my_module_a", "my_module_b", "other_module"):
            ecrire(os.path.join(self.wd, "custom", nom, "__manifest__.py"), "{}")
        ecrire(os.path.join(self.wd, "custom", "my_module_nomanifest", "readme"))
        ecrire(os.path.join(self.wd, "addons", "base", "__manifest__.py"), "{}")
        self.journaux = os.path.join(self.tmp, "journaux")
        self.verrous = os.path.join(self.tmp, "verrous")
        os.makedirs(self.verrous)
        self.systeme = FauxSysteme(self.wd, self.verrous)

    def lancer(self, *options, systeme=None):
        argv = ["--module", "my_module_*", "--log-dir", self.journaux]
        argv += ["--backup-dest", self.dest, "--state-dir", self.etat]
        argv += list(options)
        if "--service" not in options:
            argv += ["--service", "erplibre_demo"]
        sortie, erreurs = io.StringIO(), io.StringIO()
        rapport = report.Rapport(flux=sortie, erreurs=erreurs, couleur=False)
        with (
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(erreurs),
        ):
            code = um.main(argv, systeme or self.systeme, rapport)
        self.sortie, self.erreurs = sortie.getvalue(), erreurs.getvalue()
        return code

    def rang(self, debut):
        """Le rang du premier appel qui commence par `debut`."""
        for i, appel in enumerate(self.systeme.appels):
            if appel.startswith(debut):
                return i
        self.fail(f"aucun appel « {debut} » dans {self.systeme.appels}")

    def a_appele(self, debut):
        return any(a.startswith(debut) for a in self.systeme.appels)

    def fichiers_de_sauvegarde(self):
        """Les fichiers du dossier de la base, sidecars et provisoires
        compris ; [] s'il n'existe pas."""
        if not os.path.isdir(self.dossier):
            return []
        return sorted(os.listdir(self.dossier))


class TestOrdreEtReussite(Base):
    def test_arret_sauvegarde_odoo_demarrage(self):
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)
        stop = self.rang("systemctl stop")
        self.assertLess(stop, self.rang("backup "))
        self.assertLess(self.rang("backup "), self.rang("odoo "))
        self.assertLess(self.rang("odoo "), self.rang("systemctl start"))
        self.assertLess(self.rang("systemctl start"), self.rang("sonde "))
        self.assertLess(self.rang("sonde "), self.rang("journalctl"))
        self.assertEqual(self.systeme.vu["odoo"]["etat"], "inactive")
        self.assertEqual(self.systeme.vu["backup"]["etat"], "inactive")
        self.assertEqual(self.systeme.vu["odoo"]["cwd"], self.wd)
        self.assertEqual(self.systeme.etat, "active")

    def test_la_commande_odoo(self):
        self.lancer()
        argv = self.systeme.vu["odoo"]["argv"]
        debut = argv.index("/bin/bash")
        self.assertEqual(argv[:debut], ["env", "HOME=" + self.systeme.home("demo")])
        self.assertEqual(
            argv[debut:],
            [
                "/bin/bash",
                os.path.join(self.wd, "run.sh"),
                "-c",
                self.conf,
                "-d",
                "demo_db",
                "-u",
                "my_module_a,my_module_b",
                "--stop-after-init",
                "--no-http",
                "--workers=0",
                "--max-cron-threads=0",
                "--limit-memory-hard=0",
                "--log-level=info",
            ],
        )
        self.assertEqual(self.systeme.vu["odoo"]["delai"], 1800)

    def test_limites_de_l_unite_remplacees(self):
        """Une limite de mémoire ou un niveau de journal que l'unité pose
        déjà restent devant les nôtres : optparse retient la DERNIÈRE
        valeur d'une option `store`, la mise à jour n'est donc ni bornée
        en mémoire ni privée de ses lignes INFO."""
        import optparse

        self.systeme.proprietes["ExecStart"] = (
            "{ path=/bin/bash ; argv[]=/bin/bash "
            + os.path.join(self.wd, "run.sh")
            + " -d demo_db --limit-memory-hard=2684354560 --log-level warn"
            + " ; ignore_errors=no }"
        )
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)
        argv = self.systeme.vu["odoo"]["argv"]
        debut = argv.index("/bin/bash") + 2
        analyseur = optparse.OptionParser()
        analyseur.add_option("-c")
        analyseur.add_option("-d")
        analyseur.add_option("-u")
        analyseur.add_option("--stop-after-init", action="store_true")
        analyseur.add_option("--no-http", action="store_true")
        analyseur.add_option("--workers", type="int")
        analyseur.add_option("--max-cron-threads", type="int")
        analyseur.add_option("--limit-memory-hard", type="int")
        analyseur.add_option("--log-level")
        options, reste = analyseur.parse_args(argv[debut:])
        self.assertEqual(reste, [])
        self.assertEqual(options.limit_memory_hard, 0)
        self.assertEqual(options.log_level, "info")
        self.assertEqual(options.d, "demo_db")

    def test_la_commande_de_sauvegarde(self):
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)
        # Même compte : pg_dump directement, sans runuser ni odoo_bin.sh.
        self.assertEqual(
            self.systeme.vu["backup"]["argv"],
            ["pg_dump", "--no-owner", "demo_db"],
        )
        self.assertEqual(self.systeme.vu["backup"]["delai"], 1800)
        noms = self.fichiers_de_sauvegarde()
        self.assertEqual(len(noms), 2, noms)
        self.assertTrue(RE_SAUVEGARDE.fullmatch(noms[0]), noms)
        self.assertEqual(noms[1], noms[0] + ".sha256")
        with zipfile.ZipFile(os.path.join(self.dossier, noms[0])) as z:
            self.assertEqual(
                z.namelist(), ["dump.sql", "manifest.json", "filestore/ab/f0"]
            )
        with open(os.path.join(self.etat, "demo_db", "state.json")) as f:
            etat = json.load(f)
        self.assertEqual(
            etat["last_success"]["file"], os.path.join(self.dossier, noms[0])
        )
        # Sous root, tout ce qui est créé est donné au compte de l'unité.
        self.assertIn((noms[0] + ".partial", "demo"), self.systeme.chowns)

    def test_la_sauvegarde_court_sous_le_verrou_deja_tenu(self):
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)
        self.assertIs(self.systeme.verrou_pendant_sauvegarde, True)

    def test_odoo_conf_vaut_pour_la_sauvegarde_et_la_mise_a_jour(self):
        autre = ecrire(
            os.path.join(self.tmp, "autre.conf"),
            self.CONFIG.replace("data_dir = data", "data_dir = " + self.wd + "/data")
            + "db_password = secret-demo\n",
        )
        self.assertEqual(self.lancer("--odoo-conf", autre), um.CODE_OK)
        vu = self.systeme.vu["backup"]
        self.assertEqual(vu["env"]["PGPASSWORD"], "secret-demo")
        self.assertNotIn("secret-demo", " ".join(vu["argv"]))
        self.assertNotIn("secret-demo", self.sortie)
        argv = self.systeme.vu["odoo"]["argv"]
        # Le dernier -c est celui qu'Odoo retient.
        dernier = len(argv) - 1 - argv[::-1].index("-c")
        self.assertEqual(argv[dernier + 1], autre)

    def test_le_verrou_est_tenu_pendant_la_mise_a_jour(self):
        self.assertEqual(self.lancer(), um.CODE_OK)
        self.assertIs(self.systeme.verrou_tenu, True)

    def test_port_lu_dans_xmlrpc_port(self):
        self.lancer()
        self.assertIn(
            "sonde http://127.0.0.1:10000/web/login?db=demo_db",
            self.systeme.appels,
        )

    def test_journal_ecrit_dans_le_dossier_demande(self):
        self.lancer()
        noms = os.listdir(self.journaux)
        self.assertEqual(len(noms), 1)
        self.assertTrue(re.fullmatch(r"update-demo_db-\d{8}-\d{6}\.log", noms[0]))

    def test_sortie_lisible_numerotee(self):
        self.lancer()
        # L'attente d'un site calme, puis les sept étapes de la mise à
        # jour.
        for rang in range(1, 9):
            self.assertIn(f"[{rang}/8]", self.sortie)
        self.assertNotIn("\x1b[", self.sortie)

    def test_sans_sauvegarde(self):
        self.assertEqual(self.lancer("--no-backup"), um.CODE_OK)
        self.assertFalse(self.a_appele("backup "))
        self.assertIn("[7/7]", self.sortie)

    def test_un_compte_different_passe_par_runuser(self):
        self.systeme.proprietes["User"] = "svc"
        self.lancer()
        argv = self.systeme.vu["odoo"]["argv"]
        self.assertEqual(argv[:5], ["runuser", "-u", "svc", "--", "env"])
        self.assertIn("HOME=" + self.systeme.home("svc"), argv)

    def test_environnement_de_l_unite_et_nix_ld(self):
        self.systeme.proprietes["Environment"] = (
            "NIX_LD_LIBRARY_PATH=/nix/lib LD_LIBRARY_PATH=/usr/lib"
        )
        self.lancer()
        argv = self.systeme.vu["odoo"]["argv"]
        self.assertIn("NIX_LD_LIBRARY_PATH=/nix/lib", argv)
        self.assertIn("LD_LIBRARY_PATH=/nix/lib:/usr/lib", argv)


class TestEchecsDeLaMiseAJour(Base):
    def test_code_non_nul(self):
        self.systeme.odoo_issue = um.Issue(3, False, False)
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertIn("3", self.sortie)
        self.assertLess(self.rang("odoo "), self.rang("systemctl start"))
        self.assertEqual(self.systeme.etat, "active")

    def test_ligne_error_dans_la_sortie(self):
        self.systeme.odoo_sortie = LIGNE_ERREUR + "\n"
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertIn("Failed to load module", self.sortie)
        self.assertTrue(self.a_appele("systemctl start"))

    def test_warning_ne_fait_pas_echouer(self):
        self.systeme.odoo_sortie = LIGNE_AVERTISSEMENT + "\n"
        self.assertEqual(self.lancer(), um.CODE_OK)

    def test_ignore_error(self):
        self.systeme.odoo_sortie = LIGNE_ERREUR + "\n"
        self.assertEqual(self.lancer("--ignore-error", "Failed to load"), um.CODE_OK)

    def test_delai_depasse(self):
        self.systeme.odoo_issue = um.Issue(-15, True, False)
        self.assertEqual(self.lancer("--timeout", "5"), um.CODE_ECHEC)
        self.assertEqual(self.systeme.vu["odoo"]["delai"], 5)
        self.assertTrue(self.a_appele("systemctl start"))

    def logfile_configure(self):
        """Un logfile posé dans la configuration, déjà porteur d'une
        ancienne erreur ; la sortie d'Odoo elle-même reste propre."""
        logfile = ecrire(os.path.join(self.wd, "odoo.log"), LIGNE_ERREUR + "\n")
        with open(self.conf, "a") as f:
            f.write("logfile = odoo.log\n")
        self.systeme.odoo_logfile = logfile
        return logfile

    def test_logfile_configure_l_ancienne_erreur_ne_compte_pas(self):
        self.logfile_configure()
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)
        self.assertTrue(self.a_appele("odoo "))

    def test_logfile_configure_erreur_ajoutee_pendant_la_mise_a_jour(self):
        self.logfile_configure()
        self.systeme.odoo_ajout_logfile = LIGNE_ERREUR + "\n"
        self.assertEqual(self.lancer(), um.CODE_ECHEC, self.sortie)
        self.assertTrue(self.a_appele("odoo "))
        self.assertIn(
            um.t(
                "{count} ERROR/CRITICAL record(s) in {groups} group(s) during"
                " the update."
            ).format(count=1, groups=1),
            self.sortie,
        )
        self.assertTrue(self.a_appele("systemctl start"))

    def test_u1_traces_groupees(self):
        """Deux traces identiques et une autre : un échec, deux groupes,
        le plus nombreux d'abord."""
        self.systeme.odoo_sortie = TRACE_KEYERROR + TRACE_KEYERROR + TRACE_VALUEERROR
        self.assertEqual(self.lancer(), um.CODE_ECHEC, self.sortie)
        self.assertIn(
            um.t(
                "{count} ERROR/CRITICAL record(s) in {groups} group(s) during"
                " the update."
            ).format(count=3, groups=2),
            self.sortie,
        )
        self.assertIn("[2x] KeyError: 'x' (odoo.modules.loading)", self.sortie)
        self.assertLess(
            self.sortie.index("[2x] KeyError"),
            self.sortie.index("[1x] ValueError"),
        )
        self.assertTrue(self.a_appele("systemctl start"))

    def test_u3_ignore_error_retire_tout_l_enregistrement(self):
        self.systeme.odoo_sortie = TRACE_KEYERROR
        self.assertEqual(self.lancer("--ignore-error", "Failed to load"), um.CODE_OK)
        # Le titre de la trace compte aussi.
        self.assertEqual(self.lancer("--ignore-error", "KeyError"), um.CODE_OK)
        # Le bruit connu de log_check n'est pas écarté ici.
        self.systeme.odoo_sortie = (
            "2026-01-31 12:00:00,123 4242 ERROR demo_db"
            " odoo.addons.web.controllers.binary: .map should have been"
            " generated through debug assets, (version 0a1b2c3 most likely"
            " outdated)\n"
        )
        self.assertEqual(self.lancer(), um.CODE_ECHEC)


class TestFilet(Base):
    """Après l'arrêt, chaque chemin relance le service qui tournait."""

    def verifier_relance(self, code_attendu, *options):
        self.assertEqual(self.lancer(*options), code_attendu, self.sortie)
        self.assertLess(self.rang("systemctl stop"), self.rang("systemctl start"))
        self.assertEqual(self.systeme.etat, "active")

    def test_exception_a_chaque_etape(self):
        for etape in ("stop", "port", "processus", "backup", "odoo"):
            with self.subTest(etape=etape):
                self.systeme = FauxSysteme(self.wd, self.verrous)
                self.systeme.lever[etape] = RuntimeError("panne " + etape)
                self.verifier_relance(um.CODE_ECHEC)
                self.assertIn("panne " + etape, self.sortie)

    def test_ctrl_c_pendant_la_sauvegarde(self):
        self.systeme.lever["backup"] = KeyboardInterrupt()
        self.verifier_relance(um.CODE_INTERROMPU)
        self.assertFalse(self.a_appele("odoo "))

    def test_sigterm_pendant_la_mise_a_jour(self):
        self.systeme.lever["odoo"] = um.Interruption(signal.SIGTERM)
        self.verifier_relance(um.CODE_INTERROMPU)

    def test_interruption_confirmee_pendant_la_mise_a_jour(self):
        self.systeme.odoo_issue = um.Issue(-15, False, True)
        self.verifier_relance(um.CODE_INTERROMPU)
        self.assertLess(self.rang("odoo "), self.rang("systemctl start"))

    def test_sauvegarde_en_echec_rien_n_est_mis_a_jour(self):
        self.systeme.dump_issue = (
            1,
            "pg_dump: error: connexion refusée",
            False,
        )
        self.verifier_relance(um.CODE_ECHEC)
        self.assertFalse(self.a_appele("odoo "))
        self.assertIn("connexion refusée", self.sortie)
        # Le zip tronqué est retiré.
        self.assertEqual(self.fichiers_de_sauvegarde(), [])

    def test_pg_dump_hors_delai(self):
        self.systeme.dump_issue = (-9, "", True)
        self.verifier_relance(um.CODE_ECHEC, "--timeout", "5")
        self.assertEqual(self.systeme.vu["backup"]["delai"], 5)
        self.assertFalse(self.a_appele("odoo "))

    def test_sauvegarde_incomplete(self):
        self.systeme.dump_contenu = b"-- dump coupe\n"
        self.verifier_relance(um.CODE_ECHEC)
        self.assertFalse(self.a_appele("odoo "))
        self.assertEqual(self.fichiers_de_sauvegarde(), [])

    def test_sauvegarde_tronquee_puis_exception(self):
        for erreur, code in (
            (um.Interruption(signal.SIGTERM), um.CODE_INTERROMPU),
            (RuntimeError("panne"), um.CODE_ECHEC),
            (KeyboardInterrupt(), um.CODE_INTERROMPU),
        ):
            with self.subTest(erreur=type(erreur).__name__):
                self.systeme = FauxSysteme(self.wd, self.verrous)
                self.systeme.lever_apres["backup"] = erreur
                self.verifier_relance(code)
                self.assertFalse(self.a_appele("odoo "))
                self.assertEqual(self.fichiers_de_sauvegarde(), [])

    def test_sortie_qui_casse_apres_l_arret(self):
        """Terminal raccroché après l'arrêt : chaque écriture rend EIO, le
        service repart quand même — sur une fin normale comme sur une
        interruption."""
        systeme = self.systeme

        class Raccroche(io.StringIO):
            def write(self, texte):
                if systeme.etat != "active":
                    raise OSError(errno.EIO, "Input/output error")
                return super().write(texte)

        for lever in (None, um.Interruption(signal.SIGHUP)):
            with self.subTest(lever=type(lever).__name__):
                systeme = self.systeme = FauxSysteme(self.wd, self.verrous)
                if lever is not None:
                    systeme.lever["odoo"] = lever
                rapport = report.Rapport(
                    flux=Raccroche(), erreurs=Raccroche(), couleur=False
                )
                um.main(
                    [
                        "--module",
                        "my_module_*",
                        "--service",
                        "erplibre_demo",
                        "--log-dir",
                        self.journaux,
                        "--no-backup",
                    ],
                    systeme,
                    rapport,
                )
                self.assertTrue(self.a_appele("systemctl start"))
                self.assertEqual(systeme.etat, "active")

    def test_start_part_avant_toute_ecriture_du_rapport(self):
        systeme = self.systeme

        class Trace(report.Rapport):
            def etape(self, titre):
                systeme.appels.append("rapport " + titre)
                return super().etape(titre)

        um.main(
            [
                "--module",
                "my_module_*",
                "--service",
                "erplibre_demo",
                "--log-dir",
                self.journaux,
            ],
            systeme,
            Trace(flux=io.StringIO(), erreurs=io.StringIO()),
        )
        demarrage = um.t("Starting {unit}").format(unit=systeme.unite)
        self.assertLess(self.rang("systemctl start"), self.rang("rapport " + demarrage))

    def test_etat_inconnu_avant_l_arret_rien_n_est_arrete(self):
        self.systeme.reponses_etat = [(124, "timeout")]
        self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertIn("erplibre_demo.service", self.erreurs)

    def test_etat_transitoire_avant_l_arret_compte_pour_actif(self):
        for valeur in ("activating", "reloading", "deactivating"):
            with self.subTest(etat=valeur):
                self.systeme = FauxSysteme(self.wd, self.verrous)
                self.systeme.reponses_etat = [(0, f"ActiveState={valeur}\n")]
                self.verifier_relance(um.CODE_OK, "--no-backup")

    def test_stop_en_echec(self):
        self.systeme.arret_code = 1
        self.verifier_relance(um.CODE_ECHEC)
        self.assertFalse(self.a_appele("backup "))
        self.assertFalse(self.a_appele("odoo "))

    def test_encore_deactivating_apres_le_stop(self):
        self.systeme.etat_apres_arret = "deactivating"
        self.verifier_relance(um.CODE_ECHEC)
        self.assertIn("deactivating", self.sortie)
        self.assertFalse(self.a_appele("backup "))
        self.assertFalse(self.a_appele("odoo "))

    def test_sauvegarde_sans_filestore_est_un_avertissement(self):
        import shutil

        shutil.rmtree(self.filestore)
        self.systeme.faits["stored_attachments"] = 0
        self.verifier_relance(um.CODE_OK)
        self.assertIn("[ATTN]", self.sortie)

    def test_service_inactif_avant_reste_arrete(self):
        self.systeme.etat = "inactive"
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)
        self.assertFalse(self.a_appele("systemctl start"))
        self.assertIn("[ATTN]", self.sortie)

    def test_arret_sans_effet(self):
        self.systeme.arret_sans_effet = True
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertFalse(self.a_appele("odoo "))
        self.assertFalse(self.a_appele("systemctl start"))


class TestConfigurationOdoo(Base):
    """Un fichier de configuration qu'Odoo refuserait au redémarrage
    arrête la mise à jour à la détection : code 2, ni arrêt, ni
    sauvegarde, ni écriture, simulation comprise."""

    def ajouter(self, texte):
        with open(self.conf, "a") as f:
            f.write(texte)

    def assert_rien_touche(self):
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertFalse(self.a_appele("backup "))
        self.assertFalse(self.a_appele("odoo "))
        self.assertEqual(self.fichiers_de_sauvegarde(), [])
        self.assertEqual(self.systeme.etat, "active")

    def test_cle_repetee_refusee_avant_l_arret(self):
        self.ajouter("workers = 2\nworkers = 4\n")
        self.assertEqual(self.lancer(), um.CODE_REFUS, self.sortie)
        self.assert_rien_touche()
        self.assertIn(self.conf, self.erreurs)
        # La ligne de la seconde occurrence, sous la ligne du refus.
        debut = um.t("line {line}, {key}: {message}").format(
            line=6, key="workers", message=""
        )
        self.assertIn("\n   " + debut, self.erreurs)

    def test_cle_repetee_refusee_en_simulation(self):
        self.ajouter("workers = 2\nworkers = 4\n")
        self.assertEqual(self.lancer("--dry-run"), um.CODE_REFUS)
        self.assert_rien_touche()
        self.assertNotIn("(simulation)", self.sortie)

    def test_commentaire_apres_une_valeur_typee(self):
        self.ajouter("limit_time_real = 1200 # vingt minutes\n")
        self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assert_rien_touche()
        self.assertIn("limit_time_real = 1200", self.erreurs)

    def test_limite_en_mo_refusee(self):
        self.ajouter("limit_memory_hard = 2560\n")
        self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assert_rien_touche()

    def test_option_typee_selon_la_version_du_checkout(self):
        """gevent_port n'est typé qu'à partir d'Odoo 16 : le .odoo-version
        du dossier de l'unité décide."""
        self.ajouter("gevent_port = non\n")
        ecrire(os.path.join(self.wd, ".odoo-version"), "15.0\n")
        self.assertEqual(self.lancer("--dry-run"), um.CODE_OK, self.erreurs)
        ecrire(os.path.join(self.wd, ".odoo-version"), "18.0\n")
        self.assertEqual(self.lancer("--dry-run"), um.CODE_REFUS)

    def test_avertissement_dans_le_plan_sans_refus(self):
        self.ajouter("limit_memory_soft = 3221225472\nlimit_memory_hard = 2147483648\n")
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)
        self.assertIn("[ATTN]", self.sortie)
        self.assertIn("limit_memory_soft", self.sortie)
        self.assertLess(
            self.sortie.index("limit_memory_soft"),
            self.sortie.index(um.t("Stopping {unit}").split("{")[0]),
        )

    def test_valide_sans_avertissement(self):
        self.assertEqual(self.lancer("--dry-run"), um.CODE_OK)
        self.assertNotIn("[ATTN]", self.sortie)

    def test_option_a_choix_refusee(self):
        self.ajouter("log_level = warning\n")
        self.assertEqual(self.lancer(), um.CODE_REFUS, self.sortie)
        self.assert_rien_touche()
        self.assertIn("log_level", self.erreurs)

    def test_commentaire_apres_une_cle_de_connexion(self):
        self.ajouter("db_host = localhost # socket local\n")
        self.assertEqual(self.lancer(), um.CODE_REFUS, self.sortie)
        self.assert_rien_touche()
        self.assertIn("db_host = localhost", self.erreurs)

    def sans_base_dans_l_unite(self):
        self.systeme.proprietes["ExecStart"] = self.systeme.proprietes[
            "ExecStart"
        ].replace(" -d demo_db", "")

    def test_base_de_db_name_et_fichier_illisible_par_odoo(self):
        """La base ne vient que de db_name, et configparser refuse le
        fichier : le refus nomme le fichier, pas la base."""
        self.sans_base_dans_l_unite()
        self.ajouter("db_name = demo_db\nworkers 2\n")
        self.assertEqual(self.lancer("--dry-run"), um.CODE_REFUS)
        self.assert_rien_touche()
        self.assertIn(self.conf, self.erreurs)
        # « configparser » s'écrit pareil dans toutes les langues du CLI.
        self.assertIn("configparser", self.erreurs)
        self.assertNotIn("--db", self.erreurs)

    def test_config_de_la_ligne_de_commande_absente(self):
        self.systeme.proprietes["ExecStart"] = self.systeme.proprietes[
            "ExecStart"
        ].replace(" -d demo_db", " -d demo_db -c /nonexistent/odoo.conf")
        self.assertEqual(self.lancer("--dry-run"), um.CODE_REFUS)
        self.assert_rien_touche()
        self.assertIn(
            um.t("Configuration file not found: {path}.").format(
                path="/nonexistent/odoo.conf"
            ),
            self.erreurs,
        )
        self.assertNotIn("sudo", self.erreurs)

    def test_odoo_conf_propre_et_fichier_de_l_unite_refuse(self):
        """Avec --odoo-conf, systemctl start relance l'unité sur SON
        fichier : ses erreurs refusent aussi, avant l'arrêt."""
        copie = ecrire(os.path.join(self.tmp, "copie.conf"), self.CONFIG)
        self.ajouter("workers = 2\nworkers = 4\n")
        self.assertEqual(self.lancer("--odoo-conf", copie), um.CODE_REFUS, self.sortie)
        self.assert_rien_touche()
        self.assertIn(self.conf, self.erreurs)

    def test_odoo_conf_propre_et_fichier_de_l_unite_valide(self):
        copie = ecrire(os.path.join(self.tmp, "copie.conf"), self.CONFIG)
        self.assertEqual(
            self.lancer("--dry-run", "--odoo-conf", copie),
            um.CODE_OK,
            self.erreurs,
        )


class TestOdooHorsDuService(Base):
    def test_meme_base_refuse_puis_relance(self):
        self.systeme.processus_liste = [
            (4242, ["python3", "./odoo-bin", "-c", "c.conf", "-d", "demo_db"])
        ]
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertFalse(self.a_appele("odoo "))
        self.assertFalse(self.a_appele("backup "))
        self.assertLess(self.rang("systemctl stop"), self.rang("systemctl start"))

    def test_force_continue(self):
        self.systeme.processus_liste = [
            (4242, ["python3", "./odoo-bin", "-d", "demo_db"])
        ]
        self.assertEqual(self.lancer("--force"), um.CODE_OK)
        self.assertIn("--force", self.sortie)

    def test_autre_base_n_est_pas_une_gene(self):
        self.systeme.processus_liste = [
            (4242, ["python3", "./odoo-bin", "-d", "autre_db"])
        ]
        self.assertEqual(self.lancer(), um.CODE_OK)

    def test_port_qui_repond_encore(self):
        self.systeme.port_apres_arret = True
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertFalse(self.a_appele("odoo "))
        self.assertTrue(self.a_appele("systemctl start"))


class TestRedemarrage(Base):
    def test_start_en_echec(self):
        self.systeme.demarrage_code = 1
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertIn("journalctl -u erplibre_demo.service", self.sortie)

    def test_journal_du_namespace_de_l_unite(self):
        """LogNamespace= : le journal relu après la relance est celui du
        namespace, et la commande conseillée sur un échec le nomme."""
        self.systeme.proprietes["LogNamespace"] = "ns_essai"
        self.systeme.journal_texte = LIGNE_ERREUR + "\n"
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertEqual(self.systeme.namespace_journal, "ns_essai")
        self.assertIn("Failed to load module", self.sortie)
        self.assertIn("ns_essai", self.sortie)
        self.systeme.demarrage_code = 1
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertIn(
            "journalctl -u erplibre_demo.service --namespace=ns_essai",
            self.sortie,
        )

    def test_sans_namespace_le_journal_par_defaut(self):
        self.lancer()
        self.assertEqual(self.systeme.namespace_journal, "")

    def test_namespace_invalide_n_arrete_pas_la_mise_a_jour(self):
        """Un LogNamespace= que journalctl ne recevrait pas est écarté :
        la mise à jour a lieu, le journal par défaut est relu, et le plan
        nomme le namespace écarté."""
        self.systeme.proprietes["LogNamespace"] = "a/b"
        self.assertEqual(self.lancer(), um.CODE_OK)
        self.assertEqual(self.systeme.namespace_journal, "")
        self.assertIn(
            um.t("{name} (invalid name: the default journal is read)").format(
                name="a/b"
            ),
            self.sortie,
        )

    def test_systemd_qui_lit_le_namespace(self):
        argv = []

        def lanceur(commande, delai=60):
            argv.append(list(commande))
            return 0, ""

        self.systeme.lanceur = lanceur
        um.Systeme.journal(self.systeme, "u.service", 1000, "ns_essai")
        self.assertIn("--namespace=ns_essai", argv[0])

    def test_actif_mais_n_ecoute_pas(self):
        self.systeme.ecoute_apres_demarrage = False
        self.assertEqual(self.lancer("--start-wait", "6"), um.CODE_ECHEC)
        self.assertIn("10000", self.sortie)
        self.assertFalse(self.a_appele("sonde "))

    def test_pas_de_reponse_http(self):
        self.systeme.sonde = False
        self.assertEqual(self.lancer(), um.CODE_ECHEC)

    def test_erreur_au_journal_apres_demarrage(self):
        self.systeme.journal_texte = LIGNE_ERREUR + "\n"
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertIn("Failed to load module", self.sortie)

    def test_l_epoque_est_prise_avant_start(self):
        # Le faux `start` avance l'horloge : une époque lue après lui est
        # plus grande que `horloge_au_demarrage` - 10, et plus petite
        # seulement si elle est lue avant.
        self.lancer()
        self.assertIsNotNone(self.systeme.epoque_journal)
        self.assertLess(self.systeme.epoque_journal, self.systeme.horloge_au_demarrage)

    def test_erreur_au_logfile_apres_demarrage(self):
        logfile = ecrire(os.path.join(self.wd, "odoo.log"))
        with open(self.conf, "a") as f:
            f.write("logfile = odoo.log\n")
        self.systeme.odoo_logfile = logfile
        self.systeme.logfile_au_demarrage = LIGNE_ERREUR + "\n"
        self.assertEqual(self.lancer(), um.CODE_ECHEC, self.sortie)
        self.assertIn(
            um.t(
                "{count} ERROR/CRITICAL record(s) in {groups} group(s) since the start."
            ).format(count=1, groups=1),
            self.sortie,
        )

    def test_u2_journal_apres_demarrage_groupe(self):
        """`journalctl -o cat` : les lignes de la trace, sans préfixe,
        restent avec leur en-tête ; le service reste lancé."""
        self.systeme.journal_texte = TRACE_KEYERROR * 2
        self.assertEqual(self.lancer(), um.CODE_ECHEC, self.sortie)
        self.assertIn("[2x] KeyError: 'x'", self.sortie)
        self.assertNotIn("[1x] Traceback", self.sortie)
        self.assertEqual(self.systeme.etat, "active")


class TestApresLaRelance(Base):
    """Préchauffage profond (`--warmup-deep`) et santé : après une relance
    vérifiée seulement, verrou relâché, en ATTN au plus."""

    def test_ordre_avec_warmup_deep(self):
        self.assertEqual(self.lancer("--warmup-deep"), um.CODE_OK)
        self.assertLess(self.rang("systemctl start"), self.rang("sonde "))
        self.assertLess(self.rang("sonde "), self.rang("journalctl"))
        self.assertLess(self.rang("journalctl"), self.rang("prechauffage"))
        self.assertLess(self.rang("prechauffage"), self.rang("sante"))
        self.assertIn("prechauffage 127.0.0.1:10000", self.systeme.appels)
        self.assertIn("[9/9]", self.sortie)
        self.assertTrue(self.systeme.verrou_libre_apres)
        # La ligne finale reste la dernière.
        fin = um.t("Update finished: {modules}").format(
            modules="my_module_a,my_module_b"
        )
        self.assertTrue(self.sortie.rstrip().endswith(fin), self.sortie)
        self.assertIn("login ok", self.sortie)

    def test_sans_l_option_la_sante_seule(self):
        self.assertEqual(self.lancer(), um.CODE_OK)
        self.assertFalse(self.a_appele("prechauffage"))
        self.assertTrue(self.a_appele("sante 127.0.0.1:10000 None"))

    def test_list_db_transmis(self):
        with open(self.conf, "a") as f:
            f.write("list_db = False\n")
        self.lancer()
        self.assertTrue(self.a_appele("sante 127.0.0.1:10000 False"))

    def test_relance_en_echec_ni_l_un_ni_l_autre(self):
        self.systeme.demarrage_code = 1
        self.assertEqual(self.lancer("--warmup-deep"), um.CODE_ECHEC)
        self.assertFalse(self.a_appele("prechauffage"))
        self.assertFalse(self.a_appele("sante"))

    def test_mise_a_jour_en_echec_ni_l_un_ni_l_autre(self):
        self.systeme.odoo_issue = um.Issue(1, False, False)
        self.assertEqual(self.lancer("--warmup-deep"), um.CODE_ECHEC)
        self.assertFalse(self.a_appele("prechauffage"))
        self.assertFalse(self.a_appele("sante"))

    def test_service_arrete_avant_ni_l_un_ni_l_autre(self):
        self.systeme.etat = "inactive"
        self.assertEqual(self.lancer("--warmup-deep"), um.CODE_OK)
        self.assertFalse(self.a_appele("prechauffage"))
        self.assertFalse(self.a_appele("sante"))

    def test_simulation_les_annonce_sans_les_lancer(self):
        self.systeme.euid_valeur = 1000
        self.assertEqual(self.lancer("--dry-run", "--warmup-deep"), 0)
        self.assertFalse(self.a_appele("prechauffage"))
        self.assertFalse(self.a_appele("sante"))
        adresse = "http://127.0.0.1:10000"
        self.assertIn(
            um.t("deep cache warm-up of {url}").format(url=adresse),
            self.sortie,
        )
        self.assertIn(um.t("health check of {url}").format(url=adresse), self.sortie)
        self.lancer("--dry-run")
        self.assertNotIn(
            um.t("deep cache warm-up of {url}").format(url=adresse),
            self.sortie,
        )

    def test_un_fail_de_sante_devient_attn(self):
        self.systeme.resultats_sante = [
            health_check.Resultat(
                "db_manager",
                health_check.FAIL,
                "manager exposed",
                conseil="shut the manager page",
            ),
            health_check.Resultat("hsts", health_check.SKIP, "skipped row"),
        ]
        self.assertEqual(self.lancer(), um.CODE_OK)
        self.assertIn("[ATTN] manager exposed", self.sortie)
        self.assertIn("→ shut the manager page", self.sortie)
        self.assertNotIn("[FAIL] manager exposed", self.sortie)
        self.assertNotIn("skipped row", self.sortie)

    def test_echecs_du_prechauffage_en_attn(self):
        self.systeme.bilan.pages = 3
        self.systeme.bilan.echecs = [("/page-b", 500)]
        self.assertEqual(self.lancer("--warmup-deep"), um.CODE_OK)
        self.assertIn("[ATTN]", self.sortie)
        self.assertIn("/page-b: 500", self.sortie)

    def test_une_exception_ne_change_rien(self):
        self.systeme.lever = {
            "prechauffage": RuntimeError("panne de prechauffage"),
            "sante": RuntimeError("panne de sante"),
        }
        self.assertEqual(self.lancer("--warmup-deep"), um.CODE_OK)
        self.assertIn("panne de prechauffage", self.sortie)
        self.assertIn("panne de sante", self.sortie)
        self.assertEqual(self.systeme.etat, "active")

    def test_ctrl_c_n_arrete_que_le_prechauffage(self):
        self.systeme.lever = {"prechauffage": KeyboardInterrupt()}
        self.assertEqual(self.lancer("--warmup-deep"), um.CODE_OK)
        self.assertTrue(self.a_appele("sante"))
        self.assertEqual(self.systeme.etat, "active")


class TestVerrouRootSimulation(Base):
    def test_verrou_pris_rend_75_sans_rien_arreter(self):
        with lock.Verrou("erplibre-db-demo_db", self.verrous):
            self.assertEqual(self.lancer(), um.CODE_VERROU)
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertIn("demo_db", self.erreurs)

    def test_dossier_du_verrou_absent_refuse_sans_rien_arreter(self):
        self.systeme.dossier_verrou = os.path.join(self.tmp, "absent")
        self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assertIn("absent", self.erreurs)
        self.assertFalse(self.a_appele("systemctl stop"))

    def test_le_verrou_de_la_base_est_partage_et_strict(self):
        verrou = um.Systeme(interactif=False, dossier_verrou=self.verrous).verrou(
            "demo_db"
        )
        self.assertTrue(verrou.strict)
        self.assertEqual(
            verrou.chemin,
            os.path.join(self.verrous, "erplibre-db-demo_db.lock"),
        )

    def test_root_exige(self):
        self.systeme.euid_valeur = 1000
        self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assertFalse(self.a_appele("systemctl stop"))

    def test_simulation_ne_touche_rien(self):
        self.systeme.euid_valeur = 1000
        with lock.Verrou("erplibre-db-demo_db", self.verrous):
            self.assertEqual(self.lancer("--dry-run"), um.CODE_OK)
        for interdit in (
            "systemctl stop",
            "systemctl start",
            "odoo ",
            "backup ",
        ):
            self.assertFalse(self.a_appele(interdit), interdit)
        self.assertFalse(os.path.exists(self.journaux))
        self.assertFalse(os.path.exists(self.dossier))
        self.assertIn(
            "(simulation) systemctl stop -- erplibre_demo.service", self.sortie
        )
        self.assertIn("--stop-after-init", self.sortie)
        self.assertIn("pg_dump --no-owner demo_db", self.sortie)
        self.assertNotIn("odoo_bin.sh", self.sortie)

    def test_simulation_affiche_les_commandes_executees(self):
        self.systeme.proprietes["User"] = "svc"
        self.assertEqual(self.lancer("--dry-run"), um.CODE_OK)
        simulation = self.sortie
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)
        for nature in ("backup", "odoo"):
            with self.subTest(nature=nature):
                argv = self.systeme.vu[nature]["argv"]
                self.assertEqual(argv[:3], ["runuser", "-u", "svc"])
                self.assertIn(um.joindre(argv), simulation)


class TestDetection(Base):
    LIGNES = (
        "erplibre_demo.service loaded active running demo\n"
        "nginx.service loaded active running web\n"
    )

    def test_unite_devinee_par_le_dossier_de_travail(self):
        self.systeme.liste_unites = (
            "erplibre_demo.service loaded active running demo\n"
            "erplibre_autre.service loaded active running autre\n"
        )
        self.systeme.workdirs = {"erplibre_autre.service": "/srv/autre"}
        args = um.analyser(["--module", "base", "--dry-run"])
        with contextlib.redirect_stdout(io.StringIO()):
            plan = um.detecter(args, self.systeme, racine=self.wd)
        self.assertEqual(plan.unite, "erplibre_demo.service")
        self.assertEqual(plan.origine_unite, "workdir")

    def test_unites_ambigues_refusees(self):
        self.systeme.liste_unites = (
            "erplibre_x.service loaded active running x\n"
            "odoo.service loaded active running y\n"
        )
        args = um.analyser(["--module", "base"])
        with self.assertRaises(um.Refus) as ctx:
            um.detecter(args, self.systeme, racine="/srv/ailleurs")
        self.assertIn("odoo.service", str(ctx.exception))
        self.assertFalse(self.a_appele("systemctl stop"))

    def test_service_explicite_l_emporte(self):
        self.systeme.liste_unites = self.LIGNES
        self.lancer("--dry-run")
        self.assertFalse(self.a_appele("systemctl list-units"))

    def test_service_introuvable(self):
        self.assertEqual(self.lancer("--service", "absent"), um.CODE_REFUS)
        self.assertIn("absent.service", self.erreurs)
        self.assertFalse(self.a_appele("systemctl stop"))

    def test_base_explicite_puis_unite_puis_db_name(self):
        # Sans sauvegarde : le filestore inventé est celui de demo_db.
        self.lancer("--db", "my_db", "--dry-run", "--no-backup")
        self.assertIn("-d my_db", self.sortie)
        self.systeme.proprietes["ExecStart"] = (
            "{ path=/bin/bash ; argv[]=/bin/bash "
            + os.path.join(self.wd, "run.sh")
            + " ; ignore_errors=no }"
        )
        with open(self.conf, "a") as f:
            f.write("db_name = conf_db\n")
        self.lancer("--dry-run", "--no-backup")
        self.assertIn("conf_db (db_name)", self.sortie)

    def test_base_introuvable(self):
        self.systeme.proprietes["ExecStart"] = (
            "{ path=/bin/bash ; argv[]=/bin/bash "
            + os.path.join(self.wd, "run.sh")
            + " ; ignore_errors=no }"
        )
        with open(self.conf, "a") as f:
            f.write("db_name = False\n")
        self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assertIn("--db", self.erreurs)
        self.assertFalse(self.a_appele("systemctl stop"))

    def test_port_de_l_unite_l_emporte(self):
        self.systeme.proprietes["ExecStart"] = (
            "{ path=/bin/bash ; argv[]=/bin/bash "
            + os.path.join(self.wd, "run.sh")
            + " -d demo_db -p 8090 ; ignore_errors=no }"
        )
        self.lancer("--dry-run")
        self.assertIn("127.0.0.1:8090", self.sortie)

    def test_modules(self):
        self.assertEqual(self.lancer("--module", "zzz"), um.CODE_REFUS)
        self.assertIn("zzz", self.erreurs)
        self.systeme.appels.clear()
        self.assertEqual(
            um.main(
                [
                    "--module",
                    "zzz_*",
                    "--service",
                    "erplibre_demo",
                    "--dry-run",
                ],
                self.systeme,
                report.Rapport(flux=io.StringIO(), erreurs=io.StringIO()),
            ),
            um.CODE_REFUS,
        )

    def test_all(self):
        self.systeme.appels.clear()
        sortie = io.StringIO()
        code = um.main(
            ["--module", "all", "--service", "erplibre_demo", "--dry-run"],
            self.systeme,
            report.Rapport(flux=sortie, erreurs=io.StringIO()),
        )
        self.assertEqual(code, um.CODE_OK)
        self.assertIn("-u all ", sortie.getvalue())

    def test_motifs_refuses_par_l_analyseur(self):
        for valeur in ("my_module_*; rm -rf /", "My", "all,base", ""):
            with self.subTest(valeur=valeur):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as ctx:
                        um.analyser(["--module", valeur])
                self.assertEqual(ctx.exception.code, 2)

    def test_options_numeriques_refusees(self):
        for option in (
            ["--timeout", "0"],
            ["--start-wait", "a[$(id)]"],
            ["--timeout"],
        ):
            with self.subTest(option=option):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as ctx:
                        um.analyser(["--module", "base"] + option)
                self.assertEqual(ctx.exception.code, 2)

    def test_dossier_de_la_base_simule_sans_rien_creer(self):
        self.assertEqual(self.lancer("--dry-run"), um.CODE_OK, self.erreurs)
        self.assertIn(
            "(simulation) mkdir -m 0700 -- " + self.dossier + " && chown demo: --",
            self.sortie,
        )
        self.assertLess(self.sortie.index("mkdir"), self.sortie.index("systemctl stop"))
        self.assertFalse(os.path.exists(self.dossier))
        self.assertFalse(self.a_appele("mkdir"))

    def test_dossiers_crees_avant_l_arret_au_compte_de_l_unite(self):
        self.systeme.proprietes["User"] = "svc"
        self.assertEqual(self.lancer(), um.CODE_OK, self.erreurs)
        self.assertLess(
            self.rang(f"mkdir {self.dossier} svc"), self.rang("systemctl stop")
        )
        etat_base = os.path.join(self.etat, "demo_db")
        self.assertLess(
            self.rang(f"mkdir {etat_base} svc"), self.rang("systemctl stop")
        )
        self.assertEqual(len(self.fichiers_de_sauvegarde()), 2)

    def test_dossier_non_inscriptible_refuse_avant_l_arret(self):
        os.mkdir(self.dossier)
        self.systeme.non_inscriptibles.add(self.dossier)
        self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assertIn(self.dossier, self.erreurs)
        self.assertIn("--no-backup", self.erreurs)
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertEqual(self.lancer("--no-backup", "--dry-run"), um.CODE_OK)

    def test_creation_en_echec_rien_arrete(self):
        self.systeme.lever["mkdir"] = PermissionError(errno.EACCES, "refus")
        self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assertIn(self.dossier, self.erreurs)
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertEqual(self.systeme.etat, "active")

    def test_espace_insuffisant_refuse_avant_l_arret(self):
        self.systeme.libre = 10
        self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assertIn("--no-backup", self.erreurs)
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertFalse(self.a_appele("backup "))

    def test_filestore_absent_avec_pieces_jointes_stockees(self):
        import shutil

        shutil.rmtree(self.filestore)
        self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assertIn(self.filestore, self.erreurs)
        self.assertFalse(self.a_appele("systemctl stop"))

    def test_base_illisible_refuse_avant_l_arret(self):
        self.systeme.faits = {"base": None}
        self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assertFalse(self.a_appele("systemctl stop"))

    def test_dossiers_passes_et_non_les_valeurs_par_defaut(self):
        self.assertEqual(self.lancer(), um.CODE_OK, self.erreurs)
        zips = [n for n in self.fichiers_de_sauvegarde() if n.endswith(".zip")]
        self.assertEqual(len(zips), 1)
        self.assertTrue(
            os.path.isfile(os.path.join(self.etat, "demo_db", "state.json"))
        )
        for defaut in (self.dest_defaut, self.etat_defaut):
            self.assertFalse(os.path.exists(defaut), defaut)

    def test_simulation_sans_root_prevoit_les_dossiers_sous_sudo(self):
        if os.geteuid() == 0:
            self.skipTest("root écrit partout")
        parent = os.path.join(self.tmp, "lecture_seule")
        os.mkdir(parent)
        os.chmod(parent, 0o555)
        self.addCleanup(os.chmod, parent, 0o755)
        dest = os.path.join(parent, "sauvegardes")
        self.systeme.euid_valeur = 1000
        self.assertEqual(
            self.lancer("--dry-run", "--backup-dest", dest),
            um.CODE_OK,
            self.erreurs,
        )
        self.assertIn("sudo mkdir -m 0755 -- " + dest, self.sortie)
        self.assertIn(
            "sudo chown demo: -- " + os.path.join(dest, "demo_db"),
            self.sortie,
        )
        self.assertFalse(os.path.exists(dest))

    def test_list_db_n_empeche_plus_la_sauvegarde(self):
        with open(self.conf, "a") as f:
            f.write("list_db = False\n")
        self.assertEqual(self.lancer(), um.CODE_OK, self.erreurs)
        self.assertTrue(self.a_appele("backup "))

    def test_simulation_par_un_autre_compte_estimation_inconnue(self):
        self.systeme.euid_valeur = 1000
        self.systeme.proprietes["User"] = "svc"
        self.assertEqual(self.lancer("--dry-run"), um.CODE_OK, self.erreurs)
        self.assertIn(um.t("unknown (requires sudo)"), self.sortie)
        self.assertFalse(self.a_appele("requete "))


def champ_base(base, origine):
    """Le motif de la seule ligne du champ Database qui porte `base
    (origine)`, ancré au début et à la fin de la ligne."""
    return re.compile(
        r"^  "
        + re.escape(um.t("Database"))
        + r" +"
        + re.escape(f"{base} ({origine})")
        + r"$",
        re.M,
    )


class TestProfil(Base):
    """Le profil de production de l'instance : valeurs posées, ligne de
    commande gagnante, options exclues, affichage dans le plan."""

    NOM = "erplibre_demo.service"

    def setUp(self):
        super().setUp()
        self.profils = os.path.join(self.tmp, "production")
        os.makedirs(self.profils)
        rustine = mock.patch.object(profil, "RACINE_PROFILS", self.profils)
        rustine.start()
        self.addCleanup(rustine.stop)

    def profil(self, groupes, nom=NOM, dossier=None):
        """Écrit `<dossier>/<nom>.json` (0644) et rend son chemin."""
        doc = {"version": 1, "service": nom}
        doc.update(groupes)
        chemin = os.path.join(dossier or self.profils, nom + ".json")
        ecrire(chemin, json.dumps(doc))
        os.chmod(chemin, 0o644)
        return chemin

    def analyser(self, *options):
        argv = ["--module", "base", "--service", "erplibre_demo"]
        return um.analyser(argv + list(options))

    def refus(self, argv):
        """Le code de sortie et stderr d'une analyse qui refuse."""
        erreurs = io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            with self.assertRaises(SystemExit) as ctx:
                um.analyser(argv)
        return ctx.exception.code, erreurs.getvalue()

    def test_valeurs_du_profil_posees(self):
        self.profil(
            {
                "update_module": {
                    "timeout": 77,
                    "warmup_deep": True,
                    "ignore_error": ["^odoo\\.addons\\.exemple_bruit"],
                    "log_dir": "/srv/journaux",
                }
            }
        )
        args = self.analyser()
        self.assertTrue(args.profil.actif)
        self.assertEqual(args.timeout, 77)
        self.assertTrue(args.warmup_deep)
        self.assertEqual(args.log_dir, "/srv/journaux")
        self.assertEqual(
            [m.pattern for m in args.ignore_error],
            ["^odoo\\.addons\\.exemple_bruit"],
        )
        self.assertEqual(args.profil.origine("timeout"), "profil")
        self.assertEqual(args.profil.origine("start_wait"), "defaut")
        self.assertEqual(args.start_wait, um.DELAI_DEMARRAGE)
        self.assertEqual(args.modules, ["base"])

    def test_alias_lus_dans_les_autres_groupes(self):
        self.profil(
            {
                "instance": {"db": "exemple_db"},
                "backup": {
                    "dest": "/srv/sauvegardes",
                    "state_dir": "/srv/etat",
                    "keep_daily": 10,
                },
            }
        )
        args = self.analyser()
        self.assertEqual(args.db, "exemple_db")
        self.assertEqual(args.backup_dest, "/srv/sauvegardes")
        self.assertEqual(args.state_dir, "/srv/etat")
        self.assertFalse(hasattr(args, "keep_daily"))

    def test_la_ligne_de_commande_gagne(self):
        self.profil(
            {
                "instance": {"db": "exemple_db"},
                "update_module": {
                    "timeout": 77,
                    "ignore_error": ["^exemple_a", "^exemple_b"],
                },
            }
        )
        args = self.analyser(
            "--timeout",
            "99",
            "--ignore-error",
            "^exemple_c",
            "--db",
            "demo_db",
        )
        self.assertEqual(args.timeout, 99)
        self.assertEqual(args.db, "demo_db")
        self.assertEqual([m.pattern for m in args.ignore_error], ["^exemple_c"])
        for dest in ("timeout", "ignore_error", "db"):
            with self.subTest(dest=dest):
                self.assertEqual(args.profil.origine(dest), "cli")
        self.assertEqual(
            sorted(e.dest for e in args.profil.ecartees),
            ["db", "ignore_error", "timeout"],
        )
        avertissements = "\n".join(args.profil.avertissements(um.t))
        self.assertIn(
            um.t(
                "{count} value(s) of {option} from the profile replaced by"
                " the command line"
            ).format(count=2, option="--ignore-error"),
            avertissements,
        )

    def test_options_exclues_ignorees(self):
        self.profil(
            {
                "update_module": {
                    "modules": ["exemple_module"],
                    "service": "odoo-exemple.service",
                    "odoo_conf": "/srv/exemple/odoo.conf",
                    "user": "exemple",
                    "no_backup": True,
                    "force": True,
                    "dry_run": True,
                    "db": "exemple_db",
                    "timeout": 77,
                }
            }
        )
        args = self.analyser()
        self.assertEqual(args.modules, ["base"])
        self.assertEqual(args.service, "erplibre_demo.service")
        self.assertIsNone(args.odoo_conf)
        self.assertIsNone(args.user)
        self.assertFalse(args.no_backup)
        self.assertFalse(args.force)
        self.assertFalse(args.dry_run)
        # Une dest aliasée n'est pas une clé de son propre groupe.
        self.assertIsNone(args.db)
        self.assertEqual(args.profil.inconnues, ["update_module.db"])
        self.assertEqual(
            sorted(e.dest for e in args.profil.ecartees),
            sorted(
                [
                    "modules",
                    "service",
                    "odoo_conf",
                    "user",
                    "no_backup",
                    "force",
                    "dry_run",
                ]
            ),
        )
        self.assertEqual({e.raison for e in args.profil.ecartees}, {"exclue"})
        self.assertEqual(args.timeout, 77)

    def test_options_exclues_annoncees_et_sans_effet_dans_le_plan(self):
        self.profil({"update_module": {"no_backup": True, "force": True}})
        # Le port répond encore après l'arrêt : sans `--force` effectif, la
        # mise à jour est refusée, et la sauvegarde reste prévue au plan.
        self.systeme.port_apres_arret = True
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertIn("update_module.no_backup", self.sortie)
        self.assertIn("update_module.force", self.sortie)
        self.assertNotIn(um.t("none (--no-backup)"), self.sortie)

    def test_plan_simule_montre_l_origine_profil(self):
        self.profil(
            {
                "instance": {"db": "demo_db"},
                "update_module": {
                    "timeout": 77,
                    "warmup_deep": True,
                    "ignore_error": ["^exemple_a", "^exemple_b"],
                },
            }
        )
        self.assertEqual(self.lancer("--dry-run"), um.CODE_OK, self.erreurs)
        chemin = os.path.join(self.profils, self.NOM + ".json")
        self.assertIn(um.t("Profile"), self.sortie)
        self.assertIn(
            um.t("{path} — {count} value(s)").format(path=chemin, count=4),
            self.sortie,
        )
        lignes = [
            um.t("{option} {value} (profile)").format(option=o, value=v)
            for o, v in (
                ("--timeout", 77),
                ("--ignore-error", "^exemple_a"),
                ("--ignore-error", "^exemple_b"),
                ("--db", "demo_db"),
            )
        ]
        lignes.append(um.t("{option} (profile)").format(option="--warmup-deep"))
        for ligne in lignes:
            with self.subTest(ligne=ligne):
                self.assertIn(ligne, self.sortie)
                # Les valeurs du profil précèdent les commandes simulées.
                self.assertLess(
                    self.sortie.index(ligne),
                    self.sortie.index("(simulation)"),
                )
        # Le champ Database lui-même, ancré : la ligne de détail
        # `--db demo_db (profile)` ne le satisfait pas.
        self.assertRegex(self.sortie, champ_base("demo_db", um.t("profile")))
        self.assertEqual(
            self.lancer("--dry-run", "--db", "demo_db"),
            um.CODE_OK,
            self.erreurs,
        )
        self.assertRegex(self.sortie, champ_base("demo_db", "--db"))
        self.assertIn(
            um.t("deep cache warm-up of {url}").format(url="http://127.0.0.1:10000"),
            self.sortie,
        )
        # Le préchauffage du profil s'annonce, la simulation n'arrête rien.
        self.assertFalse(self.a_appele("systemctl stop"))

    def test_sans_profil_rien_n_est_affiche(self):
        self.assertEqual(self.lancer("--dry-run"), um.CODE_OK, self.erreurs)
        self.assertNotIn(um.t("Profile"), self.sortie)

    def test_no_profile(self):
        self.profil({"update_module": {"timeout": 77}})
        args = self.analyser("--no-profile")
        self.assertFalse(args.profil.actif)
        self.assertEqual(args.timeout, um.DELAI_MISE_A_JOUR)
        self.assertEqual(self.lancer("--dry-run", "--no-profile"), um.CODE_OK)
        self.assertNotIn(um.t("Profile"), self.sortie)

    def test_no_abrege_est_ambigu(self):
        code, erreurs = self.refus(["--module", "base", "--no"])
        self.assertEqual(code, 2)
        self.assertIn("--no-backup", erreurs)
        self.assertIn("--no-profile", erreurs)

    def test_profile_explicite_pose_le_service(self):
        ailleurs = os.path.join(self.tmp, "ailleurs")
        chemin = self.profil(
            {"update_module": {"timeout": 77}},
            nom="odoo-exemple.service",
            dossier=ailleurs,
        )
        args = um.analyser(["--module", "base", "--profile", chemin])
        self.assertEqual(args.service, "odoo-exemple.service")
        self.assertEqual(args.timeout, 77)
        code, erreurs = self.refus(
            ["--module", "base", "--profile", chemin, "--service", "autre"]
        )
        self.assertEqual(code, 2)

    def test_profil_invalide_refuse_code_2(self):
        for groupe, attendu in (
            ({"update_module": {"log_dir": "journaux"}}, "log_dir"),
            ({"update_module": {"timeout": "abc"}}, "timeout"),
            ({"update_module": {"ignore_error": [".*"]}}, "ignore_error"),
            ({"update_module": {"warmup_deep": "oui"}}, "warmup_deep"),
            ({"backup": {"dest": "sauvegardes"}}, "backup.dest"),
        ):
            with self.subTest(attendu=attendu):
                self.profil(groupe)
                code, erreurs = self.refus(
                    ["--module", "base", "--service", "erplibre_demo"]
                )
                self.assertEqual(code, 2)
                self.assertIn(attendu, erreurs)

    def test_profil_invalide_n_arrete_rien(self):
        self.profil({"update_module": {"timeout": 0}})
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                self.lancer()
        self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(self.systeme.appels, [])

    def test_valider_apres_la_pose(self):
        self.profil({"update_module": {"timeout": 77}})
        code, erreurs = self.refus(
            ["--module", "all", "--module", "base", "--service", "x"]
        )
        self.assertEqual(code, 2)
        self.assertIn("'all'", erreurs)

    def test_unite_devinee_une_seule_fois(self):
        self.systeme.liste_unites = "erplibre_demo.service loaded active running demo\n"
        self.profil({"update_module": {"timeout": 77}})
        sortie = io.StringIO()
        code = um.main(
            ["--module", "my_module_*", "--dry-run", "--no-backup"],
            self.systeme,
            report.Rapport(flux=sortie, erreurs=io.StringIO()),
        )
        self.assertEqual(code, um.CODE_OK)
        self.assertIn(
            um.t("{option} {value} (profile)").format(option="--timeout", value=77),
            sortie.getvalue(),
        )
        self.assertEqual(
            sum(a.startswith("systemctl list-units") for a in self.systeme.appels),
            1,
        )

    def test_sans_lanceur_aucune_devinette(self):
        self.systeme.liste_unites = "erplibre_demo.service loaded active running demo\n"
        self.profil({"update_module": {"timeout": 77}})
        with mock.patch.object(
            um.systemd, "lancer", side_effect=AssertionError("lancer")
        ):
            args = um.analyser(["--module", "base"])
        self.assertFalse(args.profil.actif)
        self.assertEqual(args.timeout, um.DELAI_MISE_A_JOUR)

    def test_construire_parseur_sans_effet(self):
        with mock.patch.object(
            um.systemd, "lancer", side_effect=AssertionError("lancer")
        ):
            parser = um.construire_parseur()
        dests = {a.dest for a in parser._actions}
        self.assertNotIn("profile", dests)
        self.assertIn("ignore_error", dests)


class TestLancerLong(unittest.TestCase):
    """Le vrai lanceur, sur un python qui dort : délai et interruption."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.journal = os.path.join(d.name, "j.log")
        self.cwd = d.name

    def argv(self, code):
        return [sys.executable, "-c", code]

    def test_code_et_sortie(self):
        s = um.Systeme(interactif=False)
        issue = s.lancer_long(
            self.argv("import os; print(os.getcwd()); raise SystemExit(3)"),
            self.cwd,
            os.environ.copy(),
            self.journal,
            30,
        )
        self.assertEqual(issue, um.Issue(3, False, False))
        with open(self.journal) as f:
            self.assertEqual(f.read().strip(), os.path.realpath(self.cwd))

    def test_delai_depasse_tue_le_groupe(self):
        s = um.Systeme(interactif=False, grace=1)
        issue = s.lancer_long(
            self.argv("import time; time.sleep(60)"),
            self.cwd,
            os.environ.copy(),
            self.journal,
            0.5,
        )
        self.assertTrue(issue.tue)
        self.assertIsNotNone(issue.code)

    def test_ctrl_c_confirme_attend_la_fin(self):
        questions = []

        def oui():
            questions.append(1)
            return True

        s = um.Systeme(interactif=True, grace=5, demander=oui)
        minuterie = threading.Timer(0.5, lambda: os.kill(os.getpid(), signal.SIGINT))
        minuterie.start()
        self.addCleanup(minuterie.cancel)
        issue = s.lancer_long(
            self.argv("import time; time.sleep(60)"),
            self.cwd,
            os.environ.copy(),
            self.journal,
            30,
        )
        self.assertEqual(questions, [1])
        self.assertTrue(issue.interrompu)
        # Rendu seulement une fois le processus terminé : il a un code.
        self.assertIsNotNone(issue.code)

    def test_ctrl_c_non_reprend_puis_oui_interrompt(self):
        pid_fichier = os.path.join(self.cwd, "pid")
        questions = []

        def repondre():
            # Le processus tourne encore à chaque question : « non » l'a
            # laissé continuer.
            with open(pid_fichier) as f:
                os.kill(int(f.read()), 0)
            questions.append(1)
            if len(questions) == 1:
                threading.Timer(
                    0.3, lambda: os.kill(os.getpid(), signal.SIGINT)
                ).start()
                return False
            return True

        s = um.Systeme(interactif=True, grace=5, demander=repondre)
        minuterie = threading.Timer(0.8, lambda: os.kill(os.getpid(), signal.SIGINT))
        minuterie.start()
        self.addCleanup(minuterie.cancel)
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            issue = s.lancer_long(
                self.argv(
                    "import os, time\n"
                    f"open({pid_fichier!r}, 'w').write(str(os.getpid()))\n"
                    "time.sleep(60)"
                ),
                self.cwd,
                os.environ.copy(),
                self.journal,
                30,
            )
        self.assertEqual(questions, [1, 1])
        self.assertIn(um.t("Resuming."), sortie.getvalue())
        self.assertTrue(issue.interrompu)

    def test_ctrl_c_sans_terminal_interrompt_sans_demander(self):
        questions = []
        s = um.Systeme(
            interactif=False,
            grace=5,
            demander=lambda: questions.append(1) or False,
        )
        minuterie = threading.Timer(0.5, lambda: os.kill(os.getpid(), signal.SIGINT))
        minuterie.start()
        self.addCleanup(minuterie.cancel)
        issue = s.lancer_long(
            self.argv("import time; time.sleep(60)"),
            self.cwd,
            os.environ.copy(),
            self.journal,
            30,
        )
        self.assertEqual(questions, [])
        self.assertTrue(issue.interrompu)

    def test_term_ignore_puis_kill_apres_la_grace(self):
        s = um.Systeme(interactif=False, grace=1)
        depart = time.monotonic()
        issue = s.lancer_long(
            self.argv(
                "import signal, time\n"
                "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                "time.sleep(60)"
            ),
            self.cwd,
            os.environ.copy(),
            self.journal,
            0.5,
        )
        self.assertTrue(issue.tue)
        self.assertEqual(issue.code, -signal.SIGKILL)
        self.assertGreaterEqual(time.monotonic() - depart, 1.4)

    def test_le_groupe_entier_est_arrete(self):
        pid_fichier = os.path.join(self.cwd, "petit_enfant")
        s = um.Systeme(interactif=False, grace=1)
        s.lancer_long(
            self.argv(
                "import subprocess, sys, time\n"
                "p = subprocess.Popen([sys.executable, '-c',"
                " 'import time; time.sleep(60)'])\n"
                f"open({pid_fichier!r}, 'w').write(str(p.pid))\n"
                "time.sleep(60)"
            ),
            self.cwd,
            os.environ.copy(),
            self.journal,
            1.5,
        )
        with open(pid_fichier) as f:
            petit_enfant = int(f.read())
        self.assertTrue(attendre_disparition(petit_enfant, 5))

    def test_propre_session(self):
        s = um.Systeme(interactif=False)
        issue = s.lancer_long(
            self.argv("import os; print(os.getpid(), os.getpgid(0), os.getsid(0))"),
            self.cwd,
            os.environ.copy(),
            self.journal,
            30,
        )
        self.assertEqual(issue.code, 0)
        with open(self.journal) as f:
            pid, pgid, sid = (int(v) for v in f.read().split())
        # Meneur de sa session et de son groupe : un Ctrl-C du terminal,
        # envoyé au groupe de premier plan, ne l'atteint pas.
        self.assertEqual((pgid, sid), (pid, pid))
        self.assertNotEqual(pgid, os.getpgrp())


def attendre_disparition(pid, delai):
    """True si `pid` n'existe plus, ou n'est plus qu'un zombie, avant
    `delai` secondes."""
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        try:
            with open(f"/proc/{pid}/stat") as f:
                if f.read().rsplit(")", 1)[1].split()[0] == "Z":
                    return True
        # Un processus qui disparaît entre l'ouverture et la lecture de son
        # `stat` lève ProcessLookupError (ESRCH) plutôt que FileNotFoundError.
        except (FileNotFoundError, ProcessLookupError):
            return True
        time.sleep(0.1)
    return False


class TestSignauxReels(Base):
    """Les vrais gestionnaires de signaux de `Systeme`, dans ce processus.

    Chaque test remet les gestionnaires d'origine, quoi qu'il arrive.
    """

    SIGNAUX = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

    def setUp(self):
        super().setUp()
        origine = {n: signal.getsignal(n) for n in self.SIGNAUX}

        def remettre():
            for numero, gestionnaire in origine.items():
                signal.signal(numero, gestionnaire)

        self.addCleanup(remettre)
        self.origine = origine

    @staticmethod
    def laisser_passer():
        # Le gestionnaire Python s'exécute entre deux instructions.
        for _ in range(1000):
            pass

    def test_sigterm_devient_interruption(self):
        s = um.Systeme()
        restaurer = s.proteger_signaux()
        try:
            with self.assertRaises(um.Interruption):
                os.kill(os.getpid(), signal.SIGTERM)
                self.laisser_passer()
        finally:
            restaurer()
        self.assertIs(signal.getsignal(signal.SIGTERM), self.origine[signal.SIGTERM])

    def test_ctrl_c_arme_leve_keyboardinterrupt(self):
        s = um.Systeme()
        restaurer = s.proteger_signaux()
        try:
            with self.assertRaises(KeyboardInterrupt):
                os.kill(os.getpid(), signal.SIGINT)
                self.laisser_passer()
        finally:
            restaurer()

    def test_desarme_ne_leve_plus(self):
        s = um.Systeme()
        restaurer = s.proteger_signaux()
        try:
            s.arme = False
            for numero in self.SIGNAUX:
                os.kill(os.getpid(), numero)
                self.laisser_passer()
        finally:
            restaurer()

    def test_ignorer_interruptions_puis_restaurer(self):
        s = um.Systeme()
        restaurer = s.ignorer_interruptions()
        try:
            for numero in self.SIGNAUX:
                self.assertIs(signal.getsignal(numero), signal.SIG_IGN)
        finally:
            restaurer()
        for numero in self.SIGNAUX:
            self.assertIs(signal.getsignal(numero), self.origine[numero])

    def test_signal_au_debut_du_finally_ne_saute_pas_la_relance(self):
        """Un SIGTERM traité au tout début du `finally`, avant la pose des
        SIG_IGN, sur une mise à jour réussie : le désarmement l'ignore."""

        class Tardif(FauxSysteme):
            proteger_signaux = um.Systeme.proteger_signaux

            def ignorer_interruptions(self):
                os.kill(os.getpid(), signal.SIGTERM)
                TestSignauxReels.laisser_passer()
                return um.Systeme.ignorer_interruptions(self)

        systeme = self.systeme = Tardif(self.wd, self.verrous)
        self.assertEqual(self.lancer("--no-backup"), um.CODE_OK, self.sortie)
        self.assertEqual(systeme.etat, "active")

    def test_signaux_pendant_la_relance_ne_l_empechent_pas(self):
        """Gestionnaires réels : SIGTERM pendant `-u` interrompt, puis
        SIGTERM et SIGHUP pendant `systemctl start` n'empêchent rien."""

        class Signaux(FauxSysteme):
            proteger_signaux = um.Systeme.proteger_signaux
            ignorer_interruptions = um.Systeme.ignorer_interruptions

            def lanceur(self, argv, timeout=60):
                if argv[:2] == ["systemctl", "start"]:
                    for numero in (signal.SIGTERM, signal.SIGHUP):
                        os.kill(os.getpid(), numero)
                        TestSignauxReels.laisser_passer()
                return super().lanceur(argv, timeout)

            def lancer_long(self, argv, cwd, env, journal, delai):
                super().lancer_long(argv, cwd, env, journal, delai)
                os.kill(os.getpid(), signal.SIGTERM)
                TestSignauxReels.laisser_passer()
                return um.Issue(0, False, False)

        systeme = self.systeme = Signaux(self.wd, self.verrous)
        code = self.lancer("--no-backup")
        self.assertEqual(code, um.CODE_INTERROMPU, self.sortie)
        self.assertEqual(systeme.etat, "active")
        self.assertIn("systemctl start -- erplibre_demo.service", systeme.appels)
        for numero in self.SIGNAUX:
            self.assertIs(signal.getsignal(numero), self.origine[numero])


class TestDossierDeBaseEnLien(Base):
    """`<backup-dest>/<base>` ou `<state-dir>/<base>` en lien symbolique :
    refus avant tout arrêt, rien écrit au bout du lien. update_module
    passe par `odoo_backup.dossiers_a_creer`, pas par `detecter`."""

    def verifier(self, dossier):
        cible = os.path.join(self.tmp, "cible_du_lien")
        os.makedirs(cible)
        os.symlink(cible, dossier)
        self.assertEqual(self.lancer(), um.CODE_REFUS, self.sortie)
        self.assertIn(
            um.t("{path} is a symbolic link: refused.").format(path=dossier),
            self.erreurs + self.sortie,
        )
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertFalse(self.a_appele("backup "))
        self.assertFalse(self.a_appele("odoo "))
        self.assertEqual(os.listdir(cible), [])

    def test_dossier_des_sauvegardes(self):
        self.verifier(os.path.join(self.dest, "demo_db"))

    def test_dossier_d_etat(self):
        self.verifier(os.path.join(self.etat, "demo_db"))


class TestGroupesMontres(unittest.TestCase):
    def test_limite(self):
        texte = "\n".join(
            f"2026-03-01 11:00:00,000 7 ERROR demo_db odoo.x: panne {chr(97 + i)}"
            for i in range(12)
        )
        args = mock.Mock(ignore_error=[])
        analyse = um.erreurs_du_journal(texte, args)
        flux = io.StringIO()
        um.montrer_groupes(report.Rapport(flux=flux, couleur=False), analyse, 10)
        self.assertEqual(flux.getvalue().count("[1x] odoo.x: panne"), 10)


class TestDossierInscriptible(unittest.TestCase):
    """Le droit d'écrire d'un AUTRE compte, lu sur le mode du dossier.

    Éprouvé avec le compte courant, le seul dont le test connaît les
    droits."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dossier = os.path.join(d.name, "image_db")
        os.mkdir(self.dossier)
        import pwd

        self.compte = pwd.getpwuid(os.getuid()).pw_name

    def test_proprietaire_avec_ecriture(self):
        os.chmod(self.dossier, 0o700)
        self.assertTrue(um.dossier_inscriptible(self.dossier, self.compte))

    def test_proprietaire_sans_ecriture(self):
        if os.getuid() == 0:
            self.skipTest("root écrit partout")
        os.chmod(self.dossier, 0o555)
        self.addCleanup(os.chmod, self.dossier, 0o700)
        self.assertFalse(um.dossier_inscriptible(self.dossier, self.compte))

    def test_absent_ou_compte_inconnu(self):
        self.assertFalse(
            um.dossier_inscriptible(os.path.join(self.dossier, "absent"), self.compte)
        )
        self.assertFalse(
            um.dossier_inscriptible(self.dossier, "compte_inexistant_demo")
        )


class TestCreerDossier(unittest.TestCase):
    """`Systeme.creer_dossier` : mkdir, puis chown à l'uid et au groupe
    principal du compte. chown et passwd sont simulés : le test ne
    demande pas root et ne vise aucun compte réel."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dossier = os.path.join(d.name, "image_db")
        self.compte = mock.Mock(pw_uid=4321, pw_gid=8765)

    def test_mkdir_puis_chown_au_compte(self):
        with (
            mock.patch.object(service.pwd, "getpwnam", return_value=self.compte),
            mock.patch.object(service.os, "fchown") as fchown,
        ):
            um.Systeme(interactif=False).creer_dossier(self.dossier, "svc", 0o700)
        self.assertTrue(os.path.isdir(self.dossier))
        self.assertEqual(os.stat(self.dossier).st_mode & 0o777, 0o700)
        self.assertEqual(fchown.call_count, 1)
        self.assertEqual(fchown.call_args[0][1:], (4321, 8765))

    def remplacer_apres_mkdir(self, par):
        """Un os.mkdir qui, le dossier créé, met `par(chemin)` à sa place —
        ce que le compte propriétaire du parent ferait avant le chown."""
        vrai = os.mkdir

        def mkdir(chemin, mode=0o777):
            vrai(chemin, mode)
            os.rmdir(chemin)
            par(chemin)

        return mock.patch.object(service.os, "mkdir", mkdir)

    def test_nom_remplace_par_un_lien(self):
        victime = os.path.join(os.path.dirname(self.dossier), "victime")
        os.mkdir(victime)
        os.chmod(victime, 0o755)
        for appel in (
            lambda s: s.creer_dossier(self.dossier, "svc", 0o700),
            lambda s: s.mkdir(self.dossier, 0o700),
        ):
            with self.subTest(appel=appel):
                with (
                    mock.patch.object(
                        service.pwd, "getpwnam", return_value=self.compte
                    ),
                    mock.patch.object(service.os, "fchown") as fchown,
                    self.remplacer_apres_mkdir(lambda c: os.symlink(victime, c)),
                ):
                    with self.assertRaises(OSError):
                        appel(um.Systeme(interactif=False))
                fchown.assert_not_called()
                self.assertEqual(os.stat(victime).st_mode & 0o777, 0o755)
                os.remove(self.dossier)

    def test_nom_remplace_par_le_dossier_d_un_autre_compte(self):
        with (
            mock.patch.object(service.pwd, "getpwnam", return_value=self.compte),
            mock.patch.object(service.os, "fchown") as fchown,
            mock.patch.object(service.os, "geteuid", return_value=os.geteuid() + 1),
        ):
            with self.assertRaises(OSError):
                um.Systeme(interactif=False).creer_dossier(self.dossier, "svc")
        fchown.assert_not_called()
        self.assertFalse(os.path.exists(self.dossier))

    def test_chown_en_echec_retire_le_dossier(self):
        with (
            mock.patch.object(service.pwd, "getpwnam", return_value=self.compte),
            mock.patch.object(
                service.os, "fchown", side_effect=PermissionError("refus")
            ),
        ):
            with self.assertRaises(PermissionError):
                um.Systeme(interactif=False).creer_dossier(self.dossier, "svc")
        self.assertFalse(os.path.exists(self.dossier))

    def test_compte_inconnu_ne_cree_rien(self):
        with mock.patch.object(service.pwd, "getpwnam", side_effect=KeyError("x")):
            with self.assertRaises(KeyError):
                um.Systeme(interactif=False).creer_dossier(self.dossier, "svc")
        self.assertFalse(os.path.exists(self.dossier))


class TestSansOptionBase(unittest.TestCase):
    """La base de l'unité retirée de sa ligne de commande, le reste
    recopié tel quel."""

    def test_toutes_les_formes(self):
        for options in (
            ["-d", "unit_db"],
            ["--database", "unit_db"],
            ["--database=unit_db"],
            ["-dunit_db"],
            ["-d", "a_db", "--database=b_db", "-dc_db"],
        ):
            with self.subTest(options=options):
                argv = ["/bin/bash", "run.sh", "-p", "8090"]
                argv += options + ["--log-level=info"]
                self.assertEqual(
                    um.sans_option_base(argv),
                    ["/bin/bash", "run.sh", "-p", "8090", "--log-level=info"],
                )

    def test_le_programme_et_les_autres_options_intacts(self):
        argv = ["-dprog", "-c", "x.conf", "--db-filter=^a$", "--dev=all"]
        self.assertEqual(um.sans_option_base(argv), argv)


class TestUneSeuleBase(Base):
    def test_un_seul_d_quelle_que_soit_la_forme_de_l_unite(self):
        for options in (
            "-d unit_db",
            "--database unit_db",
            "--database=unit_db",
            "-dunit_db",
        ):
            with self.subTest(options=options):
                self.systeme.proprietes["ExecStart"] = (
                    "{ path=/bin/bash ; argv[]=/bin/bash "
                    + os.path.join(self.wd, "run.sh")
                    + f" {options} -p 8090 ; ignore_errors=no }}"
                )
                self.assertEqual(
                    self.lancer("--db", "demo_db", "--no-backup"), um.CODE_OK
                )
                argv = self.systeme.vu["odoo"]["argv"]
                bases = [
                    a
                    for a in argv
                    if a in ("-d", "--database")
                    or a.startswith(("--database=", "-dunit"))
                ]
                self.assertEqual(bases, ["-d"])
                self.assertEqual(argv[argv.index("-d") + 1], "demo_db")
                self.assertIn("8090", argv)


class TestModulesNonInstalles(Base):
    """`-u` ignore un module que la base n'a pas installé : ATTN pour
    chacun, refus avant l'arrêt quand aucun ne l'est, état inconnu quand
    la base ne se lit pas."""

    def sans(self, *noms):
        self.systeme.faits["modules"] = {
            nom: version for nom, version in FAITS["modules"].items() if nom not in noms
        }

    def test_un_module_non_installe_est_signale(self):
        self.sans("my_module_b")
        self.assertEqual(self.lancer(), um.CODE_OK, self.erreurs)
        self.assertIn(
            um.t("Not installed in {database}, ignored by -u: {names}").format(
                database="demo_db", names="my_module_b"
            ),
            self.sortie,
        )
        argv = self.systeme.vu["odoo"]["argv"]
        self.assertEqual(argv[argv.index("-u") + 1], "my_module_a,my_module_b")
        fin = um.t("Update finished: {modules}").format(modules="my_module_a")
        self.assertTrue(self.sortie.rstrip().endswith(fin), self.sortie)

    def test_aucun_installe_refuse_avant_l_arret(self):
        self.sans("my_module_a", "my_module_b")
        self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertIn("my_module_a, my_module_b", self.erreurs)
        self.assertIn("demo_db", self.erreurs)

    def test_aucun_installe_refuse_aussi_en_simulation(self):
        self.sans("my_module_a", "my_module_b")
        self.assertEqual(self.lancer("--dry-run"), um.CODE_REFUS)

    def verifier_to_upgrade(self, *options):
        """my_module_b à l'état `to upgrade`, my_module_a absent : `-u`
        met à jour le premier, la mise à jour n'est pas refusée."""
        self.sans("my_module_a", "my_module_b")
        self.systeme.faits["to_upgrade"] = ["my_module_b"]
        self.assertEqual(self.lancer(*options), um.CODE_OK, self.erreurs)
        self.assertIn(
            um.t("Not installed in {database}, ignored by -u: {names}").format(
                database="demo_db", names="my_module_a"
            ),
            self.sortie,
        )
        fin = um.t("Update finished: {modules}").format(modules="my_module_b")
        self.assertTrue(self.sortie.rstrip().endswith(fin), self.sortie)

    def test_un_module_to_upgrade_est_mis_a_jour(self):
        self.verifier_to_upgrade()

    def test_un_module_to_upgrade_est_mis_a_jour_sans_sauvegarde(self):
        self.verifier_to_upgrade("--no-backup")
        self.assertTrue(self.a_appele("modules"))

    def test_sans_sauvegarde_une_requete_en_lecture_seule(self):
        self.sans("my_module_b")
        self.assertEqual(self.lancer("--no-backup"), um.CODE_OK)
        self.assertTrue(self.a_appele("modules"))
        env = self.systeme.vu["requete"]["env"]
        self.assertIn("default_transaction_read_only=on", env["PGOPTIONS"])
        self.assertIn("my_module_b", self.sortie)

    def test_lecture_impossible_etat_inconnu_rien_retire(self):
        self.systeme.modules_erreur = "connexion refusee"
        self.assertEqual(self.lancer("--no-backup"), um.CODE_OK)
        self.assertIn("connexion refusee", self.sortie)
        argv = self.systeme.vu["odoo"]["argv"]
        self.assertEqual(argv[argv.index("-u") + 1], "my_module_a,my_module_b")

    def test_simulation_par_un_autre_compte_etat_inconnu(self):
        self.systeme.euid_valeur = 1000
        self.systeme.proprietes["User"] = "svc"
        self.assertEqual(self.lancer("--dry-run", "--no-backup"), um.CODE_OK)
        self.assertFalse(self.a_appele("modules"))
        self.assertIn(
            um.t(
                "Installed modules of {database} unknown ({reason}): -u"
                " ignores a module the database has not installed."
            ).format(database="demo_db", reason=um.t("requires sudo")),
            self.sortie,
        )

    def test_all_n_est_pas_examine(self):
        plan = um.Plan(modules=["all"])
        um._verifier_installes(None, plan)
        self.assertEqual(plan.non_installes, [])
        self.assertEqual(plan.installes_inconnus, "")


class TestModulesServerWide(Base):
    """Un module server-wide nommé par `-m` que la base n'a pas installé
    refuse, code 2, avant tout arrêt : Odoo le charge au démarrage, `-u`
    n'en ferait rien. Les noms de modules sont inventés."""

    PRECHARGEMENT = um.addons_path.PRECHARGEMENT

    def setUp(self):
        super().setUp()
        for nom in (self.PRECHARGEMENT, "file_exemple"):
            ecrire(os.path.join(self.wd, "custom", nom, "__manifest__.py"), "{}")

    def server_wide(self, valeur):
        with open(self.conf, "a") as f:
            f.write(f"server_wide_modules = {valeur}\n")

    def test_module_de_prechargement_refuse_avant_l_arret(self):
        code = self.lancer("--module", self.PRECHARGEMENT)
        self.assertEqual(code, um.CODE_REFUS, self.sortie)
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertFalse(self.a_appele("backup "))
        self.assertIn(self.PRECHARGEMENT, self.erreurs)
        self.assertIn("--restart-only", self.erreurs)

    def test_refus_aussi_en_simulation(self):
        code = self.lancer("--dry-run", "--module", self.PRECHARGEMENT)
        self.assertEqual(code, um.CODE_REFUS)

    def test_module_server_wide_non_installe_refuse(self):
        self.server_wide("base,web,file_exemple")
        code = self.lancer("--no-backup", "--module", "file_exemple")
        self.assertEqual(code, um.CODE_REFUS)
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertIn("file_exemple", self.erreurs)

    def test_module_server_wide_installe_passe(self):
        self.server_wide("base,web,file_exemple")
        self.systeme.faits["modules"] = dict(FAITS["modules"], file_exemple="18.0.1.0")
        code = self.lancer("--no-backup", "--module", "file_exemple")
        self.assertEqual(code, um.CODE_OK, self.erreurs)
        argv = self.systeme.vu["odoo"]["argv"]
        self.assertIn("file_exemple", argv[argv.index("-u") + 1])

    MODELE = (
        "{names}: server-wide module(s), loaded by Odoo at its start"
        " and not installed in {database}: -u does nothing for them."
        " Restart the service instead (--restart-only); nothing was"
        " stopped."
    )

    def load_de_l_unite(self, valeur):
        self.systeme.proprietes["ExecStart"] = self.systeme.proprietes[
            "ExecStart"
        ].replace(" -d demo_db", f" -d demo_db --load={valeur}")

    def test_load_de_l_unite_l_emporte_sur_la_configuration(self):
        self.server_wide("base,web")
        self.load_de_l_unite("base,web,file_exemple")
        code = self.lancer("--no-backup", "--module", "file_exemple")
        self.assertEqual(code, um.CODE_REFUS)
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertIn(
            um.t(self.MODELE).format(names="file_exemple", database="demo_db"),
            self.erreurs,
        )

    def test_load_de_l_unite_sans_le_module_de_la_configuration(self):
        """La configuration nomme le module server-wide, mais `--load` de
        l'unité l'emporte et ne le nomme pas : aucun refus server-wide,
        seul l'avertissement d'un module que la base n'a pas installé."""
        self.server_wide("base,web,file_exemple")
        self.load_de_l_unite("base,web")
        code = self.lancer("--no-backup", "--module", "file_exemple")
        self.assertEqual(code, um.CODE_OK, self.erreurs)
        self.assertNotIn("--restart-only", self.erreurs + self.sortie)
        self.assertIn(
            um.t("Not installed in {database}, ignored by -u: {names}").format(
                database="demo_db", names="file_exemple"
            ),
            self.sortie,
        )

    def test_base_et_web_ne_sont_jamais_refuses(self):
        ecrire(os.path.join(self.wd, "addons", "web", "__manifest__.py"), "{}")
        self.systeme.faits["modules"] = dict(FAITS["modules"], web="18.0.1.0")
        code = self.lancer("--no-backup", "--module", "web")
        self.assertEqual(code, um.CODE_OK, self.erreurs)

    def test_etat_illisible_ne_refuse_que_le_prechargement(self):
        self.systeme.modules_erreur = "connexion refusee"
        self.server_wide("base,web,file_exemple")
        code = self.lancer("--no-backup", "--module", "file_exemple")
        self.assertEqual(code, um.CODE_OK, self.erreurs)
        code = self.lancer("--no-backup", "--module", self.PRECHARGEMENT)
        self.assertEqual(code, um.CODE_REFUS)
        self.assertIn(self.PRECHARGEMENT, self.erreurs)

    def test_message_traduit(self):
        self.lancer("--module", self.PRECHARGEMENT)
        self.assertIn(
            um.t(self.MODELE).format(names=self.PRECHARGEMENT, database="demo_db"),
            self.erreurs,
        )


class TestGenesApresArret(Base):
    """Après l'arrêt : un Odoo sans `-d` qui vise la base, et les sessions
    qui restent dans pg_stat_activity."""

    SESSION = {
        "pid": 4343,
        "user": "odoo",
        "application": "odoo-4343",
        "client": None,
        "state": "idle",
    }

    def odoo_sans_base(self, db_name, db_user=""):
        dossier = os.path.join(self.tmp, "autre_instance")
        ecrire(
            os.path.join(dossier, "autre.conf"),
            f"[options]\ndb_name = {db_name}\ndb_user = {db_user}\n",
        )
        self.systeme.processus_liste = [
            (4343, ["python3", "./odoo-bin", "-c", "autre.conf"])
        ]
        self.systeme.dossiers_processus = {4343: dossier}

    def test_odoo_sans_d_sur_la_meme_base_refuse(self):
        self.odoo_sans_base("demo_db")
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertFalse(self.a_appele("backup "))
        self.assertFalse(self.a_appele("odoo "))
        self.assertIn("4343 python3 ./odoo-bin -c autre.conf", self.sortie)
        self.assertEqual(self.systeme.etat, "active")

    def test_odoo_sans_d_multi_bases_refuse(self):
        self.odoo_sans_base("")
        self.assertEqual(self.lancer(), um.CODE_ECHEC)

    def test_odoo_sans_d_d_une_autre_base_passe(self):
        self.odoo_sans_base("autre_db")
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)

    def roles(self, mon_role, son_role):
        with open(self.conf, "a") as f:
            f.write(f"db_user = {mon_role}\n")
        self.odoo_sans_base("", son_role)

    def test_multi_bases_d_un_autre_role_passe(self):
        self.roles("role_a", "role_b")
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)

    def test_multi_bases_du_meme_role_refuse(self):
        self.roles("role_a", "role_a")
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertIn("4343 python3 ./odoo-bin -c autre.conf", self.sortie)

    def test_odoo_d_un_autre_compte_n_est_pas_examine(self):
        self.odoo_sans_base("demo_db")
        self.systeme.uids_processus = {4343: os.getuid() + 1}
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)

    def test_odoo_de_root_est_examine(self):
        self.odoo_sans_base("demo_db")
        self.systeme.uids_processus = {4343: 0}
        self.assertEqual(self.lancer(), um.CODE_ECHEC)

    def test_run_sh_sans_d_dont_l_enfant_vise_une_autre_base_passe(self):
        dossier = os.path.join(self.tmp, "autre_checkout")
        ecrire(
            os.path.join(dossier, "config.conf"),
            "[options]\ndb_name = False\n",
        )
        self.systeme.processus_liste = [
            (4343, ["/bin/bash", os.path.join(dossier, "run.sh")]),
            (
                4344,
                ["/bin/bash", "./odoo_bin.sh", "-c", "./config.conf"]
                + ["-d", "autre_db"],
            ),
            (
                4345,
                ["python3", "./odoo18.0/odoo/odoo-bin", "-c", "./config.conf"]
                + ["-d", "autre_db"],
            ),
        ]
        self.systeme.dossiers_processus = dict.fromkeys((4343, 4344, 4345), dossier)
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)

    def test_sessions_restantes_refusent(self):
        self.systeme.sessions_lectures = [[self.SESSION]] * 30
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertFalse(self.a_appele("backup "))
        self.assertFalse(self.a_appele("odoo "))
        self.assertIn("pid 4343, odoo, odoo-4343, idle", self.sortie)
        self.assertIn("--force", self.sortie)
        self.assertEqual(self.systeme.etat, "active")
        # Relues chaque seconde jusqu'au délai, puis le refus.
        self.assertEqual(self.systeme.lectures_sessions, um.DELAI_SESSIONS + 1)
        self.assertLess(self.rang("sessions"), self.rang("systemctl start"))

    def test_sessions_qui_se_ferment_passent(self):
        self.systeme.sessions_lectures = [[self.SESSION], [self.SESSION]]
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)
        self.assertEqual(self.systeme.lectures_sessions, 3)

    def test_force_continue_malgre_les_sessions(self):
        self.systeme.sessions_lectures = [[self.SESSION]] * 30
        self.assertEqual(self.lancer("--force"), um.CODE_OK)
        self.assertIn(
            um.t("--force: going on despite the PostgreSQL sessions found."),
            self.sortie,
        )

    def test_lecture_impossible_en_attn(self):
        self.systeme.sessions_erreur = "permission refusee"
        self.assertEqual(self.lancer(), um.CODE_OK)
        self.assertIn("[ATTN]", self.sortie)
        self.assertIn("permission refusee", self.sortie)

    def test_lues_apres_l_arret_avant_la_sauvegarde(self):
        self.lancer()
        self.assertLess(self.rang("systemctl stop"), self.rang("sessions"))
        self.assertLess(self.rang("sessions"), self.rang("backup "))

    def test_simulation_annonce_le_controle(self):
        self.systeme.euid_valeur = 1000
        self.assertEqual(self.lancer("--dry-run"), um.CODE_OK)
        self.assertFalse(self.a_appele("sessions"))
        self.assertIn(um.t("refused without --force"), self.sortie)


class TestSecondeLectureDuJournal(Base):
    """Le journal relu après le préchauffage et la santé, depuis la même
    époque : une erreur y est un ATTN, jamais un échec."""

    def test_une_erreur_apres_les_controles_en_attn(self):
        self.systeme.journal_textes = ["", TRACE_KEYERROR]
        self.assertEqual(self.lancer("--warmup-deep"), um.CODE_OK)
        self.assertIn("[ATTN]", self.sortie)
        self.assertIn("KeyError: 'x'", self.sortie)
        premiere, seconde = self.systeme.epoques_journal
        self.assertEqual(premiere, seconde)
        self.assertEqual(premiere, self.systeme.horloge_au_demarrage - 10)
        dernier = max(i for i, a in enumerate(self.systeme.appels) if a == "journalctl")
        self.assertLess(self.rang("sante"), dernier)
        self.assertLess(self.rang("prechauffage"), dernier)
        self.assertIn(um.DELAI_JOURNALD, self.systeme.dormi)

    def test_le_logfile_relu_depuis_la_relance(self):
        logfile = os.path.join(self.tmp, "odoo.log")
        ecrire(logfile, LIGNE_ERREUR + "\n")
        with open(self.conf, "a") as f:
            f.write(f"logfile = {logfile}\n")
        self.systeme.odoo_logfile = logfile
        self.systeme.journal_textes = ["", ""]
        original = self.systeme.sante

        def sante(plan):
            with open(logfile, "a") as f:
                f.write(TRACE_VALUEERROR)
            return original(plan)

        self.systeme.sante = sante
        self.assertEqual(self.lancer(), um.CODE_OK)
        self.assertIn("ValueError: y", self.sortie)
        self.assertNotIn("Failed to load module", self.sortie)

    def test_rien_de_nouveau(self):
        self.assertEqual(self.lancer(), um.CODE_OK)
        self.assertIn(
            um.t("Still no ERROR or CRITICAL line since the start."),
            self.sortie,
        )
        self.assertEqual(len(self.systeme.epoques_journal), 2)

    def test_seconde_lecture_interrompue_en_attn(self):
        lectures = []
        original = self.systeme.journal

        def journal(unite, epoque, namespace=""):
            lectures.append(epoque)
            if len(lectures) == 2:
                raise KeyboardInterrupt()
            return original(unite, epoque, namespace)

        self.systeme.journal = journal
        self.assertEqual(self.lancer(), um.CODE_OK)
        self.assertEqual(len(lectures), 2)
        self.assertIn("[ATTN]", self.sortie)
        self.assertIn(
            um.t("Second read of the Odoo log not done: {error}").format(
                error="KeyboardInterrupt"
            ),
            self.sortie,
        )
        fin = um.t("Update finished: {modules}").format(
            modules="my_module_a,my_module_b"
        )
        self.assertTrue(self.sortie.rstrip().endswith(fin), self.sortie)

    def test_pas_de_seconde_lecture_sans_relance_verifiee(self):
        self.systeme.demarrage_code = 1
        self.lancer()
        self.assertFalse(self.a_appele("journalctl"))


def nom_journal(moment):
    return "update-demo_db-{}.log".format(moment.strftime("%Y%m%d-%H%M%S"))


class TestPurgeDesJournaux(Base):
    """Les journaux `update-<base>-<horodatage>.log` : les 10 plus récents
    gardés, les autres retirés au-delà de `--log-keep-days` jours."""

    # L'horloge de FauxSysteme lue comme le programme la lit, à l'heure
    # locale : le nom du journal de l'exécution en dépend.
    MAINTENANT = um.datetime.datetime.fromtimestamp(1800000000.0)

    def test_fonction_pure(self):
        jours = [
            self.MAINTENANT - um.datetime.timedelta(days=200 + n) for n in range(13)
        ]
        noms = [nom_journal(m) for m in jours]
        noms += [
            "update-demo_db_x-20260101-000000.log",
            "update-demo_db-20260101-000000.log.gz",
            "update-demo_db-2026-bad.log",
        ]
        retires = um.journaux_a_purger(noms, "demo_db", self.MAINTENANT, 180)
        self.assertEqual(retires, sorted(nom_journal(m) for m in jours[10:]))
        self.assertEqual(um.journaux_a_purger(noms, "demo_db", self.MAINTENANT, 0), [])

    def test_les_recents_restent_meme_au_dela_de_dix(self):
        noms = [
            nom_journal(self.MAINTENANT - um.datetime.timedelta(days=n))
            for n in range(20)
        ]
        self.assertEqual(um.journaux_a_purger(noms, "demo_db", self.MAINTENANT, 30), [])
        retires = um.journaux_a_purger(noms, "demo_db", self.MAINTENANT, 5)
        self.assertEqual(len(retires), 10)

    def poser(self, nombre):
        os.makedirs(self.journaux, exist_ok=True)
        chemins = []
        for n in range(nombre):
            moment = um.datetime.datetime(2026, 1, 1 + n, 12, 0, 0)
            chemins.append(ecrire(os.path.join(self.journaux, nom_journal(moment))))
        return chemins

    def test_apres_une_mise_a_jour(self):
        anciens = self.poser(13)
        autre = ecrire(
            os.path.join(self.journaux, "update-autre_db-20200101-000000.log")
        )
        lien = os.path.join(self.journaux, "update-demo_db-20200101-000000.log")
        os.symlink(autre, lien)
        self.assertEqual(self.lancer(), um.CODE_OK)
        restants = sorted(os.listdir(self.journaux))
        # 13 anciens + celui de l'exécution : les 10 plus récents restent.
        for chemin in anciens[:4]:
            self.assertNotIn(os.path.basename(chemin), restants)
        for chemin in anciens[4:]:
            self.assertIn(os.path.basename(chemin), restants)
        self.assertIn(os.path.basename(autre), restants)
        self.assertIn(os.path.basename(lien), restants)
        self.assertIn(nom_journal(self.MAINTENANT), restants)
        # Le message suit la langue de TODO : on le compose par t().
        self.assertIn(
            um.t(
                "{count} update log(s) of {database} older than {days}"
                " day(s) removed from {path}."
            )
            .split("{database}")[0]
            .format(count=4),
            self.sortie,
        )

    def test_apres_un_echec_aussi(self):
        self.poser(13)
        self.systeme.odoo_issue = um.Issue(1, False, False)
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertEqual(len(os.listdir(self.journaux)), 10)

    def test_zero_garde_tout(self):
        self.poser(13)
        self.assertEqual(self.lancer("--log-keep-days", "0"), um.CODE_OK)
        self.assertEqual(len(os.listdir(self.journaux)), 14)

    def test_simulation_ne_retire_rien(self):
        self.poser(13)
        self.systeme.euid_valeur = 1000
        self.assertEqual(self.lancer("--dry-run"), um.CODE_OK)
        self.assertEqual(len(os.listdir(self.journaux)), 13)
        self.assertIn("180", self.sortie)

    def test_valeur_negative_refusee(self):
        self.assertEqual(self.lancer_code("--log-keep-days", "-1"), 2)

    def lancer_code(self, *options):
        try:
            return self.lancer(*options)
        except SystemExit as err:
            return err.code


class TestDurees(Base):
    """La durée de chaque phase et le temps où le site est resté coupé."""

    def ligne(self, etiquette):
        for ligne in self.sortie.splitlines():
            if ligne.startswith("  " + um.t(etiquette)):
                return ligne
        return ""

    def test_lignes_apres_une_reussite(self):
        self.assertEqual(self.lancer("--warmup-deep"), um.CODE_OK)
        durees = self.ligne("Durations")
        for modele in (
            "stop {duration}",
            "backup {duration}",
            "update {duration}",
            "start {duration}",
            "first answer {duration}",
            "warm-up {duration}",
            "health check {duration}",
        ):
            debut = um.t(modele).split("{")[0]
            self.assertIn(debut, durees)
        self.assertIn(um.t("start {duration}").format(duration="10 s"), durees)
        self.assertIn("10 s", self.ligne("Site down"))
        fin = um.t("Update finished: {modules}").format(
            modules="my_module_a,my_module_b"
        )
        self.assertTrue(self.sortie.rstrip().endswith(fin), self.sortie)

    def test_reponse_500_le_site_reste_coupe(self):
        self.systeme.sonde = 500
        self.lancer()
        attendu = um.datetime.datetime.fromtimestamp(1800000000.0).strftime("%H:%M:%S")
        self.assertIn(attendu, self.ligne("Site down"))

    def test_relance_en_echec(self):
        self.systeme.demarrage_code = 1
        self.assertEqual(self.lancer(), um.CODE_ECHEC)
        self.assertTrue(self.ligne("Site down"))
        self.assertIn(um.t("update {duration}").split("{")[0], self.ligne("Durations"))

    def test_service_arrete_avant_pas_de_coupure(self):
        self.systeme.etat = "inactive"
        self.assertEqual(self.lancer(), um.CODE_OK)
        self.assertEqual(self.ligne("Site down"), "")
        self.assertTrue(self.ligne("Durations"))

    def test_duree_lisible(self):
        self.assertEqual(um.duree_lisible(0.4), "0 s")
        self.assertEqual(um.duree_lisible(45), "45 s")
        self.assertEqual(um.duree_lisible(185), "3 min 05 s")
        self.assertEqual(um.duree_lisible(3720), "1 h 02 min")

    def test_simulation_sans_durees(self):
        self.systeme.euid_valeur = 1000
        self.lancer("--dry-run")
        self.assertEqual(self.ligne("Durations"), "")


class BaseGeste(Base):
    """Les gestes sans `--module` : relance seule et liste des
    applications. Le checkout porte un odoo_bin.sh, que lance le shell."""

    def setUp(self):
        super().setUp()
        ecrire(os.path.join(self.wd, "odoo_bin.sh"), "#!/bin/bash\n")

    def lancer_geste(self, *options):
        argv = ["--log-dir", self.journaux]
        argv += ["--backup-dest", self.dest, "--state-dir", self.etat]
        argv += ["--service", "erplibre_demo"] + list(options)
        sortie, erreurs = io.StringIO(), io.StringIO()
        rapport = report.Rapport(flux=sortie, erreurs=erreurs, couleur=False)
        with (
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(erreurs),
        ):
            code = um.main(argv, self.systeme, rapport)
        self.sortie, self.erreurs = sortie.getvalue(), erreurs.getvalue()
        return code

    def refus_analyse(self, *argv):
        """Le code de sortie d'une analyse qui refuse, et stderr."""
        erreurs = io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            with self.assertRaises(SystemExit) as ctx:
                um.analyser(["--service", "erplibre_demo"] + list(argv))
        return ctx.exception.code, erreurs.getvalue()


class FauxModele:
    """Un modèle d'Odoo de théâtre : `search` sur des triplets `=`, `in`,
    `not in`, `filtered`, `ids`, `unlink`, `sudo`, `update_list`."""

    def __init__(self, env, nom, lignes=None):
        self.env, self.nom = env, nom
        self.lignes = env.tables[nom] if lignes is None else lignes

    def sudo(self):
        return self

    def __iter__(self):
        return iter(self.lignes)

    @property
    def ids(self):
        return [ligne.id for ligne in self.lignes]

    def search(self, domaine):
        def garde(ligne):
            for champ, operateur, valeur in domaine:
                present = getattr(ligne, champ)
                if operateur == "=" and present != valeur:
                    return False
                if operateur == "in" and present not in valeur:
                    return False
                if operateur == "not in" and present in valeur:
                    return False
            return True

        return FauxModele(self.env, self.nom, [l for l in self.lignes if garde(l)])

    def filtered(self, fonction):
        return FauxModele(self.env, self.nom, [l for l in self.lignes if fonction(l)])

    def unlink(self):
        partis = set(self.ids)
        self.env.tables[self.nom][:] = [
            l for l in self.env.tables[self.nom] if l.id not in partis
        ]

    def update_list(self):
        self.env.liste_mise_a_jour = True
        return [2, 1]


class FauxEnv:
    def __init__(self, modules, donnees):
        self.tables = {
            "ir.module.module": modules,
            "ir.model.data": donnees,
        }
        self.liste_mise_a_jour = False
        self.validations = 0
        self.cr = types.SimpleNamespace(commit=self._valider)

    def _valider(self):
        self.validations += 1

    def __getitem__(self, nom):
        return FauxModele(self, nom)


class TestScriptsDuShell(unittest.TestCase):
    """Les scripts donnés au shell d'Odoo, exécutés contre un env de
    théâtre ; `odoo.modules.module.get_module_path` répond depuis une
    liste de modules qui ont leur code."""

    def setUp(self):
        module = types.SimpleNamespace
        self.modules = [
            module(id=1, name="base", state="installed"),
            module(id=2, name="vieux_module_a", state="uninstalled"),
            module(id=3, name="vieux_module_b", state="uninstallable"),
            module(id=4, name="present_module", state="uninstalled"),
            module(id=5, name="perdu_module", state="installed"),
        ]
        self.donnees = [
            module(
                id=10 + m.id,
                module="base",
                model="ir.module.module",
                name="module_" + m.name,
                res_id=m.id,
            )
            for m in self.modules
        ]
        self.env = FauxEnv(self.modules, self.donnees)
        self.avec_code = {"base", "present_module"}

    def executer(self, source):
        def chemin(nom, downloaded=False, display_warning=True):
            self.assertFalse(display_warning)
            return f"/srv/exemple/addons/{nom}" if nom in self.avec_code else False

        faux = types.SimpleNamespace(get_module_path=chemin)
        paquet = types.SimpleNamespace(module=faux)
        sortie = io.StringIO()
        with (
            mock.patch.dict(
                sys.modules,
                {
                    "odoo": types.SimpleNamespace(modules=paquet),
                    "odoo.modules": paquet,
                    "odoo.modules.module": faux,
                },
            ),
            contextlib.redirect_stdout(sortie),
        ):
            exec(source, {"env": self.env})
        return service.lire_bilan(sortie.getvalue(), um.DEBUT_JSON, um.FIN_JSON)

    def test_liste(self):
        bilan = self.executer(um.SCRIPT_LISTE)
        self.assertTrue(self.env.liste_mise_a_jour)
        self.assertEqual(self.env.validations, 1)
        self.assertEqual(bilan["updated"], 2)
        self.assertEqual(bilan["added"], 1)
        self.assertEqual(bilan["missing"], ["vieux_module_a", "vieux_module_b"])
        self.assertEqual(bilan["installed_missing"], ["perdu_module"])

    def test_retrait_double_filtre(self):
        # Entre les deux passes, vieux_module_b est installé : il reste.
        self.modules[2].state = "installed"
        source = um.script_retrait(
            ["vieux_module_a", "vieux_module_b", "present_module"]
        )
        bilan = self.executer(source)
        self.assertEqual(bilan["removed"], ["vieux_module_a"])
        self.assertEqual(bilan["skipped"], ["present_module", "vieux_module_b"])
        noms = [m.name for m in self.modules]
        self.assertNotIn("vieux_module_a", noms)
        self.assertIn("vieux_module_b", noms)
        self.assertIn("present_module", noms)
        donnees = [d.name for d in self.donnees]
        self.assertNotIn("module_vieux_module_a", donnees)
        self.assertIn("module_vieux_module_b", donnees)
        self.assertEqual(self.env.validations, 1)

    def test_les_scripts_se_lisent_en_python_3_5(self):
        for source in (um.SCRIPT_LISTE, um.script_retrait(["a"])):
            ast.parse(source, feature_version=(3, 5))

    def test_script_retrait_filtre_seul_les_noms(self):
        # Chacun des deux filtres tient seul : `script_retrait` ici,
        # `_noms` dans le test suivant.
        source = um.script_retrait(["ok_mod", "x'); import os; ('"])
        self.assertTrue(source.startswith("NAMES = ['ok_mod']\n"), source)

    def test_noms_du_bilan_filtres_seuls(self):
        self.assertEqual(
            um._noms({"missing": ["bon", "x');", 3, "bon"]}, "missing"),
            ["bon"],
        )
        self.assertEqual(um._noms({"missing": "bon"}, "missing"), [])
        self.assertEqual(um._noms({}, "missing"), [])


class TestConfirmerReel(unittest.TestCase):
    """`Systeme.confirmer`, seul garde-fou du retrait sans `--yes` : oui
    sur o/oui/y/yes seulement, non sur tout le reste."""

    def reponse(self, effet):
        with mock.patch("builtins.input", side_effect=[effet]):
            return um.Systeme(interactif=True).confirmer("? ")

    def test_oui(self):
        for texte in ("o", "oui", "y", "yes", " YES ", "Oui\n"):
            with self.subTest(texte=texte):
                self.assertIs(self.reponse(texte), True)

    def test_non(self):
        for effet in ("", "n", "non", "nope", "yes please", "0"):
            with self.subTest(effet=effet):
                self.assertIs(self.reponse(effet), False)

    def test_fin_de_l_entree_et_ctrl_c(self):
        for erreur in (EOFError(), KeyboardInterrupt()):
            with self.subTest(erreur=type(erreur).__name__):
                self.assertIs(self.reponse(erreur), False)


class TestValidationDesGestes(BaseGeste):
    def test_combinaisons_refusees(self):
        for argv, attendu in (
            (
                [],
                um.t(
                    "--module is required, except with --restart-only,"
                    " --update-list or --check-activity."
                ),
            ),
            (["--restart-only", "--module", "base"], "--restart-only"),
            (["--update-list", "--module", "base"], "--update-list"),
            (["--remove-missing", "--module", "base"], "--remove-missing"),
            (["--restart-only", "--update-list"], "--restart-only"),
            (["--restart-only", "--i18n-overwrite"], "--i18n-overwrite"),
            (["--update-list", "--i18n-overwrite"], "--i18n-overwrite"),
            (["--module", "base", "--yes"], "--yes"),
            (["--update-list", "--yes"], "--yes"),
            (["--module", "base", "--warmup-login", "bot"], "--warmup-key"),
            (
                ["--module", "base", "--warmup-key-file", "/k"],
                "--warmup-login",
            ),
        ):
            with self.subTest(argv=argv):
                code, erreurs = self.refus_analyse(*argv)
                self.assertEqual(code, 2)
                self.assertIn(attendu, erreurs)

    def test_remove_missing_implique_update_list(self):
        args = um.analyser(["--service", "erplibre_demo", "--remove-missing", "--yes"])
        self.assertTrue(args.update_list)
        self.assertEqual(args.modules, [])


class TestTraductions(Base):
    def test_i18n_overwrite_en_dernier(self):
        self.assertEqual(self.lancer("--i18n-overwrite"), um.CODE_OK)
        argv = self.systeme.vu["odoo"]["argv"]
        self.assertEqual(argv[-1], "--i18n-overwrite")
        self.assertEqual(argv[-2], "--log-level=info")
        self.assertIn(
            um.t("overwritten by the .po files (--i18n-overwrite)"),
            self.sortie,
        )

    def test_sans_l_option_rien(self):
        self.lancer()
        self.assertNotIn("--i18n-overwrite", self.systeme.vu["odoo"]["argv"])

    def test_simulation_montre_l_option(self):
        self.systeme.euid_valeur = 1000
        self.assertEqual(self.lancer("--dry-run", "--i18n-overwrite"), um.CODE_OK)
        self.assertIn("--log-level=info --i18n-overwrite", self.sortie)


class TestRelanceSeule(BaseGeste):
    def test_arret_puis_relance_sans_mise_a_jour(self):
        self.assertEqual(self.lancer_geste("--restart-only"), um.CODE_OK, self.erreurs)
        self.assertLess(self.rang("systemctl stop"), self.rang("systemctl start"))
        self.assertLess(self.rang("systemctl start"), self.rang("sonde "))
        for absent in ("backup ", "odoo ", "sessions", "modules", "shell "):
            with self.subTest(absent=absent):
                self.assertFalse(self.a_appele(absent))
        self.assertEqual(self.systeme.etat, "active")
        self.assertTrue(self.a_appele("sante "))
        self.assertTrue(self.sortie.rstrip().endswith(um.t("Restart finished.")))
        self.assertIn(um.t("restart only: no -u, no backup"), self.sortie)
        # L'attente d'un site calme, l'arrêt, puis les quatre étapes de
        # la relance : rien de plus.
        self.assertIn("▶ [6/6]", self.sortie)
        self.assertNotIn("▶ [7/", self.sortie)
        # Aucun journal de mise à jour : rien n'est écrit, rien n'est purgé.
        self.assertFalse(os.path.exists(self.journaux))

    def test_un_odoo_hors_du_service_refuse_puis_relance(self):
        self.systeme.port_apres_arret = True
        self.assertEqual(self.lancer_geste("--restart-only"), um.CODE_ECHEC)
        self.assertEqual(self.systeme.etat, "active")
        self.assertTrue(self.sortie.rstrip().endswith(um.t("Restart failed.")))

    def test_service_arrete_avant_est_demarre(self):
        self.systeme.etat = "inactive"
        self.assertEqual(self.lancer_geste("--restart-only"), um.CODE_OK)
        self.assertEqual(self.systeme.etat, "active")
        self.assertTrue(self.a_appele("systemctl start"))

    def test_avec_prechauffage(self):
        self.assertEqual(
            self.lancer_geste("--restart-only", "--warmup-deep"), um.CODE_OK
        )
        self.assertLess(self.rang("prechauffage "), self.rang("sante "))
        self.assertIn("▶ [7/7]", self.sortie)
        self.assertNotIn("▶ [8/", self.sortie)

    def test_simulation(self):
        self.systeme.euid_valeur = 1000
        self.assertEqual(self.lancer_geste("--restart-only", "--dry-run"), um.CODE_OK)
        self.assertIn("systemctl stop -- erplibre_demo.service", self.sortie)
        self.assertNotIn(" -u ", self.sortie)
        self.assertNotIn("pg_dump", self.sortie)
        self.assertFalse(self.a_appele("systemctl stop"))
        # La relance seule démarre aussi une unité arrêtée avant : la
        # simulation le dit, comme `executer` le fait.
        self.assertIn(
            "systemctl start -- erplibre_demo.service  # "
            + um.t("also when it was stopped, once the stop checks pass"),
            self.sortie,
        )
        self.assertNotIn(um.t("only if it was active"), self.sortie)

    def test_simulation_d_une_mise_a_jour_au_seul_actif(self):
        self.systeme.euid_valeur = 1000
        self.assertEqual(
            self.lancer_geste("--module", "my_module_a", "--dry-run"),
            um.CODE_OK,
        )
        self.assertIn(
            "systemctl start -- erplibre_demo.service  # "
            + um.t("only if it was active"),
            self.sortie,
        )
        self.assertNotIn(
            um.t("also when it was stopped, once the stop checks pass"),
            self.sortie,
        )


class TestListeDesApplications(BaseGeste):
    def reponses(self, *bilans):
        self.systeme.reponses_shell = [
            (0, bilan_shell(b), "journal d'Odoo\n") for b in bilans
        ]

    def test_liste_odoo_en_marche_sous_le_verrou(self):
        self.reponses(
            {
                "updated": 3,
                "added": 1,
                "missing": ["vieux_module_a", "vieux_module_b"],
                "installed_missing": [],
            }
        )
        self.assertEqual(self.lancer_geste("--update-list"), um.CODE_OK, self.erreurs)
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertFalse(self.a_appele("backup "))
        (shell,) = self.systeme.shells
        self.assertEqual(shell["cwd"], self.wd)
        argv = shell["argv"]
        fin = argv[argv.index("./odoo_bin.sh") :]
        self.assertEqual(fin[:2], ["./odoo_bin.sh", "shell"])
        self.assertEqual(argv[argv.index("-d") + 1], "demo_db")
        self.assertEqual(argv.count("-d"), 1)
        self.assertIn("update_list()", shell["source"])
        self.assertIn("env.cr.commit()", shell["source"])
        self.assertEqual(self.systeme.verrou_pendant_shell, [True])
        self.assertIn(
            um.t("Apps list updated: {updated} updated, {added} added.").format(
                updated=3, added=1
            ),
            self.sortie,
        )
        self.assertIn("vieux_module_a, vieux_module_b", self.sortie)
        self.assertIn(
            um.t("--remove-missing removes them from the apps list."),
            self.sortie,
        )
        self.assertTrue(
            self.sortie.rstrip().endswith(um.t("Apps list update finished."))
        )
        # La sortie du shell va au journal de la mise à jour.
        (nom,) = os.listdir(self.journaux)
        with open(os.path.join(self.journaux, nom)) as f:
            self.assertIn("journal d'Odoo", f.read())

    def test_addons_path_de_l_unite_garde(self):
        self.systeme.proprietes["ExecStart"] = (
            "{ path=/bin/bash ; argv[]=/bin/bash "
            + os.path.join(self.wd, "run.sh")
            + " --addons-path=/srv/exemple/addons -d demo_db ;"
            " ignore_errors=no ; pid=0 }"
        )
        self.lancer_geste("--update-list")
        (shell,) = self.systeme.shells
        self.assertIn("--addons-path=/srv/exemple/addons", shell["argv"])

    def test_installes_sans_code_jamais_retires(self):
        self.reponses({"missing": [], "installed_missing": ["perdu_module"]})
        self.assertEqual(self.lancer_geste("--remove-missing", "--yes"), um.CODE_OK)
        self.assertEqual(len(self.systeme.shells), 1)
        self.assertIn("perdu_module", self.sortie)
        self.assertIn("[ATTN]", self.sortie)
        self.assertFalse(self.a_appele("backup "))

    def test_retrait_avec_yes_apres_la_sauvegarde(self):
        self.reponses(
            {"missing": ["vieux_module_a", "vieux_module_b"]},
            {
                "removed": ["vieux_module_a"],
                "skipped": ["vieux_module_b"],
            },
        )
        self.assertEqual(
            self.lancer_geste("--remove-missing", "--yes"),
            um.CODE_OK,
            self.sortie + self.erreurs,
        )
        _premier, second = self.systeme.shells
        appels = self.systeme.appels
        rangs_shell = [i for i, a in enumerate(appels) if a.startswith("shell ")]
        self.assertLess(rangs_shell[0], self.rang("backup "))
        self.assertLess(self.rang("backup "), rangs_shell[1])
        self.assertTrue(
            second["source"].startswith(
                "NAMES = ['vieux_module_a', 'vieux_module_b']\n"
            )
        )
        for morceau in (
            "('state', 'in', ['uninstalled', 'uninstallable'])",
            "get_module_path",
            "ir.model.data",
            "unlink()",
            "env.cr.commit()",
        ):
            self.assertIn(morceau, second["source"])
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertEqual(self.systeme.questions, [])
        self.assertIn(
            um.t("{count} module(s) removed from the apps list: {names}").format(
                count=1, names="vieux_module_a"
            ),
            self.sortie,
        )
        self.assertIn("vieux_module_b", self.sortie)
        self.assertEqual(len(self.fichiers_de_sauvegarde()), 2)
        # Liste, sauvegarde, retrait : trois étapes annoncées.
        self.assertIn("▶ [3/3]", self.sortie)

    def test_sans_terminal_ni_yes_rien_n_est_retire(self):
        self.reponses({"missing": ["vieux_module_a"]})
        self.assertEqual(self.lancer_geste("--remove-missing"), um.CODE_ECHEC)
        self.assertEqual(len(self.systeme.shells), 1)
        self.assertFalse(self.a_appele("backup "))
        self.assertTrue(self.sortie.rstrip().endswith(um.t("Apps list update failed.")))

    def test_question_au_terminal(self):
        for oui, shells in ((True, 2), (False, 1)):
            with self.subTest(oui=oui):
                self.systeme.shells = []
                self.systeme.appels = []
                self.systeme.questions = []
                self.systeme.interactif = True
                self.systeme.reponses_oui = [oui]
                self.reponses({"missing": ["vieux_module_a"]})
                self.assertEqual(
                    self.lancer_geste("--remove-missing", "--no-backup"),
                    um.CODE_OK,
                )
                self.assertEqual(len(self.systeme.shells), shells)
                (question,) = self.systeme.questions
                self.assertIn("demo_db", question)
                self.assertFalse(self.a_appele("backup "))

    def test_noms_invalides_jamais_inseres(self):
        self.reponses(
            {"missing": ["bon_module", "x'); import os; ('"]},
            {"removed": ["bon_module"]},
        )
        self.lancer_geste("--remove-missing", "--yes", "--no-backup")
        _premier, second = self.systeme.shells
        self.assertTrue(second["source"].startswith("NAMES = ['bon_module']\n"))

    def test_rien_a_retirer_pas_de_second_shell(self):
        self.reponses({"missing": []})
        self.assertEqual(self.lancer_geste("--remove-missing", "--yes"), um.CODE_OK)
        self.assertEqual(len(self.systeme.shells), 1)
        self.assertFalse(self.a_appele("backup "))

    def test_sauvegarde_en_echec_rien_n_est_retire(self):
        self.reponses({"missing": ["vieux_module_a"]})
        self.systeme.dump_issue = (1, "pg_dump: erreur", False)
        self.assertEqual(self.lancer_geste("--remove-missing", "--yes"), um.CODE_ECHEC)
        self.assertEqual(len(self.systeme.shells), 1)
        self.assertIn(um.t("Backup failed: nothing was removed."), self.sortie)

    def test_shell_hors_delai_ou_sans_bilan(self):
        for reponse, attendu in (
            ((124, "", "timeout"), "--update-list"),
            ((1, "Traceback\nValueError: x\n", ""), "ValueError: x"),
        ):
            with self.subTest(code=reponse[0]):
                self.systeme.reponses_shell = [reponse]
                self.assertEqual(self.lancer_geste("--update-list"), um.CODE_ECHEC)
                self.assertIn("[FAIL]", self.sortie)
                self.assertIn(attendu, self.sortie)

    def test_ctrl_c_rend_130(self):
        self.systeme.lever["shell"] = KeyboardInterrupt()
        self.assertEqual(self.lancer_geste("--update-list"), um.CODE_INTERROMPU)
        self.assertTrue(self.systeme._verrou_libre())

    def test_sigterm_rend_130_signaux_armes_avant_le_shell(self):
        for options in (("--update-list",), ("--remove-missing", "--yes")):
            with self.subTest(options=options):
                self.systeme.shells = []
                self.systeme.signaux_armes = []
                self.systeme.lever["shell"] = um.Interruption(15)
                self.assertEqual(self.lancer_geste(*options), um.CODE_INTERROMPU)
                self.assertEqual(self.systeme.signaux_armes, [0])
                self.assertEqual(len(self.systeme.shells), 1)
                self.assertTrue(self.systeme._verrou_libre())
                self.assertIn("[FAIL]", self.sortie)
                self.assertIn(
                    um.t(
                        "Interrupted: run --update-list again to see what was changed."
                    ),
                    self.sortie,
                )
                self.assertFalse(self.a_appele("backup "))

    def test_odoo_bin_absent_refuse(self):
        os.unlink(os.path.join(self.wd, "odoo_bin.sh"))
        self.assertEqual(self.lancer_geste("--update-list"), um.CODE_REFUS)
        self.assertIn("odoo_bin.sh", self.erreurs)
        self.assertEqual(self.systeme.shells, [])

    def test_execstart_sans_lanceur_refuse(self):
        self.systeme.proprietes["ExecStart"] = (
            "{ path=/usr/bin/python3 ; argv[]=/usr/bin/python3"
            " /srv/exemple/serveur.py ; ignore_errors=no ; pid=0 }"
        )
        self.assertEqual(
            self.lancer_geste(
                "--update-list", "--odoo-conf", self.conf, "--db", "demo_db"
            ),
            um.CODE_REFUS,
        )
        self.assertIn("ExecStart", self.erreurs)

    def test_verrou_pris_rend_75(self):
        tenu = lock.Verrou("erplibre-db-demo_db", self.verrous)
        tenu.acquerir()
        self.addCleanup(tenu.relacher)
        self.assertEqual(self.lancer_geste("--update-list"), um.CODE_VERROU)
        self.assertEqual(self.systeme.shells, [])

    def test_simulation_sans_shell(self):
        self.systeme.euid_valeur = 1000
        self.assertEqual(self.lancer_geste("--remove-missing", "--dry-run"), um.CODE_OK)
        self.assertEqual(self.systeme.shells, [])
        self.assertIn("./odoo_bin.sh shell", self.sortie)
        self.assertIn("update_list()", self.sortie)
        self.assertIn("pg_dump", self.sortie)
        self.assertIn(
            um.t("second pass: state and code read again, then removal"),
            self.sortie,
        )
        self.assertIn(
            um.t(
                "the modules to remove are listed by the first pass, before"
                " the question: the simulation runs no shell and cannot"
                " name them"
            ),
            self.sortie,
        )
        self.assertFalse(os.path.exists(self.journaux))


class TestTableauDesVersions(Base):
    APRES = {
        "base": "18.0.1.3",
        "my_module_a": "18.0.1.1",
        "my_module_b": "18.0.1.0",
        "my_module_c": "18.0.1.0",
    }

    def test_avant_et_apres(self):
        self.systeme.modules_apres = self.APRES
        self.assertEqual(self.lancer(), um.CODE_OK, self.erreurs)
        resume = um.t(
            "{updated} updated, {new} new, {removed} no longer installed,"
            " {unchanged} unchanged"
        ).format(updated=1, new=1, removed=0, unchanged=2)
        self.assertIn(resume, self.sortie)
        self.assertRegex(self.sortie, r"my_module_a +18\.0\.1\.0 → 18\.0\.1\.1")
        self.assertRegex(self.sortie, r"my_module_c +— → 18\.0\.1\.0")
        self.assertNotRegex(self.sortie, r"my_module_b +18")
        fin = um.t("Update finished: {modules}").format(
            modules="my_module_a,my_module_b"
        )
        self.assertTrue(self.sortie.rstrip().endswith(fin))

    def test_seconde_lecture_apres_la_relance(self):
        self.lancer()
        rangs = [i for i, a in enumerate(self.systeme.appels) if a == "modules"]
        self.assertTrue(rangs)
        self.assertGreater(rangs[-1], self.rang("sante "))

    def test_all_sans_sauvegarde_lit_avant_le_u(self):
        self.systeme.modules_apres = self.APRES
        argv = ["--module", "all", "--no-backup", "--log-dir", self.journaux]
        argv += ["--service", "erplibre_demo"]
        sortie = io.StringIO()
        rapport = report.Rapport(flux=sortie, couleur=False)
        with contextlib.redirect_stdout(sortie):
            self.assertEqual(um.main(argv, self.systeme, rapport), um.CODE_OK)
        rangs = [i for i, a in enumerate(self.systeme.appels) if a == "modules"]
        self.assertLess(self.rang("systemctl stop"), rangs[0])
        self.assertLess(rangs[0], self.rang("odoo "))
        self.assertIn("my_module_c", sortie.getvalue())

    def test_lecture_impossible_en_attn(self):
        self.systeme.modules_erreur = "connexion refusee"
        self.assertEqual(self.lancer(), um.CODE_OK)
        self.assertIn(
            um.t("Module versions after the update not read: {error}").format(
                error="connexion refusee"
            ),
            self.sortie,
        )

    def test_rien_apres_un_echec(self):
        self.systeme.odoo_issue = um.Issue(1, False, False)
        self.lancer()
        self.assertNotIn(um.t("Versions"), self.sortie)

    def test_tableau_borne(self):
        nombre = um.LIGNES_VERSIONS + 7
        apres = dict(self.systeme.faits["modules"])
        for i in range(nombre):
            apres[f"module_exemple_{i:03d}"] = "18.0.1.0"
        self.systeme.modules_apres = apres
        self.assertEqual(self.lancer(), um.CODE_OK, self.erreurs)
        details = re.findall(
            r"^ *module_exemple_\d{3} +— → 18\.0\.1\.0$",
            self.sortie,
            re.MULTILINE,
        )
        self.assertEqual(len(details), um.LIGNES_VERSIONS)
        self.assertIn(um.t("… and {count} more").format(count=7), self.sortie)

    def test_difference_pure(self):
        mis, nouveaux, partis, inchanges = um.difference_versions(
            {"a": "1", "b": "1", "c": None, "d": "1"},
            {"a": "2", "b": "1", "c": "1", "e": "1"},
        )
        self.assertEqual(mis, [("a", "1", "2"), ("c", None, "1")])
        self.assertEqual(nouveaux, [("e", "1")])
        self.assertEqual(partis, [("d", "1")])
        self.assertEqual(inchanges, 1)
        self.assertEqual(
            um.lignes_versions({"a": "1", "d": "1"}, {"a": "2", "ee": "1"}),
            ["a   1 → 2", "ee  — → 1", "d   1 → —"],
        )

    def test_versions_de_to_upgrade(self):
        self.assertEqual(
            um.versions_de({"modules": {"a": "1"}, "to_upgrade": ["b"]}),
            {"a": "1", "b": None},
        )


class TestPrechauffageDesVues(Base):
    def cle(self, mode=0o600, texte="cle-inventee-7c1d\n"):
        chemin = ecrire(os.path.join(self.tmp, "cle"), texte)
        os.chmod(chemin, mode)
        return chemin

    def test_login_et_cle_passes_au_prechauffage(self):
        chemin = self.cle()
        self.assertEqual(
            self.lancer(
                "--warmup-deep",
                "--warmup-login",
                "bot-exemple",
                "--warmup-key-file",
                chemin,
            ),
            um.CODE_OK,
            self.erreurs,
        )
        self.assertEqual(
            self.systeme.vu["prechauffage"],
            ("bot-exemple", "cle-inventee-7c1d"),
        )
        self.assertNotIn("cle-inventee-7c1d", self.sortie + self.erreurs)
        self.assertIn("bot-exemple", self.sortie)

    def test_cle_illisible_refuse_avant_l_arret(self):
        chemin = os.path.join(self.tmp, "absente")
        options = ("--warmup-deep", "--warmup-login", "bot-exemple")
        self.assertEqual(
            self.lancer(*options, "--warmup-key-file", chemin), um.CODE_REFUS
        )
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertIn(chemin, self.erreurs)

    def test_cle_illisible_en_simulation_attn(self):
        self.systeme.euid_valeur = 1000
        chemin = os.path.join(self.tmp, "absente")
        self.assertEqual(
            self.lancer(
                "--dry-run",
                "--warmup-deep",
                "--warmup-login",
                "bot-exemple",
                "--warmup-key-file",
                chemin,
            ),
            um.CODE_OK,
        )
        self.assertIn("[ATTN]", self.sortie)
        self.assertIn(
            um.t("read-only views as {login}").format(login="bot-exemple"),
            self.sortie,
        )

    def test_cle_lisible_par_d_autres_comptes_attn(self):
        chemin = self.cle(mode=0o644)
        self.lancer(
            "--warmup-deep",
            "--warmup-login",
            "bot-exemple",
            "--warmup-key-file",
            chemin,
        )
        self.assertIn(
            um.t("{path} is readable by other accounts: chmod 600 it.").format(
                path=chemin
            ),
            self.sortie,
        )

    def lancer_avec_cle(self):
        return self.lancer(
            "--warmup-deep",
            "--warmup-login",
            "bot-exemple",
            "--warmup-key-file",
            self.cle(),
        )

    def test_ecoute_hors_de_l_unite_cle_retenue(self):
        # Un autre compte tient le port, ou rien de lisible : la clé ne
        # part pas, le préchauffage reste anonyme.
        attn = um.t(
            "{host}:{port} is not shown as held by root or the account of"
            " {unit}: the API key is not sent, the views are not warmed up."
        ).format(host="127.0.0.1", port=10000, unit="erplibre_demo.service")
        for nom, uids, erreur in (
            ("autre compte", {os.getuid(), os.getuid() + 1}, None),
            ("rien de lisible", set(), None),
            ("lecture en erreur", None, OSError("illisible")),
        ):
            with self.subTest(nom):
                self.systeme.uids_ecoute = uids
                if erreur is not None:
                    self.systeme.lever["ecoute"] = erreur
                self.assertEqual(self.lancer_avec_cle(), um.CODE_OK)
                self.systeme.lever.pop("ecoute", None)
                self.assertEqual(self.systeme.vu["prechauffage"], ("bot-exemple", None))
                self.assertIn(attn, self.sortie)
                self.assertLess(self.rang("ecoute "), self.rang("prechauffage "))

    def test_ecoute_de_root_ou_de_l_unite_cle_passee(self):
        for uids in ({0}, {0, os.getuid()}):
            with self.subTest(uids=uids):
                self.systeme.uids_ecoute = uids
                self.assertEqual(self.lancer_avec_cle(), um.CODE_OK)
                self.assertEqual(
                    self.systeme.vu["prechauffage"],
                    ("bot-exemple", "cle-inventee-7c1d"),
                )

    def test_sans_cle_l_ecoute_n_est_pas_lue(self):
        self.assertEqual(self.lancer("--warmup-deep"), um.CODE_OK)
        self.assertFalse(self.a_appele("ecoute "))

    def test_sans_warmup_deep_la_cle_n_est_pas_lue(self):
        chemin = os.path.join(self.tmp, "absente")
        self.assertEqual(
            self.lancer("--warmup-login", "bot-exemple", "--warmup-key-file", chemin),
            um.CODE_OK,
        )
        self.assertNotIn("prechauffage", self.systeme.vu)

    def test_adresse_hors_boucle_locale_vues_ecartees(self):
        with open(self.conf, "a") as f:
            f.write("http_interface = 198.51.100.7\n")
        chemin = self.cle()
        self.assertEqual(
            self.lancer(
                "--warmup-deep",
                "--warmup-login",
                "bot-exemple",
                "--warmup-key-file",
                chemin,
            ),
            um.CODE_OK,
        )
        self.assertEqual(self.systeme.vu["prechauffage"], ("bot-exemple", None))
        self.assertIn("198.51.100.7", self.sortie)

    def test_systeme_reel_transmet_login_et_cle(self):
        plan = um.Plan(base="demo_db", warmup_login="bot", cle_warmup="k")
        with mock.patch.object(
            um.warmup_http, "prechauffer_profond", return_value="bilan"
        ) as profond:
            self.assertEqual(um.Systeme().prechauffer(plan), "bilan")
        self.assertEqual(
            profond.call_args.kwargs,
            {"login": "bot", "cle": "k", "workers": 0, "repeat": 1},
        )
        plan.cle_warmup = None
        with mock.patch.object(
            um.warmup_http, "prechauffer_profond", return_value="bilan"
        ) as profond:
            um.Systeme().prechauffer(plan)
        self.assertEqual(
            profond.call_args.kwargs,
            {"login": None, "cle": None, "workers": 0, "repeat": 1},
        )

    def test_les_voies_suivent_les_workers(self):
        """0, 2 et 8 workers : 1, 2 et 4 voies ; les workers viennent de
        l'ExecStart de l'unité, puis de sa configuration."""
        for workers, voies in ((0, 1), (2, 2), (8, 4)):
            plan = um.Plan(base="demo_db", workers=workers)
            with mock.patch.object(
                um.warmup_http, "prechauffer_profond", return_value="bilan"
            ) as profond:
                um.Systeme().prechauffer(plan)
            with self.subTest(workers=workers):
                self.assertEqual(profond.call_args.kwargs["repeat"], voies)
                self.assertEqual(profond.call_args.kwargs["workers"], workers)
        plan = um.Plan(execstart=["odoo-bin", "--workers=6"])
        um._detecter_adresse(plan, {"workers": "2"})
        self.assertEqual(plan.workers, 6)
        plan = um.Plan(execstart=["odoo-bin"])
        um._detecter_adresse(plan, {"workers": "2"})
        self.assertEqual(plan.workers, 2)


class TestProfilDuPrechauffage(Base):
    """`warmup.login` et `warmup.api_key_file` du profil servent à
    `--warmup-login` et `--warmup-key-file` (alias) ; une clé rangée dans
    KeePass n'est pas lisible ici, et son login est écarté avec elle."""

    def setUp(self):
        super().setUp()
        self.profils = os.path.join(self.tmp, "production")
        os.makedirs(self.profils)
        rustine = mock.patch.object(profil, "RACINE_PROFILS", self.profils)
        rustine.start()
        self.addCleanup(rustine.stop)

    def profil(self, warmup):
        doc = {"version": 1, "service": "erplibre_demo.service"}
        doc["warmup"] = warmup
        chemin = os.path.join(self.profils, "erplibre_demo.service.json")
        ecrire(chemin, json.dumps(doc))
        os.chmod(chemin, 0o644)

    def analyser(self, *options):
        argv = ["--module", "base", "--service", "erplibre_demo"]
        return um.analyser(argv + list(options))

    def test_chemin_du_profil(self):
        self.profil({"login": "bot-exemple", "api_key_file": "/srv/cle"})
        args = self.analyser()
        self.assertEqual(args.warmup_login, "bot-exemple")
        self.assertEqual(args.warmup_key_file, "/srv/cle")
        self.assertEqual(args.profil.origine("warmup_key_file"), "profil")

    def test_reference_keepass_ecartee_avec_son_login(self):
        self.profil({"login": "bot-exemple", "api_key_file": {"kdbx": "ERPLibre/x"}})
        args = self.analyser()
        self.assertIsNone(args.warmup_login)
        self.assertIsNone(args.warmup_key_file)
        args = self.analyser("--warmup-key-file", "/run/cle")
        self.assertEqual(args.warmup_login, "bot-exemple")

    def test_credential_de_l_unite(self):
        dossier = os.path.join(self.tmp, "creds")
        cle = ecrire(os.path.join(dossier, "warmup.api_key"), "k\n")
        self.profil({"login": "bot-exemple", "api_key_file": {"kdbx": "x/y"}})
        with mock.patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": dossier}):
            args = self.analyser()
        self.assertEqual(args.warmup_key_file, cle)
        self.assertEqual(args.warmup_login, "bot-exemple")
        self.assertEqual(args.profil.origine("warmup_key_file"), "systemd")

    def test_credential_lisible_sans_attn(self):
        # Le dossier du credential est tenu par systemd : son mode ne fait
        # pas d'ATTN, le même fichier passé par la ligne de commande oui.
        dossier = os.path.join(self.tmp, "creds")
        cle = ecrire(os.path.join(dossier, "warmup.api_key"), "k\n")
        os.chmod(cle, 0o644)
        self.profil({"login": "bot-exemple", "api_key_file": {"kdbx": "x/y"}})
        attn = um.t("{path} is readable by other accounts: chmod 600 it.").format(
            path=cle
        )
        with mock.patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": dossier}):
            self.assertEqual(
                self.lancer("--warmup-deep"),
                um.CODE_OK,
                self.sortie + self.erreurs,
            )
        self.assertEqual(self.systeme.vu["prechauffage"], ("bot-exemple", "k"))
        self.assertNotIn(attn, self.sortie)
        self.lancer("--warmup-deep", "--warmup-key-file", cle)
        self.assertEqual(self.systeme.vu["prechauffage"], ("bot-exemple", "k"))
        self.assertIn(attn, self.sortie)

    def test_gestes_jamais_lus_du_profil(self):
        doc = {
            "version": 1,
            "service": "erplibre_demo.service",
            "update_module": {
                "restart_only": True,
                "update_list": True,
                "remove_missing": True,
                "yes": True,
                "i18n_overwrite": True,
            },
        }
        chemin = os.path.join(self.profils, "erplibre_demo.service.json")
        ecrire(chemin, json.dumps(doc))
        os.chmod(chemin, 0o644)
        args = self.analyser()
        for dest in (
            "restart_only",
            "update_list",
            "remove_missing",
            "yes",
            "i18n_overwrite",
        ):
            with self.subTest(dest=dest):
                self.assertFalse(getattr(args, dest))
        self.assertEqual(
            sorted(e.dest for e in args.profil.ecartees),
            sorted(
                [
                    "restart_only",
                    "update_list",
                    "remove_missing",
                    "yes",
                    "i18n_overwrite",
                ]
            ),
        )


if __name__ == "__main__":
    unittest.main()
