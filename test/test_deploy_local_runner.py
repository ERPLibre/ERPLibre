#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Exécuteurs du moteur de déploiement local.

Aucun test ne lance sudo, ssh, docker ni le réseau : `popen` est un faux
qui enregistre l'argv, le stdin et le répertoire, ou un exécuteur dont
`_spawn` répond depuis une table. Seuls le script d'écriture POSIX et la
commande distante du sudo « tty » (`_HoteLocal`, devant un faux sudo)
tournent pour de vrai, sous `sh`, dans un répertoire temporaire.
"""

import io
import os
import shutil
import stat
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from script.deploy_local import common, odoo_conf
from script.deploy_local import plan as P
from script.deploy_local import runner as R
from script.deploy_local.common import Secret, ValidationError

TOKEN = "jeton-invente-0123456789"
WS = "/home/exemple/erplibre_demo"


class FakeProc:
    """Un processus factice : stdout ligne à ligne, stdin capturé."""

    def __init__(self, argv, kwargs, rc=0, out="", err="", hang=False):
        self.argv = argv
        self.kwargs = kwargs
        self.returncode = rc
        self.stdout = io.StringIO(out)
        self._out, self._err = out, err
        self.stdin = _Sink()
        self.hang = hang
        self.killed = False
        self.terminated = False

    def wait(self, timeout=None):
        if self.hang:
            raise subprocess.TimeoutExpired(self.argv, timeout)
        return self.returncode

    def communicate(self, input=None, timeout=None):
        if input is not None:
            self.stdin.write(input)
            self.stdin.close()
        if self.hang and not self.killed:
            raise subprocess.TimeoutExpired(self.argv, timeout)
        return self._out, self._err

    def kill(self):
        self.killed = True
        self.hang = False

    def terminate(self):
        self.terminated = True
        self.hang = False


class _Sink(io.StringIO):
    def close(self):
        self.data = self.getvalue()


class FakePopen:
    """Fabrique de FakeProc ; `script` : liste de (préfixe d'argv, dict)."""

    def __init__(self, script=None, default=None):
        self.calls = []
        self.script = list(script or [])
        self.default = default or {}

    def __call__(self, argv, **kwargs):
        for prefix, result in self.script:
            if list(argv[: len(prefix)]) == list(prefix):
                if isinstance(result, Exception):
                    raise result
                proc = FakeProc(argv, kwargs, **result)
                break
        else:
            proc = FakeProc(argv, kwargs, **self.default)
        self.calls.append(proc)
        return proc


class TableRunner(R.Runner):
    """Exécuteur « distant » dont chaque commande répond d'une table ;
    les fichiers vivent dans un dict (cat, test -e, stat, écriture)."""

    target = "local"

    def __init__(self, files=None, table=None, **kw):
        kw.setdefault("sudo_mode", "nopasswd")
        kw.setdefault("sleep", lambda s: None)
        super().__init__(**kw)
        self.files = dict(files or {})
        self.modes = {}
        self.table = list(table or [])
        self.calls = []
        self._facts = common.HostFacts(user="exemple", home="/home/exemple")

    def _spawn(
        self, argv, *, sudo, cwd, env, data, timeout, mode, on_output=None
    ):
        self.calls.append(
            {
                "argv": list(argv),
                "sudo": sudo,
                "cwd": cwd,
                "env": dict(env),
                "data": data,
                "mode": mode,
            }
        )
        for prefix, result in self.table:
            if list(argv[: len(prefix)]) == list(prefix):
                result = result(argv) if callable(result) else result
                if on_output and result[1]:
                    for line in result[1].splitlines():
                        on_output(line)
                return result
        if argv[:2] == ["cat", "--"]:
            path = argv[2]
            return (0, self.files[path]) if path in self.files else (1, "")
        if argv[:2] == ["test", "-e"]:
            return (0, "") if argv[2] in self.files else (1, "")
        if argv[:3] == ["stat", "-c", "%a"]:
            path = argv[-1]
            return (
                (0, "%o\n" % self.modes.get(path, 0o644))
                if path in self.files
                else (1, "")
            )
        if argv[:3] == ["sh", "-c", R.WRITE_SCRIPT]:
            self.files[argv[4]] = data
            self.modes[argv[4]] = int(argv[5], 8)
            return 0, ""
        return 0, ""

    def commands(self):
        return [c["argv"] for c in self.calls]


def plan_of(*steps):
    return P.Plan(title="t", target="local", steps=list(steps))


class TestLocalSpawn(unittest.TestCase):
    @mock.patch.object(R.os, "geteuid", return_value=1000)
    def test_sudo_env_and_cwd(self, _euid):
        popen = FakePopen(default={"out": "a\nb\n"})
        runner = R.LocalRunner(popen=popen)
        lines = []
        rc, out = runner.run(
            ["tool", "x"],
            sudo=True,
            cwd="/srv",
            env={"K": "v"},
            on_output=lines.append,
        )
        self.assertEqual((rc, out, lines), (0, "a\nb\n", ["a", "b"]))
        call = popen.calls[0]
        self.assertEqual(call.argv, ["sudo", "-n", "env", "K=v", "tool", "x"])
        self.assertEqual(call.kwargs["cwd"], "/srv")
        self.assertEqual(call.kwargs["stderr"], subprocess.STDOUT)

    @mock.patch.object(R.os, "geteuid", return_value=1000)
    def test_tty_mode_uses_plain_sudo(self, _euid):
        popen = FakePopen()
        R.LocalRunner(popen=popen, sudo_mode="tty").run(["id"], sudo=True)
        self.assertEqual(popen.calls[0].argv, ["sudo", "id"])

    def test_secret_env_goes_through_stdin_wrapper(self):
        popen = FakePopen()
        runner = R.LocalRunner(popen=popen)
        runner.run(
            ["tool"],
            sudo=True,
            env={"PLAIN": "1", "TOKEN": Secret(TOKEN)},
            stdin="body\n",
        )
        call = popen.calls[0]
        self.assertEqual(
            call.argv,
            [
                "sudo",
                "-n",
                "env",
                "PLAIN=1",
                "sh",
                "-c",
                R.ENV_WRAPPER,
                "sh",
                "tool",
            ],
        )
        self.assertNotIn(TOKEN, " ".join(call.argv))
        self.assertNotIn("env", call.kwargs)
        self.assertEqual(call.stdin.data, "TOKEN=%s\n\nbody\n" % TOKEN)
        self.assertNotIn("TOKEN", os.environ)

    def test_env_wrapper_really_exports(self):
        runner = R.LocalRunner()
        rc, out = runner.run(
            ["sh", "-c", 'printf "%s|" "$A"; cat'],
            env={"A": Secret("valeur-inventee")},
            stdin="suite",
        )
        self.assertEqual((rc, out), (0, "valeur-inventee|suite"))

    def test_secret_env_refuses_line_breaks_and_bad_names(self):
        runner = R.LocalRunner(popen=FakePopen())
        with self.assertRaises(ValidationError):
            runner.run(["x"], env={"A": Secret("a\nB=b")})
        with self.assertRaises(ValidationError):
            runner.run(["x"], env={"A-B": "1"})

    def test_missing_binary_and_timeout(self):
        runner = R.LocalRunner(
            popen=FakePopen(script=[(["nope"], FileNotFoundError("nope"))])
        )
        self.assertEqual(runner.run(["nope"])[0], 127)
        runner = R.LocalRunner(popen=FakePopen(default={"hang": True}))
        self.assertEqual(
            runner.run_stdout(["slow"], timeout=1), (124, "timeout")
        )
        self.assertEqual(runner.run(["slow"], tty=True, timeout=1)[0], 124)

    def test_stdout_mode_returns_stderr_on_failure(self):
        runner = R.LocalRunner(
            popen=FakePopen(default={"rc": 2, "out": "", "err": "boom"})
        )
        self.assertEqual(runner.run_stdout(["x"]), (2, "boom"))

    def test_interactive_inherits_terminal(self):
        popen = FakePopen()
        R.LocalRunner(popen=popen).run(["make"], tty=True)
        self.assertNotIn("stdout", popen.calls[0].kwargs)
        with self.assertRaises(ValidationError):
            R.LocalRunner(popen=popen).run(["make"], tty=True, stdin="x")

    def test_capture_never_raises(self):
        runner = R.LocalRunner(popen=FakePopen())
        self.assertEqual(runner.capture(["x"])[0], 0)
        with mock.patch.object(
            runner, "run", side_effect=ValidationError("k")
        ):
            self.assertEqual(runner.capture(["x"]), (127, "k"))

    def test_facts_parsed_and_cached(self):
        popen = FakePopen(
            default={"out": "user=exemple\nhome=/home/exemple\ncpu=8\n"}
        )
        runner = R.LocalRunner(popen=popen)
        facts = runner.facts()
        self.assertEqual((facts.user, facts.cpu_count), ("exemple", 8))
        self.assertIs(runner.facts(), facts)
        self.assertEqual(popen.calls[0].argv, ["sh", "-s"])
        self.assertEqual(popen.calls[0].stdin.data, common.FACTS_SCRIPT)
        self.assertEqual(len(popen.calls), 1)
        failing = R.LocalRunner(
            popen=FakePopen(default={"rc": 255, "out": "refused"})
        )
        with self.assertRaises(common.ProbeError):
            failing.facts()

    @mock.patch.object(R.os, "geteuid", return_value=1000)
    def test_sudo_ready(self, _euid):
        self.assertTrue(R.LocalRunner(popen=FakePopen()).sudo_ready())
        popen = FakePopen(default={"rc": 1})
        self.assertFalse(R.LocalRunner(popen=popen).sudo_ready())
        self.assertEqual(popen.calls[0].argv, ["sudo", "-n", "true"])

    def test_unknown_sudo_mode(self):
        with self.assertRaises(ValidationError):
            R.LocalRunner(sudo_mode="always")


class TestLocalWrite(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.old_umask = os.umask(0o022)
        self.addCleanup(os.umask, self.old_umask)

    def mode(self, path):
        return stat.S_IMODE(os.stat(path).st_mode)

    def test_secret_file_created_private_with_private_parents(self):
        runner = R.LocalRunner()
        path = os.path.join(self.dir, "a", "b", ".env")
        rc, _ = runner.write_file(P.FileWrite(path, Secret(TOKEN), 0o600))
        self.assertEqual(rc, 0)
        self.assertEqual(self.mode(path), 0o600)
        self.assertEqual(self.mode(os.path.dirname(path)), 0o700)
        with open(path) as handle:
            self.assertEqual(handle.read(), TOKEN)

    def test_backup_keeps_original_mode_and_first_wins(self):
        path = os.path.join(self.dir, "conf")
        with open(path, "w") as handle:
            handle.write("v1")
        os.chmod(path, 0o640)
        runner = R.LocalRunner()
        runner._ts = "20000101-000000"
        runner.write_file(P.FileWrite(path, "v2", 0o644))
        runner.write_file(P.FileWrite(path, "v3", 0o644))
        backup = path + ".bak-20000101-000000"
        with open(backup) as handle:
            self.assertEqual(handle.read(), "v1")
        self.assertEqual(self.mode(backup), 0o640)
        self.assertEqual(self.mode(path), 0o644)
        with open(path) as handle:
            self.assertEqual(handle.read(), "v3")
        self.assertEqual(
            sorted(os.listdir(self.dir)), ["conf", "conf.bak-20000101-000000"]
        )

    def test_unless_exists(self):
        path = os.path.join(self.dir, "keep")
        with open(path, "w") as handle:
            handle.write("old")
        rc, out = R.LocalRunner().write_file(
            P.FileWrite(path, "new", 0o600, unless_exists=True)
        )
        self.assertEqual(rc, 0)
        self.assertIn("exists", out)
        with open(path) as handle:
            self.assertEqual(handle.read(), "old")

    def test_write_script_under_sh(self):
        """Le chemin sudo/SSH, exécuté par un vrai sh sans sudo."""

        class ScriptRunner(R.LocalRunner):
            def _is_local(self):
                return False

        runner = ScriptRunner()
        runner._ts = "20000101-000000"
        path = os.path.join(self.dir, "sub", "x.ini")
        rc, out = runner.write_file(P.FileWrite(path, Secret(TOKEN), 0o600))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.mode(path), 0o600)
        self.assertEqual(self.mode(os.path.dirname(path)), 0o700)
        os.chmod(path, 0o640)
        rc, out = runner.write_file(P.FileWrite(path, "second", 0o644))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.mode(path + ".bak-20000101-000000"), 0o640)
        with open(path + ".bak-20000101-000000") as handle:
            self.assertEqual(handle.read(), TOKEN)
        runner.write_file(P.FileWrite(path, "third", 0o644))
        with open(path + ".bak-20000101-000000") as handle:
            self.assertEqual(handle.read(), TOKEN)
        self.assertEqual(
            sorted(os.listdir(os.path.dirname(path))),
            ["x.ini", "x.ini.bak-20000101-000000"],
        )

    @mock.patch.object(R.os, "geteuid", return_value=1000)
    def test_sudo_write_argv(self, _euid):
        popen = FakePopen()
        runner = R.LocalRunner(popen=popen)
        runner._ts = "20000101-000000"
        runner.write_file(
            P.FileWrite(
                "/etc/x.ini",
                Secret(TOKEN),
                0o600,
                owner="root:root",
                sudo=True,
            )
        )
        argv = [c.argv for c in popen.calls if "sh" in c.argv][0]
        self.assertEqual(argv[:5], ["sudo", "-n", "sh", "-c", R.WRITE_SCRIPT])
        self.assertEqual(
            argv[5:],
            [
                "sh",
                "/etc/x.ini",
                "0600",
                "root:root",
                "0700",
                "1",
                "20000101-000000",
            ],
        )
        self.assertNotIn(TOKEN, " ".join(argv))
        self.assertEqual(popen.calls[-1].stdin.data, TOKEN)


