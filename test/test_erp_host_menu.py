#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les menus de l'hôte pour Tryton et ERPNext : Installation et Exécution.

Ce qui se garde :
- chaque entrée affichée a sa branche, au bon numéro (MenuCoherence), et le
  menu Exécution mène aux deux sous-menus ;
- les entrées d'installation suivent Dolibarr, Tryton puis ERPNext, et
  mènent à leur parcours sans l'étape système d'Odoo ;
- chaque commande lancée est acceptée par l'argparse du script qu'elle
  vise : le menu et script/<erp>/ ne peuvent pas diverger sans qu'un test
  tombe ;
- les gestes destructifs (restaurer, retirer) exigent le nom retapé, et
  rien ne part sur un retour ou un refus.

Rien n'est installé ni lancé : input(), getpass et exec_command_live sont
remplacés par des enregistreurs, le registre et les faits de l'hôte sont
injectés.
"""

import builtins
import contextlib
import importlib
import io
import os
import re
import shlex
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

import test_todo_menu as menus  # noqa: E402

from script.todo import dolibarr_menu, erp_host_menu  # noqa: E402
from script.todo.erpnext_menu import ERPNEXT  # noqa: E402
from script.todo.todo import TODO  # noqa: E402
from script.todo.tryton_menu import TRYTON  # noqa: E402

SPECS = (TRYTON, ERPNEXT)
TRYTON_CLI = "python3 -u script/tryton"
ERPNEXT_CLI = "python3 -u script/erpnext"

FAITS_DEBIAN = {
    "os_id": "debian",
    "version_id": "13",
    "machine": "x86_64",
    "has_systemd": True,
}

DEV = {
    "mode": "dev",
    "runtime": "native",
    "url": "http://127.0.0.1:8000",
    "port": 8000,
    "admin_login": "admin",
}


def parse(command):
    """argparse du script que `command` lance ; lève SystemExit sur une
    option qu'il ne connaît pas."""
    argv = shlex.split(command)
    script = argv[2]
    module = importlib.import_module(script[:-3].replace("/", "."))
    return module.build_parser().parse_args(argv[3:])


class TestTrytonMenuNumbering(menus.MenuCoherence, unittest.TestCase):
    SOURCE = RACINE / "script" / "todo" / "tryton_menu.py"
    ENTRY = "def prompt_execute_tryton(self):"
    END = 'print(t("Command not found !"))'
    MINIMUM = 5
    EXPECTED = {
        "Tryton - Install an instance": "prompt_install_tryton",
        "Tryton - Start an instance": "_tryton_step",
        "Tryton - Stop an instance": "_tryton_step",
        "Tryton - Restart an instance": "_tryton_step",
        "Tryton - Instance status": "_tryton_step",
        "Tryton - Instance logs": "_tryton_step",
        "Tryton - Open the web page": "_tryton_step",
        "Tryton - Login and password": "_tryton_step",
        "Tryton - Update the pinned version": "_tryton_step",
        "Tryton - Upgrade an instance": "_tryton_step",
        "Tryton - Health and security": "_tryton_step",
        "Tryton - Integrity against the pin": "_tryton_step",
        "Tryton - Back up an instance": "_tryton_step",
        "Tryton - Restore a backup": "_tryton_step",
        "Tryton - List the instances": "_tryton_step",
        "Tryton - Remove an instance": "_tryton_step",
        "Tryton - Find installations (local or SSH)": "_tryton_step",
        "Tryton - Docker / Podman: start, stop, status, logs": (
            "_tryton_step"
        ),
    }


class TestErpnextMenuNumbering(menus.MenuCoherence, unittest.TestCase):
    SOURCE = RACINE / "script" / "todo" / "erpnext_menu.py"
    ENTRY = "def prompt_execute_erpnext(self):"
    END = 'print(t("Command not found !"))'
    MINIMUM = 5
    EXPECTED = {
        key.replace("Tryton", "ERPNext"): method.replace("tryton", "erpnext")
        for key, method in TestTrytonMenuNumbering.EXPECTED.items()
    }


