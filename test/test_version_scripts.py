#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les scripts de script/version/ hors de ce que leurs autres tests lisent.

- erplibre_state.py : lecture et écriture de « .erplibre-state.json » ;
- update_env_version.py : options, détection et validation de version,
  écriture des fichiers de version, liens Poetry, modules extra et main() ;
- odoo_version_remove.py : lecture du checkout, plan affiché, confirmation,
  effacement et mise à jour de l'état, sans dépôt git.

Chaque test travaille dans un dossier temporaire ; os.system, git et la
date du jour sont remplacés par des doubles."""

import contextlib
import datetime
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from script.version import erplibre_state as S  # noqa: E402
from script.version import odoo_version_remove as R  # noqa: E402
from script.version import update_env_version as U  # noqa: E402

JOUR = datetime.date(2001, 2, 3)

DONNEES = {
    "odoo16.0_python3.10.18": {
        "odoo_version": "16.0",
        "python_version": "3.10.18",
        "poetry_version": "1.8.3",
    },
    "odoo18.0_python3.12.16": {
        "odoo_version": "18.0",
        "python_version": "3.12.16",
        "poetry_version": "2.1.3",
        "default": True,
    },
}


class DossierJetable(unittest.TestCase):
    """Un dossier temporaire devenu le répertoire courant."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        ancien = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, ancien)
        # getcwd() rend le chemin résolu, celui que le code compare.
        self.tmp = os.getcwd()

    def ecrire(self, relatif, texte=""):
        chemin = os.path.join(self.tmp, relatif)
        os.makedirs(os.path.dirname(chemin) or ".", exist_ok=True)
        with open(chemin, "w", encoding="utf-8") as fh:
            fh.write(texte)
        return chemin

    def lire(self, relatif):
        with open(os.path.join(self.tmp, relatif), encoding="utf-8") as fh:
            return fh.read()


class FauxShell:
    """Remplace os.system : note chaque commande et rend le code prévu.

    « rm <chemin> » et « cd <d>;ln -s <cible> <nom>;cd - » sont rejoués en
    Python, les deux seules formes dont update_link_file attend un effet."""

    def __init__(self, code=0):
        self.code = code
        self.commandes = []

    def __call__(self, commande):
        self.commandes.append(commande)
        if commande.startswith("rm "):
            os.remove(commande[3:])
            return 0
        m = re.fullmatch(r"cd (\S+);ln -s (\S+) (\S+);cd -", commande)
        if m:
            os.symlink(m.group(2), os.path.join(m.group(1), m.group(3)))
            return 0
        return self.code


def nouvel_update(*args):
    """Un Update lancé avec les options `args`."""
    with mock.patch.object(sys, "argv", ["update_env_version.py", *args]):
        return U.Update()


# ── erplibre_state.py ─────────────────────────────────────────────────────


