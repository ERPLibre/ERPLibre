#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Plans de sécurité : pare-feu, fail2ban, et leur place dans un
déploiement.

Les constructeurs sont purs : aucun test ne lance de commande, ni sudo, ni
ufw, ni fail2ban. Les faits du pare-feu viennent de sorties de sonde
inventées (parse_probe), ceux de fail2ban de Fail2banFacts construits à la
main. Hôtes, adresses et chemins sont inventés (example.test, plages de
documentation).
"""

import json
import posixpath
import unittest

from script.deploy_local import common, fail2ban, firewall, workspace
from script.deploy_local import plan as P
from script.deploy_local.common import (
    Message,
    MissingDependency,
    ValidationError,
)

WS = "/home/exemple/erplibre_demo"
GIT_WS = "/home/exemple/erplibre_git"
IMAGE = "docker.io/technolibre/erplibre:1.8.0_odoo_18.0_abc1234"
SSH = "ssh_connection=192.0.2.10 50022 198.51.100.7 22"

UFW_INACTIVE = """\
priv=1
ufw=1
ufw_version=0.36.2
ufw_enabled=0
ufw_active=0
ufw_default_in=DROP
ufw_ipv6=yes
firewalld=0
nft=1
nft_path=/usr/sbin/nft
nft_table=0
iptables=1
systemd_run=1
sshd_t_port=22
listen=0.0.0.0:22
rollback_armed=0
guard_pending=0
guard_fired=0
"""
NOTHING = """\
priv=1
ufw=0
firewalld=0
nft=0
iptables=0
systemd_run=1
sshd_t_port=22
rollback_armed=0
guard_pending=0
guard_fired=0
"""
FIREWALLD_RUNNING = """\
priv=1
ufw=0
firewalld=1
firewalld_version=1.3.4
firewalld_state=1
firewalld_zone=public
firewalld_target=default
firewalld_service=ssh
firewalld_policy=1
nft=1
nft_path=/usr/sbin/nft
iptables=1
systemd_run=1
sshd_t_port=22
rollback_armed=0
guard_pending=0
guard_fired=0
"""
NFT_ONLY = """\
priv=1
ufw=0
firewalld=0
nft=1
nft_path=/usr/bin/nft
nft_table=0
iptables=0
systemd_run=1
sshd_t_port=2222
rollback_armed=0
guard_pending=0
guard_fired=0
"""


def probe(text, ssh=True, **extra):
    """FirewallFacts d'une sortie de sonde ; `extra` ajoute des lignes
    clé=valeur (une liste répète la clé)."""
    lines = [text]
    for key, value in extra.items():
        for item in value if isinstance(value, list) else [value]:
            lines.append("%s=%s" % (key, item))
    if ssh:
        lines.append(SSH)
    return firewall.parse_probe("\n".join(lines))


def state_json(backend, rules=(), **kw):
    data = {
        "schema": 1,
        "backend": backend,
        "ssh_ports": [22],
        "rules": [dict(r) for r in rules],
        "kept_foreign": [],
        "enabled_by_us": False,
        "previous_default_incoming": "deny",
    }
    data.update(kw)
    return json.dumps(data)


def rule(role, action, port, source=None):
    return {
        "role": role,
        "action": action,
        "port": port,
        "proto": "tcp",
        "source": source,
    }


def host(target="local", os_id="debian", nopasswd=True, **kw):
    facts = common.HostFacts(
        target=target,
        user="exemple",
        group="exemple",
        home="/home/exemple",
        os_id=os_id,
        sudo_nopasswd=nopasswd,
        compose_cmd=["docker", "compose"],
        container_runtime="docker",
        container_cmd=["docker"],
        docker_without_sudo=True,
        rootless=False,
        commands={"systemctl": True},
        postgresql_unit=True,
    )
    for key, value in kw.items():
        setattr(facts, key, value)
    return facts


def f2b_facts(**kw):
    values = dict(
        privileged=True,
        installed=True,
        version="1.0.2",
        running=True,
        journal=True,
        systemd_module=True,
        logtarget="SYSTEMD-JOURNAL",
        actions=["ufw", "nftables-multiport", "nftables-allports"],
        nginx_error_logs=["/var/log/nginx/error.log"],
    )
    values.update(kw)
    return fail2ban.Fail2banFacts(**values)


# Les actions de fail2ban 0.11 : ufw, nftables-* et iptables-*.
OLD_UFW_ACTIONS = [
    "iptables-allports",
    "iptables-multiport",
    "nftables-allports",
    "nftables-multiport",
    "ufw",
]


def sec(fw, f2b=None):
    return workspace.HostSecurity(firewall=fw, fail2ban=f2b or f2b_facts())


def docker_record(**kw):
    values = dict(
        path=WS,
        mode="docker",
        odoo_version="18.0",
        image=IMAGE,
        config_method="compose",
        compose_project="erplibre_demo",
        compose_managed=True,
        ports={"http": 8069, "longpolling": 8072, "xmlrpcs": None},
        bind="0.0.0.0",
        list_db=False,
        proxy_mode=True,
        run_mode="compose",
        nginx=[{"path": "/etc/nginx/conf.d/erp.example.test.conf"}],
        domains=["erp.example.test"],
    )
    values.update(kw)
    return workspace.WorkspaceRecord(**values)


def git_record(**kw):
    values = dict(
        path=GIT_WS,
        mode="git",
        odoo_version="18.0",
        ports={"http": 8169, "longpolling": 8172, "xmlrpcs": None},
        list_db=False,
        proxy_mode=True,
        run_mode="systemd",
        service={"unit": "erplibre_erplibre_git", "scope": "system"},
        nginx=[{"path": "/etc/nginx/conf.d/git.example.test.conf"}],
        domains=["git.example.test"],
    )
    values.update(kw)
    return workspace.WorkspaceRecord(**values)


def ids(plan_or_steps):
    steps = getattr(plan_or_steps, "steps", plan_or_steps)
    return [s.id for s in steps]


def by_id(plan):
    return {s.id: s for s in plan.all_steps()}


def keys(messages):
    return [m.key for m in messages]


FW_CFG = firewall.FirewallConfig


# --------------------------------------------------------------------------- #
# Pare-feu
# --------------------------------------------------------------------------- #
class TestFirewallGuard(unittest.TestCase):
    def test_ssh_target_installs_then_arms_and_protects_each_step(self):
        facts = host(target="ssh:exemple@erp.example.test")
        built = P.plan_firewall(FW_CFG(), facts, sec(probe(NOTHING)), [])
        order = ids(built)
        for step_id in (
            "fw-snapshot-script",
            "fw-guard-script",
            "fw-guard-boot-unit",
            "fw-guard-boot-enable",
            "fw-snapshot",
            "fw-guard-arm",
            "fw-guard-confirm",
            "fw-guard-disarm",
        ):
            self.assertIn(step_id, order)
        arm = order.index("fw-guard-arm")
        confirm = order.index("fw-guard-confirm")
        # Un apt lent ne consomme pas la fenêtre de la garde.
        self.assertLess(order.index("fw-install"), order.index("fw-snapshot"))
        guarded = built.steps[arm + 1 : confirm + 1]
        self.assertEqual(
            ["fw-guard-armed", "fw-ufw-sync", "fw-ufw-default"]
            + ["fw-ufw-enable", "fw-guard-confirm"],
            ids(guarded),
        )
        self.assertEqual(firewall.guard_check_argv(), list(guarded[0].argv))
        self.assertEqual("fw-guard-expired", ids(guarded[0].on_failure)[0])
        # Activé au démarrage après la confirmation (Arch, Fedora).
        self.assertLess(confirm, order.index("fw-ufw-boot"))
        self.assertLess(order.index("fw-ufw-boot"), order.index("fw-state"))
        for n, step in enumerate(guarded, 1):
            tail = ids(step.on_failure)[-2:]
            self.assertEqual(
                ["fw-guard-fire-%d" % n, "fw-guard-fired-%d" % n], tail
            )
        for step in built.steps[: arm + 1]:
            self.assertFalse(
                any(s.id.startswith("fw-guard-fire") for s in step.on_failure)
            )
        confirm_step = built.steps[confirm]
        self.assertEqual("ssh", confirm_step.action_args["mode"])
        self.assertEqual(4, confirm_step.action_args["family"])
        self.assertFalse(confirm_step.interactive)
        all_ids = ids(built.all_steps())
        self.assertEqual(len(all_ids), len(set(all_ids)))

    def test_disarm_stops_before_state_when_late(self):
        facts = host(target="ssh:exemple@erp.example.test")
        built = P.plan_firewall(FW_CFG(), facts, sec(probe(UFW_INACTIVE)), [])
        order = ids(built)
        disarm = by_id(built)["fw-guard-disarm"]
        self.assertEqual(["fw-guard-late"], ids(disarm.on_failure))
        self.assertLess(
            order.index("fw-guard-disarm"), order.index("fw-state")
        )
        self.assertEqual("fw-status", order[-1])
        self.assertEqual(firewall.guard_disarm_argv(), list(disarm.argv))

    def test_local_console_has_no_guard(self):
        built = P.plan_firewall(
            FW_CFG(), host(), sec(probe(UFW_INACTIVE, ssh=False)), []
        )
        all_ids = ids(built.all_steps())
        self.assertFalse([i for i in all_ids if i.startswith("fw-guard")])
        self.assertNotIn("fw-snapshot", all_ids)
        self.assertEqual(
            [
                "fw-rules",
                "fw-ufw-sync",
                "fw-ufw-default",
                "fw-ufw-enable",
                "fw-ufw-boot",
                "fw-state",
                "fw-status",
            ],
            ids(built),
        )

    def test_local_over_ssh_asks_the_operator(self):
        built = P.plan_firewall(FW_CFG(), host(), sec(probe(UFW_INACTIVE)), [])
        confirm = by_id(built)["fw-guard-confirm"]
        self.assertEqual("prompt", confirm.action_args["mode"])
        self.assertTrue(confirm.interactive)
        self.assertTrue(built.interactive())

    def test_guard_off_warns_on_ssh(self):
        built = P.plan_firewall(
            FW_CFG(ssh_guard=False),
            host(target="ssh:exemple@erp.example.test"),
            sec(probe(UFW_INACTIVE)),
            [],
        )
        self.assertNotIn("fw-guard-arm", ids(built))
        self.assertIn(
            "Without the SSH guard, a wrong rule can lock you out of the host",
            keys(built.warnings),
        )

    def test_guard_delay_on_tty_sudo(self):
        facts = host(target="ssh:exemple@erp.example.test", nopasswd=False)
        built = P.plan_firewall(FW_CFG(), facts, sec(probe(UFW_INACTIVE)), [])
        arm = by_id(built)["fw-guard-arm"]
        self.assertEqual({"minutes": 10}, arm.params)
        self.assertIn("--on-active=600", arm.argv)
        with self.assertRaises(ValidationError) as err:
            P.plan_firewall(
                FW_CFG(guard_minutes=5), facts, sec(probe(UFW_INACTIVE)), []
            )
        self.assertIn("sudo password", err.exception.key)

    def test_guard_needs_systemd_run(self):
        fw = probe(UFW_INACTIVE.replace("systemd_run=1", "systemd_run=0"))
        with self.assertRaises(ValidationError) as err:
            P.plan_firewall(
                FW_CFG(),
                host(target="ssh:exemple@erp.example.test"),
                sec(fw),
                [],
            )
        self.assertEqual(
            "The SSH guard needs systemd-run on the host", err.exception.key
        )

    def test_sshd_jail_that_does_not_ignore_the_controller(self):
        f2b = f2b_facts(
            jails=[fail2ban.JailStatus("sshd", ignoreip=["127.0.0.1/8"])]
        )
        built = P.plan_firewall(
            FW_CFG(),
            host(target="ssh:exemple@erp.example.test"),
            sec(probe(UFW_INACTIVE), f2b),
            [],
        )
        warning = [
            w for w in built.warnings if w.key.startswith("fail2ban's sshd")
        ]
        self.assertEqual("192.0.2.10", warning[0].params["ip"])


class TestSshSessionWithoutConnection(unittest.TestCase):
    """Un shell root (`sudo -i`, `su -`) a perdu SSH_CONNECTION ; `who`
    liste encore la session distante."""

    def facts(self, *logins):
        return probe(UFW_INACTIVE, False, ssh_login=list(logins))

    def test_remote_login_arms_the_prompt_guard(self):
        fw = self.facts("198.51.100.7", ":0", "127.0.0.1")
        self.assertEqual(["198.51.100.7"], fw.ssh_logins)
        self.assertEqual("prompt", firewall.guard_mode("local", fw))
        self.assertEqual("198.51.100.7", firewall.operator_ip(fw))
        built = P.plan_firewall(FW_CFG(), host(), sec(fw), [])
        confirm = by_id(built)["fw-guard-confirm"]
        self.assertEqual("prompt", confirm.action_args["mode"])
        # Deux sessions : l'opérateur ne se distingue pas.
        fw = self.facts("198.51.100.7", "203.0.113.9")
        self.assertIsNone(firewall.operator_ip(fw))
        # Aucune session distante : la console.
        self.assertEqual("none", firewall.guard_mode("local", self.facts()))

    def test_ssh_allow_must_cover_every_remote_session(self):
        fw = self.facts("198.51.100.7")
        cfg = FW_CFG(ssh_allow=["203.0.113.0/24"])
        with self.assertRaises(ValidationError) as ctx:
            P.plan_firewall(cfg, host(), sec(fw), [])
        self.assertEqual({"ips": "198.51.100.7"}, ctx.exception.params)
        cfg = FW_CFG(ssh_allow=["198.51.100.0/24"])
        P.plan_firewall(cfg, host(), sec(fw), [])

    def test_fail2ban_ignores_the_single_remote_session(self):
        fw = self.facts("198.51.100.7")
        built = P.plan_fail2ban(F2B_CFG(), host(), sec(fw), [])
        host_jails = by_id(built)["f2b-jail-host"].write.content
        self.assertIn("198.51.100.7/32", host_jails)


class TestUnprivilegedView(unittest.TestCase):
    def test_nftables_unit_active_closes_recorded_ports(self):
        # Sans sudo, la table ne se lit pas : l'unité active la charge.
        text = "\n".join(
            [
                "priv=0",
                "nft=1",
                "nft_unit=enabled",
                "nft_unit_active=active",
                "state_json="
                + state_json("nftables", [rule("odoo-closed", "deny", 8069)]),
            ]
        )
        fw = firewall.parse_probe(text)
        self.assertIsNone(fw.nft_table)
        self.assertTrue(firewall.is_active(fw, "nftables"))
        self.assertEqual([8069], firewall.closed_ports(fw))
        fw.nft_unit_active = "inactive"
        self.assertIsNone(firewall.is_active(fw, "nftables"))
        self.assertEqual([], firewall.closed_ports(fw))

    def test_rootful_docker_is_never_closed_by_the_firewall(self):
        fw = probe(
            UFW_INACTIVE.replace("ufw_active=0", "ufw_active=1"),
            False,
            state_json=state_json(
                "ufw",
                [rule("odoo-closed", "deny", 8069)],
            ),
        )
        target = fail2ban.OdooTarget(
            path=WS, name="demo", mode="docker", ports=[8069], rootless=False
        )
        self.assertEqual([8069], firewall.closed_ports(fw))
        self.assertFalse(P.odoo_ports_closed(target, fw))
        target.rootless = True
        self.assertTrue(P.odoo_ports_closed(target, fw))


class TestSshPortsConfigured(unittest.TestCase):
    def test_live_port_is_kept(self):
        fw = probe(UFW_INACTIVE, False)
        fw.sshd_ports = [22, 2222]
        fw.ssh_server_port = 2222
        ports, notes = firewall.ssh_ports(fw, [22])
        self.assertEqual([22, 2222], ports)
        self.assertEqual({"port": 2222}, notes[0].params)

    def test_no_listening_port_is_refused(self):
        fw = probe(UFW_INACTIVE, False)
        with self.assertRaises(ValidationError):
            firewall.ssh_ports(fw, [2200])
        self.assertEqual(([22, 2200], []), firewall.ssh_ports(fw, [22, 2200]))


class TestFirewallRefusals(unittest.TestCase):
    def assert_refused(self, fw, key_part, cfg=None, target="local"):
        with self.assertRaises(ValidationError) as err:
            P.plan_firewall(cfg or FW_CFG(), host(target=target), sec(fw), [])
        self.assertIn(key_part, err.exception.key)

    def test_unprivileged_facts(self):
        fw = probe(UFW_INACTIVE.replace("priv=1", "priv=0"))
        self.assert_refused(fw, "needs sudo")

    def test_pending_guard(self):
        fw = probe(
            UFW_INACTIVE.replace("rollback_armed=0", "rollback_armed=1")
        )
        self.assert_refused(fw, "rollback is pending")

    def test_conflicting_foreign_ufw_rule(self):
        fw = probe(UFW_INACTIVE, ufw_added="ufw allow 8169/tcp")
        with self.assertRaises(ValidationError) as err:
            P.plan_firewall(FW_CFG(), host(), sec(fw), [git_record()])
        self.assertIn("ufw allow 8169/tcp", err.exception.params["rule"])

    def test_lockout(self):
        self.assert_refused(
            probe(UFW_INACTIVE),
            "not in the allowed list",
            cfg=FW_CFG(ssh_allow=["203.0.113.0/24"]),
        )

    def test_kept_ssh_allow_under_our_deny_is_refused(self):
        """L'accès SSH restreint de l'administrateur, gardé sous nos
        règles, passerait après notre refus SSH : l'ordre final fermerait
        le réseau autorisé, le plan s'arrête avant toute étape."""
        foreign = "ufw allow from 192.0.2.0/24 to any port 22 proto tcp"
        fw = probe(UFW_INACTIVE, ufw_added=foreign)
        with self.assertRaises(ValidationError) as err:
            P.plan_firewall(
                FW_CFG(ssh_allow=["192.0.2.0/24"]),
                host(target="ssh:exemple@erp.example.test"),
                sec(fw),
                [],
            )
        self.assertEqual(foreign, err.exception.params["rule"])

    def test_no_tool_and_no_install(self):
        with self.assertRaises(MissingDependency):
            P.plan_firewall(
                FW_CFG(install=False), host(), sec(probe(NOTHING, False)), []
            )