class TestApply(unittest.TestCase):
    def test_sequence_stops_at_failure_and_runs_rollback(self):
        runner = TableRunner(table=[(["false"], (1, "nope " + TOKEN))])
        steps = [
            P.Step(id="a", description="d", argv=["true"]),
            P.Step(
                id="b",
                description="d",
                argv=["false"],
                on_failure=[
                    P.Step(id="c", description="d", argv=["undo"], check=False)
                ],
            ),
            P.Step(id="d", description="d", argv=["never"]),
        ]
        events = []
        results = runner.apply(
            plan_of(*steps),
            secrets={"cloudflare": Secret(TOKEN)},
            on_event=events.append,
        )
        self.assertEqual([r.step_id for r in results], ["a", "b", "c"])
        self.assertEqual(results[1].rc, 1)
        self.assertNotIn(TOKEN, results[1].output)
        self.assertNotIn(["never"], runner.commands())
        self.assertTrue(all(TOKEN not in str(e) for e in events))
        types = [e["type"] for e in events if e.get("step") == "b"]
        self.assertEqual(types, ["start", "output", "end"])

    def test_unchecked_failure_continues(self):
        runner = TableRunner(table=[(["false"], (3, ""))])
        steps = [
            P.Step(id="a", description="d", argv=["false"], check=False),
            P.Step(id="b", description="d", argv=["true"]),
        ]
        self.assertEqual(
            [r.step_id for r in runner.apply(plan_of(*steps))], ["a", "b"]
        )

    def test_dry_run_runs_nothing(self):
        popen = FakePopen()
        runner = R.LocalRunner(popen=popen, dry_run=True)
        steps = [
            P.Step(
                id="a",
                description="d",
                argv=["rm", "-rf", "/x"],
                needs_sudo=True,
            ),
            P.Step(
                id="b", description="d", kind="action", action="dns.upsert"
            ),
        ]
        events = []
        results = runner.apply(plan_of(*steps), on_event=events.append)
        self.assertEqual(popen.calls, [])
        self.assertTrue(all(r.skipped and r.rc == 0 for r in results))
        self.assertEqual(events[0]["display"], "$ sudo rm -rf /x")

    def test_skip_if_probe(self):
        runner = TableRunner(files={"/x/.git": ""})
        step = P.Step(
            id="a",
            description="d",
            argv=["git", "clone"],
            skip_if=["test", "-e", "/x/.git"],
            skip_if_sudo=True,
        )
        result = runner.apply(plan_of(step))[0]
        self.assertTrue(result.skipped)
        self.assertEqual(runner.calls[0]["sudo"], True)
        self.assertNotIn(["git", "clone"], runner.commands())

    def test_message_step_emits_event(self):
        events = []
        TableRunner().apply(
            plan_of(
                P._message_step(
                    "hint", "Foreground mode: start Odoo with Start"
                )
            ),
            on_event=events.append,
        )
        messages = [e for e in events if e["type"] == "message"]
        self.assertEqual(
            messages[0]["message"]["key"],
            "Foreground mode: start Odoo with Start",
        )

    def test_capture_step_writes_stdout_unless_exists(self):
        runner = TableRunner(
            table=[(["docker", "run"], (0, "[options]\na = 1\n"))]
        )
        step = P.Step(
            id="seed",
            description="d",
            kind="capture",
            argv=["docker", "run", "--rm", "@image", "/odoo.conf"],
            write=P.FileWrite(
                WS + "/odoo.conf", "", 0o644, unless_exists=True
            ),
        )
        steps = [
            P.Step(
                id="ref",
                description="d",
                kind="action",
                action="build.image_ref",
                action_args={"checkout": "/srv/co", "odoo_version": "18.0"},
            ),
            step,
        ]
        runner.files["/srv/co/.erplibre-semver-version"] = "1.8.0\n"
        runner.table.append((["git", "-C"], (0, "abc1234\n")))
        results = runner.apply(plan_of(*steps))
        self.assertEqual([r.rc for r in results], [0, 0])
        run = [c for c in runner.calls if c["argv"][:2] == ["docker", "run"]][
            0
        ]
        self.assertEqual(
            run["argv"][3], "technolibre/erplibre:1.8.0_odoo_18.0_abc1234"
        )
        self.assertEqual(run["mode"], "stdout")
        self.assertEqual(runner.files[WS + "/odoo.conf"], "[options]\na = 1\n")
        runner.calls.clear()
        again = runner.apply(
            plan_of(
                P.Step(
                    id="seed",
                    description="d",
                    kind="capture",
                    argv=["docker", "run"],
                    write=step.write,
                )
            )
        )
        self.assertTrue(again[0].skipped)

    def test_missing_ctx_value_fails_the_step(self):
        step = P.Step(
            id="a", description="d", argv=["docker", "run", "@image"]
        )
        result = TableRunner().apply(plan_of(step))[0]
        self.assertEqual(result.rc, 1)
        self.assertIn("@image", result.output)

    def test_force_renewal_after_staging_lineage(self):
        runner = TableRunner(table=[(["grep"], (0, ""))])
        steps = [
            P.Step(
                id="check",
                description="d",
                kind="action",
                action="cert.staging_lineage",
                action_args={"cert_name": "example.test"},
            ),
            P.Step(
                id="certbot",
                description="d",
                argv=["certbot", "certonly"],
                needs_sudo=True,
                action_args={"force_renewal_if_staging": True},
            ),
        ]
        runner.apply(plan_of(*steps))
        self.assertEqual(
            runner.commands()[-1], ["certbot", "certonly", "--force-renewal"]
        )
        runner = TableRunner(table=[(["grep"], (1, ""))])
        runner.apply(plan_of(*steps))
        self.assertEqual(runner.commands()[-1], ["certbot", "certonly"])

    def test_cached_sudo_failure_hint(self):
        runner = TableRunner(
            sudo_mode="cached",
            table=[(["nginx"], (1, "sudo: a password is required"))],
        )
        events = []
        runner.apply(
            plan_of(
                P.Step(
                    id="a",
                    description="d",
                    argv=["nginx", "-t"],
                    needs_sudo=True,
                )
            ),
            on_event=events.append,
        )
        keys = [e["message"]["key"] for e in events if e["type"] == "message"]
        self.assertEqual(
            keys, ["sudo needs a password: run sudo -v and retry"]
        )

    def test_unknown_action(self):
        result = TableRunner().apply(
            plan_of(
                P.Step(id="a", description="d", kind="action", action="nope")
            )
        )[0]
        self.assertEqual(result.rc, 1)

    def test_plan_validated_first(self):
        bad = plan_of(
            P.Step(id="a", description="d", argv=["x"]),
            P.Step(id="a", description="d", argv=["y"]),
        )
        runner = TableRunner()
        with self.assertRaises(ValidationError):
            runner.apply(bad)
        self.assertEqual(runner.calls, [])