class TestEtat(DossierJetable):
    def setUp(self):
        super().setUp()
        self.fichier = os.path.join(self.tmp, "etat.json")
        mock.patch.object(S, "STATE_FILE", self.fichier).start()
        mock.patch.object(S, "date", mock.Mock(today=lambda: JOUR)).start()
        self.addCleanup(mock.patch.stopall)

    def etat(self):
        with open(self.fichier, encoding="utf-8") as fh:
            return json.load(fh)

    def test_sans_fichier_l_etat_est_vide_et_independant(self):
        """Sans fichier, read_state rend un état vide neuf : le modifier
        ne touche pas le gabarit des appels suivants."""
        etat = S.read_state()
        self.assertEqual(etat["odoo_versions"], {})
        self.assertIsNone(etat["current_odoo_version"])
        etat["mobile"]["active"] = True
        self.assertFalse(S.read_state()["mobile"]["active"])

    def test_un_fichier_illisible_rend_l_etat_vide(self):
        """Un JSON invalide est signalé et remplacé par l'état vide."""
        self.ecrire("etat.json", "{pas du json")
        with self.assertLogs(S._logger, "WARNING") as journal:
            etat = S.read_state()
        self.assertEqual(etat["odoo_versions"], {})
        self.assertIn("Using empty state", journal.output[0])

    def test_installation_enregistree_et_devenue_active(self):
        """set_version_installed marque la version installée, active, datée,
        et garde le Python ou Poetry déjà connus quand on n'en donne pas."""
        S.set_version_installed("16.0", python="3.10.18", poetry="1.8.3")
        S.set_version_installed("16.0", extra=True)
        etat = self.etat()
        entree = etat["odoo_versions"]["16.0"]
        self.assertEqual(etat["current_odoo_version"], "16.0")
        self.assertTrue(entree["installed"])
        self.assertTrue(entree["extra"])
        self.assertEqual(entree["python"], "3.10.18")
        self.assertEqual(entree["poetry"], "1.8.3")
        self.assertEqual(entree["installed_at"], "2001-02-03")
        self.assertIsNone(entree["switched_at"])

    def test_le_fichier_ecrit_finit_par_un_saut_de_ligne(self):
        """write_state écrit un JSON indenté terminé par un saut de ligne,
        sans échapper les caractères non ASCII."""
        S.write_state({"note": "été"})
        texte = self.lire("etat.json")
        self.assertTrue(texte.endswith("}\n"))
        self.assertIn("été", texte)

    def test_un_changement_de_version_n_installe_rien(self):
        """set_version_switched date le passage et rend la version active
        sans la marquer installée."""
        S.set_version_switched("17.0")
        etat = self.etat()
        self.assertEqual(etat["current_odoo_version"], "17.0")
        self.assertEqual(
            etat["odoo_versions"]["17.0"]["switched_at"], JOUR.isoformat()
        )
        self.assertFalse(etat["odoo_versions"]["17.0"]["installed"])
        self.assertFalse(S.get_version_installed("17.0"))

    def test_lectures_par_version(self):
        """get_version_extra et get_version_installed rendent False pour
        une version inconnue, et la valeur enregistrée sinon."""
        self.assertFalse(S.get_version_extra("18.0"))
        self.assertFalse(S.get_version_installed("18.0"))
        S.set_version_installed("18.0", extra=True)
        self.assertTrue(S.get_version_extra("18.0"))
        self.assertTrue(S.get_version_installed("18.0"))
        self.assertEqual(S.get_current_version(), "18.0")

    def test_mobile_active_puis_inactif(self):
        """set_mobile_active date l'activation et garde la date quand le
        mobile repasse inactif."""
        self.assertFalse(S.get_mobile_active())
        S.set_mobile_active(True)
        self.assertTrue(S.get_mobile_active())
        S.set_mobile_active(False)
        etat = self.etat()
        self.assertFalse(etat["mobile"]["active"])
        self.assertEqual(etat["mobile"]["installed_at"], "2001-02-03")

    def test_resume_affiche(self):
        """print_state nomme la version active, l'état du mobile et les
        versions installées triées, « +extra » compris."""
        with self.assertLogs(S._logger, "INFO") as journal:
            S.print_state()
        self.assertIn("none recorded", "\n".join(journal.output))
        S.write_state(
            {
                "current_odoo_version": "18.0",
                "mobile": {"active": True},
                "odoo_versions": {
                    "18.0": {"installed": True, "extra": True},
                    "16.0": {"installed": True},
                    "17.0": {"installed": False},
                },
            }
        )
        with self.assertLogs(S._logger, "INFO") as journal:
            S.print_state()
        texte = "\n".join(journal.output)
        self.assertIn("Current Odoo version : 18.0", texte)
        self.assertIn("Mobile context       : active", texte)
        self.assertIn("Installed versions   : 16.0, 18.0 +extra", texte)

    def test_aucune_version_installee_au_resume(self):
        """Des versions seulement changées comptent comme aucune installée."""
        S.set_version_switched("17.0")
        with self.assertLogs(S._logger, "INFO") as journal:
            S.print_state()
        self.assertIn(
            "Installed versions   : none recorded", "\n".join(journal.output)
        )

    @unittest.expectedFailure
    def test_un_etat_sans_mobile_accepte_le_mobile(self):
        """Défaut : read_state rend le fichier tel quel, sans les clés de
        l'état vide. Un état sans « mobile » fait lever KeyError à
        set_mobile_active, quand get_mobile_active le lit sans peine."""
        S.write_state({"current_odoo_version": "18.0", "odoo_versions": {}})
        S.set_mobile_active(True)
        self.assertTrue(S.get_mobile_active())

    @unittest.expectedFailure
    def test_un_etat_sans_versions_accepte_une_installation(self):
        """Défaut : un état sans « odoo_versions » fait lever KeyError à
        set_version_installed au lieu d'y créer l'entrée."""
        S.write_state({"current_odoo_version": None})
        S.set_version_installed("18.0")
        self.assertTrue(S.get_version_installed("18.0"))


# ── update_env_version.py : options, détection, validation ───────────────


class TestOptions(unittest.TestCase):
    def test_force_vaut_les_deux_forces(self):
        """--force active --force_install et --force_repo ; --install_dev
        compte comme une installation."""
        u = nouvel_update("--force", "--install_dev")
        self.assertTrue(u.config.force_install)
        self.assertTrue(u.config.force_repo)
        self.assertTrue(u.config.is_in_installation)
        self.assertFalse(u.config.is_in_switch)

    def test_force_install_sans_installation_est_ignore(self):
        """--force_install sans --install ni --install_dev retombe à faux."""
        self.assertFalse(nouvel_update("--force_install").config.force_install)

    def test_switch_update_ne_vaut_qu_avec_switch(self):
        """La mise à jour du switch exige --switch et --switch_update."""
        self.assertFalse(
            nouvel_update("--switch_update").config.is_in_switch_force_update
        )
        self.assertTrue(
            nouvel_update(
                "--switch", "--switch_update"
            ).config.is_in_switch_force_update
        )


class TestPoetryDuVenv(DossierJetable):
    def test_un_greffon_poetry_n_est_pas_poetry(self):
        """Un dossier « poetry-plugin-…dist-info » n'est pas Poetry : sans
        le sien, le venv est dit sans Poetry."""
        os.makedirs(
            "venv/lib/python3.12/site-packages/"
            "poetry-plugin-export-1.8.0.dist-info"
        )
        self.assertIsNone(U.poetry_version_in_venv("venv"))
        os.makedirs("venv/lib/python3.12/site-packages/poetry-2.1.3.dist-info")
        self.assertEqual(U.poetry_version_in_venv("venv"), "2.1.3")


class TestDonneesDeVersion(DossierJetable):
    def test_sans_fichier_de_versions_le_script_s_arrete(self):
        """check_version_data sort en 1, le chemin attendu sur stderr."""
        u = nouvel_update()
        erreur = io.StringIO()
        with contextlib.redirect_stderr(erreur):
            with self.assertRaises(SystemExit) as sortie:
                u.check_version_data()
        self.assertEqual(sortie.exception.code, 1)
        self.assertIn(U.VERSION_DATA_FILE, erreur.getvalue())

    def test_list_affiche_chaque_version(self):
        """--list charge le fichier et affiche une ligne par clé."""
        self.ecrire(U.VERSION_DATA_FILE, json.dumps(DONNEES))
        u = nouvel_update("--list")
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            u.check_version_data()
        self.assertEqual(u.data_version, DONNEES)
        lignes = sortie.getvalue().splitlines()
        self.assertEqual(len(lignes), 2)
        self.assertTrue(lignes[0].startswith("odoo16.0_python3.10.18: "))


