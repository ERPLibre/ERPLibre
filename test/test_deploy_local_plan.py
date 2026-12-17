#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Plans du moteur de déploiement local : modèle d'étape, sérialisation
sans secret, réponses de l'utilisateur et séquences d'étapes.

Les constructeurs sont purs : aucun test ne lance de commande. Les faits
d'hôte, chemins, domaines et jetons sont inventés (example.test, plages
d'adresses de documentation).
"""

import json
import pathlib
import unittest
from unittest import mock

from script.deploy_local import common, compose, nginx_vhost, odoo_conf, tuning
from script.deploy_local import plan as P
from script.deploy_local.certificate import CloudflareCredential
from script.deploy_local.common import Message, Ports, Secret, ValidationError

WS = "/home/exemple/erplibre_demo"
IMAGE = "docker.io/technolibre/erplibre:1.8.0_odoo_18.0_abc1234"
TOKEN = "jeton-invente-0123456789"


def make_facts(**kw):
    """HostFacts d'un hôte Docker inventé ; les champs de la sonde v2
    (container_runtime, group…) se posent comme attributs."""
    facts = common.HostFacts(
        target=kw.pop("target", "local"),
        user=kw.pop("user", "exemple"),
        home=kw.pop("home", "/home/exemple"),
        uid=1000,
        cpu_count=4,
        ram_mb=8192,
        commands=kw.pop(
            "commands",
            {
                "nginx": True,
                "certbot": True,
                "systemctl": True,
                "docker": True,
            },
        ),
        listening=kw.pop("listening", [22]),
        compose_cmd=kw.pop("compose_cmd", ["docker", "compose"]),
        docker_without_sudo=kw.pop("docker_without_sudo", True),
        nginx_layout=kw.pop("nginx_layout", "debian"),
        certbot_plugins=kw.pop("certbot_plugins", ["nginx", "dns-cloudflare"]),
    )
    defaults = {
        "group": "exemple",
        "container_runtime": "docker",
        "container_cmd": ["docker"],
        "rootless": False,
        "docker_host": None,
        "postgresql_unit": True,
        "certbot_timer": "certbot.timer",
        "selinux": None,
        "ipv6": True,
        "nginx_version": "1.24.0",
    }
    defaults.update(kw)
    for key, value in defaults.items():
        setattr(facts, key, value)
    return facts


def a_tuning(workers=4, queue_job=True):
    qj = tuning.QueueJobSettings(channels="root:2") if queue_job else None
    return tuning.validate_free(
        {"workers": workers, "max_cron_threads": 1}, "18.0", queue_job=qj
    )


def docker_cfg(**kw):
    values = {"workspace": WS, "image": IMAGE, "list_db": False}
    values.update(kw)
    return P.DeployConfig(**values)


def git_cfg(**kw):
    values = {
        "workspace": "/home/exemple/erplibre_git",
        "mode": "git",
        "list_db": False,
    }
    values.update(kw)
    return P.DeployConfig(**values)


def ids(steps):
    return [s.id for s in steps]


def record(**kw):
    """Un enregistrement de workspace minimal, aux attributs de
    workspace.WorkspaceRecord."""
    values = {
        "path": WS,
        "name": "erplibre_demo",
        "mode": "docker",
        "odoo_version": "18.0",
        "image": IMAGE,
        "config_method": "compose",
        "compose_project": "erplibre_demo",
        "compose_managed": True,
        "ports": {"http": 8069, "longpolling": 8072, "xmlrpcs": None},
        "bind": "127.0.0.1",
        "workers": None,
        "max_cron_threads": None,
        "limits": {},
        "queue_job": {"enabled": False},
        "dbfilter": None,
        "list_db": False,
        "proxy_mode": None,
        "db_name": None,
        "run_mode": "compose",
        "service": None,
        "nginx": [],
        "domains": [],
        "ssl_mode": None,
    }
    values.update(kw)
    return mock.Mock(spec=list(values), **values)


class TestStepModel(unittest.TestCase):
    def test_display_redacts_secret_env_and_stdin(self):
        step = P.Step(
            id="x",
            description="d",
            argv=["tool", "--flag"],
            env={"PLAIN": "1", "TOKEN": Secret(TOKEN)},
            stdin=Secret(TOKEN),
            needs_sudo=True,
            cwd="/srv/demo",
        )
        line = step.display()
        self.assertNotIn(TOKEN, line)
        self.assertIn("sudo", line)
        self.assertIn("PLAIN=1", line)
        self.assertIn("< (secret)", line)
        self.assertTrue(line.startswith("$ cd /srv/demo && sudo env"))

    def test_write_describe_never_counts_a_secret(self):
        fw = P.FileWrite("/etc/demo.ini", Secret(TOKEN), 0o600, "root:root")
        self.assertEqual(
            fw.describe(), "write /etc/demo.ini (0600, root:root, secret)"
        )
        self.assertEqual(
            P.FileWrite("/tmp/a", "x\ny\n").describe(),
            "write /tmp/a (0644, 2 lines)",
        )

    def test_mkdir_mode_follows_file_privacy(self):
        self.assertEqual(
            P.FileWrite("/a/b", "", 0o600).effective_mkdir_mode(), 0o700
        )
        self.assertEqual(
            P.FileWrite("/a/b", "", 0o644).effective_mkdir_mode(), 0o755
        )
        self.assertEqual(
            P.FileWrite(
                "/a/b", "", 0o644, mkdir_mode=0o750
            ).effective_mkdir_mode(),
            0o750,
        )

    def test_action_and_message_display(self):
        step = P.Step(
            id="dns-upsert",
            description="d",
            kind="action",
            action="dns.upsert",
            action_args={
                "records": ["example.test", "*.example.test"],
                "a": "203.0.113.10",
            },
        )
        self.assertEqual(
            step.display(),
            "action dns.upsert example.test,*.example.test 203.0.113.10",
        )
        msg = P._message_step(
            "start-hint", "Foreground mode: start Odoo with Start"
        )
        self.assertEqual(
            msg.display(), "message: Foreground mode: start Odoo with Start"
        )

    def test_secrets_are_unique_by_identity(self):
        secret = Secret(TOKEN)
        step = P.Step(
            id="x",
            description="d",
            argv=["a"],
            env={"A": secret},
            stdin=secret,
        )
        self.assertEqual(len(step.secrets()), 1)


class TestPlanModel(unittest.TestCase):
    def plan(self, *steps):
        return P.Plan(title="t", target="local", steps=list(steps))

    def test_duplicate_id_refused_including_rollback(self):
        a = P.Step(id="a", description="d", argv=["x"])
        b = P.Step(
            id="b",
            description="d",
            argv=["x"],
            on_failure=[P.Step(id="a", description="d", argv=["y"])],
        )
        with self.assertRaises(ValidationError) as ctx:
            self.plan(a, b).validate()
        self.assertEqual(ctx.exception.key, "Duplicate step id {id}")

    def test_interactive_secret_refused(self):
        step = P.Step(
            id="a",
            description="d",
            argv=["x"],
            interactive=True,
            stdin=Secret(TOKEN),
        )
        with self.assertRaises(ValidationError) as ctx:
            self.plan(step).validate()
        self.assertIn("interactive", ctx.exception.key)

    def test_malformed_steps_refused(self):
        for step in (
            P.Step(id="Bad_Id", description="d", argv=["x"]),
            P.Step(id="a", description="d", kind="run"),
            P.Step(id="a", description="d", kind="write"),
            P.Step(id="a", description="d", kind="action"),
            P.Step(id="a", description="d", kind="nope", argv=["x"]),
        ):
            with self.assertRaises(ValidationError):
                self.plan(step).validate()

    def test_needs_sudo_and_interactive(self):
        plain = P.Step(id="a", description="d", argv=["x"])
        self.assertFalse(self.plan(plain).needs_sudo())
        write = P.Step(
            id="b",
            description="d",
            kind="write",
            write=P.FileWrite("/etc/x", "", sudo=True),
        )
        self.assertTrue(self.plan(plain, write).needs_sudo())
        rollback = P.Step(
            id="c",
            description="d",
            argv=["x"],
            on_failure=[
                P.Step(id="d", description="d", argv=["y"], needs_sudo=True)
            ],
        )
        self.assertTrue(self.plan(rollback).needs_sudo())
        term = P.Step(id="e", description="d", argv=["x"], interactive=True)
        self.assertTrue(self.plan(term).interactive())

    def test_display_lines_numbered_translated_and_redacted(self):
        secret = Secret(TOKEN)
        steps = [
            P.Step(
                id="a",
                description="Test {name}",
                params={"name": "nginx"},
                argv=["nginx", "-t"],
                needs_sudo=True,
            ),
            P.Step(
                id="b", description="Echo", argv=["echo", TOKEN], stdin=secret
            ),
        ]
        lines = self.plan(*steps).display_lines(translate=lambda k: "fr:" + k)
        self.assertEqual(
            lines[0], "[1] (sudo) fr:Test nginx — $ sudo nginx -t"
        )
        self.assertTrue(all(TOKEN not in line for line in lines))
        self.assertIn(common.REDACTED, lines[1])

    def test_display_mentions_skip_probe_and_terminal(self):
        steps = [
            P.Step(
                id="a",
                description="Clone",
                argv=["git", "clone"],
                skip_if=["test", "-e", "/x/.git"],
            ),
            P.Step(
                id="b", description="Install", argv=["make"], interactive=True
            ),
        ]
        lines = self.plan(*steps).display_lines()
        self.assertIn("[skipped if: test -e /x/.git]", lines[0])
        self.assertIn("[in the terminal]", lines[1])

    def test_json_round_trip_keeps_secrets_out_of_text(self):
        secret = Secret(TOKEN, label="cloudflare")
        other = Secret("autre-jeton-invente-987", label="db")
        steps = [
            P.Step(id="a", description="d", argv=["x"], env={"T": secret}),
            P.Step(
                id="b",
                description="d",
                kind="write",
                write=P.FileWrite("/etc/x.ini", other, 0o600, sudo=True),
                on_failure=[
                    P.Step(id="c", description="d", argv=["y"], stdin=secret)
                ],
            ),
        ]
        plan = P.Plan(
            title="t",
            target="local",
            steps=steps,
            warnings=[Message("w {x}", {"x": 1})],
            config={"workspace": WS},
        )
        text, values = plan.to_json()
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("autre-jeton", text)
        self.assertEqual(
            values,
            {
                "EL_DEPLOY_SECRET_1": TOKEN,
                "EL_DEPLOY_SECRET_2": "autre-jeton-invente-987",
            },
        )
        environ = dict(values, OTHER="1")
        again = P.Plan.from_json(text, environ=environ)
        self.assertEqual(environ, {"OTHER": "1"})
        self.assertEqual(again.steps[0].env["T"].reveal(), TOKEN)
        self.assertEqual(again.steps[0].env["T"].label, "cloudflare")
        self.assertEqual(
            again.steps[1].write.content.reveal(), "autre-jeton-invente-987"
        )
        self.assertEqual(again.steps[1].on_failure[0].stdin.reveal(), TOKEN)
        self.assertEqual(again.warnings[0].render(), "w 1")
        self.assertEqual(again.config, {"workspace": WS})
        self.assertEqual(ids(again.steps), ["a", "b"])

    def test_from_json_missing_secret(self):
        plan = P.Plan(
            title="t",
            target="local",
            steps=[
                P.Step(
                    id="a", description="d", argv=["x"], stdin=Secret(TOKEN)
                )
            ],
        )
        text, _values = plan.to_json()
        with self.assertRaises(ValidationError) as ctx:
            P.Plan.from_json(text, environ={})
        self.assertEqual(ctx.exception.key, "Secret {name} missing")

    def test_from_json_refuses_garbage(self):
        for text in ("not json", "[]", json.dumps({"schema": 9})):
            with self.assertRaises(ValidationError):
                P.Plan.from_json(text, environ={})

    def test_unreferenced_secret_is_a_programming_error(self):
        step = P.Step(id="a", description="d", argv=["x"], stdin=Secret(TOKEN))
        with self.assertRaises(ValueError):
            step.to_dict({})


class TestDeployConfig(unittest.TestCase):
    def test_normalized_fills_defaults_and_is_idempotent(self):
        facts = make_facts()
        cfg = P.DeployConfig(
            workspace="~/erplibre_Demo-1",
            image=IMAGE,
            nginx=True,
            domains=["Example.TEST."],
        )
        norm = cfg.normalized(facts)
        self.assertEqual(norm.workspace, "/home/exemple/erplibre_Demo-1")
        self.assertEqual(norm.compose_project, "erplibre_demo-1")
        self.assertEqual(norm.bind, "127.0.0.1")
        self.assertTrue(norm.proxy_mode)
        self.assertEqual(norm.domains, ["example.test"])
        self.assertEqual(norm.checkout_root, P.ENGINE_ROOT)
        self.assertEqual(norm.normalized(facts), norm)
        self.assertEqual(cfg.workspace, "~/erplibre_Demo-1")

    def test_normalized_git_defaults(self):
        norm = git_cfg().normalized(make_facts())
        self.assertEqual(norm.service_name, "erplibre_erplibre_git")
        self.assertEqual(norm.service_user, "exemple")
        self.assertIsNone(norm.proxy_mode)

    def test_bind_without_nginx_and_cloudflare_default(self):
        norm = docker_cfg().normalized(make_facts())
        self.assertEqual(norm.bind, "0.0.0.0")
        cfg = docker_cfg(
            nginx=True, domains=["*.example.test"], ssl_mode="certbot_dns"
        )
        self.assertEqual(cfg.normalized(make_facts()).cloudflare.source, "ini")

    def test_default_image_from_engine_checkout(self):
        with mock.patch.object(
            P.dockerhub, "default_image", return_value=IMAGE
        ) as m:
            norm = docker_cfg(image=None).normalized(make_facts())
        self.assertEqual(norm.image, IMAGE)
        m.assert_called_once_with(P.ENGINE_ROOT)

    def test_invalid_workspace_paths(self):
        for path in ("relative/x", "/", "/home/a b", "/home/a;b", "~/x"):
            with self.assertRaises(ValidationError):
                P.DeployConfig(workspace=path, image=IMAGE).normalized(
                    make_facts(home="")
                )

    def assert_refused(self, cfg, facts=None, fragment=""):
        facts = facts or make_facts()
        with self.assertRaises(ValidationError) as ctx:
            cfg.normalized(facts).validate(facts)
        self.assertIn(fragment, ctx.exception.key)
        return ctx.exception

    def test_list_db_default_follows_the_method(self):
        """Sans réponse, la méthode compose n'expose pas le gestionnaire
        de bases : la config par défaut d'un workspace Docker passe."""
        facts = make_facts()
        cfg = docker_cfg(list_db=None).normalized(facts)
        self.assertIs(cfg.list_db, False)
        cfg.validate(facts)
        # Exposé et sans mot de passe maître à soi : le gestionnaire reste
        # caché ; local ou avec un mot de passe, il est affiché.
        conf = docker_cfg(list_db=None, config_method="conf")
        self.assertIs(conf.normalized(facts).list_db, False)
        local = docker_cfg(
            list_db=None, config_method="conf", bind="127.0.0.1"
        )
        self.assertIs(local.normalized(facts).list_db, True)
        self.assertIs(git_cfg(list_db=None).normalized(facts).list_db, False)
        secret = Secret("mot-de-passe-invente")
        cfg = git_cfg(list_db=None, admin_passwd=secret).normalized(facts)
        self.assertIs(cfg.list_db, True)
        cfg.validate(facts)

    def test_hard_errors(self):
        self.assert_refused(
            docker_cfg(admin_passwd=Secret("mot-de-passe-invente")),
            fragment="master password needs the odoo.conf method",
        )
        self.assert_refused(
            docker_cfg(list_db=True, nginx=True, domains=["example.test"]),
            fragment="database manager would be reachable",
        )
        self.assert_refused(
            docker_cfg(list_db=True),
            fragment="database manager would be reachable",
        )
        self.assert_refused(
            docker_cfg(ssl_mode="selfsigned", domains=["example.test"]),
            fragment="needs the nginx vhost",
        )
        self.assert_refused(
            docker_cfg(build_local=True, image=None),
            facts=make_facts(container_runtime="podman"),
            fragment="local build needs Docker",
        )
        self.assert_refused(
            docker_cfg(build_local=True, image=None),
            facts=make_facts(target="ssh:exemple@203.0.113.10"),
            fragment="SSH host needs the path",
        )
        self.assert_refused(
            git_cfg(service_user="autre"), fragment="connecting user"
        )
        self.assert_refused(
            docker_cfg(nginx=True, domains=["example.test"], dns_record=True),
            fragment="Cloudflare credential",
        )
        self.assert_refused(
            docker_cfg(
                nginx=True,
                domains=["*.example.test"],
                ssl_mode="certbot_nginx",
            ),
            fragment="wildcard",
        )
        self.assert_refused(
            docker_cfg(),
            facts=make_facts(compose_cmd=None),
            fragment="No compose command",
        )
        self.assert_refused(
            git_cfg(git_url="ftp://example.test/x"), fragment="git URL"
        )
        self.assert_refused(git_cfg(git_branch="-x"), fragment="git branch")
        self.assert_refused(
            docker_cfg(nginx=True, domains=["bad_domain"]),
            fragment="Invalid domain",
        )
        self.assert_refused(
            docker_cfg(nginx=True), fragment="At least one domain"
        )
        self.assert_refused(docker_cfg(dbfilter="^a$\nadmin_passwd = x"))
        self.assert_refused(
            docker_cfg(db_name="x y"), fragment="database name"
        )
        self.assert_refused(
            docker_cfg(
                nginx=True,
                domains=["example.test"],
                dns_record=True,
                cloudflare=CloudflareCredential(),
                dns_ipv4="2001:db8::10",
            ),
        )

    def test_exposed_database_manager_needs_a_master_password(self):
        """git et Docker méthode conf : le gestionnaire exposé garderait
        « admin » (config.conf) ou le défaut d'Odoo (image)."""
        self.assert_refused(
            git_cfg(list_db=True), fragment="default master password"
        )
        self.assert_refused(
            docker_cfg(list_db=True, config_method="conf"),
            fragment="default master password",
        )
        facts = make_facts()
        local = docker_cfg(
            list_db=True, config_method="conf", bind="127.0.0.1"
        ).normalized(facts)
        keys = [w.key for w in local.validate(facts)]
        self.assertTrue(any("master password" in k for k in keys))

    def test_image_must_match_the_odoo_version(self):
        self.assert_refused(
            docker_cfg(odoo_version="16.0"), fragment="built for Odoo"
        )
        facts = make_facts()
        custom = "registry.example.test/maison/odoo:2026"
        docker_cfg(odoo_version="16.0", image=custom).normalized(
            facts
        ).validate(facts)

    def test_default_image_only_for_its_odoo_version(self):
        facts = make_facts()
        with mock.patch.object(
            P.dockerhub, "default_image", return_value=IMAGE
        ):
            cfg = docker_cfg(image=None).normalized(facts)
            self.assertEqual(cfg.image, IMAGE)
            cfg = docker_cfg(image=None, odoo_version="16.0").normalized(facts)
            self.assertIsNone(cfg.image)
            with self.assertRaises(ValidationError) as ctx:
                cfg.validate(facts)
            self.assertIn("No Docker image for Odoo", ctx.exception.key)

    def test_warnings(self):
        facts = make_facts(postgresql_unit=False)
        warnings = (
            git_cfg(list_db=True)
            .normalized(facts)
            .validate(facts, strict_exposure=False)
        )
        keys = [w.key for w in warnings]
        self.assertTrue(any("master password" in k for k in keys))
        self.assertTrue(any("No PostgreSQL unit" in k for k in keys))
        podman = make_facts(container_runtime="podman", rootless=True)
        warnings = docker_cfg().normalized(podman).validate(podman)
        self.assertTrue(any("podman-restart" in w.key for w in warnings))
        warnings = (
            docker_cfg(build_local=True, image=None)
            .normalized(make_facts())
            .validate(make_facts())
        )
        self.assertTrue(any("unpublished commit" in w.key for w in warnings))

    def test_conf_method_accepts_master_password(self):
        cfg = docker_cfg(
            config_method="conf",
            list_db=True,
            nginx=True,
            domains=["example.test"],
            admin_passwd=Secret("mot-de-passe-invente"),
        )
        self.assertEqual(
            cfg.normalized(make_facts()).validate(make_facts()) and [], []
        )

    def test_to_dict_and_from_dict(self):
        cfg = docker_cfg(
            tuning=a_tuning(),
            cloudflare=CloudflareCredential(source="env"),
            admin_passwd=Secret("mot-de-passe-invente", label="admin_passwd"),
        )
        data = cfg.to_dict()
        text = json.dumps(data)
        self.assertNotIn("mot-de-passe-invente", text)
        self.assertEqual(data["admin_passwd"], {"secret": "admin_passwd"})
        again = P.DeployConfig.from_dict(
            data, secrets={"admin_passwd": Secret("mot-de-passe-invente")}
        )
        self.assertEqual(again.tuning.workers, 4)
        self.assertEqual(again.cloudflare.source, "env")
        self.assertEqual(again.admin_passwd.reveal(), "mot-de-passe-invente")
        self.assertEqual(again.ports, cfg.ports)

    def test_from_dict_refusals(self):
        with self.assertRaises(ValidationError):
            P.DeployConfig.from_dict(
                {"workspace": WS, "admin_passwd": "en clair"}
            )
        with self.assertRaises(ValidationError) as ctx:
            P.DeployConfig.from_dict({"workspace": WS, "wrokers": 3})
        self.assertIn("wrokers", ctx.exception.render())
        with self.assertRaises(ValidationError):
            P.DeployConfig.from_dict({})
        cfg = P.DeployConfig.from_dict(
            {"workspace": WS, "ports": {"http": 9000}}
        )
        self.assertEqual(
            cfg.ports.as_dict(),
            {"http": 9000, "longpolling": 8072, "xmlrpcs": None},
        )

    def test_suggest_domains(self):
        self.assertEqual(
            P.suggest_domains(["*.example.test"]),
            ["*.example.test", "example.test"],
        )
        self.assertEqual(
            P.suggest_domains(["*.example.test", "example.test"]),
            ["*.example.test", "example.test"],
        )
        self.assertEqual(
            P.suggest_domains(["a.example.test"]), ["a.example.test"]
        )


