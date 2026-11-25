#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""QEMU/KVM : les listes qui changent l'état d'une VM, l'effacent, ou
rouvrent un suivi, sous les règles des choix.

Changer l'état et Effacer des VM lancent virsh après leurs confirmations :
une réponse vide, [0], Ctrl+D ou une faute n'en lancent aucun et ne posent
pas la confirmation ; `tout` y mène, et seules ses réponses oui agissent.
Chaque liste de réponses finit par une réponse acceptée ou « 0 » : une
réponse invalide repose la question.

Les VM, les suivis et les navigateurs sont inventés ; virsh n'est jamais
lancé, `execute` note chaque commande.
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scripted_pause import assert_paused, ctrl_d_at_the_pause  # noqa: E402

sys.argv = ["todo.py"]
from script.todo import qemu_install_monitor, todo_i18n  # noqa: E402
from script.todo.todo import TODO  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

VMS = ["forged_vm_a", "forged_vm_b"]
# Le texte de la pause qui rend la main au suivi, dans chaque langue.
BACK = {"en": "Back to the monitor", "fr": "Retour au suivi"}


class _Execute:
    """Note chaque commande, sans rien lancer ; un démarrage rend le
    couple (code, lignes) que son appelant attend."""

    def __init__(self):
        self.cmds = []

    def exec_command_live(self, cmd, **opts):
        self.cmds.append(cmd)
        return (0, []) if opts.get("return_status_and_output") else 0


class _Cas(unittest.TestCase):
    def setUp(self):
        # sudo_prefix lirait libvirt par virsh pour savoir si sudo est dû.
        self.enterContext(
            mock.patch("script.todo.qemu_manage.sudo_prefix", lambda: "")
        )
        self.todo = TODO.__new__(TODO)
        self.todo.execute = _Execute()
        self.todo._qemu_list_domains = lambda: list(VMS)
        self.todo._qemu_list_vms = lambda *a, **k: None
        self.todo._qemu_adjust_hardware = lambda names: self.fail(
            "matériel ouvert"
        )

    def play(self, method, *answers):
        """(ce que rend la méthode, ce qu'elle imprime) quand elle reçoit
        `answers` ; les invites d'`input` vont dans `self.asked`."""
        out = io.StringIO()
        with (
            mock.patch("builtins.input", side_effect=answers) as asked,
            mock.patch(
                "script.todo.qemu_manage.bypass_menage", return_value=0
            ),
            redirect_stdout(out),
        ):
            got = getattr(self.todo, method)()
        self.asked = [call.args[0] for call in asked.call_args_list]
        return got, out.getvalue()

    def virsh(self):
        return [cmd for cmd in self.todo.execute.cmds if "virsh" in cmd]


