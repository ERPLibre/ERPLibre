#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Chaque appel virt-install a son propre répertoire de cache.

virtinst écrit son journal de debug dans $XDG_CACHE_HOME/virt-manager et le
fait tourner à 1 Mio. Deux déploiements qui partagent ce répertoire se
disputent la rotation : le renommage de l'un échoue sur un fichier que
l'autre vient de déplacer, et le « Logging error » qui en résulte
s'intercale dans la sortie capturée de « virt-install --print-xml ».

Ce que ces tests gardent :

- deux appels simultanés reçoivent deux répertoires distincts, privés ;
- le répertoire part à la sortie du bloc, en silence quand Python le peut,
  par un « rm -rf » privilégié quand virt-install y a écrit sous sudo ;
- l'exception du bloc remonte intacte ;
- la sonde de firmware et virt_install passent chacun par ce répertoire et
  ne le laissent pas derrière eux.
"""

import io
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.argv = ["todo.py"]
from test.test_qemu_egl_fallback import DQ  # noqa: E402


class FauxRunner:
    """Retient (cmd, privileged, check, capture) sans rien lancer."""

    def __init__(self):
        self.dry_run = False
        self.use_sudo = False
        self.appels = []

    def run(
        self,
        cmd,
        *,
        privileged=False,
        libvirt=False,
        check=True,
        capture=False,
        echo=True,
    ):
        self.appels.append((list(cmd), privileged, check, capture))
        return (0, "") if capture else None


def _dossier(env):
    """Le répertoire que pose le préfixe `env`, après vérification."""
    assert env[0] == "env", env
    xdg = next(v for v in env if v.startswith("XDG_CACHE_HOME="))
    home = next(v for v in env if v.startswith("HOME="))
    dossier = xdg.split("=", 1)[1]
    assert home == f"HOME={dossier}", (home, dossier)
    return Path(dossier)


class VirtinstEnv(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.racine = Path(self._tmp.name)
        patch = mock.patch.object(DQ, "VIRTINST_RACINE", str(self.racine))
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self._tmp.cleanup)
        self.runner = FauxRunner()

    def test_two_simultaneous_calls_get_distinct_private_directories(self):
        with DQ.virtinst_env(self.runner) as env_a:
            with DQ.virtinst_env(self.runner) as env_b:
                a, b = _dossier(env_a), _dossier(env_b)
                self.assertNotEqual(a, b)
                for d in (a, b):
                    self.assertEqual(self.racine, d.parent)
                    self.assertTrue(d.is_dir())
                    self.assertEqual(0o700, stat.S_IMODE(d.stat().st_mode))

    def test_the_directory_is_removed_silently_when_python_can(self):
        with DQ.virtinst_env(self.runner) as env:
            d = _dossier(env)
            (d / "virt-manager").mkdir()
            (d / "virt-manager" / "virt-install.log").write_text("x")
        self.assertFalse(d.exists())
        self.assertEqual([], self.runner.appels)

    def test_an_exception_is_re_raised_after_the_removal(self):
        with self.assertRaises(KeyboardInterrupt):
            with DQ.virtinst_env(self.runner) as env:
                d = _dossier(env)
                raise KeyboardInterrupt
        self.assertFalse(d.exists())

    def test_a_root_owned_directory_goes_through_a_privileged_rm(self):
        with mock.patch.object(
            DQ.shutil, "rmtree", side_effect=PermissionError(13, "refus")
        ):
            with DQ.virtinst_env(self.runner) as env:
                d = _dossier(env)
        self.assertEqual(
            [(["rm", "-rf", "--", str(d)], True, False, True)],
            self.runner.appels,
        )
        os.rmdir(d)

    def test_a_dead_terminal_neither_blocks_the_rm_nor_replaces_the_exit(self):
        """Un SIGHUP ferme le terminal : le « $ rm » affiché ne lève pas."""

        class TerminalMort(io.StringIO):
            def write(self, _texte):
                raise OSError(5, "Input/output error")

        class Affiche(FauxRunner):
            def run(self, cmd, **kw):
                print("  $ sudo " + " ".join(cmd))
                return super().run(cmd, **kw)

        runner = Affiche()
        stdout = sys.stdout
        with (
            mock.patch.object(
                DQ.shutil, "rmtree", side_effect=PermissionError(13, "refus")
            ),
            mock.patch.object(sys, "stdout", TerminalMort()),
            self.assertRaises(SystemExit) as cm,
        ):
            with DQ.virtinst_env(runner) as env:
                d = _dossier(env)
                raise SystemExit(129)
        self.assertEqual(129, cm.exception.code)
        self.assertEqual(["rm", "-rf", "--", str(d)], runner.appels[0][0])
        self.assertIs(stdout, sys.stdout)
        os.rmdir(d)

    def test_without_a_creatable_directory_the_prefix_keeps_only_the_path(self):
        with mock.patch.object(DQ, "VIRTINST_RACINE", str(self.racine / "absent")):
            with DQ.virtinst_env(self.runner) as env:
                self.assertEqual(["env", f"PATH={DQ.system_path()}"], env)
        self.assertEqual([], self.runner.appels)


class Appelants(unittest.TestCase):
    """La sonde et virt_install ouvrent chacun leur répertoire."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.racine = Path(self._tmp.name)
        patch = mock.patch.object(DQ, "VIRTINST_RACINE", str(self.racine))
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self._tmp.cleanup)

    def _env_de(self, cmd):
        i = cmd.index("env")
        return cmd[i : i + 4]

    def test_the_probe_print_xml_runs_in_its_own_directory(self):
        vus = []

        class Runner(FauxRunner):
            def run(self, cmd, **kw):
                if "--print-xml" in cmd:
                    d = _dossier(cmd[cmd.index("env") :])
                    vus.append((d, d.is_dir()))
                return super().run(cmd, **kw)

        with redirect_stdout(io.StringIO()):
            DQ.sonde_firmware("debian13", ["--boot", "uefi"], Runner())
        self.assertEqual(1, len(vus))
        d, existait = vus[0]
        self.assertTrue(existait)
        self.assertEqual(self.racine, d.parent)
        self.assertFalse(d.exists())

    def test_virt_install_runs_in_its_own_directory(self):
        vus = []
        env_de = self._env_de

        class Runner(FauxRunner):
            def run(self, cmd, **kw):
                if "virt-install" in cmd:
                    d = _dossier(env_de(cmd))
                    vus.append((d, d.is_dir()))
                return super().run(cmd, **kw)

        args = SimpleNamespace(
            name="vm-t",
            memory=1024,
            vcpus=1,
            arch="amd64",
            network="network=default",
            graphics="none",
            desktop=False,
            gpu="off",
            gpu_node=None,
            attach_console=False,
            bios=False,
        )
        with (
            mock.patch.object(DQ, "host_arch", return_value="amd64"),
            mock.patch.object(DQ, "kvm_available", return_value=True),
            redirect_stdout(io.StringIO()),
        ):
            DQ.virt_install(
                args,
                Path("/tmp/d.qcow2"),
                Path("/tmp/s.iso"),
                "debian13",
                Runner(),
            )
        self.assertEqual(1, len(vus))
        d, existait = vus[0]
        self.assertTrue(existait)
        self.assertEqual(self.racine, d.parent)
        self.assertFalse(d.exists())


if __name__ == "__main__":
    unittest.main()
