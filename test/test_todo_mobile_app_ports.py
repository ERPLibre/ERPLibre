#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""TODO › Exécution › Mobile › Ports réseau des applis (adb).

Aucun adb ne part : chaque sortie de ss, de netstat, de /proc/net et de
`list packages -U` est un texte écrit ici, l'exécuteur est doublé. Les
paquets, numéros de série, uid et inodes sont inventés ; les adresses
viennent des blocs réservés à la documentation (RFC 5737).

Ce que ces tests gardent :

- `adresse:port` sous les formes de ss et de netstat : crochets, `*`,
  `%interface`, IPv4 dans IPv6 ;
- ss : l'en-tête, les états d'iproute2, l'uid absent qui vaut root quand
  `ino:` est là, la ligne de détails renvoyée à la ligne, le processus de
  `users:` ;
- netstat (toybox) : l'état vide d'un UDP non connecté, l'uid en nombre,
  le processus de -p ;
- /proc/net : les mots petit-boutistes en IPv4 et IPv6, les états en
  hexadécimal, un fichier absent ignoré ;
- les paquets : uid partagé, uid d'un autre utilisateur ramené à l'appId ;
- l'exposition, le propriétaire, le service et l'ordre : exposés d'abord ;
- le résumé par appli : un propriétaire par ligne, uid partagé réuni,
  hôtes distants comptés une fois, IPv4 dans IPv6 ramenée à IPv4, les plus
  exposées d'abord ;
- les sockets à l'état sans nom : gardés à part, regroupés, leurs ports en
  plages, montrés par la lettre u sans relire le téléphone ;
- le trafic : la seule section UID stats de dumpsys netstats, le réseau
  écrit en nom ou en nombre, le débogage du VPN et les étiquettes écartés,
  regroupé par propriétaire avec ses sockets, applis désinstallées et
  partage de connexion compris ;
- la lecture : ss d'abord, netstat puis /proc/net en repli seulement, cmd
  puis pm pour les paquets, puis le trafic, non lu sans arrêter l'entrée ;
  un appareil non autorisé sans liste de paquets, la durée de chaque
  lecture ;
- l'entrée : aucun appareil prêt, les tableaux, celui du trafic coupé et
  montré en entier par la lettre t, les avis que les sockets justifient, le
  français, l'entrée [19] du menu.
"""

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.argv = ["todo.py"]

from script.todo import mobile_adb, mobile_menu, todo_i18n  # noqa: E402
from script.todo import mobile_app_ports as ports  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

ADB = "/opt/inventé/platform-tools/adb"
SERIE = "PORTFAKE0001"
SERIE2 = "PORTFAKE0002"

DEVICES = f"""List of devices attached
{SERIE}            device usb:1-1 product:fauxprod model:PHONE_FAUX device:fauxdev transport_id:1
{SERIE2}           unauthorized usb:1-2 transport_id:2
"""

SS = """Netid State     Recv-Q Send-Q          Local Address:Port            Peer Address:Port Process
udp   UNCONN    0      0                     0.0.0.0:5353                 0.0.0.0:*     uid:10077 ino:40001 sk:1 <->
tcp   LISTEN    0      4                     0.0.0.0:5555                 0.0.0.0:*     uid:2000 ino:40002 sk:2 <->
tcp   LISTEN    0      50                  127.0.0.1:8080                 0.0.0.0:*     uid:10123 ino:40003 sk:3 <->
tcp   LISTEN    0      10                          *:7070                       *:*     ino:40004 sk:4 users:(("faux_daemon",pid=700,fd=9)) <->
tcp   ESTAB     0      0      [::ffff:192.0.2.10]:41000  [::ffff:198.51.100.7]:443
\t uid:10123 ino:40005 sk:5 <->
tcp   TIME-WAIT 0      0                  192.0.2.10:41002           198.51.100.7:443
tcp   LISTEN    0      50                    [::1]:9000                    [::]:*     uid:10200 ino:40006 sk:6 <->
"""

NETSTAT = """Active Internet connections (servers and established)
Proto Recv-Q Send-Q Local Address           Foreign Address         State       User       Inode       PID/Program Name
tcp        0      0 0.0.0.0:5555            0.0.0.0:*               LISTEN      2000       40002       -
tcp        0      0 127.0.0.1:8080          0.0.0.0:*               LISTEN      10123      40003       -
tcp6       0      0 ::ffff:192.0.2.10:41000 ::ffff:198.51.100.7:443 ESTABLISHED 10123      40005       4100/com.exemple.notes
tcp        0      0 192.0.2.10:41002        198.51.100.7:443        TIME_WAIT   0          0           -
udp        0      0 0.0.0.0:5353            0.0.0.0:*                           10077      40001       -
udp6       0      0 [::]:5353               [::]:*                              10077      40007       -
"""

_TCP = (
    "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when"
    " retrnsmt   uid  timeout inode"
)
_UDP = _TCP + " ref pointer drops"
_SUITE = "00000000:00000000 00:00000000 00000000"
PROC = f"""## tcp
{_TCP}
   0: 00000000:15B3 00000000:0000 0A {_SUITE}  2000        0 40002 1 0000000000000000 100 0 0 10 0
   1: 0100007F:1F90 00000000:0000 0A {_SUITE} 10123        0 40003 1 0000000000000000 100 0 0 10 0
   2: 0A0200C0:A028 076433C6:01BB 01 {_SUITE} 10123        0 40005 2 0000000000000000 20 4 30 10 -1
   3: 0A0200C0:A02A 076433C6:01BB 06 {_SUITE}     0        0 0 3 0000000000000000
## tcp6
{_TCP}
   0: 00000000000000000000000001000000:2328 00000000000000000000000000000000:0000 0A {_SUITE} 10200        0 40006 1 0000000000000000 100 0 0 10 0
   1: 0000000000000000FFFF00000100007F:1F91 00000000000000000000000000000000:0000 0A {_SUITE} 1010123        0 40008 1 0000000000000000 100 0 0 10 0
## udp
{_UDP}
 1200: 00000000:14E9 00000000:0000 07 {_SUITE} 10077        0 40001 2 0000000000000000 0
