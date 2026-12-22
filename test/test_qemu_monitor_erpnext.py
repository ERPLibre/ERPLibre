#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Une VM ERPNext dans le suivi, par la voie générique des ERP guest_probe :
sondée par SSH sur sa boucle locale, ouverte par un tunnel, redémarrée par
run.py, les identifiants de l'administrateur lus dans la VM, et les
actions propres à Odoo refusées avec un message."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from async_case import AsyncCase  # noqa: E402

from script.todo import qemu_install_monitor as mon  # noqa: E402
from script.todo.qemu_erp import erpnext as en  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

ERPNEXT = {"name": "vm-t", "ip": "192.0.2.9", "app": "erpnext"}
ODOO = {"name": "vm-o", "ip": "192.0.2.8"}
PVE = {"target": "root@pve.example", "addr": "198.51.100.6"}


class TestLaSonde(unittest.TestCase):
    def test_it_asks_bench_on_the_vm_loopback(self):
        argv = mon.guest_probe_argv(ERPNEXT)
        self.assertEqual("ssh", argv[0])
        self.assertIn("erplibre@192.0.2.9", argv)
        self.assertEqual(
            f"curl -fs -o /dev/null -m 5 http://127.0.0.1:{en.PORT}/",
            argv[-1],
        )

    def test_a_proxmox_vm_goes_through_its_host(self):
        argv = mon.guest_probe_argv(dict(ERPNEXT, pve=PVE))
        self.assertIn("root@pve.example", argv)
        self.assertIn("erplibre@198.51.100.6", argv)


