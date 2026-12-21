#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les ports réseau d'un téléphone Android et l'application qui tient
chacun, lus par adb.

Trois sources, dans cet ordre, la première qui rend une liste servant :

- `ss -tuanpe` (iproute2) : l'état court d'iproute2 (`ESTAB`, `UNCONN`),
  une adresse IPv6 entre crochets, `*` pour toutes les adresses, et
  `uid:N` dans les détails, imprimé seulement quand l'uid n'est pas 0 :
  une ligne qui porte `ino:` sans `uid:` appartient donc à root. ss lit
  les sockets par netlink, qu'un shell adb peut se voir refuser ;
- `netstat -tuanWep` (toybox) : un état vide pour un UDP non connecté,
  l'uid en nombre grâce à `-n`, `-W` pour des adresses entières ;
- `/proc/net/{tcp,tcp6,udp,udp6}` lus par `cat`, chaque fichier précédé
  d'une ligne `## <nom>` : l'adresse en hexadécimal, chaque mot de 32 bits
  dans l'ordre des octets de la machine, petit-boutiste sur les processeurs
  ARM et x86 des téléphones ; l'état en hexadécimal (`0A` LISTEN, `01`
  ESTABLISHED, `07` pour un UDP non connecté) ; l'uid en huitième colonne.

Seuls restent les sockets à l'écoute (TCP `LISTEN`, UDP lié et non
connecté, nommé `UNCONN` comme ss le fait) et les connexions établies.

L'uid mène au paquet par `cmd package list packages -U` (sinon `pm`), dont
chaque ligne vaut `package:<nom> uid:<uid>`. Un uid Android vaut
`utilisateur × 100000 + appId` : un appId sous 10000 est un uid du système
(root 0, system 1000, shell 2000…), de 10000 à 19999 une application ; un
uid d'application qu'aucun paquet ne porte, ou d'un processus isolé, reste
inconnu.

L'exposition d'un socket à l'écoute se lit à son adresse locale : toutes
les adresses (`0.0.0.0`, `::`, `*`), la boucle locale seule (`127.0.0.0/8`,
`::1`, et leur forme IPv4 dans IPv6), une adresse de lien local
(`fe80::/10`, `169.254.0.0/16`), ou une autre adresse précise du
téléphone. La boucle locale reste hors du réseau. Une adresse de lien
local ne se joint que depuis le lien de l'interface qui la porte : elle
n'est exposée que sur un lien partagé avec d'autres appareils (Wi-Fi,
partage de connexion, Ethernet), pas sur celui d'un réseau mobile, dont
l'autre bout est l'équipement de l'opérateur, ni d'un VPN.

Le trafic vient de `dumpsys netstats --uid`, section `UID stats:` : sous
« History since boot », une ligne `ident=[{type=…, …}] uid=N set=S tag=T`
par réseau, uid et état d'avant-plan, suivie de ses tranches
`st=… rb=<octets reçus> rp=… tb=<octets envoyés> tp=…`. Le type de réseau
s'écrit en nom (`WIFI`, `MOBILE`, `MOBILE_IMS`…) ou en nombre
(ConnectivityManager.TYPE_*) selon la version d'Android. Android met ces
compteurs à jour à chacun de ses relevés, pas en continu. Deux uid négatifs
y portent le trafic des applis désinstallées (-4) et du partage de
connexion (-5).

Les interfaces viennent de NETWORK_ARGS : `ip -o addr`, une ligne par
adresse, puis les routes `default` de toutes les tables, car Android range
les routes de chaque réseau dans sa propre table et laisse la table
principale vide. `dumpsys connectivity` y ajoute, pour chaque réseau
qu'Android connaît, son transport (`Transports: WIFI`…) et ses serveurs DNS
(`DnsAddresses: [ /a.b.c.d ]`, écrits sans la barre avant Android 10),
dans les `lp{{InterfaceName: …}}` de ses NetworkAgentInfo, et le réseau
par défaut (`Active default network: N`, celui dont le `network{N}`
correspond). L'interface `lo` et les `dummy*` d'Android, qui ne portent
aucun trafic, en sont écartées.

Une adresse distante se classe en boucle locale, réseau local (un réseau
d'une interface du téléphone, une plage privée de LOCAL_NETWORKS, ou une
adresse de multidiffusion) ou Internet. Aucun nom d'hôte : TODO ne fait
aucune requête DNS, et le service dnsresolver, qui tient le cache DNS
d'Android, n'en livre aucune entrée à un shell adb.

Les processus viennent de PROCESS_ARGS (ps de toybox) : leur uid, et le
nom que le téléphone donne à cet uid, qui nomme les uid du système absents
de SYSTEM_UIDS. Sous un uid du système, plusieurs démons peuvent tenir un
socket : la liste de ses processus (`processes_by_uid`) dit lesquels
tournent, quand ni ss ni netstat ne donnent le processus.

