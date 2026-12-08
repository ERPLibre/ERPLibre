#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les processus Odoo d'une migration, sans réseau sortant.

Les commandes construites sont vérifiées sans rien lancer ; le passage
réel par l'espace de noms a été éprouvé à part : shell Odoo 18 sans réseau
mais joignant sa base, et test de fumée entier dans l'espace.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.odoo.migration import report_migration as rm
from script.odoo.outbound_guard import netns
from script.todo import todo_upgrade as tu

RACINE = Path(__file__).resolve().parent.parent
DEMANDE = {netns.NETNS_ENV: "1", "PGUSER": "x_user"}
DEDANS = dict(DEMANDE, **{netns.INSIDE_ENV: "1"})


class TestWrap(unittest.TestCase):
    def test_nothing_unless_requested_and_outside(self):
        self.assertFalse(netns.requested({}))
        self.assertTrue(netns.requested(DEMANDE))
        self.assertFalse(netns.requested(DEDANS))
        self.assertEqual(netns.wrap_argv(["a"], {}), ["a"])
        self.assertEqual(netns.wrap_argv(["a"], DEDANS), ["a"])
        self.assertEqual(netns.shell_prefix({}), "")

    def test_argv_enters_the_namespace_with_the_real_user(self):
        argv = netns.wrap_argv(["odoo-bin", "-d", "x_base"], DEMANDE)
        self.assertEqual(argv[:4], ["unshare", "--user", "--map-root-user", "--net"])
        self.assertIn(netns.INSIDE_ENV + "=1", argv)
        self.assertIn("PGUSER=x_user", argv)
        self.assertEqual(argv[-3:], ["odoo-bin", "-d", "x_base"])
        self.assertIn("ip link set lo up", " ".join(argv))

    def test_only_http_tools_are_wrapped_whole(self):
        outil = "python3 ./script/odoo/migration/smoke_public_url.py -d x_base"
        enveloppe = netns.wrap_command(outil, DEMANDE)
        self.assertTrue(enveloppe.startswith("unshare "))
        self.assertIn("smoke_public_url.py", enveloppe)
        for autre in (
            "./run.sh -d x_base",
            "git fetch origin",
            "pip install x_pkg",
        ):
            self.assertEqual(netns.wrap_command(autre, DEMANDE), autre)
        self.assertEqual(netns.wrap_command(outil, DEDANS), outil)

    def test_a_wrapped_command_really_runs(self):
        # La syntaxe produite s'exécute ; sans unshare ici, on remplace
        # le préfixe par « env » pour n'éprouver que les guillemets.
        with mock.patch.object(netns, "prefix", return_value=["env"]):
            commande = netns.wrap_command(
                "echo 'a b' && echo report_migration.py", DEMANDE
            ).replace("ip link set lo up && ", "")
            sortie = subprocess.run(
                commande, shell=True, capture_output=True, text=True
            )
        self.assertEqual(sortie.stdout.split("\n")[:2], ["a b", "report_migration.py"])


class TestAvailable(unittest.TestCase):
    def test_tcp_postgresql_refuses(self):
        self.assertFalse(netns.postgresql_by_socket({"PGHOST": "10.0.0.1"}, "/x_none"))
        self.assertTrue(netns.postgresql_by_socket({"PGHOST": "/run/x"}, "/x_none"))
        with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as fh:
            fh.write("[options]\ndb_host = db.x_example\n")
        self.addCleanup(os.remove, fh.name)
        self.assertFalse(netns.postgresql_by_socket({}, fh.name))

    def test_unshare_refused_is_reported(self):
        refus = subprocess.CompletedProcess([], 1, "", "unshare: Operation not permitted")
        with mock.patch.object(netns.shutil, "which", return_value="/usr/bin/x"):
            ok, raison = netns.available({}, "/x_none", run=lambda *a, **k: refus)
        self.assertFalse(ok)
        self.assertIn("not permitted", raison)


