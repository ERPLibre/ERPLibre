#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le portage de modules : script/migration/port_module.py.

Le migrateur OCA et upgrade_code sont DOUBLÉS : le faux lanceur imite ce
qu'ils écrivent (le manifeste, une vue, le journal du migrateur) sans
qu'aucun des deux ne soit installé. git, lui, est le vrai, dans des
dépôts temporaires isolés de la configuration de qui lance les tests.
"""

import asyncio
import contextlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from script.migration import port_module as pm  # noqa: E402

try:
    import textual  # noqa: F401

    TEXTUAL = True
except ImportError:  # pragma: no cover - textual peut manquer
    TEXTUAL = False

SANS_TEXTUAL = "textual est absent de cet interpréteur : lancer sous .venv.erplibre"

VUE = """<?xml version="1.0" encoding="utf-8"?>
<odoo>
    <record id="vue" model="ir.ui.view">
        <field name="arch" type="xml">
            <tree>
                <field name="name"/>
            </tree>
        </field>
    </record>
</odoo>
"""

# Un git isolé : ni la configuration globale ni ses hooks n'entrent en jeu.
ENV_GIT = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Essai",
    "GIT_AUTHOR_EMAIL": "essai@example.invalid",
    "GIT_COMMITTER_NAME": "Essai",
    "GIT_COMMITTER_EMAIL": "essai@example.invalid",
}


def ecrire(chemin, contenu=""):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "w", encoding="utf-8") as fichier:
        fichier.write(contenu)


def lire(chemin):
    with open(chemin, encoding="utf-8") as fichier:
        return fichier.read()


def module(dossier, nom, version="16.0.1.0.0"):
    """Un module minimal : un manifeste et une vue en <tree>."""
    chemin = os.path.join(dossier, nom)
    ecrire(
        os.path.join(chemin, "__manifest__.py"),
        "{\n    'name': '%s',\n    'version': '%s',\n}\n" % (nom, version),
    )
    ecrire(os.path.join(chemin, "views", "vue.xml"), VUE)
    return chemin


def faux_python(chemin):
    ecrire(chemin, "#!/bin/sh\n")
    os.chmod(chemin, 0o755)
    return chemin


def fausse_racine(dossier, odoo18=True):
    """Une racine d'ERPLibre réduite à ce que port_module.py y cherche."""
    ecrire(
        os.path.join(dossier, pm.DOSSIER_MIGRATEUR, pm.PAQUET_MIGRATEUR, "__main__.py")
    )
    faux_python(os.path.join(dossier, pm.DOSSIER_MIGRATEUR, ".venv", "bin", "python"))
    if odoo18:
        ecrire(os.path.join(dossier, pm.UPGRADE_CODE))
        for nom in ("17.5-00-example.py", "17.5-01-tree-to-list.py"):
            ecrire(os.path.join(dossier, pm.DOSSIER_SCRIPTS_UPGRADE_CODE, nom))
        faux_python(
            os.path.join(dossier, ".venv.odoo18.0_python3.12.16", "bin", "python")
        )
    return dossier


def git(chemin, *arguments):
    return subprocess.run(
        ["git", "-C", chemin, *arguments],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **ENV_GIT},
    ).stdout


def depot(chemin):
    """Un dépôt git au contenu commité."""
    git(chemin, "init", "-q")
    git(chemin, "add", "-A")
    git(chemin, "commit", "-qm", "init")
    return chemin


class FauxLanceur:
    """Le migrateur et upgrade_code doublés ; git passe au vrai.

    Le migrateur réécrit la version du manifeste et écrit son journal au
    format de son FileHandler, avertissement sur deux lignes compris.
    upgrade_code remplace <tree> par <list> et sort en 1 quand il écrit,
    comme le vrai.
    """

    def __init__(self, rc_migrateur=0, stderr_migrateur="", rc_upgrade=None):
        self.rc_migrateur = rc_migrateur
        self.stderr_migrateur = stderr_migrateur
        self.rc_upgrade = rc_upgrade
        self.appels = []
        self.verrou = __import__("threading").Lock()

    def __call__(self, commande, cwd=None, **kw):
        with self.verrou:
            self.appels.append(list(commande))
        if commande[0] == "git":
            return subprocess.run(commande, env={**os.environ, **ENV_GIT}, **kw)
        if pm.PAQUET_MIGRATEUR in commande:
            return self.migrateur(commande)
        return self.upgrade_code(commande)

    @staticmethod
    def valeur(commande, option):
        return commande[commande.index(option) + 1]

    def migrateur(self, commande):
        dossier = self.valeur(commande, "--directory")
        nom = self.valeur(commande, "--modules")
        cible = self.valeur(commande, "--target-version-name")
        chemin = os.path.realpath(os.path.join(dossier, nom))
        manifeste = os.path.join(chemin, "__manifest__.py")
        texte = lire(manifeste)
        ecrire(manifeste, texte.replace("'16.0.", f"'{cible}."))
        horodatage = "2026-01-31 10:00:00,123,123 odoo_module_migrate.log"
        ecrire(
            self.valeur(commande, "--log-path"),
            f"{horodatage} INFO [{nom}] Running migration\n"
            f"{horodatage} WARNING [18] Remove store=True. File {chemin}/models.py\n"
            f"{horodatage} ERROR message_post_with_view is gone.\n"
            f"File {chemin}/models.py\n"
            f"{horodatage} ERROR message_post_with_view is gone.\n"
            f"File {chemin}/models.py\n",
        )
        return subprocess.CompletedProcess(
            commande, self.rc_migrateur, "", self.stderr_migrateur
        )

    def upgrade_code(self, commande):
        dossier = self.valeur(commande, "--addons-path")
        nom = self.valeur(commande, "--glob").split("/")[0]
        vue = os.path.join(dossier, nom, "views", "vue.xml")
        texte = lire(vue)
        nouveau = texte.replace("<tree>", "<list>").replace("</tree>", "</list>")
        ecrire(vue, nouveau)
        rc = self.rc_upgrade if self.rc_upgrade is not None else int(nouveau != texte)
        return subprocess.CompletedProcess(commande, rc, "", "")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_port_module_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.racine = fausse_racine(os.path.join(self.tmp, "racine"))
        self.addons = os.path.join(self.tmp, "addons")
        patcher = mock.patch.dict(os.environ, ENV_GIT)
        patcher.start()
        self.addCleanup(patcher.stop)

    def lancer_main(self, argv, lanceur=None):
        lanceur = lanceur or FauxLanceur()
        sortie, erreur = io.StringIO(), io.StringIO()
        with mock.patch.object(pm, "lancer", lanceur):
            with redirect_stdout(sortie), redirect_stderr(erreur):
                code = pm.main(argv, racine=self.racine)
        return code, sortie.getvalue(), erreur.getvalue(), lanceur


