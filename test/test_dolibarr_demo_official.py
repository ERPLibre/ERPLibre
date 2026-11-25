#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La démonstration officielle de Dolibarr, chargée sans initdemo.sh.

Un système simulé joue MariaDB et PHP ; la sauvegarde et la migration sont
remplacées par des témoins. Ce qui se garde :
- refusée avant la sauvegarde hors d'une instance native de développement
  sur MariaDB, ou sans vidage dans dev/initdemo ;
- le vidage le plus récent est choisi, par version et non par nom ;
- ni le mot de passe de la base ni celui de l'administrateur ne passent
  dans argv ;
- install.lock et dolibarr.log de l'instance restent ceux de l'instance ;
- l'ordre : sauvegarde, tables comptables ôtées, vidage, dates décalées,
  documents copiés, migration, comptes ;
- l'administrateur reprend le mot de passe de l'instance, tout autre
  compte est désactivé, aucune clé d'API de la démonstration ne reste ;
- les options du vidage qui relâchent une protection sont supprimées.
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.dolibarr import demo_official  # noqa: E402

MDP_BASE = "MdpBaseInvente7"
MDP_ADMIN = "MdpAdminInvente9"


class Systeme:
    def __init__(self, ordre):
        self.ordre = ordre
        self.appels = []  # (argv, env, stdin)
        self.echec = set()

    def run(self, argv, env=None, stdin_path=None):
        recu = Path(stdin_path).read_text() if stdin_path else None
        self.appels.append((list(argv), dict(env or {}), recu))
        joint = " ".join(argv)
        if any(m in joint for m in self.echec):
            return 1, "ERROR"
        if "DROP TABLE" in joint:
            self.ordre.append("drop")
        elif argv[:1] == ["mariadb"] and stdin_path:
            self.ordre.append("load")
        elif "updatedemo.php" in joint:
            self.ordre.append("updatedemo")
        elif "setstatus(0)" in joint:
            self.ordre.append("accounts")
            return 0, "bruit\nERPLIBRE_SETUP_OK\n"
        return 0, ""

    def engine(self, moteur):
        return {
            "moteur": moteur,
            "sans_sudo": True,
            "avec_sudo": False,
            "rootless": True,
            "docker_host": None,
        }


