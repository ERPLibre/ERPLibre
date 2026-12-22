#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Archive de sauvegarde d'une instance (script/erp_common/archive).

Un système simulé rend la sortie des commandes ; l'archive, elle, est
vraiment écrite et relue. Ce qui se garde :
- l'archive porte les membres du plan et manifest.json ; elle est 0600
  dans un dossier 0700, même un dossier qui existait plus ouvert ;
- un membre qui échoue ne laisse ni archive, ni morceau ;
- exposed signale le dossier de travail même quand git ignore l'archive ;
  sans l'outillage TODO, le doute refuse ;
- les archives se classent par date, quel que soit le préfixe, sous
  private/<erp>/backups/ ;
- à la lecture, un membre qui sortirait du dossier d'extraction est
  refusé avant toute écriture, avec ou sans le filtre « data » de tarfile.
Chaque test qui dépend du nom de l'ERP tourne pour deux noms.
"""

import io
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.erp_common import archive  # noqa: E402

# Deux noms : celui d'un ERP réel et un nom inventé, pour prouver que rien
# n'est écrit en dur.
ERPS = ("dolibarr", "acme")
STAMP = "20260927-081500"


class Systeme:
    """Commandes simulées : la sortie de argv[0] va dans le fichier demandé."""

    def __init__(self):
        self.appels = []  # (argv, env)
        self.sorties = {"dump": b"CREATE TABLE t (x int);\n"}
        self.echec = set()

    def run_to_file(self, argv, path, env=None):
        self.appels.append((list(argv), dict(env or {})))
        if argv[0] in self.echec:
            return 1, "dump: Got error: 1045"
        with open(path, "wb") as f:
            f.write(self.sorties.get(argv[0], b""))
        return 0, ""


def flux_tar(fichiers, types=None):
    """Octets d'un tar : {nom: texte}, et {nom: (type, cible)} pour les
    membres sans contenu (lien, tube)."""
    tampon = io.BytesIO()
    with tarfile.open(fileobj=tampon, mode="w") as tar:
        for nom, texte in fichiers.items():
            donnees = texte.encode()
            info = tarfile.TarInfo(nom)
            info.size = len(donnees)
            tar.addfile(info, io.BytesIO(donnees))
        for nom, (genre, cible) in (types or {}).items():
            info = tarfile.TarInfo(nom)
            info.type = genre
            info.linkname = cible
            tar.addfile(info)
    return tampon.getvalue()


class Banc(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        self.sys = Systeme()
        self.site = self.racine / "site.cfg"
        self.site.write_text("cle=inventee\n")

    def plan(self):
        return [
            ("db.sql", ["dump", "--base", "erp"], {"PW": "MotInvente7"}),
            ("site.cfg", str(self.site), None),
        ]

    def ecrire(self, dest, plan=None):
        with mock.patch("builtins.print"):
            return archive.write(
                str(dest),
                "erp",
                STAMP,
                plan or self.plan,
                {"instance": "erp", "date": STAMP},
                self.sys,
            )


class TestEcriture(Banc):
    def test_the_archive_holds_the_plan_members_and_the_manifest(self):
        dest = self.racine / "sauvegardes"
        chemin = self.ecrire(dest)
        self.assertEqual(chemin, str(dest / f"erp-{STAMP}.tar.gz"))
        with tarfile.open(chemin) as tar:
            noms = set(tar.getnames())
            manifeste = json.load(tar.extractfile("manifest.json"))
            site = tar.extractfile("site.cfg").read().decode()
            base = tar.extractfile("db.sql").read()
        self.assertEqual(noms, {"manifest.json", "db.sql", "site.cfg"})
        self.assertEqual(manifeste, {"instance": "erp", "date": STAMP})
        self.assertEqual(site, "cle=inventee\n")
        self.assertIn(b"CREATE TABLE", base)
        self.assertEqual(self.sys.appels[0][1], {"PW": "MotInvente7"})

    def test_a_loose_backup_directory_is_closed(self):
        dest = self.racine / "sauvegardes"
        dest.mkdir()
        dest.chmod(0o755)
        self.ecrire(dest)
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o700)

    def test_the_archive_is_private(self):
        dest = self.racine / "sauvegardes"
        chemin = Path(self.ecrire(dest))
        self.assertEqual(stat.S_IMODE(chemin.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o700)

    def test_a_failed_dump_leaves_nothing(self):
        self.sys.echec.add("dump")
        dest = self.racine / "sauvegardes"
        self.assertIsNone(self.ecrire(dest))
        self.assertEqual(list(dest.iterdir()) if dest.exists() else [], [])

    def test_a_missing_file_to_copy_leaves_nothing(self):
        self.site.unlink()
        dest = self.racine / "sauvegardes"
        self.assertIsNone(self.ecrire(dest))
        self.assertEqual(list(dest.iterdir()), [])

    def test_the_plan_is_asked_once_the_folder_exists(self):
        dest = self.racine / "sauvegardes"
        vu = []

        def plan():
            vu.append(dest.is_dir())
            return self.plan()

        self.ecrire(dest, plan)
        self.assertEqual(vu, [True])


class TestControle(Banc):
    """`check` reçoit le dossier de travail une fois les membres écrits ;
    une ArchiveError qu'il lève ne laisse rien derrière elle."""

    def ecrire_avec(self, dest, check):
        affiche = []
        with mock.patch("builtins.print", side_effect=affiche.append):
            chemin = archive.write(
                str(dest),
                "erp",
                STAMP,
                self.plan,
                {"instance": "erp"},
                self.sys,
                check=check,
            )
        return chemin, affiche

    def test_a_refusing_check_leaves_nothing_and_says_why(self):
        vu = []

        def refuse(work):
            vu.append(sorted(os.listdir(work)))
            raise archive.ArchiveError("refus inventé")

        dest = self.racine / "sauvegardes"
        chemin, affiche = self.ecrire_avec(dest, refuse)
        self.assertIsNone(chemin)
        self.assertEqual(vu, [["db.sql", "site.cfg"]])
        self.assertIn("refus inventé", [str(a) for a in affiche])
        self.assertEqual(list(dest.iterdir()), [])

    def test_an_accepting_check_writes_the_archive(self):
        dest = self.racine / "sauvegardes"
        chemin, _affiche = self.ecrire_avec(dest, lambda work: None)
        self.assertEqual(chemin, str(dest / f"erp-{STAMP}.tar.gz"))
        self.assertEqual(
            [p.name for p in dest.iterdir()], [f"erp-{STAMP}.tar.gz"]
        )