## udp6
cat: /proc/net/udp6: No such file or directory
"""

PAQUETS = """package:com.exemple.notes uid:10123
package:org.exemple.cartes uid:10077
package:com.exemple.partage uid:10200
package:com.exemple.partage.extension uid:10200
"""

# La sortie de TRAFFIC_ARGS : Dev et Xt stats (uid=-1) puis UID tag stats
# encadrent la section UID stats, seule lue. Le type de réseau y est écrit
# en nom (Android 11) ou en nombre (Android 13 : 1 Wi-Fi, 0 mobile).
_WIFI = (
    '[{type=WIFI, subType=0, networkId="exemple-wifi", metered=false,'
    " defaultNetwork=true}]"
)
_MOBILE = (
    "[{type=MOBILE, subType=COMBINED, subscriberId=000000..., metered=true,"
    " defaultNetwork=true}]"
)
NETSTATS = f"""Active interfaces:
Dev stats:
  Pending bytes: 100
  History since boot:
  ident={_WIFI} uid=-1 set=ALL tag=0x0
    NetworkStatsHistory: bucketDuration=3600
      st=1700000000 rb=900000000 rp=1 tb=900000000 tp=1 op=0
UID stats:
  Pending bytes: 100
  History since boot:
  ident={_WIFI} uid=10123 set=DEFAULT tag=0x0
    NetworkStatsHistory: bucketDuration=7200
      st=1700000000 rb=1000 rp=4 tb=200 tp=2 op=0
      st=1700007200 rb=1048576 rp=900 tb=0 tp=0 op=0
  ident={_WIFI} uid=10123 set=FOREGROUND tag=0x0
    NetworkStatsHistory: bucketDuration=7200
      st=1700000000 rb=3000 rp=5 tb=800 tp=5 op=0
  ident={_MOBILE} uid=10123 set=DEFAULT tag=0x0
    NetworkStatsHistory: bucketDuration=7200
      st=1700000000 rb=5000 rp=9 tb=700 tp=7 op=0
  ident={_WIFI} uid=1010123 set=DEFAULT tag=0x0
    NetworkStatsHistory: bucketDuration=7200
      st=1700000000 rb=24 rp=1 tb=0 tp=0 op=0
  ident=[{{type=1, ratType=COMBINED, wifiNetworkKey="exemple-wifi", metered=false, defaultNetwork=true, oemManaged=OEM_NONE, subId=-1}}] uid=10077 set=DEFAULT tag=0x0
    NetworkStatsHistory: bucketDuration=7200
      st=1700000000 rb=2048 rp=2 tb=1024 tp=1 op=0
  ident=[{{type=0, ratType=13, subscriberId=000000..., metered=true, defaultNetwork=true, oemManaged=OEM_NONE, subId=1}}] uid=10077 set=FOREGROUND tag=0x0
    NetworkStatsHistory: bucketDuration=7200
      st=1700000000 rb=512 rp=1 tb=256 tp=1 op=0
  ident={_WIFI} uid=2000 set=DBG_VPN_IN tag=0x0
    NetworkStatsHistory: bucketDuration=7200
      st=1700000000 rb=99999 rp=1 tb=99999 tp=1 op=0
  ident={_WIFI} uid=2000 set=DEFAULT tag=0x2a
    NetworkStatsHistory: bucketDuration=7200
      st=1700000000 rb=88888 rp=1 tb=88888 tp=1 op=0
  ident=[{{type=ETHERNET, subType=0, metered=false, defaultNetwork=false}}] uid=10200 set=DEFAULT tag=0x0
    NetworkStatsHistory: bucketDuration=7200
      st=1700000000 rb=300 rp=1 tb=100 tp=1 op=0
  ident={_WIFI} uid=-4 set=DEFAULT tag=0x0
    NetworkStatsHistory: bucketDuration=7200
      st=1700000000 rb=4096 rp=3 tb=0 tp=0 op=0
  ident={_MOBILE} uid=-5 set=DEFAULT tag=0x0
    NetworkStatsHistory: bucketDuration=7200
      st=1700000000 rb=8192 rp=6 tb=4096 tp=3 op=0
  ident={_WIFI} uid=10300 set=DEFAULT tag=0x0
    NetworkStatsHistory: bucketDuration=7200
      st=1700000000 rb=0 rp=0 tb=0 tp=0 op=0
UID tag stats:
  Pending bytes: 100
  History since boot:
  ident={_WIFI} uid=10123 set=DEFAULT tag=0x0
    NetworkStatsHistory: bucketDuration=7200
      st=1700000000 rb=777777777 rp=1 tb=777777777 tp=1 op=0
"""
NETSTATS_REFUSE = "Permission Denial: can't dump netstats from pid=1, uid=2000\n"

# Des sockets que netstat écrit UNKNOWN : un code d'état hors de sa table.
INCONNUS = """tcp        0      0 0.0.0.0:50002           0.0.0.0:*               UNKNOWN     1001       40011       -
tcp        0      0 0.0.0.0:50001           0.0.0.0:*               UNKNOWN     1001       40010       -
tcp        0      0 0.0.0.0:50003           0.0.0.0:*               UNKNOWN     1001       40012       -
tcp        0      0 0.0.0.0:50001           0.0.0.0:*               UNKNOWN     1001       40013       -
tcp        0      0 0.0.0.0:50007           0.0.0.0:*               UNKNOWN     1001       40014       -
udp        0      0 0.0.0.0:42000           0.0.0.0:*               UNKNOWN     1001       40015       -
tcp6       0      0 :::50004                :::*                    UNKNOWN     10123      40016       -
"""

SS_ABSENT = "/system/bin/sh: ss: inaccessible or not found\n"
NETLINK_REFUSE = "Cannot open netlink socket: Permission denied\n"
NON_AUTORISE = (
    "error: device unauthorized.\nThis adb server's $ADB_VENDOR_KEYS is not set\n"
)


class Resultat:
    def __init__(self, code, sortie, erreur=""):
        self.returncode = code
        self.stdout = sortie
        self.stderr = erreur


class FauxRun:
    """Double de subprocess.run : `reponses` associe les arguments après
    l'exécutable à (code, sortie[, erreur]). Retient chaque argv."""

    def __init__(self, reponses):
        self.reponses = dict(reponses)
        self.appels = []

    def __call__(self, argv, **_kw):
        self.appels.append(list(argv))
        cle = " ".join(argv[1:])
        if cle not in self.reponses:
            raise AssertionError(f"commande imprévue : {cle}")
        return Resultat(*self.reponses[cle])

    def commandes(self):
        return [" ".join(a[1:]) for a in self.appels]


