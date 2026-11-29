#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Hygiène de l'hôte de TODO › Execute › Security : rkhunter, AIDE, ClamAV.

Aucun des trois outils n'est lancé : les commandes se vérifient en listes
d'arguments, et le menu est simulé par un lanceur qui écrit le rapport là
où l'outil l'aurait écrit. Journaux, sorties et chemins ci-dessous sont
inventés, dans le format des outils.
"""

import io
import json
import os
import shutil
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from script.todo import security_hygiene as hy
from script.todo import security_tools, todo_i18n

_LANGUE = {}


def setUpModule():
    # Les libellés se vérifient en anglais, quelle que soit la langue du
    # poste ; set_lang écrirait env_var.sh, d'où la variable du module.
    _LANGUE["avant"] = todo_i18n._current_lang
    todo_i18n._current_lang = "en"


def tearDownModule():
    todo_i18n._current_lang = _LANGUE["avant"]


JOURNAL_RKHUNTER = """[10:00:01] Running Rootkit Hunter version 1.4.6
[10:00:02] Info: Starting test name 'filesystem'
[10:00:03]   /usr/bin/outil-hygiene-fictif                            [ Warning ]
[10:00:03] Warning: The file properties have changed:
[10:00:03]          File: /usr/bin/outil-hygiene-fictif
[10:00:03]          Current hash: 0000
[10:00:03]          Stored hash : 1111
[10:00:04] Info: Found file '/usr/bin/commande-hygiene-fictive'
[10:00:05] Warning: Hidden file found: /etc/.fichier-fictif
[10:00:09] System checks summary
[10:00:09] =====================
[10:00:09] File properties checks...
[10:00:09] Files checked: 140
[10:00:09] Suspect files: 1
[10:00:09] Rootkit checks...
[10:00:09] Rootkits checked : 480
[10:00:09] Possible rootkits: 0
"""

JOURNAL_RKHUNTER_ROOTKIT = """[10:00:03] Warning: Fictif rootkit found
[10:00:09] Suspect files: 0
[10:00:09] Possible rootkits: 1
"""

JOURNAL_RKHUNTER_PROPRE = """[10:00:09] Files checked: 140
[10:00:09] Suspect files: 0
[10:00:09] Possible rootkits: 0
"""

SORTIE_AIDE = """Start timestamp: 2026-01-02 03:04:05 +0000 (AIDE 0.18.3)
AIDE found differences between database and filesystem!!

Summary:
  Total number of entries:\t4500
  Added entries:\t\t1
  Removed entries:\t\t0
  Changed entries:\t\t1

---------------------------------------------------
Added entries:
---------------------------------------------------

f++++++++++++++++: /etc/fichier-ajoute-fictif

---------------------------------------------------
Changed entries:
---------------------------------------------------

f   ...    .C... : /usr/bin/outil-hygiene-fictif

---------------------------------------------------
Detailed information about changes:
---------------------------------------------------

File: /usr/bin/outil-hygiene-fictif
  SHA256    : AAAA                             | BBBB
"""

SORTIE_AIDE_PROPRE = """AIDE found NO differences between database and filesystem. Looks okay!!
"""

CONFIG_AIDE = """# Configuration fictive
@@define DBDIR /var/lib/aide-dossier-fictif
database_in=file:@@{DBDIR}/aide.db.gz
database_out=file:@@{DBDIR}/aide.db.new.gz
report_url=stdout
"""

JOURNAL_CLAMSCAN = """/srv/fictif/filestore/ab/abcdef: Fictif.Test.Signature-1 FOUND
/srv/fictif/filestore/cd/cdef01: Fictif.Autre-2 FOUND

