#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Récupérer des fichiers dans le disque d'une VM, sans la démarrer.

Une VM qui ne démarre plus garde ses fichiers, et libguestfs sait monter son
qcow2 sans elle. Le risque n'est pas la lecture : c'est d'ouvrir en ÉCRITURE
le disque d'une machine allumée, ce qui corrompt son système de fichiers.

Ce que ces tests gardent :

- « --ro » sur CHAQUE commande, sans exception : c'est lui qui rend l'opération
  sûre sur une VM en marche ;
- le nom du paquet suit la distribution — celui de Debian n'existe nulle part
  ailleurs ;
- les chemins saisis par l'utilisateur sont échappés avant d'atteindre le
  shell ;
- Ctrl+D à un chemin tapé revient sans rien extraire, même à « Entrée pour
  extraire ».
"""

import re
import shlex
import sys
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import qemu_recover as qr  # noqa: E402
from script.todo import ui  # noqa: E402
from script.todo.todo import TODO  # noqa: E402
from script.todo.ui.port import ScriptedPort  # noqa: E402

DISQUE = "/var/lib/libvirt/images/vm-a.qcow2"


class LesOutils(unittest.TestCase):
    def test_each_package_manager_gets_its_own_name(self):
        """« libguestfs-tools » est le nom Debian : il n'existe ni sur Arch,
        ni sur Fedora, ni sur openSUSE."""
        attendu = {
            "apt-get": "libguestfs-tools",
            "dnf": "guestfs-tools",
            "pacman": "libguestfs",
            "zypper": "guestfs-tools",
        }
        for binaire, paquet in attendu.items():
            with self.subTest(binaire=binaire):
                with mock.patch.object(
                    qr.shutil,
                    "which",
                    side_effect=lambda b, cible=binaire: (
                        "/usr/bin/x" if b == cible else None
                    ),
                ):
                    cmd, nom = qr.guestfs_install_cmd()
                self.assertEqual(paquet, nom)
                self.assertIn(paquet, cmd)

    def test_an_unknown_host_proposes_nothing(self):
        """Proposer une commande qui échouera vaut moins que de dire qu'on ne
        sait pas — sur macOS, libguestfs ne tourne pas."""
        with mock.patch.object(qr.shutil, "which", return_value=None):
            self.assertEqual((None, None), qr.guestfs_install_cmd())


class LaLectureEstToujoursSeule(unittest.TestCase):
    def setUp(self):
        self.todo = TODO.__new__(TODO)

    def test_every_command_carries_read_only(self):
        """Sans « --ro », ouvrir le disque d'une VM allumée corrompt son
        système de fichiers. Aucune commande n'a de raison de s'en passer."""
        cmds = [
            self.todo._qemu_guestfish_cmd(DISQUE),
            self.todo._qemu_guestfish_cmd(DISQUE, "run", "list-filesystems"),
            self.todo._qemu_guestfish_cmd(
                DISQUE, "run", "mount /dev/sda3 /", "ls /home"
            ),
        ]
        for cmd in cmds:
            with self.subTest(cmd=cmd):
                self.assertIn("--ro", cmd)
                self.assertIn(shlex.quote(DISQUE), cmd)

    def test_the_commands_are_chained_the_guestfish_way(self):
        cmd = self.todo._qemu_guestfish_cmd(
            DISQUE, "run", "mount /dev/sda3 /", "ls /home"
        )
        self.assertIn("run : mount /dev/sda3 / : ls /home", cmd)

    def test_a_hostile_path_cannot_escape_the_shell(self):
        """Le chemin vient de l'utilisateur : sans échappement, « ; » ouvre
        une seconde commande."""
        cmd = self.todo._qemu_guestfish_cmd("/tmp/x.qcow2; rm -rf /", "run")
        # Le chemin entier tient dans UNE apostrophe : le « ; » y est du
        # texte, pas un séparateur de commande.
        self.assertIn("'/tmp/x.qcow2; rm -rf /'", cmd)
        self.assertNotIn(
            "qcow2; rm", cmd.replace("'/tmp/x.qcow2; rm -rf /'", "")
        )


class LaVmAllumee(unittest.TestCase):
    def setUp(self):
        self.todo = TODO.__new__(TODO)

    def test_a_stopped_vm_goes_straight_through(self):
        self.todo._qemu_domstate = lambda n: "shut off"
        self.assertTrue(self.todo._qemu_recover_ready("vm-a"))

    def test_a_running_vm_offers_two_ways_and_back(self):
        self.todo._qemu_domstate = lambda n: "running"
        vus = {}

        def faux_pick(titre, valeurs, defaut, labels=None):
            vus["valeurs"] = valeurs
            vus["defaut"] = defaut
            return "read"

        self.todo._qemu_pick = faux_pick
        with mock.patch("builtins.print"):
            self.assertTrue(self.todo._qemu_recover_ready("vm-a"))
        self.assertEqual(["read", "shutdown"], vus["valeurs"])
        # Aucune valeur courante : une réponse vide renonce, comme [0], au
        # lieu de lancer l'arrêt sans qu'on l'ait choisi.
        self.assertIsNone(vus["defaut"])

    def test_going_back_stops_everything(self):
        # Une réponse vide ou [0] Retour renonce à la lecture : rien n'est lu
        # ni arrêté, et une réponse illisible repose la question.
        self.todo._qemu_domstate = lambda n: "running"
        self.todo._qemu_shutdown_wait = lambda n: self.fail("VM arrêtée")
        for reponses in ([""], ["0"], ["3", "0"]):
            with (
                self.subTest(reponses=reponses),
                mock.patch("builtins.input", side_effect=reponses),
                mock.patch("builtins.print"),
            ):
                self.assertFalse(self.todo._qemu_recover_ready("vm-a"))

    def test_choosing_shutdown_waits_for_it(self):
        self.todo._qemu_domstate = lambda n: "running"
        self.todo._qemu_pick = lambda *a, **k: "shutdown"
        appels = []
        self.todo._qemu_shutdown_wait = lambda n: appels.append(n) or True
        with mock.patch("builtins.print"):
            self.assertTrue(self.todo._qemu_recover_ready("vm-a"))
        self.assertEqual(["vm-a"], appels)


class LExtraction(unittest.TestCase):
    def setUp(self):
        self.todo = TODO.__new__(TODO)
        self.lances = []
        self.todo.execute = mock.MagicMock()
        self.todo.execute.exec_command_live.side_effect = lambda cmd, **k: (
            self.lances.append(cmd) or 0
        )

    def test_copy_out_names_both_ends(self):
        with (
            mock.patch.object(qr.os, "makedirs"),
            mock.patch("builtins.print"),
        ):
            ok = self.todo._qemu_recover_copy_out(
                DISQUE, "/dev/sda3", "/home/erplibre", "/tmp/vm-a-backup"
            )
        self.assertTrue(ok)
        cmd = self.lances[0]
        self.assertIn("copy-out /home/erplibre /tmp/vm-a-backup", cmd)
        self.assertIn("mount /dev/sda3 /", cmd)
        self.assertIn("--ro", cmd)

    def test_an_uncreatable_destination_stops_before_running(self):
        """guestfish s'arrêterait sur une erreur qui ne dit pas laquelle des
        deux extrémités manque."""
        with (
            mock.patch.object(
                qr.os, "makedirs", side_effect=OSError("lecture seule")
            ),
            mock.patch("builtins.print"),
        ):
            ok = self.todo._qemu_recover_copy_out(
                DISQUE, "/dev/sda3", "/home", "/interdit"
            )
        self.assertFalse(ok)
        self.assertEqual([], self.lances)


class LesValeursTapees(unittest.TestCase):
    """Le répertoire à lister, l'autre répertoire, le chemin à extraire et
    la destination sont des questions texte du port ; Ctrl+D à chacune
    revient sans rien extraire."""

    VM = "forged-value-vm"

    def setUp(self):
        self.todo = TODO.__new__(TODO)
        self.todo._qemu_recover_ensure_tools = lambda: True
        self.todo._qemu_list_vms = lambda *a, **k: None
        self.todo._qemu_pick_vm = lambda: self.VM
        self.todo._qemu_main_disk = lambda name: DISQUE
        self.todo._qemu_recover_ready = lambda name: True
        self.todo._qemu_recover_pick_filesystem = lambda disk: "/dev/sda3"
        self.vus = []
        self.todo._qemu_recover_browse = lambda disk, part, chemin: (
            self.vus.append(chemin)
        )
        self.extraits = []
        self.todo._qemu_recover_copy_out = lambda *a: self.extraits.append(a)

    def _scripted(self, *answers):
        """Le port scripté qui a répondu « non » aux diagnostics, puis
        `answers` ; `input` n'est pas lu."""
        with (
            ui.bind(ScriptedPort(["n", *answers])) as port,
            mock.patch("builtins.input", side_effect=EOFError),
            mock.patch("builtins.print"),
        ):
            self.assertIsNone(self.todo._qemu_recover_files())
        return port

    def test_ctrl_d_at_a_path_extracts_nothing(self):
        for answers, vus in (
            ([EOFError()], []),
            (["", EOFError()], ["/"]),
            (
                ["", "/forged-value-dir", EOFError()],
                ["/", "/forged-value-dir"],
            ),
            (["", "", EOFError()], ["/"]),
            (["", "", "", EOFError()], ["/"]),
        ):
            with self.subTest(answers=answers):
                self.vus.clear()
                port = self._scripted(*answers)
                self.assertEqual(port.answers, [])
                kinds = [e.get("kind") for e in port.events]
                self.assertEqual(kinds, ["confirm"] + ["text"] * len(answers))
                self.assertEqual(self.vus, vus)
                self.assertEqual(self.extraits, [])

    def test_blank_values_take_the_defaults_they_announce(self):
        self._scripted("", "/forged-value-dir", "", "", "")
        self.assertEqual(self.vus, ["/", "/forged-value-dir"])
        self.assertEqual(
            self.extraits,
            [
                (
                    DISQUE,
                    "/dev/sda3",
                    "/forged-value-dir",
                    f"/tmp/{self.VM}-backup",
                )
            ],
        )


