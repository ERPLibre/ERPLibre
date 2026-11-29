#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le journal systemd : aucune commande ne tourne, les sorties de
journalctl sont fabriquées."""

import json
import subprocess
import sys
import unittest
from datetime import datetime

sys.argv = ["todo.py"]
from script.todo import system_journal as sj  # noqa: E402

BASE = {
    "periode": "1h",
    "debut": None,
    "fin": None,
    "portee": "system",
    "priorite": None,
    "recherche": None,
    "motif": "",
    "app": "",
    "lignes": 50,
}


def params(**kw):
    return dict(BASE, **kw)


def ligne(msg, ident="demon", pid="7", ts="1000", **kw):
    d = {
        "MESSAGE": msg,
        "SYSLOG_IDENTIFIER": ident,
        "_PID": pid,
        "__REALTIME_TIMESTAMP": ts,
    }
    d.update(kw)
    return json.dumps(d)


class TestArgv(unittest.TestCase):
    def test_argv_presets_use_json_and_case_insensitive_grep(self):
        a = sj.argv(params(recherche="oom"), True)
        self.assertIn("-o", a)
        self.assertEqual(a[a.index("-o") + 1], "json")
        self.assertIn("--grep=" + sj.RECHERCHES["oom"], a)
        self.assertIn("--case-sensitive=no", a)
        self.assertEqual(a[-2:], ["--no-pager", "-q"])
        self.assertEqual(a[0], "journalctl")

    def test_argv_without_grep_support_has_no_grep(self):
        a = sj.argv(params(recherche="fd"), False)
        self.assertFalse([x for x in a if x.startswith("--grep")])
        self.assertIn("json", a)

    def test_argv_app_and_free(self):
        a = sj.argv(params(recherche="app", app="appli"), True)
        self.assertIn("SYSLOG_IDENTIFIER=appli", a)
        self.assertFalse([x for x in a if x.startswith("--grep")])
        a = sj.argv(params(recherche="libre", motif="x.y"), True)
        self.assertIn("--grep=x.y", a)

    def test_argv_without_search_is_short_iso(self):
        a = sj.argv(params(), True)
        self.assertEqual(a[a.index("-o") + 1], "short-iso")
        self.assertEqual(a[a.index("-n") + 1], "50")
        self.assertEqual(sj.argv_lisible(params()), a)
        lis = sj.argv_lisible(params(recherche="oom"))
        self.assertEqual(lis[lis.index("-o") + 1], "short-iso")
        self.assertIn("--case-sensitive=no", lis)

    def test_argv_periods(self):
        self.assertIn("--since=-1h", sj.argv(params(periode="1h"), True))
        self.assertIn("--since=-24h", sj.argv(params(periode="24h"), True))
        self.assertIn("--since=today", sj.argv(params(periode="today"), True))
        self.assertIn("-b", sj.argv(params(periode="boot"), True))
        a = sj.argv(params(periode="prev-boot"), True)
        self.assertEqual(a[a.index("-b") + 1], "-1")
        a = sj.argv(params(periode="range", debut="D", fin="F"), True)
        self.assertIn("--since=D", a)
        self.assertIn("--until=F", a)
        a = sj.argv(params(periode="range", debut="D"), True)
        self.assertFalse([x for x in a if x.startswith("--until")])

    def test_argv_scopes_and_priority(self):
        self.assertIn("--user", sj.argv(params(portee="user"), True))
        k = sj.argv(params(portee="kernel"), True)
        self.assertIn("_TRANSPORT=kernel", k)
        self.assertNotIn("-k", k)
        s = sj.argv(params(), True)
        self.assertNotIn("--user", s)
        self.assertNotIn("_TRANSPORT=kernel", s)
        a = sj.argv(params(priorite="err"), True)
        self.assertEqual(a[a.index("-p") + 1], "err")

    def test_kernel_scope_keeps_the_period(self):
        # -k implique -b : la portée noyau passe par la correspondance
        # _TRANSPORT=kernel, qui laisse la période choisie s'appliquer.
        for periode, attendu in (
            ("24h", ["--since=-24h"]),
            ("range", ["--since=D"]),
            ("prev-boot", ["-b", "-1"]),
        ):
            p = params(portee="kernel", periode=periode, debut="D")
            for a in (sj.argv(p, True), sj.argv_lisible(p)):
                self.assertNotIn("-k", a)
                self.assertIn("_TRANSPORT=kernel", a)
                i = a.index(attendu[0])
                self.assertEqual(a[i : i + len(attendu)], attendu)
                if periode != "prev-boot":
                    self.assertNotIn("-b", a)

    def test_argv_default_lines(self):
        p = params()
        del p["lignes"]
        a = sj.argv(p, True)
        self.assertEqual(a[a.index("-n") + 1], "200")


class TestDates(unittest.TestCase):
    def test_read_date_formats(self):
        now = datetime(2026, 5, 6, 9, 0)
        self.assertEqual(
            sj.lire_date("2026-01-02 03:04", now), "2026-01-02 03:04:00"
        )
        self.assertEqual(sj.lire_date("03:04", now), "2026-05-06 03:04:00")
        for bad in ("x", "25:00", "2026-13-01 00:00"):
            self.assertIsNone(sj.lire_date(bad, now))


def faux(rc=0, err="", exc=None, seen=None, out=""):
    def run(cmd, **kw):
        if seen is not None:
            seen.append((cmd, kw))
        if exc:
            raise exc
        return subprocess.CompletedProcess(cmd, rc, out, err)

    return run


class TestProbes(unittest.TestCase):
    def test_grep_probe_reads_stderr_not_exit_code(self):
        self.assertTrue(sj.grep_disponible(faux(1, "")))
        self.assertFalse(
            sj.grep_disponible(
                faux(1, "Compiled without pattern matching support")
            )
        )
        self.assertFalse(sj.grep_disponible(faux(0, "libpcre2 not found")))

    def test_grep_probe_failure_is_false(self):
        self.assertFalse(sj.grep_disponible(faux(exc=OSError())))

    def test_rights_probe(self):
        seen = []
        self.assertEqual(
            sj.droits(faux(0, seen=seen)),
            {"user": True, "system": True, "kernel": True},
        )
        self.assertEqual(len(seen), 3)
        self.assertEqual(seen[0][1]["timeout"], 5)
        self.assertEqual(seen[0][1]["env"]["LC_ALL"], "C")
        self.assertEqual(sj.droits(faux(1))["system"], False)
        self.assertFalse(sj.droits(faux(exc=OSError()))["user"])
        self.assertFalse(
            sj.droits(faux(exc=subprocess.TimeoutExpired("j", 5)))["kernel"]
        )

    def test_rights_probe_sees_the_partial_view_hint(self):
        # Un compte hors des groupes du journal sort avec 0 mais le dit.
        indice = (
            "Hint: You are currently NOT SEEING MESSAGES FROM OTHER USERS"
            " and the system.\n"
        )
        seen = []
        res = sj.droits(faux(0, err=indice, seen=seen))
        self.assertEqual(res, {"user": True, "system": False, "kernel": False})
        commandes = {tuple(c) for c, _ in seen}
        self.assertIn(("journalctl", "-n1", "--no-pager"), commandes)
        self.assertIn(
            ("journalctl", "_TRANSPORT=kernel", "-n1", "--no-pager"), commandes
        )
        self.assertFalse([c for c in commandes if "-k" in c])
        for cmd, kw in seen:
            if "--user" not in cmd:
                self.assertNotIn("-q", cmd)
            self.assertTrue(kw["capture_output"])
            self.assertEqual(kw["env"]["LC_ALL"], "C")
        self.assertFalse(sj.droits(faux(0, out=indice.lower()))["system"])


class TestEntries(unittest.TestCase):
    def test_message_bytes_and_null(self):
        lines = [
            ligne("texte"),
            ligne([104, 195, 169, 255]),
            ligne(None),
            "pas du json",
            "",
        ]
        msgs = [e["MESSAGE"] for e in sj.entrees(lines)]
        self.assertEqual(msgs, ["texte", "hé�", ""])

    def test_filter_excludes_watch_service_own_lines(self):
        es = [
            {
                "MESSAGE": "Killed process 9",
                "SYSLOG_IDENTIFIER": sj.IDENT_SURVEILLANCE,
            },
            {"MESSAGE": "Killed process 9", "SYSLOG_IDENTIFIER": "demon"},
        ]
        self.assertEqual(len(list(sj.filtrer(es, None))), 1)
        self.assertEqual(len(list(sj.filtrer(iter(es), "killed"))), 1)

    def test_filter_matches_french_and_english_fd(self):
        es = [
            {"MESSAGE": "Too many open files"},
            {"MESSAGE": "Trop de fichiers ouverts"},
            {"MESSAGE": "autre"},
        ]
        self.assertEqual(len(list(sj.filtrer(es, sj.RECHERCHES["fd"]))), 2)

    def test_filter_invalid_regex_raises(self):
        import re

        with self.assertRaises(re.error):
            list(sj.filtrer([{"MESSAGE": "a"}], "("))

    def test_oom_preset_matches_systemd_unit_line(self):
        es = [
            {
                "MESSAGE": "The kernel OOM killer killed some processes in this unit."
            }
        ]
        self.assertEqual(len(list(sj.filtrer(es, sj.RECHERCHES["oom"]))), 1)


class TestGroup(unittest.TestCase):
    def test_group_flood_into_one_line(self):
        es = (
            {
                "MESSAGE": "boum",
                "SYSLOG_IDENTIFIER": "demon",
                "_PID": "5",
                "__REALTIME_TIMESTAMP": str(1000 + i),
            }
            for i in range(10000)
        )
        g = sj.regrouper(es)
        self.assertEqual(len(g), 1)
        self.assertEqual(g[0]["nombre"], 10000)
        self.assertEqual(g[0]["premiere"], 1000)
        self.assertEqual(g[0]["derniere"], 10999)
        self.assertEqual(g[0]["programme"], "demon")
        self.assertEqual(g[0]["pid"], "5")
        self.assertEqual(g[0]["exemple"], "boum")

    def test_group_order_comm_fallback_and_missing_ts(self):
        es = [
            {"MESSAGE": "a", "_COMM": "zz", "_PID": "1"},
            {"MESSAGE": "b", "SYSLOG_IDENTIFIER": "aa", "_PID": "2"},
            {"MESSAGE": "c", "SYSLOG_IDENTIFIER": "aa", "_PID": "2"},
            {"MESSAGE": "d", "SYSLOG_IDENTIFIER": "bb", "_PID": "3"},
        ]
        g = sj.regrouper(es)
        self.assertEqual([x["programme"] for x in g], ["aa", "bb", "zz"])
        self.assertIsNone(g[0]["premiere"])
        self.assertEqual(g[0]["nombre"], 2)


if __name__ == "__main__":
    unittest.main()
