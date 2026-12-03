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
  une adresse illisible, et se désactive sans état de sécurité ;
- d'un tour de l'assistant au suivant, seules les réponses modifiées
  reviennent, jamais le mot de passe maître, et celles qui décrivent
  l'hôte seulement sur la même cible ; une arch sans image publiée ouvre
  en mode git sur la branche qui la nomme ;
- la vue d'ensemble suit la saisie, un bloquant refuse le plan et Run,
  et elle passe en bandeau sur un terminal étroit.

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
from unittest import mock

sys.argv = ["todo.py"]

from script.deploy_local import (  # noqa: E402
    fail2ban,
    firewall,
    probe,  # noqa: E402
)
from script.deploy_local import plan as dl_plan  # noqa: E402
from script.deploy_local.common import (  # noqa: E402
    HostFacts,
    Message,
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
from script.todo.deploy_form_lib import FREE  # noqa: E402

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
class TestTargetText(unittest.TestCase):
    def test_engine_local_reads_this_machine(self):
        for target in ("local", "", None):
            self.assertEqual(form.tr("this machine"), form.target_text(target))
        self.assertEqual(
            "ssh:exemple@hote-demo", form.target_text("ssh:exemple@hote-demo")
        )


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


class TestCheckoutRoot(unittest.TestCase):
    """Le checkout d'où construire l'image : celui du moteur en local ; sur
    SSH, le champ « Checkout sur l'hôte », sans rapport avec le répertoire
    du workspace."""

    def ssh_ctx(self, checkout_root=None):
        ctx = make_ctx()
        ctx.update(target="ssh:hote-demo", checkout_root=checkout_root)
        return ctx

    def test_local_target_uses_the_engine_checkout(self):
        ctx = make_ctx()
        v = form.initial_values(ctx)
        v.update(build_local=True, checkout_root="~/autre")
        self.assertEqual("", form.initial_values(ctx)["checkout_root"])
        self.assertEqual(
            dl_plan.ENGINE_ROOT, form.config_from_form(v, ctx).checkout_root
        )

    def test_ssh_field_expands_home_and_stays_apart_from_workspace(self):
        ctx = self.ssh_ctx()
        v = form.initial_values(ctx)
        self.assertEqual("", v["checkout_root"])
        v.update(build_local=True, checkout_root="~/erplibre")
        cfg = form.config_from_form(v, ctx)
        self.assertEqual("/home/exemple/erplibre", cfg.checkout_root)
        self.assertNotEqual(cfg.workspace, cfg.checkout_root)

    def test_ssh_field_empty_is_none_and_the_plan_says_why(self):
        ctx = self.ssh_ctx()
        v = form.initial_values(ctx)
        v["build_local"] = True
        cfg = form.config_from_form(v, ctx)
        self.assertIsNone(cfg.checkout_root)
        facts = make_facts(target="ssh:hote-demo", container_runtime="docker")
        with self.assertRaises(ValidationError) as err:
            cfg.normalized(facts).validate(facts)
        self.assertIn("ERPLibre checkout", err.exception.key)

    def test_ssh_field_starts_from_a_known_checkout(self):
        ctx = self.ssh_ctx("/srv/erplibre")
        self.assertEqual(
            "/srv/erplibre", form.initial_values(ctx)["checkout_root"]
        )


class TestCloudflareIniToken(unittest.TestCase):
    """Source « .ini » : le jeton tapé fait écrire le fichier par le plan,
    ne quitte jamais la mémoire (config sauvée, réponses gardées)."""

    TOKEN = "jeton-invente-0123456789"

    def answers(self, **kw):
        ctx = make_ctx()
        v = form.initial_values(ctx)
        v.update(
            nginx=True,
            domains="erp.example.test",
            ssl_mode="certbot_dns",
            cert_email="exemple@example.test",
            cf_source="ini",
        )
        v.update(kw)
        return ctx, v

    def test_typed_token_becomes_a_secret_of_the_ini_source_only(self):
        ctx, v = self.answers(cf_token=" %s " % self.TOKEN)
        cfg = form.config_from_form(v, ctx)
        self.assertIsInstance(cfg.cloudflare_token, Secret)
        self.assertEqual(self.TOKEN, cfg.cloudflare_token.reveal())
        self.assertTrue(form.assess_values(v, ctx)["cf_token_set"])
        v["cf_source"] = "kdbx"
        self.assertIsNone(form.config_from_form(v, ctx).cloudflare_token)
        self.assertFalse(form.assess_values(v, ctx)["cf_token_set"])

    def test_plan_writes_the_ini_and_hides_the_token(self):
        ctx, v = self.answers(cf_token=self.TOKEN)
        plan = ctx["build_plan"](form.config_from_form(v, ctx))
        ids = [s.id for s in plan.all_steps()]
        self.assertIn("cf-ini-write", ids)
        self.assertNotIn("cf-ini-check", ids)
        self.assertFalse(
            any(self.TOKEN in line for line in plan.display_lines())
        )

    def test_token_is_neither_saved_nor_kept(self):
        ctx, v = self.answers(cf_token=self.TOKEN)
        cfg = form.config_from_form(v, ctx)
        with tempfile.TemporaryDirectory() as tmp:
            path = form.save_config(cfg, os.path.join(tmp, "c.json"))
            with open(path, encoding="utf-8") as handle:
                self.assertNotIn(self.TOKEN, handle.read())
        self.assertNotIn("cf_token", form.kept_values(v, ["cf_token"]))

    def test_help_shows_the_file_content(self):
        empty = form.cloudflare_ini_help("")
        typed = form.cloudflare_ini_help("x")
        self.assertIn("dns_cloudflare_api_token = <", "\n".join(empty))
        self.assertNotEqual(empty[-1], typed[-1])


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

    def test_working_clone_is_not_opened_directly(self):
        """Un clone de travail sous ~/git/erplibre* (`managed=False`),
        git sans nginx sur 8069 : le plan ne l'ouvre pas, l'aperçu ne
        l'avertit pas. Le même, géré, reste averti."""
        clone = "/home/exemple/git/erplibre"

        def direct(managed):
            record = WorkspaceRecord(
                path=clone,
                mode="git",
                ports={"http": 8069, "longpolling": 8072, "xmlrpcs": None},
                managed=managed,
            )
            ctx = self.ctx()
            ctx["records"].append(record)
            v = form.initial_values(ctx)
            v.update(fw=True, f2b=True, nginx=True, domains="erp.example.test")
            self.assertNotEqual(clone, v["workspace"])
            _errors, warnings = form.security_messages(v, ctx)
            return [
                m.params.get("port")
                for m in warnings
                if m.key.startswith("Odoo port {port} of {path} is opened")
                and m.params.get("path") == clone
            ]

        self.assertEqual([], direct(False))
        self.assertEqual([8069, 8072], direct(True))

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


    def test_checkout_field_only_for_a_local_build_over_ssh(self):
        def scenario(target):
            seen = {}

            async def gestes(app, pilot):
                from textual.widgets import Checkbox

                seen["start"] = app._row_of("f_checkout_root").display
                app.query_one("#f_build_local", Checkbox).value = True
                await pilot.pause()
                seen["build"] = app._row_of("f_checkout_root").display

            ctx = make_ctx()
            ctx["target"] = target
            self._run(ctx, gestes)
            return seen

        self.assertEqual(
            {"start": False, "build": True}, scenario("ssh:hote-demo")
        )
        self.assertEqual({"start": False, "build": False}, scenario("local"))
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
        seen = {}

        async def gestes(app, pilot):
            await self._choose(app, pilot, "f_mode", 1)
            await self._plan(app, pilot)
            self.assertTrue(app.plan.interactive())
            seen["lines"] = app.plan.display_lines()
            app.query_one("#btn_run").press()
            await pilot.pause()

        app = self._run(ctx, gestes)
        self.assertEqual("terminal", app.return_value[0])
        self.assertEqual("git", app.return_value[1].mode)
        self.assertEqual([], runner.applied)
        # Le plan montré : le terminal le reconfirme s'il en diffère.
        self.assertEqual(seen["lines"], ctx["shown"])

    def test_an_engine_error_during_the_run_is_recorded(self):
        class Refus(FakeRunner):
            def apply(self, plan, *, secrets=None, on_event=None):
                raise ValidationError(
                    "This step needs passwordless sudo on the host"
                )

        ctx = make_ctx(runner=Refus())
        ctx["resolve_secrets"] = lambda cfg: {}

        async def gestes(app, pilot):
            await self._plan(app, pilot)
            app.query_one("#btn_run").press()
            for _ in range(100):
                await pilot.pause(0.01)
                if getattr(app.screen, "finished", False):
                    break
            app.screen.query_one("#prog_close").press()
            await pilot.pause()

        app = self._run(ctx, gestes)
        self.assertEqual("done", app.return_value[0])
        self.assertEqual([], ctx["results"])
        self.assertIn("passwordless sudo", ctx["error"])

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


# --------------------------------------------------------------------------- #
# Assistant : réponses gardées, branche, liste de contrôle
# --------------------------------------------------------------------------- #
BRANCHES = ["18.0", "18.0_s390x", "dev/demo"]


def s390x_ctx(**kw):
    """Une cible s390x : Docker Hub n'a aucune image de l'arch, le dépôt
    a une branche qui la nomme."""
    ctx = make_ctx(facts=make_facts(arch="s390x"), **kw)
    ctx["tags"] = [
        (Tag("1.8.0_odoo_18.0_abc1234", "2026-01-02T00:00:00Z"), False)
    ]
    ctx["branches"] = list(BRANCHES)
    ctx["target"] = "ssh:hote-demo"
    return ctx


def fake_checklist(blocks=(), missing=(), warnings=(), section="web"):
    """Une liste de contrôle inventée : tout complet, sauf `section`."""
    sections = []
    for name in probe.SECTIONS:
        state = probe.SectionState(name)
        if name == section:
            state.blocks = [Message(k) for k in blocks]
            state.missing = [Message(k) for k in missing]
            state.warnings = [Message(k) for k in warnings]
        sections.append(state)
    return probe.Checklist(sections)


class FakeSshRunner(FakeRunner):
    """Un exécuteur qui répond aux deux questions d'une cible SSH."""

    def __init__(self, sudo=True, tty=False, alive=True):
        super().__init__(sudo=sudo)
        self.tty = tty
        self.master = alive

    def sudo_needs_terminal(self):
        return self.tty

    def alive(self):
        return self.master


class TestKeptAnswers(unittest.TestCase):
    def test_git_and_arch_branch_preselected_without_image(self):
        v = form.initial_values(s390x_ctx())
        self.assertEqual("git", v["mode"])
        self.assertEqual("18.0_s390x", v["git_branch"])
        self.assertEqual(
            ("18.0_s390x", ""), (v["git_branch_choice"], v["git_branch_free"])
        )

    def test_unknown_tags_on_s390x_still_open_on_git(self):
        """Docker Hub muet : une arch hors des images publiées part en git
        quand même."""
        for tags in ([], None):
            ctx = s390x_ctx()
            ctx["tags"] = tags
            self.assertEqual("git", form.initial_values(ctx)["mode"])

    def test_cloudflare_source_follows_the_probes(self):
        ctx = make_ctx()
        ctx["cloudflare"] = {
            "cf_source": "env",
            "cf_ini": "/etc/demo/cloudflare.ini",
            "cf_kdbx": None,
            "cf_env": "EL_DEMO_CF",
        }
        v = form.initial_values(ctx)
        self.assertEqual("env", v["cf_source"])
        self.assertEqual("/etc/demo/cloudflare.ini", v["cf_ini"])
        self.assertEqual("EL_DEMO_CF", v["cf_env"])
        self.assertEqual("cloudflare_api_token", v["cf_kdbx"])
        self.assertEqual("ini", form.initial_values(make_ctx())["cf_source"])

    def test_a_standard_arch_keeps_docker_and_no_branch(self):
        v = form.initial_values(make_ctx())
        self.assertEqual("docker", v["mode"])
        self.assertEqual("", v["git_branch"])
        self.assertEqual(
            (FREE, ""), (v["git_branch_choice"], v["git_branch_free"])
        )

    def test_edited_answers_restored_others_recomputed(self):
        """Contexte gardé d'une cible s390x, rouvert sur une cible amd64 :
        seules les réponses modifiées reviennent ; le mode git et la
        branche s390x, choisis par l'assistant, ne suivent pas."""
        ctx = make_ctx()
        ctx["branches"] = list(BRANCHES)
        ctx["kept_values"] = {"http": "8199", "domains": "erp.example.test"}
        ctx["kept_target"] = "ssh:hote-demo"
        v = form.initial_values(ctx)
        self.assertEqual(
            ("8199", "erp.example.test"), (v["http"], v["domains"])
        )
        self.assertEqual("8092", v["longpolling"])
        self.assertEqual("~/erplibre_1", v["workspace"])
        self.assertEqual("docker", v["mode"])
        self.assertEqual("", v["git_branch"])

    def test_edited_mode_and_branch_survive(self):
        ctx = make_ctx()
        ctx["branches"] = list(BRANCHES)
        ctx["kept_values"] = {"mode": "git", "git_branch": "dev/demo"}
        ctx["kept_target"] = "local"
        v = form.initial_values(ctx)
        self.assertEqual(("git", "dev/demo"), (v["mode"], v["git_branch"]))
        self.assertEqual("dev/demo", v["git_branch_choice"])

    def test_master_password_never_kept(self):
        ctx = make_ctx()
        ctx["kept_values"] = {"admin_passwd": PASSWORD, "list_db": True}
        ctx["kept_target"] = "local"
        v = form.initial_values(ctx)
        self.assertEqual("", v["admin_passwd"])
        self.assertTrue(v["list_db"])

    def test_target_bound_answers_follow_the_target(self):
        kept = {"q_cpu": "64", "dns_ipv4": "198.51.100.7", "q_users": "40"}
        ctx = make_ctx()
        ctx["kept_values"] = dict(kept)
        ctx["kept_target"] = "ssh:hote-demo"
        v = form.initial_values(ctx)
        self.assertEqual(("4", "203.0.113.10"), (v["q_cpu"], v["dns_ipv4"]))
        self.assertEqual("40", v["q_users"])
        ctx["kept_target"] = "local"
        v = form.initial_values(ctx)
        self.assertEqual(("64", "198.51.100.7"), (v["q_cpu"], v["dns_ipv4"]))

    def test_stale_select_values_are_replaced(self):
        ctx = make_ctx()
        ctx["kept_values"] = {
            "ssl_mode": "inconnu",
            "odoo_version": "99.0",
            "fw_backend": "inexistant",
            "mode": "autre",
            "image_choice": FREE,
        }
        ctx["kept_target"] = "local"
        v = form.initial_values(ctx)
        options = form.select_options(ctx, v)
        for name in ("ssl_mode", "odoo_version", "fw_backend", "mode"):
            self.assertIn(v[name], options[name], name)
        self.assertEqual("18.0", v["odoo_version"])
        self.assertEqual("docker", v["mode"])
        self.assertEqual(FREE, v["image_choice"])

    def test_branch_widgets_always_derived(self):
        ctx = make_ctx()
        ctx["branches"] = list(BRANCHES)
        ctx["kept_target"] = "local"
        ctx["kept_values"] = {
            "git_branch": "dev/demo",
            "git_branch_choice": FREE,
            "git_branch_free": "autre",
        }
        v = form.initial_values(ctx)
        self.assertEqual(
            ("dev/demo", ""), (v["git_branch_choice"], v["git_branch_free"])
        )
        ctx["kept_values"] = {"git_branch": "feature-x"}
        v = form.initial_values(ctx)
        self.assertEqual(
            (FREE, "feature-x"), (v["git_branch_choice"], v["git_branch_free"])
        )

    def test_a_record_keeps_its_branch(self):
        record = WorkspaceRecord(
            path="/home/exemple/git/erplibre_demo",
            mode="git",
            git_branch="dev/demo",
            ports={"http": 8169, "longpolling": 8172, "xmlrpcs": None},
        )
        ctx = s390x_ctx(record=record)
        v = form.initial_values(ctx)
        self.assertEqual(("git", "dev/demo"), (v["mode"], v["git_branch"]))
        record.git_branch = None
        self.assertEqual("", form.initial_values(ctx)["git_branch"])

    def test_edited_keys_and_kept_values(self):
        initial = {
            "http": "8069",
            "domains": "",
            "admin_passwd": "",
            "git_branch": "18.0",
            "git_branch_choice": "18.0",
            "git_branch_free": "",
        }
        values = dict(initial)
        values.update(
            http="8199",
            admin_passwd=PASSWORD,
            git_branch_choice=FREE,
            git_branch_free=" dev/demo ",
        )
        values["git_branch"] = form.resolve_branch(values)
        edited = form.edited_keys(values, initial, ["domains"])
        self.assertEqual(["domains", "git_branch", "http"], edited)
        kept = form.kept_values(values, edited)
        self.assertEqual(
            {"domains": "", "git_branch": "dev/demo", "http": "8199"}, kept
        )
        self.assertNotIn(PASSWORD, repr(kept))

    def test_branch_options_start_and_resolve(self):
        options = form.branch_options(BRANCHES, "18.0_s390x", "s390x")
        self.assertEqual(
            ["18.0_s390x", "18.0", "dev/demo", FREE], [v for _l, v in options]
        )
        self.assertEqual(
            form.tr(
                "{branch} (suggested for {arch})",
                branch="18.0_s390x",
                arch="s390x",
            ),
            options[0][0],
        )
        self.assertEqual(
            [FREE], [v for _l, v in form.branch_options(None, None, "amd64")]
        )
        self.assertEqual(
            ("dev/demo", ""), form.branch_start(BRANCHES, "dev/demo")
        )
        self.assertEqual((FREE, "x"), form.branch_start(BRANCHES, "x"))
        self.assertEqual((FREE, "18.0"), form.branch_start(None, "18.0"))
        self.assertEqual(
            "18.0",
            form.resolve_branch(
                {"git_branch_choice": "18.0", "git_branch_free": "x"}
            ),
        )
        self.assertEqual(
            "x",
            form.resolve_branch(
                {"git_branch_choice": FREE, "git_branch_free": " x "}
            ),
        )
        self.assertEqual("y", form.resolve_branch({"git_branch": "y"}))

    def test_suggested_branch_follows_the_odoo_version(self):
        ctx = s390x_ctx()
        ctx["branches"] = ["17.0_s390x", "18.0_s390x", "18.0"]
        self.assertEqual("17.0_s390x", form.suggested_branch(ctx, "17.0"))
        self.assertEqual("18.0_s390x", form.suggested_branch(ctx, "18.0"))
        self.assertIsNone(form.suggested_branch(make_ctx(), "18.0"))


class TestChecklistHelpers(unittest.TestCase):
    def test_assess_values_never_carry_the_password(self):
        ctx = make_ctx()
        v = form.initial_values(ctx)
        v.update(list_db=True, admin_passwd=PASSWORD)
        values = form.assess_values(v, ctx)
        self.assertEqual(set(probe.ASSESS_KEYS), set(values))
        self.assertTrue(values["admin_passwd_set"])
        self.assertNotIn(PASSWORD, repr(values))
        self.assertEqual(DEFAULT_IMAGE, values["image"])
        self.assertIsNone(values["tuning_error"])

    def test_assess_values_capture_the_tuning_error(self):
        ctx = make_ctx()
        v = form.initial_values(ctx)
        v.update(q_users="beaucoup")
        values = form.assess_values(v, ctx)
        self.assertIsInstance(values["tuning_error"], Message)

    def test_assess_values_resolve_branch_and_image(self):
        ctx = s390x_ctx()
        v = form.initial_values(ctx)
        v.update(git_branch_choice=FREE, git_branch_free="dev/demo")
        values = form.assess_values(v, ctx)
        self.assertEqual(
            ("git", "dev/demo"), (values["mode"], values["git_branch"])
        )
        self.assertIsNone(values["image"])

    def test_overview_lines_and_strip(self):
        checklist = fake_checklist(
            blocks=["Invalid domain: {domain}"],
            missing=["Domain missing", "Certbot e-mail missing"],
            warnings=["nginx is not installed on the host"],
        )
        checklist.get("branch").applicable = False
        lines = form.overview_lines(checklist, limit=3)
        web = form.t(probe.SECTION_LABELS["web"])
        index = lines.index("❌ " + web)
        self.assertTrue(lines[index + 1].startswith("   ❌ "))
        self.assertTrue(lines[index + 2].startswith("   📝 "))
        self.assertEqual("   …", lines[index + 4])
        branch = form.t(probe.SECTION_LABELS["branch"])
        self.assertIn("➖ " + branch, lines)
        full = form.overview_lines(checklist, limit=None)
        self.assertIn(
            "   🔶 " + form.tr("nginx is not installed on the host"), full
        )
        strip = form.overview_strip(checklist)
        self.assertIn("❌ " + web, strip)
        self.assertIn("➖ " + branch, strip)
        self.assertEqual(len(probe.SECTIONS), strip.count("  ") + 1)

    def test_report_rows(self):
        report = probe.ProbeReport(target="ssh:hote-demo")
        report.add("host", "host.arch", "s390x")
        report.add(
            "dns",
            "dns.public_ipv4",
            "192.0.2.10",
            probe.WARN,
            Message("Little memory on the host: {ram} MiB", {"ram": 900}),
        )
        rows = form.report_rows(report)
        self.assertEqual(2, len(rows))
        self.assertEqual(
            ("✅", form.t("Host"), "host.arch", "s390x", ""), rows[0]
        )
        self.assertEqual("🔶", rows[1][0])
        self.assertIn("900", rows[1][4])
        self.assertEqual([], form.report_rows(None))

    def test_run_path_on_ssh_targets(self):
        def plan(**step):
            return dl_plan.Plan(
                title="t",
                target="ssh:hote-demo",
                steps=[dl_plan.Step(id="s", description="d", **step)],
            )

        sudo = plan(argv=["true"], needs_sudo=True)
        tty = plan(argv=["true"], interactive=True)
        self.assertEqual("terminal", form.run_path(tty, FakeSshRunner()))
        # Mode « tty » : un ticket sudo valide n'évite pas `ssh -t`.
        self.assertEqual(
            "terminal", form.run_path(sudo, FakeSshRunner(sudo=True, tty=True))
        )
        self.assertEqual(
            "terminal",
            form.run_path(plan(argv=["true"]), FakeSshRunner(alive=False)),
        )
        self.assertEqual("inprocess", form.run_path(sudo, FakeSshRunner()))


# --------------------------------------------------------------------------- #
# L'écran monté : vue d'ensemble, sondes, branche, mise en page
# --------------------------------------------------------------------------- #
def run_app(ctx, gestes, size=(160, 50), checklist=None):
    """Monte l'assistant headless et joue `gestes`. `checklist` remplace
    `probe.assess` par une liste fixe ; None garde le vrai."""
    out = {}

    async def scenario():
        app = form.run_deploy_local_form(ctx, run_app=False)
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            await gestes(app, pilot)
        out["app"] = app

    if checklist is None:
        asyncio.run(scenario())
    else:
        with mock.patch.object(probe, "assess", lambda *a, **kw: checklist):
            asyncio.run(scenario())
    return out["app"]


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestOverviewScreen(unittest.TestCase):
    def test_reprobe_returns_the_edited_answers_only(self):
        ctx = make_ctx()
        ctx["kept_values"] = {"domains": "erp.example.test"}
        ctx["kept_target"] = "local"

        async def gestes(app, pilot):
            from textual.widgets import Checkbox, Input

            app.query_one("#f_http", Input).value = "8199"
            await pilot.pause()
            await self._choose(app, pilot, "f_method", 1)
            app.query_one("#f_list_db", Checkbox).value = True
            await pilot.pause()
            app.query_one("#f_admin_passwd", Input).value = PASSWORD
            await pilot.pause()
            app.query_one("#btn_reprobe").press()
            await pilot.pause()

        app = run_app(ctx, gestes, checklist=fake_checklist())
        kind, kept = app.return_value
        self.assertEqual("reprobe", kind)
        self.assertEqual(
            {
                "config_method": "conf",
                "domains": "erp.example.test",
                "http": "8199",
                "list_db": True,
            },
            kept,
        )

    def test_retarget_and_its_refusals(self):
        async def press(app, pilot):
            app.query_one("#btn_retarget").press()
            await pilot.pause()

        app = run_app(make_ctx(), press, checklist=fake_checklist())
        self.assertEqual(("retarget", {}), app.return_value)
        ctx = make_ctx()
        ctx["can_retarget"] = False
        seen = {}

        async def blocked(app, pilot):
            seen["disabled"] = app.query_one("#btn_retarget").disabled
            app._leave("retarget")
            await pilot.pause()

        app = run_app(ctx, blocked, checklist=fake_checklist())
        self.assertTrue(seen["disabled"])
        self.assertIsNone(app.return_value)

        async def running(app, pilot):
            app.running = True
            app.query_one("#btn_reprobe").press()
            await pilot.pause()
            app.running = False

        self.assertIsNone(
            run_app(
                make_ctx(), running, checklist=fake_checklist()
            ).return_value
        )

    def test_probes_tab_rows(self):
        ctx = make_ctx()
        report = probe.ProbeReport(target="ssh:hote-demo")
        report.add("host", "host.arch", "s390x")
        report.add("dns", "dns.public_ipv6", "[2001:db8::7]", probe.WARN)
        ctx["report"] = report
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import DataTable

            table = app.query_one("#probe_table", DataTable)
            seen["rows"] = table.row_count
            seen["text"] = table_text(table)
            seen["order"] = app._visible_tabs()

        run_app(ctx, gestes, checklist=fake_checklist())
        self.assertEqual(2, seen["rows"])
        self.assertIn("host.arch", seen["text"])
        self.assertIn("[2001:db8::7]", seen["text"])
        self.assertNotIn("tab_probes", seen["order"])

        async def empty(app, pilot):
            from textual.widgets import DataTable

            seen["empty"] = app.query_one("#probe_table", DataTable).row_count
            seen["note"] = text_of(app.query_one("#probes_note"))

        run_app(make_ctx(), empty, checklist=fake_checklist())
        self.assertEqual(0, seen["empty"])
        self.assertEqual(form.tr("No probe report"), seen["note"])

    def test_target_this_machine_never_shows_the_engine_value(self):
        """The header line and the probes note name this machine the way
        the submenu header does, never with the engine's raw "local"."""
        ctx = make_ctx()
        ctx["report"] = probe.ProbeReport(target="local")
        seen = {}

        async def gestes(app, pilot):
            seen["header"] = text_of(app.query_one("#targetline"))
            seen["note"] = text_of(app.query_one("#probes_note"))

        run_app(ctx, gestes, checklist=fake_checklist())
        machine = form.tr("this machine")
        self.assertEqual(
            form.tr("Target: {target}", target=machine), seen["header"]
        )
        self.assertEqual(
            form.tr("Probes of {target}", target=machine), seen["note"]
        )
        for texte in seen.values():
            self.assertNotRegex(texte, r"\blocal\b")

    def test_branch_select_and_free_input(self):
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Input, Select

            select = app.query_one("#f_git_branch_choice", Select)
            free = app.query_one("#f_git_branch_free", Input)
            seen["start"] = (select.value, select.display, free.display)
            select.value = FREE
            await pilot.pause()
            seen["free"] = free.display
            free.value = "dev/autre"
            await pilot.pause()
            seen["branch"] = app.values()["git_branch"]
            app.query_one("#f_version", Select).value = "17.0"
            await pilot.pause()
            seen["first"] = select._options[0][1]

        ctx = s390x_ctx()
        ctx["branches"] = ["17.0_s390x", "18.0_s390x", "18.0"]
        run_app(ctx, gestes, checklist=fake_checklist())
        self.assertEqual(("18.0_s390x", True, False), seen["start"])
        self.assertTrue(seen["free"])
        self.assertEqual("dev/autre", seen["branch"])
        self.assertEqual("17.0_s390x", seen["first"])

    def test_another_git_url_drops_the_branch_list(self):
        """La liste vaut pour l'URL sondée : une autre URL passe en saisie
        libre, la branche choisie recopiée, jamais gardée en silence."""
        from script.deploy_local.common import DEFAULT_GIT_URL

        ctx = s390x_ctx()
        report = probe.ProbeReport(target="ssh:hote-demo")
        report.add(
            "branch",
            "branch.list",
            list(BRANCHES),
            probe.OK,
            Message(
                "{count} branch(es) in {url}",
                {"count": 3, "url": probe.mask_url(DEFAULT_GIT_URL)},
            ),
        )
        ctx["report"] = report
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Input, Select

            select = app.query_one("#f_git_branch_choice", Select)
            free = app.query_one("#f_git_branch_free", Input)
            seen["start"] = (select.value, select.display)
            url = app.query_one("#f_git_url", Input)
            url.value = "https://example.test/autre/depot.git"
            await pilot.pause()
            seen["other"] = (select.value, select.display, free.display)
            seen["free"] = free.value
            seen["note"] = text_of(app.query_one("#branch_note"))
            seen["branch"] = app.values()["git_branch"]
            url.value = DEFAULT_GIT_URL
            await pilot.pause()
            seen["back"] = select.display

        run_app(ctx, gestes, checklist=fake_checklist())
        self.assertEqual(("18.0_s390x", True), seen["start"])
        self.assertEqual((FREE, False, True), seen["other"])
        self.assertEqual("18.0_s390x", seen["free"])
        self.assertEqual("18.0_s390x", seen["branch"])
        self.assertEqual(
            form.tr(
                "Branch list read for another repository: type the branch"
                " name, or re-run the probes"
            ),
            seen["note"],
        )
        self.assertTrue(seen["back"])

    def test_unknown_branch_list_shows_the_free_input(self):
        ctx = make_ctx()
        report = probe.ProbeReport(target="local")
        report.add(
            "branch",
            "branch.list",
            None,
            probe.WARN,
            Message(
                "Cannot list the branches of {url}: {reason}",
                {"url": "https://example.test/depot.git", "reason": "délai"},
            ),
        )
        ctx["report"] = report
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Input, Select

            seen["select"] = app.query_one(
                "#f_git_branch_choice", Select
            ).display
            seen["free"] = app.query_one("#f_git_branch_free", Input).display
            seen["note"] = text_of(app.query_one("#branch_note"))

        run_app(ctx, gestes, checklist=fake_checklist())
        self.assertFalse(seen["select"])
        self.assertTrue(seen["free"])
        self.assertIn("https://example.test/depot.git", seen["note"])

    def test_narrow_layout_strip_and_detail_toggle(self):
        seen = {}

        async def gestes(app, pilot):
            main = app.query_one("#main")
            seen["narrow"] = main.has_class("narrow")
            seen["strip"] = app.query_one("#overview_strip").region.height
            seen["detail_hidden"] = app.query_one("#overview").region.area
            seen["tabs_width"] = app.query_one("#tabs").region.width
            app.screen.set_focus(None)
            await pilot.press("o")
            await pilot.pause()
            seen["full"] = app.query_one("#overview_full").region.width
            seen["tabs_hidden"] = app.query_one("#tabs").region.area
            seen["detail_text"] = text_of(app.query_one("#overview_detail"))
            await pilot.press("o")
            await pilot.pause()
            seen["back"] = app.query_one("#tabs").region.width
            await pilot.resize_terminal(140, 40)
            await pilot.pause()
            seen["resized"] = main.has_class("narrow")

        run_app(
            make_ctx(),
            gestes,
            size=(80, 24),
            checklist=fake_checklist(missing=["Domain missing"]),
        )
        self.assertTrue(seen["narrow"])
        self.assertGreater(seen["strip"], 0)
        self.assertEqual(0, seen["detail_hidden"])
        self.assertEqual(80, seen["tabs_width"])
        self.assertEqual(80, seen["full"])
        self.assertEqual(0, seen["tabs_hidden"])
        self.assertIn(form.tr("Domain missing"), seen["detail_text"])
        self.assertEqual(80, seen["back"])
        self.assertFalse(seen["resized"])

    def test_wide_layout_left_pane(self):
        seen = {}

        async def gestes(app, pilot):
            seen["narrow"] = app.query_one("#main").has_class("narrow")
            pane = app.query_one("#overview_pane").region
            tabs = app.query_one("#tabs").region
            seen["pane"] = (pane.x, pane.width)
            seen["tabs_x"] = tabs.x
            seen["strip"] = app.query_one("#overview_strip").region.area
            seen["text"] = text_of(app.query_one("#overview"))

        run_app(
            make_ctx(),
            gestes,
            size=(140, 40),
            checklist=fake_checklist(missing=["Domain missing"]),
        )
        self.assertFalse(seen["narrow"])
        self.assertEqual((0, 38), seen["pane"])
        self.assertGreaterEqual(seen["tabs_x"], 38)
        self.assertEqual(0, seen["strip"])
        self.assertIn("📝 " + form.tr("Domain missing"), seen["text"])

    @staticmethod
    async def _choose(app, pilot, wid, index):
        buttons = list(app.query("#%s RadioButton" % wid))
        buttons[index].value = True
        await pilot.pause()


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestAvecAssessReel(unittest.TestCase):
    """Le vrai `probe.assess` derrière l'écran ; sauté tant qu'il n'est
    qu'une ébauche (NotImplementedError)."""

    @classmethod
    def setUpClass(cls):
        try:
            probe.assess({}, None)
        except NotImplementedError:
            raise unittest.SkipTest("probe.assess pas encore écrit")

    def test_overview_follows_the_domain_field(self):
        seen = {}
        missing = "📝 " + form.tr("Domain missing")

        async def gestes(app, pilot):
            from textual.widgets import Checkbox, Input

            app.query_one("#f_nginx", Checkbox).value = True
            await pilot.pause()
            seen["before"] = text_of(app.query_one("#overview"))
            app.query_one("#f_domains", Input).value = "erp.example.test"
            await pilot.pause()
            seen["after"] = text_of(app.query_one("#overview"))

        run_app(make_ctx(), gestes)
        self.assertIn(missing, seen["before"])
        self.assertNotIn(missing, seen["after"])

    def test_a_block_refuses_the_plan_and_run(self):
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Button, Input, Static, TabbedContent

            app.query_one("#f_workspace", Input).value = "relatif/demo"
            await pilot.pause()
            app.query_one(TabbedContent).active = "tab_plan"
            await pilot.pause()
            await pilot.pause()
            notes = app.query_one("#plan_notes", Static)
            seen["blocked"] = (
                app.checklist.blocked,
                app.plan,
                notes.has_class("error"),
                text_of(notes),
                app.query_one("#btn_run", Button).disabled,
            )
            app.run_plan()
            await pilot.pause()
            app.query_one("#f_workspace", Input).value = "~/erplibre_1"
            await pilot.pause()
            app.build_plan()
            await pilot.pause()
            seen["fixed"] = (
                app.plan is not None,
                app.query_one("#btn_run", Button).disabled,
            )

        app = run_app(make_ctx(), gestes)
        blocked, plan, error, text, disabled = seen["blocked"]
        self.assertTrue(blocked)
        self.assertIsNone(plan)
        self.assertTrue(error)
        self.assertIn("relatif/demo", text)
        self.assertTrue(disabled)
        self.assertEqual((True, False), seen["fixed"])
        self.assertIsNone(app.return_value)

    def test_s390x_target_opens_on_git_and_its_branch(self):
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Select

            seen["mode"] = app.values()["mode"]
            seen["branch"] = app.query_one(
                "#f_git_branch_choice", Select
            ).value
            seen["text"] = text_of(app.query_one("#overview"))
            seen["checklist"] = app.checklist.get("branch").state

        run_app(s390x_ctx(), gestes)
        self.assertEqual("git", seen["mode"])
        self.assertEqual("18.0_s390x", seen["branch"])
        self.assertEqual(probe.COMPLETE, seen["checklist"])


# --------------------------------------------------------------------------- #
# Installations proposées par l'assistant
# --------------------------------------------------------------------------- #
def bare_facts(os_id="debian", **kw):
    """Un hôte où nginx et certbot sont sondés absents."""
    values = dict(
        os_id=os_id,
        commands={"nginx": False, "certbot": False, "systemctl": True},
    )
    values.update(kw)
    return make_facts(**values)


def bare_security():
    """Un hôte sans aucun outil de pare-feu ni fail2ban ; apt y choisit
    ufw."""
    return HostSecurity(
        firewall=firewall.FirewallFacts(
            privileged=False,
            ssh_client="192.0.2.10",
            sshd_ports=[22],
            systemd_run=True,
        ),
        fail2ban=fail2ban.Fail2banFacts(privileged=False, installed=False),
        backend="ufw",
        active=False,
    )


def security_report(security):
    """Le rapport des sondes de l'état `security` : ses items de la
    catégorie sécurité, ceux que `probe_host` y ajoute."""
    report = probe.ProbeReport(target="local")
    for item in probe._security_items(security):
        report.add(
            item.category, item.key, item.value, item.status, item.message
        )
    return report


class TestInstallNotes(unittest.TestCase):
    def values(self, **kw):
        v = form.initial_values(make_ctx())
        v.update(nginx=True, domains="erp.example.test")
        v.update(kw)
        return v

    def test_answer_reaches_the_config_and_the_checklist(self):
        ctx = make_ctx(facts=bare_facts())
        v = self.values()
        self.assertTrue(v["install_nginx"])
        self.assertTrue(form.config_from_form(v, ctx).install_nginx)
        v["install_nginx"] = False
        self.assertFalse(form.config_from_form(v, ctx).install_nginx)
        values = form.assess_values(v, ctx)
        self.assertFalse(values["install_nginx"])
        self.assertEqual("auto", values["fw_backend"])

    def test_nginx_note(self):
        ctx = make_ctx(facts=bare_facts())
        self.assertEqual(
            form.tr(
                "The plan installs nginx with {manager} before writing the"
                " vhost",
                manager="apt",
            ),
            form.nginx_install_note(self.values(), ctx),
        )
        self.assertIn(
            form.tr(
                "nginx is not installed on the host: enable Install nginx"
                " in the Web tab"
            ),
            form.nginx_install_note(self.values(install_nginx=False), ctx),
        )
        unknown = make_ctx(facts=bare_facts("inconnu"))
        self.assertIn("nginx", form.nginx_install_note(self.values(), unknown))
        self.assertEqual(
            "", form.nginx_install_note(self.values(), make_ctx())
        )
        self.assertEqual(
            "", form.nginx_install_note(self.values(nginx=False), ctx)
        )

    def test_certbot_note(self):
        ctx = make_ctx(facts=bare_facts())
        v = self.values(ssl_mode="certbot_dns")
        self.assertEqual(
            form.tr(
                "certbot and its {plugin} plugin will be installed by the"
                " plan",
                plugin="dns-cloudflare",
            ),
            form.certbot_install_note(v, ctx),
        )
        self.assertEqual(
            "", form.certbot_install_note(self.values(ssl_mode="none"), ctx)
        )
        self.assertEqual("", form.certbot_install_note(v, make_ctx()))

    def test_security_notes_name_the_backend(self):
        ctx = make_ctx(facts=bare_facts(), security=bare_security())
        v = self.values()
        fw_note, f2b_note = form.security_install_notes(v, ctx)
        self.assertEqual(
            form.tr(
                "{backend} is not installed: tick the box to install and"
                " enable it",
                backend="ufw",
            ),
            fw_note,
        )
        self.assertEqual(
            form.tr(
                "fail2ban is not installed: tick the box to install and"
                " enable it"
            ),
            f2b_note,
        )
        v.update(fw=True, f2b=True)
        self.assertEqual(
            (
                form.tr(
                    "{backend} will be installed and enabled by the plan",
                    backend="ufw",
                ),
                form.tr("fail2ban will be installed and enabled by the plan"),
            ),
            form.security_install_notes(v, ctx),
        )
        v["fw_backend"] = "nftables"
        self.assertIn("nftables", form.security_install_notes(v, ctx)[0])
        # Outils présents et actifs : aucune note.
        v["fw_backend"] = "auto"
        ctx = make_ctx(facts=bare_facts(), security=make_security())
        self.assertEqual(("", ""), form.security_install_notes(v, ctx))
        self.assertEqual(("", ""), form.security_install_notes(v, make_ctx()))


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestInstallsOnScreen(unittest.TestCase):
    """La case « Installer nginx » n'apparaît que si nginx manque, et la
    vue d'ensemble suit les cases d'installation."""

    def test_install_nginx_checkbox_only_when_missing(self):
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Checkbox, Input

            box = app.query_one("#f_install_nginx", Checkbox)
            seen["off"] = box.display
            app.query_one("#f_nginx", Checkbox).value = True
            app.query_one("#f_domains", Input).value = "erp.example.test"
            await pilot.pause()
            seen["on"] = box.display

        run_app(make_ctx(facts=bare_facts()), gestes)
        self.assertEqual((False, True), (seen["off"], seen["on"]))
        seen.clear()
        run_app(make_ctx(facts=make_facts(commands={"nginx": True})), gestes)
        self.assertEqual((False, False), (seen["off"], seen["on"]))

    def test_toggling_install_nginx_updates_the_overview(self):
        seen = {}
        info = "✅ " + form.tr("nginx will be installed by the plan")
        warn = "🔶 " + form.tr(
            "nginx is not installed on the host: enable Install nginx in"
            " the Web tab"
        )

        async def gestes(app, pilot):
            from textual.widgets import Checkbox, Input, Static

            app.query_one("#f_nginx", Checkbox).value = True
            app.query_one("#f_domains", Input).value = "erp.example.test"
            await pilot.pause()
            seen["on"] = text_of(app.query_one("#overview"))
            seen["note"] = text_of(
                app.query_one("#nginx_install_note", Static)
            )
            app.query_one("#f_install_nginx", Checkbox).value = False
            await pilot.pause()
            seen["off"] = text_of(app.query_one("#overview"))
            seen["cfg"] = form.config_from_form(app.values(), app_ctx)

        app_ctx = make_ctx(facts=bare_facts())
        run_app(app_ctx, gestes)
        self.assertIn(info, seen["on"])
        self.assertNotIn(warn, seen["on"])
        self.assertIn("apt", seen["note"])
        self.assertIn(warn, seen["off"])
        self.assertNotIn(info, seen["off"])
        self.assertFalse(seen["cfg"].install_nginx)

    def test_security_switches_update_the_overview(self):
        seen = {}
        security = bare_security()
        ctx = make_ctx(facts=bare_facts(), security=security)
        ctx["report"] = security_report(security)
        fw_warn = "🔶 " + form.tr(
            "No active firewall on the host: enable it in the Security tab"
        )
        fw_info = "✅ " + form.tr(
            "{backend} will be installed and enabled by the plan",
            backend="ufw",
        )
        f2b_info = "✅ " + form.tr(
            "fail2ban will be installed and enabled by the plan"
        )

        async def gestes(app, pilot):
            from textual.widgets import Checkbox, Static

            seen["before"] = text_of(app.query_one("#overview_detail"))
            app.query_one("#f_fw", Checkbox).value = True
            app.query_one("#f_f2b", Checkbox).value = True
            await pilot.pause()
            seen["after"] = text_of(app.query_one("#overview_detail"))
            seen["fw_note"] = text_of(
                app.query_one("#fw_install_note", Static)
            )
            seen["f2b_note"] = text_of(
                app.query_one("#f2b_install_note", Static)
            )

        run_app(ctx, gestes)
        self.assertIn(fw_warn, seen["before"])
        self.assertNotIn(fw_warn, seen["after"])
        self.assertIn(fw_info, seen["after"])
        self.assertIn(f2b_info, seen["after"])
        self.assertEqual(fw_info[2:], seen["fw_note"])
        self.assertEqual(f2b_info[2:], seen["f2b_note"])

    def test_plan_from_the_screen_installs_nginx_first(self):
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Checkbox, Input, TabbedContent

            app.query_one("#f_nginx", Checkbox).value = True
            app.query_one("#f_domains", Input).value = "erp.example.test"
            await pilot.pause()
            app.query_one(TabbedContent).active = "tab_plan"
            await pilot.pause()
            await pilot.pause()
            seen["ids"] = [s.id for s in app.plan.steps] if app.plan else None
            seen["table"] = table_text(app.query_one("#plan_table"))

        run_app(make_ctx(facts=bare_facts()), gestes)
        self.assertEqual(
            ["nginx-install", "nginx-enable", "nginx-test-before"],
            seen["ids"][:3],
        )
        self.assertIn(
            form.tr("Install {packages}", packages="nginx"), seen["table"]
        )


# --------------------------------------------------------------------------- #
# Dépendances système de compilation (make install_os)
# --------------------------------------------------------------------------- #
def build_ctx(gcc=True, make=True, pyh=True, **kw):
    """Un contexte dont le rapport des sondes ne porte que host.build,
    lu par `probe._build_item` ; None : indéterminé."""
    flag = {True: "1", False: "0", None: "?"}
    ctx = make_ctx(**kw)
    report = probe.ProbeReport(target="local")
    item = probe._build_item(
        {"b_gcc": flag[gcc], "b_make": flag[make], "b_pyh": flag[pyh]}
    )
    report.add(item.category, item.key, item.value, item.status, item.message)
    ctx["report"] = report
    return ctx


BUILD_INFO = "{tools} will be installed by the plan (make install_os)"
BUILD_WARN = (
    "The install compiles, and needs {tools}: enable Install the system"
    " build dependencies in the Git clone tab"
)


class TestInstallOs(unittest.TestCase):
    def test_default_follows_the_probe(self):
        self.assertTrue(
            form.initial_values(build_ctx(pyh=False))["install_os"]
        )
        self.assertFalse(form.initial_values(build_ctx())["install_os"])
        self.assertTrue(
            form.initial_values(build_ctx(None, None, None))["install_os"]
        )
        self.assertTrue(form.initial_values(make_ctx())["install_os"])

    def test_bound_to_the_target(self):
        ctx = build_ctx()
        ctx["kept_values"] = {"install_os": True}
        ctx["kept_target"] = "ssh:hote-demo"
        self.assertFalse(form.initial_values(ctx)["install_os"])
        ctx["kept_target"] = "local"
        self.assertTrue(form.initial_values(ctx)["install_os"])

    def test_answer_reaches_the_config_and_the_checklist(self):
        ctx = build_ctx(pyh=False)
        v = form.initial_values(ctx)
        v.update(mode="git", install=True, install_os=True)
        self.assertTrue(form.config_from_form(v, ctx).install_os)
        self.assertTrue(form.assess_values(v, ctx)["install_os"])
        v["install"] = False
        self.assertFalse(form.config_from_form(v, ctx).install_os)
        v.update(mode="docker", install=True)
        self.assertFalse(form.config_from_form(v, ctx).install_os)

    def test_note(self):
        ctx = build_ctx(gcc=False, pyh=False)
        v = form.initial_values(ctx)
        v.update(mode="git", install=True, install_os=True)
        self.assertEqual(
            form.tr(BUILD_INFO, tools="gcc, python3_headers"),
            form.build_install_note(v, ctx),
        )
        v["install_os"] = False
        self.assertEqual(
            form.tr(BUILD_WARN, tools="gcc, python3_headers"),
            form.build_install_note(v, ctx),
        )
        v["install"] = False
        self.assertEqual("", form.build_install_note(v, ctx))
        v.update(install=True, mode="docker")
        self.assertEqual("", form.build_install_note(v, ctx))
        v["mode"] = "git"
        self.assertEqual("", form.build_install_note(v, build_ctx()))
        self.assertEqual("", form.build_install_note(v, make_ctx()))


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestInstallOsOnScreen(unittest.TestCase):
    @staticmethod
    async def git_mode(app, pilot):
        buttons = list(app.query("#f_mode RadioButton"))
        buttons[1].value = True
        await pilot.pause()

    def test_checkbox_only_in_git_mode_with_install(self):
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import Checkbox

            box = app.query_one("#f_install_os", Checkbox)
            seen["docker"] = box.display
            seen["value"] = box.value
            await self.git_mode(app, pilot)
            seen["git"] = box.display
            app.query_one("#f_install", Checkbox).value = False
            await pilot.pause()
            seen["no_install"] = box.display

        run_app(build_ctx(pyh=False), gestes)
        self.assertEqual(
            (False, True, False),
            (seen["docker"], seen["git"], seen["no_install"]),
        )
        self.assertTrue(seen["value"])
        seen.clear()
        run_app(build_ctx(), gestes)
        self.assertFalse(seen["value"])

    def test_toggling_updates_the_overview(self):
        seen = {}
        info = "✅ " + form.tr(BUILD_INFO, tools="python3_headers")
        warn = "🔶 " + form.tr(BUILD_WARN, tools="python3_headers")

        async def gestes(app, pilot):
            from textual.widgets import Checkbox

            await self.git_mode(app, pilot)
            seen["on"] = text_of(app.query_one("#overview_detail"))
            seen["note_on"] = text_of(app.query_one("#build_install_note"))
            app.query_one("#f_install_os", Checkbox).value = False
            await pilot.pause()
            seen["off"] = text_of(app.query_one("#overview_detail"))
            seen["note_off"] = text_of(app.query_one("#build_install_note"))
            seen["cfg"] = form.config_from_form(app.values(), ctx)

        ctx = build_ctx(pyh=False)
        run_app(ctx, gestes)
        self.assertIn(info, seen["on"])
        self.assertNotIn(warn, seen["on"])
        self.assertEqual(info[2:], seen["note_on"])
        self.assertIn(warn, seen["off"])
        self.assertNotIn(info, seen["off"])
        self.assertEqual(warn[2:], seen["note_off"])
        self.assertFalse(seen["cfg"].install_os)

    def test_plan_from_the_screen_runs_install_os_before_install(self):
        seen = {}

        async def gestes(app, pilot):
            from textual.widgets import TabbedContent

            await self.git_mode(app, pilot)
            app.query_one(TabbedContent).active = "tab_plan"
            await pilot.pause()
            await pilot.pause()
            seen["ids"] = [s.id for s in app.plan.steps] if app.plan else None

        run_app(build_ctx(pyh=False), gestes)
        self.assertIsNotNone(seen["ids"])
        self.assertLess(
            seen["ids"].index("install-os"), seen["ids"].index("install")
        )


if __name__ == "__main__":
    unittest.main()