class TestActions(unittest.TestCase):
    def action(self, name, args, runner=None, ctx=None):
        runner = runner or TableRunner()
        ctx = {} if ctx is None else ctx
        step = P.Step(
            id="a",
            description="d",
            kind="action",
            action=name,
            action_args=args,
        )
        return R.ACTIONS[name](runner, step, ctx), runner, ctx

    def test_conf_edit_keeps_comments_and_mode(self):
        path = WS + "/config.conf"
        runner = TableRunner(files={path: "[options]\n; garde\nworkers = 2\n"})
        runner.modes[path] = 0o640
        edit = odoo_conf.ConfEdit(set_options={"workers": "4"})
        (rc, out), runner, _ = self.action(
            "odoo_conf.edit", {"path": path, "edit": edit.to_dict()}, runner
        )
        self.assertEqual(rc, 0)
        self.assertEqual(
            runner.files[path], "[options]\n; garde\nworkers = 4\n"
        )
        self.assertEqual(runner.modes[path], 0o640)
        self.assertIn("workers = 4", out)
        (rc, out), _, _ = self.action(
            "odoo_conf.edit", {"path": path, "edit": edit.to_dict()}, runner
        )
        self.assertIn("unchanged", out)

    def test_conf_edit_creates_missing_file(self):
        path = WS + "/odoo.conf"
        edit = odoo_conf.ConfEdit(set_options={"workers": "3"})
        (rc, _), runner, _ = self.action(
            "odoo_conf.edit", {"path": path, "edit": edit.to_dict()}
        )
        self.assertEqual(rc, 0)
        self.assertIn("workers = 3", runner.files[path])
        self.assertEqual(runner.modes[path], 0o644)

    def test_env_update_keeps_password_and_writes_private(self):
        path = WS + "/.env"
        runner = TableRunner(
            files={
                path: "POSTGRES_PASSWORD=secret-invente\nERPLIBRE_IMAGE=old\n"
            }
        )
        (rc, out), runner, _ = self.action(
            "env.update",
            {
                "path": path,
                "values": {
                    "ERPLIBRE_IMAGE": "@image",
                    "POSTGRES_PASSWORD": "x",
                    "INIT_CMD": None,
                },
            },
            runner,
            ctx={"image": "technolibre/erplibre:1.8.0_odoo_18.0_abc1234"},
        )
        self.assertEqual(rc, 0)
        self.assertEqual(
            runner.files[path],
            "POSTGRES_PASSWORD=secret-invente\n"
            "ERPLIBRE_IMAGE=technolibre/erplibre:1.8.0_odoo_18.0_abc1234\n",
        )
        self.assertEqual(runner.modes[path], 0o600)
        self.assertNotIn("secret-invente", out)

    def test_addons_path(self):
        path = WS + "/odoo.conf"
        runner = TableRunner(
            files={path: "[options]\naddons_path = /old\nworkers = 2\n"},
            table=[
                (["docker", "run"], (0, "[options]\naddons_path = /new,/x\n"))
            ],
        )
        argv = [
            "docker",
            "run",
            "--rm",
            "--entrypoint",
            "cat",
            "img",
            "/odoo.conf",
        ]
        (rc, _), runner, _ = self.action(
            "odoo_conf.addons_path",
            {"path": path, "argv": argv, "sudo": False},
            runner,
        )
        self.assertEqual(rc, 0)
        self.assertIn("addons_path = /new,/x", runner.files[path])
        self.assertIn("workers = 2", runner.files[path])

    def test_addons_path_passes_docker_host(self):
        """Docker sans root : seul le socket de l'utilisateur répond, et
        l'image se lit par lui comme pour les étapes compose."""
        path = WS + "/odoo.conf"
        runner = TableRunner(
            files={path: "[options]\naddons_path = /old\n"},
            table=[(["docker", "run"], (0, "[options]\naddons_path = /n\n"))],
        )
        sock = "unix:///run/user/1000/docker.sock"
        argv = ["docker", "run", "--rm", "--entrypoint", "cat", "img", "/x"]
        self.action(
            "odoo_conf.addons_path",
            {"path": path, "argv": argv, "sudo": False, "docker_host": sock},
            runner,
        )
        docker = [c for c in runner.calls if c["argv"][-3:] == argv[-3:]]
        self.assertEqual(docker[0]["env"], {"DOCKER_HOST": sock})

    def test_failure_text_is_emitted_as_a_translatable_message(self):
        events = []
        results = TableRunner().apply(
            plan_of(
                P.Step(
                    id="dns",
                    description="d",
                    kind="action",
                    action="dns.upsert",
                    action_args={
                        "records": ["example.test"],
                        "a": "192.0.2.1",
                    },
                )
            ),
            on_event=events.append,
        )
        self.assertEqual(results[0].rc, 1)
        self.assertEqual(results[0].output, "No Cloudflare token given")
        messages = [
            e["message"]["key"] for e in events if e["type"] == "message"
        ]
        self.assertEqual(messages, ["No Cloudflare token given"])
        self.assertFalse([e for e in events if e["type"] == "output"])

    def test_ini_mode(self):
        path = "/etc/letsencrypt/erplibre/cloudflare.ini"
        ok = TableRunner(table=[(["stat"], (0, "600 root:root\n"))])
        (rc, _), runner, _ = self.action("cert.ini_mode", {"path": path}, ok)
        self.assertEqual(rc, 0)
        self.assertTrue(runner.calls[0]["sudo"])
        bad = TableRunner(table=[(["stat"], (0, "644 root:root\n"))])
        (rc, out), _, _ = self.action("cert.ini_mode", {"path": path}, bad)
        self.assertEqual(rc, 1)
        self.assertIn("chmod 600", out.render())

    def test_public_ip(self):
        good = TableRunner(table=[(["curl"], (0, "203.0.113.10\n"))])
        (rc, _), _, ctx = self.action("dns.public_ip", {"version": 4}, good)
        self.assertEqual((rc, ctx["public-ip-4"]), (0, "203.0.113.10"))
        bad = TableRunner(table=[(["curl"], (0, "<html>\n"))])
        (rc, _), _, ctx = self.action("dns.public_ip", {"version": 4}, bad)
        self.assertEqual(rc, 1)
        self.assertNotIn("public-ip-4", ctx)

    def test_dns_upsert_uses_token_from_ctx(self):
        token = Secret(TOKEN)
        calls = []

        def upsert(tok, name, content, rtype="A", proxied=False, **kw):
            calls.append((tok, name, content, rtype, proxied))
            return {"action": "created", "content": content}

        args = {
            "records": ["example.test", "*.example.test"],
            "a": "@public-ip-4",
            "aaaa": "2001:db8::10",
            "proxied": True,
        }
        ctx = {"secrets": {"cloudflare": token}, "public-ip-4": "203.0.113.10"}
        with mock.patch.object(
            R.dns_record, "upsert_record", side_effect=upsert
        ):
            (rc, out), _, _ = self.action("dns.upsert", args, ctx=ctx)
        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 4)
        self.assertIs(calls[0][0], token)
        self.assertEqual(
            calls[0][1:], ("example.test", "203.0.113.10", "A", True)
        )
        self.assertEqual(calls[1][3], "AAAA")
        self.assertNotIn(TOKEN, out)
        (rc, out), _, _ = self.action("dns.upsert", args, ctx={"secrets": {}})
        self.assertEqual(rc, 1)

    def test_stop_port(self):
        user_ss = 'LISTEN 0 128 0.0.0.0:8170 0.0.0.0:* users:(("python3",pid=200,fd=4),("python3",pid=201,fd=4))\n'
        state = {"stopped": False}

        def ss(argv):
            return (0, "" if state["stopped"] else user_ss)

        def kill(argv):
            state["stopped"] = True
            return (0, "")

        runner = TableRunner(
            table=[
                (["ss"], ss),
                (["ps", "-o", "ppid=", "-p", "200"], (0, "1\n")),
                (["ps", "-o", "ppid=", "-p", "201"], (0, "200\n")),
                (["ps", "-o", "user="], (0, "exemple\n")),
                (["kill"], kill),
            ]
        )
        (rc, out), runner, _ = self.action(
            "process.stop_port", {"port": 8170}, runner
        )
        self.assertEqual(rc, 0, out)
        self.assertIn(["kill", "-TERM", "200"], runner.commands())

    def test_stop_port_refuses_other_user(self):
        runner = TableRunner(
            table=[
                (
                    ["ss"],
                    (
                        0,
                        'LISTEN 0 1 *:8170 *:* users:(("odoo",pid=300,fd=3))\n',
                    ),
                ),
                (["ps", "-o", "ppid="], (0, "1\n")),
                (["ps", "-o", "user="], (0, "autre\n")),
            ]
        )
        (rc, out), runner, _ = self.action(
            "process.stop_port", {"port": 8170}, runner
        )
        self.assertEqual(rc, 1)
        self.assertIn("autre", out.render())
        self.assertFalse(any(c[0] == "kill" for c in runner.commands()))
        idle = TableRunner(table=[(["ss"], (0, ""))])
        (rc, _), _, _ = self.action("process.stop_port", {"port": 8170}, idle)
        self.assertEqual(rc, 0)

    def test_restore(self):
        path = "/etc/nginx/sites-available/x.conf"
        with_backup = TableRunner(files={path + ".bak-TS": "old"})
        (rc, _), runner, _ = self.action(
            "file.restore",
            {
                "path": path,
                "link": "/etc/nginx/sites-enabled/x.conf",
                "sudo": True,
            },
            with_backup,
            ctx={"ts": "TS"},
        )
        # Un seul appel : le test d'existence et la remise en place
        # tournent dans le même shell (RESTORE_SCRIPT, joué pour de vrai
        # par TestSaisieSudoAuTerminal).
        self.assertEqual(
            runner.commands(),
            [
                [
                    "sh",
                    "-c",
                    R.RESTORE_SCRIPT,
                    "sh",
                    path + ".bak-TS",
                    path,
                    "/etc/nginx/sites-enabled/x.conf",
                ]
            ],
        )
        self.assertTrue(runner.calls[-1]["sudo"])

    def test_restore_keep_new_leaves_a_new_file_in_place(self):
        path = "/etc/nginx/sites-available/x.conf"
        (rc, _), runner, _ = self.action(
            "file.restore",
            {
                "path": path,
                "link": "/etc/nginx/sites-enabled/x.conf",
                "sudo": True,
                "keep_new": True,
            },
            ctx={"ts": "TS"},
        )
        self.assertEqual(rc, 0)
        self.assertEqual(
            runner.commands(),
            [
                [
                    "sh",
                    "-c",
                    R.RESTORE_KEEP_SCRIPT,
                    "sh",
                    path + ".bak-TS",
                    path,
                    "/etc/nginx/sites-enabled/x.conf",
                ]
            ],
        )
        self.assertNotIn("rm", R.RESTORE_KEEP_SCRIPT)

    def test_restore_keep_new_runs_for_real(self):
        # Joué par un vrai sh : une sauvegarde revient, sans elle le
        # fichier neuf reste en place.
        with tempfile.TemporaryDirectory() as d:
            path, backup = os.path.join(d, "x.conf"), os.path.join(d, "x.bak")
            with open(path, "w") as fh:
                fh.write("neuf")
            sh = ["sh", "-c", R.RESTORE_KEEP_SCRIPT, "sh", backup, path]
            self.assertEqual(subprocess.run(sh).returncode, 0)
            with open(path) as fh:
                self.assertEqual(fh.read(), "neuf")
            with open(backup, "w") as fh:
                fh.write("ancien")
            self.assertEqual(subprocess.run(sh).returncode, 0)
            with open(path) as fh:
                self.assertEqual(fh.read(), "ancien")


