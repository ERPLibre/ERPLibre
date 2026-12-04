#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le sous-menu Descripteurs de fichiers : le palmarès en lignes, la vue de
toute la machine par sudo et son repli, la surveillance qu'un Ctrl-C arrête
proprement, et les deux plans de limite (un processus, la session) qui ne
lancent rien sans oui, ni sans le second oui d'une baisse.

Les vues et l'état de la session sont fabriqués ; les commandes passent par
un execute factice et subprocess.run est interdit : un test ne lit rien de
la machine qui le lance et n'exécute rien.
"""

import ast
import contextlib
import hashlib
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import system_fd as sfd  # noqa: E402
from script.todo import system_fd_menu as sfm  # noqa: E402
from script.todo import system_rapport, todo_i18n  # noqa: E402

_PILE = contextlib.ExitStack()


def setUpModule():
    global _PILE
    with contextlib.ExitStack() as pile:
        pile.callback(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "fr"
        _PILE = pile.pop_all()


def tearDownModule():
    _PILE.close()


def proc(
    pid,
    nom,
    ouverts,
    soft,
    hard=524288,
    uid=None,
    types=None,
    starttime=500,
):
    pourcentage = None
    if ouverts is not None and soft:
        pourcentage = round(100.0 * ouverts / soft, 1)
    return {
        "pid": pid,
        "nom": nom,
        "uid": os.getuid() if uid is None else uid,
        "ppid": 100,
        "starttime": starttime,
        "ouverts": ouverts,
        "soft": soft,
        "hard": hard,
        "pourcentage": pourcentage,
        "lisible": ouverts is not None,
        "types": types or {},
    }


def stat_refuse(pid):
    "Ce que system_fd.processus rend quand stat est refusé (hidepid=1)."
    p = proc(pid, None, None, None, hard=None)
    p.update(ppid=None, starttime=None)
    return p


def vue_fabriquee(processus=None, illisibles=0, hidepid=False):
    if processus is None:
        processus = [
            proc(4242, "appli", 900, 1024, types={"socket": 700, "file": 200}),
            proc(4243, "demon", 100, 1024, types={"pipe": 60, "file": 40}),
            proc(4244, "outil", 10, None),
        ]
    return {
        "processus": processus,
        "illisibles": illisibles,
        "hidepid": hidepid,
        "systeme": {"alloues": 9000, "max": 800000, "nr_open": 1048576},
    }


def etat_session(racine, soft=4096, hard=524288, **autres):
    etat = {
        "lecture_ok": True,
        "soft": soft,
        "hard": hard,
        "manager_hard": 524288,
        "setters": [
            {"path": "/etc/systemd/user.conf", "value": "1024:524288"},
            {
                "path": "/etc/systemd/user.conf.d/10-exemple.conf",
                "value": f"{soft}:{hard}",
            },
        ],
        "sessions": 2,
        "linger": True,
        "nix": False,
        "racine": racine,
        "home": "/srv/exemple/home",
    }
    etat.update(autres)
    return etat


# Le programme que la vue sudo montre et dont elle donne l'empreinte.
PROGRAMME = "import json, os, sys\n\n\ndef lister(proc):\n    return {}\n"


class Banc(unittest.TestCase):
    """Un TODO sans __init__, un execute factice, et print/input captés."""

    def setUp(self):
        from script.todo.todo import TODO

        self.TODO = TODO
        self.todo = TODO.__new__(TODO)
        self.todo.execute = mock.Mock()
        self.todo.execute.exec_command_live.return_value = 0
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vus = []
        for patch in (
            mock.patch(
                "builtins.print",
                side_effect=lambda *a, **k: self.vus.append(" ".join(map(str, a))),
            ),
            mock.patch(
                "subprocess.run",
                side_effect=AssertionError("subprocess.run inattendu"),
            ),
            mock.patch("script.todo.todo_telemetry.record", return_value=None),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        # Aucune vue réelle, aucun sudo réel, aucun rapport réel.
        self.lister = self.patcher(sfd, "lister", return_value=vue_fabriquee())
        self.lister_sudo = self.patcher(
            sfd, "lister_sudo", side_effect=AssertionError("sudo inattendu")
        )
        # lister est remplacé : inspect ne recopierait pas sa source.
        self.patcher(sfd, "code_sudo", return_value=PROGRAMME)
        self.sauver = self.patcher(
            system_rapport,
            "sauver",
            return_value="/srv/exemple/erplibre/private/diagnostic/r.txt",
        )

    def patcher(self, cible, nom, **kw):
        p = mock.patch.object(cible, nom, **kw)
        objet = p.start()
        self.addCleanup(p.stop)
        return objet

    def lancer(self, methode, reponses, *args, **kw):
        with mock.patch("builtins.input", side_effect=list(reponses)):
            return getattr(self.todo, methode)(*args, **kw)

    def lances(self):
        return [c.args[0] for c in self.todo.execute.exec_command_live.call_args_list]

    def texte(self):
        return "\n".join(self.vus)


class TestLaNavigation(Banc):
    def test_entry_10_opens_descriptors(self):
        with (
            mock.patch.object(self.TODO, "_system_fd") as fd,
            mock.patch("click.prompt", side_effect=["10", "0"]),
        ):
            self.todo.prompt_execute_system()
        fd.assert_called_once_with()

    def test_system_menu_lists_descriptors_tenth(self):
        with mock.patch("click.prompt", side_effect=["0"]) as invite:
            self.todo.prompt_execute_system()
        texte = invite.call_args.args[0]
        self.assertIn("[10] 📂 Descripteurs de fichiers", texte)
        self.assertIn("── Ressources des processus ──", texte)
        self.assertLess(
            texte.index("── Ressources des processus ──"),
            texte.index("[10] "),
        )
        self.assertIn("[9] 💾 Mémoire Swap", texte)

    def test_each_submenu_entry_calls_its_action(self):
        attendus = {
            "1": "_system_fd_palmares",
            "2": "_system_fd_detail",
            "3": "_system_fd_surveiller",
            "4": "_system_fd_prlimit",
            "5": "_system_fd_session",
            "6": "_system_fd_appli",
        }
        for touche, methode in attendus.items():
            with (
                self.subTest(touche=touche),
                mock.patch.object(self.TODO, methode) as action,
                mock.patch("click.prompt", side_effect=[touche, "0"]),
            ):
                self.todo._system_fd()
            action.assert_called_once_with()

    def test_the_breadcrumb_names_descriptors(self):
        with mock.patch("click.prompt", side_effect=["0"]) as invite:
            self.todo._system_fd()
        self.assertIn("File descriptors", invite.call_args.args[0])
        self.assertIn("[5] ", invite.call_args.args[0])
        self.assertIn("[6] ", invite.call_args.args[0])


class TestLePalmares(unittest.TestCase):
    def test_top_lines(self):
        lignes = sfm.lignes_palmares(vue_fabriquee(illisibles=7, hidepid=True), n=15)
        texte = "\n".join(lignes)
        rang_appli = texte.index("appli")
        rang_demon = texte.index("demon")
        rang_outil = texte.index("outil")
        self.assertLess(rang_appli, rang_demon)
        self.assertLess(rang_demon, rang_outil)
        ligne = next(x for x in lignes if "appli" in x)
        for attendu in ("[1]", "4242", "900/1024", "87.9 %", "socket"):
            self.assertIn(attendu, ligne)
        self.assertIn("[2]", next(x for x in lignes if "demon" in x))
        self.assertIn("pipe", next(x for x in lignes if "demon" in x))
        self.assertIn("7", next(x for x in lignes if "illisible" in x))
        self.assertTrue(any("hidepid" in x for x in lignes))
        self.assertTrue(any("800000" in x for x in lignes))
        equivalent = next(x for x in lignes if "Équivalent" in x)
        self.assertIn("ls /proc/4242/fd | wc -l", equivalent)
        self.assertIn("grep 'open files' /proc/4242/limits", equivalent)
        self.assertLess(
            lignes.index(next(x for x in lignes if "illisible" in x)),
            lignes.index(equivalent),
        )

    def test_n_bounds_the_list(self):
        lignes = sfm.lignes_palmares(vue_fabriquee(), n=1)
        texte = "\n".join(lignes)
        self.assertIn("appli", texte)
        self.assertNotIn("demon", texte)

    def test_no_hidepid_line_when_it_does_not_apply(self):
        lignes = sfm.lignes_palmares(vue_fabriquee())
        self.assertFalse(any("hidepid" in x for x in lignes))
        self.assertFalse(any("illisible" in x for x in lignes))

    def test_a_long_max_file_max_is_unlimited(self):
        vue = vue_fabriquee()
        vue["systeme"]["max"] = 2**63 - 1
        ligne = next(x for x in sfm.lignes_palmares(vue) if "fs.file-nr" in x)
        self.assertIn("sur illimité (fs.file-nr)", ligne)
        self.assertNotIn(str(2**63 - 1), ligne)
        vue["systeme"]["max"] = 800000
        ligne = next(x for x in sfm.lignes_palmares(vue) if "fs.file-nr" in x)
        self.assertIn("sur 800000 (fs.file-nr)", ligne)

    def test_names_cannot_write_to_the_terminal(self):
        vue = vue_fabriquee([proc(5, "a\x1b[2Jb", 10, 1024)])
        self.assertNotIn("\x1b", "\n".join(sfm.lignes_palmares(vue)))


class TestLaTailleDuPalmares(Banc):
    def rangs(self, lignes):
        return [x for x in lignes if x.strip().startswith("[")]

    def test_one_constant_bounds_the_list_and_the_choice(self):
        self.assertEqual(sfm.PALMARES, 15)
        vue = vue_fabriquee([proc(5000 + i, f"p{i}", 100, 1024) for i in range(20)])
        self.assertEqual(len(self.rangs(sfm.lignes_palmares(vue))), 15)
        with mock.patch.object(sfm, "PALMARES", 2):
            self.assertEqual(len(self.rangs(sfm.lignes_palmares(vue))), 2)
            self.assertIsNone(self.lancer("_system_fd_choisir", ["3"], vue))
            self.assertIn("Choix invalide : 3", self.texte())
            choisi = self.lancer("_system_fd_choisir", ["2"], vue)
        self.assertEqual(choisi["pid"], 5001)


class TestDetailEtSurveillance(Banc):
    def test_they_read_only_this_account_and_say_it_once(self):
        self.patcher(sfd, "processus", return_value=None)
        for methode in ("_system_fd_detail", "_system_fd_surveiller"):
            with self.subTest(methode=methode):
                self.vus.clear()
                self.lister.reset_mock()
                invites = []

                def entree(invite):
                    invites.append(invite)
                    return ""

                with mock.patch("builtins.input", side_effect=entree):
                    getattr(self.todo, methode)()
                self.assertFalse(any("sudo" in i for i in invites))
                self.lister.assert_called_once_with(uid=os.getuid(), detail=True)
                self.assertEqual(
                    self.texte().count("ne lisent que les processus de ce compte"),
                    1,
                )
        self.lister_sudo.assert_not_called()


class TestLaVue(Banc):
    def test_whole_machine_declined_never_calls_sudo(self):
        vue = self.lancer("_system_fd_vue", ["n"])
        self.lister_sudo.assert_not_called()
        self.lister.assert_called_once()
        self.assertEqual(self.lister.call_args.kwargs["uid"], os.getuid())
        self.assertEqual(vue, vue_fabriquee())

    def test_command_and_digest_are_shown_before_the_question(self):
        code = sfd.code_sudo()
        empreinte = hashlib.sha256(code.encode("utf-8")).hexdigest()
        vus_a_la_question = []

        def entree(invite):
            vus_a_la_question.append(self.texte())
            return ""

        with mock.patch("builtins.input", side_effect=entree):
            self.todo._system_fd_vue()
        avant = vus_a_la_question[0]
        self.assertIn("Va exécuter : sudo -v ; sudo -n -- python3 -I -", avant)
        self.assertIn(empreinte, avant)
        self.assertIn(f"{len(code.splitlines())} lignes", avant)
        # Entrée vaut non : rien ne passe par sudo.
        self.lister_sudo.assert_not_called()
        self.lister.assert_called_once()

    def test_v_shows_the_program_then_asks_again(self):
        invites = []

        def entree(invite):
            invites.append(invite)
            return ["v", "n"][len(invites) - 1]

        with mock.patch("builtins.input", side_effect=entree):
            self.todo._system_fd_vue()
        self.assertEqual(len(invites), 2)
        self.assertIn("v", invites[0])
        texte = self.texte()
        self.assertIn("def lister(", texte)
        # Le programme s'affiche entre les deux questions, une fois.
        self.assertEqual(texte.count("def lister("), 1)
        self.lister_sudo.assert_not_called()

    def test_eof_or_ctrl_c_at_the_question_reads_nothing(self):
        for arret in (EOFError, KeyboardInterrupt):
            with self.subTest(arret=arret.__name__):
                self.lister.reset_mock()
                self.assertIsNone(self.lancer("_system_fd_vue", [arret()]))
                self.lister.assert_not_called()
                self.lister_sudo.assert_not_called()

    def test_sudo_refused_falls_back_to_account_view(self):
        self.lister_sudo.side_effect = None
        self.lister_sudo.return_value = None
        vue = self.lancer("_system_fd_vue", ["o"])
        self.lister_sudo.assert_called_once_with()
        self.assertEqual(self.lister.call_args.kwargs["uid"], os.getuid())
        self.assertEqual(vue, vue_fabriquee())
        self.assertIn("sudo", self.texte())

    def test_sudo_view_is_used_when_given(self):
        machine = vue_fabriquee([proc(1, "init", 100, 1024, uid=0)])
        self.lister_sudo.side_effect = None
        self.lister_sudo.return_value = machine
        self.assertEqual(self.lancer("_system_fd_vue", ["o"]), machine)
        self.lister.assert_not_called()

    def test_sudo_trace_is_shown_then_account_view(self):
        trace = "\n".join(
            ["Traceback (most recent call last):"] + [f"  ligne {i}" for i in range(30)]
        )
        self.lister_sudo.side_effect = sfd.ErreurSudo(trace)
        vue = self.lancer("_system_fd_vue", ["o"])
        self.assertEqual(vue, vue_fabriquee())
        self.assertIn("ligne 0", self.texte())
        self.assertNotIn("ligne 25", self.texte())

    def test_palmares_offers_to_save(self):
        self.lancer("_system_fd_palmares", ["n", "o"])
        self.assertEqual(self.sauver.call_args.args[0], "descripteurs")
        self.assertIn("appli", "\n".join(self.sauver.call_args.args[1]))
        self.assertIn("r.txt", self.texte())

    def test_palmares_save_declined(self):
        self.lancer("_system_fd_palmares", ["n", "n"])
        self.sauver.assert_not_called()

    def vue_sudo(self):
        machine = vue_fabriquee([proc(1, "init", 100, 1024, uid=0)])
        machine["sudo"] = True
        self.lister_sudo.side_effect = None
        self.lister_sudo.return_value = machine

    def test_palmares_read_as_root_asks_a_second_yes(self):
        self.vue_sudo()
        self.lancer("_system_fd_palmares", ["o", "o", "o"])
        self.assertIn("lue en root", self.texte())
        self.assertEqual(self.sauver.call_args.args[0], "descripteurs")

    def test_palmares_read_as_root_second_no_saves_nothing(self):
        self.vue_sudo()
        for second in ("n", "", KeyboardInterrupt, EOFError):
            with self.subTest(second=second):
                self.sauver.reset_mock()
                self.lancer("_system_fd_palmares", ["o", "o", second])
                self.sauver.assert_not_called()

    def test_palmares_of_the_account_asks_one_yes(self):
        self.lancer("_system_fd_palmares", ["n", "o"])
        self.assertNotIn("lue en root", self.texte())
        self.sauver.assert_called_once()

    def test_palmares_save_error_is_shown(self):
        self.sauver.side_effect = OSError(28, "No space left on device")
        self.lancer("_system_fd_palmares", ["n", "o"])
        self.assertIn("No space left on device", self.texte())
        self.assertNotIn("r.txt", self.texte())


class TestAbandonALaQuestionSudo(Banc):
    """EOF ou Ctrl-C à la question sudo de [1] et de [4] : retour au
    sous-menu, sans rien lister ni poser d'autre question."""

    def abandonner(self, touche, arret):
        invites = []

        def entree(invite):
            invites.append(invite)
            if len(invites) == 1:
                raise arret()
            raise AssertionError(f"question inattendue : {invite}")

        plan = self.patcher(sfd, "plan_prlimit")
        with (
            mock.patch("builtins.input", side_effect=entree),
            mock.patch("click.prompt", side_effect=[touche, "0"]) as menu,
        ):
            self.todo._system_fd()
        self.assertEqual(len(invites), 1)
        self.assertIn("sudo", invites[0])
        # La question suivante est celle du sous-menu.
        self.assertEqual(menu.call_count, 2)
        self.lister.assert_not_called()
        self.lister_sudo.assert_not_called()
        self.sauver.assert_not_called()
        plan.assert_not_called()
        self.assertEqual(self.lances(), [])

    def test_palmares(self):
        for arret in (KeyboardInterrupt, EOFError):
            with self.subTest(arret=arret.__name__):
                self.abandonner("1", arret)

    def test_prlimit(self):
        for arret in (KeyboardInterrupt, EOFError):
            with self.subTest(arret=arret.__name__):
                self.abandonner("4", arret)


