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
  émulateur qui ne s'est pas arrêté ; l'arrêt montre sa progression, et
  Ctrl+C pendant l'arrêt rend la main au menu sans rien relancer ;
- l'état tient dans 100 colonnes, sans les colonnes vides à chaque
  ligne, et dit le moteur de rendu de chaque émulateur prêt, lu dans la
  ligne `GLES:` de dumpsys SurfaceFlinger : GPU, SwiftShader ou « ? » ;
  une ligne `GLES:` vide ne prend pas la suivante ;
- l'état dit aussi le mode de rendu de chaque AVD : celui de la ligne de
  commande d'un émulateur en marche (/proc/<pid>/cmdline, qui doit
  porter l'AVD), celui retenu pour le prochain démarrage d'un AVD
  arrêté, « auto » sans lui ;
- le mode de rendu passe `-gpu host`, `-gpu swiftshader_indirect` ou
  rien (auto) ; le rendu par le GPU exige une fenêtre, et XWayland
  (DISPLAY) dans une session Wayland, où il passe par lui ; sans eux, il
  n'est pas proposé, et un mode retenu, au redémarrage comme à
  l'effacement, cède la place à auto ; le dernier choix d'un AVD revient
  par Entrée ; outils, images et espace libre se lisent dans le même
  SDK ;
- les images système installées se lisent dans le dossier du SDK, une
  installation interrompue ne compte pas, et la taille d'un paquet vient
  du cache de sdkmanager, sans réseau ;
- avdmanager crée et supprime sans attendre le terminal, et refuse, avant
  toute commande, un nom, un paquet ou un profil invalides ; le config.ini
  garde ses autres lignes et ses droits ;
- aucun profil n'est imposé : l'AVD copie le téléphone de référence,
  l'unique en USB, sinon l'unique en Wi-Fi, jamais un émulateur ; le
  téléphone ne reçoit que des lectures, la taille et la densité forcées
  l'emportent sur les physiques ; son modèle donne le profil, ou un profil
  générique reçoit son écran dans le config.ini ; l'image de son API est
  proposée ; plusieurs téléphones ou aucun font demander, sans défaut, et
  Entrée seule ne crée rien ;
- le mode de navigation se pose sur un `emulator-<port>` seul, une fois,
  au premier démarrage prêt, puis de nouveau après un effacement ;
- supprimer et effacer ne visent qu'un AVD arrêté et ne partent qu'après
  que son nom a été retapé, ps relu juste avant, illisible valant refus ; télécharger montre le paquet et sa taille,
  demande, puis laisse sdkmanager au terminal, qui demande la licence ;
- l'application ne s'installe que par `adb install -r` sur un émulateur
  prêt, et seulement quand l'APK porte les bibliothèques natives de son
  ABI ; une autre signature ne mène à aucune désinstallation ;
- lancer, capturer l'écran et ouvrir le Play Store refusent un numéro de
  série hors `emulator-<port>` avant toute commande, et un nom de paquet
  qui n'en est pas un ; une capture va sous `private/mobile/screenshots/`
  (dossier 0700, fichier 0600) et ne s'écrit que si adb rend un PNG ;
- la page WebView du Play Store ne s'ouvre que sur une image qui le porte ;
  sans lui, le menu propose une image google_apis_playstore ;
- les instantanés et la simulation refusent, avant toute commande, un
  numéro de série hors `emulator-<port>`, un nom d'instantané hors
  [A-Za-z0-9_-], un profil réseau inconnu et un niveau de batterie hors
  0-100 ; une ligne `KO` de la console fait échouer, adb sortant en 0 ;
- remplacer ou supprimer un instantané ne part qu'après que son nom a été
  retapé, charger qu'après un oui ; la simulation montre l'état avant et
  après chaque action, et le retour à la normale va au bout malgré un
  échec.
"""

import contextlib
import dataclasses
import datetime
import io
import os
import signal
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
sys.argv = ["todo.py"]

from script.todo import mobile_adb, mobile_bench, mobile_menu, todo_i18n  # noqa: E402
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

# La ligne GLES d'un émulateur qui rend par le GPU du poste, puis celle d'un
# émulateur qui rend par SwiftShader, chacune sous l'en-tête homonyme que
# dumpsys SurfaceFlinger écrit avant elle.
GLES_GPU = (
    "GLES: Google (Intel), Android Emulator OpenGL ES Translator"
    " (Mesa Intel(R) UHD Graphics 620 (KBL GT2)),"
    " OpenGL ES 3.0 (4.6 (Core Profile) Mesa 22.3.6)"
)
GLES_SWIFTSHADER = (
    "GLES: Google (Google Inc.), Android Emulator OpenGL ES Translator"
    " (Google SwiftShader), OpenGL ES 3.0 (OpenGL ES 3.0 SwiftShader 4.0.0.1)"
)
SURFACEFLINGER = f"Display 0\n ------------RE GLES (Ganesh)------------\n{GLES_GPU}\n"
MESA = "Mesa Intel(R) UHD Graphics 620 (KBL GT2)"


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
    if reste == ["shell", "dumpsys", "SurfaceFlinger"]:
        return 0, SURFACEFLINGER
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

    def test_the_sdk_of_a_tool_is_the_one_that_holds_it(self):
        sans_outils = self.home / "sdk_sans_outils"
        sans_outils.mkdir()
        sdk = self.home / "Android" / "Sdk"
        outil = executable(sdk / "cmdline-tools" / "latest" / "bin" / "avdmanager")
        environ = {"ANDROID_SDK_ROOT": str(sans_outils)}
        self.assertEqual(sans_outils, emu.sdk_root(environ, self.home))
        self.assertEqual(outil, emu.sdk_tool("avdmanager", environ, self.home))
        self.assertEqual(sdk, emu.sdk_of_tool(outil))
        with (
            mock.patch.dict(os.environ, environ, clear=True),
            mock.patch.object(Path, "home", return_value=self.home),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual((outil, sdk), TODO._mobile_emulator_sdk_tool("avdmanager"))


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

    def test_unreadable_ps_is_none_not_empty(self):
        self.assertIsNone(emu.emulator_processes(run=FauxRun(lambda a: (1, ""))))

        def panne(_argv, **_kw):
            raise OSError("ps")

        self.assertIsNone(emu.emulator_processes(run=panne))
        init = "    1      90000   12000 /sbin/init\n"
        self.assertEqual({}, emu.emulator_processes(run=FauxRun(lambda a: (0, init))))

    def test_boot_is_never_asked_to_a_phone(self):
        run = FauxRun(lambda a: (0, "1\n"))
        horloge = Horloge()
        for serial in (USB, "192.0.2.10:5555", "emulator-5554\n", None):
            with self.subTest(serial=serial):
                self.assertFalse(emu.boot_completed(serial, run=run))
                self.assertFalse(
                    emu.wait_boot(
                        serial, run=run, clock=horloge.clock, sleep=horloge.sleep
                    )
                )
        self.assertEqual([], run.appels)
        self.assertEqual(0, horloge.t)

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
        self.assertEqual((MESA, None), (alpha.renderer, beta.renderer))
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


class LeMoteurDeRendu(unittest.TestCase):
    def test_gles_line_of_a_gpu_swiftshader_or_nothing(self):
        self.assertEqual(GLES_GPU[len("GLES: ") :], emu.parse_gles(SURFACEFLINGER))
        self.assertEqual(MESA, emu.renderer_name(emu.parse_gles(SURFACEFLINGER)))
        nom = emu.renderer_name(emu.parse_gles(GLES_SWIFTSHADER))
        self.assertEqual("Google SwiftShader", nom)
        self.assertTrue(emu.is_software_renderer(nom))
        self.assertFalse(emu.is_software_renderer(MESA))
        for vide in ("", "GLES:\n", " ------------RE GLES (Ganesh)------------\n"):
            with self.subTest(vide=vide):
                self.assertIsNone(emu.renderer_name(emu.parse_gles(vide)))

    def test_an_empty_gles_line_does_not_take_the_next_one(self):
        texte = "GLES:\nGoogle (Intel), Faux moteur, OpenGL ES 3.0\n"
        self.assertIsNone(emu.parse_gles(texte))
        self.assertIsNone(emu.renderer_name(emu.parse_gles(texte)))
        self.assertEqual("a, b, c", emu.parse_gles("  GLES: \ta, b, c \t\nsuite\n"))

    def test_a_device_renderer_outside_the_translator(self):
        gles = "GLES: ARM, Mali-G78 MP20, OpenGL ES 3.2 v1.r32p1"
        self.assertEqual("Mali-G78 MP20", emu.renderer_name(emu.parse_gles(gles)))

    def test_read_on_an_emulator_only_with_a_short_timeout(self):
        delais = []

        def run(argv, **kw):
            delais.append(kw["timeout"])
            return Resultat(0, SURFACEFLINGER)

        self.assertEqual(MESA, emu.renderer("emulator-5554", run=run))
        self.assertEqual([emu.RENDERER_TIMEOUT], delais)
        self.assertLessEqual(emu.RENDERER_TIMEOUT, 15)
        refus = FauxRun(lambda argv: (_ for _ in ()).throw(AssertionError(argv)))
        self.assertIsNone(emu.renderer(USB, run=refus))
        self.assertEqual([], refus.appels)

    def test_unreadable_is_none(self):
        def expire(argv, **_kw):
            raise subprocess.TimeoutExpired(argv, 10)

        self.assertIsNone(emu.renderer("emulator-5554", run=expire))
        self.assertIsNone(
            emu.renderer("emulator-5554", run=FauxRun(lambda argv: (1, "")))
        )


def cmdline(*mots):
    """Les octets de /proc/<pid>/cmdline d'une ligne de commande."""
    return b"".join(m.encode() + b"\0" for m in mots)


