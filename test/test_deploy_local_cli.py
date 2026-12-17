#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Ligne de commande `python3 -m script.deploy_local`.

`main()` reçoit un exécuteur factice (aucune commande lancée), un
environnement en dict (les secrets doivent en être RETIRÉS) et des flux
en mémoire. La découverte des workspaces est remplacée par des mocks.
"""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from script.deploy_local import __main__ as cli
from script.deploy_local import (
    common,
    dockerhub,
    fail2ban,
    firewall,
    workspace,
)
from script.deploy_local import plan as P
from script.deploy_local import runner as R
from script.deploy_local.common import Secret

TOKEN = "jeton-invente-0123456789"
PASSWD = "mot-de-passe-invente-42"
WS = "/home/exemple/erplibre_demo"
IMAGE = "docker.io/technolibre/erplibre:1.8.0_odoo_18.0_abc1234"


def make_facts():
    facts = common.HostFacts(
        user="exemple",
        home="/home/exemple",
        cpu_count=4,
        ram_mb=8192,
        commands={"nginx": True, "certbot": True, "systemctl": True},
        listening=[22],
        compose_cmd=["docker", "compose"],
        docker_without_sudo=True,
        nginx_layout="confd",
        certbot_plugins=["nginx", "dns-cloudflare"],
    )
    for key, value in {
        "container_runtime": "docker",
        "container_cmd": ["docker"],
        "certbot_timer": "certbot.timer",
        "arch": "amd64",
        "postgresql_unit": True,
    }.items():
        setattr(facts, key, value)
    return facts


class FakeRunner(R.LocalRunner):
    """Un exécuteur local qui n'exécute rien : `apply` enregistre."""

    def __init__(self, rc=0, ready=True):
        super().__init__(sudo_mode="cached")
        self._facts = make_facts()
        self.applied = []
        self.rc = rc
        self.ready = ready

    def _spawn(self, *a, **kw):
        raise AssertionError("no command may run in CLI tests")

    def sudo_ready(self):
        return self.ready

    def apply(self, plan, *, secrets=None, on_event=None):
        self.applied.append((plan, dict(secrets or {})))
        results = []
        for step in plan.steps:
            if on_event:
                on_event(
                    {
                        "type": "start",
                        "step": step.id,
                        "display": step.display(),
                    }
                )
            results.append(R.StepResult(step.id, self.rc, "", 0.0))
            if self.rc and step.check:
                break
        return results


class Tty(io.StringIO):
    def isatty(self):
        return True


def a_record(**kw):
    values = dict(
        path=WS,
        mode="docker",
        odoo_version="18.0",
        image=IMAGE,
        config_method="compose",
        compose_project="erplibre_demo",
        compose_managed=True,
        ports={"http": 8069, "longpolling": 8072, "xmlrpcs": None},
    )
    values.update(kw)
    return workspace.WorkspaceRecord(**values)


class CliCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.runner = FakeRunner()
        self.environ = {"HOME": "/home/exemple"}
        self.calls = []
        patches = [
            mock.patch.object(
                workspace.Probe, "from_runner", return_value=mock.Mock()
            ),
            mock.patch.object(workspace, "discover", return_value=[]),
            mock.patch.object(workspace, "index_nginx", return_value=[]),
            mock.patch.object(cli, "_inspect_existing", return_value=None),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def config(self, **data):
        data.setdefault("workspace", WS)
        path = os.path.join(self.dir, "config.json")
        with open(path, "w") as handle:
            json.dump(data, handle)
        return path

    def main(self, *argv, stdin=None):
        out, err = io.StringIO(), io.StringIO()
        rc = cli.main(
            list(argv),
            environ=self.environ,
            stdin=stdin or io.StringIO(),
            stdout=out,
            stderr=err,
            runner_factory=lambda args: self.runner,
            call=self.calls.append,
        )
        return rc, out.getvalue(), err.getvalue()


class TestReadCommands(CliCase):
    def test_facts_json(self):
        rc, out, _ = self.main("--json", "facts")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["user"], "exemple")

    def test_tune_worked_example(self):
        rc, out, _ = self.main(
            "--json", "tune", "--users", "60", "--cpu", "4", "--ram-mb", "8192"
        )
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["workers"], 7)
        self.assertEqual(data["queue_job"]["channels"], "root:4")

    def test_global_flags_after_the_command(self):
        rc, out, _ = self.main(
            "tune", "--users", "60", "--cpu", "4", "--ram-mb", "8192", "--json"
        )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["workers"], 7)
        # Donné avant la commande, le drapeau n'est pas effacé par elle.
        args = cli.build_parser().parse_args(["--json", "--dry-run", "facts"])
        self.assertTrue(args.json)
        self.assertTrue(args.dry_run)

    def test_tune_prefills_from_facts_text(self):
        rc, out, _ = self.main("tune", "--users", "5")
        self.assertEqual(rc, 0)
        self.assertIn("workers = ", out)

    def test_tags_offline_exit_4(self):
        err = dockerhub.DockerHubError(
            "Docker Hub unreachable: {reason}", reason="offline"
        )
        with mock.patch.object(dockerhub, "list_tags", side_effect=err):
            rc, out, _ = self.main("--json", "tags")
        self.assertEqual(rc, 4)
        self.assertEqual(
            json.loads(out)["key"], "Docker Hub unreachable: {reason}"
        )

    def test_tags_listing(self):
        tags = [
            dockerhub.Tag(
                "1.8.0_odoo_18.0_abc1234",
                "2026-01-01T00:00:00Z",
                300 * 1024 * 1024,
                ["arm64"],
            )
        ]
        with mock.patch.object(dockerhub, "list_tags", return_value=tags):
            rc, out, _ = self.main("tags", "--odoo", "18.0")
        self.assertEqual(rc, 0)
        self.assertIn("1.8.0_odoo_18.0_abc1234", out)
        self.assertIn("(other arch)", out)

    def test_workspaces_and_workspace(self):
        with mock.patch.object(
            workspace, "discover", return_value=[a_record()]
        ):
            rc, out, _ = self.main("workspaces", "--root", "/home/exemple")
        self.assertEqual(rc, 0)
        self.assertIn(WS, out)
        with mock.patch.object(
            workspace, "inspect", return_value=a_record()
        ) as m:
            rc, out, _ = self.main("--json", "workspace", "~/erplibre_demo")
        self.assertEqual(json.loads(out)["path"], WS)
        self.assertEqual(m.call_args[0][0], WS)

    def test_default_runner(self):
        args = cli.build_parser().parse_args(
            [
                "--ssh-host",
                "exemple@203.0.113.10",
                "--ssh-port",
                "2222",
                "facts",
            ]
        )
        runner = cli.default_runner(args)
        # close() lancerait « ssh -O exit » : un faux processus le remplace.
        runner._popen = mock.Mock(
            return_value=mock.Mock(wait=lambda timeout=None: 0)
        )
        self.addCleanup(runner.close)
        self.assertIsInstance(runner, R.SshRunner)
        self.assertEqual(
            (runner.user, runner.host, runner.port),
            ("exemple", "203.0.113.10", 2222),
        )
        self.assertIsNone(runner.sudo_mode)
        alias = cli.default_runner(
            cli.build_parser().parse_args(
                ["--ssh-host", "vm_demo", "--ssh-config", "facts"]
            )
        )
        alias._popen = runner._popen
        self.addCleanup(alias.close)
        self.assertEqual(
            (alias.user, alias.host, alias.port), (None, "vm_demo", None)
        )
        local = cli.default_runner(cli.build_parser().parse_args(["facts"]))
        self.assertIsInstance(local, R.LocalRunner)
        self.assertEqual(local.sudo_mode, "cached")

    def test_usage_error_is_2(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                self.main()
        self.assertEqual(ctx.exception.code, 2)


class TestPlanAndApply(CliCase):
    def test_plan_pops_admin_password_and_hides_it(self):
        self.environ["EL_DEPLOY_ADMIN_PASSWD"] = PASSWD
        path = self.config(
            image=IMAGE, config_method="conf", list_db=True, bind="127.0.0.1"
        )
        rc, out, err = self.main("plan", "deploy", "--config", path)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("EL_DEPLOY_ADMIN_PASSWD", self.environ)
        self.assertNotIn(PASSWD, out)
        self.assertIn(
            "conf-edit",
            json.dumps(
                self.main("--json", "plan", "deploy", "--config", path)[1]
            ),
        )
        self.assertIn("[1] Create the workspace", out)
        self.assertEqual(self.runner.applied, [])

    def test_validation_error_text_and_json(self):
        path = self.config(image=IMAGE, list_db=True)
        rc, _out, err = self.main("plan", "deploy", "--config", path)
        self.assertEqual(rc, 2)
        self.assertIn("Error: The database manager would be reachable", err)
        rc, out, _ = self.main("--json", "plan", "deploy", "--config", path)
        self.assertEqual(json.loads(out)["error"], "ValidationError")

    def test_apply_refuses_without_terminal_or_yes(self):
        path = self.config(image=IMAGE, list_db=False)
        rc, _out, err = self.main("apply", "deploy", "--config", path)
        self.assertEqual(rc, 2)
        self.assertIn("--yes", err)
        self.assertEqual(self.runner.applied, [])

    def test_apply_yes_and_failure_code(self):
        path = self.config(image=IMAGE, list_db=False)
        rc, out, _ = self.main("--yes", "apply", "deploy", "--config", path)
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.runner.applied), 1)
        self.assertIn("-> $ mkdir -p", out)
        self.runner = FakeRunner(rc=1)
        rc, _out, _ = self.main("--yes", "apply", "deploy", "--config", path)
        self.assertEqual(rc, 1)

    def test_tty_confirmation(self):
        path = self.config(image=IMAGE, list_db=False)
        rc, out, _ = self.main(
            "apply", "deploy", "--config", path, stdin=Tty("n\n")
        )
        self.assertEqual((rc, self.runner.applied), (0, []))
        self.assertIn("Run this plan? [y/N]", out)
        rc, _out, _ = self.main(
            "apply", "deploy", "--config", path, stdin=Tty("y\n")
        )
        self.assertEqual(len(self.runner.applied), 1)

    def test_sudo_validated_on_terminal_first(self):
        self.runner = FakeRunner(ready=False)
        path = self.config(
            image=IMAGE, list_db=False, nginx=True, domains=["example.test"]
        )
        self.main("apply", "nginx", "--config", path, stdin=Tty("y\n"))
        self.assertEqual(self.calls, [["sudo", "-v"]])
        self.assertEqual(len(self.runner.applied), 1)

    def test_sudo_absent_ne_fait_pas_planter_la_cli(self):
        """Sans le paquet sudo, `sudo -v` lève FileNotFoundError : le plan
        part quand même, et ses étapes sudo rapportent leur propre échec."""
        self.runner = FakeRunner(ready=False)
        path = self.config(
            image=IMAGE, list_db=False, nginx=True, domains=["example.test"]
        )

        def sans_sudo(argv):
            raise FileNotFoundError(argv[0])

        rc = cli.main(
            ["apply", "nginx", "--config", path],
            environ=self.environ,
            stdin=Tty("y\n"),
            stdout=io.StringIO(),
            stderr=io.StringIO(),
            runner_factory=lambda args: self.runner,
            call=sans_sudo,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.runner.applied), 1)

    def test_root_local_ne_demande_pas_sudo(self):
        """root n'a besoin d'aucun ticket : ni `sudo -n true`, ni `sudo -v`."""

        class RootRunner(FakeRunner):
            sudo_ready = R.LocalRunner.sudo_ready

        self.runner = RootRunner()
        path = self.config(
            image=IMAGE, list_db=False, nginx=True, domains=["example.test"]
        )
        with mock.patch.object(R.os, "geteuid", return_value=0):
            self.main("apply", "nginx", "--config", path, stdin=Tty("y\n"))
        self.assertEqual(self.calls, [])
        self.assertEqual(len(self.runner.applied), 1)

    def test_apply_plan_file_pops_secrets(self):
        built = P.Plan(
            title="t",
            target="local",
            steps=[
                P.Step(
                    id="a", description="d", argv=["tool"], stdin=Secret(TOKEN)
                )
            ],
        )
        text, values = built.to_json()
        path = os.path.join(self.dir, "plan.json")
        with open(path, "w") as handle:
            handle.write(text)
        self.environ.update(values)
        rc, out, _ = self.main("--yes", "apply", "--plan", path)
        self.assertEqual(rc, 0)
        self.assertNotIn("EL_DEPLOY_SECRET_1", self.environ)
        applied = self.runner.applied[0][0]
        self.assertEqual(applied.steps[0].stdin.reveal(), TOKEN)
        self.assertNotIn(TOKEN, out)

    def test_apply_plan_file_target_mismatch(self):
        built = P.Plan(
            title="t",
            target="ssh:exemple@203.0.113.10",
            steps=[P.Step(id="a", description="d", argv=["x"])],
        )
        path = os.path.join(self.dir, "plan.json")
        with open(path, "w") as handle:
            handle.write(built.to_json()[0])
        rc, _out, err = self.main("--yes", "apply", "--plan", path)
        self.assertEqual(rc, 2)
        self.assertIn("targets", err)

    def test_dns_token_from_environment(self):
        self.environ["EL_DEPLOY_CF_TOKEN"] = TOKEN
        path = self.config(
            domains=["example.test"],
            dns_ipv4="203.0.113.10",
            cloudflare={"source": "ini"},
        )
        rc, out, err = self.main("--yes", "apply", "dns", "--config", path)
        self.assertEqual(rc, 0, err)
        plan, secrets = self.runner.applied[0]
        self.assertEqual(secrets["cloudflare"].reveal(), TOKEN)
        self.assertNotIn("EL_DEPLOY_CF_TOKEN", self.environ)
        self.assertNotIn(TOKEN, out)

    def test_ini_read_takes_the_sudo_ticket_first(self):
        """Source ini sans EL_DEPLOY_CF_TOKEN : en mode « cached », le .ini
        root se lit par `sudo -n cat`, qui n'aboutit qu'avec un ticket ;
        `sudo -v` le prend au terminal AVANT la lecture."""
        self.runner = FakeRunner(ready=False)
        lectures = []

        def read_file(path, sudo=False):
            lectures.append((path, sudo, list(self.calls)))
            if ["sudo", "-v"] not in self.calls:
                return None
            return "dns_cloudflare_api_token = %s\n" % TOKEN

        self.runner.read_file = read_file
        path = self.config(
            domains=["example.test"],
            dns_ipv4="203.0.113.10",
            cloudflare={"source": "ini"},
        )
        rc, out, err = self.main(
            "apply", "dns", "--config", path, stdin=Tty("y\n")
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(lectures[0][2], [["sudo", "-v"]])
        self.assertTrue(lectures[0][1])
        secrets = self.runner.applied[0][1]
        self.assertEqual(secrets["cloudflare"].reveal(), TOKEN)
        self.assertNotIn(TOKEN, out + err)

    def test_ini_read_with_a_ticket_asks_nothing(self):
        """Un ticket déjà valide (ou NOPASSWD) : aucun `sudo -v`."""
        self.runner.read_file = (
            lambda path, sudo=False: "dns_cloudflare_api_token = %s\n" % TOKEN
        )
        path = self.config(
            domains=["example.test"],
            dns_ipv4="203.0.113.10",
            cloudflare={"source": "ini"},
        )
        rc, _out, err = self.main(
            "apply", "dns", "--config", path, stdin=Tty("y\n")
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.calls, [])

    def test_env_token_writes_the_ini_of_the_ini_source(self):
        """Source ini et EL_DEPLOY_CF_TOKEN : le plan écrit le .ini (comme
        un jeton tapé dans l'assistant) au lieu de seulement le vérifier,
        sans que le jeton paraisse dans le plan affiché ni sa config."""
        path = self.config(
            image=IMAGE,
            list_db=False,
            nginx=True,
            domains=["*.example.test"],
            ssl_mode="certbot_dns",
            cloudflare={"source": "ini"},
        )
        for kind in ("ssl", "deploy"):
            # chaque invocation retire la variable de l'environnement
            self.environ["EL_DEPLOY_CF_TOKEN"] = TOKEN
            self.runner.applied = []
            rc, out, err = self.main("--yes", "apply", kind, "--config", path)
            self.assertEqual(rc, 0, err)
            plan = self.runner.applied[0][0]
            ids = [s.id for s in plan.all_steps()]
            self.assertIn("cf-ini-write", ids, kind)
            self.assertNotIn("cf-ini-check", ids, kind)
            text, _values = plan.to_json()
            self.assertNotIn(TOKEN, out + err + text)
            self.assertNotIn(TOKEN, json.dumps(plan.config))
        self.environ["EL_DEPLOY_CF_TOKEN"] = TOKEN
        rc, out, err = self.main(
            "--json", "plan", "deploy", "--config", path
        )
        self.assertEqual(rc, 0, err)
        self.assertNotIn(TOKEN, out + err)

    def test_ini_source_without_env_token_checks_the_ini(self):
        path = self.config(
            image=IMAGE,
            list_db=False,
            nginx=True,
            domains=["*.example.test"],
            ssl_mode="certbot_dns",
            cloudflare={"source": "ini"},
        )
        rc, _out, err = self.main("--yes", "apply", "ssl", "--config", path)
        self.assertEqual(rc, 0, err)
        ids = [s.id for s in self.runner.applied[0][0].all_steps()]
        self.assertIn("cf-ini-check", ids)
        self.assertNotIn("cf-ini-write", ids)

    def test_env_source_pops_named_variable(self):
        self.environ["MON_JETON_CF"] = TOKEN
        path = self.config(
            image=IMAGE,
            list_db=False,
            nginx=True,
            domains=["*.example.test"],
            ssl_mode="certbot_dns",
            cloudflare={"source": "env", "env_var": "MON_JETON_CF"},
        )
        rc, out, err = self.main("--yes", "apply", "ssl", "--config", path)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("MON_JETON_CF", self.environ)
        plan = self.runner.applied[0][0]
        self.assertIn("cf-ini-write", [s.id for s in plan.steps])
        self.assertNotIn(TOKEN, out)

    def test_dry_run_needs_no_confirmation(self):
        path = self.config(image=IMAGE, list_db=False)
        self.runner.dry_run = True
        rc, _out, _ = self.main(
            "--dry-run", "apply", "deploy", "--config", path
        )
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.runner.applied), 1)

    def test_apply_needs_kind_or_plan(self):
        rc, _out, err = self.main("--yes", "apply")
        self.assertEqual(rc, 2)