class TestExecuteMenu(unittest.TestCase):
    def test_the_execute_menu_leads_to_both_submenus(self):
        expected = menus.TestExecuteMenuNumbering.EXPECTED
        self.assertEqual(expected.get("Tryton"), "prompt_execute_tryton")
        self.assertEqual(expected.get("ERPNext"), "prompt_execute_erpnext")
        self.assertEqual(
            TODO._MENU_LABELS.get("prompt_execute_tryton"), "Tryton"
        )
        self.assertEqual(
            TODO._MENU_LABELS.get("prompt_execute_erpnext"), "ERPNext"
        )

    def test_existing_entries_keep_their_numbers(self):
        source = (RACINE / "script" / "todo" / "todo.py").read_text(
            encoding="utf-8"
        )
        for num, label in (
            (24, "Dolibarr - Instances"),
            (25, "Tryton - Instances"),
            (26, "ERPNext - Instances"),
        ):
            self.assertIn(f'[{num}] {{t("{label}', source)

    # Numéro -> le geste d'ErpHostMenuMixin et ses arguments après l'ErpSpec,
    # le même dans les deux sous-menus.
    DISPATCH = {
        "2": ("_erp_run", ("start",)),
        "3": ("_erp_run", ("stop",)),
        "4": ("_erp_run", ("restart",)),
        "5": ("_erp_run", ("status",)),
        "6": ("_erp_run", ("logs",)),
        "7": ("_erp_open_web", ()),
        "8": ("_erp_credentials", ()),
        "9": ("_erp_pin", ()),
        "10": ("_erp_upgrade", ()),
        "11": ("_erp_doctor", ()),
        "12": ("_erp_integrity", ()),
        "13": ("_erp_backup", ()),
        "14": ("_erp_restore", ()),
        "15": ("_erp_fleet_list", ()),
        "16": ("_erp_remove", ()),
        "17": ("_erp_detect", ()),
        "18": ("_erp_compose", ()),
    }

    def test_both_sub_menus_dispatch_each_entry(self):
        todo = TODO.__new__(TODO)
        for spec, menu in (
            (TRYTON, "prompt_execute_tryton"),
            (ERPNEXT, "prompt_execute_erpnext"),
        ):
            for num, (method, args) in self.DISPATCH.items():
                with self.subTest(menu=menu, entry=num):
                    with (
                        mock.patch.object(TODO, method) as target,
                        mock.patch("click.prompt", side_effect=[num, "0"]),
                        contextlib.redirect_stdout(io.StringIO()),
                    ):
                        self.assertIs(getattr(todo, menu)(), False)
                    target.assert_called_once_with(spec, *args)

    def test_install_entry_opens_the_install_route(self):
        todo = TODO.__new__(TODO)
        for spec, menu in (
            (TRYTON, "prompt_execute_tryton"),
            (ERPNEXT, "prompt_execute_erpnext"),
        ):
            with (
                mock.patch.object(TODO, "_erp_install") as install,
                mock.patch("click.prompt", side_effect=["1", "0"]),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertIs(getattr(todo, menu)(), False)
            install.assert_called_once_with(spec)

    def test_an_unknown_step_is_refused(self):
        todo = TODO.__new__(TODO)
        with self.assertRaises(ValueError):
            todo._tryton_step(step="install_entry")

    def test_the_telemetry_tree_replays_every_entry(self):
        # L'écran de télémétrie rejoue une feuille par fn(**kwargs), les
        # kwargs étant les seuls littéraux relus dans le source : chaque
        # feuille des deux colonnes doit s'appeler ainsi, et mener au geste
        # de son ERP.
        import inspect

        from script.todo.todo_telemetry import build_code_tree

        def node(tree, label):
            if tree.get("label") == label:
                return tree
            for child in tree.get("children") or []:
                found = node(child, label)
                if found:
                    return found
            return None

        tree = build_code_tree()
        todo = TODO.__new__(TODO)
        for spec in SPECS:
            column = node(tree, spec.name)
            self.assertIsNotNone(column, f"colonne {spec.name} absente")
            leaves = [c for c in column["children"] if not c["is_menu"]]
            self.assertEqual(len(leaves), 18)
            for leaf in leaves:
                with self.subTest(erp=spec.key, leaf=leaf["label"]):
                    fn = getattr(todo, leaf["method"])
                    inspect.signature(fn).bind(**leaf["kwargs"])
                    if leaf["method"] != f"prompt_install_{spec.key}":
                        self.assertEqual(leaf["method"], f"_{spec.key}_step")
            replayed = {
                str(n): leaf["kwargs"]
                for n, leaf in enumerate(leaves, start=1)
            }
            for num, (method, args) in self.DISPATCH.items():
                with (
                    self.subTest(erp=spec.key, entry=num),
                    mock.patch.object(TODO, method) as target,
                ):
                    getattr(todo, f"_{spec.key}_step")(**replayed[num])
                    target.assert_called_once_with(spec, *args)


class TestPureFunctions(unittest.TestCase):
    def test_dev_install_argv(self):
        argv, env = erp_host_menu.install_argv(
            TRYTON,
            {"instance": "demo", "port": 8001, "mode": "dev", "demo": True},
        )
        self.assertEqual(
            shlex.join(argv),
            f"{TRYTON_CLI}/install_native.py --instance demo --port 8001"
            " --mode dev",
        )
        self.assertEqual(env, {})

    def test_prod_install_argv_carries_web_apps_and_no_demo(self):
        argv, env = erp_host_menu.install_argv(
            ERPNEXT,
            {
                "instance": "demo",
                "port": 8000,
                "mode": "prod",
                "web": "direct",
                "apps": ["hrms", "crm"],
                "demo": False,
                "admin_password": "s3cr3t-inventé",
            },
        )
        self.assertEqual(
            shlex.join(argv),
            f"{ERPNEXT_CLI}/install_native.py --instance demo --port 8000"
            " --mode prod --web direct --apps hrms,crm --no-demo",
        )
        # Le mot de passe passe par l'environnement, jamais par argv.
        self.assertNotIn("s3cr3t-inventé", " ".join(argv))
        self.assertEqual(env, {"EL_ERPNEXT_ADMIN_PASSWORD": "s3cr3t-inventé"})

    def test_install_argv_is_accepted_by_both_installers(self):
        for spec in SPECS:
            argv, _env = erp_host_menu.install_argv(
                spec,
                {
                    "instance": "demo",
                    "port": 8000,
                    "mode": "prod",
                    "web": spec.lib.WEB_PROXY,
                    "demo": False,
                },
            )
            args = parse(shlex.join(argv))
            self.assertEqual(
                (args.instance, args.mode, args.no_demo),
                ("demo", "prod", True),
            )

    def test_compose_argv_puts_global_options_before_the_command(self):
        self.assertEqual(
            erp_host_menu.compose_argv(
                TRYTON, ["podman", "compose"], "8.0", ["up", "-d"]
            ),
            [
                "podman",
                "compose",
                "--env-file",
                "docker/tryton.env",
                "-f",
                "docker/docker-compose_tryton_8.0.yml",
                "up",
                "-d",
            ],
        )

    def test_the_pinned_series_has_its_compose_file_and_template(self):
        for spec in SPECS:
            series = spec.lib.read_pin(str(RACINE))["series"]
            self.assertTrue(
                (RACINE / spec.compose_file(series)).is_file(), spec.key
            )
            template = (RACINE / spec.env_example).read_text(encoding="utf-8")
            for var in (
                spec.compose_port_var,
                spec.compose_bind_var,
                spec.compose_password_var,
            ):
                self.assertRegex(template, rf"(?m)^{var}=", var)

    def test_erpnext_nginx_command_names_its_bench_and_site(self):
        entry = {
            "port": 8010,
            "ports": {"socketio_port": 9010},
            "bench": "/opt/x/demo/frappe-bench",
            "site": "demo.localhost",
        }
        self.assertEqual(
            erp_host_menu.nginx_command(ERPNEXT, entry),
            "sudo python3 script/nginx/deploy_nginx_and_certbot.py"
            " --generate_nginx --erp erpnext --default_port_http 8010"
            " --default_port_websocket 9010"
            " --sites_path /opt/x/demo/frappe-bench/sites"
            " --frappe_site demo.localhost"
            " --nginx_conf <conf> --domain <domain>",
        )

    def test_erpnext_needs_its_five_bench_ports_free(self):
        pris = {9000}
        self.assertFalse(ERPNEXT.ports_free(8000, lambda p: p not in pris))
        self.assertTrue(ERPNEXT.ports_free(8001, lambda p: p not in pris))
        self.assertTrue(TRYTON.ports_free(8000, lambda p: p not in pris))

    def test_registered_ports_cover_the_web_and_bench_ports(self):
        registre = {
            "a": {"port": 8000},
            "b": {"port": "8010", "ports": {"socketio_port": 9010}},
            "c": {"port": None, "ports": {"x": "inconnu"}},
        }
        self.assertEqual(
            erp_host_menu.registered_ports(registre), {8000, 8010, 9010}
        )

    def test_compose_tool_drops_the_sudo_and_env_prefix(self):
        self.assertEqual(
            erp_host_menu.compose_tool(
                ["sudo", "env", "DOCKER_HOST=unix:///x", "podman", "compose"]
            ),
            ["podman", "compose"],
        )
        self.assertEqual(
            erp_host_menu.compose_tool(["podman-compose"]), ["podman-compose"]
        )

    def test_podman_compose_is_told_from_docker_compose(self):
        version = erp_host_menu.podman_compose_version
        self.assertEqual(
            version("podman-compose version 1.5.0\npodman version 5.4.0\n"),
            (1, 5, 0),
        )
        self.assertIsNone(version("Docker Compose version v2.40.0\n"))
        self.assertIsNone(version(""))

    def test_podman_compose_up_to_1_6_0_or_under_sudo_is_refused(self):
        refus = erp_host_menu.compose_secrets_refusal
        podman = ["podman", "compose"]
        self.assertEqual(refus(TRYTON, podman, None), "")
        self.assertEqual(
            refus(TRYTON, ["sudo", "docker", "compose"], None), ""
        )
        self.assertIn("1.6.0", refus(TRYTON, podman, (1, 6, 0)))
        self.assertIn("1.5.0", refus(ERPNEXT, podman, (1, 5, 0)))
        self.assertEqual(refus(TRYTON, podman, (1, 7, 0)), "")
        self.assertIn("sudo", refus(TRYTON, ["sudo"] + podman, (1, 7, 0)))

    def test_the_menu_and_pin_py_agree_on_the_pending_code(self):
        from script.erpnext import pin as erpnext_pin
        from script.tryton import pin as tryton_pin

        self.assertEqual(erp_host_menu.PIN_PENDING, tryton_pin.PENDING)
        self.assertEqual(erp_host_menu.PIN_PENDING, erpnext_pin.PENDING)

    def test_a_graphical_session_is_x11_wayland_macos_or_windows(self):
        session = erp_host_menu.has_graphical_session
        self.assertFalse(session({}, "Linux"))
        self.assertFalse(session({"DISPLAY": ""}, "Linux"))
        self.assertTrue(session({"DISPLAY": ":0"}, "Linux"))
        self.assertTrue(session({"WAYLAND_DISPLAY": "wayland-0"}, "Linux"))
        self.assertTrue(session({}, "Darwin"))
        self.assertTrue(session({}, "Windows"))

    def test_a_headless_host_launches_no_browser(self):
        # Sans session graphique, webbrowser lancerait un navigateur texte
        # qui prend le terminal : rien ne part, l'adresse reste à copier.
        import webbrowser

        todo = TODO.__new__(TODO)
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch("platform.system", return_value="Linux"),
            mock.patch.object(webbrowser, "open") as ouvrir,
        ):
            self.assertFalse(todo._erp_open_url("http://127.0.0.1:8000"))
        ouvrir.assert_not_called()

    def test_a_graphical_session_hands_the_address_to_the_browser(self):
        import webbrowser

        todo = TODO.__new__(TODO)
        with (
            mock.patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True),
            mock.patch("platform.system", return_value="Linux"),
            mock.patch.object(webbrowser, "open", return_value=True) as ouvrir,
        ):
            self.assertTrue(todo._erp_open_url("http://127.0.0.1:8000"))
        ouvrir.assert_called_once_with("http://127.0.0.1:8000")


