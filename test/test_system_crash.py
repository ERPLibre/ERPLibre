#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La lecture des plantages : aucune commande ne tourne, les sorties de
coredumpctl et de journalctl sont fabriquées, l'arborescence vit dans un
répertoire temporaire."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import system_crash as sc  # noqa: E402

TEMPS = 1793669803549392

ENTREE_A = {
    "time": TEMPS,
    "pid": 4242,
    "uid": 1000,
    "gid": 1000,
    "sig": 6,
    "corefile": "present",
    "exe": "/usr/bin/demon",
    "size": 123456,
}
ENTREE_B = {
    "time": TEMPS + 60_000_000,
    "pid": 4343,
    "uid": 1001,
    "gid": 1001,
    "sig": 11,
    "corefile": "missing",
    "exe": "/opt/appli/bin/appli",
    "size": None,
}

FDS = (
    "0:socket:[1111]\npos:\t0\nflags:\t02000002\nmnt_id:\t12\n"
    "ino:\t1111\nscm_fds: 0\n\n"
    "1:pipe:[2222]\npos:\t0\nflags:\t01\nmnt_id:\t13\nino:\t2222\n\n"
    "2:/dev/pts/1\npos:\t0\nflags:\t0100002\nmnt_id:\t25\nino:\t4\n"
)
LIMITS = (
    "Limit                     Soft Limit           Hard Limit"
    "           Units     \n"
    "Max cpu time              unlimited            unlimited"
    "            seconds   \n"
    "Max open files            1024                 524288"
    "               files     \n"
)


def faux(out="", rc=0, err="", exc=None, vus=None):
    """Un `lancer` qui note chaque appel dans `vus` et rend la sortie
    fabriquée, ou lève `exc`."""

    def lancer(cmd, **kw):
        if vus is not None:
            vus.append((cmd, kw))
        if exc is not None:
            raise exc
        return subprocess.CompletedProcess(cmd, rc, out, err)

    return lancer


