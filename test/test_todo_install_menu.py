#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le menu Installation de TODO : l'ordre des questions et ce qu'il lance.

Le choix se pose AVANT l'étape système. « First system installation? »
installe la pile de l'OS pour Odoo (update_env_version.py --install) ; posée
en premier, elle l'installait aussi pour qui ne voulait qu'une autre
technologie. Elle vient donc après le choix, pour les choix qui en ont
besoin — et pour une version d'Odoo, après les menus de l'environnement et
du type d'installation, qui offrent « 0: Back » : un retour ne doit rien
laisser d'installé.

Rien n'est installé ici : input() répond d'après une liste écrite d'avance,
subprocess.run et exec_command_live sont remplacés par des enregistreurs.
"""

import builtins
import contextlib
import io
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.todo import install_non_interactif  # noqa: E402
from script.todo import todo as todo_module  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

QUESTION_SYSTEME = todo_module.t(
    "First system installation? Installs the system packages first (y/N): "
).strip()
QUESTION_SYSTEME_OUI = todo_module.t(
    "First system installation? Installs the system packages first (Y/n): "
).strip()
QUESTION_SUITE = todo_module.t("Rest of the installation:")
QUESTION_ARCH = todo_module.t("Arch Linux options, none is installed unless chosen:")
QUESTION_PAYS = todo_module.t(
    "Country of the mirrors (e.g. France or FR, Enter: keep the current mirror list): "
).strip()
SYSTEME = "./script/version/update_env_version.py --install"


def arch_env(options, pays=""):
    """L'environnement qu'exec_command_live reçoit pour l'étape système."""
    return {"EL_ARCH_OPTIONS": options, "EL_ARCH_MIRROR_COUNTRY": pays}


# La vraie sonde, gardée avant que setUpModule la remplace.
SONDE_REELLE = TODO.__dict__["_systeme_manquant"].__func__
PRESENTES_REELLE = TODO.__dict__["_versions_installees_presentes"].__func__
EST_ARCH_REELLE = TODO.__dict__["_est_arch"].__func__


#: Ce que setUpModule pose, défait par tearDownModule dans l'ordre inverse.
#: Pas d'addModuleCleanup : pytest ne l'exécute jamais.
_PILE = contextlib.ExitStack()


def setUpModule():
    # La sonde du système lirait l'hôte : rien ne manque, sauf dans les
    # tests qui disent le contraire.
    global _PILE
    with contextlib.ExitStack() as pile:
        pile.enter_context(
            mock.patch.object(TODO, "_systeme_manquant", staticmethod(lambda: []))
        )
        # Hors d'Arch Linux, quel que soit l'hôte : les options Arch ont
        # leurs propres tests.
        pile.enter_context(
            mock.patch.object(TODO, "_est_arch", staticmethod(lambda: False))
        )
        # Aucune version installée sur disque, quoi que l'hôte ait : la
        # question « Mise à jour ou Installation » a ses propres tests.
        pile.enter_context(
            mock.patch.object(
                TODO,
                "_versions_installees_presentes",
                staticmethod(lambda _v: []),
            )
        )
        _PILE = pile.pop_all()


def tearDownModule():
    _PILE.close()


SANS_INTERACTION = "EL_NON_INTERACTIVE=1 EL_INSTALL_MISE=1 "


class ExecuteFactice:
    """Note chaque commande, et dans `envs` l'environnement ajouté
    (new_env), None s'il n'y en a pas."""

    def __init__(self):
        self.commandes = []
        self.envs = []

    def exec_command_live(self, cmd, **kwargs):
        self.commandes.append(cmd)
        self.envs.append(kwargs.get("new_env"))
        return 0


