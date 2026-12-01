#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'assistant Textual du déploiement local, logique pure et écran monté.

Ce que ces tests gardent :

- les défauts d'un nouveau workspace évitent ce qui est déjà pris : le
  répertoire, les ports écoutés et ceux d'un autre workspace ;
- la liste d'images ne propose que la version d'Odoo choisie, marque une
  autre architecture, et finit par la saisie libre ;
- les réponses deviennent une DeployConfig fidèle (questionnaire ou saisie
  libre des workers, Cloudflare seulement quand il sert, mot de passe
  maître en Secret) ;
- changer de mode montre l'onglet Docker ou l'onglet git ;
- un conflit de ports s'affiche en rouge, en nommant l'autre workspace ;
- le plan affiché ne montre jamais un secret ;
- Run exécute dans le formulaire un plan sans sudo ni étape interactive,
  et renvoie au terminal celui qui en a une ;
- la config enregistrée en JSON est 0600 et ne porte aucun secret ;
- l'onglet Sécurité ne touche ni au pare-feu ni à fail2ban tant que leur
  case est décochée, porte les réseaux saisis jusqu'à la config, refuse
  une adresse illisible, et se désactive sans état de sécurité.

Aucun réseau, aucun sudo, aucun conteneur : l'exécuteur est un faux, le
plan vient du vrai moteur, qui ne lit que des fichiers du dépôt.
"""

import asyncio
import json
import os
import stat
import sys
import tempfile
import unittest

sys.argv = ["todo.py"]

from script.deploy_local import fail2ban, firewall  # noqa: E402
from script.deploy_local import plan as dl_plan  # noqa: E402
from script.deploy_local.common import (  # noqa: E402
    HostFacts,
    Ports,
    Secret,
    ValidationError,
)
from script.deploy_local.dockerhub import Tag  # noqa: E402
from script.deploy_local.runner import StepResult  # noqa: E402
from script.deploy_local.workspace import (  # noqa: E402
    HostSecurity,
    WorkspaceRecord,
    collect_ports,
)
from script.todo import deploy_local_form as form  # noqa: E402

try:
    import textual  # noqa: F401

    TEXTUAL = True
except Exception:  # pragma: no cover - dépend de l'environnement
    TEXTUAL = False

DEFAULT_IMAGE = "docker.io/technolibre/erplibre:1.8.0_odoo_18.0_0123abc"
PASSWORD = "motdepasse-invente-4242"
TOKEN = "jeton-invente-0123456789"
OTHER = "/home/exemple/erplibre_demo"


def make_facts(**kw):
    values = dict(
        target="local",
        user="exemple",
        group="exemple",
        home="/home/exemple",
        cpu_count=4,
        ram_mb=8192,
        arch="amd64",
        listening=[22, 8069],
        container_runtime="docker",
        container_cmd=["docker"],
        compose_cmd=["docker", "compose"],
        docker_without_sudo=True,
        rootless=False,
        postgresql_unit=True,
    )
    values.update(kw)
    return HostFacts(**values)


def make_tags():
    return [
        (Tag("1.8.0_odoo_18.0_abc1234", "2026-01-02T00:00:00Z", 2**30), True),
        (Tag("1.7.0_odoo_17.0_abc1234", "2025-06-01T00:00:00Z"), True),
        (Tag("1.8.0_odoo_18.0_def5678-arm64", "2026-01-01T00:00:00Z"), False),
    ]


class FakeRunner:
    """Un exécuteur qui note ce qu'on lui demande et annonce chaque étape
    comme réussie, sans rien lancer."""

    def __init__(self, sudo=False):
        self.sudo = sudo
        self.applied = []

    def sudo_ready(self):
        return self.sudo

    def apply(self, plan, *, secrets=None, on_event=None):
        self.applied.append((plan, dict(secrets or {})))
        results = []
        for step in plan.steps:
            on_event({"type": "start", "step": step.id, "display": "…"})
            on_event({"type": "output", "step": step.id, "line": "ok"})
            on_event(
                {
                    "type": "end",
                    "step": step.id,
                    "rc": 0,
                    "seconds": 0.0,
                    "skipped": False,
                }
            )
            results.append(StepResult(step.id, 0, "ok", 0.0))
        return results


def make_security(privileged=True, ssh_client="192.0.2.10", **fw_kw):
    """Un état de sécurité inventé : ufw actif, sshd sur 22, fail2ban
    installé et lisant le journal. `ssh_client` None : console locale."""
    values = dict(
        privileged=privileged,
        ufw=True,
        ufw_version="0.36.2",
        ufw_enabled=True,
        ufw_active=True,
        ssh_client=ssh_client,
        sshd_ports=[22],
        systemd_run=True,
    )
    values.update(fw_kw)
    return HostSecurity(
        firewall=firewall.FirewallFacts(**values),
        fail2ban=fail2ban.Fail2banFacts(
            privileged=privileged,
            installed=True,
            version="1.0.2",
            running=True,
            journal=True,
            systemd_module=True,
        ),
        backend="ufw",
        active=True,
    )


def make_ctx(
    facts=None,
    runner=None,
    record=None,
    config_path=None,
    odoo_version=None,
    security=None,
):
    facts = facts or make_facts()
    records = [
        WorkspaceRecord(
            path=OTHER,
            mode="docker",
            ports={"http": 8079, "longpolling": 8082, "xmlrpcs": None},
        )
    ]
    if record is not None:
        records.append(record)

    def build_plan(cfg, token=None):
        others = collect_ports(
            records, exclude=cfg.normalized(facts).workspace
        )
        return dl_plan.plan_deploy(
            cfg,
            facts,
            others=others,
            token=token,
            security=security,
            records=records,
        )

    return {
        "target": "local",
        "facts": facts,
        "records": records,
        "tags": make_tags(),
        "tags_error": None,
        "default_image": DEFAULT_IMAGE,
        "public_ipv4": "203.0.113.10",
        "checkout_root": dl_plan.ENGINE_ROOT,
        "kdbx_available": False,
        "record": record,
        "build_plan": build_plan,
        "runner": runner or FakeRunner(),
        "resolve_secrets": lambda cfg: {},
        "config_path": config_path,
        "odoo_version": odoo_version,
        "security": security,
    }


# --------------------------------------------------------------------------- #
# Logique pure
# --------------------------------------------------------------------------- #
class TestDefaults(unittest.TestCase):
    def test_workspace_skips_a_discovered_one(self):
        records = [WorkspaceRecord(path="/home/exemple/erplibre_1")]
        self.assertEqual(
            "~/erplibre_2", form.default_workspace("/home/exemple", records)
        )
        self.assertEqual("~/erplibre_1", form.default_workspace("", []))

    def test_ports_avoid_listening_and_declared_ones(self):
        facts = make_facts(listening=[8069])
        ports = form.free_ports(facts, {8079: OTHER})
        self.assertEqual((8089, 8092), (ports.http, ports.longpolling))
        self.assertIsNone(ports.xmlrpcs)

    def test_initial_values_of_a_new_workspace(self):
        v = form.initial_values(make_ctx())
        self.assertEqual("~/erplibre_1", v["workspace"])
        self.assertEqual(("8089", "8092"), (v["http"], v["longpolling"]))
        self.assertEqual(DEFAULT_IMAGE, v["image_choice"])
        self.assertEqual(("4", "8192"), (v["q_cpu"], v["q_ram"]))
        self.assertEqual("1", v["q_others"])
        self.assertFalse(v["list_db"])
        self.assertEqual("203.0.113.10", v["dns_ipv4"])

    def test_initial_values_of_a_prefilled_workspace(self):
        record = WorkspaceRecord(
            path="/home/exemple/erplibre_3",
            mode="git",
            odoo_version="17.0",
            ports={"http": 8169, "longpolling": 8172, "xmlrpcs": None},
            workers=3,
            queue_job={"enabled": True, "channels": "root:2"},
        )
        v = form.initial_values(make_ctx(record=record))
        self.assertEqual("/home/exemple/erplibre_3", v["workspace"])
        self.assertEqual(("git", "17.0"), (v["mode"], v["odoo_version"]))
        self.assertEqual(("8169", "8172"), (v["http"], v["longpolling"]))
        self.assertTrue(v["free_tuning"])
        self.assertEqual("3", v["free_workers"])
        self.assertEqual("root:2", v["qj_channels"])

    def test_versions_come_from_the_repository(self):
        versions = form.odoo_versions()
        self.assertEqual("18.0", versions[0])
        self.assertIn("12.0", versions)


class TestImages(unittest.TestCase):
    def test_choices_follow_the_odoo_version(self):
        choices = form.image_choices(make_tags(), "18.0", DEFAULT_IMAGE)
        values = [v for _label, v in choices]
        self.assertEqual(DEFAULT_IMAGE, values[0])
        self.assertEqual(form.FREE, values[-1])
        self.assertIn(
            "docker.io/technolibre/erplibre:1.8.0_odoo_18.0_abc1234", values
        )
        self.assertNotIn(
            "docker.io/technolibre/erplibre:1.7.0_odoo_17.0_abc1234", values
        )
        labels = dict((v, label) for label, v in choices)
        arm = "docker.io/technolibre/erplibre:1.8.0_odoo_18.0_def5678-arm64"
        self.assertIn(form.tr("other arch"), labels[arm])
        self.assertIn("1.0 GiB", labels[values[1]])

    def test_offline_keeps_default_and_free_input(self):
        choices = form.image_choices([], "18.0", DEFAULT_IMAGE)
        self.assertEqual(
            [DEFAULT_IMAGE, form.FREE], [v for _label, v in choices]
        )

    def test_default_image_only_for_its_odoo_version(self):
        values = [v for _l, v in form.image_choices([], "16.0", DEFAULT_IMAGE)]
        self.assertEqual([form.FREE], values)
        v = form.initial_values(make_ctx(odoo_version="16.0"))
        self.assertEqual(form.FREE, v["image_choice"])


class TestReconfigure(unittest.TestCase):
    """« Reconfigurer dans l'assistant » garde ce que l'écran ne montre
    pas, et jamais une autre image que celle du workspace."""

    def record(self):
        return WorkspaceRecord(
            path="/home/exemple/erplibre_3",
            mode="docker",
            odoo_version="18.0",
            image="docker.io/technolibre/erplibre:1.7.0_odoo_18.0_fedcba9",
            config_method="compose",
            compose_project="erplibre_3",
            compose_managed=True,
            ports={"http": 8169, "longpolling": 8172, "xmlrpcs": None},
            bind="127.0.0.1",
            compose_settings={
                "db_image": "docker.io/postgis/postgis:16-3.4",
                "pip_extra_odoo": "paquet-invente",
                "init_cmd": "echo prêt",
                "mount_addons": False,
            },
        )

    def test_structural_settings_are_kept(self):
        record = self.record()
        ctx = make_ctx(record=record)
        v = form.initial_values(ctx)
        cfg = form.config_from_form(v, ctx)
        self.assertEqual(cfg.db_image, "docker.io/postgis/postgis:16-3.4")
        self.assertEqual(cfg.pip_extra_odoo, "paquet-invente")
        self.assertEqual(cfg.init_cmd, "echo prêt")
        self.assertFalse(cfg.mount_addons)
        self.assertEqual(cfg.bind, "127.0.0.1")
        self.assertEqual(cfg.compose_project, "erplibre_3")

    @unittest.skipUnless(TEXTUAL, "textual absent")
    def test_image_missing_from_the_list_goes_to_free_input(self):
        record = self.record()
        ctx = make_ctx(record=record)
        ctx["tags"] = []
        seen = {}

        async def scenario():
            from textual.widgets import Input, Select

            app = form.run_deploy_local_form(ctx, run_app=False)
            async with app.run_test(size=(160, 50)) as pilot:
                await pilot.pause()
                seen["choice"] = app.query_one("#f_image", Select).value
                seen["free"] = app.query_one("#f_image_free", Input).value
                seen["cfg"] = form.config_from_form(app.values(), ctx)

        asyncio.run(scenario())
        self.assertEqual(form.FREE, seen["choice"])
        self.assertEqual(record.image, seen["free"])
        self.assertEqual(record.image, seen["cfg"].image)


class TestConfig(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx()
        self.v = form.initial_values(self.ctx)

    def test_docker_defaults(self):
        cfg = form.config_from_form(self.v, self.ctx)
        self.assertEqual("docker", cfg.mode)
        self.assertEqual(DEFAULT_IMAGE, cfg.image)
        self.assertEqual(Ports(8089, 8092, None), cfg.ports)
        self.assertEqual(2, cfg.tuning.workers)
        self.assertTrue(cfg.tuning.queue_job_enabled)
        self.assertFalse(cfg.nginx)
        self.assertIsNone(cfg.cloudflare)

    def test_free_image_and_local_build(self):
        self.v.update(image_choice=form.FREE, image_free="exemple/odoo:1")
        self.assertEqual(
            "exemple/odoo:1", form.config_from_form(self.v, self.ctx).image
        )
        self.v["build_local"] = True
        self.assertIsNone(form.config_from_form(self.v, self.ctx).image)

    def test_free_tuning_is_validated(self):
        self.v.update(
            free_tuning=True,
            free_workers="6",
            free_limit_memory_soft="2G",
            free_limit_memory_hard="3G",
            qj_channels="root:3",
        )
        tun = form.config_from_form(self.v, self.ctx).tuning
        self.assertEqual(6, tun.workers)
        self.assertEqual(2 * 1024**3, tun.limit_memory_soft)
        self.assertEqual("root:3", tun.queue_job.channels)
        self.v["free_limit_memory_soft"] = "4G"
        with self.assertRaises(ValidationError):
            form.config_from_form(self.v, self.ctx)

    def test_bad_port_is_refused(self):
        self.v["http"] = "huit"
        with self.assertRaises(ValidationError):
            form.config_from_form(self.v, self.ctx)

    def test_without_nginx_no_certificate_nor_dns(self):
        self.v.update(ssl_mode="certbot_dns", dns_record=True)
        cfg = form.config_from_form(self.v, self.ctx)
        self.assertEqual(("none", False), (cfg.ssl_mode, cfg.dns_record))
        self.assertIsNone(cfg.cloudflare)

    def test_cloudflare_credential_when_it_serves(self):
        self.v.update(
            nginx=True,
            domains="*.example.test",
            ssl_mode="certbot_dns",
            cf_source="env",
            cf_env="JETON_CF",
        )
        cfg = form.config_from_form(self.v, self.ctx)
        self.assertEqual(["*.example.test"], cfg.domains)
        self.assertEqual("env", cfg.cloudflare.source)
        self.assertEqual("JETON_CF", cfg.cloudflare.env_var)
        self.v["ssl_mode"] = "selfsigned"
        self.assertIsNone(form.config_from_form(self.v, self.ctx).cloudflare)

    def test_master_password_is_a_secret_only_with_list_db(self):
        self.v.update(admin_passwd=PASSWORD, list_db=False)
        self.assertIsNone(form.config_from_form(self.v, self.ctx).admin_passwd)
        self.v["list_db"] = True
        secret = form.config_from_form(self.v, self.ctx).admin_passwd
        self.assertIsInstance(secret, Secret)
        self.assertEqual(PASSWORD, secret.reveal())

    def test_port_messages_name_the_other_workspace(self):
        self.v["http"] = "8079"
        messages = form.port_messages(
            self.v, self.ctx["facts"], self.ctx["records"]
        )
        self.assertEqual(OTHER, messages[0].params["path"])
        self.v["http"] = "8069"
        messages = form.port_messages(
            self.v, self.ctx["facts"], self.ctx["records"]
        )
        self.assertEqual(8069, messages[0].params["port"])

    def test_save_config_is_0600_without_secret(self):
        self.v.update(
            config_method="conf", list_db=True, admin_passwd=PASSWORD
        )
        cfg = form.config_from_form(self.v, self.ctx)
        with tempfile.TemporaryDirectory() as tmp:
            path = form.save_config(cfg, os.path.join(tmp, "a", "c.json"))
            mode = stat.S_IMODE(os.stat(path).st_mode)
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
        self.assertEqual(0o600, mode)
        self.assertNotIn(PASSWORD, text)
        self.assertEqual(
            {"secret": "admin_passwd"}, json.loads(text)["admin_passwd"]
        )


class TestSecurity(unittest.TestCase):
    """L'onglet Sécurité, sans écran : réponses → FirewallConfig et
    Fail2banConfig, défauts, avertissements calculés."""

    def ctx(self, **kw):
        kw.setdefault("facts", make_facts(os_id="debian"))
        kw.setdefault("security", make_security())
        return make_ctx(**kw)

    @staticmethod
    def security_ids(plan):
        return [s.id for s in plan.steps if s.id.startswith(("fw-", "f2b-"))]

    def test_both_off_leave_the_host_alone(self):
        ctx = self.ctx()
        v = form.initial_values(ctx)
        self.assertEqual((False, False), (v["fw"], v["f2b"]))
        cfg = form.config_from_form(v, ctx)
        self.assertIsNone(cfg.firewall)
        self.assertIsNone(cfg.fail2ban)
        self.assertEqual([], self.security_ids(ctx["build_plan"](cfg)))

    def test_firewall_carries_the_typed_networks(self):
        ctx = self.ctx()
        v = form.initial_values(ctx)
        v.update(
            fw=True,
            fw_backend="nftables",
            fw_close_odoo=False,
            fw_ssh_restrict=True,
            fw_ssh_allow="203.0.113.0/24, 192.0.2.10",
        )
        cfg = form.config_from_form(v, ctx)
        self.assertIsInstance(cfg.firewall, firewall.FirewallConfig)
        self.assertEqual(
            ["192.0.2.10/32", "203.0.113.0/24"], cfg.firewall.ssh_allow
        )
        self.assertEqual("nftables", cfg.firewall.backend)
        self.assertFalse(cfg.firewall.close_odoo_ports)
        self.assertEqual(5, cfg.firewall.guard_minutes)
        self.assertIsNone(cfg.fail2ban)
        self.assertEqual(cfg.firewall.to_dict(), cfg.to_dict()["firewall"])

    def test_restriction_off_opens_ssh_to_everyone(self):
        ctx = self.ctx()
        v = form.initial_values(ctx)
        v.update(fw=True, fw_ssh_allow="pas-une-adresse")
        self.assertEqual([], form.config_from_form(v, ctx).firewall.ssh_allow)

    def test_invalid_network_is_refused(self):
        ctx = self.ctx()
        v = form.initial_values(ctx)
        v.update(fw=True, fw_ssh_restrict=True, fw_ssh_allow="pas-une-adresse")
        with self.assertRaises(ValidationError) as caught:
            form.config_from_form(v, ctx)
        self.assertEqual(
            "Invalid IP address or network: {value}", caught.exception.key
        )
        v["fw_ssh_allow"] = " , "
        with self.assertRaises(ValidationError) as caught:
            form.config_from_form(v, ctx)
        self.assertEqual(
            "Restrict SSH: type at least one address", caught.exception.key
        )

    def test_guard_delay_follows_the_target(self):
        local = self.ctx(security=make_security(ssh_client=None))
        v = form.initial_values(local)
        self.assertEqual("none", form.guard_mode_of(local))
        v.update(fw=True, fw_guard_minutes="1")
        self.assertIsNone(
            form.config_from_form(v, local).firewall.guard_minutes
        )
        remote = self.ctx(
            facts=make_facts(target="ssh:example.test", os_id="debian")
        )
        v = form.initial_values(remote)
        self.assertEqual("10", v["fw_guard_minutes"])
        v.update(fw=True, fw_guard_minutes="1")
        with self.assertRaises(ValidationError):
            form.config_from_form(v, remote)
        v["fw_guard_minutes"] = "dix"
        with self.assertRaises(ValidationError):
            form.config_from_form(v, remote)

    def test_fail2ban_settings(self):
        ctx = self.ctx()
        v = form.initial_values(ctx)
        v.update(
            f2b=True,
            f2b_nginx=False,
            f2b_maxretry="3",
            f2b_bantime="",
            f2b_ignore="198.51.100.0/24 2001:db8::7",
            f2b_behind_cdn=True,
        )
        cfg = form.config_from_form(v, ctx).fail2ban
        self.assertIsInstance(cfg, fail2ban.Fail2banConfig)
        self.assertEqual((3, 3600), (cfg.maxretry, cfg.bantime))
        self.assertFalse(cfg.nginx)
        self.assertTrue(cfg.behind_cdn)
        self.assertEqual(
            ["198.51.100.0/24", "2001:db8::7/128"], cfg.ignore_ips
        )
        for name, raw in (("findtime", "trente"), ("findtime", "30")):
            v["f2b_" + name] = raw
            with self.assertRaises(ValidationError) as caught:
                form.config_from_form(v, ctx)
            self.assertEqual(
                "Invalid fail2ban setting {name}: {value}",
                caught.exception.key,
            )

    def test_initial_values(self):
        v = form.initial_values(self.ctx())
        self.assertEqual("192.0.2.10", v["fw_ssh_allow"])
        self.assertFalse(v["f2b_nginx"])
        self.assertEqual("604800", v["f2b_recidive_bantime"])
        ctx = self.ctx(facts=make_facts(nginx_version="1.24.0"))
        self.assertTrue(form.initial_values(ctx)["f2b_nginx"])
        v = form.initial_values(make_ctx())
        self.assertEqual("", v["fw_ssh_allow"])

    def test_backend_choices_name_the_detected_tool(self):
        choices = form.backend_choices(self.ctx())
        self.assertEqual(
            ["auto", "ufw", "firewalld", "nftables"], [v for _l, v in choices]
        )
        self.assertIn("ufw", choices[0][0])
        self.assertEqual(
            form.tr("Automatic detection"),
            form.backend_choices(make_ctx())[0][0],
        )

    def test_ssh_note_and_guard_text(self):
        lines = form.ssh_note_lines(self.ctx())
        self.assertEqual(form.tr("SSH port(s): {ports}", ports="22"), lines[0])
        self.assertEqual(
            form.tr("You will confirm the access from a new SSH session"),
            lines[1],
        )
        remote = self.ctx(
            facts=make_facts(target="ssh:example.test", os_id="debian")
        )
        self.assertEqual(
            form.tr(
                "A rollback is armed and a new SSH connection confirms the"
                " access"
            ),
            form.ssh_note_lines(remote)[1],
        )
        self.assertEqual([], form.ssh_note_lines(make_ctx()))

    def test_messages(self):
        ctx = self.ctx(security=make_security(privileged=None))
        v = form.initial_values(ctx)
        self.assertEqual(([], []), form.security_messages(v, ctx))
        v.update(fw=True, f2b=True)
        errors, warnings = form.security_messages(v, ctx)
        keys = [m.key for m in warnings]
        self.assertEqual([], errors)
        self.assertIn(
            "The firewall plan needs sudo: the host state is read again"
            " when the plan is built",
            keys,
        )
        self.assertIn(
            "{path}: Docker publishes Odoo directly: a ban does not block"
            " it, the Odoo jail is skipped",
            keys,
        )
        self.assertEqual(len(keys), len(set(m.render() for m in warnings)))
        v.update(fw_ssh_restrict=True, fw_ssh_allow="pas-une-adresse")
        errors, _warnings = form.security_messages(v, ctx)
        self.assertEqual(
            ["Invalid IP address or network: {value}"],
            [m.key for m in errors],
        )
        self.assertEqual(([], []), form.security_messages(v, make_ctx()))

    def test_odoo_jail_behind_nginx_closed_by_the_firewall(self):
        """Docker derrière nginx, publié sur 127.0.0.1 par le pare-feu : la
        prison Odoo garde sa source, pilote journald à poser."""
        ctx = self.ctx()
        v = form.initial_values(ctx)
        v.update(fw=True, f2b=True, nginx=True, domains="erp.example.test")
        deployed = "/home/exemple/erplibre_1"

        def skipped(warnings):
            return [
                m.key
                for m in warnings
                if "jail is skipped" in m.key
                and m.params.get("path") == deployed
            ]

        errors, warnings = form.security_messages(v, ctx)
        self.assertEqual([], errors)
        self.assertEqual([], skipped(warnings))
        v["nginx"] = False
        _errors, warnings = form.security_messages(v, ctx)
        self.assertEqual(1, len(skipped(warnings)))

    def test_plan_with_both(self):
        ctx = self.ctx()
        v = form.initial_values(ctx)
        v.update(fw=True, f2b=True)
        plan = ctx["build_plan"](form.config_from_form(v, ctx))
        ids = self.security_ids(plan)
        self.assertIn("fw-rules", ids)
        self.assertIn("f2b-test", ids)
        self.assertLess(ids.index("fw-rules"), ids.index("f2b-test"))
        # Cible locale atteinte par SSH : l'opérateur confirme lui-même.
        self.assertEqual("terminal", form.run_path(plan, FakeRunner(True)))


class TestPlanHelpers(unittest.TestCase):
    def _plan(self, **step):
        return dl_plan.Plan(
            title="t",
            target="local",
            steps=[dl_plan.Step(id="s", description="d", **step)],
        )

    def test_rows_redact_every_secret(self):
        plan = self._plan(
            argv=["echo", TOKEN], stdin=Secret(TOKEN, label="cloudflare")
        )
        rows = form.plan_rows(plan, [Secret(PASSWORD)])
        self.assertNotIn(TOKEN, repr(rows))
        rows = form.plan_rows(self._plan(argv=["echo", PASSWORD]), [])
        self.assertIn(PASSWORD, repr(rows))
        rows = form.plan_rows(
            self._plan(argv=["echo", PASSWORD]), [Secret(PASSWORD)]
        )
        self.assertNotIn(PASSWORD, repr(rows))

    def test_run_path(self):
        plain = self._plan(argv=["true"])
        sudo = self._plan(argv=["true"], needs_sudo=True)
        tty = self._plan(argv=["true"], interactive=True)
        self.assertEqual("inprocess", form.run_path(plain, FakeRunner()))
        self.assertEqual("terminal", form.run_path(sudo, FakeRunner()))
        self.assertEqual("inprocess", form.run_path(sudo, FakeRunner(True)))
        self.assertEqual("terminal", form.run_path(tty, FakeRunner(True)))

    def test_accepts_token(self):
        self.assertTrue(form.accepts_token(lambda cfg, token=None: None))
        self.assertTrue(form.accepts_token(lambda cfg, **kw: None))
        self.assertFalse(form.accepts_token(lambda cfg: None))


# --------------------------------------------------------------------------- #
# L'écran monté
# --------------------------------------------------------------------------- #
def text_of(widget):
    return str(getattr(widget, "content", "") or widget.render())


def table_text(table):
    return "\n".join(
        " ".join(str(c) for c in table.get_row_at(i))
        for i in range(table.row_count)
    )


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestScreen(unittest.TestCase):
    def _run(self, ctx, gestes):
        out = {}

        async def scenario():
            app = form.run_deploy_local_form(ctx, run_app=False)
            async with app.run_test(size=(160, 50)) as pilot:
                await pilot.pause()
                await gestes(app, pilot)
            out["app"] = app

        asyncio.run(scenario())
        return out["app"]

    @staticmethod
    def _tab_shown(app, pane):
        from textual.widgets import TabbedContent

        return app.query_one(TabbedContent).get_tab(pane).display

    @staticmethod
    async def _choose(app, pilot, wid, index):
        buttons = list(app.query("#%s RadioButton" % wid))
        buttons[index].value = True
        await pilot.pause()

    @staticmethod
    async def _plan(app, pilot):
        from textual.widgets import TabbedContent

        app.query_one(TabbedContent).active = "tab_plan"
        await pilot.pause()
        await pilot.pause()

    def test_mode_toggles_docker_and_git_tabs(self):
        seen = {}

        async def gestes(app, pilot):
            seen["start"] = (
                self._tab_shown(app, "tab_docker"),
                self._tab_shown(app, "tab_git"),
            )
            await self._choose(app, pilot, "f_mode", 1)
            seen["git"] = (
                self._tab_shown(app, "tab_docker"),
                self._tab_shown(app, "tab_git"),
            )
            seen["order"] = app._visible_tabs()

        self._run(make_ctx(), gestes)
        self.assertEqual((True, False), seen["start"])
        self.assertEqual((False, True), seen["git"])
        self.assertNotIn("tab_docker", seen["order"])

    def test_a_port_conflict_is_shown(self):
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Input, Static

            note = app.query_one("#ports_note", Static)
            seen["free"] = note.has_class("ok")
            app.query_one("#f_http", Input).value = "8079"
            await pilot.pause()
            seen["error"] = note.has_class("error")
            seen["text"] = text_of(note)

        self._run(make_ctx(), gestes)
        self.assertTrue(seen["free"])
        self.assertTrue(seen["error"])
        self.assertIn(OTHER, seen["text"])

    def test_the_plan_never_shows_the_master_password(self):
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Checkbox, DataTable, Input, Static

            await self._choose(app, pilot, "f_method", 1)
            app.query_one("#f_list_db", Checkbox).value = True
            await pilot.pause()
            app.query_one("#f_admin_passwd", Input).value = PASSWORD
            await self._plan(app, pilot)
            seen["rows"] = app.query_one(DataTable).row_count
            seen["text"] = table_text(app.query_one(DataTable)) + text_of(
                app.query_one("#plan_notes", Static)
            )
            seen["secret"] = app.cfg.admin_passwd.reveal()

        self._run(make_ctx(), gestes)
        self.assertGreater(seen["rows"], 5)
        self.assertEqual(PASSWORD, seen["secret"])
        self.assertNotIn(PASSWORD, seen["text"])

    def test_run_in_process_without_sudo(self):
        runner = FakeRunner()
        ctx = make_ctx(runner=runner)
        ctx["resolve_secrets"] = lambda cfg: {"cloudflare": None}
        seen = {}

        async def gestes(app, pilot):
            await self._plan(app, pilot)
            app.query_one("#btn_run").press()
            for _ in range(100):
                await pilot.pause(0.01)
                if getattr(app.screen, "finished", False):
                    break
            seen["finished"] = app.screen.finished
            app.screen.query_one("#prog_close").press()
            await pilot.pause()

        app = self._run(ctx, gestes)
        self.assertTrue(seen["finished"])
        self.assertEqual(1, len(runner.applied))
        self.assertEqual("done", app.return_value[0])
        self.assertEqual("docker", app.return_value[1].mode)
        self.assertEqual(len(runner.applied[0][0].steps), len(ctx["results"]))

    def test_run_goes_to_the_terminal_for_an_interactive_step(self):
        runner = FakeRunner(sudo=True)
        ctx = make_ctx(runner=runner)

        async def gestes(app, pilot):
            await self._choose(app, pilot, "f_mode", 1)
            await self._plan(app, pilot)
            self.assertTrue(app.plan.interactive())
            app.query_one("#btn_run").press()
            await pilot.pause()

        app = self._run(ctx, gestes)
        self.assertEqual("terminal", app.return_value[0])
        self.assertEqual("git", app.return_value[1].mode)
        self.assertEqual([], runner.applied)

    def test_a_secret_to_ask_goes_to_the_terminal(self):
        """`resolve_secrets` qui lève (coffre fermé, .ini derrière sudo) :
        le terminal reprend la main, seul capable de poser la question."""
        from script.deploy_local.common import ValidationError

        runner = FakeRunner()
        ctx = make_ctx(runner=runner)

        def refuse(cfg):
            raise ValidationError("A value cannot be empty")

        ctx["resolve_secrets"] = refuse

        async def gestes(app, pilot):
            await self._plan(app, pilot)
            app.query_one("#btn_run").press()
            await pilot.pause()

        app = self._run(ctx, gestes)
        self.assertEqual("terminal", app.return_value[0])
        self.assertEqual([], runner.applied)
        self.assertNotIn("secrets", ctx)

    def test_wildcard_proposes_the_dbfilter(self):
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Checkbox, Input

            app.query_one("#f_nginx", Checkbox).value = True
            await pilot.pause()
            app.query_one("#f_domains", Input).value = "*.example.test"
            await pilot.pause()
            seen["wild"] = app.query_one("#f_dbfilter", Input).value
            app.query_one("#f_domains", Input).value = "erp.example.test"
            await pilot.pause()
            seen["plain"] = app.query_one("#f_dbfilter", Input).value

        self._run(make_ctx(), gestes)
        self.assertEqual("^%d$", seen["wild"])
        self.assertEqual("", seen["plain"])

    def test_save_writes_the_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cfg.json")

            async def gestes(app, pilot):
                await self._plan(app, pilot)
                app.query_one("#btn_save").press()
                await pilot.pause()

            self._run(make_ctx(config_path=path), gestes)
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        self.assertEqual("~/erplibre_1", data["workspace"])
        self.assertEqual(8089, data["ports"]["http"])

    def test_security_tab_sits_before_the_plan(self):
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Checkbox, TabbedContent

            seen["order"] = app._visible_tabs()
            seen["pane"] = app.query_one(TabbedContent).get_pane(
                "tab_security"
            )
            seen["disabled"] = (
                app.query_one("#f_fw", Checkbox).disabled,
                app.query_one("#f_f2b", Checkbox).disabled,
            )
            seen["off"] = app.query_one("#security_off").display
            seen["boxes"] = (
                app.query_one("#fw_box").display,
                app.query_one("#f2b_box").display,
            )

        self._run(make_ctx(), gestes)
        order = seen["order"]
        self.assertIsNotNone(seen["pane"])
        self.assertEqual(
            order.index("tab_ssl") + 1, order.index("tab_security")
        )
        self.assertEqual(
            order.index("tab_security") + 1, order.index("tab_plan")
        )
        self.assertEqual((True, True), seen["disabled"])
        self.assertTrue(seen["off"])
        self.assertEqual((False, False), seen["boxes"])

    def test_invalid_network_shows_the_error(self):
        ctx = make_ctx(
            facts=make_facts(os_id="debian"), security=make_security()
        )
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Checkbox, Input, Static

            fw = app.query_one("#f_fw", Checkbox)
            seen["enabled"] = not fw.disabled
            fw.value = True
            await pilot.pause()
            seen["box"] = app.query_one("#fw_box").display
            seen["allow_hidden"] = not app._row_of("f_fw_ssh_allow").display
            app.query_one("#f_fw_ssh_restrict", Checkbox).value = True
            await pilot.pause()
            allow = app.query_one("#f_fw_ssh_allow", Input)
            seen["prefill"] = allow.value
            seen["lockout"] = app.query_one("#fw_lockout_note").display
            allow.value = "pas-une-adresse"
            await pilot.pause()
            note = app.query_one("#security_note", Static)
            seen["note"] = (note.has_class("error"), text_of(note))
            await self._plan(app, pilot)
            notes = app.query_one("#plan_notes", Static)
            seen["plan"] = (notes.has_class("error"), text_of(notes))
            seen["run"] = app.query_one("#btn_run").disabled

        self._run(ctx, gestes)
        self.assertTrue(seen["enabled"])
        self.assertTrue(seen["box"])
        self.assertTrue(seen["allow_hidden"])
        self.assertEqual("192.0.2.10", seen["prefill"])
        self.assertTrue(seen["lockout"])
        for has_error, text in (seen["note"], seen["plan"]):
            self.assertTrue(has_error)
            self.assertIn("pas-une-adresse", text)
        self.assertTrue(seen["run"])

    def test_firewall_plan_from_the_screen(self):
        ctx = make_ctx(
            facts=make_facts(os_id="debian"), security=make_security()
        )
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Checkbox, Input

            app.query_one("#f_fw", Checkbox).value = True
            await pilot.pause()
            app.query_one("#f_fw_ssh_restrict", Checkbox).value = True
            await pilot.pause()
            app.query_one("#f_fw_ssh_allow", Input).value = "192.0.2.0/28"
            await self._plan(app, pilot)
            seen["cfg"] = app.cfg
            seen["ids"] = [s.id for s in app.plan.steps]

        self._run(ctx, gestes)
        self.assertEqual(["192.0.2.0/28"], seen["cfg"].firewall.ssh_allow)
        self.assertIn("fw-rules", seen["ids"])
        self.assertFalse([i for i in seen["ids"] if i.startswith("f2b-")])

    def test_cdn_follows_the_cloudflare_proxy(self):
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Checkbox

            cdn = app.query_one("#f_f2b_behind_cdn", Checkbox)
            app.query_one("#f_dns_proxied", Checkbox).value = True
            await pilot.pause()
            seen["follow"] = cdn.value
            cdn.value = False
            await pilot.pause()
            app.query_one("#f_dns_proxied", Checkbox).value = False
            await pilot.pause()
            app.query_one("#f_dns_proxied", Checkbox).value = True
            await pilot.pause()
            seen["kept"] = cdn.value

        self._run(make_ctx(security=make_security()), gestes)
        self.assertTrue(seen["follow"])
        self.assertFalse(seen["kept"])

    def test_cancel_returns_none(self):
        async def gestes(app, pilot):
            await pilot.press("escape")
            await pilot.pause()

        self.assertIsNone(self._run(make_ctx(), gestes).return_value)


if __name__ == "__main__":
    unittest.main()
