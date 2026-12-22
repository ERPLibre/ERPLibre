#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le profil ERPNext des VM : son descripteur, sa commande et ses
applications optionnelles, les systèmes qu'il refuse, le hors-ligne, et ce
que le déploiement en fait."""

import contextlib
import io
import itertools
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

from script.erpnext import install_native, lib_erpnext  # noqa: E402
from script.qemu import cache_offline  # noqa: E402
from script.todo import qemu_erp as erp  # noqa: E402
from script.todo.deploy_form_lib import motifs_hors_ligne  # noqa: E402
from script.todo.qemu_erp import access  # noqa: E402
from script.todo.qemu_erp import erpnext as en  # noqa: E402
from script.todo.todo import TODO  # noqa: E402
from script.todo.todo_i18n import TRANSLATIONS, t  # noqa: E402

ODOO_18 = "make install_os && make install_odoo_18"
CMD = en.install_cmd("16")
AVEC_CRM = en.install_cmd("16", apps=("crm",))
TOUTES = en.install_cmd("16", apps=lib_erpnext.OPTIONAL_APPS)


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
        self.assertIs(en.APP, erp.get(erp.APP_ERPNEXT))
        self.assertEqual("erpnext", erp.APP_ERPNEXT)
        self.assertEqual("ERPNext", en.APP.name)

    def test_it_listens_on_8000_behind_its_own_tunnel(self):
        self.assertEqual(
            (lib_erpnext.DEFAULT_PORT, 18800),
            (en.APP.port, en.APP.tunnel_port),
        )
        self.assertTrue(en.APP.guest_probe)

    def test_production_is_offered_in_every_web_access(self):
        self.assertFalse(en.APP.dev_only)
        self.assertEqual(access.ALL_KEYS, en.APP.access_modes)
        self.assertIs(en.prod_cmd, en.APP.prod_cmd)
        self.assertEqual(en.NGINX_SITE_ARGS, en.APP.nginx_site_args)
        self.assertEqual("/api/method/ping", en.APP.nginx_probe_path)

    def test_offline_is_accepted(self):
        self.assertIsNone(en.APP.offline_refusal)

    def test_the_options_are_the_installer_s_optional_apps(self):
        self.assertEqual(lib_erpnext.OPTIONAL_APPS, en.APP.option_keys())
        pin = lib_erpnext.read_pin(str(RACINE))
        self.assertEqual(set(lib_erpnext.OPTIONAL_APPS), set(pin["apps"]))
        for option in en.APP.app_options:
            with self.subTest(option.key):
                self.assertIn(option.hint, TRANSLATIONS)

    def test_an_unreadable_pin_offers_no_version_and_says_so(self):
        en._pins.cache_clear()
        self.addCleanup(en._pins.cache_clear)
        erreur = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(en, "RACINE", Path(tmp)),
            contextlib.redirect_stderr(erreur),
        ):
            self.assertEqual((), en.APP.versions())
            self.assertEqual((), en.APP.versions())
            self.assertEqual((), en.offline_files())
            self.assertEqual((), en.offline_repos())
        self.assertEqual(1, erreur.getvalue().count("ERPNext"))

    def test_a_bad_series_is_left_out(self):
        en._pins.cache_clear()
        self.addCleanup(en._pins.cache_clear)
        data = json.loads(
            (RACINE / lib_erpnext.PIN_JSON).read_text(encoding="utf-8")
        )
        data["series"]["99"] = {"frappe": {"tag": "v1.0.0"}}
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "conf").mkdir()
            (Path(tmp) / lib_erpnext.PIN_JSON).write_text(json.dumps(data))
            with (
                mock.patch.object(en, "RACINE", Path(tmp)),
                contextlib.redirect_stderr(io.StringIO()) as erreur,
            ):
                cles = [v.key for v in en.APP.versions()]
        self.assertEqual(["16"], cles)
        self.assertIn("99", erreur.getvalue())


class TestLaCommande(unittest.TestCase):
    def test_it_runs_the_installer_with_the_system_python(self):
        for piece in (
            "python3 -u script/erpnext/install_native.py",
            f"--instance {en.INSTANCE}",
            f"--port {en.PORT}",
            "--series 16",
            "--yes",
        ):
            self.assertIn(piece, CMD)
        self.assertNotIn("--apps", CMD)

    def test_no_make_install_os_and_no_odoo(self):
        for cmd in (CMD, TOUTES):
            self.assertNotIn("make", cmd)
            self.assertNotIn("install_odoo", cmd)
            self.assertNotIn(".venv.erplibre", cmd)

    def test_it_ends_by_starting_the_instance(self):
        fin = f"python3 script/erpnext/run.py start --instance {en.INSTANCE}"
        self.assertTrue(CMD.endswith(fin))
        self.assertTrue(TOUTES.endswith(fin))

    def test_no_password_travels(self):
        for cmd in (CMD, TOUTES):
            self.assertNotIn(lib_erpnext.ENV_ADMIN_PASSWORD, cmd)
            self.assertNotIn("password", cmd.lower())

    def test_it_parses_as_shell(self):
        for cmd in (CMD, AVEC_CRM, TOUTES):
            rc = subprocess.run(["bash", "-n", "-c", cmd]).returncode
            self.assertEqual(0, rc)

    def test_the_installer_accepts_every_combination(self):
        # La commande du profil, rejouée par le parseur de l'installateur et
        # par parse_apps : une option renommée d'un côté sans l'autre, ou
        # une application que l'épinglage ne porte pas, échoue ici.
        pin = lib_erpnext.read_pin(str(RACINE), "16")
        for combi in [(), *erp.option_subsets(en.APP.option_keys())]:
            with self.subTest(combi):
                cmd = en.APP.install_cmd_for("16", combi)
                argv = cmd.split(" && ")[0].split()[3:]
                args = install_native.build_parser().parse_args(argv)
                self.assertEqual(
                    (en.INSTANCE, en.PORT, "16", True),
                    (args.instance, args.port, args.series, args.yes),
                )
                self.assertEqual(
                    list(combi), lib_erpnext.parse_apps(args.apps, pin)
                )

    def test_an_unknown_production_web_mode_is_refused(self):
        # La signature est celle de tryton.install_cmd(series, web) : un
        # mode que l'installateur ne connaît pas lève au lieu de rendre une
        # commande qu'il refuserait.
        self.assertEqual(CMD, en.install_cmd("16", None))
        with self.assertRaises(ValueError):
            en.install_cmd("16", "https")
        with self.assertRaises(ValueError):
            en.install_cmd("16", ("crm",))

    def test_the_instance_name_is_valid_for_the_installer(self):
        self.assertTrue(lib_erpnext.valid_instance_name(en.INSTANCE))


class TestLesOptions(unittest.TestCase):
    """Chaque combinaison d'applications optionnelles se reconnaît, et la
    spec en porte le choix."""

    def test_every_combination_is_recognised(self):
        cles = en.APP.option_keys()
        combis = [()] + [
            c for n in range(1, 4) for c in itertools.combinations(cles, n)
        ]
        self.assertEqual(8, len(combis))
        vues = set()
        for combi in combis:
            cmd = en.APP.install_cmd_for("16", combi)
            vues.add(cmd)
            with self.subTest(combi):
                self.assertIs(en.APP, erp.app_for_cmd(cmd))
                self.assertEqual(("16", combi), en.APP.parse_cmd(cmd))
                self.assertEqual(
                    (erp.APP_ERPNEXT, "16"), erp.choice_for_cmd(f" {cmd}\n")
                )
                self.assertEqual(
                    {
                        "app": erp.APP_ERPNEXT,
                        "version": "16",
                        "options": {k: k in combi for k in cles},
                    },
                    erp.choice_fields(cmd),
                )
        self.assertEqual(8, len(vues))

    def test_the_order_of_the_options_does_not_matter(self):
        self.assertEqual(
            en.APP.install_cmd_for("16", ("payments", "hrms")),
            en.APP.install_cmd_for("16", {"hrms": True, "payments": True}),
        )
        self.assertEqual(
            CMD, en.APP.install_cmd_for("16", {"crm": False, "inconnue": 1})
        )

    def test_install_cmd_puts_the_apps_in_their_declared_order(self):
        """Une sélection donne toujours la même commande, quel que soit
        l'ordre reçu : celle que parse_cmd et matches() reconnaissent."""
        attendue = en.install_cmd("16", apps=("hrms", "crm", "payments"))
        self.assertIn("--apps hrms,crm,payments ", attendue)
        for ordre in (
            ("payments", "crm", "hrms"),
            ("crm", "hrms", "payments"),
            ["payments", "hrms", "crm"],
        ):
            with self.subTest(ordre):
                cmd = en.install_cmd("16", apps=ordre)
                self.assertEqual(attendue, cmd)
                self.assertEqual(
                    ("16", ("hrms", "crm", "payments")), en.APP.parse_cmd(cmd)
                )
                self.assertTrue(en.APP.matches(cmd))
        prod = en.install_cmd("16", lib_erpnext.WEB_PROXY, ("crm", "hrms"))
        self.assertIn("--apps hrms,crm ", prod)

    def test_an_unknown_app_is_refused(self):
        with self.assertRaises(ValueError):
            en.install_cmd("16", apps=("helpdesk",))
        with self.assertRaises(ValueError):
            en.install_cmd("16", apps=("crm", "helpdesk"))

    def test_a_command_written_out_of_order_is_not_recognised(self):
        """La reconnaissance reste une égalité : une commande écrite à la
        main, applications dans un autre ordre, désigne Odoo."""
        a_la_main = en.install_cmd("16", apps=("hrms", "crm")).replace(
            "--apps hrms,crm", "--apps crm,hrms"
        )
        for cmd in (a_la_main, CMD + " && true"):
            with self.subTest(cmd):
                self.assertIsNone(en.APP.parse_cmd(cmd))
                self.assertIs(erp.DEFAULT, erp.app_for_cmd(cmd))

    def test_odoo_has_no_option(self):
        self.assertEqual({}, erp.choice_fields(ODOO_18)["options"])
        odoo = erp.get(erp.APP_ODOO)
        self.assertEqual(ODOO_18, odoo.install_cmd_for("18.0", ("crm",)))

    def test_the_selector_builds_and_names_the_command(self):
        profils = TODO.__new__(TODO)._qemu_install_profiles()
        choix = erp.Choices(profils)
        self.assertEqual(
            AVEC_CRM, choix.cmd(erp.APP_ERPNEXT, "16", {"crm": True})
        )
        self.assertEqual(CMD, choix.cmd(erp.APP_ERPNEXT, "16"))
        self.assertEqual((erp.APP_ERPNEXT, "16"), choix.of_cmd(TOUTES))
        base = t(en.PROFILE_LABEL) % "16"
        self.assertEqual(base, choix.label_of_cmd(CMD))
        self.assertEqual(
            f"{base} + HRMS, CRM, Payments", choix.label_of_cmd(TOUTES)
        )

    def test_a_vm_reads_its_options_on_its_command(self):
        s = spec(("a", "debian", "13", AVEC_CRM), ("b", "debian", "13", ""))
        s["install"]["cmd"] = TOUTES
        self.assertEqual(("crm",), erp.vm_options(s["vms"][0], s["install"]))
        self.assertEqual(
            lib_erpnext.OPTIONAL_APPS,
            erp.vm_options(s["vms"][1], s["install"]),
        )
        self.assertEqual((), erp.vm_options({}, {"cmd": ODOO_18}))
        champs = erp.vm_choice_fields(s["vms"][0])
        self.assertEqual(
            {"hrms": False, "crm": True, "payments": False},
            champs["app_options"],
        )


