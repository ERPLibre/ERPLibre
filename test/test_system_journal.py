#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le journal systemd : aucune commande ne tourne, les sorties de
journalctl sont fabriquées."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime

sys.argv = ["todo.py"]
from script.todo import system_journal as sj  # noqa: E402
from script.todo import system_watch  # noqa: E402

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

    def test_argv_whole_order(self):
        p = params(
            portee="kernel",
            periode="range",
            debut="2026-03-04 08:00:00",
            fin="2026-03-04 09:00:00",
            priorite="err",
            recherche="libre",
            motif="x.y",
        )
        self.assertEqual(
            sj.argv(p, True),
            [
                "journalctl",
                "_TRANSPORT=kernel",
                "--since=2026-03-04 08:00:00",
                "--until=2026-03-04 09:00:00",
                "-p",
                "err",
                "-o",
                "json",
                "--grep=x.y",
                "--case-sensitive=no",
                "--no-pager",
                "-q",
            ],
        )
        self.assertEqual(
            sj.argv(params(portee="user", periode="prev-boot"), True),
            [
                "journalctl",
                "--user",
                "-b",
                "-1",
                "-o",
                "short-iso",
                "-n",
                "50",
                "--no-pager",
                "-q",
            ],
        )
        self.assertEqual(
            sj.argv(params(recherche="app", app="appli"), False),
            [
                "journalctl",
                "--since=-1h",
                "-o",
                "json",
                "SYSLOG_IDENTIFIER=appli",
                "--no-pager",
                "-q",
            ],
        )

    def test_argv_refuses_a_missing_start_or_program(self):
        # Sans ce refus, « --since=None » ou « SYSLOG_IDENTIFIER=None »
        # partirait à journalctl.
        for p in (
            params(periode="range", debut=None),
            params(periode="range", debut=""),
            params(recherche="app", app=None),
            params(recherche="app", app=""),
        ):
            with self.subTest(p=p):
                with self.assertRaises(ValueError):
                    sj.argv(p, True)
                with self.assertRaises(ValueError):
                    sj.argv_lisible(p)


class TestDates(unittest.TestCase):
    def test_read_date_formats(self):
        now = datetime(2026, 5, 6, 9, 0)
        self.assertEqual(sj.lire_date("2026-01-02 03:04", now), "2026-01-02 03:04:00")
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
            sj.grep_disponible(faux(1, "Compiled without pattern matching support"))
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

    def test_rights_probe_only_the_chosen_scope(self):
        for portee, attendu in (
            ("system", ("journalctl", "-n1", "--no-pager")),
            ("user", ("journalctl", "--user", "-q", "-n1", "--no-pager")),
            (
                "kernel",
                ("journalctl", "_TRANSPORT=kernel", "-n1", "--no-pager"),
            ),
        ):
            with self.subTest(portee=portee):
                seen = []
                res = sj.droits(faux(0, seen=seen), portee=portee)
                self.assertEqual(res, {portee: True})
                self.assertEqual([tuple(c) for c, _ in seen], [attendu])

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
                "SYSLOG_IDENTIFIER": system_watch.IDENT,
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
        es = [{"MESSAGE": "The kernel OOM killer killed some processes in this unit."}]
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

    def test_group_min_and_max_out_of_order(self):
        es = [
            {"MESSAGE": "a", "_PID": "1", "__REALTIME_TIMESTAMP": str(ts)}
            for ts in (5000, 1000, 9000, 3000)
        ]
        g = sj.regrouper(es)
        self.assertEqual(g[0]["premiere"], 1000)
        self.assertEqual(g[0]["derniere"], 9000)

    def test_group_first_timestamp_missing(self):
        es = [
            {"MESSAGE": "a", "_PID": "1"},
            {"MESSAGE": "b", "_PID": "1", "__REALTIME_TIMESTAMP": "7"},
            {"MESSAGE": "c", "_PID": "1", "__REALTIME_TIMESTAMP": "x"},
        ]
        g = sj.regrouper(es)
        self.assertEqual((g[0]["premiere"], g[0]["derniere"]), (7, 7))

    def test_group_example_is_always_text(self):
        # regrouper peut recevoir des entrées que `entrees` n'a pas
        # normalisées : MESSAGE absent, null ou en octets.
        for message, attendu in (
            ({}, ""),
            ({"MESSAGE": None}, ""),
            ({"MESSAGE": [104, 105]}, "hi"),
            ({"MESSAGE": 12}, "12"),
        ):
            with self.subTest(message=message):
                g = sj.regrouper([dict(message, _PID="1")])
                self.assertEqual(g[0]["exemple"], attendu)


