#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le docker-compose.yml et le .env d'un workspace Docker.

Ce que ces tests gardent :

- le compose généré ne dépend que de la structure, porte l'en-tête géré et
  aucun `$` hors des interpolations ;
- le .env est un Secret, met entre apostrophes toute valeur qui n'est pas
  sûre nue, et refuse l'apostrophe et la fin de ligne ;
- set_env_values ne touche que les clés demandées, jamais au mot de passe ;
- l'interpolation, le découpage des options d'Odoo et le résumé relisent ce
  que le rendu a écrit ;
- le lecteur de repli rend la même chose que yaml sur les compose du dépôt
  et sur ceux que le module génère.
"""

import ast
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from script.deploy_local import common, compose

RACINE = Path(__file__).resolve().parents[1]


class FauxTuning:
    """Ce que compose lit d'un Tuning : ses options de ligne de commande."""

    def __init__(self, flags):
        self.flags = flags

    def cli_flags(self):
        return list(self.flags)


def spec(**kw):
    base = dict(
        project="erplibre_demo",
        image="docker.io/technolibre/erplibre:1.8.0_odoo_18.0_abc1234",
    )
    base.update(kw)
    return compose.ComposeSpec(**base)


def sans_yaml():
    """Force le lecteur de repli : « import yaml » lève ImportError."""
    return mock.patch.dict(sys.modules, {"yaml": None})


class TestRenderCompose(unittest.TestCase):
    def test_header_and_managed(self):
        text = compose.render_compose(spec())
        self.assertEqual(text.splitlines()[0], compose.MANAGED_HEADER)
        self.assertTrue(compose.is_managed(text))
        self.assertFalse(compose.is_managed("services:\n"))
        self.assertFalse(compose.is_managed("# autre\n" + text))
        self.assertTrue(text.endswith("\n"))

    def test_dollar_only_in_interpolations(self):
        for method in ("compose", "conf"):
            text = compose.render_compose(spec(config_method=method))
            for i, c in enumerate(text):
                if c == "$":
                    self.assertEqual(text[i + 1], "{", text[i - 20 : i + 20])

    def test_compose_method(self):
        text = compose.render_compose(spec())
        self.assertIn("command: odoo ${ERPLIBRE_ODOO_ARGS:-}", text)
        self.assertIn("ODOO_QUEUE_JOB_CHANNELS:", text)
        self.assertNotIn("odoo.conf", text)
        self.assertNotIn("erplibre_conf", text)
        self.assertNotIn(":8071", text)
        self.assertIn("${ERPLIBRE_HTTP_PORT:-8069}:8069", text)
        self.assertIn("${ERPLIBRE_LONGPOLLING_PORT:-8072}:8072", text)
        self.assertIn(
            "./odoo18.0/addons/addons:/ERPLibre/odoo18.0/addons/addons\n",
            text,
        )
        self.assertIn(
            "./entrypoint_pip_extra.sh:/entrypoint_pip_extra.sh:ro\n", text
        )
        self.assertIn("restart: unless-stopped", text)
        self.assertNotIn("\nname:", text)

    def test_conf_method(self):
        text = compose.render_compose(spec(config_method="conf"))
        self.assertIn('command: ["odoo"]', text)
        self.assertIn("./odoo.conf:/etc/odoo/odoo.conf:ro\n", text)
        self.assertNotIn("ODOO_QUEUE_JOB_CHANNELS", text)
        self.assertNotIn("ERPLIBRE_ODOO_ARGS", text)

    def test_selinux_and_addons(self):
        text = compose.render_compose(
            spec(config_method="conf", selinux_label=True)
        )
        self.assertIn("/addons/addons:z\n", text)
        self.assertIn("/entrypoint_pip_extra.sh:ro,z\n", text)
        self.assertIn("/etc/odoo/odoo.conf:ro,z\n", text)
        text = compose.render_compose(spec(mount_addons=False))
        self.assertNotIn("/addons/addons", text)

    def test_odoo_version_in_addons_path(self):
        text = compose.render_compose(spec(odoo_version="16.0"))
        self.assertIn("./odoo16.0/addons/addons:/ERPLibre/odoo16.0/", text)

    def test_xmlrpcs_published_only_when_set(self):
        ports = common.Ports(http=9069, longpolling=9072, xmlrpcs=9071)
        text = compose.render_compose(spec(ports=ports))
        self.assertIn(":${ERPLIBRE_XMLRPCS_PORT}:8071", text)

    def test_text_depends_on_structure_only(self):
        a = spec()
        b = spec(
            image="docker.io/technolibre/erplibre:1.7.0",
            ports=common.Ports(http=9069, longpolling=9072, xmlrpcs=None),
            odoo_args=["--workers=4"],
            queue_job_channels="root:2",
            init_cmd="echo bonjour",
            bind="0.0.0.0",
        )
        self.assertEqual(a.structure(), b.structure())
        self.assertEqual(compose.render_compose(a), compose.render_compose(b))
        c = spec(config_method="conf")
        self.assertNotEqual(a.structure(), c.structure())


