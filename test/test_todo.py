#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import ast
import builtins
import io
import json
import os
import re
import shutil
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, mock_open, patch

# Les chemins de configuration viennent de LEUR module, jamais d'un
# ré-export : todo.py en portait trois copies que rien ne lisait, et dont
# l'une CONTREDISAIT l'autorité sur l'override privé. Cette épreuve
# épinglait la copie, donc le contresens.
from script.config.config_file import (
    CONFIG_FILE,
    CONFIG_OVERRIDE_FILE,
    LOGO_ASCII_FILE,
)
from script.todo import todo_i18n
from script.todo.database_manager import DatabaseManager
from script.todo.todo import (
    ANDROID_DIR,
    ENABLE_CRASH,
    ERROR_LOG_PATH,
    GRADLE_FILE,
    MOBILE_HOME_PATH,
    STRINGS_FILE,
    TODO,
    VENV_ERPLIBRE,
)
from script.todo.version_manager import (
    INSTALLED_ODOO_VERSION_FILE,
    ODOO_VERSION_FILE,
    VERSION_DATA_FILE,
    get_odoo_version,
)


class TestTODOInit(unittest.TestCase):
    def test_initial_attributes(self):
        todo = TODO()
        self.assertIsNone(todo.dir_path)
        self.assertIsNone(todo.selected_file_path)
        self.assertIsNotNone(todo.config_file)
        self.assertIsNotNone(todo.execute)
        self.assertIsNotNone(todo.kdbx_manager)


class TestFillHelpInfo(unittest.TestCase):
    def setUp(self):
        self.todo = TODO()

    @patch("script.todo.todo.t")
    def test_basic_help_info(self, mock_t):
        mock_t.side_effect = lambda k: {
            "command": "Command:",
            "back": "Back",
        }.get(k, k)
        choices = [
            {"prompt_description": "Option A"},
            {"prompt_description": "Option B"},
        ]
        result = self.todo.fill_help_info(choices)
        self.assertIn("[1] Option A", result)
        self.assertIn("[2] Option B", result)
        self.assertIn("[0] Back", result)

    @patch("script.todo.todo.t")
    def test_with_prompt_description_key(self, mock_t):
        mock_t.side_effect = lambda k: {
            "command": "Command:",
            "back": "Back",
            "my_key": "Translated Description",
        }.get(k, k)
        choices = [
            {
                "prompt_description": "fallback",
                "prompt_description_key": "my_key",
            },
        ]
        result = self.todo.fill_help_info(choices)
        self.assertIn("[1] Translated Description", result)

    @patch("script.todo.todo.t")
    def test_empty_list(self, mock_t):
        mock_t.side_effect = lambda k: {
            "command": "Command:",
            "back": "Back",
        }.get(k, k)
        result = self.todo.fill_help_info([])
        self.assertIn("Command:", result)
        self.assertIn("[0] Back", result)
        self.assertNotIn("[1]", result)


