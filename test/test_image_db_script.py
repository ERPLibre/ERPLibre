#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La ligne de commande de script/database/image_db.py : les listes qu'elle
affiche, l'ordre des vagues de --generate_bash_cmd_parallel, la suite de
commandes qui fabrique une image, et run_cmd.

main() lit `.odoo-version` et `conf/module_list_image_db_odoo.json` par des
chemins relatifs : chaque test se place dans un répertoire temporaire qui
porte une configuration inventée. run_cmd y est remplacé par un enregistreur,
si bien qu'aucune commande ne tourne ; les tests de run_cmd remplacent
subprocess.Popen. La lecture de la configuration elle-même est couverte par
test/test_image_db.py."""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import uuid
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from script.database import image_db as I  # noqa: E402

# Une configuration inventée qui exerce chaque champ lu par main() : une
# racine, une racine avec démo, un thème, un délai, deux paquets dans une
# même image, une image désactivée et une autre version.
CONFIG = {
    "odoo18.0_base": {
        "base": "",
        "image_list": [{"module": ["mod_a", "mod_b"]}],
    },
    "odoo18.0_demo": {
        "base": "",
        "with_demo": True,
        "image_list": [{"module": ["mod_a"]}],
    },
    "odoo18.0_site": {
        "base": "odoo18.0_base",
        "image_list": [{"module": ["mod_site"], "theme": "theme_demo"}],
    },
    "odoo18.0_site_vente": {
        "base": "odoo18.0_site",
        "delay": 1,
        "image_list": [{"module": ["mod_vente"]}],
    },
    "odoo18.0_site_crm": {
        "base": "odoo18.0_site",
        "image_list": [
            {"module": ["mod_crm"]},
            {"module": ["mod_chat"], "pkg_name": "chat"},
        ],
    },
    "odoo18.0_ancien": {
        "base": "",
        "disable": True,
        "image_list": [{"module": ["mod_ancien"]}],
    },
    "odoo17.0_base": {
        "base": "",
        "image_list": [{"module": ["mod_dixsept"]}],
    },
}

SUFFIXE = "abc123"
# La vraie fonction, prise avant que les tests ne la remplacent.
_UUID4 = uuid.uuid4


class _DansUnDepot(unittest.TestCase):
    """Un répertoire temporaire courant, avec sa configuration d'images et
    son `.odoo-version`, et run_cmd remplacé par un enregistreur."""

    config = CONFIG
    odoo_version = "18.0"

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        ancien = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, ancien)
        if self.config is not None:
            os.makedirs("conf")
            with open(I.CONFIG_IMAGE_DB, "w") as f:
                json.dump(self.config, f)
        if self.odoo_version is not None:
            with open(".odoo-version", "w") as f:
                f.write(self.odoo_version)

        self.commandes = []
        self.statuts = {}

        def enregistrer(cmd, quiet=False, sys_exit=True):
            self.commandes.append((cmd, quiet, sys_exit))
            return self.statuts.get(cmd, 0)

        p = mock.patch.object(I, "run_cmd", side_effect=enregistrer)
        p.start()
        self.addCleanup(p.stop)
        uuid_fixe = mock.Mock(hex=SUFFIXE + "0" * 26)
        p = mock.patch.object(I.uuid, "uuid4", return_value=uuid_fixe)
        p.start()
        self.addCleanup(p.stop)

    def lancer(self, *args):
        """Lance main() avec `args` ; rend (code de sortie ou None, sortie
        standard)."""
        sortie = io.StringIO()
        code = None
        with mock.patch.object(sys, "argv", ["image_db.py", *args]):
            with contextlib.redirect_stdout(sortie):
                try:
                    I.main()
                except SystemExit as e:
                    code = e.code
        return code, sortie.getvalue()

    def cmds(self):
        return [c for c, _, _ in self.commandes]


class TestGetConfig(unittest.TestCase):
    def test_les_drapeaux_valent_faux_et_les_options_none_par_defaut(self):
        with mock.patch.object(sys, "argv", ["image_db.py"]):
            config = I.get_config()
        self.assertIsNone(config.image)
        self.assertIsNone(config.odoo_version)
        for drapeau in (
            "generate_list_only",
            "generate_bash_cmd_parallel",
            "show_list_only",
            "check_addons_exist",
            "keep_database",
        ):
            self.assertIs(getattr(config, drapeau), False, drapeau)

    def test_les_options_sont_lues(self):
        argv = ["image_db.py", "--image", "odoo18.0_site"]
        argv += ["--odoo_version", "18.0", "--keep_database"]
        with mock.patch.object(sys, "argv", argv):
            config = I.get_config()
        self.assertEqual("odoo18.0_site", config.image)
        self.assertEqual("18.0", config.odoo_version)
        self.assertTrue(config.keep_database)


class TestListes(_DansUnDepot):
    def test_show_list_affiche_chaque_paquet_trie_sans_image_desactivee(self):
        code, sortie = self.lancer("--show_list_only")
        self.assertEqual(0, code)
        self.assertEqual(
            [
                "odoo18.0_base",
                "odoo18.0_demo",
                "odoo18.0_site",
                "odoo18.0_site_crm",
                "odoo18.0_site_crm_chat",
                "odoo18.0_site_vente",
            ],
            sortie.splitlines(),
        )
        self.assertEqual([], self.commandes)

    def test_generate_list_donne_une_commande_par_image_active(self):
        code, sortie = self.lancer("--generate_list_only")
        self.assertEqual(0, code)
        attendu = [
            f"{I.IMAGE_DB_BIN} --odoo_version 18.0 --image {nom}"
            for nom in (
                "odoo18.0_base",
                "odoo18.0_demo",
                "odoo18.0_site",
                "odoo18.0_site_vente",
                "odoo18.0_site_crm",
            )
        ]
        self.assertEqual(attendu, sortie.splitlines())

    def test_odoo_version_en_option_prime_sur_le_fichier(self):
        code, sortie = self.lancer(
            "--generate_list_only", "--odoo_version", "17.0"
        )
        self.assertEqual(0, code)
        self.assertEqual(
            [f"{I.IMAGE_DB_BIN} --odoo_version 17.0 --image odoo17.0_base"],
            sortie.splitlines(),
        )


class TestVersionAbsente(_DansUnDepot):
    odoo_version = None

    def test_sans_odoo_version_ni_option_la_sortie_vaut_1(self):
        with self.assertLogs(I._logger, "ERROR") as journal:
            code, sortie = self.lancer("--show_list_only")
        self.assertEqual(1, code)
        self.assertEqual("", sortie)
        self.assertIn(".odoo-version", journal.output[0])


class TestConfigurationAbsente(_DansUnDepot):
    config = None

    def test_sans_configuration_la_sortie_vaut_1_sans_commande(self):
        with self.assertLogs(I._logger, "ERROR") as journal:
            code, _ = self.lancer("--image", "odoo18.0_base")
        self.assertEqual(1, code)
        self.assertIn("module_list_image_db_odoo.json", journal.output[0])
        self.assertEqual([], self.commandes)


class TestCheckAddonsExist(_DansUnDepot):
    def verifies(self):
        return sorted(c.rsplit(" ", 1)[1] for c in self.cmds())

    def test_chaque_module_actif_de_la_version_est_verifie_une_fois(self):
        code, sortie = self.lancer("--check_addons_exist")
        self.assertEqual(0, code)
        self.assertIn("No module missing", sortie)
        self.assertEqual(
            ["mod_a", "mod_b", "mod_chat", "mod_crm", "mod_site", "mod_vente"],
            self.verifies(),
        )
        for cmd, quiet, sys_exit in self.commandes:
            self.assertTrue(
                cmd.startswith(
                    f"{I.PYTHON_BIN} ./script/addons/check_addons_exist.py -m "
                ),
                cmd,
            )
            self.assertTrue(quiet)
            self.assertFalse(sys_exit)

    def test_un_module_manquant_est_liste_et_la_sortie_vaut_1(self):
        prefixe = f"{I.PYTHON_BIN} ./script/addons/check_addons_exist.py -m "
        self.statuts[prefixe + "mod_crm"] = 1
        self.statuts[prefixe + "mod_b"] = 1
        code, sortie = self.lancer("--check_addons_exist")
        self.assertEqual(1, code)
        self.assertIn("Missing module", sortie)
        self.assertIn("['mod_b', 'mod_crm']", sortie)


def _vagues(sortie):
    """Les vagues annoncées par --generate_bash_cmd_parallel, chacune la
    liste de ses images."""
    vagues = []
    for ligne in sortie.splitlines():
        if ligne.startswith("echo 'Generate imageDB : ["):
            vagues.append(ligne.split("[", 1)[1].rstrip("]'").split(" "))
    return vagues


class TestGenerationParallele(_DansUnDepot):
    def test_les_vagues_suivent_les_dependances_et_le_delai(self):
        code, sortie = self.lancer("--generate_bash_cmd_parallel")
        self.assertEqual(0, code)
        self.assertEqual(
            [
                ["odoo18.0_base", "odoo18.0_demo"],
                ["odoo18.0_site"],
                # site_vente attend une vague de plus que sa sœur : delay 1.
                ["odoo18.0_site_crm"],
                ["odoo18.0_site_vente"],
            ],
            _vagues(sortie),
        )

    def test_une_vague_multiple_passe_par_parallel_et_chacune_s_arrete_en_echec(
        self,
    ):
        _, sortie = self.lancer("--generate_bash_cmd_parallel")
        lignes = sortie.splitlines()
        cmd = f"{I.IMAGE_DB_BIN} --odoo_version 18.0 --image"
        self.assertEqual(
            f'parallel ::: "{cmd} odoo18.0_base" "{cmd} odoo18.0_demo"',
            lignes[1],
        )
        self.assertEqual(f"{cmd} odoo18.0_site", lignes[4])
        arret = "status=$?; [ $status -ne 0 ] && exit $status"
        self.assertEqual(4, lignes.count(arret))
        self.assertEqual(arret, lignes[-1])


class TestGenerationParalleleOrpheline(_DansUnDepot):
    config = {
        "odoo18.0_base": {"base": "", "image_list": []},
        "odoo18.0_orphelin": {"base": "odoo18.0_absent", "image_list": []},
        "odoo18.0_fille": {"base": "odoo18.0_base", "image_list": []},
    }

    def test_une_image_dont_la_base_manque_part_en_derniere_vague(self):
        with self.assertLogs(I._logger, "INFO") as journal:
            code, sortie = self.lancer("--generate_bash_cmd_parallel")
        self.assertEqual(0, code)
        self.assertEqual(
            [["odoo18.0_base"], ["odoo18.0_fille"], ["odoo18.0_orphelin"]],
            _vagues(sortie),
        )
        self.assertIn("Missing dependencies", "\n".join(journal.output))


class TestFabricationImage(_DansUnDepot):
    def temp(self, image):
        return f"temp_img_create_{image}_{SUFFIXE}"

    def test_sans_image_la_base_de_la_version_est_creee_puis_detruite(self):
        code, _ = self.lancer()
        self.assertIsNone(code)
        t = self.temp("odoo18.0_base")
        self.assertEqual(
            [
                f"./odoo_bin.sh db drop --if-exists {t}",
                f"./odoo_bin.sh db create {t}",
                f"./script/addons/install_addons.sh {t} mod_a,mod_b",
                f"./odoo_bin.sh db dump {t} --image odoo18.0_base",
                f"./odoo_bin.sh db drop {t}",
            ],
            self.cmds(),
        )

    def test_une_image_avec_demo_cree_la_base_avec_demo(self):
        self.lancer("--image", "odoo18.0_demo")
        t = self.temp("odoo18.0_demo")
        self.assertIn(f"./odoo_bin.sh db create {t} --demo", self.cmds())

    def test_une_image_derivee_restaure_sa_base_et_installe_le_theme_apres(
        self,
    ):
        self.lancer("--image", "odoo18.0_site")
        t = self.temp("odoo18.0_site")
        self.assertEqual(
            [
                f"./odoo_bin.sh db drop --if-exists {t}",
                "./script/database/db_restore.py --database"
                f" {t} --image odoo18.0_base",
                f"./script/addons/install_addons.sh {t} mod_site",
                f"./script/addons/install_addons_theme.sh {t} theme_demo",
                f"./odoo_bin.sh db dump {t} --image odoo18.0_site",
                f"./odoo_bin.sh db drop {t}",
            ],
            self.cmds(),
        )

    def test_chaque_paquet_s_ajoute_a_la_meme_base_et_donne_son_image(self):
        self.lancer("--image", "odoo18.0_site_crm", "--keep_database")
        t = self.temp("odoo18.0_site_crm")
        self.assertEqual(
            [
                f"./odoo_bin.sh db drop --if-exists {t}",
                "./script/database/db_restore.py --database"
                f" {t} --image odoo18.0_site",
                f"./script/addons/install_addons.sh {t} mod_crm",
                f"./odoo_bin.sh db dump {t} --image odoo18.0_site_crm",
                f"./script/addons/install_addons.sh {t} mod_chat",
                f"./odoo_bin.sh db dump {t} --image odoo18.0_site_crm_chat",
            ],
            self.cmds(),
        )

    def test_keep_database_garde_la_base_temporaire(self):
        self.lancer("--image", "odoo18.0_base", "--keep_database")
        t = self.temp("odoo18.0_base")
        self.assertEqual(
            f"./odoo_bin.sh db dump {t} --image odoo18.0_base", self.cmds()[-1]
        )
        self.assertNotIn(f"./odoo_bin.sh db drop {t}", self.cmds())

    def test_le_nom_temporaire_change_d_un_lancement_a_l_autre(self):
        with mock.patch.object(I.uuid, "uuid4", wraps=_UUID4):
            self.lancer()
            self.lancer()
        creations = [c for c in self.cmds() if " db create " in c]
        self.assertEqual(2, len(creations))
        self.assertNotEqual(creations[0], creations[1])
        for c in creations:
            nom = c.rsplit(" ", 1)[1]
            self.assertRegex(
                nom, r"^temp_img_create_odoo18\.0_base_[0-9a-f]{6}$"
            )

    def test_une_image_inconnue_sort_en_1_sans_commande(self):
        with self.assertLogs(I._logger, "ERROR"):
            code, _ = self.lancer("--image", "odoo18.0_inconnue")
        self.assertEqual(1, code)
        self.assertEqual([], self.commandes)

    def test_une_image_desactivee_sort_en_1_sans_commande(self):
        with self.assertLogs(I._logger, "INFO") as journal:
            code, _ = self.lancer("--image", "odoo18.0_ancien")
        self.assertEqual(1, code)
        self.assertIn("disabled", journal.output[0])
        self.assertEqual([], self.commandes)

    def _echouer_a_l_installation(self, t):
        """run_cmd sort en 2 sur l'installation des modules de `t`, comme
        le vrai run_cmd sur une commande en échec."""
        installer = f"./script/addons/install_addons.sh {t} mod_a,mod_b"

        def echouer(cmd, quiet=False, sys_exit=True):
            self.commandes.append((cmd, quiet, sys_exit))
            if cmd == installer:
                sys.exit(2)
            return 0

        I.run_cmd.side_effect = echouer

    def test_une_etape_en_echec_detruit_quand_meme_la_base_temporaire(self):
        """Sans --keep_database, une étape en échec détruit quand même la
        base temporaire temp_img_create_<image>_<hex> : chaque relance en
        crée une nouvelle sous un autre suffixe, qui sinon s'accumulerait
        sur le serveur. Le code de sortie reste celui de l'étape en échec,
        et le drop ne sort pas de lui-même s'il échoue à son tour."""
        t = self.temp("odoo18.0_base")
        self._echouer_a_l_installation(t)
        code, _ = self.lancer("--image", "odoo18.0_base")
        self.assertEqual(2, code)
        self.assertEqual(
            (f"./odoo_bin.sh db drop {t}", False, False), self.commandes[-1]
        )
        self.assertNotIn(
            f"./odoo_bin.sh db dump {t} --image odoo18.0_base", self.cmds()
        )

    def test_keep_database_garde_la_base_d_une_etape_en_echec(self):
        t = self.temp("odoo18.0_base")
        self._echouer_a_l_installation(t)
        code, _ = self.lancer("--image", "odoo18.0_base", "--keep_database")
        self.assertEqual(2, code)
        self.assertNotIn(f"./odoo_bin.sh db drop {t}", self.cmds())

    def test_apres_succes_le_drop_en_echec_sort_encore_de_lui_meme(self):
        self.lancer("--image", "odoo18.0_base")
        t = self.temp("odoo18.0_base")
        self.assertEqual(
            (f"./odoo_bin.sh db drop {t}", False, True), self.commandes[-1]
        )


