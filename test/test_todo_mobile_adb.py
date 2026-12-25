#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""TODO › Exécution › Mobile : la logique adb et son menu.

Aucun adb ne part : subprocess.run et subprocess.Popen sont remplacés pour
tout le fichier, par des doubles qui répondent ce qu'on leur fixe et lèvent
sur toute commande imprévue. Les numéros de série, modèles, adresses
(192.0.2.0/24, réservée à la documentation) et ports sont inventés.

Ce que ces tests gardent :

- `adb devices -l` se lit en appareils, transport USB, Wi-Fi ou émulateur
  compris, en-tête et lignes du démon ignorés ;
- l'IP Wi-Fi vient de wlan0, puis d'une route Wi-Fi, jamais d'une route
  de données mobiles ;
- seule la sortie standard d'adb se lit en appareils ;
- mDNS ne rend que le service de l'hôte appairé ; l'appairage prend
  l'adresse annoncée, en fait choisir une parmi plusieurs, et ne demande
  l'IP:port que si rien n'est annoncé ;
- connect, pair, tcpip et disconnect jugent la sortie d'adb, qui sort en 0
  même sur un échec ;
- l'adresse Wi-Fi se retient en 0600 après une connexion réussie, un
  souvenir illisible se lit vide, et le pas de reconnexion suit l'ordre :
  adresse listée, reconnexion, tcpip par le câble, mDNS, perdu ;
- les filtres de logcat, le chemin et les droits de la copie du journal ;
  `logcat -d` rend la sortie standard seule, `am start` juge son texte,
  qui sort en 0 sur une activité inconnue, et l'heure du téléphone se lit
  en millisecondes, None sur un échec ;
- le flux s'arrête sur Ctrl+C sans lever, la copie tient ce qui a été lu ;
- chaque entrée du menu dit comment installer adb quand il manque ;
- la configuration Wi-Fi, l'appairage et les journaux enchaînent les bonnes
  commandes, et chaque échec d'adb arrête l'enchaînement sur son message ;
- chaque libellé a ses deux langues, et l'entrée [23] d'Exécution mène au
  menu Mobile.
"""

import contextlib
import io
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.argv = ["todo.py"]

from script.todo import mobile_adb  # noqa: E402
from script.todo import mobile_menu  # noqa: E402
from script.todo import todo_i18n  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

ADB = "/opt/invented/platform-tools/adb"
USB = "MOBTEST0001"
USB2 = "MOBTEST0002"
IP = "192.0.2.10"
WIFI = f"{IP}:5555"

DEVICES_USB = f"""List of devices attached
{USB}             device usb:1-1 product:testprod model:TESTPHONE_A device:testdev transport_id:1

"""
DEVICES_USB_ET_WIFI = f"""List of devices attached
{USB}             device usb:1-1 product:testprod model:TESTPHONE_A device:testdev transport_id:1
{WIFI}       device product:testprod model:TESTPHONE_A device:testdev transport_id:2
"""

#: Ce que setUpModule pose, défait par tearDownModule dans l'ordre inverse.
_PILE = contextlib.ExitStack()


def setUpModule():
    global _PILE
    with contextlib.ExitStack() as pile:
        pile.callback(
            setattr, todo_i18n, "_current_lang", todo_i18n._current_lang
        )
        todo_i18n._current_lang = "fr"
        # Un appel non doublé lève au lieu de lancer adb.
        for nom in ("run", "Popen"):
            pile.enter_context(
                mock.patch.object(
                    mobile_adb.subprocess,
                    nom,
                    side_effect=AssertionError("adb réel lancé"),
                )
            )
        _PILE = pile.pop_all()


def tearDownModule():
    _PILE.close()


class Resultat:
    def __init__(self, code, sortie, erreur=""):
        self.returncode = code
        self.stdout = sortie
        self.stderr = erreur


class FauxRun:
    """Double de subprocess.run : `reponses` associe les arguments après
    l'exécutable à (code, sortie[, erreur]), ou à une liste de tels
    tuples servis dans l'ordre, le dernier restant. Retient chaque argv."""

    def __init__(self, reponses):
        self.reponses = dict(reponses)
        self.appels = []

    def __call__(self, argv, **_kw):
        self.appels.append(list(argv))
        cle = " ".join(argv[1:])
        if cle not in self.reponses:
            raise AssertionError(f"commande imprévue : {cle}")
        reponse = self.reponses[cle]
        if isinstance(reponse, list):
            reponse = reponse.pop(0) if len(reponse) > 1 else reponse[0]
        return Resultat(*reponse)

    def commandes(self):
        return [" ".join(a[1:]) for a in self.appels]


class FluxFactice:
    """La sortie d'un processus : des lignes, puis Ctrl+C si `coupe`."""

    def __init__(self, lignes, coupe=False):
        self.lignes = list(lignes)
        self.coupe = coupe
        self.ferme = False

    def __iter__(self):
        yield from self.lignes
        if self.coupe:
            raise KeyboardInterrupt

    def close(self):
        self.ferme = True


class FauxPopen:
    """Double de subprocess.Popen pour logcat."""

    def __init__(self, lignes, coupe=False):
        self.lignes = lignes
        self.coupe = coupe
        self.argv = None
        self.returncode = None
        self.termine = False

    def __call__(self, argv, **_kw):
        self.argv = list(argv)
        self.stdout = FluxFactice(self.lignes, self.coupe)
        if not self.coupe:
            self.returncode = 0
        return self

    def poll(self):
        return self.returncode

    def terminate(self):
        self.termine = True
        self.returncode = -15

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


class LaListeDesAppareils(unittest.TestCase):
    def test_header_daemon_and_blank_lines_are_skipped(self):
        texte = (
            "* daemon not running; starting now at tcp:5037\n"
            "* daemon started successfully\n" + DEVICES_USB
        )
        appareils = mobile_adb.parse_devices(texte)
        self.assertEqual(1, len(appareils))
        a = appareils[0]
        self.assertEqual(
            (USB, "device", "usb", "TESTPHONE_A", "testprod", "testdev"),
            (a.serial, a.state, a.transport, a.model, a.product, a.device),
        )
        self.assertTrue(a.pret)

    def test_transport_comes_from_the_serial(self):
        texte = (
            "List of devices attached\n"
            f"{WIFI} device model:TESTPHONE_A\n"
            "adb-MOBTEST0001-AbCdEf._adb-tls-connect._tcp device\n"
            "emulator-5560 device product:sdk\n"
            f"{USB2} unauthorized usb:1-2 transport_id:3\n"
            f"{USB} offline\n"
        )
        lu = [(a.transport, a.state) for a in mobile_adb.parse_devices(texte)]
        self.assertEqual(
            [
                ("wifi", "device"),
                ("wifi", "device"),
                ("emulator", "device"),
                ("usb", "unauthorized"),
                ("usb", "offline"),
            ],
            lu,
        )

    def test_no_permissions_is_one_state(self):
        texte = (
            f"{USB} no permissions (missing udev rules?); see [http://"
            "example.invalid/] usb:1-1 transport_id:1\n"
        )
        (a,) = mobile_adb.parse_devices(texte)
        self.assertEqual("no permissions", a.state)
        self.assertFalse(a.pret)

    def test_a_failing_adb_gives_no_device(self):
        run = FauxRun({"devices -l": (1, "error")})
        self.assertEqual([], mobile_adb.devices(ADB, run=run))

    def test_server_notices_on_stderr_are_not_devices(self):
        avis = (
            "adb server version (41) doesn't match this client (39);"
            " killing...\n* daemon started successfully\n"
        )
        run = FauxRun({"devices -l": (0, DEVICES_USB, avis)})
        self.assertEqual(
            [USB], [a.serial for a in mobile_adb.devices(ADB, run=run)]
        )