class TestLister(unittest.TestCase):
    def test_real_json_with_two_entries(self):
        vus = []
        out = json.dumps([ENTREE_A, ENTREE_B]) + "\n"
        res = sc.lister("-24h", lancer=faux(out, vus=vus))
        self.assertEqual(len(res), 2)
        a, b = res
        self.assertEqual(a["time"], TEMPS)
        self.assertEqual(a["pid"], 4242)
        self.assertEqual(a["uid"], 1000)
        self.assertEqual(a["gid"], 1000)
        self.assertEqual(a["sig"], 6)
        self.assertEqual(a["signal"], "SIGABRT")
        self.assertEqual(a["corefile"], "present")
        self.assertEqual(a["exe"], "/usr/bin/demon")
        self.assertEqual(a["size"], 123456)
        self.assertEqual(b["signal"], "SIGSEGV")
        self.assertIsNone(b["size"])
        cmd, kw = vus[0]
        self.assertEqual(
            cmd,
            [
                "coredumpctl",
                "list",
                "--json=short",
                "--no-pager",
                "-q",
                "--since=-24h",
            ],
        )
        self.assertEqual(kw["env"]["LC_ALL"], "C")
        self.assertEqual(kw["timeout"], 30)

    def test_json_entry_without_time_or_pid_is_skipped(self):
        out = json.dumps([dict(ENTREE_A, time=None), "x", ENTREE_B])
        res = sc.lister("-24h", lancer=faux(out))
        self.assertEqual([e["pid"] for e in res], [4343])

    def test_until_is_passed(self):
        vus = []
        sc.lister(
            "2026-01-01 00:00:00",
            "2026-01-02 00:00:00",
            lancer=faux("[]", vus=vus),
        )
        self.assertEqual(
            vus[0][0][-2:],
            ["--since=2026-01-01 00:00:00", "--until=2026-01-02 00:00:00"],
        )

    def test_no_result_is_an_empty_list(self):
        self.assertEqual(sc.lister("-24h", lancer=faux("", rc=1)), [])
        self.assertEqual(sc.lister("-24h", lancer=faux("\n")), [])
        self.assertEqual(
            sc.lister("-24h", lancer=faux("", rc=1, err="No coredumps found.\n")),
            [],
        )

    def test_error_gives_none(self):
        self.assertIsNone(sc.lister("-24h", lancer=faux(exc=FileNotFoundError())))
        self.assertIsNone(
            sc.lister(
                "-24h",
                lancer=faux(exc=subprocess.TimeoutExpired("coredumpctl", 30)),
            )
        )
        self.assertIsNone(
            sc.lister("-24h", lancer=faux("", rc=1, err="Failed to open"))
        )
        self.assertIsNone(sc.lister("-24h", lancer=faux("[]", rc=2)))

    def test_text_fallback(self):
        out = (
            "TIME                            PID  UID  GID SIG     COREFILE"
            " EXE                  SIZE\n"
            "Mon 2026-11-02 20:36:43 EST    4242 1000 1000 SIGABRT present "
            " /usr/bin/demon       1.5M\n"
            "Mon 2026-11-02 20:37:43 EST    4343 1001 1001 SIGSEGV missing "
            " /opt/appli/bin/appli -\n"
        )
        res = sc.lister("-24h", lancer=faux(out))
        self.assertEqual(len(res), 2)
        a, b = res
        attendu = int(datetime(2026, 11, 2, 20, 36, 43).timestamp())
        self.assertEqual(a["time"], attendu * 1_000_000)
        self.assertEqual(a["pid"], 4242)
        self.assertEqual(a["uid"], 1000)
        self.assertEqual(a["sig"], 6)
        self.assertEqual(a["signal"], "SIGABRT")
        self.assertEqual(a["corefile"], "present")
        self.assertEqual(a["exe"], "/usr/bin/demon")
        self.assertEqual(a["size"], int(1.5 * 1024 * 1024))
        self.assertEqual(b["sig"], 11)
        self.assertEqual(b["exe"], "/opt/appli/bin/appli")
        self.assertIsNone(b["size"])

    def test_text_fallback_without_size_column_and_numeric_signal(self):
        out = (
            "TIME                            PID  UID  GID SIG COREFILE EXE\n"
            "Mon 2026-11-02 20:36:43 EST    4242 1000 1000   6 none"
            "     /usr/bin/demon\n"
        )
        (a,) = sc.lister("-24h", lancer=faux(out))
        self.assertEqual(a["sig"], 6)
        self.assertEqual(a["signal"], "SIGABRT")
        self.assertEqual(a["corefile"], "none")
        self.assertEqual(a["exe"], "/usr/bin/demon")
        self.assertIsNone(a["size"])

    def test_old_coredumpctl_without_json_is_read_as_text(self):
        """Un coredumpctl qui refuse `--json` répond code 1, stdout vide :
        la liste se relance sans l'option, au lieu de lire « zéro »."""
        texte = (
            "Mon 2026-11-02 20:36:43 EST 4242 1000 1000 SIGABRT present"
            " /usr/bin/demon\n"
        )
        vus = []

        def lancer(cmd, **kw):
            vus.append(cmd)
            if "--json=short" in cmd:
                return subprocess.CompletedProcess(
                    cmd,
                    1,
                    "",
                    "coredumpctl: unrecognized option '--json=short'\n",
                )
            return subprocess.CompletedProcess(cmd, 0, texte, "")

        (a,) = sc.lister("-24h", lancer=lancer)
        self.assertEqual(a["pid"], 4242)
        self.assertEqual(len(vus), 2)
        self.assertNotIn("--json=short", vus[1])

    def test_delai_demande_a_chaque_appel(self):
        """`delai` se demande au lancement de chaque appel : le second
        appel, sans --json, reçoit ce qui reste de l'échéance."""
        restes = iter((12, 3))
        vus = []

        def lancer(cmd, **kw):
            vus.append(kw["timeout"])
            if "--json=short" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 1, "", "unrecognized option '--json=short'"
                )
            return subprocess.CompletedProcess(cmd, 1, "", "")

        self.assertEqual(
            sc.lister("-24h", lancer=lancer, delai=lambda: next(restes)), []
        )
        self.assertEqual(vus, [12, 3])

    def test_signal_names(self):
        self.assertEqual(sc.nom_signal(6), "SIGABRT")
        self.assertEqual(sc.nom_signal(11), "SIGSEGV")
        self.assertEqual(sc.nom_signal(9), "SIGKILL")
        self.assertIsNone(sc.nom_signal(None))
        self.assertIsNone(sc.nom_signal(999))


