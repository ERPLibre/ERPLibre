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
- (essai de fumée) le SDP raccourci garde les lignes de média et de sens.
"""

import importlib.util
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

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.todo import mobile_bench as mb  # noqa: E402
from script.todo import mobile_bench_callpeer as peer  # noqa: E402
from script.todo import mobile_bench_server as srv  # noqa: E402
from script.todo import mobile_bench_stun as stun  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