class TestGit(Banc):
    """Une archive porte la base et ses secrets : jamais là où git la
    commiterait."""

    def depot(self, ignore=""):
        depot = self.racine / "depot"
        depot.mkdir()
        subprocess.run(["git", "init", "-q", str(depot)], check=True)
        (depot / ".gitignore").write_text(ignore)
        return depot

    def test_ignoring_the_archive_alone_leaves_the_work_folder_exposed(self):
        dest = self.depot("*.tar.gz\n*.part\n")
        for membre in ("conf.php", "site.cfg"):
            with self.subTest(membre=membre):
                refuses = archive.exposed(str(dest), "erp", STAMP, membre)
                self.assertEqual([Path(p).name for p in refuses], [membre])

    def test_a_folder_git_ignores_exposes_nothing(self):
        dest = self.depot("/sauvegardes/\n") / "sauvegardes"
        self.assertEqual(
            archive.exposed(str(dest), "erp", STAMP, "site.cfg"), []
        )

    def test_without_the_todo_tooling_the_doubt_refuses(self):
        with mock.patch.dict(sys.modules, {"script.todo.seal_menu": None}):
            self.assertTrue(archive.committable(str(self.racine / "x")))


class TestOrdre(Banc):
    def test_the_backups_folder_follows_the_erp_name(self):
        for erp in ERPS:
            with self.subTest(erp=erp):
                self.assertEqual(
                    archive.backups_dir(erp),
                    os.path.join("private", erp, "backups"),
                )

    def test_newest_first_by_date_whatever_the_prefix(self):
        for erp in ERPS:
            with self.subTest(erp=erp):
                dossier = self.racine / "private" / erp / "backups" / "erp"
                dossier.mkdir(parents=True)
                for nom in (
                    "erp-pre-upgrade-20260927-092405.tar.gz",
                    "erp-pre-restore-20260927-092326.tar.gz",
                    "erp-20260927-093025.tar.gz",
                    "erp-20260927-092308.tar.gz",
                    "notes.txt",
                ):
                    (dossier / nom).write_bytes(b"x")
                noms = [
                    Path(p).name
                    for p in archive.archives(erp, str(self.racine), "erp")
                ]
                self.assertEqual(
                    noms,
                    [
                        "erp-20260927-093025.tar.gz",
                        "erp-pre-upgrade-20260927-092405.tar.gz",
                        "erp-pre-restore-20260927-092326.tar.gz",
                        "erp-20260927-092308.tar.gz",
                    ],
                )

    def test_saved_instances_are_those_with_a_backup_folder(self):
        for erp in ERPS:
            with self.subTest(erp=erp):
                racine = str(self.racine / erp)
                self.assertEqual(archive.saved_instances(erp, racine), [])
                self.assertEqual(archive.archives(erp, racine, "erp"), [])
                for nom in ("zeta", "alpha"):
                    os.makedirs(
                        os.path.join(racine, archive.backups_dir(erp), nom)
                    )
                self.assertEqual(
                    archive.saved_instances(erp, racine), ["alpha", "zeta"]
                )


