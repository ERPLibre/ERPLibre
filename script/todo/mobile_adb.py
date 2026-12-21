#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les appareils Android vus par adb : liste, adb par Wi-Fi, appairage
sans câble, adresse retenue et pas de reconnexion, journaux de
l'application ERPLibre Home, version de la WebView servie.

Le module ne contient aucune phrase affichée ni aucune invite : le menu
(mobile_menu) traduit et affiche. Chaque commande passe par un exécuteur
injectable, `run` (défaut : subprocess.run) ou `popen` (défaut :
subprocess.Popen), que les tests remplacent : aucun test ne lance adb.

Les fonctions qui interrogent un téléphone rendent (succès, message d'adb)
ou une valeur absente (None, liste vide) : un téléphone débranché entre
deux commandes est un cas ordinaire, pas une exception.
"""

import contextlib
import dataclasses
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

#: Le paquet Android de l'application mobile ERPLibre tant qu'elle n'est pas
#: renommée. Le paquet installé se lit par app_package().
PAQUET_DEFAUT = "ca.erplibre.home"

#: Le build.gradle de l'application, relatif à la racine du dépôt. Son
#: `applicationId` est le paquet installé : `rename_android.sh`, que lance
#: la personnalisation du TODO, le réécrit sans toucher l'`appId` de
#: capacitor.config.json.
GRADLE_APP = Path(
    "mobile", "erplibre_home_mobile", "android", "app", "build.gradle"
)

# `applicationId "x.y"`, `applicationId = 'x.y'` ; `applicationIdSuffix`
# ne correspond pas.
_APPLICATION_ID = re.compile(
    r"""^\s*applicationId\s*=?\s*["']([A-Za-z][\w.]*)["']""", re.M
)

#: Le port que `adb tcpip` ouvre et que `adb connect` vise par défaut.
PORT_TCPIP = 5555

#: Les étiquettes du plugin Stream Deck de l'application, plus ce qui dit
#: pourquoi un périphérique USB est refusé ou un processus tombe. `*:S` tait
#: tout le reste.
FILTRE_STREAMDECK = (
    "StreamDeckPlugin:V",
    "StreamDeckSession:V",
    "StreamDeckPerm:V",
    "StreamDeckLifecycle:V",
    "Capacitor/Console:W",
    "AndroidRuntime:E",
    "UsbHostManager:I",
    "*:S",
)

#: Les filtres de journal offerts, dans l'ordre du menu.
PRESETS = ("streamdeck", "app", "all")

# « hôte:port » : une adresse IPv4 ou un nom, puis un port.
_RE_HOTE_PORT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]*:(\d{1,5})$")
# Le nom mDNS d'un appareil connecté par le débogage sans fil.
_RE_MDNS = re.compile(r"\._adb(?:-tls-connect)?\._tcp\.?$")
_RE_EMULATEUR = re.compile(r"^emulator-\d+$")
_RE_IPV4 = r"(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})"
# « dev X » d'une interface Wi-Fi dans `ip route` : wlan0, wlan1, swlan0
# (point d'accès), wifi0.
_RE_DEV_WIFI = re.compile(r"\bdev (?:s?wlan|wifi)\S*")
# Les mots par lesquels adb dit un échec tout en sortant parfois en 0.
_RE_ECHEC = re.compile(r"failed|cannot|unable|error", re.I)


@dataclasses.dataclass
class Appareil:
    """Une ligne de `adb devices -l`.

    `transport` vaut "wifi" pour un série « hôte:port » ou un nom mDNS,
    "emulator" pour un émulateur local, "usb" sinon. `model`, `product` et
    `device` sont vides quand adb ne les donne pas (appareil
    `unauthorized` ou `offline`)."""

    serial: str
    state: str
    transport: str
    model: str = ""
    product: str = ""
    device: str = ""

    @property
    def pret(self):
        """Vrai si adb accepte des commandes pour cet appareil."""
        return self.state == "device"


