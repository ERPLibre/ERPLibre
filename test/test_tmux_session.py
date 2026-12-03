#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les sessions tmux d'une migration, sans tmux.

`subprocess.run` et `shutil.which` sont remplacés : chaque test vérifie
l'argv exact envoyé à tmux et la lecture de ce que tmux rend. Ce qui
compte le plus :

- tout passe par le socket dédié, jamais par le serveur de l'usager ;
- une cible de session est exacte (« = ») : « mig_a » ne doit pas viser
  « mig_ab » ;
- l'absence de serveur se lit « aucune session », pas une exception.
"""

import os
import subprocess
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from script.todo import tmux_session  # noqa: E402

PREFIX = ["tmux", "-L", "erplibre_migration"]


def done(code=0, out=""):
    return subprocess.CompletedProcess([], code, out, "")


class Recorder:
    """Remplace subprocess.run : note chaque argv, rend la réponse suivante."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if self.replies:
            return self.replies.pop(0)
        return done()


class TmuxCase(unittest.TestCase):
    def setUp(self):
        # Les argv attendus sont ceux de tmux nu, que byobu soit installé
        # ou non sur le poste qui lance les tests.
        patcher = mock.patch.object(
            tmux_session, "multiplexer", return_value="tmux"
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_with(self, *replies):
        rec = Recorder(*replies)
        patcher = mock.patch.object(tmux_session.subprocess, "run", rec)
        patcher.start()
        self.addCleanup(patcher.stop)
        return rec


class AvailableTest(TmuxCase):
    def test_available_follows_which(self):
        with mock.patch.object(
            tmux_session.shutil, "which", return_value=None
        ):
            self.assertFalse(tmux_session.available())
        with mock.patch.object(
            tmux_session.shutil, "which", return_value="/bin/tmux"
        ):
            self.assertTrue(tmux_session.available())


class InstallCommandTest(TmuxCase):
    def which_only(self, *present):
        return lambda name: "/bin/" + name if name in present else None

    def test_each_manager(self):
        cases = {
            "pacman": ["sudo", "pacman", "-S", "--needed", "tmux"],
            "apt-get": ["sudo", "apt-get", "install", "-y", "tmux"],
            "dnf": ["sudo", "dnf", "install", "-y", "tmux"],
            "brew": ["brew", "install", "tmux"],
        }
        for manager, expected in cases.items():
            with mock.patch.object(
                tmux_session.shutil, "which", self.which_only(manager)
            ), mock.patch.object(
                tmux_session.os, "geteuid", return_value=1000
            ):
                self.assertEqual(tmux_session.install_command(), expected)

    def test_root_needs_no_sudo(self):
        with mock.patch.object(
            tmux_session.shutil, "which", self.which_only("apt-get")
        ), mock.patch.object(tmux_session.os, "geteuid", return_value=0):
            self.assertEqual(
                tmux_session.install_command(),
                ["apt-get", "install", "-y", "tmux"],
            )

    def test_unknown_manager(self):
        with mock.patch.object(
            tmux_session.shutil, "which", return_value=None
        ):
            self.assertIsNone(tmux_session.install_command())


class OfferInstallTest(TmuxCase):
    def setUp(self):
        super().setUp()
        self.lines = []
        patcher = mock.patch.object(tmux_session, "_save_choice")
        self.saved = patcher.start()
        self.addCleanup(patcher.stop)

    def install(self, answers, commands, available):
        """offer_install avec des réponses, des commandes par paquet et une
        suite de résultats de available()."""
        ask = mock.Mock(side_effect=list(answers))
        with mock.patch.object(
            tmux_session, "available", side_effect=list(available)
        ), mock.patch.object(
            tmux_session, "install_command", side_effect=commands.get
        ):
            return tmux_session.offer_install(ask, self.lines.append), ask

    def test_already_available_asks_nothing(self):
        ask = mock.Mock()
        with mock.patch.object(tmux_session, "available", return_value=True):
            self.assertTrue(tmux_session.offer_install(ask, self.lines.append))
        ask.assert_not_called()

    def test_enter_installs_byobu_and_saves_it(self):
        rec = self.run_with(done())
        ok, _ask = self.install([""], {"byobu": ["yay", "b"]}, [False, True])
        self.assertTrue(ok)
        self.assertEqual(rec.calls[0][0], ["yay", "b"])
        self.saved.assert_called_once_with("byobu")

    def test_two_installs_tmux(self):
        rec = self.run_with(done())
        ok, _ask = self.install(["2"], {"tmux": ["sudo", "t"]}, [False, True])
        self.assertTrue(ok)
        self.assertEqual(rec.calls[0][0], ["sudo", "t"])
        self.saved.assert_called_once_with("tmux")

    def test_refusal_runs_nothing(self):
        rec = self.run_with()
        for answer in ("0", "n", "non"):
            ok, _ask = self.install([answer], {"byobu": ["b"]}, [False])
            self.assertFalse(ok)
        self.assertEqual(rec.calls, [])
        self.saved.assert_not_called()

    def test_byobu_without_aur_helper_offers_tmux(self):
        rec = self.run_with(done())
        ok, ask = self.install(
            ["1", "o"], {"byobu": None, "tmux": ["sudo", "t"]}, [False, True]
        )
        self.assertTrue(ok)
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(rec.calls[0][0], ["sudo", "t"])
        self.saved.assert_called_once_with("tmux")

    def test_byobu_without_aur_helper_refused(self):
        rec = self.run_with()
        ok, _ask = self.install(["1", "n"], {"byobu": None}, [False])
        self.assertFalse(ok)
        self.assertEqual(rec.calls, [])

    def test_install_ran_but_tmux_still_missing(self):
        self.run_with(done())
        ok, _ask = self.install(["2"], {"tmux": ["t"]}, [False, False])
        self.assertFalse(ok)
        self.saved.assert_not_called()

    def test_no_manager(self):
        rec = self.run_with()
        ok, _ask = self.install(["2"], {"tmux": None}, [False])
        self.assertFalse(ok)
        self.assertEqual(rec.calls, [])
        self.assertTrue(self.lines)


class ByobuTest(unittest.TestCase):
    def which(self, *present):
        return lambda nom: "/usr/bin/" + nom if nom in present else None

    def test_byobu_on_arch_goes_through_an_aur_helper_without_sudo(self):
        with mock.patch.object(
            tmux_session.shutil, "which", self.which("pacman", "paru")
        ), mock.patch.object(tmux_session.os, "geteuid", return_value=1000):
            self.assertEqual(
                tmux_session.install_command("byobu"),
                ["paru", "-S", "--needed", "byobu"],
            )

    def test_byobu_on_arch_without_helper(self):
        with mock.patch.object(
            tmux_session.shutil, "which", self.which("pacman")
        ):
            self.assertIsNone(tmux_session.install_command("byobu"))

    def test_byobu_with_apt_uses_sudo(self):
        with mock.patch.object(
            tmux_session.shutil, "which", self.which("apt-get")
        ), mock.patch.object(tmux_session.os, "geteuid", return_value=1000):
            self.assertEqual(
                tmux_session.install_command("byobu"),
                ["sudo", "apt-get", "install", "-y", "byobu"],
            )

    def test_byobu_preferred_but_missing_falls_back_to_tmux(self):
        with mock.patch(
            "script.todo.todo_prefs.get", return_value="byobu"
        ), mock.patch.object(tmux_session.shutil, "which", self.which("tmux")):
            self.assertEqual(tmux_session.multiplexer(), "tmux")
            self.assertEqual(tmux_session.detach_keys(), "Ctrl-b d")

    def test_byobu_starts_and_attaches_but_tmux_drives(self):
        with mock.patch(
            "script.todo.todo_prefs.get", return_value="byobu"
        ), mock.patch.object(
            tmux_session.shutil, "which", self.which("tmux", "byobu-tmux")
        ):
            self.assertEqual(tmux_session.multiplexer(), "byobu")
            self.assertEqual(tmux_session.detach_keys(), "F6")
            self.assertEqual(
                tmux_session.attach_argv("mig_a")[3:],
                [
                    "byobu-tmux",
                    "-L",
                    "erplibre_migration",
                    "attach",
                    "-t",
                    "=mig_a",
                ],
            )
            calls = []
            with mock.patch.object(
                tmux_session.subprocess,
                "run",
                lambda argv, **kw: calls.append(argv) or done(),
            ):
                tmux_session.start("mig_a", "/x", ["true"])
                tmux_session.capture("mig_a")
            self.assertEqual(calls[0][0], "byobu-tmux")
            self.assertEqual(calls[-1][0], "tmux")


class SessionNameTest(unittest.TestCase):
    def test_sanitized(self):
        self.assertEqual(tmux_session.session_name("db.v1:x"), "mig_db_v1_x")
        self.assertEqual(tmux_session.session_name("a-b_c9"), "mig_a-b_c9")
        self.assertEqual(tmux_session.session_name("é b"), "mig___b")
        self.assertEqual(tmux_session.session_name(""), "mig_unnamed")
        self.assertEqual(tmux_session.session_name(None), "mig_unnamed")


class StartTest(TmuxCase):
    def test_argv_env_and_log(self):
        rec = self.run_with(done())
        ok = tmux_session.start(
            "mig_x",
            "/srv/checkout",
            ["./todo.sh", "migration", "--file", "a b.zip"],
            env={"ERPLIBRE_AUTO_FILE": "/srv/f"},
            log_path="/srv/log one.txt",
        )
        self.assertTrue(ok)
        argv, kwargs = rec.calls[0]
        self.assertEqual(argv[:3], PREFIX)
        self.assertEqual(
            argv[3:13],
            [
                "new-session",
                "-d",
                "-s",
                "mig_x",
                "-c",
                "/srv/checkout",
                "-x",
                "220",
                "-y",
                "50",
            ],
        )
        self.assertEqual(
            argv[13],
            "env ERPLIBRE_AUTO_FILE=/srv/f ./todo.sh migration --file "
            "'a b.zip'",
        )
        self.assertEqual(
            argv[14:20],
            [
                ";",
                "set-window-option",
                "-t",
                "=mig_x:",
                "remain-on-exit",
                "on",
            ],
        )
        self.assertEqual(
            argv[20:],
            [
                ";",
                "pipe-pane",
                "-o",
                "-t",
                "=mig_x:",
                "cat >> '/srv/log one.txt'",
            ],
        )
        self.assertNotIn("TMUX", kwargs["env"])

    def test_without_env_or_log(self):
        rec = self.run_with(done(1))
        self.assertFalse(tmux_session.start("mig_x", "/srv", ["true"]))
        argv = rec.calls[0][0]
        self.assertEqual(argv[13], "true")
        self.assertNotIn("pipe-pane", argv)

    def test_strips_user_tmux(self):
        rec = self.run_with(done())
        with mock.patch.dict(os.environ, {"TMUX": "/tmp/x,1,0"}):
            tmux_session.start("mig_x", "/srv", ["true"])
        self.assertNotIn("TMUX", rec.calls[0][1]["env"])


class QueryTest(TmuxCase):
    def test_exists(self):
        rec = self.run_with(done(0), done(1))
        self.assertTrue(tmux_session.exists("mig_a"))
        self.assertFalse(tmux_session.exists("mig_a"))
        self.assertEqual(
            rec.calls[0][0], PREFIX + ["has-session", "-t", "=mig_a"]
        )

    def test_list_sessions(self):
        self.run_with(done(0, "mig_a\nmig_b\n\n"))
        self.assertEqual(tmux_session.list_sessions(), ["mig_a", "mig_b"])

    def test_list_sessions_no_server(self):
        self.run_with(done(1))
        self.assertEqual(tmux_session.list_sessions(), [])

    def test_tmux_missing_is_no_session(self):
        with mock.patch.object(
            tmux_session.subprocess, "run", side_effect=FileNotFoundError()
        ):
            self.assertEqual(tmux_session.list_sessions(), [])
            self.assertFalse(tmux_session.exists("mig_a"))

    def test_state_alive(self):
        rec = self.run_with(done(0, "0 \n"))
        self.assertEqual(
            tmux_session.state("mig_a"),
            {"alive": True, "dead": False, "exit_status": None},
        )
        argv = rec.calls[0][0]
        self.assertIn("-s", argv)
        self.assertIn("=mig_a", argv)

    def test_state_dead(self):
        self.run_with(done(0, "1 3\n"))
        self.assertEqual(
            tmux_session.state("mig_a"),
            {"alive": False, "dead": True, "exit_status": 3},
        )

    def test_state_dead_unreadable_status(self):
        self.run_with(done(0, "1\n"))
        self.assertEqual(
            tmux_session.state("mig_a"),
            {"alive": False, "dead": True, "exit_status": None},
        )

    def test_state_gone(self):
        gone = {"alive": False, "dead": False, "exit_status": None}
        self.run_with(done(1), done(0, ""))
        self.assertEqual(tmux_session.state("mig_a"), gone)
        self.assertEqual(tmux_session.state("mig_a"), gone)

    def test_capture(self):
        rec = self.run_with(done(0, "line\n"), done(1, "junk"))
        self.assertEqual(tmux_session.capture("mig_a", lines=50), "line\n")
        self.assertEqual(tmux_session.capture("mig_a"), "")
        self.assertEqual(
            rec.calls[0][0],
            PREFIX
            + ["capture-pane", "-p", "-J", "-S", "-50", "-t", "=mig_a:"],
        )
        self.assertIn("-2000", rec.calls[1][0])


class ActionTest(TmuxCase):
    def test_send_line_literal_then_enter(self):
        rec = self.run_with(done(), done())
        self.assertTrue(tmux_session.send_line("mig_a", "Enter"))
        self.assertEqual(
            rec.calls[0][0],
            PREFIX + ["send-keys", "-t", "=mig_a:", "-l", "--", "Enter"],
        )
        self.assertEqual(
            rec.calls[1][0], PREFIX + ["send-keys", "-t", "=mig_a:", "Enter"]
        )

    def test_send_empty_line_is_enter_only(self):
        rec = self.run_with(done())
        self.assertTrue(tmux_session.send_line("mig_a", ""))
        self.assertEqual(len(rec.calls), 1)
        self.assertEqual(rec.calls[0][0][-1], "Enter")

    def test_send_line_stops_on_failure(self):
        rec = self.run_with(done(1))
        self.assertFalse(tmux_session.send_line("mig_a", "y"))
        self.assertEqual(len(rec.calls), 1)

    def test_kill(self):
        rec = self.run_with(done(0))
        self.assertTrue(tmux_session.kill("mig_a"))
        self.assertEqual(
            rec.calls[0][0], PREFIX + ["kill-session", "-t", "=mig_a"]
        )

    def test_attach_argv(self):
        self.assertEqual(
            tmux_session.attach_argv("mig_a"),
            ["env", "-u", "TMUX"] + PREFIX + ["attach", "-t", "=mig_a"],
        )


if __name__ == "__main__":
    unittest.main()
