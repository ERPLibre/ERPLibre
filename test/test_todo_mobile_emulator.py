#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les émulateurs Android du poste (mobile_emulator) et leur état dans le
menu Mobile.

Aucun adb, ps ni émulateur ne part : chaque commande passe par un `run`
doublé, et les AVD sont des dossiers temporaires aux noms inventés. Le
numéro de série USB est inventé lui aussi.

Ce que ces tests gardent :

- le banc emploie les fonctions de mobile_emulator et la version de
  WebView de mobile_adb, sans copie ;
- les AVD se lisent depuis leurs `.ini` : nom, API, ABI, Play Store,
  profil, taille ; un dossier absent garde l'AVD listé ;
- le dossier des AVD et les outils du SDK suivent l'ordre des variables ;
- seuls les numéros de série `emulator-<port>` reçoivent une commande ;
  un émulateur qui démarre n'est pas interrogé sur sa WebView ;
- un processus d'émulateur sans adb se dit « no_adb » ;
- chaque vérification de l'environnement qui échoue porte un conseil, et
  chaque libellé et conseil est une clé traduite ;
- l'entrée du menu montre les AVD en marche d'abord, puis
  l'environnement et ses conseils ;
- un émulateur part détaché, dans sa session, son journal en 0600 sous
  `private/mobile/emulators/` (dossier 0700), avec les options demandées,
  retenues pour le redémarrage ;
- l'arrêt passe par la console, puis SIGTERM vers le seul PID dont la
  ligne de commande porte encore l'AVD ; un PID repris par un autre
  programme ne reçoit rien ;
- l'attente du démarrage dit « ready », « exited » ou « timeout », et
  Ctrl+C rend la main au menu sans rien arrêter ;
- tout arrêter se confirme, et le redémarrage ne relance rien d'un
  émulateur qui ne s'est pas arrêté.
