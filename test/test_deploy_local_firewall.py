#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le pare-feu du moteur de déploiement local (firewall.py).

Ce que ces tests gardent, sans jamais lancer ufw, firewalld, nft ni sudo :

- la sonde se relit sur des sorties types (Debian, Ubuntu, Fedora, Arch,
  hôte nu, compte sans sudo), adresse SSH IPv4 encapsulée comprise ;
- le choix de l'outil, les ports SSH, le mode et le délai de la garde ;
- les règles voulues et leurs avertissements, le refus de verrouillage ;
- le rapprochement des règles ufw étrangères, gardées ou refusées ;
- le rendu firewalld, nftables, des unités et des scripts de la garde
  (ces derniers vérifiés par `sh -n`, sans les exécuter) ;
- le fichier d'état, les installations de paquets, les lignes d'état.
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

from script.deploy_local import firewall as fwm
from script.deploy_local.common import (
    HostFacts,
    MissingDependency,
    ValidationError,
)
from script.deploy_local.firewall import (
    FirewallConfig,
    FirewallFacts,
    FirewallRule,
    RuleSet,
    WorkspaceExposure,
)

SSH_LINE = "ssh_connection=::ffff:192.0.2.10 50022 ::ffff:198.51.100.7 22"

DEBIAN_UFW_INACTIVE = (
    """\
priv=1
ufw=1
ufw_version=0.36.2
ufw_enabled=0
ufw_default_in=DROP
ufw_ipv6=yes
ufw_active=0
firewalld=0
firewalld_runtime_differs=0
nft=1
nft_path=/usr/sbin/nft
nft_table=0
nft_unit=not-found
iptables=1
systemd_run=1
sshd_t_port=22
sshd_conf_port=22
sshd_listen=22
listen=0.0.0.0:22
listen=[::]:22
listen=127.0.0.1:5432
listen=0.0.0.0:8069
udp_listen=0.0.0.0:68
udp_listen=127.0.0.53%lo:53
bridge=docker0
rollback_armed=0
guard_pending=0
guard_fired=0
"""
    + SSH_LINE
)

UBUNTU_UFW_ACTIVE = (
    """\
priv=1
ufw=1
ufw_version=0.36.1
ufw_enabled=1
ufw_default_in=DROP
ufw_ipv6=yes
ufw_active=1
ufw_added=ufw allow 22/tcp
firewalld=0
firewalld_runtime_differs=0
nft=1
nft_path=/usr/sbin/nft
nft_table=0
iptables=1
systemd_run=1
sshd_t_port=22
ssh_socket=22
listen=0.0.0.0:22
listen=[::]:80
udp_listen=0.0.0.0:5353
bridge=lxdbr0
rollback_armed=0
guard_pending=0
guard_fired=0
fw_status=Status: active
fw_status=Default: deny (incoming), allow (outgoing), deny (routed)
"""
    + SSH_LINE
)

FEDORA_FIREWALLD = (
    """\
priv=1
ufw=0
firewalld=1
firewalld_version=1.3.4
firewalld_state=1
firewalld_zone=public
firewalld_target=default
firewalld_service=ssh
firewalld_service=dhcpv6-client
firewalld_policy=0
firewalld_runtime_differs=0
nft=1
nft_path=/usr/sbin/nft
nft_table=0
iptables=1
systemd_run=1
sshd_t_port=22
listen=0.0.0.0:22
udp_listen=[fe80::1%eth0]:546
rollback_armed=0
guard_pending=0
guard_fired=0
"""
    + SSH_LINE
)

ARCH_NFT = (
    """\
priv=1
ufw=0
firewalld=0
firewalld_runtime_differs=0
nft=1
nft_path=/usr/bin/nft
nft_table=0
iptables=0
systemd_run=1
sshd_t_port=2222
sshd_conf_port=2222
listen=0.0.0.0:2222
udp_listen=0.0.0.0:68
bridge=virbr0
rollback_armed=0
guard_pending=0
guard_fired=0
"""
    + SSH_LINE
)

NOTHING = (
    """\
priv=1
ufw=0
firewalld=0
firewalld_runtime_differs=0
nft=0
nft_table=0
iptables=0
systemd_run=1
udp_listen=0.0.0.0:68
rollback_armed=0
guard_pending=0
guard_fired=0
"""
    + SSH_LINE
)

UNPRIVILEGED = (
    """\
priv=0
ufw=1
ufw_version=0.36.2
ufw_enabled=1
ufw_default_in=DROP
ufw_ipv6=yes
firewalld=0
nft=1
nft_path=/usr/sbin/nft
iptables=1
systemd_run=1
sshd_conf_port=22
listen=0.0.0.0:22
udp_listen=0.0.0.0:68
bridge=docker0
rollback_armed=0
"""
    + SSH_LINE
)

OURS_SSH = (
    "ufw allow from 203.0.113.0/24 to any port 22 proto tcp comment"
    " 'erplibre:ssh:allow:tcp/22:203.0.113.0/24'"
)
OURS_DENY = "ufw deny 22/tcp comment 'erplibre:ssh-deny:deny:tcp/22:any'"


def _facts(text):
    return fwm.parse_probe(text)


def _host(os_id="debian", like=None, nopasswd=True, target="local"):
    return HostFacts(
        target=target,
        os_id=os_id,
        os_like=list(like or []),
        sudo_nopasswd=nopasswd,
    )


def _ws(path, mode="git", ports=(8069, 8072), nginx=False, bind=None, **kw):
    return WorkspaceExposure(
        path=path,
        mode=mode,
        ports=list(ports),
        behind_nginx=nginx,
        bind=bind,
        **kw,
    )


def _keys(messages):
    return [m.key for m in messages]


class TestParseProbe(unittest.TestCase):
    def test_debian_ufw_inactive(self):
        fw = _facts(DEBIAN_UFW_INACTIVE)
        self.assertTrue(fw.privileged)
        self.assertTrue(fw.ufw)
        self.assertEqual(fw.ufw_version, "0.36.2")
        self.assertFalse(fw.ufw_enabled)
        self.assertFalse(fw.ufw_active)
        self.assertEqual(fw.ufw_default_incoming, "deny")
        self.assertTrue(fw.ufw_ipv6)
        self.assertEqual(fw.nft_path, "/usr/sbin/nft")
        self.assertFalse(fw.nft_table)
        self.assertEqual(fw.sshd_ports, [22])
        self.assertIn(("::", 22), fw.listen)
        self.assertIn(("0.0.0.0", 8069), fw.listen)
        self.assertIn(("127.0.0.53%lo", 53), fw.udp_listen)
        self.assertEqual(fw.bridges, ["docker0"])
        self.assertFalse(fw.guard_pending)
        self.assertFalse(fw.guard_fired)
        self.assertFalse(fw.firewalld_runtime_differs)

    def test_mapped_ssh_client_is_ipv4(self):
        fw = _facts(DEBIAN_UFW_INACTIVE)
        self.assertEqual(fw.ssh_client, "192.0.2.10")
        self.assertEqual(fw.ssh_server_addr, "198.51.100.7")
        self.assertEqual(fw.ssh_server_port, 22)

    def test_ubuntu_foreign_rule_and_status(self):
        fw = _facts(UBUNTU_UFW_ACTIVE)
        self.assertTrue(fw.ufw_active)
        self.assertEqual(fw.ufw_added, ["ufw allow 22/tcp"])
        self.assertEqual(fw.ssh_socket_ports, [22])
        self.assertEqual(fw.raw_status[0], "Status: active")

    def test_fedora_firewalld(self):
        fw = _facts(FEDORA_FIREWALLD)
        self.assertTrue(fw.firewalld_running)
        self.assertEqual(fw.firewalld_zone, "public")
        self.assertEqual(fw.firewalld_zone_target, "default")
        self.assertEqual(fw.firewalld_zone_services, ["ssh", "dhcpv6-client"])
        self.assertFalse(fw.firewalld_policy)
        self.assertEqual(fw.version_tuple("firewalld"), (1, 3, 4))
        self.assertIn(("fe80::1%eth0", 546), fw.udp_listen)

    def test_unprivileged_leaves_unknown(self):
        fw = _facts(UNPRIVILEGED)
        self.assertFalse(fw.privileged)
        self.assertIsNone(fw.ufw_active)
        self.assertTrue(fw.ufw_enabled)
        self.assertIsNone(fw.nft_table)
        self.assertIsNone(fw.guard_pending)
        self.assertIsNone(fw.guard_fired)
        self.assertEqual(fw.ufw_added, [])

    def test_garbage_never_raises(self):
        fw = fwm.parse_probe("garbage\n=\nlisten=nope\nstate_json={\x00")
        self.assertIsNone(fw.privileged)
        self.assertEqual(fw.listen, [])
        self.assertIsNone(fw.state)
        self.assertIsInstance(fwm.parse_probe(None), FirewallFacts)

    def test_state_json_line(self):
        state = {"schema": 1, "backend": "ufw", "rules": []}
        fw = fwm.parse_probe("state_json=" + json.dumps(state))
        self.assertEqual(fw.state["backend"], "ufw")

    def test_to_dict_roundtrip(self):
        fw = _facts(DEBIAN_UFW_INACTIVE)
        data = json.loads(json.dumps(fw.to_dict()))
        self.assertEqual(FirewallFacts.from_dict(data), fw)

    def test_gather_uses_runner_capture(self):
        calls = []

        class FakeRunner:
            def capture(self, argv, sudo=False, timeout=10, stdin=None):
                calls.append((argv, sudo, stdin))
                if argv == fwm.SSH_CONNECTION_ARGV:
                    return 0, SSH_LINE + "\n"
                return 0, ARCH_NFT.replace(SSH_LINE, "")

        fw = fwm.gather(FakeRunner(), privileged=True)
        self.assertEqual(calls[0][0], fwm.SSH_CONNECTION_ARGV)
        self.assertFalse(calls[0][1])
        self.assertEqual(calls[1][0], ["sh", "-s"])
        self.assertTrue(calls[1][1])
        self.assertEqual(calls[1][2], fwm.PROBE_SCRIPT)
        self.assertEqual(fw.ssh_client, "192.0.2.10")
        self.assertEqual(fw.sshd_ports, [2222])

    @unittest.skipUnless(shutil.which("sh"), "sh absent")
    def test_probe_script_parses(self):
        done = subprocess.run(
            ["sh", "-n"],
            input=fwm.PROBE_SCRIPT,
            text=True,
            capture_output=True,
        )
        self.assertEqual(done.returncode, 0, done.stderr)


