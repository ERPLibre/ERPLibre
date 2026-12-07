#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le banc d'essai mobile local : l'appareil cible.

Ce module prépare un téléphone ou un émulateur pour le banc : la
compilation de l'APK du banc et son installation, l'autorité du banc
déposée dans le dossier Download, les prérequis des notifications
poussées, la joignabilité du poste et la version de WebView. Il démarre,
attend et arrête aussi les émulateurs `ERPLibre_*`, cibles en plus du
téléphone, et y lance les scénarios uiautomator contre le banc. Chaque commande adb passe par mobile_adb.lancer, avec un
`run` injecté à la signature de subprocess.run, et l'émulateur part
par un `popen` injecté : les tests remplacent les deux, et aucun ne
lance adb ni d'émulateur.

Garde-fous :

- l'APK ne se pose que par `install -r`, qui garde les données de
  l'application. Aucune commande ne désinstalle ni n'efface ces données :
  une application signée par une autre clé rend « incompatible_signature »
  et l'installation s'arrête là ;
- seul le certificat de l'autorité quitte le poste : push_ca refuse tout
  fichier qui n'est pas un `.crt`, et la clé privée n'est jamais envoyée ;
- seul un émulateur s'arrête : stop_emulator refuse un numéro de série
  qui n'a pas la forme `emulator-<port>`, et start_emulator un AVD hors
  du préfixe `ERPLibre_`.
- run.py ne part que contre le banc : run_scenarios refuse un
  `uiautomator.env` dont une URL sort du banc, et retire de son
  environnement toute variable UIA_*, qui l'emporterait sur le fichier.
  Un run.py qui ne rend pas la main est arrêté avec son groupe.

Chaque run.py laisse son journal dans `cache/mobile_bench/runs/` (0700),
un fichier en 0600 par run (RunLog) ; seuls les RUN_LOG_KEEP plus récents
restent.

