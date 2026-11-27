#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Outils en ligne de commande du générateur de code.

Couvre trois scripts de script/code_generator :

- new_project.py : ProjectManagement valide ses répertoires, réécrit les
  hooks.py des modules générés, complète l'addons_path d'une copie de la
  configuration Odoo et enchaîne les commandes de génération ;
- search_class_model.py : main() relève les modèles et leurs champs d'un
  module par lecture AST, et réécrit le hooks.py d'un gabarit ;
- create_from_existing_module.py : main() refuse un répertoire absent.

Tout est hermétique : os.system, git.Repo, uuid et tempfile.mkstemp sont
remplacés par des doublures, et les fichiers vivent dans un répertoire
temporaire. Chaque script est chargé sous un nom propre à ce fichier, avec
logging.basicConfig neutralisé : l'import ne touche pas la journalisation
du processus. new_project.py lit `.odoo-version` dans le répertoire courant
à l'import ; il est chargé depuis un répertoire temporaire qui en porte un.
"""

import ast
import contextlib
import importlib.util
import io
import json
import logging
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from git.exc import InvalidGitRepositoryError, NoSuchPathError

RACINE = Path(__file__).resolve().parent.parent
DOSSIER_CG = RACINE / "script" / "code_generator"

VERSION_ODOO = "18.0"

_PILE = contextlib.ExitStack()
np_mod = None
scm = None
cfem = None


def _charger(nom, fichier, dossier_courant):
    """Exécute `fichier` comme un module nommé `nom`, depuis
    `dossier_courant`, sans l'inscrire dans sys.modules."""
    spec = importlib.util.spec_from_file_location(nom, DOSSIER_CG / fichier)
    module = importlib.util.module_from_spec(spec)
    ancien = os.getcwd()
    os.chdir(dossier_courant)
    try:
        with mock.patch("logging.basicConfig"):
            spec.loader.exec_module(module)
    finally:
        os.chdir(ancien)
    return module


def _faire_taire(module):
    """Coupe la sortie du logger du module ; assertLogs reste utilisable."""
    journal = module._logger
    ancien = journal.propagate
    gestionnaire = logging.NullHandler()
    journal.addHandler(gestionnaire)
    journal.propagate = False
    _PILE.callback(setattr, journal, "propagate", ancien)
    _PILE.callback(journal.removeHandler, gestionnaire)


def setUpModule():
    global np_mod, scm, cfem
    dossier = tempfile.mkdtemp()
    _PILE.callback(shutil.rmtree, dossier, ignore_errors=True)
    with open(os.path.join(dossier, ".odoo-version"), "w") as f:
        f.write(VERSION_ODOO)
    np_mod = _charger("cg_outils_new_project", "new_project.py", dossier)
    scm = _charger(
        "cg_outils_search_class_model", "search_class_model.py", dossier
    )
    cfem = _charger(
        "cg_outils_create_from_existing",
        "create_from_existing_module.py",
        dossier,
    )
    for module in (np_mod, scm, cfem):
        _faire_taire(module)


def tearDownModule():
    _PILE.close()


class _AvecDossier(unittest.TestCase):
    """Fournit self.tmp, un répertoire temporaire détruit après le test."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def ecrire(self, relatif, contenu):
        chemin = os.path.join(self.tmp, relatif)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w") as f:
            f.write(contenu)
        return chemin

    def lire(self, chemin):
        with open(chemin) as f:
            return f.read()


# ---------------------------------------------------------------------------
# new_project.py
# ---------------------------------------------------------------------------


class TestNewProjectImport(_AvecDossier):
    def test_version_odoo_absente_arrete_le_script(self):
        """Sans `.odoo-version` dans le répertoire courant, l'import
        journalise l'absence et sort avec le code 1."""
        with self.assertLogs("cg_outils_np_sans_version", "ERROR") as journal:
            with self.assertRaises(SystemExit) as sortie:
                _charger(
                    "cg_outils_np_sans_version", "new_project.py", self.tmp
                )
        self.assertEqual(sortie.exception.code, 1)
        self.assertIn(".odoo-version", journal.output[0])

    def test_repertoire_des_gabarits_porte_la_version(self):
        """Le répertoire de code_generator_demo se compose avec la version
        lue dans `.odoo-version`."""
        self.assertEqual(
            np_mod.CODE_GENERATOR_DIRECTORY,
            f"./odoo{VERSION_ODOO}/addons/"
            "TechnoLibre_odoo-code-generator-template/",
        )

    def test_version_suivie_d_un_saut_de_ligne(self):
        """Un `.odoo-version` terminé par un saut de ligne, comme l'écrivent
        la plupart des éditeurs, donne une version sans ce saut de ligne :
        il n'entre dans aucun des chemins composés."""
        self.ecrire(".odoo-version", VERSION_ODOO + "\n")
        module = _charger("cg_outils_np_saut", "new_project.py", self.tmp)
        self.assertNotIn("\n", module.CODE_GENERATOR_DIRECTORY)


