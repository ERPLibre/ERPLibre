#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le ballon virtio d'une VM Proxmox VE : sa RAM min, et sa RAM à chaud.

Sous Proxmox, l'option `memory` est le maximum et `balloon` le minimum que
l'auto-ballooning du nœud (pvestatd) peut reprendre ; `balloon: 0` retire le
périphérique ballon ; sans l'option, la cible vaut la RAM et rien ne bouge.
Ces tests gardent :

- `qm create` ne reçoit « --balloon » que si un minimum est choisi, et 0
  passe explicitement : il retire le périphérique ;
- le minimum ne dépasse la RAM d'aucune VM, que Proxmox refuserait ;
- le champ du formulaire, l'invite en console et la spec portent la même
  valeur jusqu'à `qm create` ;
- la RAM d'une VM allumée ne change que dans les bornes de libvirt, jamais
  sur une VM que pvestatd gère (il réécrirait la cible), et la commande est
  montrée avant d'être lancée, puis le ballon suivi.

Aucun nœud n'est joint : nœud, VMID et hôte sont inventés.
"""

import asyncio
import builtins
import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.proxmox import proxmox_deploy as pve  # noqa: E402
from script.todo import deploy_form_history  # noqa: E402
from script.todo import proxmox_deploy_form as pform  # noqa: E402
from script.todo import qemu_hardware as hw  # noqa: E402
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
    pile.enter_context(mock.patch.object(builtins, "input", lambda *_a: file.pop(0)))
    pile.enter_context(contextlib.redirect_stdout(sortie))
    return pile, sortie, file


class LaCreationPorteLeMin(unittest.TestCase):
    def test_without_balloon_the_command_is_unchanged(self):
        cmds = pve.create_cmds(VMID, spec_creation())
        self.assertNotIn("--balloon", "\n".join(cmds))
        self.assertEqual(cmds, pve.create_cmds(VMID, spec_creation(balloon=None)))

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
        self.assertEqual(0, pform.build_spec([], [], self._form(balloon=0))["balloon"])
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
        # La posture se pose avant ces questions ; elle a ses épreuves.
        todo._deploy_ask_posture = lambda *a, **k: {}
        # Les réglages de l'invité ont leurs épreuves : bouchonnés ici.
        todo._deploy_ask_guest = lambda vms, **_k: {}
        # Nom, RAM min, mémoire à chaud, disque, installation : dans l'ordre
        # des questions.
        pile, sortie, reste = saisir(["vm-essai", "2G", "", "", "n"])
        with pile:
            pile.enter_context(
                mock.patch.object(pve, "pick_storage", return_value="local")
            )
            pile.enter_context(
                mock.patch.object(pve, "pick_bridge", return_value="vmbr0")
            )
            todo._pve_deploy_prompts(dry_run=True)
        self.assertEqual([], reste)
        self.assertIn("--memory 4096 --balloon 2048 --cores", sortie.getvalue())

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
            ligne for ligne in sortie.getvalue().splitlines() if "vm-essai" in ligne
        )

    def test_the_recap_names_the_min(self):
        self.assertIn("4096 Mo  32G", self._recap(None))
        self.assertIn(f"4096 Mo ({t('no balloon')})  32G", self._recap(0))
        self.assertIn(f"4096 Mo ({t('RAM min')} 2048 Mo)  32G", self._recap(2048))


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
            entree["ram"] = {"debian": 1024, "ubuntu": 8192}.get(entree["distro"], 2048)
        vu = self._monter("4G", ctx, rangs=(0, 1))
        self.assertEqual(4096, vu["form"]["balloon"])
        self.assertIsNotNone(vu["result"], vu["notes"])
        self.assertEqual(["erplibre-debian-13"], vu["result"]["existing"])
        self.assertEqual(4096, vu["result"]["balloon"])


# --------------------------------------------------------------------------- #
# RAM d'une VM allumée
# --------------------------------------------------------------------------- #
MIB = 1024 * 1024
# Horloge du nœud au moment de la sonde : cinq secondes après le relevé.
DERNIER = 10**9
MAINTENANT = DERNIER + 5


def statut(
    actual=4096,
    max_mem=8192,
    total=3968,
    free=1024,
    last=DERNIER,
    running=True,
    info=True,
    device=True,
    taille=True,
):
    """JSON de « status/current », tailles en Mio converties en octets.

    `device=False` rend la forme d'une VM sans ballon (« balloon: 0 ») :
    qemu-server n'y pose ni « balloon » ni « ballooninfo », faute de réponse
    à query-balloon, et « mem » est la mémoire du cgroup de QEMU côté hôte.
    `taille=False` rend la même forme pour une VM qui a le périphérique mais
    dont query-balloon n'a pas répondu.
    """
    etat = {
        "status": "running" if running else "stopped",
        "qmpstatus": "running" if running else "stopped",
        "maxmem": max_mem * MIB,
    }
    if not device or not taille or not running:
        etat["mem"] = (max_mem // 2) * MIB
        return json.dumps(etat)
    etat["balloon"] = actual * MIB
    if info:
        etat["ballooninfo"] = {
            "actual": actual * MIB,
            "max_mem": max_mem * MIB,
            "total_mem": total * MIB,
            "free_mem": free * MIB,
            "last_update": last,
        }
    return json.dumps(etat)


def conf(memory="8192", balloon=None, shares=None):
    """JSON de « config --current 1 »."""
    config = {"memory": memory, "name": "vm-essai"}
    if balloon is not None:
        config["balloon"] = balloon
    if shares is not None:
        config["shares"] = shares
    return json.dumps(config)


def sonde(etat=None, config=None, now=MAINTENANT, avail_kib=16 * 1024 * 1024):
    """Sortie de balloon_probe_cmd, assemblée avec BALLOON_MARK."""
    return (
        f"{etat if etat is not None else statut()}\n{pve.BALLOON_MARK}\n"
        f"{config if config is not None else conf()}\n{pve.BALLOON_MARK}\n"
        f"{now}\nMemAvailable:   {avail_kib} kB\n"
    )


def vue(**kw):
    """balloon_view d'un statut et d'une config inventés."""
    config = {k: kw.pop(k) for k in ("memory", "balloon", "shares") if k in kw}
    if str(config.get("balloon")) == "0":
        kw.setdefault("device", False)
    return pve.balloon_view(json.loads(statut(**kw)), json.loads(conf(**config)))


class LaSondeSeLit(unittest.TestCase):
    def test_the_probe_reads_everything_in_one_trip(self):
        cmd = pve.balloon_probe_cmd(NOEUD, VMID)
        self.assertIn(
            f"pvesh get /nodes/{NOEUD}/qemu/{VMID}/status/current --output-format json",
            cmd,
        )
        self.assertIn(f"pvesh get /nodes/{NOEUD}/qemu/{VMID}/config --current 1", cmd)
        self.assertIn("date +%s", cmd)
        self.assertIn("MemAvailable", cmd)
        self.assertEqual(2, cmd.count(pve.BALLOON_MARK))

    def test_an_empty_node_is_localhost(self):
        self.assertIn("/nodes/localhost/", pve.balloon_probe_cmd("", VMID))

    def test_the_set_command_goes_through_the_monitor(self):
        self.assertEqual(
            f"pvesh create /nodes/{NOEUD}/qemu/{VMID}/monitor --command 'balloon 6144'",
            pve.balloon_set_cmd(NOEUD, VMID, 6144),
        )

    def test_a_monitor_error_is_read_from_the_output(self):
        self.assertEqual("", pve.monitor_error(""))
        self.assertEqual("", pve.monitor_error(None))
        self.assertEqual(
            f"ERROR: VM {VMID} not running",
            pve.monitor_error(f"ERROR: VM {VMID} not running\n"),
        )
        self.assertEqual(
            "Error: balloon target refused",
            pve.monitor_error("\n  Error: balloon target refused\n"),
        )
        # Un argument illisible : HMP n'écrit ni « ERROR: » ni « Error: ».
        self.assertEqual(
            "invalid char 'x' in expression",
            pve.monitor_error(
                "invalid char 'x' in expression\n"
                'Try "help balloon" for more information\n'
            ),
        )
        self.assertEqual("", pve.monitor_error("balloon: actual=4096\n"))

    def test_the_three_sections_are_split(self):
        lu = pve.parse_balloon_probe(sonde(avail_kib=2048 * 1024))
        self.assertEqual("running", lu["status"]["qmpstatus"])
        self.assertEqual("8192", lu["config"]["memory"])
        self.assertEqual(MAINTENANT, lu["now"])
        self.assertEqual(2048, hw.meminfo_available_mib(lu["meminfo"]))

    def test_garbage_gives_empty_dicts(self):
        for texte in ("", "rien", f"[1]{pve.BALLOON_MARK}{{", None):
            lu = pve.parse_balloon_probe(texte)
            self.assertEqual({}, lu["status"])
            self.assertEqual({}, lu["config"])
            self.assertEqual(0, lu["now"])

    def test_memory_reads_every_form(self):
        for valeur in (8192, "8192", "current=8192"):
            self.assertEqual(8192, pve.memory_mib(valeur))
        self.assertEqual(0, pve.memory_mib("x"))


class LaVueDuBallon(unittest.TestCase):
    def test_stats_are_in_kib_and_used_is_total_minus_free(self):
        v = vue()
        self.assertEqual(4096 * 1024, v["stats"]["actual"])
        self.assertEqual((4096 - (3968 - 1024)) * 1024, v["stats"]["usable"])
        self.assertEqual(3968 * 1024, v["stats"]["available"])
        self.assertEqual(3968 - 1024, v["used_mib"])
        self.assertEqual(8192, v["max_mib"])
        self.assertEqual(4096, v["actual_mib"])
        self.assertTrue(hw.guest_reports(v["stats"], MAINTENANT))

    def test_without_ballooninfo_the_guest_is_silent(self):
        v = vue(info=False)
        self.assertEqual({"actual": 4096 * 1024}, v["stats"])
        self.assertFalse(hw.guest_reports(v["stats"], MAINTENANT))

    def test_balloon_zero_means_no_device(self):
        self.assertFalse(vue(balloon=0)["device"])
        self.assertTrue(vue()["device"])


class LaLigneDEtat(unittest.TestCase):
    """hw.pve_ram_line : ce que le menu affiche avant de demander la taille."""

    def test_a_balloon_shows_ram_max_and_used(self):
        ligne = hw.pve_ram_line(vue())
        self.assertEqual(
            f"RAM {hw.fmt_mib(4096)} · {t('RAM max')} {hw.fmt_mib(8192)}"
            f" · {t('used by the guest, cache included')}"
            f" {hw.fmt_mib(3968 - 1024)}",
            ligne,
        )

    def test_without_a_balloon_device_the_ram_is_the_ram_max(self):
        ligne = hw.pve_ram_line(vue(balloon=0))
        self.assertNotIn("?", ligne)
        self.assertTrue(ligne.startswith(f"RAM {hw.fmt_mib(8192)} · "), ligne)
        # « mem » est la vue de l'hôte : jamais lu comme la mémoire occupée.
        self.assertNotIn(t("used by the guest, cache included"), ligne)

    def test_without_a_balloon_device_the_whole_line(self):
        ligne = hw.pve_ram_line(vue(balloon=0))
        self.assertEqual(
            f"RAM {hw.fmt_mib(8192)} · {t('RAM max')} {hw.fmt_mib(8192)}", ligne
        )

    def test_an_unknown_balloon_size_shows_no_ram(self):
        """Le ballon peut être gonflé : la RAM max serait une supposition."""
        ligne = hw.pve_ram_line(vue(taille=False))
        self.assertEqual(f"{t('RAM max')} {hw.fmt_mib(8192)}", ligne)

    def test_a_stopped_vm_shows_no_ram(self):
        """Arrêtée entre la liste et la sonde : sans ballon comme avec."""
        for kw in ({}, {"balloon": 0}):
            ligne = hw.pve_ram_line(vue(running=False, **kw))
            self.assertEqual(f"{t('RAM max')} {hw.fmt_mib(8192)}", ligne, kw)

    def test_a_silent_guest_driver_omits_the_used_memory(self):
        ligne = hw.pve_ram_line(vue(info=False))
        self.assertNotIn("?", ligne)
        self.assertIn(f"RAM {hw.fmt_mib(4096)}", ligne)
        self.assertNotIn(t("used by the guest, cache included"), ligne)

    def test_a_min_is_shown(self):
        ligne = hw.pve_ram_line(vue(balloon=2048))
        self.assertIn(f"{t('RAM min')} {hw.fmt_mib(2048)}", ligne)

    def test_a_min_is_auto_managed_unless_shares_is_zero(self):
        self.assertTrue(vue(balloon=2048)["auto"])
        self.assertFalse(vue(balloon=2048, shares=0)["auto"])
        self.assertFalse(vue()["auto"])

    def test_a_paused_vm_is_not_running(self):
        etat = json.loads(statut())
        etat["qmpstatus"] = "paused"
        self.assertFalse(pve.balloon_view(etat, {})["running"])


class LePlanProxmox(unittest.TestCase):
    def _plan(self, want, avail=16384, now=MAINTENANT, **kw):
        return hw.pve_live_ram_plan(vue(**kw), NOEUD, VMID, want, avail, now)

    def test_an_increase_within_bounds_is_planned(self):
        plan = self._plan(6144)
        self.assertTrue(plan["ok"], plan)
        self.assertEqual(pve.balloon_set_cmd(NOEUD, VMID, 6144), plan["cmd"])
        self.assertEqual(f"RAM {hw.fmt_mib(4096)} → {hw.fmt_mib(6144)}", plan["what"])
        self.assertIn(
            t("Proxmox does not keep this target: the VM restarts at")
            + " "
            + hw.fmt_mib(8192),
            plan["warnings"],
        )

    def test_a_manual_min_restarts_at_the_min(self):
        plan = self._plan(6144, balloon=2048, shares=0)
        self.assertTrue(plan["ok"], plan)
        self.assertIn(hw.fmt_mib(2048), plan["warnings"][-1])

    def test_no_device_is_refused(self):
        plan = self._plan(6144, balloon=0)
        self.assertFalse(plan["ok"])
        self.assertIn(t("this VM has no balloon device"), plan["reason"])

    def test_an_auto_managed_vm_is_refused_with_the_way_out(self):
        plan = self._plan(6144, balloon=2048)
        self.assertFalse(plan["ok"])
        self.assertIn(t("Proxmox auto-ballooning manages this VM"), plan["reason"])
        self.assertIn(f"qm set {VMID} --delete balloon", plan["reason"])

    def test_a_silent_guest_is_refused(self):
        plan = self._plan(6144, info=False)
        self.assertFalse(plan["ok"])
        self.assertEqual(
            t("the guest balloon driver reports no statistics"),
            plan["reason"],
        )

    def test_a_stale_report_is_refused(self):
        plan = self._plan(6144, now=DERNIER + hw.LIVE_STATS_MAX_AGE + 1)
        self.assertFalse(plan["ok"])
        self.assertEqual(
            t("the guest balloon driver reports no statistics"),
            plan["reason"],
        )

    def test_above_the_max_the_balloon_hands_over_to_memory_hotplug(self):
        # Le ballon seul ne passe pas la RAM max ; au-delà, pve_memory_plan
        # branche des modules (test_proxmox_memory_hotplug).
        plan = self._plan(9216)
        self.assertFalse(plan["ok"])
        self.assertIn(t("above the RAM max of the VM"), plan["reason"])
        self.assertIn(
            t("the balloon stops there; above it, memory hotplug takes over"),
            plan["reason"],
        )

    def test_below_the_used_memory_plus_margin_is_refused(self):
        # Occupée : 3968 - 1024 = 2944 Mio ; plancher 3456.
        plan = self._plan(3400)
        self.assertFalse(plan["ok"])
        self.assertIn(
            t("below the memory the guest uses, plus a margin"),
            plan["reason"],
        )

    def test_an_increase_the_node_cannot_cover_is_refused(self):
        plan = self._plan(6144, avail=2000)
        self.assertFalse(plan["ok"])
        self.assertIn(t("the host lacks available memory"), plan["reason"])

    def test_the_same_size_changes_nothing(self):
        plan = self._plan(4096)
        self.assertFalse(plan["ok"])
        self.assertEqual(t("Nothing to change."), plan["reason"])

    def test_a_decrease_ignores_the_node_and_warns(self):
        plan = self._plan(3584, avail=0)
        self.assertTrue(plan["ok"], plan)
        self.assertIn(
            t("the guest gives memory back gradually: the screen follows it"),
            plan["warnings"],
        )

    def test_a_vm_not_running_by_its_status_is_refused(self):
        # « qm list » peut dire « running » d'une VM en pause : seul l'état
        # QMP de la sonde fait foi, et la raison nomme le VMID.
        etat = json.loads(statut())
        etat["qmpstatus"] = "paused"
        view = pve.balloon_view(etat, json.loads(conf()))
        for v in (view, vue(running=False)):
            plan = hw.pve_live_ram_plan(v, NOEUD, VMID, 6144, 16384, MAINTENANT)
            self.assertFalse(plan["ok"])
            self.assertTrue(
                plan["reason"].startswith(t("Not running, RAM left untouched:")),
                plan["reason"],
            )
            self.assertTrue(plan["reason"].endswith(str(VMID)))


class LeMenuProxmoxAChaud(unittest.TestCase):
    """_pve_balloon_live : sonde, refus, commande montrée, puis suivi."""

    def _lancer(self, vms, sorties, reponses, code_run=0, methode=None, sortie_run=""):
        todo = TODO.__new__(TODO)
        todo._pve_host = lambda ask=True: HOTE
        todo._pve_node_name = lambda: NOEUD
        lus = []
        file = list(sorties)

        def montrer(remote, timeout=120, quiet=False):
            lus.append(remote)
            return (0, file.pop(0)) if file else (1, "")

        todo._pve_show = montrer
        lances = []

        def lancer(host, remote, timeout=120):
            lances.append((remote, len(sortie.getvalue())))
            return code_run, sortie_run

        pile, sortie, reste = saisir(reponses)
        with pile:
            pile.enter_context(mock.patch.object(pve, "run", lancer))
            pile.enter_context(mock.patch("script.todo.qemu_manage.time.sleep"))
            pile.enter_context(
                mock.patch(
                    "script.todo.proxmox_menu.time.time",
                    return_value=MAINTENANT,
                )
            )
            (methode or todo._pve_balloon_live)(vms)
        return {
            "lus": lus,
            "lances": lances,
            "texte": sortie.getvalue(),
            "reste": reste,
        }

    @staticmethod
    def _vm(status="running"):
        return {"vmid": VMID, "name": "vm-essai", "status": status}

    def test_a_stopped_vm_is_neither_read_nor_changed(self):
        vu = self._lancer([self._vm("stopped")], [], [])
        self.assertEqual([], vu["lus"])
        self.assertEqual([], vu["lances"])
        self.assertIn(t("Not running, RAM left untouched:"), vu["texte"])

    def test_the_command_is_shown_run_on_yes_then_followed(self):
        vu = self._lancer(
            [self._vm()],
            [sonde(), sonde(), statut(actual=5120), statut(actual=6144)],
            ["6G", "y"],
        )
        cmd = pve.balloon_set_cmd(NOEUD, VMID, 6144)
        self.assertEqual([cmd], [r for r, _pos in vu["lances"]])
        annonce = vu["texte"].index(t("Will execute:"))
        self.assertLess(annonce, vu["lances"][0][1])
        # Deux sondes (avant et après la taille), puis deux relevés suivis.
        sonde_cmd = pve.balloon_probe_cmd(NOEUD, VMID)
        self.assertEqual([sonde_cmd, sonde_cmd], vu["lus"][:2])
        self.assertEqual(4, len(vu["lus"]))
        self.assertIn(f"{t('Balloon now at:')} {hw.fmt_mib(6144)}", vu["texte"])

    def test_no_runs_nothing(self):
        vu = self._lancer([self._vm()], [sonde(), sonde()], ["6G", "n"])
        self.assertEqual([], vu["lances"])
        self.assertIn(t("Cancelled."), vu["texte"])

    def test_the_plan_is_judged_on_a_probe_read_after_the_answer(self):
        # Fraîche à la question, la sonde relue après la réponse porte des
        # compteurs trop vieux : rien ne part.
        tard = DERNIER + hw.LIVE_STATS_MAX_AGE + 1
        vu = self._lancer([self._vm()], [sonde(), sonde(now=tard)], ["6G"])
        self.assertEqual([], vu["lances"])
        self.assertEqual([], vu["reste"])
        self.assertIn(t("the guest balloon driver reports no statistics"), vu["texte"])

    def test_a_node_short_of_memory_after_the_answer_is_refused(self):
        vu = self._lancer(
            [self._vm()],
            [sonde(), sonde(avail_kib=1024 * 1024)],
            ["6G"],
        )
        self.assertEqual([], vu["lances"])
        self.assertIn(t("the host lacks available memory"), vu["texte"])

    def test_an_error_the_monitor_returns_with_zero_is_not_followed(self):
        vu = self._lancer(
            [self._vm()],
            [sonde(), sonde(), statut(actual=6144)],
            ["6G", "y"],
            sortie_run=f"ERROR: VM {VMID} not running\n",
        )
        self.assertEqual(1, len(vu["lances"]))
        self.assertEqual(2, len(vu["lus"]))
        self.assertIn(
            f"{t('Command failed.')} ERROR: VM {VMID} not running",
            vu["texte"],
        )
        self.assertNotIn(t("Balloon now at:"), vu["texte"])

    def test_an_auto_managed_vm_is_refused_before_the_question(self):
        vu = self._lancer([self._vm()], [sonde(config=conf(balloon=2048))], [])
        self.assertEqual([], vu["lances"])
        self.assertIn(f"qm set {VMID} --delete balloon", vu["texte"])
        self.assertIn(f"{t('RAM min')} {hw.fmt_mib(2048)}", vu["texte"])

    def test_a_failed_run_is_not_followed(self):
        vu = self._lancer(
            [self._vm()],
            [sonde(), sonde(), statut(actual=6144)],
            ["6G", "y"],
            1,
        )
        self.assertEqual(1, len(vu["lances"]))
        self.assertEqual(2, len(vu["lus"]))
        self.assertIn(f"{t('exit code')} 1", vu["texte"])

    def test_an_unreadable_probe_stops_there(self):
        vu = self._lancer([self._vm()], ["pas de json"], [])
        self.assertEqual([], vu["lances"])
        self.assertIn(t("Unreadable VM definition."), vu["texte"])

    def test_the_state_menu_offers_the_balloon(self):
        todo = TODO.__new__(TODO)
        appels = []
        todo._pve_balloon_live = appels.append
        # Sans moteur Set-OPS : la garde de coexistence a ses propres
        # épreuves, et lirait sinon le plan du moteur installé sur la station.
        todo._pve_devis = lambda: (False, None)
        vm = self._vm()
        pile, sortie, reste = saisir(["1", "4"])
        with pile:
            todo._pve_change_state([vm])
        self.assertEqual([[vm]], appels)
        self.assertEqual([], reste)
        self.assertNotIn(t("Confirm? (y/N): "), sortie.getvalue())
        self.assertIn(t("Change RAM of a running VM (balloon)"), sortie.getvalue())


class LeSuiviInjecte(unittest.TestCase):
    def _suivre(self, valeurs, want=16384):
        todo = TODO.__new__(TODO)
        file = iter(valeurs)
        sortie = io.StringIO()
        with (
            mock.patch("script.todo.qemu_manage.time.sleep"),
            contextlib.redirect_stdout(sortie),
        ):
            todo._qemu_balloon_follow("x", want, read_actual=lambda: next(file))
        return sortie.getvalue()

    def test_the_reader_is_followed_to_the_target(self):
        texte = self._suivre([8192, 12288, 16384])
        self.assertIn(f"{t('Balloon now at:')} {hw.fmt_mib(16384)}", texte)
        self.assertNotIn(t("the balloon stopped short of the target"), texte)

    def test_an_unreadable_size_says_so(self):
        texte = self._suivre([8192, None])
        self.assertIn(t("Balloon size unreadable."), texte)

    def test_the_proxmox_reader_parses_ballooninfo(self):
        todo = TODO.__new__(TODO)
        todo._pve_show = lambda *a, **k: (0, statut(actual=6144))
        self.assertEqual(6144, todo._pve_balloon_actual(NOEUD, VMID))
        todo._pve_show = lambda *a, **k: (255, "")
        self.assertIsNone(todo._pve_balloon_actual(NOEUD, VMID))


if __name__ == "__main__":
    unittest.main()