class TestShortcuts(CliCase):
    def test_service_status_runs_without_confirmation(self):
        with mock.patch.object(workspace, "inspect", return_value=a_record()):
            rc, out, err = self.main("service", "status", WS)
        self.assertEqual(rc, 0, err)
        plan = self.runner.applied[0][0]
        self.assertEqual(plan.steps[0].argv[-2:], ["ps", "--all"])

    def test_service_stop_needs_confirmation(self):
        with mock.patch.object(workspace, "inspect", return_value=a_record()):
            rc, _out, _ = self.main("service", "stop", WS)
        self.assertEqual(rc, 2)

    def test_ports(self):
        with mock.patch.object(workspace, "inspect", return_value=a_record()):
            rc, _out, err = self.main(
                "--yes", "ports", WS, "--http", "8169", "--longpolling", "8172"
            )
        self.assertEqual(rc, 0, err)
        plan = self.runner.applied[0][0]
        self.assertEqual(
            [s.id for s in plan.steps], ["env-update", "compose-up"]
        )

    def test_shortcut_refuses_a_foreign_directory(self):
        foreign = a_record(mode="unknown")
        for argv in (
            ("--yes", "ports", WS, "--http", "8169", "--longpolling", "8172"),
            ("--yes", "service", "stop", WS),
        ):
            with mock.patch.object(workspace, "inspect", return_value=foreign):
                rc, _out, err = self.main(*argv)
            self.assertEqual(rc, 2)
            self.assertIn("Not an ERPLibre workspace", err)
        self.assertEqual(self.runner.applied, [])

    def test_renew(self):
        rc, _out, err = self.main(
            "--yes", "renew", "--cert-name", "example.test", "--dry-run-cert"
        )
        self.assertEqual(rc, 0, err)
        argv = self.runner.applied[0][0].steps[0].argv
        self.assertIn("--dry-run", argv)

    def test_configure_only_changes_given_keys(self):
        path = self.config(dbfilter="^%d$")
        with mock.patch.object(
            cli, "_inspect_existing", return_value=a_record()
        ):
            rc, out, err = self.main("plan", "configure", "--config", path)
        self.assertEqual(rc, 0, err)
        self.assertIn("env.update", out)
        self.assertNotIn("ERPLIBRE_HTTP_PORT", out)


