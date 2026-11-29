#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Gitleaks de TODO › Execute › Security.

Gitleaks n'est jamais lancé : les commandes se vérifient en listes
d'arguments, des deux côtés de 8.19, et le scan du menu est simulé par un
lanceur qui écrit un rapport fictif là où Gitleaks l'aurait écrit. Les
rapports ci-dessous sont inventés, dans le format JSON de Gitleaks 8 ; le
secret qu'ils portent n'existe nulle part ailleurs.
"""

import datetime
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from script.todo import security_gitleaks as gl
from script.todo import security_tools

SECRET = "jeton-invente-gitleaks-7f3a"  # gitleaks:allow
COURRIEL = "autrice@gitleaks-invente.invalid"
COMMIT_A = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
COMMIT_B = "f0e1d2c3b4a5968778695a4b3c2d1e0f98765432"


def constat_brut(regle, fichier, ligne, commit=COMMIT_A, **autres):
    brut = {
        "RuleID": regle,
        "Description": f"Règle fictive {regle}",
        "StartLine": ligne,
        "EndLine": ligne,
        "StartColumn": 1,
        "EndColumn": 40,
        "Line": f"cle = {SECRET}",
        "Match": f"cle = {SECRET}",
        "Secret": SECRET,
        "File": fichier,
        "SymlinkFile": "",
        "Commit": commit,
        "Link": "https://forge-fictive.invalid/x",
        "Entropy": 4.1,
        "Author": "Autrice Fictive",
        "Email": COURRIEL,
        "Date": "2026-01-02T03:04:05Z",
        "Message": "message fictif",
        "Tags": [],
        "Fingerprint": f"{commit}:{fichier}:{regle}:{ligne}",
    }
    brut.update(autres)
    return brut


RAPPORT = [
    constat_brut("generic-api-key", "conf/exemple.cfg", 3),
    constat_brut("generic-api-key", "script/outil.py", 12),
    constat_brut("private-key", "conf/cle.pem", 1, commit=COMMIT_B),
]


class TestInstallation(unittest.TestCase):
    def test_archive_et_sommes_de_la_release(self):
        archive, sommes = gl.motifs_release("linux", "amd64")
        for nom, attendu in (
            ("gitleaks_8.30.1_linux_x64.tar.gz", True),
            ("gitleaks_8.30.1_linux_x32.tar.gz", False),
            ("gitleaks_8.30.1_linux_arm64.tar.gz", False),
            ("gitleaks_8.30.1_darwin_x64.tar.gz", False),
        ):
            self.assertEqual(bool(re.fullmatch(archive, nom)), attendu)
        self.assertTrue(re.fullmatch(sommes, "gitleaks_8.30.1_checksums.txt"))
        archive, _ = gl.motifs_release("darwin", "arm64")
        self.assertTrue(
            re.fullmatch(archive, "gitleaks_8.19.0_darwin_arm64.tar.gz")
        )

    def test_la_release_designe_un_seul_asset(self):
        release = {
            "assets": [
                {"name": f"gitleaks_8.30.1_{s}.tar.gz"}
                for s in (
                    "darwin_arm64",
                    "darwin_x64",
                    "linux_arm64",
                    "linux_armv6",
                    "linux_armv7",
                    "linux_x32",
                    "linux_x64",
                )
            ]
            + [{"name": "gitleaks_8.30.1_checksums.txt"}]
        }
        for systeme, arch in (
            ("linux", "amd64"),
            ("linux", "arm64"),
            ("darwin", "amd64"),
            ("darwin", "arm64"),
        ):
            asset, sommes = security_tools.choisir_assets(
                release, *gl.motifs_release(systeme, arch)
            )
            self.assertIn(systeme, asset["name"])
            self.assertEqual(sommes["name"], "gitleaks_8.30.1_checksums.txt")

    def test_chaque_famille_pose_le_paquet(self):
        for famille in gl.todo_install.FAMILIES:
            etapes = security_tools.plan_paquets(
                gl.PAQUETS, famille=famille, plateforme="linux"
            )
            self.assertEqual(etapes[-1][-1], "gitleaks", famille)

    def test_disponibilite_du_paquet_par_famille(self):
        appels = []

        def executer(code):
            def lancer(commande):
                appels.append(commande)
                return code, ""

            return lancer

        for famille in gl.todo_install.FAMILIES:
            self.assertTrue(
                gl.paquet_disponible(
                    famille=famille, plateforme="linux", executer=executer(0)
                ),
                famille,
            )
            self.assertEqual(appels[-1][-1], "gitleaks")
            # Un gestionnaire qui ne trouve rien, ou ne répond pas.
            for code in (1, 100, 104, 127):
                self.assertFalse(
                    gl.paquet_disponible(
                        famille=famille,
                        plateforme="linux",
                        executer=executer(code),
                    ),
                    (famille, code),
                )
        self.assertEqual(appels[0], ["apt-cache", "show", "gitleaks"])
        self.assertTrue(gl.paquet_disponible(plateforme="darwin"))
        with patch.object(gl.todo_install, "family", lambda: None):
            self.assertFalse(
                gl.paquet_disponible(plateforme="linux", executer=executer(0))
            )

    def test_mise_a_jour_par_famille(self):
        self.assertEqual(
            gl.plan_mise_a_jour(famille="dnf", plateforme="linux"),
            [["sudo", "dnf", "upgrade", "-y", "gitleaks"]],
        )
        apt = gl.plan_mise_a_jour(famille="apt-get", plateforme="linux")
        self.assertEqual(apt[0], ["sudo", "apt-get", "update"])
        self.assertEqual(apt[-1][-1], "gitleaks")
        self.assertEqual(
            gl.plan_mise_a_jour(plateforme="darwin", which=lambda n: "/b"),
            [["brew", "upgrade", "gitleaks"]],
        )
        self.assertEqual(
            gl.plan_mise_a_jour(plateforme="darwin", which=lambda n: None),
            [],
        )

    def test_binaire_de_la_release(self):
        local = os.path.expanduser(security_tools.DOSSIER_LOCAL_BIN)
        self.assertTrue(
            gl.vient_d_une_release(os.path.join(local, "gitleaks"))
        )
        self.assertFalse(gl.vient_d_une_release("/usr/bin/gitleaks"))


class TestVersionEtCommande(unittest.TestCase):
    def test_version_lue(self):
        self.assertEqual(gl.lire_version("8.30.1\n"), (8, 30, 1))
        self.assertEqual(gl.lire_version("v8.18.4\n"), (8, 18, 4))
        self.assertIsNone(gl.lire_version("version is set by build process"))

    def test_la_frontiere_est_8_19_1(self):
        # 8.19.0 déclare git et dir, mais leur argument n'y fonctionne pas.
        self.assertEqual(gl.syntaxe((8, 19, 0)), gl.SYNTAXE_ANCIENNE)
        self.assertEqual(gl.syntaxe((8, 19, 1)), gl.SYNTAXE_MODERNE)
        self.assertEqual(gl.syntaxe((8, 30, 1)), gl.SYNTAXE_MODERNE)
        self.assertEqual(gl.syntaxe((9, 0)), gl.SYNTAXE_MODERNE)
        self.assertEqual(gl.syntaxe((8, 18, 4)), gl.SYNTAXE_ANCIENNE)
        self.assertEqual(gl.syntaxe((8, 16, 0)), gl.SYNTAXE_ANCIENNE)
        self.assertIsNone(gl.syntaxe((7, 6, 1)))

    def test_une_version_inconnue_prend_la_syntaxe_ancienne(self):
        self.assertEqual(gl.syntaxe(None), gl.SYNTAXE_ANCIENNE)
        commande = gl.commande_scan(gl.MODE_HISTORIQUE, "/r.json", None)
        self.assertEqual(commande[1], "detect")
        self.assertNotIn("--no-banner", commande)

    def _valeur(self, commande, drapeau):
        return commande[commande.index(drapeau) + 1]

    def _communs(self, commande):
        self.assertIn("--redact", commande)
        self.assertEqual(self._valeur(commande, "--report-format"), "json")
        self.assertEqual(self._valeur(commande, "--report-path"), "/r.json")
        self.assertEqual(
            self._valeur(commande, "--exit-code"), str(gl.CODE_FUITES)
        )

    def test_historique_des_deux_cotes(self):
        moderne = gl.commande_scan(gl.MODE_HISTORIQUE, "/r.json", (8, 19, 1))
        self.assertEqual(moderne[:2], ["gitleaks", "git"])
        self.assertEqual(moderne[-1], ".")
        self.assertIn("--no-banner", moderne)
        self._communs(moderne)
        ancienne = gl.commande_scan(gl.MODE_HISTORIQUE, "/r.json", (8, 18, 4))
        self.assertEqual(ancienne[:4], ["gitleaks", "detect", "--source", "."])
        self.assertNotIn("--no-git", ancienne)
        self._communs(ancienne)

    def test_fichiers_des_deux_cotes(self):
        moderne = gl.commande_scan(gl.MODE_FICHIERS, "/r.json", (8, 30, 1))
        self.assertEqual(moderne[:2], ["gitleaks", "dir"])
        self.assertEqual(moderne[-1], ".")
        ancienne = gl.commande_scan(gl.MODE_FICHIERS, "/r.json", (8, 16, 0))
        self.assertEqual(ancienne[1], "detect")
        self.assertIn("--no-git", ancienne)
        self._communs(ancienne)

    def test_index_par_git_seulement_a_partir_de_8_20(self):
        # De 8.19.1 à 8.19.3, `git --staged` parcourt tout l'historique.
        for version in ((8, 18, 0), (8, 19, 0), (8, 19, 1), (8, 19, 3)):
            commande = gl.commande_scan(gl.MODE_INDEXE, "/r.json", version)
            self.assertEqual(
                commande[:5],
                ["gitleaks", "protect", "--staged", "--source", "."],
                version,
            )
            self._communs(commande)
        for version in ((8, 20, 0), (8, 30, 1)):
            commande = gl.commande_scan(gl.MODE_INDEXE, "/r.json", version)
            self.assertEqual(commande[:3], ["gitleaks", "git", "--staged"])
            self.assertNotIn("--source", commande)
            self.assertEqual(commande[-1], ".")
            self._communs(commande)

    def test_sous_commandes_affichees(self):
        self.assertEqual(
            gl.sous_commandes((8, 30, 1)), ["git", "dir", "git --staged"]
        )
        self.assertEqual(
            gl.sous_commandes((8, 19, 2)), ["git", "dir", "protect --staged"]
        )
        self.assertEqual(
            gl.sous_commandes((8, 16, 0)),
            ["detect", "detect --no-git", "protect --staged"],
        )
        self.assertEqual(gl.sous_commandes((7, 6, 1)), [])

    def test_erreur_tue_avant_8_18_2(self):
        for version in (None, (8, 16, 0), (8, 18, 1)):
            self.assertTrue(gl.peut_taire_une_erreur(version), version)
        for version in ((8, 18, 2), (8, 19, 0), (8, 30, 1), (7, 6, 1)):
            self.assertFalse(gl.peut_taire_une_erreur(version), version)

    def test_erreur_lue_dans_le_journal(self):
        couleur = "\x1b[90m3:04AM\x1b[0m \x1b[1m\x1b[31mERR\x1b[0m\x1b[0m x"
        self.assertTrue(gl.erreur_journalisee(couleur))
        self.assertTrue(gl.erreur_journalisee("3:04AM FTL fatal fictif"))
        self.assertFalse(gl.erreur_journalisee("3:04AM INF no leaks found"))
        self.assertFalse(gl.erreur_journalisee("3:04AM WRN ERRATUM fictif"))
        self.assertFalse(gl.erreur_journalisee(""))
        self.assertEqual(gl.dernieres_lignes("a\n\nb\nc\n", nombre=2), "b\nc")

    def test_la_banniere_n_existe_qu_a_partir_de_8_13(self):
        self.assertNotIn(
            "--no-banner",
            gl.commande_scan(gl.MODE_HISTORIQUE, "/r.json", (8, 12, 0)),
        )
        self.assertIn(
            "--no-banner",
            gl.commande_scan(gl.MODE_HISTORIQUE, "/r.json", (8, 13, 0)),
        )

    def test_les_options_git_log_tiennent_en_un_argument(self):
        opts = gl.options_historique(50)
        self.assertEqual(opts, "--all --full-history --max-count=50")
        self.assertEqual(gl.options_historique(0), "")
        with self.assertRaises(ValueError):
            gl.options_historique(-1)
        for version in ((8, 16, 0), (8, 30, 1)):
            commande = gl.commande_scan(
                gl.MODE_HISTORIQUE, "/r.json", version, log_opts=opts
            )
            self.assertIn(f"--log-opts={opts}", commande)
            self.assertNotIn("--log-opts", commande)

    def test_options_git_log_refusees_hors_historique_ou_trop_tot(self):
        for mode, version in (
            (gl.MODE_FICHIERS, (8, 30, 1)),
            (gl.MODE_INDEXE, (8, 30, 1)),
            (gl.MODE_HISTORIQUE, (8, 15, 0)),
            (gl.MODE_HISTORIQUE, None),
        ):
            with self.assertRaises(ValueError, msg=(mode, version)):
                gl.commande_scan(
                    mode, "/r.json", version, log_opts="--max-count=1"
                )

    def test_refus_sous_8_et_mode_inconnu(self):
        with self.assertRaises(ValueError):
            gl.commande_scan(gl.MODE_HISTORIQUE, "/r.json", (7, 6, 1))
        with self.assertRaises(ValueError):
            gl.commande_scan("stdin", "/r.json", (8, 30, 1))

    def test_le_chemin_du_binaire_et_la_source_sont_repris(self):
        commande = gl.commande_scan(
            gl.MODE_FICHIERS,
            "/r.json",
            (8, 30, 1),
            source="cle.pem",
            gitleaks="/opt/gitleaks",
        )
        self.assertEqual(commande[0], "/opt/gitleaks")
        self.assertEqual(commande[-1], "cle.pem")

    def test_codes_de_sortie(self):
        self.assertEqual(gl.issue(0, False), gl.ETAT_PROPRE)
        self.assertEqual(gl.issue(gl.CODE_FUITES, True), gl.ETAT_FUITES)
        self.assertEqual(gl.issue(gl.CODE_FUITES, False), gl.ETAT_ECHEC)
        self.assertEqual(gl.issue(1, True), gl.ETAT_PARTIEL)
        self.assertEqual(gl.issue(1, False), gl.ETAT_ECHEC)
        self.assertEqual(gl.issue(126, False), gl.ETAT_ECHEC)

    def test_une_erreur_au_journal_rend_le_scan_partiel(self):
        self.assertEqual(gl.issue(0, True, True), gl.ETAT_PARTIEL)
        self.assertEqual(gl.issue(0, False, True), gl.ETAT_ECHEC)
        self.assertEqual(gl.issue(gl.CODE_FUITES, True, True), gl.ETAT_PARTIEL)
        self.assertEqual(gl.issue(1, True, True), gl.ETAT_PARTIEL)


class TestCibles(unittest.TestCase):
    def test_project_list(self):
        texte = (
            "addons/OCA_server-tools\n\n# commentaire\n"
            "odoo18.0/odoo\n/absolu/refuse\n../dehors\naddons/../x\n"
            "addons/OCA_server-tools\n  doc/fictif  \n"
        )
        self.assertEqual(
            gl.depots_project_list(texte),
            ["addons/OCA_server-tools", "odoo18.0/odoo", "doc/fictif"],
        )

    def test_cible_dossier_ou_fichier(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        os.makedirs(os.path.join(tmp, "depot"))
        with open(os.path.join(tmp, "depot", "cle.pem"), "w") as f:
            f.write("x")
        self.assertEqual(
            gl.cible("depot", tmp),
            {
                "chemin": "depot",
                "dossier": os.path.join(tmp, "depot"),
                "source": ".",
            },
        )
        fichier = gl.cible("depot/cle.pem", tmp)
        self.assertEqual(fichier["dossier"], os.path.join(tmp, "depot"))
        self.assertEqual(fichier["source"], "cle.pem")

    def test_noms_de_rapport(self):
        self.assertEqual(gl.nom_rapport(1, "."), "001_erplibre.json")
        self.assertEqual(
            gl.nom_rapport(12, "addons/OCA_x"), "012_addons_OCA_x.json"
        )


class TestRapport(unittest.TestCase):
    def test_rien_ne_derive_du_secret(self):
        propre = gl.assainir(RAPPORT)
        texte = json.dumps(propre)
        self.assertNotIn(SECRET, texte)
        self.assertNotIn(COURRIEL, texte)
        self.assertNotIn("forge-fictive", texte)
        for cle in ("Secret", "Match", "Line", "Email", "Link", "Message"):
            self.assertNotIn(cle, propre[0])
        self.assertEqual(propre[0]["Fingerprint"], RAPPORT[0]["Fingerprint"])
        self.assertEqual(gl.assainir({"pas": "une liste"}), [])
        self.assertEqual(gl.assainir(None), [])

    def test_empreinte_recalculee_en_repli(self):
        avec = constat_brut("r", "a.py", 4, Fingerprint="")
        self.assertEqual(gl.empreinte_de(avec), f"{COMMIT_A}:a.py:r:4")
        sans = constat_brut("r", "a.py", 4, Fingerprint="", Commit="")
        self.assertEqual(gl.empreinte_de(sans), "a.py:r:4")

    def test_resume_et_filtre(self):
        constats = gl.constats_depuis(RAPPORT, "addons/OCA_x")
        groupes = gl.resume(constats)
        self.assertEqual(groupes["regles"][0], ("generic-api-key", 2))
        self.assertEqual(groupes["depots"], [("addons/OCA_x", 3)])
        self.assertIn(("addons/OCA_x/conf/cle.pem", 1), groupes["fichiers"])
        self.assertEqual(len(gl.filtrer(constats, "GENERIC")), 2)
        self.assertEqual(len(gl.filtrer(constats, "conf/")), 2)
        self.assertEqual(len(gl.filtrer(constats, "oca_x")), 3)
        self.assertEqual(len(gl.filtrer(constats, "")), 3)
        self.assertEqual(gl.filtrer(constats, "aucun"), [])

    def test_comparaison_par_empreinte(self):
        ancien = gl.constats_depuis(RAPPORT, ".")
        nouveau = gl.constats_depuis(
            RAPPORT[1:] + [constat_brut("jwt", "web/app.js", 7)], "."
        )
        ecart = gl.comparer(ancien, nouveau)
        self.assertEqual([c.regle for c in ecart["apparus"]], ["jwt"])
        self.assertEqual(
            [c.fichier for c in ecart["resolus"]], ["conf/exemple.cfg"]
        )
        # La même empreinte dans un autre dépôt est un autre constat.
        ailleurs = gl.constats_depuis(RAPPORT, "addons/OCA_x")
        self.assertEqual(len(gl.comparer(ancien, ailleurs)["apparus"]), 3)

    def test_gitleaksignore_sans_doublon(self):
        empreinte = RAPPORT[0]["Fingerprint"]
        texte, ajoutee = gl.ajouter_ignore("", empreinte)
        self.assertEqual((texte, ajoutee), (f"{empreinte}\n", True))
        self.assertEqual(gl.ajouter_ignore(texte, empreinte)[1], False)
        self.assertEqual(
            gl.ajouter_ignore(f"# note\n  {empreinte}  ", empreinte)[1],
            False,
        )
        texte, _ = gl.ajouter_ignore("# note", "a.py:r:1")
        self.assertEqual(texte, "# note\na.py:r:1\n")
        for invalide in ("", "# x", "a\nb", " a.py:r:1"):
            with self.assertRaises(ValueError, msg=invalide):
                gl.ajouter_ignore("", invalide)

    def test_champs_nuls_du_rapport(self):
        (constat,) = gl.constats_depuis(
            [{"RuleID": None, "File": None, "StartLine": "x"}], None
        )
        self.assertEqual(
            (constat.depot, constat.regle, constat.fichier), ("", "", "")
        )
        self.assertEqual(constat.empreinte, "::0")
        self.assertEqual(gl.constats_depuis(None, "."), [])

    def _manifeste_sur_disque(self, contenu):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(tmp, gl.NOM_MANIFESTE), "w") as f:
            json.dump(contenu, f)
        return tmp

    def test_manifeste_bizarre(self):
        for contenu in ({"depots": None}, {"mode": "git"}, ["x"], None):
            with self.assertRaises(ValueError, msg=contenu):
                gl.Execution.lire(self._manifeste_sur_disque(contenu))
        dossier = self._manifeste_sur_disque(
            {"depots": ["x", None, 3, {"chemin": ".", "rapport": "absent"}]}
        )
        execution = gl.Execution.lire(dossier)
        self.assertEqual(
            execution.depots, [{"chemin": ".", "rapport": "absent"}]
        )
        self.assertEqual(execution.illisibles, ["."])
        self.assertTrue(execution.complet)
        self.assertEqual(execution.log_opts, "")

    def _execution(self, chemins=(".",), mode=gl.MODE_HISTORIQUE, **autres):
        return gl.Execution(
            gl.manifeste(
                mode, (8, 30, 1), [{"chemin": c} for c in chemins], **autres
            ),
            [],
        )

    def test_avertissements_de_comparaison(self):
        self.assertEqual(
            gl.avertissements_comparaison(
                self._execution(), self._execution()
            ),
            [],
        )
        for ancien, nouveau in (
            (self._execution(), self._execution(mode=gl.MODE_FICHIERS)),
            (self._execution(log_opts="--max-count=5"), self._execution()),
            (
                self._execution(log_opts="--max-count=5"),
                self._execution(log_opts="--max-count=5"),
            ),
            (self._execution(), self._execution(chemins=(".", "a/b"))),
            (self._execution(), self._execution(complet=False)),
        ):
            self.assertEqual(
                len(gl.avertissements_comparaison(ancien, nouveau)), 1
            )

    def test_config_imposee(self):
        self.assertEqual(gl.variables_config({}), [])
        self.assertEqual(
            gl.variables_config(
                {"GITLEAKS_CONFIG": "/r.toml", "GITLEAKS_CONFIG_TOML": ""}
            ),
            ["GITLEAKS_CONFIG"],
        )
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        une = {"chemin": "d", "dossier": tmp, "source": "."}
        self.assertFalse(gl.config_du_depot(une))
        with open(os.path.join(tmp, gl.NOM_CONFIG), "w") as f:
            f.write("[allowlist]\n")
        self.assertTrue(gl.config_du_depot(une))
        # Une source fichier ne lit pas de .gitleaks.toml.
        self.assertFalse(gl.config_du_depot(dict(une, source="cle.pem")))

    def test_refus_d_un_lien_ou_d_un_fichier_special(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        fichier = os.path.join(tmp, gl.NOM_IGNORE)
        self.assertIsNone(gl.refus_ignore(fichier))
        with open(fichier, "w") as f:
            f.write("")
        self.assertIsNone(gl.refus_ignore(fichier))
        lien = os.path.join(tmp, "lien")
        os.symlink(fichier, lien)
        self.assertIn(lien, gl.refus_ignore(lien))
        tube = os.path.join(tmp, "tube")
        os.mkfifo(tube)
        self.assertIn(tube, gl.refus_ignore(tube))
        self.assertIsNotNone(gl.refus_ignore(tmp))

    def test_markdown(self):
        execution = gl.Execution(
            gl.manifeste(
                gl.MODE_HISTORIQUE,
                (8, 30, 1),
                [
                    {"chemin": ".", "etat": gl.ETAT_FUITES},
                    {"chemin": "addons/OCA_y", "etat": gl.ETAT_ECHEC},
                ],
                maintenant=datetime.datetime(2026, 1, 2, 3, 4, 5),
            ),
            gl.constats_depuis(RAPPORT, "."),
            dossier="/x/20260102-030405_git-erplibre",
        )
        texte = gl.en_markdown(execution)
        self.assertNotIn(SECRET, texte)
        self.assertNotIn(COURRIEL, texte)
        self.assertNotIn("Autrice", texte)
        self.assertIn("8.30.1", texte)
        self.assertIn("addons/OCA_y", texte)
        self.assertIn("| generic-api-key | 2 |", texte)
        self.assertIn(f"`{RAPPORT[2]['Fingerprint']}`", texte)

    def test_markdown_dit_fenetre_interruption_et_regles(self):
        execution = gl.Execution(
            gl.manifeste(
                gl.MODE_HISTORIQUE,
                (8, 30, 1),
                [{"chemin": "addons/OCA_y", "config_depot": True}],
                log_opts="--all --full-history --max-count=7",
                complet=False,
                config_env=["GITLEAKS_CONFIG"],
            ),
            [],
            dossier="/x/20260102-030405_git-all-repos",
        )
        texte = gl.en_markdown(execution)
        self.assertIn("--max-count=7", texte)
        self.assertIn(
            gl.t(
                "Scan interrupted: only the targets listed here were scanned."
            ),
            texte,
        )
        self.assertIn("GITLEAKS_CONFIG", texte)
        self.assertIn("- addons/OCA_y", texte)


class _Menu(gl.GitleaksMenuMixin):
    def __init__(self, lanceur, journal="erreur fictive"):
        self.lanceur = lanceur
        self.journal = journal
        self.executes = []
        self.captures = 0

    def _gitleaks_lancer(self, commande, dossier):
        return self.lanceur(commande, dossier)

    def _gitleaks_capturer(self, commande, dossier):
        self.captures += 1
        return self.lanceur(commande, dossier), self.journal

    def execute(self, *args, **kwargs):
        self.executes.append(args)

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
        self.racine = os.path.join(self.tmp, "erplibre")
        os.makedirs(os.path.join(self.racine, ".git"))
        self.commandes = []
        self.version = "8.30.1\n"
        for cible, valeur in (
            ("racine", lambda: self.racine),
            ("binaire", lambda nom, **k: "/usr/bin/gitleaks"),
            ("sortie", lambda commande, timeout=60: (0, self.version)),
        ):
            patcher = patch.object(security_tools, cible, valeur)
            patcher.start()
            self.addCleanup(patcher.stop)
        base = os.path.join(self.tmp, "rapports")
        patcher = patch.object(
            security_tools,
            "dossier_rapports",
            lambda outil, base=None: os.path.join(
                os.path.join(self.tmp, "rapports"), outil
            ),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.base = base

    def _lanceur(self, rapport=RAPPORT, code=gl.CODE_FUITES):
        def lancer(commande, dossier):
            self.commandes.append((commande, dossier))
            if rapport is not None:
                chemin = commande[commande.index("--report-path") + 1]
                with open(chemin, "w") as f:
                    json.dump(rapport, f)
                os.chmod(chemin, 0o644)
            return code

        return lancer

    def _executer(
        self, methode, *args, lanceur=None, reponses=(), journal=None
    ):
        menu = _Menu(lanceur or self._lanceur())
        if journal is not None:
            menu.journal = journal
        self.menu = menu
        sortie = io.StringIO()
        with patch("builtins.input", side_effect=list(reponses)):
            with redirect_stdout(sortie):
                getattr(menu, methode)(*args)
        return sortie.getvalue()

    def _executions(self):
        return security_tools.executions_connues(gl.OUTIL, gl.NOM_MANIFESTE)

    def test_un_scan_est_range_assaini_et_resume(self):
        texte = self._executer(
            "execute_gitleaks_scan_erplibre", gl.MODE_HISTORIQUE
        )
        (dossier,) = self._executions()
        commande, cwd = self.commandes[0]
        self.assertEqual(cwd, self.racine)
        self.assertEqual(commande[1], "git")
        rapport = os.path.join(dossier, "001_erplibre.json")
        self.assertEqual(stat.S_IMODE(os.stat(rapport).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(dossier).st_mode), 0o700)
        with open(rapport) as f:
            contenu = f.read()
        self.assertNotIn(SECRET, contenu)
        self.assertNotIn(COURRIEL, contenu)
        self.assertNotIn(SECRET, texte)
        self.assertNotIn(COURRIEL, texte)
        self.assertIn("generic-api-key", texte)
        manifeste = security_tools.lire_json(
            os.path.join(dossier, gl.NOM_MANIFESTE)
        )
        self.assertEqual(manifeste["version"], "8.30.1")
        self.assertEqual(manifeste["depots"][0]["etat"], gl.ETAT_FUITES)

    def test_ancienne_version_ancienne_commande(self):
        self.version = "v8.16.0\n"
        self._executer("execute_gitleaks_scan_erplibre", gl.MODE_FICHIERS)
        commande, _ = self.commandes[0]
        self.assertEqual(commande[1], "detect")
        self.assertIn("--no-git", commande)

    def test_ancien_index_qui_tait_son_erreur_est_partiel(self):
        self.version = "v8.16.0\n"
        texte = self._executer(
            "execute_gitleaks_scan_staged",
            lanceur=self._lanceur(rapport=[], code=0),
            reponses=[""],
            journal="3:04AM \x1b[31mERR\x1b[0m git diff fictif\n",
        )
        self.assertEqual(self.menu.captures, 1)
        commande, cwd = self.commandes[0]
        self.assertEqual(commande[1:3], ["protect", "--staged"])
        self.assertEqual(cwd, self.racine)
        self.assertIn("git diff fictif", texte)
        (dossier,) = self._executions()
        (entree,) = gl.Execution.lire(dossier).depots
        self.assertEqual(entree["etat"], gl.ETAT_PARTIEL)
        self.assertIn("git diff fictif", entree["erreur"])

    def test_un_index_recent_tourne_au_terminal(self):
        self.version = "8.20.0\n"
        self._executer(
            "execute_gitleaks_scan_staged",
            lanceur=self._lanceur(rapport=[], code=0),
            reponses=[""],
        )
        self.assertEqual(self.menu.captures, 0)
        commande, _ = self.commandes[0]
        self.assertEqual(commande[1:3], ["git", "--staged"])
        (dossier,) = self._executions()
        (entree,) = gl.Execution.lire(dossier).depots
        self.assertEqual(entree["etat"], gl.ETAT_PROPRE)

    def test_un_rapport_null_est_un_scan_propre(self):
        def lancer(commande, dossier):
            chemin = commande[commande.index("--report-path") + 1]
            with open(chemin, "w") as f:
                f.write("null\n")
            return 0

        self._executer(
            "execute_gitleaks_scan_erplibre",
            gl.MODE_HISTORIQUE,
            lanceur=lancer,
        )
        (dossier,) = self._executions()
        execution = gl.Execution.lire(dossier)
        self.assertEqual(execution.constats, [])
        self.assertEqual(execution.depots[0]["etat"], gl.ETAT_PROPRE)
        with open(os.path.join(dossier, "001_erplibre.json")) as f:
            self.assertEqual(json.load(f), [])

    def test_un_gitleaks_toml_du_depot_est_signale(self):
        with open(os.path.join(self.racine, gl.NOM_CONFIG), "w") as f:
            f.write("[allowlist]\n")
        with patch.dict(os.environ, {"GITLEAKS_CONFIG": ""}):
            texte = self._executer(
                "execute_gitleaks_scan_erplibre", gl.MODE_HISTORIQUE
            )
        self.assertIn(gl.t("Targets with their own .gitleaks.toml"), texte)
        (dossier,) = self._executions()
        execution = gl.Execution.lire(dossier)
        self.assertEqual(execution.configs_depots, ["."])
        self.assertEqual(execution.config_env, [])

    def test_un_echec_sans_rapport_ne_laisse_pas_de_dossier(self):
        self._executer(
            "execute_gitleaks_scan_erplibre",
            gl.MODE_HISTORIQUE,
            lanceur=self._lanceur(rapport=None, code=1),
        )
        self.assertEqual(self._executions(), [])

    def test_un_scan_propre_sans_rapport_est_garde_vide(self):
        self._executer(
            "execute_gitleaks_scan_erplibre",
            gl.MODE_HISTORIQUE,
            lanceur=self._lanceur(rapport=None, code=0),
        )
        (dossier,) = self._executions()
        self.assertEqual(gl.Execution.lire(dossier).constats, [])

    def test_series_7_refusee(self):
        self.version = "v7.6.1\n"
        self._executer("execute_gitleaks_scan_erplibre", gl.MODE_HISTORIQUE)
        self.assertEqual(self.commandes, [])

    def test_tous_les_depots_continuent_apres_une_erreur(self):
        os.makedirs(os.path.join(self.racine, ".repo"))
        for depot in ("addons/OCA_a", "addons/OCA_b"):
            os.makedirs(os.path.join(self.racine, depot))
        with open(os.path.join(self.racine, gl.PROJECT_LIST), "w") as f:
            f.write("addons/OCA_a\naddons/OCA_absent\naddons/OCA_b\n")
        appels = []

        def lancer(commande, dossier):
            appels.append(dossier)
            if dossier.endswith("OCA_a"):
                return 1
            return self._lanceur()(commande, dossier)

        texte = self._executer(
            "execute_gitleaks_scan_all",
            lanceur=lancer,
            reponses=["1", "20", ""],
        )
        self.assertEqual(len(appels), 2)
        self.assertIn("[2/2] addons/OCA_b", texte)
        self.assertIn("erreur fictive", texte)
        (dossier,) = self._executions()
        execution = gl.Execution.lire(dossier)
        self.assertEqual(
            [d["etat"] for d in execution.depots],
            [gl.ETAT_ECHEC, gl.ETAT_FUITES],
        )
        self.assertEqual(len(execution.constats), 3)
        commande, _ = self.commandes[0]
        self.assertIn(
            "--log-opts=--all --full-history --max-count=20", commande
        )

    def _depots(self, *noms):
        os.makedirs(os.path.join(self.racine, ".repo"))
        for depot in noms:
            os.makedirs(os.path.join(self.racine, depot))
        with open(os.path.join(self.racine, gl.PROJECT_LIST), "w") as f:
            f.write("".join(f"{d}\n" for d in noms))

    def test_ctrl_c_garde_les_depots_deja_scannes(self):
        self._depots("addons/OCA_a", "addons/OCA_b")

        def lancer(commande, dossier):
            if dossier.endswith("OCA_b"):
                raise KeyboardInterrupt
            return self._lanceur()(commande, dossier)

        with self.assertRaises(KeyboardInterrupt):
            self._executer(
                "execute_gitleaks_scan_all",
                lanceur=lancer,
                reponses=["1", "", ""],
            )
        (dossier,) = self._executions()
        execution = gl.Execution.lire(dossier)
        self.assertFalse(execution.complet)
        self.assertEqual(
            [d["chemin"] for d in execution.depots], ["addons/OCA_a"]
        )
        self.assertEqual(len(execution.constats), 3)

    def test_ctrl_c_avant_toute_cible_ne_laisse_rien(self):
        def lancer(commande, dossier):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self._executer(
                "execute_gitleaks_scan_erplibre",
                gl.MODE_HISTORIQUE,
                lanceur=lancer,
            )
        self.assertEqual(os.listdir(os.path.join(self.base, gl.OUTIL)), [])

    def test_comparer_deux_fenetres_bornees_avertit(self):
        self._depots("addons/OCA_a")
        self._executer("execute_gitleaks_scan_all", reponses=["1", "5", ""])
        with patch.object(
            security_tools,
            "nom_dossier",
            lambda suffixe, maintenant=None: f"99999999-999999_{suffixe}",
        ):
            self._executer(
                "execute_gitleaks_scan_all", reponses=["1", "5", ""]
            )
        manifeste = security_tools.lire_json(
            os.path.join(self._executions()[0], gl.NOM_MANIFESTE)
        )
        self.assertEqual(
            manifeste["log_opts"], "--all --full-history --max-count=5"
        )
        self.assertTrue(manifeste["complet"])
        texte = self._executer("execute_gitleaks_compare", reponses=["", ""])
        self.assertIn("⚠", texte)
        self.assertIn(
            gl.t(
                "At least one scan reads only the last commits: a finding"
                " whose commit left that window shows as resolved, yet stays"
                " in the history."
            ),
            texte,
        )

    def test_index_refuse_hors_depot(self):
        os.makedirs(os.path.join(self.tmp, "pas-un-depot"))
        texte = self._executer(
            "execute_gitleaks_scan_staged",
            reponses=[os.path.join(self.tmp, "pas-un-depot")],
        )
        self.assertEqual(self.commandes, [])
        self.assertIn(gl.t("Not a git repository:"), texte)

    def test_chemin_absent_refuse(self):
        texte = self._executer(
            "execute_gitleaks_scan_path",
            reponses=[os.path.join(self.tmp, "absent")],
        )
        self.assertEqual(self.commandes, [])
        self.assertIn(gl.t("Path not found:"), texte)

    def test_faux_positif_ajoute_une_seule_fois(self):
        self._executer("execute_gitleaks_scan_erplibre", gl.MODE_HISTORIQUE)
        ignore = os.path.join(self.racine, gl.NOM_IGNORE)
        reponses = ["", "pem", "", "o"]
        texte = self._executer("execute_gitleaks_ignore", reponses=reponses)
        self.assertIn(ignore, texte)
        with open(ignore) as f:
            self.assertEqual(f.read(), RAPPORT[2]["Fingerprint"] + "\n")
        texte = self._executer("execute_gitleaks_ignore", reponses=reponses)
        self.assertIn(gl.t("Already in"), texte)
        with open(ignore) as f:
            self.assertEqual(f.read().count("\n"), 1)

    def test_faux_positif_refuse_un_lien(self):
        self._executer("execute_gitleaks_scan_erplibre", gl.MODE_HISTORIQUE)
        ailleurs = os.path.join(self.tmp, "profil-fictif")
        with open(ailleurs, "w") as f:
            f.write("contenu fictif\n")
        os.symlink(ailleurs, os.path.join(self.racine, gl.NOM_IGNORE))
        texte = self._executer(
            "execute_gitleaks_ignore", reponses=["", "", "1", "o"]
        )
        self.assertIn(
            gl.t("%s is a symbolic link: it is left untouched.")
            % os.path.join(self.racine, gl.NOM_IGNORE),
            texte,
        )
        with open(ailleurs) as f:
            self.assertEqual(f.read(), "contenu fictif\n")

    def test_faux_positif_refuse_ne_touche_rien(self):
        self._executer("execute_gitleaks_scan_erplibre", gl.MODE_HISTORIQUE)
        self._executer("execute_gitleaks_ignore", reponses=["", "", "1", "n"])
        self.assertFalse(
            os.path.exists(os.path.join(self.racine, gl.NOM_IGNORE))
        )

    def test_comparer_et_exporter(self):
        texte = self._executer("execute_gitleaks_compare")
        self.assertIn(gl.t("Two scans are needed to compare."), texte)
        self._executer("execute_gitleaks_scan_erplibre", gl.MODE_HISTORIQUE)
        with patch.object(
            security_tools,
            "nom_dossier",
            lambda suffixe, maintenant=None: f"99999999-999999_{suffixe}",
        ):
            self._executer(
                "execute_gitleaks_scan_erplibre",
                gl.MODE_HISTORIQUE,
                lanceur=self._lanceur(rapport=RAPPORT[1:]),
            )
        texte = self._executer("execute_gitleaks_compare", reponses=["", ""])
        self.assertIn(f"{gl.t('Resolved findings')} (1)", texte)
        self.assertIn("conf/exemple.cfg", texte)
        self._executer("execute_gitleaks_export", reponses=[""])
        markdown = os.path.join(self._executions()[0], gl.NOM_MARKDOWN)
        self.assertEqual(stat.S_IMODE(os.stat(markdown).st_mode), 0o600)
        with open(markdown) as f:
            self.assertNotIn(SECRET, f.read())


class TestInstallationAuMenu(unittest.TestCase):
    """Le dialogue d'installation, sans gestionnaire ni réseau : la release
    et ask_and_install sont remplacés par des enregistreurs."""

    def setUp(self):
        self.releases = []
        self.paquets = []
        self.chemin = None
        self.disponible = False
        for objet, nom, valeur in (
            (security_tools, "binaire", lambda nom, **k: self.chemin),
            (security_tools, "sortie", lambda c, timeout=60: (0, "8.30.1\n")),
            (security_tools, "systeme_et_arch", lambda: ("linux", "amd64")),
            (gl, "paquet_disponible", lambda: self.disponible),
            (gl.todo_install, "family", lambda: "pacman"),
            (gl.todo_install, "ask_and_install", self._ask_and_install),
            (
                gl.GitleaksMenuMixin,
                "_secu_installer_release",
                self._release,
            ),
        ):
            patcher = patch.object(objet, nom, valeur)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _ask_and_install(self, execute, etapes, question, is_yes):
        self.paquets.append(etapes)

    def _release(self, installation, cible):
        self.releases.append((installation, cible))
        return None

    def _executer(self, methode, reponses=()):
        menu = _Menu(lambda commande, dossier: 0)
        sortie = io.StringIO()
        with patch("builtins.input", side_effect=list(reponses)):
            with redirect_stdout(sortie):
                getattr(menu, methode)()
        return sortie.getvalue()

    def test_sans_paquet_la_release_sans_sudo(self):
        texte = self._executer("execute_gitleaks_install")
        self.assertEqual(self.paquets, [])
        ((installation, cible),) = self.releases
        self.assertIs(installation, gl.INSTALLATION_SANS_PAQUET)
        self.assertEqual(cible, ("linux", "amd64"))
        self.assertIn(
            gl.t("The package manager offers no gitleaks package here."),
            texte,
        )

    def test_avec_paquet_le_gestionnaire(self):
        self.disponible = True
        self._executer("execute_gitleaks_install")
        self.assertEqual(self.releases, [])
        (etapes,) = self.paquets
        self.assertEqual(etapes[-1][-1], "gitleaks")
        self.assertIn("pacman", etapes[-1])

    def test_un_binaire_de_release_se_met_a_jour_par_la_release(self):
        self.chemin = os.path.join(
            os.path.expanduser(security_tools.DOSSIER_LOCAL_BIN), "gitleaks"
        )
        self.disponible = True
        self._executer("execute_gitleaks_install")
        self.assertEqual(self.paquets, [])
        ((installation, _),) = self.releases
        self.assertIs(installation, gl.INSTALLATION)

    def test_un_binaire_systeme_sans_paquet_n_est_pas_touche(self):
        self.chemin = "/usr/bin/gitleaks"
        texte = self._executer("execute_gitleaks_install")
        self.assertEqual((self.paquets, self.releases), ([], []))
        self.assertIn(
            gl.t("Update Gitleaks from where it was installed."), texte
        )

    def test_un_binaire_systeme_avec_paquet_se_met_a_jour(self):
        self.chemin = "/usr/bin/gitleaks"
        self.disponible = True
        self._executer("execute_gitleaks_install")
        (etapes,) = self.paquets
        self.assertEqual(etapes[-1][-1], "gitleaks")

    def test_etat(self):
        texte = self._executer("execute_gitleaks_status")
        self.assertIn(gl.t("%s is not installed.") % "Gitleaks", texte)
        self.chemin = "/usr/bin/gitleaks"
        texte = self._executer("execute_gitleaks_status")
        self.assertIn("/usr/bin/gitleaks", texte)
        self.assertIn("git, dir, git --staged", texte)


class TestLancement(unittest.TestCase):
    """Le vrai code de lancement, subprocess remplacé."""

    def test_au_terminal_dans_le_dossier_scanne(self):
        from script.todo import todo_journal

        appels = []

        def lancer(commande, **kwargs):
            appels.append((commande, kwargs))
            return subprocess.CompletedProcess(commande, gl.CODE_FUITES)

        menu = _Menu(None)
        with patch.object(todo_journal, "lancer_au_terminal", lancer):
            code = gl.GitleaksMenuMixin._gitleaks_lancer(
                menu, ["gitleaks", "git"], "/depot-gitleaks-invente"
            )
        self.assertEqual(code, gl.CODE_FUITES)
        self.assertEqual(
            appels, [(["gitleaks", "git"], {"cwd": "/depot-gitleaks-invente"})]
        )

        def echoue(commande, **kwargs):
            raise FileNotFoundError("gitleaks")

        sortie = io.StringIO()
        with patch.object(todo_journal, "lancer_au_terminal", echoue):
            with redirect_stdout(sortie):
                code = gl.GitleaksMenuMixin._gitleaks_lancer(
                    menu, ["gitleaks"], "/depot-gitleaks-invente"
                )
        self.assertEqual(code, 127)

    def test_capture_sans_entree_dans_le_dossier_scanne(self):
        appels = []

        def run(commande, **kwargs):
            appels.append(kwargs)
            return subprocess.CompletedProcess(
                commande, 1, stdout="fin\n", stderr="3:04AM ERR fictif\n"
            )

        with patch.object(gl.subprocess, "run", run):
            code, journal = gl.GitleaksMenuMixin._gitleaks_capturer(
                ["gitleaks", "git"], "/depot-gitleaks-invente"
            )
        self.assertEqual(code, 1)
        self.assertEqual(journal, "3:04AM ERR fictif\nfin\n")
        (kwargs,) = appels
        self.assertEqual(kwargs["cwd"], "/depot-gitleaks-invente")
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertTrue(kwargs["capture_output"])

        def echoue(commande, **kwargs):
            raise OSError("gitleaks absent")

        with patch.object(gl.subprocess, "run", echoue):
            self.assertEqual(
                gl.GitleaksMenuMixin._gitleaks_capturer(["gitleaks"], "/"),
                (127, "gitleaks absent"),
            )


class TestTableauDeBord(unittest.TestCase):
    """`resume_tableau_de_bord` sur des scans rangés dans une base
    temporaire : seul le plus récent compte, et rien n'y porte le secret."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def _ranger(self, cibles, jour, complet=True):
        """Range un scan ; `cibles` : [(chemin, état, rapport brut ou
        None)]."""
        dossier = gl.security_tools.creer_dossier(
            gl.OUTIL,
            "git-fictif",
            base=self.tmp,
            maintenant=datetime.datetime(2026, 1, jour, 3, 4, 5),
        )
        depots = []
        for numero, (chemin, etat, brut) in enumerate(cibles, 1):
            nom = gl.nom_rapport(numero, chemin)
            if brut is not None:
                gl.security_tools.ecrire_prive(
                    os.path.join(dossier, nom), json.dumps(brut)
                )
            depots.append(
                {"chemin": chemin, "rapport": nom, "etat": etat, "code": 1}
            )
        gl.security_tools.ecrire_prive(
            os.path.join(dossier, gl.NOM_MANIFESTE),
            json.dumps(
                gl.manifeste(
                    gl.MODE_HISTORIQUE,
                    (8, 30, 1),
                    depots,
                    complet=complet,
                )
            ),
        )
        return dossier

    def test_sans_scan(self):
        ligne = gl.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], gl.security_tools.ETAT_JAMAIS)
        self.assertEqual(ligne["cle"], gl.OUTIL)

    def test_des_constats_rendent_critique_sans_le_secret(self):
        dossier = self._ranger([(".", gl.ETAT_FUITES, RAPPORT)], 2)
        ligne = gl.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], gl.security_tools.ETAT_CRITIQUE)
        self.assertEqual(ligne["dossier"], dossier)
        self.assertEqual(ligne["date"], "2026-01-02 03:04")
        self.assertTrue(ligne["titre"].startswith("3 "))
        self.assertIn("generic-api-key", "\n".join(ligne["details"]))
        texte = json.dumps(ligne, ensure_ascii=False)
        self.assertNotIn(SECRET, texte)
        self.assertNotIn(COURRIEL, texte)

    def test_le_plus_recent_seul_compte(self):
        self._ranger([(".", gl.ETAT_FUITES, RAPPORT)], 2)
        self._ranger([(".", gl.ETAT_PROPRE, [])], 3)
        ligne = gl.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], gl.security_tools.ETAT_OK)

    def test_un_scan_qui_n_a_pas_tout_lu(self):
        for cibles, complet in (
            ([(".", gl.ETAT_PARTIEL, [])], True),
            ([(".", gl.ETAT_ECHEC, None)], True),
            ([(".", gl.ETAT_PROPRE, [])], False),
            ([(".", gl.ETAT_PROPRE, None)], True),
        ):
            shutil.rmtree(self.tmp)
            os.makedirs(self.tmp)
            self._ranger(cibles, 2, complet=complet)
            ligne = gl.resume_tableau_de_bord(base=self.tmp)
            self.assertEqual(
                ligne["etat"],
                gl.security_tools.ETAT_ATTENTION,
                (cibles, complet),
            )

    def test_un_manifeste_illisible_ne_leve_pas(self):
        dossier = self._ranger([(".", gl.ETAT_PROPRE, [])], 2)
        gl.security_tools.ecrire_prive(
            os.path.join(dossier, gl.NOM_MANIFESTE), "[]"
        )
        ligne = gl.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], gl.security_tools.ETAT_INCONNU)
        self.assertEqual(ligne["dossier"], dossier)