class TestProjectManagementInit(_AvecDossier):
    def test_noms_derives_du_module(self):
        """Sans nom explicite, le code_generator et le gabarit se nomment
        d'après le module, et la configuration vide ne déclare aucun
        modèle."""
        projet = np_mod.ProjectManagement("demo_article", self.tmp)
        self.assertEqual(projet.msg_error, "")
        self.assertEqual(projet.cg_name, "code_generator_demo_article")
        self.assertEqual(
            projet.template_name, "code_generator_template_demo_article"
        )
        self.assertEqual(projet.cg_directory, self.tmp)
        self.assertEqual(projet.template_directory, self.tmp)
        self.assertEqual(projet.config, {})
        self.assertEqual(projet.config_lst_model, [])

    def test_noms_explicites_conserves(self):
        """Des noms de code_generator et de gabarit fournis priment sur les
        noms dérivés."""
        projet = np_mod.ProjectManagement(
            "demo_article",
            self.tmp,
            cg_name="demo_cg",
            template_name="demo_gabarit",
        )
        self.assertEqual(projet.cg_name, "demo_cg")
        self.assertEqual(projet.template_name, "demo_gabarit")

    def test_configuration_json_lue(self):
        """La configuration JSON fournit la liste des modèles."""
        config = {"model": [{"name": "demo.article", "fields": []}]}
        projet = np_mod.ProjectManagement(
            "demo_article", self.tmp, config=json.dumps(config)
        )
        self.assertEqual(projet.config, config)
        self.assertEqual(
            projet.config_lst_model, [{"name": "demo.article", "fields": []}]
        )

    def test_prefixe_addons_reecrit_avec_la_version(self):
        """Un répertoire « addons/… » se lit sous « odoo<version>/addons/… »,
        et l'erreur nomme le chemin réécrit."""
        with self.assertLogs(np_mod._logger, "ERROR"):
            projet = np_mod.ProjectManagement(
                "demo_article", "addons/demo_depot_inexistant"
            )
        self.assertIn(
            f"'odoo{VERSION_ODOO}/addons/demo_depot_inexistant'",
            projet.msg_error,
        )
        self.assertFalse(hasattr(projet, "module_name"))

    def test_repertoire_cg_absent(self):
        """Un répertoire de code_generator absent arrête la construction."""
        absent = os.path.join(self.tmp, "absent_cg")
        with self.assertLogs(np_mod._logger, "ERROR"):
            projet = np_mod.ProjectManagement(
                "demo_article", self.tmp, cg_directory=absent
            )
        self.assertIn("cg directory", projet.msg_error)
        self.assertIn(absent, projet.msg_error)

    def test_repertoire_gabarit_absent(self):
        """Un répertoire de gabarit absent arrête la construction."""
        absent = os.path.join(self.tmp, "absent_gabarit")
        with self.assertLogs(np_mod._logger, "ERROR"):
            projet = np_mod.ProjectManagement(
                "demo_article", self.tmp, template_directory=absent
            )
        self.assertIn("template directory", projet.msg_error)
        self.assertIn(absent, projet.msg_error)

    def test_nom_de_module_vide(self):
        """Un nom de module vide est refusé."""
        with self.assertLogs(np_mod._logger, "ERROR"):
            projet = np_mod.ProjectManagement("", self.tmp)
        self.assertEqual(projet.msg_error, "Module name is missing.")
        self.assertFalse(hasattr(projet, "cg_name"))


class TestSearchAndReplaceFile(_AvecDossier):
    def setUp(self):
        super().setUp()
        self.projet = np_mod.ProjectManagement("demo_article", self.tmp)
        self.fichier = self.ecrire("hooks.py", "a = 1\nb = 2\nc = 3\n")

    def test_toutes_les_paires_remplacees(self):
        """Chaque paire (cherche, remplace) s'applique, dans l'ordre, et le
        fichier est réécrit."""
        ok = self.projet.search_and_replace_file(
            self.fichier, [("a = 1", "a = 10"), ("a = 10", "a = 100")]
        )
        self.assertTrue(ok)
        self.assertEqual(self.lire(self.fichier), "a = 100\nb = 2\nc = 3\n")

    def test_motif_absent_laisse_le_fichier_intact(self):
        """Un motif introuvable rend False, nomme le motif dans msg_error, et
        n'écrit rien, même les remplacements déjà réussis."""
        with self.assertLogs(np_mod._logger, "ERROR"):
            ok = self.projet.search_and_replace_file(
                self.fichier, [("a = 1", "a = 10"), ("z = 9", "z = 0")]
            )
        self.assertFalse(ok)
        self.assertIn("'z = 9'", self.projet.msg_error)
        self.assertEqual(self.lire(self.fichier), "a = 1\nb = 2\nc = 3\n")


class TestValidatePathReadyToBeOverride(_AvecDossier):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(np_mod, "Repo")
        self.repo = patcher.start()
        self.addCleanup(patcher.stop)
        os.makedirs(os.path.join(self.tmp, "demo_article"))

    def valider(self, nom="demo_article"):
        return np_mod.ProjectManagement.validate_path_ready_to_be_override(
            nom, self.tmp
        )

    def test_chemin_absent_accepte_sans_git(self):
        """Un chemin qui n'existe pas peut être écrit ; git n'est pas
        consulté."""
        self.assertTrue(self.valider("demo_absent"))
        self.repo.assert_not_called()

    def test_depot_propre_accepte(self):
        """Un chemin sans différence git peut être écrasé ; le statut est
        demandé pour ce seul nom, en porcelaine."""
        self.repo.return_value.git.status.return_value = ""
        self.assertTrue(self.valider())
        self.repo.assert_called_once_with(self.tmp)
        self.repo.return_value.git.status.assert_called_once_with(
            "demo_article", porcelain=True
        )

    def test_depot_modifie_refuse(self):
        """Un chemin portant des différences git est refusé, et le statut
        est affiché."""
        self.repo.return_value.git.status.return_value = " M demo_article/x"
        sortie = io.StringIO()
        with (
            contextlib.redirect_stdout(sortie),
            self.assertLogs(np_mod._logger, "ERROR"),
        ):
            self.assertFalse(self.valider())
        self.assertIn(" M demo_article/x", sortie.getvalue())

    def test_hors_depot_git_refuse(self):
        """Un chemin existant hors d'un dépôt git est refusé : rien ne
        permettrait de récupérer son contenu."""
        self.repo.side_effect = InvalidGitRepositoryError(self.tmp)
        with self.assertLogs(np_mod._logger, "ERROR") as journal:
            self.assertFalse(self.valider())
        self.assertIn("no git repo", journal.output[0])

    def test_repertoire_disparu_refuse(self):
        """Un répertoire que git ne trouve pas est refusé."""
        self.repo.side_effect = NoSuchPathError(self.tmp)
        with self.assertLogs(np_mod._logger, "ERROR"):
            self.assertFalse(self.valider())


