#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""iso_comparaison : la lecture des sorties de xorriso et d'unsquashfs,
les fichiers du live qu'aucun paquet ne possède, les écarts entre deux
ISO, le résumé par dossier et le choix du lecteur squashfs.

Les sorties sont fabriquées, aux valeurs inventées, sur le modèle de
celles des outils ; aucune ISO n'est lue et aucune commande ne tourne.
"""

import os
import tempfile
import unittest
from unittest import mock

from script.todo import iso_comparaison as ic

SORTIE_XORRISO = """\
Drive current: -indev '/chemin/image.iso'
Volume Id    : TEST_202601
Creation Time: 2026010112000000
Modif. Time  : 2026010112000000
Report layout: xt , Startlba ,   Blocks , Filesize , ISO image path
File data lba:  0 ,      134 ,      100 ,   204800 , '/arch/boot/x86_64/vmlinuz-linux'
File data lba:  0 ,      300 ,        1 ,       40 , '/arch/pkglist.x86_64.txt'
File data lba:  0 ,      400 ,     1000 ,  2048000 , '/arch/x86_64/airootfs.sfs'
File data lba:  0 ,      113 ,        0 ,        0 , '/boot/2026-01-01-12-00-00-00.uuid'
"""

SORTIE_LLC = """\
lrwxrwxrwx root/root                 7 2025-10-12 16:21 /bin -> usr/bin
drwxr-xr-x root/root                 3 2026-01-01 12:00 /boot
crw-r--r-- root/root            1,  3 2026-01-01 12:00 /dev/null
-rw-r--r-- root/root               120 2026-01-01 12:00 /etc/outil.conf
-rw-r--r-- root/root                64 2026-01-01 12:00 /usr/bin/outil
-rw-r--r-- root/root               900 2026-01-01 12:00 /usr/lib/modules/6.1.0-test/modules.dep
-rw-r--r-- root/root                12 2026-01-01 12:00 /var/lib/pacman/local/outil-1.0-1/desc
-rw-r--r-- root/root                 5 2026-01-01 12:00 /opt/un fichier avec espaces
ligne illisible
"""

# Deux fichiers « files » de la base pacman mis bout à bout, comme
# « unsquashfs -cat » les rend.
SORTIE_BASE = """\
%FILES%
usr/
usr/bin/
usr/bin/outil
bin