class TestLeDetail(Banc):
    def test_detail_lists_types_by_count(self):
        self.patcher(
            sfd,
            "processus",
            return_value=proc(
                4242,
                "appli",
                900,
                1024,
                types={"socket": 700, "anon": 5, "anon:eventfd": 5},
            ),
        )
        self.lancer("_system_fd_detail", ["1"])
        texte = self.texte()
        self.assertIn("socket", texte)
        self.assertIn("700", texte)
        self.assertIn("anon:eventfd", texte)
        self.assertLess(texte.rindex("socket"), texte.rindex("anon:eventfd"))
        sfd.processus.assert_called_once_with(4242, detail=True)

    def test_detail_of_a_process_whose_stat_is_refused(self):
        self.patcher(sfd, "processus", return_value=stat_refuse(4242))
        self.lancer("_system_fd_detail", ["1"])
        # Le palmarès porte son propre « ∞ » : seule la suite compte.
        apres = self.texte().split("Équivalent")[-1]
        self.assertIn("ne se lisent pas depuis ce compte", apres)
        self.assertNotIn("None", apres)
        self.assertNotIn("∞", apres)

    def test_detail_of_a_vanished_process(self):
        self.patcher(sfd, "processus", return_value=None)
        self.lancer("_system_fd_detail", ["1"])
        self.assertEqual(self.lances(), [])


