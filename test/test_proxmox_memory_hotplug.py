#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La RAM d'une VM Proxmox VE allumée au-delà de sa RAM max : la mémoire
branchée à chaud, en modules pc-dimm.

Avec « numa: 1 » et « memory » dans « hotplug », un « memory » plus grand
posé sur la VM allumée branche des modules ; sans eux, Proxmox garde la
valeur EN ATTENTE sans rien dire. Ces tests gardent :

- la lecture de « hotplug » et de « numa », et ce qui interdit les modules ;
- les totaux de modules atteignables, arrondis comme Proxmox les arrondit ;
- le plan : le ballon jusqu'à la RAM max, des modules au-delà, un refus qui
  nomme les commandes d'ouverture quand la VM n'en a pas ;
- le menu : toutes les commandes montrées, un seul oui, l'ordre, l'arrêt au
  premier échec, la valeur en attente relue et son annulation proposée ;
- la création : la case du formulaire, l'invite en console et la spec
  portent l'option jusqu'à « qm create », RAM arrondie aux modules.

Aucun nœud n'est joint : nœud, VMID et hôte sont ceux, inventés, de
test_proxmox_balloon.
"""

import asyncio
import json
import os
import sys
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.proxmox import proxmox_deploy as pve  # noqa: E402
from script.todo import proxmox_deploy_form as pform  # noqa: E402
from script.todo import qemu_hardware as hw  # noqa: E402
from script.todo.todo import TODO  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from proxmox_form_context import (  # noqa: E402,F401
    contexte,
    setUpModule,
    tearDownModule,
)
from test_proxmox_balloon import (  # noqa: E402
    HOTE,
    MAINTENANT,
    NOEUD,
    TEXTUAL,
    VMID,
    saisir,
    spec_creation,
    statut,
)

AVEC_MODULES = "network,disk,usb,memory"


def conf_hp(memory=4096, hotplug=AVEC_MODULES, numa=1, **extra):
    """Config en vigueur d'une VM, « hotplug » et « numa » compris ; None
    retire la clé."""
    config = {"memory": memory, "name": "vm-essai"}
    if hotplug is not None:
        config["hotplug"] = hotplug
    if numa is not None:
        config["numa"] = numa
    config.update(extra)
    return config


def a_un_ballon(conf):
    """Faux pour « balloon: 0 » : statut() rend alors la forme sans ballon."""
    return str(conf.get("balloon")) != "0"


def sonde_hp(actual=4096, max_mem=4096, avail_kib=16 * 1024 * 1024, **conf):
    """Sortie de balloon_probe_cmd pour une VM à modules."""
    etat = statut(actual=actual, max_mem=max_mem, device=a_un_ballon(conf))
    return (
        f"{etat}\n{pve.BALLOON_MARK}\n"
        f"{json.dumps(conf_hp(**conf))}\n{pve.BALLOON_MARK}\n"
        f"{MAINTENANT}\nMemAvailable:   {avail_kib} kB\n"
    )


def vue_hp(actual=4096, max_mem=4096, **conf):
    """balloon_view d'une VM à modules : la RAM max suit « memory »."""
    etat = statut(actual=actual, max_mem=max_mem, device=a_un_ballon(conf))
    return pve.balloon_view(json.loads(etat), conf_hp(**conf))


def attente(mib=None):
    """Sortie de pending_cmd ; `mib` pose une valeur « memory » en attente."""
    entree = {"key": "memory", "value": 4096}
    if mib is not None:
        entree["pending"] = mib
    return json.dumps([{"key": "numa", "value": 1}, entree])