class Banc(unittest.TestCase):
    def jouer(self, reponses, sudo=0, sudo_n=1):
        """Lance prompt_install ; rend (questions posées, commandes lancées).
        Le code rendu est dans self.code, chaque commande en liste dans
        self.listes. `sudo` est le code de « sudo -v », None pour un
        sudo absent ; `sudo_n`, celui de « sudo -n true » : 1 par défaut,
        un mot de passe serait demandé.

        Une question de plus que de réponses fait échouer le test en le
        disant, au lieu d'un StopIteration anonyme.
        """
        todo = TODO.__new__(TODO)
        todo.execute = ExecuteFactice()
        questions = []
        suite = iter(reponses)

        def repondre(prompt=""):
            questions.append(prompt)
            try:
                return next(suite)
            except StopIteration:
                raise AssertionError(
                    f"question sans réponse prévue : {prompt!r}"
                ) from None

        lances = []

        def run(cmd, *args, **kwargs):
            lances.append(cmd)
            # « which pycharm » échoue : pas de question PyCharm ici.
            code = 1 if isinstance(cmd, list) and cmd[:1] == ["which"] else 0
            if cmd[:1] == ["sudo"] and sudo is None:
                raise FileNotFoundError("sudo")
            if cmd == ["sudo", "-v"]:
                code = sudo
            if cmd == ["sudo", "-n", "true"]:
                code = sudo_n
            return subprocess.CompletedProcess(cmd, code, "", "")

        with (
            mock.patch.object(builtins, "input", repondre),
            mock.patch.object(todo_module.subprocess, "run", run),
            mock.patch.object(todo_module.os, "geteuid", lambda: 1000),
            mock.patch.dict(os.environ, {}, clear=False),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            os.environ.pop("EL_NON_INTERACTIVE", None)
            self.code = todo.prompt_install()
            self.environ_apres = dict(os.environ)
        self.listes = [c for c in lances if isinstance(c, list)]
        self.envs = todo.execute.envs
        commandes = todo.execute.commandes + [c for c in lances if isinstance(c, str)]
        return questions, commandes


QUESTION_MAJ = todo_module.t("Already installed: %s. What to do?") % ("Odoo 18.0")


class TestMiseAJourOuInstallation(Banc):
    """Une version installée et présente sur disque : le menu demande
    d'abord s'il faut la mettre à jour ou installer."""

    def jouer_installe(self, reponses):
        maj = mock.Mock(return_value=False)
        with (
            mock.patch.object(
                TODO,
                "_versions_installees_presentes",
                staticmethod(lambda _v: ["odoo18.0"]),
            ),
            mock.patch.object(TODO, "prompt_install_update", maj),
        ):
            questions, commandes = self.jouer(reponses)
        return questions, commandes, maj

    def test_enter_chooses_the_update(self):
        questions, commandes, maj = self.jouer_installe([""])
        self.assertEqual(len(questions), 1)
        self.assertIn(QUESTION_MAJ, questions[0])
        maj.assert_called_once_with()
        self.assertIsNone(self.code)
        self.assertEqual(commandes, [])

    def test_installation_goes_on_with_the_version_menu(self):
        questions, commandes, maj = self.jouer_installe(["2", "0"])
        self.assertEqual(len(questions), 2)
        self.assertIn(todo_module.t("Choose a version:"), questions[1])
        maj.assert_not_called()

    def test_zero_quits_without_anything(self):
        questions, commandes, maj = self.jouer_installe(["0"])
        self.assertEqual(len(questions), 1)
        maj.assert_not_called()
        self.assertEqual(commandes, [])

    def test_an_unknown_answer_is_asked_again(self):
        questions, _, maj = self.jouer_installe(["9", "1"])
        self.assertEqual(len(questions), 2)
        maj.assert_called_once_with()

    def test_the_command_line_never_sees_the_question(self):
        todo = TODO.__new__(TODO)
        with (
            mock.patch.object(
                TODO,
                "_versions_installees_presentes",
                staticmethod(lambda _v: ["odoo18.0"]),
            ),
            mock.patch.object(
                builtins,
                "input",
                side_effect=AssertionError("question posée"),
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            code = todo.prompt_install(reponses={"cible": "inconnue"})
        self.assertEqual(code, 2)

    def test_present_versions_need_their_sources(self):
        with tempfile.TemporaryDirectory() as racine:
            for dossier in ("odoo18.0/odoo", "odoo17.0/odoo", "odoo16.0"):
                os.makedirs(os.path.join(racine, dossier))
            Path(racine, "odoo18.0/odoo/odoo-bin").touch()
            os.makedirs(os.path.join(racine, "odoo15.0/odoo/odoo-bin"))
            avant = os.getcwd()
            os.chdir(racine)
            self.addCleanup(os.chdir, avant)
            self.assertEqual(
                PRESENTES_REELLE(["odoo15.0", "odoo16.0", "odoo17.0", "odoo18.0"]),
                ["odoo18.0"],
            )


class TestOrdreDesQuestions(Banc):
    def test_the_choice_comes_before_the_system_question(self):
        questions, commandes = self.jouer(["0"])
        self.assertEqual(len(questions), 1)
        self.assertNotIn(QUESTION_SYSTEME, questions[0])
        self.assertEqual(commandes, [])

    def test_an_odoo_version_asks_system_then_the_rest(self):
        # La version, le développement, l'installation standard, la
        # question système, puis la suite : interactive.
        questions, commandes = self.jouer(["1", "1", "1", "y", "1"])
        self.assertEqual(len(questions), 5)
        for question in questions[:3]:
            self.assertNotIn(QUESTION_SYSTEME, question)
        self.assertIn(QUESTION_SYSTEME, questions[3])
        self.assertIn(QUESTION_SUITE, questions[4])
        self.assertFalse(any(SANS_INTERACTION in c for c in commandes))
        self.assertIn("./script/version/update_env_version.py --install", commandes)
        self.assertTrue(any("--install_dev" in c for c in commandes), commandes)

    def test_enter_at_the_rest_picks_unattended(self):
        """Entrée à « Suite de l'installation » choisit le sans
        interaction : la commande porte EL_NON_INTERACTIVE=1."""
        questions, commandes = self.jouer(["1", "1", "1", "n", ""])
        self.assertIn(QUESTION_SUITE, questions[4])
        self.assertIn(todo_module.t("Select [2]: "), questions[4])
        self.assertTrue(any(SANS_INTERACTION in c for c in commandes), commandes)

    def test_enter_picks_production_then_standard(self):
        # La version, puis Entrée à l'environnement et au type.
        with mock.patch.object(todo_module, "gel_des_sources", lambda **_: (5, 5)):
            questions, commandes = self.jouer(["1", "", "", "n", "1"])
        self.assertIn("[2]", questions[1])
        self.assertIn("[1]", questions[2])
        principale = commandes[-1]
        self.assertTrue(principale.startswith("EL_FREEZE=1 "), principale)
        self.assertNotIn("--with_extra", principale)

    def test_enter_without_freeze_falls_back_to_development(self):
        with mock.patch.object(todo_module, "gel_des_sources", lambda **_: (0, 5)):
            _, commandes = self.jouer(["1", "", "", "n", "1"])
        self.assertTrue(commandes[-1].startswith("EL_FREEZE=0 "), commandes)

    def test_enter_installs_the_system_when_something_is_missing(self):
        with mock.patch.object(
            TODO, "_systeme_manquant", staticmethod(lambda: ["psql", "node"])
        ):
            questions, commandes = self.jouer(["1", "1", "1", "", "1"])
        self.assertIn(QUESTION_SYSTEME_OUI, questions[3])
        self.assertIn("./script/version/update_env_version.py --install", commandes)

    def test_enter_skips_the_system_when_nothing_is_missing(self):
        questions, commandes = self.jouer(["1", "1", "1", "", "1"])
        self.assertIn(QUESTION_SYSTEME, questions[3])
        self.assertNotIn("./script/version/update_env_version.py --install", commandes)

    def test_back_from_the_environment_menu_installs_nothing(self):
        """La version, puis « 0: Back » au choix de l'environnement."""
        questions, commandes = self.jouer(["1", "0"])
        self.assertEqual(len(questions), 2)
        for question in questions:
            self.assertNotIn(QUESTION_SYSTEME, question)
        self.assertEqual(commandes, [])

    def test_back_from_the_install_type_menu_installs_nothing(self):
        """La version, le développement, puis « 0: Back » au type."""
        questions, commandes = self.jouer(["1", "1", "0"])
        self.assertEqual(len(questions), 3)
        for question in questions:
            self.assertNotIn(QUESTION_SYSTEME, question)
        self.assertEqual(commandes, [])

    def test_erplibre_only_keeps_the_system_question(self):
        questions, commandes = self.jouer(["q", "n", "1"])
        self.assertIn(QUESTION_SYSTEME, questions[1])
        self.assertIn(QUESTION_SUITE, questions[2])
        self.assertEqual(commandes, ["./script/install/install_erplibre.sh"])

    def test_mobile_offers_no_unattended_rest(self):
        # Sa dernière étape fait choisir un appareil Android au clavier.
        questions, commandes = self.jouer(["m", "n"])
        self.assertEqual(len(questions), 2)
        self.assertEqual(commandes, ["./mobile/install_and_run.sh"])


class TestOptionsArch(Banc):
    """Sur Arch Linux, après un oui à l'étape système : les options Arch,
    rien de coché, avant la suite et avant sudo."""

    def jouer(self, reponses, **kwargs):
        with mock.patch.object(TODO, "_est_arch", staticmethod(lambda: True)):
            return super().jouer(reponses, **kwargs)

    def test_asked_after_the_system_question_enter_chooses_none(self):
        questions, commandes = self.jouer(["1", "1", "1", "y", "", "1"])
        self.assertIn(QUESTION_SYSTEME, questions[3])
        self.assertIn(QUESTION_ARCH, questions[4])
        self.assertIn("0: ", questions[4])
        self.assertIn(QUESTION_SUITE, questions[5])
        self.assertEqual(commandes[0], SYSTEME)
        self.assertEqual(self.envs[0], arch_env(""))
        # La commande principale ne porte pas les options.
        self.assertNotIn("EL_ARCH_OPTIONS", commandes[-1])

    def test_not_asked_without_the_system_step(self):
        questions, commandes = self.jouer(["1", "1", "1", "n", "1"])
        self.assertFalse(any(QUESTION_ARCH in q for q in questions))
        self.assertFalse(any("EL_ARCH_OPTIONS" in c for c in commandes))
        self.assertEqual([e for e in self.envs if e], [])

    def test_not_asked_outside_arch(self):
        questions, commandes = Banc.jouer(self, ["1", "1", "1", "y", "1"])
        self.assertFalse(any(QUESTION_ARCH in q for q in questions))
        self.assertEqual(commandes[0], SYSTEME)
        self.assertIsNone(self.envs[0])

    def test_mirrors_then_country(self):
        questions, commandes = self.jouer(["1", "1", "1", "y", "5 2", "France", "1"])
        self.assertIn(QUESTION_PAYS, questions[5])
        self.assertEqual(commandes[0], SYSTEME)
        self.assertEqual(self.envs[0], arch_env("zram,mirrors", "France"))

    def test_country_with_a_space_travels_in_the_environment(self):
        _, commandes = self.jouer(["1", "1", "1", "y", "5", "United States", "1"])
        self.assertEqual(commandes[0], SYSTEME)
        self.assertEqual(self.envs[0], arch_env("mirrors", "United States"))

    def test_country_enter_keeps_the_mirrorlist(self):
        _, commandes = self.jouer(["1", "1", "1", "y", "5", "", "1"])
        self.assertEqual(commandes[0], SYSTEME)
        self.assertEqual(self.envs[0], arch_env("mirrors"))

    def test_no_country_question_without_mirrors(self):
        questions, _ = self.jouer(["1", "1", "1", "y", "1,3", "1"])
        self.assertFalse(any(QUESTION_PAYS in q for q in questions))

    def test_back_installs_nothing(self):
        questions, commandes = self.jouer(["1", "1", "1", "y", "0"], sudo=0)
        self.assertEqual(len(questions), 5)
        self.assertIsNone(self.code)
        self.assertEqual(commandes, [])
        self.assertNotIn(["sudo", "-v"], self.listes)

    def test_unknown_value_asks_again(self):
        questions, commandes = self.jouer(["1", "1", "1", "y", "6", "1", "1"])
        self.assertIn(QUESTION_ARCH, questions[5])
        self.assertEqual(self.envs[0], arch_env("aur"))

    def test_unattended_keeps_both_prefixes(self):
        _, commandes = self.jouer(["1", "1", "1", "y", "3", "2"])
        self.assertEqual(commandes[0], SANS_INTERACTION + SYSTEME)
        self.assertEqual(self.envs[0], arch_env("comfort"))
        self.assertNotIn("EL_ARCH_OPTIONS", commandes[-1])


class TestCommandeEnveloppee(unittest.TestCase):
    """L'étape système passe par le vrai Execute : la commande finale,
    enveloppée dans « gnome-terminal -- bash -c '...' » ou lancée dans ce
    terminal, reste du bash valide, et le pays des miroirs, même avec une
    espace, arrive entier par l'environnement. Popen lance « true » à la
    place de la commande notée."""

    def lancer(self, non_interactif, terminal):
        lances = []
        popen_reel = subprocess.Popen

        def popen(commande, **kwargs):
            lances.append((commande, kwargs["env"]))
            return popen_reel("true", **kwargs)

        def which(nom):
            return "/usr/bin/gnome-terminal" if terminal == nom else None

        with mock.patch.object(todo_module.execute.shutil, "which", which):
            executeur = todo_module.execute.Execute()
        todo = TODO.__new__(TODO)
        todo.execute = executeur
        env = install_non_interactif.environnement_arch(["mirrors"], "United States")
        with (
            mock.patch.object(todo_module.execute.subprocess, "Popen", popen),
            mock.patch.object(
                todo_module.subprocess,
                "run",
                lambda cmd, *a, **k: subprocess.CompletedProcess(cmd, 1),
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            code = todo._install_system_step(
                systeme=True, non_interactif=non_interactif, env=env
            )
        self.assertEqual(code, 0)
        self.assertEqual(len(lances), 1)
        commande, environ = lances[0]
        self.assertEqual(environ["EL_ARCH_OPTIONS"], "mirrors")
        self.assertEqual(environ["EL_ARCH_MIRROR_COUNTRY"], "United States")
        self.assertNotIn("United States", commande)
        return commande

    def bash_valide(self, commande):
        fait = subprocess.run(
            ["bash", "-n", "-c", commande], capture_output=True, text=True
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)

    def test_gnome_terminal(self):
        commande = self.lancer(False, "gnome-terminal")
        self.bash_valide(commande)
        mots = shlex.split(commande)
        self.assertEqual(mots[:4], ["gnome-terminal", "--", "bash", "-c"])
        self.assertEqual(len(mots), 5, mots)
        self.bash_valide(mots[4])
        self.assertTrue(mots[4].endswith(";" + SYSTEME), mots[4])

    def test_meme_terminal(self):
        for non_interactif in (False, True):
            commande = self.lancer(non_interactif, None)
            self.bash_valide(commande)
            self.assertTrue(commande.endswith(SYSTEME), commande)


class TestEstArch(unittest.TestCase):
    def ecrire(self, contenu):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        chemin = Path(tmp.name, "os-release")
        chemin.write_text(contenu, encoding="utf-8")
        return str(chemin)

    def est_arch(self, chemin):
        return EST_ARCH_REELLE(chemin)

    def test_arch(self):
        self.assertTrue(self.est_arch(self.ecrire('NAME="Arch Linux"\nID=arch\n')))

    def test_derivee_non(self):
        self.assertFalse(self.est_arch(self.ecrire("ID=manjaro\nID_LIKE=arch\n")))

    def test_fichier_absent(self):
        self.assertFalse(self.est_arch("/chemin/inexistant/os-release"))


class TestSuiteSansInteraction(Banc):
    """« Sans interaction », choisi au menu après la question système :
    chaque question suivante prend sa réponse par défaut."""

    def test_unattended_prefixes_every_command(self):
        questions, commandes = self.jouer(["1", "1", "1", "y", "2"])
        self.assertEqual(len(questions), 5)
        self.assertEqual(
            commandes[0],
            SANS_INTERACTION + "./script/version/update_env_version.py --install",
        )
        self.assertTrue(commandes[-1].startswith(SANS_INTERACTION))
        self.assertIn("--install_dev", commandes[-1])
        self.assertEqual(self.code, 0)

    def test_unattended_leaves_todo_environment_alone(self):
        # Relancé après un échec, TODO refuserait son menu sous
        # EL_NON_INTERACTIVE=1.
        self.jouer(["1", "1", "1", "y", "2"])
        self.assertNotIn("EL_NON_INTERACTIVE", self.environ_apres)

    def test_sudo_password_asked_once_before_leaving(self):
        _, commandes = self.jouer(["1", "1", "1", "y", "2"])
        self.assertEqual(self.listes.count(["sudo", "-v"]), 1)
        # Avant l'étape système : elle passe par exec_command_live, que
        # ExecuteFactice note ; sudo -v est demandé, puis elle part.
        self.assertTrue(commandes[0].endswith("update_env_version.py --install"))

    def test_passwordless_sudo_asks_nothing(self):
        # NOPASSWD, ou un ticket valide : « sudo -v » n'est pas lancé, sudo-rs
        # le ferait authentifier quand même.
        _, commandes = self.jouer(["1", "1", "1", "y", "2"], sudo=1, sudo_n=0)
        self.assertNotIn(["sudo", "-v"], self.listes)
        self.assertEqual(self.code, 0)
        self.assertTrue(commandes[-1].startswith(SANS_INTERACTION))

    def test_missing_sudo_is_a_refusal_not_a_crash(self):
        _, commandes = self.jouer(["1", "1", "1", "y", "2"], sudo=None)
        self.assertEqual((self.code, commandes), (1, []))

    def test_an_exported_no_to_mise_is_kept(self):
        with mock.patch.dict(os.environ, {"EL_INSTALL_MISE": "0"}):
            _, commandes = self.jouer(["1", "1", "1", "n", "2"])
        self.assertTrue(
            commandes[-1].startswith("EL_NON_INTERACTIVE=1 EL_INSTALL_MISE=0 "),
            commandes,
        )

    def test_without_system_step_sudo_is_not_asked(self):
        self.jouer(["1", "1", "1", "n", "2"])
        self.assertNotIn(["sudo", "-v"], self.listes)

    def test_sudo_refused_installs_nothing(self):
        _, commandes = self.jouer(["1", "1", "1", "y", "2"], sudo=1)
        self.assertEqual((self.code, commandes), (1, []))

    def test_unknown_value_asks_again(self):
        questions, commandes = self.jouer(["1", "1", "1", "n", "x", "1"])
        self.assertEqual(len(questions), 6)
        self.assertIn(QUESTION_SUITE, questions[5])
        self.assertFalse(any(SANS_INTERACTION in c for c in commandes))


class TestIdentiteGit(Banc):
    """Sans identité git, le menu propose de la saisir après la question
    système et le choix d'une suite interactive.

    _fragment_repo_init est remplacé : repo_identity_ready rend
    `self.prete`, et chaque repo_identity_set est noté dans `self.ecrits`.
    """

    def setUp(self):
        self.prete = False
        self.ecrits = []

        def fragment(fonction, *args):
            if fonction == "repo_identity_ready":
                code = 0 if self.prete else 1
            else:
                self.ecrits.append((fonction, *args))
                code = 0
            return subprocess.CompletedProcess(fonction, code, "", "")

        patch = mock.patch.object(TODO, "_fragment_repo_init", staticmethod(fragment))
        patch.start()
        self.addCleanup(patch.stop)

    def test_identite_presente_aucune_question(self):
        self.prete = True
        questions, _ = self.jouer(["1", "1", "1", "n", "1"])
        self.assertEqual(len(questions), 5)
        self.assertIn(QUESTION_SYSTEME, questions[3])

    def test_refus_rien_n_est_ecrit(self):
        questions, commandes = self.jouer(["1", "1", "1", "n", "1", "n"])
        self.assertIn(QUESTION_SYSTEME, questions[3])
        self.assertIn(QUESTION_SUITE, questions[4])
        self.assertIn(todo_module.t("Configure it now? (Y/n): "), questions[5])
        self.assertEqual(self.ecrits, [])
        self.assertTrue(any("--install_dev" in c for c in commandes))

    def test_saisie_confirmee_puis_ecrite(self):
        questions, _ = self.jouer(
            [
                "1",
                "1",
                "1",
                "n",
                "1",
                "y",
                "Nom Fictif",
                "fictif@example.invalid",
                "y",
            ]
        )
        self.assertIn(QUESTION_SYSTEME, questions[3])
        self.assertEqual(
            self.ecrits,
            [("repo_identity_set", "Nom Fictif", "fictif@example.invalid")],
        )

    def test_courriel_invalide_redemande(self):
        self.jouer(
            [
                "1",
                "1",
                "1",
                "n",
                "1",
                "y",
                "Nom Fictif",
                "sans-arobase",
                "fictif@example.invalid",
                "y",
            ]
        )
        self.assertEqual(
            self.ecrits,
            [("repo_identity_set", "Nom Fictif", "fictif@example.invalid")],
        )

    def test_non_a_la_confirmation_reprend_avec_defauts(self):
        questions, _ = self.jouer(
            [
                "1",
                "1",
                "1",
                "n",
                "1",
                "y",
                "Nom Fictif",
                "fictif@example.invalid",
                "n",
                "",
                "autre@example.invalid",
                "y",
            ]
        )
        self.assertIn("[Nom Fictif]", questions[9])
        self.assertEqual(
            self.ecrits,
            [("repo_identity_set", "Nom Fictif", "autre@example.invalid")],
        )

    def test_entree_ouvre_la_saisie(self):
        questions, _ = self.jouer(
            [
                "1",
                "1",
                "1",
                "n",
                "1",
                "",
                "Nom Fictif",
                "fictif@example.invalid",
                "y",
            ]
        )
        self.assertEqual(
            self.ecrits,
            [("repo_identity_set", "Nom Fictif", "fictif@example.invalid")],
        )

    def test_erplibre_seul_ne_propose_rien(self):
        questions, _ = self.jouer(["q", "n", ""])
        self.assertEqual(len(questions), 3)
        self.assertIn(QUESTION_SYSTEME, questions[1])

    def test_sans_interaction_rien_n_est_demande_ni_ecrit(self):
        questions, _ = self.jouer(["1", "1", "1", "n", "2"])
        self.assertEqual(len(questions), 5)
        self.assertEqual(self.ecrits, [])

    def test_retour_ne_propose_rien(self):
        questions, _ = self.jouer(["1", "1", "0"])
        self.assertEqual(len(questions), 3)


class ExecuteNote(ExecuteFactice):
    """Note aussi les options de chaque appel ; `echec` donne le code rendu
    par la commande qui le contient."""

    def __init__(self, echec=None):
        super().__init__()
        self.options = []
        self.echec = echec or {}

    def exec_command_live(self, cmd, **kwargs):
        self.commandes.append(cmd)
        self.envs.append(kwargs.get("new_env"))
        self.options.append(kwargs)
        for motif, code in self.echec.items():
            if motif in cmd:
                return code
        return 0


class TestInstallCli(unittest.TestCase):
    """« ./todo.sh install » : réponses données d'avance, et en mode non
    interactif, aucune question, jamais.

    input() échoue s'il est appelé : une question en mode non interactif
    est un défaut. _fragment_repo_init et gel_des_sources sont remplacés :
    l'identité git est absente, chaque version a des commits gelés.
    """

    def setUp(self):
        self.ecrits = []
        self.pret = False
        self.mise_absente = False

        def fragment(fonction, *args):
            if fonction == "repo_identity_ready":
                code = 0 if self.pret else 1
            else:
                self.ecrits.append((fonction, *args))
                code = 0
            return subprocess.CompletedProcess(fonction, code, "", "")

        for patch in (
            mock.patch.object(TODO, "_fragment_repo_init", staticmethod(fragment)),
            mock.patch.object(todo_module, "gel_des_sources", lambda **_: (5, 5)),
            mock.patch.object(
                install_non_interactif,
                "mise_requis",
                lambda environ: self.mise_absente,
            ),
            mock.patch.dict(os.environ, {}, clear=False),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        for variable in (
            "EL_NON_INTERACTIVE",
            "EL_INSTALL_TARGET",
            "EL_FREEZE",
            "EL_WITH_EXTRA",
            "EL_INSTALL_SYSTEM",
            "EL_GIT_NAME",
            "EL_GIT_EMAIL",
            "EL_INSTALL_MISE",
        ):
            os.environ.pop(variable, None)

    def lancer(self, argv, echec=None, echec_principal=None, reponses=(), sudo=0):
        """Lance install_cli ; rend (code, commandes, questions, sortie).

        `echec` : {motif: code} pour exec_command_live ; `echec_principal` :
        code de la commande d'installation, lancée par subprocess.run ;
        `sudo` : code du contrôle el_sudo_preflight."""
        todo = TODO.__new__(TODO)
        todo.execute = ExecuteNote(echec)
        self.todo = todo
        self.preflights = 0
        questions, suite = [], iter(reponses)

        def repondre(prompt=""):
            questions.append(prompt)
            try:
                return next(suite)
            except StopIteration:
                raise AssertionError(f"question posée : {prompt!r}") from None

        lances = []

        def run(cmd, *args, **kwargs):
            lances.append(cmd)
            if isinstance(cmd, list) and cmd[:1] == ["which"]:
                return subprocess.CompletedProcess(cmd, 1, "", "")
            if isinstance(cmd, list) and "el_sudo_preflight" in " ".join(cmd):
                self.preflights += 1
                return subprocess.CompletedProcess(cmd, sudo, "", "")
            if isinstance(cmd, str) and echec_principal:
                raise subprocess.CalledProcessError(echec_principal, cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        sortie = io.StringIO()
        relance = mock.Mock()
        with (
            mock.patch.object(builtins, "input", repondre),
            mock.patch.object(todo_module.subprocess, "run", run),
            mock.patch.object(TODO, "restart_script", relance),
            contextlib.redirect_stdout(sortie),
        ):
            code = todo.install_cli(argv)
        self.relance = relance
        commandes = todo.execute.commandes + [c for c in lances if isinstance(c, str)]
        return code, commandes, questions, sortie.getvalue()

    TOUT = [
        "--non-interactive",
        "--target",
        "18.0",
        "--env",
        "dev",
        "--type",
        "standard",
        "--system",
        "yes",
    ]

    def test_aucune_question_et_tout_est_lance(self):
        code, commandes, questions, _ = self.lancer(self.TOUT)
        self.assertEqual(code, 0)
        self.assertEqual(questions, [])
        self.assertEqual(self.preflights, 1)
        self.assertEqual(
            commandes[0], "./script/version/update_env_version.py --install"
        )
        principale = commandes[-1]
        self.assertTrue(principale.startswith("EL_FREEZE=0 "), principale)
        self.assertIn("--install_dev", principale)
        self.assertNotIn("--with_extra", principale)
        self.assertEqual(os.environ.get("EL_NON_INTERACTIVE"), "1")

    def test_l_etape_systeme_tourne_ici_et_attend(self):
        self.lancer(self.TOUT)
        options = self.todo.execute.options[0]
        self.assertIs(options.get("source_erplibre"), False)
        self.assertIs(options.get("single_source_erplibre"), True)

    def test_production_et_extras(self):
        argv = [a for a in self.TOUT]
        argv[argv.index("dev")] = "prod"
        argv[argv.index("standard")] = "extra"
        _, commandes, _, _ = self.lancer(argv)
        self.assertTrue(commandes[-1].startswith("EL_FREEZE=1 "))
        self.assertTrue(commandes[-1].endswith(" --with_extra"))

    def test_sudo_qui_demanderait_un_mot_de_passe(self):
        code, commandes, questions, _ = self.lancer(self.TOUT, sudo=1)
        self.assertEqual((code, commandes, questions), (1, [], []))

    def test_sans_etape_systeme_sudo_n_est_pas_controle(self):
        argv = [a for a in self.TOUT]
        argv[argv.index("yes")] = "no"
        self.lancer(argv)
        self.assertEqual(self.preflights, 0)

    def test_cible_m_refusee(self):
        code, commandes, _, _ = self.lancer(
            ["--non-interactive", "--target", "m", "--system", "no"]
        )
        self.assertEqual((code, commandes), (2, []))

    def test_mise_absente_sans_reponse(self):
        self.mise_absente = True
        code, commandes, _, sortie = self.lancer(self.TOUT)
        self.assertEqual((code, commandes), (2, []))
        self.assertIn("--mise", sortie)

    def test_reponse_mise_transmise_aux_scripts(self):
        self.mise_absente = True
        code, _, _, _ = self.lancer(self.TOUT + ["--mise", "yes"])
        self.assertEqual(code, 0)
        self.assertEqual(os.environ.get("EL_INSTALL_MISE"), "1")

    def test_reponse_manquante_rien_n_est_lance(self):
        code, commandes, questions, sortie = self.lancer(
            ["--non-interactive", "--target", "18.0"]
        )
        self.assertEqual(code, 2)
        self.assertEqual((commandes, questions), ([], []))
        for attendu in ("--env", "--type", "--system"):
            self.assertIn(attendu, sortie)

    def test_mode_par_la_variable(self):
        os.environ["EL_NON_INTERACTIVE"] = "1"
        code, commandes, _, _ = self.lancer([])
        self.assertEqual((code, commandes), (2, []))

    def test_cible_inconnue(self):
        argv = [a for a in self.TOUT]
        argv[argv.index("18.0")] = "99.0"
        code, commandes, _, sortie = self.lancer(argv)
        self.assertEqual((code, commandes), (2, []))
        self.assertIn("99.0", sortie)

    def test_echec_systeme_arrete_avant_l_installation(self):
        code, commandes, _, _ = self.lancer(self.TOUT, echec={"--install": 7})
        self.assertEqual(code, 7)
        self.assertFalse(any("--install_dev" in c for c in commandes))

    def test_echec_de_l_installation_rend_son_code(self):
        code, _, _, _ = self.lancer(self.TOUT, echec_principal=3)
        self.assertEqual(code, 3)
        self.relance.assert_not_called()

    def test_sans_identite_rien_n_est_ecrit(self):
        self.lancer(self.TOUT)
        self.assertEqual(self.ecrits, [])

    def test_identite_donnee_est_ecrite(self):
        self.pret = True
        self.lancer(
            self.TOUT + ["--git-name", "Nom Fictif", "--git-email", "f@example.invalid"]
        )
        self.assertEqual(
            self.ecrits,
            [("repo_identity_set", "Nom Fictif", "f@example.invalid")],
        )

    def test_q_sans_environnement_ni_type(self):
        code, commandes, questions, _ = self.lancer(
            ["--non-interactive", "--target", "q", "--system", "no"]
        )
        self.assertEqual((code, questions), (0, []))
        self.assertEqual(commandes, ["./script/install/install_erplibre.sh"])

    def test_mise_no_survit_a_la_suite_sans_interaction(self):
        # Une affectation en préfixe écraserait --mise no.
        code, commandes, _, _ = self.lancer(
            ["--target", "18.0", "--env", "dev", "--type", "standard"]
            + ["--system", "no", "--mise", "no"],
            reponses=["2"],
        )
        self.assertEqual(code, 0)
        self.assertTrue(
            commandes[-1].startswith("EL_NON_INTERACTIVE=1 EL_INSTALL_MISE=0 "),
            commandes,
        )

    def test_options_arch_donnees_sans_question(self):
        with mock.patch.object(TODO, "_est_arch", staticmethod(lambda: True)):
            code, commandes, questions, _ = self.lancer(
                self.TOUT + ["--arch-options", "aur,zram"]
            )
        self.assertEqual((code, questions), (0, []))
        self.assertEqual(commandes[0], SYSTEME)
        self.assertEqual(self.todo.execute.envs[0], arch_env("aur,zram"))

    def test_options_arch_absentes_aucune_posee(self):
        with mock.patch.object(TODO, "_est_arch", staticmethod(lambda: True)):
            code, commandes, questions, _ = self.lancer(self.TOUT)
        self.assertEqual((code, questions), (0, []))
        self.assertEqual(commandes[0], SYSTEME)
        self.assertEqual(self.todo.execute.envs[0], arch_env(""))

    def test_options_arch_ignorees_hors_arch(self):
        code, commandes, _, _ = self.lancer(self.TOUT + ["--arch-options", "aur"])
        self.assertEqual(code, 0)
        self.assertEqual(commandes[0], SYSTEME)

    def test_sans_mode_les_reponses_absentes_sont_demandees(self):
        # La cible est donnée, l'environnement et le reste sont demandés.
        code, _, questions, _ = self.lancer(
            ["--target", "18.0"], reponses=["1", "1", "n", "1", "n"]
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(questions), 5)
        version = todo_module.t("Choose a version:")
        self.assertFalse(any(version in q for q in questions))


class TestPycharmFerme(unittest.TestCase):
    """PyCharm s'ouvre sans bloquer : l'installation attend qu'il soit
    refermé, faute de quoi son analyse du projet, reprise à chaque fichier
    ajouté, ralentit l'installation."""

    def _attendre(self, reponses, pgrep):
        """Lance _wait_pycharm_closed ; rend (questions, appels pgrep, sortie).

        `pgrep` donne le code de chaque appel à pgrep, dans l'ordre : 0, un
        PyCharm tourne encore ; 1, plus aucun."""
        todo = TODO.__new__(TODO)
        questions, appels = [], []
        suite, codes = iter(reponses), iter(pgrep)

        def repondre(prompt=""):
            questions.append(prompt)
            return next(suite)

        def run(cmd, *args, **kwargs):
            appels.append(cmd)
            return subprocess.CompletedProcess(cmd, next(codes), "", "")

        sortie = io.StringIO()
        with (
            mock.patch.object(builtins, "input", repondre),
            mock.patch.object(todo_module.subprocess, "run", run),
            contextlib.redirect_stdout(sortie),
        ):
            todo._wait_pycharm_closed()
        return questions, appels, sortie.getvalue()

    def test_continues_once_pycharm_is_closed(self):
        questions, appels, _ = self._attendre([""], [1])
        self.assertEqual(len(questions), 1)
        self.assertEqual(appels, [["pgrep", "-f", "-i", "pycharm"]])

    def test_asks_again_while_pycharm_runs(self):
        questions, appels, sortie = self._attendre(["", ""], [0, 1])
        self.assertEqual(len(questions), 2)
        self.assertEqual(len(appels), 2)
        self.assertIn(
            todo_module.t("PyCharm is still running: close it before continuing."),
            sortie,
        )

    def test_c_continues_without_checking(self):
        questions, appels, _ = self._attendre(["c"], [])
        self.assertEqual(len(questions), 1)
        self.assertEqual(appels, [])

    def test_the_install_waits_for_pycharm_closed(self):
        """Le parcours entier : PyCharm ouvert, puis l'attente, puis
        seulement la commande d'installation."""
        todo = TODO.__new__(TODO)
        evenements = []

        class Execute:
            def exec_command_live(self, cmd, **kwargs):
                evenements.append(("lance", cmd))
                return 0

        todo.execute = Execute()
        # Version, environnement, type, système non, suite interactive,
        # PyCharm oui, Entrée.
        suite = iter(["1", "1", "1", "n", "1", "y", ""])

        def repondre(prompt=""):
            evenements.append(("question", prompt))
            return next(suite)

        def run(cmd, *args, **kwargs):
            if isinstance(cmd, str):
                # La commande d'installation passe par subprocess.run.
                evenements.append(("lance", cmd))
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if cmd[:1] == ["which"]:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return subprocess.CompletedProcess(cmd, 1, "", "")  # pgrep

        exists = os.path.exists
        with (
            mock.patch.object(builtins, "input", repondre),
            mock.patch.object(todo_module.subprocess, "run", run),
            # L'identité git a ses tests : TestIdentiteGit.
            mock.patch.object(TODO, "_proposer_identite_git", lambda self, **_: None),
            mock.patch.object(
                todo_module.os.path,
                "exists",
                lambda p: False if p == ".idea" else exists(p),
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            todo.prompt_install()
        rangs = {
            "pycharm": next(
                i
                for i, (k, v) in enumerate(evenements)
                if k == "lance" and "pycharm" in v
            ),
            "attente": next(
                i
                for i, (k, v) in enumerate(evenements)
                if k == "question" and "PyCharm" in v and "(c " in v
            ),
            "installation": next(
                i
                for i, (k, v) in enumerate(evenements)
                if k == "lance" and "--install_dev" in v
            ),
        }
        self.assertLess(rangs["pycharm"], rangs["attente"])
        self.assertLess(rangs["attente"], rangs["installation"])


class TestSondeSysteme(unittest.TestCase):
    """_systeme_manquant : ce que l'étape système poserait et qui manque."""

    def sonder(self, absentes=(), role=0):
        """`role` : code de psql, ou une exception qu'il lève."""
        self.appels = []

        def run(cmd, *a, **k):
            self.appels.append((cmd, k))
            if isinstance(role, BaseException):
                raise role
            return subprocess.CompletedProcess(cmd, role, "", "")

        with (
            mock.patch.object(
                todo_module.shutil,
                "which",
                lambda c, path=None: None if c in absentes else f"/usr/bin/{c}",
            ),
            mock.patch.object(todo_module.subprocess, "run", run),
        ):
            return SONDE_REELLE()

    def test_psql_ne_demande_jamais_de_mot_de_passe(self):
        # Une invite sur le terminal, tuée au délai, laisserait l'écho coupé.
        self.sonder()
        cmd, options = self.appels[0]
        self.assertIn("-w", cmd)
        self.assertEqual(options["env"].get("PGCONNECT_TIMEOUT"), "5")

    def test_delai_ou_erreur_valent_role_manquant(self):
        for erreur in (subprocess.TimeoutExpired("psql", 10), OSError()):
            with self.subTest(erreur=type(erreur).__name__):
                self.assertEqual(len(self.sonder(role=erreur)), 1)

    def test_tout_est_la(self):
        self.assertEqual(self.sonder(), [])

    def test_commandes_et_role_absents(self):
        manque = self.sonder(absentes=("node", "npm"), role=2)
        self.assertEqual(manque[:2] + [len(manque)], ["node", "npm", 3], manque)

    def test_sans_psql_le_role_n_est_pas_sonde(self):
        self.assertEqual(self.sonder(absentes=("psql",), role=2), ["psql"])


if __name__ == "__main__":
    unittest.main()