class TestLaSurveillance(Banc):
    def test_watch_stops_cleanly_on_ctrl_c(self):
        comptes = iter([900, 920, 940, 960])
        self.patcher(
            sfd,
            "processus",
            side_effect=lambda pid, **kw: proc(pid, "appli", next(comptes), 1024),
        )
        horloge = iter(float(x) for x in range(0, 1000, 5))
        appels = []

        def dormir(secondes):
            appels.append(secondes)
            if len(appels) == 3:
                raise KeyboardInterrupt

        self.lancer(
            "_system_fd_surveiller",
            ["1", "", ""],
            dormir=dormir,
            horloge=lambda: next(horloge),
        )
        self.assertEqual(appels, [5, 5, 5])
        texte = self.texte()
        for compte in ("900", "920", "940"):
            self.assertIn(compte, texte)
        self.assertNotIn("960", texte)
        # 20 descripteurs toutes les 5 s : 240 par minute ; 84 restants.
        self.assertIn("Tendance : +240.0 descripteurs par minute.", texte)
        # 21 s : sous une minute, le délai se dit en secondes.
        self.assertIn("la limite soft est atteinte dans 21 secondes", texte)

    def test_watch_ends_after_its_duration(self):
        self.patcher(
            sfd,
            "processus",
            side_effect=lambda pid, **kw: proc(pid, "appli", 900, 1024),
        )
        horloge = iter(float(x) for x in range(0, 10000, 30))
        dormir = mock.Mock()
        self.lancer(
            "_system_fd_surveiller",
            ["1", "30", "1"],
            dormir=dormir,
            horloge=lambda: next(horloge),
        )
        # 0, 30 et 60 s : la troisième atteint la minute demandée.
        self.assertEqual(dormir.call_count, 2)

    def test_watch_stops_when_the_process_is_gone(self):
        self.patcher(sfd, "processus", side_effect=[None])
        dormir = mock.Mock()
        self.lancer(
            "_system_fd_surveiller",
            ["1", "", ""],
            dormir=dormir,
            horloge=lambda: 0.0,
        )
        dormir.assert_not_called()

    def test_watch_bad_interval_runs_nothing(self):
        processus = self.patcher(sfd, "processus")
        for mauvais in ("x", "0", "-5"):
            with self.subTest(mauvais=mauvais):
                self.lancer(
                    "_system_fd_surveiller",
                    ["1", mauvais],
                    dormir=mock.Mock(),
                    horloge=lambda: 0.0,
                )
        processus.assert_not_called()