class TestLesSystemes(unittest.TestCase):
    def test_debian_13_and_ubuntu_24_04_and_later_pass(self):
        for d, v in (
            ("debian", "13"),
            ("ubuntu", "24.04"),
            ("ubuntu", "25.10"),
            ("ubuntu", "26.04"),
        ):
            with self.subTest(f"{d} {v}"):
                self.assertEqual("", en.distro_refusal(d, v, "amd64"))

    def test_other_systems_are_refused_by_name(self):
        for d, v in (
            ("debian", "12"),
            ("ubuntu", "22.04"),
            ("fedora", "44"),
            ("arch", "latest"),
            ("nixos", "25.11"),
            ("almalinux", "9"),
            ("opensuse", "16.0"),
            ("proxmox", "9"),
        ):
            with self.subTest(f"{d} {v}"):
                self.assertEqual(
                    t(lib_erpnext.REFUSE_SYSTEM) % f"{d} {v}",
                    en.distro_refusal(d, v, "amd64"),
                )

    def test_another_architecture_is_refused(self):
        for arch in ("arm64", "s390x"):
            with self.subTest(arch):
                self.assertEqual(
                    t(lib_erpnext.REFUSE_MACHINE) % arch,
                    en.distro_refusal("debian", "13", arch),
                )

    def test_without_version_only_the_system_is_judged(self):
        self.assertEqual("", en.distro_refusal("debian"))
        self.assertEqual("", en.distro_refusal("ubuntu", "", ""))
        self.assertTrue(en.distro_refusal("fedora"))
        self.assertTrue(en.distro_refusal("ubuntu", "", "arm64"))

    def test_every_catalogue_system_is_judged(self):
        mod = TODO.__new__(TODO)._qemu_import_module()
        offerts = set()
        for distro, (table, _defaut) in mod.DISTROS.items():
            for version in table:
                if not en.distro_refusal(distro, version, "amd64"):
                    offerts.add((distro, version))
        self.assertIn(("debian", "13"), offerts)
        self.assertNotIn(("debian", "12"), offerts)
        self.assertTrue(all(d in ("debian", "ubuntu") for d, _v in offerts))


