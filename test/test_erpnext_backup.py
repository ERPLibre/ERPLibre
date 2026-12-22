#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Sauvegarder une instance ERPNext : base, fichiers du site, site_config.

Un système simulé joue bench backup, qui écrit ses fichiers aux chemins
qu'on lui nomme ; le programme qui ôte les secrets tourne pour de vrai ;
l'archive est vraiment écrite et relue. Ce qui se garde :
- bench backup reçoit --with-files, --ignore-backup-conf et un chemin pour
  chacun de ses quatre fichiers, tous dans un dossier de travail qui part
  ensuite, réussite ou échec ;
- l'archive porte le vidage, les deux archives de fichiers, site_config
  et un manifeste avec la série, les étiquettes, les applications, le
  commit de chaque clone et l'empreinte sha256 de chaque membre ;
- sans --with-secrets, site_config.json perd toute clé secrète, à toute
  profondeur, et secrets.env n'y est pas ; avec, les deux y sont tels
  quels ;
- en production, bench tourne sous le compte de l'instance, son dossier
  de travail dans le dossier personnel de ce compte, et chaque fichier se
  lit sous sudo ;
- un bench backup qui échoue sort en 1 et ne laisse rien ; un dossier que
  git pourrait commiter est refusé avant toute écriture ;
- --keep ne garde que les N archives ordinaires les plus récentes ;
- une archive de fichiers se juge là où frappe l'extrait, deux
  composants ôtés dans le dossier du site : seul ce qui tombe sous son
  dossier (public/files, private/files) passe, sans lien ni fichier
  spécial ; une archive de fichiers chiffrée (pas un tar) n'écrit aucune
  sauvegarde.