class TestLaLimiteDunProcessus(Banc):
    def setUp(self):
        super().setUp()
        self.meme = self.patcher(sfd, "meme_processus", return_value=True)
        self.relu = self.patcher(
            sfd,
            "processus",
            return_value=proc(4242, "appli", 900, 4096),
        )

    def test_prlimit_runs_after_yes_and_identity_check(self):
        ordre = []
        self.meme.side_effect = lambda cible: ordre.append("verifie") or True
        self.todo.execute.exec_command_live.side_effect = lambda *a, **k: (
            ordre.append("lance") or 0
        )
        self.lancer("_system_fd_prlimit", ["n", "1", "4096", "", "o"])
        self.assertEqual(
            [c.args[0] for c in self.todo.execute.exec_command_live.call_args_list],
            ["prlimit --pid 4242 --nofile=4096:"],
        )
        self.assertEqual(ordre, ["verifie", "lance"])
        self.assertEqual(self.meme.call_args.args[0]["pid"], 4242)
        # La limite relue s'affiche.
        self.relu.assert_called_with(4242)
        self.assertIn("4096", self.vus[-1] + self.vus[-2])

    def test_a_refused_stat_after_prlimit_shows_no_made_up_limit(self):
        self.relu.return_value = stat_refuse(4242)
        self.lancer("_system_fd_prlimit", ["n", "1", "4096", "", "o"])
        self.assertEqual(self.lances(), ["prlimit --pid 4242 --nofile=4096:"])
        apres = self.texte().split("Terminé.")[-1]
        self.assertIn("Sa limite ne se lit plus depuis ce compte", apres)
        self.assertNotIn("∞", apres)

    def test_no_runs_nothing(self):
        self.lancer("_system_fd_prlimit", ["n", "1", "4096", "", "n"])
        self.assertEqual(self.lances(), [])
        self.meme.assert_not_called()

    def test_prlimit_pid_reused_runs_nothing(self):
        self.meme.return_value = False
        self.lancer("_system_fd_prlimit", ["n", "1", "4096", "", "o"])
        self.assertEqual(self.lances(), [])
        self.assertIn("4242", self.texte())
        self.assertIn("réutilisé", self.texte())

    def test_lower_hard_needs_second_yes(self):
        self.lancer("_system_fd_prlimit", ["n", "1", "4096", "8192", "o", "n"])
        self.assertEqual(self.lances(), [])
        self.meme.assert_not_called()
        self.lancer("_system_fd_prlimit", ["n", "1", "4096", "8192", "o", "o"])
        self.assertEqual(self.lances(), ["prlimit --pid 4242 --nofile=4096:8192"])

    def test_refusal_is_explained(self):
        # 900 ouverts : 1000 laisse moins de 25 % de marge.
        self.lancer("_system_fd_prlimit", ["n", "1", "1000", ""])
        self.assertEqual(self.lances(), [])
        self.assertIn("1125", self.texte())

    def test_above_nr_open_shows_the_count_not_a_size(self):
        self.lancer("_system_fd_prlimit", ["n", "1", "2000000", "2000000"])
        self.assertIn("1048576", self.texte())
        self.assertNotIn("Mio", self.texte())

    def test_bad_number_runs_nothing(self):
        plan = self.patcher(sfd, "plan_prlimit")
        for mauvais in (
            "",
            "x",
            "-1",
            "99",
            "0",
            EOFError(),
            KeyboardInterrupt(),
        ):
            with self.subTest(mauvais=mauvais):
                self.lancer("_system_fd_prlimit", ["n", mauvais])
        for mauvais in ("", "x", "-1", EOFError()):
            with self.subTest(soft=mauvais):
                self.lancer("_system_fd_prlimit", ["n", "1", mauvais])
        for mauvais in ("x", "-1", EOFError()):
            with self.subTest(hard=mauvais):
                self.lancer("_system_fd_prlimit", ["n", "1", "4096", mauvais])
        plan.assert_not_called()
        self.assertEqual(self.lances(), [])

    def test_a_process_number_off_the_list_says_so(self):
        plan = self.patcher(sfd, "plan_prlimit")
        self.lancer("_system_fd_prlimit", ["n", "99"])
        self.assertIn("Choix invalide : 99", self.texte())
        plan.assert_not_called()