class TestDetectBackend(unittest.TestCase):
    def test_matrix(self):
        cases = [
            (DEBIAN_UFW_INACTIVE, "debian", "ufw"),
            (UBUNTU_UFW_ACTIVE, "ubuntu", "ufw"),
            (FEDORA_FIREWALLD, "fedora", "firewalld"),
            (ARCH_NFT, "arch", "nftables"),
            (NOTHING, "debian", "ufw"),
            (NOTHING, "fedora", "firewalld"),
            (NOTHING, "arch", "nftables"),
            (NOTHING, "opensuse-leap", "nftables"),
        ]
        for text, os_id, expected in cases:
            with self.subTest(os_id=os_id, expected=expected):
                backend, warnings = fwm.detect_backend(
                    _facts(text), _host(os_id)
                )
                self.assertEqual(backend, expected)
                self.assertEqual(warnings, [])

    def test_os_like_fallback(self):
        backend, _ = fwm.detect_backend(
            _facts(NOTHING), _host("linuxmint", like=["ubuntu", "debian"])
        )
        self.assertEqual(backend, "ufw")

    def test_nothing_unknown_os(self):
        with self.assertRaises(ValidationError) as ctx:
            fwm.detect_backend(_facts(NOTHING), _host("plan9"))
        self.assertIn("No firewall tool", ctx.exception.key)

    def test_two_active(self):
        fw = _facts(UBUNTU_UFW_ACTIVE)
        fw.firewalld = True
        fw.firewalld_running = True
        with self.assertRaises(ValidationError) as ctx:
            fwm.detect_backend(fw, _host("ubuntu"))
        self.assertEqual(
            ctx.exception.key,
            "Two firewalls are active: {first} and {second}; choose one",
        )

    def test_forced_warns_about_other_active(self):
        backend, warnings = fwm.detect_backend(
            _facts(UBUNTU_UFW_ACTIVE), _host("ubuntu"), "nftables"
        )
        self.assertEqual(backend, "nftables")
        self.assertEqual(
            warnings[0].key, "{tool} is also active: its rules still apply"
        )
        self.assertEqual(warnings[0].params, {"tool": "ufw"})

    def test_forced_unknown(self):
        with self.assertRaises(ValidationError) as ctx:
            fwm.detect_backend(_facts(NOTHING), _host(), "pf")
        self.assertEqual(
            ctx.exception.key, "Unknown firewall backend: {backend}"
        )

    def test_version_floors(self):
        fw = _facts(DEBIAN_UFW_INACTIVE)
        fw.ufw_version = "0.35"
        with self.assertRaises(ValidationError) as ctx:
            fwm.detect_backend(fw, _host())
        self.assertIn("0.36 or newer", ctx.exception.key)
        fw = _facts(FEDORA_FIREWALLD)
        fw.firewalld_version = "0.8.2"
        with self.assertRaises(ValidationError) as ctx:
            fwm.detect_backend(fw, _host("fedora"))
        self.assertIn("0.9 or newer", ctx.exception.key)
        fw.firewalld_version = None
        self.assertEqual(
            fwm.detect_backend(fw, _host("fedora"))[0], "firewalld"
        )

    def test_is_active(self):
        fw = _facts(UNPRIVILEGED)
        self.assertTrue(fwm.is_active(fw, "ufw"))
        self.assertIsNone(fwm.is_active(fw, "nftables"))
        self.assertIsNone(fwm.is_active(fw, "firewalld"))
        fw = _facts(UBUNTU_UFW_ACTIVE)
        fw.ufw_enabled = False
        self.assertTrue(fwm.is_active(fw, "ufw"))


class TestSshAndGuard(unittest.TestCase):
    def test_ssh_ports_union(self):
        fw = FirewallFacts(
            sshd_ports=[22],
            ssh_socket_ports=[2222],
            sshd_listen_ports=[22],
            sshd_config_ports=[2200],
            ssh_server_port=22,
        )
        self.assertEqual(fwm.ssh_ports(fw), ([22, 2200, 2222], []))

    def test_ssh_ports_default(self):
        ports, warnings = fwm.ssh_ports(FirewallFacts())
        self.assertEqual(ports, [22])
        self.assertEqual(
            _keys(warnings), ["SSH port not detected: 22 assumed"]
        )

    def test_ssh_ports_configured(self):
        fw = _facts(DEBIAN_UFW_INACTIVE)
        self.assertEqual(fwm.ssh_ports(fw, [2222, 22, 2222]), ([22, 2222], []))
        with self.assertRaises(ValidationError):
            fwm.ssh_ports(fw, [70000])

    def test_guard_mode(self):
        fw = _facts(DEBIAN_UFW_INACTIVE)
        self.assertEqual(fwm.guard_mode("ssh:exemple@example.test", fw), "ssh")
        self.assertEqual(fwm.guard_mode("local", fw), "prompt")
        self.assertEqual(fwm.guard_mode("local", FirewallFacts()), "none")

    def test_guard_delay(self):
        cfg = FirewallConfig()
        tty = _host(nopasswd=False)
        self.assertEqual(fwm.guard_delay(cfg, tty, "ssh"), 10)
        self.assertEqual(fwm.guard_delay(cfg, _host(), "ssh"), 5)
        self.assertEqual(fwm.guard_delay(cfg, tty, "prompt"), 5)
        cfg.guard_minutes = 5
        with self.assertRaises(ValidationError) as ctx:
            fwm.guard_delay(cfg, tty, "ssh")
        self.assertEqual(ctx.exception.params, {"minutes": 10})
        cfg.guard_minutes = 3
        self.assertEqual(fwm.guard_delay(cfg, _host(), "ssh"), 3)

    def test_require(self):
        with self.assertRaises(ValidationError):
            fwm.require_privileged(_facts(UNPRIVILEGED))
        fwm.require_privileged(_facts(DEBIAN_UFW_INACTIVE))
        fw = _facts(DEBIAN_UFW_INACTIVE)
        fwm.require_no_pending_guard(fw)
        fw.rollback_armed = True
        with self.assertRaises(ValidationError) as ctx:
            fwm.require_no_pending_guard(fw)
        self.assertIn("roll back now", ctx.exception.key)