# --------------------------------------------------------------------------- #
class TestVersions(Base):
    def test_majeure(self):
        self.assertEqual(16, pm.majeure("16.0"))
        self.assertIsNone(pm.majeure("16"))
        self.assertIsNone(pm.majeure("16.0.1"))
        self.assertIsNone(pm.majeure(None))

    def test_version_du_manifeste(self):
        self.assertEqual("16.0", pm.version_du_manifeste(module(self.addons, "a")))
        sans_serie = module(self.addons, "b", version="1.0")
        self.assertIsNone(pm.version_du_manifeste(sans_serie))

    def test_manifeste_illisible(self):
        chemin = module(self.addons, "a")
        ecrire(os.path.join(chemin, "__manifest__.py"), "{'version': ")
        self.assertIsNone(pm.version_du_manifeste(chemin))

    def test_ancien_nom_de_manifeste(self):
        chemin = os.path.join(self.addons, "vieux")
        ecrire(os.path.join(chemin, "__openerp__.py"), "{'version': '12.0.1.0.0'}")
        self.assertEqual("12.0", pm.version_du_manifeste(chemin))

    def test_modules_d_accord(self):
        modules = [("a", module(self.addons, "a")), ("b", module(self.addons, "b"))]
        self.assertEqual(("16.0", []), pm.detecter_source(modules))

    def test_modules_en_desaccord(self):
        modules = [
            ("a", module(self.addons, "a")),
            ("b", module(self.addons, "b", version="15.0.1.0.0")),
        ]
        version, erreurs = pm.detecter_source(modules)
        self.assertIsNone(version)
        self.assertIn("15.0: b", erreurs[0])
        self.assertIn("16.0: a", erreurs[0])

    def test_version_illisible_refusee(self):
        modules = [
            ("a", module(self.addons, "a")),
            ("b", module(self.addons, "b", version="2.1")),
        ]
        version, erreurs = pm.detecter_source(modules)
        self.assertIsNone(version)
        self.assertIn("--from", erreurs[0])
        self.assertIn("b", erreurs[0])

    def test_refus_par_main(self):
        module(self.addons, "a")
        module(self.addons, "b", version="15.0.1.0.0")
        depot(self.addons)
        code, _sortie, erreur, lanceur = self.lancer_main(["--to", "18.0", self.addons])
        self.assertEqual(2, code)
        self.assertIn("15.0", erreur)
        self.assertEqual([], lanceur.appels)

    def test_cible_avant_source(self):
        depot(os.path.dirname(module(self.addons, "a")))
        code, _s, erreur, _l = self.lancer_main(["--to", "15.0", self.addons])
        self.assertEqual(2, code)
        self.assertIn(
            pm.t("The target version must follow the source version."), erreur
        )


# --------------------------------------------------------------------------- #
class TestChemins(Base):
    def test_un_module(self):
        chemin = module(self.addons, "a")
        self.assertEqual(([("a", chemin)], []), pm.developper_chemins([chemin]))

    def test_un_dossier_d_addons(self):
        a, b = module(self.addons, "a"), module(self.addons, "b")
        os.makedirs(os.path.join(self.addons, "pas_un_module"))
        self.assertEqual(
            ([("a", a), ("b", b)], []), pm.developper_chemins([self.addons])
        )

    def test_filtre(self):
        module(self.addons, "a")
        b = module(self.addons, "b")
        self.assertEqual(([("b", b)], []), pm.developper_chemins([self.addons], ["b"]))

    def test_filtre_qui_ne_trouve_rien(self):
        module(self.addons, "a")
        _modules, erreurs = pm.developper_chemins([self.addons], ["zz"])
        self.assertIn("zz", erreurs[0])

    def test_chemin_absent_ou_vide(self):
        vide = os.path.join(self.tmp, "vide")
        os.makedirs(vide)
        _m, erreurs = pm.developper_chemins([os.path.join(self.tmp, "nulle"), vide])
        self.assertEqual(2, len(erreurs))

    def test_doublons(self):
        a1 = module(self.addons, "a")
        a2 = module(os.path.join(self.tmp, "autre"), "a")
        self.assertEqual({"a": [a1, a2]}, pm.doublons([("a", a1), ("a", a2)]))


# --------------------------------------------------------------------------- #
class TestCommandes(Base):
    def test_migrateur(self):
        cmd = pm.commande_migrateur("py", "/ad", "m", "16.0", "18.0", "/j.log")
        self.assertEqual(["py", "-m", "odoo_module_migrate"], cmd[:3])
        for option in ("--no-commit", "--no-pre-commit"):
            self.assertIn(option, cmd)
        self.assertEqual("16.0", cmd[cmd.index("--init-version-name") + 1])
        self.assertEqual("18.0", cmd[cmd.index("--target-version-name") + 1])
        self.assertEqual("/j.log", cmd[cmd.index("--log-path") + 1])
        self.assertEqual("m", cmd[cmd.index("--modules") + 1])

    def test_upgrade_code_autonome_et_borne_au_module(self):
        cmd = pm.commande_upgrade_code("/r", "py", "/ad", "m", "17.5-01-x")
        self.assertEqual(["py", os.path.join("/r", pm.UPGRADE_CODE)], cmd[:2])
        self.assertEqual("m/**/*", cmd[cmd.index("--glob") + 1])
        self.assertEqual("17.5-01-x", cmd[cmd.index("--script") + 1])
        self.assertEqual("/ad", cmd[cmd.index("--addons-path") + 1])

    def test_scripts_retenus(self):
        dossier = os.path.join(self.racine, pm.DOSSIER_SCRIPTS_UPGRADE_CODE)
        ecrire(os.path.join(dossier, "16.4-01-vieux.py"))
        ecrire(os.path.join(dossier, "18.3-01-futur.py"))
        self.assertEqual(
            ["16.4-01-vieux", "17.5-01-tree-to-list"],
            pm.scripts_upgrade_code(self.racine, "16.0", "18.0"),
        )
        self.assertEqual(
            ["17.5-01-tree-to-list"],
            pm.scripts_upgrade_code(self.racine, "17.0", "18.0"),
        )

    def test_upgrade_code_concerne(self):
        self.assertTrue(pm.upgrade_code_concerne("16.0", "18.0"))
        self.assertTrue(pm.upgrade_code_concerne("17.0", "19.0"))
        self.assertFalse(pm.upgrade_code_concerne("16.0", "17.0"))
        self.assertFalse(pm.upgrade_code_concerne("18.0", "19.0"))

    def test_migrateur_absent(self):
        shutil.rmtree(os.path.join(self.racine, pm.DOSSIER_MIGRATEUR))
        _p, _d, erreur = pm.trouver_migrateur(self.racine)
        self.assertIn("make repo_configure_all", erreur)

    def test_venv_du_migrateur_absent(self):
        shutil.rmtree(os.path.join(self.racine, pm.DOSSIER_MIGRATEUR, ".venv"))
        _p, _d, erreur = pm.trouver_migrateur(self.racine)
        self.assertIn("python3 -m venv .venv", erreur)
        self.assertIn("pip install -r requirements.txt", erreur)

    def test_migrateur_absent_refuse_avant_tout(self):
        shutil.rmtree(os.path.join(self.racine, pm.DOSSIER_MIGRATEUR))
        depot(os.path.dirname(module(self.addons, "a")))
        code, _s, erreur, lanceur = self.lancer_main(["--to", "18.0", self.addons])
        self.assertEqual(2, code)
        self.assertIn("make repo_configure_all", erreur)
        self.assertEqual([], lanceur.appels)


