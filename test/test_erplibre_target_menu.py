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
            "To copy this AI configuration there: Assistant › IA › LLM › [7] {label}"
        ).format(label=t("Copy this AI configuration to another installation"))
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

    def test_le_renvoi_suit_le_fil_et_l_entree_sept_du_menu_llm(self):
        """Le renvoi nomme le fil d'Ariane que le CLI affiche et le libellé
        EXACT de l'entrée [7] du menu LLM, dans les deux langues : ce que
        l'écran dit de chercher est ce que le menu montre."""
        fil = " › ".join(
            TODO._MENU_LABELS[m]
            for m in ("prompt_assistant", "prompt_assistant_ia", "prompt_assistant_llm")
        )
        cible = erplibre_target.Cible("cible-1", "", self.absent)
        for langue in ("fr", "en"):
            with (
                self.subTest(langue),
                patch("script.todo.todo_i18n.get_lang", return_value=langue),
            ):
                ecrans = []

                def lire_menu(texte, *a, **k):
                    ecrans.append(texte)
                    return "0"

                with (
                    patch("script.todo.assistant.fingerprint.collect", return_value={}),
                    patch("script.todo.assistant.servers.load", return_value=[]),
                    patch("click.prompt", side_effect=lire_menu),
                    patch("script.todo.todo_telemetry.record"),
                    patch("builtins.print"),
                ):
                    un_todo().prompt_assistant_llm()
                sept = [l for l in ecrans[0].splitlines() if l.startswith("[7] ")]
                self.assertEqual(len(sept), 1)
                with patch("builtins.print") as mock_print:
                    un_todo()._deploy_fini(cible)
                derniere = str(mock_print.call_args_list[-1].args[0])
                self.assertTrue(derniere.endswith(f"{fil} › {sept[0]}"), derniere)

    def test_le_succes_nomme_le_lieu_et_non_la_poignee(self):
        """L'écran dit où la pose a eu lieu — « alias:chemin » ou le chemin
        —, jamais la poignée interne ni son « local » non traduit."""
        for alias, attendu in (
            ("", f"✅ {self.absent}"),
            (ALIAS, f"✅ {ALIAS}:~/el"),
        ):
            with self.subTest(alias=alias):
                cible = erplibre_target.Cible(
                    "cible-1", alias, self.absent if not alias else "~/el"
                )
                with patch("builtins.print") as mock_print:
                    un_todo()._deploy_fini(cible, clone_seul=True)
                imprime = [str(c.args[0]) for c in mock_print.call_args_list if c.args]
                self.assertEqual(imprime[0], attendu)
                self.assertFalse(any("cible-1" in ligne for ligne in imprime))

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


