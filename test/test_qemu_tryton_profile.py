#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le profil Tryton des VM : son descripteur, sa commande, les systèmes
qu'il refuse, le hors-ligne, et ce que le déploiement en fait."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.argv = ["todo.py"]
RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.qemu import cache_offline  # noqa: E402
from script.todo import qemu_erp as erp  # noqa: E402
from script.todo.deploy_form_lib import motifs_hors_ligne  # noqa: E402
from script.todo.qemu_erp import tryton as tq  # noqa: E402
from script.todo.todo import TODO  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402
from script.tryton import install_native, lib_tryton  # noqa: E402

ODOO_18 = "make install_os && make install_odoo_18"
CMD = tq.install_cmd("8.0")


def spec(*vms, cmd=ODOO_18, offline=False, install=True):
    """Spec minimale : (nom, système, version, commande propre à la VM)."""
    return {
        "vms": [
            {
                "name": n,
                "distro": d,
                "version": v,
                "arch": "amd64",
                "install_cmd": c,
            }
            for n, d, v, c in vms
        ],
        "existing": [],
        "install": (
            {"branch": "develop", "cmd": cmd, "prod": False, "label": "x"}
            if install
            else None
        ),
        "offline": offline,
    }


class TestLeDescripteur(unittest.TestCase):
    def test_it_is_in_the_registry(self):
        self.assertIs(tq.APP, erp.get(erp.APP_TRYTON))
        self.assertEqual("tryton", erp.APP_TRYTON)
        self.assertEqual("Tryton", tq.APP.name)

    def test_it_listens_on_8000_behind_its_own_tunnel(self):
        self.assertEqual(
            (lib_tryton.DEFAULT_PORT, 18000),
            (tq.APP.port, tq.APP.tunnel_port),
        )
        self.assertTrue(tq.APP.guest_probe)

    def test_development_only_until_production_lands(self):
        self.assertTrue(tq.APP.dev_only)
        self.assertEqual(tq.PROD_NOTE, tq.APP.prod_note)
        self.assertEqual((), tq.APP.access_modes)

    def test_offline_is_accepted(self):
        self.assertIsNone(tq.APP.offline_refusal)

    def test_every_version_command_names_tryton(self):
        for v in tq.APP.versions():
            with self.subTest(v.key):
                self.assertIs(tq.APP, erp.app_for_cmd(v.cmd))
                self.assertEqual(
                    (erp.APP_TRYTON, v.key), erp.choice_for_cmd(v.cmd)
                )
        self.assertIs(erp.DEFAULT, erp.app_for_cmd(CMD + " && true"))

    def test_an_unreadable_pin_offers_no_version_and_says_so(self):
        tq._pins.cache_clear()
        self.addCleanup(tq._pins.cache_clear)
        erreur = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(tq, "RACINE", Path(tmp)),
            contextlib.redirect_stderr(erreur),
        ):
            self.assertEqual((), tq.APP.versions())
            self.assertEqual((), tq.APP.versions())
            self.assertEqual((), tq.offline_files())
        self.assertEqual(1, erreur.getvalue().count("Tryton"))

    def test_a_bad_series_is_left_out(self):
        tq._pins.cache_clear()
        self.addCleanup(tq._pins.cache_clear)
        data = json.loads(
            (RACINE / lib_tryton.PIN_JSON).read_text(encoding="utf-8")
        )
        data["series"]["9.9"] = {"trytond": "1.0.0"}
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "conf").mkdir()
            (Path(tmp) / lib_tryton.PIN_JSON).write_text(json.dumps(data))
            with (
                mock.patch.object(tq, "RACINE", Path(tmp)),
                contextlib.redirect_stderr(io.StringIO()) as erreur,
            ):
                cles = [v.key for v in tq.APP.versions()]
        self.assertEqual(["8.0"], cles)
        self.assertIn("9.9", erreur.getvalue())