# --------------------------------------------------------------------------- #
class TestJournal(unittest.TestCase):
    ENTETE = "2026-01-31 10:00:00,123,123 odoo_module_migrate.log"

    def test_niveaux_suites_et_doublons(self):
        texte = (
            f"{self.ENTETE} INFO rien\n"
            f"{self.ENTETE} WARNING attention. File /x/m/a.py\n"
            f"{self.ENTETE} ERROR cassé\n"
            "File /x/m/b.py\n"
            f"{self.ENTETE} ERROR cassé\n"
            "File /x/m/b.py\n"
            f"{self.ENTETE} CRITICAL grave\n"
        )
        avertissements, erreurs = pm.lire_journal(texte, ("/x/m", "m"))
        self.assertEqual(["attention. File m/a.py"], avertissements)
        self.assertEqual(["cassé File m/b.py", "grave"], erreurs)


# --------------------------------------------------------------------------- #
class TestArbreGit(Base):
    def test_propre_sale_absent(self):
        chemin = module(self.addons, "a")
        self.assertEqual(pm.t("not in a git repository"), pm.etat_git(chemin))
        depot(self.addons)
        self.assertIsNone(pm.etat_git(chemin))
        ecrire(os.path.join(chemin, "nouveau.py"))
        self.assertIn("nouveau.py", pm.etat_git(chemin))

    def test_destination_a_naitre(self):
        depot(os.path.dirname(module(self.addons, "a")))
        self.assertIsNone(pm.etat_git(os.path.join(self.addons, "b")))

    def test_sale_refuse_sauf_force(self):
        chemin = module(self.addons, "a")
        depot(self.addons)
        ecrire(os.path.join(chemin, "nouveau.py"))
        code, _s, erreur, lanceur = self.lancer_main(["--to", "18.0", self.addons])
        self.assertEqual(2, code)
        self.assertIn("--force", erreur)
        self.assertEqual([], [c for c in lanceur.appels if c[0] != "git"])
        code, _s, _e, _l = self.lancer_main(["--to", "18.0", "--force", self.addons])
        self.assertEqual(0, code)

    def test_commit_refuse_un_arbre_sale_meme_force(self):
        chemin = module(self.addons, "a")
        depot(self.addons)
        ecrire(os.path.join(chemin, "nouveau.py"))
        code, _s, erreur, _l = self.lancer_main(
            ["--to", "18.0", "--commit", "--force", self.addons]
        )
        self.assertEqual(2, code)
        self.assertIn("--commit", erreur)

    def test_a_blanc_ne_verifie_rien(self):
        module(self.addons, "a")  # hors git
        code, _s, _e, _l = self.lancer_main(["--to", "18.0", "--dry-run", self.addons])
        self.assertEqual(0, code)


# --------------------------------------------------------------------------- #
class TestPortage(Base):
    def test_en_place_deux_etapes(self):
        chemin = module(self.addons, "a")
        depot(self.addons)
        code, sortie, _e, lanceur = self.lancer_main(["--to", "18.0", self.addons])
        self.assertEqual(0, code, sortie)
        self.assertIn("'18.0.1.0.0'", lire(os.path.join(chemin, "__manifest__.py")))
        self.assertIn("<list>", lire(os.path.join(chemin, "views", "vue.xml")))
        outils = [c for c in lanceur.appels if c[0] != "git"]
        self.assertEqual(2, len(outils))
        self.assertIn("17.5-01-tree-to-list", outils[1])
        self.assertNotIn("17.5-00-example", " ".join(outils[1]))
        # Rien n'est commité par défaut.
        self.assertIn("__manifest__.py", git(self.addons, "status", "--porcelain"))

    def test_rapport_json(self):
        module(self.addons, "a")
        depot(self.addons)
        code, sortie, _e, _l = self.lancer_main(["--to", "18.0", "--json", self.addons])
        self.assertEqual(0, code)
        rapport = json.loads(sortie)
        etapes = rapport["modules"][0]["steps"]
        self.assertEqual(
            ["odoo_module_migrate", "upgrade_code 17.5-01-tree-to-list"],
            [e["step"] for e in etapes],
        )
        self.assertEqual(["__manifest__.py"], etapes[0]["changed"]["modified"])
        self.assertEqual(["views/vue.xml"], etapes[1]["changed"]["modified"])
        # Avertissements et erreurs regroupés, doublons fondus, chemins
        # cités depuis le module.
        self.assertEqual(
            [{"module": "a", "message": "[18] Remove store=True. File a/models.py"}],
            rapport["warnings"],
        )
        self.assertEqual(1, len(rapport["errors"]))
        self.assertEqual([], rapport["failed"])

    def test_rapport_texte_liste_ce_qui_reste_a_faire(self):
        module(self.addons, "a")
        depot(self.addons)
        _c, sortie, _e, _l = self.lancer_main(["--to", "18.0", self.addons])
        self.assertIn("[a] [18] Remove store=True", sortie)
        self.assertIn("[a] message_post_with_view is gone.", sortie)
        self.assertIn("~ views/vue.xml", sortie)

    def test_a_blanc_n_ecrit_rien_et_montre_le_diff(self):
        chemin = module(self.addons, "a")
        avant = pm.empreinte(chemin)
        code, sortie, _e, lanceur = self.lancer_main(
            ["--from", "16.0", "--to", "18.0", "--dry-run", chemin]
        )
        self.assertEqual(0, code)
        self.assertEqual(avant, pm.empreinte(chemin))
        self.assertIn("-            <tree>", sortie)
        self.assertIn("+            <list>", sortie)
        self.assertIn("+++ b/a/__manifest__.py", sortie)
        dossier = lanceur.appels[0][lanceur.appels[0].index("--directory") + 1]
        self.assertFalse(os.path.exists(dossier), "copie temporaire laissée")

    def test_echec_arrete_le_module_et_sort_en_1(self):
        module(self.addons, "a")
        depot(self.addons)
        lanceur = FauxLanceur(rc_migrateur=1, stderr_migrateur="Traceback\nBoom")
        code, sortie, _e, lanceur = self.lancer_main(
            ["--to", "18.0", self.addons], lanceur
        )
        self.assertEqual(1, code)
        self.assertEqual(1, len([c for c in lanceur.appels if c[0] != "git"]))
        self.assertIn("| Boom", sortie)

    def test_trace_d_upgrade_code_est_un_echec(self):
        module(self.addons, "a")
        depot(self.addons)
        lanceur = FauxLanceur(rc_upgrade=1)
        with mock.patch.object(
            FauxLanceur,
            "upgrade_code",
            lambda self, c: subprocess.CompletedProcess(c, 1, "", "Traceback (x)"),
        ):
            code, _s, _e, _l = self.lancer_main(["--to", "18.0", self.addons], lanceur)
        self.assertEqual(1, code)

    def test_sans_odoo18_l_etape_est_sautee_et_dite(self):
        shutil.rmtree(os.path.join(self.racine, "odoo18.0"))
        module(self.addons, "a")
        depot(self.addons)
        code, sortie, _e, lanceur = self.lancer_main(["--to", "18.0", self.addons])
        self.assertEqual(0, code)
        self.assertIn("make install_odoo_18", sortie)
        self.assertEqual(1, len([c for c in lanceur.appels if c[0] != "git"]))

    def test_vers_17_pas_d_upgrade_code(self):
        module(self.addons, "a")
        depot(self.addons)
        _c, _s, _e, lanceur = self.lancer_main(["--to", "17.0", self.addons])
        self.assertEqual(1, len([c for c in lanceur.appels if c[0] != "git"]))

    def test_commit_par_etape(self):
        module(self.addons, "a")
        depot(self.addons)
        code, _s, _e, _l = self.lancer_main(["--to", "18.0", "--commit", self.addons])
        self.assertEqual(0, code)
        self.assertEqual(
            [
                "[MIG] a: upgrade_code 17.5-01-tree-to-list",
                "[MIG] a: Migration to 18.0",
                "init",
            ],
            git(self.addons, "log", "--format=%s").splitlines(),
        )
        self.assertEqual("", git(self.addons, "status", "--porcelain"))

    def test_copie_vers_un_autre_arbre(self):
        source = module(self.addons, "a")
        depot(self.addons)
        cible = os.path.join(self.tmp, "cible")
        ecrire(os.path.join(cible, "a", "perime.py"), "# ancien\n")
        depot(cible)
        code, sortie, _e, _l = self.lancer_main(
            ["--to", "18.0", "--copy-to", cible, self.addons]
        )
        self.assertEqual(0, code, sortie)
        self.assertIn("'16.0.1.0.0'", lire(os.path.join(source, "__manifest__.py")))
        porte = os.path.join(cible, "a")
        self.assertIn("'18.0.1.0.0'", lire(os.path.join(porte, "__manifest__.py")))
        self.assertFalse(os.path.exists(os.path.join(porte, "perime.py")))

    def test_copie_commitee_meme_sans_changement_d_etape(self):
        # Le faux migrateur ne touche qu'une version « 16.0. » : celle-ci
        # reste telle quelle, et seule la copie change le dépôt cible.
        module(self.addons, "a", version="17.0.1.0.0")
        depot(self.addons)
        cible = os.path.join(self.tmp, "cible")
        ecrire(os.path.join(cible, "LISEZMOI"), "x\n")
        depot(cible)
        code, sortie, _e, _l = self.lancer_main(
            ["--from", "16.0", "--to", "17.0", "--copy-to", cible, "--commit"]
            + [self.addons]
        )
        self.assertEqual(0, code, sortie)
        self.assertEqual("", git(cible, "status", "--porcelain"))
        self.assertEqual(
            "[MIG] a: Migration to 17.0", git(cible, "log", "-1", "--format=%s").strip()
        )

    def test_copie_sur_soi_meme_porte_en_place(self):
        chemin = module(self.addons, "a")
        depot(self.addons)
        code, _s, _e, _l = self.lancer_main(
            ["--to", "18.0", "--copy-to", self.addons, self.addons]
        )
        self.assertEqual(0, code)
        self.assertIn("<list>", lire(os.path.join(chemin, "views", "vue.xml")))

    def test_parallele_garde_l_ordre(self):
        for nom in ("c", "a", "b"):
            module(self.addons, nom)
        depot(self.addons)
        code, sortie, _e, _l = self.lancer_main(
            ["--to", "18.0", "--jobs", "3", "--json", self.addons]
        )
        self.assertEqual(0, code)
        noms = [m["name"] for m in json.loads(sortie)["modules"]]
        self.assertEqual(["a", "b", "c"], noms)