class TestDetection(DossierJetable):
    def setUp(self):
        super().setUp()
        self.u = nouvel_update()
        self.u.data_version = DONNEES
        self.ecrire(".python-odoo-version", "3.10.18\n")
        self.ecrire(".odoo-version", "16.0\n")
        self.ecrire(".poetry-version", "1.8.3\n")

    def test_version_connue_mobile_et_installees(self):
        """detect_version reconnaît le couple, voit le dossier mobile, et
        journalise le Python d'outillage et les versions installées triées."""
        os.makedirs(U.MOBILE_PATH)
        self.ecrire(U.VERSION_PYTHON_ERPLIBRE_FILE, "3.13.1\n")
        self.ecrire(U.INSTALLED_ODOO_VERSION_FILE, "odoo18.0\nodoo16.0\n")
        with self.assertLogs(U._logger, "INFO") as journal:
            self.assertTrue(self.u.detect_version())
        texte = "\n".join(journal.output)
        self.assertEqual(
            self.u.detected_version_erplibre, "odoo16.0_python3.10.18"
        )
        self.assertTrue(self.u.mobile_active)
        self.assertIn("Python version (outillage): 3.13.1", texte)
        self.assertIn("Installed version: odoo16.0, odoo18.0", texte)

    def test_couple_inconnu(self):
        """Un couple Odoo/Python absent des données rend False, erreur
        journalisée."""
        self.ecrire(".python-odoo-version", "3.9.0\n")
        with self.assertLogs(U._logger, "ERROR") as journal:
            self.assertFalse(self.u.detect_version())
        self.assertIsNone(self.u.detected_version_erplibre)
        self.assertIn("odoo16.0_python3.9.0", journal.output[0])

    @unittest.expectedFailure
    def test_sans_fichier_poetry_la_detection_aboutit(self):
        """Défaut : detect_version vérifie .python-odoo-version et
        .odoo-version, puis ouvre .poetry-version sans le vérifier ; son
        absence lève FileNotFoundError au lieu de rendre un booléen."""
        os.remove(".poetry-version")
        self.assertTrue(self.u.detect_version())


class TestValidation(unittest.TestCase):
    def test_sans_version_par_defaut_le_script_s_arrete(self):
        """Ni option ni version détectée ni défaut : sortie en 1."""
        u = nouvel_update()
        u.data_version = {
            "odoo16.0_python3.10.18": DONNEES["odoo16.0_python3.10.18"]
        }
        with self.assertLogs(U._logger, "ERROR"):
            with self.assertRaises(SystemExit) as sortie:
                u.validate_version()
        self.assertEqual(sortie.exception.code, 1)

    def test_version_erplibre_inconnue(self):
        """--erplibre_version absente des données : sortie en 1."""
        u = nouvel_update("--erplibre_version", "odoo99.0_python3.0.0")
        u.data_version = DONNEES
        with self.assertLogs(U._logger, "ERROR"):
            with self.assertRaises(SystemExit) as sortie:
                u.validate_version()
        self.assertEqual(sortie.exception.code, 1)

    def test_chemins_derives_de_la_version(self):
        """Le venv, les requirements pip et le dossier Odoo se nomment
        d'après la version retenue ; --erplibre_package est signalé."""
        u = nouvel_update(
            "--erplibre_version",
            "odoo16.0_python3.10.18",
            "--erplibre_package",
            "demo_paquet",
        )
        u.data_version = DONNEES
        with self.assertLogs(U._logger, "WARNING") as journal:
            u.validate_version()
        self.assertEqual(u.expected_venv_name, ".venv.odoo16.0_python3.10.18")
        self.assertEqual(
            u.expected_pip_requirement_path,
            os.path.join(
                ".", "requirement", "requirements.odoo16.0_python3.10.18.txt"
            ),
        )
        self.assertEqual(
            u.expected_pip_ignore_requirement_path,
            os.path.join(
                ".",
                "requirement",
                "ignore_requirements.odoo16.0_python3.10.18.txt",
            ),
        )
        self.assertEqual(
            u.expected_odoo_path, os.path.join(".", "odoo16.0", "odoo", ".")
        )
        self.assertIn("erplibre_package", journal.output[-1])


# ── update_env_version.py : écriture de l'environnement ──────────────────


class EnvironnementJetable(DossierJetable):
    """Un Update prêt à écrire la version 18.0, os.system remplacé."""

    options = ()

    def setUp(self):
        super().setUp()
        self.u = nouvel_update(*self.options)
        self.u.new_version_odoo = "18.0"
        self.u.new_version_python = "3.12.16"
        self.u.new_version_poetry = "2.1.3"
        self.u.new_version_erplibre = "odoo18.0_python3.12.16"
        self.shell = FauxShell()
        p = mock.patch.object(U.os, "system", self.shell)
        p.start()
        self.addCleanup(p.stop)
        self.installee = mock.patch.object(U, "set_version_installed").start()
        self.addCleanup(mock.patch.stopall)


class TestEcritureDesVersions(EnvironnementJetable):
    def test_ecrit_les_quatre_fichiers_sans_rien_lancer(self):
        """Hors installation et switch, update_environment écrit les
        fichiers de version, ne lance rien et réussit."""
        self.assertTrue(self.u.update_environment())
        self.assertEqual(self.lire(".odoo-version"), "18.0")
        self.assertEqual(self.lire(".python-odoo-version"), "3.12.16")
        self.assertEqual(self.lire(".poetry-version"), "2.1.3")
        self.assertEqual(
            self.lire(".erplibre-version"), "odoo18.0_python3.12.16"
        )
        self.assertEqual(self.shell.commandes, [])

    def test_force_repo_vide_les_depots(self):
        """--force_repo lance le nettoyage des dépôts du manifeste."""
        self.u.config.force_repo = True
        self.u.update_environment()
        self.assertEqual(
            self.shell.commandes, ["./script/git/clean_repo_manifest.sh"]
        )
        self.assertEqual(len(self.u.execute_log), 1)

    @unittest.expectedFailure
    def test_une_version_sans_poetry_n_interrompt_pas_l_ecriture(self):
        """Défaut : --odoo_version et --python_version sans --poetry_version
        laissent new_version_poetry à None ; update_environment lève alors
        TypeError en écrivant .poetry-version, laissé vide."""
        self.ecrire(".poetry-version", "1.8.3")
        u = nouvel_update(
            "--odoo_version", "16.0", "--python_version", "3.10.18"
        )
        u.data_version = DONNEES
        u.validate_version()
        u.update_environment()
        self.assertNotEqual(self.lire(".poetry-version"), "")