class TestLaPageWeb(unittest.TestCase):
    def test_erpnext_always_goes_through_its_tunnel(self):
        argv, url = mon.web_target(ERPNEXT)
        self.assertIn(f"{en.TUNNEL_PORT}:127.0.0.1:{en.PORT}", argv)
        self.assertIn("ExitOnForwardFailure=yes", argv)
        self.assertEqual(f"http://127.0.0.1:{en.TUNNEL_PORT}/", url)

    def test_the_dev_tunnel_also_carries_socketio_on_the_same_port(self):
        """Le client de « bench start » joint socketio au port 9000 du nom
        d'hôte de la page : le tunnel le mène de 9000 à 9000."""
        argv, _url = mon.web_target(ERPNEXT)
        renvois = [argv[i + 1] for i, a in enumerate(argv) if a == "-L"]
        self.assertEqual(
            [
                f"{en.TUNNEL_PORT}:127.0.0.1:{en.PORT}",
                f"{en.SOCKETIO_PORT}:127.0.0.1:{en.SOCKETIO_PORT}",
            ],
            renvois,
        )
        for renvoi in renvois:
            with self.subTest(renvoi):
                self.assertRegex(renvoi, r"^\d+:127\.0\.0\.1:\d+$")
        self.assertEqual(
            (en.TUNNEL_PORT, en.SOCKETIO_PORT), en.APP.tunnel_ports()
        )

    def test_a_prod_tunnel_carries_only_the_page(self):
        prod = dict(ERPNEXT, prod=True)
        argv = mon.guest_tunnel_argv(prod)
        self.assertEqual(1, argv.count("-L"))
        self.assertEqual((en.TUNNEL_PORT,), en.APP.tunnel_ports(prod=True))

    def test_tryton_and_odoo_tunnels_are_unchanged(self):
        tryton = dict(ERPNEXT, app="tryton")
        argv = mon.guest_tunnel_argv(tryton)
        self.assertEqual(1, argv.count("-L"))
        self.assertEqual(argv, mon.guest_tunnel_argv(tryton, extra=False))
        self.assertEqual("18000:127.0.0.1:8000", argv[argv.index("-L") + 1])
        argv, url = mon.web_target(ODOO)
        self.assertIsNone(argv)
        self.assertEqual("http://192.0.2.8:8069", url)

    def test_the_note_says_the_tunnel_carries_real_time(self):
        lignes = mon.web_note_lines(ERPNEXT)
        self.assertEqual(
            [
                t(
                    "This tunnel also carries socketio (local port %d):"
                    " real-time updates work in a browser that runs"
                    " JavaScript."
                )
                % en.SOCKETIO_PORT,
                t(
                    "At http://%s:%d the desk has no real-time updates:"
                    " socketio refuses a site reached by the VM address."
                )
                % ("192.0.2.9", en.PORT),
            ],
            lignes,
        )
        self.assertEqual(9000, en.SOCKETIO_PORT)

    def test_a_taken_socketio_port_falls_back_to_the_page_alone(self):
        ecrit, essais = [], []

        def tunnel(argv):
            essais.append(argv)
            if argv.count("-L") > 1:
                return None, "port pris"
            return None, ""

        with mock.patch("builtins.print", lambda *a, **_k: ecrit.append(a)):
            rc, erreur = mon.browse_web(
                ERPNEXT, "w3m", system=lambda _cmd: 0, tunnel=tunnel
            )
        self.assertEqual((0, ""), (rc, erreur))
        self.assertEqual([2, 1], [a.count("-L") for a in essais])
        lignes = [a[0] for a in ecrit]
        self.assertIn(
            "   "
            + t(
                "Local port %d is taken: this tunnel does not carry"
                " socketio, the desk has no real-time updates."
            )
            % en.SOCKETIO_PORT,
            lignes,
        )

    def test_a_tryton_tunnel_failure_is_not_retried(self):
        essais = []

        def tunnel(argv):
            essais.append(argv)
            return None, "port pris"

        with mock.patch("builtins.print"):
            rc, erreur = mon.browse_web(
                dict(ERPNEXT, app="tryton"),
                "w3m",
                system=lambda _cmd: 0,
                tunnel=tunnel,
            )
        self.assertEqual((None, "port pris"), (rc, erreur))
        self.assertEqual(1, len(essais))

    def test_no_note_for_odoo_nor_tryton(self):
        self.assertEqual([], mon.web_note_lines(ODOO))
        tryton = dict(ERPNEXT, app="tryton")
        self.assertEqual([], mon.web_note_lines(tryton))

    def test_no_note_when_nginx_serves_the_page(self):
        nginx = dict(ERPNEXT, access=mon.erp.access.SELF_SIGNED)
        self.assertEqual([], mon.web_note_lines(nginx))
        direct = dict(ERPNEXT, access=mon.erp.access.DIRECT)
        self.assertEqual(
            mon.web_note_lines(ERPNEXT), mon.web_note_lines(direct)
        )

    def test_browse_web_prints_the_note_before_the_browser(self):
        ecrit = []
        with mock.patch("builtins.print", lambda *a, **_k: ecrit.append(a)):
            rc, erreur = mon.browse_web(
                ERPNEXT,
                "w3m",
                system=lambda _cmd: 0,
                tunnel=lambda _argv: (None, ""),
            )
        self.assertEqual((0, ""), (rc, erreur))
        lignes = [a[0] for a in ecrit]
        note = mon.web_note_lines(ERPNEXT)
        self.assertEqual(f"   {note[0]}", lignes[1])
        self.assertTrue(lignes[-1].startswith("→ w3m "))

    def test_the_hint_names_run_py_status(self):
        lignes = mon.web_hint_lines(ERPNEXT)
        self.assertEqual(
            t("ERPNext does not answer in the VM. Check it there:"), lignes[0]
        )
        self.assertIn("script/erpnext/run.py status", lignes[1])


class TestLesActions(unittest.TestCase):
    def test_db_restore_is_refused(self):
        self.assertEqual(
            t("%s VM: no Odoo database to restore.") % "ERPNext",
            mon.vm_action_refusal(ERPNEXT, "dbrestore", ["neutralize"]),
        )

    def test_the_python_update_is_refused(self):
        self.assertTrue(
            mon.vm_action_refusal(ERPNEXT, "update", ["system", "python"])
        )

    def test_the_system_update_passes(self):
        self.assertEqual(
            "", mon.vm_action_refusal(ERPNEXT, "update", ["system"])
        )

    def test_the_git_update_needs_the_erplibre_venv(self):
        # install_git_repo.sh pose « repo » dans .venv.erplibre, qu'une VM
        # ERPNext n'a pas.
        raison = mon.vm_action_refusal(ERPNEXT, "update", ["system", "git"])
        self.assertIn("git", raison)
        self.assertIn("ERPNext", raison)
        self.assertIn("install_git_repo.sh", mon.update_remote_cmd(["git"]))

    def test_an_odoo_vm_keeps_the_git_update(self):
        odoo = {"name": "vm-o", "ip": "10.0.0.9"}
        self.assertEqual("", mon.vm_action_refusal(odoo, "update", ["git"]))

    def test_the_restart_follows_the_app(self):
        self.assertEqual(
            en.restart_cmd(mon.EL_DIR), mon.restart_cmd_for(ERPNEXT)
        )