%BACKUP%
etc/outil.conf	0123456789abcdef
%FILES%
etc/
dev/null
"""


class TestLaLecture(unittest.TestCase):
    def test_medium_files_volume_and_date(self):
        volume, date, fichiers = ic.parse_support(SORTIE_XORRISO)
        self.assertEqual(volume, "TEST_202601")
        self.assertEqual(date, "2026010112000000")
        self.assertEqual(fichiers["/arch/x86_64/airootfs.sfs"], (400, 2048000))
        self.assertEqual(len(fichiers), 4)

    def test_nothing_read_gives_empty_facts(self):
        self.assertEqual(ic.parse_support(None), (None, None, {}))

    def test_pkglist(self):
        self.assertEqual(
            ic.parse_pkglist("outil 1.0-1\nbase 3-2\n\nmauvaise ligne ici\n"),
            {"outil": "1.0-1", "base": "3-2"},
        )

    def test_live_listing(self):
        entrees = ic.parse_liste_vivant(SORTIE_LLC)
        self.assertEqual(entrees["/bin"], ("l", 7))
        self.assertEqual(entrees["/boot"], ("d", 3))
        self.assertEqual(entrees["/dev/null"], ("c", 0))
        self.assertEqual(entrees["/opt/un fichier avec espaces"], ("-", 5))
        self.assertEqual(len(entrees), 8)

    def test_owned_files_skip_directories_and_backup(self):
        self.assertEqual(
            ic.parse_fichiers_pacman(SORTIE_BASE),
            {"/usr/bin/outil", "/bin", "/dev/null"},
        )

    def test_unowned_files(self):
        reste = ic.hors_paquets(
            ic.parse_liste_vivant(SORTIE_LLC),
            ic.parse_fichiers_pacman(SORTIE_BASE),
        )
        # /etc/outil.conf n'est nommé que dans %BACKUP% : aucun paquet ne
        # le possède. La base pacman et les dossiers sont écartés, la
        # version du noyau est masquée.
        self.assertEqual(
            reste,
            {
                "/etc/outil.conf": 120,
                "/usr/lib/modules/*/modules.dep": 900,
                "/opt/un fichier avec espaces": 5,
            },
        )


class TestLesEcarts(unittest.TestCase):
    def test_added_removed_changed(self):
        self.assertEqual(
            ic.ecarts({"a": 1, "b": 2, "c": 3}, {"b": 2, "c": 4, "d": 5}),
            ([("a", 1)], [("d", 5)], [("c", 3, 4)]),
        )

    def test_live_compared_only_when_both_are_read(self):
        def faits(vivant):
            return {"paquets": {}, "support": {}, "vivant": vivant}

        self.assertIsNone(ic.comparer(faits({}), faits(None))["vivant"])
        self.assertEqual(
            ic.comparer(faits({"/x": 1}), faits({}))["vivant"]["ajoutes"],
            [("/x", 1)],
        )


class TestLeRegroupement(unittest.TestCase):
    def test_few_files_are_listed_one_by_one(self):
        self.assertEqual(
            ic.regrouper([("/opt/a/x", 1), ("/etc/y", 2)]),
            [("/etc/y", 1, 2), ("/opt/a/x", 1, 1)],
        )

    def test_a_crowded_directory_stays_one_line(self):
        entrees = [(f"/opt/outil/f{i:02}", 10) for i in range(30)]
        entrees += [("/usr/local/bin/outil", 7)]
        self.assertEqual(
            ic.regrouper(entrees, limite=5),
            [("/opt/outil/", 30, 300), ("/usr/local/bin/outil", 1, 7)],
        )

    def test_the_limit_holds(self):
        entrees = [
            (f"/r{i}/s{j}/f{k}", 1)
            for i in range(4)
            for j in range(5)
            for k in range(3)
        ]
        groupes = ic.regrouper(entrees, limite=8)
        self.assertLessEqual(len(groupes), 8)
        self.assertEqual(sum(n for _, n, _ in groupes), len(entrees))


class TestLeLecteur(unittest.TestCase):
    def test_the_host_tool_comes_first(self):
        self.assertEqual(
            ic.lecteur_squashfs(which=lambda _: "/usr/bin/unsquashfs"),
            {"source": "hote"},
        )

    def test_otherwise_the_build_image(self):
        fiche = {
            "moteur": "podman",
            "sans_sudo": True,
            "avec_sudo": False,
            "rootless": True,
        }
        lecteur = ic.lecteur_squashfs(which=lambda _: None, fiches=[fiche])
        self.assertEqual(lecteur["source"], "conteneur")
        self.assertEqual(lecteur["image"], "erplibre-isobuilder:latest")
        argv = ic.argv_unsquashfs(
            lecteur, "/chemin/image.iso", ["-o", "0", "-cat"], ["x"]
        )
        self.assertEqual(argv[:4], ["podman", "run", "--rm", "--pull=never"])
        self.assertIn("/chemin/image.iso:/iso:ro", argv)
        self.assertEqual(
            argv[-6:], ["unsquashfs", "-o", "0", "-cat", "/iso", "x"]
        )

    def test_no_engine_no_reader(self):
        self.assertIsNone(ic.lecteur_squashfs(which=lambda _: None, fiches=[]))

    def test_host_argv(self):
        self.assertEqual(
            ic.argv_unsquashfs({"source": "hote"}, "i.iso", ["-llc"]),
            ["unsquashfs", "-llc", "i.iso"],
        )


class TestLesFaits(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.iso = os.path.join(tmp.name, "image.iso")
        with open(self.iso, "wb") as fh:
            fh.write(b"\0" * 4096)
        self.appels = []

    def executer(self, sorties):
        def faux(argv, timeout, codes_ok=(0,)):
            self.appels.append(argv)
            return sorties.pop(0)

        return faux

    def lire(self, sorties, lecteur={"source": "hote"}):
        return ic.lire_iso(
            self.iso,
            lecteur,
            executer=self.executer(list(sorties)),
            pkglist=lambda _: "outil 1.0-1\n",
        )

    def test_everything_read(self):
        faits = self.lire([SORTIE_XORRISO, SORTIE_LLC, SORTIE_BASE])
        self.assertIsNone(faits["erreur_vivant"])
        self.assertEqual(faits["volume"], "TEST_202601")
        self.assertEqual(faits["paquets"], {"outil": "1.0-1"})
        self.assertIn("/boot/*.uuid", faits["support"])
        self.assertIn("/etc/outil.conf", faits["vivant"])
        # L'image est lue à son décalage dans l'ISO : 400 blocs de 2048.
        self.assertEqual(
            self.appels[1],
            ["unsquashfs", "-o", "819200", "-llc", "-UTC", "-d", "", self.iso],
        )
        self.assertEqual(
            self.appels[2],
            [
                "unsquashfs",
                "-o",
                "819200",
                "-cat",
                self.iso,
                ic.MOTIF_BASE_PACMAN,
            ],
        )

    def test_no_reader(self):
        faits = self.lire([SORTIE_XORRISO], lecteur=None)
        self.assertEqual(faits["erreur_vivant"], "no-reader")
        self.assertIsNone(faits["vivant"])
        self.assertEqual(len(self.appels), 1)

    def test_an_unreadable_image(self):
        faits = self.lire([SORTIE_XORRISO, None, None])
        self.assertEqual(faits["erreur_vivant"], "unreadable")

    def test_erofs_is_not_read(self):
        sortie = SORTIE_XORRISO.replace("airootfs.sfs", "airootfs.erofs")
        faits = self.lire([sortie])
        self.assertEqual(faits["erreur_vivant"], "erofs")
        self.assertEqual(len(self.appels), 1)

    def test_xorriso_missing(self):
        faits = self.lire([None])
        self.assertEqual(faits["erreur_vivant"], "unreadable")
        self.assertEqual(faits["support"], {})


class TestLeLanceur(unittest.TestCase):
    def test_a_missing_command_gives_none(self):
        self.assertIsNone(ic.lancer(["commande-inexistante-xyz"], 5))

    def test_invalid_utf8_is_replaced(self):
        with mock.patch.object(ic.shutil, "which", return_value="/bin/vrai"):
            with mock.patch.object(
                ic.subprocess,
                "run",
                return_value=mock.Mock(returncode=2, stdout=b"a\xffb"),
            ):
                self.assertIsNone(ic.lancer(["x"], 5))
                self.assertEqual(ic.lancer(["x"], 5, codes_ok=(2,)), "a�b")


if __name__ == "__main__":
    unittest.main()