class TestInstallationDev(EnvironnementJetable):
    options = ("--install_dev", "--with_extra")

    def test_reussite_enregistree_et_dossiers_addons_crees(self):
        """Une installation réussie (code 0) est enregistrée avec ses
        versions et l'option extra ; chaque dossier « addons* » reçoit son
        sous-dossier « addons »."""
        os.makedirs("addons_demo")
        self.assertEqual(self.u.update_environment(), 0)
        self.assertEqual(
            self.shell.commandes, ["./script/install/install_locally_dev.sh"]
        )
        self.installee.assert_called_once_with(
            "18.0", extra=True, python="3.12.16", poetry="2.1.3"
        )
        self.assertTrue(os.path.isdir(os.path.join("addons_demo", "addons")))

    def test_echec_non_enregistre(self):
        """Un code non nul de l'installation est rendu tel quel et n'est
        pas enregistré comme installation."""
        self.shell.code = 256
        self.assertEqual(self.u.update_environment(), 256)
        self.installee.assert_not_called()


class TestSwitch(EnvironnementJetable):
    options = ("--switch", "--switch_update")

    def setUp(self):
        super().setUp()
        self.change = mock.patch.object(U, "set_version_switched").start()

    def test_l_extra_enregistre_est_repris(self):
        """Une version installée avec extra relance le manifeste avec
        --with_extra, puis enregistre le changement."""
        with (
            mock.patch.object(U, "get_version_installed", return_value=True),
            mock.patch.object(U, "get_version_extra", return_value=True),
        ):
            self.assertEqual(self.u.update_environment(), 0)
        self.assertEqual(
            self.shell.commandes,
            ["./script/manifest/update_manifest_local_dev.sh --with_extra"],
        )
        self.change.assert_called_once_with("18.0")

    def test_sans_etat_le_switch_previent_et_reste_sans_extra(self):
        """Sans trace d'installation, le switch nomme la cible make qui
        ajoute l'extra et lance le manifeste sans --with_extra ; un échec
        n'est pas enregistré."""
        self.shell.code = 1
        with (
            mock.patch.object(U, "get_version_installed", return_value=False),
            self.assertLogs(U._logger, "WARNING") as journal,
        ):
            self.assertEqual(self.u.update_environment(), 1)
        self.assertIn("install_odoo_180_with_extra", journal.output[0])
        self.assertEqual(
            self.shell.commandes,
            ["./script/manifest/update_manifest_local_dev.sh"],
        )
        self.change.assert_not_called()

    def test_switch_sans_mise_a_jour_ne_lance_rien(self):
        """--switch seul écrit les versions sans relancer le manifeste."""
        self.u.config.is_in_switch_force_update = False
        self.u.update_environment()
        self.assertEqual(self.shell.commandes, [])


class TestPycharmEtExtra(EnvironnementJetable):
    def test_pycharm_seulement_si_installe_et_utile(self):
        """pycharm_update ne lance la configuration que si « .idea »
        existe et que le journal d'exécution n'est pas vide."""
        self.u.pycharm_update()
        os.makedirs(".idea")
        self.u.pycharm_update()
        self.assertEqual(self.shell.commandes, [])
        self.u.execute_log.append("Dev installation")
        self.u.pycharm_update()
        self.assertEqual(len(self.shell.commandes), 1)
        self.assertIn(
            "pycharm_configuration.py --init", self.shell.commandes[0]
        )

    def test_l_extra_est_enregistre_avant_le_manifeste(self):
        """apply_extra_modules marque l'extra dans l'état AVANT de relancer
        le manifeste, qui lit cet état, et rend le code du manifeste."""
        self.shell.code = 256
        lances_avant = []
        self.installee.side_effect = lambda *a, **k: lances_avant.append(
            list(self.shell.commandes)
        )
        with self.assertLogs(U._logger, "INFO"):
            self.assertEqual(self.u.apply_extra_modules(), 256)
        self.installee.assert_called_once_with(
            "18.0", extra=True, python="3.12.16", poetry="2.1.3"
        )
        self.assertEqual(lances_avant, [[]])
        self.assertEqual(
            self.shell.commandes,
            ["./script/manifest/update_manifest_local_dev.sh"],
        )

    def test_install_systeme(self):
        """install_system lance install_dev.sh et rend son code."""
        self.shell.code = 512
        self.assertEqual(self.u.install_system(), 512)
        self.assertEqual(
            self.shell.commandes, ["./script/install/install_dev.sh"]
        )


