#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les émulateurs Android du poste : SDK, AVD, émulateurs en marche.

Ce module porte ce que le banc d'essai (mobile_bench_phone, qui en
réexporte les noms) et le menu Mobile (mobile_menu) savent des
émulateurs : où sont le SDK et ses outils, les AVD décrits par les `.ini`
du dossier des AVD, les émulateurs que voit adb et leur processus, le
lancement et l'arrêt d'un émulateur, son mode de rendu graphique (celui
de sa ligne de commande quand il tourne) et le moteur de rendu qu'il
emploie réellement, et l'environnement qu'il leur faut (/dev/kvm,
exécutables, espace disque, nœud de rendu du GPU) ; puis la gestion des
AVD : les images système installées et la taille de celles à
télécharger, la création d'un AVD par avdmanager, copié du téléphone de
référence que joint adb (son modèle, son écran, son API), et ses
réglages dans son config.ini, sa suppression, l'effacement de ses
données et son mode de navigation ; enfin l'application sur un
émulateur prêt : les ABI que porte l'APK de débogage, son lancement, la
capture d'écran et la page WebView du Play Store ; enfin les instantanés
d'un émulateur en marche et ce qu'il simule : réseau, mode avion,
débit et latence, chargeur et batterie.

Il ne contient aucune phrase affichée : ses messages (KVM_*, les
libellés et les conseils de CHECK_*) sont des clés de todo_i18n, que
l'interface traduit par todo_i18n.t. Chaque commande passe par un `run`
injecté à la signature de subprocess.run, et l'émulateur part par un
`popen` injecté : les tests remplacent les deux, et aucun ne lance adb,
ps ni émulateur.

Garde-fous :

- une commande adb d'ici ne vise qu'un numéro de série de la forme
  `emulator-<port>`, hors les lectures de phone_profile : stop_emulator
  refuse les autres avant toute commande, et les lectures d'état
  (boot_completed, wait_boot compris) les sautent ;
- start_emulator ne lance, par défaut, qu'un AVD du préfixe
  `ERPLibre_` : le banc s'en tient là, le menu lève le préfixe ;
- un signal ne part que vers le PID d'un processus d'émulateur dont la
  ligne de commande, relue juste avant, porte l'AVD visé
  (stop_and_wait) ;
- create_avd et delete_avd refusent, avant toute commande, un nom d'AVD
  qu'avdmanager n'accepterait pas ou qui serait lu comme une option ;
- set_navigation, comme stop_emulator, ne vise qu'un `emulator-<port>` ;
- phone_profile est la seule fonction qui interroge un téléphone : elle
  refuse un `emulator-<port>` avant toute commande, et n'envoie que des
  lectures (`getprop` d'une propriété, `wm size` et `wm density` sans
  argument, qui affichent sans rien changer) ;
- launch_app, screenshot et open_webview_store refusent, avant toute
  commande, un numéro de série hors `emulator-<port>`, et launch_app un
  nom de paquet hors _RE_PAQUET_APP : adb shell passe ses arguments au
  shell de l'appareil, qui interpréterait le reste ;
- console, device_shell et chaque instantané ou simulation qui s'en
  sert refusent, avant toute commande, un numéro de série hors
  `emulator-<port>`, et les instantanés un nom hors is_snapshot_name ;
- renderer, comme les autres lectures d'état, ne vise qu'un
  `emulator-<port>` ; process_gpu_mode ne fait que lire
  /proc/<pid>/cmdline, et ne rend un mode que pour une ligne de commande
  qui porte l'AVD visé ;
- les lectures (read_avds, statuses, environment, installed_images,
  package_size, snapshot_list, simulation_state) n'écrivent rien, et
  rien ici ne télécharge : le menu lance sdkmanager au terminal, qui
  demande lui-même l'acceptation des licences.
"""

import dataclasses
import glob
import os
import platform
import re
import shlex
import shutil
import signal
import stat
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from script.todo import mobile_adb, mobile_uia

#: Le préfixe des AVD du banc : list_avds ne rend qu'eux, start_emulator
#: ne lance qu'eux.
AVD_PREFIX = "ERPLibre_"

#: Le périphérique de virtualisation matérielle ; sans lui, un émulateur
#: x86_64 ne démarre pas.
KVM = Path("/dev/kvm")

#: Le tag d'image système des AVD qui portent le Play Store.
TAG_PLAYSTORE = "google_apis_playstore"

#: Le tag d'image système sans Play Store, avec les services Google.
TAG_GOOGLE_APIS = "google_apis"

#: Les niveaux d'API que le menu propose au téléchargement d'une image
#: système, bornes comprises.
API_MIN = 24
API_MAX = 36

#: Les profils génériques de téléphone d'avdmanager et leur écran
#: (largeur, hauteur en pixels), par ordre de préférence : l'AVD copié d'un
#: téléphone qu'avdmanager ne connaît pas par son modèle part du plus
#: proche de ceux qu'il liste (choose_device), et son config.ini reçoit
#: ensuite l'écran du téléphone (screen_settings).
GENERIC_PHONES = {
    "medium_phone": (1080, 2400),
    "small_phone": (720, 1280),
}

#: La mémoire vive (Mio) et la partition de données (Gio) d'un AVD créé par
#: le menu.
DEFAULT_RAM_MB = 2048
DEFAULT_DATA_GB = 6

#: Les modes de navigation et la superposition (overlay) du framework qui
#: porte chacun ; trois boutons est le mode par défaut du menu.
NAVIGATION_OVERLAYS = {
    "threebutton": "com.android.internal.systemui.navbar.threebutton",
    "gestural": "com.android.internal.systemui.navbar.gestural",
}

#: La première API qui porte ces superpositions (Android 10) ; avant elle,
#: seule la barre à trois boutons existe.
NAVIGATION_API_MIN = 29

#: L'APK de débogage que produit mobile/compile_and_run.sh, relatif à la
#: racine du dépôt.
DEBUG_APK = mobile_uia.APP_MOBILE.joinpath(
    "android", "app", "build", "outputs", "apk", "debug", "app-debug.apk"
)

#: L'activité que lance l'icône de l'application, relative à son paquet.
MAIN_ACTIVITY = ".MainActivity"

#: Le paquet du Play Store, et celui de la WebView qu'il met à jour.
PLAY_STORE_PACKAGE = "com.android.vending"
WEBVIEW_STORE_PACKAGE = "com.google.android.webview"

#: Le dossier du vérificateur de licences qu'une image google_apis installe
#: sous PLAY_STORE_PACKAGE, sans le Play Store.
PLAY_STORE_STUB = "LicenseChecker"
WEBVIEW_STORE_URL = f"market://details?id={WEBVIEW_STORE_PACKAGE}"

#: Les huit premiers octets de tout fichier PNG.
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

#: L'espace libre, en octets, sous lequel la vérification du disque échoue :
#: une image système occupe un à deux Gio une fois décompressée, et la
#: partition de données d'un AVD grossit jusqu'à `disk.dataPartition.size`
#: de son config.ini.
DISK_MIN = 8 * 1024**3

#: Les modes de rendu graphique que propose le démarrage, et l'option
#: `-gpu` que chacun passe : « auto » n'en passe aucune, l'émulateur suit
#: alors le `hw.gpu.mode` du config.ini de l'AVD ; « hardware » rend par
#: le GPU du poste à travers son pilote OpenGL et exige une fenêtre ;
#: « software » rend sur le processeur par SwiftShader.
GPU_MODES = {"auto": None, "hardware": "host", "software": "swiftshader_indirect"}
GPU_DEFAULT = "auto"

#: Les nœuds de rendu du noyau : un par GPU qu'expose un pilote DRM.
RENDER_NODES = "/dev/dri/renderD*"

#: Le délai, en secondes, de la lecture du moteur de rendu : dumpsys
#: SurfaceFlinger répond en moins d'une seconde sur un émulateur prêt.
RENDERER_TIMEOUT = 10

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
CHECK_GPU = "Host GPU (/dev/dri/renderD*)"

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
GPU_MISSING = (
    "No render node under /dev/dri: the hardware rendering mode has no GPU"
    " to use; the software mode (SwiftShader) still works."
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
# `Physical density: 420` et `Override density: 480` de `wm density`.
_RE_DENSITE = re.compile(r"^\s*(Physical|Override) density:\s*(\d+)", re.M)
# adb n'a pas joint l'appareil : la commande n'a pas tourné.
_RE_ADB_ERREUR = re.compile(r"^(?:adb: )?error:", re.M)
# Une erreur d'adb ou d'une commande `cmd` d'Android (« Error: … »).
_RE_ERREUR_CMD = re.compile(r"^(?:adb: )?error\b", re.M | re.I)
# L'identifiant sdkmanager d'une image système :
# `system-images;android-<api>;<tag>;<abi>`.
_RE_PAQUET_IMAGE = re.compile(
    r"system-images;android-\d+(?:\.\d+)?(?:-ext\d+)?;[A-Za-z0-9_-]+;[A-Za-z0-9_-]+"
)
# Un niveau d'API saisi : « 29 », « 36.1 ».
_RE_API_SAISIE = re.compile(r"(\d+)(?:\.\d+)?")
# Un nom de paquet Android : des segments séparés par « . », chacun ouvert
# par une lettre ; rien que le shell de l'appareil interpréterait.
_RE_PAQUET_APP = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")
# Un profil d'appareil d'avdmanager (`medium_phone`, `Nexus 5X`) ; une ligne
# d'avis (`Warning: …`) ne passe pas, ni un nom lu comme une option.
_RE_PROFIL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ ()-]*")

# La ligne `GLES:` de `dumpsys SurfaceFlinger` : fabricant, moteur de rendu
# et version d'OpenGL ES, séparés par des virgules. Les blancs se limitent à
# l'espace et à la tabulation : une ligne `GLES:` vide ne prend pas la
# suivante.
_RE_GLES = re.compile(r"^[ \t]*GLES:[ \t]*(.*?)[ \t]*$", re.M)

# Le moteur de rendu sous l'émulateur : son traducteur OpenGL ES nomme
# entre parenthèses le moteur qui rend réellement, celui du poste ou
# SwiftShader.
_RE_TRADUCTEUR = re.compile(r"Android Emulator OpenGL ES Translator \((.+)\)\s*$")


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


def sdk_of_tool(tool):
    """La racine du SDK qui porte l'outil `tool`, chemin rendu par
    sdk_tool (`<sdk>/cmdline-tools/<version>/bin/<name>`). Les images
    système et l'espace libre se lisent sous elle : c'est là que
    sdkmanager installe et qu'avdmanager cherche, quand bien même une
    racine sans Command-line Tools passe avant dans sdk_roots."""
    return Path(tool).parents[3]


def user_home(environ=None, home=None):
    """Le dossier des réglages Android de l'utilisateur, dans l'ordre que
    suivent les outils du SDK : $ANDROID_USER_HOME, $ANDROID_EMULATOR_HOME
    (son ancien nom), enfin ~/.android. Une variable vide ne compte pas ;
    rien n'est vérifié sur le disque."""
    environ = os.environ if environ is None else environ
    home = Path.home() if home is None else Path(home)
    for cle in ("ANDROID_USER_HOME", "ANDROID_EMULATOR_HOME"):
        if environ.get(cle):
            return Path(environ[cle])
    return home / ".android"