class TestValidate(unittest.TestCase):
    def assertRefused(self, **kw):
        with self.assertRaises(common.ValidationError):
            spec(**kw).validate()

    def test_valid(self):
        s = spec(odoo_args=["--workers=4", "--db-filter=^%d$"])
        self.assertIs(s.validate(), s)

    def test_project(self):
        self.assertRefused(project="Mon Projet")
        self.assertRefused(project="")

    def test_image(self):
        self.assertRefused(image="Docker.io/x/y:1")
        self.assertRefused(image="-x/y:1")
        self.assertRefused(image="x/y:1 --privileged")
        self.assertRefused(db_image="postgis;rm")
        spec(
            image="docker.io/technolibre/erplibre:1.8.0_ALPHA_odoo_18.0_abc1234"
        ).validate()
        spec(image="registry.example.test:5000/a/b:t").validate()
        spec(image="technolibre/erplibre@sha256:" + "a" * 64).validate()
        spec(image=compose.IMAGE_PLACEHOLDER).validate()

    def test_bind(self):
        self.assertRefused(bind="localhost")
        self.assertEqual(spec(bind="0.0.0.0").validate().bind, "0.0.0.0")

    def test_odoo_args(self):
        self.assertRefused(odoo_args=["--workers 4"])
        self.assertRefused(odoo_args=["--db-filter=a;b"])
        self.assertRefused(odoo_args=["--x='y'"])
        self.assertRefused(odoo_args=["-w"])

    def test_env_values(self):
        self.assertRefused(init_cmd="echo 'x'")
        self.assertRefused(init_cmd="a\nADMIN=1")
        self.assertRefused(pip_extra_odoo="a\rb")

    def test_method_and_ports(self):
        self.assertRefused(config_method="yaml")
        self.assertRefused(
            ports=common.Ports(http=8069, longpolling=8069, xmlrpcs=None)
        )
        self.assertRefused(odoo_version="dix-huit")

    def test_dict_roundtrip(self):
        s = spec(odoo_args=["--workers=2"], queue_job_channels="root:1")
        data = json.loads(json.dumps(s.to_dict()))
        self.assertEqual(compose.ComposeSpec.from_dict(data), s)