class TestGetOdooVersion(unittest.TestCase):
    def test_reads_version_data(self):
        version_data = {
            "odoo18.0_python3.12.16": {
                "odoo_version": "18.0",
                "python_version": "3.12.16",
                "default": True,
                "is_deprecated": False,
            },
            "odoo16.0_python3.10.18": {
                "odoo_version": "16.0",
                "python_version": "3.10.18",
                "default": False,
                "is_deprecated": False,
            },
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            version_file = os.path.join(tmpdir, "version.json")
            with open(version_file, "w") as f:
                json.dump(version_data, f)

            odoo_version_file = os.path.join(tmpdir, ".odoo-version")
            with open(odoo_version_file, "w") as f:
                f.write("18.0")

            with (
                patch(
                    "script.todo.version_manager.VERSION_DATA_FILE",
                    version_file,
                ),
                patch(
                    "script.todo.version_manager.INSTALLED_ODOO_VERSION_FILE",
                    os.path.join(tmpdir, "nonexistent.txt"),
                ),
                patch(
                    "script.todo.version_manager.ODOO_VERSION_FILE",
                    odoo_version_file,
                ),
            ):
                versions, installed, odoo_current = get_odoo_version()

            self.assertEqual(len(versions), 2)
            self.assertEqual(odoo_current, "odoo18.0")
            # Check erplibre_version was added
            names = [v["erplibre_version"] for v in versions]
            self.assertIn("odoo18.0_python3.12.16", names)
            self.assertIn("odoo16.0_python3.10.18", names)

    def test_installed_versions_read(self):
        version_data = {
            "odoo18.0_python3.12.16": {
                "odoo_version": "18.0",
                "python_version": "3.12.16",
                "default": True,
                "is_deprecated": False,
            },
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            version_file = os.path.join(tmpdir, "version.json")
            with open(version_file, "w") as f:
                json.dump(version_data, f)

            installed_file = os.path.join(tmpdir, "installed.txt")
            with open(installed_file, "w") as f:
                f.write("odoo18.0\nodoo16.0\n")

            with (
                patch(
                    "script.todo.version_manager.VERSION_DATA_FILE",
                    version_file,
                ),
                patch(
                    "script.todo.version_manager.INSTALLED_ODOO_VERSION_FILE",
                    installed_file,
                ),
                patch(
                    "script.todo.version_manager.ODOO_VERSION_FILE",
                    os.path.join(tmpdir, "nonexistent"),
                ),
            ):
                versions, installed, odoo_current = get_odoo_version()

            self.assertEqual(installed, ["odoo16.0", "odoo18.0"])
            self.assertIsNone(odoo_current)

    def test_no_version_data_raises(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            version_file = os.path.join(tmpdir, "empty.json")
            with open(version_file, "w") as f:
                json.dump({}, f)

            with patch("script.todo.version_manager.VERSION_DATA_FILE", version_file):
                with self.assertRaises(Exception):
                    get_odoo_version()


class TestOnDirSelected(unittest.TestCase):
    @patch("script.todo.todo.todo_file_browser", create=True)
    def test_sets_dir_path(self, mock_browser):
        todo = TODO()
        todo.on_dir_selected("/some/path")
        self.assertEqual(todo.dir_path, "/some/path")


class TestExecuteFromConfiguration(unittest.TestCase):
    def test_with_command(self):
        todo = TODO()
        todo.execute = MagicMock()
        dct = {"command": "./run.sh"}
        todo.execute_from_configuration(dct)
        todo.execute.exec_command_live.assert_called()

    def test_every_command_entry_of_the_real_config_is_reachable(self):
        """Le dict synthétique du test précédent ne suffisait pas.

        `4fc15c3` a renommé la clé cherchée par le code en « Command: »,
        le libellé affiché. Plus aucune entrée de todo.json ne
        correspondait, et « Open ERPLibre with TODO 🤖 » ne faisait plus
        rien — sans erreur, le `if` étant simplement faux. Seule la VRAIE
        configuration relie les deux côtés.
        """
        with open(CONFIG_FILE) as fh:
            config = json.load(fh)

        entrees = []

        def parcourir(noeud):
            if isinstance(noeud, dict):
                if "command" in noeud:
                    entrees.append(noeud)
                for valeur in noeud.values():
                    parcourir(valeur)
            elif isinstance(noeud, list):
                for element in noeud:
                    parcourir(element)

        parcourir(config)
        self.assertTrue(entrees, "todo.json n'a plus d'entrée `command`")

        for entree in entrees:
            todo = TODO()
            todo.execute = MagicMock()
            todo.execute_from_configuration(entree)
            self.assertTrue(
                todo.execute.exec_command_live.called,
                f"entrée ignorée en silence : {entree.get('command')}",
            )

    def test_with_makefile_cmd(self):
        todo = TODO()
        todo.execute = MagicMock()
        todo.execute.exec_command_live.return_value = 0
        dct = {"makefile_cmd": "run_test"}
        todo.execute_from_configuration(dct)
        call_args = todo.execute.exec_command_live.call_args
        self.assertIn("make run_test", call_args[0][0])

    def test_makefile_cmd_ignored_when_flag(self):
        todo = TODO()
        todo.execute = MagicMock()
        dct = {"makefile_cmd": "run_test"}
        todo.execute_from_configuration(dct, ignore_makefile=True)
        todo.execute.exec_command_live.assert_not_called()

    def test_with_callback(self):
        todo = TODO()
        todo.execute = MagicMock()
        callback = MagicMock()
        dct = {"callback": callback}
        todo.execute_from_configuration(dct)
        callback.assert_called_once_with(dct)

    def test_makefile_error_stops_execution(self):
        todo = TODO()
        todo.execute = MagicMock()
        todo.execute.exec_command_live.return_value = 1
        callback = MagicMock()
        dct = {"makefile_cmd": "broken", "callback": callback}
        todo.execute_from_configuration(dct)
        callback.assert_not_called()


class TestConstants(unittest.TestCase):
    def test_config_file_path(self):
        self.assertEqual(CONFIG_FILE, "./script/todo/todo.json")

    def test_config_override_path(self):
        """LE CHEMIN QUE LE CHARGEUR LIT. Cette épreuve épinglait celui
        d'une copie morte — « ./private/todo/todo.json » — que rien
        n'ouvrait jamais. Qui s'y fiait écrivait un fichier de réglages
        qu'aucune lecture ne prenait, sans message."""
        self.assertEqual(
            CONFIG_OVERRIDE_FILE, "./private/todo/todo_override.json"
        )

    def test_no_copy_of_these_paths_lives_elsewhere(self):
        """Ce module est le SEUL à les nommer. Une copie reprise ailleurs
        ne suit pas, et c'est exactement ainsi que l'une d'elles a fini par
        désigner un fichier que personne ne lit."""
        import ast
        import io as _io

        chemin = Path(__file__).resolve().parents[1] / "script" / "todo"
        for fichier in sorted(chemin.glob("*.py")):
            with _io.open(fichier, encoding="utf-8") as fh:
                arbre = ast.parse(fh.read())
            poses = {
                cible.id
                for noeud in ast.walk(arbre)
                if isinstance(noeud, ast.Assign)
                for cible in noeud.targets
                if isinstance(cible, ast.Name)
            }
            with self.subTest(fichier=fichier.name):
                self.assertEqual(
                    set(),
                    poses
                    & {
                        "CONFIG_FILE",
                        "CONFIG_OVERRIDE_FILE",
                        "LOGO_ASCII_FILE",
                    },
                )

    def test_logo_path(self):
        self.assertEqual(LOGO_ASCII_FILE, "./script/todo/logo_ascii.txt")

    def test_venv_erplibre(self):
        self.assertEqual(VENV_ERPLIBRE, ".venv.erplibre")

    def test_file_error_path(self):
        self.assertEqual(ERROR_LOG_PATH, ".erplibre.error.txt")

    def test_version_data_file(self):
        self.assertEqual(
            VERSION_DATA_FILE,
            os.path.join("conf", "supported_version_erplibre.json"),
        )

    def test_mobile_paths(self):
        self.assertEqual(ANDROID_DIR, "android")
        self.assertIn("mobile", MOBILE_HOME_PATH)


class TestDeployGitServer(unittest.TestCase):
    def test_local_mode(self):
        todo = TODO()
        todo.execute = MagicMock()
        todo._deploy_git_server(production_ready=False, action="init")
        cmd = todo.execute.exec_command_live.call_args[0][0]
        self.assertIn("--action init", cmd)
        self.assertNotIn("--production-ready", cmd)

    def test_production_mode(self):
        todo = TODO()
        todo.execute = MagicMock()
        todo._deploy_git_server(production_ready=True, action="all")
        cmd = todo.execute.exec_command_live.call_args[0][0]
        self.assertIn("--production-ready", cmd)
        self.assertIn("--action all", cmd)


class TestProcessKillGitDaemon(unittest.TestCase):
    def test_calls_pkill(self):
        todo = TODO()
        todo.execute = MagicMock()
        todo.process_kill_git_daemon()
        cmd = todo.execute.exec_command_live.call_args[0][0]
        self.assertIn("pkill", cmd)
        self.assertIn("git daemon", cmd)


class TestProcessKillFromPort(unittest.TestCase):
    """Le port vient de config.conf, sous son nom actuel ou l'ancien."""

    def _port(self, contenu):
        dossier = tempfile.mkdtemp(prefix="el_kill_port_")
        self.addCleanup(shutil.rmtree, dossier, True)
        if contenu is not None:
            Path(dossier, "config.conf").write_text(contenu)
        retour = os.getcwd()
        os.chdir(dossier)
        self.addCleanup(os.chdir, retour)
        todo = TODO()
        todo.execute = MagicMock()
        todo.process_kill_from_port()
        return todo.execute.exec_command_live.call_args[0][0].split()[1]

    def test_http_port(self):
        self.assertEqual("8071", self._port("[options]\nhttp_port = 8071\n"))

    def test_l_ancien_nom_xmlrpc_port(self):
        self.assertEqual("7069", self._port("[options]\nxmlrpc_port = 7069\n"))

    def test_http_port_l_emporte(self):
        self.assertEqual(
            "8071",
            self._port("[options]\nxmlrpc_port = 7069\nhttp_port = 8071\n"),
        )

    def test_sans_port_le_defaut_d_odoo(self):
        self.assertEqual("8069", self._port("[options]\ndb_user = x\n"))
        self.assertEqual("8069", self._port(None))


class TestExecuteUnitTests(unittest.TestCase):
    """L'entrée passe par le lanceur unitaire, terminal hérité."""

    def _cmd(self, code=0):
        todo = TODO()
        processus = MagicMock(args=["lanceur"])
        processus.wait.return_value = code
        with (
            # L'attente passe par Popen : un Ctrl+C ne l'interrompt pas, le
            # lanceur démonte ce qu'il a créé avant de rendre la main.
            patch("script.todo.todo.subprocess.Popen", return_value=processus) as popen,
            patch("builtins.print") as mock_print,
        ):
            todo.execute_unit_tests()
        self.mock_print = mock_print
        return popen.call_args[0][0]

    def test_it_runs_the_whole_suite_through_the_runner_table(self):
        """Aucun fichier nommé : le lanceur balaie alors tout test/."""
        cmd = self._cmd()
        self.assertEqual(cmd, ["./script/test/run_unit_test.sh", "--tui"])

    def test_a_failure_is_reported(self):
        self._cmd(code=1)
        sortie = " ".join(str(c) for c in self.mock_print.call_args_list)
        self.assertIn("❌", sortie)


class TestTestMenuDispatch(unittest.TestCase):
    """Le câblage des entrées, pas leur contenu.

    Un `elif` qui pointe le mauvais motif lancerait une suite verte sans
    rien tester de ce que l'utilisateur a demandé — panne silencieuse que
    seul ce test attrape.
    """

    def _choose(self, entry):
        todo = TODO()
        with (
            patch.object(todo, "execute_unit_tests") as mock_run,
            patch.object(todo, "execute_test_module"),
            patch("click.prompt", side_effect=[entry, "0"]),
            patch("builtins.print"),
        ):
            todo.prompt_execute_test()
        return mock_run

    def test_entry_3_runs_everything(self):
        self.assertEqual(self._choose("3").call_args[0], ())

    def test_entry_4_opens_the_long_tests(self):
        todo = TODO()
        with (
            patch.object(todo, "prompt_execute_longtest") as longs,
            patch.object(todo, "execute_unit_tests") as unitaires,
            patch("click.prompt", side_effect=["4", "0"]),
            patch("builtins.print"),
        ):
            todo.prompt_execute_test()
        longs.assert_called_once_with()
        unitaires.assert_not_called()

    def test_test_a_module_opens_the_form_of_test_module_py(self):
        """Les entrées 1 et 2 lancent script/test/test_module.py au
        terminal, par le venv qui porte Textual ; la 2 coche la couverture."""
        for entree, attendu in (("1", []), ("2", ["--coverage"])):
            todo = TODO()
            with (
                patch("script.todo.todo.todo_journal.lancer_au_terminal") as lancer,
                patch("click.prompt", side_effect=[entree, "0"]),
                patch("builtins.print"),
            ):
                todo.prompt_execute_test()
            cmd = lancer.call_args.args[0]
            self.assertEqual(
                cmd,
                [
                    os.path.join(".venv.erplibre", "bin", "python"),
                    os.path.join("script", "test", "test_module.py"),
                    *attendu,
                ],
            )
            self.assertTrue(lancer.call_args.kwargs["jusqu_au_bout"])


class TestKdbxGetExtraCommandUser(unittest.TestCase):
    """La fonction rend (fragments, variables d'environnement).

    Le mot de passe ne doit JAMAIS revenir dans les fragments : ils
    deviennent une ligne de commande, que tout utilisateur de la machine
    peut lire dans /proc/<pid>/cmdline. Seul le NOM d'une variable y a sa
    place, et c'est ce que le dernier test verrouille.
    """

    def test_empty_kdbx_key(self):
        todo = TODO()
        result = todo.kdbx_manager.get_extra_command_user("")
        self.assertEqual(result, ("", {}))

    def test_none_kdbx_key(self):
        todo = TODO()
        result = todo.kdbx_manager.get_extra_command_user(None)
        self.assertEqual(result, ("", {}))

    def test_kdbx_not_available(self):
        todo = TODO()
        todo.kdbx_manager.get_kdbx = MagicMock(return_value=None)
        result = todo.kdbx_manager.get_extra_command_user("some_key")
        self.assertEqual(result, ("", {}))

    def test_password_never_reaches_the_command_line(self):
        todo = TODO()
        entry = MagicMock(username="odoo", password="s3cr3t")
        kp = MagicMock()
        kp.find_entries_by_title = MagicMock(return_value=entry)
        todo.kdbx_manager.get_kdbx = MagicMock(return_value=kp)
        fragment, env = todo.kdbx_manager.get_extra_command_user("une_cle")
        self.assertNotIn("s3cr3t", fragment)
        self.assertIn("--default_password_auth_env EL_WEB_LOGIN_PWD_0", fragment)
        self.assertEqual(env, {"EL_WEB_LOGIN_PWD_0": "s3cr3t"})


class TestSetupClaudeCommit(unittest.TestCase):
    """Le déploiement d'une commande `/…` dans ~/.claude/commands.

    La méthode a été généralisée depuis : elle prend le nom de la commande
    et son gabarit, et quand la cible existe elle DEMANDE confirmation au
    lieu de passer son tour. Le test ne détournait pas `input` — il aurait
    bloqué si l'appel n'avait pas échoué avant.
    """

    def test_existing_file_and_refusal_writes_nothing(self):
        todo = TODO()
        with (
            patch("os.path.exists", return_value=True),
            patch("builtins.input", return_value="n"),
            patch("builtins.open") as mock_open,
            patch("os.makedirs") as mock_makedirs,
            patch("builtins.print"),
        ):
            todo._setup_claude_command("commit", "template_claude_commands_commit.md")
        # Un refus doit sortir AVANT toute écriture : ni lecture du gabarit,
        # ni création du dossier. Sans ces deux assertions, le test passait
        # aussi bien si la méthode écrasait le fichier.
        mock_open.assert_not_called()
        mock_makedirs.assert_not_called()

    def test_existing_file_and_acceptance_writes(self):
        """Le pendant : sans lui, la méthode pourrait ne JAMAIS écrire et
        le test ci-dessus resterait vert."""
        todo = TODO()
        with (
            patch("os.path.exists", return_value=True),
            patch("builtins.input", return_value="y"),
            patch("builtins.open", mock_open(read_data="gabarit")),
            patch("os.makedirs") as mock_makedirs,
            patch("builtins.print"),
        ):
            todo._setup_claude_command("commit", "template_claude_commands_commit.md")
        mock_makedirs.assert_called_once()


class TestDeployerCommandeClaude(unittest.TestCase):
    """Le déploiement que la résolution du Healthcheck délègue au TODO,
    dans un HOME jetable : jamais le vrai ~/.claude."""

    GABARIT = "template_claude_commands_commit.md"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.dest = os.path.join(tmp.name, ".claude", "commands", "commit.md")

    def test_a_missing_commit_asks_for_the_identity(self):
        todo = TODO()
        with (
            patch(
                "builtins.input",
                side_effect=["Nom Essai", "essai@exemple.invalid"],
            ),
            patch("builtins.print"),
        ):
            self.assertTrue(todo.deployer_commande_claude("commit", self.GABARIT))
        with open(self.dest) as fh:
            texte = fh.read()
        self.assertIn('user.name="Nom Essai"', texte)
        self.assertIn('user.email="essai@exemple.invalid"', texte)

    def test_an_existing_copy_keeps_its_identity_without_a_question(self):
        os.makedirs(os.path.dirname(self.dest))
        with open(self.dest, "w") as fh:
            fh.write(
                '-c user.name="Nom Essai" -c user.email="essai@exemple.invalid"\nancien\n'
            )
        todo = TODO()
        with (
            patch("builtins.input", side_effect=AssertionError("question")),
            patch("builtins.print"),
        ):
            self.assertTrue(todo.deployer_commande_claude("commit", self.GABARIT))
        with open(self.dest) as fh:
            texte = fh.read()
        self.assertNotIn("ancien", texte)
        self.assertIn('user.email="essai@exemple.invalid"', texte)


class TestClaudeCommandTemplates(unittest.TestCase):
    """Chaque commande proposée par le menu doit avoir son gabarit.

    Un nom de gabarit fautif ne se voit qu'à l'exécution, au moment où le
    déploiement échoue devant l'utilisateur : rien ne relie le littéral passé
    à `_setup_claude_command` au fichier de `conf/`.
    """

    @staticmethod
    def _deployed_templates():
        """Les gabarits nommés dans les appels à `_setup_claude_command`."""
        import ast

        source = Path("script/todo/todo.py").read_text(encoding="utf-8")
        found = []
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call):
                continue
            attr = getattr(node.func, "attr", None)
            if attr != "_setup_claude_command":
                continue
            # (nom_de_commande, nom_de_gabarit) : les deux sont des littéraux,
            # sans quoi le test ne peut rien affirmer.
            args = [
                a.value
                for a in node.args
                if isinstance(a, ast.Constant) and isinstance(a.value, str)
            ]
            if len(args) >= 2:
                found.append(args[1])
        return found

    def test_every_menu_template_exists(self):
        templates = self._deployed_templates()
        self.assertGreaterEqual(len(templates), 4, templates)
        for name in templates:
            with self.subTest(template=name):
                self.assertTrue(
                    os.path.isfile(os.path.join("conf", name)),
                    f"conf/{name} est nommé par le menu et n'existe pas",
                )

    def test_every_template_declares_its_own_name(self):
        """Le `name:` du frontmatter donne le nom de la commande `/…` ; un
        gabarit qui en déclare un autre déploie un fichier dont le contenu
        parle d'une commande différente."""
        source = Path("script/todo/todo.py").read_text(encoding="utf-8")
        import ast

        pairs = []
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call):
                continue
            if getattr(node.func, "attr", None) != "_setup_claude_command":
                continue
            args = [
                a.value
                for a in node.args
                if isinstance(a, ast.Constant) and isinstance(a.value, str)
            ]
            if len(args) >= 2:
                pairs.append((args[0], args[1]))
        self.assertTrue(pairs)
        for command, template in pairs:
            with self.subTest(command=command):
                text = Path("conf", template).read_text(encoding="utf-8")
                self.assertIn(f"name: {command}\n", text)


class TestListeCommandesClaude(unittest.TestCase):
    """La liste des commandes `/…` compare chaque gabarit à sa copie.

    Elle montre les commandes non installées, les copies périmées avec leur
    compte de lignes, et celles qui ne viennent pas d'ERPLibre ; elle propose
    le diff puis le redéploiement, qui garde l'identité git de la copie.
    """

    IDENTITE = 'user.name="Nom Inventé" -c user.email="nom@exemple.invalid"'

    @staticmethod
    def _identite_du_gabarit(gabarit):
        """L'identité d'exemple, LUE dans le gabarit.

        Ce que ces épreuves tiennent est le redéploiement qui garde
        l'identité de la copie, pas l'adresse que le gabarit donne en
        exemple. Recopiée ici, cette adresse les ferait rougir le jour où
        le gabarit en change — un garde rouge sur une amélioration.
        """
        trouve = re.search(
            r'user\.name="[^"]*" -c user\.email="[^"]*"', gabarit
        )
        assert trouve, "le gabarit ne montre plus d'identité git"
        return trouve.group(0)

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dossier = self._tmp.name
        self.todo = TODO()
        self.todo._CLAUDE_COMMANDS_DIR = self.dossier
        gabarit = Path("conf", TODO._CLAUDE_COMMAND_TEMPLATES["commit"]).read_text(
            encoding="utf-8"
        )
        self.gabarit_commit = gabarit
        personnalise = gabarit.replace(
            self._identite_du_gabarit(gabarit), self.IDENTITE
        )
        # /commit à jour hors identité ; /todo_plan_max périmée d'une ligne ;
        # /perso hors ERPLibre ; les autres absentes.
        self._ecrire("commit", personnalise)
        plan = Path("conf", TODO._CLAUDE_COMMAND_TEMPLATES["todo_plan_max"]).read_text(
            encoding="utf-8"
        )
        self._ecrire("todo_plan_max", plan + "ligne ajoutée à la main\n")
        self._ecrire("perso", "une commande à soi\n")

    def tearDown(self):
        self._tmp.cleanup()

    def _ecrire(self, nom, texte):
        Path(self.dossier, f"{nom}.md").write_text(texte, encoding="utf-8")

    def _lister(self, *reponses):
        sortie = io.StringIO()
        with (
            patch("builtins.input", side_effect=list(reponses)),
            patch("sys.stdout", sortie),
        ):
            self.todo._list_claude_commands()
        return sortie.getvalue()

    def _ligne(self, sortie, nom):
        return next(x for x in sortie.splitlines() if f"/{nom} " in x)

    def test_etat_de_chaque_commande(self):
        sortie = self._lister("n", "n")
        self.assertIn(todo_i18n.t("up to date"), self._ligne(sortie, "commit"))
        self.assertIn("(+0 -1)", self._ligne(sortie, "todo_plan_max"))
        self.assertIn(
            todo_i18n.t("command not installed"),
            self._ligne(sortie, "git_prepare_merge"),
        )
        self.assertIn(todo_i18n.t("not from ERPLibre"), self._ligne(sortie, "perso"))

    def test_le_diff_montre_ce_que_le_redeploiement_retire(self):
        sortie = self._lister("o", "n")
        self.assertIn("-ligne ajoutée à la main", sortie)

    def test_un_refus_n_ecrit_rien(self):
        avant = Path(self.dossier, "todo_plan_max.md").read_text()
        self._lister("n", "n")
        apres = Path(self.dossier, "todo_plan_max.md").read_text()
        self.assertEqual(avant, apres)

    def test_le_redeploiement_remet_le_gabarit(self):
        self._lister("n", "o")
        attendu = Path(
            "conf", TODO._CLAUDE_COMMAND_TEMPLATES["todo_plan_max"]
        ).read_text(encoding="utf-8")
        self.assertEqual(attendu, Path(self.dossier, "todo_plan_max.md").read_text())

    def test_le_redeploiement_garde_l_identite_git(self):
        self._ecrire(
            "commit",
            self.gabarit_commit.replace(
                self._identite_du_gabarit(self.gabarit_commit), self.IDENTITE
            )
            + "vieille ligne\n",
        )
        self._lister("n", "o")
        texte = Path(self.dossier, "commit.md").read_text(encoding="utf-8")
        self.assertIn(self.IDENTITE, texte)
        self.assertNotIn("vieille ligne", texte)
        self.assertNotIn("Your Name", texte)

    def test_tout_a_jour_ne_pose_aucune_question(self):
        for nom in ("todo_plan_max", "perso"):
            os.remove(Path(self.dossier, f"{nom}.md"))
        with patch("builtins.input") as question:
            with patch("sys.stdout", io.StringIO()):
                self.todo._list_claude_commands()
        question.assert_not_called()

    def test_la_table_couvre_les_gabarits_du_menu(self):
        """Une commande ajoutée au menu sans entrée dans la table resterait
        invisible à la liste et à l'écran de contexte."""
        nommes = set(TestClaudeCommandTemplates._deployed_templates())
        self.assertEqual(nommes, set(TODO._CLAUDE_COMMAND_TEMPLATES.values()))


class TestClaudePlugins(unittest.TestCase):
    """Le menu des plugins Claude Code.

    Ce qui est vérifié ici ne se voit pas à la lecture : la frontière de mot
    qui distingue deux noms dont l'un contient l'autre, le refus qui n'installe
    rien, et l'absence de l'exécutable, qui doit se dire au lieu de passer pour
    un échec de la commande.
    """

    def test_absent_binary_reports_without_executing(self):
        todo = TODO()
        todo.execute = MagicMock()
        with (
            patch("script.todo.todo.shutil.which", return_value=None),
            patch("builtins.print"),
        ):
            self.assertEqual(todo._claude_plugin_exec("list"), 1)
            self.assertEqual(todo._claude_plugin_exec("list", capture=True), (1, []))
        # La forme du retour suit l'appelant : un appelant qui déballe un
        # couple ne doit pas recevoir un entier nu.
        todo.execute.exec_command_live.assert_not_called()

    def test_installed_name_matches_on_word_boundary(self):
        todo = TODO()
        # Chaque cas négatif CONTIENT le nom cherché comme sous-chaîne : une
        # recherche naïve les déclarerait tous posés.
        cases = [
            (["code-review-toolkit@market  v1.0"], "code-review", False),
            (["my-superpowers@market  v1.0"], "superpowers", False),
            (["superpowers2@market  v1.0"], "superpowers", False),
            (["code-review@market  v1.0"], "code-review", True),
            (["No plugins installed."], "superpowers", False),
            (["superpowers@market (enabled)"], "superpowers", True),
        ]
        for lines, name, expected in cases:
            with self.subTest(name=name, lines=lines):
                with patch.object(todo, "_claude_plugin_exec", return_value=(0, lines)):
                    self.assertIs(todo._claude_plugin_is_installed(name), expected)

    def test_unreadable_list_reports_not_installed(self):
        """Un code de sortie non nul ne vaut pas « absent » par hasard : la
        réinstallation qui suit est idempotente, l'inverse effacerait."""
        todo = TODO()
        with patch.object(todo, "_claude_plugin_exec", return_value=(2, ["boom"])):
            self.assertFalse(todo._claude_plugin_is_installed("superpowers"))

    def test_refusing_the_preferred_list_installs_nothing(self):
        todo = TODO()
        with (
            patch("builtins.input", return_value="n"),
            patch.object(todo, "_claude_plugin_exec") as mock_exec,
            patch("builtins.print"),
        ):
            todo._claude_install_preferred_plugins()
        mock_exec.assert_not_called()

    def test_accepting_installs_only_what_is_missing(self):
        todo = TODO()
        with (
            patch("builtins.input", return_value="y"),
            patch.object(todo, "_claude_plugin_exec") as mock_exec,
            patch.object(
                todo,
                "_claude_plugin_is_installed",
                side_effect=lambda name: name == "pyright-lsp",
            ),
            patch("builtins.print"),
        ):
            todo._claude_install_preferred_plugins()
        called = [call.args[0] for call in mock_exec.call_args_list]
        # « -y » est obligatoire : la sortie de TODO est un tuyau, et la CLI
        # refuse sans lui toute installation qui exécute une commande.
        self.assertEqual(
            called,
            [
                "install superpowers -y",
                "install claude-security -y",
                "install skill-creator -y",
            ],
        )

    def test_catalog_skips_an_unreadable_manifest(self):
        todo = TODO()
        with tempfile.TemporaryDirectory() as tmp:
            for name, body in (
                ("good", '{"plugins":[{"name":"a","description":"d"}]}'),
                ("broken", "{not json"),
            ):
                folder = os.path.join(tmp, name, ".claude-plugin")
                os.makedirs(folder)
                with open(os.path.join(folder, "marketplace.json"), "w") as handle:
                    handle.write(body)
            with patch.object(TODO, "_CLAUDE_MARKETPLACES_DIR", tmp):
                catalog = todo._claude_marketplace_catalog()
        self.assertEqual(catalog, [("a", "good", "d")])

    def test_catalog_is_empty_without_any_marketplace(self):
        todo = TODO()
        with patch.object(
            TODO, "_CLAUDE_MARKETPLACES_DIR", "/nonexistent-marketplaces"
        ):
            self.assertEqual(todo._claude_marketplace_catalog(), [])

    def test_search_matches_name_and_description(self):
        todo = TODO()
        catalog = [
            ("pyright-lsp", "official", "Python language server"),
            ("mongodb", "official", "Document database"),
        ]
        with (
            patch.object(todo, "_claude_marketplace_catalog", return_value=catalog),
            patch("builtins.input", return_value="python"),
            patch("builtins.print") as mock_print,
        ):
            todo._claude_plugin_search()
        printed = " ".join(str(call.args[0]) for call in mock_print.call_args_list)
        self.assertIn("pyright-lsp", printed)
        self.assertNotIn("mongodb", printed)


class TestSelectDatabase(unittest.TestCase):
    @patch("script.todo.database_manager.click")
    def test_select_database_returns_name(self, mock_click):
        todo = TODO()
        todo.db_manager._execute = MagicMock()
        todo.db_manager._execute.exec_command_live.return_value = (
            0,
            ["db_test", "db_prod"],
        )
        mock_click.prompt.return_value = "1"
        result = todo.db_manager.select_database()
        self.assertEqual(result, "db_test")

    @patch("script.todo.database_manager.click")
    def test_select_database_returns_false_on_zero(self, mock_click):
        todo = TODO()
        todo.db_manager._execute = MagicMock()
        todo.db_manager._execute.exec_command_live.return_value = (
            0,
            ["db_test"],
        )
        mock_click.prompt.return_value = "0"
        result = todo.db_manager.select_database()
        self.assertFalse(result)


class TestDropSeveralDatabases(unittest.TestCase):
    """Effacer une ou plusieurs bases, choisies par leurs numéros séparés
    par des espaces, après une seule confirmation qui les nomme toutes."""

    BASES = ["alpha", "beta", "gamma"]
    REELLES = ()

    def manager(self, saisies, drops=None):
        """Un gestionnaire dont « db list » rend BASES, dont click.prompt
        répond `saisies` dans l'ordre, et dont chaque « db drop » rend le
        statut suivant de `drops` (0 par défaut)."""
        todo = TODO()
        manager = todo.db_manager
        statuts = iter(drops or [])

        def executer(commande, **_kwargs):
            if commande.endswith("db list"):
                return (0, list(self.BASES))
            return (next(statuts, 0), [])

        manager._execute = MagicMock()
        manager._execute.exec_command_live.side_effect = executer
        invite = patch(
            "script.todo.database_manager.click.prompt",
            side_effect=list(saisies),
        )
        self.invite = invite.start()
        self.addCleanup(invite.stop)
        # Des bases d'EXERCICE : le garde les laisse passer sans retape.
        # Ce qu'il exige d'une base réelle s'éprouve à part, plus bas.
        exercice = patch(
            "script.todo.database_manager.drill_guard.is_drill_database",
            side_effect=lambda nom: nom not in self.REELLES,
        )
        exercice.start()
        self.addCleanup(exercice.stop)
        return manager

    def drops(self, manager):
        return [
            appel[0][0]
            for appel in manager._execute.exec_command_live.call_args_list
            if " db drop " in appel[0][0]
        ]

    def test_plusieurs_numeros_separes_par_des_espaces(self):
        self.assertEqual(["alpha", "gamma"], self.manager(["1 3"]).select_databases())

    def test_l_ordre_tape_sans_doublon(self):
        self.assertEqual(["gamma", "alpha"], self.manager(["3 1 3"]).select_databases())

    def test_une_virgule_est_toleree(self):
        self.assertEqual(["alpha", "beta"], self.manager(["1,2"]).select_databases())

    def test_zero_renonce(self):
        self.assertEqual([], self.manager(["0"]).select_databases())

    def test_un_seul_numero_invalide_refuse_toute_la_saisie(self):
        # « 1 9 » n'efface pas « alpha » en silence : tout est redemandé.
        for fautive in ("1 9", "1 0", "deux", "  "):
            with self.subTest(fautive=fautive):
                sortie = io.StringIO()
                with patch("sys.stdout", sortie):
                    choix = self.manager([fautive, "2"]).select_databases()
                self.assertEqual(["beta"], choix)
                self.assertIn(todo_i18n.t("Invalid choice:"), sortie.getvalue())

    def test_la_consigne_est_affichee(self):
        manager = self.manager(["0"])
        manager.select_databases()
        invite = self.invite.call_args[0][0]
        self.assertIn(todo_i18n.t("Numbers separated by spaces, e.g. 1 3 4"), invite)

    def test_seules_les_bases_choisies_sont_effacees(self):
        manager = self.manager(["1 3"])
        with patch("builtins.input", return_value="oui"):
            manager._drop_selected_databases()
        self.assertEqual(
            [
                "./odoo_bin.sh db drop alpha",
                "./odoo_bin.sh db drop gamma",
            ],
            self.drops(manager),
        )

    def test_la_confirmation_nomme_chaque_base_avant_la_question(self):
        manager = self.manager(["1 3"])
        sortie = io.StringIO()
        with (
            patch("builtins.input", return_value="") as question,
            patch("sys.stdout", sortie),
        ):
            manager._drop_selected_databases()
        texte = sortie.getvalue()
        self.assertIn("- alpha", texte)
        self.assertIn("- gamma", texte)
        self.assertNotIn("- beta", texte)
        question.assert_called_once()
        # Le défaut est non : rien n'est effacé.
        self.assertEqual([], self.drops(manager))

    def test_une_base_reelle_exige_son_nom_retape(self):
        """Le « oui » se tape par réflexe : une base qui ne se prouve pas
        d'exercice ne part que si son nom est recopié, et les autres
        partent quand même."""
        self.REELLES = ("gamma",)
        for retape, attendu in (
            ("gamma", ["alpha", "gamma"]),
            ("oui", ["alpha"]),
        ):
            with self.subTest(retape=retape):
                manager = self.manager(["1 3"])
                with (
                    patch("builtins.input", side_effect=["oui", retape]),
                    patch("sys.stdout", io.StringIO()),
                ):
                    manager._drop_selected_databases()
                self.assertEqual(
                    [f"./odoo_bin.sh db drop {nom}" for nom in attendu],
                    self.drops(manager),
                )

    def test_une_seule_base_garde_le_message_au_singulier(self):
        manager = self.manager(["2"])
        sortie = io.StringIO()
        with (
            patch("builtins.input", return_value="non"),
            patch("sys.stdout", sortie),
        ):
            manager._drop_selected_databases()
        self.assertIn("beta", sortie.getvalue())
        self.assertNotIn("- beta", sortie.getvalue())

    def test_un_echec_n_arrete_pas_les_suivantes(self):
        manager = self.manager(["1 2 3"], drops=[0, 1, 0])
        sortie = io.StringIO()
        with (
            patch("builtins.input", return_value="yes"),
            patch("sys.stdout", sortie),
        ):
            manager._drop_selected_databases()
        self.assertEqual(3, len(self.drops(manager)))
        texte = sortie.getvalue()
        self.assertIn(f"{todo_i18n.t('Erased:')} alpha, gamma", texte)
        self.assertIn(f"{todo_i18n.t('Not erased:')} beta", texte)

    def test_le_menu_mene_a_la_selection_multiple(self):
        manager = self.manager(["2", "0"])
        with patch("builtins.input", return_value=""):
            manager.drop_database()
        # « 2 » ouvre la sélection, « 0 » y renonce : aucun effacement.
        self.assertEqual([], self.drops(manager))
        invites = [appel[0][0] for appel in self.invite.call_args_list]
        self.assertIn(todo_i18n.t("Erase one or more databases"), invites[0])
        # La seconde invite est bien la liste à numéros multiples, et le
        # chemin « tout effacer » n'a jamais été pris.
        self.assertEqual(2, len(invites), invites)
        self.assertIn(
            todo_i18n.t("Numbers separated by spaces, e.g. 1 3 4"), invites[1]
        )
        commandes = [
            appel[0][0] for appel in manager._execute.exec_command_live.call_args_list
        ]
        self.assertNotIn("make db_drop_all", commandes)


class TestPromptExecuteInstance(unittest.TestCase):
    """Le menu Run : [1] Choose your database, puis les instances de la
    configuration, numérotées à partir de 2. Le mobile est absent : le
    dossier courant du test n'a pas mobile/erplibre_home_mobile."""

    INSTANCES = [
        {"prompt_description": "alpha", "makefile_cmd": "a", "database": "a"},
        {"prompt_description": "beta", "makefile_cmd": "b", "database": "b"},
    ]

    def lancer(self, reponses, instances=None):
        todo = TODO()
        todo.config_file = MagicMock()
        todo.config_file.get_config.return_value = list(
            self.INSTANCES if instances is None else instances
        )
        todo.execute_from_configuration = MagicMock()
        with (
            patch("script.todo.todo.os.path.exists", return_value=False),
            patch("click.prompt", side_effect=list(reponses) + ["0"]),
            patch("click.confirm", return_value=True) as confirm,
            patch("sys.stdout", io.StringIO()) as sortie,
        ):
            todo.prompt_execute_instance()
        return todo.execute_from_configuration, confirm, sortie.getvalue()

    def test_every_configured_instance_asks_and_opens_its_database(self):
        # Chaque instance, la dernière comprise, pose la question et ouvre sa base.
        for numero, instance in (("2", self.INSTANCES[0]), ("3", self.INSTANCES[1])):
            with self.subTest(numero=numero):
                executer, confirm, _ = self.lancer([numero])
                confirm.assert_called_once()
                executer.assert_called_once_with(
                    instance, exec_run_db=True, ignore_makefile=False
                )

    def test_choose_your_database_runs_its_callback_only(self):
        executer, confirm, _ = self.lancer(["1"])
        confirm.assert_not_called()
        self.assertEqual(1, executer.call_count)
        (entree,), kwargs = executer.call_args
        self.assertEqual({}, kwargs)
        self.assertIn("callback", entree)

    def test_a_number_out_of_range_runs_nothing(self):
        for numero in ("4", "-1", "x"):
            with self.subTest(numero=numero):
                executer, _, sortie = self.lancer([numero])
                executer.assert_not_called()
                self.assertIn(todo_i18n.t("Command not found !"), sortie)

    def test_a_section_title_does_not_shift_the_numbers(self):
        instances = [{"section": "Titre"}] + self.INSTANCES
        executer, _, _ = self.lancer(["3"], instances)
        executer.assert_called_once_with(
            self.INSTANCES[1], exec_run_db=True, ignore_makefile=False
        )

    def test_the_configuration_list_is_not_modified(self):
        instances = list(self.INSTANCES)
        todo = TODO()
        todo.config_file = MagicMock()
        todo.config_file.get_config.return_value = instances
        todo.execute_from_configuration = MagicMock()
        with (
            patch("click.prompt", return_value="0"),
            patch("sys.stdout", io.StringIO()),
        ):
            todo.prompt_execute_instance()
        self.assertEqual(self.INSTANCES, instances)


class TestRestoreFromDatabase(unittest.TestCase):
    """Réponses, dans l'ordre : source, fichier, nom, cache, neutraliser,
    puis la mise à jour — avant ET après la neutralisation, ou une seule
    sans. Le dossier courant est un dépôt jetable dont image_db/ porte
    « backup.zip ».

    La garde de destruction lit la liste des bases (« db list ») avant la
    première commande : cette lecture ne détruit rien, elle est donc
    simulée vide et écartée des commandes comptées."""

    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="el_restore_")
        self.addCleanup(shutil.rmtree, self.dossier, True)
        os.makedirs(os.path.join(self.dossier, "image_db"))
        open(os.path.join(self.dossier, "image_db", "backup.zip"), "w").close()
        cwd = patch("script.todo.database_manager.os.getcwd", return_value=self.dossier)
        cwd.start()
        self.addCleanup(cwd.stop)
        # Une version qui neutralise, quelle que soit celle du checkout.
        self.neutralisable = patch(
            "script.database.db_duplicate.supporte_neutralisation",
            return_value=True,
        )
        self.neutralisable.start()
        self.addCleanup(self.neutralisable.stop)

    def restaurer(self, reponses, statuts=None):
        todo = TODO()
        todo.db_manager._execute = MagicMock()
        if statuts is None:
            todo.db_manager._execute.exec_command_live.return_value = (0, [])
        else:
            todo.db_manager._execute.exec_command_live.side_effect = [
                (0, [])
            ] + [(statut, []) for statut in statuts]
        with patch("builtins.input", side_effect=reponses):
            todo.db_manager.restore_from_database()
        return [
            appel[0][0]
            for appel in (
                todo.db_manager._execute.exec_command_live.call_args_list
            )
            if "db list" not in appel[0][0]
        ]

    def test_restore_by_filename(self):
        # source « 1 », nom par défaut, cache non, pas de neutralisation,
        # pas de mise à jour
        cmds = self.restaurer(["1", "backup", "", "", "n", ""])
        self.assertEqual(1, len(cmds), cmds)
        self.assertIn("db_restore.py", cmds[0])
        self.assertNotIn("--neutralize", cmds[0])

    def test_restore_with_neutralize(self):
        cmds = self.restaurer(["1", "backup", "mydb", "", "y", "", ""])
        self.assertIn("--neutralize", cmds[0])
        self.assertIn("mydb_neutralize", cmds[0])
        self.assertIn("update_prod_to_dev.sh mydb_neutralize", cmds[1])
        self.assertEqual(2, len(cmds), cmds)

    def test_neutralize_is_the_default(self):
        cmds = self.restaurer(["1", "backup", "mydb", "", "", "", ""])
        self.assertIn("--neutralize", cmds[0])

    def test_neutralize_flag_needs_odoo_16(self):
        # Avant Odoo 16, odoo_db_legacy.py refuse « --neutralize » :
        # update_prod_to_dev.sh neutralise seul, sur la base suffixée.
        self.neutralisable.stop()
        with patch(
            "script.database.db_duplicate.supporte_neutralisation",
            return_value=False,
        ):
            cmds = self.restaurer(["1", "backup", "mydb", "", "", "", ""])
        self.neutralisable.start()
        self.assertEqual(2, len(cmds), cmds)
        self.assertNotIn("--neutralize", cmds[0])
        self.assertIn("-d mydb_neutralize ", cmds[0])
        self.assertIn("update_prod_to_dev.sh mydb_neutralize", cmds[1])

    def test_non_in_french_refuses_neutralization(self):
        # Comparer à « n » seul faisait de « non » un oui.
        cmds = self.restaurer(["1", "backup", "mydb", "", "non", ""])
        self.assertNotIn("--neutralize", cmds[0])
        self.assertNotIn("_neutralize", cmds[0])

    def test_cache_is_off_by_default(self):
        cmds = self.restaurer(["1", "backup", "mydb", "", "n", ""])
        self.assertIn("--ignore_cache", cmds[0])

    def questions_posees(self, reponses):
        questions = []
        suite = iter(reponses)

        def repondre(question):
            questions.append(question)
            return next(suite)

        todo = TODO()
        todo.db_manager._execute = MagicMock()
        todo.db_manager._execute.exec_command_live.return_value = (0, [])
        with patch("builtins.input", side_effect=repondre):
            todo.db_manager.restore_from_database()
        return questions

    def test_every_yes_no_question_shows_its_default(self):
        # Avec et sans neutralisation : les quatre questions oui/non
        # possibles, chacune avec son défaut en toutes lettres.
        for reponses, attendu in (
            (["1", "backup", "mydb", "", "", "", ""], 4),
            (["1", "backup", "mydb", "", "n", ""], 3),
        ):
            with self.subTest(reponses=reponses):
                oui_non = [
                    q
                    for q in self.questions_posees(reponses)
                    if re.search(r"\((o|O|y|Y)/(n|N)", q)
                ]
                self.assertEqual(attendu, len(oui_non), oui_non)
                for question in oui_non:
                    self.assertRegex(
                        question, r"(défaut : [ON]|default: [YN])", question
                    )

    def test_the_whole_flow_speaks_one_language(self):
        # Tout ce que la restauration montre — menu de la source, questions,
        # messages — passe par t() : rien ne reste dans l'autre langue.
        reponses = ["1", "absent", "backup", "mydb", "", "", "", ""]
        for langue, etranger in (
            ("fr", ("By file", "Browse", "Select", "Database name", "Update")),
            ("en", ("Par nom", "Parcourir", "Sélection", "Nom de la base")),
        ):
            with self.subTest(langue=langue):
                sortie = io.StringIO()
                with (
                    patch.object(todo_i18n, "_current_lang", langue),
                    patch("sys.stdout", sortie),
                ):
                    questions = self.questions_posees(reponses)
                texte = sortie.getvalue() + "\n".join(questions)
                for mot in etranger:
                    self.assertNotIn(mot, texte, texte)

    def test_the_defaults_shown_are_the_defaults_applied(self):
        # Tout à Entrée : pas de cache, neutralisation, aucune mise à jour.
        cmds = self.restaurer(["1", "backup", "mydb", "", "", "", ""])
        self.assertEqual(2, len(cmds), cmds)
        self.assertIn("--ignore_cache", cmds[0])
        self.assertIn("--neutralize", cmds[0])
        self.assertIn("update_prod_to_dev.sh", cmds[1])

    def test_cache_on_request_drops_ignore_cache(self):
        for oui in ("y", "o", "oui"):
            with self.subTest(oui=oui):
                cmds = self.restaurer(["1", "backup", "mydb", oui, "n", ""])
                self.assertNotIn("--ignore_cache", cmds[0])

    def test_update_before_and_after_neutralizing(self):
        cmds = self.restaurer(["1", "backup", "mydb", "", "y", "o", "o"])
        self.assertEqual(4, len(cmds), cmds)
        self.assertIn("db_restore.py", cmds[0])
        self.assertIn("update_addons_all.sh mydb_neutralize", cmds[1])
        self.assertIn("update_prod_to_dev.sh mydb_neutralize", cmds[2])
        self.assertIn("update_addons_all.sh mydb_neutralize", cmds[3])

    def test_update_only_before(self):
        cmds = self.restaurer(["1", "backup", "mydb", "", "y", "o", ""])
        self.assertEqual(3, len(cmds), cmds)
        self.assertIn("update_addons_all.sh", cmds[1])
        self.assertIn("update_prod_to_dev.sh", cmds[2])

    def test_update_without_neutralizing(self):
        cmds = self.restaurer(["1", "backup", "mydb", "", "n", "y"])
        self.assertEqual(2, len(cmds), cmds)
        self.assertIn("update_addons_all.sh mydb", cmds[1])
        self.assertNotIn("_neutralize", cmds[1])

    def test_every_question_comes_before_the_first_command(self):
        # Une question posée APRÈS la restauration lèverait StopIteration
        # ici : le side_effect est épuisé, et rien ne l'attend.
        todo = TODO()
        ordre = []
        todo.db_manager._execute = MagicMock()
        todo.db_manager._execute.exec_command_live.side_effect = (
            lambda commande, **k: ordre.append(
                "lecture" if "db list" in commande else "cmd"
            )
            or (0, [])
        )

        reponses = iter(["1", "backup", "mydb", "", "y", "o", "o"])

        def repondre(_question):
            ordre.append("question")
            return next(reponses)

        with patch("builtins.input", side_effect=repondre):
            todo.db_manager.restore_from_database()
        self.assertEqual(["question"] * 7 + ["lecture"] + ["cmd"] * 4, ordre)

    def test_a_failed_step_stops_the_chain(self):
        cmds = self.restaurer(
            ["1", "backup", "mydb", "", "y", "o", "o"], statuts=[0, 1, 0, 0]
        )
        self.assertEqual(2, len(cmds), cmds)
        self.assertIn("update_addons_all.sh", cmds[1])

    def test_a_failed_restore_runs_nothing_else(self):
        cmds = self.restaurer(["1", "backup", "mydb", "", "y", "", ""], statuts=[1])
        self.assertEqual(1, len(cmds), cmds)

    def test_a_name_without_zip_finds_the_archive(self):
        cmds = self.restaurer(["1", "backup", "", "", "n", ""])
        self.assertIn("--image backup.zip", cmds[0])
        self.assertIn("-d backup ", cmds[0])

    def test_a_missing_file_is_asked_again(self):
        cmds = self.restaurer(["1", "absent", "backup.zip", "", "", "n", ""])
        self.assertEqual(1, len(cmds), cmds)
        self.assertIn("--image backup.zip", cmds[0])

    def test_an_empty_name_restores_nothing(self):
        cmds = self.restaurer(["1", ""])
        self.assertEqual([], cmds)

    def sauvegarde_hors_checkout(self, nom="base client.zip"):
        dehors = tempfile.mkdtemp(prefix="el_dehors_")
        self.addCleanup(shutil.rmtree, dehors, True)
        chemin = os.path.join(dehors, nom)
        open(chemin, "w").close()
        return chemin

    def test_restore_by_path_outside_image_db(self):
        # source « 2 », chemin, nom par défaut, (pas de question de cache),
        # pas de neutralisation, pas de mise à jour
        chemin = self.sauvegarde_hors_checkout()
        cmds = self.restaurer(["2", chemin, "", "n", ""])
        self.assertEqual(1, len(cmds), cmds)
        self.assertIn(f"--image '{chemin}'", cmds[0])
        self.assertIn("-d base_client ", cmds[0])
        self.assertIn("--ignore_cache", cmds[0])

    def test_a_path_is_never_asked_about_the_cache(self):
        chemin = self.sauvegarde_hors_checkout("client.zip")
        questions = self.questions_posees(["2", chemin, "mydb", "", "", ""])
        cache = todo_i18n.t(
            "Keep a _cache_ copy, not neutralized, to speed up the"
            " next restore of this image (y/N, default: N)? "
        )
        self.assertFalse(any(cache in q for q in questions), questions)
        self.assertEqual(6, len(questions), questions)

    def test_a_relative_or_missing_path_is_resolved_or_asked_again(self):
        chemin = self.sauvegarde_hors_checkout("client.zip")
        relatif = os.path.relpath(chemin)
        cmds = self.restaurer(["2", "/absent/client.zip", relatif, "", "n", ""])
        self.assertEqual(1, len(cmds), cmds)
        self.assertIn(f"--image {chemin}", cmds[0])

    def test_an_empty_path_restores_nothing(self):
        self.assertEqual([], self.restaurer(["2", ""]))

    def test_the_browser_gives_a_name_in_image_db_and_a_path_elsewhere(self):
        image_db = os.path.join(self.dossier, "image_db")
        dehors = self.sauvegarde_hors_checkout("client.zip")
        with patch("sys.stdout", io.StringIO()):
            self.assertEqual(
                "backup.zip",
                DatabaseManager._image_ou_chemin(
                    os.path.join(image_db, "backup.zip"), image_db
                ),
            )
            self.assertEqual(dehors, DatabaseManager._image_ou_chemin(dehors, image_db))
            self.assertEqual("", DatabaseManager._image_ou_chemin("", image_db))

    def test_leaving_the_browser_restores_nothing(self):
        todo = TODO()
        todo.db_manager._execute = MagicMock()
        with (
            patch.object(todo.db_manager, "open_file_image_db", return_value=""),
            patch("builtins.input", side_effect=[""]),
        ):
            todo.db_manager.restore_from_database()
        todo.db_manager._execute.exec_command_live.assert_not_called()