class TestExtraDansConfig(DossierJetable):
    MANIFESTE = """<?xml version="1.0" encoding="UTF-8"?>
<manifest>
  <project name="a" path="odoo18.0/addons/demo_extra_a" groups="base,extra"/>
  <project name="b" path="odoo18.0/addons/demo_base" groups="base"/>
  <project name="c" path="odoo17.0/addons/demo_extra_c" groups="extra"/>
  <project name="d" path="odoo18.0/addons/demo_extra_d" groups="extra"/>
</manifest>
"""

    def setUp(self):
        super().setUp()
        self.u = nouvel_update("--with_extra")
        self.u.new_version_odoo = "18.0"
        self.config = (
            "[options]\naddons_path = /demo/a,/demo/b\ndb_port = 5432\n"
        )

    def test_ajoute_les_chemins_extra_une_seule_fois(self):
        """Seuls les projets du groupe « extra » sous odoo18.0/addons/
        s'ajoutent à addons_path, en chemins absolus ; un second appel ne
        change rien."""
        self.ecrire("manifest/git_manifest_extra_odoo18.0.xml", self.MANIFESTE)
        self.ecrire("config.conf", self.config)
        attendu = (
            "[options]\naddons_path = /demo/a,/demo/b,"
            f"{self.tmp}/odoo18.0/addons/demo_extra_a,"
            f"{self.tmp}/odoo18.0/addons/demo_extra_d\ndb_port = 5432\n"
        )
        with self.assertLogs(U._logger, "INFO"):
            self.u.add_extra_to_config_conf()
        self.assertEqual(self.lire("config.conf"), attendu)
        with self.assertLogs(U._logger, "INFO") as journal:
            self.u.add_extra_to_config_conf()
        self.assertEqual(self.lire("config.conf"), attendu)
        self.assertIn("already present", journal.output[0])

    def test_sans_manifeste_extra_rien_ne_change(self):
        """Un manifeste extra absent est signalé, config.conf intact."""
        self.ecrire("config.conf", self.config)
        with self.assertLogs(U._logger, "WARNING"):
            self.u.add_extra_to_config_conf()
        self.assertEqual(self.lire("config.conf"), self.config)


# ── update_env_version.py : liens Poetry ──────────────────────────────────


class TestLiens(DossierJetable):
    def setUp(self):
        super().setUp()
        self.u = nouvel_update()
        self.shell = FauxShell()
        p = mock.patch.object(U.os, "system", self.shell)
        p.start()
        self.addCleanup(p.stop)
        self.cible = "./requirement/pyproject.demo.toml"
        self.ecrire(self.cible, "[demo]\n")

    def lier(self, source, cible=None, **kw):
        return self.u.update_link_file(
            "demo", source, cible or self.cible, **kw
        )

    def test_sans_source_le_lien_est_cree(self):
        """Sans fichier source, un lien vers la cible est posé et noté ;
        le statut reste faux, la configuration venant de changer."""
        self.assertFalse(self.lier("pyproject.toml"))
        self.assertEqual(os.readlink("pyproject.toml"), self.cible)
        self.assertEqual(len(self.u.execute_log), 1)

    def test_le_bon_lien_est_valide(self):
        """Un lien qui désigne déjà la cible rend True sans rien toucher."""
        os.symlink(self.cible, "pyproject.toml")
        self.assertTrue(self.lier("pyproject.toml"))
        self.assertEqual(self.shell.commandes, [])

    def test_un_lien_vers_une_autre_version_est_remplace(self):
        """Un lien vers une autre version est effacé puis refait vers la
        cible, quand la cible existe."""
        self.ecrire("requirement/pyproject.autre.toml")
        os.symlink("./requirement/pyproject.autre.toml", "pyproject.toml")
        self.assertFalse(self.lier("pyproject.toml"))
        self.assertEqual(os.readlink("pyproject.toml"), self.cible)
        self.assertEqual(self.shell.commandes[0], "rm pyproject.toml")

    def test_un_lien_casse_est_remplace(self):
        """Un lien vers un fichier disparu est effacé puis refait."""
        os.symlink("./requirement/disparu.toml", "pyproject.toml")
        with self.assertLogs(U._logger, "ERROR"):
            self.lier("pyproject.toml")
        self.assertEqual(os.readlink("pyproject.toml"), self.cible)

    def test_un_fichier_au_lieu_d_un_dossier_arrete_le_script(self):
        """is_directory : une source qui est un fichier arrête en 1."""
        self.ecrire("addons", "")
        with self.assertRaises(SystemExit) as sortie:
            self.lier("addons", is_directory=True)
        self.assertEqual(sortie.exception.code, 1)

    @unittest.expectedFailure
    def test_une_source_dans_un_sous_dossier_est_liee_sur_place(self):
        """Défaut : pour une source à deux composants (« conf/x.toml »),
        update_link_file lance « cd <dossier de la cible>;ln -s … » et pose
        le lien dans le dossier de la CIBLE ; la source reste absente."""
        os.makedirs("conf")
        self.lier("conf/pyproject.toml")
        self.assertTrue(os.path.islink("conf/pyproject.toml"))


# ── update_env_version.py : main() ────────────────────────────────────────