class TestFirewallBackends(unittest.TestCase):
    def test_ufw_default_and_enable_are_probed(self):
        built = P.plan_firewall(
            FW_CFG(), host(), sec(probe(UFW_INACTIVE, False)), []
        )
        steps = by_id(built)
        self.assertEqual(
            ["grep", "-q", '^DEFAULT_INPUT_POLICY="DROP"', "/etc/default/ufw"],
            steps["fw-ufw-default"].skip_if,
        )
        self.assertFalse(steps["fw-ufw-default"].skip_if_sudo)
        self.assertTrue(steps["fw-ufw-enable"].skip_if_sudo)
        self.assertEqual("firewall.ufw_sync", steps["fw-ufw-sync"].action)

    def test_tool_installed_by_the_plan_is_disabled_on_removal(self):
        """ufw (apt) ou firewalld (dnf) installé par le plan : l'état le
        note activé par nous, et le retrait le désactive au lieu de
        laisser le refus par défaut fermer 80/443."""
        states = {}
        for os_id, backend in (("debian", "ufw"), ("fedora", "firewalld")):
            with self.subTest(backend=backend):
                built = P.plan_firewall(
                    FW_CFG(), host(os_id=os_id), sec(probe(NOTHING, False)), []
                )
                state = json.loads(by_id(built)["fw-state"].write.content)
                self.assertEqual(backend, state["backend"])
                self.assertTrue(state["enabled_by_us"])
                states[backend] = state
        text = UFW_INACTIVE.replace("ufw_active=0", "ufw_active=1")
        text += "state_json=%s\n" % json.dumps(states["ufw"])
        built = P.plan_firewall_remove(host(), sec(probe(text, False)))
        self.assertIn("fw-ufw-disable", ids(built))
        self.assertEqual(
            [], by_id(built)["fw-ufw-delete"].action_args["rules"]
        )
        text = FIREWALLD_RUNNING
        text += "state_json=%s\n" % json.dumps(states["firewalld"])
        built = P.plan_firewall_remove(host(), sec(probe(text, False)))
        self.assertIn("fw-firewalld-stop", ids(built))

    def test_kept_foreign_ufw_rule_is_recorded(self):
        fw = probe(UFW_INACTIVE, False, ufw_added="ufw allow 22/tcp")
        built = P.plan_firewall(FW_CFG(), host(), sec(fw), [])
        state = json.loads(by_id(built)["fw-state"].write.content)
        self.assertEqual(["allow 22/tcp"], state["kept_foreign"])

    def test_firewalld_running_skips_when_unchanged(self):
        built = P.plan_firewall(
            FW_CFG(),
            host(os_id="fedora"),
            sec(probe(FIREWALLD_RUNNING, False)),
            [],
        )
        steps = by_id(built)
        for step_id in (
            "fw-firewalld-policy",
            "fw-firewalld-check",
            "fw-firewalld-reload",
            "fw-firewalld-f2b",
        ):
            self.assertEqual("sh", steps[step_id].skip_if[0], step_id)
            self.assertTrue(steps[step_id].skip_if_sudo)
        self.assertEqual(
            ["firewall-cmd", "--check-config"],
            steps["fw-firewalld-check"].argv,
        )
        self.assertEqual(
            ["fw-firewalld-restore"],
            ids(steps["fw-firewalld-check"].on_failure),
        )
        self.assertEqual(
            ["fw-status-1", "fw-status-2", "fw-status-3"], ids(built)[-3:]
        )

    def test_firewalld_not_running_is_started(self):
        text = FIREWALLD_RUNNING.replace(
            "firewalld_state=1", "firewalld_state=0"
        )
        built = P.plan_firewall(
            FW_CFG(backend="firewalld"),
            host(os_id="fedora"),
            sec(probe(text, False)),
            [],
        )
        steps = by_id(built)
        self.assertIn("fw-firewalld-start", steps)
        self.assertNotIn("fw-firewalld-reload", steps)
        self.assertIsNone(steps["fw-firewalld-policy"].skip_if)
        self.assertEqual(
            "firewall-offline-cmd", steps["fw-firewalld-check"].argv[0]
        )

    def test_firewalld_on_apt_writes_policy_before_install(self):
        built = P.plan_firewall(
            FW_CFG(backend="firewalld"),
            host(target="ssh:exemple@erp.example.test"),
            sec(probe(NOTHING)),
            [],
        )
        order = ids(built)
        self.assertEqual(1, order.count("fw-firewalld-policy"))
        self.assertLess(
            order.index("fw-guard-arm"), order.index("fw-firewalld-policy")
        )
        self.assertLess(
            order.index("fw-firewalld-policy"), order.index("fw-install")
        )
        # Le paquet démarre firewalld : l'installation reste gardée, puis
        # la garde est revérifiée avant de toucher à l'outil.
        self.assertLess(
            order.index("fw-install"), order.index("fw-guard-armed")
        )
        self.assertLess(
            order.index("fw-guard-armed"), order.index("fw-firewalld-check")
        )
        self.assertEqual(
            "Install {packages}", by_id(built)["fw-install"].description
        )

    def test_nftables(self):
        built = P.plan_firewall(
            FW_CFG(), host(os_id="arch"), sec(probe(NFT_ONLY, False)), []
        )
        # Démarrée, pas seulement activée : PartOf et ReloadPropagatedFrom
        # n'atteignent qu'une unité active.
        self.assertEqual(
            ["systemctl", "enable", "--now", firewall.NFT_UNIT],
            by_id(built)["fw-nft-enable"].argv,
        )
        self.assertEqual(
            [
                "fw-rules",
                "fw-nft-file",
                "fw-nft-check",
                "fw-nft-load",
                "fw-nft-unit",
                "fw-nft-daemon-reload",
                "fw-nft-enable",
                "fw-state",
                "fw-status",
            ],
            ids(built),
        )
        steps = by_id(built)
        self.assertIn("/usr/bin/nft -f", steps["fw-nft-unit"].write.content)
        self.assertIn(
            "2222", steps["fw-rules"].action_args["message"]["params"]["rules"]
        )