class TestAddresses(unittest.TestCase):
    def test_check_cidr(self):
        self.assertEqual(fwm.check_cidr("192.0.2.10"), "192.0.2.10/32")
        self.assertEqual(fwm.check_cidr(" 203.0.113.9/24 "), "203.0.113.0/24")
        self.assertEqual(fwm.check_cidr("2001:db8::7"), "2001:db8::7/128")
        for bad in ("192.0.2.300", "example.test", "", None, "203.0.113.4/40"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError) as ctx:
                    fwm.check_cidr(bad)
                self.assertEqual(
                    ctx.exception.key, "Invalid IP address or network: {value}"
                )

    def test_normalize_ip(self):
        self.assertEqual(fwm.normalize_ip("::ffff:192.0.2.10"), "192.0.2.10")
        self.assertEqual(fwm.normalize_ip("fe80::1%eth0"), "fe80::1")
        self.assertEqual(fwm.normalize_ip("[2001:db8::7]"), "2001:db8::7")
        self.assertIsNone(fwm.normalize_ip("example.test"))
        self.assertIsNone(fwm.normalize_ip(None))
        self.assertEqual(fwm.address_family("::ffff:192.0.2.10"), 4)
        self.assertEqual(fwm.address_family("2001:db8::7"), 6)
        self.assertIsNone(fwm.address_family(""))

    def test_is_loopback(self):
        self.assertTrue(fwm.is_loopback("127.0.0.2"))
        self.assertTrue(fwm.is_loopback("[::1]"))
        self.assertTrue(fwm.is_loopback("localhost"))
        self.assertTrue(fwm.is_loopback("::ffff:127.0.0.1"))
        self.assertTrue(fwm.is_loopback("127.0.0.53%lo"))
        self.assertFalse(fwm.is_loopback("example.test"))
        self.assertFalse(fwm.is_loopback("0.0.0.0"))
        self.assertFalse(fwm.is_loopback("*"))
        self.assertFalse(fwm.is_loopback(None))


class TestFirewallConfig(unittest.TestCase):
    def test_collapse(self):
        cfg = FirewallConfig(
            ssh_allow=["2001:db8::7", "203.0.113.7", "203.0.113.0/24"]
        ).validate()
        self.assertEqual(cfg.ssh_allow, ["203.0.113.0/24", "2001:db8::7/128"])

    def test_refusals(self):
        with self.assertRaises(ValidationError):
            FirewallConfig(backend="pf").validate()
        with self.assertRaises(ValidationError):
            FirewallConfig(ssh_allow=["not-an-ip"]).validate()
        with self.assertRaises(ValidationError):
            FirewallConfig(ssh_ports=[0]).validate()
        for value in (1, 61, "x", True):
            with self.subTest(value=value):
                with self.assertRaises(ValidationError) as ctx:
                    FirewallConfig(guard_minutes=value).validate()
                self.assertEqual(
                    ctx.exception.key,
                    "Invalid guard delay: {value} minutes (2 to 60)",
                )
        self.assertEqual(
            FirewallConfig(guard_minutes="7").validate().guard_minutes, 7
        )

    def test_dict_roundtrip(self):
        cfg = FirewallConfig(
            backend="ufw",
            ssh_ports=[2222],
            ssh_allow=["198.51.100.0/24"],
            web=False,
            guard_minutes=10,
            forget=["/home/exemple/erplibre_demo"],
        )
        data = json.loads(json.dumps(cfg.to_dict()))
        self.assertEqual(
            sorted(data),
            sorted(
                [
                    "backend",
                    "install",
                    "ssh_ports",
                    "ssh_allow",
                    "web",
                    "close_odoo_ports",
                    "allow_direct_odoo",
                    "docker_bind_loopback",
                    "ssh_guard",
                    "guard_minutes",
                    "forget",
                ]
            ),
        )
        data["unknown"] = 1
        self.assertEqual(FirewallConfig.from_dict(data), cfg)
        self.assertEqual(FirewallConfig.from_dict(None), FirewallConfig())

    def test_no_shared_mutable_default(self):
        a, b = FirewallConfig(), FirewallConfig()
        a.ssh_ports.append(22)
        self.assertEqual(b.ssh_ports, [])


class TestWorkspaceExposure(unittest.TestCase):
    def test_from_record_and_config(self):
        class Record:
            path = "/home/exemple/erplibre_demo"
            mode = "docker"
            ports = {"http": 8069, "longpolling": 8072, "xmlrpcs": None}
            nginx = [{"file": "x"}]
            bind = "127.0.0.1"

        facts = HostFacts(container_runtime="podman", rootless=True)
        ws = WorkspaceExposure.from_record(Record(), facts)
        self.assertEqual(ws.ports, [8069, 8072])
        self.assertTrue(ws.behind_nginx)
        self.assertFalse(ws.public())
        self.assertEqual(ws.runtime, "podman")
        self.assertFalse(ws.bypasses_firewall())

        class Cfg:
            workspace = "/home/exemple/erplibre_demo"
            mode = "git"
            nginx = False
            bind = None

            class ports:
                @staticmethod
                def values():
                    return [8069, 8072]

        ws = WorkspaceExposure.from_config(Cfg(), facts)
        self.assertEqual(ws.ports, [8069, 8072])
        self.assertIsNone(ws.runtime)
        self.assertTrue(ws.public())
        self.assertFalse(ws.bypasses_firewall())

    def test_unknown_rootless_bypasses(self):
        self.assertTrue(_ws("/w", mode="docker").bypasses_firewall())


