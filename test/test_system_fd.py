#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les descripteurs ouverts par processus : l'arbre /proc est fabriqué, un
test ne dépend ni des processus ni des limites du poste où il tourne."""

import ast
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import system_fd as sf  # noqa: E402

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

LIGNE_LIMITES = (
    "Limit                     Soft Limit           Hard Limit"
    "           Units\n"
    "Max cpu time              unlimited            unlimited"
    "            seconds\n"
    "Max open files            {soft}{pad1}{hard}{pad2}files\n"
)


def limites(soft, hard):
    s = "unlimited" if soft is None else str(soft)
    h = "unlimited" if hard is None else str(hard)
    return LIGNE_LIMITES.format(
        soft=s, hard=h, pad1=" " * (21 - len(s)), pad2=" " * (21 - len(h))
    )


def stat(pid, comm, ppid, starttime):
    # Les champs 3 à 21 portent des zéros : seuls l'état, ppid et
    # starttime (22e champ) sont lus.
    milieu = " ".join(["0"] * 17)
    return "%d (%s) S %d %s %d 0 0\n" % (pid, comm, ppid, milieu, starttime)


def faux_proc(tmp, processus, file_nr=None, nr_open=None, mountinfo=""):
    """Fabrique <tmp>/<pid>/{stat,status,limits,fd/} pour chaque dict
    {pid, comm, uid, ppid, starttime, soft, hard, fds} ; fds est la liste
    des cibles de liens symboliques, lisible=False ferme fd/ (chmod 000)."""
    for p in processus:
        base = os.path.join(tmp, str(p["pid"]))
        os.makedirs(os.path.join(base, "fd"))
        with open(os.path.join(base, "stat"), "w") as fh:
            fh.write(
                stat(
                    p["pid"],
                    p.get("comm", "appli"),
                    p.get("ppid", 1),
                    p.get("starttime", 1000),
                )
            )
        with open(os.path.join(base, "status"), "w") as fh:
            uid = p.get("uid", 1000)
            fh.write("Name:\tappli\nUid:\t%d\t%d\t%d\t%d\n" % ((uid,) * 4))
        with open(os.path.join(base, "limits"), "w") as fh:
            fh.write(limites(p.get("soft", 1024), p.get("hard", 524288)))
        for i, cible in enumerate(p.get("fds", [])):
            os.symlink(cible, os.path.join(base, "fd", str(i + 3)))
        if not p.get("lisible", True):
            os.chmod(os.path.join(base, "fd"), 0)
    os.makedirs(os.path.join(tmp, "sys", "fs"), exist_ok=True)
    if file_nr:
        with open(os.path.join(tmp, "sys", "fs", "file-nr"), "w") as fh:
            fh.write(file_nr)
    if nr_open:
        with open(os.path.join(tmp, "sys", "fs", "nr_open"), "w") as fh:
            fh.write(nr_open)
    os.makedirs(os.path.join(tmp, "self"), exist_ok=True)
    with open(os.path.join(tmp, "self", "mountinfo"), "w") as fh:
        fh.write(mountinfo)
    return tmp


def remplir(n, cible="socket:[1]"):
    return [cible] * n


class TestFd(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        for racine, dirs, _ in os.walk(self.tmp):
            for d in dirs:
                try:
                    os.chmod(os.path.join(racine, d), 0o755)
                except OSError:
                    pass
        self._tmp.cleanup()

    def test_classify_each_kind(self):
        cas = [
            ("socket:[123]", ("socket", None)),
            ("pipe:[9]", ("pipe", None)),
            ("anon_inode:[eventfd]", ("anon", "eventfd")),
            ("anon_inode:sync_file", ("anon", "sync_file")),
            ("anon_inode:inotify", ("anon", "inotify")),
            ("/dmabuf:virtio", ("dmabuf", None)),
            ("/memfd:x (deleted)", ("memfd", None)),
            ("/dev/ptmx", ("terminal", None)),
            ("/dev/pts/3 (deleted)", ("terminal", None)),
            ("/dev/dri/renderD128", ("gpu", None)),
            ("/home/x/f", ("file", None)),
            ("/srv/exemple/f (deleted)", ("file", None)),
            ("inconnu", ("other", None)),
            ("", ("other", None)),
        ]
        for cible, attendu in cas:
            with self.subTest(cible=cible):
                self.assertEqual(sf.classer(cible), attendu)

    def test_stat_comm_with_parens(self):
        # Après « S 7 » viennent les champs 5 à 21, puis starttime (22e).
        texte = "42 (a) b) S 7 " + " ".join(["0"] * 17) + " 5555 0 0\n"
        r = sf.lire_stat(texte)
        self.assertEqual(r, {"comm": "a) b", "ppid": 7, "starttime": 5555})

    def test_limits_parsed(self):
        self.assertEqual(
            sf.lire_limites(limites(1024, 524288)),
            {"soft": 1024, "hard": 524288},
        )

    def test_unlimited_limit(self):
        self.assertEqual(
            sf.lire_limites(limites(None, None)),
            {"soft": None, "hard": None},
        )
        faux_proc(
            self.tmp,
            [
                {"pid": 10, "fds": remplir(5), "soft": None, "hard": None},
                {"pid": 11, "fds": remplir(3), "soft": 1024},
            ],
        )
        r = sf.lister(self.tmp)
        self.assertEqual([p["pid"] for p in r["processus"]], [11, 10])
        self.assertIsNone(r["processus"][-1]["pourcentage"])

    def test_percent_and_sort(self):
        faux_proc(
            self.tmp,
            [
                {"pid": 20, "fds": remplir(10)},
                {"pid": 21, "fds": remplir(900)},
            ],
        )
        r = sf.lister(self.tmp)
        self.assertEqual([p["pid"] for p in r["processus"]], [21, 20])
        self.assertEqual(r["processus"][0]["pourcentage"], 87.9)
        self.assertEqual(r["processus"][0]["ouverts"], 900)
        self.assertEqual(r["processus"][0]["nom"], "appli")
        self.assertEqual(r["processus"][0]["types"], {})

    def test_unreadable_fd_counted_not_listed(self):
        if os.geteuid() == 0:
            self.skipTest("root lit tout")
        faux_proc(
            self.tmp,
            [
                {"pid": 30, "fds": remplir(2), "lisible": False},
                {"pid": 31, "fds": remplir(2)},
            ],
        )
        r = sf.lister(self.tmp)
        self.assertEqual(r["illisibles"], 1)
        self.assertEqual([p["pid"] for p in r["processus"]], [31])

    def test_vanished_process_is_skipped(self):
        faux_proc(
            self.tmp,
            [{"pid": 40, "fds": remplir(2)}, {"pid": 41, "fds": remplir(2)}],
        )
        vrai = os.listdir

        def listdir(chemin="."):
            if str(chemin).endswith("/40/fd"):
                raise FileNotFoundError(chemin)
            return vrai(chemin)

        for psutil_ok in (True, False):
            with self.subTest(psutil_ok=psutil_ok):
                with mock.patch("os.listdir", listdir):
                    r = sf.lister(self.tmp, psutil_ok=psutil_ok)
                self.assertEqual([p["pid"] for p in r["processus"]], [41])
                self.assertEqual(r["illisibles"], 0)

    def test_uid_filter(self):
        faux_proc(
            self.tmp,
            [
                {"pid": 50, "uid": 1000, "fds": remplir(1)},
                {"pid": 51, "uid": 1001, "fds": remplir(1)},
            ],
        )
        r = sf.lister(self.tmp, uid=1001)
        self.assertEqual([p["pid"] for p in r["processus"]], [51])
        self.assertEqual(r["processus"][0]["uid"], 1001)
        self.assertEqual(len(sf.lister(self.tmp)["processus"]), 2)

    def test_hidepid_detected(self):
        base = (
            "26 1 0:23 / /proc rw,nosuid - proc proc rw,%s\n"
            "27 1 0:24 / /sys rw - sysfs sysfs rw\n"
        )
        for opt, attendu in (
            ("hidepid=2", True),
            ("hidepid=1", True),
            ("hidepid=invisible", True),
            ("hidepid=noaccess", True),
            ("hidepid=0", False),
            ("gid=5", False),
        ):
            with self.subTest(opt=opt):
                d = tempfile.mkdtemp(dir=self.tmp)
                faux_proc(d, [], mountinfo=base % opt)
                self.assertEqual(sf.hidepid(d), attendu)
        self.assertFalse(sf.hidepid(os.path.join(self.tmp, "absent")))

    def test_repartition_and_detail(self):
        faux_proc(
            self.tmp,
            [
                {
                    "pid": 60,
                    "fds": [
                        "socket:[1]",
                        "socket:[2]",
                        "pipe:[3]",
                        "anon_inode:[eventfd]",
                        "/home/x/f",
                    ],
                }
            ],
        )
        rep = sf.repartition(60, self.tmp)
        self.assertEqual(
            rep,
            {"socket": 2, "pipe": 1, "anon": 1, "anon:eventfd": 1, "file": 1},
        )
        p = sf.processus(60, self.tmp, detail=True)
        self.assertEqual(p["types"], rep)
        self.assertIsNone(sf.processus(999, self.tmp))

    def test_systeme(self):
        faux_proc(
            self.tmp,
            [],
            file_nr="2048\t0\t9223372036854775807\n",
            nr_open="1048576\n",
        )
        r = sf.lister(self.tmp)
        self.assertEqual(
            r["systeme"],
            {"alloues": 2048, "max": 9223372036854775807, "nr_open": 1048576},
        )

    @unittest.skipIf(psutil is None, "psutil absent")
    def test_psutil_and_proc_paths_agree(self):
        faux_proc(
            self.tmp,
            [
                {"pid": 70, "fds": remplir(7), "starttime": 4321},
                {"pid": 71, "fds": remplir(2), "soft": None, "hard": None},
            ],
        )
        avant = psutil.PROCFS_PATH
        cles = ("pid", "ouverts", "soft", "hard", "starttime")

        def vue(r):
            return [{k: p[k] for k in cles} for p in r["processus"]]

        a = sf.lister(self.tmp, psutil_ok=True)
        self.assertEqual(psutil.PROCFS_PATH, avant)
        b = sf.lister(self.tmp, psutil_ok=False)
        self.assertEqual(vue(a), vue(b))
        self.assertEqual(len(vue(a)), 2)
        self.assertEqual(psutil.PROCFS_PATH, avant)

    def _un_processus(self, fds=3):
        faux_proc(self.tmp, [{"pid": 80, "fds": remplir(fds)}])

    def test_broken_psutil_falls_back_to_listdir(self):
        """Une exception inattendue de psutil (API absente, import interne
        raté) ne sort pas de compter : le décompte passe par listdir."""

        class Casse:
            def __init__(self, pid):
                raise AttributeError("api absente")

        stub = types.ModuleType("psutil")
        stub.PROCFS_PATH = "/proc"
        stub.NoSuchProcess = type("NoSuchProcess", (Exception,), {})
        stub.AccessDenied = type("AccessDenied", (Exception,), {})
        stub._pslinux = types.SimpleNamespace(Process=Casse)
        self._un_processus(4)
        with mock.patch.dict(sys.modules, {"psutil": stub}):
            self.assertEqual(sf.compter(80, self.tmp), 4)
        self.assertEqual(stub.PROCFS_PATH, "/proc")

    def test_psutil_import_error_falls_back(self):
        stub = types.ModuleType("psutil")  # sans PROCFS_PATH ni _pslinux
        self._un_processus(2)
        with mock.patch.dict(sys.modules, {"psutil": stub}):
            self.assertEqual(sf.compter(80, self.tmp), 2)

    def test_compter_oserror_kinds(self):
        self._un_processus(2)
        for exc, attendu in (
            (PermissionError(), None),
            (OSError(24, "autre"), None),
        ):
            with mock.patch.object(sf.os, "listdir", side_effect=exc):
                self.assertIsNone(sf.compter(80, self.tmp, psutil_ok=False))
        for exc in (FileNotFoundError(), ProcessLookupError()):
            with mock.patch.object(sf.os, "listdir", side_effect=exc):
                with self.assertRaises(ProcessLookupError):
                    sf.compter(80, self.tmp, psutil_ok=False)

    def test_malformed_limits_mean_unknown(self):
        faux_proc(self.tmp, [{"pid": 81, "fds": remplir(2)}])
        with open(os.path.join(self.tmp, "81", "limits"), "w") as fh:
            fh.write("Max open files            abc                  xyz\n")
        p = sf.processus(81, self.tmp, psutil_ok=False)
        self.assertIsNone(p["soft"])
        self.assertIsNone(p["hard"])
        self.assertIsNone(p["pourcentage"])
        r = sf.lister(self.tmp, psutil_ok=False)
        self.assertEqual([x["pid"] for x in r["processus"]], [81])


class TestFdSudo(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name

    def lancer(self, retour=0, sortie="", erreur="", auth=0, exc=None):
        appels = []

        def faux(args, **kwargs):
            appels.append((args, kwargs))
            if args == ["sudo", "-v"]:
                if exc is not None and exc[0] == "auth":
                    raise exc[1]
                return subprocess.CompletedProcess(args, auth, None, None)
            if exc is not None and exc[0] == "lire":
                raise exc[1]
            return subprocess.CompletedProcess(args, retour, sortie, erreur)

        return faux, appels

    def test_sudo_code_parses_as_python38(self):
        ast.parse(sf.code_sudo(), feature_version=(3, 8))

    def test_sudo_code_is_small_and_standalone(self):
        code = sf.code_sudo()
        self.assertLess(len(code.encode()), 64 * 1024)
        self.assertNotIn("script.todo", code)
        self.assertNotIn("import psutil", code)

    def test_sudo_code_runs_isolated(self):
        faux_proc(
            self.tmp,
            [
                {"pid": 10, "fds": remplir(5), "soft": 10},
                {"pid": 11, "fds": remplir(2), "soft": None, "hard": None},
                {"pid": 12, "fds": remplir(1), "lisible": False},
            ],
            file_nr="1\t0\t99\n",
            nr_open="1048576\n",
        )
        res = subprocess.run(
            [sys.executable, "-I", "-", self.tmp],
            input=sf.code_sudo(),
            cwd=tempfile.gettempdir(),
            capture_output=True,
            text=True,
            check=True,
        )
        attendu = json.loads(json.dumps(sf.lister(self.tmp, psutil_ok=False)))
        self.assertEqual(json.loads(res.stdout), attendu)
        os.chmod(os.path.join(self.tmp, "12", "fd"), 0o755)

    def test_sudo_argv_uses_stdin(self):
        faux, appels = self.lancer(sortie=json.dumps(sf.lister(self.tmp)))
        lu = sf.lister_sudo(lancer=faux)
        self.assertTrue(lu["sudo"])
        self.assertEqual([a[0] for a in appels][0], ["sudo", "-v"])
        self.assertEqual(appels[0][1], {})
        args, kwargs = appels[1]
        self.assertEqual(args, ["sudo", "-n", "--", "python3", "-I", "-"])
        self.assertEqual(kwargs["input"], sf.code_sudo())
        self.assertEqual(kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(kwargs["timeout"], 30)
        self.assertEqual(len(appels), 2)

    def test_sudo_auth_refused_runs_nothing_else(self):
        faux, appels = self.lancer(auth=1)
        self.assertIsNone(sf.lister_sudo(lancer=faux))
        self.assertEqual(len(appels), 1)

    def test_sudo_auth_interrupted_or_missing_is_none(self):
        for exc in (KeyboardInterrupt(), FileNotFoundError("sudo")):
            faux, appels = self.lancer(exc=("auth", exc))
            self.assertIsNone(sf.lister_sudo(lancer=faux))
            self.assertEqual(len(appels), 1)

    def test_sudo_read_timeout_is_none(self):
        exc = subprocess.TimeoutExpired(["sudo"], 30)
        faux, _ = self.lancer(exc=("lire", exc))
        self.assertIsNone(sf.lister_sudo(lancer=faux))

    def test_sudo_proc_goes_through_argv(self):
        faux, appels = self.lancer(sortie=json.dumps(sf.lister(self.tmp)))
        sf.lister_sudo(self.tmp, lancer=faux)
        self.assertEqual(appels[1][0][-2:], ["-", self.tmp])

    def test_sudo_refused_returns_none(self):
        faux, _ = self.lancer(retour=1)
        self.assertIsNone(sf.lister_sudo(lancer=faux))

    def test_sudo_traceback_raises(self):
        faux, _ = self.lancer(retour=1, erreur="Traceback (most recent)\nX")
        # La trace est aussi réécrite sur stderr : captée, elle ne s'affiche
        # pas parmi les résultats des tests.
        with (
            mock.patch.object(sys, "stderr") as err,
            self.assertRaises(sf.ErreurSudo) as ctx,
        ):
            sf.lister_sudo(lancer=faux)
        self.assertIn("Traceback", ctx.exception.trace)
        err.write.assert_called_with("Traceback (most recent)\nX")

    def test_sudo_stderr_is_replayed_and_bad_json_is_none(self):
        faux, _ = self.lancer(sortie="pas du json", erreur="[sudo] mot")
        with mock.patch.object(sys, "stderr") as err:
            self.assertIsNone(sf.lister_sudo(lancer=faux))
        err.write.assert_called_with("[sudo] mot")


def cible(**kw):
    base = {
        "pid": 42,
        "nom": "appli",
        "uid": 1000,
        "ppid": 10,
        "starttime": 1000,
        "ouverts": 100,
        "soft": 1024,
        "hard": 524288,
    }
    base.update(kw)
    return base


class TestPrlimit(unittest.TestCase):
    NR = 1048576

    def plan(self, demande, nouvelle=None, uid=1000, **kw):
        return sf.plan_prlimit(cible(**kw), demande, nouvelle, self.NR, uid)

    def test_trend_slope_and_eta(self):
        r = sf.tendance([(0, 100), (60, 160), (120, 220)], 1024)
        self.assertAlmostEqual(r["pente_min"], 60.0)
        self.assertAlmostEqual(r["eta_s"], 804.0)

    def test_trend_flat_has_no_eta(self):
        r = sf.tendance([(0, 100), (60, 100), (120, 100)], 1024)
        self.assertEqual(r["pente_min"], 0.0)
        self.assertIsNone(r["eta_s"])
        r = sf.tendance([(0, 100)], 1024)
        self.assertEqual(r, {"pente_min": None, "eta_s": None})
        r = sf.tendance([(0, 100), (60, 160)], None)
        self.assertIsNone(r["eta_s"])

    def test_prlimit_soft_only_own_process_no_sudo(self):
        p = self.plan(4096)
        self.assertTrue(p["ok"])
        self.assertEqual(
            p["plan"], [["prlimit", "--pid", "42", "--nofile=4096:"]]
        )
        self.assertEqual(p["files"], {})
        self.assertIsNone(p["nix"])
        self.assertEqual(p["warnings"], [{"code": "lost-on-restart"}])

    def test_prlimit_raise_hard_needs_sudo(self):
        p = self.plan(4096, 600000)
        self.assertEqual(
            p["plan"],
            [["sudo", "--", "prlimit", "--pid", "42", "--nofile=4096:600000"]],
        )
        p = self.plan(4096, uid=0)
        self.assertEqual(p["plan"][0][:2], ["sudo", "--"])

    def test_prlimit_margin(self):
        p = self.plan(1000, ouverts=900)
        self.assertFalse(p["ok"])
        self.assertEqual(p["reason"], "below-margin")
        self.assertEqual(p["details"]["min"], 1125)
        self.assertEqual(p["plan"], [])
        p = self.plan(70, ouverts=10)
        self.assertEqual(p["details"]["min"], 74)

    def test_prlimit_refuses_pid1_kernel_thread_lower_other(self):
        self.assertEqual(self.plan(4096, pid=1)["reason"], "pid-1")
        self.assertEqual(self.plan(4096, ppid=2)["reason"], "kernel-thread")
        self.assertEqual(
            self.plan(4096, ouverts=None)["reason"], "unknown-open"
        )
        self.assertEqual(self.plan(4096, 2048)["reason"], "soft-above-hard")
        p = self.plan(self.NR + 1, None, hard=None)
        self.assertEqual(p["reason"], "above-nr-open")
        self.assertEqual(p["details"]["max"], self.NR)
        p = self.plan(2000, uid=0, soft=4096)
        self.assertEqual(p["reason"], "lower-other-account")
        p = self.plan(4096, 1000000, uid=0, hard=2000000)
        self.assertEqual(p["reason"], "lower-other-account")
        self.assertEqual(p["details"]["pid"], 42)

    def test_prlimit_lower_hard_warns(self):
        p = self.plan(4096, 100000)
        self.assertTrue(p["ok"])
        codes = [w["code"] for w in p["warnings"]]
        self.assertIn("lower-hard", codes)
        self.assertNotIn("sudo", p["plan"][0])
        p = sf.plan_prlimit(cible(hard=None), 1100000, None, 2 * self.NR, 1000)
        self.assertNotIn("lower-hard", [w["code"] for w in p["warnings"]])
        self.assertIn("above-1m", [w["code"] for w in p["warnings"]])
        p = self.plan(4096, 100000, hard=None)
        self.assertIn("lower-hard", [w["code"] for w in p["warnings"]])

    def test_same_process_detects_reuse(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp))
        faux_proc(tmp, [{"pid": 42, "comm": "appli", "starttime": 1000}])
        c = cible()
        self.assertTrue(sf.meme_processus(c, tmp))
        faux_proc(tmp, [{"pid": 43, "comm": "demon", "starttime": 1000}])
        self.assertFalse(sf.meme_processus(cible(pid=43), tmp))
        with open(os.path.join(tmp, "42", "stat"), "w") as fh:
            fh.write(stat(42, "appli", 1, 2000))
        self.assertFalse(sf.meme_processus(c, tmp))
        self.assertFalse(sf.meme_processus(cible(pid=99), tmp))


if __name__ == "__main__":
    unittest.main()