class TestDockerBindFix(unittest.TestCase):
    def test_docker_behind_nginx_is_published_on_loopback(self):
        built = P.plan_firewall(
            FW_CFG(),
            host(),
            sec(probe(UFW_INACTIVE, False)),
            [docker_record()],
        )
        order = ids(built)
        self.assertEqual(["fw-ws1-env-update", "fw-ws1-compose-up"], order[:2])
        values = built.steps[0].action_args["values"]
        self.assertEqual({"ERPLIBRE_BIND": "127.0.0.1"}, values)
        self.assertIn(
            "ERPLIBRE_BIND=127.0.0.1", built.steps[0].action_args["describe"]
        )

    def test_without_fix_no_step(self):
        built = P.plan_firewall(
            FW_CFG(docker_bind_loopback=False),
            host(),
            sec(probe(UFW_INACTIVE, False)),
            [docker_record()],
        )
        self.assertFalse([i for i in ids(built) if i.startswith("fw-ws")])
        # Le refus « odoo-closed » ne l'atteint pas : le plan le dit.
        published = [
            w
            for w in built.warnings
            if w.key.startswith("Docker publishes port")
        ]
        self.assertEqual(
            [8069, 8072], sorted(w.params["port"] for w in published)
        )

    def test_vhost_to_another_address_is_not_rebound(self):
        # Un vhost écrit à la main vers une autre machine, au même port.
        vhost = {
            "path": "/etc/nginx/conf.d/erp.example.test.conf",
            "upstream_ports": [8069],
            "local_ports": [],
        }
        built = P.plan_firewall(
            FW_CFG(),
            host(),
            sec(probe(UFW_INACTIVE, False)),
            [docker_record(nginx=[vhost])],
        )
        self.assertFalse([i for i in ids(built) if i.startswith("fw-ws")])
        rules = built.steps[0].action_args["message"]["params"]["rules"]
        self.assertNotIn("odoo-closed", rules)
        vhost["local_ports"] = [8069]
        built = P.plan_firewall(
            FW_CFG(),
            host(),
            sec(probe(UFW_INACTIVE, False)),
            [docker_record(nginx=[vhost])],
        )
        self.assertIn("fw-ws1-env-update", ids(built))


