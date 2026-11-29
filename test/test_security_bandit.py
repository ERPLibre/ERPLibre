#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Bandit de TODO › Execute › Security.

Bandit n'est jamais lancé : les commandes se vérifient en listes
d'arguments, et l'analyse du menu est simulée par un lanceur qui écrit un
rapport fictif là où Bandit l'aurait écrit. Les rapports ci-dessous sont
inventés, dans le format JSON de Bandit ; le mot de passe qu'ils portent
n'existe nulle part ailleurs.
"""

import datetime
import fnmatch
import io
import json
import os
import shutil
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from script.todo import security_bandit as bd
from script.todo import security_tools

SECRET = "secret-invente-bandit-58qz"  # gitleaks:allow
MODULE = "module_bandit_fictif"
DEPOT = os.path.join("odoo18.0", "addons", "depot_bandit_fictif")


def resultat(
    test_id,
    fichier,
    ligne,
    code,
    severite="MEDIUM",
    confiance="HIGH",
    nom="test_fictif",
    texte="Constat fictif.",
    **autres,
):
    """Une entrée de `results[]` au format de la série 1.7 et plus."""
    brut = {
        "code": code,
        "col_offset": 4,
        "end_col_offset": 30,
        "filename": f"./{fichier}",
        "issue_confidence": confiance,
        "issue_cwe": {
            "id": 78,
            "link": "https://cwe.mitre.org/data/definitions/78.html",
        },
        "issue_severity": severite,
        "issue_text": texte,
        "line_number": ligne,
        "line_range": [ligne],
        "more_info": f"https://bandit.readthedocs.io/en/1.9.4/{test_id}.html",
        "test_id": test_id,
        "test_name": nom,
    }
    brut.update(autres)
    return brut


def rapport(resultats, erreurs=()):
    return {
        "errors": [{"filename": f"./{f}", "reason": r} for f, r in erreurs],
        "generated_at": "2026-01-02T03:04:05Z",
        "metrics": {"_totals": {"loc": 120, "nosec": 1}},
        "results": list(resultats),
    }


SHELL = resultat(
    "B602",
    f"{MODULE}/models/outil.py",
    12,
    "11 import subprocess\n12 subprocess.call(cmd, shell=True)\n13 \n",
    severite="HIGH",
    nom="subprocess_popen_with_shell_equals_true",
    texte="subprocess call with shell=True identified.",
)
MOT_DE_PASSE = resultat(
    "B105",
    f"{MODULE}/models/compte.py",
    5,
    f"4 class Compte:\n5     password = '{SECRET}'\n6 \n",
    severite="LOW",
    confiance="MEDIUM",
    nom="hardcoded_password_string",
    texte=f"Possible hardcoded password: '{SECRET}'",
)
ASSERT = resultat(
    "B101",
    f"{MODULE}/models/outil.py",
    20,
    "20 assert valeur\n",
    severite="LOW",
    nom="assert_used",
)
RAPPORT = rapport([SHELL, MOT_DE_PASSE, ASSERT])


def constats(*bruts):
    return [bd.constat_depuis(b) for b in bruts]


def exclu_par_bandit(chemin, motifs=bd.EXCLUSIONS):
    """La règle d'exclusion de Bandit : fnmatch ou sous-chaîne."""
    return any(fnmatch.fnmatch(chemin, m) for m in motifs) or any(
        m in chemin for m in motifs
    )


class TestInstallation(unittest.TestCase):
    def test_chaque_famille_pose_son_paquet(self):
        attendus = {
            "apt-get": "python3-bandit",
            "dnf": "bandit",
            "pacman": "bandit",
            "zypper": "python3-bandit",
        }
        for famille in bd.todo_install.FAMILIES:
            etapes = security_tools.plan_paquets(
                bd.PAQUETS, famille=famille, plateforme="linux"
            )
            self.assertEqual(etapes[-1][-1], attendus[famille], famille)

    def test_pip_est_le_repli(self):
        self.assertEqual(bd.INSTALLATION.pip, "bandit")
        self.assertEqual(bd.INSTALLATION_SANS_PAQUET.paquets, {})
        self.assertEqual(bd.INSTALLATION_SANS_PAQUET.pip, "bandit")
        self.assertIsNone(bd.INSTALLATION.release)

    def test_disponibilite_interrogee_sans_sudo(self):
        vues = []

        def executer(commande):
            vues.append(commande)
            return 1, ""

        self.assertFalse(
            bd.paquet_disponible(
                famille="zypper", plateforme="linux", executer=executer
            )
        )
        self.assertNotIn("sudo", vues[0])
        self.assertIn("python3-bandit", vues[0])
        # Aucune interrogation n'ouvre le réseau : index locaux seulement.
        self.assertIn("--no-refresh", vues[0])
        self.assertIn("-C", bd.DISPONIBILITE["dnf"])
        self.assertEqual(bd.DISPONIBILITE["apt-get"][-1], "python3-bandit")
        self.assertTrue(
            bd.paquet_disponible(
                famille="apt-get",
                plateforme="linux",
                executer=lambda c: (0, ""),
            )
        )
        self.assertTrue(bd.paquet_disponible(plateforme="darwin"))
        self.assertFalse(
            bd.paquet_disponible(famille="inconnue", plateforme="linux")
        )

    def test_mise_a_jour_par_le_gestionnaire(self):
        self.assertEqual(
            bd.plan_mise_a_jour(famille="dnf", plateforme="linux"),
            [["sudo", "dnf", "upgrade", "-y", "bandit"]],
        )
        self.assertEqual(
            bd.plan_mise_a_jour(plateforme="darwin", which=lambda n: "/b"),
            [["brew", "upgrade", "bandit"]],
        )
        self.assertEqual(
            bd.plan_mise_a_jour(plateforme="darwin", which=lambda n: None),
            [],
        )

    def test_origine_du_binaire(self):
        with tempfile.TemporaryDirectory() as tmp:
            venv = os.path.join(tmp, security_tools.NOM_VENV, "bin", "bandit")
            self.assertEqual(bd.origine(venv, base=tmp), "venv")
            self.assertEqual(
                bd.origine("/usr/bin/bandit", base=tmp), "systeme"
            )
            ailleurs = os.path.join(tmp, "ailleurs", "bandit")
            self.assertEqual(bd.origine(ailleurs, base=tmp), "")

    def test_version(self):
        self.assertEqual(
            bd.lire_version(
                "bandit 1.9.4\n  python version = 3.12.3 (main)\n"
            ),
            (1, 9, 4),
        )
        self.assertIsNone(bd.lire_version(""))