----------- SCAN SUMMARY -----------
Known viruses: 8700000
Engine version: 1.4.6
Scanned directories: 12
Scanned files: 340
Infected files: 2
Data scanned: 10.00 MB
Time: 3.000 sec (0 m 3 s)
"""

JOURNAL_CLAMSCAN_PROPRE = """
----------- SCAN SUMMARY -----------
Scanned files: 340
Infected files: 0
"""


class TestInstallation(unittest.TestCase):
    def _plan(self, outil, famille):
        return security_tools.plan_paquets(
            hy.INSTALLATIONS[outil].paquets,
            famille=famille,
            plateforme="linux",
        )

    def test_paquets_par_famille(self):
        self.assertEqual(self._plan(hy.RKHUNTER, "pacman")[-1][-1], "rkhunter")
        self.assertEqual(
            self._plan(hy.AIDE, "apt-get")[-1][-2:], ["aide", "aide-common"]
        )
        self.assertEqual(
            self._plan(hy.CLAMAV, "dnf")[-1][-2:],
            ["clamav", "clamav-freshclam"],
        )
        self.assertEqual(
            self._plan(hy.CLAMAV, "apt-get")[-1][-2:],
            ["clamav", "clamav-freshclam"],
        )

    def test_arch_n_a_pas_d_aide_dans_ses_depots(self):
        self.assertEqual(self._plan(hy.AIDE, "pacman"), [])

    def test_opensuse_n_a_pas_rkhunter_dans_ses_depots(self):
        self.assertEqual(self._plan(hy.RKHUNTER, "zypper"), [])
        self.assertEqual(self._plan(hy.AIDE, "zypper")[-1][-1], "aide")

    def test_epel_pour_rkhunter_et_clamav_sur_une_derivee_de_rhel(self):
        for outil in (hy.RKHUNTER, hy.CLAMAV):
            etapes = hy.plan_epel(outil, famille="dnf", os_id="rocky")
            self.assertEqual(etapes[0][-1], "epel-release", outil)
        self.assertEqual(
            hy.plan_epel(hy.AIDE, famille="dnf", os_id="rocky"), []
        )
        self.assertEqual(
            hy.plan_epel(hy.RKHUNTER, famille="dnf", os_id="fedora"), []
        )
        self.assertEqual(
            hy.plan_epel(hy.RKHUNTER, famille="apt-get", os_id="debian"), []
        )

    def test_sudo_omis_pour_root(self):
        self.assertEqual(hy.avec_sudo(["x"], root=True), ["x"])
        self.assertEqual(hy.avec_sudo(["x"], root=False), ["sudo", "x"])

    def test_existe_rend_none_quand_le_dossier_est_reserve_a_root(self):
        self.assertTrue(hy.existe("/a/b", exists=lambda c: True))
        self.assertFalse(
            hy.existe("/a/b", exists=lambda c: False, access=lambda c, m: True)
        )
        self.assertIsNone(
            hy.existe(
                "/a/b", exists=lambda c: False, access=lambda c, m: False
            )
        )


class TestRkhunter(unittest.TestCase):
    def test_commande_de_verification(self):
        commande = hy.commande_rkhunter_check(
            "/usr/bin/rkhunter", "/r/rkhunter.log", root=False
        )
        self.assertEqual(
            commande,
            [
                "sudo",
                "/usr/bin/rkhunter",
                "--check",
                "--sk",
                "--rwo",
                "--nocolors",
                "--lang",
                "en",
                "--logfile",
                "/r/rkhunter.log",
            ],
        )
        # rkhunter retire les blancs et guillemets du chemin du journal.
        for journal in ("/r/un dossier/rkhunter.log", "/r/'x'.log", "r.log"):
            with self.assertRaises(ValueError, msg=journal):
                hy.commande_rkhunter_check("rkhunter", journal, root=True)
        self.assertIn(
            "--propupd", hy.commande_rkhunter_baseline("rkhunter", root=True)
        )
        self.assertIn(
            "--update", hy.commande_rkhunter_update("rkhunter", root=True)
        )

    def test_web_cmd_bloque(self):
        debian = 'WEB_CMD="/bin/false"\n'
        self.assertTrue(hy.web_cmd_bloque([debian, ""]))
        self.assertFalse(hy.web_cmd_bloque([debian, "WEB_CMD=wget\n"]))
        self.assertFalse(hy.web_cmd_bloque(["#WEB_CMD=/bin/false\n"]))
        self.assertFalse(hy.web_cmd_bloque(["", ""]))

    def test_codes_de_update(self):
        self.assertNotEqual(
            hy.libelle_code_update_rkhunter(0),
            hy.libelle_code_update_rkhunter(2),
        )
        self.assertEqual(
            hy.libelle_code_update_rkhunter(127),
            "rkhunter could not be started",
        )
        self.assertEqual(
            hy.libelle_code_update_rkhunter(3), "unknown exit code"
        )

    def test_lecture_du_journal(self):
        lu = hy.lire_journal_rkhunter(JOURNAL_RKHUNTER)
        premier, second = lu["avertissements"]
        self.assertEqual(premier.message, "The file properties have changed:")
        self.assertEqual(
            premier.details,
            (
                "File: /usr/bin/outil-hygiene-fictif",
                "Current hash: 0000",
                "Stored hash : 1111",
            ),
        )
        self.assertEqual(
            second.message, "Hidden file found: /etc/.fichier-fictif"
        )
        self.assertEqual(second.details, ())
        self.assertEqual(lu["suspects"], 1)
        self.assertEqual(lu["rootkits"], 0)
        self.assertEqual(lu["fichiers"], 140)

    def test_journal_coupe_sans_bilan(self):
        lu = hy.lire_journal_rkhunter("[10:00:01] Info: debut\n")
        self.assertEqual(lu["avertissements"], [])
        self.assertIsNone(lu["rootkits"])


class TestAide(unittest.TestCase):
    def test_bases_lues_dans_la_configuration(self):
        self.assertEqual(
            hy.bases_depuis_config(CONFIG_AIDE),
            (
                "/var/lib/aide-dossier-fictif/aide.db.gz",
                "/var/lib/aide-dossier-fictif/aide.db.new.gz",
            ),
        )
        self.assertEqual(
            hy.bases_depuis_config("database=file:/x/aide.db\n"),
            ("/x/aide.db", None),
        )
        self.assertEqual(
            hy.bases_depuis_config("database_out=stdout\n"), (None, None)
        )

    def test_chemins_par_famille(self):
        self.assertEqual(
            hy.chemins_aide("apt-get"),
            (
                "/etc/aide/aide.conf",
                "/var/lib/aide/aide.db",
                "/var/lib/aide/aide.db.new",
            ),
        )
        self.assertEqual(hy.chemins_aide("dnf")[0], "/etc/aide.conf")
        # openSUSE : configuration en 0600, bases non compressées.
        self.assertEqual(
            hy.chemins_aide("zypper"),
            (
                "/etc/aide.conf",
                "/var/lib/aide/aide.db",
                "/var/lib/aide/aide.db.new",
            ),
        )
        config, base, nouvelle = hy.chemins_aide("dnf", CONFIG_AIDE)
        self.assertEqual(base, "/var/lib/aide-dossier-fictif/aide.db.gz")
        self.assertEqual(
            nouvelle, "/var/lib/aide-dossier-fictif/aide.db.new.gz"
        )

    def test_commandes(self):
        self.assertEqual(
            hy.commande_aide("aide", "--check", "/etc/aide.conf", root=False),
            ["sudo", "aide", "--config=/etc/aide.conf", "--check"],
        )
        self.assertEqual(
            hy.commande_aide("aide", "--init", None, root=True),
            ["aide", "--init"],
        )
        self.assertEqual(
            hy.commande_aideinit(root=False), ["sudo", "aideinit", "-y", "-f"]
        )
        self.assertEqual(
            hy.commande_installer_base("/n", "/b", root=False),
            ["sudo", "mv", "-f", "--", "/n", "/b"],
        )

    def test_codes_en_bits(self):
        self.assertEqual(hy.bits_aide(0), [])
        self.assertEqual(hy.bits_aide(1), ["added"])
        self.assertEqual(hy.bits_aide(5), ["added", "changed"])
        self.assertEqual(hy.bits_aide(7), ["added", "removed", "changed"])
        self.assertEqual(hy.bits_aide(17), [])
        self.assertEqual(hy.libelle_code_aide(17), "configuration error")
        self.assertEqual(hy.libelle_code_aide(6), "removed, changed")
        self.assertEqual(hy.libelle_code_aide(24), "database error")
        self.assertEqual(hy.libelle_code_aide(25), "interrupted by a signal")

    def test_lecture_de_la_sortie(self):
        lu = hy.lire_sortie_aide(SORTIE_AIDE)
        self.assertTrue(lu["rapport"])
        self.assertEqual(
            lu["comptes"],
            {"total": 4500, "added": 1, "removed": 0, "changed": 1},
        )
        self.assertEqual(
            lu["entrees"],
            [
                hy.EntreeAide("added", "/etc/fichier-ajoute-fictif"),
                hy.EntreeAide("changed", "/usr/bin/outil-hygiene-fictif"),
            ],
        )
        self.assertTrue(hy.lire_sortie_aide(SORTIE_AIDE_PROPRE)["rapport"])
        self.assertFalse(
            hy.lire_sortie_aide("sudo: 3 incorrect password attempts\n")[
                "rapport"
            ]
        )


class TestClamav(unittest.TestCase):
    def test_commande_d_analyse_sans_suppression(self):
        commande = hy.commande_clamscan(
            "clamscan", "/r/clamscan.log", "/srv/fictif"
        )
        self.assertEqual(
            commande,
            ["clamscan", "-r", "-i", "--log=/r/clamscan.log", "/srv/fictif"],
        )
        for interdit in ("--remove", "--move"):
            self.assertFalse(any(a.startswith(interdit) for a in commande))
        with self.assertRaises(ValueError):
            hy.commande_clamscan("clamscan", "/r/l", "-chemin")

    def test_freshclam(self):
        self.assertEqual(
            hy.commande_freshclam("freshclam", root=False),
            ["sudo", "freshclam"],
        )
        self.assertTrue(hy.config_freshclam_exemple("# x\nExample\n"))
        self.assertFalse(hy.config_freshclam_exemple("# Example\n"))

    def test_version_et_signatures(self):
        self.assertEqual(
            hy.version_clamav("ClamAV 1.4.6/27000/Mon Jan  5 08:00:00 2026"),
            ("1.4.6", "27000", "Mon Jan  5 08:00:00 2026"),
        )
        self.assertEqual(hy.version_clamav("ClamAV 1.4.6"), ("1.4.6", "", ""))
        self.assertEqual(hy.version_clamav(""), ("", "", ""))

    def test_lecture_du_journal(self):
        lu = hy.lire_journal_clamscan(JOURNAL_CLAMSCAN)
        self.assertEqual(lu["infectes"], 2)
        self.assertEqual(
            lu["infections"][0],
            hy.Infection(
                "/srv/fictif/filestore/ab/abcdef", "Fictif.Test.Signature-1"
            ),
        )
        self.assertEqual(lu["bilan"]["Scanned files"], "340")
        lu = hy.lire_journal_clamscan("LibClamAV Error: base absente\n")
        self.assertEqual(len(lu["erreurs"]), 1)
        self.assertIsNone(lu["infectes"])
        lu = hy.lire_journal_clamscan(
            "/srv/fictif/verrou: Access denied. ERROR\n"
        )
        self.assertEqual(len(lu["erreurs"]), 1)
        self.assertEqual(lu["infections"], [])

    def test_filestore_d_odoo(self):
        self.assertEqual(
            hy.filestore_odoo("[options]\ndata_dir = /srv/fictif\n"),
            "/srv/fictif/filestore",
        )
        self.assertEqual(
            hy.filestore_odoo("[options]\ndata_dir = False\n", maison="/m"),
            "/m/.local/share/Odoo/filestore",
        )
        self.assertEqual(
            hy.filestore_odoo("", maison="/m"),
            "/m/.local/share/Odoo/filestore",
        )
        self.assertEqual(
            hy.filestore_odoo("[autre]\ndata_dir = /ailleurs\n", maison="/m"),
            "/m/.local/share/Odoo/filestore",
        )
        # Un data_dir relatif part du dossier d'où Odoo est lancé.
        self.assertEqual(
            hy.filestore_odoo(
                "[options]\ndata_dir = ./donnees\n", racine="/depot"
            ),
            "/depot/donnees/filestore",
        )

    def test_chemin_tape_valide(self):
        oui = lambda c: True  # noqa: E731
        self.assertIsNone(hy.chemin_a_analyser("", exists=oui))
        self.assertIsNone(hy.chemin_a_analyser("-r", exists=oui))
        self.assertIsNone(
            hy.chemin_a_analyser("/absent", exists=lambda c: False)
        )
        self.assertEqual(
            hy.chemin_a_analyser(" /srv/fictif ", exists=oui), "/srv/fictif"
        )


class _Base(unittest.TestCase):
    """Un dossier de rapports temporaire, et l'écriture d'exécutions."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.secondes = 0

    def ranger(self, outil, texte, code, cible="", suffixe="check"):
        import datetime

        self.secondes += 1
        moment = datetime.datetime(2026, 1, 2, 3, 4, self.secondes)
        dossier = security_tools.creer_dossier(
            outil, suffixe, base=self.tmp, maintenant=moment
        )
        security_tools.ecrire_prive(
            os.path.join(dossier, hy.FICHIERS[outil]), texte
        )
        security_tools.ecrire_prive(
            os.path.join(dossier, hy.NOM_MANIFESTE),
            json.dumps(hy.manifeste(outil, "check", code, cible=cible)),
        )
        return dossier


