#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""virtio-mem : de la RAM branchée par blocs, VM allumée, au-delà de la RAM
de démarrage.

libvirt compte le périphérique DANS <memory> et, dès qu'une cellule NUMA
existe, recalcule <memory> comme la somme des cellules et des
périphériques. La RAM de démarrage, plafond du ballon, est alors la somme
des cellules.

Ce que ces tests gardent :

- hw_state lit la RAM de démarrage dans les cellules, et le périphérique
  avec ses unités (tailles en Mio, bloc en KiB) ;
- le formulaire matériel pose le périphérique en trois appels virt-xml
  (cellule, maxMemory, périphérique), le redimensionne ou le retire, et
  modifie la cellule plutôt que <memory> dès qu'elle existe ;
- une VM qu'il ne sait pas traiter reçoit une ligne « skip » expliquée, et
  une VM sans cellule ni périphérique garde le plan d'avant ;
- deploy_qemu.py n'écrit cellule, maxMemory et périphérique qu'avec
  --hotplug-memory au-dessus de la RAM de démarrage, et la commande sans
  lui reste identique ;
- le champ du formulaire de déploiement va jusqu'à --hotplug-memory, pour
  une VM x86_64 seulement ;
- l'état d'une VM allumée, live_memory_state, borne la vue vivante par la
  définition, RAM de démarrage comme taille du périphérique.

Les noms et les valeurs sont inventés.
"""

import asyncio
import contextlib
import importlib.util
import io
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import qemu_hardware as hw  # noqa: E402
from script.todo.deploy_form_lib import build_spec, hotplug_max  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

RACINE = Path(__file__).resolve().parents[1]

try:
    import textual  # noqa: F401

    TEXTUAL = True
except Exception:  # pragma: no cover - dépend de l'environnement
    TEXTUAL = False

NOM = "vm-essai-vmem"
VX = ["virt-xml", "--connect", "qemu:///system", NOM, "--define"]


def xml_vmem(
    cells_mib=8192,
    size=8192,
    requested=0,
    current=None,
    memory=None,
    cur_mem=None,
    vcpus=2,
    arch="x86_64",
    extra_mem="",
    cells=1,
    maxmem=None,
    balloon=True,
):
    """XML d'une VM à cellule(s) NUMA et virtio-mem, tailles en Mio.

    `size=0` : pas de virtio-mem ; `cells=0` : pas de cellule. <memory>
    vaut par défaut ce que libvirt écrit, cellules plus périphérique.
    """
    par_cellule = cells_mib // max(cells, 1)
    numa = ""
    if cells:
        numa = (
            "<cpu mode='host-passthrough'><numa>"
            + "".join(
                f"<cell id='{i}' cpus='{i}' memory='{par_cellule * 1024}' unit='KiB'/>"
                for i in range(cells)
            )
            + "</numa></cpu>"
        )
    total = memory if memory is not None else cells_mib + size
    cur = cur_mem if cur_mem is not None else cells_mib
    maxmem = cells_mib + size if maxmem is None else maxmem
    maximum = (
        f"<maxMemory slots='1' unit='KiB'>{maxmem * 1024}</maxMemory>" if maxmem else ""
    )
    dev = ""
    if size:
        courant = (
            f"<current unit='KiB'>{current * 1024}</current>"
            if current is not None
            else ""
        )
        dev = (
            "<memory model='virtio-mem'><target>"
            f"<size unit='KiB'>{size * 1024}</size>"
            "<node>0</node>"
            "<block unit='KiB'>2048</block>"
            f"<requested unit='KiB'>{requested * 1024}</requested>"
            f"{courant}</target><alias name='virtiomem0'/></memory>"
        )
    ballon = "<memballoon model='virtio'/>" if balloon else ""
    return (
        "<domain type='kvm'>"
        f"<name>{NOM}</name>"
        f"{maximum}"
        f"<memory unit='KiB'>{total * 1024}</memory>"
        f"<currentMemory unit='KiB'>{cur * 1024}</currentMemory>"
        f"<vcpu placement='static'>{vcpus}</vcpu>"
        f"<os><type arch='{arch}' machine='q35'>hvm</type></os>"
        f"{numa}"
        f"<devices>{dev}{extra_mem}{ballon}</devices>"
        "</domain>"
    )


def xml_plat(memory=8192, current=None, arch="x86_64", balloon=True):
    """XML d'une VM sans cellule ni périphérique mémoire."""
    return xml_vmem(
        cells_mib=memory,
        size=0,
        cells=0,
        maxmem=0,
        cur_mem=current,
        arch=arch,
        balloon=balloon,
    )


DIMM = (
    "<memory model='dimm'><target><size unit='KiB'>1048576</size>"
    "<node>0</node></target></memory>"
)


class LEtatSeLit(unittest.TestCase):
    def test_the_boot_ram_is_the_sum_of_the_cells(self):
        st = hw.hw_state(xml_vmem(cells_mib=8192, size=8192))
        self.assertEqual(16384, st["total_mem_mib"])
        self.assertEqual(8192, st["max_mem_mib"])
        self.assertEqual(1, st["numa_cells"])
        self.assertEqual(8192, st["numa_mib"])
        self.assertEqual(16384, st["max_memory_mib"])
        self.assertEqual(1, st["max_memory_slots"])
        self.assertEqual("x86_64", st["arch"])

    def test_the_device_is_read_with_its_units(self):
        vmem = hw.hw_state(xml_vmem(size=8192, requested=2048))["vmem"]
        self.assertEqual(8192, vmem["size_mib"])
        self.assertEqual(2048, vmem["requested_mib"])
        self.assertEqual(2048, vmem["block_kib"])
        self.assertEqual(0, vmem["node"])
        self.assertEqual("virtiomem0", vmem["alias"])

    def test_current_only_comes_from_the_live_xml(self):
        self.assertIsNone(hw.hw_state(xml_vmem())["vmem"]["current_mib"])
        vivant = hw.hw_state(xml_vmem(current=1024))
        self.assertEqual(1024, vivant["vmem"]["current_mib"])
        self.assertEqual(0, hw.hw_state(xml_vmem(current=0))["vmem"]["current_mib"])

    def test_a_live_growth_does_not_raise_the_ram(self):
        """« setmem --config » écrit currentMemory au-dessus de la RAM de
        démarrage ; lu brut, le formulaire proposerait de relever le
        plafond à chaque validation."""
        st = hw.hw_state(xml_vmem(cur_mem=12288))
        self.assertEqual(12288, st["cur_mem_mib"])
        self.assertEqual(8192, st["mem_mib"])

    def test_a_flat_vm_reads_as_before(self):
        st = hw.hw_state(xml_plat(8192, 4096))
        self.assertEqual((8192, 4096), (st["max_mem_mib"], st["mem_mib"]))
        self.assertEqual(0, st["numa_cells"])
        self.assertIsNone(st["vmem"])
        self.assertEqual(0, st["max_memory_mib"])

    def test_without_a_cell_devices_are_taken_out_of_memory(self):
        st = hw.hw_state(xml_vmem(cells=0, size=2048, memory=10240))
        self.assertEqual(8192, st["max_mem_mib"])

    def test_several_cells_and_other_devices_are_counted(self):
        st = hw.hw_state(xml_vmem(cells=2, extra_mem=DIMM))
        self.assertEqual(2, st["numa_cells"])
        self.assertEqual(8192, st["max_mem_mib"])
        self.assertEqual(1, st["other_memdevs"])
        self.assertEqual(8192, st["vmem"]["size_mib"])

    def test_alignment_to_the_block(self):
        self.assertEqual(1810, hw.vmem_align_up(1809))
        self.assertEqual(1808, hw.vmem_align_down(1809))
        self.assertEqual(0, hw.vmem_align_down(1))
        self.assertEqual(0, hw.vmem_align_up(-5))
        self.assertEqual(4096, hw.vmem_align_up(4095, 4096 * 1024))
        self.assertEqual("0", hw._cell_cpus(1))
        self.assertEqual("0-3", hw._cell_cpus(4))