class TestCommande(unittest.TestCase):
    def test_commande_de_base(self):
        commande = bd.commande_scan("/r/bandit-report.json", bandit="/b")
        self.assertEqual(
            commande[:6],
            ["/b", "-r", "-f", "json", "-o", "/r/bandit-report.json"],
        )
        self.assertEqual(commande[-1], ".")
        x = commande[commande.index("-x") + 1]
        self.assertEqual(x.split(","), list(bd.EXCLUSIONS))
        for absent in ("-l", "-i", "--severity-level", "--exit-zero"):
            self.assertNotIn(absent, commande)

    def test_options(self):
        commande = bd.commande_scan(
            "/r.json",
            source="-outil.py",
            skips=["B101", "B404"],
            ini="/cible/.bandit",
            config="/cible/pyproject.toml",
        )
        self.assertEqual(commande[-1], "./-outil.py")
        self.assertEqual(commande[commande.index("-s") + 1], "B101,B404")
        self.assertEqual(
            commande[commande.index("--ini") + 1], "/cible/.bandit"
        )
        self.assertEqual(
            commande[commande.index("-c") + 1], "/cible/pyproject.toml"
        )

    def test_une_exclusion_a_virgule_est_refusee(self):
        with self.assertRaises(ValueError):
            bd.commande_scan("/r.json", exclusions=("a,b",))

    def test_exclusions_selon_la_regle_de_bandit(self):
        for chemin in (
            "./tests/test_outil.py",
            f"./{MODULE}/tests/test_outil.py",
            "./.venv.erplibre/lib/site.py",
            "./sous/.venv/lib/site.py",
            "./web/node_modules/paquet/x.py",
            f"./{MODULE}/__pycache__/x.py",
            "./.git/hooks/x.py",
        ):
            self.assertTrue(exclu_par_bandit(chemin), chemin)
        for chemin in (
            f"./{MODULE}/models/outil.py",
            "./contests.py",
            f"./{MODULE}/models/tests_utiles.py",
            "./.github/scripts/outil.py",
        ):
            self.assertFalse(exclu_par_bandit(chemin), chemin)

    def test_skips(self):
        self.assertEqual(bd.lire_skips(""), [])
        self.assertEqual(bd.lire_skips(" b101, B404 b101 "), ["B101", "B404"])
        for mauvais in ("B10", "X101", "B101;rm", "-B101"):
            with self.assertRaises(ValueError, msg=mauvais):
                bd.lire_skips(mauvais)

    def test_issue(self):
        self.assertEqual(bd.issue(0, True), bd.ETAT_PROPRE)
        self.assertEqual(bd.issue(1, True), bd.ETAT_CONSTATS)
        self.assertEqual(bd.issue(1, False), bd.ETAT_ECHEC)
        self.assertEqual(bd.issue(2, True), bd.ETAT_ECHEC)
        self.assertEqual(bd.issue(0, False), bd.ETAT_ECHEC)
        self.assertEqual(bd.issue(127, False), bd.ETAT_ECHEC)

    def test_version_qui_lit_le_toml(self):
        self.assertFalse(bd.lit_le_toml(None))
        self.assertFalse(bd.lit_le_toml((1, 6, 2)))
        self.assertFalse(bd.lit_le_toml((1, 7, 0)))
        self.assertTrue(bd.lit_le_toml((1, 7, 4)))
        self.assertTrue(bd.lit_le_toml((1, 9)))