class TestLesRefus(unittest.TestCase):
    def test_a_supported_system_passes(self):
        s = spec(("a", "ubuntu", "24.04", ""), cmd=TOUTES)
        self.assertEqual([], erp.install_refusals(s))

    def test_debian_12_is_refused_with_its_vm_name(self):
        s = spec(
            ("a", "debian", "13", ""), ("b", "debian", "12", ""), cmd=AVEC_CRM
        )
        self.assertEqual(
            [f"b: {t(lib_erpnext.REFUSE_SYSTEM) % 'debian 12'}"],
            erp.install_refusals(s),
        )

    def test_arm64_is_refused(self):
        s = spec(("a", "debian", "13", CMD))
        s["vms"][0]["arch"] = "arm64"
        (refus,) = erp.install_refusals(s)
        self.assertEqual(
            f"a: {t(lib_erpnext.REFUSE_MACHINE) % 'arm64'}", refus
        )

    def test_offline_is_not_refused(self):
        s = spec(("a", "debian", "13", ""), cmd=CMD, offline=True)
        self.assertEqual([], erp.install_refusals(s))

    def test_mobile_tools_are_skipped_with_a_note(self):
        s = spec(("a", "debian", "13", ""), cmd=CMD)
        s["vm_tools"] = ("mobile",)
        self.assertEqual([], erp.install_refusals(s))
        (note,) = erp.tools_notes(s)
        self.assertTrue(note.startswith("a: "))
        self.assertIn("ERPNext", note)
        self.assertIn("mobile", note)

    def test_production_applies_with_its_web_access(self):
        todo = TODO.__new__(TODO)
        self.assertTrue(todo._qemu_effective_prod(True, TOUTES))
        self.assertFalse(todo._qemu_effective_prod(False, TOUTES))
        vm = {"install_cmd": TOUTES}
        install = {"prod": True, "cmd": TOUTES, "access": "selfsigned"}
        self.assertEqual(erp.access.SELF_SIGNED, erp.vm_access(vm, install))


