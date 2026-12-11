#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'éditeur ligne à ligne des fichiers de configuration d'Odoo.

Ce que ces tests gardent :

- une ligne qu'aucune modification ne vise ressort octet pour octet :
  commentaires, clés inconnues, espacement, fin de fichier ;
- une clé en double se réduit à sa dernière occurrence, une clé absente
  s'ajoute dans sa section, une section absente en fin de fichier ;
- les alias d'Odoo (xmlrpc_port, longpolling_port, xmlrpc_interface)
  suivent leur clé canonique, et xmlrpcs_port n'est jamais écrit ;
- une valeur porteuse d'un saut de ligne est refusée avant d'injecter
  une clé ;
- le mot de passe maître haché se vérifie, et ne se résume jamais par sa
  valeur.
"""

import base64
import hashlib
import unittest

from script.deploy_local import common, odoo_conf
from script.deploy_local.odoo_conf import ConfEdit, OdooConf
from script.deploy_local.tuning import (
    Questionnaire,
    QueueJobSettings,
    compute,
    validate_free,
)

# Un config.conf tel que generate_config.sh l'écrit, enrichi d'un
# commentaire, d'une clé inconnue et d'un espacement inhabituel.
CONFIG_CONF = """[options]
; commentaire de l'opérateur
admin_passwd = admin
db_host = localhost
xmlrpc_port = 8069
longpolling_port = 8072
addons_path = /srv/erplibre_demo/odoo18.0/addons,/srv/erplibre_demo/addons
cle_inconnue=valeur:avec=delimiteurs
  # commentaire indenté
workers   =   0
xmlrpc_interface = 127.0.0.1

# fin du fichier
"""

IMAGE_CONF = """[options]
; addons_path = /commente
port = 8069
addons_path = /usr/lib/python3/dist-packages/odoo/addons,
    /mnt/extra-addons