class TestCrossChecks(unittest.TestCase):
    def test_check_ports(self):
        facts = make_facts(listening=[8069, 22])
        msgs = P.check_ports(
            Ports(8069, 8072, None), facts, {8072: "/home/exemple/autre"}
        )
        self.assertEqual(len(msgs), 2)
        self.assertIn("already declared", msgs[1].key)
        self.assertEqual(msgs[1].params["path"], "/home/exemple/autre")
        self.assertEqual(
            P.check_ports(
                Ports(8069, 8072, None), facts, {}, own=Ports(8069, 8072, None)
            ),
            [],
        )

    def test_plan_deploy_refuses_conflict_unless_own(self):
        facts = make_facts(listening=[8069])
        with self.assertRaises(ValidationError) as ctx:
            P.plan_deploy(docker_cfg(), facts)
        self.assertIn("already listening", ctx.exception.key)
        plan = P.plan_deploy(docker_cfg(), facts, record=record())
        self.assertTrue(plan.steps)
        with self.assertRaises(ValidationError):
            P.plan_deploy(docker_cfg(), make_facts(), others={8072: "/x/y"})

    def test_check_names(self):
        cfg = docker_cfg(nginx=True, domains=["example.test"]).normalized(
            make_facts()
        )
        with self.assertRaises(ValidationError) as ctx:
            P.check_names(
                cfg, {"project": {"erplibre_demo": "/home/exemple/autre"}}
            )
        self.assertEqual(ctx.exception.params["kind"], "project")
        with self.assertRaises(ValidationError):
            P.check_names(
                cfg, {"nginx": {"example_test": "/home/exemple/autre"}}
            )
        gcfg = git_cfg().normalized(make_facts())
        with self.assertRaises(ValidationError):
            P.check_names(
                gcfg, {"unit": {"erplibre_erplibre_git.service": "/x/y"}}
            )
        P.check_names(cfg, {"project": {"autre": "/x/y"}})

    def test_queue_job_warning(self):
        cfg = git_cfg(tuning=a_tuning()).normalized(make_facts())
        other = record(
            path="/home/exemple/autre", mode="git", queue_job={"enabled": True}
        )
        self.assertEqual(len(P.queue_job_warnings(cfg, [other])), 1)
        self.assertEqual(P.queue_job_warnings(cfg, [record(mode="git")]), [])
        cfg.db_name = "demo"
        self.assertEqual(P.queue_job_warnings(cfg, [other]), [])