class TestLeHorsLigne(unittest.TestCase):
    """Le pré-vol nomme les archives épinglées que le cache n'a jamais
    servies et les dépôts git de l'ERP sans miroir, pour les seules VM qui
    reçoivent ERPNext."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.journal = os.path.join(tmp.name, "acces.jsonl")
        self.miroirs = os.path.join(tmp.name, "git")
        os.makedirs(self.miroirs)
        for nom, valeur in (
            ("suites_absentes", []),
            ("composants_absents", []),
            ("manques_hors_ligne", []),
            ("journal", self.journal),
        ):
            patch = mock.patch.object(
                cache_offline, nom, lambda *a, _v=valeur, **k: _v
            )
            patch.start()
            self.addCleanup(patch.stop)
        vrai = cache_offline.miroirs_absents
        patch = mock.patch.object(
            cache_offline,
            "miroirs_absents",
            lambda depots, racine="": vrai(depots, self.miroirs),
        )
        patch.start()
        self.addCleanup(patch.stop)

    def ecrit(self, urls):
        with open(self.journal, "w", encoding="utf-8") as fh:
            for url in urls:
                fh.write(json.dumps({"url": url, "outcome": "stored"}) + "\n")

    def mirroir(self, urls):
        for url in urls:
            chemin = url.split("://", 1)[1].removesuffix(".git") + ".git"
            os.makedirs(os.path.join(self.miroirs, chemin), exist_ok=True)

    def urls_epinglees(self):
        pin = lib_erpnext.read_pin(str(RACINE))
        return [
            pin["uv_url"],
            pin["nvm_url"],
            "https://files.example/packages/ab/frappe_bench-"
            f"{pin['bench']}-py3-none-any.whl",
            f"https://registry.npmjs.org/yarn/-/yarn-{pin['yarn']}.tgz",
            *lib_erpnext.tarball_urls(pin),
            lib_erpnext.BENCH_UPDATE_URL,
            # Le paquet que le pré-vol cherche toujours, hors de l'ERP.
            "http://m/pool/main/q/qemu/qemu-guest-agent_9_amd64.deb",
        ]

    def motifs(self, *vms, cmd):
        s = spec(*vms, cmd=cmd, offline=True)
        return " ".join(motifs_hors_ligne(s["vms"], s["install"]))

    def test_the_fragments_are_those_of_the_pin(self):
        urls = self.urls_epinglees()
        for fragment in en.offline_files():
            with self.subTest(fragment):
                self.assertTrue(any(fragment in u for u in urls))
        self.assertEqual(en.offline_files(""), en.offline_files("16"))
        self.assertEqual((), en.offline_files("0"))

    def test_the_bench_update_check_is_a_needed_file(self):
        """bench lit sa page PyPI après chaque commande : le cache doit
        l'avoir servie, et le pré-vol la nomme sinon."""
        self.assertEqual(
            "https://pypi.org/pypi/frappe-bench/json",
            lib_erpnext.BENCH_UPDATE_URL,
        )
        self.assertIn("/pypi/frappe-bench/json", en.offline_files())

    def test_the_repositories_follow_the_options(self):
        pin = lib_erpnext.read_pin(str(RACINE))
        self.assertEqual(
            tuple(lib_erpnext.git_repositories(pin)), en.offline_repos("16")
        )
        avec = en.offline_repos("16", ("crm",))
        self.assertIn(lib_erpnext.app_url("crm"), avec)
        self.assertIn(lib_erpnext.git_url("frappe/whatsapp"), avec)
        self.assertNotIn(lib_erpnext.app_url("hrms"), avec)

    def test_an_empty_cache_names_the_archives_and_the_repositories(self):
        self.ecrit(self.urls_epinglees()[-1:])
        joints = self.motifs(("a", "debian", "13", ""), cmd=AVEC_CRM)
        self.assertIn("nvm.sh", joints)
        self.assertIn(t("the cache has never served"), joints)
        self.assertIn(t("these git repositories are not mirrored:"), joints)
        self.assertIn("github.com/frappe/frappe,", joints)
        self.assertIn("ERPNext", joints)

    def test_a_filled_cache_says_nothing(self):
        self.ecrit(self.urls_epinglees())
        self.mirroir(en.offline_repos("16", ("crm",)))
        self.assertEqual(
            "", self.motifs(("a", "debian", "13", ""), cmd=AVEC_CRM)
        )

    def test_an_unmirrored_option_is_named(self):
        self.ecrit(self.urls_epinglees())
        self.mirroir(en.offline_repos("16"))
        joints = self.motifs(("a", "debian", "13", ""), cmd=AVEC_CRM)
        self.assertIn("github.com/frappe/crm", joints)
        self.assertNotIn("github.com/frappe/frappe,", joints)

    def test_an_odoo_vm_asks_for_no_erpnext_repository(self):
        self.ecrit(self.urls_epinglees())
        joints = self.motifs(("a", "debian", "13", ""), cmd=ODOO_18)
        self.assertNotIn("frappe", joints)

    def test_a_mixed_fleet_judges_only_the_erpnext_vm(self):
        self.ecrit(self.urls_epinglees())
        self.mirroir(en.offline_repos("16"))
        joints = self.motifs(
            ("a", "debian", "13", ""),
            ("b", "debian", "13", en.install_cmd("16", apps=("hrms",))),
            cmd=ODOO_18,
        )
        self.assertIn("github.com/frappe/hrms", joints)
        self.assertNotIn("github.com/frappe/crm", joints)