Les phrases destinées à l'utilisateur (REFUSAL, les étapes de ca_steps,
les problèmes de WebView et de KVM) sont des clés de todo_i18n : l'interface les
traduit par todo_i18n.t.
"""

import contextlib
import dataclasses
import datetime
import math
import os
import queue
import re
import shlex
import signal
import subprocess
import threading
import time
from pathlib import Path

from script.todo import mobile_adb, mobile_uia
from script.todo import mobile_bench as mb

#: Le code de sortie de compile_and_run.sh quand l'application installée
#: porte une autre signature.
INCOMPATIBLE = 3

#: La réponse d'`adb install -r` devant une application signée par une
#: autre clé.
MARQUEUR_INCOMPATIBLE = "INSTALL_FAILED_UPDATE_INCOMPATIBLE"

#: Le script de compilation, relatif à la racine du dépôt ; il se lance
#: depuis cette racine.
SCRIPT = Path("mobile", "compile_and_run.sh")

#: Le marqueur que SCRIPT écrit seul sur sa ligne avant chacune de ses
#: étapes : « ==> [n/total] » puis le nom de l'étape.
_RE_ETAPE_SCRIPT = re.compile(r"^==> \[(?P<n>\d+)/(?P<total>\d+)\] ")

#: Où l'autorité arrive sur l'appareil : le dossier Download, que
#: l'installateur de certificats d'Android parcourt.
CA_REMOTE = "/sdcard/Download/erplibre-bench-ca.crt"

#: Les paquets de WebView interrogés quand le service de mise à jour ne
#: nomme pas le fournisseur : celui de Google, puis celui d'AOSP.
WEBVIEW_PACKAGES = ("com.google.android.webview", "com.android.webview")

#: Depuis cette API, une application ne notifie qu'avec la permission
#: POST_NOTIFICATIONS accordée.
API_POST_NOTIFICATIONS = 33

#: Depuis cette API (Android 11), un certificat d'autorité ne s'installe
#: que depuis les Paramètres, par « Installer un certificat ».
API_CA_SETTINGS = 30

#: Le préfixe des AVD du banc : list_avds ne rend qu'eux, start_emulator
#: ne lance qu'eux.
AVD_PREFIX = "ERPLibre_"

#: Le périphérique de virtualisation matérielle ; sans lui, un émulateur
#: x86_64 ne démarre pas.
KVM = Path("/dev/kvm")

REFUSAL = (
    "The app on this device is signed with another key; installing would"
    " need an uninstall, which erases its data. The bench never uninstalls."
)
CA_MISSING = "The bench CA does not exist yet: start the server once to issue it."
WEBVIEW_UNKNOWN = "WebView version unknown: the scenarios do not run on this target."
WEBVIEW_TOO_OLD = (
    f"WebView older than {mb.WEBVIEW_MIN_MAJOR}: the app cannot run here,"
    " and the scenarios do not run on this target."
)

KVM_MISSING = (
    "No /dev/kvm: hardware virtualisation is off or this computer is itself"
    " a VM; the emulators cannot start."
)
KVM_DENIED = (
    "No access to /dev/kvm: add your user to the kvm group, then open a new"
    " session; the emulators cannot start until then."
)

CA_STEP_FILE = (
    f"The CA certificate is in the Download folder: {CA_REMOTE.rsplit('/', 1)[-1]}."
)
CA_STEP_LOCK = (
    "Android installs a CA only on a device with a screen lock"
    " (PIN, pattern or password)."
)
CA_STEP_SETTINGS_11 = (
    "Open Settings › Security › Encryption & credentials › Install a"
    " certificate › CA certificate (the names vary by maker: search"
    " « CA certificate » in Settings)."
)
CA_STEP_SETTINGS_OLD = (
    "Open Settings › Security › Install from storage, or tap the file in"
    " the Download folder, and choose « CA certificate » if asked."
)
CA_STEP_PICK = "Accept the warning, then pick the file in the Download folder."
CA_STEP_CHECK = f"Check that Trusted credentials › User lists « {mb.CA_NAME} »."
CA_STEP_REMOVE = (
    "To retire the bench: Settings › Security › User credentials,"
    f" remove « {mb.CA_NAME} »."
)

# `versionName=74.0.3729.185` de `dumpsys package`.
_RE_VERSION_NAME = re.compile(r"^\s*versionName=(\S+)", re.M)
# `Current WebView package (name, version): (paquet, 120.0.6099.230)` de
# `dumpsys webviewupdate`.
_RE_WEBVIEW_COURANT = re.compile(
    r"Current WebView package \(name, version\):\s*\(\s*[^,\s]+\s*,\s*([^)\s]+)\s*\)"
)
# Un appareil sans `nc` utilisable : toybox ne le connaît pas, toybox
# manque, ou son nc refuse une option.
_RE_SANS_NC = re.compile(
    r"unknown command|not found|inaccessible|unknown option|usage:", re.I
)
# adb n'a pas joint l'appareil : la commande n'a pas tourné.
_RE_ADB_ERREUR = re.compile(r"^(?:adb: )?error:", re.M)
# Le numéro de série d'un émulateur local : `emulator-` et le port de sa
# console. Lu par fullmatch : un saut de ligne final ne passe pas.
_RE_SERIE_EMULATEUR = re.compile(r"emulator-\d+")
# Un AVD du banc : le préfixe, puis au moins un caractère d'un nom d'AVD.
# Un nom qui commencerait par « - » serait lu comme une option.
_RE_AVD_BANC = re.compile(re.escape(AVD_PREFIX) + r"[A-Za-z0-9._-]+")


def build_argv(root, bench):
    """L'argv de compile_and_run.sh, à lancer depuis `root` : `--bench`
    produit l'APK du banc (HTTP en clair toléré, autorités de
    l'utilisateur acceptées), sans lui la compilation ordinaire. Les deux
    installent par `install -r`. BenchError quand le script manque."""
    if not (Path(root) / SCRIPT).is_file():
        raise mb.BenchError(f"{SCRIPT} is missing under {root}")
    argv = ["bash", SCRIPT.as_posix()]
    if bench:
        argv.append("--bench")
    return argv


def build_env(serial, environ):
    """Une copie de `environ` avec CAP_TARGET = `serial`, pour que le script
    installe par `adb -s`, et ALL_ABIS=1, dont les émulateurs x86_64 ont
    besoin. `environ` reste intact."""
    env = dict(environ)
    env["CAP_TARGET"] = serial
    env["ALL_ABIS"] = "1"
    return env


def build_step(line):
    """(n, total) du marqueur d'étape de SCRIPT que porte `line`, ou None
    pour toute autre ligne. Les étapes de SCRIPT : 1 le bundle web, 2 la
    synchronisation Capacitor, 3 la compilation Gradle, 4 l'installation
    par adb."""
    trouve = _RE_ETAPE_SCRIPT.match(line)
    if not trouve:
        return None
    return int(trouve.group("n")), int(trouve.group("total"))


def install_outcome(code, output=""):
    """« ok », « incompatible_signature » ou « failed », d'après le code de
    sortie de compile_and_run.sh ou d'adb et leur texte.

    Le code INCOMPATIBLE ou le marqueur d'adb dans le texte disent une autre
    signature. Un adb ancien sort en 0 sur un échec : une ligne
    `Failure` fait aussi échouer un code nul."""
    output = output or ""
    if code == INCOMPATIBLE or MARQUEUR_INCOMPATIBLE in output:
        return "incompatible_signature"
    if code != 0 or re.search(r"^Failure\b", output, re.M):
        return "failed"
    return "ok"


def install_apk(serial, apk, adb="adb", run=None):
    """`adb -s serial install -r apk`, une seule fois ; rend (issue, sortie
    d'adb), l'issue comme install_outcome. Une autre signature n'appelle
    aucune autre commande."""
    code, sortie = mobile_adb.lancer(
        adb, ["-s", serial, "install", "-r", str(apk)], timeout=600, run=run
    )
    return install_outcome(code, sortie), sortie


def push_ca(serial, ca_crt, adb="adb", run=None):
    """Dépose le certificat de l'autorité dans le dossier Download de
    l'appareil, sous CA_REMOTE ; rend (succès, message).

    Seul un `.crt` part : un autre fichier, la clé privée comprise, est
    refusé avant toute commande. Un certificat absent rend CA_MISSING."""
    ca_crt = Path(ca_crt)
    if ca_crt.suffix != ".crt":
        return False, f"not a certificate: {ca_crt.name}"
    if not ca_crt.is_file():
        return False, CA_MISSING
    code, sortie = mobile_adb.lancer(
        adb, ["-s", serial, "push", str(ca_crt), CA_REMOTE], run=run
    )
    message = sortie.strip()
    return code == 0 and not _RE_ADB_ERREUR.search(message), message


def open_security_settings(serial, adb="adb", run=None):
    """Ouvre les Paramètres › Sécurité de l'appareil ; rend (succès,
    message). `am start` sort en 0 même quand l'activité manque : une
    ligne `Error` fait échouer."""
    code, sortie = mobile_adb.lancer(
        adb,
        [
            "-s",
            serial,
            "shell",
            "am",
            "start",
            "-a",
            "android.settings.SECURITY_SETTINGS",
        ],
        run=run,
    )
    message = sortie.strip()
    ok = code == 0 and not re.search(r"^Error", message, re.M | re.I)
    return ok, message


def ca_steps(sdk):
    """Les étapes de l'installation de l'autorité sur l'appareil, en clés
    de todo_i18n, dans l'ordre. Le chemin des Paramètres suit l'API :
    depuis Android 11, « Installer un certificat » ; avant, « Installer
    depuis la mémoire ». Une API inconnue prend le chemin récent. La
    dernière étape dit comment retirer l'autorité."""
    if sdk is not None and sdk < API_CA_SETTINGS:
        parametres = CA_STEP_SETTINGS_OLD
    else:
        parametres = CA_STEP_SETTINGS_11
    return [
        CA_STEP_FILE,
        CA_STEP_LOCK,
        parametres,
        CA_STEP_PICK,
        CA_STEP_CHECK,
        CA_STEP_REMOVE,
    ]