class TestFirewallRemove(unittest.TestCase):
    def test_ufw_without_state_deletes_ours(self):
        built = P.plan_firewall_remove(host(), sec(probe(UFW_INACTIVE, False)))
        self.assertEqual(["fw-ufw-delete", "fw-state-remove"], ids(built))
        self.assertEqual([], built.steps[0].action_args["rules"])

    def test_ufw_enabled_by_us_restores_and_disables(self):
        text = UFW_INACTIVE + "state_json=%s\n" % state_json(
            "ufw",
            [rule("ssh", "allow", 22)],
            enabled_by_us=True,
            previous_default_incoming="allow",
        )
        built = P.plan_firewall_remove(host(), sec(probe(text, False)))
        self.assertEqual(
            [
                "fw-ufw-delete",
                "fw-ufw-default-restore",
                "fw-ufw-disable",
                "fw-state-remove",
            ],
            ids(built),
        )
        self.assertEqual(
            ["ufw", "default", "allow", "incoming"], built.steps[1].argv
        )

    def test_ufw_keeps_ssh_when_it_stays_active(self):
        text = UFW_INACTIVE.replace("ufw_active=0", "ufw_active=1")
        text += "state_json=%s\n" % state_json(
            "ufw", [rule("ssh", "allow", 22), rule("web", "allow", 80)]
        )
        built = P.plan_firewall_remove(
            host(target="ssh:exemple@erp.example.test"), sec(probe(text))
        )
        steps = by_id(built)
        self.assertEqual(
            [rule("ssh", "allow", 22)],
            steps["fw-ufw-delete"].action_args["rules"],
        )
        self.assertIn("fw-state", steps)
        self.assertNotIn("fw-state-remove", steps)
        self.assertIn(
            "SSH stays open by the ERPLibre rule; remove it by hand if"
            " another rule covers it",
            keys(built.warnings),
        )
        # Retrait gardé : la garde l'entoure, et ses fichiers partent.
        order = ids(built)
        self.assertLess(
            order.index("fw-guard-arm"), order.index("fw-ufw-delete")
        )
        self.assertIn(
            "fw-guard-fire-1", ids(steps["fw-ufw-delete"].on_failure)
        )
        self.assertLess(
            order.index("fw-guard-disarm"), order.index("fw-guard-boot-remove")
        )

    def test_ufw_foreign_ssh_allow_removes_everything(self):
        text = UFW_INACTIVE.replace("ufw_active=0", "ufw_active=1")
        text += "ufw_added=ufw allow 22/tcp\n"
        text += "state_json=%s\n" % state_json(
            "ufw", [rule("ssh", "allow", 22)]
        )
        built = P.plan_firewall_remove(host(), sec(probe(text, False)))
        self.assertEqual(
            [], by_id(built)["fw-ufw-delete"].action_args["rules"]
        )
        self.assertIn("fw-state-remove", ids(built))

    def test_firewalld_keep_rewrites_policy(self):
        text = FIREWALLD_RUNNING.replace("firewalld_service=ssh\n", "")
        text += "state_json=%s\n" % state_json(
            "firewalld", [rule("ssh", "allow", 22)]
        )
        built = P.plan_firewall_remove(host(), sec(probe(text, False)))
        self.assertEqual(
            [
                "fw-firewalld-policy",
                "fw-firewalld-reload",
                "fw-firewalld-f2b",
                "fw-state",
            ],
            ids(built),
        )

    def test_firewalld_enabled_by_us_is_stopped(self):
        text = FIREWALLD_RUNNING + "state_json=%s\n" % state_json(
            "firewalld", [rule("ssh", "allow", 22)], enabled_by_us=True
        )
        built = P.plan_firewall_remove(host(), sec(probe(text, False)))
        self.assertEqual(
            ["fw-firewalld-remove", "fw-firewalld-stop", "fw-state-remove"],
            ids(built),
        )

    def test_nftables(self):
        text = NFT_ONLY + "state_json=%s\n" % state_json(
            "nftables", [rule("ssh", "allow", 2222)]
        )
        built = P.plan_firewall_remove(host(), sec(probe(text, False)))
        self.assertEqual(
            [
                "fw-nft-disable",
                "fw-nft-delete",
                "fw-nft-remove",
                "fw-nft-daemon-reload",
                "fw-state-remove",
            ],
            ids(built),
        )

    def test_refusals(self):
        with self.assertRaises(ValidationError):
            P.plan_firewall_remove(
                host(), sec(probe(UFW_INACTIVE.replace("priv=1", "priv=0")))
            )
        with self.assertRaises(ValidationError):
            P.plan_firewall_remove(
                host(),
                sec(
                    probe(
                        UFW_INACTIVE.replace(
                            "rollback_armed=0", "rollback_armed=1"
                        )
                    )
                ),
            )