class TestLecture(Banc):
    MEMBRES = {"manifest.json", "db.sql", "files.tar"}

    def archive(self, extra=None):
        membres = {
            "manifest.json": json.dumps({"instance": "erp"}).encode(),
            "db.sql": b"CREATE TABLE t (x int);\n",
            "files.tar": flux_tar({"./a/b.txt": "b"}),
        }
        membres.update(extra or {})
        chemin = self.racine / "archive.tar.gz"
        with tarfile.open(chemin, "w:gz") as tar:
            for nom, donnees in membres.items():
                info = tarfile.TarInfo(nom)
                info.size = len(donnees)
                tar.addfile(info, io.BytesIO(donnees))
        return chemin

    def lire(self, chemin):
        work = self.racine / "work"
        work.mkdir(exist_ok=True)
        return archive.read_archive(
            str(chemin),
            str(work),
            self.MEMBRES,
            ("files.tar",),
            "Not a backup of this ERP: %s",
        )

    def test_a_backup_is_extracted_and_its_manifest_returned(self):
        manifeste = self.lire(self.archive())
        self.assertEqual(manifeste, {"instance": "erp"})
        self.assertTrue((self.racine / "work" / "db.sql").exists())

    def test_an_archive_with_other_members_is_refused(self):
        chemin = self.archive(extra={"README.md": b"hi"})
        with self.assertRaises(archive.ArchiveError) as ctx:
            self.lire(chemin)
        self.assertIn(str(chemin), str(ctx.exception))
        self.assertFalse((self.racine / "work" / "db.sql").exists())

    def test_a_nested_tar_that_escapes_its_folder_is_refused(self):
        piege = flux_tar({"../../evade.txt": "x"})
        with self.assertRaises(archive.ArchiveError):
            self.lire(self.archive(extra={"files.tar": piege}))
        self.assertFalse((self.racine / "evade.txt").exists())

    def test_a_link_out_of_the_folder_is_refused(self):
        lien = flux_tar({}, {"./sortie": (tarfile.SYMTYPE, "../../../etc")})
        with self.assertRaises(archive.ArchiveError):
            self.lire(self.archive(extra={"files.tar": lien}))

    def test_a_device_or_fifo_is_refused(self):
        tube = flux_tar({}, {"./tube": (tarfile.FIFOTYPE, "")})
        with self.assertRaises(archive.ArchiveError):
            self.lire(self.archive(extra={"files.tar": tube}))

    def test_a_member_that_is_a_link_is_refused(self):
        chemin = self.racine / "lien.tar.gz"
        with tarfile.open(chemin, "w:gz") as tar:
            for nom in ("manifest.json", "files.tar"):
                donnees = b"{}" if nom == "manifest.json" else flux_tar({})
                info = tarfile.TarInfo(nom)
                info.size = len(donnees)
                tar.addfile(info, io.BytesIO(donnees))
            info = tarfile.TarInfo("db.sql")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/hostname"
            tar.addfile(info)
        with self.assertRaises(archive.ArchiveError):
            self.lire(chemin)
        self.assertFalse((self.racine / "work" / "db.sql").exists())


