#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le sous-menu Entrées/sorties : l'état instantané (pression, disques,
palmarès des processus) avec la vue de toute la machine par sudo et son
repli, puis les outils externes, installés au besoin, et lancés par sudo
seulement après un oui quand ils exigent root.

Les relevés de system_io sont fabriqués et subprocess.run note chaque argv
sans rien lancer : un test ne lit rien de la machine qui le lance.
"""

import ast
import contextlib
import hashlib
import inspect
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import system_cpu as scpu  # noqa: E402
from script.todo import system_fd as sfd  # noqa: E402
from script.todo import system_io as sio  # noqa: E402
from script.todo import system_io_menu as sim  # noqa: E402
from script.todo import system_menu, todo_i18n  # noqa: E402

_PILE = contextlib.ExitStack()

MOI = 1000

# Le programme que la vue sudo montre et dont elle donne l'empreinte.
PROGRAMME = "import json, os, sys, time\n\n\ndef releve():\n    return {}\n"

PSI = {
    "some": {"avg10": 1.25, "avg60": 0.5, "avg300": 0.1, "total": 123},
    "full": {"avg10": 0.75, "avg60": 0.25, "avg300": 0.0, "total": 45},
}


def disque(nom, lus, ecrits, entier, genre):
    return {
        "nom": nom,
        "lus_secteurs": lus,
        "ecrits_secteurs": ecrits,
        "entier": entier,
        "genre": genre,
    }


def releve_fabrique(secondes=5.0, illisibles=0):
    """Deux échantillons séparés de 5 s : vda lit 1 Mio/s ; sa partition
    vda1, le dm-0 posé dessus, loop0 et zram0 bougent aussi et ne
    s'additionnent jamais. « appli » lit le plus, « demon » écrit le
    plus."""
    avant = [
        disque("vda", 0, 0, True, "disque"),
        disque("vda1", 0, 0, False, "partition"),
        disque("dm-0", 0, 0, False, "dm"),
        disque("loop0", 0, 0, False, "loop"),
        disque("zram0", 0, 0, False, "zram"),
    ]
    # 10240 secteurs de 512 o en 5 s : 1 Mio/s.
    apres = [
        disque("vda", 10240, 5120, True, "disque"),
        disque("vda1", 10240, 5120, False, "partition"),
        disque("dm-0", 10240, 5120, False, "dm"),
        disque("loop0", 2048, 0, False, "loop"),
        disque("zram0", 0, 4096, False, "zram"),
    ]
    return {
        "avant": {
            "processus": {
                4242: ("appli", 0, 0),
                4243: ("demon", 0, 0),
                4244: ("outil", 0, 0),
            },
            "illisibles": illisibles,
        },
        "apres": {
            "processus": {
                4242: ("appli", 50 * 2**20, 5 * 2**20),
                4243: ("demon", 5 * 2**20, 25 * 2**20),
                4244: ("outil", 0, 0),
            },
            "illisibles": illisibles,
        },
        "disques_avant": avant,
        "disques_apres": apres,
        "secondes": secondes,
    }


def setUpModule():
    global _PILE
    with contextlib.ExitStack() as pile:
        pile.callback(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "fr"
        _PILE = pile.pop_all()


def tearDownModule():
    _PILE.close()


class Banc(unittest.TestCase):
    """Un TODO sans __init__, print et input captés, les relevés de
    system_io remplacés, et un subprocess.run qui note chaque appel."""

    def setUp(self):
        from script.todo.todo import TODO

        self.TODO = TODO
        self.todo = TODO.__new__(TODO)
        self.todo.execute = mock.Mock()
        self.vus = []
        self.lances = []
        self.codes = {}
        self.chemins = {"pidstat": "/usr/bin/pidstat"}
        for patch in (
            mock.patch(
                "builtins.print",
                side_effect=lambda *a, **k: self.vus.append(" ".join(map(str, a))),
            ),
            mock.patch("subprocess.run", side_effect=self._run),
            mock.patch(
                "subprocess.Popen",
                side_effect=AssertionError("subprocess.Popen inattendu"),
            ),
            mock.patch("shutil.which", side_effect=self._which),
            mock.patch("os.getuid", return_value=MOI),
            mock.patch("os.geteuid", return_value=MOI),
            mock.patch("script.todo.todo_telemetry.record", return_value=None),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.pression = self.patcher(sio, "pression", return_value=PSI)
        self.releve = self.patcher(sio, "releve", return_value=releve_fabrique())
        self.lecture_sudo = self.patcher(
            sio, "lecture_sudo", side_effect=AssertionError("sudo inattendu")
        )
        # releve est remplacé : inspect ne recopierait pas sa source.
        self.patcher(sio, "code_sudo", return_value=PROGRAMME)
        self.hidepid = self.patcher(sfd, "hidepid", return_value=False)
        # Les chemins fabriqués n'existent pas : leur examen est simulé.
        self.refus_racine = self.patcher(sio, "refus_racine", return_value=None)
        self.gestion = self.patcher(scpu, "gestionnaire", return_value="pacman")
        self.plan = self.patcher(
            scpu,
            "plan_installation",
            side_effect=lambda nom, *a, paquets=None, **k: [
                [
                    "sudo",
                    "pacman",
                    "-S",
                    (paquets or scpu.PAQUETS)[nom]["pacman"],
                ]
            ],
        )

    def _run(self, argv, *a, **kw):
        self.lances.append(list(argv))
        return subprocess.CompletedProcess(argv, self.codes.get(tuple(argv), 0))

    def _which(self, nom, path=None):
        """Le chemin de `nom` d'après self.chemins ; un chemin sous sbin
        n'est trouvé que si `path` le cherche, comme pour un compte dont le
        PATH n'a pas /usr/sbin."""
        chemin = self.chemins.get(nom)
        if chemin and "/sbin/" in chemin:
            return chemin if path and "/usr/sbin" in path else None
        return chemin

    def patcher(self, cible, nom, **kw):
        p = mock.patch.object(cible, nom, **kw)
        objet = p.start()
        self.addCleanup(p.stop)
        return objet

    def lancer(self, methode, reponses, *args, **kw):
        with mock.patch("builtins.input", side_effect=list(reponses)):
            return getattr(self.todo, methode)(*args, **kw)

    def texte(self):
        return "\n".join(self.vus)


