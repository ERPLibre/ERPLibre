#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""TODO › Exécution › Mobile › Envoyer musique et vidéos dans un album (adb).

Aucun adb ne part : subprocess.run est doublé, et le double lit chaque
commande `adb shell` comme le ferait le téléphone, en une seule chaîne
découpée par shlex. Les chemins, numéros de série et noms sont inventés.

Ce que ces tests gardent :

- le type d'un fichier se lit à ses octets, la même table que MediaSniff
  de l'application, refus compris (HTML, SVG, PNG, Ogg Theora, en-têtes
  courts, texte UTF-16LE, texte qui commence par « ID3 », version et
  fréquence réservées de MPEG) ; les extensions sont celles de MediaKinds ;
- un dossier donne ses fichiers du premier niveau, chacun vérifié, sans
  descendre dans ses sous-dossiers ;
- les noms suivent ImportNames : nettoyage, nom d'album refusé plutôt que
  changé, limites en octets UTF-8, suffixe « (2) » sans casse ;
- chaque ligne de `adb shell` cite chacun de ses arguments, `adb push`
  passe ses chemins en argv ;
- `ls -1ap` et `df -k` se lisent en noms et en octets ;
- l'entrée : un nouvel album créé avant l'envoi, un nom déjà pris gardé
  avec un suffixe, un nouvel album qui rejoint son jumeau sans casse,
  l'espace manquant qui refuse tout, Ctrl+C qui retire la copie partielle,
  un refus de confirmation, sans adb ou sans appareil prêt ;
- PhoneBackend ne lit rien hors de /sdcard et des cartes, ramène
  /storage/emulated/0 à /sdcard, lit chaque dossier une fois, et un nom
  bizarre arrive au téléphone en un seul argument ;
- les navigateurs, doublés, remplacent les questions sans rien changer au
  reste : un nouvel album ne se crée qu'après la confirmation, `t`, urwid
  absent ou hors terminal ramènent les questions.
"""

import contextlib
import io
import os
import re
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.argv = ["todo.py"]

from script.todo import (  # noqa: E402
    mobile_adb,
    mobile_menu,
    todo_i18n,
)
from script.todo import mobile_media_push as mmp  # noqa: E402
from script.todo import todo_file_browser as tfb  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

ADB = "/opt/invented/platform-tools/adb"
SERIAL = "MOBTEST0001"
DEVICES = f"""List of devices attached
{SERIAL}             device usb:1-1 product:testprod model:TESTPHONE_A device:testdev transport_id:1

