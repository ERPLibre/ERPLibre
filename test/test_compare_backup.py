#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les scripts de script/database qui comparent ou listent des modules.

- compare_backup.py compare les modules de deux sauvegardes (manifest.json
  d'une archive zip) ;
- compare_database_application.py compare une colonne de deux CSV ;
- get_module_list_from_database.py rend les modules installés d'une base
  par un shell Odoo ;
- get_repo_from_module.py rend les dépôts qui portent une liste de modules.

Chaque main() lit sys.argv : les tests le remplacent par mock.patch.object.
Les commandes shell passent par execute.Execute, remplacé par un double qui
enregistre la commande et rend une sortie choisie. Un ensemble imprimé n'a
pas d'ordre stable d'une graine de hachage à l'autre : il est relu par
ast.literal_eval et comparé comme un ensemble.
"""

import ast
import csv
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)

from colorama import Fore, Style  # noqa: E402

from script.database import (  # noqa: E402
    compare_backup,
    compare_database_application,
    get_module_list_from_database,
    get_repo_from_module,
)


def _mkdtemp(test):
    """Crée un répertoire temporaire que le test supprime à sa fin."""
    dossier = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, dossier, ignore_errors=True)
    return dossier


def _lancer(module, argv):
    """Exécute module.main() avec `argv` ; rend (stdout, stderr, code).

    `code` vaut None quand main() rend la main sans sys.exit, sinon le code
    de sortie (argparse et die() passent tous deux par SystemExit).
    """
    sortie, erreur = io.StringIO(), io.StringIO()
    code = None
    with (
        mock.patch.object(sys, "argv", ["script.py"] + argv),
        redirect_stdout(sortie),
        redirect_stderr(erreur),
    ):
        try:
            module.main()
        except SystemExit as exc:
            code = exc.code
    return sortie.getvalue(), erreur.getvalue(), code


def _ensemble_apres(lignes, entete):
    """L'ensemble imprimé sur la ligne qui suit `entete`, ou None si la
    ligne suivante n'est pas un ensemble (rien n'a été imprimé)."""
    index = lignes.index(entete)
    if index + 1 >= len(lignes) or not lignes[index + 1].startswith("{"):
        return None
    return ast.literal_eval(lignes[index + 1])


class _FauxExecute:
    """Double d'execute.Execute : enregistre chaque commande et ses options,
    et rend (statut, sortie) choisis par le test."""

    def __init__(self, statut=0, sortie=None):
        self.statut = statut
        self.sortie = sortie or []
        self.appels = []

    def __call__(self):
        return self

    def exec_command_live(self, commande, **options):
        self.appels.append((commande, options))
        return self.statut, list(self.sortie)


class TestCompareBackupConfig(unittest.TestCase):
    """get_config() exige exactement une source par côté : un fichier
    (--backup_file_N) ou un nom dans image_db/ (--backup_N)."""

    def _config(self, argv):
        erreur = io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["compare_backup.py"] + argv),
            redirect_stderr(erreur),
        ):
            try:
                return compare_backup.get_config(), erreur.getvalue(), None
            except SystemExit as exc:
                return None, erreur.getvalue(), exc.code

    def test_un_fichier_et_un_nom_du_meme_cote_sont_refuses(self):
        for argv, message in (
            (
                ["--backup_file_1", "a.zip", "--backup_1", "demo_a"],
                "Take only --backup_file_1 or --backup_1",
            ),
            (
                ["--backup_1", "demo_a", "--backup_file_2", "b.zip"]
                + ["--backup_2", "demo_b"],
                "Take only --backup_file_2 or --backup_2",
            ),
        ):
            with self.subTest(argv=argv):
                config, erreur, code = self._config(argv)
                self.assertIsNone(config)
                self.assertEqual(code, 1)
                self.assertIn(message, erreur)

    def test_un_cote_sans_source_est_refuse(self):
        for argv, message in (
            (
                ["--backup_2", "demo_b"],
                "Missing --backup_file_1 or --backup_1",
            ),
            (
                ["--backup_1", "demo_a"],
                "Missing --backup_file_2 or --backup_2",
            ),
        ):
            with self.subTest(argv=argv):
                config, erreur, code = self._config(argv)
                self.assertIsNone(config)
                self.assertEqual(code, 1)
                self.assertIn(message, erreur)

    def test_une_source_par_cote_est_acceptee(self):
        config, erreur, code = self._config(
            ["--backup_file_1", "a.zip", "--backup_2", "demo_b"]
        )
        self.assertIsNone(code)
        self.assertEqual(erreur, "")
        self.assertEqual(config.backup_file_1, "a.zip")
        self.assertEqual(config.backup_2, "demo_b")
        self.assertIsNone(config.backup_1)
        self.assertIsNone(config.backup_file_2)


class TestCompareBackupDie(unittest.TestCase):
    """die() sort avec le code donné et le message sur stderr, et ne fait
    rien quand la condition est fausse."""

    def test_condition_vraie_sort_avec_le_code_et_le_message(self):
        erreur = io.StringIO()
        with redirect_stderr(erreur), self.assertRaises(SystemExit) as ctx:
            compare_backup.die(True, "arret demande", code=3)
        self.assertEqual(ctx.exception.code, 3)
        self.assertEqual(erreur.getvalue(), "arret demande\n")

    def test_condition_fausse_ne_fait_rien(self):
        erreur = io.StringIO()
        with redirect_stderr(erreur):
            self.assertIsNone(compare_backup.die(False, "jamais vu"))
        self.assertEqual(erreur.getvalue(), "")

    def test_die_de_get_repo_from_module_a_le_meme_contrat(self):
        erreur = io.StringIO()
        with redirect_stderr(erreur), self.assertRaises(SystemExit) as ctx:
            get_repo_from_module.die(True, "arret")
        self.assertEqual(ctx.exception.code, 1)
        self.assertEqual(erreur.getvalue(), "arret\n")
        erreur = io.StringIO()
        with redirect_stderr(erreur):
            self.assertIsNone(get_repo_from_module.die(False, "jamais vu"))
        self.assertEqual(erreur.getvalue(), "")


class TestCompareBackupMain(unittest.TestCase):
    """main() lit les clés de « modules » du manifest.json de chaque
    archive et imprime le total, l'intersection et les deux différences."""

    def setUp(self):
        self.dossier = _mkdtemp(self)

    def _archive(self, chemin, modules):
        with zipfile.ZipFile(chemin, "w") as archive:
            archive.writestr(
                "manifest.json",
                json.dumps({"db_name": "demo_base", "modules": modules}),
            )
            archive.writestr("dump.sql", "-- vide\n")
        return chemin

    def test_compte_et_ensembles_des_deux_archives(self):
        a = self._archive(
            os.path.join(self.dossier, "a.zip"),
            {"base": "18.0.1.3", "web": "18.0.1.0", "mod_a": "18.0.1.0"},
        )
        b = self._archive(
            os.path.join(self.dossier, "b.zip"),
            {"base": "18.0.1.3", "web": "18.0.1.1", "mod_b": "18.0.1.0"},
        )
        sortie, erreur, code = _lancer(
            compare_backup, ["--backup_file_1", a, "--backup_file_2", b]
        )
        self.assertIsNone(code)
        self.assertEqual(erreur, "")
        lignes = sortie.splitlines()
        self.assertEqual(lignes[0], "4 total")
        self.assertEqual(lignes[1], "2 same")
        # Une version différente ne compte pas : seule la clé est comparée.
        self.assertEqual(_ensemble_apres(lignes, "2 same"), {"base", "web"})
        entete_1 = f"{Fore.BLUE}1{Style.RESET_ALL} difference manifest 1 to manifest 2"
        entete_2 = f"{Fore.MAGENTA}1{Style.RESET_ALL} difference manifest 2 to manifest 1"
        self.assertEqual(_ensemble_apres(lignes, entete_1), {"mod_a"})
        self.assertEqual(_ensemble_apres(lignes, entete_2), {"mod_b"})

    def test_un_nom_de_sauvegarde_se_lit_dans_image_db(self):
        os.makedirs(os.path.join(self.dossier, "image_db"))
        self._archive(
            os.path.join(self.dossier, "image_db", "demo_a.zip"),
            {"base": "1", "mod_a": "1"},
        )
        self._archive(
            os.path.join(self.dossier, "image_db", "demo_b.zip"),
            {"base": "1", "mod_b": "1"},
        )
        retour = os.getcwd()
        os.chdir(self.dossier)
        self.addCleanup(os.chdir, retour)
        sortie, _erreur, code = _lancer(
            compare_backup, ["--backup_1", "demo_a", "--backup_2", "demo_b"]
        )
        self.assertIsNone(code)
        lignes = sortie.splitlines()
        self.assertEqual(lignes[:2], ["3 total", "1 same"])
        self.assertEqual(_ensemble_apres(lignes, "1 same"), {"base"})

    def test_archives_identiques_n_impriment_aucune_difference(self):
        modules = {"base": "1", "web": "1"}
        a = self._archive(os.path.join(self.dossier, "a.zip"), modules)
        b = self._archive(os.path.join(self.dossier, "b.zip"), modules)
        sortie, _erreur, _code = _lancer(
            compare_backup, ["--backup_file_1", a, "--backup_file_2", b]
        )
        lignes = sortie.splitlines()
        entete_1 = f"{Fore.BLUE}0{Style.RESET_ALL} difference manifest 1 to manifest 2"
        entete_2 = f"{Fore.MAGENTA}0{Style.RESET_ALL} difference manifest 2 to manifest 1"
        # Un ensemble vide n'est pas imprimé : « set() » n'apparaît jamais.
        self.assertEqual(
            lignes, ["2 total", "2 same", lignes[2], entete_1, entete_2]
        )
        self.assertEqual(ast.literal_eval(lignes[2]), {"base", "web"})
        self.assertNotIn("set()", sortie)

    def test_archives_disjointes_n_impriment_aucune_intersection(self):
        a = self._archive(os.path.join(self.dossier, "a.zip"), {"mod_a": "1"})
        b = self._archive(os.path.join(self.dossier, "b.zip"), {"mod_b": "1"})
        sortie, _erreur, _code = _lancer(
            compare_backup, ["--backup_file_1", a, "--backup_file_2", b]
        )
        lignes = sortie.splitlines()
        self.assertEqual(lignes[:2], ["2 total", "0 same"])
        self.assertIsNone(_ensemble_apres(lignes, "0 same"))