class Banc(unittest.TestCase):
    """Registre, faits de l'hôte, ports et mots de passe injectés ;
    jouer() lance une méthode et rend (commandes, questions, sortie)."""

    def setUp(self):
        self.registres = {"tryton": {}, "erpnext": {}}
        self.faits = dict(FAITS_DEBIAN)
        self.codes = []
        self.mots_de_passe = []
        self.ouvertes = []
        patches = [
            mock.patch.object(TODO, "_erp_host_facts", lambda s: self.faits),
            mock.patch.object(TODO, "_erp_port_is_free", lambda s, p: True),
            mock.patch.object(
                TODO,
                "_erp_open_url",
                lambda s, url: self.ouvertes.append(url) or True,
            ),
            mock.patch.object(
                dolibarr_menu.getpass,
                "getpass",
                lambda prompt="": self.mots_de_passe.pop(0),
            ),
        ]
        for spec in SPECS:
            patches.append(
                mock.patch.object(
                    spec.lib,
                    "load_registry",
                    lambda root, k=spec.key: self.registres[k],
                )
            )
        # Le .env du compose n'est jamais cherché dans le checkout : celui
        # que la route conteneur y écrit ne change pas les menus. Une classe
        # qui pose son propre ROOT y trouve le sien.
        racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, racine, True)
        checkout = erp_host_menu.ROOT

        def env_path(spec):
            root = erp_host_menu.ROOT
            return os.path.join(
                racine if root == checkout else root, spec.env_file
            )

        patches.append(mock.patch.object(erp_host_menu, "env_path", env_path))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def jouer(self, methode, *args, reponses=()):
        todo = TODO.__new__(TODO)
        lances = []
        codes = list(self.codes)

        class Execute:
            def exec_command_live(inner, cmd, **kwargs):
                lances.append((cmd, kwargs))
                return codes.pop(0) if codes else 0

        todo.execute = Execute()
        questions = []
        suite = iter(reponses)

        def repondre(prompt=""):
            questions.append(prompt)
            try:
                return next(suite)
            except StopIteration:
                raise AssertionError(
                    f"question sans réponse prévue : {prompt!r}"
                ) from None

        sortie = io.StringIO()
        with (
            mock.patch.object(builtins, "input", repondre),
            contextlib.redirect_stdout(sortie),
        ):
            self.rendu = getattr(todo, methode)(*args)
        self.kwargs = [k for _c, k in lances]
        return [c for c, _k in lances], questions, sortie.getvalue()


