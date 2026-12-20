#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le sous-menu Journaux : les questions et le formulaire qui fixent la
lecture, la lecture en flux bornée dans le temps qu'un Ctrl-C arrête sans
perdre ce qui est lu, le regroupement d'une inondation, la lecture par sudo
qui n'ouvre jamais less en root, et le plan du journal persistant.

journalctl n'est jamais lancé : subprocess.Popen rend un faux processus
dont la sortie est écrite par le test, et subprocess.run est interdit sauf
là où un test l'attend (sudo -v, less).
"""

import asyncio
import contextlib
import datetime
import json
import os
import re
import signal
import sys
import tempfile
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import system_journal as sj  # noqa: E402
from script.todo import system_journal_menu as sjm  # noqa: E402
from script.todo import system_rapport, system_watch, todo_i18n  # noqa: E402

_PILE = contextlib.ExitStack()

MAINTENANT = datetime.datetime(2026, 3, 4, 10, 30)


def setUpModule():
    global _PILE
    with contextlib.ExitStack() as pile:
        pile.callback(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "fr"
        _PILE = pile.pop_all()


def tearDownModule():
    _PILE.close()


class FauxProcessus:
    """Un Popen dont la sortie est `lignes`. `interruption` envoie un vrai
    SIGINT au processus du test après la dernière ligne, comme un Ctrl-C
    pendant la lecture. Tué, il n'écrit plus rien, comme un enfant dont le
    tube se ferme."""

    def __init__(self, lignes, statut=0, interruption=False):
        self._lignes = list(lignes)
        self._statut = statut
        self._interruption = interruption
        self.returncode = None
        self.tue = False
        self.lues = 0
        self.stdout = self._sortie()

    def _sortie(self):
        for ligne in self._lignes:
            if self.tue:
                return
            self.lues += 1
            yield ligne
        if self._interruption:
            signal.raise_signal(signal.SIGINT)

    def poll(self):
        return self.returncode

    def kill(self):
        self.tue = True
        self.returncode = -9

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = self._statut
        return self.returncode


def json_entree(programme, pid, message, us=1_700_000_000_000_000):
    return (
        json.dumps(
            {
                "SYSLOG_IDENTIFIER": programme,
                "_PID": str(pid),
                "MESSAGE": message,
                "__REALTIME_TIMESTAMP": str(us),
            }
        )
        + "\n"
    )


def nomme(commande, mot):
    """Vrai quand `commande` contient `mot` comme mot entier, chemin admis
    devant (« /usr/bin/mkdir »), jamais collé à une lettre, un chiffre,
    « _ », « . » ou « - ». Les commandes portent le dossier temporaire
    aléatoire de « sudo install » : une recherche de sous-chaîne y
    trouverait « mkdir » au hasard de son nom, et le test échouerait."""
    return re.search(rf"(?<![\w.-]){re.escape(mot)}(?![\w.-])", commande) is not None


def etat_journal(racine, **autres):
    etat = {
        "dossier": False,
        "storage": None,
        "storage_source": None,
        "boots": 1,
        "usage": 8 * 2**20,
        "libre": 40 * 2**30,
        "taille_fs": 100 * 2**30,
        "max_defaut": 4 * 2**30,
        "max_use": None,
        "nix": False,
        "racine": racine,
    }
    etat.update(autres)
    return etat


class Banc(unittest.TestCase):
    """Un TODO sans __init__, un execute factice, print/input captés, et
    un faux journalctl lisible partout."""

    def setUp(self):
        from script.todo.todo import TODO

        self.TODO = TODO
        self.todo = TODO.__new__(TODO)
        self.todo.execute = mock.Mock()
        self.todo.execute.exec_command_live.return_value = 0
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vus = []
        self.lances_popen = []
        self.run = mock.Mock(side_effect=AssertionError("subprocess.run inattendu"))
        self.processus = FauxProcessus([])
        for patch in (
            mock.patch(
                "builtins.print",
                side_effect=lambda *a, **k: self.vus.append(" ".join(map(str, a))),
            ),
            mock.patch("subprocess.run", self.run),
            mock.patch("subprocess.Popen", side_effect=self._popen),
            mock.patch("shutil.which", side_effect=lambda n: f"/usr/bin/{n}"),
            mock.patch("sys.stdin", mock.Mock(isatty=lambda: False)),
            mock.patch("sys.stdout", mock.Mock(isatty=lambda: False)),
            mock.patch("script.todo.todo_telemetry.record", return_value=None),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.droits = self.patcher(
            sj,
            "droits",
            return_value={"user": True, "system": True, "kernel": True},
        )
        self.grep = self.patcher(sj, "grep_disponible", return_value=True)
        self.sauver = self.patcher(
            system_rapport,
            "sauver",
            return_value="/srv/exemple/erplibre/private/diagnostic/j.txt",
        )

    def _popen(self, argv, **kw):
        self.lances_popen.append({"argv": list(argv), "kw": kw, "vus": list(self.vus)})
        return self.processus

    def patcher(self, cible, nom, **kw):
        p = mock.patch.object(cible, nom, **kw)
        objet = p.start()
        self.addCleanup(p.stop)
        return objet

    def lancer(self, methode, reponses, *args, **kw):
        with mock.patch("builtins.input", side_effect=list(reponses)):
            return getattr(self.todo, methode)(*args, **kw)

    def lire(self, params, reponses=(), **kw):
        """Lance la lecture avec les paramètres `params` déjà choisis."""
        with mock.patch.object(
            sjm, "questions_journal", return_value=dict(sjm.DEFAUTS, **params)
        ):
            return self.lancer("_system_journal_lire", reponses, **kw)

    def lances(self):
        return [c.args[0] for c in self.todo.execute.exec_command_live.call_args_list]

    def texte(self):
        return "\n".join(self.vus)


class TestLaNavigation(Banc):
    def test_entry_13_opens_journals(self):
        with (
            mock.patch.object(self.TODO, "_system_journal") as journal,
            mock.patch("click.prompt", side_effect=["13", "0"]),
        ):
            self.todo.prompt_execute_system()
        journal.assert_called_once_with()

    def test_system_menu_lists_journals_thirteenth(self):
        with mock.patch("click.prompt", side_effect=["0"]) as invite:
            self.todo.prompt_execute_system()
        texte = invite.call_args.args[0]
        self.assertIn("[13] 📜 Journaux", texte)
        self.assertIn("── Incidents et journaux ──", texte)
        self.assertLess(
            texte.index("[10] "), texte.index("── Incidents et journaux ──")
        )
        self.assertLess(
            texte.index("── Incidents et journaux ──"), texte.index("[13] ")
        )
        self.assertIn("[10] 📂 Descripteurs de fichiers", texte)

    def test_each_submenu_entry_calls_its_action(self):
        attendus = {
            "1": "_system_journal_lire",
            "2": "_system_journal_persistance",
        }
        for touche, methode in attendus.items():
            with (
                self.subTest(touche=touche),
                mock.patch.object(self.TODO, methode) as action,
                mock.patch("click.prompt", side_effect=[touche, "0"]),
            ):
                self.todo._system_journal()
            action.assert_called_once_with()

    def test_the_breadcrumb_names_journals(self):
        with mock.patch("click.prompt", side_effect=["0"]) as invite:
            self.todo._system_journal()
        self.assertIn("Logs", invite.call_args.args[0])
        self.assertIn("[2] ", invite.call_args.args[0])


class TestLesQuestions(Banc):
    def questions(self, reponses):
        with mock.patch("builtins.input", side_effect=list(reponses)):
            return sjm.questions_journal(maintenant=MAINTENANT)

    def test_questions_build_params(self):
        # Période 6 (dates), début, fin, portée 3 (noyau), priorité 3
        # (err), recherche 2 (oom).
        params = self.questions(["6", "2026-03-04 08:00", "09:15", "3", "3", "2"])
        self.assertEqual(params["periode"], "range")
        self.assertEqual(params["debut"], "2026-03-04 08:00:00")
        self.assertEqual(params["fin"], "2026-03-04 09:15:00")
        self.assertEqual(params["portee"], "kernel")
        self.assertEqual(params["priorite"], "err")
        self.assertEqual(params["recherche"], "oom")
        self.assertEqual(params["lignes"], 200)

    def test_enter_takes_the_defaults(self):
        params = self.questions(["", "", "", ""])
        self.assertEqual(params, sjm.DEFAUTS)

    def test_free_pattern_and_program(self):
        params = self.questions(["1", "1", "1", "6", "conn.*refus"])
        self.assertEqual(params["recherche"], "libre")
        self.assertEqual(params["motif"], "conn.*refus")
        params = self.questions(["2", "2", "2", "5", "appli"])
        self.assertEqual(params["recherche"], "app")
        self.assertEqual(params["app"], "appli")
        self.assertEqual(params["portee"], "user")

    def test_bad_date_asks_again_then_aborts(self):
        entree = mock.Mock(side_effect=["6", "hier", "demain"])
        self.assertIsNone(sjm.questions_journal(entree, MAINTENANT))
        self.assertEqual(entree.call_count, 3)
        entree = mock.Mock(side_effect=["6", "hier", "08:00", "", "", "", ""])
        params = sjm.questions_journal(entree, MAINTENANT)
        self.assertEqual(params["debut"], "2026-03-04 08:00:00")
        self.assertIsNone(params["fin"])

    def test_an_end_before_the_start_is_a_bad_date(self):
        entree = mock.Mock(side_effect=["6", "09:00", "08:00", "07:00"])
        self.assertIsNone(sjm.questions_journal(entree, MAINTENANT))
        self.assertIn("après le début", self.texte())

    def test_invalid_choice_aborts(self):
        for reponses in (["x"], ["7"], ["1", "²"], ["1", "1", "1", "6", ""]):
            with self.subTest(reponses=reponses):
                self.assertIsNone(self.questions(reponses))

    def test_eof_aborts(self):
        for erreur in (EOFError, KeyboardInterrupt):
            entree = mock.Mock(side_effect=["6", erreur])
            self.assertIsNone(sjm.questions_journal(entree, MAINTENANT))


class TestLaLecture(Banc):
    def test_no_journalctl(self):
        with (
            mock.patch("shutil.which", return_value=None),
            mock.patch.object(sjm, "questions_journal") as questions,
        ):
            self.lancer("_system_journal_lire", [])
        questions.assert_not_called()
        self.assertEqual(self.lances_popen, [])
        self.assertIn("journalctl n'est pas disponible", self.texte())

    def test_shows_equivalent_command_before_running(self):
        self.processus = FauxProcessus(["ligne une\n"])
        self.lire({"periode": "1h", "portee": "kernel"}, ["n"])
        self.assertEqual(len(self.lances_popen), 1)
        lance = self.lances_popen[0]
        avant = "\n".join(lance["vus"])
        self.assertIn(
            "Équivalent : journalctl _TRANSPORT=kernel --since=-1h"
            " -o short-iso -n 200"
            " --no-pager -q",
            avant,
        )
        self.assertEqual(lance["kw"]["env"]["LC_ALL"], "C")
        self.assertEqual(lance["kw"]["stdout"], sj.subprocess.PIPE)
        self.assertIn("ligne une", self.texte())

    def test_no_search_keeps_the_last_lines(self):
        self.processus = FauxProcessus([f"ligne {i}\n" for i in range(300)])
        self.lire({"lignes": 200}, ["n"])
        self.assertNotIn("ligne 99", self.vus)
        self.assertIn("ligne 100", self.vus)
        self.assertIn("ligne 299", self.vus)
        self.assertEqual(self.processus.lues, 300)

    def test_lines_cannot_write_to_the_terminal(self):
        self.processus = FauxProcessus(["avant\x1b[2Japres\n"])
        self.lire({}, ["n"])
        self.assertIn("avant?[2Japres", self.vus)
        self.assertNotIn("\x1b", self.texte())

    def test_search_groups_flood(self):
        lignes = [
            json_entree("demon", 316, "le même message", 1_700_000_000_000_000 + i)
            for i in range(1000)
        ]
        lignes.append(json_entree("appli", 42, "Out of memory: Killed process"))
        lignes.append(json_entree(system_watch.IDENT, 7, "oom-kill"))
        self.processus = FauxProcessus(lignes)
        # Détail du groupe 1, puis ni less (pas de terminal) ni sauvegarde.
        self.lire({"recherche": "oom"}, ["1", "n"])
        argv = self.lances_popen[0]["argv"]
        self.assertIn("-o", argv)
        self.assertEqual(argv[argv.index("-o") + 1], "json")
        texte = self.texte()
        self.assertRegex(texte, r"\[1\] demon\[316\] ×1000, du .* au .* : le même")
        self.assertRegex(texte, r"\[2\] appli\[42\] ×1, du .* : Out of memory")
        self.assertNotIn(system_watch.IDENT, texte)
        details = [v for v in self.vus if "demon[316]: le même message" in v]
        self.assertEqual(len(details), sjm.LIGNES_DETAIL)

    def test_absurd_timestamp_shows_a_question_mark(self):
        self.processus = FauxProcessus(
            [json_entree("appli", 42, "Killed process", 10**30)]
        )
        self.lire({"recherche": "oom"}, ["1", "n"])
        self.assertIn("appli[42] ×1, du ? au ? : Killed process", self.texte())
        self.assertIn("? appli[42]: Killed process", self.texte())

    def test_search_without_grep_filters_in_python(self):
        self.grep.return_value = False
        self.processus = FauxProcessus(
            [
                json_entree("appli", 42, "rien à voir"),
                json_entree("demon", 9, "TOO MANY OPEN FILES"),
            ]
        )
        self.lire({"recherche": "fd"}, ["", "n"])
        argv = self.lances_popen[0]["argv"]
        self.assertFalse(any(a.startswith("--grep") for a in argv))
        self.assertIn("demon[9] ×1", self.texte())
        self.assertNotIn("appli[42]", self.texte())

    def test_invalid_regex_is_reported_at_iteration(self):
        self.grep.return_value = False
        self.processus = FauxProcessus([json_entree("appli", 42, "x")] * 3)
        self.lire({"recherche": "libre", "motif": "(non fermée"}, [])
        self.assertIn("Expression régulière invalide", self.texte())
        # journalctl, s'il a été lancé, ne survit pas à l'erreur.
        self.assertTrue(not self.lances_popen or self.processus.tue)
        self.sauver.assert_not_called()

    def test_streaming_stops_after_the_time_limit(self):
        temps = iter([0, 1, 2, 500, 501, 502])
        self.processus = FauxProcessus([f"l{i}\n" for i in range(5)])
        with mock.patch.object(sjm.Flux, "horloge", staticmethod(lambda: next(temps))):
            self.lire({}, ["n"])
        self.assertTrue(self.processus.tue)
        self.assertIn("l0", self.vus)
        self.assertIn("l1", self.vus)
        self.assertNotIn("l2", self.vus)
        self.assertIn("120 s", self.texte())

    def test_ctrl_c_keeps_what_was_read(self):
        self.processus = FauxProcessus(["premiere\n", "deuxieme\n"], interruption=True)
        self.lire({}, ["o"])
        self.assertIn("premiere", self.vus)
        self.assertIn("deuxieme", self.vus)
        self.assertTrue(self.processus.tue)
        self.assertIn("interrompue", self.texte())
        self.sauver.assert_called_once()
        self.assertIn("deuxieme", self.sauver.call_args.args[1])

    def test_ctrl_c_during_parsing_keeps_the_groups(self):
        """Le signal tombe dans le décodage JSON, hors de la lecture : les
        groupes de ce qui est lu restent."""
        vrai = sj.json.loads
        appels = []

        def loads(texte):
            appels.append(texte)
            if len(appels) == 3:
                signal.raise_signal(signal.SIGINT)
            return vrai(texte)

        self.processus = FauxProcessus(
            [json_entree("demon", 316, f"message {i}") for i in range(10)]
        )
        with mock.patch.object(sj.json, "loads", side_effect=loads):
            self.lire({"recherche": "oom"}, ["", "n"])
        texte = self.texte()
        self.assertIn("[1] demon[316] ×3, du", texte)
        self.assertIn("interrompue", texte)
        # La raison de l'arrêt précède ce qui est montré.
        self.assertLess(texte.index("interrompue"), texte.index("[1] demon"))
        self.assertNotIn("Aucune entrée", texte)
        self.assertTrue(self.processus.tue)

    def test_ctrl_c_stops_a_child_that_refuses_the_kill(self):
        """Un enfant lancé par sudo appartient à root : kill() lève
        PermissionError et il continue d'écrire. Le premier Ctrl-C arrête
        quand même la lecture, et les groupes de ce qui est lu restent."""

        class Protege(FauxProcessus):
            def _sortie(self):
                for i, ligne in enumerate(self._lignes):
                    if i == 3:
                        signal.raise_signal(signal.SIGINT)
                    self.lues += 1
                    yield ligne

            def kill(self):
                raise PermissionError(1, "Operation not permitted")

        self.processus = Protege(
            [json_entree("demon", 316, f"message {i}") for i in range(50)]
        )
        self.lire({"recherche": "oom"}, ["", "n"])
        texte = self.texte()
        self.assertIn("[1] demon[316] ×3, du", texte)
        self.assertIn("interrompue", texte)
        self.assertLessEqual(self.processus.lues, 4)

    def test_ctrl_c_during_popen_reads_nothing(self):
        """Le Ctrl-C tombe pendant Popen(), avant que l'enfant soit connu :
        il est tué dès son retour, sans qu'une ligne soit lue."""
        self.processus = FauxProcessus(["ligne\n"] * 5)
        popen = self._popen

        def popen_interrompu(argv, **kw):
            signal.raise_signal(signal.SIGINT)
            return popen(argv, **kw)

        self.patcher(sjm.subprocess, "Popen", side_effect=popen_interrompu)
        self.lire({}, [])
        self.assertEqual(self.processus.lues, 0)
        self.assertTrue(self.processus.tue)
        self.assertIn("interrompue", self.texte())

    def test_second_ctrl_c_abandons_the_reading(self):
        vrai = sj.json.loads
        appels = []

        def loads(texte):
            appels.append(texte)
            if len(appels) == 2:
                signal.raise_signal(signal.SIGINT)
                signal.raise_signal(signal.SIGINT)
            return vrai(texte)

        self.processus = FauxProcessus(
            [json_entree("demon", 316, f"message {i}") for i in range(10)]
        )
        with mock.patch.object(sj.json, "loads", side_effect=loads):
            self.lire({"recherche": "oom"}, [])
        self.assertIn("abandonnée", self.texte())
        self.assertNotIn("demon[316] ×", self.texte())
        self.sauver.assert_not_called()

    def test_the_sigint_handler_is_restored(self):
        avant = signal.getsignal(signal.SIGINT)
        pendant = []
        popen = self._popen

        def espion(argv, **kw):
            pendant.append(signal.getsignal(signal.SIGINT))
            return popen(argv, **kw)

        self.patcher(sjm.subprocess, "Popen", side_effect=espion)
        self.processus = FauxProcessus(["ligne\n"])
        self.lire({}, ["n"])
        self.assertIsNot(pendant[0], avant)
        self.assertIs(signal.getsignal(signal.SIGINT), avant)

    def test_a_previous_handler_of_none_is_still_replaced_back(self):
        """signal.signal rend None pour un gestionnaire posé hors de
        Python : la sortie du bloc remet alors celui de Python, au lieu de
        laisser celui du flux en place."""
        avant = signal.getsignal(signal.SIGINT)
        self.addCleanup(signal.signal, signal.SIGINT, avant)
        vrai = signal.signal
        poses = []

        def faux_signal(numero, gestionnaire):
            poses.append(gestionnaire)
            vrai(numero, gestionnaire)
            return None

        with mock.patch.object(sjm.signal, "signal", side_effect=faux_signal):
            with sjm.Flux(["journalctl"]):
                pass
        self.assertEqual(len(poses), 2)
        self.assertIs(poses[1], signal.default_int_handler)
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)

    def test_outside_the_main_thread_nothing_is_restored(self):
        poses = []

        def faux_signal(numero, gestionnaire):
            poses.append(gestionnaire)
            raise ValueError("signal only works in main thread")

        with mock.patch.object(sjm.signal, "signal", side_effect=faux_signal):
            with sjm.Flux(["journalctl"]):
                pass
        self.assertEqual(len(poses), 1)

    def test_expirer_marks_the_delay_and_kills(self):
        flux = sjm.Flux(["journalctl"])
        proc = FauxProcessus([])
        flux._expirer(proc)
        self.assertEqual(flux.arret, "delai")
        self.assertTrue(proc.tue)

        class Protege(FauxProcessus):
            def kill(self):
                raise PermissionError(1, "Operation not permitted")

        flux = sjm.Flux(["journalctl"])
        flux._expirer(Protege([]))
        self.assertEqual(flux.arret, "delai")

    def test_the_timer_stops_a_silent_child(self):
        """La minuterie reçoit le délai et _expirer : quand elle se
        déclenche, la lecture finit sur « delai » sans attendre de ligne."""
        armees = []

        class Minuterie:
            def __init__(self, delai, fonction, args):
                armees.append((delai, fonction, args))
                self.daemon = False

            def start(self):
                fonction, args = armees[-1][1], armees[-1][2]
                fonction(*args)

            def cancel(self):
                pass

        self.processus = FauxProcessus(["ligne\n"] * 3)
        flux = sjm.Flux(["journalctl"], delai=7)
        with mock.patch.object(sjm.threading, "Timer", Minuterie):
            lu = list(flux)
        self.assertEqual(lu, [])
        self.assertEqual(armees[0][0], 7)
        self.assertEqual(armees[0][1], flux._expirer)
        self.assertEqual(armees[0][2], (self.processus,))
        self.assertEqual(flux.arret, "delai")
        self.assertTrue(self.processus.tue)

    def test_questions_after_the_read_get_the_usual_ctrl_c(self):
        avant = signal.getsignal(signal.SIGINT)
        vus = []

        def entree(invite):
            vus.append(signal.getsignal(signal.SIGINT))
            return ""

        self.processus = FauxProcessus([json_entree("demon", 9, "oom-kill")])
        with (
            mock.patch.object(
                sjm,
                "questions_journal",
                return_value=dict(sjm.DEFAUTS, recherche="oom"),
            ),
            mock.patch("builtins.input", side_effect=entree),
        ):
            self.todo._system_journal_lire()
        self.assertEqual(len(vus), 2)
        for gestionnaire in vus:
            self.assertIs(gestionnaire, avant)

    def test_only_the_first_groups_are_printed(self):
        self.processus = FauxProcessus(
            [json_entree("demon", 1000 + i, "Killed process") for i in range(100)]
        )
        self.lire({"recherche": "oom"}, ["", "o"])
        imprimes = [v for v in self.vus if re.match(r"  \[\d+\] demon\[", v)]
        self.assertEqual(len(imprimes), sjm.GROUPES_AFFICHES)
        self.assertIn("70 groupes de plus", self.texte())
        # Le résumé complet, puis chaque groupe en tête de son détail.
        sauve = self.sauver.call_args.args[1]
        groupes = [x for x in sauve if re.match(r"  \[\d+\] demon\[", x)]
        self.assertEqual(len(set(groupes)), 100)
        self.assertEqual(len(groupes), 200)

    def test_more_groups_hint_comes_with_the_less_offer(self):
        """L'indice des groupes cachés suit la question du détail : il
        nomme less et la sauvegarde, les deux questions qui viennent."""
        self.processus = FauxProcessus(
            [json_entree("demon", 1000 + i, "Killed process") for i in range(40)]
        )
        self.run.side_effect = None
        self.run.return_value = mock.Mock(returncode=0)
        a_la_question = []

        def entree(invite):
            a_la_question.append((invite, self.texte()))
            return ""

        with (
            mock.patch("sys.stdout", mock.Mock(isatty=lambda: True)),
            mock.patch.object(
                sjm,
                "questions_journal",
                return_value=dict(sjm.DEFAUTS, recherche="oom"),
            ),
            mock.patch("builtins.input", side_effect=entree),
        ):
            self.todo._system_journal_lire()
        invites = [i for i, _ in a_la_question]
        self.assertIn("Numéro d'un groupe", invites[0])
        self.assertIn("less", invites[1])
        self.assertNotIn("10 groupes de plus", a_la_question[0][1])
        self.assertIn("10 groupes de plus", a_la_question[1][1])

    def test_rights_are_probed_for_the_chosen_scope_only(self):
        self.processus = FauxProcessus(["ligne\n"])
        self.lire({"portee": "kernel"}, ["n"])
        self.droits.assert_called_once_with(portee="kernel")

    def test_a_group_number_off_the_list_says_so(self):
        self.processus = FauxProcessus(
            [json_entree("demon", 1000 + i, "Killed process") for i in range(3)]
        )
        # Une saisie invalide ramène au sous-menu : aucune autre question.
        self.lire({"recherche": "oom"}, ["9"])
        self.assertIn("Choix invalide : 9", self.vus[-1])
        self.sauver.assert_not_called()

    def test_no_entry(self):
        self.processus = FauxProcessus([], statut=1)
        self.lire({"recherche": "crash"}, [])
        self.assertIn("Aucune entrée", self.texte())
        self.sauver.assert_not_called()

    def test_save_goes_through_the_report_helper(self):
        self.processus = FauxProcessus(["ligne\n"])
        self.lire({}, ["o"])
        nom, lignes = self.sauver.call_args.args
        self.assertEqual(nom, "journal")
        self.assertIn("ligne", lignes)
        self.assertTrue(any("journalctl" in x for x in lignes))

    def test_less_is_offered_only_on_a_terminal(self):
        self.processus = FauxProcessus(["ligne\n"])
        self.lire({}, ["n"])
        self.run.assert_not_called()
        self.processus = FauxProcessus(["ligne\n"])
        self.run.side_effect = None
        self.run.return_value = mock.Mock(returncode=0)
        with mock.patch("sys.stdout", mock.Mock(isatty=lambda: True)):
            self.lire({}, ["o", "n"])
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0], ["less", "-R"])
        self.assertIn("ligne", self.run.call_args.kwargs["input"])

    def test_no_less_without_the_program(self):
        self.processus = FauxProcessus(["ligne\n"])
        with (
            mock.patch("sys.stdout", mock.Mock(isatty=lambda: True)),
            mock.patch(
                "shutil.which",
                side_effect=lambda n: None if n == "less" else "/usr/bin/x",
            ),
        ):
            self.lire({}, ["n"])
        self.run.assert_not_called()