class LesFonctionsAChaud(unittest.TestCase):
    def test_absent_and_one_are_the_proxmox_default(self):
        for valeur in (None, "", "1", 1, True):
            self.assertEqual(["network", "disk", "usb"], pve.hotplug_features(valeur))

    def test_zero_turns_everything_off(self):
        for valeur in ("0", 0, False):
            self.assertEqual([], pve.hotplug_features(valeur))

    def test_a_list_is_kept_in_order_without_duplicates(self):
        self.assertEqual(
            ["disk", "memory", "cpu"],
            pve.hotplug_features(" disk,memory, cpu,disk"),
        )

    def test_usb_hotplug_still_reads_the_text_config(self):
        self.assertTrue(pve.usb_hotplug("name: x\n"))
        self.assertTrue(pve.usb_hotplug("hotplug: 1\n"))
        self.assertFalse(pve.usb_hotplug("hotplug: 0\n"))
        self.assertFalse(pve.usb_hotplug("hotplug: disk,memory\n"))


class LaMemoireAChaud(unittest.TestCase):
    def test_numa_and_memory_are_both_needed(self):
        self.assertTrue(pve.memory_hotplug_on(conf_hp()))
        self.assertTrue(pve.memory_hotplug_on(conf_hp(numa="1")))
        self.assertFalse(pve.memory_hotplug_on(conf_hp(numa=None)))
        self.assertFalse(pve.memory_hotplug_on(conf_hp(numa=0)))
        self.assertFalse(pve.memory_hotplug_on(conf_hp(hotplug=None)))
        self.assertFalse(pve.memory_hotplug_on(conf_hp(hotplug="1")))
        self.assertFalse(pve.memory_hotplug_on(None))

    def test_custom_numa_virtiofs_and_hugepages_block_it(self):
        self.assertEqual("", pve.memory_hotplug_blocker(conf_hp()))
        self.assertEqual(
            "numa0: cpus=0-1,memory=2048",
            pve.memory_hotplug_blocker(conf_hp(numa0="cpus=0-1,memory=2048")),
        )
        self.assertEqual(
            "virtiofs0: partage-essai",
            pve.memory_hotplug_blocker(conf_hp(virtiofs0="partage-essai")),
        )
        self.assertEqual(
            "hugepages: 2", pve.memory_hotplug_blocker(conf_hp(hugepages="2"))
        )

    def test_the_view_carries_what_the_plan_needs(self):
        v = vue_hp(memory="current=6144", hotplug="0", numa0="cpus=0")
        self.assertEqual(6144, v["conf_mib"])
        self.assertEqual([], v["features"])
        self.assertFalse(v["hotplug"])
        self.assertEqual("numa0: cpus=0", v["hotplug_block"])


class LesTotauxDeModules(unittest.TestCase):
    def test_reachable_totals_round_like_proxmox(self):
        cas = [
            (0, True, 1024),
            (1000, True, 1024),
            (1024, True, 1024),
            (1025, True, 1536),
            (3000, True, 3072),
            (3000, False, 2560),
            (1000, False, 1024),
            (17408, True, 17408),
            (17409, True, 18432),
            (17409, False, 17408),
            (50176, True, 50176),
            (50177, True, 52224),
        ]
        for mib, up, attendu in cas:
            with self.subTest(mib=mib, up=up):
                self.assertEqual(attendu, pve.dimm_total(mib, up=up))

    def test_past_the_last_module_the_last_total_stays(self):
        dernier = pve.dimm_total(10**9)
        self.assertEqual(1024 + 32 * 512 * 255, dernier)
        self.assertEqual(dernier, pve.dimm_total(dernier + 1))