class TestLeProfil(unittest.TestCase):
    def setUp(self):
        self.todo = TODO.__new__(TODO)

    def test_it_is_in_the_list_without_options(self):
        profils = self.todo._qemu_install_profiles()
        self.assertIn((t(en.PROFILE_LABEL) % "16", CMD), profils)
        self.assertNotIn(AVEC_CRM, [c for _l, c in profils])

    def test_it_clones_erplibre_so_it_keeps_the_disk_margin(self):
        self.assertTrue(self.todo._qemu_installs_erplibre("develop", CMD))

    def test_the_prompt_asks_each_option_unticked_by_default(self):
        rang = str(1 + [a.key for a in erp.REGISTRY].index(erp.APP_ERPNEXT))
        for reponses, attendu in (
            ([rang], CMD),
            ([rang, "", "o", ""], AVEC_CRM),
            ([rang, "y", "yes", "oui"], TOUTES),
        ):
            with self.subTest(reponses):
                suite = iter(reponses)
                with (
                    contextlib.redirect_stdout(io.StringIO()) as sortie,
                    mock.patch(
                        "builtins.input", lambda _p="", s=suite: next(s, "")
                    ),
                ):
                    label, cmd = self.todo._qemu_pick_install_profile(
                        systems=(("debian", "13", "amd64"),)
                    )
                self.assertEqual(attendu, cmd)
                self.assertTrue(label.startswith(t(en.PROFILE_LABEL) % "16"))
                self.assertIn(
                    t("%s optional apps:") % "ERPNext", sortie.getvalue()
                )

    def test_a_refused_system_asks_no_option(self):
        rang = str(1 + [a.key for a in erp.REGISTRY].index(erp.APP_ERPNEXT))
        suite = iter([rang, "1", ""])
        with (
            contextlib.redirect_stdout(io.StringIO()) as sortie,
            mock.patch("builtins.input", lambda _p="": next(suite, "")),
        ):
            _label, cmd = self.todo._qemu_pick_install_profile(
                systems=(("debian", "12", "amd64"),)
            )
        self.assertEqual(ODOO_18, cmd)
        self.assertIn("✗ debian 12: ", sortie.getvalue())
        self.assertNotIn(t("%s optional apps:") % "ERPNext", sortie.getvalue())

    def test_the_prompt_asks_no_option_for_odoo(self):
        with mock.patch("builtins.input", return_value="") as demande:
            self.assertEqual((), self.todo._qemu_ask_app_options("odoo"))
            self.assertEqual((), self.todo._qemu_ask_app_options("none"))
        demande.assert_not_called()