class TestChangerLEtat(_Cas):
    def test_nothing_starts_or_stops_without_a_choice_and_both_yes(self):
        for answers, refused in (
            ([""], []),
            (["0"], []),
            (["01", "forged_vm_z", "0"], ["01", "forged_vm_z"]),
            (["tout", "0"], []),
            (["tout", "4", "0"], ["4"]),
            (["tout", "2", "n"], []),
            (["tout", "2", "o", "n"], []),
        ):
            with self.subTest(answers=answers):
                self.todo.execute.cmds.clear()
                _, out = self.play("_qemu_change_state", *answers)
                self.assertEqual(self.virsh(), [])
                for answer in refused:
                    self.assertIn(f"{t('Invalid choice: ')}{answer}", out)
                # La confirmation nomme les deux VM avant son premier oui.
                if answers[-1] == "n":
                    summary = f"{t('shut down')} -> forged_vm_a, forged_vm_b"
                    question = t("Apply: %s?") % summary
                    self.assertTrue(any(question in p for p in self.asked))

    def test_a_name_or_all_picks_the_vms_to_stop(self):
        self.play("_qemu_change_state", "forged_vm_b", "2", "o", "o")
        self.assertEqual(len(self.virsh()), 1)
        self.assertTrue(self.virsh()[0].endswith("shutdown forged_vm_b"))
        self.todo.execute.cmds.clear()
        self.play("_qemu_change_state", "tout", "2", "o", "o")
        self.assertEqual(len(self.virsh()), 2)

    def test_ctrl_d_at_either_list_changes_nothing(self):
        # Ctrl+D aux VM ou à l'état cible revient sans rien lancer ni
        # demander de confirmation.
        for answers in ([EOFError], ["tout", EOFError]):
            with self.subTest(answers=answers):
                self.todo.execute.cmds.clear()
                self.play("_qemu_change_state", *answers)
                self.assertEqual(self.virsh(), [])
                self.assertEqual(len(self.asked), len(answers))

    def test_nothing_selected_answers_only_an_empty_answer(self):
        # [0] et Ctrl+D reviennent sans un mot.
        for answers, said in (
            ([""], True),
            (["0"], False),
            ([EOFError], False),
        ):
            with self.subTest(answers=answers):
                _, out = self.play("_qemu_change_state", *answers)
                self.assertEqual(t("Nothing selected.") in out, said)

    def test_starting_asks_for_the_hardware_then_both_confirmations(self):
        # [1] Ouvrir pose une question de plus, le matériel, avant les deux
        # confirmations ; seules leurs deux réponses oui démarrent la VM.
        adjusted = []
        self.todo._qemu_adjust_hardware = adjusted.append
        for answers, hardware, started in (
            (["1", "1", "n", "n"], [], []),
            (["1", "1", "n", "o", "n"], [], []),
            (["1", "1", "o", "n"], [["forged_vm_a"]], []),
            (["forged_vm_b", "1", "n", "o", "o"], [], ["forged_vm_b"]),
        ):
            with self.subTest(answers=answers):
                adjusted.clear()
                self.todo.execute.cmds.clear()
                self.play("_qemu_change_state", *answers)
                self.assertIn(
                    t("Adjust hardware before starting?"),
                    self.asked[2],
                )
                self.assertEqual(adjusted, hardware)
                self.assertEqual(
                    [cmd.rsplit(" ", 1)[1] for cmd in self.virsh()], started
                )
                for cmd in self.virsh():
                    self.assertIn(" start ", cmd)


class TestEffacerDesVm(_Cas):
    def test_nothing_is_deleted_without_a_choice_and_its_yes(self):
        for answers, refused in (
            ([""], []),
            (["0"], []),
            (["x", "1-3", "0"], ["x", "1-3"]),
            (["tout", "n", "n"], []),
        ):
            with self.subTest(answers=answers):
                self.todo.execute.cmds.clear()
                _, out = self.play("_qemu_delete_vm", *answers)
                self.assertEqual(self.virsh(), [])
                for answer in refused:
                    self.assertIn(f"{t('Invalid choice: ')}{answer}", out)
                if answers[0] == "tout":
                    self.assertIn(
                        f"{t('Will delete:')} forged_vm_a, forged_vm_b", out
                    )

    def test_only_the_chosen_vm_is_deleted(self):
        self.play("_qemu_delete_vm", "2", "n", "o")
        self.assertEqual(len(self.virsh()), 1)
        self.assertIn("undefine forged_vm_b", self.virsh()[0])
        self.assertNotIn("forged_vm_a", self.virsh()[0])

    def test_a_blank_zero_or_ctrl_d_deletes_nothing(self):
        # Aucun ne pose la question des disques ; une réponse vide dit
        # qu'aucune VM n'est choisie, [0] et Ctrl+D reviennent sans un mot.
        for answers, said in (
            ([""], True),
            (["0"], False),
            ([EOFError], False),
        ):
            with self.subTest(answers=answers):
                self.todo.execute.cmds.clear()
                _, out = self.play("_qemu_delete_vm", *answers)
                self.assertEqual(self.virsh(), [])
                self.assertEqual(len(self.asked), 1)
                self.assertEqual(t("Nothing selected.") in out, said)