"""

import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from erpnext_ops_bench import (  # noqa: E402
    CLE,
    MDP_ADMIN,
    MDP_SITE,
    Banc,
    bench_avec,
)

from script.erp_common import archive as common_archive  # noqa: E402
from script.erpnext import backup  # noqa: E402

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

    def appel_backup(self):
        return self.sys.appel(bench_avec("backup"))


class EnDeveloppement(Sauver):
    def test_archive_et_manifeste(self):
        code, sortie = self.sauver()
        self.assertEqual(code, 0, sortie)
        membres = self.membres()
        self.assertEqual(
            set(membres),
            {
                "manifest.json",
                "database.sql.gz",
                "public-files.tar",
                "private-files.tar",
                "site_config.json",
            },
        )
        manifeste = json.loads(membres["manifest.json"])
        self.assertEqual(manifeste["erp"], "erpnext")
        self.assertEqual(manifeste["series"], "16")
        self.assertEqual(manifeste["version"], self.pin["erpnext"]["tag"])
        self.assertEqual(
            manifeste["frappe_version"], self.pin["frappe"]["tag"]
        )
        self.assertEqual(manifeste["apps"], ["frappe", "erpnext"])
        self.assertEqual(
            manifeste["commits"]["frappe"], self.pin["frappe"]["commit"]
        )
        self.assertFalse(manifeste["secrets"])
        for nom, contenu in membres.items():
            if nom != "manifest.json":
                self.assertEqual(
                    manifeste["sha256"][nom],
                    hashlib.sha256(contenu).hexdigest(),
                )
        self.assertEqual(self.archive().stat().st_mode & 0o777, 0o600)

    def test_options_de_bench_backup(self):
        self.sauver()
        argv = self.appel_backup()["argv"]
        self.assertIn("--with-files", argv)
        self.assertIn("--ignore-backup-conf", argv)
        self.assertEqual(argv[argv.index("--site") + 1], "demo.localhost")
        for option in (
            "--backup-path-db",
            "--backup-path-files",
            "--backup-path-private-files",
            "--backup-path-conf",
        ):
            chemin = argv[argv.index(option) + 1]
            self.assertTrue(chemin.startswith(str(self.sauvegardes())))
        self.assertEqual(argv[:2], ["env", "-C"])
        self.assertEqual(argv[2], str(self.bench))

    def test_sans_secrets(self):
        self.sauver()
        conf = self.membres()["site_config.json"].decode()
        self.assertNotIn(MDP_SITE, conf)
        self.assertNotIn(CLE, conf)
        self.assertNotIn("SecretInvente2b", conf)
        self.assertEqual(json.loads(conf)["db_name"], "erpnext_demo")
        for contenu in self.membres().values():
            self.assertNotIn(MDP_ADMIN.encode(), contenu)

    def test_avec_secrets(self):
        code, sortie = self.sauver("--with-secrets")
        self.assertEqual(code, 0, sortie)
        membres = self.membres()
        self.assertIn(CLE, membres["site_config.json"].decode())
        self.assertIn(MDP_ADMIN, membres["secrets.env"].decode())
        self.assertTrue(json.loads(membres["manifest.json"])["secrets"])

    def test_dossier_de_travail_retire(self):
        self.sauver()
        restes = [p.name for p in self.sauvegardes().iterdir()]
        self.assertEqual(restes, [f"demo-{DATE}.tar.gz"])

    def test_echec_de_bench(self):
        self.sys.echecs["backup"] = (1, "erreur inventée")
        code, sortie = self.sauver()
        self.assertEqual(code, 1)
        self.assertIn("erreur inventée", sortie)
        self.assertEqual(list(self.sauvegardes().iterdir()), [])

    def test_dossier_commitable_refuse(self):
        depot = self.tmp / "suivi"
        depot.mkdir()
        subprocess.run(["git", "init", "-q", str(depot)], check=True)
        code, _sortie = self.sauver("--dest", str(depot))
        self.assertEqual(code, 1)
        self.assertIsNone(self.appel_backup())
        self.assertEqual([p.name for p in depot.iterdir()], [".git"])

    def test_retention(self):
        for date in ("20261220-010101", "20261221-010101", DATE):
            self.sauver(date=date)
        code, sortie = self.sauver("--keep", "2", date="20261223-010101")
        self.assertEqual(code, 0, sortie)
        restes = sorted(p.name for p in self.sauvegardes().iterdir())
        self.assertEqual(
            restes, [f"demo-{DATE}.tar.gz", "demo-20261223-010101.tar.gz"]
        )

    def test_liste(self):
        self.sauver()
        code, sortie = self.sortie_de(
            backup.main, ["list"], root=str(self.racine), system=self.sys
        )
        self.assertEqual(code, 0)
        self.assertIn(f"demo-{DATE}.tar.gz", sortie)

    def test_instance_inconnue(self):
        code, sortie = self.sortie_de(
            backup.main,
            ["create", "--instance", "absente"],
            root=str(self.racine),
            system=self.sys,
        )
        self.assertEqual(code, 2)


class ArchiveDeFichiers(unittest.TestCase):
    """check_files_tar, sur des tar écrits dans un dossier temporaire."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dossier = Path(tmp.name)

    def tar(self, *membres):
        """Un tar de `membres` : (nom, type, cible) ; rend son chemin."""
        chemin = self.dossier / "public-files.tar"
        with tarfile.open(chemin, "w") as tar:
            for nom, genre, cible in membres:
                info = tarfile.TarInfo(nom)
                info.type = genre
                info.linkname = cible
                tar.addfile(
                    info, io.BytesIO(b"") if genre == tarfile.REGTYPE else None
                )
        return str(chemin)

    def refuse(self, *membres):
        with self.assertRaises(common_archive.ArchiveError):
            backup.check_files_tar(self.tar(*membres), "public/files")

    def test_atterrissage(self):
        self.assertEqual(
            backup.landing("./s/public/files/a"), "public/files/a"
        )
        self.assertEqual(backup.landing("s/public/files/a"), "files/a")
        self.assertEqual(backup.landing("./s"), "")
        for nom in ("/s/public/files/a", "./s//public/a", "./s/./public/a"):
            self.assertIsNone(backup.landing(nom), nom)
        self.assertIsNone(backup.landing("./s/public/../site_config.json"))

    def test_archive_de_bench_admise(self):
        d, f = tarfile.DIRTYPE, tarfile.REGTYPE
        chemin = self.tar(
            ("./s/public/files", d, ""),
            ("./s/public/files/sous", d, ""),
            ("./s/public/files/sous/a.pdf", f, ""),
            ("./s/public", d, ""),
            ("./s", d, ""),
        )
        backup.check_files_tar(chemin, "public/files")

    def test_configuration_du_site_ecrasee(self):
        self.refuse(("./s/site_config.json", tarfile.REGTYPE, ""))

    def test_autre_dossier_du_site(self):
        self.refuse(("./s/private/files/a", tarfile.REGTYPE, ""))
        self.refuse(("./s/private", tarfile.DIRTYPE, ""))
        self.refuse(("s/public/files/a", tarfile.REGTYPE, ""))

    def test_liens_refuses(self):
        self.refuse(("./s/public/files/haut", tarfile.SYMTYPE, "../../.."))
        self.refuse(("./s/public/files/b", tarfile.SYMTYPE, "a"))
        self.refuse(
            ("./s/public/files/a", tarfile.REGTYPE, ""),
            ("./s/public/files/c", tarfile.LNKTYPE, "./s/public/files/a"),
        )

    def test_chemin_ambigu(self):
        self.refuse(("./s/./public/files/a", tarfile.REGTYPE, ""))

    def test_archive_chiffree(self):
        chemin = self.dossier / "public-files.tar"
        chemin.write_bytes(b"\x8c\x0d\x04\x09\x03\x02" + b"\x00" * 600)
        with self.assertRaises(common_archive.ArchiveError) as e:
            backup.check_files_tar(str(chemin), "public/files")
        self.assertIn("public-files.tar", str(e.exception))