class Banc(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        self.code = self.racine / "dolibarr"
        self.initdemo = self.code / "dev" / "initdemo"
        demo = self.initdemo / "documents_demo"
        (demo / "mycompany" / "logos").mkdir(parents=True)
        (demo / "mycompany" / "logos" / "logo.png").write_text("logo")
        (demo / "install.lock").write_text("verrou de la demo")
        (demo / "dolibarr.log").write_text("journal de la demo")
        for v in ("3.5.0", "24.0.0"):
            (self.initdemo / f"mysqldump_dolibarr_{v}.sql").write_text(
                f"-- {v}\n"
            )
        install = self.code / "htdocs" / "install"
        (install / "doctemplates" / "invoices").mkdir(parents=True)
        (install / "doctemplates" / "invoices" / "modele.odt").write_text("o")
        (install / "medias").mkdir()
        (install / "medias" / "fond.png").write_text("m")
        (self.code / "doc" / "images").mkdir(parents=True)
        (self.code / "doc" / "images" / "schema.png").write_text("s")
        self.etat = self.racine / "etat"
        self.docs = self.etat / "documents"
        self.docs.mkdir(parents=True)
        (self.docs / "install.lock").write_text("verrou de l'instance")
        (self.docs / "dolibarr.log").write_text("journal de l'instance")
        (self.etat / "secrets.env").write_text(
            f"DB_PASSWORD={MDP_BASE}\nADMIN_PASSWORD={MDP_ADMIN}\n"
        )
        self.entree = {
            "mode": "dev",
            "runtime": "native",
            "db": "mariadb",
            "db_name": "dolibarr_erp",
            "code_root": str(self.code),
            "data_root": str(self.docs),
            "state_dir": str(self.etat),
            "admin_login": "admin",
            "secrets": f"file:{self.etat}/secrets.env",
        }
        self.ordre = []
        self.site = []
        self.en_marche = True
        self.sys = Systeme(self.ordre)
        self.sauvegardes = []
        self.migrations = []

        def cree(name, entry, system, dest, stamp):
            self.ordre.append("backup")
            self.sauvegardes.append((dest, stamp))
            return str(self.racine / "erp-pre-demo.tar.gz")

        def migre(entry, system, from_v, to_v):
            self.ordre.append("migrate")
            self.migrations.append((from_v, to_v))

        copie = demo_official.copy_demo

        def copie_notee(*args):
            self.ordre.append("copy")
            return copie(*args)

        patches = [
            mock.patch.object(demo_official.backup, "create", cree),
            mock.patch.object(demo_official.upgrade, "migrate_native", migre),
            mock.patch.object(demo_official, "copy_demo", copie_notee),
            mock.patch.object(
                demo_official.upgrade,
                "stop_dev",
                lambda name, root: self.site.append("stop"),
            ),
            mock.patch.object(
                demo_official.upgrade,
                "start_dev",
                lambda name, root: self.site.append("start") or 0,
            ),
            mock.patch.object(
                demo_official,
                "site_running",
                lambda name, entry: self.en_marche,
            ),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def charger(self):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = demo_official.load(
                "erp",
                self.entree,
                self.sys,
                str(self.racine),
                "24.0.1",
                "20261124-100000",
            )
        return code, sortie.getvalue()

    def comptes(self):
        return [a for a in self.sys.appels if "setstatus(0)" in " ".join(a[0])]


class TestRefus(Banc):
    def test_refused_on_postgresql_container_prod_and_without_dump(self):
        cas = [
            {"db": "postgresql"},
            {"runtime": "container"},
            {"mode": "prod"},
        ]
        normale = self.entree
        for changement in cas:
            self.entree = dict(normale, **changement)
            self.assertTrue(
                demo_official.refusal(self.entree, str(self.code)), changement
            )
            code, _sortie = self.charger()
            self.assertEqual(code, 2, changement)
        self.entree = normale
        for vidage in self.initdemo.glob("mysqldump_dolibarr_*.sql"):
            vidage.unlink()
        self.assertTrue(demo_official.refusal(self.entree, str(self.code)))
        code, _sortie = self.charger()
        self.assertEqual(code, 2)
        self.assertEqual(self.sauvegardes, [])
        self.assertEqual(self.sys.appels, [])

    def test_refused_when_the_admin_login_is_not_the_demo_one(self):
        # Le vidage n'a pas d'autre administrateur que « admin » : un autre
        # login n'aurait plus aucun compte actif après le chargement.
        self.entree["admin_login"] = "gerant"
        self.assertIn(
            "admin", demo_official.refusal(self.entree, str(self.code))
        )
        code, _sortie = self.charger()
        self.assertEqual(code, 2)
        self.assertEqual(self.sauvegardes, [])

    def test_a_dump_newer_than_the_code_or_no_admin_password_writes_nothing(
        self,
    ):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = demo_official.load(
                "erp", self.entree, self.sys, str(self.racine), "23.0.4", "x"
            )
        self.assertEqual(code, 2)
        self.assertIn("24.0.0", sortie.getvalue())
        self.assertTrue(
            demo_official.refusal(self.entree, str(self.code), "23.0.4")
        )
        (self.etat / "secrets.env").write_text(f"DB_PASSWORD={MDP_BASE}\n")
        self.assertTrue(demo_official.refusal(self.entree, str(self.code)))
        code, _sortie = self.charger()
        self.assertEqual(code, 2)
        self.assertEqual(self.sauvegardes, [])
        self.assertEqual(self.sys.appels, [])

    def test_a_dev_mariadb_instance_with_a_dump_is_accepted(self):
        self.assertEqual(
            demo_official.refusal(self.entree, str(self.code)), ""
        )


class TestVidage(Banc):
    def test_highest_dump_is_chosen(self):
        chemin, version = demo_official.dump_of(str(self.code))
        self.assertEqual(version, "24.0.0")
        self.assertEqual(
            chemin, str(self.initdemo / "mysqldump_dolibarr_24.0.0.sql")
        )
        self.assertIsNone(demo_official.dump_of(str(self.racine / "rien")))


class TestChargement(Banc):
    def test_steps_in_order(self):
        code, sortie = self.charger()
        self.assertEqual(code, 0, sortie)
        self.assertEqual(
            self.ordre,
            [
                "backup",
                "drop",
                "load",
                "updatedemo",
                "copy",
                "migrate",
                "accounts",
            ],
        )
        self.assertEqual(
            self.sauvegardes,
            [
                (
                    str(
                        self.racine
                        / "private"
                        / "dolibarr"
                        / "backups"
                        / "erp"
                    ),
                    "pre-demo-20261124-100000",
                )
            ],
        )
        self.assertEqual(self.migrations, [("24.0.0", "24.0.1")])
        chargement = [
            a for a in self.sys.appels if a[0][:1] == ["mariadb"] and a[2]
        ]
        self.assertEqual(
            chargement[0][0], ["mariadb", "-u", "dolibarr_erp", "dolibarr_erp"]
        )
        self.assertEqual(chargement[0][2], "-- 24.0.0\n")
        maj = [
            a for a in self.sys.appels if "updatedemo.php" in " ".join(a[0])
        ]
        self.assertIn(f"cd {self.initdemo} && exec php", maj[0][0][-1])
        self.assertIn("updatedemo.php confirm", maj[0][0][-1])
        self.assertIn(
            demo_official.t(
                "Encrypted demo values stay unreadable: the instance keeps"
                " its own key."
            ),
            sortie,
        )

    def test_a_failed_backup_stops_everything(self):
        with mock.patch.object(
            demo_official.backup, "create", lambda *a, **k: None
        ):
            code, _sortie = self.charger()
        self.assertEqual(code, 1)
        self.assertEqual(self.sys.appels, [])

    def test_a_failed_load_stops_before_the_migration(self):
        self.sys.echec.add("dolibarr_erp dolibarr_erp")
        code, sortie = self.charger()
        self.assertEqual(code, 1)
        self.assertNotIn("migrate", self.ordre)
        self.assertNotIn("accounts", self.ordre)
        # La base à moitié chargée garde les comptes publics du vidage : le
        # site reste arrêté, et la sauvegarde d'avant est nommée.
        self.assertEqual(self.site, ["stop"])
        self.assertIn("erp-pre-demo.tar.gz", sortie)

    def test_a_failed_migration_or_account_step_keeps_the_site_stopped(self):
        def migre(entry, system, from_v, to_v):
            raise demo_official.upgrade.UpgradeError("step5")

        with mock.patch.object(demo_official.upgrade, "migrate_native", migre):
            code, _sortie = self.charger()
        self.assertEqual(code, 1)
        self.assertEqual(self.site, ["stop"])
        self.assertNotIn("accounts", self.ordre)
        self.site.clear()
        origine = self.sys.run

        def run(argv, env=None, stdin_path=None):
            if "setstatus(0)" in " ".join(argv):
                return 1, 'ERPLIBRE_SETUP_ERR ["password: weak"]\n'
            return origine(argv, env, stdin_path)

        self.sys.run = run
        code, _sortie = self.charger()
        self.assertEqual(code, 1)
        self.assertEqual(self.site, ["stop"])

    def test_an_unexpected_error_is_a_failed_step_not_a_traceback(self):
        del self.entree["db_name"]
        code, sortie = self.charger()
        self.assertEqual(code, 1)
        self.assertIn("db_name", sortie)
        self.assertEqual(self.site, ["stop"])

    def test_the_site_restarts_only_if_it_was_running(self):
        code, sortie = self.charger()
        self.assertEqual(code, 0, sortie)
        self.assertEqual(self.site, ["stop", "start"])
        self.site.clear()
        self.en_marche = False
        code, sortie = self.charger()
        self.assertEqual(code, 0, sortie)
        self.assertEqual(self.site, ["stop"])

    def test_password_never_in_argv(self):
        code, sortie = self.charger()
        self.assertEqual(code, 0, sortie)
        for argv, _env, _stdin in self.sys.appels:
            joint = " ".join(argv)
            self.assertNotIn(MDP_BASE, joint)
            self.assertNotIn(MDP_ADMIN, joint)
        bases = [a for a in self.sys.appels if a[0][:1] == ["mariadb"]]
        self.assertEqual(len(bases), 2)
        for _argv, env, _stdin in bases:
            self.assertEqual(env, {"MYSQL_PWD": MDP_BASE})
        self.assertNotIn(MDP_ADMIN, sortie)

    def test_install_lock_survives(self):
        code, sortie = self.charger()
        self.assertEqual(code, 0, sortie)
        self.assertEqual(
            (self.docs / "install.lock").read_text(), "verrou de l'instance"
        )
        self.assertEqual(
            (self.docs / "dolibarr.log").read_text(), "journal de l'instance"
        )
        self.assertEqual(
            (self.docs / "mycompany" / "logos" / "logo.png").read_text(),
            "logo",
        )
        self.assertTrue(
            (self.docs / "doctemplates" / "invoices" / "modele.odt").is_file()
        )
        self.assertTrue(
            (self.docs / "medias" / "image" / "fond.png").is_file()
        )
        ecm = self.docs / "ecm"
        self.assertTrue((ecm / "Images" / "schema.png").is_file())
        self.assertTrue((ecm / "Administrative documents").is_dir())

    def test_other_accounts_disabled(self):
        code, sortie = self.charger()
        self.assertEqual(code, 0, sortie)
        comptes = self.comptes()
        self.assertEqual(len(comptes), 1)
        argv, _env, recu = comptes[0]
        corps = " ".join(argv)
        self.assertIn("setstatus(0)", corps)
        self.assertIn("setPassword($user", corps)
        self.assertIn("api_key", corps)
        self.assertIn("ERPLIBRE_SETUP_DEMO", corps)
        # Les clés publiques du vidage se tirent dans PHP, à l'entité de
        # chaque ligne qui les porte, et ne sortent jamais : stdin n'en
        # porte que les noms.
        plat = " ".join(corps.split())
        self.assertIn("bin2hex(random_bytes(16))", plat)
        self.assertIn("(int) $o->entity", plat)
        self.assertNotIn("echo $", corps.replace('echo "', ""))
        # Un mot de passe refusé désactive aussi l'administrateur.
        echec = corps[corps.index("setPassword($user") :]
        echec = echec[: echec.index("erplibre_fail")]
        self.assertIn("$admin->setstatus(0)", echec)
        self.assertEqual(
            json.loads(recu),
            {
                "login": "admin",
                "password": MDP_ADMIN,
                "demo": "official",
                "keys": list(demo_official.DEMO_PUBLIC_KEYS),
                "drop": list(demo_official.DEMO_RELAXED),
            },
        )
        self.assertEqual(
            set(demo_official.DEMO_PUBLIC_KEYS),
            {
                "CRON_KEY",
                "MAIN_CRON_KEY",
                "WEBSERVICES_KEY",
                "MAIN_AGENDA_XCAL_EXPORTKEY",
                "CAPTURESERVER_SECURITY_KEY",
                "EVENTORGANIZATION_SECUREKEY",
            },
        )

    def test_relaxed_security_settings_of_the_dump_are_deleted(self):
        # Le vidage assouplit dol_eval et l'éditeur WYSIWYG ; ces options se
        # suppriment à toutes les entités, par leur nom sur stdin.
        code, sortie = self.charger()
        self.assertEqual(code, 0, sortie)
        argv, _env, recu = self.comptes()[0]
        plat = " ".join(" ".join(argv).split())
        self.assertIn("dolibarr_del_const($db, $n, -1)", plat)
        self.assertEqual(
            set(json.loads(recu)["drop"]),
            {
                "MAIN_ALLOW_UNSECURED_SPECIAL_CHARS_IN_DOL_EVAL",
                "MAIN_ALLOW_WYSIWYG_EVEN_ON_UNSECURED_EXTERNAL_HTTP_URL",
            },
        )
        self.assertNotIn("MAIN_ALLOW_UNSECURED", plat)
        # Les noms se vérifient comme ceux des clés avant toute écriture.
        validation = plat.index('erplibre_fail(array("invalid key name"))')
        self.assertLess(validation, plat.index("UPDATE "))
        self.assertIn("array_merge($keys, $drop)", plat)

    def test_a_refused_account_step_fails(self):
        origine = self.sys.run

        def run(argv, env=None, stdin_path=None):
            if "setstatus(0)" in " ".join(argv):
                origine(argv, env, stdin_path)
                return 1, 'ERPLIBRE_SETUP_ERR ["no user admin"]\n'
            return origine(argv, env, stdin_path)

        self.sys.run = run
        code, sortie = self.charger()
        self.assertEqual(code, 1)
        self.assertIn("no user admin", sortie)


if __name__ == "__main__":
    unittest.main()