class LePlanMemoire(unittest.TestCase):
    def _plan(self, doc, **want):
        return hw.hw_plan(hw.hw_state(doc), want)

    def _cmds(self, plan):
        return [e["cmd"][len(VX) :] for e in plan if "cmd" in e]

    def test_adding_to_a_flat_vm_takes_three_calls(self):
        plan = self._plan(xml_plat(8192), hotplug_ram=16384)
        self.assertEqual(
            [
                [
                    "--edit",
                    "--cpu",
                    "numa.cell0.id=0,numa.cell0.cpus=0-1"
                    ",numa.cell0.memory=8192,numa.cell0.unit=MiB",
                ],
                ["--edit", "--memory", "maxMemory=16384,maxMemory.slots=1"],
                [
                    "--add-device",
                    "--memdev",
                    "virtio-mem,target.node=0,target.size=8192"
                    ",target.block=2048,target.requested=0",
                ],
            ],
            self._cmds(plan),
        )
        self.assertTrue(all(e["cmd"][: len(VX)] == VX for e in plan))
        self.assertIn("virtio-mem : — → 16 Go", plan[-1]["what"])

    def test_a_ram_max_changed_in_the_same_form_comes_first(self):
        plan = self._plan(
            xml_plat(8192, 4096, balloon=False),
            ram=4096,
            max_ram=12288,
            hotplug_ram=32768,
            vcpus=4,
        )
        cmds = self._cmds(plan)
        self.assertEqual(
            ["--edit", "--memory", "memory=12288,currentMemory=4096"],
            cmds[1],
        )
        self.assertIn("numa.cell0.cpus=0-3", cmds[2][2])
        self.assertIn("numa.cell0.memory=12288", cmds[2][2])
        self.assertEqual("maxMemory=32768,maxMemory.slots=1", cmds[3][2])
        self.assertIn("target.size=20480", cmds[4][2])
        self.assertEqual(["--add-device", "--memballoon"], cmds[5][:2])

    def test_an_odd_gap_is_aligned_down(self):
        plan = self._plan(xml_plat(8192), hotplug_ram=8192 + 1025)
        self.assertIn("target.size=1024", self._cmds(plan)[-1][2])

    def test_resizing_up_raises_max_memory_first(self):
        plan = self._plan(xml_vmem(size=8192), hotplug_ram=24576)
        self.assertEqual(
            [
                ["--edit", "--memory", "maxMemory=24576"],
                [
                    "--edit",
                    "model=virtio-mem",
                    "--memdev",
                    "target.size=16384",
                ],
            ],
            self._cmds(plan),
        )
        self.assertIn("virtio-mem 16 Go → 24 Go (+8 Go → +16 Go)", plan[-1]["what"])

    def test_resizing_below_requested_lowers_it_in_kib(self):
        plan = self._plan(xml_vmem(size=8192, requested=6144), hotplug_ram=12288)
        self.assertEqual(
            [
                "--edit",
                "model=virtio-mem",
                "--memdev",
                "target.size=4096,target.requested=4194304",
            ],
            self._cmds(plan)[-1],
        )

    def test_zero_removes_the_device(self):
        plan = self._plan(xml_vmem(), hotplug_ram=0)
        self.assertEqual(
            [["--remove-device", "--memdev", "model=virtio-mem"]],
            self._cmds(plan),
        )
        self.assertEqual(hw.t("virtio-mem: removed"), plan[0]["what"])

    def test_a_device_without_a_cell_is_left_alone(self):
        """Retirer ou redimensionner passe par la cellule 0 : sans elle, le
        plan poserait un second périphérique. Ni retrait ni ajout."""
        doc = xml_vmem(cells=0, size=8192, memory=16384, maxmem=16384)
        for voulu in (0, 24576):
            with self.subTest(hotplug_ram=voulu):
                plan = self._plan(doc, hotplug_ram=voulu)
                self.assertEqual([], self._cmds(plan))
                self.assertEqual(hw.t("this VM has no NUMA cell"), plan[-1]["skip"])

    def test_a_shrinking_device_shows_its_size(self):
        """Une RAM max relevée et une portée gardée : la taille du
        périphérique baisse, et la ligne le dit."""
        plan = self._plan(xml_vmem(), max_ram=12288, hotplug_ram=16384)
        self.assertIn("target.size=4096", self._cmds(plan)[-1][-1])
        self.assertIn("(+8 Go → +4 Go)", plan[-1]["what"])

    def test_zero_without_a_device_does_nothing(self):
        self.assertEqual([], self._plan(xml_plat(8192), hotplug_ram=0))

    def test_not_above_the_max_is_a_skip(self):
        plan = self._plan(xml_plat(8192), hotplug_ram=8192)
        self.assertEqual(1, len(plan))
        self.assertNotIn("cmd", plan[0])
        self.assertIn(hw.t("not above the RAM max of the VM"), plan[0]["skip"])

    def test_the_same_value_changes_nothing(self):
        self.assertEqual([], self._plan(xml_vmem(), hotplug_ram=16384))
        self.assertEqual([], self._plan(xml_vmem(), hotplug_ram=None))

    def test_a_numa_ram_max_edits_the_cell_never_memory(self):
        plan = self._plan(xml_vmem(cur_mem=4096), ram=6144, max_ram=12288)
        cmds = self._cmds(plan)
        self.assertEqual(
            [
                ["--edit", "--memory", "maxMemory=20480"],
                [
                    "--edit",
                    "--cpu",
                    "numa.cell0.memory=12288,numa.cell0.unit=MiB",
                ],
                ["--edit", "--memory", "currentMemory=6144"],
            ],
            cmds,
        )
        self.assertFalse([c for c in cmds if c[-1].startswith("memory=")])

    def test_lowering_the_numa_ram_max_keeps_max_memory(self):
        plan = self._plan(xml_vmem(cur_mem=4096), max_ram=6144)
        self.assertEqual(
            [
                [
                    "--edit",
                    "--cpu",
                    "numa.cell0.memory=6144,numa.cell0.unit=MiB",
                ]
            ],
            self._cmds(plan),
        )

    def test_lowering_vcpus_on_a_numa_vm_edits_the_cell_first(self):
        plan = self._plan(xml_vmem(vcpus=4), vcpus=2)
        self.assertEqual(
            [
                ["--edit", "--cpu", "numa.cell0.cpus=0-1"],
                ["--edit", "--vcpus", "2"],
            ],
            self._cmds(plan),
        )

    def test_raising_vcpus_on_a_numa_vm_is_one_call(self):
        plan = self._plan(xml_vmem(vcpus=2), vcpus=4)
        self.assertEqual([["--edit", "--vcpus", "4"]], self._cmds(plan))

    def test_vms_it_cannot_handle_are_skipped_with_a_reason(self):
        cas = [
            (xml_vmem(cells=2, size=0), "this VM has several NUMA cells"),
            (
                xml_vmem(size=0, extra_mem=DIMM),
                "this VM has other memory devices",
            ),
            (
                xml_plat(8192, arch="aarch64"),
                "virtio-mem is offered for x86_64 VMs only",
            ),
        ]
        for doc, raison in cas:
            with self.subTest(raison=raison):
                plan = self._plan(doc, hotplug_ram=32768)
                self.assertEqual([], self._cmds(plan))
                self.assertEqual(hw.t(raison), plan[-1]["skip"])


