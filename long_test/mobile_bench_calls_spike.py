#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La WebView d'un vrai téléphone porte-t-elle un appel digne d'un téléphone ?

Porte de la phase 0 des appels. Face à face : l'app de sonde du téléphone
(page /debug/call-spike, branche spike/mobile_calls de l'app), connectée en
`bench_phone`, et le pair web du banc (mobile_bench_callpeer, en
`bench_peer`), piloté par son API HTTP sur 127.0.0.1. Le script lit trois
sources :

- les stats WebRTC du pair (`stats`) : paquets audio reçus et niveau ;
- l'âge `now() - write_date` de la session d'appel de `bench_phone` sur la
  base du banc, par SELECT : le ping de l'app le remet à zéro ;
- les lignes `[spike] {...}` que l'app écrit dans logcat : `stats` toutes
  les 10 s (`in`, `inE`, `out`, `lost`), `ping`, `first_audio`,
  `activity_create`, `webview_pause`, `pip_action`…

Mesures (`--measure`, une par lancement ; « porte » : un échec sans
contournement arrête la phase 1) :

- m1 (porte) : 10 min en arrière-plan, écran éteint. Chaque fenêtre de
  10 s donne au pair au moins 400 paquets ; niveau du pair > 0,01 dans au
  moins 90 % des relevés ; `in` du téléphone croît d'au moins 47,5 par
  seconde (28 500 en 600 s) et `inE` croît ; l'utilisateur entend la
  tonalité aux minutes 1, 5 et 10 ; la session existe encore à la fin.
  Le même passage juge m2. Le passage mesuré est borné : 0 à 600 s pour
  le pair et la base, de la première ligne `stats` du téléphone à 600 s
  plus tard pour logcat ; la dernière réponse de l'utilisateur ne
  l'allonge pas.
- m2 : écart maximal entre deux `ping` <= 35 s, âge de la session <= 45 s
  à chaque relevé. Un échec allume le ping natif, ce n'est pas un refus.
- m3 (porte) : par route (écouteur, haut-parleur, filaire, Bluetooth),
  la tonalité sur cette route seule ; au moins 50 % des relevés du pair
  > 0,05 pendant la parole et au moins 90 % < 0,02 pendant le silence ;
  le type du périphérique de communication COURANT de `dumpsys audio`,
  comparé exactement (filaire : WIRED_HEADSET ou WIRED_HEADPHONES ;
  Bluetooth : BLUETOOTH_SCO ; un casque BLE n'est ni l'un ni l'autre).
  Sans cette ligne, la condition reste à vérifier à la main.
- m4 : deux passages de 60 s en arrière-plan, bascule « Pause WebView »
  ON puis OFF ; un passage cale sous 2 850 paquets.
- m5 : cinq démarrages à froid par `am start --es spike_join` ; médiane
  côté téléphone (`first_audio - activity_create`) et côté pair (premier
  paquet reçu après `am start` sur une connexion NOUVELLE, reconnue à son
  `id`, horloge de l'hôte : elle compte en plus le lancement du
  processus). Avant chaque `am start`, le pair ne doit plus avoir de
  connexion établie : l'ancienne, encore « connected » juste après la
  fermeture de l'app, fausserait la mesure ; après 20 s, refus. Cible
  < 4 s.
- m6 : appel vidéo du pair, PiP : la vidéo joue dans la fenêtre et
  l'action « Hang up » écrit `pip_action`.
- m7 (porte) : le pair appelle le téléphone, puis le téléphone appelle
  le pair, 20 s chacun : au moins 800 paquets reçus de chaque côté.

Au téléphone, le script ne fait que lire logcat, sauf `am start` (m5),
`pidof` (m5) et `dumpsys audio` (m3) ; jamais d'installation ni de
désinstallation. Il ne lit la base que par SELECT et n'écrit que dans
le fichier de `--report`, en ajout.

```
.venv.erplibre/bin/python long_test/mobile_bench_calls_spike.py \\
  --root <checkout du banc> --serial <série> --measure m1 \\
  --report tasks/mobile_calls_spike.md
```

Chaque texte affiché ou écrit au rapport passe par `t()` de
script/todo/todo_i18n.py, dans la langue de `EL_LANG` ; un gabarit se
traduit avant que `.format()` le remplisse. Restent les mêmes dans les
deux langues : les marques PASS, FAIL et info d'une condition, GATE,
STALL, les identifiants mN, les noms des routes (ceux des boutons de la
page) et les genres des lignes `[spike]`. Rien ne relit le rapport ; ces
jetons fixes le gardent lisible par grep quand des passages des deux
langues s'y suivent.

Code de sortie : 0 quand chaque condition jugée tient, 1 sur un échec,
2 sur un refus (banc arrêté, pair absent ou trop ancien pour donner l'`id`
de ses connexions, téléphone absent, ancienne connexion qui ne tombe pas
en m5).
"""

import argparse
import http.client
import json
import re
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    import termios
except ImportError:  # pas de terminal POSIX : rien à vider
    termios = None

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.todo import mobile_bench as mb  # noqa: E402
from script.todo import mobile_bench_server as srv  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

MESURES = ("m1", "m2", "m3", "m4", "m5", "m6", "m7")
PORTES = ("m1", "m3", "m7")

APP = "ca.erplibre.home"
ACTIVITE = f"{APP}/.MainActivity"
#: Les étiquettes logcat des lignes `[spike]` : la console de la WebView
#: (ConsoleLogChromeClient) et le Java de la sonde.
ETIQUETTES = ("Capacitor/Console", "SpikeCall")
PAIR = "gate"
TELEPHONE = mb.USERS[0]
PAIR_LOGIN = mb.USERS[1]

FENETRE = 10
M1_MINIMUM_FENETRE = 400
M1_NIVEAU = 0.01
M1_PART_NIVEAU = 0.9
#: 95 % de 50 paquets par seconde : 28 500 en 600 s.
M1_PAQUETS_PAR_SECONDE = 47.5
M1_QUESTIONS = (60, 300)
M2_ECART_PING = 35
M2_AGE = 45
M3_PAROLE = 0.05
M3_PART_PAROLE = 0.5
M3_SILENCE = 0.02
M3_PART_SILENCE = 0.9
M3_DUREE = 5
M4_DUREE = 60
M4_CALE = 2850
M5_ESSAIS = 5
M5_CIBLE = 4.0
#: Le temps laissé au pair pour lâcher la connexion de l'app fermée.
M5_LIBERATION = 20
M7_DUREE = 20
M7_MINIMUM = 800

#: Le retard toléré d'une ligne `stats` du téléphone sur son pas de 10 s.
STATS_JEU_MS = 1500

#: Les routes de m3 et les types, en minuscules sans `type_`, que le
#: périphérique de communication courant de `dumpsys audio` doit porter,
#: comparés exactement. Deux écritures selon la ligne : le nom
#: d'AudioDeviceInfo (`TYPE_WIRED_HEADSET`) ou celui d'AudioSystem
#: (`type:wired_headset`). `bt_sco`, `bt_sco_hs` et `bt_sco_carkit` sont
#: tous TYPE_BLUETOOTH_SCO ; `ble_headset` et `usb_headset` ne désignent
#: aucune route.
ROUTES = {
    "earpiece": ("earpiece", "builtin_earpiece"),
    "speaker": ("speaker", "builtin_speaker"),
    "wired": ("wired_headset", "wired_headphone", "wired_headphones"),
    "bluetooth": ("bluetooth_sco", "bt_sco", "bt_sco_hs", "bt_sco_carkit"),
}

_SPIKE = re.compile(r"\[spike\] (\{.*\})\s*$")
#: La ligne du périphérique de communication COURANT : celle
#: d'AudioDeviceBroker (« Active communication device: »), ou une ligne
#: « Communication device », `mCommunicationDevice`,
#: `getCommunicationDevice()`. Les lignes « Preferred » disent une demande,
#: pas l'état, et ne répondent pas.
_COMMUNICATION = re.compile(
    r"^\s*(?:active\s+communication\s+device|communication\s+device"
    r"|mCommunicationDevice|getCommunicationDevice\(\))\s*[:=]",
    re.IGNORECASE,
)
_TYPE = re.compile(r"\b(?:type[:=]\s*|TYPE_)([A-Za-z_]+)")


class Echec(Exception):
    """Le pair, le téléphone ou la base ne répond pas comme l'essai l'exige."""


class Refus(Exception):
    """L'essai ne peut pas commencer : banc, pair ou téléphone absent."""


# ─── Lecture pure ─────────────────────────────────────────────────────────


def parse_spike_line(ligne):
    """Le dict JSON d'une ligne logcat qui finit par `[spike] {...}`, ou
    None : autre ligne, ou JSON illisible ou qui n'est pas un objet."""
    trouve = _SPIKE.search(ligne or "")
    if not trouve:
        return None
    try:
        valeur = json.loads(trouve.group(1))
    except ValueError:
        return None
    return valeur if isinstance(valeur, dict) else None


def fenetres(releves, fenetre=FENETRE):
    """Les fenêtres complètes de `releves`, liste de `(t, paquets, niveau)`
    triée, `t` en secondes depuis le début : pour la fenêtre k,
    `[k*fenetre, (k+1)*fenetre)`, un dict `debut`, `delta` (paquets du
    premier échantillon à partir de la fin moins ceux du premier à partir
    du début) et `niveau` (le plus bas de la fenêtre, None quand elle n'a
    pas d'échantillon). Une fenêtre sans échantillon à son début ou après
    sa fin manque."""

    def premier(depuis):
        return next((r for r in releves if r[0] >= depuis), None)

    sortie = []
    k = 0
    while True:
        debut, fin = k * fenetre, (k + 1) * fenetre
        a, b = premier(debut), premier(fin)
        if a is None or b is None:
            return sortie
        niveaux = [r[2] for r in releves if debut <= r[0] < fin]
        sortie.append(
            {
                "debut": debut,
                "delta": b[1] - a[1],
                "niveau": min(niveaux) if niveaux else None,
            }
        )
        k += 1


def ecart_max(instants_ms):
    """Le plus grand écart, en secondes, entre deux instants consécutifs
    (millisecondes), ou None avec moins de deux instants."""
    tries = sorted(instants_ms)
    if len(tries) < 2:
        return None
    return max(b - a for a, b in zip(tries, tries[1:])) / 1000


def de_genre(evenements, genre, depuis=None):
    """Les lignes `[spike]` de `genre`, reçues (clé `hote`, horloge de
    l'hôte) à partir de `depuis` quand il est donné."""
    return [
        e
        for e in evenements
        if e.get("kind") == genre and (depuis is None or e.get("hote", 0) >= depuis)
    ]


def delta_telephone(evenements, depuis, duree):
    """(delta de `in`, secondes couvertes) entre la première ligne `stats`
    reçue à partir de `depuis` et la première qui la suit d'au moins
    `duree` secondes (horloge du téléphone, `t`, à 1,5 s près : une ligne
    part toutes les 10 s). None quand ces deux lignes n'existent pas."""
    lignes = de_genre(evenements, "stats", depuis)
    if not lignes:
        return None
    premiere = lignes[0]
    for ligne in lignes[1:]:
        if ligne["t"] - premiere["t"] >= duree * 1000 - 1500:
            return ligne["in"] - premiere["in"], (ligne["t"] - premiere["t"]) / 1000
    return None


def communication_device(texte):
    """(jeton du type, ligne) du périphérique de communication courant que
    nomme la sortie de `dumpsys audio` (voir _COMMUNICATION), le type en
    minuscules, sans `type_` ; (None, ligne) quand la ligne n'a pas de type
    (« None » : aucun) ; (None, None) sans ligne. La première ligne qui
    répond compte."""
    for ligne in (texte or "").splitlines():
        if not _COMMUNICATION.search(ligne):
            continue
        trouve = _TYPE.search(ligne)
        return (trouve.group(1).lower() if trouve else None), ligne.strip()
    return None, None


def route_correspond(route, jeton):
    """Vrai quand le type `jeton` de dumpsys est exactement l'un des types
    de la route `route`."""
    return jeton in ROUTES[route]


def passage(evenements, duree):
    """Les lignes `[spike]` du passage mesuré : de la première ligne
    `stats` à `duree` secondes plus tard, horloge du téléphone (`t`),
    bornes comprises, avec STATS_JEU_MS de jeu pour la dernière ligne ;
    [] sans ligne `stats`."""
    premiere = next((e for e in evenements if e.get("kind") == "stats"), None)
    if premiere is None:
        return []
    debut = premiere["t"]
    fin = debut + duree * 1000 + STATS_JEU_MS
    return [e for e in evenements if debut <= e.get("t", debut - 1) <= fin]


def part(valeurs, condition):
    """La part des `valeurs` qui tiennent `condition`, 0 sans valeur."""
    if not valeurs:
        return 0.0
    return sum(1 for v in valeurs if condition(v)) / len(valeurs)


def etablie(connexion):
    """Vrai quand l'état ICE d'une connexion du pair est établi."""
    return connexion.get("iceConnectionState") in ("connected", "completed")


def ids_connexions(connexions):
    """Les `id` des connexions du pair ; Refus quand une connexion n'en
    porte pas : le pair tourne avec un script qui ne les donne pas encore."""
    ids = {c.get("id") for c in connexions}
    if None in ids:
        raise Refus(
            t(
                "the bench web peer gives no connection id: stop it and start it"
                " again (TUI: s) so it loads the current script"
            )
        )
    return ids


def nouvelle_reception(connexions, connues):
    """La première connexion dont l'`id` n'est pas dans `connues`, établie,
    qui a reçu au moins un paquet audio ; ou None."""
    return next(
        (
            c
            for c in connexions
            if c.get("id") not in connues
            and etablie(c)
            and c.get("packetsReceived", 0) > 0
        ),
        None,
    )


# ─── Verdicts purs ────────────────────────────────────────────────────────
# Une condition est un tuple (nom, tenue, détail) ; `tenue` vaut None pour
# une valeur seulement relevée.


def verdict_m1(releves, evenements, entendu, session_finale, duree):
    """Les conditions de m1 sur un passage de `duree` secondes : `releves`
    du pair `(t, paquets, niveau)`, `evenements` les lignes `[spike]` reçues
    depuis le début, bornées ici au passage mesuré (voir `passage`),
    `entendu` {minute: bool} des réponses de l'utilisateur,
    `session_finale` l'âge de la session à la fin (None : disparue)."""
    evenements = passage(evenements, duree)
    conditions = []
    fen = fenetres(releves)
    attendues = int(duree // FENETRE)
    faibles = [f for f in fen if f["delta"] < M1_MINIMUM_FENETRE]
    conditions.append(
        (
            t("peer inbound >= {minimum} per {window} s window").format(
                minimum=M1_MINIMUM_FENETRE, window=FENETRE
            ),
            len(fen) >= attendues and not faibles,
            t("{count}/{expected} windows, min {lowest}, {below} below").format(
                count=len(fen),
                expected=attendues,
                lowest=min((f["delta"] for f in fen), default=0),
                below=len(faibles),
            ),
        )
    )
    niveaux = [r[2] for r in releves]
    part = sum(1 for n in niveaux if n > M1_NIVEAU) / len(niveaux) if niveaux else 0
    conditions.append(
        (
            t("peer audioLevel > {level} in >= {share:.0%} of samples").format(
                level=M1_NIVEAU, share=M1_PART_NIVEAU
            ),
            part >= M1_PART_NIVEAU,
            t("{share:.1%} of {count}").format(share=part, count=len(niveaux)),
        )
    )
    stats = de_genre(evenements, "stats")
    exige = M1_PAQUETS_PAR_SECONDE * duree
    croissance = t("phone in grows >= {required:g}").format(required=exige)
    if len(stats) >= 2:
        recus = stats[-1]["in"] - stats[0]["in"]
        energie = stats[-1]["inE"] - stats[0]["inE"]
        conditions.append((croissance, recus >= exige, f"+{recus}"))
        conditions.append((t("phone inE grows"), energie > 0, f"+{energie:.4f}"))
    else:
        conditions.append(
            (
                croissance,
                False,
                t("{count} stats lines").format(count=len(stats)),
            )
        )
    for minute, oui in sorted(entendu.items()):
        conditions.append(
            (
                t("tone heard at minute {minute:g}, screen off").format(minute=minute),
                oui,
                oui_non(oui),
            )
        )
    conditions.append(
        (
            t("phone rtc session exists at the end"),
            session_finale is not None,
            t("gone")
            if session_finale is None
            else t("age {seconds:.0f} s").format(seconds=session_finale),
        )
    )
    return conditions


def verdict_m2(evenements, ages, duree):
    """Les conditions de m2 sur un passage de `duree` secondes :
    `evenements` les lignes `[spike]` reçues depuis le début, bornées ici
    au passage mesuré (voir `passage`), `ages` la liste des âges relevés
    (None : session absente)."""
    pings = [e["t"] for e in de_genre(passage(evenements, duree), "ping")]
    ecart = ecart_max(pings)
    presents = [a for a in ages if a is not None]
    return [
        (
            t("max gap between pings <= {seconds} s").format(seconds=M2_ECART_PING),
            ecart is not None and ecart <= M2_ECART_PING,
            t("{count} pings, max gap {gap}").format(
                count=len(pings),
                gap=t("n/a") if ecart is None else f"{ecart:.1f} s",
            ),
        ),
        (
            t("rtc session age <= {seconds} s at every poll").format(seconds=M2_AGE),
            bool(ages) and len(presents) == len(ages) and max(presents) <= M2_AGE,
            t("{count} polls, {missing} missing, max {highest}").format(
                count=len(ages),
                missing=len(ages) - len(presents),
                highest=f"{max(presents):.0f} s" if presents else t("n/a"),
            ),
        ),
    ]


def verdict_m3_route(route, entendu, parole, silence, jeton):
    """Les conditions d'une route de m3 : `entendu` la réponse de
    l'utilisateur, `parole` et `silence` les niveaux du pair relevés
    pendant chaque phase, `jeton` le type du périphérique de communication
    courant. La parole tient quand au moins M3_PART_PAROLE des relevés
    dépassent M3_PAROLE, le silence quand au moins M3_PART_SILENCE restent
    sous M3_SILENCE ; aucun relevé, c'est 0 %. Sans type, la condition du
    périphérique est informative (None) : à vérifier à la main dans
    `dumpsys audio`."""
    parle = part(parole, lambda n: n > M3_PAROLE)
    tait = part(silence, lambda n: n < M3_SILENCE)
    return [
        (
            t("{route}: tone on this route only").format(route=route),
            entendu,
            oui_non(entendu),
        ),
        (
            t(
                "{route}: peer level > {level} in >= {share:.0%} of speech samples"
            ).format(route=route, level=M3_PAROLE, share=M3_PART_PAROLE),
            parle >= M3_PART_PAROLE,
            t("{share:.0%} of {count}").format(share=parle, count=len(parole)),
        ),
        (
            t(
                "{route}: peer level < {level} in >= {share:.0%} of silence samples"
            ).format(route=route, level=M3_SILENCE, share=M3_PART_SILENCE),
            tait >= M3_PART_SILENCE,
            t("{share:.0%} of {count}").format(share=tait, count=len(silence)),
        ),
        (
            t("{route}: dumpsys current communication device").format(route=route),
            route_correspond(route, jeton) if jeton else None,
            jeton or t("no current device type: check dumpsys audio by hand"),
        ),
    ]


def verdict_m4(delta_on, delta_off):
    """m4 : un passage cale sous M4_CALE paquets en M4_DUREE s. Le passage
    OFF est le défaut de l'app : sa calée est un échec de m1 ; le passage
    ON est seulement relevé."""
    return [
        (
            t("switch ON (WebView paused): {packets}+ packets in {seconds} s").format(
                packets=M4_CALE, seconds=M4_DUREE
            ),
            None,
            f"+{delta_on}" + (" STALL" if delta_on < M4_CALE else ""),
        ),
        (
            t("switch OFF (app default): {packets}+ packets in {seconds} s").format(
                packets=M4_CALE, seconds=M4_DUREE
            ),
            delta_off >= M4_CALE,
            f"+{delta_off}"
            + (" STALL " + t("(counts as M1)") if delta_off < M4_CALE else ""),
        ),
    ]


def verdict_m5(essais):
    """m5 : `essais` liste de (secondes côté téléphone ou None, secondes
    côté pair ou None). Médianes relevées, cible M5_CIBLE."""
    conditions = []
    for gabarit, rang in (
        (t("phone first_audio - activity_create < {target:g} s"), 0),
        (t("peer first packet - am start < {target:g} s"), 1),
    ):
        nom = gabarit.format(target=M5_CIBLE)
        valeurs = [e[rang] for e in essais if e[rang] is not None]
        if valeurs:
            mediane = statistics.median(valeurs)
            detail = t("median {median:.2f} s over {count}/{runs}: {values}").format(
                median=mediane,
                count=len(valeurs),
                runs=len(essais),
                values=", ".join(f"{v:.2f}" for v in valeurs),
            )
            conditions.append((nom, mediane < M5_CIBLE, detail))
        else:
            conditions.append((nom, False, t("no run measured")))
    return conditions


def verdict_m7(sens, delta_pair, delta_tel):
    """Les conditions d'un sens de m7 : `sens` le libellé du sens, déjà
    traduit, `delta_tel` (delta, secondes) ou None quand les lignes
    `stats` manquent."""
    return [
        (
            t("{direction}: peer inbound >= {minimum} in {seconds} s").format(
                direction=sens, minimum=M7_MINIMUM, seconds=M7_DUREE
            ),
            delta_pair >= M7_MINIMUM,
            f"+{delta_pair}",
        ),
        (
            t("{direction}: phone in >= {minimum} in {seconds} s").format(
                direction=sens, minimum=M7_MINIMUM, seconds=M7_DUREE
            ),
            delta_tel is not None and delta_tel[0] >= M7_MINIMUM,
            t("no stats lines")
            if delta_tel is None
            else t("+{packets} over {seconds:.0f} s").format(
                packets=delta_tel[0], seconds=delta_tel[1]
            ),
        ),
    ]


def oui_non(valeur):
    """« yes » ou « no » traduit, selon la vérité de `valeur`."""
    return t("yes") if valeur else t("no")


def tenu(conditions):
    """Vrai quand aucune condition jugée n'échoue."""
    return all(ok is not False for _n, ok, _d in conditions)


# ─── Le pair, logcat, la base ─────────────────────────────────────────────


class Pair:
    """Le pair web PAIR, par l'API HTTP du pair du banc (`url`, `jeton`)."""

    def __init__(self, url, jeton, nom=PAIR, timeout=90.0):
        self.url = url.rstrip("/")
        self.jeton = jeton
        self.nom = nom
        self.timeout = timeout
        self._ouvreur = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def run(self, commande, **args):
        requete = urllib.request.Request(
            f"{self.url}/peer/{self.nom}/{commande}",
            data=json.dumps(args).encode(),
            headers={
                "Authorization": f"Bearer {self.jeton}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with self._ouvreur.open(requete, timeout=self.timeout) as reponse:
                return json.load(reponse)
        except urllib.error.HTTPError as e:
            corps = e.read().decode(errors="replace").strip()
            raise Echec(
                t("peer {command}: HTTP {code} {body}").format(
                    command=commande, code=e.code, body=corps
                )
            ) from e
        except (OSError, http.client.HTTPException, ValueError) as e:
            raise Echec(
                t("peer {command}: {error}").format(command=commande, error=e)
            ) from e

    def connexions(self):
        """Les connexions encore ouvertes du pair, une par dict : `id`,
        `iceConnectionState`, `packetsReceived`, `audioLevel`…"""
        return self.run("stats")["connections"]

    def audio(self):
        """(paquets reçus, niveau le plus haut, au moins une connexion
        établie), sur les connexions établies du pair."""
        etablies = [c for c in self.connexions() if etablie(c)]
        return (
            sum(c.get("packetsReceived", 0) for c in etablies),
            max((c.get("audioLevel", 0) for c in etablies), default=0.0),
            bool(etablies),
        )


class Logcat:
    """Les lignes `[spike]` du téléphone `serial`, lues de `adb logcat`
    depuis le lancement ; chaque dict reçoit `hote`, l'instant de
    réception (time.monotonic)."""

    def __init__(self, serial, popen=subprocess.Popen, clock=time.monotonic):
        self.serial = serial
        self._popen = popen
        self._clock = clock
        self._verrou = threading.Lock()
        self._lignes = []
        self._processus = None

    def argv(self):
        return [
            "adb",
            "-s",
            self.serial,
            "logcat",
            "-v",
            "epoch",
            "-T",
            "1",
            "-s",
            *(f"{e}:V" for e in ETIQUETTES),
        ]

    def start(self):
        self._processus = self._popen(
            self.argv(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
        )
        threading.Thread(target=self._lire, daemon=True).start()

    def _lire(self):
        for ligne in self._processus.stdout:
            valeur = parse_spike_line(ligne)
            if valeur is not None:
                valeur["hote"] = self._clock()
                with self._verrou:
                    self._lignes.append(valeur)

    def evenements(self, depuis=None):
        with self._verrou:
            return [e for e in self._lignes if depuis is None or e["hote"] >= depuis]

    def stop(self):
        if self._processus is not None and self._processus.poll() is None:
            self._processus.terminate()


def age_session(canal, run=subprocess.run):
    """`now() - write_date` en secondes de la session d'appel de TELEPHONE
    dans `canal`, ou None quand elle n'existe pas. Odoo écrit write_date
    en UTC sans fuseau."""
    sortie = srv.psql(
        "SELECT EXTRACT(EPOCH FROM (now() AT TIME ZONE 'UTC') - s.write_date)"
        " FROM discuss_channel_rtc_session s"
        " JOIN discuss_channel_member m ON m.id = s.channel_member_id"
        " JOIN res_users u ON u.partner_id = m.partner_id"
        " WHERE s.channel_id = :'canal' AND u.login = :'login'"
        " ORDER BY s.write_date DESC LIMIT 1",
        db=mb.DB,
        run=run,
        variables={"canal": canal, "login": TELEPHONE},
    )
    return float(sortie) if sortie else None


def conversation_directe(run=subprocess.run):
    """L'id de la conversation directe TELEPHONE–PAIR_LOGIN, ou None."""
    sortie = srv.psql(
        "SELECT m.channel_id FROM discuss_channel_member m"
        " JOIN discuss_channel c ON c.id = m.channel_id AND c.channel_type = 'chat'"
        " JOIN res_users u ON u.partner_id = m.partner_id"
        " GROUP BY m.channel_id"
        " HAVING array_agg(u.login::text ORDER BY u.login)"
        " = string_to_array(:'paire', ',')"
        " ORDER BY m.channel_id LIMIT 1",
        db=mb.DB,
        run=run,
        variables={"paire": ",".join(sorted((TELEPHONE, PAIR_LOGIN)))},
    )
    return int(sortie) if sortie else None


def adb_connecte(serial, run=subprocess.run):
    """Vrai quand `adb devices` liste `serial` à l'état `device`."""
    try:
        sortie = run(["adb", "devices"], capture_output=True, text=True, check=False)
    except OSError:
        return False
    return any(
        ligne.split()[:2] == [serial, "device"]
        for ligne in (sortie.stdout or "").splitlines()
    )


# ─── Le déroulé, avec l'utilisateur ───────────────────────────────────────


def vider_entree(flux=None):
    """Jette ce que le terminal de `flux` (défaut : sys.stdin) a reçu sans
    qu'on le lise encore, ligne entamée comprise : une touche frappée
    pendant une attente répondrait sinon à la question suivante. Sans effet
    quand `flux` n'est pas un terminal, sans termios, ou sur une erreur."""
    flux = sys.stdin if flux is None else flux
    if termios is None:
        return
    try:
        if flux.isatty():
            termios.tcflush(flux, termios.TCIFLUSH)
    except (termios.error, OSError, ValueError, AttributeError):
        pass


class Essai:
    """Ce que partagent les mesures : le pair, logcat, le canal, la base,
    l'invite à l'utilisateur et la sortie (gardée pour --report). `ask`
    pose une invite et rend la réponse ; `vider` jette l'entrée en attente
    juste avant chaque invite."""

    def __init__(
        self,
        pair,
        logcat,
        canal,
        serial,
        *,
        run=subprocess.run,
        ask=input,
        vider=vider_entree,
        sleep=time.sleep,
        clock=time.monotonic,
    ):
        self.pair = pair
        self.logcat = logcat
        self.canal = canal
        self.serial = serial
        self.run = run
        self._ask = ask
        self._vider = vider
        self.sleep = sleep
        self.clock = clock
        self.lignes = []

    def dire(self, texte=""):
        print(texte, flush=True)
        self.lignes.append(texte)

    def signaler(self, texte):
        """Une ligne à l'écran seulement, hors du rapport."""
        print(texte, flush=True)

    def demander(self, invite):
        """La réponse à `invite`, l'entrée frappée avant elle jetée."""
        self._vider()
        return self._ask(invite)

    def faire(self, texte):
        """Une consigne à l'utilisateur, `texte` déjà traduit ; rend quand
        il appuie sur Entrée."""
        self.demander(f"\a>>> {texte}\n    {t('[Enter]')} ")

    def oui(self, question):
        """Vrai sur y/yes/o/oui, faux sur n/no/non, dans les deux langues ;
        l'invite montre [y/n] ou [o/n] selon la langue. Toute autre réponse
        affiche un rappel sur sa propre ligne et repose la question.
        `question` arrive déjà traduite."""
        while True:
            reponse = self.demander(f"\a??? {question} {t('[y/n]')} ").strip().lower()
            if reponse in ("y", "o", "yes", "oui"):
                return True
            if reponse in ("n", "no", "non"):
                return False
            self.signaler("    " + t("answer y or n"))

    def patienter(self, secondes, jusqu_a):
        """Dort `secondes` après avoir annoncé l'attente, `jusqu_a` déjà
        traduit : ce qui est frappé pendant ce temps sera jeté à l'invite
        suivante."""
        self.signaler(
            t(
                "waiting until {until} (about {seconds:.0f} s); typing now is ignored"
            ).format(until=jusqu_a, seconds=secondes)
        )
        self.sleep(secondes)

    def attendre(self, quoi, condition, delai, pas=0.5):
        """La première valeur vraie de `condition()`, relue tous les `pas`
        secondes ; Echec après `delai` secondes, `quoi` (déjà traduit) en
        tête du message."""
        limite = self.clock() + delai
        while True:
            valeur = condition()
            if valeur:
                return valeur
            if self.clock() > limite:
                raise Echec(
                    t("{what}: not within {seconds:g} s").format(
                        what=quoi, seconds=delai
                    )
                )
            self.sleep(pas)

    def adb(self, *args):
        return self.run(
            ["adb", "-s", self.serial, *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def preparer(self):
        self.pair.run("login", user=PAIR_LOGIN)
        self.pair.run("open", channel_id=self.canal)

    def connecte(self):
        paquets, _niveau, etablie = self.pair.audio()
        return etablie and paquets > 0

    def appel_du_telephone(self):
        self.faire(
            t(
                "On the phone, page /debug/call-spike: account {account},"
                " channel id {channel}, then press Call"
            ).format(account=TELEPHONE, channel=self.canal)
        )
        self.attendre(
            t("peer rings"),
            lambda: self.canal in self.pair.run("state")["ringing"],
            120,
        )
        self.pair.run("accept")
        self.attendre(t("call connected with audio at the peer"), self.connecte, 30)
        self.dire(t("call connected (phone -> peer)"))

    def appel_du_pair(self, genre="voice"):
        self.pair.run("call", channel_id=self.canal, kind=genre)
        self.faire(t("The phone rings: press « Answer last invite » on the page"))
        self.attendre(t("call connected with audio at the peer"), self.connecte, 60)
        self.dire(t("call connected (peer -> phone, {kind})").format(kind=genre))

    def raccrocher(self):
        self.pair.run("hangup")
        self.faire(t("Press « Hang up » on the page (if the call is still shown)"))


class Echantillonneur(threading.Thread):
    """Relève `pair.audio()` toutes les `pas` secondes et l'âge de la
    session toutes les FENETRE secondes, de 0 à `duree` compris."""

    def __init__(self, essai, duree, pas=1.0):
        super().__init__(daemon=True)
        self.essai = essai
        self.duree = duree
        self.pas = pas
        self.debut = None
        self.releves = []
        self.ages = []
        self.erreur = None

    def run(self):
        e = self.essai
        self.debut = e.clock()
        prochain_age = 0.0
        try:
            while True:
                instant = e.clock() - self.debut
                paquets, niveau, _etablie = e.pair.audio()
                self.releves.append((instant, paquets, niveau))
                if instant >= prochain_age:
                    self.ages.append((instant, age_session(e.canal, e.run)))
                    prochain_age += FENETRE
                if instant >= self.duree:
                    return
                e.sleep(min(self.pas, self.duree - instant))
        except (Echec, mb.BenchError) as erreur:
            self.erreur = erreur


def tableau(essai, ech, evenements):
    """Le tableau par fenêtre : paquets du pair, niveau le plus bas, âge
    de la session, genres des lignes `[spike]` reçues."""
    essai.dire(
        f"{t('t (s)'):>6} {t('peer +pkts'):>10} {t('min level'):>9}"
        f" {t('age (s)'):>7}  {t('phone [spike]')}"
    )
    for f in fenetres(ech.releves):
        debut, fin = f["debut"], f["debut"] + FENETRE
        ages = [a for instant, a in ech.ages if debut <= instant < fin]
        age = "-" if not ages else (t("gone") if ages[0] is None else f"{ages[0]:.0f}")
        resume = " ".join(
            e["kind"] + (f"(in={e.get('in')})" if e["kind"] == "stats" else "")
            for e in evenements
            if debut <= e["hote"] - ech.debut < fin
        )
        niveau = "-" if f["niveau"] is None else f"{f['niveau']:.3f}"
        essai.dire(f"{debut:>6} {f['delta']:>10} {niveau:>9} {age:>7}  {resume}")


def ecouter(essai, debut, duree):
    """{minute: bool} : la question de la tonalité, posée aux instants
    M1_QUESTIONS inférieurs à `duree` puis à `duree`, en secondes depuis
    `debut` (horloge de l'essai). Un instant déjà passé est posé sans
    attendre."""
    entendu = {}
    for instant in [q for q in M1_QUESTIONS if q < duree] + [duree]:
        reste = instant - (essai.clock() - debut)
        if reste > 0:
            essai.patienter(reste, t("minute {minute:g}").format(minute=instant / 60))
        entendu[instant / 60] = essai.oui(
            t(
                "minute {minute:g}: screen still off, do you hear the 440 Hz tone?"
            ).format(minute=instant / 60)
        )
    return entendu


def mesure_m1(essai, duree):
    """m1 et m2 sur un même passage de `duree` secondes."""
    essai.preparer()
    essai.appel_du_telephone()
    essai.faire(
        t(
            "Keep a sound source playing next to the phone, press Home, then the"
            " power button (screen off). Enter starts the measure"
        )
    )
    ech = Echantillonneur(essai, duree)
    ech.start()
    while ech.debut is None:
        essai.sleep(0.05)
    entendu = ecouter(essai, ech.debut, duree)
    ech.join()
    if ech.erreur is not None:
        raise Echec(t("sampling stopped: {error}").format(error=ech.erreur))
    evenements = essai.logcat.evenements(ech.debut)
    tableau(essai, ech, passage(evenements, duree))
    # Le dernier âge relevé, à `duree` : la fin du passage, pas l'instant
    # de la dernière réponse de l'utilisateur.
    finale = ech.ages[-1][1] if ech.ages else None
    conditions = verdict_m1(ech.releves, evenements, entendu, finale, duree)
    conditions += verdict_m2(evenements, [a for _t, a in ech.ages], duree)
    essai.raccrocher()
    return conditions


def mesure_m3(essai):
    essai.preparer()
    essai.appel_du_telephone()
    conditions = []
    for route in ROUTES:
        if not essai.oui(
            t("Do you own / want to test the {route} route?").format(route=route)
        ):
            continue
        essai.faire(t("Press the {route} button on the page").format(route=route))
        jeton, ligne = communication_device(
            essai.adb("shell", "dumpsys", "audio").stdout
        )
        essai.dire(
            t("{route}: dumpsys says {line}").format(
                route=route, line=ligne or t("nothing about communication")
            )
        )
        entendu = essai.oui(
            t("Do you hear the tone on the {route} only?").format(route=route)
        )
        essai.faire(
            t(
                "Hold the phone 2 m away (wired: cover the built-in mic); speak into"
                " the {route} microphone for {seconds} s after Enter"
            ).format(route=route, seconds=M3_DUREE)
        )
        parole = releve_niveaux(essai, M3_DUREE)
        essai.faire(
            t("Now stay silent for {seconds} s after Enter").format(seconds=M3_DUREE)
        )
        silence = releve_niveaux(essai, M3_DUREE)
        resultat = verdict_m3_route(route, entendu, parole, silence, jeton)
        conditions += resultat
        if route == "bluetooth" and not tenu(resultat):
            essai.dire(
                t(
                    "bluetooth failed: grant BLUETOOTH_CONNECT by hand"
                    " (Settings > Apps > permissions) and run m3 again"
                )
            )
    essai.raccrocher()
    return conditions


def releve_niveaux(essai, duree, pas=0.25):
    niveaux = []
    limite = essai.clock() + duree
    while essai.clock() < limite:
        niveaux.append(essai.pair.audio()[1])
        essai.sleep(pas)
    return niveaux


def passage_arriere_plan(essai, consigne):
    essai.faire(consigne)
    debut = essai.clock()
    avant = essai.pair.audio()[0]
    essai.patienter(
        M4_DUREE, t("the end of the {seconds} s run").format(seconds=M4_DUREE)
    )
    return essai.pair.audio()[0] - avant, debut


def mesure_m4(essai):
    essai.preparer()
    essai.appel_du_telephone()
    on, debut_on = passage_arriere_plan(
        essai,
        t(
            "Set « Pause WebView: on », press Home then the power button;"
            " Enter starts {seconds} s"
        ).format(seconds=M4_DUREE),
    )
    pauses = de_genre(essai.logcat.evenements(debut_on), "webview_pause")
    essai.dire(
        t("ON run: +{packets} packets, webview_pause logged: {logged}").format(
            packets=on, logged=oui_non(pauses)
        )
    )
    off, _debut = passage_arriere_plan(
        essai,
        t(
            "Wake the phone, back to the page, set « Pause WebView: off »,"
            " press Home then the power button; Enter starts {seconds} s"
        ).format(seconds=M4_DUREE),
    )
    essai.dire(t("OFF run: +{packets} packets").format(packets=off))
    conditions = verdict_m4(on, off)
    essai.raccrocher()
    return conditions


def liberer(essai, delai=M5_LIBERATION):
    """Attend, `delai` secondes au plus, que le pair n'ait plus aucune
    connexion établie ; Refus sinon. Rend les `id` de ses connexions."""
    try:
        essai.attendre(
            t("peer drops the closed app's connection"),
            lambda: not any(etablie(c) for c in essai.pair.connexions()),
            delai,
        )
    except Echec as e:
        raise Refus(
            t(
                "the peer still holds a connected connection {seconds:g} s after"
                " the app was closed: a cold start measured now would count its"
                " packets; hang up on the peer, wait, and run m5 again"
            ).format(seconds=delai)
        ) from e
    return ids_connexions(essai.pair.connexions())


def mesure_m5(essai):
    essai.preparer()
    essai.pair.run("call", channel_id=essai.canal, kind="voice")
    essais = []
    for n in range(1, M5_ESSAIS + 1):
        for _ in range(3):
            essai.faire(
                t("Run {run}/{runs}: swipe the app away from Recents").format(
                    run=n, runs=M5_ESSAIS
                )
            )
            if essai.adb("shell", "pidof", APP).returncode != 0:
                break
            essai.dire(t("the app still runs"))
        else:
            raise Echec(t("the app process is still alive"))
        connues = liberer(essai)
        t0 = essai.clock()
        essai.adb(
            "shell",
            "am",
            "start",
            "-n",
            ACTIVITE,
            "--es",
            "spike_join",
            str(essai.canal),
        )
        try:
            essai.attendre(
                t("peer audio on a new connection after start"),
                lambda: nouvelle_reception(essai.pair.connexions(), connues),
                30,
                0.2,
            )
            cote_pair = essai.clock() - t0
        except Echec:
            cote_pair = None
        try:
            essai.attendre(
                "first_audio",
                lambda: de_genre(essai.logcat.evenements(t0), "first_audio"),
                30,
            )
            creations = de_genre(essai.logcat.evenements(t0), "activity_create")
            premier = de_genre(essai.logcat.evenements(t0), "first_audio")[0]
            cote_tel = (premier["t"] - creations[0]["t"]) / 1000 if creations else None
        except Echec:
            cote_tel = None
        essai.dire(
            t("run {run}: phone {phone}, peer {peer}").format(
                run=n,
                phone=t("n/a") if cote_tel is None else f"{cote_tel:.2f} s",
                peer=t("n/a") if cote_pair is None else f"{cote_pair:.2f} s",
            )
        )
        essais.append((cote_tel, cote_pair))
        essai.sleep(5)
    essai.raccrocher()
    return verdict_m5(essais)


def mesure_m6(essai):
    essai.preparer()
    essai.appel_du_pair("video")
    t0 = essai.clock()
    essai.faire(t("Press PiP on the page"))
    joue = essai.oui(t("Does the peer's video keep playing in the PiP window?"))
    essai.faire(t("Tap « Hang up » in the PiP window"))
    try:
        essai.attendre(
            "pip_action",
            lambda: de_genre(essai.logcat.evenements(t0), "pip_action"),
            60,
        )
        action = True
    except Echec:
        action = False
    essai.pair.run("hangup")
    return [
        (t("PiP: video keeps playing"), None, oui_non(joue)),
        (t("PiP: « Hang up » logs pip_action"), None, oui_non(action)),
    ]


def sens_m7(essai, sens):
    debut = essai.clock()
    avant = essai.pair.audio()[0]
    essai.patienter(
        M7_DUREE, t("the end of the {seconds} s run").format(seconds=M7_DUREE)
    )
    delta_pair = essai.pair.audio()[0] - avant
    try:
        delta_tel = essai.attendre(
            t("phone stats lines"),
            lambda: delta_telephone(essai.logcat.evenements(), debut, M7_DUREE),
            20,
        )
    except Echec:
        delta_tel = None
    return verdict_m7(sens, delta_pair, delta_tel)


def mesure_m7(essai):
    essai.preparer()
    essai.appel_du_pair("voice")
    conditions = sens_m7(essai, t("peer calls phone"))
    essai.raccrocher()
    essai.sleep(5)
    essai.appel_du_telephone()
    conditions += sens_m7(essai, t("phone calls peer"))
    essai.raccrocher()
    return conditions


def jouer(essai, mesure, minutes):
    if mesure in ("m1", "m2"):
        return mesure_m1(essai, int(minutes * 60))
    return {
        "m3": mesure_m3,
        "m4": mesure_m4,
        "m5": mesure_m5,
        "m6": mesure_m6,
        "m7": mesure_m7,
    }[mesure](essai)


def ouvrir(args, run=subprocess.run):
    """(pair, canal) prêts, ou Refus qui dit quoi démarrer."""
    p = mb.paths(args.root.resolve())
    etat, _probleme = mb.load_state(p.state)
    base = f"http://127.0.0.1:{etat['ports']['odoo']}"
    if not srv.health_odoo(base):
        raise Refus(
            t("the bench Odoo does not answer on {url}: s starts it").format(url=base)
        )
    secrets, probleme = mb.load_env(p.env)
    if probleme:
        raise Refus(probleme)
    jeton = secrets.get("BENCH_CALLPEER_TOKEN")
    url = srv.callpeer_url(p)
    if not jeton or not url or not srv.health_callpeer(url):
        raise Refus(t("the bench web peer is not running: s starts it"))
    if not adb_connecte(args.serial, run):
        raise Refus(
            t("adb does not list {serial} as a device").format(serial=args.serial)
        )
    canal = args.channel or conversation_directe(run)
    if not canal:
        raise Refus(
            t("{database} has no {phone}–{peer} chat: r resets it").format(
                database=mb.DB, phone=TELEPHONE, peer=PAIR_LOGIN
            )
        )
    return Pair(url, jeton), canal


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=t("Does a real phone's WebView carry a call worthy of a phone?"),
        epilog=t("Exit code: 0 pass, 1 fail, 2 refused."),
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=RACINE,
        help=t("ERPLibre checkout that holds odoo18.0/ and the bench"),
    )
    parser.add_argument("--serial", required=True, help=t("adb serial of the phone"))
    parser.add_argument(
        "--channel",
        type=int,
        help=t("call channel id (default: the {phone}–{peer} chat)").format(
            phone=TELEPHONE, peer=PAIR_LOGIN
        ),
    )
    parser.add_argument(
        "--minutes", type=float, default=10, help=t("m1/m2 duration in minutes")
    )
    parser.add_argument(
        "--measure", choices=MESURES, default="m1", help=t("the measure to run")
    )
    parser.add_argument(
        "--report", type=Path, help=t("append the table and the verdict to this file")
    )
    args = parser.parse_args(argv)
    try:
        pair, canal = ouvrir(args)
    except (Refus, mb.BenchError) as e:
        print(t("refused: {error}").format(error=e), flush=True)
        return 2
    logcat = Logcat(args.serial)
    logcat.start()
    essai = Essai(pair, logcat, canal, args.serial)
    porte = " (GATE)" if args.measure in PORTES else ""
    essai.dire(
        t("## {measure}{gate} — channel {channel}, {when}").format(
            measure=args.measure,
            gate=porte,
            channel=canal,
            when=time.strftime("%Y-%m-%d %H:%M"),
        )
    )
    code = 0
    try:
        conditions = jouer(essai, args.measure, args.minutes)
        essai.dire()
        for nom, ok, detail in conditions:
            marque = {True: "PASS", False: "FAIL", None: "info"}[ok]
            essai.dire(f"- {marque} {nom}: {detail}")
        code = 0 if tenu(conditions) else 1
    except Refus as e:
        essai.dire(t("refused: {error}").format(error=e))
        code = 2
    except Echec as e:
        essai.dire(t("FAILED: {error}").format(error=e))
        code = 1
    except KeyboardInterrupt:
        essai.dire(t("interrupted"))
        code = 1
    finally:
        try:
            pair.run("hangup")
        except Echec:
            pass
        logcat.stop()
    bilan = {0: t("{measure}: pass"), 2: t("{measure}: refused")}.get(
        code, t("{measure}: fail")
    )
    essai.dire(bilan.format(measure=args.measure))
    if args.report is not None:
        with args.report.open("a", encoding="utf-8") as f:
            f.write("\n".join(essai.lignes) + "\n\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