class LanceurInterrompu(FauxLanceur):
    """Le migrateur du module `a` reçoit Ctrl+C à mi-chemin, comme le vrai.

    Il écrit une moitié, envoie SIGINT au processus, attend que l'arrêt
    soit posé (le vrai serait tué alors), puis sort en 0 : le
    `except KeyboardInterrupt: pass` du migrateur OCA ne dit rien.
    """

    def migrateur(self, commande):
        if self.valeur(commande, "--modules") != "a":
            return super().migrateur(commande)
        dossier = self.valeur(commande, "--directory")
        ecrire(os.path.join(dossier, "a", "moitie.py"), "# part1\n")
        os.kill(os.getpid(), signal.SIGINT)
        pm.INTERRUPTION.wait(5)
        return subprocess.CompletedProcess(commande, 0, "", "")


class TestInterruption(Base):
    def setUp(self):
        super().setUp()
        # Un processus lancé en arrière-plan hérite de SIGINT ignoré.
        ancien = signal.signal(signal.SIGINT, signal.default_int_handler)
        self.addCleanup(signal.signal, signal.SIGINT, ancien)
        self.addCleanup(pm.INTERRUPTION.clear)

    def test_ctrl_c_ne_commite_rien_et_sort_en_130(self):
        module(self.addons, "a")
        b = module(self.addons, "b")
        depot(self.addons)
        code, sortie, _e, lanceur = self.lancer_main(
            ["--to", "17.0", "--commit", "--jobs", "1", self.addons],
            LanceurInterrompu(),
        )
        self.assertEqual(pm.CODE_INTERRUPTION, code, sortie)
        self.assertEqual(["init"], git(self.addons, "log", "--format=%s").splitlines())
        self.assertIn("'16.0.1.0.0'", lire(os.path.join(b, "__manifest__.py")))
        migrateurs = [c for c in lanceur.appels if pm.PAQUET_MIGRATEUR in c]
        self.assertEqual(1, len(migrateurs))
        self.assertIn(
            pm.t(
                "Interrupted, the stopped step is not committed, review it with git diff:"
            ),
            sortie,
        )
        self.assertIn(
            pm.t("Not ported, the stop came before their turn:") + " b", sortie
        )

    def test_l_arret_tue_l_outil_en_cours(self):
        dormeur = [sys.executable, "-c", "import time; time.sleep(60)"]
        resultat = {}
        fil = threading.Thread(
            target=lambda: resultat.setdefault(
                "fini",
                pm.executer(dormeur, capture_output=True, start_new_session=True),
            )
        )
        fil.start()
        for _ in range(200):
            if pm.PROCESSUS:
                break
            threading.Event().wait(0.01)
        pm.arreter_processus()
        fil.join(10)
        self.assertFalse(fil.is_alive())
        self.assertEqual(-signal.SIGTERM, resultat["fini"].returncode)
        # Un outil qui démarre après l'arrêt est tué aussitôt.
        self.assertNotEqual(0, pm.executer(dormeur, start_new_session=True).returncode)


