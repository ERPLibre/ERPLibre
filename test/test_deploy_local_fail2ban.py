#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""fail2ban du moteur de déploiement local : filtre, sources, fichiers.

Ce que ces tests gardent :

- le filtre Odoo prend la DERNIÈRE adresse d'une ligne d'échec, suffixe de
  performance d'Odoo 18 et couleurs compris : un identifiant qui contient
  « from <adresse> » ne détourne pas le bannissement ;
- une prison Odoo n'existe que là où l'adresse journalisée est sûre, et sa
  source (journal de l'unité, journald du conteneur, fichier) suit le mode
  du workspace ; une prison sautée ne demande aucune correction ;
- l'action de bannissement suit un pare-feu ACTIF, et ignoreip garde la
  liste blanche de l'administrateur et l'adresse du client SSH ;
- les fichiers rendus ne portent jamais de section [DEFAULT], et un fichier
  géré que le rendu n'écrit plus est désigné comme périmé ;
- la sonde se lit sans lever, sur des sorties de fail2ban-client figées.

Aucun fail2ban réel n'est touché : la sonde n'est vérifiée que par
`sh -n`, et le pare-feu est simulé dans le choix de l'action.
"""

import hashlib
import re
import shutil
import subprocess
import types
import unittest
from unittest import mock

from script.deploy_local import common, fail2ban
from script.deploy_local.fail2ban import (
    Fail2banConfig,
    Fail2banFacts,
    JailStatus,
    LogSource,
    OdooTarget,
)

WS = "/home/exemple/erplibre_demo"
HOST_RE = r"(?P<host>[0-9a-fA-F.:]+)"
PREFIX = (
    "2026-01-02 03:04:05,678 1234 INFO demo "
    "odoo.addons.base.models.res_users: "
)
FAILED = PREFIX + "Login failed for db:demo login:admin from 203.0.113.9"


def _match(line):
    """L'adresse que le filtre retient sur `line`, ou None."""
    regex = fail2ban.ODOO_FAILREGEX.replace("<ADDR>", HOST_RE)
    found = re.search(regex, line)
    return found.group("host") if found else None


def _target(**values):
    """Un workspace git sous systemd, sans nginx, aux champs donnés."""
    data = dict(
        path=WS,
        name="erplibre_d",
        mode="git",
        run_mode="systemd",
        unit="erplibre_demo.service",
        ports=[8069, 8072],
    )
    data.update(values)
    return OdooTarget(**data)


def _docker(**values):
    """Un workspace Docker derrière nginx, publié en boucle locale."""
    data = dict(
        mode="docker",
        run_mode="compose",
        unit=None,
        compose_project="erplibre_demo",
        config_method="compose",
        behind_nginx=True,
        proxy_mode=True,
        public_bind=False,
        runtime="docker",
        rootless=False,
    )
    data.update(values)
    return _target(**data)


def _f2b(**values):
    """Des faits de fail2ban : installé, journal et module systemd."""
    data = dict(
        privileged=True,
        installed=True,
        version="1.0.2",
        running=True,
        journal=True,
        systemd_module=True,
        logtarget="SYSTEMD-JOURNAL",
        actions=None,
        nginx_error_logs=["/var/log/nginx/error.log"],
    )
    data.update(values)
    return Fail2banFacts(**data)


def _keys(messages):
    return [m.key for m in messages]


class TestFilter(unittest.TestCase):
    def test_odoo_12_to_15_line(self):
        self.assertEqual(_match(FAILED), "203.0.113.9")

    def test_odoo_18_perf_suffix(self):
        self.assertEqual(_match(FAILED + " 3 0.004 0.010"), "203.0.113.9")
        self.assertEqual(_match(FAILED + " - - -"), "203.0.113.9")

    def test_cursor_mode_and_colours(self):
        line = (
            FAILED + " \x1b[1;32m\x1b[1;49m3\x1b[0m"
            " \x1b[1;33m0.004\x1b[0m 0.010 ro->rw"
        )
        self.assertEqual(_match(line), "203.0.113.9")

    def test_syslog_form(self):
        line = (
            "Odoo Server 18.0:demo:INFO:odoo.addons.base.models.res_users:"
            "Login failed for db:demo login:admin from 203.0.113.9"
        )
        self.assertEqual(_match(line), "203.0.113.9")

    def test_ipv6(self):
        line = PREFIX + "Login failed for db:demo login:a from 2001:db8::7"
        self.assertEqual(_match(line), "2001:db8::7")

    def test_injected_login_keeps_the_real_address(self):
        line = (
            PREFIX + "Login failed for db:demo login:x from 192.0.2.10"
            " from 203.0.113.9"
        )
        self.assertEqual(_match(line), "203.0.113.9")
        self.assertEqual(_match(line + " 3 0.004 0.010"), "203.0.113.9")

    def test_injected_address_with_fake_suffix_does_not_match(self):
        line = (
            PREFIX + "Login failed for db:demo login:x from 192.0.2.10"
            " 1 2 3 from n/a"
        )
        self.assertIsNone(_match(line))

    def test_success_and_other_loggers_do_not_match(self):
        self.assertIsNone(
            _match(
                PREFIX + "Login successful for db:demo login:admin"
                " from 203.0.113.9"
            )
        )
        self.assertIsNone(_match(FAILED.replace("res_users", "res_partner")))

    def test_render_filter(self):
        text = fail2ban.render_filter()
        self.assertTrue(text.startswith(fail2ban.MANAGED_HEADER))
        self.assertIn("[INCLUDES]\nbefore = common.conf", text)
        self.assertIn("failregex = " + fail2ban.ODOO_FAILREGEX, text)
        self.assertIn("datepattern = {^LN-BEG}", text)
        self.assertNotIn("%", text)


class TestLoginLogged(unittest.TestCase):
    def test_defaults(self):
        self.assertTrue(fail2ban.login_logged(None, []))
        self.assertTrue(fail2ban.login_logged("info", []))
        self.assertTrue(fail2ban.login_logged("debug", []))

    def test_log_level_warn_hides_and_handler_restores(self):
        self.assertFalse(fail2ban.login_logged("warn", []))
        self.assertFalse(fail2ban.login_logged("error", []))
        self.assertTrue(
            fail2ban.login_logged("warn", [fail2ban.ODOO_LOG_HANDLER])
        )

    def test_handlers(self):
        self.assertFalse(fail2ban.login_logged(None, ["odoo:WARNING"]))
        self.assertFalse(fail2ban.login_logged(None, [":ERROR"]))
        self.assertTrue(
            fail2ban.login_logged(
                None, [":ERROR", "odoo.addons.base.models.res_users:INFO"]
            )
        )
        # Une liste en une seule chaîne, comme odoo.conf l'écrit.
        self.assertFalse(
            fail2ban.login_logged(None, [":INFO,odoo.addons:ERROR"])
        )
        # getattr(logging, "warning") échoue : Odoo retombe sur INFO.
        self.assertTrue(fail2ban.login_logged(None, ["odoo:warning"]))
        # NOTSET renvoie au parent.
        self.assertFalse(
            fail2ban.login_logged(None, ["odoo:WARNING", "odoo.addons:NOTSET"])
        )


class TestJailName(unittest.TestCase):
    def test_cut_to_the_chain_limit(self):
        name = fail2ban.odoo_jail_name(WS, [])
        self.assertEqual(name, "erplibre_d")
        self.assertLessEqual(
            len(fail2ban.ODOO_JAIL_PREFIX + name), fail2ban.ODOO_JAIL_MAX
        )
        self.assertEqual(fail2ban.odoo_jail_name("/srv/demo"), "demo")

    def test_collision_suffix(self):
        self.assertEqual(
            fail2ban.odoo_jail_name(WS, ["erplibre_d"]), "erplibre-2"
        )
        self.assertEqual(
            fail2ban.odoo_jail_name(
                WS, ["erplibre_d", "erplibre-odoo-erplibre-2"]
            ),
            "erplibre-3",
        )

    def test_target_jail_and_default_logfile(self):
        self.assertEqual(_target().jail(), "erplibre-odoo-erplibre_d")
        self.assertEqual(
            fail2ban.default_logfile(WS),
            "/var/log/erplibre/erplibre_demo-%s/odoo.log"
            % hashlib.sha1(WS.encode("utf-8")).hexdigest()[:6],
        )
        # Même nom de dossier, chemins différents : deux journaux.
        self.assertNotEqual(
            fail2ban.default_logfile("/srv/a/erplibre"),
            fail2ban.default_logfile("/srv/b/erplibre/"),
        )
        self.assertEqual(
            fail2ban.default_logfile("/srv/a/erplibre"),
            fail2ban.default_logfile("/srv/a/erplibre/"),
        )


class TestLogSource(unittest.TestCase):
    def test_git_systemd_journal(self):
        src = fail2ban.log_source(_target(), _f2b())
        self.assertEqual(src.kind, "journal")
        self.assertEqual(
            src.journalmatch, "_SYSTEMD_UNIT=erplibre_demo.service"
        )
        self.assertEqual((src.fixes, src.warnings), ([], []))
        self.assertFalse(src.user_journal)

    def test_git_systemd_user_scope_and_bare_unit(self):
        src = fail2ban.log_source(
            _target(unit="erplibre_demo", unit_scope="user"), _f2b()
        )
        self.assertEqual(
            src.journalmatch, "_SYSTEMD_USER_UNIT=erplibre_demo.service"
        )
        self.assertTrue(src.user_journal)

    def test_logfile_wins(self):
        src = fail2ban.log_source(
            _target(logfile="/var/log/odoo/demo.log"), _f2b()
        )
        self.assertEqual(
            (src.kind, src.logpath, src.utc),
            ("file", "/var/log/odoo/demo.log", True),
        )

    def test_git_foreground(self):
        target = _target(run_mode="foreground", unit=None)
        src = fail2ban.log_source(target, _f2b())
        self.assertEqual(src.kind, "file")
        self.assertEqual(src.logpath, fail2ban.default_logfile(WS))
        self.assertEqual(src.fixes, ["logfile"])
        self.assertEqual(
            src.warnings[0].params["path"], fail2ban.default_logfile(WS)
        )
        self.assertEqual(
            fail2ban.log_source(target, _f2b(), fix=False).kind, "none"
        )
        with_file = _target(
            run_mode="foreground", unit=None, logfile="/srv/odoo.log"
        )
        self.assertEqual(
            fail2ban.log_source(with_file, _f2b(), fix=False).kind, "file"
        )

    def test_docker_journald_and_json_file(self):
        src = fail2ban.log_source(_docker(log_driver="journald"), _f2b())
        self.assertEqual(src.kind, "journal")
        self.assertEqual(
            src.journalmatch, "CONTAINER_TAG=erplibre-erplibre_demo"
        )
        self.assertEqual(src.fixes, [])
        src = fail2ban.log_source(_docker(), _f2b())
        self.assertEqual((src.kind, src.fixes), ("journal", ["log_driver"]))
        self.assertEqual(
            fail2ban.log_source(_docker(), _f2b(), fix=False).kind, "none"
        )

    def test_docker_conf_method_logfile_is_inside_the_container(self):
        src = fail2ban.log_source(
            _docker(config_method="conf", logfile="/var/log/odoo/odoo.log"),
            _f2b(),
        )
        self.assertEqual(src.kind, "none")
        self.assertIn("inside the container", src.warnings[-1].key)

    def test_rootless_docker_behind_nginx(self):
        src = fail2ban.log_source(
            _docker(rootless=True, log_driver="journald"), _f2b()
        )
        self.assertEqual(src.kind, "journal")
        self.assertTrue(src.user_journal)
        self.assertIn("user's journal", src.warnings[0].key)

    def test_docker_direct_is_skipped(self):
        rootful = fail2ban.log_source(
            _docker(behind_nginx=False, public_bind=True), _f2b()
        )
        self.assertEqual(rootful.kind, "none")
        self.assertIn("publishes Odoo directly", rootful.warnings[0].key)
        rootless = fail2ban.log_source(
            _docker(behind_nginx=False, rootless=True), _f2b()
        )
        self.assertIn("rootless", rootless.warnings[0].key)

    def test_git_direct(self):
        src = fail2ban.log_source(_target(proxy_mode=True), _f2b())
        self.assertEqual(src.kind, "none")
        self.assertIn("forge", src.warnings[0].key)
        self.assertEqual(
            fail2ban.log_source(_target(proxy_mode=False), _f2b()).kind,
            "journal",
        )

    def test_behind_nginx_needs_closed_ports(self):
        target = _target(behind_nginx=True, proxy_mode=True)
        src = fail2ban.log_source(target, _f2b())
        self.assertEqual(src.kind, "none")
        self.assertIn("reachable without nginx", src.warnings[0].key)
        target.ports_closed = True
        self.assertEqual(fail2ban.log_source(target, _f2b()).kind, "journal")
        loopback = _target(behind_nginx=True, proxy_mode=True)
        loopback.public_bind = False
        self.assertEqual(fail2ban.log_source(loopback, _f2b()).kind, "journal")

    def test_behind_cdn(self):
        src = fail2ban.log_source(_docker(), _f2b(), behind_cdn=True)
        self.assertEqual(src.kind, "none")
        self.assertIn("CDN", src.warnings[0].key)

    def test_syslog(self):
        src = fail2ban.log_source(_target(syslog=True), _f2b())
        self.assertEqual(src.kind, "journal")
        src = fail2ban.log_source(
            _target(syslog=True, run_mode="foreground", unit=None), _f2b()
        )
        self.assertEqual(src.kind, "none")
        self.assertIn("syslog", src.warnings[0].key)

    def test_log_level_fix(self):
        src = fail2ban.log_source(_target(log_level="warn"), _f2b())
        self.assertEqual((src.kind, src.fixes), ("journal", ["log_handler"]))
        src = fail2ban.log_source(_target(log_level="warn"), _f2b(), fix=False)
        self.assertEqual(src.kind, "none")
        self.assertIn("hides failed logins", src.warnings[0].key)

    def test_journal_requirements(self):
        src = fail2ban.log_source(_target(), _f2b(systemd_module=False))
        self.assertEqual(src.kind, "none")
        self.assertEqual(src.warnings[0].params["reason"], "python3-systemd")
        src = fail2ban.log_source(_target(), _f2b(journal=False))
        self.assertEqual(src.warnings[0].params["reason"], "journalctl")
        # Module inconnu (fail2ban pas encore installé) : le plan l'installe.
        src = fail2ban.log_source(_target(), _f2b(systemd_module=None))
        self.assertEqual(src.kind, "journal")
        # Module absent mais installé par le même plan : comme sshd.
        src = fail2ban.log_source(
            _target(), _f2b(systemd_module=False), install=True
        )
        self.assertEqual(src.kind, "journal")
        cfg = fail2ban.Fail2banConfig()
        src = fail2ban.odoo_source(cfg, _target(), _f2b(systemd_module=False))
        self.assertEqual(src.kind, "journal")
        cfg.install = False
        src = fail2ban.odoo_source(cfg, _target(), _f2b(systemd_module=False))
        self.assertEqual(src.kind, "none")

    def test_proxy_mode_off_behind_nginx(self):
        target = _docker(proxy_mode=False, log_driver="journald")
        src = fail2ban.log_source(target, _f2b())
        self.assertEqual((src.kind, src.fixes), ("journal", ["proxy_mode"]))
        self.assertIn("turns it on", src.warnings[0].key)
        src = fail2ban.log_source(target, _f2b(), fix=False)
        self.assertEqual(src.kind, "none")
        self.assertIn("address of nginx", src.warnings[0].key)
        src = fail2ban.log_source(target, _f2b(), fix_proxy=False)
        self.assertEqual(src.kind, "none")

    def test_skipped_jail_carries_no_fix(self):
        target = _target(behind_nginx=True, proxy_mode=False, log_level="warn")
        src = fail2ban.log_source(target, _f2b())
        self.assertEqual((src.kind, src.fixes), ("none", []))
        self.assertEqual(len(src.warnings), 1)


class TestTargets(unittest.TestCase):
    def test_from_record_without_new_fields(self):
        record = types.SimpleNamespace(
            path=WS,
            mode="docker",
            service=None,
            compose_project="erplibre_demo",
            config_method="compose",
            compose_settings={"log_driver": "journald"},
            ports={"http": 8069, "longpolling": 8072, "xmlrpcs": None},
            nginx=[{"file": "x"}],
            proxy_mode=True,
            bind="127.0.0.1",
            run_mode=None,
        )
        facts = common.HostFacts(container_runtime="podman", rootless=True)
        target = OdooTarget.from_record(record, facts)
        self.assertEqual(target.run_mode, "compose")
        self.assertEqual(target.ports, [8069, 8072])
        self.assertFalse(target.public_bind)
        self.assertTrue(target.behind_nginx)
        self.assertEqual(target.log_driver, "journald")
        self.assertEqual(target.log_handler, [])
        self.assertIsNone(target.logfile)
        self.assertEqual((target.runtime, target.rootless), ("podman", True))

    def test_from_record_git_service(self):
        record = types.SimpleNamespace(
            path=WS,
            mode="git",
            service={"unit": "erplibre_demo.service", "scope": "user"},
            ports={"http": 8069},
            nginx=[],
            bind=None,
            run_mode="systemd",
            logfile="/srv/odoo.log",
            log_handler=None,
        )
        target = OdooTarget.from_record(record, None, taken=["erplibre_d"])
        self.assertEqual(target.name, "erplibre-2")
        self.assertEqual(target.unit_scope, "user")
        self.assertTrue(target.public_bind)
        self.assertIsNone(target.runtime)

    def test_from_config(self):
        cfg = types.SimpleNamespace(
            workspace=WS,
            mode="git",
            run_mode="foreground",
            service_name="erplibre_erplibre_demo",
            compose_project=None,
            config_method="compose",
            logfile="/var/log/erplibre/erplibre_demo/odoo.log",
            log_handler=None,
            nginx=True,
            proxy_mode=True,
            ports=common.Ports(http=8069, longpolling=8072, xmlrpcs=None),
            bind=None,
        )
        target = OdooTarget.from_config(cfg, common.HostFacts())
        self.assertEqual(target.ports, [8069, 8072])
        self.assertEqual(target.unit, "erplibre_erplibre_demo")
        self.assertTrue(target.behind_nginx)
        self.assertIsNone(target.log_level)


class _Fw(types.SimpleNamespace):
    """Faits de pare-feu simulés : `active` donne is_active par outil."""


def _fw(active=None, nft=False, iptables=False):
    return _Fw(active=dict(active or {}), nft=nft, iptables=iptables)


class TestBanaction(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(
            fail2ban.firewall,
            "is_active",
            side_effect=lambda fw, backend: fw.active.get(backend),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def choose(self, fw, planned=None, cfg=None, **f2b):
        return fail2ban.choose_banaction(
            cfg or Fail2banConfig(), _f2b(**f2b), fw, planned
        )

    def test_ufw_installed_but_inactive_falls_to_nftables(self):
        pair, extra, notes = self.choose(_fw({"ufw": False}, nft=True))
        self.assertEqual(pair, fail2ban.BANACTIONS["nftables"])
        self.assertEqual((extra, notes), ([], []))

    def test_active_ufw(self):
        pair, _extra, _notes = self.choose(_fw({"ufw": True}, nft=True))
        self.assertEqual(pair, ("ufw", "ufw"))
        pair, _extra, _notes = self.choose(
            _fw({"ufw": True}), version="1.0.1"
        )
        self.assertEqual(pair, ("ufw", "ufw"))

    def test_ufw_action_of_fail2ban_before_1_0_1_is_not_used(self):
        # Son « ufw insert 1 » refuse une adresse IPv6 sous une règle
        # IPv4 de tête : iptables-*, qui bannit les deux familles.
        for version in ("0.11.2", "0.10.6", "1.0"):
            pair, extra, notes = self.choose(
                _fw({"ufw": True}, nft=True, iptables=True), version=version
            )
            self.assertEqual(pair, fail2ban.BANACTIONS["iptables"], version)
            self.assertEqual((extra, notes), ([], []))
        pair, extra, _notes = self.choose(
            _fw(), "ufw", installed=False, version=None
        )
        self.assertEqual(pair, fail2ban.BANACTIONS["iptables"])
        self.assertEqual(extra, ["iptables"])

    def test_old_fail2ban_on_ufw_without_iptables_action(self):
        actions = ["nftables-allports", "nftables-multiport", "ufw"]
        pair, _e, notes = self.choose(
            _fw({"ufw": True}, nft=True), version="0.11.2", actions=actions
        )
        self.assertEqual(pair, fail2ban.BANACTIONS["nftables"])
        self.assertEqual(notes, [])

    def test_planned_firewalld_uses_ipset(self):
        # Jamais les règles riches : la policy erplibre les devance.
        actions = ["firewallcmd-ipset", "firewallcmd-rich-rules"]
        pair, extra, _n = self.choose(_fw(), "firewalld", actions=actions)
        self.assertEqual(
            pair,
            (
                "firewallcmd-ipset[actiontype=<multiport>]",
                "firewallcmd-ipset[actiontype=<allports>]",
            ),
        )
        self.assertEqual(extra, [])
        _pair, extra, _n = self.choose(
            _fw(), "firewalld", actions=actions, ipset=False
        )
        self.assertEqual(extra, ["ipset"])

    def test_nothing_installs_nftables(self):
        pair, extra, _notes = self.choose(_fw())
        self.assertEqual(pair, fail2ban.BANACTIONS["nftables"])
        self.assertEqual(extra, ["nftables"])
        _pair, extra, _notes = self.choose(_fw(), "nftables")
        self.assertEqual(extra, [])

    def test_iptables_when_no_nft(self):
        pair, extra, _notes = self.choose(_fw(iptables=True))
        self.assertEqual(pair, fail2ban.BANACTIONS["iptables"])
        self.assertEqual(extra, [])

    def test_missing_action_moves_to_the_next_tool(self):
        actions = ["nftables-allports", "nftables-multiport"]
        pair, _e, notes = self.choose(
            _fw({"ufw": True}, nft=True), actions=actions
        )
        self.assertEqual(pair, fail2ban.BANACTIONS["nftables"])
        self.assertEqual(notes, [])

    def test_override(self):
        cfg = Fail2banConfig(banaction="route")
        pair, extra, notes = self.choose(
            _fw({"ufw": True}), cfg=cfg, actions=["ufw"]
        )
        self.assertEqual((pair, extra), (("route", "route"), []))
        self.assertEqual(notes[0].params, {"action": "route"})
        _pair, _extra, notes = self.choose(_fw(), cfg=cfg, actions=None)
        self.assertEqual(notes, [])


class TestIgnoreIps(unittest.TestCase):
    def test_known_first_and_controller(self):
        cfg = Fail2banConfig(ignore_ips=["198.51.100.0/24"])
        items = fail2ban.ignore_ips(cfg, "192.0.2.10")
        self.assertEqual(
            items,
            [
                "%(known/ignoreip)s",
                "127.0.0.1/8",
                "::1",
                "192.0.2.10/32",
                "198.51.100.0/24",
            ],
        )

    def test_controller_forms(self):
        cfg = Fail2banConfig()
        self.assertIn(
            "192.0.2.10/32", fail2ban.ignore_ips(cfg, "::ffff:192.0.2.10")
        )
        self.assertIn(
            "2001:db8::7/128", fail2ban.ignore_ips(cfg, "2001:db8::7")
        )
        self.assertEqual(len(fail2ban.ignore_ips(cfg, "127.0.0.1")), 3)
        self.assertEqual(len(fail2ban.ignore_ips(cfg, None)), 3)
        self.assertEqual(len(fail2ban.ignore_ips(cfg, "nom")), 3)


NFT = fail2ban.BANACTIONS["nftables"]
IGNORE = ["%(known/ignoreip)s", "127.0.0.1/8", "::1"]


def _sections(text):
    return re.findall(r"^\[([^\]]+)\]$", text or "", re.M)


class TestHostJails(unittest.TestCase):
    def render(self, cfg=None, f2b=None, pair=NFT, ports=(22,)):
        return fail2ban.render_host_jails(
            cfg or Fail2banConfig(), f2b or _f2b(), pair, list(ports), IGNORE
        )

    def test_default(self):
        text, names, notes = self.render()
        self.assertEqual(
            names, ["sshd", "nginx-botsearch", "nginx-http-auth", "recidive"]
        )
        self.assertEqual(_sections(text), names)
        self.assertEqual(notes, [])
        self.assertNotIn("[DEFAULT]", text)
        self.assertIn("journalmatch = " + fail2ban.SSHD_JOURNALMATCH, text)
        self.assertIn("banaction = nftables-allports", text)
        self.assertIn("banaction = nftables-multiport", text)
        self.assertIn("ignoreip = %(known/ignoreip)s 127.0.0.1/8 ::1", text)
        self.assertIn("bantime = 604800", text)
        self.assertIn("port = 22\n", text)
        self.assertIn("logpath = " + fail2ban.NGINX_ERROR_LOG, text)
        self.assertEqual(text.count("backend = auto"), 2)

    def test_per_banaction(self):
        text, _names, _notes = self.render(
            pair=("ufw", "ufw"), ports=(22, 2222)
        )
        self.assertNotIn("nftables", text)
        self.assertIn("banaction = ufw", text)
        self.assertIn("port = 22,2222", text)

    def test_nginx_skips_and_limit_req(self):
        _t, names, notes = self.render(f2b=_f2b(nginx_error_logs=[]))
        self.assertNotIn("nginx-botsearch", names)
        self.assertIn("No nginx error log yet", notes[0].key)
        _t, names, notes = self.render(cfg=Fail2banConfig(behind_cdn=True))
        self.assertNotIn("nginx-http-auth", names)
        self.assertIn("CDN", notes[0].key)
        _t, names, _n = self.render(
            f2b=_f2b(limit_req_vhosts=["/etc/nginx/conf.d/x.conf"])
        )
        self.assertIn("nginx-limit-req", names)

    def test_recidive_sources(self):
        text, _n, notes = self.render(
            f2b=_f2b(logtarget="/var/log/fail2ban.log")
        )
        recidive = text.split("[recidive]")[1]
        self.assertIn(
            "backend = auto\nlogpath = /var/log/fail2ban.log", recidive
        )
        self.assertEqual(notes, [])
        text, _n, notes = self.render(f2b=_f2b(logtarget=None))
        self.assertIn("logpath = " + fail2ban.FAIL2BAN_LOG, text)
        self.assertEqual(notes[0].params, {"path": fail2ban.FAIL2BAN_LOG})
        text, names, notes = self.render(
            f2b=_f2b(
                logtarget="SYSLOG", journal=False, auth_log="/var/log/secure"
            )
        )
        self.assertNotIn("recidive", names)
        self.assertIn("without a journal", notes[0].key)

    def test_sshd_sources(self):
        text, names, _n = self.render(
            f2b=_f2b(journal=False, auth_log="/var/log/auth.log")
        )
        self.assertIn("logpath = /var/log/auth.log", text)
        _t, names, notes = self.render(f2b=_f2b(journal=False))
        self.assertNotIn("sshd", names)
        self.assertIn("No SSH log source", notes[0].key)
        # Module absent sans installation permise : auth.log.
        text, _n, _notes = self.render(
            cfg=Fail2banConfig(install=False),
            f2b=_f2b(systemd_module=False, auth_log="/var/log/auth.log"),
        )
        self.assertIn("logpath = /var/log/auth.log", text)

    def test_stock_sshd_warning(self):
        _t, _names, notes = self.render(cfg=Fail2banConfig(sshd=False))
        self.assertIn("stock sshd jail", notes[0].key)
        _t, _names, notes = self.render(
            cfg=Fail2banConfig(sshd=False),
            f2b=_f2b(auth_log="/var/log/auth.log"),
        )
        self.assertEqual(notes, [])

    def test_nothing_enabled(self):
        cfg = Fail2banConfig(sshd=False, nginx=False, recidive=False)
        text, names, _notes = self.render(
            cfg=cfg, f2b=_f2b(auth_log="/var/log/auth.log")
        )
        self.assertEqual((text, names), (None, []))


class TestOdooJail(unittest.TestCase):
    def test_file_source(self):
        target = _target(run_mode="foreground", unit=None)
        src = LogSource("file", logpath="/srv/a%b/odoo.log", utc=True)
        text = fail2ban.render_odoo_jail(
            target, src, Fail2banConfig(), NFT, IGNORE
        )
        self.assertEqual(_sections(text), ["erplibre-odoo-erplibre_d"])
        self.assertIn("filter = erplibre-odoo", text)
        self.assertIn("usedns = no", text)
        self.assertIn("backend = auto", text)
        self.assertIn("logpath = /srv/a%%b/odoo.log", text)
        self.assertIn("logtimezone = UTC", text)
        self.assertIn("port = 8069,8072", text)

    def test_journal_source_behind_nginx(self):
        src = LogSource("journal", journalmatch="CONTAINER_TAG=erplibre-x")
        text = fail2ban.render_odoo_jail(
            _docker(), src, Fail2banConfig(), NFT, IGNORE
        )
        self.assertIn("backend = systemd\n", text)
        self.assertIn("journalmatch = CONTAINER_TAG=erplibre-x", text)
        self.assertIn("port = http,https", text)
        self.assertNotIn("logtimezone", text)
        src.user_journal = True
        text = fail2ban.render_odoo_jail(
            _docker(), src, Fail2banConfig(), NFT, IGNORE
        )
        self.assertIn("backend = systemd[journalflags=0]", text)


class TestServerLocal(unittest.TestCase):
    def test_render(self):
        cfg = Fail2banConfig()
        text = fail2ban.render_server_local(cfg, _f2b())
        self.assertIn("[Definition]\ndbpurgeage = 604800", text)
        self.assertIsNone(
            fail2ban.render_server_local(
                Fail2banConfig(recidive_bantime=86400), _f2b()
            )
        )
        self.assertIsNone(
            fail2ban.render_server_local(cfg, _f2b(dbpurgeage=2592000))
        )
        self.assertIsNone(
            fail2ban.render_server_local(
                Fail2banConfig(recidive=False), _f2b()
            )
        )

    def test_max_with_probed_and_own_file_kept(self):
        cfg = Fail2banConfig(recidive_bantime=1209600)
        text = fail2ban.render_server_local(cfg, _f2b(dbpurgeage=864000))
        self.assertIn("dbpurgeage = 1209600", text)
        # La valeur lue est la nôtre : le fichier reste.
        own = _f2b(
            dbpurgeage=1209600, managed_files=[fail2ban.SERVER_LOCAL_PATH]
        )
        self.assertIn(
            "dbpurgeage = 1209600", fail2ban.render_server_local(cfg, own)
        )

    def test_recidive_logpath(self):
        cfg = Fail2banConfig()
        self.assertIsNone(fail2ban.recidive_logpath(cfg, _f2b()))
        self.assertEqual(
            fail2ban.recidive_logpath(cfg, _f2b(logtarget=None)),
            fail2ban.FAIL2BAN_LOG,
        )
        self.assertIsNone(
            fail2ban.recidive_logpath(
                Fail2banConfig(recidive=False), _f2b(logtarget=None)
            )
        )


class TestBuildFiles(unittest.TestCase):
    def test_files_and_stale(self):
        old = fail2ban.JAIL_DIR + "/erplibre-odoo-ancien.conf"
        f2b = _f2b(
            managed_files=[
                fail2ban.HOST_JAIL_PATH,
                old,
                fail2ban.SERVER_LOCAL_PATH,
            ]
        )
        cfg = Fail2banConfig(recidive_bantime=86400)
        files, stale, _notes = fail2ban.build_files(
            cfg, f2b, NFT, [_target()], [22], "192.0.2.10"
        )
        self.assertEqual(
            [f.path for f in files],
            [
                fail2ban.ODOO_FILTER_PATH,
                fail2ban.HOST_JAIL_PATH,
                fail2ban.JAIL_DIR + "/erplibre-odoo-erplibre_d.conf",
            ],
        )
        self.assertEqual(files[2].jails, ["erplibre-odoo-erplibre_d"])
        self.assertIn("192.0.2.10/32", files[1].content)
        self.assertEqual(stale, [old, fail2ban.SERVER_LOCAL_PATH])
        for managed in files:
            self.assertNotIn("[DEFAULT]", managed.content)

    def test_no_odoo_jail_no_filter(self):
        cfg = Fail2banConfig()
        files, stale, notes = fail2ban.build_files(
            cfg,
            _f2b(managed_files=[fail2ban.ODOO_FILTER_PATH]),
            NFT,
            [_target(proxy_mode=True)],
            [22],
            None,
        )
        paths = [f.path for f in files]
        self.assertNotIn(fail2ban.ODOO_FILTER_PATH, paths)
        self.assertIn(fail2ban.SERVER_LOCAL_PATH, paths)
        self.assertEqual(stale, [fail2ban.ODOO_FILTER_PATH])
        self.assertIn("forge", notes[0].key)

    def test_fix_flags(self):
        target = _docker(proxy_mode=False, log_driver="journald")
        cfg = Fail2banConfig(fix_proxy_mode=False)
        files, _stale, _notes = fail2ban.build_files(
            cfg, _f2b(), NFT, [target], [22], None
        )
        self.assertNotIn(fail2ban.ODOO_FILTER_PATH, [f.path for f in files])
        cfg = Fail2banConfig(odoo=False)
        files, _stale, notes = fail2ban.build_files(
            cfg, _f2b(), NFT, [_target()], [22], None
        )
        self.assertEqual([f.path for f in files][0], fail2ban.HOST_JAIL_PATH)


class TestFacts(unittest.TestCase):
    def test_check_version(self):
        with self.assertRaises(common.ValidationError):
            fail2ban.check_version(_f2b(version="0.9.7"))
        fail2ban.check_version(_f2b(version="0.10.2"))
        fail2ban.check_version(_f2b(version=None))
        fail2ban.check_version(_f2b(installed=False, version="0.9.7"))

    def test_ignores(self):
        status = JailStatus(
            "sshd", ignoreip=["127.0.0.1/8", "::1", "192.0.2.0/24", "nom"]
        )
        f2b = _f2b(jails=[status, JailStatus("recidive")])
        self.assertTrue(fail2ban.ignores(f2b, "sshd", "192.0.2.10"))
        self.assertTrue(fail2ban.ignores(f2b, "sshd", "::ffff:192.0.2.10"))
        self.assertFalse(fail2ban.ignores(f2b, "sshd", "198.51.100.7"))
        self.assertFalse(fail2ban.ignores(f2b, "sshd", "2001:db8::7"))
        self.assertIsNone(fail2ban.ignores(f2b, "sshd", None))
        self.assertIsNone(fail2ban.ignores(f2b, "recidive", "192.0.2.10"))
        self.assertIsNone(fail2ban.ignores(f2b, "absente", "192.0.2.10"))

    def test_round_trip(self):
        f2b = _f2b(jails=[JailStatus("sshd", 1, 2, 1, 3, ["203.0.113.9"])])
        again = Fail2banFacts.from_dict(f2b.to_dict())
        self.assertEqual(again, f2b)
        self.assertEqual(again.version_tuple(), (1, 0, 2))
        self.assertIsNone(_f2b(version=None).version_tuple())


SSHD_STATUS = """Status for the jail: sshd
|- Filter
|  |- Currently failed:\t2
|  |- Total failed:\t17
|  `- Journal matches:\t_SYSTEMD_UNIT=sshd.service + _COMM=sshd
`- Actions
   |- Currently banned:\t2
   |- Total banned:\t5
   `- Banned IP list:\t203.0.113.9 2001:db8::7"""

IGNOREIP = """These IP addresses/networks are ignored:
|- 127.0.0.0/8
|- ::1
`- 192.0.2.10"""

PROBE_ROOT = "\n".join(
    [
        "priv=1",
        "installed=1",
        "version=1.0.2",
        "running=active",
        "enabled=enabled",
        "journal=1",
        "systemd_module=1",
        "logtarget_conf=/var/log/fail2ban.log",
        "auth_log=/var/log/auth.log",
        "actions_dir=1",
        "action=nftables-multiport",
        "action=nftables-allports",
        "managed=/etc/fail2ban/jail.d/erplibre.conf",
        "nginx_error_log=/var/log/nginx/error.log",
        "limit_req=/etc/nginx/conf.d/erplibre_demo.conf",
        "logtarget_live=SYSTEMD-JOURNAL",
        "dbpurgeage=86400",
        "jail_begin=sshd",
        SSHD_STATUS,
        "",
        "jail_end=sshd",
        "jail_ignore_read=sshd",
    ]
    + [
        "jail_ignoreip=sshd:" + line.split("- ", 1)[1]
        for line in IGNOREIP.splitlines()[1:]
    ]
    + [
        "jail_begin=recidive",
        "Status for the jail: recidive",
        "jail_end=recidive",
        "bruit sans signe égal",
    ]
)

PROBE_USER = "\n".join(
    [
        "priv=0",
        "installed=1",
        "version=0.11.2",
        "running=inactive",
        "enabled=disabled",
        "journal=0",
        "logtarget_conf=",
    ]
)


class TestProbe(unittest.TestCase):
    def test_parse_privileged(self):
        f2b = fail2ban.parse_probe(PROBE_ROOT)
        self.assertTrue(f2b.privileged and f2b.installed and f2b.running)
        self.assertTrue(f2b.enabled and f2b.journal and f2b.systemd_module)
        self.assertEqual(f2b.version, "1.0.2")
        self.assertEqual(f2b.logtarget, "SYSTEMD-JOURNAL")
        self.assertEqual(f2b.dbpurgeage, 86400)
        self.assertEqual(
            f2b.actions, ["nftables-allports", "nftables-multiport"]
        )
        self.assertEqual(f2b.managed_files, [fail2ban.HOST_JAIL_PATH])
        self.assertEqual(
            f2b.limit_req_vhosts, ["/etc/nginx/conf.d/erplibre_demo.conf"]
        )
        self.assertEqual([j.name for j in f2b.jails], ["sshd", "recidive"])
        sshd = f2b.jail("sshd")
        self.assertEqual((sshd.currently_failed, sshd.total_failed), (2, 17))
        self.assertEqual((sshd.currently_banned, sshd.total_banned), (2, 5))
        self.assertEqual(sshd.banned, ["203.0.113.9", "2001:db8::7"])
        self.assertEqual(sshd.ignoreip, ["127.0.0.0/8", "::1", "192.0.2.10"])
        self.assertIsNone(f2b.jail("recidive").ignoreip)
        self.assertTrue(fail2ban.ignores(f2b, "sshd", "192.0.2.10"))

    def test_parse_unprivileged(self):
        f2b = fail2ban.parse_probe(PROBE_USER)
        self.assertFalse(f2b.privileged)
        self.assertEqual((f2b.running, f2b.enabled), (False, False))
        self.assertIsNone(f2b.systemd_module)
        self.assertIsNone(f2b.logtarget)
        self.assertIsNone(f2b.actions)
        self.assertEqual(f2b.jails, [])

    def test_parse_never_raises(self):
        for text in (
            None,
            "",
            "jail_begin=sshd\n|- Currently failed:\tx",
            "version=abc\ndbpurgeage=x\njail_begin=../x",
        ):
            f2b = fail2ban.parse_probe(text)
            self.assertIsInstance(f2b, Fail2banFacts)
        self.assertIsNone(fail2ban.parse_probe("version=abc").version)

    def test_parse_status(self):
        text = "Status\n|- Number of jail:\t2\n`- Jail list:\tsshd, recidive"
        self.assertEqual(fail2ban.parse_status(text), ["sshd", "recidive"])
        self.assertEqual(fail2ban.parse_status("rien"), [])

    def test_gather(self):
        runner = mock.Mock()
        runner.capture.return_value = (0, PROBE_USER)
        f2b = fail2ban.gather(runner, privileged=True)
        self.assertEqual(f2b.version, "0.11.2")
        args, kwargs = runner.capture.call_args
        self.assertEqual(args[0], ["sh", "-s"])
        self.assertIs(kwargs["stdin"], fail2ban.PROBE_SCRIPT)
        self.assertTrue(kwargs["sudo"])

    def test_script(self):
        script = fail2ban.PROBE_SCRIPT
        self.assertNotIn("@", script.replace("$@", ""))
        for path in (
            fail2ban.ACTION_DIR,
            fail2ban.JAIL_DIR,
            fail2ban.SERVER_LOCAL_PATH,
            fail2ban.NGINX_ERROR_LOG,
        ):
            self.assertIn(path, script)
        sh = shutil.which("sh")
        if sh is None:
            self.skipTest("sh absent")
        done = subprocess.run(
            [sh, "-n"], input=script, text=True, capture_output=True
        )
        self.assertEqual(done.returncode, 0, done.stderr)


class TestCommands(unittest.TestCase):
    def test_unban(self):
        self.assertEqual(
            fail2ban.unban_argv("203.0.113.9"),
            ["fail2ban-client", "unban", "203.0.113.9"],
        )
        self.assertEqual(
            fail2ban.unban_argv("2001:db8::7", "sshd"),
            ["fail2ban-client", "set", "sshd", "unbanip", "2001:db8::7"],
        )
        for ip, jail in (
            ("203.0.113.9; true", None),
            ("nom", None),
            ("203.0.113.9", "a b"),
            ("203.0.113.9", "x" * 65),
            ("203.0.113.9", ""),
        ):
            with self.assertRaises(common.ValidationError):
                fail2ban.unban_argv(ip, jail)

    def test_test_argv(self):
        self.assertEqual(fail2ban.test_argv(), ["fail2ban-client", "-t"])

    def test_status_lines(self):
        self.assertEqual(
            _keys(fail2ban.status_lines(_f2b(installed=False))),
            ["fail2ban: not installed"],
        )
        self.assertEqual(
            _keys(fail2ban.status_lines(_f2b(running=False))),
            ["fail2ban: stopped"],
        )
        self.assertEqual(
            _keys(fail2ban.status_lines(_f2b(running=None))),
            ["fail2ban: state unknown (needs sudo)"],
        )
        lines = fail2ban.status_lines(fail2ban.parse_probe(PROBE_ROOT))
        self.assertEqual(lines[0].key, "fail2ban: running")
        self.assertEqual(lines[1].render(), "Jail sshd: 2 banned (5 in total)")
        self.assertEqual(
            lines[2].render(), "Banned in sshd: 203.0.113.9, 2001:db8::7"
        )
        self.assertEqual(
            lines[3].render(), "Jail recidive: ? banned (? in total)"
        )


def _jail_text(path, logpath=None, journal=False):
    """Une prison Odoo rendue pour `path`, journal ou fichier."""
    name = path.rstrip("/").rsplit("/", 1)[-1]
    target = _target(path=path, name=name[:10])
    if journal:
        src = LogSource("journal", journalmatch="_SYSTEMD_UNIT=x.service")
    else:
        src = LogSource("file", logpath=logpath or path + "/odoo.log")
    return fail2ban.render_odoo_jail(
        target, src, Fail2banConfig(), NFT, IGNORE
    )


class TestCarriedJails(unittest.TestCase):
    """Les prisons d'un workspace que la recherche ne voit pas : gardées
    par leur chemin ENREGISTRÉ, retirées quand leur journal a disparu."""

    DEMO = "/home/exemple/erplibre_demo"
    DEV = "/home/exemple/erplibre_dev"
    DEMO_FILE = fail2ban.JAIL_DIR + "/erplibre-odoo-erplibre_d.conf"
    DEV_FILE = fail2ban.JAIL_DIR + "/erplibre-odoo-erplibre-2.conf"

    def existing(self, demo_log=None, dev_log=None):
        return {
            self.DEMO_FILE: _jail_text(self.DEMO, demo_log),
            self.DEV_FILE: _jail_text(self.DEV, dev_log),
        }

    def f2b(self):
        return _f2b(
            managed_files=[
                fail2ban.ODOO_FILTER_PATH,
                fail2ban.HOST_JAIL_PATH,
                self.DEMO_FILE,
                self.DEV_FILE,
            ]
        )

    def build(self, targets, seen, **kw):
        kw.setdefault("existing", self.existing())
        return fail2ban.build_files(
            Fail2banConfig(**kw.pop("cfg", {})),
            self.f2b(),
            NFT,
            targets,
            [22],
            None,
            seen_paths=seen,
            **kw,
        )

    def test_header_and_parse(self):
        text = _jail_text(self.DEMO, "/srv/a%b/odoo.log")
        self.assertTrue(
            text.startswith("# erplibre-workspace: " + self.DEMO + "\n")
        )
        self.assertEqual(
            fail2ban.parse_jail_file(text),
            (self.DEMO, ["/srv/a%b/odoo.log"], "auto"),
        )
        journal = fail2ban.parse_jail_file(_jail_text(self.DEMO, journal=True))
        self.assertEqual(journal, (self.DEMO, [], "systemd"))
        self.assertEqual(fail2ban.parse_jail_file(None), (None, [], ""))
        old = "# Géré\n# Workspace : /x\n\n[j]\nlogpath = /x/o.log\n"
        self.assertEqual(
            fail2ban.parse_jail_file(old), (None, ["/x/o.log"], "")
        )

    def test_unseen_jail_and_filter_kept(self):
        # Seul « dev » est vu, et n'a pas de prison ce passage-ci.
        files, stale, notes = self.build([], {self.DEV})
        self.assertEqual(stale, [self.DEV_FILE])
        self.assertIn(fail2ban.ODOO_FILTER_PATH, [f.path for f in files])
        kept = [m for m in notes if "is kept" in m.key]
        self.assertEqual(
            [(m.params["jail"], m.params["path"]) for m in kept],
            [("erplibre-odoo-erplibre_d", self.DEMO)],
        )

    def test_colliding_names_keep_the_right_file(self):
        # « erplibre_demo » et « erplibre_dev » se coupent tous deux en
        # « erplibre_d » : la décision suit l'en-tête, pas le nom.
        files, stale, _notes = self.build([], {self.DEMO})
        self.assertEqual(stale, [self.DEMO_FILE])
        files, stale, _notes = self.build([], {self.DEMO}, forget={self.DEV})
        self.assertEqual(
            stale,
            [fail2ban.ODOO_FILTER_PATH, self.DEMO_FILE, self.DEV_FILE],
        )
        self.assertNotIn(fail2ban.ODOO_FILTER_PATH, [f.path for f in files])

    def test_forget_by_recorded_path(self):
        _files, stale, notes = self.build([], set(), forget={self.DEMO + "/"})
        self.assertEqual(stale, [self.DEMO_FILE])
        self.assertEqual(
            [m.params["path"] for m in notes if "kept" in m.key], [self.DEV]
        )

    def test_dead_logpath_dropped_with_warning(self):
        dead = "/var/log/erplibre/disparu/odoo.log"
        existing = self.existing(demo_log=dead)
        _files, stale, notes = self.build(
            [],
            set(),
            existing=existing,
            log_exists=lambda path: path != dead,
        )
        self.assertEqual(stale, [self.DEMO_FILE])
        removed = [m for m in notes if "no longer exists" in m.key]
        self.assertEqual(removed[0].params["log"], dead)
        self.assertEqual(removed[0].params["jail"], "erplibre-odoo-erplibre_d")

    def test_journald_backend_kept_without_log(self):
        existing = {self.DEMO_FILE: _jail_text(self.DEMO, journal=True)}
        _files, stale, _notes = self.build(
            [], set(), existing=existing, log_exists=lambda path: False
        )
        self.assertNotIn(self.DEMO_FILE, stale)
        self.assertIn(self.DEV_FILE, stale)

    def test_odoo_off_header_absent_or_no_seen(self):
        _files, stale, _ = self.build([], set(), cfg={"odoo": False})
        self.assertIn(self.DEMO_FILE, stale)
        self.assertIn(self.DEV_FILE, stale)
        existing = {self.DEMO_FILE: "[erplibre-odoo-erplibre_d]\n"}
        _files, stale, _ = self.build([], set(), existing=existing)
        self.assertIn(self.DEMO_FILE, stale)
        _files, stale, _ = self.build([], None)
        self.assertIn(self.DEMO_FILE, stale)

    def test_rewritten_file_is_not_kept(self):
        target = _target(path=self.DEV, name="erplibre_d")
        files, stale, notes = self.build([target], {self.DEV})
        # Sans `taken` semé par le plan, la cible vue réécrit le fichier de
        # l'autre : il n'est alors ni gardé ni annoncé comme tel.
        written = [f for f in files if f.path == self.DEMO_FILE]
        self.assertTrue(
            written[0].content.startswith("# erplibre-workspace: " + self.DEV)
        )
        kept = [m.params["path"] for m in notes if "is kept" in m.key]
        self.assertEqual(kept, [])
        self.assertEqual(stale, [self.DEV_FILE])


class TestProbeJailFiles(unittest.TestCase):
    def test_parse_jail_files_and_logs(self):
        path = fail2ban.JAIL_DIR + "/erplibre-odoo-erplibre_d.conf"
        text = _jail_text("/home/exemple/erplibre_demo", "/srv/o.log")
        lines = ["installed=1", "jfile_begin=" + path]
        lines += text.splitlines() + ["", "jfile_end=" + path]
        lines += [
            "log_ok=/srv/o.log",
            "log_missing=/srv/absent.log",
            "log_unknown=/srv/ferme/o.log",
            "jfile_begin=/etc/passwd",
            "x",
            "jfile_end=/etc/passwd",
            "enabled=enabled",
        ]
        f2b = fail2ban.parse_probe("\n".join(lines))
        self.assertEqual(f2b.jail_files, {path: text})
        self.assertEqual(
            f2b.log_exists, {"/srv/o.log": True, "/srv/absent.log": False}
        )
        # Les lignes « clé = valeur » du fichier ne passent pas pour des
        # faits de la sonde.
        self.assertTrue(f2b.enabled)
        self.assertTrue(f2b.installed)

    def test_script_reads_jail_files_without_sudo(self):
        script = fail2ban.PROBE_SCRIPT
        self.assertIn("jfile_begin", script)
        self.assertIn(fail2ban.JAIL_DIR + "/erplibre-odoo-*.conf", script)
        line = [x for x in script.splitlines() if "cat --" in x][0]
        self.assertNotIn("SUDO", line)


class TestConfig(unittest.TestCase):
    def test_defaults_and_json(self):
        cfg = Fail2banConfig().validate()
        data = cfg.to_dict()
        self.assertEqual(
            sorted(data),
            sorted(
                [
                    "install",
                    "sshd",
                    "odoo",
                    "nginx",
                    "recidive",
                    "maxretry",
                    "findtime",
                    "bantime",
                    "recidive_bantime",
                    "recidive_findtime",
                    "recidive_maxretry",
                    "ignore_ips",
                    "fix_proxy_mode",
                    "fix_log_source",
                    "behind_cdn",
                    "banaction",
                    "forget",
                ]
            ),
        )
        for key, value in fail2ban.DEFAULTS.items():
            self.assertEqual(data[key], value)
        again = Fail2banConfig.from_dict(dict(data, inconnu=1))
        self.assertEqual(again, cfg)

    def test_normalizes(self):
        cfg = Fail2banConfig(
            findtime="900",
            ignore_ips=["198.51.100.7", "198.51.100.7/32", "203.0.113.0/24"],
            banaction=" nftables-multiport ",
        ).validate()
        self.assertEqual(cfg.findtime, 900)
        self.assertEqual(cfg.ignore_ips, ["198.51.100.7/32", "203.0.113.0/24"])
        self.assertEqual(cfg.banaction, "nftables-multiport")
        self.assertIsNone(Fail2banConfig(banaction="").validate().banaction)

    def test_refuses(self):
        for values in (
            {"maxretry": 0},
            {"maxretry": True},
            {"bantime": -1},
            {"findtime": 30},
            {"recidive_bantime": 31536001},
            {"sshd": "oui"},
            {"banaction": "ufw; rm"},
            {"banaction": "a b"},
            {"ignore_ips": ["pas-une-adresse"]},
            {"ignore_ips": "198.51.100.7"},
            {"forget": ["~/erplibre_demo"]},
            {"forget": "/home/exemple/erplibre_demo"},
        ):
            with self.subTest(values=values):
                with self.assertRaises(common.ValidationError):
                    Fail2banConfig(**values).validate()


if __name__ == "__main__":
    unittest.main()
