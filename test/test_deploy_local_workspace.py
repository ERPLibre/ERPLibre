#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La découverte des workspaces, sur un hôte simulé en mémoire.

Ce que ces tests gardent :

- la sonde par défaut lit la machine locale ; celle d'un exécuteur ne met
  jamais un chemin ni un motif dans le texte d'un script shell ;
- un workspace se reconnaît par son marqueur, puis par ses fichiers (git :
  run.sh et config.conf ; docker : un compose qui tourne une image
  ERPLibre, même interpolée depuis le .env) ;
- un enregistrement relit ports, workers, queue_job, dbfilter, vhost,
  certificat et unité dans les VRAIS fichiers, et l'état réel (ports,
  conteneurs, service) par des sondes qui ne demandent jamais de mot de
  passe ;
- les avertissements : port, projet, unité ou vhost partagé, queue_job
  sans db_name, .env lisible par tous, admin_passwd en clair, gevent_port
  absent, compose édité à la main ;
- un workspace cassé reste listé, en mode « unknown », avec un
  avertissement ;
- l'enregistrement se sérialise en JSON sans le mot de passe de la base.

Tout est inventé : /home/exemple, example.test, les jetons.
"""

import fnmatch
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

from script.deploy_local import (
    common,
    compose,
    fail2ban,
    firewall,
    nginx_vhost,
    odoo_conf,
    workspace,
)
from script.deploy_local import plan as P
from script.deploy_local.common import HostFacts, Message, Ports

HOME = "/home/exemple"
GIT_WS = HOME + "/erplibre_demo"
DOCKER_WS = HOME + "/erplibre_docker"
DB_PASSWORD = "motdepasse-invente-0123456789"
IMAGE = "docker.io/technolibre/erplibre:1.8.0_odoo_18.0_abc1234"

GIT_CONF = """[options]
; commentaire conservé
admin_passwd = admin
db_host = False
http_port = 8169
gevent_port = 8172
http_interface = 127.0.0.1
workers = 4
max_cron_threads = 1
limit_memory_soft = 2147483648
limit_time_real = 1200
dbfilter = ^%d$
list_db = False
proxy_mode = True
server_wide_modules = base,web,queue_job

[queue_job]
channels = root:2
"""

UNIT = """[Unit]
Description=ERPLibre

[Service]
Type=simple
User=exemple
WorkingDirectory={ws}
ExecStart=/bin/bash {ws}/run.sh