class TestCompareDatabaseApplication(unittest.TestCase):
    """main() compare la colonne --compare_key de deux CSV comme deux
    ensembles : les doublons d'un même fichier ne comptent qu'une fois."""

    def setUp(self):
        self.dossier = _mkdtemp(self)

    def _csv(self, nom, lignes, colonnes=("name", "state")):
        chemin = os.path.join(self.dossier, nom)
        with open(chemin, "w", newline="") as fichier:
            ecrivain = csv.DictWriter(fichier, fieldnames=list(colonnes))
            ecrivain.writeheader()
            ecrivain.writerows(lignes)
        return chemin

    def test_compare_la_colonne_demandee_seulement(self):
        csv_1 = self._csv(
            "a.csv",
            [
                {"name": "base", "state": "installed"},
                {"name": "mod_a", "state": "installed"},
                {"name": "mod_a", "state": "uninstalled"},
            ],
        )
        csv_2 = self._csv(
            "b.csv",
            [
                {"name": "base", "state": "uninstalled"},
                {"name": "mod_b", "state": "installed"},
            ],
        )
        sortie, erreur, code = _lancer(
            compare_database_application,
            ["--csv_1", csv_1, "--csv_2", csv_2, "--compare_key", "name"],
        )
        self.assertIsNone(code)
        self.assertEqual(erreur, "")
        lignes = sortie.splitlines()
        self.assertEqual(lignes[:2], ["3 total", "1 same"])
        self.assertEqual(_ensemble_apres(lignes, "1 same"), {"base"})
        self.assertEqual(
            _ensemble_apres(lignes, "1 difference csv 1 to csv 2"), {"mod_a"}
        )
        self.assertEqual(
            _ensemble_apres(lignes, "1 difference csv 2 to csv 1"), {"mod_b"}
        )

    def test_une_autre_cle_change_la_comparaison(self):
        csv_1 = self._csv("a.csv", [{"name": "mod_a", "state": "installed"}])
        csv_2 = self._csv("b.csv", [{"name": "mod_b", "state": "installed"}])
        sortie, _erreur, _code = _lancer(
            compare_database_application,
            ["--csv_1", csv_1, "--csv_2", csv_2, "--compare_key", "state"],
        )
        lignes = sortie.splitlines()
        self.assertEqual(lignes[:2], ["1 total", "1 same"])
        self.assertEqual(_ensemble_apres(lignes, "1 same"), {"installed"})
        self.assertIn("0 difference csv 1 to csv 2", lignes)
        self.assertIn("0 difference csv 2 to csv 1", lignes)

    def test_fichiers_disjoints_n_impriment_aucune_intersection(self):
        csv_1 = self._csv("a.csv", [{"name": "mod_a", "state": "installed"}])
        csv_2 = self._csv("b.csv", [{"name": "mod_b", "state": "installed"}])
        sortie, _erreur, _code = _lancer(
            compare_database_application,
            ["--csv_1", csv_1, "--csv_2", csv_2, "--compare_key", "name"],
        )
        self.assertEqual(
            sortie.splitlines(),
            [
                "2 total",
                "0 same",
                "1 difference csv 1 to csv 2",
                "{'mod_a'}",
                "1 difference csv 2 to csv 1",
                "{'mod_b'}",
            ],
        )

    def test_les_trois_options_sont_obligatoires(self):
        csv_1 = self._csv("a.csv", [])
        for argv in (
            ["--csv_2", csv_1, "--compare_key", "name"],
            ["--csv_1", csv_1, "--compare_key", "name"],
            ["--csv_1", csv_1, "--csv_2", csv_1],
        ):
            with self.subTest(argv=argv):
                sortie, erreur, code = _lancer(
                    compare_database_application, argv
                )
                self.assertEqual(code, 2)
                self.assertIn("required", erreur)
                self.assertEqual(sortie, "")

    def test_une_cle_absente_de_l_entete_est_refusee(self):
        """Une --compare_key absente de l'en-tête donnerait None pour chaque
        ligne : les deux fichiers se résumeraient à {None} et passeraient
        pour identiques. main() refuse la clé, nomme le fichier fautif et
        sort avec le code 1 sans rien comparer, que la clé manque aux deux
        fichiers ou à un seul."""
        csv_1 = self._csv("a.csv", [{"name": "mod_a", "state": "installed"}])
        csv_2 = self._csv("b.csv", [{"name": "mod_b", "state": "installed"}])
        csv_3 = self._csv(
            "c.csv", [{"nom": "mod_c", "state": "installed"}], ("nom", "state")
        )
        for argv, fautif in (
            (
                ["--csv_1", csv_1, "--csv_2", csv_2, "--compare_key", "nom"],
                csv_1,
            ),
            (
                ["--csv_1", csv_3, "--csv_2", csv_2, "--compare_key", "nom"],
                csv_2,
            ),
        ):
            with self.subTest(argv=argv):
                sortie, erreur, code = _lancer(
                    compare_database_application, argv
                )
                self.assertEqual(code, 1)
                self.assertEqual(sortie, "")
                self.assertIn("Key nom not in the header of", erreur)
                self.assertIn(fautif, erreur)


