#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Certificats et enregistrements DNS du moteur de déploiement local.

Ce que ces tests gardent :

- les argv de certbot et d'openssl ont la forme attendue, et le jeton
  Cloudflare n'entre dans aucun ;
- une demande impossible (joker en HTTP-01, DNS-01 sans identifiants) est
  refusée avant tout argv ;
- le jeton se résout depuis le fichier ini, KeePass ou l'environnement, et
  la variable d'environnement en est retirée ;
- le script de l'autorité interne est le texte de local_cert.py coupé
  avant son bloc principal ;
- l'API Cloudflare n'est appelée qu'à travers un opener simulé : le jeton
  n'apparaît que dans l'en-tête Authorization, jamais dans une erreur.
"""

import io
import json
import os
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone

from script.deploy_local import certificate, common, dns_record
from script.deploy_local.certificate import CertRequest, CloudflareCredential

JETON = "jeton-invente-0123456789"


def _facts(**values):
    """Des HostFacts aux champs donnés, quelle que soit leur version."""
    facts = common.HostFacts()
    for key, value in values.items():
        setattr(facts, key, value)
    return facts


class TestCredential(unittest.TestCase):
    def test_defaults(self):
        cred = CloudflareCredential().validate()
        self.assertEqual(cred.source, "ini")
        self.assertEqual(
            cred.ini_path, "/etc/letsencrypt/erplibre/cloudflare.ini"
        )
        self.assertEqual(CloudflareCredential.from_dict(cred.to_dict()), cred)

    def test_rejects(self):
        for kwargs in (
            {"source": "fichier"},
            {"ini_path": "relatif.ini"},
            {"ini_path": "/etc/a;b.ini"},
            {"env_var": "1MAUVAIS"},
            {"env_var": "A-B"},
            {"kdbx_entry": "entrée avec blanc"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(common.ValidationError):
                    CloudflareCredential(**kwargs).validate()


class TestCertRequest(unittest.TestCase):
    def test_wildcard_needs_dns(self):
        with self.assertRaises(common.ValidationError):
            CertRequest(["*.example.test"], "certbot_nginx").validate()
        with self.assertRaises(common.ValidationError):
            CertRequest(
                ["*.example.test"],
                "existing",
                cert_path="/a.pem",
                key_path="/b.pem",
            ).validate()
        for mode in ("internal_ca", "selfsigned"):
            CertRequest(["*.example.test"], mode).validate()
        CertRequest(
            ["*.example.test"],
            "certbot_dns",
            credential=CloudflareCredential(),
        ).validate()

    def test_dns_needs_credential(self):
        with self.assertRaises(common.ValidationError):
            CertRequest(["example.test"], "certbot_dns").validate()

    def test_existing_needs_paths(self):
        with self.assertRaises(common.ValidationError):
            CertRequest(
                ["example.test"], "existing", cert_path="/a.pem"
            ).validate()

    def test_none_and_unknown_modes(self):
        for mode in ("none", "autre"):
            with self.assertRaises(common.ValidationError):
                CertRequest(["example.test"], mode).validate()

    def test_propagation_bounds(self):
        for value in (-1, 3601, "x"):
            with self.subTest(value=value):
                with self.assertRaises(common.ValidationError):
                    CertRequest(
                        ["example.test"],
                        "certbot_dns",
                        credential=CloudflareCredential(),
                        propagation_seconds=value,
                    ).validate()

    def test_email(self):
        with self.assertRaises(common.ValidationError):
            CertRequest(
                ["example.test"], "selfsigned", email="pas-un-courriel"
            ).validate()
        req = CertRequest(["example.test"], "selfsigned", email="").validate()
        self.assertIsNone(req.email)

    def test_round_trip(self):
        req = CertRequest(
            ["*.example.test", "example.test"],
            "certbot_dns",
            email="exemple@example.test",
            staging=True,
            credential=CloudflareCredential(source="env"),
        )
        again = CertRequest.from_dict(json.loads(json.dumps(req.to_dict())))
        self.assertEqual(again, req)
        self.assertEqual(req.cert_name(), "example.test")


class TestCertbotArgv(unittest.TestCase):
    def test_nginx(self):
        req = CertRequest(
            ["erp.example.test", "www.example.test"],
            "certbot_nginx",
            email="exemple@example.test",
        )
        self.assertEqual(
            certificate.certbot_nginx_argv(req),
            [
                "certbot", "certonly", "--nginx",
                "--non-interactive", "--agree-tos",
                "--email", "exemple@example.test",
                "--cert-name", "erp.example.test",
                "-d", "erp.example.test", "-d", "www.example.test",
                "--keep-until-expiring",
                "--deploy-hook", "systemctl reload nginx",
            ],
        )  # fmt: skip

    def test_dns_flags(self):
        req = CertRequest(
            ["*.example.test", "example.test"],
            "certbot_dns",
            staging=True,
            dry_run=True,
            force_renewal=True,
            propagation_seconds=60,
            credential=CloudflareCredential(),
        )
        argv = certificate.certbot_dns_argv(req, certificate.DEFAULT_CF_INI)
        self.assertEqual(
            argv[:7],
            [
                "certbot", "certonly", "--dns-cloudflare",
                "--dns-cloudflare-credentials", certificate.DEFAULT_CF_INI,
                "--dns-cloudflare-propagation-seconds", "60",
            ],
        )  # fmt: skip
        self.assertIn("--register-unsafely-without-email", argv)
        self.assertEqual(argv[argv.index("--cert-name") + 1], "example.test")
        for flag in ("--force-renewal", "--test-cert", "--dry-run"):
            self.assertIn(flag, argv)
        self.assertNotIn(JETON, " ".join(argv))

    def test_mode_mismatch(self):
        req = CertRequest(["example.test"], "selfsigned")
        with self.assertRaises(common.ValidationError):
            certificate.certbot_nginx_argv(req)
        with self.assertRaises(common.ValidationError):
            certificate.certbot_dns_argv(req, certificate.DEFAULT_CF_INI)

    def test_ini_path_checked(self):
        req = CertRequest(
            ["example.test"], "certbot_dns", credential=CloudflareCredential()
        )
        with self.assertRaises(common.ValidationError):
            certificate.certbot_dns_argv(req, "relatif.ini")

    def test_renewal_and_renew(self):
        self.assertEqual(
            certificate.renewal_is_staging_argv("example.test"),
            ["grep", "-qs", "^server *=.*staging",
             "/etc/letsencrypt/renewal/example.test.conf"],
        )  # fmt: skip
        self.assertEqual(certificate.renew_argv(), ["certbot", "renew"])
        self.assertEqual(
            certificate.renew_argv("example.test", dry_run=True),
            ["certbot", "renew", "--cert-name", "example.test", "--dry-run"],
        )
        for name in ("-x", "../x", "*.example.test", "a/b"):
            with self.subTest(name=name):
                with self.assertRaises(common.ValidationError):
                    certificate.renewal_is_staging_argv(name)


class TestOpenssl(unittest.TestCase):
    def test_selfsigned(self):
        argv = certificate.selfsigned_argv(
            ["*.example.test", "example.test"],
            "/etc/ssl/erplibre/example_test/fullchain.pem",
            "/etc/ssl/erplibre/example_test/privkey.pem",
        )
        self.assertEqual(
            argv[:6],
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes"],
        )
        self.assertEqual(argv[argv.index("-days") + 1], "397")
        self.assertEqual(argv[argv.index("-subj") + 1], "/CN=*.example.test")
        self.assertEqual(
            argv[-1], "subjectAltName=DNS:*.example.test,DNS:example.test"
        )
        with self.assertRaises(common.ValidationError):
            certificate.selfsigned_argv(["example.test"], "c.pem", "/k.pem")

    def test_pair_ini_expiry(self):
        argv = certificate.check_pair_argv("/srv/c.pem", "/srv/k.pem")
        self.assertEqual(argv[0:2], ["sh", "-c"])
        self.assertEqual(argv[3:], ["sh", "/srv/c.pem", "/srv/k.pem"])
        self.assertNotIn("/srv", argv[2])
        self.assertEqual(
            certificate.check_ini_argv(
                "/etc/letsencrypt/erplibre/cloudflare.ini"
            ),
            [
                "stat",
                "-c",
                "%a %U:%G",
                "/etc/letsencrypt/erplibre/cloudflare.ini",
            ],
        )
        self.assertEqual(
            certificate.expiry_argv("/srv/c.pem"),
            ["openssl", "x509", "-enddate", "-noout", "-in", "/srv/c.pem"],
        )

    def test_ini_mode_ok(self):
        self.assertTrue(certificate.ini_mode_ok("600 root:root\n"))
        self.assertTrue(certificate.ini_mode_ok("400 root:root"))
        for out in (
            "644 root:root",
            "600 exemple:root",
            "",
            "600",
            "stat: erreur",
        ):
            with self.subTest(out=out):
                self.assertFalse(certificate.ini_mode_ok(out))

    def test_internal_ca_paths_and_publish(self):
        self.assertEqual(
            certificate.internal_ca_paths("/etc/ssl/erplibre/example_test"),
            {
                "cert": "/etc/ssl/erplibre/example_test/server.crt",
                "key": "/etc/ssl/erplibre/example_test/server.key",
                "ca": "/etc/ssl/erplibre/ca/ca.crt",
                "ca_public": "/etc/ssl/erplibre/ca.crt",
            },
        )
        self.assertEqual(
            certificate.publish_ca_argv(),
            ["install", "-m", "0644", "-o", "root", "-g", "root",
             "/etc/ssl/erplibre/ca/ca.crt", "/etc/ssl/erplibre/ca.crt"],
        )  # fmt: skip


class TestInternalCaScript(unittest.TestCase):
    def test_cut_and_call(self):
        script = certificate.internal_ca_script(
            ["*.example.test", "example.test"],
            "/etc/ssl/erplibre/example_test",
        )
        self.assertIn("def issue(", script)
        self.assertNotIn('if __name__ == "__main__":', script)
        self.assertTrue(
            script.endswith(
                "\nissue('/etc/ssl/erplibre/example_test',"
                " ['example.test', '*.example.test'],"
                " ca_dir='/etc/ssl/erplibre/ca')\n"
            )
        )
        compile(script, "<internal_ca>", "exec")

    def test_names(self):
        self.assertEqual(
            certificate.internal_ca_names(
                ["*.a.example.test", "b.example.test"]
            ),
            ["a.example.test", "b.example.test", "*.a.example.test"],
        )

    def test_source_without_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "local_cert.py")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("def issue(*a, **k):\n    pass\n")
            with self.assertRaises(common.ProbeError):
                certificate.internal_ca_script(
                    ["example.test"], "/etc/ssl/x", local_cert_path=path
                )
            with self.assertRaises(common.ProbeError):
                certificate.internal_ca_script(
                    ["example.test"],
                    "/etc/ssl/x",
                    local_cert_path=os.path.join(tmp, "absent.py"),
                )

    def test_directory_checked(self):
        with self.assertRaises(common.ValidationError):
            certificate.internal_ca_script(
                ["example.test"], "/etc/ssl/x'); import os"
            )


class TestIniAndToken(unittest.TestCase):
    def test_ini_content_is_secret(self):
        content = certificate.ini_content(common.Secret(JETON))
        self.assertIsInstance(content, common.Secret)
        self.assertEqual(str(content), common.REDACTED)
        self.assertIn(
            f"dns_cloudflare_api_token = {JETON}\n", content.reveal()
        )
        self.assertTrue(content.reveal().startswith("# "))

    def test_ini_content_rejects_without_echo(self):
        for bad in (JETON + "\nautre = 1", "", "a b", JETON + "\x00"):
            with self.subTest(bad=bad):
                with self.assertRaises(common.ValidationError) as ctx:
                    certificate.ini_content(common.Secret(bad))
                self.assertNotIn(JETON, str(ctx.exception))
                self.assertNotIn(JETON, json.dumps(ctx.exception.to_dict()))

    def test_parse_ini_token(self):
        for text in (
            f"dns_cloudflare_api_token = {JETON}\n",
            f"# commentaire\ndns_cloudflare_api_token={JETON}",
            f'dns_cloudflare_api_token: "{JETON}"\n',
            certificate.ini_content(common.Secret(JETON)).reveal(),
        ):
            with self.subTest(text=text):
                token = certificate.parse_ini_token(text)
                self.assertEqual(token.reveal(), JETON)
        for text in (
            None,
            "",
            "dns_cloudflare_email = x",
            "# dns_cloudflare_api_token = x",
        ):
            self.assertIsNone(certificate.parse_ini_token(text))

    def test_resolve_ini(self):
        seen = []

        def read_file(path):
            seen.append(path)
            return f"dns_cloudflare_api_token = {JETON}\n"

        token = certificate.resolve_token(
            CloudflareCredential(), read_file=read_file
        )
        self.assertEqual(token.reveal(), JETON)
        self.assertEqual(seen, [certificate.DEFAULT_CF_INI])
        with self.assertRaises(common.ValidationError) as ctx:
            certificate.resolve_token(
                CloudflareCredential(), read_file=lambda p: None
            )
        self.assertEqual(
            ctx.exception.params["source"], certificate.DEFAULT_CF_INI
        )

    def test_resolve_ini_local_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cloudflare.ini")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(f"dns_cloudflare_api_token = {JETON}\n")
            token = certificate.resolve_token(
                CloudflareCredential(ini_path=path)
            )
            self.assertEqual(token.reveal(), JETON)

    def test_resolve_kdbx(self):
        cred = CloudflareCredential(source="kdbx", kdbx_entry="cf_demo")
        token = certificate.resolve_token(
            cred,
            kdbx_lookup=lambda entry: JETON if entry == "cf_demo" else None,
        )
        self.assertEqual(token.reveal(), JETON)
        for lookup in (None, lambda entry: None, lambda entry: ""):
            with self.assertRaises(common.ValidationError):
                certificate.resolve_token(cred, kdbx_lookup=lookup)

    def test_resolve_env_pops(self):
        environ = {"CF_DEMO": JETON, "AUTRE": "1"}
        cred = CloudflareCredential(source="env", env_var="CF_DEMO")
        token = certificate.resolve_token(cred, environ=environ)
        self.assertEqual(token.reveal(), JETON)
        self.assertEqual(environ, {"AUTRE": "1"})
        with self.assertRaises(common.ValidationError):
            certificate.resolve_token(cred, environ=environ)


class TestExpiry(unittest.TestCase):
    def test_parse_enddate(self):
        when = certificate.parse_enddate("notAfter=Mar  1 12:00:00 2027 GMT\n")
        self.assertEqual(
            when, datetime(2027, 3, 1, 12, 0, 0, tzinfo=timezone.utc)
        )
        self.assertEqual(
            certificate.parse_enddate("notAfter=Dec 31 23:59:59 2030 GMT"),
            datetime(2030, 12, 31, 23, 59, 59, tzinfo=timezone.utc),
        )
        for text in (
            None,
            "",
            "notAfter=Foo 1 12:00:00 2027 GMT",
            "Feb 30 00:00:00 2027",
        ):
            with self.subTest(text=text):
                self.assertIsNone(certificate.parse_enddate(text))

    def test_days_left(self):
        end = datetime(2027, 3, 1, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(
            certificate.days_left(end, end - timedelta(days=10)), 10
        )
        self.assertEqual(
            certificate.days_left(end, end - timedelta(days=10, hours=-1)), 9
        )
        self.assertEqual(
            certificate.days_left(end, end + timedelta(hours=1)), -1
        )
        naive = datetime(2027, 3, 1, 12, 0)
        self.assertEqual(
            certificate.days_left(naive, end - timedelta(days=2)), 2
        )

    def test_version_tuple(self):
        self.assertEqual(certificate.version_tuple("certbot 2.1.0"), (2, 1, 0))
        self.assertEqual(certificate.version_tuple("0.31"), (0, 31))
        self.assertIsNone(certificate.version_tuple(None))
        self.assertIsNone(certificate.version_tuple("inconnue"))


class TestHostHints(unittest.TestCase):
    def test_certbot_warnings(self):
        facts = _facts(certbot_version="0.31.0", certbot_timer=None)
        keys = [
            m.key for m in certificate.certbot_warnings(facts, "certbot_dns")
        ]
        self.assertEqual(len(keys), 2)
        self.assertIn("too old", keys[0])
        self.assertIn("renewal timer", keys[1])
        facts = _facts(certbot_version="2.9.0", certbot_timer="certbot.timer")
        self.assertEqual(
            certificate.certbot_warnings(facts, "certbot_dns"), []
        )
        facts = _facts(certbot_version="0.31.0", certbot_timer="cron")
        self.assertEqual(
            certificate.certbot_warnings(facts, "certbot_nginx"), []
        )
        for mode in ("selfsigned", "internal_ca", "existing", "none"):
            self.assertEqual(certificate.certbot_warnings(_facts(), mode), [])

    APT = [
        "sh",
        "-c",
        "apt-get update -qq && DEBIAN_FRONTEND=noninteractive"
        ' apt-get install -y "$@"',
        "sh",
    ]

    def test_install_hint_debian(self):
        facts = _facts(
            os_id="ubuntu",
            os_like=["debian"],
            commands={"certbot": True},
            certbot_plugins=["nginx"],
        )
        # apt rafraîchit sa liste avant d'installer, sans question.
        self.assertEqual(
            certificate.install_hint(facts),
            [self.APT + ["certbot", "python3-certbot-dns-cloudflare"]],
        )
        self.assertIsNone(certificate.install_hint(facts, plugins=("nginx",)))

    def test_install_hint_without_certbot(self):
        expected = {
            "fedora": ["dnf", "install", "-y", "certbot",
                       "python3-certbot-nginx", "python3-certbot-dns-cloudflare"],
            "arch": ["pacman", "-S", "--needed", "--noconfirm", "certbot",
                     "certbot-nginx", "certbot-dns-cloudflare"],
            "opensuse-leap": ["zypper", "--non-interactive", "install",
                              "python3-certbot", "python3-certbot-nginx",
                              "python3-certbot-dns-cloudflare"],
            "debian": self.APT + ["certbot", "python3-certbot-nginx",
                                  "python3-certbot-dns-cloudflare"],
        }  # fmt: skip
        for os_id, argv in expected.items():
            with self.subTest(os_id=os_id):
                facts = _facts(os_id=os_id, commands={"certbot": False})
                self.assertEqual(certificate.install_hint(facts), [argv])
        # certbot vient d'EPEL sur la famille RHEL.
        rocky = _facts(
            os_id="rocky",
            os_like=["rhel", "centos", "fedora"],
            commands={"certbot": False},
        )
        self.assertIn("epel-release", certificate.install_hint(rocky)[0][2])
        self.assertIsNone(
            certificate.install_hint(
                _facts(os_id="inconnu", commands={"certbot": False})
            )
        )
        # Une commande que la sonde n'a pas lue n'est pas « absente ».
        self.assertIsNone(certificate.install_hint(_facts(os_id="debian")))

    def test_certbot_install_names_packages_and_refuses_unknown(self):
        facts = _facts(os_id="arch", commands={"certbot": False})
        argvs, packages = certificate.certbot_install(facts, ("nginx",))
        self.assertEqual(["certbot", "certbot-nginx"], packages)
        self.assertEqual(argvs[0][-2:], packages)
        self.assertEqual(
            ["certbot", "nginx"],
            certificate.certbot_missing(facts, ("nginx",)),
        )
        present = _facts(os_id="arch", commands={"certbot": True},
                         certbot_plugins=["nginx"])  # fmt: skip
        self.assertEqual(
            ([], []), certificate.certbot_install(present, ("nginx",))
        )
        with self.assertRaises(common.MissingDependency):
            certificate.certbot_install(
                _facts(os_id="inconnu", commands={"certbot": False})
            )

    def test_install_hint_snap(self):
        facts = _facts(
            os_id="ubuntu",
            commands={"certbot": True, "snap": True},
            certbot_path="/snap/bin/certbot",
            certbot_plugins=["nginx"],
        )
        self.assertEqual(
            certificate.install_hint(facts),
            [
                ["snap", "set", "certbot", "trust-plugin-with-root=ok"],
                ["snap", "install", "certbot-dns-cloudflare"],
                [
                    "snap",
                    "connect",
                    "certbot:plugin",
                    "certbot-dns-cloudflare",
                ],
            ],
        )

    def test_apt_certbot_beside_snap_gets_apt_plugins(self):
        # La commande snap seule ne fait pas de certbot un snap : un
        # certbot d'apt reçoit ses greffons d'apt, et son minuteur.
        facts = _facts(
            os_id="ubuntu",
            commands={"certbot": True, "snap": True, "systemctl": True},
            certbot_path="/usr/bin/certbot",
            certbot_plugins=["nginx"],
        )
        argvs, packages = certificate.certbot_install(
            facts, ("dns-cloudflare",)
        )
        self.assertEqual(
            ["certbot", "python3-certbot-dns-cloudflare"], packages
        )
        self.assertFalse([a for a in argvs if a[0] == "snap"])
        facts.certbot_plugins = []
        self.assertEqual(
            ["certbot", "python3-certbot-nginx"],
            certificate.certbot_install(facts, ("nginx",))[1],
        )
        self.assertEqual(
            ["systemctl", "enable", "--now", "certbot.timer"],
            certificate.timer_hint(facts),
        )

    def test_nginx_install_hint(self):
        self.assertEqual(
            certificate.nginx_install_hint(
                _facts(os_id="debian", commands={"nginx": False})
            ),
            [self.APT + ["nginx"]],
        )
        self.assertEqual(
            certificate.nginx_install_hint(
                _facts(os_id="fedora", commands={"nginx": False})
            ),
            [["dnf", "install", "-y", "nginx"]],
        )
        self.assertIsNone(
            certificate.nginx_install_hint(
                _facts(
                    os_id="debian",
                    commands={"nginx": False},
                    nginx_version="1.24.0",
                )
            )
        )
        self.assertIsNone(
            certificate.nginx_install_hint(_facts(os_id="debian"))
        )
        self.assertIsNone(
            certificate.nginx_install_hint(
                _facts(os_id="debian", commands={"nginx": True})
            )
        )
        self.assertIsNone(
            certificate.nginx_install_hint(
                _facts(os_id="inconnu", commands={"nginx": False})
            )
        )

    def test_timer_hint(self):
        base = {"commands": {"certbot": True, "systemctl": True}}
        self.assertEqual(
            certificate.timer_hint(_facts(os_id="fedora", **base)),
            ["systemctl", "enable", "--now", "certbot-renew.timer"],
        )
        self.assertEqual(
            certificate.timer_hint(_facts(os_id="debian", **base)),
            ["systemctl", "enable", "--now", "certbot.timer"],
        )
        self.assertIsNone(
            certificate.timer_hint(
                _facts(os_id="debian", certbot_timer="certbot.timer", **base)
            )
        )
        self.assertIsNone(certificate.timer_hint(_facts(os_id="debian")))
        self.assertIsNone(certificate.timer_hint(_facts(os_id="arch", **base)))


# --------------------------------------------------------------------------- #
# dns_record
# --------------------------------------------------------------------------- #
class _Response:
    def __init__(self, data):
        self._raw = (
            data if isinstance(data, bytes) else json.dumps(data).encode()
        )
        self.closed = False

    def read(self):
        return self._raw

    def close(self):
        self.closed = True


class FakeOpener:
    """Rend les réponses dans l'ordre et note chaque requête."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout=None):
        body = request.data.decode() if request.data else None
        self.requests.append(
            {
                "method": request.get_method(),
                "url": request.full_url,
                "headers": dict(request.header_items()),
                "body": json.loads(body) if body else None,
                "timeout": timeout,
            }
        )
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return _Response(item)


