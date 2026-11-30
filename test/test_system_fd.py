#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les descripteurs ouverts par processus : l'arbre /proc est fabriqué, un
test ne dépend ni des processus ni des limites du poste où il tourne."""

import ast
import hashlib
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

    def test_refused_stat_is_unreadable_not_gone(self):
        # hidepid=1 laisse voir les numéros des autres comptes mais refuse
        # leur stat : un tel processus est illisible, et compté.
        if os.geteuid() == 0:
            self.skipTest("root lit tout")
        faux_proc(
            self.tmp,
            [{"pid": 82, "fds": remplir(2)}, {"pid": 83, "fds": remplir(2)}],
        )
        os.chmod(os.path.join(self.tmp, "82", "stat"), 0)
        p = sf.processus(82, self.tmp, psutil_ok=False)
        self.assertIsNotNone(p)
        self.assertFalse(p["lisible"])
        self.assertIsNone(p["ouverts"])
        self.assertEqual(p["uid"], os.getuid())
        for uid in (None, os.getuid()):
            with self.subTest(uid=uid):
                r = sf.lister(self.tmp, uid=uid, psutil_ok=False)
                self.assertEqual([x["pid"] for x in r["processus"]], [83])
                self.assertEqual(r["illisibles"], 1)
        r = sf.lister(self.tmp, uid=os.getuid() + 1, psutil_ok=False)
        self.assertEqual(r["illisibles"], 0)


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

    def test_sudo_child_interrupted_is_none_not_crash(self):
        # Un Ctrl-C qui n'atteint que le programme root sort en -2 ou 130,
        # ou laisse sa trace KeyboardInterrupt : c'est un abandon, pas un
        # plantage.
        trace = "Traceback (most recent call last):\n...\nKeyboardInterrupt\n"
        for retour, erreur in (
            (-2, trace),
            (130, trace),
            (1, trace),
            (-2, ""),
            (130, ""),
        ):
            with self.subTest(retour=retour, erreur=erreur):
                faux, _ = self.lancer(retour=retour, erreur=erreur)
                with mock.patch.object(sys, "stderr"):
                    self.assertIsNone(sf.lister_sudo(lancer=faux))

    def test_sudo_traceback_raises(self):
        faux, _ = self.lancer(retour=1, erreur="Traceback (most recent)\nX")
        # La trace remonte dans l'exception, que le menu affiche par
        # affichable() ; rien n'est écrit tel quel sur stderr.
        with (
            mock.patch.object(sys, "stderr") as err,
            self.assertRaises(sf.ErreurSudo) as ctx,
        ):
            sf.lister_sudo(lancer=faux)
        self.assertIn("Traceback", ctx.exception.trace)
        err.write.assert_not_called()

    def test_sudo_syntax_error_raises(self):
        # Une SyntaxError du programme n'imprime pas « Traceback ».
        for erreur in (
            '  File "<stdin>", line 3\n    x =\n       ^\n',
            "SyntaxError: invalid syntax\n",
        ):
            faux, _ = self.lancer(retour=1, erreur=erreur)
            with (
                self.subTest(erreur=erreur),
                mock.patch.object(sys, "stderr"),
                self.assertRaises(sf.ErreurSudo),
            ):
                sf.lister_sudo(lancer=faux)

    def test_sudo_undecodable_output_is_none(self):
        exc = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
        faux, _ = self.lancer(exc=("lire", exc))
        self.assertIsNone(sf.lister_sudo(lancer=faux))

    def test_docstring_names_every_copied_function(self):
        copiees = [
            n.name
            for n in ast.parse(sf.code_sudo()).body
            if isinstance(n, ast.FunctionDef)
        ]
        self.assertIn("lister", copiees)
        manquantes = [n for n in copiees if n not in sf.__doc__]
        self.assertEqual(manquantes, [])

    def test_sudo_stderr_is_never_written_and_bad_json_is_none(self):
        faux, _ = self.lancer(sortie="pas du json", erreur="[sudo] mot")
        with mock.patch.object(sys, "stderr") as err:
            self.assertIsNone(sf.lister_sudo(lancer=faux))
        err.write.assert_not_called()

    def test_sudo_goes_through_the_common_flow(self):
        with mock.patch.object(
            sf.system_sudo, "programme_root", return_value=(None, None)
        ) as commun:
            self.assertIsNone(sf.lister_sudo(self.tmp))
        commun.assert_called_once()
        self.assertEqual(commun.call_args.args[:2], (sf.code_sudo(), [self.tmp]))

    def test_sudo_interrupted_child_writes_nothing(self):
        trace = "Traceback (most recent call last):\n...\nKeyboardInterrupt\n"
        faux, _ = self.lancer(retour=130, erreur=trace)
        with mock.patch.object(sys, "stderr") as err:
            self.assertIsNone(sf.lister_sudo(lancer=faux))
        err.write.assert_not_called()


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
        self.assertEqual(p["plan"], [["prlimit", "--pid", "42", "--nofile=4096:"]])
        self.assertEqual(p["files"], {})
        self.assertIsNone(p["nix"])
        self.assertEqual(p["warnings"], [{"code": "lost-on-restart"}])

    def test_prlimit_raise_hard_needs_sudo(self):
        p = self.plan(4096, 600000)
        self.assertEqual(
            p["plan"],
            [["sudo", "--", "prlimit", "--pid", "42", "--nofile=4096:600000"]],
        )
        p = self.plan(4096, uid=1001)
        self.assertEqual(p["plan"][0][:2], ["sudo", "--"])

    def test_prlimit_as_root_has_no_sudo(self):
        for demande, nouvelle in ((4096, None), (4096, 600000)):
            with self.subTest(nouvelle=nouvelle):
                p = self.plan(demande, nouvelle, uid=0)
                self.assertTrue(p["ok"])
                self.assertEqual(p["plan"][0][0], "prlimit")
        p = self.plan(2000, uid=0, soft=4096)
        self.assertEqual(p["reason"], "lower-other-account")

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
        self.assertEqual(self.plan(4096, ouverts=None)["reason"], "unknown-open")
        self.assertEqual(self.plan(4096, 2048)["reason"], "soft-above-hard")
        p = self.plan(self.NR + 1, None, hard=None)
        self.assertEqual(p["reason"], "above-nr-open")
        self.assertEqual(p["details"]["max"], self.NR)
        p = self.plan(2000, uid=0, soft=4096)
        self.assertEqual(p["reason"], "lower-other-account")
        p = self.plan(4096, 1000000, uid=0, hard=2000000)
        self.assertEqual(p["reason"], "lower-other-account")
        self.assertEqual(p["details"]["pid"], 42)

    def test_soft_suggeree_bornee(self):
        # Le double de la soft, sous la hard et nr_open.
        self.assertEqual(sf.soft_suggeree(960, 1000, 4096, self.NR), 2000)
        # La hard, puis nr_open, bornent le double.
        self.assertEqual(sf.soft_suggeree(960, 1000, 1500, self.NR), 1500)
        self.assertEqual(sf.soft_suggeree(960, 1000, None, 1300), 1300)
        # Sous la marge : aucune valeur possible sans élever la hard.
        self.assertIsNone(sf.soft_suggeree(97, 100, 100, self.NR))
        self.assertIsNone(sf.soft_suggeree(96, 100, 150, self.NR))
        self.assertIsNone(sf.soft_suggeree(960, 1000, None, 1100))
        # Un double sous la marge se relève à la marge.
        self.assertEqual(sf.soft_suggeree(40, 50, None, self.NR), 104)

    def test_soft_suggeree_acceptee_par_plan_prlimit(self):
        """Toute valeur suggérée passe plan_prlimit sans sudo, sur le
        processus du compte, hard laissée en place."""
        for ouverts in (0, 10, 97, 500, 960, 4000, 900000):
            for soft in (50, 100, 1000, 1024, 4096, 1048576):
                for hard in (None, 100, 1500, 4096, 524288, 2 * self.NR):
                    if hard is not None and soft > hard:
                        continue
                    for nr in (1300, self.NR):
                        s = sf.soft_suggeree(ouverts, soft, hard, nr)
                        if s is None:
                            continue
                        c = cible(ouverts=ouverts, soft=soft, hard=hard)
                        p = sf.plan_prlimit(c, s, None, nr, 1000)
                        self.assertTrue(p["ok"], (ouverts, soft, hard, nr))
                        self.assertEqual(p["plan"][0][0], "prlimit")
                        self.assertGreater(s, soft)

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


def etat_s(**kw):
    e = {
        "soft": 1024,
        "hard": 524288,
        "manager_hard": 524288,
        "setters": [],
        "sessions": 1,
        "linger": False,
        "nix": False,
        "racine": "/nonexistent-racine",
        "home": "/home/exemple",
    }
    e.update(kw)
    return e


class TestSession(unittest.TestCase):
    def plan(self, s=65536, h=524288, **kw):
        return sf.plan_session(etat_s(**kw), s, h, "/tmp/t", "S1")

    def codes(self, p):
        return [w["code"] for w in p["warnings"]]

    def test_session_plan_writes_dropin(self):
        p = self.plan(2048, 1048576, manager_hard=None)
        self.assertTrue(p["ok"])
        tmp = "/tmp/t/99-erplibre-nofile.conf"
        self.assertEqual(
            p["files"], {tmp: "[Manager]\nDefaultLimitNOFILE=2048:1048576\n"}
        )
        self.assertEqual(
            p["plan"][-1],
            ["sudo", "install", "-D", "-m", "0644", tmp, sf.DROPIN_SESSION],
        )
        self.assertEqual(
            p["details"]["revert"], [["sudo", "rm", "-f", sf.DROPIN_SESSION]]
        )
        self.assertEqual(self.codes(p)[-1], "relogin")
        self.assertEqual(
            sf.plan_recharger(), [["systemctl", "--user", "daemon-reload"]]
        )

    def test_session_revert_restores_backup(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp))
        os.makedirs(os.path.dirname(tmp + sf.DROPIN_SESSION))
        open(tmp + sf.DROPIN_SESSION, "w").close()
        p = self.plan(racine=tmp)
        self.assertEqual(p["plan"][0][:3], ["sudo", "cp", "-a"])
        self.assertEqual(
            p["details"]["revert"][1],
            ["sudo", "mv", sf.DROPIN_SESSION + ".bak-S1", sf.DROPIN_SESSION],
        )

    def test_session_floor_and_manager_hard(self):
        p = self.plan(512, 8192)
        self.assertEqual(p["reason"], "below-floor")
        p = self.plan(2048, 1048576, manager_hard=524288)
        self.assertEqual(p["reason"], "above-manager-hard")
        self.assertEqual(p["details"]["max"], 524288)
        self.assertEqual(self.plan(8192, 4096)["reason"], "soft-above-hard")
        self.assertTrue(self.plan(2048, 1048576, manager_hard=None)["ok"])

    def test_session_without_user_manager_is_refused(self):
        # Ni systemctl --user ni processus « systemd --user » : rien ne
        # lirait un drop-in de user.conf.d.
        p = self.plan(2048, 8192, lecture_ok=False, manager_hard=None)
        self.assertFalse(p["ok"])
        self.assertEqual(p["reason"], "no-user-manager")
        self.assertEqual(p["plan"], [])
        self.assertTrue(
            self.plan(2048, 8192, lecture_ok=False, manager_hard=524288)["ok"]
        )
        self.assertTrue(self.plan(2048, 8192, lecture_ok=True, manager_hard=None)["ok"])

    def test_session_missing_value_is_bad_value(self):
        for s, h in ((None, 8192), (2048, None), (None, None)):
            with self.subTest(soft=s, hard=h):
                p = self.plan(s, h)
                self.assertFalse(p["ok"])
                self.assertEqual(p["reason"], "bad-value")
                self.assertEqual(p["plan"], [])

    def test_session_unknown_manager_and_linger_warn(self):
        p = self.plan(2048, 8192)
        self.assertNotIn("manager-unknown", self.codes(p))
        self.assertNotIn("linger", self.codes(p))
        p = self.plan(2048, 8192, manager_hard=None)
        self.assertIn("manager-unknown", self.codes(p))
        p = self.plan(2048, 8192, linger=True)
        self.assertIn("linger", self.codes(p))
        self.assertEqual(self.codes(p)[-1], "relogin")

    def test_session_lowering_warns_not_refuses(self):
        p = self.plan(1024, 65536, soft=2048, hard=524288)
        self.assertTrue(p["ok"])
        self.assertIn("lower-session", self.codes(p))
        p = self.plan(4096, 524288, soft=2048, hard=None)
        self.assertIn("lower-session", self.codes(p))
        p = self.plan(4096, 524288, soft=2048, hard=524288)
        self.assertNotIn("lower-session", self.codes(p))

    def test_session_unknown_current_replaces_lower(self):
        p = self.plan(1024, 65536, soft=None, hard=None, lecture_ok=False)
        self.assertIn("unknown-current", self.codes(p))
        self.assertNotIn("lower-session", self.codes(p))
        p = self.plan(1024, 65536, soft=None, hard=None, lecture_ok=True)
        self.assertIn("lower-session", self.codes(p))
        self.assertNotIn("unknown-current", self.codes(p))

    def test_session_warning_order(self):
        p = self.plan(
            100000,
            524288,
            soft=1024,
            sessions=2,
            setters=[{"path": "/etc/systemd/user.conf.d/zz.conf", "value": "1"}],
        )
        self.assertEqual(
            self.codes(p),
            [
                "select-soft",
                "big-soft",
                "overridden",
                "open-sessions",
                "relogin",
            ],
        )

    def test_session_overridden_by_later_file(self):
        z = "/etc/systemd/user.conf.d/zz.conf"
        a = "/etc/systemd/user.conf.d/10-a.conf"
        p = self.plan(setters=[{"path": a, "value": "1"}])
        self.assertNotIn("overridden", self.codes(p))
        p = self.plan(setters=[{"path": a, "value": "1"}, {"path": z, "value": "2"}])
        w = [w for w in p["warnings"] if w["code"] == "overridden"][0]
        self.assertEqual(w["path"], z)
        mine = "/etc/systemd/user.conf.d/99-erplibre-nofile.conf"
        p = self.plan(setters=[{"path": mine, "value": "1"}])
        self.assertNotIn("overridden", self.codes(p))

    def test_session_overridden_by_user_config(self):
        u = "/home/exemple/.config/systemd/user.conf"
        p = self.plan(setters=[{"path": u, "value": "1"}])
        w = [w for w in p["warnings"] if w["code"] == "overridden"][0]
        self.assertEqual(w["path"], u)

    def test_session_nixos_snippet(self):
        p = self.plan(2048, 524288, nix=True)
        self.assertEqual(p["reason"], "nixos")
        self.assertEqual(p["plan"], [])
        self.assertEqual(
            p["nix"],
            'systemd.user.extraConfig = "DefaultLimitNOFILE=2048:524288";',
        )

    def test_in_force(self):
        e = etat_s(soft=2048, hard=4096)
        self.assertTrue(sf.en_vigueur(e, 2048, 4096))
        self.assertFalse(sf.en_vigueur(e, 2048, 8192))

    def test_state_reads_systemctl_and_manager(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp))
        uid = os.getuid()
        faux_proc(
            tmp,
            [
                {"pid": 10, "uid": uid + 1, "hard": 111},
                {"pid": 11, "uid": uid, "hard": 222},
                {"pid": 12, "uid": uid, "hard": 524288},
            ],
        )
        for pid, comm, cmd in (
            (10, "systemd", "/lib/systemd/systemd\0--user\0"),
            (11, "appli", "appli\0--user\0"),
            (12, "systemd", "/lib/systemd/systemd\0--user\0"),
        ):
            with open(os.path.join(tmp, str(pid), "comm"), "w") as fh:
                fh.write(comm + "\n")
            with open(os.path.join(tmp, str(pid), "cmdline"), "w") as fh:
                fh.write(cmd)
        appels = []

        def lancer(cmd, **kw):
            appels.append((cmd, kw))
            if cmd[0] == "systemctl":
                out = "DefaultLimitNOFILESoft=1024\nDefaultLimitNOFILE=524288\n"
            else:
                out = "1 %d user seat0\n2 0 root seat0\n3 %d user seat0\n" % (
                    uid,
                    uid,
                )
            return subprocess.CompletedProcess(cmd, 0, out, "")

        e = sf.etat_session(racine=tmp, proc=tmp, lancer=lancer, home=tmp)
        self.assertEqual((e["soft"], e["hard"]), (1024, 524288))
        self.assertTrue(e["lecture_ok"])
        self.assertEqual(e["manager_hard"], 524288)
        self.assertEqual(e["sessions"], 2)
        self.assertFalse(e["linger"])
        self.assertEqual(e["racine"], tmp)
        for _, kw in appels:
            self.assertEqual(kw["env"]["LC_ALL"], "C")
            self.assertEqual(kw["timeout"], 5)

    def test_manager_limits_line(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp))
        uid = os.getuid()
        faux_proc(
            tmp,
            [
                {"pid": 20, "uid": uid, "soft": 8192, "hard": 524288},
                {"pid": 21, "uid": uid},
            ],
        )
        for pid, comm, cmd in (
            (20, "systemd", "/lib/systemd/systemd\0--user\0"),
            (21, "appli", "appli\0"),
        ):
            with open(os.path.join(tmp, str(pid), "comm"), "w") as fh:
                fh.write(comm + "\n")
            with open(os.path.join(tmp, str(pid), "cmdline"), "w") as fh:
                fh.write(cmd)
        self.assertEqual(
            sf.limites_gestionnaire(tmp, uid),
            {"pid": 20, "ligne": "Max open files 8192 524288 files"},
        )
        self.assertIsNone(sf.limites_gestionnaire(tmp, uid + 1))
        os.remove(os.path.join(tmp, "20", "limits"))
        self.assertEqual(sf.limites_gestionnaire(tmp, uid), {"pid": 20, "ligne": None})

    def test_state_ignores_manager_sessions(self):
        uid = os.getuid()
        sortie = (
            " 4 %d erplibre -     2134    manager -     no  -\n"
            " 5 %d erplibre -     2135    manager-early -  no -\n"
            " 12 %d erplibre seat0 874316  user    tty2  yes 3 days ago\n"
        ) % (uid, uid, uid)
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp))

        def lancer(cmd, **kw):
            out = sortie if cmd[0] == "loginctl" else ""
            return subprocess.CompletedProcess(cmd, 0, out, "")

        e = sf.etat_session(racine=tmp, proc=tmp, lancer=lancer, home=tmp)
        self.assertEqual(e["sessions"], 1)
        self.assertNotIn(
            "open-sessions",
            [
                w["code"]
                for w in sf.plan_session(e, 2048, 524288, "/t", "S")["warnings"]
            ],
        )

    def test_state_failures_give_none(self):
        def lancer(cmd, **kw):
            raise subprocess.TimeoutExpired(cmd, 5)

        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp))
        e = sf.etat_session(racine=tmp, proc=tmp, lancer=lancer, home=tmp)
        self.assertIsNone(e["soft"])
        self.assertIsNone(e["hard"])
        self.assertIsNone(e["manager_hard"])
        self.assertEqual(e["sessions"], 0)
        self.assertFalse(e["lecture_ok"])

        def echec(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 1, "", "x")

        e = sf.etat_session(racine=tmp, proc=tmp, lancer=echec, home=tmp)
        self.assertIsNone(e["soft"])

    def test_state_infinity_is_none(self):
        def lancer(cmd, **kw):
            return subprocess.CompletedProcess(
                cmd,
                0,
                "DefaultLimitNOFILESoft=infinity\nDefaultLimitNOFILE=infinity\n",
                "",
            )

        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp))
        e = sf.etat_session(racine=tmp, proc=tmp, lancer=lancer, home=tmp)
        self.assertIsNone(e["soft"])
        self.assertIsNone(e["hard"])


CONSOLE_DESKTOP = (
    "[Desktop Entry]\nName=Console\nExec=/usr/bin/console --new-window\n"
    "DBusActivatable=true\nType=Application\n"
)
CONSOLE_SERVICE = (
    "[D-BUS Service]\nName=org.exemple.Console\n"
    "Exec=/usr/bin/console --gapplication-service\n"
)
APPLI_DESKTOP = (
    "[Desktop Entry]\nName=Appli\nExec=appli %U\nTryExec=appli\n"
    "Type=Application\n\n[Desktop Action fenetre]\nName=Fenêtre\n"
    "Exec=appli --fenetre\n"
)


def empreinte(texte):
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


class TestAppli(unittest.TestCase):
    """Une arborescence fabriquée : racine/usr/share pour le système,
    home/.local/share pour le compte."""

    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp))
        self.racine = os.path.join(tmp, "racine")
        self.home = os.path.join(tmp, "home")
        self.donnees = os.path.join(self.home, ".local", "share")
        apps = "/usr/share/applications/"
        self.systeme(apps + "org.exemple.Console.desktop", CONSOLE_DESKTOP)
        self.systeme(
            "/usr/share/dbus-1/services/org.exemple.Console.service",
            CONSOLE_SERVICE,
        )
        self.systeme(apps + "appli.desktop", APPLI_DESKTOP)
        self.systeme(
            apps + "cachee.desktop",
            "[Desktop Entry]\nName=Cachée\nExec=cachee\nNoDisplay=true\n",
        )

    def ecrire(self, chemin, contenu):
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w", encoding="utf-8") as fh:
            fh.write(contenu)

    def systeme(self, chemin, contenu):
        self.ecrire(self.racine + chemin, contenu)

    def compte(self, chemin, contenu):
        self.ecrire(os.path.join(self.donnees, chemin), contenu)

    def plan(self, app_id, soft=8192, **kw):
        return sf.plan_appli(app_id, soft, self.racine, self.home, "/tmp/t", "S1", **kw)

    def test_dbus_app_overrides_its_service(self):
        p = self.plan("org.exemple.Console")
        self.assertTrue(p["ok"], p)
        dest = os.path.join(self.donnees, "dbus-1/services/org.exemple.Console.service")
        tmp = "/tmp/t/org.exemple.Console.service"
        self.assertEqual(list(p["files"]), [tmp])
        contenu = p["files"][tmp]
        self.assertEqual(
            contenu.splitlines()[0],
            f"{sf.MARQUE_APPLI} sha256={empreinte(CONSOLE_SERVICE)}",
        )
        self.assertIn(
            "Exec=/usr/bin/prlimit --nofile=8192: "
            "/usr/bin/console --gapplication-service\n",
            contenu,
        )
        self.assertIn("Name=org.exemple.Console\n", contenu)
        self.assertEqual(
            p["plan"],
            [["install", "-D", "-m", "0644", tmp, dest], sf.RECHARGER_BUS],
        )
        self.assertEqual(
            sf.RECHARGER_BUS,
            [
                "busctl",
                "--user",
                "call",
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "ReloadConfig",
            ],
        )
        self.assertEqual(p["details"]["revert"], [["rm", "-f", dest], sf.RECHARGER_BUS])
        self.assertEqual(
            [w["code"] for w in p["warnings"]],
            ["close-all-windows", "select-soft"],
        )
        self.assertNotIn("sudo", [c[0] for c in p["plan"]])

    def test_plain_app_gets_a_desktop_copy_with_every_exec_wrapped(self):
        p = self.plan("appli", 1024)
        self.assertTrue(p["ok"], p)
        dest = os.path.join(self.donnees, "applications/appli.desktop")
        tmp = "/tmp/t/appli.desktop"
        contenu = p["files"][tmp]
        self.assertEqual(
            contenu.splitlines()[0],
            f"{sf.MARQUE_APPLI} sha256={empreinte(APPLI_DESKTOP)}",
        )
        self.assertIn("\nExec=/usr/bin/prlimit --nofile=1024: appli %U\n", contenu)
        self.assertIn(
            "\nExec=/usr/bin/prlimit --nofile=1024: appli --fenetre\n", contenu
        )
        self.assertIn("\nTryExec=appli\n", contenu)
        self.assertNotIn("\nExec=appli", contenu)
        # Une copie D-Bus n'est pas lue : le bus n'a rien à recharger.
        self.assertEqual(p["plan"], [["install", "-D", "-m", "0644", tmp, dest]])
        self.assertEqual(p["details"]["revert"], [["rm", "-f", dest]])
        self.assertEqual([w["code"] for w in p["warnings"]], ["close-all-windows"])

    def test_spaces_around_the_equal_sign_are_wrapped_too(self):
        self.systeme(
            "/usr/share/applications/espace.desktop",
            "[Desktop Entry]\nName=Espace\nExec = espace %F\n",
        )
        contenu = self.plan("espace")["files"]["/tmp/t/espace.desktop"]
        self.assertIn("\nExec=/usr/bin/prlimit --nofile=8192: espace %F\n", contenu)

    def test_removal_never_leaves_the_folder(self):
        self.ecrire(os.path.join(self.donnees, "x.desktop"), sf.MARQUE_APPLI + "\n")
        for app_id in ("../x", "", "/x"):
            with self.subTest(app_id=app_id):
                self.assertEqual(sf.plan_retrait_appli(app_id, self.home)["plan"], [])

    def test_dbus_activatable_without_service_copies_the_desktop(self):
        self.systeme(
            "/usr/share/applications/org.exemple.Seul.desktop",
            "[Desktop Entry]\nName=Seul\nExec=seul\nDBusActivatable=true\n",
        )
        p = self.plan("org.exemple.Seul")
        self.assertTrue(p["ok"], p)
        self.assertEqual(
            p["plan"][-1][-1],
            os.path.join(self.donnees, "applications/org.exemple.Seul.desktop"),
        )

    def test_an_existing_file_of_the_account_is_kept_aside(self):
        self.compte(
            "applications/appli.desktop",
            "[Desktop Entry]\nName=Appli perso\nExec=appli --perso\n",
        )
        p = self.plan("appli")
        dest = os.path.join(self.donnees, "applications/appli.desktop")
        self.assertEqual(p["plan"][0], ["cp", "-a", dest, dest + ".bak-S1"])
        self.assertIn("appli --perso", p["files"]["/tmp/t/appli.desktop"])
        self.assertEqual(
            p["details"]["revert"],
            [["rm", "-f", dest], ["mv", dest + ".bak-S1", dest]],
        )

    def test_refusals(self):
        for app_id in ("inconnue", "../appli", "cachee/x", ""):
            with self.subTest(app_id=app_id):
                self.assertEqual(self.plan(app_id)["reason"], "no-desktop")
        p = self.plan("appli", 512)
        self.assertFalse(p["ok"])
        self.assertEqual(p["reason"], "below-floor")
        self.assertEqual(p["plan"], [])
        self.assertEqual(
            self.plan("appli", 8192, hard=4096)["reason"], "soft-above-hard"
        )
        self.assertTrue(self.plan("appli", 4096, hard=4096)["ok"])

    def test_already_wrapped_by_erplibre_or_by_hand(self):
        for app_id in ("appli", "org.exemple.Console"):
            p = self.plan(app_id)
            dest = p["plan"][-1][-1] if app_id == "appli" else p["plan"][0][-1]
            self.ecrire(dest, p["files"][next(iter(p["files"]))])
            with self.subTest(app_id=app_id):
                self.assertEqual(self.plan(app_id)["reason"], "already-wrapped")
        self.systeme(
            "/usr/share/applications/main.desktop",
            "[Desktop Entry]\nName=Main\nExec=prlimit --nofile=9000: main\n",
        )
        self.assertEqual(self.plan("main")["reason"], "already-wrapped")

    def test_a_systemd_activated_service_is_refused(self):
        self.systeme(
            "/usr/share/applications/org.exemple.Unite.desktop",
            "[Desktop Entry]\nName=Unite\nExec=unite\nDBusActivatable=true\n",
        )
        self.systeme(
            "/usr/share/dbus-1/services/org.exemple.Unite.service",
            "[D-BUS Service]\nName=org.exemple.Unite\nExec=/usr/bin/unite\n"
            "SystemdService=unite.service\n",
        )
        self.assertEqual(self.plan("org.exemple.Unite")["reason"], "systemd-service")

    def test_applications_are_the_visible_ones_sorted_by_name(self):
        self.compte(
            "applications/org.exemple.Console.desktop",
            "[Desktop Entry]\nName=Console\nHidden=true\n",
        )
        self.compte(
            "applications/zeta.desktop",
            "[Desktop Entry]\nName=alpha\nExec=zeta\n",
        )
        apps = sf.applications(self.racine, self.home)
        self.assertEqual([a["id"] for a in apps], ["zeta", "appli"])
        self.assertEqual(apps[1]["nom"], "Appli")
        self.assertFalse(apps[1]["enveloppee"])
        self.assertFalse(apps[1]["dbus"])

    def test_the_name_follows_the_language(self):
        self.systeme(
            "/usr/share/applications/lecteur.desktop",
            "[Desktop Entry]\nName=Audio Player\nName[fr]=Lecteur audio\n"
            "Name[fr_CA]=Lecteur audio québécois\nName[de]=Abspieler\n"
            "Exec=lecteur\n",
        )
        for langue, attendu in (
            ("fr_CA", "Lecteur audio québécois"),
            ("fr_FR", "Lecteur audio"),
            ("fr", "Lecteur audio"),
            ("en", "Audio Player"),
            ("es_ES", "Audio Player"),
            (None, "Audio Player"),
        ):
            with self.subTest(langue=langue):
                apps = {
                    a["id"]: a for a in sf.applications(self.racine, self.home, langue)
                }
                self.assertEqual(apps["lecteur"]["nom"], attendu)

    def test_a_wrapped_application_is_marked(self):
        p = self.plan("org.exemple.Console")
        self.ecrire(p["plan"][0][-1], p["files"][next(iter(p["files"]))])
        apps = {a["id"]: a for a in sf.applications(self.racine, self.home)}
        self.assertTrue(apps["org.exemple.Console"]["enveloppee"])
        self.assertTrue(apps["org.exemple.Console"]["dbus"])
        self.assertFalse(apps["appli"]["enveloppee"])

    def installer(self, app_id):
        """Écrit la copie que plan_appli prépare, comme le ferait son plan."""
        p = self.plan(app_id)
        self.ecrire(p["details"]["path"], p["files"][next(iter(p["files"]))])
        return p["details"]["path"]

    def source_changee(self, app_id):
        apps = {a["id"]: a for a in sf.applications(self.racine, self.home)}
        return apps[app_id]["source_changee"]

    def test_a_copy_of_the_account_own_file_has_no_digest(self):
        self.compte(
            "applications/appli.desktop",
            "[Desktop Entry]\nName=Appli\nExec=appli --perso\n",
        )
        p = self.plan("appli")
        contenu = p["files"]["/tmp/t/appli.desktop"]
        self.assertEqual(contenu.splitlines()[0], sf.MARQUE_APPLI)

    def test_a_copy_whose_system_source_changed_is_flagged(self):
        for app_id, source in (
            (
                "org.exemple.Console",
                "/usr/share/dbus-1/services/org.exemple.Console.service",
            ),
            ("appli", "/usr/share/applications/appli.desktop"),
        ):
            with self.subTest(app_id=app_id):
                self.installer(app_id)
                self.assertFalse(self.source_changee(app_id))
                with open(self.racine + source, encoding="utf-8") as fh:
                    texte = fh.read()
                self.systeme(source, texte.replace("Exec=", "Exec=/opt/"))
                self.assertTrue(self.source_changee(app_id))
                self.systeme(source, texte)
                self.assertFalse(self.source_changee(app_id))

    def test_a_copy_whose_system_source_is_gone_is_flagged(self):
        self.installer("appli")
        os.remove(self.racine + "/usr/share/applications/appli.desktop")
        apps = {a["id"]: a for a in sf.applications(self.racine, self.home)}
        self.assertTrue(apps["appli"]["source_changee"])

    def test_a_mark_without_digest_is_ours_and_not_flagged(self):
        self.compte(
            "applications/appli.desktop",
            sf.MARQUE_APPLI + "\n[Desktop Entry]\nName=Appli\nExec=x\n",
        )
        apps = {a["id"]: a for a in sf.applications(self.racine, self.home)}
        self.assertTrue(apps["appli"]["enveloppee"])
        self.assertFalse(apps["appli"]["source_changee"])
        self.assertEqual(self.plan("appli")["reason"], "already-wrapped")

    def test_an_unwrapped_application_is_never_flagged(self):
        self.assertFalse(self.source_changee("appli"))

    def test_xdg_data_home_is_the_default_place_of_the_account(self):
        autre = os.path.join(self.home, "ailleurs")
        self.ecrire(
            os.path.join(autre, "applications/perso.desktop"),
            "[Desktop Entry]\nName=Perso\nExec=perso\n",
        )
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": autre}):
            apps = sf.applications(self.racine)
            p = sf.plan_appli("perso", 4096, self.racine, None, "/tmp/t", "S1")
        self.assertIn("perso", [a["id"] for a in apps])
        self.assertEqual(
            p["plan"][-1][-1],
            os.path.join(autre, "applications/perso.desktop"),
        )

    def test_removal_undoes_the_override(self):
        p = self.plan("org.exemple.Console")
        dest = p["plan"][0][-1]
        self.ecrire(dest, p["files"][next(iter(p["files"]))])
        r = sf.plan_retrait_appli("org.exemple.Console", self.home)
        self.assertTrue(r["ok"])
        self.assertEqual(r["plan"], [["rm", "-f", dest], sf.RECHARGER_BUS])
        self.assertEqual([w["code"] for w in r["warnings"]], ["close-all-windows"])

    def test_removal_puts_back_the_latest_file_kept_aside(self):
        dest = os.path.join(self.donnees, "applications/appli.desktop")
        self.ecrire(dest + ".bak-S0", "ancien")
        self.ecrire(dest + ".bak-S1", "dernier")
        p = self.plan("appli")
        self.ecrire(dest, p["files"]["/tmp/t/appli.desktop"])
        r = sf.plan_retrait_appli("appli", self.home)
        self.assertEqual(
            r["plan"], [["rm", "-f", dest], ["mv", dest + ".bak-S1", dest]]
        )

    def test_removal_of_an_unwrapped_application_does_nothing(self):
        r = sf.plan_retrait_appli("appli", self.home)
        self.assertTrue(r["ok"])
        self.assertEqual(r["plan"], [])


if __name__ == "__main__":
    unittest.main()