class TestMain(DossierJetable):
    def setUp(self):
        super().setUp()
        self.shell = FauxShell()
        for nom in (
            "check_version_data",
            "detect_version",
            "validate_version",
        ):
            mock.patch.object(U.Update, nom).start()
        mock.patch.object(U.os, "system", self.shell).start()
        self.addCleanup(mock.patch.stopall)
        self.valide = mock.patch.object(
            U.Update, "validate_environment", return_value=False
        ).start()
        self.ecrit = mock.patch.object(
            U.Update, "update_environment", return_value=0
        ).start()

    def main(self, *args):
        with mock.patch.object(sys, "argv", ["update_env_version.py", *args]):
            with self.assertLogs(U._logger, "INFO"):
                return U.main()

    def test_installation_reussie_regenere_la_configuration(self):
        """Une installation réussie enchaîne les groupes git et la
        génération de config.conf, et sort en 0."""
        self.assertEqual(self.main("--install_dev"), 0)
        self.ecrit.assert_called_once()
        self.assertEqual(
            self.shell.commandes,
            [
                "./.venv.erplibre/bin/python ./script/git/git_repo_update_group.py",
                "./script/generate_config.sh",
            ],
        )

    def test_installation_echouee_sort_en_erreur_sans_post_etape(self):
        """Un code non nul de update_environment donne 1 et saute les
        étapes qui supposent une installation réussie."""
        self.ecrit.return_value = 256
        self.assertEqual(self.main("--install_dev"), 1)
        self.assertEqual(self.shell.commandes, [])

    def test_installation_systeme_echouee(self):
        """--install : l'échec de install_dev.sh sort en 1 et n'écrit rien."""
        self.shell.code = 256
        self.assertEqual(self.main("--install"), 1)
        self.ecrit.assert_not_called()

    def test_extra_sur_un_environnement_valide(self):
        """--with_extra sur un environnement déjà valide saute
        update_environment mais applique l'extra et l'ajoute à config.conf."""
        self.valide.return_value = True
        with (
            mock.patch.object(
                U.Update, "apply_extra_modules", return_value=0
            ) as extra,
            mock.patch.object(U.Update, "add_extra_to_config_conf") as conf,
        ):
            self.assertEqual(self.main("--switch", "--with_extra"), 0)
        self.ecrit.assert_not_called()
        extra.assert_called_once()
        conf.assert_called_once()

    def test_extra_en_echec_ne_touche_pas_config(self):
        """Un échec de l'extra sort en 1 sans modifier config.conf."""
        with (
            mock.patch.object(
                U.Update, "apply_extra_modules", return_value=256
            ),
            mock.patch.object(U.Update, "add_extra_to_config_conf") as conf,
        ):
            self.assertEqual(self.main("--switch", "--with_extra"), 1)
        conf.assert_not_called()


# ── odoo_version_remove.py : lecture et affichage ─────────────────────────


class TestLectureDuCheckout(DossierJetable):
    def test_fichiers_absents_ou_invalides(self):
        """Un fichier absent donne une liste vide, un JSON de support
        invalide aucun Python, une entrée incomplète est ignorée."""
        self.assertEqual(R.lire_lignes("absent.txt"), [])
        self.assertIsNone(R.lire_active(self.tmp))
        self.ecrire(R.FICHIER_SUPPORT, "{")
        self.assertEqual(R.pythons_par_version(self.tmp), {})
        self.ecrire(
            R.FICHIER_SUPPORT,
            json.dumps({"a": {"odoo_version": "16.0"}, **DONNEES}),
        )
        self.assertEqual(
            R.pythons_par_version(self.tmp),
            {"16.0": "3.10.18", "18.0": "3.12.16"},
        )

    def test_versions_connues_par_toutes_les_traces(self):
        """Liste, arbre, dépôts et venv révèlent chacun une version ; un
        dossier « odoo… » qui n'est pas une version ne compte pas ; le tri
        suit la série et non le texte."""
        self.ecrire(R.FICHIER_INSTALLEES, "odoo18.0\n")
        os.makedirs("odoo9.0")
        os.makedirs("odoo_outils")
        os.makedirs(os.path.join(R.PROJETS, "odoo16.0"))
        os.makedirs(".venv.odoo12.0_python3.7.17")
        self.assertEqual(
            R.versions_connues(self.tmp), ["9.0", "12.0", "16.0", "18.0"]
        )

    def test_taille_sans_suivre_les_liens(self):
        """taille vaut 0 pour un chemin absent, compte un dossier en entier
        et ne suit pas un lien vers lui."""
        self.assertEqual(R.taille("absent"), 0)
        self.ecrire("gros/f.bin", "x" * 65536)
        os.symlink("gros", "lien")
        self.assertGreaterEqual(R.taille("gros"), 65536)
        self.assertLess(R.taille("lien"), R.taille("gros"))

    def test_humain(self):
        """Les octets s'affichent en o, Kio, Mio, puis Gio sans plafond."""
        self.assertEqual(R.humain(512), "512 o")
        self.assertEqual(R.humain(2048), "2.0 Kio")
        self.assertEqual(R.humain(3 * 1024**2), "3.0 Mio")
        self.assertEqual(R.humain(1024**4), "1024.0 Gio")

    def test_motifs_de_saut(self):
        """Un stockage à clone partiel, à alternates ou dont un dépôt est
        verrouillé est laissé ; sinon aucun motif."""
        os.makedirs("objets/pack")
        os.makedirs("objets/info")
        os.makedirs("depot.git")
        self.assertIsNone(R.motif_de_saut("objets", ["depot.git"]))
        self.ecrire("depot.git/index.lock")
        self.assertTrue(
            R.motif_de_saut("objets", ["depot.git"]).startswith("verrou ")
        )
        self.ecrire("objets/info/alternates")
        self.assertEqual(
            R.motif_de_saut("objets", ["depot.git"]), "alternates"
        )
        self.ecrire("objets/pack/pack-1.promisor")
        self.assertEqual(R.motif_de_saut("objets", []), "clone partiel")