class TestLeCtrlCAuxQuestions(Banc):
    """Un Ctrl-C à une question d'après la lecture ramène au sous-menu :
    aucune question de plus, ni less, ni sauvegarde."""

    def setUp(self):
        super().setUp()
        self.invites = []
        self.run.side_effect = None
        self.run.return_value = mock.Mock(returncode=0)

    def repondre(self, params, reponses):
        reponses = list(reponses)

        def entree(invite):
            self.invites.append(invite)
            reponse = reponses.pop(0)
            if isinstance(reponse, BaseException):
                raise reponse
            return reponse

        with (
            mock.patch("sys.stdout", mock.Mock(isatty=lambda: True)),
            mock.patch.object(
                sjm,
                "questions_journal",
                return_value=dict(sjm.DEFAUTS, **params),
            ),
            mock.patch("builtins.input", side_effect=entree),
        ):
            self.todo._system_journal_lire()

    def test_ctrl_c_at_the_group_question(self):
        self.processus = FauxProcessus(
            [json_entree("demon", 1000 + i, "Killed process") for i in range(3)]
        )
        self.repondre({"recherche": "oom"}, [KeyboardInterrupt()])
        self.assertEqual(len(self.invites), 1)
        self.assertIn("Numéro d'un groupe", self.invites[0])
        self.run.assert_not_called()
        self.sauver.assert_not_called()

    def test_enter_at_the_group_question_goes_on(self):
        self.processus = FauxProcessus(
            [json_entree("demon", 1000 + i, "Killed process") for i in range(3)]
        )
        self.repondre({"recherche": "oom"}, ["", "n", "o"])
        self.assertEqual(len(self.invites), 3)
        self.sauver.assert_called_once()

    def test_ctrl_c_at_the_less_question(self):
        self.processus = FauxProcessus(["ligne\n"])
        self.repondre({}, [KeyboardInterrupt()])
        self.assertEqual(len(self.invites), 1)
        self.assertIn("less", self.invites[0])
        self.run.assert_not_called()
        self.sauver.assert_not_called()

    def test_ctrl_c_at_the_save_question(self):
        self.processus = FauxProcessus(["ligne\n"])
        self.repondre({}, ["n", KeyboardInterrupt()])
        self.assertEqual(len(self.invites), 2)
        self.run.assert_not_called()
        self.sauver.assert_not_called()

    def test_ctrl_c_in_less_returns_to_the_submenu(self):
        self.processus = FauxProcessus(["ligne\n"])
        self.run.side_effect = KeyboardInterrupt
        self.repondre({}, ["o"])
        self.assertEqual(len(self.invites), 1)
        self.assertEqual(self.run.call_args.args[0], ["less", "-R"])
        self.sauver.assert_not_called()

    def test_ctrl_c_during_a_sudo_read_then_at_less(self):
        """Ctrl-C pendant une lecture par sudo, puis à la question de less :
        ni sauvegarde ni autre question."""
        self.droits.return_value = {"system": False}
        self.processus = FauxProcessus(
            ["secret d'un autre compte\n"], interruption=True
        )
        self.run.side_effect = lambda argv, **kw: mock.Mock(returncode=0)
        self.repondre({}, ["o", KeyboardInterrupt()])
        self.assertEqual(len(self.invites), 2)
        self.assertIn("sudo", self.invites[0])
        self.assertIn("less", self.invites[1])
        self.assertIn("interrompue", self.texte())
        self.assertEqual([c.args[0] for c in self.run.call_args_list], [["sudo", "-v"]])
        self.sauver.assert_not_called()

    def test_ctrl_c_during_a_silent_sudo_read_asks_nothing_more(self):
        self.droits.return_value = {"system": False}
        self.processus = FauxProcessus([], interruption=True)
        self.repondre({}, ["o"])
        self.assertEqual(len(self.invites), 1)
        self.assertIn("interrompue", self.texte())
        self.assertIn("Aucune entrée", self.texte())
        self.sauver.assert_not_called()

    def test_ctrl_c_while_printing_returns_to_the_submenu(self):
        for params, lignes, cible in (
            ({}, [f"ligne {i}\n" for i in range(5)], "ligne 2"),
            (
                {"recherche": "oom"},
                [json_entree("demon", 1000 + i, "oom") for i in range(5)],
                "[3] demon[",
            ),
        ):
            with self.subTest(params=params):
                self.invites.clear()
                self.vus.clear()
                self.processus = FauxProcessus(lignes)

                def imprimer(*a, **k):
                    texte = " ".join(map(str, a))
                    if cible in texte:
                        raise KeyboardInterrupt
                    self.vus.append(texte)

                with mock.patch("builtins.print", side_effect=imprimer):
                    self.repondre(params, [])
                self.assertEqual(self.invites, [])
                self.run.assert_not_called()
                self.sauver.assert_not_called()

    def test_ctrl_c_at_the_second_save_question_after_sudo(self):
        self.droits.return_value = {
            "user": True,
            "system": False,
            "kernel": False,
        }
        self.processus = FauxProcessus(["secret d'un autre compte\n"])
        # sudo oui, less non, sauver oui, puis Ctrl-C au second oui.
        self.repondre({}, ["o", "n", "o", KeyboardInterrupt()])
        self.assertEqual(len(self.invites), 4)
        self.sauver.assert_not_called()