def adb_path(environ=None, home=None):
    """Le chemin de l'exécutable adb, ou None.

    Le PATH d'abord, puis `platform-tools/adb` sous $ANDROID_SDK_ROOT,
    $ANDROID_HOME et ~/Android/Sdk, l'emplacement par défaut d'Android
    Studio : un SDK installé par Android Studio n'est pas dans le PATH."""
    trouve = shutil.which("adb")
    if trouve:
        return trouve
    environ = os.environ if environ is None else environ
    home = Path.home() if home is None else Path(home)
    racines = [environ.get("ANDROID_SDK_ROOT"), environ.get("ANDROID_HOME")]
    racines.append(str(home / "Android" / "Sdk"))
    for racine in racines:
        if not racine:
            continue
        candidat = Path(racine) / "platform-tools" / "adb"
        if candidat.is_file() and os.access(candidat, os.X_OK):
            return str(candidat)
    return None


def lancer(adb, args, timeout=30, run=None, erreurs=True):
    """Lance `adb args`, rend (code, sortie et erreurs réunies).

    `erreurs` faux rend la sortie standard seule : adb écrit sur l'erreur
    standard les avis de son serveur (démarrage, versions client et serveur
    différentes), qu'un analyseur de liste lirait comme des lignes.

    Un délai dépassé rend le code 124 et un exécutable introuvable 127,
    comme un shell : l'appelant n'a qu'un cas, un code non nul. La sortie
    est lue en UTF-8, un octet invalide remplacé par U+FFFD : un outil du
    téléphone qui écrit un octet hors UTF-8 (ss sans netlink, par exemple)
    ne fait plus lever UnicodeDecodeError à l'appelant."""
    run = run or subprocess.run
    try:
        res = run(
            [adb] + list(args),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except OSError as e:
        return 127, str(e)
    sortie = res.stdout or ""
    if erreurs:
        sortie += res.stderr or ""
    return res.returncode, sortie


def transport_de(serial):
    """ "wifi", "emulator" ou "usb", d'après la forme du numéro de série."""
    if _RE_MDNS.search(serial):
        return "wifi"
    if _RE_HOTE_PORT.match(serial):
        return "wifi"
    if _RE_EMULATEUR.match(serial):
        return "emulator"
    return "usb"


def parse_devices(texte):
    """La sortie de `adb devices -l` en liste d'Appareil.

    L'en-tête « List of devices attached », les lignes « * daemon … » du
    démarrage du serveur et les lignes vides sont ignorés. L'état
    « no permissions (…) » tient en plusieurs mots : il est rendu
    "no permissions", sans l'explication qui suit."""
    appareils = []
    for ligne in texte.splitlines():
        ligne = ligne.strip()
        if (
            not ligne
            or ligne.startswith("*")
            or ligne.startswith("List of devices")
        ):
            continue
        morceaux = ligne.split()
        if len(morceaux) < 2:
            continue
        serial = morceaux[0]
        if morceaux[1] == "no" and morceaux[2:3] == ["permissions"]:
            etat = "no permissions"
        else:
            etat = morceaux[1]
        champs = dict(
            m.split(":", 1)
            for m in morceaux[2:]
            if re.match(r"^(model|product|device):", m)
        )
        appareils.append(
            Appareil(
                serial=serial,
                state=etat,
                transport=transport_de(serial),
                model=champs.get("model", ""),
                product=champs.get("product", ""),
                device=champs.get("device", ""),
            )
        )
    return appareils


def devices(adb, run=None):
    """Les appareils que voit le serveur adb ; liste vide si adb échoue.

    La sortie standard seule est lue : un avis du serveur sur l'erreur
    standard deviendrait un faux appareil."""
    code, sortie = lancer(adb, ["devices", "-l"], run=run, erreurs=False)
    if code != 0:
        return []
    return parse_devices(sortie)


def _ipv4_wlan(texte):
    """La première adresse « inet A.B.C.D/n » de `ip addr`, ou None."""
    trouve = re.search(r"\binet " + _RE_IPV4 + r"/", texte)
    return trouve.group(1) if trouve else None


def _ipv4_route(texte):
    """L'adresse « src A.B.C.D » d'une route Wi-Fi de `ip route`, ou None.

    Seules comptent les routes d'une interface Wi-Fi (`_RE_DEV_WIFI`) : une
    route de données mobiles (rmnet, ccmni…) ou de VPN porte une adresse que
    l'ordinateur ne joint pas, et passer adbd en TCP pour elle ne mène qu'à
    des `adb connect` en échec. None laisse l'appelant dire que le
    téléphone n'a pas d'adresse Wi-Fi."""
    for ligne in texte.splitlines():
        if not _RE_DEV_WIFI.search(ligne):
            continue
        trouve = re.search(r"\bsrc " + _RE_IPV4, ligne)
        if trouve and not trouve.group(1).startswith("127."):
            return trouve.group(1)
    return None


def wifi_ip(serial, adb="adb", run=None):
    """L'adresse IPv4 Wi-Fi du téléphone, ou None s'il n'en a pas.

    `ip addr show wlan0` d'abord ; `ip route` ensuite, pour un téléphone
    dont l'interface Wi-Fi porte un autre nom."""
    code, sortie = lancer(
        adb,
        ["-s", serial, "shell", "ip", "-f", "inet", "addr", "show", "wlan0"],
        run=run,
    )
    if code == 0:
        ip = _ipv4_wlan(sortie)
        if ip:
            return ip
    code, sortie = lancer(adb, ["-s", serial, "shell", "ip", "route"], run=run)
    if code == 0:
        return _ipv4_route(sortie)
    return None


def _resultat(code, sortie, reussite):
    """(succès, message) : `reussite` est le motif que la sortie porte
    quand adb a réussi, aucun mot d'échec ne devant l'accompagner."""
    message = sortie.strip()
    bas = message.lower()
    ok = code == 0 and reussite in bas and not _RE_ECHEC.search(bas)
    return ok, message


def enable_tcpip(serial, port=PORT_TCPIP, adb="adb", run=None):
    """Passe adbd du téléphone en TCP sur `port` ; rend (succès, message).

    Le mode TCP dure jusqu'au prochain redémarrage du téléphone."""
    code, sortie = lancer(adb, ["-s", serial, "tcpip", str(port)], run=run)
    return _resultat(code, sortie, "restarting")


def connect(hote_port, adb="adb", run=None):
    """`adb connect hote_port` ; rend (succès, message).

    adb sort en 0 même sur un échec : seul le texte tranche. « connected
    to » et « already connected to » réussissent, « failed », « cannot »
    et « unable » échouent."""
    code, sortie = lancer(adb, ["connect", hote_port], timeout=20, run=run)
    return _resultat(code, sortie, "connected to")


def connect_retry(
    hote_port, essais=5, pause=1.0, adb="adb", run=None, dormir=None
):
    """`connect` répété jusqu'à `essais` fois, `pause` secondes entre deux :
    adbd redémarre après `tcpip` et refuse les connexions le temps de
    rouvrir son port. Rend le dernier (succès, message)."""
    dormir = dormir or time.sleep
    resultat = (False, "")
    for i in range(max(1, essais)):
        if i:
            dormir(pause)
        resultat = connect(hote_port, adb=adb, run=run)
        if resultat[0]:
            break
    return resultat


def disconnect(hote_port=None, adb="adb", run=None):
    """`adb disconnect [hote_port]` ; sans argument, tous les appareils
    Wi-Fi. Rend (succès, message)."""
    args = ["disconnect"] + ([hote_port] if hote_port else [])
    code, sortie = lancer(adb, args, run=run)
    return _resultat(code, sortie, "disconnected")


def pair(hote_port, code_appairage, adb="adb", run=None):
    """`adb pair hote_port code` (Android 11+, Débogage sans fil) ; rend
    (succès, message). Le port d'appairage n'est pas celui de connexion."""
    code, sortie = lancer(
        adb, ["pair", hote_port, code_appairage], timeout=30, run=run
    )
    return _resultat(code, sortie, "successfully paired")


def valid_host_port(texte):
    """Vrai si `texte` est « hôte:port » avec un port de 1 à 65535."""
    trouve = _RE_HOTE_PORT.match(texte or "")
    return bool(trouve) and 1 <= int(trouve.group(1)) <= 65535


def _mdns_services(texte, service):
    """Les « hôte:port » du type `service` dans la sortie de
    `adb mdns services`, sans doublon, dans l'ordre."""
    trouves = []
    for ligne in texte.splitlines():
        if service not in ligne:
            continue
        for morceau in ligne.split():
            if valid_host_port(morceau) and morceau not in trouves:
                trouves.append(morceau)
    return trouves


def mdns_connect_services(texte):
    """Les « hôte:port » des services `_adb-tls-connect._tcp` de la sortie
    de `adb mdns services`, sans doublon, dans l'ordre : ce que le
    téléphone annonce pour la connexion, une fois appairé."""
    return _mdns_services(texte, "_adb-tls-connect._tcp")


def mdns_pairing_services(texte):
    """Les « hôte:port » des services `_adb-tls-pairing._tcp` de la sortie
    de `adb mdns services`, sans doublon, dans l'ordre : ce que le
    téléphone annonce tant que son écran « Associer l'appareil avec un
    code » reste ouvert. Le port change à chaque ouverture de l'écran."""
    return _mdns_services(texte, "_adb-tls-pairing._tcp")


def find_pairing_services(
    essais=3, pause=1.0, adb="adb", run=None, dormir=None
):
    """Les « hôte:port » d'appairage annoncés par mDNS, liste vide si aucun.

    Plusieurs téléphones peuvent avoir l'écran d'appairage ouvert : la
    liste les rend tous, au menu de faire choisir. L'annonce paraît
    parfois une seconde après l'ouverture de l'écran : `essais` lectures,
    `pause` secondes entre deux, jusqu'à la première qui trouve."""
    dormir = dormir or time.sleep
    for i in range(max(1, essais)):
        if i:
            dormir(pause)
        code, sortie = lancer(adb, ["mdns", "services"], run=run)
        services = mdns_pairing_services(sortie) if code == 0 else []
        if services:
            return services
    return []


def find_connect_port(
    hote, essais=3, pause=1.0, adb="adb", run=None, dormir=None
):
    """L'« hôte:port » de connexion que `hote` annonce par mDNS, ou None.

    Le service d'un autre hôte n'est jamais rendu, même seul : c'est un
    autre téléphone du réseau dont le débogage sans fil est actif, et s'y
    connecter le ferait passer pour celui qu'on vient d'appairer. La
    découverte prend parfois une seconde après l'appairage : `essais`
    lectures, `pause` secondes entre deux."""
    dormir = dormir or time.sleep
    for i in range(max(1, essais)):
        if i:
            dormir(pause)
        code, sortie = lancer(adb, ["mdns", "services"], run=run)
        services = mdns_connect_services(sortie) if code == 0 else []
        memes = [s for s in services if s.rsplit(":", 1)[0] == hote]
        if memes:
            return memes[0]
    return None


def wait_ready(
    serial,
    delai=10.0,
    pause=0.5,
    adb="adb",
    run=None,
    dormir=None,
    horloge=None,
):
    """Attend que `serial` soit à l'état device, au plus `delai` secondes.
    Rend vrai s'il l'est : après `tcpip`, adbd redémarre et l'appareil
    disparaît un instant de la liste."""
    dormir = dormir or time.sleep
    horloge = horloge or time.monotonic
    fin = horloge() + delai
    while True:
        for a in devices(adb, run=run):
            if a.serial == serial and a.pret:
                return True
        if horloge() >= fin:
            return False
        dormir(pause)


def remember(memory, hote_port, appareil):
    """Un nouveau souvenir : `memory` copié, `address` = `hote_port`,
    `model` et `serial_usb` tirés de `appareil` ; `memory` n'est pas
    modifié.

    `appareil` est l'Appareil qui a mené à la connexion : celui du câble
    pour adb par Wi-Fi, celui de l'adresse Wi-Fi après un appairage, ou
    None. Un appareil USB donne son série. Un appareil Wi-Fi ne le connaît
    pas : le série retenu reste quand le modèle est le même, et devient ""
    sinon, pour ne jamais rattacher l'adresse d'un téléphone au câble d'un
    autre."""
    nouveau = dict(memory)
    modele = appareil.model if appareil else ""
    if appareil and appareil.transport == "usb":
        serie = appareil.serial
    elif modele and modele == memory.get("model"):
        serie = memory.get("serial_usb", "")
    else:
        serie = ""
    nouveau.update(address=hote_port, model=modele, serial_usb=serie)
    return nouveau


def remembered_address(memory):
    """L'« hôte:port » retenu, ou None s'il manque ou est mal formé."""
    adresse = memory.get("address")
    if isinstance(adresse, str) and valid_host_port(adresse):
        return adresse
    return None


#: Ce que dit le pas de reconnexion quand plus rien ne mène au téléphone ;
#: l'appelant le passe par t().
MESSAGE_PERDU = "lost: plug USB or pair"

#: Les essais de `adb connect` d'un pas de reconnexion. Le pas tourne à
#: intervalle régulier : il reste court, le suivant réessaie.
ESSAIS_PAS = 2


def _par_usb(memory, ancienne, adb, run, dormir):
    """Le pas 3 de reconnect_step : `wifi_ip`, `tcpip` puis connexion
    par le câble. Rend (statut, souvenir, message)."""
    serie = memory["serial_usb"]
    ip = wifi_ip(serie, adb=adb, run=run)
    if not ip:
        return "lost", dict(memory), "no Wi-Fi address on the phone"
    ok, message = enable_tcpip(serie, adb=adb, run=run)
    if not ok:
        return "lost", dict(memory), message
    wait_ready(serie, adb=adb, run=run, dormir=dormir)
    nouvelle = f"{ip}:{PORT_TCPIP}"
    ok, message = connect_retry(
        nouvelle, essais=ESSAIS_PAS, adb=adb, run=run, dormir=dormir
    )
    if not ok:
        return "lost", dict(memory), message
    statut = "reconnected" if nouvelle == ancienne else "phone_ip_changed"
    return statut, dict(memory, address=nouvelle), message


def reconnect_step(memory, adb="adb", run=None, dormir=None):
    """Un pas de reconnexion du téléphone retenu ; rend (statut, nouveau
    souvenir, message). `memory` n'est pas modifié.

    Les pas, dans l'ordre, le premier qui aboutit l'emporte :

    1. l'adresse retenue est prête dans `adb devices` : "ok", sans rien
       lancer de plus ;
    2. `connect_retry` sur l'adresse retenue : "reconnected" si une
       relecture de `adb devices` la montre prête. Listée sans être
       prête (offline, unauthorized), elle est d'abord déconnectée : le
       serveur adb garde un transport perdu dans sa liste tant qu'il le
       retente, et répond « already connected to » à toute connexion à
       la même adresse sans rien rétablir ;
    3. le série USB retenu est prêt par le câble : `wifi_ip`, `tcpip`,
       connexion à la nouvelle adresse, retenue ; "phone_ip_changed" si
       l'adresse change, "reconnected" sinon. Un échec à ce pas rend
       "lost" avec le message d'adb : le câble est là, mDNS n'y ajoute
       rien ;
    4. sans câble : le port qu'annonce par mDNS l'hôte de l'adresse
       retenue (débogage sans fil d'Android 11+, dont le port change),
       retenu : "mdns" ;
    5. sinon "lost" et MESSAGE_PERDU.

    Le message est la sortie d'adb, ou une phrase anglaise courte que
    l'appelant traduit ; le statut est ce qu'il affiche."""
    adresse = remembered_address(memory)
    appareils = devices(adb, run=run)
    pret = {a.serial for a in appareils if a.pret}
    if adresse and adresse in pret:
        return "ok", dict(memory), adresse
    if adresse:
        if adresse in {a.serial for a in appareils}:
            disconnect(adresse, adb=adb, run=run)
        ok, message = connect_retry(
            adresse, essais=ESSAIS_PAS, adb=adb, run=run, dormir=dormir
        )
        if ok and any(
            a.serial == adresse and a.pret for a in devices(adb, run=run)
        ):
            return "reconnected", dict(memory), message
    serie = memory.get("serial_usb")
    usb = {a.serial for a in appareils if a.pret and a.transport == "usb"}
    if serie and serie in usb:
        return _par_usb(memory, adresse, adb, run, dormir)
    if adresse:
        hote = adresse.rsplit(":", 1)[0]
        cible = find_connect_port(
            hote, essais=1, adb=adb, run=run, dormir=dormir
        )
        if cible:
            ok, message = connect(cible, adb=adb, run=run)
            if ok:
                return "mdns", dict(memory, address=cible), message
    return "lost", dict(memory), MESSAGE_PERDU


def app_package(racine):
    """Le paquet Android de l'application : le premier `applicationId` du
    build.gradle sous `racine` (GRADLE_APP), ou PAQUET_DEFAUT quand le
    fichier manque ou n'en déclare aucun."""
    try:
        texte = (Path(racine) / GRADLE_APP).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return PAQUET_DEFAUT
    trouve = _APPLICATION_ID.search(texte)
    return trouve.group(1) if trouve else PAQUET_DEFAUT


def app_pid(serial, adb="adb", run=None, paquet=PAQUET_DEFAUT):
    """Le pid de l'application `paquet` sur le téléphone, ou None si elle
    ne tourne pas. `pidof` peut en rendre plusieurs : le premier."""
    code, sortie = lancer(
        adb, ["-s", serial, "shell", "pidof", paquet], run=run
    )
    if code != 0:
        return None
    for morceau in sortie.split():
        if morceau.isascii() and morceau.isdigit():
            return int(morceau)
    return None


def logcat_argv(adb, serial, preset, pid=None):
    """L'argv de `adb logcat` pour le filtre `preset`, toujours en
    `-v time`. "streamdeck" garde FILTRE_STREAMDECK, "app" le seul
    processus `pid` (exigé), "all" tout. Lève ValueError sinon."""
    argv = [adb, "-s", serial, "logcat", "-v", "time"]
    if preset == "streamdeck":
        return argv + list(FILTRE_STREAMDECK)
    if preset == "app":
        if pid is None:
            raise ValueError("the app preset needs a pid")
        return argv + [f"--pid={pid}"]
    if preset == "all":
        return argv
    raise ValueError(f"unknown preset: {preset}")


def logcat_clear(serial, adb="adb", run=None):
    """Vide le tampon du journal du téléphone ; rend (succès, message)."""
    code, sortie = lancer(adb, ["-s", serial, "logcat", "-c"], run=run)
    return code == 0, sortie.strip()


def device_time_ms(serial, adb="adb", run=None):
    """L'heure du téléphone, `date +%s`, en millisecondes depuis l'époque
    et tronquée à la seconde, ou None quand adb échoue ou rend autre chose
    qu'un entier."""
    code, sortie = lancer(
        adb, ["-s", serial, "shell", "date", "+%s"], run=run, erreurs=False
    )
    texte = sortie.strip()
    if code != 0 or not (texte.isascii() and texte.isdigit()):
        return None
    return int(texte) * 1000


def logcat_dump(serial, adb="adb", run=None):
    """Le tampon du journal du téléphone, `logcat -d`, sortie standard
    seule ; rend (succès, texte)."""
    code, sortie = lancer(
        adb, ["-s", serial, "logcat", "-d"], run=run, erreurs=False
    )
    return code == 0, sortie


def force_stop(serial, package, adb="adb", run=None):
    """`am force-stop package` : tue le processus de l'application et ce
    qu'il tient en mémoire ; rend (succès, message).

    `am force-stop` n'écrit rien quand il réussit, paquet absent compris :
    le succès est un code 0 sans mot d'échec dans la sortie."""
    code, sortie = lancer(
        adb, ["-s", serial, "shell", "am", "force-stop", package], run=run
    )
    message = sortie.strip()
    return code == 0 and not _RE_ECHEC.search(message), message


def am_start(serial, component, extras=(), adb="adb", run=None):
    """`am start -n component`, chaque couple (clé, valeur) de `extras`
    passé en `--es` ; rend (succès, message).

    `am` sort en 0 même quand l'activité n'existe pas : seul le texte
    tranche, « Starting: » sans mot d'échec."""
    args = ["-s", serial, "shell", "am", "start", "-n", component]
    for cle, valeur in extras:
        args += ["--es", cle, valeur]
    code, sortie = lancer(adb, args, run=run)
    return _resultat(code, sortie, "starting:")


def private_dir(racine):
    """`<racine>/private/mobile`, créé au besoin et remis en 0700.

    Ce qui s'y écrit — journal de téléphone, configuration des tests —
    peut porter des données personnelles ou l'adresse d'un serveur, et
    `private/` est le seul endroit du dépôt qui en accepte."""
    dossier = Path(racine) / "private" / "mobile"
    dossier.mkdir(parents=True, exist_ok=True)
    os.chmod(dossier, 0o700)
    return dossier


def memory_path(racine):
    """`<racine>/private/mobile/adb.json`, le souvenir du menu."""
    return Path(racine) / "private" / "mobile" / "adb.json"


def load_memory(racine):
    """Le souvenir du menu, ou {} : un fichier absent, illisible, mal
    formé ou qui ne porte pas un objet JSON rend {}, sans lever."""
    try:
        texte = memory_path(racine).read_text(encoding="utf-8")
        memoire = json.loads(texte)
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    return memoire if isinstance(memoire, dict) else {}


def save_memory(racine, memory):
    """Écrit `memory` dans `private/mobile/adb.json`, en 0600, le dossier
    remis en 0700 par private_dir. Un fichier temporaire du même dossier,
    créé en 0600 puis renommé, remplace l'ancien : une écriture coupée
    laisse l'ancien souvenir entier. Lève OSError."""
    chemin = private_dir(racine) / "adb.json"
    temporaire = chemin.with_name(f".adb.json.{os.getpid()}")
    fd = os.open(temporaire, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(memory, f, indent=2, sort_keys=True)
            f.write("\n")
        os.chmod(temporaire, 0o600)
        os.replace(temporaire, chemin)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporaire)
        raise


def log_path(racine, maintenant):
    """`<racine>/private/mobile/logcat_<AAAAMMJJ-HHMMSS>.log`, le dossier
    créé par private_dir."""
    return private_dir(racine) / f"logcat_{maintenant:%Y%m%d-%H%M%S}.log"


def open_log(chemin):
    """Ouvre `chemin` en écriture, créé en 0600 ; lève s'il existe."""
    fd = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    return os.fdopen(fd, "w", encoding="utf-8")


def stream(argv, ecrire, popen=None):
    """Lance `argv` et passe chaque ligne de sa sortie à `ecrire`, au fil
    de l'eau. Rend (code de sortie, interrompu).

    Ctrl+C arrête le flux sans lever : le processus est terminé, puis tué
    s'il ne s'arrête pas dans les deux secondes, et `interrompu` vaut vrai.
    """
    popen = popen or subprocess.Popen
    proc = popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        bufsize=1,
    )
    interrompu = False
    try:
        for ligne in proc.stdout:
            ecrire(ligne)
    except KeyboardInterrupt:
        interrompu = True
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        proc.stdout.close()
    return proc.returncode, interrompu