class TestRestoreGitCodeGeneratorDemo(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(np_mod, "Repo")
        self.repo = patcher.start()
        self.addCleanup(patcher.stop)
        self.restaurer = (
            np_mod.ProjectManagement.restore_git_code_generator_demo
        )

    def test_restaure_le_chemin_relatif(self):
        """Le fichier modifié est restauré par git restore, relativement au
        dépôt des gabarits."""
        self.restaurer("/demo/gabarits", "code_generator_demo/hooks.py")
        self.repo.assert_called_once_with("/demo/gabarits")
        self.repo.return_value.git.restore.assert_called_once_with(
            "code_generator_demo/hooks.py"
        )

    def test_hors_depot_rend_faux(self):
        """Hors d'un dépôt git, rien n'est restauré et la fonction rend
        False."""
        for erreur in (
            InvalidGitRepositoryError("/demo"),
            NoSuchPathError("/demo"),
        ):
            with self.subTest(erreur=type(erreur).__name__):
                self.repo.reset_mock()
                self.repo.side_effect = erreur
                with self.assertLogs(np_mod._logger, "ERROR"):
                    self.assertFalse(self.restaurer("/demo", "x/hooks.py"))
                self.repo.return_value.git.restore.assert_not_called()


class TestUpdateConfig(_AvecDossier):
    def setUp(self):
        super().setUp()
        self.depot = os.path.join(self.tmp, "depot_demo")
        self.cg = os.path.join(self.tmp, "depot_cg")
        for d in (self.depot, self.cg):
            os.makedirs(d)
        self.config = self.ecrire(
            "config.conf",
            "[options]\n"
            f"addons_path = /invalid/addons,{self.depot}\n"
            "db_host = demo.invalid\n",
        )
        mkstemp = tempfile.mkstemp
        dossier = self.tmp
        self.descripteurs = []

        def _mkstemp():
            fd, chemin = mkstemp(dir=dossier)
            self.descripteurs.append(fd)
            return fd, chemin

        patcher = mock.patch.object(
            np_mod, "tempfile", types.SimpleNamespace(mkstemp=_mkstemp)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def chemins(self, fichier):
        import configparser

        lecteur = configparser.ConfigParser()
        lecteur.read(fichier)
        return lecteur, lecteur.get("options", "addons_path").split(",")

    def test_ajoute_en_tete_les_repertoires_manquants(self):
        """Un répertoire absent de l'addons_path y entre en tête ; un
        répertoire déjà présent, même écrit avec une barre finale, n'est pas
        dupliqué. L'original reste intact, le reste de la configuration est
        recopié."""
        projet = np_mod.ProjectManagement(
            "demo_article", self.depot + "/", cg_directory=self.cg
        )
        avant = self.lire(self.config)
        projet.odoo_config = self.config
        copie = projet.update_config()

        self.assertEqual(os.path.dirname(copie), self.tmp)
        self.assertEqual(self.lire(self.config), avant)
        lecteur, chemins = self.chemins(copie)
        self.assertEqual(chemins, [self.cg, "/invalid/addons", self.depot])
        self.assertEqual(lecteur.get("options", "db_host"), "demo.invalid")

    def test_sans_changement_recopie_a_l_identique(self):
        """Quand tous les répertoires y sont déjà, l'addons_path est recopié
        tel quel."""
        projet = np_mod.ProjectManagement(
            "demo_article", self.depot, odoo_config=self.config
        )
        _, chemins = self.chemins(projet.update_config())
        self.assertEqual(chemins, ["/invalid/addons", self.depot])

    def test_descripteur_de_la_copie_ferme(self):
        """Le descripteur rendu par mkstemp est fermé une fois la copie
        écrite : update_config() ne laisse aucun fichier ouvert."""
        projet = np_mod.ProjectManagement(
            "demo_article", self.depot, odoo_config=self.config
        )
        projet.update_config()
        self.assertEqual(len(self.descripteurs), 1)
        with self.assertRaises(OSError):
            os.fstat(self.descripteurs[0])


DEMO_HOOKS = """\
MODULE_NAME = "code_generator_demo"


def post_init_hook(cr, e):
    value = {}
    value["enable_sync_template"] = False
    # path_module_generate = os.path.normpath(os.path.join(os.path.dirname(__file__), '..'))
    value = {
        # "path_sync_code": path_module_generate,
    }
    # value["template_module_path_generated_extension"] = "."
"""

TEMPLATE_HOOKS = """\
def post_init_hook(cr, e):
    value = {}
    value["enable_template_wizard_view"] = False
    value["template_model_name"] = ""
"""

CG_HOOKS = """\
def post_init_hook(cr, e):
    value = {
        "disable_generate_menu": True,
        "disable_generate_access": True,
    }
    if True:
        model_model = "demo.article"
        code_generator_id.add_update_model(model_model)
"""

UUIDS = [
    "00000000-0000-4000-8000-00000000000a",
    "00000000-0000-4000-8000-00000000000b",
    "00000000-0000-4000-8000-00000000000c",
]


class TestGenerateModule(_AvecDossier):
    """generate_module() enchaîne trois générations : code_generator_demo
    produit le gabarit, le gabarit produit le code_generator, et celui-ci
    produit le module. os.system est une doublure qui crée, à
    l'installation de chaque générateur, le répertoire qu'il produit."""

    MODULE = "demo_article"
    GABARIT = "code_generator_template_demo_article"
    CG = "code_generator_demo_article"

    def setUp(self):
        super().setUp()
        self.depot = os.path.join(self.tmp, "depot_demo")
        os.makedirs(self.depot)
        self.gabarits = os.path.join(self.tmp, "gabarits") + "/"
        self.demo_hooks = self.ecrire(
            "gabarits/code_generator_demo/hooks.py", DEMO_HOOKS
        )
        self.config = self.ecrire(
            "config.conf", "[options]\naddons_path = /invalid/addons\n"
        )
        self.chemin_gabarit = os.path.join(self.depot, self.GABARIT)
        self.chemin_cg = os.path.join(self.depot, self.CG)
        self.chemin_module = os.path.join(self.depot, self.MODULE)
        self.produits = {
            "code_generator_demo": (self.chemin_gabarit, TEMPLATE_HOOKS),
            self.GABARIT: (self.chemin_cg, CG_HOOKS),
            self.CG: (self.chemin_module, None),
        }
        self.commandes = []
        self.configs_lues = []

        mkstemp = tempfile.mkstemp
        dossier = self.tmp
        self.descripteurs = []

        def _mkstemp():
            fd, chemin = mkstemp(dir=dossier)
            self.descripteurs.append(fd)
            return fd, chemin

        self.statuts = {}
        self.repo = mock.MagicMock()
        self.repo.return_value.git.status.side_effect = lambda nom, porcelain: (
            self.statuts.get(nom, "")
        )
        for patcher in (
            mock.patch.object(
                np_mod, "CODE_GENERATOR_DIRECTORY", self.gabarits
            ),
            mock.patch.object(np_mod, "Repo", self.repo),
            mock.patch.object(
                np_mod, "tempfile", types.SimpleNamespace(mkstemp=_mkstemp)
            ),
            mock.patch.object(
                np_mod,
                "uuid",
                types.SimpleNamespace(uuid4=mock.Mock(side_effect=UUIDS)),
            ),
            mock.patch.object(np_mod.os, "system", side_effect=self._systeme),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _systeme(self, commande):
        self.commandes.append(commande)
        morceaux = commande.split()
        if morceaux[0].endswith("install_addons_dev.sh"):
            self.configs_lues.append(self.lire(morceaux[-1]))
            produit = self.produits.get(morceaux[2])
            if produit:
                chemin, hooks = produit
                os.makedirs(chemin, exist_ok=True)
                if hooks is not None:
                    with open(os.path.join(chemin, "hooks.py"), "w") as f:
                        f.write(hooks)
        return 0

    def projet(self, **kw):
        kw.setdefault("odoo_config", self.config)
        projet = np_mod.ProjectManagement(self.MODULE, self.depot, **kw)
        self.assertEqual(projet.msg_error, "")
        return projet

    def generer(self, projet):
        with self.assertNoLogs(np_mod._logger, "ERROR"):
            return projet.generate_module()

    def installations(self):
        return [
            (c.split()[0].rsplit("/", 1)[-1], c.split()[2])
            for c in self.commandes
            if "install_addons_dev.sh" in c
        ]

    def test_enchainement_complet(self):
        """Chaque génération restaure une base neuve, installe son
        générateur avec la configuration complétée, puis supprime la base ;
        le hooks.py de code_generator_demo est restauré par git."""
        self.assertTrue(self.generer(self.projet()))

        self.assertEqual(
            self.installations(),
            [
                ("install_addons_dev.sh", "code_generator_demo"),
                ("install_addons_dev.sh", self.GABARIT),
                ("install_addons_dev.sh", self.CG),
            ],
        )
        restaurations = [c for c in self.commandes if "db_restore.py" in c]
        suppressions = [c for c in self.commandes if "db drop" in c]
        self.assertEqual(len(restaurations), 3)
        self.assertEqual(len(suppressions), 3)
        for restauration, suppression in zip(restaurations, suppressions):
            base = restauration.split("--database ")[1]
            self.assertLessEqual(len(base), 63)
            self.assertTrue(suppression.endswith(f"--if-exists {base}"))
            self.assertTrue(
                any(
                    f" {base} " in c
                    for c in self.commandes
                    if "install_addons_dev.sh" in c
                )
            )
        config_copiee = self.commandes[1].split()[-1]
        self.assertEqual(os.path.dirname(config_copiee), self.tmp)
        self.assertEqual(len(self.configs_lues), 3)
        for contenu in self.configs_lues:
            self.assertIn(self.depot, contenu)
        self.repo.return_value.git.restore.assert_called_once_with(
            "code_generator_demo/hooks.py"
        )

    def test_hooks_de_code_generator_demo_pointent_le_projet(self):
        """Le hooks.py de code_generator_demo vise le gabarit à produire et
        synchronise son code dans le répertoire du projet."""
        self.generer(self.projet())
        hooks = self.lire(self.demo_hooks)
        self.assertIn(f'MODULE_NAME = "{self.GABARIT}"', hooks)
        self.assertIn('value["enable_sync_template"] = True', hooks)
        self.assertIn(f'path_module_generate = "{self.depot}"', hooks)
        self.assertIn('    "path_sync_code": path_module_generate,', hooks)
        self.assertIn(
            'value["template_module_path_generated_extension"] ='
            f' "{self.depot}"',
            hooks,
        )
        self.assertNotIn("# ", hooks)

    def test_couverture_choisit_le_script_de_couverture(self):
        """Avec coverage, chaque installation passe par le script de
        couverture."""
        self.assertTrue(self.generer(self.projet(coverage=True)))
        self.assertEqual(
            [script for script, _ in self.installations()],
            ["coverage_install_addons_dev.sh"] * 3,
        )

    def test_garder_les_bases(self):
        """keep_bd_alive ne supprime aucune base, ni la configuration
        temporaire qui situe leurs modules."""
        self.assertTrue(self.generer(self.projet(keep_bd_alive=True)))
        self.assertFalse([c for c in self.commandes if "db drop" in c])
        self.assertTrue(os.path.exists(self.commandes[1].split()[-1]))

    def test_configuration_temporaire_supprimee(self):
        """La configuration temporaire disparaît au retour d'une génération
        réussie."""
        self.assertTrue(self.generer(self.projet()))
        self.assertFalse(os.path.exists(self.commandes[1].split()[-1]))

    def test_configuration_temporaire_supprimee_sur_echec(self):
        """Une génération qui échoue après avoir écrit la configuration
        temporaire la supprime aussi."""
        del self.produits[self.CG]
        with self.assertLogs(np_mod._logger, "ERROR"):
            self.assertFalse(self.projet().generate_module())
        self.assertFalse(os.path.exists(self.commandes[1].split()[-1]))

    def test_module_existant_installe_avant_le_gabarit(self):
        """Un module déjà présent voit ses modèles relevés dans le gabarit,
        puis il est installé avant le gabarit."""
        os.makedirs(self.chemin_module)
        self.assertTrue(self.generer(self.projet()))
        recherche = [c for c in self.commandes if "search_class_model" in c]
        self.assertEqual(
            recherche,
            [
                "./script/code_generator/search_class_model.py --quiet -d"
                f" {self.chemin_module} -t {self.chemin_gabarit}"
            ],
        )
        self.assertEqual(
            [m for _, m in self.installations()],
            ["code_generator_demo", self.MODULE, self.GABARIT, self.CG],
        )
        self.assertLess(
            self.commandes.index(recherche[0]),
            [
                i
                for i, c in enumerate(self.commandes)
                if c.split()[0].endswith("install_addons_dev.sh")
                and c.split()[2] == self.MODULE
            ][0],
        )

    def test_configuration_reportee_dans_les_hooks(self):
        """La configuration nomme les modèles du gabarit et donne au
        code_generator les champs de chaque modèle, un champ name ajouté
        s'il manque ; le menu et les accès ne sont plus désactivés."""
        config = {
            "model": [
                {
                    "name": "demo.article",
                    "fields": [
                        {
                            "name": "titre",
                            "type": "char",
                            "description": "Titre",
                        },
                        {
                            "name": "ligne_ids",
                            "type": "one2many",
                            "relation": "demo.ligne",
                            "relation_field": "article_id",
                        },
                    ],
                }
            ]
        }
        self.assertTrue(self.generer(self.projet(config=json.dumps(config))))
        gabarit = self.lire(os.path.join(self.chemin_gabarit, "hooks.py"))
        self.assertIn('value["template_model_name"] = "demo.article"', gabarit)
        cg = self.lire(os.path.join(self.chemin_cg, "hooks.py"))
        ligne = [x.strip() for x in cg.splitlines() if "dct_field =" in x]
        self.assertEqual(len(ligne), 1)
        champs = ast.literal_eval(ligne[0].split("=", 1)[1].strip())
        self.assertEqual(
            champs,
            {
                "titre": {"ttype": "char", "field_description": "Titre"},
                "ligne_ids": {
                    "ttype": "one2many",
                    "relation": "demo.ligne",
                    "relation_field": "article_id",
                },
                "name": {"ttype": "char"},
            },
        )
        self.assertIn(
            "code_generator_id.add_update_model(model_model,"
            " dct_field=dct_field)",
            cg,
        )
        self.assertNotIn("disable_generate_menu", cg)
        self.assertNotIn("disable_generate_access", cg)

    def test_assistant_du_gabarit_active_sans_configuration(self):
        """Sans --config, le gabarit reçoit quand même son assistant :
        enable_template_wizard_view passe à True, que des modèles soient
        fournis ou non."""
        self.assertTrue(self.generer(self.projet()))
        gabarit = self.lire(os.path.join(self.chemin_gabarit, "hooks.py"))
        self.assertIn('value["enable_template_wizard_view"] = True', gabarit)

    def test_module_modifie_refuse_sans_force(self):
        """Sans force, un module portant des différences git n'est pas
        écrasé, et aucune commande n'est lancée."""
        os.makedirs(self.chemin_module)
        self.statuts[self.MODULE] = " M demo_article/x"
        projet = self.projet()
        with (
            contextlib.redirect_stdout(io.StringIO()),
            self.assertLogs(np_mod._logger, "ERROR"),
        ):
            self.assertFalse(projet.generate_module())
        self.assertIn("module path", projet.msg_error)
        self.assertEqual(self.commandes, [])

    def test_force_ignore_le_module_mais_pas_code_generator_demo(self):
        """force passe outre les différences du module, mais un
        code_generator_demo modifié reste refusé : ses hooks.py seraient
        écrasés puis restaurés."""
        os.makedirs(self.chemin_module)
        self.statuts[self.MODULE] = " M demo_article/x"
        self.assertTrue(self.generer(self.projet(force=True)))

        # La doublure de git n'a rien restauré : hooks.py reprend son état
        # d'origine, pour que seul le statut git décide du refus.
        with open(self.demo_hooks, "w") as f:
            f.write(DEMO_HOOKS)
        self.commandes.clear()
        self.statuts["code_generator_demo"] = " M code_generator_demo/x"
        projet = self.projet(force=True)
        with (
            contextlib.redirect_stdout(io.StringIO()),
            self.assertLogs(np_mod._logger, "ERROR") as journal,
        ):
            self.assertFalse(projet.generate_module())
        self.assertIn("has git difference", journal.output[0])
        self.assertEqual(self.commandes, [])
        self.assertEqual(self.lire(self.demo_hooks), DEMO_HOOKS)

    def test_code_generator_demo_absent(self):
        """Sans code_generator_demo, rien n'est lancé."""
        shutil.rmtree(os.path.join(self.gabarits, "code_generator_demo"))
        projet = self.projet()
        with self.assertLogs(np_mod._logger, "ERROR"):
            self.assertFalse(projet.generate_module())
        self.assertIn(
            "code_generator_demo is not accessible", projet.msg_error
        )
        self.assertEqual(self.commandes, [])

    def test_hooks_de_demo_inattendus(self):
        """Un hooks.py de code_generator_demo qui ne porte pas les lignes
        attendues arrête tout avant de créer la moindre base."""
        with open(self.demo_hooks, "w") as f:
            f.write('MODULE_NAME = "code_generator_demo"\n')
        projet = self.projet()
        with self.assertLogs(np_mod._logger, "ERROR"):
            self.assertFalse(projet.generate_module())
        self.assertIn("enable_sync_template", projet.msg_error)
        self.assertEqual(self.commandes, [])

    def test_gabarit_non_produit(self):
        """Si code_generator_demo ne produit pas le gabarit, la génération
        s'arrête après avoir restauré ses hooks.py."""
        del self.produits["code_generator_demo"]
        with self.assertLogs(np_mod._logger, "ERROR") as journal:
            self.assertFalse(self.projet().generate_module())
        self.assertIn("Module template not exists", journal.output[-1])
        self.repo.return_value.git.restore.assert_called_once()
        self.assertEqual(
            [m for _, m in self.installations()], ["code_generator_demo"]
        )

    def test_code_generator_non_produit(self):
        """Si le gabarit ne produit pas le code_generator, il n'est pas
        installé."""
        del self.produits[self.GABARIT]
        with self.assertLogs(np_mod._logger, "ERROR") as journal:
            self.assertFalse(self.projet().generate_module())
        self.assertIn("Module cg not exists", journal.output[-1])
        self.assertNotIn(self.CG, [m for _, m in self.installations()])

    def test_module_non_produit(self):
        """Si le code_generator ne produit pas le module, la génération
        échoue."""
        del self.produits[self.CG]
        with self.assertLogs(np_mod._logger, "ERROR") as journal:
            self.assertFalse(self.projet().generate_module())
        self.assertIn("Module not exists", journal.output[-1])


class TestNewProjectMain(_AvecDossier):
    def lancer(self, *arguments, msg_error="", resultat=True):
        classe = mock.MagicMock()
        classe.return_value.msg_error = msg_error
        classe.return_value.generate_module.return_value = resultat
        argv = ["new_project.py", "-d", self.tmp, "-m", "demo_article"]
        with (
            mock.patch.object(sys, "argv", argv + list(arguments)),
            mock.patch.object(np_mod, "ProjectManagement", classe),
        ):
            code = np_mod.main()
        return code, classe

    def test_options_transmises(self):
        """Les options de la ligne de commande parviennent au projet, et une
        génération réussie rend 0."""
        code, classe = self.lancer(
            "--code_generator_name",
            "demo_cg",
            "--template_name",
            "demo_gabarit",
            "--force",
            "--keep_bd_alive",
            "--coverage",
            "--config",
            '{"model": []}',
            "--odoo_config",
            "demo.conf",
        )
        self.assertEqual(code, 0)
        classe.assert_called_once_with(
            "demo_article",
            self.tmp,
            cg_name="demo_cg",
            template_name="demo_gabarit",
            force=True,
            keep_bd_alive=True,
            coverage=True,
            config='{"model": []}',
            odoo_config="demo.conf",
        )

    def test_erreur_de_construction_rend_moins_un(self):
        """Un projet invalide rend -1 sans lancer de génération."""
        code, classe = self.lancer(msg_error="Module name is missing.")
        self.assertEqual(code, -1)
        classe.return_value.generate_module.assert_not_called()

    def test_generation_echouee_rend_moins_un(self):
        """Une génération échouée rend -1."""
        self.assertEqual(self.lancer(resultat=False)[0], -1)

    def test_debug_abaisse_le_niveau_racine(self):
        """--debug passe la journalisation racine en DEBUG."""
        racine = logging.getLogger()
        ancien = racine.level
        self.addCleanup(racine.setLevel, ancien)
        racine.setLevel(logging.WARNING)
        self.lancer("--debug")
        self.assertEqual(racine.level, logging.DEBUG)

    def test_module_obligatoire(self):
        """Sans -m, argparse refuse la ligne de commande."""
        with (
            mock.patch.object(sys, "argv", ["new_project.py", "-d", self.tmp]),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as sortie,
        ):
            np_mod.main()
        self.assertEqual(sortie.exception.code, 2)

    @unittest.expectedFailure
    def test_repertoires_cg_et_gabarit_transmis(self):
        """Défaut : --directory_code_generator et --directory_template_name
        sont acceptés par get_config() mais main() ne les transmet pas à
        ProjectManagement ; le code_generator et le gabarit sont toujours
        produits dans le répertoire du module."""
        _, classe = self.lancer(
            "--directory_code_generator",
            "/invalid/cg",
            "--directory_template_name",
            "/invalid/gabarit",
        )
        kwargs = classe.call_args.kwargs
        self.assertEqual(kwargs.get("cg_directory"), "/invalid/cg")
        self.assertEqual(kwargs.get("template_directory"), "/invalid/gabarit")


# ---------------------------------------------------------------------------
# create_from_existing_module.py
# ---------------------------------------------------------------------------


class TestCreateFromExistingModule(_AvecDossier):
    def lancer(self, *arguments):
        with mock.patch.object(
            sys, "argv", ["create_from_existing_module.py", *arguments]
        ):
            return cfem.main()

    def test_repertoire_existant(self):
        """Un répertoire existant est accepté."""
        self.assertEqual(
            self.lancer("-d", self.tmp, "-m", "demo_article", "-f", "0"), 0
        )

    def test_repertoire_absent(self):
        """Un répertoire absent rend -1 et le nomme dans le journal."""
        absent = os.path.join(self.tmp, "absent")
        with self.assertLogs(cfem._logger, "ERROR") as journal:
            code = self.lancer("-d", absent, "-m", "demo_article", "-f", "0")
        self.assertEqual(code, -1)
        self.assertIn(absent, journal.output[0])

    def test_force_obligatoire(self):
        """-f est obligatoire : argparse refuse la ligne de commande."""
        with (
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as sortie,
        ):
            self.lancer("-d", self.tmp, "-m", "demo_article")
        self.assertEqual(sortie.exception.code, 2)


# ---------------------------------------------------------------------------
# search_class_model.py
# ---------------------------------------------------------------------------


MANIFESTE = """\
{
    "name": "Demo article",
    "depends": ["base", "mail"],
}
"""

MODELES = """\
from odoo import fields, models


class DemoArticle(models.Model):
    _name = "demo.article"
    _description = "Article"

    titre = fields.Char("Titre", 64, required=True)
    auteur_id = fields.Many2one("res.partner", "Auteur")
    note = fields.Integer(default=-1)
    etat = fields.Selection([("a", "A"), ("b", "B")], default="a")
    date = fields.Date(default=fields.Date.context_today)
    poids = fields.Float(default=lambda self: self._defaut())
    options = fields.Char(context={"cle": 1}, help=None)


class DemoLigne(models.Model):
    _name = "demo.ligne"

    article_id = fields.Many2one("demo.article")


class DemoArticleDouble(models.Model):
    _name = "demo.article"

    autre = fields.Char()


class DemoPartenaire(models.Model):
    _inherit = "res.partner"

    demo_flag = fields.Boolean("Drapeau")


class DemoFil(models.Model):
    _inherit = "mail.thread"
"""


class TestSearchClassModelMain(_AvecDossier):
    def setUp(self):
        super().setUp()
        self.module = os.path.join(self.tmp, "demo_module")
        self.ecrire("demo_module/__manifest__.py", MANIFESTE)
        self.ecrire("demo_module/models/article.py", MODELES)
        self.ecrire(
            "demo_module/__init__.py",
            'class Cache:\n    _name = "demo.cache"\n',
        )
        patcher = mock.patch.object(scm.os, "system", return_value=0)
        self.systeme = patcher.start()
        self.addCleanup(patcher.stop)

    def lancer(self, *arguments):
        sortie = io.StringIO()
        with (
            mock.patch.object(
                sys, "argv", ["search_class_model.py", "-d", *arguments]
            ),
            contextlib.redirect_stdout(sortie),
        ):
            code = scm.main()
        return code, sortie.getvalue()

    def test_liste_triee_des_modeles(self):
        """Sans option, la sortie liste les _name triés, une seule fois
        chacun, puis une ligne vide d'héritages ; __init__.py est ignoré."""
        code, sortie = self.lancer(self.module)
        self.assertEqual(code, 0)
        self.assertEqual(sortie, "demo.article; demo.ligne\n\n")

    def test_silencieux(self):
        """--quiet n'affiche rien."""
        self.assertEqual(self.lancer(self.module, "--quiet"), (0, ""))

    def test_json_champs_et_dependances(self):
        """--json décrit chaque champ : arguments positionnels nommés selon
        le type, mots-clés, valeurs négatives, listes de tuples, lambdas et
        attributs ; les dépendances viennent du manifeste. Un mot-clé à None
        est omis, et le modèle dupliqué garde les champs de sa première
        classe."""
        with self.assertLogs(scm._logger, "WARNING") as journal:
            code, sortie = self.lancer(self.module, "--json")
        self.assertEqual(code, 0)
        self.assertTrue(
            any("Duplicated model name" in x for x in journal.output)
        )
        donnees = json.loads(sortie)
        self.assertEqual(donnees["depends"], ["base", "mail"])
        self.assertEqual(
            sorted(donnees["model"]), ["demo.article", "demo.ligne"]
        )
        article = donnees["model"]["demo.article"]
        self.assertFalse(article["is_inherit"])
        champs = article["fields"]
        self.assertNotIn("autre", champs)
        self.assertEqual(
            champs["titre"],
            {
                "name": "titre",
                "type": "Char",
                "sequence": 2,
                "string": "Titre",
                "size": 64,
                "required": True,
            },
        )
        self.assertEqual(champs["auteur_id"]["comodel_name"], "res.partner")
        self.assertEqual(champs["auteur_id"]["string"], "Auteur")
        self.assertEqual(champs["note"]["default"], -1)
        self.assertEqual(champs["etat"]["selection"], [["a", "A"], ["b", "B"]])
        self.assertEqual(
            champs["date"]["default"], "fields.Date.context_today"
        )
        self.assertEqual(
            champs["poids"]["default"], "lambda self: self._defaut()"
        )
        self.assertEqual(champs["options"]["context"], {"cle": 1})
        self.assertNotIn("help", champs["options"])

    def test_json_formate(self):
        """--format_json indente la sortie et trie les clés."""
        _, sortie = self.lancer(self.module, "--json", "--format_json")
        donnees = json.loads(sortie)
        self.assertEqual(
            sortie.strip(), json.dumps(donnees, indent=4, sort_keys=True)
        )
        self.assertIn('\n    "depends"', sortie)

    def test_heritages(self):
        """--with_inherit liste les modèles hérités, sans mail.thread ni
        portal.mixin, et les marque is_inherit en JSON."""
        _, sortie = self.lancer(self.module, "--with_inherit")
        self.assertEqual(sortie, "demo.article; demo.ligne\nres.partner\n")
        _, sortie = self.lancer(self.module, "--with_inherit", "--json")
        partenaire = json.loads(sortie)["model"]["res.partner"]
        self.assertTrue(partenaire["is_inherit"])
        self.assertEqual(
            partenaire["fields"]["demo_flag"]["string"], "Drapeau"
        )

    def test_fichier_illisible_ignore(self):
        """Un fichier Python invalide est journalisé et ignoré ; les autres
        restent lus. Un manifeste qui n'est pas un littéral ne donne aucune
        dépendance."""
        self.ecrire("demo_module/models/casse.py", "class (:\n")
        self.ecrire("demo_module/__manifest__.py", "dict(depends=['base'])\n")
        with self.assertLogs(scm._logger, "ERROR") as journal:
            _, sortie = self.lancer(self.module, "--json")
        self.assertTrue(any("casse.py" in x for x in journal.output))
        donnees = json.loads(sortie)
        self.assertNotIn("depends", donnees)
        self.assertIn("demo.ligne", donnees["model"])

    def test_repertoire_absent(self):
        """Un répertoire absent rend -1."""
        with self.assertLogs(scm._logger, "ERROR"):
            code, _ = self.lancer(os.path.join(self.tmp, "absent"))
        self.assertEqual(code, -1)

    def test_hooks_du_gabarit_reecrits(self):
        """Avec -t, template_model_name et template_inherit_model_name du
        hooks.py reçoivent les modèles trouvés, puis le fichier est confié
        au formateur."""
        hooks = self.ecrire(
            "demo_gabarit/hooks.py",
            'value["template_model_name"] = ""\n'
            'value["template_inherit_model_name"] = ""\n'
            'value["autre"] = "garde"\n',
        )
        code, _ = self.lancer(
            self.module,
            "-q",
            "--with_inherit",
            "-t",
            os.path.dirname(hooks),
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            self.lire(hooks),
            'value["template_model_name"] = "demo.article; demo.ligne"\n'
            'value["template_inherit_model_name"] = "res.partner"\n'
            'value["autre"] = "garde"\n',
        )
        self.systeme.assert_called_once_with(
            f"./script/maintenance/format.sh {hooks}"
        )

    def test_gabarit_absent_ou_sans_hooks(self):
        """Un gabarit absent, ou sans hooks.py, rend -1 sans formatage."""
        os.makedirs(os.path.join(self.tmp, "gabarit_vide"))
        for cible in ("gabarit_absent", "gabarit_vide"):
            with self.subTest(cible=cible):
                with self.assertLogs(scm._logger, "ERROR"):
                    code, _ = self.lancer(
                        self.module, "-q", "-t", os.path.join(self.tmp, cible)
                    )
                self.assertEqual(code, -1)
        self.systeme.assert_not_called()

    def test_hooks_sans_cle_preserve(self):
        """Quand hooks.py ne porte pas template_model_name, main() rend -1
        sans rouvrir le fichier en écriture : le hooks.py du gabarit reste
        intact et n'est pas confié au formateur."""
        hooks = self.ecrire("demo_gabarit/hooks.py", 'value["autre"] = ""\n')
        with self.assertLogs(scm._logger, "ERROR"):
            code, _ = self.lancer(
                self.module, "-q", "-t", os.path.dirname(hooks)
            )
        self.assertEqual(code, -1)
        self.assertEqual(self.lire(hooks), 'value["autre"] = ""\n')
        self.systeme.assert_not_called()

    def test_hooks_sans_cle_d_heritage_preserve(self):
        """Avec --with_inherit, un hooks.py sans template_inherit_model_name
        reste intact lui aussi, même si template_model_name y est."""
        contenu = 'value["template_model_name"] = ""\n'
        hooks = self.ecrire("demo_gabarit/hooks.py", contenu)
        with self.assertLogs(scm._logger, "ERROR"):
            code, _ = self.lancer(
                self.module,
                "-q",
                "--with_inherit",
                "-t",
                os.path.dirname(hooks),
            )
        self.assertEqual(code, -1)
        self.assertEqual(self.lire(hooks), contenu)
        self.systeme.assert_not_called()

    def test_appel_de_fonction_dans_la_classe(self):
        """Seul un appel `fields.Xxx(...)` est pris pour un champ. Un appel
        nu comme `_("…")`, ou un appel sur une expression comme
        `a.b.c()`, est ignoré et l'analyse du module continue."""
        self.ecrire(
            "demo_module/models/traduit.py",
            "class DemoTraduit(models.Model):\n"
            '    _name = "demo.traduit"\n'
            '    _description = _("Traduit")\n'
            "    _order = demo.ordre.calcul()\n"
            '    titre = fields.Char("Titre")\n',
        )
        with self.assertLogs(scm._logger, "WARNING"):
            code, sortie = self.lancer(self.module)
        self.assertEqual(code, 0)
        self.assertIn("demo.traduit", sortie)
        with self.assertLogs(scm._logger, "WARNING"):
            _, sortie = self.lancer(self.module, "--json")
        champs = json.loads(sortie)["model"]["demo.traduit"]["fields"]
        self.assertEqual(list(champs), ["titre"])


def _expr(source):
    return ast.parse(source, mode="eval").body


class TestSearchAndReplaceHooks(unittest.TestCase):
    def test_valeur_entre_parentheses(self):
        """Une valeur entre parenthèses, sur plusieurs lignes, est remplacée
        en entier par une chaîne simple."""
        texte = 'a = 1\nt = (\n    "x"\n    "y"\n)\nb = 2\n'
        self.assertEqual(
            scm.search_and_replace(texte, "hooks.py", "m", search_word="t"),
            'a = 1\nt = "m"\nb = 2\n',
        )

    def test_valeur_entre_triples_guillemets(self):
        """Une chaîne entre triples guillemets est remplacée en entier, et
        seule l'occurrence qui suit le mot cherché est touchée."""
        texte = 'x = """a\nb"""\nt = """c\nd"""\nz = 1\n'
        self.assertEqual(
            scm.search_and_replace(texte, "hooks.py", "m", search_word="t ="),
            'x = """a\nb"""\nt = "m"\nz = 1\n',
        )

    def test_mot_sans_affectation(self):
        """Un mot cherché présent sans « = » qui le suive est journalisé
        (« Cannot find … = ») et rend -1, sans lever d'exception."""
        with self.assertLogs(scm._logger, "ERROR"):
            resultat = scm.search_and_replace(
                "# template_model_name vide\n", "hooks.py", "m"
            )
        self.assertEqual(resultat, -1)

    def test_egal_en_fin_de_fichier(self):
        """Un « = » qui termine le fichier, ou que ne suivent que des
        blancs, n'a pas de valeur : -1 et un message, pas d'IndexError."""
        for texte in ("template_model_name =", "template_model_name = \n "):
            with self.subTest(texte=texte):
                with self.assertLogs(scm._logger, "ERROR"):
                    resultat = scm.search_and_replace(texte, "hooks.py", "m")
                self.assertEqual(resultat, -1)


class TestFillSearchFieldCas(unittest.TestCase):
    def test_operateur_unaire_non_negatif(self):
        """Un opérateur unaire autre que le moins n'est pas interprété : la
        valeur est None et un avertissement nomme la variable."""
        with self.assertLogs(scm._logger, "WARNING") as journal:
            valeur = scm.fill_search_field(
                _expr("not True"), var_name="demo_champ"
            )
        self.assertIsNone(valeur)
        self.assertIn("demo_champ", journal.output[0])

    def test_attribut_imbrique(self):
        """Une chaîne d'attributs se reconstitue en notation pointée."""
        self.assertEqual(scm.fill_search_field(_expr("a.b.c.d")), "a.b.c.d")

    def test_lambda_sans_parentheses(self):
        """Une lambda est rendue en source, sans parenthèses englobantes."""
        self.assertEqual(
            scm.extract_lambda(_expr("(lambda s: (s, 1))")),
            "lambda s: (s, 1)",
        )

    def test_attribut_d_un_appel(self):
        """Une chaîne d'attributs qui part d'un appel, comme
        `default=uuid.uuid4().hex`, ou d'une constante, n'est pas
        reconstituée : un avertissement nomme le nœud de départ et la
        valeur est None."""
        for source, noeud in (
            ("uuid.uuid4().hex", "ast.Call"),
            ('"a".upper', "ast.Constant"),
        ):
            with self.subTest(source=source):
                with self.assertLogs(scm._logger, "WARNING") as journal:
                    self.assertIsNone(scm.fill_search_field(_expr(source)))
                self.assertIn(noeud, journal.output[0])


if __name__ == "__main__":
    unittest.main()