class TestFirewallRollback(unittest.TestCase):
    def test_pending_guard(self):
        text = UFW_INACTIVE.replace("rollback_armed=0", "rollback_armed=1")
        built = P.plan_firewall_rollback(host(), sec(probe(text)))
        self.assertEqual(
            ["fw-guard-fire", "fw-guard-stop", "fw-guard-check", "fw-status"],
            ids(built),
        )
        self.assertEqual(
            ["/bin/sh", firewall.ROLLBACK_SCRIPT_PATH], built.steps[0].argv
        )
        self.assertFalse(built.steps[1].check)
        self.assertEqual("Roll the firewall back now", built.title)

    def test_boot_pending_marker_is_enough(self):
        text = UFW_INACTIVE.replace("guard_pending=0", "guard_pending=1")
        self.assertTrue(P.plan_firewall_rollback(host(), sec(probe(text))))

    def test_nothing_pending(self):
        with self.assertRaises(ValidationError) as err:
            P.plan_firewall_rollback(host(), sec(probe(UFW_INACTIVE)))
        self.assertEqual("No SSH guard is pending", err.exception.key)


class TestBareHostInstalls(unittest.TestCase):
    """Sur un hôte sans pare-feu ni fail2ban, le plan installe l'outil
    habituel du gestionnaire de paquets et fail2ban ; rien de ce qui est
    déjà là ; aucun gestionnaire connu : refus."""

    def test_backend_and_packages_per_package_manager(self):
        cases = {
            "debian": ("ufw", "sh"),
            "fedora": ("firewalld", "dnf"),
            "arch": ("nftables", "pacman"),
            "opensuse-leap": ("nftables", "zypper"),
        }
        bare = f2b_facts(installed=False, version=None, actions=None)
        for os_id, (backend, program) in cases.items():
            with self.subTest(os_id=os_id):
                built = P.plan_firewall(
                    FW_CFG(), host(os_id=os_id), sec(probe(NOTHING)), []
                )
                steps = by_id(built)
                self.assertEqual(program, steps["fw-install"].argv[0])
                self.assertEqual(
                    P.FIREWALL_PACKAGES[backend], steps["fw-install"].argv[-1]
                )
                self.assertTrue(steps["fw-install"].needs_sudo)
                built = P.plan_fail2ban(
                    F2B_CFG(), host(os_id=os_id), sec(probe(NOTHING), bare), []
                )
                install = by_id(built)["f2b-install"]
                self.assertEqual(program, install.argv[0])
                self.assertIn("fail2ban", install.argv)

    def test_nothing_installed_when_present(self):
        built = P.plan_firewall(FW_CFG(), host(), sec(probe(UFW_INACTIVE)), [])
        self.assertNotIn("fw-install", ids(built))
        built = P.plan_fail2ban(
            F2B_CFG(), host(), sec(probe(UFW_INACTIVE)), []
        )
        self.assertFalse(
            [i for i in ids(built) if i.startswith("f2b-install")]
        )

    def test_unknown_package_manager_is_refused(self):
        with self.assertRaises(ValidationError):
            P.plan_firewall(
                FW_CFG(), host(os_id="inconnu"), sec(probe(NOTHING)), []
            )
        bare = f2b_facts(installed=False, version=None, actions=None)
        with self.assertRaises(common.MissingDependency):
            P.plan_fail2ban(
                F2B_CFG(), host(os_id="inconnu"), sec(probe(NOTHING), bare), []
            )


# --------------------------------------------------------------------------- #
# fail2ban
# --------------------------------------------------------------------------- #
F2B_CFG = fail2ban.Fail2banConfig


