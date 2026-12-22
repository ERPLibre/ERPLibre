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

    def test_production_is_offered_with_the_four_web_accesses(self):
        self.assertFalse(tq.APP.dev_only)
        self.assertIsNone(tq.APP.prod_note)
        self.assertEqual(erp.access.ALL_KEYS, tq.APP.access_modes)
        self.assertIs(tq.prod_cmd, tq.APP.prod_cmd)
        self.assertEqual(
            "--erp tryton --default_port_http 8000", tq.APP.nginx_site_args
        )
        self.assertEqual("/", tq.APP.nginx_probe_path)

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

    def test_production_applies(self):
        self.assertTrue(self.todo._qemu_effective_prod(True, CMD))
        self.assertFalse(self.todo._qemu_effective_prod(False, CMD))

    def test_web_access_is_asked_and_direct_names_port_8000(self):
        sortie = io.StringIO()
        with (
            mock.patch("builtins.input", return_value="") as demande,
            contextlib.redirect_stdout(sortie),
        ):
            choix = self.todo._qemu_ask_access(CMD, ["debian"])
        demande.assert_called_once()
        self.assertEqual(erp.access.SELF_SIGNED, choix["access"])
        direct = erp.access.mode_label(erp.access.get(erp.access.DIRECT), 8000)
        self.assertIn(direct, sortie.getvalue())
        self.assertNotIn(":8069", sortie.getvalue())


class TestLaCommandeDistante(unittest.TestCase):
    def setUp(self):
        self.todo = TODO.__new__(TODO)

    def _cmd(self, prod):
        return self.todo._qemu_erplibre_remote_cmd("develop", CMD, prod)

    def test_development_runs_from_the_clone_in_home(self):
        cmd = self._cmd(prod=False)
        self.assertIn(f"cd ~/git/erplibre && {CMD}", cmd)
        self.assertNotIn("/opt/erplibre", cmd)

    def test_production_runs_its_own_command_from_opt(self):
        cmd = self._cmd(prod=True)
        prod = tq.install_cmd("8.0", lib_tryton.WEB_DIRECT)
        self.assertIn(f"cd /opt/erplibre && {prod}", cmd)
        self.assertNotIn("erplibre.service", cmd)
        self.assertNotIn("nginx", cmd)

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

    def test_a_production_tryton_vm_gets_its_guide_in_opt(self):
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
            "/opt/erplibre", parts[parts.index("--erplibre-dir") + 1]
        )
        self.assertNotIn("--erplibre-make", parts)
        # Une spec sans clé « access » vaut l'accès direct.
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


class LeMinimumDeRam(unittest.TestCase):
    def test_tryton_declares_2_gb(self):
        self.assertEqual(2048, tq.APP.min_ram_mb)
        self.assertEqual(0, erp.get(erp.APP_ODOO).min_ram_mb)
        self.assertEqual(0, erp.get(erp.APP_DOLIBARR).min_ram_mb)

    def avec_ram(self, *vms, cmd=CMD, install=True):
        s = spec(*[v[:4] for v in vms], cmd=cmd, install=install)
        for vm, v in zip(s["vms"], vms):
            vm["ram"] = v[4]
        return s

    def test_a_small_tryton_vm_is_raised_and_said(self):
        s = self.avec_ram(("a", "debian", "13", "", 1024))
        relevees = erp.raise_app_ram(s)
        self.assertEqual([("a", 1024, 2048, "Tryton")], relevees)
        self.assertEqual(2048, s["vms"][0]["ram"])
        (note,) = erp.ram_notes(relevees)
        self.assertIn("1024", note)
        self.assertIn("2048", note)
        # Relevée, elle ne l'est plus une seconde fois.
        self.assertEqual([], erp.raise_app_ram(s))

    def test_a_bigger_vm_and_odoo_vms_are_kept(self):
        s = self.avec_ram(
            ("a", "debian", "13", "", 4096),
            ("b", "debian", "13", ODOO_18, 1024),
        )
        self.assertEqual([], erp.raise_app_ram(s))
        self.assertEqual([4096, 1024], [v["ram"] for v in s["vms"]])

    def test_a_per_vm_tryton_choice_counts(self):
        s = self.avec_ram(("a", "debian", "13", CMD, 1024), cmd=ODOO_18)
        self.assertEqual(1, len(erp.raise_app_ram(s)))

    def test_nothing_installed_nothing_raised(self):
        s = self.avec_ram(("a", "debian", "13", "", 1024), install=False)
        self.assertEqual([], erp.raise_app_ram(s))
        self.assertEqual(1024, s["vms"][0]["ram"])

    def test_the_deployment_raises_before_it_refuses(self):
        todo = TODO.__new__(TODO)
        s = self.avec_ram(("a", "debian", "13", "", 1024))
        s["vms"][0]["name"] = "a"
        sortie = io.StringIO()
        with (
            mock.patch.object(erp, "install_refusals", return_value=["x"]),
            contextlib.redirect_stdout(sortie),
        ):
            todo._qemu_run_spec(s)
        self.assertEqual(2048, s["vms"][0]["ram"])
        self.assertIn("2048", sortie.getvalue())