class TestLaCommandeDistante(unittest.TestCase):
    def setUp(self):
        self.todo = TODO.__new__(TODO)

    def test_development_runs_from_the_clone_in_home(self):
        cmd = self.todo._qemu_erplibre_remote_cmd("develop", TOUTES, False)
        self.assertIn(f"cd ~/git/erplibre && {TOUTES}", cmd)
        self.assertNotIn("/opt/erplibre", cmd)
        self.assertNotIn("nginx", cmd)
        rc = subprocess.run(["bash", "-n", "-c", cmd]).returncode
        self.assertEqual(0, rc)

    def test_production_runs_its_own_command_from_opt(self):
        # Sans mode d'accès, la production vaut l'accès direct ; les
        # applications optionnelles choisies restent.
        cmd = self.todo._qemu_erplibre_remote_cmd("develop", TOUTES, True)
        prod = en.install_cmd(
            "16", lib_erpnext.WEB_DIRECT, lib_erpnext.OPTIONAL_APPS
        )
        self.assertIn(f"cd /opt/erplibre && {prod}", cmd)
        self.assertNotIn("~/git/erplibre", cmd)
        self.assertNotIn("erplibre.service", cmd)
        rc = subprocess.run(["bash", "-n", "-c", cmd]).returncode
        self.assertEqual(0, rc)