class _BackupRunner(TableRunner):
    """TableRunner dont l'écriture sauvegarde le fichier remplacé en
    `.bak-<horodatage>` (WRITE_SCRIPT), dont `cp -p` copie et dont les
    scripts de restauration (RESTORE_SCRIPT, RESTORE_KEEP_SCRIPT) font ce
    que ferait sh : la sauvegarde revient, sinon le fichier neuf est retiré
    ou, avec RESTORE_KEEP_SCRIPT, gardé."""

    RESTORES = (R.RESTORE_SCRIPT, R.RESTORE_KEEP_SCRIPT)

    def _spawn(self, argv, *, sudo, cwd, env, data, timeout, mode, **kw):
        if argv[:3] == ["sh", "-c", R.WRITE_SCRIPT]:
            path, backup, ts = argv[4], argv[8], argv[9]
            if backup == "1" and path in self.files:
                self.files.setdefault(path + ".bak-" + ts, self.files[path])
        if argv[:2] == ["cp", "-p"]:
            self.files[argv[3]] = self.files[argv[2]]
        if argv[:2] == ["sh", "-c"] and argv[2] in self.RESTORES:
            backup, path, links = argv[4], argv[5], argv[6:]
            if backup in self.files:
                self.files[path] = self.files[backup]
            elif argv[2] == R.RESTORE_SCRIPT:
                for gone in [path] + links:
                    self.files.pop(gone, None)
        return super()._spawn(
            argv,
            sudo=sudo,
            cwd=cwd,
            env=env,
            data=data,
            timeout=timeout,
            mode=mode,
            **kw,
        )


class TestCertbotRollback(unittest.TestCase):
    """Un certbot --nginx en échec ne laisse pas le site sur le vhost
    d'amorçage (503) qui a remplacé son vhost HTTP."""

    def apply(self, files):
        facts = common.HostFacts(
            target="local",
            user="exemple",
            home="/home/exemple",
            commands={"nginx": True, "certbot": True, "systemctl": True},
            nginx_layout="debian",
            certbot_plugins=["nginx"],
            compose_cmd=["docker", "compose"],
            docker_without_sudo=True,
        )
        cfg = P.DeployConfig(
            workspace=WS,
            image="docker.io/technolibre/erplibre:1.8.0_odoo_18.0_abc1234",
            list_db=False,
            nginx=True,
            domains=["example.test"],
            ssl_mode="certbot_nginx",
        )
        plan = P.plan_ssl(cfg, facts)
        runner = _BackupRunner(
            files=files, table=[(["certbot"], (1, "challenge failed"))]
        )
        results = runner.apply(plan)
        return plan, runner, results

    def test_live_http_vhost_comes_back(self):
        path = "/etc/nginx/sites-available/erplibre_dl_example_test.conf"
        plan, runner, results = self.apply({path: "server { proxy_pass; }"})
        done = [r.step_id for r in results if not r.skipped]
        self.assertIn("vhost-http-write", done)
        self.assertEqual(runner.files[path], "server { proxy_pass; }")
        self.assertEqual(done[-1], "cert-rollback-reload-http")
        self.assertEqual(
            runner.commands()[-1], ["systemctl", "reload-or-restart", "nginx"]
        )

    def test_first_issue_keeps_the_acme_vhost(self):
        path = "/etc/nginx/sites-available/erplibre_dl_example_test.conf"
        plan, runner, _results = self.apply({})
        acme = {s.id: s for s in plan.steps}["vhost-http-write"].write
        self.assertEqual(runner.files[path], acme.content)
        scripts = [c[2] for c in runner.commands() if c[:2] == ["sh", "-c"]]
        self.assertIn(R.RESTORE_KEEP_SCRIPT, scripts)
        self.assertNotIn(R.RESTORE_SCRIPT, scripts)