def cle(serie, args):
    return " ".join(["-s", serie] + args)


CLE_SS = cle(SERIE, ports.SS_ARGS)
CLE_NETSTAT = cle(SERIE, ports.NETSTAT_ARGS)
CLE_PROC = cle(SERIE, ports.PROC_ARGS)
CLE_CMD = cle(SERIE, ports.PACKAGES_ARGS[0])
CLE_PM = cle(SERIE, ports.PACKAGES_ARGS[1])
CLE_TRAFIC = cle(SERIE, ports.TRAFFIC_ARGS)


class LesAdresses(unittest.TestCase):
    def test_endpoints_of_ss_and_netstat(self):
        for texte, attendu in (
            ("0.0.0.0:5555", ("0.0.0.0", 5555)),
            ("*:7070", ("*", 7070)),
            ("[::]:*", ("::", 0)),
            ("[::ffff:192.0.2.10]:41000", ("::ffff:192.0.2.10", 41000)),
            ("::ffff:192.0.2.10:41000", ("::ffff:192.0.2.10", 41000)),
            ("0.0.0.0%wlan0:67", ("0.0.0.0", 67)),
            ("[fe80::1]%wlan0:5353", ("fe80::1", 5353)),
            ("0.0.0.0:http", ("0.0.0.0", "http")),
        ):
            with self.subTest(texte=texte):
                self.assertEqual(attendu, ports.split_endpoint(texte))

    def test_proc_words_are_little_endian(self):
        self.assertEqual(
            ("127.0.0.1", 8080), ports.decode_proc_address("0100007F:1F90")
        )
        self.assertEqual(
            ("192.0.2.10", 41000), ports.decode_proc_address("0A0200C0:A028")
        )
        self.assertEqual(
            ("::1", 9000),
            ports.decode_proc_address("00000000000000000000000001000000:2328"),
        )
        self.assertEqual(
            ("::ffff:127.0.0.1", 8081),
            ports.decode_proc_address("0000000000000000FFFF00000100007F:1F91"),
        )


class Ss(unittest.TestCase):
    def test_states_uids_and_details(self):
        sockets = ports.parse_ss(SS)
        self.assertEqual(7, len(sockets))
        udp, adb, local, root, connexion, attente, v6 = sockets
        self.assertEqual(
            ("udp", "0.0.0.0", 5353, "UNCONN", 10077),
            (udp.proto, udp.address, udp.port, udp.state, udp.uid),
        )
        self.assertEqual((5555, "LISTEN", 2000), (adb.port, adb.state, adb.uid))
        # ss tait l'uid 0 : `ino:` sans `uid:` désigne root.
        self.assertEqual(
            ("*", 0, "faux_daemon"), (root.address, root.uid, root.program)
        )
        # Les détails renvoyés à la ligne complètent le socket précédent.
        self.assertEqual(
            ("ESTABLISHED", 10123, 443),
            (connexion.state, connexion.uid, connexion.remote_port),
        )
        self.assertEqual("::ffff:192.0.2.10", connexion.address)
        self.assertEqual(("TIME_WAIT", None), (attente.state, attente.uid))
        self.assertEqual(("::1", 9000, 10200), (v6.address, v6.port, v6.uid))
        self.assertEqual(
            ("127.0.0.1", 8080, 10123), (local.address, local.port, local.uid)
        )

    def test_no_header_reads_nothing(self):
        self.assertIsNone(ports.parse_ss(SS_ABSENT))
        self.assertIsNone(ports.parse_ss(""))


class Netstat(unittest.TestCase):
    def test_blank_udp_state_uid_and_program(self):
        sockets = ports.parse_netstat(NETSTAT)
        self.assertEqual(6, len(sockets))
        adb, _local, connexion, attente, udp, udp6 = sockets
        self.assertEqual(
            ("tcp", 5555, "LISTEN", 2000, ""),
            (adb.proto, adb.port, adb.state, adb.uid, adb.program),
        )
        self.assertEqual(
            ("tcp", "ESTABLISHED", "com.exemple.notes", 443),
            (
                connexion.proto,
                connexion.state,
                connexion.program,
                connexion.remote_port,
            ),
        )
        self.assertEqual("TIME_WAIT", attente.state)
        self.assertEqual(("udp", "UNCONN", 10077), (udp.proto, udp.state, udp.uid))
        self.assertEqual(("::", 5353), (udp6.address, udp6.port))

    def test_no_header_reads_nothing(self):
        self.assertIsNone(ports.parse_netstat("netstat: not found\n"))


class ProcNet(unittest.TestCase):
    def test_sections_states_and_missing_file(self):
        sockets = ports.parse_proc_net(PROC)
        self.assertEqual(7, len(sockets))
        adb = sockets[0]
        self.assertEqual(
            ("tcp", "0.0.0.0", 5555, "LISTEN", 2000),
            (adb.proto, adb.address, adb.port, adb.state, adb.uid),
        )
        connexion = sockets[2]
        self.assertEqual(
            ("ESTABLISHED", "198.51.100.7:443", 443),
            (connexion.state, connexion.remote, connexion.remote_port),
        )
        # Chaque code de tcp_states.h porte son nom.
        self.assertEqual("TIME_WAIT", sockets[3].state)
        self.assertFalse(ports.unnamed_state(sockets[3]))
        self.assertEqual(
            ("tcp", "::1", 9000),
            (sockets[4].proto, sockets[4].address, sockets[4].port),
        )
        self.assertEqual(1010123, sockets[5].uid)
        udp = sockets[6]
        self.assertEqual(
            ("udp", 5353, "UNCONN", 10077), (udp.proto, udp.port, udp.state, udp.uid)
        )

    def test_no_section_reads_nothing(self):
        self.assertIsNone(ports.parse_proc_net(NON_AUTORISE))

    def test_a_code_out_of_the_table_stays_hexadecimal(self):
        # 0x8A : le code de LISTEN avec un bit de plus.
        texte = (
            f"## tcp\n{_TCP}\n"
            f"   0: 00000000:C350 00000000:0000 8A {_SUITE}  1001        0 40020 1\n"
        )
        (socket,) = ports.parse_proc_net(texte)
        self.assertEqual("0x8A", socket.state)
        self.assertTrue(ports.unnamed_state(socket))


