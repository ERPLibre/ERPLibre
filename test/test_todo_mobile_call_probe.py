#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""TODO › Exécution › Mobile › Compiler la sonde d'appel (banc).

Aucun git, gradle ni adb ne part : la sortie de `git worktree list
--porcelain` est un texte écrit ici, le disque un prédicat ou un dossier
temporaire, l'exécuteur et le choix de l'appareil sont doublés. Les
chemins, branches, commits et numéros de série sont inventés.

Ce que ces tests gardent :

- les candidats : le dépôt principal d'abord, relatif à la racine, avec la
  branche du premier bloc de git quand `.git` est un lien de Google Repo ;
  un worktree sans la sonde, ou sans une de ses deux moitiés, est écarté ;
  une tête détachée n'a pas de branche ; aucun candidat sans la sonde ;
- la commande : MOBILE_APP_DIR, sans dépôt ni racine du workspace,
  CAP_TARGET, puis `--bench --call-probe`, valeurs citées pour le shell ;
- l'entrée : le choix du dépôt (Entrée prend le principal, 0 annule),
  l'appareil, la ligne qui dit ce qui est construit, et où allumer la
  sonde après une compilation réussie seulement ;
- l'appareil exigé : sans adb ou sans appareil prêt, rien ne se compile
  et la question « continuer sans cible » n'est pas posée, l'APK de la
  sonde s'installant toujours par `adb install`.
"""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.argv = ["todo.py"]

from script.todo import (  # noqa: E402
    mobile_adb,
    mobile_build,
    mobile_menu,
    todo_i18n,
)
from script.todo import mobile_call_probe as probe  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

ROOT = "/espace/erplibre_factice"
MAIN = f"{ROOT}/mobile/erplibre_home_mobile"
GITDIR = f"{ROOT}/.repo/projects/mobile/erplibre_home_mobile.git"
WT_PROBE = "/espace/wt/sonde"
WT_PLAIN = "/espace/wt/ordinaire"
WT_DETACHED = "/espace/wt/detache"
WT_HALF = "/espace/wt/moitie"
SERIE = "MOBTEST0001"

# Sous Google Repo, git nomme le dossier de `.repo/projects` à la place du
# dépôt principal.
PORCELAIN = f"""worktree {GITDIR}
HEAD 1111111111111111111111111111111111111111
branch refs/heads/dev/sonde_factice

worktree {WT_PLAIN}
HEAD 2222222222222222222222222222222222222222
branch refs/heads/dev/ordinaire

worktree {WT_PROBE}
HEAD 3333333333333333333333333333333333333333
branch refs/heads/dev/autre_sonde

worktree {WT_DETACHED}
HEAD 4444444444444444444444444444444444444444
detached