class TestFail2ban(unittest.TestCase):
    def test_fresh_install_writes_files_before_packages(self):
        f2b = f2b_facts(
            installed=False,
            version=None,
            running=None,
            systemd_module=None,
            logtarget=None,
            actions=None,
            dbpurgeage=None,
            managed_files=["/etc/fail2ban/jail.d/erplibre-odoo-old.conf"],
        )
        built = P.plan_fail2ban(
            F2B_CFG(), host(), sec(probe(UFW_INACTIVE, False), f2b), []
        )
        order = ids(built)
        self.assertEqual(
            [
                "f2b-jail-host",
                "f2b-local",
                "f2b-prune",
                "f2b-install-journal",
                "f2b-install",
                "f2b-recidive-log",
                "f2b-test",
                "f2b-enable",
                "f2b-reload",
                "f2b-status",
            ],
            order,
        )
        steps = by_id(built)
        self.assertEqual(
            ["f2b-restore-1", "f2b-restore-2"],
            ids(steps["f2b-test"].on_failure),
        )
        self.assertEqual(
            {"path": fail2ban.HOST_JAIL_PATH},
            steps["f2b-restore-1"].params,
        )
        self.assertIn("python3-systemd", steps["f2b-install-journal"].argv)
        self.assertEqual(900, steps["f2b-install"].timeout)
        self.assertEqual(
            fail2ban.FAIL2BAN_LOG, steps["f2b-recidive-log"].argv[-1]
        )

    def test_nftables_package_when_no_tool(self):
        f2b = f2b_facts(installed=False, version=None, actions=None)
        built = P.plan_fail2ban(
            F2B_CFG(), host(), sec(probe(NOTHING, False), f2b), []
        )
        install = by_id(built)["f2b-install"]
        self.assertEqual(["fail2ban", "nftables"], install.argv[-2:])

    def test_version_floor(self):
        with self.assertRaises(ValidationError) as err:
            P.plan_fail2ban(
                F2B_CFG(),
                host(),
                sec(probe(UFW_INACTIVE, False), f2b_facts(version="0.9.7")),
                [],
            )
        self.assertIn("too old", err.exception.key)

    def odoo_jails(self, built):
        return [i for i in ids(built) if i.startswith("f2b-jail-odoo")]

    def test_odoo_jail_only_when_ports_are_closed(self):
        fw = probe(UFW_INACTIVE, False)
        public = P.plan_fail2ban(F2B_CFG(), host(), sec(fw), [git_record()])
        self.assertEqual([], self.odoo_jails(public))
        self.assertTrue(
            any("reachable without nginx" in w.key for w in public.warnings)
        )
        loopback = P.plan_fail2ban(
            F2B_CFG(), host(), sec(fw), [git_record(bind="127.0.0.1")]
        )
        self.assertEqual(["f2b-jail-odoo-1"], self.odoo_jails(loopback))
        self.assertIn("f2b-filter", ids(loopback))

    def test_ports_closed_by_active_recorded_rules(self):
        text = UFW_INACTIVE.replace("ufw_active=0", "ufw_active=1")
        text += "state_json=%s\n" % state_json(
            "ufw",
            [
                rule("odoo-closed", "deny", 8169),
                rule("odoo-closed", "deny", 8172),
            ],
        )
        built = P.plan_fail2ban(
            F2B_CFG(), host(), sec(probe(text, False)), [git_record()]
        )
        self.assertEqual(["f2b-jail-odoo-1"], self.odoo_jails(built))

    def test_rootful_docker_is_not_closed_by_rules(self):
        text = UFW_INACTIVE.replace("ufw_active=0", "ufw_active=1")
        text += "state_json=%s\n" % state_json(
            "ufw",
            [
                rule("odoo-closed", "deny", 8069),
                rule("odoo-closed", "deny", 8072),
            ],
        )
        built = P.plan_fail2ban(
            F2B_CFG(), host(), sec(probe(text, False)), [docker_record()]
        )
        self.assertEqual([], self.odoo_jails(built))

    def test_fix_steps_for_docker_and_git(self):
        records = [
            docker_record(bind="127.0.0.1"),
            git_record(bind="127.0.0.1", proxy_mode=False),
        ]
        built = P.plan_fail2ban(
            F2B_CFG(), host(), sec(probe(UFW_INACTIVE, False)), records
        )
        order = ids(built)
        self.assertEqual(
            [
                "f2b-ws1-compose-write",
                "f2b-ws1-compose-up",
                "f2b-ws2-conf-edit",
                "f2b-ws2-service-restart",
            ],
            order[:4],
        )
        compose_text = built.steps[0].write.content
        self.assertIn("driver: journald", compose_text)
        edit = built.steps[2].action_args["edit"]["set_options"]
        self.assertEqual({"proxy_mode": "True"}, edit)
        jails = [
            s.write.content
            for s in built.steps
            if s.id.startswith("f2b-jail-odoo")
        ]
        self.assertIn("CONTAINER_TAG=erplibre-erplibre_demo", jails[0])
        self.assertIn("_SYSTEMD_UNIT=erplibre_erplibre_git.service", jails[1])

    def test_git_foreground_gets_a_logfile(self):
        record = git_record(
            bind="127.0.0.1", run_mode="foreground", service=None
        )
        built = P.plan_fail2ban(
            F2B_CFG(), host(), sec(probe(UFW_INACTIVE, False)), [record]
        )
        self.assertEqual(
            [
                "f2b-ws1-logdir",
                "f2b-ws1-logfile-touch",
                "f2b-ws1-conf-edit",
                "f2b-ws1-restart-hint",
            ],
            ids(built)[:4],
        )
        logfile = fail2ban.default_logfile(GIT_WS)
        self.assertEqual(logfile, built.steps[1].argv[-1])
        self.assertEqual(
            ["test", "-d", posixpath.dirname(logfile)],
            built.steps[0].skip_if,
        )

    def test_log_level_hiding_logins_gets_a_handler(self):
        record = git_record(bind="127.0.0.1", log_level="warn")
        built = P.plan_fail2ban(
            F2B_CFG(), host(), sec(probe(UFW_INACTIVE, False)), [record]
        )
        edit = by_id(built)["f2b-ws1-conf-edit"].action_args["edit"]
        self.assertEqual(
            fail2ban.ODOO_LOG_HANDLER, edit["set_options"]["log_handler"]
        )

    def test_banaction_follows_the_same_plan_firewall(self):
        steps, _w = P.fail2ban_steps(
            F2B_CFG(),
            host(),
            sec(probe(NOTHING, False), f2b_facts(actions=None)),
            [],
            backend="ufw",
        )
        host_jail = [s for s in steps if s.id == "f2b-jail-host"][0]
        self.assertIn("banaction = ufw", host_jail.write.content)

    def test_planned_ufw_with_fail2ban_0_11_bans_through_iptables(self):
        steps, _w = P.fail2ban_steps(
            F2B_CFG(),
            host(),
            sec(
                probe(NOTHING, False),
                f2b_facts(version="0.11.2", actions=OLD_UFW_ACTIONS),
            ),
            [],
            backend="ufw",
        )
        text = [s for s in steps if s.id == "f2b-jail-host"][0].write.content
        self.assertNotIn("banaction = ufw", text)
        self.assertIn("banaction = iptables-multiport", text)
        self.assertIn("banaction = iptables-allports", text)

    def test_remove(self):
        f2b = f2b_facts(
            managed_files=[fail2ban.HOST_JAIL_PATH, fail2ban.ODOO_FILTER_PATH],
            auth_log=None,
        )
        built = P.plan_fail2ban_remove(host(), sec(probe(UFW_INACTIVE), f2b))
        self.assertEqual(["f2b-remove", "f2b-test", "f2b-reload"], ids(built))
        self.assertEqual(
            [
                "rm",
                "-f",
                "--",
                fail2ban.HOST_JAIL_PATH,
                fail2ban.ODOO_FILTER_PATH,
            ],
            built.steps[0].argv,
        )
        self.assertTrue(
            any("stock sshd jail" in w.key for w in built.warnings)
        )
        empty = P.plan_fail2ban_remove(host(), sec(probe(UFW_INACTIVE)))
        self.assertEqual(["f2b-nothing"], ids(empty))
        self.assertEqual("message", empty.steps[0].kind)

    def test_unban(self):
        built = P.plan_unban(host(), "203.0.113.9", "sshd")
        self.assertEqual(["f2b-unban", "f2b-status"], ids(built))
        self.assertEqual(
            ["fail2ban-client", "set", "sshd", "unbanip", "203.0.113.9"],
            built.steps[0].argv,
        )
        self.assertEqual({"ip": "203.0.113.9"}, built.steps[0].params)
        with self.assertRaises(ValidationError):
            P.plan_unban(host(), "not-an-ip")