class TestTableauDeBord(_Base):
    def _ligne(self, outil):
        (ligne,) = [
            ligne
            for ligne in hy.resume_tableau_de_bord(base=self.tmp)
            if ligne["cle"] == outil
        ]
        return ligne

    def test_sans_execution_trois_lignes_jamais(self):
        lignes = hy.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual([ligne["cle"] for ligne in lignes], list(hy.OUTILS))
        self.assertEqual(
            {ligne["etat"] for ligne in lignes}, {security_tools.ETAT_JAMAIS}
        )
        self.assertEqual(
            [ligne["outil"] for ligne in lignes],
            ["rkhunter", "AIDE", "ClamAV"],
        )

    def test_rkhunter(self):
        self.ranger(hy.RKHUNTER, JOURNAL_RKHUNTER_PROPRE, 0)
        self.assertEqual(
            self._ligne(hy.RKHUNTER)["etat"], security_tools.ETAT_OK
        )
        self.ranger(hy.RKHUNTER, JOURNAL_RKHUNTER, 1)
        ligne = self._ligne(hy.RKHUNTER)
        self.assertEqual(ligne["etat"], security_tools.ETAT_ATTENTION)
        self.assertEqual(ligne["date"], "2026-01-02 03:04")
        self.ranger(hy.RKHUNTER, JOURNAL_RKHUNTER_ROOTKIT, 1)
        self.assertEqual(
            self._ligne(hy.RKHUNTER)["etat"], security_tools.ETAT_CRITIQUE
        )
        self.ranger(hy.RKHUNTER, "", 1)
        self.assertEqual(
            self._ligne(hy.RKHUNTER)["etat"], security_tools.ETAT_INCONNU
        )
        # Code 0 sans bilan : journal coupé, rien de prouvé.
        self.ranger(hy.RKHUNTER, "[10:00:01] Info: debut\n", 0)
        self.assertEqual(
            self._ligne(hy.RKHUNTER)["etat"], security_tools.ETAT_INCONNU
        )
        # Code absent ou booléen du manifeste : pas un succès.
        for code in (None, False):
            self.ranger(hy.RKHUNTER, JOURNAL_RKHUNTER_PROPRE, code)
            self.assertEqual(
                self._ligne(hy.RKHUNTER)["etat"],
                security_tools.ETAT_INCONNU,
                code,
            )

    def test_aide(self):
        cas = (
            (SORTIE_AIDE_PROPRE, 0, security_tools.ETAT_OK),
            (SORTIE_AIDE, 5, security_tools.ETAT_ATTENTION),
            # sudo refusé sort aussi en 1 : sans bilan, pas de constat.
            ("sudo: 3 incorrect password attempts\n", 1, "inconnu"),
            ("Configuration error\n", 17, security_tools.ETAT_INCONNU),
        )
        for texte, code, etat in cas:
            self.ranger(hy.AIDE, texte, code)
            self.assertEqual(self._ligne(hy.AIDE)["etat"], etat, code)

    def test_clamav(self):
        self.ranger(hy.CLAMAV, JOURNAL_CLAMSCAN_PROPRE, 0, cible="/srv/f")
        self.assertEqual(
            self._ligne(hy.CLAMAV)["etat"], security_tools.ETAT_OK
        )
        self.ranger(hy.CLAMAV, JOURNAL_CLAMSCAN, 1, cible="/srv/f")
        ligne = self._ligne(hy.CLAMAV)
        self.assertEqual(ligne["etat"], security_tools.ETAT_CRITIQUE)
        self.assertIn("2", ligne["titre"])
        self.ranger(hy.CLAMAV, "", 2, cible="/srv/f")
        self.assertEqual(
            self._ligne(hy.CLAMAV)["etat"], security_tools.ETAT_INCONNU
        )

    def test_un_manifeste_illisible_ne_leve_pas(self):
        dossier = self.ranger(hy.AIDE, SORTIE_AIDE_PROPRE, 0)
        security_tools.ecrire_prive(
            os.path.join(dossier, hy.NOM_MANIFESTE), "{pas du json"
        )
        ligne = self._ligne(hy.AIDE)
        self.assertEqual(ligne["etat"], security_tools.ETAT_INCONNU)
        self.assertEqual(ligne["dossier"], dossier)
        os.unlink(os.path.join(dossier, hy.FICHIERS[hy.AIDE]))
        security_tools.ecrire_prive(
            os.path.join(dossier, hy.NOM_MANIFESTE),
            json.dumps(hy.manifeste(hy.AIDE, "check", 0)),
        )
        self.assertEqual(
            self._ligne(hy.AIDE)["etat"], security_tools.ETAT_INCONNU
        )

    def test_un_manifeste_d_un_autre_outil_est_refuse(self):
        dossier = self.ranger(hy.AIDE, JOURNAL_CLAMSCAN_PROPRE, 0)
        security_tools.ecrire_prive(
            os.path.join(dossier, hy.FICHIERS[hy.CLAMAV]),
            JOURNAL_CLAMSCAN_PROPRE,
        )
        security_tools.ecrire_prive(
            os.path.join(dossier, hy.NOM_MANIFESTE),
            json.dumps(hy.manifeste(hy.CLAMAV, "scan", 0)),
        )
        ligne = self._ligne(hy.AIDE)
        self.assertEqual(ligne["etat"], security_tools.ETAT_INCONNU)
        self.assertEqual(ligne["outil"], "AIDE")

    def test_ne_lance_rien(self):
        with patch("subprocess.run", side_effect=AssertionError("lancé")):
            self.ranger(hy.CLAMAV, JOURNAL_CLAMSCAN, 1)
            hy.resume_tableau_de_bord(base=self.tmp)

    def test_comparaison_et_markdown(self):
        ancien = hy.Execution.lire(
            self.ranger(hy.CLAMAV, JOURNAL_CLAMSCAN_PROPRE, 0, cible="/srv/f")
        )
        nouveau = hy.Execution.lire(
            self.ranger(hy.CLAMAV, JOURNAL_CLAMSCAN, 1, cible="/srv/f")
        )
        ecart = hy.comparer(ancien, nouveau)
        self.assertEqual(len(ecart["apparus"]), 2)
        self.assertEqual(ecart["resolus"], [])
        self.assertEqual(
            hy.comparer(nouveau, ancien)["resolus"], ecart["apparus"]
        )
        texte = hy.en_markdown(nouveau)
        self.assertIn("# ClamAV", texte)
        self.assertIn("`/srv/fictif/filestore/ab/abcdef`", texte)
        aide = hy.Execution.lire(self.ranger(hy.AIDE, SORTIE_AIDE, 5))
        self.assertIn("/usr/bin/outil-hygiene-fictif", hy.en_markdown(aide))
        rk = hy.Execution.lire(self.ranger(hy.RKHUNTER, JOURNAL_RKHUNTER, 1))
        self.assertIn("Stored hash", hy.en_markdown(rk))