class TestEnv(unittest.TestCase):
    def test_env_quote(self):
        self.assertEqual(compose.env_quote("root:2"), "root:2")
        self.assertEqual(compose.env_quote(""), "")
        self.assertEqual(compose.env_quote("^%d$"), "'^%d$'")
        self.assertEqual(compose.env_quote("a b"), "'a b'")
        self.assertEqual(compose.env_quote("${X}"), "'${X}'")
        for bad in ("a'b", "a\nb", "a\rb", "a\0b"):
            with self.assertRaises(common.ValidationError) as ctx:
                compose.env_quote(bad)
            self.assertNotIn(bad, str(ctx.exception))

    def test_render_env_is_secret(self):
        s = spec(
            odoo_args=["--workers=4", "--db-filter=^%d$"],
            queue_job_channels="root:2",
        )
        password = common.Secret("mot-de-passe-invente", label="pg")
        env = compose.render_env(s, password)
        self.assertIsInstance(env, common.Secret)
        self.assertEqual(str(env), common.REDACTED)
        text = env.reveal()
        self.assertIn("POSTGRES_PASSWORD=mot-de-passe-invente\n", text)
        self.assertIn(
            "ERPLIBRE_ODOO_ARGS='--workers=4 --db-filter=^%d$'", text
        )
        self.assertIn("ODOO_QUEUE_JOB_CHANNELS=root:2\n", text)
        self.assertNotIn("ERPLIBRE_XMLRPCS_PORT", text)
        keys = [
            line.split("=")[0]
            for line in text.splitlines()
            if line and not line.startswith("#")
        ]
        self.assertEqual(
            keys,
            [
                "COMPOSE_PROJECT_NAME",
                "ERPLIBRE_IMAGE",
                "ERPLIBRE_BIND",
                "ERPLIBRE_HTTP_PORT",
                "ERPLIBRE_LONGPOLLING_PORT",
                "ERPLIBRE_ODOO_ARGS",
                "ODOO_QUEUE_JOB_CHANNELS",
                "POSTGRES_IMAGE",
                "POSTGRES_PASSWORD",
                "PIP_EXTRA_REQUIREMENTS_ODOO",
                "PIP_EXTRA_REQUIREMENTS_ERPLIBRE",
                "INIT_CMD",
            ],
        )
        parsed = compose.parse_env(text)
        self.assertEqual(
            parsed["ERPLIBRE_ODOO_ARGS"], s.odoo_args[0] + " " + s.odoo_args[1]
        )
        for key, value in compose.env_values(s).items():
            if value is not None:
                self.assertEqual(parsed[key], value)

    def test_env_values_conf_method(self):
        values = compose.env_values(
            spec(config_method="conf", queue_job_channels="root:2")
        )
        self.assertIsNone(values["ERPLIBRE_ODOO_ARGS"])
        self.assertIsNone(values["ODOO_QUEUE_JOB_CHANNELS"])
        self.assertIsNone(values["ERPLIBRE_XMLRPCS_PORT"])
        self.assertNotIn("POSTGRES_PASSWORD", values)
        self.assertEqual(values["ERPLIBRE_HTTP_PORT"], "8069")

    def test_ipv6_bind_in_brackets(self):
        s = spec(bind="::1")
        self.assertEqual(compose.env_values(s)["ERPLIBRE_BIND"], "[::1]")
        env = compose.parse_env(
            compose.render_env(s, common.Secret("x" * 8)).reveal()
        )
        info = compose.parse_compose(compose.render_compose(s))
        self.assertEqual(compose.summarize(info, env)["bind"], "::1")

    def test_parse_env(self):
        text = (
            "# commentaire\n"
            "\n"
            "A=1\n"
            "export B='a b # pas un commentaire'\n"
            'C="x"\n'
            "D=valeur # commentaire\n"
            "pas une ligne\n"
            "A=2\n"
            "E=\n"
        )
        self.assertEqual(
            compose.parse_env(text),
            {
                "A": "2",
                "B": "a b # pas un commentaire",
                "C": "x",
                "D": "valeur",
                "E": "",
            },
        )

    def test_set_env_values(self):
        text = (
            "# en-tête\n"
            "COMPOSE_PROJECT_NAME=demo\n"
            "ERPLIBRE_HTTP_PORT=8069\n"
            "POSTGRES_PASSWORD=ancien-invente\n"
            "INCONNUE=garde\n"
            "export INIT_CMD=a\n"
            "ERPLIBRE_HTTP_PORT=8070\n"
            "ERPLIBRE_XMLRPCS_PORT=8071\n"
        )
        out = compose.set_env_values(
            text,
            {
                "ERPLIBRE_HTTP_PORT": 9069,
                "INIT_CMD": "echo ok",
                "ERPLIBRE_XMLRPCS_PORT": None,
                "ERPLIBRE_ODOO_ARGS": "--db-filter=^%d$",
                "POSTGRES_PASSWORD": "nouveau-invente",
                "ABSENTE": None,
            },
        )
        self.assertEqual(
            out,
            "# en-tête\n"
            "COMPOSE_PROJECT_NAME=demo\n"
            "POSTGRES_PASSWORD=ancien-invente\n"
            "INCONNUE=garde\n"
            "export INIT_CMD='echo ok'\n"
            "ERPLIBRE_HTTP_PORT=9069\n"
            "ERPLIBRE_ODOO_ARGS='--db-filter=^%d$'\n",
        )
        self.assertEqual(compose.set_env_values(out, {}), out)
        with self.assertRaises(common.ValidationError):
            compose.set_env_values(text, {"MAUVAISE-CLE": "x"})
        with self.assertRaises(common.ValidationError):
            compose.set_env_values(text, {"INIT_CMD": "a\nB=1"})
        self.assertEqual(compose.set_env_values("", {"A": "1"}), "A=1\n")

    def test_generate_db_password(self):
        a = compose.generate_db_password()
        b = compose.generate_db_password()
        self.assertIsInstance(a, common.Secret)
        self.assertNotEqual(a.reveal(), b.reveal())
        self.assertGreaterEqual(len(a.reveal()), 32)
        self.assertEqual(compose.env_quote(a.reveal()), a.reveal())


