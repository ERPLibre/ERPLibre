#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le contrat partagé du moteur de déploiement local.

Ce que ces tests gardent :

- un Secret ne sort jamais en clair par str, repr, format ou json ;
- redact masque chaque secret d'un texte, le plus long d'abord ;
- les ports d'un workspace refusent un doublon ou une valeur hors bornes ;
- la sortie de `ss -ltnH` et celle de FACTS_SCRIPT se lisent sans lever,
  même incomplètes ;
- le marqueur de workspace refuse un champ inconnu et un secret ;
- chaque validateur de saisie accepte la forme sûre et refuse le reste ;
- pop_env_secret retire la variable de l'environnement qu'il lit ;
- le paquet s'importe avec la seule bibliothèque standard, et chacun de ses
  modules se lit comme du Python 3.8.
"""

import ast
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.deploy_local import common

RACINE = Path(__file__).resolve().parents[1]


class TestSecret(unittest.TestCase):
    def test_never_printed(self):
        s = common.Secret("jeton-invente-1234", label="cloudflare")
        self.assertEqual(str(s), common.REDACTED)
        self.assertEqual(f"{s}", common.REDACTED)
        self.assertNotIn("jeton", repr(s))
        self.assertEqual(s.reveal(), "jeton-invente-1234")

    def test_json_dumps_refuses_a_raw_secret(self):
        with self.assertRaises(TypeError):
            json.dumps({"t": common.Secret("valeur-inventee")})

    def test_json_safe_writes_a_reference(self):
        data = common.json_safe(
            {"a": [common.Secret("valeur-inventee", label="db")], "b": 1}
        )
        self.assertEqual(data, {"a": [{"secret": "db"}], "b": 1})

    def test_equality_and_truth(self):
        self.assertEqual(common.Secret("abcd"), common.Secret("abcd"))
        self.assertFalse(common.Secret(""))
        self.assertTrue(common.Secret("x"))


class TestRedact(unittest.TestCase):
    def test_longest_first(self):
        text = "abcdefgh puis abcd"
        out = common.redact(text, [common.Secret("abcd"), "abcdefgh"])
        self.assertEqual(out, f"{common.REDACTED} puis {common.REDACTED}")

    def test_short_values_are_left(self):
        self.assertEqual(common.redact("a 1 b", ["1"]), "a 1 b")


class TestErrors(unittest.TestCase):
    def test_render_and_translate(self):
        err = common.ValidationError("Bad port {port}", port=70000)
        self.assertEqual(str(err), "Bad port 70000")
        self.assertEqual(
            err.render(lambda k: "Port invalide {port}"),
            "Port invalide 70000",
        )
        self.assertEqual(err.to_dict()["key"], "Bad port {port}")

    def test_missing_param_does_not_raise(self):
        err = common.DeployLocalError("Needs {absent}")
        self.assertEqual(str(err), "Needs {absent}")

    def test_message_roundtrip(self):
        msg = common.Message("Workers: {n}", {"n": 3})
        self.assertEqual(common.Message.from_dict(msg.to_dict()), msg)
        self.assertEqual(msg.render(), "Workers: 3")


class TestPorts(unittest.TestCase):
    def test_defaults_and_roundtrip(self):
        ports = common.Ports()
        self.assertIsNone(ports.xmlrpcs)
        self.assertEqual(ports.values(), [8069, 8072])
        again = common.Ports.from_dict(ports.to_dict())
        self.assertEqual(again, ports)

    def test_duplicate_refused(self):
        with self.assertRaises(common.ValidationError):
            common.Ports(http=9000, longpolling=9000).validate()

    def test_out_of_range_refused(self):
        with self.assertRaises(common.ValidationError):
            common.Ports(http=0).validate()
        with self.assertRaises(common.ValidationError):
            common.Ports(http=70000).validate()

    def test_xmlrpcs_may_be_absent(self):
        ports = common.Ports.from_dict({"http": "9069", "xmlrpcs": None})
        self.assertIsNone(ports.xmlrpcs)
        self.assertEqual(ports.validate().values(), [9069, 8072])


class TestParsers(unittest.TestCase):
    def test_listening_ports(self):
        sortie = (
            "LISTEN 0 128 0.0.0.0:8069 0.0.0.0:*\n"
            "LISTEN 0 128 [::]:8072 [::]:*\n"
            "LISTEN 0 128 127.0.0.1%lo:53 0.0.0.0:*\n"
            "LISTEN 0 511 *:80 *:*\n"
            "ligne illisible\n"
        )
        self.assertEqual(
            common.parse_listening_ports(sortie), [53, 80, 8069, 8072]
        )

    def test_facts_complete(self):
        sortie = "\n".join(
            [
                "user=exemple",
                "uid=1000",
                "home=/home/exemple",
                "cpu=4",
                "mem_kb=8388608",
                "os_id=debian",
                "os_like=",
                "os_version=12",
                "python3=3.11.2",
                "cmd_docker=1",
                "cmd_nginx=0",
                "listen=0.0.0.0:8069",
                "listen=[::]:443",
                "docker_ok=0",
                "compose=docker compose",
                "sudo_nopasswd=0",
                "nginx_layout=debian",
                "nginx_include=/etc/nginx/sites-enabled/*",
                "certbot_plugin=nginx",
                "certbot_plugin=nginx",
            ]
        )
        facts = common.parse_facts(sortie, target="ssh:exemple@hote")
        self.assertEqual(facts.cpu_count, 4)
        self.assertEqual(facts.ram_mb, 8192)
        self.assertEqual(facts.listening, [443, 8069])
        self.assertTrue(facts.has("docker"))
        self.assertFalse(facts.has("nginx"))
        self.assertFalse(facts.docker_without_sudo)
        self.assertEqual(facts.compose_cmd, ["docker", "compose"])
        self.assertEqual(facts.certbot_plugins, ["nginx"])
        self.assertEqual(facts.nginx_includes, ["/etc/nginx/sites-enabled/*"])
        self.assertFalse(facts.is_root)
        again = common.HostFacts.from_dict(facts.to_dict())
        self.assertEqual(again, facts)

    def _facts(self, *lignes):
        return common.parse_facts("\n".join(lignes))

    def test_facts_v2_system_docker(self):
        facts = self._facts(
            "uid=1000",
            "group=exemple",
            "arch=x86_64",
            "ipv6=1",
            "selinux=Enforcing",
            "runtime=docker",
            "docker_ok=0",
            "rootless=0",
            "compose=docker compose",
            "postgresql_unit=1",
            "nginx_version=1.18.0",
            "certbot_path=/usr/bin/certbot",
            "certbot_version=2.1.0",
            "certbot_plugin=dns-cloudflare",
            "certbot_plugin=nginx",
            "certbot_timer=certbot.timer",
        )
        self.assertEqual(facts.group, "exemple")
        self.assertEqual(facts.arch, "amd64")
        self.assertTrue(facts.ipv6)
        self.assertEqual(facts.selinux, "enforcing")
        self.assertEqual(facts.container_runtime, "docker")
        self.assertEqual(facts.container_cmd, ["docker"])
        self.assertFalse(facts.rootless)
        self.assertIsNone(facts.docker_host)
        self.assertTrue(facts.postgresql_unit)
        self.assertEqual(facts.nginx_version, "1.18.0")
        self.assertEqual(facts.certbot_version, "2.1.0")
        self.assertEqual(facts.certbot_plugins, ["dns-cloudflare", "nginx"])
        self.assertEqual(facts.certbot_timer, "certbot.timer")
        # Docker système sans accès direct : le moteur passe par sudo.
        self.assertTrue(facts.engine_sudo)
        self.assertTrue(facts.to_dict()["engine_sudo"])
        again = common.HostFacts.from_dict(facts.to_dict())
        self.assertEqual(again, facts)

    def test_facts_v2_rootless_docker(self):
        facts = self._facts(
            "uid=1000",
            "arch=aarch64",
            "runtime=docker",
            "docker_ok=1",
            "rootless=1",
            "docker_host=unix:///run/user/1000/docker.sock",
            "compose=docker compose",
        )
        self.assertEqual(facts.arch, "arm64")
        self.assertTrue(facts.rootless)
        self.assertEqual(
            facts.docker_host, "unix:///run/user/1000/docker.sock"
        )
        self.assertFalse(facts.engine_sudo)

    def test_facts_v2_rootless_podman(self):
        facts = self._facts(
            "uid=1000",
            "arch=riscv64",
            "runtime=podman",
            "docker_ok=1",
            "rootless=1",
            "compose=podman compose",
            "certbot_timer=cron",
        )
        self.assertEqual(facts.arch, "riscv64")
        self.assertEqual(facts.container_cmd, ["podman"])
        self.assertEqual(facts.compose_cmd, ["podman", "compose"])
        self.assertFalse(facts.engine_sudo)
        self.assertEqual(facts.certbot_timer, "cron")

    def test_facts_v2_unknown_stays_none(self):
        facts = self._facts("uid=1000")
        for champ in (
            "group",
            "arch",
            "ipv6",
            "selinux",
            "container_runtime",
            "container_cmd",
            "rootless",
            "docker_host",
            "postgresql_unit",
            "nginx_version",
            "certbot_version",
            "certbot_timer",
        ):
            self.assertIsNone(getattr(facts, champ), champ)
        self.assertFalse(facts.engine_sudo)

    def test_facts_empty_output(self):
        facts = common.parse_facts("")
        self.assertEqual(facts.cpu_count, 1)
        self.assertIsNone(facts.docker_without_sudo)
        self.assertIsNone(facts.sudo_nopasswd)

    def test_facts_script_is_valid_sh(self):
        fini = subprocess.run(
            ["sh", "-n"],
            input=common.FACTS_SCRIPT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(fini.returncode, 0, fini.stderr)

    def test_facts_script_sees_sbin(self):
        # nginx vit dans /usr/sbin : le script l'ajoute au PATH d'un
        # utilisateur ordinaire avant de sonder les commandes. Le PATH
        # remplacé garde en tête un « sudo » qui refuse.
        head = common.FACTS_SCRIPT.split("\nt() {", 1)[0]
        with tempfile.TemporaryDirectory() as stub:
            sudo = Path(stub) / "sudo"
            sudo.write_text("#!/bin/sh\nexit 1\n")
            sudo.chmod(0o755)
            fini = subprocess.run(
                ["/bin/sh", "-s"],
                input=head + '\necho "$PATH"\n',
                capture_output=True,
                text=True,
                env={"PATH": stub + ":/usr/bin:/bin"},
            )
        self.assertEqual(fini.returncode, 0, fini.stderr)
        dirs = fini.stdout.strip().split(":")
        for d in ("/usr/sbin", "/sbin", "/usr/local/sbin", "/usr/bin"):
            self.assertIn(d, dirs)
        self.assertLess(
            common.FACTS_SCRIPT.index("PATH="),
            common.FACTS_SCRIPT.index("for c in docker"),
        )

    def test_nginx_in_sbin_is_not_missing(self):
        from script.deploy_local import certificate

        facts = common.parse_facts(
            "cmd_nginx=1\nnginx_version=1.22.1\nnginx_layout=debian\n"
            "nginx_include=/etc/nginx/sites-enabled/*\nos_id=debian\n"
        )
        self.assertFalse(certificate.nginx_missing(facts))
        self.assertIsNone(certificate.nginx_install_hint(facts))


class TestNames(unittest.TestCase):
    def test_domains(self):
        self.assertTrue(common.is_valid_domain("example.test"))
        self.assertTrue(common.is_valid_domain("*.example.test"))
        self.assertFalse(
            common.is_valid_domain("*.example.test", allow_wildcard=False)
        )
        for faux in ("example", "a..test", "-a.test", "10.0.0.1", "a b.test"):
            self.assertFalse(common.is_valid_domain(faux), faux)

    def test_slug(self):
        self.assertEqual(common.slug("*.Example.test"), "example_test")
        self.assertEqual(common.slug(""), "workspace")

    def test_odoo_major(self):
        self.assertEqual(common.odoo_major("18.0"), 18)
        with self.assertRaises(common.ValidationError):
            common.odoo_major("dix-huit")


class TestValidators(unittest.TestCase):
    def assert_cases(self, fonction, bons, mauvais):
        for valeur in bons:
            fonction(valeur)
        for valeur in mauvais:
            with self.assertRaises(common.ValidationError, msg=repr(valeur)):
                fonction(valeur)

    def test_workspace_path(self):
        self.assertEqual(
            common.check_workspace_path("/home/exemple/erplibre_demo/"),
            "/home/exemple/erplibre_demo",
        )
        self.assert_cases(
            common.check_workspace_path,
            ["/srv/erplibre-1.8@x+y"],
            [
                "relatif/demo",
                "/",
                "~/demo",
                "/home/exemple/../root",
                "/home/exemple/a b",
                "/home/exemple/a;b",
                "/home/exemple/a$b",
                None,
            ],
        )

    def test_abs_path(self):
        self.assert_cases(
            common.check_abs_path,
            ["/etc/letsencrypt/live/example.test/fullchain.pem"],
            [
                "relatif.pem",
                "/a b",
                "/a;b",
                "/a{b",
                '/a"b',
                "/a'b",
                "/a#b",
                "/a\\b",
                "/a$b",
                "/a`b",
                "/a\x00b",
                "/a\nb",
            ],
        )

    def test_names(self):
        self.assert_cases(
            common.check_unit_name,
            ["erplibre_demo.service", "a@b-c"],
            ["-x", "a b", "a/b", "x" * 101, ""],
        )
        self.assert_cases(
            common.check_user_name,
            ["exemple", "_svc", "machine$"],
            ["Exemple", "1abc", "a b", "x" * 33, ""],
        )
        self.assert_cases(
            common.check_identifier,
            ["CLOUDFLARE_API_TOKEN", "_x1"],
            ["1X", "A-B", "A B", "", "A\n"],
        )
        self.assert_cases(
            common.check_size, ["100m", "20G", "512"], ["10 m", "m", "1mb"]
        )

    def test_ip(self):
        self.assertEqual(common.check_ip(" 203.0.113.10 "), "203.0.113.10")
        self.assertEqual(
            common.check_ip("2001:DB8::10", version=6), "2001:db8::10"
        )
        self.assert_cases(
            lambda v: common.check_ip(v, version=4),
            ["203.0.113.10"],
            ["2001:db8::10", "example.test", "203.0.113.300", None],
        )

    def test_line_value(self):
        self.assertEqual(common.check_line_value("^%d$"), "^%d$")
        self.assert_cases(
            common.check_line_value, ["a b"], ["a\nb", "a\rb", "a\x00b", None]
        )

    def test_ssh(self):
        self.assert_cases(
            common.check_ssh_host,
            ["hote.example.test", "203.0.113.10", "[2001:db8::10]"],
            ["-oProxyCommand=x", "a b", "a;b", ""],
        )
        self.assert_cases(
            common.check_ssh_user,
            ["exemple", "ex.emple_1"],
            ["-l", "a b", "a@b", ""],
        )

    def test_email(self):
        self.assert_cases(
            common.check_email,
            ["exemple@example.test"],
            ["exemple", "a@b", "a b@example.test", "a@x.test,b@y.test"],
        )


class TestNamesV2(unittest.TestCase):
    def test_strip_registry(self):
        self.assertEqual(
            common.strip_registry(common.DEFAULT_IMAGE_REPO), common.HUB_REPO
        )
        self.assertEqual(
            common.strip_registry("docker.io/library/nginx:1"), "nginx:1"
        )
        self.assertEqual(
            common.strip_registry("registry.example.test/a:1"),
            "registry.example.test/a:1",
        )

    def test_compose_project_name(self):
        self.assertEqual(
            common.compose_project_name("ERPLibre.Demo_1-x"),
            "erplibredemo_1-x",
        )
        self.assertEqual(common.compose_project_name("..."), "workspace")

    def test_pop_env_secret(self):
        env = {"EL_DEPLOY_TOKEN": "jeton-invente-0123456789", "VIDE": ""}
        secret = common.pop_env_secret("EL_DEPLOY_TOKEN", environ=env)
        self.assertIsInstance(secret, common.Secret)
        self.assertEqual(secret.reveal(), "jeton-invente-0123456789")
        self.assertNotIn("EL_DEPLOY_TOKEN", env)
        self.assertIsNone(common.pop_env_secret("VIDE", environ=env))
        self.assertIsNone(common.pop_env_secret("ABSENT", environ=env))


class TestMarker(unittest.TestCase):
    def test_roundtrip(self):
        texte = common.marker_content(mode="docker", config_method="conf")
        self.assertEqual(
            common.parse_marker(texte),
            {"mode": "docker", "config_method": "conf"},
        )

    def test_unknown_field_and_secret_refused(self):
        with self.assertRaises(common.ValidationError):
            common.marker_content(password="x")
        with self.assertRaises(common.ValidationError):
            common.marker_content(mode=common.Secret("x"))

    def test_unreadable_marker(self):
        self.assertIsNone(common.parse_marker("{"))
        self.assertIsNone(common.parse_marker('{"schema": 2}'))


class TestRunCapture(unittest.TestCase):
    def test_missing_binary(self):
        with mock.patch.object(
            common.subprocess, "run", side_effect=FileNotFoundError("absent")
        ):
            self.assertEqual(common.run_capture(["absent"])[0], 127)

    def test_timeout(self):
        with mock.patch.object(
            common.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired(["x"], 1),
        ):
            self.assertEqual(common.run_capture(["x"]), (124, "timeout"))


class TestStdlibOnly(unittest.TestCase):
    def test_package_imports_without_third_party_modules(self):
        """Le moteur tourne sur un hôte sans venv : l'import de CHACUN de
        ses modules, __main__ compris, ne doit tirer aucun module hors de
        la bibliothèque standard."""
        modules = sorted(
            "script.deploy_local." + chemin.stem
            for chemin in (RACINE / "script" / "deploy_local").glob("*.py")
            if chemin.stem != "__init__"
        )
        self.assertIn("script.deploy_local.__main__", modules)
        self.assertIn("script.deploy_local.plan", modules)
        code = (
            "import sys, importlib\n"
            "interdits = ('yaml', 'requests', 'cloudflare', 'pykeepass',"
            " 'textual', 'click')\n"
            "for module in %r:\n"
            "    importlib.import_module(module)\n"
            "for nom in interdits:\n"
            "    assert nom not in sys.modules, nom\n" % (modules,)
        )
        fini = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(RACINE),
            capture_output=True,
            text=True,
        )
        self.assertEqual(fini.returncode, 0, fini.stderr)

    def test_every_module_parses_as_python38(self):
        """Le moteur tourne aussi avec le python3 système d'un hôte
        distant : aucune syntaxe postérieure à 3.8."""
        modules = sorted((RACINE / "script" / "deploy_local").glob("*.py"))
        self.assertTrue(modules)
        for chemin in modules:
            with self.subTest(module=chemin.name):
                ast.parse(
                    chemin.read_text(encoding="utf-8"),
                    filename=str(chemin),
                    feature_version=(3, 8),
                )


if __name__ == "__main__":
    unittest.main()