class TestMembre(unittest.TestCase):
    """check_member, la vérification faite à la main sans filtre « data »."""

    def membre(self, nom, genre=tarfile.REGTYPE, cible=""):
        info = tarfile.TarInfo(nom)
        info.type = genre
        info.linkname = cible
        return info

    def test_members_inside_the_folder_pass(self):
        for info in (
            self.membre("./a/b.txt"),
            self.membre("a", tarfile.DIRTYPE),
            self.membre("a/lien", tarfile.SYMTYPE, "../b.txt"),
            self.membre("a/dur", tarfile.LNKTYPE, "a/b.txt"),
        ):
            with self.subTest(nom=info.name):
                archive.check_member(info)

    def test_members_leaving_the_folder_are_refused(self):
        for info in (
            self.membre("/etc/passwd"),
            self.membre("a/../../b"),
            self.membre("a/lien", tarfile.SYMTYPE, "/etc"),
            self.membre("a/lien", tarfile.SYMTYPE, "../../etc"),
            self.membre("dur", tarfile.LNKTYPE, "../x"),
            self.membre("tube", tarfile.FIFOTYPE),
            self.membre("disque", tarfile.BLKTYPE),
        ):
            with self.subTest(nom=info.name, type=info.type):
                with self.assertRaises(tarfile.TarError):
                    archive.check_member(info)


class SansFiltre:
    """Python avant 3.11.4 n'a pas le filtre « data » de tarfile : la même
    vérification se fait à la main, par check_member."""

    def setUp(self):
        super().setUp()
        origine = tarfile.TarFile.extractall

        def extractall_sans_filtre(tar, path=".", members=None, **kw):
            if "filter" in kw:
                raise TypeError(
                    "extractall() got an unexpected keyword 'filter'"
                )
            # Sans filtre, rien n'est retenu ; 3.14 filtre d'office.
            return origine(tar, path, members, filter="fully_trusted")

        patches = [
            mock.patch.object(
                tarfile.TarFile, "extractall", extractall_sans_filtre
            ),
        ]
        if hasattr(tarfile, "data_filter"):
            patches.append(mock.patch.object(tarfile, "data_filter", None))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_the_filter_is_seen_as_absent(self):
        self.assertFalse(archive.has_filter())


class TestLectureSansFiltre(SansFiltre, TestLecture):
    pass