class TestUneVmChoisieDansLaListe(_Cas):
    """Show IP, la console, Tester, Redimensionner et Récupérer des fichiers
    choisissent leur VM dans la liste de libvirt, par son numéro ou son
    nom, au lieu d'un nom ou d'un ID virsh tapé ; Show IP en prend
    plusieurs, ou toutes par `tout`. Une réponse vide sans défaut, [0] ou
    une faute n'atteignent aucune VM."""

    WRONG = (["0"], ["01", "forged_vm_z", "0"])

    def test_show_ip_reads_the_chosen_vms_only(self):
        for answers, vms in (
            (["2"], ["forged_vm_b"]),
            (["tout"], VMS),
            ([""], []),
            (["tous", "1-3", "0"], []),
            *((answers, []) for answers in self.WRONG),
        ):
            with self.subTest(answers=answers):
                self.todo.execute.cmds.clear()
                _, out = self.play("_qemu_show_ip", *answers)
                self.assertEqual(
                    [cmd.split()[-3] for cmd in self.virsh()], vms
                )
                refused = [a for a in answers[:-1] if a != "0"]
                self.assertEqual(
                    out.count(t("Invalid choice: ")), len(refused)
                )
                # Une réponse vide ne choisit rien, et le dit ; [0] revient
                # sans un mot.
                nothing = t("Nothing selected.") in out
                self.assertEqual(nothing, answers == [""])

    def test_one_vm_by_number_or_name_and_nothing_else(self):
        reached = []
        self.todo._qemu_main_disk = lambda name: reached.append(name)
        self.todo._qemu_vm_ip = lambda name, **k: reached.append(name)
        self.todo._qemu_recover_ensure_tools = lambda: True
        for method in (
            "_qemu_console",
            "_qemu_test_vm",
            "_qemu_resize_disk",
            "_qemu_recover_files",
        ):
            for answers, vm in (
                (["2"], "forged_vm_b"),
                (["forged_vm_a"], "forged_vm_a"),
                ([""], None),
                *((answers, None) for answers in self.WRONG),
            ):
                with self.subTest(method=method, answers=answers):
                    reached.clear()
                    self.todo.execute.cmds.clear()
                    self.play(method, *answers)
                    console = [c for c in self.virsh() if " console " in c]
                    touched = reached + [c.split()[-1] for c in console]
                    self.assertEqual(touched, [vm] if vm else [])

    def test_without_a_vm_nothing_is_asked(self):
        self.todo._qemu_list_domains = lambda: []
        self.todo._qemu_recover_ensure_tools = lambda: True
        self.todo._qemu_vm_ip = lambda name, **k: self.fail("IP lue")
        self.todo._qemu_main_disk = lambda name: self.fail("disque lu")
        for method in (
            "_qemu_show_ip",
            "_qemu_console",
            "_qemu_test_vm",
            "_qemu_resize_disk",
            "_qemu_recover_files",
        ):
            with self.subTest(method=method):
                _, out = self.play(method)
                self.assertEqual((self.asked, self.virsh()), ([], []))
                self.assertIn(t("No VM found."), out)


class TestLaListeDesVm(_Cas):
    def test_the_list_offers_two_ways_and_back(self):
        vus = []
        self.todo._qemu_list_vms_advanced = lambda: vus.append("advanced")
        self.todo._qemu_change_state = lambda: vus.append("state")
        del self.todo._qemu_list_vms
        self.todo._qemu_list_domains = lambda: list(VMS)
        for answers, expected in (
            ([""], []),
            (["0"], []),
            ([EOFError], []),
            (["3", "1"], ["advanced"]),
            (["2"], ["state"]),
        ):
            with self.subTest(answers=answers):
                vus.clear()
                out = io.StringIO()
                with (
                    mock.patch("builtins.input", side_effect=answers),
                    redirect_stdout(out),
                ):
                    self.todo._qemu_list_vms(ask_advanced=True)
                self.assertEqual(vus, expected)
                # Un numéro hors de la liste est nommé, et la question
                # revient.
                self.assertEqual(
                    f"{t('Invalid choice: ')}3" in out.getvalue(),
                    "3" in answers,
                )


RUNS = [
    {"label": "forged run 2", "vms": [{"name": "a"}], "manifest": "m2"},
    {"label": "forged run 1", "vms": [{"name": "b"}], "manifest": "m1"},
]


class TestLesSuivis(_Cas):
    def setUp(self):
        super().setUp()
        self.opened = []
        self.todo._qemu_open_monitor = self.opened.append

    def test_a_past_run_reopens_by_number_the_last_by_default(self):
        for answers, expected in (
            ([""], ["m2"]),
            (["2"], ["m1"]),
            (["3", "0"], []),
        ):
            with self.subTest(answers=answers):
                self.opened.clear()
                with mock.patch(
                    "script.todo.qemu_install_monitor.list_install_runs",
                    return_value=RUNS,
                ):
                    _, out = self.play("_qemu_reopen_monitor", *answers)
                self.assertEqual(self.opened, expected)
        self.assertIn(f"{t('Invalid choice: ')}3", out)

    def test_a_running_install_reopens_deploys_or_goes_back(self):
        run = dict(RUNS[0], active=1, total=1, idle=None)
        for answers, expected, opened in (
            ([""], True, ["m2"]),
            (["2"], False, []),
            (["0"], True, []),
            (["x", "2"], False, []),
        ):
            with self.subTest(answers=answers):
                self.opened.clear()
                with mock.patch(
                    "script.todo.qemu_install_monitor.active_run",
                    return_value=run,
                ):
                    got, _ = self.play("_qemu_active_install", *answers)
                self.assertEqual((got, self.opened), (expected, opened))