class TestLeSudo(Banc):
    def setUp(self):
        super().setUp()
        self.droits.return_value = {
            "user": True,
            "system": False,
            "kernel": False,
        }
        self.run.side_effect = None
        self.run.return_value = mock.Mock(returncode=0)
        self.processus = FauxProcessus(["secret d'un autre compte\n"])

    def test_unreadable_scope_offers_sudo_and_never_pages_as_root(self):
        with mock.patch("sys.stdout", mock.Mock(isatty=lambda: True)):
            # sudo oui, less oui, sauvegarde non.
            self.lire({"portee": "system"}, ["o", "o", "n"])
        argv = self.lances_popen[0]["argv"]
        # timeout borne la lecture côté root, où le SIGKILL d'un compte
        # ordinaire n'arrive pas. --foreground garde journalctl dans le
        # groupe au premier plan du terminal : un Ctrl-C tapé l'atteint
        # directement, même quand il se tait.
        self.assertEqual(
            argv[:7],
            [
                "sudo",
                "-n",
                "--",
                "timeout",
                "--foreground",
                str(sjm.DELAI_LECTURE),
                "journalctl",
            ],
        )
        self.assertIn("--no-pager", argv)
        lances = [c.args[0] for c in self.run.call_args_list]
        self.assertEqual(lances, [["sudo", "-v"], ["less", "-R"]])

    def test_sudo_command_is_shown_before_the_question(self):
        vus_a_la_question = []

        def entree(invite):
            vus_a_la_question.append(self.texte())
            return "n"

        with (
            mock.patch.object(
                sjm,
                "questions_journal",
                return_value=dict(sjm.DEFAUTS, portee="kernel"),
            ),
            mock.patch("builtins.input", side_effect=entree),
        ):
            self.todo._system_journal_lire()
        self.assertIn(
            "sudo -v ; sudo -n -- timeout --foreground 120 journalctl"
            " _TRANSPORT=kernel -b",
            vus_a_la_question[0],
        )
        self.run.assert_not_called()
        self.assertEqual(self.lances_popen, [])

    def test_sudo_refused_runs_nothing(self):
        self.run.return_value = mock.Mock(returncode=1)
        self.lire({}, ["o"])
        self.assertEqual(self.lances_popen, [])
        self.run.side_effect = KeyboardInterrupt
        self.lire({}, ["o"])
        self.assertEqual(self.lances_popen, [])

    def test_own_user_journal_never_goes_through_sudo(self):
        self.droits.return_value = {
            "user": False,
            "system": True,
            "kernel": True,
        }
        self.lire({"portee": "user"}, [])
        self.run.assert_not_called()
        self.assertEqual(self.lances_popen, [])

    def test_sudo_read_warns_before_save(self):
        # sudo oui, sauver oui, puis le second oui après la mise en garde.
        self.lire({}, ["o", "o", "o"])
        self.sauver.assert_called_once()
        texte = self.texte()
        self.assertIn("d'autres comptes", texte)
        self.sauver.reset_mock()
        self.processus = FauxProcessus(["encore\n"])
        self.lire({}, ["o", "o", "n"])
        self.sauver.assert_not_called()

    def test_root_side_timeout_is_named(self):
        # timeout, lancé en root, sort avec 124 quand il arrête journalctl.
        self.processus = FauxProcessus(["ligne\n"], statut=124)
        self.lire({}, ["o", "n"])
        texte = self.texte()
        self.assertIn("arrêtée par timeout côté root après 120 s", texte)
        self.assertNotIn("statut 124", texte)
        self.assertIn("ligne", self.vus)

    def test_status_1_without_output_names_sudo_or_timeout(self):
        self.processus = FauxProcessus([], statut=1)
        self.lire({}, ["o"])
        texte = self.texte()
        self.assertIn("Statut 1 sans sortie : sudo ou timeout refusé.", texte)
        self.assertNotIn("ne correspond", texte)
        # Avec --grep, 1 veut aussi dire « aucune correspondance ».
        self.vus.clear()
        self.processus = FauxProcessus([], statut=1)
        self.lire({"recherche": "oom"}, ["o"])
        self.assertIn(
            "sudo ou timeout refusé, ou aucune entrée ne correspond",
            self.texte(),
        )

    def test_account_read_status_1_without_output_says_nothing_of_sudo(self):
        self.droits.return_value = {"system": True}
        self.processus = FauxProcessus([], statut=1)
        self.lire({"recherche": "oom"}, [])
        self.assertNotIn("sudo", self.texte())
        self.assertIn("Aucune entrée", self.texte())

    def test_account_read_saves_without_the_warning(self):
        self.droits.return_value = {
            "user": True,
            "system": True,
            "kernel": True,
        }
        self.lire({}, ["o"])
        self.sauver.assert_called_once()
        self.assertNotIn("d'autres comptes", self.texte())