worktree {WT_HALF}
HEAD 5555555555555555555555555555555555555555
branch refs/heads/dev/moitie
prunable gitdir file points to non-existent location
"""


def _disque(*depots, moitie=()):
    """Le prédicat is_dir : chaque dépôt de `depots` porte les deux
    moitiés de la sonde, chaque dépôt de `moitie` seulement la web."""
    dossiers = set()
    for depot in depots:
        dossiers |= {os.path.join(depot, d) for d in probe.PROBE_DIRS}
    for depot in moitie:
        dossiers.add(os.path.join(depot, "src", "call_probe"))
    return lambda chemin: (
        os.path.normpath(os.path.join(ROOT, chemin))
        in {os.path.normpath(d) for d in dossiers}
    )


class LesCandidats(unittest.TestCase):
    def test_main_checkout_first_then_worktrees_with_the_probe(self):
        rendus = probe.candidates(
            PORCELAIN,
            ROOT,
            _disque(MAIN, WT_PROBE, WT_DETACHED, moitie=(WT_HALF,)),
        )
        self.assertEqual(
            [
                probe.Checkout(
                    probe.APP_MOBILE,
                    "dev/sonde_factice",
                    "1" * 40,
                    True,
                ),
                probe.Checkout(WT_PROBE, "dev/autre_sonde", "3" * 40, False),
                probe.Checkout(WT_DETACHED, None, "4" * 40, False),
            ],
            rendus,
        )

    def test_a_main_checkout_without_the_probe_is_left_out(self):
        rendus = probe.candidates(PORCELAIN, ROOT, _disque(WT_PROBE))
        self.assertEqual([WT_PROBE], [r.path for r in rendus])
        self.assertFalse(rendus[0].main)

    def test_none_carries_the_probe(self):
        self.assertEqual([], probe.candidates(PORCELAIN, ROOT, _disque()))

    def test_without_git_the_main_checkout_has_no_branch(self):
        (rendu,) = probe.candidates("", ROOT, _disque(MAIN))
        self.assertEqual(probe.Checkout(probe.APP_MOBILE, None, "", True), rendu)

    def test_a_block_with_the_main_path_names_its_branch(self):
        """Un dépôt principal qui est lui-même un worktree : sa branche est
        celle du bloc qui porte son chemin, et le premier bloc redevient un
        candidat."""
        autre = "/espace/clone_principal"
        texte = (
            f"worktree {autre}\nHEAD {'6' * 40}\nbranch refs/heads/main\n\n"
            f"worktree {MAIN}\nHEAD {'7' * 40}\nbranch refs/heads/dev/x\n"
        )
        rendus = probe.candidates(texte, ROOT, _disque(MAIN, autre))
        self.assertEqual(
            [(probe.APP_MOBILE, "dev/x"), (autre, "main")],
            [(r.path, r.branch) for r in rendus],
        )

    def test_a_bare_block_is_never_a_candidate(self):
        texte = (
            f"worktree {GITDIR}\nbare\n\n"
            f"worktree {WT_PROBE}\nHEAD {'3' * 40}\nbranch refs/heads/b\n"
        )
        rendus = probe.candidates(texte, ROOT, _disque(GITDIR, WT_PROBE))
        self.assertEqual([WT_PROBE], [r.path for r in rendus])


class LaCommande(unittest.TestCase):
    def test_the_command_names_the_checkout_and_the_target(self):
        self.assertEqual(
            "env -u ORG_GRADLE_PROJECT_slimApk -u ERPLIBRE_MANIFEST_PATH"
            " MOBILE_APP_DIR=mobile/erplibre_home_mobile"
            " BUNDLE_SKIP_REPOS=1 BUNDLE_SKIP_ERPLIBRE=1"
            f" CAP_TARGET={SERIE}"
            " ./mobile/compile_and_run.sh --bench --call-probe",
            probe.build_command(probe.APP_MOBILE, SERIE),
        )

    def test_values_are_quoted_and_no_target_unsets_it(self):
        commande = probe.build_command("/espace/wt/avec espace", None)
        self.assertIn("-u CAP_TARGET", commande)
        self.assertIn("MOBILE_APP_DIR='/espace/wt/avec espace' ", commande)
        self.assertNotIn("CAP_TARGET=", commande)

    def test_env_prefix_without_app_dir_is_unchanged(self):
        self.assertNotIn(
            "MOBILE_APP_DIR",
            mobile_build.env_prefix(mobile_build.NONE, target=SERIE),
        )


class LEntree(unittest.TestCase):
    """_mobile_call_probe_build sur un TODO sans __init__, la racine dans
    un dossier temporaire, git, l'appareil et l'exécuteur doublés."""

    def setUp(self):
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.racine = os.path.realpath(dossier.name)
        self.principal = os.path.join(self.racine, probe.APP_MOBILE)
        self.worktree = os.path.join(self.racine, "wt_sonde")

    def _sonde(self, depot):
        for d in probe.PROBE_DIRS:
            os.makedirs(os.path.join(depot, d))

    def _porcelain(self):
        return (
            f"worktree {self.principal}\nHEAD {'1' * 40}\n"
            "branch refs/heads/dev/sonde_factice\n\n"
            f"worktree {self.worktree}\nHEAD {'2' * 40}\ndetached\n"
        )

    def jouer(self, reponses, code=0, cible=(SERIE, True)):
        """(code rendu, exécuteur, choix de l'appareil, sortie)."""
        todo = TODO.__new__(TODO)
        todo.execute = mock.Mock()
        todo.execute.exec_command_live.return_value = code
        sortie = io.StringIO()
        with (
            mock.patch.object(mobile_menu, "RACINE", self.racine),
            mock.patch.object(
                probe, "worktree_porcelain", return_value=self._porcelain()
            ),
            mock.patch.object(
                TODO, "_ask_mobile_build_target", return_value=cible
            ) as appareil,
            mock.patch("builtins.input", side_effect=reponses) as entree,
            contextlib.redirect_stdout(sortie),
        ):
            rendu = todo._mobile_call_probe_build()
        self.invites = [appel[0][0] for appel in entree.call_args_list]
        return rendu, todo.execute, appareil, sortie.getvalue()

    def test_enter_builds_the_main_checkout_on_the_chosen_device(self):
        self._sonde(self.principal)
        self._sonde(self.worktree)
        rendu, execute, appareil, sortie = self.jouer([""])
        self.assertEqual(0, rendu)
        appareil.assert_called_once_with(serial_required=True)
        execute.exec_command_live.assert_called_once_with(
            probe.build_command(probe.APP_MOBILE, SERIE),
            source_erplibre=False,
        )
        self.assertIn(f"[1] {probe.APP_MOBILE} (dev/sonde_factice)", sortie)
        self.assertIn(f"[2] {self.worktree} (detached at {'2' * 12})", sortie)
        annonce = sortie.index("Building the bench APK with the call probe")
        self.assertLess(annonce, sortie.index("To switch the probe on"))
        self.assertIn("Options › About & maintenance › Call probe", sortie)

    def test_a_number_picks_a_worktree(self):
        self._sonde(self.principal)
        self._sonde(self.worktree)
        _, execute, _, sortie = self.jouer(["9", "2"])
        self.assertEqual("Checkout number, Enter for 1, 0 to cancel: ", self.invites[0])
        self.assertIn("Unknown choice: 9", sortie)
        commande = execute.exec_command_live.call_args[0][0]
        self.assertIn(f" MOBILE_APP_DIR={self.worktree} ", commande)

    def test_without_the_main_checkout_enter_asks_again(self):
        os.makedirs(self.principal)
        self._sonde(self.worktree)
        _, execute, _, sortie = self.jouer(["", "1"])
        self.assertEqual(["Checkout number, 0 to cancel: "] * 2, self.invites)
        self.assertIn("Unknown choice: ", sortie)
        commande = execute.exec_command_live.call_args[0][0]
        self.assertIn(f" MOBILE_APP_DIR={self.worktree} ", commande)

    def test_zero_cancels_before_the_device(self):
        self._sonde(self.principal)
        rendu, execute, appareil, sortie = self.jouer(["0"])
        self.assertIsNone(rendu)
        appareil.assert_not_called()
        execute.exec_command_live.assert_not_called()
        self.assertIn("Build cancelled.", sortie)

    def test_a_cancelled_device_builds_nothing(self):
        self._sonde(self.principal)
        rendu, execute, _, sortie = self.jouer([""], cible=(None, False))
        self.assertIsNone(rendu)
        execute.exec_command_live.assert_not_called()
        self.assertNotIn("Building the bench APK", sortie)

    def test_a_failed_build_does_not_say_where_to_switch_it_on(self):
        self._sonde(self.principal)
        rendu, _, _, sortie = self.jouer([""], code=1)
        self.assertEqual(1, rendu)
        self.assertNotIn("To switch the probe on", sortie)

    def test_no_checkout_with_the_probe_says_so_in_one_line(self):
        os.makedirs(self.principal)
        rendu, execute, appareil, sortie = self.jouer([])
        self.assertIsNone(rendu)
        appareil.assert_not_called()
        execute.exec_command_live.assert_not_called()
        self.assertEqual(1, len(sortie.strip().splitlines()))
        self.assertIn("dev/mobile_call_probe", sortie)

    def test_an_app_not_cloned_is_named(self):
        rendu, _, appareil, sortie = self.jouer([])
        self.assertIsNone(rendu)
        appareil.assert_not_called()
        self.assertIn("The mobile app is not cloned", sortie)

    def test_every_sentence_has_fr_and_en(self):
        """Les phrases coupées sur plusieurs lignes échappent à la lecture
        des clés de LesTraductions (test_todo_mobile_adb)."""
        for cle in (
            "Mobile - Compile the call probe (bench)",
            "No checkout of the mobile app carries the call probe: it lives"
            " on dev/mobile_call_probe until it is merged.",
            "App checkouts that carry the call probe:",
            "detached at {head}",
            "outside git",
            "Checkout number, Enter for {number}, 0 to cancel: ",
            "Checkout number, 0 to cancel: ",
            "Building the bench APK with the call probe: cleartext HTTP,"
            " trust in the user CAs and the probe, off until switched on.",
            "To switch the probe on: Options › About & maintenance › Call"
            " probe (bench), in developer mode; it takes effect at the next"
            " app start.",
            "adb is not installed: this APK is installed by adb, nothing is built.",
            "This APK is installed by adb on a ready device: nothing is built.",
        ):
            with self.subTest(cle=cle):
                entree = todo_i18n.TRANSLATIONS[cle]
                self.assertTrue(entree["en"].endswith(cle), entree["en"])
                self.assertTrue(entree["fr"].strip())


class LAppareilExige(unittest.TestCase):
    """_ask_mobile_build_target(serial_required=True), adb doublé."""

    ADB = "/opt/invented/platform-tools/adb"

    def setUp(self):
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)

    def demander(self, adb, appareils, reponses=()):
        """(rendu, invites posées, sortie)."""
        todo = TODO.__new__(TODO)
        sortie = io.StringIO()
        with (
            mock.patch.object(mobile_adb, "adb_path", return_value=adb),
            mock.patch.object(mobile_adb, "devices", return_value=list(appareils)),
            mock.patch("builtins.input", side_effect=reponses) as entree,
            contextlib.redirect_stdout(sortie),
        ):
            rendu = todo._ask_mobile_build_target(serial_required=True)
        invites = [appel[0][0] for appel in entree.call_args_list]
        return rendu, invites, sortie.getvalue()

    def test_without_adb_nothing_is_built(self):
        rendu, invites, sortie = self.demander(None, [])
        self.assertEqual((None, False), rendu)
        self.assertEqual([], invites)
        self.assertIn("this APK is installed by adb", sortie)
        self.assertNotIn("Capacitor", sortie)

    def test_without_a_ready_device_no_question_is_asked(self):
        non_autorise = mobile_adb.Appareil(SERIE, "unauthorized", "usb")
        for appareils in ([], [non_autorise]):
            with self.subTest(appareils=appareils):
                rendu, invites, sortie = self.demander(self.ADB, appareils)
                self.assertEqual((None, False), rendu)
                self.assertEqual([], invites)
                self.assertIn("installed by adb on a ready device", sortie)
                self.assertNotIn("Capacitor", sortie)

    def test_one_ready_device_is_taken(self):
        pret = mobile_adb.Appareil(SERIE, "device", "usb", "TESTPHONE_A")
        rendu, invites, _ = self.demander(self.ADB, [pret])
        self.assertEqual((SERIE, True), rendu)
        self.assertEqual([], invites)


if __name__ == "__main__":
    unittest.main()