class LesCommandesDeLaMemoire(unittest.TestCase):
    def test_the_change_goes_through_the_synchronous_put(self):
        self.assertEqual(
            f"pvesh set /nodes/{NOEUD}/qemu/{VMID}/config --memory 6144",
            pve.memory_set_cmd(NOEUD, VMID, 6144),
        )

    def test_the_revert_drops_the_pending_memory(self):
        self.assertEqual(
            f"pvesh create /nodes/{NOEUD}/qemu/{VMID}/config --revert memory",
            pve.memory_revert_cmd(NOEUD, VMID),
        )

    def test_the_pending_values_are_read_as_json(self):
        self.assertEqual(
            f"pvesh get /nodes/{NOEUD}/qemu/{VMID}/pending --output-format json",
            pve.pending_cmd(NOEUD, VMID),
        )
        self.assertEqual(6144, pve.pending_memory_mib(attente(6144)))
        self.assertEqual(6144, pve.pending_memory_mib(attente("6144")))
        self.assertEqual(0, pve.pending_memory_mib(attente()))
        for texte in ("", None, "rien", "{}", "[1, 2]"):
            self.assertEqual(0, pve.pending_memory_mib(texte))

    def test_the_names_are_quoted(self):
        self.assertIn("'/nodes/a b/qemu/101/config'", pve.memory_set_cmd("a b", 101, 2))

    def test_enabling_keeps_the_existing_features(self):
        cas = [
            (pve.hotplug_features(None), "network,disk,usb,memory"),
            (pve.hotplug_features("0"), "memory"),
            (pve.hotplug_features("disk,cpu"), "disk,cpu,memory"),
            (pve.hotplug_features("memory,disk"), "disk,memory"),
        ]
        for features, liste in cas:
            self.assertEqual(
                [
                    f"qm set {VMID} --numa 1 --hotplug {liste}",
                    f"qm reboot {VMID}",
                ],
                pve.memory_hotplug_enable_cmds(VMID, features),
            )

    def test_enabling_aligns_a_memory_the_vm_could_not_boot_with(self):
        # Sous 1024 Mio ou hors des totaux de modules, qemu-server refuse de
        # démarrer la VM une fois la mémoire à chaud ouverte.
        cas = [
            (512, " --memory 1024"),
            (3000, " --memory 3072"),
            (4096, ""),
            (1536, ""),
            (0, ""),
            (None, ""),
        ]
        for memory, ajout in cas:
            with self.subTest(memory=memory):
                self.assertEqual(
                    f"qm set {VMID} --numa 1 --hotplug memory{ajout}",
                    pve.memory_hotplug_enable_cmds(VMID, ["memory"], memory)[0],
                )