class TestLeChoixDeLInterface(Banc):
    def test_form_falls_back_to_questions_without_textual(self):
        self.processus = FauxProcessus(["ligne\n"])
        with (
            mock.patch("sys.stdin", mock.Mock(isatty=lambda: True)),
            mock.patch("sys.stdout", mock.Mock(isatty=lambda: True)),
            mock.patch.dict(sys.modules, {"textual.app": None}),
            mock.patch(
                "shutil.which",
                side_effect=lambda n: None if n == "less" else "/usr/bin/x",
            ),
        ):
            self.assertEqual(sjm.formulaire_journal(dict(sjm.DEFAUTS)), "sans-tui")
            # Quatre Entrée aux questions, puis pas de sauvegarde.
            self.lancer("_system_journal_lire", ["", "", "", "", "n"])
        self.assertEqual(len(self.lances_popen), 1)

    def test_form_is_used_on_a_terminal(self):
        self.processus = FauxProcessus(["ligne\n"])
        with (
            mock.patch("sys.stdin", mock.Mock(isatty=lambda: True)),
            mock.patch("sys.stdout", mock.Mock(isatty=lambda: True)),
            mock.patch.object(
                sjm,
                "formulaire_journal",
                return_value=dict(sjm.DEFAUTS, portee="kernel"),
            ),
            mock.patch.object(sjm, "questions_journal") as questions,
        ):
            self.lancer("_system_journal_lire", ["n", "n"])
        questions.assert_not_called()
        self.assertIn("_TRANSPORT=kernel", self.lances_popen[0]["argv"])

    def test_form_cancel_runs_nothing(self):
        with (
            mock.patch("sys.stdin", mock.Mock(isatty=lambda: True)),
            mock.patch("sys.stdout", mock.Mock(isatty=lambda: True)),
            mock.patch.object(sjm, "formulaire_journal", return_value=None),
        ):
            self.lancer("_system_journal_lire", [])
        self.assertEqual(self.lances_popen, [])