FW_PROBE = """\
priv=1
ufw=1
ufw_version=0.36.2
ufw_enabled=0
ufw_active=0
ufw_default_in=DROP
nft=1
systemd_run=1
sshd_t_port=22
rollback_armed={armed}
ssh_connection=192.0.2.10 50022 198.51.100.7 22
"""


def a_security(armed=0):
    return workspace.HostSecurity(
        firewall=firewall.parse_probe(FW_PROBE.format(armed=armed)),
        fail2ban=fail2ban.Fail2banFacts(
            privileged=True,
            installed=True,
            version="1.0.2",
            running=False,
            journal=True,
            systemd_module=True,
        ),
    )


class TestSecurityCommands(CliCase):
    def setUp(self):
        super().setUp()
        self.security = a_security()
        patcher = mock.patch.object(
            workspace, "host_security", side_effect=self.read_security
        )
        self.host_security = patcher.start()
        self.addCleanup(patcher.stop)

    def read_security(self, runner, records, facts, privileged=False):
        return self.security

    def test_firewall_plan_dry_run(self):
        rc, out, err = self.main("--dry-run", "firewall", "plan")
        self.assertEqual(0, rc, err)
        self.assertIn("Configure the firewall", out)
        self.assertIn("Arm the SSH guard (5 min)", out)
        self.assertIn("[in the terminal]", out)
        self.assertTrue(self.host_security.call_args.kwargs["privileged"])
        self.assertEqual([], self.runner.applied)

    def test_firewall_flags_override_the_config_file(self):
        path = self.config(
            firewall={"ssh_allow": ["203.0.113.0/24"], "web": True}
        )
        args = cli.build_parser().parse_args(
            [
                "firewall",
                "plan",
                "--config",
                path,
                "--ssh-allow",
                "192.0.2.0/24",
                "--ssh-allow",
                "192.0.2.7",
                "--web",
                "auto",
                "--no-guard",
                "--guard-minutes",
                "12",
                "--ssh-port",
                "2222",
            ]
        )
        fake = mock.Mock(args=args, config_data=cli._read_json(path))
        cfg = cli.firewall_config(fake)
        self.assertEqual(["192.0.2.0/24"], cfg.ssh_allow)
        self.assertIsNone(cfg.web)
        self.assertFalse(cfg.ssh_guard)
        self.assertEqual(12, cfg.guard_minutes)
        self.assertEqual([2222], cfg.ssh_ports)

    def test_fail2ban_flags(self):
        path = self.config(fail2ban={"maxretry": 3, "nginx": False})
        args = cli.build_parser().parse_args(
            [
                "fail2ban",
                "plan",
                "--config",
                path,
                "--behind-cdn",
                "--bantime",
                "7200",
                "--no-recidive",
                "--ignore-ip",
                "198.51.100.0/24",
            ]
        )
        fake = mock.Mock(args=args, config_data=cli._read_json(path))
        cfg = cli.fail2ban_config(fake)
        self.assertTrue(cfg.behind_cdn)
        self.assertEqual(3, cfg.maxretry)
        self.assertEqual(7200, cfg.bantime)
        self.assertFalse(cfg.nginx or cfg.recidive)
        self.assertEqual(["198.51.100.0/24"], cfg.ignore_ips)

    def test_plan_kind_firewall_reads_the_object(self):
        path = self.config(firewall={"backend": "ufw"})
        rc, out, err = self.main("plan", "firewall", "--config", path)
        self.assertEqual(0, rc, err)
        self.assertIn("Synchronise the ERPLibre ufw rules", out)

    def test_firewall_rollback(self):
        rc, _out, err = self.main("firewall", "rollback", "--yes")
        self.assertEqual(2, rc)
        self.assertIn("No SSH guard is pending", err)
        self.security = a_security(armed=1)
        rc, _out, err = self.main("firewall", "rollback", "--yes")
        self.assertEqual(0, rc, err)
        plan, _secrets = self.runner.applied[-1]
        self.assertEqual("fw-guard-fire", plan.steps[0].id)

    def test_apply_sets_the_operator_question(self):
        rc, _out, err = self.main("firewall", "apply", stdin=Tty("y\ny\n"))
        self.assertEqual(0, rc, err)
        self.assertTrue(callable(self.runner.confirm))
        rc, _out, err = self.main("firewall", "apply", "--yes")
        self.assertIsNone(self.runner.confirm)

    def test_fail2ban_unban(self):
        rc, _out, err = self.main("fail2ban", "unban", "--yes")
        self.assertEqual(2, rc)
        self.assertIn("The IP address to unban is required", err)
        rc, _out, err = self.main(
            "fail2ban", "unban", "203.0.113.9", "--jail", "sshd", "--yes"
        )
        self.assertEqual(0, rc, err)
        plan, _secrets = self.runner.applied[-1]
        self.assertEqual(
            ["fail2ban-client", "set", "sshd", "unbanip", "203.0.113.9"],
            plan.steps[0].argv,
        )

    def test_fail2ban_plan_and_status(self):
        rc, out, err = self.main("fail2ban", "plan", "--behind-cdn")
        self.assertEqual(0, rc, err)
        self.assertIn("Configure fail2ban", out)
        with mock.patch.object(
            fail2ban, "gather", return_value=self.security.fail2ban
        ) as gather:
            rc, out, _err = self.main("--json", "fail2ban", "status")
        self.assertTrue(gather.call_args.kwargs["privileged"])
        data = json.loads(out)
        self.assertTrue(data["fail2ban"]["installed"])
        self.assertEqual("fail2ban: stopped", data["lines"][0]["key"])

    def test_firewall_status_text(self):
        fw = firewall.parse_probe(
            FW_PROBE.format(armed=1) + "fw_status=Status: inactive\n"
        )
        with mock.patch.object(firewall, "gather", return_value=fw):
            rc, out, _err = self.main("firewall", "status")
        self.assertEqual(0, rc)
        self.assertIn("An SSH guard rollback is pending", out)
        self.assertIn("    Status: inactive", out)

    def test_deploy_with_firewall_reads_security_with_sudo(self):
        path = self.config(
            mode="git",
            run_mode="foreground",
            list_db=False,
            install=False,
            firewall={},
        )
        rc, out, err = self.main("plan", "deploy", "--config", path)
        self.assertEqual(0, rc, err)
        self.assertTrue(self.host_security.call_args.kwargs["privileged"])
        self.assertIn("Record the firewall state", out)

    def test_workspaces_security(self):
        workspace.discover.return_value = [a_record()]
        rc, out, _err = self.main("workspaces", "--security", "--no-live")
        self.assertEqual(0, rc)
        self.assertIn("Firewall: ufw, inactive", out)
        self.assertFalse(self.host_security.call_args.kwargs["privileged"])
        rc, out, _err = self.main(
            "--json", "workspaces", "--security", "--no-live"
        )
        data = json.loads(out)
        self.assertEqual(WS, data["workspaces"][0]["path"])
        self.assertIn("lines", data["security"])