class TestCorrespondance(unittest.TestCase):
    def test_exact_match(self):
        self.assertEqual(
            sc.correspondance(ENTREE_A),
            [
                "--since=@1793669802",
                "--until=@1793669804",
                "COREDUMP_PID=4242",
            ],
        )

    def test_info_and_debug_argv(self):
        corr = sc.correspondance(ENTREE_A)
        self.assertEqual(
            sc.argv_info(ENTREE_A),
            ["coredumpctl", "info", "--no-pager"] + corr,
        )
        self.assertEqual(sc.argv_debug(ENTREE_A), ["coredumpctl", "debug"] + corr)


class TestDescripteurs(unittest.TestCase):
    def test_descriptors_at_crash(self):
        vus = []
        ligne = json.dumps(
            {
                "COREDUMP_PID": "4242",
                "COREDUMP_OPEN_FDS": FDS,
                "COREDUMP_PROC_LIMITS": LIMITS,
            }
        )
        res = sc.descripteurs_au_plantage(ENTREE_A, lancer=faux(ligne + "\n", vus=vus))
        self.assertEqual(res["ouverts"], 3)
        self.assertEqual(res["soft"], 1024)
        self.assertEqual(res["hard"], 524288)
        self.assertEqual(res["types"], {"socket": 1, "pipe": 1, "terminal": 1})
        cmd, kw = vus[0]
        self.assertEqual(cmd, sc.argv_descripteurs(ENTREE_A))
        self.assertEqual(kw["env"]["LC_ALL"], "C")
        self.assertEqual(kw["timeout"], 30)

    def test_argv_keeps_large_fields_and_reads_only_two(self):
        # Sans --all, `journalctl -o json` écrit null tout champ de plus de
        # 4096 octets ; --output-fields retient --all de recopier le core
        # (champ COREDUMP sous Storage=journal) dans le JSON.
        self.assertEqual(
            sc.argv_descripteurs(ENTREE_A),
            [
                "journalctl",
                "-q",
                "--no-pager",
                "-o",
                "json",
                "--all",
                "--output-fields=COREDUMP_OPEN_FDS,COREDUMP_PROC_LIMITS",
                "-n1",
                "--since=@1793669802",
                "--until=@1793669804",
                "COREDUMP_PID=4242",
            ],
        )

    def test_descriptors_field_over_4096_bytes(self):
        lignes = []
        for n in range(80):
            lignes += [
                "%d:/srv/exemple/fichier_%03d" % (n, n),
                "pos:\t0",
                "flags:\t02100002",
                "mnt_id:\t31",
                "ino:\t%d" % (100000 + n),
            ]
        fds = "\n".join(lignes) + "\n"
        self.assertGreater(len(fds.encode()), 4096)
        ligne = json.dumps({"COREDUMP_OPEN_FDS": fds, "COREDUMP_PROC_LIMITS": LIMITS})
        res = sc.descripteurs_au_plantage(ENTREE_A, lancer=faux(ligne))
        self.assertEqual(res["ouverts"], 80)
        self.assertEqual(res["types"], {"file": 80})
        self.assertEqual(res["soft"], 1024)
        self.assertEqual(res["hard"], 524288)

    def test_field_as_byte_list_and_missing_limits(self):
        ligne = json.dumps({"COREDUMP_OPEN_FDS": list("0:/srv/exemple/a\n".encode())})
        res = sc.descripteurs_au_plantage(ENTREE_A, lancer=faux(ligne))
        self.assertEqual(res["ouverts"], 1)
        self.assertEqual(res["types"], {"file": 1})
        self.assertIsNone(res["soft"])
        self.assertIsNone(res["hard"])

    def test_none_without_entry_or_field_or_on_error(self):
        self.assertIsNone(sc.descripteurs_au_plantage(ENTREE_A, lancer=faux("")))
        self.assertIsNone(
            sc.descripteurs_au_plantage(
                ENTREE_A, lancer=faux(json.dumps({"MESSAGE": "x"}))
            )
        )
        self.assertIsNone(
            sc.descripteurs_au_plantage(ENTREE_A, lancer=faux(exc=FileNotFoundError()))
        )
        self.assertIsNone(
            sc.descripteurs_au_plantage(ENTREE_A, lancer=faux(json.dumps({}), rc=1))
        )


