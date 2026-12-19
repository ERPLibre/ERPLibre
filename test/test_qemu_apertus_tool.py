#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Apertus en VM : un outil de la phase « before ».

Les étapes d'Apertus sont calculées sur l'hôte par
script/todo/assistant/apertus.py et partent en clair dans la commande
distante : aucune ne lit le checkout de la VM. L'outil se pose donc avant
le clone, et aussi sur une VM en bureau seul, sans ERPLibre.

Ce que ces tests gardent :

- le catalogue déclare Apertus en phase « before », et ses étapes ne
  nomment ni `script/`, ni un venv, ni le répertoire d'ERPLibre ;
- une VM en bureau seul reçoit les étapes d'Apertus, et la ligne des outils
  écartés faute d'installation ne le nomme plus ;
- une VM avec installation les reçoit avant le clone et avant le make, une
  seule fois : la phase « after » ne les porte plus ;
- le bloc se garde comme ses voisins de phase : une étape qui échoue se
  nomme sur une ligne « ⚠ » et laisse passer la suite sous « set -e », et
  une étape qui lit l'entrée standard ne reste pas pendue.
"""

import os
import subprocess
import sys
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo.todo import TODO  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

SAUTE = t("needs the ERPLibre install, skipped:")
MANQUE = f"{t('Apertus (open LLM)')} {t('not installed (see above)')}"


def bash_n(script):
    """« bash -n » : le shell accepte-t-il ce script, sans l'exécuter ?"""
    return subprocess.run(
        ["bash", "-n"],
        input="mstep() { :; }; mdiag() { :; };\n" + script,
        capture_output=True,
        text=True,
    )


def ligne_sautee(cmd):
    """La ligne « exige l'installation ERPLibre, écarté : … » de `cmd`,
    ou « » quand aucun outil n'est écarté."""
    for morceau in cmd.split("; "):
        if SAUTE in morceau:
            return morceau
    return ""


class LeCatalogue(unittest.TestCase):
    def test_apertus_is_a_before_phase_tool(self):
        self.assertEqual("before", TODO._QEMU_VM_TOOLS["apertus"]["phase"])

    def test_its_steps_need_no_checkout(self):
        """Rien du dépôt de la VM : la phase « before » tourne avant le
        clone, et une VM en bureau seul n'en a pas du tout."""
        etapes = TODO.__new__(TODO)._qemu_apertus_steps()
        for motif in (
            "script/",
            ".venv",
            "erplibre",
            "~/git",
            "/opt/erplibre",
            "cd ",
        ):
            with self.subTest(motif=motif):
                self.assertNotIn(motif, etapes)


class LaVmEnBureauSeul(unittest.TestCase):
    """Sans branche : ni clone ni make, seulement le bureau et les outils de
    la phase « before »."""

    def setUp(self):
        self.todo = TODO.__new__(TODO)
        self.etapes = self.todo._qemu_apertus_steps()

    def _cmd(self, tools):
        return self.todo._qemu_erplibre_remote_cmd(
            None, None, False, "gnome", "", "deb", tools
        )

    def test_it_receives_the_apertus_steps(self):
        cmd = self._cmd(("apertus",))
        self.assertIn(self.etapes, cmd)
        self.assertNotIn(SAUTE, cmd)
        self.assertNotIn("git clone", cmd)
        self.assertEqual(0, bash_n(cmd).returncode, bash_n(cmd).stderr)

    def test_apertus_is_no_longer_named_as_skipped(self):
        """Cochée avec un outil qui vit dans le dépôt, la case Apertus est
        honorée ; seul l'autre outil est nommé comme écarté."""
        cmd = self._cmd(("apertus", "mobile"))
        self.assertIn(self.etapes, cmd)
        saute = ligne_sautee(cmd)
        self.assertIn("mobile", saute)
        self.assertNotIn("apertus", saute)


class LInstallationComplete(unittest.TestCase):
    def setUp(self):
        self.todo = TODO.__new__(TODO)
        self.etapes = self.todo._qemu_apertus_steps()

    def test_apertus_runs_before_the_clone_and_the_make(self):
        for prod in (False, True):
            with self.subTest(prod=prod):
                cmd = self.todo._qemu_erplibre_remote_cmd(
                    "develop", None, prod, "gnome", "", "deb", ("apertus",)
                )
                self.assertEqual(1, cmd.count(self.etapes))
                debut = cmd.index(self.etapes)
                # « clone --branch » : le clone du dépôt ERPLibre, et non
                # celui de yay, que le bloc Arch fait plus tôt.
                self.assertLess(debut, cmd.index("clone --branch develop"))
                self.assertLess(debut, cmd.index("make install_os"))
                self.assertEqual(0, bash_n(cmd).returncode, bash_n(cmd).stderr)

    def test_the_after_phase_no_longer_carries_it(self):
        self.assertEqual("", self.todo._qemu_after_remote_cmd(("apertus",)))
        self.assertNotIn(
            self.etapes,
            self.todo._qemu_tools_remote_cmd(("apertus", "mobile"), False, "after"),
        )

    def test_it_comes_after_the_quick_before_phase_tools(self):
        """Le plus long téléchargement de la phase passe en dernier : un
        outil qui échoue vite se voit tôt."""
        cmd = self.todo._qemu_tools_remote_cmd(("apertus", "aidev"), False, "before")
        self.assertLess(
            cmd.index(t("AI coding tools")), cmd.index(t("Apertus (open LLM)"))
        )


class LaGarde(unittest.TestCase):
    """Le bloc rend 0 quoi qu'il arrive : le verdict de la VM reste celui de
    l'installation d'ERPLibre."""

    def _joue(self, etapes, stdin=subprocess.DEVNULL):
        """Joue le bloc de la phase « before » sous « set -e », les étapes
        d'Apertus remplacées par `etapes`, puis « echo suite »."""
        todo = TODO.__new__(TODO)
        with mock.patch.object(TODO, "_qemu_apertus_steps", return_value=etapes):
            bloc = todo._qemu_tools_remote_cmd(("apertus",), False, "before")
        return subprocess.run(
            ["bash", "-c", "set -e; " + bloc + "echo suite"],
            capture_output=True,
            text=True,
            timeout=30,
            stdin=stdin,
        )

    def test_a_failed_step_is_named_and_does_not_stop_the_chain(self):
        res = self._joue("false")
        self.assertEqual(0, res.returncode, res.stderr)
        self.assertIn(MANQUE, res.stdout)
        self.assertTrue(res.stdout.rstrip().endswith("suite"))

    def test_a_successful_run_says_nothing(self):
        res = self._joue("true")
        self.assertEqual(0, res.returncode, res.stderr)
        self.assertNotIn(MANQUE, res.stdout)

    def test_a_question_on_stdin_does_not_hang(self):
        """Une étape qui lit l'entrée standard la trouve vide et échoue
        aussitôt, au lieu d'attendre une réponse qui ne viendra pas : le
        tube passé en entrée reste ouvert, sans rien à lire, pendant tout
        le bloc."""
        lecture, ecriture = os.pipe()
        try:
            res = self._joue("read x", stdin=lecture)
        finally:
            os.close(lecture)
            os.close(ecriture)
        self.assertEqual(0, res.returncode, res.stderr)
        self.assertIn(MANQUE, res.stdout)


if __name__ == "__main__":
    unittest.main()