class TestAffichage(unittest.TestCase):
    RACINE = "/demo"

    def afficher(self, plan):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            R.afficher(self.RACINE, plan)
        return sortie.getvalue()

    def partage(self, i, avant, apres, saut=None):
        return {
            "stockage": f"/demo/.repo/project-objects/p{i}.git",
            "avant": avant,
            "apres": apres,
            "refs": {"g": ["refs/heads/16.0"]},
            "saut": saut,
        }

    def test_plan_complet(self):
        """Le plan nomme ce qui part, ce qui reste, les orphelins, les
        stockages laissés, les dix plus gros gains puis le compte des
        autres, et le Python de pyenv devenu inutile."""
        gros = 50 * 1024**2
        plan = {
            "versions": [
                {
                    "version": "16.0",
                    "taille": 0,
                    "arbre": None,
                    "projets": None,
                    "venvs": [],
                }
            ],
            "restantes": [],
            "orphelins": [
                {"stockage": "/demo/o1", "taille": 1024},
                {"stockage": "/demo/o2", "taille": 1024},
            ],
            "partages": [self.partage(99, gros, None, saut="alternates")]
            + [self.partage(i, gros + i, 0) for i in range(12)]
            + [self.partage(50, gros, gros - 1)],
            "pyenv": ["3.10.18"],
        }
        texte = self.afficher(plan)
        self.assertIn("aucun fichier, état seulement", texte)
        self.assertIn("Versions qui restent : aucune", texte)
        self.assertIn("sans dépôt restant : 2, 2.0 Kio", texte)
        self.assertIn("p99.git : laissé tel quel (alternates)", texte)
        self.assertIn("à compacter : 12,", texte)
        self.assertIn("12 référence(s)", texte)
        self.assertIn("… et 2 autre(s)", texte)
        self.assertNotIn("p50.git", texte)
        # Les plus gros gains d'abord : p11 affiché, p0 et p1 comptés.
        self.assertIn("p11.git", texte)
        self.assertNotIn("p0.git", texte)
        self.assertIn("pyenv uninstall 3.10.18", texte)


# ── odoo_version_remove.py : confirmation, effacement, état ───────────────


class TestConfirmation(unittest.TestCase):
    def confirmer(self, plan, oui=False, tty=True, reponse=""):
        sortie = io.StringIO()
        with (
            mock.patch.object(sys.stdin, "isatty", return_value=tty),
            mock.patch("builtins.input", return_value=reponse),
            contextlib.redirect_stdout(sortie),
        ):
            return R.confirmer(plan, oui), sortie.getvalue()

    def test_sans_perte(self):
        """Sans travail perdu, --yes suffit ; sans terminal ni --yes c'est
        non ; au terminal « o » ou « oui » consent, le reste refuse."""
        plan = {"versions": [{"version": "16.0", "non_sauve": []}]}
        self.assertTrue(self.confirmer(plan, oui=True, tty=False)[0])
        ok, texte = self.confirmer(plan, tty=False)
        self.assertFalse(ok)
        self.assertIn("--yes", texte)
        self.assertTrue(self.confirmer(plan, reponse=" OUI ")[0])
        self.assertFalse(self.confirmer(plan, reponse="")[0])

    def test_avec_perte_seul_le_mot_compte(self):
        """Avec du travail perdu, « o » ne suffit plus : seul le mot de
        confirmation consent, et la perte est listée."""
        plan = {
            "versions": [{"version": "16.0", "non_sauve": ["a : un stash"]}]
        }
        ok, texte = self.confirmer(plan, oui=True, reponse="o")
        self.assertFalse(ok)
        self.assertIn("[16.0] a : un stash", texte)
        self.assertTrue(self.confirmer(plan, reponse=R.MOT_CONFIRMATION)[0])


class TestEffacement(DossierJetable):
    def test_un_dossier_en_lecture_seule_est_efface(self):
        """effacer rend inscriptible ce que rmtree ne peut retirer."""
        self.ecrire("ro/sous/f.txt", "x")
        os.chmod("ro/sous", 0o500)
        erreurs = []
        R.effacer(os.path.join(self.tmp, "ro"), erreurs)
        self.assertFalse(os.path.exists("ro"))
        self.assertEqual(erreurs, [])

    def test_un_echec_est_note(self):
        """Un fichier qui résiste est noté, sans exception."""
        chemin = self.ecrire("f.txt", "x")
        erreurs = []
        with mock.patch.object(
            R.os, "remove", side_effect=PermissionError("non")
        ):
            R.effacer(chemin, erreurs)
        self.assertEqual(erreurs, [f"{chemin}: non"])

    def test_etat_mis_a_jour(self):
        """mettre_a_jour_etat retire la version de la liste et de l'état ;
        l'active retirée cède la place à .odoo-version si elle reste
        installée, sinon à rien."""
        self.ecrire(R.FICHIER_INSTALLEES, "odoo16.0\nodoo17.0\nodoo18.0\n")
        self.ecrire(R.FICHIER_VERSION, "18.0\n")
        etat = {
            "current_odoo_version": "16.0",
            "odoo_versions": {v: {} for v in ("16.0", "17.0", "18.0")},
        }
        self.ecrire(R.FICHIER_ETAT, json.dumps(etat))
        R.mettre_a_jour_etat(self.tmp, ["16.0"])
        self.assertEqual(
            self.lire(R.FICHIER_INSTALLEES), "odoo17.0\nodoo18.0\n"
        )
        nouveau = json.loads(self.lire(R.FICHIER_ETAT))
        self.assertEqual(sorted(nouveau["odoo_versions"]), ["17.0", "18.0"])
        self.assertEqual(nouveau["current_odoo_version"], "18.0")
        R.mettre_a_jour_etat(self.tmp, ["18.0"])
        nouveau = json.loads(self.lire(R.FICHIER_ETAT))
        self.assertIsNone(nouveau["current_odoo_version"])

    def test_etat_illisible_laisse_tel_quel(self):
        """Un état JSON invalide n'est ni réécrit ni cause d'exception."""
        self.ecrire(R.FICHIER_ETAT, "{")
        R.mettre_a_jour_etat(self.tmp, ["16.0"])
        self.assertEqual(self.lire(R.FICHIER_ETAT), "{")

    def test_manifeste_regenere_d_un_coup(self):
        """Sans manifeste local rien n'est régénéré ; sinon le fichier
        temporaire remplace le manifeste, et un échec rend la dernière
        ligne du message, ou le code faute de message."""
        appels = []

        def regenerer(racine, sortie):
            appels.append(sortie)
            with open(sortie, "w") as fh:
                fh.write("<manifest/>\n")
            return 0, ""

        self.assertIsNone(R.regenerer_manifeste(self.tmp, regenerer))
        self.assertEqual(appels, [])
        self.ecrire(R.MANIFESTE_LOCAL, "<ancien/>\n")
        self.assertIsNone(R.regenerer_manifeste(self.tmp, regenerer))
        self.assertEqual(self.lire(R.MANIFESTE_LOCAL), "<manifest/>\n")
        self.assertEqual(
            R.regenerer_manifeste(self.tmp, lambda r, s: (2, "a\nboum\n")),
            "boum",
        )
        self.assertEqual(
            R.regenerer_manifeste(self.tmp, lambda r, s: (0, "")), "0"
        )

    def test_executer_compte_et_saute(self):
        """executer efface versions et orphelins, signale un manifeste non
        régénéré, et ne compacte que les stockages au gain suffisant."""
        self.ecrire(".venv.odoo16.0_python3.10.18/f", "x" * 8192)
        self.ecrire("orphelin/f", "x" * 8192)
        self.ecrire(R.MANIFESTE_LOCAL, "<ancien/>\n")
        venv = os.path.join(self.tmp, ".venv.odoo16.0_python3.10.18")
        orphelin = os.path.join(self.tmp, "orphelin")
        utile = {"saut": None, "apres": 0, "avant": R.SEUIL_GAIN}
        plan = {
            "versions": [
                {
                    "version": "16.0",
                    "arbre": None,
                    "projets": None,
                    "venvs": [venv],
                    "taille": R.taille(venv),
                }
            ],
            "orphelins": [
                {"stockage": orphelin, "taille": R.taille(orphelin)}
            ],
            "partages": [
                {"saut": "alternates", "apres": None, "avant": 0},
                {"saut": None, "apres": 1, "avant": R.SEUIL_GAIN},
                utile,
            ],
        }
        attendu = (
            plan["versions"][0]["taille"] + plan["orphelins"][0]["taille"]
        )
        with mock.patch.object(R, "compacter", return_value=7) as compacter:
            rendu, erreurs = R.executer(
                self.tmp, plan, regenerer=lambda r, s: (1, "refus")
            )
        compacter.assert_called_once_with(utile, erreurs)
        self.assertEqual(rendu, attendu + 7)
        self.assertFalse(os.path.exists(venv))
        self.assertFalse(os.path.exists(orphelin))
        self.assertEqual(len(erreurs), 1)
        self.assertIn("manifeste local non régénéré (refus)", erreurs[0])