class TestGetModuleListFromDatabase(unittest.TestCase):
    """main() envoie show_installed_module.py au shell Odoo de la base et
    imprime ce qui suit la ligne « Installed modules: »."""

    def _lancer(self, faux, argv):
        with mock.patch.object(
            get_module_list_from_database.execute, "Execute", faux
        ):
            return _lancer(get_module_list_from_database, argv)

    def test_imprime_seulement_les_lignes_apres_le_marqueur(self):
        faux = _FauxExecute(
            sortie=[
                "INFO demo_base odoo.modules.loading: loading 1 modules...",
                "Installed modules:\n",
                "base\n",
                "  web  \n",
                "mod_demo\n",
            ]
        )
        sortie, _erreur, code = self._lancer(faux, ["--database", "demo_base"])
        self.assertIsNone(code)
        self.assertEqual(sortie.splitlines(), ["base", "web", "mod_demo"])

    def test_la_commande_vise_la_base_par_le_shell_odoo(self):
        faux = _FauxExecute(sortie=[])
        self._lancer(faux, ["--database", "demo_base"])
        self.assertEqual(len(faux.appels), 1)
        commande, options = faux.appels[0]
        self.assertEqual(
            commande,
            "cat ./script/odoo/util/show_installed_module.py"
            " | ./odoo_bin.sh shell -d demo_base",
        )
        self.assertTrue(options["quiet"])
        self.assertTrue(options["return_status_and_output"])
        self.assertTrue(options["single_source_erplibre"])
        self.assertFalse(options["source_erplibre"])

    def test_sans_marqueur_rien_n_est_imprime(self):
        faux = _FauxExecute(sortie=["base", "web"])
        sortie, _erreur, _code = self._lancer(
            faux, ["--database", "demo_base"]
        )
        self.assertEqual(sortie, "")

    def test_une_base_vide_ne_lance_aucune_commande(self):
        faux = _FauxExecute(sortie=["Installed modules:", "base"])
        sortie, _erreur, code = self._lancer(faux, ["--database", ""])
        self.assertEqual(faux.appels, [])
        self.assertEqual(sortie, "")
        self.assertIsNone(code)

    def test_database_est_obligatoire(self):
        faux = _FauxExecute()
        sortie, erreur, code = self._lancer(faux, [])
        self.assertEqual(code, 2)
        self.assertIn("--database", erreur)
        self.assertEqual(faux.appels, [])

    @unittest.expectedFailure
    def test_un_shell_odoo_en_echec_rend_un_code_non_nul(self):
        """DÉFAUT : le statut du shell Odoo est ignoré. Une base absente ou
        un shell qui échoue donne une sortie vide et un code 0, que
        l'appelant (git_repo_update_group.py) ne distingue pas d'une base
        sans module : il enchaîne avec une liste de modules vide."""
        faux = _FauxExecute(statut=1, sortie=["FATAL: database missing"])
        _sortie, _erreur, code = self._lancer(
            faux, ["--database", "demo_absente"]
        )
        self.assertNotIn(code, (None, 0))