class LaCopieEtLaReprise(unittest.TestCase):
    """La copie dit ce qu'elle n'envoie pas et refuse un worktree lié ; un
    arbre qui porte le témoin d'une pose inachevée se reprend au lieu
    d'être refusé pour toujours."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.chemin = os.path.join(self._tmp.name, "el")

    def lancer(self, todo, reponses, copiable=True, historique=None):
        """`historique` est ce que git rend de `HISTORIQUE_PRIVE` : un
        `CompletedProcess`, ou une exception à lever ; rien par défaut."""
        pile = iter(reponses)
        posees = []

        def repondre(*a, **k):
            posees.append(a)
            return next(pile)

        if historique is None:
            historique = subprocess.CompletedProcess([], 0, "", "")
        git = (
            {"side_effect": historique}
            if isinstance(historique, BaseException)
            else {"return_value": historique}
        )
        with (
            patch("click.prompt", side_effect=repondre),
            patch("script.todo.todo_telemetry.record"),
            patch.object(
                erplibre_target, "depot_copiable", return_value=copiable
            ) as mock_copiable,
            patch.object(
                erplibre_target, "exclusions", return_value=erplibre_target.EXCLUS
            ),
            patch("script.todo.erplibre_target_menu.subprocess.run", **git),
            patch("builtins.print") as mock_print,
        ):
            todo._deploy_erplibre()
        imprime = [str(c.args[0]) for c in mock_print.call_args_list if c.args]
        return len(posees), imprime, mock_copiable

    def test_la_copie_d_un_worktree_lie_ne_lance_rien(self):
        todo = un_todo()
        _, imprime, mock_copiable = self.lancer(
            todo, ["1", self.chemin, "2"], copiable=False
        )
        mock_copiable.assert_called_once_with(".")
        todo.execute.exec_command_live.assert_not_called()
        self.assertTrue(any("⛔" in ligne for ligne in imprime))

    def test_la_copie_dit_ce_qu_elle_n_envoie_pas(self):
        todo = un_todo()
        todo.execute.exec_command_live.return_value = 0
        _, imprime, _ = self.lancer(todo, ["1", self.chemin, "2", self.chemin])
        annonce = [l for l in imprime if l.startswith(t("Not sent by the copy:"))]
        self.assertEqual(len(annonce), 1)
        # La liste à l'écran est celle que rsync reçoit, motif pour motif.
        for motif in erplibre_target.EXCLUS:
            with self.subTest(motif):
                self.assertIn(motif, annonce[0])
        for motif in ("/docker-compose.override.yml", "*.log", "/artifacts/"):
            with self.subTest(motif):
                self.assertIn(motif, annonce[0])
        # `.git/config` part avec `.git`, et ses adresses avec lui.
        self.assertIn(
            t(
                "Sent with .git: .git/config and the remotes it names, whose"
                " URLs may embed credentials."
            ),
            imprime,
        )

    def test_la_copie_dit_que_git_emporte_l_historique_de_private(self):
        """`.git` part avec tout son historique : un fichier commité sous
        `private/` arrive chez la cible même retiré de l'arbre. L'écran le
        dit toujours, et compte ces fichiers quand git les liste ; un git
        qui ne répond pas n'empêche pas la copie."""
        general = t(
            "Sent with .git: every branch and the whole history, including"
            " what was ever committed under private/."
        )
        avis = t(
            "file(s) committed under private/ are in the history of .git and"
            " reach the target with it. Clone from git to send none of them."
        )
        sortie = "private/.gitignore\n\nprivate/inventee/a.md\nprivate/inventee/b.md\n"
        for nom, historique, compte in (
            ("prive", subprocess.CompletedProcess([], 0, sortie, ""), 2),
            (
                "generique",
                subprocess.CompletedProcess([], 0, "private/TODO.md\n", ""),
                0,
            ),
            ("git en echec", subprocess.CompletedProcess([], 128, sortie, ""), 0),
            ("git absent", FileNotFoundError("git"), 0),
        ):
            with self.subTest(nom):
                todo = un_todo()
                todo.execute.exec_command_live.return_value = 0
                _, imprime, _ = self.lancer(
                    todo, ["1", self.chemin, "2", self.chemin], historique=historique
                )
                self.assertIn(general, imprime)
                avertis = [l for l in imprime if l.endswith(avis)]
                if compte:
                    self.assertEqual(avertis, [f"⚠ {compte} {avis}"])
                else:
                    self.assertEqual(avertis, [])
                todo.execute.exec_command_live.assert_called_once()

    def test_une_installation_ratee_dit_comment_reprendre(self):
        """La façon de reprendre ne s'affiche que si le chemin RELU porte
        encore le témoin : un clone raté et une connexion refusée ne
        laissent rien, et la garde sort en 3 sans rien écrire."""
        reprendre = t(
            "The tree stays there: run this menu again on the same path"
            " to resume the install."
        )

        def pose_ratee(code, temoin):
            def lancer(*a, **k):
                if temoin:
                    os.makedirs(os.path.join(self.chemin, ".git"), exist_ok=True)
                    with open(
                        os.path.join(self.chemin, erplibre_target.TEMOIN_POSE),
                        "w",
                        encoding="utf-8",
                    ) as fh:
                        fh.write(f"{temoin}\n")
                return code

            return lancer

        for code, methode, temoin, attendu in (
            (2, "1", erplibre_target.CLONE, True),
            (2, "2", erplibre_target.COPIE, True),
            (128, "1", "", False),
            (255, "2", "", False),
            (2, "3", "", False),
        ):
            with self.subTest(code=code, methode=methode):
                if os.path.exists(self.chemin):
                    import shutil

                    shutil.rmtree(self.chemin)
                todo = un_todo()
                todo.execute.exec_command_live.side_effect = pose_ratee(code, temoin)
                reponses = ["1", self.chemin, methode]
                if methode != "2":
                    reponses.append("master")
                _, imprime, _ = self.lancer(todo, reponses + [self.chemin])
                self.assertIn(f"⛔ {t('The install failed.')}", imprime)
                self.assertEqual(reprendre in imprime, attendu)

    def test_une_pose_neuve_que_sa_garde_arrete_le_dit(self):
        """La garde rejouée sort en 3 sans rien écrire quand le chemin s'est
        rempli entre la sonde et l'exécution : l'écran dit que quelque chose
        est là et que rien n'a été touché, sans parler d'une installation
        ratée ni d'une reprise."""
        occupe = t("Something is already there — nothing was touched:")
        for methode in ("1", "2", "3"):
            with self.subTest(methode=methode):
                todo = un_todo()
                todo.execute.exec_command_live.return_value = 3
                reponses = ["1", self.chemin, methode]
                if methode != "2":
                    reponses.append("master")
                _, imprime, _ = self.lancer(todo, reponses + [self.chemin])
                todo.execute.exec_command_live.assert_called_once()
                self.assertIn(f"⛔ {occupe} {self.chemin}", imprime)
                self.assertNotIn(f"⛔ {t('The install failed.')}", imprime)
                self.assertFalse(any(l.startswith("✅") for l in imprime))

    def test_une_copie_locale_dans_ce_checkout_est_refusee(self):
        """Un chemin relatif se résout sous la racine du checkout : la copie
        y pousserait l'arbre en lui-même. Refusée avant toute écriture, pour
        une pose neuve comme pour une reprise ; le clone n'est pas concerné."""
        os.makedirs(self.chemin)
        ici = os.getcwd()
        os.chdir(self.chemin)
        self.addCleanup(os.chdir, ici)
        refus = t("The copy cannot go into this checkout itself — nothing was touched:")
        for chemin in ("erplibre2", ".", self.chemin, "./a/b"):
            with self.subTest(chemin=chemin):
                todo = un_todo()
                _, imprime, _ = self.lancer(todo, ["1", chemin, "2", chemin])
                todo.execute.exec_command_live.assert_not_called()
                self.assertIn(f"⛔ {refus} {chemin}", imprime)
        # Le clone dans un sous-répertoire reste permis.
        todo = un_todo()
        todo.execute.exec_command_live.return_value = 0
        self.lancer(todo, ["1", "erplibre2", "1", "master", "erplibre2"])
        todo.execute.exec_command_live.assert_called_once()
        # La reprise d'une copie restée dans ce checkout refuse aussi.
        os.makedirs(os.path.join("reste", ".git"))
        with open(
            os.path.join("reste", erplibre_target.TEMOIN_POSE), "w", encoding="utf-8"
        ) as fh:
            fh.write("copie\n")
        todo = un_todo()
        _, imprime, _ = self.lancer(todo, ["1", "reste", "reste"])
        todo.execute.exec_command_live.assert_not_called()
        self.assertIn(f"⛔ {refus} reste", imprime)
        # Une cible distante n'est jamais jugée contre l'arbre d'ici.
        distante = erplibre_target.Cible("cible-1", ALIAS, ".")
        self.assertTrue(un_todo()._deploy_hors_source(distante))

    def test_la_garde_entre_traduite_dans_chaque_bloc(self):
        """Le shell imprime ce que la garde dit avant de renoncer : la pose
        y passe `GARDE` traduit, la reprise `GARDE_REPRISE` traduit. Une
        phrase sans apostrophe se lit telle quelle à travers les citations
        de `sh -c` et de ssh ; une apostrophe devient « '"'"' »."""
        from script.todo.todo_i18n import TRANSLATIONS

        garde = TRANSLATIONS[erplibre_target.GARDE]["fr"]
        reprise = TRANSLATIONS[erplibre_target.GARDE_REPRISE]["fr"]
        self.assertNotEqual(garde, erplibre_target.GARDE)
        self.assertNotEqual(reprise, erplibre_target.GARDE_REPRISE)
        todo = un_todo()
        with (
            patch("script.todo.todo_i18n.get_lang", return_value="fr"),
            patch.object(
                erplibre_target, "exclusions", return_value=erplibre_target.EXCLUS
            ),
        ):
            for alias in ("", ALIAS):
                cible = erplibre_target.Cible("cible-1", alias, "~/el")
                for methode in (
                    ("clone", "master"),
                    ("copie", ""),
                    ("clone_seul", "m"),
                ):
                    with self.subTest(alias=alias, methode=methode[0]):
                        commande = todo._deploy_commande(cible, methode)
                        self.assertIn(garde, commande)
        os.makedirs(os.path.join(self.chemin, ".git"))
        with open(
            os.path.join(self.chemin, erplibre_target.TEMOIN_POSE),
            "w",
            encoding="utf-8",
        ) as fh:
            fh.write("clone\n")
        todo = un_todo()
        todo.execute.exec_command_live.return_value = 0
        with patch("script.todo.todo_i18n.get_lang", return_value="fr"):
            self.lancer(todo, ["1", self.chemin, self.chemin])
        commande = todo.execute.exec_command_live.call_args.args[0]
        self.assertIn(reprise.replace("'", "'\"'\"'"), commande)

    def test_une_pose_distante_ratee_relit_le_chemin(self):
        """Chez un alias, la même sonde relit le chemin après l'échec ; une
        sonde muette ne promet aucune reprise."""
        reprendre = t(
            "The tree stays there: run this menu again on the same path"
            " to resume the install."
        )
        cible = erplibre_target.Cible("cible-1", ALIAS, "~/erplibre")
        avec = "\n".join(
            [
                f"{erplibre_target.MARQUE} .git",
                f"{erplibre_target.EN_ATTENTE} {erplibre_target.CLONE}",
                erplibre_target.JETON,
            ]
        )
        for sortie, attendu in (
            (avec, True),
            (erplibre_target.JETON, False),
            ("", False),
        ):
            with self.subTest(sortie=sortie[-12:]):
                todo = un_todo()
                with (
                    patch.object(
                        TODO, "_cible_executer", return_value=(0, sortie, "")
                    ) as mock_exec,
                    patch("builtins.print") as mock_print,
                ):
                    todo._deploy_echec(cible, 2)
                mock_exec.assert_called_once()
                self.assertIn(erplibre_target.TEMOIN_POSE, mock_exec.call_args.args[1])
                imprime = [str(c.args[0]) for c in mock_print.call_args_list if c.args]
                self.assertEqual(reprendre in imprime, attendu)

    def test_une_reprise_que_sa_garde_arrete_le_dit(self):
        """Le témoin parti entre la sonde et l'exécution, la garde de la
        reprise sort en 3 sans rien écrire : l'écran le dit, sans parler
        d'une installation ratée ni d'une reprise à refaire. Témoin resté,
        la reprise ratée se reprend à son tour."""
        reprendre = t(
            "The tree stays there: run this menu again on the same path"
            " to resume the install."
        )
        partie = t(
            "The path no longer carries an unfinished deploy — nothing was sent:"
        )
        temoin = os.path.join(self.chemin, erplibre_target.TEMOIN_POSE)
        for code, retire, attendus, absents in (
            (3, True, [f"⛔ {partie} {self.chemin}"], [reprendre]),
            (2, False, [f"⛔ {t('The install failed.')}", reprendre], []),
        ):
            with self.subTest(code=code):
                os.makedirs(os.path.join(self.chemin, ".git"), exist_ok=True)
                with open(temoin, "w", encoding="utf-8") as fh:
                    fh.write("clone\n")

                def lancer(*a, **k):
                    if retire:
                        os.unlink(temoin)
                    return code

                todo = un_todo()
                todo.execute.exec_command_live.side_effect = lancer
                _, imprime, _ = self.lancer(todo, ["1", self.chemin, self.chemin])
                for ligne in attendus:
                    self.assertIn(ligne, imprime)
                for ligne in absents:
                    self.assertNotIn(ligne, imprime)
                self.assertFalse(any(l.startswith("✅") for l in imprime))

    def test_un_arbre_en_attente_se_reprend_sans_rien_recopier(self):
        os.makedirs(os.path.join(self.chemin, ".git"))
        open(os.path.join(self.chemin, erplibre_target.TEMOIN_POSE), "w").close()
        todo = un_todo()
        todo.execute.exec_command_live.return_value = 0
        posees, imprime, _ = self.lancer(todo, ["1", self.chemin, self.chemin])
        # La cible, le chemin, puis le chemin retapé : pas d'écran de méthode.
        self.assertEqual(posees, 3)
        commande = todo.execute.exec_command_live.call_args.args[0]
        self.assertIn("make install_os", commande)
        self.assertIn(erplibre_target.TEMOIN_POSE, commande)
        for ecriture in ("rsync", "git clone"):
            self.assertNotIn(ecriture, commande)
        self.assertTrue(any(ligne.startswith("✅") for ligne in imprime))

    def test_une_copie_en_attente_se_repousse_d_ici(self):
        os.makedirs(os.path.join(self.chemin, ".git"))
        with open(
            os.path.join(self.chemin, erplibre_target.TEMOIN_POSE),
            "w",
            encoding="utf-8",
        ) as fh:
            fh.write("copie\n")
        todo = un_todo()
        todo.execute.exec_command_live.return_value = 0
        _, imprime, _ = self.lancer(todo, ["1", self.chemin, self.chemin])
        commande = todo.execute.exec_command_live.call_args.args[0]
        self.assertIn("rsync", commande)
        self.assertNotIn(erplibre_target.GARDE, commande)
        self.assertTrue(
            any(ligne.startswith(t("Not sent by the copy:")) for ligne in imprime)
        )
        # Depuis un worktree lié, la reprise d'une copie refuse aussi.
        todo = un_todo()
        self.lancer(todo, ["1", self.chemin], copiable=False)
        todo.execute.exec_command_live.assert_not_called()

    def test_un_arbre_sans_temoin_reste_refuse(self):
        os.makedirs(os.path.join(self.chemin, ".git"))
        todo = un_todo()
        posees, _, _ = self.lancer(todo, ["1", self.chemin])
        self.assertEqual(posees, 2)
        todo.execute.exec_command_live.assert_not_called()

    def test_une_sonde_distante_annonce_la_reprise(self):
        todo = un_todo()
        cible = erplibre_target.Cible("cible-1", ALIAS, "~/erplibre")
        sortie = "\n".join(
            [
                f"{erplibre_target.MARQUE} .git",
                erplibre_target.PLEIN,
                f"{erplibre_target.EN_ATTENTE} {erplibre_target.COPIE}",
                erplibre_target.JETON,
            ]
        )
        with patch.object(TODO, "_cible_executer", return_value=(0, sortie, "")):
            self.assertEqual(
                todo._deploy_libre(cible),
                (erplibre_target.EN_ATTENTE, erplibre_target.COPIE),
            )

    def test_le_clone_qui_installe_a_un_terminal(self):
        """sudo, dans `make install_os`, demande son mot de passe à un
        terminal : sans `-t`, il échoue chez tout hôte sans NOPASSWD."""
        import shlex

        todo = un_todo()
        cible = erplibre_target.Cible("cible-1", ALIAS, "~/erplibre")
        for genre, attendu in (("clone", True), ("clone_seul", False)):
            with self.subTest(genre):
                argv = shlex.split(todo._deploy_commande(cible, (genre, "master")))
                self.assertEqual("-t" in argv, attendu)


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
        # La commande part en UN SEUL argument, après l'alias, et dans
        # « sh -c » : l'interpréteur de connexion peut être fish ou tcsh.
        self.assertEqual(argv[-2:], [ALIAS, "sh -c 'echo bloc'"])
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