class LaLimiteParLaLigneDeCommande(Banc):
    """« todo.py fd-limit <pid> » : le parcours de la limite d'un
    processus sans palmarès ni question sudo, pour la touche FD du deck."""

    def setUp(self):
        super().setUp()
        self.meme = self.patcher(sfd, "meme_processus", return_value=True)
        self.relu = self.patcher(
            sfd, "processus", return_value=proc(4242, "appli", 900, 1024)
        )
        self.nr_open = self.patcher(sfd, "nr_open", return_value=1048576)

    def test_under_the_alert_nothing_is_asked_unless_wanted(self):
        """Sous 80 % de la soft, le parcours dit qu'il n'y a rien à changer
        et s'arrête sur Entrée ; « o » mène à la nouvelle limite."""
        self.relu.return_value = proc(4242, "appli", 60, 1024)
        self.assertEqual(0, self.lancer("fd_limit_cli", [""], ["4242"]))
        self.assertIn("6 % de sa limite soft", self.texte())
        self.assertNotIn("Nouvelle limite soft", self.texte())
        self.assertEqual(self.lances(), [])
        self.lancer("fd_limit_cli", ["o", "2048", "", "o"], ["4242"])
        self.assertEqual(self.lances(), ["prlimit --pid 4242 --nofile=2048:"])

    def test_pid_skips_the_choice(self):
        code = self.lancer("fd_limit_cli", ["4096", "", "o"], ["4242"])
        self.assertEqual(0, code)
        self.lister.assert_not_called()
        self.lister_sudo.assert_not_called()
        self.assertEqual(self.lances(), ["prlimit --pid 4242 --nofile=4096:"])
        self.assertEqual(self.relu.call_args_list[0].args, (4242,))
        self.assertIn("appli (4242)", self.texte())

    def test_nr_open_is_read_without_the_view(self):
        self.nr_open.return_value = 2048
        self.lancer("fd_limit_cli", ["4096", ""], ["4242"])
        self.assertEqual(self.lances(), [])
        self.assertIn("2048", self.texte())

    def test_bad_or_absent_pid_returns_1(self):
        for argv in ([], ["x"], ["-3"], ["0"], ["1", "2"]):
            with self.subTest(argv=argv):
                self.assertEqual(1, self.lancer("fd_limit_cli", [], argv))
        self.relu.return_value = None
        self.assertEqual(1, self.lancer("fd_limit_cli", [], ["4242"]))
        self.assertIn("fd-limit <pid>", self.texte())
        self.assertEqual(self.lances(), [])

    def test_a_pid_whose_stat_is_refused_proposes_nothing(self):
        """stat refusé (hidepid) : processus rend nom à None et des limites
        inconnues ; rien n'est demandé ni lancé."""
        illisible = proc(4242, None, None, None, hard=None)
        illisible["lisible"] = False
        self.relu.return_value = illisible
        plan = self.patcher(sfd, "plan_prlimit")
        self.assertEqual(0, self.lancer("fd_limit_cli", [], ["4242"]))
        self.assertIn("ne se lit pas depuis ce compte", self.texte())
        plan.assert_not_called()
        self.assertEqual(self.lances(), [])

    def test_a_terminal_waits_for_enter_before_closing(self):
        """Le terminal du deck se ferme avec la commande : sur un terminal,
        la sortie attend Entrée ; sans terminal, rien n'est demandé."""
        tty = mock.Mock(isatty=mock.Mock(return_value=True))
        tube = mock.Mock(isatty=mock.Mock(return_value=False))
        with mock.patch("builtins.input", return_value="") as entree:
            sfm._attendre_fermeture(tty)
            entree.assert_called_once()
            entree.reset_mock()
            sfm._attendre_fermeture(tube)
            entree.assert_not_called()
        with mock.patch("builtins.input", side_effect=EOFError):
            sfm._attendre_fermeture(tty)
        with mock.patch.object(sfm, "_attendre_fermeture") as attendre:
            self.lancer("fd_limit_cli", [], ["x"])
            self.lancer("fd_limit_cli", ["4096", "", "o"], ["4242"])
        self.assertEqual(2, attendre.call_count)

    def test_todo_dispatches_fd_limit_before_the_menu(self):
        chemin = os.path.join(os.path.dirname(sfm.__file__), "todo.py")
        with open(chemin, encoding="utf-8") as fh:
            source = fh.read()
        principal = source[source.rindex('if __name__ == "__main__":') :]
        self.assertIn('sys.argv[1:2] == ["fd-limit"]', principal)
        self.assertLess(principal.index('["fd-limit"]'), principal.index("todo.run()"))