"""

import contextlib
import io
import os
import signal
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
sys.argv = ["todo.py"]

from script.todo import mobile_adb, mobile_menu, todo_i18n  # noqa: E402
from script.todo import mobile_bench_phone as ph  # noqa: E402
from script.todo import mobile_emulator as emu  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

USB = "USBFAKE1"

DEVICES = (
    "List of devices attached\n"
    "emulator-5554          device product:sdk_gphone64 model:sdk transport_id:1\n"
    "emulator-5556          offline transport_id:2\n"
    f"{USB}               device usb:1-1 product:p model:m transport_id:3\n"
)

PS = (
    "    1      90000   12000 /sbin/init\n"
    " 4242      15100 3300000 /sdk/emulator/qemu/linux-x86_64/qemu-system-x86_64"
    " -avd Test_Alpha_API_33 -no-window -no-boot-anim\n"
    " 4241      15101    2400 /sdk/emulator/emulator -avd Test_Alpha_API_33\n"
    " 4300        120 1500000 /sdk/emulator/qemu/linux-x86_64/qemu-system-x86_64"
    " -avd Test_Beta_API_24\n"
    " 4400         30  800000 /sdk/emulator/emulator @Test_Gamma\n"
    " 4500         10    1000 python3 outil.py -avd Test_Delta\n"
)

WEBVIEWUPDATE = (
    "Current WebView package (name, version): "
    "(com.google.android.webview, 120.0.6099.230)\n"
)
WM_SIZE = "Physical size: 1080x1920\nOverride size: 720x1280\n"


class Resultat:
    def __init__(self, code, sortie):
        self.returncode = code
        self.stdout = sortie
        self.stderr = ""


class FauxRun:
    """Double de subprocess.run : `repondre(argv)` rend (code, sortie) ;
    chaque argv est retenu."""

    def __init__(self, repondre):
        self.repondre = repondre
        self.appels = []

    def __call__(self, argv, **_kw):
        self.appels.append(list(argv))
        return Resultat(*self.repondre(list(argv)))

    def series(self):
        """Les numéros de série visés par `-s`."""
        return [a[a.index("-s") + 1] for a in self.appels if "-s" in a]


def reponses_poste(argv):
    """Un poste inventé : deux émulateurs vus par adb, un prêt
    (emulator-5554) et un qui démarre (emulator-5556), un téléphone USB,
    et les processus de PS."""
    if argv[0] == "ps":
        return 0, PS
    if argv[1:] == ["devices", "-l"]:
        return 0, DEVICES
    serial, reste = argv[2], argv[3:]
    if reste == ["emu", "avd", "name"]:
        return 0, {
            "emulator-5554": "Test_Alpha_API_33\nOK\n",
            "emulator-5556": "Test_Beta_API_24\nOK\n",
        }[serial]
    if reste == ["shell", "getprop", "sys.boot_completed"]:
        return (0, "1\n") if serial == "emulator-5554" else (0, "\n")
    if reste == ["shell", "dumpsys", "webviewupdate"]:
        return 0, WEBVIEWUPDATE
    if reste == ["shell", "wm", "size"]:
        return 0, WM_SIZE
    raise AssertionError(argv)


def ecrire_avd(dossier_avd, nom, ini, config=None, data=b""):
    """Écrit `<nom>.ini` et, quand `config` est donné, `<nom>.avd/config.ini`
    avec un fichier de données de `data`."""
    dossier_avd.mkdir(parents=True, exist_ok=True)
    (dossier_avd / f"{nom}.ini").write_text(ini, encoding="utf-8")
    if config is not None:
        dossier = dossier_avd / f"{nom}.avd"
        dossier.mkdir()
        (dossier / "config.ini").write_text(config, encoding="utf-8")
        (dossier / "userdata.img").write_bytes(data)


def executable(chemin):
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text("#!/bin/sh\n", encoding="utf-8")
    chemin.chmod(chemin.stat().st_mode | stat.S_IXUSR)
    return chemin


class LeBancReemploie(unittest.TestCase):
    def test_bench_names_are_the_shared_functions(self):
        for nom in (
            "emulator_path",
            "list_avds",
            "kvm_problem",
            "start_emulator",
            "avd_of",
            "boot_completed",
            "wait_boot",
            "stop_emulator",
            "emulator_states",
            "KVM_MISSING",
            "KVM_DENIED",
            "AVD_PREFIX",
        ):
            with self.subTest(nom=nom):
                self.assertIs(getattr(emu, nom), getattr(ph, nom))
        self.assertIs(mobile_adb.webview_version, ph.webview_version)
        self.assertIs(mobile_adb.parse_webview_version, ph.parse_webview_version)


class LesAvd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.avd_dir = self.home / ".android" / "avd"

    def test_ini_lines(self):
        self.assertEqual(
            {"a": "1", "b.c": "x=y"},
            emu.parse_ini("# note\n a = 1 \n\nsans egal\nb.c=x=y\n"),
        )

    def test_read_avds_from_the_ini_files(self):
        ecrire_avd(
            self.avd_dir,
            "Test_Alpha_API_33",
            f"path={self.avd_dir}/Test_Alpha_API_33.avd\ntarget=android-33\n",
            "abi.type=x86_64\nhw.device.name=test_device\n"
            "image.sysdir.1=system-images/android-33/google_apis_playstore/x86_64/\n"
            "tag.id=google_apis_playstore\n",
            data=b"x" * 8192,
        )
        ecrire_avd(
            self.avd_dir,
            "test_beta_api_24",
            "path=/nulle/part/ailleurs.avd\npath.rel=avd/test_beta_api_24.avd\n",
            "target=Google Inc.:Google APIs:24\n"
            "image.sysdir.1=system-images/android-24/google_apis/arm64-v8a/\n"
            "tag.id=google_apis\nPlayStore.enabled=no\n",
        )
        ecrire_avd(self.avd_dir, "Test_Gamma", "target=android-36.1\n")
        avds = emu.read_avds(self.avd_dir)
        self.assertEqual(
            ["Test_Alpha_API_33", "test_beta_api_24", "Test_Gamma"],
            [a.name for a in avds],
        )
        alpha, beta, gamma = avds
        self.assertEqual(
            ("33", "x86_64", True, "test_device"),
            (alpha.api, alpha.abi, alpha.playstore, alpha.device),
        )
        self.assertGreaterEqual(alpha.size, 8192)
        self.assertEqual(
            ("24", "arm64-v8a", False, None),
            (beta.api, beta.abi, beta.playstore, beta.device),
        )
        self.assertEqual(self.avd_dir / "test_beta_api_24.avd", beta.path)
        self.assertEqual(
            (None, "36.1", None, None), (gamma.path, gamma.api, gamma.abi, gamma.size)
        )

    def test_missing_avd_dir_lists_nothing(self):
        self.assertEqual([], emu.read_avds(self.home / "absent"))

    def test_avd_home_follows_the_variables(self):
        self.assertEqual(self.avd_dir, emu.avd_home({}, self.home))
        self.assertEqual(
            Path("/u/avd"), emu.avd_home({"ANDROID_USER_HOME": "/u"}, self.home)
        )
        self.assertEqual(
            Path("/e/avd"), emu.avd_home({"ANDROID_EMULATOR_HOME": "/e"}, self.home)
        )
        self.assertEqual(
            Path("/a"),
            emu.avd_home(
                {"ANDROID_AVD_HOME": "/a", "ANDROID_USER_HOME": "/u"}, self.home
            ),
        )

    def test_sdk_tool_latest_then_other_versions(self):
        sdk = self.home / "Android" / "Sdk"
        ancien = executable(sdk / "cmdline-tools" / "9.0" / "bin" / "avdmanager")
        self.assertEqual(ancien, emu.sdk_tool("avdmanager", {}, self.home))
        recent = executable(sdk / "cmdline-tools" / "latest" / "bin" / "avdmanager")
        self.assertEqual(recent, emu.sdk_tool("avdmanager", {}, self.home))
        self.assertIsNone(emu.sdk_tool("sdkmanager", {}, self.home))


class LesProcessus(unittest.TestCase):
    def test_parse_ps_keeps_the_emulator_programs(self):
        procs = emu.parse_ps(PS)
        self.assertEqual(
            {"Test_Alpha_API_33", "Test_Beta_API_24", "Test_Gamma"}, set(procs)
        )
        self.assertEqual(
            emu.ProcInfo(pid=4242, uptime=15100, rss_kb=3300000),
            procs["Test_Alpha_API_33"],
        )
        self.assertEqual(4400, procs["Test_Gamma"].pid)

    def test_ps_failure_is_empty(self):
        self.assertEqual({}, emu.emulator_processes(run=FauxRun(lambda a: (1, ""))))

    def test_screen_size_prefers_the_override(self):
        self.assertEqual("720x1280", emu.parse_screen_size(WM_SIZE))
        self.assertEqual("1080x1920", emu.parse_screen_size("Physical size: 1080x1920"))
        self.assertIsNone(emu.parse_screen_size("error: device offline"))

    def test_screen_size_never_targets_a_phone(self):
        run = FauxRun(lambda a: (0, WM_SIZE))
        self.assertIsNone(emu.screen_size(USB, run=run))
        self.assertEqual([], run.appels)


class LesEtats(unittest.TestCase):
    def test_statuses_running_first_and_phone_untouched(self):
        avds = [
            emu.AvdInfo("Test_Alpha_API_33", api="33"),
            emu.AvdInfo("Test_Beta_API_24", api="24"),
            emu.AvdInfo("Test_Omega", api="30"),
        ]
        run = FauxRun(reponses_poste)
        resultats = emu.statuses(avds, adb="adb", run=run)
        self.assertEqual(
            [
                ("Test_Alpha_API_33", "ready", "emulator-5554"),
                ("Test_Beta_API_24", "booting", "emulator-5556"),
                ("Test_Gamma", "no_adb", None),
                ("Test_Omega", "stopped", None),
            ],
            [(s.name, s.state, s.serial) for s in resultats],
        )
        alpha, beta, gamma, omega = resultats
        self.assertEqual(
            ("120.0.6099.230", "720x1280", 4242, 15100, 3300000),
            (alpha.webview, alpha.screen, alpha.pid, alpha.uptime, alpha.rss_kb),
        )
        self.assertEqual((None, None, 4300), (beta.webview, beta.screen, beta.pid))
        self.assertIsNone(gamma.avd)
        self.assertIsNone(omega.pid)
        self.assertNotIn(USB, run.series())
        # Un émulateur qui démarre ne reçoit que la question du démarrage.
        self.assertEqual(
            [
                ["adb", "-s", "emulator-5556", "emu", "avd", "name"],
                [
                    "adb",
                    "-s",
                    "emulator-5556",
                    "shell",
                    "getprop",
                    "sys.boot_completed",
                ],
            ],
            [a for a in run.appels if "emulator-5556" in a],
        )

    def test_without_adb_only_ps_runs(self):
        run = FauxRun(reponses_poste)
        resultats = emu.statuses([emu.AvdInfo("Test_Alpha_API_33")], adb=None, run=run)
        self.assertEqual([["ps", "-ww", "-eo", "pid=,etimes=,rss=,args="]], run.appels)
        self.assertEqual("no_adb", resultats[0].state)


class LEnvironnement(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.sdk = self.home / "Android" / "Sdk"

    def verifs(self, **kw):
        options = {
            "kvm": self.home / "kvm",
            "access": lambda p, m: True,
            "free": lambda p: 100 * 1024**3,
            "adb_path": lambda environ, home: "/sdk/platform-tools/adb",
        }
        options.update(kw)
        return {v.label: v for v in emu.environment({}, self.home, **options)}

    def test_everything_missing_gives_advice(self):
        verifs = self.verifs(adb_path=lambda environ, home: None)
        self.assertEqual(
            [
                emu.CHECK_KVM,
                emu.CHECK_SDK,
                emu.CHECK_EMULATOR,
                "sdkmanager",
                "avdmanager",
                "adb",
            ],
            list(verifs),
        )
        for verif in verifs.values():
            with self.subTest(label=verif.label):
                self.assertFalse(verif.ok)
                self.assertTrue(verif.advice)
        self.assertEqual(emu.KVM_MISSING, verifs[emu.CHECK_KVM].advice)

    def test_complete_sdk_and_low_disk(self):
        (self.home / "kvm").touch()
        executable(self.sdk / "emulator" / "emulator")
        for outil in ("sdkmanager", "avdmanager"):
            executable(self.sdk / "cmdline-tools" / "latest" / "bin" / outil)
        verifs = self.verifs(free=lambda p: 2 * 1024**3)
        echecs = [v.label for v in verifs.values() if not v.ok]
        self.assertEqual([emu.CHECK_DISK], echecs)
        self.assertEqual("2.0G", verifs[emu.CHECK_DISK].detail)
        self.assertEqual(
            str(self.sdk / "emulator" / "emulator"), verifs[emu.CHECK_EMULATOR].detail
        )

    def test_kvm_denied(self):
        (self.home / "kvm").touch()
        verifs = self.verifs(access=lambda p, m: False)
        self.assertEqual(emu.KVM_DENIED, verifs[emu.CHECK_KVM].advice)

    def test_every_message_is_translated(self):
        for cle in (
            emu.KVM_MISSING,
            emu.KVM_DENIED,
            emu.CHECK_KVM,
            emu.CHECK_SDK,
            emu.CHECK_EMULATOR,
            emu.CHECK_DISK,
            emu.SDK_MISSING,
            emu.EMULATOR_MISSING,
            emu.CMDLINE_TOOLS_MISSING,
            emu.ADB_MISSING,
            emu.DISK_LOW,
        ):
            with self.subTest(cle=cle):
                entree = todo_i18n.TRANSLATIONS[cle]
                self.assertTrue(entree["fr"] and entree["en"])


class LesFormats(unittest.TestCase):
    def test_size(self):
        self.assertEqual("?", emu.format_size(None))
        self.assertEqual("512", emu.format_size(512))
        self.assertEqual("1.5K", emu.format_size(1536))
        self.assertEqual("5.1G", emu.format_size(int(5.1 * 1024**3)))

    def test_uptime(self):
        self.assertEqual("?", emu.format_uptime(None))
        self.assertEqual("45s", emu.format_uptime(45))
        self.assertEqual("12m", emu.format_uptime(12 * 60 + 5))
        self.assertEqual("4h07m", emu.format_uptime(4 * 3600 + 7 * 60))


class LeMenu(unittest.TestCase):
    """[17] État des émulateurs, joué sur un TODO sans __init__."""

    def setUp(self):
        pile = contextlib.ExitStack()
        self.addCleanup(pile.close)
        pile.callback(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "fr"
        self.todo = TODO.__new__(TODO)

    def jouer(self, instantane):
        sortie = io.StringIO()
        with (
            mock.patch.object(emu, "snapshot", return_value=instantane),
            mock.patch.object(subprocess, "run", side_effect=AssertionError("run")),
            contextlib.redirect_stdout(sortie),
        ):
            self.todo._mobile_emulators_status()
        return sortie.getvalue()

    def test_table_then_environment(self):
        instantane = emu.Snapshot(
            statuses=[
                emu.EmulatorStatus(
                    "Test_Alpha_API_33",
                    emu.AvdInfo(
                        "Test_Alpha_API_33",
                        api="33",
                        abi="x86_64",
                        playstore=True,
                        device="test_device",
                        size=5 * 1024**3,
                    ),
                    state="ready",
                    serial="emulator-5554",
                    pid=4242,
                    uptime=3700,
                    rss_kb=3 * 1024**2,
                    webview="120.0.6099.230",
                    screen="1080x1920",
                ),
                emu.EmulatorStatus(
                    "Test_Omega", emu.AvdInfo("Test_Omega", api="30", abi="x86")
                ),
            ],
            checks=[
                emu.Check(emu.CHECK_KVM, True, "/dev/kvm"),
                emu.Check("avdmanager", False, "", emu.CMDLINE_TOOLS_MISSING),
            ],
            avd_dir=Path("/inventé/avd"),
        )
        sortie = self.jouer(instantane)
        lignes = sortie.splitlines()
        alpha = next(i for i, l in enumerate(lignes) if "Test_Alpha_API_33" in l)
        omega = next(i for i, l in enumerate(lignes) if "Test_Omega" in l)
        self.assertLess(alpha, omega)
        for attendu in (
            "prêt",
            "emulator-5554",
            "4242",
            "1h01m",
            "3.0G",
            "5.0G",
            "120.0.6099.230",
            "1080x1920",
        ):
            self.assertIn(attendu, lignes[alpha])
        self.assertIn("arrêté", lignes[omega])
        self.assertIn(todo_i18n.TRANSLATIONS[emu.CHECK_KVM]["fr"], sortie)
        self.assertIn(todo_i18n.TRANSLATIONS[emu.CMDLINE_TOOLS_MISSING]["fr"], sortie)

    def test_no_avd_names_the_directory(self):
        sortie = self.jouer(emu.Snapshot([], [], Path("/inventé/avd")))
        self.assertIn("/inventé/avd", sortie)


class Horloge:
    """Une horloge et un sommeil doublés : `sleep` avance `clock`."""

    def __init__(self):
        self.t = 0.0

    def clock(self):
        return self.t

    def sleep(self, secondes):
        self.t += secondes


# La vraie fonction, gardée avant que les tests du menu ne la doublent.
STOP_AND_WAIT = emu.stop_and_wait

QEMU = (
    " 4242  100 3300000 /sdk/emulator/qemu/linux-x86_64/qemu-system-x86_64"
    " -avd Test_Alpha_API_33 -no-window\n"
)


class LeLancement(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.racine = Path(self.tmp.name)

    def test_argv_options(self):
        self.assertEqual(
            ["/e", "-avd", "Test_A", "-no-boot-anim"],
            emu.start_argv("/e", "Test_A"),
        )
        self.assertEqual(
            [
                "/e",
                "-avd",
                "Test_A",
                "-no-boot-anim",
                "-no-window",
                "-no-snapshot-load",
            ],
            emu.start_argv("/e", "Test_A", window=False, cold_boot=True),
        )

    def test_names_refused_before_launch(self):
        popen = mock.Mock()
        for avd, prefix in (
            ("Test_Alpha", emu.AVD_PREFIX),
            ("-no-window", None),
            ("../x", None),
            ("a/b", None),
            ("", None),
        ):
            with self.subTest(avd=avd), self.assertRaises(ValueError):
                emu.start_emulator("/e", avd, popen=popen, prefix=prefix)
        popen.assert_not_called()
        emu.start_emulator("/e", "Test_Alpha", popen=popen, prefix=None)
        popen.assert_called_once()

    def test_detached_with_a_private_log(self):
        journal = emu.log_path(self.racine, "Test_Alpha")
        self.assertEqual(
            self.racine / "private" / "mobile" / "emulators" / "Test_Alpha.log",
            journal,
        )
        for dossier in (journal.parent, journal.parent.parent):
            self.assertEqual(0o700, stat.S_IMODE(dossier.stat().st_mode))
        popen = mock.Mock()
        emu.start_emulator(
            "/e", "Test_Alpha", popen=popen, log=journal, window=False, prefix=None
        )
        argv, options = popen.call_args
        self.assertIn("-no-window", argv[0])
        self.assertTrue(options["start_new_session"])
        self.assertEqual(subprocess.STDOUT, options["stderr"])
        self.assertEqual(0o600, stat.S_IMODE(journal.stat().st_mode))
        with self.assertRaises(ValueError):
            emu.log_path(self.racine, "../x")

    def test_log_tail(self):
        chemin = self.racine / "e.log"
        chemin.write_text("".join(f"l{i}\n" for i in range(30)), encoding="utf-8")
        self.assertEqual(["l28", "l29"], emu.log_tail(chemin, 2))
        self.assertEqual([], emu.log_tail(self.racine / "absent.log"))

    def test_remembered_options(self):
        memoire = {"address": "x"}
        nouveau = emu.remember_options(memoire, "Test_Alpha", False, True)
        self.assertEqual({"address": "x"}, memoire)
        self.assertEqual((False, True), emu.remembered_options(nouveau, "Test_Alpha"))
        self.assertIsNone(emu.remembered_options(nouveau, "Test_Beta"))
        self.assertIsNone(
            emu.remembered_options(
                {"emulators": {"Test_Alpha": {"window": "oui"}}}, "Test_Alpha"
            )
        )


class Proc:
    """Un Popen doublé : `poll` rend None, puis `code` après `tours`."""

    def __init__(self, code=None, tours=0):
        self.code, self.tours, self.returncode = code, tours, None

    def poll(self):
        if self.code is None or self.tours > 0:
            self.tours -= 1
            return None
        self.returncode = self.code
        return self.code


class LAttenteDuDemarrage(unittest.TestCase):
    def poste(self, vu_apres=1, pret_apres=2, ps=""):
        """adb ne voit l'émulateur qu'au tour `vu_apres`, prêt au tour
        `pret_apres` ; `ps` est la sortie de ps."""
        tours = {"devices": 0, "boot": 0}

        def repondre(argv):
            if argv[0] == "ps":
                return 0, ps
            if argv[1:] == ["devices", "-l"]:
                tours["devices"] += 1
                if tours["devices"] <= vu_apres:
                    return 0, "List of devices attached\n"
                return 0, "List of devices attached\nemulator-5554 offline\n"
            if argv[3:] == ["emu", "avd", "name"]:
                return 0, "Test_Alpha\nOK\n"
            if argv[3:] == ["shell", "getprop", "sys.boot_completed"]:
                tours["boot"] += 1
                return 0, "1\n" if tours["boot"] >= pret_apres else "\n"
            raise AssertionError(argv)

        return FauxRun(repondre)

    def attendre(self, run, proc=None, timeout=300):
        horloge = Horloge()
        vus = []
        issue = emu.wait_started(
            "Test_Alpha",
            proc,
            run=run,
            timeout=timeout,
            clock=horloge.clock,
            sleep=horloge.sleep,
            progress=lambda secondes, serial: vus.append(serial),
        )
        return issue, vus

    def test_ready(self):
        issue, vus = self.attendre(self.poste(), Proc())
        self.assertEqual(("ready", "emulator-5554"), issue)
        self.assertEqual([None, "emulator-5554"], vus)

    def test_exited_in_error(self):
        issue, _vus = self.attendre(self.poste(vu_apres=99), Proc(code=1, tours=1))
        self.assertEqual(("exited", None), issue)

    def test_launcher_gone_but_emulator_alive(self):
        ps = QEMU.replace("Test_Alpha_API_33", "Test_Alpha")
        issue, _vus = self.attendre(self.poste(ps=ps), Proc(code=0))
        self.assertEqual("ready", issue[0])

    def test_launcher_gone_with_its_emulator(self):
        issue, _vus = self.attendre(self.poste(), Proc(code=0))
        self.assertEqual(("exited", None), issue)

    def test_timeout(self):
        issue, vus = self.attendre(self.poste(pret_apres=10**6), Proc(), timeout=10)
        self.assertEqual(("timeout", "emulator-5554"), issue)
        self.assertLessEqual(len(vus), 7)


class LArret(unittest.TestCase):
    def poste(self, kill_ok=True, ps_apres=(QEMU, "")):
        """`adb emu kill` réussit selon `kill_ok` ; `ps -p 4242` rend
        tour à tour les sorties de `ps_apres`, la dernière ensuite."""
        sorties = list(ps_apres)

        def repondre(argv):
            if argv[0] == "ps":
                self.assertEqual(["-p", "4242"], argv[-2:])
                sortie = sorties.pop(0) if len(sorties) > 1 else sorties[0]
                return (0, sortie) if sortie else (1, "")
            if argv[3:] == ["emu", "kill"]:
                return (0, "OK\n") if kill_ok else (1, "error: no emulator\n")
            raise AssertionError(argv)

        return FauxRun(repondre)

    def arreter(self, run, serial="emulator-5554", pid=4242, kill=None):
        horloge = Horloge()
        kill = kill or mock.Mock()
        resultat = emu.stop_and_wait(
            "Test_Alpha_API_33",
            serial=serial,
            pid=pid,
            run=run,
            kill=kill,
            clock=horloge.clock,
            sleep=horloge.sleep,
        )
        return resultat, kill

    def test_console_stops_it(self):
        (arrete, moyen, _m), kill = self.arreter(self.poste())
        self.assertEqual((True, "console"), (arrete, moyen))
        kill.assert_not_called()

    def test_sigterm_to_its_own_pid_when_the_console_fails(self):
        run = self.poste(kill_ok=False, ps_apres=(QEMU, QEMU, ""))
        (arrete, moyen, _m), kill = self.arreter(run)
        self.assertEqual((True, "sigterm"), (arrete, moyen))
        kill.assert_called_once_with(4242, signal.SIGTERM)

    def test_sigterm_when_the_console_is_ignored(self):
        run = self.poste(ps_apres=(QEMU,))
        (arrete, moyen, _m), kill = self.arreter(run)
        self.assertEqual((False, "sigterm"), (arrete, moyen))
        kill.assert_called_once_with(4242, signal.SIGTERM)

    def test_reused_pid_gets_no_signal(self):
        autre = " 4242  100 1000 python3 outil.py -avd Test_Alpha_API_33\n"
        run = self.poste(kill_ok=False, ps_apres=(autre,))
        (arrete, _moyen, _m), kill = self.arreter(run)
        self.assertTrue(arrete)
        kill.assert_not_called()

    def test_without_adb_serial_only_sigterm(self):
        run = self.poste(ps_apres=(QEMU, ""))
        (arrete, moyen, _m), kill = self.arreter(run, serial=None)
        self.assertEqual((True, "sigterm"), (arrete, moyen))
        self.assertFalse([a for a in run.appels if a[0] != "ps"])
        kill.assert_called_once_with(4242, signal.SIGTERM)

    def test_phone_serial_refused_before_any_command(self):
        run = FauxRun(lambda argv: (_ for _ in ()).throw(AssertionError(argv)))
        kill = mock.Mock()
        for serial in (USB, "192.0.2.10:5555", "emulator-5554\n"):
            with self.subTest(serial=serial), self.assertRaises(ValueError):
                self.arreter(run, serial=serial, kill=kill)
        self.assertEqual([], run.appels)
        kill.assert_not_called()


class LeMenuDemarrerArreter(unittest.TestCase):
    """[18]-[21] du menu Mobile, joués sur un TODO sans __init__."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.racine = Path(self.tmp.name)
        pile = contextlib.ExitStack()
        self.addCleanup(pile.close)
        pile.callback(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "fr"
        pile.enter_context(mock.patch.object(mobile_menu, "RACINE", self.racine))
        pile.enter_context(
            mock.patch.object(subprocess, "run", side_effect=AssertionError("run"))
        )
        pile.enter_context(
            mock.patch.object(subprocess, "Popen", side_effect=AssertionError("Popen"))
        )
        pile.enter_context(
            mock.patch.object(emu, "emulator_path", return_value=Path("/sdk/emu"))
        )
        pile.enter_context(mock.patch.object(emu, "kvm_problem", return_value=None))
        pile.enter_context(
            mock.patch.object(mobile_adb, "adb_path", return_value="adb")
        )
        pile.enter_context(mock.patch.dict(os.environ, {"DISPLAY": ":0"}))
        self.start = pile.enter_context(mock.patch.object(emu, "start_emulator"))
        self.wait = pile.enter_context(
            mock.patch.object(
                emu, "wait_started", return_value=("ready", "emulator-5554")
            )
        )
        self.stop = pile.enter_context(
            mock.patch.object(emu, "stop_and_wait", return_value=(True, "console", ""))
        )
        self.todo = TODO.__new__(TODO)
        self.todo._mobile_emulator_statuses = lambda: [
            emu.EmulatorStatus(
                "Test_Alpha_API_33",
                emu.AvdInfo("Test_Alpha_API_33", api="33"),
                state="ready",
                serial="emulator-5554",
                pid=4242,
            ),
            emu.EmulatorStatus("Test_Gamma", None, state="no_adb", pid=4400),
            emu.EmulatorStatus("Test_Omega", emu.AvdInfo("Test_Omega", api="30")),
        ]

    def jouer(self, methode, reponses):
        sortie = io.StringIO()
        with (
            mock.patch("builtins.input", side_effect=reponses),
            contextlib.redirect_stdout(sortie),
        ):
            getattr(self.todo, methode)()
        return sortie.getvalue()

    def test_start_a_stopped_avd(self):
        sortie = self.jouer("_mobile_emulator_start", ["1", "o", "o"])
        self.assertIn("[1] Test_Omega", sortie)
        self.assertNotIn("Test_Alpha", sortie)
        journal = self.racine / "private" / "mobile" / "emulators" / "Test_Omega.log"
        self.start.assert_called_once_with(
            Path("/sdk/emu"),
            "Test_Omega",
            log=journal,
            window=False,
            cold_boot=True,
            prefix=None,
        )
        self.assertIn("Test_Omega est prêt sur emulator-5554", sortie)
        memoire = mobile_adb.load_memory(self.racine)
        self.assertEqual((False, True), emu.remembered_options(memoire, "Test_Omega"))
        fichier = mobile_adb.memory_path(self.racine)
        self.assertEqual(0o600, stat.S_IMODE(fichier.stat().st_mode))

    def test_no_display_means_headless(self):
        with mock.patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            self.jouer("_mobile_emulator_start", ["1", ""])
        self.assertFalse(self.start.call_args.kwargs["window"])

    def test_ctrl_c_leaves_it_booting(self):
        self.wait.side_effect = KeyboardInterrupt
        sortie = self.jouer("_mobile_emulator_start", ["1", "", ""])
        self.assertIn("continue de démarrer", sortie)
        self.stop.assert_not_called()

    def test_exit_shows_the_log(self):
        self.wait.return_value = ("exited", None)
        journal = emu.log_path(self.racine, "Test_Omega")
        journal.write_text("init\nFATAL: no space\n", encoding="utf-8")
        sortie = self.jouer("_mobile_emulator_start", ["1", "", ""])
        self.assertIn("FATAL: no space", sortie)

    def test_invalid_avd_name_starts_nothing(self):
        self.start.side_effect = AssertionError("start")
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            self.todo._mobile_emulator_launch(Path("/sdk/emu"), "../x", True, False)
        self.assertIn("n'a pas pu démarrer", sortie.getvalue())
        self.assertFalse((self.racine / "private").exists())

    def test_kvm_problem_starts_nothing(self):
        with mock.patch.object(emu, "kvm_problem", return_value=emu.KVM_DENIED):
            sortie = self.jouer("_mobile_emulator_start", [])
        self.assertIn(todo_i18n.TRANSLATIONS[emu.KVM_DENIED]["fr"], sortie)
        self.start.assert_not_called()

    def test_stop_one(self):
        sortie = self.jouer("_mobile_emulator_stop", ["2"])
        self.assertNotIn("Test_Omega", sortie)
        self.stop.assert_called_once_with(
            "Test_Gamma", serial=None, pid=4400, adb="adb"
        )
        self.assertIn("Test_Gamma arrêté par sa console", sortie)

    def test_stop_all_confirmed(self):
        self.jouer("_mobile_emulators_stop_all", [""])
        self.stop.assert_not_called()
        self.jouer("_mobile_emulators_stop_all", ["o"])
        self.assertEqual(
            ["Test_Alpha_API_33", "Test_Gamma"],
            [c.args[0] for c in self.stop.call_args_list],
        )

    def test_restart_with_the_remembered_options(self):
        mobile_adb.save_memory(
            self.racine,
            emu.remember_options({}, "Test_Alpha_API_33", False, True),
        )
        sortie = self.jouer("_mobile_emulator_restart", ["1", ""])
        self.assertIn("sans fenêtre, démarrage à froid", sortie)
        self.stop.assert_called_once_with(
            "Test_Alpha_API_33", serial="emulator-5554", pid=4242, adb="adb"
        )
        options = self.start.call_args.kwargs
        self.assertEqual((False, True), (options["window"], options["cold_boot"]))

    def test_restart_asks_without_a_record(self):
        self.jouer("_mobile_emulator_restart", ["1", "", ""])
        options = self.start.call_args.kwargs
        self.assertEqual((True, False), (options["window"], options["cold_boot"]))

    def test_restart_starts_nothing_when_the_stop_fails(self):
        self.stop.return_value = (False, "sigterm", "")
        sortie = self.jouer("_mobile_emulator_restart", ["1", "", ""])
        self.assertIn("Redémarrage annulé", sortie)
        self.start.assert_not_called()

    def test_phone_serial_refused_by_the_menu(self):
        self.stop.side_effect = STOP_AND_WAIT
        statut = emu.EmulatorStatus("Test_Alpha", state="ready", serial=USB, pid=1)
        with mock.patch.object(os, "kill", side_effect=AssertionError("kill")):
            sortie = io.StringIO()
            with contextlib.redirect_stdout(sortie):
                self.assertFalse(self.todo._mobile_emulator_halt(statut))
        self.assertIn("not an emulator serial", sortie.getvalue())

    def test_every_new_message_is_translated(self):
        for cle in (
            "Start an emulator",
            "Stop an emulator",
            "Restart an emulator",
            "Stop all emulators",
        ):
            with self.subTest(cle=cle):
                entree = todo_i18n.TRANSLATIONS[cle]
                self.assertTrue(entree["fr"] and entree["en"])


if __name__ == "__main__":
    unittest.main()