class LeModeDeRenduEnMarche(unittest.TestCase):
    def test_mode_of_the_gpu_option(self):
        base = ["/sdk/qemu-system-x86_64", "-avd", "Test_A", "-no-boot-anim"]
        for option, attendu in (
            ([], "auto"),
            (["-gpu", "auto"], "auto"),
            (["-gpu", "host"], "hardware"),
            (["-gpu", "swiftshader_indirect"], "software"),
            (["-gpu", "swangle_indirect"], "software"),
            (["-gpu", "swiftshader"], "software"),
            (["-gpu", "guest"], "guest"),
        ):
            with self.subTest(option=option):
                self.assertEqual(attendu, emu.gpu_mode_of(base + option))
        self.assertIsNone(emu.gpu_option(base + ["-gpu"]))

    def test_read_from_proc_cmdline_of_that_avd_only(self):
        lus = []

        def lire(pid):
            lus.append(pid)
            return cmdline("/sdk/emulator", "-avd", "Test_A", "-gpu", "host")

        self.assertEqual("hardware", emu.process_gpu_mode(4242, "Test_A", read=lire))
        self.assertEqual([4242], lus)
        # Un PID repris par un autre AVD ou un autre programme : rien.
        self.assertIsNone(emu.process_gpu_mode(4242, "Test_B", read=lire))
        autre = cmdline("python3", "outil.py")
        self.assertIsNone(emu.process_gpu_mode(1, "Test_A", read=lambda _p: autre))
        arobase = cmdline("/sdk/emulator", "@Test_A")
        self.assertEqual(
            "auto", emu.process_gpu_mode(1, "Test_A", read=lambda _p: arobase)
        )

    def test_unreadable_or_empty_is_none(self):
        def disparu(_pid):
            raise FileNotFoundError("/proc/1/cmdline")

        self.assertIsNone(emu.process_gpu_mode(1, "Test_A", read=disparu))
        self.assertIsNone(emu.process_gpu_mode(1, "Test_A", read=lambda _p: b""))

    def test_statuses_carry_the_mode_of_each_process(self):
        lignes = {
            4242: cmdline("qemu-system-x86_64", "-avd", "Test_Alpha_API_33"),
            4300: cmdline(
                "qemu-system-x86_64", "-avd", "Test_Beta_API_24", "-gpu", "host"
            ),
            4400: cmdline("emulator", "@Test_Gamma", "-gpu", "swiftshader_indirect"),
        }
        resultats = emu.statuses(
            [emu.AvdInfo("Test_Omega")],
            run=FauxRun(reponses_poste),
            cmdline=lambda pid: lignes[pid],
        )
        self.assertEqual(
            {
                "Test_Alpha_API_33": "auto",
                "Test_Beta_API_24": "hardware",
                "Test_Gamma": "software",
                "Test_Omega": None,
            },
            {s.name: s.gpu_mode for s in resultats},
        )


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
            "render_nodes": lambda: ["/dev/dri/renderD128"],
        }
        options.update(kw)
        return {v.label: v for v in emu.environment({}, self.home, **options)}

    def test_everything_missing_gives_advice(self):
        verifs = self.verifs(
            adb_path=lambda environ, home: None, render_nodes=lambda: []
        )
        self.assertEqual(
            [
                emu.CHECK_KVM,
                emu.CHECK_SDK,
                emu.CHECK_EMULATOR,
                "sdkmanager",
                "avdmanager",
                "adb",
                emu.CHECK_GPU,
            ],
            list(verifs),
        )
        for verif in verifs.values():
            with self.subTest(label=verif.label):
                self.assertFalse(verif.ok)
                self.assertTrue(verif.advice)
        self.assertEqual(emu.KVM_MISSING, verifs[emu.CHECK_KVM].advice)
        self.assertEqual(emu.GPU_MISSING, verifs[emu.CHECK_GPU].advice)

    def test_host_gpu_render_nodes(self):
        noeuds = ["/dev/dri/renderD128", "/dev/dri/renderD129"]
        verif = self.verifs(render_nodes=lambda: noeuds)[emu.CHECK_GPU]
        self.assertTrue(verif.ok)
        self.assertEqual("/dev/dri/renderD128, /dev/dri/renderD129", verif.detail)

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
            emu.CHECK_GPU,
            emu.GPU_MISSING,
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
    """[18] État des émulateurs, joué sur un TODO sans __init__."""

    def setUp(self):
        pile = contextlib.ExitStack()
        self.addCleanup(pile.close)
        pile.callback(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "fr"
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.racine = Path(self.tmp.name)
        pile.enter_context(mock.patch.object(mobile_menu, "RACINE", self.racine))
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
        # L'AVD, son émulateur en marche dans le second tableau, puis son rendu.
        marche = " ".join(l for l in lignes if "Test_Alpha_API_33" in l)
        self.assertEqual(3, sum("Test_Alpha_API_33" in l for l in lignes))
        self.assertEqual(2, sum("Test_Omega" in l for l in lignes))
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
            self.assertIn(attendu, marche)
        self.assertIn("prêt", lignes[alpha])
        self.assertIn("arrêté", lignes[omega])
        self.assertIn(todo_i18n.TRANSLATIONS[emu.CHECK_KVM]["fr"], sortie)
        self.assertIn(todo_i18n.TRANSLATIONS[emu.CMDLINE_TOOLS_MISSING]["fr"], sortie)

    def test_mode_and_renderer_of_each_avd(self):
        def statut(nom, etat, mode=None, rendu=None):
            en_marche = etat != "stopped"
            return emu.EmulatorStatus(
                nom,
                emu.AvdInfo(nom, api="33"),
                state=etat,
                serial="emulator-5554" if en_marche else None,
                pid=1 if en_marche else None,
                uptime=60 if en_marche else None,
                rss_kb=1024 if en_marche else None,
                renderer=rendu,
                gpu_mode=mode,
            )

        statuts = [
            statut("Test_Gpu", "ready", "hardware", MESA),
            statut("Test_Logiciel", "ready", "auto", "Google SwiftShader"),
            statut("Test_Muet", "ready", "guest"),
            statut("Test_Illisible", "ready", None, MESA),
            statut("Test_Demarre", "booting", "software"),
            statut("Test_Sans_Adb", "no_adb", "auto"),
            statut("Test_Retenu", "stopped"),
            statut("Test_Neuf", "stopped"),
        ]
        mobile_adb.save_memory(
            self.racine,
            emu.remember_options({}, "Test_Retenu", True, False, "hardware"),
        )
        sortie = self.jouer(emu.Snapshot(statuts, [], Path("/inventé")))
        lignes = sortie.splitlines()
        debut = lignes.index("  Rendu graphique")
        rendus = {
            ligne.split()[0]: " ".join(ligne.split()[1:])
            for ligne in lignes[debut + 1 : debut + 1 + len(statuts)]
        }
        self.assertEqual(
            {
                "Test_Gpu": f"GPU matériel → {MESA}",
                "Test_Logiciel": "GPU auto → logiciel (SwiftShader)",
                "Test_Muet": "GPU guest → ?",
                "Test_Illisible": f"GPU ? → {MESA}",
                "Test_Demarre": "GPU logiciel → –",
                "Test_Sans_Adb": "GPU auto → ?",
                "Test_Retenu": "GPU matériel, au prochain démarrage",
                "Test_Neuf": "GPU auto, au prochain démarrage",
            },
            rendus,
        )
        todo_i18n._current_lang = "en"
        sortie = self.jouer(emu.Snapshot(statuts, [], Path("/inventé")))
        self.assertIn("GPU auto → software (SwiftShader)", sortie)
        self.assertIn("GPU hardware, at the next start", sortie)

    def test_the_table_fits_100_columns(self):
        long_ = "ERPLibre_API_36_play_2"
        statuts = [
            emu.EmulatorStatus(
                long_,
                emu.AvdInfo(
                    long_,
                    api="36.1",
                    abi="arm64-v8a",
                    playstore=True,
                    device="pixel_9_pro",
                    size=12 * 1024**3,
                ),
                state="ready",
                serial="emulator-5584",
                pid=4194303,
                uptime=99 * 3600,
                rss_kb=7 * 1024**2,
                webview="140.0.7339.207",
                screen="1344x2992",
                renderer=MESA,
                gpu_mode="hardware",
            ),
            emu.EmulatorStatus(
                "ERPLibre_API_29",
                emu.AvdInfo("ERPLibre_API_29", api="29", abi="x86_64"),
                state="no_adb",
                pid=4194302,
                uptime=5,
                rss_kb=1024,
            ),
        ]
        for langue in ("fr", "en"):
            with self.subTest(langue=langue):
                todo_i18n._current_lang = langue
                sortie = self.jouer(emu.Snapshot(statuts, [], Path("/inventé")))
                for ligne in sortie.splitlines():
                    self.assertLessEqual(len(ligne), 100, ligne)
                self.assertIn("140.0.7339.207", sortie)

    def test_columns_empty_for_every_row_are_dropped(self):
        statuts = [
            emu.EmulatorStatus(nom, emu.AvdInfo(nom, api="30", abi="x86_64"))
            for nom in ("Test_Omega", "Test_Psi")
        ]
        sortie = self.jouer(emu.Snapshot(statuts, [], Path("/inventé")))
        entete = sortie.splitlines()[1]
        self.assertIn("API", entete)
        for absent in ("Play", "PID", "WebView", "Série", "–"):
            self.assertNotIn(absent, sortie)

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

    def test_gpu_modes(self):
        for gpu, attendu in (
            ("auto", []),
            ("hardware", ["-gpu", "host"]),
            ("software", ["-gpu", "swiftshader_indirect"]),
        ):
            with self.subTest(gpu=gpu):
                argv = emu.start_argv("/e", "Test_A", gpu=gpu)
                self.assertEqual(attendu, argv[4:])
        self.assertNotIn("-gpu", emu.start_argv("/e", "Test_A"))
        self.assertEqual(
            ["-no-window", "-gpu", "swiftshader_indirect"],
            emu.start_argv("/e", "Test_A", window=False, gpu="software")[4:],
        )

    def test_headless_or_unknown_gpu_refused_before_launch(self):
        popen = mock.Mock()
        for window, gpu in ((False, "hardware"), (True, "host"), (True, "")):
            with self.subTest(gpu=gpu), self.assertRaises(ValueError):
                emu.start_emulator(
                    "/e", "Test_Alpha", popen=popen, window=window, gpu=gpu, prefix=None
                )
        popen.assert_not_called()

    def test_wayland_hardware_goes_through_xwayland(self):
        wayland = {"XDG_SESSION_TYPE": "wayland", "QT_QPA_PLATFORM": "wayland"}
        env = emu.start_env("hardware", wayland)
        self.assertEqual("xcb", env["QT_QPA_PLATFORM"])
        self.assertEqual("wayland", wayland["QT_QPA_PLATFORM"])
        self.assertIsNone(emu.start_env("software", wayland))
        self.assertIsNone(emu.start_env("auto", wayland))
        self.assertIsNone(emu.start_env("hardware", {"XDG_SESSION_TYPE": "x11"}))
        popen = mock.Mock()
        emu.start_emulator(
            "/e",
            "Test_Alpha",
            popen=popen,
            gpu="hardware",
            prefix=None,
            environ={"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0", "HOME": "/x"},
        )
        argv, options = popen.call_args
        self.assertEqual(["-gpu", "host"], argv[0][-2:])
        self.assertEqual(
            {
                "XDG_SESSION_TYPE": "wayland",
                "DISPLAY": ":0",
                "HOME": "/x",
                "QT_QPA_PLATFORM": "xcb",
            },
            options["env"],
        )
        popen.reset_mock()
        emu.start_emulator(
            "/e", "Test_Alpha", popen=popen, gpu="hardware", prefix=None, environ={}
        )
        self.assertNotIn("env", popen.call_args.kwargs)

    def test_hardware_under_wayland_needs_xwayland(self):
        sans_x = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"}
        self.assertTrue(emu.xwayland_missing(sans_x))
        self.assertFalse(emu.xwayland_missing({**sans_x, "DISPLAY": ":0"}))
        self.assertFalse(emu.xwayland_missing({"XDG_SESSION_TYPE": "x11"}))
        popen = mock.Mock()
        with self.assertRaises(ValueError):
            emu.start_emulator(
                "/e",
                "Test_Alpha",
                popen=popen,
                gpu="hardware",
                prefix=None,
                environ=sans_x,
            )
        popen.assert_not_called()
        emu.start_emulator(
            "/e",
            "Test_Alpha",
            popen=popen,
            gpu="software",
            prefix=None,
            environ=sans_x,
        )
        popen.assert_called_once()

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

    def test_remembered_gpu(self):
        self.assertEqual(
            "auto",
            emu.remembered_gpu(
                emu.remember_options({}, "Test_Alpha", True, False), "Test_Alpha"
            ),
        )
        memoire = emu.remember_options({}, "Test_Alpha", True, False, "hardware")
        self.assertEqual("hardware", emu.remembered_gpu(memoire, "Test_Alpha"))
        self.assertEqual((True, False), emu.remembered_options(memoire, "Test_Alpha"))
        self.assertIsNone(emu.remembered_gpu(memoire, "Test_Beta"))
        ancien = {"emulators": {"Test_Alpha": {"window": True, "cold_boot": False}}}
        self.assertIsNone(emu.remembered_gpu(ancien, "Test_Alpha"))
        faux = {"emulators": {"Test_Alpha": {"gpu": "host"}}}
        self.assertIsNone(emu.remembered_gpu(faux, "Test_Alpha"))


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
        `pret_apres` ; `ps` est la sortie de ps, None quand ps échoue."""
        tours = {"devices": 0, "boot": 0}

        def repondre(argv):
            if argv[0] == "ps":
                return (0, ps) if ps is not None else (1, "")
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

    def test_launcher_gone_and_ps_unreadable_keeps_waiting(self):
        issue, _vus = self.attendre(self.poste(ps=None), Proc(code=0))
        self.assertEqual("ready", issue[0])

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

    def test_progress_while_it_writes_its_snapshot(self):
        horloge = Horloge()
        vus = []
        emu.stop_and_wait(
            "Test_Alpha_API_33",
            serial="emulator-5554",
            pid=4242,
            run=self.poste(ps_apres=(QEMU, QEMU, "")),
            kill=mock.Mock(),
            clock=horloge.clock,
            sleep=horloge.sleep,
            progress=vus.append,
        )
        self.assertEqual([0, 1], vus)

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
    """[19]-[22] du menu Mobile, joués sur un TODO sans __init__."""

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
        sortie = self.jouer("_mobile_emulator_start", ["1", "o", "o", ""])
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
            wipe_data=False,
            gpu="auto",
        )
        self.assertIn("Test_Omega est prêt sur emulator-5554", sortie)
        memoire = mobile_adb.load_memory(self.racine)
        self.assertEqual((False, True), emu.remembered_options(memoire, "Test_Omega"))
        fichier = mobile_adb.memory_path(self.racine)
        self.assertEqual(0o600, stat.S_IMODE(fichier.stat().st_mode))

    def test_no_display_means_headless(self):
        with mock.patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            self.jouer("_mobile_emulator_start", ["1", "", ""])
        self.assertFalse(self.start.call_args.kwargs["window"])

    def test_gpu_hardware_with_a_window_then_proposed_again(self):
        sortie = self.jouer("_mobile_emulator_start", ["1", "", "", "2"])
        self.assertIn("[2] matériel : le GPU de l'ordinateur", sortie)
        self.assertIn("avec fenêtre, démarrage rapide, GPU matériel", sortie)
        self.assertEqual("hardware", self.start.call_args.kwargs["gpu"])
        memoire = mobile_adb.load_memory(self.racine)
        self.assertEqual("hardware", emu.remembered_gpu(memoire, "Test_Omega"))
        with mock.patch("builtins.input", side_effect=["1", "", "", ""]) as saisie:
            with contextlib.redirect_stdout(io.StringIO()):
                self.todo._mobile_emulator_start()
        self.assertEqual(
            "Numéro du rendu, Entrée pour GPU matériel : ", saisie.call_args.args[0]
        )
        self.assertEqual("hardware", self.start.call_args.kwargs["gpu"])

    def test_headless_offers_auto_and_software_only(self):
        mobile_adb.save_memory(
            self.racine,
            emu.remember_options({}, "Test_Omega", True, False, "hardware"),
        )
        sortie = self.jouer("_mobile_emulator_start", ["1", "o", "", "2"])
        self.assertNotIn("matériel :", sortie)
        self.assertIn("[2] logiciel : SwiftShader", sortie)
        self.assertIn("le mode matériel n'est pas proposé", sortie)
        options = self.start.call_args.kwargs
        self.assertEqual((False, "software"), (options["window"], options["gpu"]))
        mobile_adb.save_memory(
            self.racine,
            emu.remember_options({}, "Test_Omega", True, False, "hardware"),
        )
        self.jouer("_mobile_emulator_start", ["1", "o", "", "3"])
        self.assertEqual("auto", self.start.call_args.kwargs["gpu"])

    def test_wayland_hardware_is_announced(self):
        with mock.patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland"}):
            sortie = self.jouer("_mobile_emulator_start", ["1", "", "", "2"])
        self.assertIn("XWayland (QT_QPA_PLATFORM=xcb)", sortie)
        with mock.patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11"}):
            sortie = self.jouer("_mobile_emulator_start", ["1", "", "", "2"])
        self.assertNotIn("XWayland", sortie)

    def test_wayland_without_xwayland_offers_no_hardware(self):
        mobile_adb.save_memory(
            self.racine,
            emu.remember_options({}, "Test_Omega", True, False, "hardware"),
        )
        sans_x = {
            "XDG_SESSION_TYPE": "wayland",
            "DISPLAY": "",
            "WAYLAND_DISPLAY": "wayland-0",
        }
        with mock.patch.dict(os.environ, sans_x):
            sortie = self.jouer("_mobile_emulator_start", ["1", "", "", ""])
        self.assertNotIn("matériel :", sortie)
        self.assertIn("Session Wayland sans XWayland (DISPLAY vide)", sortie)
        self.assertIn("n'est pas proposé", sortie)
        options = self.start.call_args.kwargs
        self.assertEqual((True, "auto"), (options["window"], options["gpu"]))

    def test_restart_under_wayland_without_xwayland_gives_way_to_auto(self):
        mobile_adb.save_memory(
            self.racine,
            emu.remember_options({}, "Test_Alpha_API_33", True, False, "hardware"),
        )
        sans_x = {
            "XDG_SESSION_TYPE": "wayland",
            "DISPLAY": "",
            "WAYLAND_DISPLAY": "wayland-0",
        }
        with mock.patch.dict(os.environ, sans_x):
            sortie = self.jouer("_mobile_emulator_restart", ["1", ""])
        self.assertIn(
            "Session Wayland sans XWayland (DISPLAY vide) : le mode matériel cède"
            " la place à auto.",
            sortie,
        )
        options = self.start.call_args.kwargs
        self.assertEqual((True, "auto"), (options["window"], options["gpu"]))

    def test_ctrl_c_leaves_it_booting(self):
        self.wait.side_effect = KeyboardInterrupt
        sortie = self.jouer("_mobile_emulator_start", ["1", "", "", ""])
        self.assertIn("continue de démarrer", sortie)
        self.stop.assert_not_called()

    def test_exit_shows_the_log(self):
        self.wait.return_value = ("exited", None)
        journal = emu.log_path(self.racine, "Test_Omega")
        journal.write_text("init\nFATAL: no space\n", encoding="utf-8")
        sortie = self.jouer("_mobile_emulator_start", ["1", "", "", ""])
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
            "Test_Gamma", serial=None, pid=4400, adb="adb", progress=mock.ANY
        )
        self.assertIn("Test_Gamma arrêté par sa console", sortie)

    def test_stop_shows_its_progress(self):
        def arreter(_avd, **kw):
            kw["progress"](12)
            return True, "console", ""

        self.stop.side_effect = arreter
        sortie = self.jouer("_mobile_emulator_stop", ["2"])
        self.assertIn("12 s, attente de l'arrêt de Test_Gamma", sortie)
        self.assertIn("Test_Gamma arrêté par sa console", sortie)

    def test_ctrl_c_during_stop_all_returns_to_the_menu(self):
        self.stop.side_effect = KeyboardInterrupt
        sortie = self.jouer("_mobile_emulators_stop_all", ["o"])
        self.assertEqual(1, self.stop.call_count)
        self.assertIn("Test_Alpha_API_33 est peut-être encore en train", sortie)

    def test_ctrl_c_during_restart_starts_nothing(self):
        self.stop.side_effect = KeyboardInterrupt
        sortie = self.jouer("_mobile_emulator_restart", ["1", "", "", ""])
        self.assertIn("peut-être encore en train", sortie)
        self.assertNotIn("Redémarrage annulé", sortie)
        self.start.assert_not_called()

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
        self.assertIn("sans fenêtre, démarrage à froid, GPU auto", sortie)
        self.stop.assert_called_once_with(
            "Test_Alpha_API_33",
            serial="emulator-5554",
            pid=4242,
            adb="adb",
            progress=mock.ANY,
        )
        options = self.start.call_args.kwargs
        self.assertEqual((False, True), (options["window"], options["cold_boot"]))
        self.assertEqual("auto", options["gpu"])

    def test_restart_with_the_remembered_gpu(self):
        mobile_adb.save_memory(
            self.racine,
            emu.remember_options({}, "Test_Alpha_API_33", True, False, "hardware"),
        )
        sortie = self.jouer("_mobile_emulator_restart", ["1", ""])
        self.assertIn("avec fenêtre, démarrage rapide, GPU matériel", sortie)
        self.assertEqual("hardware", self.start.call_args.kwargs["gpu"])
        with mock.patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            sortie = self.jouer("_mobile_emulator_restart", ["1", ""])
        self.assertIn("le mode matériel cède la place à auto", sortie)
        options = self.start.call_args.kwargs
        self.assertEqual((False, "auto"), (options["window"], options["gpu"]))

    def test_restart_without_display_forces_headless(self):
        mobile_adb.save_memory(
            self.racine,
            emu.remember_options({}, "Test_Alpha_API_33", True, False),
        )
        with mock.patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            sortie = self.jouer("_mobile_emulator_restart", ["1", ""])
        self.assertIn("sans fenêtre, démarrage rapide", sortie)
        self.assertFalse(self.start.call_args.kwargs["window"])

    def test_restart_asks_without_a_record(self):
        self.jouer("_mobile_emulator_restart", ["1", "", "", ""])
        options = self.start.call_args.kwargs
        self.assertEqual((True, False), (options["window"], options["cold_boot"]))
        self.assertEqual("auto", options["gpu"])

    def test_restart_starts_nothing_when_the_stop_fails(self):
        self.stop.return_value = (False, "sigterm", "")
        sortie = self.jouer("_mobile_emulator_restart", ["1", "", "", ""])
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
            *mobile_menu.GPU_LIBELLES.values(),
            *mobile_menu.GPU_CHOIX.values(),
            *mobile_menu.MATERIEL_ECARTE.values(),
            *mobile_menu.MATERIEL_REPLI.values(),
            "{mode}, at the next start",
        ):
            with self.subTest(cle=cle):
                entree = todo_i18n.TRANSLATIONS[cle]
                self.assertTrue(entree["fr"] and entree["en"])


def ecrire_image(sdk, plateforme, tag, abi, complete=True):
    """Crée `system-images/<plateforme>/<tag>/<abi>/` sous `sdk`, avec le
    `source.properties` d'une installation finie quand `complete`."""
    dossier = Path(sdk) / "system-images" / plateforme / tag / abi
    dossier.mkdir(parents=True)
    if complete:
        (dossier / "source.properties").write_text("Pkg.Revision=1\n")
    return dossier


MANIFESTE = """<?xml version="1.0" encoding="UTF-8"?>
<ns2:repository xmlns:ns2="http://schemas.android.com/repository/android/common/02">
  <remotePackage path="system-images;android-30;google_apis;x86_64">
    <archives>
      <archive><complete><size>900</size></complete></archive>
      <archive><complete><size>1314706136</size></complete></archive>
    </archives>
  </remotePackage>
  <remotePackage path="system-images;android-31;google_apis;x86_64">
    <archives><archive><complete><size>7</size></complete></archive></archives>
  </remotePackage>
</ns2:repository>
"""

PAQUET_30 = "system-images;android-30;google_apis;x86_64"


class LesImagesSysteme(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sdk = Path(self.tmp.name) / "sdk"

    def test_installed_images_sorted_by_api(self):
        ecrire_image(self.sdk, "android-36.1", emu.TAG_PLAYSTORE, "x86_64")
        ecrire_image(self.sdk, "android-29", "google_apis", "x86_64")
        ecrire_image(self.sdk, "android-9", "default", "x86")
        ecrire_image(self.sdk, "android-30", "google_apis", "x86_64", complete=False)
        images = emu.installed_images(self.sdk)
        self.assertEqual(
            [
                "system-images;android-9;default;x86",
                "system-images;android-29;google_apis;x86_64",
                "system-images;android-36.1;google_apis_playstore;x86_64",
            ],
            [i.package for i in images],
        )
        self.assertEqual(["9", "29", "36.1"], [i.api for i in images])
        self.assertEqual([False, False, True], [i.playstore for i in images])
        self.assertTrue(emu.image_installed(self.sdk, images[1].package))
        self.assertFalse(emu.image_installed(self.sdk, PAQUET_30))
        self.assertFalse(emu.image_installed(self.sdk, "system-images;../..;x;y"))
        self.assertEqual([], emu.installed_images(self.sdk / "absent"))

    def test_parse_api_and_host_abi(self):
        self.assertEqual("29", emu.parse_api("29"))
        self.assertEqual("36.1", emu.parse_api(" 36.1 "))
        for refus in ("23", "37", "abc", "29;x", ""):
            with self.subTest(refus=refus):
                self.assertIsNone(emu.parse_api(refus))
        self.assertEqual("x86_64", emu.host_abi("x86_64"))
        self.assertEqual("x86_64", emu.host_abi("AMD64"))
        self.assertEqual("arm64-v8a", emu.host_abi("aarch64"))
        self.assertEqual(
            "system-images;android-35;google_apis_playstore;arm64-v8a",
            emu.image_package("35", emu.TAG_PLAYSTORE, "arm64-v8a"),
        )

    def test_package_size_from_the_sdkmanager_cache(self):
        cache = Path(self.tmp.name) / "cache"
        cache.mkdir()
        (cache / "sdkbin-1_aaa-sys-img2-4_xml").write_text(
            "<repository><remotePackage path=", encoding="utf-8"
        )
        (cache / "sdkbin-1_bbb-sys-img2-4_xml").write_text(MANIFESTE, encoding="utf-8")
        self.assertEqual(1314706136, emu.package_size(PAQUET_30, cache))
        self.assertIsNone(
            emu.package_size("system-images;android-35;google_apis;x86_64", cache)
        )
        self.assertIsNone(emu.package_size(PAQUET_30, cache / "absent"))
        self.assertTrue(emu.has_image_lists(cache))
        self.assertFalse(emu.has_image_lists(cache / "absent"))

    def test_sdk_cache_follows_user_home(self):
        self.assertEqual(
            Path("/u/cache"), emu.sdk_cache({"ANDROID_USER_HOME": "/u"}, "/h")
        )
        self.assertEqual(
            Path("/h/.android/cache"), emu.sdk_cache({"ANDROID_USER_HOME": ""}, "/h")
        )


class Capture:
    """Double de subprocess.run qui retient argv et options."""

    def __init__(self, code=0, sortie=""):
        self.code, self.sortie, self.appels = code, sortie, []

    def __call__(self, argv, **kw):
        self.appels.append((list(argv), kw))
        return Resultat(self.code, self.sortie)


class LaCreation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.racine = Path(self.tmp.name)

    def test_proposed_names(self):
        image = emu.SystemImage(PAQUET_30, "30", "google_apis", "x86_64")
        self.assertEqual("ERPLibre_API_30", emu.propose_avd_name(image))
        self.assertEqual(
            "ERPLibre_API_30_3",
            emu.propose_avd_name(image, {"ERPLibre_API_30", "ERPLibre_API_30_2"}),
        )
        image.tag = emu.TAG_PLAYSTORE
        self.assertEqual("ERPLibre_API_30_play", emu.propose_avd_name(image))
        image.tag = "google_atd"
        self.assertEqual("ERPLibre_API_30_google_atd", emu.propose_avd_name(image))

    def test_device_profiles(self):
        run = FauxRun(lambda _a: (0, "medium_phone\nNexus 5X\nWarning: x\n-bad\n\n"))
        self.assertEqual(["medium_phone", "Nexus 5X"], emu.list_devices("/a", run=run))
        self.assertEqual([["/a", "list", "device", "-c"]], run.appels)
        self.assertEqual([], emu.list_devices("/a", run=FauxRun(lambda _a: (1, ""))))
        self.assertFalse(hasattr(emu, "DEFAULT_DEVICE"))

    def test_create_answers_avdmanager_without_the_terminal(self):
        run = Capture(sortie="Done.\n")
        ok, _sortie = emu.create_avd(
            "/a", "Test_New", PAQUET_30, "medium_phone", run=run
        )
        self.assertTrue(ok)
        argv, options = run.appels[0]
        self.assertEqual(
            [
                "/a",
                "create",
                "avd",
                "-n",
                "Test_New",
                "-k",
                PAQUET_30,
                "-d",
                "medium_phone",
            ],
            argv,
        )
        self.assertEqual(
            ["/a", "create", "avd", "-n", "Test_New", "-k", PAQUET_30],
            emu.create_argv("/a", "Test_New", PAQUET_30),
        )
        self.assertEqual("no\n", options["input"])
        self.assertTrue(options["capture_output"])
        erreur = Capture(sortie="Error: Package path is not valid.\n")
        self.assertFalse(emu.create_avd("/a", "Test_New", PAQUET_30, run=erreur)[0])

    def test_invalid_arguments_refused_before_any_command(self):
        run = Capture()
        for nom, paquet, profil in (
            ("-x", PAQUET_30, None),
            ("../x", PAQUET_30, None),
            ("Test_New", "platforms;android-30", None),
            ("Test_New", PAQUET_30, "-d"),
        ):
            with self.subTest(nom=nom, paquet=paquet, profil=profil):
                with self.assertRaises(ValueError):
                    emu.create_avd("/a", nom, paquet, profil, run=run)
        with self.assertRaises(ValueError):
            emu.delete_avd("/a", "-x", run=run)
        self.assertEqual([], run.appels)

    def test_delete(self):
        run = Capture()
        self.assertTrue(emu.delete_avd("/a", "Test_Old", run=run)[0])
        self.assertEqual(["/a", "delete", "avd", "-n", "Test_Old"], run.appels[0][0])

    def test_update_ini_keeps_the_other_lines_and_the_mode(self):
        config = self.racine / "config.ini"
        config.write_text(
            "hw.ramSize=1536\n# note\nfoo = bar\nhw.ramSize=1G\n", encoding="utf-8"
        )
        config.chmod(0o640)
        emu.update_ini(config, emu.avd_settings(3072, 8, playstore=True))
        self.assertEqual(
            [
                "hw.ramSize=3072",
                "# note",
                "foo = bar",
                "hw.ramSize=3072",
                "disk.dataPartition.size=8G",
                "hw.mainKeys=no",
                "PlayStore.enabled=yes",
            ],
            config.read_text(encoding="utf-8").splitlines(),
        )
        self.assertEqual(0o640, stat.S_IMODE(config.stat().st_mode))
        self.assertEqual(["config.ini"], [p.name for p in self.racine.iterdir()])
        self.assertNotIn("PlayStore.enabled", emu.avd_settings())

    def test_avd_dir_of(self):
        dossier_avd = self.racine / "avd"
        ecrire_avd(dossier_avd, "Test_A", "", config="")
        self.assertEqual(
            dossier_avd / "Test_A.avd", emu.avd_dir_of(dossier_avd, "Test_A")
        )
        self.assertIsNone(emu.avd_dir_of(dossier_avd, "Test_B"))


# Les numéros de série et le modèle des téléphones de référence, inventés :
# un second téléphone USB et un téléphone en Wi-Fi par son nom mDNS.
USB_2 = "USBFAKE2"
WIFI = "adb-FAKE0003._adb-tls-connect._tcp"
MODELE = "Testphone 3 XL"
PROPRIETES = {
    "ro.product.model": MODELE,
    "ro.product.device": "testdevice",
    "ro.build.version.sdk": "33",
}
# Les seules commandes que phone_profile envoie à un téléphone.
LECTURES_TELEPHONE = (
    ["shell", "getprop", "ro.product.model"],
    ["shell", "getprop", "ro.product.device"],
    ["shell", "getprop", "ro.build.version.sdk"],
    ["shell", "wm", "size"],
    ["shell", "wm", "density"],
)


def appareil(serial, state="device", model="Testphone_3_XL"):
    """Un mobile_adb.Appareil au transport déduit de `serial`."""
    return mobile_adb.Appareil(
        serial, state, mobile_adb.transport_de(serial), model=model
    )


def reponses_telephone(wm_size, wm_density, proprietes=PROPRIETES):
    """Un téléphone qui répond à `getprop`, `wm size` et `wm density`."""

    def repondre(argv):
        reste = argv[3:]
        if reste[:2] == ["shell", "getprop"]:
            return 0, proprietes[reste[2]] + "\n"
        if reste == ["shell", "wm", "size"]:
            return 0, wm_size
        if reste == ["shell", "wm", "density"]:
            return 0, wm_density
        raise AssertionError(argv)

    return repondre


class LeTelephoneDeReference(unittest.TestCase):
    def test_the_phone_is_only_read(self):
        run = FauxRun(reponses_telephone(WM_SIZE, "Physical density: 560\n"))
        profil = emu.phone_profile(USB, "usb", adb="adb", run=run)
        self.assertEqual(
            (MODELE, "testdevice", "33", 560),
            (profil.model, profil.device, profil.api, profil.density),
        )
        self.assertEqual({USB}, set(run.series()))
        for argv in run.appels:
            self.assertIn(argv[3:], LECTURES_TELEPHONE)

    def test_override_size_and_density_win_over_physical(self):
        run = FauxRun(
            reponses_telephone(
                WM_SIZE, "Physical density: 560\nOverride density: 480\n"
            )
        )
        profil = emu.phone_profile(USB, run=run)
        self.assertEqual(((720, 1280), 480), (profil.screen, profil.density))
        self.assertEqual(480, emu.parse_density("Override density: 480"))
        self.assertIsNone(emu.parse_density("Error: no display"))

    def test_an_unreadable_value_stays_empty(self):
        profil = emu.phone_profile(USB, run=FauxRun(lambda _a: (1, "error: closed")))
        self.assertEqual(
            ("", None, None, ""),
            (profil.model, profil.screen, profil.density, profil.api),
        )

    def test_an_emulator_is_never_read_as_a_reference(self):
        run = FauxRun(lambda a: (_ for _ in ()).throw(AssertionError(a)))
        for serial in ("emulator-5554", "-d", ""):
            with self.subTest(serial=serial), self.assertRaises(ValueError):
                emu.phone_profile(serial, run=run)
        self.assertEqual([], run.appels)

    def test_one_usb_phone_is_the_reference(self):
        usb = appareil(USB)
        self.assertIs(usb, emu.pick_reference([appareil("emulator-5554"), usb]))

    def test_usb_is_preferred_over_wifi(self):
        usb = appareil(USB)
        self.assertIs(usb, emu.pick_reference([appareil(WIFI), usb]))
        self.assertEqual([usb], emu.reference_phones([appareil(WIFI, "offline"), usb]))

    def test_one_wifi_phone_without_usb_is_the_reference(self):
        wifi = appareil(WIFI)
        self.assertIs(wifi, emu.pick_reference([appareil(USB, "unauthorized"), wifi]))

    def test_several_or_no_phone_means_asking(self):
        for appareils in (
            [appareil(USB), appareil(USB_2)],
            [appareil(WIFI), appareil("adb-FAKE0004._adb-tls-connect._tcp")],
            [appareil("emulator-5554"), appareil("emulator-5556")],
            [],
        ):
            with self.subTest(appareils=[a.serial for a in appareils]):
                self.assertIsNone(emu.pick_reference(appareils))
        self.assertEqual(
            [USB, WIFI],
            [
                a.serial
                for a in emu.reference_phones(
                    [appareil(WIFI), appareil("emulator-5554"), appareil(USB)]
                )
            ],
        )

    def test_masked_serial(self):
        self.assertEqual("…AKE1", emu.mask_serial(USB))
        self.assertEqual("ABCD", emu.mask_serial("ABCD"))
        self.assertEqual("", emu.mask_serial(None))

    def test_two_mdns_phones_are_masked_apart(self):
        self.assertEqual("…0003", emu.mask_serial(WIFI))
        autre = "adb-FAKE0004._adb-tls-connect._tcp"
        self.assertEqual("…0004", emu.mask_serial(autre))
        self.assertEqual("…0005", emu.mask_serial("adb-FAKE0005._adb._tcp"))
        self.assertNotEqual(emu.mask_serial(WIFI), emu.mask_serial(autre))

    def test_two_host_port_phones_are_masked_apart(self):
        self.assertEqual("…e-01:5555", emu.mask_serial("fakephone-01:5555"))
        self.assertEqual("…e-02:5555", emu.mask_serial("fakephone-02:5555"))
        self.assertEqual("…e-01:5556", emu.mask_serial("fakephone-01:5556"))
        self.assertEqual("pc:5555", emu.mask_serial("pc:5555"))

    def test_the_model_names_the_profile(self):
        self.assertEqual("testphone_3_xl", emu.profile_id(MODELE))
        profil = emu.PhoneProfile(USB, "usb", model=MODELE, width=1440, height=2880)
        self.assertEqual(
            ("testphone_3_xl", False),
            emu.choose_device(profil, ["medium_phone", "testphone_3_xl"]),
        )
        profil.model = "Testphone 3"
        self.assertEqual(
            ("Testphone 3", False), emu.choose_device(profil, ["Testphone 3"])
        )
        self.assertEqual({}, emu.screen_settings(emu.PhoneProfile(USB, "usb")))

    def test_a_missing_profile_takes_the_closest_generic_one(self):
        profils = ["Nexus 5X", "small_phone", "medium_phone"]
        grand = emu.PhoneProfile(
            USB, "usb", model="Testphone 9", width=1440, height=3040
        )
        petit = emu.PhoneProfile(
            USB, "usb", model="Testphone 9", width=720, height=1440
        )
        inconnu = emu.PhoneProfile(USB, "usb", model="Testphone 9")
        self.assertEqual(("medium_phone", True), emu.choose_device(grand, profils))
        self.assertEqual(("small_phone", True), emu.choose_device(petit, profils))
        self.assertEqual(("medium_phone", True), emu.choose_device(inconnu, profils))
        self.assertEqual((None, True), emu.choose_device(grand, ["Nexus 5X"]))
        grand.density = 560
        self.assertEqual(
            {"hw.lcd.width": "1440", "hw.lcd.height": "3040", "hw.lcd.density": "560"},
            emu.screen_settings(grand),
        )

    def test_the_proposed_image_follows_the_phone_api(self):
        images = [
            emu.SystemImage("p29", "29", "google_apis", "x86_64"),
            emu.SystemImage("p36a", "36", "google_apis", "arm64-v8a"),
            emu.SystemImage("p36", "36", "google_apis", "x86_64"),
            emu.SystemImage("p36.1", "36.1", "google_apis", "x86_64"),
        ]
        self.assertEqual("p36", emu.image_for_api(images, "36", "x86_64").package)
        self.assertEqual("p29", emu.image_for_api(images, "29", "x86_64").package)
        self.assertEqual("p36.1", emu.image_for_api(images[3:], "36").package)
        self.assertIsNone(emu.image_for_api(images, "33", "x86_64"))
        self.assertIsNone(emu.image_for_api(images, "", "x86_64"))


class LaNavigation(unittest.TestCase):
    def test_supported_from_api_29(self):
        self.assertFalse(emu.navigation_supported("28"))
        self.assertTrue(emu.navigation_supported("29"))
        self.assertTrue(emu.navigation_supported("36.1"))
        self.assertFalse(emu.navigation_supported(None))

    def test_overlay_command(self):
        run = FauxRun(lambda _a: (0, ""))
        self.assertTrue(emu.set_navigation("emulator-5554", "gestural", run=run)[0])
        self.assertEqual(
            [
                "adb",
                "-s",
                "emulator-5554",
                "shell",
                "cmd",
                "overlay",
                "enable-exclusive",
                "--category",
                "com.android.internal.systemui.navbar.gestural",
            ],
            run.appels[0],
        )
        erreur = FauxRun(lambda _a: (0, "Error: no such package\n"))
        self.assertFalse(
            emu.set_navigation("emulator-5554", "threebutton", run=erreur)[0]
        )

    def test_phone_and_unknown_mode_refused_before_any_command(self):
        run = FauxRun(lambda _a: (0, ""))
        with self.assertRaises(ValueError):
            emu.set_navigation(USB, "gestural", run=run)
        with self.assertRaises(ValueError):
            emu.set_navigation("emulator-5554", "twobutton", run=run)
        self.assertEqual([], run.appels)

    def test_memory(self):
        memoire = {"address": "x"}
        nouveau = emu.remember_navigation(memoire, "Test_A", "gestural")
        nouveau = emu.remember_options(nouveau, "Test_A", True, False)
        self.assertEqual({"address": "x"}, memoire)
        self.assertEqual(("gestural", False), emu.navigation_of(nouveau, "Test_A"))
        self.assertEqual((True, False), emu.remembered_options(nouveau, "Test_A"))
        pose = emu.remember_navigation(nouveau, "Test_A", "gestural", applied=True)
        self.assertEqual(("gestural", True), emu.navigation_of(pose, "Test_A"))
        self.assertEqual((None, False), emu.navigation_of(pose, "Test_B"))
        oublie = emu.forget_avd(pose, "Test_A")
        self.assertEqual((None, False), emu.navigation_of(oublie, "Test_A"))
        self.assertEqual("x", oublie["address"])
        self.assertIn("Test_A", pose["emulators"])


class LeMenuGererLesAvd(unittest.TestCase):
    """[23]-[26] du menu Mobile, joués sur un TODO sans __init__ : SDK,
    dossier des AVD et cache de sdkmanager dans un dossier temporaire,
    avdmanager, sdkmanager, l'émulateur et adb doublés."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.racine = base / "depot"
        self.sdk = base / "sdk"
        self.avd = base / "avd"
        self.cache = base / "cache"
        for dossier in (self.racine, self.sdk, self.avd, self.cache):
            dossier.mkdir()
        pile = contextlib.ExitStack()
        self.addCleanup(pile.close)
        pile.callback(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "fr"
        patch = lambda nom, **kw: pile.enter_context(  # noqa: E731
            mock.patch.object(emu, nom, **kw)
        )
        pile.enter_context(mock.patch.object(mobile_menu, "RACINE", self.racine))
        pile.enter_context(
            mock.patch.object(subprocess, "run", side_effect=AssertionError("run"))
        )
        pile.enter_context(
            mock.patch.object(subprocess, "Popen", side_effect=AssertionError("Popen"))
        )
        pile.enter_context(
            mock.patch.object(mobile_adb, "adb_path", return_value="adb")
        )
        pile.enter_context(mock.patch.dict(os.environ, {"DISPLAY": ":0"}))
        patch("sdk_root", return_value=self.sdk)
        self.outils = self.sdk / "cmdline-tools" / "latest" / "bin"
        patch("sdk_tool", side_effect=lambda nom: self.outils / nom)
        patch("avd_home", return_value=self.avd)
        patch("sdk_cache", return_value=self.cache)
        patch("host_abi", return_value="x86_64")
        patch("emulator_path", return_value=Path("/sdk/emu"))
        patch("kvm_problem", return_value=None)
        patch("emulator_processes", return_value={})
        self.devices = patch(
            "list_devices",
            return_value=["testphone_3_xl", "medium_phone", "small_phone"],
        )
        self.telephones = pile.enter_context(
            mock.patch.object(mobile_adb, "devices", return_value=[appareil(USB)])
        )
        self.profils = {
            USB: emu.PhoneProfile(
                USB, "usb", MODELE, "testdevice", 1440, 2880, 560, "33"
            ),
            USB_2: emu.PhoneProfile(
                USB_2, "usb", "Testphone 9", "otherdevice", 1080, 2340, 440, "29"
            ),
        }
        self.lecture = patch(
            "phone_profile",
            side_effect=lambda serial, transport="usb", adb="adb": self.profils[serial],
        )
        self.create = patch("create_avd", side_effect=self.faux_create)
        self.delete = patch("delete_avd", return_value=(True, ""))
        self.start = patch("start_emulator")
        self.wait = patch("wait_started", return_value=("ready", "emulator-5554"))
        self.navigation = patch("set_navigation", return_value=(True, ""))
        self.terminal = pile.enter_context(
            mock.patch.object(
                mobile_menu.todo_journal,
                "lancer_au_terminal",
                side_effect=self.faux_sdkmanager,
            )
        )
        self.todo = TODO.__new__(TODO)
        omega = self.avd / "Test_Omega.avd"
        self.todo._mobile_emulator_statuses = lambda: [
            emu.EmulatorStatus(
                "Test_Alpha_API_33",
                emu.AvdInfo("Test_Alpha_API_33", api="33"),
                state="ready",
                serial="emulator-5554",
                pid=4242,
            ),
            emu.EmulatorStatus(
                "Test_Omega", emu.AvdInfo("Test_Omega", path=omega, api="30")
            ),
        ]

    def faux_create(self, _avdmanager, nom, _paquet, _profil=None):
        ecrire_avd(self.avd, nom, "", config="hw.ramSize=1536\nhw.mainKeys=yes\n")
        return True, ""

    def faux_sdkmanager(self, argv, **_kw):
        plateforme, tag, abi = argv[1].split(";")[1:]
        ecrire_image(self.sdk, plateforme, tag, abi)
        return subprocess.CompletedProcess(argv, 0)

    def jouer(self, methode, reponses):
        """La sortie de `methode` jouée avec `reponses` ; les invites
        posées vont dans self.invites."""
        sortie = io.StringIO()
        self.invites = []
        reponses = iter(reponses)

        def repondre(invite=""):
            self.invites.append(invite)
            return next(reponses)

        with (
            mock.patch("builtins.input", side_effect=repondre),
            contextlib.redirect_stdout(sortie),
        ):
            getattr(self.todo, methode)()
        return sortie.getvalue()

    def memoire(self):
        return mobile_adb.load_memory(self.racine)

    # Créer

    def config(self, nom):
        return emu.parse_ini((self.avd / f"{nom}.avd" / "config.ini").read_text())

    def test_create_with_the_defaults(self):
        ecrire_image(self.sdk, "android-29", "google_apis", "x86_64")
        sortie = self.jouer("_mobile_emulator_create", ["", "1", "", "", "", "", ""])
        self.lecture.assert_called_once_with(USB, "usb", adb="adb")
        self.assertIn(
            f"Référence : {MODELE} (USB) — écran 1440×2880, densité 560, "
            "Android API 33 → profil testphone_3_xl",
            sortie,
        )
        self.create.assert_called_once_with(
            self.outils / "avdmanager",
            "ERPLibre_API_29",
            "system-images;android-29;google_apis;x86_64",
            "testphone_3_xl",
        )
        config = self.config("ERPLibre_API_29")
        self.assertEqual("2048", config["hw.ramSize"])
        self.assertEqual("6G", config["disk.dataPartition.size"])
        self.assertEqual("no", config["hw.mainKeys"])
        self.assertNotIn("hw.lcd.width", config)
        self.assertEqual(
            ("threebutton", False), emu.navigation_of(self.memoire(), "ERPLibre_API_29")
        )
        self.assertIn("ERPLibre_API_29 est créé", sortie)
        self.start.assert_not_called()

    def test_a_missing_profile_takes_a_generic_one_and_the_phone_screen(self):
        ecrire_image(self.sdk, "android-29", "google_apis", "x86_64")
        self.profils[USB].model = "Testphone 9"
        sortie = self.jouer("_mobile_emulator_create", ["", "1", "", "", "", "", ""])
        self.assertIn("→ profil générique medium_phone + écran copié", sortie)
        self.assertEqual("medium_phone", self.create.call_args.args[3])
        config = self.config("ERPLibre_API_29")
        self.assertEqual(
            ("1440", "2880", "560"),
            (
                config["hw.lcd.width"],
                config["hw.lcd.height"],
                config["hw.lcd.density"],
            ),
        )
        self.assertEqual("2048", config["hw.ramSize"])

    def test_the_proposed_image_follows_the_phone_api(self):
        ecrire_image(self.sdk, "android-29", "google_apis", "x86_64")
        ecrire_image(self.sdk, "android-33", "google_apis", "x86_64")
        sortie = self.jouer("_mobile_emulator_create", ["", "", "", "", "", "", ""])
        self.assertIn("Numéro de l'image système (Entrée : 2) : ", self.invites)
        self.assertEqual(
            "system-images;android-33;google_apis;x86_64",
            self.create.call_args.args[2],
        )
        self.create.reset_mock()
        self.jouer("_mobile_emulator_create", ["", "1", "Test_Other", "", "", "", ""])
        self.assertEqual(
            "system-images;android-29;google_apis;x86_64",
            self.create.call_args.args[2],
        )

    def test_without_an_image_of_the_phone_api_enter_cancels(self):
        ecrire_image(self.sdk, "android-29", "google_apis", "x86_64")
        self.jouer("_mobile_emulator_create", ["", ""])
        self.assertIn("Numéro de l'image système, Entrée pour annuler : ", self.invites)
        self.create.assert_not_called()

    def test_usb_is_preferred_over_wifi(self):
        ecrire_image(self.sdk, "android-29", "google_apis", "x86_64")
        self.telephones.return_value = [appareil(WIFI), appareil(USB)]
        self.jouer("_mobile_emulator_create", ["", "1", "", "", "", "", ""])
        self.lecture.assert_called_once_with(USB, "usb", adb="adb")

    def test_one_wifi_phone_is_the_reference(self):
        ecrire_image(self.sdk, "android-29", "google_apis", "x86_64")
        self.profils[WIFI] = dataclasses.replace(
            self.profils[USB], serial=WIFI, transport="wifi"
        )
        self.telephones.return_value = [appareil("emulator-5554"), appareil(WIFI)]
        sortie = self.jouer("_mobile_emulator_create", ["", "1", "", "", "", "", ""])
        self.lecture.assert_called_once_with(WIFI, "wifi", adb="adb")
        self.assertIn(f"{MODELE} (Wi-Fi)", sortie)
        self.create.assert_called_once()

    def test_two_phones_ask_without_a_default(self):
        ecrire_image(self.sdk, "android-29", "google_apis", "x86_64")
        self.telephones.return_value = [appareil(USB), appareil(USB_2)]
        sortie = self.jouer("_mobile_emulator_create", [""])
        self.assertIn("Plusieurs téléphones sont joignables", sortie)
        self.assertIn("…AKE1", sortie)
        self.assertIn("…AKE2", sortie)
        self.assertNotIn(USB, sortie)
        self.assertIn("testphone_3_xl, medium_phone, small_phone", sortie)
        self.assertEqual(
            ["Numéro du téléphone ou profil d'avdmanager, Entrée pour annuler : "],
            self.invites,
        )
        self.assertIn("Rien n'est créé", sortie)
        self.lecture.assert_not_called()
        self.create.assert_not_called()
        sortie = self.jouer(
            "_mobile_emulator_create", ["2", "", "", "", "", "", "", ""]
        )
        self.lecture.assert_called_once_with(USB_2, "usb", adb="adb")
        self.assertIn("Android API 29 → profil générique medium_phone", sortie)
        self.assertIn("Numéro de l'image système (Entrée : 1) : ", self.invites)
        self.create.assert_called_once()
        self.assertIn("Choix inconnu", self.jouer("_mobile_emulator_create", ["3"]))

    def test_no_phone_asks_for_a_profile_or_creates_nothing(self):
        ecrire_image(self.sdk, "android-24", "google_apis", "x86_64")
        self.telephones.return_value = [appareil("emulator-5554")]
        sortie = self.jouer("_mobile_emulator_create", [""])
        self.assertIn("Aucun téléphone joignable", sortie)
        self.assertEqual(["Profil d'avdmanager, Entrée pour annuler : "], self.invites)
        self.assertIn("Rien n'est créé", sortie)
        self.assertIn(
            "Profil d'appareil inconnu",
            self.jouer("_mobile_emulator_create", ["nope"]),
        )
        self.create.assert_not_called()
        self.jouer("_mobile_emulator_create", ["small_phone", "1", "", "", "", ""])
        self.assertEqual("small_phone", self.create.call_args.args[3])
        self.assertNotIn("hw.lcd.width", self.config("ERPLibre_API_24"))
        self.lecture.assert_not_called()

    def test_declined_or_unreadable_reference_creates_nothing(self):
        ecrire_image(self.sdk, "android-24", "google_apis", "x86_64")
        self.assertIn("Rien à faire", self.jouer("_mobile_emulator_create", ["n"]))
        self.profils[USB] = emu.PhoneProfile(USB, "usb")
        self.assertIn("n'a pas pu être lu", self.jouer("_mobile_emulator_create", []))
        self.create.assert_not_called()

    def test_create_then_start_sets_the_navigation_once(self):
        ecrire_image(self.sdk, "android-34", emu.TAG_PLAYSTORE, "x86_64")
        sortie = self.jouer(
            "_mobile_emulator_create",
            ["", "1", "Test_New", "2", "3072", "8", "o", "", "", ""],
        )
        self.assertEqual(
            ("Test_New", "testphone_3_xl"),
            (self.create.call_args.args[1], self.create.call_args.args[3]),
        )
        config = self.config("Test_New")
        self.assertEqual(
            ("3072", "8G"), (config["hw.ramSize"], config["disk.dataPartition.size"])
        )
        self.assertEqual("yes", config["PlayStore.enabled"])
        self.assertEqual("Test_New", self.start.call_args.args[1])
        self.navigation.assert_called_once_with("emulator-5554", "gestural", adb="adb")
        self.assertIn("Navigation par gestes", sortie)
        self.assertEqual(
            ("gestural", True), emu.navigation_of(self.memoire(), "Test_New")
        )
        self.navigation.reset_mock()
        self.todo._mobile_emulator_apply_navigation("Test_New", "emulator-5554", "adb")
        self.navigation.assert_not_called()

    def test_before_api_29_no_navigation_question(self):
        ecrire_image(self.sdk, "android-24", "google_apis", "x86_64")
        self.jouer("_mobile_emulator_create", ["", "1", "", "", "", ""])
        self.assertEqual(
            (None, False), emu.navigation_of(self.memoire(), "ERPLibre_API_24")
        )

    def test_taken_name_invalid_name_and_bad_numbers_create_nothing(self):
        ecrire_image(self.sdk, "android-24", "google_apis", "x86_64")
        ecrire_avd(self.avd, "Test_Taken", "", config="")
        for reponses, message in (
            (["", "1", "Test_Taken"], "existe déjà"),
            (["", "1", "-x"], "Nom d'AVD invalide"),
            (["", "1", "", "100"], "de 1024 à 16384"),
        ):
            with self.subTest(reponses=reponses):
                self.assertIn(message, self.jouer("_mobile_emulator_create", reponses))
        self.create.assert_not_called()

    def test_without_an_image_nothing_is_asked(self):
        sortie = self.jouer("_mobile_emulator_create", [])
        self.assertIn("Aucune image système installée", sortie)

    def test_avdmanager_failure_shows_its_output(self):
        ecrire_image(self.sdk, "android-24", "google_apis", "x86_64")
        self.create.side_effect = None
        self.create.return_value = (False, "Error: bad package\n")
        sortie = self.jouer("_mobile_emulator_create", ["", "1", "", "", ""])
        self.assertIn("n'a pas créé ERPLibre_API_24", sortie)
        self.assertIn("Error: bad package", sortie)

    # Télécharger

    def test_download_shows_package_and_size_then_asks(self):
        (self.cache / "sdkbin-1_b-sys-img2-4_xml").write_text(
            MANIFESTE, encoding="utf-8"
        )
        sortie = self.jouer("_mobile_emulator_download_image", ["30", "", ""])
        self.assertIn(PAQUET_30, sortie)
        self.assertIn("environ 1.2G", sortie)
        self.assertIn("sdkmanager l'affiche et demande", sortie)
        self.terminal.assert_not_called()
        sortie = self.jouer("_mobile_emulator_download_image", ["24", "o", ""])
        self.assertIn("manque aux listes que garde sdkmanager", sortie)
        self.terminal.assert_not_called()

    def test_download_leaves_sdkmanager_on_the_terminal(self):
        sortie = self.jouer("_mobile_emulator_download_image", ["35", "o", "o"])
        paquet = "system-images;android-35;google_apis_playstore;x86_64"
        self.assertIn("inconnue, sdkmanager n'a pas encore listé", sortie)
        self.terminal.assert_called_once_with(
            [str(self.outils / "sdkmanager"), paquet], check=False
        )
        self.assertIn(f"Image système installée : {paquet}", sortie)

    def test_download_failure_installed_and_out_of_range(self):
        self.terminal.side_effect = None
        self.terminal.return_value = subprocess.CompletedProcess([], 1)
        self.assertIn(
            "code 1", self.jouer("_mobile_emulator_download_image", ["30", "", "o"])
        )
        ecrire_image(self.sdk, "android-29", "google_apis", "x86_64")
        self.assertIn(
            "déjà installée", self.jouer("_mobile_emulator_download_image", ["29", ""])
        )
        self.jouer("_mobile_emulator_download_image", ["23"])
        self.assertEqual(1, self.terminal.call_count)

    # Supprimer

    def test_delete_needs_the_typed_name(self):
        sortie = self.jouer("_mobile_emulator_delete", ["1", "o"])
        self.assertIn("[1] Test_Omega", sortie)
        self.assertNotIn("Test_Alpha", sortie)
        self.assertIn("Rien à faire", sortie)
        self.delete.assert_not_called()

    def test_delete_with_the_typed_name_forgets_it(self):
        mobile_adb.save_memory(
            self.racine, emu.remember_options({}, "Test_Omega", True, False)
        )
        sortie = self.jouer("_mobile_emulator_delete", ["1", "Test_Omega"])
        self.delete.assert_called_once_with(self.outils / "avdmanager", "Test_Omega")
        self.assertIn("Test_Omega est supprimé", sortie)
        self.assertNotIn("Test_Omega", self.memoire()["emulators"])

    def test_delete_refused_when_it_started_meanwhile(self):
        with mock.patch.object(
            emu,
            "emulator_processes",
            return_value={"Test_Omega": emu.ProcInfo(1, 1, 1)},
        ):
            sortie = self.jouer("_mobile_emulator_delete", ["1", "Test_Omega"])
        self.assertIn("rien n'est supprimé", sortie)
        self.delete.assert_not_called()

    def test_delete_refused_when_ps_is_unreadable(self):
        with mock.patch.object(emu, "emulator_processes", return_value=None):
            sortie = self.jouer("_mobile_emulator_delete", ["1", "Test_Omega"])
        self.assertIn("ps ne se lit pas", sortie)
        self.delete.assert_not_called()

    # Effacer les données

    def test_wipe_needs_the_typed_name(self):
        self.assertIn("Rien à faire", self.jouer("_mobile_emulator_wipe", ["1", ""]))
        self.start.assert_not_called()

    def test_wipe_refused_when_it_started_meanwhile_or_ps_is_unreadable(self):
        for processus, attendu in (
            ({"Test_Omega": emu.ProcInfo(1, 1, 1)}, "rien n'est effacé"),
            (None, "ps ne se lit pas"),
        ):
            with (
                self.subTest(attendu=attendu),
                mock.patch.object(emu, "emulator_processes", return_value=processus),
            ):
                sortie = self.jouer("_mobile_emulator_wipe", ["1", "Test_Omega", ""])
                self.assertIn(attendu, sortie)
        self.start.assert_not_called()

    def test_wipe_starts_with_wipe_data_and_sets_the_navigation_again(self):
        mobile_adb.save_memory(
            self.racine,
            emu.remember_navigation({}, "Test_Omega", "gestural", applied=True),
        )
        sortie = self.jouer("_mobile_emulator_wipe", ["1", "Test_Omega", ""])
        options = self.start.call_args.kwargs
        self.assertTrue(options["wipe_data"])
        self.assertTrue(options["cold_boot"])
        self.assertIn("données effacées", sortie)
        self.navigation.assert_called_once_with("emulator-5554", "gestural", adb="adb")
        self.assertIsNone(emu.remembered_options(self.memoire(), "Test_Omega"))

    def test_wipe_starts_with_the_remembered_gpu(self):
        mobile_adb.save_memory(
            self.racine,
            emu.remember_options({}, "Test_Omega", True, False, "software"),
        )
        sortie = self.jouer("_mobile_emulator_wipe", ["1", "Test_Omega", ""])
        self.assertEqual("software", self.start.call_args.kwargs["gpu"])
        self.assertIn("GPU logiciel, données effacées", sortie)
        mobile_adb.save_memory(
            self.racine,
            emu.remember_options({}, "Test_Omega", True, False, "hardware"),
        )
        self.jouer("_mobile_emulator_wipe", ["1", "Test_Omega", ""])
        self.assertEqual("hardware", self.start.call_args.kwargs["gpu"])
        # Sans affichage, ni fenêtre ni mode matériel : auto, et il le dit.
        with mock.patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            sortie = self.jouer("_mobile_emulator_wipe", ["1", "Test_Omega"])
        self.assertIn("Sans fenêtre, le mode matériel cède la place à auto.", sortie)
        options = self.start.call_args.kwargs
        self.assertEqual((False, "auto"), (options["window"], options["gpu"]))

    def test_wipe_without_a_record_is_auto(self):
        self.jouer("_mobile_emulator_wipe", ["1", "Test_Omega", ""])
        self.assertEqual("auto", self.start.call_args.kwargs["gpu"])

    def test_every_new_message_is_translated(self):
        for cle in (
            "Create an emulator",
            "Download a system image",
            "Delete an emulator",
            "Wipe the data of an emulator",
            *mobile_menu.NAVIGATIONS.values(),
        ):
            with self.subTest(cle=cle):
                entree = todo_i18n.TRANSLATIONS[cle]
                self.assertTrue(entree["fr"] and entree["en"])


PNG = emu.PNG_SIGNATURE + b"donnees"


def ecrire_apk(chemin, abis):
    """Un APK inventé : une archive zip avec un `lib/<abi>/` par ABI de
    `abis` et un fichier hors de `lib/`."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(chemin, "w") as archive:
        archive.writestr("AndroidManifest.xml", "x")
        archive.writestr("assets/lib/faux.txt", "x")
        for abi in abis:
            archive.writestr(f"lib/{abi}/libfaux.so", "x")
    return chemin


class LApplication(unittest.TestCase):
    """L'APK, le lancement, la capture d'écran et le Play Store, avec un
    `run` doublé."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.racine = Path(self.tmp.name)

    def test_debug_apk_under_the_app(self):
        self.assertEqual(
            self.racine
            / "mobile/erplibre_home_mobile/android/app/build/outputs/apk/debug/app-debug.apk",
            emu.debug_apk(self.racine),
        )

    def test_apk_abis_from_the_lib_folders(self):
        apk = ecrire_apk(self.racine / "a.apk", ["arm64-v8a", "x86_64"])
        self.assertEqual({"arm64-v8a", "x86_64"}, emu.apk_abis(apk))
        self.assertEqual(set(), emu.apk_abis(ecrire_apk(self.racine / "b.apk", [])))
        pas_zip = self.racine / "c.apk"
        pas_zip.write_bytes(b"pas une archive")
        self.assertIsNone(emu.apk_abis(pas_zip))
        self.assertIsNone(emu.apk_abis(self.racine / "absent.apk"))

    def test_apk_fits(self):
        self.assertTrue(emu.apk_fits({"arm64-v8a", "x86_64"}, "x86_64"))
        self.assertFalse(emu.apk_fits({"arm64-v8a"}, "x86_64"))
        self.assertTrue(emu.apk_fits(set(), "x86_64"))

    def test_package_installed(self):
        run = FauxRun(
            lambda argv: (
                (0, "package:/data/app/base.apk\n")
                if argv[-1] == "ca.test.app"
                else (1, "")
            )
        )
        self.assertTrue(emu.package_installed("emulator-5554", "ca.test.app", run=run))
        self.assertFalse(emu.package_installed("emulator-5554", "ca.autre", run=run))
        self.assertEqual(
            ["adb", "-s", "emulator-5554", "shell", "pm", "path", "ca.test.app"],
            run.appels[0],
        )
        self.assertFalse(emu.package_installed(USB, "ca.test.app", run=run))
        self.assertNotIn(USB, run.series())

    def test_launch_app(self):
        run = FauxRun(
            lambda argv: (0, "Starting: Intent { cmp=ca.test.app/.MainActivity }\n")
        )
        self.assertEqual(
            (True, "Starting: Intent { cmp=ca.test.app/.MainActivity }"),
            emu.launch_app("emulator-5554", "ca.test.app", run=run),
        )
        self.assertEqual(
            [
                "adb",
                "-s",
                "emulator-5554",
                "shell",
                "am",
                "start",
                "-n",
                "ca.test.app/.MainActivity",
            ],
            run.appels[0],
        )
        echec = FauxRun(
            lambda argv: (0, "Error type 3\nError: Activity class does not exist.\n")
        )
        self.assertFalse(emu.launch_app("emulator-5554", "ca.test.app", run=echec)[0])

    def test_phone_and_bad_package_refused_before_any_command(self):
        run = FauxRun(lambda argv: (_ for _ in ()).throw(AssertionError(argv)))
        for appel in (
            lambda: emu.launch_app(USB, "ca.test.app", run=run),
            lambda: emu.launch_app("emulator-5554", "ca.test;reboot", run=run),
            lambda: emu.open_webview_store(USB, run=run),
            lambda: emu.screenshot(USB, self.racine / "x.png", run=run),
        ):
            with self.assertRaises(ValueError):
                appel()
        self.assertEqual([], run.appels)
        self.assertFalse(emu.package_installed("emulator-5554", "$(reboot)", run=run))

    def test_screenshot_path_private(self):
        moment = datetime.datetime(2026, 1, 2, 3, 4, 5)
        chemin = emu.screenshot_path(self.racine, "Test_Alpha", moment)
        dossier = self.racine / "private" / "mobile" / "screenshots"
        self.assertEqual(dossier / "Test_Alpha-20260102-030405.png", chemin)
        self.assertEqual(0o700, stat.S_IMODE(dossier.stat().st_mode))
        chemin.write_bytes(b"")
        self.assertEqual(
            dossier / "Test_Alpha-20260102-030405-2.png",
            emu.screenshot_path(self.racine, "Test_Alpha", moment),
        )
        with self.assertRaises(ValueError):
            emu.screenshot_path(self.racine, "../x", moment)

    def test_screenshot_writes_the_png_in_0600(self):
        run = FauxRun(lambda argv: (0, PNG))
        chemin = self.racine / "capture.png"
        self.assertEqual((True, ""), emu.screenshot("emulator-5554", chemin, run=run))
        self.assertEqual(
            ["adb", "-s", "emulator-5554", "exec-out", "screencap", "-p"],
            run.appels[0],
        )
        self.assertEqual(PNG, chemin.read_bytes())
        self.assertEqual(0o600, stat.S_IMODE(chemin.stat().st_mode))

    def test_screenshot_without_png_writes_nothing(self):
        run = FauxRun(lambda argv: (1, b"error: device offline"))
        chemin = self.racine / "capture.png"
        ok, message = emu.screenshot("emulator-5554", chemin, run=run)
        self.assertFalse(ok)
        self.assertIn("device offline", message)
        self.assertFalse(chemin.exists())

    def test_open_webview_store(self):
        run = FauxRun(
            lambda argv: (0, "Starting: Intent { act=android.intent.action.VIEW }\n")
        )
        self.assertTrue(emu.open_webview_store("emulator-5554", run=run)[0])
        self.assertEqual(
            [
                "adb",
                "-s",
                "emulator-5554",
                "shell",
                "am",
                "start",
                "-a",
                "android.intent.action.VIEW",
                "-d",
                "'market://details?id=com.google.android.webview'",
            ],
            run.appels[0],
        )
        sans = FauxRun(
            lambda argv: (0, "Error: Activity not started, unable to resolve Intent\n")
        )
        self.assertFalse(emu.open_webview_store("emulator-5554", run=sans)[0])

    def test_has_play_store(self):
        jamais = FauxRun(lambda argv: (_ for _ in ()).throw(AssertionError(argv)))
        avec = emu.AvdInfo("Test_A", playstore=True)
        self.assertTrue(emu.has_play_store("emulator-5554", avec, run=jamais))
        sans = emu.AvdInfo("Test_B", path=self.racine)
        self.assertFalse(emu.has_play_store("emulator-5554", sans, run=jamais))

        def repondre(chemin):
            return FauxRun(
                lambda argv: (
                    (0, f"package:{chemin}\n")
                    if argv[-1] == emu.PLAY_STORE_PACKAGE
                    else (1, "")
                )
            )

        store = repondre("/system/priv-app/Phonesky/Phonesky.apk")
        self.assertTrue(emu.has_play_store("emulator-5554", None, run=store))
        stub = repondre("/system/app/LicenseChecker/LicenseChecker.apk")
        self.assertFalse(emu.has_play_store("emulator-5554", None, run=stub))
        absent = FauxRun(lambda argv: (1, ""))
        self.assertFalse(
            emu.has_play_store("emulator-5554", emu.AvdInfo("Test_C"), run=absent)
        )


class LeMenuApplication(unittest.TestCase):
    """[27]-[30] du menu Mobile, joués sur un TODO sans __init__ : l'APK
    dans un dossier temporaire, adb et l'installation doublés."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.racine = Path(self.tmp.name)
        pile = contextlib.ExitStack()
        self.addCleanup(pile.close)
        pile.callback(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "fr"
        patch = lambda nom, **kw: pile.enter_context(  # noqa: E731
            mock.patch.object(emu, nom, **kw)
        )
        pile.enter_context(mock.patch.object(mobile_menu, "RACINE", self.racine))
        pile.enter_context(
            mock.patch.object(subprocess, "run", side_effect=AssertionError("run"))
        )
        pile.enter_context(
            mock.patch.object(subprocess, "Popen", side_effect=AssertionError("Popen"))
        )
        pile.enter_context(
            mock.patch.object(mobile_adb, "adb_path", return_value="adb")
        )
        pile.enter_context(
            mock.patch.object(mobile_adb, "app_package", return_value="ca.test.app")
        )
        self.install = pile.enter_context(
            mock.patch.object(ph, "install_apk", return_value=("ok", "Success"))
        )
        self.installed = patch("package_installed", return_value=True)
        self.launch = patch("launch_app", return_value=(True, "Starting"))
        self.capture = patch("screenshot", return_value=(True, ""))
        self.store = patch("open_webview_store", return_value=(True, ""))
        self.play = patch("has_play_store", return_value=True)
        self.todo = TODO.__new__(TODO)
        self.todo._mobile_compile_and_run = mock.Mock()
        self.alpha = emu.EmulatorStatus(
            "Test_Alpha_API_33",
            emu.AvdInfo("Test_Alpha_API_33", api="33", abi="x86_64"),
            state="ready",
            serial="emulator-5554",
            pid=4242,
            webview="120.0.6099.230",
        )
        self.statuts = [
            self.alpha,
            emu.EmulatorStatus(
                "Test_Beta",
                emu.AvdInfo("Test_Beta"),
                state="booting",
                serial="emulator-5556",
            ),
            emu.EmulatorStatus("Test_Omega", emu.AvdInfo("Test_Omega", api="30")),
        ]
        self.todo._mobile_emulator_statuses = lambda: self.statuts
        self.apk = emu.debug_apk(self.racine)

    def jouer(self, methode, reponses):
        sortie = io.StringIO()
        with (
            mock.patch("builtins.input", side_effect=reponses),
            contextlib.redirect_stdout(sortie),
        ):
            getattr(self.todo, methode)()
        return sortie.getvalue()

    # Installer

    def test_install_on_the_only_ready_emulator(self):
        ecrire_apk(self.apk, ["arm64-v8a", "x86_64"])
        sortie = self.jouer("_mobile_emulator_install_app", [""])
        self.install.assert_called_once_with("emulator-5554", self.apk, adb="adb")
        self.assertIn("Test_Alpha_API_33", sortie)
        self.assertIn("arm64-v8a, x86_64", sortie)
        self.assertIn("install -r", sortie)
        self.launch.assert_not_called()

    def test_install_then_launch(self):
        ecrire_apk(self.apk, ["x86_64"])
        self.jouer("_mobile_emulator_install_app", ["o"])
        self.launch.assert_called_once_with("emulator-5554", "ca.test.app", adb="adb")

    def test_missing_apk_explains_all_abis_and_offers_the_build(self):
        sortie = self.jouer("_mobile_emulator_install_app", [""])
        self.assertIn(str(self.apk), sortie)
        self.assertIn("ALL_ABIS=1", sortie)
        self.todo._mobile_compile_and_run.assert_not_called()
        self.install.assert_not_called()
        self.jouer("_mobile_emulator_install_app", ["o"])
        self.todo._mobile_compile_and_run.assert_called_once_with()

    def test_apk_without_the_emulator_abi_installs_nothing(self):
        ecrire_apk(self.apk, ["arm64-v8a"])
        sortie = self.jouer("_mobile_emulator_install_app", [""])
        self.assertIn("x86_64", sortie)
        self.assertIn("ALL_ABIS=1", sortie)
        self.install.assert_not_called()

    def test_other_signature_never_uninstalls(self):
        ecrire_apk(self.apk, ["x86_64"])
        self.install.return_value = (
            "incompatible_signature",
            "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE]",
        )
        sortie = self.jouer("_mobile_emulator_install_app", [])
        self.assertIn("ne désinstalle jamais", sortie)
        self.assertEqual(1, self.install.call_count)

    def test_install_refuses_a_phone_serial(self):
        ecrire_apk(self.apk, ["x86_64"])
        self.todo._mobile_emulator_pick_ready = lambda: emu.EmulatorStatus(
            "Test_Faux",
            emu.AvdInfo("Test_Faux", abi="x86_64"),
            state="ready",
            serial=USB,
        )
        sortie = self.jouer("_mobile_emulator_install_app", [])
        self.assertIn("n'est pas celui d'un émulateur", sortie)
        self.install.assert_not_called()

    def test_no_ready_emulator_nor_phone(self):
        ecrire_apk(self.apk, ["x86_64"])
        self.statuts = [
            emu.EmulatorStatus(
                "Test_Faux", emu.AvdInfo("Test_Faux"), state="ready", serial=USB
            ),
            self.statuts[1],
        ]
        sortie = self.jouer("_mobile_emulator_install_app", [])
        self.assertIn("Aucun émulateur prêt", sortie)
        self.assertNotIn(USB, sortie)
        self.install.assert_not_called()

    # Lancer

    def test_launch_picks_among_several(self):
        self.statuts.append(
            emu.EmulatorStatus(
                "Test_Gamma",
                emu.AvdInfo("Test_Gamma"),
                state="ready",
                serial="emulator-5558",
            )
        )
        sortie = self.jouer("_mobile_emulator_launch_app", ["2"])
        self.assertNotIn("Test_Beta", sortie)
        self.launch.assert_called_once_with("emulator-5558", "ca.test.app", adb="adb")
        self.assertIn("ca.test.app", sortie)

    def test_launch_without_the_app_says_to_install(self):
        self.installed.return_value = False
        sortie = self.jouer("_mobile_emulator_launch_app", [])
        self.assertIn("n'est pas installé", sortie)
        self.launch.assert_not_called()

    # Capturer

    def test_screenshot_under_private(self):
        sortie = self.jouer("_mobile_emulator_screenshot", [])
        serial, chemin = self.capture.call_args.args
        self.assertEqual("emulator-5554", serial)
        dossier = self.racine / "private" / "mobile" / "screenshots"
        self.assertEqual(dossier, chemin.parent)
        self.assertTrue(chemin.name.startswith("Test_Alpha_API_33-"))
        self.assertEqual(0o700, stat.S_IMODE(dossier.stat().st_mode))
        self.assertIn(str(chemin), sortie)

    def test_screenshot_failure(self):
        self.capture.return_value = (False, "error: device offline")
        sortie = self.jouer("_mobile_emulator_screenshot", [])
        self.assertIn("device offline", sortie)

    # WebView

    def test_webview_with_the_play_store_opens_its_page(self):
        sortie = self.jouer("_mobile_emulator_webview", [""])
        self.assertIn("120.0.6099.230", sortie)
        self.assertIn("compte Google", sortie)
        self.store.assert_called_once_with("emulator-5554", adb="adb")

    def test_webview_page_declined(self):
        self.jouer("_mobile_emulator_webview", ["n"])
        self.store.assert_not_called()

    def test_webview_without_the_play_store_suggests_an_image(self):
        self.play.return_value = False
        self.alpha.webview = "74.0.3729.185"
        sortie = self.jouer("_mobile_emulator_webview", [])
        self.assertIn("74.0.3729.185", sortie)
        self.assertIn("google_apis_playstore", sortie)
        self.assertIn(str(mobile_bench.WEBVIEW_MIN_MAJOR), sortie)
        self.store.assert_not_called()

    def test_every_new_message_is_translated(self):
        for cle in (
            "App on an emulator",
            "Install the app on an emulator",
            "Launch the app on an emulator",
            "Screenshot of an emulator",
            "WebView of an emulator",
        ):
            with self.subTest(cle=cle):
                entree = todo_i18n.TRANSLATIONS[cle]
                self.assertTrue(entree["fr"] and entree["en"])


LISTE_INSTANTANES = (
    "List of snapshots present on all disks:\n"
    "ID        TAG                 VM SIZE                DATE       VM CLOCK\n"
    "--        default_boot           412M 2026-01-02 03:04:05   00:10:00.000\n"
    "--        snap_test_un           398M 2026-01-03 04:05:06   00:02:00.000\n"
    "OK\n"
)

STATUT_RESEAU = (
    "Current network status:\n"
    "  download speed:      14400 bits/s (1.8 KB/s)\n"
    "  upload speed:        14400 bits/s (1.8 KB/s)\n"
    "  minimum latency:  150 ms\n"
    "  maximum latency:  550 ms\n"
    "OK\n"
)

STATUT_BATTERIE = (
    "AC: offline\nstatus: Discharging\nhealth: Good\npresent: true\ncapacity: 15\nOK\n"
)


def reponses_simulation(argv):
    """Un émulateur inventé (emulator-5554) qui répond à la console et aux
    réglages d'Android : mode avion désactivé, Wi-Fi et données allumés."""
    reste = argv[3:]
    if reste[:2] == ["shell", "settings"]:
        return 0, {"airplane_mode_on": "0\n", "wifi_on": "1\n", "mobile_data": "1\n"}[
            reste[-1]
        ]
    if reste == ["emu", "network", "status"]:
        return 0, STATUT_RESEAU
    if reste == ["emu", "power", "display"]:
        return 0, STATUT_BATTERIE
    if reste[0] == "emu":
        return 0, "OK\n"
    if reste[0] == "shell":
        return 0, ""
    raise AssertionError(argv)


JAMAIS = FauxRun(lambda argv: (_ for _ in ()).throw(AssertionError(argv)))


class LesInstantanes(unittest.TestCase):
    """Les instantanés par la console de l'émulateur, avec un `run`
    doublé."""

    def test_parse_the_console_table(self):
        self.assertEqual(
            [
                emu.AvdSnapshot(
                    "default_boot", "412M 2026-01-02 03:04:05 00:10:00.000"
                ),
                emu.AvdSnapshot(
                    "snap_test_un", "398M 2026-01-03 04:05:06 00:02:00.000"
                ),
            ],
            emu.parse_snapshot_list(LISTE_INSTANTANES),
        )
        self.assertEqual(
            [], emu.parse_snapshot_list("There is no snapshot available.\nOK\n")
        )

    def test_a_name_with_spaces_is_read_whole(self):
        ligne = (
            "--        Un essai              398M 2026-01-03 04:05:06   00:02:00.000\n"
        )
        self.assertEqual(
            [emu.AvdSnapshot("Un essai", "398M 2026-01-03 04:05:06 00:02:00.000")],
            emu.parse_snapshot_list(ligne),
        )
        self.assertFalse(emu.is_snapshot_name("Un essai"))

    def test_list_and_loaded(self):
        run = FauxRun(
            lambda argv: (
                (0, LISTE_INSTANTANES) if argv[-1] == "list" else (0, "(null)\nOK\n")
            )
        )
        ok, instantanes, _message = emu.snapshot_list("emulator-5554", run=run)
        self.assertTrue(ok)
        self.assertEqual(
            ["default_boot", "snap_test_un"], [i.name for i in instantanes]
        )
        self.assertEqual(
            ["adb", "-s", "emulator-5554", "emu", "avd", "snapshot", "list"],
            run.appels[0],
        )
        self.assertIsNone(emu.snapshot_loaded("emulator-5554", run=run))
        charge = FauxRun(lambda argv: (0, "snap_test_un\nOK\n"))
        self.assertEqual(
            "snap_test_un", emu.snapshot_loaded("emulator-5554", run=charge)
        )

    def test_save_load_delete(self):
        for fonction, verbe in (
            (emu.snapshot_save, "save"),
            (emu.snapshot_load, "load"),
            (emu.snapshot_delete, "delete"),
        ):
            with self.subTest(verbe=verbe):
                run = FauxRun(lambda argv: (0, "OK\n"))
                self.assertEqual(
                    (True, ""), fonction("emulator-5554", "snap-1_a", run=run)
                )
                self.assertEqual(
                    [
                        "adb",
                        "-s",
                        "emulator-5554",
                        "emu",
                        "avd",
                        "snapshot",
                        verbe,
                        "snap-1_a",
                    ],
                    run.appels[0],
                )

    def test_a_ko_line_fails_although_adb_exits_0(self):
        run = FauxRun(lambda argv: (0, "KO: snapshot not found\n"))
        self.assertEqual(
            (False, "KO: snapshot not found"),
            emu.snapshot_load("emulator-5554", "absent", run=run),
        )
        self.assertFalse(emu.snapshot_list("emulator-5554", run=run)[0])

    def test_phone_and_bad_names_refused_before_any_command(self):
        for nom in ("", "a b", "../x", "-x", "x;reboot", "été", None):
            with self.subTest(nom=nom), self.assertRaises(ValueError):
                emu.snapshot_save("emulator-5554", nom, run=JAMAIS)
        for appel in (
            lambda: emu.snapshot_list(USB, run=JAMAIS),
            lambda: emu.snapshot_save(USB, "snap", run=JAMAIS),
            lambda: emu.snapshot_load(USB, "snap", run=JAMAIS),
            lambda: emu.snapshot_delete(USB, "snap", run=JAMAIS),
            lambda: emu.console(USB, ["kill"], run=JAMAIS),
            lambda: emu.device_shell(USB, ["reboot"], run=JAMAIS),
        ):
            with self.assertRaises(ValueError):
                appel()
        self.assertEqual([], JAMAIS.appels)


class LaSimulation(unittest.TestCase):
    """Réseau, mode avion, débit, latence et batterie, avec un `run`
    doublé."""

    def setUp(self):
        self.run = FauxRun(reponses_simulation)

    def commandes(self):
        """Les commandes envoyées, sans `adb -s <serial>`."""
        return [a[3:] for a in self.run.appels]

    def test_parse_network_and_power(self):
        self.assertEqual(
            {
                "down_bps": 14400,
                "up_bps": 14400,
                "latency_min": 150,
                "latency_max": 550,
            },
            emu.parse_network_status(STATUT_RESEAU),
        )
        self.assertEqual(
            {"ac": False, "battery_status": "discharging", "capacity": 15},
            emu.parse_power_display(STATUT_BATTERIE),
        )
        self.assertEqual({}, emu.parse_power_display("KO: unknown\n"))

    def test_state(self):
        etat = emu.simulation_state("emulator-5554", run=self.run)
        self.assertEqual(
            emu.SimulationState(
                airplane=False,
                wifi=True,
                data=True,
                down_bps=14400,
                up_bps=14400,
                latency_min=150,
                latency_max=550,
                ac=False,
                battery_status="discharging",
                capacity=15,
            ),
            etat,
        )
        self.assertEqual(["emulator-5554"], sorted(set(self.run.series())))

    def test_unreadable_state_is_none(self):
        run = FauxRun(lambda argv: (1, "error: device offline"))
        self.assertEqual(
            emu.SimulationState(), emu.simulation_state("emulator-5554", run=run)
        )

    def test_network_and_airplane(self):
        self.assertTrue(emu.set_network("emulator-5554", False, run=self.run)[0])
        self.assertTrue(emu.set_airplane("emulator-5554", True, run=self.run)[0])
        self.assertEqual(
            [
                ["shell", "svc", "wifi", "disable"],
                ["shell", "svc", "data", "disable"],
                ["shell", "cmd", "connectivity", "airplane-mode", "enable"],
            ],
            self.commandes(),
        )

    def test_shell_refusal_fails(self):
        run = FauxRun(
            lambda argv: (0, "Security exception: Uid 2000 does not have access\n")
        )
        ok, message = emu.set_network("emulator-5554", True, run=run)
        self.assertFalse(ok)
        self.assertIn("Security exception", message)
        self.assertEqual(2, len(run.appels))

    def test_missing_cmd_implementation_fails(self):
        run = FauxRun(lambda argv: (0, "No shell command implementation.\n"))
        self.assertFalse(emu.set_airplane("emulator-5554", True, run=run)[0])

    def test_profiles(self):
        emu.set_network_profile("emulator-5554", "edge", run=self.run)
        emu.set_network_profile("emulator-5554", "full", run=self.run)
        self.assertEqual(
            [
                ["emu", "network", "speed", "edge"],
                ["emu", "network", "delay", "edge"],
                ["emu", "network", "speed", "full"],
                ["emu", "network", "delay", "none"],
            ],
            self.commandes(),
        )
        with self.assertRaises(ValueError):
            emu.set_network_profile("emulator-5554", "5g;kill", run=JAMAIS)

    def test_battery_and_charger(self):
        emu.set_battery("emulator-5554", 15, run=self.run)
        emu.set_charger("emulator-5554", False, run=self.run)
        emu.set_charger("emulator-5554", True, run=self.run)
        self.assertEqual(
            [
                ["emu", "power", "capacity", "15"],
                ["emu", "power", "ac", "off"],
                ["emu", "power", "status", "discharging"],
                ["emu", "power", "ac", "on"],
                ["emu", "power", "status", "charging"],
            ],
            self.commandes(),
        )
        for niveau in (-1, 101, "50", 1.5, True):
            with self.subTest(niveau=niveau), self.assertRaises(ValueError):
                emu.set_battery("emulator-5554", niveau, run=JAMAIS)

    def test_reset_skips_airplane_mode_already_off(self):
        self.assertEqual(
            (True, ""), emu.reset_simulation("emulator-5554", run=self.run)
        )
        self.assertEqual(
            [
                ["shell", "settings", "get", "global", "airplane_mode_on"],
                ["shell", "svc", "wifi", "enable"],
                ["shell", "svc", "data", "enable"],
                ["emu", "network", "speed", "full"],
                ["emu", "network", "delay", "none"],
                ["emu", "power", "ac", "on"],
                ["emu", "power", "status", "charging"],
                ["emu", "power", "capacity", "100"],
            ],
            self.commandes(),
        )

    def test_reset_goes_on_after_a_failure(self):
        def repondre(argv):
            if argv[3:5] == ["shell", "settings"]:
                return 0, "1\n"
            if "airplane-mode" in argv:
                return 0, "cmd: Can't find service: connectivity\n"
            return 0, "OK\n" if argv[3] == "emu" else ""

        run = FauxRun(repondre)
        ok, message = emu.reset_simulation("emulator-5554", run=run)
        self.assertFalse(ok)
        self.assertIn("connectivity", message)
        self.assertEqual(["emu", "power", "capacity", "100"], run.appels[-1][3:])

    def test_phone_refused_before_any_command(self):
        for appel in (
            lambda: emu.simulation_state(USB, run=JAMAIS),
            lambda: emu.set_network(USB, True, run=JAMAIS),
            lambda: emu.set_airplane(USB, True, run=JAMAIS),
            lambda: emu.set_network_profile(USB, "lte", run=JAMAIS),
            lambda: emu.set_battery(USB, 50, run=JAMAIS),
            lambda: emu.set_charger(USB, True, run=JAMAIS),
            lambda: emu.reset_simulation(USB, run=JAMAIS),
        ):
            with self.assertRaises(ValueError):
                appel()
        self.assertEqual([], JAMAIS.appels)

    def test_rate(self):
        self.assertEqual("14.4 kbit/s", emu.format_rate(14400))
        self.assertEqual("173.0 Mbit/s", emu.format_rate(173_000_000))
        self.assertEqual("?", emu.format_rate(None))


class LeMenuInstantanesSimulation(unittest.TestCase):
    """[31]-[32] du menu Mobile, joués sur un TODO sans __init__ : la
    console et le shell de l'émulateur doublés."""

    def setUp(self):
        pile = contextlib.ExitStack()
        self.addCleanup(pile.close)
        pile.callback(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "fr"
        patch = lambda nom, **kw: pile.enter_context(  # noqa: E731
            mock.patch.object(emu, nom, **kw)
        )
        pile.enter_context(
            mock.patch.object(subprocess, "run", side_effect=AssertionError("run"))
        )
        pile.enter_context(
            mock.patch.object(mobile_adb, "adb_path", return_value="adb")
        )
        pile.enter_context(mock.patch.object(mobile_menu.time, "sleep"))
        self.liste = patch(
            "snapshot_list",
            return_value=(True, emu.parse_snapshot_list(LISTE_INSTANTANES), ""),
        )
        patch("snapshot_loaded", return_value="snap_test_un")
        self.save = patch("snapshot_save", return_value=(True, ""))
        self.load = patch("snapshot_load", return_value=(True, ""))
        self.delete = patch("snapshot_delete", return_value=(True, ""))
        self.etats = [
            emu.SimulationState(False, True, True, 0, 0, 0, 0, True, "charging", 100),
            emu.SimulationState(False, False, False, 0, 0, 0, 0, True, "charging", 100),
        ]
        self.etat = patch("simulation_state", side_effect=self.etats)
        self.reseau = patch("set_network", return_value=(True, ""))
        self.avion = patch("set_airplane", return_value=(True, ""))
        self.profil = patch("set_network_profile", return_value=(True, ""))
        self.batterie = patch("set_battery", return_value=(True, ""))
        self.chargeur = patch("set_charger", return_value=(True, ""))
        self.normal = patch("reset_simulation", return_value=(True, ""))
        self.todo = TODO.__new__(TODO)
        self.statuts = [
            emu.EmulatorStatus(
                "Test_Alpha_API_33",
                emu.AvdInfo("Test_Alpha_API_33", api="33"),
                state="ready",
                serial="emulator-5554",
            ),
            emu.EmulatorStatus(
                "Test_Faux", emu.AvdInfo("Test_Faux"), state="ready", serial=USB
            ),
        ]
        self.todo._mobile_emulator_statuses = lambda: self.statuts

    def jouer(self, methode, reponses):
        sortie = io.StringIO()
        with (
            mock.patch("builtins.input", side_effect=reponses),
            contextlib.redirect_stdout(sortie),
        ):
            getattr(self.todo, methode)()
        return sortie.getvalue()

    # Instantanés

    def test_list_then_back(self):
        sortie = self.jouer("_mobile_emulator_snapshots", [""])
        self.assertIn("default_boot", sortie)
        self.assertIn("Chargé dans cette session : snap_test_un", sortie)
        self.assertNotIn(USB, sortie)
        self.liste.assert_called_once_with("emulator-5554", adb="adb")

    def test_save_with_the_proposed_name(self):
        self.jouer("_mobile_emulator_snapshots", ["1", "", "0"])
        serial, nom = self.save.call_args.args
        self.assertEqual("emulator-5554", serial)
        self.assertRegex(nom, r"^snap_\d{8}_\d{6}$")

    def test_invalid_name_saves_nothing(self):
        sortie = self.jouer("_mobile_emulator_snapshots", ["1", "a;b", ""])
        self.assertIn("Nom d'instantané invalide", sortie)
        self.save.assert_not_called()

    def test_replacing_a_snapshot_needs_its_name(self):
        self.jouer("_mobile_emulator_snapshots", ["1", "snap_test_un", "o", ""])
        self.save.assert_not_called()
        self.jouer(
            "_mobile_emulator_snapshots", ["1", "snap_test_un", "snap_test_un", ""]
        )
        self.save.assert_called_once_with("emulator-5554", "snap_test_un", adb="adb")

    def test_load_asks_first(self):
        self.jouer("_mobile_emulator_snapshots", ["2", "2", "", ""])
        self.load.assert_not_called()
        self.jouer("_mobile_emulator_snapshots", ["2", "2", "o", ""])
        self.load.assert_called_once_with("emulator-5554", "snap_test_un", adb="adb")

    def test_delete_needs_the_typed_name(self):
        sortie = self.jouer("_mobile_emulator_snapshots", ["3", "1", "o", ""])
        self.assertIn("Rien à faire", sortie)
        self.delete.assert_not_called()
        self.jouer("_mobile_emulator_snapshots", ["3", "1", "default_boot", ""])
        self.delete.assert_called_once_with("emulator-5554", "default_boot", adb="adb")

    def test_a_name_todo_cannot_send_is_flagged_and_refused_at_once(self):
        self.liste.return_value = (
            True,
            [emu.AvdSnapshot("Un essai", "398M"), emu.AvdSnapshot("default_boot")],
            "",
        )
        sortie = self.jouer("_mobile_emulator_snapshots", ["3", "1", "2", "1", ""])
        self.assertIn("[1] Un essai  398M  (nom hors TODO)", sortie)
        self.assertIn("TODO ne l'envoie pas à la console", sortie)
        self.delete.assert_not_called()
        self.load.assert_not_called()

    def test_console_refusal_is_shown(self):
        self.delete.return_value = (False, "KO: snapshot busy")
        sortie = self.jouer(
            "_mobile_emulator_snapshots", ["3", "1", "default_boot", ""]
        )
        self.assertIn("KO: snapshot busy", sortie)

    def test_unreadable_list_stops(self):
        self.liste.return_value = (False, [], "error: device offline")
        sortie = self.jouer("_mobile_emulator_snapshots", [])
        self.assertIn("device offline", sortie)

    # Simulation

    def test_state_before_and_after(self):
        sortie = self.jouer("_mobile_emulator_simulate", ["2", ""])
        self.reseau.assert_called_once_with("emulator-5554", False, adb="adb")
        avant, apres = sortie.split("État après")
        self.assertIn("Wi-Fi : activé", avant)
        self.assertIn("sans limite", avant)
        self.assertIn("100 %, en charge, chargeur branché", avant)
        self.assertIn("Wi-Fi : désactivé", apres)
        self.assertEqual(2, self.etat.call_count)

    def test_airplane_mode_explains_the_network_line(self):
        self.etat.side_effect = None
        self.etat.return_value = emu.SimulationState(
            True, True, True, 0, 0, 0, 0, True, "charging", 100
        )
        sortie = self.jouer("_mobile_emulator_simulate", [""])
        self.assertIn("données mobiles : activé (coupés par le mode avion)", sortie)

    def test_every_action(self):
        self.etat.side_effect = None
        self.etat.return_value = emu.SimulationState(
            True, False, None, 14400, 14400, 150, 550, False, "discharging", 15
        )
        sortie = self.jouer(
            "_mobile_emulator_simulate",
            ["1", "3", "4", "5", "2", "6", "", "7", "8", "9", "0"],
        )
        self.reseau.assert_called_once_with("emulator-5554", True, adb="adb")
        self.assertEqual(
            [
                mock.call("emulator-5554", True, adb="adb"),
                mock.call("emulator-5554", False, adb="adb"),
            ],
            self.avion.call_args_list,
        )
        self.profil.assert_called_once_with("emulator-5554", "edge", adb="adb")
        self.batterie.assert_called_once_with(
            "emulator-5554", emu.LOW_BATTERY, adb="adb"
        )
        self.assertEqual(
            [
                mock.call("emulator-5554", True, adb="adb"),
                mock.call("emulator-5554", False, adb="adb"),
            ],
            self.chargeur.call_args_list,
        )
        self.normal.assert_called_once_with("emulator-5554", adb="adb")
        self.assertIn("14.4 kbit/s", sortie)
        self.assertIn("150–550 ms", sortie)
        self.assertIn("15 %, en décharge, chargeur débranché", sortie)

    def test_cancelled_profile_and_bad_level_change_nothing(self):
        sortie = self.jouer("_mobile_emulator_simulate", ["5", "", "6", "101", "x", ""])
        self.profil.assert_not_called()
        self.batterie.assert_not_called()
        self.assertIn("Choix inconnu : x", sortie)
        self.assertEqual(1, self.etat.call_count)

    def test_refusal_is_shown(self):
        self.avion.return_value = (False, "cmd: Can't find service: connectivity")
        sortie = self.jouer("_mobile_emulator_simulate", ["3", ""])
        self.assertIn("L'émulateur a refusé", sortie)
        self.assertIn("connectivity", sortie)

    def test_no_ready_emulator_nor_phone(self):
        self.statuts = self.statuts[1:]
        sortie = self.jouer("_mobile_emulator_simulate", [])
        self.assertIn("Aucun émulateur prêt", sortie)
        self.etat.assert_not_called()
        sortie = self.jouer("_mobile_emulator_snapshots", [])
        self.liste.assert_not_called()

    def test_every_new_message_is_translated(self):
        for cle in (
            "Snapshots and simulation",
            "Snapshots of an emulator",
            "Simulate network and battery on an emulator",
            *mobile_menu.ETATS_BATTERIE.values(),
            "on",
            "off",
        ):
            with self.subTest(cle=cle):
                entree = todo_i18n.TRANSLATIONS[cle]
                self.assertTrue(entree["fr"] and entree["en"])


if __name__ == "__main__":
    unittest.main()