class TestLeRedemarrage(unittest.TestCase):
    """La commande tourne pour de vrai sous bash, avec un faux python3 en
    tête du PATH qui note ses appels."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(os.path.realpath(tmp.name))
        self.log = self.home / "appels.log"
        bin_ = self.home / "bin"
        bin_.mkdir()
        faux = bin_ / "python3"
        faux.write_text('#!/bin/sh\necho "$PWD $*" >> "$LOG"\n')
        faux.chmod(0o755)
        self.env = dict(
            os.environ,
            HOME=str(self.home),
            LOG=str(self.log),
            PATH=f"{bin_}:{os.environ.get('PATH', '')}",
        )

    def lance(self):
        return subprocess.run(
            ["bash", "-c", en.restart_cmd("~/git/erplibre")],
            env=self.env,
            capture_output=True,
        ).returncode

    def test_it_restarts_the_instance_from_the_checkout(self):
        (self.home / "git/erplibre").mkdir(parents=True)
        self.assertEqual(0, self.lance())
        self.assertIn(
            f"{self.home}/git/erplibre script/erpnext/run.py restart"
            f" --instance {en.INSTANCE}",
            self.log.read_text(),
        )

    def test_without_a_checkout_it_fails_and_runs_nothing(self):
        self.assertNotEqual(0, self.lance())
        self.assertFalse(self.log.exists())


class TestLesIdentifiants(unittest.TestCase):
    """La commande lit l'identifiant et le mot de passe DANS la VM ; elle
    tourne ici sous bash, avec un faux foyer."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(os.path.realpath(tmp.name))

    def lance(self):
        return subprocess.run(
            ["bash", "-c", en.credentials_cmd()],
            env=dict(os.environ, HOME=str(self.home)),
            capture_output=True,
            text=True,
        )

    def test_it_shows_the_login_and_the_password(self):
        secrets = self.home / ".local/share/ERPLibre/erpnext/erpnext"
        secrets.mkdir(parents=True)
        # Valeurs inventées.
        (secrets / "secrets.env").write_text(
            "ADMIN_PASSWORD=Inv3ntE9q\nDB_ROOT_PASSWORD=baseInventee7\n"
        )
        r = self.lance()
        self.assertEqual(0, r.returncode)
        self.assertIn(en.ADMIN_LOGIN, r.stdout)
        self.assertIn("Inv3ntE9q", r.stdout)
        self.assertNotIn("baseInventee7", r.stdout)

    def test_without_the_file_it_says_so(self):
        r = self.lance()
        self.assertNotEqual(0, r.returncode)
        self.assertIn("secrets.env", r.stdout + r.stderr)

    def test_the_file_is_the_one_the_installer_writes(self):
        with mock.patch.dict(os.environ, {"HOME": "/h"}, clear=False):
            os.environ.pop("XDG_DATA_HOME", None)
            from script.erpnext import install_native

            attendu = os.path.join(
                install_native.state_dir(en.INSTANCE), "secrets.env"
            )
        self.assertEqual(attendu, en.SECRETS_FILE.replace("$HOME", "/h"))