class TestSsh(unittest.TestCase):
    def runner(self, popen=None, **kw):
        kw.setdefault("sudo_mode", "nopasswd")
        runner = R.SshRunner(
            "203.0.113.10",
            user="exemple",
            port=2222,
            popen=popen or FakePopen(),
            control_dir="/tmp/ctl-demo",
            **kw,
        )
        return runner

    def test_ssh_base_and_remote_command(self):
        runner = self.runner()
        self.assertEqual(
            runner.ssh_base(),
            [
                "ssh",
                "-p",
                "2222",
                "-o",
                "StrictHostKeyChecking=accept-new",
                "-o",
                "ControlMaster=auto",
                "-o",
                "ControlPath=/tmp/ctl-demo/%C",
                "-o",
                "ControlPersist=600",
                "-o",
                "ServerAliveInterval=15",
                "-o",
                "ServerAliveCountMax=4",
                "-o",
                "BatchMode=yes",
                "-T",
                "--",
                "exemple@203.0.113.10",
            ],
        )
        self.assertIn("-t", runner.ssh_base(tty=True))
        self.assertEqual(
            runner.remote_command(
                ["nginx", "-t"], cwd="/srv/a b", env={"K": "v"}, sudo=True
            ),
            "cd -- '/srv/a b' && sudo -n env K=v nginx -t",
        )
        self.assertEqual(runner.target, "ssh:exemple@203.0.113.10")

    def test_run_sends_quoted_command_and_secret_on_stdin(self):
        popen = FakePopen()
        runner = self.runner(popen)
        runner.run(
            ["sh", "-c", "echo $1", "sh", "a;b"], env={"T": Secret(TOKEN)}
        )
        call = popen.calls[0]
        self.assertEqual(call.argv[:-1], runner.ssh_base())
        self.assertNotIn(TOKEN, call.argv[-1])
        self.assertIn("'a;b'", call.argv[-1])
        self.assertTrue(call.stdin.data.startswith("T=%s\n\n" % TOKEN))

    def test_from_params(self):
        runner = R.SshRunner.from_params(
            {
                "SSH_HOST": "exemple@203.0.113.10",
                "SSH_USER": "ignore",
                "SSH_PORT": "22",
                "SSH_KEY": "",
            },
            popen=FakePopen(),
            control_dir="/tmp/ctl-demo",
        )
        self.assertEqual(
            (runner.user, runner.host, runner.port, runner.key),
            ("exemple", "203.0.113.10", 22, None),
        )
        with self.assertRaises(ValidationError):
            R.SshRunner.from_params(
                {"SSH_HOST": "h", "SSH_KEY": "/nonexistent/key-demo"},
                control_dir="/tmp/ctl-demo",
            )
        with self.assertRaises(ValidationError):
            R.SshRunner("-oProxyCommand=x", control_dir="/tmp/ctl-demo")

    def test_from_params_alias_de_ssh_config(self):
        """Un alias de ~/.ssh/config passe seul : ni « user@ » ni « -p »,
        pour que User, Port et ProxyJump de son bloc Host s'appliquent."""
        runner = R.SshRunner.from_params(
            {
                "SSH_HOST": "vm_demo",
                "SSH_USER": "",
                "SSH_PORT": "",
                "SSH_KEY": "",
                "SSH_FROM_CONFIG": "1",
            },
            popen=FakePopen(),
            control_dir="/tmp/ctl-demo",
        )
        self.assertEqual((runner.user, runner.port), (None, None))
        base = runner.ssh_base()
        self.assertNotIn("-p", base)
        self.assertEqual(base[-2:], ["--", "vm_demo"])
        self.assertEqual(runner.target, "ssh:vm_demo")
        # Un utilisateur ou un port donnés gardent la main sur le bloc.
        runner = R.SshRunner.from_params(
            {
                "SSH_HOST": "vm_demo",
                "SSH_USER": "exemple",
                "SSH_PORT": "2222",
                "SSH_FROM_CONFIG": "1",
            },
            popen=FakePopen(),
            control_dir="/tmp/ctl-demo",
        )
        self.assertEqual(runner.ssh_base()[-2:], ["--", "exemple@vm_demo"])
        self.assertIn("2222", runner.ssh_base())

    def test_from_params_sans_ssh_config_garde_les_defauts(self):
        runner = R.SshRunner.from_params(
            {"SSH_HOST": "hote.example.test", "SSH_USER": "", "SSH_PORT": ""},
            popen=FakePopen(),
            control_dir="/tmp/ctl-demo",
        )
        self.assertEqual((runner.user, runner.port), ("erplibre", 22))
        self.assertEqual(runner.target, "ssh:erplibre@hote.example.test")

    def test_sudo_mode_from_facts(self):
        popen = FakePopen(default={"out": "user=exemple\nsudo_nopasswd=0\n"})
        runner = R.SshRunner(
            "203.0.113.10",
            user="exemple",
            popen=popen,
            control_dir="/tmp/ctl-demo",
        )
        self.assertEqual(runner.effective_sudo_mode(), "tty")

    def test_tty_sudo_stages_stdin_and_fetches_output(self):
        popen = FakePopen(
            script=[],
            default={"out": "/home/exemple/.cache/erplibre-deploy/F\n"},
        )
        runner = self.runner(popen, sudo_mode="tty")
        runner.run(["python3", "-"], sudo=True, stdin="print(1)\n")
        argvs = [c.argv for c in popen.calls]
        self.assertEqual(len(argvs), 4)
        self.assertEqual(popen.calls[0].stdin.data, "print(1)\n")
        self.assertIn("mktemp", argvs[0][-1])
        tty_call = popen.calls[2]
        self.assertIn("-t", tty_call.argv)
        self.assertNotIn("stdout", tty_call.kwargs)
        self.assertIn(
            "sudo python3 - < /home/exemple/.cache/erplibre-deploy/F",
            tty_call.argv[-1],
        )
        self.assertIn("rm -f --", tty_call.argv[-1])
        self.assertIn("cat --", argvs[3][-1])

    def test_tty_sudo_staged_files_removed_on_interruption(self):
        """Le dépôt d'entrée (un jeton, par exemple) part par trap EXIT ;
        les deux dépôts partent sur Ctrl-C, coupure ou TERM, et un dépôt
        périmé est retiré au passage suivant."""
        popen = FakePopen(
            default={"out": "/home/exemple/.cache/erplibre-deploy/F\n"}
        )
        runner = self.runner(popen, sudo_mode="tty")
        runner.run(["tee", "/etc/x.ini"], sudo=True, stdin=TOKEN)
        remote = popen.calls[2].argv[-1]
        self.assertIn("EXIT", remote)
        self.assertIn("HUP INT TERM", remote)
        self.assertLess(remote.index("trap"), remote.index("sudo"))
        self.assertNotIn(TOKEN, remote)
        self.assertIn("-mmin +%d" % R.STAGE_MAX_AGE, R.STAGE_SCRIPT)

    def test_tty_sudo_failed_fetch_retries_removal(self):
        path = "/home/exemple/.cache/erplibre-deploy/F"
        popen = FakePopen(default={"out": path + "\n"})
        runner = self.runner(popen, sudo_mode="tty")
        calls = []

        def fake_exec(full, **kw):
            calls.append(full[-1])
            if full[-1].startswith("cat --"):
                return 255, ""
            return 0, path + "\n"

        runner._exec = fake_exec
        runner.run(["cat", "--", "/etc/x.ini"], sudo=True)
        self.assertEqual(calls[-1], "rm -f -- %s" % path)

    def test_tty_precheck_refuses_secret_sudo_step(self):
        popen = FakePopen()
        runner = self.runner(popen, sudo_mode="tty")
        bad = P.Step(
            id="a",
            description="d",
            argv=["tool"],
            needs_sudo=True,
            env={"T": Secret(TOKEN)},
        )
        with self.assertRaises(ValidationError) as ctx:
            runner.apply(plan_of(bad))
        self.assertIn("passwordless sudo", ctx.exception.key)
        self.assertEqual(popen.calls, [])
        write = P.Step(
            id="b",
            description="d",
            kind="write",
            write=P.FileWrite("/etc/x.ini", Secret(TOKEN), 0o600, sudo=True),
        )
        runner._precheck(plan_of(write))

    def test_open_and_close(self):
        popen = FakePopen(script=[(["ssh", "-p"], {"rc": 0})])
        runner = self.runner(popen)
        runner.open()
        self.assertEqual(len(popen.calls), 1)
        self.assertIn("check", popen.calls[0].argv)
        popen = FakePopen(default={"rc": 255})
        popen.script = [
            (
                [
                    "ssh",
                    "-p",
                    "2222",
                    "-o",
                    "StrictHostKeyChecking=accept-new",
                    "-o",
                    "ControlMaster=auto",
                    "-o",
                    "ControlPath=/tmp/ctl-demo/%C",
                    "-o",
                    "ControlPersist=600",
                    "-o",
                    "ServerAliveInterval=15",
                    "-o",
                    "ServerAliveCountMax=4",
                    "-f",
                ],
                {"rc": 0},
            )
        ]
        runner = self.runner(popen)
        runner.open()
        self.assertEqual(len(popen.calls), 2)
        self.assertIn("-M", popen.calls[1].argv)
        self.assertNotIn("BatchMode=yes", popen.calls[1].argv)
        failing = self.runner(FakePopen(default={"rc": 255}))
        with self.assertRaises(common.ProbeError):
            failing.open()

    def test_close_removes_own_control_dir(self):
        runner = R.SshRunner(
            "203.0.113.10",
            user="exemple",
            popen=FakePopen(),
            sudo_mode="nopasswd",
        )
        self.assertTrue(os.path.isdir(runner.control_dir))
        self.assertEqual(
            stat.S_IMODE(os.stat(runner.control_dir).st_mode), 0o700
        )
        runner.close()
        self.assertFalse(os.path.exists(runner.control_dir))