class TestMainRetrait(DossierJetable):
    """main() sur un checkout sans dépôt git : git ne doit jamais tourner."""

    def setUp(self):
        super().setUp()
        self.ecrire(R.FICHIER_VERSION, "18.0\n")
        self.ecrire(R.FICHIER_INSTALLEES, "odoo18.0\nodoo16.0\n")
        self.ecrire(R.FICHIER_SUPPORT, json.dumps(DONNEES))
        self.venv = self.ecrire(".venv.odoo16.0_python3.10.18/f", "x")
        os.makedirs(os.path.join("maison", ".pyenv", "versions", "3.10.18"))
        mock.patch.dict(
            os.environ, {"HOME": os.path.join(self.tmp, "maison")}
        ).start()
        mock.patch.object(
            R, "git", side_effect=AssertionError("git lancé")
        ).start()
        self.addCleanup(mock.patch.stopall)

    def lancer(self, *args, tty=False, reponse=""):
        sortie = io.StringIO()
        with (
            mock.patch.object(sys.stdin, "isatty", return_value=tty),
            mock.patch("builtins.input", return_value=reponse),
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(sortie),
        ):
            code = R.main(["--root", self.tmp, *args])
        return code, sortie.getvalue()

    def test_essai_a_sec_signale_le_python_de_pyenv(self):
        """--dry-run affiche le plan, Python de pyenv compris, et
        n'efface rien."""
        code, texte = self.lancer("--version", "odoo16.0", "--dry-run")
        self.assertEqual(code, R.EXIT_OK)
        self.assertIn("pyenv uninstall 3.10.18", texte)
        self.assertIn("Versions qui restent : 18.0", texte)
        self.assertTrue(os.path.exists(self.venv))

    def test_retrait_confirme_au_terminal(self):
        """Au terminal, « o » efface le venv et retire la version de la
        liste des installées."""
        code, texte = self.lancer("--version", "16.0", tty=True, reponse="o")
        self.assertEqual(code, R.EXIT_OK)
        self.assertFalse(os.path.exists(self.venv))
        self.assertEqual(self.lire(R.FICHIER_INSTALLEES), "odoo18.0\n")
        self.assertIn("Espace rendu", texte)

    def test_sans_terminal_ni_yes_rien_n_est_efface(self):
        """Sans terminal ni --yes, main refuse et garde tout."""
        code, _texte = self.lancer("--version", "16.0")
        self.assertEqual(code, R.EXIT_REFUS)
        self.assertTrue(os.path.exists(self.venv))

    def test_versions_absentes(self):
        """Une version sans trace est signalée ; seule, rien n'est fait ;
        avec une autre, le retrait de l'autre continue."""
        code, texte = self.lancer("--version", "15.0", "--yes")
        self.assertEqual(code, R.EXIT_OK)
        self.assertIn("Rien d'installé pour 15.0.", texte)
        self.assertTrue(os.path.exists(self.venv))
        code, _texte = self.lancer(
            "--version", "15.0", "--version", "16.0", "--yes"
        )
        self.assertEqual(code, R.EXIT_OK)
        self.assertFalse(os.path.exists(self.venv))

    def test_forme_de_version_invalide(self):
        """Une version qui n'a pas la forme « 16.0 » est une erreur
        d'usage (code 2)."""
        with self.assertRaises(SystemExit) as sortie:
            self.lancer("--version", "seize")
        self.assertEqual(sortie.exception.code, R.EXIT_USAGE)


if __name__ == "__main__":
    unittest.main()
