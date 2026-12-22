#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'accès web d'une VM de production : nginx devant Odoo, ou :8069.

Le mode se choisit dans les deux formulaires et dans l'invite en ligne ; il
décide de la commande distante (nginx, certificat, certbot), des refus avant
F5, de l'URL que le suivi ouvre et de la ligne du guide de connexion. Une
spec de production écrite avant ce choix vaut « direct » et se rejoue à
l'identique. Rien ici ne crée de VM : les commandes sont lues, et leur
syntaxe vérifiée par « bash -n ».
"""

import asyncio
import base64
import contextlib
import copy
import importlib.util
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.argv = ["todo.py"]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_qemu_deploy_form_dolibarr import (  # noqa: E402
    CTX,
    FORMES,
    commun,
    scenario,
    spec_rendue,
)
from test_todo_deploy_form_parity import TEXTUAL  # noqa: E402

from script.nginx import deploy_nginx_and_certbot as ngx  # noqa: E402
from script.todo import qemu_erp as erp  # noqa: E402
from script.todo import qemu_install_monitor as mon  # noqa: E402
from script.todo.qemu_access import QemuAccessMixin  # noqa: E402
from script.todo.qemu_erp import access  # noqa: E402
from script.todo.qemu_erp import dolibarr as qd  # noqa: E402
from script.todo.todo import TODO  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "deploy_qemu", REPO / "script" / "qemu" / "deploy_qemu.py"
)
dq = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dq)

ODOO_18 = "make install_os && make install_odoo_18"
NON_ERP = "make install_os && ./script/install/install_erplibre.sh"
# Valeurs inventées, dans les noms réservés à la documentation.
DOMAINE = "erp.example.org"
COURRIEL = "admin@example.org"
LE = {"access": access.LETSENCRYPT, "domain": DOMAINE, "email": COURRIEL}
PVE = {"target": "root@pve.example", "addr": "198.51.100.5"}


def todo():
    return TODO.__new__(TODO)


def remote(mode, prod=True, cmd=ODOO_18, **extra):
    web = {"access": mode, **extra} if mode is not None else None
    return todo()._qemu_erplibre_remote_cmd(
        "develop", cmd, prod, web_access=web
    )


NGX_PY = "script/nginx/deploy_nginx_and_certbot.py"


def deballe_kit(cmd, dossier):
    """Dépaquette dans `dossier` l'archive que la commande `cmd` transporte,
    par la même ligne que l'invité (printf | base64 -d | tar)."""
    debut = cmd.index("printf %s ") + len("printf %s ")
    b64 = shlex.split(cmd[debut : cmd.index(" | base64 -d", debut)])[0]
    subprocess.run(
        ["tar", "-xzf", "-", "-C", dossier],
        input=base64.b64decode(b64),
        check=True,
    )


def bash_ok(cmd):
    r = subprocess.run(
        ["bash", "-n", "-c", cmd], capture_output=True, text=True
    )
    return r.returncode == 0, r.stderr


def spec(mode=None, distros=("ubuntu",), cmd=ODOO_18, prod=True, **extra):
    install = {"branch": "develop", "prod": prod, "cmd": cmd, **extra}
    if mode is not None:
        install["access"] = mode
    return {
        "install": install,
        "vms": [
            {"name": f"vm-{i}", "distro": d} for i, d in enumerate(distros)
        ],
    }


class TestLeRegistre(unittest.TestCase):
    def test_odoo_serves_the_four_modes_dolibarr_none(self):
        self.assertEqual(
            {access.SELF_SIGNED, access.HTTP, access.LETSENCRYPT, "direct"},
            set(erp.get(erp.APP_ODOO).access_modes),
        )
        self.assertEqual((), erp.get(erp.APP_DOLIBARR).access_modes)

    def test_self_signed_is_the_default_and_first(self):
        self.assertEqual(access.SELF_SIGNED, access.DEFAULT)
        self.assertEqual(access.DEFAULT, access.MODES[0].key)

    def test_an_old_prod_spec_is_direct(self):
        self.assertEqual(
            access.DIRECT, access.fields({"prod": True})["access"]
        )
        self.assertEqual(
            access.DIRECT, erp.vm_access({}, {"prod": True, "cmd": ODOO_18})
        )

    def test_only_odoo_in_production_gets_a_mode(self):
        self.assertEqual(
            access.SELF_SIGNED,
            erp.effective_access(True, ODOO_18, access.SELF_SIGNED),
        )
        for prod, cmd in (
            (False, ODOO_18),
            (True, qd.INSTALL_CMD),
            (True, NON_ERP),
        ):
            with self.subTest(prod=prod, cmd=cmd):
                self.assertEqual(
                    access.DIRECT,
                    erp.effective_access(prod, cmd, access.SELF_SIGNED),
                )

    def test_domain_and_email_only_for_lets_encrypt(self):
        champs = access.fields(
            {"prod": True, "access": access.HTTP, "domain": DOMAINE}
        )
        self.assertEqual("", champs["domain"])
        champs = access.fields({"prod": True, **LE})
        self.assertEqual(
            (DOMAINE, COURRIEL), (champs["domain"], champs["email"])
        )


class TestLesRefus(unittest.TestCase):
    def test_nixos_refuses_nginx_but_not_direct(self):
        refus = erp.install_refusals(spec(access.SELF_SIGNED, ("nixos",)))
        self.assertEqual([f"vm-0: {t(access.NIXOS_REFUSAL)}"], refus)
        self.assertEqual(
            [], erp.install_refusals(spec(access.DIRECT, ("nixos",)))
        )

    def test_a_supported_plan_is_not_refused(self):
        for mode in (access.SELF_SIGNED, access.HTTP):
            with self.subTest(mode):
                self.assertEqual([], erp.install_refusals(spec(mode)))
        self.assertEqual([], erp.install_refusals(spec(**LE)))

    def test_lets_encrypt_needs_a_domain_and_an_email(self):
        refus = erp.install_refusals(spec(access.LETSENCRYPT))
        domaine = t("Let's Encrypt needs a domain.")
        courriel = t("Let's Encrypt needs an admin email.")
        self.assertIn(f"vm-0: {domaine}", refus)
        self.assertIn(f"vm-0: {courriel}", refus)

    def test_lets_encrypt_refuses_malformed_values(self):
        refus = erp.install_refusals(
            spec(access.LETSENCRYPT, domain="erp", email="admin")
        )
        domaine = t("Let's Encrypt: invalid domain: %s") % "erp"
        courriel = t("Let's Encrypt: invalid admin email: %s") % "admin"
        self.assertIn(f"vm-0: {domaine}", refus)
        self.assertIn(f"vm-0: {courriel}", refus)

    def test_an_email_with_shell_metacharacters_is_refused(self):
        # Le courriel finit sur la ligne de commande de certbot, en root.
        for email in (
            "a$(id)@example.org",
            "a;reboot;@example.org",
            "`id`@example.org",
            "o'brien@example.org",
            "admin@exa mple.org",
            "admin@example.org;id",
        ):
            with self.subTest(email):
                self.assertNotEqual("", access.email_error(email))
        for email in (COURRIEL, "first.last+tag@sub.example.org"):
            with self.subTest(email):
                self.assertEqual("", access.email_error(email))

    def test_one_domain_cannot_name_two_vms(self):
        refus = erp.install_refusals(spec(distros=("ubuntu", "debian"), **LE))
        self.assertEqual(1, len(refus))
        self.assertIn("vm-0, vm-1", refus[0])

    def test_dolibarr_and_development_are_never_refused(self):
        self.assertEqual(
            [],
            erp.install_refusals(
                spec(access.SELF_SIGNED, ("ubuntu",), cmd=qd.INSTALL_CMD)
            ),
        )
        self.assertEqual(
            [],
            erp.install_refusals(
                spec(access.LETSENCRYPT, ("nixos",), prod=False)
            ),
        )

    def test_an_unknown_mode_is_refused(self):
        refus = erp.install_refusals(spec("ftp"))
        self.assertEqual(
            [f"vm-0: {t('Unknown web access: %s') % 'ftp'}"], refus
        )


