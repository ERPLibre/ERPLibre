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
- (processus) le répondeur écoute l'adresse LAN seule, au port du banc.
"""

import socket
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.todo import mobile_bench as mb  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
