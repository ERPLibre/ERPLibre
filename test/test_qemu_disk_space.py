#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Espace libre exigé avant la création du disque d'une VM.

Un disque hôte plein met en pause toutes les VM qui y écrivent : deploy_qemu
refuse de créer un disque quand le système de fichiers de --disk-dir a moins
que le seuil de libre. Ces tests gardent :

- l'ordre des sources du seuil (option, puis EL_QEMU_MIN_FREE_GIB, puis le
  défaut) et le refus d'une valeur illisible ;
- la lecture de l'espace libre : statvfs direct, ancêtre d'un répertoire
  absent, repli « df » sous sudo sur un refus, jamais à blanc ;
- le message, qui nomme le système de fichiers, le libre, le seuil et les
  deux moyens de le changer ;
- main() : arrêt avant l'invite du mot de passe, tout outil ou
  téléchargement, simple avertissement à blanc ;
- le lot du menu TODO : le seuil plus VM_INSTALLED_GIB par autre VM du lot,
  vérifié une fois avant de lancer le premier deploy_qemu.py.

Aucun statvfs réel ne décide : chaque test fixe l'espace libre lui-même.
"""

import importlib.util
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
DEPLOY = RACINE / "script/qemu/deploy_qemu.py"
sys.path.insert(0, str(RACINE))

_spec = importlib.util.spec_from_file_location("deploy_qemu", DEPLOY)
DQ = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(DQ)

VAR = DQ.MIN_FREE_ENV
GIB = DQ.GIB


def _sans_variable():
    env = {k: v for k, v in os.environ.items() if k != VAR}
    return mock.patch.dict(os.environ, env, clear=True)


def _statvfs(libre_octets):
    return mock.Mock(f_bavail=libre_octets // 4096, f_frsize=4096)


class FauxRunner:
    def __init__(self, use_sudo=True, dry_run=False, sortie=(0, "")):
        self.use_sudo = use_sudo
        self.dry_run = dry_run
        self.sortie = sortie
        self.appels = []

    def run(self, cmd, **kw):
        self.appels.append((cmd, kw))
        return self.sortie


class TestSeuil(unittest.TestCase):
    def test_default_without_option_or_variable(self):
        with _sans_variable():
            self.assertEqual(DQ.min_free_gib(None), 20.0)

    def test_variable_overrides_default(self):
        with mock.patch.dict(os.environ, {VAR: "35"}):
            self.assertEqual(DQ.min_free_gib(None), 35.0)

    def test_option_overrides_variable(self):
        with mock.patch.dict(os.environ, {VAR: "35"}):
            self.assertEqual(DQ.min_free_gib(5.0), 5.0)

    def test_zero_is_accepted(self):
        with mock.patch.dict(os.environ, {VAR: "0"}):
            self.assertEqual(DQ.min_free_gib(None), 0.0)

    def test_unreadable_value_stops_and_names_source(self):
        for valeur in ("beaucoup", "-3", "nan"):
            with self.subTest(valeur=valeur):
                with mock.patch.dict(os.environ, {VAR: valeur}):
                    with self.assertRaises(SystemExit) as ctx:
                        DQ.min_free_gib(None)
                self.assertIn(VAR, str(ctx.exception.code))
        with self.assertRaises(SystemExit) as ctx:
            DQ.min_free_gib(-1.0)
        self.assertIn("--min-free-disk", str(ctx.exception.code))


class TestEspaceLibre(unittest.TestCase):
    def test_statvfs_on_the_directory(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(DQ.os, "statvfs", return_value=_statvfs(8 * GIB)):
                montage, libre = DQ.espace_libre(Path(d), FauxRunner())
        self.assertEqual(libre, 8 * GIB)
        self.assertTrue(os.path.ismount(montage))

    def test_missing_directory_reads_first_existing_ancestor(self):
        with tempfile.TemporaryDirectory() as d:
            absent = Path(d) / "a" / "b"
            vus = []

            def statvfs(chemin):
                vus.append(Path(chemin))
                if not Path(chemin).exists():
                    raise FileNotFoundError(chemin)
                return _statvfs(GIB)

            with mock.patch.object(DQ.os, "statvfs", side_effect=statvfs):
                _m, libre = DQ.espace_libre(absent, FauxRunner())
        self.assertEqual(libre, GIB)
        self.assertEqual(vus[-1], Path(d))

    def test_permission_denied_falls_back_to_df_under_sudo(self):
        df = (
            "Filesystem 1-blocks Used Available Capacity Mounted on\n"
            f"/dev/vda1 100 50 {3 * GIB} 50% /srv/vm images\n"
        )
        runner = FauxRunner(sortie=(0, df))
        with mock.patch.object(DQ.os, "statvfs", side_effect=PermissionError):
            mesure = DQ.espace_libre(Path("/srv/vm images/pool"), runner)
        self.assertEqual(mesure, ("/srv/vm images", 3 * GIB))
        cmd, kw = runner.appels[0]
        self.assertEqual(cmd[:3], ["df", "-P", "-B1"])
        self.assertTrue(kw["privileged"])

    def test_dry_run_never_calls_sudo(self):
        runner = FauxRunner(dry_run=True)
        with mock.patch.object(DQ.os, "statvfs", side_effect=PermissionError):
            self.assertIsNone(DQ.espace_libre(Path("/x"), runner))
        self.assertEqual(runner.appels, [])

    def test_no_sudo_gives_unknown(self):
        runner = FauxRunner(use_sudo=False)
        with mock.patch.object(DQ.os, "statvfs", side_effect=PermissionError):
            self.assertIsNone(DQ.espace_libre(Path("/x"), runner))
        self.assertEqual(runner.appels, [])

    def test_df_failure_gives_unknown(self):
        runner = FauxRunner(sortie=(1, ""))
        with mock.patch.object(DQ.os, "statvfs", side_effect=PermissionError):
            self.assertIsNone(DQ.espace_libre(Path("/x"), runner))


class TestRefus(unittest.TestCase):
    def _refus(self, libre, seuil, recupere=0):
        with mock.patch.object(DQ, "espace_libre", return_value=("/var", libre)):
            return DQ.disk_space_refusal(
                Path("/var/lib/libvirt/images"), seuil, FauxRunner(), recupere
            )

    def test_enough_space_passes(self):
        self.assertEqual(self._refus(20 * GIB, 20), "")

    def test_too_little_space_says_everything(self):
        message = self._refus(int(4.5 * GIB), 20)
        self.assertIn("/var", message)
        self.assertIn("/var/lib/libvirt/images", message)
        self.assertIn("4.5 Gio", message)
        self.assertIn("20 Gio", message)
        self.assertIn("--min-free-disk", message)
        self.assertIn(VAR, message)
        self.assertIn("0 désactive", message)

    def test_zero_threshold_never_reads(self):
        with mock.patch.object(DQ, "espace_libre") as lecture:
            self.assertEqual(DQ.disk_space_refusal(Path("/x"), 0, FauxRunner()), "")
        lecture.assert_not_called()

    def test_unknown_space_does_not_block(self):
        with (
            mock.patch.object(DQ, "espace_libre", return_value=None),
            mock.patch("builtins.print") as sortie,
        ):
            self.assertEqual(DQ.disk_space_refusal(Path("/x"), 20, FauxRunner()), "")
        self.assertIn("illisible", sortie.call_args.args[0])

    def test_replaced_disk_counts_as_free(self):
        self.assertEqual(self._refus(10 * GIB, 20, recupere=12 * GIB), "")

    def test_recovered_only_with_force(self):
        with tempfile.NamedTemporaryFile() as f:
            f.write(b"x" * 8192)
            f.flush()
            self.assertEqual(DQ.octets_recuperes(Path(f.name), False), 0)
            self.assertGreater(DQ.octets_recuperes(Path(f.name), True), 0)
        self.assertEqual(DQ.octets_recuperes(Path("/absent/vm.qcow2"), True), 0)


class TestLot(unittest.TestCase):
    """Un lot de VM exige le seuil plus VM_INSTALLED_GIB par autre VM."""

    def _refus(self, libre, autres):
        with mock.patch.object(DQ, "espace_libre", return_value=("/var", libre)):
            return DQ.disk_space_refusal(
                Path("/var/lib/libvirt/images"), 20, FauxRunner(), autres_vms=autres
            )

    def test_each_other_vm_adds_its_installed_size(self):
        # 45 Gio libres : une VM passe, quatre ensemble rempliraient le disque.
        self.assertEqual(self._refus(45 * GIB, 0), "")
        self.assertEqual(self._refus(45 * GIB, 1), "")
        message = self._refus(45 * GIB, 3)
        requis = 20 + 3 * DQ.VM_INSTALLED_GIB
        self.assertIn("4 VM", message)
        self.assertIn(f"requis : {requis:g} Gio", message)
        self.assertIn("45.0 Gio", message)

    def test_zero_threshold_disables_the_batch_too(self):
        with mock.patch.object(DQ, "espace_libre") as lecture:
            refus = DQ.disk_space_refusal(Path("/x"), 0, FauxRunner(), autres_vms=9)
        self.assertEqual(refus, "")
        lecture.assert_not_called()


def _todo():
    sys.argv = ["todo.py"]
    from script.todo.todo import TODO

    todo = TODO.__new__(TODO)
    todo._qemu_import_module = lambda: DQ
    return todo


class TestLotMenu(unittest.TestCase):
    def test_single_vm_is_left_to_deploy_qemu(self):
        todo = _todo()
        todo._qemu_import_module = mock.Mock(side_effect=AssertionError)
        self.assertEqual(todo._qemu_lot_disk_refusal(1), "")

    def test_batch_measures_default_disk_dir_without_sudo(self):
        vus = []

        def lecture(directory, runner):
            vus.append((directory, runner.use_sudo, runner.dry_run))
            return ("/var", 45 * GIB)

        with _sans_variable(), mock.patch.object(DQ, "espace_libre", lecture):
            refus = _todo()._qemu_lot_disk_refusal(4)
        self.assertIn("espace disque insuffisant", refus)
        self.assertEqual(vus, [(DQ.DEFAULT_DISK_DIR, False, False)])

    def test_invalid_threshold_refuses_the_batch(self):
        with mock.patch.dict(os.environ, {VAR: "abc"}):
            self.assertIn(VAR, _todo()._qemu_lot_disk_refusal(2))

    def test_unreadable_module_does_not_block(self):
        todo = _todo()
        todo._qemu_import_module = mock.Mock(side_effect=RuntimeError)
        self.assertEqual(todo._qemu_lot_disk_refusal(4), "")

    def test_preview_warns_from_a_single_vm(self):
        todo = _todo()
        vus = []

        def refus(n, n_min=2):
            vus.append((n, n_min))
            return "Erreur : espace disque insuffisant"

        todo._qemu_lot_disk_refusal = refus
        todo._qemu_default_ssh_key = lambda: ""
        todo._qemu_deploy_parts_for = lambda vm, spec, dry_run=False: ["deploy"]
        with mock.patch("builtins.print") as sortie:
            todo._qemu_print_dry_run([{"name": "vm-a"}])
        self.assertEqual(vus, [(1, 1)])
        texte = " ".join(str(c.args[0]) for c in sortie.call_args_list if c.args)
        self.assertIn("⚠ Erreur : espace disque insuffisant", texte)

    def test_refused_batch_launches_no_deploy(self):
        todo = _todo()
        todo._qemu_lot_disk_refusal = lambda n: "Erreur : espace disque insuffisant"
        todo._qemu_deploy_jobs_cli = mock.Mock(side_effect=AssertionError)
        todo._qemu_deploy_jobs_tui = mock.Mock(side_effect=AssertionError)
        todo._qemu_resolve_ips = mock.Mock(side_effect=AssertionError)
        todo._ssh_private_key = lambda pub: ""
        todo._qemu_cache_active = lambda: False
        vm = {
            "distro": "debian",
            "version": "13",
            "arch": "amd64",
            "ram": 2048,
            "vcpus": 2,
            "disk": "20G",
        }
        spec = {
            "vms": [dict(vm, name="vm-a"), dict(vm, name="vm-b")],
            "existing": [],
            "install": None,
            "add_ssh_config": False,
            "parallelism": 2,
            "monitor": False,
            "ssh_key": "/k.pub",
        }
        with mock.patch("builtins.print") as sortie:
            bilan = todo._qemu_deploie_spec_corps(spec, False, "/session.json")
        todo._qemu_deploy_jobs_cli.assert_not_called()
        self.assertEqual(bilan["failed"], ["vm-a", "vm-b"])
        texte = " ".join(str(c.args[0]) for c in sortie.call_args_list if c.args)
        self.assertIn("espace disque insuffisant", texte)


class TestMain(unittest.TestCase):
    ARGV = ["deploy_qemu.py", "--distro", "debian", "--name", "essai-espace"]
    ARGV += ["--disk-dir", "/srv/essai-vm"]

    def _main(self, argv):
        with (
            _sans_variable(),
            mock.patch.object(sys, "argv", argv),
            mock.patch.object(sys, "stderr", io.StringIO()),
            mock.patch.object(DQ, "espace_libre", return_value=("/srv", 2 * GIB)),
            mock.patch.object(
                DQ, "ensure_tools", side_effect=AssertionError("ensure_tools")
            ) as outils,
            mock.patch.object(
                DQ, "image_candidates", return_value=["https://example.invalid/i.qcow2"]
            ),
        ):
            DQ.main()
        return outils

    def test_real_run_stops_before_tools(self):
        with self.assertRaises(SystemExit) as ctx:
            self._main(self.ARGV)
        self.assertIn("espace disque insuffisant", str(ctx.exception.code))

    def test_option_zero_lets_it_through(self):
        # Le seuil désactivé laisse main() aller jusqu'aux outils.
        with self.assertRaises(AssertionError):
            self._main(self.ARGV + ["--min-free-disk", "0"])

    def test_dry_run_only_warns(self):
        arret = AssertionError("après la vérification")
        with (
            mock.patch("builtins.print") as sortie,
            mock.patch.object(DQ, "Depot", side_effect=arret),
        ):
            with self.assertRaises(AssertionError) as ctx:
                self._main(self.ARGV + ["--dry-run"])
        self.assertIs(ctx.exception, arret)
        texte = " ".join(str(c.args[0]) for c in sortie.call_args_list if c.args)
        self.assertIn("[dry-run] Erreur : espace disque insuffisant", texte)

    def test_refusal_comes_before_the_password_prompt(self):
        with mock.patch.object(
            DQ, "resolve_password", side_effect=AssertionError("invite")
        ) as invite:
            with self.assertRaises(SystemExit):
                self._main(self.ARGV + ["--ask-password"])
        invite.assert_not_called()


if __name__ == "__main__":
    unittest.main()