class TestRunnerFor(unittest.TestCase):
    def test_targets(self):
        self.assertIsInstance(
            R.runner_for("local", popen=FakePopen()), R.LocalRunner
        )
        runner = R.runner_for(
            "ssh:exemple@203.0.113.10",
            popen=FakePopen(),
            control_dir="/tmp/ctl-demo",
            sudo_mode="nopasswd",
        )
        self.assertIsInstance(runner, R.SshRunner)
        self.assertEqual(runner.user, "exemple")
        with self.assertRaises(ValidationError):
            R.runner_for("ftp:x")

    def test_step_result_dict(self):
        self.assertEqual(
            R.StepResult("a", 0, "", 1.23456).to_dict(),
            {
                "step_id": "a",
                "rc": 0,
                "output": "",
                "seconds": 1.235,
                "skipped": False,
            },
        )


class _SeqPopen(FakePopen):
    """FakePopen dont chaque appel prend le résultat suivant de `results`."""

    def __init__(self, results):
        super().__init__()
        self.results = list(results)

    def __call__(self, argv, **kwargs):
        result = self.results.pop(0) if self.results else {}
        proc = FakeProc(argv, kwargs, **result)
        self.calls.append(proc)
        return proc


class TestSecurityRunner(unittest.TestCase):
    """Garde SSH du pare-feu et synchronisation ufw, sans réseau."""

    def ssh(self, popen=None, key=None, sleeps=None):
        return R.SshRunner(
            "erp.example.test",
            user="exemple",
            port=2222,
            key=key,
            popen=popen or FakePopen(),
            control_dir="/tmp/ctl-demo",
            sudo_mode="nopasswd",
            sleep=(sleeps.append if sleeps is not None else lambda s: None),
        )

    def test_fresh_probe_argv_never_reuses_the_master(self):
        argv = self.ssh().fresh_probe_argv(timeout=7, family=6)
        self.assertEqual(["ssh", "-6", "-p", "2222"], argv[:4])
        for option in (
            "ControlMaster=no",
            "ControlPath=none",
            "BatchMode=yes",
            "NumberOfPasswordPrompts=0",
            "ConnectionAttempts=1",
            "ConnectTimeout=7",
        ):
            self.assertIn(option, argv)
        self.assertFalse([a for a in argv if "ControlPersist" in a])
        self.assertNotIn("IdentitiesOnly=yes", argv)
        self.assertEqual(
            ["-T", "--", "exemple@erp.example.test", "true"], argv[-4:]
        )
        self.assertIn("-4", self.ssh().fresh_probe_argv(family=4))

    def _probe_with_family(self, ssh_g, routable=True):
        """fresh_probe(family=4) quand `ssh -G` rend `ssh_g` ; rend
        (argv de la connexion neuve, appels à has_route)."""
        popen = _SeqPopen([{"rc": 0, "out": ssh_g}, {"rc": 0}])
        with mock.patch.object(
            R.probe, "has_route", return_value=routable
        ) as route:
            verdict, _out = self.ssh(popen).fresh_probe(family=4)
        self.assertEqual("ok", verdict)
        self.assertEqual(["ssh", "-G"], popen.calls[0].argv[:2])
        self.assertEqual(2, len(popen.calls))
        return popen.calls[1].argv, route.call_args_list

    def test_fresh_probe_keeps_the_family_on_a_direct_hop(self):
        argv, routes = self._probe_with_family(
            "hostname 192.0.2.10\nproxyjump none\nproxycommand none\n"
        )
        self.assertEqual(["ssh", "-4"], argv[:2])
        self.assertEqual([mock.call("192.0.2.10", 4)], routes)

    def test_fresh_probe_drops_the_family_through_a_proxy_jump(self):
        # -4 passerait aussi au saut ProxyJump, que ce poste peut ne
        # joindre qu'en IPv6.
        for ssh_g in (
            "hostname 192.0.2.20\nproxyjump bastion.example.test\n",
            "hostname 192.0.2.20\nproxycommand ssh -W %h:%p hote-demo\n",
        ):
            argv, routes = self._probe_with_family(ssh_g)
            self.assertNotIn("-4", argv)
            self.assertEqual("ssh", argv[0])
            self.assertEqual([], routes)

    def test_fresh_probe_drops_a_family_without_local_route(self):
        # Poste en IPv6 seul derrière NAT64 : sshd voit une adresse IPv4.
        argv, _routes = self._probe_with_family(
            "hostname erp.example.test\nproxyjump none\n", routable=False
        )
        self.assertNotIn("-4", argv)

    def test_fresh_probe_argv_with_key(self):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory)
        key = os.path.join(directory, "id_exemple")
        with open(key, "w") as handle:
            handle.write("cle inventee")
        argv = self.ssh(key=key).fresh_probe_argv()
        self.assertEqual(
            ["-i", key, "-o", "IdentitiesOnly=yes"],
            argv[argv.index("-i") : argv.index("-i") + 4],
        )

    def test_fresh_probe_stops_at_the_first_reachable(self):
        sleeps = []
        popen = _SeqPopen(
            [
                {
                    "rc": 255,
                    "out": "ssh: connect to host: Connection timed out",
                },
                {
                    "rc": 255,
                    "out": "exemple@erp.example.test: Permission denied",
                },
                {"rc": 0},
            ]
        )
        verdict, _out = self.ssh(popen, sleeps=sleeps).fresh_probe(delay=4)
        self.assertEqual("reachable", verdict)
        self.assertEqual(2, len(popen.calls))
        self.assertEqual([4], sleeps)
        self.assertEqual(subprocess.DEVNULL, popen.calls[0].kwargs["stdin"])

    def action(self, runner, name, args, ctx=None):
        step = P.Step(
            id="a",
            description="d",
            kind="action",
            action=name,
            action_args=args,
        )
        return R.ACTIONS[name](runner, step, {} if ctx is None else ctx)

    def test_confirm_ssh_refused_auth_confirms(self):
        popen = _SeqPopen(
            [{"rc": 255, "out": "Permission denied (publickey)"}]
        )
        rc, out = self.action(
            self.ssh(popen), "firewall.confirm_ssh", {"mode": "ssh"}
        )
        self.assertEqual(0, rc)
        self.assertEqual("A new SSH connection reaches the host", out.key)

    def test_confirm_ssh_blocked_fails(self):
        sleeps = []
        popen = _SeqPopen([{"rc": 255, "out": "Connection timed out"}] * 3)
        rc, out = self.action(
            self.ssh(popen, sleeps=sleeps),
            "firewall.confirm_ssh",
            {"mode": "ssh", "attempts": 3, "delay": 5},
        )
        self.assertEqual(1, rc)
        self.assertIn("rolled back", out.key)
        self.assertEqual([5.0, 5.0], sleeps)

    def test_confirm_prompt_mode(self):
        runner = TableRunner()
        rc, out = self.action(
            runner, "firewall.confirm_ssh", {"mode": "prompt"}
        )
        self.assertEqual(1, rc)
        self.assertIn("No terminal", out.key)
        asked = []
        runner.confirm = lambda m: asked.append(m.key) or True
        with mock.patch.object(runner, "refresh_sudo", return_value=True):
            rc, _out = self.action(
                runner, "firewall.confirm_ssh", {"mode": "prompt"}
            )
        self.assertEqual(0, rc)
        self.assertIn("Open a NEW SSH connection", asked[0])
        with mock.patch.object(runner, "refresh_sudo", return_value=False):
            rc, out = self.action(
                runner, "firewall.confirm_ssh", {"mode": "prompt"}
            )
        self.assertEqual(1, rc)
        self.assertIn("sudo could not be refreshed", out.key)
        runner.confirm = lambda m: False
        rc, _out = self.action(
            runner, "firewall.confirm_ssh", {"mode": "prompt"}
        )
        self.assertEqual(1, rc)
        # Un LocalRunner ne lance pas de connexion SSH.
        rc, _out = self.action(runner, "firewall.confirm_ssh", {"mode": "ssh"})
        self.assertEqual(1, rc)

    def test_refresh_sudo(self):
        self.assertTrue(self.ssh().refresh_sudo())
        self.assertTrue(R.LocalRunner(dry_run=True).refresh_sudo())
        popen = FakePopen(default={"rc": 1})
        local = R.LocalRunner(popen=popen)
        with mock.patch.object(R.os, "geteuid", return_value=1000):
            self.assertFalse(local.refresh_sudo())
        self.assertEqual(["sudo", "-v"], popen.calls[0].argv)

    def ufw_rules(self):
        return [
            {
                "role": "ssh",
                "action": "allow",
                "port": 22,
                "proto": "tcp",
                "source": None,
            },
            {
                "role": "odoo-closed",
                "action": "deny",
                "port": 8069,
                "proto": "tcp",
                "source": None,
            },
        ]

    def test_ufw_sync_sends_ours_and_reports_kept(self):
        runner = TableRunner(
            table=[(["ufw", "show", "added"], (0, "ufw allow 22/tcp\n"))]
        )
        events = []
        rc, _out = self.action(
            runner,
            "firewall.ufw_sync",
            {"rules": self.ufw_rules()},
            ctx={"emit": events.append},
        )
        self.assertEqual(0, rc)
        self.assertEqual(
            "ufw allow 22/tcp", events[0]["message"]["params"]["rule"]
        )
        script = runner.calls[-1]
        self.assertTrue(script["sudo"])
        self.assertEqual(["sh", "-c"], script["argv"][:2])
        self.assertTrue(
            script["argv"][2].startswith("set -e; ufw prepend deny")
        )
        self.assertNotIn("22", script["argv"][2].split("comment")[0])
        # Les bannissements de fail2ban repassent au-dessus des nôtres.
        self.assertTrue(
            script["argv"][2].endswith(
                "; systemctl try-restart fail2ban || true"
            )
        )

    def test_ufw_sync_conflict_and_in_place(self):
        runner = TableRunner(
            table=[(["ufw", "show", "added"], (0, "ufw allow 8069/tcp\n"))]
        )
        rc, out = self.action(
            runner, "firewall.ufw_sync", {"rules": self.ufw_rules()}
        )
        self.assertEqual(1, rc)
        self.assertIn("conflicts", out.key)
        self.assertEqual(1, len(runner.calls))
        ours = "ufw allow 22/tcp comment 'erplibre:ssh:allow:tcp/22:any'\n"
        runner = TableRunner(table=[(["ufw", "show", "added"], (0, ours))])
        rc, out = self.action(
            runner, "firewall.ufw_sync", {"rules": self.ufw_rules()[:1]}
        )
        self.assertEqual(0, rc)
        self.assertEqual(
            "The ERPLibre ufw rules are already in place", out.key
        )


