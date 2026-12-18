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
  juge ses conditions aux seuils du plan ; m1 et m2 ne comptent que le
  passage mesuré ; m3 juge des parts de relevés et le type exact du
  périphérique de communication courant ; m5 attend que l'ancienne
  connexion tombe, sinon refuse, puis chronomètre la nouvelle par son
  `id` ; logcat se lit sans être vidé ; chaque invite jette d'abord
  l'entrée frappée pendant l'attente, et seulement sur un terminal ; une
  réponse ni oui ni non affiche un rappel et repose la question ; une
  longue attente avant une question s'annonce ;
- (langue de la porte) chaque clé t() du script a sa traduction
  française ; en français, une question s'affiche avec [o/n], « oui »
  y répond, une condition se lit traduite, et STALL reste STALL. Les
  autres tests de la porte fixent l'anglais.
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

    def run(self, _commande, **_args):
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


def _sonde():
    """Le module des mesures de la porte, chargé par son chemin."""
    chemin = RACINE / "long_test" / "mobile_bench_calls_spike.py"
    spec = importlib.util.spec_from_file_location("mobile_bench_calls_spike", chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
        self.assertEqual(0.005, fen[1]["niveau"])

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
        releves = [(t, par_fenetre * t // 10, niveau) for t in range(0, 601)]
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
        self.assertFalse(self.s.tenu(self.m1(niveau=0.01)))
        self.assertFalse(self.s.tenu(self.m1(recus=28499)))
        self.assertFalse(self.s.tenu(self.m1(entendu=False)))
        self.assertFalse(self.s.tenu(self.m1(finale=None)))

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

    def test_m4_judges_only_the_default_run(self):
        self.assertTrue(self.s.tenu(self.s.verdict_m4(0, 2850)))
        self.assertFalse(self.s.tenu(self.s.verdict_m4(5000, 2849)))

    def test_m5_takes_the_median(self):
        conditions = self.s.verdict_m5(
            [(1.0, 2.0), (9.0, 2.5), (2.0, None), (3.0, 3.0), (1.5, 9.0)]
        )
        self.assertTrue(self.s.tenu(conditions))
        self.assertIn("median 2.00 s over 5/5", conditions[0][2])
        self.assertFalse(self.s.tenu(self.s.verdict_m5([(None, None)])))

    def essai_m5(self, pair, horloge):
        logcat = mock.Mock()
        logcat.evenements.return_value = [
            {"kind": "activity_create", "t": 1000, "hote": 0.0},
            {"kind": "first_audio", "t": 2500, "hote": 0.0},
        ]

        def run(argv, **_kw):
            if "pidof" in argv:
                pair.fermer()
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="")
            if "am" in argv:
                pair.lancer()
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        return self.s.Essai(
            pair,
            logcat,
            4,
            "0123456789ABCDEF",
            run=run,
            ask=lambda _q: "",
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

    def test_m5_refuses_a_peer_without_connection_ids(self):
        with self.assertRaises(self.s.Refus):
            self.s.ids_connexions([{"iceConnectionState": "failed"}])
        self.assertEqual(set(), self.s.ids_connexions([]))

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
            delta, _debut = self.s.passage_arriere_plan(essai, "Press Home")
        self.assertEqual(3000, delta)
        self.assertIn(
            f"waiting until the end of the {self.s.M4_DUREE} s run", sortie.getvalue()
        )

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

    def test_stall_stays_a_fixed_token_in_french(self):
        on, off = self.s.verdict_m4(100, 200)
        self.assertEqual("+100 STALL", on[2])
        self.assertEqual("+200 STALL (compte comme M1)", off[2])


if __name__ == "__main__":
    unittest.main()