class TestRacine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def ecrire(self, chemin, texte):
        complet = os.path.join(self.tmp, chemin.lstrip("/"))
        os.makedirs(os.path.dirname(complet), exist_ok=True)
        with open(complet, "w") as f:
            f.write(texte)
        return complet

    def test_systemd_core_pattern(self):
        self.ecrire(
            "/proc/sys/kernel/core_pattern",
            "|/usr/lib/systemd/systemd-coredump %P %u %g %s %t %c %h\n",
        )
        with mock.patch.object(sc.shutil, "which", return_value="/usr/bin/coredumpctl"):
            d = sc.disponibilite(self.tmp)
        self.assertEqual(d["binaire"], "/usr/bin/coredumpctl")
        self.assertTrue(d["par_systemd"])
        self.assertTrue(d["core_pattern"].startswith("|"))
        self.assertIsNone(d["storage"])
        self.assertFalse(d["nix"])

    def test_core_pattern_without_systemd(self):
        self.ecrire("/proc/sys/kernel/core_pattern", "core\n")
        with mock.patch.object(sc.shutil, "which", return_value=None):
            d = sc.disponibilite(self.tmp)
        self.assertIsNone(d["binaire"])
        self.assertEqual(d["core_pattern"], "core")
        self.assertFalse(d["par_systemd"])

    def test_unreadable_core_pattern(self):
        d = sc.disponibilite(self.tmp)
        self.assertIsNone(d["core_pattern"])
        self.assertFalse(d["par_systemd"])

    def test_storage_none(self):
        self.ecrire(
            "/proc/sys/kernel/core_pattern",
            "|/usr/lib/systemd/systemd-coredump %P\n",
        )
        self.ecrire(
            "/etc/systemd/coredump.conf.d/50-x.conf",
            "[Coredump]\nStorage=none\n",
        )
        d = sc.disponibilite(self.tmp)
        self.assertEqual(d["storage"], "none")

    def test_nix(self):
        self.ecrire("/etc/os-release", "ID=nixos\n")
        self.assertTrue(sc.disponibilite(self.tmp)["nix"])

    def test_room_for_debug(self):
        os.makedirs(os.path.join(self.tmp, "var/tmp"))
        st = os.statvfs(os.path.join(self.tmp, "var/tmp"))
        libre = st.f_bavail * st.f_frsize
        p = sc.place_debug(dict(ENTREE_A, size=1), self.tmp)
        self.assertEqual(p["taille"], 1)
        self.assertEqual(p["libre_var_tmp"], libre)
        self.assertTrue(p["assez"])
        p = sc.place_debug(dict(ENTREE_A, size=libre), self.tmp)
        self.assertFalse(p["assez"])

    def test_room_unknown_without_size_or_dir(self):
        os.makedirs(os.path.join(self.tmp, "var/tmp"))
        self.assertIsNone(sc.place_debug(ENTREE_B, self.tmp)["assez"])
        p = sc.place_debug(ENTREE_A, os.path.join(self.tmp, "absent"))
        self.assertIsNone(p["libre_var_tmp"])
        self.assertIsNone(p["assez"])


if __name__ == "__main__":
    unittest.main()