class LePlanAuDelaDuMax(unittest.TestCase):
    def _plan(self, want, avail=16384, **kw):
        return hw.pve_memory_plan(vue_hp(**kw), NOEUD, VMID, want, avail, MAINTENANT)

    def test_up_to_the_max_the_balloon_plan_is_unchanged(self):
        view = vue_hp(actual=3072)
        plan = hw.pve_memory_plan(view, NOEUD, VMID, 3584, 16384, MAINTENANT)
        ballon = hw.pve_live_ram_plan(view, NOEUD, VMID, 3584, 16384, MAINTENANT)
        self.assertTrue(plan["ok"], plan)
        self.assertEqual([ballon["cmd"]], plan["cmds"])
        self.assertEqual(ballon["what"], plan["what"])
        self.assertEqual(ballon["warnings"], plan["warnings"])
        self.assertEqual(3584, plan["target_mib"])
        self.assertEqual(0, plan["memory_mib"])

    def test_a_balloon_refusal_keeps_its_reason(self):
        plan = self._plan(4096)
        self.assertFalse(plan["ok"])
        self.assertEqual(t("Nothing to change."), plan["reason"])
        self.assertEqual([], plan["cmds"])

    def test_without_a_balloon_device_only_the_modules_go(self):
        # Sans ballon, l'invité a toute sa RAM max : rien à reposer ni à
        # suivre, et le nœud couvre 8192 - 4096 + 512 Mio.
        plan = self._plan(8000, avail=4608, balloon=0)
        self.assertTrue(plan["ok"], plan)
        self.assertEqual([pve.memory_set_cmd(NOEUD, VMID, 8192)], plan["cmds"])
        self.assertEqual((0, 8192), (plan["target_mib"], plan["memory_mib"]))
        self.assertTrue(
            plan["what"].startswith(f"RAM {hw.fmt_mib(4096)} → {hw.fmt_mib(8192)}"),
            plan["what"],
        )
        self.assertFalse(self._plan(8000, avail=4607, balloon=0)["ok"])

    def test_without_a_balloon_device_lowering_is_still_refused(self):
        plan = self._plan(2048, balloon=0)
        self.assertFalse(plan["ok"])
        self.assertIn(t("this VM has no balloon device"), plan["reason"])

    def test_an_unreadable_balloon_size_is_not_set_again(self):
        view = dict(vue_hp(), actual_mib=0, stats={})
        plan = hw.pve_memory_plan(view, NOEUD, VMID, 6000, 16384, MAINTENANT)
        self.assertTrue(plan["ok"], plan)
        self.assertEqual([pve.memory_set_cmd(NOEUD, VMID, 6144)], plan["cmds"])
        self.assertEqual(0, plan["target_mib"])

    def test_without_guest_statistics_the_modules_still_go(self):
        view = dict(vue_hp(actual=3072), stats={"actual": 3072 * 1024})
        self.assertTrue(hw.pve_balloon_refusal(view, VMID, MAINTENANT))
        plan = hw.pve_memory_plan(view, NOEUD, VMID, 6144, 16384, MAINTENANT)
        self.assertTrue(plan["ok"], plan)
        self.assertEqual(
            [
                pve.memory_set_cmd(NOEUD, VMID, 6144),
                pve.balloon_set_cmd(NOEUD, VMID, 6144),
            ],
            plan["cmds"],
        )

    def test_auto_ballooning_and_a_stopped_vm_are_still_refused(self):
        plan = self._plan(8192, balloon=2048)
        self.assertFalse(plan["ok"])
        self.assertIn(t("Proxmox auto-ballooning manages this VM"), plan["reason"])
        view = dict(vue_hp(), running=False)
        plan = hw.pve_memory_plan(view, NOEUD, VMID, 8192, 16384, MAINTENANT)
        self.assertFalse(plan["ok"])
        self.assertIn(t("Not running, RAM left untouched:"), plan["reason"])

    def test_without_hotplug_the_enable_commands_are_named(self):
        plan = self._plan(8192, hotplug=None)
        self.assertFalse(plan["ok"])
        self.assertEqual([], plan["cmds"])
        self.assertIn(t("above the RAM max of the VM"), plan["reason"])
        self.assertIn(
            f"qm set {VMID} --numa 1 --hotplug network,disk,usb,memory"
            f" ; qm reboot {VMID}",
            plan["reason"],
        )

    def test_the_enable_commands_align_an_unbootable_memory(self):
        plan = self._plan(8192, memory=3000, max_mem=3000, hotplug=None)
        self.assertFalse(plan["ok"])
        self.assertIn(
            f"qm set {VMID} --numa 1 --hotplug network,disk,usb,memory"
            f" --memory 3072 ; qm reboot {VMID}",
            plan["reason"],
        )

    def test_without_numa_the_enable_commands_are_named_too(self):
        plan = self._plan(8192, numa=None, hotplug="0")
        self.assertFalse(plan["ok"])
        self.assertIn(f"qm set {VMID} --numa 1 --hotplug memory", plan["reason"])

    def test_a_blocker_is_named(self):
        plan = self._plan(8192, hugepages="1024")
        self.assertFalse(plan["ok"])
        self.assertIn(
            t("Proxmox refuses memory hotplug on this VM because of"),
            plan["reason"],
        )
        self.assertIn("hugepages: 1024", plan["reason"])

    def test_an_aligned_size_sets_the_memory_only(self):
        plan = self._plan(6144)
        self.assertTrue(plan["ok"], plan)
        self.assertEqual([pve.memory_set_cmd(NOEUD, VMID, 6144)], plan["cmds"])
        self.assertEqual((6144, 6144), (plan["target_mib"], plan["memory_mib"]))
        self.assertIn(
            t("the RAM max stays at this size after a restart:")
            + " "
            + hw.fmt_mib(6144),
            plan["warnings"],
        )
        self.assertEqual(1, len(plan["warnings"]))
        self.assertNotIn(t("rounded up to the memory modules"), plan["what"])

    def test_an_unaligned_size_rounds_up_then_sets_the_balloon(self):
        plan = self._plan(6000)
        self.assertTrue(plan["ok"], plan)
        self.assertEqual(
            [
                pve.memory_set_cmd(NOEUD, VMID, 6144),
                pve.balloon_set_cmd(NOEUD, VMID, 6000),
            ],
            plan["cmds"],
        )
        self.assertEqual(6144, plan["memory_mib"])
        self.assertIn(t("rounded up to the memory modules"), plan["what"])
        self.assertIn(
            t("Proxmox does not keep this target: the VM restarts at")
            + " "
            + hw.fmt_mib(6144),
            plan["warnings"],
        )

    def test_an_inflated_balloon_is_set_again_after_the_modules(self):
        # Le ballon garde ses pages après l'ajout : sans « balloon 6144 »,
        # l'invité resterait à 3 Go.
        plan = self._plan(6144, actual=3072)
        self.assertTrue(plan["ok"], plan)
        self.assertEqual(
            [
                pve.memory_set_cmd(NOEUD, VMID, 6144),
                pve.balloon_set_cmd(NOEUD, VMID, 6144),
            ],
            plan["cmds"],
        )
        self.assertTrue(plan["what"].startswith(f"RAM {hw.fmt_mib(3072)} →"))

    def test_the_node_must_cover_the_modules(self):
        # 6144 - 4096 + 512 = 2560 Mio nécessaires.
        plan = self._plan(6144, avail=2559)
        self.assertFalse(plan["ok"])
        self.assertIn(t("the host lacks available memory"), plan["reason"])
        self.assertTrue(self._plan(6144, avail=2560)["ok"])