class TestLaLimiteDeLaSession(Banc):
    def setUp(self):
        super().setUp()
        self.etats = [etat_session(self.tmp.name)]
        self.etat = self.patcher(
            sfd, "etat_session", side_effect=lambda: self.etats.pop(0)
        )
        self.gestionnaire = self.patcher(sfd, "limites_gestionnaire", return_value=None)

    def test_after_applying_the_manager_limits_line_is_shown(self):
        self.etats = [
            etat_session(self.tmp.name),
            etat_session(self.tmp.name, soft=8192, hard=524288),
        ]
        self.gestionnaire.return_value = {
            "pid": 1234,
            "ligne": "Max open files 8192 524288 files",
        }
        self.lancer("_system_fd_session", ["8192", "524288", "o", "o"])
        texte = self.texte()
        ligne = next(x for x in self.vus if "Max open files" in x)
        self.assertIn("1234", ligne)
        self.assertIn("Max open files 8192 524288 files", ligne)
        self.assertLess(texte.index("en vigueur"), texte.index(ligne))

    def test_manager_line_unknown_or_plan_declined(self):
        self.etats = [etat_session(self.tmp.name), etat_session(self.tmp.name)]
        self.lancer("_system_fd_session", ["8192", "524288", "o", "n"])
        self.gestionnaire.assert_called_once_with()
        self.assertNotIn("Max open files", self.texte())
        self.gestionnaire.reset_mock()
        self.etats = [etat_session(self.tmp.name)]
        self.lancer("_system_fd_session", ["8192", "524288", "n"])
        self.gestionnaire.assert_not_called()

    def test_ctrl_c_at_the_reload_question_returns_to_the_submenu(self):
        self.etats = [etat_session(self.tmp.name), etat_session(self.tmp.name)]
        for interruption in (KeyboardInterrupt(), EOFError()):
            with self.subTest(interruption=type(interruption).__name__):
                self.vus.clear()
                self.etat.reset_mock()
                self.etats = [
                    etat_session(self.tmp.name),
                    etat_session(self.tmp.name),
                ]
                self.lancer(
                    "_system_fd_session",
                    ["8192", "524288", "o", interruption],
                )
                self.assertNotIn("systemctl --user daemon-reload", self.lances())
                # Ni relecture de l'état, ni ligne du gestionnaire.
                self.assertEqual(self.etat.call_count, 1)
                self.assertNotIn("en vigueur", self.texte())
        self.gestionnaire.assert_not_called()

    def test_ctrl_c_during_reload_returns_to_the_submenu(self):
        self.etats = [etat_session(self.tmp.name), etat_session(self.tmp.name)]

        def lancer(cmd, **kw):
            if "daemon-reload" in cmd:
                raise KeyboardInterrupt
            return 0

        self.todo.execute.exec_command_live.side_effect = lancer
        with mock.patch("click.prompt", side_effect=["5", "0"]) as invite:
            resultat = self.lancer("_system_fd", ["8192", "524288", "o", "o"])
        self.assertIs(resultat, False)
        self.assertEqual(invite.call_count, 2)
        self.assertIn("Interrompu à : systemctl --user daemon-reload", self.texte())
        self.assertNotIn("en vigueur", self.texte())

    def test_a_revert_that_cannot_be_saved_runs_nothing(self):
        self.sauver.side_effect = OSError(28, "No space left on device")
        with mock.patch("builtins.open", wraps=open) as ouvrir:
            self.lancer("_system_fd_session", ["8192", "524288", "o"])
        # sudo -v passe avant la sauvegarde du retour, et ne change rien.
        self.assertEqual(self.lances(), ["sudo -v"])
        ecritures = [
            c for c in ouvrir.call_args_list if "w" in (c.args[1:2] or ("",))[0]
        ]
        self.assertEqual(ecritures, [])
        self.assertIn("No space left on device", self.texte())
        self.assertIn("Rien n'a changé", self.texte())

    def test_shows_setters_sessions_linger_and_revert_before_asking(self):
        vus_avant = []

        def repondre(invite):
            if "(y/N)" in invite or "(o/N)" in invite:
                vus_avant.extend(self.vus)
                return "n"
            return reponses.pop(0)

        reponses = ["8192", "16384"]
        with mock.patch("builtins.input", side_effect=repondre):
            self.todo._system_fd_session()
        avant = "\n".join(vus_avant)
        self.assertLess(
            avant.index("/etc/systemd/user.conf "),
            avant.index("10-exemple.conf"),
        )
        self.assertIn("Sessions ouvertes de ce compte : 2", avant)
        self.assertIn("linger", avant.lower())
        self.assertIn(f"sudo rm -f {sfd.DROPIN_SESSION}", avant)
        self.assertEqual(self.lances(), [])
        self.sauver.assert_not_called()

    def test_session_lowering_needs_second_yes_and_saves_revert_first(self):
        self.lancer("_system_fd_session", ["2048", "8192", "o", "n"])
        self.assertEqual(self.lances(), [])
        self.sauver.assert_not_called()

        self.etats = [
            etat_session(self.tmp.name),
            etat_session(self.tmp.name, soft=2048, hard=8192),
        ]
        ordre = []
        self.sauver.side_effect = lambda nom, lignes: (
            ordre.append(("sauve", nom, list(lignes)))
            or "/srv/exemple/erplibre/private/diagnostic/r.txt"
        )
        self.todo.execute.exec_command_live.side_effect = lambda cmd, **k: (
            ordre.append(("lance", cmd)) or 0
        )
        self.lancer("_system_fd_session", ["2048", "8192", "o", "o", "n"])
        # sudo -v, puis la sauvegarde du retour, puis le plan.
        self.assertEqual(ordre[0], ("lance", "sudo -v"))
        self.assertEqual(
            ordre[1],
            (
                "sauve",
                "retour_limite_session",
                [f"sudo rm -f {sfd.DROPIN_SESSION}"],
            ),
        )
        self.assertEqual(ordre[2][0], "lance")
        self.assertIn(sfd.DROPIN_SESSION, ordre[2][1])
        self.assertIn("r.txt", self.texte())

    def test_after_success_reload_is_offered_then_effect_checked(self):
        self.etats = [
            etat_session(self.tmp.name),
            etat_session(self.tmp.name, soft=8192, hard=524288),
        ]
        self.lancer("_system_fd_session", ["8192", "524288", "o", "o"])
        self.assertEqual(self.lances()[-1], "systemctl --user daemon-reload")
        self.assertIn("en vigueur", self.texte())
        self.assertNotIn("pas encore en vigueur", self.texte())

    def test_not_yet_in_effect_says_restart_the_session(self):
        self.etats = [etat_session(self.tmp.name), etat_session(self.tmp.name)]
        self.lancer("_system_fd_session", ["8192", "524288", "o", "n"])
        self.assertNotIn("systemctl --user daemon-reload", self.lances())
        self.assertIn("pas encore en vigueur", self.texte())

    def test_nixos_shows_the_snippet_and_runs_nothing(self):
        self.etats = [etat_session(self.tmp.name, nix=True)]
        self.lancer("_system_fd_session", ["8192", "524288"])
        self.assertIn("systemd.user.extraConfig", self.texte())
        self.assertEqual(self.lances(), [])
        self.sauver.assert_not_called()

    def test_unknown_current_needs_second_yes(self):
        self.etats = [
            etat_session(self.tmp.name, lecture_ok=False, soft=None, hard=None)
        ]
        self.lancer("_system_fd_session", ["8192", "524288", "o", "n"])
        self.assertEqual(self.lances(), [])

    def test_no_user_manager_is_refused_before_any_question(self):
        self.etats = [
            etat_session(
                self.tmp.name,
                lecture_ok=False,
                soft=None,
                hard=None,
                manager_hard=None,
            )
        ]
        plan = self.patcher(sfd, "plan_session")
        self.lancer("_system_fd_session", [])
        plan.assert_not_called()
        self.assertIn("Aucun gestionnaire utilisateur", self.texte())
        self.assertEqual(self.lances(), [])
        self.sauver.assert_not_called()

    def test_bad_number_runs_nothing(self):
        plan = self.patcher(sfd, "plan_session")
        for reponses in (
            ["x"],
            ["-1"],
            [EOFError()],
            ["8192", "x"],
            ["8192", KeyboardInterrupt()],
        ):
            self.etats = [etat_session(self.tmp.name)]
            with self.subTest(reponses=reponses):
                self.lancer("_system_fd_session", reponses)
        plan.assert_not_called()
        self.assertEqual(self.lances(), [])