class TestInstallMenuEntries(Banc):
    def ecran(self):
        todo = TODO.__new__(TODO)
        questions = []

        def repondre(prompt=""):
            questions.append(prompt)
            return "0"

        with (
            mock.patch.object(
                TODO,
                "_versions_installees_presentes",
                staticmethod(lambda _v: []),
            ),
            mock.patch.object(builtins, "input", repondre),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            todo.prompt_install()
        return [ligne.strip() for ligne in questions[0].splitlines()]

    def test_tryton_then_erpnext_follow_dolibarr(self):
        lignes = self.ecran()
        dolibarr = next(x for x in lignes if re.match(r"^\d+: Dolibarr", x))
        cle = int(dolibarr.split(":")[0])
        entrees = [x for x in lignes if re.match(r"^\d+: ", x)]
        suite = entrees[entrees.index(dolibarr) + 1 :]
        self.assertTrue(suite[0].startswith(f"{cle + 1}: Tryton "), suite)
        self.assertTrue(suite[1].startswith(f"{cle + 2}: ERPNext "), suite)

    def test_an_instance_in_the_registry_labels_it_installed(self):
        self.registres["tryton"] = {"demo": dict(DEV)}
        lignes = self.ecran()
        tryton = next(x for x in lignes if re.match(r"^\d+: Tryton", x))
        erpnext = next(x for x in lignes if re.match(r"^\d+: ERPNext", x))
        installe = erp_host_menu.t("odoo_version_installed")
        self.assertTrue(tryton.endswith(installe), tryton)
        self.assertFalse(erpnext.endswith(installe), erpnext)

    def test_an_unreadable_pin_hides_the_entry_without_shifting(self):
        def refuse(root, series=None):
            raise TRYTON.lib.PinError("absent")

        with mock.patch.object(TRYTON.lib, "read_pin", refuse):
            lignes = self.ecran()
        self.assertFalse([x for x in lignes if ": Tryton" in x])
        dolibarr = next(x for x in lignes if re.match(r"^\d+: Dolibarr", x))
        cle = int(dolibarr.split(":")[0])
        self.assertTrue(
            any(x.startswith(f"{cle + 2}: ERPNext ") for x in lignes)
        )

    def test_choosing_an_entry_opens_its_route_and_returns_its_code(self):
        for spec, route in (
            (TRYTON, "prompt_install_tryton"),
            (ERPNEXT, "prompt_install_erpnext"),
        ):
            lignes = self.ecran()
            cle = next(
                x for x in lignes if re.match(rf"^\d+: {spec.name} ", x)
            ).split(":")[0]
            with (
                mock.patch.object(TODO, route, return_value=7) as appel,
                mock.patch.object(
                    TODO,
                    "_versions_installees_presentes",
                    staticmethod(lambda _v: []),
                ),
                mock.patch.object(builtins, "input", lambda p="": cle),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                code = TODO.__new__(TODO).prompt_install()
            appel.assert_called_once_with()
            self.assertEqual(code, 7)


class TestInstallRoute(Banc):
    def test_development_defaults(self):
        self.mots_de_passe = [""]
        cmds, _q, _s = self.jouer(
            "prompt_install_tryton", reponses=["1", "", "", "", "y"]
        )
        self.assertEqual(
            cmds,
            [
                f"{TRYTON_CLI}/install_native.py --instance tryton"
                " --port 8000 --mode dev"
            ],
        )
        self.assertEqual(self.rendu, 0)
        self.assertEqual(self.kwargs[0]["new_env"], None)

    def test_production_behind_a_proxy_prints_the_nginx_site(self):
        self.mots_de_passe = ["mdp-inventé", "mdp-inventé"]
        cmds, _q, sortie = self.jouer(
            "prompt_install_tryton",
            reponses=["2", "shop", "8002", "1", "n", "y"],
        )
        self.assertEqual(
            cmds,
            [
                f"{TRYTON_CLI}/install_native.py --instance shop --port 8002"
                " --mode prod --web proxy --no-demo"
            ],
        )
        self.assertEqual(
            self.kwargs[0]["new_env"],
            {"EL_TRYTON_ADMIN_PASSWORD": "mdp-inventé"},
        )
        # Le registre de ce banc reste vide : aucune fiche, aucun site.
        self.assertNotIn("deploy_nginx_and_certbot", sortie)

    def test_production_enter_refuses_the_demo_data(self):
        # En production, Entrée à la question de la démo la refuse.
        self.mots_de_passe = ["mdp-inventé", "mdp-inventé"]
        cmds, _q, _s = self.jouer(
            "prompt_install_tryton",
            reponses=["2", "shop", "8002", "1", "", "y"],
        )
        self.assertEqual(len(cmds), 1)
        self.assertTrue(cmds[0].endswith(" --no-demo"), cmds[0])

    def test_the_nginx_site_names_the_recorded_instance(self):
        self.mots_de_passe = [""]
        todo_registre = self.registres

        class Execute:
            def exec_command_live(inner, cmd, **kwargs):
                todo_registre["tryton"] = {"shop": dict(DEV, port=8002)}
                return 0

        todo = TODO.__new__(TODO)
        todo.execute = Execute()
        suite = iter(["2", "shop", "8002", "1", "", "y"])
        sortie = io.StringIO()
        with (
            mock.patch.object(builtins, "input", lambda p="": next(suite)),
            contextlib.redirect_stdout(sortie),
        ):
            self.assertEqual(todo.prompt_install_tryton(), 0)
        self.assertIn(
            "deploy_nginx_and_certbot.py --generate_nginx --erp tryton"
            " --default_port_http 8002",
            sortie.getvalue(),
        )

    def test_erpnext_asks_the_optional_apps_until_they_are_known(self):
        self.mots_de_passe = [""]
        cmds, _q, sortie = self.jouer(
            "prompt_install_erpnext",
            reponses=["1", "", "", "inconnue", "crm, hrms", "", "y"],
        )
        self.assertIn("inconnue", sortie)
        self.assertEqual(
            cmds,
            [
                f"{ERPNEXT_CLI}/install_native.py --instance erpnext"
                " --port 8000 --mode dev --apps hrms,crm"
            ],
        )

    def test_a_busy_bench_port_moves_the_default(self):
        self.mots_de_passe = [""]
        with mock.patch.object(
            TODO, "_erp_port_is_free", lambda s, p: p != 9000
        ):
            cmds, _q, _s = self.jouer(
                "prompt_install_erpnext",
                reponses=["1", "", "", "", "", "y"],
            )
        self.assertIn("--port 8001", cmds[0])

    def test_an_unsupported_system_is_refused_before_any_question(self):
        self.faits = dict(FAITS_DEBIAN, machine="aarch64")
        cmds, questions, sortie = self.jouer(
            "prompt_install_tryton", reponses=["1"]
        )
        self.assertEqual((cmds, len(questions), self.rendu), ([], 1, 1))
        self.assertIn("aarch64", sortie)

    def test_without_systemd_the_native_route_is_refused(self):
        self.faits = dict(FAITS_DEBIAN, has_systemd=False)
        cmds, _q, sortie = self.jouer("prompt_install_erpnext", reponses=["2"])
        self.assertEqual((cmds, self.rendu), ([], 1))
        self.assertIn("systemd", sortie)

    def test_a_recorded_instance_is_not_installed_again(self):
        self.registres["tryton"] = {"tryton": dict(DEV)}
        cmds, _q, _s = self.jouer("prompt_install_tryton", reponses=["1", ""])
        self.assertEqual((cmds, self.rendu), ([], None))

    def test_a_stopped_registered_instance_moves_the_default(self):
        # La sonde dit tout libre : seule la fiche réserve le 8000.
        self.mots_de_passe = [""]
        self.registres["tryton"] = {"arret": dict(DEV)}
        cmds, _q, _s = self.jouer(
            "prompt_install_tryton", reponses=["1", "", "", "", "y"]
        )
        self.assertIn("--port 8001", cmds[0])

    def test_the_other_erp_registry_reserves_its_ports_too(self):
        self.mots_de_passe = [""]
        self.registres["tryton"] = {"arret": dict(DEV)}
        cmds, _q, _s = self.jouer(
            "prompt_install_erpnext", reponses=["1", "", "", "", "", "y"]
        )
        self.assertIn("--port 8001", cmds[0])
        self.mots_de_passe = [""]
        self.registres = {
            "tryton": {},
            "erpnext": {
                "banc": dict(DEV, ports={"webserver_port": 8000, "x": 9000})
            },
        }
        cmds, _q, _s = self.jouer(
            "prompt_install_tryton", reponses=["1", "", "", "", "y"]
        )
        self.assertIn("--port 8001", cmds[0])

    def test_an_unreadable_other_registry_reserves_nothing(self):
        from script.erpnext import lib_erpnext

        def illisible(root):
            raise lib_erpnext.RegistryError("private/erpnext/instances.json")

        self.mots_de_passe = [""]
        with mock.patch.object(lib_erpnext, "load_registry", illisible):
            cmds, _q, _s = self.jouer(
                "prompt_install_tryton", reponses=["1", "", "", "", "y"]
            )
        self.assertIn("--port 8000", cmds[0])

    def test_back_and_refusal_launch_nothing(self):
        cmds, _q, _s = self.jouer("prompt_install_tryton", reponses=["0"])
        self.assertEqual((cmds, self.rendu), ([], None))
        self.mots_de_passe = [""]
        cmds, _q, _s = self.jouer(
            "prompt_install_tryton", reponses=["1", "", "", "", "n"]
        )
        self.assertEqual((cmds, self.rendu), ([], None))

    def test_a_failed_install_returns_its_code(self):
        self.mots_de_passe = [""]
        self.codes = [5]
        self.jouer("prompt_install_tryton", reponses=["1", "", "", "", "y"])
        self.assertEqual(self.rendu, 5)


class TestContainerRoute(Banc):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        (self.racine / "docker").mkdir()
        for spec in SPECS:
            series = spec.lib.read_pin(str(RACINE))["series"]
            (self.racine / spec.compose_file(series)).write_text("name: x\n")
        for p in (
            mock.patch.object(erp_host_menu, "ROOT", str(self.racine)),
            mock.patch.object(
                TRYTON.lib,
                "read_pin",
                lambda root, series=None: {"series": "8.0"},
            ),
            mock.patch.object(TODO, "_dolibarr_engine_ready", lambda s: True),
            mock.patch.object(
                TODO, "_erp_compose_base", lambda s: ["docker", "compose"]
            ),
        ):
            p.start()
            self.addCleanup(p.stop)

    UP = (
        "docker compose --env-file docker/tryton.env"
        " -f docker/docker-compose_tryton_8.0.yml up -d"
    )

    def test_the_env_file_is_written_before_up(self):
        cmds, _q, _s = self.jouer("prompt_install_tryton", reponses=["3", "y"])
        self.assertEqual(
            cmds,
            [
                "python3 script/docker/compose_env.py"
                " docker/tryton.env.example",
                self.UP,
            ],
        )
        self.assertEqual(self.rendu, 0)

    def test_an_existing_env_file_is_kept(self):
        (self.racine / "docker" / "tryton.env").write_text(
            "TRYTON_PORT=8100\n"
        )
        cmds, _q, sortie = self.jouer(
            "prompt_install_tryton", reponses=["3", "y"]
        )
        self.assertEqual(cmds, [self.UP])
        self.assertIn("http://127.0.0.1:8100", sortie)

    def test_no_compose_file_for_the_series_stops(self):
        os.remove(self.racine / "docker" / "docker-compose_tryton_8.0.yml")
        cmds, _q, _s = self.jouer("prompt_install_tryton", reponses=["3"])
        self.assertEqual((cmds, self.rendu), ([], 1))

    ENV_INVENTE = (
        "TRYTON_PORT=8100\n"
        "TRYTON_DB_PASSWORD=bd-inventé\n"
        "TRYTON_ADMIN_PASSWORD=admin-inventé\n"
    )

    def podman(self, version_text, base=("podman", "compose")):
        """Le compose servi par Podman, son outil annoncé `version_text`."""
        for p in (
            mock.patch.object(TODO, "_erp_compose_base", lambda s: list(base)),
            mock.patch.object(
                TODO, "_erp_compose_version_text", lambda s, tool: version_text
            ),
        ):
            p.start()
            self.addCleanup(p.stop)
        (self.racine / "docker" / "tryton.env").write_text(self.ENV_INVENTE)

    def test_podman_compose_receives_the_secrets_in_its_environment(self):
        self.podman("podman-compose version 1.7.0\npodman version 5.6.0\n")
        cmds, _q, _s = self.jouer("prompt_install_tryton", reponses=["3", "y"])
        self.assertEqual(len(cmds), 1)
        self.assertTrue(cmds[0].startswith("podman compose --env-file"))
        env = self.kwargs[0]["new_env"]
        self.assertEqual(env["TRYTON_DB_PASSWORD"], "bd-inventé")
        self.assertEqual(env["TRYTON_ADMIN_PASSWORD"], "admin-inventé")
        self.assertNotIn("inventé", cmds[0])
        self.assertEqual(self.rendu, 0)

    def test_the_execute_entry_up_hands_podman_compose_the_secrets(self):
        self.podman("podman-compose version 1.7.0\n", base=("podman-compose",))
        cmds, _q, _s = self.jouer("_erp_compose", TRYTON, reponses=["1"])
        self.assertEqual(
            cmds,
            [
                "podman-compose --env-file docker/tryton.env"
                " -f docker/docker-compose_tryton_8.0.yml up -d"
            ],
        )
        self.assertEqual(
            self.kwargs[0]["new_env"]["TRYTON_ADMIN_PASSWORD"], "admin-inventé"
        )

    def test_a_released_podman_compose_is_refused_before_anything(self):
        self.podman("podman-compose version 1.6.0\n")
        cmds, questions, sortie = self.jouer(
            "prompt_install_tryton", reponses=["3"]
        )
        self.assertEqual((cmds, len(questions), self.rendu), ([], 1, 1))
        self.assertIn("docker-compose", sortie)
        cmds, _q, _s = self.jouer("_erp_compose", TRYTON, reponses=["1"])
        self.assertEqual(cmds, [])

    def test_podman_compose_under_sudo_is_refused(self):
        self.podman(
            "podman-compose version 1.7.0\n",
            base=("sudo", "podman", "compose"),
        )
        cmds, _q, sortie = self.jouer("prompt_install_tryton", reponses=["3"])
        self.assertEqual((cmds, self.rendu), ([], 1))
        self.assertIn("sudo", sortie)

    def test_podman_delegating_to_docker_compose_keeps_the_env_file(self):
        self.podman("Docker Compose version v2.40.0\n")
        cmds, _q, _s = self.jouer("prompt_install_tryton", reponses=["3", "y"])
        self.assertEqual(len(cmds), 1)
        self.assertIsNone(self.kwargs[0]["new_env"])

    def test_docker_is_never_asked_for_its_version(self):
        with mock.patch.object(
            TODO,
            "_erp_compose_version_text",
            side_effect=AssertionError("version demandée"),
        ):
            cmds, _q, _s = self.jouer(
                "prompt_install_tryton", reponses=["3", "y"]
            )
        self.assertEqual(cmds[-1], self.UP)
        self.assertIsNone(self.kwargs[-1]["new_env"])

    def test_the_execute_entry_runs_the_chosen_action(self):
        (self.racine / "docker" / "tryton.env").write_text("")
        cmds, _q, _s = self.jouer("_erp_compose", TRYTON, reponses=["4"])
        self.assertEqual(
            cmds,
            [
                "docker compose --env-file docker/tryton.env"
                " -f docker/docker-compose_tryton_8.0.yml logs --tail 200"
            ],
        )


class TestCompose(unittest.TestCase):
    def fiches(self, **docker):
        fiche = {
            "moteur": "docker",
            "binaire": "/usr/bin/docker",
            "sans_sudo": True,
            "avec_sudo": False,
            "compose": ["docker", "compose"],
            "docker_host": None,
        }
        fiche.update(docker)
        podman = dict(fiche, moteur="podman", sans_sudo=False, compose=None)
        return [fiche, podman]

    def base(self, fiches):
        from script.todo import container_runtime

        with (
            mock.patch.object(container_runtime, "etats", lambda: fiches),
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            return TODO.__new__(TODO)._erp_compose_base(), sortie.getvalue()

    def test_an_engine_without_sudo_uses_its_compose_tool(self):
        self.assertEqual(self.base(self.fiches())[0], ["docker", "compose"])

    def test_a_sudo_only_engine_is_prefixed(self):
        base, _s = self.base(
            self.fiches(sans_sudo=False, avec_sudo=True, compose=None)
        )
        self.assertEqual(base, ["sudo", "docker", "compose"])

    def test_an_answering_engine_without_compose_says_so(self):
        base, sortie = self.base(self.fiches(compose=None))
        self.assertIsNone(base)
        self.assertIn("docker-compose", sortie)


class TestExecution(Banc):
    def test_a_single_instance_is_taken_without_asking(self):
        self.registres["tryton"] = {"demo": dict(DEV)}
        cmds, _q, _s = self.jouer("_erp_run", TRYTON, "restart")
        self.assertEqual(
            cmds, [f"{TRYTON_CLI}/run.py restart --instance demo"]
        )
        parse(cmds[0])

    def test_production_instances_are_offered_too(self):
        self.registres["erpnext"] = {
            "aaa": dict(DEV),
            "zzz": dict(DEV, mode="prod"),
        }
        cmds, _q, _s = self.jouer("_erp_run", ERPNEXT, "logs", reponses=["2"])
        self.assertEqual(cmds, [f"{ERPNEXT_CLI}/run.py logs --instance zzz"])
        parse(cmds[0])

    def test_status_covers_every_instance_without_asking(self):
        cmds, _q, _s = self.jouer("_erp_run", TRYTON, "status")
        self.assertEqual(cmds, [f"{TRYTON_CLI}/run.py status"])

    def test_no_instance_says_so(self):
        cmds, _q, sortie = self.jouer("_erp_run", ERPNEXT, "start")
        self.assertEqual(cmds, [])
        self.assertIn(erp_host_menu.t("No ERPNext instance."), sortie)

    def test_open_web_shows_and_opens_the_recorded_address(self):
        self.registres["tryton"] = {"demo": dict(DEV)}
        _c, _q, sortie = self.jouer("_erp_open_web", TRYTON)
        self.assertEqual(self.ouvertes, ["http://127.0.0.1:8000"])
        self.assertIn("http://127.0.0.1:8000", sortie)

    def test_open_web_without_a_browser_prints_the_address(self):
        self.registres["tryton"] = {"demo": dict(DEV)}
        with mock.patch.object(TODO, "_erp_open_url", lambda s, url: False):
            _c, _q, sortie = self.jouer("_erp_open_web", TRYTON)
        self.assertIn("http://127.0.0.1:8000", sortie)
        self.assertIn(
            erp_host_menu.t("No browser opens here: copy the address."),
            sortie,
        )

    def test_credentials_read_the_secrets_file_of_the_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            secrets = Path(tmp, "secrets.env")
            secrets.write_text("DB_PASSWORD=x\nADMIN_PASSWORD=mdp-inventé\n")
            self.registres["erpnext"] = {
                "demo": dict(
                    DEV, admin_login="Administrator", secrets=f"file:{secrets}"
                )
            }
            _c, _q, sortie = self.jouer("_erp_credentials", ERPNEXT)
        self.assertIn("Administrator", sortie)
        self.assertIn("mdp-inventé", sortie)
        self.assertNotIn("DB_PASSWORD", sortie)

    def test_credentials_without_a_secrets_file_say_where(self):
        self.registres["tryton"] = {
            "demo": dict(DEV, secrets="file:/nulle-part/secrets.env")
        }
        _c, _q, sortie = self.jouer("_erp_credentials", TRYTON)
        self.assertIn("/nulle-part/secrets.env", sortie)

    def test_a_password_shown_in_french_never_reaches_the_journal(self):
        from script.todo import todo_i18n, todo_journal

        journal = []
        ecran = io.StringIO()
        copie = todo_journal.Duplicateur(ecran, journal.append)
        with tempfile.TemporaryDirectory() as tmp:
            secrets = Path(tmp, "secrets.env")
            secrets.write_text("ADMIN_PASSWORD=mdp-inventé\n")
            self.registres["tryton"] = {
                "demo": dict(DEV, secrets=f"file:{secrets}")
            }
            todo = TODO.__new__(TODO)
            with (
                mock.patch.object(todo_i18n, "_current_lang", "fr"),
                mock.patch.dict(todo_journal._ouvert, stdout=ecran),
                contextlib.redirect_stdout(copie),
            ):
                todo._erp_credentials(TRYTON)
                copie.flush()
        self.assertIn("Mot de passe : mdp-inventé", ecran.getvalue())
        self.assertIn("admin", "".join(journal))
        self.assertNotIn("mdp-inventé", "".join(journal))


class TestMaintenance(Banc):
    def test_every_maintenance_command_is_accepted_by_its_script(self):
        for spec in SPECS:
            self.registres[spec.key] = {"demo": dict(DEV)}
            cmds = []
            for methode, reponses in (
                ("_erp_backup", []),
                ("_erp_doctor", []),
                ("_erp_fleet_list", []),
                ("_erp_upgrade", ["y"]),
                ("_erp_detect", ["1"]),
            ):
                with mock.patch.object(
                    TODO, "_ssh_config_hosts", staticmethod(lambda: [])
                ):
                    cmds += self.jouer(methode, spec, reponses=reponses)[0]
            for cmd in cmds:
                parse(cmd)
            self.assertIn(
                f"python3 -u script/{spec.key}/upgrade.py --instance demo",
                cmds,
            )

    def test_upgrade_needs_a_yes(self):
        self.registres["tryton"] = {"demo": dict(DEV)}
        cmds, _q, _s = self.jouer("_erp_upgrade", TRYTON, reponses=["n"])
        self.assertEqual(cmds, [])

    def test_tryton_integrity_offers_the_file_check(self):
        cmds, _q, _s = self.jouer("_erp_integrity", TRYTON, reponses=["y"])
        self.assertEqual(cmds, [f"{TRYTON_CLI}/integrity.py --all --files"])
        parse(cmds[0])
        cmds, questions, _s = self.jouer("_erp_integrity", ERPNEXT)
        self.assertEqual(
            (cmds, questions), ([f"{ERPNEXT_CLI}/integrity.py --all"], [])
        )

    def test_pending_pin_changes_apply_on_yes(self):
        self.codes = [3, 0]
        cmds, _q, _s = self.jouer("_erp_pin", ERPNEXT, reponses=["y"])
        self.assertEqual(
            cmds,
            [
                f"{ERPNEXT_CLI}/pin.py update",
                f"{ERPNEXT_CLI}/pin.py update --apply",
            ],
        )
        for cmd in cmds:
            parse(cmd)

    def test_nothing_pending_asks_nothing(self):
        cmds, questions, _s = self.jouer("_erp_pin", TRYTON)
        self.assertEqual(
            (cmds, questions), ([f"{TRYTON_CLI}/pin.py update"], [])
        )


class TestRestauration(Banc):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        for spec in SPECS:
            dossier = self.racine / "private" / spec.key / "backups" / "demo"
            dossier.mkdir(parents=True)
            for nom in (
                "demo-20260901-000000.tar.gz",
                "demo-20260927-081500.tar.gz",
            ):
                (dossier / nom).write_text("")
            self.registres[spec.key] = {"demo": dict(DEV)}
        p = mock.patch.object(erp_host_menu, "ROOT", str(self.racine))
        p.start()
        self.addCleanup(p.stop)

    def test_the_newest_archive_comes_first_and_the_name_is_retyped(self):
        cmds, _q, _s = self.jouer(
            "_erp_restore", TRYTON, reponses=["1", "demo"]
        )
        archive = "private/tryton/backups/demo/demo-20260927-081500.tar.gz"
        self.assertEqual(
            cmds,
            [
                f"{TRYTON_CLI}/backup.py restore --instance demo"
                f" --archive {archive} --confirm demo --force"
            ],
        )
        parse(cmds[0])

    def test_erpnext_can_set_the_encryption_key(self):
        cmds, _q, _s = self.jouer(
            "_erp_restore", ERPNEXT, reponses=["2", "y", "demo"]
        )
        self.assertTrue(cmds[0].endswith("--force --with-encryption-key"))
        self.assertIn("demo-20260901-000000", cmds[0])
        parse(cmds[0])

    def test_a_wrong_name_restores_nothing(self):
        cmds, _q, _s = self.jouer(
            "_erp_restore", TRYTON, reponses=["1", "dem"]
        )
        self.assertEqual(cmds, [])


class TestRetrait(Banc):
    def setUp(self):
        super().setUp()
        self.registres["erpnext"] = {"demo": dict(DEV)}

    def test_dry_run_backup_then_retyped_name(self):
        cmds, _q, _s = self.jouer(
            "_erp_remove", ERPNEXT, reponses=["", "demo"]
        )
        self.assertEqual(
            cmds,
            [
                f"{ERPNEXT_CLI}/fleet.py remove --instance demo --dry-run",
                f"{ERPNEXT_CLI}/backup.py create --instance demo",
                f"{ERPNEXT_CLI}/fleet.py remove --instance demo"
                " --confirm demo",
            ],
        )
        for cmd in cmds:
            parse(cmd)

    def test_a_failed_backup_removes_nothing(self):
        self.codes = [0, 1]
        cmds, _q, sortie = self.jouer("_erp_remove", ERPNEXT, reponses=[""])
        self.assertEqual(len(cmds), 2)
        self.assertIn(
            erp_host_menu.t("The backup failed: nothing was removed."), sortie
        )


if __name__ == "__main__":
    unittest.main()