class TestBuildRules(unittest.TestCase):
    def build(self, workspaces, cfg=None, text=DEBIAN_UFW_INACTIVE, **kw):
        fw = kw.pop("fw", None) or _facts(text)
        backend = kw.pop("backend", "ufw")
        return fwm.build_rules(
            cfg or FirewallConfig(), fw, backend, workspaces, [22]
        )

    def test_behind_nginx_closes_and_opens_web(self):
        ruleset, _ = self.build([_ws("/w", nginx=True)])
        self.assertEqual(
            ruleset.lines(),
            [
                "deny tcp/8069 from any (odoo-closed)",
                "deny tcp/8072 from any (odoo-closed)",
                "allow tcp/22 from any (ssh)",
                "allow tcp/80 from any (web)",
                "allow tcp/443 from any (web)",
            ],
        )
        self.assertTrue(ruleset.web)

    def test_git_direct_opens(self):
        ruleset, warnings = self.build([_ws("/w")])
        self.assertIn(
            FirewallRule("odoo-direct", "allow", 8069), ruleset.rules
        )
        self.assertFalse(ruleset.web)
        self.assertIn(
            "Odoo port {port} of {path} is opened directly (no nginx in"
            " front)",
            _keys(warnings),
        )

    def test_loopback_git_not_opened(self):
        ruleset, _ = self.build([_ws("/w", bind="127.0.0.1")])
        self.assertEqual([r.role for r in ruleset.rules], ["ssh"])

    def test_rootful_docker_direct_warns_docker_user(self):
        ws = _ws("/w", mode="docker", runtime="docker", rootless=False)
        _, warnings = self.build([ws])
        keys = _keys(warnings)
        self.assertTrue(any("DOCKER-USER" in k for k in keys))
        self.assertFalse(any(k.startswith("Podman") for k in keys))

    def test_rootful_podman_direct_warns_without_docker_user(self):
        ws = _ws("/w", mode="docker", runtime="podman", rootless=False)
        _, warnings = self.build([ws])
        keys = _keys(warnings)
        self.assertTrue(any(k.startswith("Podman publishes") for k in keys))
        self.assertFalse(any("DOCKER-USER" in k for k in keys))

    def test_rootless_docker_direct_opens_without_bypass(self):
        ws = _ws("/w", mode="docker", runtime="docker", rootless=True)
        ruleset, warnings = self.build([ws])
        self.assertIn(
            FirewallRule("odoo-direct", "allow", 8072), ruleset.rules
        )
        self.assertFalse(
            any("does not filter it" in k for k in _keys(warnings))
        )

    def test_listener_warnings(self):
        _, warnings = self.build([])
        closed = [
            m
            for m in warnings
            if m.key.startswith("Port {port} listens on {address}")
        ]
        self.assertEqual([m.params["port"] for m in closed], [8069])
        udp = [m for m in warnings if m.key.startswith("UDP port")]
        self.assertEqual(udp, [])  # 68 est un client DHCP, 53 en bouclage

    def test_udp_listener_warned(self):
        _, warnings = self.build([], text=UBUNTU_UFW_ACTIVE)
        udp = [m for m in warnings if m.key.startswith("UDP port")]
        self.assertEqual([m.params["port"] for m in udp], [5353])

    def test_bypassing_docker_port_not_warned_as_closed(self):
        ws = _ws("/w", mode="docker", ports=[8069], nginx=True)
        _, warnings = self.build([ws])
        self.assertFalse(
            any(m.key.startswith("Port {port} listens") for m in warnings)
        )

    def test_bridge_and_forward_warnings(self):
        _, warnings = self.build([], text=UBUNTU_UFW_ACTIVE)
        keys = _keys(warnings)
        self.assertIn(
            "Traffic from the local bridge {iface} to this host will be"
            " dropped (VMs/containers using host services)",
            keys,
        )
        # ufw déjà actif : sa politique FORWARD est déjà en place.
        self.assertFalse(any("FORWARD" in k for k in keys))
        fw = _facts(UBUNTU_UFW_ACTIVE)
        fw.ufw_active = False
        fw.ufw_enabled = False
        _, warnings = self.build([], fw=fw)
        self.assertTrue(any("FORWARD" in k for k in _keys(warnings)))
        # docker0 seul : pas d'invité LXD/libvirt.
        _, warnings = self.build([])
        self.assertFalse(any("FORWARD" in k for k in _keys(warnings)))

    def test_ufw_ipv6_off(self):
        fw = _facts(DEBIAN_UFW_INACTIVE)
        fw.ufw_ipv6 = False
        _, warnings = self.build([], fw=fw)
        self.assertIn(
            "ufw does not filter IPv6 on this host (IPV6=no)",
            _keys(warnings),
        )

    def test_web_auto_from_listener(self):
        ruleset, _ = self.build([], text=UBUNTU_UFW_ACTIVE)
        self.assertTrue(ruleset.web)
        ruleset, _ = self.build([], cfg=FirewallConfig(web=False))
        self.assertFalse(ruleset.web)
        ruleset, _ = self.build([], cfg=FirewallConfig(web=True))
        self.assertTrue(ruleset.web)

    def test_ssh_allow_rules_and_foreign_warning(self):
        cfg = FirewallConfig(ssh_allow=["203.0.113.0/24"]).validate()
        fw = _facts(UBUNTU_UFW_ACTIVE)
        fw.ufw_added = ["ufw allow 22", "ufw allow OpenSSH"]
        ruleset, warnings = self.build([], cfg=cfg, fw=fw)
        self.assertEqual(
            [r.line() for r in ruleset.rules if r.port == 22],
            [
                "allow tcp/22 from 203.0.113.0/24 (ssh)",
                "deny tcp/22 from any (ssh-deny)",
            ],
        )
        foreign = [
            m.params["rule"]
            for m in warnings
            if m.key.startswith("A rule that is not ours also opens SSH")
        ]
        self.assertEqual(foreign, ["ufw allow 22", "ufw allow OpenSSH"])
        self.assertIn(
            "SSH access is restricted to {sources}: check that every"
            " address you connect from is listed",
            _keys(warnings),
        )

    def test_firewalld_warnings(self):
        fw = _facts(FEDORA_FIREWALLD)
        fw.firewalld_zone_target = "ACCEPT"
        fw.firewalld_runtime_differs = True
        _, warnings = self.build([], fw=fw, backend="firewalld")
        keys = _keys(warnings)
        self.assertIn(
            "The default zone {zone} accepts all traffic: the firewall"
            " closes nothing",
            keys,
        )
        self.assertIn(
            "firewalld runtime rules differ from the permanent ones: a"
            " reload drops them",
            keys,
        )

    def test_docker_bind_targets(self):
        a = _ws("/a", mode="docker", nginx=True)
        b = _ws("/b", mode="docker", nginx=True, bind="127.0.0.1")
        c = _ws("/c", mode="git", nginx=True)
        d = _ws("/d", mode="docker")
        self.assertEqual(fwm.docker_bind_targets([a, b, c, d]), [a])


class TestCheckLockout(unittest.TestCase):
    def test_outside_refused(self):
        cfg = FirewallConfig(ssh_allow=["203.0.113.0/24"]).validate()
        with self.assertRaises(ValidationError) as ctx:
            fwm.check_lockout(cfg, _facts(DEBIAN_UFW_INACTIVE), "ssh", "ufw")
        self.assertEqual(ctx.exception.params, {"ip": "192.0.2.10"})

    def test_mapped_ipv4_inside(self):
        cfg = FirewallConfig(ssh_allow=["192.0.2.0/24"]).validate()
        fwm.check_lockout(cfg, _facts(DEBIAN_UFW_INACTIVE), "ssh", "ufw")

    def test_zone_suffixed_ipv6(self):
        cfg = FirewallConfig(ssh_allow=["fe80::/10"]).validate()
        fw = FirewallFacts(ssh_client="fe80::7%eth0", ufw_ipv6=True)
        fwm.check_lockout(cfg, fw, "prompt", "nftables")

    def test_unknown_client_on_ssh(self):
        cfg = FirewallConfig(ssh_allow=["192.0.2.0/24"]).validate()
        with self.assertRaises(ValidationError) as ctx:
            fwm.check_lockout(cfg, FirewallFacts(), "ssh", "nftables")
        self.assertIn("unknown", ctx.exception.key)
        # À la console, aucune connexion SSH à protéger.
        fwm.check_lockout(cfg, FirewallFacts(), "none", "nftables")

    def test_ipv6_source_with_ufw_ipv6_off(self):
        cfg = FirewallConfig(
            ssh_allow=["192.0.2.0/24", "2001:db8::/32"]
        ).validate()
        fw = _facts(DEBIAN_UFW_INACTIVE)
        fw.ufw_ipv6 = False
        with self.assertRaises(ValidationError) as ctx:
            fwm.check_lockout(cfg, fw, "ssh", "ufw")
        self.assertEqual(ctx.exception.params, {"source": "2001:db8::/32"})
        fwm.check_lockout(cfg, fw, "ssh", "nftables")

    def test_no_restriction_passes(self):
        fwm.check_lockout(FirewallConfig(), FirewallFacts(), "ssh", "ufw")