class LeMenuDesModules(unittest.TestCase):
    """_pve_balloon_live sur une VM à modules : ordre, arrêt, attente."""

    def _lancer(self, sorties, reponses, runs=()):
        todo = TODO.__new__(TODO)
        todo._pve_host = lambda ask=True: HOTE
        todo._pve_node_name = lambda: NOEUD
        lus, lances = [], []
        file = list(sorties)
        resultats = list(runs)

        def montrer(remote, timeout=120, quiet=False):
            lus.append(remote)
            return (0, file.pop(0)) if file else (1, "")

        positions = []

        def lancer(host, remote, timeout=120):
            lances.append(remote)
            positions.append(len(sortie.getvalue()))
            return resultats.pop(0) if resultats else (0, "")

        todo._pve_show = montrer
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
            todo._pve_balloon_live(
                [{"vmid": VMID, "name": "vm-essai", "status": "running"}]
            )
        return {
            "lus": lus,
            "lances": lances,
            "texte": sortie.getvalue(),
            "reste": reste,
            "positions": positions,
        }

    def test_a_raise_runs_in_order_then_follows(self):
        sonde = pve.balloon_probe_cmd(NOEUD, VMID)
        vu = self._lancer(
            [
                sonde_hp(),
                sonde_hp(),
                sonde_hp(actual=6144, max_mem=6144, memory=6144),
                statut(actual=6000, max_mem=6144),
            ],
            # Un seul oui pour les deux commandes : la file est vide après.
            ["6000M", "y"],
        )
        self.assertEqual(
            [
                pve.memory_set_cmd(NOEUD, VMID, 6144),
                pve.balloon_set_cmd(NOEUD, VMID, 6000),
            ],
            vu["lances"],
        )
        self.assertEqual([sonde, sonde, sonde], vu["lus"][:3])
        self.assertEqual(2, vu["texte"].count(t("Will execute:")))
        # Les deux commandes sont montrées avant que la première parte.
        annonces = vu["texte"][: vu["positions"][0]]
        self.assertEqual(2, annonces.count(t("Will execute:")))
        self.assertIn(f"· {t('memory hotplug')}", vu["texte"])
        self.assertIn(f"{t('Balloon now at:')} {hw.fmt_mib(6000)}", vu["texte"])
        self.assertEqual([], vu["reste"])

    def test_without_hotplug_nothing_is_sent(self):
        vu = self._lancer([sonde_hp(hotplug=None), sonde_hp(hotplug=None)], ["8G"])
        self.assertEqual([], vu["lances"])
        self.assertIn(f"qm reboot {VMID}", vu["texte"])
        self.assertNotIn(f"· {t('memory hotplug')}", vu["texte"])

    def test_a_pending_value_is_shown_and_reverted_on_yes(self):
        # La config relue garde 4096 : Proxmox a mis 6144 en attente.
        vu = self._lancer(
            [sonde_hp(), sonde_hp(), sonde_hp(), attente(6144), "", attente()],
            ["6G", "y", "y"],
        )
        self.assertEqual([pve.memory_set_cmd(NOEUD, VMID, 6144)], vu["lances"])
        attendu = pve.pending_cmd(NOEUD, VMID)
        self.assertEqual(
            [attendu, pve.memory_revert_cmd(NOEUD, VMID), attendu],
            vu["lus"][3:],
        )
        self.assertIn(
            t("Proxmox keeps this memory value pending, for the next start:")
            + f" {hw.fmt_mib(6144)}",
            vu["texte"],
        )
        self.assertIn(t("the RAM max did not reach the requested size"), vu["texte"])
        self.assertNotIn(t("still pending at this reading; check with:"), vu["texte"])
        self.assertNotIn(t("Balloon now at:"), vu["texte"])

    def test_a_refused_change_stops_and_names_the_revert_on_no(self):
        vu = self._lancer(
            [sonde_hp(), sonde_hp(), sonde_hp(), attente(6144)],
            ["6000M", "y", "n"],
            runs=[(255, "400 Parameter verification failed.")],
        )
        # Le ballon ne part pas : il supposait les modules branchés.
        self.assertEqual([pve.memory_set_cmd(NOEUD, VMID, 6144)], vu["lances"])
        self.assertIn(f"{t('exit code')} 255", vu["texte"])
        self.assertIn(
            f"{t('It stays pending; to drop it:')}"
            f" {pve.memory_revert_cmd(NOEUD, VMID)}",
            vu["texte"],
        )
        self.assertNotIn(pve.memory_revert_cmd(NOEUD, VMID), vu["lus"])

    def test_a_revert_that_did_not_take_says_so(self):
        vu = self._lancer(
            [
                sonde_hp(),
                sonde_hp(),
                sonde_hp(),
                attente(6144),
                "",
                attente(6144),
            ],
            ["6G", "y", "y"],
        )
        self.assertIn(
            f"{t('still pending at this reading; check with:')} qm pending {VMID}",
            vu["texte"],
        )

    def test_a_monitor_error_after_the_modules_is_not_followed(self):
        vu = self._lancer(
            [
                sonde_hp(actual=3072),
                sonde_hp(actual=3072),
                sonde_hp(actual=3072, max_mem=6144, memory=6144),
            ],
            ["6G", "y"],
            runs=[(0, ""), (0, f"ERROR: VM {VMID} not running\n")],
        )
        self.assertEqual(2, len(vu["lances"]))
        self.assertIn(
            f"{t('Command failed.')} ERROR: VM {VMID} not running", vu["texte"]
        )
        self.assertNotIn(t("Balloon now at:"), vu["texte"])
        self.assertNotIn(pve.pending_cmd(NOEUD, VMID), vu["lus"])

    def test_without_a_balloon_device_the_size_is_asked_for_the_modules(self):
        vu = self._lancer(
            [sonde_hp(balloon=0), sonde_hp(balloon=0), sonde_hp(memory=8192)],
            ["8G", "y"],
        )
        self.assertIn(t("this VM has no balloon device"), vu["texte"])
        self.assertIn(
            t("only a raise above the RAM max goes through, by memory hotplug"),
            vu["texte"],
        )
        # Sans ballon, la ligne d'état dit la RAM max, jamais « RAM ? ».
        self.assertIn(f"  RAM {hw.fmt_mib(4096)} · {t('RAM max')}", vu["texte"])
        self.assertNotIn("RAM ?", vu["texte"])
        self.assertEqual([pve.memory_set_cmd(NOEUD, VMID, 8192)], vu["lances"])
        # Rien à suivre : aucune lecture du ballon après la relecture.
        sonde = pve.balloon_probe_cmd(NOEUD, VMID)
        self.assertEqual([sonde, sonde, sonde], vu["lus"])
        self.assertNotIn(t("Balloon now at:"), vu["texte"])
        self.assertEqual([], vu["reste"])

    def test_without_a_balloon_device_nor_hotplug_no_size_is_asked(self):
        vu = self._lancer([sonde_hp(balloon=0, hotplug=None)], ["8G"])
        self.assertIn(t("this VM has no balloon device"), vu["texte"])
        self.assertEqual([], vu["lances"])
        self.assertEqual(["8G"], vu["reste"])

    def test_auto_ballooning_is_refused_before_the_size(self):
        vu = self._lancer([sonde_hp(balloon=2048)], ["8G"])
        self.assertIn(t("Proxmox auto-ballooning manages this VM"), vu["texte"])
        self.assertEqual(["8G"], vu["reste"])

    def test_an_unreadable_reread_after_a_success_lets_the_balloon_go(self):
        # La troisième sonde ne rend rien : la relecture est dite illisible,
        # jamais « RAM max en vigueur : 0 », et le ballon part.
        vu = self._lancer(
            [
                sonde_hp(actual=3072),
                sonde_hp(actual=3072),
                "",
                statut(actual=6144, max_mem=6144),
            ],
            ["6G", "y"],
        )
        self.assertIn(t("the RAM max in effect could not be read again"), vu["texte"])
        self.assertNotIn(t("RAM max in effect:"), vu["texte"])
        self.assertNotIn(t("the RAM max did not reach the requested size"), vu["texte"])
        self.assertEqual(
            [
                pve.memory_set_cmd(NOEUD, VMID, 6144),
                pve.balloon_set_cmd(NOEUD, VMID, 6144),
            ],
            vu["lances"],
        )

    def test_an_unreadable_reread_after_a_failure_still_offers_the_revert(
        self,
    ):
        vu = self._lancer(
            [sonde_hp(), sonde_hp(), "", attente(6144)],
            ["6G", "y", "n"],
            runs=[(255, "")],
        )
        self.assertIn(t("the RAM max in effect could not be read again"), vu["texte"])
        self.assertNotIn(t("RAM max in effect:"), vu["texte"])
        self.assertIn(t("the RAM max did not reach the requested size"), vu["texte"])
        self.assertIn(t("It stays pending; to drop it:"), vu["texte"])
        self.assertEqual([pve.memory_set_cmd(NOEUD, VMID, 6144)], vu["lances"])