class LeCheminDAdb(unittest.TestCase):
    def test_the_path_wins(self):
        with mock.patch.object(
            mobile_adb.shutil, "which", return_value="/usr/bin/adb"
        ):
            self.assertEqual("/usr/bin/adb", mobile_adb.adb_path())

    def test_the_sdk_roots_are_searched_in_order(self):
        with (
            tempfile.TemporaryDirectory() as sdk,
            tempfile.TemporaryDirectory() as home,
            mock.patch.object(mobile_adb.shutil, "which", return_value=None),
        ):
            outils = Path(sdk) / "platform-tools"
            outils.mkdir()
            adb = outils / "adb"
            adb.write_text("#!/bin/sh\n")
            adb.chmod(0o755)
            self.assertEqual(
                str(adb),
                mobile_adb.adb_path({"ANDROID_HOME": sdk}, home=home),
            )
            self.assertIsNone(mobile_adb.adb_path({}, home=home))
            defaut = Path(home) / "Android" / "Sdk" / "platform-tools"
            defaut.mkdir(parents=True)
            (defaut / "adb").write_text("#!/bin/sh\n")
            (defaut / "adb").chmod(0o755)
            self.assertEqual(
                str(defaut / "adb"), mobile_adb.adb_path({}, home=home)
            )

    def test_timeout_and_missing_binary_give_a_code(self):
        def expire(*_a, **_k):
            raise subprocess.TimeoutExpired("adb", 1)

        def absent(*_a, **_k):
            raise FileNotFoundError("adb")

        self.assertEqual(124, mobile_adb.lancer(ADB, ["x"], run=expire)[0])
        self.assertEqual(127, mobile_adb.lancer(ADB, ["x"], run=absent)[0])

    def test_output_that_is_not_utf8_is_read_with_replacement(self):
        # Le faux run décode comme subprocess, avec les paramètres que
        # lancer lui passe : sans errors="replace", l'octet 0xff lève.
        def run(argv, **kw):
            brut = b"avant \xff apres"
            sortie = brut.decode(kw.get("encoding") or "utf-8", kw.get("errors") or "strict")
            return subprocess.CompletedProcess(argv, 0, sortie, "")

        code, sortie = mobile_adb.lancer(ADB, ["shell", "ss"], run=run)
        self.assertEqual(0, code)
        self.assertEqual("avant \ufffd apres", sortie)


class LAdresseWifi(unittest.TestCase):
    ADDR = f"-s {USB} shell ip -f inet addr show wlan0"
    ROUTE = f"-s {USB} shell ip route"

    def test_wlan0_first(self):
        run = FauxRun(
            {
                self.ADDR: (
                    0,
                    "30: wlan0: <BROADCAST,UP>\n"
                    f"    inet {IP}/24 brd 192.0.2.255 scope global wlan0\n",
                )
            }
        )
        self.assertEqual(IP, mobile_adb.wifi_ip(USB, adb=ADB, run=run))
        self.assertEqual([self.ADDR], run.commandes())

    def test_the_route_of_wlan_is_preferred(self):
        run = FauxRun(
            {
                self.ADDR: (1, 'Device "wlan0" does not exist.\n'),
                self.ROUTE: (
                    0,
                    "198.51.100.0/24 dev rmnet0 scope link src 198.51.100.7\n"
                    "192.0.2.0/24 dev wlan1 proto kernel scope link"
                    f" src {IP}\n",
                ),
            }
        )
        self.assertEqual(IP, mobile_adb.wifi_ip(USB, adb=ADB, run=run))

    def test_no_address_gives_none(self):
        run = FauxRun({self.ADDR: (0, ""), self.ROUTE: (0, "")})
        self.assertIsNone(mobile_adb.wifi_ip(USB, adb=ADB, run=run))

    def test_a_mobile_data_route_is_not_wifi(self):
        for route in (
            "198.51.100.0/30 dev rmnet_data1 proto kernel scope link"
            " src 198.51.100.2\n",
            "198.51.100.0/24 dev ccmni0 scope link src 198.51.100.7\n"
            "203.0.113.0/24 dev tun0 scope link src 203.0.113.5\n",
        ):
            with self.subTest(route=route):
                run = FauxRun({self.ADDR: (0, ""), self.ROUTE: (0, route)})
                self.assertIsNone(mobile_adb.wifi_ip(USB, adb=ADB, run=run))


class LesVerdictsDAdb(unittest.TestCase):
    def test_connect_reads_the_text_not_the_code(self):
        cas = {
            f"connected to {WIFI}": True,
            f"already connected to {WIFI}": True,
            f"failed to connect to '{WIFI}': Connection refused": False,
            f"cannot connect to {WIFI}: No route to host": False,
            "unable to connect": False,
        }
        for sortie, attendu in cas.items():
            with self.subTest(sortie=sortie):
                run = FauxRun({f"connect {WIFI}": (0, sortie)})
                ok, message = mobile_adb.connect(WIFI, adb=ADB, run=run)
                self.assertEqual(attendu, ok)
                self.assertEqual(sortie, message)

    def test_tcpip_pair_disconnect(self):
        run = FauxRun(
            {
                f"-s {USB} tcpip 5555": (
                    0,
                    "restarting in TCP mode port: 5555",
                ),
                "pair 192.0.2.10:39101 123456": (
                    0,
                    "Successfully paired to 192.0.2.10:39101 [guid=adb-x]",
                ),
                "disconnect": (0, "disconnected everything"),
                f"disconnect {WIFI}": (1, f"error: no such device '{WIFI}'"),
            }
        )
        self.assertTrue(mobile_adb.enable_tcpip(USB, adb=ADB, run=run)[0])
        self.assertTrue(
            mobile_adb.pair("192.0.2.10:39101", "123456", adb=ADB, run=run)[0]
        )
        self.assertTrue(mobile_adb.disconnect(adb=ADB, run=run)[0])
        self.assertFalse(mobile_adb.disconnect(WIFI, adb=ADB, run=run)[0])
        echec = FauxRun({f"-s {USB} tcpip 5555": (1, "error: closed")})
        self.assertFalse(mobile_adb.enable_tcpip(USB, adb=ADB, run=echec)[0])

    def test_connect_retry_stops_on_success(self):
        run = FauxRun(
            {
                f"connect {WIFI}": [
                    (0, f"failed to connect to {WIFI}"),
                    (0, f"connected to {WIFI}"),
                ]
            }
        )
        pauses = []
        ok, _ = mobile_adb.connect_retry(
            WIFI, adb=ADB, run=run, dormir=pauses.append
        )
        self.assertTrue(ok)
        self.assertEqual(2, len(run.appels))
        self.assertEqual([1.0], pauses)

    def test_wait_ready_gives_up_after_the_delay(self):
        horloge = iter([0.0, 5.0, 11.0])
        run = FauxRun({"devices -l": (0, "List of devices attached\n")})
        self.assertFalse(
            mobile_adb.wait_ready(
                USB,
                delai=10,
                adb=ADB,
                run=run,
                dormir=lambda _s: None,
                horloge=lambda: next(horloge),
            )
        )
        run = FauxRun({"devices -l": (0, DEVICES_USB)})
        self.assertTrue(mobile_adb.wait_ready(USB, adb=ADB, run=run))

    def test_valid_host_port(self):
        self.assertTrue(mobile_adb.valid_host_port("192.0.2.10:39101"))
        self.assertTrue(mobile_adb.valid_host_port("phone.invalid:5555"))
        for faux in ("", "192.0.2.10", "192.0.2.10:0", "x:70000", ":5555"):
            self.assertFalse(mobile_adb.valid_host_port(faux), faux)


