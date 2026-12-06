#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les émulateurs Android du poste : SDK, AVD, émulateurs en marche.

Ce module porte ce que le banc d'essai (mobile_bench_phone, qui en
réexporte les noms) et le menu Mobile (mobile_menu) savent des
émulateurs : où sont le SDK et ses outils, les AVD décrits par les `.ini`
du dossier des AVD, les émulateurs que voit adb et leur processus, le
lancement et l'arrêt d'un émulateur, et l'environnement qu'il leur faut
(/dev/kvm, exécutables, espace disque).

Il ne contient aucune phrase affichée : ses messages (KVM_*, les
libellés et les conseils de CHECK_*) sont des clés de todo_i18n, que
l'interface traduit par todo_i18n.t. Chaque commande passe par un `run`
injecté à la signature de subprocess.run, et l'émulateur part par un
`popen` injecté : les tests remplacent les deux, et aucun ne lance adb,
ps ni émulateur.

Garde-fous :

- une commande adb d'ici ne vise qu'un numéro de série de la forme
  `emulator-<port>` : stop_emulator refuse les autres avant toute
  commande, et les lectures d'état les sautent. Un téléphone, en USB ou
  en Wi-Fi, ne reçoit rien ;
- start_emulator ne lance qu'un AVD du préfixe `ERPLibre_` ;
- les lectures (read_avds, statuses, environment) n'écrivent rien.
"""

import dataclasses
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from script.todo import mobile_adb

#: Le préfixe des AVD du banc : list_avds ne rend qu'eux, start_emulator
#: ne lance qu'eux.
AVD_PREFIX = "ERPLibre_"

#: Le périphérique de virtualisation matérielle ; sans lui, un émulateur
#: x86_64 ne démarre pas.
KVM = Path("/dev/kvm")

#: Le tag d'image système des AVD qui portent le Play Store.
TAG_PLAYSTORE = "google_apis_playstore"

#: L'espace libre, en octets, sous lequel la vérification du disque échoue :
#: une image système occupe un à deux Gio une fois décompressée, et la
#: partition de données d'un AVD grossit jusqu'à `disk.dataPartition.size`
#: de son config.ini.
DISK_MIN = 8 * 1024**3

#: Les états d'un AVD dans EmulatorStatus.state, dans l'ordre où le menu
#: les montre : ceux qui tournent d'abord.
STATES = ("ready", "booting", "no_adb", "stopped")

KVM_MISSING = (
    "No /dev/kvm: hardware virtualisation is off or this computer is itself"
    " a VM; the emulators cannot start."
)
KVM_DENIED = (
    "No access to /dev/kvm: add your user to the kvm group, then open a new"
    " session; the emulators cannot start until then."
)

CHECK_KVM = "Hardware virtualisation (/dev/kvm)"
CHECK_SDK = "Android SDK"
CHECK_EMULATOR = "Android emulator"
CHECK_DISK = "Free disk space under the SDK"

SDK_MISSING = (
    "No Android SDK under $ANDROID_SDK_ROOT, $ANDROID_HOME or ~/Android/Sdk:"
    " install it with Android Studio, or set ANDROID_SDK_ROOT to the SDK"
    " directory."
)
EMULATOR_MISSING = (
    'The emulator is not installed: run sdkmanager "emulator", or tick'
    " Android Emulator in Android Studio › SDK Manager › SDK Tools."
)
CMDLINE_TOOLS_MISSING = (
    "The Android SDK Command-line Tools are missing: tick them in Android"
    " Studio › SDK Manager › SDK Tools, or unpack them under"
    " <SDK>/cmdline-tools/latest."
)
ADB_MISSING = (
    "adb is not installed: install the adb package of the distribution"
    " (adb or android-tools-adb), or the platform-tools of the Android SDK."
)
DISK_LOW = (
    "Little free space under the SDK: a system image and the data of an AVD"
    " take several GiB; free some before creating or starting an emulator."
)

# Le numéro de série d'un émulateur local : `emulator-` et le port de sa
# console. Lu par fullmatch : un saut de ligne final ne passe pas.
_RE_SERIE_EMULATEUR = re.compile(r"emulator-\d+")
# Un AVD du banc : le préfixe, puis au moins un caractère d'un nom d'AVD.
# Un nom qui commencerait par « - » serait lu comme une option.
_RE_AVD_BANC = re.compile(re.escape(AVD_PREFIX) + r"[A-Za-z0-9._-]+")
# Un nom d'AVD, tel qu'avdmanager l'accepte.
_RE_AVD = re.compile(r"[A-Za-z0-9._-]+")
# L'API dans `image.sysdir.1` (`system-images/android-36.1/…`) ou dans
# `target` (`android-29`).
_RE_API_ANDROID = re.compile(r"android-(\d+(?:\.\d+)?)")
# L'API à la fin d'un `target` d'éditeur : `Google Inc.:Google APIs:24`.
_RE_API_EDITEUR = re.compile(r":(\d+)$")
# `Physical size: 1080x1920` et `Override size: 720x1280` de `wm size`.
_RE_TAILLE_ECRAN = re.compile(r"^\s*(Physical|Override) size:\s*(\d+x\d+)", re.M)
# adb n'a pas joint l'appareil : la commande n'a pas tourné.
_RE_ADB_ERREUR = re.compile(r"^(?:adb: )?error:", re.M)


def is_emulator_serial(serial):
    """Vrai pour un numéro de série `emulator-<port>`, et pour lui seul."""
    return isinstance(serial, str) and bool(_RE_SERIE_EMULATEUR.fullmatch(serial))


def sdk_roots(environ=None, home=None):
    """Les racines possibles du SDK Android, dans l'ordre où elles se
    cherchent : $ANDROID_SDK_ROOT, $ANDROID_HOME, puis ~/Android/Sdk,
    l'emplacement par défaut d'Android Studio. Une variable vide ne
    compte pas ; rien n'est vérifié sur le disque."""
    environ = os.environ if environ is None else environ
    home = Path.home() if home is None else Path(home)
    racines = [environ.get("ANDROID_SDK_ROOT"), environ.get("ANDROID_HOME")]
    racines.append(str(home / "Android" / "Sdk"))
    return [Path(r) for r in racines if r]


