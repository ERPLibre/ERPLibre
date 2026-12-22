#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""lib_erpnext et units : épinglage, systèmes, ports, SQL et rendus purs.

Ce qui se garde :
- l'épinglage du dépôt se lit, chaque étiquette dans sa série et porte un
  commit complet ; un défaut est refusé en le nommant ;
- les applications optionnelles s'ordonnent selon leurs dépendances ;
- seuls Debian 13 et Ubuntu 24.04+ amd64 sont reçus ;
- --port décale les cinq ports d'un bench ensemble, et refuse un décalage
  qui en sort ;
- le SQL du compte d'administration est idempotent et ne reçoit qu'un mot
  de passe alphanumérique ;
- seules les clés temporaires de bench new-site entrent et sortent de
  common_site_config.json ;
- l'unité lance bench start et refuse un chemin à espace.
"""

import copy
import json
import sys
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.erpnext import lib_erpnext, units  # noqa: E402


def donnees():
    with open(RACINE / lib_erpnext.PIN_JSON, encoding="utf-8") as f:
        return json.load(f)


class TestEpinglage(unittest.TestCase):
    def test_epinglage_du_depot(self):
        pin = lib_erpnext.read_pin(str(RACINE))
        self.assertEqual(pin["series"], "16")
        for app in ("frappe", "erpnext", *pin["apps"]):
            ref = lib_erpnext.app_ref(pin, app)
            self.assertTrue(ref["tag"].startswith("v16."), app)
            self.assertEqual(len(ref["commit"]), 40, app)
        self.assertEqual(set(pin["apps"]), set(lib_erpnext.OPTIONAL_APPS))
        self.assertEqual(pin["python"], "3.14")
        self.assertEqual(pin["node"], "24")
        self.assertTrue(pin["uv_url"].endswith(".tar.gz"))
        self.assertIn(pin["nvm_version"], pin["nvm_url"])

    def test_defauts_refuses(self):
        cas = {
            "étiquette hors série": ("frappe", "tag", "v15.1.0"),
            "commit court": ("erpnext", "commit", "abc123"),
        }
        for nom, (app, cle, valeur) in cas.items():
            with self.subTest(nom):
                data = donnees()
                data["series"]["16"][app][cle] = valeur
                with self.assertRaises(lib_erpnext.PinError):
                    lib_erpnext.parse_pin(data)
        data = donnees()
        data["series"]["16"]["apps"]["helpdesk"] = {
            "tag": "v16.1.0",
            "commit": "a" * 40,
        }
        with self.assertRaises(lib_erpnext.PinError):
            lib_erpnext.parse_pin(data)
        data = donnees()
        data["series"]["16"]["git_dependencies"] = ["../evade"]
        with self.assertRaises(lib_erpnext.PinError):
            lib_erpnext.parse_pin(data)
        for spec in ("org/nom", "org/nom#abc123", "../evade#" + "a" * 40):
            with self.subTest(archive=spec):
                data = donnees()
                data["series"]["16"]["tarball_dependencies"] = [spec]
                with self.assertRaises(lib_erpnext.PinError):
                    lib_erpnext.parse_pin(data)
        with self.assertRaises(lib_erpnext.PinError):
            lib_erpnext.parse_pin(donnees(), "15")
        with self.assertRaises(lib_erpnext.PinError):
            lib_erpnext.read_pin("/nonexistent")

    def test_applications_ordonnees(self):
        pin = lib_erpnext.read_pin(str(RACINE))
        self.assertEqual(
            lib_erpnext.parse_apps("payments, hrms,hrms", pin),
            ["hrms", "payments"],
        )
        self.assertEqual(lib_erpnext.parse_apps("", pin), [])
        with self.assertRaises(ValueError):
            lib_erpnext.parse_apps("hrms,helpdesk", pin)
        sans_crm = copy.deepcopy(pin)
        del sans_crm["apps"]["crm"]
        with self.assertRaises(ValueError):
            lib_erpnext.parse_apps("crm", sans_crm)

    def test_depots_a_cloner(self):
        pin = lib_erpnext.read_pin(str(RACINE))
        urls = lib_erpnext.git_repositories(pin, ["hrms"])
        self.assertEqual(urls[0], "https://github.com/frappe/frappe.git")
        self.assertIn("https://github.com/frappe/hrms.git", urls)
        self.assertNotIn("https://github.com/frappe/crm.git", urls)
        for repo in pin["git_dependencies"]:
            self.assertIn(f"https://github.com/{repo}.git", urls)

    def test_depots_d_une_application(self):
        # La construction du frontal de crm clone frappe/whatsapp : le
        # miroir ne le tient que si crm est choisi.
        pin = lib_erpnext.read_pin(str(RACINE))
        whatsapp = "https://github.com/frappe/whatsapp.git"
        self.assertIn(whatsapp, lib_erpnext.git_repositories(pin, ["crm"]))
        self.assertNotIn(whatsapp, lib_erpnext.git_repositories(pin, ["hrms"]))
        data = donnees()
        data["series"]["16"]["apps"]["crm"]["git_dependencies"] = ["../x"]
        with self.assertRaises(lib_erpnext.PinError):
            lib_erpnext.parse_pin(data)

    def test_version_de_mariadb(self):
        pin = lib_erpnext.read_pin(str(RACINE))
        self.assertEqual(pin["mariadb"], "11.8")
        self.assertEqual(
            lib_erpnext.mariadb_version("10.11.7-MariaDB-2ubuntu2"), (10, 11)
        )
        self.assertIsNone(lib_erpnext.mariadb_version("ERROR 2002"))
        self.assertTrue(
            lib_erpnext.mariadb_below_pin("10.11.7-MariaDB-2ubuntu2", pin)
        )
        for texte in ("11.8.3-MariaDB-0+deb13u1", "12.0.2-MariaDB", ""):
            with self.subTest(texte=texte):
                self.assertFalse(lib_erpnext.mariadb_below_pin(texte, pin))
        data = donnees()
        data["series"]["16"]["mariadb"] = "onze"
        with self.assertRaises(lib_erpnext.PinError):
            lib_erpnext.parse_pin(data)

    def test_archives_de_codeload(self):
        data = donnees()
        data["series"]["16"]["tarball_dependencies"] = ["org/nom#" + "b" * 40]
        pin = lib_erpnext.parse_pin(data)
        self.assertEqual(
            lib_erpnext.tarball_urls(pin),
            ["https://codeload.github.com/org/nom/tar.gz/" + "b" * 40],
        )
        del data["series"]["16"]["tarball_dependencies"]
        self.assertEqual(
            lib_erpnext.tarball_urls(lib_erpnext.parse_pin(data)), []
        )


class TestSysteme(unittest.TestCase):
    def test_systemes(self):
        recus = (("debian", "13"), ("ubuntu", "24.04"), ("ubuntu", "26.04"))
        for os_id, version in recus:
            with self.subTest(os_id=os_id, version=version):
                ok, _raison = lib_erpnext.system_support(
                    os_id, version, "x86_64"
                )
                self.assertTrue(ok)
        refuses = (
            ("debian", "12"),
            ("debian", "14"),
            ("ubuntu", "22.04"),
            ("fedora", "43"),
            ("arch", ""),
            ("nixos", "25.05"),
        )
        for os_id, version in refuses:
            with self.subTest(os_id=os_id, version=version):
                ok, raison = lib_erpnext.system_support(
                    os_id, version, "x86_64"
                )
                self.assertFalse(ok)
                self.assertIn(os_id, lib_erpnext.refusal_text(raison))
        for machine in ("aarch64", "s390x"):
            ok, raison = lib_erpnext.system_support("debian", "13", machine)
            self.assertFalse(ok)
            self.assertIn(machine, lib_erpnext.refusal_text(raison))

    def test_nom_d_instance(self):
        self.assertTrue(lib_erpnext.valid_instance_name("e" * 24))
        self.assertFalse(lib_erpnext.valid_instance_name("e" * 25))
        self.assertFalse(lib_erpnext.valid_instance_name("Demo"))


class TestPorts(unittest.TestCase):
    def test_ports_par_defaut(self):
        self.assertEqual(lib_erpnext.bench_ports(8000), lib_erpnext.BASE_PORTS)

    def test_decalage(self):
        ports = lib_erpnext.bench_ports(8005)
        self.assertEqual(ports["socketio_port"], 9005)
        self.assertEqual(ports["redis_cache"], 13005)
        self.assertEqual(len(set(ports.values())), 5)
        self.assertIsNone(lib_erpnext.bench_ports(63000))
        self.assertIsNone(lib_erpnext.bench_ports(2000))

    def test_configuration(self):
        conf = lib_erpnext.ports_config(lib_erpnext.bench_ports(8000))
        self.assertEqual(conf["webserver_port"], 8000)
        self.assertEqual(conf["redis_queue"], "redis://127.0.0.1:11000")
        self.assertEqual(conf["redis_socketio"], conf["redis_cache"])


class TestMariadb(unittest.TestCase):
    def test_sql_du_compte(self):
        sql = lib_erpnext.mariadb_admin_sql("erpnext_demo_admin", "Abc123")
        for hote in ("localhost", "127.0.0.1"):
            compte = f"'erpnext_demo_admin'@'{hote}'"
            self.assertIn(f"CREATE USER IF NOT EXISTS {compte}", sql)
            self.assertIn(f"ALTER USER {compte}", sql)
            self.assertIn(f"TO {compte} WITH GRANT OPTION", sql)
        self.assertNotIn("root", sql)
        for mauvais in ("a'b", "", "a b", "a;b"):
            with self.assertRaises(ValueError):
                lib_erpnext.mariadb_admin_sql("erpnext_demo_admin", mauvais)
        with self.assertRaises(ValueError):
            lib_erpnext.mariadb_admin_sql("x'@'%", "Abc123")

    def test_configuration_utf8mb4(self):
        texte = lib_erpnext.render_mariadb_conf()
        self.assertIn("[mysqld]", texte)
        self.assertIn("character-set-server = utf8mb4", texte)
        self.assertIn("collation-server = utf8mb4_unicode_ci", texte)
        # Préfixe loose- : MariaDB 10.11 ignore l'option qu'il ne connaît
        # pas au lieu de refuser de démarrer.
        mysqld = texte.split("[mysqld]")[1].split("[mysql]")[0]
        self.assertIn("loose-innodb-snapshot-isolation = OFF", mysqld)

    def test_compte_distinct_de_root(self):
        self.assertEqual(
            lib_erpnext.mariadb_admin("demo"), "erpnext_demo_admin"
        )


class TestConfiguration(unittest.TestCase):
    def test_cles_temporaires(self):
        conf = {"webserver_port": 8000}
        avec = lib_erpnext.with_temp_conf(
            conf, {"root_password": "x", "admin_password": "y"}
        )
        self.assertEqual(avec["root_password"], "x")
        self.assertNotIn("root_password", conf)
        self.assertEqual(lib_erpnext.without_temp_conf(avec), conf)
        with self.assertRaises(ValueError):
            lib_erpnext.with_temp_conf(conf, {"db_password": "x"})

    def test_format_de_bench(self):
        texte = lib_erpnext.dump_conf({"b": 1, "a": 2})
        self.assertEqual(texte, '{\n "a": 2,\n "b": 1\n}')

    def test_ram(self):
        self.assertTrue(lib_erpnext.ram_warning(4096))
        self.assertFalse(lib_erpnext.ram_warning(8192))
        self.assertFalse(lib_erpnext.ram_warning(None))
        self.assertGreaterEqual(
            lib_erpnext.RAM_RECOMMENDED_MB, lib_erpnext.RAM_MIN_MB
        )

    def test_site(self):
        self.assertEqual(lib_erpnext.site_name("demo"), "demo.localhost")


class TestUnite(unittest.TestCase):
    def test_unite(self):
        texte = units.render_user_unit(
            "demo", "/b", "/t/bench/bin/bench", "/n:/usr/bin", "/s/bench.log"
        )
        self.assertIn("WorkingDirectory=/b\n", texte)
        self.assertIn("ExecStart=/t/bench/bin/bench start\n", texte)
        self.assertIn("Environment=PATH=/n:/usr/bin\n", texte)
        self.assertIn("StandardOutput=append:/s/bench.log\n", texte)
        self.assertIn("WantedBy=default.target", texte)
        with self.assertRaises(ValueError):
            units.render_user_unit("demo", "/a b", "/x", "/p", "/l")
        self.assertEqual(
            units.unit_name("demo"), "erplibre-erpnext-demo.service"
        )


if __name__ == "__main__":
    unittest.main()
