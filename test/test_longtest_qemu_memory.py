#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le test long de la mémoire à chaud (long_test/qemu_memory.py).

Lui crée une vraie VM et en déplace la RAM pendant de longues minutes ;
ceux-ci tiennent ses parties pures en quelques millisecondes :

- le nom de la VM, la ligne de déploiement lue par deploy_qemu.py ;
- les dépendances entre étapes, le verdict et le code de sortie ;
- les lectures de l'invité (sysfs, MemTotal, boot_id) et le suivi ;
- le scénario entier rejoué sur des XML synthétiques : chaque plan que la
  course attend est celui que qemu_hardware calcule, chaque refus porte
  la raison qu'elle cherche ;
- la VM aplatie, et l'input() qui répond aux invites de la console ;
- --dry-run et « --detruire --dry-run », menés sans rien lancer ;
- le jeton de sudo renouvelé avant chaque lecture de libvirt par
  « sudo -n » qui suit une longue attente ;
- l'inscription au verrou des tests longs et au menu.

Les noms et les valeurs sont inventés.
"""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.argv = ["todo.py"]

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "long_test"))
sys.path.insert(0, str(RACINE))

import descente  # noqa: E402
import qemu_memory as qm  # noqa: E402

from script.todo import qemu_hardware as hw  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

SCRIPT = RACINE / "long_test" / "qemu_memory.py"
NOM = "qemu-mem-debian-13-20260101-000000"
MAINTENANT = 10**10


def _mener(*args, maison):
    """mener() dans ce processus, sur un HOME vide, sans verrou ni
    sous-processus réel. Rend (code, sortie, appels de subprocess.run)."""
    appels = []

    def faux_run(argv, *a, **k):
        appels.append(list(argv))
        return subprocess.CompletedProcess(argv, 1, "", "")

    sortie = io.StringIO()
    with (
        mock.patch.dict(os.environ, {"HOME": maison}),
        mock.patch.object(qm, "autre_descente", lambda: []),
        mock.patch.object(qm.subprocess, "run", faux_run),
        contextlib.redirect_stdout(sortie),
    ):
        code = qm.mener(list(args))
    return code, sortie.getvalue(), appels


def xml_vm(requested=0, current=0, cur_mem=None, size=None, maxmem=None):
    """XML d'une VM comme deploy_qemu.py la pose pour la course, tailles
    en Mio : une cellule NUMA de RAM_MAX_MIB, un virtio-mem, un ballon.
    `current=None` : la définition, qui n'a pas de <current> ; `size=0` :
    pas de virtio-mem."""
    boot = qm.RAM_MAX_MIB
    size = qm.VMEM_MIB if size is None else size
    maxmem = qm.HOTPLUG_MIB if maxmem is None else maxmem
    cur = qm.RAM_MIB if cur_mem is None else cur_mem
    dev = ""
    if size:
        courant = (
            f"<current unit='KiB'>{current * 1024}</current>"
            if current is not None
            else ""
        )
        dev = (
            "<memory model='virtio-mem'><target>"
            f"<size unit='KiB'>{size * 1024}</size><node>0</node>"
            "<block unit='KiB'>2048</block>"
            f"<requested unit='KiB'>{requested * 1024}</requested>"
            f"{courant}</target><alias name='virtiomem0'/></memory>"
        )
    return (
        "<domain type='kvm'>"
        f"<name>{NOM}</name>"
        f"<maxMemory slots='1' unit='KiB'>{maxmem * 1024}</maxMemory>"
        f"<memory unit='KiB'>{(boot + size) * 1024}</memory>"
        f"<currentMemory unit='KiB'>{cur * 1024}</currentMemory>"
        f"<vcpu placement='static'>{qm.VCPUS}</vcpu>"
        "<os><type arch='x86_64' machine='q35'>hvm</type></os>"
        "<cpu mode='host-passthrough'><numa>"
        f"<cell id='0' cpus='0-1' memory='{boot * 1024}' unit='KiB'/>"
        "</numa></cpu>"
        f"<devices>{dev}<memballoon model='virtio'/></devices>"
        "</domain>"
    )


# MemTotal d'un invité à jour : sa RAM moins la réserve de son noyau.
RESERVE_NOYAU_MIB = 160


def stats(actual, usable, vu=None):
    """parse_dommemstat d'un relevé récent, tailles en Mio. `vu`, la RAM
    que l'invité se voit, vaut par défaut « actual » moins la réserve du
    noyau : un relevé à jour sans virtio-mem branché."""
    vu = actual - RESERVE_NOYAU_MIB if vu is None else vu
    return hw.parse_dommemstat(
        f"actual {actual * 1024}\n"
        f"available {vu * 1024}\n"
        f"usable {usable * 1024}\n"
        f"last_update {MAINTENANT}\n"
    )


def plan(cible, requested, current, actual, usable, cur_mem=None):
    """Le plan à chaud que la course calcule, sur l'état composé comme le
    menu le compose : vue vivante bornée par la définition."""
    etat = hw.live_memory_state(
        hw.hw_state(xml_vm(requested, current, cur_mem)),
        hw.hw_state(xml_vm(requested, None, cur_mem)),
    )
    total = hw.guest_ram_mib(actual, etat["max_mem_mib"], current)
    vu = total - RESERVE_NOYAU_MIB
    return hw.live_memory_plan(
        etat, stats(actual, usable, vu), cible, 32768, MAINTENANT
    )


class LeNom(unittest.TestCase):
    def test_the_vm_names_the_run(self):
        nom = qm.nom_vm("20260101-000000")
        self.assertTrue(nom.startswith(qm.NOM_BASE + "-"))
        self.assertTrue(nom.endswith("-20260101-000000"))
        self.assertIn(f"{qm.DISTRO}-{qm.VERSION}", nom)
        self.assertRegex(nom, r"^[a-z0-9-]+$")

    def test_two_runs_never_share_a_name(self):
        self.assertNotEqual(qm.nom_vm("20260101-000000"), qm.nom_vm("20260101-000001"))

    def test_no_other_long_test_shares_the_prefix(self):
        """Le défaire choisit ses rapports par ce préfixe : un autre test
        qui le porterait verrait les siens pris pour ceux-ci."""
        autres = []
        for chemin in (RACINE / "long_test").glob("*.py"):
            if chemin == SCRIPT:
                continue
            for base in re.findall(
                r'^NOM_BASE\s*=\s*"([^"]+)"', chemin.read_text(), re.M
            ):
                if base.startswith(qm.NOM_BASE) or qm.NOM_BASE.startswith(base + "-"):
                    autres.append((chemin.name, base))
        self.assertEqual(autres, [])


class LeDeploiement(unittest.TestCase):
    def test_the_deploy_line_is_read_by_deploy_qemu(self):
        """Chaque option existe vraiment dans deploy_qemu.py."""
        from script.qemu import deploy_qemu

        argv = qm.argv_deploiement(NOM, "/k.pub", ["--cache-bypass"])
        self.assertNotIn("sudo", argv)
        self.assertEqual(argv[:2], [qm.PYTHON_VENV, qm.DEPLOY])
        args = deploy_qemu.build_parser().parse_args(argv[2:])
        self.assertEqual((args.distro, args.version), ("debian", "13"))
        self.assertEqual(args.name, NOM)
        self.assertEqual(
            (args.memory, args.max_memory, args.hotplug_memory),
            (qm.RAM_MIB, qm.RAM_MAX_MIB, qm.HOTPLUG_MIB),
        )
        self.assertEqual((args.vcpus, args.disk_size), (2, "10G"))
        self.assertTrue(args.no_upgrade)
        self.assertTrue(args.cache_bypass)

    def test_the_key_is_optional(self):
        self.assertNotIn("--ssh-key", qm.argv_deploiement(NOM))

    def test_deploy_qemu_lays_the_device_the_xml_stage_expects(self):
        from script.qemu import deploy_qemu

        args = deploy_qemu.memory_args(
            qm.RAM_MIB, qm.RAM_MAX_MIB, qm.HOTPLUG_MIB, qm.VCPUS
        )
        ligne = " ".join(args)
        self.assertIn(f"maxMemory={qm.HOTPLUG_MIB},maxMemory.slots=1", ligne)
        self.assertIn(f"numa.cell0.memory={qm.RAM_MAX_MIB}", ligne)
        self.assertIn(f"target.size={qm.VMEM_MIB}", ligne)
        self.assertIn("target.requested=0", ligne)
        self.assertIn("--memballoon model=virtio", ligne)

    def test_the_host_threshold_covers_the_highest_plug(self):
        """Le plus haut que la course branche, plan compris, tient sous le
        seuil des prérequis."""
        self.assertLessEqual(
            max(qm.PLUG_MIB, qm.PARTIEL_MIB) + hw.LIVE_MARGIN_MIB,
            qm.PLUG_MIB + hw.LIVE_MARGIN_MIB + qm.MARGE_HOTE_MIB,
        )
        self.assertLessEqual(qm.PLUG_MIB, qm.HOTPLUG_MIB)
        self.assertGreater(qm.TROP_HAUT_MIB, qm.HOTPLUG_MIB)


class LesEtapes(unittest.TestCase):
    def test_every_stage_has_its_function_and_dependencies(self):
        self.assertEqual(set(qm.FONCTIONS), set(qm.ETAPES))
        self.assertEqual(set(qm.DEPENDANCES), set(qm.ETAPES))
        self.assertEqual(set(qm.DESCRIPTION), set(qm.ETAPES))

    def test_a_stage_depends_only_on_earlier_ones(self):
        for rang, etape in enumerate(qm.ETAPES):
            for dep in qm.DEPENDANCES[etape]:
                with self.subTest(etape=etape, dep=dep):
                    self.assertLess(qm.ETAPES.index(dep), rang)

    def test_the_live_chain_the_form_and_the_flat_vm(self):
        """Les étapes à chaud se suivent : chacune part de l'état que la
        précédente laisse. Le formulaire, puis la VM aplatie, repartent
        d'une VM éteinte et ne demandent que le XML et les compteurs."""
        chaine = (
            "plug",
            "unplug-partial",
            "unplug-full",
            "balloon",
            "refusals",
            "reboot",
        )
        for avant, apres in zip(chaine, chaine[1:]):
            self.assertIn(avant, qm.DEPENDANCES[apres])
        self.assertEqual(qm.DEPENDANCES["form"], ("xml", "stats"))
        self.assertEqual(qm.DEPENDANCES["plat"], ("xml", "stats"))
        self.assertEqual(qm.ETAPES[-2:], ("form", "plat"))

    def test_a_failed_dependency_blocks(self):
        verdicts = {"deploy": "PASSED", "guest": "FAILED(guest-auto-online)"}
        self.assertEqual(qm.bloquee_par("stats", verdicts), ["guest"])
        self.assertEqual(qm.bloquee_par("xml", verdicts), [])
        self.assertEqual(qm.bloquee_par("plug", {"xml": "PASSED"}), ["stats"])

    def test_exit_code(self):
        ok = {"etape": "a", "verdict": "PASSED", "detail": ""}
        garde = {
            "etape": "cleanup",
            "verdict": "SKIPPED",
            "detail": "--garder",
        }
        saute = {"etape": "c", "verdict": "SKIPPED", "detail": "after a"}
        tombe = {"etape": "d", "verdict": "FAILED", "detail": "plug-current"}
        self.assertEqual(qm.code_sortie([ok, garde]), 0)
        self.assertEqual(qm.code_sortie([ok, saute]), 1)
        self.assertEqual(qm.code_sortie([ok, tombe]), 1)

    def test_the_verdict_names_the_check(self):
        lignes = qm.resume(
            [{"etape": "plug", "verdict": "FAILED", "detail": "plug-current",
              "duree_s": 12}]
        )  # fmt: skip
        self.assertIn("FAILED(plug-current)", lignes[1])
        self.assertIn("12.0s", lignes[1])

    def test_check_names_are_unique_in_the_source(self):
        """Un verdict nomme un contrôle : deux contrôles du même nom ne
        diraient plus lequel est tombé. Les noms à préfixe (f-string) se
        distinguent par leur préfixe, unique à chaque appel."""
        src = SCRIPT.read_text(encoding="utf-8")
        noms = re.findall(r'course\.controle\(\s*"([a-z-]+)"', src)
        doublons = {n for n in noms if noms.count(n) > 1}
        self.assertFalse(doublons, doublons)
        self.assertGreater(len(noms), 20)
        suffixes = {
            "brancher": ("plan", "run", "current", "requested", "memtotal"),
            "armer_stats": ("period", "reports"),
            "joindre": ("ssh",),
            "appliquer_formulaire": ("plan", "run"),
        }
        prefixes = []
        for fonction, fins in suffixes.items():
            appels = re.findall(rf'{fonction}\(\s*course,[^"]*?"([a-z-]+)"\s*\)', src)
            self.assertTrue(appels, fonction)
            prefixes += appels
            noms += [f"{p}-{fin}" for p in appels for fin in fins]
        self.assertEqual(len(prefixes), len(set(prefixes)), prefixes)
        doublons = {n for n in noms if noms.count(n) > 1}
        self.assertFalse(doublons, doublons)


