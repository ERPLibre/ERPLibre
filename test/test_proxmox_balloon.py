#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le ballon virtio d'une VM Proxmox VE : sa RAM min à la création.

Sous Proxmox, l'option `memory` est le maximum et `balloon` le minimum que
l'auto-ballooning du nœud (pvestatd) peut reprendre ; `balloon: 0` retire le
périphérique ballon ; sans l'option, la cible vaut la RAM et rien ne bouge.
Ces tests gardent :

- `qm create` ne reçoit « --balloon » que si un minimum est choisi, et 0
  passe explicitement : il retire le périphérique ;
- le minimum ne dépasse la RAM d'aucune VM, que Proxmox refuserait ;
- le champ du formulaire, l'invite en console et la spec portent la même
  valeur jusqu'à `qm create`.

Aucun nœud n'est joint : nœud, VMID et hôte sont inventés.
"""

import asyncio
import builtins
import contextlib
import io
import os
import sys
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.proxmox import proxmox_deploy as pve  # noqa: E402
from script.todo import deploy_form_history  # noqa: E402
from script.todo import proxmox_deploy_form as pform  # noqa: E402
from script.todo.deploy_form_lib import balloon_min  # noqa: E402
from script.todo.todo import TODO  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from proxmox_form_context import (  # noqa: E402,F401
    contexte,
    setUpModule,
    tearDownModule,
)

try:
    import textual  # noqa: F401

    TEXTUAL = True
except Exception:  # pragma: no cover - dépend de l'environnement
    TEXTUAL = False

NOEUD = "pve-essai"
VMID = 101
HOTE = {"target": "essai@pve-essai.invalid"}


def spec_creation(**extra):
    """La spec minimale de create_cmds, valeurs inventées."""
    base = {
        "name": "vm-essai",
        "memory": 8192,
        "vcpus": 2,
        "disk": "12G",
        "storage": "local",
        "bridge": "vmbr0",
        "image": "debian-13-generic-amd64.qcow2",
        "ipconfig": "ip=dhcp",
    }
    base.update(extra)
    return base


def saisir(reponses):
    """Remplace input() par une file de réponses ; capture la sortie."""
    file = list(reponses)
    sortie = io.StringIO()
    pile = contextlib.ExitStack()
    pile.enter_context(
        mock.patch.object(builtins, "input", lambda *_a: file.pop(0))
    )
    pile.enter_context(contextlib.redirect_stdout(sortie))
    return pile, sortie, file


class LaCreationPorteLeMin(unittest.TestCase):
    def test_without_balloon_the_command_is_unchanged(self):
        cmds = pve.create_cmds(VMID, spec_creation())
        self.assertNotIn("--balloon", "\n".join(cmds))
        self.assertEqual(
            cmds, pve.create_cmds(VMID, spec_creation(balloon=None))
        )

    def test_a_min_follows_the_memory(self):
        cmds = pve.create_cmds(VMID, spec_creation(balloon=2048))
        self.assertIn("--memory 8192 --balloon 2048 --cores", cmds[0])

    def test_zero_is_passed_to_drop_the_device(self):
        cmds = pve.create_cmds(VMID, spec_creation(balloon=0))
        self.assertIn("--balloon 0 ", cmds[0])


class LeChampMin(unittest.TestCase):
    def test_empty_means_no_flag(self):
        self.assertEqual((None, ""), balloon_min("", []))
        self.assertEqual((None, ""), balloon_min("   ", []))

    def test_zero_means_no_device(self):
        self.assertEqual((0, ""), balloon_min(" 0 ", []))

    def test_a_size_is_read_in_mib(self):
        self.assertEqual((2048, ""), balloon_min("2G", []))

    def test_garbage_is_refused(self):
        self.assertEqual(
            (None, t("RAM min (balloon): unreadable value")),
            balloon_min("abc", []),
        )

    def test_above_the_lowest_ram_is_refused(self):
        vms = [{"ram": 4096}, {"ram": 2048}]
        mib, erreur = balloon_min("3G", vms)
        self.assertIsNone(mib)
        self.assertIn(t("RAM min (balloon) is above the RAM of a VM"), erreur)
        self.assertIn("(3072 > 2048 Mo)", erreur)

    def test_equal_to_the_ram_is_allowed(self):
        vms = [{"ram": 4096}, {"ram": 2048}]
        self.assertEqual((2048, ""), balloon_min("2048", vms))


class LaSpecProxmox(unittest.TestCase):
    def _form(self, **extra):
        form = {
            "host": HOTE,
            "storage": "local",
            "bridge": "vmbr0",
            "res_label": "x1",
            "ssh_key": "",
            "start": True,
            "add_ssh_config": False,
            "install": None,
            "monitor": False,
            "parallelism": 1,
        }
        form.update(extra)
        return form

    def test_the_spec_carries_the_min_as_is(self):
        self.assertIsNone(pform.build_spec([], [], self._form())["balloon"])
        self.assertEqual(
            0, pform.build_spec([], [], self._form(balloon=0))["balloon"]
        )
        self.assertEqual(
            2048,
            pform.build_spec([], [], self._form(balloon=2048))["balloon"],
        )

    def test_the_history_names_the_field(self):
        self.assertEqual(
            "RAM min (balloon)",
            deploy_form_history.FIELD_NAMES["f_balloon_min"],
        )


class LesInvitesProxmox(unittest.TestCase):
    def _demander(self, reponses, rams=(4096,)):
        todo = TODO.__new__(TODO)
        pile, sortie, _file = saisir(reponses)
        with pile:
            rendu = todo._pve_ask_balloon(list(rams))
        return rendu, sortie.getvalue()

    def test_a_refused_value_is_asked_again(self):
        rendu, texte = self._demander(["9G", "2G"])
        self.assertEqual(2048, rendu)
        self.assertEqual(
            1, texte.count(t("RAM min (balloon) is above the RAM of a VM"))
        )

    def test_empty_keeps_the_proxmox_default(self):
        rendu, _texte = self._demander([""])
        self.assertIsNone(rendu)

    def test_zero_says_there_is_no_device(self):
        rendu, texte = self._demander(["0"])
        self.assertEqual(0, rendu)
        self.assertIn(t("0: the VM gets no balloon device"), texte)


class LaVoieConsole(unittest.TestCase):
    """Le min demandé par les invites atteint « qm create » et le recap."""

    def test_the_prompted_min_reaches_qm_create(self):
        todo = TODO.__new__(TODO)
        todo._pve_host = lambda ask=True: HOTE
        todo._qemu_prompt_distro = lambda: "debian"
        todo._qemu_prompt_version = lambda distro: "13"
        todo._qemu_ask_ram = lambda *a: 4096
        todo._qemu_ask_cpu = lambda *a: 2
        todo._pve_show = lambda *a, **k: (0, "")
        todo._pve_vms = lambda: []
        todo._qemu_default_ssh_key = lambda: ""
        todo._qemu_vm_password_hash = lambda spec: ""
        todo._pve_user_data = lambda *a, **k: ""
        # Nom, RAM min, disque : dans l'ordre des questions.
        pile, sortie, reste = saisir(["vm-essai", "2G", ""])
        with pile:
            pile.enter_context(
                mock.patch.object(pve, "pick_storage", return_value="local")
            )
            pile.enter_context(
                mock.patch.object(pve, "pick_bridge", return_value="vmbr0")
            )
            todo._pve_deploy_prompts(dry_run=True)
        self.assertEqual([], reste)
        self.assertIn(
            "--memory 4096 --balloon 2048 --cores", sortie.getvalue()
        )

    def _recap(self, ballon):
        todo = TODO.__new__(TODO)
        todo._pve_label = lambda host: "pve"
        todo._qemu_login_line = lambda spec: ""
        spec = {
            "storage": "local",
            "bridge": "vmbr0",
            "res_label": "x1",
            "balloon": ballon,
            "vms": [
                {
                    "name": "vm-essai",
                    "vmid": VMID,
                    "vcpus": 2,
                    "ram": 4096,
                    "disk": "32G",
                }
            ],
        }
        pile, sortie, _reste = saisir(["n"])
        with pile:
            todo._pve_confirm_spec(HOTE, spec)
        return next(
            ligne
            for ligne in sortie.getvalue().splitlines()
            if "vm-essai" in ligne
        )

    def test_the_recap_names_the_min(self):
        self.assertIn("4096 Mo  32G", self._recap(None))
        self.assertIn(f"4096 Mo ({t('no balloon')})  32G", self._recap(0))
        self.assertIn(
            f"4096 Mo ({t('RAM min')} 2048 Mo)  32G", self._recap(2048)
        )


class LaCommandeDeLaVm(unittest.TestCase):
    """_pve_vm_commands transmet la RAM min jusqu'à « qm create »."""

    def test_the_min_reaches_qm_create(self):
        todo = TODO.__new__(TODO)
        todo._pve_disk_with_margin = lambda vm, spec: "32G"
        todo._qemu_vm_password_hash = lambda spec: ""
        todo._pve_usb_hostdev = lambda valeur: []
        todo._pve_spec_usb_hostdev = lambda spec, vm: []
        todo._qemu_default_ssh_key = lambda: ""
        vm = {
            "name": "vm-essai",
            "distro": "debian",
            "version": "13",
            "arch": "amd64",
            "ram": 4096,
            "vcpus": 2,
            "vmid": VMID,
        }
        spec = {"storage": "local", "bridge": "vmbr0", "balloon": 1024}
        cmds = todo._pve_vm_commands(todo._qemu_import_module(), vm, spec)
        self.assertIn("--memory 4096 --balloon 1024", "\n".join(cmds))


