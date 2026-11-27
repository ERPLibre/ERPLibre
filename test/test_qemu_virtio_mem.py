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
  une VM sans cellule ni périphérique garde le plan d'avant.

Les noms et les valeurs sont inventés.
"""

import contextlib
import io
import sys
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import qemu_hardware as hw  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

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
                f"<cell id='{i}' cpus='{i}' memory='{par_cellule * 1024}'"
                " unit='KiB'/>"
                for i in range(cells)
            )
            + "</numa></cpu>"
        )
    total = memory if memory is not None else cells_mib + size
    cur = cur_mem if cur_mem is not None else cells_mib
    maxmem = cells_mib + size if maxmem is None else maxmem
    maximum = (
        f"<maxMemory slots='1' unit='KiB'>{maxmem * 1024}</maxMemory>"
        if maxmem
        else ""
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
        self.assertEqual(
            0, hw.hw_state(xml_vmem(current=0))["vmem"]["current_mib"]
        )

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
        self.assertIn(
            "virtio-mem 16 Go → 24 Go (+8 Go → +16 Go)", plan[-1]["what"]
        )

    def test_resizing_below_requested_lowers_it_in_kib(self):
        plan = self._plan(
            xml_vmem(size=8192, requested=6144), hotplug_ram=12288
        )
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
                self.assertEqual(
                    hw.t("this VM has no NUMA cell"), plan[-1]["skip"]
                )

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
            want = todo._qemu_hw_prompts(
                [hw.hw_state(doc)], "", ["network:default"]
            )[NOM]
        return want, vus

    def test_a_vm_with_a_device_is_asked_for_it(self):
        want, vus = self._want(xml_vmem(), ["", "", "24G"])
        self.assertTrue(
            any(hw.t("RAM hotplug (virtio-mem)") in v for v in vus), vus
        )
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

    def test_an_untouched_flat_vm_is_not_asked(self):
        want, vus = self._want(xml_plat(8192), ["", ""])
        self.assertFalse(any("virtio-mem" in v for v in vus), vus)
        self.assertIsNone(want["hotplug_ram"])

    def test_an_aarch64_vm_is_never_asked(self):
        _want, vus = self._want(xml_plat(8192, arch="aarch64"), ["", "4G"])
        self.assertFalse(any("virtio-mem" in v for v in vus), vus)


@unittest.skipUnless(TEXTUAL, "Textual absent")
class LeFormulaire(unittest.IsolatedAsyncioTestCase):
    async def test_an_untouched_field_keeps_the_device_like_the_prompt(self):
        """Relever la RAM max sans toucher au champ garde le périphérique,
        comme une réponse vide à l'invite ; l'indication suit la RAM max."""
        from textual.widgets import Input

        app = hw.run_hardware_form(
            [hw.hw_state(xml_vmem())], "", run_app=False
        )
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            app.query_one("#maxram0", Input).value = "12G"
            await pilot.pause()
            self.assertEqual(
                "20G", app.query_one("#hotram0", Input).placeholder
            )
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


if __name__ == "__main__":
    unittest.main()
