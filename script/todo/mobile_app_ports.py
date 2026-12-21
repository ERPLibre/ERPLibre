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
`::1`, et leur forme IPv4 dans IPv6), ou une adresse précise du téléphone.
Seule la boucle locale reste hors du réseau.

Les fonctions `parse_*`, `exposure`, `owner`, `service` et `sort_key`
travaillent sur des chaînes, sans I/O ; `read` passe par mobile_adb et son
exécuteur injectable. Aucune phrase affichée : mobile_menu traduit.
"""

import dataclasses
import ipaddress
import re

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

#: Les uid du système nommés par android_filesystem_config.h (AID_*).
SYSTEM_UIDS = {
    0: "root",
    1000: "system",
    1001: "radio",
    1002: "bluetooth",
    1010: "wifi",
    1013: "media",
    2000: "shell",
}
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

_TCP_STATES_HEX = {0x01: ESTABLISHED, 0x0A: LISTEN}
_UDP_STATES_HEX = {0x01: ESTABLISHED, 0x07: UNCONN}
# ss et netstat nomment les états autrement que /proc ; ramenés à un nom.
_STATE_NAMES = {
    "LISTEN": LISTEN,
    "ESTAB": ESTABLISHED,
    "ESTABLISHED": ESTABLISHED,
    "UNCONN": UNCONN,
}
_RE_PAQUET = re.compile(r"^package:(\S+)\s+uid:([\d,]+)")
_RE_SS_UID = re.compile(r"\buid:(\d+)")
_RE_SS_INO = re.compile(r"\bino:\d+")
_RE_SS_USERS = re.compile(r'users:\(\("([^"]+)"')
_RE_SECTION_PROC = re.compile(r"^## (\w+)$")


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
    dernier message d'adb d'un relevé qui n'a rien donné. `unnamed` compte
    les sockets laissés de côté parce que le téléphone ne nomme pas leur
    état (UNKNOWN de netstat, code hors liste de /proc)."""

    source: str = None
    sockets: list = dataclasses.field(default_factory=list)
    packages: dict = None
    error: str = ""
    unnamed: int = 0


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


def keep(sockets):
    """Les sockets à l'écoute et les connexions établies."""
    return [s for s in sockets if s.state in KEPT_STATES]


def unnamed_state(socket):
    """Vrai quand le téléphone ne nomme pas l'état du socket : UNKNOWN de
    netstat ou d'un ss illisible, code hexadécimal hors liste de /proc."""
    return socket.state == "UNKNOWN" or socket.state.startswith("0x")


def exposure(adresse):
    """ "all" pour toutes les adresses, "loopback" pour la boucle locale,
    "address" pour une adresse précise (ou illisible)."""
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
    return "address"


def exposed(socket):
    """Vrai pour un socket à l'écoute hors de la boucle locale."""
    return socket.listening and exposure(socket.address) != "loopback"


def owner(uid, paquets):
    """(genre, nom) du propriétaire d'un uid : ("package", "a, b"),
    ("system", nom AID ou "") ou ("unknown", "")."""
    if uid is None:
        return "unknown", ""
    app_id = uid % PER_USER_RANGE
    if app_id < FIRST_APP_ID:
        return "system", SYSTEM_UIDS.get(app_id, "")
    if app_id <= LAST_APP_ID and paquets and app_id in paquets:
        return "package", ", ".join(paquets[app_id])
    return "unknown", ""


def service(socket):
    """Le nom d'usage du port qui caractérise le socket : le port local
    pour un socket à l'écoute, le port distant pour une connexion."""
    port = socket.port if socket.listening else socket.remote_port
    return SERVICES.get(port, "") if isinstance(port, int) else ""


def sort_key(socket):
    """Les sockets exposés d'abord, puis ceux de la boucle locale, puis les
    connexions ; dans chaque groupe, par port puis par protocole."""
    if socket.listening:
        groupe = 0 if exposed(socket) else 1
    else:
        groupe = 2
    port = socket.port if isinstance(socket.port, int) else 1 << 17
    return (groupe, port, socket.proto, socket.address, socket.remote)


def _packages(serial, adb, run):
    for args in PACKAGES_ARGS:
        code, sortie = mobile_adb.lancer(
            adb, ["-s", serial] + args, run=run, erreurs=False
        )
        paquets = parse_packages(sortie) if code == 0 else {}
        if paquets:
            return paquets
    return None


def read(serial, adb="adb", run=None):
    """Un Releve de `serial` : ss, sinon netstat, sinon /proc/net, puis la
    liste des paquets quand une source a répondu ; ss et netstat ne
    servent que s'ils listent au moins un socket, et ss jamais quand il dit
    n'avoir pas accès à netlink (NETLINK_DENIED). Un appareil qui refuse
    adb rend un relevé vide, sans source, et le message d'adb dans
    `error`."""
    releve = Releve()
    erreur = ""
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
            releve.unnamed = sum(1 for s in sockets if unnamed_state(s))
            break
        erreur = sortie.strip() or erreur
    if releve.source is None:
        releve.error = erreur
        return releve
    releve.packages = _packages(serial, adb, run)
    return releve