class TestLeSuivi(AsyncCase):
    def monte(self, fini=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.ports, self.sondes = [], []
        for cible, valeur in (
            ("read_domstats", lambda: ""),
            ("arm_balloon", lambda names: None),
            ("virsh_domstates", lambda: {}),
            ("virsh_ip", lambda nom: ""),
            (
                "_port_open",
                lambda ip, port=8069, timeout=0.5: (
                    self.ports.append(ip) or False
                ),
            ),
            (
                "guest_alive",
                lambda vm: self.sondes.append(vm["name"]) or True,
            ),
        ):
            patch = mock.patch.object(mon, cible, valeur)
            patch.start()
            self.addCleanup(patch.stop)
        vms = []
        for vm in (ERPNEXT, ODOO):
            log = base / f"{vm['name']}.log"
            log.write_text("x\n" + (f"{mon.EXIT_MARKER} 0\n" if fini else ""))
            vms.append(dict(vm, log=str(log), ssh=f"ssh erplibre@{vm['ip']}"))
        manifeste = base / "session.json"
        manifeste.write_text(
            json.dumps(
                {"branch": "develop", "started": time.time(), "vms": vms}
            )
        )
        return mon.run_monitor(str(manifeste), run_app=False)

    async def actions(self, pilote, bouton):
        await pilote.pause()
        await pilote.press("a")
        await pilote.pause()
        self.app.screen.query_one(bouton).press()
        await pilote.pause()
        await pilote.pause()

    async def test_the_web_column_asks_erpnext_over_ssh(self):
        app = self.monte()
        async with app.run_test(size=(150, 40)) as pilote:
            await pilote.pause()
            web = app._collect_table()[4]
        self.assertTrue(web["vm-t"])
        self.assertIn("vm-t", self.sondes)
        self.assertNotIn(ERPNEXT["ip"], self.ports)

    async def test_erpnext_offers_no_database_restore(self):
        from textual.widgets import Checkbox

        self.app = self.monte()
        async with self.app.run_test(size=(150, 60)) as pilote:
            await pilote.pause()
            self.app._selected = "vm-t"
            await pilote.press("a")
            await pilote.pause()
            ecran = self.app.screen
            ids = {w.id for w in ecran.query("*") if w.id}
            python = ecran.query_one("#u_python", Checkbox)
            python = (python.value, python.disabled)
            git = ecran.query_one("#u_git", Checkbox)
            git = (git.value, git.disabled)
            systeme = ecran.query_one("#u_system", Checkbox)
            systeme = (systeme.value, systeme.disabled)
        self.assertIn("a_update", ids)
        self.assertIn("a_creds", ids)
        self.assertNotIn("a_dbrestore", ids)
        self.assertEqual((False, True), python)
        self.assertEqual((False, True), git)
        self.assertEqual((True, False), systeme)

    async def test_the_credentials_button_reads_them_in_the_vm(self):
        self.app = self.monte()
        with mock.patch.object(type(self.app), "_run_in_vm") as lance:
            async with self.app.run_test(size=(150, 60)) as pilote:
                await pilote.pause()
                await pilote.press("a")
                await pilote.pause()
                libelle = str(self.app.screen.query_one("#a_creds").label)
                self.app.screen.query_one("#a_creds").press()
                await pilote.pause()
                await pilote.pause()
        self.assertEqual(t("Show the ERPNext login and password"), libelle)
        vm, cmd, titre = lance.call_args[0]
        self.assertEqual("vm-t", vm["name"])
        self.assertEqual(en.credentials_cmd(), cmd)
        self.assertEqual(t("ERPNext login"), titre)

    async def test_restart_runs_the_erpnext_restart(self):
        self.app = self.monte()
        with mock.patch.object(type(self.app), "_run_in_vm") as lance:
            async with self.app.run_test(size=(150, 40)) as pilote:
                await pilote.pause()
                await pilote.press("a")
                await pilote.pause()
                libelle = str(self.app.screen.query_one("#a_restart").label)
                self.app.screen.query_one("#a_restart").press()
                await pilote.pause()
                await pilote.pause()
        self.assertEqual(t("Restart ERPNext"), libelle)
        vm, cmd, titre = lance.call_args[0]
        self.assertEqual("vm-t", vm["name"])
        self.assertEqual(en.restart_cmd(mon.EL_DIR), cmd)
        self.assertEqual(t("Restarting ERPNext"), titre)

    async def test_the_web_key_opens_the_tunnel_to_erpnext(self):
        self.app = self.monte()
        app = type(self.app)
        tunnels = []
        with (
            mock.patch.object(app, "_choose_browser", lambda _a: "w3m"),
            mock.patch.object(
                mon,
                "open_tunnel",
                lambda argv: tunnels.append(argv) or (None, "x"),
            ),
            mock.patch.object(app, "suspend", lambda _a: nullcontext()),
            mock.patch("builtins.input", lambda *_a: ""),
            mock.patch("builtins.print"),
            mock.patch.object(mon.os, "system") as navigateur,
        ):
            async with self.app.run_test(size=(150, 40)) as pilote:
                await pilote.pause()
                self.app._selected = "vm-t"
                self.app.action_web()
        navigateur.assert_not_called()
        # Le tunnel complet refusé, la page seule est essayée.
        complet, seul = tunnels
        for argv in tunnels:
            self.assertIn(f"{en.TUNNEL_PORT}:127.0.0.1:{en.PORT}", argv)
            self.assertIn("erplibre@192.0.2.9", argv)
        self.assertIn(
            f"{en.SOCKETIO_PORT}:127.0.0.1:{en.SOCKETIO_PORT}", complet
        )
        self.assertEqual(1, seul.count("-L"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