class TestMonitoringRestore(unittest.TestCase):
    """Réponses : nom de la base, puis neutraliser (défaut oui)."""

    def restaurer(self, reponses, neutralisable):
        todo = TODO()
        todo.execute = MagicMock()
        todo.execute.exec_command_live.return_value = (0, [])
        with (
            patch.object(TODO, "_monitoring_image_name", return_value="backup"),
            # La porte avant d'écraser a ses épreuves : ouverte ici.
            patch.object(todo.db_manager, "_may_destroy", return_value=True),
            patch(
                "script.database.db_duplicate.supporte_neutralisation",
                return_value=neutralisable,
            ),
            patch("script.analyse.monitoring.neutralize_state"),
            patch(
                "script.analyse.monitoring.neutralize_report",
                return_value="",
            ),
            patch("builtins.input", side_effect=reponses),
            patch("sys.stdout", io.StringIO()),
        ):
            base = todo._monitoring_restore("backup.zip")
        cmds = [appel[0][0] for appel in todo.execute.exec_command_live.call_args_list]
        return base, cmds

    def test_neutralize_flag_from_odoo_16(self):
        base, cmds = self.restaurer(["mydb", ""], neutralisable=True)
        self.assertEqual("mydb_neutralize", base)
        self.assertIn("--neutralize", cmds[0])
        self.assertIn("update_prod_to_dev.sh mydb_neutralize", cmds[1])

    def test_neutralize_flag_needs_odoo_16(self):
        # Avant Odoo 16, odoo_db_legacy.py refuse « --neutralize » :
        # update_prod_to_dev.sh neutralise seul, sur la base suffixée.
        base, cmds = self.restaurer(["mydb", ""], neutralisable=False)
        self.assertEqual("mydb_neutralize", base)
        self.assertEqual(2, len(cmds), cmds)
        self.assertNotIn("--neutralize", cmds[0])
        self.assertIn("-d mydb_neutralize ", cmds[0])
        self.assertIn("update_prod_to_dev.sh mydb_neutralize", cmds[1])

    def test_refused_neutralization_runs_restore_only(self):
        base, cmds = self.restaurer(["mydb", "n"], neutralisable=True)
        self.assertEqual("mydb", base)
        self.assertEqual(1, len(cmds), cmds)
        self.assertNotIn("--neutralize", cmds[0])