def _ok(result):
    return {"success": True, "errors": [], "result": result}


def _http_error(code, payload):
    return urllib.error.HTTPError(
        "https://api.cloudflare.com/x",
        code,
        "Erreur",
        {},
        io.BytesIO(json.dumps(payload).encode()),
    )


class TestHttpJson(unittest.TestCase):
    def setUp(self):
        self.token = common.Secret(JETON, label="cloudflare")

    def test_token_only_in_header(self):
        opener = FakeOpener(_ok({"status": "active"}))
        self.assertTrue(dns_record.verify_token(self.token, opener=opener))
        (req,) = opener.requests
        self.assertEqual(req["url"], dns_record.API + "/user/tokens/verify")
        self.assertEqual(req["headers"]["Authorization"], "Bearer " + JETON)
        self.assertEqual(req["headers"]["User-agent"], dns_record.USER_AGENT)
        self.assertNotIn(JETON, req["url"])

    def test_http_error_is_redacted(self):
        opener = FakeOpener(
            _http_error(
                403,
                {"success": False, "errors": [{"message": f"bad {JETON}"}]},
            )
        )
        with self.assertRaises(dns_record.CloudflareError) as ctx:
            dns_record.http_json(
                "GET", dns_record.API + "/zones", self.token, opener=opener
            )
        self.assertNotIsInstance(
            ctx.exception, dns_record.CloudflareUnreachable
        )
        self.assertEqual(ctx.exception.params["status"], 403)
        self.assertNotIn(JETON, str(ctx.exception))
        self.assertIn(common.REDACTED, str(ctx.exception))

    def test_success_false(self):
        opener = FakeOpener(
            {"success": False, "errors": [{"message": "refus"}]}
        )
        with self.assertRaises(dns_record.CloudflareError) as ctx:
            dns_record.http_json(
                "GET", dns_record.API, self.token, opener=opener
            )
        self.assertIn("refus", str(ctx.exception))

    def test_invalid_json(self):
        with self.assertRaises(dns_record.CloudflareError):
            dns_record.http_json(
                "GET", dns_record.API, opener=FakeOpener(b"<html>")
            )

    def test_unreachable(self):
        opener = FakeOpener(urllib.error.URLError("hors ligne"))
        with self.assertRaises(dns_record.CloudflareUnreachable):
            dns_record.http_json(
                "GET", dns_record.API, self.token, opener=opener
            )
        opener = FakeOpener(urllib.error.URLError("hors ligne"))
        with self.assertRaises(dns_record.CloudflareUnreachable):
            dns_record.verify_token(self.token, opener=opener)

    def test_verify_refused(self):
        opener = FakeOpener(_http_error(401, {"success": False, "errors": []}))
        self.assertFalse(dns_record.verify_token(self.token, opener=opener))
        opener = FakeOpener(_ok({"status": "disabled"}))
        self.assertFalse(dns_record.verify_token(self.token, opener=opener))