class TestDockerSteps(unittest.TestCase):
    def test_compose_method_sequence(self):
        plan = P.plan_deploy(docker_cfg(tuning=a_tuning()), make_facts())
        self.assertEqual(
            ids(plan.steps),
            [
                "ws-mkdir",
                "entrypoint-copy",
                "env-write",
                "env-update",
                "compose-write",
                "marker-write",
                "compose-pull",
                "compose-up",
            ],
        )
        steps = {s.id: s for s in plan.steps}
        env = steps["env-write"].write
        self.assertIsInstance(env.content, Secret)
        self.assertEqual(env.mode, 0o600)
        self.assertTrue(env.unless_exists)
        values = steps["env-update"].action_args["values"]
        self.assertEqual(values["ERPLIBRE_IMAGE"], IMAGE)
        self.assertIn("--workers=4", values["ERPLIBRE_ODOO_ARGS"])
        self.assertIn("--no-database-list", values["ERPLIBRE_ODOO_ARGS"])
        self.assertEqual(values["ODOO_QUEUE_JOB_CHANNELS"], "root:2")
        self.assertNotIn("POSTGRES_PASSWORD", values)
        up = steps["compose-up"]
        self.assertEqual(
            up.argv,
            [
                "docker",
                "compose",
                "-f",
                "docker-compose.yml",
                "-p",
                "erplibre_demo",
                "up",
                "-d",
            ],
        )
        self.assertEqual(up.cwd, WS)
        self.assertFalse(up.needs_sudo)
        self.assertTrue(
            compose.is_managed(steps["compose-write"].write.content)
        )
        marker = json.loads(steps["marker-write"].write.content)
        self.assertEqual(marker["mode"], "docker")
        self.assertEqual(marker["compose_project"], "erplibre_demo")
        self.assertEqual(
            steps["ws-mkdir"].argv,
            ["mkdir", "-p", WS, WS + "/odoo18.0/addons/addons"],
        )
        text, values = plan.to_json()
        self.assertEqual(list(values), ["EL_DEPLOY_SECRET_1"])
        self.assertNotIn(values["EL_DEPLOY_SECRET_1"], text)

    def test_engine_sudo_and_docker_host(self):
        facts = make_facts(
            docker_without_sudo=False,
            docker_host="unix:///run/user/1000/docker.sock",
        )
        plan = P.plan_deploy(docker_cfg(), facts)
        up = [s for s in plan.steps if s.id == "compose-up"][0]
        self.assertTrue(up.needs_sudo)
        self.assertNotIn("sudo", up.argv)
        self.assertEqual(
            up.env, {"DOCKER_HOST": "unix:///run/user/1000/docker.sock"}
        )
        rootless = make_facts(
            container_runtime="podman",
            rootless=True,
            compose_cmd=["podman", "compose"],
            docker_without_sudo=None,
        )
        self.assertFalse(P.engine_sudo(rootless))

    def test_conf_method_sequence(self):
        cfg = docker_cfg(
            config_method="conf",
            tuning=a_tuning(),
            list_db=True,
            nginx=False,
            bind="127.0.0.1",
            admin_passwd=Secret("mot-de-passe-invente"),
        )
        plan = P.plan_deploy(cfg, make_facts())
        self.assertEqual(
            ids(plan.steps),
            [
                "ws-mkdir",
                "entrypoint-copy",
                "env-write",
                "env-update",
                "compose-write",
                "marker-write",
                "compose-pull",
                "conf-seed",
                "conf-edit",
                "compose-up",
            ],
        )
        steps = {s.id: s for s in plan.steps}
        seed = steps["conf-seed"]
        self.assertEqual(seed.kind, "capture")
        self.assertEqual(seed.argv, compose.seed_conf_argv(["docker"], IMAGE))
        self.assertTrue(seed.write.unless_exists)
        edit = odoo_conf.ConfEdit.from_dict(
            steps["conf-edit"].action_args["edit"]
        )
        self.assertEqual(edit.set_options["workers"], "4")
        self.assertNotIn("http_port", edit.set_options)
        self.assertTrue(
            edit.set_options["admin_passwd"].startswith("$pbkdf2-sha512$")
        )
        self.assertNotIn("mot-de-passe-invente", json.dumps(plan.to_json()[0]))
        self.assertIsNone(
            steps["env-update"].action_args["values"]["ERPLIBRE_ODOO_ARGS"]
        )

    def test_build_local_sequence(self):
        cfg = docker_cfg(build_local=True, image=None, config_method="conf")
        plan = P.plan_deploy(cfg, make_facts())
        self.assertEqual(
            ids(plan.steps),
            [
                "ws-mkdir",
                "docker-build-check",
                "docker-build",
                "build-image-ref",
                "entrypoint-copy",
                "env-write",
                "env-update",
                "compose-write",
                "marker-write",
                "conf-seed",
                "conf-edit",
                "compose-up",
            ],
        )
        steps = {s.id: s for s in plan.steps}
        self.assertTrue(steps["docker-build"].interactive)
        # Le script de construction seul, sans la réécriture du compose du
        # checkout ni le « compose up -d » de sa pile par défaut.
        self.assertEqual(
            steps["docker-build"].argv,
            ["./script/docker/docker_build.sh", "--odoo_18", "--build_only"],
        )
        self.assertNotIn("make", steps["docker-build"].argv)
        self.assertEqual(steps["docker-build"].cwd, P.ENGINE_ROOT)
        check = steps["docker-build-check"]
        self.assertEqual(check.cwd, P.ENGINE_ROOT)
        self.assertIn("--build_only", check.argv)
        self.assertIn("./script/docker/docker_build.sh", check.argv)
        self.assertEqual(
            steps["env-update"].action_args["values"]["ERPLIBRE_IMAGE"],
            "@image",
        )
        self.assertEqual(steps["conf-seed"].argv[-2], "@image")
        self.assertTrue(any("unpublished" in w.key for w in plan.warnings))

    def test_unmanaged_compose_refused(self):
        with self.assertRaises(ValidationError) as ctx:
            P.plan_deploy(
                docker_cfg(),
                make_facts(),
                record=record(compose_managed=False),
            )
        self.assertIn("edited by hand", ctx.exception.key)

    def test_selinux_label(self):
        plan = P.plan_deploy(docker_cfg(), make_facts(selinux="enforcing"))
        content = [s for s in plan.steps if s.id == "compose-write"][
            0
        ].write.content
        self.assertIn(":z", content)


