#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le banc d'essai mobile local, ce qu'il ajoute pour les appels.

Chaque test travaille dans un dossier temporaire tenu pour la racine du
dépôt ; aucun Odoo, adb ni réseau ne part, et le seul socket ouvert écoute
la boucle locale. Les adresses viennent de la plage réservée à la
documentation (192.0.2.0/24).

Ce que ces tests gardent :

- (STUN) une requête Binding se reconnaît à son type, son cookie et sa
  longueur, et tout le reste se rejette sans lever ; la réponse porte
  l'adresse source en XOR-MAPPED-ADDRESS ; une source IPv6 est refusée ;
  le répondeur répond à la sonde ;
- (rangée ICE) le gabarit crée la rangée STUN depuis l'environnement, et
  set_stun remplace les rangées STUN par une seule, l'URI passée à psql
  comme variable ;
- (processus) le répondeur écoute l'adresse LAN seule, au port du banc ;
- (pair web) Chromium part sans Selenium Manager ni noms mDNS, sur une
  tonalité mono 16 bits à 48 kHz ; chaque valeur d'une commande entre dans
  l'expression de la page encodée en JSON, et une valeur hors de sa forme
  est refusée avant la page ; le serveur de contrôle exige le jeton exact,
  route vers le pair, et répond 401, 404 ou 400 sans toucher aux pairs ;
  les mots de passe et le jeton passent au pair par l'environnement seul ;