class TestLaNavigation(Banc):
    def test_entry_11_opens_io(self):
        with (
            mock.patch.object(self.TODO, "_system_io") as io,
            mock.patch("click.prompt", side_effect=["11", "0"]),
        ):
            self.todo.prompt_execute_system()
        io.assert_called_once_with()

    def test_system_menu_lists_io_eleventh(self):
        with mock.patch("click.prompt", side_effect=["0"]) as invite:
            self.todo.prompt_execute_system()
        texte = invite.call_args.args[0]
        self.assertIn("[10] 📂 Descripteurs de fichiers", texte)
        self.assertIn("[11] 📈 Entrées/sorties (IO)", texte)
        self.assertIn("[12] 💥 Plantages (coredumps)", texte)
        self.assertIn("[13] 📜 Journaux", texte)
        self.assertLess(texte.index("[11] "), texte.index("── Incidents"))

    def test_crashes_and_journals_follow(self):
        for touche, methode in (
            ("12", "_system_crash"),
            ("13", "_system_journal"),
        ):
            with (
                self.subTest(touche=touche),
                mock.patch.object(self.TODO, methode) as action,
                mock.patch("click.prompt", side_effect=[touche, "0"]),
            ):
                self.todo.prompt_execute_system()
            action.assert_called_once_with()

    def test_each_submenu_entry_calls_its_action(self):
        for touche, methode in (
            ("1", "_system_io_etat"),
            ("2", "_system_io_outils"),
        ):
            with (
                self.subTest(touche=touche),
                mock.patch.object(self.TODO, methode) as action,
                mock.patch("click.prompt", side_effect=[touche, "0"]),
            ):
                self.todo._system_io()
            action.assert_called_once_with()

    def test_breadcrumb_and_unknown_entry(self):
        with mock.patch("click.prompt", side_effect=["9", "0"]) as invite:
            self.todo._system_io()
        self.assertIn("Input/output", invite.call_args.args[0])
        self.assertIn("[2] ", invite.call_args.args[0])
        self.assertNotIn("[3] ", invite.call_args.args[0])
        self.assertIn("Commande non trouvée !", self.texte())