class Chiffree(Sauver):
    def test_aucune_archive_ecrite(self):
        vrai_run = self.sys.run

        def run(argv, env=None, stdin_path=None):
            code, sortie = vrai_run(argv, env, stdin_path)
            if "--backup-path-files" in argv:
                chemin = argv[argv.index("--backup-path-files") + 1]
                with open(chemin, "wb") as f:
                    f.write(b"\x8c\x0d\x04\x09\x03\x02" + b"\x00" * 600)
            return code, sortie

        self.sys.run = run
        code, sortie = self.sauver()
        self.assertEqual(code, 1)
        self.assertIn("public-files.tar", sortie)
        self.assertEqual(list(self.sauvegardes().iterdir()), [])


class EnProduction(Sauver):
    prod = True
    apps = ("hrms",)

    def test_bench_sous_le_compte(self):
        code, sortie = self.sauver()
        self.assertEqual(code, 0, sortie)
        argv = self.appel_backup()["argv"]
        self.assertEqual(argv[:3], ["sudo", "-u", "erpnext_demo"])
        chemin = argv[argv.index("--backup-path-db") + 1]
        self.assertTrue(chemin.startswith(str(self.maison)))
        creation = self.sys.appel(lambda a: a[:3] == ["sudo", "install", "-d"])
        self.assertIn("erpnext_demo", creation["argv"])
        self.assertIn("700", creation["argv"])

    def test_fichiers_lus_sous_sudo(self):
        self.sauver()
        lectures = [a for a in self.sys.argvs() if a[:2] == ["sudo", "cat"]]
        self.assertEqual(len(lectures), 3)
        expurge = self.sys.appel(lambda a: "-I" in a and a[0] == "sudo")
        self.assertIsNotNone(expurge)

    def test_applications_et_dossier_retire(self):
        self.sauver()
        manifeste = json.loads(self.membres()["manifest.json"])
        self.assertEqual(manifeste["apps"], ["frappe", "erpnext", "hrms"])
        self.assertEqual(
            manifeste["commits"]["hrms"], self.pin["apps"]["hrms"]["commit"]
        )
        retrait = self.sys.appel(lambda a: a[:3] == ["sudo", "rm", "-rf"])
        self.assertIn(".erplibre-backup-", retrait["argv"][-1])
        self.assertEqual(
            [p for p in os.listdir(self.maison) if p.startswith(".erp")], []
        )


if __name__ == "__main__":
    unittest.main()