class TestSubstitute(unittest.TestCase):
    def test_forms(self):
        env = {"A": "1", "VIDE": ""}
        sub = compose.substitute
        self.assertEqual(sub("${A}", env), "1")
        self.assertEqual(sub("$A-x", env), "1-x")
        self.assertEqual(sub("${B:-d}", env), "d")
        self.assertEqual(sub("${VIDE:-d}", env), "d")
        self.assertEqual(sub("${VIDE-d}", env), "")
        self.assertEqual(sub("${B-d}", env), "d")
        self.assertEqual(sub("${A:+alt}", env), "alt")
        self.assertEqual(sub("${VIDE:+alt}", env), "")
        self.assertEqual(sub("${VIDE+alt}", env), "alt")
        self.assertEqual(sub("${B:?msg}", env), "")
        self.assertEqual(sub("$$A", env), "$A")
        self.assertEqual(sub("${B}", env), "")
        self.assertEqual(sub("${X:-${A}}", env), "1")
        self.assertIsNone(sub(None, env))

    def test_no_reinterpolation(self):
        env = {"ARGS": "--db-filter=^%d$ ${A}", "A": "1"}
        self.assertEqual(
            compose.substitute("odoo ${ARGS:-}", env),
            "odoo --db-filter=^%d$ ${A}",
        )


class TestOdooArgs(unittest.TestCase):
    def test_full(self):
        tuning = FauxTuning(["--workers=4", "--load=base,web,queue_job"])
        args = compose.odoo_args(
            tuning=tuning,
            proxy_mode=True,
            dbfilter="^%d$",
            list_db=False,
            db_name="demo",
        )
        self.assertEqual(
            args,
            [
                "--workers=4",
                "--load=base,web,queue_job",
                "--proxy-mode",
                "--db-filter=^%d$",
                "--no-database-list",
                "--database=demo",
            ],
        )

    def test_minimal(self):
        self.assertEqual(
            compose.odoo_args(
                tuning=None, proxy_mode=False, dbfilter=None, list_db=True
            ),
            [],
        )
        self.assertEqual(
            compose.odoo_args(
                tuning=None, proxy_mode=False, dbfilter="", list_db=True
            ),
            [],
        )

    def test_dbfilter_needs_conf(self):
        with self.assertRaises(common.ValidationError) as ctx:
            compose.odoo_args(
                tuning=None, proxy_mode=False, dbfilter="a b", list_db=True
            )
        self.assertEqual(
            ctx.exception.key,
            "This database filter needs the odoo.conf method: {value}",
        )
        with self.assertRaises(common.ValidationError):
            compose.odoo_args(
                tuning=None, proxy_mode=False, dbfilter="(a|b)", list_db=True
            )

    def test_bad_db_name_and_tuning(self):
        with self.assertRaises(common.ValidationError):
            compose.odoo_args(
                tuning=None,
                proxy_mode=False,
                dbfilter=None,
                list_db=True,
                db_name="a;b",
            )
        with self.assertRaises(common.ValidationError):
            compose.odoo_args(
                tuning=FauxTuning(["--workers 4"]),
                proxy_mode=False,
                dbfilter=None,
                list_db=True,
            )


class TestFlags(unittest.TestCase):
    def test_list_and_text(self):
        expected = {
            "workers": "4",
            "db_filter": "^%d$",
            "proxy_mode": "True",
            "no_database_list": "True",
            "load": "base,web,queue_job",
        }
        argv = [
            "odoo",
            "--workers=4",
            "--db-filter",
            "^%d$",
            "--proxy-mode",
            "--no-database-list",
            "--load=base,web,queue_job",
        ]
        self.assertEqual(compose.parse_flags(argv), expected)
        text = (
            "odoo --workers 4 --db-filter='^%d$$' --proxy-mode "
            "--no-database-list --load=base,web,queue_job"
        )
        self.assertEqual(compose.parse_flags(text), expected)

    def test_bare_flag_does_not_eat_next_word(self):
        self.assertEqual(
            compose.parse_flags(["--proxy-mode", "odoo", "-d", "demo"]),
            {"proxy_mode": "True", "database": "demo"},
        )
        self.assertEqual(compose.parse_flags(None), {})
        self.assertEqual(compose.parse_flags("odoo 'non fermé"), {})