# --------------------------------------------------------------------------- #
# Déploiement complet
# --------------------------------------------------------------------------- #
def deploy_cfg(**kw):
    values = dict(
        workspace="/home/exemple/erplibre_new",
        mode="git",
        run_mode="foreground",
        list_db=False,
        install=False,
        firewall=FW_CFG(),
        fail2ban=F2B_CFG(),
    )
    values.update(kw)
    return P.DeployConfig(**values)


class TestDeployWithSecurity(unittest.TestCase):
    def test_security_state_required(self):
        with self.assertRaises(ValidationError) as err:
            P.plan_deploy(deploy_cfg(), host())
        self.assertEqual(
            "Read the host security state first", err.exception.key
        )

    def test_deferred_preview_without_sudo(self):
        built = P.plan_deploy(
            deploy_cfg(),
            host(),
            security=sec(probe(UFW_INACTIVE.replace("priv=1", "priv=0"))),
            defer_security=True,
        )
        order = ids(built)
        self.assertIn("security-deferred", order)
        self.assertFalse([i for i in order if i.startswith(("fw-", "f2b-"))])
        self.assertTrue(built.interactive())
        # Lu avec sudo : le plan complet, même avec defer_security.
        built = P.plan_deploy(
            deploy_cfg(),
            host(),
            security=sec(probe(UFW_INACTIVE)),
            defer_security=True,
        )
        self.assertNotIn("security-deferred", ids(built))

    def test_nginx_installed_by_the_same_plan_gets_its_jails(self):
        cfg = deploy_cfg(
            firewall=None, nginx=True, domains=["erp.example.test"]
        )
        built = P.plan_deploy(
            cfg,
            host(),
            security=sec(probe(UFW_INACTIVE), f2b_facts(nginx_error_logs=[])),
            records=[],
        )
        order = ids(built)
        jails = by_id(built)["f2b-jail-host"].write.content
        self.assertIn("[nginx-botsearch]", jails)
        self.assertLess(order.index("f2b-nginx-log"), order.index("f2b-test"))
        self.assertNotIn(
            "No nginx error log yet: the nginx jails are skipped",
            keys(built.warnings),
        )

    def test_combined_plan(self):
        records = [docker_record(), git_record(proxy_mode=False)]
        built = P.plan_deploy(
            deploy_cfg(),
            host(target="ssh:exemple@erp.example.test"),
            security=sec(probe(UFW_INACTIVE)),
            records=records,
        )
        order = ids(built)
        self.assertFalse(
            [i for i in order if i.startswith(("fw-ws", "f2b-ws"))]
        )
        self.assertLess(order.index("fw-state"), order.index("f2b-test"))
        self.assertLess(order.index("conf-edit"), order.index("fw-rules"))
        self.assertIn("logdir", order)
        fixes = [
            w
            for w in built.warnings
            if w.key == P.security_fix_warning("").key
        ]
        self.assertEqual({WS, GIT_WS}, {w.params["path"] for w in fixes})
        # La config déployée porte ses propres corrections.
        self.assertEqual(
            fail2ban.default_logfile("/home/exemple/erplibre_new"),
            built.config["logfile"],
        )
        self.assertEqual(
            ["fw-guard-fire-2", "fw-guard-fired-2"],
            ids(by_id(built)["fw-ufw-sync"].on_failure),
        )

    def test_docker_deploy_is_bound_and_logged_to_journald(self):
        cfg = P.DeployConfig(
            workspace="/home/exemple/erplibre_new",
            image=IMAGE,
            list_db=False,
            nginx=True,
            domains=["erp.example.test"],
            bind="0.0.0.0",
            firewall=FW_CFG(),
            fail2ban=F2B_CFG(),
            dns_proxied=True,
        ).normalized(host())
        self.assertEqual("127.0.0.1", cfg.bind)
        self.assertEqual("journald", cfg.log_driver)
        self.assertTrue(cfg.proxy_mode)
        self.assertTrue(cfg.fail2ban.behind_cdn)
        again = cfg.normalized(host())
        self.assertEqual(cfg.to_dict(), again.to_dict())

    def test_config_round_trip(self):
        cfg = deploy_cfg(
            firewall=FW_CFG(ssh_allow=["192.0.2.0/24"]),
            log_handler=[fail2ban.ODOO_LOG_HANDLER],
        )
        data = json.loads(json.dumps(cfg.to_dict()))
        back = P.DeployConfig.from_dict(data)
        self.assertEqual(["192.0.2.0/24"], back.firewall.ssh_allow)
        self.assertEqual(cfg.fail2ban.to_dict(), back.fail2ban.to_dict())
        self.assertEqual([fail2ban.ODOO_LOG_HANDLER], back.log_handler)

    def test_validation(self):
        with self.assertRaises(ValidationError):
            deploy_cfg(log_driver="syslog").validate()
        with self.assertRaises(ValidationError):
            deploy_cfg(logfile="relative.log").validate()
        with self.assertRaises(ValidationError):
            deploy_cfg(firewall=FW_CFG(ssh_allow=["x"])).validate()


class TestPrepAndPrefix(unittest.TestCase):
    def test_prefix_reaches_rollbacks(self):
        inner = P.Step(id="b", description="d", argv=["true"])
        outer = P.Step(
            id="a", description="d", argv=["true"], on_failure=[inner]
        )
        out = P.prefix_steps([outer], "fw-ws1")
        self.assertEqual(["fw-ws1-a"], ids(out))
        self.assertEqual(["fw-ws1-b"], ids(out[0].on_failure))
        self.assertEqual("a", outer.id)

    def test_unmanaged_compose_only_warns_for_the_log_driver(self):
        record = docker_record(
            bind="127.0.0.1",
            compose_managed=False,
            compose_settings={"env_refs": ["ERPLIBRE_BIND"]},
        )
        steps, warnings = P.security_prep_steps(
            record, host(), "f2b-ws1", log_driver="journald"
        )
        self.assertEqual([], steps)
        self.assertIn("docker-compose.yml was edited by hand", warnings[0].key)

    def test_git_logfile_steps_in_deploy(self):
        cfg = P.DeployConfig(
            workspace="/home/exemple/erplibre_new",
            mode="git",
            run_mode="systemd",
            list_db=False,
            install=False,
            logfile="/var/log/erplibre/erplibre_new/odoo.log",
        ).normalized(host())
        steps = P.plan_workspace_git(cfg, host())
        order = ids(steps)
        self.assertLess(order.index("logdir"), order.index("conf-edit"))
        conf = [s for s in steps if s.id == "conf-edit"][0]
        self.assertEqual(
            "/var/log/erplibre/erplibre_new/odoo.log",
            conf.action_args["edit"]["set_options"]["logfile"],
        )
        self.assertEqual(
            ["install", "-d", "-m", "0750", "-o", "exemple", "-g", "exemple"],
            [s for s in steps if s.id == "logdir"][0].argv[:8],
        )

    def test_messages_are_engine_keys(self):
        built = P.plan_firewall(
            FW_CFG(), host(), sec(probe(UFW_INACTIVE, False)), []
        )
        message = Message.from_dict(
            by_id(built)["fw-rules"].action_args["message"]
        )
        self.assertEqual("Firewall rules ({backend}): {rules}", message.key)