class TestCreateBackupFromDatabase(unittest.TestCase):
    @patch("script.todo.database_manager.click")
    @patch("builtins.input")
    def test_creates_backup_command(self, mock_input, mock_click):
        todo = TODO()
        todo.db_manager._execute = MagicMock()
        todo.db_manager._execute.exec_command_live.return_value = (
            0,
            ["test_db"],
        )
        mock_click.prompt.return_value = "1"
        # backup name input
        mock_input.return_value = "backup.zip"
        todo.db_manager.create_backup_from_database()
        cmd = todo.db_manager._execute.exec_command_live.call_args_list[-1][0][0]
        self.assertIn(" dump ", cmd)
        self.assertIn("test_db", cmd)


class TestModuleLevelAbortExit(unittest.TestCase):
    """`click.exceptions.Abort` (raised by `click.prompt` on both Ctrl+C and
    Ctrl+D/EOF - see click's own `termui.prompt_func`) is NOT a
    `KeyboardInterrupt` subclass. Only the top-level menu's `click.prompt`
    call is wrapped locally, inside `run()` (todo.py around line 149) -
    every submenu (`prompt_assistant`, etc.) lets `Abort` propagate
    uncaught. These tests drive the real script end to end (not a mock of
    the dispatch chain) to prove the module-level guard around
    `todo.run()` (todo.py around line 7159) now catches it too.
    """

    def _run_todo(self, stdin_text):
        repo_root = Path(__file__).resolve().parent.parent
        python_bin = repo_root / ".venv.erplibre" / "bin" / "python3"
        env = os.environ.copy()
        with tempfile.TemporaryDirectory() as home_dir:
            env["HOME"] = home_dir
            return subprocess.run(
                [str(python_bin), "script/todo/todo.py"],
                cwd=repo_root,
                input=stdin_text,
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )

    def test_ctrl_d_in_a_submenu_exits_cleanly(self):
        # "3" enters the Assistant submenu; the immediate EOF that follows
        # raises Abort from a click.prompt() call that run() does not wrap.
        result = self._run_todo("3\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("click.exceptions.Abort", result.stderr)

    def test_ctrl_d_on_the_top_menu_still_exits_cleanly(self):
        # Regression guard: the pre-existing local handler in run() must
        # keep working once the module-level guard is added alongside it.
        result = self._run_todo("")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Traceback", result.stderr)


class TestOptionsDeLAnonymiseur(unittest.TestCase):
    """Le mode, les listes, et les deux options qui suivent.

    La garde de la liste blanche appartient à la question des MODÈLES :
    c'est le `elif` de son `if`. Une question insérée entre les deux la
    rattache à la dernière posée, si bien qu'elle refuse selon une
    réponse qui n'est pas la sienne et laisse passer une liste blanche
    vide — laquelle n'anonymise rien, en l'annonçant comme un succès.

    Les cinq chemins du mode sont couverts ici, plus le fichier de mots
    introuvable.
    """

    def setUp(self):
        from script.todo.todo import TODO

        self.todo = TODO.__new__(TODO)
        self.vrai_input = builtins.input
        self.addCleanup(setattr, builtins, "input", self.vrai_input)
        self.sortie = io.StringIO()
        vrai = sys.stdout
        sys.stdout = self.sortie
        self.addCleanup(setattr, sys, "stdout", vrai)

    def _repondre(self, mode, *reponses):
        import script.todo.todo as module

        suite = iter(reponses)
        builtins.input = lambda invite="": next(suite)
        vrai = module.click.prompt
        module.click.prompt = lambda *a, **k: mode
        self.addCleanup(setattr, module.click, "prompt", vrai)
        return self.todo._monitoring_anonymize_options()

    def test_une_liste_blanche_sans_modele_est_REFUSEE(self):
        """Elle ne ferait rien : le dire vaut mieux que la lancer."""
        self.assertIsNone(self._repondre("2", "", "n", "n", ""))

    def test_une_liste_blanche_avec_un_modele_passe(self):
        self.assertEqual(
            self._repondre("2", "res.partner", "n", "n", ""),
            ["--mode", "whitelist", "--models", "res.partner"],
        )

    def test_l_hybride_sans_modele_passe(self):
        """Ses défauts SONT sa liste : rien à nommer."""
        self.assertEqual(self._repondre("1", "", "n", "n", ""), ["--mode", "hybrid"])

    def test_les_deux_options_suivent_le_mode(self):
        self.assertEqual(
            self._repondre("1", "", "o", "o", ""),
            ["--mode", "hybrid", "--include-logins", "--keep-digits"],
        )

    def test_la_liste_noire_exclut(self):
        self.assertEqual(
            self._repondre("3", "res.users", "n", "n", ""),
            ["--mode", "blacklist", "--exclude", "res.users"],
        )

    def test_un_mode_inconnu_renonce(self):
        self.assertIsNone(self._repondre("9"))

    def test_un_fichier_de_mots_introuvable_est_REFUSE(self):
        """Le lancer produirait une trace au lieu d'un message."""
        self.assertIsNone(self._repondre("1", "", "n", "n", "/nexistepas/mots.py"))


class TestAttributsDeTODO(unittest.TestCase):
    """Tout `self.X` que `TODO` LIT est-il posé par TODO ou un mixin ?

    Un attribut mal orthographié ne lève qu'à l'exécution de l'entrée qui
    le touche : `self._execute` là où `TODO` pose `self.execute` traverse
    tout contrôle statique et attend l'opérateur.

    Le nom se cherche dans les classes dont TODO HÉRITE, et nulle part
    ailleurs : `DatabaseManager` pose bien `_execute`, si bien que le
    chercher dans tout `script/todo/` le trouve et ne voit rien. Un
    bouchon de test qui fournit l'attribut masque la faute de la même
    façon.
    """

    RACINE = Path(__file__).resolve().parents[1] / "script" / "todo"

    @staticmethod
    def _noms_de_classe(classe):
        """Méthodes et attributs que cette classe POSE."""
        noms = set()
        for noeud in ast.walk(classe):
            if isinstance(noeud, (ast.FunctionDef, ast.AsyncFunctionDef)):
                noms.add(noeud.name)
            if (
                isinstance(noeud, ast.Attribute)
                and isinstance(noeud.value, ast.Name)
                and noeud.value.id == "self"
                and isinstance(noeud.ctx, ast.Store)
            ):
                noms.add(noeud.attr)
        for corps in classe.body:
            if isinstance(corps, ast.Assign):
                for cible in corps.targets:
                    if isinstance(cible, ast.Name):
                        noms.add(cible.id)
        return noms

    def _classe_todo(self):
        source = (self.RACINE / "todo.py").read_text(encoding="utf-8")
        arbre = ast.parse(source)
        return next(
            n
            for n in ast.walk(arbre)
            if isinstance(n, ast.ClassDef) and n.name == "TODO"
        )

    def test_aucun_attribut_lu_sans_etre_pose(self):
        todo = self._classe_todo()
        bases = {b.id for b in todo.bases if isinstance(b, ast.Name)}
        self.assertGreater(len(bases), 5, "TODO est composé de mixins")
        poses = self._noms_de_classe(todo)
        trouvees = set()
        for chemin in sorted(self.RACINE.rglob("*.py")):
            try:
                arbre = ast.parse(chemin.read_text(encoding="utf-8"))
            except SyntaxError:  # pragma: no cover - fichier en travaux
                continue
            for noeud in ast.walk(arbre):
                if isinstance(noeud, ast.ClassDef) and noeud.name in bases:
                    poses |= self._noms_de_classe(noeud)
                    trouvees.add(noeud.name)
        # Une base introuvable rendrait le contrôle muet : ses noms
        # manqueraient, et tout ce qu'elle pose passerait pour orphelin.
        self.assertEqual(bases - trouvees, set(), "base introuvable")
        lus = {
            noeud.attr
            for noeud in ast.walk(todo)
            if isinstance(noeud, ast.Attribute)
            and isinstance(noeud.value, ast.Name)
            and noeud.value.id == "self"
            and isinstance(noeud.ctx, ast.Load)
        }
        self.assertEqual(sorted(lus - poses), [])


class TestLeFluxQuiEcrit(unittest.TestCase):
    """`_monitoring_write_flow` : les codes de sortie sont un CONTRAT.

    La marche à blanc rend 2 pour un refus, 1 quand il y a du travail, et
    0 quand il n'y a RIEN à anonymiser. Ne distinguer que le 2 fait
    confirmer puis « appliquer » un plan vide : l'appelant tire alors une
    sauvegarde de la base INTACTE et l'annonce anonymisée.
    """

    def setUp(self):
        from script.analyse import monitoring

        self.todo = TODO.__new__(TODO)
        self.todo._monitoring_anonymize_options = lambda: ["--mode", "hybrid"]
        self.monitoring = monitoring
        self.addCleanup(setattr, monitoring, "run_analysis", monitoring.run_analysis)
        self.addCleanup(setattr, builtins, "input", builtins.input)
        self.sortie = io.StringIO()
        vrai = sys.stdout
        sys.stdout = self.sortie
        self.addCleanup(setattr, sys, "stdout", vrai)
        self.appels = []

    def _codes(self, *codes):
        """Les codes que la marche à blanc puis l'écriture rendront."""
        suite = iter(codes)

        def faux(analyse, database, **kw):
            self.appels.append(list(kw.get("extra") or []))
            return next(suite)

        self.monitoring.run_analysis = faux

    def _taper(self, *reponses):
        suite = iter(reponses)
        builtins.input = lambda invite="": next(suite)

    def _dit(self, cle):
        return todo_i18n.t(cle) in self.sortie.getvalue()

    def test_un_plan_vide_ne_se_fait_pas_confirmer(self):
        """Retaper le nom d'une base qu'on ne touchera pas obtient un
        consentement sans objet."""
        self._codes(0)
        self._taper()  # aucune invite ne doit être posée
        self.assertIs(False, self.todo._monitoring_write_flow({}, "base"))
        self.assertEqual(1, len(self.appels))

    def test_un_plan_vide_le_DIT(self):
        self._codes(0)
        self.todo._monitoring_write_flow({}, "base")
        self.assertTrue(self._dit("Nothing to anonymise: nothing to confirm."))

    def test_un_refus_de_la_marche_a_blanc_arrete(self):
        self._codes(2)
        self.assertIs(False, self.todo._monitoring_write_flow({}, "base"))
        self.assertEqual(1, len(self.appels))

    def test_du_travail_annonce_demande_le_nom_puis_ecrit(self):
        self._codes(3, 0)
        self._taper("base")
        self.assertIs(True, self.todo._monitoring_write_flow({}, "base"))
        self.assertEqual(2, len(self.appels))
        self.assertIn("--apply", self.appels[1])
        self.assertIn("--confirm", self.appels[1])

    def test_un_nom_mal_retape_n_ecrit_rien(self):
        self._codes(3)
        self._taper("bas")
        self.assertIs(False, self.todo._monitoring_write_flow({}, "base"))
        self.assertEqual(1, len(self.appels))

    def test_une_ecriture_en_erreur_rend_FAUX(self):
        """L'appelant ne doit pas tirer de sauvegarde derrière."""
        self._codes(3, 2)
        self._taper("base")
        self.assertIs(False, self.todo._monitoring_write_flow({}, "base"))

    def test_renoncer_aux_options_n_appelle_rien(self):
        self.todo._monitoring_anonymize_options = lambda: None
        self._codes()
        self.assertIs(False, self.todo._monitoring_write_flow({}, "base"))
        self.assertEqual([], self.appels)

    def test_seul_le_code_du_TRAVAIL_ouvre_la_confirmation(self):
        """Une trace Python sort en 1. Lire « ni 0 ni 2 » comme du travail
        faisait demander la confirmation destructrice après un plantage,
        puis « appliquer » un plan jamais calculé."""
        for code in (0, 1, 2, 4, 5, 127):
            with self.subTest(code=code):
                self._codes(code)
                self.appels = []
                self._taper()  # aucune invite ne doit être posée
                self.assertIs(False, self.todo._monitoring_write_flow({}, "base"))
                self.assertEqual(1, len(self.appels))

    def test_un_code_inattendu_le_DIT(self):
        """Le refus, lui, a déjà parlé : ne pas le redoubler."""
        self._codes(1)
        self.todo._monitoring_write_flow({}, "base")
        self.assertTrue(self._dit("The dry run ended on an unexpected code:"))
        self.sortie.truncate(0)
        self.sortie.seek(0)
        self._codes(2)
        self.appels = []
        self.todo._monitoring_write_flow({}, "base")
        self.assertFalse(self._dit("The dry run ended on an unexpected code:"))

    def test_une_ecriture_SANS_EFFET_ne_vaut_pas_une_ecriture(self):
        """Un plan devenu vide entre les deux passes rendait 0, psql
        acceptant un script vide : l'appelant tirait alors une sauvegarde
        de la base intacte en l'annonçant anonymisée."""
        from script.analyse import anonymize

        self._codes(3, anonymize.SORTIE_SANS_EFFET)
        self._taper("base")
        self.assertIs(False, self.todo._monitoring_write_flow({}, "base"))

    def test_les_codes_sont_ceux_que_le_moteur_declare(self):
        """Le contrat vit dans `anonymize`, pas en double ici."""
        from script.analyse import anonymize

        self.assertEqual(0, anonymize.SORTIE_RIEN)
        self.assertEqual(2, anonymize.SORTIE_REFUS)
        self.assertEqual(3, anonymize.SORTIE_A_FAIRE)
        self.assertEqual(4, anonymize.SORTIE_SANS_EFFET)
        self.assertNotIn(
            1,
            (
                anonymize.SORTIE_RIEN,
                anonymize.SORTIE_REFUS,
                anonymize.SORTIE_A_FAIRE,
                anonymize.SORTIE_SANS_EFFET,
            ),
        )


class TestModeInstallation(unittest.TestCase):
    """Le choix développement / production avant les modules extra.

    Le préfixe rendu décide de EL_FREEZE pour toute la chaîne
    d'installation ; le compte des gels vient de `gel_des_sources`,
    remplacé ici par une valeur inventée.
    """

    def setUp(self):
        from script.todo.todo import TODO

        self.todo = TODO.__new__(TODO)
        self.sortie = io.StringIO()
        vrai = sys.stdout
        sys.stdout = self.sortie
        self.addCleanup(setattr, sys, "stdout", vrai)

    def choisir(self, etat, *reponses):
        import script.todo.todo as module

        suite = iter(reponses)
        with (
            patch.object(module, "gel_des_sources", return_value=etat) as gel,
            patch("builtins.input", lambda _: next(suite)),
        ):
            mode = self.todo._choisir_mode_installation("X.0")
        gel.assert_called_once_with(odoo_version="X.0")
        return mode

    def test_le_developpement_suit_les_branches(self):
        self.assertEqual(self.choisir((5, 9), "1"), "EL_FREEZE=0")

    def test_la_production_prend_les_commits_geles(self):
        self.assertEqual(self.choisir((5, 9), "2"), "EL_FREEZE=1")

    def test_sans_gel_la_production_se_rabat_sur_le_developpement(self):
        for etat in ((0, 9), None):
            self.assertEqual(self.choisir(etat, "2"), "EL_FREEZE=0")
        self.assertIn(
            todo_i18n.t(
                "No frozen commit for this Odoo version: installing the"
                " development, on the branches."
            ),
            self.sortie.getvalue(),
        )

    def test_retour_et_saisie_invalide(self):
        self.assertIsNone(self.choisir((5, 9), "x", "0"))
        self.assertIn("'x'", self.sortie.getvalue())

    def test_le_compte_des_gels_est_affiche(self):
        import script.todo.todo as module

        invites = []

        def saisir(texte):
            invites.append(texte)
            return "1"

        with (
            patch.object(module, "gel_des_sources", return_value=(5, 9)),
            patch("builtins.input", saisir),
        ):
            self.todo._choisir_mode_installation("X.0")
        self.assertIn(f"5/9 {todo_i18n.t('projects frozen')}", invites[0])


if __name__ == "__main__":
    unittest.main()