class LIntention(unittest.TestCase):
    def test_build_want_reads_the_hotplug_field(self):
        st = hw.hw_state(xml_vmem())
        lire = lambda v: hw.build_want(st, "", "", 0, 0, hotplug_ram=v)  # noqa: E731
        self.assertIsNone(lire("")["hotplug_ram"])
        self.assertIsNone(lire("beaucoup")["hotplug_ram"])
        self.assertEqual(0, lire(" 0 ")["hotplug_ram"])
        self.assertEqual(32768, lire("32G")["hotplug_ram"])
        self.assertEqual(12000, lire("12000")["hotplug_ram"])

    def test_positional_callers_keep_the_device(self):
        st = hw.hw_state(xml_vmem())
        want = hw.build_want(st, None, None, False, False)
        self.assertIsNone(want["hotplug_ram"])
        self.assertEqual([], hw.hw_plan(st, want))

    def test_the_summary_names_the_reach(self):
        resume = hw.hw_summary(hw.hw_state(xml_vmem(requested=2048)))
        self.assertIn("virtio-mem → 16 Go (+2 Go)", resume)
        resume = hw.hw_summary(hw.hw_state(xml_vmem()))
        self.assertIn("virtio-mem → 16 Go", resume)
        self.assertNotIn("(+", resume)
        self.assertNotIn("virtio-mem", hw.hw_summary(hw.hw_state(xml_plat())))


