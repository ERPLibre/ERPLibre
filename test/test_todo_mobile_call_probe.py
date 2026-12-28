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
  sonde s'installant toujours par `adb install` ;
- le verdict du journal : `join_ignored` et sa raison, `join_refused`, un
  événement de la page qui dit l'appel parti, un `activity_create` seul
  qui dit le join gardé, ou rien, lus dans des lignes de logcat natives et
  de console écrites ici ; une heure de départ écarte les lignes plus
  anciennes ;
- l'épreuve : le tampon vidé avant `am start -n <paquet>/.MainActivity
  --es spike_join <canal>`, le journal relu jusqu'au premier verdict ou au
  délai, un join gardé relu jusqu'à la page, un lancement refusé sans
  lecture du journal ; un tampon qui refuse de se vider fait dater les
  lignes par l'heure du téléphone, et sans elle rien ne se lance ;
- l'action après l'appareil : Entrée compile, [2] vérifie sans compiler,
  0 annule, le canal 4 par défaut, et un appareil refusé ne pose pas la
  question ;
- the bench question first: Enter takes the probe, 0 cancels, another
  answer asks again; [2] offers only the checkouts whose vite.config.ts
  reads CALL_VOICE, builds `CALL_VOICE=1 compile_and_run.sh --bench` on
  the chosen device, asks no action, and gives the m5 command after a
  build that succeeds only.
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

    def test_a_checkout_reads_call_voice_from_its_vite_config(self):
        fichiers = {
            f"{WT_PROBE}/vite.config.ts": 'const v = process.env["CALL_VOICE"];',
            f"{WT_PLAIN}/vite.config.ts": "export default {};",
        }
        self.assertTrue(probe.carries_voice(WT_PROBE, fichiers.get))
        self.assertFalse(probe.carries_voice(WT_PLAIN, fichiers.get))
        self.assertFalse(probe.carries_voice(WT_HALF, fichiers.get))
        rendus = probe.candidates(
            PORCELAIN,
            ROOT,
            _disque(),
            carries=lambda chemin: probe.carries_voice(chemin, fichiers.get),
        )
        self.assertEqual([WT_PROBE], [r.path for r in rendus])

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
            f" VITE_DEBUG_DEV=false CAP_TARGET={SERIE}"
            " ./mobile/compile_and_run.sh --bench --call-probe",
            probe.build_command(probe.APP_MOBILE, SERIE),
        )

    def test_the_voice_command_runs_the_bench_under_call_voice(self):
        self.assertEqual(
            "env -u ORG_GRADLE_PROJECT_slimApk -u ERPLIBRE_MANIFEST_PATH"
            " MOBILE_APP_DIR=mobile/erplibre_home_mobile"
            " BUNDLE_SKIP_REPOS=1 BUNDLE_SKIP_ERPLIBRE=1"
            f" VITE_DEBUG_DEV=false CAP_TARGET={SERIE}"
            " CALL_VOICE=1 ./mobile/compile_and_run.sh --bench",
            probe.build_command(probe.APP_MOBILE, SERIE, voice=True),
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


# Des lignes de `adb logcat -d` au format par défaut : le natif écrit sous
# l'étiquette SpikeCall, la page sous Capacitor/Console. Horodatages et pid
# inventés.
NATIF = "12-20 10:00:00.100  4321  4321 I SpikeCall: [spike] "
CONSOLE = (
    "12-20 10:00:01.200  4321  4321 I Capacitor/Console: File:"
    " https://localhost/assets/index.js - Line 1 - Msg: [spike] "
)
BRUIT = "12-20 10:00:00.050  1000  1000 I ActivityManager: Start proc 4321"


class LeVerdict(unittest.TestCase):
    def test_join_ignored_gives_its_reason(self):
        for raison in ("not_debuggable", "probe_off"):
            with self.subTest(raison=raison):
                lignes = [
                    BRUIT,
                    NATIF + '{"kind":"join_ignored","reason":"%s","t":1}' % raison,
                ]
                self.assertEqual(
                    probe.Verdict(probe.IGNORED, raison),
                    probe.launch_verdict(lignes),
                )

    def test_a_page_join_line_means_accepted(self):
        for sorte in ("boot_join", "join_start", "joined"):
            with self.subTest(sorte=sorte):
                lignes = [
                    NATIF + '{"kind":"activity_create","t":1}',
                    CONSOLE + '{"t":2,"kind":"%s","channelId":4}' % sorte,
                ]
                self.assertEqual(
                    probe.Verdict(probe.ACCEPTED, sorte),
                    probe.launch_verdict(lignes),
                )

    def test_join_refused_is_its_own_verdict(self):
        lignes = [CONSOLE + '{"t":2,"kind":"join_refused","reason":"no_bench_source"}']
        self.assertEqual(
            probe.Verdict(probe.REFUSED, "no_bench_source"),
            probe.launch_verdict(lignes),
        )

    def test_activity_create_alone_means_the_join_was_kept(self):
        """CallProbe écrit activity_create puis, s'il jette le join,
        join_ignored dans le même appel : la première seule dit le join
        gardé, avant que la page ne le lise."""
        creation = NATIF + '{"kind":"activity_create","t":1}'
        self.assertEqual(
            probe.Verdict(probe.KEPT), probe.launch_verdict([BRUIT, creation])
        )
        ignore = NATIF + '{"kind":"join_ignored","reason":"not_debuggable","t":1}'
        self.assertEqual(
            probe.Verdict(probe.IGNORED, "not_debuggable"),
            probe.launch_verdict([creation, ignore]),
        )

    def test_since_drops_older_and_undated_lines(self):
        ancien = NATIF + '{"kind":"join_ignored","reason":"probe_off","t":4999}'
        sans_heure = NATIF + '{"kind":"join_ignored","reason":"probe_off"}'
        vrai = NATIF + '{"kind":"join_ignored","reason":"probe_off","t":true}'
        recent = CONSOLE + '{"t":5000,"kind":"boot_join","channelId":4}'
        self.assertEqual(
            probe.Verdict(probe.ACCEPTED, "boot_join"),
            probe.launch_verdict(
                [ancien, sans_heure, vrai, recent], since_ms=5000
            ),
        )
        self.assertEqual(
            probe.IGNORED, probe.launch_verdict([ancien, recent]).kind
        )

    def test_the_first_decisive_line_wins(self):
        lignes = [
            NATIF + '{"kind":"join_ignored","reason":"probe_off","t":1}',
            CONSOLE + '{"t":2,"kind":"boot_join","channelId":4}',
        ]
        self.assertEqual(probe.IGNORED, probe.launch_verdict(lignes).kind)

    def test_nothing_decisive_is_unseen(self):
        for lignes in (
            [],
            [BRUIT],
            [NATIF + '{"kind":"webview_pause","t":1}'],
            [NATIF + '{"kind":"join_ignored"'],
            [NATIF + "[1, 2]"],
            ["join_ignored probe_off sans la marque"],
        ):
            with self.subTest(lignes=lignes):
                self.assertEqual(
                    probe.Verdict(probe.UNSEEN), probe.launch_verdict(lignes)
                )

    def test_text_after_the_object_is_ignored(self):
        ligne = NATIF + '{"kind":"join_ignored","reason":"probe_off"} (suite)'
        self.assertEqual(
            {"kind": "join_ignored", "reason": "probe_off"},
            probe.spike_event(ligne),
        )

    def test_a_channel_is_a_positive_number(self):
        for texte, attendu in (
            ("4", True),
            ("12", True),
            ("0", False),
            ("", False),
            ("-4", False),
            ("4a", False),
            ("٤", False),
        ):
            with self.subTest(texte=texte):
                self.assertEqual(attendu, probe.valid_channel(texte))


ADB = "/opt/invented/platform-tools/adb"
PAQUET = "org.example.sonde"
LANCEMENT = f"-s {SERIE} shell am start -n {PAQUET}/.MainActivity --es spike_join 4"
ARRET = f"-s {SERIE} shell am force-stop {PAQUET}"
DEMARRE = "Starting: Intent { cmp=org.example.sonde/.MainActivity (has extras) }\n"


class Resultat:
    def __init__(self, code, sortie, erreur=""):
        self.returncode = code
        self.stdout = sortie
        self.stderr = erreur


class FauxRun:
    """Double de subprocess.run : `reponses` associe les arguments après
    l'exécutable à une liste de (code, sortie), servis dans l'ordre, le
    dernier restant. Retient chaque commande."""

    def __init__(self, reponses):
        self.reponses = {k: list(v) for k, v in reponses.items()}
        self.commandes = []

    def __call__(self, argv, **_kw):
        cle = " ".join(argv[1:])
        self.commandes.append(cle)
        if cle not in self.reponses:
            raise AssertionError(f"commande imprévue : {cle}")
        file = self.reponses[cle]
        return Resultat(*(file.pop(0) if len(file) > 1 else file[0]))


class Horloge:
    """time.monotonic et time.sleep doublés : dormir avance l'horloge."""

    def __init__(self):
        self.maintenant = 100.0
        self.sommes = []

    def __call__(self):
        return self.maintenant

    def dormir(self, duree):
        self.sommes.append(duree)
        self.maintenant += duree


class LEpreuve(unittest.TestCase):
    def epreuver(
        self, journaux, lancement=(0, DEMARRE), vidage=(0, ""), date=None, arret=(0, "")
    ):
        """(rendu, commandes, horloge) de check_launch, `journaux` servis
        un par lecture du journal ; `date`, la réponse de `date +%s` ;
        `arret`, celle de `am force-stop`."""
        reponses = {
            ARRET: [arret],
            f"-s {SERIE} logcat -c": [vidage],
            LANCEMENT: [lancement],
            f"-s {SERIE} logcat -d": [(0, j) for j in journaux],
        }
        if date is not None:
            reponses[f"-s {SERIE} shell date +%s"] = [date]
        run = FauxRun(reponses)
        horloge = Horloge()
        rendu = probe.check_launch(
            SERIE,
            PAQUET,
            "4",
            adb=ADB,
            run=run,
            dormir=horloge.dormir,
            horloge=horloge,
        )
        return rendu, run.commandes, horloge

    def test_the_app_is_stopped_then_the_buffer_cleared_then_launched(self):
        ignore = NATIF + '{"kind":"join_ignored","reason":"probe_off","t":1}\n'
        (lancee, message, verdict), commandes, horloge = self.epreuver(
            ["", BRUIT + "\n" + ignore]
        )
        self.assertTrue(lancee)
        self.assertIn("Starting:", message)
        self.assertEqual(probe.Verdict(probe.IGNORED, "probe_off"), verdict)
        self.assertEqual(
            [
                ARRET,
                f"-s {SERIE} logcat -c",
                LANCEMENT,
                f"-s {SERIE} logcat -d",
                f"-s {SERIE} logcat -d",
            ],
            commandes,
        )
        self.assertEqual([probe.POLL_S], horloge.sommes)

    def test_nothing_seen_stops_at_the_delay(self):
        (lancee, _, verdict), commandes, horloge = self.epreuver([BRUIT])
        self.assertTrue(lancee)
        self.assertEqual(probe.Verdict(probe.UNSEEN), verdict)
        self.assertEqual(probe.WAIT_S, sum(horloge.sommes))
        lectures = commandes.count(f"-s {SERIE} logcat -d")
        self.assertEqual(int(probe.WAIT_S / probe.POLL_S) + 1, lectures)

    def test_a_kept_join_waits_for_the_page(self):
        creation = NATIF + '{"kind":"activity_create","t":1}\n'
        page = CONSOLE + '{"t":2,"kind":"boot_join","channelId":4}\n'
        (_, _, verdict), _, horloge = self.epreuver(
            [creation, creation, creation + page]
        )
        self.assertEqual(probe.Verdict(probe.ACCEPTED, "boot_join"), verdict)
        self.assertEqual([probe.POLL_S] * 2, horloge.sommes)
        (_, _, verdict), _, horloge = self.epreuver([creation])
        self.assertEqual(probe.Verdict(probe.KEPT), verdict)
        self.assertEqual(probe.WAIT_S, sum(horloge.sommes))

    def test_a_buffer_not_cleared_is_dated_by_the_phone(self):
        """Une ligne d'une épreuve antérieure, restée dans le tampon, ne
        décide pas : seule compte celle qui suit l'heure du téléphone."""
        ancien = NATIF + '{"kind":"join_ignored","reason":"probe_off","t":4999000}\n'
        page = CONSOLE + '{"t":5000200,"kind":"boot_join","channelId":4}\n'
        (lancee, _, verdict), commandes, _ = self.epreuver(
            [ancien, ancien + page],
            vidage=(1, "failed to clear the 'main' log"),
            date=(0, "5000\n"),
        )
        self.assertTrue(lancee)
        self.assertEqual(probe.Verdict(probe.ACCEPTED, "boot_join"), verdict)
        self.assertEqual(
            [
                ARRET,
                f"-s {SERIE} logcat -c",
                f"-s {SERIE} shell date +%s",
                LANCEMENT,
            ],
            commandes[:4],
        )

    def test_a_log_neither_cleared_nor_dated_launches_nothing(self):
        (lancee, message, verdict), commandes, _ = self.epreuver(
            [""], vidage=(1, "failed to clear"), date=(1, "")
        )
        self.assertFalse(lancee)
        self.assertEqual("failed to clear", message)
        self.assertEqual(probe.Verdict(probe.NO_LOG, "failed to clear"), verdict)
        self.assertNotIn(LANCEMENT, commandes)

    def test_an_app_not_stopped_clears_nothing_and_launches_nothing(self):
        (lancee, message, verdict), commandes, _ = self.epreuver(
            [""], arret=(1, "error: device offline")
        )
        self.assertFalse(lancee)
        self.assertEqual("error: device offline", message)
        self.assertEqual(
            probe.Verdict(probe.NOT_STOPPED, "error: device offline"), verdict
        )
        self.assertEqual([ARRET], commandes)

    def test_a_refused_launch_reads_no_log(self):
        refus = (0, "Error type 3\nError: Activity class does not exist.\n")
        (lancee, message, verdict), commandes, _ = self.epreuver([""], lancement=refus)
        self.assertFalse(lancee)
        self.assertIn("does not exist", message)
        self.assertEqual(probe.UNSEEN, verdict.kind)
        self.assertNotIn(f"-s {SERIE} logcat -d", commandes)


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

    def jouer(self, reponses, code=0, cible=(SERIE, True), epreuve=None, banc=""):
        """(code rendu, exécuteur, choix de l'appareil, sortie).
        `epreuve` est le rendu de check_launch, doublé dans self.epreuve.
        `banc`, the answer to the bench question that comes first, goes
        before `reponses`, and its prompt stays out of self.invites; None
        leaves that question to `reponses` and its prompt in."""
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
            mock.patch.object(mobile_adb, "adb_path", return_value=ADB),
            mock.patch.object(
                probe,
                "check_launch",
                return_value=epreuve or (True, DEMARRE, probe.Verdict(probe.UNSEEN)),
            ) as self.epreuve,
            mock.patch(
                "builtins.input",
                side_effect=reponses if banc is None else [banc, *reponses],
            ) as entree,
            contextlib.redirect_stdout(sortie),
        ):
            rendu = todo._mobile_call_probe_build()
        self.invites = [appel[0][0] for appel in entree.call_args_list]
        if banc is not None:
            self.invites = self.invites[1:]
        return rendu, todo.execute, appareil, sortie.getvalue()

    def test_enter_builds_the_main_checkout_on_the_chosen_device(self):
        self._sonde(self.principal)
        self._sonde(self.worktree)
        rendu, execute, appareil, sortie = self.jouer(["", ""])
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
        _, execute, _, sortie = self.jouer(["9", "2", ""])
        self.assertEqual("Checkout number, Enter for 1, 0 to cancel: ", self.invites[0])
        self.assertIn("Unknown choice: 9", sortie)
        commande = execute.exec_command_live.call_args[0][0]
        self.assertIn(f" MOBILE_APP_DIR={self.worktree} ", commande)

    def test_without_the_main_checkout_enter_asks_again(self):
        os.makedirs(self.principal)
        self._sonde(self.worktree)
        _, execute, _, sortie = self.jouer(["", "1", ""])
        self.assertEqual(["Checkout number, 0 to cancel: "] * 2, self.invites[:2])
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
        rendu, _, _, sortie = self.jouer(["", "1"], code=1)
        self.assertEqual(1, rendu)
        self.assertNotIn("To switch the probe on", sortie)

    def test_no_checkout_with_the_probe_says_so_in_one_line(self):
        os.makedirs(self.principal)
        rendu, execute, appareil, sortie = self.jouer([])
        self.assertIsNone(rendu)
        appareil.assert_not_called()
        execute.exec_command_live.assert_not_called()
        lignes = sortie.strip().splitlines()
        self.assertEqual("Which call bench to build:", lignes[0])
        self.assertEqual(1, len(lignes[3:]))
        self.assertIn("dev/mobile_call_probe", lignes[3])

    def test_the_action_comes_after_the_device(self):
        self._sonde(self.principal)
        rendu, execute, _, sortie = self.jouer(["", "1"])
        self.assertEqual(0, rendu)
        self.assertEqual("Action, Enter for 1, 0 to cancel: ", self.invites[1])
        self.assertLess(
            sortie.index("What to do with the call probe:"),
            sortie.index("Building the bench APK"),
        )
        self.assertIn("[2] Check that a bench launch is ignored", sortie)
        execute.exec_command_live.assert_called_once()
        self.epreuve.assert_not_called()

    def test_zero_at_the_action_does_nothing(self):
        self._sonde(self.principal)
        rendu, execute, _, sortie = self.jouer(["", "0"])
        self.assertIsNone(rendu)
        execute.exec_command_live.assert_not_called()
        self.epreuve.assert_not_called()
        self.assertIn("Cancelled.", sortie)

    def test_an_unknown_action_asks_again(self):
        self._sonde(self.principal)
        _, execute, _, sortie = self.jouer(["", "7", "1"])
        self.assertIn("Unknown choice: 7", sortie)
        self.assertEqual(2, self.invites.count("Action, Enter for 1, 0 to cancel: "))
        execute.exec_command_live.assert_called_once()

    def test_a_refused_device_asks_no_action(self):
        self._sonde(self.principal)
        rendu, execute, _, sortie = self.jouer([""], cible=(None, False))
        self.assertIsNone(rendu)
        self.assertEqual(["Checkout number, Enter for 1, 0 to cancel: "], self.invites)
        self.assertNotIn("What to do with the call probe", sortie)
        self.epreuve.assert_not_called()

    def test_the_check_builds_nothing_and_defaults_to_channel_4(self):
        self._sonde(self.principal)
        ignore = probe.Verdict(probe.IGNORED, "not_debuggable")
        rendu, execute, _, sortie = self.jouer(
            ["", "2", ""], epreuve=(True, DEMARRE, ignore)
        )
        self.assertEqual(ignore, rendu)
        execute.exec_command_live.assert_not_called()
        self.epreuve.assert_called_once_with(
            SERIE, mobile_adb.PAQUET_DEFAUT, "4", adb=ADB
        )
        self.assertEqual(
            "Channel id for spike_join, Enter for 4, 0 to cancel: ",
            self.invites[2],
        )
        self.assertIn(f"Launching {mobile_adb.PAQUET_DEFAUT} with spike_join=4", sortie)
        self.assertIn(
            "✓ join_ignored (not_debuggable): the probe refused the launch,"
            " as expected.",
            sortie,
        )
        self.assertNotIn("Building the bench APK", sortie)

    def test_the_check_takes_a_typed_channel(self):
        self._sonde(self.principal)
        _, _, _, sortie = self.jouer(["", "2", "x4", "0012"])
        self.assertIn("Unknown choice: x4", sortie)
        self.assertEqual("0012", self.epreuve.call_args[0][2])

    def test_zero_at_the_channel_checks_nothing(self):
        self._sonde(self.principal)
        rendu, _, _, sortie = self.jouer(["", "2", "0"])
        self.assertIsNone(rendu)
        self.epreuve.assert_not_called()
        self.assertIn("Cancelled.", sortie)

    def test_each_verdict_says_its_line(self):
        self._sonde(self.principal)
        for verdict, attendu in (
            (
                probe.Verdict(probe.ACCEPTED, "boot_join"),
                "⚠ boot_join: the probe accepted the launch",
            ),
            (
                probe.Verdict(probe.REFUSED, "no_bench_source"),
                "⚠ join_refused (no_bench_source): the probe accepted",
            ),
            (
                probe.Verdict(probe.KEPT),
                "⚠ activity_create without join_ignored: the probe kept the"
                " launch",
            ),
            (
                probe.Verdict(probe.UNSEEN),
                f"Nothing seen in {probe.WAIT_S} s: an APK without the probe,"
                " or the app did not start.\n",
            ),
        ):
            with self.subTest(verdict=verdict):
                rendu, _, _, sortie = self.jouer(
                    ["", "2", ""], epreuve=(True, DEMARRE, verdict)
                )
                self.assertEqual(verdict, rendu)
                self.assertIn(attendu, sortie)

    def test_nothing_seen_no_longer_advises_a_force_stop(self):
        """Le démarrage est toujours froid : la ligne de « rien vu » ne
        conseille plus de fermer l'application."""
        self._sonde(self.principal)
        _, _, _, sortie = self.jouer(["", "2", ""])
        ligne = next(x for x in sortie.splitlines() if "Nothing seen" in x)
        self.assertNotIn("force-stop", ligne)
        self.assertNotIn("close it", ligne)

    def test_the_check_announces_the_stop_before_acting(self):
        self._sonde(self.principal)
        _, _, _, sortie = self.jouer(["", "2", ""])
        annonce = (
            "The app will be closed (am force-stop) to start cold; a call in"
            " progress on the phone would be cut off."
        )
        self.assertIn(annonce, sortie)
        self.assertLess(sortie.index(annonce), sortie.index("Launching"))
        self.assertLess(sortie.index(annonce), sortie.index("Nothing seen"))
        self.epreuve.assert_called_once()

    def test_an_app_not_stopped_is_named(self):
        self._sonde(self.principal)
        rendu, _, _, sortie = self.jouer(
            ["", "2", ""],
            epreuve=(
                False,
                "error: device offline",
                probe.Verdict(probe.NOT_STOPPED, "error: device offline"),
            ),
        )
        self.assertIsNone(rendu)
        self.assertIn(
            "⚠ The app could not be stopped (error: device offline): nothing"
            " was launched.",
            sortie,
        )
        self.assertNotIn("The launch failed", sortie)

    def test_a_failed_launch_is_named(self):
        self._sonde(self.principal)
        rendu, _, _, sortie = self.jouer(
            ["", "2", ""],
            epreuve=(
                False,
                "Error: Activity class does not exist.",
                probe.Verdict(probe.UNSEEN),
            ),
        )
        self.assertIsNone(rendu)
        self.assertIn(
            "⚠ The launch failed: Error: Activity class does not exist.", sortie
        )

    def test_a_log_that_cannot_be_cleared_is_named(self):
        self._sonde(self.principal)
        rendu, _, _, sortie = self.jouer(
            ["", "2", ""],
            epreuve=(
                False,
                "failed to clear",
                probe.Verdict(probe.NO_LOG, "failed to clear"),
            ),
        )
        self.assertIsNone(rendu)
        self.assertIn(
            "⚠ The log could not be cleared (failed to clear) nor the"
            " phone's time read: nothing was launched.",
            sortie,
        )
        self.assertNotIn("The launch failed", sortie)

    def _voix(self, depot, lit=True):
        """A vite.config.ts in `depot`, which reads CALL_VOICE when `lit`."""
        os.makedirs(depot, exist_ok=True)
        texte = 'process.env["CALL_VOICE"] === "1"' if lit else "export default {}"
        Path(depot, probe.VOICE_FILE).write_text(texte, encoding="utf-8")

    def test_the_bench_question_comes_first_and_enter_takes_the_probe(self):
        self._sonde(self.principal)
        rendu, execute, _, sortie = self.jouer(["", "", ""], banc=None)
        self.assertEqual(0, rendu)
        self.assertEqual("Bench, Enter for 1, 0 to cancel: ", self.invites[0])
        self.assertEqual(
            "Checkout number, Enter for 1, 0 to cancel: ", self.invites[1]
        )
        self.assertIn("[1] The call probe of phase 0 (default)", sortie)
        self.assertIn(
            "[2] The real app with voice calls on (CALL_VOICE=1, for m5 --app call)",
            sortie,
        )
        self.assertLess(
            sortie.index("Which call bench to build:"),
            sortie.index("App checkouts that carry the call probe:"),
        )
        execute.exec_command_live.assert_called_once_with(
            probe.build_command(probe.APP_MOBILE, SERIE),
            source_erplibre=False,
        )

    def test_zero_at_the_bench_builds_nothing(self):
        self._sonde(self.principal)
        rendu, execute, appareil, sortie = self.jouer([], banc="0")
        self.assertIsNone(rendu)
        appareil.assert_not_called()
        execute.exec_command_live.assert_not_called()
        self.assertIn("Cancelled.", sortie)
        self.assertNotIn("App checkouts", sortie)

    def test_an_unknown_bench_asks_again(self):
        self._sonde(self.principal)
        _, execute, _, sortie = self.jouer(["3", "1", "", ""], banc=None)
        self.assertIn("Unknown choice: 3", sortie)
        self.assertEqual(2, self.invites.count("Bench, Enter for 1, 0 to cancel: "))
        execute.exec_command_live.assert_called_once()

    def test_the_voice_bench_builds_only_a_checkout_that_reads_call_voice(self):
        self._sonde(self.principal)
        self._sonde(self.worktree)
        self._voix(self.principal, lit=False)
        self._voix(self.worktree)
        rendu, execute, appareil, sortie = self.jouer(["", "1"], banc="2")
        self.assertEqual(0, rendu)
        appareil.assert_called_once_with(serial_required=True)
        self.assertIn(
            "App checkouts that turn voice calls on with CALL_VOICE=1:", sortie
        )
        self.assertIn(f"[1] {self.worktree} (detached at {'2' * 12})", sortie)
        self.assertNotIn(f"{probe.APP_MOBILE} (", sortie)
        self.assertEqual(["Checkout number, 0 to cancel: "] * 2, self.invites)
        execute.exec_command_live.assert_called_once_with(
            probe.build_command(self.worktree, SERIE, voice=True),
            source_erplibre=False,
        )
        annonce = sortie.index("Building the bench APK of the app with voice calls on")
        self.assertLess(
            annonce,
            sortie.index(
                f"long_test/mobile_bench_calls_spike.py --serial {SERIE}"
                " --measure m5 --app call"
            ),
        )
        self.assertNotIn("What to do with the call probe", sortie)
        self.assertNotIn("To switch the probe on", sortie)
        self.epreuve.assert_not_called()

    def test_enter_takes_the_main_checkout_for_the_voice_bench(self):
        self._voix(self.principal)
        _, execute, _, _ = self.jouer([""], banc="2")
        self.assertEqual(
            "Checkout number, Enter for 1, 0 to cancel: ", self.invites[0]
        )
        commande = execute.exec_command_live.call_args[0][0]
        self.assertIn(f" MOBILE_APP_DIR={probe.APP_MOBILE} ", commande)
        self.assertTrue(commande.endswith(probe.VOICE_COMMAND), commande)

    def test_no_checkout_reads_call_voice_says_so_in_one_line(self):
        self._sonde(self.principal)
        rendu, execute, appareil, sortie = self.jouer([], banc="2")
        self.assertIsNone(rendu)
        appareil.assert_not_called()
        execute.exec_command_live.assert_not_called()
        lignes = sortie.strip().splitlines()
        self.assertEqual(1, len(lignes[3:]))
        self.assertIn("vite.config.ts must turn voice calls on", lignes[3])

    def test_a_failed_voice_build_gives_no_m5_line(self):
        self._voix(self.principal)
        rendu, _, _, sortie = self.jouer([""], code=1, banc="2")
        self.assertEqual(1, rendu)
        self.assertNotIn("--measure m5", sortie)

    def test_a_cancelled_device_builds_no_voice_bench(self):
        self._voix(self.principal)
        rendu, execute, _, sortie = self.jouer([""], cible=(None, False), banc="2")
        self.assertIsNone(rendu)
        execute.exec_command_live.assert_not_called()
        self.assertNotIn("Building the bench APK", sortie)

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
            "What to do with the call probe:",
            "Build and install the bench APK with the probe (default)",
            "Check that a bench launch is ignored",
            "Action, Enter for 1, 0 to cancel: ",
            "Channel id for spike_join, Enter for {channel}, 0 to cancel: ",
            "Launching {package} with spike_join={channel}, then reading the"
            " log for up to {seconds} s.",
            "The launch failed: {message}",
            "✓ join_ignored ({reason}): the probe refused the launch, as expected.",
            "⚠ {event}: the probe accepted the launch, a debuggable build"
            " with the probe on; such a launch joins the call.",
            "⚠ join_refused ({reason}): the probe accepted the launch, a"
            " debuggable build with the probe on; only the page refused it,"
            " and with the bench account it joins the call.",
            "⚠ activity_create without join_ignored: the probe kept the"
            " launch, a debuggable build with the probe on; the page joins"
            " the call once it has started.",
            "Nothing seen in {seconds} s: an APK without the probe, or the"
            " app did not start.",
            "The app will be closed (am force-stop) to start cold; a call in"
            " progress on the phone would be cut off.",
            "The app could not be stopped ({message}): nothing was launched.",
            "The log could not be cleared ({message}) nor the phone's time"
            " read: nothing was launched.",
            "Which call bench to build:",
            "The call probe of phase 0 (default)",
            "The real app with voice calls on (CALL_VOICE=1, for m5 --app call)",
            "Bench, Enter for 1, 0 to cancel: ",
            "No checkout of the mobile app reads CALL_VOICE: its"
            " vite.config.ts must turn voice calls on under CALL_VOICE=1.",
            "App checkouts that turn voice calls on with CALL_VOICE=1:",
            "Building the bench APK of the app with voice calls on"
            " (CALL_VOICE=1): cleartext HTTP and trust in the user CAs; a"
            " bench build, never a release.",
            "To measure the cold start of a call:"
            " long_test/mobile_bench_calls_spike.py --serial {serial}"
            " --measure m5 --app call",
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