class LeMdns(unittest.TestCase):
    SORTIE = (
        "List of discovered mdns services\n"
        "adb-MOBTEST0001-AbCdEf\t_adb-tls-pairing._tcp\t192.0.2.10:39101\n"
        "adb-MOBTEST0001-AbCdEf\t_adb-tls-connect._tcp\t192.0.2.10:39202\n"
        "adb-MOBTEST0002-GhIjKl\t_adb-tls-connect._tcp\t192.0.2.20:39303\n"
        "adb-MOBTEST0001-AbCdEf\t_adb-tls-connect._tcp\t192.0.2.10:39202\n"
    )

    def test_only_connect_services_without_duplicate(self):
        self.assertEqual(
            ["192.0.2.10:39202", "192.0.2.20:39303"],
            mobile_adb.mdns_connect_services(self.SORTIE),
        )

    def test_only_pairing_services(self):
        self.assertEqual(
            ["192.0.2.10:39101"],
            mobile_adb.mdns_pairing_services(self.SORTIE),
        )

    def test_pairing_discovery_is_retried_until_found(self):
        run = FauxRun(
            {
                "mdns services": [
                    (0, "List of discovered mdns services\n"),
                    (0, self.SORTIE),
                ]
            }
        )
        self.assertEqual(
            ["192.0.2.10:39101"],
            mobile_adb.find_pairing_services(
                adb=ADB, run=run, dormir=lambda _s: None
            ),
        )
        self.assertEqual(2, len(run.appels))
        vide = FauxRun({"mdns services": (1, "mdns disabled")})
        self.assertEqual(
            [],
            mobile_adb.find_pairing_services(
                adb=ADB, run=vide, dormir=lambda _s: None
            ),
        )
        self.assertEqual(3, len(vide.appels))

    def test_the_paired_host_is_preferred(self):
        run = FauxRun({"mdns services": (0, self.SORTIE)})
        self.assertEqual(
            "192.0.2.20:39303",
            mobile_adb.find_connect_port("192.0.2.20", adb=ADB, run=run),
        )

    def test_discovery_is_retried(self):
        run = FauxRun(
            {
                "mdns services": [
                    (0, "List of discovered mdns services\n"),
                    (0, self.SORTIE),
                ]
            }
        )
        self.assertEqual(
            "192.0.2.10:39202",
            mobile_adb.find_connect_port(
                IP, adb=ADB, run=run, dormir=lambda _s: None
            ),
        )
        vide = FauxRun({"mdns services": (0, "")})
        self.assertIsNone(
            mobile_adb.find_connect_port(
                IP, adb=ADB, run=vide, dormir=lambda _s: None
            )
        )
        self.assertEqual(3, len(vide.appels))

    def test_another_host_is_never_returned(self):
        autre = (
            "adb-MOBTEST0002-GhIjKl\t_adb-tls-connect._tcp\t192.0.2.20:39303\n"
        )
        run = FauxRun({"mdns services": (0, autre)})
        self.assertIsNone(
            mobile_adb.find_connect_port(
                IP, adb=ADB, run=run, dormir=lambda _s: None
            )
        )
        self.assertEqual(3, len(run.appels))