class _Menu(hy.HygieneMenuMixin):
    def __init__(self, lanceur, actif=""):
        self.lanceur = lanceur
        self.actif = actif
        self.commandes = []
        self.executes = []

    def _hygiene_lancer(self, commande, fichier=None):
        self.commandes.append(commande)
        return self.lanceur(commande, fichier)

    @staticmethod
    def _hygiene_version(chemin):
        return "ClamAV 1.4.6/27000/date fictive"

    def _hygiene_chemins_aide(self):
        return "/etc/aide.conf", "/var/lib/aide/aide.db.gz", "/n.gz"

    def _hygiene_freshclam_actif(self):
        return self.actif

    def execute(self, *args, **kwargs):
        self.executes.append(args)

    @staticmethod
    def _is_yes(reponse):
        return reponse.strip().lower() in ("y", "o")

    @staticmethod
    def _is_yes_default_yes(reponse):
        return reponse.strip().lower() in ("", "y", "o")


class TestLeMenu(_Base):
    def setUp(self):
        super().setUp()
        # racine() porte aussi les dossiers intermédiaires que crée
        # creer_dossier : la remplacer garde le dépôt intact.
        for cible, valeur in (
            ("binaire", lambda nom, **k: f"/usr/bin/{nom}"),
            ("racine", lambda: self.tmp),
        ):
            patcher = patch.object(security_tools, cible, valeur)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(hy, "existe", lambda chemin: True)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(hy, "est_root", lambda: False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _executer(self, methode, *args, lanceur, reponses=(), actif=""):
        menu = _Menu(lanceur, actif=actif)
        self.menu = menu
        sortie = io.StringIO()
        with patch("builtins.input", side_effect=list(reponses)):
            with redirect_stdout(sortie):
                getattr(menu, methode)(*args)
        return sortie.getvalue()

    def _executions(self, outil):
        return security_tools.executions_connues(outil, hy.NOM_MANIFESTE)

    def test_verification_rkhunter_rangee_et_rendue(self):
        def lancer(commande, fichier):
            if "--logfile" in commande:
                chemin = commande[commande.index("--logfile") + 1]
                with open(chemin, "w") as f:
                    f.write(JOURNAL_RKHUNTER)
                os.chmod(chemin, 0o644)
                return 1
            return 0

        texte = self._executer(
            "execute_hygiene_rkhunter_check", lanceur=lancer
        )
        (dossier,) = self._executions(hy.RKHUNTER)
        journal = os.path.join(dossier, "rkhunter.log")
        self.assertEqual(stat.S_IMODE(os.stat(journal).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(dossier).st_mode), 0o700)
        verifier, rendre = self.menu.commandes
        self.assertEqual(verifier[0], "sudo")
        self.assertEqual(rendre[:2], ["sudo", "chown"])
        self.assertEqual(rendre[-1], journal)
        self.assertIn("2 warning(s)", texte)

    def test_sans_journal_le_dossier_est_retire(self):
        self._executer(
            "execute_hygiene_rkhunter_check", lanceur=lambda c, f: 1
        )
        self.assertEqual(self._executions(hy.RKHUNTER), [])
        self.assertEqual(
            os.listdir(security_tools.dossier_rapports(hy.RKHUNTER)), []
        )

    def test_la_base_rkhunter_se_demande(self):
        texte = self._executer(
            "execute_hygiene_rkhunter_baseline",
            lanceur=lambda c, f: 0,
            reponses=[""],
        )
        self.assertEqual(self.menu.commandes, [])
        self.assertIn("Nothing to do.", texte)
        self._executer(
            "execute_hygiene_rkhunter_baseline",
            lanceur=lambda c, f: 0,
            reponses=["y"],
        )
        self.assertIn("--propupd", self.menu.commandes[0])

    def test_update_rkhunter_annonce_le_reseau_avant(self):
        with patch.object(
            _Menu, "_hygiene_lire_textes", staticmethod(lambda c: ["", ""])
        ):
            texte = self._executer(
                "execute_hygiene_rkhunter_update",
                lanceur=lambda c, f: 0,
                reponses=["y"],
            )
        self.assertLess(texte.index("Network:"), texte.index("Will execute:"))
        self.assertIn("--update", self.menu.commandes[0])

    def test_update_rkhunter_bloque_par_web_cmd(self):
        with patch.object(
            _Menu,
            "_hygiene_lire_textes",
            staticmethod(lambda c: ['WEB_CMD="/bin/false"\n', ""]),
        ):
            texte = self._executer(
                "execute_hygiene_rkhunter_update", lanceur=lambda c, f: 0
            )
        self.assertEqual(self.menu.commandes, [])
        self.assertIn("WEB_CMD", texte)

    def test_verification_aide_capture_sa_sortie(self):
        def lancer(commande, fichier):
            with open(fichier, "a") as f:
                f.write(SORTIE_AIDE)
            return 5

        self._executer("execute_hygiene_aide_check", lanceur=lancer)
        (dossier,) = self._executions(hy.AIDE)
        rapport = os.path.join(dossier, "aide-check.txt")
        self.assertEqual(stat.S_IMODE(os.stat(rapport).st_mode), 0o600)
        self.assertEqual(
            self.menu.commandes[0],
            ["sudo", "/usr/bin/aide", "--config=/etc/aide.conf", "--check"],
        )
        ligne = hy.resume_outil(hy.AIDE)
        self.assertEqual(ligne["etat"], security_tools.ETAT_ATTENTION)

    def test_accepter_les_changements_reinitialise_apres_question(self):
        with patch.object(hy.todo_install, "family", lambda: "dnf"):
            texte = self._executer(
                "execute_hygiene_aide_accept",
                lanceur=lambda c, f: 0,
                reponses=[""],
            )
            self.assertEqual(self.menu.commandes, [])
            self.assertIn("Nothing to do.", texte)
            self._executer(
                "execute_hygiene_aide_accept",
                lanceur=lambda c, f: 0,
                reponses=["y"],
            )
        init, deplacer = self.menu.commandes
        self.assertEqual(init[-1], "--init")
        self.assertEqual(
            deplacer,
            ["sudo", "mv", "-f", "--", "/n.gz", "/var/lib/aide/aide.db.gz"],
        )

    def test_debian_initialise_par_aideinit(self):
        with patch.object(hy.todo_install, "family", lambda: "apt-get"):
            self._executer(
                "execute_hygiene_aide_init",
                lanceur=lambda c, f: 0,
                reponses=["y"],
            )
        self.assertEqual(
            self.menu.commandes, [["sudo", "/usr/bin/aideinit", "-y", "-f"]]
        )

    def test_epel_refuse_arrete_l_installation(self):
        with patch.object(
            security_tools, "binaire", lambda nom, **k: None
        ), patch.object(
            hy, "plan_epel", lambda outil: [["sudo", "dnf", "epel-release"]]
        ), patch.object(
            hy.todo_install, "ask_and_install", lambda *a, **k: None
        ), patch.object(
            _Menu,
            "_secu_installer",
            side_effect=AssertionError("installé sans EPEL"),
        ):
            texte = self._executer(
                "execute_hygiene_install", hy.RKHUNTER, lanceur=None
            )
        self.assertIn("EPEL", texte)
        self.assertIn("rkhunter is not installed.", texte)

    def test_freshclam_ne_se_bat_pas_avec_le_service(self):
        texte = self._executer(
            "execute_hygiene_clamav_update",
            lanceur=lambda c, f: 0,
            actif="clamav-freshclam.service",
        )
        self.assertEqual(self.menu.commandes, [])
        self.assertIn("clamav-freshclam.service", texte)

    def test_freshclam_annonce_le_reseau_avant(self):
        with patch.object(
            _Menu, "_hygiene_lire_textes", staticmethod(lambda c: ["", ""])
        ):
            texte = self._executer(
                "execute_hygiene_clamav_update",
                lanceur=lambda c, f: 0,
                reponses=[""],
            )
        self.assertLess(texte.index("Network:"), texte.index("Will execute:"))
        self.assertEqual(self.menu.commandes, [["sudo", "/usr/bin/freshclam"]])

    def test_analyse_d_un_chemin(self):
        cible = os.path.join(self.tmp, "a-analyser")
        os.makedirs(cible)

        def lancer(commande, fichier):
            journal = commande[3][len("--log=") :]
            with open(journal, "a") as f:
                f.write(JOURNAL_CLAMSCAN)
            return 1

        texte = self._executer(
            "execute_hygiene_clamav_scan_path",
            lanceur=lancer,
            reponses=[cible],
        )
        (dossier,) = self._executions(hy.CLAMAV)
        self.assertTrue(dossier.endswith("_a-analyser"))
        commande = self.menu.commandes[0]
        self.assertEqual(commande[-1], cible)
        self.assertNotIn("--remove", commande)
        self.assertIn("2 infected file(s)", texte)
        journal = os.path.join(dossier, "clamscan.log")
        self.assertEqual(stat.S_IMODE(os.stat(journal).st_mode), 0o600)

    def test_un_chemin_invalide_est_refuse(self):
        for reponse in ("-r", os.path.join(self.tmp, "absent")):
            self._executer(
                "execute_hygiene_clamav_scan_path",
                lanceur=lambda c, f: 0,
                reponses=[reponse],
            )
            self.assertEqual(self.menu.commandes, [])

    def test_analyse_du_filestore(self):
        donnees = os.path.join(self.tmp, "donnees")
        os.makedirs(os.path.join(donnees, "filestore"))
        os.makedirs(os.path.join(self.tmp, "racine"))
        with open(os.path.join(self.tmp, "racine", "config.conf"), "w") as f:
            f.write(f"[options]\ndata_dir = {donnees}\n")
        with patch.object(
            security_tools, "racine", lambda: os.path.join(self.tmp, "racine")
        ):
            self._executer(
                "execute_hygiene_clamav_scan_filestore",
                lanceur=lambda c, f: 0,
            )
        self.assertEqual(
            self.menu.commandes[0][-1], os.path.join(donnees, "filestore")
        )

    def test_comparer_et_exporter(self):
        self.ranger(hy.CLAMAV, JOURNAL_CLAMSCAN_PROPRE, 0, cible="/srv/f")
        self.ranger(hy.CLAMAV, JOURNAL_CLAMSCAN, 1, cible="/srv/f")
        texte = self._executer(
            "execute_hygiene_compare",
            lanceur=lambda c, f: 0,
            reponses=["3", "", ""],
        )
        self.assertIn("New findings (2)", texte)
        self._executer(
            "execute_hygiene_export",
            lanceur=lambda c, f: 0,
            reponses=["3", ""],
        )
        dernier, _ = self._executions(hy.CLAMAV)
        cible = os.path.join(dernier, "clamav-report.md")
        self.assertEqual(stat.S_IMODE(os.stat(cible).st_mode), 0o600)

    def test_bilan_des_dernieres_executions(self):
        self.ranger(hy.AIDE, SORTIE_AIDE_PROPRE, 0)
        texte = self._executer(
            "execute_hygiene_summary", lanceur=lambda c, f: 0
        )
        self.assertIn("AIDE", texte)
        self.assertIn("No change since the baseline", texte)


class TestPrefixes(unittest.TestCase):
    def test_chaque_methode_du_mixin_porte_le_prefixe(self):
        propres = [
            nom
            for nom in vars(hy.HygieneMenuMixin)
            if not nom.startswith("__")
        ]
        self.assertTrue(propres)
        for nom in propres:
            self.assertIn("hygiene", nom, nom)


if __name__ == "__main__":
    unittest.main()