class TestLesLignes(unittest.TestCase):
    def lignes(self, psi=PSI, releve=None, sudo=False, hidepid=False):
        return "\n".join(
            sim.lignes_etat(psi, releve or releve_fabrique(), sudo, hidepid)
        )

    def test_pressure_shows_the_three_averages(self):
        texte = self.lignes()
        self.assertIn("1.25 %", texte)
        self.assertIn("0.75 %", texte)
        self.assertIn("some", texte)
        self.assertIn("full", texte)

    def test_psi_absent_is_said(self):
        texte = self.lignes(psi=None)
        self.assertIn("pression d'IO n'est pas disponible", texte)
        self.assertIn("vda", texte)

    def test_total_adds_whole_disks_only(self):
        lignes = sim.lignes_etat(PSI, releve_fabrique(), False, False)
        total = next(x for x in lignes if x.strip().startswith("Total"))
        # vda seul : 1 Mio/s lus, 512 Kio/s écrits. Avec vda1 et dm-0, ce
        # serait 3 Mio/s.
        self.assertIn("1.0 Mio/s", total)
        self.assertIn("512.0 Kio/s", total)
        texte = "\n".join(lignes)
        autres = texte.index("jamais additionnés")
        for nom in ("vda1", "dm-0", "loop0", "zram0"):
            self.assertGreater(texte.index(nom), autres, nom)
        self.assertLess(texte.index(" vda "), autres)

    def test_top_readers_and_writers(self):
        lignes = sim.lignes_etat(PSI, releve_fabrique(), False, False)
        texte = "\n".join(lignes)
        lecteurs = texte.index("lisent le plus")
        ecrivains = texte.index("écrivent le plus")
        self.assertLess(lecteurs, ecrivains)
        # appli lit 10 Mio/s, demon 1 Mio/s ; demon écrit 5 Mio/s.
        bloc_l = texte[lecteurs:ecrivains]
        self.assertLess(bloc_l.index("appli"), bloc_l.index("demon"))
        self.assertIn("10.0 Mio/s", bloc_l)
        bloc_e = texte[ecrivains:]
        self.assertLess(bloc_e.index("demon"), bloc_e.index("appli"))
        self.assertNotIn("outil", texte)

    def test_equivalent_names_the_files(self):
        texte = self.lignes()
        self.assertIn("Équivalent :", texte)
        self.assertIn("cat /proc/pressure/io", texte)
        self.assertIn("cat /proc/4242/io", texte)

    def test_unreadable_scope_and_hidepid(self):
        texte = self.lignes(releve=releve_fabrique(illisibles=7), hidepid=True)
        self.assertIn("7 processus illisibles", texte)
        self.assertIn("hidepid", texte)
        self.assertIn("de ce compte", texte)
        self.assertIn("toute la machine", self.lignes(sudo=True))

    def test_idle_machine(self):
        r = releve_fabrique()
        r["apres"] = r["avant"]
        texte = self.lignes(releve=r)
        self.assertIn("Aucun processus n'a lu", texte)
        self.assertIn("Aucun processus n'a écrit", texte)

    def test_names_cannot_write_to_the_terminal(self):
        r = releve_fabrique()
        r["avant"]["processus"][4242] = ("a\x1b[2Jb", 0, 0)
        r["apres"]["processus"][4242] = ("a\x1b[2Jb", 2**20, 0)
        self.assertNotIn("\x1b", self.lignes(releve=r))