class LesPaquets(unittest.TestCase):
    def test_shared_uid_and_other_user(self):
        paquets = ports.parse_packages(
            PAQUETS + "package:com.exemple.double uid:10300,1010300\n"
        )
        self.assertEqual(
            ["com.exemple.partage", "com.exemple.partage.extension"], paquets[10200]
        )
        self.assertEqual(["com.exemple.double"], paquets[10300])
        self.assertEqual({}, ports.parse_packages("Error: unknown option -U\n"))


class LeProprietaire(unittest.TestCase):
    def test_owner_by_app_id(self):
        paquets = ports.parse_packages(PAQUETS)
        for uid, attendu in (
            (None, ("unknown", "")),
            (0, ("system", "root")),
            (1000, ("system", "system")),
            (2000, ("system", "shell")),
            (1066, ("system", "")),
            (10123, ("package", "com.exemple.notes")),
            # L'utilisateur 10 porte le même appId.
            (1010123, ("package", "com.exemple.notes")),
            (10999, ("unknown", "")),
            (99005, ("unknown", "")),
        ):
            with self.subTest(uid=uid):
                self.assertEqual(attendu, ports.owner(uid, paquets))
        self.assertEqual(("unknown", ""), ports.owner(10123, None))


class LExposition(unittest.TestCase):
    def test_exposure_of_addresses(self):
        for adresse, attendu in (
            ("*", "all"),
            ("0.0.0.0", "all"),
            ("::", "all"),
            ("::ffff:0.0.0.0", "all"),
            ("127.0.0.1", "loopback"),
            ("127.0.0.53", "loopback"),
            ("::1", "loopback"),
            ("::ffff:127.0.0.1", "loopback"),
            ("192.0.2.10", "address"),
            ("fe80::1", "address"),
            ("illisible", "address"),
        ):
            with self.subTest(adresse=adresse):
                self.assertEqual(attendu, ports.exposure(adresse))

    def test_service_and_order(self):
        sockets = ports.keep(ports.parse_ss(SS))
        sockets.sort(key=ports.sort_key)
        self.assertEqual(
            [5353, 5555, 7070, 8080, 9000, 41000], [s.port for s in sockets]
        )
        self.assertEqual(
            ["mDNS", "adb tcpip", "", "HTTP alt", "", "HTTPS"],
            [ports.service(s) for s in sockets],
        )
        self.assertNotIn("TIME_WAIT", [s.state for s in sockets])


class LeResumeParAppli(unittest.TestCase):
    def test_one_row_per_owner_most_exposed_first(self):
        sockets = ports.keep(ports.parse_ss(SS))
        # Une deuxième connexion de la même appli vers le même hôte, écrit
        # en IPv4 : un seul hôte distant ; une autre vers un autre hôte.
        sockets += [
            ports.Socket(
                "tcp",
                "192.0.2.10",
                41010,
                "ESTABLISHED",
                "198.51.100.7:443",
                443,
                1010123,
            ),
            ports.Socket(
                "tcp",
                "192.0.2.10",
                41011,
                "ESTABLISHED",
                "[2001:db8::5]:443",
                443,
                10123,
            ),
        ]
        resumes = ports.by_app(sockets, ports.parse_packages(PAQUETS))
        self.assertEqual(
            [
                ("package", "org.exemple.cartes", [10077], 1, 1, 0, 0),
                ("system", "root", [0], 1, 1, 0, 0),
                ("system", "shell", [2000], 1, 1, 0, 0),
                ("package", "com.exemple.notes", [10123, 1010123], 1, 0, 3, 2),
                (
                    "package",
                    "com.exemple.partage, com.exemple.partage.extension",
                    [10200],
                    1,
                    0,
                    0,
                    0,
                ),
            ],
            [
                (
                    r.kind,
                    r.name,
                    r.uids,
                    r.listening,
                    r.exposed,
                    r.established,
                    len(r.remotes),
                )
                for r in resumes
            ],
        )
        self.assertEqual({"198.51.100.7", "2001:db8::5"}, resumes[3].remotes)

    def test_unknown_uids_stay_apart(self):
        sockets = [
            ports.Socket("tcp", "0.0.0.0", 7001, "LISTEN", uid=10998),
            ports.Socket("tcp", "0.0.0.0", 7002, "LISTEN", uid=10999),
            ports.Socket("tcp", "0.0.0.0", 7003, "LISTEN", uid=None),
        ]
        resumes = ports.by_app(sockets, {})
        self.assertEqual([[], [10998], [10999]], [r.uids for r in resumes])
        self.assertEqual({"unknown"}, {r.kind for r in resumes})

    def test_unnamed_sockets_counted_by_owner(self):
        retenus = ports.keep(ports.parse_ss(SS))
        sans_nom = ports.parse_netstat("Proto\n" + INCONNUS)
        paquets = ports.parse_packages(PAQUETS)
        self.assertEqual({0}, {r.unnamed for r in ports.by_app(retenus, paquets)})
        resumes = ports.by_app(retenus, paquets, unnamed=sans_nom)
        # 1001 ne tient que des sockets sans nom d'état : sa ligne vient en
        # dernier, aucun autre compteur ne les prend.
        self.assertEqual(
            ("system", [1001], 0, 0, 0, 6),
            (
                resumes[-1].kind,
                resumes[-1].uids,
                resumes[-1].listening,
                resumes[-1].exposed,
                resumes[-1].established,
                resumes[-1].unnamed,
            ),
        )
        notes = next(r for r in resumes if r.name == "com.exemple.notes")
        self.assertEqual((1, 1, 1), (notes.listening, notes.established, notes.unnamed))


class LesEtatsSansNom(unittest.TestCase):
    def test_port_ranges(self):
        self.assertEqual(
            "7-9, 50012-50014, 50020, http",
            ports.port_ranges([50013, 8, "http", 50012, 7, 50020, 9, 50014, 8]),
        )
        self.assertEqual("", ports.port_ranges([]))

    def test_groups_by_proto_address_state_and_uid(self):
        sockets = [
            s
            for s in ports.parse_netstat("Proto\n" + INCONNUS)
            if ports.unnamed_state(s)
        ]
        groupes = ports.group_unnamed(sockets)
        self.assertEqual(
            [
                ("tcp", "0.0.0.0", "UNKNOWN", 1001, [50001, 50002, 50003, 50007], 5),
                ("tcp", "::", "UNKNOWN", 10123, [50004], 1),
                ("udp", "0.0.0.0", "UNKNOWN", 1001, [42000], 1),
            ],
            [(g.proto, g.address, g.state, g.uid, g.ports, g.count) for g in groupes],
        )
        self.assertEqual("50001-50003, 50007", ports.port_ranges(groupes[0].ports))