class TestZoneAndUpsert(unittest.TestCase):
    def setUp(self):
        self.token = common.Secret(JETON, label="cloudflare")

    def test_zone_candidates(self):
        self.assertEqual(
            dns_record.zone_candidates("*.a.b.example.test"),
            ["a.b.example.test", "b.example.test", "example.test"],
        )
        self.assertEqual(
            dns_record.zone_candidates("example.test"), ["example.test"]
        )

    def test_find_zone_tries_suffixes(self):
        opener = FakeOpener(
            _ok([]), _ok([{"id": "zone1", "name": "example.test"}])
        )
        self.assertEqual(
            dns_record.find_zone(
                self.token, "erp.example.test", opener=opener
            ),
            ("zone1", "example.test"),
        )
        urls = [r["url"] for r in opener.requests]
        self.assertIn("name=erp.example.test", urls[0])
        self.assertIn("name=example.test&status=active", urls[1])

    def test_find_zone_none(self):
        opener = FakeOpener(_ok([]), _ok([]))
        with self.assertRaises(dns_record.CloudflareError) as ctx:
            dns_record.find_zone(self.token, "erp.example.test", opener=opener)
        self.assertIn("No Cloudflare zone", ctx.exception.key)

    def _zone(self):
        return _ok([{"id": "zone1", "name": "example.test"}])

    def test_create(self):
        opener = FakeOpener(self._zone(), _ok([]), _ok({"id": "rec9"}))
        out = dns_record.upsert_record(
            self.token, "*.example.test", "203.0.113.10", opener=opener
        )
        self.assertEqual(
            out,
            {"action": "created", "name": "*.example.test", "type": "A",
             "content": "203.0.113.10", "id": "rec9"},
        )  # fmt: skip
        list_req, create = opener.requests[1], opener.requests[2]
        self.assertIn("name=%2A.example.test", list_req["url"])
        self.assertIn("type=A", list_req["url"])
        self.assertEqual(create["method"], "POST")
        self.assertEqual(
            create["url"], dns_record.API + "/zones/zone1/dns_records"
        )
        self.assertEqual(create["body"]["comment"], dns_record.COMMENT)
        self.assertEqual(create["body"]["ttl"], 1)
        self.assertFalse(create["body"]["proxied"])

    def test_update(self):
        opener = FakeOpener(
            self._zone(),
            _ok([{"id": "rec1", "content": "203.0.113.20", "proxied": False}]),
            _ok({"id": "rec1"}),
        )
        out = dns_record.upsert_record(
            self.token, "example.test", "2001:db8::10", rtype="AAAA",
            opener=FakeOpener(
                self._zone(),
                _ok([{"id": "rec6", "content": "2001:db8::20"}]),
                _ok({"id": "rec6"}),
            ),
        )  # fmt: skip
        self.assertEqual(out["action"], "updated")
        out = dns_record.upsert_record(
            self.token,
            "example.test",
            "203.0.113.10",
            proxied=True,
            opener=opener,
        )
        self.assertEqual(out["action"], "updated")
        patch = opener.requests[2]
        self.assertEqual(patch["method"], "PATCH")
        self.assertTrue(patch["url"].endswith("/zones/zone1/dns_records/rec1"))
        self.assertEqual(patch["body"]["content"], "203.0.113.10")
        self.assertTrue(patch["body"]["proxied"])

    def test_unchanged(self):
        opener = FakeOpener(
            self._zone(),
            _ok([{"id": "rec1", "content": "203.0.113.10", "proxied": False}]),
        )
        out = dns_record.upsert_record(
            self.token, "example.test", "203.0.113.10", opener=opener
        )
        self.assertEqual(out["action"], "unchanged")
        self.assertEqual(out["id"], "rec1")
        self.assertEqual(len(opener.requests), 2)

    def test_content_checked_before_any_request(self):
        opener = FakeOpener()
        for content, rtype in (
            ("2001:db8::10", "A"),
            ("203.0.113.10", "AAAA"),
            ("pas-une-ip", "A"),
            ("203.0.113.10", "CNAME"),
        ):
            with self.subTest(content=content, rtype=rtype):
                with self.assertRaises(common.ValidationError):
                    dns_record.upsert_record(
                        self.token,
                        "example.test",
                        content,
                        rtype=rtype,
                        opener=opener,
                    )
        with self.assertRaises(common.ValidationError):
            dns_record.upsert_record(
                self.token, "-x", "203.0.113.10", opener=opener
            )
        self.assertEqual(opener.requests, [])