"""
# Le source de MediaKinds dans l'application clonée par Google Repo : le
# paquet Java ca.erplibre.home.media, segment par segment.
MEDIA_KINDS = RACINE.joinpath(
    "mobile", "erplibre_home_mobile", "android", "app", "src", "main", "java"
).joinpath("ca", "erplibre", "home", "media", "MediaKinds.java")


def octets(*valeurs):
    return bytes(valeurs)


def rempli(tete):
    """`tete` complétée d'octets 0x55 jusqu'à HEAD_BYTES."""
    return tete + b"\x55" * max(0, mmp.HEAD_BYTES - len(tete))


def id3(*reste):
    return b"ID3" + bytes(reste)


def ogg(paquet):
    """Une page Ogg à une seule entrée de segment, puis le premier paquet."""
    page = bytearray(28)
    page[0:4] = b"OggS"
    page[5] = 0x02
    page[26] = 1
    page[27] = len(paquet)
    return bytes(page) + paquet


def ftyp(marque):
    return (
        octets(0, 0, 0, 0x20) + b"ftyp" + marque.encode("latin-1") + octets(0, 0, 2, 0)
    )


def ebml(doctype):
    valeur = doctype.encode("latin-1")
    return (
        octets(0x1A, 0x45, 0xDF, 0xA3, 0x9F)
        + octets(0x42, 0x86, 0x81, 0x01)
        + octets(0x42, 0xF7, 0x81, 0x01)
        + octets(0x42, 0x82, 0x80 | len(valeur))
        + valeur
        + octets(0x42, 0x87, 0x81, 0x04)
    )


def ts():
    tete = bytearray(mmp.HEAD_BYTES)
    tete[0] = tete[188] = tete[376] = 0x47
    return bytes(tete)


def wav():
    return rempli(b"RIFF" + octets(0x24, 0, 0, 0) + b"WAVEfmt ")


# (libellé, tête, longueur de la signature, famille, extension)
CAS = (
    [
        ("ID3v2.4", rempli(id3(4, 0, 0, 0, 0, 0x02, 0x01)), 10, "audio", "mp3"),
        ("ID3v2.3", rempli(id3(3, 0, 0x40, 0, 0, 0x10, 0x7F)), 10, "audio", "mp3"),
        ("ID3v2.2", rempli(id3(2, 0, 0, 0x7F, 0x7F, 0x7F, 0x7F)), 10, "audio", "mp3"),
        ("fLaC", rempli(b"fLaC" + octets(0, 0, 0, 0x22)), 4, "audio", "flac"),
        ("RIFF/WAVE", wav(), 12, "audio", "wav"),
        ("AMR", rempli(b"#!AMR\n"), 6, "audio", "amr"),
        ("Ogg Opus", rempli(ogg(b"OpusHead")), 36, "audio", "opus"),
        ("Ogg Vorbis", rempli(ogg(b"\x01vorbis\x00")), 36, "audio", "ogg"),
        ("Ogg FLAC", rempli(ogg(b"\x7fFLAC\x01\x00\x00")), 36, "audio", "oga"),
        ("ftyp M4A", rempli(ftyp("M4A ")), 12, "audio", "m4a"),
        ("ftyp M4B", rempli(ftyp("M4B ")), 12, "audio", "m4b"),
        ("ftyp M4V", rempli(ftyp("M4V ")), 12, "video", "m4v"),
        ("ftyp M4VH", rempli(ftyp("M4VH")), 12, "video", "m4v"),
        ("ftyp M4VP", rempli(ftyp("M4VP")), 12, "video", "m4v"),
        ("ftyp qt", rempli(ftyp("qt  ")), 12, "video", "mov"),
        ("ftyp 3gp5", rempli(ftyp("3gp5")), 12, "either", "3gp"),
        ("ftyp 3g2a", rempli(ftyp("3g2a")), 12, "either", "3gp"),
    ]
    + [
        (f"ftyp {m}", rempli(ftyp(m)), 12, "either", "mp4")
        for m in (
            "isom",
            "iso2",
            "iso4",
            "iso5",
            "iso6",
            "mp41",
            "mp42",
            "avc1",
            "dash",
            "MSNV",
            "f4v ",
        )
    ]
    + [
        ("EBML webm", rempli(ebml("webm")), 16 + 4, "either", "webm"),
        ("EBML matroska", rempli(ebml("matroska")), 16 + 8, "either", "mkv"),
        ("MPEG-TS", ts(), 377, "video", "ts"),
        ("ADTS", rempli(octets(0xFF, 0xF1, 0x50, 0x80)), 2, "audio", "aac"),
        ("MPEG audio", rempli(octets(0xFF, 0xFB, 0x90, 0x64)), 3, "audio", "mp3"),
        ("MPEG-2 audio", rempli(octets(0xFF, 0xF3, 0x64, 0xC4)), 3, "audio", "mp3"),
        ("MPEG-1 Layer I", rempli(octets(0xFF, 0xFF, 0x90, 0x00)), 3, "audio", "mp3"),
    ]
)


def utf16le_bom(texte):
    return b"\xff\xfe" + texte.encode("utf-16-le")


REFUS = [
    b"<!DOCTYPE html><html><head><title>x</title></head></html>",
    b'<svg xmlns="http://www.w3.org/2000/svg"><script>x()</script></svg>',
    b'<?xml version="1.0"?><svg/>',
    b"#!/bin/sh\necho hello\n",
    "%PDF-1.7\n%âãÏÓ\n".encode("latin-1"),
    octets(0x50, 0x4B, 0x03, 0x04, 0x14, 0, 0, 0),
    octets(0xFF, 0xD8, 0xFF, 0xE0, 0x00, 0x10, 0x4A, 0x46, 0x49, 0x46),
    octets(0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0, 0, 0, 0x0D),
    b"GIF89a\x01\x00\x01\x00",
    ftyp("heic"),
    ftyp("avif"),
    b"RIFF" + octets(0x24, 0, 0, 0) + b"AVI LIST",
    ebml("other"),
    "Une note en texte, accentuée, sur deux lignes.\nFin.\n".encode("utf-8"),
    utf16le_bom("<html><script>alert(1)</script></html>"),
    utf16le_bom("hello text"),
    utf16le_bom("1\r\n00:00:01,000 --> 00:00:02,000\r\n"),
    b"\xfe\xff" + "<html>".encode("utf-16-be"),
    b"ID3 tags explained: a note on how a player reads them.\n",
    rempli(ogg(b"\x80theora\x03\x02")),
    rempli(id3(5, 0, 0, 0, 0, 0, 0)),
    rempli(id3(3, 0xFF, 0, 0, 0, 0, 0)),
    rempli(id3(4, 0, 0, 0, 0x80, 0, 0)),
    rempli(octets(0xFF, 0xFB, 0xF0, 0x64)),
    rempli(octets(0xFF, 0xE1, 0x90, 0x64)),
    rempli(octets(0xFF, 0xEB, 0x90, 0x64)),
    rempli(octets(0xFF, 0xFB, 0x9C, 0x64)),
    rempli(octets(0xFF, 0xFE, 0x90, 0x00)),
]


class LeTypeParLesOctets(unittest.TestCase):
    def test_sniff_table(self):
        for libelle, tete, longueur, famille, ext in CAS:
            with self.subTest(cas=libelle):
                self.assertEqual((famille, ext), mmp.sniff(tete))
                self.assertEqual((famille, ext), mmp.sniff(tete[:longueur]))
                for n in range(longueur):
                    self.assertIsNone(mmp.sniff(tete[:n]), f"{libelle} coupé à {n}")
                genre = mmp.kind_of("x." + ext)
                self.assertIsNotNone(genre, ext)
                if famille != "either":
                    self.assertEqual(famille, genre)
        self.assertIsNone(mmp.sniff(ts()[:376]))
        for tete in REFUS:
            with self.subTest(tete=tete[:24]):
                self.assertIsNone(mmp.sniff(tete))
                self.assertIsNone(mmp.sniff(rempli(tete)))
        self.assertEqual(
            ("audio", "aac"), mmp.sniff(rempli(octets(0xFF, 0xF9, 0x50, 0x80)))
        )

    def test_sniff_table_matches_the_app(self):
        if not MEDIA_KINDS.exists():
            self.skipTest(f"{MEDIA_KINDS} absent : application mobile non clonée")
        source = MEDIA_KINDS.read_text(encoding="utf-8")

        def ensemble(nom):
            trouve = re.search(nom + r"\s*=\s*set\(([^)]*)\)", source)
            self.assertIsNotNone(trouve, nom)
            return frozenset(re.findall(r'"([^"]+)"', trouve.group(1)))

        self.assertEqual(ensemble("AUDIO_EXTENSIONS"), mmp.AUDIO_EXTENSIONS)
        self.assertEqual(ensemble("VIDEO_EXTENSIONS"), mmp.VIDEO_EXTENSIONS)

    def test_kind_of(self):
        self.assertEqual("audio", mmp.kind_of("01 Intro.MP3"))
        self.assertEqual("video", mmp.kind_of("clip.webm"))
        self.assertIsNone(mmp.kind_of(".hidden.mp3"))
        self.assertIsNone(mmp.kind_of("list.m3u"))
        self.assertIsNone(mmp.kind_of("notes"))
        self.assertIsNone(mmp.kind_of(None))


class LaCollecte(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.addCleanup(self.dossier.cleanup)
        self.racine = Path(self.dossier.name)

    def ecrire(self, nom, contenu):
        chemin = self.racine / nom
        chemin.write_bytes(contenu)
        return str(chemin)

    def test_collect_refuses_non_media(self):
        bon = self.ecrire("01 Intro.wav", wav() + b"\0" * 100)
        page = self.ecrire("song.mp3", REFUS[0])
        texte = self.ecrire("notes.txt", b"plain text\n")
        self.ecrire(".cache.mp3", wav())
        sous = self.racine / "Album B"
        sous.mkdir()
        (sous / "inside.wav").write_bytes(wav())
        fichiers, refus = mmp.collect([self.dossier.name])
        self.assertEqual(
            [mmp.Fichier(bon, "01 Intro.wav", len(wav()) + 100, "audio")], fichiers
        )
        self.assertEqual(
            sorted([(page, "not_media"), (texte, "not_media")]), sorted(refus)
        )

    def test_check_types_a_name_and_refuses_a_contradiction(self):
        sans_ext = self.ecrire("memo", wav())
        self.assertEqual(
            (mmp.Fichier(sans_ext, "memo.wav", len(wav()), "audio"), None),
            mmp.check(sans_ext),
        )
        faux = self.ecrire("film.mkv", wav())
        self.assertEqual((None, "type_mismatch"), mmp.check(faux))
        conteneur = self.ecrire("song.m4a", rempli(ftyp("isom")))
        fichier, raison = mmp.check(conteneur)
        self.assertIsNone(raison)
        self.assertEqual(("song.m4a", "audio"), (fichier.nom, fichier.genre))
        video = self.ecrire("clip", rempli(ftyp("isom")))
        fichier, _ = mmp.check(video)
        self.assertEqual(("clip.mp4", "video"), (fichier.nom, fichier.genre))
        self.assertEqual(
            (None, "not_a_file"), mmp.check(str(self.racine / "absent.mp3"))
        )
        self.assertEqual((None, "not_a_file"), mmp.check(self.dossier.name))

        def illisible(*_a, **_k):
            raise PermissionError("refusé")

        self.assertEqual((None, "unreadable"), mmp.check(sans_ext, ouvrir=illisible))

    def test_check_refuses_a_path_adb_would_print_with_control_characters(self):
        # adb prints the local path itself while it pushes: a control
        # character in it would reach the terminal unfiltered.
        for nom in ("a\x1b[31m.wav", "b\x07.wav", "c\x9b.wav", "d\u202e.wav"):
            with self.subTest(nom=repr(nom)):
                chemin = self.ecrire(nom, wav())
                self.assertEqual((None, "unprintable_name"), mmp.check(chemin))
        self.assertIsNone(mmp.check(self.ecrire("été 2.wav", wav()))[1])

    def test_check_reads_the_head_only_and_bounds_the_size(self):
        chemin = self.ecrire("big.wav", wav())
        lus = []
        vrai_open = open

        class Lecteur:
            def __init__(self, f):
                self.f = f

            def read(self, n=-1):
                lus.append(n)
                return self.f.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                self.f.close()

        def ouvrir(p, mode="r", *a, **k):
            return Lecteur(vrai_open(p, mode, *a, **k))

        self.assertIsNone(mmp.check(chemin, ouvrir=ouvrir)[1])
        self.assertEqual([mmp.HEAD_BYTES], lus)
        with mock.patch.object(
            mmp.os.path, "getsize", return_value=mmp.MAX_FILE_BYTES + 1
        ):
            self.assertEqual((None, "too_large"), mmp.check(chemin))

    def test_collect_keeps_the_natural_order_and_the_file_bound(self):
        for nom in ("10 b.wav", "2 a.wav", "1 c.wav"):
            self.ecrire(nom, wav())
        fichiers, _ = mmp.collect([self.dossier.name])
        self.assertEqual(["1 c.wav", "2 a.wav", "10 b.wav"], [f.nom for f in fichiers])
        with mock.patch.object(mmp, "MAX_FILES", 2):
            fichiers, refus = mmp.collect([self.dossier.name])
        self.assertEqual(2, len(fichiers))
        self.assertEqual([(str(self.racine / "10 b.wav"), "too_many")], refus)

    def test_collect_counts_a_path_once(self):
        chemin = self.ecrire("a.wav", wav())
        fichiers, _ = mmp.collect([chemin, chemin, self.dossier.name])
        self.assertEqual(1, len(fichiers))


class LesNoms(unittest.TestCase):
    def test_clean_and_valid_folder(self):
        self.assertEqual(
            "01_ Intro_.mp3", mmp.clean_name("C:\\Users\\x\\01: Intro?.mp3")
        )
        self.assertEqual("c.flac", mmp.clean_name("a/b/c.flac"))
        self.assertEqual("x_y.ogg", mmp.clean_name("x\u0007y.ogg"))
        self.assertEqual("a_b_c_d_e_f_.wav", mmp.clean_name('a"b*c<d>e|f\u007f.wav'))
        self.assertEqual("mp3", mmp.clean_name("..mp3"))
        self.assertEqual("x.wav", mmp.clean_name("  .x.wav "))
        self.assertEqual("x.wav", mmp.clean_name("x.wav. . "))
        self.assertEqual("\u00e9.mp3", mmp.clean_name("e\u0301.mp3"))
        self.assertEqual("a_.mp3", mmp.clean_name("a\udcff.mp3"))
        for vide in (None, "", "   ", "....", "dir/"):
            self.assertIsNone(mmp.clean_name(vide), repr(vide))
        coupe = mmp.clean_name("é" * 250 + ".flac")
        self.assertEqual("é" * 117 + ".flac", coupe)
        emoji = "\U0001f600"
        self.assertEqual(
            "a" + emoji * 58 + ".mp3", mmp.clean_name("a" + emoji * 100 + ".mp3")
        )
        self.assertEqual(emoji * 60, mmp.clean_name(emoji * 70))
        self.assertEqual("a" * 239, mmp.clean_name("a" * 239 + " " + "b" * 5))
        longue = mmp.clean_name("a" * 230 + "." + "b" * 17)
        self.assertEqual(240, len(longue.encode("utf-8")))

        refuses = [
            None, "", "  ", ".hidden", ".", "..", "a/b", "a\\b", "Mozart:Requiem",
            "Why?", "a*b", 'a"b', "a<b", "a>b", "a|b", "tab\there", "bell\u0007",
            "del\u007f", "a\udcff", "a" * 241, "\u97f3" * 100,
        ]  # fmt: skip
        for nom in refuses:
            self.assertIsNone(mmp.valid_folder(nom), repr(nom))
        self.assertEqual("a" * 240, mmp.valid_folder("a" * 240))
        self.assertEqual("\u97f3" * 80, mmp.valid_folder("\u97f3" * 80))
        self.assertEqual("Album A", mmp.valid_folder(" Album A "))
        self.assertEqual("\u00e9t\u00e9", mmp.valid_folder("e\u0301te\u0301"))

    def test_unique_suffixes_existing_names(self):
        self.assertEqual("Song (2).MP3", mmp.unique("Song.MP3", {"song.mp3"}))
        self.assertEqual("Other.mp3", mmp.unique("Other.mp3", {"song.mp3"}))
        pris = set()
        for attendu in ("a.mp3", "a (2).mp3", "a (3).mp3"):
            nom = mmp.unique("a.mp3", pris)
            self.assertEqual(attendu, nom)
            pris.add(mmp.fold(nom))
        pris = {"a.mp3"} | {f"a ({n}).mp3" for n in range(2, 999)}
        self.assertEqual("a (999).mp3", mmp.unique("a.mp3", pris))
        pris.add("a (999).mp3")
        self.assertIsNone(mmp.unique("a.mp3", pris))
        self.assertEqual(".only (2)", mmp.unique(".only", {".only"}))
        self.assertEqual(mmp.fold("\u00c9t\u00e9.MP3"), mmp.fold("E\u0301te\u0301.mp3"))

    def test_natural_key(self):
        noms = ["Track 10.mp3", "track 2.mp3", "Track.mp3", "Été.mp3", "Ete 1.mp3"]
        self.assertEqual(
            ["Été.mp3", "Ete 1.mp3", "Track.mp3", "track 2.mp3", "Track 10.mp3"],
            sorted(noms, key=mmp.natural_key),
        )

    def test_natural_key_reads_ascii_digits_only(self):
        # The order NaturalOrder.compareFiles gives: « ² » and « ٣ » are text.
        noms = [
            "\u0663.mp3",
            "10.mp3",
            "1\u00b2.mp3",
            "2.mp3",
            "Track 1\u00b2.mp3",
            "Track 1.mp3",
            "Track 2.mp3",
        ]
        self.assertEqual(
            [
                "1\u00b2.mp3",
                "2.mp3",
                "10.mp3",
                "Track 1.mp3",
                "Track 1\u00b2.mp3",
                "Track 2.mp3",
                "\u0663.mp3",
            ],
            sorted(noms, key=mmp.natural_key),
        )

    def test_valid_base(self):
        for bon in (
            "/sdcard",
            "/sdcard/Music",
            "/sdcard/Music/Rock 'n' roll",
            "/storage/emulated/0/Movies",
            "/storage/0123-ABCD/Music",
        ):
            self.assertTrue(mmp.valid_base(bon), bon)
        for mauvais in (
            "",
            "sdcard/Music",
            "/data/local/tmp",
            "/sdcard/../data",
            "/sdcard/./Music",
            "/sdcard/.hidden",
            "/sdcard/Music/",
            "/sdcard//Music",
            "/storage/emulated/10/Music",
            "/storage/0123-abcd/Music",
            "/sdcard/a\nb",
            "/sdcardx/Music",
        ):
            self.assertFalse(mmp.valid_base(mauvais), repr(mauvais))


class LesCommandes(unittest.TestCase):
    def test_shell_line_quotes_every_argument(self):
        ligne = mmp.shell_line("ls", "-1ap", "--", "/sdcard/Music/Rock 'n' $(x)")
        self.assertEqual(
            ["ls", "-1ap", "--", "/sdcard/Music/Rock 'n' $(x)"], shlex.split(ligne)
        )

    def test_parse_ls_and_df(self):
        sortie = (
            "./\n../\n.hidden/\nAlbum A/\n10 b/\n2 a/\n"
            "01 Intro.mp3\n.erplibre-part-x\nCover.JPG\n"
        )
        dossiers, fichiers = mmp.parse_ls(sortie)
        self.assertEqual(["2 a", "10 b", "Album A"], dossiers)
        self.assertEqual({"01 intro.mp3", "cover.jpg"}, fichiers)
        df = (
            "Filesystem     1K-blocks    Used Available Use% Mounted on\n"
            "/dev/fuse      115164944 2345678 112819266   3% /storage/emulated\n"
        )
        self.assertEqual(112819266 * 1024, mmp.parse_df(df))
        self.assertIsNone(mmp.parse_df("df: /x: No such file or directory\n"))
        self.assertIsNone(mmp.parse_df(""))
        dossiers, fichiers = mmp.parse_ls("Live 10/\nLive 1\u00b2/\n01 a.mp3\n")
        self.assertEqual(["Live 1\u00b2", "Live 10"], dossiers)
        self.assertEqual({"01 a.mp3"}, fichiers)

    def test_push_argv_passes_paths_as_argv(self):
        argv = mmp.push_argv(
            ADB, SERIAL, "/tmp/a b/x'y.mp3", "/sdcard/Music/A b/x'y.mp3"
        )
        self.assertEqual(
            [
                ADB,
                "-s",
                SERIAL,
                "push",
                "/tmp/a b/x'y.mp3",
                "/sdcard/Music/A b/x'y.mp3",
            ],
            argv,
        )
        with mock.patch.object(mmp.os, "getcwd", return_value="/tmp/Album"):
            for local, attendu in (
                ("-a", "/tmp/Album/-a"),
                ("-live.mp3", "/tmp/Album/-live.mp3"),
                ("lien/../x.mp3", "/tmp/Album/lien/../x.mp3"),
            ):
                argv = mmp.push_argv(ADB, SERIAL, local, "/sdcard/Music/x.mp3")
                self.assertEqual(attendu, argv[4], local)

    def test_scan_percent_encodes_the_path(self):
        vu = []

        def run(argv, **_k):
            vu.append(argv)
            return mock.Mock(returncode=0, stdout="", stderr="")

        self.assertTrue(mmp.scan(SERIAL, "/sdcard/Music/A b/é#.mp3", ADB, run=run))
        self.assertEqual(
            [
                "am", "broadcast", "-a", mmp.SCAN_ACTION, "-d",
                "file:///sdcard/Music/A%20b/%C3%A9%23.mp3",
            ],
            shlex.split(vu[0][4]),
        )  # fmt: skip
        self.assertEqual(5, len(vu[0]))


class FauxAdb:
    """Double de subprocess.run qui joue le téléphone : `ls` rend la liste
    du dossier demandé (absent : code 1), `df` rend `df`, `push` rend son
    code ou lève KeyboardInterrupt au rang `coupe`. Chaque `adb shell`
    doit être UNE chaîne, lue par shlex comme le shell du téléphone ;
    `rm` rend `rm_code`."""

    def __init__(
        self, ls=None, df=None, devices=DEVICES, coupe=None, echecs=(), rm_code=0
    ):
        self.ls = dict(ls or {})
        self.rm_code = rm_code
        self.df = df if df is not None else DF_LARGE
        self.devices = devices
        self.coupe = coupe
        self.echecs = set(echecs)
        self.appels = []
        self.shell = []
        self.pushes = []

    def __call__(self, argv, **_kw):
        self.appels.append(list(argv))
        args = argv[1:]
        if args == ["devices", "-l"]:
            return mock.Mock(returncode=0, stdout=self.devices, stderr="")
        assert args[:2] == ["-s", SERIAL], args
        if args[2] == "push":
            assert "capture_output" not in _kw, "adb push montre sa progression"
            self.pushes.append((args[3], args[4]))
            if self.coupe == len(self.pushes):
                raise KeyboardInterrupt
            code = 1 if len(self.pushes) in self.echecs else 0
            return mock.Mock(returncode=code)
        assert args[2] == "shell" and len(args) == 4, args
        mots = shlex.split(args[3])
        self.shell.append(mots)
        if mots[0] == "ls":
            if mots[-1] not in self.ls:
                return mock.Mock(returncode=1, stdout="", stderr="No such file")
            return mock.Mock(returncode=0, stdout=self.ls[mots[-1]], stderr="")
        if mots[0] == "df":
            return mock.Mock(returncode=0, stdout=self.df, stderr="")
        if mots[0] == "rm":
            return mock.Mock(returncode=self.rm_code, stdout="", stderr="")
        if mots[0] == "mkdir":
            self.ls.setdefault(mots[-1], "./\n../\n")
        return mock.Mock(returncode=0, stdout="", stderr="")

    def commandes(self, nom):
        return [m for m in self.shell if m[0] == nom]


DF_LARGE = (
    "Filesystem 1K-blocks Used Available Use% Mounted on\n"
    "/dev/fuse 115164944 2345678 112819266 3% /storage/emulated\n"
)
DF_SMALL = (
    "Filesystem 1K-blocks Used Available Use% Mounted on\n"
    "/dev/fuse 115164944 2345678 524288 99% /storage/emulated\n"
)


class LeTelephoneParcouru(unittest.TestCase):
    """PhoneBackend : les dossiers du téléphone par `ls`, jamais hors du
    stockage partagé ni d'une carte, chaque dossier lu une fois."""

    STORAGE = "./\n../\nemulated/\nself/\n1A2B-3C4D/\nabcd-1234/\n"

    def fond(self, ls=None):
        self.faux = FauxAdb(ls=ls)
        return mmp.PhoneBackend(
            SERIAL, ADB, run=self.faux, unreadable="cannot read {folder}"
        )

    def ls_vus(self):
        return [m[-1] for m in self.faux.commandes("ls")]

    def test_the_top_lists_the_shared_storage_and_the_cards(self):
        fond = self.fond(ls={"/storage": self.STORAGE})
        self.assertEqual((["/sdcard", "/storage/1A2B-3C4D"], []), fond.listing(mmp.TOP))
        self.assertEqual(
            "/storage/1A2B-3C4D", fond.child(mmp.TOP, "/storage/1A2B-3C4D")
        )

    def test_the_top_keeps_sdcard_when_storage_cannot_be_read(self):
        self.assertEqual((["/sdcard"], []), self.fond().listing(mmp.TOP))

    def test_the_cards_appear_once_storage_reads_again(self):
        fond = self.fond()
        self.assertEqual((["/sdcard"], []), fond.listing(mmp.TOP))
        self.faux.ls["/storage"] = self.STORAGE
        cartes = (["/sdcard", "/storage/1A2B-3C4D"], [])
        self.assertEqual(cartes, fond.listing(mmp.TOP))
        # Une lecture réussie se garde, jusqu'à l'oubli du haut.
        self.faux.ls["/storage"] = "./\n../\nemulated/\n"
        self.assertEqual(cartes, fond.listing(mmp.TOP))
        fond.forget(mmp.TOP)
        self.assertEqual((["/sdcard"], []), fond.listing(mmp.TOP))

    def test_reread_at_the_volume_list_reads_storage_again(self):
        fond = self.fond(ls={"/storage": "./\n../\nemulated/\n"})
        p = tfb.FolderPicker(mmp.TOP, backend=fond, title="Test")
        self.assertEqual(["/sdcard/"], [w.text for w in p.walker])
        self.faux.ls["/storage"] = self.STORAGE
        p.keypress((80, 24), "r")
        self.assertEqual(
            ["/sdcard/", "/storage/1A2B-3C4D/"], [w.text for w in p.walker]
        )

    def test_paths_are_normalised(self):
        fond = self.fond()
        self.assertEqual("/sdcard/Music", fond.normalize("/storage/emulated/0/Music/"))
        self.assertEqual("/sdcard", fond.normalize("/storage/emulated/0"))
        self.assertEqual("/sdcard/Movies", fond.normalize("/sdcard/Music/../Movies"))
        self.assertEqual("/sdcard/Music", fond.normalize("//sdcard//Music/."))
        self.assertEqual(mmp.TOP, fond.normalize(mmp.TOP))

    def test_going_up_stops_at_the_top(self):
        fond = self.fond()
        self.assertEqual("/sdcard", fond.parent("/sdcard/Music"))
        self.assertEqual(mmp.TOP, fond.parent("/sdcard"))
        self.assertEqual(mmp.TOP, fond.parent("/storage/1A2B-3C4D"))
        self.assertIsNone(fond.parent(mmp.TOP))

    def test_nothing_outside_the_roots_is_read(self):
        fond = self.fond(ls={"/data": "./\n../\nsecret/\n"})
        for chemin in (
            "/data",
            "/system/etc",
            "/sdcard/../data",
            "/storage/emulated/1",
            "/storage/self/primary",
            "/sdcard/.thumbnails",
            "relative/Music",
        ):
            with self.assertRaises(OSError, msg=chemin):
                fond.listing(chemin)
        self.assertEqual([], self.faux.shell)
        for nom in ("..", ".", "a/b", "", ".hidden"):
            with self.assertRaises(ValueError, msg=nom):
                fond.child("/sdcard", nom)
        with self.assertRaises(ValueError):
            fond.child(mmp.TOP, "/data")

    def test_a_folder_is_read_once_until_forgotten(self):
        fond = self.fond(ls={"/sdcard/Music": "./\n../\nB/\nA/\nx.mp3\n"})
        self.assertEqual((["A", "B"], ["x.mp3"]), fond.listing("/sdcard/Music"))
        fond.listing("/storage/emulated/0/Music")
        self.assertEqual(["/sdcard/Music"], self.ls_vus())
        fond.forget("/sdcard/Music")
        fond.listing("/sdcard/Music")
        self.assertEqual(2, len(self.ls_vus()))
        fond.forget()
        fond.listing("/sdcard/Music")
        self.assertEqual(3, len(self.ls_vus()))

    def test_odd_names_reach_the_phone_as_one_argument(self):
        nom = 'L\'été "x" $(rm -rf) a b'
        chemin = f"/sdcard/Music/{nom}"
        fond = self.fond(ls={chemin: "./\n../\n"})
        self.assertEqual(chemin, fond.child("/sdcard/Music", nom))
        self.assertEqual(([], []), fond.listing(chemin))
        self.assertEqual([chemin], self.ls_vus())

    def test_a_failed_listing_names_the_folder(self):
        fond = self.fond()
        with self.assertRaises(OSError) as ctx:
            fond.listing("/sdcard/Gone")
        self.assertEqual(
            "cannot read /sdcard/Gone", fond.unreadable("/sdcard/Gone", ctx.exception)
        )
        # Un échec ne se garde pas : l'essai suivant redemande au téléphone.
        with self.assertRaises(OSError):
            fond.listing("/sdcard/Gone")
        self.assertEqual(2, len(self.ls_vus()))

    def test_what_can_be_chosen_and_created(self):
        fond = self.fond()
        self.assertFalse(fond.can_choose(mmp.TOP))
        self.assertFalse(fond.can_choose("/sdcard"))
        self.assertFalse(fond.can_choose("/storage/1A2B-3C4D"))
        self.assertTrue(fond.can_choose("/sdcard/Music"))
        self.assertTrue(fond.can_choose("/storage/1A2B-3C4D/Albums/Live"))
        self.assertFalse(fond.can_create(mmp.TOP))
        self.assertTrue(fond.can_create("/sdcard"))
        self.assertTrue(fond.can_create("/sdcard/Music"))

    def test_an_album_name_joins_its_folded_twin(self):
        albums = ["Album A", "Été"]
        self.assertEqual(("Album A", True), mmp.resolve_album("Album A", albums))
        self.assertEqual(("Album A", True), mmp.resolve_album("album a", albums))
        self.assertEqual(("Été", True), mmp.resolve_album("éTÉ", albums))
        self.assertEqual(("New", False), mmp.resolve_album("New", albums))