class TestSeedConf(unittest.TestCase):
    def test_argv(self):
        image = "docker.io/technolibre/erplibre:1.8.0"
        self.assertEqual(
            compose.seed_conf_argv(["podman"], image),
            [
                "podman",
                "run",
                "--rm",
                "--entrypoint",
                "cat",
                image,
                "/odoo.conf",
            ],
        )
        with self.assertRaises(common.ValidationError):
            compose.seed_conf_argv(["docker"], "--privileged")


class TestSummarize(unittest.TestCase):
    def deploy(self, **kw):
        s = spec(**kw)
        text = compose.render_compose(s)
        env = compose.parse_env(
            compose.render_env(s, common.Secret("invente-0123")).reveal()
        )
        return compose.summarize(compose.parse_compose(text), env)

    def test_compose_method_roundtrip(self):
        summary = self.deploy(
            ports=common.Ports(http=9069, longpolling=9072, xmlrpcs=None),
            odoo_args=[
                "--workers=5",
                "--load=base,web,queue_job",
                "--proxy-mode",
                "--db-filter=^%d$",
                "--no-database-list",
            ],
            queue_job_channels="root:3",
            init_cmd="echo démarrage",
            pip_extra_odoo="humanize pyotp==2.9.0",
        )
        self.assertEqual(
            summary["ports"],
            {"http": 9069, "longpolling": 9072, "xmlrpcs": None},
        )
        self.assertEqual(summary["bind"], "127.0.0.1")
        self.assertEqual(summary["config_method"], "compose")
        self.assertEqual(summary["workers"], 5)
        self.assertEqual(summary["dbfilter"], "^%d$")
        self.assertIs(summary["list_db"], False)
        self.assertIs(summary["proxy_mode"], True)
        self.assertEqual(
            summary["queue_job"],
            {
                "enabled": True,
                "channels": "root:3",
                "host": None,
                "port": None,
            },
        )
        self.assertEqual(summary["project"], "erplibre_demo")
        self.assertTrue(summary["managed"])
        self.assertEqual(
            summary["image"],
            "docker.io/technolibre/erplibre:1.8.0_odoo_18.0_abc1234",
        )
        self.assertEqual(
            summary["image_display"],
            "technolibre/erplibre:1.8.0_odoo_18.0_abc1234",
        )
        self.assertEqual(summary["image_tag"], "1.8.0_odoo_18.0_abc1234")
        self.assertTrue(summary["mount_addons"])
        self.assertFalse(summary["selinux_label"])
        self.assertEqual(summary["db_image"], common.DEFAULT_DB_IMAGE)
        self.assertEqual(summary["init_cmd"], "echo démarrage")
        self.assertEqual(summary["pip_extra_odoo"], "humanize pyotp==2.9.0")
        json.dumps(summary)

    def test_defaults_without_args(self):
        summary = self.deploy()
        self.assertIsNone(summary["workers"])
        self.assertIs(summary["list_db"], True)
        self.assertIs(summary["proxy_mode"], False)
        self.assertFalse(summary["queue_job"]["enabled"])

    def test_conf_method(self):
        summary = self.deploy(
            config_method="conf", selinux_label=True, mount_addons=False
        )
        self.assertEqual(summary["config_method"], "conf")
        self.assertIsNone(summary["list_db"])
        self.assertIsNone(summary["proxy_mode"])
        self.assertTrue(summary["selinux_label"])
        self.assertFalse(summary["mount_addons"])

    def test_xmlrpcs_and_missing_env(self):
        s = spec(ports=common.Ports(http=8069, longpolling=8072, xmlrpcs=8071))
        info = compose.parse_compose(compose.render_compose(s))
        summary = compose.summarize(info, {})
        # Sans .env, les défauts d'interpolation s'appliquent.
        self.assertEqual(summary["ports"]["http"], 8069)
        self.assertIsNone(summary["ports"]["xmlrpcs"])
        self.assertEqual(summary["bind"], "127.0.0.1")
        self.assertIsNone(summary["project"])
        self.assertIsNone(summary["image"])

    def test_root_compose(self):
        text = (RACINE / "docker-compose.yml").read_text(encoding="utf-8")
        info = compose.parse_compose(text)
        self.assertFalse(info.managed)
        summary = compose.summarize(info, {})
        self.assertEqual(
            summary["ports"],
            {"http": 8069, "longpolling": 8072, "xmlrpcs": 8071},
        )
        self.assertIsNone(summary["bind"])
        self.assertEqual(summary["config_method"], "compose")
        self.assertTrue(summary["image"].startswith("technolibre/erplibre:"))
        self.assertTrue(summary["mount_addons"])

    def test_no_odoo_service(self):
        info = compose.parse_compose(
            "name: autre\nservices:\n  web:\n    image: nginx\n"
        )
        summary = compose.summarize(info, {})
        self.assertIsNone(summary["image"])
        self.assertEqual(summary["project"], "autre")

    def test_odoo_service_by_image(self):
        info = compose.parse_compose(
            "services:\n  odoo:\n    image: technolibre/erplibre:1.8.0\n"
        )
        self.assertEqual(info.odoo_service().name, "odoo")