def vm_de_test(**kw):
    return {
        "name": "essai",
        "distro": "debian",
        "version": "13",
        "arch": "amd64",
        "vcpus": 2,
        "ram": 4096,
        "disk": "20G",
        "desktop": "",
        "branch": "",
        "install_cmd": "",
        "install_label": "",
        **kw,
    }


def spec_de_test(vm, cmd=TOUTES, prod=True):
    return {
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
            "prod": prod,
            "label": "x",
            "monitor": True,
            "cmd": cmd,
        },
        "monitor": True,
        "add_ssh_config": True,
        "parallelism": 1,
        "res_label": "x1",
    }


class TestLeGuideEtLeDisque(unittest.TestCase):
    def test_the_guide_names_erpnext_in_the_opt_clone_for_production(self):
        for prod, clone in (
            (True, "/opt/erplibre"),
            (False, "~/git/erplibre"),
        ):
            with self.subTest(prod=prod):
                vm = vm_de_test()
                parts = TODO.__new__(TODO)._qemu_deploy_parts_for(
                    vm, spec_de_test(vm, prod=prod), dry_run=True
                )
                self.assertEqual("erpnext", parts[parts.index("--app") + 1])
                self.assertEqual(
                    clone, parts[parts.index("--erplibre-dir") + 1]
                )
                self.assertNotIn("--erplibre-make", parts)
                # Une spec sans clé « access » vaut l'accès direct.
                self.assertNotIn("--web-access", parts)

    def test_the_disk_gets_the_erplibre_margin_and_erpnext_s(self):
        todo = TODO.__new__(TODO)
        for cmd, attendu in (
            (TOUTES, 20 + todo.ERPLIBRE_EXTRA_DISK_GB + en.EXTRA_DISK_GB),
            (ODOO_18, 20 + todo.ERPLIBRE_EXTRA_DISK_GB),
        ):
            with self.subTest(cmd):
                vm = vm_de_test()
                parts = todo._qemu_deploy_parts_for(
                    vm, spec_de_test(vm, cmd), dry_run=True
                )
                self.assertEqual(
                    f"{attendu}G", parts[parts.index("--disk-size") + 1]
                )

    def test_extra_disk_gb_reads_the_command(self):
        self.assertEqual(15, en.EXTRA_DISK_GB)
        self.assertEqual(en.EXTRA_DISK_GB, erp.extra_disk_gb(AVEC_CRM))
        self.assertEqual(0, erp.extra_disk_gb(ODOO_18))
        self.assertEqual(0, erp.extra_disk_gb("make autre-chose"))

    def test_the_final_review_announces_the_bigger_disk(self):
        todo = TODO.__new__(TODO)
        s = spec_de_test(vm_de_test(name="a"), prod=False)
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            todo._qemu_print_recap(s, [])
        attendu = 20 + todo.ERPLIBRE_EXTRA_DISK_GB + en.EXTRA_DISK_GB
        self.assertIn(f"{attendu}", sortie.getvalue())


class LeMinimumDeRam(unittest.TestCase):
    def test_erpnext_declares_4_gb(self):
        self.assertEqual(4096, en.APP.min_ram_mb)
        self.assertEqual(lib_erpnext.RAM_MIN_MB, en.MIN_RAM_MB)

    def test_a_small_erpnext_vm_is_raised_and_said(self):
        s = spec(("a", "debian", "13", ""), cmd=AVEC_CRM)
        s["vms"][0]["ram"] = 2048
        relevees = erp.raise_app_ram(s)
        self.assertEqual([("a", 2048, 4096, "ERPNext")], relevees)
        self.assertEqual(4096, s["vms"][0]["ram"])