class LesLectures(unittest.TestCase):
    def test_guest_memory_lines_among_ssh_warnings(self):
        texte = (
            "Warning: Permanently added '[x]' (ED25519) to known hosts.\n"
            "virtio_mem=bind uevent virtio5 unbind \n"
            "auto_online=online\n"
            "MemTotal:        1945600 kB\n"
        )
        lu = qm.lire_memoire_invite(texte)
        self.assertEqual(lu["auto_online"], "online")
        self.assertEqual(lu["memtotal_mib"], 1900)
        self.assertTrue(qm.pilote_lie(lu["virtio_mem"]))

    def test_a_driver_without_device_is_not_bound(self):
        lu = qm.lire_memoire_invite("virtio_mem=bind uevent unbind\n")
        self.assertFalse(qm.pilote_lie(lu["virtio_mem"]))
        vide = qm.lire_memoire_invite("")
        self.assertEqual(vide, {"virtio_mem": [], "auto_online": "", "memtotal_mib": 0})

    def test_the_guest_command_runs_here(self):
        """CMD_MEMOIRE_INVITE est du sh : joué sur cet hôte, il rend ses
        trois lignes et un MemTotal."""
        fini = subprocess.run(
            ["sh", "-c", qm.CMD_MEMOIRE_INVITE], capture_output=True, text=True
        )
        self.assertEqual(fini.returncode, 0, fini.stderr)
        self.assertIn("virtio_mem=", fini.stdout)
        self.assertIn("auto_online=", fini.stdout)
        self.assertGreater(qm.lire_memoire_invite(fini.stdout)["memtotal_mib"], 0)

    def test_the_paths_are_the_guest_tools_ones(self):
        from script.todo import system_swap

        self.assertIn(system_swap.CHEMIN_VIRTIO_MEM, qm.CMD_MEMOIRE_INVITE)
        self.assertIn(system_swap.CHEMIN_AUTO_ONLINE, qm.CMD_MEMOIRE_INVITE)
        self.assertNotIn("offline", qm.AUTO_ONLINE_UTILES)

    def test_boot_id_among_ssh_warnings(self):
        boot = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
        texte = f"{boot}\nWarning: Permanently added '[x]' to known hosts.\n"
        self.assertEqual(qm.lire_boot_id(texte), boot)
        self.assertEqual(qm.lire_boot_id("Warning: x\n"), "")

    def test_memtotal_follows_the_ram_less_the_reserve(self):
        self.assertTrue(qm.memtotal_conforme(4096 - 160, 4096, 160))
        self.assertTrue(qm.memtotal_conforme(4096 - 160 - 100, 4096, 160))
        self.assertFalse(qm.memtotal_conforme(3072 - 160, 4096, 160))

    def test_stats_that_predate_the_change_are_late(self):
        etat = hw.hw_state(xml_vm(2048, 2048, 3072))
        # 2 Gio branchés : l'invité a 5 Gio, « usable » à 4 Gio est récent.
        self.assertFalse(qm.en_retard(stats(3072, 4096, 4960), etat))
        self.assertTrue(qm.en_retard(stats(3072, 6000, 4960), etat))
        # Juste après le branchement, l'invité se voit encore 3 Gio.
        self.assertTrue(qm.en_retard(stats(3072, 1500, 2911), etat))
        debranche = hw.hw_state(xml_vm(0, 0, 2048))
        self.assertTrue(qm.en_retard(stats(2048, 2600), debranche))
        self.assertFalse(qm.en_retard(stats(2048, 1500), debranche))