class LaCreationAChaud(unittest.TestCase):
    FLAGS = " --numa 1 --hotplug network,disk,usb,memory --cores"

    def test_without_the_option_qm_create_is_unchanged(self):
        cmds = pve.create_cmds(VMID, spec_creation(memory=3000))
        self.assertIn("--memory 3000 --cores", cmds[0])
        self.assertNotIn("--numa", cmds[0])
        self.assertEqual(
            cmds,
            pve.create_cmds(VMID, spec_creation(memory=3000, memory_hotplug=False)),
        )

    def test_the_option_adds_numa_and_memory_hotplug(self):
        cmds = pve.create_cmds(VMID, spec_creation(memory=8192, memory_hotplug=True))
        self.assertIn("--memory 8192" + self.FLAGS, cmds[0])

    def test_an_unaligned_ram_is_rounded_up_and_keeps_its_min(self):
        cmds = pve.create_cmds(
            VMID,
            spec_creation(memory=3000, balloon=2048, memory_hotplug=True),
        )
        self.assertIn("--memory 3072 --balloon 2048" + self.FLAGS, cmds[0])

    def test_the_spec_carries_the_option(self):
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
        self.assertFalse(pform.build_spec([], [], form)["memory_hotplug"])
        form["memory_hotplug"] = True
        self.assertTrue(pform.build_spec([], [], form)["memory_hotplug"])

    def test_the_vm_commands_pass_it_to_qm_create(self):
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
            "ram": 2500,
            "vcpus": 2,
            "vmid": VMID,
        }
        spec = {"storage": "local", "bridge": "vmbr0", "memory_hotplug": True}
        cmds = todo._pve_vm_commands(todo._qemu_import_module(), vm, spec)
        self.assertIn("--memory 2560" + self.FLAGS, "\n".join(cmds))