class TestLeNavigateur(_Cas):
    def test_an_installed_browser_by_number_or_name_or_i_to_install(self):
        self.enterContext(
            mock.patch.object(
                qemu_install_monitor,
                "install_cli_browser",
                lambda **_options: "forged_installed",
            )
        )
        for answers, expected in (
            ([""], "w3m"),
            (["lynx"], "lynx"),
            (["I"], "forged_installed"),
            (["9", "0"], None),
        ):
            with (
                self.subTest(answers=answers),
                mock.patch.object(
                    qemu_install_monitor.shutil,
                    "which",
                    lambda b: b in ("w3m", "lynx") and f"/bin/{b}",
                ),
            ):
                got, _ = self.play("_qemu_choose_cli_browser", *answers)
            self.assertEqual(got, expected)

    def test_the_browser_to_install_is_asked_before_any_command(self):
        # Le menu QEMU installe par la même fonction que le dashboard, sans
        # sa pause.
        asked = []
        for answers, expected in (
            ([""], ["w3m"]),
            (["2"], ["lynx"]),
            (["links"], ["links"]),
            (["x", "0"], []),
        ):
            with (
                self.subTest(answers=answers),
                mock.patch.object(
                    qemu_install_monitor,
                    "browser_install_command",
                    asked.append,
                ),
                mock.patch("builtins.input", side_effect=answers),
                redirect_stdout(io.StringIO()),
            ):
                asked.clear()
                got = qemu_install_monitor.install_cli_browser()
            self.assertEqual((got, asked), (None, expected))