class TestBrowserWithoutNetwork(unittest.TestCase):
    def test_the_newest_cached_firefox_and_driver(self):
        with tempfile.TemporaryDirectory() as cache:
            for sous, nom, versions in (
                ("firefox", "firefox", ("9.0", "10.0.1")),
                ("geckodriver", "geckodriver", ("0.9.0", "0.10.0")),
            ):
                for version in versions:
                    dossier = os.path.join(cache, sous, "linux64", version)
                    os.makedirs(dossier)
                    chemin = os.path.join(dossier, nom)
                    with open(chemin, "w") as fh:
                        fh.write("")
                    os.chmod(chemin, 0o755)
            navigateur, pilote = rm.local_firefox(cache)
        self.assertTrue(navigateur.endswith("firefox/linux64/10.0.1/firefox"))
        self.assertTrue(pilote.endswith("geckodriver/linux64/0.10.0/geckodriver"))

    def test_inside_the_namespace_the_paths_are_given(self):
        import inspect

        source = inspect.getsource(rm.new_driver)
        self.assertIn("os.environ.get(netns.INSIDE_ENV)", source)
        self.assertIn("Service(executable_path=pilote)", source)


class TestWiring(unittest.TestCase):
    def test_odoo_bin_relaunches_itself_first(self):
        texte = (RACINE / "odoo_bin.sh").read_text()
        garde = texte.index('if [ "${ERPLIBRE_NETNS:-}" = "1" ]')
        self.assertLess(garde, texte.index("source ./.venv."))
        self.assertIn("ERPLIBRE_IN_NETNS=1", texte)

    def test_direct_odoo_launches_are_wrapped(self):
        with mock.patch.dict(os.environ, DEMANDE):
            with mock.patch.object(rm, "odoo_layout", return_value=("py", "odoo-bin", [])):
                self.assertEqual(rm.server_argv("18.0", "x_base", 1, {})[0], "unshare")
                self.assertEqual(rm.shell_argv("18.0", "x_base", {})[0], "unshare")
            with mock.patch.object(tu, "odoo_tree_layout", return_value=("odoo-bin", "")):
                self.assertTrue(
                    tu.openupgrade_full_tree_command("x", 13, "x_base").startswith("unshare ")
                )

    def test_arm_cuts_the_network_only_when_available(self):
        obj = tu.TodoUpgrade.__new__(tu.TodoUpgrade)
        with tempfile.TemporaryDirectory() as dossier, mock.patch.dict(
            os.environ, {}, clear=False
        ), mock.patch("builtins.print"):
            ancien = os.getcwd()
            os.chdir(dossier)
            try:
                with mock.patch.object(netns, "available", return_value=(True, "")):
                    tu.TodoUpgrade.arm_outbound_guard(obj)
                    self.assertEqual(os.environ.get(netns.NETNS_ENV), "1")
                with mock.patch.object(netns, "available", return_value=(False, "x_no")):
                    tu.TodoUpgrade.arm_outbound_guard(obj)
                    self.assertNotIn(netns.NETNS_ENV, os.environ)
            finally:
                os.chdir(ancien)

    def test_the_interactive_test_server_keeps_the_network(self):
        import inspect

        from script.todo.todo import TODO

        source = inspect.getsource(TODO.prompt_execute_selenium_and_run_db)
        self.assertIn('new_env={"ERPLIBRE_NETNS": "0"}', source)

    def test_execution_points_wrap(self):
        import inspect

        from script.execute import execute

        self.assertIn("netns.wrap_command(command)", inspect.getsource(execute))
        source = inspect.getsource(tu.TodoUpgrade.run_captured) + inspect.getsource(
            tu.TodoUpgrade.run_on_terminal
        )
        self.assertNotIn("subprocess.call(cmd,", source)
        self.assertIn('pty.spawn(["/bin/bash", "-c", netns.wrap_command(cmd)]', source)


if __name__ == "__main__":
    unittest.main()