APPLIS = [
    {
        "id": "appli",
        "nom": "Appli",
        "dbus": False,
        "enveloppee": False,
        "source_changee": False,
    },
    {
        "id": "org.exemple.Console",
        "nom": "Console",
        "dbus": True,
        "enveloppee": True,
        "source_changee": False,
    },
    {
        "id": "zeta",
        "nom": "Zeta",
        "dbus": False,
        "enveloppee": False,
        "source_changee": False,
    },
]
COPIE = "/srv/exemple/home/.local/share/applications/appli.desktop"
SERVICE = "/srv/exemple/home/.local/share/dbus-1/services/org.exemple.Console.service"


class TestLaLimiteDuneApplication(Banc):
    def setUp(self):
        super().setUp()
        self.applications = self.patcher(
            sfd, "applications", return_value=[dict(a) for a in APPLIS]
        )
        self.plan = self.patcher(sfd, "plan_appli", side_effect=self.faux_plan)
        self.retrait = self.patcher(
            sfd,
            "plan_retrait_appli",
            return_value=sfd.resultat(
                details={"id": "org.exemple.Console", "path": SERVICE},
                plan=[["rm", "-f", SERVICE], sfd.RECHARGER_BUS],
                warnings=[{"code": "close-all-windows"}],
            ),
        )
        self.patcher(sfm.resource, "getrlimit", return_value=(1024, 524288))

    def faux_plan(self, app_id, soft, *a, **kw):
        if soft < 1024:
            return sfd.refus("below-floor", {"id": app_id, "soft": soft})
        return sfd.resultat(
            details={
                "id": app_id,
                "soft": soft,
                "path": COPIE,
                "revert": [["rm", "-f", COPIE]],
            },
            plan=[["install", "-D", "-m", "0644", "/tmp/t/a.desktop", COPIE]],
            files={},
            warnings=[{"code": "close-all-windows"}, {"code": "select-soft"}],
        )

    def test_a_wrapped_one_whose_source_changed_says_to_redo_it(self):
        self.lancer("_system_fd_appli", [""])
        self.assertNotIn("la source a changé", self.texte())
        self.vus.clear()
        self.applications.return_value[1]["source_changee"] = True
        self.lancer("_system_fd_appli", [""])
        ligne = next(x for x in self.vus if "[2] Console" in x)
        self.assertIn("la source a changé depuis", ligne)
        self.assertIn("refaire", ligne)

    def test_the_names_are_read_in_the_language_of_todo(self):
        for env, attendu in (
            ({"LANG": "fr_CA.UTF-8"}, "fr_CA"),
            ({"LC_ALL": "fr_BE.UTF-8@euro", "LANG": "C"}, "fr_BE"),
            ({"LANG": "de_DE.UTF-8"}, "fr"),
            ({}, "fr"),
        ):
            with self.subTest(env=env):
                with mock.patch.dict(os.environ, env, clear=True):
                    self.lancer("_system_fd_appli", [""])
                self.assertEqual(self.applications.call_args.kwargs["langue"], attendu)

    def test_the_list_is_numbered_and_marks_wrapped_ones(self):
        self.lancer("_system_fd_appli", [""])
        texte = self.texte()
        self.assertIn("[1] Appli (appli)", texte)
        ligne = next(x for x in self.vus if "[2] Console" in x)
        self.assertIn("org.exemple.Console", ligne)
        self.assertIn("ERPLibre", ligne)
        self.assertNotIn("ERPLibre", next(x for x in self.vus if "[1] " in x))
        self.plan.assert_not_called()

    def test_a_number_then_enter_takes_8192_and_runs_after_yes(self):
        self.lancer("_system_fd_appli", ["1", "", "o"])
        self.assertEqual(self.plan.call_args.args[:2], ("appli", 8192))
        self.assertEqual(self.plan.call_args.kwargs.get("hard"), 524288)
        self.assertEqual(
            self.lances(),
            [f"install -D -m 0644 /tmp/t/a.desktop {COPIE}"],
        )
        texte = self.texte()
        self.assertIn(f"rm -f {COPIE}", texte)
        self.assertIn("fenêtres", texte)

    def test_an_unlimited_hard_is_passed_as_none(self):
        sfm.resource.getrlimit.return_value = (
            1024,
            sfm.resource.RLIM_INFINITY,
        )
        self.lancer("_system_fd_appli", ["1", "4096", "n"])
        self.assertEqual(self.plan.call_args.args[:2], ("appli", 4096))
        self.assertIsNone(self.plan.call_args.kwargs.get("hard"))

    def test_no_runs_nothing(self):
        self.lancer("_system_fd_appli", ["1", "4096", "n"])
        self.assertEqual(self.lances(), [])

    def test_text_filters_by_name_or_id_ignoring_case(self):
        self.lancer("_system_fd_appli", ["ZET", ""])
        self.assertIn("[1] Zeta (zeta)", self.texte())
        self.vus.clear()
        self.lancer("_system_fd_appli", ["EXEMPLE", "1", "o"])
        self.retrait.assert_called_once_with("org.exemple.Console")
        self.assertEqual(
            self.lances(),
            [f"rm -f {SERVICE}", " ".join(sfd.RECHARGER_BUS)],
        )
        self.plan.assert_not_called()

    def test_a_filter_matching_nothing_says_so(self):
        self.lancer("_system_fd_appli", ["absente", ""])
        self.assertIn("Aucune application ne correspond : absente", self.texte())
        self.plan.assert_not_called()

    def test_a_refusal_is_explained(self):
        self.lancer("_system_fd_appli", ["1", "512"])
        self.assertIn("au moins 1024", self.texte())
        self.assertNotIn("4096", self.texte())
        self.assertEqual(self.lances(), [])

    def test_bad_input_runs_nothing(self):
        for reponses in (
            [""],
            [EOFError()],
            [KeyboardInterrupt()],
            ["0"],
            ["99"],
            ["absente", EOFError()],
            ["1", "x"],
            ["1", "-1"],
            ["1", EOFError()],
            ["1", KeyboardInterrupt()],
        ):
            with self.subTest(reponses=reponses):
                self.lancer("_system_fd_appli", reponses)
        self.plan.assert_not_called()
        self.retrait.assert_not_called()
        self.assertEqual(self.lances(), [])

    def test_no_application_asks_nothing(self):
        self.applications.return_value = []
        self.lancer("_system_fd_appli", [])
        self.assertIn("Aucune application", self.texte())