class TestGetRepoFromModuleMain(unittest.TestCase):
    """main() lance check_addons_exist.py une fois par module distinct, en
    parallèle, et imprime les dépôts des modules trouvés."""

    def setUp(self):
        self.racine = _mkdtemp(self)

    def _module(self, depot, nom):
        chemin = os.path.join(self.racine, depot, nom)
        os.makedirs(chemin)
        return chemin

    def _lancer(self, faux, argv):
        with mock.patch.object(get_repo_from_module.execute, "Execute", faux):
            return _lancer(get_repo_from_module, argv)

    def test_un_appel_par_module_distinct(self):
        faux = _FauxExecute()
        self._lancer(faux, ["--module", "mod_a;mod_b;mod_a"])
        self.assertEqual(len(faux.appels), 1)
        commande, _options = faux.appels[0]
        self.assertTrue(commande.startswith("parallel ::: "))
        for module in ("mod_a", "mod_b"):
            appel = (
                "'./script/addons/check_addons_exist.py --output_path"
                f' -m "{module}"\''
            )
            self.assertEqual(commande.count(appel), 1, commande)
        self.assertEqual(commande.count("check_addons_exist.py"), 2)

    def test_debug_rend_la_commande_bavarde(self):
        for argv, muet in (
            (["--module", "mod_a"], True),
            (["--module", "mod_a", "--debug"], False),
        ):
            with self.subTest(argv=argv):
                faux = _FauxExecute()
                self._lancer(faux, argv)
                _commande, options = faux.appels[0]
                self.assertIs(options["quiet"], muet)
                self.assertTrue(options["return_status_and_output"])

    def test_imprime_les_depots_tries_des_modules_trouves(self):
        a = self._module("depot_b", "mod_1")
        b = self._module("depot_a", "mod_2")
        c = self._module("depot_b", "mod_3")
        faux = _FauxExecute(
            sortie=[
                f"{a}\n",
                "ERROR:__main__:Missing module 'mod_inconnu'\n",
                f"{b}\n",
                f"{c}\n",
            ]
        )
        sortie, _erreur, code = self._lancer(
            faux, ["--module", "mod_1;mod_2;mod_3;mod_inconnu"]
        )
        self.assertIsNone(code)
        self.assertEqual(
            sortie.splitlines(),
            [
                os.path.join(self.racine, "depot_a"),
                os.path.join(self.racine, "depot_b"),
            ],
        )

    @unittest.expectedFailure
    def test_sans_module_argparse_refuse_la_commande(self):
        """DÉFAUT : --module n'est pas obligatoire, mais main() appelle
        config.module.split(";") sans le vérifier. Sans --module, le script
        meurt sur un AttributeError (None n'a pas de split) au lieu d'un
        message d'usage d'argparse."""
        faux = _FauxExecute()
        try:
            _sortie, erreur, code = self._lancer(faux, [])
        except AttributeError:
            self.fail("AttributeError au lieu d'un refus d'argparse")
        self.assertEqual(code, 2)
        self.assertEqual(faux.appels, [])


if __name__ == "__main__":
    unittest.main()