class TestLeRegroupement(unittest.TestCase):
    def test_group_store_is_bounded_and_compact(self):
        lignes = [
            json_entree("demon", 316, f"message {i}", 1_700_000_000_000_000 + i)
            for i in range(120)
        ]
        groupes, derniers = sjm.grouper(iter(lignes), None)
        self.assertEqual(groupes[0]["nombre"], 120)
        pile = derniers[("demon", "316")]
        self.assertEqual(len(pile), sjm.LIGNES_DETAIL)
        for element in pile:
            self.assertIsInstance(element, tuple)
            self.assertTrue(all(isinstance(x, str) for x in element))
        self.assertEqual(pile[-1][1], "message 119")
        self.assertEqual(pile[0][1], "message 70")
        detail = sjm.detail_groupe(groupes[0], derniers)
        self.assertEqual(len(detail), sjm.LIGNES_DETAIL)
        self.assertTrue(detail[-1].endswith("demon[316]: message 119"))


class TestLaValidation(unittest.TestCase):
    def test_same_rules_as_the_questions(self):
        champs = dict(sjm.DEFAUTS, periode="range", debut="hier")
        self.assertEqual(sjm.valider(champs, MAINTENANT), (None, "bad-start"))
        champs.update(debut="08:00", fin="07:00")
        self.assertEqual(sjm.valider(champs, MAINTENANT), (None, "end-before-start"))
        champs.update(fin="demain")
        self.assertEqual(sjm.valider(champs, MAINTENANT), (None, "bad-end"))
        champs.update(fin="", recherche="libre", motif="  ")
        self.assertEqual(sjm.valider(champs, MAINTENANT), (None, "no-pattern"))
        champs.update(recherche="app", app="")
        self.assertEqual(sjm.valider(champs, MAINTENANT), (None, "no-app"))
        champs.update(app="appli")
        params, code = sjm.valider(champs, MAINTENANT)
        self.assertIsNone(code)
        self.assertEqual(params["debut"], "2026-03-04 08:00:00")
        self.assertIsNone(params["fin"])
        self.assertIsNone(params["motif"])
        self.assertEqual(params["app"], "appli")

    def test_dates_are_dropped_outside_a_range(self):
        champs = dict(sjm.DEFAUTS, periode="1h", debut="nimporte")
        params, code = sjm.valider(champs, MAINTENANT)
        self.assertIsNone(code)
        self.assertIsNone(params["debut"])