class TestLesTraductions(unittest.TestCase):
    def _cles(self):
        with open(sfm.__file__, encoding="utf-8") as fh:
            arbre = ast.parse(fh.read())
        return [
            n.args[0].value
            for n in ast.walk(arbre)
            if isinstance(n, ast.Call)
            and getattr(n.func, "id", None) == "t"
            and n.args
            and isinstance(n.args[0], ast.Constant)
        ]

    def test_every_message_is_translated(self):
        cles = (
            self._cles()
            + list(sfm.RAISONS_FD.values())
            + list(sfm.ALERTES_FD.values())
            + list(sfm.RAISONS_APPLI.values())
        )
        manquantes = sorted({c for c in cles if c not in todo_i18n.TRANSLATIONS})
        self.assertEqual(manquantes, [])

    def _codes_du_module(self):
        """Les raisons de refus("…") et resultat(False, "…"), et les codes
        {"code": "…"} que system_fd rend, lus dans sa source."""
        with open(sfd.__file__, encoding="utf-8") as fh:
            arbre = ast.parse(fh.read())
        raisons, alertes = set(), set()
        for n in ast.walk(arbre):
            if isinstance(n, ast.Call) and getattr(n.func, "id", None) in (
                "refus",
                "resultat",
            ):
                for a in n.args:
                    if isinstance(a, ast.Constant) and isinstance(a.value, str):
                        raisons.add(a.value)
            if isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values, strict=True):
                    if (
                        isinstance(k, ast.Constant)
                        and k.value == "code"
                        and isinstance(v, ast.Constant)
                    ):
                        alertes.add(v.value)
        return raisons, alertes

    def test_every_code_of_system_fd_has_a_sentence(self):
        raisons, alertes = self._codes_du_module()
        self.assertIn("below-margin", raisons)
        self.assertIn("lower-session", alertes)
        raisons.discard("nixos")
        self.assertEqual(sorted(raisons - set(sfm.RAISONS_FD)), [])
        self.assertEqual(sorted(alertes - set(sfm.ALERTES_FD)), [])
        self.assertIn("pid-changed", sfm.RAISONS_FD)
        self.assertNotIn("nixos", sfm.RAISONS_FD)

    def test_risky_codes_need_two_yes(self):
        self.assertEqual(
            sfm.DEUX_FOIS_FD,
            frozenset({"lower-hard", "lower-session", "unknown-current"}),
        )


if __name__ == "__main__":
    unittest.main()