class LaCreationAChaudEnConsole(unittest.TestCase):
    def _invites(self, reponse_a_chaud):
        todo = TODO.__new__(TODO)
        todo._pve_host = lambda ask=True: HOTE
        todo._qemu_prompt_distro = lambda: "debian"
        todo._qemu_prompt_version = lambda distro: "13"
        todo._qemu_ask_ram = lambda *a: 3000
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
        # Nom, RAM min, mémoire à chaud, disque, installation.
        pile, sortie, reste = saisir(
            ["vm-essai", "", reponse_a_chaud, "", "n"]
        )
        with pile:
            pile.enter_context(
                mock.patch.object(pve, "pick_storage", return_value="local")
            )
            pile.enter_context(
                mock.patch.object(pve, "pick_bridge", return_value="vmbr0")
            )
            todo._pve_deploy_prompts(dry_run=True)
        self.assertEqual([], reste)
        return sortie.getvalue()

    def test_yes_reaches_qm_create_with_the_rounded_ram(self):
        texte = self._invites("y")
        self.assertIn("--memory 3072" + LaCreationAChaud.FLAGS, texte)
        self.assertIn(f"[{t('memory hotplug')} → 3072 Mo]", texte)

    def test_the_default_is_no(self):
        texte = self._invites("")
        self.assertIn("--memory 3000 --cores", texte)

    def test_the_recap_names_it(self):
        todo = TODO.__new__(TODO)
        todo._pve_label = lambda host: "pve"
        todo._qemu_login_line = lambda spec: ""
        vm = {
            "name": "vm-essai",
            "vmid": VMID,
            "vcpus": 2,
            "ram": 3000,
            "disk": "32G",
        }
        for a_chaud, attendu in (
            (False, "3000 Mo  32G"),
            (True, f"3000 Mo [{t('memory hotplug')} → 3072 Mo]  32G"),
        ):
            spec = {
                "storage": "local",
                "bridge": "vmbr0",
                "res_label": "x1",
                "memory_hotplug": a_chaud,
                "vms": [dict(vm)],
            }
            pile, sortie, _reste = saisir(["n"])
            with pile:
                todo._pve_confirm_spec(HOTE, spec)
            self.assertIn(attendu, sortie.getvalue())
        aligne = dict(vm, ram=4096)
        spec["vms"] = [aligne]
        pile, sortie, _reste = saisir(["n"])
        with pile:
            todo._pve_confirm_spec(HOTE, spec)
        self.assertIn(f"4096 Mo [{t('memory hotplug')}]  32G", sortie.getvalue())