class TestImageSaBase(_DansUnDepot):
    config = {
        "odoo18.0_seule": {
            "base": "odoo18.0_seule",
            "image_list": [{"module": ["mod_a"]}],
        },
    }

    def test_une_image_qui_se_nomme_pour_base_part_d_une_base_neuve(self):
        self.lancer("--image", "odoo18.0_seule")
        cmds = self.cmds()
        self.assertIn(
            f"./odoo_bin.sh db create temp_img_create_odoo18.0_seule_{SUFFIXE}",
            cmds,
        )
        self.assertFalse([c for c in cmds if "db_restore.py" in c])


class TestVersionAvecFinDeLigne(_DansUnDepot):
    odoo_version = "18.0\n"

    def test_la_fin_de_ligne_de_odoo_version_est_ignoree(self):
        """main() retire la fin de ligne de `.odoo-version`. Un fichier
        terminé par une fin de ligne, ce qu'écrit tout éditeur et
        `echo 18.0 > .odoo-version`, donnerait sinon la version « 18.0\\n » :
        le préfixe « odoo18.0\\n » ne correspondrait à aucune image, les
        listes sortiraient vides et l'image par défaut serait introuvable.
        Les scripts shell du dépôt lisent ce fichier par xargs, qui la
        retire aussi."""
        code, sortie = self.lancer("--show_list_only")
        self.assertEqual(0, code)
        self.assertIn("odoo18.0_base", sortie.splitlines())