def sdk_int(serial, adb="adb", run=None):
    """L'API Android de l'appareil (`ro.build.version.sdk`), ou None."""
    code, sortie = mobile_adb.lancer(
        adb,
        ["-s", serial, "shell", "getprop", "ro.build.version.sdk"],
        run=run,
        erreurs=False,
    )
    texte = sortie.strip()
    if code != 0 or not texte.isdigit():
        return None
    return int(texte)


def push_prerequisites(sdk, package=mobile_adb.PAQUET_DEFAUT):
    """Les commandes adb (sans `-s`) qui permettent à l'application de
    recevoir une notification poussée : la permission POST_NOTIFICATIONS
    depuis l'API 33, et toujours la liste blanche de Doze, hors de
    laquelle un appareil en veille retarde la réception."""
    commandes = []
    if sdk is not None and sdk >= API_POST_NOTIFICATIONS:
        commandes.append(
            [
                "shell",
                "pm",
                "grant",
                package,
                "android.permission.POST_NOTIFICATIONS",
            ]
        )
    commandes.append(["shell", "dumpsys", "deviceidle", "whitelist", "+" + package])
    return commandes


def apply_prerequisites(
    serial, sdk, package=mobile_adb.PAQUET_DEFAUT, adb="adb", run=None
):
    """Lance chaque commande de push_prerequisites sur `serial` ; rend une
    liste de (commande, succès, sortie), dans l'ordre. `pm grant` ne dit
    rien quand il réussit : le code tranche, et une ligne d'exception ou
    d'erreur fait échouer."""
    resultats = []
    for args in push_prerequisites(sdk, package):
        code, sortie = mobile_adb.lancer(adb, ["-s", serial] + args, run=run)
        message = sortie.strip()
        ok = code == 0 and not re.search(r"exception|error", message, re.I)
        resultats.append((args, ok, message))
    return resultats