class TestCibles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def poser(self, *chemins, contenu=""):
        for chemin in chemins:
            complet = os.path.join(self.tmp, chemin)
            os.makedirs(os.path.dirname(complet), exist_ok=True)
            with open(complet, "w") as f:
                f.write(contenu)

    def test_depots_addons(self):
        self.assertEqual(
            bd.depots_addons(
                [
                    "doc/depot_doc_fictif",
                    "odoo18.0/odoo",
                    DEPOT,
                    "odoo18.0/addons/addons",
                    "script/outil_fictif",
                ]
            ),
            [DEPOT, "odoo18.0/addons/addons"],
        )

    def test_depots_sans_project_list(self):
        os.makedirs(os.path.join(self.tmp, DEPOT))
        os.makedirs(os.path.join(self.tmp, "addons", "autre_depot"))
        self.assertEqual(
            bd.depots_par_dossier(self.tmp),
            [os.path.join("addons", "autre_depot"), DEPOT],
        )

    def test_modules_et_recherche(self):
        self.poser(
            os.path.join(DEPOT, MODULE, "__manifest__.py"),
            os.path.join(DEPOT, f"{MODULE}_extra", "__manifest__.py"),
            os.path.join(DEPOT, "ancien_module", "__openerp__.py"),
            os.path.join(DEPOT, "pas_un_module", "README.md"),
        )
        self.assertEqual(
            bd.modules_de(os.path.join(self.tmp, DEPOT)),
            ["ancien_module", MODULE, f"{MODULE}_extra"],
        )
        self.assertEqual(
            bd.chercher_modules(self.tmp, [DEPOT], MODULE),
            [os.path.join(DEPOT, MODULE)],
        )
        self.assertEqual(
            bd.chercher_modules(self.tmp, [DEPOT], "BANDIT_FICTIF"),
            [
                os.path.join(DEPOT, MODULE),
                os.path.join(DEPOT, f"{MODULE}_extra"),
            ],
        )
        self.assertEqual(bd.chercher_modules(self.tmp, [DEPOT], "zzz"), [])

    def test_validation_des_saisies(self):
        self.assertTrue(bd.nom_module_valide(MODULE))
        for mauvais in ("", "a b", "../x", "-x", "a/b"):
            self.assertFalse(bd.nom_module_valide(mauvais), mauvais)
        self.assertTrue(bd.chemin_saisi_valide("~/code"))
        for mauvais in ("", "-r", "a\nb"):
            self.assertFalse(bd.chemin_saisi_valide(mauvais), mauvais)

    def test_cible_dossier_ou_fichier(self):
        self.poser(os.path.join(MODULE, "outil.py"))
        dossier = bd.cible(MODULE, self.tmp, bd.TYPE_MODULE)
        self.assertEqual(dossier["dossier"], os.path.join(self.tmp, MODULE))
        self.assertEqual(dossier["source"], ".")
        self.assertEqual(dossier["type"], bd.TYPE_MODULE)
        fichier = bd.cible(os.path.join(MODULE, "outil.py"), self.tmp)
        self.assertEqual(fichier["dossier"], os.path.join(self.tmp, MODULE))
        self.assertEqual(fichier["source"], "outil.py")

    def test_fichiers_ini_comme_bandit(self):
        self.assertEqual(bd.fichiers_ini(self.tmp), [])
        self.poser(".bandit", os.path.join(".venv", "x", ".bandit"))
        self.assertEqual(
            bd.fichiers_ini(self.tmp),
            [".bandit", os.path.join(".venv", "x", ".bandit")],
        )
        self.poser("seul.py")
        self.assertEqual(bd.fichiers_ini(self.tmp, "seul.py"), [])

    def test_options_d_un_ini(self):
        self.poser(".bandit", contenu="[bandit]\nlevel = HIGH\nskips = B101\n")
        self.assertEqual(
            bd.options_ini(os.path.join(self.tmp, ".bandit")),
            {"level": "HIGH", "skips": "B101"},
        )
        for contenu in ("", "[autre]\nx = 1\n", "pas un ini", "[bandit]\n"):
            self.poser(".bandit", contenu=contenu)
            self.assertEqual(
                bd.options_ini(os.path.join(self.tmp, ".bandit")), {}, contenu
            )
        self.assertEqual(bd.options_ini(os.path.join(self.tmp, "absent")), {})

    def test_pyproject_a_section_bandit(self):
        self.assertEqual(bd.config_pyproject(self.tmp), "")
        self.poser(
            "pyproject.toml", contenu="[tool.black]\nline-length = 79\n"
        )
        self.assertEqual(bd.config_pyproject(self.tmp), "")
        self.poser(
            "pyproject.toml",
            contenu='[tool.black]\n\n[tool.bandit]\nskips = ["B101"]\n',
        )
        self.assertEqual(
            bd.config_pyproject(self.tmp),
            os.path.join(self.tmp, "pyproject.toml"),
        )