class LeSuivi(unittest.TestCase):
    def _suivre(self, valeurs, cible):
        suite = iter(valeurs)
        dernier = {"v": None}

        def lire():
            dernier["v"] = next(suite, dernier["v"])
            return dernier["v"]

        return qm.suivre(lire, cible, dormir=lambda s: None)

    def test_it_reaches_the_target(self):
        self.assertEqual(self._suivre([0, 512, 1536, 2048], 2048), ("done", 2048))

    def test_one_leftover_block_counts_as_unplugged(self):
        self.assertEqual(self._suivre([1024, 2], 0), ("done", 2))

    def test_a_value_that_stops_moving_stalls(self):
        etat, dernier = self._suivre([0, 512], 2048)
        self.assertEqual((etat, dernier), ("stalled", 512))

    def test_an_unreadable_value(self):
        self.assertEqual(self._suivre([None], 2048)[0], "unreadable")

    def test_the_guest_driver_retry_is_waited_for(self):
        """Un débranchement resté court reprend au minuteur du pilote
        invité, 50 s plus tard : la borne de l'écran le dit bloqué, celle
        du virtio-mem attend la reprise."""
        valeurs = [2048] + [1024] * 51 + [0]
        self.assertEqual(self._suivre(valeurs, 0), ("stalled", 1024))
        suite = iter(valeurs)
        self.assertEqual(
            qm.suivre(
                lambda: next(suite, 0),
                0,
                dormir=lambda s: None,
                immobile_max=qm.IMMOBILE_VMEM_S,
            ),
            ("done", 0),
        )

    def test_the_longer_bound_still_stalls(self):
        suite = iter([2048, 1024])
        lus = []

        def lire():
            lus.append(next(suite, 1024))
            return lus[-1]

        etat = qm.suivre(
            lire, 0, dormir=lambda s: None, immobile_max=qm.IMMOBILE_VMEM_S
        )
        self.assertEqual(etat, ("stalled", 1024))
        self.assertEqual(len(lus), qm.IMMOBILE_VMEM_S + 2)

    def test_the_virtio_mem_follow_up_takes_the_driver_bound(self):
        self.assertGreater(qm.IMMOBILE_VMEM_S, 50)
        self.assertLess(qm.IMMOBILE_VMEM_S, hw.BALLOON_WAIT_MAX_S)
        vus = {}

        def faux_suivre(lire, cible, **k):
            vus.update(k, lu=lire(), cible=cible)
            return "done", cible

        course = SimpleNamespace(
            etat=lambda noter=True: {"vmem": {"current_mib": 1024}}
        )
        with mock.patch.object(qm, "suivre", faux_suivre):
            qm.suivre_courant(course, 1024)
        self.assertEqual(
            vus,
            {"immobile_max": qm.IMMOBILE_VMEM_S, "lu": 1024, "cible": 1024},
        )