def can_reach(serial, lan_ip, port, adb="adb", run=None):
    """Vrai si l'appareil ouvre une connexion TCP vers `lan_ip:port`, faux
    si elle échoue, None quand rien n'est su : l'appareil n'a pas de `nc`
    utilisable, ou adb ne l'a pas joint.

    Le test part de l'appareil (`toybox nc -z`, 2 s) : il voit le pare-feu
    du poste et l'isolation des clients du point d'accès, que rien ne
    montre depuis le poste."""
    code, sortie = mobile_adb.lancer(
        adb,
        [
            "-s",
            serial,
            "shell",
            "toybox",
            "nc",
            "-z",
            "-w",
            "2",
            str(lan_ip),
            str(port),
        ],
        timeout=15,
        run=run,
    )
    if code == 0:
        return True
    if code in (124, 127):
        return None
    if _RE_SANS_NC.search(sortie) or _RE_ADB_ERREUR.search(sortie):
        return None
    return False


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


def webview_major(version):
    """Le numéro majeur d'une version de WebView (« 74.0.3729.185 » → 74),
    ou None."""
    if not version:
        return None
    trouve = re.match(r"\s*(\d+)(?:\.|$)", version)
    return int(trouve.group(1)) if trouve else None


def webview_version(serial, adb="adb", run=None):
    """La version de la WebView que l'appareil sert, ou None.

    `dumpsys webviewupdate` d'abord : il nomme le fournisseur courant, qui
    peut être Chrome ; un paquet WebView resté à la version de l'image
    système le contredirait. Ensuite les paquets de WEBVIEW_PACKAGES,
    dans l'ordre."""
    requetes = [["shell", "dumpsys", "webviewupdate"]]
    requetes += [["shell", "dumpsys", "package", paquet] for paquet in WEBVIEW_PACKAGES]
    for args in requetes:
        code, sortie = mobile_adb.lancer(
            adb, ["-s", serial] + args, run=run, erreurs=False
        )
        if code != 0:
            continue
        version = parse_webview_version(sortie)
        if version:
            return version
    return None


def webview_problem(major):
    """None quand la WebView atteint WEBVIEW_MIN_MAJOR ; sinon la clé qui
    dit pourquoi aucun scénario ne tourne sur cette cible. Une version
    inconnue ne passe pas."""
    if major is None:
        return WEBVIEW_UNKNOWN
    if major < mb.WEBVIEW_MIN_MAJOR:
        return WEBVIEW_TOO_OLD
    return None