class TestLEtat(Banc):
    def test_default_interval_and_account_view(self):
        self.lancer("_system_io_etat", ["", "n"])
        self.releve.assert_called_once_with(secondes=5, uid=MOI)
        self.lecture_sudo.assert_not_called()
        self.assertIn("1.0 Mio/s", self.texte())
        self.assertEqual(self.lances, [])

    def test_interval_is_bounded_from_1_to_60(self):
        self.lancer("_system_io_etat", ["60", "n"])
        self.releve.assert_called_once_with(secondes=60, uid=MOI)
        for saisie in ("0", "61", "abc", "²"):
            with self.subTest(saisie=saisie):
                self.releve.reset_mock()
                self.lancer("_system_io_etat", [saisie])
                self.releve.assert_not_called()

    def test_command_and_digest_are_shown_before_the_question(self):
        invites = []

        def repondre(invite):
            invites.append((invite, self.texte()))
            return "" if len(invites) == 1 else "n"

        with mock.patch("builtins.input", side_effect=repondre):
            self.todo._system_io_etat()
        invite, avant = invites[1]
        self.assertIn("sudo", invite)
        self.assertIn("Va exécuter :", avant)
        self.assertIn("sudo -v ; sudo -n -- python3 -I - 5 /proc /sys", avant)
        self.assertIn(hashlib.sha256(PROGRAMME.encode()).hexdigest(), avant)

    def test_v_shows_the_program_then_asks_again(self):
        self.lancer("_system_io_etat", ["", "v", "n"])
        self.assertIn("│ def releve():", self.texte())
        self.releve.assert_called_once()

    def test_sudo_view_is_used_when_given(self):
        self.lecture_sudo.side_effect = None
        self.lecture_sudo.return_value = dict(releve_fabrique(), sudo=True)
        self.lancer("_system_io_etat", ["7", "o"])
        self.lecture_sudo.assert_called_once_with(secondes=7)
        self.releve.assert_not_called()
        self.assertIn("toute la machine", self.texte())

    def test_sudo_refused_falls_back_to_account_view(self):
        self.lecture_sudo.side_effect = None
        self.lecture_sudo.return_value = None
        self.lancer("_system_io_etat", ["", "o"])
        self.releve.assert_called_once_with(secondes=5, uid=MOI)
        self.assertIn("sudo a échoué", self.texte())
        self.assertIn("de ce compte", self.texte())

    def test_sudo_trace_is_shown_then_account_view(self):
        self.lecture_sudo.side_effect = sfd.ErreurSudo(
            "Traceback (most recent call last):\n  ValueError: \x1b[2J"
        )
        self.lancer("_system_io_etat", ["", "o"])
        self.assertIn("Traceback", self.texte())
        self.assertNotIn("\x1b", self.texte())
        self.releve.assert_called_once_with(secondes=5, uid=MOI)

    def test_eof_or_ctrl_c_at_a_question_measures_nothing(self):
        for reponses in (
            [KeyboardInterrupt],
            [EOFError],
            ["", KeyboardInterrupt],
            ["", EOFError],
        ):
            with self.subTest(reponses=reponses):
                self.releve.reset_mock()
                self.lancer("_system_io_etat", reponses)
                self.releve.assert_not_called()

    def test_ctrl_c_during_the_measure_shows_nothing(self):
        self.releve.side_effect = KeyboardInterrupt
        self.lancer("_system_io_etat", ["", "n"])
        self.assertIn("Mesure interrompue", self.texte())
        self.assertNotIn("Mio/s", self.texte())

    def test_measured_interval_is_used(self):
        self.releve.return_value = releve_fabrique(secondes=10.0)
        self.lancer("_system_io_etat", ["", "n"])
        # Les mêmes compteurs sur 10 s : 512 Kio/s lus sur vda.
        self.assertIn("512.0 Kio/s", self.texte())