class LeScenario(unittest.TestCase):
    """Chaque plan que la course attend, rejoué sur l'état qu'elle lira :
    l'oracle du test long et qemu_hardware disent la même chose."""

    def _vmem(self, p, demande, degonfle):
        self.assertTrue(p["ok"], p["reason"])
        self.assertEqual(p["follow"], "vmem")
        self.assertEqual(p["target_mib"], demande)
        self.assertEqual(
            qm.signature(p["cmds"], NOM),
            qm.signature_vmem(qm.RAM_MAX_MIB, demande, degonfle),
        )

    def test_plug_deflates_the_balloon_first(self):
        self.assertTrue(qm.degonfle_d_abord(qm.RAM_MIB, qm.RAM_MAX_MIB))
        self._vmem(plan(qm.PLUG_MIB, 0, 0, 2048, 1500), 2048, True)

    def test_partial_then_full_unplug(self):
        self.assertFalse(qm.degonfle_d_abord(3072, qm.RAM_MAX_MIB))
        self._vmem(plan(qm.PARTIEL_MIB, 2048, 2048, 3072, 4000, 3072), 1024, False)
        self._vmem(plan(qm.RAM_MAX_MIB, 1024, 1024, 3072, 3000, 3072), 0, False)

    def test_the_balloon_once_everything_left_but_one_block(self):
        p = plan(qm.BALLON_MIB, 0, 2, 3072, 2500, 3072)
        self.assertTrue(p["ok"], p["reason"])
        self.assertEqual(p["follow"], "balloon")
        self.assertEqual(
            qm.signature(p["cmds"], NOM), qm.signature_ballon(qm.BALLON_MIB)
        )

    def test_each_refusal_gives_the_reason_the_run_looks_for(self):
        for cible, cle, etat in (
            (qm.TROP_HAUT_MIB, "above the virtio-mem ceiling of the VM",
             (0, 2, 2048, 1500, 2048)),
            (qm.TROP_BAS_MIB, "below the memory the guest uses, plus a margin",
             (0, 2, 2048, 1500, 2048)),
            (qm.BALLON_MIB,
             "below the boot RAM while virtio-mem memory is plugged",
             (1024, 1024, 3072, 3000, 3072)),
        ):  # fmt: skip
            with self.subTest(cible=cible):
                p = plan(cible, *etat)
                self.assertFalse(p["ok"])
                self.assertEqual(p["cmds"], [])
                self.assertTrue(p["reason"].startswith(t(cle)), p["reason"])

    def test_the_plug_after_the_form(self):
        """Le virtio-mem reposé à FORM_RETOUR : 1 Gio, rien de demandé."""
        etat = hw.live_memory_state(
            hw.hw_state(xml_vm(0, 0, 3072, size=1024, maxmem=8192)),
            hw.hw_state(xml_vm(0, None, 3072, size=1024, maxmem=8192)),
        )
        p = hw.live_memory_plan(
            etat, stats(3072, 2500), qm.PARTIEL_MIB, 32768, MAINTENANT
        )
        self._vmem(p, 1024, False)

    def test_a_signature_refuses_another_domain(self):
        cmds = [["virsh", "--connect", qm.URI, "setmem", "autre", "1M"]]
        self.assertIsNone(qm.signature(cmds, NOM))
        self.assertIsNone(qm.signature([["sudo", "virsh"]], NOM))