class TestRapport(unittest.TestCase):
    def test_lecture(self):
        liste, erreurs, totaux = bd.lire_rapport(
            rapport(
                [SHELL, "pas un dict"],
                erreurs=[(f"{MODULE}/casse.py", "syntax error")],
            )
        )
        (c,) = liste
        self.assertEqual(c.fichier, f"{MODULE}/models/outil.py")
        self.assertEqual(c.ligne, 12)
        self.assertEqual(c.plage, (12,))
        self.assertEqual(c.colonne, 4)
        self.assertEqual(c.severite, "HIGH")
        self.assertEqual(c.cwe, 78)
        self.assertTrue(c.plus_info.startswith("https://"))
        self.assertEqual(erreurs, [(f"{MODULE}/casse.py", "syntax error")])
        self.assertEqual(totaux["loc"], 120)

    def test_format_ancien_sans_cwe_ni_colonne(self):
        ancien = dict(SHELL)
        for cle in ("issue_cwe", "col_offset", "end_col_offset"):
            del ancien[cle]
        ancien["filename"] = "././seul.py"
        ancien["issue_severity"] = "bizarre"
        c = bd.constat_depuis(ancien)
        self.assertEqual(c.cwe, 0)
        self.assertIsNone(c.colonne)
        self.assertEqual(c.fichier, "seul.py")
        self.assertEqual(c.severite, "UNDEFINED")

    def test_rapport_invalide(self):
        for brut in ([], {"results": {}}, {"errors": []}, None):
            with self.assertRaises(ValueError):
                bd.lire_rapport(brut)

    def test_code_et_cle(self):
        (c,) = constats(SHELL)
        self.assertEqual(
            bd.lignes_de_code(c),
            [
                (11, "import subprocess"),
                (12, "subprocess.call(cmd, shell=True)"),
                (13, ""),
            ],
        )
        self.assertEqual(
            bd.code_normalise(c), "subprocess.call(cmd, shell=True)"
        )
        deplace = resultat(
            "B602",
            f"{MODULE}/models/outil.py",
            40,
            "39 # autre contexte\n40 subprocess.call(cmd,   shell=True)\n",
            severite="HIGH",
        )
        self.assertEqual(
            bd.cle_constat(c), bd.cle_constat(bd.constat_depuis(deplace))
        )

    def test_code_absent_cle_sur_le_texte(self):
        sans_code = dict(SHELL, code="")
        c = bd.constat_depuis(sans_code)
        self.assertEqual(bd.code_normalise(c), SHELL["issue_text"])

    def test_le_mot_de_passe_est_masque(self):
        (c,) = constats(MOT_DE_PASSE)
        lignes = bd.code_affichable(c)
        self.assertNotIn(SECRET, " ".join(texte for _, texte, _ in lignes))
        self.assertEqual(
            [signalee for _, _, signalee in lignes], [False, True, False]
        )
        self.assertEqual(
            bd.masquer('x = "ab\\"c" + \'d\''), 'x = "***" + "***"'
        )
        self.assertEqual(bd.masquer('x = """debut'), 'x = "***"')
        self.assertEqual(bd.masquer("x = '''a''' + y"), 'x = "***" + y')
        (s,) = constats(SHELL)
        self.assertIn("shell=True", bd.code_affichable(s)[1][1])

    def test_mot_de_passe_a_apostrophe_masque_en_entier(self):
        """Bandit cite la valeur entre apostrophes sans l'échapper."""
        brut = dict(
            MOT_DE_PASSE,
            issue_text="Possible hardcoded password: 'ab'cd-58qz'",
            code='5     password = "ab\'cd-58qz"\n',
        )
        c = bd.constat_depuis(brut)
        self.assertEqual(c.texte, 'Possible hardcoded password: "***"')
        self.assertNotIn("58qz", bd.code_affichable(c)[0][1])

    def test_chaine_sur_plusieurs_lignes_masquee(self):
        brut = dict(
            MOT_DE_PASSE,
            line_number=5,
            line_range=[5, 6, 7],
            code=f'5 password = """\n6 {SECRET}\n7 """\n8 suite = 1\n',
        )
        textes = [t for _, t, _ in bd.code_affichable(bd.constat_depuis(brut))]
        self.assertNotIn(SECRET, " ".join(textes))
        self.assertEqual(
            textes, ['password = "***"', '"***"', '"***"', "suite = 1"]
        )

    def test_caracteres_de_controle_neutralises(self):
        brut = dict(
            SHELL,
            filename="./x\x1b[2J.py",
            issue_text="texte\x1b]0;titre\x07",
            code="12 appel()\x1b[31m\u202e\n",
        )
        c = bd.constat_depuis(brut)
        self.assertNotIn("\x1b", c.fichier + c.texte)
        self.assertEqual(bd.lignes_de_code(c), [(12, "appel()?[31m?")])
        self.assertEqual(bd.affichable("a\tb"), "a\tb")

    def test_colonne_negative_absente(self):
        self.assertIsNone(
            bd.constat_depuis(dict(SHELL, col_offset=-1)).colonne
        )
        self.assertEqual(
            bd.constat_depuis(dict(SHELL, col_offset=0)).colonne, 0
        )

    def test_comparaison_sans_numero_de_ligne(self):
        deplace = dict(
            SHELL,
            line_number=30,
            line_range=[30],
            code="30 subprocess.call(cmd, shell=True)\n",
        )
        nouveau_b = resultat(
            "B608",
            f"{MODULE}/models/requete.py",
            8,
            '8 cr.execute("SELECT * FROM t WHERE id = %s" % x)\n',
        )
        ecart = bd.comparer(
            constats(SHELL, ASSERT), constats(deplace, nouveau_b)
        )
        self.assertEqual([c.test_id for c in ecart["apparus"]], ["B608"])
        self.assertEqual([c.test_id for c in ecart["resolus"]], ["B101"])

    def test_comparaison_compte_les_doublons(self):
        ecart = bd.comparer(constats(SHELL), constats(SHELL, SHELL))
        self.assertEqual(len(ecart["apparus"]), 1)
        self.assertEqual(ecart["resolus"], [])

    def test_filtres(self):
        tous = constats(SHELL, MOT_DE_PASSE, ASSERT)
        self.assertEqual(len(bd.filtrer(tous)), 3)
        self.assertEqual(
            [c.test_id for c in bd.filtrer(tous, severite="HIGH")], ["B602"]
        )
        self.assertEqual(
            [c.test_id for c in bd.filtrer(tous, confiance="HIGH")],
            ["B602", "B101"],
        )
        self.assertEqual(
            [c.test_id for c in bd.filtrer(tous, test="b10")],
            ["B105", "B101"],
        )
        self.assertEqual(
            [c.test_id for c in bd.filtrer(tous, test="password")], ["B105"]
        )
        self.assertEqual(
            [c.test_id for c in bd.filtrer(tous, chemin="COMPTE")], ["B105"]
        )
        self.assertEqual(
            [c.test_id for c in bd.trier(tous)], ["B602", "B101", "B105"]
        )

    def test_niveaux_saisis(self):
        self.assertEqual(bd.lire_niveau(""), "")
        self.assertEqual(bd.lire_niveau(" H "), "HIGH")
        self.assertEqual(bd.lire_niveau("medium"), "MEDIUM")
        with self.assertRaises(ValueError):
            bd.lire_niveau("x")

    def test_comptes(self):
        tous = constats(SHELL, MOT_DE_PASSE, ASSERT)
        tableau = bd.matrice(tous)
        self.assertEqual(tableau[("HIGH", "HIGH")], 1)
        self.assertEqual(tableau[("LOW", "HIGH")], 1)
        self.assertEqual(tableau[("LOW", "MEDIUM")], 1)
        self.assertEqual(sum(tableau.values()), 3)
        self.assertEqual(
            bd.par_severite(tous),
            {"HIGH": 1, "MEDIUM": 0, "LOW": 2, "UNDEFINED": 0},
        )
        self.assertEqual(len(bd.par_test(tous)), 3)
        self.assertEqual(
            bd.par_fichier(tous)[0], (f"{MODULE}/models/outil.py", 2)
        )