class LeVenvErplibre(unittest.TestCase):
    """Une VM Tryton n'a pas .venv.erplibre : les outils et la mise à jour
    qui en dépendent sont refusés, avec la raison."""

    def test_the_flags_of_each_erp(self):
        self.assertFalse(tq.APP.erplibre_venv)
        self.assertTrue(erp.get(erp.APP_ODOO).erplibre_venv)
        self.assertTrue(erp.get(erp.APP_DOLIBARR).erplibre_venv)

    def test_the_venv_tools_are_the_android_ones(self):
        todo = TODO.__new__(TODO)
        for outil in erp.VENV_TOOLS:
            self.assertIn(outil, todo._QEMU_VM_TOOLS)
        self.assertIn(
            ".venv.erplibre/bin/activate",
            todo._qemu_android_sdk_steps("~/git/erplibre"),
        )

    def test_mobile_on_a_tryton_vm_is_skipped_not_refused(self):
        """Une VM Tryton parmi des VM Odoo : les outils mobile et avd sont
        écartés d'elle seule, avec une note qui la nomme, et le parc entier
        se déploie."""
        s = spec(
            ("odoo-a", "ubuntu", "24.04", ""),
            ("tryton-b", "ubuntu", "24.04", CMD),
        )
        s["vm_tools"] = ("aidev", "mobile", "avd")
        self.assertEqual([], erp.install_refusals(s))
        (note,) = erp.tools_notes(s)
        self.assertEqual(
            "tryton-b: "
            + t("%s does not install ERPLibre's venv; tools skipped: %s")
            % ("Tryton", "mobile, avd"),
            note,
        )
        self.assertEqual([], erp.tools_notes({**s, "install": None}))

    def test_the_tryton_vm_gets_neither_the_tools_nor_their_disk(self):
        todo = TODO.__new__(TODO)
        todo._qemu_editor_pkg = lambda: ""
        outils = ("mobile", "avd")
        for cmd, attendus in ((ODOO_18, list(outils)), (CMD, [])):
            with self.subTest(cmd=cmd):
                self.assertEqual(
                    attendus,
                    todo._qemu_tools_for(
                        outils, "amd64", "", "ubuntu", install_cmd=cmd
                    ),
                )
        self.assertEqual(
            list(outils),
            todo._qemu_tools_for(outils, "amd64", "", "ubuntu"),
        )
        self.assertEqual(
            0,
            todo._qemu_tools_disk_gb(
                outils, "amd64", "", "ubuntu", install_cmd=CMD
            ),
        )
        note = t("%s does not install ERPLibre's venv; tools skipped: %s") % (
            "Tryton",
            "mobile",
        )
        tryton = todo._qemu_erplibre_remote_cmd(
            "develop", CMD, False, tools=["mobile"], distro="ubuntu"
        )
        self.assertTrue(tryton.startswith(f'set -e; echo "   ⚠ {note}"; '))
        self.assertNotIn(".venv.erplibre/bin/activate", tryton)
        self.assertEqual(
            tryton.replace(f'echo "   ⚠ {note}"; ', ""),
            todo._qemu_erplibre_remote_cmd(
                "develop", CMD, False, distro="ubuntu"
            ),
        )
        odoo = todo._qemu_erplibre_remote_cmd(
            "develop", ODOO_18, False, tools=["mobile"], distro="ubuntu"
        )
        self.assertIn(".venv.erplibre/bin/activate", odoo)
        self.assertNotIn(note, odoo)

    def test_mobile_on_an_odoo_vm_passes(self):
        s = spec(("a", "ubuntu", "24.04", ""))
        s["vm_tools"] = ("mobile", "avd")
        self.assertEqual([], erp.install_refusals(s))

    def test_other_tools_pass_on_a_tryton_vm(self):
        s = spec(("a", "debian", "13", ""), cmd=CMD)
        s["vm_tools"] = ("aidev", "forgejo")
        self.assertEqual([], erp.install_refusals(s))

    def test_the_git_update_is_refused_with_a_reason(self):
        raison = erp.action_refusal(tq.APP, "update", ["system", "git"])
        self.assertIn("git", raison)
        self.assertEqual("", erp.action_refusal(tq.APP, "update", ["system"]))
        dolibarr = erp.get(erp.APP_DOLIBARR)
        self.assertEqual(
            "", erp.action_refusal(dolibarr, "update", ["system", "git"])
        )