class TestVersionInstallee(unittest.TestCase):
    """Un binaire construit sans numéro de version prend celui du paquet."""

    def test_binaire_qui_annonce_sa_version(self):
        def executer(commande):
            return 0, "v8.24.0\n"

        with patch.object(gl.security_tools, "version_paquet") as paquet:
            texte, version = gl.version_installee("/x/gitleaks", executer)
        self.assertEqual(version, (8, 24, 0))
        paquet.assert_not_called()

    def test_binaire_sans_version_prend_le_paquet(self):
        def executer(commande):
            return 0, "version is set by build process\n"

        with patch.object(
            gl.security_tools, "version_paquet", return_value=(8, 30, 1)
        ) as paquet:
            texte, version = gl.version_installee("/x/gitleaks", executer)
        self.assertEqual(version, (8, 30, 1))
        self.assertEqual(
            gl.verbe(gl.MODE_INDEXE, version), ["git", "--staged"]
        )
        paquet.assert_called_once()

    def test_ni_binaire_ni_paquet(self):
        def executer(commande):
            return 0, "version is set by build process\n"

        with patch.object(
            gl.security_tools, "version_paquet", return_value=None
        ):
            _, version = gl.version_installee("/x/gitleaks", executer)
        self.assertIsNone(version)


if __name__ == "__main__":
    unittest.main()