class TestUfw(unittest.TestCase):
    def test_rule_argv(self):
        rule = FirewallRule("ssh", "allow", 22, source="203.0.113.0/24")
        self.assertEqual(
            fwm.ufw_rule_argv(rule),
            [
                "ufw",
                "prepend",
                "allow",
                "proto",
                "tcp",
                "from",
                "203.0.113.0/24",
                "to",
                "any",
                "port",
                "22",
                "comment",
                "erplibre:ssh:allow:tcp/22:203.0.113.0/24",
            ],
        )
        self.assertEqual(
            FirewallRule("web", "allow", 80).comment(),
            "erplibre:web:allow:tcp/80:any",
        )

    def test_parse_added(self):
        text = "\n".join(
            [
                "Added user rules (see 'ufw status' for running firewall):",
                OURS_SSH,
                "ufw allow 22/tcp",
                "ufw allow from 198.51.100.7 to any port 22 proto tcp",
                "ufw allow OpenSSH",
                "ufw deny out 25",
                "ufw allow 8000:8010/tcp",
                "ufw allow in on eth0 to any port 80",
                "ufw limit 22",
                "(None)",
            ]
        )
        lines = fwm.parse_ufw_added(text)
        self.assertEqual(len(lines), 8)
        ours = lines[0]
        self.assertTrue(ours.ours())
        self.assertEqual(ours.key, ("tcp", 22, "203.0.113.0/24"))
        self.assertEqual(
            ours.spec, "allow from 203.0.113.0/24 to any port 22 proto tcp"
        )
        self.assertEqual(lines[1].key, ("tcp", 22, None))
        self.assertFalse(lines[1].ours())
        self.assertEqual(lines[2].key, ("tcp", 22, "198.51.100.7/32"))
        self.assertIsNone(lines[3].key)
        self.assertEqual(lines[3].app, "OpenSSH")
        self.assertEqual(lines[4].action, "deny")
        self.assertIsNone(lines[4].key)
        self.assertIsNone(lines[5].key)
        self.assertIsNone(lines[6].key)
        self.assertEqual(lines[7].action, "limit")
        self.assertEqual(lines[7].key, ("any", 22, None))

    def test_partition_keeps_equivalent_foreign(self):
        lines = fwm.parse_ufw_added("ufw allow 22/tcp")
        rule = FirewallRule("ssh", "allow", 22)
        send, kept = fwm.ufw_partition(lines, [rule])
        self.assertEqual(send, [])
        self.assertEqual([k.spec for k in kept], ["allow 22/tcp"])

    def test_partition_conflict(self):
        lines = fwm.parse_ufw_added("ufw allow 8069/tcp")
        rule = FirewallRule("odoo-closed", "deny", 8069)
        with self.assertRaises(ValidationError) as ctx:
            fwm.ufw_partition(lines, [rule])
        self.assertEqual(ctx.exception.params, {"rule": "ufw allow 8069/tcp"})

    def test_partition_refuses_kept_allow_under_our_deny(self):
        """Une ligne étrangère gardée reste SOUS nos règles insérées en
        tête : équivalente à notre accès SSH restreint, le refus SSH
        passerait avant elle et fermerait le réseau autorisé."""
        foreign = "allow from 203.0.113.0/24 to any port 22 proto tcp"
        rules = [
            FirewallRule("ssh", "allow", 22, source="203.0.113.0/24"),
            FirewallRule("ssh-deny", "deny", 22),
            FirewallRule("web", "allow", 80),
            FirewallRule("web", "allow", 443),
        ]
        lines = fwm.parse_ufw_added("ufw " + foreign + "\nufw allow 80/tcp")
        with self.assertRaises(ValidationError) as ctx:
            fwm.ufw_partition(lines, rules)
        self.assertEqual("ufw " + foreign, ctx.exception.params["rule"])
        self.assertEqual(
            "deny proto tcp from any to any port 22",
            ctx.exception.params["ours"],
        )
        with self.assertRaises(ValidationError):
            fwm.ufw_sync_commands("ufw " + foreign, rules)

    def test_partition_keeps_foreign_whose_place_is_below(self):
        # Le refus étranger vient APRÈS notre accès restreint dans l'ordre
        # voulu : le garder sous nos règles ne change rien.
        rules = [
            FirewallRule("ssh", "allow", 22, source="203.0.113.0/24"),
            FirewallRule("ssh-deny", "deny", 22),
        ]
        lines = fwm.parse_ufw_added("ufw deny 22/tcp")
        send, kept = fwm.ufw_partition(lines, rules)
        self.assertEqual([rules[0]], send)
        self.assertEqual(["deny 22/tcp"], [k.spec for k in kept])
        # Un réseau disjoint du refus n'est pas masqué par lui.
        rules = [
            FirewallRule("ssh", "allow", 22, source="203.0.113.0/24"),
            FirewallRule("odoo-closed", "deny", 8069),
        ]
        lines = fwm.parse_ufw_added(
            "ufw allow from 203.0.113.0/24 to any port 22 proto tcp"
        )
        send, kept = fwm.ufw_partition(lines, rules)
        self.assertEqual([rules[1]], send)
        self.assertEqual(1, len(kept))

    def test_partition_proto_any_does_not_match(self):
        lines = fwm.parse_ufw_added("ufw allow 22")
        rule = FirewallRule("ssh", "allow", 22)
        send, kept = fwm.ufw_partition(lines, [rule])
        self.assertEqual(send, [rule])
        self.assertEqual(kept, [])

    def test_sync_in_sync(self):
        rules = [
            FirewallRule("ssh", "allow", 22, source="203.0.113.0/24"),
            FirewallRule("ssh-deny", "deny", 22),
        ]
        commands, kept = fwm.ufw_sync_commands(
            "\n".join([OURS_SSH, OURS_DENY, "ufw allow 80/tcp"]), rules
        )
        self.assertEqual(commands, [])
        self.assertEqual(kept, [])

    def test_sync_changed(self):
        rules = [
            FirewallRule("ssh", "allow", 22),
            FirewallRule("web", "allow", 80),
            FirewallRule("web", "allow", 443),
        ]
        commands, kept = fwm.ufw_sync_commands(
            "\n".join([OURS_SSH, OURS_DENY, "ufw allow 80/tcp"]), rules
        )
        self.assertEqual(kept, ["allow 80/tcp"])
        self.assertEqual(
            commands[:2],
            [
                [
                    "ufw",
                    "--force",
                    "delete",
                    "allow",
                    "from",
                    "203.0.113.0/24",
                    "to",
                    "any",
                    "port",
                    "22",
                    "proto",
                    "tcp",
                ],
                ["ufw", "--force", "delete", "deny", "22/tcp"],
            ],
        )
        prepends = [c[-1] for c in commands[2:]]
        self.assertEqual(
            prepends,
            [
                "erplibre:web:allow:tcp/443:any",
                "erplibre:ssh:allow:tcp/22:any",
            ],
        )

    def test_sync_remove_only_ours(self):
        commands, kept = fwm.ufw_sync_commands(
            "\n".join([OURS_SSH, "ufw allow 22/tcp", OURS_DENY]), []
        )
        self.assertEqual(kept, [])
        self.assertEqual(len(commands), 2)
        for argv in commands:
            self.assertEqual(argv[:3], ["ufw", "--force", "delete"])
        self.assertNotIn(
            ["ufw", "--force", "delete", "allow", "22/tcp"], commands
        )

    def test_sync_nothing(self):
        self.assertEqual(fwm.ufw_sync_commands("(None)", []), ([], []))

    def test_sync_ipv6_source_listed_last_is_in_sync(self):
        # ufw liste les règles qui n'existent qu'en IPv6 après les autres.
        rules = [
            FirewallRule("ssh", "allow", 22, source="203.0.113.0/24"),
            FirewallRule("ssh", "allow", 22, source="2001:db8::/32"),
            FirewallRule("ssh-deny", "deny", 22),
            FirewallRule("web", "allow", 80),
        ]

        def line(rule):
            source = rule.source or "any"
            return "ufw %s proto tcp from %s to any port %d comment '%s'" % (
                rule.action,
                source,
                rule.port,
                rule.comment(),
            )

        shown = [rules[0], rules[2], rules[3], rules[1]]
        commands, _kept = fwm.ufw_sync_commands(
            "\n".join(line(r) for r in shown), rules
        )
        self.assertEqual(commands, [])
        # L'ordre v6 lui-même compte toujours.
        commands, _kept = fwm.ufw_sync_commands(
            "\n".join(line(r) for r in rules), rules
        )
        self.assertNotEqual(commands, [])


class TestForeignAndClosed(unittest.TestCase):
    def test_foreign_ssh_open_ufw(self):
        fw = _facts(UBUNTU_UFW_ACTIVE)
        self.assertTrue(fwm.foreign_ssh_open(fw, "ufw", [22]))
        self.assertFalse(fwm.foreign_ssh_open(fw, "ufw", [22, 2222]))
        fw.ufw_added = ["ufw allow OpenSSH"]
        self.assertTrue(fwm.foreign_ssh_open(fw, "ufw", [22]))
        fw.ufw_added = [OURS_SSH]
        self.assertFalse(fwm.foreign_ssh_open(fw, "ufw", [22]))
        self.assertIsNone(
            fwm.foreign_ssh_open(_facts(UNPRIVILEGED), "ufw", [22])
        )

    def test_foreign_ssh_open_firewalld_nft(self):
        fw = _facts(FEDORA_FIREWALLD)
        self.assertTrue(fwm.foreign_ssh_open(fw, "firewalld", [22]))
        self.assertFalse(fwm.foreign_ssh_open(fw, "firewalld", [2222]))
        fw.firewalld_zone_ports = ["2222/tcp"]
        self.assertTrue(fwm.foreign_ssh_open(fw, "firewalld", [2222]))
        self.assertTrue(fwm.foreign_ssh_open(fw, "nftables", [22]))

    def test_closed_ports(self):
        state = json.loads(
            fwm.state_content(
                RuleSet(
                    "ufw",
                    [22],
                    [
                        FirewallRule("odoo-closed", "deny", 8072),
                        FirewallRule("odoo-closed", "deny", 8069),
                        FirewallRule("ssh", "allow", 22),
                    ],
                    False,
                ),
                FirewallFacts(),
                [],
            )
        )
        fw = _facts(UBUNTU_UFW_ACTIVE)
        fw.state = state
        self.assertEqual(fwm.closed_ports(fw), [8069, 8072])
        fw.ufw_active = False
        self.assertEqual(fwm.closed_ports(fw), [])
        self.assertEqual(fwm.closed_ports(FirewallFacts()), [])


