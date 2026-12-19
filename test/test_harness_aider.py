#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'adaptateur d'Aider : ses lignes de commande et son historique."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from script.todo.assistant.harness import aider as A  # noqa: E402


class LesLignesDeCommande(unittest.TestCase):
    def test_tout_lancement_laisse_les_commits_a_l_operateur(self):
        for argv in (
            A.argv_lancer("aider"),
            A.argv_question("aider", "/chemin-invente/question.txt"),
        ):
            with self.subTest(argv=argv):
                self.assertIn("--no-auto-commits", argv)
                self.assertIn("--git-commit-verify", argv)
                self.assertIn("--no-check-update", argv)
                self.assertIn("--no-analytics", argv)

    def test_une_question_ne_modifie_rien_et_ne_recharge_rien(self):
        argv = A.argv_question("aider", "/chemin-invente/question.txt")
        self.assertEqual(["--chat-mode", "ask"], argv[argv.index("--chat-mode") :][:2])
        self.assertIn("--no-restore-chat-history", argv)
        self.assertEqual(
            "/chemin-invente/question.txt", argv[argv.index("--message-file") + 1]
        )
        self.assertNotIn("--message", argv)

    def test_la_question_part_par_un_fichier_prive_retire_apres(self):
        """Une ligne de commande se lit dans /proc par tout compte de la
        machine : la question n'y paraît jamais."""
        with tempfile.TemporaryDirectory() as dossier:
            with A.question_en_fichier("question inventée ?", dossier=dossier) as f:
                self.assertEqual(0o600, os.stat(f).st_mode & 0o777)
                with open(f, encoding="utf-8") as fichier:
                    self.assertEqual("question inventée ?", fichier.read())
                self.assertNotIn("question inventée ?", A.argv_question("aider", f))
            self.assertFalse(os.path.exists(f))

    def test_le_fichier_part_meme_sur_une_interruption(self):
        with tempfile.TemporaryDirectory() as dossier:
            with self.assertRaises(KeyboardInterrupt):
                with A.question_en_fichier("q", dossier=dossier) as f:
                    raise KeyboardInterrupt
            self.assertFalse(os.path.exists(f))

    def test_le_branchement_route_le_modele_vers_la_base(self):
        arguments, env = A.branchement("http://192.0.2.7:8000/v1", "qwen")
        self.assertEqual(
            "http://192.0.2.7:8000/v1",
            arguments[arguments.index("--openai-api-base") + 1],
        )
        self.assertEqual("openai/qwen", arguments[arguments.index("--model") + 1])
        argv = A.argv_lancer("aider", arguments)
        self.assertEqual(arguments, argv[-len(arguments) :])

    def test_la_cle_passe_par_l_environnement_jamais_par_argv(self):
        arguments, env = A.branchement("http://192.0.2.7:8000/v1", "qwen", "secret-x")
        self.assertEqual(
            {"OPENAI_API_KEY": "secret-x", "AIDER_OPENAI_API_KEY": "secret-x"}, env
        )
        self.assertNotIn("secret-x", A.argv_lancer("aider", arguments))
        self.assertNotIn("--openai-api-key", arguments)

    def test_sans_cle_une_valeur_remplace_celle_de_l_environnement(self):
        """LiteLLM refuse `openai/` sans clé, et une vraie clé n'a pas à
        partir vers un serveur local. `AIDER_OPENAI_API_KEY` l'emporte sur
        une clé que `~/.env` reposerait après le démarrage."""
        _, env = A.branchement("http://192.0.2.7:8000/v1", "qwen")
        self.assertEqual(
            {"OPENAI_API_KEY": A.CLE_VIDE, "AIDER_OPENAI_API_KEY": A.CLE_VIDE}, env
        )


class LHistorique(unittest.TestCase):
    def test_absent_rend_none(self):
        with tempfile.TemporaryDirectory() as depot:
            self.assertIsNone(A.historique(depot))

    def test_rend_le_chemin_la_taille_et_les_dernieres_lignes(self):
        with tempfile.TemporaryDirectory() as depot:
            chemin = os.path.join(depot, A.HISTORIQUE)
            with open(chemin, "w", encoding="utf-8") as fichier:
                fichier.write("\n".join(f"ligne {n}" for n in range(100)))
            lu, taille, lignes = A.historique(depot, lignes=3)
            self.assertEqual(chemin, lu)
            self.assertEqual(os.path.getsize(chemin), taille)
            self.assertEqual(["ligne 97", "ligne 98", "ligne 99"], lignes)


if __name__ == "__main__":
    unittest.main()