class TestParseCompose(unittest.TestCase):
    def both(self, text):
        with_yaml = compose.parse_compose(text).to_dict()
        with sans_yaml():
            fallback = compose.parse_compose(text).to_dict()
        return with_yaml, fallback

    def check_same(self, text):
        try:
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("yaml absent")
        with_yaml, fallback = self.both(text)
        self.assertEqual(with_yaml, fallback)
        return fallback

    def test_repo_composes(self):
        for rel in (
            "docker-compose.yml",
            "docker/docker-compose_odoo_18.0.yml",
        ):
            text = (RACINE / rel).read_text(encoding="utf-8")
            info = self.check_same(text)
            odoo = info["services"]["ERPLibre"]
            self.assertEqual(odoo["command"], ["odoo"])
            self.assertTrue(odoo["command_is_text"])
            self.assertEqual(odoo["environment"]["STOP_BEFORE_INIT"], "False")
            self.assertEqual(odoo["environment"]["DB_NAME"], "")
            self.assertIn([None, "8069", 8069], odoo["ports"])

    def test_generated_composes(self):
        for method in ("compose", "conf"):
            text = compose.render_compose(
                spec(
                    config_method=method,
                    ports=common.Ports(
                        http=8069, longpolling=8072, xmlrpcs=8071
                    ),
                )
            )
            info = self.check_same(text)
            odoo = info["services"]["ERPLibre"]
            self.assertEqual(
                odoo["ports"][0],
                [
                    "${ERPLIBRE_BIND:-127.0.0.1}",
                    "${ERPLIBRE_HTTP_PORT:-8069}",
                    8069,
                ],
            )
            self.assertTrue(info["managed"])

    def test_fallback_shapes(self):
        text = (
            "---\n"
            "name: demo  # le projet\n"
            "services:\n"
            "  odoo:\n"
            "    image: 'technolibre/erplibre:1.8.0'\n"
            "    build:\n"
            "      context: ./docker\n"
            "    ports:\n"
            "    - 8069\n"
            '    - "[::1]:9072:8072/tcp"\n'
            "    - target: 8071\n"
            "      published: 9071\n"
            "      host_ip: 127.0.0.1\n"
            "    - 7000-7001:7000-7001\n"
            "    environment:\n"
            "      - A=1\n"
            "      - B\n"
            "      - C=x#y\n"
            '    command: ["odoo", "--workers=2"]\n'
            "    volumes:\n"
            "      - type: bind\n"
            "        source: ./odoo.conf\n"
            "        target: /etc/odoo/odoo.conf\n"
            "        read_only: true\n"
            "    labels: {a: b, c: 'd'}\n"
        )
        info = self.check_same(text)
        odoo = info["services"]["odoo"]
        self.assertEqual(info["name"], "demo")
        self.assertEqual(odoo["build"], "./docker")
        self.assertEqual(
            odoo["ports"],
            [
                [None, None, 8069],
                ["::1", "9072", 8072],
                ["127.0.0.1", "9071", 8071],
            ],
        )
        self.assertEqual(odoo["environment"], {"A": "1", "B": "", "C": "x#y"})
        self.assertEqual(odoo["command"], ["odoo", "--workers=2"])
        self.assertFalse(odoo["command_is_text"])
        self.assertEqual(
            odoo["volumes"], ["./odoo.conf:/etc/odoo/odoo.conf:ro"]
        )
        summary = compose.summarize(compose.parse_compose(text), {})
        self.assertEqual(summary["config_method"], "conf")
        self.assertEqual(summary["workers"], 2)

    def test_fallback_scalars(self):
        with sans_yaml():
            data = compose.parse_yaml_subset(
                "a: \"x \\\"y\\\" # z\"\nb: 'it''s'\nc: ~\nd: [1, 'a, b']\n"
                "e: true\nf:\ng: -3\n"
            )
        self.assertEqual(
            data,
            {
                "a": 'x "y" # z',
                "b": "it's",
                "c": None,
                "d": [1, "a, b"],
                "e": True,
                "f": None,
                "g": -3,
            },
        )
        self.assertIsNone(compose.parse_yaml_subset("# rien\n\n"))

    def test_unreadable(self):
        with self.assertRaises(common.ProbeError):
            compose.parse_compose("- a\n- b\n")
        try:
            import yaml  # noqa: F401
        except ImportError:
            return
        with self.assertRaises(common.ProbeError):
            compose.parse_compose("services: [a\n")
        self.assertEqual(compose.parse_compose("").services, {})