def _ruleset(ssh_allow=(), nginx=True, direct=False):
    cfg = FirewallConfig(ssh_allow=list(ssh_allow)).validate()
    workspaces = [_ws("/a", nginx=True)] if nginx else []
    if direct:
        workspaces.append(_ws("/b", ports=[8070]))
    ruleset, _ = fwm.build_rules(
        cfg, FirewallFacts(), "nftables", workspaces, [22]
    )
    return ruleset


class TestRendering(unittest.TestCase):
    def test_firewalld_policy(self):
        ruleset = _ruleset(
            ssh_allow=["203.0.113.0/24", "2001:db8::/32"], direct=True
        )
        text = fwm.render_firewalld_policy(ruleset)
        root = ET.fromstring(text.encode("utf-8"))
        self.assertEqual(root.tag, "policy")
        self.assertEqual(root.get("priority"), "-100")
        self.assertEqual(root.get("target"), "CONTINUE")
        self.assertEqual(root.find("ingress-zone").get("name"), "ANY")
        self.assertEqual(root.find("egress-zone").get("name"), "HOST")
        ports = [p.get("port") for p in root.findall("port")]
        self.assertEqual(ports, ["80", "443", "8070"])
        rules = root.findall("rule")
        priorities = [int(r.get("priority")) for r in rules]
        self.assertEqual(priorities, sorted(priorities))
        families = [
            r.get("family") for r in rules if r.find("source") is not None
        ]
        self.assertEqual(families, ["ipv4", "ipv6"])
        self.assertEqual(
            [
                r.find("port").get("port")
                for r in rules
                if r.find("reject") is not None
            ],
            ["22", "8069", "8072"],
        )
        self.assertEqual(text, fwm.render_firewalld_policy(ruleset))

    def test_firewalld_policy_open_ssh(self):
        text = fwm.render_firewalld_policy(_ruleset(nginx=False))
        root = ET.fromstring(text.encode("utf-8"))
        self.assertEqual([p.get("port") for p in root.findall("port")], ["22"])
        self.assertEqual(root.findall("rule"), [])

    def test_nftables(self):
        text = fwm.render_nftables(_ruleset(direct=True))
        self.assertIn(
            "table inet erplibre\ndelete table inet erplibre\n"
            "table inet erplibre {",
            text,
        )
        self.assertIn("policy drop;", text)
        self.assertNotIn("set ssh_allow", text)
        body = text.split("udp dport 546", 1)[1]
        order = [
            "tcp dport 8069 drop",
            "tcp dport 22 accept",
            "tcp dport { 80, 443 } accept",
            "tcp dport 8070 accept",
        ]
        positions = [body.index(item) for item in order]
        self.assertEqual(positions, sorted(positions))

    def test_nftables_sets_when_needed(self):
        text = fwm.render_nftables(
            _ruleset(ssh_allow=["203.0.113.0/24", "2001:db8::/32"])
        )
        self.assertIn("set ssh_allow_v4 {", text)
        self.assertIn("elements = { 203.0.113.0/24 }", text)
        self.assertIn("set ssh_allow_v6 {", text)
        self.assertIn("tcp dport 22 ip saddr @ssh_allow_v4 accept", text)
        self.assertIn("tcp dport 22 ip6 saddr @ssh_allow_v6 accept", text)
        self.assertNotIn("tcp dport 22 accept", text)
        text = fwm.render_nftables(_ruleset(ssh_allow=["203.0.113.0/24"]))
        self.assertNotIn("ssh_allow_v6", text)

    def test_nft_unit(self):
        text = fwm.render_nft_unit("/usr/sbin/nft")
        for item in (
            "ReloadPropagatedFrom=nftables.service",
            "ExecReload=/usr/sbin/nft -f /etc/erplibre/firewall.nft",
            "DefaultDependencies=no",
            "ExecStop=/usr/sbin/nft delete table inet erplibre",
            "Before=network-pre.target shutdown.target",
        ):
            self.assertIn(item, text)

    def test_guard_boot_unit(self):
        text = fwm.render_guard_boot_unit()
        self.assertIn("ConditionPathExists=" + fwm.GUARD_PENDING, text)
        self.assertIn("ExecStart=/bin/sh " + fwm.ROLLBACK_SCRIPT_PATH, text)
        self.assertIn("After=ufw.service firewalld.service", text)

    def test_unchanged_argv(self):
        argv = fwm.unchanged_argv("x y", "/etc/erplibre/firewall.nft")
        self.assertEqual(argv[-2:], ["x y", "/etc/erplibre/firewall.nft"])
        self.assertNotIn("x y", argv[2])


@unittest.skipUnless(shutil.which("sh"), "sh absent")
class TestGuardScripts(unittest.TestCase):
    def check_syntax(self, text):
        done = subprocess.run(
            ["sh", "-n"], input=text, text=True, capture_output=True
        )
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_scripts_parse(self):
        for backend in fwm.BACKENDS:
            with self.subTest(backend=backend):
                self.check_syntax(fwm.render_snapshot_script(backend))
                self.check_syntax(fwm.render_rollback_script(backend))

    def test_rollback_markers(self):
        for backend in fwm.BACKENDS:
            with self.subTest(backend=backend):
                text = fwm.render_rollback_script(backend)
                pending = text.index("rm -f " + fwm.GUARD_PENDING)
                fired = text.index("touch " + fwm.GUARD_FIRED)
                self.assertLess(pending, fired)
                tail = [ln for ln in text.splitlines() if ln.strip()]
                self.assertEqual(tail[-1], "exit 0")

    def test_snapshot_never_pending(self):
        for backend in fwm.BACKENDS:
            text = fwm.render_snapshot_script(backend)
            self.assertNotIn("pending", text)
            self.assertIn('echo "$a" > "$D/active"', text)
        self.assertIn('"$D/enabled"', fwm.render_snapshot_script("nftables"))

    def run_in(self, text, tmp, *args, flock=True):
        """Lance `text` avec SNAPSHOT_DIR dans `tmp` et un PATH de
        bouchons : nft et systemctl notent leurs appels dans `calls`."""
        d = os.path.join(tmp, "snap")
        os.makedirs(d, exist_ok=True)
        bin_dir = os.path.join(tmp, "bin")
        os.makedirs(bin_dir, exist_ok=True)
        log = os.path.join(tmp, "calls")
        for name in ("nft", "systemctl"):
            path = os.path.join(bin_dir, name)
            with open(path, "w") as stub:
                stub.write('#!/bin/sh\necho "%s $*" >> %s\n' % (name, log))
            os.chmod(path, 0o755)
        for name in ("rm", "mkdir", "touch", "cat", "cp", "sh"):
            target = shutil.which(name)
            link = os.path.join(bin_dir, name)
            if target and not os.path.exists(link):
                os.symlink(target, link)
        link = os.path.join(bin_dir, "flock")
        if flock and not os.path.exists(link):
            os.symlink(shutil.which("flock"), link)
        if not flock and os.path.exists(link):
            os.remove(link)
        text = text.replace(fwm.SNAPSHOT_DIR, d)
        text = text.replace("PATH=%s;" % fwm._ROOT_PATH, "PATH=%s;" % bin_dir)
        script = os.path.join(tmp, "run.sh")
        with open(script, "w") as out:
            out.write(text)
        done = subprocess.run(
            ["/bin/sh", script] + list(args),
            capture_output=True,
            text=True,
            env={"PATH": bin_dir},
        )
        calls = ""
        if os.path.exists(log):
            with open(log) as handle:
                calls = handle.read()
        return done.returncode, d, calls

    @unittest.skipUnless(shutil.which("flock"), "flock absent")
    def test_rollback_if_pending_and_lock(self):
        text = fwm.render_rollback_script("nftables")
        for flock in (True, False):
            with self.subTest(flock=flock), tempfile.TemporaryDirectory() as t:
                # Garde désarmée : le minuteur ne touche à rien.
                rc, d, calls = self.run_in(
                    text, t, fwm.GUARD_IF_PENDING, flock=flock
                )
                self.assertEqual(rc, 0)
                self.assertFalse(os.path.exists(os.path.join(d, "fired")))
                self.assertEqual(calls, "")
                # Garde armée : remise en état, marqueurs posés.
                open(os.path.join(d, "pending"), "w").close()
                rc, d, calls = self.run_in(
                    text, t, fwm.GUARD_IF_PENDING, flock=flock
                )
                self.assertEqual(rc, 0)
                self.assertTrue(os.path.exists(os.path.join(d, "fired")))
                self.assertFalse(os.path.exists(os.path.join(d, "pending")))
                self.assertIn("nft delete table inet erplibre", calls)
                # Sans l'argument (étape fire, « annuler maintenant ») :
                # toujours.
                os.remove(os.path.join(d, "fired"))
                rc, d, _calls = self.run_in(text, t, flock=flock)
                self.assertTrue(os.path.exists(os.path.join(d, "fired")))

    @unittest.skipUnless(shutil.which("flock"), "flock absent")
    def test_disarm_reports_a_fired_guard(self):
        body = fwm.guard_disarm_argv()[2]
        for fired in (False, True):
            with self.subTest(fired=fired), tempfile.TemporaryDirectory() as t:
                _rc, d, _calls = self.run_in("true\n", t)
                open(os.path.join(d, "pending"), "w").close()
                if fired:
                    open(os.path.join(d, "fired"), "w").close()
                rc, d, calls = self.run_in(body + "\n", t)
                self.assertEqual(rc, 1 if fired else 0)
                self.assertFalse(os.path.exists(os.path.join(d, "pending")))
                self.assertIn("systemctl stop", calls)

    def test_rollback_per_backend(self):
        self.assertIn("ufw --force disable", fwm.render_rollback_script("ufw"))
        text = fwm.render_rollback_script("firewalld")
        self.assertIn("systemctl try-restart fail2ban", text)
        self.assertIn("rm -f -- " + fwm.FIREWALLD_POLICY_PATH, text)
        text = fwm.render_rollback_script("nftables")
        self.assertIn("nft delete table inet erplibre", text)
        self.assertIn("systemctl disable " + fwm.NFT_UNIT, text)