class TestConnexionEtTerminal(unittest.TestCase):
    """alive() et sudo_needs_terminal() : jamais de question, jamais de
    vraie connexion (popen factice)."""

    def ssh(self, popen, **kw):
        kw.setdefault("sudo_mode", "nopasswd")
        return R.SshRunner(
            "203.0.113.10",
            user="exemple",
            port=2222,
            popen=popen,
            control_dir="/tmp/ctl-demo",
            **kw,
        )

    def test_local_toujours_vivant(self):
        popen = FakePopen(default={"rc": 255})
        self.assertTrue(R.LocalRunner(popen=popen).alive())
        self.assertEqual([], popen.calls)

    def test_ssh_alive_check_sans_question(self):
        popen = FakePopen()
        self.assertTrue(self.ssh(popen).alive())
        call = popen.calls[0]
        self.assertEqual(
            call.argv[-4:], ["-O", "check", "--", "exemple@203.0.113.10"]
        )
        self.assertIn("-O", call.argv)
        self.assertIn("BatchMode=yes", call.argv)
        for name in ("stdin", "stdout", "stderr"):
            self.assertIs(call.kwargs[name], subprocess.DEVNULL)

    def test_ssh_alive_faux_sur_echec(self):
        self.assertFalse(self.ssh(FakePopen(default={"rc": 255})).alive())
        popen = FakePopen(default={"hang": True})
        self.assertFalse(self.ssh(popen).alive())
        self.assertTrue(popen.calls[0].killed)
        popen = FakePopen(script=[(["ssh"], FileNotFoundError("ssh"))])
        self.assertFalse(self.ssh(popen).alive())

    def test_local_sudo_needs_terminal(self):
        with mock.patch.object(R.os, "geteuid", return_value=1000):
            runner = R.LocalRunner(popen=FakePopen())
            self.assertFalse(runner.sudo_needs_terminal())
            runner = R.LocalRunner(popen=FakePopen(default={"rc": 1}))
            self.assertTrue(runner.sudo_needs_terminal())
        with mock.patch.object(R.os, "geteuid", return_value=0):
            popen = FakePopen(default={"rc": 1})
            self.assertFalse(R.LocalRunner(popen=popen).sudo_needs_terminal())

    def test_ssh_sudo_needs_terminal_selon_le_mode(self):
        popen = FakePopen(default={"rc": 0})
        self.assertTrue(self.ssh(popen, sudo_mode="tty").sudo_needs_terminal())
        # Un ticket sudo encore valide ne change rien : le mode décide.
        self.assertEqual([], popen.calls)
        runner = self.ssh(FakePopen(default={"rc": 1}))
        self.assertFalse(runner.sudo_needs_terminal())
        popen = FakePopen(default={"out": "user=exemple\nsudo_nopasswd=0\n"})
        self.assertTrue(self.ssh(popen, sudo_mode=None).sudo_needs_terminal())


class _LongueEtape(FakePopen):
    """FakePopen dont `make` dure jusqu'à ce qu'un `sudo -n -v` soit lancé
    pendant qu'elle tourne, ou au plus `limite` secondes."""

    def __init__(self, limite=2.0, **kw):
        super().__init__(**kw)
        self.limite = limite
        self.pendant_make = []

    def __call__(self, argv, **kwargs):
        proc = super().__call__(argv, **kwargs)
        if argv[:1] == ["make"]:
            fin = time.monotonic() + self.limite
            while time.monotonic() < fin and not self.pendant_make:
                self.pendant_make = [
                    c.argv
                    for c in self.calls
                    if c.argv == ["sudo", "-n", "-v"]
                ]
                time.sleep(0.005)
        return proc