def emulator_path(environ=None, home=None):
    """Le chemin de l'exécutable `emulator` du SDK Android, ou None.

    `emulator/emulator` sous $ANDROID_SDK_ROOT, $ANDROID_HOME, puis
    ~/Android/Sdk, l'emplacement par défaut d'Android Studio ; la première
    racine qui porte un exécutable l'emporte. Le PATH n'est pas lu : il
    mène souvent à l'ancien `tools/emulator`, qui ne lance pas les images
    récentes."""
    environ = os.environ if environ is None else environ
    home = Path.home() if home is None else Path(home)
    racines = [environ.get("ANDROID_SDK_ROOT"), environ.get("ANDROID_HOME")]
    racines.append(str(home / "Android" / "Sdk"))
    for racine in racines:
        if not racine:
            continue
        candidat = Path(racine) / "emulator" / "emulator"
        if candidat.is_file() and os.access(candidat, os.X_OK):
            return candidat
    return None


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


def _est_emulateur(serial):
    return isinstance(serial, str) and bool(_RE_SERIE_EMULATEUR.fullmatch(serial))


def avd_of(serial, adb="adb", run=None):
    """Le nom de l'AVD qui tourne sous `serial` (`adb emu avd name`,
    première ligne), ou None. Un numéro de série qui n'est pas celui d'un
    émulateur rend None sans commande ; la ligne « OK » de la console
    n'est pas un nom."""
    if not _est_emulateur(serial):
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
    if not _est_emulateur(serial):
        raise ValueError(f"not an emulator serial: {serial!r}")
    code, sortie = mobile_adb.lancer(adb, ["-s", serial, "emu", "kill"], run=run)
    message = sortie.strip()
    return code == 0 and not _RE_ADB_ERREUR.search(message), message


def emulator_states(avds, adb="adb", run=None):
    """L'état de chaque AVD de `avds` : un dict avd → (état, serial).

    « stopped » (serial None) quand aucun émulateur ne le fait tourner,
    « booting » tant qu'Android démarre, « ready » ensuite. Les émulateurs
    viennent de mobile_adb.devices, état `offline` compris : un émulateur
    qui démarre s'y montre ainsi avant de passer à `device`. Les autres
    appareils ne reçoivent aucune commande."""
    en_marche = {}
    for appareil in mobile_adb.devices(adb, run=run):
        if not _est_emulateur(appareil.serial):
            continue
        nom = avd_of(appareil.serial, adb=adb, run=run)
        if nom:
            en_marche[nom] = appareil.serial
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


#: Le checkout des tests quand state.json n'en nomme pas : le dépôt de
#: l'application, celui que lance aussi le menu de tests de TODO.
TESTS_CHECKOUT = mobile_uia.APP_MOBILE

#: Le dossier des captures de run.py, relatif au checkout des tests.
OUT_DIR = mobile_uia.RUN_PY.parent / "out"

#: La signification d'un run.py arrêté à son échéance ; les autres
#: viennent de mobile_uia.meaning.
TIMEOUT = "timeout"

#: Le pas, en secondes, auquel run_scenarios regarde l'échéance quand
#: run.py n'écrit rien.
_SONDE = 0.5

#: Le temps, en secondes, laissé à la sortie de run.py une fois qu'il a
#: rendu la main : un processus qu'il a lancé et qui garde le tube ouvert,
#: un serveur adb par exemple, ne retient pas l'issue jusqu'à l'échéance.
_VIDANGE = 2.0


@dataclasses.dataclass
class RunOutcome:
    """L'issue d'un run.py : son code de sortie (None à l'échéance), sa
    signification (mobile_uia.meaning ou TIMEOUT), les vérifications de
    son résumé et les captures qu'il a laissées."""

    code: int | None
    meaning: str
    results: list
    screenshots: list


def tests_checkout(root, state):
    """Le checkout qui porte `test-uiautomator/run.py` : `tests_checkout`
    de `state`, relatif à `root` quand il n'est pas absolu, sinon
    TESTS_CHECKOUT sous `root`."""
    nomme = state.get("tests_checkout")
    return Path(root) / (nomme or TESTS_CHECKOUT)