class LeFormulaire(unittest.TestCase):
    """plan_formulaire sur la définition que la course lit, VM éteinte."""

    def test_raise_remove_readd(self):
        etat = hw.hw_state(xml_vm(1024, None, 3072))
        hausse = qm.plan_formulaire(etat, qm.FORM_HAUSSE)
        self.assertTrue(qm.plan_memoire_seule(hausse), hausse)
        cmds = " ".join(" ".join(e["cmd"]) for e in hausse)
        self.assertIn("maxMemory=8192", cmds)
        self.assertIn(f"target.size={8192 - qm.RAM_MAX_MIB}", cmds)

        retrait = qm.plan_formulaire(etat, qm.FORM_RETRAIT)
        self.assertTrue(qm.plan_memoire_seule(retrait), retrait)
        self.assertIn("--remove-device", retrait[0]["cmd"])

        sans = hw.hw_state(xml_vm(size=0, cur_mem=3072, maxmem=8192))
        retour = qm.plan_formulaire(sans, qm.FORM_RETOUR)
        self.assertTrue(qm.plan_memoire_seule(retour), retour)
        self.assertIn("--add-device", retour[-1]["cmd"])
        self.assertIn("target.size=1024", " ".join(retour[-1]["cmd"]))

    def test_a_skip_or_a_foreign_entry_fails(self):
        self.assertFalse(qm.plan_memoire_seule([]))
        self.assertFalse(qm.plan_memoire_seule([{"what": "x", "skip": "pourquoi"}]))
        self.assertFalse(
            qm.plan_memoire_seule(
                [{"what": "vCPU", "cmd": ["virt-xml", "d", "--define",
                                          "--vcpus", "4"]}]
            )
        )  # fmt: skip