class TestLaCommande(unittest.TestCase):
    def test_it_runs_the_installer_with_the_system_python(self):
        for piece in (
            "python3 -u script/tryton/install_native.py",
            f"--instance {tq.INSTANCE}",
            f"--port {tq.PORT}",
            "--series 8.0",
            "--yes",
        ):
            self.assertIn(piece, CMD)
        self.assertTrue(CMD.startswith("python3 -u "))

    def test_no_make_install_os_and_no_odoo(self):
        self.assertNotIn("make", CMD)
        self.assertNotIn("install_odoo", CMD)
        self.assertNotIn(".venv.erplibre", CMD)

    def test_it_ends_by_starting_the_instance(self):
        self.assertTrue(
            CMD.endswith(
                f"python3 script/tryton/run.py start --instance {tq.INSTANCE}"
            )
        )

    def test_no_password_travels(self):
        self.assertNotIn(lib_tryton.ENV_ADMIN_PASSWORD, CMD)
        self.assertNotIn("password", CMD.lower())

    def test_it_parses_as_shell(self):
        rc = subprocess.run(["bash", "-n", "-c", CMD]).returncode
        self.assertEqual(0, rc)

    def test_the_installer_accepts_its_arguments(self):
        # La commande du profil, rejouée par le parseur de l'installateur :
        # une option renommée d'un côté sans l'autre échoue ici.
        argv = CMD.split(" && ")[0].split()[3:]
        args = install_native.build_parser().parse_args(argv)
        self.assertEqual(
            (tq.INSTANCE, tq.PORT, "8.0", True),
            (args.instance, args.port, args.series, args.yes),
        )

    def test_the_instance_name_is_valid_for_the_installer(self):
        self.assertTrue(lib_tryton.valid_instance_name(tq.INSTANCE))


class TestLesSystemes(unittest.TestCase):
    def test_debian_13_and_ubuntu_24_04_and_later_pass(self):
        for d, v in (
            ("debian", "13"),
            ("ubuntu", "24.04"),
            ("ubuntu", "25.10"),
            ("ubuntu", "26.04"),
        ):
            with self.subTest(f"{d} {v}"):
                self.assertEqual("", tq.distro_refusal(d, v, "amd64"))

    def test_other_systems_are_refused_by_name(self):
        for d, v in (
            ("fedora", "44"),
            ("arch", "latest"),
            ("nixos", "25.11"),
            ("debian", "12"),
            ("ubuntu", "22.04"),
            ("almalinux", "9"),
            ("rocky", "10"),
            ("opensuse", "16.0"),
            ("proxmox", "9"),
        ):
            with self.subTest(f"{d} {v}"):
                raison = tq.distro_refusal(d, v, "amd64")
                self.assertIn(f"{d} {v}", raison)
                self.assertEqual(
                    t(lib_tryton.REFUSE_SYSTEM) % f"{d} {v}", raison
                )

    def test_another_architecture_is_refused(self):
        for arch in ("arm64", "s390x"):
            with self.subTest(arch):
                self.assertEqual(
                    t(lib_tryton.REFUSE_MACHINE) % arch,
                    tq.distro_refusal("debian", "13", arch),
                )

    def test_without_version_only_the_system_is_judged(self):
        self.assertEqual("", tq.distro_refusal("debian"))
        self.assertEqual("", tq.distro_refusal("ubuntu", "", ""))
        self.assertTrue(tq.distro_refusal("fedora"))
        self.assertTrue(tq.distro_refusal("debian", "", "arm64"))

    def test_every_catalogue_system_is_judged(self):
        # Chaque système du catalogue reçoit un verdict : offert seulement
        # pour Debian 13 et Ubuntu 24.04 et suivantes.
        mod = TODO.__new__(TODO)._qemu_import_module()
        offerts = set()
        for distro, (table, _defaut) in mod.DISTROS.items():
            for version in table:
                if not tq.distro_refusal(distro, version, "amd64"):
                    offerts.add((distro, version))
        self.assertTrue(offerts)
        self.assertTrue(all(d in ("debian", "ubuntu") for d, _v in offerts))
        self.assertIn(("debian", "13"), offerts)
        self.assertNotIn(("debian", "12"), offerts)


class TestLesRefus(unittest.TestCase):
    def test_a_supported_system_passes(self):
        s = spec(("a", "debian", "13", ""), cmd=CMD)
        self.assertEqual([], erp.install_refusals(s))

    def test_debian_12_is_refused_with_its_vm_name(self):
        s = spec(
            ("a", "ubuntu", "24.04", ""), ("b", "debian", "12", ""), cmd=CMD
        )
        self.assertEqual(
            [f"b: {t(lib_tryton.REFUSE_SYSTEM) % 'debian 12'}"],
            erp.install_refusals(s),
        )

    def test_a_per_vm_choice_counts(self):
        s = spec(("b", "fedora", "44", CMD))
        self.assertEqual(1, len(erp.install_refusals(s)))

    def test_odoo_on_debian_12_is_not_refused_here(self):
        s = spec(("b", "debian", "12", ""))
        self.assertEqual([], erp.install_refusals(s))

    def test_offline_is_not_refused(self):
        s = spec(("a", "debian", "13", ""), cmd=CMD, offline=True)
        self.assertEqual([], erp.install_refusals(s))

    def test_nothing_installed_nothing_refused(self):
        s = spec(("b", "fedora", "44", CMD), install=False)
        self.assertEqual([], erp.install_refusals(s))


