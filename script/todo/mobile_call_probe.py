#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les dépôts de l'application ERPLibre Home qui portent la sonde d'appel de
la phase 0, la commande qui en construit l'APK du banc avec la sonde, et
l'épreuve qui vérifie qu'un lancement du banc est ignoré.

Un dépôt porte la sonde quand il a ses deux moitiés, `src/call_probe/` (le
web, que vite.config.ts n'inclut que sous CALL_SPIKE=1) et
`android/app/src/callspike/` (le natif, que android/app/build.gradle
n'ajoute que sous la propriété callSpike). Les candidats sont le dépôt
principal, `mobile/erplibre_home_mobile` relatif à la racine ERPLibre, puis
les autres worktrees git de l'application, dans l'ordre de `git worktree
list --porcelain`.

L'épreuve arrête l'application (`am force-stop`), lance son activité avec
l'extra `spike_join`, celui qu'un lancement du banc porte, puis lit le
journal du téléphone. CallProbe.onIntent (android/app/src/callspike/)
n'en garde la valeur que dans une compilation débogable dont
l'interrupteur de la sonde est allumé ;
sinon il écrit une ligne `[spike] {"kind":"join_ignored","reason":…}`,
raison `not_debuggable` ou `probe_off`. Une valeur gardée, la page la lit
au démarrage : `boot_join` puis l'appel, ou `join_refused` sans source de
chat du banc. Sonde allumée, la création de l'activité écrit d'abord
`activity_create`, dans le même appel que `join_ignored` : la première
sans la seconde dit la valeur gardée, avant que la page ne démarre.
Chaque ligne `[spike]` porte `t`, l'heure du téléphone en millisecondes.
L'arrêt rend le démarrage toujours froid : la page lit la valeur gardée
dès ce lancement, là où une application déjà ouverte la garderait sans
rien écrire jusqu'au prochain démarrage de la page.

The same entry builds the real app with voice calls on instead, the
bench APK that m5 of long_test/mobile_bench_calls_spike.py measures with
`--app call`: its candidates are the checkouts whose vite.config.ts reads
CALL_VOICE (carries_voice), and its command runs compile_and_run.sh
`--bench` under CALL_VOICE=1.

Les fonctions travaillent sur des chaînes, sans I/O, sauf
`worktree_porcelain`, mince enveloppe autour de git, `read_text`, which
reads one file, et `check_launch`, qui passe par mobile_adb et son
exécuteur injectable ; le disque se lit par le prédicat `is_dir` que
reçoit `candidates`, ou par `carries`. Aucune phrase affichée :
mobile_menu traduit.
"""

import json
import os
import subprocess
import time
from dataclasses import dataclass

from script.todo import mobile_adb, mobile_build

#: Le dépôt principal de l'application, relatif à la racine ERPLibre : la
#: valeur par défaut de MOBILE_APP_DIR dans compile_and_run.sh.
APP_MOBILE = os.path.join("mobile", "erplibre_home_mobile")

#: Les deux moitiés de la sonde, relatives au dépôt de l'application.
PROBE_DIRS = (
    os.path.join("android", "app", "src", "callspike"),
    os.path.join("src", "call_probe"),
)

#: La compilation : l'APK du banc (HTTP en clair, autorités de
#: l'utilisateur) avec la sonde.
COMMAND = "./mobile/compile_and_run.sh --bench --call-probe"

#: The file of the app checkout that reads CALL_VOICE, and the name it
#: must carry: vite.config.ts turns voice calls on under CALL_VOICE=1.
VOICE_FILE = "vite.config.ts"
VOICE_SWITCH = "CALL_VOICE"

#: The build of the real app with voice calls on: the bench APK
#: (cleartext HTTP, user CAs) under CALL_VOICE=1, the APK that m5 of
#: long_test/mobile_bench_calls_spike.py measures with --app call.
VOICE_COMMAND = "CALL_VOICE=1 ./mobile/compile_and_run.sh --bench"


@dataclass(frozen=True)
class Checkout:
    """Un dépôt de l'application qui porte la sonde.

    `path` est la valeur de MOBILE_APP_DIR : APP_MOBILE pour le dépôt
    principal, le chemin absolu de git pour un worktree. `branch` est la
    branche sans `refs/heads/`, None sur une tête détachée ou hors git ;
    `head`, le commit, "" quand git ne l'a pas donné."""

    path: str
    branch: str | None
    head: str
    main: bool


def parse_worktrees(porcelain):
    """Les blocs de `git worktree list --porcelain`, dans leur ordre : un
    dict par worktree, clés `path`, `head`, `branch` (None sans ligne
    `branch`) et `bare`. Les lignes inconnues sont ignorées."""
    blocs = []
    courant = None
    for ligne in porcelain.splitlines():
        cle, _, valeur = ligne.partition(" ")
        if cle == "worktree":
            courant = {"path": valeur, "head": "", "branch": None, "bare": False}
            blocs.append(courant)
        elif courant is None:
            continue
        elif cle == "HEAD":
            courant["head"] = valeur
        elif cle == "branch":
            courant["branch"] = valeur.removeprefix("refs/heads/")
        elif cle == "bare":
            courant["bare"] = True
    return blocs


def carries_probe(path, is_dir):
    """Vrai quand le dépôt `path` porte les deux moitiés de la sonde."""
    return all(is_dir(os.path.join(path, d)) for d in PROBE_DIRS)


def carries_voice(path, read_text):
    """True when the checkout `path` reads CALL_VOICE: its VOICE_FILE,
    read by `read_text` (a path to its text, None when unreadable), names
    VOICE_SWITCH. A checkout that does not read it would build an APK
    without voice calls, with no error."""
    texte = read_text(os.path.join(path, VOICE_FILE))
    return texte is not None and VOICE_SWITCH in texte


def read_text(path):
    """The text of the file `path`, or None when it cannot be read."""
    try:
        with open(path, encoding="utf-8") as fichier:
            return fichier.read()
    except (OSError, UnicodeDecodeError):
        return None


def candidates(porcelain, root, is_dir, main_dir=APP_MOBILE, carries=None):
    """Les dépôts qui portent la sonde : le principal d'abord, puis les
    worktrees, en Checkout.

    `root` est la racine ERPLibre, absolue et sans lien symbolique pour
    se comparer aux chemins de git ; `main_dir`, le dépôt principal relatif
    à elle. La branche du dépôt principal vient du bloc de git qui porte son
    chemin ; à défaut, du premier bloc, le worktree principal de git. Sous
    Google Repo, `.git` est un lien vers `.repo/projects/…git`, et git
    nomme ce dossier-là à la place du dépôt : ce premier bloc n'est alors
    pas un autre dépôt, et ne devient pas un candidat. Un bloc `bare`, ou
    dont le dossier ne porte pas la sonde, est écarté ; `is_dir` reçoit des
    chemins sous `root` ou absolus. `carries`, a predicate on an absolute
    checkout path, replaces the probe test: carries_voice picks the
    checkouts that read CALL_VOICE."""
    if carries is None:

        def carries(chemin):
            return carries_probe(chemin, is_dir)

    blocs = parse_worktrees(porcelain)
    principal_abs = os.path.normpath(os.path.join(root, main_dir))
    principal = next(
        (b for b in blocs if os.path.normpath(b["path"]) == principal_abs),
        blocs[0] if blocs else None,
    )
    rendus = []
    if carries(principal_abs):
        rendus.append(
            Checkout(
                main_dir,
                principal["branch"] if principal else None,
                principal["head"] if principal else "",
                True,
            )
        )
    for bloc in blocs:
        if bloc is principal or bloc["bare"]:
            continue
        if carries(bloc["path"]):
            rendus.append(Checkout(bloc["path"], bloc["branch"], bloc["head"], False))
    return rendus


def build_command(app_dir, target, voice=False):
    """La ligne de commande de la compilation : MOBILE_APP_DIR=`app_dir`,
    sans dépôt ni racine du workspace dans l'APK (mobile_build.NONE), sur
    l'appareil `target` (une série adb, ou None pour laisser compile_and_run
    poser par `adb` sans série). With `voice`, the real app with voice
    calls on (VOICE_COMMAND) instead of the probe."""
    prefixe = mobile_build.env_prefix(mobile_build.NONE, target=target, app_dir=app_dir)
    return f"{prefixe}{VOICE_COMMAND if voice else COMMAND}"


def worktree_porcelain(app_path):
    """La sortie de `git worktree list --porcelain` dans `app_path`, ou ""
    quand git manque ou refuse : le dépôt principal reste alors le seul
    candidat."""
    try:
        fini = subprocess.run(
            ["git", "-C", str(app_path), "worktree", "list", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return fini.stdout if fini.returncode == 0 else ""


#: L'activité de lancement, relative au paquet comme dans le
#: AndroidManifest.xml de l'application : `rename_android.sh` renomme le
#: paquet Java avec l'applicationId, et la classe suit le paquet.
ACTIVITY = ".MainActivity"

#: L'extra du lancement que lit CallProbe.onIntent : l'id d'un canal.
JOIN_EXTRA = "spike_join"

#: Le canal par défaut de l'épreuve : la conversation directe du banc.
#: Une épreuve réussie n'en rejoint aucun.
DEFAULT_CHANNEL = "4"

#: Le délai de lecture du journal après le lancement, en secondes, et le
#: pas entre deux lectures.
WAIT_S = 10
POLL_S = 1.0

#: Les verdicts de launch_verdict ; NOT_STOPPED et NO_LOG, ceux de
#: check_launch quand l'application ne s'arrête pas, ou que le journal ne
#: peut ni se vider ni se dater.
IGNORED = "ignored"
ACCEPTED = "accepted"
REFUSED = "refused"
KEPT = "kept"
UNSEEN = "unseen"
NOT_STOPPED = "not_stopped"
NO_LOG = "no_log"

#: Les verdicts que la suite du journal peut encore préciser : check_launch
#: le relit tant qu'il en tient un.
_PENDING = (KEPT, UNSEEN)

#: Les événements de la page qui suivent un spike_join gardé : l'appel part.
_ACCEPTED_KINDS = ("boot_join", "join_start", "joined")

_MARQUE = "[spike]"


@dataclass(frozen=True)
class Verdict:
    """Ce que le journal dit d'un lancement : `kind` est un de IGNORED,
    ACCEPTED, REFUSED, KEPT, UNSEEN, NOT_STOPPED ou NO_LOG ; `detail`, la
    raison de `join_ignored` ou de `join_refused`, l'événement de la page
    pour ACCEPTED, le message d'adb pour NOT_STOPPED et NO_LOG, "" sinon."""

    kind: str
    detail: str = ""


def spike_event(line):
    """Le dict JSON qui suit `[spike]` dans une ligne du journal, ou None.

    La ligne vient du natif (étiquette SpikeCall) ou de la console de la
    page (Capacitor/Console), chacune avec son préfixe de logcat : seul
    l'objet qui suit la marque compte, et ce qui le suit est ignoré."""
    debut = line.find(_MARQUE)
    if debut < 0:
        return None
    accolade = line.find("{", debut + len(_MARQUE))
    if accolade < 0:
        return None
    try:
        objet, _ = json.JSONDecoder().raw_decode(line, accolade)
    except ValueError:
        return None
    return objet if isinstance(objet, dict) else None


def launch_verdict(lines, since_ms=None):
    """Le Verdict des lignes `lines` du journal : le premier événement
    décisif, dans leur ordre. `join_ignored` donne IGNORED, `join_refused`
    REFUSED, un de _ACCEPTED_KINDS ACCEPTED ; aucun, KEPT après un
    `activity_create`, UNSEEN sinon.

    `since_ms`, une heure du téléphone en millisecondes, écarte les
    événements dont `t` la précède, et ceux qui n'ont pas de `t` entier :
    un tampon que `logcat -c` n'a pas vidé garde ceux d'une épreuve
    antérieure. None les prend tous."""
    garde = False
    for ligne in lines:
        evenement = spike_event(ligne)
        if evenement is None:
            continue
        if since_ms is not None:
            heure = evenement.get("t")
            if type(heure) is not int or heure < since_ms:
                continue
        sorte = evenement.get("kind")
        if sorte == "join_ignored":
            return Verdict(IGNORED, str(evenement.get("reason", "")))
        if sorte == "join_refused":
            return Verdict(REFUSED, str(evenement.get("reason", "")))
        if sorte in _ACCEPTED_KINDS:
            return Verdict(ACCEPTED, sorte)
        if sorte == "activity_create":
            garde = True
    return Verdict(KEPT if garde else UNSEEN)


def valid_channel(text):
    """Vrai si `text` est un id de canal : des chiffres ASCII, pas 0."""
    return text.isascii() and text.isdigit() and int(text) > 0


def check_launch(
    serial,
    package,
    channel=DEFAULT_CHANNEL,
    adb="adb",
    run=None,
    dormir=None,
    horloge=None,
    delai=WAIT_S,
    pas=POLL_S,
):
    """Arrête l'application `package` sur `serial`, la lance avec
    spike_join=`channel` et lit le journal ; rend (lancée, message d'adb,
    Verdict).

    `am force-stop` vient d'abord : le lancement part d'un démarrage à
    froid, qui coupe un appel en cours. Un arrêt refusé ne lance rien :
    (False, message de l'arrêt, NOT_STOPPED). Le tampon du journal est
    vidé ensuite, pour qu'aucune ligne d'un lancement précédent ne décide.
    Quand `logcat -c` échoue, l'heure du téléphone lue avant le lancement
    filtre les lignes (launch_verdict, `since_ms`) ; sans elle non plus,
    rien n'est lancé : (False, message du vidage, NO_LOG). Le journal se
    relit tous les `pas` tant que le verdict reste KEPT ou UNSEEN, `delai`
    secondes au plus après le lancement, et le dernier lu est rendu. Un
    lancement refusé par adb rend (False, message, UNSEEN) sans lire le
    journal. `dormir` et `horloge` (défauts time.sleep et time.monotonic)
    servent les tests."""
    dormir = dormir or time.sleep
    horloge = horloge or time.monotonic
    depuis = None
    arretee, message_arret = mobile_adb.force_stop(serial, package, adb=adb, run=run)
    if not arretee:
        return False, message_arret, Verdict(NOT_STOPPED, message_arret)
    vide, message_vidage = mobile_adb.logcat_clear(serial, adb=adb, run=run)
    if not vide:
        depuis = mobile_adb.device_time_ms(serial, adb=adb, run=run)
        if depuis is None:
            return False, message_vidage, Verdict(NO_LOG, message_vidage)
    lancee, message = mobile_adb.am_start(
        serial,
        f"{package}/{ACTIVITY}",
        [(JOIN_EXTRA, channel)],
        adb=adb,
        run=run,
    )
    if not lancee:
        return False, message, Verdict(UNSEEN)
    fin = horloge() + delai
    while True:
        ok, texte = mobile_adb.logcat_dump(serial, adb=adb, run=run)
        verdict = (
            launch_verdict(texte.splitlines(), since_ms=depuis)
            if ok
            else Verdict(UNSEEN)
        )
        if verdict.kind not in _PENDING or horloge() >= fin:
            return True, message, verdict
        dormir(pas)