class LesDepotsHorsLigne(unittest.TestCase):
    """Le pré-vol hors ligne ne nomme les miroirs git absents que pour un
    parc qui clone les dépôts d'addons d'Odoo."""

    def setUp(self):
        for nom, valeur in (
            ("suites_absentes", []),
            ("composants_absents", []),
            ("manques_hors_ligne", []),
            ("paquets_absents", []),
            ("miroirs_absents", ["https://git.example/addons-inventes"]),
        ):
            patch = mock.patch.object(
                cache_offline, nom, lambda *a, _v=valeur, **k: _v
            )
            patch.start()
            self.addCleanup(patch.stop)

    def motifs(self, *vms, cmd):
        s = spec(*vms, cmd=cmd, offline=True)
        return " ".join(motifs_hors_ligne(s["vms"], s["install"]))

    def test_a_tryton_fleet_names_no_git_mirror(self):
        joints = self.motifs(("a", "debian", "13", ""), cmd=CMD)
        self.assertNotIn("addons-inventes", joints)

    def test_an_odoo_vm_still_names_them(self):
        joints = self.motifs(("a", "debian", "13", ""), cmd=ODOO_18)
        self.assertIn("addons-inventes", joints)

    def test_a_mixed_fleet_names_them(self):
        joints = self.motifs(
            ("a", "debian", "13", ""), ("b", "debian", "13", ODOO_18), cmd=CMD
        )
        self.assertIn("addons-inventes", joints)

    def test_the_flags_of_each_erp(self):
        self.assertTrue(erp.get(erp.APP_ODOO).clones_addons)
        self.assertFalse(erp.get(erp.APP_DOLIBARR).clones_addons)
        self.assertFalse(tq.APP.clones_addons)


class LaSerieHorsLigne(unittest.TestCase):
    """offline_files suit la série que la VM installe."""

    def test_the_vm_version_is_read_on_its_command(self):
        s = spec(("a", "debian", "13", ""), cmd=CMD)
        self.assertEqual("8.0", erp.vm_version(s["vms"][0], s["install"]))
        s = spec(("a", "debian", "13", ""), cmd="make autre-chose")
        self.assertEqual("", erp.vm_version(s["vms"][0], s["install"]))

    def test_an_unknown_series_asks_for_nothing(self):
        self.assertEqual((), tq.offline_files("0.9"))
        self.assertEqual(tq.offline_files(""), tq.offline_files("8.0"))

    def test_each_series_is_judged_with_its_own_files(self):
        from script.todo import deploy_form_lib

        vues = []

        def fichiers(version=""):
            vues.append(version)
            return ()

        app = erp.get(erp.APP_TRYTON)
        s = spec(("a", "debian", "13", ""), ("b", "debian", "13", ""), cmd=CMD)
        remplacant = erp.ErpApp(**{**app.__dict__, "offline_files": fichiers})
        with mock.patch.object(erp, "vm_app", lambda vm, install: remplacant):
            deploy_form_lib._archives_absentes(s["vms"], s["install"])
        self.assertEqual(["8.0"], vues)


if __name__ == "__main__":
    unittest.main(verbosity=2)