- (essai de fumée) le SDP raccourci garde les lignes de média et de sens ;
- (porte de la phase 0) les lignes `[spike]` de logcat se lisent, les
  fenêtres de 10 s et les écarts de ping se calculent, et chaque mesure
  juge ses conditions aux seuils du plan ; seules m1, m3 et m7 sont des
  portes : hors d'elles, une cible manquée se marque ABOVE et rend 0, et
  une condition qui n'a pu se mesurer reste une information ; seule une
  condition Bloquante y fait exception, le passage OFF de m4, dont la
  calée se marque FAIL et rend 1 quand celle du passage ON reste ABOVE
  et rend 0 ; m1 et m2 ne comptent que le passage mesuré ; m1 juge le
  son reçu par fenêtre, au RMS tiré de l'énergie cumulée, si bien que la
  parole et ses pauses passent, et une fenêtre absente ou dont le
  compteur repart (connexion nouvelle, même d'énergie plus haute) compte
  comme muette ; les remises à zéro s'accordent à leur nombre ; la part
  des crêtes et le micro du téléphone (`srcE`) restent des
  informations ; le tableau montre médiane, maximum, RMS et micro, et
  l'état de la piste, ses colonnes alignées dans les deux langues ; les
  relevés bruts s'écrivent en JSON à côté du rapport ; l'horloge de m1
  attend l'écran éteint et le processus de l'app ni TOP ni TOP_SLEEPING
  ni marqué A, lus par dumpsys dans des sorties d'Android 11, puis les
  relit toutes les 10 s et avant chaque question jusqu'à la fin du
  passage, jamais après, et refuse au premier écart, après le tableau,
  l'échantillonneur arrêté ; le passage d'étalonnage (--foreground)
  exige l'inverse et ne se dit jamais GATE ; la consigne de m1 nomme la
  voix à jouer et les gestes au téléphone, et un échec du seul son reçu
  parmi les conditions de m1 renvoie à la source, quelles que soient
  celles de m2 ; une permission du micro accordée une seule fois
  s'annonce ; m3 juge des parts de relevés et la route que Telecom a
  prise, lue par `dumpsys telecom` ou la ligne d'état audio de l'app
  dans logcat, puis le type exact du périphérique de communication
  courant ; il saute une route que le téléphone n'offre pas, décrit
  chacune et donne sa consigne, et ne renvoie à BLUETOOTH_CONNECT qu'à
  partir d'Android 12 ; le drapeau speakerphone de l'app, levé au
  haut-parleur seul, se juge sur la parole et le silence, et n'est
  qu'une information sans ligne de l'app ; le détail de la parole donne
  le RMS du micro du téléphone par intervalle recouvert, et l'étape
  Bluetooth la part des relevés > 0,02 et l'état SCO ; les relevés bruts
  gardent les étapes horodatées ; m4 cherche la pause du passage ON,
  `webview_pause` ou la bascule `pause_webview`, de l'affichage de la
  consigne à la fin du passage ; m5 arrête l'app par `am force-stop`
  avant chaque essai et refuse quand la commande échoue ou que `pidof`
  la trouve encore, ne fait appeler le pair qu'après le premier arrêt et
  l'y remet s'il en sort, attend que l'ancienne connexion tombe, sinon
  refuse, puis chronomètre la nouvelle par son `id` ; m5 --app call
  (m5 only) reads the `[call]` lines and leaves the `[spike]` ones,
  closes the activity by Back with the process alive, refusing an
  activity that stays open or a process gone, waits for the native call
  watch and its open socket, read since the run's first Back, refusing
  before the peer rings without either, has the peer ring, taps
  only an Answer that sits beside a Decline after two reads agree, never
  by `am start` nor a `call_answer` extra, refuses without a ring, and
  notes a page that writes no line ; m6 cherche la
  ligne `pip_mode` active et `pip_action`, n'annonce l'attente de
  `pip_action` qu'en son absence, et compte `videoFramesDecoded` sur les
  lignes `stats` reçues de l'entrée en PiP à `pip_action`, « not
  measured » sans deux telles lignes ; l'appel du pair (m6, m7) attend
  la ligne `invite` de l'app, lue depuis l'instant d'avant l'appel, avant
  de faire répondre, et sans elle, ou sur un autre canal, raccroche le
  pair et refuse ; logcat se lit sans être vidé ;
  chaque invite jette d'abord l'entrée frappée pendant l'attente, et
  seulement sur un terminal ; une réponse ni oui ni non affiche un
  rappel et repose la question ; une longue attente avant une question
  s'annonce ;
- (langue de la porte) chaque clé t() du script a sa traduction
  française ; en français, une question s'affiche avec [o/n], « oui » y
  répond, une condition et un refus de m1 se lisent traduits, les
  remises à zéro s'y accordent aussi, les colonnes du tableau tiennent,
  et STALL comme ABOVE restent tels quels. Les autres tests de la porte
  fixent l'anglais.
"""

import contextlib
import importlib.util
import io
import json
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path
from unittest import mock

try:
    import termios
except ImportError:  # pas de terminal POSIX
    termios = None

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.todo import mobile_bench as mb  # noqa: E402
from script.todo import mobile_bench_callpeer as peer  # noqa: E402
from script.todo import mobile_bench_server as srv  # noqa: E402
from script.todo import mobile_bench_stun as stun  # noqa: E402
from script.todo import todo_i18n  # noqa: E402
from test.test_todo_mobile_bench import Base, FakePopen, FakeRun  # noqa: E402

TXID = bytes(range(12))
REQ = bytes.fromhex("0001 0000 2112a442".replace(" ", "")) + TXID
LAN = "192.0.2.10"


class TestStunCodec(unittest.TestCase):
    def test_binding_request_gives_its_transaction_id(self):
        self.assertEqual(TXID, stun.parse_binding_request(REQ))

    def test_request_with_attributes_is_accepted(self):
        # longueur 8 : un attribut de 4 octets, du genre de SOFTWARE
        data = (
            bytes.fromhex("00010008 2112a442")
            + TXID
            + bytes.fromhex("80220004 74657374")
        )
        self.assertEqual(TXID, stun.parse_binding_request(data))

    def test_not_a_binding_request_is_none(self):
        for bad in (
            b"",
            REQ[:19],
            b"\x01" + REQ[1:],  # type d'une réponse
            REQ[:4] + b"\x00\x00\x00\x00" + REQ[8:],  # mauvais cookie
            bytes.fromhex("00010004 2112a442") + TXID,  # longueur au-delà des données
            b"\xc0" + REQ[1:],  # deux bits de tête posés
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(stun.parse_binding_request(bad))

    def test_success_carries_the_xor_mapped_address(self):
        self.assertEqual(
            bytes.fromhex("0101000c 2112a442")
            + TXID
            + bytes.fromhex("00200008 0001 e242 e112a648"),
            stun.binding_success(TXID, "192.0.2.10", 50000),
        )

    def test_ipv6_source_is_refused(self):
        with self.assertRaises(ValueError):
            stun.binding_success(TXID, "2001:db8::1", 50000)

    def test_serve_answers_the_probe_on_loopback(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as libre:
            libre.bind(("127.0.0.1", 0))
            port = libre.getsockname()[1]
        arret = threading.Event()
        fil = threading.Thread(target=stun.serve, args=("127.0.0.1", port, arret))
        fil.start()
        self.addCleanup(fil.join, 5)
        self.addCleanup(arret.set)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as bruit:
            bruit.sendto(b"not stun", ("127.0.0.1", port))
        self.assertTrue(
            any(stun.probe("127.0.0.1", port, timeout=0.5) for _ in range(10))
        )
        arret.set()
        fil.join(5)
        self.assertFalse(fil.is_alive())

    def test_probe_of_a_silent_port_is_false(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as muet:
            muet.bind(("127.0.0.1", 0))
            port = muet.getsockname()[1]
            self.assertFalse(stun.probe("127.0.0.1", port, timeout=0.2))


class TestStunBench(Base):
    def test_stun_uri_is_the_lan_address_and_port(self):
        self.assertEqual(3478, mb.PORTS["stun"])
        self.assertEqual("192.0.2.10:3478", mb.stun_uri(LAN, mb.PORTS))
        self.assertEqual(
            "192.0.2.10:13478", mb.stun_uri(LAN, {**mb.PORTS, "stun": 13478})
        )

    def test_post_install_adds_the_stun_row(self):
        self.assertIn('env["mail.ice.server"]', srv.POST_INSTALL)
        self.assertIn('"server_type": "stun"', srv.POST_INSTALL)
        self.assertIn('os.environ["BENCH_STUN_URI"]', srv.POST_INSTALL)
        compile(srv.POST_INSTALL, "post", "exec")

    def test_set_stun_passes_the_uri_as_a_variable(self):
        uri = "192.0.2.10:3478'; DROP"
        run = FakeRun()
        srv.set_stun(uri, run=run)
        ((argv, kw),) = run.calls
        sql = kw["input"]
        self.assertEqual(argv[argv.index(f"uri={uri}") - 1], "-v")
        self.assertEqual(argv[argv.index("-d") + 1], "mobile_bench")
        self.assertNotIn(uri, sql)
        self.assertIn(":'uri'", sql)
        self.assertIn("DELETE FROM mail_ice_server WHERE server_type = 'stun'", sql)
        self.assertEqual(1, sql.count("INSERT INTO mail_ice_server"))
        self.assertLess(sql.index("DELETE"), sql.index("INSERT"))
        self.assertIn(srv._SIGNAL_CACHE_DEFAULT, sql)

    def test_start_stun_binds_the_lan_address(self):
        popen = FakePopen(pid=900)
        pid = srv.start_stun(
            self.p,
            LAN,
            mb.PORTS,
            popen,
            python="python3",
            proc=self.racine / "proc",
            health=lambda: True,
            is_free=lambda port: True,
            sleep=lambda s: None,
            kill=mock.Mock(),
        )
        self.assertEqual(900, pid)
        ((argv, kw),) = popen.calls
        self.assertEqual(
            [
                "python3",
                "-m",
                "script.todo.mobile_bench_stun",
                "--host",
                mb.lan_listen_ip(LAN),
                "--port",
                "3478",
            ],
            argv,
        )
        self.assertEqual(str(self.racine), kw["cwd"])
        self.assertIn(srv.stun_marker(self.p), argv)
        self.assertEqual("900", (self.p.run / "stun.pid").read_text().strip())

    def test_start_stun_without_lan_address_spawns_nothing(self):
        popen = FakePopen()
        for ip in (None, "0.0.0.0", "127.0.0.1"):
            with self.subTest(ip=ip), self.assertRaises(mb.BenchError) as e:
                srv.start_stun(self.p, ip, mb.PORTS, popen, health=lambda: True)
            self.assertIn("no LAN address", str(e.exception))
        self.assertEqual([], popen.calls)

    def test_start_stun_names_the_owner_of_a_busy_udp_port(self):
        sortie = (
            'UNCONN 0 0 192.0.2.10:3478 0.0.0.0:* users:(("turnserver",pid=31,fd=6))'
        )
        run = mock.Mock(
            return_value=subprocess.CompletedProcess([], 0, stdout=sortie, stderr="")
        )
        popen = FakePopen()
        with self.assertRaises(mb.BenchError) as e:
            srv.start_stun(
                self.p,
                LAN,
                mb.PORTS,
                popen,
                run,
                proc=self.racine / "proc",
                health=lambda: False,
                is_free=lambda port: port != 3478,
                sleep=lambda s: None,
            )
        self.assertIn("3478", str(e.exception))
        self.assertIn("turnserver (pid 31)", str(e.exception))
        self.assertIn("3479", str(e.exception))
        self.assertIn("-lunp", run.call_args.args[0])
        self.assertEqual([], popen.calls)


def _fumee():
    """Le module de l'essai de fumée, chargé par son chemin : `long_test/`
    n'est pas un paquet."""
    chemin = RACINE / "long_test" / "mobile_bench_calls_smoke.py"
    spec = importlib.util.spec_from_file_location("mobile_bench_calls_smoke", chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestCallPeerPure(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.dossier = Path(dossier.name)

    def test_argv_never_lets_selenium_manager_or_mdns_in(self):
        profil = self.dossier / "profile-a"
        wav = self.dossier / "tone.wav"
        self.assertEqual(
            [
                "/usr/bin/chromium",
                "--headless=new",
                "--remote-debugging-port=0",
                f"--user-data-dir={profil}",
                "--use-fake-ui-for-media-stream",
                "--use-fake-device-for-media-stream",
                f"--use-file-for-fake-audio-capture={wav}",
                "--disable-features=WebRtcHideLocalIpsWithMdns",
                "--no-first-run",
                "--no-default-browser-check",
                "about:blank",
            ],
            peer.chromium_argv("/usr/bin/chromium", profil, wav),
        )

    def test_tone_wav_is_mono_16_bit_48k(self):
        chemin = self.dossier / "tone.wav"
        peer.write_tone_wav(chemin)
        with wave.open(str(chemin), "rb") as w:
            self.assertEqual(1, w.getnchannels())
            self.assertEqual(2, w.getsampwidth())
            self.assertEqual(48000, w.getframerate())
            self.assertEqual(240000, w.getnframes())
            brut = w.readframes(w.getnframes())
        echantillons = memoryview(brut).cast("h")
        crete = max(abs(s) for s in echantillons)
        self.assertLessEqual(crete, 0.3 * 32767 + 1)
        self.assertGreater(crete, 0.29 * 32767)

    def test_devtools_port_reads_the_first_line(self):
        (self.dossier / "DevToolsActivePort").write_text(
            "38123\n/devtools/browser/0000\n", encoding="utf-8"
        )
        self.assertEqual(38123, peer.devtools_port(self.dossier))

    def test_devtools_port_absent_is_none(self):
        self.assertIsNone(peer.devtools_port(self.dossier))
        (self.dossier / "DevToolsActivePort").write_text("", encoding="utf-8")
        self.assertIsNone(peer.devtools_port(self.dossier))
        (self.dossier / "DevToolsActivePort").write_text("x\n", encoding="utf-8")
        self.assertIsNone(peer.devtools_port(self.dossier))

    def test_authorized_needs_the_exact_bearer_token(self):
        jeton = "invented-token-0123456789"
        self.assertTrue(peer.authorized(f"Bearer {jeton}", jeton))
        for entete in (
            None,
            "",
            jeton,
            f"bearer {jeton}",
            f"Bearer {jeton}x",
            f"Bearer {jeton[:-1]}",
            f"Basic {jeton}",
        ):
            with self.subTest(entete=entete):
                self.assertFalse(peer.authorized(entete, jeton))
        self.assertFalse(peer.authorized("Bearer ", ""))

    def test_js_for_encodes_arguments_as_json(self):
        with self.assertRaises(ValueError):
            peer.js_for("open", {"channel_id": "1);alert(1"})
        for mauvais in ("3", True, None, 2.5):
            with self.subTest(channel_id=mauvais), self.assertRaises(ValueError):
                peer.js_for("call", {"channel_id": mauvais, "kind": "voice"})
        with self.assertRaises(ValueError):
            peer.js_for("call", {"channel_id": 3, "kind": "screen"})
        self.assertIn(
            "camera: true", peer.js_for("call", {"channel_id": 3, "kind": "video"})
        )
        self.assertIn(
            "camera: false", peer.js_for("call", {"channel_id": 3, "kind": "voice"})
        )
        mail_data = peer.js_for("mail_data", {})
        self.assertIn(
            json.dumps({"init_messaging": {}, "channels_as_member": True}), mail_data
        )
        self.assertIn('"/mail/data"', mail_data)
        mot = 'pa"ss</script>\\'
        login = peer.js_for(
            "login", {"user": "bench_peer", "password": mot, "db": "mobile_bench"}
        )
        self.assertIn(json.dumps(mot), login)
        self.assertNotIn(mot, login)
        with self.assertRaises(ValueError):
            peer.js_for("capture", {"action": "erase"})
        with self.assertRaises(ValueError):
            peer.js_for("nope", {})

    def test_js_for_refuses_an_unknown_user(self):
        for user in ("admin", "bench_phone ", "", None):
            with self.subTest(user=user), self.assertRaises(ValueError):
                peer.js_for("login", {"user": user, "password": "x", "db": mb.DB})

    def test_every_command_has_an_expression(self):
        exemples = {
            "login": {"user": "bench_emu", "password": "x", "db": mb.DB},
            "open": {"channel_id": 4},
            "call": {"channel_id": 4, "kind": "voice"},
            "capture": {"action": "start"},
        }
        for commande in peer.COMMANDS:
            with self.subTest(commande=commande):
                self.assertTrue(peer.js_for(commande, exemples.get(commande, {})))

    def test_choose_driver(self):
        self.assertEqual(
            "selenium",
            peer.choose_driver(
                which=lambda nom: (
                    "/opt/x/chromedriver" if nom == "chromedriver" else None
                )
            ),
        )
        self.assertEqual("cdp", peer.choose_driver(which=lambda nom: None))

    def test_init_script_wraps_the_peer_connection_and_the_bus(self):
        for morceau in (
            "window.__benchPeers",
            "window.__benchStats",
            "window.__benchCapture",
            "createDataChannel",
            "XMLHttpRequest",
            "window.fetch",
            '"mail.record/insert"',
            '"discuss.channel.rtc.session/peer_notification"',
            "SharedWorker",
            "id: pc.__benchId",
        ):
            with self.subTest(morceau=morceau):
                self.assertIn(morceau, peer.INIT_SCRIPT)


class FauxPairs:
    """Un CallPeers de papier : il note (pair, commande, args) et rend
    `{"peer": pair, "command": commande}`, ou lève `erreur`."""

    def __init__(self, erreur=None):
        self.calls = []
        self.erreur = erreur

    def run(self, nom, commande, args):
        if commande not in peer.COMMANDS:
            raise AssertionError("unknown command reached the peers")
        self.calls.append((nom, commande, args))
        if self.erreur is not None:
            raise self.erreur
        return {"peer": nom, "command": commande}


class TestCallPeerServer(unittest.TestCase):
    JETON = "invented-token-0123456789"

    def demarrer(self, pairs):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        fichier = Path(dossier.name) / "port"
        serveurs = []
        fil = threading.Thread(
            target=peer.serve,
            args=(pairs, self.JETON),
            kwargs={"port_file": fichier, "server_ready": serveurs.append},
            daemon=True,
        )
        fil.start()
        for _ in range(200):
            if serveurs and fichier.exists():
                break
            threading.Event().wait(0.01)
        (serveur,) = serveurs
        self.addCleanup(fil.join, 5)
        self.addCleanup(serveur.shutdown)
        self.assertEqual("127.0.0.1", serveur.server_address[0])
        return int(fichier.read_text(encoding="utf-8"))

    def appeler(self, port, chemin, corps=b"{}", jeton=JETON, methode="POST"):
        requete = urllib.request.Request(
            f"http://127.0.0.1:{port}{chemin}",
            data=corps if methode == "POST" else None,
            method=methode,
        )
        if jeton is not None:
            requete.add_header("Authorization", f"Bearer {jeton}")
        ouvreur = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with ouvreur.open(requete, timeout=5) as reponse:
                return reponse.status, json.load(reponse)
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read() or b"null")

    def test_server_routes_to_the_peer(self):
        pairs = FauxPairs()
        port = self.demarrer(pairs)
        self.assertEqual(
            200, self.appeler(port, "/health", methode="GET", jeton=None)[0]
        )
        self.assertEqual(401, self.appeler(port, "/peer/a/state", jeton=None)[0])
        self.assertEqual(401, self.appeler(port, "/peer/a/state", jeton="wrong")[0])
        statut, corps = self.appeler(port, "/peer/a/state")
        self.assertEqual((200, {"peer": "a", "command": "state"}), (statut, corps))
        self.assertEqual(404, self.appeler(port, "/peer/a/nope")[0])
        self.assertEqual(404, self.appeler(port, "/elsewhere")[0])
        self.assertEqual(400, self.appeler(port, "/peer/a/call", corps=b"[1]")[0])
        self.assertEqual(400, self.appeler(port, "/peer/a/call", corps=b"{oops")[0])
        self.assertEqual(400, self.appeler(port, "/peer/A;x/state")[0])
        statut, _corps = self.appeler(
            port, "/peer/b/call", corps=b'{"channel_id": 3, "kind": "voice"}'
        )
        self.assertEqual(200, statut)
        self.assertEqual(
            [("a", "state", {}), ("b", "call", {"channel_id": 3, "kind": "voice"})],
            pairs.calls,
        )

    def test_server_maps_refusals_and_page_errors(self):
        port = self.demarrer(FauxPairs(erreur=ValueError("bad channel_id")))
        statut, corps = self.appeler(port, "/peer/a/open")
        self.assertEqual((400, {"error": "bad channel_id"}), (statut, corps))
        port = self.demarrer(FauxPairs(erreur=peer.PageError("TypeError: boom")))
        statut, corps = self.appeler(port, "/peer/a/state")
        self.assertEqual((502, {"error": "TypeError: boom"}), (statut, corps))


class TestCallPeerBench(Base):
    def test_callpeer_gets_its_passwords_from_the_environment(self):
        secrets = {
            "BENCH_PHONE_PASSWORD": "invented-phone-1",
            "BENCH_PEER_PASSWORD": "invented-peer-2",
            "BENCH_EMU_PASSWORD": "invented-emu-3",
            "BENCH_CALLPEER_TOKEN": "invented-token-4",
            "BENCH_NTFY_TOKEN": "invented-ntfy-5",
        }
        popen = FakePopen(pid=901)
        pid = srv.start_callpeer(
            self.p,
            secrets,
            popen,
            python="python3",
            which=lambda nom: "/usr/bin/chromium",
            proc=self.racine / "proc",
            health=lambda: True,
            sleep=lambda s: None,
            kill=mock.Mock(),
        )
        self.assertEqual(901, pid)
        ((argv, kw),) = popen.calls
        self.assertEqual(
            [
                "python3",
                "-m",
                "script.todo.mobile_bench_callpeer",
                "--base",
                f"http://127.0.0.1:{mb.PORTS['odoo']}",
                "--db",
                mb.DB,
                "--port-file",
                str(self.p.cache / "callpeer" / "port"),
            ],
            argv,
        )
        for nom in (
            "BENCH_PHONE_PASSWORD",
            "BENCH_PEER_PASSWORD",
            "BENCH_EMU_PASSWORD",
            "BENCH_CALLPEER_TOKEN",
        ):
            self.assertEqual(secrets[nom], kw["env"][nom])
            self.assertNotIn(secrets[nom], " ".join(argv))
        self.assertNotIn("BENCH_NTFY_TOKEN", kw["env"])
        self.assertIn(srv.callpeer_marker(self.p), argv)

    def test_start_callpeer_refuses_without_token_or_chromium(self):
        popen = FakePopen()
        secrets = {v: "x" * 32 for v in mb.USER_PASSWORDS.values()}
        with self.assertRaisesRegex(mb.BenchError, "BENCH_CALLPEER_TOKEN"):
            srv.start_callpeer(self.p, secrets, popen, which=lambda nom: "/x")
        secrets["BENCH_CALLPEER_TOKEN"] = "y" * 32
        with self.assertRaisesRegex(mb.BenchError, "chromium"):
            srv.start_callpeer(self.p, secrets, popen, which=lambda nom: None)
        self.assertEqual([], popen.calls)

    def test_callpeer_url_reads_the_port_file(self):
        self.assertIsNone(srv.callpeer_url(self.p))
        fichier = self.p.cache / "callpeer" / "port"
        fichier.parent.mkdir(parents=True)
        for contenu in ("", "x", "0", "70000"):
            fichier.write_text(contenu, encoding="utf-8")
            with self.subTest(contenu=contenu):
                self.assertIsNone(srv.callpeer_url(self.p))
        fichier.write_text("41234\n", encoding="utf-8")
        self.assertEqual("http://127.0.0.1:41234", srv.callpeer_url(self.p))


class TestCallsSmoke(unittest.TestCase):
    def test_shorten_sdp_keeps_media_and_direction_lines(self):
        sdp = "\r\n".join(
            [
                "v=0",
                "o=- 4611731400430051336 2 IN IP4 127.0.0.1",
                "s=-",
                "t=0 0",
                "a=group:BUNDLE 0 1",
                "m=application 9 UDP/DTLS/SCTP webrtc-datachannel",
                "c=IN IP4 0.0.0.0",
                "a=ice-ufrag:abcd",
                "a=fingerprint:sha-256 00:11",
                "a=mid:0",
                "a=sctp-port:5000",
                "m=audio 9 UDP/TLS/RTP/SAVPF 111",
                "a=mid:1",
                "a=sendrecv",
                "a=rtpmap:111 opus/48000/2",
                "a=candidate:1 1 udp 2122260223 192.0.2.10 50000 typ host",
                "m=video 9 UDP/TLS/RTP/SAVPF 96",
                "a=mid:2",
                "a=recvonly",
                "m=video 9 UDP/TLS/RTP/SAVPF 96",
                "a=mid:3",
                "a=inactive",
                "a=sendonly",
                "",
            ]
        )
        self.assertEqual(
            "\r\n".join(
                [
                    "v=0",
                    "m=application 9 UDP/DTLS/SCTP webrtc-datachannel",
                    "a=mid:0",
                    "a=sctp-port:5000",
                    "m=audio 9 UDP/TLS/RTP/SAVPF 111",
                    "a=mid:1",
                    "a=sendrecv",
                    "m=video 9 UDP/TLS/RTP/SAVPF 96",
                    "a=mid:2",
                    "a=recvonly",
                    "m=video 9 UDP/TLS/RTP/SAVPF 96",
                    "a=mid:3",
                    "a=inactive",
                    "a=sendonly",
                    "",
                ]
            ),
            _fumee().shorten_sdp(sdp),
        )

    def test_refusal_says_how_to_start_the_bench(self):
        fumee = _fumee()
        sortie = io.StringIO()
        with (
            mock.patch.object(
                fumee.mb, "load_state", return_value=({"ports": {"odoo": 18069}}, None)
            ),
            mock.patch.object(fumee.srv, "health_odoo", return_value=False),
            contextlib.redirect_stdout(sortie),
        ):
            self.assertEqual(2, fumee.main(["--root", "/nonexistent/erplibre"]))
        self.assertEqual(
            [
                "refused: the bench Odoo does not answer on http://127.0.0.1:18069:"
                " start the bench (tab 1 Server, key s), then run this again",
                "  bench screen: TODO › Execute › Mobile › Mobile test bench (TUI)",
                "  or, from the ERPLibre root: .venv.erplibre/bin/python"
                " script/todo/mobile_bench_tui.py",
            ],
            sortie.getvalue().splitlines(),
        )

    def test_missing_passwords_refusal_says_where_c_is(self):
        fumee = _fumee()
        sortie = io.StringIO()
        with (
            mock.patch.object(
                fumee.mb, "load_state", return_value=({"ports": {"odoo": 18069}}, None)
            ),
            mock.patch.object(fumee.srv, "health_odoo", return_value=True),
            mock.patch.object(fumee.mb, "load_env", return_value=({}, None)),
            contextlib.redirect_stdout(sortie),
        ):
            self.assertEqual(2, fumee.main(["--root", "/nonexistent/erplibre"]))
        self.assertEqual(
            [
                "refused: bench.env has no password for bench_emu, bench_peer:"
                " create them (tab 1 Server, key c), then run this again",
                "  bench screen: TODO › Execute › Mobile › Mobile test bench (TUI)",
                "  or, from the ERPLibre root: .venv.erplibre/bin/python"
                " script/todo/mobile_bench_tui.py",
            ],
            sortie.getvalue().splitlines(),
        )

    def test_missing_chat_refusal_of_the_smoke_says_where_r_is(self):
        fumee = _fumee()
        with (
            mock.patch.object(fumee.srv, "psql", return_value=""),
            self.assertRaises(fumee.mb.BenchError) as e,
        ):
            fumee.identifiants(lambda *a, **k: None)
        lignes = str(e.exception).splitlines()
        self.assertIn("tab 1 Server, key r;", lignes[0])
        self.assertIn("what was written in it since is lost", lignes[0])
        self.assertEqual(
            "  bench screen: TODO › Execute › Mobile › Mobile test bench (TUI)",
            lignes[1],
        )

    def test_fixtures_lose_tokens_and_keep_call_session_ids(self):
        fumee = _fumee()
        brut = {
            "t": 12,
            "session_id": 3,
            "csrf_token": "c" * 40,
            "res.partner": [
                {"id": 9, "avatar_128_access_token": "a" * 64, "name": "Bench emu"}
            ],
            "discuss.channel": [{"id": 5, "uuid": "AbCdEf1234"}],
            "body": '{"password": "x", "rtc_session_id": 4}',
        }
        self.assertEqual(
            {
                "session_id": 3,
                "csrf_token": fumee.RETIRE,
                "res.partner": [
                    {
                        "id": 9,
                        "avatar_128_access_token": fumee.RETIRE,
                        "name": "Bench emu",
                    }
                ],
                "discuss.channel": [{"id": 5, "uuid": fumee.RETIRE}],
                "body": '{"password":"<redacted>","rtc_session_id":4}',
            },
            fumee.nettoyer(brut, fumee.Masque()),
        )


class Horloge:
    """Une horloge de papier : `dormir` l'avance, rien n'attend."""

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def dormir(self, secondes):
        self.t += secondes


class FauxPairM5:
    """Le pair de m5 : une ancienne connexion encore établie
    `lache_apres` secondes après la fermeture de l'app ; après `am start`,
    elle se rétablit et reçoit encore (ce qu'un total compterait), et une
    nouvelle, d'`id` neuf, reçoit son premier paquet `nouvelle_apres`
    secondes plus tard."""

    def __init__(self, horloge, lache_apres=3.0, nouvelle_apres=2.5):
        self.h = horloge
        self.lache_apres = lache_apres
        self.nouvelle_apres = nouvelle_apres
        self.ancien = 1
        self.nouveau = None
        self.ferme = None
        self.lance = None
        self.lancements = 0
        #: Le canal de l'appel où se tient le pair, None hors d'un appel.
        self.canal = None
        #: Chaque commande reçue, dans l'ordre.
        self.commandes = []

    def run(self, commande, **args):
        self.commandes.append(commande)
        if commande == "call":
            self.canal = args["channel_id"]
        if commande == "hangup":
            self.canal = None
        if commande == "state":
            return {"channelId": self.canal, "ringing": []}
        return {}

    def fermer(self):
        if self.nouveau is not None:
            self.ancien = self.nouveau
        self.nouveau = None
        self.ferme = self.h()
        self.lance = None

    def lancer(self):
        self.lance = self.h()
        self.nouveau = self.ancien + 1
        self.lancements += 1

    def connexions(self):
        maintenant = self.h()
        if self.lance is not None or self.ferme is None:
            etat = "connected"
        elif maintenant < self.ferme + self.lache_apres:
            etat = "connected"
        else:
            etat = "disconnected"
        sortie = [
            {
                "id": self.ancien,
                "iceConnectionState": etat,
                "packetsReceived": int(maintenant * 50),
            }
        ]
        if self.lance is not None and maintenant >= self.lance + self.nouvelle_apres:
            sortie.append(
                {
                    "id": self.nouveau,
                    "iceConnectionState": "connected",
                    "packetsReceived": 1
                    + int((maintenant - self.lance - self.nouvelle_apres) * 50),
                }
            )
        return sortie

    def audio(self):
        etablies = [
            c
            for c in self.connexions()
            if c["iceConnectionState"] in ("connected", "completed")
        ]
        return (
            sum(c["packetsReceived"] for c in etablies),
            0.2,
            bool(etablies),
        )


class FauxPairAppel(FauxPairM5):
    """The peer of m5 on the phase 1 app: out of any call at first, its
    last connection already dropped; `hangup` after a run ends the call,
    and its connection drops `lache_apres` seconds later."""

    def __init__(self, horloge, **kw):
        super().__init__(horloge, **kw)
        self.fermer()
        self.ferme = -1e9

    def run(self, commande, **args):
        if commande == "hangup" and self.lance is not None:
            self.fermer()
        return super().run(commande, **args)


# A uiautomator dump of an open notification shade, invented: a messaging
# notification whose Reply is also « Répondre », then the app's call
# notification, Decline and Answer side by side.
ECRAN_APPEL = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
<node index="0" text="" class="android.widget.FrameLayout" bounds="[0,0][1080,2400]">
  <node index="0" text="Nouveau message" class="android.widget.TextView" bounds="[40,120][1040,200]" />
  <node index="1" text="" class="android.widget.LinearLayout" bounds="[0,300][1080,400]">
    <node index="0" text="Répondre" class="android.widget.Button" bounds="[0,300][540,400]" />
    <node index="1" text="Marquer comme lu" class="android.widget.Button" bounds="[540,300][1080,400]" />
  </node>
  <node index="2" text="Appel entrant" class="android.widget.TextView" bounds="[40,1500][1040,1580]" />
  <node index="3" text="" class="android.widget.LinearLayout" bounds="[0,1600][1080,1700]">
    <node index="0" text="Refuser" class="android.widget.Button" bounds="[0,1600][540,1700]" />
    <node index="1" text="Répondre" class="android.widget.Button" bounds="[540,1600][1080,1700]" />
  </node>
</node>
</hierarchy>"""

# `dumpsys activity activities` with the app's activity alive, then gone:
# only a `mLast…` line still names it. Record ids invented.
ACTIVITES_OUVERTES = """ACTIVITY MANAGER ACTIVITIES (dumpsys activity activities)
Display #0 (activities from top to bottom):
  * Task{5e6f7a8 #42 type=standard A=10234:ca.erplibre.home U=0 visible=true}
    * Hist #0: ActivityRecord{1a2b3c4 u0 ca.erplibre.home/.MainActivity t42}
  * Task{9b8c7d6 #1 type=home}
    * Hist #0: ActivityRecord{4d5e6f7 u0 com.android.launcher3/.Launcher t1}
"""
ACTIVITES_FERMEES = """ACTIVITY MANAGER ACTIVITIES (dumpsys activity activities)
Display #0 (activities from top to bottom):
  * Task{9b8c7d6 #1 type=home}
    * Hist #0: ActivityRecord{4d5e6f7 u0 com.android.launcher3/.Launcher t1}
  mLastPausedActivity: ActivityRecord{1a2b3c4 u0 ca.erplibre.home/.MainActivity t42 f}
"""

# The `[call]` lines of one cold answer, phone clock in ms, invented.
LIGNES_APPEL = [
    {"kind": "activity_create", "t": 10_000, "hote": 0.0},
    {"kind": "boot_join", "t": 11_200, "hote": 0.0},
    {"kind": "join_start", "t": 11_250, "hote": 0.0},
    {"kind": "joined", "t": 12_400, "hote": 0.0},
    {"kind": "first_audio", "t": 12_900, "hote": 0.0},
]

# The native `[call]` lines of a call watch that takes over the bus when
# the activity closes: the watch state, then its socket per account.
# Account digest and phone clock invented.
ECOUTE_NATIVE = [
    {"kind": "watch", "state": "native", "accounts": 1, "t": 9_000},
    {
        "kind": "watch_socket",
        "acct": "0f1e2d3c",
        "event": "open",
        "code": 0,
        "t": 9_200,
    },
]


class FauxPairM1:
    """Le pair de m1 : une connexion établie, `id` 1, qui reçoit 50
    paquets par seconde au niveau `niveau` constant, son énergie cumulée
    au carré du niveau par seconde, depuis l'instant 0 de `horloge`."""

    def __init__(self, horloge, niveau=0.2):
        self.h = horloge
        self.niveau = niveau

    def run(self, commande, **_args):
        return {"ringing": [4]} if commande == "state" else {}

    def connexions(self):
        maintenant = self.h()
        return [
            {
                "id": 1,
                "iceConnectionState": "connected",
                "packetsReceived": int(50 * maintenant),
                "audioLevel": self.niveau,
                "totalAudioEnergy": self.niveau**2 * maintenant,
            }
        ]

    def audio(self):
        return int(50 * self.h()), self.niveau, True


def ligne_processus(processus, app="ca.erplibre.home"):
    """La ligne de `app` dans « Process LRU list » de `dumpsys activity
    processes`, Android 11, pour `processus` sous la forme `drapeau/état`
    de `processus_app` (`-` pour l'absence de drapeau)."""
    drapeau, etat = processus.split("/")
    drapeau = " " if drapeau == "-" else drapeau
    return (
        f"    Proc #12: prcp   F/{drapeau}/{etat:<4} LCM  t: 0"
        f" 12345:{app}/u0a234 (fg-service)\n"
    )


def telephone(
    horloge, veille, devant=lambda _t: False, paquet="", processus=lambda _t: "S/FGS"
):
    """Un `run` d'adb de papier : `dumpsys power` dit `veille(t)`,
    `dumpsys activity activities` reprend l'app quand `devant(t)` est vrai
    et le lanceur sinon, `dumpsys activity processes` donne à l'app l'état
    `processus(t)` (voir `ligne_processus`), `dumpsys package` rend
    `paquet` ; `t` est l'heure de `horloge`. Chaque argv lu s'inscrit dans
    `run.appels`."""

    def run(argv, **_kw):
        run.appels.append(argv)
        maintenant = horloge()
        if argv[-2:] == ["dumpsys", "power"]:
            sortie = f"Power Manager State:\n  mWakefulness={veille(maintenant)}\n"
        elif "processes" in argv:
            sortie = (
                "ACTIVITY MANAGER RUNNING PROCESSES (dumpsys activity processes)\n"
                "  Process LRU list (sorted by oom_adj, 74 total, non-act at 3,"
                " non-svc at 3):\n" + ligne_processus(processus(maintenant))
            )
        elif argv[-1:] == ["activities"]:
            activite = (
                "ca.erplibre.home/.MainActivity"
                if devant(maintenant)
                else "com.android.launcher3/.Launcher"
            )
            sortie = f"  mResumedActivity: ActivityRecord{{1 u0 {activite} t7}}\n"
        elif "package" in argv:
            sortie = paquet
        else:
            sortie = ""
        return subprocess.CompletedProcess(argv, 0, stdout=sortie, stderr="")

    run.appels = []
    return run


def rendre_tableau(s, releves):
    """Les lignes du tableau de m1 (`s.tableau`), en-tête en tête, sur
    `releves` et deux fenêtres de lignes `[spike]` : `stats` avec le micro
    du téléphone, la seconde micro coupé, et une `visibility`."""
    ech = mock.Mock()
    ech.debut = 100.0
    ech.releves = releves
    ech.ages = [(0.0, 3.0), (10.0, None)]

    def stats(t_ms, recus, hote, **extra):
        return {
            "kind": "stats",
            "t": t_ms,
            "in": recus,
            "inE": 0.0,
            "hote": hote,
            **extra,
        }

    evenements = [
        stats(0, 0, 101.0, srcE=0.0),
        stats(10000, 500, 111.0, srcE=0.0004, micMuted=True),
        {"kind": "visibility", "state": "hidden", "t": 12000, "hote": 112.0},
    ]
    essai = s.Essai(mock.Mock(), mock.Mock(), 4, "0123456789ABCDEF")
    with contextlib.redirect_stdout(io.StringIO()):
        s.tableau(essai, ech, evenements)
    return essai.lignes


def colonnes_alignees(test, entete, lignes, age):
    """Chaque ligne du tableau finit la colonne de l'âge sous la fin de son
    titre `age` : une valeur plus large que sa colonne décale la suite."""
    fin = entete.index(age) + len(age)
    for ligne in lignes:
        with test.subTest(ligne=ligne):
            test.assertNotEqual(" ", ligne[fin - 1])
            test.assertEqual("  ", ligne[fin : fin + 2])


def _sonde():
    """Le module des mesures de la porte, chargé par son chemin."""
    chemin = RACINE / "long_test" / "mobile_bench_calls_spike.py"
    spec = importlib.util.spec_from_file_location("mobile_bench_calls_spike", chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _refus_du_banc(test, module, odoo=False):
    """Le texte du Refus d'`ouvrir` de `module` quand l'Odoo du banc ne
    répond pas (odoo False) ou qu'il répond sans pair web (odoo True)."""
    args = mock.Mock(root=Path("/nonexistent/erplibre"), serial="X", channel=4)
    with (
        mock.patch.object(
            module.mb, "load_state", return_value=({"ports": {"odoo": 18069}}, None)
        ),
        mock.patch.object(module.mb, "load_env", return_value=({}, None)),
        mock.patch.object(module.srv, "health_odoo", return_value=odoo),
        mock.patch.object(module.srv, "callpeer_url", return_value=None),
        test.assertRaises(module.Refus) as e,
    ):
        module.ouvrir(args, run=mock.Mock())
    return str(e.exception)


def _refus_sans_conversation(test, module):
    """Le texte du Refus d'`ouvrir` de `module` quand le banc tourne, pair
    web compris, et que la base n'a pas de conversation téléphone–pair."""
    args = mock.Mock(root=Path("/nonexistent/erplibre"), serial="X", channel=None)
    with (
        mock.patch.object(
            module.mb, "load_state", return_value=({"ports": {"odoo": 18069}}, None)
        ),
        mock.patch.object(
            module.mb,
            "load_env",
            return_value=({"BENCH_CALLPEER_TOKEN": "jeton"}, None),
        ),
        mock.patch.object(module.srv, "health_odoo", return_value=True),
        mock.patch.object(
            module.srv, "callpeer_url", return_value="http://127.0.0.1:18090"
        ),
        mock.patch.object(module.srv, "health_callpeer", return_value=True),
        mock.patch.object(module, "adb_connecte", return_value=True),
        mock.patch.object(module, "conversation_directe", return_value=None),
        test.assertRaises(module.Refus) as e,
    ):
        module.ouvrir(args, run=mock.Mock())
    return str(e.exception)


def _langue(test, langue):
    """Fixe la langue de t() à `langue` pour la durée de `test`, quel que
    soit EL_LANG de env_var.sh ou de l'environnement."""
    avant = todo_i18n._current_lang
    todo_i18n._current_lang = langue
    test.addCleanup(setattr, todo_i18n, "_current_lang", avant)


class TestCallsSpikeGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = _sonde()

    def setUp(self):
        _langue(self, "en")

    def stats(self, t_ms, recus, energie=0.0, hote=0.0):
        return {"kind": "stats", "t": t_ms, "in": recus, "inE": energie, "hote": hote}

    def test_spike_lines_of_the_console_and_of_java_parse(self):
        console = (
            "1700000000.123  4242  4242 I Capacitor/Console: File: https://localhost/"
            'assets/index.js - Line 7 - Msg: [spike] {"t":1700000000100,"kind":"stats","in":50}'
        )
        natif = '1700000000.200  4242  4242 I SpikeCall: [spike] {"kind":"activity_create","t":5}'
        self.assertEqual(
            {"t": 1700000000100, "kind": "stats", "in": 50},
            self.s.parse_spike_line(console),
        )
        self.assertEqual("activity_create", self.s.parse_spike_line(natif)["kind"])
        self.assertIsNone(self.s.parse_spike_line("I Capacitor/Console: Msg: hello"))
        self.assertIsNone(self.s.parse_spike_line("[spike] {not json}"))
        self.assertIsNone(self.s.parse_spike_line("[spike] [1, 2]"))

    def test_windows_take_the_delta_between_their_bounds(self):
        releves = [(t, 50 * t, 0.2 if t != 13 else 0.005) for t in range(0, 25)]
        fen = self.s.fenetres(releves, 10)
        self.assertEqual([0, 10], [f["debut"] for f in fen])
        self.assertEqual([500, 500], [f["delta"] for f in fen])
        self.assertEqual(
            (0.2, 0.2, 0.9), tuple(fen[1][k] for k in ("mediane", "maximum", "part"))
        )
        self.assertEqual([(None, False)] * 2, [(f["rms"], f["remise"]) for f in fen])

    def test_new_connection_restarts_even_with_more_energy(self):
        """Une connexion remplacée dont l'énergie dépasse déjà celle de
        l'ancienne n'en est pas la suite : la fenêtre est remise à zéro."""
        Releve = self.s.Releve
        avant = Releve(0, 0, 0.2, 0.5, (1,))
        apres = Releve(10, 500, 0.2, 2.0, (2,))
        self.assertEqual((None, True), self.s.rms_entre(avant, apres))
        meme = apres._replace(connexion=(1,))
        rms, remise = self.s.rms_entre(avant, meme)
        self.assertEqual((0.387298335, False), (round(rms, 9), remise))

    def test_window_rms_is_the_root_of_energy_over_time(self):
        releves = [(t, 50 * t, 0.2, 0.04 * t, (1,)) for t in range(0, 21)]
        fen = self.s.fenetres(releves, 10)
        self.assertEqual([0.2, 0.2], [round(f["rms"], 9) for f in fen])
        coupe = releves[:15] + [
            (t, 50 * t, 0.2, 0.04 * (t - 15), (2,)) for t in range(15, 31)
        ]
        fen = self.s.fenetres(coupe, 10)
        self.assertEqual([False, True, False], [f["remise"] for f in fen])
        self.assertIsNone(fen[1]["rms"])
        self.assertEqual(0.2, round(fen[2]["rms"], 9))
        recul = releves[:15] + [(t, 50 * t, 0.2, 0.0, (1,)) for t in range(15, 21)]
        fen = self.s.fenetres(recul, 10)
        self.assertEqual((None, True), (fen[1]["rms"], fen[1]["remise"]))

    def test_peer_measure_sums_energy_over_connected_connections(self):
        mesure = self.s.mesure_audio(
            [
                {
                    "id": 3,
                    "iceConnectionState": "connected",
                    "packetsReceived": 10,
                    "audioLevel": 0.1,
                    "totalAudioEnergy": 0.5,
                },
                {
                    "id": 1,
                    "iceConnectionState": "completed",
                    "packetsReceived": 5,
                    "audioLevel": 0.3,
                    "totalAudioEnergy": 0.25,
                },
                {
                    "id": 2,
                    "iceConnectionState": "failed",
                    "packetsReceived": 99,
                    "audioLevel": 0.9,
                    "totalAudioEnergy": 9.0,
                },
            ]
        )
        self.assertEqual(
            {
                "paquets": 15,
                "niveau": 0.3,
                "energie": 0.75,
                "connexion": (1, 3),
                "etablie": True,
            },
            mesure,
        )
        ancien = self.s.mesure_audio(
            [{"id": 1, "iceConnectionState": "connected", "packetsReceived": 4}]
        )
        self.assertIsNone(ancien["energie"])
        self.assertEqual((), self.s.mesure_audio([])["connexion"])

    def test_phone_mic_rms_reads_src_energy_between_stats_lines(self):
        lignes = [
            {
                "kind": "stats",
                "t": 0,
                "in": 0,
                "srcE": 0.0,
                "srcLevel": 0.1,
                "hote": 1.0,
            },
            {"kind": "ping", "t": 5000, "hote": 6.0},
            {
                "kind": "stats",
                "t": 10000,
                "in": 500,
                "srcE": 0.4,
                "srcLevel": 0.3,
                "hote": 11.0,
            },
            {"kind": "stats", "t": 20000, "in": 1000, "srcE": 0.1, "hote": 21.0},
            {"kind": "stats", "t": 30000, "in": 1500, "hote": 31.0},
        ]
        micro = self.s.micro_telephone(lignes)
        self.assertEqual([1.0, 11.0, 21.0, 31.0], [m["hote"] for m in micro])
        self.assertEqual(
            [None, 0.2, None, None],
            [None if m["rms"] is None else round(m["rms"], 9) for m in micro],
        )
        self.assertEqual([0.1, 0.3, None, None], [m["niveau"] for m in micro])

    def test_spike_summary_shows_mic_state_and_track_events(self):
        resume = self.s.resume_evenement
        self.assertEqual("stats(in=50)", resume({"kind": "stats", "in": 50}))
        self.assertEqual(
            "stats(in=50)",
            resume(
                {
                    "kind": "stats",
                    "in": 50,
                    "micMuted": False,
                    "micEnabled": True,
                    "micState": "live",
                }
            ),
        )
        self.assertEqual(
            "stats(in=50,mic=muted,mic=disabled,mic=ended)",
            resume(
                {
                    "kind": "stats",
                    "in": 50,
                    "micMuted": True,
                    "micEnabled": False,
                    "micState": "ended",
                }
            ),
        )
        self.assertEqual(
            "track_mute(live)", resume({"kind": "track_mute", "state": "live"})
        )
        self.assertEqual(
            "visibility(hidden)",
            resume(
                {"kind": "visibility", "state": "hidden", "event": "visibilitychange"}
            ),
        )
        self.assertEqual("ping", resume({"kind": "ping"}))

    def test_max_gap_between_pings(self):
        self.assertEqual(36.0, self.s.ecart_max([0, 30000, 66000, 90000]))
        self.assertIsNone(self.s.ecart_max([1000]))

    def test_phone_delta_spans_the_asked_duration(self):
        lignes = [self.stats(t * 10000, t * 500, hote=100.0 + t * 10) for t in range(5)]
        self.assertEqual((1000, 20.0), self.s.delta_telephone(lignes, 110.0, 20))
        self.assertIsNone(self.s.delta_telephone(lignes, 130.0, 20))

    def test_communication_device_reads_the_current_device(self):
        texte = (
            "Audio event log: routing\n"
            "  Communication route clients:\n"
            "  Computed Preferred communication device: AudioDeviceAttributes:"
            " role:output type:speaker addr: name:\n"
            "  Active communication device: AudioDeviceAttributes:"
            " role:output type:bt_sco addr:00:00:5E:00:53:01 name:Headset\n"
        )
        jeton, ligne = self.s.communication_device(texte)
        self.assertEqual("bt_sco", jeton)
        self.assertTrue(ligne.startswith("Active communication device"))
        self.assertTrue(self.s.route_correspond("bluetooth", jeton))
        self.assertFalse(self.s.route_correspond("speaker", jeton))
        self.assertEqual(
            "builtin_earpiece",
            self.s.communication_device("mCommunicationDevice: TYPE_BUILTIN_EARPIECE")[
                0
            ],
        )
        aucun = self.s.communication_device("  Active communication device: None")
        self.assertEqual((None, "Active communication device: None"), aucun)
        self.assertEqual((None, None), self.s.communication_device("nothing here"))
        preferee = "Computed Preferred communication device: type:speaker"
        self.assertEqual((None, None), self.s.communication_device(preferee))

    def test_routes_match_device_types_exactly(self):
        for route, jeton in (
            ("wired", "wired_headset"),
            ("wired", "wired_headphone"),
            ("wired", "wired_headphones"),
            ("bluetooth", "bluetooth_sco"),
            ("bluetooth", "bt_sco_hs"),
            ("earpiece", "earpiece"),
            ("speaker", "builtin_speaker"),
        ):
            with self.subTest(jeton=jeton):
                self.assertTrue(self.s.route_correspond(route, jeton))
        for route, jeton in (
            ("wired", "ble_headset"),
            ("bluetooth", "ble_headset"),
            ("wired", "usb_headset"),
            ("speaker", "speaker_safe"),
            ("bluetooth", "bt_a2dp"),
        ):
            with self.subTest(route=route, jeton=jeton):
                self.assertFalse(self.s.route_correspond(route, jeton))

    def m1(self, par_fenetre=500, niveau=0.2, entendu=True, finale=12.0, recus=30000):
        releves = [
            (t, par_fenetre * t // 10, niveau, niveau**2 * t, (1,))
            for t in range(0, 601)
        ]
        evenements = [self.stats(0, 0, 0.0), self.stats(600000, recus, 3.5)]
        return self.s.verdict_m1(
            releves, evenements, {1: entendu, 5: True, 10: True}, finale, 600
        )

    def test_m1_passes_at_the_plan_thresholds(self):
        self.assertTrue(self.s.tenu(self.m1()))
        self.assertTrue(self.s.tenu(self.m1(par_fenetre=400, recus=28500)))

    def test_m1_counts_only_the_measured_span(self):
        releves = [(t, 50 * t, 0.2) for t in range(0, 601)]
        tardive = self.stats(700000, 33000, 4.0)
        evenements = [self.stats(0, 0, 0.0), self.stats(600000, 28000, 3.5), tardive]
        conditions = self.s.verdict_m1(
            releves, evenements, {1: True, 5: True, 10: True}, 12.0, 600
        )
        self.assertFalse(self.s.tenu(conditions))
        self.assertIn("+28000", [d for n, _ok, d in conditions if "phone in" in n])
        avant = [{"kind": "ping", "t": -50000}]
        lignes = avant + [
            self.stats(1000, 0),
            self.stats(601000, 1),
            {"kind": "ping", "t": 602400},
            self.stats(602600, 2),
        ]
        self.assertEqual(
            [1000, 601000, 602400], [e["t"] for e in self.s.passage(lignes, 600)]
        )
        self.assertEqual([], self.s.passage(avant, 600))

    def test_m1_fails_on_each_condition(self):
        self.assertFalse(self.s.tenu(self.m1(par_fenetre=399)))
        self.assertFalse(self.s.tenu(self.m1(niveau=0.004)))
        self.assertFalse(self.s.tenu(self.m1(recus=28499)))
        self.assertFalse(self.s.tenu(self.m1(entendu=False)))
        self.assertFalse(self.s.tenu(self.m1(finale=None)))

    def releves_parole(self, coupures=()):
        """600 s de parole : 0,2 une seconde sur deux, 0 entre ; l'énergie
        repart de zéro sur une nouvelle connexion à chaque instant de
        `coupures`."""
        releves, energie, connexion = [], 0.0, 1
        for t in range(0, 601):
            if t in coupures:
                energie, connexion = 0.0, connexion + 1
            niveau = 0.2 if t % 2 == 0 else 0.0
            releves.append((t, 50 * t, niveau, energie, (connexion,)))
            energie += niveau**2
        return releves

    def test_m1_judges_windows_so_speech_pauses_pass(self):
        evenements = [self.stats(0, 0, 0.0), self.stats(600000, 30000, 3.5)]
        conditions = self.s.verdict_m1(
            self.releves_parole(), evenements, {1: True}, 12.0, 600
        )
        self.assertTrue(self.s.tenu(conditions))
        rms = [c for c in conditions if c[0] == self.s.nom_rms()]
        self.assertEqual(
            [(self.s.nom_rms(), True, "100.0% of 60 windows, no resets")], rms
        )
        (crete,) = [c for c in conditions if "1 s samples" in c[0]]
        self.assertIsNone(crete[1])
        self.assertEqual("50.1% of 601", crete[2])

    def test_m1_counts_restarted_windows_as_silent(self):
        evenements = [self.stats(0, 0, 0.0), self.stats(600000, 30000, 3.5)]
        six = [105 + 50 * k for k in range(6)]
        conditions = self.s.verdict_m1(
            self.releves_parole(six), evenements, {1: True}, 12.0, 600
        )
        self.assertTrue(self.s.tenu(conditions))
        sept = six + [455]
        conditions = self.s.verdict_m1(
            self.releves_parole(sept), evenements, {1: True}, 12.0, 600
        )
        self.assertFalse(self.s.tenu(conditions))
        self.assertIn(
            (self.s.nom_rms(), False, "88.3% of 60 windows, 7 resets"), conditions
        )

    def test_m1_counts_missing_windows_as_silent(self):
        """Les fenêtres attendues que les relevés ne couvrent pas comptent
        dans le total, muettes : 300 s de voix sur 600 font 50 %."""
        evenements = [self.stats(0, 0, 0.0), self.stats(600000, 30000, 3.5)]
        moitie = self.releves_parole()[:301]
        conditions = self.s.verdict_m1(moitie, evenements, {1: True}, 12.0, 600)
        self.assertIn(
            (self.s.nom_rms(), False, "50.0% of 60 windows, no resets"), conditions
        )

    def test_rms_detail_counts_resets_in_words(self):
        detail = self.s.detail_rms
        self.assertEqual("100.0% of 60 windows, no resets", detail(1.0, 60, 0))
        self.assertEqual("98.3% of 60 windows, 1 reset", detail(59 / 60, 60, 1))
        self.assertEqual("88.3% of 60 windows, 7 resets", detail(53 / 60, 60, 7))

    def test_m1_reports_the_phone_mic_level_as_information(self):
        evenements = [
            {**self.stats(t * 10000, t * 500, 0.1 * t), "srcE": 0.0004 * t}
            for t in range(61)
        ]
        conditions = self.s.verdict_m1(self.releves_parole(), evenements, {}, 1.0, 600)
        (micro,) = [c for c in conditions if "media-source" in c[0]]
        self.assertEqual((None, "6.32e-03 over 60"), micro[1:])
        ancien = self.s.verdict_m1(
            self.releves_parole(), [self.stats(0, 0)], {}, 1.0, 600
        )
        (micro,) = [c for c in ancien if "media-source" in c[0]]
        self.assertEqual("no srcE in the phone's stats lines", micro[2])

    def test_m1_table_shows_levels_rms_and_the_phone_mic(self):
        entete, *lignes = rendre_tableau(self.s, self.releves_parole([15])[:31])
        self.assertEqual(
            [
                "t",
                "(s)",
                "peer",
                "+pkts",
                "lvl",
                "med",
                "lvl",
                "max",
                ">0.01",
                "RMS",
                "mic",
                "RMS",
                "age",
                "(s)",
                "phone",
                "[spike]",
            ],
            entete.split(),
        )
        self.assertEqual(
            ["0", "500", "0.100", "0.200", "50%", "1.41e-01", "-", "3", "stats(in=0)"],
            lignes[0].split(),
        )
        self.assertEqual(
            [
                "10",
                "500",
                "0.100",
                "0.200",
                "50%",
                "restarted",
                "6.32e-03",
                "gone",
                "stats(in=500,mic=muted)",
                "visibility(hidden)",
            ],
            lignes[1].split(),
        )
        self.assertEqual("-", lignes[2].split()[7])
        colonnes_alignees(self, entete, lignes, "age (s)")

    def test_raw_samples_sit_next_to_the_report(self):
        self.assertEqual(
            Path("tasks/calls.m1-20261218-063000.json"),
            self.s.chemin_brut(Path("tasks/calls.md"), "m1", "20261218-063000"),
        )
        ech = mock.Mock()
        ech.debut = 100.0
        ech.releves = [(0.5, 10, 0.2, 0.01, (3,)), (1.5, 60, 0.1)]
        ech.ages = [(0.5, 2.0)]
        brut = self.s.releves_bruts(ech, [{"kind": "ping", "t": 7, "hote": 101.25}])
        self.assertEqual(
            {
                "samples": [
                    {
                        "t": 0.5,
                        "connection": [3],
                        "audioLevel": 0.2,
                        "totalAudioEnergy": 0.01,
                        "packetsReceived": 10,
                    },
                    {
                        "t": 1.5,
                        "connection": None,
                        "audioLevel": 0.1,
                        "totalAudioEnergy": None,
                        "packetsReceived": 60,
                    },
                ],
                "ages": [{"t": 0.5, "age": 2.0}],
                "phone": [{"kind": "ping", "t": 7, "hote": 1.25}],
                "phone_state": [],
            },
            brut,
        )
        surveillance = mock.Mock(releves=[(10.0, "Asleep", False, "S/FGS")])
        brut = self.s.releves_bruts(ech, [], surveillance)
        self.assertEqual(
            [
                {
                    "t": 10.0,
                    "wakefulness": "Asleep",
                    "foreground": False,
                    "process": "S/FGS",
                }
            ],
            brut["phone_state"],
        )
        json.dumps(brut)

    def test_main_writes_the_raw_samples_as_json_with_the_report(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        rapport = Path(dossier.name) / "calls.md"

        def jouer(essai, *_args):
            essai.brut = {"samples": [{"t": 0.0}], "ages": [], "phone": []}
            return [("m1", [("x", True, "y")])]

        with (
            mock.patch.object(self.s, "ouvrir", return_value=(mock.Mock(), 4)),
            mock.patch.object(self.s, "Logcat"),
            mock.patch.object(self.s, "jouer", jouer),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            code = self.s.main(
                ["--serial", "0123456789ABCDEF", "--report", str(rapport)]
            )
        self.assertEqual(0, code)
        (brut,) = Path(dossier.name).glob("calls.m1-*.json")
        self.assertRegex(brut.name, r"^calls\.m1-\d{8}-\d{6}\.json$")
        contenu = json.loads(brut.read_text(encoding="utf-8"))
        self.assertEqual(
            ("m1", 4, [{"t": 0.0}]),
            (contenu["measure"], contenu["channel"], contenu["samples"]),
        )
        self.assertIn(f"raw samples: {brut}", rapport.read_text(encoding="utf-8"))

    def test_screen_and_foreground_read_from_dumpsys(self):
        self.assertEqual("Asleep", self.s.veille("x\n  mWakefulness=Asleep\n"))
        self.assertEqual("Dozing", self.s.veille("getWakefulnessLocked()=Dozing"))
        self.assertIsNone(self.s.veille("mWakefulnessChanging=false"))
        self.assertIsNone(self.s.veille(None))
        devant = self.s.app_au_premier_plan
        for ligne in (
            "  mResumedActivity: ActivityRecord{a u0 ca.erplibre.home/.MainActivity t3}",
            "    ResumedActivity: ActivityRecord{a u0 ca.erplibre.home/.MainActivity t3}",
            "  topResumedActivity=ActivityRecord{a u0 ca.erplibre.home/.MainActivity t3}",
        ):
            with self.subTest(ligne=ligne):
                self.assertTrue(devant(ligne))
        for ligne in (
            "  mLastResumedActivity: ActivityRecord{a u0 ca.erplibre.home/.MainActivity t3}",
            "  mResumedActivity: ActivityRecord{b u0 com.android.launcher3/.Launcher t1}",
            "  mResumedActivity: null",
            "  * Task{c #3 type=standard A=10200:ca.erplibre.home}",
            "",
        ):
            with self.subTest(ligne=ligne):
                self.assertFalse(devant(ligne))

    #: `dumpsys activity processes` d'Android 11, abrégé : la section
    #: « All known processes » n'est pas lue, la « Process LRU list »
    #: l'est. L'oom_adj peut porter une espace (`cch+ 5`), le drapeau
    #: d'activité aussi (`F/ /PER`).
    PROCESSUS = (
        "ACTIVITY MANAGER RUNNING PROCESSES (dumpsys activity processes)\n"
        "  All known processes:\n"
        "  *APP* UID 10234 ProcessRecord{7f3a2c1 12345:ca.erplibre.home/u0a234}\n"
        "    user #0 uid=10234 gids={50234, 20234, 9997}\n"
        "\n"
        "  Process LRU list (sorted by oom_adj, 74 total, non-act at 3,"
        " non-svc at 3):\n"
        "    PERS #73: sys    F/ /PER  LCM  t: 0 1234:system/1000 (fixed)\n"
        "{app}"
        "    Proc #40: cch+ 5 b/ /CEM  ---  t: 0 23456:com.android.launcher3/u0a120"
        " (cch-empty)\n"
    )

    def test_process_state_reads_dumpsys_activity_processes(self):
        processus = self.s.processus_app
        for ligne, attendu, devant in (
            (
                "    Proc # 0: fg     T/A/TOP  LCM  t: 0"
                " 12345:ca.erplibre.home/u0a234 (top-activity)\n",
                "A/TOP",
                True,
            ),
            (
                "    Proc #12: fg     b/A/TPSL ---  t: 0"
                " 12345:ca.erplibre.home/u0a234 (top-sleeping)\n",
                "A/TPSL",
                True,
            ),
            # Un service au premier plan prime sur TOP_SLEEPING dans l'état
            # du processus ; le drapeau A dit encore l'app restée devant.
            (
                "    Proc # 3: prcp   F/A/FGS  LCM  t: 0"
                " 12345:ca.erplibre.home/u0a234 (fg-service)\n",
                "A/FGS",
                True,
            ),
            (
                "    Proc # 4: prcp   F/S/FGS  LCM  t: 0"
                " 12345:ca.erplibre.home/u0a234 (fg-service)\n",
                "S/FGS",
                False,
            ),
            (
                "    Proc #21: svc    b/ /SVC  ---  t:15"
                " 12345:ca.erplibre.home/u0a234 (started-services)\n",
                "-/SVC",
                False,
            ),
        ):
            with self.subTest(attendu=attendu):
                lu = processus(self.PROCESSUS.replace("{app}", ligne))
                self.assertEqual(attendu, lu)
                self.assertEqual(devant, self.s.processus_devant(lu))
        autre = (
            "    Proc # 1: fg     T/A/TOP  LCM  t: 0"
            " 12346:ca.erplibre.home:sync/u0a234 (top-activity)\n"
        )
        self.assertEqual(
            self.s.ABSENT, processus(self.PROCESSUS.replace("{app}", autre))
        )
        self.assertEqual(self.s.ABSENT, processus(self.PROCESSUS.replace("{app}", "")))
        self.assertFalse(self.s.processus_devant(self.s.ABSENT))
        self.assertIsNone(processus("Can't find service: activity\n"))
        self.assertIsNone(processus(None))
        self.assertFalse(self.s.processus_devant(None))

    def test_state_gap_names_the_screen_then_the_app(self):
        ecart = self.s.ecart_etat
        self.assertIsNone(ecart(False, ("Asleep", False, "S/FGS"), 30))
        self.assertIsNone(ecart(False, ("Dozing", False, "-/CEM"), 30))
        self.assertIsNone(ecart(False, ("Asleep", False, self.s.ABSENT), 30))
        self.assertEqual(
            "run not in background: screen turned on at t=30 s (Awake)",
            ecart(False, ("Awake", True, "A/TOP"), 30),
        )
        self.assertIn(
            "screen turned on", ecart(False, ("Dreaming", False, "S/FGS"), 30)
        )
        self.assertEqual(
            "run not in background: app came to the foreground at t=40 s"
            " (process A/TPSL)",
            ecart(False, ("Asleep", False, "A/TPSL"), 40.2),
        )
        self.assertIn(
            "app came to the foreground", ecart(False, ("Asleep", True, "S/FGS"), 40)
        )
        self.assertEqual(
            "app process state unreadable (dumpsys activity processes) at t=5 s",
            ecart(False, ("Asleep", False, None), 5),
        )
        self.assertEqual(
            "screen state unreadable (dumpsys power) at t=5 s",
            ecart(False, (None, False, "S/FGS"), 5),
        )
        self.assertIsNone(ecart(True, ("Awake", True, "A/TOP"), 30))
        self.assertIsNone(ecart(True, ("Awake", True, None), 30))
        self.assertEqual(
            "calibration run not in foreground: screen turned off at t=30 s (Asleep)",
            ecart(True, ("Asleep", True, "A/TPSL"), 30),
        )
        self.assertEqual(
            "calibration run not in foreground: app left the foreground at t=30 s",
            ecart(True, ("Awake", False, "S/FGS"), 30),
        )

    def test_one_time_mic_permission_is_flagged(self):
        une_fois = (
            "    runtime permissions:\n"
            "      android.permission.RECORD_AUDIO: granted=true,"
            " flags=[ USER_SET|USER_SENSITIVE_WHEN_GRANTED|ONE_TIME]\n"
            "      android.permission.CAMERA: granted=false, flags=[ ONE_TIME]\n"
        )
        self.assertTrue(self.s.micro_une_fois(une_fois))
        self.assertFalse(self.s.micro_une_fois(une_fois.replace("|ONE_TIME", "")))
        self.assertFalse(self.s.micro_une_fois(None))
        horloge = Horloge()
        run = telephone(horloge, lambda _t: "Asleep", paquet=une_fois)
        essai = self.s.Essai(
            mock.Mock(), mock.Mock(), 4, "0123456789ABCDEF", run=run, ask=lambda _q: ""
        )
        with contextlib.redirect_stdout(io.StringIO()):
            essai.preparer()
        self.assertEqual(
            [
                "adb",
                "-s",
                "0123456789ABCDEF",
                "shell",
                "dumpsys",
                "package",
                "ca.erplibre.home",
            ],
            run.appels[0],
        )
        self.assertIn("« Allow only while using the app »", essai.lignes[0])

    def surveillance(
        self,
        veille,
        devant=lambda _t: False,
        premier_plan=False,
        processus=lambda _t: "S/FGS",
    ):
        horloge = Horloge()
        essai = self.s.Essai(
            mock.Mock(),
            mock.Mock(),
            4,
            "0123456789ABCDEF",
            run=telephone(horloge, veille, devant, processus=processus),
            sleep=horloge.dormir,
            clock=horloge,
        )
        return self.s.Surveillance(essai, premier_plan), horloge

    def test_m1_clock_waits_for_the_screen_off(self):
        surveillance, horloge = self.surveillance(
            lambda t: "Awake" if t < 7 else "Asleep"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            surveillance.attendre()
        self.assertEqual(7.0, horloge.t)
        surveillance, horloge = self.surveillance(lambda _t: "Awake")
        with (
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(self.s.Refus) as e,
        ):
            surveillance.attendre()
        self.assertEqual(self.s.M1_ATTENTE_ETAT, horloge.t)
        self.assertIn("(screen: Awake, app process: S/FGS)", str(e.exception))
        self.assertIn("press Home, then the power button", str(e.exception))
        surveillance, _h = self.surveillance(lambda _t: "Asleep", lambda _t: True)
        with (
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(self.s.Refus) as e,
        ):
            surveillance.attendre()
        self.assertIn("press Home", str(e.exception))

    def test_m1_clock_waits_for_home_not_only_the_power_button(self):
        """Le bouton d'alimentation seul laisse l'app devant, TOP_SLEEPING
        sous l'écran éteint : l'horloge attend qu'Accueil l'en sorte."""
        surveillance, horloge = self.surveillance(
            lambda _t: "Asleep", processus=lambda t: "A/TPSL" if t < 9 else "S/FGS"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            surveillance.attendre()
        self.assertEqual(9.0, horloge.t)
        surveillance, _h = self.surveillance(
            lambda _t: "Asleep", processus=lambda _t: "A/TPSL"
        )
        with (
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(self.s.Refus) as e,
        ):
            surveillance.attendre()
        self.assertIn("(screen: Asleep, app process: A/TPSL)", str(e.exception))
        self.assertIn("press Home, then the power button", str(e.exception))

    def test_calibration_waits_for_the_app_in_the_foreground(self):
        surveillance, horloge = self.surveillance(
            lambda _t: "Awake", lambda t: t >= 3, premier_plan=True
        )
        with contextlib.redirect_stdout(io.StringIO()):
            surveillance.attendre()
        self.assertEqual(3.0, horloge.t)

    def test_sampler_checks_the_phone_every_ten_seconds(self):
        surveillance, horloge = self.surveillance(lambda _t: "Asleep")
        essai = surveillance.essai
        essai.pair = FauxPairM1(horloge)
        with mock.patch.object(self.s, "age_session", return_value=3.0):
            ech = self.s.Echantillonneur(essai, 60, surveillance=surveillance)
            ech.run()
        self.assertEqual(
            [0, 10, 20, 30, 40, 50, 60], [r[0] for r in surveillance.releves]
        )
        self.assertIsNone(surveillance.violation)
        self.assertEqual(61, len(ech.releves))
        surveillance, horloge = self.surveillance(
            lambda t: "Asleep" if t < 25 else "Awake"
        )
        surveillance.essai.pair = FauxPairM1(horloge)
        with mock.patch.object(self.s, "age_session", return_value=3.0):
            ech = self.s.Echantillonneur(
                surveillance.essai, 60, surveillance=surveillance
            )
            ech.run()
        self.assertEqual(
            "run not in background: screen turned on at t=30 s (Awake)",
            surveillance.violation,
        )
        self.assertEqual(31, len(ech.releves))

    def test_wait_stops_early_when_interrupted(self):
        horloge = Horloge()
        essai = self.essai_invite([], [], horloge)
        with contextlib.redirect_stdout(io.StringIO()):
            essai.patienter(60, "minute 1", lambda: horloge.t >= 12)
        self.assertEqual(12.0, horloge.t)

    def essai_m1(
        self,
        veille,
        devant=lambda _t: False,
        niveau=0.2,
        processus=lambda _t: "S/FGS",
        pings=True,
        reponse=0.0,
    ):
        """Un Essai de m1 sur une horloge de papier : le pair FauxPairM1,
        logcat qui donne 600 s de lignes `stats` et, avec `pings`, de
        `ping`, le téléphone `telephone(veille, devant, processus)` ; une
        question reçoit « y » après `reponse` secondes, une consigne
        Entrée."""
        horloge = Horloge()
        logcat = mock.Mock()
        logcat.evenements.return_value = [
            self.stats(k * 10000, k * 500, 0.1 * k, hote=10.0 + k * 10)
            for k in range(61)
        ] + [
            {"kind": "ping", "t": k * 30000, "hote": 10.0 + k * 30}
            for k in range(21 if pings else 0)
        ]

        def ask(invite):
            if not invite.startswith("\a???"):
                return ""
            horloge.dormir(reponse)
            return "y"

        return self.s.Essai(
            FauxPairM1(horloge, niveau),
            logcat,
            4,
            "0123456789ABCDEF",
            run=telephone(horloge, veille, devant, processus=processus),
            ask=ask,
            vider=lambda: None,
            sleep=horloge.dormir,
            clock=horloge,
        )

    def jouer_m1(self, essai, premier_plan=False):
        """mesure_m1 sur 600 s, l'échantillonneur tournant d'un trait dans
        le fil de l'essai avant les questions, l'âge de la session à 5 s :
        les conditions de m1 puis celles de m2, ses deux blocs mis bout à
        bout. `self.arrets` compte les appels à
        `Echantillonneur.arreter`."""
        Ech = self.s.Echantillonneur
        self.arrets = 0
        arreter = Ech.arreter

        def compter(ech):
            self.arrets += 1
            arreter(ech)

        with (
            mock.patch.object(Ech, "start", lambda ech: ech.run()),
            mock.patch.object(Ech, "join", lambda ech, timeout=None: None),
            mock.patch.object(Ech, "arreter", compter),
            mock.patch.object(self.s, "age_session", return_value=5.0),
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            try:
                blocs = self.s.mesure_m1(essai, 600, premier_plan)
                self.assertEqual(["m1", "m2"], [m for m, _c in blocs])
                return [c for _m, conditions in blocs for c in conditions]
            finally:
                self.sortie = sortie.getvalue()

    def test_m1_passes_in_the_background_with_the_phone_checked(self):
        essai = self.essai_m1(lambda t: "Awake" if t < 4 else "Asleep")
        conditions = self.jouer_m1(essai)
        self.assertTrue(self.s.tenu(conditions), conditions)
        self.assertEqual([], essai.notes)
        self.assertIn("waiting up to 120 s for the screen off", self.sortie)
        etats = essai.brut["phone_state"]
        self.assertEqual(61 + 3, len(etats))
        self.assertEqual(
            {("Asleep", False, "S/FGS")},
            {(e["wakefulness"], e["foreground"], e["process"]) for e in etats},
        )
        self.assertFalse(essai.brut["foreground"])
        self.assertEqual(0, self.arrets)
        self.assertIn(
            "tone heard at minute 1, screen off", [n for n, _o, _d in conditions]
        )

    def test_m1_refuses_when_the_screen_turns_on(self):
        essai = self.essai_m1(lambda t: "Asleep" if 2 <= t < 200 else "Awake")
        with self.assertRaises(self.s.Refus) as e:
            self.jouer_m1(essai)
        self.assertEqual(
            "run not in background: screen turned on at t=200 s (Awake)",
            str(e.exception),
        )
        self.assertEqual("Awake", essai.brut["phone_state"][-1]["wakefulness"])
        self.assertTrue(
            any(ligne.split()[:2] == ["t", "(s)"] for ligne in essai.lignes)
        )
        self.assertEqual(1, self.arrets)

    def test_m1_refuses_when_the_app_comes_back(self):
        essai = self.essai_m1(
            lambda t: "Awake" if t < 2 else "Asleep", lambda t: t >= 300
        )
        with self.assertRaises(self.s.Refus) as e:
            self.jouer_m1(essai)
        self.assertIn("app came to the foreground", str(e.exception))

    def test_m1_refuses_when_the_app_process_comes_to_the_top(self):
        """Écran éteint, aucune activité n'est reprise : seul l'état du
        processus montre l'app revenue devant."""
        essai = self.essai_m1(
            lambda t: "Awake" if t < 2 else "Asleep",
            processus=lambda t: "A/TPSL" if t >= 300 else "S/FGS",
        )
        with self.assertRaises(self.s.Refus) as e:
            self.jouer_m1(essai)
        self.assertEqual(
            "run not in background: app came to the foreground at t=300 s"
            " (process A/TPSL)",
            str(e.exception),
        )
        self.assertEqual(1, self.arrets)

    def test_m1_ignores_the_phone_after_the_measured_run(self):
        """L'utilisateur met 30 s à répondre et rallume l'écran passé la
        fin, avant sa dernière réponse : les questions venues après 600 s
        ne relisent plus le téléphone, et la fin ne le relit pas."""
        essai = self.essai_m1(
            lambda t: "Asleep" if 2 <= t < 610 else "Awake", reponse=30.0
        )
        conditions = self.jouer_m1(essai)
        self.assertTrue(self.s.tenu(conditions), conditions)
        self.assertEqual(600, max(e["t"] for e in essai.brut["phone_state"]))
        self.assertEqual(0, self.arrets)

    def test_m1_hints_at_the_source_when_only_the_voice_fails(self):
        essai = self.essai_m1(lambda t: "Awake" if t < 2 else "Asleep", niveau=0.001)
        conditions = self.jouer_m1(essai)
        self.assertEqual(
            [self.s.nom_rms()], [n for n, ok, _d in conditions if ok is False]
        )
        self.assertEqual(
            ["no voice detected: check the sound source (see the instruction)"],
            essai.notes,
        )

    def test_m1_voice_hint_ignores_the_m2_conditions(self):
        essai = self.essai_m1(
            lambda t: "Awake" if t < 2 else "Asleep", niveau=0.001, pings=False
        )
        conditions = self.jouer_m1(essai)
        echecs = [n for n, ok, _d in conditions if ok is False]
        self.assertEqual(2, len(echecs))
        self.assertEqual(self.s.nom_rms(), echecs[0])
        self.assertIn("pings", echecs[1])
        self.assertEqual(
            ["no voice detected: check the sound source (see the instruction)"],
            essai.notes,
        )

    def test_calibration_run_needs_the_screen_on(self):
        essai = self.essai_m1(lambda _t: "Awake", lambda _t: True)
        conditions = self.jouer_m1(essai, premier_plan=True)
        self.assertTrue(self.s.tenu(conditions))
        self.assertIn(
            "tone heard at minute 1, screen on", [n for n, _o, _d in conditions]
        )
        self.assertTrue(essai.brut["foreground"])
        essai = self.essai_m1(
            lambda t: "Awake" if t < 300 else "Asleep", lambda _t: True
        )
        with self.assertRaises(self.s.Refus) as e:
            self.jouer_m1(essai, premier_plan=True)
        self.assertIn(
            "calibration run not in foreground: screen turned off", str(e.exception)
        )

    def test_m1_instruction_names_the_voice_and_the_phone_steps(self):
        consigne = self.s.consigne_m1()
        for morceau in (
            "continuous VOICE",
            "30 cm from the bottom of the phone",
            "the phone's own 440 Hz tone do not count",
            "Home, power button, then DO NOT touch the phone until the end;"
            " answer the questions here",
        ):
            with self.subTest(morceau=morceau):
                self.assertIn(morceau, consigne)
        self.assertIn("keep the screen ON", self.s.consigne_m1(True))

    def lancer(self, argv, blocs=None):
        """main(argv) sur un banc de papier, où `jouer` rend `blocs`, par
        défaut une condition tenue de la mesure demandée : (code de
        sortie, arguments reçus par `jouer`)."""
        appels = []

        def jouer(_essai, *args):
            appels.append(args)
            return blocs if blocs is not None else [(args[0], [("x", True, "y")])]

        with (
            mock.patch.object(self.s, "ouvrir", return_value=(mock.Mock(), 4)),
            mock.patch.object(self.s, "Logcat"),
            mock.patch.object(self.s, "jouer", jouer),
        ):
            code = self.s.main(["--serial", "0123456789ABCDEF", *argv])
        return code, appels

    def test_foreground_run_is_labelled_calibration_not_gate(self):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code, appels = self.lancer(["--foreground", "--minutes", "2"])
        self.assertEqual(0, code)
        self.assertEqual([("m1", 2.0, True)], appels)
        lignes = sortie.getvalue().splitlines()
        self.assertNotIn("GATE)", lignes[0])
        self.assertIn(
            "(calibration run, information only: not the GATE verdict)", lignes[0]
        )
        self.assertEqual(
            "m1: pass (calibration run, information only: not the GATE verdict)",
            lignes[-1],
        )
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            self.lancer([])
        self.assertIn("m1 (GATE)", sortie.getvalue().splitlines()[0])

    def test_foreground_applies_to_m1_and_m2_only(self):
        with (
            mock.patch("sys.stderr", io.StringIO()),
            self.assertRaises(SystemExit) as fin,
        ):
            self.s.main(
                ["--serial", "0123456789ABCDEF", "--measure", "m3", "--foreground"]
            )
        self.assertEqual(2, fin.exception.code)

    def test_m2_bounds_the_ping_gap_and_the_session_age(self):
        pings = [self.stats(0, 0)] + [
            {"kind": "ping", "t": t * 30000} for t in range(5)
        ]
        verdict = self.s.verdict_m2
        self.assertTrue(self.s.tenu(verdict(pings, [3.0, 31.0, 45.0], 600)))
        tard = pings + [{"kind": "ping", "t": 156000}]
        self.assertFalse(self.s.tenu(verdict(tard, [3.0], 600)))
        self.assertFalse(self.s.tenu(verdict(pings, [3.0, 46.0], 600)))
        self.assertFalse(self.s.tenu(verdict(pings, [3.0, None], 600)))

    def test_m2_without_any_poll_leaves_the_age_not_measured(self):
        pings = [self.stats(0, 0)] + [
            {"kind": "ping", "t": t * 30000} for t in range(21)
        ]
        _ping, age = self.s.verdict_m2(pings, [], 600)
        self.assertIsNone(age[1])
        self.assertEqual("not measured (no poll of the session age)", age[2])
        _ping, absente = self.s.verdict_m2(pings, [None, None], 600)
        self.assertFalse(absente[1])

    def test_non_gate_miss_is_marked_above_not_fail(self):
        manque = ("max gap between pings <= 35 s", False, "3 pings, max gap 41.0 s")
        self.assertEqual(
            "- ABOVE max gap between pings <= 35 s: 3 pings, max gap 41.0 s"
            " — above target (info)",
            self.s.ligne_condition(manque, porte=False),
        )
        self.assertEqual(
            "- FAIL max gap between pings <= 35 s: 3 pings, max gap 41.0 s",
            self.s.ligne_condition(manque),
        )
        tenue = ("x", True, "y")
        self.assertEqual("- PASS x: y", self.s.ligne_condition(tenue, porte=False))
        self.assertEqual(
            "- info x: y", self.s.ligne_condition(("x", None, "y"), porte=False)
        )

    def test_main_exits_0_when_a_non_gate_measure_only_misses_targets(self):
        manque = [("phone first_audio - activity_create < 4 s", False, "4.10 s")]
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code, _appels = self.lancer(["--measure", "m5"], [("m5", manque)])
        self.assertEqual(0, code)
        lignes = sortie.getvalue().splitlines()
        self.assertIn(
            "- ABOVE phone first_audio - activity_create < 4 s: 4.10 s"
            " — above target (info)",
            lignes,
        )
        self.assertNotIn("FAIL", sortie.getvalue())
        self.assertEqual("m5: above target (info)", lignes[-1])

    def test_main_keeps_fail_and_exit_1_for_a_gate(self):
        manque = [("peer calls phone: peer inbound >= 800 in 20 s", False, "+799")]
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code, _appels = self.lancer(["--measure", "m7"], [("m7", manque)])
        self.assertEqual(1, code)
        lignes = sortie.getvalue().splitlines()
        self.assertIn(
            "- FAIL peer calls phone: peer inbound >= 800 in 20 s: +799", lignes
        )
        self.assertEqual("m7: fail", lignes[-1])

    def test_main_judges_m1_as_a_gate_and_m2_as_information(self):
        m2_manque = [("max gap between pings <= 35 s", False, "2 pings")]
        blocs = [("m1", [("x", True, "y")]), ("m2", m2_manque)]
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code, _appels = self.lancer([], blocs)
        self.assertEqual(0, code)
        lignes = sortie.getvalue().splitlines()
        self.assertEqual(["m1: pass", "m2: above target (info)"], lignes[-2:])
        blocs = [("m1", [("x", False, "y")]), ("m2", [("z", True, "w")])]
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code, _appels = self.lancer([], blocs)
        self.assertEqual(1, code)
        self.assertEqual(["m1: fail", "m2: pass"], sortie.getvalue().splitlines()[-2:])

    def test_m2_ignores_pings_after_the_measured_span(self):
        evenements = [self.stats(0, 0)] + [
            {"kind": "ping", "t": t * 30000} for t in range(21)
        ]
        apres = evenements + [{"kind": "ping", "t": 660000}]
        conditions = self.s.verdict_m2(apres, [3.0], 600)
        self.assertTrue(self.s.tenu(conditions))
        self.assertIn("21 pings, max gap 30.0 s", conditions[0][2])

    def test_m3_route_needs_level_silence_and_device(self):
        silence = [0.0] * 9 + [0.3]
        ok = self.s.verdict_m3_route("speaker", True, [0.01, 0.2], silence, "speaker")
        self.assertTrue(self.s.tenu(ok))
        self.assertEqual("50% of 2", ok[1][2])
        self.assertEqual("90% of 10", ok[2][2])
        bruit = self.s.verdict_m3_route("speaker", True, [0.2], [0.03, 0.04], "speaker")
        self.assertFalse(self.s.tenu(bruit))
        ailleurs = self.s.verdict_m3_route("bluetooth", True, [0.2], [0.0], "earpiece")
        self.assertFalse(self.s.tenu(ailleurs))
        ble = self.s.verdict_m3_route("wired", True, [0.2], [0.0], "ble_headset")
        self.assertFalse(self.s.tenu(ble))
        inconnu = self.s.verdict_m3_route("wired", True, [0.2], [0.0], None)
        self.assertTrue(self.s.tenu(inconnu))
        self.assertIsNone(inconnu[-1][1])
        self.assertIn("by hand", inconnu[-1][2])
        vide = self.s.verdict_m3_route("speaker", True, [], [], "speaker")
        self.assertFalse(self.s.tenu(vide))

    def test_m3_judges_shares_of_samples_not_peak_or_median(self):
        pointe = self.s.verdict_m3_route(
            "speaker", True, [0.2, 0.01, 0.01], [0.0], "speaker"
        )
        self.assertFalse(self.s.tenu(pointe))
        self.assertEqual("33% of 3", pointe[1][2])
        souffle = self.s.verdict_m3_route(
            "speaker", True, [0.2], [0.0] * 8 + [0.03] * 2, "speaker"
        )
        self.assertFalse(self.s.tenu(souffle))
        self.assertEqual("80% of 10", souffle[2][2])

    def test_m3_route_compares_the_telecom_route_first(self):
        ok = self.s.verdict_m3_route(
            "earpiece", True, [0.2], [0.0], None, ("EARPIECE", "EARPIECE")
        )
        self.assertTrue(self.s.tenu(ok))
        self.assertEqual("EARPIECE, EARPIECE", ok[-1][2])
        vole = self.s.verdict_m3_route(
            "earpiece", True, [0.2], [0.0], "earpiece", ("EARPIECE", "BLUETOOTH")
        )
        self.assertFalse(vole[-1][1])
        self.assertEqual(
            "EARPIECE, BLUETOOTH; a Bluetooth headset took the call audio back",
            vole[-1][2],
        )
        casque = self.s.verdict_m3_route(
            "speaker", True, [0.2], [0.0], "bt_sco", (None, None)
        )
        self.assertEqual(
            (False, "bt_sco; a Bluetooth headset took the call audio back"),
            casque[-1][1:],
        )
        pris = self.s.verdict_m3_route(
            "bluetooth", True, [0.2], [0.0], None, ("BLUETOOTH", "BLUETOOTH")
        )
        self.assertEqual((True, "BLUETOOTH, BLUETOOTH"), pris[-1][1:])
        partiel = self.s.verdict_m3_route(
            "wired", True, [0.2], [0.0], None, (None, "WIRED_HEADSET")
        )
        self.assertTrue(partiel[-1][1])
        self.assertEqual("not read, WIRED_HEADSET", partiel[-1][2])
        audio = self.s.verdict_m3_route(
            "bluetooth", True, [0.2], [0.0], "bt_sco", (None, None)
        )
        self.assertTrue(audio[-1][1])
        self.assertEqual("bt_sco", audio[-1][2])
        rien = self.s.verdict_m3_route("speaker", True, [0.2], [0.0], None, (None,))
        self.assertIsNone(rien[-1][1])
        self.assertIn("by hand", rien[-1][2])

    def test_telecom_route_reads_the_route_state_machine(self):
        texte = (
            "CallsManager:\n"
            "  mCallAudioManager:\n"
            "    CallAudioModeStateMachine:\n"
            "      Current state: CallFocus\n"
            "    CallAudioRouteStateMachine:\n"
            "      Current state: ActiveBluetoothRoute\n"
            "      Pending messages:\n"
            "    BluetoothRouteManager:\n"
            "      Current state: AudioConnected\n"
        )
        self.assertEqual("BLUETOOTH", self.s.route_telecom(texte))
        for etat, route in (
            ("ActiveEarpieceRoute", "EARPIECE"),
            ("ActiveHeadsetRoute", "WIRED_HEADSET"),
            ("ActiveSpeakerRoute", "SPEAKER"),
            ("RingingBluetoothRoute", "BLUETOOTH"),
            ("QuiescentSpeakerRoute", None),
        ):
            with self.subTest(etat=etat):
                self.assertEqual(
                    route,
                    self.s.route_telecom(
                        f"  CallAudioRouteStateMachine:\n    Current state: {etat}\n"
                    ),
                )
        self.assertIsNone(self.s.route_telecom("nothing here"))
        self.assertIsNone(self.s.route_telecom(None))
        # Android 11 et 12 : CallAudioManager n'écrit que les messages en
        # attente de la machine, sans son état.
        self.assertIsNone(
            self.s.route_telecom(
                "  CallAudioRouteStateMachine pending messages:\n"
                "    Looper (CallAudioRouteStateMachine, tid 42) {1a2b3c}\n"
                "      (Total messages: 0, polling=true, quitting=false)\n"
            )
        )

    def test_audio_state_reads_the_last_route_and_its_mask(self):
        avant = (
            "[AudioState isMuted: false, route: SPEAKER, supportedRouteMask:"
            " EARPIECE, SPEAKER, activeBluetoothDevice: [null],"
            " supportedBluetoothDevices: []]"
        )
        apres = (
            "[AudioState isMuted: false, route: BLUETOOTH, supportedRouteMask:"
            " EARPIECE, BLUETOOTH, SPEAKER, activeBluetoothDevice:"
            " [00:00:5E:00:53:02], supportedBluetoothDevices: [00:00:5E:00:53:02]]"
        )
        texte = f"changing from {avant} to {apres}\n"
        self.assertEqual(
            ("BLUETOOTH", ("EARPIECE", "BLUETOOTH", "SPEAKER")),
            self.s.lire_etat_audio(texte),
        )
        ancien = (
            "[AudioState isMuted: true, route: WIRED_HEADSET,"
            " supportedRouteMask: WIRED_HEADSET, SPEAKER]"
        )
        self.assertEqual(
            ("WIRED_HEADSET", ("WIRED_HEADSET", "SPEAKER")),
            self.s.lire_etat_audio(ancien),
        )
        self.assertIsNone(self.s.lire_etat_audio("nothing here"))

    def test_app_audio_state_line_of_logcat_parses(self):
        ligne = (
            "1797601000.123  4242  4242 I TelecomFramework: SpikeConnectionService:"
            " onAudioStateChanged TC@9_1 [AudioState isMuted: false, route: SPEAKER,"
            " supportedRouteMask: EARPIECE, SPEAKER, activeBluetoothDevice: [null],"
            " supportedBluetoothDevices: []]: (CS.cASC)@E-AB"
        )
        self.assertEqual(
            ("SPEAKER", ("EARPIECE", "SPEAKER")), self.s.etat_audio_app(ligne)
        )
        autre = ligne.replace("SpikeConnectionService", "OtherConnectionService")
        self.assertIsNone(self.s.etat_audio_app(autre))
        self.assertIsNone(self.s.etat_audio_app("I TelecomFramework: hello"))

    def test_logcat_keeps_the_last_app_audio_state(self):
        logcat = self.s.Logcat("0123456789ABCDEF")
        self.assertIn("TelecomFramework:I", logcat.argv())
        self.assertIsNone(logcat.etat_audio())

        def etat(route):
            return (
                "I TelecomFramework: SpikeConnectionService: onAudioStateChanged"
                f" TC@9_1 [AudioState isMuted: false, route: {route},"
                " supportedRouteMask: EARPIECE, SPEAKER, activeBluetoothDevice:"
                " [null], supportedBluetoothDevices: []]\n"
            )

        logcat._processus = mock.Mock(
            stdout=[
                etat("EARPIECE"),
                'I SpikeCall: [spike] {"kind":"audio_state","route":"speaker"}\n',
                etat("SPEAKER"),
            ]
        )
        logcat._lire()
        self.assertEqual(("SPEAKER", ("EARPIECE", "SPEAKER")), logcat.etat_audio())
        self.assertEqual(["audio_state"], [e["kind"] for e in logcat.evenements()])

    def test_sdk_version_reads_getprop(self):
        self.assertEqual(30, self.s.version_sdk("30\n"))
        self.assertIsNone(self.s.version_sdk(""))
        self.assertIsNone(self.s.version_sdk("error: device offline"))

    def essai_m3(
        self,
        masque,
        sdk="30",
        suivre=None,
        telecom=True,
        logcat=None,
        reprise=None,
        eteindre=1,
        allumer=True,
        non=(),
        retard=0,
        haut_parleur=None,
        journal=True,
        micro=0.1,
        sans_effet=(),
    ):
        """Un Essai de m3 : le pair de m1, `getprop` qui donne la version
        `sdk`, et le téléphone dont la route courante se lit à deux
        sources. Le logcat de l'app (`logcat`, à défaut un faux) rend la
        route courante et les routes offertes, d'abord `masque`, ou rien
        quand `masque` est vide. `dumpsys telecom` porte l'état de
        CallAudioRouteStateMachine quand `telecom` est vrai, sous la forme
        d'Android 13 et plus, sans CallAudioState. Appuyer sur le bouton
        d'une route la rend courante, sauf quand `suivre` la mène ailleurs
        (route demandée -> route prise), `retard` secondes d'horloge après
        l'Entrée de la consigne ; la consigne de silence la change
        encore selon `reprise`, comme un casque Bluetooth qui reprend
        l'appel. Une route BLUETOOTH prise s'ajoute aux routes offertes. Le
        casque Bluetooth quitte les routes offertes à la `eteindre`-ième
        demande de l'éteindre et aux suivantes (None : jamais), et y entre
        à la consigne de le connecter quand `allumer` est vrai. Chaque
        question reçoit oui, sauf celles qui contiennent un texte de
        `non` ; `self.invites` les garde toutes, `self.appels` les
        commandes adb. Les lignes `[spike]` du téléphone : une `stats`
        toutes les 10 s, le micro au RMS `micro` constant ; quand
        `journal` est vrai, à chaque route nouvelle, une `speakerphone` dont
        le drapeau vaut `haut_parleur[route]`, à défaut vrai pour SPEAKER
        seul, suivie, pour une route de `sans_effet`, d'une seconde au même
        drapeau écrite `ineffective`, et une `sco` connected pour
        BLUETOOTH."""
        horloge = Horloge()
        haut_parleur = haut_parleur or {}
        journal_tel = []
        annoncee = {"route": None}
        suivre = suivre or {}
        reprise = reprise or {}
        courante = {"route": "SPEAKER"}
        bascule = {}
        offertes = list(masque)
        arrets = {"n": 0}
        etats = {
            "EARPIECE": "Earpiece",
            "SPEAKER": "Speaker",
            "WIRED_HEADSET": "Headset",
            "BLUETOOTH": "Bluetooth",
        }
        self.invites = []
        self.appels = []

        def prendre(route):
            courante["route"] = route
            if route == "BLUETOOTH" and route not in offertes:
                offertes.append(route)
            if journal and route != annoncee["route"]:
                annoncee["route"] = route
                journal_tel.append(
                    {
                        "kind": "speakerphone",
                        "on": haut_parleur.get(route, route == "SPEAKER"),
                        "route": route.lower(),
                        "by": "telecom",
                        "hote": horloge.t,
                    }
                )
                if route in sans_effet:
                    journal_tel.append({**journal_tel[-1], "by": "ineffective"})
                if route == "BLUETOOTH":
                    journal_tel.append(
                        {"kind": "sco", "state": "connected", "hote": horloge.t}
                    )

        def evenements(depuis=None):
            """Les lignes reçues jusqu'à l'heure de `horloge`, `stats`
            comprises, depuis `depuis`."""
            actuelle()
            stats = [
                {
                    "kind": "stats",
                    "t": k * 10000,
                    "in": 500 * k,
                    "inE": 0.0,
                    "srcLevel": micro,
                    "srcE": micro**2 * 10 * k,
                    "hote": 10.0 * k,
                }
                for k in range(int(horloge.t // 10) + 1)
            ]
            return sorted(
                (
                    e
                    for e in journal_tel + stats
                    if depuis is None or e["hote"] >= depuis
                ),
                key=lambda e: e["hote"],
            )

        def actuelle():
            """La route courante, la bascule d'un bouton appliquée dès que
            son instant est passé."""
            if bascule and horloge.t >= bascule["t"]:
                prendre(bascule.pop("route"))
                bascule.clear()
            return courante["route"]

        def ask(invite):
            self.invites.append(invite)
            actuelle()
            for nom, route in self.s.ROUTES_TELECOM.items():
                if f"Press the {nom} button" in invite:
                    bascule.update(t=horloge.t + retard, route=suivre.get(route, route))
                    actuelle()
            if "stay silent" in invite:
                prendre(reprise.get(courante["route"], courante["route"]))
            if "Switch OFF any Bluetooth" in invite or "switch it off" in invite:
                arrets["n"] += 1
                if eteindre is not None and arrets["n"] >= eteindre:
                    if "BLUETOOTH" in offertes:
                        offertes.remove("BLUETOOTH")
                    if courante["route"] == "BLUETOOTH":
                        prendre("EARPIECE")
            if "connect it for calls" in invite and allumer:
                if "BLUETOOTH" not in offertes:
                    offertes.append("BLUETOOTH")
            if not invite.startswith("\a???"):
                return ""
            return "n" if any(n in invite for n in non) else "y"

        def run(argv, **_kw):
            self.appels.append(argv)
            sortie = ""
            if argv[-2:] == ["dumpsys", "telecom"] and telecom:
                sortie = (
                    "    CallAudioRouteStateMachine:\n"
                    f"      Current state: Active{etats[actuelle()]}Route\n"
                    "      Pending messages:\n"
                )
            elif "getprop" in argv:
                sortie = sdk + "\n"
            return subprocess.CompletedProcess(argv, 0, stdout=sortie, stderr="")

        if logcat is None:
            logcat = mock.Mock()
            logcat.etat_audio.side_effect = lambda: (
                (actuelle(), tuple(offertes)) if masque else None
            )
        logcat.evenements.side_effect = evenements
        prendre(courante["route"])
        return self.s.Essai(
            FauxPairM1(horloge),
            logcat,
            4,
            "0123456789ABCDEF",
            run=run,
            ask=ask,
            vider=lambda: None,
            sleep=horloge.dormir,
            clock=horloge,
        )

    def jouer_m3(self, essai):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            conditions = self.s.mesure_m3(essai)
        self.sortie = sortie.getvalue()
        return conditions

    def routes_m3(self, conditions):
        """Les conditions de la route prise, une par route jouée."""
        return [c for c in conditions if "Telecom route" in c[0]]

    def test_m3_skips_routes_the_phone_does_not_offer(self):
        essai = self.essai_m3(
            ("EARPIECE", "SPEAKER"), non=("Do you have a Bluetooth headset",)
        )
        conditions = self.jouer_m3(essai)
        self.assertIn(
            "wired: not offered by the phone (no wired headset connected), skipped",
            self.sortie,
        )
        self.assertIn("bluetooth: no headset to test, skipped", self.sortie)
        self.assertFalse(any("connect it for calls" in i for i in self.invites))
        questions = [i for i in self.invites if "want to test" in i]
        self.assertEqual(2, len(questions))
        self.assertIn(
            "Do you want to test the earpiece route (the phone's built-in earpiece"
            " at the top of the screen, phone held against the ear)?",
            questions[0],
        )
        self.assertIn("loudspeaker", questions[1])
        self.assertFalse(any("Do you own" in i for i in self.invites))
        self.assertEqual(10, len(conditions))
        self.assertEqual([True, True], [c[1] for c in self.routes_m3(conditions)])

    def test_m3_gives_one_instruction_per_route(self):
        masque = ("EARPIECE", "WIRED_HEADSET", "BLUETOOTH", "SPEAKER")
        self.jouer_m3(self.essai_m3(masque))
        self.assertIn("stop the voice source used for m1", self.sortie.splitlines()[0])
        parole = [i for i in self.invites if "count aloud" in i]
        self.assertEqual(4, len(parole))
        self.assertIn(
            "Hold the phone to your ear now; then press Enter and count aloud"
            " without stopping for 5 s",
            parole[0],
        )
        self.assertIn("on the table about 50 cm from you now; then press", parole[1])
        self.assertIn("2 m away and cover its microphone now; then press", parole[2])
        self.assertIn("count aloud into the headset microphone", parole[3])
        self.assertNotIn("cover", parole[3])
        for consigne in parole:
            with self.subTest(consigne=consigne):
                self.assertLess(consigne.index(" now; "), consigne.index("press Enter"))
                self.assertNotIn("after Enter", consigne)
        silences = [i for i in self.invites if "stay silent" in i]
        self.assertEqual(4, len(silences))
        for silence in silences:
            self.assertIn("the peer's tone keeps playing", silence)
        self.assertFalse(any("Hold the phone 2 m" in i for i in self.invites))

    def test_m3_fails_a_route_telecom_did_not_take(self):
        masque = ("EARPIECE", "BLUETOOTH", "SPEAKER")
        essai = self.essai_m3(masque, suivre={"EARPIECE": "BLUETOOTH"})
        routes = self.routes_m3(self.jouer_m3(essai))
        self.assertEqual(
            (
                "earpiece: Telecom route EARPIECE after the button and after the"
                " silence",
                False,
                "BLUETOOTH (t=5.0 s), BLUETOOTH (t=15.0 s); a Bluetooth headset took"
                " the call audio back",
            ),
            routes[0],
        )
        self.assertEqual([False, True, True], [r[1] for r in routes])
        self.assertIn("earpiece: Telecom route BLUETOOTH", self.sortie)
        self.assertNotIn("BLUETOOTH_CONNECT", self.sortie)

    def test_m3_fails_a_route_bluetooth_retakes_during_the_silence(self):
        masque = ("EARPIECE", "BLUETOOTH", "SPEAKER")
        essai = self.essai_m3(masque, telecom=False, reprise={"EARPIECE": "BLUETOOTH"})
        routes = self.routes_m3(self.jouer_m3(essai))
        self.assertEqual(
            (
                False,
                "EARPIECE (t=0.0 s), BLUETOOTH (t=10.0 s); a Bluetooth headset took"
                " the call audio back",
            ),
            routes[0][1:],
        )
        self.assertEqual([False, True, True], [r[1] for r in routes])
        self.assertIn("earpiece: Telecom route EARPIECE", self.sortie)

    def test_m3_reads_dumpsys_telecom_from_android_13_only(self):
        masque = ("EARPIECE", "SPEAKER")
        figee = mock.Mock()
        figee.etat_audio.return_value = ("SPEAKER", masque)
        self.jouer_m3(self.essai_m3(masque, "30", logcat=figee))
        self.assertNotIn(["dumpsys", "telecom"], [a[-2:] for a in self.appels])
        routes = self.routes_m3(
            self.jouer_m3(self.essai_m3(masque, "33", logcat=figee))
        )
        self.assertIn(["dumpsys", "telecom"], [a[-2:] for a in self.appels])
        self.assertEqual([True, True], [r[1] for r in routes])
        self.assertEqual("EARPIECE (t=0.0 s), EARPIECE (t=10.0 s)", routes[0][2])

    def test_m3_waits_for_the_route_after_an_early_enter(self):
        masque = ("EARPIECE", "SPEAKER")
        essai = self.essai_m3(
            masque, "33", retard=1, non=("Do you have a Bluetooth headset",)
        )
        routes = self.routes_m3(self.jouer_m3(essai))
        self.assertEqual([True, True], [r[1] for r in routes])
        self.assertIn(
            "waiting until Telecom takes the SPEAKER route (about 5 s);"
            " typing now is ignored",
            self.sortie.splitlines(),
        )
        self.assertIn("speaker: Telecom route SPEAKER, offered:", self.sortie)
        haut_parleur = [r for r in essai.brut["routes"] if r["route"] == "speaker"]
        self.assertEqual(
            [("button", "EARPIECE"), ("wait", "EARPIECE"), ("wait", "SPEAKER")],
            [(r["moment"], r["telecom"]) for r in haut_parleur[:3]],
        )
        self.assertEqual(1.0, haut_parleur[2]["t"] - haut_parleur[1]["t"])
        self.assertEqual(
            ("silence", "SPEAKER", ["EARPIECE", "SPEAKER"]),
            (
                haut_parleur[3]["moment"],
                haut_parleur[3]["telecom"],
                haut_parleur[3]["offered"],
            ),
        )
        self.assertIn(f"SPEAKER (t={haut_parleur[2]['t']:.1f} s)", routes[1][2])
        self.assertNotIn("was the button pressed", routes[1][2])

    def test_m3_fails_a_route_still_elsewhere_after_the_wait(self):
        masque = ("EARPIECE", "SPEAKER")
        essai = self.essai_m3(
            masque,
            "33",
            suivre={"SPEAKER": "EARPIECE"},
            non=("Do you have a Bluetooth headset",),
        )
        routes = self.routes_m3(self.jouer_m3(essai))
        self.assertEqual([True, False], [r[1] for r in routes])
        self.assertTrue(
            routes[1][2].endswith(
                "; route still EARPIECE after 5 s: was the button pressed?"
            ),
            routes[1][2],
        )
        attente = [r for r in essai.brut["routes"] if r["moment"] == "wait"]
        self.assertEqual(self.s.M3_ATTENTE_ROUTE, attente[-1]["t"] - attente[0]["t"])
        self.assertEqual({"EARPIECE"}, {r["telecom"] for r in attente})
        self.assertEqual(1, self.sortie.count("waiting until Telecom takes"))

    def test_m3_reads_an_immediate_route_without_waiting(self):
        masque = ("EARPIECE", "SPEAKER")
        essai = self.essai_m3(masque, "33", non=("Do you have a Bluetooth headset",))
        routes = self.routes_m3(self.jouer_m3(essai))
        self.assertEqual([True, True], [r[1] for r in routes])
        self.assertNotIn("Telecom takes", self.sortie)
        self.assertEqual(
            ["button", "silence"] * 2, [r["moment"] for r in essai.brut["routes"]]
        )

    def test_m3_bluetooth_hint_depends_on_the_android_version(self):
        masque = ("EARPIECE", "BLUETOOTH", "SPEAKER")
        suivre = {"BLUETOOTH": "SPEAKER"}
        self.jouer_m3(self.essai_m3(masque, "30", suivre))
        self.assertIn(
            "Bluetooth route not taken: check the headset is connected for calls (HFP)",
            self.sortie,
        )
        self.assertNotIn("BLUETOOTH_CONNECT", self.sortie)
        self.jouer_m3(self.essai_m3(masque, "31", suivre))
        self.assertIn("BLUETOOTH_CONNECT", self.sortie)
        self.jouer_m3(self.essai_m3(masque, "30"))
        self.assertNotIn("Bluetooth route not taken", self.sortie)

    def test_m3_reads_the_mask_from_logcat_without_telecom_dump(self):
        logcat = mock.Mock()
        logcat.etat_audio.return_value = ("SPEAKER", ("EARPIECE", "SPEAKER"))
        self.jouer_m3(self.essai_m3((), telecom=False, logcat=logcat))
        self.assertIn("wired: not offered by the phone", self.sortie)
        aveugle = mock.Mock()
        aveugle.etat_audio.return_value = None
        conditions = self.jouer_m3(self.essai_m3((), telecom=False, logcat=aveugle))
        self.assertEqual(3, len([i for i in self.invites if "want to test" in i]))
        self.assertFalse(any("switch it off" in i for i in self.invites))
        self.assertTrue(any("Do you have a Bluetooth" in i for i in self.invites))
        self.assertEqual([None] * 4, [c[1] for c in self.routes_m3(conditions)])

    def test_m3_asks_to_switch_the_headset_off_before_the_call(self):
        self.jouer_m3(self.essai_m3(("EARPIECE", "SPEAKER")))
        self.assertIn(
            "Switch OFF any Bluetooth headset for now: it would take the audio"
            " of the earpiece and speaker steps",
            self.invites[0],
        )
        self.assertIn("stop the voice source used for m1", self.sortie.splitlines()[0])

    def test_m3_waits_for_the_headset_to_be_switched_off(self):
        masque = ("EARPIECE", "BLUETOOTH", "SPEAKER")
        routes = self.routes_m3(self.jouer_m3(self.essai_m3(masque, eteindre=3)))
        rappels = [i for i in self.invites if "switch it off" in i]
        self.assertEqual(2, len(rappels))
        self.assertIn(
            "earpiece: a Bluetooth headset is connected for calls: switch it off,"
            " then Enter",
            rappels[0],
        )
        self.assertIn(
            "waiting until the headset leaves the call (about 5 s)", self.sortie
        )
        self.assertEqual([True, True, True], [r[1] for r in routes])
        self.assertTrue(routes[0][0].startswith("earpiece:"))

    def test_m3_skips_a_route_while_the_headset_stays_connected(self):
        masque = ("EARPIECE", "BLUETOOTH", "SPEAKER")
        essai = self.essai_m3(masque, eteindre=None)
        routes = self.routes_m3(self.jouer_m3(essai))
        rappels = [i for i in self.invites if "switch it off" in i]
        self.assertEqual(2 * self.s.M3_RAPPELS_CASQUE, len(rappels))
        for route in ("earpiece", "speaker"):
            self.assertIn(
                f"{route}: a Bluetooth headset stays connected for calls, skipped",
                self.sortie,
            )
        self.assertGreaterEqual(
            essai.clock.t, 2 * self.s.M3_RAPPELS_CASQUE * self.s.M3_RETRAIT_CASQUE
        )
        self.assertEqual(1, len(routes))
        self.assertTrue(routes[0][0].startswith("bluetooth:"))
        self.assertFalse(any("connect it for calls" in i for i in self.invites))

    def test_m3_bluetooth_waits_for_the_headset_to_connect(self):
        masque = ("EARPIECE", "SPEAKER")
        routes = self.routes_m3(self.jouer_m3(self.essai_m3(masque)))
        connexion = [i for i in self.invites if "connect it for calls" in i]
        self.assertEqual(1, len(connexion))
        self.assertIn(
            "Switch the headset on and connect it for calls (Settings > Connected"
            " devices > headset",
            connexion[0],
        )
        self.assertIn(
            "waiting until the headset is connected for calls (about 30 s)",
            self.sortie,
        )
        self.assertEqual([True, True, True], [r[1] for r in routes])

    def test_m3_fails_bluetooth_when_the_headset_never_connects(self):
        essai = self.essai_m3(("EARPIECE", "SPEAKER"), allumer=False)
        conditions = self.jouer_m3(essai)
        self.assertEqual(
            (
                "bluetooth: headset connected for calls",
                False,
                "no Bluetooth headset connected for calls",
            ),
            conditions[-1],
        )
        self.assertGreaterEqual(essai.clock.t, self.s.M3_CONNEXION_CASQUE)
        self.assertEqual(2, len(self.routes_m3(conditions)))
        self.assertFalse(any("bluetooth button" in i for i in self.invites))

    def haut_parleur_m3(self, conditions):
        """Les conditions du drapeau speakerphone, une par route jouée."""
        return [c for c in conditions if "speakerphone" in c[0]]

    def test_m3_checks_the_speakerphone_flag_of_each_step(self):
        masque = ("EARPIECE", "SPEAKER")
        drapeaux = self.haut_parleur_m3(self.jouer_m3(self.essai_m3(masque)))
        self.assertEqual(
            [
                "earpiece: speakerphone off during the step",
                "speaker: speakerphone on during the step",
                "bluetooth: speakerphone off during the step",
            ],
            [c[0] for c in drapeaux],
        )
        self.assertEqual([True, True, True], [c[1] for c in drapeaux])
        force = {"EARPIECE": True, "BLUETOOTH": True}
        conditions = self.jouer_m3(self.essai_m3(masque, haut_parleur=force))
        drapeaux = self.haut_parleur_m3(conditions)
        self.assertEqual([False, True, False], [c[1] for c in drapeaux])
        self.assertRegex(drapeaux[0][2], r"^flag on \(telecom, t=\d+\.\d s\)$")
        self.assertEqual([True, True, True], [r[1] for r in self.routes_m3(conditions)])

    def test_m3_app_lines_are_information_without_them(self):
        conditions = self.jouer_m3(
            self.essai_m3(("EARPIECE", "SPEAKER"), journal=False)
        )
        drapeaux = self.haut_parleur_m3(conditions)
        self.assertEqual(3, len(drapeaux))
        for nom, tenue, detail in drapeaux:
            with self.subTest(nom=nom):
                self.assertIsNone(tenue)
                self.assertEqual(
                    "no speakerphone line from the app (older APK?)", detail
                )
        sco = [c for c in conditions if "SCO" in c[0]]
        self.assertEqual(
            [
                (
                    "bluetooth: SCO state as seen by the app (the WebView starts"
                    " SCO itself: not authoritative)",
                    None,
                    "no sco line from the app",
                )
            ],
            sco,
        )
        self.assertTrue(self.s.tenu(drapeaux + sco))

    def test_m3_fails_the_flag_when_the_app_correction_did_not_take(self):
        conditions = self.jouer_m3(
            self.essai_m3(("EARPIECE", "SPEAKER"), sans_effet=("SPEAKER",))
        )
        drapeaux = self.haut_parleur_m3(conditions)
        self.assertEqual([True, False, True], [c[1] for c in drapeaux])
        self.assertRegex(
            drapeaux[1][2],
            r"^flag on \(ineffective, t=(\d+\.\d) s\); the app's speakerphone"
            r" correction did not take \(t=\1 s\)$",
        )

    def test_m3_correction_without_effect_counts_from_the_step_start(self):
        def ligne(hote, on, by):
            return {"kind": "speakerphone", "on": on, "by": by, "hote": hote}

        evenements = [
            ligne(2.0, False, "ineffective"),
            ligne(11.0, True, "telecom"),
            ligne(12.0, True, "ineffective"),
            ligne(40.0, False, "ineffective"),
        ]
        sans_effet = self.s.corrections_sans_effet(evenements, "speaker", 10.0, 40.0)
        self.assertEqual([12.0], [e["hote"] for e in sans_effet])
        lignes = self.s.en_vigueur(evenements, "speakerphone", 20.0, 40.0)
        self.assertEqual(
            (
                "speaker: speakerphone on during the step",
                False,
                "flag on (ineffective, t=2.0 s); the app's speakerphone correction"
                " did not take (t=2.0 s)",
            ),
            self.s.condition_haut_parleur("speaker", lignes, 10.0, sans_effet),
        )
        self.assertTrue(self.s.condition_haut_parleur("speaker", lignes, 10.0)[1])

    def test_m3_later_right_flag_of_the_route_clears_a_correction(self):
        def ligne(hote, on, by, route="speaker"):
            return {
                "kind": "speakerphone",
                "on": on,
                "route": route,
                "by": by,
                "hote": hote,
            }

        repris = [ligne(12.0, False, "ineffective"), ligne(12.0, True, "corrected")]
        self.assertEqual(
            [], self.s.corrections_sans_effet(repris, "speaker", 10.0, 40.0)
        )
        inverse = [ligne(12.0, True, "corrected"), ligne(12.0, False, "ineffective")]
        self.assertEqual(
            [12.0],
            [
                e["hote"]
                for e in self.s.corrections_sans_effet(inverse, "speaker", 10.0, 40.0)
            ],
        )
        ailleurs = [
            ligne(12.0, True, "ineffective", "earpiece"),
            ligne(12.0, True, "telecom"),
        ]
        self.assertEqual(
            [], self.s.corrections_sans_effet(ailleurs, "speaker", 10.0, 40.0)
        )
        self.assertEqual(
            [12.0],
            [
                e["hote"]
                for e in self.s.corrections_sans_effet(ailleurs, "earpiece", 10.0, 40.0)
            ],
        )
        autres, etrangeres, inconnues = self.s.lignes_hors_route(
            ailleurs, "speaker", 10.0, 40.0
        )
        self.assertEqual(([], []), (autres, etrangeres))
        self.assertEqual(["earpiece"], [e["route"] for e in inconnues])

    @staticmethod
    def drapeau_m3(hote, on, route, by, garde=None):
        """Une ligne `speakerphone` inventée, numérotée quand `garde` l'est."""
        e = {"kind": "speakerphone", "on": on, "route": route, "by": by, "hote": hote}
        if garde is not None:
            e["guard"] = garde
        return e

    @staticmethod
    def etape_haut_parleur():
        """L'étape du haut-parleur de m3 : bouton à 30 s, parole de 35 à
        40 s, silence de 41 à 46 s, les autres conditions tenues."""
        return {
            "route": "speaker",
            "debut": 30.0,
            "bornes": (35.0, 40.0, 41.0, 46.0),
            "parole": [],
            "silence": [],
            "conditions": [("ton", True, ""), ("p", True, ""), ("s", True, "")]
            + [("r", True, "")],
        }

    def drapeaux_m3(self, evenements):
        conditions = self.s.etape_m3(self.etape_haut_parleur(), evenements, 0.0)
        return [c for c in conditions if "speakerphone" in c[0]]

    def test_m3_unnumbered_line_of_another_route_is_reported_apart(self):
        """Une ligne sans numéro de garde pour l'écouteur, au même instant
        que la ligne de Telecom du haut-parleur : elle ne juge pas le
        drapeau du haut-parleur, et sa condition à part reste informative,
        un second garde n'étant pas écarté."""
        evenements = [
            self.drapeau_m3(1.0, False, "earpiece", "telecom"),
            self.drapeau_m3(31.0, True, "earpiece", "ineffective"),
            self.drapeau_m3(31.0, True, "speaker", "telecom"),
        ]
        self.assertEqual(
            [
                (
                    "speaker: speakerphone on during the step",
                    True,
                    "flag on (telecom, t=31.0 s)",
                ),
                (
                    "speaker: speakerphone lines only from the live call's guard",
                    None,
                    "earpiece: flag on (ineffective, t=31.0 s); no guard number"
                    " (older APK): a second guard is not ruled out",
                ),
            ],
            self.drapeaux_m3(evenements),
        )

    def test_m3_unnumbered_line_with_the_wrong_flag_in_the_speech_fails(self):
        """Une ligne sans numéro pour l'écouteur qui baisse le drapeau
        pendant la parole de l'étape du haut-parleur : la correction d'un
        second garde a pris, l'étape échoue même sans ligne de sa route."""
        evenements = [
            self.drapeau_m3(31.0, True, "speaker", "telecom"),
            self.drapeau_m3(36.0, False, "earpiece", "corrected"),
        ]
        drapeaux = self.drapeaux_m3(evenements)
        self.assertEqual(True, drapeaux[0][1])
        self.assertEqual(
            (
                "speaker: speakerphone lines only from the live call's guard",
                False,
                "earpiece: flag off (corrected, t=36.0 s); the flag differs from"
                " the step during the speech or the silence",
            ),
            drapeaux[1],
        )
        avant = [
            self.drapeau_m3(31.0, True, "speaker", "telecom"),
            self.drapeau_m3(33.0, False, "earpiece", "telecom"),
        ]
        self.assertIsNone(self.drapeaux_m3(avant)[1][1])

    def test_m3_live_guard_is_the_one_of_the_last_telecom_active(self):
        evenements = [
            {"kind": "telecom_active", "guard": 1, "hote": -30.0},
            {"kind": "telecom_active", "hote": -20.0},
            {"kind": "telecom_active", "guard": 2, "hote": -1.0},
        ]
        self.assertIsNone(self.s.garde_vivante(evenements, -40.0))
        self.assertEqual(1, self.s.garde_vivante(evenements, -20.0))
        self.assertEqual(2, self.s.garde_vivante(evenements, -1.0))
        self.assertIsNone(self.s.garde_vivante([], 5.0))
        ligne = self.drapeau_m3(3.0, True, "speaker", "telecom", garde=1)
        self.assertIs(False, self.s.de_la_garde_vivante(ligne, evenements))
        ligne["guard"] = 2
        self.assertIs(True, self.s.de_la_garde_vivante(ligne, evenements))
        del ligne["guard"]
        self.assertIsNone(self.s.de_la_garde_vivante(ligne, evenements))
        ligne["guard"] = 2
        self.assertIsNone(self.s.de_la_garde_vivante(ligne, []))

    def test_m3_line_of_another_guard_fails_and_never_judges_the_flag(self):
        """Le garde 1, resté inscrit après son appel, écrit pour l'écouteur
        et baisse le drapeau pendant la parole ; le garde 2 est celui de
        l'appel vivant : ses lignes seules jugent le drapeau, celles du
        garde 1 font échouer leur condition à part, quelle que soit leur
        route."""
        evenements = [
            {"kind": "telecom_active", "guard": 1, "hote": -30.0},
            {"kind": "telecom_active", "guard": 2, "hote": -1.0},
            self.drapeau_m3(31.0, True, "earpiece", "ineffective", garde=1),
            self.drapeau_m3(31.0, True, "speaker", "telecom", garde=2),
            self.drapeau_m3(36.0, False, "speaker", "ineffective", garde=1),
        ]
        self.assertEqual(
            [
                (
                    "speaker: speakerphone on during the step",
                    True,
                    "flag on (telecom, t=31.0 s)",
                ),
                (
                    "speaker: speakerphone lines only from the live call's guard",
                    False,
                    "earpiece #1: flag on (ineffective, t=31.0 s), speaker #1:"
                    " flag off (ineffective, t=36.0 s); written by a guard other"
                    " than the live call's",
                ),
            ],
            self.drapeaux_m3(evenements),
        )
        self.assertEqual(
            [],
            self.s.corrections_sans_effet(evenements, "speaker", 30.0, 46.0),
        )

    def test_m3_live_guard_line_of_another_route_goes_to_the_detail(self):
        """Le garde de l'appel vivant écrit pour l'écouteur avant le bouton :
        la route que Telecom tenait alors ; sa ligne s'ajoute au détail du
        drapeau sans le juger, et aucune condition à part ne s'ajoute."""
        evenements = [
            {"kind": "telecom_active", "guard": 2, "hote": -1.0},
            self.drapeau_m3(30.5, False, "earpiece", "telecom", garde=2),
            self.drapeau_m3(31.5, True, "speaker", "telecom", garde=2),
            self.drapeau_m3(31.5, False, "none", "cleared", garde=1),
        ]
        self.assertEqual(
            [
                (
                    "speaker: speakerphone on during the step",
                    True,
                    "flag on (telecom, t=31.5 s); live call's line for another"
                    " route: earpiece: flag off (telecom, t=30.5 s)",
                )
            ],
            self.drapeaux_m3(evenements),
        )

    def brut_m3_ligne_sans_garde(self):
        """Des relevés bruts de m3, inventés, d'une app qui ne numérote pas
        ses gardes : une ligne `ineffective` pour l'écouteur arrive au même
        instant que la ligne de Telecom du haut-parleur, après la bascule ;
        deux étapes, écouteur puis haut-parleur, voix pendant la parole,
        silence ensuite, route lue juste à chaque lecture."""

        def releves(debut, niveau):
            return [
                {
                    "t": round(debut + k * 0.25, 3),
                    "connection": [1],
                    "audioLevel": niveau,
                    "totalAudioEnergy": 0.0,
                    "packetsReceived": 50 * k,
                }
                for k in range(20)
            ]

        def etape(route, debut, parole):
            return {
                "route": route,
                "device": None,
                "start": debut,
                "speech_window": [parole, parole + 5.0],
                "silence_window": [parole + 6.0, parole + 11.0],
                "speech": releves(parole, 0.2),
                "silence": releves(parole + 6.0, 0.005),
                "phone_mic": [],
                "speakerphone": [],
                "sco": [],
            }

        def entrees(route, debut, parole):
            return [
                {"t": debut, "prompt": f"Press the {route} button", "answer": ""},
                {"t": parole - 2.0, "prompt": "Do you hear the tone?", "answer": "y"},
                {"t": parole, "prompt": "count aloud", "answer": ""},
                {"t": parole + 6.0, "prompt": "stay silent", "answer": ""},
            ]

        def lecture(route, moment, instant, telecom):
            return {
                "route": route,
                "moment": moment,
                "t": instant,
                "telecom": telecom,
                "offered": ["EARPIECE", "SPEAKER"],
            }

        def drapeau(hote, on, route, by):
            return {
                "kind": "speakerphone",
                "on": on,
                "route": route,
                "by": by,
                "hote": hote,
            }

        stats = [
            {"kind": "stats", "t": 10000 * k, "srcE": 0.01 * k, "hote": 10.0 * k}
            for k in range(7)
        ]
        lignes = [
            drapeau(5.2, False, "earpiece", "telecom"),
            {"kind": "sco", "state": "disconnected", "hote": 5.3},
            drapeau(31.0, True, "earpiece", "ineffective"),
            drapeau(31.0, True, "speaker", "telecom"),
        ]
        return {
            "measure": "m3",
            "channel": 4,
            "routes": [
                lecture("earpiece", "button", 5.0, "EARPIECE"),
                lecture("earpiece", "silence", 23.0, "EARPIECE"),
                lecture("speaker", "button", 30.0, "EARPIECE"),
                lecture("speaker", "wait", 31.0, "SPEAKER"),
                lecture("speaker", "silence", 47.0, "SPEAKER"),
            ],
            "steps": [etape("earpiece", 5.0, 12.0), etape("speaker", 30.0, 36.0)],
            "phone": sorted(lignes + stats, key=lambda e: e["hote"]),
            "enters": entrees("earpiece", 5.0, 12.0) + entrees("speaker", 30.0, 36.0),
        }

    def test_m3_rejudge_reports_an_unnumbered_line_of_another_route(self):
        conditions = self.s.rejuger_m3(self.brut_m3_ligne_sans_garde())
        self.assertTrue(self.s.tenu(conditions), conditions)
        self.assertEqual(
            (
                "speaker: speakerphone lines only from the live call's guard",
                None,
                "earpiece: flag on (ineffective, t=31.0 s); no guard number"
                " (older APK): a second guard is not ruled out",
            ),
            conditions[-1],
        )
        self.assertEqual(
            (
                "speaker: speakerphone on during the step",
                True,
                "flag on (telecom, t=31.0 s)",
            ),
            conditions[-2],
        )
        self.assertEqual(
            (
                "speaker: Telecom route SPEAKER after the button and after the silence",
                True,
                "SPEAKER (t=31.0 s), SPEAKER (t=47.0 s)",
            ),
            conditions[-3],
        )
        self.assertEqual(("speaker: tone on this route only", True), conditions[5][:2])
        self.assertEqual(
            ("earpiece: speakerphone off during the step", True),
            conditions[4][:2],
        )

    def test_m3_rejudge_reads_the_tone_answer_and_a_route_never_taken(self):
        brut = self.brut_m3_ligne_sans_garde()
        brut["enters"][1]["answer"] = "n"
        brut["enters"].insert(
            -3, {"t": 33.0, "prompt": "Do you hear the tone?", "answer": "?"}
        )
        brut["routes"][3]["telecom"] = "EARPIECE"
        conditions = self.s.rejuger_m3(brut)
        self.assertEqual(
            [
                ("earpiece: tone on this route only", False, "no"),
                ("speaker: tone on this route only", True, "yes"),
            ],
            [c for c in conditions if "tone" in c[0]],
        )
        brut["enters"][-3]["answer"] = ""
        ton = [c for c in self.s.rejuger_m3(brut) if "tone" in c[0]]
        self.assertEqual([False, None], [c[1] for c in ton])
        self.assertEqual("not read", ton[1][2])
        route = [c for c in conditions if "Telecom route" in c[0]][1]
        self.assertEqual(
            (
                False,
                "EARPIECE (t=31.0 s), SPEAKER (t=47.0 s); route still EARPIECE"
                " after 5 s: was the button pressed?",
            ),
            route[1:],
        )

    def test_m3_rejudge_gives_the_live_verdict_back(self):
        essai = self.essai_m3(("EARPIECE", "SPEAKER"), sans_effet=("SPEAKER",))
        conditions = self.jouer_m3(essai)
        brut = json.loads(json.dumps({"measure": "m3", "channel": 4, **essai.brut}))
        self.assertEqual([None] * 3, [e["device"] for e in brut["steps"]])
        self.assertEqual(conditions, self.s.rejuger_m3(brut))

    def test_main_rejudges_m3_without_phone_and_writes_only_with_report(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        chemin = Path(dossier.name) / "calls.m3-20260101-000000.json"
        chemin.write_text(json.dumps(self.brut_m3_ligne_sans_garde()), "utf-8")
        sortie = io.StringIO()
        with (
            mock.patch.object(self.s, "ouvrir") as ouvrir,
            mock.patch.object(self.s, "Logcat") as logcat,
            contextlib.redirect_stdout(sortie),
        ):
            code = self.s.main(["--rejudge", str(chemin)])
        self.assertEqual(0, code)
        ouvrir.assert_not_called()
        logcat.assert_not_called()
        texte = sortie.getvalue()
        self.assertIn(f"## m3 (GATE) — rejudged from {chemin}", texte)
        self.assertIn("- PASS speaker: speakerphone on during the step: flag on", texte)
        self.assertEqual("m3: pass", texte.splitlines()[-1])
        self.assertEqual([chemin], list(Path(dossier.name).iterdir()))
        rapport = Path(dossier.name) / "calls.md"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(
                0, self.s.main(["--rejudge", str(chemin), "--report", str(rapport)])
            )
        self.assertEqual(texte, rapport.read_text(encoding="utf-8").rstrip("\n") + "\n")
        self.assertEqual(2, len(list(Path(dossier.name).iterdir())))

    def test_main_rejudge_refuses_other_raw_samples(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        chemin = Path(dossier.name) / "calls.m1.json"
        chemin.write_text(json.dumps({"measure": "m1", "samples": []}), "utf-8")
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            self.assertEqual(2, self.s.main(["--rejudge", str(chemin)]))
            self.assertEqual(2, self.s.main(["--rejudge", str(chemin) + ".absent"]))
        self.assertIn(f"refused: {chemin} holds no m3 raw samples", sortie.getvalue())
        with (
            mock.patch("sys.stderr", io.StringIO()) as erreur,
            self.assertRaises(SystemExit) as fin,
        ):
            self.s.main(["--measure", "m3"])
        self.assertEqual(2, fin.exception.code)
        self.assertIn("--serial is required unless --rejudge", erreur.getvalue())

    def test_m3_bluetooth_gives_sco_state_and_low_level_share(self):
        conditions = self.jouer_m3(self.essai_m3(("EARPIECE", "SPEAKER")))
        sco = [c for c in conditions if "SCO" in c[0]]
        self.assertEqual(1, len(sco))
        self.assertIsNone(sco[0][1])
        self.assertRegex(sco[0][2], r"^connected \(t=\d+\.\d s\)$")
        faible = [c for c in conditions if c[0].endswith("in speech samples")]
        self.assertEqual(
            [("bluetooth: peer level > 0.02 in speech samples", None, "100% of 20")],
            faible,
        )

    def test_m3_speech_detail_gives_the_phone_mic(self):
        essai = self.essai_m3(
            ("EARPIECE", "SPEAKER"), non=("Do you have a Bluetooth headset",)
        )
        conditions = self.jouer_m3(essai)
        parole = [c for c in conditions if "of speech samples" in c[0]]
        self.assertEqual(2, len(parole))
        for _nom, tenue, detail in parole:
            with self.subTest(detail=detail):
                self.assertTrue(tenue)
                self.assertRegex(
                    detail,
                    r"^100% of 20; phone mic RMS during speech:"
                    r" 1\.00e-01 over \d\.\d s of the speech",
                )
        self.assertIn(
            "waiting until the phone's stats line after the last speech arrives",
            self.sortie,
        )
        for etape in essai.brut["steps"]:
            with self.subTest(route=etape["route"]):
                self.assertAlmostEqual(
                    5.0, sum(i["overlap"] for i in etape["phone_mic"]), places=3
                )

    def test_m3_raw_samples_carry_steps_and_phone_lines(self):
        essai = self.essai_m3(("EARPIECE", "SPEAKER"))
        self.jouer_m3(essai)
        etapes = essai.brut["steps"]
        self.assertEqual(
            ["earpiece", "speaker", "bluetooth"], [e["route"] for e in etapes]
        )
        for etape in etapes:
            with self.subTest(route=etape["route"]):
                debut, fin = etape["speech_window"]
                silence, fin_silence = etape["silence_window"]
                self.assertAlmostEqual(5.0, fin - debut)
                self.assertAlmostEqual(5.0, fin_silence - silence)
                self.assertLessEqual(fin, silence)
                self.assertEqual(20, len(etape["speech"]))
                self.assertEqual(debut, etape["speech"][0]["t"])
                self.assertEqual(silence, etape["silence"][0]["t"])
                self.assertEqual(
                    {
                        "t": debut,
                        "connection": [1],
                        "audioLevel": 0.2,
                        "totalAudioEnergy": etape["speech"][0]["totalAudioEnergy"],
                        "packetsReceived": etape["speech"][0]["packetsReceived"],
                    },
                    etape["speech"][0],
                )
                self.assertLess(
                    etape["speech"][0]["packetsReceived"],
                    etape["speech"][-1]["packetsReceived"],
                )
                self.assertLessEqual(etape["start"], debut)
                self.assertTrue(etape["speakerphone"])
                entrees = {e["t"]: e["prompt"] for e in essai.brut["enters"]}
                self.assertIn("count aloud", entrees[debut])
                self.assertIn("stay silent", entrees[silence])
        self.assertTrue(etapes[2]["sco"])
        genres = {e["kind"] for e in essai.brut["phone"]}
        self.assertEqual({"stats", "speakerphone", "sco"}, genres)
        entrees = essai.brut["enters"]
        self.assertIn("Switch OFF any Bluetooth headset", entrees[0]["prompt"])
        self.assertLess(entrees[0]["t"], 0)
        self.assertEqual(sorted(e["t"] for e in entrees), [e["t"] for e in entrees])
        self.assertTrue(any(e["answer"] == "y" for e in entrees))
        self.assertIn("Hang up", self.invites[-1])
        self.assertEqual(len(self.invites) - 1, len(entrees))
        json.dumps(essai.brut)

    def test_m3_app_lines_in_force_and_phone_mic_overlap(self):
        def ligne(hote, on, by="telecom"):
            return {"kind": "speakerphone", "on": on, "by": by, "hote": hote}

        evenements = [
            ligne(1.0, True),
            ligne(3.0, False, "cleared"),
            ligne(5.0, False, "corrected"),
            ligne(20.0, True, "limit"),
        ]
        lignes = self.s.en_vigueur(evenements, "speakerphone", 4.0, 10.0)
        self.assertEqual([1.0, 5.0], [e["hote"] for e in lignes])
        bornes = self.s.en_vigueur(evenements, "speakerphone", 5.0, 20.0)
        self.assertEqual([5.0], [e["hote"] for e in bornes])
        self.assertEqual(
            (
                "earpiece: speakerphone off during the step",
                False,
                "flag on (telecom, t=0.5 s), flag off (corrected, t=4.5 s)",
            ),
            self.s.condition_haut_parleur("earpiece", lignes, 0.5),
        )
        self.assertTrue(self.s.condition_haut_parleur("earpiece", lignes[1:])[1])

        def stats(k, src_e):
            return {"kind": "stats", "t": k * 10000, "hote": 10.0 * k, "srcE": src_e}

        micro = self.s.micro_pendant(
            [stats(0, 0.0), stats(1, 0.001), stats(2, 0.026)], 8.0, 13.0
        )
        self.assertEqual([2.0, 3.0], [i["recouvre"] for i in micro])
        self.assertEqual(
            "phone mic RMS during speech: 1.00e-02 over 2.0 s of the speech,"
            " 5.00e-02 over 3.0 s of the speech",
            self.s.detail_micro(micro),
        )
        sans = self.s.micro_pendant([stats(0, None), stats(1, None)], 2.0, 7.0)
        self.assertEqual(
            "phone mic RMS during speech: - over 5.0 s of the speech",
            self.s.detail_micro(sans),
        )
        self.assertEqual(
            "phone mic RMS during speech: no stats interval covers it",
            self.s.detail_micro(self.s.micro_pendant([stats(0, 0.0)], 0.0, 5.0)),
        )

    def test_m4_blocks_only_on_the_default_run(self):
        on, off = self.s.verdict_m4(2849, 2850)
        self.assertEqual((False, True), (on[1], off[1]))
        self.assertEqual("+2849 STALL", on[2])
        self.assertEqual(0, self.s.code_sortie([("m4", [on, off])]))
        on, off = self.s.verdict_m4(5000, 2849)
        self.assertEqual((True, False), (on[1], off[1]))
        self.assertEqual(
            "+2849 STALL: the app default drops the call in background", off[2]
        )
        self.assertEqual(1, self.s.code_sortie([("m4", [on, off])]))

    def lancer_m4(self, delta_on, delta_off):
        """main sur m4, ses conditions tirées de verdict_m4 : (code de
        sortie, lignes affichées)."""
        blocs = [("m4", self.s.verdict_m4(delta_on, delta_off))]
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code, _appels = self.lancer(["--measure", "m4"], blocs)
        return code, sortie.getvalue().splitlines()

    def test_main_fails_m4_when_the_default_off_run_stalls(self):
        code, lignes = self.lancer_m4(5000, 100)
        self.assertEqual(1, code)
        self.assertIn(
            "- FAIL switch OFF (app default): 2850+ packets in 60 s:"
            " +100 STALL: the app default drops the call in background",
            lignes,
        )
        self.assertEqual("m4: fail", lignes[-1])
        self.assertNotIn("(GATE)", lignes[0])

    def test_main_keeps_an_on_run_stall_as_information(self):
        code, lignes = self.lancer_m4(100, 5000)
        self.assertEqual(0, code)
        self.assertIn(
            "- ABOVE switch ON (WebView paused): 2850+ packets in 60 s:"
            " +100 STALL — above target (info)",
            lignes,
        )
        self.assertNotIn("FAIL", "\n".join(lignes))
        self.assertEqual("m4: above target (info)", lignes[-1])

    def test_main_passes_m4_when_neither_run_stalls(self):
        code, lignes = self.lancer_m4(2850, 2850)
        self.assertEqual(0, code)
        self.assertEqual("m4: pass", lignes[-1])

    def test_m5_takes_the_median(self):
        conditions = self.s.verdict_m5(
            [(1.0, 2.0), (9.0, 2.5), (2.0, None), (3.0, 3.0), (1.5, 9.0)]
        )
        self.assertTrue(self.s.tenu(conditions))
        self.assertIn("median 2.00 s over 5/5", conditions[0][2])
        lent = self.s.verdict_m5([(5.0, 1.0)])
        self.assertEqual([False, True], [ok for _n, ok, _d in lent])

    def test_m5_without_any_timed_run_is_not_measured(self):
        conditions = self.s.verdict_m5([(None, None), (None, None)])
        for nom, ok, detail in conditions:
            with self.subTest(nom=nom):
                self.assertIsNone(ok)
                self.assertEqual("not measured (no run gave a time)", detail)
                self.assertEqual(
                    f"- info {nom}: not measured (no run gave a time)",
                    self.s.ligne_condition((nom, ok, detail), porte=False),
                )

    def essai_m5(
        self, pair, horloge, journal=None, survit=0, invites=None, refuse=None
    ):
        """Un Essai de m5 sur un faux adb : `am force-stop` ferme l'app,
        ou, avec `refuse`, sort en 1 sur ce message d'erreur sans la
        fermer ; `pidof` la trouve encore `survit` fois après chaque
        arrêt, `am start` la lance. Chaque commande adb utile s'ajoute à
        `journal` (« force-stop », « pidof » ou « start », avec le canal
        où se tient le pair) ; chaque invite à `invites`."""
        journal = [] if journal is None else journal
        invites = [] if invites is None else invites
        logcat = mock.Mock()
        logcat.evenements.return_value = [
            {"kind": "activity_create", "t": 1000, "hote": 0.0},
            {"kind": "first_audio", "t": 2500, "hote": 0.0},
        ]
        vivant = [0]

        def run(argv, **_kw):
            if "force-stop" in argv:
                journal.append(("force-stop", pair.canal))
                if refuse is not None:
                    return subprocess.CompletedProcess(
                        argv, 1, stdout="", stderr=refuse
                    )
                pair.fermer()
                vivant[0] = survit
            elif "pidof" in argv:
                journal.append(("pidof", pair.canal))
                if vivant[0] > 0:
                    vivant[0] -= 1
                    return subprocess.CompletedProcess(
                        argv, 0, stdout="4242\n", stderr=""
                    )
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="")
            elif "start" in argv:
                journal.append(("start", pair.canal))
                pair.lancer()
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        def ask(invite):
            invites.append(invite)
            return ""

        return self.s.Essai(
            pair,
            logcat,
            4,
            "0123456789ABCDEF",
            run=run,
            ask=ask,
            vider=lambda: None,
            sleep=horloge.dormir,
            clock=horloge,
        )

    def test_m5_refuses_while_the_old_connection_stays_up(self):
        horloge = Horloge()
        pair = FauxPairM5(horloge, lache_apres=float("inf"))
        essai = self.essai_m5(pair, horloge)
        with mock.patch("builtins.print"), self.assertRaises(self.s.Refus) as e:
            self.s.mesure_m5(essai)
        self.assertIn("still holds a connected connection", str(e.exception))
        self.assertEqual(0, pair.lancements)
        self.assertGreaterEqual(horloge.t, self.s.M5_LIBERATION)

    def test_m5_times_the_new_connection_by_its_id(self):
        horloge = Horloge()
        pair = FauxPairM5(horloge, lache_apres=3.0, nouvelle_apres=2.5)
        essai = self.essai_m5(pair, horloge)
        with mock.patch("builtins.print"):
            conditions = self.s.mesure_m5(essai)
        self.assertEqual(self.s.M5_ESSAIS, pair.lancements)
        cote_pair = conditions[1][2]
        self.assertIn("over 5/5", cote_pair)
        mediane = float(cote_pair.split()[1])
        self.assertGreaterEqual(mediane, 2.5)
        self.assertLess(mediane, 2.8)

    def test_m5_force_stops_before_each_run_then_starts(self):
        horloge = Horloge()
        pair = FauxPairM5(horloge, lache_apres=3.0, nouvelle_apres=2.5)
        journal, invites = [], []
        essai = self.essai_m5(pair, horloge, journal, survit=1, invites=invites)
        with mock.patch("builtins.print") as affiche:
            self.s.mesure_m5(essai)
        genres = [g for g, _canal in journal]
        attendu = ["force-stop", "pidof", "pidof", "start"] * self.s.M5_ESSAIS
        self.assertEqual(attendu, genres)
        # Une seule consigne, au début ; puis la fin d'appel de raccrocher.
        self.assertEqual(2, len(invites))
        self.assertIn("Do not press Call during m5", invites[0])
        ecran = [str(c.args[0]) for c in affiche.call_args_list if c.args]
        for n in range(1, self.s.M5_ESSAIS + 1):
            self.assertIn(
                f"run {n}/{self.s.M5_ESSAIS}: app stopped (am force-stop)", ecran
            )

    def test_m5_calls_from_the_peer_only_after_the_first_stop(self):
        horloge = Horloge()
        pair = FauxPairM5(horloge, lache_apres=3.0, nouvelle_apres=2.5)
        journal = []
        essai = self.essai_m5(pair, horloge, journal)
        with mock.patch("builtins.print"):
            self.s.mesure_m5(essai)
        # Le premier arrêt se fait le pair hors de l'appel ; ensuite le
        # pair appelle une fois et reste dans l'appel jusqu'au bout.
        self.assertEqual([("force-stop", None), ("pidof", None)], journal[:2])
        self.assertEqual(1, pair.commandes.count("call"))
        for genre, canal in journal[2:]:
            self.assertEqual(4, canal, genre)

    def test_m5_puts_back_a_peer_that_left_the_call(self):
        horloge = Horloge()
        pair = FauxPairM5(horloge, lache_apres=3.0, nouvelle_apres=2.5)
        fermer = pair.fermer

        def fermer_et_sortir():
            fermer()
            if pair.lancements == 2:
                pair.canal = None

        pair.fermer = fermer_et_sortir
        essai = self.essai_m5(pair, horloge)
        with mock.patch("builtins.print"):
            self.s.mesure_m5(essai)
        self.assertEqual(2, pair.commandes.count("call"))
        self.assertIn("the peer had left the call: it calls again", essai.lignes)

    def test_m5_refuses_when_the_app_survives_force_stop(self):
        horloge = Horloge()
        pair = FauxPairM5(horloge)
        journal = []
        essai = self.essai_m5(pair, horloge, journal, survit=float("inf"))
        with mock.patch("builtins.print"), self.assertRaises(self.s.Refus) as e:
            self.s.mesure_m5(essai)
        self.assertIn("still alive", str(e.exception))
        self.assertEqual(0, pair.lancements)
        self.assertNotIn("call", pair.commandes)
        self.assertEqual("force-stop", journal[0][0])
        self.assertGreater(len(journal), 2)
        self.assertGreaterEqual(horloge.t, self.s.M5_ARRET)

    def test_m5_refuses_when_force_stop_fails(self):
        horloge = Horloge()
        pair = FauxPairM5(horloge)
        journal = []
        essai = self.essai_m5(
            pair, horloge, journal, refuse="Error: invented adb failure\n"
        )
        with mock.patch("builtins.print"), self.assertRaises(self.s.Refus) as e:
            self.s.mesure_m5(essai)
        self.assertEqual(
            "am force-stop ca.erplibre.home failed: Error: invented adb failure",
            str(e.exception),
        )
        self.assertEqual([("force-stop", None)], journal)
        self.assertEqual(0, pair.lancements)
        self.assertNotIn("call", pair.commandes)

    def test_m5_refuses_a_peer_without_connection_ids(self):
        with self.assertRaises(self.s.Refus):
            self.s.ids_connexions([{"iceConnectionState": "failed"}])
        self.assertEqual(set(), self.s.ids_connexions([]))

    def essai_m5_appel(
        self,
        pair,
        horloge,
        journal,
        ouverte_apres=1,
        vivant=True,
        ecran=ECRAN_APPEL,
        lignes=LIGNES_APPEL,
        ecoutes=None,
        avant=(),
    ):
        """An Essai of m5 --app call on a fake adb. Each adb argv goes to
        `journal`. `dumpsys activity activities` shows the app's activity
        open until `ouverte_apres` Back presses of the run (None: always
        open); `pidof` finds the process while `vivant`; `cat` of the dump
        gives `ecran`; `input tap` launches the peer's new connection.

        The logcat gives `lignes` whatever the instant asked, and, read
        from an instant, the native lines written since then: the Back
        press that closes the activity writes, stamped with the clock,
        ECOUTE_NATIVE, or with `ecoutes` its i-th list at the i-th close
        and nothing past the last. `avant` are native lines written before
        m5 starts, as when the activity was closed before it."""
        retours = [0]
        natives = [dict(e, hote=-1.0) for e in avant]
        fermetures = [0]
        logcat = mock.Mock()
        logcat.evenements.side_effect = lambda depuis=None: (
            [e for e in natives if depuis is None or e["hote"] >= depuis] + list(lignes)
        )

        def fermer():
            if ecoutes is None:
                ecrites = ECOUTE_NATIVE
            elif fermetures[0] < len(ecoutes):
                ecrites = ecoutes[fermetures[0]]
            else:
                ecrites = []
            fermetures[0] += 1
            natives.extend(dict(e, hote=horloge()) for e in ecrites)

        def run(argv, **_kw):
            journal.append(list(argv))
            commande = argv[4:]
            sortie = ""
            if commande[:1] == ["pidof"]:
                if not vivant:
                    return subprocess.CompletedProcess(argv, 1, stdout="", stderr="")
                sortie = "4242\n"
            elif commande[:3] == ["dumpsys", "activity", "activities"]:
                ouverte = ouverte_apres is None or retours[0] < ouverte_apres
                sortie = ACTIVITES_OUVERTES if ouverte else ACTIVITES_FERMEES
            elif commande[:3] == ["input", "keyevent", "KEYCODE_BACK"]:
                retours[0] += 1
                if retours[0] == ouverte_apres:
                    fermer()
            elif commande[:1] == ["cat"]:
                sortie = ecran
            elif commande[:2] == ["input", "tap"]:
                retours[0] = 0
                pair.lancer()
            return subprocess.CompletedProcess(argv, 0, stdout=sortie, stderr="")

        return self.s.Essai(
            pair,
            logcat,
            4,
            "0123456789ABCDEF",
            run=run,
            ask=lambda _invite: "",
            vider=lambda: None,
            sleep=horloge.dormir,
            clock=horloge,
            app="call",
        )

    def test_m5_call_app_reads_call_lines(self):
        """--app call reads the `[call]` lines, native under ErplibreCall
        and of the page under the console, and leaves the `[spike]` ones;
        the phone side runs from activity_create to first_audio."""
        logcat = self.s.Logcat("0123456789ABCDEF", app="call")
        argv = logcat.argv()
        self.assertIn("ErplibreCall:V", argv)
        self.assertIn("Capacitor/Console:V", argv)
        self.assertNotIn("SpikeCall:V", argv)
        self.assertIn("SpikeCall:V", self.s.Logcat("0123456789ABCDEF").argv())
        console = (
            "1700000001.300  4242  4242 I Capacitor/Console: File: https://localhost/"
            "assets/index.js - Line 7 - Msg: [call] "
        )
        logcat._processus = mock.Mock(
            stdout=[
                "1700000000.100  4242  4242 I ErplibreCall: [call]"
                ' {"kind":"activity_create","t":10000}\n',
                console + '{"kind":"boot_join","t":11200}\n',
                "1700000001.400  4242  4242 I SpikeCall: [spike]"
                ' {"kind":"first_audio","t":11300}\n',
                console + '{"kind":"join_start","t":11250}\n',
                console + '{"kind":"joined","t":12400}\n',
                console + '{"kind":"first_audio","t":12900}\n',
            ]
        )
        logcat._lire()
        evenements = logcat.evenements()
        self.assertEqual(
            ["activity_create", "boot_join", "join_start", "joined", "first_audio"],
            [e["kind"] for e in evenements],
        )
        telephone, etapes = self.s.etapes_appel(evenements)
        self.assertEqual(2.9, telephone)
        self.assertEqual(
            {"boot_join": 1.2, "join_start": 1.25, "joined": 2.4, "first_audio": 2.9},
            etapes,
        )
        self.assertEqual((None, {}), self.s.etapes_appel(evenements[1:]))

    def test_m5_call_app_launch_argv(self):
        """Each run: Back until the activity is gone with the process
        alive, the peer rings, the shade opens, two reads agree on the
        Answer beside Decline, then one tap there; never `am start`,
        `am force-stop` nor a `call_answer` extra."""
        horloge = Horloge()
        pair = FauxPairAppel(horloge, lache_apres=3.0, nouvelle_apres=2.5)
        journal = []
        essai = self.essai_m5_appel(pair, horloge, journal)
        with mock.patch("builtins.print"):
            conditions = self.s.mesure_m5_appel(essai)
        commandes = [argv[4:] for argv in journal]
        self.assertEqual(["adb", "-s", "0123456789ABCDEF", "shell"], journal[0][:4])
        premier = commandes[: commandes.index(["input", "tap", "810", "1650"]) + 1]
        self.assertEqual(
            [
                ["pidof", self.s.APP],
                ["dumpsys", "activity", "activities"],
                ["input", "keyevent", "KEYCODE_BACK"],
                ["pidof", self.s.APP],
                ["dumpsys", "activity", "activities"],
                ["cmd", "statusbar", "expand-notifications"],
                ["uiautomator", "dump", self.s.CONTENU_UI],
                ["cat", self.s.CONTENU_UI],
                ["rm", "-f", self.s.CONTENU_UI],
                ["uiautomator", "dump", self.s.CONTENU_UI],
                ["cat", self.s.CONTENU_UI],
                ["rm", "-f", self.s.CONTENU_UI],
                ["input", "tap", "810", "1650"],
            ],
            premier[-13:],
        )
        self.assertEqual(
            self.s.M5_ESSAIS, commandes.count(["input", "tap", "810", "1650"])
        )
        for argv in journal:
            with self.subTest(argv=argv):
                self.assertNotIn("start", argv)
                self.assertNotIn("force-stop", argv)
                self.assertFalse(any("call_answer" in a for a in argv))
        self.assertEqual(self.s.M5_ESSAIS, pair.lancements)
        self.assertEqual(self.s.M5_ESSAIS, pair.commandes.count("call"))
        self.assertEqual(
            [
                "phone first_audio - activity_create < 4 s",
                "peer first packet - Answer tap < 4 s",
            ],
            [nom for nom, _ok, _detail in conditions],
        )
        self.assertTrue(self.s.tenu(conditions))
        self.assertIn("median 2.90 s over 5/5", conditions[0][2])
        self.assertIn(
            "  [call] boot_join +1.20 s, join_start +1.25 s, joined +2.40 s,"
            " first_audio +2.90 s",
            essai.lignes,
        )
        self.assertEqual([], essai.notes)

    def test_m5_call_app_taps_only_the_answer_beside_decline(self):
        self.assertEqual((810, 1650), self.s.bouton_repondre(ECRAN_APPEL))
        anglais = ECRAN_APPEL.replace('"Refuser"', '"DECLINE"').replace(
            'text="Répondre" class="android.widget.Button" bounds="[540,1600]',
            'text="Answer" class="android.widget.Button" bounds="[540,1600]',
        )
        self.assertEqual((810, 1650), self.s.bouton_repondre(anglais))
        sans_appel = ECRAN_APPEL.replace('"Refuser"', '"Ignorer"')
        self.assertIsNone(self.s.bouton_repondre(sans_appel))
        deux = ECRAN_APPEL.replace('"Marquer comme lu"', '"Refuser"')
        self.assertIsNone(self.s.bouton_repondre(deux))
        self.assertIsNone(self.s.bouton_repondre(""))
        self.assertIsNone(self.s.bouton_repondre("ERROR: null root node returned"))

    def test_m5_call_app_reads_the_activity_from_hist_lines(self):
        self.assertTrue(self.s.activite_ouverte(ACTIVITES_OUVERTES))
        self.assertFalse(self.s.activite_ouverte(ACTIVITES_FERMEES))
        self.assertFalse(
            self.s.activite_ouverte(
                ACTIVITES_OUVERTES.replace("ca.erplibre.home/", "ca.erplibre.homex/")
            )
        )

    def test_m5_call_app_refuses_an_activity_that_stays_open(self):
        horloge = Horloge()
        pair = FauxPairAppel(horloge)
        journal = []
        essai = self.essai_m5_appel(pair, horloge, journal, ouverte_apres=None)
        with mock.patch("builtins.print"), self.assertRaises(self.s.Refus) as e:
            self.s.mesure_m5_appel(essai)
        self.assertIn(
            f"still open after {self.s.M5_RETOURS} Back presses", str(e.exception)
        )
        retours = [a for a in journal if a[4:] == ["input", "keyevent", "KEYCODE_BACK"]]
        self.assertEqual(self.s.M5_RETOURS, len(retours))
        self.assertNotIn("call", pair.commandes)

    def test_m5_call_app_refuses_a_process_not_running(self):
        horloge = Horloge()
        pair = FauxPairAppel(horloge)
        journal = []
        essai = self.essai_m5_appel(pair, horloge, journal, vivant=False)
        with mock.patch("builtins.print"), self.assertRaises(self.s.Refus) as e:
            self.s.mesure_m5_appel(essai)
        self.assertIn("is not running", str(e.exception))
        self.assertIn("CALL_VOICE=1", str(e.exception))
        self.assertEqual(
            [["dumpsys", "package", self.s.APP], ["pidof", self.s.APP]],
            [a[4:] for a in journal],
        )

    def test_m5_call_app_waits_native_watch(self):
        """After the activity closes, m5 waits M5_ECOUTE s at most for the
        native watch line and its open socket, read since the first Back
        of the run; without either, it refuses before the peer rings and
        names what failed. A line of an earlier run, a watch with no
        account or a watch off does not count."""
        sans_relais = "the native call watch did not take over"
        sans_socket = "opened no socket"
        montre, socket_ouvert = ECOUTE_NATIVE
        for nom, ecoutes, attendu, appels in (
            ("no line", [[]], sans_relais, 0),
            ("no account", [[dict(montre, accounts=0), socket_ouvert]], sans_relais, 0),
            ("off", [[dict(montre, state="off"), socket_ouvert]], sans_relais, 0),
            ("page", [[dict(montre, state="page"), socket_ouvert]], sans_relais, 0),
            ("no socket", [[montre]], sans_socket, 0),
            (
                "socket closed",
                [[montre, dict(socket_ouvert, event="close")]],
                sans_socket,
                0,
            ),
            ("first run only", [ECOUTE_NATIVE], sans_relais, 1),
        ):
            with self.subTest(nom):
                horloge = Horloge()
                pair = FauxPairAppel(horloge)
                journal = []
                essai = self.essai_m5_appel(pair, horloge, journal, ecoutes=ecoutes)
                with mock.patch("builtins.print"), self.assertRaises(self.s.Refus) as e:
                    self.s.mesure_m5_appel(essai)
                self.assertIn(attendu, str(e.exception))
                self.assertIn(f"within {self.s.M5_ECOUTE} s", str(e.exception))
                self.assertEqual(appels, pair.commandes.count("call"))
                fermee = max(
                    i
                    for i, a in enumerate(journal)
                    if a[4:] == ["input", "keyevent", "KEYCODE_BACK"]
                )
                self.assertFalse(
                    any(a[4:5] == ["cmd"] for a in journal[fermee:]), journal[fermee:]
                )
        self.assertEqual(5, self.s.M5_ECOUTE)

    def test_m5_call_app_reads_the_watch_of_an_activity_already_closed(self):
        """An activity already closed before m5 (Back pressed by hand, or
        reclaimed by Android) took the watch over before the run: m5 reads
        the last watch state since the logcat started, and refuses with
        what to do when it is not an open native watch."""
        montre, socket_ouvert = ECOUTE_NATIVE
        with self.subTest("native, socket open"):
            horloge = Horloge()
            pair = FauxPairAppel(horloge)
            journal = []
            essai = self.essai_m5_appel(
                pair, horloge, journal, ouverte_apres=0, avant=ECOUTE_NATIVE
            )
            with mock.patch("builtins.print"):
                self.s.mesure_m5_appel(essai)
            self.assertEqual(self.s.M5_ESSAIS, pair.commandes.count("call"))
            self.assertFalse(
                any(a[4:] == ["input", "keyevent", "KEYCODE_BACK"] for a in journal)
            )
        for nom, avant, attendu in (
            ("no line", [], "was already closed"),
            (
                "page since",
                [montre, socket_ouvert, dict(montre, state="page")],
                "was already closed",
            ),
            (
                "socket closed since",
                [montre, socket_ouvert, dict(socket_ouvert, event="close")],
                "opened no socket",
            ),
        ):
            with self.subTest(nom):
                horloge = Horloge()
                pair = FauxPairAppel(horloge)
                essai = self.essai_m5_appel(
                    pair, horloge, [], ouverte_apres=0, avant=avant
                )
                with mock.patch("builtins.print"), self.assertRaises(self.s.Refus) as e:
                    self.s.mesure_m5_appel(essai)
                self.assertIn(attendu, str(e.exception))
                self.assertEqual(0, pair.commandes.count("call"))

    def test_m5_call_app_refuses_without_a_ring(self):
        horloge = Horloge()
        pair = FauxPairAppel(horloge)
        journal = []
        essai = self.essai_m5_appel(
            pair, horloge, journal, ecran=ECRAN_APPEL.replace('"Refuser"', '"x"')
        )
        with mock.patch("builtins.print"), self.assertRaises(self.s.Refus) as e:
            self.s.mesure_m5_appel(essai)
        self.assertIn("no call notification with « Répondre »", str(e.exception))
        commandes = [a[4:] for a in journal]
        self.assertEqual(["cmd", "statusbar", "collapse"], commandes[-1])
        self.assertFalse(any(c[:2] == ["input", "tap"] for c in commandes))
        self.assertEqual("hangup", pair.commandes[-1])
        self.assertGreaterEqual(horloge.t, self.s.ATTENTE_INVITATION)

    def test_m5_call_app_notes_a_page_without_lines(self):
        horloge = Horloge()
        pair = FauxPairAppel(horloge)
        essai = self.essai_m5_appel(pair, horloge, [], lignes=LIGNES_APPEL[:1])
        with mock.patch("builtins.print"):
            conditions = self.s.mesure_m5_appel(essai)
        self.assertIsNone(conditions[0][1])
        self.assertEqual(1, len(essai.notes))
        self.assertIn("no [call] line of the page", essai.notes[0])

    def test_m5_call_app_reaches_the_logcat_and_the_essai(self):
        recus = []

        def jouer(essai, *_args):
            recus.append(essai.app)
            return [("m5", [("x", True, "y")])]

        with (
            mock.patch.object(self.s, "ouvrir", return_value=(mock.Mock(), 4)),
            mock.patch.object(self.s, "Logcat") as logcat,
            mock.patch.object(self.s, "jouer", jouer),
            mock.patch("builtins.print"),
        ):
            code = self.s.main(
                ["--serial", "0123456789ABCDEF", "--measure", "m5", "--app", "call"]
            )
        self.assertEqual(0, code)
        logcat.assert_called_once_with("0123456789ABCDEF", app="call")
        self.assertEqual(["call"], recus)

    def test_m5_call_app_applies_to_m5_only(self):
        for argv in (["--measure", "m1", "--app", "call"], ["--app", "call"]):
            with self.subTest(argv=argv):
                with mock.patch("sys.stderr"), self.assertRaises(SystemExit) as fin:
                    self.s.main(["--serial", "0123456789ABCDEF", *argv])
                self.assertEqual(2, fin.exception.code)

    def ouvrir_appel(self, canal, genre):
        """`ouvrir` for m5 --app call on a running bench, with --channel
        `canal` (None: left out) whose channel_type reads `genre`; returns
        (result or the Refus, the mock of type_de_canal)."""
        args = mock.Mock(
            root=Path("/nonexistent/erplibre"), serial="X", channel=canal, app="call"
        )
        with (
            mock.patch.object(
                self.s.mb,
                "load_state",
                return_value=({"ports": {"odoo": 18069}}, None),
            ),
            mock.patch.object(
                self.s.mb,
                "load_env",
                return_value=({"BENCH_CALLPEER_TOKEN": "jeton"}, None),
            ),
            mock.patch.object(self.s.srv, "health_odoo", return_value=True),
            mock.patch.object(
                self.s.srv, "callpeer_url", return_value="http://127.0.0.1:18090"
            ),
            mock.patch.object(self.s.srv, "health_callpeer", return_value=True),
            mock.patch.object(self.s, "adb_connecte", return_value=True),
            mock.patch.object(self.s, "conversation_directe", return_value=4),
            mock.patch.object(
                self.s, "type_de_canal", return_value=genre
            ) as type_de_canal,
        ):
            try:
                return self.s.ouvrir(args, run=mock.Mock()), type_de_canal
            except self.s.Refus as e:
                return e, type_de_canal

    def test_m5_call_app_refuses_a_channel_that_is_not_a_chat(self):
        """Hanging up the peer ends the phone's call in a chat only: in a
        group channel the phone stays in the call and run 2 never rings."""
        for genre, lu in (
            ("channel", "channel"),
            ("group", "group"),
            (None, "not found"),
        ):
            with self.subTest(genre=genre):
                refus, _ = self.ouvrir_appel(9, genre)
                self.assertIsInstance(refus, self.s.Refus)
                self.assertEqual(
                    "m5 --app call needs a chat channel, the bench_phone–bench_peer"
                    f" chat by default: channel 9 is {lu}; leave out --channel,"
                    " then run m5 again",
                    str(refus),
                )

    def test_m5_call_app_takes_a_chat_channel_or_the_default_chat(self):
        (_, canal), type_de_canal = self.ouvrir_appel(9, "chat")
        self.assertEqual(9, canal)
        (_, canal), type_de_canal = self.ouvrir_appel(None, None)
        self.assertEqual(4, canal)
        type_de_canal.assert_not_called()

    def test_channel_type_reads_discuss_channel(self):
        run = mock.Mock()
        with mock.patch.object(self.s.srv, "psql", return_value="chat") as psql:
            self.assertEqual("chat", self.s.type_de_canal(9, run))
        self.assertEqual({"canal": 9}, psql.call_args.kwargs["variables"])
        with mock.patch.object(self.s.srv, "psql", return_value=""):
            self.assertIsNone(self.s.type_de_canal(9, run))

    def essai_m6(self, horloge, evenements, invites, reponse="y"):
        """Un Essai de m6 : un pair qui reçoit déjà, un logcat qui rend
        `evenements` reçus à partir de l'instant demandé, précédés de
        l'invitation de l'app sur le canal 4 à l'instant de départ de
        `horloge`, un adb muet. Chaque invite s'ajoute à `invites` ; une
        question reçoit `reponse`, une consigne Entrée."""
        pair = mock.Mock()
        pair.run.return_value = {}
        pair.audio.return_value = (50, 0.2, True)
        evenements = [
            {"kind": "invite", "channelId": 4, "session": 9, "hote": horloge.t},
            *evenements,
        ]
        logcat = mock.Mock()
        logcat.evenements.side_effect = lambda depuis=None: [
            e for e in evenements if depuis is None or e["hote"] >= depuis
        ]

        def ask(invite):
            invites.append(invite)
            return reponse if invite.startswith("\a???") else ""

        return self.s.Essai(
            pair,
            logcat,
            4,
            "0123456789ABCDEF",
            run=lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, "", ""),
            ask=ask,
            vider=lambda: None,
            sleep=horloge.dormir,
            clock=horloge,
        )

    def stats_video(self, hote, images):
        """Une ligne `stats` reçue à `hote`, son `t` sur la même horloge."""
        return {
            "kind": "stats",
            "t": int(1000 * hote),
            "in": 0,
            "videoFramesDecoded": images,
            "hote": hote,
        }

    def test_m6_reads_pip_mode_frames_and_pip_action(self):
        horloge = Horloge()
        horloge.t = 100.0
        evenements = [
            self.stats_video(101.0, 7),
            {"kind": "pip_mode", "active": True, "hote": 103.0},
            self.stats_video(111.0, 130),
            self.stats_video(121.0, 430),
            {"kind": "pip_action", "t": 0, "hote": 124.0},
            self.stats_video(131.0, 999),
        ]
        invites = []
        essai = self.essai_m6(horloge, evenements, invites)
        with mock.patch("builtins.print") as affiche:
            conditions = self.s.mesure_m6(essai)
        self.assertEqual(
            [
                ("PiP: pip_mode active seen", None, "yes"),
                ("PiP: the peer's video keeps moving", None, "yes"),
                (
                    "PiP: inbound video framesDecoded grows",
                    None,
                    "+300 frames over 10 s",
                ),
                ("PiP: « Hang up » logs pip_action", None, "yes"),
            ],
            conditions,
        )
        pip, question, toucher = invites[1:4]
        self.assertIn("a small window that shows only the peer's video", pip)
        self.assertIn("keep moving in the small window", question)
        self.assertIn("Chromium's test camera", question)
        self.assertIn("Tap the small window once to show its buttons", toucher)
        ecran = [str(c.args[0]) for c in affiche.call_args_list if c.args]
        self.assertFalse([ligne for ligne in ecran if "waiting for" in ligne])
        essai.pair.run.assert_called_with("hangup")

    def test_m6_without_pip_mode_nor_pip_action_waits_then_says_so(self):
        horloge = Horloge()
        evenements = [
            {"kind": "stats", "t": 11000, "in": 0, "hote": 11.0},
            {"kind": "stats", "t": 21000, "in": 0, "hote": 21.0},
            {"kind": "pip_mode", "active": False, "hote": 22.0},
        ]
        invites = []
        essai = self.essai_m6(horloge, evenements, invites, reponse="n")
        with mock.patch("builtins.print") as affiche:
            conditions = self.s.mesure_m6(essai)
        self.assertEqual(
            ["PiP not entered", "no", "not measured", "no"],
            [detail for _nom, _ok, detail in conditions],
        )
        self.assertEqual([None] * 4, [ok for _nom, ok, _detail in conditions])
        ecran = [str(c.args[0]) for c in affiche.call_args_list if c.args]
        attentes = [ligne for ligne in ecran if ligne.startswith("waiting for")]
        self.assertEqual(1, len(attentes))
        self.assertIn(f"at most {self.s.M6_ATTENTE} s", attentes[0])
        self.assertIn("then tap the Hang up icon", attentes[0])
        self.assertGreaterEqual(horloge.t, self.s.M6_ATTENTE)
        essai.pair.run.assert_called_with("hangup")

    def test_m6_ctrl_c_while_waiting_reaches_main(self):
        horloge = Horloge()
        essai = self.essai_m6(horloge, [], [])

        def dormir(_secondes):
            raise KeyboardInterrupt

        essai.sleep = dormir
        with mock.patch("builtins.print"), self.assertRaises(KeyboardInterrupt):
            self.s.mesure_m6(essai)

    def test_m6_frames_need_two_numeric_lines_inside_the_interval(self):
        lignes = [
            {"kind": "stats", "t": 5000, "in": 0, "hote": 5.0},
            self.stats_video(10.0, None),
            self.stats_video(20.0, True),
            self.stats_video(30.0, 40),
            self.stats_video(40.0, 90),
            self.stats_video(50.0, 500),
        ]
        self.assertEqual((50, 10.0), self.s.images_decodees(lignes, 0.0, 45.0))
        self.assertIsNone(self.s.images_decodees(lignes, 0.0, 35.0))
        self.assertIsNone(self.s.images_decodees(lignes[:3], 0.0, 60.0))
        self.assertIsNone(
            self.s.entree_pip([{"kind": "pip_mode", "active": "true", "hote": 1.0}], 0)
        )

    def test_m6_frames_read_the_stats_line_as_the_app_writes_it(self):
        def console(t_ms, images):
            corps = (
                f'{{"t":{t_ms},"kind":"stats","in":0,"inE":0,"out":0,"lost":0,'
                '"srcLevel":null,"srcE":null,"outE":null,'
                f'"videoFramesDecoded":{images},"micMuted":false,'
                '"micEnabled":true,"micState":"live"}'
            )
            return (
                "1700000000.123  4242  4242 I Capacitor/Console: File: "
                f"https://localhost/assets/index.js - Line 7 - Msg: [spike] {corps}"
            )

        lignes = []
        for hote, images in ((10.0, "null"), (20.0, 150), (30.0, 450)):
            e = self.s.parse_spike_line(console(int(1000 * hote), images))
            e["hote"] = hote
            lignes.append(e)
        self.assertEqual((300, 10.0), self.s.images_decodees(lignes, 0.0, 35.0))
        ancien = [
            {"kind": "stats", "t": 10000, "framesDecoded": 5, "hote": 10.0},
            {"kind": "stats", "t": 20000, "framesDecoded": 25, "hote": 20.0},
        ]
        self.assertEqual((20, 10.0), self.s.images_decodees(ancien, 0.0, 25.0))

    def essai_appel(self, horloge, invitations, journal):
        """Un Essai sur le canal 4 dont le pair met une seconde à appeler
        et reçoit déjà ; le logcat rend les lignes `invite` d'`invitations`,
        (instant de réception, canal), reçues à partir de l'instant
        demandé. `journal` reçoit, dans l'ordre, ("call" ou "hangup",
        instant), ("depuis", instant demandé au logcat) et ("ask", invite) ;
        une consigne reçoit Entrée."""
        pair = mock.Mock()
        pair.audio.return_value = (50, 0.2, True)

        def commande(nom, **_args):
            journal.append((nom, horloge.t))
            if nom == "call":
                horloge.dormir(1.0)
            return {}

        pair.run.side_effect = commande
        lignes = [
            {"kind": "invite", "channelId": canal, "session": 9, "hote": hote}
            for hote, canal in invitations
        ]

        def evenements(depuis=None):
            journal.append(("depuis", depuis))
            return [e for e in lignes if depuis is None or e["hote"] >= depuis]

        logcat = mock.Mock()
        logcat.evenements.side_effect = evenements

        def ask(invite):
            journal.append(("ask", invite))
            return ""

        return self.s.Essai(
            pair,
            logcat,
            4,
            "0123456789ABCDEF",
            run=lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, "", ""),
            ask=ask,
            vider=lambda: None,
            sleep=horloge.dormir,
            clock=horloge,
        )

    def test_peer_call_asks_to_answer_once_the_invite_is_seen(self):
        horloge = Horloge()
        horloge.t = 100.0
        journal = []
        essai = self.essai_appel(horloge, [(103.0, 4)], journal)
        with mock.patch("builtins.print"):
            essai.appel_du_pair("voice")
        commandes = [nom for nom, _t in journal if nom in ("call", "hangup")]
        self.assertEqual(["call"], commandes)
        invites = [i for nom, i in journal if nom == "ask"]
        self.assertEqual(1, len(invites))
        self.assertIn("Answer last invite", invites[0])
        self.assertLess(horloge.t, 100.0 + self.s.ATTENTE_INVITATION)
        self.assertEqual("call connected (peer -> phone, voice)", essai.lignes[-1])

    def test_peer_call_marks_logcat_before_calling(self):
        """L'invitation reçue pendant la requête d'appel du pair compte :
        l'instant demandé au logcat est pris avant l'appel."""
        horloge = Horloge()
        horloge.t = 100.0
        journal = []
        essai = self.essai_appel(horloge, [(100.5, 4)], journal)
        with mock.patch("builtins.print"):
            essai.appel_du_pair("video")
        depuis = [i for nom, i in journal if nom == "depuis"]
        self.assertTrue(depuis)
        self.assertEqual({100.0}, set(depuis))
        self.assertTrue([i for nom, i in journal if nom == "ask"])

    def test_peer_call_refuses_an_invite_on_another_channel(self):
        horloge = Horloge()
        journal = []
        essai = self.essai_appel(horloge, [(2.0, 9)], journal)
        with (
            mock.patch("builtins.print"),
            self.assertRaises(self.s.Refus) as e,
        ):
            essai.appel_du_pair("voice")
        self.assertEqual(
            "the phone received the invitation on channel 9, not on the call's"
            " channel 4: check the account and the channel of the page, then run"
            " the measure again",
            str(e.exception),
        )
        self.assertEqual(
            ["call", "hangup"],
            [nom for nom, _t in journal if nom in ("call", "hangup")],
        )
        self.assertFalse([i for nom, i in journal if nom == "ask"])
        self.assertGreaterEqual(horloge.t, self.s.ATTENTE_INVITATION)

    def test_peer_call_waits_past_an_invite_on_another_channel(self):
        """L'app note les invitations de tous ses comptes : celle d'un autre
        canal, arrivée d'abord, n'arrête pas l'attente de celle de l'appel."""
        horloge = Horloge()
        horloge.t = 100.0
        journal = []
        essai = self.essai_appel(horloge, [(101.0, 9), (104.0, 4)], journal)
        with mock.patch("builtins.print"):
            essai.appel_du_pair("voice")
        self.assertEqual(
            ["call"], [nom for nom, _t in journal if nom in ("call", "hangup")]
        )
        self.assertTrue([i for nom, i in journal if nom == "ask"])

    def test_peer_call_without_invite_hangs_up_and_refuses(self):
        attendu = {
            "en": (
                "the phone did not receive the invitation within 15 s: the app"
                " probably started before the bench; stop it, open it again on"
                " /debug/call-spike with the bench_phone account, then run the"
                " measure again"
            ),
            "fr": (
                "le téléphone n'a pas reçu l'invitation en 15 s : l'app a sans"
                " doute démarré avant le banc ; arrêtez-la, rouvrez-la sur"
                " /debug/call-spike avec le compte bench_phone, puis relancez la"
                " mesure"
            ),
        }
        for langue, texte in attendu.items():
            with self.subTest(langue=langue):
                _langue(self, langue)
                horloge = Horloge()
                journal = []
                essai = self.essai_appel(horloge, [], journal)
                with (
                    mock.patch("builtins.print"),
                    self.assertRaises(self.s.Refus) as e,
                ):
                    essai.appel_du_pair("voice")
                self.assertEqual(
                    [
                        texte,
                        "  adb -s 0123456789ABCDEF shell am force-stop"
                        " ca.erplibre.home",
                    ],
                    str(e.exception).splitlines(),
                )
                self.assertEqual(
                    ["call", "hangup"],
                    [nom for nom, _t in journal if nom in ("call", "hangup")],
                )
                self.assertFalse([i for nom, i in journal if nom == "ask"])
                self.assertGreaterEqual(horloge.t, 1.0 + self.s.ATTENTE_INVITATION)
                self.assertLess(horloge.t, 3.0 + self.s.ATTENTE_INVITATION)

    def test_m7_needs_both_sides(self):
        self.assertTrue(self.s.tenu(self.s.verdict_m7("a", 800, (800, 20.0))))
        self.assertFalse(self.s.tenu(self.s.verdict_m7("a", 800, None)))
        self.assertFalse(self.s.tenu(self.s.verdict_m7("a", 799, (900, 20.0))))

    def essai_invite(self, reponses, journal, horloge=None):
        """Un Essai dont `ask` rend `reponses` dans l'ordre et dont chaque
        appel, vider ou ask, s'inscrit dans `journal`."""
        reponses = iter(reponses)

        def ask(invite):
            journal.append(("ask", invite))
            return next(reponses)

        horloge = Horloge() if horloge is None else horloge
        return self.s.Essai(
            mock.Mock(),
            mock.Mock(),
            4,
            "0123456789ABCDEF",
            ask=ask,
            vider=lambda: journal.append(("vider", None)),
            sleep=horloge.dormir,
            clock=horloge,
        )

    def test_each_prompt_first_discards_pending_input(self):
        journal = []
        essai = self.essai_invite(["", "y"], journal)
        with contextlib.redirect_stdout(io.StringIO()):
            essai.faire("Press Call")
            self.assertTrue(essai.oui("tone?"))
        self.assertEqual(
            ["vider", "ask", "vider", "ask"], [genre for genre, _i in journal]
        )

    def test_unclear_answer_prints_a_hint_and_asks_again(self):
        journal = []
        essai = self.essai_invite(["", "maybe", "n"], journal)
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            self.assertFalse(essai.oui("tone?"))
        invites = [i for genre, i in journal if genre == "ask"]
        self.assertEqual(3, len(invites))
        self.assertEqual(3, sum(1 for genre, _i in journal if genre == "vider"))
        self.assertEqual(["    answer y or n"] * 2, sortie.getvalue().splitlines())
        self.assertEqual([], essai.lignes)

    @unittest.skipIf(termios is None, "termios absent")
    def test_discard_flushes_a_terminal_only(self):
        terminal = mock.Mock()
        terminal.isatty.return_value = True
        tube = mock.Mock()
        tube.isatty.return_value = False
        ferme = mock.Mock()
        ferme.isatty.side_effect = ValueError("I/O operation on closed file")
        with mock.patch.object(self.s.termios, "tcflush") as tcflush:
            self.s.vider_entree(terminal)
            tcflush.assert_called_once_with(terminal, self.s.termios.TCIFLUSH)
            tcflush.reset_mock()
            self.s.vider_entree(tube)
            self.s.vider_entree(ferme)
            tcflush.assert_not_called()
        erreur = self.s.termios.error(25, "Inappropriate ioctl for device")
        with mock.patch.object(self.s.termios, "tcflush", side_effect=erreur):
            self.s.vider_entree(terminal)
        with mock.patch.object(self.s, "termios", None):
            self.s.vider_entree(terminal)

    def test_discard_defaults_to_stdin(self):
        sans_terminal = mock.patch.object(sys, "stdin", None)
        with sans_terminal:
            self.s.vider_entree()
        if self.s.termios is None:
            return
        terminal = mock.Mock()
        terminal.isatty.return_value = True
        with (
            mock.patch.object(sys, "stdin", terminal),
            mock.patch.object(self.s.termios, "tcflush") as tcflush,
        ):
            self.s.vider_entree()
        tcflush.assert_called_once_with(terminal, self.s.termios.TCIFLUSH)

    def test_m1_questions_announce_each_wait(self):
        journal = []
        horloge = Horloge()
        essai = self.essai_invite(["y", "y", "n"], journal, horloge)
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            entendu = self.s.ecouter(essai, 0.0, 600)
        self.assertEqual({1.0: True, 5.0: True, 10.0: False}, entendu)
        self.assertEqual(600.0, horloge.t)
        self.assertEqual(
            [
                "waiting until minute 1 (about 60 s); typing now is ignored",
                "waiting until minute 5 (about 240 s); typing now is ignored",
                "waiting until minute 10 (about 300 s); typing now is ignored",
            ],
            sortie.getvalue().splitlines(),
        )
        self.assertEqual([], essai.lignes)

    def test_m4_run_announces_its_wait(self):
        journal = []
        essai = self.essai_invite([""], journal)
        essai.pair.audio.side_effect = [(100, 0.2, True), (3100, 0.2, True)]
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            delta, bornes = self.s.passage_arriere_plan(essai, "Press Home")
        self.assertEqual(3000, delta)
        self.assertEqual((0.0, float(self.s.M4_DUREE)), bornes)
        self.assertIn(
            f"waiting until the end of the {self.s.M4_DUREE} s run", sortie.getvalue()
        )

    def jouer_m4(self, lignes):
        """mesure_m4 sur un faux téléphone : chaque invite prend 5 s, les
        lignes `[spike]` `lignes` sont reçues aux instants de leur clé
        `hote`. Rend la ligne du passage ON. L'horloge : consigne ON à
        0 s, Entrée à 5 s, fin du passage à 65 s, consigne OFF à 65 s."""
        horloge = Horloge()

        def ask(_invite):
            horloge.dormir(5)
            return ""

        logcat = mock.Mock()
        logcat.evenements.side_effect = lambda depuis=None: [
            e for e in lignes if depuis is None or e["hote"] >= depuis
        ]
        pair = mock.Mock()
        pair.audio.side_effect = [(0, 0.2, True), (3000, 0.2, True)] * 2
        essai = self.s.Essai(
            pair,
            logcat,
            4,
            "0123456789ABCDEF",
            ask=ask,
            vider=lambda: None,
            sleep=horloge.dormir,
            clock=horloge,
        )
        with (
            mock.patch.object(essai, "preparer"),
            mock.patch.object(essai, "appel_du_telephone"),
            mock.patch.object(essai, "raccrocher"),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.s.mesure_m4(essai)
        (ligne,) = [x for x in essai.lignes if x.startswith("ON run")]
        return ligne

    def test_m4_finds_the_pause_logged_before_or_after_enter(self):
        for nom, hote in (("Home before Enter", 2.0), ("during the run", 30.0)):
            with self.subTest(nom):
                ligne = self.jouer_m4([{"kind": "webview_pause", "hote": hote}])
                self.assertEqual(
                    "ON run: +3000 packets, WebView pause logged: webview_pause",
                    ligne,
                )

    def test_m4_accepts_the_page_toggle_as_the_pause(self):
        ligne = self.jouer_m4([{"kind": "pause_webview", "pause": True, "hote": 1.0}])
        self.assertEqual(
            "ON run: +3000 packets, WebView pause logged: pause_webview", ligne
        )
        les_deux = self.jouer_m4(
            [
                {"kind": "pause_webview", "pause": True, "hote": 1.0},
                {"kind": "webview_pause", "hote": 3.0},
            ]
        )
        self.assertTrue(les_deux.endswith("pause_webview, webview_pause"))

    def test_m4_ignores_a_toggle_off_and_the_off_run(self):
        ligne = self.jouer_m4(
            [
                {"kind": "pause_webview", "pause": False, "hote": 1.0},
                {"kind": "webview_pause", "hote": 68.0},
                {"kind": "pause_webview", "pause": True, "hote": 90.0},
            ]
        )
        self.assertEqual("ON run: +3000 packets, WebView pause logged: no", ligne)

    def test_logcat_reads_without_clearing(self):
        argv = self.s.Logcat("0123456789ABCDEF").argv()
        self.assertEqual(["adb", "-s", "0123456789ABCDEF", "logcat"], argv[:4])
        self.assertNotIn("-c", argv)
        self.assertIn("SpikeCall:V", argv)
        self.assertIn("Capacitor/Console:V", argv)

    def test_help_needs_no_device(self):
        with mock.patch("sys.stdout"), self.assertRaises(SystemExit) as fin:
            self.s.main(["--help"])
        self.assertEqual(0, fin.exception.code)

    def test_refusals_say_how_to_start_the_bench(self):
        """Lancé d'un shell, le refus nomme l'onglet, la touche, l'entrée de
        TODO et la commande qui ouvre l'écran du banc."""
        _langue(self, "en")
        ecran = (
            "\n  bench screen: TODO › Execute › Mobile › Mobile test bench (TUI)"
            "\n  or, from the ERPLibre root: .venv.erplibre/bin/python"
            " script/todo/mobile_bench_tui.py"
        )
        self.assertEqual(
            "the bench Odoo does not answer on http://127.0.0.1:18069: start the"
            " bench (tab 1 Server, key s), then run the measure again" + ecran,
            _refus_du_banc(self, self.s),
        )
        self.assertEqual(
            "the bench web peer is not running: restart the bench (tab 1 Server,"
            " s stops it, s again starts it), then run the measure again" + ecran,
            _refus_du_banc(self, self.s, odoo=True),
        )

    def test_missing_chat_refusal_says_where_r_is(self):
        """Le refus nomme l'onglet et la touche qui remettent la base à
        zéro, dit ce que la remise à zéro perd, puis comment ouvrir
        l'écran."""
        _langue(self, "en")
        self.assertEqual(
            "mobile_bench has no bench_phone–bench_peer chat: reset the database"
            " (tab 1 Server, key r; it is copied again from the template, and"
            " what was written in it since is lost), then run the measure again"
            "\n  bench screen: TODO › Execute › Mobile › Mobile test bench (TUI)"
            "\n  or, from the ERPLibre root: .venv.erplibre/bin/python"
            " script/todo/mobile_bench_tui.py",
            _refus_sans_conversation(self, self.s),
        )

    def test_bench_screen_command_names_a_script_that_exists(self):
        """La commande qu'affiche le refus lance un fichier du dépôt."""
        for module in (self.s, _fumee()):
            with self.subTest(module=module.__name__):
                script = module.ECRAN_DU_BANC.split()[-1]
                self.assertTrue((RACINE / script).is_file(), script)


class TestCallsSpikeLangue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = _sonde()
        cls.source = (RACINE / "long_test" / "mobile_bench_calls_spike.py").read_text(
            encoding="utf-8"
        )

    def setUp(self):
        _langue(self, "fr")

    def cles(self):
        """Les clés littérales des appels t() du script, lues par l'AST :
        les chaînes concaténées sur plusieurs lignes y sont déjà jointes."""
        import ast

        return {
            n.args[0].value
            for n in ast.walk(ast.parse(self.source))
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "t"
            and n.args
            and isinstance(n.args[0], ast.Constant)
        }

    def test_speakerphone_detail_uses_the_verb_of_the_condition(self):
        lignes = [
            {"kind": "speakerphone", "on": True, "by": "telecom", "hote": 3.0},
            {"kind": "speakerphone", "on": False, "by": "corrected", "hote": 4.0},
        ]
        nom, tenue, detail = self.s.condition_haut_parleur("earpiece", lignes, 1.0)
        self.assertIn("baissé", nom)
        self.assertFalse(tenue)
        self.assertEqual(
            "drapeau levé (telecom, t=2.0 s), drapeau baissé (corrected, t=3.0 s)",
            detail,
        )
        self.assertEqual(
            "aucune ligne sco de l'app", self.s.condition_sco("bluetooth", [])[2]
        )

    def test_every_key_has_a_french_translation(self):
        cles = self.cles()
        self.assertGreater(len(cles), 50)
        sans = sorted(
            c for c in cles if not todo_i18n.TRANSLATIONS.get(c, {}).get("fr")
        )
        self.assertEqual([], sans)

    def test_every_t_call_takes_a_literal(self):
        """Une clé calculée échapperait à test_every_key_has_a_french_translation."""
        import ast

        for n in ast.walk(ast.parse(self.source)):
            if (
                isinstance(n, ast.Call)
                and isinstance(n.func, ast.Name)
                and n.func.id == "t"
            ):
                with self.subTest(ligne=n.lineno):
                    self.assertIsInstance(n.args[0], ast.Constant)

    def test_french_question_shows_o_n_and_accepts_oui(self):
        invites = []
        reponses = iter(["peut-être", "oui"])

        def ask(invite):
            invites.append(invite)
            return next(reponses)

        horloge = Horloge()
        essai = self.s.Essai(
            mock.Mock(),
            mock.Mock(),
            4,
            "0123456789ABCDEF",
            ask=ask,
            vider=lambda: None,
            sleep=horloge.dormir,
            clock=horloge,
        )
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            self.assertTrue(
                essai.oui(
                    todo_i18n.t("Do you hear the tone on the {route} only?").format(
                        route="speaker"
                    )
                )
            )
        self.assertEqual(
            "\a??? Entendez-vous la tonalité sur speaker seulement ? [o/n] ",
            invites[0],
        )
        self.assertEqual(["    répondre o ou n"], sortie.getvalue().splitlines())

    def test_french_verdict_line(self):
        conditions = self.s.verdict_m7(todo_i18n.t("peer calls phone"), 800, None)
        self.assertEqual(
            (
                "le pair appelle le téléphone : réception du pair >= 800 en 20 s",
                True,
                "+800",
            ),
            conditions[0],
        )
        self.assertEqual("aucune ligne stats", conditions[1][2])
        m2 = self.s.verdict_m2([], [], 600)
        self.assertEqual("0 pings, écart maximal s.o.", m2[0][2])

    def test_french_refusals_say_how_to_start_the_bench(self):
        ecran = (
            "\n  écran du banc : TODO › Exécution › Mobile › Banc d'essai mobile"
            " (TUI)\n  ou, depuis la racine d'ERPLibre : .venv.erplibre/bin/python"
            " script/todo/mobile_bench_tui.py"
        )
        self.assertEqual(
            "l'Odoo du banc ne répond pas sur http://127.0.0.1:18069 : démarrez"
            " le banc (onglet 1 Serveur, touche s), puis relancez la mesure" + ecran,
            _refus_du_banc(self, self.s),
        )
        self.assertEqual(
            "le pair web du banc ne tourne pas : redémarrez le banc (onglet 1"
            " Serveur, s l'arrête, s de nouveau le démarre), puis relancez la"
            " mesure" + ecran,
            _refus_du_banc(self, self.s, odoo=True),
        )

    def test_french_missing_chat_refusal_says_where_r_is(self):
        self.assertEqual(
            "mobile_bench n'a pas de conversation bench_phone–bench_peer :"
            " remettez la base à zéro (onglet 1 Serveur, touche r ; elle est"
            " recopiée du gabarit, et ce qui y a été écrit depuis est perdu),"
            " puis relancez la mesure"
            "\n  écran du banc : TODO › Exécution › Mobile › Banc d'essai mobile"
            " (TUI)\n  ou, depuis la racine d'ERPLibre : .venv.erplibre/bin/python"
            " script/todo/mobile_bench_tui.py",
            _refus_sans_conversation(self, self.s),
        )

    def test_french_m1_refusal(self):
        self.assertEqual(
            "passage hors de l'arrière-plan : l'écran s'est allumé à t=30 s (Awake)",
            self.s.ecart_etat(False, ("Awake", False, "S/FGS"), 30),
        )
        self.assertEqual(
            "passage hors de l'arrière-plan : l'app est revenue au premier plan"
            " à t=40 s (processus A/TPSL)",
            self.s.ecart_etat(False, ("Asleep", False, "A/TPSL"), 40),
        )

    def test_french_resets_agree_with_their_count(self):
        detail = self.s.detail_rms
        self.assertEqual(
            "100.0% de 60 fenêtres, aucune remise à zéro", detail(1.0, 60, 0)
        )
        self.assertEqual(
            "98.3% de 60 fenêtres, 1 remise à zéro", detail(59 / 60, 60, 1)
        )
        self.assertEqual(
            "88.3% de 60 fenêtres, 7 remises à zéro", detail(53 / 60, 60, 7)
        )

    def test_french_table_keeps_its_columns(self):
        releves = [
            (t, 50 * t, 0.2, 0.04 * (t if t < 15 else t - 15), (1 if t < 15 else 2,))
            for t in range(31)
        ]
        entete, *lignes = rendre_tableau(self.s, releves)
        self.assertIn("reparti", lignes[1].split())
        colonnes_alignees(self, entete, lignes, "âge (s)")

    def test_above_stays_a_fixed_token_in_french(self):
        ligne = self.s.ligne_condition(("x", False, "y"), porte=False)
        self.assertEqual("- ABOVE x: y — au-dessus de la cible (info)", ligne)
        self.assertEqual(
            "m4 : au-dessus de la cible (info)",
            self.s.bilan_mesure("m4", [("x", False, "y")]),
        )
        self.assertEqual("m3 : échouée", self.s.bilan_mesure("m3", [("x", False, "y")]))

    def test_stall_stays_a_fixed_token_in_french(self):
        on, off = self.s.verdict_m4(100, 200)
        self.assertEqual("+100 STALL", on[2])
        self.assertEqual(
            "+200 STALL: le défaut de l'app perd l'appel en arrière-plan", off[2]
        )
        self.assertTrue(
            self.s.ligne_condition(off, porte=False).startswith("- FAIL bascule OFF")
        )


if __name__ == "__main__":
    unittest.main()