class TestLeFormulaire(unittest.TestCase):
    def application(self):
        app = sjm.application_journal(dict(sjm.DEFAUTS), MAINTENANT)
        if app is None:
            self.skipTest("Textual absent")
        return app

    def test_the_form_returns_the_params(self):
        app = self.application()

        async def scenario():
            from textual.widgets import Input, Select

            async with app.run_test(size=(120, 60)) as pilote:
                await pilote.pause()
                app.query_one("#periode", Select).value = "range"
                app.query_one("#debut", Input).value = "08:00"
                app.query_one("#recherche", Select).value = "crash"
                app.query_one("#priorite", Select).value = "err"
                await pilote.pause()
                await pilote.click("#lire")
                await pilote.pause()

        asyncio.run(scenario())
        params = app.return_value
        self.assertEqual(params["periode"], "range")
        self.assertEqual(params["debut"], "2026-03-04 08:00:00")
        self.assertEqual(params["recherche"], "crash")
        self.assertEqual(params["priorite"], "err")
        self.assertIsNone(params["fin"])

    def test_a_bad_date_keeps_the_form_open(self):
        app = self.application()
        vu = {}

        async def scenario():
            from textual.widgets import Input, Select, Static

            async with app.run_test(size=(120, 60)) as pilote:
                await pilote.pause()
                app.query_one("#periode", Select).value = "range"
                app.query_one("#debut", Input).value = "hier"
                await pilote.pause()
                await pilote.click("#lire")
                await pilote.pause()
                vu["erreur"] = str(app.query_one("#erreur", Static).render())
                vu["ouvert"] = app.is_running
                await pilote.click("#annuler")
                await pilote.pause()

        asyncio.run(scenario())
        self.assertTrue(vu["ouvert"])
        self.assertIn("début", vu["erreur"])
        self.assertIsNone(app.return_value)