class LesDiagnostics(unittest.TestCase):
    def setUp(self):
        self.todo = TODO.__new__(TODO)
        self.lances = []
        self.todo.execute = mock.MagicMock()
        self.todo.execute.exec_command_live.side_effect = lambda cmd, **k: (
            self.lances.append(cmd) or 0
        )

    def test_the_four_probes_answer_four_questions(self):
        with mock.patch("builtins.print"):
            self.todo._qemu_recover_diagnostics(DISQUE)
        joint = " ".join(self.lances)
        for attendu in (
            "virt-filesystems",
            "virt-df",
            "inspect-os",
            "libguestfs-test-tool",
        ):
            self.assertIn(attendu, joint)

    def test_no_diagnostic_writes_to_the_disk(self):
        with mock.patch("builtins.print"):
            self.todo._qemu_recover_diagnostics(DISQUE)
        for cmd in self.lances:
            if "guestfish" in cmd:
                self.assertIn("--ro", cmd)


class LeMenu(unittest.TestCase):
    def test_the_entry_is_wired_in_the_manage_section(self):
        from script.todo.menus import deploy as menus_deploy
        from script.todo.ui.registry import Entry

        self.assertIn(
            (
                "Recover files from a VM disk (libguestfs)",
                "_qemu_recover_files",
            ),
            [
                (entry.key, entry.action)
                for entry in menus_deploy.QEMU.entries
                if isinstance(entry, Entry)
            ],
        )

    def test_the_config_entry_still_reaches_its_command(self):
        """L'entrée du catalogue vient de todo.json : son numéro suit les
        entrées déclarées, et se lit sur le menu rendu plutôt qu'écrit ici
        en dur. Une entrée ajoutée le décale ; le numéro affiché doit
        toujours lancer la commande de la configuration."""
        from unittest import mock as m

        from script.todo import todo_i18n

        # use_lang et non set_lang : set_lang persiste la langue dans
        # env_var.sh, suivi par git et lu par les autres tests de la suite
        # parallèle.
        saved = todo_i18n._current_lang
        self.addCleanup(setattr, todo_i18n, "_current_lang", saved)
        todo_i18n.use_lang("fr")
        todo = TODO()
        todo._menu_header = lambda state=None: "x"
        lancees = []
        todo.execute_from_configuration = lambda instance: lancees.append(
            instance
        )
        # Le numéro se DÉDUIT du menu : l'entrée de config est la dernière
        # des entrées numérotées. L'écrire en dur ferait passer le test au
        # premier réarrangement de sections, sans rien prouver.
        with (
            m.patch("click.prompt", side_effect=["0"]) as prompt,
            m.patch.object(todo, "_qemu_ensure_tools", return_value=True),
            m.patch("builtins.print"),
        ):
            todo.prompt_execute_qemu()
            aide = prompt.call_args[0][0]
        numeros = re.findall(r"^\[(\d+)\]", aide, re.M)
        dernier = max(int(n) for n in numeros)
        with (
            m.patch("click.prompt", side_effect=[str(dernier), "0"]),
            m.patch.object(todo, "_qemu_ensure_tools", return_value=True),
            m.patch("builtins.print"),
        ):
            todo.prompt_execute_qemu()
        self.assertEqual(1, len(lancees), lancees)
        self.assertIn("dry-run", lancees[0].get("bash_command", ""))


if __name__ == "__main__":
    unittest.main()