class TestLeHorsLigne(unittest.TestCase):
    """Le pré-vol nomme les archives épinglées que le cache n'a jamais
    servies : sans elles, l'installation hors ligne s'arrête au premier
    téléchargement."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.journal = os.path.join(tmp.name, "acces.jsonl")
        for nom, valeur in (
            ("suites_absentes", []),
            ("composants_absents", []),
            ("manques_hors_ligne", []),
            ("miroirs_absents", []),
            ("journal", self.journal),
        ):
            patch = mock.patch.object(
                cache_offline, nom, lambda *a, _v=valeur, **k: _v
            )
            patch.start()
            self.addCleanup(patch.stop)

    def ecrit(self, urls):
        with open(self.journal, "w", encoding="utf-8") as fh:
            for url in urls:
                fh.write(json.dumps({"url": url, "outcome": "stored"}) + "\n")

    def urls_epinglees(self):
        pin = lib_tryton.read_pin(str(RACINE))
        return [
            pin["sao_url"],
            pin["uv_url"],
            pin["nvm_url"],
            "https://files.example/packages/ab/trytond-"
            f"{pin['trytond']}-py3-none-any.whl",
            # Le paquet que le pré-vol cherche toujours, hors de l'ERP.
            "http://m/pool/main/q/qemu/qemu-guest-agent_9_amd64.deb",
        ]

    def motifs(self, cmd):
        s = spec(("a", "debian", "13", ""), cmd=cmd, offline=True)
        return motifs_hors_ligne(s["vms"], s["install"])

    def test_the_fragments_are_those_of_the_pin(self):
        pin = lib_tryton.read_pin(str(RACINE))
        urls = self.urls_epinglees()
        for fragment in tq.offline_files():
            with self.subTest(fragment):
                self.assertTrue(any(fragment in u for u in urls))
        self.assertIn(f"tryton-sao-{pin['sao_version']}.tgz", urls[0])

    def test_an_empty_cache_names_the_tryton_archives(self):
        self.ecrit(self.urls_epinglees()[-1:])
        joints = " ".join(self.motifs(CMD))
        self.assertIn("tryton-sao-", joints)
        self.assertIn("nvm.sh", joints)
        self.assertIn(t("the cache has never served"), joints)
        self.assertIn("Tryton", joints)

    def test_a_cache_that_served_them_says_nothing(self):
        self.ecrit(self.urls_epinglees())
        self.assertEqual([], self.motifs(CMD))

    def test_an_odoo_spec_asks_for_no_tryton_archive(self):
        self.ecrit(self.urls_epinglees()[-1:])
        self.assertEqual([], self.motifs(ODOO_18))

    def test_without_install_block_nothing_is_judged(self):
        self.ecrit(self.urls_epinglees()[-1:])
        s = spec(("a", "debian", "13", ""), cmd=CMD, offline=True)
        self.assertEqual([], motifs_hors_ligne(s["vms"]))


class TestLeProfil(unittest.TestCase):
    def setUp(self):
        self.todo = TODO.__new__(TODO)

    def test_it_is_in_the_list(self):
        self.assertIn(
            (t(tq.PROFILE_LABEL) % "8.0", CMD),
            self.todo._qemu_install_profiles(),
        )

    def test_it_clones_erplibre_so_it_keeps_the_disk_margin(self):
        self.assertTrue(self.todo._qemu_installs_erplibre("develop", CMD))

    def test_production_never_applies(self):
        self.assertFalse(self.todo._qemu_effective_prod(True, CMD))

    def test_no_web_access_is_asked(self):
        with mock.patch("builtins.input") as demande:
            choix = self.todo._qemu_ask_access(CMD, ["debian"])
        demande.assert_not_called()
        self.assertEqual(erp.access.DIRECT, choix["access"])


class TestLaCommandeDistante(unittest.TestCase):
    def setUp(self):
        self.todo = TODO.__new__(TODO)

    def _cmd(self, prod):
        return self.todo._qemu_erplibre_remote_cmd("develop", CMD, prod)

    def test_it_runs_from_the_clone_in_home(self):
        cmd = self._cmd(prod=True)
        self.assertIn(f"cd ~/git/erplibre && {CMD}", cmd)
        self.assertNotIn("/opt/erplibre", cmd)

    def test_no_odoo_service_and_no_nginx(self):
        cmd = self._cmd(False)
        self.assertNotIn("erplibre.service", cmd)
        self.assertNotIn("nginx", cmd)

    def test_no_reboot_after(self):
        from script.todo import qemu_install_monitor as mon

        self.assertEqual("", mon.reboot_expected(self._cmd(False)))

    def test_it_parses_as_shell(self):
        for prod in (False, True):
            with self.subTest(prod=prod):
                rc = subprocess.run(
                    ["bash", "-n", "-c", self._cmd(prod)]
                ).returncode
                self.assertEqual(0, rc)


class TestLeGuide(unittest.TestCase):
    """Les arguments du guide de connexion d'une VM Tryton."""

    def test_a_tryton_vm_gets_its_guide_at_home(self):
        vm = {
            "name": "essai",
            "distro": "debian",
            "version": "13",
            "arch": "amd64",
            "vcpus": 2,
            "ram": 2048,
            "disk": "20G",
            "desktop": "",
            "branch": "",
            "install_cmd": "",
            "install_label": "",
        }
        s = {
            "vms": [vm],
            "existing": [],
            "ssh_key": "",
            "timezone": "",
            "desktop": "",
            "vm_tools": (),
            "python_provider": "",
            "app_store": "deb",
            "install": {
                "branch": "develop",
                "prod": True,
                "label": "x",
                "monitor": True,
                "cmd": CMD,
            },
            "monitor": True,
            "add_ssh_config": True,
            "parallelism": 1,
            "res_label": "x1",
        }
        parts = TODO.__new__(TODO)._qemu_deploy_parts_for(vm, s, dry_run=True)
        self.assertEqual("tryton", parts[parts.index("--app") + 1])
        self.assertEqual(
            "~/git/erplibre", parts[parts.index("--erplibre-dir") + 1]
        )
        self.assertNotIn("--erplibre-make", parts)
        self.assertNotIn("--web-access", parts)