class TestGitSteps(unittest.TestCase):
    def test_systemd_sequence(self):
        cfg = git_cfg(
            git_branch="18.0",
            tuning=a_tuning(),
            nginx=True,
            domains=["example.test"],
        )
        plan = P.plan_deploy(cfg, make_facts())
        self.assertEqual(
            ids(plan.steps)[:9],
            [
                "nginx-test-before",
                "git-clone",
                "git-switch",
                "install",
                "conf-edit",
                "marker-write",
                "unit-write",
                "unit-reload",
                "unit-enable",
            ],
        )
        steps = {s.id: s for s in plan.steps}
        ws = "/home/exemple/erplibre_git"
        self.assertEqual(
            steps["git-clone"].argv,
            ["git", "clone", "--branch", "18.0", "--", P.DEFAULT_GIT_URL, ws],
        )
        self.assertEqual(
            steps["git-clone"].skip_if, ["test", "-e", ws + "/.git"]
        )
        self.assertTrue(steps["install"].interactive)
        self.assertEqual(steps["install"].argv, ["make", "install_odoo_18"])
        edit = odoo_conf.ConfEdit.from_dict(
            steps["conf-edit"].action_args["edit"]
        )
        self.assertEqual(edit.set_options["http_port"], "8069")
        self.assertEqual(edit.set_options["gevent_port"], "8072")
        self.assertEqual(edit.set_options["http_interface"], "127.0.0.1")
        self.assertEqual(edit.set_options["proxy_mode"], "True")
        unit = steps["unit-write"].write
        self.assertEqual(
            unit.path, "/etc/systemd/system/erplibre_erplibre_git.service"
        )
        self.assertTrue(unit.sudo)
        self.assertEqual(unit.owner, "root:root")
        self.assertIn("ExecStart=/bin/bash %s/run.sh" % ws, unit.content)
        self.assertIn("Requires=postgresql.service", unit.content)
        self.assertEqual(
            steps["unit-enable"].argv,
            ["systemctl", "enable", "--now", "erplibre_erplibre_git"],
        )

    def test_first_deploy_starts_the_unit_without_a_restart(self):
        plan = P.plan_deploy(git_cfg(), make_facts())
        order = ids(plan.steps)
        self.assertEqual(order[-1], "unit-enable")
        self.assertNotIn("service-restart", order)

    def test_redeploy_restarts_the_unit_to_read_the_new_config(self):
        unit = "erplibre_erplibre_git"
        existing = record(
            path="/home/exemple/erplibre_git",
            name="erplibre_git",
            mode="git",
            run_mode="systemd",
            service=unit,
            config_method="conf",
            ports={"http": 8069, "longpolling": 8072, "xmlrpcs": None},
        )
        cfg = git_cfg(ports=Ports(8169, 8172))
        plan = P.plan_deploy(cfg, make_facts(), record=existing)
        order = ids(plan.steps)
        self.assertEqual(
            order[-4:],
            ["unit-write", "unit-reload", "unit-enable", "service-restart"],
        )
        steps = {s.id: s for s in plan.steps}
        self.assertEqual(
            steps["unit-enable"].argv, ["systemctl", "enable", unit]
        )
        self.assertEqual(
            steps["service-restart"].argv, ["systemctl", "restart", unit]
        )
        self.assertTrue(steps["service-restart"].needs_sudo)

    def test_install_os_runs_after_the_clone_before_the_install(self):
        cfg = git_cfg(git_branch="18.0_s390x", install_os=True)
        plan = P.plan_deploy(cfg, make_facts())
        order = ids(plan.steps)
        self.assertLess(order.index("git-clone"), order.index("git-switch"))
        self.assertLess(order.index("git-switch"), order.index("install-os"))
        self.assertLess(order.index("install-os"), order.index("install"))
        step = {s.id: s for s in plan.steps}["install-os"]
        self.assertEqual(
            ["python3", "./script/version/update_env_version.py", "--install"],
            step.argv,
        )
        self.assertEqual("/home/exemple/erplibre_git", step.cwd)
        self.assertTrue(step.interactive)
        self.assertIsNone(step.timeout)
        self.assertFalse(step.needs_sudo)
        self.assertEqual(
            "Install the system build dependencies (make install_os)",
            step.description,
        )
        # Sans branche : directement après le clone.
        order = ids(
            P.plan_deploy(git_cfg(install_os=True), make_facts()).steps
        )
        self.assertEqual(
            ["git-clone", "install-os", "install"],
            [i for i in order if i in ("git-clone", "install-os", "install")],
        )

    def test_install_os_runs_the_make_target_command_without_make(self):
        # make fait partie des outils que l'étape pose : la commande est
        # celle de la cible install_os, appelée sans make, et aucune étape
        # jusqu'à « install-os » n'en dépend sur un hôte qui n'a pas make.
        makefile = (
            pathlib.Path(__file__).resolve().parent.parent
            / "conf"
            / "make.installation.Makefile"
        ).read_text()
        recipe = makefile.split("\ninstall_os:\n", 1)[1].split("\n\n", 1)[0]
        lines = [
            line.strip()
            for line in recipe.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertEqual([" ".join(P.INSTALL_OS_ARGV[1:])], lines)
        facts = make_facts(commands={"systemctl": True, "make": False})
        steps = P.plan_deploy(git_cfg(install_os=True), facts).steps
        order = ids(steps)
        upto = steps[: order.index("install-os") + 1]
        self.assertNotIn("make", [s.argv[0] for s in upto if s.argv])
        self.assertEqual("python3", steps[order.index("install-os")].argv[0])
        # « install » (make install_odoo_N) vient après : make est posé.
        self.assertEqual("make", steps[order.index("install")].argv[0])
        self.assertLess(order.index("install-os"), order.index("install"))

    def test_install_os_absent_by_default_or_without_install(self):
        for cfg in (
            git_cfg(),
            git_cfg(install_os=False),
            git_cfg(install_os=True, install=False),
        ):
            self.assertNotIn(
                "install-os", ids(P.plan_deploy(cfg, make_facts()).steps)
            )

    def test_install_os_survives_the_json_round_trip(self):
        cfg = git_cfg(install_os=True)
        data = json.loads(json.dumps(cfg.to_dict()))
        self.assertTrue(data["install_os"])
        again = P.DeployConfig.from_dict(data)
        self.assertTrue(again.install_os)
        self.assertFalse(
            P.DeployConfig.from_dict({"workspace": WS}).install_os
        )

    def test_foreground_has_hint_and_no_unit(self):
        plan = P.plan_deploy(
            git_cfg(run_mode="foreground", install=False), make_facts()
        )
        self.assertEqual(
            ids(plan.steps),
            ["git-clone", "conf-edit", "marker-write", "start-hint"],
        )
        self.assertEqual(plan.steps[-1].kind, "message")
        self.assertFalse(plan.needs_sudo())

    def test_git_switch_after_clone(self):
        """Un workspace existant passe sur la branche demandée ; un clone
        neuf déjà sur elle saute l'étape. Jamais de --force."""
        cfg = git_cfg(git_branch="18.0_s390x")
        steps = {s.id: s for s in P.plan_deploy(cfg, make_facts()).steps}
        ws = "/home/exemple/erplibre_git"
        order = ids(P.plan_deploy(cfg, make_facts()).steps)
        self.assertEqual(
            order.index("git-switch"), order.index("git-clone") + 1
        )
        switch = steps["git-switch"]
        self.assertEqual(
            switch.argv, ["sh", "-c", P.SWITCH_SCRIPT, "sh", ws, "18.0_s390x"]
        )
        self.assertEqual(
            switch.skip_if,
            ["sh", "-c", P.SWITCH_DONE_SCRIPT, "sh", ws, "18.0_s390x"],
        )
        self.assertEqual(switch.params, {"path": ws, "branch": "18.0_s390x"})
        self.assertEqual(
            switch.description, "Switch {path} to branch {branch}"
        )
        for script in (P.SWITCH_SCRIPT, P.SWITCH_DONE_SCRIPT):
            self.assertNotIn("--force", script)
            self.assertNotIn("stash", script)
            self.assertNotIn("18.0", script)
        self.assertFalse(switch.needs_sudo)

    def test_git_steps_never_prompt_under_the_form(self):
        """https : aucune invite au terminal (GIT_TERMINAL_PROMPT=0) ;
        git@ : ssh peut demander, l'étape passe au terminal."""
        cfg = git_cfg(git_branch="18.0_s390x", install=False)
        steps = {s.id: s for s in P.plan_deploy(cfg, make_facts()).steps}
        for step_id in ("git-clone", "git-switch"):
            self.assertEqual({"GIT_TERMINAL_PROMPT": "0"}, steps[step_id].env)
            self.assertFalse(steps[step_id].interactive)
        cfg = git_cfg(
            git_branch="18.0",
            install=False,
            git_url="git@example.test:depot/erplibre.git",
        )
        plan = P.plan_deploy(cfg, make_facts())
        steps = {s.id: s for s in plan.steps}
        for step_id in ("git-clone", "git-switch"):
            self.assertTrue(steps[step_id].interactive)
        self.assertTrue(plan.interactive())

    def test_no_git_switch_without_branch(self):
        plan = P.plan_deploy(git_cfg(git_branch=None), make_facts())
        self.assertNotIn("git-switch", ids(plan.steps))

    def test_render_unit(self):
        text = P.render_unit(
            user="exemple", group="dev", workspace=WS, postgresql=False
        )
        self.assertNotIn("postgresql", text)
        self.assertIn("Group=dev", text)
        self.assertIn("SyslogIdentifier=erplibre_erplibre_demo", text)
        with self.assertRaises(ValidationError):
            P.render_unit(
                user="exemple", group="dev", workspace="/x y", postgresql=False
            )
        with self.assertRaises(ValidationError):
            P.render_unit(
                user="Bad User", group="dev", workspace=WS, postgresql=False
            )


class TestWebSteps(unittest.TestCase):
    def web(self, facts=None, token=None, **kw):
        values = {"nginx": True, "domains": ["example.test"]}
        values.update(kw)
        return P.plan_web(
            docker_cfg(**values), facts or make_facts(), token=token
        )

    def test_certbot_nginx_sequence(self):
        steps = self.web(ssl_mode="certbot_nginx")
        self.assertEqual(
            ids(steps),
            [
                "nginx-test-before",
                "vhost-http-write",
                "vhost-http-enable",
                "nginx-test-http",
                "nginx-reload-http",
                "cert-staging-check",
                "certbot",
                "vhost-write",
                "vhost-enable",
                "nginx-test",
                "nginx-reload",
            ],
        )
        live = "/etc/letsencrypt/live/example.test/fullchain.pem"
        by = {s.id: s for s in steps}
        for sid in (
            "vhost-http-write",
            "vhost-http-enable",
            "nginx-test-http",
            "nginx-reload-http",
        ):
            self.assertEqual(by[sid].skip_if, ["test", "-e", live])
            self.assertTrue(by[sid].skip_if_sudo)
        self.assertNotIn("listen 443", by["vhost-http-write"].write.content)
        self.assertIn("listen 443", by["vhost-write"].write.content)
        self.assertEqual(
            by["certbot"].argv[:3], ["certbot", "certonly", "--nginx"]
        )
        self.assertTrue(by["certbot"].action_args["force_renewal_if_staging"])
        self.assertEqual(
            ids(by["nginx-test"].on_failure),
            ["nginx-rollback", "nginx-test-rollback"],
        )
        self.assertEqual(
            by["nginx-reload"].argv,
            ["systemctl", "reload-or-restart", "nginx"],
        )
        self.assertEqual(
            by["vhost-enable"].argv,
            [
                "ln",
                "-sfn",
                "/etc/nginx/sites-available/erplibre_dl_example_test.conf",
                "/etc/nginx/sites-enabled/erplibre_dl_example_test.conf",
            ],
        )

    def test_certbot_failure_restores_the_vhost_it_replaced(self):
        steps = self.web(ssl_mode="certbot_nginx")
        by = {s.id: s for s in steps}
        live = "/etc/letsencrypt/live/example.test/fullchain.pem"
        rollback = by["certbot"].on_failure
        self.assertEqual(
            ids(rollback),
            [
                "cert-rollback-http",
                "cert-rollback-test-http",
                "cert-rollback-reload-http",
            ],
        )
        restore = rollback[0]
        self.assertEqual(restore.action, "file.restore")
        self.assertEqual(
            restore.action_args,
            {
                "path": by["vhost-http-write"].write.path,
                "link": by["vhost-http-enable"].argv[-1],
                "sudo": True,
                "keep_new": True,
            },
        )
        for step in rollback:
            self.assertEqual(step.skip_if, ["test", "-e", live])
            self.assertTrue(step.skip_if_sudo)
        self.assertEqual(
            rollback[-1].argv, ["systemctl", "reload-or-restart", "nginx"]
        )
        self.assertEqual(by["cert-staging-check"].on_failure, [])

    def test_other_ssl_modes_have_no_certbot_rollback(self):
        steps = self.web(ssl_mode="certbot_dns")
        by = {s.id: s for s in steps}
        self.assertEqual(by["certbot"].on_failure, [])

    def test_confd_layout_has_no_enable_step(self):
        steps = self.web(facts=make_facts(nginx_layout="confd"))
        self.assertEqual(
            ids(steps),
            ["nginx-test-before", "vhost-write", "nginx-test", "nginx-reload"],
        )
        self.assertEqual(
            steps[1].write.path,
            "/etc/nginx/conf.d/erplibre_dl_example_test.conf",
        )

    def test_certbot_dns_ini_source_checks_the_file(self):
        steps = self.web(
            ssl_mode="certbot_dns", domains=["*.example.test", "example.test"]
        )
        self.assertEqual(
            ids(steps)[:4],
            [
                "nginx-test-before",
                "cf-ini-check",
                "cert-staging-check",
                "certbot",
            ],
        )
        certbot = steps[3]
        self.assertIn("--dns-cloudflare", certbot.argv)
        self.assertIn("*.example.test", certbot.argv)

    def test_certbot_dns_env_source_writes_ini_as_secret(self):
        token = Secret(TOKEN, label="cloudflare")
        steps = self.web(
            ssl_mode="certbot_dns",
            cloudflare=CloudflareCredential(source="env"),
            token=token,
        )
        self.assertEqual(ids(steps)[1:3], ["cf-dir", "cf-ini-write"])
        ini = steps[2].write
        self.assertEqual(
            (ini.mode, ini.owner, ini.sudo), (0o600, "root:root", True)
        )
        self.assertIsInstance(ini.content, Secret)
        plan = P.Plan(title="t", target="local", steps=steps).validate()
        self.assertTrue(
            all(TOKEN not in line for line in plan.display_lines())
        )
        self.assertIn(TOKEN, plan.secrets()[0].reveal())
        no_token = self.web(
            ssl_mode="certbot_dns",
            cloudflare=CloudflareCredential(source="kdbx"),
        )
        self.assertEqual(no_token[1].id, "cf-ini-check")

    def test_certbot_dns_ini_source_with_a_typed_token_writes_the_file(self):
        token = Secret(TOKEN, label="cloudflare")
        steps = self.web(ssl_mode="certbot_dns", cloudflare_token=token)
        self.assertEqual(ids(steps)[1:3], ["cf-dir", "cf-ini-write"])
        ini = steps[2].write
        self.assertEqual(
            (ini.path, ini.mode, ini.owner),
            (CloudflareCredential().ini_path, 0o600, "root:root"),
        )
        plan = P.Plan(title="t", target="local", steps=steps).validate()
        self.assertTrue(
            all(TOKEN not in line for line in plan.display_lines())
        )
        self.assertIn(
            "dns_cloudflare_api_token = " + TOKEN,
            plan.secrets()[0].reveal(),
        )

    def test_typed_token_is_never_serialized(self):
        cfg = docker_cfg(
            nginx=True,
            domains=["example.test"],
            ssl_mode="certbot_dns",
            cloudflare_token=Secret(TOKEN, label="cloudflare"),
        )
        data = cfg.to_dict()
        self.assertIsNone(data["cloudflare_token"])
        self.assertNotIn(TOKEN, json.dumps(common.json_safe(data)))
        self.assertIsNone(P.DeployConfig.from_dict(data).cloudflare_token)
        data["cloudflare_token"] = TOKEN
        with self.assertRaises(ValidationError):
            P.DeployConfig.from_dict(data)

    def test_typed_token_with_a_blank_is_refused(self):
        cfg = docker_cfg(
            cloudflare_token=Secret("deux mots", label="cloudflare")
        )
        with self.assertRaises(ValidationError) as err:
            cfg.validate()
        self.assertEqual({}, err.exception.params)

    def test_dns_steps_before_issuance(self):
        steps = self.web(
            ssl_mode="certbot_nginx",
            dns_record=True,
            cloudflare=CloudflareCredential(),
            dns_ipv6="auto",
            dns_proxied=True,
        )
        self.assertEqual(
            ids(steps)[:5],
            [
                "nginx-test-before",
                "public-ip-4",
                "public-ip-6",
                "dns-upsert",
                "vhost-http-write",
            ],
        )
        upsert = steps[3].action_args
        self.assertEqual(
            upsert,
            {
                "records": ["example.test"],
                "a": "@public-ip-4",
                "aaaa": "@public-ip-6",
                "proxied": True,
            },
        )
        fixed = self.web(
            dns_record=True,
            cloudflare=CloudflareCredential(),
            dns_ipv4="203.0.113.10",
            dns_ipv6="2001:db8::10",
        )
        self.assertEqual(ids(fixed)[1], "dns-upsert")
        self.assertEqual(fixed[1].action_args["a"], "203.0.113.10")
        self.assertEqual(fixed[1].action_args["aaaa"], "2001:db8::10")

    def test_selfsigned_internal_ca_existing(self):
        steps = self.web(ssl_mode="selfsigned")
        self.assertEqual(
            ids(steps)[1:4], ["ssl-dir", "cert-selfsigned", "key-chmod"]
        )
        self.assertEqual(steps[2].skip_if[:2], ["test", "-e"])
        steps = self.web(ssl_mode="internal_ca")
        self.assertEqual(
            ids(steps)[1:4], ["ssl-dir", "cert-internal-ca", "ca-publish"]
        )
        self.assertEqual(steps[2].argv, ["python3", "-"])
        self.assertIn("issue(", steps[2].stdin)
        steps = self.web(
            ssl_mode="existing",
            cert_path="/etc/ssl/demo/full.pem",
            key_path="/etc/ssl/demo/key.pem",
        )
        self.assertEqual(ids(steps)[1], "cert-check")

    def test_threaded_mode_points_longpolling_to_http(self):
        cfg = docker_cfg(
            nginx=True,
            domains=["example.test"],
            tuning=a_tuning(workers=0, queue_job=False),
        )
        spec = P.vhost_spec(cfg, make_facts())
        self.assertEqual(spec.longpolling_port, spec.http_port)

    def test_web_warnings(self):
        facts = make_facts(
            commands={"nginx": False, "certbot": True, "systemctl": True},
            os_id="debian",
            certbot_timer=None,
            nginx_version=None,
        )
        cfg = docker_cfg(
            nginx=True, domains=["example.test"], ssl_mode="internal_ca"
        )
        keys = [w.key for w in P.web_warnings(cfg.normalized(facts), facts)]
        # Le plan installe nginx : rien à signaler.
        self.assertNotIn("nginx is not installed: {command}", keys)
        cfg.install_nginx = False
        keys = [w.key for w in P.web_warnings(cfg.normalized(facts), facts)]
        self.assertIn("nginx is not installed: {command}", keys)
        self.assertTrue(any("Import {path}" in k for k in keys))
        index = [
            nginx_vhost.VhostInfo(
                path="/etc/nginx/conf.d/main.conf",
                server_names=["example.test"],
                managed=False,
            )
        ]
        keys = [
            w.key for w in P.web_warnings(cfg.normalized(facts), facts, index)
        ]
        self.assertTrue(any("already serves" in k for k in keys))

    def test_plan_nginx_forces_nginx_and_plan_dns(self):
        plan = P.plan_nginx(docker_cfg(domains=["example.test"]), make_facts())
        self.assertEqual(plan.title, "Configure nginx")
        self.assertEqual(ids(plan.steps)[-1], "nginx-reload")
        plan = P.plan_dns(
            docker_cfg(domains=["example.test"], list_db=True), make_facts()
        )
        self.assertEqual(ids(plan.steps), ["public-ip-4", "dns-upsert"])
        with self.assertRaises(ValidationError):
            P.plan_dns(docker_cfg(), make_facts())

    def test_plan_cloudflare_ini(self):
        cred = CloudflareCredential(ini_path="/etc/letsencrypt/demo/cf.ini")
        plan = P.plan_cloudflare_ini(cred, Secret(TOKEN))
        self.assertEqual(ids(plan.steps), ["cf-dir", "cf-ini-write"])
        self.assertEqual(plan.steps[0].argv[-1], "/etc/letsencrypt/demo")
        self.assertEqual(plan.steps[1].write.mkdir_mode, 0o700)
        with self.assertRaises(ValidationError):
            P.plan_cloudflare_ini(cred, Secret(""))


class TestServiceAndRenew(unittest.TestCase):
    def test_docker_actions(self):
        facts = make_facts()
        rec = record()
        restart = P.plan_service(rec, "restart", facts).steps[0]
        self.assertEqual(
            restart.argv[-4:], ["up", "-d", "--force-recreate", "ERPLibre"]
        )
        logs = P.plan_service(rec, "logs", facts).steps[0]
        self.assertTrue(logs.interactive)
        status = P.plan_service(rec, "status", facts).steps[0]
        self.assertFalse(status.check)
        with self.assertRaises(ValidationError):
            P.plan_service(rec, "enable", facts)
        with self.assertRaises(ValidationError):
            P.plan_service(rec, "explode", facts)

    def test_systemd_actions(self):
        facts = make_facts()
        rec = record(
            mode="git",
            run_mode="systemd",
            service={"unit": "erplibre_demo.service", "scope": "system"},
        )
        status = P.plan_service(rec, "status", facts).steps[0]
        self.assertEqual(
            status.argv,
            ["systemctl", "status", "erplibre_demo.service", "--no-pager"],
        )
        self.assertTrue(status.needs_sudo)
        logs = P.plan_service(rec, "logs", facts).steps[0]
        self.assertEqual(
            logs.argv[:3], ["journalctl", "-u", "erplibre_demo.service"]
        )
        user = record(
            mode="git",
            run_mode="systemd",
            service={"unit": "demo.service", "scope": "user"},
        )
        step = P.plan_service(user, "restart", facts).steps[0]
        self.assertEqual(
            step.argv, ["systemctl", "--user", "restart", "demo.service"]
        )
        self.assertFalse(step.needs_sudo)

    def test_foreground_actions(self):
        facts = make_facts()
        rec = record(
            mode="git",
            run_mode="foreground",
            ports={"http": 8170, "longpolling": 8172, "xmlrpcs": None},
        )
        self.assertEqual(
            ids(P.plan_service(rec, "restart", facts).steps),
            ["service-stop", "service-start"],
        )
        stop = P.plan_service(rec, "stop", facts).steps[0]
        self.assertEqual(
            (stop.action, stop.action_args),
            ("process.stop_port", {"port": 8170}),
        )
        start = P.plan_service(rec, "start", facts).steps[0]
        self.assertEqual(
            (start.argv, start.cwd, start.interactive),
            (["./run.sh"], WS, True),
        )
        status = P.plan_service(rec, "status", facts).steps[0]
        self.assertEqual(status.argv, ["ss", "-ltnpH", "sport = :8170"])
        self.assertEqual(
            P.plan_service(rec, "logs", facts).steps[0].kind, "message"
        )

    def test_service_from_config(self):
        plan = P.plan_service(git_cfg(), "start", make_facts())
        self.assertEqual(
            plan.steps[0].argv, ["systemctl", "start", "erplibre_erplibre_git"]
        )

    def test_renew(self):
        plan = P.plan_renew(
            make_facts(), cert_name="example.test", dry_run=True
        )
        self.assertEqual(
            ids(plan.steps), ["certbot-renew", "nginx-test", "nginx-reload"]
        )
        self.assertIn("--dry-run", plan.steps[0].argv)
        rec = record(
            ssl_mode="selfsigned",
            domains=["example.test"],
            nginx=[{"path": "/etc/nginx/conf.d/x.conf", "tls": True}],
        )
        plan = P.plan_renew(make_facts(), record=rec)
        self.assertEqual(
            ids(plan.steps),
            [
                "ssl-dir",
                "cert-selfsigned",
                "key-chmod",
                "nginx-test",
                "nginx-reload",
            ],
        )
        self.assertIsNone(plan.steps[1].skip_if)
        rec = record(
            ssl_mode="certbot_dns",
            domains=["*.example.test"],
            nginx=[{"path": "/etc/nginx/conf.d/x.conf", "tls": True}],
        )
        plan = P.plan_renew(make_facts(), record=rec)
        self.assertIn("example.test", plan.steps[0].argv)


class TestConfigure(unittest.TestCase):
    def managed_vhost(self):
        return {
            "path": "/etc/nginx/sites-available/erplibre_dl_example_test.conf",
            "server_names": ["example.test"],
            "upstream_ports": [8069, 8072],
            "tls": False,
            "cert_path": None,
            "key_path": None,
            "managed": True,
            "base": "example_test",
        }

    def test_docker_ports_change(self):
        hand = {
            "path": "/etc/nginx/conf.d/main.conf",
            "server_names": ["b.example.test"],
            "upstream_ports": [8069],
            "tls": False,
            "managed": False,
            "base": None,
        }
        rec = record(
            nginx=[self.managed_vhost(), hand], domains=["example.test"]
        )
        cfg = P.config_from_record(rec)
        plan = P.plan_configure(
            cfg, make_facts(), rec, ports=Ports(8169, 8172, None)
        )
        self.assertEqual(
            ids(plan.steps),
            [
                "env-update",
                "compose-up",
                "vhost-write",
                "nginx-test",
                "nginx-reload",
            ],
        )
        values = plan.steps[0].action_args["values"]
        self.assertEqual(values["ERPLIBRE_HTTP_PORT"], "8169")
        self.assertEqual(values["ERPLIBRE_LONGPOLLING_PORT"], "8172")
        self.assertNotIn("ERPLIBRE_ODOO_ARGS", values)
        self.assertIn("127.0.0.1:8169", plan.steps[2].write.content)
        self.assertTrue(
            any("still points to port" in w.key for w in plan.warnings)
        )

    def test_structural_change_needs_managed_compose(self):
        rec = record(compose_managed=False)
        with self.assertRaises(ValidationError):
            P.plan_configure(
                P.config_from_record(rec),
                make_facts(),
                rec,
                ports=Ports(8069, 8072, 8071),
            )
        rec = record()
        plan = P.plan_configure(
            P.config_from_record(rec),
            make_facts(),
            rec,
            ports=Ports(8069, 8072, 8071),
        )
        self.assertEqual(
            ids(plan.steps), ["env-update", "compose-write", "compose-up"]
        )

    def test_image_change_conf_method(self):
        rec = record(config_method="conf")
        new = "docker.io/technolibre/erplibre:1.8.1_odoo_18.0_def5678"
        plan = P.plan_configure(
            P.config_from_record(rec), make_facts(), rec, image=new
        )
        self.assertEqual(
            ids(plan.steps),
            ["env-update", "compose-pull", "conf-addons-path", "compose-up"],
        )
        self.assertEqual(
            plan.steps[0].action_args["values"], {"ERPLIBRE_IMAGE": new}
        )
        self.assertEqual(
            plan.steps[2].action_args["argv"],
            compose.seed_conf_argv(["docker"], new),
        )

    def test_compose_method_settings_rebuild_args(self):
        rec = record(
            workers=3,
            max_cron_threads=1,
            queue_job={"enabled": True, "channels": "root:2"},
        )
        cfg = P.config_from_record(rec)
        self.assertEqual(cfg.tuning.workers, 3)
        plan = P.plan_configure(cfg, make_facts(), rec, dbfilter="^%d$")
        values = plan.steps[0].action_args["values"]
        self.assertIn("--workers=3", values["ERPLIBRE_ODOO_ARGS"])
        self.assertIn("--db-filter=^%d$", values["ERPLIBRE_ODOO_ARGS"])
        self.assertEqual(values["ODOO_QUEUE_JOB_CHANNELS"], "root:2")

    def test_git_tuning_change_restarts_service(self):
        rec = record(
            mode="git",
            run_mode="systemd",
            config_method=None,
            compose_project=None,
            service={"unit": "erplibre_demo.service"},
        )
        plan = P.plan_configure(
            P.config_from_record(rec),
            make_facts(),
            rec,
            tuning=a_tuning(workers=6),
        )
        self.assertEqual(ids(plan.steps), ["conf-edit", "service-restart"])
        self.assertEqual(
            plan.steps[1].argv, ["systemctl", "restart", "erplibre_demo"]
        )
        fg = record(mode="git", run_mode="foreground", service=None)
        plan = P.plan_configure(
            P.config_from_record(fg), make_facts(), fg, list_db=False
        )
        self.assertEqual(ids(plan.steps), ["conf-edit", "restart-hint"])

    def test_nothing_to_change(self):
        rec = record()
        plan = P.plan_configure(
            P.config_from_record(rec),
            make_facts(),
            rec,
            ports=Ports(8069, 8072, None),
        )
        self.assertEqual(plan.steps, [])
        self.assertEqual(plan.warnings[-1].key, "Nothing to change")

    def test_port_conflict_with_other_workspace(self):
        rec = record()
        with self.assertRaises(ValidationError):
            P.plan_configure(
                P.config_from_record(rec),
                make_facts(),
                rec,
                ports=Ports(8169, 8172, None),
                others={8169: "/home/exemple/autre"},
            )

    def test_exposure_rule_only_blocks_a_list_db_change(self):
        rec = record(list_db=None, bind="0.0.0.0")
        cfg = P.config_from_record(rec)
        plan = P.plan_configure(
            cfg, make_facts(), rec, ports=Ports(8169, 8172, None)
        )
        self.assertTrue(
            any("database manager" in w.key for w in plan.warnings)
        )
        with self.assertRaises(ValidationError):
            P.plan_configure(cfg, make_facts(), rec, list_db=True)

    def test_config_from_record_unknown_mode(self):
        with self.assertRaises(ValidationError):
            P.config_from_record(record(mode="unknown"))

    def test_config_from_real_workspace_record(self):
        from script.deploy_local import workspace

        rec = workspace.WorkspaceRecord(
            path=WS,
            mode="git",
            odoo_version="16.0",
            service={"unit": "erplibre_demo.service"},
        )
        cfg = P.config_from_record(rec)
        self.assertEqual(
            (cfg.mode, cfg.service_name, cfg.run_mode),
            ("git", "erplibre_demo", "systemd"),
        )
        self.assertFalse(cfg.install)


class TestConfigureSafety(unittest.TestCase):
    """Ce qu'une reconfiguration refuse, ou fait autrement, pour ne pas
    casser un workspace qui fonctionne."""

    def enabled_vhost(self):
        return {
            "path": "/etc/nginx/sites-enabled/erplibre_dl_example_test.conf",
            "server_names": ["example.test"],
            "upstream_ports": [8069, 8072],
            "tls": False,
            "managed": True,
            "base": "example_test",
        }

    def test_debian_vhost_is_written_in_sites_available(self):
        """La découverte lit sites-enabled : l'écriture et sa sauvegarde
        vont dans sites-available, puis le lien est reposé. Une copie
        « .bak-… » dans sites-enabled définirait l'amont deux fois."""
        rec = record(nginx=[self.enabled_vhost()], domains=["example.test"])
        plan = P.plan_configure(
            P.config_from_record(rec),
            make_facts(),
            rec,
            ports=Ports(8169, 8172, None),
        )
        by = {s.id: s for s in plan.steps}
        available = "/etc/nginx/sites-available/erplibre_dl_example_test.conf"
        enabled = "/etc/nginx/sites-enabled/erplibre_dl_example_test.conf"
        self.assertEqual(by["vhost-write"].write.path, available)
        self.assertEqual(
            by["vhost-enable"].argv, ["ln", "-sfn", available, enabled]
        )
        for step in plan.all_steps():
            if step.write is not None:
                self.assertNotIn("sites-enabled", step.write.path)
        rollback = by["nginx-test"].on_failure[0]
        self.assertEqual(rollback.action_args["path"], available)

    def test_unmanaged_compose_refuses_variables_it_does_not_read(self):
        """Un compose écrit à la main aux ports fixes ignorerait .env :
        refus, au lieu d'un succès sans effet et d'un vhost déplacé."""
        rec = record(
            compose_managed=False,
            nginx=[TestConfigure().managed_vhost()],
            domains=["example.test"],
        )
        cfg = P.config_from_record(rec)
        for kw in (
            {"ports": Ports(8169, 8172, None)},
            {
                "image": "docker.io/technolibre/erplibre:1.8.1_odoo_18.0_def5678"
            },
            {"dbfilter": "^x$"},
        ):
            with self.assertRaises(ValidationError) as ctx:
                P.plan_configure(cfg, make_facts(), rec, **kw)
            self.assertIn("does not read", ctx.exception.key)

    def test_unmanaged_compose_that_reads_the_variables_is_accepted(self):
        values = {
            "compose_managed": False,
            "compose_settings": {
                "env_refs": [
                    "ERPLIBRE_HTTP_PORT",
                    "ERPLIBRE_LONGPOLLING_PORT",
                    "ERPLIBRE_IMAGE",
                ]
            },
        }
        rec = record(**values)
        plan = P.plan_configure(
            P.config_from_record(rec),
            make_facts(),
            rec,
            ports=Ports(8169, 8172, None),
        )
        self.assertEqual(ids(plan.steps), ["env-update", "compose-up"])

    def test_hand_written_vhost_name_does_not_block_reconfiguration(self):
        hand = {
            "path": "/etc/nginx/conf.d/main.conf",
            "server_names": ["localhost", "192.0.2.10"],
            "upstream_ports": [8069],
            "tls": False,
            "managed": False,
            "base": None,
        }
        rec = record(nginx=[hand], domains=["localhost", "192.0.2.10"])
        cfg = P.config_from_record(rec)
        self.assertFalse(cfg.nginx)
        self.assertEqual(cfg.domains, [])
        plan = P.plan_configure(cfg, make_facts(), rec, dbfilter="^x$")
        self.assertEqual(ids(plan.steps), ["env-update", "compose-up"])

    def test_compose_settings_survive_config_from_record(self):
        settings = {
            "db_image": "docker.io/postgis/postgis:16-3.4",
            "pip_extra_odoo": "paquet-invente",
            "pip_extra_erplibre": "",
            "init_cmd": "echo prêt",
            "mount_addons": False,
        }
        cfg = P.config_from_record(record(compose_settings=settings))
        self.assertEqual(cfg.db_image, settings["db_image"])
        self.assertEqual(cfg.pip_extra_odoo, "paquet-invente")
        self.assertEqual(cfg.init_cmd, "echo prêt")
        self.assertFalse(cfg.mount_addons)

    def test_image_change_passes_docker_host(self):
        rec = record(config_method="conf")
        new = "docker.io/technolibre/erplibre:1.8.1_odoo_18.0_def5678"
        facts = make_facts(docker_host="unix:///run/user/1000/docker.sock")
        plan = P.plan_configure(
            P.config_from_record(rec), facts, rec, image=new
        )
        step = {s.id: s for s in plan.steps}["conf-addons-path"]
        self.assertEqual(
            step.action_args["docker_host"],
            "unix:///run/user/1000/docker.sock",
        )

    def test_image_change_to_another_odoo_version_refused(self):
        rec = record()
        other = "docker.io/technolibre/erplibre:1.8.0_odoo_16.0_abc1234"
        with self.assertRaises(ValidationError) as ctx:
            P.plan_configure(
                P.config_from_record(rec), make_facts(), rec, image=other
            )
        self.assertIn("built for Odoo", ctx.exception.key)

    def test_compose_queue_job_host_and_port_reach_env(self):
        qj = tuning.QueueJobSettings(
            channels="root:2", host="127.0.0.1", port=8069
        )
        tun = tuning.validate_free({"workers": 2}, "18.0", queue_job=qj)
        plan = P.plan_deploy(docker_cfg(tuning=tun), make_facts())
        by = {s.id: s for s in plan.steps}
        values = by["env-update"].action_args["values"]
        self.assertEqual(values["ODOO_QUEUE_JOB_HOST"], "127.0.0.1")
        self.assertEqual(values["ODOO_QUEUE_JOB_PORT"], "8069")
        content = by["compose-write"].write.content
        self.assertIn("ODOO_QUEUE_JOB_HOST: ${ODOO_QUEUE_JOB_HOST:-}", content)
        rec = record(queue_job={"enabled": True, "channels": "root:2"})
        plan = P.plan_configure(
            P.config_from_record(rec), make_facts(), rec, tuning=tun
        )
        values = plan.steps[0].action_args["values"]
        self.assertEqual(values["ODOO_QUEUE_JOB_PORT"], "8069")

    def test_proxy_mode_and_bind_after_nginx(self):
        """nginx ajouté après coup : proxy_mode et l'écoute locale
        s'appliquent par reconfiguration."""
        rec = record(bind="0.0.0.0")
        plan = P.plan_configure(
            P.config_from_record(rec),
            make_facts(),
            rec,
            proxy_mode=True,
            bind="127.0.0.1",
        )
        values = plan.steps[0].action_args["values"]
        self.assertEqual(values["ERPLIBRE_BIND"], "127.0.0.1")
        self.assertIn("--proxy-mode", values["ERPLIBRE_ODOO_ARGS"])
        rec = record(
            path="/home/exemple/erplibre_git",
            mode="git",
            run_mode="systemd",
            service={"unit": "erplibre_git.service"},
        )
        plan = P.plan_configure(
            P.config_from_record(rec),
            make_facts(),
            rec,
            proxy_mode=True,
            bind="127.0.0.1",
        )
        edit = odoo_conf.ConfEdit.from_dict(plan.steps[0].action_args["edit"])
        self.assertEqual(edit.set_options["proxy_mode"], "True")
        self.assertEqual(edit.set_options["http_interface"], "127.0.0.1")
        self.assertEqual(ids(plan.steps), ["conf-edit", "service-restart"])


class TestWebSafety(unittest.TestCase):
    def test_unknown_workers_fall_back_to_the_http_port(self):
        """Sans réglage connu, config.conf peut être threadé (workers = 0) :
        le port HTTP sert alors de secours à l'amont temps réel."""
        cfg = git_cfg(nginx=True, domains=["example.test"])
        spec = P.vhost_spec(cfg, make_facts())
        self.assertEqual(spec.longpolling_port, 8072)
        self.assertEqual(spec.chat_backup_port, 8069)
        text = nginx_vhost.render_vhost(spec)
        self.assertIn("server 127.0.0.1:8072;", text)
        self.assertIn("server 127.0.0.1:8069 backup;", text)
        cfg.tuning = a_tuning(workers=4)
        self.assertIsNone(P.vhost_spec(cfg, make_facts()).chat_backup_port)

    def test_certbot_nginx_bootstrap_never_proxies_odoo(self):
        cfg = docker_cfg(
            nginx=True, domains=["example.test"], ssl_mode="certbot_nginx"
        )
        steps = P.plan_web(cfg, make_facts())
        content = {s.id: s for s in steps}["vhost-http-write"].write.content
        self.assertNotIn("proxy_pass", content)
        self.assertIn("return 503;", content)
        self.assertIn("/.well-known/acme-challenge/", content)
        self.assertIn("server_name example.test;", content)

    def test_cloudflare_dir_is_never_changed_when_it_exists(self):
        token = Secret(TOKEN, label="cloudflare")
        cred = CloudflareCredential(
            source="env", ini_path="/etc/cloudflare.ini"
        )
        steps = P._cloudflare_ini_steps(cred, token)
        self.assertEqual(steps[0].skip_if, ["test", "-d", "/etc"])
        self.assertTrue(steps[0].skip_if_sudo)
        self.assertFalse(steps[1].write.backup)

    def test_deploy_checks_nginx_and_ini_before_the_workspace(self):
        cfg = docker_cfg(
            nginx=True,
            domains=["*.example.test", "example.test"],
            ssl_mode="certbot_dns",
        )
        plan = P.plan_deploy(cfg, make_facts())
        self.assertEqual(
            ids(plan.steps)[:3],
            ["nginx-test-before", "cf-ini-check", "ws-mkdir"],
        )


APT_PREFIX = ["sh", "-c"]


class TestWebInstalls(unittest.TestCase):
    """nginx, certbot et son greffon sondés absents s'installent dans le
    plan, avant leur premier usage ; rien ne s'installe de ce qui est là
    ou n'a pas été sondé ; aucun gestionnaire connu : refus."""

    BARE = {"nginx": False, "certbot": False, "systemctl": True}

    def bare(self, os_id="debian", **kw):
        values = dict(
            commands=dict(self.BARE),
            os_id=os_id,
            nginx_version=None,
            nginx_layout=None,
            certbot_plugins=[],
            certbot_timer=None,
        )
        values.update(kw)
        return make_facts(**values)

    def web_cfg(self, **kw):
        values = {"nginx": True, "domains": ["example.test"]}
        values.update(kw)
        return docker_cfg(**values)

    def test_each_package_manager_installs_nginx(self):
        expected = {
            "debian": ("sh", "nginx"),
            "fedora": ("dnf", "nginx"),
            "arch": ("pacman", "nginx"),
            "opensuse-leap": ("zypper", "nginx"),
        }
        for os_id, (program, package) in expected.items():
            with self.subTest(os_id=os_id):
                steps = P.plan_web(self.web_cfg(), self.bare(os_id))
                by = {s.id: s for s in steps}
                self.assertEqual(
                    ["nginx-install", "nginx-enable", "nginx-test-before"],
                    ids(steps)[:3],
                )
                install = by["nginx-install"]
                self.assertEqual(program, install.argv[0])
                self.assertEqual(package, install.argv[-1])
                self.assertTrue(install.needs_sudo)
                self.assertEqual({"packages": "nginx"}, install.params)
                self.assertEqual(
                    ["systemctl", "enable", "nginx"], by["nginx-enable"].argv
                )
        # apt rafraîchit sa liste et n'attend aucune réponse.
        argv = P.plan_web(self.web_cfg(), self.bare())[0].argv
        self.assertEqual(APT_PREFIX, argv[:2])
        self.assertIn("apt-get update -qq", argv[2])
        self.assertIn("DEBIAN_FRONTEND=noninteractive", argv[2])

    def test_certbot_and_its_plugin_before_certbot_runs(self):
        cases = {
            "certbot_nginx": ["certbot", "python3-certbot-nginx"],
            "certbot_dns": ["certbot", "python3-certbot-dns-cloudflare"],
        }
        for mode, packages in cases.items():
            with self.subTest(mode=mode):
                steps = P.plan_web(
                    self.web_cfg(ssl_mode=mode, cert_email="a@example.test"),
                    self.bare(),
                )
                order = ids(steps)
                by = {s.id: s for s in steps}
                self.assertEqual(packages, by["certbot-install"].argv[-2:])
                self.assertLess(
                    order.index("certbot-install"), order.index("certbot")
                )
                self.assertLess(
                    order.index("nginx-install"),
                    order.index("nginx-test-before"),
                )
                # Le paquet Debian pose certbot.timer ; le plan l'active.
                self.assertEqual(
                    ["systemctl", "enable", "--now", "certbot.timer"],
                    by["certbot-timer"].argv,
                )

    def test_only_the_missing_plugin(self):
        facts = self.bare(
            "fedora",
            commands={"nginx": True, "certbot": True, "systemctl": True},
            nginx_version="1.24.0",
            certbot_plugins=["nginx"],
        )
        steps = P.plan_web(
            self.web_cfg(ssl_mode="certbot_dns", cert_email="a@example.test"),
            facts,
        )
        by = {s.id: s for s in steps}
        self.assertNotIn("nginx-install", by)
        self.assertNotIn("certbot-timer", by)
        self.assertEqual(
            ["dnf", "install", "-y", "certbot"]
            + ["python3-certbot-dns-cloudflare"],
            by["certbot-install"].argv,
        )

    def test_snap_certbot_gets_the_plugin_from_snap(self):
        facts = self.bare(
            commands={"nginx": True, "certbot": True, "snap": True},
            nginx_version="1.24.0",
            certbot_path="/snap/bin/certbot",
            certbot_plugins=["nginx"],
        )
        steps = P.plan_web(
            self.web_cfg(ssl_mode="certbot_dns", cert_email="a@example.test"),
            facts,
        )
        self.assertEqual(
            ["certbot-install", "certbot-install-2", "certbot-install-3"],
            [s.id for s in steps if s.id.startswith("certbot-install")],
        )

    def test_apt_certbot_beside_snap_gets_the_plugin_from_apt(self):
        facts = self.bare(
            commands={"nginx": True, "certbot": True, "snap": True},
            os_id="ubuntu",
            nginx_version="1.24.0",
            certbot_path="/usr/bin/certbot",
            certbot_plugins=["nginx"],
        )
        steps = P.plan_web(
            self.web_cfg(ssl_mode="certbot_dns", cert_email="a@example.test"),
            facts,
        )
        installs = [s for s in steps if s.id.startswith("certbot-install")]
        self.assertEqual(["certbot-install"], [s.id for s in installs])
        self.assertNotIn("snap", installs[0].argv)
        self.assertIn("python3-certbot-dns-cloudflare", installs[0].argv)

    def test_nothing_installed_when_present_or_unprobed(self):
        for facts in (make_facts(), make_facts(commands={}, os_id="debian")):
            with self.subTest(commands=facts.commands):
                steps = P.plan_web(
                    self.web_cfg(
                        ssl_mode="certbot_nginx", cert_email="a@example.test"
                    ),
                    facts,
                )
                self.assertFalse(
                    [s.id for s in steps if s.id.startswith(P.WEB_INSTALLS)]
                )

    def test_install_nginx_off_keeps_the_warning(self):
        cfg = self.web_cfg(install_nginx=False)
        steps = P.plan_web(cfg, self.bare())
        self.assertNotIn("nginx-install", ids(steps))
        plan = P.plan_deploy(cfg, self.bare())
        self.assertIn("nginx is not installed: {command}", keys_of(plan))

    def test_unknown_package_manager_is_refused(self):
        with self.assertRaises(common.MissingDependency) as err:
            P.plan_web(self.web_cfg(), self.bare("inconnu"))
        self.assertEqual({"packages": "nginx"}, err.exception.params)
        facts = self.bare(
            "inconnu",
            commands={"nginx": True, "certbot": False},
            nginx_version="1.24.0",
        )
        with self.assertRaises(common.MissingDependency):
            P.plan_web(
                self.web_cfg(
                    ssl_mode="certbot_nginx", cert_email="a@example.test"
                ),
                facts,
            )

    def test_deploy_installs_before_the_workspace(self):
        cfg = self.web_cfg(
            domains=["*.example.test", "example.test"],
            ssl_mode="certbot_dns",
        )
        plan = P.plan_deploy(cfg, self.bare())
        self.assertEqual(
            [
                "nginx-install",
                "nginx-enable",
                "certbot-install",
                "certbot-timer",
                "nginx-test-before",
                "cf-ini-check",
                "ws-mkdir",
            ],
            ids(plan.steps)[:7],
        )

    def test_install_notes(self):
        facts = self.bare("rhel")
        plan = P.plan_deploy(
            self.web_cfg(
                ssl_mode="certbot_nginx", cert_email="a@example.test"
            ),
            facts,
        )
        self.assertIn(
            "On RHEL, {packages} comes from EPEL: enable EPEL first if"
            " the install fails",
            keys_of(plan),
        )
        # Le nginx.conf d'Arch n'inclut pas le répertoire des vhosts.
        plan = P.plan_deploy(self.web_cfg(), self.bare("arch"))
        self.assertIn(
            "nginx.conf includes neither {a} nor {b}: add the include line",
            keys_of(plan),
        )


def keys_of(plan):
    return [w.key for w in plan.warnings]


class TestRenewSafety(unittest.TestCase):
    def rec(self, mode):
        return record(
            ssl_mode=mode,
            domains=["example.test"],
            nginx=[{"path": "/etc/nginx/conf.d/x.conf", "tls": True}],
        )

    def test_dry_run_never_reissues_a_local_certificate(self):
        for mode in ("selfsigned", "internal_ca"):
            with self.assertRaises(ValidationError) as ctx:
                P.plan_renew(make_facts(), dry_run=True, record=self.rec(mode))
            self.assertIn("dry run", ctx.exception.key)

    def test_existing_and_none_have_no_certbot_lineage(self):
        for mode in ("existing", "none"):
            with self.assertRaises(ValidationError):
                P.plan_renew(make_facts(), record=self.rec(mode))


class TestDockerDeployUsable(unittest.TestCase):
    """Un déploiement Docker aux défauts finit sur un Odoo qui sert une
    base, n'écrase pas un workspace d'un autre mode, et construit son
    image avec le même accès au moteur que ses étapes compose."""

    @staticmethod
    def steps_of(plan):
        return {s.id: s for s in plan.steps}

    def odoo_args(self, plan):
        values = self.steps_of(plan)["env-update"].action_args["values"]
        return values["ERPLIBRE_ODOO_ARGS"]

    def test_default_compose_deploy_names_the_database_odoo_creates(self):
        """Gestionnaire de bases masqué et aucun nom de base : Odoo
        démarrerait sans base ni moyen d'en créer une. Le plan donne le
        nom du workspace, qu'Odoo crée à son premier démarrage."""
        for extra in ({}, {"nginx": True, "domains": ["example.test"]}):
            with self.subTest(**extra):
                cfg = P.DeployConfig(workspace=WS, image=IMAGE, **extra)
                plan = P.plan_deploy(cfg, make_facts())
                args = self.odoo_args(plan)
                self.assertIn("--no-database-list", args)
                self.assertIn("--database=erplibre_demo", args)
                # La base créée ne reçoit pas les données de démonstration,
                # et l'avertissement dit l'identifiant à changer.
                self.assertIn("--without-demo=all", args)
                self.assertEqual(plan.config["db_name"], "erplibre_demo")
                (warning,) = [
                    w
                    for w in plan.warnings
                    if w.key.startswith("Odoo creates the database")
                ]
                self.assertIn("admin, password admin", warning.key)

    def test_conf_method_without_manager_names_the_database(self):
        cfg = P.DeployConfig(workspace=WS, image=IMAGE, config_method="conf")
        plan = P.plan_deploy(cfg, make_facts())
        edit = odoo_conf.ConfEdit.from_dict(
            self.steps_of(plan)["conf-edit"].action_args["edit"]
        )
        self.assertEqual(edit.set_options["db_name"], "erplibre_demo")
        self.assertEqual(edit.set_options["without_demo"], "all")

    def test_named_database_keeps_odoo_demo_default(self):
        # Une base nommée par l'opérateur n'est pas celle que le plan crée :
        # sa démo reste au défaut d'Odoo.
        cfg = P.DeployConfig(workspace=WS, image=IMAGE, db_name="prod")
        args = self.odoo_args(P.plan_deploy(cfg, make_facts()))
        self.assertIn("--database=prod", args)
        self.assertNotIn("--without-demo=all", args)

    def test_database_default_leaves_explicit_choices_alone(self):
        facts = make_facts()
        named = P.plan_deploy(docker_cfg(db_name="production"), facts)
        self.assertIn("--database=production", self.odoo_args(named))
        manager = P.plan_deploy(
            docker_cfg(
                config_method="conf",
                list_db=True,
                bind="127.0.0.1",
                admin_passwd=Secret("mot-de-passe-invente"),
            ),
            facts,
        )
        self.assertIsNone(manager.config["db_name"])
        filtered = P.plan_deploy(docker_cfg(dbfilter="^demo$"), facts)
        self.assertNotIn("--database=", self.odoo_args(filtered))
        # Un redéploiement garde les bases déjà présentes : aucun nom
        # n'est imposé à un workspace existant.
        again = P.plan_deploy(docker_cfg(), facts, record=record())
        self.assertNotIn("--database=", self.odoo_args(again))

    def test_redeploy_keeps_the_database_the_workspace_names(self):
        """Un premier déploiement arrêté après l'écriture du marqueur (pull,
        seed ou up en échec) laisse un enregistrement : la reprise garde la
        base nommée et sa démo désactivée, sans quoi Odoo démarrerait sur
        un PostgreSQL vide, gestionnaire masqué."""
        facts = make_facts()
        rec = record(db_name="erplibre_demo", without_demo=True)
        args = self.odoo_args(P.plan_deploy(docker_cfg(), facts, record=rec))
        self.assertIn("--database=erplibre_demo", args)
        self.assertIn("--without-demo=all", args)
        # Un nom donné par l'opérateur l'emporte sur celui du workspace.
        named = P.plan_deploy(
            docker_cfg(db_name="production"), facts, record=rec
        )
        self.assertIn("--database=production", self.odoo_args(named))

    def test_docker_into_a_git_workspace_is_refused(self):
        """Les ports du workspace git sont les siens : sans ce refus, le
        plan réécrirait son docker-compose.yml et son marqueur avant que
        compose up n'échoue sur les ports pris."""
        git_record = record(
            mode="git",
            compose_managed=None,
            config_method=None,
            compose_project=None,
            run_mode="systemd",
            service={"unit": "erplibre_demo", "scope": "system"},
        )
        facts = make_facts(listening=[22, 8069, 8072])
        with self.assertRaises(ValidationError) as ctx:
            P.plan_deploy(docker_cfg(), facts, record=git_record)
        self.assertIn("is already a", ctx.exception.key)
        self.assertEqual(ctx.exception.params["mode"], "git")

    def test_git_into_a_docker_workspace_is_refused(self):
        cfg = git_cfg(workspace=WS)
        with self.assertRaises(ValidationError) as ctx:
            P.plan_deploy(cfg, make_facts(), record=record())
        self.assertIn("is already a", ctx.exception.key)
        self.assertEqual(ctx.exception.params["mode"], "docker")

    def test_local_build_runs_with_engine_sudo(self):
        facts = make_facts(docker_without_sudo=False)
        cfg = docker_cfg(build_local=True, image=None)
        steps = self.steps_of(P.plan_deploy(cfg, facts))
        self.assertTrue(steps["compose-up"].needs_sudo)
        self.assertTrue(steps["docker-build"].needs_sudo)
        self.assertNotIn("sudo", steps["docker-build"].argv)
        # La vérification par grep et le nom de l'image ne parlent pas au
        # moteur : ils restent sans sudo.
        self.assertFalse(steps["docker-build-check"].needs_sudo)

    def test_local_build_talks_to_docker_host(self):
        sock = "unix:///run/user/1000/docker.sock"
        facts = make_facts(docker_host=sock)
        cfg = docker_cfg(build_local=True, image=None)
        steps = self.steps_of(P.plan_deploy(cfg, facts))
        self.assertEqual(steps["docker-build"].env, {"DOCKER_HOST": sock})
        self.assertFalse(steps["docker-build"].needs_sudo)
        plain = self.steps_of(P.plan_deploy(cfg, make_facts()))
        self.assertEqual(plain["docker-build"].env, {})


if __name__ == "__main__":
    unittest.main()
