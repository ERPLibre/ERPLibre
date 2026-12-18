#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Ce que la configuration IA d'ici devient chez une autre installation.

La charge des serveurs voyage sur l'entrée standard, jamais dans un
argument ; les commandes Claude Code se posent depuis le checkout de la
cible ; un tilde de tête n'est jamais cité.

Les valeurs sont INVENTÉES, comme `.claude/rules/04-code-conventions.md`
l'exige, et vérifiées absentes du reste du dépôt.
"""

import os
import subprocess
import sys
import unittest

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

from script.todo.assistant import transfert  # noqa: E402

CHEMIN = "/srv/fonderie/erplibre"


class LeTilde(unittest.TestCase):
    def test_aucun_bloc_ne_cite_le_tilde_de_tete(self):
        """Citer le tilde le prive de son sens : l'écriture atterrirait dans
        un répertoire NOMMÉ « ~ », hors de l'arbre visé."""
        blocs = (
            transfert.bloc_ecrire_config("~/erplibre", ["assistant"]),
            transfert.bloc_commandes_claude("~/erplibre", (("c", "t.md"),)),
        )
        for bloc in blocs:
            with self.subTest(bloc[:40]):
                self.assertNotIn("'~", bloc)
                self.assertIn('"$HOME"', bloc)


class LeTransfert(unittest.TestCase):
    def test_la_charge_passe_par_l_entree_standard(self):
        """Elle porte des adresses, et une ligne de commande se lit dans un
        journal comme dans la table des processus."""
        bloc = transfert.bloc_ecrire_config(CHEMIN, ["assistant", "servers"])
        self.assertIn("sys.stdin", bloc)
        self.assertIn("set_config_value", bloc)

    def test_l_ecriture_passe_par_le_seul_ecrivain_autorise(self):
        """`set_config_value` vise le seul des trois fichiers fusionnés qui
        soit gitignored, crée son répertoire en 0700 et écrit atomiquement.
        Un « > » de shell ferait les trois autrement."""
        bloc = transfert.bloc_ecrire_config(CHEMIN, ["assistant", "servers"])
        self.assertIn("ConfigFile", bloc)
        self.assertNotIn("todo_override.json", bloc)

    def test_les_copies_de_commandes_sont_chainees_par_et(self):
        """Chaîné par point-virgule, le bloc rend le code du DERNIER `cp`
        seul : un échec au milieu se rapporterait comme un succès, et le
        menu n'inspecte que le code de retour."""
        bloc = transfert.bloc_commandes_claude(
            CHEMIN, (("commit", "a.md"), ("plan", "b.md"))
        )
        self.assertNotIn("; cp", bloc)
        self.assertIn("&& cp", bloc)

    def test_un_cp_rate_fait_echouer_le_bloc_entier(self):
        bloc = transfert.bloc_commandes_claude(
            "/chemin/qui/n/existe/pas", (("commit", "a.md"), ("plan", "b.md"))
        )
        import tempfile

        with tempfile.TemporaryDirectory() as home:
            # HOME détourné : le bloc commence par « mkdir -p
            # ~/.claude/commands », qui créerait le répertoire dans le vrai
            # compte de qui lance la suite.
            res = subprocess.run(
                ["bash", "-c", bloc],
                capture_output=True,
                text=True,
                env=dict(os.environ, HOME=home),
            )
        self.assertNotEqual(res.returncode, 0)

    def test_les_commandes_claude_viennent_du_checkout_de_la_cible(self):
        """Rien de `~/.claude` d'ici ne part : les gabarits d'ici portent le
        nom et le courriel de l'opérateur d'ici, déjà substitués."""
        bloc = transfert.bloc_commandes_claude(
            CHEMIN, (("commit", "template_claude_commands_commit.md"),)
        )
        # La SOURCE est sous le checkout de la cible, la DESTINATION sous le
        # compte de la cible. Aucun chemin ne part de la machine d'ici.
        self.assertIn(f"{CHEMIN}/conf/template_claude_commands_commit.md", bloc)
        self.assertIn("~/.claude/commands/commit.md", bloc)
        self.assertLess(bloc.index(CHEMIN), bloc.index("~/.claude/commands/commit.md"))

    def test_un_nom_de_commande_douteux_est_ecarte(self):
        """La destination laisse le tilde hors des guillemets pour que le
        shell le développe : ce qui n'est pas cité doit être sûr par
        construction."""
        bloc = transfert.bloc_commandes_claude(CHEMIN, (("; rm -rf ~", "gabarit.md"),))
        self.assertNotIn("rm -rf", bloc)

    def test_la_charge_des_serveurs_ne_porte_pas_de_poignee(self):
        """La poignée se rattribue au chargement : un rang figé survivrait à
        la suppression d'un voisin."""
        from script.todo.assistant import servers

        serveur = servers.Server(
            handle="server-3",
            label="Atelier",
            host="cinabre.invalid",
            port=11434,
            software="ollama",
            model="",
            hosting="lan",
            secret_ref="",
        )
        charge = transfert.payload_serveurs([serveur])
        self.assertNotIn("handle", charge[0])
        self.assertEqual(charge[0]["host"], "cinabre.invalid")


if __name__ == "__main__":
    unittest.main()