class LeTrafic(unittest.TestCase):
    def test_uid_stats_section_only(self):
        trafic = ports.parse_netstats(NETSTATS)
        self.assertEqual(
            {
                ("wifi", "rx"): 1052576,
                ("wifi", "tx"): 1000,
                ("mobile", "rx"): 5000,
                ("mobile", "tx"): 700,
            },
            trafic[10123],
        )
        self.assertEqual({("wifi", "rx"): 24, ("wifi", "tx"): 0}, trafic[1010123])
        self.assertEqual(
            {
                ("wifi", "rx"): 2048,
                ("wifi", "tx"): 1024,
                ("mobile", "rx"): 512,
                ("mobile", "tx"): 256,
            },
            trafic[10077],
        )
        self.assertEqual({("other", "rx"): 300, ("other", "tx"): 100}, trafic[10200])
        # Le décompte de débogage du VPN et une étiquette ne recomptent rien ;
        # Dev stats (uid=-1) et UID tag stats sont hors de la section.
        self.assertNotIn(2000, trafic)
        self.assertNotIn(-1, trafic)
        self.assertEqual({10123, 1010123, 10077, 10200, -4, -5, 10300}, set(trafic))

    def test_network_kind_by_name_or_number(self):
        for ident, reseau in (
            ("[{type=WIFI, subType=0}]", "wifi"),
            ("[{type=MOBILE_IMS, subType=COMBINED}]", "mobile"),
            ("[{type=1, ratType=COMBINED}]", "wifi"),
            ("[{type=0, ratType=13}]", "mobile"),
            ("[{type=11, ratType=COMBINED}]", "mobile"),
            ("[{type=17, ratType=COMBINED}]", "other"),
            ("[{type=BLUETOOTH, subType=0}]", "other"),
            ("[{type=WIFI, subType=0}, {type=MOBILE, subType=0}]", "mobile"),
            ("[[type=WIFI, subType=COMBINED]]", "wifi"),
        ):
            with self.subTest(ident=ident):
                self.assertEqual(reseau, ports.network_kind(ident))

    def test_no_section_reads_none(self):
        self.assertIsNone(ports.parse_netstats(NETSTATS_REFUSE))
        self.assertIsNone(ports.parse_netstats(""))
        vide = "UID stats:\n  Pending bytes: 0\n  History since boot:\nUID tag stats:\n"
        self.assertEqual({}, ports.parse_netstats(vide))

    def test_by_app_with_the_sockets_of_each(self):
        sockets = ports.keep(ports.parse_ss(SS))
        resumes = ports.traffic_by_app(
            ports.parse_netstats(NETSTATS), ports.parse_packages(PAQUETS), sockets
        )
        self.assertEqual(
            [
                ("package", "com.exemple.notes", [10123, 1010123], 1059300, 2),
                ("tethering", "", [-5], 12288, 0),
                ("removed", "", [-4], 4096, 0),
                ("package", "org.exemple.cartes", [10077], 3840, 1),
                (
                    "package",
                    "com.exemple.partage, com.exemple.partage.extension",
                    [10200],
                    400,
                    1,
                ),
            ],
            [(r.kind, r.name, r.uids, r.total, r.sockets) for r in resumes],
        )
        self.assertEqual([], ports.traffic_by_app(None, {}))