class LaVmPlate(unittest.TestCase):
    """L'étape « plat » : la définition aplatie, puis les invites de la
    console répondues par repondeur, sur l'état que la course lira."""

    def _plate(self):
        # La définition comme « form » la laisse : 1 Gio de virtio-mem
        # reposé, maxMemory 8 Gio, currentMemory à la RAM de démarrage.
        xml = xml_vm(0, None, 3072, size=1024, maxmem=8192)
        return xml, qm.aplatir_xml(xml, qm.RAM_MAX_MIB, qm.RAM_MIB)

    def test_the_flat_definition_has_nothing_of_hotplug(self):
        xml, plat = self._plate()
        avant, etat = hw.hw_state(xml), hw.hw_state(plat)
        self.assertEqual(
            (etat["numa_cells"], etat["max_memory_mib"], etat["other_memdevs"]),
            (0, 0, 0),
        )
        self.assertIsNone(etat["vmem"])
        self.assertEqual(
            (etat["total_mem_mib"], etat["cur_mem_mib"]),
            (qm.RAM_MAX_MIB, qm.RAM_MIB),
        )
        for cle in ("name", "cpu", "vcpus", "arch", "balloon"):
            self.assertEqual(etat[cle], avant[cle], cle)

    def test_a_namespace_prefix_keeps_its_name(self):
        """Les métadonnées que virt-install écrit gardent leur préfixe : le
        fichier aplati se relit comme la définition dont il vient."""
        uri = "http://libosinfo.org/xmlns/libvirt/domain/1.0"
        meta = (
            f"<metadata><libosinfo:libosinfo xmlns:libosinfo='{uri}'>"
            "<libosinfo:os id='http://example.org/os/1'/>"
            "</libosinfo:libosinfo></metadata>"
        )
        xml = xml_vm(0, None).replace("</name>", "</name>" + meta)
        plat = qm.aplatir_xml(xml, qm.RAM_MAX_MIB, qm.RAM_MIB)
        self.assertIn("<libosinfo:os id=", plat)
        self.assertNotIn("ns0", plat)

    def test_the_prompts_ask_once_and_the_plan_takes_three_calls(self):
        _xml, plat = self._plate()
        etat = hw.hw_state(plat)
        journal = []
        voulu, vues = qm.invites_console(etat, qm.PLAT_HOTPLUG, journal.append)
        cle = t("RAM hotplug (virtio-mem)")
        posees = [v for v in vues if cle in v]
        self.assertEqual(len(posees), 1, vues)
        self.assertIn("[—]", posees[0])
        self.assertGreater(len(vues), 1)
        # Le journal tient chaque invite et la réponse qu'elle a reçue.
        self.assertTrue(
            any(cle in ligne and ligne.endswith(qm.PLAT_HOTPLUG) for ligne in journal),
            journal,
        )
        self.assertEqual(voulu["hotplug_ram"], hw.parse_ram(qm.PLAT_HOTPLUG))
        self.assertEqual(
            qm.args_virt_xml(hw.hw_plan(etat, voulu, ""), NOM),
            qm.plan_plat_attendu(qm.RAM_MAX_MIB, 4096, qm.VCPUS),
        )

    def test_the_responder_raises_past_its_bound(self):
        vues = []
        lire = qm.repondeur(vues, "RAM", "4G", borne=2)
        self.assertEqual((lire("vCPU : "), lire("RAM : ")), ("", "4G"))
        with self.assertRaisesRegex(qm.Echec, "plus de 2 invites.*vCPU"):
            lire("vCPU : ")

    def test_the_transcript_survives_a_raise(self):
        """Une invite de trop lève, et le journal garde ce qui a été posé
        avant elle."""
        _xml, plat = self._plate()
        borne_un = qm.repondeur

        def repondeur(vues, cle, reponse):
            return borne_un(vues, cle, reponse, borne=1)

        journal = []
        with (
            mock.patch.object(qm, "repondeur", repondeur),
            self.assertRaises(qm.Echec),
        ):
            qm.invites_console(hw.hw_state(plat), qm.PLAT_HOTPLUG, journal.append)
        self.assertTrue(journal)