class TestPublicIp(unittest.TestCase):
    def test_records_for(self):
        self.assertEqual(
            dns_record.records_for(
                ["Example.test", "*.example.test", "example.test"]
            ),
            ["example.test", "*.example.test"],
        )
        with self.assertRaises(common.ValidationError):
            dns_record.records_for(["exemple"])

    def test_argv(self):
        self.assertEqual(
            dns_record.public_ip_argv(),
            ["curl", "-4", "-fsS", "--max-time", "5", "https://api.ipify.org"],
        )
        self.assertEqual(dns_record.public_ip_argv(6)[1], "-6")
        self.assertEqual(
            dns_record.public_ip_argv(6)[-1], "https://api6.ipify.org"
        )
        with self.assertRaises(common.ValidationError):
            dns_record.public_ip_argv(5)

    def test_public_ip(self):
        self.assertEqual(
            dns_record.public_ip(4, opener=FakeOpener(b"203.0.113.10\n")),
            "203.0.113.10",
        )
        self.assertEqual(
            dns_record.public_ip(6, opener=FakeOpener(b"2001:db8::10")),
            "2001:db8::10",
        )
        for opener in (
            FakeOpener(b"2001:db8::10"),
            FakeOpener(b"<html>"),
            FakeOpener(urllib.error.URLError("hors ligne")),
            FakeOpener(OSError("refus")),
        ):
            self.assertIsNone(dns_record.public_ip(4, opener=opener))
        self.assertIsNone(dns_record.public_ip(5, opener=FakeOpener()))


if __name__ == "__main__":
    unittest.main()