# --------------------------------------------------------------------------- #
class TestCorrectifs(Base):
    def test_meme_chemin_deux_fois_porte_une_fois(self):
        chemin = module(self.addons, "a")
        depot(self.addons)
        code, _s, _e, lanceur = self.lancer_main(["--to", "17.0", self.addons, chemin])
        self.assertEqual(0, code)
        self.assertEqual(
            1, len([c for c in lanceur.appels if pm.PAQUET_MIGRATEUR in c])
        )

    def test_meme_nom_deux_chemins_refuse_sans_copy_to(self):
        module(self.addons, "a")
        autre = os.path.join(self.tmp, "autre")
        module(autre, "a")
        depot(self.addons)
        depot(autre)
        code, _s, erreur, lanceur = self.lancer_main(
            ["--to", "17.0", self.addons, autre]
        )
        self.assertEqual(2, code)
        self.assertIn(pm.t("Two modules carry the same name:"), erreur)
        self.assertEqual([], [c for c in lanceur.appels if c[0] != "git"])

    def test_resultats_ranges_par_chemin(self):
        modules = [("a", "/x/a"), ("a", "/y/a")]
        options = {"jobs": 2, "from": "16.0", "to": "17.0", "dry_run": False}
        options["commit"] = False

        def porter_module(entree, _options):
            statut = "failed" if entree["path"] == "/x/a" else "ok"
            return {**entree, "steps": [], "status": statut}

        with mock.patch.object(pm, "porter_module", porter_module):
            rapport = pm.porter(modules, options)
        self.assertEqual(["failed", "ok"], [m["status"] for m in rapport["modules"]])
        self.assertEqual(["a"], rapport["failed"])

    def test_dossier_migrations_retire_sans_le_shell(self):
        self.assertIn(
            "--no-remove-migration-folder",
            pm.commande_migrateur("py", "/ad", "m", "16.0", "17.0", "/j"),
        )
        espace = os.path.join(self.tmp, "a b")
        temoin = os.path.join(self.tmp, "a", "garder.txt")
        ecrire(temoin, "x\n")
        chemin = module(espace, "mod")
        ecrire(os.path.join(chemin, "migrations", "16.0.1.0.1", "post-migrate.py"))
        depot(espace)
        code, sortie, _e, _l = self.lancer_main(["--to", "17.0", chemin])
        self.assertEqual(0, code, sortie)
        self.assertFalse(os.path.exists(os.path.join(chemin, "migrations")))
        self.assertTrue(os.path.isfile(temoin))
        self.assertIn("- migrations/16.0.1.0.1/post-migrate.py", sortie)

    def test_openerp_dans_un_chemin_a_espace_refuse(self):
        chemin = os.path.join(self.tmp, "a b", "vieux")
        ecrire(os.path.join(chemin, "__openerp__.py"), "{'version': '12.0.1.0.0'}")
        depot(os.path.dirname(chemin))
        code, _s, erreur, lanceur = self.lancer_main(["--to", "13.0", chemin])
        self.assertEqual(2, code)
        self.assertIn("__manifest__.py", erreur)
        self.assertEqual([], [c for c in lanceur.appels if c[0] != "git"])

    def test_commit_refuse_une_tete_detachee(self):
        module(self.addons, "a")
        depot(self.addons)
        git(self.addons, "checkout", "-q", "--detach")
        code, _s, erreur, lanceur = self.lancer_main(
            ["--to", "17.0", "--commit", self.addons]
        )
        self.assertEqual(2, code)
        self.assertIn(
            pm.t("HEAD is detached, a commit would belong to no branch."), erreur
        )
        self.assertIn("switch -c dev/<name>", erreur)
        self.assertEqual([], [c for c in lanceur.appels if c[0] != "git"])

    def test_tete_detachee_dans_l_arbre_d_erplibre(self):
        depot_addons = os.path.join(self.racine, "odoo18.0", "addons", "OCA_web")
        module(depot_addons, "a")
        depot(depot_addons)
        git(depot_addons, "checkout", "-q", "--detach")
        raison = pm.raison_tete_detachee(os.path.join(depot_addons, "a"), self.racine)
        self.assertIn(
            "script/git/manifest_repo.py branch odoo18.0/addons/OCA_web dev/<name>",
            raison,
        )

    def test_virgule_dans_le_dossier_d_addons(self):
        virgule = os.path.join(self.tmp, "e,f")
        chemin = module(virgule, "a")
        depot(virgule)
        code, sortie, _e, lanceur = self.lancer_main(
            ["--from", "17.0", "--to", "18.0", chemin]
        )
        self.assertEqual(0, code, sortie)
        self.assertIn("<list>", lire(os.path.join(chemin, "views", "vue.xml")))
        (upgrade,) = [c for c in lanceur.appels if "--addons-path" in c]
        self.assertNotIn(",", FauxLanceur.valeur(upgrade, "--addons-path"))

    def test_chemin_ignore_par_git_n_est_pas_propre(self):
        racine = os.path.join(self.tmp, "erplibre")
        ecrire(os.path.join(racine, ".gitignore"), "odoo*/addons\n")
        depot(racine)
        chemin = module(os.path.join(racine, "odoo18.0", "addons", "addons"), "m")
        self.assertEqual(pm.t("ignored by its git repository"), pm.etat_git(chemin))
        a_naitre = os.path.join(os.path.dirname(chemin), "n")
        self.assertEqual(pm.t("ignored by its git repository"), pm.etat_git(a_naitre))
        code, _s, erreur, _l = self.lancer_main(["--to", "19.0", chemin])
        self.assertEqual(2, code)
        self.assertIn("--force", erreur)

    def test_a_blanc_et_commit_refuses_ensemble(self):
        module(self.addons, "a")
        code, _s, erreur, lanceur = self.lancer_main(
            ["--to", "17.0", "--dry-run", "--commit", self.addons]
        )
        self.assertEqual(2, code)
        self.assertIn(pm.t("A dry run writes nothing: it cannot commit."), erreur)
        self.assertEqual([], lanceur.appels)
        self.assertIn(
            pm.t("A dry run writes nothing: it cannot commit."),
            pm.erreurs_formulaire(
                {"to": "18.0", "paths": ["x"], "dry_run": True, "commit": True}
            ),
        )

    def test_python_du_migrateur_relatif_rendu_absolu(self):
        appel = os.path.join(self.tmp, "appel")
        faux_python(os.path.join(appel, "mvenv", "bin", "python"))
        module(self.addons, "a")
        dossier = os.getcwd()
        os.chdir(appel)
        self.addCleanup(os.chdir, dossier)
        code, sortie, _e, lanceur = self.lancer_main(
            ["--to", "17.0", "--dry-run", "--migrator-python", "mvenv/bin/python"]
            + [self.addons]
        )
        self.assertEqual(0, code, sortie)
        (migrateur,) = [c for c in lanceur.appels if pm.PAQUET_MIGRATEUR in c]
        self.assertEqual(os.path.join(appel, "mvenv", "bin", "python"), migrateur[0])


# --------------------------------------------------------------------------- #
class TestSansArgument(Base):
    def test_sans_terminal_usage_et_exemple(self):
        with mock.patch.object(sys.stdin, "isatty", return_value=False):
            with mock.patch("script.todo.textual_setup.ensure") as ensure:
                code, sortie, erreur, _l = self.lancer_main([])
        self.assertEqual(2, code)
        self.assertEqual("", sortie)
        self.assertIn("--from 16.0 --to 18.0", erreur)
        ensure.assert_not_called()

    def test_terminal_ouvre_le_formulaire(self):
        with (
            mock.patch.object(sys.stdin, "isatty", return_value=True),
            mock.patch.object(sys.stdout, "isatty", return_value=True, create=True),
            mock.patch.object(pm, "ouvrir_formulaire", return_value=None) as ouvrir,
        ):
            code = pm.main([], racine=self.racine)
        self.assertEqual(2, code)
        ouvrir.assert_called_once_with(self.racine)


