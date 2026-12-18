#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le menu Exécution › Déployer › ERPLibre et l'exécuteur qui atteint une cible.

La pose n'appelle jamais le transfert de la configuration IA : les deux
sont découplés, et une pose ratée ne laisse rien croire de prêt. Un chemin
occupé refuse avant l'écran des méthodes, et la méthode « cloner
seulement » ne lance aucun `make`.

Aucun test ne touche l'hôte : `exec_command_live` est une doublure, et
l'exécuteur est éprouvé avec `subprocess.run` remplacé. Les chemins sont
pris sous un répertoire temporaire, et l'alias est INVENTÉ.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
import unittest.mock
from unittest.mock import patch

from script.todo import erplibre_target
from script.todo.todo import TODO
from script.todo.todo_i18n import t

ALIAS = "atelier-nord"


def un_todo():
    todo = TODO()
    todo.execute = unittest.mock.MagicMock()
    return todo


class LaPose(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.absent = os.path.join(self._tmp.name, "el")

    def lancer(self, todo, reponses):
        """Fait tourner `_deploy_erplibre` sur une suite de réponses.

        Rend le nombre de questions posées."""
        pile = iter(reponses)
        posees = []

        def repondre(*a, **k):
            posees.append(a)
            return next(pile)

        with (
            patch("click.prompt", side_effect=repondre),
            patch("script.todo.todo_telemetry.record"),
            patch.object(TODO, "_llm_transfert_poser") as mock_poser,
        ):
            todo._deploy_erplibre()
        mock_poser.assert_not_called()
        return len(posees)

    def test_une_installation_ratee_ne_dit_pas_succes(self):
        """La garde rejouée sort en 3, une pose ratée sort autrement : ni ✅
        ni transfert dans les deux cas."""
        todo = un_todo()
        todo.execute.exec_command_live.return_value = 3
        with patch("builtins.print") as mock_print:
            self.lancer(todo, ["1", self.absent, "1", "master", self.absent])
        todo.execute.exec_command_live.assert_called_once()
        imprime = " ".join(str(c.args[0]) for c in mock_print.call_args_list if c.args)
        self.assertNotIn("✅", imprime)
        self.assertIn("⛔", imprime)

    def test_le_clone_seul_ne_lance_aucun_make(self):
        todo = un_todo()
        todo.execute.exec_command_live.return_value = 0
        self.lancer(todo, ["1", self.absent, "3", "master", self.absent])
        commande = todo.execute.exec_command_live.call_args.args[0]
        self.assertIn("git clone", commande)
        self.assertNotIn("make", commande)

    def test_le_clone_complet_installe(self):
        todo = un_todo()
        todo.execute.exec_command_live.return_value = 0
        self.lancer(todo, ["1", self.absent, "1", "master", self.absent])
        commande = todo.execute.exec_command_live.call_args.args[0]
        self.assertIn(f"make {TODO.ERPLIBRE_ODOO_TARGET}", commande)

    def test_une_pose_reussie_renvoie_a_la_copie_de_la_configuration(self):
        """La configuration IA ne suit pas la pose : une ligne dit où la
        copier, et seulement quand l'installation a eu lieu."""
        renvoi = t(
            "To copy this AI configuration there: Assistant › AI › LLM servers ›"
            " Copy this AI configuration to another installation."
        )
        for methode, attendu in (("1", True), ("3", False)):
            with self.subTest(methode=methode):
                todo = un_todo()
                todo.execute.exec_command_live.return_value = 0
                with patch("builtins.print") as mock_print:
                    self.lancer(
                        todo, ["1", self.absent, methode, "master", self.absent]
                    )
                imprime = [str(c.args[0]) for c in mock_print.call_args_list if c.args]
                self.assertEqual(renvoi in imprime, attendu)

    def test_un_chemin_occupe_refuse_avant_les_methodes(self):
        """Deux questions seulement — la cible et le chemin — puis le
        refus : rien n'est lancé."""
        os.mkdir(self.absent)
        open(os.path.join(self.absent, "note.txt"), "w").close()
        todo = un_todo()
        with patch("builtins.print"):
            posees = self.lancer(todo, ["1", self.absent])
        self.assertEqual(posees, 2)
        todo.execute.exec_command_live.assert_not_called()

    def test_un_chemin_non_retape_ne_lance_rien(self):
        todo = un_todo()
        with patch("builtins.print"):
            self.lancer(todo, ["1", self.absent, "1", "master", "/ailleurs"])
        todo.execute.exec_command_live.assert_not_called()

    def test_l_invite_de_retaper_nomme_ce_qui_se_fera(self):
        """Le clone seul demande le chemin « pour y cloner », la pose
        « pour y installer » : l'invite ne promet pas une installation que
        la méthode ne fait pas."""
        for methode, attendue in (
            ("1", "Type the target path in full to install there:"),
            ("3", "Type the target path in full to clone there:"),
        ):
            with self.subTest(methode=methode):
                todo = un_todo()
                todo.execute.exec_command_live.return_value = 0
                pile = iter(["1", self.absent, methode, "master", self.absent])
                invites = []

                def repondre(*a, **k):
                    invites.append(a[0] if a else "")
                    return next(pile)

                with (
                    patch("click.prompt", side_effect=repondre),
                    patch("script.todo.todo_telemetry.record"),
                    patch("builtins.print"),
                ):
                    todo._deploy_erplibre()
                self.assertEqual(invites[-1], t(attendue))


class LeMenuDeployer(unittest.TestCase):
    def test_un_lance_la_pose(self):
        todo = un_todo()
        with (
            patch.object(TODO, "_deploy_erplibre") as mock_pose,
            patch("click.prompt", side_effect=["1", "0"]),
            patch("script.todo.todo_telemetry.record"),
        ):
            todo.prompt_execute_deploy()
        mock_pose.assert_called_once_with()

    def test_les_ecrans_de_la_pose_se_situent_dans_le_fil(self):
        for methode, miette in (
            ("_deploy_erplibre", "Install ERPLibre"),
            ("_deploy_cible", "Target"),
            ("_deploy_cible_alias", "SSH"),
            ("_deploy_methode", "Method"),
        ):
            with self.subTest(methode):
                self.assertEqual(TODO._MENU_LABELS.get(methode), miette)


class LExecuteur(unittest.TestCase):
    def executer(self, cible, entree="", **effet):
        todo = un_todo()
        fini = subprocess.CompletedProcess([], 0, stdout="sortie", stderr="erreur")
        with patch("subprocess.run", return_value=fini, **effet) as mock_run:
            rendu = todo._cible_executer(cible, "echo bloc", entree)
        return rendu, mock_run

    def test_un_alias_passe_par_ssh_sans_invite(self):
        cible = erplibre_target.Cible("cible-1", ALIAS, "~/erplibre")
        rendu, mock_run = self.executer(cible, entree="charge")
        argv = mock_run.call_args.args[0]
        self.assertEqual(argv[0], "ssh")
        self.assertIn("BatchMode=yes", argv)
        # La commande part en UN SEUL argument, après l'alias.
        self.assertEqual(argv[-2:], [ALIAS, "echo bloc"])
        # La charge arrive sur l'entrée standard, jamais dans un argument.
        self.assertEqual(mock_run.call_args.kwargs["input"], "charge")
        self.assertNotIn("charge", " ".join(argv))
        self.assertEqual(rendu, (0, "sortie", "erreur"))

    def test_une_cible_locale_passe_par_bash(self):
        cible = erplibre_target.Cible("cible-1", "", "~/erplibre")
        _, mock_run = self.executer(cible)
        self.assertEqual(mock_run.call_args.args[0], ["bash", "-c", "echo bloc"])

    def test_un_echec_a_lancer_rend_un_silence(self):
        """255 et une sortie vide : les lecteurs de verdict y lisent MUET."""
        todo = un_todo()
        cible = erplibre_target.Cible("cible-1", ALIAS, "~/erplibre")
        with patch("subprocess.run", side_effect=OSError("absent")):
            code, sortie, _ = todo._cible_executer(cible, "echo bloc")
        self.assertEqual((code, sortie), (255, ""))


if __name__ == "__main__":
    unittest.main()