def sdk_root(environ=None, home=None):
    """La première racine de sdk_roots qui est un dossier, ou None."""
    for racine in sdk_roots(environ, home):
        if racine.is_dir():
            return racine
    return None


def _executable(chemin):
    return chemin.is_file() and os.access(chemin, os.X_OK)


def emulator_path(environ=None, home=None):
    """Le chemin de l'exécutable `emulator` du SDK Android, ou None.

    `emulator/emulator` sous chaque racine de sdk_roots ; la première qui
    porte un exécutable l'emporte. Le PATH n'est pas lu : il mène souvent
    à l'ancien `tools/emulator`, qui ne lance pas les images récentes."""
    for racine in sdk_roots(environ, home):
        candidat = racine / "emulator" / "emulator"
        if _executable(candidat):
            return candidat
    return None


def sdk_tool(name, environ=None, home=None):
    """Le chemin d'un outil des Command-line Tools (`sdkmanager`,
    `avdmanager`), ou None : `cmdline-tools/latest/bin/<name>` sous
    chaque racine de sdk_roots, puis les autres versions installées côte
    à côte sous `cmdline-tools/`, par ordre de nom."""
    for racine in sdk_roots(environ, home):
        outils = racine / "cmdline-tools"
        candidat = outils / "latest" / "bin" / name
        if _executable(candidat):
            return candidat
        try:
            versions = sorted(p for p in outils.iterdir() if p.name != "latest")
        except OSError:
            continue
        for version in versions:
            candidat = version / "bin" / name
            if _executable(candidat):
                return candidat
    return None


def avd_home(environ=None, home=None):
    """Le dossier des AVD, dans l'ordre que suit l'émulateur :
    $ANDROID_AVD_HOME, puis `avd/` sous $ANDROID_USER_HOME, sous
    $ANDROID_EMULATOR_HOME (son ancien nom), enfin ~/.android/avd. Une
    variable vide ne compte pas ; rien n'est vérifié sur le disque."""
    environ = os.environ if environ is None else environ
    home = Path.home() if home is None else Path(home)
    if environ.get("ANDROID_AVD_HOME"):
        return Path(environ["ANDROID_AVD_HOME"])
    for cle in ("ANDROID_USER_HOME", "ANDROID_EMULATOR_HOME"):
        if environ.get(cle):
            return Path(environ[cle]) / "avd"
    return home / ".android" / "avd"