class LaCourse(unittest.TestCase):
    def _course(self):
        dossier = tempfile.mkdtemp(prefix="qemu-mem-course-")
        self.addCleanup(shutil.rmtree, dossier, True)
        args = SimpleNamespace(dry_run=False, garder=False)
        return qm.Course(
            args,
            os.path.join(dossier, "j.log"),
            os.path.join(dossier, "r.json"),
            "20260101-000000",
        )

    def test_a_repeated_read_leaves_one_line(self):
        course = self._course()
        with (
            mock.patch.object(
                qm.subprocess,
                "run",
                lambda argv, **k: subprocess.CompletedProcess(argv, 0, "", ""),
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            course.lancer(["echo", "un"])
            for _ in range(5):
                course.lancer(["virsh", "dumpxml"], noter=False)
            self.assertEqual(len(course.lus), 1)
            course.lancer(["echo", "deux"])
            self.assertEqual(
                [c for c, _code, _s in course.lus],
                ["echo un", "virsh dumpxml", "echo deux"],
            )
            course.controle("essai", True)
        self.assertEqual(course.lus, [])

    def test_a_missing_command_and_a_timeout_do_not_raise(self):
        course = self._course()

        def absent(argv, **k):
            raise FileNotFoundError(argv[0])

        def lent(argv, **k):
            raise subprocess.TimeoutExpired(argv, 1)

        with mock.patch.object(qm.subprocess, "run", absent):
            self.assertEqual(course.lancer(["x"])[0], 127)
        with mock.patch.object(qm.subprocess, "run", lent):
            self.assertEqual(course.lancer(["x"])[0], 124)

    def test_plan_commands_get_the_prefix_and_the_system_path(self):
        course = self._course()
        course.virsh_prefixe = ["sudo", "-n"]
        vus = []

        def faux(argv, **k):
            vus.append((argv, k.get("env") or {}))
            return subprocess.CompletedProcess(argv, 0, "", "")

        with mock.patch.object(qm.subprocess, "run", faux):
            self.assertTrue(course.executer_tout([["virt-xml", "d"]]))
        argv, env = vus[0]
        self.assertEqual(argv, ["sudo", "-n", "virt-xml", "d"])
        venv = os.environ.get("VIRTUAL_ENV")
        if venv:
            self.assertNotIn(venv, env["PATH"].split(os.pathsep))

    def test_the_first_failure_stops_the_plan(self):
        course = self._course()
        vus = []

        def faux(argv, **k):
            vus.append(argv)
            return subprocess.CompletedProcess(argv, 1, "", "")

        with mock.patch.object(qm.subprocess, "run", faux):
            self.assertFalse(course.executer_tout([["a"], ["b"]]))
        self.assertEqual(vus, [["a"]])
        self.assertFalse(course.executer_tout([]))


class LePlan(unittest.TestCase):
    def setUp(self):
        self.maison = tempfile.mkdtemp(prefix="qemu-mem-maison-")
        self.addCleanup(shutil.rmtree, self.maison, True)

    def test_dry_run_creates_nothing(self):
        code, sortie, appels = _mener("--dry-run", maison=self.maison)
        self.assertEqual(code, 0)
        self.assertEqual(appels, [])
        for etape in qm.ETAPES:
            self.assertIn(etape, sortie)
        self.assertIn(f"--hotplug-memory {qm.HOTPLUG_MIB}", sortie)
        self.assertIn("--version 13", sortie)
        self.assertIn("update-memory-device --requested-size 2048M", sortie)
        self.assertIn("numa.cell0.memory=3072", sortie)
        self.assertIn("maxMemory=4096,maxMemory.slots=1", sortie)
        self.assertIn("rien n'a été créé", sortie)
        rapports = list(Path(self.maison, ".erplibre/longtest").glob("*.json"))
        self.assertEqual(len(rapports), 1)
        self.assertTrue(rapports[0].name.endswith("-dryrun.json"))
        rapport = json.loads(rapports[0].read_text())
        self.assertTrue(rapport["dry_run"])
        self.assertEqual(rapport["outil"], qm.OUTIL)
        self.assertEqual(rapport["etages"], [])

    def test_a_refused_host_touches_nothing(self):
        with mock.patch.object(qm, "prerequis", lambda c: ["/dev/kvm absent"]):
            code, sortie, appels = _mener(maison=self.maison)
        self.assertEqual(code, 1)
        self.assertEqual(appels, [])
        self.assertIn("rien n'a été touché", sortie)


class LeDefaire(unittest.TestCase):
    def setUp(self):
        self.maison = tempfile.mkdtemp(prefix="qemu-mem-defaire-")
        self.addCleanup(shutil.rmtree, self.maison, True)
        self.dossier = Path(self.maison, ".erplibre/longtest")
        self.dossier.mkdir(parents=True)

    def _rapport(self, nom, **champs):
        rapport = {"outil": qm.OUTIL, "dry_run": False, "pid": None}
        rapport["etages"] = []
        rapport.update(champs)
        (self.dossier / nom).write_text(json.dumps(rapport))
        return rapport

    def test_the_newest_report_with_something_left_is_chosen(self):
        self._rapport(
            "qemu-mem-20260101-000000.json",
            etages=[{"nom": "qemu-mem-debian-13-a", "uuid": "u-1"}],
        )
        self._rapport("qemu-mem-20260102-000000.json")  # tout défait
        self._rapport(
            "qemu-mem-20260103-000000-dryrun.json",
            dry_run=True,
            etages=[{"nom": "x", "uuid": "u"}],
        )
        self._rapport(
            "qemu-mem-20260104-000000.json",
            outil="autre",
            etages=[{"nom": "y", "uuid": "u"}],
        )
        chemin, rapport = qm.dernier_rapport_a_defaire(str(self.dossier))
        self.assertTrue(chemin.endswith("qemu-mem-20260101-000000.json"))
        self.assertEqual(rapport["etages"][0]["nom"], "qemu-mem-debian-13-a")

    def test_a_live_run_is_left_alone(self):
        self._rapport(
            "qemu-mem-20260101-000000.json",
            pid=4242,
            etages=[{"nom": "qemu-mem-debian-13-b", "uuid": "u"}],
        )
        with mock.patch.object(qm, "descente_vivante", lambda pid: True):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(
                    qm.dernier_rapport_a_defaire(str(self.dossier)), ("", {})
                )

    def test_dry_run_lists_and_touches_nothing(self):
        self._rapport(
            "qemu-mem-20260101-000000.json",
            etages=[{"nom": "qemu-mem-debian-13-c", "uuid": "u-2"}],
        )
        code, sortie, appels = _mener("--detruire", "--dry-run", maison=self.maison)
        self.assertEqual(code, 0)
        self.assertEqual(appels, [])
        self.assertIn("qemu-mem-debian-13-c (u-2)", sortie)
        self.assertIn("rien ne sera défait", sortie)

    def test_nothing_to_undo(self):
        code, sortie, appels = _mener("--detruire", maison=self.maison)
        self.assertEqual(code, 0)
        self.assertEqual(appels, [])
        self.assertIn("rien à faire", sortie)

    def test_only_a_yes_in_capitals_undoes(self):
        self._rapport(
            "qemu-mem-20260101-000000.json",
            etages=[{"nom": "qemu-mem-debian-13-d", "uuid": "u-3"}],
        )
        with mock.patch("builtins.input", lambda *a: "oui"):
            code, sortie, appels = _mener("--detruire", maison=self.maison)
        self.assertEqual(code, 1)
        self.assertEqual(appels, [])
        self.assertIn("annulé", sortie)

    def test_the_undo_goes_by_uuid_and_drops_the_alias(self):
        vus = []
        rapport = {
            "etages": [{"nom": "qemu-mem-debian-13-e", "uuid": "u-4", "alias": "a"}]
        }
        with (
            mock.patch.object(
                qm,
                "detruire_etage1",
                lambda j, nom, attendu=None: vus.append((nom, attendu)) or True,
            ),
            mock.patch.object(
                qm, "retirer_alias", lambda r, j, b: vus.append(("alias", b))
            ),
        ):
            debout = qm.defaire(rapport, lambda: None, None)
        self.assertEqual(debout, [])
        self.assertEqual(vus, [("qemu-mem-debian-13-e", "u-4"), ("alias", qm.NOM_BASE)])
        self.assertEqual(rapport["etages"], [])
        self.assertFalse(qm.a_defaire(rapport))


class LeJetonDeSudo(unittest.TestCase):
    """Le défaire et l'UUID lisent libvirt par « sudo -n » ; les étapes,
    elles, peuvent tourner sans sudo assez longtemps pour que le jeton
    expire. Il est renouvelé juste avant chacune de ces lectures."""

    def _course(self, garder=False):
        dossier = tempfile.mkdtemp(prefix="qemu-mem-jeton-")
        self.addCleanup(shutil.rmtree, dossier, True)
        args = SimpleNamespace(dry_run=False, garder=garder)
        course = qm.Course(
            args,
            os.path.join(dossier, "j.log"),
            os.path.join(dossier, "r.json"),
            "20260101-000000",
        )
        course.dire = lambda *a, **k: None
        return course

    def _nettoyer(self, course):
        ordre = []
        with (
            mock.patch.object(
                qm, "rafraichir_sudo", lambda j: ordre.append("sudo") or True
            ),
            mock.patch.object(
                qm,
                "defaire",
                lambda r, e, j: ordre.append("defaire") or [],
            ),
            mock.patch.object(
                qm.Descente,
                "uuid_libvirt",
                staticmethod(lambda nom: ordre.append("uuid") or ""),
            ),
        ):
            qm.nettoyer(course)
        return ordre

    def test_the_cleanup_renews_the_token_before_undoing(self):
        course = self._course()
        self.assertEqual(self._nettoyer(course), ["sudo", "defaire", "uuid"])
        self.assertEqual(course.rapport["etapes"][-1]["verdict"], "PASSED")

    def test_kept_vm_asks_nothing_of_sudo(self):
        course = self._course(garder=True)
        self.assertEqual(self._nettoyer(course), [])

    def test_the_deploy_renews_the_token_before_reading_the_uuid(self):
        course = self._course()
        ordre = []

        def uuid(nom):
            ordre.append("uuid")
            return "u-5" if "deploy" in ordre else ""

        with (
            mock.patch.object(
                qm, "rafraichir_sudo", lambda j: ordre.append("sudo") or True
            ),
            mock.patch.object(qm.Descente, "uuid_libvirt", staticmethod(uuid)),
            mock.patch.object(
                qm.subprocess,
                "run",
                lambda argv, **k: (
                    ordre.append("deploy") or subprocess.CompletedProcess(argv, 0)
                ),
            ),
            mock.patch.object(qm, "cle_publique", lambda: ""),
            mock.patch.object(qm, "drapeaux_cache", lambda: []),
            mock.patch.object(qm, "joindre", lambda c, p: None),
        ):
            qm.etape_deploy(course)
        # Le nom libre, le nom au rapport, la création, puis l'UUID.
        self.assertEqual(ordre, ["uuid", "uuid", "deploy", "sudo", "uuid"])
        self.assertEqual(course.rapport["etages"][0]["uuid"], "u-5")


class LInscription(unittest.TestCase):
    def test_it_is_executable(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))

    def test_the_lock_and_the_undo_know_it(self):
        from script.todo.longtest_menu import SCRIPTS_DEFAISABLES

        self.assertIn("qemu_memory.py", descente.SCRIPTS)
        self.assertIn("qemu_memory.py", SCRIPTS_DEFAISABLES)

    def test_the_menu_dispatches_plan_and_run(self):
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        vus = []
        todo.fill_help_info = lambda choix: ""
        todo._longtest_run = lambda nom, args="", demander=None: vus.append((nom, args))
        with mock.patch(
            "script.todo.longtest_menu.click.prompt",
            side_effect=["15", "16", "0"],
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                todo.prompt_execute_longtest()
        self.assertEqual(vus, [("qemu_memory.py", "--dry-run"), ("qemu_memory.py", "")])

    def test_every_label_is_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        for cle in (
            "Live memory, balloon and virtio-mem: plan only (dry-run)",
            "Live memory, balloon and virtio-mem: run it",
        ):
            with self.subTest(cle=cle):
                self.assertTrue(TRANSLATIONS[cle].get("fr"))
                self.assertTrue(TRANSLATIONS[cle].get("en"))

    def test_the_refusal_keys_exist(self):
        """Les raisons que l'étape « refusals » cherche sont des clés de
        traduction : une clé renommée ferait échouer la course entière."""
        from script.todo.todo_i18n import TRANSLATIONS

        src = SCRIPT.read_text(encoding="utf-8")
        for cle in (
            "above the virtio-mem ceiling of the VM",
            "below the memory the guest uses, plus a margin",
            "below the boot RAM while virtio-mem memory is plugged",
        ):
            with self.subTest(cle=cle):
                self.assertIn(cle, TRANSLATIONS)
                self.assertIn(f'"{cle}"', src)


if __name__ == "__main__":
    unittest.main()