class TestEnvRefs(unittest.TestCase):
    def test_variables_read_by_the_service(self):
        text = (
            "services:\n  ERPLibre:\n    image: ${ERPLIBRE_IMAGE}\n"
            "    ports:\n      - ${ERPLIBRE_BIND:-127.0.0.1}:"
            "${ERPLIBRE_HTTP_PORT:-8069}:8069\n      - 8072:8072\n"
            "    environment:\n      PRIX: $$5\n      X: $INIT_CMD\n"
            "    command: odoo ${ERPLIBRE_ODOO_ARGS:-}\n"
        )
        service = compose.parse_compose(text).odoo_service()
        self.assertEqual(
            compose.env_refs(service),
            [
                "ERPLIBRE_BIND",
                "ERPLIBRE_HTTP_PORT",
                "ERPLIBRE_IMAGE",
                "ERPLIBRE_ODOO_ARGS",
                "INIT_CMD",
            ],
        )


class TestPython38(unittest.TestCase):
    def test_ast_38(self):
        for name in ("compose.py", "dockerhub.py"):
            src = (RACINE / "script" / "deploy_local" / name).read_text(
                encoding="utf-8"
            )
            ast.parse(src, feature_version=(3, 8))


class TestLogDriver(unittest.TestCase):
    """Le pilote journald, que lit la prison fail2ban d'un workspace."""

    def test_render_parse_and_structure(self):
        plain = spec()
        logged = spec(log_driver="journald")
        self.assertNotIn("logging:", compose.render_compose(plain))
        text = compose.render_compose(logged)
        self.assertIn(
            "    restart: unless-stopped\n    logging:\n"
            "      driver: journald\n      options:\n"
            '        tag: "erplibre-${COMPOSE_PROJECT_NAME}"\n  db:',
            text,
        )
        self.assertNotEqual(plain.structure(), logged.structure())
        self.assertEqual("journald", logged.to_dict()["log_driver"])
        self.assertEqual(
            "journald",
            compose.ComposeSpec.from_dict(logged.to_dict()).log_driver,
        )
        for reader in (mock.patch.dict(sys.modules), sans_yaml()):
            with reader:
                info = compose.parse_compose(text)
                summary = compose.summarize(info, {})
            self.assertEqual("journald", info.odoo_service().log_driver)
            self.assertEqual("journald", summary["log_driver"])
        self.assertIsNone(
            compose.summarize(
                compose.parse_compose(compose.render_compose(plain)), {}
            )["log_driver"]
        )

    def test_invalid_driver(self):
        with self.assertRaises(common.ValidationError) as err:
            spec(log_driver="syslog").validate()
        self.assertEqual("Invalid log driver: {driver}", err.exception.key)

    def test_log_handler_args(self):
        args = compose.odoo_args(
            tuning=None,
            proxy_mode=True,
            dbfilter=None,
            list_db=False,
            log_handler=["odoo.addons.base.models.res_users:INFO"],
        )
        self.assertEqual(
            "--log-handler=odoo.addons.base.models.res_users:INFO", args[-1]
        )
        text = compose.render_compose(spec())
        env = {"ERPLIBRE_ODOO_ARGS": " ".join(args + ["--log-level=warn"])}
        summary = compose.summarize(compose.parse_compose(text), env)
        self.assertEqual(
            ["odoo.addons.base.models.res_users:INFO"], summary["log_handler"]
        )
        self.assertEqual("warn", summary["flags"]["log_level"])


if __name__ == "__main__":
    unittest.main()