xmlrpc_port = 8069
"""


def _lines(text):
    return text.splitlines(keepends=True)


class TestParseAndRead(unittest.TestCase):
    def test_get_semantics(self):
        conf = OdooConf.parse(CONFIG_CONF)
        self.assertEqual(conf.get("options", "workers"), "0")
        self.assertEqual(conf.get("options", "WORKERS"), "0")
        self.assertEqual(
            conf.get("options", "cle_inconnue"), "valeur:avec=delimiteurs"
        )
        self.assertIsNone(conf.get("options", "absente"))
        self.assertEqual(conf.get("options", "absente", "x"), "x")
        self.assertIsNone(conf.get("queue_job", "channels"))
        self.assertEqual(conf.sections(), ["options"])

    def test_colon_delimiter_and_last_occurrence(self):
        conf = OdooConf.parse(
            "[options]\nworkers: 2\nworkers = 3\n"
            "[queue_job]\nchannels=root:1\n"
        )
        self.assertEqual(conf.get("options", "workers"), "3")
        self.assertEqual(conf.get("queue_job", "channels"), "root:1")
        self.assertEqual(conf.items("options"), {"workers": "3"})

    def test_continuation_lines(self):
        conf = OdooConf.parse(IMAGE_CONF)
        self.assertEqual(
            conf.get("options", "addons_path"),
            "/usr/lib/python3/dist-packages/odoo/addons,\n/mnt/extra-addons",
        )
        self.assertEqual(conf.get("options", "xmlrpc_port"), "8069")

    def test_commented_keys_are_not_read(self):
        conf = OdooConf.parse("[options]\n; workers = 4\n# dbfilter = x\n")
        self.assertFalse(conf.has("options", "workers"))
        self.assertFalse(conf.has("options", "dbfilter"))

    def test_render_is_identity(self):
        for text in (CONFIG_CONF, IMAGE_CONF, "", "[options]\nx = 1"):
            self.assertEqual(OdooConf.parse(text).render(), text)


class TestSet(unittest.TestCase):
    def test_untouched_lines_byte_identical(self):
        conf = OdooConf.parse(CONFIG_CONF)
        conf.set("options", "workers", "4")
        before, after = _lines(CONFIG_CONF), _lines(conf.render())
        self.assertEqual(len(before), len(after))
        changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
        self.assertEqual(len(changed), 1)
        # L'espacement de la ligne d'origine est gardé.
        self.assertEqual(after[changed[0]], "workers   =   4\n")

    def test_duplicates_collapse_to_the_last(self):
        text = "[options]\nworkers = 1\ndb_host = h\nworkers=2\n"
        conf = OdooConf.parse(text)
        conf.set("options", "workers", "5")
        self.assertEqual(conf.render(), "[options]\ndb_host = h\nworkers=5\n")

    def test_absent_key_after_last_active_line(self):
        text = "[options]\nworkers = 1\n\n; commentaire final\n"
        conf = OdooConf.parse(text)
        conf.set("options", "dbfilter", "^%d$")
        self.assertEqual(
            conf.render(),
            "[options]\nworkers = 1\ndbfilter = ^%d$\n\n; commentaire final\n",
        )

    def test_absent_key_after_continuation(self):
        conf = OdooConf.parse(IMAGE_CONF.replace("xmlrpc_port = 8069\n", ""))
        conf.set("options", "workers", "2")
        self.assertTrue(
            conf.render().endswith("    /mnt/extra-addons\nworkers = 2\n")
        )

    def test_empty_section_gets_key_after_header(self):
        conf = OdooConf.parse("[options]\n\n[autre]\nx = 1\n")
        conf.set("options", "workers", "2")
        self.assertEqual(
            conf.render(), "[options]\nworkers = 2\n\n[autre]\nx = 1\n"
        )

    def test_section_created_at_end(self):
        conf = OdooConf.parse("[options]\nworkers = 2")
        conf.set("queue_job", "channels", "root:2")
        self.assertEqual(
            conf.render(),
            "[options]\nworkers = 2\n\n[queue_job]\nchannels = root:2\n",
        )
        empty = OdooConf.parse("")
        empty.set("options", "workers", "2")
        self.assertEqual(empty.render(), "[options]\nworkers = 2\n")

    def test_missing_trailing_newline_is_added_before_append(self):
        conf = OdooConf.parse("[options]\nworkers = 2")
        conf.set("options", "max_cron_threads", "1")
        self.assertEqual(
            conf.render(), "[options]\nworkers = 2\nmax_cron_threads = 1\n"
        )

    def test_replacing_keeps_a_missing_final_newline(self):
        conf = OdooConf.parse("[options]\nworkers = 2")
        conf.set("options", "workers", "3")
        self.assertEqual(conf.render(), "[options]\nworkers = 3")

    def test_crlf_files_stay_crlf(self):
        conf = OdooConf.parse("[options]\r\nworkers = 2\r\n")
        conf.set("options", "dbfilter", "x")
        self.assertEqual(
            conf.render(), "[options]\r\nworkers = 2\r\ndbfilter = x\r\n"
        )

    def test_commented_line_never_uncommented(self):
        text = "[options]\n; workers = 4\n"
        conf = OdooConf.parse(text)
        conf.set("options", "workers", "2")
        # Sans ligne active, la clé suit l'en-tête de section.
        self.assertEqual(
            conf.render(), "[options]\nworkers = 2\n; workers = 4\n"
        )

    def test_continuation_dropped_on_replace(self):
        conf = OdooConf.parse(IMAGE_CONF)
        conf.set("options", "addons_path", "/a,/b")
        self.assertNotIn("/mnt/extra-addons", conf.render())
        self.assertIn("addons_path = /a,/b\nxmlrpc_port", conf.render())

    def test_injection_refused(self):
        conf = OdooConf.parse(CONFIG_CONF)
        for value in ("x\nadmin_passwd = y", "x\radmin_passwd = y", "x\0"):
            with self.subTest(value=value):
                with self.assertRaises(common.ValidationError):
                    conf.set("options", "dbfilter", value)
        for key in ("db filter", "a=b", "x\ny", ""):
            with self.subTest(key=key):
                with self.assertRaises(common.ValidationError):
                    conf.set("options", key, "1")
        with self.assertRaises(common.ValidationError):
            conf.set("options", "admin_passwd", common.Secret("inventé"))
        self.assertEqual(conf.render(), CONFIG_CONF)

    def test_bool_value(self):
        conf = OdooConf.parse("[options]\n")
        conf.set("options", "list_db", False)
        self.assertEqual(conf.get("options", "list_db"), "False")


class TestUnset(unittest.TestCase):
    def test_unset_all_occurrences(self):
        conf = OdooConf.parse("[options]\na = 1\nb = 2\na = 3\n")
        self.assertTrue(conf.unset("options", "A"))
        self.assertEqual(conf.render(), "[options]\nb = 2\n")
        self.assertFalse(conf.unset("options", "a"))

    def test_unset_removes_continuation(self):
        conf = OdooConf.parse(IMAGE_CONF)
        conf.unset("options", "addons_path")
        self.assertNotIn("extra-addons", conf.render())
        self.assertIn("; addons_path = /commente", conf.render())


class TestPortsAndInterface(unittest.TestCase):
    def test_port_keys(self):
        self.assertEqual(
            odoo_conf.port_keys("18.0")["longpolling"],
            ("gevent_port", "longpolling_port"),
        )
        self.assertEqual(
            odoo_conf.port_keys("14.0")["longpolling"], ("longpolling_port",)
        )
        self.assertNotIn("xmlrpcs", odoo_conf.port_keys("18.0"))

    def test_read_ports(self):
        conf = OdooConf.parse(
            "[options]\nxmlrpc_port = 8169\nlongpolling_port = 8172\n"
        )
        ports = odoo_conf.read_ports(conf, "18.0")
        self.assertEqual((ports.http, ports.longpolling), (8169, 8172))
        self.assertIsNone(ports.xmlrpcs)
        conf.set("options", "gevent_port", "8272")
        self.assertEqual(odoo_conf.read_ports(conf, "18.0").longpolling, 8272)
        empty = odoo_conf.read_ports(OdooConf.parse(""), "18.0")
        self.assertEqual((empty.http, empty.longpolling), (8069, 8072))

    def test_read_interface(self):
        self.assertEqual(
            odoo_conf.read_interface(OdooConf.parse(CONFIG_CONF)),
            "127.0.0.1",
        )
        self.assertIsNone(odoo_conf.read_interface(OdooConf.parse("")))

    def test_ports_edit_odoo18_updates_aliases(self):
        edit = odoo_conf.build_edit(
            odoo_version="18.0",
            ports=common.Ports(http=8169, longpolling=8172, xmlrpcs=8171),
        )
        self.assertEqual(
            edit.set_options, {"http_port": "8169", "gevent_port": "8172"}
        )
        text = odoo_conf.apply_edit(CONFIG_CONF, edit)
        conf = OdooConf.parse(text)
        self.assertEqual(conf.get("options", "http_port"), "8169")
        self.assertEqual(conf.get("options", "xmlrpc_port"), "8169")
        self.assertEqual(conf.get("options", "gevent_port"), "8172")
        self.assertEqual(conf.get("options", "longpolling_port"), "8172")
        self.assertNotIn("xmlrpcs_port", text)
        # Les alias gardent leur place d'origine.
        self.assertIn("xmlrpc_port = 8169\nlongpolling_port = 8172\n", text)

    def test_ports_edit_odoo14_has_no_gevent_port(self):
        edit = odoo_conf.build_edit(
            odoo_version="14.0",
            ports=common.Ports(http=8169, longpolling=8172, xmlrpcs=None),
        )
        text = odoo_conf.apply_edit(CONFIG_CONF, edit)
        self.assertNotIn("gevent_port", text)
        conf = OdooConf.parse(text)
        self.assertEqual(conf.get("options", "longpolling_port"), "8172")
        self.assertEqual(conf.get("options", "xmlrpc_port"), "8169")

    def test_alias_not_created_when_absent(self):
        edit = odoo_conf.build_edit(
            odoo_version="18.0",
            ports=common.Ports(http=8169, longpolling=8172, xmlrpcs=None),
        )
        text = odoo_conf.apply_edit("[options]\n", edit)
        self.assertNotIn("xmlrpc_port", text)
        self.assertNotIn("longpolling_port", text)

    def test_interface_set_and_unset_with_alias(self):
        edit = odoo_conf.build_edit(odoo_version="18.0", http_interface="::1")
        conf = OdooConf.parse(odoo_conf.apply_edit(CONFIG_CONF, edit))
        self.assertEqual(conf.get("options", "http_interface"), "::1")
        self.assertEqual(conf.get("options", "xmlrpc_interface"), "::1")
        edit = odoo_conf.build_edit(odoo_version="18.0", http_interface="")
        self.assertEqual(edit.unset_options, ["http_interface"])
        text = odoo_conf.apply_edit(conf.render(), edit)
        self.assertNotIn("interface", text)

    def test_interface_refused(self):
        for value in ("partout", "127.0.0.1\nworkers = 9"):
            with self.subTest(value=value):
                with self.assertRaises(common.ValidationError):
                    odoo_conf.build_edit(
                        odoo_version="18.0", http_interface=value
                    )

    def test_docker_internal_ignores_ports_and_interface(self):
        edit = odoo_conf.build_edit(
            odoo_version="18.0",
            ports=common.Ports(http=8169, longpolling=8172, xmlrpcs=None),
            http_interface="127.0.0.1",
            docker_internal=True,
        )
        self.assertTrue(edit.is_empty())

    def test_invalid_ports_refused(self):
        with self.assertRaises(common.ValidationError):
            odoo_conf.build_edit(
                odoo_version="18.0",
                ports=common.Ports(http=8169, longpolling=8169, xmlrpcs=None),
            )


class TestServerWideModules(unittest.TestCase):
    def test_merge(self):
        merge = odoo_conf.merge_server_wide_modules
        self.assertEqual(merge("web"), "web,base,queue_job")
        self.assertEqual(merge(None), "base,web,queue_job")
        self.assertEqual(merge(""), "base,web,queue_job")
        self.assertEqual(merge("None"), "base,web,queue_job")
        self.assertEqual(
            merge("base, web,dbfilter_from_header,web"),
            "base,web,dbfilter_from_header,queue_job",
        )
        self.assertEqual(merge("a", add=("b",)), "a,b")


class TestTuningEdit(unittest.TestCase):
    def setUp(self):
        self.tuning = compute(
            Questionnaire(concurrent_users=60, cpu_count=4, ram_mb=8192)
        )

    def test_queue_job_section_after_options(self):
        edit = odoo_conf.build_edit(odoo_version="18.0", tuning=self.tuning)
        text = odoo_conf.apply_edit(CONFIG_CONF, edit)
        conf = OdooConf.parse(text)
        self.assertEqual(conf.sections(), ["options", "queue_job"])
        self.assertEqual(conf.get("queue_job", "channels"), "root:4")
        self.assertIsNone(conf.get("queue_job", "host"))
        self.assertIsNone(conf.get("queue_job", "port"))
        self.assertEqual(
            conf.get("options", "server_wide_modules"), "base,web,queue_job"
        )
        self.assertEqual(conf.get("options", "workers"), "7")
        self.assertTrue(text.startswith(CONFIG_CONF.split("workers")[0]))
        self.assertTrue(text.endswith("[queue_job]\nchannels = root:4\n"))
        # Une seconde application ne change plus rien.
        self.assertEqual(odoo_conf.apply_edit(text, edit), text)

    def test_existing_server_wide_merged(self):
        text = "[options]\nserver_wide_modules = web,module_maison\n"
        edit = odoo_conf.build_edit(odoo_version="18.0", tuning=self.tuning)
        conf = OdooConf.parse(odoo_conf.apply_edit(text, edit))
        self.assertEqual(
            conf.get("options", "server_wide_modules"),
            "web,module_maison,base,queue_job",
        )

    def test_queue_job_disabled_removes_nothing(self):
        self.tuning.queue_job.enabled = False
        text = (
            "[options]\nserver_wide_modules = base,web,queue_job\n"
            "[queue_job]\nchannels = root:1\n"
        )
        edit = odoo_conf.build_edit(odoo_version="18.0", tuning=self.tuning)
        self.assertEqual(edit.add_server_wide, [])
        self.assertNotIn("queue_job", edit.set_sections)
        out = OdooConf.parse(odoo_conf.apply_edit(text, edit))
        self.assertEqual(
            out.get("options", "server_wide_modules"), "base,web,queue_job"
        )
        self.assertEqual(out.get("queue_job", "channels"), "root:1")

    def test_explicit_queue_job_host_port(self):
        tuned = validate_free(
            {"workers": 4},
            queue_job=QueueJobSettings(
                channels="root:2", host="127.0.0.1", port=8169
            ),
        )
        edit = odoo_conf.build_edit(odoo_version="18.0", tuning=tuned)
        self.assertEqual(
            edit.set_sections["queue_job"],
            {"channels": "root:2", "host": "127.0.0.1", "port": "8169"},
        )


class TestOtherOptions(unittest.TestCase):
    def test_flags_and_filters(self):
        edit = odoo_conf.build_edit(
            odoo_version="18.0",
            proxy_mode=True,
            dbfilter="^%d$",
            list_db=False,
            db_name="base_demo",
        )
        self.assertEqual(
            edit.set_options,
            {
                "proxy_mode": "True",
                "dbfilter": "^%d$",
                "list_db": "False",
                "db_name": "base_demo",
            },
        )
        edit = odoo_conf.build_edit(
            odoo_version="18.0", dbfilter="", db_name=""
        )
        self.assertEqual(edit.unset_options, ["dbfilter", "db_name"])
        self.assertEqual(
            edit.describe(), ["[options] -dbfilter", "[options] -db_name"]
        )

    def test_refusals(self):
        bad = [
            {"dbfilter": "^(%d$"},
            {"dbfilter": "x\nadmin_passwd = y"},
            {"db_name": "a\nb"},
            {"admin_passwd_hash": "admin"},
            {"admin_passwd_hash": common.Secret("$inventé")},
        ]
        for fields in bad:
            with self.subTest(fields=fields):
                with self.assertRaises(common.ValidationError):
                    odoo_conf.build_edit(odoo_version="18.0", **fields)

    def test_none_leaves_everything_untouched(self):
        edit = odoo_conf.build_edit(odoo_version="18.0")
        self.assertTrue(edit.is_empty())
        self.assertEqual(odoo_conf.apply_edit(CONFIG_CONF, edit), CONFIG_CONF)

    def test_unset_sections(self):
        edit = ConfEdit(unset_sections={"queue_job": ["host", "port"]})
        text = (
            "[options]\n[queue_job]\nchannels = root:1\nhost = h\nport = 1\n"
        )
        self.assertEqual(
            odoo_conf.apply_edit(text, edit),
            "[options]\n[queue_job]\nchannels = root:1\n",
        )


class TestConfEdit(unittest.TestCase):
    def test_describe_hides_admin_passwd(self):
        digest = odoo_conf.hash_admin_passwd(
            common.Secret("maitre-invente"), rounds=1000
        )
        tuned = compute(Questionnaire(concurrent_users=12))
        edit = odoo_conf.build_edit(
            odoo_version="18.0",
            tuning=tuned,
            admin_passwd_hash=digest,
            dbfilter="",
        )
        lines = edit.describe()
        self.assertIn("[options] admin_passwd = <hash>", lines)
        self.assertIn(f"[options] workers = {tuned.workers}", lines)
        self.assertIn("[queue_job] channels = root:1", lines)
        self.assertIn("[options] -dbfilter", lines)
        self.assertIn(
            "[options] server_wide_modules += base,web,queue_job", lines
        )
        self.assertFalse(any(digest in line for line in lines))

    def test_round_trip(self):
        edit = odoo_conf.build_edit(
            odoo_version="18.0",
            tuning=compute(Questionnaire()),
            dbfilter="",
            list_db=True,
        )
        self.assertEqual(ConfEdit.from_dict(edit.to_dict()), edit)
        self.assertFalse(edit.is_empty())
        self.assertTrue(ConfEdit.from_dict({}).is_empty())


class TestAdminPasswd(unittest.TestCase):
    def test_format_and_verification(self):
        salt = bytes(range(16))
        digest = odoo_conf.hash_admin_passwd(
            common.Secret("maitre-invente"), rounds=1000, salt=salt
        )
        prefix, scheme, rounds, ab64_salt, ab64_dk = digest.split("$")
        self.assertEqual(
            (prefix, scheme, rounds), ("", "pbkdf2-sha512", "1000")
        )
        self.assertNotIn("=", digest)
        self.assertNotIn("+", digest)

        def unab64(text):
            text = text.replace(".", "+")
            return base64.b64decode(text + "=" * (-len(text) % 4))

        self.assertEqual(unab64(ab64_salt), salt)
        expected = hashlib.pbkdf2_hmac(
            "sha512", b"maitre-invente", unab64(ab64_salt), int(rounds), 64
        )
        self.assertEqual(unab64(ab64_dk), expected)

    def test_passlib_verifies_when_available(self):
        try:
            from passlib.hash import pbkdf2_sha512
        except ImportError:
            self.skipTest("passlib absent")
        digest = odoo_conf.hash_admin_passwd(
            common.Secret("maitre-invente"), rounds=1000
        )
        self.assertTrue(pbkdf2_sha512.verify("maitre-invente", digest))

    def test_random_salt_and_empty_refused(self):
        a = odoo_conf.hash_admin_passwd(common.Secret("x-invente"), rounds=10)
        b = odoo_conf.hash_admin_passwd(common.Secret("x-invente"), rounds=10)
        self.assertNotEqual(a, b)
        self.assertTrue(a.startswith("$pbkdf2-sha512$10$"))
        with self.assertRaises(common.ValidationError):
            odoo_conf.hash_admin_passwd(common.Secret(""))


class TestReplaceAddonsPath(unittest.TestCase):
    def test_only_that_line_changes(self):
        text = odoo_conf.replace_addons_path(CONFIG_CONF, IMAGE_CONF)
        before, after = _lines(CONFIG_CONF), _lines(text)
        self.assertEqual(len(before), len(after))
        changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
        self.assertEqual(len(changed), 1)
        self.assertEqual(
            after[changed[0]],
            "addons_path = /usr/lib/python3/dist-packages/odoo/addons,"
            "/mnt/extra-addons\n",
        )

    def test_added_when_absent(self):
        text = odoo_conf.replace_addons_path(
            "[options]\nworkers = 2\n", "[options]\naddons_path = /a\n"
        )
        self.assertEqual(text, "[options]\nworkers = 2\naddons_path = /a\n")

    def test_image_without_addons_path(self):
        with self.assertRaises(common.ProbeError):
            odoo_conf.replace_addons_path(
                CONFIG_CONF, "[options]\n; addons_path = /x\n"
            )


class TestSummary(unittest.TestCase):
    def test_git_config(self):
        data = odoo_conf.summary(CONFIG_CONF, "18.0")
        self.assertEqual(
            data["ports"], {"http": 8069, "longpolling": 8072, "xmlrpcs": None}
        )
        self.assertEqual(data["workers"], 0)
        self.assertIsNone(data["max_cron_threads"])
        self.assertEqual(data["http_interface"], "127.0.0.1")
        self.assertEqual(data["admin_passwd"], "plain")
        self.assertFalse(data["has_gevent_port"])
        self.assertEqual(data["server_wide_modules"], [])
        self.assertFalse(data["queue_job"]["enabled"])
        self.assertIsNone(data["dbfilter"])
        self.assertNotIn("admin", repr(data).replace("admin_passwd", ""))

    def test_after_full_edit(self):
        tuned = compute(
            Questionnaire(concurrent_users=60, cpu_count=4, ram_mb=8192)
        )
        edit = odoo_conf.build_edit(
            odoo_version="18.0",
            ports=common.Ports(http=8169, longpolling=8172, xmlrpcs=None),
            tuning=tuned,
            proxy_mode=True,
            dbfilter="^%d$",
            list_db=False,
            admin_passwd_hash=odoo_conf.hash_admin_passwd(
                common.Secret("maitre-invente"), rounds=10
            ),
            db_name="base_demo",
        )
        data = odoo_conf.summary(
            odoo_conf.apply_edit(CONFIG_CONF, edit), "18.0"
        )
        self.assertEqual(data["ports"]["http"], 8169)
        self.assertEqual(data["ports"]["longpolling"], 8172)
        self.assertEqual(data["workers"], 7)
        self.assertEqual(data["max_cron_threads"], 2)
        self.assertEqual(data["limits"]["limit_request"], 65536)
        self.assertEqual(data["dbfilter"], "^%d$")
        self.assertIs(data["list_db"], False)
        self.assertIs(data["proxy_mode"], True)
        self.assertEqual(data["db_name"], "base_demo")
        self.assertEqual(data["admin_passwd"], "hashed")
        self.assertTrue(data["has_gevent_port"])
        self.assertEqual(
            data["queue_job"],
            {
                "enabled": True,
                "channels": "root:4",
                "host": None,
                "port": None,
            },
        )

    def test_empty_and_false_values(self):
        data = odoo_conf.summary(
            "[options]\ndb_name = False\nlist_db = peut-être\n", "16.0"
        )
        self.assertIsNone(data["db_name"])
        self.assertIsNone(data["list_db"])
        self.assertEqual(data["admin_passwd"], "absent")
        self.assertEqual(data["limits"]["limit_memory_soft"], None)


class TestLogOptions(unittest.TestCase):
    """logfile et log_handler : la source de la prison fail2ban."""

    def test_logfile_and_handler_edit(self):
        edit = odoo_conf.build_edit(
            odoo_version="18.0",
            logfile="/var/log/erplibre/erplibre_demo/odoo.log",
            log_handler=[":INFO", "odoo.addons.base.models.res_users:INFO"],
        )
        self.assertEqual(
            {
                "logfile": "/var/log/erplibre/erplibre_demo/odoo.log",
                "log_handler": ":INFO,odoo.addons.base.models.res_users:INFO",
            },
            edit.set_options,
        )
        text = odoo_conf.apply_edit("[options]\nlogfile = False\n", edit)
        summary = odoo_conf.summary(text, "18.0")
        self.assertEqual(
            "/var/log/erplibre/erplibre_demo/odoo.log", summary["logfile"]
        )
        self.assertEqual(
            [":INFO", "odoo.addons.base.models.res_users:INFO"],
            summary["log_handler"],
        )
        removed = odoo_conf.build_edit(odoo_version="18.0", logfile="")
        self.assertEqual(["logfile"], removed.unset_options)

    def test_refusals(self):
        for kw in (
            {"logfile": "relative/odoo.log"},
            {"logfile": "/var/log/a b.log"},
            {"log_handler": ["a,b"]},
            {"log_handler": [""]},
        ):
            with self.assertRaises(common.ValidationError, msg=kw):
                odoo_conf.build_edit(odoo_version="18.0", **kw)

    def test_summary_log_level_and_syslog(self):
        summary = odoo_conf.summary(
            "[options]\nlog_level = warn\nsyslog = True\n", "18.0"
        )
        self.assertEqual("warn", summary["log_level"])
        self.assertTrue(summary["syslog"])
        self.assertEqual([], summary["log_handler"])
        empty = odoo_conf.summary("[options]\n", "18.0")
        self.assertIsNone(empty["log_level"])
        self.assertIsNone(empty["syslog"])
        self.assertIsNone(empty["logfile"])


if __name__ == "__main__":
    unittest.main()
