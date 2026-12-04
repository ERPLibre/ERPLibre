#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le sous-menu Plantages : la disponibilité, la période, la liste, le
détail d'un plantage (descripteurs, info, debug), la sauvegarde sans
l'environnement, et l'autre compte lu par sudo, jamais débogué.

Aucune commande ne tourne : les lectures de system_crash sont remplacées,
et subprocess.run rend la sortie que le test fabrique pour chaque argv.
"""

import contextlib
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import system_crash as sc  # noqa: E402
from script.todo import system_crash_menu as scm  # noqa: E402
from script.todo import system_rapport, todo_i18n  # noqa: E402

_PILE = contextlib.ExitStack()

TEMPS = 1793669803549392
MOI = 1000
AUTRE = 1001


def setUpModule():
    global _PILE
    with contextlib.ExitStack() as pile:
        pile.callback(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "fr"
        _PILE = pile.pop_all()


def tearDownModule():
    _PILE.close()


def plantage(rang=0, uid=MOI, corefile="present", size=123456, exe=None):
    return {
        "time": TEMPS + rang * 60_000_000,
        "pid": 4000 + rang,
        "uid": uid,
        "gid": uid,
        "sig": 6,
        "signal": "SIGABRT",
        "corefile": corefile,
        "exe": exe or "/usr/bin/demon",
        "size": size,
    }


def dispo(**autres):
    d = {
        "binaire": "/usr/bin/coredumpctl",
        "core_pattern": "|/usr/lib/systemd/systemd-coredump %P %u %g",
        "par_systemd": True,
        "storage": None,
        "nix": False,
    }
    d.update(autres)
    return d


INFO = (
    "           PID: 4000 (demon)\n"
    "        Signal: 6 (ABRT)\n"
    "  Command Line: /usr/bin/demon --config /srv/exemple/demon.conf\n"
    "   Environment: SECRET_JETON=abc123\n"
    "                AUTRE_SECRET=def456\n"
    "    Executable: /usr/bin/demon\n"
    "       Message: Process 4000 (demon) of user 1000 dumped core.\n"
    "                \n"
    "                #0  0x00007f0000000000 abort (libc.so.6 + 0x1000)\n"
)


class Banc(unittest.TestCase):
    """Un TODO sans __init__, print et input captés, les lectures de
    system_crash remplacées, et un subprocess.run qui note chaque appel."""

    def setUp(self):
        from script.todo.todo import TODO

        self.TODO = TODO
        self.todo = TODO.__new__(TODO)
        self.todo.execute = mock.Mock()
        self.vus = []
        self.lances = []
        self.sorties = {}
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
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
            mock.patch("shutil.which", side_effect=lambda n: f"/usr/bin/{n}"),
            mock.patch("sys.stdin", mock.Mock(isatty=lambda: False)),
            mock.patch("sys.stdout", mock.Mock(isatty=lambda: False)),
            mock.patch("os.getuid", return_value=MOI),
            mock.patch("os.geteuid", return_value=MOI),
            mock.patch("script.todo.todo_telemetry.record", return_value=None),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.dispo = self.patcher(sc, "disponibilite", return_value=dispo())
        self.liste = self.patcher(sc, "lister", return_value=[plantage()])
        self.fds = self.patcher(
            sc,
            "descripteurs_au_plantage",
            return_value={
                "ouverts": 12,
                "soft": 1024,
                "hard": 524288,
                "types": {"file": 8, "socket": 4},
            },
        )
        self.place = self.patcher(
            sc,
            "place_debug",
            return_value={
                "taille": 123456,
                "libre_var_tmp": 40 * 2**30,
                "assez": True,
            },
        )
        self.sauver = self.patcher(
            system_rapport,
            "sauver",
            return_value="/srv/exemple/erplibre/private/diagnostic/p.txt",
        )

    def _run(self, argv, **kw):
        self.lances.append({"argv": list(argv), "kw": kw})
        if isinstance(argv, list) and "info" in argv:
            return subprocess.CompletedProcess(argv, 0, INFO, "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    def patcher(self, cible, nom, **kw):
        p = mock.patch.object(cible, nom, **kw)
        objet = p.start()
        self.addCleanup(p.stop)
        return objet

    def lancer(self, methode, reponses, *args, **kw):
        with mock.patch("builtins.input", side_effect=list(reponses)):
            return getattr(self.todo, methode)(*args, **kw)

    def menu(self, touches, reponses=()):
        """Le sous-menu avec les touches de click.prompt et les réponses
        de input."""
        with mock.patch("click.prompt", side_effect=list(touches)):
            return self.lancer("_system_crash", reponses)

    def argvs(self):
        return [x["argv"] for x in self.lances]

    def texte(self):
        return "\n".join(self.vus)


class TestLaNavigation(Banc):
    def test_entry_12_opens_crashes(self):
        with (
            mock.patch.object(self.TODO, "_system_crash") as plantages,
            mock.patch("click.prompt", side_effect=["12", "0"]),
        ):
            self.todo.prompt_execute_system()
        plantages.assert_called_once_with()

    def test_crashes_come_before_journals_in_their_section(self):
        with mock.patch("click.prompt", side_effect=["0"]) as invite:
            self.todo.prompt_execute_system()
        texte = invite.call_args.args[0]
        self.assertIn("[12] 💥 Plantages (coredumps)", texte)
        self.assertIn("[13] 📜 Journaux", texte)
        self.assertLess(
            texte.index("── Incidents et journaux ──"), texte.index("[12] ")
        )
        self.assertLess(texte.index("[12] "), texte.index("[13] "))
        self.assertIn("[10] 📂 Descripteurs de fichiers", texte)

    def test_submenu_offers_four_periods(self):
        with mock.patch("click.prompt", side_effect=["0"]) as invite:
            self.lancer("_system_crash", [])
        texte = invite.call_args.args[0]
        for n in range(1, 5):
            self.assertIn(f"[{n}] ", texte)
        self.assertNotIn("[5] ", texte)

    def test_unknown_entry(self):
        self.menu(["9", "0"])
        self.assertIn("Commande non trouvée !", self.texte())
        self.liste.assert_not_called()


class TestDisponibilite(Banc):
    def test_no_binary_says_so_and_offers_nothing(self):
        self.dispo.return_value = dispo(binaire=None)
        with mock.patch("click.prompt") as invite:
            self.lancer("_system_crash", [])
        invite.assert_not_called()
        self.liste.assert_not_called()
        self.assertIn("coredumpctl", self.texte())
        self.assertIn("n'est pas installé", self.texte())

    def test_pattern_outside_systemd_is_said_and_listing_stays(self):
        self.dispo.return_value = dispo(core_pattern="core", par_systemd=False)
        self.menu(["1", "0"], ["", "n"])
        self.assertIn("core_pattern", self.texte())
        self.assertIn("systemd-coredump", self.texte())
        self.liste.assert_called_once_with("-24h")

    def test_storage_none_lists_without_offering_debug(self):
        self.dispo.return_value = dispo(storage="none")
        # 1 : le plantage ; info : non ; sauvegarde : non.
        self.menu(["1", "0"], ["1", "n", "n"])
        self.assertIn("Storage=none", self.texte())
        self.place.assert_not_called()
        self.assertFalse(any(a[:2] == ["coredumpctl", "debug"] for a in self.argvs()))


class TestPeriode(Banc):
    def test_each_period_reaches_lister(self):
        for touche, depuis in (("1", "-24h"), ("2", "-7d"), ("3", "-30d")):
            with self.subTest(touche=touche):
                self.liste.reset_mock()
                self.menu([touche, "0"], ["", "n"])
                self.liste.assert_called_once_with(depuis)

    def test_a_date(self):
        self.menu(["4", "0"], ["2026-03-04 08:00", "", "n"])
        self.liste.assert_called_once_with("2026-03-04 08:00:00")

    def test_a_bad_date_lists_nothing(self):
        self.menu(["4", "0"], ["hier"])
        self.liste.assert_not_called()
        self.assertIn("Le début n'est pas une date", self.texte())

    def test_ctrl_c_at_the_date(self):
        self.menu(["4", "0"], [KeyboardInterrupt])
        self.liste.assert_not_called()

    def test_listing_failure(self):
        self.liste.return_value = None
        self.menu(["1", "0"])
        self.assertIn("coredumpctl n'a pas pu lister", self.texte())

    def test_no_crash(self):
        self.liste.return_value = []
        self.menu(["1", "0"])
        self.assertIn("Aucun plantage", self.texte())
        self.sauver.assert_not_called()


class TestLaListe(Banc):
    def test_newest_first_thirty_shown_and_the_rest_counted(self):
        self.liste.return_value = [plantage(i) for i in range(32)]
        self.menu(["1", "0"], ["", "n"])
        lignes = [x for x in self.vus if x.lstrip().startswith("[")]
        self.assertEqual(len(lignes), 30)
        self.assertIn("4031", lignes[0])
        self.assertIn("4002", lignes[-1])
        self.assertIn("2 de plus", self.texte())

    def test_a_line_shows_date_pid_signal_exe_core_size(self):
        self.menu(["1", "0"], ["", "n"])
        ligne = next(x for x in self.vus if x.lstrip().startswith("[1]"))
        self.assertIn(scm._date(TEMPS), ligne)
        self.assertIn("4000", ligne)
        self.assertIn("SIGABRT", ligne)
        self.assertIn("/usr/bin/demon", ligne)
        self.assertIn("core présent", ligne)
        self.assertIn("120.6 Kio", ligne)

    def test_account_column_names_root_you_and_unknown_uid(self):
        noms = {0: "root", 1000: "appli"}

        def getpwuid(uid):
            if uid in noms:
                return mock.Mock(pw_name=noms[uid])
            raise KeyError(uid)

        self.liste.return_value = [
            plantage(0, uid=0),
            plantage(1, uid=MOI),
            plantage(2, uid=61234),
        ]
        with mock.patch("pwd.getpwuid", side_effect=getpwuid):
            self.menu(["1", "0"], ["", "n"])
        lignes = [x for x in self.vus if x.lstrip().startswith("[")]
        self.assertIn("61234", lignes[0])
        self.assertIn("vous", lignes[1])
        self.assertNotIn("appli", lignes[1])
        self.assertIn("root", lignes[2])

    def test_account_name_is_made_printable(self):
        self.liste.return_value = [plantage(uid=AUTRE)]
        with mock.patch("pwd.getpwuid", return_value=mock.Mock(pw_name="a\x1b[2Jb")):
            self.menu(["1", "0"], ["", "n"])
        self.assertNotIn("\x1b", self.texte())

    def test_exe_is_made_printable(self):
        self.liste.return_value = [plantage(exe="/usr/bin/de\x1b[2Jmon")]
        self.menu(["1", "0"], ["", "n"])
        self.assertNotIn("\x1b", self.texte())
        self.assertIn("/usr/bin/de?[2Jmon", self.texte())

    def test_unknown_size_and_missing_core(self):
        self.liste.return_value = [plantage(corefile="missing", size=None)]
        self.menu(["1", "0"], ["", "n"])
        ligne = next(x for x in self.vus if x.lstrip().startswith("[1]"))
        self.assertIn("core manquant", ligne)
        self.assertIn("—", ligne)

    def test_selection_targets_the_shown_crash(self):
        self.liste.return_value = [plantage(0), plantage(1)]
        # [2] est le plus ancien : la liste va du plus récent au plus ancien.
        self.menu(["1", "0"], ["2", "n", "n", "n"])
        self.fds.assert_called_once_with(plantage(0))

    def test_enter_skips_the_detail_and_offers_saving_the_list(self):
        self.menu(["1", "0"], ["", "o"])
        self.fds.assert_not_called()
        lignes = self.sauver.call_args.args[1]
        self.assertEqual(self.sauver.call_args.args[0], "plantage")
        self.assertTrue(any("4000" in x for x in lignes))


class TestLesDescripteurs(Banc):
    def test_open_over_soft_and_dominant_type(self):
        self.menu(["1", "0"], ["1", "n", "n", "n"])
        self.assertIn("12 ouverts / 1024 soft", self.texte())
        self.assertIn("file (8)", self.texte())
        self.assertNotIn("à la limite", self.texte())

    def test_at_the_limit(self):
        self.fds.return_value = {
            "ouverts": 1022,
            "soft": 1024,
            "hard": 524288,
            "types": {"socket": 1022},
        }
        self.menu(["1", "0"], ["1", "n", "n", "n"])
        self.assertIn("à la limite", self.texte())

    def test_just_under_the_limit(self):
        self.fds.return_value = {
            "ouverts": 1021,
            "soft": 1024,
            "hard": 524288,
            "types": {"socket": 1021},
        }
        self.menu(["1", "0"], ["1", "n", "n", "n"])
        self.assertNotIn("à la limite", self.texte())

    def test_unlimited_soft_is_never_at_the_limit(self):
        self.fds.return_value = {
            "ouverts": 5,
            "soft": None,
            "hard": None,
            "types": {},
        }
        self.menu(["1", "0"], ["1", "n", "n", "n"])
        self.assertIn("5 ouverts / ∞ soft", self.texte())
        self.assertNotIn("à la limite", self.texte())

    def test_unknown_descriptors(self):
        self.fds.return_value = None
        self.menu(["1", "0"], ["1", "n", "n", "n"])
        self.assertIn("inconnus", self.texte())


class TestInfo(Banc):
    def test_info_runs_only_after_yes_and_is_announced(self):
        reponses = iter(["1", "o", "n", "n"])

        def entree(invite):
            if "info" in invite:
                self.assertEqual(self.lances, [])
                self.assertIn("Va exécuter : coredumpctl info --no-pager", self.texte())
            return next(reponses)

        with (
            mock.patch("click.prompt", side_effect=["1", "0"]),
            mock.patch("builtins.input", side_effect=entree),
        ):
            self.todo._system_crash()
        info = [a for a in self.argvs() if "info" in a]
        self.assertEqual(info, [sc.argv_info(plantage())])
        kw = self.lances[0]["kw"]
        self.assertEqual(kw["env"]["LC_ALL"], "C")
        self.assertEqual(kw["timeout"], 30)
        self.assertIn("#0", self.texte())

    def test_no_to_info_runs_nothing(self):
        self.menu(["1", "0"], ["1", "n", "n", "n"])
        self.assertFalse(any("info" in a for a in self.argvs()))

    def test_info_goes_through_less_on_a_terminal(self):
        with mock.patch("sys.stdout", mock.Mock(isatty=lambda: True)):
            self.menu(["1", "0"], ["1", "o", "n", "n"])
        less = [x for x in self.lances if x["argv"][:1] == ["less"]]
        self.assertEqual(len(less), 1)
        self.assertIn("#0", less[0]["kw"]["input"])
        self.assertNotIn("SECRET_JETON", less[0]["kw"]["input"])

    def test_environment_is_not_shown(self):
        self.menu(["1", "0"], ["1", "o", "n", "n"])
        self.assertNotIn("SECRET_JETON", self.texte())
        self.assertNotIn("AUTRE_SECRET", self.texte())
        self.assertIn("Executable", self.texte())

    def test_ctrl_c_at_info_returns_to_the_submenu(self):
        self.menu(["1", "0"], ["1", KeyboardInterrupt])
        self.assertEqual(self.lances, [])
        self.sauver.assert_not_called()
        self.place.assert_not_called()

    def test_info_failure_is_named(self):
        def run(argv, **kw):
            self.lances.append({"argv": list(argv), "kw": kw})
            return subprocess.CompletedProcess(argv, 1, "", "No match\n")

        with mock.patch("subprocess.run", side_effect=run):
            self.menu(["1", "0"], ["1", "o", "n", "n"])
        self.assertIn("statut 1", self.texte())


class TestDebug(Banc):
    def debug(self):
        return [a for a in self.argvs() if a[:2] == ["coredumpctl", "debug"]]

    def test_refused_without_room_in_var_tmp(self):
        self.place.return_value = {
            "taille": 3 * 2**30,
            "libre_var_tmp": 2**30,
            "assez": False,
        }
        # info : non ; puis plus aucune question de debug ; sauvegarde : non.
        self.menu(["1", "0"], ["1", "n", "n"])
        self.assertIn("/var/tmp", self.texte())
        self.assertIn("pas assez", self.texte())
        self.assertEqual(self.debug(), [])

    def test_debuginfod_is_not_offered_by_default(self):
        env = dict(os.environ, DEBUGINFOD_URLS="https://exemple.invalid/")
        invites = []

        def entree(invite):
            invites.append(invite)
            return {0: "1", 1: "n", 2: "o", 3: "", 4: "n"}[len(invites) - 1]

        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch("click.prompt", side_effect=["1", "0"]),
            mock.patch("builtins.input", side_effect=entree),
        ):
            self.todo._system_crash()
        self.assertEqual(self.debug(), [sc.argv_debug(plantage())])
        lance = next(
            x for x in self.lances if x["argv"][:2] == ["coredumpctl", "debug"]
        )
        self.assertNotIn("DEBUGINFOD_URLS", lance["kw"]["env"])
        self.assertIn(
            "envoie les build-id à un serveur distant, remplit"
            " ~/.cache/debuginfod_client",
            invites[3],
        )

    def test_debuginfod_on_an_explicit_yes_only_for_this_command(self):
        cache = os.path.join(self.tmp.name, "cache")
        os.makedirs(cache)
        with (
            mock.patch.dict(os.environ, {"DEBUGINFOD_CACHE_PATH": cache}, clear=False),
            mock.patch.object(
                scm, "urls_debuginfod", return_value="https://exemple.invalid/"
            ),
        ):
            os.environ.pop("DEBUGINFOD_URLS", None)
            # info non, debug oui, debuginfod oui, vider le cache non,
            # sauvegarde non.
            self.menu(["1", "0"], ["1", "n", "o", "o", "n", "n"])
            self.assertNotIn("DEBUGINFOD_URLS", os.environ)
        lance = next(
            x for x in self.lances if x["argv"][:2] == ["coredumpctl", "debug"]
        )
        self.assertEqual(
            lance["kw"]["env"]["DEBUGINFOD_URLS"], "https://exemple.invalid/"
        )
        self.assertIn("DEBUGINFOD_URLS=https://exemple.invalid/", self.texte())
        self.assertTrue(os.path.isdir(cache))

    def test_debuginfod_cache_is_emptied_on_yes(self):
        cache = os.path.join(self.tmp.name, "cache")
        os.makedirs(cache)
        with (
            mock.patch.dict(os.environ, {"DEBUGINFOD_CACHE_PATH": cache}),
            mock.patch.object(
                scm, "urls_debuginfod", return_value="https://exemple.invalid/"
            ),
        ):
            self.menu(["1", "0"], ["1", "n", "o", "o", "o", "n"])
        self.assertFalse(os.path.exists(cache))
        self.assertIn(f"rm -rf {cache}", self.texte())

    def test_sigint_is_held_while_gdb_runs_then_restored(self):
        avant = signal.getsignal(signal.SIGINT)
        pendant = []

        def run(argv, **kw):
            self.lances.append({"argv": list(argv), "kw": kw})
            if argv[:2] == ["coredumpctl", "debug"]:
                pendant.append(signal.getsignal(signal.SIGINT))
            return subprocess.CompletedProcess(argv, 0, "", "")

        with mock.patch("subprocess.run", side_effect=run):
            self.menu(["1", "0"], ["1", "n", "o", "n", "n"])
        self.assertEqual(len(pendant), 1)
        self.assertNotIn(pendant[0], (avant, signal.SIG_IGN))
        self.assertIs(signal.getsignal(signal.SIGINT), avant)

    def test_missing_gdb_goes_through_the_cpu_tool_installer(self):
        with (
            mock.patch(
                "shutil.which",
                side_effect=lambda n: None if n == "gdb" else f"/usr/bin/{n}",
            ),
            mock.patch.object(
                self.TODO, "_system_cpu_installer", return_value=False
            ) as installer,
        ):
            self.menu(["1", "0"], ["1", "n", "o", "n"])
        installer.assert_called_once_with("gdb")
        self.assertEqual(self.debug(), [])

    def test_no_core_file_no_debug(self):
        self.liste.return_value = [plantage(corefile="missing")]
        self.menu(["1", "0"], ["1", "n", "n"])
        self.place.assert_not_called()
        self.assertEqual(self.debug(), [])

    def test_never_as_root(self):
        with mock.patch("os.geteuid", return_value=0):
            self.menu(["1", "0"], ["1", "n", "n"])
        self.place.assert_not_called()
        self.assertEqual(self.debug(), [])


class TestSauvegarde(Banc):
    def test_environment_is_never_saved(self):
        self.menu(["1", "0"], ["1", "o", "n", "o"])
        nom, lignes = self.sauver.call_args.args
        self.assertEqual(nom, "plantage")
        texte = "\n".join(lignes)
        self.assertNotIn("SECRET_JETON", texte)
        self.assertNotIn("AUTRE_SECRET", texte)
        self.assertNotIn("Environment", texte)
        self.assertIn("Command Line", texte)
        self.assertIn("#0", texte)
        self.assertIn("4000", texte)

    def test_secrets_warning_comes_before_the_question(self):
        reponses = iter(["1", "o", "n", "o"])

        def entree(invite):
            if "private/diagnostic" in invite:
                self.assertIn("secrets", self.texte())
            return next(reponses)

        with (
            mock.patch("click.prompt", side_effect=["1", "0"]),
            mock.patch("builtins.input", side_effect=entree),
        ):
            self.todo._system_crash()
        self.sauver.assert_called_once()

    def test_no_to_save(self):
        self.menu(["1", "0"], ["1", "o", "n", "n"])
        self.sauver.assert_not_called()

    def test_save_error_is_said(self):
        self.sauver.side_effect = OSError("disque plein")
        self.menu(["1", "0"], ["1", "n", "n", "o"])
        self.assertIn("disque plein", self.texte())

    def test_sans_environnement_keeps_the_next_field(self):
        lignes = scm.sans_environnement(INFO.splitlines())
        self.assertEqual(
            [x.split(":")[0].strip() for x in lignes[:4]],
            ["PID", "Signal", "Command Line", "Executable"],
        )

    def test_sans_environnement_at_the_end(self):
        lignes = scm.sans_environnement(
            ["   PID: 1", "   Environment: A=1", "                B=2"]
        )
        self.assertEqual(lignes, ["   PID: 1"])


class TestAutreCompte(Banc):
    def setUp(self):
        super().setUp()
        self.liste.return_value = [plantage(uid=AUTRE)]

    def test_info_through_sudo_never_debug(self):
        # info par sudo : oui ; sauvegarde : non.
        self.menu(["1", "0"], ["1", "o", "n"])
        self.assertEqual(
            self.argvs(),
            [
                ["sudo", "-v"],
                ["sudo", "-n", "--"] + sc.argv_info(plantage(uid=AUTRE)),
            ],
        )
        self.assertIn(
            "Va exécuter : sudo -v ; sudo -n -- coredumpctl info", self.texte()
        )
        self.place.assert_not_called()
        self.assertFalse(any("debug" in a for a in self.argvs()))
        self.assertEqual(self.lances[1]["kw"]["timeout"], 30)

    def test_sudo_refused(self):
        def run(argv, **kw):
            self.lances.append({"argv": list(argv), "kw": kw})
            return subprocess.CompletedProcess(argv, 1, "", "")

        with mock.patch("subprocess.run", side_effect=run):
            self.menu(["1", "0"], ["1", "o", "n"])
        self.assertEqual(self.argvs(), [["sudo", "-v"]])
        self.assertIn("sudo a échoué", self.texte())

    def test_save_after_sudo_asks_twice(self):
        self.menu(["1", "0"], ["1", "o", "o", "n"])
        self.sauver.assert_not_called()
        self.assertIn("lue en root", self.texte())
        self.menu(["1", "0"], ["1", "o", "o", "o"])
        self.sauver.assert_called_once()

    def test_declined_sudo_saves_the_list_without_the_root_warning(self):
        self.menu(["1", "0"], ["1", "n", "o"])
        self.sauver.assert_called_once()
        self.assertNotIn("lue en root", self.texte())

    def test_no_sudo_runs_nothing(self):
        self.menu(["1", "0"], ["1", "n", "n"])
        self.assertEqual(self.lances, [])


class TestSaisiesInvalides(Banc):
    def test_bad_crash_number(self):
        for saisie in ("abc", "7", "0", "²"):
            with self.subTest(saisie=saisie):
                self.lances.clear()
                self.fds.reset_mock()
                self.menu(["1", "0"], [saisie])
                self.fds.assert_not_called()
                self.assertEqual(self.lances, [])
                self.sauver.assert_not_called()

    def test_eof_at_the_crash_number(self):
        self.menu(["1", "0"], [EOFError])
        self.fds.assert_not_called()

    def test_ctrl_c_at_the_debug_question(self):
        self.menu(["1", "0"], ["1", "n", KeyboardInterrupt])
        self.assertEqual(self.lances, [])
        self.sauver.assert_not_called()

    def test_ctrl_c_at_debuginfod(self):
        self.menu(["1", "0"], ["1", "n", "o", KeyboardInterrupt])
        self.assertEqual(self.lances, [])
        self.sauver.assert_not_called()

    def test_ctrl_c_at_save(self):
        self.menu(["1", "0"], ["1", "n", "n", KeyboardInterrupt])
        self.sauver.assert_not_called()

    def invites(self, reponses):
        """Le sous-menu ; rend les invites posées par input, dans l'ordre.
        Après les réponses données, chaque question reçoit « o » : une
        question posée après une interruption recevrait un oui."""
        invites = []
        suite = iter(reponses)

        def entree(invite):
            invites.append(invite)
            r = next(suite, "o")
            if isinstance(r, type) and issubclass(r, BaseException):
                raise r
            return r

        with (
            mock.patch("click.prompt", side_effect=["1", "0"]),
            mock.patch("builtins.input", side_effect=entree),
        ):
            self.todo._system_crash()
        return invites

    def sans_gdb(self):
        """gdb absent du PATH, et un plan d'installation inventé : le vrai
        _system_cpu_installer pose sa question."""
        pile = contextlib.ExitStack()
        pile.enter_context(
            mock.patch(
                "shutil.which",
                side_effect=lambda n: None if n == "gdb" else f"/usr/bin/{n}",
            )
        )
        pile.enter_context(
            mock.patch(
                "script.todo.system_cpu.plan_installation",
                return_value=[["sudo", "pacman", "-S", "gdb"]],
            )
        )
        return pile

    def test_ctrl_c_at_the_cache_question(self):
        cache = os.path.join(self.tmp.name, "cache")
        os.makedirs(cache)
        for coupure in (KeyboardInterrupt, EOFError):
            with (
                self.subTest(coupure=coupure.__name__),
                mock.patch.dict(os.environ, {"DEBUGINFOD_CACHE_PATH": cache}),
                mock.patch.object(
                    scm,
                    "urls_debuginfod",
                    return_value="https://exemple.invalid/",
                ),
            ):
                # info non, debug oui, debuginfod oui, cache : coupure.
                invites = self.invites(["1", "n", "o", "o", coupure])
                self.assertIn("cache de debuginfod", invites[-1])
                self.assertFalse(any("Sauver" in i for i in invites))
                self.sauver.assert_not_called()
                self.assertTrue(os.path.isdir(cache))

    def test_ctrl_c_at_the_gdb_install_question(self):
        for coupure in (KeyboardInterrupt, EOFError):
            with self.subTest(coupure=coupure.__name__), self.sans_gdb():
                self.lances.clear()
                # info non, debug oui, installer gdb : coupure.
                invites = self.invites(["1", "n", "o", coupure])
                self.assertIn("Installer gdb", invites[-1])
                self.assertFalse(any("Sauver" in i for i in invites))
                self.assertEqual(self.lances, [])
                self.sauver.assert_not_called()

    def test_no_to_the_gdb_install_question_still_offers_saving(self):
        with self.sans_gdb():
            # info non, debug oui, installer gdb non, sauvegarde non.
            invites = self.invites(["1", "n", "o", "n", "n"])
        self.assertIn("Sauver", invites[-1])
        self.assertEqual(self.lances, [])


class TestUrlsDebuginfod(unittest.TestCase):
    def test_environment_first(self):
        self.assertEqual(
            scm.urls_debuginfod({"DEBUGINFOD_URLS": "https://a.invalid/"}),
            "https://a.invalid/",
        )

    def test_urls_files(self):
        with tempfile.TemporaryDirectory() as d:
            for nom, url in (
                ("b.urls", "https://b.invalid/"),
                ("a.urls", "https://a.invalid/\n"),
            ):
                with open(os.path.join(d, nom), "w", encoding="utf-8") as f:
                    f.write(url)
            self.assertEqual(
                scm.urls_debuginfod({}, dossier=d),
                "https://a.invalid/ https://b.invalid/",
            )

    def test_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(scm.urls_debuginfod({}, dossier=d), scm.DEBUGINFOD_DEFAUT)

    def test_cache_path(self):
        self.assertEqual(
            scm.cache_debuginfod({"DEBUGINFOD_CACHE_PATH": "/srv/exemple/c"}),
            "/srv/exemple/c",
        )
        self.assertEqual(
            scm.cache_debuginfod({"XDG_CACHE_HOME": "/srv/exemple/x"}),
            "/srv/exemple/x/debuginfod_client",
        )


if __name__ == "__main__":
    unittest.main()
