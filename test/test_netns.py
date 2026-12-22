#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les processus Odoo d'une migration, sans réseau sortant.

Les commandes construites sont vérifiées sans rien lancer ;
TestRealNamespace passe réellement par l'espace de noms quand le noyau
permet les espaces utilisateur sans privilège, et s'efface sinon.
"""

import io
import os
import shlex
import shutil
import subprocess
import sys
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

    def test_every_wrapper_uses_the_same_body(self):
        # Boucle montée en root de l'espace, puis redescente au vrai
        # uid/gid, relevés hors de l'espace, avant la commande.
        corps = netns.body()
        self.assertTrue(corps.startswith("ip link set lo up && exec "))
        self.assertIn(" --drop %d %d --" % (os.getuid(), os.getgid()), corps)
        self.assertIn(shlex.quote(netns.tooling_python()) + " -I ", corps)
        self.assertIn(os.path.abspath(netns.__file__), corps)
        argv = netns.wrap_argv(["odoo-bin"], DEMANDE)
        self.assertEqual(argv[argv.index("-c") + 1], corps + ' "$@"')
        self.assertIn(shlex.quote(corps + ' "$@"'), netns.shell_prefix(DEMANDE))
        enveloppe = shlex.split(
            netns.wrap_command("python3 report_migration.py", DEMANDE)
        )
        self.assertEqual(
            enveloppe[-1], corps + " bash -c 'python3 report_migration.py'"
        )
        self.assertIn("--drop 7 8 --", netns.body(7, 8))

    def test_enter_executes_the_wrapped_argv(self):
        with mock.patch.dict(os.environ, DEMANDE), mock.patch.object(
            netns.os, "execvp"
        ) as execvp:
            netns.main(["--enter", "--", "x_cmd", "a"])
        commande = netns.wrap_argv(["x_cmd", "a"], DEMANDE)
        execvp.assert_called_once_with(commande[0], commande)

    def test_drop_writes_the_maps_then_executes(self):
        ecrits = {}

        class Fichier(io.StringIO):
            def __init__(self, chemin):
                super().__init__()
                self.chemin = chemin

            def close(self):
                ecrits[self.chemin] = self.getvalue()
                super().close()

        with mock.patch.object(
            netns.os, "unshare", create=True
        ) as unshare, mock.patch(
            "builtins.open", lambda chemin, mode="r": Fichier(chemin)
        ), mock.patch.object(
            netns.os, "execvp"
        ) as execvp:
            netns.main(["--drop", "1234", "5678", "--", "x_cmd", "a"])
        unshare.assert_called_once_with(netns.CLONE_NEWUSER)
        self.assertEqual(
            ecrits,
            {
                "/proc/self/setgroups": "deny",
                "/proc/self/uid_map": "1234 0 1",
                "/proc/self/gid_map": "5678 0 1",
            },
        )
        execvp.assert_called_once_with("x_cmd", ["x_cmd", "a"])

    def test_bad_calls_and_refusals_return_an_error(self):
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(netns.main([]), 2)
            self.assertEqual(netns.main(["--drop", "1", "2", "x_cmd"]), 2)
            self.assertEqual(netns.main(["--drop", "x", "2", "--", "x_cmd"]), 1)
            with mock.patch.object(
                netns, "drop_to", side_effect=PermissionError("x_refused")
            ):
                self.assertEqual(netns.main(["--drop", "1", "2", "--", "x_cmd"]), 1)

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
        with mock.patch.object(
            netns, "prefix", return_value=["env"]
        ), mock.patch.object(netns, "body", return_value="exec env --"):
            commande = netns.wrap_command(
                "echo 'a b' && echo report_migration.py", DEMANDE
            )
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

    def _available(self, run):
        with mock.patch.object(netns.shutil, "which", return_value="/usr/bin/x"):
            return netns.available({}, "/x_none", run=run)

    def test_the_probe_runs_the_whole_body(self):
        appels = []

        def run(argv, **kw):
            appels.append(argv)
            return subprocess.CompletedProcess(argv, 0, "%d\n" % os.getuid(), "")

        self.assertEqual(self._available(run), (True, ""))
        self.assertEqual(
            appels[0][:4], ["unshare", "--user", "--map-root-user", "--net"]
        )
        self.assertEqual(appels[0][-1], netns.body() + " id -u")

    def test_root_after_the_drop_refuses(self):
        rendu = subprocess.CompletedProcess([], 0, "0\n", "")
        ok, raison = self._available(lambda *a, **k: rendu)
        self.assertFalse(ok)
        self.assertIn("uid 0 instead of %d" % os.getuid(), raison)

    def test_drop_refused_is_reported(self):
        refus = subprocess.CompletedProcess(
            [], 1, "", "netns: [Errno 1] Operation not permitted"
        )
        ok, raison = self._available(lambda *a, **k: refus)
        self.assertFalse(ok)
        self.assertIn("netns:", raison)

    def test_an_uid_without_account_still_answers(self):
        # Sans entrée dans la base des comptes, PGUSER n'est pas posé et
        # la sonde rend une réponse au lieu de lever KeyError.
        with mock.patch.object(netns.pwd, "getpwuid", side_effect=KeyError(1)):
            self.assertFalse(any(a.startswith("PGUSER=") for a in netns.prefix({})))
            rendu = subprocess.CompletedProcess([], 0, "%d\n" % os.getuid(), "")
            self.assertEqual(self._available(lambda *a, **k: rendu), (True, ""))

    def test_missing_tool_and_timeout_are_reported(self):
        with mock.patch.object(netns.shutil, "which", return_value=None):
            self.assertEqual(
                netns.available({}, "/x_none"), (False, "unshare not found")
            )

        def lent(*a, **k):
            raise subprocess.TimeoutExpired("unshare", 30)

        ok, raison = self._available(lent)
        self.assertFalse(ok)
        self.assertIn("timed out", raison)


def namespaces_permitted():
    """Vrai quand le noyau crée ici un espace utilisateur et réseau sans
    privilège, et que « ip » y monte la boucle. La sonde n'emprunte pas la
    redescente : une redescente cassée fait échouer TestRealNamespace au
    lieu de l'effacer."""
    if not shutil.which("ip"):
        return False
    try:
        return (
            subprocess.run(
                ["unshare", "--user", "--map-root-user", "--net"]
                + ["ip", "link", "set", "lo", "up"],
                capture_output=True,
                timeout=30,
                stdin=subprocess.DEVNULL,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


@unittest.skipUnless(
    namespaces_permitted(),
    "unprivileged user and network namespaces are unavailable",
)
class TestRealNamespace(unittest.TestCase):
    """Le passage réel par l'espace : vrai utilisateur, aucun réseau."""

    SONDE = (
        "import os, pwd, socket, time\n"
        "print(os.getuid(), os.getgid(), pwd.getpwuid(os.getuid())[0])\n"
        "s = socket.socket()\n"
        "s.settimeout(10)\n"
        "debut = time.time()\n"
        "try:\n"
        "    s.connect(('192.0.2.1', 9))\n"
        "    print('connected')\n"
        "except OSError:\n"
        "    print('refused', time.time() - debut < 5)\n"
    )

    def _run(self, argv):
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=60,
            stdin=subprocess.DEVNULL,
        )

    def test_the_command_runs_as_the_real_user_without_network(self):
        fait = self._run(
            netns.wrap_argv([sys.executable, "-I", "-c", self.SONDE], DEMANDE)
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(
            fait.stdout.splitlines(),
            [
                "%d %d %s" % (os.getuid(), os.getgid(), netns.real_user()),
                "refused True",
            ],
        )

    def test_the_ctypes_fallback_drops_too(self):
        # Un Python sans os.unshare passe par libc.unshare.
        appel = (
            "import os, sys; os.__dict__.pop('unshare', None); sys.path.insert(0, %r);"
            " import netns; sys.exit(netns.main(sys.argv[1:]))"
            % os.path.dirname(os.path.abspath(netns.__file__))
        )
        argv = netns.prefix(DEMANDE) + [
            "bash",
            "-c",
            'ip link set lo up && exec "$@"',
            "netns",
            sys.executable,
            "-I",
            "-c",
            appel,
            "--drop",
            str(os.getuid()),
            str(os.getgid()),
            "--",
            "id",
            "-u",
        ]
        fait = self._run(argv)
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(fait.stdout.strip(), str(os.getuid()))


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
        # La commande vient de netns.py, la même que les lancements directs.
        self.assertIn("outbound_guard/netns.py", texte)
        self.assertIn('--enter -- "$0" "$@"', texte)
        self.assertNotIn("map-root-user", texte)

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
