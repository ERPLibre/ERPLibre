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
- les interfaces : adresses et routes par défaut d'ip, `lo` et `dummy*`
  écartés ; transport, DNS et réseau par défaut de dumpsys connectivity
  sous ses formes d'Android 9, 11 et 12 ; le genre d'après le nom ;
- les hôtes distants : boucle locale, réseau local (réseau d'une
  interface, plage privée ou de lien local) ou Internet ;
- les processus : colonnes de ps, fils du noyau, nom qui porte un blanc,
  noms d'uid que ps donne et qui l'emportent sur la table d'AOSP,
  regroupement par uid du système ou inconnu avec ses sockets ;
- la lecture : ss d'abord, netstat puis /proc/net en repli seulement, cmd
  puis pm pour les paquets, puis le trafic, les interfaces et les
  processus, chacun non lu sans arrêter l'entrée ;
  un appareil non autorisé sans liste de paquets, la durée de chaque
  lecture ;
- l'export : les adresses publiques remplacées par des étiquettes
  stables, le réseau de l'hôte distant gardé, le relevé reçu intact ; les
  données JSON sans numéro de série, les seuls paquets des uid du relevé,
  une lecture manquée à None ; la lettre e, le chemin par défaut sous
  cache/, l'extension tapée retirée, « n » qui garde les adresses, un
  fichier existant remplacé sur « o » seulement, les fichiers en 0600 et
  le dossier en 0700, un fichier qui ne s'écrit pas ;
- la comparaison : les sockets reconnus d'une source à l'autre, comptés
  comme un multiensemble ; à la relecture, la marque + des apparus, les
  ports fermés et les connexions parties nommés par le relevé précédent,
  aucune comparaison entre deux sources, un relevé sans source qui ne
  remplace pas le précédent ;
- l'entrée : aucun appareil prêt, les interfaces d'abord, le réseau de
  chaque hôte distant et leur décompte, les tableaux, celui du trafic coupé et
  montré en entier par la lettre t, les processus par la lettre p, les
  avis que les sockets justifient, le français, l'entrée [19] du menu.
"""

import ast
import contextlib
import io
import json
import sys
import tempfile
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

# La sortie de NETWORK_ARGS : `lo` et `dummy0` écartés, une adresse de
# lien local que le tableau tait quand l'interface en a d'autres, des
# routes par défaut avec et sans passerelle, une en double.
IP = """## addr
1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever preferred_lft forever
1: lo    inet6 ::1/128 scope host \\       valid_lft forever preferred_lft forever
3: dummy0    inet6 fe80::d/64 scope link \\       valid_lft forever preferred_lft forever
9: rmnet_data0    inet 198.51.100.66/30 scope global rmnet_data0\\       valid_lft forever preferred_lft forever
26: wlan0    inet 192.0.2.10/24 brd 192.0.2.255 scope global wlan0\\       valid_lft forever preferred_lft forever
26: wlan0    inet6 2001:db8:1::10/64 scope global dynamic noprefixroute \\       valid_lft 7000sec preferred_lft 3000sec
26: wlan0    inet6 fe80::10/64 scope link \\       valid_lft forever preferred_lft forever
40: tun0    inet 198.51.100.200/32 scope global tun0\\       valid_lft forever preferred_lft forever
## route
default dev dummy0 table 1003 proto static scope link
default via 192.0.2.1 dev wlan0 table 1026 proto static
default via 198.51.100.65 dev rmnet_data0 table 1009 proto static
default dev tun0 table 1040 proto static scope link
default via fe80::1 dev wlan0 table 1026 proto ra metric 1024 expires 1799sec hoplimit 64 pref medium
default via fe80::1 dev wlan0 table 1026 proto ra metric 1024 expires 1799sec hoplimit 64 pref medium
"""

# Des sockets liés à une adresse précise : deux d'un uid du système sur
# l'adresse de lien local du réseau mobile, un d'une appli sur celle du
# Wi-Fi, un sur l'adresse globale du Wi-Fi ; IP_LIEN donne au réseau
# mobile cette adresse de lien local.
SS_LIEN = SS + (
    "udp   UNCONN    0      0      [fe80::db8]:42001      *:*"
    "     uid:1000 ino:40031 sk:31 <->\n"
    "udp   UNCONN    0      0      [fe80::db8]:42002      *:*"
    "     uid:1000 ino:40032 sk:32 <->\n"
    "udp   UNCONN    0      0       [fe80::10]:6000       *:*"
    "     uid:10123 ino:40030 sk:30 <->\n"
    "tcp   LISTEN    0      50      192.0.2.10:8443       0.0.0.0:*"
    "     uid:10077 ino:40033 sk:33 <->\n"
)
IP_LIEN = IP.replace(
    "## route",
    "9: rmnet_data0    inet6 fe80::db8/64 scope link \\       valid_lft forever"
    " preferred_lft forever\n## route",
)

# La sortie de CONNECTIVITY_ARGS : NetworkAgentInfo d'Android 11 (ni{…}
# d'abord, DNS précédés de la barre), d'avant Android 10 (DNS sans barre)
# et d'Android 12 et suivants (network{…} d'abord) ; un lien empilé v4-
# du 464xlat sur le réseau mobile.
CONNECTIVITY = """NetworkProviders for: WifiNetworkFactory TelephonyNetworkFactory[0]

Active default network: 100

Current Networks:
  NetworkAgentInfo{ ni{[type: WIFI[], state: CONNECTED/CONNECTED, reason: (unspecified), extra: (none)]}  network{100}  nethandle{432902426637}  lp{{InterfaceName: wlan0 LinkAddresses: [ fe80::10/64,192.0.2.10/24,2001:db8:1::10/64 ] DnsAddresses: [ /192.0.2.1,/2001:db8:1::1 ] Domains: null MTU: 0 TcpBufferSizes: 524288,1048576 Routes: [ 0.0.0.0/0 -> 192.0.2.1 wlan0 mtu 0 ]}}  nc{[ Transports: WIFI Capabilities: NOT_METERED&INTERNET&VALIDATED]}  Score{60}  everValidated{true}}
    Requests: REQUEST:1 LISTEN:20 BACKGROUND_REQUEST:0 total:21
  NetworkAgentInfo{ ni{[type: MOBILE[LTE], state: CONNECTED/CONNECTED]}  network{101}  nethandle{437197393933}  lp{{InterfaceName: rmnet_data0 LinkAddresses: [ 198.51.100.66/30 ] DnsAddresses: [198.51.100.53,] Domains: null MTU: 1500 Routes: [ 0.0.0.0/0 -> 198.51.100.65 rmnet_data0 ] Stacked: [[{InterfaceName: v4-rmnet_data0 LinkAddresses: [ 192.0.2.4/32 ] DnsAddresses: [ ] Domains: null MTU: 0 Routes: [ ]}] ]}}  nc{[ Transports: CELLULAR Capabilities: INTERNET&NOT_RESTRICTED]}  Score{50}}
  NetworkAgentInfo{network{102}  handle{441492361229}  ni{VPN CONNECTED extra: }  Score(50 ; Policies : IS_VPN)  lp{{InterfaceName: tun0 LinkAddresses: [ 198.51.100.200/32 ] DnsAddresses: [ ] Domains: null MTU: 1400 Routes: [ 0.0.0.0/0 -> 0.0.0.0 tun0 ]}}  nc{[ Transports: VPN Capabilities: INTERNET&NOT_VPN_EXCLUDED]}}

Network Requests:
  uid/pid:1000/1500 asUid: 1000 activeRequest: null callbackRequest: 1 [NetworkRequest [ REQUEST id=1, [ Capabilities: INTERNET] ]]
"""
CONNECTIVITY_REFUSE = "Can't find service: connectivity\n"

# La sortie de PROCESS_ARGS : des fils du noyau sous root, deux processus
# du même nom, un uid d'une plage du constructeur que seul ps nomme, un
# uid que ps écrit en chiffres, un nom qui porte un blanc, les processus
# d'un paquet et d'un uid isolé.
PS = """  UID    PID USER           NAME
    0      1 root           init
    0      2 root           [kthreadd]
    0      3 root           [ksoftirqd/0]
    0    700 root           faux_daemon
 1000    800 system         system_server
 1000    801 system         exemple.hal@1.0-service
 1000    802 system         exemple.hal@1.0-service
 1020    900 mdnsr          mdnsd
 2000    950 shell          adbd
 2950    960 vendor_exemple exemple_vendord
 5050    970 5050           exemple worker