class TestLeNavigateurDuSuivi(unittest.TestCase):
    """Le dashboard du suivi d'installation, la TUI suspendue, choisit son
    navigateur sous les mêmes règles que le menu QEMU, dans la langue de
    TODO ; le navigateur à installer se choisit avant toute commande."""

    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        vm = {"name": "forged_vm_a", "ip": "192.0.2.30", "log": str(tmp / "a")}
        manifest = tmp / "session.json"
        manifest.write_text(json.dumps({"started": 0, "vms": [vm]}))
        self.app = qemu_install_monitor.run_monitor(
            str(manifest), run_app=False
        )
        self.app.suspend = contextlib.nullcontext
        self.notes = []
        self.app.notify = lambda message, **_how: self.notes.append(message)
        self.asked = []
        self.enterContext(
            mock.patch.object(
                qemu_install_monitor.shutil,
                "which",
                lambda b: b in ("w3m", "lynx") and f"/bin/{b}",
            )
        )
        self.enterContext(
            mock.patch.object(
                qemu_install_monitor,
                "browser_install_command",
                self.asked.append,
            )
        )

    def play(self, *answers):
        """(ce que rend le choix, ce qu'il imprime) quand `input` reçoit
        `answers`."""
        out = io.StringIO()
        with (
            mock.patch("builtins.input", side_effect=answers),
            redirect_stdout(out),
        ):
            got = self.app._choose_browser()
        return got, out.getvalue()

    def test_an_installed_browser_by_number_or_name_or_i_to_install(self):
        # Une faute redemande au lieu de prendre le premier en silence ; [i]
        # mène au choix du navigateur à installer, dont [0] ne lance rien.
        # Sans gestionnaire de paquets connu, Entrée revient.
        for answers, expected, asked, refused in (
            ([""], "w3m", [], 0),
            (["lynx"], "lynx", [], 0),
            (["9", "0"], None, [], 1),
            (["I", "0"], None, [], 0),
            (["i", "x", "links", ""], None, ["links"], 1),
        ):
            with self.subTest(answers=answers):
                self.asked.clear()
                got, shown = self.play(*answers)
                self.assertEqual((got, self.asked), (expected, asked))
                self.assertEqual(shown.count(t("Invalid choice: ")), refused)
        self.assertEqual(self.notes, [])

    def test_without_any_browser_the_list_to_install_then_a_notice(self):
        # Aucun navigateur installé : la liste à installer vient d'emblée ;
        # [0] n'installe rien, et une notification dit qu'il n'y en a pas.
        with mock.patch.object(
            qemu_install_monitor.shutil, "which", lambda b: None
        ):
            got, shown = self.play("0")
        self.assertIsNone(got)
        self.assertIn(t("Which browser to install?"), shown)
        self.assertEqual(self.notes, [t("No CLI browser available.")])

    def test_the_lists_speak_the_language_of_todo(self):
        self.addCleanup(todo_i18n.use_lang, todo_i18n.get_lang())
        todo_i18n.use_lang("en")
        _, shown = self.play("i", "0")
        self.assertIn(
            "Which browser to view the page?\n[1] w3m (default)", shown
        )
        self.assertIn("[i] Install another browser\n", shown)
        self.assertIn("[1] w3m — light, renders some HTML (default)\n", shown)

    def test_ctrl_d_at_the_pauses_of_an_install_returns(self):
        # Sans gestionnaire de paquets connu, puis après les étapes, la
        # pause est celle du port, dans la langue de TODO : Ctrl+D y
        # revient au suivi au lieu de lever.
        from script.todo import todo_install

        for steps, rc, texts in (
            ([], None, BACK),
            (
                ["forged step"],
                3,
                {
                    "en": "Installation finished (code 3).",
                    "fr": "Installation terminée (code 3).",
                },
            ),
        ):
            for lang, text in texts.items():
                with (
                    self.subTest(lang=lang, rc=rc),
                    ctrl_d_at_the_pause(lang, "") as port,
                    mock.patch.object(
                        qemu_install_monitor,
                        "browser_install_command",
                        lambda _b, steps=steps: steps,
                    ),
                    mock.patch.object(
                        todo_install,
                        "ask_and_install",
                        lambda *_a, rc=rc, **_k: rc,
                    ),
                    redirect_stdout(io.StringIO()),
                ):
                    got = qemu_install_monitor.install_cli_browser(pause=True)
                    assert_paused(self, port, lang, text)
                    self.assertEqual(got, rc and "w3m")

    def test_ctrl_d_at_the_pause_after_the_page_returns(self):
        # Le code du navigateur refermé et le diagnostic parlent la langue
        # de TODO ; Ctrl+D à la pause revient au suivi.
        self.app._choose_browser = lambda: "forged_browser"
        for lang, said in (
            ("en", "[forged_browser] finished (code 256)."),
            ("fr", "[forged_browser] terminé (code 256)."),
        ):
            out = io.StringIO()
            with (
                self.subTest(lang=lang),
                ctrl_d_at_the_pause(lang) as port,
                mock.patch.object(
                    qemu_install_monitor.os, "system", lambda _c: 256
                ),
                redirect_stdout(out),
            ):
                self.app.action_web()
                assert_paused(self, port, lang, BACK[lang])
            self.assertIn(said, out.getvalue())
            self.assertEqual(
                lang == "fr", "Odoo n'est pas démarré" in out.getvalue()
            )

    def test_the_console_hints_speak_the_language_of_todo(self):
        # Avant la console série, les deux indications parlent la langue de
        # TODO ; la commande ne va qu'au double d'os.system, sans sudo.
        ran = []
        self.addCleanup(todo_i18n.use_lang, todo_i18n.get_lang())
        for lang, said in (
            (
                "en",
                "Blank screen? Press Enter: the console only shows the output"
                " that follows the attachment.\n"
                "   Ctrl+] then Enter to return to the monitor.\n",
            ),
            (
                "fr",
                "Écran vide ? Appuyez sur Entrée : la console ne montre que"
                " la sortie qui suit l'attachement.\n"
                "   Ctrl+] puis Entrée pour revenir au suivi.\n",
            ),
        ):
            out = io.StringIO()
            todo_i18n.use_lang(lang)
            with (
                self.subTest(lang=lang),
                mock.patch.object(qemu_install_monitor, "sudo_prefix", str),
                mock.patch.object(
                    qemu_install_monitor.os, "system", ran.append
                ),
                redirect_stdout(out),
            ):
                self.app.action_console()
            self.assertIn(said, out.getvalue())
        self.assertEqual(len(ran), 2)
        self.assertIn("console forged_vm_a || true", ran[0])


if __name__ == "__main__":
    unittest.main()