Le résumé par appli (`by_app`) réunit les sockets retenus sous leur
propriétaire : un paquet (ou les paquets d'un uid partagé), un appId du
système, ou un uid inconnu ; les sockets dont l'état n'a pas de nom
(`unnamed_state`) se regroupent à part (`group_unnamed`), leurs ports
réduits en plages (`port_ranges`).

Un relevé s'exporte (`export_data`) en données JSON sans numéro de
série, ses adresses publiques remplacées au besoin par des étiquettes
(`mask_public`) ; deux relevés se comparent (`compare`) socket par
socket, une clé (`socket_key`) reconnaissant le même socket d'une lecture
à l'autre.

Les fonctions `parse_*`, `uid_names`, `network_kind`, `interface_kind`,
`interfaces`, `local_networks`, `remote_kind`, `remote_network`,
`exposure`, `address_interface`, `exposed`, `owner`, `service`,
`sort_key`, `by_app`, `traffic_by_app`, `processes_by_uid`,
`group_unnamed`, `port_ranges`, `mask_public`, `export_data`,
`socket_key` et `compare` travaillent sur des chaînes, des
Socket et des Releve, sans I/O ; `read` passe par mobile_adb et son
exécuteur injectable. Aucune phrase affichée : mobile_menu traduit.
"""

import collections
import copy
import dataclasses
import ipaddress
import re
import time

from script.todo import mobile_adb

SS_ARGS = ["shell", "ss", "-tuanpe"]
NETSTAT_ARGS = ["shell", "netstat", "-tuanWep"]
# ss qui n'a pas accès à netlink (le shell adb d'Android 11, par exemple)
# l'écrit, puis lit /proc lui-même : il liste moins de sockets que netstat,
# sans leur propriétaire, avec des octets bruts dans la colonne d'état.
NETLINK_DENIED = "Cannot open netlink socket"
PROC_FILES = ("tcp", "tcp6", "udp", "udp6")
# Un seul argument : adb le passe tel quel au shell du téléphone. Un fichier
# absent (IPv6 coupé) n'arrête pas la boucle.
PROC_ARGS = [
    "shell",
    "for f in " + " ".join(PROC_FILES) + '; do echo "## $f"; cat /proc/net/$f; done',
]
# --uid ajoute la section UID stats sans celle des étiquettes (UID tag
# stats) que `detail` y joint ; sans --full, seul l'historique depuis le
# démarrage s'imprime.
TRAFFIC_ARGS = ["shell", "dumpsys", "netstats", "--uid"]
# Un seul argument, comme PROC_ARGS. Le code rendu est celui de la
# dernière commande : read lit la sortie sans lui.
NETWORK_ARGS = [
    "shell",
    "echo '## addr'; ip -o addr; echo '## route';"
    " ip -4 route show table all; ip -6 route show table all",
]
CONNECTIVITY_ARGS = ["shell", "dumpsys", "connectivity"]
# ps de toybox (Android 8 et suivants) : -A pour tous les processus, -o
# pour l'uid en nombre, le nom d'utilisateur que getpwuid donne et le nom
# du processus en dernier, seule colonne qui peut porter un blanc.
PROCESS_ARGS = ["shell", "ps", "-A", "-o", "UID,PID,USER,NAME"]
PACKAGES_ARGS = (
    ["shell", "cmd", "package", "list", "packages", "-U"],
    ["shell", "pm", "list", "packages", "-U"],
)

LISTEN = "LISTEN"
UNCONN = "UNCONN"
ESTABLISHED = "ESTABLISHED"
#: Les états retenus ; les autres (TIME_WAIT, CLOSE_WAIT…) sont des fins
#: de connexion.
KEPT_STATES = (LISTEN, UNCONN, ESTABLISHED)

#: Les uid du système et leur nom : les AID_* d'android_filesystem_config.h
#: (system/core, libcutils/include/private) d'android-15.0.0_r1, hors des
#: plages *_START/*_END. Le nom est celui que getpwuid rend : le
#: suffixe du #define en minuscules, sauf mediadrm, mediaex et mediacodec
#: que fs_config_generator.py garde sans le souligné. Le nom que ps
#: donne au téléphone l'emporte (uid_names) : il nomme aussi les uid
#: absents de la table, ceux des plages réservées au constructeur (OEM,
#: ODM, vendor…) et ceux d'une version d'Android plus récente.
SYSTEM_UIDS = {
    0: "root",
    1: "daemon",
    2: "bin",
    3: "sys",
    1000: "system",
    1001: "radio",
    1002: "bluetooth",
    1003: "graphics",
    1004: "input",
    1005: "audio",
    1006: "camera",
    1007: "log",
    1008: "compass",
    1009: "mount",
    1010: "wifi",
    1011: "adb",
    1012: "install",
    1013: "media",
    1014: "dhcp",
    1015: "sdcard_rw",
    1016: "vpn",
    1017: "keystore",
    1018: "usb",
    1019: "drm",
    1020: "mdnsr",
    1021: "gps",
    1022: "unused1",
    1023: "media_rw",
    1024: "mtp",
    1025: "unused2",
    1026: "drmrpc",
    1027: "nfc",
    1028: "sdcard_r",
    1029: "clat",
    1030: "loop_radio",
    1031: "mediadrm",
    1032: "package_info",
    1033: "sdcard_pics",
    1034: "sdcard_av",
    1035: "sdcard_all",
    1036: "logd",
    1037: "shared_relro",
    1038: "dbus",
    1039: "tlsdate",
    1040: "mediaex",
    1041: "audioserver",
    1042: "metrics_coll",
    1043: "metricsd",
    1044: "webserv",
    1045: "debuggerd",
    1046: "mediacodec",
    1047: "cameraserver",
    1048: "firewall",
    1049: "trunks",
    1050: "nvram",
    1051: "dns",
    1052: "dns_tether",
    1053: "webview_zygote",
    1054: "vehicle_network",
    1055: "media_audio",
    1056: "media_video",
    1057: "media_image",
    1058: "tombstoned",
    1059: "media_obb",
    1060: "ese",
    1061: "ota_update",
    1062: "automotive_evs",
    1063: "lowpan",
    1064: "hsm",
    1065: "reserved_disk",
    1066: "statsd",
    1067: "incidentd",
    1068: "secure_element",
    1069: "lmkd",
    1070: "llkd",
    1071: "iorapd",
    1072: "gpu_service",
    1073: "network_stack",
    1074: "gsid",
    1075: "fsverity_cert",
    1076: "credstore",
    1077: "external_storage",
    1078: "ext_data_rw",
    1079: "ext_obb_rw",
    1080: "context_hub",
    1081: "virtualizationservice",
    1082: "artd",
    1083: "uwb",
    1084: "thread_network",
    1085: "diced",
    1086: "dmesgd",
    1087: "jc_weaver",
    1088: "jc_strongbox",
    1089: "jc_identitycred",
    1090: "sdk_sandbox",
    1091: "security_log_writer",
    1092: "prng_seeder",
    1093: "uprobestats",
    2000: "shell",
    2001: "cache",
    2002: "diag",
    3001: "net_bt_admin",
    3002: "net_bt",
    3003: "inet",
    3004: "net_raw",
    3005: "net_admin",
    3006: "net_bw_stats",
    3007: "net_bw_acct",
    3009: "readproc",
    3010: "wakelock",
    3011: "uhid",
    3012: "readtracefs",
    3013: "virtualmachine",
    9997: "everybody",
    9998: "misc",
    9999: "nobody",
}
#: Les uid négatifs de NetworkStats : le trafic des applis désinstallées
#: et celui du partage de connexion.
UID_REMOVED = -4
UID_TETHERING = -5
PER_USER_RANGE = 100000
FIRST_APP_ID = 10000
LAST_APP_ID = 19999

#: Le nom d'usage de ports connus, affiché à côté du numéro.
SERVICES = {
    21: "FTP",
    22: "SSH",
    23: "Telnet",
    53: "DNS",
    67: "DHCP",
    68: "DHCP",
    80: "HTTP",
    123: "NTP",
    443: "HTTPS",
    853: "DNS over TLS",
    1900: "SSDP (UPnP)",
    3478: "STUN/TURN",
    5037: "adb server",
    5228: "FCM",
    5229: "FCM",
    5230: "FCM",
    5353: "mDNS",
    5555: "adb tcpip",
    8069: "Odoo",
    8072: "Odoo longpolling",
    8080: "HTTP alt",
}
#: Le port d'adb en TCP, celui de `adb tcpip` par défaut.
ADB_TCP_PORT = 5555

# Les codes de include/net/tcp_states.h du noyau Linux ; un code hors de
# cette table (un bit de plus que pose un noyau de constructeur, par
# exemple) reste en hexadécimal et compte parmi les états sans nom.
_TCP_STATES_HEX = {
    0x01: ESTABLISHED,
    0x02: "SYN_SENT",
    0x03: "SYN_RECV",
    0x04: "FIN_WAIT1",
    0x05: "FIN_WAIT2",
    0x06: "TIME_WAIT",
    0x07: "CLOSE",
    0x08: "CLOSE_WAIT",
    0x09: "LAST_ACK",
    0x0A: LISTEN,
    0x0B: "CLOSING",
    0x0C: "NEW_SYN_RECV",
}
_UDP_STATES_HEX = {0x01: ESTABLISHED, 0x07: UNCONN}
# ss et netstat nomment les états autrement que /proc ; ramenés à un nom.
_STATE_NAMES = {
    "LISTEN": LISTEN,
    "ESTAB": ESTABLISHED,
    "ESTABLISHED": ESTABLISHED,
    "UNCONN": UNCONN,
}
#: Le début des étiquettes qui remplacent les adresses publiques d'un
#: relevé masqué (mask_public) : public-1, public-2…
MASK_PREFIX = "public-"
#: La version du format de export_data, à changer avec ses clés.
EXPORT_FORMAT = 1
#: Les réseaux du trafic, dans l'ordre d'affichage.
NETWORKS = ("wifi", "mobile", "other")
# ConnectivityManager.TYPE_* : MOBILE 0, MMS 2, SUPL 3, DUN 4, HIPRI 5,
# FOTA 10, IMS 11, CBS 12, IA 14, EMERGENCY 15 passent par le réseau
# mobile ; WIFI vaut 1.
_MOBILE_TYPES = {0, 2, 3, 4, 5, 10, 11, 12, 14, 15}
_WIFI_TYPE = 1
#: Les genres d'interface, dans l'ordre d'affichage.
INTERFACE_KINDS = ("wifi", "mobile", "vpn", "tethering", "ethernet", "other")
# Le genre d'une interface d'après le début de son nom, la première règle
# qui convient servant : le point d'accès (swlan, softap, ap) et le partage
# par USB ou Bluetooth avant le Wi-Fi, dont ils reprennent parfois le nom.
# Wi-Fi Direct (p2p-wlan0-0, p2p0) et Wi-Fi Aware (aware_data0, nan0) sont
# du Wi-Fi : leur lien se partage avec les appareils d'en face.
_INTERFACE_PREFIXES = (
    (("swlan", "softap", "ap", "rndis", "usb", "ncm", "bt-pan"), "tethering"),
    (("wlan", "wifi", "mlan", "p2p", "aware_data", "nan"), "wifi"),
    (("rmnet", "r_rmnet", "rev_rmnet", "ccmni", "seth", "pdp"), "mobile"),
    (("tun", "ppp", "ipsec", "wg"), "vpn"),
    (("eth",), "ethernet"),
)
# Le transport d'un NetworkCapabilities ; VPN l'emporte sur le transport
# sous-jacent qu'un VPN déclare parfois avec lui. Les noms se comparent
# entiers : WIFI_AWARE (Wi-Fi Aware) a sa propre entrée.
_TRANSPORT_KINDS = (
    ("VPN", "vpn"),
    ("CELLULAR", "mobile"),
    ("WIFI", "wifi"),
    ("WIFI_AWARE", "wifi"),
    ("ETHERNET", "ethernet"),
)
#: Les genres d'interface dont le lien se partage avec d'autres appareils :
#: une adresse de lien local y reste joignable par eux (exposed).
SHARED_LINK_KINDS = ("wifi", "tethering", "ethernet")
#: Les plages privées et de lien local : une adresse distante qui y tombe
#: est sur le réseau local, même hors des réseaux des interfaces.
LOCAL_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "fc00::/7",
        "fe80::/10",
    )
)
_RE_DEFAULT_NETWORK = re.compile(r"^\s*Active default network: (\S+)", re.M)
_RE_NAI_NETWORK = re.compile(r"\bnetwork\{(\d+)\}")
_RE_LP = re.compile(r"lp\{\{InterfaceName: (\S+)\s.*?DnsAddresses: \[([^\]]*)\]")
_RE_TRANSPORTS = re.compile(r"Transports: ([A-Z_|]+)")
_RE_IDENT = re.compile(
    r"^\s*ident=(.*?)\s+uid=(-?\d+)\s+set=(\S+)\s+tag=(0x[0-9a-fA-F]+)"
)
# `type=` seul : subType= et ratType= ne sont pas le type de réseau.
_RE_TYPE = re.compile(r"(?<![A-Za-z])type=(\w+)")
_RE_RB = re.compile(r"\brb=(\d+)")
_RE_TB = re.compile(r"\btb=(\d+)")
_RE_PAQUET = re.compile(r"^package:(\S+)\s+uid:([\d,]+)")
_RE_SS_UID = re.compile(r"\buid:(\d+)")
_RE_SS_INO = re.compile(r"\bino:\d+")
_RE_SS_USERS = re.compile(r'users:\(\("([^"]+)"')
_RE_SECTION_PROC = re.compile(r"^## (\w+)$")
_PS_HEADER = ["UID", "PID", "USER", "NAME"]


@dataclasses.dataclass
class Socket:
    """Un socket : `proto` vaut "tcp" ou "udp", `address` l'adresse locale
    sans crochets ni interface (`*` pour toutes), `port` un entier, ou le
    texte imprimé quand ce n'en est pas un. `remote` est l'adresse:port
    distante telle qu'imprimée, `remote_port` son port ou None. `uid` vaut
    None quand la source ne le donne pas ; `program` est le nom de processus
    que ss ou netstat donnent avec -p, vide sinon."""

    proto: str
    address: str
    port: object
    state: str
    remote: str = "*"
    remote_port: int = None
    uid: int = None
    program: str = ""

    @property
    def listening(self):
        return self.state in (LISTEN, UNCONN)


@dataclasses.dataclass
class Releve:
    """Un relevé des ports. `source` vaut "ss", "netstat", "proc" ou None
    quand aucune n'a rendu de liste ; `packages` associe un appId à ses
    paquets, None quand la liste n'a pas pu se lire. `error` porte le
    dernier message d'adb d'un relevé qui n'a rien donné. `unnamed` liste
    les sockets laissés hors de `sockets` parce que le téléphone ne nomme
    pas leur état (UNKNOWN de netstat, code hors table de /proc), dans
    l'ordre de sort_key. `ports_s` et `packages_s` sont les durées des
    deux lectures, en secondes. `traffic` est ce que rend parse_netstats,
    None quand dumpsys netstats n'a pas pu se lire, et `traffic_s` la
    durée de sa lecture. `interfaces` est ce que rend `interfaces`, None
    quand ip n'a listé aucune adresse ; `connectivity` ce que rend
    parse_connectivity ; `network_s` la durée des deux lectures.
    `processes` est ce que rend parse_ps, None quand ps n'a pas pu se
    lire, et `processes_s` la durée de sa lecture. `started` est l'instant
    du début du relevé sur l'horloge de read, qui date deux relevés l'un
    par rapport à l'autre. `masked` associe chaque étiquette de
    mask_public au réseau (remote_kind) de l'adresse qu'elle remplace,
    vide pour un relevé qui n'est pas masqué."""

    source: str = None
    sockets: list = dataclasses.field(default_factory=list)
    packages: dict = None
    error: str = ""
    unnamed: list = dataclasses.field(default_factory=list)
    ports_s: float = 0.0
    packages_s: float = 0.0
    traffic: dict = None
    traffic_s: float = 0.0
    interfaces: list = None
    # Entre guillemets : Connectivity est définie plus bas, et Python
    # avant 3.14 évalue l'annotation à la définition de la classe.
    connectivity: "Connectivity" = None
    network_s: float = 0.0
    processes: list = None
    processes_s: float = 0.0
    started: float = 0.0
    masked: dict = dataclasses.field(default_factory=dict)

    @property
    def names(self):
        """Les noms d'uid du système que ps donne (uid_names)."""
        return uid_names(self.processes)


@dataclasses.dataclass
class Connectivity:
    """Ce que dumpsys connectivity dit des réseaux : `default` est
    l'interface du réseau par défaut, None sans réseau par défaut ; `dns`
    associe une interface à ses serveurs DNS, `kinds` à son genre
    d'INTERFACE_KINDS d'après son transport."""

    default: str = None
    dns: dict = dataclasses.field(default_factory=dict)
    kinds: dict = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class Interface:
    """Une interface réseau du téléphone. `kind` est un genre
    d'INTERFACE_KINDS ; `addresses` liste ses adresses `a/longueur` telles
    qu'ip les imprime ; `gateways` les passerelles de ses routes par
    défaut, "" pour une route sans passerelle (sur le lien) ; `dns` ses
    serveurs DNS, None quand dumpsys connectivity n'a pas pu se lire ;
    `default` vrai pour l'interface du réseau par défaut d'Android."""

    name: str
    kind: str
    addresses: list = dataclasses.field(default_factory=list)
    gateways: list = dataclasses.field(default_factory=list)
    dns: list = None
    default: bool = False


@dataclasses.dataclass
class AppSummary:
    """Les sockets retenus d'un propriétaire. `kind` et `name` sont ceux
    d'`owner` ; `uids` liste les uid lus, triés ; `remotes` est l'ensemble
    des adresses distantes des connexions établies, la forme IPv4 dans IPv6
    ramenée à IPv4 ; `unnamed` compte ses sockets à l'état sans nom
    (unnamed_state), qu'aucun autre compteur ne prend."""

    kind: str
    name: str
    uids: list = dataclasses.field(default_factory=list)
    listening: int = 0
    exposed: int = 0
    established: int = 0
    remotes: set = dataclasses.field(default_factory=set)
    unnamed: int = 0


@dataclasses.dataclass
class AppTraffic:
    """Le trafic d'un propriétaire depuis le démarrage. `kind` et `name`
    sont ceux d'`owner` ; `uids` liste les uid comptés, triés ; `bytes`
    associe (réseau de NETWORKS, "rx" ou "tx") à des octets ; `sockets`
    compte les sockets retenus du même propriétaire."""

    kind: str
    name: str
    uids: list = dataclasses.field(default_factory=list)
    bytes: dict = dataclasses.field(default_factory=dict)
    sockets: int = 0

    @property
    def total(self):
        return sum(self.bytes.values())


@dataclasses.dataclass
class Process:
    """Un processus que ps liste : son uid, son pid, le nom d'utilisateur
    imprimé (l'uid en chiffres quand le téléphone ne le nomme pas) et son
    nom ; un fil du noyau a son nom entre crochets."""

    uid: int
    pid: int
    user: str
    name: str

    @property
    def kernel(self):
        return self.name.startswith("[") and self.name.endswith("]")


@dataclasses.dataclass
class UidProcesses:
    """Les processus d'un propriétaire du système ou d'un uid inconnu.
    `kind` et `name` sont ceux d'`owner` ; `uids` liste les uid lus,
    triés ; `processes` les noms des processus hors fils du noyau, triés,
    un nom répété autant de fois qu'il tourne ; `kernel` compte les fils
    du noyau ; `sockets` les sockets retenus du même propriétaire."""

    kind: str
    name: str
    uids: list = dataclasses.field(default_factory=list)
    processes: list = dataclasses.field(default_factory=list)
    kernel: int = 0
    sockets: int = 0


@dataclasses.dataclass
class UnnamedGroup:
    """Les sockets sans nom d'état qui partagent protocole, adresse locale,
    état brut, uid et processus ; `ports` liste leurs ports, triés et sans
    doublon, `count` compte les sockets (deux sockets peuvent partager un
    port)."""

    proto: str
    address: str
    state: str
    uid: int
    program: str
    ports: list = dataclasses.field(default_factory=list)
    count: int = 0


def _port(texte):
    """L'entier d'un port imprimé, 0 pour `*`, le texte sinon (un nom de
    service qu'imprime un netstat qui le résout)."""
    if texte == "*":
        return 0
    return int(texte) if texte.isdigit() else texte


def split_endpoint(texte):
    """(adresse, port) d'un `adresse:port` de ss ou de netstat : crochets et
    suffixe `%interface` retirés, `[::]` et `::` rendus tels quels."""
    adresse, _, port = texte.rpartition(":")
    adresse = adresse.split("%", 1)[0]
    if adresse.startswith("[") and adresse.endswith("]"):
        adresse = adresse[1:-1]
    return adresse, _port(port)


def _state(nom):
    """Le nom d'état de ss ou de netstat ramené à celui de /proc :
    majuscules, `_` pour `-`, ESTAB pour ESTABLISHED. Un mot qui n'est pas
    un nom (des octets bruts que ss écrit sans netlink) devient UNKNOWN."""
    nom = nom.upper().replace("-", "_")
    if not re.fullmatch(r"[A-Z0-9_]+", nom):
        return "UNKNOWN"
    return _STATE_NAMES.get(nom, nom)


def parse_ss(texte):
    """[Socket] lus dans la sortie de SS_ARGS, None sans sa ligne d'en-tête
    (`Netid State …`), ce que rend un ss absent ou refusé.

    Une ligne qui commence par un blanc continue la précédente : ss y
    renvoie ses détails quand la ligne dépasse la largeur qu'il se donne."""
    sockets = None
    for ligne in (texte or "").splitlines():
        mots = ligne.split()
        if sockets is None:
            if mots[:2] == ["Netid", "State"]:
                sockets = []
            continue
        if not mots:
            continue
        if ligne[0].isspace() and sockets:
            _ss_details(sockets[-1], ligne)
            continue
        if len(mots) < 6 or mots[0] not in ("tcp", "udp"):
            continue
        adresse, port = split_endpoint(mots[4])
        _distante, port_distant = split_endpoint(mots[5])
        socket = Socket(
            proto=mots[0],
            address=adresse,
            port=port,
            state=_state(mots[1]),
            remote=mots[5],
            remote_port=port_distant if isinstance(port_distant, int) else None,
        )
        _ss_details(socket, ligne)
        sockets.append(socket)
    return sockets


def _ss_details(socket, texte):
    uid = _RE_SS_UID.search(texte)
    if uid:
        socket.uid = int(uid.group(1))
    elif socket.uid is None and _RE_SS_INO.search(texte):
        socket.uid = 0
    programme = _RE_SS_USERS.search(texte)
    if programme:
        socket.program = programme.group(1)


def parse_netstat(texte):
    """[Socket] lus dans la sortie de NETSTAT_ARGS (toybox), None sans sa
    ligne d'en-tête (`Proto Recv-Q …`).

    Colonnes : Proto, Recv-Q, Send-Q, locale, distante, état, puis User
    (l'uid en nombre) et Inode de -e, puis PID/Program de -p. Un UDP non
    connecté laisse l'état vide : la colonne qui suit la distante est alors
    l'uid."""
    sockets = None
    for ligne in (texte or "").splitlines():
        mots = ligne.split()
        if sockets is None:
            if mots[:1] == ["Proto"]:
                sockets = []
            continue
        if len(mots) < 5 or mots[0].rstrip("6") not in ("tcp", "udp"):
            continue
        proto = mots[0].rstrip("6")
        reste = mots[5:]
        if reste and not reste[0].isdigit() and reste[0] != "-":
            etat = _state(reste[0])
            reste = reste[1:]
        else:
            etat = UNCONN if proto == "udp" else "UNKNOWN"
        adresse, port = split_endpoint(mots[3])
        _distante, port_distant = split_endpoint(mots[4])
        uid = int(reste[0]) if reste and reste[0].isdigit() else None
        programme = reste[2] if len(reste) > 2 and reste[2] != "-" else ""
        sockets.append(
            Socket(
                proto=proto,
                address=adresse,
                port=port,
                state=etat,
                remote=mots[4],
                remote_port=port_distant if isinstance(port_distant, int) else None,
                uid=uid,
                program=programme.split("/", 1)[-1],
            )
        )
    return sockets


def decode_proc_address(texte):
    """(adresse, port) d'un `HEX:PORT` de /proc/net : 8 chiffres pour IPv4,
    32 pour IPv6, chaque mot de 32 bits petit-boutiste ; le port est en
    hexadécimal dans l'ordre de lecture."""
    hexa, port = texte.split(":")
    brut = bytes.fromhex(hexa)
    octets = b"".join(brut[i : i + 4][::-1] for i in range(0, len(brut), 4))
    if len(octets) == 4:
        adresse = ipaddress.IPv4Address(octets)
    else:
        adresse = ipaddress.IPv6Address(octets)
    return str(adresse), int(port, 16)


def _joindre(adresse, port):
    if ":" in adresse:
        return f"[{adresse}]:{port or '*'}"
    return f"{adresse}:{port or '*'}"


def parse_proc_net(texte):
    """[Socket] lus dans la sortie de PROC_ARGS, None quand aucune section
    `## <fichier>` n'y figure.

    Colonnes de chaque ligne : sl, locale, distante, état, tx:rx, tr:when,
    retrnsmt, uid, timeout, inode."""
    sockets = None
    proto = None
    for ligne in (texte or "").splitlines():
        section = _RE_SECTION_PROC.match(ligne.strip())
        if section:
            sockets = sockets if sockets is not None else []
            nom = section.group(1)
            proto = nom.rstrip("6") if nom in PROC_FILES else None
            continue
        mots = ligne.split()
        if proto is None or len(mots) < 8 or not mots[0].endswith(":"):
            continue
        try:
            adresse, port = decode_proc_address(mots[1])
            distante, port_distant = decode_proc_address(mots[2])
            code = int(mots[3], 16)
            uid = int(mots[7])
        except ValueError:
            continue
        etats = _TCP_STATES_HEX if proto == "tcp" else _UDP_STATES_HEX
        sockets.append(
            Socket(
                proto=proto,
                address=adresse,
                port=port,
                state=etats.get(code, f"0x{code:02X}"),
                remote=_joindre(distante, port_distant),
                remote_port=port_distant,
                uid=uid,
            )
        )
    return sockets


def parse_packages(texte):
    """{appId: [paquets triés]} lus dans `list packages -U` ; un paquet dont
    la ligne porte plusieurs uid, séparés par des virgules, compte sous
    chacun. Un uid partagé (sharedUserId) réunit plusieurs paquets."""
    paquets = {}
    for ligne in (texte or "").splitlines():
        trouve = _RE_PAQUET.match(ligne.strip())
        if not trouve:
            continue
        for uid in trouve.group(2).split(","):
            if uid:
                noms = paquets.setdefault(int(uid) % PER_USER_RANGE, [])
                if trouve.group(1) not in noms:
                    noms.append(trouve.group(1))
    for noms in paquets.values():
        noms.sort()
    return paquets


def parse_ps(texte):
    """[Process] lus dans la sortie de PROCESS_ARGS, None sans sa ligne
    d'en-tête (`UID PID USER NAME`), ce que rend un ps qui ignore -o (la
    toolbox d'avant Android 8) ou un refus."""
    processus = None
    for ligne in (texte or "").splitlines():
        if processus is None:
            if ligne.split() == _PS_HEADER:
                processus = []
            continue
        mots = ligne.strip().split(None, 3)
        if len(mots) < 4 or not mots[0].isdigit() or not mots[1].isdigit():
            continue
        processus.append(Process(int(mots[0]), int(mots[1]), mots[2], mots[3]))
    return processus


def uid_names(processus):
    """{appId: nom} des uid du système de l'utilisateur 0 que ps nomme ;
    un nom que ps écrit en chiffres n'en est pas un."""
    noms = {}
    for p in processus or ():
        if p.uid < FIRST_APP_ID and not p.user.isdigit():
            noms.setdefault(p.uid, p.user)
    return noms


def _network_type(nom):
    """Le réseau d'un `type=` : "wifi", "mobile" ou "other"."""
    if nom.isdigit():
        numero = int(nom)
        if numero == _WIFI_TYPE:
            return "wifi"
        return "mobile" if numero in _MOBILE_TYPES else "other"
    nom = nom.upper()
    if nom == "WIFI":
        return "wifi"
    return "mobile" if nom.startswith("MOBILE") else "other"


def network_kind(ident):
    """Le réseau d'un `ident=[…]` de dumpsys netstats : "mobile" dès
    qu'une de ses identités l'est, sinon "wifi" dès qu'une l'est, sinon
    "other" (Ethernet, Bluetooth, VPN…)."""
    genres = {_network_type(nom) for nom in _RE_TYPE.findall(ident)}
    for genre in ("mobile", "wifi"):
        if genre in genres:
            return genre
    return "other"


def parse_netstats(texte):
    """{uid: {(réseau, "rx"|"tx"): octets}} lus dans la section
    `UID stats:` de TRAFFIC_ARGS, None sans cette section (dumpsys refusé
    ou absent).

    Une ligne `ident=` ouvre un compte ; ses tranches `st=` qui suivent y
    ajoutent `rb` (reçus) et `tb` (envoyés). Les états d'avant-plan
    (DEFAULT, FOREGROUND) s'additionnent ; les états DBG_* (le décompte
    de débogage d'un VPN) et une étiquette non nulle sont écartés, car
    ils recomptent des octets déjà comptés. La section s'arrête à la
    ligne suivante qui ne commence pas par un blanc."""
    trafic = None
    compte = None
    reseau = None
    for ligne in (texte or "").splitlines():
        if trafic is None:
            if ligne.rstrip() == "UID stats:":
                trafic = {}
            continue
        if ligne.strip() and not ligne[0].isspace():
            break
        ident = _RE_IDENT.match(ligne)
        if ident:
            compte = None
            if not ident.group(3).startswith("DBG") and not int(ident.group(4), 16):
                compte = trafic.setdefault(int(ident.group(2)), {})
                reseau = network_kind(ident.group(1))
            continue
        if compte is None or not ligne.strip().startswith("st="):
            continue
        for sens, motif in (("rx", _RE_RB), ("tx", _RE_TB)):
            octets = motif.search(ligne)
            if octets:
                cle = (reseau, sens)
                compte[cle] = compte.get(cle, 0) + int(octets.group(1))
    return trafic


def parse_ip(texte):
    """({interface: [adresses `a/longueur`]}, {interface: [passerelles]})
    lus dans la sortie de NETWORK_ARGS, None quand la section `## addr` ne
    porte aucune adresse (ip absent ou refusé : `lo` en a toujours une).

    Une route par défaut sans `via` vaut "" : elle passe sur le lien (un
    VPN, un réseau mobile point à point). Les doublons sont écartés."""
    adresses = {}
    passerelles = {}
    section = None
    for ligne in (texte or "").splitlines():
        marque = _RE_SECTION_PROC.match(ligne.strip())
        if marque:
            section = marque.group(1)
            continue
        mots = ligne.split()
        if section == "addr" and len(mots) > 3 and mots[2] in ("inet", "inet6"):
            liste = adresses.setdefault(mots[1], [])
            if mots[3] not in liste:
                liste.append(mots[3])
        elif section == "route" and mots[:1] == ["default"] and "dev" in mots:
            nom = mots[mots.index("dev") + 1 :][:1]
            via = mots[mots.index("via") + 1 :][:1] if "via" in mots else [""]
            if nom and via:
                liste = passerelles.setdefault(nom[0], [])
                if via[0] not in liste:
                    liste.append(via[0])
    if not adresses:
        return None
    return adresses, passerelles


def _dns_address(texte):
    """L'adresse d'un serveur DNS de LinkProperties (`/a.b.c.d`,
    `nom/a.b.c.d` ou `a.b.c.d`), "" si elle ne se lit pas."""
    adresse = texte.strip().rpartition("/")[2].split("%", 1)[0]
    try:
        return str(ipaddress.ip_address(adresse))
    except ValueError:
        return ""


def parse_connectivity(texte):
    """Connectivity lue dans la sortie de CONNECTIVITY_ARGS, None sans sa
    ligne `Active default network:` (dumpsys refusé ou absent).

    Seules les lignes NetworkAgentInfo comptent ; dans chacune, le premier
    `lp{{InterfaceName: …}}` est celui du réseau, les suivants ceux de ses
    liens empilés (le `v4-` du 464xlat), qui reprennent ses serveurs DNS."""
    defaut = _RE_DEFAULT_NETWORK.search(texte or "")
    if not defaut:
        return None
    connectivite = Connectivity()
    for ligne in texte.splitlines():
        if "NetworkAgentInfo" not in ligne:
            continue
        lp = _RE_LP.search(ligne)
        if not lp:
            continue
        nom = lp.group(1)
        serveurs = [a for a in map(_dns_address, lp.group(2).split(",")) if a]
        liste = connectivite.dns.setdefault(nom, [])
        liste.extend(a for a in serveurs if a not in liste)
        transports = _RE_TRANSPORTS.search(ligne, lp.end())
        if transports:
            noms = transports.group(1).split("|")
            for transport, genre in _TRANSPORT_KINDS:
                if transport in noms:
                    connectivite.kinds[nom] = genre
                    break
        reseau = _RE_NAI_NETWORK.search(ligne)
        if reseau and reseau.group(1) == defaut.group(1):
            connectivite.default = nom
    return connectivite


def interface_kind(nom):
    """Le genre d'INTERFACE_KINDS d'une interface d'après son nom ; une
    interface `v4-<nom>` du 464xlat a le genre de `<nom>`."""
    nom = nom.removeprefix("v4-")
    for prefixes, genre in _INTERFACE_PREFIXES:
        if nom.startswith(prefixes):
            return genre
    return "other"


def interfaces(adresses, passerelles, connectivite=None):
    """[Interface] des sorties de parse_ip et de parse_connectivity : une
    par interface qui porte une adresse ou une route par défaut, hors `lo`
    et `dummy*` ; le réseau par défaut d'abord, puis par genre et par nom.
    Le transport que donne dumpsys connectivity l'emporte sur le nom."""
    noms = (set(adresses) | set(passerelles)) - {"lo"}
    resultat = []
    for nom in noms:
        if nom.startswith("dummy"):
            continue
        genre = interface_kind(nom)
        dns = None
        defaut = False
        if connectivite is not None:
            genre = connectivite.kinds.get(nom, genre)
            dns = list(connectivite.dns.get(nom, []))
            defaut = nom == connectivite.default
        resultat.append(
            Interface(
                nom,
                genre,
                list(adresses.get(nom, [])),
                list(passerelles.get(nom, [])),
                dns,
                defaut,
            )
        )
    return sorted(
        resultat,
        key=lambda i: (not i.default, INTERFACE_KINDS.index(i.kind), i.name),
    )


def local_networks(liste):
    """Les réseaux des adresses des [Interface], hors boucle locale."""
    reseaux = []
    for interface in liste or ():
        for adresse in interface.addresses:
            try:
                reseau = ipaddress.ip_interface(adresse).network
            except ValueError:
                continue
            if not reseau.is_loopback and reseau not in reseaux:
                reseaux.append(reseau)
    return reseaux


def remote_kind(adresse, reseaux=()):
    """ "loopback", "local" ou "internet" pour une adresse distante sans
    port ; "local" pour une adresse d'un des `reseaux`, d'une plage de
    LOCAL_NETWORKS, de multidiffusion ou non spécifiée ; None pour une
    adresse illisible. Une IPv4 dans IPv6 se classe comme IPv4."""
    try:
        ip = ipaddress.ip_address(adresse)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return "loopback"
    if ip.is_multicast or ip.is_unspecified:
        return "local"
    if any(ip in reseau for reseau in LOCAL_NETWORKS + tuple(reseaux)):
        return "local"
    return "internet"


def keep(sockets):
    """Les sockets à l'écoute et les connexions établies."""
    return [s for s in sockets if s.state in KEPT_STATES]


def unnamed_state(socket):
    """Vrai quand le téléphone ne nomme pas l'état du socket : UNKNOWN de
    netstat ou d'un ss illisible, code hexadécimal hors liste de /proc."""
    return socket.state == "UNKNOWN" or socket.state.startswith("0x")


def exposure(adresse):
    """ "all" pour toutes les adresses, "loopback" pour la boucle locale,
    "link-local" pour une adresse de lien local (fe80::/10,
    169.254.0.0/16), "address" pour une autre adresse précise (ou
    illisible). Une IPv4 dans IPv6 se classe comme IPv4."""
    if adresse in ("*", ""):
        return "all"
    try:
        ip = ipaddress.ip_address(adresse)
    except ValueError:
        return "address"
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_unspecified:
        return "all"
    if ip.is_loopback:
        return "loopback"
    if ip.is_link_local:
        return "link-local"
    return "address"


def address_interface(adresse, liste):
    """L'Interface de `liste` (Releve.interfaces) qui porte l'adresse
    locale `adresse`, comparée sans longueur de préfixe ni `%interface`
    (_normal) ; None quand aucune ne la porte ou que `liste` vaut None.
    Une adresse de lien local que deux interfaces portent rend la
    première."""
    normale = _normal(adresse)
    for interface in liste or ():
        for texte in interface.addresses:
            if _normal(texte.partition("/")[0]) == normale:
                return interface
    return None


def exposed(socket, liste=None):
    """Vrai pour un socket à l'écoute qu'une autre machine peut joindre :
    sur toutes les adresses ou sur une adresse précise. Sur une adresse de
    lien local, vrai seulement quand l'interface qui la porte
    (address_interface dans `liste`, Releve.interfaces) partage son lien
    avec d'autres appareils (SHARED_LINK_KINDS) : le lien local d'un
    réseau mobile ou d'un VPN ne mène qu'à l'équipement d'en face, et
    celui d'une interface inconnue ne compte pas."""
    if not socket.listening:
        return False
    genre = exposure(socket.address)
    if genre == "loopback":
        return False
    if genre == "link-local":
        interface = address_interface(socket.address, liste)
        return interface is not None and interface.kind in SHARED_LINK_KINDS
    return True


def owner(uid, paquets, noms=None):
    """(genre, nom) du propriétaire d'un uid : ("package", "a, b"),
    ("system", nom ou ""), ("removed", "") et ("tethering", "") pour les
    uid négatifs de NetworkStats, ou ("unknown", ""). Le nom d'un uid du
    système est celui de `noms` (uid_names), sinon de SYSTEM_UIDS."""
    if uid is None:
        return "unknown", ""
    if uid < 0:
        genre = {UID_REMOVED: "removed", UID_TETHERING: "tethering"}
        return genre.get(uid, "unknown"), ""
    app_id = uid % PER_USER_RANGE
    if app_id < FIRST_APP_ID:
        nom = (noms or {}).get(app_id) or SYSTEM_UIDS.get(app_id, "")
        return "system", nom
    if app_id <= LAST_APP_ID and paquets and app_id in paquets:
        return "package", ", ".join(paquets[app_id])
    return "unknown", ""


def service(socket):
    """Le nom d'usage du port qui caractérise le socket : le port local
    pour un socket à l'écoute, le port distant pour une connexion."""
    port = socket.port if socket.listening else socket.remote_port
    return SERVICES.get(port, "") if isinstance(port, int) else ""


def sort_key(socket, liste=None):
    """Les sockets exposés d'abord (exposed, `liste` étant celle
    d'exposed), puis les autres sockets à l'écoute, puis les connexions ;
    dans chaque groupe, par port puis par protocole."""
    if socket.listening:
        groupe = 0 if exposed(socket, liste) else 1
    else:
        groupe = 2
    port = socket.port if isinstance(socket.port, int) else 1 << 17
    return (groupe, port, socket.proto, socket.address, socket.remote)


def _normal(adresse):
    """L'adresse sans suffixe `%interface`, écrite comme ipaddress
    l'écrit, une IPv4 dans IPv6 (`::ffff:a.b.c.d`) ramenée à `a.b.c.d` ;
    le texte sans le suffixe quand ce n'est pas une adresse."""
    adresse = adresse.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(adresse)
    except ValueError:
        return adresse
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        return str(ip.ipv4_mapped)
    return str(ip)


def remote_host(socket):
    """L'adresse distante d'un socket sans son port, une IPv4 dans IPv6
    (`::ffff:a.b.c.d`) ramenée à `a.b.c.d`."""
    return _normal(split_endpoint(socket.remote)[0])


def remote_network(socket, releve):
    """Le réseau de l'hôte distant d'un socket du relevé : remote_kind
    avec les réseaux des interfaces du relevé, ou, pour une étiquette de
    mask_public, le réseau de l'adresse qu'elle remplace."""
    hote = remote_host(socket)
    if hote in releve.masked:
        return releve.masked[hote]
    return remote_kind(hote, local_networks(releve.interfaces))


def _owner_key(uid, paquets, noms=None):
    """(clé de regroupement, genre, nom) : un paquet se regroupe par ses
    noms, un uid du système par son appId, un uid inconnu par lui-même."""
    genre, nom = owner(uid, paquets, noms)
    if genre == "package":
        return (genre, nom), genre, nom
    if genre == "system":
        return (genre, uid % PER_USER_RANGE), genre, nom
    return (genre, uid), genre, nom


def by_app(sockets, paquets, noms=None, unnamed=(), interfaces=None):
    """[AppSummary] des sockets retenus et des sockets `unnamed` à l'état
    sans nom, un par propriétaire : le plus de ports exposés d'abord, puis
    le plus de ports à l'écoute, de connexions, d'hôtes distants et de
    sockets sans nom d'état, le nom départageant les égalités. `noms` est
    celui d'owner, `interfaces` la liste d'exposed."""
    resumes = {}
    for socket in list(sockets) + list(unnamed):
        cle, genre, nom = _owner_key(socket.uid, paquets, noms)
        resume = resumes.get(cle)
        if resume is None:
            resume = resumes[cle] = AppSummary(genre, nom)
        if socket.uid is not None and socket.uid not in resume.uids:
            resume.uids.append(socket.uid)
        if socket.listening:
            resume.listening += 1
            resume.exposed += 1 if exposed(socket, interfaces) else 0
        elif socket.state == ESTABLISHED:
            resume.established += 1
            resume.remotes.add(remote_host(socket))
        elif unnamed_state(socket):
            resume.unnamed += 1
    for resume in resumes.values():
        resume.uids.sort()
    return sorted(
        resumes.values(),
        key=lambda r: (
            -r.exposed,
            -r.listening,
            -r.established,
            -len(r.remotes),
            -r.unnamed,
            r.kind,
            r.name,
            r.uids,
        ),
    )


def _sockets_by_owner(sockets, paquets, noms):
    """{clé de _owner_key: nombre de sockets}."""
    nombres = {}
    for socket in sockets:
        cle = _owner_key(socket.uid, paquets, noms)[0]
        nombres[cle] = nombres.get(cle, 0) + 1
    return nombres


def traffic_by_app(trafic, paquets, sockets=(), noms=None):
    """[AppTraffic] du trafic de parse_netstats, un par propriétaire
    regroupé comme by_app, chacun avec le nombre de `sockets` du même
    propriétaire : le plus d'octets d'abord, le nom départageant les
    égalités. Un propriétaire sans octet n'y figure pas."""
    nombres = _sockets_by_owner(sockets, paquets, noms)
    resumes = {}
    for uid, comptes in (trafic or {}).items():
        if not any(comptes.values()):
            continue
        cle, genre, nom = _owner_key(uid, paquets, noms)
        resume = resumes.get(cle)
        if resume is None:
            resume = resumes[cle] = AppTraffic(genre, nom, sockets=nombres.get(cle, 0))
        if uid not in resume.uids:
            resume.uids.append(uid)
        for compte, octets in comptes.items():
            resume.bytes[compte] = resume.bytes.get(compte, 0) + octets
    for resume in resumes.values():
        resume.uids.sort()
    return sorted(resumes.values(), key=lambda r: (-r.total, r.kind, r.name, r.uids))


def processes_by_uid(processus, paquets, sockets=(), noms=None):
    """[UidProcesses] des processus de parse_ps qui tournent sous un uid
    du système ou un uid inconnu, regroupés comme by_app, chacun avec le
    nombre de `sockets` du même propriétaire : le plus de sockets
    d'abord, puis par uid. Les processus d'un paquet n'y figurent pas :
    le paquet les nomme déjà."""
    nombres = _sockets_by_owner(sockets, paquets, noms)
    groupes = {}
    for p in processus or ():
        cle, genre, nom = _owner_key(p.uid, paquets, noms)
        if genre not in ("system", "unknown"):
            continue
        groupe = groupes.get(cle)
        if groupe is None:
            groupe = groupes[cle] = UidProcesses(
                genre, nom, sockets=nombres.get(cle, 0)
            )
        if p.uid not in groupe.uids:
            groupe.uids.append(p.uid)
        if p.kernel:
            groupe.kernel += 1
        else:
            groupe.processes.append(p.name)
    for groupe in groupes.values():
        groupe.uids.sort()
        groupe.processes.sort()
    return sorted(groupes.values(), key=lambda g: (-g.sockets, g.uids))


def port_ranges(ports):
    """Les ports entiers en plages : [1, 2, 3, 7] → "1-3, 7" ; un port qui
    n'est pas un entier suit, tel quel."""
    entiers = sorted({p for p in ports if isinstance(p, int)})
    autres = sorted({str(p) for p in ports if not isinstance(p, int)})
    plages = []
    for port in entiers:
        if plages and port == plages[-1][1] + 1:
            plages[-1][1] = port
        else:
            plages.append([port, port])
    textes = [str(a) if a == b else f"{a}-{b}" for a, b in plages]
    return ", ".join(textes + autres)


def group_unnamed(sockets):
    """[UnnamedGroup] des sockets sans nom d'état : le plus de sockets
    d'abord, puis par protocole, adresse et uid."""
    groupes = {}
    for socket in sockets:
        cle = (socket.proto, socket.address, socket.state, socket.uid, socket.program)
        groupe = groupes.get(cle)
        if groupe is None:
            groupe = groupes[cle] = UnnamedGroup(*cle)
        groupe.count += 1
        if socket.port not in groupe.ports:
            groupe.ports.append(socket.port)
    for groupe in groupes.values():
        groupe.ports.sort(
            key=lambda p: (0, p, "") if isinstance(p, int) else (1, 0, str(p))
        )
    return sorted(
        groupes.values(),
        key=lambda g: (
            -g.count,
            g.proto,
            g.address,
            -1 if g.uid is None else g.uid,
            g.state,
            g.program,
        ),
    )


def mask_public(releve):
    """Une copie du relevé où chaque adresse publique, celle que
    remote_kind sans les réseaux des interfaces classe sur Internet,
    devient une étiquette MASK_PREFIX numérotée dans l'ordre de rencontre :
    les adresses des interfaces, leurs passerelles et leurs DNS, puis les
    adresses locales et distantes des sockets. La même adresse garde la
    même étiquette, une IPv4 dans IPv6 comptant comme l'IPv4, si bien que
    les hôtes distincts restent distincts. Le port et la longueur de
    préfixe restent. `masked` de la copie associe chaque étiquette au
    réseau de l'adresse remplacée, calculé avec les réseaux des interfaces
    d'origine (une adresse publique du réseau du téléphone reste
    « local »). Le relevé reçu ne change pas."""
    copie = copy.deepcopy(releve)
    reseaux = local_networks(releve.interfaces)
    etiquettes = {}

    def masquer(adresse):
        normale = _normal(adresse)
        if remote_kind(normale) != "internet":
            return adresse
        if normale not in etiquettes:
            etiquettes[normale] = f"{MASK_PREFIX}{len(etiquettes) + 1}"
            copie.masked[etiquettes[normale]] = remote_kind(normale, reseaux)
        return etiquettes[normale]

    def masquer_point(texte):
        adresse = split_endpoint(texte)[0]
        masquee = masquer(adresse)
        if masquee == adresse:
            return texte
        return f"{masquee}:{texte.rpartition(':')[2]}"

    for interface in copie.interfaces or ():
        adresses = []
        for adresse in interface.addresses:
            ip, barre, longueur = adresse.partition("/")
            adresses.append(masquer(ip) + barre + longueur)
        interface.addresses = adresses
        interface.gateways = [masquer(g) if g else g for g in interface.gateways]
        if interface.dns is not None:
            interface.dns = [masquer(d) for d in interface.dns]
    if copie.connectivity is not None:
        copie.connectivity.dns = {
            nom: [masquer(d) for d in dns]
            for nom, dns in copie.connectivity.dns.items()
        }
    for socket in copie.sockets + copie.unnamed:
        socket.address = masquer(socket.address)
        socket.remote = masquer_point(socket.remote)
    return copie


def export_data(releve, date, masque):
    """Le relevé en données que json écrit telles quelles, clés en
    anglais et sans phrase traduite, sans numéro de série : le format
    (EXPORT_FORMAT), `date` (texte ISO 8601 de l'export), `masque` (vrai
    quand les adresses publiques sont remplacées, mask_public) et les
    étiquettes, la source, les durées des lectures, les sockets avec leur
    propriétaire (genre et nom d'owner), leur exposition (exposure,
    l'interface qui porte leur adresse et exposed) ou le réseau de leur
    hôte distant et leur service, les sockets sans nom d'état, le
    résumé par appli, le trafic par appli (octets par `réseau_rx` et
    `réseau_tx`), les interfaces, ce que dit dumpsys connectivity, les
    processus et, par appId, les paquets des seuls uid que le relevé
    nomme (_app_ids), pas l'inventaire du téléphone. Une lecture qui n'a
    rien donné vaut None."""
    paquets = releve.packages
    noms = releve.names

    def proprietaire(uid):
        genre, nom = owner(uid, paquets, noms)
        return {"kind": genre, "name": nom}

    def socket(s):
        donnees = dataclasses.asdict(s)
        donnees["owner"] = proprietaire(s.uid)
        if s.listening:
            donnees["exposure"] = exposure(s.address)
            interface = address_interface(s.address, releve.interfaces)
            donnees["interface"] = interface.name if interface else None
            donnees["exposed"] = exposed(s, releve.interfaces)
        else:
            donnees["remote_network"] = remote_network(s, releve)
        donnees["service"] = service(s)
        return donnees

    def resume(r):
        donnees = dataclasses.asdict(r)
        donnees["remotes"] = sorted(r.remotes)
        return donnees

    def trafic(a):
        donnees = dataclasses.asdict(a)
        donnees["bytes"] = {f"{r}_{s}": n for (r, s), n in sorted(a.bytes.items())}
        return donnees

    def liste(elements):
        if elements is None:
            return None
        return [dataclasses.asdict(e) for e in elements]

    return {
        "format": EXPORT_FORMAT,
        "date": date,
        "public_addresses_masked": masque,
        "masked": dict(releve.masked),
        "source": releve.source,
        "durations_s": {
            "ports": round(releve.ports_s, 3),
            "packages": round(releve.packages_s, 3),
            "traffic": round(releve.traffic_s, 3),
            "network": round(releve.network_s, 3),
            "processes": round(releve.processes_s, 3),
        },
        "sockets": [socket(s) for s in releve.sockets],
        "unnamed": [
            dict(dataclasses.asdict(s), owner=proprietaire(s.uid))
            for s in releve.unnamed
        ],
        "apps": [
            resume(r)
            for r in by_app(
                releve.sockets, paquets, noms, releve.unnamed, releve.interfaces
            )
        ],
        "traffic": None
        if releve.traffic is None
        else [
            trafic(a)
            for a in traffic_by_app(releve.traffic, paquets, releve.sockets, noms)
        ],
        "interfaces": liste(releve.interfaces),
        "connectivity": None
        if releve.connectivity is None
        else dataclasses.asdict(releve.connectivity),
        "processes": liste(releve.processes),
        "packages": None
        if paquets is None
        else {
            str(app_id): paquets[app_id]
            for app_id in sorted(_app_ids(releve))
            if app_id in paquets
        },
    }


def _app_ids(releve):
    """Les appId des uid que le relevé nomme : sockets, sockets sans nom
    d'état, trafic et processus."""
    uids = [s.uid for s in releve.sockets + releve.unnamed]
    uids += list(releve.traffic or ())
    uids += [p.uid for p in releve.processes or ()]
    return {u % PER_USER_RANGE for u in uids if u is not None and u >= 0}


@dataclasses.dataclass
class Changes:
    """Ce qui change d'un relevé au suivant, dans l'ordre de sort_key :
    `opened` et `closed` les sockets à l'écoute apparus et disparus,
    `appeared` et `gone` les connexions établies apparues et
    disparues."""

    opened: list = dataclasses.field(default_factory=list)
    closed: list = dataclasses.field(default_factory=list)
    appeared: list = dataclasses.field(default_factory=list)
    gone: list = dataclasses.field(default_factory=list)

    def __bool__(self):
        return bool(self.opened or self.closed or self.appeared or self.gone)


def socket_key(socket):
    """Ce qui reconnaît un socket d'un relevé à l'autre : protocole,
    adresse locale normalisée (_normal), port, uid, et pour une connexion
    son hôte (remote_host) et son port distants. Le processus n'en est
    pas : ss le donne pour certains sockets seulement."""
    if socket.listening:
        distant = ("", None)
    else:
        distant = (remote_host(socket), socket.remote_port)
    return (
        socket.proto,
        _normal(socket.address),
        socket.port,
        socket.listening,
        socket.uid,
    ) + distant


def compare(avant, apres):
    """Les Changes des sockets retenus d'`avant` à `apres`, comptés comme
    un multiensemble de socket_key : un second socket sur la même clé
    compte comme apparu."""

    def ecart(sockets, autres):
        restants = collections.Counter(socket_key(s) for s in autres)
        nouveaux = []
        for s in sockets:
            cle = socket_key(s)
            if restants[cle]:
                restants[cle] -= 1
            else:
                nouveaux.append(s)
        return nouveaux

    apparus = ecart(apres.sockets, avant.sockets)
    partis = ecart(avant.sockets, apres.sockets)
    return Changes(
        opened=[s for s in apparus if s.listening],
        closed=[s for s in partis if s.listening],
        appeared=[s for s in apparus if not s.listening],
        gone=[s for s in partis if not s.listening],
    )


def _packages(serial, adb, run):
    for args in PACKAGES_ARGS:
        code, sortie = mobile_adb.lancer(
            adb, ["-s", serial] + args, run=run, erreurs=False
        )
        paquets = parse_packages(sortie) if code == 0 else {}
        if paquets:
            return paquets
    return None


def read(serial, adb="adb", run=None, horloge=None):
    """Un Releve de `serial` : ss, sinon netstat, sinon /proc/net, puis la
    liste des paquets, le trafic, les interfaces, dumpsys connectivity et
    les processus quand une source a répondu ; ss et netstat ne servent que s'ils listent
    au moins un socket, et ss jamais quand il dit n'avoir pas accès à
    netlink (NETLINK_DENIED). Un appareil qui refuse
    adb rend un relevé vide, sans source, et le message d'adb dans
    `error`. Chaque commande adb a le délai de mobile_adb.lancer ; un délai
    dépassé vaut un refus. `horloge` (défaut time.monotonic) sert les
    tests."""
    horloge = horloge or time.monotonic
    releve = Releve()
    erreur = ""
    debut = releve.started = horloge()
    for source, args, parse in (
        ("ss", SS_ARGS, parse_ss),
        ("netstat", NETSTAT_ARGS, parse_netstat),
        ("proc", PROC_ARGS, parse_proc_net),
    ):
        code, sortie = mobile_adb.lancer(adb, ["-s", serial] + args, run=run)
        if source == "ss" and NETLINK_DENIED in sortie:
            erreur = NETLINK_DENIED
            continue
        # La boucle de PROC_ARGS rend le code du dernier cat : un udp6
        # absent ne la rend pas inutilisable, d'où l'analyse sans le code.
        # /proc/net est la source qui ne se refuse pas : une liste vide de
        # ss ou de netstat, qu'un refus muet peut rendre, passe à la suite.
        sockets = parse(sortie) if code == 0 or source == "proc" else None
        if sockets or (sockets is not None and source == "proc"):
            releve.source = source
            releve.sockets = sorted(keep(sockets), key=sort_key)
            releve.unnamed = sorted(
                (s for s in sockets if unnamed_state(s)), key=sort_key
            )
            break
        erreur = sortie.strip() or erreur
    releve.ports_s = horloge() - debut
    if releve.source is None:
        releve.error = erreur
        return releve
    debut = horloge()
    releve.packages = _packages(serial, adb, run)
    releve.packages_s = horloge() - debut
    debut = horloge()
    code, sortie = mobile_adb.lancer(
        adb, ["-s", serial] + TRAFFIC_ARGS, run=run, erreurs=False
    )
    releve.traffic = parse_netstats(sortie) if code == 0 else None
    releve.traffic_s = horloge() - debut
    debut = horloge()
    _code, sortie = mobile_adb.lancer(
        adb, ["-s", serial] + NETWORK_ARGS, run=run, erreurs=False
    )
    reseau = parse_ip(sortie)
    code, sortie = mobile_adb.lancer(
        adb, ["-s", serial] + CONNECTIVITY_ARGS, run=run, erreurs=False
    )
    releve.connectivity = parse_connectivity(sortie) if code == 0 else None
    if reseau is not None:
        releve.interfaces = interfaces(*reseau, releve.connectivity)
        # Un socket de lien local n'est exposé que selon son interface :
        # l'ordre de sort_key se refait une fois les interfaces lues.
        releve.sockets.sort(key=lambda s: sort_key(s, releve.interfaces))
    releve.network_s = horloge() - debut
    debut = horloge()
    code, sortie = mobile_adb.lancer(
        adb, ["-s", serial] + PROCESS_ARGS, run=run, erreurs=False
    )
    releve.processes = parse_ps(sortie) if code == 0 else None
    releve.processes_s = horloge() - debut
    return releve