class TestTicketSudoEntretenu(unittest.TestCase):
    """Mode « cached » : le ticket pris avant le plan est prolongé pendant
    les longues étapes sans sudo, sans jamais rien demander."""

    def plan_long(self):
        return plan_of(
            P.Step(
                id="install",
                description="d",
                argv=["make", "install_odoo_18"],
            ),
            P.Step(
                id="unit-reload",
                description="d",
                argv=["systemctl", "daemon-reload"],
                needs_sudo=True,
            ),
        )

    def appliquer(self, popen, uid=1000, sudo_mode="cached"):
        runner = R.LocalRunner(popen=popen, sudo_mode=sudo_mode)
        with mock.patch.object(R, "SUDO_KEEPALIVE_SECONDS", 0.01):
            with mock.patch.object(R.os, "geteuid", return_value=uid):
                results = runner.apply(self.plan_long())
        return results

    def test_ticket_prolonge_pendant_une_longue_etape(self):
        popen = _LongueEtape()
        results = self.appliquer(popen)
        self.assertEqual([r.rc for r in results], [0, 0])
        self.assertEqual(popen.pendant_make, [["sudo", "-n", "-v"]])
        prolongations = [
            c for c in popen.calls if c.argv == ["sudo", "-n", "-v"]
        ]
        # Jamais au terminal : stdin fermé, sortie capturée.
        self.assertIs(prolongations[0].kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(prolongations[0].kwargs["stdout"], subprocess.PIPE)
        self.assertNotIn(["sudo", "-v"], [c.argv for c in popen.calls])

    def test_le_fil_s_arrete_avec_le_plan(self):
        popen = _LongueEtape()
        self.appliquer(popen)
        avant = len(popen.calls)
        time.sleep(0.05)
        self.assertEqual(len(popen.calls), avant)

    def test_aucun_entretien_hors_du_mode_cached_ou_pour_root(self):
        for mode, uid in (("nopasswd", 1000), ("tty", 1000), ("cached", 0)):
            popen = _LongueEtape(limite=0.05)
            self.appliquer(popen, uid=uid, sudo_mode=mode)
            self.assertEqual(popen.pendant_make, [], mode)


class TestRootSansSudo(unittest.TestCase):
    """root (euid 0, ou faits uid=0) n'a besoin d'aucun préfixe sudo : un
    hôte sans le paquet sudo garde toutes ses étapes privilégiées."""

    def test_local_root_lance_sans_sudo(self):
        popen = FakePopen(script=[(["sudo"], FileNotFoundError("sudo"))])
        runner = R.LocalRunner(popen=popen)
        with mock.patch.object(R.os, "geteuid", return_value=0):
            self.assertTrue(runner.sudo_ready())
            rc, _out = runner.run(["nginx", "-t"], sudo=True)
        self.assertEqual(rc, 0)
        self.assertEqual([c.argv for c in popen.calls], [["nginx", "-t"]])

    def ssh(self, popen, **kw):
        return R.SshRunner(
            "203.0.113.10",
            port=2222,
            popen=popen,
            control_dir="/tmp/ctl-demo",
            **kw,
        )

    def test_ssh_root_d_apres_les_faits(self):
        popen = FakePopen(
            default={"out": "user=root\nuid=0\nsudo_nopasswd=0\n"}
        )
        runner = self.ssh(popen, user="exemple", sudo_mode=None)
        self.assertNotEqual(runner.effective_sudo_mode(), "tty")
        self.assertFalse(runner.sudo_needs_terminal())
        runner.run(["nginx", "-t"], sudo=True)
        derniere = popen.calls[-1].argv
        self.assertEqual(derniere[-1], "nginx -t")
        self.assertNotIn("-t", derniere[:-1])

    def test_ssh_utilisateur_root_meme_en_mode_tty(self):
        popen = FakePopen()
        runner = self.ssh(popen, user="root", sudo_mode="tty")
        runner.run(["nginx", "-t"], sudo=True)
        self.assertEqual(len(popen.calls), 1)
        self.assertEqual(popen.calls[0].argv[-1], "nginx -t")
        self.assertEqual(
            runner.remote_command(["nginx", "-t"], sudo=True), "nginx -t"
        )


class TestSaisieSudoAuTerminal(unittest.TestCase):
    """Mode « tty » sur SSH : la saisie du mot de passe se fait pendant
    l'appel `ssh -t` ; un délai court ne la coupe pas, un délai qui expire
    laisse le terminal propre, et un retour arrière ne prend jamais un
    échec de sudo pour une sauvegarde absente."""

    def test_ssh_t_sans_delai_de_capture(self):
        runner = R.SshRunner(
            "203.0.113.10",
            user="exemple",
            popen=FakePopen(),
            control_dir="/tmp/ctl-demo",
            sudo_mode="tty",
        )
        appels = []

        def fake_exec(full, **kw):
            appels.append((full, kw["timeout"]))
            return 0, "/home/exemple/.cache/erplibre-deploy/F\n"

        runner._exec = fake_exec
        self.assertTrue(runner.exists("/etc/nginx/x.conf.bak-TS", sudo=True))
        interactifs = [t for full, t in appels if "-t" in full[:-1]]
        self.assertEqual(interactifs, [None])

    def test_la_commande_garde_sa_borne_sur_l_hote(self):
        # Le délai de l'étape passe à `timeout` sous sudo : la commande
        # reste bornée, la saisie du mot de passe ne l'est pas.
        runner = R.SshRunner(
            "203.0.113.10",
            user="exemple",
            popen=FakePopen(),
            control_dir="/tmp/ctl-demo",
            sudo_mode="tty",
        )
        appels = []

        def fake_exec(full, **kw):
            appels.append((full, kw["timeout"]))
            return 0, "/home/exemple/.cache/erplibre-deploy/F\n"

        runner._exec = fake_exec
        runner.run(["certbot", "renew"], sudo=True, timeout=900)
        (remote, delai), = [(f[-1], t) for f, t in appels if "-t" in f[:-1]]
        self.assertIsNone(delai)
        self.assertIn("sudo timeout -k 10 900 certbot renew < /dev/null", remote)

    def test_delai_expire_termine_avant_de_tuer(self):
        popen = FakePopen(default={"hang": True})
        runner = R.LocalRunner(popen=popen)
        self.assertEqual(runner.run(["slow"], tty=True, timeout=1)[0], 124)
        self.assertTrue(popen.calls[0].terminated)
        self.assertFalse(popen.calls[0].killed)

    def test_restauration_ne_supprime_pas_sur_un_test_en_echec(self):
        path = "/etc/nginx/sites-available/x.conf"
        runner = TableRunner(
            files={path + ".bak-TS": "old", path: "new"},
            table=[(["test", "-e"], (124, "timeout"))],
        )
        ctx = {"ts": "TS"}
        step = P.Step(
            id="r",
            description="d",
            kind="action",
            action="file.restore",
            action_args={"path": path, "link": None, "sudo": True},
        )
        R.ACTIONS["file.restore"](runner, step, ctx)
        self.assertFalse(any(c[0] == "rm" for c in runner.commands()))

    def test_restauration_en_une_commande(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        path = os.path.join(tmp, "x.conf")
        link = os.path.join(tmp, "x-lien.conf")
        step = P.Step(
            id="r",
            description="d",
            kind="action",
            action="file.restore",
            action_args={"path": path, "link": link, "sudo": False},
        )
        runner = R.LocalRunner()
        with open(path, "w") as handle:
            handle.write("nouveau")
        with open(path + ".bak-TS", "w") as handle:
            handle.write("ancien")
        os.symlink(path, link)
        rc, _out = R.ACTIONS["file.restore"](runner, step, {"ts": "TS"})
        self.assertEqual(rc, 0)
        with open(path) as handle:
            self.assertEqual(handle.read(), "ancien")
        self.assertTrue(os.path.lexists(link))
        rc, _out = R.ACTIONS["file.restore"](runner, step, {"ts": "AUTRE"})
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.lexists(path))
        self.assertFalse(os.path.lexists(link))


class _HoteLocal:
    """`popen` d'un SshRunner qui joue la commande distante sous `sh` en
    local : l'argv ssh se réduit à son dernier mot, HOME pointe sur un
    répertoire temporaire et un faux sudo, en tête du PATH, lance sa
    commande après un avertissement sur stderr."""

    AVERTISSEMENT = "sudo: unable to resolve host hote-demo"

    def __init__(self, home):
        self.home = home
        stubs = os.path.join(home, "bin")
        os.mkdir(stubs)
        sudo = os.path.join(stubs, "sudo")
        with open(sudo, "w") as handle:
            handle.write(
                '#!/bin/sh\necho "%s" >&2\nexec "$@"\n' % self.AVERTISSEMENT
            )
        os.chmod(sudo, 0o755)
        self.env = dict(
            os.environ,
            HOME=home,
            PATH=stubs + os.pathsep + os.environ.get("PATH", ""),
        )

    def __call__(self, argv, **kwargs):
        kwargs.pop("cwd", None)
        return subprocess.Popen(
            ["sh", "-c", argv[-1]], cwd=self.home, env=self.env, **kwargs
        )


class TestSudoTtyStdoutSeul(unittest.TestCase):
    """En mode « tty », `run_stdout` rend stdout seul, comme ailleurs :
    l'avertissement de sudo ne finit pas dans un contenu de fichier ; il
    devient le message sur échec. « merge » garde les deux flux."""

    def runner(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home)
        hote = _HoteLocal(home)
        runner = R.SshRunner(
            "203.0.113.10",
            user="exemple",
            popen=hote,
            control_dir=os.path.join(home, "ctl"),
            sudo_mode="tty",
        )
        self.stage = os.path.join(home, ".cache", "erplibre-deploy")
        return runner, hote

    def test_stdout_seul_sans_stderr(self):
        runner, hote = self.runner()
        conf = os.path.join(hote.home, "odoo.conf")
        with open(conf, "w") as handle:
            handle.write("[options]\nhttp_port = 8069\n")
        rc, out = runner.run_stdout(["cat", "--", conf], sudo=True)
        self.assertEqual(rc, 0)
        self.assertEqual(out, "[options]\nhttp_port = 8069\n")
        self.assertEqual(os.listdir(self.stage), [])

    def test_stderr_rendu_sur_echec(self):
        runner, hote = self.runner()
        absent = os.path.join(hote.home, "absent.conf")
        rc, out = runner.run_stdout(["cat", "--", absent], sudo=True)
        self.assertNotEqual(rc, 0)
        self.assertIn(hote.AVERTISSEMENT, out)
        self.assertIn("absent.conf", out)
        self.assertEqual(os.listdir(self.stage), [])

    def test_merge_garde_les_deux_flux(self):
        runner, hote = self.runner()
        rc, out = runner.run(["echo", "sortie"], sudo=True)
        self.assertEqual(rc, 0)
        self.assertIn("sortie", out)
        self.assertIn(hote.AVERTISSEMENT, out)
        self.assertEqual(os.listdir(self.stage), [])


if __name__ == "__main__":
    unittest.main()