class LeVenvErplibre(unittest.TestCase):
    def test_the_flags(self):
        self.assertFalse(en.APP.erplibre_venv)
        self.assertFalse(en.APP.clones_addons)

    def test_the_git_update_is_refused_with_a_reason(self):
        raison = erp.action_refusal(en.APP, "update", ["system", "git"])
        self.assertIn("git", raison)
        self.assertIn("ERPNext", raison)
        self.assertEqual("", erp.action_refusal(en.APP, "update", ["system"]))


class TestUneEntreeDuDeveloppementSeul(unittest.TestCase):
    """Une entrée du suivi écrite quand ERPNext ne s'installait qu'en
    développement : sa spec porte la case Production, sa commande lancée
    est celle du développement, et l'entrée n'a pas de clé « prod » — le
    suivi ne l'écrivait pour aucune VM. Son tunnel mène encore socketio,
    sa note est celle du développement, et sa recréation aussi."""

    def setUp(self):
        from script.todo import qemu_install_monitor as mon

        self.mon = mon
        self.todo = TODO.__new__(TODO)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        vm = {
            "name": "vm-e",
            "distro": "debian",
            "version": "13",
            "arch": "amd64",
            "install_cmd": CMD,
            "app": "erpnext",
            "access": "",
        }
        # Telle que le fichier la rend : JSON fait des tuples des listes.
        self.spec = json.loads(
            json.dumps(spec_de_test(vm, cmd=ODOO_18, prod=True))
        )
        chemin = Path(tmp.name, "vm-e.spec.json")
        chemin.write_text(json.dumps(self.spec))
        self.ancienne = {
            "name": "vm-e",
            "ip": "192.0.2.9",
            "app": "erpnext",
            "remote_cmd": self.todo._qemu_erplibre_remote_cmd(
                "develop", CMD, False
            ),
            "spec_file": str(chemin),
        }
        self.prod = dict(
            self.ancienne,
            prod=True,
            remote_cmd=self.todo._qemu_erplibre_remote_cmd(
                "develop", CMD, True
            ),
        )

    def test_the_old_entry_keeps_the_socketio_tunnel(self):
        renvoi = f"{en.SOCKETIO_PORT}:127.0.0.1:{en.SOCKETIO_PORT}"
        self.assertNotIn("prod", self.ancienne)
        self.assertFalse(erp.entry_prod(self.ancienne))
        self.assertFalse(erp.entry_prod(dict(self.ancienne, prod=True)))
        self.assertIn(renvoi, self.mon.guest_tunnel_argv(self.ancienne))
        self.assertTrue(erp.entry_prod(self.prod))
        self.assertNotIn(renvoi, self.mon.guest_tunnel_argv(self.prod))

    def test_the_old_entry_shows_the_development_note(self):
        ip = self.ancienne["ip"]
        self.assertEqual(
            en.web_note(ip, False), self.mon.web_note_lines(self.ancienne)
        )
        self.assertEqual(
            en.web_note(ip, True), self.mon.web_note_lines(self.prod)
        )
        self.assertNotEqual(en.web_note(ip, False), en.web_note(ip, True))

    def test_the_old_spec_replays_in_development(self):
        rejouee = self.mon.read_vm_spec(self.ancienne)
        self.assertEqual(
            {**self.spec["install"], "prod": False}, rejouee["install"]
        )
        vm, install = rejouee["vms"][0], rejouee["install"]
        cmd = self.todo._qemu_erplibre_remote_cmd(
            "develop",
            vm["install_cmd"],
            install["prod"],
            web_access=erp.vm_access_fields(vm, install),
        )
        self.assertNotIn(en.PROD_FLAG, cmd)
        self.assertEqual(self.ancienne["remote_cmd"], cmd)
        self.assertEqual(self.spec, self.mon.read_vm_spec(self.prod))


if __name__ == "__main__":
    unittest.main(verbosity=2)