def etat_p(**kw):
    e = {
        "dossier": False,
        "storage": None,
        "storage_source": None,
        "boots": 1,
        "usage": 1000,
        "libre": 10**12,
        "taille_fs": 10**12,
        "max_defaut": 4 * 2**30,
        "max_use": None,
        "nix": False,
        "racine": "/nonexistent-racine",
    }
    e.update(kw)
    return e


def plan_p(etat, **kw):
    kw.setdefault("dossier_tmp", "/srv/exemple/tmp")
    kw.setdefault("stamp", "S")
    return sj.plan_persistance(etat, **kw)


STORAGE = ["sudo", "install", "-D", "-m", "0644"]
FIN = [
    ["sudo", "systemctl", "restart", "systemd-journald"],
    ["sudo", "journalctl", "--flush"],
]


class TestPersistance(unittest.TestCase):
    def test_state_auto_with_dir_is_persistent(self):
        self.assertTrue(sj.persistant(etat_p(storage="auto", dossier=True)))
        self.assertTrue(sj.persistant(etat_p(dossier=True)))
        self.assertTrue(sj.persistant(etat_p(storage="persistent")))
        self.assertFalse(sj.persistant(etat_p(storage="auto")))
        self.assertFalse(sj.persistant(etat_p(storage="volatile", dossier=True)))

    def test_plan_volatile_writes_storage_dropin_and_restarts(self):
        r = plan_p(etat_p(storage="volatile"))
        self.assertTrue(r["ok"])
        dest = [c[-1] for c in r["plan"] if c[:5] == STORAGE]
        self.assertEqual(dest, [sj.DROPIN_STORAGE, sj.DROPIN_TAILLE])
        self.assertIn("[Journal]\nStorage=persistent\n", r["files"].values())
        self.assertEqual(r["plan"][-2:], FIN)

    def test_plan_auto_mkdir_tmpfiles_flush(self):
        r = plan_p(etat_p(storage="auto"))
        self.assertEqual(r["plan"][0], ["sudo", "mkdir", "-p", "/var/log/journal"])
        self.assertEqual(
            r["plan"][1],
            [
                "sudo",
                "systemd-tmpfiles",
                "--create",
                "--prefix",
                "/var/log/journal",
            ],
        )
        self.assertEqual(r["plan"][-2:], FIN)
        self.assertNotIn("Storage=persistent", "".join(r["files"].values()))

    def test_already_persistent_only_size_restart_and_flush(self):
        r = plan_p(etat_p(storage="auto", dossier=True))
        self.assertEqual(
            [c[0:2] for c in r["plan"]],
            [
                ["sudo", "install"],
                ["sudo", "systemctl"],
                ["sudo", "journalctl"],
            ],
        )
        self.assertEqual(r["plan"][-2:], FIN)
        self.assertEqual([w["code"] for w in r["warnings"]], ["already-persistent"])

    def test_size_cap_plan_restarts_journald(self):
        # journald ne lit ses drop-ins qu'au démarrage : un plafond seul
        # sans redémarrage ne s'applique pas.
        r = plan_p(etat_p(storage="persistent", dossier=True))
        self.assertEqual(r["plan"][-2:], FIN)

    def test_plan_size_dropin_500M_default(self):
        r = plan_p(etat_p(storage="volatile"))
        self.assertEqual(r["plan"][-2:], FIN)
        r = plan_p(etat_p(storage="volatile"))
        self.assertIn("[Journal]\nSystemMaxUse=500M\n", r["files"].values())
        r = plan_p(etat_p(storage="volatile"), max_use="2G")
        self.assertIn("[Journal]\nSystemMaxUse=2G\n", r["files"].values())

    def test_low_space_warns(self):
        r = plan_p(etat_p(libre=1000 * 2**20), max_use="500M")
        self.assertEqual([w["code"] for w in r["warnings"]], ["low-space"])
        r = plan_p(etat_p(libre=2000 * 2**20), max_use="500M")
        self.assertEqual(r["warnings"], [])

    def test_warning_order(self):
        r = plan_p(etat_p(dossier=True, libre=1))
        self.assertEqual(
            [w["code"] for w in r["warnings"]],
            ["already-persistent", "low-space"],
        )

    def test_unknown_free_space_warns(self):
        r = plan_p(etat_p(libre=None))
        self.assertEqual([w["code"] for w in r["warnings"]], ["space-unknown"])

    def test_a_later_dropin_overrides_the_erplibre_ones(self):
        conf = "/srv/exemple/etc/systemd/journald.conf.d/"
        apres = conf + "zz-local.conf"
        e = etat_p(
            storage="volatile",
            storage_setters=[{"path": apres, "value": "volatile"}],
            max_use_setters=[
                {"path": conf + "10-avant.conf", "value": "1G"},
                {"path": apres, "value": "2G"},
            ],
        )
        r = plan_p(e)
        self.assertEqual(
            [w for w in r["warnings"] if w["code"] == "overridden"],
            [
                {"code": "overridden", "key": "Storage", "path": apres},
                {"code": "overridden", "key": "SystemMaxUse", "path": apres},
            ],
        )

    def test_earlier_files_do_not_override(self):
        # Le fichier principal, un drop-in trié avant, et les drop-ins
        # d'ERPLibre eux-mêmes s'appliquent avant ou à la place des siens.
        conf = "/srv/exemple/etc/systemd/journald.conf.d/"
        e = etat_p(
            storage="volatile",
            storage_setters=[
                {
                    "path": "/srv/exemple/etc/systemd/journald.conf",
                    "value": "x",
                },
                {"path": conf + "10-avant.conf", "value": "volatile"},
            ],
            max_use_setters=[
                {"path": conf + "erplibre-size.conf", "value": "500M"},
            ],
        )
        self.assertEqual(plan_p(e)["warnings"], [])

    def test_storage_override_counts_only_when_storage_is_written(self):
        # Storage déjà auto : le plan n'écrit pas de drop-in Storage, un
        # fichier postérieur qui le fixe ne masque donc rien.
        apres = "/srv/exemple/run/systemd/journald.conf.d/zz.conf"
        e = etat_p(
            storage="auto",
            storage_setters=[{"path": apres, "value": "auto"}],
        )
        self.assertEqual(plan_p(e)["warnings"], [])
        e = etat_p(
            nix=True,
            storage="volatile",
            storage_setters=[{"path": apres, "value": "volatile"}],
            max_use_setters=[{"path": apres, "value": "1G"}],
        )
        self.assertEqual(plan_p(e)["warnings"], [])

    def test_warning_order_with_override(self):
        apres = "/srv/exemple/etc/systemd/journald.conf.d/zz.conf"
        r = plan_p(
            etat_p(
                dossier=True,
                libre=None,
                max_use_setters=[{"path": apres, "value": "1G"}],
            )
        )
        self.assertEqual(
            [w["code"] for w in r["warnings"]],
            ["already-persistent", "space-unknown", "overridden"],
        )

    def test_temporary_folder_and_stamp_are_required(self):
        # Le fichier temporaire est relu par « sudo install » : son dossier
        # vient toujours de l'appelant, jamais du /tmp partagé.
        with self.assertRaises(TypeError):
            sj.plan_persistance(etat_p(storage="volatile"))
        with self.assertRaises(TypeError):
            sj.plan_persistance(etat_p(), "500M", dossier_tmp="/srv/exemple")
        r = sj.plan_persistance(
            etat_p(storage="volatile"),
            "500M",
            dossier_tmp="/srv/exemple/tmp",
            stamp="S",
        )
        for chemin in r["files"]:
            self.assertTrue(chemin.startswith("/srv/exemple/tmp/"), chemin)

    def test_plans_never_share_the_restart_command(self):
        # La commande de redémarrage est copiée : muter un plan rendu ne
        # change pas la constante du module.
        avant = list(sj._RESTART)
        r = plan_p(etat_p(storage="volatile"))
        self.assertIsNot(r["plan"][-2], sj._RESTART)
        r["plan"][-2].append("--muté")
        self.assertEqual(sj._RESTART, avant)
        with tempfile.TemporaryDirectory() as d:
            chemin = os.path.join(d, sj.DROPIN_TAILLE.lstrip("/"))
            os.makedirs(os.path.dirname(chemin))
            open(chemin, "w").close()
            r = sj.plan_annuler_persistance(etat_p(racine=d))
        r["plan"][-1].append("--muté")
        self.assertEqual(sj._RESTART, avant)

    def test_bad_size_refused(self):
        for bad in ("500", "5x", "", "1.5G", "M", "-1M"):
            r = plan_p(etat_p(nix=True), max_use=bad)
            self.assertFalse(r["ok"], bad)
            self.assertEqual(r["reason"], "bad-size")
            self.assertEqual(r["plan"], [])

    def test_revert_plan(self):
        with tempfile.TemporaryDirectory() as d:
            e = etat_p(racine=d)
            r = sj.plan_annuler_persistance(e)
            self.assertTrue(r["ok"])
            self.assertIsNone(r["reason"])
            self.assertEqual(r["plan"], [])
            for dest in (sj.DROPIN_STORAGE, sj.DROPIN_TAILLE):
                chemin = os.path.join(d, dest.lstrip("/"))
                os.makedirs(os.path.dirname(chemin), exist_ok=True)
                open(chemin, "w").close()
            r = sj.plan_annuler_persistance(e)
            self.assertEqual(
                r["plan"],
                [
                    ["sudo", "rm", "-f", sj.DROPIN_STORAGE],
                    ["sudo", "rm", "-f", sj.DROPIN_TAILLE],
                    ["sudo", "systemctl", "restart", "systemd-journald"],
                ],
            )

    def test_nixos_snippet(self):
        r = plan_p(etat_p(nix=True))
        self.assertTrue(r["ok"])
        self.assertEqual(r["reason"], "nixos")
        self.assertEqual(r["plan"], [])
        self.assertEqual(
            r["nix"],
            'services.journald.storage = "persistent";\n'
            'services.journald.extraConfig = "SystemMaxUse=500M";',
        )
        r = sj.plan_annuler_persistance(etat_p(nix=True))
        self.assertEqual(r["reason"], "nixos")
        self.assertIn("services.journald", r["nix"])

    def test_disk_usage_parse(self):
        f = sj._octets_usage
        self.assertEqual(
            f("Archived and active journals take up 1.2G in the file system."),
            int(1.2 * 2**30),
        )
        self.assertEqual(f("take up 512B in"), 512)
        self.assertEqual(f("take up 8.0K in"), 8192)
        self.assertEqual(f("take up 3M in"), 3 * 2**20)
        self.assertEqual(f("take up 2T in"), 2 * 2**40)
        self.assertIsNone(f("garbage"))
        self.assertIsNone(f(""))

    def test_etat_persistance_probes_never_raise(self):
        def boom(*a, **k):
            raise OSError("no journalctl")

        with tempfile.TemporaryDirectory() as d:
            e = sj.etat_persistance(d, lancer=boom)
        self.assertIsNone(e["boots"])
        self.assertIsNone(e["usage"])
        self.assertFalse(e["dossier"])
        self.assertIsNone(e["max_use"])
        self.assertEqual(e["racine"], d)

    def test_list_boots_argv_and_header_skipping(self):
        # --no-legend n'existe plus dans toutes les versions de journalctl :
        # seule une ligne qui commence par un IDX entier compte un boot.
        vus = []

        def faux(cmd, **k):
            vus.append(cmd)
            if "--list-boots" in cmd:
                out = (
                    "IDX BOOT ID FIRST ENTRY LAST ENTRY\n"
                    " -1 aa Mon 2026-03-02 08:00:00 EST Mon\n"
                    "  0 bb Tue 2026-03-03 08:00:00 EST Tue\n"
                    "\n"
                )
            else:
                out = ""
            return subprocess.CompletedProcess(cmd, 0, out, "")

        with tempfile.TemporaryDirectory() as d:
            e = sj.etat_persistance(d, lancer=faux)
        self.assertIn(["journalctl", "--no-pager", "-q", "--list-boots"], vus)
        self.assertFalse([c for c in vus if "--no-legend" in c])
        self.assertEqual(e["boots"], 2)

    def test_etat_persistance_reads_probes(self):
        def faux(cmd, **k):
            self.assertEqual(k["env"]["LC_ALL"], "C")
            self.assertEqual(k["timeout"], 5)
            if "--list-boots" in cmd:
                out = "0 aa Mon\n-1 bb Sun\n"
            else:
                out = "Archived and active journals take up 8.0K in the file system.\n"
            return subprocess.CompletedProcess(cmd, 0, out, "")

        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "var/log/journal"))
            conf = os.path.join(d, "etc/systemd/journald.conf.d")
            os.makedirs(conf)
            with open(os.path.join(conf, "a.conf"), "w") as f:
                f.write("[Journal]\nSystemMaxUse=1G\nStorage=volatile\n")
            e = sj.etat_persistance(d, lancer=faux)
        self.assertTrue(e["dossier"])
        self.assertEqual(e["boots"], 2)
        self.assertEqual(e["usage"], 8192)
        self.assertEqual(e["max_use"], "1G")
        self.assertEqual(e["storage"], "volatile")
        self.assertTrue(e["storage_source"].endswith("a.conf"))
        self.assertEqual([s["value"] for s in e["storage_setters"]], ["volatile"])
        self.assertEqual([s["value"] for s in e["max_use_setters"]], ["1G"])
        self.assertLessEqual(e["max_defaut"], 4 * 2**30)
        self.assertGreater(e["libre"], 0)


if __name__ == "__main__":
    unittest.main()