class TestLesGardes(unittest.TestCase):
    def test_the_qemu_run_refuses_debian_12_before_anything(self):
        todo = TODO.__new__(TODO)
        todo._qemu_ensure_spec_ssh_key = mock.Mock(return_value=True)
        todo._qemu_deploie_spec = mock.Mock()
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            todo._qemu_run_spec(spec(("b", "debian", "12", ""), cmd=CMD))
        todo._qemu_ensure_spec_ssh_key.assert_not_called()
        todo._qemu_deploie_spec.assert_not_called()
        self.assertIn("b: ", sortie.getvalue())

    def test_a_valid_offline_spec_still_runs(self):
        todo = TODO.__new__(TODO)
        todo._qemu_ensure_spec_ssh_key = mock.Mock(return_value=True)
        todo._qemu_sans_internet = lambda _o: contextlib.nullcontext(False)
        todo._qemu_deploie_spec = mock.Mock()
        todo._qemu_run_spec(spec(("a", "debian", "13", ""), cmd=CMD))
        todo._qemu_deploie_spec.assert_called_once()


class TestLeManifeste(unittest.TestCase):
    def test_each_vm_names_its_app(self):
        from script.todo import qemu_install_monitor as mon

        vu = {}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        manifeste = Path(tmp.name) / "session.json"
        manifeste.write_text(json.dumps({"vms": []}))

        def lance(vms, branch, remote, **_kw):
            vu["vms"] = vms
            return str(manifeste)

        todo = TODO.__new__(TODO)
        todo._qemu_import_module = lambda: None
        meta = ("debian", "13", "amd64")
        with (
            mock.patch.object(mon, "launch_installs", lance),
            mock.patch.object(mon, "run_monitor", lambda m, **_k: None),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            todo._qemu_install_erplibre_monitored(
                ["a", "b"],
                "develop",
                {"a": "192.0.2.1", "b": "192.0.2.2"},
                {"a": CMD, "b": ODOO_18},
                meta={"a": meta, "b": meta},
            )
        par = {v["name"]: v for v in vu["vms"]}
        self.assertEqual("tryton", par["a"]["app"])
        self.assertNotIn("app", par["b"])
        self.assertNotIn("access", par["a"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