[Install]
WantedBy=multi-user.target
"""

ENDDATE = "notAfter=Mar  1 12:00:00 2027 GMT\n"


class FakeHost:
    """Un hôte en mémoire : fichiers, permissions et réponses de commandes.

    `commands` associe un tuple d'argv à (code, sortie) ; une commande
    inconnue rend 127, comme un binaire absent. `calls` garde chaque argv.
    """

    def __init__(self):
        self.files = {}
        self.dirs = set()
        self.modes = {}
        self.commands = {}
        self.calls = []

    def add_file(self, path, text, mode=0o644):
        self.files[path] = text
        self.modes[path] = mode
        self.add_dir(os.path.dirname(path))

    def add_dir(self, path):
        while path and path != "/":
            self.dirs.add(path)
            path = os.path.dirname(path)

    def read(self, path):
        return self.files.get(path)

    def listdir(self, path):
        prefix = path.rstrip("/") + "/"
        names = set()
        for item in list(self.files) + list(self.dirs):
            if item.startswith(prefix):
                names.add(item[len(prefix) :].split("/", 1)[0])
        return sorted(names)

    def isdir(self, path):
        return path in self.dirs

    def isfile(self, path):
        return path in self.files

    def glob(self, pattern):
        depth = pattern.count("/")
        return sorted(
            p
            for p in set(self.files) | self.dirs
            if p.count("/") == depth and fnmatch.fnmatch(p, pattern)
        )

    def capture(self, argv, timeout=10):
        argv = tuple(argv)
        self.calls.append(argv)
        if argv[:3] == ("stat", "-c", "%a") and argv[-1] in self.modes:
            return 0, format(self.modes[argv[-1]], "o") + "\n"
        return self.commands.get(argv, (127, "not found"))

    def probe(self, facts=None, sudo_n=True):
        return workspace.Probe(
            capture=self.capture,
            read_file=self.read,
            listdir=self.listdir,
            isdir=self.isdir,
            isfile=self.isfile,
            glob=self.glob,
            home=HOME,
            sudo_n=sudo_n,
            facts=facts,
        )

    def ran(self, first):
        return [c for c in self.calls if c[0] == first]


def docker_facts(**kw):
    values = dict(
        target="local",
        user="exemple",
        home=HOME,
        compose_cmd=["docker", "compose"],
        container_cmd=["docker"],
        container_runtime="docker",
        docker_without_sudo=True,
        rootless=False,
    )
    values.update(kw)
    return HostFacts(**values)


def compose_spec(**kw):
    values = dict(
        project="erplibre_docker",
        image=IMAGE,
        odoo_version="18.0",
        ports=Ports(http=8269, longpolling=8272, xmlrpcs=None),
        odoo_args=[
            "--workers=2",
            "--max-cron-threads=1",
            "--limit-time-real=600",
            "--proxy-mode",
            "--db-filter=^%d$",
            "--load=base,web,queue_job",
        ],
        queue_job_channels="root:2",
    )
    values.update(kw)
    return compose.ComposeSpec(**values)


def add_git_workspace(host, ws=GIT_WS, conf=GIT_CONF, unit=True):
    host.add_file(ws + "/run.sh", "#!/bin/bash\n", 0o755)
    host.add_file(ws + "/.odoo-version", "18.0\n")
    host.add_file(ws + "/.erplibre-version", "odoo18.0_python3.12.16\n")
    host.add_file(ws + "/.erplibre-semver-version", "1.8.0")
    if conf is not None:
        host.add_file(ws + "/config.conf", conf, 0o644)
    if unit:
        name = "erplibre_" + os.path.basename(ws) + ".service"
        host.add_file("/etc/systemd/system/" + name, UNIT.format(ws=ws), 0o644)


def add_docker_workspace(host, ws=DOCKER_WS, spec=None, env_mode=0o600):
    spec = spec or compose_spec()
    host.add_file(ws + "/docker-compose.yml", compose.render_compose(spec))
    env = compose.render_env(spec, common.Secret(DB_PASSWORD)).reveal()
    host.add_file(ws + "/.env", env, env_mode)
    return spec


def add_vhost(host, ports, domains, ssl_mode="certbot_dns", name=None):
    spec = nginx_vhost.VhostSpec(
        domains=domains,
        http_port=ports[0],
        longpolling_port=ports[1],
        ssl_mode=ssl_mode,
        name=name,
    )
    path = "/etc/nginx/sites-enabled/erplibre_dl_%s.conf" % spec.base_name()
    host.add_file(path, nginx_vhost.render_vhost(spec))
    return path


# --------------------------------------------------------------------------- #
class TestProbeLocal(unittest.TestCase):
    def test_defaults_read_the_local_machine(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.mkdir(os.path.join(tmp, "erplibre_a"))
            os.mkdir(os.path.join(tmp, "autre"))
            with open(os.path.join(tmp, "erplibre_a", "f.txt"), "w") as f:
                f.write("bonjour")
            probe = workspace.Probe(home=tmp)
            self.assertEqual(probe.expand("~/x"), tmp + "/x")
            self.assertEqual(probe.expand("/abs"), "/abs")
            self.assertEqual(
                probe.glob("~/erplibre*"), [os.path.join(tmp, "erplibre_a")]
            )
            self.assertTrue(probe.is_dir(tmp + "/erplibre_a"))
            self.assertTrue(probe.is_file(tmp + "/erplibre_a/f.txt"))
            self.assertEqual(probe.read(tmp + "/erplibre_a/f.txt"), "bonjour")
            self.assertIsNone(probe.read(tmp + "/absent"))
            self.assertEqual(probe.ls(tmp), ["autre", "erplibre_a"])
            self.assertEqual(probe.ls(tmp + "/absent"), [])
            os.chmod(tmp + "/erplibre_a/f.txt", 0o640)
            self.assertEqual(probe.file_mode(tmp + "/erplibre_a/f.txt"), 0o640)

    def test_failing_primitives_never_raise(self):
        def boom(*_a, **_k):
            raise OSError("refus")

        probe = workspace.Probe(
            capture=boom,
            read_file=boom,
            listdir=boom,
            isdir=boom,
            isfile=boom,
            glob=boom,
            home=HOME,
        )
        self.assertIsNone(probe.read("/x"))
        self.assertEqual(probe.ls("/x"), [])
        self.assertFalse(probe.is_dir("/x"))
        self.assertFalse(probe.is_file("/x"))
        self.assertEqual(probe.glob("/x*"), [])
        self.assertEqual(probe.run(["true"])[0], 127)
        self.assertIsNone(probe.file_mode("/x"))


class FakeRunner:
    def __init__(self, home=HOME, answers=None):
        self.calls = []
        self.answers = answers or {}
        self._facts = HostFacts(home=home, user="exemple")

    def facts(self, refresh=False):
        return self._facts

    def capture(self, argv, *, sudo=False, timeout=10, stdin=None):
        self.calls.append(list(argv))
        return self.answers.get(tuple(argv), (1, ""))


class TestProbeFromRunner(unittest.TestCase):
    def test_user_text_is_only_a_positional_argument(self):
        path = "/home/exemple/a b;rm -rf $HOME"
        runner = FakeRunner(
            answers={
                ("cat", "--", path): (0, "contenu"),
                ("ls", "-1A", "--", path): (0, "x\n.y\n"),
                ("test", "-d", path): (0, ""),
            }
        )
        probe = workspace.Probe.from_runner(runner)
        self.assertEqual(probe.read(path), "contenu")
        self.assertEqual(probe.ls(path), ["x", ".y"])
        self.assertTrue(probe.is_dir(path))
        self.assertFalse(probe.is_file(path))
        probe.glob("~/erplibre*")
        glob_call = runner.calls[-1]
        self.assertEqual(
            glob_call,
            ["sh", "-c", workspace.GLOB_SCRIPT, "sh", HOME + "/erplibre*"],
        )
        for call in runner.calls:
            if call[0] == "sh":
                self.assertNotIn("erplibre", call[2])
        self.assertIs(probe.facts, runner.facts())
        self.assertEqual(probe.home, HOME)

    def test_failed_command_reads_nothing(self):
        probe = workspace.Probe.from_runner(FakeRunner())
        self.assertIsNone(probe.read("/x"))
        self.assertEqual(probe.ls("/x"), [])
        self.assertEqual(probe.glob("/x*"), [])

    def test_unknown_home_is_left_to_the_remote_shell(self):
        runner = FakeRunner(home="")
        probe = workspace.Probe.from_runner(runner)
        self.assertIsNone(probe.home)
        probe.glob("~/erplibre*")
        self.assertEqual(runner.calls[-1][-1], "~/erplibre*")

    def test_glob_script_globs_and_expands_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("erplibre_a", "erplibre_b", "autre"):
                os.mkdir(os.path.join(tmp, name))
            argv = ["sh", "-c", workspace.GLOB_SCRIPT, "sh"]
            rc, out = common.run_capture(argv + [tmp + "/erplibre*"])
            self.assertEqual(rc, 0)
            self.assertEqual(
                out.split(), [tmp + "/erplibre_a", tmp + "/erplibre_b"]
            )
            rc, out = common.run_capture(
                argv + ["~/erplibre_b"], env={"HOME": tmp}
            )
            self.assertEqual(out.split(), [tmp + "/erplibre_b"])
            rc, out = common.run_capture(argv + [tmp + "/rien*"])
            self.assertEqual(out, "")


# --------------------------------------------------------------------------- #
class TestDetect(unittest.TestCase):
    def setUp(self):
        self.host = FakeHost()
        self.probe = self.host.probe()

    def test_marker_wins(self):
        add_git_workspace(self.host, unit=False)
        self.host.add_file(
            GIT_WS + "/" + common.WORKSPACE_MARKER,
            common.marker_content(mode="docker"),
        )
        self.assertEqual(
            workspace.detect_mode(GIT_WS, self.probe), ("docker", "marker")
        )

    def test_invalid_marker_falls_back_to_files(self):
        add_git_workspace(self.host, unit=False)
        self.host.add_file(GIT_WS + "/" + common.WORKSPACE_MARKER, "{oups")
        self.assertEqual(
            workspace.detect_mode(GIT_WS, self.probe), ("git", "files")
        )

    def test_git_by_files(self):
        ws = HOME + "/erplibre_bin"
        self.host.add_file(ws + "/run.sh", "")
        self.assertEqual(
            workspace.detect_mode(ws, self.probe), ("unknown", "files")
        )
        self.host.add_file(ws + "/odoo18.0/odoo/odoo-bin", "")
        self.assertEqual(
            workspace.detect_mode(ws, self.probe), ("git", "files")
        )

    def test_generated_compose_is_docker(self):
        add_docker_workspace(self.host)
        self.assertEqual(
            workspace.detect_mode(DOCKER_WS, self.probe), ("docker", "files")
        )
        self.assertTrue(workspace.is_workspace(DOCKER_WS, self.probe))

    def test_foreign_compose_is_not_a_workspace(self):
        ws = HOME + "/autre"
        self.host.add_file(
            ws + "/compose.yaml",
            "services:\n  web:\n    image: docker.io/library/nginx:1\n",
        )
        self.assertEqual(
            workspace.detect_mode(ws, self.probe), ("unknown", "files")
        )
        self.assertFalse(workspace.is_workspace(ws, self.probe))

    def test_missing_directory(self):
        self.assertFalse(workspace.is_workspace(HOME + "/rien", self.probe))


# --------------------------------------------------------------------------- #
class TestIndexes(unittest.TestCase):
    def test_units(self):
        host = FakeHost()
        add_git_workspace(host)
        host.add_file(
            HOME + "/.config/systemd/user/odoo_perso.service",
            "[Service]\nWorkingDirectory=-" + HOME + "/erplibre_perso/\n"
            "ExecStart=/bin/true\n",
        )
        host.add_file("/etc/systemd/system/README", "pas une unité")
        units = workspace.index_units(host.probe())
        self.assertEqual(
            [(u["unit"], u["scope"]) for u in units],
            [
                ("erplibre_erplibre_demo.service", "system"),
                ("odoo_perso.service", "user"),
            ],
        )
        self.assertEqual(units[0]["working_directory"], GIT_WS)
        self.assertEqual(
            units[1]["working_directory"], HOME + "/erplibre_perso"
        )

    def test_unit_for(self):
        units = [
            {
                "unit": "a.service",
                "working_directory": "/srv/x",
                "exec_start": "/bin/bash " + GIT_WS + "2/run.sh",
            },
            {
                "unit": "b.service",
                "working_directory": "",
                "exec_start": "/bin/bash " + GIT_WS + "/run.sh --x",
            },
            {
                "unit": "c.service",
                "working_directory": HOME + "/autre",
                "exec_start": "",
            },
        ]
        self.assertEqual(
            workspace.unit_for(GIT_WS, units)["unit"], "b.service"
        )
        self.assertEqual(
            workspace.unit_for(HOME + "/autre/", units)["unit"], "c.service"
        )
        self.assertIsNone(workspace.unit_for(HOME + "/erplibre", units))

    def test_nginx_index_and_match(self):
        host = FakeHost()
        add_vhost(host, (8169, 8172), ["example.test"], ssl_mode="none")
        host.add_file("/etc/nginx/conf.d/notes.txt", "server { oups")
        host.add_file(
            "/etc/nginx/conf.d/autre.conf",
            "server {\n  server_name autre.example.test;\n"
            "  location / { proxy_pass http://127.0.0.1:9000; }\n}\n",
        )
        # Une sauvegarde ou un fichier temporaire d'écriture n'est pas un
        # second vhost du workspace.
        path = add_vhost(host, (8169, 8172), ["example.test"], ssl_mode="none")
        host.add_file(path + ".bak-20260101-000000", host.files[path])
        host.add_file(path + ".tmp.4242", host.files[path])
        index = workspace.index_nginx(host.probe())
        self.assertEqual(len(index), 2)
        mine = workspace.match_vhosts(
            {"http": 8169, "longpolling": 8172, "xmlrpcs": None}, index
        )
        self.assertEqual([v.server_names for v in mine], [["example.test"]])
        self.assertEqual(
            workspace.match_vhosts({"http": 1, "longpolling": None}, index), []
        )


# --------------------------------------------------------------------------- #
class TestCertificates(unittest.TestCase):
    CERT = "/etc/letsencrypt/live/example.test/fullchain.pem"
    NOW = datetime(2027, 2, 1, 12, 0, tzinfo=timezone.utc)

    def argv(self):
        return tuple(
            ["openssl", "x509", "-enddate", "-noout", "-in", self.CERT]
        )

    def test_direct_read(self):
        host = FakeHost()
        host.commands[self.argv()] = (0, ENDDATE)
        status = workspace.cert_status(self.CERT, host.probe(), now=self.NOW)
        self.assertEqual(status["days_left"], 28)
        self.assertTrue(status["readable"])
        self.assertEqual(status["not_after"], "2027-03-01T12:00:00+00:00")
        self.assertEqual(host.ran("sudo"), [])

    def test_sudo_n_fallback_never_prompts(self):
        host = FakeHost()
        host.commands[self.argv()] = (1, "Permission denied")
        host.commands[("sudo", "-n") + self.argv()] = (0, ENDDATE)
        status = workspace.cert_status(self.CERT, host.probe(), now=self.NOW)
        self.assertTrue(status["readable"])
        self.assertEqual(host.ran("sudo")[0][:2], ("sudo", "-n"))

    def test_failure_and_no_sudo(self):
        host = FakeHost()
        host.commands[self.argv()] = (1, "Permission denied")
        status = workspace.cert_status(self.CERT, host.probe(sudo_n=False))
        self.assertEqual(
            status,
            {
                "path": self.CERT,
                "not_after": None,
                "days_left": None,
                "readable": False,
            },
        )
        self.assertEqual(host.ran("sudo"), [])

    def test_ssl_mode_inference(self):
        host = FakeHost()
        probe = host.probe()
        vh = nginx_vhost.VhostInfo

        def mode(cert, tls=True):
            return workspace._infer_ssl_mode(
                [vh(path="/x", tls=tls, cert_path=cert)], probe
            )

        self.assertIsNone(workspace._infer_ssl_mode([], probe))
        self.assertEqual(mode(None, tls=False), "none")
        self.assertEqual(mode(self.CERT), "certbot_nginx")
        host.add_file(
            "/etc/letsencrypt/renewal/example.test.conf",
            "version = 2.0\n[renewalparams]\nauthenticator = dns-cloudflare\n",
        )
        self.assertEqual(mode(self.CERT), "certbot_dns")
        self.assertEqual(
            mode("/etc/ssl/erplibre/example_test/server.crt"), "internal_ca"
        )
        self.assertEqual(
            mode("/etc/ssl/erplibre/example_test/fullchain.pem"), "selfsigned"
        )
        self.assertEqual(mode("/srv/certs/example.crt"), "existing")


# --------------------------------------------------------------------------- #
class TestContainers(unittest.TestCase):
    def test_parse_lines_array_and_podman(self):
        lines = (
            "WARN[0000] avertissement\n"
            '{"Name":"p-ERPLibre-1","Service":"ERPLibre","State":"running"}\n'
            '{"Name":"p-db-1","Service":"db","State":"exited"}\n'
        )
        self.assertEqual(
            workspace.parse_containers(lines),
            [
                {
                    "name": "p-ERPLibre-1",
                    "service": "ERPLibre",
                    "state": "running",
                },
                {"name": "p-db-1", "service": "db", "state": "exited"},
            ],
        )
        podman = json.dumps(
            [
                {
                    "Names": ["p_ERPLibre_1"],
                    "State": "running",
                    "Labels": {"com.docker.compose.service": "ERPLibre"},
                }
            ]
        )
        self.assertEqual(
            workspace.parse_containers(podman),
            [
                {
                    "name": "p_ERPLibre_1",
                    "service": "ERPLibre",
                    "state": "running",
                }
            ],
        )
        docker_ps = json.dumps(
            {
                "Names": "p-db-1",
                "State": "running",
                "Labels": "a=b,com.docker.compose.service=db",
            }
        )
        self.assertEqual(
            workspace.parse_containers(docker_ps)[0]["service"], "db"
        )
        self.assertEqual(workspace.parse_containers(""), [])
        self.assertEqual(workspace.parse_containers("[oups"), [])

    def record(self):
        return workspace.WorkspaceRecord(
            path=DOCKER_WS,
            mode="docker",
            compose_project="erplibre_docker",
            ports={"http": 8269, "longpolling": 8272, "xmlrpcs": None},
        )

    def test_compose_ps_with_sudo_and_docker_host(self):
        host = FakeHost()
        facts = docker_facts(docker_without_sudo=False)
        self.assertTrue(facts.engine_sudo)
        compose_ps = (
            "sudo",
            "-n",
            "docker",
            "compose",
            "-f",
            DOCKER_WS + "/docker-compose.yml",
            "-p",
            "erplibre_docker",
            "ps",
            "--all",
            "--format",
            "json",
        )
        host.commands[compose_ps] = (
            0,
            '{"Name":"x","Service":"ERPLibre","State":"running"}',
        )
        state = workspace.live_state(self.record(), host.probe(facts), [8269])
        self.assertEqual(
            state["listening"], {"http": True, "longpolling": False}
        )
        self.assertTrue(state["service_active"])
        self.assertEqual(len(state["containers"]), 1)

        # Sans sudo permis, rien n'est tenté.
        host.calls.clear()
        state = workspace.live_state(
            self.record(), host.probe(facts, sudo_n=False), [8269]
        )
        self.assertIsNone(state["containers"])
        self.assertEqual(host.ran("sudo"), [])

        rootless = docker_facts(
            rootless=True, docker_host="unix:///run/user/1000/docker.sock"
        )
        host.calls.clear()
        workspace.live_state(self.record(), host.probe(rootless), [])
        self.assertEqual(
            host.calls[0][:2],
            ("env", "DOCKER_HOST=unix:///run/user/1000/docker.sock"),
        )

    def test_container_cmd_fallback_tries_podman_label(self):
        host = FakeHost()
        facts = docker_facts(
            compose_cmd=None,
            container_cmd=["podman"],
            container_runtime="podman",
            rootless=True,
        )
        base = ("podman", "ps", "-a", "--format", "json", "--filter")
        host.commands[
            base + ("label=com.docker.compose.project=erplibre_docker",)
        ] = (
            0,
            "[]",
        )
        host.commands[
            base + ("label=io.podman.compose.project=erplibre_docker",)
        ] = (
            0,
            '[{"Names":["a"],"State":"exited","Labels":{}}]',
        )
        state = workspace.live_state(self.record(), host.probe(facts), [])
        self.assertEqual(state["containers"][0]["state"], "exited")
        self.assertFalse(state["service_active"])

    def test_unknown_facts_leave_containers_unknown(self):
        host = FakeHost()
        state = workspace.live_state(self.record(), host.probe(), None)
        self.assertIsNone(state["containers"])
        self.assertIsNone(state["service_active"])
        # ss lancé faute de liste fournie ; absent → ports inconnus.
        self.assertIn(("ss", "-ltnH"), host.calls)
        self.assertEqual(
            state["listening"], {"http": None, "longpolling": None}
        )

    def test_user_unit_uses_systemctl_user(self):
        host = FakeHost()
        host.commands[("systemctl", "--user", "is-active", "u.service")] = (
            3,
            "inactive\n",
        )
        record = workspace.WorkspaceRecord(
            path=GIT_WS,
            mode="git",
            service={"unit": "u.service", "scope": "user"},
        )
        state = workspace.live_state(record, host.probe(), [])
        self.assertIs(state["service_active"], False)
        self.assertIsNone(state["service_enabled"])


# --------------------------------------------------------------------------- #
class TestInspectGit(unittest.TestCase):
    def setUp(self):
        self.host = FakeHost()
        add_git_workspace(self.host)
        add_vhost(self.host, (8169, 8172), ["*.example.test", "example.test"])
        self.host.add_file(
            "/etc/letsencrypt/renewal/example.test.conf",
            "[renewalparams]\nauthenticator = dns-cloudflare\n",
        )
        cert = "/etc/letsencrypt/live/example.test/fullchain.pem"
        argv = ("openssl", "x509", "-enddate", "-noout", "-in", cert)
        self.host.commands[argv] = (1, "Permission denied")
        self.host.commands[("sudo", "-n") + argv] = (0, ENDDATE)
        unit = "erplibre_erplibre_demo.service"
        self.host.commands[("systemctl", "is-active", unit)] = (0, "active\n")
        self.host.commands[("systemctl", "is-enabled", unit)] = (
            0,
            "enabled\n",
        )
        self.host.commands[("ss", "-ltnH")] = (
            0,
            "LISTEN 0 128 127.0.0.1:8169 0.0.0.0:*\n",
        )

    def test_record(self):
        record = workspace.inspect(GIT_WS, self.host.probe())
        self.assertEqual(record.mode, "git")
        self.assertEqual(record.mode_source, "files")
        self.assertEqual(record.name, "erplibre_demo")
        self.assertEqual(record.odoo_version, "18.0")
        self.assertEqual(record.erplibre_version, "1.8.0")
        self.assertEqual(record.config_path, GIT_WS + "/config.conf")
        self.assertEqual(
            record.ports, {"http": 8169, "longpolling": 8172, "xmlrpcs": None}
        )
        self.assertEqual(record.bind, "127.0.0.1")
        self.assertEqual(record.workers, 4)
        self.assertEqual(record.max_cron_threads, 1)
        self.assertEqual(record.limits["limit_memory_soft"], 2147483648)
        self.assertEqual(record.limits["limit_time_real"], 1200)
        self.assertIsNone(record.limits["limit_request"])
        self.assertTrue(record.queue_job["enabled"])
        self.assertEqual(record.queue_job["channels"], "root:2")
        self.assertEqual(record.dbfilter, "^%d$")
        self.assertIs(record.list_db, False)
        self.assertIs(record.proxy_mode, True)
        self.assertEqual(record.run_mode, "systemd")
        self.assertEqual(
            record.service["unit"], "erplibre_erplibre_demo.service"
        )
        self.assertTrue(record.service["active"])
        self.assertTrue(record.service["enabled"])
        self.assertEqual(record.domains, ["*.example.test", "example.test"])
        self.assertEqual(len(record.nginx), 1)
        self.assertTrue(record.nginx[0]["managed"])
        self.assertEqual(record.ssl_mode, "certbot_dns")
        self.assertEqual(len(record.certificates), 1)
        self.assertTrue(record.certificates[0]["readable"])
        self.assertEqual(
            record.live["listening"], {"http": True, "longpolling": False}
        )
        keys = [m.key for m in record.warnings]
        # admin_passwd en clair dans un fichier 0644 ; 8172 non écouté alors
        # que le service tourne avec des workers.
        self.assertIn(
            "admin_passwd is in plain text in a world-readable file: {path}",
            keys,
        )
        self.assertIn(
            "Port {port} ({role}) is declared but nothing listens on it", keys
        )
        self.assertEqual(len(keys), 2)

    def test_threaded_mode_does_not_expect_longpolling(self):
        conf = GIT_CONF.replace("workers = 4", "workers = 0").replace(
            "admin_passwd = admin", "admin_passwd = $pbkdf2-sha512$1$a$b"
        )
        self.host.add_file(GIT_WS + "/config.conf", conf)
        record = workspace.inspect(GIT_WS, self.host.probe())
        self.assertEqual(record.warnings, [])

    def test_missing_gevent_port_on_recent_odoo(self):
        conf = GIT_CONF.replace(
            "gevent_port = 8172\n", "longpolling_port = 8172\n"
        )
        self.host.add_file(GIT_WS + "/config.conf", conf, 0o600)
        record = workspace.inspect(GIT_WS, self.host.probe(), live=False)
        self.assertIn(
            Message(
                "config.conf has no gevent_port: websocket will not work;"
                " run Ports again"
            ),
            record.warnings,
        )
        self.host.add_file(GIT_WS + "/.odoo-version", "14.0\n")
        record = workspace.inspect(GIT_WS, self.host.probe(), live=False)
        self.assertEqual(record.warnings, [])

    def test_versions_without_odoo_version_file(self):
        del self.host.files[GIT_WS + "/.odoo-version"]
        record = workspace.inspect(GIT_WS, self.host.probe(), live=False)
        self.assertEqual(record.odoo_version, "18.0")

    def test_no_live_probe(self):
        record = workspace.inspect(GIT_WS, self.host.probe(), live=False)
        for first in ("ss", "systemctl", "docker", "podman"):
            self.assertEqual(self.host.ran(first), [], first)
        self.assertIsNone(record.service["active"])
        self.assertIsNone(record.live["service_active"])

    def test_foreground_without_unit(self):
        del self.host.files[
            "/etc/systemd/system/erplibre_erplibre_demo.service"
        ]
        record = workspace.inspect(GIT_WS, self.host.probe(), live=False)
        self.assertEqual(record.run_mode, "foreground")
        self.assertIsNone(record.service)

    def test_missing_config(self):
        del self.host.files[GIT_WS + "/config.conf"]
        self.host.add_file(GIT_WS + "/odoo18.0/odoo/odoo-bin", "")
        record = workspace.inspect(GIT_WS, self.host.probe(), live=False)
        self.assertEqual(record.mode, "git")
        self.assertEqual(record.ports["http"], 8069)
        self.assertIn(
            Message("config.conf is missing: Odoo uses its default ports"),
            record.warnings,
        )


# --------------------------------------------------------------------------- #
class TestInspectDocker(unittest.TestCase):
    def setUp(self):
        self.host = FakeHost()
        self.facts = docker_facts()
        add_docker_workspace(self.host)
        compose_ps = (
            "docker",
            "compose",
            "-f",
            DOCKER_WS + "/docker-compose.yml",
            "-p",
            "erplibre_docker",
            "ps",
            "--all",
            "--format",
            "json",
        )
        self.host.commands[compose_ps] = (
            0,
            '{"Name":"erplibre_docker-ERPLibre-1","Service":"ERPLibre",'
            '"State":"running"}\n'
            '{"Name":"erplibre_docker-db-1","Service":"db","State":"running"}\n',
        )

    def test_record_reads_the_database_odoo_creates(self):
        # « --database » et « --without-demo » du .env : le redéploiement
        # les reporte (plan_deploy).
        spec = compose_spec(
            odoo_args=["--database=erplibre_demo", "--without-demo=all"]
        )
        add_docker_workspace(self.host, spec=spec)
        record = workspace.inspect(DOCKER_WS, self.host.probe(self.facts))
        self.assertEqual(record.db_name, "erplibre_demo")
        self.assertTrue(record.without_demo)
        add_docker_workspace(self.host)
        record = workspace.inspect(DOCKER_WS, self.host.probe(self.facts))
        self.assertFalse(record.without_demo)

    def test_record_compose_method(self):
        record = workspace.inspect(
            DOCKER_WS, self.host.probe(self.facts), listening=[8269, 8272]
        )
        self.assertEqual(record.mode, "docker")
        self.assertEqual(record.run_mode, "compose")
        self.assertEqual(record.image, IMAGE)
        self.assertEqual(record.image_tag, "1.8.0_odoo_18.0_abc1234")
        self.assertEqual(record.odoo_version, "18.0")
        self.assertEqual(record.erplibre_version, "1.8.0")
        self.assertEqual(record.config_method, "compose")
        self.assertEqual(record.compose_project, "erplibre_docker")
        self.assertTrue(record.compose_managed)
        self.assertEqual(
            record.ports, {"http": 8269, "longpolling": 8272, "xmlrpcs": None}
        )
        self.assertEqual(record.bind, "127.0.0.1")
        self.assertEqual(record.workers, 2)
        self.assertEqual(record.max_cron_threads, 1)
        self.assertEqual(record.limits["limit_time_real"], 600)
        self.assertEqual(record.dbfilter, "^%d$")
        self.assertIs(record.proxy_mode, True)
        self.assertTrue(record.queue_job["enabled"])
        self.assertEqual(record.queue_job["channels"], "root:2")
        self.assertTrue(record.live["service_active"])
        self.assertEqual(len(record.live["containers"]), 2)
        self.assertEqual(record.warnings, [])
        self.assertEqual(self.host.ran("ss"), [])
        settings = record.compose_settings
        self.assertEqual(
            settings["image_display"],
            "technolibre/erplibre:1.8.0_odoo_18.0_abc1234",
        )
        self.assertIs(settings["mount_addons"], True)
        self.assertEqual(settings["db_image"], common.DEFAULT_DB_IMAGE)
        self.assertEqual(settings["init_cmd"], "")
        self.assertIn("ERPLIBRE_HTTP_PORT", settings["env_refs"])
        self.assertIn("ERPLIBRE_ODOO_ARGS", settings["env_refs"])

    def test_no_secret_in_json(self):
        record = workspace.inspect(DOCKER_WS, self.host.probe(self.facts))
        text = json.dumps(record.to_dict())
        self.assertNotIn(DB_PASSWORD, text)

    def test_env_readable_by_others(self):
        add_docker_workspace(self.host, env_mode=0o644)
        record = workspace.inspect(
            DOCKER_WS, self.host.probe(self.facts), live=False
        )
        self.assertEqual(
            record.warnings,
            [
                Message(
                    ".env is readable by other users (mode {mode}): chmod 600"
                    " {path}",
                    {"mode": "644", "path": DOCKER_WS + "/.env"},
                )
            ],
        )

    def test_conf_method_reads_odoo_conf(self):
        add_docker_workspace(
            self.host,
            spec=compose_spec(
                config_method="conf", odoo_args=[], queue_job_channels=None
            ),
        )
        self.host.add_file(
            DOCKER_WS + "/odoo.conf",
            "[options]\nworkers = 3\nhttp_port = 8069\ndbfilter = ^x$\n"
            "admin_passwd = $pbkdf2-sha512$1$a$b\n",
        )
        record = workspace.inspect(
            DOCKER_WS, self.host.probe(self.facts), live=False
        )
        self.assertEqual(record.config_method, "conf")
        self.assertEqual(record.config_path, DOCKER_WS + "/odoo.conf")
        self.assertEqual(record.workers, 3)
        self.assertEqual(record.dbfilter, "^x$")
        # Les ports restent ceux que le compose publie.
        self.assertEqual(record.ports["http"], 8269)
        self.assertEqual(record.warnings, [])

    def test_hand_written_compose(self):
        ws = HOME + "/erplibre-Main"
        self.host.add_file(
            ws + "/docker-compose.yml",
            "services:\n  ERPLibre:\n    image: technolibre/erplibre:1.8.0\n"
            "    ports:\n      - 8369:8069\n      - 8372:8072\n"
            "    command: odoo --workers=0\n",
        )
        self.host.add_file(
            ws + "/" + common.WORKSPACE_MARKER,
            common.marker_content(mode="docker", odoo_version="17.0"),
        )
        record = workspace.inspect(ws, self.host.probe(self.facts), live=False)
        self.assertEqual(record.mode_source, "marker")
        self.assertEqual(record.compose_project, "erplibre-main")
        self.assertFalse(record.compose_managed)
        # Une étiquette sans groupe odoo laisse la version au marqueur.
        self.assertEqual(record.odoo_version, "17.0")
        self.assertEqual(record.erplibre_version, "1.8.0")
        self.assertEqual(record.ports["http"], 8369)
        # Ses ports et son image sont fixes : il ne lit aucune variable.
        self.assertEqual(record.compose_settings["env_refs"], [])
        self.assertIn(
            Message(
                "docker-compose.yml was edited by hand: reconfigure only"
                " changes .env"
            ),
            record.warnings,
        )


# --------------------------------------------------------------------------- #
class TestDiscover(unittest.TestCase):
    def setUp(self):
        self.host = FakeHost()
        add_git_workspace(self.host)
        add_docker_workspace(self.host)
        self.host.add_dir(HOME + "/erplibre_vide")
        self.host.add_dir(HOME + "/projets/client/erplibre_profond")
        self.host.add_file(
            HOME + "/projets/client/erplibre_profond/run.sh", ""
        )
        self.host.add_file(
            HOME + "/projets/client/erplibre_profond/config.conf",
            "[options]\nhttp_port = 8069\n",
        )
        self.host.add_file(HOME + "/projets/.cache/erplibre/run.sh", "")
        self.host.add_file(HOME + "/projets/.cache/erplibre/config.conf", "")

    def test_default_roots(self):
        probe = self.host.probe(docker_facts())
        self.assertEqual(
            workspace.default_roots(probe),
            [GIT_WS, DOCKER_WS, HOME + "/erplibre_vide"],
        )
        records = workspace.discover(probe=probe, live=False)
        self.assertEqual([r.path for r in records], [GIT_WS, DOCKER_WS])
        self.assertEqual([r.mode for r in records], ["git", "docker"])

    def test_children_and_depth(self):
        probe = self.host.probe()
        self.assertEqual(
            [r.path for r in workspace.discover(["~"], probe, live=False)],
            [GIT_WS, DOCKER_WS],
        )
        deep = workspace.discover(
            [HOME + "/projets"], probe, live=False, depth=2
        )
        self.assertEqual(
            [r.path for r in deep], [HOME + "/projets/client/erplibre_profond"]
        )
        self.assertEqual(
            workspace.discover([HOME + "/projets"], probe, live=False), []
        )

    def test_roots_deduplicated_and_globbed(self):
        probe = self.host.probe()
        records = workspace.discover(
            [GIT_WS, GIT_WS + "/", "~/erplibre_d*"], probe, live=False
        )
        self.assertEqual([r.path for r in records], [GIT_WS, DOCKER_WS])

    def test_indexes_and_ss_run_once(self):
        self.host.commands[("ss", "-ltnH")] = (0, "")
        probe = self.host.probe(docker_facts())
        with (
            mock.patch.object(
                workspace, "index_nginx", wraps=workspace.index_nginx
            ) as nginx,
            mock.patch.object(
                workspace, "index_units", wraps=workspace.index_units
            ) as units,
        ):
            workspace.discover(probe=probe)
        self.assertEqual(nginx.call_count, 1)
        self.assertEqual(units.call_count, 1)
        self.assertEqual(self.host.ran("ss"), [("ss", "-ltnH")])

    def test_given_listening_skips_ss(self):
        workspace.discover(probe=self.host.probe(), listening=[8069])
        self.assertEqual(self.host.ran("ss"), [])

    def test_one_broken_workspace_does_not_stop_discovery(self):
        real = odoo_conf.summary

        def summary(text, version):
            if "8169" in text:
                raise ValueError("illisible")
            return real(text, version)

        with mock.patch.object(odoo_conf, "summary", side_effect=summary):
            records = workspace.discover(probe=self.host.probe(), live=False)
        git = [r for r in records if r.path == GIT_WS][0]
        self.assertEqual(git.mode, "git")
        self.assertIn(
            "Cannot parse {path}: {error}", [m.key for m in git.warnings]
        )

        with mock.patch.object(
            workspace, "_read_web", side_effect=RuntimeError("boum")
        ):
            records = workspace.discover(probe=self.host.probe(), live=False)
        self.assertEqual([r.mode for r in records], ["unknown", "unknown"])
        self.assertEqual(
            records[0].warnings[0].key, "Cannot inspect {path}: {error}"
        )

    def test_not_a_workspace(self):
        probe = self.host.probe()
        record = workspace.inspect(HOME + "/erplibre_vide", probe)
        self.assertEqual(record.mode, "unknown")
        self.assertEqual(
            record.warnings[0].key, "Not an ERPLibre workspace: {path}"
        )
        record = workspace.inspect(HOME + "/absent", probe)
        self.assertEqual(record.warnings[0].key, "Not a directory: {path}")


# --------------------------------------------------------------------------- #
class TestDefaultRootsAndManaged(unittest.TestCase):
    """Les deux motifs par défaut, les chemins physiques, le checkout du
    moteur exclu, les clones de travail sans marqueur non gérés."""

    GIT_DIR = HOME + "/git"
    CLONE = HOME + "/git/erplibre_demo"
    MARQUE = HOME + "/git/erplibre_marque"
    LIEN = HOME + "/erplibre_lien"

    def setUp(self):
        self.host = FakeHost()
        add_git_workspace(self.host, unit=False)
        add_git_workspace(self.host, ws=self.CLONE, unit=False)
        self.host.add_file(self.CLONE + "/.git/HEAD", "ref: refs/heads/18.0\n")
        add_git_workspace(self.host, ws=self.MARQUE, unit=False)
        self.host.add_file(
            self.MARQUE + "/" + common.WORKSPACE_MARKER,
            json.dumps({"mode": "git"}),
        )
        # ~/erplibre_lien est un lien vers le clone : même workspace.
        self.host.add_dir(self.LIEN)
        self.links = {self.LIEN: self.CLONE}

    def probe(self):
        probe = self.host.probe()
        probe._realpath = lambda path: self.links.get(path, path)
        return probe

    def test_both_globs_in_order_deduplicated(self):
        self.assertEqual(
            workspace.DEFAULT_ROOT_GLOBS, ("~/erplibre*", "~/git/erplibre*")
        )
        self.assertEqual(workspace.DEFAULT_ROOT_GLOB, "~/erplibre*")
        self.assertEqual(
            workspace.default_roots(self.probe()),
            [GIT_WS, self.CLONE, self.MARQUE],
        )

    def test_unmanaged_clone_without_marker(self):
        self.links = {}
        records = {
            r.path: r
            for r in workspace.discover(probe=self.probe(), live=False)
        }
        self.assertEqual(sorted(records), [GIT_WS, self.CLONE, self.MARQUE])
        self.assertTrue(records[GIT_WS].managed)
        self.assertFalse(records[self.CLONE].managed)
        self.assertTrue(records[self.MARQUE].managed)
        self.assertEqual(records[self.CLONE].git_branch, "18.0")
        managed = workspace.managed(list(records.values()))
        self.assertEqual([r.path for r in managed], [GIT_WS, self.MARQUE])
        # Ni ses ports ni ses alertes ne comptent.
        ports = workspace.collect_ports(list(records.values()))
        self.assertNotIn(self.CLONE, ports.values())
        data = records[self.CLONE].to_dict()
        again = workspace.WorkspaceRecord.from_dict(
            json.loads(json.dumps(data))
        )
        self.assertFalse(again.managed)
        self.assertEqual(again.git_branch, "18.0")

    def test_found_through_a_link_is_managed(self):
        # Trouvé aussi par ~/erplibre* (par le lien) : il reste géré.
        records = workspace.discover(probe=self.probe(), live=False)
        clone = [r for r in records if r.path == self.CLONE]
        self.assertEqual(len(clone), 1)
        self.assertTrue(clone[0].managed)

    def test_explicit_root_keeps_everything_managed(self):
        records = workspace.discover([self.GIT_DIR], self.probe(), live=False)
        self.assertEqual([r.path for r in records], [self.CLONE, self.MARQUE])
        self.assertTrue(all(r.managed for r in records))
        records = workspace.discover([self.CLONE], self.probe(), live=False)
        self.assertTrue(records[0].managed)

    def test_explicit_unmanaged_glob_stays_unmanaged(self):
        """Les motifs par défaut donnés explicitement (`--root`,
        DEPLOY_LOCAL_ROOT) suivent la même règle : un clone sans marqueur
        que seul ~/git/erplibre* trouve reste non géré, donc hors du
        pare-feu et de fail2ban."""
        self.links = {}
        for roots in (
            ["~/erplibre*", "~/git/erplibre*"],
            ["~/git/erplibre*"],
            [HOME + "/git/erplibre*"],
        ):
            with self.subTest(roots=roots):
                records = {
                    r.path: r
                    for r in workspace.discover(
                        roots, self.probe(), live=False
                    )
                }
                self.assertFalse(records[self.CLONE].managed)
                self.assertTrue(records[self.MARQUE].managed)
                paths = [
                    rec.path
                    for rec, _conf in P._security_items(
                        list(records.values()), None
                    )
                ]
                self.assertNotIn(self.CLONE, paths)
                self.assertIn(self.MARQUE, paths)

    def test_extra_roots_keep_the_defaults_implicit(self):
        """Une racine ajoutée ne rend pas les motifs par défaut explicites :
        le clone sans marqueur reste non géré ; ce qu'elle trouve elle-même
        est géré."""
        self.links = {}
        records = {
            r.path: r
            for r in workspace.discover(
                probe=self.probe(), live=False, extra_roots=["/srv/autre"]
            )
        }
        self.assertFalse(records[self.CLONE].managed)
        self.assertTrue(records[self.MARQUE].managed)
        records = {
            r.path: r
            for r in workspace.discover(
                probe=self.probe(), live=False, extra_roots=[self.CLONE]
            )
        }
        self.assertTrue(records[self.CLONE].managed)

    def test_depth_one_under_git(self):
        records = workspace.discover([self.GIT_DIR], self.probe(), live=False)
        self.assertEqual([r.path for r in records], [self.CLONE, self.MARQUE])

    def test_engine_root_excluded(self):
        records = workspace.discover(
            probe=self.probe(), live=False, exclude=[self.MARQUE + "/"]
        )
        self.assertNotIn(self.MARQUE, [r.path for r in records])

    def test_exposure_alerts_skip_unmanaged(self):
        record = workspace.WorkspaceRecord(
            path=self.CLONE,
            mode="docker",
            managed=False,
            ports={"http": 8269, "longpolling": 8272, "xmlrpcs": None},
            bind="0.0.0.0",
            nginx=[{"path": "/etc/nginx/conf.d/erp.example.test.conf"}],
        )
        fw = firewall.FirewallFacts()
        self.assertEqual(
            [], workspace.exposure_alerts([record], fw, docker_facts())
        )

    def test_head_branch(self):
        head = workspace._head_branch
        self.assertEqual(head("ref: refs/heads/dev/demo\n"), "dev/demo")
        self.assertIsNone(head("0123456789abcdef0123456789abcdef01234567"))
        self.assertIsNone(head("gitdir: /ailleurs/.git/worktrees/x"))
        self.assertIsNone(head(None))


class TestPhysicalPaths(unittest.TestCase):
    """Un `~/git` qui est un lien et son vrai chemin donnent la même clé."""

    def test_glob_script_prints_physical_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = os.path.realpath(tmp)
            os.makedirs(os.path.join(real, "vrai", "erplibre_demo"))
            os.symlink(os.path.join(real, "vrai"), os.path.join(real, "git"))
            argv = ["sh", "-c", workspace.GLOB_SCRIPT, "sh"]
            rc, out = common.run_capture(
                argv + ["~/git/erplibre*"], env={"HOME": real}
            )
            self.assertEqual(rc, 0)
            self.assertEqual(
                out.split(), [os.path.join(real, "vrai", "erplibre_demo")]
            )
            argv = ["sh", "-c", workspace.REALPATH_SCRIPT, "sh"]
            rc, out = common.run_capture(argv + [os.path.join(real, "git")])
            self.assertEqual(out.strip(), os.path.join(real, "vrai"))

    def test_local_probe_resolves_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = os.path.realpath(tmp)
            os.makedirs(os.path.join(real, "vrai", "erplibre_demo"))
            os.symlink(os.path.join(real, "vrai"), os.path.join(real, "git"))
            probe = workspace.Probe(home=real)
            self.assertEqual(
                workspace._expand_roots(["~/git/erplibre*"], probe),
                [os.path.join(real, "vrai", "erplibre_demo")],
            )
            self.assertEqual(
                workspace._expand_roots([real + "/git/erplibre_demo"], probe),
                [os.path.join(real, "vrai", "erplibre_demo")],
            )

    def test_runner_probe_resolves_literal_roots_only(self):
        runner = FakeRunner(
            answers={
                (
                    "sh",
                    "-c",
                    workspace.REALPATH_SCRIPT,
                    "sh",
                    HOME + "/git/erplibre_demo",
                ): (0, HOME + "/vrai/erplibre_demo\n"),
                (
                    "sh",
                    "-c",
                    workspace.GLOB_SCRIPT,
                    "sh",
                    HOME + "/git/erplibre*",
                ): (0, HOME + "/vrai/erplibre_demo\n"),
            }
        )
        probe = workspace.Probe.from_runner(runner)
        self.assertTrue(probe.glob_physical)
        self.assertEqual(
            workspace._expand_roots(["~/git/erplibre*"], probe),
            [HOME + "/vrai/erplibre_demo"],
        )
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(
            workspace._expand_roots(["~/git/erplibre_demo"], probe),
            [HOME + "/vrai/erplibre_demo"],
        )
        # Une résolution ratée garde le chemin donné.
        self.assertEqual(
            workspace._expand_roots(["/absent"], probe), ["/absent"]
        )
        for call in runner.calls:
            self.assertNotIn("erplibre", call[2])


# --------------------------------------------------------------------------- #
class TestCrossWorkspace(unittest.TestCase):
    def setUp(self):
        self.host = FakeHost()
        add_git_workspace(self.host)
        add_git_workspace(self.host, ws=HOME + "/erplibre_deux")
        add_docker_workspace(self.host)
        add_docker_workspace(self.host, ws=HOME + "/erplibre_docker2")
        add_vhost(self.host, (8169, 8172), ["example.test"], ssl_mode="none")

    def records(self):
        return workspace.discover(probe=self.host.probe(), live=False)

    def keys(self, record):
        return [m.key for m in record.warnings]

    def test_shared_port_project_unit_and_queue_job(self):
        records = {r.name: r for r in self.records()}
        deux = records["erplibre_deux"]
        self.assertIn(
            Message(
                "Port {port} is also declared by {path}",
                {"port": 8169, "path": GIT_WS},
            ),
            deux.warnings,
        )
        self.assertIn(
            "nginx vhost {name} is also used by {path}", self.keys(deux)
        )
        self.assertIn(
            "Several queue_job runners watch the same PostgreSQL: set db_name",
            self.keys(deux),
        )
        # Le .env de docker2 porte le projet de docker : volumes partagés.
        self.assertIn(
            Message(
                "Compose project {name} is also used by {path}",
                {"name": "erplibre_docker", "path": DOCKER_WS},
            ),
            records["erplibre_docker2"].warnings,
        )

    def test_queue_job_with_db_name_is_quiet(self):
        self.host.add_file(
            GIT_WS + "/config.conf",
            GIT_CONF.replace("[queue_job]", "db_name = demo\n\n[queue_job]"),
        )
        records = {r.name: r for r in self.records()}
        key = (
            "Several queue_job runners watch the same PostgreSQL: set db_name"
        )
        self.assertNotIn(key, self.keys(records["erplibre_demo"]))
        self.assertIn(key, self.keys(records["erplibre_deux"]))

    def test_collect_ports_and_names(self):
        records = self.records()
        ports = workspace.collect_ports(records)
        self.assertEqual(ports[8169], GIT_WS)
        self.assertEqual(ports[8269], DOCKER_WS)
        mine = workspace.collect_ports(records, exclude=GIT_WS + "/")
        self.assertEqual(mine[8169], HOME + "/erplibre_deux")

        names = workspace.collect_names(records)
        self.assertEqual(names["project"], {"erplibre_docker": DOCKER_WS})
        self.assertEqual(
            names["unit"]["erplibre_erplibre_demo.service"], GIT_WS
        )
        self.assertEqual(names["nginx"], {"example_test": GIT_WS})
        names = workspace.collect_names(records, exclude=GIT_WS)
        self.assertEqual(
            names["nginx"], {"example_test": HOME + "/erplibre_deux"}
        )
        self.assertNotIn("erplibre_erplibre_demo.service", names["unit"])


# --------------------------------------------------------------------------- #
class TestRecordSerialisation(unittest.TestCase):
    def test_roundtrip(self):
        record = workspace.WorkspaceRecord(
            path=GIT_WS,
            mode="git",
            ports={"http": 8169, "longpolling": 8172, "xmlrpcs": None},
            service={
                "unit": "u.service",
                "path": None,
                "active": True,
                "enabled": None,
            },
        )
        record.warn(
            "Port {port} is also declared by {path}",
            port=8169,
            path=HOME + "/x",
        )
        record.warn(
            "Port {port} is also declared by {path}",
            port=8169,
            path=HOME + "/x",
        )
        self.assertEqual(len(record.warnings), 1)
        data = json.loads(json.dumps(record.to_dict()))
        self.assertEqual(data["name"], "erplibre_demo")
        self.assertEqual(data["warnings"][0]["params"]["port"], 8169)
        back = workspace.WorkspaceRecord.from_dict(data)
        self.assertEqual(back, record)


class TestHostSecurity(unittest.TestCase):
    """État du pare-feu et de fail2ban de l'hôte, alertes d'exposition."""

    def record(self, **kw):
        values = dict(
            path=DOCKER_WS,
            mode="docker",
            ports={"http": 8269, "longpolling": 8272, "xmlrpcs": None},
            bind="0.0.0.0",
            nginx=[{"path": "/etc/nginx/conf.d/erp.example.test.conf"}],
        )
        values.update(kw)
        return workspace.WorkspaceRecord(**values)

    def test_rootful_docker_published_behind_nginx(self):
        fw = firewall.FirewallFacts()
        alerts = workspace.exposure_alerts([self.record()], fw, docker_facts())
        self.assertEqual([8269, 8272], [a.params["port"] for a in alerts])
        self.assertIn("bypasses the firewall", alerts[0].key)
        self.assertEqual(DOCKER_WS, alerts[0].params["path"])
        loopback = self.record(bind="127.0.0.1")
        self.assertEqual(
            [], workspace.exposure_alerts([loopback], fw, docker_facts())
        )
        no_nginx = self.record(nginx=[])
        self.assertEqual(
            [], workspace.exposure_alerts([no_nginx], fw, docker_facts())
        )

    def test_rootless_and_git_follow_the_listeners(self):
        fw = firewall.FirewallFacts(
            listen=[("0.0.0.0", 8269), ("127.0.0.1", 8272), ("::", 8269)]
        )
        alerts = workspace.exposure_alerts(
            [self.record()], fw, docker_facts(rootless=True)
        )
        self.assertEqual(
            [("0.0.0.0", 8269), ("::", 8269)],
            [(a.params["address"], a.params["port"]) for a in alerts],
        )
        self.assertIn("listens on", alerts[0].key)
        git = self.record(path=GIT_WS, mode="git", bind=None)
        state = {
            "schema": 1,
            "backend": "ufw",
            "rules": [{"role": "odoo-closed", "action": "deny", "port": 8269}],
        }
        closed = firewall.FirewallFacts(
            listen=fw.listen, ufw_active=True, state=state
        )
        self.assertEqual([], workspace.exposure_alerts([git], closed))

    def test_host_security_with_a_fake_runner(self):
        class Probing:
            def __init__(self):
                self.calls = []

            def capture(self, argv, *, sudo=False, timeout=10, stdin=None):
                self.calls.append((list(argv), sudo, stdin))
                if argv == firewall.SSH_CONNECTION_ARGV:
                    return 0, "ssh_connection="
                if stdin == firewall.PROBE_SCRIPT:
                    return 0, "priv=0\nufw=1\nufw_enabled=1\n"
                if stdin == fail2ban.PROBE_SCRIPT:
                    return 0, "priv=0\ninstalled=1\nrunning=active\n"
                raise AssertionError(argv)

        runner = Probing()
        sec = workspace.host_security(
            runner, [self.record()], docker_facts(), privileged=False
        )
        self.assertFalse(any(sudo for _a, sudo, _s in runner.calls))
        self.assertEqual("ufw", sec.backend)
        self.assertTrue(sec.active)
        keys = [m.key for m in sec.lines()]
        self.assertIn("Firewall: {backend}, active", keys)
        self.assertIn("fail2ban: running", keys)
        self.assertEqual(2, len(sec.alerts))
        data = json.loads(json.dumps(sec.to_dict()))
        self.assertEqual("ufw", data["backend"])
        self.assertEqual(len(keys), len(data["lines"]))

    def test_two_active_firewalls_leave_the_backend_unknown(self):
        class Both:
            def capture(self, argv, *, sudo=False, timeout=10, stdin=None):
                if stdin == firewall.PROBE_SCRIPT:
                    return (
                        0,
                        "priv=1\nufw=1\nufw_enabled=1\n"
                        "firewalld=1\nfirewalld_state=1\n",
                    )
                return 0, ""

        sec = workspace.host_security(Both(), [], docker_facts())
        self.assertIsNone(sec.backend)
        self.assertIsNone(sec.active)

    def test_record_log_fields(self):
        host = FakeHost()
        conf = GIT_CONF.replace(
            "proxy_mode = True\n",
            "proxy_mode = True\nlog_level = warn\n"
            "log_handler = :INFO,werkzeug:WARNING\n",
        )
        add_git_workspace(host, conf=conf)
        record = workspace.inspect(GIT_WS, host.probe(), live=False)
        self.assertEqual("warn", record.log_level)
        self.assertEqual([":INFO", "werkzeug:WARNING"], record.log_handler)
        self.assertIsNone(record.logfile)
        back = workspace.WorkspaceRecord.from_dict(
            json.loads(json.dumps(record.to_dict()))
        )
        self.assertEqual(record.log_handler, back.log_handler)

    def test_record_compose_log_driver(self):
        host = FakeHost()
        add_docker_workspace(host, spec=compose_spec(log_driver="journald"))
        record = workspace.inspect(
            DOCKER_WS, host.probe(docker_facts()), live=False
        )
        self.assertEqual("journald", record.compose_settings["log_driver"])


if __name__ == "__main__":
    unittest.main()