#: Les paquets de WebView interrogés quand le service de mise à jour ne
#: nomme pas le fournisseur : celui de Google, puis celui d'AOSP.
WEBVIEW_PACKAGES = ("com.google.android.webview", "com.android.webview")

# `versionName=74.0.3729.185` de `dumpsys package`.
_RE_VERSION_NAME = re.compile(r"^\s*versionName=(\S+)", re.M)
# `Current WebView package (name, version): (paquet, 120.0.6099.230)` de
# `dumpsys webviewupdate`.
_RE_WEBVIEW_COURANT = re.compile(
    r"Current WebView package \(name, version\):\s*\(\s*[^,\s]+\s*,\s*([^)\s]+)\s*\)"
)


def parse_webview_version(dumpsys):
    """La version de WebView lue dans la sortie de `dumpsys webviewupdate`
    (le fournisseur courant) ou de `dumpsys package` (la première
    `versionName`, celle du paquet actif) ; None si elle n'y est pas."""
    texte = dumpsys or ""
    trouve = _RE_WEBVIEW_COURANT.search(texte)
    if trouve:
        return trouve.group(1)
    trouve = _RE_VERSION_NAME.search(texte)
    return trouve.group(1) if trouve else None


def webview_version(serial, adb="adb", run=None):
    """La version de la WebView que l'appareil sert, ou None.

    `dumpsys webviewupdate` d'abord : il nomme le fournisseur courant, qui
    peut être Chrome ; un paquet WebView resté à la version de l'image
    système le contredirait. Ensuite les paquets de WEBVIEW_PACKAGES,
    dans l'ordre."""
    requetes = [["shell", "dumpsys", "webviewupdate"]]
    requetes += [["shell", "dumpsys", "package", paquet] for paquet in WEBVIEW_PACKAGES]
    for args in requetes:
        code, sortie = lancer(adb, ["-s", serial] + args, run=run, erreurs=False)
        if code != 0:
            continue
        version = parse_webview_version(sortie)
        if version:
            return version
    return None
