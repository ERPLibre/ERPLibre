#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Sauvegarder une instance Tryton : base, dossier de données, trytond.conf.

Un système simulé rend le vidage et le flux tar ; sed tourne pour de vrai ;
l'archive est vraiment écrite et relue. Ce qui se garde :
- l'archive porte db.dump, data.tar, trytond.conf et un manifeste avec la
  série, les versions et l'empreinte sha256 de chaque membre ;
- le vidage est au format personnalisé, sous le compte de l'instance, par
  TCP, son mot de passe dans l'environnement et jamais sur argv ;
- sans --with-secrets, trytond.conf perd le mot de passe de son URI et
  secrets.env n'y est pas ; avec, les deux y sont tels quels ;
- en production, données et configuration se lisent sous sudo, la base
  non ;
- un vidage qui échoue sort en 1 et ne laisse rien ; un dossier que git
  pourrait commiter est refusé avant toute écriture ;
- --keep ne garde que les N archives ordinaires les plus récentes, les
  sauvegardes de sûreté restent.
"""

import contextlib
import hashlib
import io
import json
import sys
import tarfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from tryton_ops_bench import MDP_ADMIN, MDP_BASE, Banc  # noqa: E402

from script.tryton import backup  # noqa: E402

DATE = "20261222-081500"


class Sauver(Banc):
    def sauver(self, *argv, date=DATE):
        return self.sortie_de(
            backup.main,
            ["create", "--instance", "demo", *argv],
            root=str(self.racine),
            system=self.sys,
            now=lambda: date,
        )

    def archive(self, date=DATE):
        return self.sauvegardes() / f"demo-{date}.tar.gz"

    def membres(self):
        with tarfile.open(self.archive()) as tar:
            return {
                m.name: tar.extractfile(m).read()
                for m in tar.getmembers()
                if m.isfile()
            }


class TestContenu(Sauver):
    def test_the_archive_holds_dump_data_conf_and_manifest(self):
        code, sortie = self.sauver()
        self.assertEqual(code, 0, sortie)
        membres = self.membres()
        self.assertEqual(
            set(membres),
            {"manifest.json", "db.dump", "data.tar", "trytond.conf"},
        )
        self.assertEqual(membres["db.dump"], b"PGDMP-invente")
        manifeste = json.loads(membres["manifest.json"])
        self.assertEqual(manifeste["erp"], "tryton")
        self.assertEqual(manifeste["series"], "8.0")
        self.assertEqual(manifeste["version"], "8.0.15")
        self.assertEqual(manifeste["db_name"], "tryton_demo")
        self.assertFalse(manifeste["secrets"])
        for nom in ("db.dump", "data.tar", "trytond.conf"):
            self.assertEqual(
                manifeste["sha256"][nom],
                hashlib.sha256(membres[nom]).hexdigest(),
                nom,
            )
        self.assertIn(str(self.archive()), sortie)

    def test_the_dump_is_custom_format_without_password_on_argv(self):
        self.sauver()
        vidage = self.sys.appel(lambda a: a[0] == "pg_dump")
        self.assertIn("--format=custom", vidage["argv"])
        self.assertEqual(
            vidage["argv"][1:5], ["-h", "127.0.0.1", "-U", "tryton_demo"]
        )
        self.assertNotIn(MDP_BASE, " ".join(vidage["argv"]))
        self.assertEqual(vidage["env"], {"PGPASSWORD": MDP_BASE})
        # libpq ne demande jamais le mot de passe sur /dev/tty.
        self.assertIn("--no-password", vidage["argv"])

    def test_without_secrets_the_conf_loses_its_password(self):
        self.sauver()
        conf = self.membres()["trytond.conf"].decode()
        self.assertNotIn(MDP_BASE, conf)
        self.assertIn("uri = postgresql://tryton_demo@127.0.0.1:5432/", conf)
        self.assertIn("listen = 127.0.0.1:8000", conf)

    def test_with_secrets_the_conf_and_secrets_are_kept(self):
        code, sortie = self.sauver("--with-secrets")
        self.assertEqual(code, 0, sortie)
        membres = self.membres()
        self.assertIn(MDP_BASE, membres["trytond.conf"].decode())
        self.assertIn(MDP_ADMIN, membres["secrets.env"].decode())
        manifeste = json.loads(membres["manifest.json"])
        self.assertTrue(manifeste["secrets"])
        self.assertIn("secrets.env", manifeste["sha256"])


class TestProduction(Sauver):
    prod = True

    def test_data_and_conf_are_read_under_sudo_the_database_is_not(self):
        code, sortie = self.sauver()
        self.assertEqual(code, 0, sortie)
        argvs = self.sys.argvs()
        self.assertIn(
            ["sudo", "tar", "-C", str(self.donnees), "-cf", "-", "."], argvs
        )
        self.assertTrue(any(a[:2] == ["sudo", "sed"] for a in argvs))
        self.assertTrue(any(a[0] == "pg_dump" for a in argvs))
        self.assertNotIn(MDP_BASE, self.membres()["trytond.conf"].decode())


class TestRefus(Sauver):
    def test_a_failed_dump_leaves_nothing(self):
        self.sys.echecs = {"pg_dump": (1, "pg_dump: error: invented")}
        code, sortie = self.sauver()
        self.assertEqual(code, 1)
        self.assertIn("invented", sortie)
        self.assertEqual(list(self.sauvegardes().iterdir()), [])

    def test_a_folder_git_could_commit_is_refused(self):
        with mock.patch.object(
            backup.common_archive, "committable", return_value=True
        ):
            code, _sortie = self.sauver()
        self.assertEqual(code, 1)
        self.assertEqual(self.sys.appels, [])
        self.assertFalse(self.sauvegardes().exists())

    def test_a_secrets_file_without_db_password_is_refused(self):
        # Sans mot de passe, pg_dump le demanderait sur /dev/tty dans une
        # session interactive : rien ne se lance.
        secrets = self.etat / "secrets.env"
        secrets.write_text("ADMIN_PASSWORD=AdminInvente4z\n")
        code, sortie = self.sauver()
        self.assertEqual(code, 1)
        self.assertIn("DB_PASSWORD", sortie)
        self.assertIn(str(secrets), sortie)
        self.assertEqual(self.sys.appels, [])
        self.assertEqual(list(self.sauvegardes().glob("*")), [])

    def test_a_missing_secrets_file_is_refused(self):
        (self.etat / "secrets.env").unlink()
        code, sortie = self.sauver()
        self.assertEqual(code, 1)
        self.assertIn("DB_PASSWORD", sortie)
        self.assertEqual(self.sys.appels, [])

    def test_an_unknown_instance_is_refused(self):
        code, _s = self.sortie_de(
            backup.main,
            ["create", "--instance", "autre"],
            root=str(self.racine),
            system=self.sys,
        )
        self.assertEqual(code, 2)

    def test_keep_must_be_at_least_one(self):
        with (
            self.assertRaises(SystemExit),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            backup.build_parser().parse_args(
                ["create", "--instance", "demo", "--keep", "0"]
            )


class TestRetention(Sauver):
    def test_keep_removes_the_oldest_ordinary_archives_only(self):
        dossier = self.sauvegardes()
        dossier.mkdir(parents=True)
        for nom in (
            "demo-20261220-080000.tar.gz",
            "demo-20261221-080000.tar.gz",
            "demo-pre-upgrade-20261219-080000.tar.gz",
            "demo-pre-restore-20261218-080000.tar.gz",
        ):
            (dossier / nom).write_bytes(b"x")
        code, sortie = self.sauver("--keep", "2")
        self.assertEqual(code, 0, sortie)
        restants = sorted(p.name for p in dossier.iterdir())
        self.assertEqual(
            restants,
            [
                "demo-20261221-080000.tar.gz",
                f"demo-{DATE}.tar.gz",
                "demo-pre-restore-20261218-080000.tar.gz",
                "demo-pre-upgrade-20261219-080000.tar.gz",
            ],
        )
        self.assertIn("demo-20261220-080000.tar.gz", sortie)

    def test_list_names_the_archives(self):
        self.sauver()
        code, sortie = self.sortie_de(
            backup.main, ["list"], root=str(self.racine), system=self.sys
        )
        self.assertEqual(code, 0)
        self.assertIn("== demo", sortie)
        self.assertIn(f"demo-{DATE}.tar.gz", sortie)


if __name__ == "__main__":
    unittest.main()