class TestLesOutils(Banc):
    def outils(self, reponses):
        self.lancer("_system_io_outils", reponses)
        return self.lances

    def test_each_tool_is_listed_with_its_state(self):
        self.chemins["iotop"] = "/usr/sbin/iotop"
        self.outils([""])
        texte = self.texte()
        for nom, _ in sio.OUTILS:
            self.assertIn(nom, texte)
        self.assertIn("✓ /usr/bin/pidstat", texte)
        self.assertIn("✓ /usr/sbin/iotop", texte)
        self.assertIn("installable", texte)
        self.assertEqual(texte.count("exige root"), len(sio.RACINE))
        self.assertEqual(self.lances, [])

    def test_an_installed_tool_runs_with_its_arguments(self):
        lances = self.outils(["3"])
        self.assertEqual(lances, [["/usr/bin/pidstat", "-d", "1"]])
        self.assertIn("Va exécuter : /usr/bin/pidstat -d 1", self.texte())

    def test_a_missing_tool_is_installed_only_after_a_yes(self):
        self.assertEqual(self.outils(["4", "n"]), [])
        self.assertIn("sudo pacman -S sysstat", self.texte())
        self.plan.assert_called_with("iostat", paquets=sio.PAQUETS)

    def test_installed_then_launched(self):
        def installer(argv, *a, **kw):
            self.chemins["btop"] = "/usr/bin/btop"
            return self._run(argv)

        with mock.patch("subprocess.run", side_effect=installer):
            lances = self.outils(["5", "o"])
        self.assertEqual(lances, [["sudo", "pacman", "-S", "btop"], ["/usr/bin/btop"]])

    def test_a_failed_install_launches_nothing(self):
        self.codes[("sudo", "pacman", "-S", "btop")] = 1
        self.assertEqual(self.outils(["5", "o"]), [["sudo", "pacman", "-S", "btop"]])
        self.assertIn("L'installation a échoué", self.texte())

    def test_root_tool_runs_through_sudo_after_a_yes(self):
        self.chemins["iotop-c"] = "/usr/sbin/iotop-c"
        invites = []

        def repondre(invite):
            invites.append((invite, self.texte()))
            return "1" if len(invites) == 1 else "o"

        with mock.patch("builtins.input", side_effect=repondre):
            self.todo._system_io_outils()
        invite, avant = invites[-1]
        self.assertIn("root", invite)
        self.assertIn("sudo", invite)
        self.assertIn("Va exécuter : sudo -v ; sudo -n -- /usr/sbin/iotop-c -o", avant)
        self.assertEqual(
            self.lances,
            [["sudo", "-v"], ["sudo", "-n", "--", "/usr/sbin/iotop-c", "-o"]],
        )

    def test_the_question_names_an_interactive_interface_as_root(self):
        self.chemins["iotop"] = "/usr/sbin/iotop"
        invites = []

        def repondre(invite):
            invites.append(invite)
            return "2" if len(invites) == 1 else "n"

        with mock.patch("builtins.input", side_effect=repondre):
            self.todo._system_io_outils()
        self.assertIn("interface interactive en root", invites[-1])
        self.refus_racine.assert_called_once_with("/usr/sbin/iotop")

    def test_an_unsafe_root_tool_is_refused_before_the_question(self):
        self.chemins["iotop"] = "/usr/sbin/iotop"
        for code, mot in (
            ("not-root", "n'appartient pas à root"),
            ("writable", "peut être modifié"),
            ("unreadable", "ne se lit pas"),
        ):
            with self.subTest(code=code):
                self.vus.clear()
                self.refus_racine.return_value = (code, "/usr/sbin")
                self.assertEqual(self.outils(["2"]), [])
                self.assertIn("/usr/sbin", self.texte())
                self.assertIn(mot, self.texte())
                self.assertNotIn("Va exécuter", self.texte())

    def test_an_unsafe_root_tool_is_refused_even_as_root(self):
        self.chemins["iotop"] = "/usr/sbin/iotop"
        self.refus_racine.return_value = ("writable", "/usr/sbin/iotop")
        with mock.patch("os.geteuid", return_value=0):
            self.assertEqual(self.outils(["2"]), [])

    def test_ctrl_c_goes_to_the_root_tool_then_comes_back(self):
        self.chemins["iotop"] = "/usr/sbin/iotop"
        pendant = []

        def run(argv, *a, **kw):
            pendant.append(signal.getsignal(signal.SIGINT))
            return self._run(argv)

        avant = signal.getsignal(signal.SIGINT)
        with mock.patch("subprocess.run", side_effect=run):
            self.outils(["2", "o"])
        self.assertIs(pendant[-1], sim._sans_signal)
        self.assertIsNot(pendant[0], sim._sans_signal)
        self.assertIs(signal.getsignal(signal.SIGINT), avant)

    def test_root_tool_declined_or_interrupted_runs_nothing(self):
        self.chemins["iotop"] = "/usr/sbin/iotop"
        for reponse in ("n", "", KeyboardInterrupt, EOFError):
            with self.subTest(reponse=reponse):
                self.lances.clear()
                self.assertEqual(self.outils(["2", reponse]), [])

    def test_sudo_refused_runs_nothing_more(self):
        self.chemins["iotop"] = "/usr/sbin/iotop"
        self.codes[("sudo", "-v")] = 1
        self.assertEqual(self.outils(["2", "o"]), [["sudo", "-v"]])
        self.assertIn("sudo a échoué", self.texte())

    def test_root_tool_as_root_needs_no_sudo(self):
        self.chemins["iotop"] = "/usr/sbin/iotop"
        with mock.patch("os.geteuid", return_value=0):
            self.assertEqual(self.outils(["2"]), [["/usr/sbin/iotop", "-o"]])

    def test_nixos_runs_in_a_nix_shell(self):
        self.gestion.return_value = "nix"
        lances = self.outils(["4"])
        self.assertEqual(lances[0][:3], ["nix-shell", "-p", "sysstat"])
        self.assertIn("iostat -x 1", lances[0][-1])

    def test_nixos_root_tool_asks_then_uses_sudo_inside(self):
        self.gestion.return_value = "nix"
        lances = self.outils(["1", "o"])
        self.assertEqual(lances[0], ["sudo", "-v"])
        self.assertEqual(lances[1][:3], ["nix-shell", "-p", "iotop-c"])
        self.assertIn("sudo -n --", lances[1][-1])

    def test_invalid_choices_run_nothing(self):
        for reponse in ("", "0", "6", "x", KeyboardInterrupt, EOFError):
            with self.subTest(reponse=reponse):
                self.lances.clear()
                self.assertEqual(self.outils([reponse]), [])

    def test_ctrl_c_at_the_install_question(self):
        for coupure in (KeyboardInterrupt, EOFError):
            with self.subTest(coupure=coupure.__name__):
                self.assertEqual(self.outils(["5", coupure]), [])

    def test_ctrl_c_inside_a_tool_returns_to_the_menu(self):
        with mock.patch("subprocess.run", side_effect=KeyboardInterrupt):
            self.outils(["3"])
        self.assertIn("Va exécuter :", self.texte())