class MenuPush(unittest.TestCase):
    def setUp(self):
        self.todo = TODO.__new__(TODO)
        self.local = tempfile.TemporaryDirectory()
        self.addCleanup(self.local.cleanup)
        self.dossier = Path(self.local.name, "To send")
        self.dossier.mkdir()
        for nom in ("01 Intro.wav", "02 Next.wav"):
            (self.dossier / nom).write_bytes(wav())
        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "en"

    def jouer(self, reponses, faux, adb=ADB):
        with contextlib.ExitStack() as pile:
            pile.enter_context(
                mock.patch.object(mobile_adb, "adb_path", return_value=adb)
            )
            pile.enter_context(mock.patch.object(mobile_adb.subprocess, "run", faux))
            pile.enter_context(mock.patch("builtins.input", side_effect=list(reponses)))
            pile.enter_context(
                mock.patch.object(TODO, "_mobile_media_push_tui", return_value=False)
            )
            sortie = io.StringIO()
            pile.enter_context(contextlib.redirect_stdout(sortie))
            self.todo._mobile_media_push()
        return sortie.getvalue()

    def test_new_album_pushes_in_order_with_unique_names(self):
        faux = FauxAdb(
            ls={
                "/sdcard/Music": "./\n../\nOther/\n",
                "/sdcard/Music/Album A": "./\n../\n01 intro.wav\n",
            }
        )
        reponses = [shlex.quote(str(self.dossier)), "", "n", "Album A", "y"]
        sortie = self.jouer(reponses, faux)
        self.assertEqual(
            [["mkdir", "-p", "--", "/sdcard/Music/Album A"]], faux.commandes("mkdir")
        )
        self.assertLess(
            faux.shell.index(["mkdir", "-p", "--", "/sdcard/Music/Album A"]),
            faux.shell.index(["ls", "-1ap", "--", "/sdcard/Music/Album A"]),
        )
        self.assertEqual("/sdcard/Music", faux.commandes("df")[0][-1])
        self.assertEqual(
            [
                (
                    str(self.dossier / "01 Intro.wav"),
                    "/sdcard/Music/Album A/01 Intro (2).wav",
                ),
                (
                    str(self.dossier / "02 Next.wav"),
                    "/sdcard/Music/Album A/02 Next.wav",
                ),
            ],
            faux.pushes,
        )
        scans = [m[-1] for m in faux.commandes("am")]
        self.assertEqual(
            [
                "file:///sdcard/Music/Album%20A/01%20Intro%20%282%29.wav",
                "file:///sdcard/Music/Album%20A/02%20Next.wav",
            ],
            scans,
        )
        self.assertIn("2 file(s) sent to /sdcard/Music/Album A.", sortie)
        self.assertIn("Media › Rescan", sortie)

    def test_new_album_joins_its_folded_twin(self):
        faux = FauxAdb(
            ls={
                "/sdcard/Music": "./\n../\nAlbum A/\n",
                "/sdcard/Music/Album A": "./\n../\n",
            }
        )
        reponses = [shlex.quote(str(self.dossier)), "", "n", "album a", "y"]
        self.jouer(reponses, faux)
        self.assertEqual([], faux.commandes("mkdir"))
        self.assertEqual(
            ["/sdcard/Music/Album A/01 Intro.wav", "/sdcard/Music/Album A/02 Next.wav"],
            [d for _l, d in faux.pushes],
        )
        self.assertEqual("/sdcard/Music/Album A", faux.commandes("df")[0][-1])

    def test_existing_album_by_number(self):
        faux = FauxAdb(
            ls={
                "/sdcard/Movies": "./\n../\nB/\nA/\n",
                "/sdcard/Movies/B": "./\n../\n",
            }
        )
        reponses = [
            shlex.quote(str(self.dossier / "02 Next.wav")),
            "/sdcard/Movies/",
            "x",
            "2",
            "y",
        ]
        sortie = self.jouer(reponses, faux)
        self.assertIn("[1] A", sortie)
        self.assertIn("[2] B", sortie)
        self.assertIn("Unknown choice: x", sortie)
        self.assertEqual(["/sdcard/Movies/B/02 Next.wav"], [d for _l, d in faux.pushes])

    def test_a_refused_base_is_asked_again(self):
        faux = FauxAdb(ls={"/sdcard/Music": "./\n../\n"})
        reponses = [shlex.quote(str(self.dossier)), "/data/local/tmp", "", ""]
        sortie = self.jouer(reponses, faux)
        self.assertIn("Refused folder", sortie)
        self.assertEqual([], faux.pushes)

    def test_no_room_refuses_before_pushing(self):
        faux = FauxAdb(ls={"/sdcard/Music": "./\n../\nAlbum A/\n"}, df=DF_SMALL)
        reponses = [shlex.quote(str(self.dossier)), "", "1"]
        sortie = self.jouer(reponses, faux)
        self.assertIn("Not enough room on the phone: nothing sent.", sortie)
        self.assertEqual([], faux.pushes)
        self.assertEqual([], faux.commandes("mkdir"))

    def test_interrupt_removes_the_partial_remote_file(self):
        faux = FauxAdb(
            ls={
                "/sdcard/Music": "./\n../\nAlbum A/\n",
                "/sdcard/Music/Album A": "./\n../\n",
            },
            coupe=2,
        )
        reponses = [shlex.quote(str(self.dossier)), "", "1", "y"]
        sortie = self.jouer(reponses, faux)
        self.assertEqual(
            [["rm", "-f", "--", "/sdcard/Music/Album A/02 Next.wav"]],
            faux.commandes("rm"),
        )
        self.assertEqual(1, len(faux.commandes("am")))
        self.assertIn(
            "Sending cancelled: 02 Next.wav removed from the phone;"
            " 1 file(s) already sent stay.",
            sortie,
        )

    def test_a_failed_push_is_removed_and_the_next_goes_on(self):
        faux = FauxAdb(
            ls={
                "/sdcard/Music": "./\n../\nAlbum A/\n",
                "/sdcard/Music/Album A": "./\n../\n",
            },
            echecs={1},
        )
        reponses = [shlex.quote(str(self.dossier)), "", "1", "y"]
        sortie = self.jouer(reponses, faux)
        self.assertEqual(
            [["rm", "-f", "--", "/sdcard/Music/Album A/01 Intro.wav"]],
            faux.commandes("rm"),
        )
        self.assertEqual(2, len(faux.pushes))
        self.assertIn(
            "Sending failed: 01 Intro.wav (adb exit 1); partial copy removed.", sortie
        )
        self.assertIn("1 file(s) sent to /sdcard/Music/Album A.", sortie)

    def test_a_partial_copy_left_behind_is_named(self):
        album = {
            "/sdcard/Music": "./\n../\nAlbum A/\n",
            "/sdcard/Music/Album A": "./\n../\n",
        }
        reponses = [shlex.quote(str(self.dossier)), "", "1", "y"]
        sortie = self.jouer(reponses, FauxAdb(ls=album, echecs={1}, rm_code=1))
        self.assertIn("Sending failed: 01 Intro.wav (adb exit 1).", sortie)
        self.assertNotIn("partial copy removed", sortie)
        self.assertIn(
            "Partial copy left on the phone, delete it by hand:"
            " /sdcard/Music/Album A/01 Intro.wav",
            sortie,
        )
        self.assertIn("1 file(s) sent to /sdcard/Music/Album A.", sortie)
        sortie = self.jouer(reponses, FauxAdb(ls=album, coupe=2, rm_code=1))
        self.assertIn("Sending cancelled: 1 file(s) already sent stay.", sortie)
        self.assertNotIn("removed from the phone", sortie)
        self.assertIn(
            "Partial copy left on the phone, delete it by hand:"
            " /sdcard/Music/Album A/02 Next.wav",
            sortie,
        )

    def test_refused_confirmation_sends_nothing(self):
        faux = FauxAdb(ls={"/sdcard/Music": "./\n../\n"})
        reponses = [shlex.quote(str(self.dossier)), "", "n", "Album A", "n"]
        self.jouer(reponses, faux)
        self.assertEqual([], faux.pushes)
        self.assertEqual([], faux.commandes("mkdir"))

    def test_nothing_to_send_stops_after_the_refusals(self):
        (self.dossier / "notes.txt").write_bytes(b"plain\n")
        faux = FauxAdb()
        sortie = self.jouer([shlex.quote(str(self.dossier / "notes.txt"))], faux)
        self.assertIn("notes.txt (neither audio nor video by its content)", sortie)
        self.assertEqual([], faux.shell)

    def test_outside_names_print_without_control_characters(self):
        (self.dossier / "evil\x1b[31m\x9b.txt").write_bytes(b"plain\n")
        (self.dossier / "03 \x9bLoud.wav").write_bytes(wav())
        (self.dossier / "04 Calm.wav").write_bytes(wav())
        album = "Bad\x1b]52;c;eA==\x07\x9bAlbum"
        faux = FauxAdb(
            ls={
                "/sdcard/Music": f"./\n../\n{album}/\n",
                f"/sdcard/Music/{album}": "./\n../\n",
            }
        )
        reponses = [shlex.quote(str(self.dossier)), "", "1", "y"]
        sortie = self.jouer(reponses, faux)
        for octet in ("\x1b", "\x07", "\x9b"):
            self.assertNotIn(octet, sortie)
        self.assertIn("evil?[31m?.txt (its path holds a control character", sortie)
        self.assertIn("03 ?Loud.wav (its path holds a control character", sortie)
        self.assertIn("[1] Bad?]52;c;eA==??Album", sortie)
        self.assertIn("The folder /sdcard/Music/Bad?]52;c;eA==??Album holds", sortie)
        # adb prints the local and the remote paths itself: neither is pushed.
        self.assertEqual([], faux.pushes)

    def test_no_adb_or_no_ready_device_returns(self):
        faux = FauxAdb()
        sortie = self.jouer([], faux, adb=None)
        self.assertIn("android-tools-adb", sortie)
        self.assertEqual([], faux.appels)
        faux = FauxAdb(devices=f"List of devices attached\n{SERIAL} offline\n")
        sortie = self.jouer([], faux)
        self.assertIn("No device ready.", sortie)
        self.assertEqual(1, len(faux.appels))

    def test_every_reason_has_its_two_languages(self):
        raisons = set(mobile_menu.RAISONS_ENVOI)
        self.assertEqual(
            {
                "not_a_file",
                "unreadable",
                "not_media",
                "type_mismatch",
                "too_large",
                "too_many",
                "unprintable_name",
                "name_taken",
            },
            raisons,
        )
        for cle in mobile_menu.RAISONS_ENVOI.values():
            entree = todo_i18n.TRANSLATIONS.get(cle)
            self.assertIsNotNone(entree, cle)
            self.assertTrue(entree["fr"] and entree["en"], cle)