def avd_home(environ=None, home=None):
    """Le dossier des AVD, dans l'ordre que suit l'émulateur :
    $ANDROID_AVD_HOME, sinon `avd/` sous user_home. Une variable vide ne
    compte pas ; rien n'est vérifié sur le disque."""
    environ = os.environ if environ is None else environ
    if environ.get("ANDROID_AVD_HOME"):
        return Path(environ["ANDROID_AVD_HOME"])
    return user_home(environ, home) / "avd"


def sdk_cache(environ=None, home=None):
    """`cache/` sous user_home, où sdkmanager garde les manifestes du dépôt
    Google qu'il a lus (`sdkbin-*`)."""
    return user_home(environ, home) / "cache"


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


def _nom_avd_valide(avd, prefix):
    """Vrai pour un nom d'AVD qu'avdmanager accepte, qui ne commence pas
    par « - » (il serait lu comme une option) et qui porte `prefix` quand
    il est donné."""
    if not isinstance(avd, str) or not _RE_AVD.fullmatch(avd):
        return False
    if avd.startswith("-"):
        return False
    return prefix is None or bool(_RE_AVD_BANC.fullmatch(avd))


def is_avd_name(avd):
    """Vrai pour un nom d'AVD qu'avdmanager accepte et qui ne commence pas
    par « - », quel que soit son préfixe."""
    return _nom_avd_valide(avd, None)


def _ouvrir_prive(chemin, drapeaux):
    """L'opener d'open() qui crée le fichier en 0600."""
    return os.open(chemin, drapeaux, 0o600)


def start_argv(
    emulator, avd, window=True, cold_boot=False, wipe_data=False, gpu=GPU_DEFAULT
):
    """La ligne de commande qui lance l'AVD `avd`, sans animation de
    démarrage. `window` faux ajoute `-no-window` (sans fenêtre, l'écran
    ne se voit que par adb) ; `cold_boot` ajoute `-no-snapshot-load`,
    qui démarre à froid sans relire l'instantané de démarrage rapide,
    l'émulateur en écrivant toujours un nouveau en s'arrêtant ;
    `wipe_data` ajoute `-wipe-data`, qui remet la partition de données à
    l'état d'usine de l'image avant de démarrer ; `gpu`, une clé de
    GPU_MODES, ajoute son option `-gpu`. ValueError pour un mode inconnu,
    et pour « hardware » sans fenêtre."""
    if gpu not in GPU_MODES:
        raise ValueError(f"unknown GPU mode: {gpu!r}")
    if gpu == "hardware" and not window:
        raise ValueError("the hardware GPU mode needs a window")
    argv = [str(emulator), "-avd", avd, "-no-boot-anim"]
    if not window:
        argv.append("-no-window")
    if cold_boot:
        argv.append("-no-snapshot-load")
    if wipe_data:
        argv.append("-wipe-data")
    if GPU_MODES[gpu]:
        argv += ["-gpu", GPU_MODES[gpu]]
    return argv


def wayland_session(environ=None):
    """Vrai dans une session graphique Wayland (XDG_SESSION_TYPE)."""
    environ = os.environ if environ is None else environ
    return environ.get("XDG_SESSION_TYPE", "").casefold() == "wayland"


def xwayland_missing(environ=None):
    """Vrai dans une session Wayland sans DISPLAY : XWayland, par lequel
    passe la fenêtre du mode « hardware » (start_env), n'y est pas joint."""
    environ = os.environ if environ is None else environ
    return wayland_session(environ) and not environ.get("DISPLAY")


def start_env(gpu, environ=None):
    """L'environnement de l'émulateur lancé en mode `gpu`, ou None pour
    qu'il hérite tel quel de celui de l'appelant (`environ`, os.environ
    par défaut).

    En mode « hardware » dans une session Wayland, il reçoit
    QT_QPA_PLATFORM=xcb : sa fenêtre Qt passe par XWayland, la plateforme
    X11 pour laquelle son rendu OpenGL par le GPU du poste est construit,
    quel que soit le QT_QPA_PLATFORM qu'exporte la session."""
    environ = os.environ if environ is None else environ
    if gpu != "hardware" or not wayland_session(environ):
        return None
    return {**environ, "QT_QPA_PLATFORM": "xcb"}


def start_emulator(
    emulator,
    avd,
    popen=None,
    log=None,
    window=True,
    cold_boot=False,
    prefix=AVD_PREFIX,
    wipe_data=False,
    gpu=GPU_DEFAULT,
    environ=None,
):
    """Lance l'AVD `avd` (start_argv) ; rend le Popen sans l'attendre.

    Sa propre session le tient à l'écart des signaux du terminal de
    l'appelant : il survit à l'interface qui l'a lancé, et un Ctrl+C dans
    ce terminal ne l'atteint pas. Sa sortie et ses erreurs s'ajoutent à
    `log` quand il est donné, un fichier créé en 0600, et vont à /dev/null
    sinon. ValueError, avant tout lancement, pour un nom d'AVD invalide
    ou, quand `prefix` est donné (AVD_PREFIX par défaut, le banc), hors de
    ce préfixe ; le menu passe None pour lancer n'importe quel AVD.
    ValueError aussi pour un mode `gpu` que start_argv refuse, et pour
    « hardware » dans une session Wayland sans XWayland
    (xwayland_missing). Son environnement est celui de start_env, sur
    `environ`."""
    if not _nom_avd_valide(avd, prefix):
        raise ValueError(f"not a startable AVD: {avd!r}")
    if gpu == "hardware" and xwayland_missing(environ):
        raise ValueError("the hardware GPU mode needs XWayland (DISPLAY)")
    popen = popen or subprocess.Popen
    argv = start_argv(
        emulator,
        avd,
        window=window,
        cold_boot=cold_boot,
        wipe_data=wipe_data,
        gpu=gpu,
    )
    options = {"stdin": subprocess.DEVNULL, "start_new_session": True}
    env = start_env(gpu, environ)
    if env is not None:
        options["env"] = env
    if log is None:
        return popen(
            argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options
        )
    log = Path(log)
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab", opener=_ouvrir_prive) as sortie:
        os.chmod(log, 0o600)
        return popen(argv, stdout=sortie, stderr=subprocess.STDOUT, **options)


def log_path(racine, avd):
    """`<racine>/private/mobile/emulators/<avd>.log`, le journal d'un
    émulateur lancé par le menu ; le dossier est créé au besoin et remis
    en 0700, comme son parent (mobile_adb.private_dir). ValueError pour
    un nom d'AVD invalide : il ne sort jamais du dossier."""
    if not _nom_avd_valide(avd, None):
        raise ValueError(f"not an AVD name: {avd!r}")
    dossier = mobile_adb.private_dir(racine) / "emulators"
    dossier.mkdir(exist_ok=True)
    os.chmod(dossier, 0o700)
    return dossier / f"{avd}.log"


def log_tail(chemin, lignes=15):
    """Les `lignes` dernières lignes du fichier `chemin`, ou [] quand il
    ne se lit pas ; un octet invalide devient « � »."""
    try:
        texte = Path(chemin).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return texte.splitlines()[-lignes:]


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
    qu'adb ne le joint pas. Un numéro de série hors `emulator-<port>`
    rend faux sans commande."""
    if not is_emulator_serial(serial):
        return False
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
    ne la dépasse. Un numéro de série hors `emulator-<port>` rend False
    aussitôt, sans commande ni attente. `clock` et `sleep` se remplacent
    dans les tests."""
    if not is_emulator_serial(serial):
        return False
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