class TestLaCommandeDistante(unittest.TestCase):
    def test_every_mode_is_valid_shell(self):
        for mode, extra in (
            (access.SELF_SIGNED, {}),
            (access.HTTP, {}),
            (access.LETSENCRYPT, {"domain": DOMAINE, "email": COURRIEL}),
            (access.DIRECT, {}),
        ):
            with self.subTest(mode):
                ok, err = bash_ok(remote(mode, **extra))
                self.assertTrue(ok, err)

    def test_self_signed_makes_a_private_certificate(self):
        cmd = remote(access.SELF_SIGNED)
        self.assertIn("umask 077 && sudo openssl req -x509", cmd)
        self.assertIn('-subj "/CN=$EL_HOST"', cmd)
        self.assertIn("subjectAltName=DNS:$EL_HOST", cmd)
        self.assertIn("sudo chmod 0600 /etc/ssl/erplibre/privkey.pem", cmd)
        self.assertIn(
            "--ssl_exist --force_ssl_dir /etc/ssl/erplibre "
            "--no_certbot_options",
            cmd,
        )
        self.assertNotIn("--run_certbot", cmd)
        self.assertIn('EL_URL="https://${EL_IP:-<ip>}/"', cmd)

    def test_http_uses_the_plain_template(self):
        cmd = remote(access.HTTP)
        self.assertIn("script/nginx/deploy_nginx_and_certbot.py", cmd)
        self.assertIn("--generate_nginx --default_server", cmd)
        self.assertNotIn("--ssl_exist", cmd)
        self.assertNotIn("openssl req", cmd)
        self.assertIn('EL_URL="http://${EL_IP:-<ip>}/"', cmd)

    def test_lets_encrypt_runs_certbot_for_the_domain(self):
        cmd = remote(access.LETSENCRYPT, domain=DOMAINE, email=COURRIEL)
        self.assertIn(
            f"--run_certbot --domain {DOMAINE} --admin_email {COURRIEL}", cmd
        )
        self.assertIn(f"/etc/letsencrypt/live/{DOMAINE}", cmd)
        self.assertIn(f"EL_HOST={DOMAINE}", cmd)
        self.assertNotIn("--ssl_exist", cmd)

    def test_nginx_comes_after_the_odoo_service_in_its_block(self):
        cmd = remote(access.SELF_SIGNED)
        self.assertLess(cmd.index("erplibre.service"), cmd.index("== nginx ("))
        self.assertIn("proxy_mode = True", cmd)
        self.assertIn("sudo systemctl restart erplibre.service", cmd)

    def test_nothing_for_direct_development_dolibarr_or_old_specs(self):
        for nom, cmd in (
            ("direct", remote(access.DIRECT)),
            ("dev", remote(access.SELF_SIGNED, prod=False)),
            ("dolibarr", remote(access.SELF_SIGNED, cmd=qd.INSTALL_CMD)),
            ("ancienne spec", remote(None)),
        ):
            with self.subTest(nom):
                self.assertNotIn("nginx", cmd)

    def test_an_old_spec_replays_the_same_command(self):
        # Le bloc d'installation d'avant le choix : prod, sans « access ».
        avant = {"branch": "develop", "prod": True, "cmd": ODOO_18}
        t_ = todo()
        self.assertEqual(
            t_._qemu_erplibre_remote_cmd("develop", ODOO_18, True),
            t_._qemu_erplibre_remote_cmd(
                "develop", ODOO_18, True, web_access=avant
            ),
        )

    def test_nixos_is_refused_inside_the_vm_too(self):
        cmd = todo()._qemu_nginx_cmd(access.HTTP)
        self.assertIn("grep -q '^ID=nixos' /etc/os-release", cmd)
        self.assertLess(cmd.index("ID=nixos"), cmd.index("install -y nginx"))

    def test_firewalld_and_selinux_are_handled(self):
        cmd = todo()._qemu_nginx_cmd(access.SELF_SIGNED)
        self.assertIn("--add-service=http --add-service=https", cmd)
        self.assertIn("setsebool -P httpd_can_network_connect 1", cmd)

    def test_the_vm_runs_the_host_script_not_its_clone(self):
        # La branche clonée peut ne pas connaître les options du bloc.
        cmd = todo()._qemu_nginx_cmd(access.SELF_SIGNED)
        self.assertNotIn('cd "$SVC_DIR" && sudo python3', cmd)
        self.assertIn(
            'cd "$EL_NGX_DIR" && sudo python3 '
            "script/nginx/deploy_nginx_and_certbot.py",
            cmd,
        )
        with tempfile.TemporaryDirectory() as kit:
            deballe_kit(cmd, kit)
            for nom in os.listdir(REPO / "script" / "nginx"):
                if nom.startswith("template_nginx") or nom == NGX_PY:
                    with self.subTest(nom):
                        self.assertEqual(
                            (REPO / "script" / "nginx" / nom).read_bytes(),
                            (
                                Path(kit) / "script" / "nginx" / nom
                            ).read_bytes(),
                        )
        self.assertLess(
            cmd.index("EL_NGX_DIR=$(mktemp -d)"), cmd.index(NGX_PY)
        )
        self.assertIn('rm -rf "$EL_NGX_DIR"', cmd)

    def test_the_kit_is_reproducible(self):
        self.assertEqual(
            todo()._qemu_nginx_cmd(access.HTTP),
            todo()._qemu_nginx_cmd(access.HTTP),
        )

    def test_the_generated_site_line_runs_against_the_kit(self):
        vu = {}
        for mode, attendu in (
            (access.SELF_SIGNED, "listen 443 ssl default_server;"),
            (access.HTTP, "listen 80 default_server;"),
            (access.LETSENCRYPT, "listen 80 default_server;"),
        ):
            with self.subTest(mode), tempfile.TemporaryDirectory() as kit:
                cmd = todo()._qemu_nginx_cmd(mode, DOMAINE, COURRIEL)
                deballe_kit(cmd, kit)
                conf = os.path.join(kit, "erplibre.conf")
                debut = cmd.index(f"sudo python3 {NGX_PY} --generate_nginx")
                ligne = cmd[debut : cmd.index(" ); then", debut)]
                valeurs = {
                    "$EL_NGX_CONF": conf,
                    "$EL_HOST": "vm-test",
                    "$EL_V": "18.0",
                    "$EL_WS": "8069",
                }
                argv = [valeurs.get(a, a) for a in shlex.split(ligne)[2:]]
                r = subprocess.run(
                    [sys.executable, *argv],
                    cwd=kit,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(0, r.returncode, r.stderr)
                texte = Path(conf).read_text()
                self.assertIn(attendu, texte)
                vu[mode] = texte
        # HTTP : le X-Forwarded-Proto de l'amont passe, le port reste.
        self.assertIn(ngx.FORWARDED_PROTO_MAP, vu[access.HTTP])
        self.assertNotIn("X-Forwarded-Proto $scheme", vu[access.HTTP])
        self.assertNotIn("X-Forwarded-Host $host;", vu[access.HTTP])
        # Auto-signé : le port 80 redirige tout nom, l'adresse comprise.
        self.assertIn(
            "return 301 https://$host$request_uri;", vu[access.SELF_SIGNED]
        )
        self.assertNotIn("return 404", vu[access.SELF_SIGNED])
        # Let's Encrypt garde le gabarit tel quel : certbot le réécrit.
        self.assertIn("X-Forwarded-Proto $scheme;", vu[access.LETSENCRYPT])

    def test_websocket_follows_the_workers(self):
        cmd = todo()._qemu_nginx_cmd(access.HTTP)
        self.assertIn("EL_WS=8072", cmd)
        self.assertIn("|| EL_WS=8069", cmd)
        self.assertIn('--default_port_websocket "$EL_WS"', cmd)


class TestLesFamilles(unittest.TestCase):
    """Un aiguillage par gestionnaire de paquets, avec ses noms."""

    def test_each_family_installs_nginx(self):
        cmd = todo()._qemu_nginx_cmd(access.SELF_SIGNED)
        for mgr, (base, _certbot) in TODO._QEMU_NGINX_PKGS.items():
            with self.subTest(mgr):
                self.assertIn(
                    f"command -v {mgr} >/dev/null 2>&1; then "
                    f"if ! {TODO._QEMU_NGINX_INSTALL[mgr]} {base}; then ",
                    cmd,
                )
        # certbot n'est posé que pour Let's Encrypt.
        for _base, certbot in TODO._QEMU_NGINX_PKGS.values():
            self.assertNotIn(certbot, cmd)

    def test_lets_encrypt_adds_certbot_per_family(self):
        cmd = todo()._qemu_nginx_cmd(access.LETSENCRYPT, DOMAINE, COURRIEL)
        for mgr, (base, certbot) in TODO._QEMU_NGINX_PKGS.items():
            with self.subTest(mgr):
                self.assertIn(
                    f"{TODO._QEMU_NGINX_INSTALL[mgr]} {base} {certbot}; ", cmd
                )
        self.assertIn("certbot-nginx", TODO._QEMU_NGINX_PKGS["pacman"][1])
        # certbot vient d'EPEL sur la famille RHEL.
        dnf = cmd[cmd.index("command -v dnf") :]
        self.assertLess(dnf.index("epel-release"), dnf.index("certbot"))

    def test_the_site_goes_where_the_family_reads_it(self):
        cmd = todo()._qemu_nginx_cmd(access.HTTP)
        self.assertIn("EL_NGX_CONF=/etc/nginx/sites-available/erplibre", cmd)
        self.assertIn("sudo rm -f /etc/nginx/sites-enabled/default", cmd)
        self.assertIn("EL_NGX_CONF=/etc/nginx/conf.d/erplibre.conf", cmd)
        self.assertIn("include /etc/nginx/conf.d/*.conf;", cmd)


class TestLeScriptNginx(unittest.TestCase):
    """Les trois options ajoutées à deploy_nginx_and_certbot.py."""

    def test_enabled_link_only_for_sites_available(self):
        self.assertEqual(
            "/etc/nginx/sites-enabled/erplibre",
            ngx.enabled_link("/etc/nginx/sites-available/erplibre"),
        )
        self.assertIsNone(ngx.enabled_link("/etc/nginx/conf.d/erplibre.conf"))

    def test_adapt_template(self):
        brut = (
            "    listen 443 ssl; # managed by Certbot\n"
            "    include /etc/letsencrypt/options-ssl-nginx.conf;\n"
            "    ssl_dhparam /etc/letsencrypt/ssl-dhparams.pem;\n"
            "    listen 80;\n"
        )
        self.assertEqual(brut, ngx.adapt_template(brut))
        fait = ngx.adapt_template(brut, True, True)
        self.assertIn("listen 443 ssl default_server;", fait)
        self.assertIn("listen 80 default_server;", fait)
        self.assertNotIn("letsencrypt", fait)

    def test_certbot_gets_an_argv_never_a_shell_line(self):
        self.assertEqual(
            [
                "sudo",
                "certbot",
                "--email",
                "a$(id)@example.org",
                "--non-interactive",
                "--agree-tos",
                "--nginx",
                "-d",
                DOMAINE,
                "-d",
                "www.example.org",
            ],
            ngx.certbot_argv(
                [DOMAINE, "www.example.org"], "a$(id)@example.org"
            ),
        )
        self.assertEqual(
            ["sudo", "certbot", "--nginx", "-d", DOMAINE],
            ngx.certbot_argv([DOMAINE]),
        )

    def test_the_self_signed_site_is_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = os.path.join(tmp, "erplibre.conf")
            subprocess.run(
                [
                    sys.executable,
                    "script/nginx/deploy_nginx_and_certbot.py",
                    "--generate_nginx",
                    "--default_server",
                    "--nginx_conf",
                    conf,
                    "--domain",
                    "vm-test",
                    "--odoo_version",
                    "18.0",
                    "--default_port_websocket",
                    "8069",
                    "--ssl_exist",
                    "--force_ssl_dir",
                    "/etc/ssl/erplibre",
                    "--no_certbot_options",
                ],
                cwd=REPO,
                check=True,
                capture_output=True,
            )
            texte = Path(conf).read_text()
        self.assertIn("ssl_certificate /etc/ssl/erplibre/fullchain.pem", texte)
        self.assertIn("listen 443 ssl default_server;", texte)
        self.assertNotIn("letsencrypt", texte)
        self.assertNotIn("8072", texte)


class TestLeSuivi(unittest.TestCase):
    VM = {"name": "vm-o", "ip": "192.0.2.8"}

    def test_the_url_follows_the_mode(self):
        for mode, url in (
            (None, "http://192.0.2.8:8069"),
            (access.DIRECT, "http://192.0.2.8:8069"),
            (access.SELF_SIGNED, "https://192.0.2.8/"),
            (access.HTTP, "http://192.0.2.8/"),
        ):
            with self.subTest(mode):
                vm = dict(self.VM, access=mode) if mode else self.VM
                self.assertEqual((None, url), mon.web_target(vm))
        vm = dict(self.VM, access=access.LETSENCRYPT, domain=DOMAINE)
        self.assertEqual((None, f"https://{DOMAINE}/"), mon.web_target(vm))

    def test_behind_proxmox_the_tunnel_reaches_nginx(self):
        for mode, cible in ((access.SELF_SIGNED, 443), (access.HTTP, 80)):
            with self.subTest(mode):
                m = access.get(mode)
                argv, url = mon.web_target(dict(self.VM, access=mode, pve=PVE))
                self.assertIn(f"{m.tunnel_port}:198.51.100.5:{cible}", argv)
                self.assertEqual(
                    f"{m.scheme}://127.0.0.1:{m.tunnel_port}/", url
                )
        # Let's Encrypt : le domaine, jamais un tunnel vers l'adresse.
        vm = dict(self.VM, access=access.LETSENCRYPT, domain=DOMAINE, pve=PVE)
        self.assertEqual((None, f"https://{DOMAINE}/"), mon.web_target(vm))
        # Direct : le tunnel de toujours, vers 8069.
        argv, _url = mon.web_target(dict(self.VM, pve=PVE))
        self.assertIn("18069:198.51.100.5:8069", argv)

    def _entrees(self, web, cmd=ODOO_18, prod=True):
        vu = {}
        t_ = todo()
        t_._qemu_import_module = lambda: object()
        t_._qemu_vm_meta = lambda nom, mod: ("ubuntu", "24.04", "amd64")

        def capture(vms, branche, remote):
            vu["vms"] = vms
            raise SystemExit

        with mock.patch.object(mon, "launch_installs", capture):
            with contextlib.suppress(SystemExit):
                t_._qemu_install_erplibre_monitored(
                    ["vm-o"],
                    "develop",
                    {"vm-o": "192.0.2.8"},
                    cmd,
                    prod,
                    web_access=web,
                )
        return vu["vms"]

    def test_the_manifest_entry_carries_the_mode(self):
        entree = self._entrees({"prod": True, **LE})[0]
        self.assertEqual(access.LETSENCRYPT, entree["access"])
        self.assertEqual(DOMAINE, entree["domain"])

    def test_direct_old_and_dev_entries_carry_nothing(self):
        for nom, web, prod in (
            ("direct", {"access": access.DIRECT}, True),
            ("ancienne", {"prod": True}, True),
            ("dev", {"access": access.SELF_SIGNED}, False),
        ):
            with self.subTest(nom):
                entree = self._entrees(web, prod=prod)[0]
                self.assertNotIn("access", entree)


class TestLeTestDUneVm(unittest.TestCase):
    """L'entrée « Tester une VM » des menus QEMU et Proxmox ouvre la page
    que « w » ouvre dans le suivi : browse_web sur l'entrée que le suivi a
    notée pour la VM, l'adresse relue au moment du test."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        patch = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)
        self.tunnels, self.lances, self.arretes = [], [], []

        class Proc:
            def terminate(proc):
                self.arretes.append(proc)

        def ouvre(argv):
            self.tunnels.append(argv)
            return Proc(), ""

        for cible, valeur in (
            ("open_tunnel", ouvre),
            ("system", lambda cmd: self.lances.append(cmd) or self.code),
        ):
            objet = mon.os if cible == "system" else mon
            patch = mock.patch.object(objet, cible, valeur)
            patch.start()
            self.addCleanup(patch.stop)
        self.code = 0

    def note(self, **entree):
        """Écrit une session du suivi qui porte `entree` pour vm-t."""
        dossier = self.home / ".erplibre" / "qemu-install" / "run-1"
        dossier.mkdir(parents=True)
        vm = {"name": "vm-t", "ip": "192.0.2.99", "user": "u1", **entree}
        (dossier / "session.json").write_text(json.dumps({"vms": [vm]}))

    def qemu(self):
        t_ = todo()
        t_._qemu_list_vms = lambda: None
        t_._qemu_domname = lambda nom: nom
        t_._qemu_domain_exists = lambda nom: True
        t_._qemu_vm_ip = lambda nom, timeout=0: "192.0.2.8"
        t_._qemu_choose_cli_browser = lambda: "w3m"
        sortie = io.StringIO()
        with (
            mock.patch("builtins.input", lambda _q: "vm-t"),
            contextlib.redirect_stdout(sortie),
        ):
            t_._qemu_test_vm()
        return sortie.getvalue()

    def pve(self):
        t_ = todo()
        t_._pve_pick_vm = lambda: {"vmid": 101, "name": "vm-t"}
        t_._pve_guest_ip = lambda vmid, attente=0: "198.51.100.5"
        t_._pve_host = lambda ask=True: {
            "target": "root@pve.example",
            "jump": "",
        }
        t_._qemu_choose_cli_browser = lambda: "w3m"
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            t_._pve_test_vm()
        return sortie.getvalue()

    def test_the_session_entry_is_returned_whole(self):
        self.note(app="dolibarr", identity="/k/id")
        entree = TODO._qemu_session_entry("vm-t")
        self.assertEqual(
            ("dolibarr", "/k/id"), (entree["app"], entree["identity"])
        )
        self.assertEqual("u1", TODO._qemu_session_user("vm-t"))
        self.assertEqual({}, TODO._qemu_session_entry("vm-absente"))
        self.assertEqual("", TODO._qemu_session_user("vm-absente"))

    def test_the_sessions_are_read_once_per_test(self):
        """L'entrée du suivi donne aussi le compte : les session.json ne
        sont parcourus qu'une fois, en QEMU comme derrière Proxmox."""
        self.note(app="dolibarr", identity="/k/id")
        vrai = QemuAccessMixin._qemu_session_entry
        for lance in (self.qemu, self.pve):
            with self.subTest(lance.__name__):
                appels = []

                def compte(*a, **k):
                    appels.append(a)
                    return vrai(*a, **k)

                with mock.patch.object(
                    QemuAccessMixin,
                    "_qemu_session_entry",
                    staticmethod(compte),
                ):
                    lance()
                self.assertEqual(1, len(appels))
        self.assertIn("u1@192.0.2.8", self.tunnels[0])

    def test_an_odoo_vm_without_entry_opens_8069_as_before(self):
        self.qemu()
        self.assertEqual([], self.tunnels)
        self.assertEqual(["w3m http://192.0.2.8:8069"], self.lances)

    def test_a_dolibarr_vm_goes_through_its_tunnel(self):
        self.note(app="dolibarr", identity="/k/id")
        self.qemu()
        (argv,) = self.tunnels
        self.assertIn(f"{qd.TUNNEL_PORT}:127.0.0.1:{qd.PORT}", argv)
        # L'adresse relue au moment du test, pas celle du déploiement.
        self.assertIn("u1@192.0.2.8", argv)
        self.assertEqual("/k/id", argv[argv.index("-i") + 1])
        self.assertEqual(
            [f"w3m http://127.0.0.1:{qd.TUNNEL_PORT}/"], self.lances
        )
        self.assertEqual(1, len(self.arretes))

    def test_an_nginx_vm_opens_nginx(self):
        self.note(access=access.SELF_SIGNED)
        self.qemu()
        self.assertEqual(["w3m https://192.0.2.8/"], self.lances)

    def test_a_failed_browser_prints_the_erp_hint(self):
        self.note(app="dolibarr")
        self.code = 256
        sortie = self.qemu()
        self.assertIn(
            t("Dolibarr does not answer in the VM. Check it there:"), sortie
        )

    def test_a_failed_tunnel_opens_no_page(self):
        self.note(app="dolibarr")
        with mock.patch.object(mon, "open_tunnel", lambda argv: (None, "x")):
            sortie = self.qemu()
        self.assertEqual([], self.lances)
        self.assertIn("⚠  x", sortie)

    def test_a_proxmox_odoo_vm_goes_through_the_host(self):
        self.pve()
        (argv,) = self.tunnels
        self.assertIn("18069:198.51.100.5:8069", argv)
        self.assertEqual("root@pve.example", argv[-1])
        self.assertEqual(["w3m http://127.0.0.1:18069"], self.lances)

    def test_a_proxmox_dolibarr_vm_jumps_through_the_host(self):
        self.note(
            app="dolibarr",
            pve={"target": "root@pve.example", "vmid": 101, "addr": "x"},
        )
        self.pve()
        (argv,) = self.tunnels
        self.assertIn(f"{qd.TUNNEL_PORT}:127.0.0.1:{qd.PORT}", argv)
        self.assertIn("root@pve.example", argv)
        # L'adresse relue de l'hôte, pas celle de l'entrée.
        self.assertIn("u1@198.51.100.5", argv)
        self.assertEqual(
            [f"w3m http://127.0.0.1:{qd.TUNNEL_PORT}/"], self.lances
        )

    def test_a_proxmox_entry_of_another_vmid_is_ignored(self):
        self.note(
            app="dolibarr",
            pve={"target": "root@pve.example", "vmid": 999},
        )
        self.pve()
        (argv,) = self.tunnels
        self.assertIn("18069:198.51.100.5:8069", argv)


class TestLeGuide(unittest.TestCase):
    def test_the_guide_tables_match_the_registry(self):
        # deploy_qemu.py reste autonome : sa table locale suit access.py.
        nginx = {m.key: m for m in access.MODES if m.nginx}
        self.assertEqual(set(nginx), set(dq.WEB_ACCESS_GUIDE))
        self.assertEqual(access.DIRECT, dq.WEB_ACCESS_DIRECT)
        for cle, (url, _fr, _en) in dq.WEB_ACCESS_GUIDE.items():
            with self.subTest(cle):
                m = nginx[cle]
                self.assertTrue(url.startswith(f"{m.scheme}://"), url)
                self.assertEqual(m.needs_domain, "{domain}" in url)

    def test_the_cli_accepts_every_mode(self):
        action = next(
            a for a in dq.build_parser()._actions if a.dest == "web_access"
        )
        self.assertEqual(set(access.ALL_KEYS), set(action.choices))
        self.assertEqual(access.DIRECT, action.default)

    def _motd(self, **kw):
        return dq.build_motd(
            "ubuntu", "24.04", "amd64", "en", "/opt/erplibre", "", "", **kw
        )

    def test_the_motd_gives_the_nginx_url(self):
        self.assertIn("https://<ip>/", self._motd(access=access.SELF_SIGNED))
        self.assertIn("http://<ip>/", self._motd(access=access.HTTP))
        txt = self._motd(access=access.LETSENCRYPT, domain=DOMAINE)
        self.assertIn(f"https://{DOMAINE}/", txt)
        self.assertIn("sudo systemctl reload nginx", txt)
        self.assertNotIn(":8069", txt)

    def test_direct_keeps_the_8069_line(self):
        self.assertEqual(self._motd(), self._motd(access=access.DIRECT))
        self.assertIn("http://<ip>:8069", self._motd())
        self.assertNotIn("nginx", self._motd())

    def test_the_motd_stays_within_80_columns(self):
        txt = self._motd(access=access.LETSENCRYPT, domain=DOMAINE)
        self.assertLessEqual(max(len(lg) for lg in txt.splitlines()), 80)

    def _parts(self, **kw):
        return todo()._qemu_build_deploy_parts(
            "ubuntu",
            "24.04",
            "amd64",
            "vm",
            4096,
            2,
            "40G",
            None,
            "develop",
            dry_run=True,
            prod=True,
            install_cmd=ODOO_18,
            **kw,
        )

    def test_the_deploy_command_names_the_mode(self):
        p = self._parts(web_access=access.LETSENCRYPT, web_domain=DOMAINE)
        self.assertEqual(access.LETSENCRYPT, p[p.index("--web-access") + 1])
        self.assertEqual(DOMAINE, p[p.index("--web-domain") + 1])
        self.assertNotIn("--web-access", self._parts())
        self.assertNotIn("--web-access", self._parts(web_access=access.DIRECT))


class TestLInvite(unittest.TestCase):
    def _ask(self, cmd, reponses):
        with mock.patch("builtins.input", side_effect=list(reponses)):
            with contextlib.redirect_stdout(io.StringIO()):
                return todo()._qemu_ask_access(cmd)

    def test_blank_is_self_signed(self):
        self.assertEqual(
            {"access": access.SELF_SIGNED, "domain": "", "email": ""},
            self._ask(ODOO_18, [""]),
        )

    def test_lets_encrypt_asks_again_until_valid(self):
        rang = str(1 + [m.key for m in access.MODES].index(access.LETSENCRYPT))
        self.assertEqual(
            {
                "access": access.LETSENCRYPT,
                "domain": DOMAINE,
                "email": COURRIEL,
            },
            self._ask(ODOO_18, [rang, "", "erp", DOMAINE, "admin", COURRIEL]),
        )

    def test_nothing_is_asked_without_modes(self):
        for cmd in (NON_ERP, qd.INSTALL_CMD):
            with self.subTest(cmd):
                self.assertEqual(access.DIRECT, self._ask(cmd, [])["access"])


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestLesFormulaires(unittest.TestCase):
    """Le champ « Accès web » sur les deux écrans, et ce qu'il produit."""

    def test_production_reveals_the_field_with_its_default(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    from textual.widgets import Checkbox

                    vu["avant"] = app.query_one("#f_access").display
                    vu["dev"] = app._form_values()["install"]["access"]
                    app.query_one("#f_prod", Checkbox).value = True
                    await pilote.pause()
                    await pilote.pause()
                    vu["apres"] = app.query_one("#f_access").display
                    vu["domaine"] = app.query_one("#f_access_domain").display
                    vu["install"] = app._form_values()["install"]

                vu = scenario(nom, ["ubuntu"], gestes)
                self.assertFalse(vu["avant"])
                self.assertEqual(access.DIRECT, vu["dev"])
                self.assertTrue(vu["apres"])
                self.assertFalse(vu["domaine"])
                self.assertEqual(access.SELF_SIGNED, vu["install"]["access"])

    def test_lets_encrypt_asks_for_the_domain_and_refuses_f5(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    from textual.widgets import Checkbox, Input, Select

                    app.query_one("#f_prod", Checkbox).value = True
                    await pilote.pause()
                    app.query_one("#f_access", Select).value = (
                        access.LETSENCRYPT
                    )
                    await pilote.pause()
                    await pilote.pause()
                    vu["champs"] = (
                        app.query_one("#f_access_domain").display,
                        app.query_one("#f_access_email").display,
                    )
                    with mock.patch.object(type(app), "notify") as dit:
                        app.action_deploy()
                        await pilote.pause()
                    vu["dit"] = " ".join(
                        str(c.args[0]) for c in dit.call_args_list
                    )
                    vu["refus"] = spec_rendue(nom, app)
                    app.query_one("#f_access_domain", Input).value = DOMAINE
                    app.query_one("#f_access_email", Input).value = COURRIEL
                    await pilote.pause()
                    vu["install"] = app._form_values()["install"]

                vu = scenario(nom, ["ubuntu"], gestes)
                self.assertEqual((True, True), vu["champs"])
                self.assertIsNone(vu["refus"])
                self.assertIn(t("Let's Encrypt needs a domain."), vu["dit"])
                self.assertEqual(
                    (access.LETSENCRYPT, DOMAINE, COURRIEL),
                    tuple(
                        vu["install"][k] for k in ("access", "domain", "email")
                    ),
                )

    def test_dolibarr_hides_the_field(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    from textual.widgets import Checkbox

                    app.query_one("#f_prod", Checkbox).value = True
                    await pilote.pause()
                    await commun(app, pilote, qd.APP_DOLIBARR)
                    vu["vu"] = app.query_one("#f_access").display
                    vu["access"] = app._form_values()["install"]["access"]

                vu = scenario(nom, ["ubuntu"], gestes)
                self.assertFalse(vu["vu"])
                self.assertEqual(access.DIRECT, vu["access"])

    def test_an_old_prod_snapshot_replays_as_direct(self):
        # Un instantané d'historique de production pris avant le champ.
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    from textual.widgets import Checkbox

                    app.query_one("#f_prod", Checkbox).value = True
                    await pilote.pause()
                    app._hist_prepare({"widgets": {"f_prod": True}})
                    app._sync_access()
                    vu["install"] = app._form_values()["install"]

                vu = scenario(nom, ["ubuntu"], gestes)
                self.assertTrue(vu["install"]["prod"])
                self.assertEqual(access.DIRECT, vu["install"]["access"])

    def test_a_nixos_row_says_why_until_direct(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    from textual.widgets import Checkbox, Select

                    app.query_one("#f_prod", Checkbox).value = True
                    await pilote.pause()
                    await pilote.pause()
                    i = next(
                        k
                        for k, r in enumerate(app.rows)
                        if r["vm"]["distro"] == "nixos"
                    )
                    vu["avant"] = app._row_head(i, app.rows[i])
                    app.query_one("#f_access", Select).value = access.DIRECT
                    await pilote.pause()
                    await pilote.pause()
                    vu["apres"] = app._row_head(i, app.rows[i])

                vu = scenario(nom, ["ubuntu", "nixos"], gestes)
                self.assertIn(f"✗ {t(access.NIXOS_REFUSAL)}", vu["avant"])
                self.assertNotIn("✗", vu["apres"])


class TestLeScriptNginxEnPlus(unittest.TestCase):
    """--behind_tls_proxy, --redirect_any_host et le lien sites-enabled :
    les appelants qui ne les passent pas reçoivent le site d'avant."""

    GABARIT = REPO / "script" / "nginx" / "template_nginx_odoo_18.0.txt"
    GABARIT_SSL = (
        REPO / "script" / "nginx" / "template_nginx_ssl_odoo_18.0.txt"
    )

    def test_behind_tls_proxy_forwards_the_upstream_proto_and_port(self):
        brut = self.GABARIT.read_text()
        self.assertEqual(brut, ngx.adapt_template(brut))
        fait = ngx.adapt_template(brut, behind_tls_proxy=True)
        self.assertTrue(fait.startswith(ngx.FORWARDED_PROTO_MAP))
        self.assertIn("default $http_x_forwarded_proto;", fait)
        self.assertIn("''      $scheme;", fait)
        self.assertEqual(
            brut.count("X-Forwarded-Proto $scheme;"),
            fait.count("X-Forwarded-Proto $erplibre_forwarded_proto;"),
        )
        self.assertEqual(
            brut.count("X-Forwarded-Host $host;"),
            fait.count("X-Forwarded-Host $http_host;"),
        )
        self.assertNotIn("X-Forwarded-Proto $scheme;", fait)

    def test_redirect_any_host_only_on_request(self):
        brut = self.GABARIT_SSL.read_text()
        self.assertIn("return 404; # managed by Certbot", brut)
        self.assertEqual(brut, ngx.adapt_template(brut))
        fait = ngx.adapt_template(brut, redirect_any_host=True)
        self.assertNotIn("return 404", fait)
        self.assertIn("return 301 https://$host$request_uri;", fait)

    def test_link_site_creates_the_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = os.path.join(tmp, "sites-available", "erplibre")
            os.makedirs(os.path.dirname(site))
            Path(site).write_text("x")
            lien = os.path.join(tmp, "sites-enabled", "erplibre")
            ngx.link_site(site, lien)
            self.assertEqual(site, os.readlink(lien))

    def test_link_site_replaces_a_dangling_link_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = os.path.join(tmp, "site")
            Path(site).write_text("x")
            lien = os.path.join(tmp, "lien")
            os.symlink(os.path.join(tmp, "absent"), lien)
            ngx.link_site(site, lien)
            self.assertEqual(site, os.readlink(lien))
            autre = os.path.join(tmp, "autre")
            Path(autre).write_text("y")
            ngx.link_site(autre, lien)
            self.assertEqual(site, os.readlink(lien))

    def test_the_script_writes_the_site_when_sites_enabled_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            dispo = os.path.join(tmp, "sites-available")
            os.makedirs(dispo)
            conf = os.path.join(dispo, "erplibre")
            r = subprocess.run(
                [
                    sys.executable,
                    NGX_PY,
                    "--generate_nginx",
                    "--nginx_conf",
                    conf,
                    "--domain",
                    "vm-test",
                ],
                cwd=REPO,
                capture_output=True,
                text=True,
            )
            self.assertEqual(0, r.returncode, r.stderr)
            lien = os.path.join(tmp, "sites-enabled", "erplibre")
            self.assertEqual(conf, os.readlink(lien))


class TestLeBlocNginxEnPlus(unittest.TestCase):
    def test_proxy_mode_survives_a_regenerated_config(self):
        # generate_config.sh réécrit config.conf : --proxy-mode passe aussi
        # par un complément de l'unité, qui reprend sa commande.
        cmd = todo()._qemu_nginx_cmd(access.SELF_SIGNED)
        self.assertIn(TODO._QEMU_SVC_DROPIN, cmd)
        self.assertIn("ExecStart=\\nExecStart=%s --proxy-mode", cmd)
        self.assertIn(f'"{TODO._QEMU_SVC_EXEC}"', cmd)
        self.assertLess(
            cmd.index("daemon-reload"),
            cmd.index("sudo systemctl restart erplibre.service"),
        )
        self.assertIn(
            f"ExecStart={TODO._QEMU_SVC_EXEC}\n",
            todo()._qemu_odoo_service_cmd(True),
        )
        # EL_INSTALL_NGINX n'est pas posé : il lierait Odoo à 127.0.0.1.
        self.assertNotIn("EL_INSTALL_NGINX", cmd)

    def test_the_dropin_is_a_valid_unit_fragment(self):
        cmd = todo()._qemu_nginx_cmd(access.HTTP)
        debut = cmd.index("printf '[Service]")
        printf = cmd[debut : cmd.index(" | sudo tee", debut)]
        r = subprocess.run(
            ["bash", "-c", f"SVC_DIR=/opt/erplibre; {printf}"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(
            "[Service]\nExecStart=\n"
            "ExecStart=/bin/bash /opt/erplibre/run.sh --proxy-mode\n",
            r.stdout,
        )

    def test_each_mode_passes_its_site_options(self):
        auto = todo()._qemu_nginx_cmd(access.SELF_SIGNED)
        http = todo()._qemu_nginx_cmd(access.HTTP)
        le = todo()._qemu_nginx_cmd(access.LETSENCRYPT, DOMAINE, COURRIEL)
        self.assertIn("--redirect_any_host", auto)
        self.assertNotIn("--behind_tls_proxy", auto)
        self.assertIn("--behind_tls_proxy", http)
        self.assertNotIn("--redirect_any_host", http)
        for option in ("--behind_tls_proxy", "--redirect_any_host"):
            self.assertNotIn(option, le)

    def test_a_failed_package_install_stops_with_its_names(self):
        cmd = todo()._qemu_nginx_cmd(access.LETSENCRYPT, DOMAINE, COURRIEL)
        for mgr, (base, certbot) in TODO._QEMU_NGINX_PKGS.items():
            with self.subTest(mgr):
                self.assertIn(
                    t("nginx: packages not installed: %s")
                    % f"{base} {certbot}",
                    cmd,
                )

    def test_opensuse_names_its_default_python_flavour(self):
        self.assertEqual(
            "python3-certbot-nginx", TODO._QEMU_NGINX_PKGS["zypper"][1]
        )

    def test_one_firewalld_helper_for_rdp_and_nginx(self):
        nginx = todo()._qemu_nginx_cmd(access.HTTP)
        self.assertIn(
            TODO._qemu_firewall_cmd(
                ("http", "https"),
                t("firewalld: http and https opened"),
                t("firewalld: http and https not opened"),
            ),
            nginx,
        )
        rdp = TODO._qemu_firewall_rdp_cmd()
        self.assertIn("firewall-offline-cmd --add-service=rdp ", rdp)
        ok, err = bash_ok(rdp)
        self.assertTrue(ok, err)


class TestLInviteNixos(unittest.TestCase):
    def _ask(self, distros, reponses):
        sortie = io.StringIO()
        with mock.patch("builtins.input", side_effect=list(reponses)) as lu:
            with contextlib.redirect_stdout(sortie):
                choix = todo()._qemu_ask_access(ODOO_18, distros)
        return choix, lu.call_count, sortie.getvalue()

    def test_only_nixos_gets_direct_without_a_question(self):
        choix, questions, _ = self._ask(["nixos", "nixos"], [])
        self.assertEqual(access.DIRECT, choix["access"])
        self.assertEqual(0, questions)

    def test_a_mixed_fleet_defaults_to_direct(self):
        choix, questions, _ = self._ask(["ubuntu", "nixos"], [""])
        self.assertEqual(access.DIRECT, choix["access"])
        self.assertEqual(1, questions)

    def test_a_mixed_fleet_refuses_nginx_at_once(self):
        cles = [m.key for m in access.MODES]
        rang_auto = str(1 + cles.index(access.SELF_SIGNED))
        rang_direct = str(1 + cles.index(access.DIRECT))
        choix, questions, sortie = self._ask(
            ["ubuntu", "nixos"], [rang_auto, rang_direct]
        )
        self.assertEqual(access.DIRECT, choix["access"])
        self.assertEqual(2, questions)
        self.assertIn(t(access.NIXOS_REFUSAL), sortie)

    def test_no_nixos_keeps_the_default(self):
        choix, _q, _s = self._ask(["ubuntu"], [""])
        self.assertEqual(access.SELF_SIGNED, choix["access"])


class TestLAccesParVm(unittest.TestCase):
    """Chaque VM peut porter son propre accès web (VM_ACCESS_KEYS)."""

    AUTRE = "shop.example.org"

    def _spec(self, *vms, **install):
        bloc = {"branch": "develop", "prod": True, "cmd": ODOO_18, **install}
        return {
            "install": bloc,
            "vms": [
                {"name": f"vm-{i}", "distro": "ubuntu", **vm}
                for i, vm in enumerate(vms)
            ],
        }

    def test_a_vm_overrides_the_mode_and_follows_the_rest(self):
        s = self._spec(
            {"access": access.LETSENCRYPT, "access_domain": DOMAINE},
            {},
            access=access.SELF_SIGNED,
            email=COURRIEL,
        )
        install = s["install"]
        # Le courriel, que la VM ne porte pas, vient du bloc.
        self.assertEqual(
            {
                "access": access.LETSENCRYPT,
                "domain": DOMAINE,
                "email": COURRIEL,
            },
            erp.vm_access_fields(s["vms"][0], install),
        )
        self.assertEqual(
            access.SELF_SIGNED, erp.vm_access(s["vms"][1], install)
        )
        self.assertEqual(["vm-0"], list(erp.vm_access_map(s["vms"], install)))

    def test_an_override_does_not_beat_development_or_dolibarr(self):
        vm = {"name": "vm-0", "access": access.HTTP}
        self.assertEqual(
            access.DIRECT, erp.vm_access(vm, {"prod": False, "cmd": ODOO_18})
        )
        self.assertEqual(
            access.DIRECT,
            erp.vm_access(
                dict(vm, install_cmd=qd.INSTALL_CMD),
                {"prod": True, "cmd": ODOO_18},
            ),
        )

    def test_lets_encrypt_on_several_vms_with_their_own_domains(self):
        s = self._spec(
            {"access_domain": DOMAINE},
            {"access_domain": self.AUTRE},
            access=access.LETSENCRYPT,
            email=COURRIEL,
        )
        self.assertEqual([], erp.install_refusals(s))

    def test_the_same_domain_on_two_vms_is_refused(self):
        s = self._spec(
            {"access": access.LETSENCRYPT, "access_domain": DOMAINE},
            {"access": access.LETSENCRYPT, "access_domain": DOMAINE.upper()},
            access=access.SELF_SIGNED,
            email=COURRIEL,
        )
        refus = erp.install_refusals(s)
        self.assertEqual(1, len(refus))
        self.assertIn(DOMAINE, refus[0])
        self.assertIn("vm-0, vm-1", refus[0])

    def test_each_vm_is_judged_on_its_own_fields(self):
        s = self._spec(
            {},
            {"access": access.LETSENCRYPT},
            access=access.SELF_SIGNED,
        )
        refus = erp.install_refusals(s)
        domaine = t("Let's Encrypt needs a domain.")
        courriel = t("Let's Encrypt needs an admin email.")
        self.assertEqual([f"vm-1: {domaine}", f"vm-1: {courriel}"], refus)

    def test_a_nixos_vm_may_stay_direct_beside_an_nginx_one(self):
        s = self._spec(
            {}, {"access": access.DIRECT}, access=access.SELF_SIGNED
        )
        s["vms"][1]["distro"] = "nixos"
        self.assertEqual([], erp.install_refusals(s))

    def test_each_vm_gets_its_own_remote_command_and_entry(self):
        vu = {}
        t_ = todo()
        t_._qemu_import_module = lambda: object()
        t_._qemu_vm_meta = lambda nom, mod: ("ubuntu", "24.04", "amd64")

        def capture(vms, branche, remote):
            vu["vms"] = vms
            raise SystemExit

        install = {"prod": True, "cmd": ODOO_18, "access": access.SELF_SIGNED}
        web_map = {
            "vm-b": {"access": access.LETSENCRYPT, **LE},
        }
        with mock.patch.object(mon, "launch_installs", capture):
            with contextlib.suppress(SystemExit):
                t_._qemu_install_erplibre_monitored(
                    ["vm-a", "vm-b"],
                    "develop",
                    {"vm-a": "192.0.2.8", "vm-b": "192.0.2.9"},
                    ODOO_18,
                    True,
                    web_access=install,
                    web_map=web_map,
                )
        a, b = vu["vms"]
        self.assertEqual(access.SELF_SIGNED, a["access"])
        self.assertNotIn("domain", a)
        self.assertEqual(access.LETSENCRYPT, b["access"])
        self.assertEqual(DOMAINE, b["domain"])
        self.assertNotIn("--run_certbot", a["remote_cmd"])
        self.assertIn("--run_certbot", b["remote_cmd"])

    def test_the_guide_gets_the_vm_domain(self):
        vm = {
            "name": "vm-0",
            "access": access.LETSENCRYPT,
            "access_domain": self.AUTRE,
        }
        install = {"prod": True, "cmd": ODOO_18, **LE}
        self.assertEqual(
            self.AUTRE, erp.vm_access_fields(vm, install)["domain"]
        )


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestLesRangees(unittest.TestCase):
    """L'accès web propre à une rangée, sur les deux écrans."""

    def test_a_row_takes_lets_encrypt_with_its_domain(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    from textual.widgets import Checkbox, Input, Select

                    vu["avant"] = app.query_one("#va0").display
                    app.query_one("#f_prod", Checkbox).value = True
                    await pilote.pause()
                    await pilote.pause()
                    vu["prod"] = app.query_one("#va0").display
                    vu["dom_avant"] = app.query_one("#v0_adom").display
                    app.query_one("#v0_access", Select).value = (
                        access.LETSENCRYPT
                    )
                    await pilote.pause()
                    await pilote.pause()
                    vu["dom"] = app.query_one("#v0_adom").display
                    app.query_one("#v0_adom", Input).value = DOMAINE
                    app.query_one("#v0_amail", Input).value = COURRIEL
                    await pilote.pause()
                    await pilote.pause()
                    vu["spec"] = build_spec_of(nom, app)
                    with mock.patch.object(type(app), "notify") as dit:
                        app.action_deploy()
                        await pilote.pause()
                    vu["dit"] = [str(c.args[0]) for c in dit.call_args_list]
                    vu["rendue"] = spec_rendue(nom, app)

                vu = scenario(nom, ["ubuntu"], gestes)
                self.assertFalse(vu["avant"])
                self.assertTrue(vu["prod"])
                self.assertFalse(vu["dom_avant"])
                self.assertTrue(vu["dom"])
                vm = vu["spec"]["vms"][0]
                self.assertEqual(
                    (access.LETSENCRYPT, DOMAINE, COURRIEL),
                    (vm["access"], vm["access_domain"], vm["access_email"]),
                )
                self.assertEqual(
                    access.SELF_SIGNED, vu["spec"]["install"]["access"]
                )
                self.assertIsNotNone(vu["rendue"], vu["dit"])

    def test_the_common_choice_takes_the_rows_back(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    from textual.widgets import Checkbox, Select

                    app.query_one("#f_prod", Checkbox).value = True
                    await pilote.pause()
                    await pilote.pause()
                    app.query_one("#v0_access", Select).value = access.HTTP
                    await pilote.pause()
                    await pilote.pause()
                    vu["surcharge"] = copy.deepcopy(app.overrides)
                    app.query_one("#f_access", Select).value = access.DIRECT
                    await pilote.pause()
                    await pilote.pause()
                    vu["apres"] = app.rows[0]["vm"]["access"]
                    vu["montre"] = app.query_one("#v0_access", Select).value

                vu = scenario(nom, ["ubuntu"], gestes)
                (surcharge,) = vu["surcharge"].values()
                self.assertEqual(access.HTTP, surcharge["access"])
                self.assertEqual("", vu["apres"])
                self.assertEqual(access.DIRECT, vu["montre"])


def build_spec_of(nom, app):
    """La spec que l'écran `nom` bâtit de ses valeurs, sans déployer."""
    if nom == "qemu":
        from script.todo.deploy_form_lib import build_spec
    else:
        from script.todo.proxmox_deploy_form import build_spec
    return build_spec(app.vms, (), app._form_values())


if __name__ == "__main__":
    unittest.main(verbosity=2)