class LaLecture(unittest.TestCase):
    def test_ss_first(self):
        run = FauxRun(
            {CLE_SS: (0, SS), CLE_CMD: (0, PAQUETS), CLE_TRAFIC: (0, NETSTATS)}
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual([CLE_SS, CLE_CMD, CLE_TRAFIC], run.commandes())
        self.assertEqual("ss", releve.source)
        self.assertEqual(6, len(releve.sockets))
        self.assertEqual(["com.exemple.notes"], releve.packages[10123])

    def test_netstat_then_proc_as_fallbacks(self):
        run = FauxRun(
            {
                CLE_SS: (1, "", NETLINK_REFUSE),
                CLE_NETSTAT: (0, NETSTAT),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
            }
        )
        self.assertEqual("netstat", ports.read(SERIE, adb=ADB, run=run).source)
        run = FauxRun(
            {
                CLE_SS: (127, "", SS_ABSENT),
                CLE_NETSTAT: (127, "", "netstat: not found\n"),
                # Le dernier cat échoue sur udp6 : la boucle rend 1.
                CLE_PROC: (1, PROC),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
            }
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual(
            [CLE_SS, CLE_NETSTAT, CLE_PROC, CLE_CMD, CLE_TRAFIC], run.commandes()
        )
        self.assertEqual("proc", releve.source)
        self.assertEqual(6, len(releve.sockets))

    def test_ss_without_netlink_falls_back_to_netstat(self):
        # ss répond 0 mais sans netlink : liste partielle, sans uid, octets
        # bruts (décodés en U+FFFD) dans la colonne d'état.
        partiel = (
            SS.splitlines()[0] + "\n" + NETLINK_REFUSE
            + "udp    \ufffdC\ufffd{ 0      0      0.0.0.0:41000   0.0.0.0:*\n"
            + "udp    UNCONN     0      0      0.0.0.0:5353    0.0.0.0:*\n"
        )
        run = FauxRun(
            {
                CLE_SS: (0, partiel),
                CLE_NETSTAT: (0, NETSTAT),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
            }
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual([CLE_SS, CLE_NETSTAT, CLE_CMD, CLE_TRAFIC], run.commandes())
        self.assertEqual("netstat", releve.source)
        self.assertTrue(all(s.uid is not None for s in releve.sockets))

    def test_unnamed_states_are_kept_apart(self):
        run = FauxRun(
            {
                CLE_SS: (127, "", SS_ABSENT),
                CLE_NETSTAT: (0, NETSTAT + INCONNUS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
            }
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual(7, len(releve.unnamed))
        self.assertEqual({"UNKNOWN"}, {s.state for s in releve.unnamed})
        self.assertEqual(
            [42000, 50001, 50001, 50002, 50003, 50004, 50007],
            [s.port for s in releve.unnamed],
        )
        self.assertNotIn(50001, [s.port for s in releve.sockets])
        run = FauxRun(
            {CLE_SS: (0, SS), CLE_CMD: (0, PAQUETS), CLE_TRAFIC: (0, NETSTATS)}
        )
        self.assertEqual([], ports.read(SERIE, adb=ADB, run=run).unnamed)

    def test_each_read_is_timed(self):
        run = FauxRun(
            {CLE_SS: (0, SS), CLE_CMD: (0, PAQUETS), CLE_TRAFIC: (0, NETSTATS)}
        )
        horloge = iter([10.0, 11.5, 12.0, 12.25, 13.0, 13.75]).__next__
        releve = ports.read(SERIE, adb=ADB, run=run, horloge=horloge)
        self.assertEqual(
            (1.5, 0.25, 0.75),
            (releve.ports_s, releve.packages_s, releve.traffic_s),
        )
        run = FauxRun(
            {
                CLE_SS: (124, "timeout"),
                CLE_NETSTAT: (124, "timeout"),
                CLE_PROC: (124, "timeout"),
            }
        )
        horloge = iter([0.0, 90.0]).__next__
        releve = ports.read(SERIE, adb=ADB, run=run, horloge=horloge)
        self.assertEqual((90.0, 0.0), (releve.ports_s, releve.packages_s))
        self.assertIsNone(releve.source)
        self.assertEqual("timeout", releve.error)

    def test_a_raw_state_reads_unknown(self):
        partiel = (
            SS.splitlines()[0] + "\n"
            + "udp    \ufffdC\ufffd{ 0      0      0.0.0.0:41000   0.0.0.0:*\n"
        )
        self.assertEqual(["UNKNOWN"], [s.state for s in ports.parse_ss(partiel)])

    def test_an_empty_ss_list_falls_back(self):
        entete = SS.splitlines()[0] + "\n"
        run = FauxRun(
            {
                CLE_SS: (0, entete),
                CLE_NETSTAT: (0, NETSTAT.split("tcp ")[0]),
                CLE_PROC: (0, "## tcp\n" + _TCP + "\n"),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
            }
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual("proc", releve.source)
        self.assertEqual([], releve.sockets)

    def test_traffic_after_the_packages_and_unread_on_refusal(self):
        run = FauxRun(
            {CLE_SS: (0, SS), CLE_CMD: (0, PAQUETS), CLE_TRAFIC: (0, NETSTATS)}
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual(1048576 + 1000 + 3000, releve.traffic[10123][("wifi", "rx")])
        for reponse in ((0, NETSTATS_REFUSE), (124, "timeout"), (1, "", "Error\n")):
            with self.subTest(reponse=reponse):
                run = FauxRun(
                    {CLE_SS: (0, SS), CLE_CMD: (0, PAQUETS), CLE_TRAFIC: reponse}
                )
                releve = ports.read(SERIE, adb=ADB, run=run)
                self.assertIsNone(releve.traffic)
                self.assertEqual("ss", releve.source)
                self.assertEqual(6, len(releve.sockets))

    def test_pm_when_cmd_lists_nothing(self):
        run = FauxRun(
            {
                CLE_SS: (0, SS),
                CLE_CMD: (255, "", "cmd: Can't find service: package\n"),
                CLE_PM: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
            }
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual([CLE_SS, CLE_CMD, CLE_PM, CLE_TRAFIC], run.commandes())
        self.assertIn(10077, releve.packages)

    def test_unauthorized_device_reads_nothing(self):
        run = FauxRun(
            {
                CLE_SS: (1, "", NON_AUTORISE),
                CLE_NETSTAT: (1, "", NON_AUTORISE),
                CLE_PROC: (1, "", NON_AUTORISE),
            }
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual([CLE_SS, CLE_NETSTAT, CLE_PROC], run.commandes())
        self.assertIsNone(releve.source)
        self.assertIsNone(releve.packages)
        self.assertTrue(releve.error.startswith("error: device unauthorized."))


class Base(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "en"
        self.todo = TODO.__new__(TODO)

    def jouer(self, reponses, run):
        """(sortie, run, rendu) de l'entrée, `reponses` servant input()."""
        with (
            mock.patch.object(mobile_adb, "adb_path", return_value=ADB),
            mock.patch.object(mobile_adb.subprocess, "run", run),
            mock.patch("builtins.input", side_effect=list(reponses)),
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            rendu = self.todo._mobile_app_ports()
        return sortie.getvalue(), run, rendu


class LEntree(Base):
    def test_no_ready_device_reads_nothing(self):
        run = FauxRun(
            {"devices -l": (0, f"List of devices attached\n{SERIE2} unauthorized\n")}
        )
        sortie, run, rendu = self.jouer([], run)
        self.assertIsNone(rendu)
        self.assertEqual(["devices -l"], run.commandes())
        self.assertIn("No device ready.", sortie)

    def test_tables_advice_then_enter_reads_again_then_back(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
            }
        )
        sortie, run, rendu = self.jouer(["", "x", "0"], run)
        self.assertEqual(
            ["devices -l", CLE_SS, CLE_CMD, CLE_TRAFIC, CLE_SS, CLE_CMD, CLE_TRAFIC],
            run.commandes(),
        )
        self.assertEqual("ss", rendu.source)
        self.assertIn(f"Device: {SERIE} [USB] PHONE FAUX", sortie)
        self.assertIn("Listening ports, exposed first:", sortie)
        lignes = sortie.splitlines()
        premiere = next(i for i, l in enumerate(lignes) if "0.0.0.0:5353" in l)
        boucle = next(i for i, l in enumerate(lignes) if "127.0.0.1:8080" in l)
        self.assertLess(premiere, boucle)
        self.assertRegex(
            sortie,
            r"udp\s+0\.0\.0\.0:5353\s+network: every address\s+mDNS\s+10077"
            r"\s+org\.exemple\.cartes",
        )
        self.assertRegex(
            sortie, r"tcp\s+0\.0\.0\.0:5555 .*adb tcpip\s+2000\s+system \(shell\)"
        )
        self.assertRegex(sortie, r"\*:7070 .*0\s+system \(root\) \[faux_daemon\]")
        self.assertRegex(
            sortie,
            r"\[::1\]:9000\s+this phone only \(loopback\)\s+–\s+10200\s+"
            r"com\.exemple\.partage, com\.exemple\.partage\.extension",
        )
        self.assertIn("Established connections:", sortie)
        self.assertRegex(
            sortie,
            r"\[::ffff:192\.0\.2\.10\]:41000\s+\[::ffff:198\.51\.100\.7\]:443\s+HTTPS"
            r"\s+10123\s+com\.exemple\.notes",
        )
        self.assertIn("5 listening, 3 exposed to the network, 1 established.", sortie)
        self.assertIn("⚠ Exposed: other machines", sortie)
        self.assertIn("Loopback: reachable from this phone only", sortie)
        self.assertIn("adb over TCP listens on port 5555", sortie)
        # 5555 est à shell (2000) ; seul 7070, à root, est signalé.
        self.assertIn("should not expose listening sockets. Here: 7070.", sortie)
        self.assertIn("Read with ss -tuanpe.", sortie)
        self.assertIn("Unknown choice: x", sortie)
        self.assertNotIn("package list could not be read", sortie)

    def test_unreadable_packages_and_loopback_only(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, SS.splitlines()[0] + "\n" + SS.splitlines()[3] + "\n"),
                CLE_CMD: (1, "", "Error\n"),
                CLE_PM: (1, "", "Error\n"),
                CLE_TRAFIC: (1, "", "Error\n"),
            }
        )
        sortie, _run, _rendu = self.jouer(["0"], run)
        self.assertIn("unknown uid", sortie)
        self.assertIn("No established connection.", sortie)
        self.assertIn("1 listening, 0 exposed to the network, 0 established.", sortie)
        self.assertNotIn("⚠ Exposed", sortie)
        self.assertNotIn("5555", sortie)
        self.assertIn("The package list could not be read", sortie)
        self.assertIn(
            "⚠ No traffic reading: dumpsys netstats gave no UID stats section.", sortie
        )
        self.assertNotIn("Traffic by app", sortie)

    def test_unnamed_sockets_behind_the_letter_u(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (127, "", SS_ABSENT),
                CLE_NETSTAT: (0, NETSTAT + INCONNUS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
            }
        )
        sortie, run, rendu = self.jouer(["u", "0"], run)
        self.assertEqual("netstat", rendu.source)
        # u montre le relevé affiché : ni ss, ni netstat, ni paquets relus.
        self.assertEqual(
            ["devices -l", CLE_SS, CLE_NETSTAT, CLE_CMD, CLE_TRAFIC], run.commandes()
        )
        self.assertIn(
            "7 socket(s) in a state the phone does not name are left out of "
            "the tables (u lists them).",
            sortie,
        )
        avant, _, tableau = sortie.partition(
            "Sockets in a state the phone does not name, left out of the tables:"
        )
        self.assertNotIn("50001", avant)
        # Le tableau par appli les compte par propriétaire, en dernière
        # colonne.
        self.assertRegex(avant, r"Remote hosts\s+Unnamed state\n")
        self.assertRegex(avant, r"system \(radio\)\s+1001\s+0\s+0\s+0\s+0\s+6\n")
        self.assertRegex(avant, r"com\.exemple\.notes\s+10123\s+1\s+0\s+1\s+1\s+1\n")
        self.assertRegex(
            tableau,
            r"tcp\s+0\.0\.0\.0\s+5\s+UNKNOWN\s+1001\s+system \(radio\)"
            r"\s+50001-50003, 50007\n",
        )
        self.assertRegex(
            tableau, r"tcp\s+::\s+1\s+UNKNOWN\s+10123\s+com\.exemple\.notes\s+50004"
        )

    def test_the_prompt_offers_u_only_with_unnamed_sockets(self):
        for netstat, invite in (
            (
                NETSTAT + INCONNUS,
                "Enter: read again, u: sockets in an unnamed state, 0: back: ",
            ),
            (NETSTAT, "Enter: read again, 0: back: "),
        ):
            with self.subTest(invite=invite):
                run = FauxRun(
                    {
                        "devices -l": (0, DEVICES),
                        CLE_SS: (127, "", SS_ABSENT),
                        CLE_NETSTAT: (0, netstat),
                        CLE_CMD: (0, PAQUETS),
                        CLE_TRAFIC: (0, NETSTATS),
                    }
                )
                with (
                    mock.patch.object(mobile_adb, "adb_path", return_value=ADB),
                    mock.patch.object(mobile_adb.subprocess, "run", run),
                    mock.patch("builtins.input", side_effect=["u", "0"]) as saisie,
                    contextlib.redirect_stdout(io.StringIO()) as sortie,
                ):
                    self.todo._mobile_app_ports()
                self.assertEqual(invite, saisie.call_args_list[0][0][0])
                if netstat == NETSTAT:
                    self.assertIn("Unknown choice: u", sortie.getvalue())

    def test_summary_comes_first_with_the_durations(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
            }
        )
        sortie, _run, _rendu = self.jouer(["0"], run)
        resume = sortie.index("By app, the most exposed first:")
        self.assertLess(resume, sortie.index("Listening ports, exposed first:"))
        lignes = sortie[resume:].splitlines()
        self.assertRegex(
            lignes[1],
            r"App or process\s+UID\s+Listening\s+Exposed\s+Established\s+Remote hosts",
        )
        self.assertRegex(lignes[2], r"org\.exemple\.cartes\s+10077\s+1\s+1\s+0\s+0$")
        self.assertRegex(lignes[3], r"system \(root\)\s+0\s+1\s+1\s+0\s+0$")
        self.assertRegex(lignes[5], r"com\.exemple\.notes\s+10123\s+1\s+0\s+1\s+1$")
        # Sans socket à l'état sans nom, pas de colonne pour eux.
        self.assertNotIn("Unnamed state", sortie)
        self.assertRegex(
            sortie,
            r"⏱ Read on the phone in \d+\.\d s for the ports, \d+\.\d s for the"
            r" packages and \d+\.\d s for the traffic\.",
        )

    def test_traffic_between_the_summary_and_the_ports(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
            }
        )
        sortie, _run, _rendu = self.jouer(["0"], run)
        trafic = sortie.index(
            "📶 Traffic by app since the phone started, the largest first:"
        )
        self.assertLess(sortie.index("By app, the most exposed first:"), trafic)
        self.assertLess(trafic, sortie.index("Listening ports, exposed first:"))
        lignes = sortie[trafic:].splitlines()
        self.assertRegex(
            lignes[1],
            r"App or process\s+UID\s+Sockets\s+Wi-Fi ↓\s+Wi-Fi ↑\s+Mobile ↓"
            r"\s+Mobile ↑\s+Other ↓\s+Other ↑$",
        )
        self.assertRegex(
            lignes[2],
            r"com\.exemple\.notes\s+10123, 1010123\s+2\s+1\.0 MB\s+1000 B"
            r"\s+4\.9 kB\s+700 B\s+–\s+–$",
        )
        self.assertRegex(
            lignes[3], r"^    tethering\s+-5\s+–\s+–\s+–\s+8\.0 kB\s+4\.0 kB"
        )
        self.assertRegex(lignes[4], r"^    uninstalled apps\s+-4\s+–\s+4\.0 kB")
        self.assertRegex(lignes[6], r"10200\s+1\s+–\s+–\s+–\s+–\s+300 B\s+100 B$")
        # Les octets s'alignent à droite : la fin de « 1.0 MB » sous celle
        # de l'en-tête « Wi-Fi ↓ ».
        self.assertEqual(
            lignes[1].index("Wi-Fi ↓") + len("Wi-Fi ↓"),
            lignes[2].index("1.0 MB") + len("1.0 MB"),
        )
        self.assertIn(
            "↓ received, ↑ sent: Android's count since the phone started", sortie
        )
        self.assertNotIn("more owner(s) with traffic", sortie)
        self.assertNotIn("No app traffic counted", sortie)

    def test_traffic_cut_behind_the_letter_t(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
            }
        )
        with (
            mock.patch.object(TODO, "TRAFFIC_TOP", 2),
            mock.patch.object(mobile_adb, "adb_path", return_value=ADB),
            mock.patch.object(mobile_adb.subprocess, "run", run),
            mock.patch("builtins.input", side_effect=["t", "0"]) as saisie,
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            self.todo._mobile_app_ports()
        sortie = sortie.getvalue()
        self.assertEqual(
            "Enter: read again, t: all the traffic, 0: back: ",
            saisie.call_args_list[0][0][0],
        )
        # t montre le relevé affiché : ni ports, ni paquets, ni trafic relus.
        self.assertEqual(["devices -l", CLE_SS, CLE_CMD, CLE_TRAFIC], run.commandes())
        avant, _, tout = sortie.partition(
            "3 more owner(s) with traffic: t lists them all."
        )
        self.assertIn("tethering", avant)
        self.assertNotIn("uninstalled apps", avant)
        self.assertNotIn("org.exemple.cartes", avant.split("📶")[1])
        tableau = tout.split("📶")[1]
        for nom in ("com.exemple.notes", "tethering", "uninstalled apps"):
            self.assertIn(nom, tableau)
        self.assertRegex(tableau, r"org\.exemple\.cartes\s+10077\s+1\s+2\.0 kB")
        self.assertNotIn("more owner(s)", tableau)

    def test_no_traffic_counted(self):
        vide = "UID stats:\n  History since boot:\n"
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, vide),
            }
        )
        sortie, _run, _rendu = self.jouer(["t", "0"], run)
        self.assertIn(
            "No app traffic counted by Android since the phone started.", sortie
        )
        self.assertNotIn("Traffic by app", sortie)
        self.assertNotIn("No traffic reading", sortie)
        self.assertIn("Unknown choice: t", sortie)

    def test_french_labels_and_no_reading(self):
        todo_i18n._current_lang = "fr"
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (1, "", NON_AUTORISE),
                CLE_NETSTAT: (1, "", NON_AUTORISE),
                CLE_PROC: (1, "", NON_AUTORISE),
            }
        )
        sortie, _run, _rendu = self.jouer(["0"], run)
        self.assertIn("Aucune lecture des ports", sortie)
        self.assertIn("⚠ adb: error: device unauthorized.", sortie)
        self.assertRegex(sortie, r"⏱ Lu sur le téléphone en \d+\.\d s\.")
        self.assertNotIn("Par appli", sortie)

    def test_french_table(self):
        todo_i18n._current_lang = "fr"
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
            }
        )
        sortie, _run, _rendu = self.jouer(["0"], run)
        self.assertIn("Ports à l'écoute, les exposés d'abord :", sortie)
        self.assertRegex(
            sortie,
            r"Appli ou processus\s+UID\s+À l'écoute\s+Exposés\s+Établies"
            r"\s+Hôtes distants",
        )
        self.assertIn("réseau : toutes les adresses", sortie)
        self.assertIn("ce téléphone seul (boucle locale)", sortie)
        self.assertIn("système (shell)", sortie)
        self.assertIn("5 à l'écoute, 3 exposé(s) au réseau, 1 établie(s).", sortie)
        self.assertIn(
            "Trafic par appli depuis le démarrage du téléphone, les plus gros"
            " d'abord :",
            sortie,
        )
        self.assertRegex(
            sortie,
            r"Appli ou processus\s+UID\s+Sockets\s+Wi-Fi ↓\s+Wi-Fi ↑\s+Mobile ↓"
            r"\s+Mobile ↑\s+Autres ↓\s+Autres ↑",
        )
        self.assertRegex(sortie, r"1\.0 Mo\s+1000 o\s+4\.9 ko\s+700 o")
        self.assertIn("applis désinstallées", sortie)
        self.assertIn("partage de connexion", sortie)
        self.assertIn("↓ reçu, ↑ envoyé : décompte d'Android", sortie)
        self.assertRegex(
            sortie,
            r"⏱ Lu sur le téléphone en \d+\.\d s pour les ports, \d+\.\d s pour"
            r" les paquets et \d+\.\d s pour le trafic\.",
        )

    def test_menu_entry_19_dispatches(self):
        for langue, libelle in (
            ("fr", "[19] 🔌 Mobile - Ports réseau des applis (adb)"),
            ("en", "[19] 🔌 Mobile - Network ports of the apps (adb)"),
        ):
            with self.subTest(langue=langue):
                todo_i18n._current_lang = langue
                with (
                    mock.patch.object(
                        mobile_menu.click, "prompt", side_effect=["19", "0"]
                    ) as invite,
                    mock.patch.object(TODO, "_menu_header", return_value=""),
                    mock.patch.object(TODO, "_mobile_app_ports") as entree,
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    self.assertIs(False, self.todo.prompt_execute_mobile())
                entree.assert_called_once_with()
                self.assertIn(libelle, invite.call_args_list[0][0][0])


if __name__ == "__main__":
    unittest.main()