class TestRunCmd(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(I.subprocess, "Popen")
        self.popen = p.start()
        self.addCleanup(p.stop)

    def processus(self, code, stdout="", stderr=""):
        proc = self.popen.return_value
        proc.communicate.return_value = (stdout, stderr)
        proc.returncode = code
        return proc

    def test_un_succes_rend_0_et_passe_la_commande_au_shell(self):
        self.processus(0, "ok")
        with self.assertLogs(I._logger, "INFO") as journal:
            self.assertEqual(0, I.run_cmd("echo demo"))
        self.popen.assert_called_once()
        args, kwargs = self.popen.call_args
        self.assertEqual(("echo demo",), args)
        self.assertTrue(kwargs["shell"])
        self.assertTrue(kwargs["text"])
        self.assertIn("Run cmd: echo demo", journal.output[0])
        self.assertFalse([o for o in journal.output if o.startswith("ERROR")])

    def test_un_echec_sort_avec_le_code_de_la_commande(self):
        self.processus(3, "", "erreur demo")
        with self.assertLogs(I._logger, "INFO") as journal:
            with self.assertRaises(SystemExit) as sortie:
                I.run_cmd("false")
        self.assertEqual(3, sortie.exception.code)
        erreurs = [o for o in journal.output if o.startswith("ERROR")]
        self.assertTrue(any("erreur demo" in o for o in erreurs), erreurs)
        self.assertTrue(any("Command failed : 'false'" in o for o in erreurs))

    def test_sans_sys_exit_un_echec_rend_son_code(self):
        self.processus(4)
        with self.assertLogs(I._logger, "INFO"):
            self.assertEqual(4, I.run_cmd("false", sys_exit=False))

    def test_quiet_ne_journalise_rien_meme_en_echec(self):
        self.processus(5, "", "erreur demo")
        with self.assertNoLogs(I._logger, "DEBUG"):
            self.assertEqual(5, I.run_cmd("false", quiet=True, sys_exit=False))


if __name__ == "__main__":
    unittest.main()