class TestEmpreintes(Banc):
    """digest=True : le manifeste porte l'empreinte de chaque membre, que
    verify_digests relit ; sans digest, il reste celui qu'on a donné."""

    def ecrire_avec(self, dest):
        with mock.patch("builtins.print"):
            return archive.write(
                str(dest),
                "erp",
                STAMP,
                self.plan,
                {"instance": "erp"},
                self.sys,
                digest=True,
            )

    def extraire(self, chemin):
        work = self.racine / "work"
        work.mkdir()
        with tarfile.open(chemin) as tar:
            archive.extract(tar, str(work))
        manifeste = json.loads((work / "manifest.json").read_text())
        return work, manifeste

    def test_each_member_has_its_sha256(self):
        work, manifeste = self.extraire(self.ecrire_avec(self.racine / "d"))
        self.assertEqual(set(manifeste["sha256"]), {"db.sql", "site.cfg"})
        self.assertEqual(
            manifeste["sha256"]["site.cfg"],
            archive.sha256_file(str(self.site)),
        )
        archive.verify_digests(str(work), manifeste)

    def test_a_changed_member_is_refused(self):
        work, manifeste = self.extraire(self.ecrire_avec(self.racine / "d"))
        (work / "db.sql").write_bytes(b"autre")
        with self.assertRaises(archive.ArchiveError) as ctx:
            archive.verify_digests(str(work), manifeste)
        self.assertIn("db.sql", str(ctx.exception))

    def test_no_checksum_or_a_strange_name_is_refused(self):
        work, manifeste = self.extraire(self.ecrire_avec(self.racine / "d"))
        with self.assertRaises(archive.ArchiveError):
            archive.verify_digests(str(work), {"instance": "erp"})
        with self.assertRaises(archive.ArchiveError):
            archive.verify_digests(
                str(work), {"sha256": {"../db.sql": "0" * 64}}
            )

    def test_complete_refuses_a_member_without_checksum(self):
        work, manifeste = self.extraire(self.ecrire_avec(self.racine / "d"))
        partiel = dict(
            manifeste, sha256={"site.cfg": manifeste["sha256"]["site.cfg"]}
        )
        # Sans complete, un manifeste qui omet db.sql le laisse passer.
        archive.verify_digests(str(work), partiel)
        with self.assertRaises(archive.ArchiveError) as ctx:
            archive.verify_digests(str(work), partiel, complete=True)
        self.assertIn("db.sql", str(ctx.exception))
        archive.verify_digests(str(work), manifeste, complete=True)

    def test_without_digest_the_manifest_is_unchanged(self):
        _work, manifeste = self.extraire(self.ecrire(self.racine / "d"))
        self.assertNotIn("sha256", manifeste)


class TestMembresOptionnels(TestLecture):
    def lire_optionnel(self, chemin):
        work = self.racine / "work"
        work.mkdir(exist_ok=True)
        return archive.read_archive(
            str(chemin),
            str(work),
            self.MEMBRES,
            ("files.tar",),
            "Not a backup of this ERP: %s",
            optional=("extra.env",),
        )

    def test_an_optional_member_is_accepted(self):
        chemin = self.archive(extra={"extra.env": b"X=1"})
        self.lire_optionnel(chemin)
        self.assertTrue((self.racine / "work" / "extra.env").exists())

    def test_an_unknown_member_is_still_refused(self):
        chemin = self.archive(extra={"autre.env": b"X=1"})
        with self.assertRaises(archive.ArchiveError):
            self.lire_optionnel(chemin)

    def test_a_missing_required_member_is_refused(self):
        chemin = self.archive()
        with tarfile.open(chemin) as tar:
            membres = {
                m.name: tar.extractfile(m).read()
                for m in tar.getmembers()
                if m.name != "db.sql"
            }
        with tarfile.open(chemin, "w:gz") as tar:
            for nom, donnees in membres.items():
                info = tarfile.TarInfo(nom)
                info.size = len(donnees)
                tar.addfile(info, io.BytesIO(donnees))
        with self.assertRaises(archive.ArchiveError):
            self.lire_optionnel(chemin)


class TestRetention(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name)
        for nom in (
            "erp-20261201-080000.tar.gz",
            "erp-20261202-080000.tar.gz",
            "erp-20261203-080000.tar.gz",
            "erp-pre-upgrade-20261130-080000.tar.gz",
            "erp_b-20261101-080000.tar.gz",
        ):
            (self.dest / nom).write_bytes(b"x")

    def test_only_the_oldest_ordinary_archives_go(self):
        partis = archive.prune(str(self.dest), "erp", 2)
        self.assertEqual(
            [os.path.basename(p) for p in partis],
            ["erp-20261201-080000.tar.gz"],
        )
        self.assertEqual(
            sorted(p.name for p in self.dest.iterdir()),
            [
                "erp-20261202-080000.tar.gz",
                "erp-20261203-080000.tar.gz",
                "erp-pre-upgrade-20261130-080000.tar.gz",
                "erp_b-20261101-080000.tar.gz",
            ],
        )

    def test_keep_below_one_is_refused(self):
        with self.assertRaises(ValueError):
            archive.prune(str(self.dest), "erp", 0)

    def test_a_missing_folder_removes_nothing(self):
        self.assertEqual(
            archive.prune(str(self.dest / "absent"), "erp", 1), []
        )


if __name__ == "__main__":
    unittest.main()