@unittest.skipUnless(TEXTUAL, "Textual absent")
class LeChampDuFormulaireProxmox(unittest.TestCase):
    def _monter(self, valeur, ctx=None, rangs=(0,)):
        from textual.widgets import Input, SelectionList

        vu = {}

        async def scenario():
            app = pform.run_proxmox_form(ctx or contexte(), run_app=False)
            async with app.run_test(size=(200, 50)) as pilote:
                await pilote.pause()
                liste = app.query_one(SelectionList)
                for rang in rangs:
                    liste.select(liste.get_option_at_index(rang).value)
                await pilote.pause()
                app.query_one("#f_balloon_min", Input).value = valeur
                await pilote.pause()
                vu["form"] = app._form_values()
                notes = []
                app.notify = lambda msg, **kw: notes.append(msg)
                app.result = None
                app.action_deploy()
                vu["notes"] = notes
                vu["result"] = app.result

        asyncio.run(scenario())
        return vu

    def test_the_value_reaches_the_form_values(self):
        vu = self._monter("1G")
        self.assertEqual(1024, vu["form"]["balloon"])

    def test_a_min_above_the_ram_blocks_the_deploy(self):
        vu = self._monter("999G")
        self.assertIsNone(vu["result"])
        self.assertTrue(
            any(
                t("RAM min (balloon) is above the RAM of a VM") in n
                for n in vu["notes"]
            ),
            vu["notes"],
        )

    def test_a_row_already_on_the_node_does_not_bound_the_min(self):
        # « erplibre-debian-13 » existe déjà sur le nœud du contexte : elle
        # ne sera pas créée, sa RAM (1 Go) ne borne donc pas le min, que la
        # VM neuve (8 Go) accepte. Le formulaire et F5 jugent la même liste.
        ctx = contexte()
        for entree in ctx["catalog"]["amd64"]:
            entree["ram"] = {"debian": 1024, "ubuntu": 8192}.get(
                entree["distro"], 2048
            )
        vu = self._monter("4G", ctx, rangs=(0, 1))
        self.assertEqual(4096, vu["form"]["balloon"])
        self.assertIsNotNone(vu["result"], vu["notes"])
        self.assertEqual(["erplibre-debian-13"], vu["result"]["existing"])
        self.assertEqual(4096, vu["result"]["balloon"])


if __name__ == "__main__":
    unittest.main()