# --------------------------------------------------------------------------- #
# Recherche plus étroite : rien n'est rouvert ni oublié en silence
# --------------------------------------------------------------------------- #
AUTRE = "/home/exemple/git/erplibre_autre"


class TestNarrowerSearch(unittest.TestCase):
    """Un passage qui ne voit qu'une partie des workspaces garde les refus
    et les prisons des autres, décidés par le chemin ENREGISTRÉ."""

    def fw(self):
        text = UFW_INACTIVE + "state_json=%s\n" % state_json(
            "ufw",
            [rule("odoo-closed", "deny", 8269)],
            closed_paths={AUTRE: [8269, 8272], WS: [8069, 8072]},
        )
        return probe(text)

    def fw_plan(self, records, cfg=None):
        return P.plan_firewall(
            cfg or FW_CFG(), host(), sec(self.fw()), records
        )

    def state(self, built):
        return json.loads(by_id(built)["fw-state"].write.content)

    def denied(self, built):
        content = by_id(built)["fw-rules"].action_args["message"]
        return content["params"]["rules"]

    def test_unseen_path_keeps_its_deny(self):
        built = self.fw_plan([docker_record()])
        self.assertIn(
            "deny tcp/8269 from any (odoo-closed)", self.denied(built)
        )
        self.assertIn(
            "deny tcp/8272 from any (odoo-closed)", self.denied(built)
        )
        self.assertEqual(
            self.state(built)["closed_paths"],
            {AUTRE: [8269, 8272], WS: [8069, 8072]},
        )
        carried = [
            w for w in built.warnings if w.key.startswith("Odoo ports {ports}")
        ]
        self.assertEqual([AUTRE], [w.params["path"] for w in carried])

    def test_forget_drops_it(self):
        built = self.fw_plan([docker_record()], FW_CFG(forget=[AUTRE]))
        self.assertNotIn("8269", self.denied(built))
        self.assertEqual(self.state(built)["closed_paths"], {WS: [8069, 8072]})

    def test_seen_workspace_without_nginx_reopens_a_carried_port(self):
        # Le workspace vu reprend 8269 sans nginx : ses propres règles
        # décident (odoo-direct), le refus reporté ne le masque pas.
        record = git_record(
            path=WS,
            nginx=[],
            ports={"http": 8269, "longpolling": 8272, "xmlrpcs": None},
        )
        built = self.fw_plan([record])
        rules = self.denied(built)
        self.assertIn("allow tcp/8269 from any (odoo-direct)", rules)
        self.assertNotIn("deny tcp/8269", rules)
        self.assertEqual(self.state(built)["closed_paths"], {})

    def test_unmanaged_record_is_not_a_target(self):
        clone = git_record(path=AUTRE, managed=False, bind="127.0.0.1")
        built = self.fw_plan([docker_record(), clone])
        # Non géré : invisible, donc ses ports restent ceux de l'état.
        self.assertIn(
            "deny tcp/8269 from any (odoo-closed)", self.denied(built)
        )
        f2b = P.plan_fail2ban(
            F2B_CFG(), host(), sec(probe(UFW_INACTIVE, False)), [clone]
        )
        self.assertNotIn("f2b-jail-odoo-1", ids(f2b))


def _jail(path, logpath=None):
    target = fail2ban.OdooTarget(
        path=path,
        name=posixpath.basename(path)[:10],
        mode="git",
        run_mode="foreground",
        ports=[8169, 8172],
    )
    if logpath:
        src = fail2ban.LogSource("file", logpath=logpath)
    else:
        src = fail2ban.LogSource("journal", journalmatch="_SYSTEMD_UNIT=x")
    return fail2ban.render_odoo_jail(
        target,
        src,
        F2B_CFG(),
        fail2ban.BANACTIONS["nftables"],
        ["%(known/ignoreip)s"],
    )


class TestNarrowerSearchFail2ban(unittest.TestCase):
    DEMO = "/home/exemple/erplibre_demo"
    DEV = "/home/exemple/erplibre_dev"
    DEMO_FILE = fail2ban.JAIL_DIR + "/erplibre-odoo-erplibre_d.conf"
    DEV_FILE = fail2ban.JAIL_DIR + "/erplibre-odoo-erplibre-2.conf"

    def plan(self, records, cfg=None, log_exists=None):
        f2b = f2b_facts(
            managed_files=[
                fail2ban.ODOO_FILTER_PATH,
                fail2ban.HOST_JAIL_PATH,
                self.DEMO_FILE,
                self.DEV_FILE,
            ],
            jail_files={
                self.DEMO_FILE: _jail(self.DEMO),
                self.DEV_FILE: _jail(self.DEV, "/var/log/erplibre/d/odoo.log"),
            },
            log_exists=log_exists or {},
        )
        return P.plan_fail2ban(
            cfg or F2B_CFG(),
            host(),
            sec(probe(UFW_INACTIVE, False), f2b),
            records,
        )

    def written(self, built):
        return {
            s.write.path: s.write.content
            for s in built.all_steps()
            if s.write is not None
        }

    def pruned(self, built):
        steps = by_id(built)
        return steps["f2b-prune"].argv[3:] if "f2b-prune" in steps else []

    def test_seen_workspace_never_takes_the_kept_name(self):
        # « erplibre_dev » se coupe en « erplibre_d », nom de la prison
        # gardée de « erplibre_demo » : il en prend un autre.
        dev = git_record(path=self.DEV, bind="127.0.0.1")
        built = self.plan([dev])
        written = self.written(built)
        self.assertNotIn(self.DEMO_FILE, written)
        self.assertTrue(
            written[self.DEV_FILE].startswith(
                "# erplibre-workspace: " + self.DEV
            )
        )
        self.assertNotIn(self.DEMO_FILE, self.pruned(built))
        kept = [w for w in built.warnings if "is kept" in w.key]
        self.assertEqual([self.DEMO], [w.params["path"] for w in kept])

    def test_forget_and_dead_log(self):
        built = self.plan([], F2B_CFG(forget=[self.DEMO]))
        self.assertIn(self.DEMO_FILE, self.pruned(built))
        self.assertNotIn(self.DEV_FILE, self.pruned(built))
        built = self.plan(
            [], log_exists={"/var/log/erplibre/d/odoo.log": False}
        )
        self.assertIn(self.DEV_FILE, self.pruned(built))
        self.assertNotIn(self.DEMO_FILE, self.pruned(built))
        self.assertIn(
            "fail2ban jail {jail} is removed: its log file {log} no longer"
            " exists",
            keys(built.warnings),
        )
        # Un journal dont l'existence est inconnue garde la prison.
        built = self.plan([])
        self.assertEqual([], self.pruned(built))
        self.assertIn("f2b-filter", ids(built))


if __name__ == "__main__":
    unittest.main()