class TestGuardArgv(unittest.TestCase):
    def test_arm(self):
        argv = fwm.guard_arm_argv(5)
        self.assertEqual(argv[:2], ["sh", "-c"])
        self.assertIn("touch " + fwm.GUARD_PENDING, argv[2])
        self.assertIn("--unit=" + fwm.GUARD_UNIT, argv)
        self.assertIn("--on-active=300", argv)
        self.assertIn("--property=Type=oneshot", argv)
        # Le minuteur ne fait rien si la garde a été désarmée entre-temps.
        self.assertEqual(
            argv[-3:],
            ["/bin/sh", fwm.ROLLBACK_SCRIPT_PATH, fwm.GUARD_IF_PENDING],
        )

    def test_disarm_fire_reset(self):
        argv = fwm.guard_disarm_argv()
        self.assertEqual(argv[:2], ["sh", "-c"])
        self.assertIn("test ! -e " + fwm.GUARD_FIRED, argv[2])
        self.assertIn("flock " + fwm.GUARD_LOCK, argv[2])
        self.assertIn("systemctl stop " + fwm.GUARD_UNIT + ".timer", argv[2])
        # Le script lui-même : l'unité transitoire disparaît une fois le
        # minuteur échu.
        fire = fwm.guard_fire_argv()
        self.assertEqual(fire[:2], ["sh", "-c"])
        self.assertIn("exec /bin/sh " + fwm.ROLLBACK_SCRIPT_PATH, fire[2])
        self.assertNotIn("systemctl start", fire[2])
        self.assertEqual(
            fwm.guard_reset_argv()[:2], ["systemctl", "reset-failed"]
        )
        self.assertEqual(
            fwm.guard_check_argv(), ["test", "-e", fwm.GUARD_PENDING]
        )

    def test_classify(self):
        cases = [
            (0, "", "ok"),
            (
                255,
                "exemple@example.test: Permission denied (publickey).",
                "reachable",
            ),
            (255, "Host key verification failed.", "reachable"),
            (
                255,
                "ssh: connect to host example.test port 22: Connection"
                " timed out",
                "blocked",
            ),
            (
                255,
                "connect to host example.test port 22: Connection refused",
                "blocked",
            ),
            (124, "", "blocked"),
            (1, "something else", "unknown"),
        ]
        for rc, out, expected in cases:
            with self.subTest(out=out):
                self.assertEqual(fwm.classify_ssh_probe(rc, out), expected)


class TestState(unittest.TestCase):
    def ruleset(self):
        return RuleSet("ufw", [22], [FirewallRule("ssh", "allow", 22)], False)

    def test_first_run_inactive(self):
        fw = _facts(DEBIAN_UFW_INACTIVE)
        text = fwm.state_content(self.ruleset(), fw, ["allow 80/tcp"])
        data = json.loads(text)
        self.assertEqual(data["schema"], 1)
        self.assertTrue(data["enabled_by_us"])
        self.assertEqual(data["previous_default_incoming"], "deny")
        self.assertEqual(data["kept_foreign"], ["allow 80/tcp"])
        self.assertEqual(
            text, fwm.state_content(self.ruleset(), fw, ["allow 80/tcp"])
        )
        self.assertEqual(fwm.parse_state(text), data)

    def test_enabled_by_us_kept_across_runs(self):
        fw = _facts(UBUNTU_UFW_ACTIVE)
        fw.state = {
            "schema": 1,
            "backend": "ufw",
            "enabled_by_us": True,
            "previous_default_incoming": "allow",
        }
        data = json.loads(fwm.state_content(self.ruleset(), fw, []))
        self.assertTrue(data["enabled_by_us"])
        self.assertEqual(data["previous_default_incoming"], "allow")

    def test_tool_installed_by_us_is_enabled_by_us(self):
        """Absent avant l'application, l'outil est installé et activé par
        elle : le retrait le désactive."""
        fw = FirewallFacts(privileged=True, ufw=False, firewalld=False)
        data = json.loads(fwm.state_content(self.ruleset(), fw, []))
        self.assertTrue(data["enabled_by_us"])
        self.assertIsNone(data["previous_default_incoming"])
        ruleset = RuleSet("firewalld", [22], self.ruleset().rules, False)
        data = json.loads(fwm.state_content(ruleset, fw, []))
        self.assertTrue(data["enabled_by_us"])
        # Installé mais d'état inconnu : rien n'est supposé.
        fw = FirewallFacts(privileged=True, firewalld=True)
        data = json.loads(fwm.state_content(ruleset, fw, []))
        self.assertFalse(data["enabled_by_us"])

    def test_unknown_is_not_enabled_by_us(self):
        fw = _facts(UNPRIVILEGED)
        fw.ufw_enabled = None
        data = json.loads(fwm.state_content(self.ruleset(), fw, []))
        self.assertFalse(data["enabled_by_us"])

    def test_other_backend_state_ignored(self):
        fw = _facts(UBUNTU_UFW_ACTIVE)
        fw.state = {"schema": 1, "backend": "nftables", "enabled_by_us": True}
        data = json.loads(fwm.state_content(self.ruleset(), fw, []))
        self.assertFalse(data["enabled_by_us"])

    def test_parse_state_refuses(self):
        self.assertIsNone(fwm.parse_state(None))
        self.assertIsNone(fwm.parse_state("{"))
        self.assertIsNone(fwm.parse_state('{"schema": 2}'))
        self.assertIsNone(fwm.parse_state("[]"))


