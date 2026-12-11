#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le vhost nginx du moteur de déploiement local.

Ce que ces tests gardent :

- le rendu TLS place la redirection 80 → 443 dans `location /`, jamais au
  niveau du serveur, et sert les défis ACME sur le port 80 ;
- les noms partagés au niveau http (upstreams, variable de map) portent le
  préfixe et le nom de base du vhost ;
- HSTS et proxy_cookie_flags n'apparaissent qu'avec TLS, selon le mode et
  la version de nginx ;
- une saisie qui pourrait injecter une directive est refusée ;
- la relecture retrouve noms, ports et certificat d'un vhost généré comme
  d'un vhost des anciens gabarits.
"""

import unittest
from pathlib import Path

from script.deploy_local import common, nginx_vhost
from script.deploy_local.nginx_vhost import VhostInfo, VhostSpec

RACINE = Path(__file__).resolve().parents[1]


def _facts(**values):
    """Des HostFacts aux champs donnés, quelle que soit leur version."""
    facts = common.HostFacts()
    for key, value in values.items():
        setattr(facts, key, value)
    return facts


def _servers(text):
    """Les blocs server de `text`, en arbre (nom, args, enfants)."""
    tree = nginx_vhost._tree(nginx_vhost._tokens(text))
    return [n for n in tree if n[0] == "server"]


class TestValidate(unittest.TestCase):
    def test_normalises_domains(self):
        spec = VhostSpec(["Example.TEST.", "*.example.test"]).validate()
        self.assertEqual(spec.domains, ["example.test", "*.example.test"])
        self.assertEqual(spec.base_name(), "example_test")

    def test_rejects_bad_domains(self):
        for domains in ([], ["exemple"], ["a b.example.test"], ["-x.test"]):
            with self.subTest(domains=domains):
                with self.assertRaises(common.ValidationError):
                    VhostSpec(domains).validate()

    def test_rejects_duplicate_domain(self):
        with self.assertRaises(common.ValidationError):
            VhostSpec(["example.test", "EXAMPLE.test"]).validate()

    def test_certbot_nginx_refuses_wildcard(self):
        with self.assertRaises(common.ValidationError) as ctx:
            VhostSpec(["*.example.test"], ssl_mode="certbot_nginx").validate()
        self.assertIn("DNS challenge", ctx.exception.key)

    def test_unknown_ssl_mode(self):
        with self.assertRaises(common.ValidationError):
            VhostSpec(["example.test"], ssl_mode="letsencrypt").validate()

    def test_ports(self):
        with self.assertRaises(common.ValidationError):
            VhostSpec(["example.test"], http_port=0).validate()
        with self.assertRaises(common.ValidationError):
            VhostSpec(["example.test"], longpolling_port=70000).validate()
        # Mode threadé : le canal temps réel est sur le port HTTP.
        spec = VhostSpec(
            ["example.test"], http_port=8069, longpolling_port=8069
        ).validate()
        self.assertEqual(spec.longpolling_port, 8069)

    def test_paths_cannot_inject_a_directive(self):
        for path in (
            "relatif/cert.pem",
            "/etc/ssl/a;b.pem",
            "/etc/ssl/a b.pem",
            "/etc/ssl/a{b}.pem",
            "/etc/ssl/a\nb.pem",
        ):
            with self.subTest(path=path):
                with self.assertRaises(common.ValidationError):
                    VhostSpec(
                        ["example.test"],
                        ssl_mode="existing",
                        cert_path=path,
                        key_path="/etc/ssl/exemple/privkey.pem",
                    ).validate()

    def test_existing_needs_both_paths(self):
        with self.assertRaises(common.ValidationError):
            VhostSpec(
                ["example.test"],
                ssl_mode="existing",
                cert_path="/etc/ssl/exemple/fullchain.pem",
            ).validate()

    def test_name(self):
        for name in ("ca", "Bad-Name", "a.b", "x y"):
            with self.subTest(name=name):
                with self.assertRaises(common.ValidationError):
                    VhostSpec(["example.test"], name=name).validate()
        spec = VhostSpec(["example.test"], name="demo_1").validate()
        self.assertEqual(spec.base_name(), "demo_1")

    def test_upstream_host_and_body_size(self):
        with self.assertRaises(common.ValidationError):
            VhostSpec(["example.test"], upstream_host="localhost").validate()
        with self.assertRaises(common.ValidationError):
            VhostSpec(["example.test"], client_max_body_size="1 G").validate()
        spec = VhostSpec(
            ["example.test"], client_max_body_size="512m"
        ).validate()
        self.assertEqual(spec.client_max_body_size, "512m")

    def test_ipv6_none_means_true(self):
        spec = VhostSpec(["example.test"], ipv6=None).validate()
        self.assertTrue(spec.ipv6)

    def test_round_trip(self):
        spec = VhostSpec(
            ["example.test"],
            http_port=18069,
            longpolling_port=18072,
            ssl_mode="selfsigned",
            hsts=True,
            nginx_version="1.24.0",
            ipv6=False,
        )
        again = VhostSpec.from_dict(spec.to_dict())
        self.assertEqual(again, spec)
        self.assertTrue(
            VhostSpec.from_dict({"domains": ["a.test"], "ipv6": None}).ipv6
        )


class TestHsts(unittest.TestCase):
    def test_defaults_by_mode(self):
        expected = {
            "none": False,
            "certbot_nginx": True,
            "certbot_dns": True,
            "existing": True,
            "selfsigned": False,
            "internal_ca": False,
        }
        for mode, value in expected.items():
            with self.subTest(mode=mode):
                spec = VhostSpec(["example.test"], ssl_mode=mode)
                self.assertEqual(spec.hsts_enabled(), value)

    def test_explicit_value_wins(self):
        spec = VhostSpec(["example.test"], ssl_mode="selfsigned", hsts=True)
        self.assertTrue(spec.hsts_enabled())


class TestCertPaths(unittest.TestCase):
    def test_by_mode(self):
        live = "/etc/letsencrypt/live/example.test"
        cases = {
            "certbot_nginx": (f"{live}/fullchain.pem", f"{live}/privkey.pem"),
            "certbot_dns": (f"{live}/fullchain.pem", f"{live}/privkey.pem"),
            "selfsigned": (
                "/etc/ssl/erplibre/example_test/fullchain.pem",
                "/etc/ssl/erplibre/example_test/privkey.pem",
            ),
            "internal_ca": (
                "/etc/ssl/erplibre/example_test/server.crt",
                "/etc/ssl/erplibre/example_test/server.key",
            ),
            "none": (None, None),
        }
        for mode, paths in cases.items():
            with self.subTest(mode=mode):
                domains = ["example.test"]
                if mode != "certbot_nginx":
                    domains = ["*.example.test", "example.test"]
                spec = VhostSpec(domains, ssl_mode=mode)
                self.assertEqual(nginx_vhost.cert_paths(spec), paths)

    def test_existing(self):
        spec = VhostSpec(
            ["example.test"],
            ssl_mode="existing",
            cert_path="/srv/exemple/fullchain.pem",
            key_path="/srv/exemple/privkey.pem",
        )
        self.assertEqual(
            nginx_vhost.cert_paths(spec),
            ("/srv/exemple/fullchain.pem", "/srv/exemple/privkey.pem"),
        )

    def test_cert_name(self):
        self.assertEqual(
            nginx_vhost.cert_name(["*.example.test", "example.test"]),
            "example.test",
        )
        self.assertEqual(
            nginx_vhost.cert_name(["erp.example.test"]), "erp.example.test"
        )


class TestCookieFlags(unittest.TestCase):
    def test_versions(self):
        self.assertFalse(nginx_vhost.supports_cookie_flags(None))
        self.assertFalse(nginx_vhost.supports_cookie_flags(""))
        self.assertFalse(nginx_vhost.supports_cookie_flags("1.18.0"))
        self.assertFalse(nginx_vhost.supports_cookie_flags("1.19.7"))
        self.assertTrue(nginx_vhost.supports_cookie_flags("1.19.8"))
        self.assertTrue(nginx_vhost.supports_cookie_flags("nginx/1.24.0"))
        self.assertTrue(nginx_vhost.supports_cookie_flags("1.20"))


class TestRenderTls(unittest.TestCase):
    def setUp(self):
        self.spec = VhostSpec(
            ["*.example.test", "example.test"],
            http_port=18069,
            longpolling_port=18072,
            ssl_mode="certbot_dns",
            nginx_version="1.24.0",
        )
        self.text = nginx_vhost.render_vhost(self.spec)

    def test_header_and_shared_names(self):
        lines = self.text.splitlines()
        self.assertEqual(
            lines[0], "# Généré par ERPLibre deploy_local — example_test"
        )
        self.assertIn("upstream erplibre_dl_example_test {", self.text)
        self.assertIn("upstream erplibre_dl_example_test_chat {", self.text)
        self.assertIn(
            "map $http_upgrade $erplibre_dl_example_test_upgrade {", self.text
        )
        self.assertIn("server 127.0.0.1:18069;", self.text)
        self.assertIn("server 127.0.0.1:18072;", self.text)
        self.assertNotIn("$$", self.text)
        self.assertNotIn("@{", self.text)
        self.assertNotIn("connection_upgrade", self.text)

    def test_two_servers(self):
        servers = _servers(self.text)
        self.assertEqual(len(servers), 2)
        listen = [[c[1] for c in s[2] if c[0] == "listen"] for s in servers]
        self.assertEqual(listen[0], [["80"], ["[::]:80"]])
        self.assertEqual(listen[1], [["443", "ssl"], ["[::]:443", "ssl"]])
        for server in servers:
            names = [c[1] for c in server[2] if c[0] == "server_name"]
            self.assertEqual(names, [["*.example.test", "example.test"]])

    def test_redirect_is_inside_a_location(self):
        port80 = _servers(self.text)[0]
        self.assertFalse([c for c in port80[2] if c[0] == "return"])
        locations = {
            tuple(c[1]): c[2] for c in port80[2] if c[0] == "location"
        }
        self.assertEqual(
            locations[("/",)],
            [["return", ["301", "https://$host$request_uri"], None]],
        )
        self.assertEqual(
            locations[("/.well-known/acme-challenge/",)],
            [["root", [nginx_vhost.ACME_ROOT], None]],
        )

    def test_tls_directives(self):
        live = "/etc/letsencrypt/live/example.test"
        self.assertIn(f"ssl_certificate {live}/fullchain.pem;", self.text)
        self.assertIn(f"ssl_certificate_key {live}/privkey.pem;", self.text)
        self.assertIn("ssl_protocols TLSv1.2 TLSv1.3;", self.text)
        self.assertIn("ssl_session_cache shared:SSL_erplibre:10m;", self.text)
        self.assertNotIn("options-ssl-nginx", self.text)
        self.assertNotIn("http2", self.text)
        self.assertIn(
            'Strict-Transport-Security "max-age=31536000; includeSubDomains"',
            self.text,
        )
        self.assertIn(
            "proxy_cookie_flags session_id samesite=lax secure;", self.text
        )

    def test_locations(self):
        https = _servers(self.text)[1]
        paths = [c[1][-1] for c in https[2] if c[0] == "location"]
        self.assertEqual(
            paths,
            [
                "/",
                "/websocket",
                "/web/database/backup",
                "/[a-zA-Z0-9_-]*/static/",
            ],
        )
        ws = [
            c
            for c in https[2]
            if c[0] == "location" and c[1] == ["/websocket"]
        ][0]
        directives = {(c[0], tuple(c[1])) for c in ws[2]}
        self.assertIn(("proxy_http_version", ("1.1",)), directives)
        self.assertIn(
            (
                "proxy_set_header",
                ("Connection", "$erplibre_dl_example_test_upgrade"),
            ),
            directives,
        )
        self.assertIn(
            ("proxy_pass", ("http://erplibre_dl_example_test_chat",)),
            directives,
        )
        self.assertIn("proxy_max_temp_file_size 20480m;", self.text)
        self.assertIn("client_max_body_size 0;", self.text)

    def test_hsts_without_wildcard_has_no_subdomains(self):
        spec = VhostSpec(["erp.example.test"], ssl_mode="certbot_nginx")
        text = nginx_vhost.render_vhost(spec)
        self.assertIn(
            'Strict-Transport-Security "max-age=31536000" always', text
        )
        self.assertNotIn("includeSubDomains", text)

    def test_selfsigned_has_no_hsts(self):
        spec = VhostSpec(["example.test"], ssl_mode="selfsigned")
        text = nginx_vhost.render_vhost(spec)
        self.assertNotIn("Strict-Transport-Security", text)
        self.assertIn(
            "ssl_certificate /etc/ssl/erplibre/example_test/fullchain.pem;",
            text,
        )

    def test_old_or_unknown_nginx_has_no_cookie_flags(self):
        for version in (None, "1.18.0"):
            with self.subTest(version=version):
                spec = VhostSpec(
                    ["example.test"],
                    ssl_mode="internal_ca",
                    nginx_version=version,
                )
                self.assertNotIn(
                    "proxy_cookie_flags", nginx_vhost.render_vhost(spec)
                )

    def test_no_ipv6(self):
        spec = VhostSpec(["example.test"], ssl_mode="selfsigned", ipv6=False)
        text = nginx_vhost.render_vhost(spec)
        self.assertNotIn("[::]", text)
        self.assertIn("listen 443 ssl;", text)

    def test_ipv6_upstream_is_bracketed(self):
        spec = VhostSpec(["example.test"], upstream_host="::1")
        text = nginx_vhost.render_vhost(spec)
        self.assertIn("server [::1]:8069;", text)
        self.assertIn("server [::1]:8072;", text)


class TestRenderPlain(unittest.TestCase):
    def test_single_server_on_80(self):
        spec = VhostSpec(["example.test"], nginx_version="1.24.0")
        text = nginx_vhost.render_vhost(spec)
        servers = _servers(text)
        self.assertEqual(len(servers), 1)
        self.assertNotIn("443", text)
        self.assertNotIn("ssl_", text)
        self.assertNotIn("Strict-Transport-Security", text)
        self.assertNotIn("proxy_cookie_flags", text)
        self.assertNotIn("return 301", text)

    def test_tls_false_while_certificate_is_missing(self):
        spec = VhostSpec(["example.test"], ssl_mode="certbot_nginx")
        text = nginx_vhost.render_vhost(spec, tls=False)
        self.assertNotIn("listen 443", text)
        self.assertNotIn("letsencrypt", text)

    def test_tls_true_without_mode_is_refused(self):
        with self.assertRaises(common.ValidationError):
            nginx_vhost.render_vhost(VhostSpec(["example.test"]), tls=True)

    def test_longpolling_before_odoo_16(self):
        for version, path in (
            ("15.0", "/longpolling"),
            ("12.0", "/longpolling"),
            ("16.0", "/websocket"),
        ):
            with self.subTest(version=version):
                spec = VhostSpec(["example.test"], odoo_version=version)
                text = nginx_vhost.render_vhost(spec)
                self.assertIn(f"location {path} {{", text)

    def test_two_vhosts_share_no_http_level_name(self):
        a = nginx_vhost.render_vhost(VhostSpec(["a.example.test"]))
        b = nginx_vhost.render_vhost(VhostSpec(["b.example.test"]))

        def names(text):
            out = set()
            for node in nginx_vhost._tree(nginx_vhost._tokens(text)):
                if node[0] in ("upstream", "map"):
                    out.add(node[1][-1])
            return out

        self.assertFalse(names(a) & names(b))


class TestPaths(unittest.TestCase):
    def test_vhost_paths(self):
        spec = VhostSpec(["example.test"])
        self.assertEqual(
            nginx_vhost.vhost_paths("debian", spec),
            (
                "/etc/nginx/sites-available/erplibre_dl_example_test.conf",
                "/etc/nginx/sites-enabled/erplibre_dl_example_test.conf",
            ),
        )
        for layout in ("confd", None):
            self.assertEqual(
                nginx_vhost.vhost_paths(layout, spec),
                ("/etc/nginx/conf.d/erplibre_dl_example_test.conf", None),
            )


class TestLayoutWarning(unittest.TestCase):
    def test_unknown_includes(self):
        self.assertIsNone(nginx_vhost.layout_warning(_facts()))

    def test_neither(self):
        msg = nginx_vhost.layout_warning(
            _facts(
                nginx_layout="confd",
                nginx_includes=["/etc/nginx/mime.types"],
            )
        )
        self.assertIn("neither", msg.key)
        self.assertEqual(msg.params["a"], "/etc/nginx/sites-enabled")

    def test_layout_dir_missing(self):
        msg = nginx_vhost.layout_warning(
            _facts(
                nginx_layout="debian",
                nginx_includes=["/etc/nginx/conf.d/*.conf"],
            )
        )
        self.assertEqual(msg.params, {"dir": "/etc/nginx/sites-enabled"})

    def test_ok(self):
        for layout, inc in (
            (
                "debian",
                ["/etc/nginx/conf.d/*.conf", "/etc/nginx/sites-enabled/*"],
            ),
            ("confd", ["/etc/nginx/conf.d/*.conf"]),
            (None, ["conf.d/*.conf"]),
        ):
            with self.subTest(layout=layout):
                facts = _facts(nginx_layout=layout, nginx_includes=inc)
                self.assertIsNone(nginx_vhost.layout_warning(facts))


class TestParse(unittest.TestCase):
    def test_round_trip_of_a_rendered_vhost(self):
        spec = VhostSpec(
            ["*.example.test", "example.test"],
            http_port=18069,
            longpolling_port=18072,
            ssl_mode="certbot_dns",
        )
        path = "/etc/nginx/conf.d/erplibre_dl_example_test.conf"
        infos = nginx_vhost.parse_vhost(nginx_vhost.render_vhost(spec), path)
        self.assertEqual(len(infos), 1)
        info = infos[0]
        self.assertEqual(info.path, path)
        self.assertEqual(info.server_names, ["*.example.test", "example.test"])
        self.assertEqual(info.upstream_ports, [18069, 18072])
        self.assertTrue(info.tls)
        self.assertEqual(
            info.cert_path, "/etc/letsencrypt/live/example.test/fullchain.pem"
        )
        self.assertTrue(info.managed)
        self.assertEqual(info.base, "example_test")
        self.assertEqual(VhostInfo.from_dict(info.to_dict()), info)

    def test_plain_vhost(self):
        text = nginx_vhost.render_vhost(VhostSpec(["example.test"]))
        (info,) = nginx_vhost.parse_vhost(text)
        self.assertFalse(info.tls)
        self.assertIsNone(info.cert_path)
        self.assertEqual(info.upstream_ports, [8069, 8072])

    def test_old_template(self):
        source = RACINE / "script/nginx/template_nginx_ssl_odoo_18.0.txt"
        text = (
            source.read_text(encoding="utf-8")
            .replace("SERVER_NAME", "demo")
            .replace("DOMAIN", "erp.example.test")
        )
        infos = nginx_vhost.parse_vhost(text, "/etc/nginx/sites-enabled/demo")
        self.assertEqual(len(infos), 1)
        info = infos[0]
        self.assertFalse(info.managed)
        self.assertIsNone(info.base)
        self.assertEqual(info.server_names, ["erp.example.test"])
        self.assertEqual(info.upstream_ports, [8069, 8072])
        self.assertTrue(info.tls)
        self.assertEqual(
            info.key_path, "/etc/letsencrypt/live/erp.example.test/privkey.pem"
        )

    def test_direct_proxy_pass_and_comments(self):
        text = """
        # server { proxy_pass http://127.0.0.1:1; }
        http {
          server {
            listen 80;
            server_name a.example.test b.example.test;  # commentaire
            location / { proxy_pass http://127.0.0.1:9000/; }
            location /x { proxy_pass http://[::1]:9001; }
            location /y { proxy_pass http://$backend; }
          }
          server { listen 80; return 404; }
        }
        """
        (info,) = nginx_vhost.parse_vhost(text)
        self.assertEqual(
            info.server_names, ["a.example.test", "b.example.test"]
        )
        self.assertEqual(info.upstream_ports, [9000, 9001])
        self.assertEqual(info.local_ports, [9000, 9001])
        self.assertFalse(info.managed)

    def test_local_ports_only_on_loopback(self):
        text = """
        upstream far { server 192.0.2.20:8069; }
        upstream near { server localhost:8072; }
        server {
          server_name c.example.test;
          location / { proxy_pass http://far; }
          location /websocket { proxy_pass http://near; }
          location /z { proxy_pass http://198.51.100.4:8071; }
        }
        """
        (info,) = nginx_vhost.parse_vhost(text)
        self.assertEqual(info.upstream_ports, [8069, 8072, 8071])
        self.assertEqual(info.local_ports, [8072])
        data = info.to_dict()
        self.assertEqual(data["local_ports"], [8072])
        self.assertEqual(nginx_vhost.VhostInfo.from_dict(data), info)

    def test_tolerant(self):
        for text in ("", None, "}}} server {", "server { proxy_pass", "{;;}"):
            with self.subTest(text=text):
                self.assertIsInstance(nginx_vhost.parse_vhost(text), list)
        (info,) = nginx_vhost.parse_vhost(
            "server { server_name x.example.test; location / { proxy_pass http://127.0.0.1:8069;"
        )
        self.assertEqual(info.upstream_ports, [8069])

    def test_quoted_values(self):
        text = (
            'server { server_name "q.example.test"; ssl_certificate "/srv/a b.pem";'
            " location / { proxy_pass http://127.0.0.1:8069; } }"
        )
        (info,) = nginx_vhost.parse_vhost(text)
        self.assertEqual(info.server_names, ["q.example.test"])
        self.assertEqual(info.cert_path, "/srv/a b.pem")
        self.assertTrue(info.tls)


class TestSameNames(unittest.TestCase):
    def test_only_unmanaged_sharing_a_name(self):
        spec = VhostSpec(["example.test", "*.example.test"])
        index = [
            VhostInfo("/a", ["example.test"], [8069], managed=False),
            VhostInfo("/b", ["EXAMPLE.test"], [8069], managed=True, base="x"),
            VhostInfo("/c", ["other.example.test"], [8069], managed=False),
            VhostInfo("/d", ["*.example.test"], [9000], managed=False),
        ]
        found = nginx_vhost.same_names(spec, index)
        self.assertEqual([i.path for i in found], ["/a", "/d"])
        self.assertEqual(nginx_vhost.same_names(spec, None), [])


class TestChatBackupAndAcme(unittest.TestCase):
    def test_backup_server_is_read_back(self):
        spec = nginx_vhost.VhostSpec(
            domains=["example.test"], chat_backup_port=8069
        )
        text = nginx_vhost.render_vhost(spec)
        self.assertIn("server 127.0.0.1:8069 backup;", text)
        info = nginx_vhost.parse_vhost(text)[0]
        self.assertEqual(info.upstream_ports, [8069, 8072])

    def test_backup_equal_to_longpolling_is_dropped(self):
        spec = nginx_vhost.VhostSpec(
            domains=["example.test"],
            longpolling_port=8069,
            chat_backup_port=8069,
        ).validate()
        self.assertIsNone(spec.chat_backup_port)

    def test_acme_vhost_serves_only_the_challenge(self):
        text = nginx_vhost.render_acme_vhost(
            nginx_vhost.VhostSpec(domains=["example.test"])
        )
        self.assertNotIn("proxy_pass", text)
        self.assertIn("return 503;", text)
        self.assertEqual(nginx_vhost.parse_vhost(text), [])


if __name__ == "__main__":
    unittest.main()