def scenario_available(checkout, name, python, run=None):
    """Vrai quand `run.py --list` du checkout nomme le scénario `name`.
    Faux, sans commande, quand run.py manque ; faux aussi quand il sort en
    erreur, bloque 60 s ou ne se lance pas."""
    run_py = Path(checkout) / mobile_uia.RUN_PY
    if not run_py.is_file():
        return False
    run = run or subprocess.run
    try:
        res = run(
            mobile_uia.argv(python, run_py, lister=True),
            cwd=str(checkout),
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (subprocess.TimeoutExpired, OSError):
        return False
    if res.returncode != 0:
        return False
    return name in mb.parse_scenario_list(res.stdout or "")


def run_env(p, environ=None):
    """L'environnement de run.py : une copie de `environ` (os.environ par
    défaut) sans aucune variable UIA_*, avec UIA_CONFIG sur le fichier du
    banc, SSL_CERT_FILE sur l'autorité du banc, que le client JSON-RPC de
    run.py accepte alors, et PYTHONUNBUFFERED, pour que chaque ligne
    arrive au fil du run. Une UIA_* héritée l'emporterait sur le fichier :
    c'est pourquoi elles partent toutes."""
    environ = os.environ if environ is None else environ
    env = {k: v for k, v in environ.items() if not k.startswith("UIA_")}
    env["UIA_CONFIG"] = str(p.uia_env)
    env["SSL_CERT_FILE"] = str(p.tls_ca / "ca.crt")
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _verifier_env(p):
    """BenchError quand `p.uia_env` est illisible ou qu'une de ses URL sort
    du banc décrit par state.json (adresse LAN et ports)."""
    valeurs, probleme = mb.load_env(p.uia_env)
    if probleme:
        raise mb.BenchError(probleme)
    etat, _probleme = mb.load_state(p.state)
    mauvaises = mb.check_uia_env(valeurs, etat.get("lan_ip"), etat["ports"])
    if mauvaises:
        raise mb.BenchError(
            f"{p.uia_env}: not pointing at the bench: {', '.join(mauvaises)}"
        )


def _lire(flux, file_):
    """Pousse chaque ligne de `flux` dans `file_`, puis None à sa fin."""
    try:
        for ligne in flux:
            file_.put(ligne)
    finally:
        file_.put(None)


def stop_group(processus, kill, grace):
    """SIGTERM au groupe de `processus`, puis SIGKILL s'il vit encore après
    `grace` secondes. Un pid ≤ 1 ne reçoit aucun signal : killpg y viserait
    le groupe de l'appelant ou init."""
    if processus.pid is None or processus.pid <= 1:
        return
    try:
        kill(processus.pid, signal.SIGTERM)
        try:
            processus.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            kill(processus.pid, signal.SIGKILL)
            processus.wait(timeout=grace + 5)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        pass


def run_scenarios(
    p,
    checkout,
    scenarios,
    serial,
    python,
    popen=subprocess.Popen,
    on_line=print,
    timeout=1800.0,
    clock=time.monotonic,
    *,
    environ=None,
    kill=os.killpg,
    grace=5.0,
    now=time.time,
):
    """Lance `run.py [scénarios] --serial serial` du `checkout` contre le
    banc et rend son RunOutcome.

    Avant tout lancement, `p.uia_env` doit ne viser que le banc (voir
    _verifier_env) et run.py exister : BenchError sinon, comme pour un
    interpréteur qui ne se lance pas. run.py part depuis
    `checkout`, dans sa propre session, avec run_env ; chaque ligne de sa
    sortie, erreurs comprises, va à `on_line` sans sa fin de ligne. Un fil
    lit la sortie : l'échéance se vérifie même quand run.py n'écrit rien.
    Passé `timeout` secondes de `clock`, son groupe reçoit SIGTERM puis,
    après `grace` secondes, SIGKILL (par `kill`, signature d'os.killpg), et
    l'issue vaut TIMEOUT. Une fois run.py sorti, sa sortie se lit jusqu'à
    sa fin, ou _VIDANGE secondes au plus. Les captures sont les `.png` du
    dossier OUT_DIR écrits depuis le lancement ; la seconde entamée
    compte, pour un système de fichiers qui tronque les dates à la
    seconde."""
    checkout = Path(checkout)
    run_py = checkout / mobile_uia.RUN_PY
    if not run_py.is_file():
        raise mb.BenchError(f"{mobile_uia.RUN_PY} is missing under {checkout}")
    _verifier_env(p)
    t0 = math.floor(now())
    try:
        processus = popen(
            mobile_uia.argv(python, run_py, scenarios, serial),
            cwd=str(checkout),
            env=run_env(p, environ),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
        )
    except OSError as e:
        raise mb.BenchError(f"cannot start {run_py}: {e}") from e
    file_ = queue.Queue()
    lecteur = threading.Thread(
        target=_lire, args=(processus.stdout, file_), daemon=True
    )
    lecteur.start()
    lignes = []
    fin = clock() + timeout
    lu = False
    sorti = None
    while True:
        try:
            ligne = file_.get(timeout=_SONDE)
        except queue.Empty:
            ligne = ""
        if ligne is None:
            lu = True
        elif ligne:
            ligne = ligne.rstrip("\n")
            lignes.append(ligne)
            on_line(ligne)
        if processus.poll() is not None:
            sorti = clock() if sorti is None else sorti
            if lu or clock() - sorti >= _VIDANGE:
                code, sens = processus.poll(), None
                break
        if clock() >= fin:
            stop_group(processus, kill, grace)
            code, sens = None, TIMEOUT
            break
    lecteur.join(timeout=1)
    texte = "\n".join(lignes)
    return RunOutcome(
        code=code,
        meaning=sens or mobile_uia.meaning(code),
        results=mb.parse_run_summary(texte),
        screenshots=mb.screenshots_since(checkout / OUT_DIR, t0),
    )


#: Les journaux de run que `p.runs` garde : les plus récents.
RUN_LOG_KEEP = 50

#: Le statut d'un CheckResult tel que le résumé d'un journal l'écrit.
_STATUTS_JOURNAL = {"ok": "OK", "fail": "FAIL", "skip": "SKIP"}


def open_run_log(p, scenarios, when):
    """Crée le journal d'un run des `scenarios` lancé à `when` dans
    `p.runs`, remis en 0700, sous le nom de mobile_bench.run_log_name.
    Le fichier naît en 0600 (O_EXCL) : un nom déjà pris passe au suffixe
    suivant, jamais à l'écrasement. Rend (chemin, fichier texte ouvert,
    écrit ligne à ligne)."""
    p.runs.mkdir(parents=True, exist_ok=True)
    os.chmod(p.runs, 0o700)
    for n in range(1, 1000):
        chemin = p.runs / mb.run_log_name(scenarios, when, n)
        try:
            fd = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        os.fchmod(fd, 0o600)
        return chemin, os.fdopen(fd, "w", encoding="utf-8", buffering=1)
    raise mb.BenchError(f"{p.runs}: no free name for this run's log")


def prune_run_logs(runs, keep=RUN_LOG_KEEP):
    """Supprime de `runs` les `*.log` au-delà des `keep` plus récents, par
    l'ordre de leurs noms (la date en tête) ; rend ceux qu'il a supprimés.
    Les autres fichiers restent ; un dossier absent ne supprime rien."""
    try:
        journaux = sorted(f for f in Path(runs).glob("*.log") if f.is_file())
    except OSError:
        return []
    anciens = journaux[: max(0, len(journaux) - keep)]
    for f in anciens:
        with contextlib.suppress(OSError):
            f.unlink()
    return anciens


def newest_run_log(runs):
    """Le `*.log` le plus récent de `runs`, fichier ordinaire seulement,
    par sa date de modification puis par son nom ; None quand il n'y en
    a aucun ou que le dossier ne se lit pas. Les autres fichiers ne
    comptent pas."""
    journaux = []
    try:
        for f in Path(runs).glob("*.log"):
            with contextlib.suppress(OSError):
                if f.is_file() and not f.is_symlink():
                    journaux.append((f.stat().st_mtime_ns, f.name, f))
    except OSError:
        return None
    return max(journaux)[2] if journaux else None


def run_log_summary(outcome, seconds, error=None, cancelled=False):
    """Les lignes du résumé qui clôt le journal d'un run : sa durée en
    `seconds`, son issue (code et signification du RunOutcome `outcome`,
    ou `error`, le message qui l'a interrompu), `cancelled` quand le banc
    l'a arrêté, puis chaque vérification avec son statut et son détail,
    leurs totaux et les captures. `outcome` vaut None quand le run n'a pas
    rendu d'issue."""
    lignes = ["== bench summary", f"duration: {max(0, int(seconds))} s"]
    if error is not None:
        lignes.append(f"exit: error: {error}")
    elif outcome.code is None:
        lignes.append(f"exit: {outcome.meaning} (no exit code)")
    else:
        lignes.append(f"exit: code {outcome.code} ({outcome.meaning})")
    if cancelled:
        lignes.append("cancelled: the bench stopped run.py")
    resultats = outcome.results if outcome else []
    if resultats:
        totaux = ", ".join(
            f"{sum(r.status == statut for r in resultats)} {etiquette}"
            for statut, etiquette in _STATUTS_JOURNAL.items()
        )
        lignes.append(f"checks: {totaux}")
    else:
        lignes.append("checks: none")
    for r in resultats:
        ligne = (
            f"  [{_STATUTS_JOURNAL.get(r.status, r.status)}] {r.scenario} › {r.check}"
        )
        detail = r.detail.splitlines() if r.detail else []
        if detail:
            ligne += f" — {detail[0]}"
        lignes.append(ligne)
        lignes.extend(f"      {suite}" for suite in detail[1:])
    captures = outcome.screenshots if outcome else []
    if captures:
        lignes.append("screenshots:")
        lignes.extend(f"  {c}" for c in captures)
    else:
        lignes.append("screenshots: none")
    return lignes


class RunLog:
    """Le journal d'un run.py sous `p.runs` : sa ligne de commande, chaque
    ligne de sa sortie au fil du run, puis le résumé de run_log_summary.

    Le fichier ne s'ouvre qu'au lancement (start) : un run refusé avant
    n'en laisse aucun, et `path` reste None. Chaque ligne écrite passe par
    `mask`, qui masque les secrets. Une écriture qui échoue (disque plein,
    dossier retiré) ferme le journal sans arrêter le run. `now` donne la
    date du nom, `clock` la durée."""

    def __init__(
        self,
        p,
        scenarios,
        mask=str,
        now=datetime.datetime.now,
        clock=time.monotonic,
        keep=RUN_LOG_KEEP,
    ):
        self.p = p
        self.scenarios = list(scenarios)
        self.mask = mask
        self.now = now
        self.clock = clock
        self.keep = keep
        self.path = None
        self._f = None
        self._debut = None

    def _ecrire(self, lignes):
        self._poser([self.mask(str(ligne)) for ligne in lignes])

    def _poser(self, lignes):
        """Écrit `lignes`, déjà masquées, au journal ouvert."""
        if self._f is None:
            return
        try:
            for ligne in lignes:
                self._f.write(ligne + "\n")
        except (OSError, ValueError):
            self._fermer()

    def _fermer(self):
        f, self._f = self._f, None
        if f is not None:
            with contextlib.suppress(OSError, ValueError):
                f.close()

    def start(self, argv):
        """Ouvre le journal, y écrit `argv`, puis retire les journaux en
        trop. Un dossier qui refuse le fichier laisse le run sans journal."""
        self._debut = self.clock()
        try:
            self.path, self._f = open_run_log(self.p, self.scenarios, self.now())
        except (OSError, mb.BenchError):
            return
        self._ecrire(["$ " + shlex.join(str(a) for a in argv)])
        prune_run_logs(self.p.runs, self.keep)

    def line(self, ligne):
        """Ajoute une ligne de la sortie de run.py ; rend la ligne
        masquée, que l'appelant reprend sans la masquer de nouveau."""
        masquee = self.mask(str(ligne))
        self._poser([masquee])
        return masquee

    def finish(self, outcome=None, error=None, cancelled=False):
        """Écrit le résumé (voir run_log_summary) et ferme le journal ;
        sans start, ne fait rien."""
        if self._f is None:
            return
        secondes = self.clock() - self._debut
        self._ecrire([""] + run_log_summary(outcome, secondes, error, cancelled))
        self._fermer()