class MenuPushTui(unittest.TestCase):
    """Les deux navigateurs à la place des questions : leurs réponses sont
    doublées, le reste de l'entrée est celui de la saisie."""

    setUp = MenuPush.setUp

    def jouer_tui(self, reponses, faux, sources, cible, navigateur=True):
        self.nav = mock.Mock()
        self.nav.pick_paths.side_effect = list(sources)
        self.nav.pick_folder.side_effect = list(cible)
        with contextlib.ExitStack() as pile:
            pile.enter_context(
                mock.patch.object(mobile_adb, "adb_path", return_value=ADB)
            )
            pile.enter_context(mock.patch.object(mobile_adb.subprocess, "run", faux))
            pile.enter_context(mock.patch("builtins.input", side_effect=list(reponses)))
            pile.enter_context(
                mock.patch.object(
                    mobile_menu, "todo_file_browser", self.nav if navigateur else None
                )
            )
            pile.enter_context(
                mock.patch.object(mobile_menu.sys.stdin, "isatty", return_value=True)
            )
            sortie = io.StringIO()
            pile.enter_context(contextlib.redirect_stdout(sortie))
            pile.enter_context(mock.patch.object(sortie, "isatty", return_value=True))
            self.todo._mobile_media_push()
        return sortie.getvalue()

    def choix(self, action, value, where=None):
        return mock.Mock(action=action, value=value, where=where)

    def test_picked_files_go_to_the_picked_folder(self):
        faux = FauxAdb(ls={"/sdcard/Music/Album A": "./\n../\n"})
        sources = [self.choix("paths", [str(self.dossier)], str(self.dossier))]
        cible = [self.choix("folder", "/sdcard/Music/Album A")]
        sortie = self.jouer_tui(["y"], faux, sources, cible)
        self.assertEqual(
            ["/sdcard/Music/Album A/01 Intro.wav", "/sdcard/Music/Album A/02 Next.wav"],
            [d for _l, d in faux.pushes],
        )
        self.assertEqual([], faux.commandes("mkdir"))
        self.assertEqual("/sdcard/Music/Album A", faux.commandes("df")[0][-1])
        self.assertIn("2 file(s) sent to /sdcard/Music/Album A.", sortie)
        depart, fond = self.nav.pick_folder.call_args.args[:2]
        self.assertEqual(mmp.BASE_DEFAULT, depart)
        self.assertIsInstance(fond, mmp.PhoneBackend)
        kw = self.nav.pick_folder.call_args.kwargs
        self.assertIsNone(kw["new_folder"]("a/b"))
        self.assertEqual("Live", kw["new_folder"](" Live "))
        self.assertIn("240", kw["refused_name"])

    def test_the_source_picker_starts_home_then_where_it_was_left(self):
        faux = FauxAdb(ls={"/sdcard/Music/A": "./\n../\n"})
        sources = [self.choix("paths", [str(self.dossier)], str(self.dossier))]
        cible = [self.choix("folder", "/sdcard/Music/A")]
        self.jouer_tui(["n"], faux, sources, cible)
        self.assertEqual(os.path.expanduser("~"), self.nav.pick_paths.call_args.args[0])
        self.jouer_tui(["n"], faux, sources, cible)
        self.assertEqual(str(self.dossier), self.nav.pick_paths.call_args.args[0])
        accepte = self.nav.pick_paths.call_args.kwargs["accept"]
        self.assertTrue(accepte("a.MP3"))
        self.assertFalse(accepte("a.txt"))

    def test_a_new_folder_is_created_only_after_the_confirmation(self):
        faux = FauxAdb(ls={"/sdcard/Music": "./\n../\nOther/\n"})
        sources = [self.choix("paths", [str(self.dossier)], str(self.dossier))]
        cible = [self.choix("new", ("/sdcard/Music", "Live"))]
        self.jouer_tui(["n"], faux, sources, cible)
        self.assertEqual([], faux.commandes("mkdir"))
        self.assertEqual([], faux.pushes)
        self.jouer_tui(["y"], faux, sources, cible)
        self.assertEqual(
            [["mkdir", "-p", "--", "/sdcard/Music/Live"]], faux.commandes("mkdir")
        )
        self.assertEqual(2, len(faux.pushes))

    def test_a_new_folder_joins_its_folded_twin(self):
        faux = FauxAdb(
            ls={
                "/sdcard/Music": "./\n../\nAlbum A/\n",
                "/sdcard/Music/Album A": "./\n../\n",
            }
        )
        sources = [self.choix("paths", [str(self.dossier)], str(self.dossier))]
        cible = [self.choix("new", ("/sdcard/Music", "album a"))]
        self.jouer_tui(["y"], faux, sources, cible)
        self.assertEqual([], faux.commandes("mkdir"))
        self.assertEqual("/sdcard/Music/Album A/01 Intro.wav", faux.pushes[0][1])

    def test_typing_instead_falls_back_to_each_question(self):
        faux = FauxAdb(
            ls={
                "/sdcard/Music": "./\n../\nAlbum A/\n",
                "/sdcard/Music/Album A": "./\n../\n",
            }
        )
        reponses = [shlex.quote(str(self.dossier)), "", "1", "y"]
        sortie = self.jouer_tui(
            reponses, faux, [self.choix("type", None)], [self.choix("type", None)]
        )
        self.assertIn("2 file(s) sent to /sdcard/Music/Album A.", sortie)

    def test_cancelling_a_browser_sends_nothing(self):
        faux = FauxAdb(ls={"/sdcard/Music/A": "./\n../\n"})
        self.jouer_tui([], faux, [None], [])
        self.assertEqual([], faux.shell)
        sources = [self.choix("paths", [str(self.dossier)], str(self.dossier))]
        self.jouer_tui([], faux, sources, [None])
        self.assertEqual([], faux.pushes)

    def test_a_refused_folder_sends_nothing(self):
        faux = FauxAdb(ls={"/data/x": "./\n../\n"})
        sources = [self.choix("paths", [str(self.dossier)], str(self.dossier))]
        sortie = self.jouer_tui([], faux, sources, [self.choix("folder", "/data/x")])
        self.assertIn("Refused folder", sortie)
        self.assertEqual([], faux.pushes)

    def test_without_urwid_the_questions_stay(self):
        faux = FauxAdb(
            ls={
                "/sdcard/Music": "./\n../\nAlbum A/\n",
                "/sdcard/Music/Album A": "./\n../\n",
            }
        )
        reponses = [shlex.quote(str(self.dossier)), "", "1", "y"]
        sortie = self.jouer_tui(reponses, faux, [], [], navigateur=False)
        self.assertIn("2 file(s) sent to /sdcard/Music/Album A.", sortie)

    def test_without_a_terminal_the_questions_stay(self):
        with mock.patch.object(mobile_menu.sys.stdin, "isatty", return_value=False):
            self.assertFalse(TODO._mobile_media_push_tui())


if __name__ == "__main__":
    unittest.main()