class LesInvites(unittest.TestCase):
    def _want(self, doc, answers):
        todo = TODO.__new__(TODO)
        it = iter(answers)
        vus = []

        def lire(prompt=""):
            vus.append(prompt)
            return next(it, "")

        with (
            mock.patch("builtins.input", lire),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            want = todo._qemu_hw_prompts([hw.hw_state(doc)], "", ["network:default"])[
                NOM
            ]
        return want, vus

    def test_a_vm_with_a_device_is_asked_for_it(self):
        want, vus = self._want(xml_vmem(), ["", "", "24G"])
        self.assertTrue(any(hw.t("RAM hotplug (virtio-mem)") in v for v in vus), vus)
        self.assertEqual(24576, want["hotplug_ram"])

    def test_an_empty_answer_keeps_the_size_shown_in_brackets(self):
        """Les crochets disent la portée qu'une réponse vide garde : la
        taille du périphérique au-dessus de la RAM max saisie juste avant."""
        want, vus = self._want(xml_vmem(), ["", "8G", "12G", ""])
        invite = [v for v in vus if hw.t("RAM hotplug (virtio-mem)") in v]
        self.assertIn("[20 Go]", invite[0])
        self.assertIsNone(want["hotplug_ram"])
        plan = hw.hw_plan(hw.hw_state(xml_vmem()), want)
        self.assertFalse([e for e in plan if "--memdev" in e.get("cmd", [])])

    def test_a_flat_vm_is_asked_and_an_empty_answer_adds_nothing(self):
        want, vus = self._want(xml_plat(8192), ["", "", ""])
        invite = [v for v in vus if hw.t("RAM hotplug (virtio-mem)") in v]
        self.assertEqual(1, len(invite), vus)
        self.assertIn("[—]", invite[0])
        self.assertIsNone(want["hotplug_ram"])
        plan = hw.hw_plan(hw.hw_state(xml_plat(8192)), want)
        self.assertFalse([e for e in plan if "--memdev" in e.get("cmd", [])])

    def test_a_device_is_added_without_typing_the_ram_again(self):
        doc = xml_plat(8192)
        want, _vus = self._want(doc, ["", "", "12G"])
        self.assertEqual(12288, want["hotplug_ram"])
        cmds = [e["cmd"] for e in hw.hw_plan(hw.hw_state(doc), want) if e.get("cmd")]
        texte = [" ".join(c) for c in cmds]
        self.assertTrue(any("numa.cell0.memory=8192" in c for c in texte), texte)
        self.assertTrue(any("maxMemory=12288" in c for c in texte), texte)
        self.assertTrue(any("target.size=4096" in c for c in texte), texte)

    def test_an_aarch64_vm_is_never_asked(self):
        _want, vus = self._want(xml_plat(8192, arch="aarch64"), ["", "4G"])
        self.assertFalse(any("virtio-mem" in v for v in vus), vus)


@unittest.skipUnless(TEXTUAL, "Textual absent")
class LeFormulaire(unittest.IsolatedAsyncioTestCase):
    async def test_an_untouched_field_keeps_the_device_like_the_prompt(self):
        """Relever la RAM max sans toucher au champ garde le périphérique,
        comme une réponse vide à l'invite ; l'indication suit la RAM max."""
        from textual.widgets import Input

        app = hw.run_hardware_form([hw.hw_state(xml_vmem())], "", run_app=False)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            app.query_one("#maxram0", Input).value = "12G"
            await pilot.pause()
            self.assertEqual("20G", app.query_one("#hotram0", Input).placeholder)
            await pilot.press("ctrl+s")
            await pilot.pause()
        want = app.want[NOM]
        self.assertIsNone(want["hotplug_ram"])
        plan = hw.hw_plan(hw.hw_state(xml_vmem()), want)
        self.assertFalse([e for e in plan if "--memdev" in e.get("cmd", [])])

    async def test_the_field_is_filled_and_returned(self):
        from textual.widgets import Input

        app = hw.run_hardware_form(
            [
                hw.hw_state(xml_vmem()),
                dict(hw.hw_state(xml_plat()), name="vm-essai-plate"),
            ],
            "",
            run_app=False,
        )
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            champ = app.query_one("#hotram0", Input)
            self.assertEqual("", champ.value)
            self.assertEqual("16G", champ.placeholder)
            self.assertEqual("", app.query_one("#hotram1", Input).value)
            app.query_one("#hotram0", Input).value = "0"
            await pilot.press("ctrl+s")
            await pilot.pause()
        self.assertEqual(0, app.want[NOM]["hotplug_ram"])


def _deploy_qemu():
    path = RACINE / "script/qemu/deploy_qemu.py"
    spec = importlib.util.spec_from_file_location("deploy_qemu", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DQ = _deploy_qemu()


class DeployQemu(unittest.TestCase):
    def _args(self, **extra):
        base = dict(
            name="vm-a",
            memory=4096,
            vcpus=2,
            arch="amd64",
            network="network=default,model=virtio",
            graphics="none",
            desktop=False,
            gpu="off",
            gpu_node="",
            attach_console=False,
            bios=False,
        )
        base.update(extra)
        return SimpleNamespace(**base)

    def _cmd(self, args):
        lances = []

        class FauxRunner:
            dry_run = False
            use_sudo = False

            def run(
                self, cmd, *, privileged=False, libvirt=False, check=True, capture=False
            ):
                lances.append(list(cmd))
                return (0, "") if capture else None

        with (
            mock.patch.object(DQ, "host_arch", return_value="amd64"),
            mock.patch.object(DQ, "kvm_available", return_value=True),
            mock.patch.object(DQ, "os") as faux_os,
            # Un préfixe fixe : le vrai crée un répertoire au nom tiré au
            # hasard à chaque appel, et deux commandes ne se compareraient
            # plus octet pour octet.
            mock.patch.object(
                DQ,
                "virtinst_env",
                lambda _runner: contextlib.nullcontext(["env"]),
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            faux_os.getuid.return_value = 1000
            DQ.virt_install(
                args,
                Path("/tmp/d.qcow2"),
                Path("/tmp/s.iso"),
                "ubuntu26.04",
                FauxRunner(),
            )
        return lances[0]

    def _val(self, cmd, opt):
        return cmd[cmd.index(opt) + 1]

    def test_without_hotplug_the_command_is_unchanged(self):
        """Absent, None, égal à la RAM ou sous un bloc au-dessus : la même
        commande, octet pour octet."""
        base = self._cmd(self._args())
        for h in (None, 4096, 4097):
            with self.subTest(hotplug=h):
                self.assertEqual(base, self._cmd(self._args(hotplug_memory=h)))
        self.assertNotIn("--memdev", base)
        self.assertNotIn("--cpu", base)

    def test_with_hotplug_cell_max_memory_and_device(self):
        cmd = self._cmd(self._args(hotplug_memory=16384, vcpus=4))
        self.assertEqual(
            "memory=4096,currentMemory=4096,maxMemory=16384,maxMemory.slots=1",
            self._val(cmd, "--memory"),
        )
        self.assertEqual(
            "numa.cell0.id=0,numa.cell0.cpus=0-3"
            ",numa.cell0.memory=4096,numa.cell0.unit=MiB",
            self._val(cmd, "--cpu"),
        )
        self.assertEqual(
            "virtio-mem,target.node=0,target.size=12288"
            ",target.block=2048,target.requested=0",
            self._val(cmd, "--memdev"),
        )
        self.assertNotIn("--memballoon", cmd)
        self.assertEqual(1, cmd.count("--memory"))

    def test_with_the_balloon_max_too(self):
        cmd = self._cmd(self._args(max_memory=8192, hotplug_memory=24576, vcpus=1))
        self.assertEqual(
            "memory=8192,currentMemory=4096,maxMemory=24576,maxMemory.slots=1",
            self._val(cmd, "--memory"),
        )
        self.assertEqual("model=virtio", self._val(cmd, "--memballoon"))
        self.assertIn("numa.cell0.cpus=0,", self._val(cmd, "--cpu"))
        self.assertIn("numa.cell0.memory=8192,", self._val(cmd, "--cpu"))
        self.assertIn("target.size=16384,", self._val(cmd, "--memdev"))

    def test_an_odd_gap_is_aligned_down(self):
        self.assertEqual(1024, DQ.virtio_mem_size(4096, 4096 + 1025))
        self.assertEqual(0, DQ.virtio_mem_size(4096, 4097))
        self.assertEqual(0, DQ.virtio_mem_size(4096, None))
        args = DQ.memory_args(4096, None, 4096 + 1025, 2)
        self.assertIn("maxMemory=5120,", args[1])

    def test_memory_args_keep_their_old_forms(self):
        self.assertEqual(["--memory", "2048"], DQ.memory_args(2048))
        self.assertEqual(["--memory", "2048"], DQ.memory_args(2048, 1024))
        self.assertEqual(["--memory", "2048"], DQ.memory_args(2048, None, 2048, 4))

    def test_the_option_is_parsed_and_documented(self):
        p = DQ.build_parser()
        lu = p.parse_args(["--hotplug-memory", "32768"])
        self.assertEqual(32768, lu.hotplug_memory)
        self.assertIsNone(p.parse_args([]).hotplug_memory)
        aide = p.format_help()
        self.assertIn("--hotplug-memory", aide)
        self.assertIn("virtio-mem", aide)

    def _refus(self, *extra):
        res = subprocess.run(
            [
                sys.executable,
                str(RACINE / "script/qemu/deploy_qemu.py"),
                "--distro",
                "ubuntu",
                "--name",
                "vm-a",
                "--memory",
                "4096",
                *extra,
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(2, res.returncode, res.stdout + res.stderr)
        self.assertIn("--hotplug-memory", res.stderr)

    def test_below_the_boot_ram_is_an_argparse_error(self):
        self._refus("--hotplug-memory", "2048")
        self._refus("--max-memory", "8192", "--hotplug-memory", "6144")

    def test_a_non_x86_vm_is_an_argparse_error(self):
        self._refus("--arch", "arm64", "--hotplug-memory", "16384")


class LeChampDeDeploiement(unittest.TestCase):
    def test_the_field_is_validated_against_the_boot_ram(self):
        vms = [{"ram": 2048}, {"ram": 4096}]
        self.assertEqual((0, ""), hotplug_max("", vms))
        self.assertEqual((16384, ""), hotplug_max("16G", vms))
        self.assertEqual((4096, ""), hotplug_max("4096", vms))
        self.assertIn(
            hw.t("RAM hotplug (virtio-mem) is below the RAM max of a VM"),
            hotplug_max("2G", vms)[1],
        )
        self.assertEqual(
            hw.t("RAM hotplug (virtio-mem): unreadable value"),
            hotplug_max("beaucoup", vms)[1],
        )

    def test_the_desktop_floor_and_the_balloon_max_count(self):
        vms = [{"ram": 1024, "desktop": "gnome"}]
        self.assertTrue(hotplug_max("2G", vms, 4096)[1])
        self.assertEqual((8192, ""), hotplug_max("8G", vms, 4096))
        self.assertTrue(hotplug_max("6G", [{"ram": 1024}], 0, "", 8192)[1])
        self.assertEqual((8192, ""), hotplug_max("8G", [{"ram": 1024}], 0, "", 8192))

    def test_the_spec_carries_it(self):
        form = {
            "res_label": "x1",
            "ssh_key": "",
            "install": None,
            "add_ssh_config": True,
            "parallelism": 1,
        }
        self.assertEqual(0, build_spec([], [], form)["hotplug_ram"])
        form["hotplug_ram"] = 32768
        self.assertEqual(32768, build_spec([], [], form)["hotplug_ram"])

    def test_the_cli_asks_until_the_value_is_valid(self):
        todo = TODO.__new__(TODO)
        vms = [{"ram": 4096, "desktop": ""}]
        it = iter(["6G", "beaucoup", "32G"])
        with (
            mock.patch("builtins.input", lambda *a: next(it)),
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(32768, todo._qemu_ask_hotplug_ram(vms, "", max_ram=8192))
        self.assertIn(
            hw.t("RAM hotplug (virtio-mem) is below the RAM max of a VM"),
            out.getvalue(),
        )
        self.assertIn(
            hw.t("RAM hotplug (virtio-mem): unreadable value"),
            out.getvalue(),
        )

    def test_the_cli_empty_answer_means_none(self):
        todo = TODO.__new__(TODO)
        with (
            mock.patch("builtins.input", lambda *a: ""),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(0, todo._qemu_ask_hotplug_ram([{"ram": 4096}]))

    def _parts(self, hotplug=None, max_ram=None, ram=4096, arch="amd64"):
        todo = TODO.__new__(TODO)
        # L'empreinte du mot de passe est salée, et le cache dépend de
        # l'hôte : deux commandes ne se comparent qu'une fois les deux figés.
        todo._qemu_vm_password_hash = lambda spec: ""
        todo._qemu_cache_active = lambda: False
        vm = {
            "name": "vm-a",
            "distro": "ubuntu",
            "version": "24.04",
            "arch": arch,
            "ram": ram,
            "vcpus": 2,
            "disk": "20G",
            "desktop": "",
        }
        spec = {"vms": [vm], "install": None, "ssh_key": "", "vm_tools": ()}
        if hotplug is not None:
            spec["hotplug_ram"] = hotplug
        if max_ram is not None:
            spec["max_ram"] = max_ram
        return todo._qemu_deploy_parts_for(vm, spec, dry_run=True)

    def test_it_reaches_hotplug_memory(self):
        parts = self._parts(32768)
        self.assertEqual("32768", parts[parts.index("--hotplug-memory") + 1])

    def test_only_above_the_boot_ram(self):
        base = self._parts()
        self.assertNotIn("--hotplug-memory", base)
        self.assertEqual(base, self._parts(0))
        self.assertEqual(base, self._parts(4096))
        self.assertNotIn("--hotplug-memory", self._parts(8192, max_ram=8192))
        self.assertIn("--hotplug-memory", self._parts(16384, max_ram=8192))

    def test_only_for_amd64(self):
        self.assertNotIn("--hotplug-memory", self._parts(32768, arch="arm64"))

    def test_the_recap_says_where_it_applies(self):
        def vm(nom, arch):
            return {
                "name": nom,
                "distro": "ubuntu",
                "version": "24.04",
                "arch": arch,
                "ram": 4096,
                "vcpus": 2,
                "disk": "20G",
                "desktop": "",
            }

        todo = TODO.__new__(TODO)
        spec = {
            "vms": [vm("vm-a", "amd64"), vm("vm-b", "arm64")],
            "install": None,
            "add_ssh_config": False,
            "parallelism": 1,
            "max_ram": 8192,
            "hotplug_ram": 32768,
        }
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            todo._qemu_print_recap(spec, [])
        lignes = sortie.getvalue().splitlines()
        a = next(ligne for ligne in lignes if "vm-a" in ligne)
        b = next(ligne for ligne in lignes if "vm-b" in ligne)
        self.assertIn("4096Mo (max 8192, virtio-mem 32768)", a)
        self.assertIn("4096Mo (max 8192)", b)
        self.assertIn(hw.t("virtio-mem: x86_64 VMs only"), b)


@unittest.skipUnless(TEXTUAL, "Textual absent")
class LeChampDuFormulaireDeDeploiement(unittest.TestCase):
    def _monter(self, valeur, plafond=""):
        from textual.widgets import Input, SelectionList

        from script.todo.qemu_deploy_form import run_deploy_form

        todo = TODO.__new__(TODO)
        todo._qemu_list_domains = lambda: []
        todo._qemu_branch_list = lambda: ["develop", "master"]
        ctx = todo._qemu_form_context(todo._qemu_import_module())
        vu = {}

        async def scenario():
            app = run_deploy_form(ctx, run_app=False)
            async with app.run_test(size=(220, 70)) as pilote:
                await pilote.pause()
                liste = app.query_one(SelectionList)
                liste.select(liste.get_option_at_index(0).value)
                await pilote.pause()
                app.query_one("#f_max_ram", Input).value = plafond
                app.query_one("#f_hotplug_ram", Input).value = valeur
                await pilote.pause()
                vu["form"] = app._form_values()
                notes = []
                app.notify = lambda msg, **kw: notes.append(msg)
                app.action_deploy()
                vu["notes"] = notes
                vu["spec"] = app._result["spec"]

        asyncio.run(scenario())
        return vu

    def test_the_value_reaches_the_form_values(self):
        vu = self._monter("64G")
        self.assertEqual(65536, vu["form"]["hotplug_ram"])

    def test_below_the_balloon_max_blocks_the_deploy(self):
        vu = self._monter("16G", plafond="32G")
        self.assertIsNone(vu["spec"])
        self.assertTrue(
            any(
                hw.t("RAM hotplug (virtio-mem) is below the RAM max of a VM") in n
                for n in vu["notes"]
            ),
            vu["notes"],
        )


# MemTotal d'un invité à jour : sa RAM moins la réserve de son noyau.
RESERVE_NOYAU_MIB = 160


def stats_txt(actual=8192, usable=6144, available=None, last=10**10):
    """Sortie de « virsh dommemstat », tailles en Mio converties en KiB.

    `available` (MemTotal de l'invité) vaut par défaut « actual » moins la
    réserve du noyau : un rapport à jour d'une VM sans virtio-mem branché.
    """
    if available is None:
        available = actual - RESERVE_NOYAU_MIB
    return (
        f"actual {actual * 1024}\n"
        f"unused {usable * 1024}\n"
        f"available {available * 1024}\n"
        f"usable {usable * 1024}\n"
        f"last_update {last}\n"
    )


def virsh(*args):
    return ["virsh", "--connect", "qemu:///system", *args]


class LaRamAChaudParVirtioMem(unittest.TestCase):
    """live_memory_plan : RAM de démarrage 8 Go, virtio-mem de 8 Go."""

    def _plan(self, want, doc=None, host=32768, **stats):
        st = hw.hw_state(doc or xml_vmem(current=0))
        if "available" not in stats:
            # Un rapport à jour voit aussi la mémoire virtio-mem branchée.
            branche = (st.get("vmem") or {}).get("current_mib")
            total = hw.guest_ram_mib(
                stats.get("actual", 8192), st["max_mem_mib"], branche
            )
            stats["available"] = total - RESERVE_NOYAU_MIB
        releve = hw.parse_dommemstat(stats_txt(**stats))
        return hw.live_memory_plan(st, releve, want, host, now=10**10)

    def test_without_a_device_it_is_the_balloon_plan(self):
        plan = self._plan(6144, doc=xml_plat(16384, 4096), actual=4096, usable=3000)
        self.assertTrue(plan["ok"], plan["reason"])
        self.assertEqual(
            [virsh("setmem", NOM, "6144M", "--live", "--config")],
            plan["cmds"],
        )
        self.assertEqual(("balloon", 6144), (plan["follow"], plan["target_mib"]))

    def test_below_the_boot_ram_with_nothing_plugged_is_the_balloon(self):
        plan = self._plan(6144, actual=4096, usable=3000)
        self.assertTrue(plan["ok"], plan["reason"])
        self.assertEqual("balloon", plan["follow"])
        self.assertIn("setmem", plan["cmds"][0])

    def test_a_target_is_aligned_up_to_the_block(self):
        plan = self._plan(10001)
        self.assertTrue(plan["ok"], plan["reason"])
        # Deux appels : réunis, libvirt compare l'adresse du périphérique
        # en marche à celle, absente, de la définition, et refuse.
        self.assertEqual(
            [
                virsh(
                    "update-memory-device",
                    NOM,
                    "--requested-size",
                    "1810M",
                    portee,
                )
                for portee in ("--live", "--config")
            ],
            plan["cmds"],
        )
        self.assertEqual(("vmem", 1810), (plan["follow"], plan["target_mib"]))
        self.assertIn("→ 9,8 Go", plan["what"])
        self.assertIn("(virtio-mem 0 → 1,8 Go)", plan["what"])

    def test_an_inflated_balloon_is_deflated_first(self):
        plan = self._plan(10001, actual=4096, usable=3000)
        self.assertTrue(plan["ok"], plan["reason"])
        self.assertEqual(
            virsh("setmem", NOM, "8192M", "--live", "--config"),
            plan["cmds"][0],
        )
        self.assertEqual("update-memory-device", plan["cmds"][1][3])
        self.assertEqual("update-memory-device", plan["cmds"][2][3])
        self.assertEqual(3, len(plan["cmds"]))

    def test_above_the_device_is_refused_with_the_ceiling(self):
        plan = self._plan(20480)
        self.assertFalse(plan["ok"])
        self.assertFalse(plan["cmds"])
        self.assertIn(
            hw.t("above the virtio-mem ceiling of the VM") + " (16 Go)",
            plan["reason"],
        )

    def test_below_the_boot_ram_while_plugged_is_refused(self):
        doc = xml_vmem(requested=2048, current=2048)
        plan = self._plan(6144, doc=doc, actual=10240, usable=8000)
        self.assertFalse(plan["ok"])
        self.assertIn(
            hw.t("below the boot RAM while virtio-mem memory is plugged") + " (8 Go)",
            plan["reason"],
        )

    def test_a_block_the_guest_keeps_counts_as_unplugged(self):
        # Rien de demandé, un bloc de 2 Mio que l'invité ne libère pas : le
        # suivi s'arrête là, à la tolérance près, et le ballon prend le relais.
        doc = xml_vmem(requested=0, current=2)
        plan = self._plan(6144, doc=doc, actual=8192, usable=6144)
        self.assertTrue(plan["ok"], plan["reason"])
        self.assertEqual("balloon", plan["follow"])
        self.assertEqual(
            [virsh("setmem", NOM, "6144M", "--live", "--config")],
            plan["cmds"],
        )

    def test_a_larger_remainder_is_named_rather_than_blamed_on_the_ram(self):
        doc = xml_vmem(requested=0, current=64)
        plan = self._plan(6144, doc=doc, actual=8192, usable=6144)
        self.assertFalse(plan["ok"])
        self.assertFalse(plan["cmds"])
        self.assertIn(
            hw.t("the guest still holds virtio-mem memory it cannot unplug")
            + " (64 Mo)",
            plan["reason"],
        )
        self.assertNotIn(hw.t("first bring the RAM to it"), plan["reason"])

    def test_below_the_used_memory_plus_margin_is_refused(self):
        """actual 10240 (branché compris) - usable 1024 = 9216 occupés."""
        doc = xml_vmem(requested=2048, current=2048)
        plan = self._plan(9600, doc=doc, actual=10240, usable=1024)
        self.assertFalse(plan["ok"])
        self.assertIn(
            hw.t("below the memory the guest uses, plus a margin"),
            plan["reason"],
        )
        self.assertTrue(self._plan(9728, doc=doc, actual=10240, usable=1024)["ok"])

    def test_an_increase_the_host_cannot_cover_is_refused(self):
        """+8192 demandés, marge 512 : il faut 8704 disponibles."""
        self.assertFalse(self._plan(16384, host=8703)["ok"])
        self.assertTrue(self._plan(16384, host=8704)["ok"])

    def test_the_same_size_launches_nothing(self):
        doc = xml_vmem(requested=2048, current=2048)
        plan = self._plan(10240, doc=doc, actual=10240)
        self.assertFalse(plan["ok"])
        self.assertEqual(hw.t("Nothing to change."), plan["reason"])

    def test_a_decrease_warns_that_it_may_stop_short(self):
        doc = xml_vmem(requested=4096, current=4096)
        plan = self._plan(10240, doc=doc, actual=12288, usable=8000, host=0)
        self.assertTrue(plan["ok"], plan["reason"])
        self.assertIn(
            hw.t(
                "the guest unplugs only the memory blocks it can free:"
                " it may stop short"
            ),
            plan["warnings"],
        )
        self.assertEqual(2, len(plan["cmds"]))
        self.assertEqual("2048M", plan["cmds"][0][6])

    def test_a_lagging_report_is_measured_against_the_guest_total(self):
        """2 Go branchés sur 8 Go de démarrage : l'invité a 10 Go. Un
        « usable » de 9000 dépasse « actual » sans retard ; 12000 dépasse
        tout ce que l'invité a, le rapport précède le dernier changement."""
        doc = xml_vmem(requested=2048, current=2048)
        self.assertTrue(self._plan(9216, doc=doc, actual=8192, usable=9000)["ok"])
        plan = self._plan(9216, doc=doc, actual=8192, usable=12000)
        self.assertFalse(plan["ok"])
        self.assertIn(
            hw.t(
                "the guest statistics predate the last change:"
                " try again in a few seconds"
            ),
            plan["reason"],
        )

    def test_plugged_memory_is_not_a_balloon_to_deflate(self):
        """2 Go branchés, ballon plein (actual = 8 Go de démarrage) : QEMU ne
        compte pas la part virtio-mem dans « actual ». Une baisse ne débranche
        que le périphérique, sans « setmem », que libvirt refuserait au-dessus
        de la RAM de démarrage."""
        doc = xml_vmem(requested=2048, current=2048)
        plan = self._plan(9216, doc=doc, actual=8192, usable=7000)
        self.assertTrue(plan["ok"], plan["reason"])
        self.assertEqual(["update-memory-device"] * 2, [c[3] for c in plan["cmds"]])
        self.assertNotIn(hw.t("the balloon is deflated first"), plan["warnings"])
        self.assertIn("RAM 10 Go → 9 Go", plan["what"])

    def test_a_decrease_deflates_an_inflated_balloon_first(self):
        """4 Go branchés, ballon de 3 Go (actual 5120 sur 8 Go de démarrage) :
        sans le dégonfler, l'invité finirait vers 5,5 Go pour 8 Go occupés.
        « setmem » vise la RAM de démarrage, pas la cible : le ballon ne
        couvre qu'elle, et libvirt refuse plus haut."""
        doc = xml_vmem(requested=4096, current=4096)
        plan = self._plan(8704, doc=doc, actual=5120, usable=1024)
        self.assertTrue(plan["ok"], plan["reason"])
        self.assertEqual(
            [
                virsh("setmem", NOM, "8192M", "--live", "--config"),
                virsh(
                    "update-memory-device",
                    NOM,
                    "--requested-size",
                    "512M",
                    "--live",
                ),
                virsh(
                    "update-memory-device",
                    NOM,
                    "--requested-size",
                    "512M",
                    "--config",
                ),
            ],
            plan["cmds"],
        )
        self.assertIn(hw.t("the balloon is deflated first"), plan["warnings"])
        self.assertIn("RAM 9 Go → 8,5 Go", plan["what"])

    def test_deflating_before_a_decrease_needs_the_host(self):
        """Le pic à 12 Go part de 9 Go vus : 3 Go plus la marge."""
        doc = xml_vmem(requested=4096, current=4096)
        lance = lambda host: self._plan(  # noqa: E731
            8704, doc=doc, actual=5120, usable=1024, host=host
        )
        self.assertFalse(lance(3583)["ok"])
        self.assertIn(hw.t("the host lacks available memory"), lance(3583)["reason"])
        self.assertTrue(lance(3584)["ok"])

    def test_guest_ram_counts_plugged_memory_once(self):
        self.assertEqual(10240, hw.guest_ram_mib(10240, 8192, 2048))
        self.assertEqual(10240, hw.guest_ram_mib(8192, 8192, 2048))
        self.assertEqual(4096, hw.guest_ram_mib(4096, 8192, 0))


class LEtatVivant(unittest.TestCase):
    """live_memory_state : la vue vivante bornée par la définition."""

    def test_the_lower_boot_ram_and_device_size_win(self):
        vivant = hw.hw_state(xml_vmem(size=8192, requested=1024, current=1024))
        defini = hw.hw_state(xml_vmem(cells_mib=6144, size=4096))
        etat = hw.live_memory_state(vivant, defini)
        self.assertEqual(6144, etat["max_mem_mib"])
        self.assertEqual(4096, etat["vmem"]["size_mib"])
        self.assertEqual(1024, etat["vmem"]["requested_mib"])
        self.assertEqual(1024, etat["vmem"]["current_mib"])
        self.assertEqual(NOM, etat["name"])

    def test_a_definition_that_grew_does_not_raise_the_live_view(self):
        vivant = hw.hw_state(xml_vmem(cells_mib=4096, size=2048, current=0))
        defini = hw.hw_state(xml_vmem(cells_mib=8192, size=8192))
        etat = hw.live_memory_state(vivant, defini)
        self.assertEqual(4096, etat["max_mem_mib"])
        self.assertEqual(2048, etat["vmem"]["size_mib"])

    def test_a_device_missing_from_either_view_is_none(self):
        avec = hw.hw_state(xml_vmem(current=0))
        sans = hw.hw_state(xml_plat(8192))
        self.assertIsNone(hw.live_memory_state(avec, sans)["vmem"])
        self.assertIsNone(hw.live_memory_state(sans, avec)["vmem"])

    def test_an_unreadable_definition_keeps_the_live_ceiling(self):
        vivant = hw.hw_state(xml_vmem(cells_mib=4096, current=0))
        etat = hw.live_memory_state(vivant, hw.hw_state(""))
        self.assertEqual(4096, etat["max_mem_mib"])
        self.assertIsNone(etat["vmem"])

    def test_the_inputs_are_left_untouched(self):
        vivant = hw.hw_state(xml_vmem(size=8192, current=0))
        defini = hw.hw_state(xml_vmem(cells_mib=4096, size=2048))
        avant = (dict(vivant), dict(vivant["vmem"]), dict(defini))
        hw.live_memory_state(vivant, defini)
        self.assertEqual(avant, (vivant, vivant["vmem"], defini))

    def test_it_feeds_the_live_plan(self):
        """La définition réduite borne le plafond que le plan refuse."""
        vivant = hw.hw_state(xml_vmem(size=8192, current=0))
        defini = hw.hw_state(xml_vmem(size=2048))
        etat = hw.live_memory_state(vivant, defini)
        releve = hw.parse_dommemstat(stats_txt(actual=8192, usable=6144))
        plan = hw.live_memory_plan(etat, releve, 12288, 32768, now=10**10)
        self.assertFalse(plan["ok"])
        self.assertTrue(
            plan["reason"].startswith(hw.t("above the virtio-mem ceiling of the VM"))
        )


class LeMenuAChaudVirtioMem(unittest.TestCase):
    """_qemu_balloon_live sur une VM à virtio-mem : ce qui se lance, et le
    suivi du <current> lu dans le XML vivant."""

    def _todo(self, courants, actual=4096, rc=0):
        todo = TODO.__new__(TODO)
        todo._qemu_domstate = lambda name: "running"
        suite = iter(courants)
        dernier = {"v": courants[0]}

        def dump(name, inactive=True):
            if inactive:
                return xml_vmem()
            dernier["v"] = next(suite, dernier["v"])
            return xml_vmem(current=dernier["v"])

        todo._qemu_dumpxml = dump
        todo._qemu_dommemstat_raw = lambda name: stats_txt(actual=actual, usable=3000)
        todo._qemu_host_mem_available = lambda: 32768
        todo.launched = []
        todo.execute = mock.Mock()

        def lance(cmd, **kw):
            todo.launched.append(cmd)
            return rc

        todo.execute.exec_command_live = lance
        return todo

    def _run(self, todo, answers):
        it = iter(answers)
        out = io.StringIO()
        with (
            mock.patch("builtins.input", lambda *a: next(it, "")),
            mock.patch("script.todo.qemu_manage.time.sleep"),
            mock.patch("script.todo.qemu_manage.time.time", return_value=10**10),
            contextlib.redirect_stdout(out),
        ):
            todo._qemu_balloon_live([NOM])
        return out.getvalue()

    def test_both_commands_are_shown_then_run_on_one_yes(self):
        todo = self._todo([0, 0, 1024, 2048])
        out = self._run(todo, ["10G", "o"])
        self.assertEqual(3, out.count(hw.t("Will execute:")))
        self.assertEqual(3, len(todo.launched))
        self.assertIn("setmem", todo.launched[0])
        self.assertIn("8192M --live --config", todo.launched[0])
        self.assertIn("--requested-size 2048M --live", todo.launched[1])
        self.assertIn("--requested-size 2048M --config", todo.launched[2])
        self.assertIn(hw.t("virtio-mem now at:") + " 2 Go", out)
        self.assertIn("virtio-mem 0/8 Go", out)
        self.assertEqual(1, out.count("⚠"))
        self.assertIn(hw.t("the balloon is deflated first"), out)

    def test_a_failed_first_command_stops_the_second(self):
        todo = self._todo([0], rc=1)
        out = self._run(todo, ["10G", "o"])
        self.assertEqual(1, len(todo.launched))
        self.assertIn(hw.t("Command failed."), out)
        self.assertNotIn(hw.t("virtio-mem now at:"), out)

    def test_no_means_nothing_runs(self):
        todo = self._todo([0])
        self._run(todo, ["10G", "n"])
        self.assertEqual([], todo.launched)

    def test_a_guest_that_plugs_nothing_gets_the_driver_hint(self):
        todo = self._todo([0], actual=8192)
        out = self._run(todo, ["10G", "o"])
        self.assertEqual(2, len(todo.launched))
        self.assertIn(
            hw.t(
                "the guest plugged nothing: is its virtio_mem driver loaded"
                " (Linux 5.8 or later)?"
            ),
            out,
        )

    def test_a_shrink_that_stops_short_says_why(self):
        todo = TODO.__new__(TODO)
        todo._qemu_dumpxml = lambda name, inactive=True: xml_vmem(
            requested=1024, current=3072
        )
        out = io.StringIO()
        with (
            mock.patch("script.todo.qemu_manage.time.sleep"),
            contextlib.redirect_stdout(out),
        ):
            todo._qemu_vmem_follow(NOM, 1024, 4096)
        self.assertIn(
            hw.t(
                "the guest stopped short: memory blocks still in use cannot"
                " be unplugged"
            ),
            out.getvalue(),
        )


if __name__ == "__main__":
    unittest.main()