def ranger(base, brut, etat=bd.ETAT_CONSTATS, minute=4, chemin="script"):
    """Range une analyse fictive sous `base`, comme le menu le ferait."""
    dossier = security_tools.creer_dossier(
        bd.OUTIL,
        "scripts",
        base=base,
        maintenant=datetime.datetime(2026, 1, 2, 3, minute, 5),
    )
    une = {
        "chemin": chemin,
        "dossier": os.path.join(base, chemin),
        "source": ".",
        "type": bd.TYPE_SCRIPTS,
    }
    security_tools.ecrire_prive(
        os.path.join(dossier, bd.NOM_MANIFESTE),
        json.dumps(bd.manifeste(une, (1, 9, 4), etat, 1)),
    )
    if brut is not None:
        security_tools.ecrire_prive(
            os.path.join(dossier, bd.NOM_RAPPORT), json.dumps(brut)
        )
    return dossier


class TestExecutionEtExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_lecture_d_une_execution(self):
        dossier = ranger(self.tmp, RAPPORT)
        execution = bd.Execution.lire(dossier)
        self.assertEqual(len(execution.constats), 3)
        self.assertEqual(execution.version, "1.9.4")
        self.assertEqual(execution.chemin, "script")
        self.assertEqual(execution.lignes_lues, 120)
        self.assertEqual(execution.nosec, 1)
        self.assertEqual(execution.exclusions, list(bd.EXCLUSIONS))

    def test_rapport_manquant(self):
        dossier = ranger(self.tmp, None)
        with self.assertRaises(OSError):
            bd.Execution.lire(dossier)
        echec = ranger(self.tmp, None, etat=bd.ETAT_ECHEC, minute=5)
        self.assertEqual(bd.Execution.lire(echec).constats, [])

    def test_markdown_sans_code_ni_secret(self):
        brut = rapport(
            [SHELL, MOT_DE_PASSE, ASSERT],
            erreurs=[(f"{MODULE}/casse.py", "syntax error")],
        )
        texte = bd.en_markdown(bd.Execution.lire(ranger(self.tmp, brut)))
        self.assertNotIn(SECRET, texte)
        self.assertNotIn("shell=True)", texte)
        self.assertIn("[B602](https://bandit.readthedocs.io/", texte)
        self.assertIn("CWE-78", texte)
        self.assertIn(f"{MODULE}/casse.py", texte)
        self.assertLess(texte.index("B602"), texte.index("B105"))

    def test_markdown_vide(self):
        texte = bd.en_markdown(
            bd.Execution.lire(ranger(self.tmp, rapport([])))
        )
        self.assertIn("# Bandit", texte)

    def test_avertissements(self):
        ancien = bd.Execution.lire(ranger(self.tmp, RAPPORT))
        self.assertEqual(bd.avertissements_comparaison(ancien, ancien), [])
        autre = bd.Execution.lire(
            ranger(
                self.tmp,
                rapport([], erreurs=[("x.py", "r")]),
                minute=6,
                chemin="ailleurs",
            )
        )
        self.assertEqual(len(bd.avertissements_comparaison(ancien, autre)), 2)