class TestCarriedClosed(unittest.TestCase):
    """Les refus Odoo d'un workspace que la recherche ne voit pas restent
    posés : décidés par le chemin ENREGISTRÉ dans l'état."""

    DEMO = "/home/exemple/erplibre_demo"
    AUTRE = "/home/exemple/git/erplibre_autre"

    def state(self, **extra):
        data = {
            "schema": 1,
            "backend": "ufw",
            "closed_paths": {self.DEMO: [8069, 8072], self.AUTRE: [8169]},
        }
        data.update(extra)
        return data

    def test_unseen_path_carried_with_warning(self):
        seen = [_ws(self.AUTRE, ports=(8169, 8172), nginx=True)]
        carried, warnings = fwm.carried_closed(self.state(), seen)
        self.assertEqual(carried, {self.DEMO: [8069, 8072]})
        self.assertEqual(
            _keys(warnings),
            [
                "Odoo ports {ports} stay closed for {path}, which this"
                " search does not see"
            ],
        )
        self.assertEqual(warnings[0].params["path"], self.DEMO)

    def test_forget_and_keep_open(self):
        carried, warnings = fwm.carried_closed(
            self.state(), [], forget=[self.DEMO + "/"]
        )
        self.assertEqual(carried, {self.AUTRE: [8169]})
        state = self.state(closed_paths={self.DEMO: [22, 80, 443, 8069]})
        carried, _ = fwm.carried_closed(state, [], keep_open=[22, 80, 443])
        self.assertEqual(carried, {self.DEMO: [8069]})

    def test_port_of_a_seen_workspace_not_carried(self):
        # Un workspace vu sans nginx déclare 8069 : ses règles décident.
        seen = [_ws("/home/exemple/erplibre_neuf", ports=(8069, 8072))]
        carried, _ = fwm.carried_closed(self.state(), seen)
        self.assertEqual(carried, {self.AUTRE: [8169]})

    def test_state_without_closed_paths_carries_nothing(self):
        state = {"schema": 1, "backend": "ufw", "rules": []}
        self.assertEqual(fwm.carried_closed(state, []), ({}, []))
        self.assertEqual(fwm.carried_closed(None, []), ({}, []))
        bad = {"closed_paths": {"relatif": [8069], self.DEMO: ["x", True]}}
        self.assertEqual(fwm.carried_closed(bad, []), ({}, []))

    def test_build_rules_denies_carried_and_records_paths(self):
        fw = _facts(DEBIAN_UFW_INACTIVE)
        seen = [_ws(self.AUTRE, ports=(8169, 8172), nginx=True)]
        ruleset, _ = fwm.build_rules(
            FirewallConfig(),
            fw,
            "ufw",
            seen,
            [22],
            carried={self.DEMO: [8069, 8072]},
        )
        denied = [r.port for r in ruleset.rules if r.role == "odoo-closed"]
        self.assertEqual(denied, [8069, 8072, 8169, 8172])
        self.assertEqual(
            ruleset.closed_paths,
            {self.DEMO: [8069, 8072], self.AUTRE: [8169, 8172]},
        )
        data = json.loads(fwm.state_content(ruleset, fw, []))
        self.assertEqual(
            data["closed_paths"],
            {self.AUTRE: [8169, 8172], self.DEMO: [8069, 8072]},
        )
        self.assertEqual(
            ruleset.to_dict()["closed_paths"], data["closed_paths"]
        )

    def test_close_odoo_ports_off_drops_carried(self):
        ruleset, _ = fwm.build_rules(
            FirewallConfig(close_odoo_ports=False),
            _facts(DEBIAN_UFW_INACTIVE),
            "ufw",
            [],
            [22],
            carried={self.DEMO: [8069]},
        )
        self.assertNotIn("odoo-closed", [r.role for r in ruleset.rules])
        self.assertEqual(ruleset.closed_paths, {})

    def test_status_lines_list_closed_paths(self):
        fw = _facts(DEBIAN_UFW_INACTIVE)
        fw.state = self.state()
        lines = [m for m in fwm.status_lines(fw)]
        closed = [
            m
            for m in lines
            if m.key == "Odoo ports closed for {path}: {ports}"
        ]
        self.assertEqual(
            [(m.params["path"], m.params["ports"]) for m in closed],
            [(self.DEMO, "8069, 8072"), (self.AUTRE, "8169")],
        )

    def test_config_forget_validated(self):
        cfg = FirewallConfig(forget=[self.DEMO + "/", self.DEMO]).validate()
        self.assertEqual(cfg.forget, [self.DEMO])
        with self.assertRaises(ValidationError):
            FirewallConfig(forget=["~/erplibre_demo"]).validate()


class TestPackages(unittest.TestCase):
    def test_apt(self):
        argv = fwm.install_argv(_host("debian"), ["ufw"])
        self.assertEqual(argv[:2], ["sh", "-c"])
        self.assertIn("apt-get update -qq", argv[2])
        self.assertEqual(argv[3:], ["sh", "ufw"])

    def test_epel_wrapper_on_rocky(self):
        argv = fwm.install_argv(_host("rocky", like=["rhel"]), ["fail2ban"])
        self.assertIn("dnf install -y epel-release", argv[2])
        self.assertEqual(argv[-1], "fail2ban")

    def test_no_epel_on_fedora(self):
        self.assertEqual(
            fwm.install_argv(_host("fedora"), ["fail2ban"]),
            ["dnf", "install", "-y", "fail2ban"],
        )
        self.assertEqual(
            fwm.install_argv(_host("rocky"), ["nftables"]),
            ["dnf", "install", "-y", "nftables"],
        )

    def test_pacman_and_zypper_names(self):
        self.assertEqual(
            fwm.install_argv(_host("arch"), ["python3-systemd"]),
            ["pacman", "-S", "--needed", "--noconfirm", "python-systemd"],
        )
        self.assertEqual(
            fwm.install_argv(_host("opensuse-tumbleweed"), ["nftables"]),
            ["zypper", "--non-interactive", "install", "nftables"],
        )

    def test_unknown_manager(self):
        with self.assertRaises(MissingDependency) as ctx:
            fwm.install_argv(_host("plan9"), ["ufw", "fail2ban"])
        self.assertEqual(ctx.exception.params, {"packages": "ufw fail2ban"})

    def test_install_notes(self):
        notes = fwm.install_notes(_host("rhel"), ["fail2ban", "nftables"])
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0].params, {"packages": "fail2ban"})
        self.assertEqual(fwm.install_notes(_host("rocky"), ["fail2ban"]), [])
        self.assertEqual(fwm.install_notes(_host("rhel"), ["nftables"]), [])


class TestStatusLines(unittest.TestCase):
    def test_none_detected(self):
        lines = fwm.status_lines(_facts(NOTHING))
        self.assertEqual(_keys(lines), ["Firewall: none detected"])

    def test_active_with_our_rules(self):
        fw = _facts(UBUNTU_UFW_ACTIVE)
        fw.ufw_added.append(OURS_SSH)
        lines = fwm.status_lines(fw)
        self.assertEqual(lines[0].key, "Firewall: {backend}, active")
        self.assertEqual(lines[0].params, {"backend": "ufw"})
        self.assertEqual(lines[1].params, {"count": 1})

    def test_inactive_and_unknown(self):
        lines = fwm.status_lines(_facts(DEBIAN_UFW_INACTIVE))
        self.assertEqual(lines[0].key, "Firewall: {backend}, inactive")
        fw = _facts(UNPRIVILEGED)
        fw.ufw_enabled = None
        lines = fwm.status_lines(fw)
        self.assertEqual(
            lines[0].key, "Firewall: {backend}, state unknown (needs sudo)"
        )
        self.assertEqual(len(lines), 1)

    def test_nftables_counts_state_rules(self):
        fw = _facts(ARCH_NFT)
        fw.nft_table = True
        fw.state = {
            "schema": 1,
            "backend": "nftables",
            "rules": [{"role": "ssh", "action": "allow", "port": 2222}],
        }
        lines = fwm.status_lines(fw)
        self.assertEqual(lines[0].key, "Firewall: {backend}, active")
        self.assertEqual(lines[1].params, {"count": 1})

    def test_guard_lines(self):
        fw = _facts(DEBIAN_UFW_INACTIVE)
        fw.rollback_armed = True
        fw.guard_pending = True
        fw.guard_fired = True
        keys = _keys(fwm.status_lines(fw))
        self.assertIn("An SSH guard rollback is pending", keys)
        self.assertNotIn(
            "An unconfirmed firewall change will be rolled back at the next"
            " boot",
            keys,
        )
        self.assertIn(
            "The SSH guard rolled the firewall back after the last change",
            keys,
        )
        fw.rollback_armed = False
        self.assertIn(
            "An unconfirmed firewall change will be rolled back at the next"
            " boot",
            _keys(fwm.status_lines(fw)),
        )

    def test_status_argv(self):
        self.assertEqual(
            fwm.status_argv("ufw"), [["ufw", "status", "verbose"]]
        )
        self.assertEqual(len(fwm.status_argv("firewalld")), 3)
        self.assertEqual(
            fwm.status_argv("nftables"),
            [["nft", "list", "table", "inet", "erplibre"]],
        )


if __name__ == "__main__":
    unittest.main()