class LeJournal(unittest.TestCase):
    def test_app_pid(self):
        cle = f"-s {USB} shell pidof {mobile_adb.PAQUET_DEFAUT}"
        for code, sortie, attendu in (
            (0, "4321\n", 4321),
            (0, "4321 4400\n", 4321),
            (1, "", None),
        ):
            run = FauxRun({cle: (code, sortie)})
            self.assertEqual(
                attendu, mobile_adb.app_pid(USB, adb=ADB, run=run)
            )

    def test_app_pid_asks_for_the_given_package(self):
        run = FauxRun(
            {f"-s {USB} shell pidof org.example.renamed": (0, "77\n")}
        )
        self.assertEqual(
            77,
            mobile_adb.app_pid(
                USB, adb=ADB, run=run, paquet="org.example.renamed"
            ),
        )

    def test_logcat_dump_reads_stdout_only(self):
        run = FauxRun(
            {f"-s {USB} logcat -d": (0, "ligne 1\nligne 2\n", "avis\n")}
        )
        self.assertEqual(
            (True, "ligne 1\nligne 2\n"),
            mobile_adb.logcat_dump(USB, adb=ADB, run=run),
        )
        run = FauxRun({f"-s {USB} logcat -d": (1, "")})
        self.assertFalse(mobile_adb.logcat_dump(USB, adb=ADB, run=run)[0])

    def test_device_time_is_in_milliseconds(self):
        cle = f"-s {USB} shell date +%s"
        for reponse, attendu in (
            ((0, "1700000000\n", "avis\n"), 1700000000000),
            ((1, ""), None),
            ((0, "date: bad format\n"), None),
        ):
            with self.subTest(reponse=reponse):
                run = FauxRun({cle: reponse})
                self.assertEqual(
                    attendu, mobile_adb.device_time_ms(USB, adb=ADB, run=run)
                )

    def test_am_start_judges_the_text(self):
        cle = (
            f"-s {USB} shell am start -n org.example.app/.MainActivity"
            " --es spike_join 4"
        )
        for sortie, attendu in (
            ("Starting: Intent { cmp=org.example.app/.MainActivity }\n", True),
            (
                "Starting: Intent { cmp=org.example.app/.MainActivity }\n"
                "Error type 3\nError: Activity class does not exist.\n",
                False,
            ),
            ("", False),
        ):
            with self.subTest(sortie=sortie):
                run = FauxRun({cle: (0, sortie)})
                ok, _ = mobile_adb.am_start(
                    USB,
                    "org.example.app/.MainActivity",
                    [("spike_join", "4")],
                    adb=ADB,
                    run=run,
                )
                self.assertEqual(attendu, ok)

    def test_force_stop_judges_code_and_text(self):
        cle = f"-s {USB} shell am force-stop org.example.app"
        for reponse, attendu in (
            ((0, ""), (True, "")),
            ((1, "", "error: device offline\n"), (False, "error: device offline")),
            ((0, "Error: unknown command\n"), (False, "Error: unknown command")),
        ):
            with self.subTest(reponse=reponse):
                run = FauxRun({cle: reponse})
                self.assertEqual(
                    attendu,
                    mobile_adb.force_stop(USB, "org.example.app", adb=ADB, run=run),
                )

    def test_app_package_reads_the_application_id(self):
        """rename_android.sh réécrit applicationId dans build.gradle : le
        paquet installé se lit là, pas dans une constante."""
        for ligne, attendu in (
            (
                '        applicationId "org.example.renamed"',
                "org.example.renamed",
            ),
            ("    applicationId = 'org.example.kts'", "org.example.kts"),
            ('        applicationIdSuffix ".debug"', mobile_adb.PAQUET_DEFAUT),
        ):
            with tempfile.TemporaryDirectory() as d:
                gradle = Path(d) / mobile_adb.GRADLE_APP
                gradle.parent.mkdir(parents=True)
                gradle.write_text(f"android {{\n{ligne}\n}}\n")
                self.assertEqual(attendu, mobile_adb.app_package(d), ligne)

    def test_app_package_without_build_gradle_is_the_default(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(
                mobile_adb.PAQUET_DEFAUT, mobile_adb.app_package(d)
            )

    def test_logcat_presets(self):
        base = [ADB, "-s", USB, "logcat", "-v", "time"]
        streamdeck = mobile_adb.logcat_argv(ADB, USB, "streamdeck")
        self.assertEqual(base, streamdeck[:6])
        self.assertIn("StreamDeckPlugin:V", streamdeck)
        self.assertEqual("*:S", streamdeck[-1])
        self.assertEqual(
            base + ["--pid=4321"],
            mobile_adb.logcat_argv(ADB, USB, "app", pid=4321),
        )
        self.assertEqual(base, mobile_adb.logcat_argv(ADB, USB, "all"))
        with self.assertRaises(ValueError):
            mobile_adb.logcat_argv(ADB, USB, "app")
        with self.assertRaises(ValueError):
            mobile_adb.logcat_argv(ADB, USB, "kernel")

    def test_log_path_is_private_and_dated(self):
        with tempfile.TemporaryDirectory() as racine:
            chemin = mobile_adb.log_path(racine, datetime(2099, 1, 2, 3, 4, 5))
            self.assertEqual(
                Path(
                    racine, "private", "mobile", "logcat_20990102-030405.log"
                ),
                chemin,
            )
            mode = stat.S_IMODE(os.stat(chemin.parent).st_mode)
            self.assertEqual(0o700, mode)
            with mobile_adb.open_log(chemin) as f:
                f.write("x")
            self.assertEqual(0o600, stat.S_IMODE(os.stat(chemin).st_mode))
            with self.assertRaises(FileExistsError):
                mobile_adb.open_log(chemin)

    def test_stream_passes_each_line(self):
        popen = FauxPopen(["a\n", "b\n"])
        lues = []
        code, interrompu = mobile_adb.stream(["x"], lues.append, popen=popen)
        self.assertEqual((["a\n", "b\n"], 0, False), (lues, code, interrompu))
        self.assertTrue(popen.stdout.ferme)

    def test_ctrl_c_ends_the_stream_without_raising(self):
        popen = FauxPopen(["a\n"], coupe=True)
        lues = []
        _code, interrompu = mobile_adb.stream(["x"], lues.append, popen=popen)
        self.assertTrue(interrompu)
        self.assertTrue(popen.termine)
        self.assertEqual(["a\n"], lues)


class TestReconnect(unittest.TestCase):
    """L'adresse retenue et le pas de reconnexion : chaque cas sert à
    FauxRun les seules commandes qu'il attend, toute autre lève."""

    ANCIENNE = "192.0.2.20:5555"
    NOUVELLE = "192.0.2.21:5555"
    VIDE = "List of devices attached\n"
    USB_SEUL = f"{USB} device usb:1-1 model:TESTPHONE_A\n"
    REFUS = "failed to connect to '{0}': Connection refused"

    def pas(self, memoire, reponses):
        run = FauxRun(reponses)
        statut, memoire, message = mobile_adb.reconnect_step(
            memoire, adb=ADB, run=run, dormir=lambda _s: None
        )
        return statut, memoire, message, run.commandes()

    def test_step_does_nothing_when_the_address_is_listed(self):
        statut, memoire, _m, commandes = self.pas(
            {"address": WIFI},
            {"devices -l": (0, DEVICES_USB_ET_WIFI)},
        )
        self.assertEqual("ok", statut)
        self.assertEqual({"address": WIFI}, memoire)
        self.assertEqual(["devices -l"], commandes)

    def test_step_reconnects_the_remembered_address(self):
        statut, memoire, _m, commandes = self.pas(
            {"address": WIFI},
            {
                "devices -l": [(0, self.VIDE), (0, DEVICES_USB_ET_WIFI)],
                f"connect {WIFI}": (0, f"connected to {WIFI}"),
            },
        )
        self.assertEqual("reconnected", statut)
        self.assertEqual(WIFI, memoire["address"])
        self.assertEqual(
            ["devices -l", f"connect {WIFI}", "devices -l"], commandes
        )

    def test_step_drops_an_offline_address_before_connecting(self):
        # Le transport perdu reste listé offline : adb répond « already
        # connected » sans le rétablir, le câble doit prendre le relais.
        statut, memoire, _m, commandes = self.pas(
            {"address": WIFI, "serial_usb": USB},
            {
                "devices -l": (0, f"{self.USB_SEUL}{WIFI} offline\n"),
                f"disconnect {WIFI}": (0, f"disconnected {WIFI}"),
                f"connect {WIFI}": (0, f"already connected to {WIFI}"),
                f"-s {USB} shell ip -f inet addr show wlan0": (
                    0,
                    "    inet 192.0.2.21/24 scope global wlan0\n",
                ),
                f"-s {USB} tcpip 5555": (
                    0,
                    "restarting in TCP mode port: 5555",
                ),
                f"connect {self.NOUVELLE}": (
                    0,
                    f"connected to {self.NOUVELLE}",
                ),
            },
        )
        self.assertEqual(
            ("phone_ip_changed", self.NOUVELLE),
            (statut, memoire["address"]),
        )
        self.assertLess(
            commandes.index(f"disconnect {WIFI}"),
            commandes.index(f"connect {WIFI}"),
        )
        self.assertIn(f"-s {USB} tcpip 5555", commandes)

    def test_step_over_usb_reissues_tcpip_and_stores_the_new_ip(self):
        statut, memoire, _m, commandes = self.pas(
            {"address": self.ANCIENNE, "serial_usb": USB},
            {
                "devices -l": (0, self.USB_SEUL),
                f"connect {self.ANCIENNE}": (
                    0,
                    self.REFUS.format(self.ANCIENNE),
                ),
                f"-s {USB} shell ip -f inet addr show wlan0": (
                    0,
                    "    inet 192.0.2.21/24 scope global wlan0\n",
                ),
                f"-s {USB} tcpip 5555": (
                    0,
                    "restarting in TCP mode port: 5555",
                ),
                f"connect {self.NOUVELLE}": (
                    0,
                    f"connected to {self.NOUVELLE}",
                ),
            },
        )
        self.assertEqual(
            ("phone_ip_changed", self.NOUVELLE),
            (statut, memoire["address"]),
        )
        self.assertEqual(USB, memoire["serial_usb"])
        self.assertIn(f"-s {USB} tcpip 5555", commandes)
        self.assertNotIn("mdns services", commandes)

    def test_step_over_usb_on_the_same_ip_is_a_reconnection(self):
        statut, memoire, _m, _c = self.pas(
            {"address": WIFI, "serial_usb": USB},
            {
                "devices -l": (0, self.USB_SEUL),
                f"connect {WIFI}": [
                    (0, self.REFUS.format(WIFI)),
                    (0, self.REFUS.format(WIFI)),
                    (0, self.REFUS.format(WIFI)),
                    (0, f"connected to {WIFI}"),
                ],
                f"-s {USB} shell ip -f inet addr show wlan0": (
                    0,
                    f"    inet {IP}/24 scope global wlan0\n",
                ),
                f"-s {USB} tcpip 5555": (
                    0,
                    "restarting in TCP mode port: 5555",
                ),
            },
        )
        self.assertEqual(("reconnected", WIFI), (statut, memoire["address"]))

    def test_step_without_usb_tries_mdns_on_the_same_host(self):
        ancienne = "192.0.2.20:37001"
        statut, memoire, _m, commandes = self.pas(
            # Le série USB retenu n'est pas branché : pas de tcpip.
            {"address": ancienne, "serial_usb": USB},
            {
                "devices -l": (0, self.VIDE),
                f"connect {ancienne}": (0, self.REFUS.format(ancienne)),
                "mdns services": (
                    0,
                    "adb-y\t_adb-tls-connect._tcp\t192.0.2.30:41000\n"
                    "adb-x\t_adb-tls-connect._tcp\t192.0.2.20:41234\n",
                ),
                "connect 192.0.2.20:41234": (
                    0,
                    "connected to 192.0.2.20:41234",
                ),
            },
        )
        self.assertEqual(
            ("mdns", "192.0.2.20:41234"), (statut, memoire["address"])
        )
        self.assertNotIn(f"-s {USB} tcpip 5555", commandes)
        self.assertNotIn("connect 192.0.2.30:41000", commandes)

    def test_step_without_anything_is_lost(self):
        statut, memoire, message, _c = self.pas(
            {"address": self.ANCIENNE},
            {
                "devices -l": (0, self.VIDE),
                f"connect {self.ANCIENNE}": (
                    0,
                    self.REFUS.format(self.ANCIENNE),
                ),
                "mdns services": (0, "List of discovered mdns services\n"),
            },
        )
        self.assertEqual("lost", statut)
        self.assertEqual(self.ANCIENNE, memoire["address"])
        self.assertIn("USB", message)
        self.assertIn("pair", message)

    def test_step_without_memory_is_lost_without_connecting(self):
        statut, _mem, _m, commandes = self.pas(
            {}, {"devices -l": (0, self.VIDE)}
        )
        self.assertEqual("lost", statut)
        self.assertEqual(["devices -l"], commandes)

    def test_step_keeps_the_input_memory_intact(self):
        memoire = {"address": self.ANCIENNE}
        self.pas(
            memoire,
            {
                "devices -l": (0, self.VIDE),
                f"connect {self.ANCIENNE}": (
                    0,
                    self.REFUS.format(self.ANCIENNE),
                ),
                "mdns services": (
                    0,
                    "adb-x\t_adb-tls-connect._tcp\t192.0.2.20:41234\n",
                ),
                "connect 192.0.2.20:41234": (
                    0,
                    "connected to 192.0.2.20:41234",
                ),
            },
        )
        self.assertEqual({"address": self.ANCIENNE}, memoire)

    def test_remember_a_usb_phone(self):
        usb = mobile_adb.Appareil(USB, "device", "usb", model="TESTPHONE_A")
        memoire = mobile_adb.remember({"other": 1}, WIFI, usb)
        self.assertEqual(
            {
                "other": 1,
                "address": WIFI,
                "model": "TESTPHONE_A",
                "serial_usb": USB,
            },
            memoire,
        )
        self.assertEqual(WIFI, mobile_adb.remembered_address(memoire))

    def test_remember_a_paired_phone_keeps_the_serial_of_the_same_model(self):
        avant = {"address": WIFI, "model": "TESTPHONE_A", "serial_usb": USB}
        meme = mobile_adb.Appareil(
            "192.0.2.10:39202", "device", "wifi", model="TESTPHONE_A"
        )
        autre = mobile_adb.Appareil(
            "192.0.2.11:39202", "device", "wifi", model="TESTPHONE_B"
        )
        self.assertEqual(
            USB,
            mobile_adb.remember(avant, meme.serial, meme)["serial_usb"],
        )
        self.assertEqual(
            "", mobile_adb.remember(avant, autre.serial, autre)["serial_usb"]
        )
        self.assertEqual(WIFI, avant["address"])

    def test_remembered_address_ignores_a_malformed_value(self):
        for memoire in ({}, {"address": ""}, {"address": 5}, {"address": "x"}):
            with self.subTest(memoire=memoire):
                self.assertIsNone(mobile_adb.remembered_address(memoire))

    def test_memory_file_is_0600(self):
        with tempfile.TemporaryDirectory() as racine:
            self.assertEqual({}, mobile_adb.load_memory(racine))
            mobile_adb.save_memory(racine, {"address": WIFI})
            chemin = Path(racine, "private", "mobile", "adb.json")
            self.assertEqual(0o600, stat.S_IMODE(os.stat(chemin).st_mode))
            self.assertEqual(
                0o700, stat.S_IMODE(os.stat(chemin.parent).st_mode)
            )
            self.assertEqual({"address": WIFI}, mobile_adb.load_memory(racine))

    def test_a_corrupt_memory_file_loads_as_empty(self):
        with tempfile.TemporaryDirectory() as racine:
            chemin = Path(racine, "private", "mobile", "adb.json")
            chemin.parent.mkdir(parents=True)
            for contenu in ('{"address": "192.0', "[1, 2]", "\xff"):
                with self.subTest(contenu=contenu):
                    chemin.write_text(contenu, encoding="latin-1")
                    self.assertEqual({}, mobile_adb.load_memory(racine))


class MenuMobile(unittest.TestCase):
    """Les actions jouées sur un TODO sans __init__, adb et le clavier
    doublés."""

    def setUp(self):
        self.todo = TODO.__new__(TODO)
        self.racine = tempfile.TemporaryDirectory()
        self.addCleanup(self.racine.cleanup)
        pile = contextlib.ExitStack()
        self.addCleanup(pile.close)
        pile.enter_context(
            mock.patch.object(mobile_menu, "RACINE", self.racine.name)
        )
        pile.enter_context(mock.patch.object(mobile_adb.time, "sleep"))

    def jouer(self, action, reponses, run=None, popen=None, adb=ADB):
        """(sortie, run) de l'action, `reponses` servant input()."""
        run = run or FauxRun({})
        with contextlib.ExitStack() as pile:
            pile.enter_context(
                mock.patch.object(mobile_adb, "adb_path", return_value=adb)
            )
            pile.enter_context(
                mock.patch.object(mobile_adb.subprocess, "run", run)
            )
            # Les relectures mDNS n'attendent pas : time.sleep est muet.
            pile.enter_context(mock.patch.object(mobile_adb.time, "sleep"))
            if popen:
                pile.enter_context(
                    mock.patch.object(mobile_adb.subprocess, "Popen", popen)
                )
            pile.enter_context(
                mock.patch("builtins.input", side_effect=list(reponses))
            )
            sortie = io.StringIO()
            pile.enter_context(contextlib.redirect_stdout(sortie))
            getattr(self.todo, action)()
        return sortie.getvalue(), run

    def test_each_entry_says_how_to_install_adb(self):
        for action in (
            "_mobile_devices",
            "_mobile_wifi_auto",
            "_mobile_pair",
            "_mobile_disconnect",
            "_mobile_logs",
        ):
            with self.subTest(action=action):
                sortie, run = self.jouer(action, (), adb=None)
                self.assertIn("android-tools-adb", sortie)
                self.assertEqual([], run.appels)

    def test_the_table_and_the_advice(self):
        run = FauxRun(
            {
                "devices -l": (
                    0,
                    DEVICES_USB_ET_WIFI + f"{USB2} unauthorized usb:1-2\n",
                )
            }
        )
        sortie, _ = self.jouer("_mobile_devices", (), run=run)
        self.assertRegex(sortie, rf"{USB}\s+USB\s+device\s+TESTPHONE A")
        self.assertRegex(sortie, rf"{re.escape(WIFI)}\s+Wi-Fi\s+device")
        self.assertIn(f"{USB2} (unauthorized)", sortie)
        self.assertIn("empreinte", sortie)

    def test_no_device_names_the_usual_causes(self):
        run = FauxRun({"devices -l": (0, "List of devices attached\n")})
        sortie, _ = self.jouer("_mobile_devices", (), run=run)
        self.assertIn("débogage USB", sortie)

    def test_wifi_auto_with_one_usb_phone(self):
        run = FauxRun(
            {
                "devices -l": [
                    (0, DEVICES_USB),
                    (0, DEVICES_USB),
                    (0, DEVICES_USB_ET_WIFI),
                ],
                f"-s {USB} shell ip -f inet addr show wlan0": (
                    0,
                    f"    inet {IP}/24 scope global wlan0\n",
                ),
                f"-s {USB} tcpip 5555": (
                    0,
                    "restarting in TCP mode port: 5555",
                ),
                f"connect {WIFI}": (0, f"connected to {WIFI}"),
            }
        )
        sortie, run = self.jouer("_mobile_wifi_auto", (), run=run)
        self.assertEqual(
            [
                "devices -l",
                f"-s {USB} shell ip -f inet addr show wlan0",
                f"-s {USB} tcpip 5555",
                "devices -l",
                f"connect {WIFI}",
                "devices -l",
            ],
            run.commandes(),
        )
        self.assertIn(f"✓ {WIFI} est connecté par Wi-Fi", sortie)
        self.assertIn("redémarrage", sortie)
        self.assertEqual(
            {"address": WIFI, "model": "TESTPHONE_A", "serial_usb": USB},
            mobile_adb.load_memory(self.racine.name),
        )

    def test_wifi_auto_without_wifi_address_stops(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES_USB),
                f"-s {USB} shell ip -f inet addr show wlan0": (0, ""),
                f"-s {USB} shell ip route": (0, ""),
            }
        )
        sortie, run = self.jouer("_mobile_wifi_auto", (), run=run)
        self.assertIn("pas d'adresse Wi-Fi", sortie)
        self.assertNotIn(f"-s {USB} tcpip 5555", run.commandes())

    def test_wifi_auto_on_mobile_data_only_stops_before_tcpip(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES_USB),
                f"-s {USB} shell ip -f inet addr show wlan0": (0, ""),
                f"-s {USB} shell ip route": (
                    0,
                    "198.51.100.0/30 dev rmnet_data1 proto kernel scope link"
                    " src 198.51.100.2\n",
                ),
            }
        )
        sortie, run = self.jouer("_mobile_wifi_auto", (), run=run)
        self.assertIn("pas d'adresse Wi-Fi", sortie)
        self.assertNotIn("198.51.100.2", sortie)
        self.assertNotIn(f"-s {USB} tcpip 5555", run.commandes())

    def test_wifi_auto_stops_when_tcpip_fails(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES_USB),
                f"-s {USB} shell ip -f inet addr show wlan0": (
                    0,
                    f"    inet {IP}/24 scope global wlan0\n",
                ),
                f"-s {USB} tcpip 5555": (1, "error: closed"),
            }
        )
        sortie, run = self.jouer("_mobile_wifi_auto", (), run=run)
        self.assertIn("adb tcpip a échoué : error: closed", sortie)
        self.assertEqual(f"-s {USB} tcpip 5555", run.commandes()[-1])

    def test_wifi_auto_connect_fails_after_the_retries(self):
        refus = f"failed to connect to '{WIFI}': Connection refused"
        run = FauxRun(
            {
                "devices -l": (0, DEVICES_USB),
                f"-s {USB} shell ip -f inet addr show wlan0": (
                    0,
                    f"    inet {IP}/24 scope global wlan0\n",
                ),
                f"-s {USB} tcpip 5555": (
                    0,
                    "restarting in TCP mode port: 5555",
                ),
                f"connect {WIFI}": (0, refus),
            }
        )
        sortie, run = self.jouer("_mobile_wifi_auto", (), run=run)
        self.assertEqual(5, run.commandes().count(f"connect {WIFI}"))
        self.assertEqual(f"connect {WIFI}", run.commandes()[-1])
        self.assertIn(f"adb connect a échoué : {refus}", sortie)
        self.assertIn("réseau invité", sortie)
        self.assertNotIn("redémarrage", sortie)
        self.assertEqual({}, mobile_adb.load_memory(self.racine.name))

    def test_wifi_auto_without_usb_offers_pairing(self):
        run = FauxRun({"devices -l": (0, "List of devices attached\n")})
        with mock.patch.object(TODO, "_mobile_pair") as appairer:
            sortie, _ = self.jouer("_mobile_wifi_auto", ("n",), run=run)
            appairer.assert_not_called()
            self.jouer("_mobile_wifi_auto", ("o",), run=run)
            appairer.assert_called_once_with()
        self.assertIn("Aucun téléphone prêt en USB", sortie)

    def test_wifi_auto_chooses_among_several_phones(self):
        deux = DEVICES_USB + f"{USB2} device usb:1-2 model:TESTPHONE_B\n"
        run = FauxRun(
            {
                "devices -l": (0, deux),
                f"-s {USB2} shell ip -f inet addr show wlan0": (0, ""),
                f"-s {USB2} shell ip route": (0, ""),
            }
        )
        sortie, run = self.jouer("_mobile_wifi_auto", ("2",), run=run)
        self.assertIn("[2] MOBTEST0002 [USB] TESTPHONE B", sortie)
        self.assertIn(f"-s {USB2} shell ip route", run.commandes())

    def appairage_annonce(self):
        """Un FauxRun d'appairage où mDNS annonce les deux ports."""
        return FauxRun(
            {
                "pair 192.0.2.10:39101 123456": (
                    0,
                    "Successfully paired to 192.0.2.10:39101",
                ),
                "mdns services": [
                    (
                        0,
                        "adb-x\t_adb-tls-pairing._tcp\t192.0.2.10:39101\n",
                    ),
                    (
                        0,
                        "adb-x\t_adb-tls-connect._tcp\t192.0.2.10:39202\n",
                    ),
                ],
                "connect 192.0.2.10:39202": (
                    0,
                    "connected to 192.0.2.10:39202",
                ),
                "devices -l": (0, "192.0.2.10:39202 device model:X\n"),
            }
        )

    def test_pairing_connects_to_the_announced_port(self):
        sortie, run = self.jouer(
            "_mobile_pair", ("", "123456"), run=self.appairage_annonce()
        )
        self.assertIn("Adresse d'appairage trouvée : 192.0.2.10:39101", sortie)
        self.assertIn("pair 192.0.2.10:39101 123456", run.commandes())
        self.assertIn("connect 192.0.2.10:39202", run.commandes())
        self.assertIn("✓ 192.0.2.10:39202", sortie)
        self.assertEqual(
            {"address": "192.0.2.10:39202", "model": "X", "serial_usb": ""},
            mobile_adb.load_memory(self.racine.name),
        )

    def test_a_memory_that_cannot_be_written_is_said(self):
        with mock.patch.object(
            mobile_adb, "save_memory", side_effect=PermissionError("denied")
        ):
            sortie, _ = self.jouer(
                "_mobile_pair", ("", "123456"), run=self.appairage_annonce()
            )
        self.assertIn("✓ 192.0.2.10:39202", sortie)
        self.assertIn("n'a pas pu être retenue : denied", sortie)

    def test_pairing_failure_stops_before_discovery(self):
        run = FauxRun(
            {
                "pair 192.0.2.10:39101 000000": (
                    1,
                    "Failed: Unable to start pairing client.",
                ),
                "mdns services": (
                    0,
                    "adb-x\t_adb-tls-pairing._tcp\t192.0.2.10:39101\n",
                ),
            }
        )
        sortie, run = self.jouer("_mobile_pair", ("", "000000"), run=run)
        self.assertEqual(
            ["mdns services", "pair 192.0.2.10:39101 000000"],
            run.commandes(),
        )
        self.assertIn("Failed: Unable to start pairing client.", sortie)

    def test_pairing_without_discovery_asks_the_connection_port(self):
        reponses = {
            "pair 192.0.2.10:39101 123456": (
                0,
                "Successfully paired to 192.0.2.10:39101",
            ),
            # Un autre téléphone du réseau annonce son service : il n'est
            # pas pris pour celui qu'on vient d'appairer.
            "mdns services": (
                0,
                "adb-y\t_adb-tls-connect._tcp\t192.0.2.20:39303\n",
            ),
            "connect 192.0.2.10:39202": (0, "connected to 192.0.2.10:39202"),
            "devices -l": (0, "192.0.2.10:39202 device model:X\n"),
        }
        sortie, run = self.jouer(
            "_mobile_pair",
            ("", "192.0.2.10:39101", "123456", "192.0.2.10:39202"),
            run=FauxRun(reponses),
        )
        self.assertIn("ERPLibre Home > Options > 📱 Infos appareil", sortie)
        self.assertNotIn("connect 192.0.2.20:39303", run.commandes())
        self.assertEqual("devices -l", run.commandes()[-1])
        self.assertIn("connect 192.0.2.10:39202", run.commandes())
        self.assertIn("✓ 192.0.2.10:39202", sortie)

        sortie, run = self.jouer(
            "_mobile_pair",
            ("", "192.0.2.10:39101", "123456", "192.0.2.10"),
            run=FauxRun(reponses),
        )
        self.assertIn("Adresse attendue de la forme IP:port", sortie)
        self.assertEqual("mdns services", run.commandes()[-1])

        sortie, run = self.jouer(
            "_mobile_pair",
            ("", "192.0.2.10:39101", "123456", ""),
            run=FauxRun(reponses),
        )
        self.assertEqual("mdns services", run.commandes()[-1])

    def test_pairing_refuses_a_malformed_address(self):
        run = FauxRun({"mdns services": (0, "")})
        sortie, run = self.jouer("_mobile_pair", ("", "192.0.2.10"), run=run)
        self.assertIn("IP:port", sortie)
        self.assertEqual(["mdns services"] * 3, run.commandes())

    def test_pairing_zero_cancels_before_any_adb_call(self):
        sortie, run = self.jouer("_mobile_pair", ("0",))
        self.assertEqual([], run.appels)

    def test_pairing_chooses_among_several_announced_phones(self):
        run = FauxRun(
            {
                "mdns services": (
                    0,
                    "adb-x\t_adb-tls-pairing._tcp\t192.0.2.10:39101\n"
                    "adb-y\t_adb-tls-pairing._tcp\t192.0.2.20:39102\n",
                ),
                "pair 192.0.2.20:39102 123456": (1, "Failed: wrong code"),
            }
        )
        sortie, run = self.jouer("_mobile_pair", ("", "2", "123456"), run=run)
        self.assertIn("[2] 192.0.2.20:39102", sortie)
        self.assertEqual("pair 192.0.2.20:39102 123456", run.commandes()[-1])

        run = FauxRun(
            {
                "mdns services": (
                    0,
                    "adb-x\t_adb-tls-pairing._tcp\t192.0.2.10:39101\n"
                    "adb-y\t_adb-tls-pairing._tcp\t192.0.2.20:39102\n",
                )
            }
        )
        sortie, run = self.jouer("_mobile_pair", ("", "3"), run=run)
        self.assertEqual(["mdns services"], run.commandes())

    def test_disconnect_only_when_wifi_devices_exist(self):
        run = FauxRun({"devices -l": (0, DEVICES_USB)})
        sortie, run = self.jouer("_mobile_disconnect", (), run=run)
        self.assertIn("Aucun appareil n'est connecté par Wi-Fi", sortie)
        self.assertEqual(["devices -l"], run.commandes())
        run = FauxRun(
            {
                "devices -l": (0, DEVICES_USB_ET_WIFI),
                "disconnect": (0, "disconnected everything"),
            }
        )
        sortie, run = self.jouer("_mobile_disconnect", (), run=run)
        self.assertIn("✓ disconnected everything", sortie)

    def test_logs_over_wifi_app_absent_falls_back_and_saves(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES_USB_ET_WIFI),
                f"-s {WIFI} shell pidof {mobile_adb.PAQUET_DEFAUT}": (1, ""),
                f"-s {WIFI} logcat -c": (0, ""),
            }
        )
        popen = FauxPopen(["L1\n", "L2\n"], coupe=True)
        # Appareil 2 (Wi-Fi), filtre app, Entrée = Stream Deck à la place,
        # vider le tampon, enregistrer.
        sortie, run = self.jouer(
            "_mobile_logs", ("2", "2", "", "o", "o"), run=run, popen=popen
        )
        self.assertIn(f"[1] {USB} [USB] TESTPHONE A", sortie)
        self.assertIn(f"[2] {WIFI} [Wi-Fi] TESTPHONE A", sortie)
        self.assertIn("ne tourne pas", sortie)
        self.assertIn(f"-s {WIFI} logcat -c", run.commandes())
        self.assertEqual([ADB, "-s", WIFI, "logcat"], popen.argv[:4])
        self.assertIn("StreamDeckPlugin:V", popen.argv)
        (copie,) = Path(self.racine.name, "private", "mobile").iterdir()
        self.assertEqual("L1\nL2\n", copie.read_text())
        self.assertIn(f"Journal enregistré : {copie}", sortie)
        self.assertTrue(popen.termine)

    def test_logs_app_filter_follows_a_renamed_package(self):
        gradle = Path(self.racine.name) / mobile_adb.GRADLE_APP
        gradle.parent.mkdir(parents=True)
        gradle.write_text(
            'android {\n    applicationId "org.example.renamed"\n}\n'
        )
        run = FauxRun(
            {
                "devices -l": (0, DEVICES_USB),
                f"-s {USB} shell pidof org.example.renamed": (0, "4321\n"),
            }
        )
        popen = FauxPopen(["L1\n"])
        self.jouer("_mobile_logs", ("2", "", ""), run=run, popen=popen)
        self.assertIn(
            f"-s {USB} shell pidof org.example.renamed", run.commandes()
        )
        self.assertEqual("--pid=4321", popen.argv[-1])

    def test_logs_app_filter_uses_the_pid_without_copy(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES_USB),
                f"-s {USB} shell pidof {mobile_adb.PAQUET_DEFAUT}": (
                    0,
                    "4321\n",
                ),
            }
        )
        popen = FauxPopen(["L1\n"])
        sortie, _ = self.jouer(
            "_mobile_logs", ("2", "", ""), run=run, popen=popen
        )
        self.assertEqual("--pid=4321", popen.argv[-1])
        self.assertFalse(Path(self.racine.name, "private").exists())
        self.assertNotIn("Journal enregistré", sortie)

    def test_logs_without_ready_device(self):
        run = FauxRun({"devices -l": (0, f"{USB} offline\n")})
        sortie, _ = self.jouer("_mobile_logs", (), run=run)
        self.assertIn("Aucun appareil prêt", sortie)
        self.assertIn("kill-server", sortie)

    def test_the_menu_dispatches_and_returns_false(self):
        with (
            mock.patch.object(
                mobile_menu.click, "prompt", side_effect=["1", "99", "0"]
            ),
            mock.patch.object(TODO, "_menu_header", return_value=""),
            mock.patch.object(TODO, "_mobile_devices") as appareils,
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            self.assertIs(False, self.todo.prompt_execute_mobile())
        appareils.assert_called_once_with()
        self.assertIn("Commande non trouvée", sortie.getvalue())

    def test_entry_37_pushes_media(self):
        with (
            mock.patch.object(mobile_menu.click, "prompt", side_effect=["37", "0"]),
            mock.patch.object(TODO, "_menu_header", return_value=""),
            mock.patch.object(TODO, "_mobile_media_push") as envoi,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertIs(False, self.todo.prompt_execute_mobile())
        envoi.assert_called_once_with()


class LesTraductions(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, todo_i18n, "_current_lang", "fr")

    def test_every_label_has_fr_and_en(self):
        source = Path(mobile_menu.__file__).read_text(encoding="utf-8")
        cles = set(re.findall(r'(?<![\w.])t\(\s*"([^"]+)"\s*\)', source))
        cles |= set(re.findall(r"(?<![\w.])t\(\s*'([^']+)'\s*\)", source))
        cles |= set(mobile_menu.CONSEILS_ETAT.values())
        cles |= set(mobile_menu.AIDES_CLAVARDAGE.values())
        cles |= set(mobile_menu.REFUS.values())
        cles |= set(mobile_menu.ETATS_EMULATEUR.values())
        cles |= set(mobile_menu.NAVIGATIONS.values())
        cles |= set(mobile_menu.ETATS_BATTERIE.values())
        cles.add("Mobile - Android devices over adb")
        self.assertGreater(len(cles), 30)
        for cle in sorted(cles):
            with self.subTest(cle=cle):
                entree = todo_i18n.TRANSLATIONS.get(cle)
                self.assertIsNotNone(entree, cle)
                self.assertTrue(entree["fr"] and entree["en"])

    def test_execute_entry_23_leads_to_mobile(self):
        for langue, libelle in (
            ("fr", "[23] 📱 Mobile - Appareils Android par adb"),
            ("en", "[23] 📱 Mobile - Android devices over adb"),
        ):
            with self.subTest(langue=langue):
                todo_i18n._current_lang = langue
                todo = TODO.__new__(TODO)
                with (
                    mock.patch.object(
                        mobile_menu.click, "prompt", side_effect=["23", "0"]
                    ) as invite,
                    mock.patch.object(TODO, "_menu_header", return_value=""),
                    mock.patch.object(
                        TODO, "prompt_execute_mobile", return_value=False
                    ) as mobile,
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    todo.prompt_execute()
                mobile.assert_called_once_with()
                menu = invite.call_args_list[0][0][0]
                self.assertIn(libelle, menu)
                self.assertIn("[24] 🏠 ERPLibre Home", menu)


if __name__ == "__main__":
    unittest.main()