# --------------------------------------------------------------------------- #
class TestFormulaireLogique(Base):
    def test_contexte_liste_les_depots(self):
        os.makedirs(os.path.join(self.racine, "odoo16.0", "addons", "OCA_web"))
        ctx = pm.contexte_formulaire(self.racine)
        self.assertEqual(
            [os.path.join("odoo16.0", "addons", "OCA_web")], ctx["repositories"]["16.0"]
        )
        self.assertIn("18.0", ctx["targets"])

    def test_erreurs(self):
        self.assertEqual(
            [],
            pm.erreurs_formulaire(
                {"from": "16.0", "to": "18.0", "paths": ["x"], "jobs": "2"}
            ),
        )
        erreurs = pm.erreurs_formulaire(
            {"from": "18.0", "to": "17.0", "paths": [], "jobs": "0"}
        )
        self.assertEqual(3, len(erreurs))

    def test_argv(self):
        argv = pm.argv_depuis_formulaire(
            {
                "from": None,
                "to": "18.0",
                "paths": ["/r/x"],
                "modules": " a, ,b ",
                "dry_run": True,
                "commit": False,
                "jobs": "3",
            }
        )
        self.assertEqual(
            ["--to", "18.0", "--modules", "a,b", "--dry-run", "--jobs", "3", "/r/x"],
            argv,
        )
        # L'argv se relit par le même analyseur que la ligne de commande.
        self.assertEqual(["/r/x"], pm.parser().parse_args(argv).paths)


class FausseApp:
    """Une app dont suspend() note l'entrée et la SORTIE NORMALE du bloc :
    textual ne reprend l'écran que dans ce cas. `a_la_reprise` s'exécute
    juste avant la reprise, terminal encore suspendu."""

    def __init__(self, a_la_reprise=None):
        self.journal = []
        self.a_la_reprise = a_la_reprise

    @contextlib.contextmanager
    def suspend(self):
        self.journal.append("suspendue")
        yield
        if self.a_la_reprise:
            self.a_la_reprise()
        self.journal.append("reprise")


def faux_navigateur(journal, choix=(), lever=None, pendant=None):
    """Un FileBrowser qui note ses arguments, rappelle chaque choix, appelle
    `pendant`, puis lève `lever` s'il est donné."""

    class Navigateur:
        def __init__(self, depart, rappel, open_dir=False):
            journal.append(("init", depart, open_dir))
            self.rappel = rappel

        def run_main_frame(self):
            journal.append("boucle")
            for chemin in choix:
                self.rappel(chemin)
            if pendant is not None:
                pendant()
            if lever is not None:
                raise lever

    return Navigateur


class TestParcourir(Base):
    """Le départ du navigateur, l'ajout du dossier choisi, et le vrai
    parcourir_dossier devant une app et un navigateur factices."""

    def setUp(self):
        super().setUp()
        from script.migration import port_module_tui
        from script.todo import todo_file_browser

        self.tui = port_module_tui
        self.fb = todo_file_browser
        self.ctx = {"root": self.racine}

    def test_depart_dans_les_addons_de_la_source_puis_de_la_cible(self):
        cible = os.path.join(self.racine, "odoo18.0", "addons")
        source = os.path.join(self.racine, "odoo16.0", "addons")
        os.makedirs(cible)
        self.assertEqual(cible, self.tui.depart_parcours(self.ctx, "auto", "18.0", ""))
        os.makedirs(source)
        self.assertEqual(source, self.tui.depart_parcours(self.ctx, "16.0", "18.0", ""))

    def test_depart_a_cote_du_dernier_dossier_saisi(self):
        depot = os.path.join(self.addons, "depot_a")
        os.makedirs(depot)
        saisie = f"{depot}, /chemin/qui/n/existe/pas"
        self.assertEqual(
            self.addons, self.tui.depart_parcours(self.ctx, "auto", "18.0", saisie)
        )

    def test_depart_a_la_racine_sans_dossier_d_addons(self):
        self.assertEqual(
            self.racine, self.tui.depart_parcours(self.ctx, "auto", "18.0", "")
        )

    def test_ajout_a_la_suite_sans_doublon(self):
        self.assertEqual("/a", self.tui.ajouter_chemin("", "/a"))
        self.assertEqual("/a, /b", self.tui.ajouter_chemin(" /a ,", "/b"))
        self.assertIsNone(self.tui.ajouter_chemin("/a, /b", "/b/"))

    def test_tilde_lu_comme_port_module_le_lit(self):
        """port_module.py ne développe pas `~` : le formulaire non plus, sans
        quoi le dossier parcouru passerait pour un doublon de `~/x`."""
        maison = os.path.expanduser("~")
        self.assertEqual(f"~, {maison}", self.tui.ajouter_chemin("~", maison))

    def parcourir(self, a_la_reprise=None, **kw):
        app, journal = FausseApp(a_la_reprise), []
        with mock.patch.object(
            self.fb, "FileBrowser", faux_navigateur(journal, **kw), create=True
        ):
            try:
                rendu = self.tui.parcourir_dossier(app, "/depart")
            except BaseException as exc:
                rendu = exc
        return rendu, app.journal, journal

    def test_le_navigateur_choisit_un_dossier(self):
        rendu, app, nav = self.parcourir(choix=["/x", "/y"])
        self.assertEqual("/y", rendu)
        self.assertEqual(["suspendue", "reprise"], app)
        self.assertEqual([("init", "/depart", True), "boucle"], nav)

    def test_ctrl_c_annule_le_navigateur_seul(self):
        avant = signal.getsignal(signal.SIGINT)
        rendu, app, _ = self.parcourir(choix=["/x"], lever=KeyboardInterrupt())
        self.assertEqual("", rendu)
        self.assertEqual(["suspendue", "reprise"], app)
        self.assertIs(avant, signal.getsignal(signal.SIGINT))

    def gestionnaire_du_formulaire(self):
        """Un SIGINT d'avant l'appel, à la place de celui d'asyncio qui
        annulerait le formulaire : il note chaque signal reçu."""
        recus = []
        precedent = signal.signal(signal.SIGINT, lambda *a: recus.append(a[0]))
        self.addCleanup(signal.signal, signal.SIGINT, precedent)
        return recus, signal.getsignal(signal.SIGINT)

    def test_sigint_annule_le_navigateur_pas_le_formulaire(self):
        recus, gestionnaire = self.gestionnaire_du_formulaire()
        rendu, app, _ = self.parcourir(
            choix=["/x"], pendant=lambda: signal.raise_signal(signal.SIGINT)
        )
        self.assertEqual("", rendu)
        self.assertEqual(["suspendue", "reprise"], app)
        self.assertEqual([], recus)
        self.assertIs(gestionnaire, signal.getsignal(signal.SIGINT))

    def test_second_sigint_avant_la_reprise_ignore(self):
        """Un second Ctrl+C arrive quand le navigateur est fermé mais le
        terminal encore suspendu : il ne doit ni lever ni annuler."""
        recus, gestionnaire = self.gestionnaire_du_formulaire()
        rendu, app, _ = self.parcourir(
            a_la_reprise=lambda: signal.raise_signal(signal.SIGINT),
            pendant=lambda: signal.raise_signal(signal.SIGINT),
        )
        self.assertEqual("", rendu)
        self.assertEqual(["suspendue", "reprise"], app)
        self.assertEqual([], recus)
        self.assertIs(gestionnaire, signal.getsignal(signal.SIGINT))

    def test_sigint_apres_un_choix_avant_la_reprise_ignore(self):
        """Le navigateur a rendu un dossier ; un Ctrl+C arrive avant la
        reprise : le choix reste, rien ne lève."""
        recus, gestionnaire = self.gestionnaire_du_formulaire()
        rendu, app, _ = self.parcourir(
            choix=["/x"], a_la_reprise=lambda: signal.raise_signal(signal.SIGINT)
        )
        self.assertEqual("/x", rendu)
        self.assertEqual(["suspendue", "reprise"], app)
        self.assertEqual([], recus)
        self.assertIs(gestionnaire, signal.getsignal(signal.SIGINT))

    def test_une_erreur_du_navigateur_sort_apres_la_reprise(self):
        rendu, app, _ = self.parcourir(lever=OSError("illisible"))
        self.assertIsInstance(rendu, OSError)
        self.assertEqual(["suspendue", "reprise"], app)

    def test_urwid_qui_ne_s_importe_pas_leve_apres_la_reprise(self):
        """urwid s'importe dans la suspension, où sys.stdout est le vrai
        terminal ; son échec ne doit pas laisser l'écran suspendu."""
        app = FausseApp()
        with mock.patch.object(
            self.fb, "_file_browser", side_effect=ImportError("wcwidth")
        ):
            with self.assertRaises(ImportError):
                self.tui.parcourir_dossier(app, "/depart")
        self.assertEqual(["suspendue", "reprise"], app.journal)