10123   4100 u0_a123        com.exemple.notes
10123   4101 u0_a123        com.exemple.notes:sync
99001   4200 u0_i1          com.exemple.notes:sandboxed_process0
"""
PS_REFUSE = "bad -o UID,PID,USER,NAME\n"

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


class FauxRunSuite(FauxRun):
    """FauxRun dont une réponse peut être une liste : chaque appel prend
    la suivante, la dernière servant ensuite."""

    def __call__(self, argv, **kw):
        reponse = self.reponses.get(" ".join(argv[1:]))
        if not isinstance(reponse, list):
            return super().__call__(argv, **kw)
        self.appels.append(list(argv))
        return Resultat(*(reponse.pop(0) if len(reponse) > 1 else reponse[0]))


def cle(serie, args):
    return " ".join(["-s", serie] + args)


CLE_SS = cle(SERIE, ports.SS_ARGS)
CLE_NETSTAT = cle(SERIE, ports.NETSTAT_ARGS)
CLE_PROC = cle(SERIE, ports.PROC_ARGS)
CLE_CMD = cle(SERIE, ports.PACKAGES_ARGS[0])
CLE_PM = cle(SERIE, ports.PACKAGES_ARGS[1])
CLE_TRAFIC = cle(SERIE, ports.TRAFFIC_ARGS)
CLE_RESEAU = cle(SERIE, ports.NETWORK_ARGS)
CLE_CONNECTIVITE = cle(SERIE, ports.CONNECTIVITY_ARGS)
CLE_PROCESSUS = cle(SERIE, ports.PROCESS_ARGS)
# Les interfaces, dumpsys connectivity et ps, lus après le trafic.
RESEAU = {
    CLE_RESEAU: (0, IP),
    CLE_CONNECTIVITE: (0, CONNECTIVITY),
    CLE_PROCESSUS: (0, PS),
}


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


class LeModule(unittest.TestCase):
    def test_annotations_name_only_classes_defined_above(self):
        # Python avant 3.14 évalue une annotation de champ à la définition
        # de la classe : une classe du module nommée sans guillemets doit
        # être définie plus haut, sinon l'import lève NameError.
        arbre = ast.parse(Path(ports.__file__).read_text(encoding="utf-8"))
        classes = {n.name for n in arbre.body if isinstance(n, ast.ClassDef)}
        vues = set()
        for noeud in arbre.body:
            if not isinstance(noeud, ast.ClassDef):
                continue
            for champ in noeud.body:
                if isinstance(champ, ast.AnnAssign) and isinstance(
                    champ.annotation, ast.Name
                ):
                    nom = champ.annotation.id
                    with self.subTest(classe=noeud.name, annotation=nom):
                        self.assertTrue(nom not in classes or nom in vues)
            vues.add(noeud.name)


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
            # Une plage du constructeur : aucun nom sans celui de ps.
            (2950, ("system", "")),
            (1066, ("system", "statsd")),
            (1040, ("system", "mediaex")),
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
            ("2001:db8::10", "address"),
            ("fe80::1", "link-local"),
            ("169.254.3.1", "link-local"),
            ("::ffff:169.254.3.1", "link-local"),
            ("illisible", "address"),
        ):
            with self.subTest(adresse=adresse):
                self.assertEqual(attendu, ports.exposure(adresse))

    def test_link_local_exposed_on_a_shared_link_only(self):
        liste = [
            ports.Interface("wlan0", "wifi", ["192.0.2.10/24", "fe80::10/64"]),
            ports.Interface("rmnet_data0", "mobile", ["fe80::db8/64"]),
            ports.Interface("tun0", "vpn", ["fe80::db9/64"]),
            ports.Interface("rndis0", "tethering", ["169.254.3.1/16"]),
            ports.Interface(
                "p2p-wlan0-0", ports.interface_kind("p2p-wlan0-0"), ["fe80::5/64"]
            ),
            ports.Interface(
                "aware_data0", ports.interface_kind("aware_data0"), ["fe80::6/64"]
            ),
        ]

        def ecoute(adresse, port=4000, etat=ports.UNCONN):
            return ports.Socket("udp", adresse, port, etat)

        for adresse, interface, attendu in (
            ("fe80::10", "wlan0", True),
            ("FE80::DB8", "rmnet_data0", False),
            ("fe80::db9", "tun0", False),
            ("169.254.3.1", "rndis0", True),
            ("::ffff:169.254.3.1", "rndis0", True),
            # Wi-Fi Direct et Wi-Fi Aware partagent leur lien.
            ("fe80::5", "p2p-wlan0-0", True),
            ("fe80::6", "aware_data0", True),
            ("fe80::dba", None, False),
            ("192.0.2.10", "wlan0", True),
            ("0.0.0.0", None, True),
            ("127.0.0.1", None, False),
        ):
            with self.subTest(adresse=adresse):
                trouvee = ports.address_interface(adresse, liste)
                self.assertEqual(interface, trouvee and trouvee.name)
                self.assertEqual(attendu, ports.exposed(ecoute(adresse), liste))
        # Sans les interfaces, le lien local ne compte pas ; une connexion
        # n'est jamais exposée.
        self.assertIsNone(ports.address_interface("fe80::10", None))
        self.assertFalse(ports.exposed(ecoute("fe80::10")))
        self.assertFalse(
            ports.exposed(ecoute("fe80::10", etat=ports.ESTABLISHED), liste)
        )
        # sort_key et by_app suivent les interfaces reçues.
        mobile, wifi = ecoute("fe80::db8", 4001), ecoute("fe80::10", 4002)
        self.assertEqual(
            [wifi, mobile],
            sorted([mobile, wifi], key=lambda s: ports.sort_key(s, liste)),
        )
        resume = ports.by_app([mobile, wifi], {}, interfaces=liste)[0]
        self.assertEqual((2, 1), (resume.listening, resume.exposed))
        self.assertEqual(0, ports.by_app([mobile, wifi], {})[0].exposed)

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


class LesInterfaces(unittest.TestCase):
    def test_addresses_and_default_routes(self):
        adresses, passerelles = ports.parse_ip(IP)
        self.assertEqual(
            ["192.0.2.10/24", "2001:db8:1::10/64", "fe80::10/64"], adresses["wlan0"]
        )
        self.assertEqual(["127.0.0.1/8", "::1/128"], adresses["lo"])
        self.assertEqual(["192.0.2.1", "fe80::1"], passerelles["wlan0"])
        self.assertEqual([""], passerelles["tun0"])
        self.assertEqual(["198.51.100.65"], passerelles["rmnet_data0"])
        # ip absent : la section existe sans aucune adresse.
        self.assertIsNone(ports.parse_ip("## addr\n## route\n"))
        self.assertIsNone(ports.parse_ip("error: device offline\n"))

    def test_connectivity_dns_transport_and_default(self):
        connectivite = ports.parse_connectivity(CONNECTIVITY)
        self.assertEqual("wlan0", connectivite.default)
        self.assertEqual(
            {
                "wlan0": ["192.0.2.1", "2001:db8:1::1"],
                "rmnet_data0": ["198.51.100.53"],
                "tun0": [],
            },
            connectivite.dns,
        )
        self.assertEqual(
            {"wlan0": "wifi", "rmnet_data0": "mobile", "tun0": "vpn"},
            connectivite.kinds,
        )
        # WIFI_AWARE se compare entier, distinct de WIFI.
        aware = (
            "Active default network: none\n\nCurrent Networks:\n"
            "  NetworkAgentInfo{ network{103}  lp{{InterfaceName: aware_data1"
            " LinkAddresses: [ fe80::7/64 ] DnsAddresses: [ ] Routes: [ ]}}"
            "  nc{[ Transports: WIFI_AWARE Capabilities: NOT_METERED]}}\n"
        )
        self.assertEqual(
            {"aware_data1": "wifi"}, ports.parse_connectivity(aware).kinds
        )
        sans_reseau = "Active default network: none\n\nCurrent Networks:\n"
        self.assertIsNone(ports.parse_connectivity(sans_reseau).default)
        self.assertEqual({}, ports.parse_connectivity(sans_reseau).dns)
        self.assertIsNone(ports.parse_connectivity(CONNECTIVITY_REFUSE))

    def test_interfaces_default_first_lo_and_dummy_left_out(self):
        liste = ports.interfaces(
            *ports.parse_ip(IP), ports.parse_connectivity(CONNECTIVITY)
        )
        self.assertEqual(
            [
                ("wlan0", "wifi", True),
                ("rmnet_data0", "mobile", False),
                ("tun0", "vpn", False),
            ],
            [(i.name, i.kind, i.default) for i in liste],
        )
        self.assertEqual(["192.0.2.1", "2001:db8:1::1"], liste[0].dns)
        sans = ports.interfaces(*ports.parse_ip(IP))
        self.assertEqual(["wlan0", "rmnet_data0", "tun0"], [i.name for i in sans])
        self.assertEqual({False}, {i.default for i in sans})
        self.assertEqual({None}, {i.dns for i in sans})
        # Le transport l'emporte sur le nom.
        connectivite = ports.Connectivity(kinds={"ccinet0": "mobile"})
        autre = ports.interfaces({"ccinet0": ["192.0.2.20/24"]}, {})
        self.assertEqual("other", autre[0].kind)
        lu = ports.interfaces({"ccinet0": ["192.0.2.20/24"]}, {}, connectivite)
        self.assertEqual("mobile", lu[0].kind)

    def test_interface_kind_by_name(self):
        for nom, genre in (
            ("wlan0", "wifi"),
            ("swlan0", "tethering"),
            ("ap0", "tethering"),
            ("rndis0", "tethering"),
            ("rmnet_data7", "mobile"),
            ("ccmni0", "mobile"),
            ("v4-rmnet_data0", "mobile"),
            ("tun0", "vpn"),
            ("eth0", "ethernet"),
            ("p2p0", "wifi"),
            ("p2p-wlan0-0", "wifi"),
            ("aware_data0", "wifi"),
            ("nan0", "wifi"),
            ("ifb0", "other"),
        ):
            with self.subTest(nom=nom):
                self.assertEqual(genre, ports.interface_kind(nom))

    def test_remote_hosts_classified(self):
        reseaux = ports.local_networks(ports.interfaces(*ports.parse_ip(IP)))
        self.assertIn(ports.ipaddress.ip_network("192.0.2.0/24"), reseaux)
        self.assertNotIn(ports.ipaddress.ip_network("127.0.0.0/8"), reseaux)
        for adresse, genre in (
            ("127.0.0.1", "loopback"),
            ("::1", "loopback"),
            ("::ffff:127.0.0.1", "loopback"),
            ("192.0.2.1", "local"),
            ("::ffff:192.0.2.1", "local"),
            ("2001:db8:1::99", "local"),
            ("fe80::99", "local"),
            ("ff02::fb", "local"),
            ("198.51.100.7", "internet"),
            ("2001:db8:2::7", "internet"),
            ("*", None),
        ):
            with self.subTest(adresse=adresse):
                self.assertEqual(genre, ports.remote_kind(adresse, reseaux))
        # Sans les réseaux des interfaces, seule une plage privée est locale.
        self.assertEqual("internet", ports.remote_kind("192.0.2.1"))
        self.assertEqual("local", ports.remote_kind("fe80::99"))


class LesProcessus(unittest.TestCase):
    def test_ps_columns_kernel_threads_and_no_header(self):
        processus = ports.parse_ps(PS)
        self.assertEqual(14, len(processus))
        self.assertEqual(ports.Process(0, 1, "root", "init"), processus[0])
        self.assertEqual(
            [True, True], [p.kernel for p in processus if p.name.startswith("[")]
        )
        self.assertFalse(processus[0].kernel)
        # Le nom, dernière colonne, garde son blanc.
        self.assertEqual("exemple worker", processus[10].name)
        self.assertIsNone(ports.parse_ps(PS_REFUSE))
        self.assertIsNone(ports.parse_ps(""))

    def test_uid_names_from_ps(self):
        noms = ports.uid_names(ports.parse_ps(PS))
        self.assertEqual(
            {
                0: "root",
                1000: "system",
                1020: "mdnsr",
                2000: "shell",
                2950: "vendor_exemple",
            },
            noms,
        )
        self.assertEqual({}, ports.uid_names(None))
        paquets = ports.parse_packages(PAQUETS)
        # Le nom que ps donne l'emporte sur la table, et nomme l'uid
        # qu'elle ne connaît pas ; un uid d'utilisateur 10 aussi.
        self.assertEqual(("system", "vendor_exemple"), ports.owner(2950, paquets, noms))
        self.assertEqual(
            ("system", "vendor_exemple"), ports.owner(1002950, paquets, noms)
        )
        self.assertEqual(
            ("system", "autre"), ports.owner(1066, paquets, {1066: "autre"})
        )
        self.assertEqual(("system", ""), ports.owner(5050, paquets, noms))
        self.assertEqual(
            ("package", "com.exemple.notes"), ports.owner(10123, paquets, noms)
        )

    def test_system_uids_follow_the_aosp_names(self):
        for uid, nom in (
            (1031, "mediadrm"),
            (1046, "mediacodec"),
            (1073, "network_stack"),
            (3003, "inet"),
            (9999, "nobody"),
        ):
            with self.subTest(uid=uid):
                self.assertEqual(nom, ports.SYSTEM_UIDS[uid])
        self.assertTrue(all(uid < ports.FIRST_APP_ID for uid in ports.SYSTEM_UIDS))

    def test_processes_by_uid_with_their_sockets(self):
        processus = ports.parse_ps(PS)
        paquets = ports.parse_packages(PAQUETS)
        sockets = ports.keep(ports.parse_ss(SS))
        noms = ports.uid_names(processus)
        groupes = ports.processes_by_uid(processus, paquets, sockets, noms)
        self.assertEqual(
            [
                ("system", "root", [0], 1),
                ("system", "shell", [2000], 1),
                ("system", "system", [1000], 0),
                ("system", "mdnsr", [1020], 0),
                ("system", "vendor_exemple", [2950], 0),
                ("system", "", [5050], 0),
                ("unknown", "", [99001], 0),
            ],
            [(g.kind, g.name, g.uids, g.sockets) for g in groupes],
        )
        root = groupes[0]
        self.assertEqual(["faux_daemon", "init"], root.processes)
        self.assertEqual(2, root.kernel)
        self.assertEqual(
            ["exemple.hal@1.0-service", "exemple.hal@1.0-service", "system_server"],
            groupes[2].processes,
        )
        self.assertEqual(
            ["com.exemple.notes:sandboxed_process0"], groupes[-1].processes
        )
        # Sans liste de paquets, les processus d'une appli passent sous un
        # uid inconnu.
        sans = ports.processes_by_uid(processus, None, sockets, noms)
        self.assertIn([10123], [g.uids for g in sans])
        self.assertEqual([], ports.processes_by_uid(None, paquets))


class LaLecture(unittest.TestCase):
    def test_ss_first(self):
        run = FauxRun(
            {
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
            }
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual(
            [CLE_SS, CLE_CMD, CLE_TRAFIC, CLE_RESEAU, CLE_CONNECTIVITE, CLE_PROCESSUS],
            run.commandes(),
        )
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
                **RESEAU,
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
                **RESEAU,
            }
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual(
            [
                CLE_SS,
                CLE_NETSTAT,
                CLE_PROC,
                CLE_CMD,
                CLE_TRAFIC,
                CLE_RESEAU,
                CLE_CONNECTIVITE,
                CLE_PROCESSUS,
            ],
            run.commandes(),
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
                **RESEAU,
            }
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual(
            [
                CLE_SS,
                CLE_NETSTAT,
                CLE_CMD,
                CLE_TRAFIC,
                CLE_RESEAU,
                CLE_CONNECTIVITE,
                CLE_PROCESSUS,
            ],
            run.commandes(),
        )
        self.assertEqual("netstat", releve.source)
        self.assertTrue(all(s.uid is not None for s in releve.sockets))

    def test_unnamed_states_are_kept_apart(self):
        run = FauxRun(
            {
                CLE_SS: (127, "", SS_ABSENT),
                CLE_NETSTAT: (0, NETSTAT + INCONNUS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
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
            {
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
            }
        )
        self.assertEqual([], ports.read(SERIE, adb=ADB, run=run).unnamed)

    def test_each_read_is_timed(self):
        run = FauxRun(
            {
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
            }
        )
        horloge = iter(
            [10.0, 11.5, 12.0, 12.25, 13.0, 13.75, 14.0, 14.5, 15.0, 15.125]
        ).__next__
        releve = ports.read(SERIE, adb=ADB, run=run, horloge=horloge)
        self.assertEqual(
            (1.5, 0.25, 0.75, 0.5, 0.125),
            (
                releve.ports_s,
                releve.packages_s,
                releve.traffic_s,
                releve.network_s,
                releve.processes_s,
            ),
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
                **RESEAU,
            }
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual("proc", releve.source)
        self.assertEqual([], releve.sockets)

    def test_traffic_after_the_packages_and_unread_on_refusal(self):
        run = FauxRun(
            {
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
            }
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual(1048576 + 1000 + 3000, releve.traffic[10123][("wifi", "rx")])
        for reponse in ((0, NETSTATS_REFUSE), (124, "timeout"), (1, "", "Error\n")):
            with self.subTest(reponse=reponse):
                run = FauxRun(
                    {
                        CLE_SS: (0, SS),
                        CLE_CMD: (0, PAQUETS),
                        CLE_TRAFIC: reponse,
                        **RESEAU,
                    }
                )
                releve = ports.read(SERIE, adb=ADB, run=run)
                self.assertIsNone(releve.traffic)
                self.assertEqual("ss", releve.source)
                self.assertEqual(6, len(releve.sockets))

    def test_interfaces_after_the_traffic_and_unread_on_refusal(self):
        run = FauxRun(
            {
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
            }
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual(
            [CLE_SS, CLE_CMD, CLE_TRAFIC, CLE_RESEAU, CLE_CONNECTIVITE, CLE_PROCESSUS],
            run.commandes(),
        )
        self.assertEqual("wlan0", releve.connectivity.default)
        self.assertEqual(
            ["wlan0", "rmnet_data0", "tun0"], [i.name for i in releve.interfaces]
        )
        for reseau, connectivite in (
            ((124, "timeout"), (124, "timeout")),
            ((1, "", "error: closed\n"), (0, CONNECTIVITY_REFUSE)),
            ((0, IP), (1, "", "Error\n")),
        ):
            with self.subTest(reseau=reseau, connectivite=connectivite):
                run = FauxRun(
                    {
                        CLE_SS: (0, SS),
                        CLE_CMD: (0, PAQUETS),
                        CLE_TRAFIC: (0, NETSTATS),
                        CLE_RESEAU: reseau,
                        CLE_CONNECTIVITE: connectivite,
                        CLE_PROCESSUS: (0, PS),
                    }
                )
                releve = ports.read(SERIE, adb=ADB, run=run)
                self.assertIsNone(releve.connectivity)
                self.assertEqual(reseau[0] == 0, releve.interfaces is not None)
                self.assertEqual(6, len(releve.sockets))
                self.assertIsNotNone(releve.traffic)

    def test_processes_last_and_unread_on_refusal(self):
        run = FauxRun(
            {
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
            }
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual(CLE_PROCESSUS, run.commandes()[-1])
        self.assertEqual(14, len(releve.processes))
        self.assertEqual("vendor_exemple", releve.names[2950])
        for reponse in ((0, PS_REFUSE), (124, "timeout"), (1, "", "Error\n")):
            with self.subTest(reponse=reponse):
                run = FauxRun(
                    {
                        CLE_SS: (0, SS),
                        CLE_CMD: (0, PAQUETS),
                        CLE_TRAFIC: (0, NETSTATS),
                        **RESEAU,
                        CLE_PROCESSUS: reponse,
                    }
                )
                releve = ports.read(SERIE, adb=ADB, run=run)
                self.assertIsNone(releve.processes)
                self.assertEqual({}, releve.names)
                self.assertEqual(6, len(releve.sockets))
                self.assertIsNotNone(releve.interfaces)

    def test_link_local_sorted_once_the_interfaces_are_read(self):
        # fe80::10 (6000) est au Wi-Fi : exposé, il passe avant 7070 ; le
        # lien local du réseau mobile (42001, 42002) reste après la boucle
        # locale, comme quand ip ne répond pas.
        for reseau, attendus in (
            ((0, IP_LIEN), [5353, 5555, 6000, 7070, 8443, 8080, 9000, 42001, 42002]),
            (
                (124, "timeout"),
                [5353, 5555, 7070, 8443, 6000, 8080, 9000, 42001, 42002],
            ),
        ):
            with self.subTest(reseau=reseau[0]):
                run = FauxRun(
                    {
                        CLE_SS: (0, SS_LIEN),
                        CLE_CMD: (0, PAQUETS),
                        CLE_TRAFIC: (0, NETSTATS),
                        **RESEAU,
                        CLE_RESEAU: reseau,
                    }
                )
                releve = ports.read(SERIE, adb=ADB, run=run)
                self.assertEqual(
                    attendus, [s.port for s in releve.sockets if s.listening]
                )

    def test_pm_when_cmd_lists_nothing(self):
        run = FauxRun(
            {
                CLE_SS: (0, SS),
                CLE_CMD: (255, "", "cmd: Can't find service: package\n"),
                CLE_PM: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
            }
        )
        releve = ports.read(SERIE, adb=ADB, run=run)
        self.assertEqual(
            [
                CLE_SS,
                CLE_CMD,
                CLE_PM,
                CLE_TRAFIC,
                CLE_RESEAU,
                CLE_CONNECTIVITE,
                CLE_PROCESSUS,
            ],
            run.commandes(),
        )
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
                **RESEAU,
            }
        )
        sortie, run, rendu = self.jouer(["", "x", "0"], run)
        self.assertEqual(
            [
                "devices -l",
                CLE_SS,
                CLE_CMD,
                CLE_TRAFIC,
                CLE_RESEAU,
                CLE_CONNECTIVITE,
                CLE_PROCESSUS,
                CLE_SS,
                CLE_CMD,
                CLE_TRAFIC,
                CLE_RESEAU,
                CLE_CONNECTIVITE,
                CLE_PROCESSUS,
            ],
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
            r"\[::ffff:192\.0\.2\.10\]:41000\s+\[::ffff:198\.51\.100\.7\]:443"
            r"\s+Internet\s+HTTPS\s+10123\s+com\.exemple\.notes",
        )
        self.assertIn("5 listening, 3 exposed to the network, 1 established.", sortie)
        self.assertIn("⚠ Exposed: other machines", sortie)
        self.assertIn("Loopback: reachable from this phone only", sortie)
        self.assertIn("adb over TCP listens on port 5555", sortie)
        # 5555 est à shell (2000) ; seul 7070, à root, est signalé.
        self.assertIn("should not expose listening sockets. Here: 7070.", sortie)
        self.assertNotIn("Link-local", sortie)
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
                **RESEAU,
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
                **RESEAU,
            }
        )
        sortie, run, rendu = self.jouer(["u", "0"], run)
        self.assertEqual("netstat", rendu.source)
        # u montre le relevé affiché : ni ss, ni netstat, ni paquets relus.
        self.assertEqual(
            [
                "devices -l",
                CLE_SS,
                CLE_NETSTAT,
                CLE_CMD,
                CLE_TRAFIC,
                CLE_RESEAU,
                CLE_CONNECTIVITE,
                CLE_PROCESSUS,
            ],
            run.commandes(),
        )
        self.assertIn(
            "7 socket(s) in a state the phone does not name: counted by app,"
            " left out of the port tables (u lists them).",
            sortie,
        )
        avant, _, tableau = sortie.partition(
            "Sockets in a state the phone does not name, left out of the port tables:"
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
                "Enter: read again, u: sockets in an unnamed state, p: processes of the system and unknown uids,"
                " e: export, 0: back: ",
            ),
            (
                NETSTAT,
                "Enter: read again, p: processes of the system and unknown uids, e: export, 0: back: ",
            ),
        ):
            with self.subTest(invite=invite):
                run = FauxRun(
                    {
                        "devices -l": (0, DEVICES),
                        CLE_SS: (127, "", SS_ABSENT),
                        CLE_NETSTAT: (0, netstat),
                        CLE_CMD: (0, PAQUETS),
                        CLE_TRAFIC: (0, NETSTATS),
                        **RESEAU,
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
                **RESEAU,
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
            r" packages, \d+\.\d s for the traffic, \d+\.\d s for the"
            r" interfaces and \d+\.\d s for the processes\.",
        )

    def test_traffic_between_the_summary_and_the_ports(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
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
                **RESEAU,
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
            "Enter: read again, t: all the traffic, p: processes of the system and unknown uids, e: export, 0: back: ",
            saisie.call_args_list[0][0][0],
        )
        # t montre le relevé affiché : ni ports, ni paquets, ni trafic relus.
        self.assertEqual(
            [
                "devices -l",
                CLE_SS,
                CLE_CMD,
                CLE_TRAFIC,
                CLE_RESEAU,
                CLE_CONNECTIVITE,
                CLE_PROCESSUS,
            ],
            run.commandes(),
        )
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
                **RESEAU,
            }
        )
        sortie, _run, _rendu = self.jouer(["t", "0"], run)
        self.assertIn(
            "No app traffic counted by Android since the phone started.", sortie
        )
        self.assertNotIn("Traffic by app", sortie)
        self.assertNotIn("No traffic reading", sortie)
        self.assertIn("Unknown choice: t", sortie)

    def test_interfaces_first_and_remote_networks(self):
        # Trois connexions de plus : vers la passerelle du Wi-Fi, vers la
        # boucle locale, et une deuxième vers le même hôte d'Internet.
        ss = SS + (
            "tcp   ESTAB     0      0        192.0.2.10:41010        192.0.2.1:8069"
            "  uid:10123 ino:40020 sk:20 <->\n"
            "tcp   ESTAB     0      0         127.0.0.1:41020        127.0.0.1:8080"
            "  uid:10200 ino:40021 sk:21 <->\n"
            "tcp   ESTAB     0      0        192.0.2.10:41030     198.51.100.7:443"
            "   uid:10077 ino:40022 sk:22 <->\n"
        )
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, ss),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
            }
        )
        sortie, _run, _rendu = self.jouer(["0"], run)
        interfaces = sortie.index("🌐 Network interfaces of the phone:")
        self.assertLess(interfaces, sortie.index("By app, the most exposed first:"))
        lignes = sortie[interfaces:].splitlines()
        self.assertRegex(
            lignes[1], r"Interface\s+Network\s+Default route\s+DNS\s+Addresses$"
        )
        # L'adresse de lien local se tait quand l'interface en a d'autres.
        self.assertRegex(
            lignes[2],
            r"wlan0\s+Wi-Fi \(default\)\s+192\.0\.2\.1, fe80::1\s+"
            r"192\.0\.2\.1, 2001:db8:1::1\s+192\.0\.2\.10/24, 2001:db8:1::10/64$",
        )
        self.assertRegex(
            lignes[3],
            r"rmnet_data0\s+Mobile\s+198\.51\.100\.65\s+198\.51\.100\.53\s+"
            r"198\.51\.100\.66/30$",
        )
        self.assertRegex(lignes[4], r"tun0\s+VPN\s+on link\s+–\s+198\.51\.100\.200/32$")
        self.assertRegex(
            sortie,
            r"192\.0\.2\.10:41010\s+192\.0\.2\.1:8069\s+local network\s+Odoo\s+",
        )
        self.assertRegex(
            sortie, r"127\.0\.0\.1:41020\s+127\.0\.0\.1:8080\s+loopback\s+HTTP alt"
        )
        self.assertRegex(
            sortie, r"192\.0\.2\.10:41030\s+198\.51\.100\.7:443\s+Internet"
        )
        # Deux connexions vers 198.51.100.7 : un seul hôte.
        self.assertIn(
            "Remote hosts: 1 on the Internet, 1 on the local network, 1 on the"
            " loopback.",
            sortie,
        )
        self.assertNotIn("No interface reading", sortie)
        self.assertNotIn("dumpsys connectivity could not be read", sortie)

    def test_link_local_named_by_its_interface(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, SS_LIEN),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
                CLE_RESEAU: (0, IP_LIEN),
            }
        )
        sortie, _run, _rendu = self.jouer(["0"], run)
        self.assertRegex(
            sortie,
            r"\[fe80::db8\]:42001\s+link-local · mobile data \(rmnet_data0\)"
            r"\s+–\s+1000\s+system",
        )
        self.assertRegex(sortie, r"\[fe80::10\]:6000\s+link-local · Wi-Fi \(wlan0\)")
        self.assertRegex(
            sortie, r"192\.0\.2\.10:8443\s+network: one address · Wi-Fi \(wlan0\)"
        )
        self.assertRegex(sortie, r"0\.0\.0\.0:5353\s+network: every address\s+mDNS")
        # Exposés : 5353, 5555, 7070, 6000 au Wi-Fi et 8443 ; le
        # lien local du réseau mobile ne l'est pas, ni pour l'avis contre
        # root et system, ni au tableau par appli.
        self.assertIn("9 listening, 5 exposed to the network, 1 established.", sortie)
        self.assertIn("should not expose listening sockets. Here: 7070.", sortie)
        self.assertRegex(sortie, r"system \(system\)\s+1000\s+2\s+0\s")
        self.assertIn(
            "\n  Link-local on mobile data or a VPN: reachable only from the other"
            " end of that link,",
            sortie,
        )
        self.assertNotIn("does not identify", sortie)
        self.assertIn(
            "\n  System sockets on the link-local address of mobile data: 42001,"
            " 42002 (operator: VoLTE/IMS calls, probably).",
            sortie,
        )
        todo_i18n._current_lang = "fr"
        run.appels.clear()
        sortie, _run, _rendu = self.jouer(["0"], run)
        self.assertIn("lien local · données mobiles (rmnet_data0)", sortie)
        self.assertIn("réseau : une adresse · Wi-Fi (wlan0)", sortie)
        self.assertIn(
            "Sockets du système sur l'adresse de lien local des données"
            " mobiles : 42001, 42002 (opérateur : appels VoLTE/IMS probablement).",
            sortie,
        )

    def test_link_local_on_unread_interfaces(self):
        # ip refusé : aucune interface ne porte les adresses de lien local,
        # qui se disent d'une interface inconnue, ne sont pas exposées et
        # ont leur ligne à part, sans la phrase du lien mobile.
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, SS_LIEN),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
                CLE_RESEAU: (124, "timeout"),
            }
        )
        sortie, _run, _rendu = self.jouer(["0"], run)
        self.assertRegex(
            sortie,
            r"\[fe80::db8\]:42001\s+link-local · unknown interface\s+–\s+1000",
        )
        self.assertRegex(sortie, r"\[fe80::10\]:6000\s+link-local · unknown interface")
        self.assertIn(
            "\n  Link-local on an interface the reading does not identify: 6000,"
            " 42001, 42002, reachable only by the devices on that link, which may"
            " be shared.",
            sortie,
        )
        self.assertNotIn("Link-local on mobile data or a VPN", sortie)
        self.assertNotIn("System sockets on the link-local address", sortie)
        self.assertIn("should not expose listening sockets. Here: 7070.", sortie)
        todo_i18n._current_lang = "fr"
        run.appels.clear()
        sortie, _run, _rendu = self.jouer(["0"], run)
        self.assertIn("lien local · interface inconnue", sortie)
        self.assertIn(
            "Lien local d'une interface que la lecture n'identifie pas : 6000,"
            " 42001, 42002,",
            sortie,
        )

    def test_unread_interfaces_and_connectivity(self):
        for reseau, connectivite, attendus, absents in (
            (
                (124, "timeout"),
                (124, "timeout"),
                ["⚠ No interface reading", "⚠ dumpsys connectivity could not be read"],
                ["🌐"],
            ),
            (
                (0, IP),
                (0, CONNECTIVITY_REFUSE),
                ["⚠ dumpsys connectivity could not be read", "🌐"],
                ["No interface reading", "(default)"],
            ),
            (
                (0, "## addr\n1: lo    inet 127.0.0.1/8 scope host lo\n## route\n"),
                (0, CONNECTIVITY),
                ["No active network interface besides the loopback."],
                ["🌐", "⚠ No interface reading", "could not be read"],
            ),
        ):
            with self.subTest(reseau=reseau, connectivite=connectivite):
                run = FauxRun(
                    {
                        "devices -l": (0, DEVICES),
                        CLE_SS: (0, SS),
                        CLE_CMD: (0, PAQUETS),
                        CLE_TRAFIC: (0, NETSTATS),
                        CLE_RESEAU: reseau,
                        CLE_CONNECTIVITE: connectivite,
                        CLE_PROCESSUS: (0, PS),
                    }
                )
                sortie, _run, _rendu = self.jouer(["0"], run)
                for texte in attendus:
                    self.assertIn(texte, sortie)
                for texte in absents:
                    self.assertNotIn(texte, sortie)
                # Sans les interfaces, 198.51.100.7 reste sur Internet.
                self.assertRegex(sortie, r"\[::ffff:198\.51\.100\.7\]:443\s+Internet")
                self.assertIn("Listening ports, exposed first:", sortie)
        # DNS non lu : « ? » dans sa colonne.
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                CLE_RESEAU: (0, IP),
                CLE_CONNECTIVITE: (0, CONNECTIVITY_REFUSE),
                CLE_PROCESSUS: (0, PS),
            }
        )
        sortie, _run, _rendu = self.jouer(["0"], run)
        self.assertRegex(sortie, r"wlan0\s+Wi-Fi\s+192\.0\.2\.1, fe80::1\s+\?\s+192")

    def test_processes_behind_the_letter_p(self):
        # Un socket de l'uid que seul ps nomme.
        ss = SS + (
            "tcp   LISTEN    0      10                   0.0.0.0:6000"
            "                 0.0.0.0:*     uid:2950 ino:40030 sk:30 <->\n"
        )
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, ss),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
            }
        )
        sortie, run, _rendu = self.jouer(["p", "0"], run)
        # p montre le relevé affiché : rien n'est relu.
        self.assertEqual(
            [
                "devices -l",
                CLE_SS,
                CLE_CMD,
                CLE_TRAFIC,
                CLE_RESEAU,
                CLE_CONNECTIVITE,
                CLE_PROCESSUS,
            ],
            run.commandes(),
        )
        avant, _, liste = sortie.partition(
            "Processes of the system uids and of the unknown uids:"
        )
        self.assertRegex(
            avant,
            r"0\.0\.0\.0:6000\s+network: every address\s+–\s+2950"
            r"\s+system \(vendor_exemple\)",
        )
        self.assertIn(
            "7 system or unknown uid(s) run 10 process(es) (p lists them).", avant
        )
        self.assertNotIn("faux_daemon, init", avant)
        lignes = [l.strip() for l in liste.splitlines() if l.strip()]
        self.assertEqual(
            [
                "0 system (root): 2 process(es), 1 socket(s)",
                "faux_daemon, init, 2 kernel thread(s)",
                "2000 system (shell): 1 process(es), 1 socket(s)",
                "adbd",
                "2950 system (vendor_exemple): 1 process(es), 1 socket(s)",
                "exemple_vendord",
                "1000 system (system): 3 process(es), 0 socket(s)",
                "exemple.hal@1.0-service ×2, system_server",
            ],
            lignes[:8],
        )
        self.assertIn("99001 unknown uid: 1 process(es), 0 socket(s)", lignes)
        self.assertNotIn("com.exemple.notes:sync", liste)

    def test_unread_processes(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
                CLE_PROCESSUS: (124, "timeout"),
            }
        )
        with (
            mock.patch.object(mobile_adb, "adb_path", return_value=ADB),
            mock.patch.object(mobile_adb.subprocess, "run", run),
            mock.patch("builtins.input", side_effect=["p", "0"]) as saisie,
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            self.todo._mobile_app_ports()
        sortie = sortie.getvalue()
        self.assertEqual(
            "Enter: read again, e: export, 0: back: ", saisie.call_args_list[0][0][0]
        )
        self.assertIn(
            "⚠ No process reading: ps gave no process list; the system uids keep"
            " the names of the Android source.",
            sortie,
        )
        self.assertIn("Unknown choice: p", sortie)
        self.assertIn("Listening ports, exposed first:", sortie)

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
                **RESEAU,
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
        self.assertIn("🌐 Interfaces réseau du téléphone :", sortie)
        self.assertRegex(
            sortie, r"Interface\s+Réseau\s+Route par défaut\s+DNS\s+Adresses"
        )
        self.assertIn("Wi-Fi (par défaut)", sortie)
        self.assertRegex(sortie, r"tun0\s+VPN\s+sur le lien")
        self.assertRegex(sortie, r"Adresse distante\s+Réseau distant\s+Service")
        self.assertIn(
            "Hôtes distants : 1 sur Internet, 0 sur le réseau local, 0 en boucle"
            " locale.",
            sortie,
        )
        self.assertIn("↓ reçu, ↑ envoyé : décompte d'Android", sortie)
        self.assertIn(
            "7 uid du système ou inconnu(s) font tourner 10 processus (p les liste).",
            sortie,
        )
        self.assertRegex(
            sortie,
            r"⏱ Lu sur le téléphone en \d+\.\d s pour les ports, \d+\.\d s pour"
            r" les paquets, \d+\.\d s pour le trafic, \d+\.\d s pour les"
            r" interfaces et \d+\.\d s pour les processus\.",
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


# Le relevé suivant de SS : 5555 fermé, 6100 ouvert, la connexion vers
# 198.51.100.7 partie et une autre vers 198.51.100.9 apparue.
SS_SUIVANT = SS.replace(
    "tcp   LISTEN    0      4                     0.0.0.0:5555                 0.0.0.0:*     uid:2000 ino:40002 sk:2 <->\n",
    "tcp   LISTEN    0      10                    0.0.0.0:6100                 0.0.0.0:*     uid:10123 ino:40040 sk:40 <->\n",
).replace("41000  [::ffff:198.51.100.7]", "41006  [::ffff:198.51.100.9]")


def releve_complet(**reponses):
    """Le relevé de SS et de toutes les lectures, `reponses` remplaçant
    celles de FauxRun."""
    run = FauxRun(
        {
            CLE_SS: (0, SS),
            CLE_CMD: (0, PAQUETS),
            CLE_TRAFIC: (0, NETSTATS),
            **RESEAU,
            **reponses,
        }
    )
    return ports.read(SERIE, adb=ADB, run=run)


class LExport(unittest.TestCase):
    def test_public_addresses_become_stable_labels(self):
        releve = releve_complet()
        masque = ports.mask_public(releve)
        wlan = next(i for i in masque.interfaces if i.name == "wlan0")
        self.assertEqual(["public-1/24", "public-2/64", "fe80::10/64"], wlan.addresses)
        self.assertEqual(["public-3", "fe80::1"], wlan.gateways)
        self.assertEqual(["public-3", "public-4"], wlan.dns)
        self.assertEqual(["public-3", "public-4"], masque.connectivity.dns["wlan0"])
        connexion = next(s for s in masque.sockets if not s.listening)
        # L'IPv4 dans IPv6 prend l'étiquette de l'IPv4 de wlan0.
        self.assertEqual("public-1", connexion.address)
        etiquette, _, port = connexion.remote.rpartition(":")
        self.assertRegex(etiquette, r"^public-\d+$")
        self.assertEqual("443", port)
        # Le réseau vient de l'adresse remplacée et des interfaces d'origine.
        self.assertEqual("internet", masque.masked[etiquette])
        self.assertEqual("local", masque.masked["public-1"])
        self.assertEqual("internet", ports.remote_network(connexion, masque))
        self.assertEqual(
            ["0.0.0.0", "0.0.0.0", "*", "127.0.0.1", "::1"],
            [s.address for s in masque.sockets if s.listening],
        )
        texte = json.dumps(ports.export_data(masque, "2026-01-02T03:04:05", True))
        self.assertNotRegex(texte, r"192\.0\.2\.|198\.51\.100\.|2001:db8")
        # Le relevé reçu ne change pas ; masquer deux fois ne change rien.
        self.assertEqual({}, releve.masked)
        self.assertEqual(
            "::ffff:192.0.2.10",
            next(s.address for s in releve.sockets if not s.listening),
        )
        self.assertEqual(masque, ports.mask_public(masque))

    def test_export_data_without_serial(self):
        donnees = ports.export_data(releve_complet(), "2026-01-02T03:04:05", False)
        texte = json.dumps(donnees)
        self.assertNotIn(SERIE, texte)
        self.assertEqual(
            (ports.EXPORT_FORMAT, "2026-01-02T03:04:05", False, {}, "ss"),
            (
                donnees["format"],
                donnees["date"],
                donnees["public_addresses_masked"],
                donnees["masked"],
                donnees["source"],
            ),
        )
        self.assertEqual(
            {"ports", "packages", "traffic", "network", "processes"},
            set(donnees["durations_s"]),
        )
        mdns = donnees["sockets"][0]
        self.assertEqual(
            (5353, {"kind": "package", "name": "org.exemple.cartes"}, "all", "mDNS"),
            (mdns["port"], mdns["owner"], mdns["exposure"], mdns["service"]),
        )
        connexion = next(s for s in donnees["sockets"] if s["state"] == "ESTABLISHED")
        self.assertEqual("internet", connexion["remote_network"])
        self.assertNotIn("exposure", connexion)
        self.assertEqual(
            ("package", "com.exemple.notes", ["198.51.100.7"]),
            next(
                (a["kind"], a["name"], a["remotes"])
                for a in donnees["apps"]
                if a["established"]
            ),
        )
        notes = donnees["traffic"][0]
        self.assertEqual("com.exemple.notes", notes["name"])
        self.assertEqual(5000, notes["bytes"]["mobile_rx"])
        self.assertEqual(
            "mdnsr", next(p["user"] for p in donnees["processes"] if p["uid"] == 1020)
        )
        self.assertEqual(["org.exemple.cartes"], donnees["packages"]["10077"])
        self.assertEqual("wlan0", donnees["connectivity"]["default"])
        self.assertEqual("wlan0", donnees["interfaces"][0]["name"])

    def test_link_local_exposure_with_its_interface(self):
        releve = releve_complet(**{CLE_SS: (0, SS_LIEN), CLE_RESEAU: (0, IP_LIEN)})
        donnees = ports.export_data(releve, "2026-01-02T03:04:05", False)
        ecoute = {s["port"]: s for s in donnees["sockets"] if "exposure" in s}
        self.assertEqual(
            {
                5353: ("all", None, True),
                6000: ("link-local", "wlan0", True),
                8443: ("address", "wlan0", True),
                8080: ("loopback", None, False),
                42001: ("link-local", "rmnet_data0", False),
            },
            {
                port: (s["exposure"], s["interface"], s["exposed"])
                for port, s in ecoute.items()
                if port in (5353, 6000, 8443, 8080, 42001)
            },
        )
        systeme = next(a for a in donnees["apps"] if a["uids"] == [1000])
        self.assertEqual((2, 0), (systeme["listening"], systeme["exposed"]))

    def test_packages_limited_to_the_uids_of_the_reading(self):
        donnees = ports.export_data(
            releve_complet(
                **{CLE_CMD: (0, PAQUETS + "package:com.exemple.absent uid:10400\n")}
            ),
            "2026-01-02T03:04:05",
            True,
        )
        # Un paquet sans socket, trafic ni processus reste hors de l'export.
        self.assertNotIn("com.exemple.absent", json.dumps(donnees))
        self.assertEqual(["10077", "10123", "10200"], sorted(donnees["packages"]))

    def test_apps_count_the_unnamed_sockets(self):
        releve = releve_complet()
        releve.unnamed = ports.parse_netstat("Proto\n" + INCONNUS)
        donnees = ports.export_data(releve, "2026-01-02T03:04:05", True)
        self.assertEqual(
            6, next(a["unnamed"] for a in donnees["apps"] if a["uids"] == [1001])
        )

    def test_unread_parts_are_null(self):
        donnees = ports.export_data(
            releve_complet(
                **{
                    CLE_TRAFIC: (1, "", "Error\n"),
                    CLE_PROCESSUS: (124, "timeout"),
                    CLE_CONNECTIVITE: (1, CONNECTIVITY_REFUSE),
                    CLE_CMD: (1, "", "Error\n"),
                    CLE_PM: (1, "", "Error\n"),
                }
            ),
            "2026-01-02T03:04:05",
            True,
        )
        for cle_ in ("traffic", "processes", "connectivity", "packages"):
            with self.subTest(cle=cle_):
                self.assertIsNone(donnees[cle_])
        json.dumps(donnees)


class LaComparaison(unittest.TestCase):
    def test_sockets_matched_across_sources_as_a_multiset(self):
        ecoute = ports.Socket("tcp", "0.0.0.0", 5555, ports.LISTEN, uid=2000)
        mdns = ports.Socket("udp", "0.0.0.0", 5353, ports.UNCONN, uid=10077)
        # ss écrit l'IPv4 dans IPv6 entre crochets, netstat sans ; le
        # processus, que ss donne seul, ne compte pas.
        connexion = ports.Socket(
            "tcp",
            "::ffff:192.0.2.10",
            41000,
            ports.ESTABLISHED,
            remote="[::ffff:198.51.100.7]:443",
            remote_port=443,
            uid=10123,
            program="exemple",
        )
        meme = ports.Socket(
            "tcp",
            "192.0.2.10",
            41000,
            ports.ESTABLISHED,
            remote="198.51.100.7:443",
            remote_port=443,
            uid=10123,
        )
        nouvelle = ports.Socket(
            "tcp",
            "192.0.2.10",
            41006,
            ports.ESTABLISHED,
            remote="198.51.100.9:443",
            remote_port=443,
            uid=10123,
        )
        second = ports.Socket("udp", "0.0.0.0", 5353, ports.UNCONN, uid=10077)
        avant = ports.Releve(source="ss", sockets=[ecoute, mdns, connexion])
        apres = ports.Releve(source="ss", sockets=[mdns, second, meme, nouvelle])
        changes = ports.compare(avant, apres)
        self.assertEqual([second], changes.opened)
        self.assertEqual([ecoute], changes.closed)
        self.assertEqual([nouvelle], changes.appeared)
        self.assertEqual([], changes.gone)
        self.assertTrue(changes)
        self.assertFalse(ports.compare(avant, avant))
        self.assertEqual([nouvelle], ports.compare(apres, avant).gone)

    def test_read_dates_the_reading(self):
        run = FauxRun(
            {
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
            }
        )
        horloge = iter(
            [10.0, 11.5, 12.0, 12.25, 13.0, 13.75, 14.0, 14.5, 15.0, 15.125]
        ).__next__
        self.assertEqual(
            10.0, ports.read(SERIE, adb=ADB, run=run, horloge=horloge).started
        )


class LaRelecture(Base):
    def run_complet(self, **reponses):
        return FauxRunSuite(
            {
                "devices -l": (0, DEVICES),
                CLE_SS: (0, SS),
                CLE_CMD: (0, PAQUETS),
                CLE_TRAFIC: (0, NETSTATS),
                **RESEAU,
                **reponses,
            }
        )

    def test_reread_marks_new_and_lists_closed_and_gone(self):
        run = self.run_complet(**{CLE_SS: [(0, SS), (0, SS_SUIVANT)]})
        sortie, _run, _rendu = self.jouer(["", "0"], run)
        premier = sortie[: sortie.index("⏱")]
        self.assertNotIn("🔄", premier)
        self.assertNotRegex(premier, r"\+\s+tcp")
        self.assertRegex(
            sortie,
            r"🔄 Since the previous reading, \d+ s earlier: 1 new listening"
            r" port\(s\) and 1 new connection\(s\), marked \+; 1 port\(s\)"
            r" closed and 1 connection\(s\) gone\.",
        )
        self.assertRegex(sortie, r"\n    \+\s+tcp\s+0\.0\.0\.0:6100\s")
        self.assertRegex(sortie, r"\n     +udp\s+0\.0\.0\.0:5353\s")
        self.assertRegex(sortie, r"\n    \+\s+tcp\s+\[::ffff:192\.0\.2\.10\]:41006\s")
        self.assertIn("Closed: tcp 0.0.0.0:5555 (system (shell))", sortie)
        self.assertIn("Gone: tcp [::ffff:198.51.100.7]:443 (com.exemple.notes)", sortie)

    def test_closed_and_gone_named_by_the_previous_reading(self):
        refus = (1, "", "Error\n")
        run = self.run_complet(
            **{
                CLE_SS: [(0, SS), (0, SS_SUIVANT)],
                CLE_CMD: [(0, PAQUETS), refus],
                CLE_PM: refus,
            }
        )
        sortie, _run, _rendu = self.jouer(["", "0"], run)
        # La relecture n'a plus la liste des paquets : la connexion partie
        # garde le nom que lui donnait le relevé précédent.
        self.assertIn("The package list could not be read", sortie)
        self.assertIn("Gone: tcp [::ffff:198.51.100.7]:443 (com.exemple.notes)", sortie)

    def test_no_change_other_source_and_a_failed_reading(self):
        refus = (1, "", NON_AUTORISE)
        run = self.run_complet(
            **{
                CLE_SS: [(0, SS), refus, (0, SS), (127, "", SS_ABSENT)],
                CLE_NETSTAT: [refus, (0, NETSTAT)],
                CLE_PROC: refus,
            }
        )
        with (
            mock.patch.object(mobile_adb, "adb_path", return_value=ADB),
            mock.patch.object(mobile_adb.subprocess, "run", run),
            mock.patch("builtins.input", side_effect=["", "", "", "0"]) as saisie,
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            self.todo._mobile_app_ports()
        sortie = sortie.getvalue()
        # Le relevé refusé n'offre pas e et ne remplace pas le précédent.
        self.assertEqual("Enter: read again, 0: back: ", saisie.call_args_list[1][0][0])
        self.assertRegex(
            sortie, r"🔄 No change since the previous reading, \d+ s earlier\."
        )
        self.assertRegex(
            sortie,
            r"🔄 No comparison with the previous reading, made \d+ s earlier"
            r" with ss: the sources differ\.",
        )
        self.assertEqual(2, sortie.count("🔄"))

    def exporter(self, reponses, racine=None, existants=None):
        """(sortie, run, fichiers, invites) de l'entrée, `{dossier}` des
        `reponses` valant un dossier temporaire ; `fichiers` associe le
        chemin relatif de chaque fichier écrit à (son texte, ses droits).
        `existants` associe un chemin relatif à un texte écrit en 0644
        avant l'entrée."""
        run = self.run_complet()
        with tempfile.TemporaryDirectory() as dossier:
            for nom, texte in (existants or {}).items():
                Path(dossier, nom).write_text(texte, encoding="utf-8")
                Path(dossier, nom).chmod(0o644)
            with (
                mock.patch.object(mobile_menu, "RACINE", racine or dossier),
                mock.patch.object(mobile_adb, "adb_path", return_value=ADB),
                mock.patch.object(mobile_adb.subprocess, "run", run),
                mock.patch(
                    "builtins.input",
                    side_effect=[r.format(dossier=dossier) for r in reponses],
                ) as saisie,
                contextlib.redirect_stdout(io.StringIO()) as sortie,
            ):
                self.todo._mobile_app_ports()
            fichiers = {
                str(f.relative_to(dossier)): (
                    f.read_text(encoding="utf-8"),
                    f.stat().st_mode & 0o777,
                )
                for f in Path(dossier).rglob("*")
                if f.is_file()
            }
        invites = [c[0][0] for c in saisie.call_args_list]
        return sortie.getvalue().replace(dossier, "<dossier>"), run, fichiers, invites

    def test_export_masks_the_public_addresses_by_default(self):
        sortie, run, fichiers, invites = self.exporter(
            ["e", "{dossier}/releve.txt", "", "0"]
        )
        self.assertTrue(invites[1].startswith("Export to (path without extension,"))
        self.assertEqual("Mask the public addresses? (Y/n): ", invites[2])
        # e exporte le relevé affiché : rien n'est relu.
        self.assertEqual(1, run.commandes().count(CLE_SS))
        self.assertEqual({"releve.txt", "releve.json"}, set(fichiers))
        self.assertIn(
            "💾 Reading exported, without the serial number:\n"
            "    <dossier>/releve.txt\n    <dossier>/releve.json\n",
            sortie,
        )
        self.assertRegex(sortie, r"\d+ public address\(es\) replaced by public-1")
        # Seul le propriétaire lit les fichiers.
        self.assertEqual({0o600}, {mode for _texte, mode in fichiers.values()})
        texte = fichiers["releve.txt"][0]
        self.assertTrue(texte.startswith("  Network ports of the phone, exported on "))
        self.assertIn("Listening ports, exposed first:", texte)
        self.assertIn("Processes of the system uids and of the unknown uids:", texte)
        self.assertRegex(texte, r"public-1:41000\s+public-\d+:443\s+Internet")
        donnees = json.loads(fichiers["releve.json"][0])
        self.assertTrue(donnees["public_addresses_masked"])
        for contenu, _mode in fichiers.values():
            self.assertNotIn(SERIE, contenu)
            self.assertNotRegex(contenu, r"192\.0\.2\.|198\.51\.100\.|2001:db8")

    def test_export_default_path_and_kept_addresses(self):
        with tempfile.TemporaryDirectory() as racine:
            sortie, _run, _fichiers, invites = self.exporter(
                ["e", "", "n", "0"], racine
            )
            self.assertIn(f"Enter: {racine}/cache/mobile_ports/ports_", invites[1])
            fichiers = sorted(
                str(f.relative_to(racine)) for f in Path(racine).rglob("*.*")
            )
            self.assertEqual(2, len(fichiers))
            self.assertRegex(
                fichiers[0], r"^cache/mobile_ports/ports_\d{8}_\d{6}\.json$"
            )
            self.assertEqual(fichiers[0][:-5] + ".txt", fichiers[1])
            self.assertEqual(
                0o700, Path(racine, "cache", "mobile_ports").stat().st_mode & 0o777
            )
            donnees = json.loads(Path(racine, fichiers[0]).read_text(encoding="utf-8"))
        self.assertFalse(donnees["public_addresses_masked"])
        self.assertIn("198.51.100.7", json.dumps(donnees))
        self.assertIn("⚠ Public addresses kept: the files show them as read.", sortie)

    def test_export_that_cannot_be_written(self):
        sortie, _run, fichiers, _invites = self.exporter(
            ["e", "/dev/null/releve", "", "e", "{dossier}/x", "", "0"],
        )
        # Le premier export échoue sous un fichier pris pour un dossier ;
        # l'entrée continue et le second s'écrit.
        self.assertIn("⚠ The export could not be written:", sortie)
        self.assertEqual({"x.txt", "x.json"}, set(fichiers))

    def test_export_asks_before_replacing_a_file(self):
        existants = {"notes.txt": "mes notes\n"}
        sortie, _run, fichiers, invites = self.exporter(
            ["e", "{dossier}/notes", "", "0"], existants=existants
        )
        # Entrée garde le fichier : rien ne s'écrit, pas même le .json.
        self.assertRegex(invites[2], r"^Replace /\S+/notes\.txt\? \(y/N\): $")
        self.assertIn("Export cancelled: nothing was written.", sortie)
        self.assertEqual({"notes.txt": ("mes notes\n", 0o644)}, fichiers)
        sortie, _run, fichiers, invites = self.exporter(
            ["e", "{dossier}/notes", "o", "", "0"], existants=existants
        )
        self.assertEqual("Mask the public addresses? (Y/n): ", invites[3])
        self.assertEqual({"notes.txt", "notes.json"}, set(fichiers))
        self.assertTrue(fichiers["notes.txt"][0].startswith("  Network ports"))
        self.assertEqual(0o600, fichiers["notes.txt"][1])

    def test_french_comparison(self):
        todo_i18n._current_lang = "fr"
        run = self.run_complet(**{CLE_SS: [(0, SS), (0, SS_SUIVANT), (0, SS_SUIVANT)]})
        sortie, _run, _rendu = self.jouer(["", "", "0"], run)
        self.assertRegex(
            sortie,
            r"🔄 Depuis le relevé précédent, \d+ s plus tôt : 1 nouveau\(x\)"
            r" port\(s\) à l'écoute et 1 nouvelle\(s\) connexion\(s\), marqués"
            r" \+ ; 1 port\(s\) fermé\(s\) et 1 connexion\(s\) partie\(s\)\.",
        )
        self.assertIn("Fermés : tcp 0.0.0.0:5555 (système (shell))", sortie)
        self.assertIn(
            "Parties : tcp [::ffff:198.51.100.7]:443 (com.exemple.notes)", sortie
        )
        self.assertRegex(
            sortie, r"🔄 Aucun changement depuis le relevé précédent, \d+ s plus tôt\."
        )

    def test_french_export(self):
        todo_i18n._current_lang = "fr"
        sortie, _run, _fichiers, invites = self.exporter(["e", "{dossier}/r", "", "0"])
        self.assertEqual(
            "Entrée : relire, p : processus des uid système et inconnus,"
            " e : exporter, 0 : retour : ",
            invites[0],
        )
        self.assertEqual("Masquer les adresses publiques ? (O/n) : ", invites[2])
        self.assertIn("💾 Relevé exporté, sans le numéro de série :", sortie)
        self.assertRegex(sortie, r"adresse\(s\) publique\(s\) remplacée\(s\)")


if __name__ == "__main__":
    unittest.main()
