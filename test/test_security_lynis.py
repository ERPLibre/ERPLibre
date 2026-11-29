#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Lynis de TODO › Execute › Security.

Lynis n'est jamais lancé : les commandes se vérifient en listes
d'arguments, et l'audit du menu est simulé par un lanceur qui écrit un
rapport fictif là où Lynis l'aurait écrit. Le rapport et le journal ci-
dessous sont inventés, dans le format de Lynis 3.
"""

import io
import os
import shutil
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from script.todo import security_lynis as lynis

RAPPORT = """# Lynis Report
report_version_major=1
lynis_version=3.1.2
report_datetime_start=2026-01-02 03:04:05
os=Linux
os_name=Distribution fictive
os_version=1.0
hostname=poste-fictif
hardening_index=63
lynis_tests_done=250
warning[]=AUTH-9999|Mot de passe vide pour un compte|-|-|
suggestion[]=SSH-7408|Consider hardening SSH configuration|AllowTcpForwarding (set YES to NO)|-|
suggestion[]=SSH-7408|Consider hardening SSH configuration|MaxAuthTries (set 6 to 3)|-|
suggestion[]=PKGS-7370|Install debsums|-|Install the package|
"""

RAPPORT_SUIVANT = """lynis_version=3.1.2
report_datetime_start=2026-02-02 03:04:05
hardening_index=70
suggestion[]=SSH-7408|Consider hardening SSH configuration|MaxAuthTries (set 6 to 3)|-|
suggestion[]=KRNL-6000|One or more sysctl values differ|-|-|
"""

JOURNAL = """2026-01-02 03:04:05 ===---------------------------------------------------------------===
2026-01-02 03:04:06 Performing test ID SSH-7402 (Check for running SSH daemon)
2026-01-02 03:04:06 Result: found sshd
2026-01-02 03:04:07 Performing test ID SSH-7408 (Check SSH specific defined options)
2026-01-02 03:04:07 Test: checking AllowTcpForwarding in /etc/ssh/sshd_config
2026-01-02 03:04:07 Result: AllowTcpForwarding is YES
2026-01-02 03:04:08 ===---------------------------------------------------------------===
2026-01-02 03:04:09 Performing test ID PKGS-7370 (Checking for debsums utility)
2026-01-02 03:05:00 Suggestion: Consider hardening SSH configuration [test:SSH-7408]
"""


class TestInstallation(unittest.TestCase):
    def _which(self, presents):
        return lambda nom: f"/usr/bin/{nom}" if nom in presents else None

    def test_chaque_famille_pose_le_paquet_lynis(self):
        for famille in lynis.todo_install.FAMILIES:
            etapes = lynis.install_plan(
                famille=famille, os_id="", plateforme="linux"
            )
            self.assertEqual(etapes[-1][-1], "lynis", famille)
            self.assertEqual(etapes[-1][0], "sudo", famille)

    def test_index_rafraichis_avant_sur_apt(self):
        etapes = lynis.install_plan(
            famille="apt-get", os_id="debian", plateforme="linux"
        )
        self.assertEqual(etapes[0], ["sudo", "apt-get", "update"])

    def test_epel_avant_lynis_sur_une_derivee_de_rhel(self):
        etapes = lynis.install_plan(
            famille="dnf", os_id="rocky", plateforme="linux"
        )
        self.assertEqual(etapes[0][-1], "epel-release")
        self.assertEqual(etapes[1][-1], "lynis")

    def test_pas_d_epel_sur_fedora(self):
        etapes = lynis.install_plan(
            famille="dnf", os_id="fedora", plateforme="linux"
        )
        self.assertEqual(len(etapes), 1)

    def test_homebrew_sur_macos(self):
        self.assertEqual(
            lynis.install_plan(
                plateforme="darwin", which=self._which({"brew"})
            ),
            [["brew", "install", "lynis"]],
        )
        self.assertEqual(
            lynis.install_plan(plateforme="darwin", which=self._which(set())),
            [],
        )

    def test_aucune_commande_sans_gestionnaire_connu(self):
        with patch.object(lynis.todo_install, "family", return_value=None):
            self.assertEqual(lynis.install_plan(plateforme="linux"), [])
            self.assertEqual(lynis.upgrade_plan(plateforme="linux"), [])

    def test_lynis_hors_path_trouve_dans_sbin(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        chemin = os.path.join(tmp, "lynis")
        with open(chemin, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(chemin, 0o755)
        self.assertEqual(
            lynis.binaire(which=lambda nom: None, replis=(tmp,)), chemin
        )
        self.assertIsNone(
            lynis.binaire(which=lambda nom: None, replis=(self._vide(),))
        )

    def _vide(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        return tmp

    def test_dnf_met_a_jour_par_upgrade(self):
        self.assertEqual(
            lynis.upgrade_plan(famille="dnf", plateforme="linux"),
            [["sudo", "dnf", "upgrade", "-y", "lynis"]],
        )


class TestCommandeAudit(unittest.TestCase):
    def test_audit_complet_par_sudo_vers_le_dossier_de_l_audit(self):
        commande = lynis.commande_audit(
            lynis.MODE_COMPLET, "/a/r.dat", "/a/l.log", est_root=False
        )
        self.assertEqual(commande[:4], ["sudo", "lynis", "audit", "system"])
        self.assertIn("--quick", commande)
        self.assertEqual(
            commande[commande.index("--report-file") + 1], "/a/r.dat"
        )
        self.assertEqual(
            commande[commande.index("--log-file") + 1], "/a/l.log"
        )

    def test_le_chemin_du_binaire_est_repris(self):
        commande = lynis.commande_audit(
            lynis.MODE_SANS_PRIVILEGE,
            "r",
            "l",
            est_root=False,
            lynis="/usr/sbin/lynis",
        )
        self.assertEqual(commande[0], "/usr/sbin/lynis")

    def test_root_n_ajoute_pas_sudo(self):
        commande = lynis.commande_audit(
            lynis.MODE_COMPLET, "r", "l", est_root=True
        )
        self.assertEqual(commande[0], "lynis")

    def test_sans_privilege_sans_sudo_et_en_pentest(self):
        commande = lynis.commande_audit(
            lynis.MODE_SANS_PRIVILEGE, "r", "l", est_root=False
        )
        self.assertNotIn("sudo", commande)
        self.assertIn("--pentest", commande)

    def test_groupe(self):
        commande = lynis.commande_audit(
            lynis.MODE_GROUPE, "r", "l", groupe="ssh", est_root=False
        )
        self.assertEqual(
            commande[commande.index("--tests-from-group") + 1], "ssh"
        )

    def test_un_groupe_illisible_est_refuse(self):
        for groupe in ("", "../x", "ssh;id", "a b"):
            with self.assertRaises(ValueError, msg=groupe):
                lynis.commande_audit(
                    lynis.MODE_GROUPE, "r", "l", groupe=groupe, est_root=False
                )

    def test_groupes_lus_dans_la_sortie(self):
        sortie = "accounting\nauthentication\n\nssh\nssh\n[+] bruit !\n"
        self.assertEqual(
            lynis.groupes_depuis_sortie(sortie),
            ["accounting", "authentication", "ssh"],
        )

    def test_chown_vers_l_utilisateur(self):
        self.assertEqual(
            lynis.commande_rendre(["a", "b"], uid=1234, gid=99),
            ["sudo", "chown", "1234:99", "a", "b"],
        )

    def test_les_dossiers_se_trient_comme_la_date(self):
        import datetime

        ancien = lynis.nom_dossier_audit(
            "full", maintenant=datetime.datetime(2026, 1, 9, 23, 0, 0)
        )
        recent = lynis.nom_dossier_audit(
            "group", groupe="ssh", maintenant=datetime.datetime(2026, 1, 10)
        )
        self.assertEqual(ancien, "20260109-230000_full")
        self.assertEqual(recent, "20260110-000000_group-ssh")
        self.assertLess(ancien, recent)


class TestRapport(unittest.TestCase):
    def setUp(self):
        self.rapport = lynis.Rapport(RAPPORT, dossier="/x/20260102_full")

    def test_valeurs_lues(self):
        self.assertEqual(self.rapport.indice, 63)
        self.assertEqual(self.rapport.version, "3.1.2")
        self.assertEqual(self.rapport.tests_faits, 250)
        self.assertEqual(self.rapport.systeme, "Distribution fictive 1.0")
        self.assertEqual(self.rapport.nom, "20260102_full")

    def test_constats(self):
        self.assertEqual(len(self.rapport.avertissements), 1)
        self.assertEqual(len(self.rapport.suggestions), 3)
        avert = self.rapport.avertissements[0]
        self.assertEqual(avert.test_id, "AUTH-9999")
        self.assertEqual(avert.details, "")
        pkgs = self.rapport.suggestions[2]
        self.assertEqual(pkgs.solution, "Install the package")

    def test_indice_absent(self):
        self.assertIsNone(lynis.Rapport("lynis_version=3\n").indice)

    def test_tests_comptes_depuis_la_liste_en_repli(self):
        rapport = lynis.Rapport("tests_executed=A-1|B-2|C-3|\n")
        self.assertEqual(rapport.tests_faits, 3)

    def test_categories_et_filtre(self):
        self.assertEqual(
            lynis.par_categorie(self.rapport.constats)[0], ("SSH", 2)
        )
        self.assertEqual(len(lynis.filtrer(self.rapport.constats, "ssh")), 2)
        self.assertEqual(
            len(lynis.filtrer(self.rapport.constats, "PKGS-7370")), 1
        )
        self.assertEqual(len(lynis.filtrer(self.rapport.constats, "")), 4)

    def test_comparaison(self):
        ecart = lynis.comparer(self.rapport, lynis.Rapport(RAPPORT_SUIVANT))
        self.assertEqual(ecart["indice"], (63, 70))
        self.assertEqual([c.test_id for c in ecart["apparus"]], ["KRNL-6000"])
        # La suggestion SSH sur une AUTRE option est un constat distinct.
        self.assertEqual(
            [(c.test_id, c.details) for c in ecart["resolus"]],
            [
                ("AUTH-9999", ""),
                ("SSH-7408", "AllowTcpForwarding (set YES to NO)"),
                ("PKGS-7370", ""),
            ],
        )

    def test_section_du_journal(self):
        lignes = lynis.section_journal(JOURNAL, "SSH-7408")
        self.assertIn("Performing test ID SSH-7408", lignes[0])
        self.assertTrue(any("AllowTcpForwarding is YES" in l for l in lignes))
        self.assertFalse(any("SSH-7402" in l for l in lignes))
        self.assertFalse(any("PKGS-7370" in l for l in lignes))
        self.assertIn("[test:SSH-7408]", lignes[-1])
        self.assertEqual(lynis.section_journal(JOURNAL, "NONE-1"), [])

    def test_markdown(self):
        texte = lynis.en_markdown(self.rapport)
        self.assertIn("63/100", texte)
        self.assertIn(
            "[SSH-7408](https://cisofy.com/lynis/controls/SSH-7408/)", texte
        )
        self.assertEqual(texte.count("|---|---|---|---|"), 2)


class _Menu(lynis.LynisMenuMixin):
    def __init__(self, lanceur):
        self.lanceur = lanceur

    def _lynis_lancer(self, commande):
        return self.lanceur(commande)

    @staticmethod
    def _is_yes(reponse):
        return reponse.strip().lower() in ("y", "o")

    _is_yes_default_yes = _is_yes


class TestLeMenu(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.commandes = []
        for cible, valeur in (
            ("dossier_rapports", lambda base=None: self.tmp),
            ("binaire", lambda which=None: "/usr/bin/lynis"),
        ):
            patcher = patch.object(lynis, cible, valeur)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _lanceur_qui_ecrit(self, commande):
        self.commandes.append(commande)
        if "audit" in commande:
            rapport = commande[commande.index("--report-file") + 1]
            journal = commande[commande.index("--log-file") + 1]
            with open(rapport, "w") as f:
                f.write(RAPPORT)
            with open(journal, "w") as f:
                f.write(JOURNAL)
        return 0

    def _menu(self, lanceur=None, reponses=()):
        sortie = io.StringIO()
        menu = _Menu(lanceur or self._lanceur_qui_ecrit)
        return (
            menu,
            sortie,
            patch("builtins.input", side_effect=list(reponses)),
        )

    def test_un_audit_est_range_rendu_et_resume(self):
        menu, sortie, entree = self._menu()
        with entree, redirect_stdout(sortie):
            menu.execute_lynis_audit(lynis.MODE_COMPLET)
        (dossier,) = lynis.rapports_connus(self.tmp)
        rapport = os.path.join(dossier, lynis.NOM_RAPPORT)
        self.assertEqual(stat.S_IMODE(os.stat(rapport).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(dossier).st_mode), 0o700)
        self.assertIn("63/100", sortie.getvalue())
        if os.geteuid() != 0:
            self.assertEqual(self.commandes[1][:2], ["sudo", "chown"])

    def test_un_audit_sans_rapport_ne_laisse_pas_de_dossier(self):
        menu, sortie, entree = self._menu(lanceur=lambda c: 1)
        with entree, redirect_stdout(sortie):
            menu.execute_lynis_audit(lynis.MODE_SANS_PRIVILEGE)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_detail_et_export_du_dernier_audit(self):
        menu, sortie, entree = self._menu(reponses=["", "ssh-7408", ""])
        with entree, redirect_stdout(sortie):
            menu.execute_lynis_audit(lynis.MODE_COMPLET)
            menu.execute_lynis_details()
            menu.execute_lynis_export()
        texte = sortie.getvalue()
        self.assertIn("AllowTcpForwarding is YES", texte)
        self.assertIn("cisofy.com/lynis/controls/SSH-7408/", texte)
        (dossier,) = lynis.rapports_connus(self.tmp)
        self.assertTrue(
            os.path.isfile(os.path.join(dossier, lynis.NOM_MARKDOWN))
        )

    def test_comparer_demande_deux_audits(self):
        menu, sortie, entree = self._menu()
        with entree, redirect_stdout(sortie):
            menu.execute_lynis_compare()
        self.assertIn(
            lynis.t("Two audits are needed to compare."), sortie.getvalue()
        )


class TestTableauDeBord(unittest.TestCase):
    """`resume_tableau_de_bord` sur des audits rangés dans une base
    temporaire : seul le plus récent compte."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def _ranger(self, texte, nom):
        dossier = os.path.join(lynis.dossier_rapports(self.tmp), nom)
        os.makedirs(dossier)
        with open(os.path.join(dossier, lynis.NOM_RAPPORT), "w") as f:
            f.write(texte)
        return dossier

    def test_sans_audit(self):
        ligne = lynis.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], lynis.security_tools.ETAT_JAMAIS)
        self.assertEqual(ligne["cle"], "lynis")

    def test_un_avertissement_rend_critique(self):
        dossier = self._ranger(RAPPORT, "20260102-030405_full")
        ligne = lynis.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], lynis.security_tools.ETAT_CRITIQUE)
        self.assertIn("63/100", ligne["titre"])
        self.assertEqual(ligne["dossier"], dossier)
        self.assertEqual(ligne["date"], "2026-01-02 03:04")
        self.assertTrue(any("AUTH-9999" in d for d in ligne["details"]))
        self.assertTrue(any("SSH 2" in d for d in ligne["details"]))

    def test_le_plus_recent_seul_compte(self):
        self._ranger(RAPPORT, "20260102-030405_full")
        self._ranger(RAPPORT_SUIVANT, "20260202-030405_unprivileged")
        ligne = lynis.resume_tableau_de_bord(base=self.tmp)
        # Des suggestions sans avertissement : attention.
        self.assertEqual(ligne["etat"], lynis.security_tools.ETAT_ATTENTION)
        self.assertIn("70/100", ligne["titre"])
        self.assertIn(lynis.t("Audit without privileges"), ligne["details"])

    def test_aucun_constat(self):
        self._ranger("hardening_index=90\n", "20260102-030405_full")
        ligne = lynis.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], lynis.security_tools.ETAT_OK)

    def test_un_audit_inacheve_n_est_pas_ok(self):
        # Ni constat ni indice : Lynis n'est pas allé au bout de l'audit.
        self._ranger("lynis_version=3.1.1\n", "20260102-030405_full")
        ligne = lynis.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], lynis.security_tools.ETAT_ATTENTION)
        self.assertIn("?", ligne["titre"])
        self.assertTrue(ligne["details"][0].startswith("⚠"))

    def test_un_rapport_illisible_ne_leve_pas(self):
        self._ranger(RAPPORT, "20260102-030405_full")
        with patch.object(
            lynis.Rapport, "lire", side_effect=OSError("illisible inventé")
        ):
            ligne = lynis.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], lynis.security_tools.ETAT_INCONNU)
        self.assertIn("illisible inventé", ligne["titre"])

    def test_mode_lu_dans_le_nom_du_dossier(self):
        self.assertEqual(
            lynis._mode_du_dossier("/x/20260102-030405_group-ssh"),
            lynis.MODE_GROUPE,
        )
        self.assertEqual(
            lynis._mode_du_dossier("/x/20260102-030405_full"),
            lynis.MODE_COMPLET,
        )
        self.assertEqual(lynis._mode_du_dossier("/x/sans-mode"), "")


if __name__ == "__main__":
    unittest.main()