@unittest.skipUnless(TEXTUAL, SANS_TEXTUAL)
class TestFormulaireEcran(Base):
    def setUp(self):
        super().setUp()
        for version, nom in (("16.0", "OCA_web"), ("17.0", "OCA_tools")):
            os.makedirs(os.path.join(self.racine, f"odoo{version}", "addons", nom))
        from script.migration import port_module_tui

        self.tui = port_module_tui
        self.ctx = pm.contexte_formulaire(self.racine)

    def piloter(self, scenario):
        app = self.tui.run_tui(self.ctx, run_app=False)

        async def tourner():
            async with app.run_test(size=(110, 60)) as pilote:
                await pilote.pause()
                await scenario(app, pilote)

        asyncio.run(tourner())
        return app

    def test_lancer_sans_chemin_refuse_puis_accepte(self):
        from textual.widgets import Select, SelectionList, Static

        etat = {}

        async def scenario(app, pilote):
            await pilote.press("f5")
            await pilote.pause()
            etat["erreur"] = str(app.query_one("#erreurs", Static).render())
            etat["avant"] = app._resultat["valeurs"]
            app.query_one("#source", Select).value = "16.0"
            await pilote.pause()
            liste = app.query_one("#depots", SelectionList)
            etat["options"] = liste.option_count
            liste.select(os.path.join("odoo16.0", "addons", "OCA_web"))
            await pilote.pause()
            await pilote.press("f5")
            await pilote.pause()

        app = self.piloter(scenario)
        self.assertIn(pm.t("Choose at least one path."), etat["erreur"])
        self.assertIsNone(etat["avant"])
        self.assertEqual(1, etat["options"])
        valeurs = app._resultat["valeurs"]
        self.assertEqual("16.0", valeurs["from"])
        self.assertEqual("18.0", valeurs["to"])
        self.assertTrue(valeurs["dry_run"])
        self.assertEqual(
            [os.path.join(self.racine, "odoo16.0", "addons", "OCA_web")],
            valeurs["paths"],
        )

    def test_echap_annule(self):
        async def scenario(app, pilote):
            await pilote.press("escape")
            await pilote.pause()

        self.assertIsNone(self.piloter(scenario)._resultat["valeurs"])

    def presser_parcourir(self):
        from textual.widgets import Input, Static

        etat = {}

        async def scenario(app, pilote):
            app.query_one("#chemins", Input).value = "/deja/la"
            await pilote.click("#parcourir")
            await pilote.pause()
            etat["chemins"] = app.query_one("#chemins", Input).value
            etat["erreur"] = str(app.query_one("#erreurs", Static).render())
            etat["focus"] = app.focused.id if app.focused else None

        self.piloter(scenario)
        return etat

    def test_parcourir_ajoute_le_dossier_choisi(self):
        with mock.patch.object(
            self.tui, "parcourir_dossier", return_value="/choisi"
        ) as parcourir:
            etat = self.presser_parcourir()
        self.assertEqual("/deja/la, /choisi", etat["chemins"])
        self.assertEqual("chemins", etat["focus"])
        # Le départ est la racine : ni /deja/la ni odoo18.0/addons n'existent.
        self.assertEqual(self.racine, parcourir.call_args.args[1])

    def test_parcourir_annule_ne_change_rien(self):
        with mock.patch.object(self.tui, "parcourir_dossier", return_value=""):
            etat = self.presser_parcourir()
        self.assertEqual("/deja/la", etat["chemins"])

    def test_parcourir_sans_urwid_propose_la_saisie(self):
        with mock.patch.object(
            self.tui,
            "parcourir_dossier",
            side_effect=ModuleNotFoundError("urwid", name="urwid"),
        ):
            etat = self.presser_parcourir()
        self.assertIn(pm.t("urwid is not installed: type the path."), etat["erreur"])
        self.assertEqual("/deja/la", etat["chemins"])

    def test_parcourir_refuse_une_virgule(self):
        with mock.patch.object(self.tui, "parcourir_dossier", return_value="/a,b"):
            etat = self.presser_parcourir()
        self.assertEqual("/deja/la", etat["chemins"])
        self.assertIn("/a,b", etat["erreur"])

    def test_parcourir_dit_le_doublon(self):
        with mock.patch.object(self.tui, "parcourir_dossier", return_value="/deja/la/"):
            etat = self.presser_parcourir()
        self.assertEqual("/deja/la", etat["chemins"])
        self.assertIn(
            pm.t("Already in the list: {path}").format(path="/deja/la/"),
            etat["erreur"],
        )

    def test_parcourir_dependance_d_urwid_cassee_dit_la_cause(self):
        with mock.patch.object(
            self.tui,
            "parcourir_dossier",
            side_effect=ModuleNotFoundError("wcwidth", name="wcwidth"),
        ):
            etat = self.presser_parcourir()
        self.assertIn("wcwidth", etat["erreur"])
        self.assertNotIn(pm.t("urwid is not installed: type the path."), etat["erreur"])

    def test_parcourir_annule_efface_le_message(self):
        from textual.widgets import Static

        etat = {}

        async def scenario(app, pilote):
            with mock.patch.object(self.tui, "parcourir_dossier", return_value="/a,b"):
                await pilote.click("#parcourir")
                await pilote.pause()
            etat["avant"] = str(app.query_one("#erreurs", Static).render())
            with mock.patch.object(self.tui, "parcourir_dossier", return_value=""):
                await pilote.click("#parcourir")
                await pilote.pause()
            etat["apres"] = str(app.query_one("#erreurs", Static).render())

        self.piloter(scenario)
        self.assertIn("/a,b", etat["avant"])
        self.assertEqual("", etat["apres"].strip())

    def test_parcourir_erreur_du_navigateur_affichee(self):
        with mock.patch.object(
            self.tui, "parcourir_dossier", side_effect=OSError("illisible")
        ):
            etat = self.presser_parcourir()
        self.assertIn("illisible", etat["erreur"])

    def test_parcourir_sans_terminal_propose_la_saisie(self):
        """Le vrai parcourir_dossier : sans écran, textual refuse de se
        suspendre, et le formulaire le dit au lieu de lever."""
        etat = self.presser_parcourir()
        self.assertIn(
            pm.t("This terminal cannot open the browser: type the path."),
            etat["erreur"],
        )
        self.assertEqual("chemins", etat["focus"])

    def test_source_lue_dans_les_manifestes_montre_tout(self):
        self.assertEqual(2, len(self.tui.depots_pour(self.ctx, self.tui.SOURCE_AUTO)))
        self.assertEqual(1, len(self.tui.depots_pour(self.ctx, "17.0")))