class TestTableauDeBord(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def ligne(self):
        return bd.resume_tableau_de_bord(base=self.tmp)

    def test_jamais(self):
        ligne = self.ligne()
        self.assertEqual(ligne["etat"], security_tools.ETAT_JAMAIS)
        self.assertEqual(ligne["cle"], "bandit")

    def test_critique_sur_une_faille_probable(self):
        ranger(self.tmp, RAPPORT)
        ligne = self.ligne()
        self.assertEqual(ligne["etat"], security_tools.ETAT_CRITIQUE)
        self.assertIn("script", ligne["titre"])
        self.assertEqual(ligne["date"], "2026-01-02 03:04")
        self.assertTrue(any("B602" in d for d in ligne["details"]))
        self.assertFalse(any(SECRET in d for d in ligne["details"]))

    def test_seule_la_derniere_analyse_compte(self):
        ranger(self.tmp, RAPPORT, minute=4)
        ranger(self.tmp, rapport([ASSERT]), minute=9)
        self.assertEqual(self.ligne()["etat"], security_tools.ETAT_OK)

    def test_attention(self):
        moyen = dict(SHELL, issue_severity="MEDIUM")
        ranger(self.tmp, rapport([moyen]))
        self.assertEqual(self.ligne()["etat"], security_tools.ETAT_ATTENTION)
        haut_peu_sur = dict(SHELL, issue_confidence="LOW")
        ranger(self.tmp, rapport([haut_peu_sur]), minute=5)
        self.assertEqual(self.ligne()["etat"], security_tools.ETAT_ATTENTION)
        ranger(self.tmp, rapport([], erreurs=[("x.py", "r")]), minute=6)
        self.assertEqual(self.ligne()["etat"], security_tools.ETAT_ATTENTION)

    def test_inconnu_sur_rapport_illisible_sans_lever(self):
        dossier = ranger(self.tmp, RAPPORT)
        with open(os.path.join(dossier, bd.NOM_RAPPORT), "w") as f:
            f.write("{pas du json")
        ligne = self.ligne()
        self.assertEqual(ligne["etat"], security_tools.ETAT_INCONNU)
        self.assertEqual(ligne["dossier"], dossier)

    def test_inconnu_sur_analyse_en_echec(self):
        ranger(self.tmp, None, etat=bd.ETAT_ECHEC)
        self.assertEqual(self.ligne()["etat"], security_tools.ETAT_INCONNU)

    def test_ne_lance_rien(self):
        ranger(self.tmp, RAPPORT)
        with patch("subprocess.run", side_effect=AssertionError), patch(
            "urllib.request.urlopen", side_effect=AssertionError
        ):
            self.assertEqual(
                self.ligne()["etat"], security_tools.ETAT_CRITIQUE
            )


class _Menu(bd.BanditMenuMixin):
    def __init__(self, lanceur):
        self.lanceur = lanceur
        self.executes = []

    def _bandit_lancer(self, commande, dossier):
        return self.lanceur(commande, dossier)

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
        os.makedirs(os.path.join(self.racine, "script"))
        self.commandes = []
        for cible, valeur in (
            ("racine", lambda: self.racine),
            ("binaire", lambda nom, **k: "/usr/bin/bandit"),
            (
                "sortie",
                lambda commande, timeout=60: (0, "bandit 1.9.4\n"),
            ),
            (
                "dossier_rapports",
                lambda outil, base=None: os.path.join(
                    self.tmp, "rapports", outil
                ),
            ),
        ):
            patcher = patch.object(security_tools, cible, valeur)
            patcher.start()
            self.addCleanup(patcher.stop)
        # Plusieurs analyses dans la même seconde : un nom de dossier
        # distinct pour chacune, dans l'ordre chronologique.
        numeros = iter(range(10, 60))
        patcher = patch.object(
            security_tools,
            "nom_dossier",
            lambda suffixe, maintenant=None: (
                f"20260102-0304{next(numeros)}_{suffixe}"
            ),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def poser(self, chemin, contenu=""):
        complet = os.path.join(self.racine, chemin)
        os.makedirs(os.path.dirname(complet), exist_ok=True)
        with open(complet, "w") as f:
            f.write(contenu)

    def _lanceur(self, brut=RAPPORT, code=1):
        def lancer(commande, dossier):
            self.commandes.append((commande, dossier))
            if brut is not None:
                chemin = commande[commande.index("-o") + 1]
                with open(chemin, "w") as f:
                    json.dump(brut, f)
                os.chmod(chemin, 0o644)
            return code

        return lancer

    def _executer(self, methode, *args, lanceur=None, reponses=()):
        menu = _Menu(lanceur or self._lanceur())
        sortie = io.StringIO()
        with patch("builtins.input", side_effect=list(reponses)):
            with redirect_stdout(sortie):
                getattr(menu, methode)(*args)
        return sortie.getvalue()

    def _executions(self):
        return security_tools.executions_connues(bd.OUTIL, bd.NOM_MANIFESTE)

    def test_analyse_de_script_rangee_et_resumee(self):
        texte = self._executer("execute_bandit_scan_scripts", reponses=[""])
        (dossier,) = self._executions()
        commande, cwd = self.commandes[0]
        self.assertEqual(cwd, os.path.join(self.racine, "script"))
        self.assertEqual(commande[0], "/usr/bin/bandit")
        self.assertEqual(commande[-1], ".")
        self.assertNotIn("-s", commande)
        rapport_json = os.path.join(dossier, bd.NOM_RAPPORT)
        self.assertEqual(stat.S_IMODE(os.stat(rapport_json).st_mode), 0o600)
        manifeste = os.path.join(dossier, bd.NOM_MANIFESTE)
        self.assertEqual(stat.S_IMODE(os.stat(manifeste).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(dossier).st_mode), 0o700)
        execution = bd.Execution.lire(dossier)
        self.assertEqual(execution.etat, bd.ETAT_CONSTATS)
        self.assertEqual(execution.version, "1.9.4")
        self.assertIn("B602", texte)
        self.assertNotIn(SECRET, texte)
        # Sans `.bandit`, --ini désigne le fichier neutre de l'exécution :
        # Bandit ne cherche alors aucun `.bandit` lui-même.
        neutre = os.path.join(dossier, bd.NOM_INI_NEUTRE)
        self.assertEqual(commande[commande.index("--ini") + 1], neutre)
        self.assertEqual(stat.S_IMODE(os.stat(neutre).st_mode), 0o600)
        self.assertEqual(bd.options_ini(neutre), {})
        self.assertEqual(execution.ini, "")

    def test_le_code_analyse_n_est_pas_touche(self):
        self.poser(os.path.join("script", "outil.py"), "import os\n")
        avant = Path(self.racine, "script", "outil.py").read_bytes()
        self._executer("execute_bandit_scan_scripts", reponses=[""])
        self.assertEqual(
            Path(self.racine, "script", "outil.py").read_bytes(), avant
        )
        self.assertEqual(
            sorted(os.listdir(os.path.join(self.racine, "script"))),
            ["outil.py"],
        )

    def test_skips_tapes(self):
        self._executer("execute_bandit_scan_scripts", reponses=["b101, B404"])
        commande, _ = self.commandes[0]
        self.assertEqual(commande[commande.index("-s") + 1], "B101,B404")
        texte = self._executer(
            "execute_bandit_scan_scripts", reponses=["rm -rf"]
        )
        self.assertEqual(len(self.commandes), 1)
        self.assertIn("RM", texte)

    def test_echec_ne_laisse_rien(self):
        texte = self._executer(
            "execute_bandit_scan_scripts",
            lanceur=self._lanceur(brut=None, code=2),
            reponses=[""],
        )
        self.assertEqual(self._executions(), [])
        self.assertIn("2", texte)
        parent = os.path.join(self.tmp, "rapports", bd.OUTIL)
        self.assertEqual(os.listdir(parent), [])

    def test_interruption_ne_laisse_rien(self):
        def lancer(commande, dossier):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self._executer(
                "execute_bandit_scan_scripts", lanceur=lancer, reponses=[""]
            )
        parent = os.path.join(self.tmp, "rapports", bd.OUTIL)
        self.assertEqual(os.listdir(parent), [])

    def test_propre(self):
        self._executer(
            "execute_bandit_scan_scripts",
            lanceur=self._lanceur(brut=rapport([]), code=0),
            reponses=[""],
        )
        (dossier,) = self._executions()
        self.assertEqual(bd.Execution.lire(dossier).etat, bd.ETAT_PROPRE)

    def test_plusieurs_ini_demandent_un_choix(self):
        options = "[bandit]\nskips = B101\n"
        self.poser(os.path.join("script", ".bandit"), options)
        self.poser(os.path.join("script", "sous", ".bandit"), options)
        texte = self._executer(
            "execute_bandit_scan_scripts", reponses=["2", "", ""]
        )
        self.assertIn("skips", texte)
        commande, _ = self.commandes[0]
        self.assertEqual(
            commande[commande.index("--ini") + 1],
            os.path.join(self.racine, "script", "sous", ".bandit"),
        )
        (dossier,) = self._executions()
        self.assertEqual(
            bd.Execution.lire(dossier).ini, os.path.join("sous", ".bandit")
        )
        self._executer("execute_bandit_scan_scripts", reponses=["9"])
        self.assertEqual(len(self.commandes), 1)

    def test_ini_refuse_remplace_par_le_neutre(self):
        """Un `.bandit` qui taît des constats ne s'applique qu'avec
        l'accord de l'utilisateur, même rangé dans un venv."""
        self.poser(
            os.path.join("script", ".venv", ".bandit"),
            "[bandit]\nlevel = HIGH\nbaseline = ref.json\n",
        )
        texte = self._executer(
            "execute_bandit_scan_scripts", reponses=["n", ""]
        )
        self.assertIn("baseline, level", texte)
        commande, _ = self.commandes[0]
        (dossier,) = self._executions()
        self.assertEqual(
            commande[commande.index("--ini") + 1],
            os.path.join(dossier, bd.NOM_INI_NEUTRE),
        )
        self.assertEqual(bd.Execution.lire(dossier).ini, "")

    def test_ini_sans_option_ignore_sans_question(self):
        self.poser(os.path.join("script", ".bandit"), "# vide\n")
        self._executer("execute_bandit_scan_scripts", reponses=[""])
        commande, _ = self.commandes[0]
        self.assertTrue(
            commande[commande.index("--ini") + 1].endswith(bd.NOM_INI_NEUTRE)
        )

    def test_pyproject_avec_accord(self):
        self.poser(
            os.path.join("script", "pyproject.toml"),
            '[tool.bandit]\nskips = ["B101"]\n',
        )
        self._executer("execute_bandit_scan_scripts", reponses=["", ""])
        commande, _ = self.commandes[0]
        self.assertEqual(
            commande[commande.index("-c") + 1],
            os.path.join(self.racine, "script", "pyproject.toml"),
        )
        self._executer("execute_bandit_scan_scripts", reponses=["n", ""])
        commande, _ = self.commandes[1]
        self.assertNotIn("-c", commande)

    def test_pyproject_ignore_par_une_vieille_version(self):
        self.poser(os.path.join("script", "pyproject.toml"), "[tool.bandit]\n")
        with patch.object(
            security_tools,
            "sortie",
            lambda commande, timeout=60: (0, "bandit 1.6.2\n"),
        ):
            texte = self._executer(
                "execute_bandit_scan_scripts", reponses=[""]
            )
        commande, _ = self.commandes[0]
        self.assertNotIn("-c", commande)
        self.assertIn("1.7.4", texte)

    def test_analyse_d_un_module(self):
        self.poser(os.path.join(DEPOT, MODULE, "__manifest__.py"))
        self.poser(os.path.join(DEPOT, f"{MODULE}_extra", "__manifest__.py"))
        self.poser(os.path.join(".repo", "project.list"), f"{DEPOT}\n")
        self._executer("execute_bandit_scan_module", reponses=[MODULE, "", ""])
        _, cwd = self.commandes[0]
        self.assertEqual(cwd, os.path.join(self.racine, DEPOT, MODULE))
        (dossier,) = self._executions()
        self.assertIn(f"module-{MODULE}", dossier)
        self.assertEqual(bd.Execution.lire(dossier).cible["type"], "module")
        texte = self._executer(
            "execute_bandit_scan_module", reponses=["../etc"]
        )
        self.assertEqual(len(self.commandes), 1)
        self.assertIn("../etc", texte)

    def test_analyse_d_un_depot(self):
        self.poser(os.path.join(DEPOT, MODULE, "__manifest__.py"))
        autre = os.path.join("odoo18.0", "addons", "autre_depot_fictif")
        os.makedirs(os.path.join(self.racine, autre))
        self.poser(
            os.path.join(".repo", "project.list"),
            f"{DEPOT}\n{autre}\nodoo18.0/odoo\n",
        )
        self._executer(
            "execute_bandit_scan_repository", reponses=["bandit", "", ""]
        )
        _, cwd = self.commandes[0]
        self.assertEqual(cwd, os.path.join(self.racine, DEPOT))

    def test_chemin_choisi_valide(self):
        texte = self._executer("execute_bandit_scan_path", reponses=["-r"])
        self.assertEqual(self.commandes, [])
        self.assertIn("-r", texte)
        texte = self._executer(
            "execute_bandit_scan_path",
            reponses=[os.path.join(self.tmp, "absent")],
        )
        self.assertEqual(self.commandes, [])
        fichier = os.path.join(self.tmp, "seul.py")
        with open(fichier, "w") as f:
            f.write("import os\n")
        self._executer("execute_bandit_scan_path", reponses=[fichier, ""])
        commande, cwd = self.commandes[0]
        self.assertEqual(cwd, self.tmp)
        self.assertEqual(commande[-1], "./seul.py")

    def test_analyse_lecture_et_export(self):
        self._executer("execute_bandit_scan_scripts", reponses=[""])
        texte = self._executer("execute_bandit_summary", reponses=[""])
        self.assertIn("B602", texte)
        texte = self._executer(
            "execute_bandit_findings", reponses=["", "h", "", "", ""]
        )
        self.assertIn("B602", texte)
        self.assertNotIn("B101", texte)
        texte = self._executer("execute_bandit_findings", reponses=["", "z"])
        self.assertIn("'z'", texte)
        texte = self._executer(
            "execute_bandit_details",
            reponses=["", "", "", "B105", "", ""],
        )
        self.assertIn("hardcoded_password_string", texte)
        self.assertIn('password = "***"', texte)
        self.assertIn('Possible hardcoded password: "***"', texte)
        self.assertNotIn(SECRET, texte)
        texte = self._executer(
            "execute_bandit_details", reponses=["", "", "", "B602", "", ""]
        )
        self.assertIn("subprocess.call(cmd, shell=True)", texte)
        self.assertIn("https://bandit.readthedocs.io/", texte)
        self.assertIn("CWE-78", texte)
        self._executer("execute_bandit_export", reponses=[""])
        (dossier,) = self._executions()
        md = os.path.join(dossier, bd.NOM_MARKDOWN)
        self.assertEqual(stat.S_IMODE(os.stat(md).st_mode), 0o600)

    def test_comparaison(self):
        texte = self._executer("execute_bandit_compare")
        self.assertNotIn("──", texte)
        for brut in (
            rapport([SHELL, ASSERT]),
            rapport([SHELL, MOT_DE_PASSE]),
        ):
            self._executer(
                "execute_bandit_scan_scripts",
                lanceur=self._lanceur(brut=brut),
                reponses=[""],
            )
        self.assertEqual(len(self._executions()), 2)
        texte = self._executer("execute_bandit_compare", reponses=["", ""])
        self.assertIn("+ [L/M] B105", texte)
        self.assertIn("- [L/H] B101", texte)
        self.assertNotIn("B602", texte)
        self.assertNotIn(SECRET, texte)

    def test_statut(self):
        self._executer("execute_bandit_scan_scripts", reponses=[""])
        texte = self._executer("execute_bandit_status")
        self.assertIn("/usr/bin/bandit", texte)
        self.assertIn("1.9.4", texte)
        self.assertIn("script", texte)

    def test_installation_absente_passe_par_pip_sans_paquet(self):
        with patch.object(
            security_tools, "binaire", lambda nom, **k: None
        ), patch.object(bd, "paquet_disponible", lambda: False), patch.object(
            security_tools, "lancer_au_terminal", lambda c: 0
        ):
            texte = self._executer("execute_bandit_install", reponses=["n"])
        self.assertIn("pip", texte)
        self.assertIn("bandit", texte)


class TestLancement(unittest.TestCase):
    """Le lanceur réel, son subprocess simulé."""

    def test_lance_dans_le_dossier_de_la_cible(self):
        from script.todo import todo_journal

        vus = []

        class Fini:
            returncode = 1

        def lancer(commande, **kwargs):
            vus.append((commande, kwargs))
            return Fini()

        with patch.object(todo_journal, "lancer_au_terminal", lancer):
            code = bd.BanditMenuMixin()._bandit_lancer(["/b", "."], "/cible")
        self.assertEqual(code, 1)
        self.assertEqual(vus, [(["/b", "."], {"cwd": "/cible"})])

    def test_commande_qui_ne_se_lance_pas(self):
        from script.todo import todo_journal

        with patch.object(
            todo_journal, "lancer_au_terminal", side_effect=OSError("absent")
        ), redirect_stdout(io.StringIO()):
            code = bd.BanditMenuMixin()._bandit_lancer(["/b", "."], "/cible")
        self.assertEqual(code, 127)


if __name__ == "__main__":
    unittest.main()
