#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les entrées/sorties : les arbres /proc et /sys sont fabriqués, un test
ne dépend ni des disques ni des processus du poste où il tourne."""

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
from script.todo import system_fd  # noqa: E402
from script.todo import system_io as si  # noqa: E402

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

PSI = (
    "some avg10=0.12 avg60=0.23 avg300=0.09 total=2069194511\n"
    "full avg10=0.10 avg60=0.20 avg300=0.08 total=1809139278\n"
)


def ligne_disque(majeur, mineur, nom, lus, ecrits):
    """Une ligne de /proc/diskstats au format à 17 colonnes de données :
    secteurs lus en 6e colonne, secteurs écrits en 10e."""
    champs = [majeur, mineur, nom, 10, 0, lus, 5, 20, 0, ecrits]
    champs += [0] * 10
    return " ".join(str(c) for c in champs) + "\n"


def diskstats(valeurs):
    """Le texte de diskstats pour {nom: (lus, ecrits)}, dans l'ordre de
    NOMS."""
    return "".join(
        ligne_disque(254, i, nom, *valeurs[nom])
        for i, nom in enumerate(NOMS)
        if nom in valeurs
    )


NOMS = ("vda", "vda1", "dm-0", "loop0", "zram0")


def fichier(chemin, contenu):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "w") as fh:
        fh.write(contenu)


def texte_io(lus, ecrits):
    return (
        "rchar: 9062\nwchar: 10\nsyscr: 7\nsyscw: 1\n"
        f"read_bytes: {lus}\nwrite_bytes: {ecrits}\n"
        "cancelled_write_bytes: 0\n"
    )


def faux_processus(proc, processus):
    """Fabrique <proc>/<pid>/{comm,status,io} pour chaque dict {pid, comm,
    uid, lus, ecrits} ; lisible=False ferme io (chmod 000)."""
    for p in processus:
        base = os.path.join(proc, str(p["pid"]))
        fichier(os.path.join(base, "comm"), p.get("comm", "appli") + "\n")
        uid = p.get("uid", os.getuid())
        fichier(
            os.path.join(base, "status"),
            "Name:\tappli\nUid:\t%d\t%d\t%d\t%d\n" % ((uid,) * 4),
        )
        fichier(
            os.path.join(base, "io"),
            texte_io(p.get("lus", 0), p.get("ecrits", 0)),
        )
        if not p.get("lisible", True):
            os.chmod(os.path.join(base, "io"), 0)


class Arbre(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.proc = os.path.join(self._tmp.name, "proc")
        self.sys = os.path.join(self._tmp.name, "sys")
        os.makedirs(self.proc)
        os.makedirs(self.sys)

    def disques_fabriques(self, valeurs):
        """diskstats et /sys : vda est un disque entier (block/vda/device),
        vda1 une partition (class/block/vda1/partition), les autres n'ont
        ni l'un ni l'autre."""
        fichier(os.path.join(self.proc, "diskstats"), diskstats(valeurs))
        os.makedirs(os.path.join(self.sys, "block", "vda", "device"), exist_ok=True)
        fichier(
            os.path.join(self.sys, "class", "block", "vda1", "partition"),
            "1\n",
        )


class TestPression(Arbre):
    def test_pressure_parsed(self):
        fichier(os.path.join(self.proc, "pressure", "io"), PSI)
        p = si.pression(self.proc)
        self.assertEqual(
            p["some"],
            {
                "avg10": 0.12,
                "avg60": 0.23,
                "avg300": 0.09,
                "total": 2069194511,
            },
        )
        self.assertEqual(p["full"]["avg60"], 0.20)
        self.assertEqual(p["full"]["total"], 1809139278)

    def test_pressure_missing_is_none(self):
        self.assertIsNone(si.pression(self.proc))

    def test_pressure_empty_is_none(self):
        fichier(os.path.join(self.proc, "pressure", "io"), "")
        self.assertIsNone(si.pression(self.proc))

    @unittest.skipUnless(os.path.exists("/proc/pressure/io"), "PSI absent")
    def test_pressure_real_file_has_both_lines(self):
        p = si.pression()
        if p is None:
            self.skipTest("PSI désactivé (psi=0)")
        for ligne in ("some", "full"):
            self.assertEqual(set(p[ligne]), {"avg10", "avg60", "avg300", "total"})
            self.assertIsInstance(p[ligne]["total"], int)


class TestDisques(Arbre):
    VALEURS_1 = {
        "vda": (1000, 2000),
        "vda1": (900, 1800),
        "dm-0": (800, 1600),
        "loop0": (100, 0),
        "zram0": (50, 50),
    }
    VALEURS_2 = {
        "vda": (1000 + 20, 2000 + 40),
        "vda1": (900 + 20, 1800 + 40),
        "dm-0": (800 + 20, 1600 + 40),
        "loop0": (100 + 2, 0),
        "zram0": (50 + 4, 50 + 8),
    }

    def test_disks_kinds(self):
        self.disques_fabriques(self.VALEURS_1)
        lus = {d["nom"]: d for d in si.disques(self.proc, self.sys)}
        self.assertEqual(list(lus), list(NOMS))
        self.assertEqual(
            {n: (d["genre"], d["entier"]) for n, d in lus.items()},
            {
                "vda": ("disque", True),
                "vda1": ("partition", False),
                "dm-0": ("dm", False),
                "loop0": ("loop", False),
                "zram0": ("zram", False),
            },
        )
        self.assertEqual(lus["vda"]["lus_secteurs"], 1000)
        self.assertEqual(lus["vda"]["ecrits_secteurs"], 2000)

    def test_disks_missing_or_short_lines(self):
        self.assertEqual(si.disques(self.proc, self.sys), [])
        fichier(os.path.join(self.proc, "diskstats"), " 7 0 loop9 1 2\n")
        self.assertEqual(si.disques(self.proc, self.sys), [])

    def test_unknown_device_is_other(self):
        fichier(
            os.path.join(self.proc, "diskstats"),
            ligne_disque(9, 0, "md0", 1, 1),
        )
        self.assertEqual(si.disques(self.proc, self.sys)[0]["genre"], "autre")

    def test_rates_total_counts_whole_disks_only(self):
        self.disques_fabriques(self.VALEURS_1)
        avant = si.disques(self.proc, self.sys)
        self.disques_fabriques(self.VALEURS_2)
        apres = si.disques(self.proc, self.sys)
        d = si.debits(avant, apres, 2.0)
        par_nom = {x["nom"]: x for x in d[:-1]}
        self.assertEqual(list(par_nom), list(NOMS))
        # 20 secteurs de 512 octets en 2 s : 5120 o/s.
        self.assertEqual(par_nom["vda"]["lus_s"], 5120.0)
        self.assertEqual(par_nom["vda"]["ecrits_s"], 10240.0)
        self.assertEqual(par_nom["zram0"]["ecrits_s"], 2048.0)
        total = d[-1]
        self.assertEqual(total["genre"], "total")
        self.assertIsNone(total["nom"])
        self.assertEqual((total["lus_s"], total["ecrits_s"]), (5120.0, 10240.0))

    def test_rates_skip_new_and_reset_disks(self):
        avant = [
            {
                "nom": "vda",
                "lus_secteurs": 100,
                "ecrits_secteurs": 100,
                "entier": True,
                "genre": "disque",
            },
        ]
        apres = [
            {
                "nom": "vda",
                "lus_secteurs": 10,
                "ecrits_secteurs": 200,
                "entier": True,
                "genre": "disque",
            },
            {
                "nom": "vdb",
                "lus_secteurs": 10,
                "ecrits_secteurs": 10,
                "entier": True,
                "genre": "disque",
            },
        ]
        d = si.debits(avant, apres, 1.0)
        self.assertEqual(len(d), 1)
        self.assertEqual((d[0]["lus_s"], d[0]["ecrits_s"]), (0.0, 0.0))

    def test_rates_need_positive_interval(self):
        for secondes in (0, -1):
            with (
                self.subTest(secondes=secondes),
                self.assertRaises(ValueError),
            ):
                si.debits([], [], secondes)


class TestProcessus(Arbre):
    def test_process_io_read(self):
        faux_processus(self.proc, [{"pid": 10, "lus": 4096, "ecrits": 512}])
        for psutil_ok in (True, False):
            with self.subTest(psutil_ok=psutil_ok):
                self.assertEqual(
                    si.io_processus(10, self.proc, psutil_ok),
                    {"read_bytes": 4096, "write_bytes": 512},
                )

    def test_process_io_unreadable(self):
        if os.geteuid() == 0:
            self.skipTest("root lit tout")
        faux_processus(self.proc, [{"pid": 11, "lisible": False}])
        for psutil_ok in (True, False):
            with self.subTest(psutil_ok=psutil_ok):
                self.assertEqual(si.io_processus(11, self.proc, psutil_ok), "illisible")

    def test_process_io_gone_is_none(self):
        for psutil_ok in (True, False):
            with self.subTest(psutil_ok=psutil_ok):
                self.assertIsNone(si.io_processus(99, self.proc, psutil_ok))

    def test_process_io_malformed_is_unreadable(self):
        fichier(os.path.join(self.proc, "12", "io"), "rchar: 1\n")
        self.assertEqual(si.io_processus(12, self.proc, False), "illisible")

    @unittest.skipIf(psutil is None, "psutil absent")
    def test_psutil_and_proc_paths_agree(self):
        faux_processus(
            self.proc,
            [
                {"pid": 20, "lus": 1, "ecrits": 2},
                {"pid": 21, "lus": 10**12, "ecrits": 0},
            ],
        )
        avant = psutil.PROCFS_PATH
        a = si.echantillon(self.proc, psutil_ok=True)
        self.assertEqual(psutil.PROCFS_PATH, avant)
        b = si.echantillon(self.proc, psutil_ok=False)
        self.assertEqual(a, b)
        self.assertEqual(len(a["processus"]), 2)

    def test_broken_psutil_falls_back_to_proc(self):
        class Casse:
            def __init__(self, pid):
                raise AttributeError("api absente")

        stub = types.ModuleType("psutil")
        stub.PROCFS_PATH = "/proc"
        stub.NoSuchProcess = type("NoSuchProcess", (Exception,), {})
        stub.AccessDenied = type("AccessDenied", (Exception,), {})
        stub._pslinux = types.SimpleNamespace(Process=Casse)
        faux_processus(self.proc, [{"pid": 30, "lus": 7, "ecrits": 8}])
        with mock.patch.dict(sys.modules, {"psutil": stub}):
            self.assertEqual(
                si.io_processus(30, self.proc),
                {"read_bytes": 7, "write_bytes": 8},
            )
        self.assertEqual(stub.PROCFS_PATH, "/proc")

    def test_sample_counts_unreadable_and_filters_uid(self):
        if os.geteuid() == 0:
            self.skipTest("root lit tout")
        moi = os.getuid()
        faux_processus(
            self.proc,
            [
                {"pid": 40, "comm": "demon", "lus": 5, "ecrits": 6},
                {"pid": 41, "lisible": False},
                {"pid": 42, "uid": moi + 1, "lisible": False},
            ],
        )
        tous = si.echantillon(self.proc, psutil_ok=False)
        self.assertEqual(tous["processus"], {40: ("demon", 5, 6)})
        self.assertEqual(tous["illisibles"], 2)
        miens = si.echantillon(self.proc, uid=moi, psutil_ok=False)
        self.assertEqual(miens["illisibles"], 1)
        autres = si.echantillon(self.proc, uid=moi + 1, psutil_ok=False)
        self.assertEqual(autres, {"processus": {}, "illisibles": 1})

    def test_top_readers_and_writers(self):
        e1 = {
            "processus": {
                1: ("appli", 0, 0),
                2: ("demon", 1000, 1000),
                3: ("appli", 500, 0),
                4: ("ancien", 0, 0),
                5: ("appli", 9000, 9000),
            },
            "illisibles": 0,
        }
        e2 = {
            "processus": {
                1: ("appli", 4000, 0),
                2: ("demon", 3000, 9000),
                3: ("appli", 500, 0),
                4: ("nouveau", 10**9, 10**9),
                5: ("appli", 10, 10),
                6: ("ne", 10**9, 10**9),
            },
            "illisibles": 3,
        }
        p = si.palmares(e1, e2, 2.0)
        self.assertEqual(
            [(x["pid"], x["lus_s"]) for x in p["lecteurs"]],
            [(1, 2000.0), (2, 1000.0)],
        )
        self.assertEqual(
            [(x["pid"], x["nom"], x["ecrits_s"]) for x in p["ecrivains"]],
            [(2, "demon", 4000.0)],
        )
        self.assertEqual(p["illisibles"], 3)
        self.assertEqual(len(si.palmares(e1, e2, 2.0, n=1)["lecteurs"]), 1)
        with self.assertRaises(ValueError):
            si.palmares(e1, e2, 0)

    def test_releve_measures_real_interval(self):
        faux_processus(self.proc, [{"pid": 50, "lus": 1, "ecrits": 1}])
        self.disques_fabriques({"vda": (1, 1)})
        temps = iter([10.0, 15.5])
        dormi = []
        r = si.releve(
            self.proc,
            self.sys,
            5,
            psutil_ok=False,
            dormir=dormi.append,
            horloge=lambda: next(temps),
        )
        self.assertEqual(dormi, [5])
        self.assertEqual(r["secondes"], 5.5)
        self.assertEqual(r["avant"]["processus"], {50: ("appli", 1, 1)})
        self.assertEqual(r["apres"], r["avant"])
        self.assertEqual(r["disques_avant"][0]["nom"], "vda")
        self.assertEqual(r["disques_apres"], r["disques_avant"])


class TestSudo(Arbre):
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

    def sortie_valide(self):
        e = {"processus": {"7": ["appli", 1, 2]}, "illisibles": 1}
        return json.dumps(
            {
                "avant": e,
                "apres": e,
                "secondes": 5.01,
                "disques_avant": [],
                "disques_apres": [],
            }
        )

    def test_sudo_code_parses_as_python38(self):
        ast.parse(si.code_sudo(), feature_version=(3, 8))

    def test_sudo_code_is_small_and_standalone(self):
        code = si.code_sudo()
        self.assertLess(len(code.encode()), 64 * 1024)
        self.assertNotIn("script.todo", code)
        self.assertNotIn("import psutil", code)

    def test_sudo_code_runs_isolated(self):
        faux_processus(
            self.proc,
            [
                {"pid": 60, "comm": "demon", "lus": 3, "ecrits": 4},
                {"pid": 61, "lisible": False},
            ],
        )
        self.disques_fabriques({"vda": (1, 2), "loop0": (3, 4)})
        res = subprocess.run(
            [sys.executable, "-I", "-", "0", self.proc, self.sys],
            input=si.code_sudo(),
            cwd=tempfile.gettempdir(),
            capture_output=True,
            text=True,
            check=True,
        )
        lu = json.loads(res.stdout)
        attendu = json.loads(json.dumps(si.echantillon(self.proc, psutil_ok=False)))
        self.assertEqual(lu["avant"], attendu)
        self.assertEqual(lu["apres"], attendu)
        self.assertEqual(
            lu["disques_avant"],
            json.loads(json.dumps(si.disques(self.proc, self.sys))),
        )
        self.assertGreaterEqual(lu["secondes"], 0)
        self.assertEqual(res.stderr, "")

    def test_sudo_argv_uses_stdin(self):
        faux, appels = self.lancer(sortie=self.sortie_valide())
        lu = si.lecture_sudo(5, lancer=faux)
        self.assertTrue(lu["sudo"])
        self.assertEqual(appels[0], (["sudo", "-v"], {}))
        args, kwargs = appels[1]
        self.assertEqual(
            args,
            ["sudo", "-n", "--", "python3", "-I", "-", "5", "/proc", "/sys"],
        )
        self.assertEqual(kwargs["input"], si.code_sudo())
        self.assertEqual(kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(kwargs["stderr"], subprocess.PIPE)
        self.assertEqual(kwargs["timeout"], 35)
        self.assertEqual(len(appels), 2)

    def test_sudo_goes_through_the_common_flow(self):
        with mock.patch.object(
            si.system_sudo, "programme_root", return_value=(None, None)
        ) as commun:
            self.assertIsNone(si.lecture_sudo(5))
        commun.assert_called_once()
        self.assertEqual(
            commun.call_args.args[:2],
            (si.code_sudo(), ["5", "/proc", "/sys"]),
        )
        self.assertEqual(commun.call_args.kwargs["delai"], 35)

    def test_sudo_result_has_int_pids_and_tuples(self):
        faux, _ = self.lancer(sortie=self.sortie_valide())
        lu = si.lecture_sudo(5, self.proc, self.sys, lancer=faux)
        self.assertEqual(lu["avant"]["processus"], {7: ("appli", 1, 2)})
        self.assertEqual(lu["apres"]["illisibles"], 1)
        self.assertEqual(lu["secondes"], 5.01)
        p = si.palmares(lu["avant"], lu["apres"], lu["secondes"])
        self.assertEqual(p["lecteurs"], [])

    def test_sudo_auth_refused_runs_nothing_else(self):
        faux, appels = self.lancer(auth=1)
        self.assertIsNone(si.lecture_sudo(5, lancer=faux))
        self.assertEqual(len(appels), 1)

    def test_sudo_auth_interrupted_or_missing_is_none(self):
        for exc in (KeyboardInterrupt(), FileNotFoundError("sudo")):
            faux, appels = self.lancer(exc=("auth", exc))
            self.assertIsNone(si.lecture_sudo(5, lancer=faux))
            self.assertEqual(len(appels), 1)

    def test_sudo_read_interrupted_or_slow_is_none(self):
        for exc in (
            KeyboardInterrupt(),
            subprocess.TimeoutExpired(["sudo"], 35),
            UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
        ):
            with self.subTest(exc=type(exc).__name__):
                faux, _ = self.lancer(exc=("lire", exc))
                self.assertIsNone(si.lecture_sudo(5, lancer=faux))

    def test_sudo_refused_returns_none(self):
        faux, _ = self.lancer(retour=1)
        self.assertIsNone(si.lecture_sudo(5, lancer=faux))

    def test_sudo_child_interrupted_is_none_not_crash(self):
        # Un Ctrl-C qui n'atteint que le programme root laisse sa trace
        # KeyboardInterrupt : c'est une interruption, pas un plantage.
        trace = "Traceback (most recent call last):\n...\nKeyboardInterrupt\n"
        for retour in (-2, 130, 1):
            with self.subTest(retour=retour):
                faux, _ = self.lancer(retour=retour, erreur=trace)
                with mock.patch.object(sys, "stderr") as err:
                    self.assertIsNone(si.lecture_sudo(5, lancer=faux))
                err.write.assert_not_called()

    def test_sudo_traceback_raises(self):
        faux, _ = self.lancer(retour=1, erreur="Traceback (most recent)\nX")
        with (
            mock.patch.object(sys, "stderr") as err,
            self.assertRaises(system_fd.ErreurSudo) as ctx,
        ):
            si.lecture_sudo(5, lancer=faux)
        self.assertIn("Traceback", ctx.exception.trace)
        err.write.assert_not_called()

    def test_sudo_syntax_error_raises(self):
        for erreur in (
            '  File "<stdin>", line 3\n    x =\n       ^\n',
            "SyntaxError: invalid syntax\n",
        ):
            faux, _ = self.lancer(retour=1, erreur=erreur)
            with (
                self.subTest(erreur=erreur),
                mock.patch.object(sys, "stderr"),
                self.assertRaises(system_fd.ErreurSudo),
            ):
                si.lecture_sudo(5, lancer=faux)

    def test_sudo_bad_output_is_none(self):
        for sortie in (
            "pas du json",
            "[]",
            json.dumps({"avant": {}, "apres": {}, "secondes": 1}),
            json.dumps(
                {
                    "avant": {"processus": {"x": [1]}, "illisibles": 0},
                    "apres": {"processus": {}, "illisibles": 0},
                    "secondes": 1,
                    "disques_avant": [],
                    "disques_apres": [],
                }
            ),
        ):
            with self.subTest(sortie=sortie):
                faux, _ = self.lancer(sortie=sortie, erreur="[sudo] mot")
                with mock.patch.object(sys, "stderr") as err:
                    self.assertIsNone(si.lecture_sudo(5, lancer=faux))
                err.write.assert_not_called()

    def test_docstring_names_every_copied_function(self):
        copiees = [
            n.name
            for n in ast.parse(si.code_sudo()).body
            if isinstance(n, ast.FunctionDef)
        ]
        self.assertIn("releve", copiees)
        manquantes = [n for n in copiees if n not in si.__doc__]
        self.assertEqual(manquantes, [])


class TestOutils(unittest.TestCase):
    def test_tools_and_packages(self):
        self.assertEqual(
            [nom for nom, _ in si.OUTILS],
            ["iotop-c", "iotop", "pidstat", "iostat", "btop"],
        )
        self.assertEqual(dict(si.OUTILS)["pidstat"], ["-d", "1"])
        gestionnaires = {"apt", "dnf", "pacman", "zypper", "nix"}
        for nom, _ in si.OUTILS:
            with self.subTest(nom=nom):
                self.assertEqual(set(si.PAQUETS[nom]), gestionnaires)
        self.assertEqual(set(si.PAQUETS["pidstat"].values()), {"sysstat"})
        self.assertEqual(set(si.PAQUETS["iostat"].values()), {"sysstat"})
        self.assertEqual(si.RACINE, {"iotop", "iotop-c"})


class TestLaRacine(unittest.TestCase):
    """Un outil de RACINE se cherche dans les seuls dossiers du système, et
    root ne lance qu'un fichier que root seul peut changer."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name

    def faux_outil(self, nom="iotop"):
        chemin = os.path.join(self.tmp, nom)
        with open(chemin, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\nexit 0\n")
        os.chmod(chemin, 0o755)
        return chemin

    def test_only_the_system_dirs_are_searched(self):
        self.assertEqual(si.DOSSIERS_RACINE, ("/usr/sbin", "/usr/bin", "/sbin", "/bin"))

    def test_a_fake_tool_first_in_the_path_is_never_found(self):
        for nom in sorted(si.RACINE):
            with self.subTest(nom=nom):
                self.faux_outil(nom)
                chemin_path = self.tmp + os.pathsep + os.environ.get("PATH", "")
                with mock.patch.dict(os.environ, {"PATH": chemin_path}):
                    trouve = si.chemin_racine(nom)
                self.assertFalse(
                    trouve and trouve.startswith(self.tmp + os.sep), trouve
                )

    def test_the_search_finds_a_tool_in_the_given_dirs(self):
        faux = self.faux_outil()
        self.assertEqual(si.chemin_racine("iotop", dossiers=(self.tmp,)), faux)

    def stat(self, table):
        """Un os.stat qui lit `table` {chemin: (uid, mode)} ; OSError
        ailleurs."""

        def lire(chemin):
            if chemin not in table:
                raise FileNotFoundError(chemin)
            uid, mode = table[chemin]
            return types.SimpleNamespace(st_uid=uid, st_mode=mode)

        return lire

    SAIN = {
        "/": (0, 0o40755),
        "/usr": (0, 0o40755),
        "/usr/sbin": (0, 0o40755),
        "/usr/sbin/iotop": (0, 0o100755),
    }

    def refus(self, table, realpath=lambda c: c):
        return si.refus_racine(
            "/usr/sbin/iotop", stat=self.stat(table), realpath=realpath
        )

    def test_a_root_owned_tool_in_root_owned_dirs_is_accepted(self):
        self.assertIsNone(self.refus(self.SAIN))

    def test_a_file_or_dir_not_owned_by_root_is_refused(self):
        for chemin in ("/usr/sbin/iotop", "/usr/sbin", "/usr", "/"):
            with self.subTest(chemin=chemin):
                table = dict(self.SAIN)
                table[chemin] = (1000, table[chemin][1])
                self.assertEqual(self.refus(table), ("not-root", chemin))

    def test_a_file_or_dir_writable_by_group_or_others_is_refused(self):
        for chemin in ("/usr/sbin/iotop", "/usr/sbin"):
            for bit in (0o020, 0o002):
                with self.subTest(chemin=chemin, bit=oct(bit)):
                    table = dict(self.SAIN)
                    table[chemin] = (0, table[chemin][1] | bit)
                    self.assertEqual(self.refus(table), ("writable", chemin))

    def test_the_target_of_a_link_is_checked_too(self):
        table = dict(self.SAIN)
        table["/srv"] = (0, 0o40755)
        table["/srv/exemple"] = (1000, 0o40755)
        table["/srv/exemple/iotop"] = (1000, 0o100755)
        self.assertEqual(
            self.refus(table, realpath=lambda c: "/srv/exemple/iotop"),
            ("not-root", "/srv/exemple/iotop"),
        )

    def test_an_unreadable_path_is_refused(self):
        table = dict(self.SAIN)
        del table["/usr"]
        self.assertEqual(self.refus(table), ("unreadable", "/usr"))

    @unittest.skipIf(os.geteuid() == 0, "root possède le dossier temporaire")
    def test_a_real_file_of_this_account_is_refused(self):
        code, chemin = si.refus_racine(self.faux_outil())
        self.assertEqual(code, "not-root")


if __name__ == "__main__":
    unittest.main()