# --------------------------------------------------------------------------- #
class TestTodoUpgrade(Base):
    """Le menu TODO ne bâtit plus les commandes du migrateur : il appelle
    port_module.py, un appel par palier et par dossier d'addons cible."""

    def setUp(self):
        super().setUp()
        from script.todo import todo_upgrade

        self.tu = todo_upgrade
        self.dossier = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, self.dossier)

    @staticmethod
    def entree(nom, source="odoo16.0/addons/R", cible="odoo17.0/addons/R"):
        return {
            "source_version_odoo": 16,
            "target_version_odoo": 17,
            "source_addons_path": source,
            "target_addons_path": cible,
            "source_module_path": f"{source}/{nom}",
        }

    def test_commandes(self):
        for nom in ("a", "b"):
            module("odoo16.0/addons/R", nom)
        module(os.path.join(self.tmp, "hors"), "c")
        modules = [self.entree("a"), self.entree("b")]
        modules.append(self.entree("c", os.path.join(self.tmp, "hors"), "hors"))
        modules[-1]["target_addons_path"] = os.path.join(self.tmp, "hors")
        lst_cmd, absents = self.tu.port_module_commands(modules)
        self.assertEqual([], absents)
        self.assertEqual(2, len(lst_cmd))
        # La série se lit dans les manifestes : port_module.py la vérifie.
        self.assertIn("script/migration/port_module.py --to 17.0", lst_cmd[0])
        self.assertNotIn("--from", lst_cmd[0])
        self.assertIn("--copy-to odoo17.0/addons/R", lst_cmd[0])
        self.assertIn("odoo16.0/addons/R/a odoo16.0/addons/R/b", lst_cmd[0])
        self.assertNotIn("--copy-to", lst_cmd[1])

    def test_module_absent_ecarte_du_lot(self):
        module("odoo16.0/addons/addons", "a")
        lst_cmd, absents = self.tu.port_module_commands(
            [self.entree("a", "odoo16.0/addons/addons", "odoo17.0/addons/addons")]
            + [self.entree("b", "odoo16.0/addons/addons", "odoo17.0/addons/addons")]
        )
        self.assertEqual(["odoo16.0/addons/addons/b"], absents)
        self.assertEqual(1, len(lst_cmd))
        self.assertTrue(lst_cmd[0].endswith(" odoo16.0/addons/addons/a"))

    def test_from_seulement_pour_un_manifeste_sans_serie(self):
        module("odoo16.0/addons/R", "a")
        module("odoo16.0/addons/R", "b", version="1.0")
        module("odoo16.0/addons/R", "c", version="15.0.1.0.0")
        lst_cmd, _absents = self.tu.port_module_commands(
            [self.entree(nom) for nom in ("a", "b", "c")]
        )
        self.assertEqual(3, len(lst_cmd))
        avec_from = [c for c in lst_cmd if "--from" in c]
        self.assertEqual(1, len(avec_from))
        self.assertIn("--from 16.0 --to 17.0", avec_from[0])
        self.assertTrue(avec_from[0].endswith("/b"))

    def test_force_seulement_vers_une_cible_a_naitre(self):
        module("odoo16.0/addons/R", "a")
        module("odoo16.0/addons/R", "b")
        module("odoo17.0/addons/R", "b")
        lst_cmd, _absents = self.tu.port_module_commands(
            [self.entree("a"), self.entree("b")]
        )
        self.assertEqual(2, len(lst_cmd))
        self.assertIn("--force", lst_cmd[0])
        self.assertTrue(lst_cmd[0].endswith("/a"))
        self.assertNotIn("--force", lst_cmd[1])

    def test_echec_du_portage_arrete_et_le_dit(self):
        module("odoo16.0/addons/R", "a")
        upgrade = self.tu.TodoUpgrade(None)
        with (
            mock.patch.object(
                upgrade, "check_and_clone_source_to_target_migration_code"
            ),
            mock.patch.object(
                upgrade, "todo_upgrade_execute", return_value=(2, "cmd")
            ) as execute,
            mock.patch.object(upgrade, "ask") as ask,
            redirect_stdout(io.StringIO()) as sortie,
        ):
            fait = upgrade.internal_module_upgrade(17, [self.entree("a")], [])
        self.assertFalse(fait)
        execute.assert_called_once()
        ask.assert_not_called()
        self.assertIn(pm.t("FAILED (status") + " 2", sortie.getvalue())

    def test_succes_du_portage(self):
        module("odoo16.0/addons/R", "a")
        upgrade = self.tu.TodoUpgrade(None)
        with (
            mock.patch.object(
                upgrade, "check_and_clone_source_to_target_migration_code"
            ),
            mock.patch.object(upgrade, "todo_upgrade_execute", return_value=(0, "c")),
            mock.patch.object(upgrade, "ask", return_value=""),
            redirect_stdout(io.StringIO()),
        ):
            self.assertTrue(upgrade.internal_module_upgrade(18, [self.entree("a")], []))

    def test_barre_oblique_finale_du_chemin(self):
        module("odoo16.0/addons/R", "a")
        upgrade = self.tu.TodoUpgrade(None)
        recu = {}

        def porter(next_version, modules, _clones):
            recu["modules"] = modules
            return False

        with (
            mock.patch.object(
                self.tu, "UPGRADE_DATABASE_CONFIG_LOG", os.path.join(self.tmp, "x")
            ),
            mock.patch(
                "builtins.input",
                side_effect=["m", "p", "odoo16.0/addons/R/a/", "16", "17"],
            ),
            mock.patch.object(upgrade, "switch_odoo"),
            mock.patch.object(upgrade, "install_OCA_odoo_module_migrator"),
            mock.patch.object(upgrade, "internal_module_upgrade", porter),
            redirect_stdout(io.StringIO()),
        ):
            upgrade.execute_module_upgrade()
        (dct,) = recu["modules"]
        self.assertEqual("a", dct["module_name"])
        self.assertEqual("odoo17.0/addons/R", dct["target_addons_path"])
        self.assertEqual("odoo16.0/addons/R/a", dct["source_module_path"])

    def test_plus_de_commande_inline(self):
        chemin = os.path.join(
            os.path.dirname(__file__), "..", "script", "todo", "todo_upgrade.py"
        )
        source = lire(chemin)
        self.assertNotIn("python -m odoo_module_migrate", source)
        self.assertNotIn("odoo_upgrade_code_with_dir_module", source)


if __name__ == "__main__":
    unittest.main()