class TestLaPersistance(Banc):
    def setUp(self):
        super().setUp()
        self.etat = self.patcher(
            sj,
            "etat_persistance",
            return_value=etat_journal(self.tmp.name),
        )

    def test_state_lines(self):
        texte = "\n".join(
            sjm.lignes_persistance(
                etat_journal(
                    self.tmp.name,
                    storage="volatile",
                    storage_source="/etc/systemd/journald.conf.d/10-x.conf",
                    max_use="1G",
                    boots=3,
                )
            )
        )
        self.assertIn("volatile", texte)
        self.assertIn("/etc/systemd/journald.conf.d/10-x.conf", texte)
        self.assertIn("3", texte)
        self.assertIn("8.0 Mio", texte)
        self.assertIn("40.0 Gio", texte)
        self.assertIn("4.0 Gio", texte)
        self.assertIn("1G", texte)
        self.assertIn("perdu", texte)

    def test_persistence_plan_runs_after_yes(self):
        # Persistant ? oui ; taille : Entrée (500M) ; lancer ? oui.
        self.lancer("_system_journal_persistance", ["o", "", "o"])
        lances = self.lances()
        self.assertEqual(lances[:2], ["sudo -v", "sudo mkdir -p /var/log/journal"])
        self.assertTrue(any(sj.DROPIN_TAILLE in c and "install" in c for c in lances))
        self.assertEqual(
            lances[-2:],
            [
                "sudo systemctl restart systemd-journald",
                "sudo journalctl --flush",
            ],
        )
        self.assertEqual(self.etat.call_count, 2)
        self.assertIn("SystemMaxUse=500M", self.texte())

    def test_persistence_declined_runs_nothing(self):
        self.lancer("_system_journal_persistance", ["o", "2g", "n"])
        self.assertEqual(self.lances(), [])
        self.assertIn("SystemMaxUse=2G", self.texte())
        self.assertEqual(self.etat.call_count, 1)

    def test_bad_size_is_refused(self):
        self.lancer("_system_journal_persistance", ["o", "beaucoup"])
        self.assertEqual(self.lances(), [])
        self.assertIn("K, M ou G", self.texte())

    def dropin_taille(self):
        dropin = os.path.join(self.tmp.name, sj.DROPIN_TAILLE.lstrip("/"))
        os.makedirs(os.path.dirname(dropin))
        with open(dropin, "w") as fh:
            fh.write("[Journal]\nSystemMaxUse=500M\n")

    def test_revert_is_its_own_choice_when_a_dropin_exists(self):
        self.dropin_taille()
        self.etat.return_value = etat_journal(
            self.tmp.name, dossier=True, max_use="500M"
        )
        # [2] retirer, puis lancer ? oui.
        self.lancer("_system_journal_persistance", ["2", "o"])
        self.assertIn("[1] Changer le plafond de taille du journal", self.texte())
        self.assertIn(
            "[2] Retirer les drop-ins journald écrits par ERPLibre",
            self.texte(),
        )
        self.assertEqual(
            self.lances(),
            [
                "sudo -v",
                f"sudo rm -f {sj.DROPIN_TAILLE}",
                "sudo systemctl restart systemd-journald",
            ],
        )
        self.assertEqual(self.etat.call_count, 2)

    def test_size_cap_is_the_first_choice_when_a_dropin_exists(self):
        self.dropin_taille()
        self.etat.return_value = etat_journal(
            self.tmp.name, dossier=True, max_use="500M"
        )
        # [1] plafond ; taille 1g ; lancer ? oui.
        self.lancer("_system_journal_persistance", ["1", "1g", "o"])
        lances = self.lances()
        self.assertFalse([c for c in lances if nomme(c, "rm -f") or nomme(c, "mkdir")])
        self.assertTrue(any(sj.DROPIN_TAILLE in c and "install" in c for c in lances))
        self.assertEqual(
            lances[-2:],
            [
                "sudo systemctl restart systemd-journald",
                "sudo journalctl --flush",
            ],
        )
        self.assertIn("SystemMaxUse=1G", self.texte())

    def test_enter_at_the_choice_does_nothing(self):
        self.dropin_taille()
        self.etat.return_value = etat_journal(self.tmp.name, dossier=True)
        self.lancer("_system_journal_persistance", [""])
        self.assertEqual(self.lances(), [])

    def test_an_invalid_choice_does_nothing_and_says_so(self):
        self.dropin_taille()
        self.etat.return_value = etat_journal(self.tmp.name, dossier=True)
        for reponse in ("3", "x"):
            with self.subTest(reponse=reponse):
                self.lancer("_system_journal_persistance", [reponse])
                self.assertIn(f"Choix invalide : {reponse}", self.texte())
        self.assertEqual(self.lances(), [])

    def test_persistent_journal_offers_the_size_cap(self):
        # Storage auto et /var/log/journal présent, sans drop-in.
        self.etat.return_value = etat_journal(self.tmp.name, dossier=True)
        # Plafond ? oui ; taille : Entrée (500M) ; lancer ? oui.
        self.lancer("_system_journal_persistance", ["o", "", "o"])
        lances = self.lances()
        self.assertFalse([c for c in lances if nomme(c, "mkdir")])
        self.assertTrue(any(sj.DROPIN_TAILLE in c and "install" in c for c in lances))
        self.assertEqual(
            lances[-2:],
            [
                "sudo systemctl restart systemd-journald",
                "sudo journalctl --flush",
            ],
        )
        texte = self.texte()
        self.assertIn("SystemMaxUse=500M", texte)
        self.assertIn("déjà persistant", texte)
        self.assertEqual(self.etat.call_count, 2)

    def test_persistent_journal_declined_asks_nothing_else(self):
        self.etat.return_value = etat_journal(self.tmp.name, dossier=True)
        # Un seul non : aucune autre question (l'annulation n'a rien à retirer).
        self.lancer("_system_journal_persistance", ["n"])
        self.assertEqual(self.lances(), [])
        self.assertIn("survit", self.texte())

    def test_volatile_declined_asks_nothing_else(self):
        self.lancer("_system_journal_persistance", ["n"])
        self.assertEqual(self.lances(), [])
        self.assertEqual(self.etat.call_count, 1)

    def test_the_plan_gets_a_private_temporary_folder(self):
        vus = []
        vrai = sj.plan_persistance

        def espion(etat, max_use, **kw):
            vus.append(kw)
            return vrai(etat, max_use, **kw)

        self.patcher(sj, "plan_persistance", side_effect=espion)
        self.lancer("_system_journal_persistance", ["o", "", "n"])
        self.assertEqual(len(vus), 1)
        self.assertIn("erplibre_journald_", vus[0]["dossier_tmp"])
        self.assertTrue(vus[0]["stamp"])

    def test_nixos_shows_the_snippet(self):
        self.etat.return_value = etat_journal(self.tmp.name, nix=True)
        self.lancer("_system_journal_persistance", ["o", ""])
        self.assertEqual(self.lances(), [])
        self.assertIn('services.journald.storage = "persistent";', self.texte())


class TestLesTraductions(unittest.TestCase):
    def test_every_key_of_the_menu_is_translated(self):
        with open(sjm.__file__, encoding="utf-8") as fh:
            source = fh.read()
        cles = set(re.findall(r'\bt\(\s*"((?:[^"\\]|\\.)*)"', source))
        cles |= set(re.findall(r"\bt\(\s*'((?:[^'\\]|\\.)*)'", source))
        for table in (
            sjm.RAISONS_JOURNAL,
            sjm.ALERTES_JOURNAL,
            sjm.MESSAGES_SAISIE,
        ):
            cles.update(table.values())
        for options in sjm.OPTIONS.values():
            cles.update(libelle for _, libelle in options)
        cles.update(sjm.TITRES.values())
        manquantes = sorted(
            c
            for c in cles
            if not {"fr", "en"} <= set(todo_i18n.TRANSLATIONS.get(c, {}))
        )
        self.assertEqual(manquantes, [])


if __name__ == "__main__":
    unittest.main()
