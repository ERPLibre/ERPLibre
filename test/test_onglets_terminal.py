#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les onglets du terminal courant : détection, commandes, repli.

Aucun test ne lance de terminal : `lancer` et `which` sont des doublures."""

import unittest
from unittest import mock

from script.todo import onglets_terminal as o

GRAPHIQUE = {"WAYLAND_DISPLAY": "wayland-0"}


def partout(_nom):
    return "/usr/bin/x"


class TestDetection(unittest.TestCase):
    def detecter(self, env, ancetres=(), which=partout):
        return o.detecter(env=env, ancetres=list(ancetres), which=which)

    def test_each_terminal_is_recognised_by_its_variable(self):
        attendus = {
            "TMUX": "tmux",
            "WEZTERM_PANE": "wezterm",
            "KONSOLE_VERSION": "konsole",
            "TILIX_ID": "tilix",
            "PTYXIS_VERSION": "ptyxis",
            "GNOME_TERMINAL_SCREEN": "gnome-terminal",
            "GNOME_TERMINAL_SERVICE": "gnome-terminal",
        }
        for variable, terminal in attendus.items():
            with self.subTest(variable=variable):
                self.assertEqual(self.detecter({**GRAPHIQUE, variable: "1"}), terminal)

    def test_kitty_needs_its_remote_control(self):
        env = {**GRAPHIQUE, "KITTY_WINDOW_ID": "1"}
        self.assertIsNone(self.detecter(env))
        env["KITTY_LISTEN_ON"] = "unix:/tmp/essai-kitty"
        self.assertEqual(self.detecter(env), "kitty")

    def test_tmux_inside_a_graphical_terminal_wins(self):
        env = {**GRAPHIQUE, "PTYXIS_VERSION": "50", "TMUX": "/tmp/s,1,0"}
        self.assertEqual(self.detecter(env), "tmux")

    def test_ancestors_name_the_terminal_without_variable(self):
        cas = {
            "ptyxis-agent": "ptyxis",
            "gnome-terminal-": "gnome-terminal",
            "kgx": "kgx",
            "xfce4-terminal": "xfce4-terminal",
            "wezterm-gui": "wezterm",
        }
        for comm, terminal in cas.items():
            with self.subTest(comm=comm):
                self.assertEqual(
                    self.detecter(GRAPHIQUE, ["bash", "python3", comm]),
                    terminal,
                )
        self.assertIsNone(self.detecter(GRAPHIQUE, ["bash", "sshd"]))

    def test_a_leaked_graphical_variable_yields_to_the_ancestors(self):
        # Console lancée depuis GNOME Terminal : la variable héritée nomme
        # l'autre fenêtre, les ancêtres nomment la bonne.
        env = {**GRAPHIQUE, "GNOME_TERMINAL_SCREEN": "/org/essai/1"}
        ancetres = ["bash", "kgx", "bash", "gnome-terminal-"]
        self.assertEqual(self.detecter(env, ancetres), "kgx")
        env = {**GRAPHIQUE, "PTYXIS_VERSION": "50"}
        self.assertEqual(
            self.detecter(env, ["bash", "konsole", "ptyxis-agent"]),
            "konsole",
        )

    def test_a_leaked_graphical_variable_without_terminal_parent(self):
        # Ancêtres lisibles sans terminal (session SSH) : la variable
        # héritée ne désigne pas le terminal de ce processus.
        env = {**GRAPHIQUE, "GNOME_TERMINAL_SCREEN": "/org/essai/1"}
        self.assertIsNone(self.detecter(env, ["bash", "sshd"]))

    def test_a_multiplexer_variable_wins_over_the_ancestors(self):
        env = {**GRAPHIQUE, "TMUX": "/tmp/s,1,0"}
        self.assertEqual(self.detecter(env, ["bash", "tmux: server"]), "tmux")
        env = {**GRAPHIQUE, "WEZTERM_PANE": "3"}
        self.assertEqual(self.detecter(env, ["bash", "ptyxis-agent"]), "wezterm")

    def test_a_graphical_terminal_needs_a_display(self):
        self.assertIsNone(self.detecter({"PTYXIS_VERSION": "50"}))
        self.assertEqual(self.detecter({"TMUX": "/tmp/s,1,0"}), "tmux")

    def test_a_missing_executable_gives_none(self):
        env = {**GRAPHIQUE, "PTYXIS_VERSION": "50"}
        self.assertIsNone(self.detecter(env, which=lambda _n: None))

    def test_ancestors_are_read_without_failing(self):
        self.assertIsInstance(o._ancetres(), list)


class TestCommandes(unittest.TestCase):
    def test_argv_per_terminal(self):
        p = "/srv/essai/depot"
        attendus = {
            "ptyxis": ["ptyxis", "--tab", f"--working-directory={p}"],
            "gnome-terminal": [
                "gnome-terminal",
                "--tab",
                f"--working-directory={p}",
            ],
            "kgx": ["kgx", "--tab", f"--working-directory={p}"],
            "konsole": ["konsole", "--new-tab", "--workdir", p],
            "xfce4-terminal": [
                "xfce4-terminal",
                "--tab",
                f"--working-directory={p}",
            ],
            "tilix": [
                "tilix",
                "--action=app-new-session",
                f"--working-directory={p}",
            ],
            "kitty": ["kitty", "@", "launch", "--type=tab", f"--cwd={p}"],
            "wezterm": ["wezterm", "cli", "spawn", "--cwd", p],
            "tmux": ["tmux", "new-window", "-c", p],
        }
        for terminal, argv in attendus.items():
            with self.subTest(terminal=terminal):
                self.assertEqual(o.argv_onglet(terminal, p), argv)
        # Chaque terminal reconnu a sa commande.
        reconnus = (
            {n for n, _v in o.PAR_VARIABLE_MULTIPLEXEUR}
            | {n for n, _v in o.PAR_VARIABLE_GRAPHIQUE}
            | set(o.PAR_PROCESSUS.values())
        )
        self.assertLessEqual(reconnus, set(attendus))

    def test_a_path_with_spaces_stays_one_argument(self):
        argv = o.argv_onglet("tmux", "/srv/un dossier; rm -rf x")
        self.assertEqual(argv[-1], "/srv/un dossier; rm -rf x")


class TestOuverture(unittest.TestCase):
    def test_one_tab_per_path_through_lancer(self):
        lances, notes = [], []
        terminal, rates = o.ouvrir_onglets(
            ["/a", "/b"],
            terminal="ptyxis",
            lancer=lambda argv: lances.append(argv) or True,
            noter=notes.append,
        )
        self.assertEqual(terminal, "ptyxis")
        self.assertEqual(rates, [])
        self.assertEqual(
            lances,
            [
                ["ptyxis", "--tab", "--working-directory=/a"],
                ["ptyxis", "--tab", "--working-directory=/b"],
            ],
        )
        self.assertEqual(notes, lances)

    def test_a_tab_that_does_not_start_is_returned(self):
        terminal, rates = o.ouvrir_onglets(
            ["/a", "/b"],
            terminal="tmux",
            lancer=lambda argv: argv[-1] != "/b",
        )
        self.assertEqual((terminal, rates), ("tmux", ["/b"]))

    def test_no_terminal_returns_every_path(self):
        lancer = mock.Mock()
        with mock.patch.object(o, "detecter", return_value=None):
            self.assertEqual(o.ouvrir_onglets(["/a"], lancer=lancer), (None, ["/a"]))
        lancer.assert_not_called()

    def test_the_detached_spawn_has_no_shell_and_its_own_session(self):
        with mock.patch.object(o.subprocess, "Popen") as popen:
            self.assertTrue(o._lancer_detache(["tmux", "new-window"]))
        args, kwargs = popen.call_args
        self.assertEqual(args, (["tmux", "new-window"],))
        self.assertTrue(kwargs["start_new_session"])
        self.assertNotIn("shell", kwargs)
        with mock.patch.object(o.subprocess, "Popen", side_effect=OSError):
            self.assertFalse(o._lancer_detache(["absent"]))


if __name__ == "__main__":
    unittest.main()