class TestLeCheminDUnOutilRoot(unittest.TestCase):
    """Sans shutil.which simulé : un faux outil dans un dossier du compte,
    placé en tête du PATH, n'est jamais retenu pour root."""

    def test_a_fake_root_tool_first_in_the_path_is_never_found(self):
        with tempfile.TemporaryDirectory() as dossier:
            for nom in sorted(sio.RACINE):
                chemin = os.path.join(dossier, nom)
                with open(chemin, "w", encoding="utf-8") as fh:
                    fh.write("#!/bin/sh\nexit 0\n")
                os.chmod(chemin, 0o755)
            path = dossier + os.pathsep + os.environ.get("PATH", "")
            with mock.patch.dict(os.environ, {"PATH": path}):
                for nom in sorted(sio.RACINE):
                    with self.subTest(nom=nom):
                        trouve = sim.chemin_outil(nom)
                        self.assertFalse(
                            trouve and trouve.startswith(dossier + os.sep),
                            trouve,
                        )
                # Un outil ordinaire suit le PATH du compte.
                faux = os.path.join(dossier, "btop")
                with open(faux, "w", encoding="utf-8") as fh:
                    fh.write("#!/bin/sh\nexit 0\n")
                os.chmod(faux, 0o755)
                self.assertEqual(sim.chemin_outil("btop"), faux)


class TestLInstallateurCommun(Banc):
    def test_cpu_installer_goes_through_the_common_one(self):
        with mock.patch.object(
            self.TODO, "_installer_outil", return_value=True
        ) as commun:
            self.assertTrue(self.todo._system_cpu_installer("htop"))
        commun.assert_called_once_with("htop", [["sudo", "pacman", "-S", "htop"]])


# La vraie plan_installation, prise avant que Banc ne la remplace.
_PLAN_REEL = scpu.plan_installation


class TestLePlanDInstallation(unittest.TestCase):
    def test_it_takes_another_package_table(self):
        with (
            mock.patch.object(scpu, "gestionnaire", return_value="apt"),
            mock.patch.object(scpu, "systeme", return_value=("debian", {"debian"})),
        ):
            plan = _PLAN_REEL("pidstat", paquets=sio.PAQUETS)
            cpu = _PLAN_REEL("htop")
        self.assertEqual(plan[0], ["sudo", "apt-get", "update"])
        self.assertEqual(plan[-1][-1], "sysstat")
        self.assertEqual(cpu[-1][-1], "htop")


class TestLesTraductions(unittest.TestCase):
    def test_every_message_is_translated(self):
        cles = []
        for objet in (sim, system_menu.SystemMenuMixin._installer_outil):
            arbre = ast.parse(textwrap.dedent(inspect.getsource(objet)))
            cles += [
                n.args[0].value
                for n in ast.walk(arbre)
                if isinstance(n, ast.Call)
                and getattr(n.func, "id", None) == "t"
                and n.args
                and isinstance(n.args[0], ast.Constant)
            ]
        self.assertGreater(len(cles), 20)
        for cle in cles + ["Input/output (IO)"] + list(sim.REFUS_RACINE.values()):
            self.assertIn(cle, todo_i18n.TRANSLATIONS, cle)
            self.assertEqual(set(todo_i18n.TRANSLATIONS[cle]), {"fr", "en"}, cle)


if __name__ == "__main__":
    unittest.main()