def process_avd(pid, run=None):
    """L'AVD que porte le processus `pid` quand c'est un programme de
    l'émulateur (voir parse_ps), relu par `ps -p` ; None sinon : processus
    disparu, zombie, autre programme, ps qui échoue."""
    run = run or subprocess.run
    try:
        res = run(
            ["ps", "-ww", "-o", "pid=,etimes=,rss=,args=", "-p", str(int(pid))],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if res.returncode != 0:
        return None
    for nom, info in parse_ps(res.stdout).items():
        if info.pid == int(pid):
            return nom
    return None


def wait_exit(
    pid,
    avd,
    timeout=60,
    run=None,
    clock=time.monotonic,
    sleep=time.sleep,
    interval=1,
    progress=None,
):
    """Attend que le processus `pid` ne porte plus l'AVD `avd`
    (process_avd) : rend True dès qu'il est parti, False après `timeout`
    secondes. Un PID repris par un autre programme compte comme parti.
    `progress(secondes)` est appelé à chaque tour où il le porte encore."""
    debut = clock()
    fin = debut + timeout
    while True:
        if process_avd(pid, run=run) != avd:
            return True
        reste = fin - clock()
        if reste <= 0:
            return False
        if progress:
            progress(clock() - debut)
        sleep(min(interval, reste))


def stop_and_wait(
    avd,
    serial=None,
    pid=None,
    adb="adb",
    run=None,
    kill=os.kill,
    clock=time.monotonic,
    sleep=time.sleep,
    timeout=60,
    term_timeout=20,
    progress=None,
):
    """Arrête l'émulateur de l'AVD `avd` et attend son processus ; rend
    (arrêté, moyen, message adb).

    Par la console d'abord, quand `serial` est donné (stop_emulator, qui
    refuse tout numéro de série hors `emulator-<port>` par ValueError,
    avant toute commande) : l'émulateur écrit son instantané puis sort,
    d'où `timeout` assez long. S'il porte encore l'AVD ensuite, ou sans
    console, SIGTERM part vers `pid` et lui seul, après que process_avd
    a relu que ce PID porte bien `avd`. `moyen` vaut « console »,
    « sigterm » ou « » (parti de lui-même, ou rien n'a pu partir).

    Sans `pid` (ps n'a rien vu), seul le verdict de la console compte.
    `progress(secondes)` suit chaque attente (wait_exit)."""
    if serial is not None and not is_emulator_serial(serial):
        raise ValueError(f"not an emulator serial: {serial!r}")
    console, message = False, ""
    if serial is not None and adb:
        console, message = stop_emulator(serial, adb=adb, run=run)
    moyen = "console" if console else ""
    if pid is None:
        return console, moyen, message
    attente = {"run": run, "clock": clock, "sleep": sleep, "progress": progress}
    if console and wait_exit(pid, avd, timeout=timeout, **attente):
        return True, moyen, message
    if process_avd(pid, run=run) != avd:
        return True, moyen, message
    try:
        kill(int(pid), signal.SIGTERM)
    except ProcessLookupError:
        return True, moyen, message
    except PermissionError:
        return False, "", message
    return wait_exit(pid, avd, timeout=term_timeout, **attente), "sigterm", message


def wait_started(
    avd,
    proc=None,
    adb="adb",
    run=None,
    timeout=300,
    clock=time.monotonic,
    sleep=time.sleep,
    interval=2,
    progress=None,
):
    """Attend qu'un émulateur lancé pour `avd` ait fini de démarrer ;
    rend (issue, serial).

    L'issue vaut « ready » quand adb le voit sous un numéro de série
    `emulator-<port>` et que boot_completed répond vrai, « exited » quand
    `proc` (le Popen de start_emulator) sort en erreur, ou sort sans
    qu'aucun processus ne porte plus l'AVD (un ps illisible ne conclut
    pas : l'attente continue), « timeout » après `timeout`
    secondes. `progress(secondes, serial)` est appelé à chaque tour,
    serial None tant qu'adb ne le voit pas. Sans `adb`, seule la sortie
    de `proc` se surveille, jusqu'à l'échéance."""
    debut = clock()
    serial = None
    while True:
        if proc is not None and proc.poll() is not None:
            if proc.returncode != 0:
                return "exited", serial
            processus = emulator_processes(run=run)
            if processus is not None and avd not in processus:
                return "exited", serial
            proc = None
        if adb and serial is None:
            serial = running_avds(adb=adb, run=run).get(avd)
        if serial and boot_completed(serial, adb=adb, run=run):
            return "ready", serial
        ecoule = clock() - debut
        if progress:
            progress(ecoule, serial)
        if ecoule >= timeout:
            return "timeout", serial
        sleep(min(interval, timeout - ecoule))


def _souvenir(memory, avd):
    """Le dict retenu pour `avd` sous la clé « emulators », ou {}."""
    emulateurs = memory.get("emulators") if isinstance(memory, dict) else None
    retenu = emulateurs.get(avd) if isinstance(emulateurs, dict) else None
    return retenu if isinstance(retenu, dict) else {}


def _avec_souvenir(memory, avd, valeurs):
    """Un nouveau souvenir : `memory` copié, `valeurs` posées dans le dict
    de `avd` sous la clé « emulators », ses autres clés gardées ; `valeurs`
    None retire `avd`. `memory` n'est pas modifié."""
    nouveau = dict(memory)
    emulateurs = nouveau.get("emulators")
    emulateurs = dict(emulateurs) if isinstance(emulateurs, dict) else {}
    if valeurs is None:
        emulateurs.pop(avd, None)
    else:
        emulateurs[avd] = {**_souvenir(memory, avd), **valeurs}
    nouveau["emulators"] = emulateurs
    return nouveau


def remembered_options(memory, avd):
    """Les options (fenêtre, démarrage à froid) retenues au dernier
    lancement de `avd` par le menu, ou None quand rien de valide n'est
    retenu."""
    retenu = _souvenir(memory, avd)
    window, cold = retenu.get("window"), retenu.get("cold_boot")
    if not isinstance(window, bool) or not isinstance(cold, bool):
        return None
    return window, cold


def remembered_gpu(memory, avd):
    """Le mode de rendu (clé de GPU_MODES) retenu au dernier lancement de
    `avd` par le menu, ou None sans mode valide retenu."""
    gpu = _souvenir(memory, avd).get("gpu")
    return gpu if gpu in GPU_MODES else None


def remember_options(memory, avd, window, cold_boot, gpu=GPU_DEFAULT):
    """Un nouveau souvenir : `memory` copié, les options de `avd` posées
    sous la clé « emulators », mode de rendu compris, le reste de son
    souvenir gardé ; `memory` n'est pas modifié."""
    return _avec_souvenir(
        memory,
        avd,
        {"window": bool(window), "cold_boot": bool(cold_boot), "gpu": gpu},
    )


def navigation_of(memory, avd):
    """(mode, posé) retenus pour `avd` : le mode de navigation choisi
    (une clé de NAVIGATION_OVERLAYS) et vrai quand il est déjà posé sur
    l'émulateur ; (None, False) sans mode valide retenu."""
    retenu = _souvenir(memory, avd)
    mode = retenu.get("navigation")
    if mode not in NAVIGATION_OVERLAYS:
        return None, False
    return mode, retenu.get("navigation_applied") is True


def remember_navigation(memory, avd, mode, applied=False):
    """Un nouveau souvenir où `avd` porte le mode de navigation `mode`,
    posé ou à poser au prochain démarrage prêt ; `memory` n'est pas
    modifié."""
    return _avec_souvenir(
        memory, avd, {"navigation": mode, "navigation_applied": bool(applied)}
    )


def forget_avd(memory, avd):
    """Un nouveau souvenir sans rien de `avd` ; `memory` n'est pas
    modifié."""
    return _avec_souvenir(memory, avd, None)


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


def gpu_option(argv):
    """La valeur de l'option `-gpu` d'une ligne de commande d'émulateur
    (liste de mots), ou None sans elle."""
    for i, mot in enumerate(argv[1:], 1):
        if mot == "-gpu" and i + 1 < len(argv):
            return argv[i + 1]
    return None


def gpu_mode_of(argv):
    """Le mode de rendu d'une ligne de commande d'émulateur : « auto »
    sans `-gpu` (ou `-gpu auto`), « hardware » pour `-gpu host`,
    « software » pour SwiftShader (`swiftshader*`, `swangle*`), la valeur
    telle quelle pour une autre option `-gpu`."""
    valeur = gpu_option(argv)
    if valeur is None:
        return GPU_DEFAULT
    cle = valeur.casefold()
    if cle == "auto":
        return GPU_DEFAULT
    if cle == "host":
        return "hardware"
    if cle.startswith(("swiftshader", "swangle")):
        return "software"
    return valeur


def _lire_cmdline(pid):
    """Les octets de /proc/<pid>/cmdline : les arguments séparés par NUL."""
    return Path(f"/proc/{int(pid)}/cmdline").read_bytes()


def process_gpu_mode(pid, avd, read=None):
    """gpu_mode_of de la ligne de commande du processus `pid`, lue dans
    /proc/<pid>/cmdline (`read`, injecté, rend ses octets) ; None quand
    elle ne se lit pas (processus disparu, autre système que Linux) ou ne
    porte pas l'AVD `avd`, un PID repris par un autre programme."""
    read = read or _lire_cmdline
    try:
        brut = read(pid)
    except (OSError, ValueError):
        return None
    mots = [m.decode("utf-8", "replace") for m in brut.split(b"\0") if m]
    if not mots or _nom_avd_argv(mots) != avd:
        return None
    return gpu_mode_of(mots)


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
    """parse_ps de `ps` : {} quand aucun émulateur ne tourne, None quand
    ps manque, bloque ou sort en erreur. Un refus qui protège un AVD en
    marche (supprimer, effacer) tient None pour « peut-être en marche »."""
    run = run or subprocess.run
    try:
        res = run(
            ["ps", "-ww", "-eo", "pid=,etimes=,rss=,args="],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if res.returncode != 0:
        return None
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
    un émulateur dont l'AVD n'est pas dans le dossier lu. La WebView,
    l'écran et le moteur de rendu (`renderer`, renderer_name) ne se
    lisent que sur un émulateur prêt ; le mode de rendu (`gpu_mode`,
    process_gpu_mode) sur tout émulateur dont le processus est vu."""

    name: str
    avd: AvdInfo | None = None
    state: str = "stopped"
    serial: str | None = None
    pid: int | None = None
    uptime: int | None = None
    rss_kb: int | None = None
    webview: str | None = None
    screen: str | None = None
    renderer: str | None = None
    gpu_mode: str | None = None


def parse_gles(texte):
    """La ligne `GLES:` de `dumpsys SurfaceFlinger`, sans son préfixe :
    « fabricant, moteur de rendu, version » ; None sans elle ou vide."""
    trouve = _RE_GLES.search(texte or "")
    return (trouve.group(1) or None) if trouve else None


def _champs(texte):
    """Les champs de `texte` séparés par des virgules hors parenthèses,
    sans leurs blancs : « A (x, y), B » donne « A (x, y) » et « B »."""
    champs, courant, profondeur = [], [], 0
    for car in texte:
        if car == "(":
            profondeur += 1
        elif car == ")":
            profondeur = max(profondeur - 1, 0)
        elif car == "," and profondeur == 0:
            champs.append("".join(courant).strip())
            courant = []
            continue
        courant.append(car)
    champs.append("".join(courant).strip())
    return champs


def renderer_name(gles):
    """Le moteur de rendu d'une ligne GLES (parse_gles) : son deuxième
    champ, ou, sous le traducteur OpenGL ES de l'émulateur, le moteur
    qu'il nomme entre parenthèses, celui qui rend réellement. None pour
    une ligne absente ou sans deuxième champ."""
    if not gles:
        return None
    champs = _champs(gles)
    if len(champs) < 2 or not champs[1]:
        return None
    trouve = _RE_TRADUCTEUR.fullmatch(champs[1])
    return trouve.group(1).strip() if trouve else champs[1]


def is_software_renderer(name):
    """Vrai pour un moteur de rendu sur processeur : SwiftShader."""
    return "swiftshader" in (name or "").casefold()


def renderer(serial, adb="adb", run=None, timeout=RENDERER_TIMEOUT):
    """Le moteur de rendu qu'emploie l'émulateur `serial` (renderer_name
    de la ligne GLES de `dumpsys SurfaceFlinger`), ou None : numéro de
    série hors `emulator-<port>` (aucune commande ne part), adb en échec
    ou au-delà de `timeout` secondes, ligne absente."""
    if not is_emulator_serial(serial):
        return None
    code, sortie = mobile_adb.lancer(
        adb,
        ["-s", serial, "shell", "dumpsys", "SurfaceFlinger"],
        timeout=timeout,
        run=run,
        erreurs=False,
    )
    return renderer_name(parse_gles(sortie)) if code == 0 else None


def statuses(avds, adb="adb", run=None, cmdline=None):
    """Un EmulatorStatus par AVD de `avds` (des AvdInfo), plus un par
    émulateur en marche dont l'AVD n'y est pas ; ceux qui tournent
    d'abord, dans l'ordre de STATES, puis par nom sans casse.

    Sans `adb` (None), aucune commande adb ne part : un AVD porté par un
    processus vaut « no_adb ». `cmdline` lit la ligne de commande d'un
    PID (le `read` de process_gpu_mode)."""
    par_nom = {a.name: a for a in avds}
    en_marche = running_avds(adb=adb, run=run) if adb else {}
    processus = emulator_processes(run=run) or {}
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
            statut.gpu_mode = process_gpu_mode(proc.pid, nom, read=cmdline)
        serial = en_marche.get(nom)
        if serial:
            statut.serial = serial
            if boot_completed(serial, adb=adb, run=run):
                statut.state = "ready"
                statut.webview = mobile_adb.webview_version(serial, adb=adb, run=run)
                statut.screen = screen_size(serial, adb=adb, run=run)
                statut.renderer = renderer(serial, adb=adb, run=run)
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
    render_nodes=None,
):
    """Les vérifications de l'environnement des émulateurs, dans l'ordre :
    /dev/kvm, la racine du SDK, `emulator`, `sdkmanager`, `avdmanager`,
    adb, le GPU du poste (un nœud de rendu, dont seul le mode de rendu
    « hardware » a besoin), puis l'espace libre sous le SDK (DISK_MIN),
    qui ne se mesure qu'avec un SDK trouvé. `free` rend l'espace libre
    d'un chemin en octets (shutil.disk_usage par défaut), `adb_path` le
    chemin d'adb (mobile_adb.adb_path par défaut), `render_nodes` la
    liste des nœuds de rendu (ceux de RENDER_NODES par défaut)."""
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
    if render_nodes is None:

        def render_nodes():
            return sorted(glob.glob(RENDER_NODES))

    noeuds = render_nodes()
    verifs.append(Check(CHECK_GPU, bool(noeuds), ", ".join(noeuds), GPU_MISSING))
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


@dataclasses.dataclass
class SystemImage:
    """Une image système installée : son identifiant sdkmanager
    (`system-images;android-<api>;<tag>;<abi>`), son API sous la forme du
    SDK (« 29 », « 36.1 »), son tag et son ABI."""

    package: str
    api: str
    tag: str
    abi: str

    @property
    def playstore(self):
        """Vrai pour une image qui porte le Play Store."""
        return self.tag == TAG_PLAYSTORE


def _cle_api(api):
    """La clé de tri d'une API : « 9 » avant « 10 », « 36 » avant
    « 36.1 »."""
    return tuple(int(n) for n in re.findall(r"\d+", api or ""))


def _sous_dossiers(dossier):
    """Les sous-dossiers de `dossier` au nom de forme _RE_AVD, par nom ;
    [] quand il ne se lit pas."""
    try:
        return sorted(
            p
            for p in Path(dossier).iterdir()
            if p.is_dir() and _RE_AVD.fullmatch(p.name)
        )
    except OSError:
        return []


def installed_images(sdk):
    """Les images système installées sous `<sdk>/system-images/`, en
    SystemImage, par API, puis tag et ABI.

    Une image est un dossier `android-<api>/<tag>/<abi>/` qui porte le
    `source.properties` que sdkmanager écrit en fin d'installation : un
    téléchargement interrompu ne compte pas. L'identifiant reprend les noms
    des trois dossiers, comme sdkmanager les compose."""
    images = []
    for plateforme in _sous_dossiers(Path(sdk) / "system-images"):
        trouve = _RE_API_ANDROID.match(plateforme.name)
        if not trouve:
            continue
        for tag in _sous_dossiers(plateforme):
            for abi in _sous_dossiers(tag):
                if not (abi / "source.properties").is_file():
                    continue
                images.append(
                    SystemImage(
                        package=f"system-images;{plateforme.name};{tag.name};{abi.name}",
                        api=trouve.group(1),
                        tag=tag.name,
                        abi=abi.name,
                    )
                )
    images.sort(key=lambda i: (_cle_api(i.api), i.package))
    return images


def image_package(api, tag, abi):
    """L'identifiant sdkmanager de l'image de `api`, `tag` et `abi`."""
    return f"system-images;android-{api};{tag};{abi}"


def image_installed(sdk, package):
    """Vrai quand l'image `package` est installée sous `sdk` (son
    `source.properties` existe)."""
    parties = package.split(";")
    if not _RE_PAQUET_IMAGE.fullmatch(package):
        return False
    return (Path(sdk).joinpath(*parties) / "source.properties").is_file()


def host_abi(machine=None):
    """L'ABI des images système qui tournent accélérées sur ce processeur :
    `arm64-v8a` sur ARM 64 bits, `x86_64` sinon."""
    machine = (machine or platform.machine() or "").lower()
    return "arm64-v8a" if machine in ("aarch64", "arm64") else "x86_64"


def parse_api(texte, minimum=API_MIN, maximum=API_MAX):
    """Le niveau d'API saisi (« 29 », « 36.1 »), ou None quand il n'a pas
    cette forme ou que sa partie entière sort de [minimum, maximum]."""
    trouve = _RE_API_SAISIE.fullmatch((texte or "").strip())
    if not trouve or not minimum <= int(trouve.group(1)) <= maximum:
        return None
    return trouve.group(0)


def package_size(package, cache_dir):
    """La taille de téléchargement de `package`, en octets, ou None.

    Elle vient des manifestes du dépôt Google que sdkmanager garde en cache
    (`sdkbin-*` sous `cache_dir`, voir sdk_cache) : le `<size>` de la plus
    grande archive du `<remotePackage path="…">` de `package`, dans le
    premier manifeste qui le décrit. Rien ne se télécharge : un paquet que
    sdkmanager n'a jamais listé rend None."""
    cible = f'path="{package}"'
    for chemin in sorted(Path(cache_dir).glob("sdkbin-*")):
        try:
            texte = chemin.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if cible not in texte:
            continue
        try:
            racine = ET.fromstring(texte)
        except ET.ParseError:
            continue
        for paquet in racine.iter("remotePackage"):
            if paquet.get("path") != package:
                continue
            tailles = [
                int(e.text)
                for e in paquet.iter("size")
                if (e.text or "").strip().isdigit()
            ]
            if tailles:
                return max(tailles)
    return None


def has_image_lists(cache_dir):
    """Vrai quand le cache de sdkmanager porte au moins un manifeste
    d'images système (`sdkbin-*sys-img*`) : un paquet que package_size n'y
    trouve pas n'est alors, très probablement, pas proposé par le dépôt."""
    return any(Path(cache_dir).glob("sdkbin-*sys-img*"))


def list_devices(avdmanager, run=None):
    """Les identifiants des profils d'appareil que connaît avdmanager
    (`avdmanager list device -c`), dans son ordre ; [] quand il manque,
    bloque ou sort en erreur. Une ligne d'avis ne passe pas _RE_PROFIL."""
    run = run or subprocess.run
    try:
        res = run(
            [str(avdmanager), "list", "device", "-c"],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (subprocess.TimeoutExpired, OSError):
        return []
    if res.returncode != 0:
        return []
    return [
        ligne.strip()
        for ligne in (res.stdout or "").splitlines()
        if _RE_PROFIL.fullmatch(ligne.strip())
    ]


#: Les liens par lesquels un téléphone sert de référence, dans l'ordre de
#: préférence (mobile_adb.Appareil.transport).
REFERENCE_LINKS = ("usb", "wifi")


@dataclasses.dataclass
class PhoneProfile:
    """Ce qu'un téléphone dit de lui-même (phone_profile) : son numéro de
    série et son lien (« usb » ou « wifi »), son modèle
    (`ro.product.model`) et son nom d'appareil (`ro.product.device`), son
    écran en pixels et sa densité tels que `wm` les sert (la valeur forcée,
    `Override`, avant la physique), et son API (`ro.build.version.sdk`).
    Une valeur illisible reste vide : "" ou None."""

    serial: str
    transport: str
    model: str = ""
    device: str = ""
    width: int = None
    height: int = None
    density: int = None
    api: str = ""

    @property
    def screen(self):
        """(largeur, hauteur), ou None quand `wm size` ne s'est pas lu."""
        if self.width and self.height:
            return self.width, self.height
        return None


def reference_phones(appareils):
    """Les téléphones de `appareils` (mobile_adb.Appareil) qui peuvent
    servir de référence : prêts, joints par USB ou par adb Wi-Fi, ceux en
    USB d'abord, chaque groupe dans son ordre. Un émulateur n'en est
    jamais un."""
    prets = [a for a in appareils if a.pret and not is_emulator_serial(a.serial)]
    return [a for lien in REFERENCE_LINKS for a in prets if a.transport == lien]


def pick_reference(appareils):
    """Le téléphone de référence qui s'impose seul, ou None quand il faut
    demander : l'unique téléphone prêt en USB ; sans téléphone en USB,
    l'unique téléphone prêt en Wi-Fi. Plusieurs téléphones sur le lien
    retenu, ou aucun, rendent None."""
    telephones = reference_phones(appareils)
    for lien in REFERENCE_LINKS:
        du_lien = [a for a in telephones if a.transport == lien]
        if du_lien:
            return du_lien[0] if len(du_lien) == 1 else None
    return None


def mask_serial(serial):
    """Le numéro de série réduit pour l'affichage à 4 caractères précédés
    de « … », pris à la fin de la partie qui distingue l'appareil ; une
    partie de 4 caractères ou moins reste entière.

    Un nom mDNS du débogage sans fil (`adb-<id>._adb-tls-connect._tcp`,
    et toute autre forme en `._adb`) se réduit sur ce qui précède
    « ._adb » ; un « hôte:port » réduit son hôte et garde « :port »
    entier ; tout autre numéro se réduit tel quel. Deux téléphones en
    Wi-Fi s'affichent ainsi différemment, là où la fin brute du numéro
    serait leur suffixe commun."""
    serial = serial or ""

    def reduit(partie):
        return f"…{partie[-4:]}" if len(partie) > 4 else partie

    nom, sep, _ = serial.partition("._adb")
    if sep and nom:
        return reduit(nom)
    hote, sep, port = serial.rpartition(":")
    if sep and hote and port.isdigit():
        return f"{reduit(hote)}:{port}"
    return reduit(serial)


def parse_density(texte):
    """La densité que sert `wm density` (« 420 »), en entier, ou None : la
    densité forcée (`Override density`) quand elle existe, sinon la
    densité physique."""
    densites = dict(_RE_DENSITE.findall(texte or ""))
    valeur = densites.get("Override") or densites.get("Physical")
    return int(valeur) if valeur else None


def _dimensions(taille):
    """(largeur, hauteur) en entiers d'une taille « 1080x1920 », ou
    (None, None)."""
    if not taille:
        return None, None
    largeur, hauteur = taille.split("x")
    return int(largeur), int(hauteur)


def phone_profile(serial, transport="usb", adb="adb", run=None):
    """Le PhoneProfile du téléphone `serial`, lu par `adb -s serial shell` :
    `getprop` de ro.product.model, ro.product.device et
    ro.build.version.sdk, puis `wm size` et `wm density`, sans argument,
    qui ne font qu'afficher. Une commande qui échoue laisse sa valeur
    vide. ValueError, avant toute commande, pour un numéro de série
    d'émulateur : un émulateur n'est jamais une référence."""
    if not serial or is_emulator_serial(serial) or serial.startswith("-"):
        raise ValueError(f"not a phone serial: {serial!r}")

    def shell(*args):
        code, sortie = mobile_adb.lancer(
            adb, ["-s", serial, "shell", *args], run=run, erreurs=False
        )
        return sortie.strip() if code == 0 else ""

    largeur, hauteur = _dimensions(parse_screen_size(shell("wm", "size")))
    api = shell("getprop", "ro.build.version.sdk")
    return PhoneProfile(
        serial=serial,
        transport=transport,
        model=shell("getprop", "ro.product.model"),
        device=shell("getprop", "ro.product.device"),
        width=largeur,
        height=hauteur,
        density=parse_density(shell("wm", "density")),
        api=api if api.isdigit() else "",
    )


def profile_id(model):
    """L'identifiant avdmanager qu'aurait le modèle `model` : en
    minuscules, ses espaces en « _ » (« Pixel 2 XL » → `pixel_2_xl`)."""
    return "_".join((model or "").lower().split())


def choose_device(profile, devices):
    """(profil avdmanager, générique) de l'AVD copié du téléphone
    `profile` (PhoneProfile), parmi les profils `devices`
    (list_devices).

    Le profil au nom du modèle (profile_id), ou au modèle tel quel
    (`Nexus 5X`), quand `devices` le porte, générique faux. Sinon le
    profil de GENERIC_PHONES listé dont l'écran est le plus proche de
    celui du téléphone (petit côté et grand côté comparés, l'ordre de
    GENERIC_PHONES départageant), le premier listé quand l'écran est
    inconnu, générique vrai : l'écran du téléphone se pose ensuite par
    screen_settings. None, générique vrai, quand aucun n'est listé :
    avdmanager prend alors son profil par défaut."""
    for identifiant in (profile_id(profile.model), profile.model):
        if identifiant and identifiant in devices:
            return identifiant, False
    generiques = [g for g in GENERIC_PHONES if g in devices]
    if not generiques:
        return None, True
    if profile.screen is None:
        return generiques[0], True
    court, long_ = sorted(profile.screen)

    def ecart(generique):
        g_court, g_long = sorted(GENERIC_PHONES[generique])
        return abs(court - g_court) + abs(long_ - g_long)

    return min(generiques, key=ecart), True


def screen_settings(profile):
    """Les réglages d'écran du config.ini d'un AVD copié du téléphone
    `profile` sur un profil générique : `hw.lcd.width`, `hw.lcd.height` et
    `hw.lcd.density`, chacun seulement quand le téléphone l'a donné."""
    reglages = {}
    if profile.screen:
        reglages["hw.lcd.width"] = str(profile.width)
        reglages["hw.lcd.height"] = str(profile.height)
    if profile.density:
        reglages["hw.lcd.density"] = str(profile.density)
    return reglages


def image_for_api(images, api, abi=None):
    """L'image de `images` (SystemImage, dans leur ordre) à proposer pour un
    téléphone d'API `api`, ou None : même API d'abord (« 36 » avant
    « 36.1 » pour un téléphone en 36), puis même partie entière, l'ABI
    `abi` d'abord quand elle est donnée."""
    cle = _cle_api(api)
    if not cle:
        return None
    memes = [i for i in images if _cle_api(i.api)[:1] == cle[:1]]
    memes.sort(key=lambda i: (i.api != api, abi is not None and i.abi != abi))
    return memes[0] if memes else None


def propose_avd_name(image, existing=()):
    """Le nom proposé pour un AVD de l'image `image` : `ERPLibre_API_<api>`,
    suivi de `_play` pour le Play Store ou de `_<tag>` pour un autre tag
    que google_apis, puis de `_2`, `_3`… tant que `existing` le porte."""
    nom = f"{AVD_PREFIX}API_{image.api}"
    if image.tag == TAG_PLAYSTORE:
        nom += "_play"
    elif image.tag != TAG_GOOGLE_APIS:
        nom += f"_{image.tag}"
    candidat, rang = nom, 2
    while candidat in existing:
        candidat, rang = f"{nom}_{rang}", rang + 1
    return candidat


def _avdmanager(argv, run, entree=None):
    """Lance avdmanager ; rend (succès, sortie et erreurs réunies)."""
    run = run or subprocess.run
    try:
        res = run(
            argv,
            input=entree,
            capture_output=True,
            text=True,
            timeout=300,
        )
    except (subprocess.TimeoutExpired, OSError) as e:
        return False, str(e)
    sortie = "\n".join(s for s in (res.stdout, res.stderr) if s).strip()
    return res.returncode == 0 and not _RE_ERREUR_CMD.search(sortie), sortie


def create_argv(avdmanager, name, package, device=None):
    """La ligne de commande `avdmanager create avd` de l'AVD `name`, de
    l'image `package` et du profil `device` quand il est donné."""
    argv = [str(avdmanager), "create", "avd", "-n", name, "-k", package]
    if device:
        argv += ["-d", device]
    return argv


def create_avd(avdmanager, name, package, device=None, run=None):
    """Crée l'AVD `name` sur l'image `package` ; rend (succès, sortie).

    avdmanager demande s'il faut un profil matériel personnalisé : « no »
    lui est donné sur son entrée, et rien n'attend le terminal. ValueError,
    avant toute commande, pour un nom d'AVD invalide (is_avd_name), un
    paquet qui n'est pas une image système ou un profil hors _RE_PROFIL."""
    if not is_avd_name(name):
        raise ValueError(f"not an AVD name: {name!r}")
    if not _RE_PAQUET_IMAGE.fullmatch(package or ""):
        raise ValueError(f"not a system image: {package!r}")
    if device is not None and not _RE_PROFIL.fullmatch(device):
        raise ValueError(f"not a device profile: {device!r}")
    return _avdmanager(create_argv(avdmanager, name, package, device), run, "no\n")


def delete_avd(avdmanager, name, run=None):
    """Supprime l'AVD `name` (`avdmanager delete avd`), son `.ini` et son
    dossier ; rend (succès, sortie). ValueError, avant toute commande, pour
    un nom d'AVD invalide. Que l'émulateur de `name` soit arrêté est à
    l'appelant de le vérifier."""
    if not is_avd_name(name):
        raise ValueError(f"not an AVD name: {name!r}")
    return _avdmanager([str(avdmanager), "delete", "avd", "-n", name], run)


def avd_dir_of(avd_dir, name):
    """Le dossier de l'AVD `name` décrit par `<avd_dir>/<name>.ini`, ou
    None quand il n'existe pas."""
    avd_dir = Path(avd_dir)
    return _dossier_avd(avd_dir, name, _lire_ini(avd_dir / f"{name}.ini"))


def avd_settings(ram_mb=DEFAULT_RAM_MB, data_gb=DEFAULT_DATA_GB, playstore=False):
    """Les réglages que le menu pose dans le config.ini d'un AVD qu'il crée :
    la mémoire vive en Mio, la partition de données en Gio,
    `hw.mainKeys=no`, qui affiche la barre de navigation à l'écran faute de
    touches matérielles, et `PlayStore.enabled=yes` pour une image qui porte
    le Play Store."""
    reglages = {
        "hw.ramSize": str(int(ram_mb)),
        "disk.dataPartition.size": f"{int(data_gb)}G",
        "hw.mainKeys": "no",
    }
    if playstore:
        reglages["PlayStore.enabled"] = "yes"
    return reglages


def update_ini(path, values):
    """Pose `values` (clé → valeur) dans le `.ini` `path` : chaque ligne
    `clé=…` d'une clé donnée est réécrite sur place, une clé absente
    s'ajoute à la fin, les autres lignes restent telles quelles. Un fichier
    temporaire du même dossier, aux droits de l'original, le remplace : une
    écriture coupée laisse l'ancien entier. Lève OSError."""
    path = Path(path)
    lignes = path.read_text(encoding="utf-8").splitlines()
    vues = set()
    sortie = []
    for ligne in lignes:
        cle = ligne.split("=", 1)[0].strip() if "=" in ligne else None
        if cle in values:
            sortie.append(f"{cle}={values[cle]}")
            vues.add(cle)
        else:
            sortie.append(ligne)
    sortie += [f"{cle}={valeur}" for cle, valeur in values.items() if cle not in vues]
    mode = stat.S_IMODE(path.stat().st_mode)
    temporaire = path.with_name(f".{path.name}.{os.getpid()}")
    try:
        temporaire.write_text("\n".join(sortie) + "\n", encoding="utf-8")
        os.chmod(temporaire, mode)
        os.replace(temporaire, path)
    except OSError:
        temporaire.unlink(missing_ok=True)
        raise


def navigation_supported(api):
    """Vrai quand l'API `api` porte les superpositions de navigation
    (NAVIGATION_API_MIN et après)."""
    cle = _cle_api(api)
    return bool(cle) and cle[0] >= NAVIGATION_API_MIN


def set_navigation(serial, mode, adb="adb", run=None):
    """Pose le mode de navigation `mode` sur l'émulateur `serial` ; rend
    (succès, message).

    `cmd overlay enable-exclusive --category` active la superposition du
    mode et éteint les autres de sa catégorie. Le choix vit dans la
    partition de données : il tient aux redémarrages et part avec un
    effacement. ValueError, avant toute commande, pour un numéro de série
    hors `emulator-<port>` ou un mode hors NAVIGATION_OVERLAYS."""
    if not is_emulator_serial(serial):
        raise ValueError(f"not an emulator serial: {serial!r}")
    paquet = NAVIGATION_OVERLAYS.get(mode)
    if paquet is None:
        raise ValueError(f"not a navigation mode: {mode!r}")
    code, sortie = mobile_adb.lancer(
        adb,
        [
            "-s",
            serial,
            "shell",
            "cmd",
            "overlay",
            "enable-exclusive",
            "--category",
            paquet,
        ],
        run=run,
    )
    message = sortie.strip()
    return code == 0 and not _RE_ERREUR_CMD.search(message), message


def debug_apk(racine):
    """`<racine>/<DEBUG_APK>`, l'APK de débogage de l'application ; rien
    n'est vérifié sur le disque."""
    return Path(racine) / DEBUG_APK


def apk_abis(apk):
    """Les ABI dont l'APK `apk` porte des bibliothèques natives : les noms
    des dossiers `lib/<abi>/` de l'archive, en ensemble, vide pour un APK
    sans code natif ; None quand le fichier ne se lit pas comme une archive
    zip. Rien n'est extrait."""
    try:
        with zipfile.ZipFile(apk) as archive:
            noms = archive.namelist()
    except (OSError, zipfile.BadZipFile):
        return None
    abis = set()
    for nom in noms:
        parties = nom.split("/")
        if len(parties) >= 3 and parties[0] == "lib" and parties[1]:
            abis.add(parties[1])
    return abis


def apk_fits(abis, abi):
    """Vrai quand un APK aux bibliothèques natives `abis` (apk_abis)
    tourne sur un émulateur d'ABI `abi` : il n'a pas de code natif, ou il
    porte `lib/<abi>/`. Android ne charge que les bibliothèques d'une ABI
    que l'appareil déclare : un APK `arm64-v8a` seul plante sur `x86_64`."""
    return not abis or abi in abis


def _paquet_valide(paquet):
    return isinstance(paquet, str) and bool(_RE_PAQUET_APP.fullmatch(paquet))


def package_paths(serial, package, adb="adb", run=None):
    """Les chemins des APK du paquet `package` sur l'émulateur `serial`,
    lus dans les lignes `package:<chemin>` de `pm path` ; [] quand il n'y
    est pas installé, et sans commande pour un numéro de série hors
    `emulator-<port>` ou un nom de paquet invalide."""
    if not is_emulator_serial(serial) or not _paquet_valide(package):
        return []
    code, sortie = mobile_adb.lancer(
        adb, ["-s", serial, "shell", "pm", "path", package], run=run, erreurs=False
    )
    if code != 0:
        return []
    return [
        ligne.strip()[len("package:") :]
        for ligne in sortie.splitlines()
        if ligne.strip().startswith("package:")
    ]


def package_installed(serial, package, adb="adb", run=None):
    """Vrai quand le paquet `package` est installé sur l'émulateur `serial`
    (package_paths)."""
    return bool(package_paths(serial, package, adb=adb, run=run))


def _am_start(serial, args, adb, run):
    """`adb -s serial shell am start <args>` ; rend (succès, message).
    `am start` sort en 0 même quand l'activité manque : une ligne
    `Error` dans sa sortie fait échouer."""
    code, sortie = mobile_adb.lancer(
        adb, ["-s", serial, "shell", "am", "start", *args], run=run
    )
    message = sortie.strip()
    return code == 0 and not _RE_ERREUR_CMD.search(message), message


def launch_app(serial, package, adb="adb", run=None):
    """Ouvre l'application `package` sur l'émulateur `serial` par son
    activité principale (`am start -n <paquet>/.MainActivity`) ; rend
    (succès, message). ValueError, avant toute commande, pour un numéro
    de série hors `emulator-<port>` ou un nom de paquet invalide."""
    if not is_emulator_serial(serial):
        raise ValueError(f"not an emulator serial: {serial!r}")
    if not _paquet_valide(package):
        raise ValueError(f"not a package name: {package!r}")
    return _am_start(serial, ["-n", f"{package}/{MAIN_ACTIVITY}"], adb, run)


def open_webview_store(serial, adb="adb", run=None):
    """Ouvre la page de la WebView dans le Play Store de l'émulateur
    `serial` (WEBVIEW_STORE_URL) ; rend (succès, message). L'adresse part
    entre apostrophes : le shell de l'appareil lirait sinon « ? » comme un
    motif. ValueError, avant toute commande, pour un numéro de série hors
    `emulator-<port>`."""
    if not is_emulator_serial(serial):
        raise ValueError(f"not an emulator serial: {serial!r}")
    args = ["-a", "android.intent.action.VIEW", "-d", shlex.quote(WEBVIEW_STORE_URL)]
    return _am_start(serial, args, adb, run)


def has_play_store(serial, avd=None, adb="adb", run=None):
    """Vrai quand l'émulateur porte le Play Store.

    Le config.ini de l'AVD tranche quand son dossier a été lu
    (AvdInfo.playstore, sans commande). Sinon, PLAY_STORE_PACKAGE doit y
    être installé ailleurs que sous PLAY_STORE_STUB : une image
    google_apis porte sous ce nom de paquet le seul vérificateur de
    licences, qui n'est pas le Play Store."""
    if avd is not None and (avd.playstore or avd.path is not None):
        return avd.playstore
    chemins = package_paths(serial, PLAY_STORE_PACKAGE, adb=adb, run=run)
    return bool(chemins) and not any(PLAY_STORE_STUB in c for c in chemins)


def screenshot_path(racine, avd, moment):
    """`<racine>/private/mobile/screenshots/<avd>-<AAAAMMJJ-HHMMSS>.png`
    au `moment` donné, suivi de `-2`, `-3`… quand le fichier existe ; le
    dossier est créé au besoin et remis en 0700, comme son parent
    (mobile_adb.private_dir). ValueError pour un nom d'AVD invalide : il
    ne sort jamais du dossier."""
    if not _nom_avd_valide(avd, None):
        raise ValueError(f"not an AVD name: {avd!r}")
    dossier = mobile_adb.private_dir(racine) / "screenshots"
    dossier.mkdir(exist_ok=True)
    os.chmod(dossier, 0o700)
    base = f"{avd}-{moment:%Y%m%d-%H%M%S}"
    chemin, rang = dossier / f"{base}.png", 2
    while chemin.exists():
        chemin, rang = dossier / f"{base}-{rang}.png", rang + 1
    return chemin


def screenshot(serial, dest, adb="adb", run=None):
    """Enregistre dans `dest` une capture de l'écran de l'émulateur
    `serial` (`adb exec-out screencap -p`, en octets) ; rend (succès,
    message). Le fichier, créé en 0600 et jamais écrasé, ne s'écrit que
    si adb rend un PNG. ValueError, avant toute commande, pour un numéro
    de série hors `emulator-<port>`."""
    if not is_emulator_serial(serial):
        raise ValueError(f"not an emulator serial: {serial!r}")
    run = run or subprocess.run
    try:
        res = run(
            [adb, "-s", serial, "exec-out", "screencap", "-p"],
            capture_output=True,
            timeout=60,
        )
    except (subprocess.TimeoutExpired, OSError) as e:
        return False, str(e)
    image = res.stdout or b""
    if res.returncode != 0 or not image.startswith(PNG_SIGNATURE):
        texte = image[:300] + (res.stderr or b"")
        return False, texte.decode("utf-8", errors="replace").strip()
    try:
        with open(dest, "xb", opener=_ouvrir_prive) as fichier:
            fichier.write(image)
        os.chmod(dest, 0o600)
    except OSError as e:
        return False, str(e)
    return True, ""


#: Les profils de réseau du menu : profil → (vitesse, latence) que prennent
#: `network speed` et `network delay` de la console. Les noms sont ceux de
#: l'émulateur (`emulator -help-netspeed`, `-help-netdelay`) ; « full » et
#: « none » sont ses valeurs par défaut, sans limite ni latence.
NETWORK_PROFILES = {
    "gsm": ("gsm", "gsm"),
    "edge": ("edge", "edge"),
    "umts": ("umts", "umts"),
    "lte": ("lte", "lte"),
    "full": ("full", "none"),
}

#: Le niveau de batterie où Android avertit d'une batterie faible
#: (config_lowBatteryWarningLevel) ; le défaut que propose le menu.
LOW_BATTERY = 15

# Le nom d'un instantané : lettres, chiffres, « _ » et « - », rien que la
# console lirait comme un séparateur ; le « - » initial est refusé à part.
_RE_INSTANTANE = re.compile(r"[A-Za-z0-9_-]+")
# Une ligne de refus de la console de l'émulateur (`KO: …`).
_RE_CONSOLE_KO = re.compile(r"^KO\b", re.M)
# Un échec d'une commande du shell de l'appareil : erreur d'adb ou d'un
# service, exception Java, service ou commande inconnus, service sans
# commande `cmd` (images antérieures à l'API 29).
_RE_ECHEC_SHELL = re.compile(
    r"^(?:adb: )?error\b|exception|^unknown\b|can't find service|^usage:"
    r"|no shell command implementation",
    re.I | re.M,
)
# `download speed: 14400 bits/s`, `minimum latency: 150 ms` de
# `network status`.
_RE_STATUT_RESEAU = re.compile(
    r"^\s*(download speed|upload speed|minimum latency|maximum latency):\s*(\d+)",
    re.M,
)
# `AC: online`, `status: Charging`, `capacity: 100` de `power display`.
_RE_STATUT_BATTERIE = re.compile(r"^\s*(AC|status|capacity):\s*(.+?)\s*$", re.M)


def _exiger_emulateur(serial):
    """ValueError pour un numéro de série hors `emulator-<port>`."""
    if not is_emulator_serial(serial):
        raise ValueError(f"not an emulator serial: {serial!r}")


def is_snapshot_name(name):
    """Vrai pour un nom d'instantané de _RE_INSTANTANE qui ne commence pas
    par « - »."""
    return (
        isinstance(name, str)
        and bool(_RE_INSTANTANE.fullmatch(name))
        and not name.startswith("-")
    )


def _exiger_instantane(name):
    if not is_snapshot_name(name):
        raise ValueError(f"not a snapshot name: {name!r}")


def console(serial, args, adb="adb", run=None, timeout=30):
    """`adb -s serial emu <args>`, une commande de la console de
    l'émulateur ; rend (succès, message). adb sort en 0 même quand la
    console refuse : une ligne `KO` fait échouer. Le message perd la ligne
    `OK` finale. ValueError, avant toute commande, pour un numéro de série
    hors `emulator-<port>`."""
    _exiger_emulateur(serial)
    code, sortie = mobile_adb.lancer(
        adb, ["-s", serial, "emu", *args], timeout=timeout, run=run
    )
    lignes = [ligne.strip() for ligne in sortie.splitlines()]
    message = "\n".join(ligne for ligne in lignes if ligne and ligne != "OK")
    ok = (
        code == 0
        and not _RE_CONSOLE_KO.search(message)
        and not _RE_ADB_ERREUR.search(message)
    )
    return ok, message


def device_shell(serial, args, adb="adb", run=None):
    """`adb -s serial shell <args>` ; rend (succès, message). Les
    commandes `svc` et `cmd` sortent souvent en 0 sur un refus : une ligne
    d'erreur ou d'exception fait échouer (_RE_ECHEC_SHELL). ValueError,
    avant toute commande, pour un numéro de série hors `emulator-<port>`."""
    _exiger_emulateur(serial)
    code, sortie = mobile_adb.lancer(adb, ["-s", serial, "shell", *args], run=run)
    message = sortie.strip()
    return code == 0 and not _RE_ECHEC_SHELL.search(message), message


@dataclasses.dataclass
class AvdSnapshot:
    """Un instantané que liste la console : son nom et le reste de sa
    ligne (taille, date, horloge de la machine), espaces resserrés."""

    name: str
    detail: str = ""


def parse_snapshot_list(texte):
    """Les AvdSnapshot de la sortie de `avd snapshot list`, dans son ordre.

    La console écrit un tableau à la `info snapshots` de QEMU : une ligne
    d'en-tête `ID TAG VM SIZE DATE VM CLOCK`, puis une ligne par instantané
    dont le premier champ est l'identifiant (`--` ou un nombre). La ligne
    finit par quatre champs sans espace (taille, date, heure, horloge) :
    le nom est tout ce qui les précède, espaces compris, et se lit entier
    même quand un outil autre que TODO y a mis un espace. Une ligne plus
    courte garde son deuxième champ pour nom. « There is no snapshot
    available. » et toute autre ligne ne donnent rien."""
    instantanes = []
    for ligne in (texte or "").splitlines():
        champs = ligne.split()
        if len(champs) < 2 or not (champs[0] == "--" or champs[0].isdigit()):
            continue
        if len(champs) >= 6:
            nom, detail = " ".join(champs[1:-4]), champs[-4:]
        else:
            nom, detail = champs[1], champs[2:]
        instantanes.append(AvdSnapshot(nom, " ".join(detail)))
    return instantanes


def snapshot_list(serial, adb="adb", run=None):
    """Les instantanés de l'émulateur `serial` : (succès, [AvdSnapshot],
    message). ValueError, avant toute commande, pour un numéro de série
    hors `emulator-<port>`."""
    ok, message = console(serial, ["avd", "snapshot", "list"], adb=adb, run=run)
    return ok, parse_snapshot_list(message) if ok else [], message


def snapshot_loaded(serial, adb="adb", run=None):
    """Le nom de l'instantané chargé dans la session de l'émulateur
    `serial` (`avd snapshot get`), ou None : aucun chargé (« (null) ») ou
    console muette."""
    ok, message = console(serial, ["avd", "snapshot", "get"], adb=adb, run=run)
    nom = message.strip()
    return nom if ok and is_snapshot_name(nom) else None


def _instantane(action, serial, name, adb, run):
    _exiger_emulateur(serial)
    _exiger_instantane(name)
    # Enregistrer ou charger copie la mémoire vive de la machine : plusieurs
    # Gio pour une image récente, d'où un délai long.
    return console(
        serial, ["avd", "snapshot", action, name], adb=adb, run=run, timeout=300
    )


def snapshot_save(serial, name, adb="adb", run=None):
    """Enregistre l'état de l'émulateur `serial` dans l'instantané `name`,
    qui remplace un instantané de ce nom ; rend (succès, message).
    ValueError, avant toute commande, pour un numéro de série hors
    `emulator-<port>` ou un nom hors is_snapshot_name."""
    return _instantane("save", serial, name, adb, run)


def snapshot_load(serial, name, adb="adb", run=None):
    """Remplace l'état de l'émulateur `serial` par l'instantané `name` ;
    rend (succès, message). Mêmes refus que snapshot_save."""
    return _instantane("load", serial, name, adb, run)


def snapshot_delete(serial, name, adb="adb", run=None):
    """Supprime l'instantané `name` de l'émulateur `serial` ; rend
    (succès, message). Mêmes refus que snapshot_save."""
    return _instantane("delete", serial, name, adb, run)


@dataclasses.dataclass
class SimulationState:
    """Ce que simule l'émulateur : mode avion, Wi-Fi et données mobiles
    (réglages d'Android), débits en bits/s et latences en ms de la console
    (0 : sans limite), chargeur, état et niveau de la batterie. Une valeur
    illisible vaut None."""

    airplane: bool | None = None
    wifi: bool | None = None
    data: bool | None = None
    down_bps: int | None = None
    up_bps: int | None = None
    latency_min: int | None = None
    latency_max: int | None = None
    ac: bool | None = None
    battery_status: str | None = None
    capacity: int | None = None


def parse_network_status(texte):
    """Les débits (bits/s) et latences (ms) de `network status`, en dict
    aux clés de SimulationState ; une valeur absente manque au dict."""
    cles = {
        "download speed": "down_bps",
        "upload speed": "up_bps",
        "minimum latency": "latency_min",
        "maximum latency": "latency_max",
    }
    return {
        cles[nom]: int(valeur) for nom, valeur in _RE_STATUT_RESEAU.findall(texte or "")
    }


def parse_power_display(texte):
    """Le chargeur (`AC: online` vrai), l'état en minuscules
    (« charging ») et le niveau de `power display`, en dict aux clés de
    SimulationState ; une valeur absente ou illisible manque au dict."""
    lu = dict(_RE_STATUT_BATTERIE.findall(texte or ""))
    etat = {}
    if lu.get("AC") in ("online", "offline"):
        etat["ac"] = lu["AC"] == "online"
    if lu.get("status"):
        etat["battery_status"] = lu["status"].lower()
    if lu.get("capacity", "").isdigit():
        etat["capacity"] = int(lu["capacity"])
    return etat


def _reglage_global(serial, cle, adb, run):
    """Le réglage global `cle` d'Android (`settings get global`) : vrai
    pour « 1 » et « 2 » (Wi-Fi allumé, ou gardé en mode avion), faux pour
    « 0 » et « 3 » (Wi-Fi éteint, recherche seule), None sinon."""
    ok, message = device_shell(
        serial, ["settings", "get", "global", cle], adb=adb, run=run
    )
    if not ok:
        return None
    return {"0": False, "1": True, "2": True, "3": False}.get(message.strip())


def simulation_state(serial, adb="adb", run=None):
    """Le SimulationState de l'émulateur `serial`, en lecture seule :
    trois réglages d'Android, `network status` et `power display` de la
    console. ValueError, avant toute commande, pour un numéro de série
    hors `emulator-<port>`."""
    _exiger_emulateur(serial)
    etat = SimulationState(
        airplane=_reglage_global(serial, "airplane_mode_on", adb, run),
        wifi=_reglage_global(serial, "wifi_on", adb, run),
        data=_reglage_global(serial, "mobile_data", adb, run),
    )
    ok, message = console(serial, ["network", "status"], adb=adb, run=run)
    if ok:
        for cle, valeur in parse_network_status(message).items():
            setattr(etat, cle, valeur)
    ok, message = console(serial, ["power", "display"], adb=adb, run=run)
    if ok:
        for cle, valeur in parse_power_display(message).items():
            setattr(etat, cle, valeur)
    return etat


def _enchainer(etapes):
    """Lance chaque étape, une fonction qui rend (succès, message), même
    après un échec ; rend (toutes réussies, messages des échecs)."""
    ok, messages = True, []
    for etape in etapes:
        reussi, message = etape()
        ok = ok and reussi
        if not reussi and message:
            messages.append(message)
    return ok, "\n".join(messages)


def set_network(serial, on, adb="adb", run=None):
    """Allume (`on` vrai) ou éteint le Wi-Fi et les données mobiles de
    l'émulateur `serial` (`svc wifi`, `svc data`) ; rend (succès,
    message). ValueError, avant toute commande, pour un numéro de série
    hors `emulator-<port>`."""
    _exiger_emulateur(serial)
    verbe = "enable" if on else "disable"
    return _enchainer(
        [
            lambda: device_shell(serial, ["svc", "wifi", verbe], adb=adb, run=run),
            lambda: device_shell(serial, ["svc", "data", verbe], adb=adb, run=run),
        ]
    )


def set_airplane(serial, on, adb="adb", run=None):
    """Active (`on` vrai) ou désactive le mode avion de l'émulateur
    `serial` (`cmd connectivity airplane-mode`) ; rend (succès, message).
    Une image sans cette commande répond par son aide ou une erreur, rendue
    en message. ValueError, avant toute commande, pour un numéro de série
    hors `emulator-<port>`."""
    verbe = "enable" if on else "disable"
    return device_shell(
        serial, ["cmd", "connectivity", "airplane-mode", verbe], adb=adb, run=run
    )


def set_network_profile(serial, profile, adb="adb", run=None):
    """Pose la vitesse et la latence du profil `profile`
    (NETWORK_PROFILES) sur l'émulateur `serial` ; rend (succès, message).
    Elles tiennent jusqu'à l'arrêt de l'émulateur. ValueError, avant toute
    commande, pour un numéro de série hors `emulator-<port>` ou un profil
    inconnu."""
    _exiger_emulateur(serial)
    if profile not in NETWORK_PROFILES:
        raise ValueError(f"not a network profile: {profile!r}")
    vitesse, latence = NETWORK_PROFILES[profile]
    return _enchainer(
        [
            lambda: console(serial, ["network", "speed", vitesse], adb=adb, run=run),
            lambda: console(serial, ["network", "delay", latence], adb=adb, run=run),
        ]
    )


def set_battery(serial, capacity, adb="adb", run=None):
    """Pose le niveau de batterie `capacity` (0 à 100) sur l'émulateur
    `serial` (`power capacity`) ; rend (succès, message). ValueError, avant
    toute commande, pour un numéro de série hors `emulator-<port>` ou un
    niveau qui n'est pas un entier de 0 à 100."""
    _exiger_emulateur(serial)
    if isinstance(capacity, bool) or not isinstance(capacity, int):
        raise ValueError(f"not a battery level: {capacity!r}")
    if not 0 <= capacity <= 100:
        raise ValueError(f"not a battery level: {capacity!r}")
    return console(serial, ["power", "capacity", str(capacity)], adb=adb, run=run)


def set_charger(serial, plugged, adb="adb", run=None):
    """Branche (`plugged` vrai) ou débranche le chargeur de l'émulateur
    `serial` : `power ac on|off`, puis l'état de batterie qui va avec,
    `charging` ou `discharging` (`power status`), qu'Android ne déduit pas
    seul ; rend (succès, message). ValueError, avant toute commande, pour
    un numéro de série hors `emulator-<port>`."""
    _exiger_emulateur(serial)
    ac, statut = ("on", "charging") if plugged else ("off", "discharging")
    return _enchainer(
        [
            lambda: console(serial, ["power", "ac", ac], adb=adb, run=run),
            lambda: console(serial, ["power", "status", statut], adb=adb, run=run),
        ]
    )


def reset_simulation(serial, adb="adb", run=None):
    """Remet l'émulateur `serial` à l'état normal : mode avion désactivé
    (seulement s'il ne l'est pas déjà, la commande manquant aux images
    anciennes), Wi-Fi et données allumés, réseau « full », chargeur
    branché et batterie pleine, l'état d'un émulateur qui démarre. Chaque
    étape part même après un échec ; rend (succès, messages des échecs).
    ValueError, avant toute commande, pour un numéro de série hors
    `emulator-<port>`."""
    _exiger_emulateur(serial)
    etapes = []
    if _reglage_global(serial, "airplane_mode_on", adb, run) is not False:
        etapes.append(lambda: set_airplane(serial, False, adb=adb, run=run))
    etapes += [
        lambda: set_network(serial, True, adb=adb, run=run),
        lambda: set_network_profile(serial, "full", adb=adb, run=run),
        lambda: set_charger(serial, True, adb=adb, run=run),
        lambda: set_battery(serial, 100, adb=adb, run=run),
    ]
    return _enchainer(etapes)


def format_rate(bps):
    """Un débit en bits/s, court et sans langue : « 14.4 kbit/s »,
    « 173.0 Mbit/s » (puissances de 1000) ; « ? » pour None. 0, sans
    limite pour l'émulateur, est à l'appelant de le dire."""
    if bps is None:
        return "?"
    if bps < 1000**2:
        return f"{bps / 1000:.1f} kbit/s"
    return f"{bps / 1000**2:.1f} Mbit/s"