def list_avds(emulator, run=None):
    """Les AVD du banc (préfixe AVD_PREFIX) que connaît `emulator
    -list-avds`, dans son ordre ; liste vide quand l'exécutable manque,
    bloque ou sort en erreur. Les lignes d'avis de l'émulateur (`INFO |
    …`) et les autres AVD ne passent pas le filtre."""
    run = run or subprocess.run
    try:
        res = run(
            [str(emulator), "-list-avds"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (subprocess.TimeoutExpired, OSError):
        return []
    if res.returncode != 0:
        return []
    return [
        ligne.strip()
        for ligne in (res.stdout or "").splitlines()
        if _RE_AVD_BANC.fullmatch(ligne.strip())
    ]


def kvm_problem(path=KVM, access=os.access):
    """None quand `path` existe et s'ouvre en lecture et en écriture ;
    sinon la clé qui dit pourquoi aucun émulateur ne démarre : KVM_MISSING
    ou KVM_DENIED. Rien n'est ouvert : `access` répond pour l'utilisateur
    courant."""
    path = Path(path)
    if not path.exists():
        return KVM_MISSING
    if not access(path, os.R_OK | os.W_OK):
        return KVM_DENIED
    return None


def start_emulator(emulator, avd, popen=None, log=None):
    """Lance l'AVD `avd` sans animation de démarrage ; rend le Popen sans
    l'attendre.

    Sa propre session le tient à l'écart des signaux du terminal de
    l'appelant : il survit à l'interface qui l'a lancé, et stop_emulator
    l'arrête par sa console. Sa sortie et ses erreurs s'ajoutent à `log`
    quand il est donné, vont à /dev/null sinon. ValueError, avant tout
    lancement, pour un AVD hors du préfixe AVD_PREFIX."""
    if not isinstance(avd, str) or not _RE_AVD_BANC.fullmatch(avd):
        raise ValueError(f"not a bench AVD: {avd!r}")
    popen = popen or subprocess.Popen
    argv = [str(emulator), "-avd", avd, "-no-boot-anim"]
    options = {"stdin": subprocess.DEVNULL, "start_new_session": True}
    if log is None:
        return popen(
            argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options
        )
    log = Path(log)
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as sortie:
        return popen(argv, stdout=sortie, stderr=subprocess.STDOUT, **options)


def avd_of(serial, adb="adb", run=None):
    """Le nom de l'AVD qui tourne sous `serial` (`adb emu avd name`,
    première ligne), ou None. Un numéro de série qui n'est pas celui d'un
    émulateur rend None sans commande ; la ligne « OK » de la console
    n'est pas un nom."""
    if not is_emulator_serial(serial):
        return None
    code, sortie = mobile_adb.lancer(
        adb, ["-s", serial, "emu", "avd", "name"], run=run, erreurs=False
    )
    if code != 0:
        return None
    lignes = sortie.strip().splitlines()
    premiere = lignes[0].strip() if lignes else ""
    if not premiere or premiere == "OK":
        return None
    return premiere


def boot_completed(serial, adb="adb", run=None):
    """Vrai quand Android a fini de démarrer sur `serial`
    (`sys.boot_completed` vaut « 1 ») ; faux tant qu'il démarre ou
    qu'adb ne le joint pas."""
    code, sortie = mobile_adb.lancer(
        adb,
        ["-s", serial, "shell", "getprop", "sys.boot_completed"],
        run=run,
        erreurs=False,
    )
    return code == 0 and sortie.strip() == "1"


def wait_boot(
    serial,
    timeout=300,
    adb="adb",
    run=None,
    clock=time.monotonic,
    sleep=time.sleep,
    interval=2,
):
    """Interroge boot_completed toutes les `interval` secondes jusqu'à ce
    qu'il réponde vrai (rend True) ou que `timeout` secondes passent
    (rend False). Une dernière question part à l'échéance ; aucune attente
    ne la dépasse. `clock` et `sleep` se remplacent dans les tests."""
    fin = clock() + timeout
    while True:
        if boot_completed(serial, adb=adb, run=run):
            return True
        reste = fin - clock()
        if reste <= 0:
            return False
        sleep(min(interval, reste))


def stop_emulator(serial, adb="adb", run=None):
    """Arrête l'émulateur `serial` par sa console (`adb emu kill`) ; rend
    (succès, message). ValueError, avant toute commande, pour un numéro de
    série qui n'est pas `emulator-<port>` : un téléphone, en USB ou en
    Wi-Fi, n'est jamais visé."""
    if not is_emulator_serial(serial):
        raise ValueError(f"not an emulator serial: {serial!r}")
    code, sortie = mobile_adb.lancer(adb, ["-s", serial, "emu", "kill"], run=run)
    message = sortie.strip()
    return code == 0 and not _RE_ADB_ERREUR.search(message), message


def running_avds(adb="adb", run=None):
    """Un dict avd → serial des émulateurs que voit adb.

    Les appareils viennent de mobile_adb.devices, état `offline` compris :
    un émulateur qui démarre s'y montre ainsi avant de passer à `device`.
    Seuls les numéros de série d'émulateur reçoivent `adb emu avd name` ;
    les autres appareils ne reçoivent aucune commande."""
    en_marche = {}
    for appareil in mobile_adb.devices(adb, run=run):
        if not is_emulator_serial(appareil.serial):
            continue
        nom = avd_of(appareil.serial, adb=adb, run=run)
        if nom:
            en_marche[nom] = appareil.serial
    return en_marche


def emulator_states(avds, adb="adb", run=None):
    """L'état de chaque AVD de `avds` : un dict avd → (état, serial).

    « stopped » (serial None) quand aucun émulateur ne le fait tourner
    (voir running_avds), « booting » tant qu'Android démarre, « ready »
    ensuite."""
    en_marche = running_avds(adb=adb, run=run)
    etats = {}
    for avd in avds:
        serial = en_marche.get(avd)
        if serial is None:
            etats[avd] = ("stopped", None)
        elif boot_completed(serial, adb=adb, run=run):
            etats[avd] = ("ready", serial)
        else:
            etats[avd] = ("booting", serial)
    return etats


@dataclasses.dataclass
class AvdInfo:
    """Un AVD tel que le décrivent son `<nom>.ini` et son `config.ini`.

    `api` garde la forme du SDK (« 29 », « 36.1 ») ; `size` est l'espace
    que son dossier occupe sur le disque, en octets. Une valeur absente
    des fichiers vaut None (False pour `playstore`)."""

    name: str
    path: Path | None = None
    api: str | None = None
    abi: str | None = None
    playstore: bool = False
    device: str | None = None
    size: int | None = None


def parse_ini(texte):
    """Les paires `clé=valeur` d'un `.ini` d'AVD, en dict ; les lignes
    vides, les commentaires et les lignes sans « = » sont sautés, et
    chaque clé et valeur perd ses espaces de bord."""
    paires = {}
    for ligne in (texte or "").splitlines():
        ligne = ligne.strip()
        if not ligne or ligne.startswith(("#", ";")) or "=" not in ligne:
            continue
        cle, valeur = ligne.split("=", 1)
        paires[cle.strip()] = valeur.strip()
    return paires


def _lire_ini(chemin):
    """parse_ini du fichier `chemin`, ou {} quand il ne se lit pas."""
    try:
        return parse_ini(Path(chemin).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return {}


def disk_usage(path):
    """L'espace qu'occupent les fichiers sous `path`, en octets (blocs
    alloués : une image creuse ne compte que ce qu'elle a écrit) ; None
    quand `path` n'est pas un dossier. Les liens ne sont pas suivis, et un
    fichier qui disparaît pendant le parcours est sauté."""
    path = Path(path)
    if not path.is_dir():
        return None
    total = 0
    for dossier, _sous, fichiers in os.walk(path):
        for nom in fichiers:
            try:
                total += os.lstat(os.path.join(dossier, nom)).st_blocks * 512
            except OSError:
                continue
    return total


def _api(config, ini):
    """L'API de l'AVD : celle de l'image système, sinon celle du
    `target` de config.ini ou du `.ini`."""
    for valeur in (
        config.get("image.sysdir.1"),
        config.get("target"),
        ini.get("target"),
    ):
        if not valeur:
            continue
        trouve = _RE_API_ANDROID.search(valeur) or _RE_API_EDITEUR.search(valeur)
        if trouve:
            return trouve.group(1)
    return None


def _abi(config):
    """`abi.type`, sinon le dernier élément de `image.sysdir.1`."""
    if config.get("abi.type"):
        return config["abi.type"]
    parties = [p for p in config.get("image.sysdir.1", "").split("/") if p]
    return parties[-1] if len(parties) >= 4 else None


def _playstore(config):
    """Vrai quand l'image porte le tag TAG_PLAYSTORE ou que config.ini
    active le Play Store."""
    tags = {config.get("tag.id", "")}
    tags.update(tag.strip() for tag in config.get("tag.ids", "").split(","))
    if TAG_PLAYSTORE in tags:
        return True
    return config.get("PlayStore.enabled", "").lower() in ("yes", "true")


def _dossier_avd(avd_dir, nom, ini):
    """Le dossier de l'AVD `nom` : `path` du `.ini`, sinon `path.rel`,
    relatif au parent du dossier des AVD, sinon `<nom>.avd` à côté du
    `.ini` ; None quand aucun n'existe."""
    candidats = []
    if ini.get("path"):
        candidats.append(Path(ini["path"]))
    if ini.get("path.rel"):
        candidats.append(avd_dir.parent / ini["path.rel"])
    candidats.append(avd_dir / f"{nom}.avd")
    for candidat in candidats:
        if candidat.is_dir():
            return candidat
    return None


def read_avds(avd_dir, du=disk_usage):
    """Les AVD décrits par les `<nom>.ini` de `avd_dir`, en AvdInfo, par
    ordre de nom sans casse ; [] quand le dossier ne se lit pas.

    Chaque `.ini` donne le nom et le dossier de l'AVD ; le `config.ini`
    de ce dossier donne l'API, l'ABI, le Play Store et le profil
    d'appareil. Un AVD dont le dossier manque reste listé, ses champs à
    None. `du` mesure le dossier (disk_usage par défaut)."""
    avd_dir = Path(avd_dir)
    try:
        inis = sorted(avd_dir.glob("*.ini"), key=lambda p: p.stem.casefold())
    except OSError:
        return []
    avds = []
    for chemin in inis:
        nom = chemin.stem
        if not _RE_AVD.fullmatch(nom):
            continue
        ini = _lire_ini(chemin)
        dossier = _dossier_avd(avd_dir, nom, ini)
        config = _lire_ini(dossier / "config.ini") if dossier else {}
        avds.append(
            AvdInfo(
                name=nom,
                path=dossier,
                api=_api(config, ini),
                abi=_abi(config),
                playstore=_playstore(config),
                device=config.get("hw.device.name") or None,
                size=du(dossier) if dossier else None,
            )
        )
    return avds


@dataclasses.dataclass
class ProcInfo:
    """Le processus d'un émulateur : pid, secondes depuis son lancement,
    mémoire résidente en Kio."""

    pid: int
    uptime: int
    rss_kb: int


def _nom_avd_argv(mots):
    """Le nom d'AVD d'une ligne de commande d'émulateur : l'argument de
    `-avd`, ou `@<nom>` ; None sans l'un ni l'autre."""
    for i, mot in enumerate(mots[1:], 1):
        if mot == "-avd" and i + 1 < len(mots):
            return mots[i + 1]
        if mot.startswith("@") and len(mot) > 1:
            return mot[1:]
    return None


def parse_ps(texte):
    """Un dict avd → ProcInfo, lu dans la sortie de `ps -ww -eo
    pid=,etimes=,rss=,args=`.

    Seuls comptent les programmes de l'émulateur : `qemu-system-*`, qui
    porte la machine, et le lanceur `emulator*`. Quand plusieurs
    processus portent le même AVD, celui qui occupe le plus de mémoire
    l'emporte : c'est qemu, le lanceur ne faisant qu'attendre."""
    trouves = {}
    for ligne in (texte or "").splitlines():
        champs = ligne.split(None, 3)
        if len(champs) < 4 or not all(c.isdigit() for c in champs[:3]):
            continue
        mots = champs[3].split()
        programme = os.path.basename(mots[0])
        if not programme.startswith(("qemu-system", "emulator")):
            continue
        nom = _nom_avd_argv(mots)
        if not nom or not _RE_AVD.fullmatch(nom):
            continue
        info = ProcInfo(int(champs[0]), int(champs[1]), int(champs[2]))
        if nom not in trouves or info.rss_kb > trouves[nom].rss_kb:
            trouves[nom] = info
    return trouves


def emulator_processes(run=None):
    """parse_ps de `ps` ; {} quand ps manque, bloque ou sort en erreur."""
    run = run or subprocess.run
    try:
        res = run(
            ["ps", "-ww", "-eo", "pid=,etimes=,rss=,args="],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (subprocess.TimeoutExpired, OSError):
        return {}
    if res.returncode != 0:
        return {}
    return parse_ps(res.stdout)


def parse_screen_size(texte):
    """La taille d'écran que sert `wm size` (« 1080x1920 »), ou None : la
    taille forcée (`Override size`) quand elle existe, sinon la taille
    physique."""
    tailles = dict(_RE_TAILLE_ECRAN.findall(texte or ""))
    return tailles.get("Override") or tailles.get("Physical")


def screen_size(serial, adb="adb", run=None):
    """parse_screen_size de `adb -s serial shell wm size` ; None pour un
    numéro de série qui n'est pas celui d'un émulateur, sans commande."""
    if not is_emulator_serial(serial):
        return None
    code, sortie = mobile_adb.lancer(
        adb, ["-s", serial, "shell", "wm", "size"], run=run, erreurs=False
    )
    return parse_screen_size(sortie) if code == 0 else None


@dataclasses.dataclass
class EmulatorStatus:
    """Un AVD et ce qu'on sait de son émulateur.

    `state` est l'un de STATES : « ready » et « booting » d'après
    `sys.boot_completed` quand adb le voit, « no_adb » quand un processus
    le porte sans qu'adb le voie, « stopped » sinon. `avd` vaut None pour
    un émulateur dont l'AVD n'est pas dans le dossier lu. La WebView et
    l'écran ne se lisent que sur un émulateur prêt."""

    name: str
    avd: AvdInfo | None = None
    state: str = "stopped"
    serial: str | None = None
    pid: int | None = None
    uptime: int | None = None
    rss_kb: int | None = None
    webview: str | None = None
    screen: str | None = None


def statuses(avds, adb="adb", run=None):
    """Un EmulatorStatus par AVD de `avds` (des AvdInfo), plus un par
    émulateur en marche dont l'AVD n'y est pas ; ceux qui tournent
    d'abord, dans l'ordre de STATES, puis par nom sans casse.

    Sans `adb` (None), aucune commande adb ne part : un AVD porté par un
    processus vaut « no_adb »."""
    par_nom = {a.name: a for a in avds}
    en_marche = running_avds(adb=adb, run=run) if adb else {}
    processus = emulator_processes(run=run)
    noms = list(par_nom)
    noms += [n for n in list(en_marche) + list(processus) if n not in noms]
    resultats = []
    for nom in dict.fromkeys(noms):
        statut = EmulatorStatus(name=nom, avd=par_nom.get(nom))
        proc = processus.get(nom)
        if proc:
            statut.pid, statut.uptime, statut.rss_kb = (
                proc.pid,
                proc.uptime,
                proc.rss_kb,
            )
        serial = en_marche.get(nom)
        if serial:
            statut.serial = serial
            if boot_completed(serial, adb=adb, run=run):
                statut.state = "ready"
                statut.webview = mobile_adb.webview_version(serial, adb=adb, run=run)
                statut.screen = screen_size(serial, adb=adb, run=run)
            else:
                statut.state = "booting"
        elif proc:
            statut.state = "no_adb"
        resultats.append(statut)
    resultats.sort(key=lambda s: (STATES.index(s.state), s.name.casefold()))
    return resultats


@dataclasses.dataclass
class Check:
    """Une vérification de l'environnement : son libellé (clé de
    todo_i18n, ou nom d'outil qui ne se traduit pas), son verdict, le
    détail (un chemin, une taille) et le conseil quand elle échoue (clé
    de todo_i18n)."""

    label: str
    ok: bool
    detail: str = ""
    advice: str | None = None


def environment(
    environ=None,
    home=None,
    kvm=KVM,
    access=os.access,
    free=None,
    adb_path=None,
):
    """Les vérifications de l'environnement des émulateurs, dans l'ordre :
    /dev/kvm, la racine du SDK, `emulator`, `sdkmanager`, `avdmanager`,
    adb, puis l'espace libre sous le SDK (DISK_MIN), qui ne se mesure
    qu'avec un SDK trouvé. `free` rend l'espace libre d'un chemin en
    octets (shutil.disk_usage par défaut), `adb_path` le chemin d'adb
    (mobile_adb.adb_path par défaut)."""
    if free is None:

        def free(chemin):
            return shutil.disk_usage(chemin).free

    adb_path = adb_path or mobile_adb.adb_path
    probleme = kvm_problem(kvm, access)
    racine = sdk_root(environ, home)
    emulateur = emulator_path(environ, home)
    verifs = [
        Check(CHECK_KVM, probleme is None, str(kvm), probleme),
        Check(CHECK_SDK, racine is not None, str(racine or ""), SDK_MISSING),
        Check(
            CHECK_EMULATOR,
            emulateur is not None,
            str(emulateur or ""),
            EMULATOR_MISSING,
        ),
    ]
    for outil in ("sdkmanager", "avdmanager"):
        chemin = sdk_tool(outil, environ, home)
        verifs.append(
            Check(outil, chemin is not None, str(chemin or ""), CMDLINE_TOOLS_MISSING)
        )
    adb = adb_path(environ, home)
    verifs.append(Check("adb", adb is not None, str(adb or ""), ADB_MISSING))
    if racine is not None:
        try:
            libre = free(racine)
        except OSError:
            libre = None
        verifs.append(
            Check(
                CHECK_DISK,
                libre is not None and libre >= DISK_MIN,
                format_size(libre),
                DISK_LOW,
            )
        )
    return verifs


@dataclasses.dataclass
class Snapshot:
    """Ce que montre l'état des émulateurs : les EmulatorStatus, les
    vérifications de l'environnement et le dossier des AVD lu."""

    statuses: list
    checks: list
    avd_dir: Path


def snapshot(environ=None, home=None, run=None):
    """Le Snapshot du poste : les AVD de avd_home, leur état (statuses,
    par l'adb que trouve mobile_adb.adb_path) et environment."""
    dossier = avd_home(environ, home)
    adb = mobile_adb.adb_path(environ, home)
    return Snapshot(
        statuses=statuses(read_avds(dossier), adb=adb, run=run),
        checks=environment(environ, home),
        avd_dir=dossier,
    )


def format_size(octets):
    """Une taille en octets, courte et sans langue : « 512 », « 3.4K »,
    « 5.1G » (puissances de 1024) ; « ? » pour None."""
    if octets is None:
        return "?"
    taille = float(octets)
    for unite in ("", "K", "M", "G"):
        if taille < 1024:
            return f"{taille:.0f}" if not unite else f"{taille:.1f}{unite}"
        taille /= 1024
    return f"{taille:.1f}T"


def format_uptime(secondes):
    """Une durée en secondes, courte : « 45s », « 12m », « 4h07m » ;
    « ? » pour None."""
    if secondes is None:
        return "?"
    secondes = int(secondes)
    if secondes < 60:
        return f"{secondes}s"
    minutes = secondes // 60
    if minutes < 60:
        return f"{minutes}m"
    return f"{minutes // 60}h{minutes % 60:02d}m"