class TestRootsAndForget(TestSecurityCommands):
    """--root et --depth atteignent la découverte ; --forget la config."""

    def test_root_and_depth_reach_discover(self):
        rc, _out, err = self.main(
            "firewall", "plan", "--root", "~/git/erplibre*", "--depth", "2"
        )
        self.assertEqual(0, rc, err)
        kwargs = workspace.discover.call_args.kwargs
        self.assertEqual(["~/git/erplibre*"], kwargs["roots"])
        self.assertEqual(2, kwargs["depth"])
        # Cible locale : le checkout qui fait tourner le moteur est exclu.
        self.assertEqual([os.path.realpath(P.ENGINE_ROOT)], kwargs["exclude"])
        rc, _out, err = self.main("fail2ban", "plan")
        self.assertEqual(0, rc, err)
        kwargs = workspace.discover.call_args.kwargs
        self.assertIsNone(kwargs["roots"])
        self.assertEqual(1, kwargs["depth"])

    def test_every_discovering_command_takes_roots(self):
        parser = cli.build_parser()
        for argv in (
            ["plan", "deploy"],
            ["apply", "deploy"],
            ["firewall", "plan"],
            ["fail2ban", "plan"],
            ["ports", WS, "--http", "8069", "--longpolling", "8072"],
            ["probe"],
        ):
            args = parser.parse_args(argv + ["--root", "/srv", "--depth", "3"])
            self.assertEqual((["/srv"], 3), (args.root, args.depth))
        # check-external ne découvre rien : --root y serait ignoré.
        with (
            self.assertRaises(SystemExit),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            parser.parse_args(["check-external", "--root", "/srv"])
        # `workspaces` garde ses propres options, sans conflit.
        args = parser.parse_args(["workspaces", "--root", "/srv"])
        self.assertEqual(["/srv"], args.root)

    def test_forget_reaches_the_configs(self):
        parser = cli.build_parser()
        args = parser.parse_args(
            ["firewall", "plan", "--forget", WS, "--forget", WS + "/"]
        )
        cfg = cli.firewall_config(mock.Mock(args=args, config_data=None))
        self.assertEqual([WS], cfg.forget)
        args = parser.parse_args(["fail2ban", "plan", "--forget", WS])
        cfg = cli.fail2ban_config(mock.Mock(args=args, config_data=None))
        self.assertEqual([WS], cfg.forget)
        args = parser.parse_args(["fail2ban", "plan", "--forget", "relatif"])
        with self.assertRaises(common.ValidationError):
            cli.fail2ban_config(mock.Mock(args=args, config_data=None))

    def test_workspaces_marks_unmanaged(self):
        workspace.discover.return_value = [a_record(managed=False)]
        rc, out, _err = self.main("workspaces", "--no-live")
        self.assertEqual(0, rc)
        self.assertIn("(unmanaged)", out)


# --------------------------------------------------------------------------- #
# probe et check-external : le module des sondes est remplacé à sa frontière
# --------------------------------------------------------------------------- #
class FakeReport:
    def __init__(self, worst="ok"):
        self._worst = worst
        self.target = "local"

    def by_category(self):
        return [("host", ["item"]), ("external", ["item"])]

    def lines(self, translate=None, category=None):
        return ["✅ %s.demo: oui" % (category or "all")]

    def to_dict(self):
        return {"target": self.target, "items": []}

    def worst(self, category=None):
        return self._worst


class FakeChecklist:
    def __init__(self, blocked=False):
        self.blocked = blocked

    def lines(self, translate=None):
        return ["❌ Plan" if self.blocked else "✅ Plan"]

    def to_dict(self):
        return {"blocked": self.blocked}


def fake_probe_module(report=None, checklist=None):
    report = report or FakeReport()
    module = mock.Mock()
    module.CATEGORY_LABELS = {"host": "Host", "external": "External access"}
    module.PUBLIC_IP_TIMEOUT = 10
    module.probe_host.return_value = report
    module.probe_local.return_value = report
    module.check_external.return_value = report
    module.assess.return_value = checklist or FakeChecklist()
    module.values_from_config.side_effect = lambda cfg: {
        "workspace": cfg.workspace
    }
    module.public_ip_argvs.side_effect = lambda version: [
        ["curl", "-fsS", "https://ip.example.test"],
        ["wget", "-q", "-O", "-", "https://ip.example.test"],
    ]
    return module


class FakeSshRunner(R.SshRunner):
    """Un exécuteur SSH qui ne se connecte jamais."""

    def __init__(self, answers=None):
        super().__init__(
            "hote-demo",
            user=None,
            port=None,
            sudo_mode="nopasswd",
            control_dir="/tmp/ctl-demo",
            popen=mock.Mock(side_effect=AssertionError("no ssh")),
        )
        self._facts = make_facts()
        # Les vrais faits ne relèvent jamais wget : seul curl y figure.
        self._facts.commands = {"curl": False}
        self.answers = answers or {}
        self.captured = []

    def open(self):
        pass

    def close(self):
        pass

    def capture(self, argv, **kw):
        self.captured.append((list(argv), kw))
        return self.answers.get(argv[0], (1, ""))


class TestProbeCommand(CliCase):
    def setUp(self):
        super().setUp()
        self.module = fake_probe_module()
        patcher = mock.patch.object(
            cli, "_probe_module", return_value=self.module
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_text_output_and_calls(self):
        self.environ["EL_DEPLOY_CF_TOKEN"] = TOKEN
        rc, out, err = self.main(
            "probe",
            "--workspace",
            "~/erplibre_demo",
            "--branch",
            "18.0_s390x",
            "--domain",
            "erp.example.test",
        )
        self.assertEqual(0, rc, err)
        self.assertNotIn("EL_DEPLOY_CF_TOKEN", self.environ)
        self.assertIn("Host\n    ✅ host.demo: oui", out)
        self.assertIn("External access", out)
        host = self.module.probe_host.call_args
        self.assertIs(self.runner, host.args[0])
        self.assertEqual("~/erplibre_demo", host.kwargs["workspace"])
        self.assertIsNone(host.kwargs["cf_ini"])
        self.assertTrue(callable(host.kwargs["progress"]))
        local = self.module.probe_local.call_args.kwargs
        self.assertEqual(P.DEFAULT_GIT_URL, local["git_url"])
        self.assertEqual("18.0_s390x", local["branch"])
        self.assertEqual("amd64", local["arch"])
        self.assertEqual(TOKEN, local["token"].reveal())
        self.assertEqual("env:EL_DEPLOY_CF_TOKEN", local["token_source"])
        self.assertEqual(["erp.example.test"], local["domains"])
        self.module.assess.assert_not_called()

    def test_no_local_and_json(self):
        self.environ["EL_DEPLOY_CF_TOKEN"] = TOKEN
        rc, out, err = self.main("--json", "probe", "--no-local")
        self.assertEqual(0, rc, err)
        self.module.probe_local.assert_not_called()
        self.assertIsNone(self.module.probe_host.call_args.kwargs["progress"])
        data = json.loads(out)
        self.assertEqual({"report", "checklist"}, set(data))
        self.assertIsNone(data["checklist"])
        self.assertNotIn(TOKEN, out + err)

    def test_config_assessed_and_blocked(self):
        self.module.assess.return_value = FakeChecklist(blocked=True)
        path = self.config(
            mode="git",
            git_branch="18.0_s390x",
            domains=["erp.example.test"],
            nginx=True,
            cloudflare={"source": "ini", "ini_path": "/root/cf-demo.ini"},
        )
        tags = [dockerhub.Tag("1.8.0_odoo_18.0_abc1234", None, 0, ["amd64"])]
        with mock.patch.object(
            dockerhub, "list_tags_safe", return_value=(tags, None)
        ):
            rc, out, err = self.main(
                "probe", "--config", path, "--root", "~/git/erplibre*"
            )
        self.assertEqual(1, rc, err)
        self.assertIn("❌ Plan", out)
        host = self.module.probe_host.call_args.kwargs
        self.assertEqual(WS, host["workspace"])
        self.assertEqual("/root/cf-demo.ini", host["cf_ini"])
        local = self.module.probe_local.call_args.kwargs
        self.assertEqual("18.0_s390x", local["branch"])
        self.assertEqual(["erp.example.test"], local["domains"])
        assess = self.module.assess.call_args
        self.assertEqual({"workspace": WS}, assess.args[0])
        self.assertEqual(["~/git/erplibre*"], assess.kwargs["roots"])
        self.assertEqual(1, len(assess.kwargs["tags"]))
        self.assertIs(self.runner._facts, assess.kwargs["facts"])

    def test_config_default_roots_and_no_tags_offline(self):
        path = self.config(mode="git")
        rc, _out, err = self.main("probe", "--config", path, "--no-local")
        self.assertEqual(0, rc, err)
        kwargs = self.module.assess.call_args.kwargs
        self.assertEqual(list(workspace.DEFAULT_ROOT_GLOBS), kwargs["roots"])
        self.assertIsNone(kwargs["tags"])


class TestCheckExternal(CliCase):
    def setUp(self):
        super().setUp()
        self.module = fake_probe_module()
        patcher = mock.patch.object(
            cli, "_probe_module", return_value=self.module
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_nothing_to_check(self):
        rc, _out, err = self.main("check-external")
        self.assertEqual(2, rc)
        self.assertIn("Nothing to check: give a domain or a workspace", err)
        self.module.check_external.assert_not_called()

    def test_local_target_checks_its_own_public_address(self):
        with mock.patch.object(
            cli.dns_record, "public_ip", return_value="198.51.100.7"
        ):
            rc, out, err = self.main(
                "check-external", "--domain", "erp.example.test"
            )
        self.assertEqual(0, rc, err)
        call = self.module.check_external.call_args
        self.assertEqual("198.51.100.7", call.args[0])
        self.assertTrue(call.kwargs["from_target"])
        self.assertEqual(["erp.example.test"], call.kwargs["domains"])
        self.module.local_ssh_port.assert_called_once_with(self.runner._facts)
        self.assertIs(
            self.module.local_ssh_port.return_value, call.kwargs["ssh_port"]
        )

    def test_without_nginx_odoo_ports_are_not_expected_closed(self):
        """Sans nginx, le pare-feu ouvre les ports Odoo exprès."""
        with mock.patch.object(
            workspace,
            "inspect",
            return_value=a_record(domains=["erp.example.test"]),
        ):
            rc, _out, err = self.main(
                "check-external",
                "--workspace",
                WS,
                "--address",
                "203.0.113.10",
            )
        self.assertEqual(0, rc, err)
        call = self.module.check_external.call_args
        self.assertEqual([], call.kwargs["odoo_ports"])

    def test_address_given_and_workspace_ports(self):
        with mock.patch.object(
            workspace,
            "inspect",
            return_value=a_record(
                domains=["erp.example.test"],
                nginx=[{"file": "/etc/nginx/sites-enabled/erp-demo"}],
            ),
        ):
            rc, _out, err = self.main(
                "check-external",
                "--workspace",
                WS,
                "--address",
                "203.0.113.10",
                "--check-ssh-port",
                "2222",
            )
        self.assertEqual(0, rc, err)
        call = self.module.check_external.call_args
        self.assertEqual("203.0.113.10", call.args[0])
        self.assertFalse(call.kwargs["from_target"])
        self.assertEqual([8069, 8072], call.kwargs["odoo_ports"])
        self.assertEqual(["erp.example.test"], call.kwargs["domains"])
        self.assertEqual(2222, call.kwargs["ssh_port"])

    def test_ssh_target_and_blocking_exit(self):
        self.module.check_external.return_value = FakeReport(worst="block")
        endpoint = mock.Mock(hostname="203.0.113.10", port=2222, via=None)
        self.module.ssh_endpoint.return_value = endpoint
        item = mock.Mock()
        self.module.external_address.return_value = ("203.0.113.10", [item])
        self.runner = FakeSshRunner(answers={"wget": (0, "198.51.100.7\n")})
        with mock.patch.object(
            cli.dns_record, "public_ip", return_value="192.0.2.10"
        ):
            rc, _out, err = self.main("check-external", "--odoo-port", "8069")
        self.assertEqual(1, rc, err)
        self.module.ssh_endpoint.assert_called_once_with(
            "hote-demo", None, None
        )
        args = self.module.external_address.call_args
        self.assertEqual((endpoint, "198.51.100.7"), args.args)
        self.assertEqual("192.0.2.10", args.kwargs["local_public_ipv4"])
        # curl absent de l'hôte : wget seul a été lancé, sur l'hôte.
        self.assertEqual(["wget"], [a[0][0] for a in self.runner.captured])
        call = self.module.check_external.call_args
        self.assertEqual([item], call.kwargs["address_items"])
        self.assertEqual(2222, call.kwargs["ssh_port"])
        self.assertFalse(call.kwargs["from_target"])
        self.assertEqual([8069], call.kwargs["odoo_ports"])


class TestProbeSeam(CliCase):
    """Le vrai module des sondes, ses fonctions qui touchent l'hôte ou le
    réseau remplacées : le rapport, la liste de contrôle et leur rendu
    passent par le vrai code."""

    def setUp(self):
        super().setUp()
        from script.deploy_local import probe as PR

        self.PR = PR
        report = PR.ProbeReport(target="local")
        report.add("host", "host.arch", "amd64")
        report.add(
            "host",
            "host.disk",
            {"path": "/home/exemple", "free_mb": 100, "total_mb": 200},
            PR.BLOCK,
        )
        self.report = report
        for name, value in (
            ("probe_host", mock.Mock(return_value=report)),
            ("probe_local", mock.Mock(side_effect=lambda r, **kw: r)),
        ):
            patcher = mock.patch.object(PR, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_real_report_and_checklist(self):
        self.environ["EL_DEPLOY_CF_TOKEN"] = TOKEN
        path = self.config(mode="git", git_branch="18.0")
        with mock.patch.object(
            dockerhub, "list_tags_safe", return_value=([], None)
        ):
            rc, out, err = self.main("--json", "probe", "--config", path)
        data = json.loads(out)
        self.assertIn("items", data["report"])
        self.assertIsNotNone(data["checklist"])
        self.assertNotIn(TOKEN, out + err)
        self.assertEqual(1 if data["checklist"].get("blocked") else 0, rc)
        with mock.patch.object(
            dockerhub, "list_tags_safe", return_value=([], None)
        ):
            rc, out, err = self.main("probe", "--config", path)
        self.assertIn("Host\n    ", out)
        self.assertIn("host.arch", out)

    def test_config_token_source_matches_assess(self):
        """La source que dns.token porte est celle que `assess` compare :
        le jeton de la config est jugé, jamais déclaré périmé."""
        self.environ["CLOUDFLARE_API_TOKEN"] = TOKEN
        path = self.config(
            mode="git",
            nginx=True,
            domains=["erp.example.test"],
            dns_record=True,
            cloudflare={"source": "env"},
        )
        with mock.patch.object(
            dockerhub, "list_tags_safe", return_value=([], None)
        ):
            rc, out, err = self.main("probe", "--config", path)
        local = self.PR.probe_local.call_args.kwargs
        self.assertEqual("env:CLOUDFLARE_API_TOKEN", local["token_source"])
        self.assertEqual(TOKEN, local["token"].reveal())
        self.assertNotIn("token source", out + err)
        self.assertNotIn(TOKEN, out + err)

    def test_real_check_external_report(self):
        report = self.PR.ProbeReport(target="local")
        report.add("external", "external.ssh", None, self.PR.BLOCK)
        with (
            mock.patch.object(self.PR, "check_external", return_value=report),
            mock.patch.object(cli.dns_record, "public_ip", return_value=None),
        ):
            rc, out, _err = self.main(
                "check-external", "--domain", "erp.example.test"
            )
        self.assertEqual(1, rc)
        self.assertIn("External access", out)


if __name__ == "__main__":
    unittest.main()