@unittest.skipUnless(TEXTUAL, "Textual absent")
class LaCaseDuFormulaire(unittest.TestCase):
    def _monter(self, cocher):
        from textual.widgets import Checkbox, SelectionList

        vu = {}

        async def scenario():
            app = pform.run_proxmox_form(contexte(), run_app=False)
            async with app.run_test(size=(200, 50)) as pilote:
                await pilote.pause()
                liste = app.query_one(SelectionList)
                liste.select(liste.get_option_at_index(0).value)
                case = app.query_one("#f_memory_hotplug", Checkbox)
                vu["libelle"] = str(case.label)
                case.value = cocher
                await pilote.pause()
                vu["form"] = app._form_values()
                vu["noms"] = app._hist_info()["names"]

        asyncio.run(scenario())
        return vu

    def test_the_box_reaches_the_form_values(self):
        self.assertFalse(self._monter(False)["form"]["memory_hotplug"])
        self.assertTrue(self._monter(True)["form"]["memory_hotplug"])

    def test_the_history_names_the_box_by_its_label(self):
        vu = self._monter(False)
        self.assertEqual(
            t("Memory hotplug (raise the RAM while the VM runs)"),
            vu["noms"]["f_memory_hotplug"],
        )


if __name__ == "__main__":
    unittest.main()
