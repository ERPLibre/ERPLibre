#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La WebView d'un vrai téléphone porte-t-elle un appel digne d'un téléphone ?

Porte de la phase 0 des appels. Face à face : l'app de sonde du téléphone
(page /debug/call-spike, branche spike/mobile_calls de l'app), connectée en
`bench_phone`, et le pair web du banc (mobile_bench_callpeer, en
`bench_peer`), piloté par son API HTTP sur 127.0.0.1. Le script lit trois
sources :

- les stats WebRTC du pair (`stats`) : paquets audio reçus, niveau
  (audioLevel) et énergie cumulée (totalAudioEnergy), par connexion ;
- l'âge `now() - write_date` de la session d'appel de `bench_phone` sur la
  base du banc, par SELECT : le ping de l'app le remet à zéro ;
- les lignes `[spike] {...}` que l'app écrit dans logcat : `stats` toutes
  les 10 s (`in`, `inE`, `out`, `lost` ; le micro avant l'encodeur,
  `srcLevel` et `srcE`, et l'état de sa piste, `micMuted`, `micEnabled`,
  `micState`, absents d'une app plus ancienne), `ping`, `first_audio`,
  `activity_create`, `webview_pause`, `pause_webview` (la bascule de la
  page, `pause`), `pip_action`, `track_mute`, `track_unmute`,
  `track_ended`, `visibility`, et du Java de la sonde
  `speakerphone` (le drapeau d'AudioManager, `on`, et qui l'a fixé,
  `by`), `sco` (l'état audio SCO du Bluetooth, `state`) et `pip_mode`
  (la fenêtre PiP ouverte ou fermée, `active`)… Une ligne `stats` d'un
  appel vidéo porte aussi `videoFramesDecoded`, null sans vidéo
  entrante.

Mesures (`--measure`, une par lancement). Seules m1, m3 et m7 sont des
portes (PORTES) : un échec sans contournement arrête la phase 1, et une
condition d'une porte qui manque son seuil se marque FAIL. Les autres
mesures (m2, m4, m5, m6) informent : une condition qui manque sa cible
s'y marque ABOVE, « above target (info) », et le bilan de la mesure le
dit au lieu de « fail » ; une condition qui n'a pu se mesurer du tout s'y
marque info, « not measured ». Une condition Bloquante fait exception
dans une telle mesure : non tenue, elle se marque FAIL et fait échouer
la mesure comme une porte (m4 : le passage OFF bloque, le passage ON
informe). Une condition tenue se marque PASS partout.

- m1 (porte) : 10 min en arrière-plan, écran éteint. La consigne : une
  VOIX continue (radio parlée, balado ou musique chantée) jouée par
  l'ordinateur ou un autre appareil à environ 30 cm du bas du téléphone,
  au volume d'une conversation, tout le passage ; le clavier, le bruit
  de la pièce, un son stationnaire (ventilateur, bip) et la tonalité du
  téléphone lui-même ne comptent pas, le traitement d'appel les retire.
  Puis Entrée, et au téléphone : Accueil, bouton d'alimentation, et ne
  plus y toucher ; les questions se répondent à l'ordinateur. L'horloge
  part quand `dumpsys power` dit l'écran éteint (Asleep ou Dozing) et
  que le processus de l'app, lu par `dumpsys activity processes`, n'est
  ni TOP ni TOP_SLEEPING ni marqué d'une activité au premier plan : le
  bouton d'alimentation seul laisse l'app devant, Accueil l'en sort ;
  120 s d'attente au plus. Ces lectures reviennent toutes les 10 s, à
  la fin et avant chaque question posée dans le passage, et un écran
  rallumé ou une app revenue au premier plan est un refus. Chaque
  fenêtre de 10 s donne au pair au moins 400 paquets ; au moins 90 % des
  fenêtres ont un RMS du niveau du pair, sqrt(ΔtotalAudioEnergy/Δt),
  >= 0,005 (une fenêtre absente, ou dont le compteur repart, connexion
  remplacée ou énergie qui décroît, compte comme muette) ; la part des
  relevés de 1 s > 0,01 et le RMS du micro du téléphone sont seulement
  relevés ; `in` du téléphone croît d'au moins 47,5 par seconde (28 500
  en 600 s) et `inE` croît ; l'utilisateur entend la tonalité aux
  minutes 1, 5 et 10 ; la session existe encore à la fin. Quand, parmi
  les conditions de m1, seul le son reçu échoue, le bilan dit qu'aucune
  voix n'est arrivée et renvoie à la consigne. Le même passage juge m2. Le
  passage mesuré est borné : 0 à 600 s pour le pair et la base, de la
  première ligne `stats` du téléphone à 600 s plus tard pour logcat ; la
  dernière réponse de l'utilisateur ne l'allonge pas, et l'état du
  téléphone n'est plus relu après 600 s.
- m2 : écart maximal entre deux `ping` <= 35 s, âge de la session <= 45 s
  à chaque relevé. Une cible manquée (ABOVE) allume le ping natif, ce
  n'est pas un refus. Une session jamais relevée n'est pas mesurée.
- `--foreground` (m1, m2) : le passage d'étalonnage, écran allumé et app
  visible sur /debug/call-spike, l'inverse contrôlé de la même façon,
  l'app jugée à son activité reprise de `dumpsys activity activities`
  (un écran éteint ou une app quittée est un refus). Son résultat est une
  information, jamais le verdict de la porte : l'en-tête et le bilan le
  disent, sans GATE. Il donne le RMS d'une voix qui passe, sur lequel se
  règle M1_RMS_FLOOR. `--minutes` le raccourcit comme m1.
- m3 (porte) : d'abord, arrêter la source de voix de m1 : m3 mesure la
  voix de l'utilisateur ; et éteindre tout casque Bluetooth : connecté
  pour les appels (HFP), il reprend le son quelques secondes après
  chaque bascule vers l'écouteur ou le haut-parleur. Par route
  (écouteur, haut-parleur, filaire, Bluetooth) : une route absente des
  routes offertes du téléphone (supportedRouteMask) est sautée, les
  autres se proposent avec une description en clair et une consigne de
  parole propre. L'écouteur et le haut-parleur ne démarrent pas tant que
  les routes offertes portent BLUETOOTH : m3 redemande d'éteindre le
  casque, trois fois au plus, puis saute la route ; une route prise
  BLUETOOTH le dit dans son détail. La route Bluetooth demande d'abord
  si un casque est à tester (non : sautée), puis de le connecter pour
  les appels, et attend jusqu'à 30 s que BLUETOOTH soit offert ; sinon,
  elle échoue. Pour chaque route jouée : la tonalité
  sur cette route seule ; au moins 50 % des relevés du pair > 0,05
  pendant la parole et au moins 90 % < 0,02 pendant le silence (la
  consigne de parole fait placer le téléphone AVANT Entrée, puis compter
  à voix haute sans pause, les relevés partant à Entrée) ; la
  route que Telecom a prise, relue après le bouton et après le silence,
  égale à celle de la route (voir `lire_route`). Entrée part parfois
  avant le toucher du bouton : la lecture d'après le bouton attend
  jusqu'à 5 s la route demandée (voir `attendre_route`), et un détail
  qui la dit encore autre demande si le bouton a été pressé. Chaque
  lecture, avec son instant depuis l'appel établi, va au détail (t=…)
  et aux relevés bruts. Les lignes de l'app complètent chaque route
  jouée : le drapeau speakerphone (`speakerphone`) en vigueur du début
  de la parole à la fin du silence est levé à l'étape du haut-parleur et
  baissé aux autres, car levé il force le son sur le haut-parleur
  quelle que soit la route de Telecom. Seules jugent les lignes écrites
  pour la route Telecom de l'étape (clé `route`) par le garde de l'appel
  vivant (clé `guard`, celle de la dernière ligne `telecom_active`) ;
  une ligne de ce garde pour une autre route, celle que Telecom tenait
  alors, s'ajoute au détail. Une ligne d'un autre garde, resté inscrit
  après son appel, fait échouer une condition à part. Une ligne sans
  numéro (app plus ancienne) d'une autre route y est une information,
  un second garde n'étant pas écarté, ou un échec quand elle porte,
  pendant la parole ou le silence, le drapeau contraire. Une ligne
  `by: ineffective` de la route dans l'étape, bouton compris, dit une
  correction de l'app restée sans effet et fait échouer la condition,
  sauf quand une ligne suivante de la route, avant la fin du silence,
  porte le bon drapeau ; sans ligne de la route (app plus ancienne), la
  condition n'est qu'une information. Le RMS du micro du téléphone
  (`srcE` des lignes `stats`) sur chaque intervalle de 10 s qui
  recouvre la parole, avec les secondes recouvertes, s'ajoute au détail
  de la parole ; avant de raccrocher, m3 attend la ligne `stats` qui
  suit la dernière parole. À l'étape Bluetooth s'ajoutent, en
  information, la part des relevés de parole du pair > 0,02 et l'état
  SCO (`sco`) que l'app voit pendant l'étape : la WebView démarre le SCO
  elle-même, si bien que cet état ne fait pas foi. Les relevés bruts
  portent, par route jouée, le périphérique de communication lu quand la
  route ne se lit pas, les fenêtres de parole et de silence, chaque
  relevé du pair horodaté comme ceux de m1, ces lignes et ces
  intervalles ; puis l'instant de
  chaque Entrée et réponse, et toutes les lignes `[spike]` de l'appel,
  en secondes depuis l'appel établi. La route se lit : d'Android 11
  à 12, du CallAudioState que reçoit l'app dans logcat, seule source ; à
  partir d'Android 13, de l'état de routage de `dumpsys telecom` d'abord.
  `dumpsys telecom` ne porte jamais de CallAudioState, si bien que les
  routes offertes viennent toujours de logcat. Sans route lisible,
  le type du périphérique de communication COURANT de `dumpsys audio`
  (Android 12 et plus) la remplace, comparé exactement (filaire :
  WIRED_HEADSET ou WIRED_HEADPHONES ; Bluetooth : BLUETOOTH_SCO ; un
  casque BLE n'est ni l'un ni l'autre) ; sans l'un ni l'autre, la
  condition reste à vérifier à la main. Une route Bluetooth non prise
  renvoie à BLUETOOTH_CONNECT à partir d'Android 12 (API 31), au profil
  d'appel du casque (HFP) avant.
- m4 : deux passages de 60 s en arrière-plan, bascule « Pause WebView »
  ON puis OFF ; un passage cale sous 2 850 paquets. Le passage OFF, le
  défaut de l'app, bloque : sa calée est un FAIL, « STALL: the app
  default drops the call in background », le bilan dit « m4: fail » et
  le code de sortie vaut 1. Le passage ON, le mode optionnel à l'essai,
  informe : sa calée se marque ABOVE. La consigne fait basculer et
  presser Accueil AVANT Entrée, qui lance les 60 s : la pause du passage
  ON se cherche donc dans logcat de l'affichage de la consigne à la fin
  du passage, `webview_pause` (onPause, à l'Accueil) ou `pause_webview`
  portant `pause` vrai (la bascule).
- m5 : cinq démarrages à froid par `am start --es spike_join` ; médiane
  côté téléphone (`first_audio - activity_create`) et côté pair (premier
  paquet reçu après `am start` sur une connexion NOUVELLE, reconnue à son
  `id`, horloge de l'hôte : elle compte en plus le lancement du
  processus). Une seule consigne, au début : ne pas appuyer sur Call,
  garder le téléphone déverrouillé et l'écran allumé. Avant chaque
  essai, le script arrête l'app lui-même par `am force-stop`, puis
  attend que `pidof` ne la trouve plus ; après 10 s, refus. Le balayage
  hors des applications récentes ne sert pas : un processus qui tient un
  service au premier plan, celui de l'appel et de sa notification,
  survit au balayage. `am force-stop` tue le processus : Telecom
  déconnecte l'appel autogéré quand meurt le processus de son
  ConnectionService, et le service au premier plan part avec lui. Le
  pair n'appelle qu'après le premier arrêt, si bien que le téléphone ne
  sonne jamais avec l'app vivante, puis reste seul dans l'appel entre
  les essais ; il y revient s'il en est sorti (voir `pair_dans_l_appel`).
  Avant chaque `am start`, le pair ne doit plus avoir de connexion
  établie : l'ancienne, encore « connected » juste après l'arrêt de
  l'app, fausserait la mesure ; après 20 s, refus. Cible < 4 s ; sans
  aucun essai chronométré, la condition n'est pas mesurée.
  `--app call` measures the phase 1 app instead, from its `[call]` lines
  (`activity_create` from native code, then `boot_join`, `join_start`,
  `bus_ready`, `joined` and `first_audio` from the page, each shown as its
  delay after `activity_create`). Each of the five runs closes the app's
  activity with Back and keeps its process (`pidof`, `dumpsys activity
  activities`), waits 5 s at most for the native call watch that rings
  while no page owns the bus (the `[call]` lines `watch` `native`, then
  `watch_socket` `open`, read since the run's first Back; a refusal
  names the one missing), has the peer ring the phone's account, then
  taps « Répondre » in the app's call notification through uiautomator, and
  the peer hangs up after the run. No `am start` stands for that Answer:
  native code accepts an Answer intent only with its per-process key and
  for the call it holds. Same verdict: median `first_audio -
  activity_create` < 4 s, the peer side counted from the tap.
- m6 : appel vidéo du pair, PiP, toutes conditions d'information. La
  page passe en PiP, une petite fenêtre qui ne montre que la vidéo du
  pair ; l'utilisateur dit si elle bouge encore, puis touche la fenêtre
  pour en afficher les boutons et y touche « Hang up », qui écrit
  `pip_action` (60 s d'attente au plus, annoncée). S'y ajoutent la ligne
  `pip_mode` portant `active` vrai, sans quoi « PiP not entered », et la
  croissance de `videoFramesDecoded` (vidéo entrante, somme sur les
  pairs ; `framesDecoded` à défaut) entre la première et la dernière
  ligne `stats` reçues de l'entrée en PiP à « Hang up » ; sans deux
  telles lignes, champ absent ou null, « not measured ».
- m7 (porte) : le pair appelle le téléphone, puis le téléphone appelle
  le pair, 20 s chacun : au moins 800 paquets reçus de chaque côté.

Au téléphone, le script ne fait que lire : logcat (les lignes `[spike]`
et, de TelecomFramework, l'état audio que reçoit le ConnectionService de
l'app), `dumpsys power`, `dumpsys activity activities` et `dumpsys
activity processes` de l'app (m1), `dumpsys telecom` (Android 13 et
plus), `dumpsys audio` et `getprop ro.build.version.sdk` (m3), `dumpsys
package` de l'app (la permission du micro, avant chaque mesure) et
`pidof` (m5) ; seuls `am force-stop` et `am start` (m5) agissent, et
jamais pour installer ou désinstaller. `--app call` (m5) also reads
`uiautomator dump` and acts by `input keyevent KEYCODE_BACK`, `cmd
statusbar expand-notifications` (and `collapse`) and `input tap`, never
by `am force-stop` nor `am start`. Il ne lit la base que par SELECT
et n'écrit que dans le fichier de `--report`, en ajout, et, pour m1 et
m3, les relevés bruts en JSON à côté (voir `chemin_brut`).

Le banc doit tourner, son Odoo comme son pair web, sans quoi le script
refuse : l'écran du banc, ouvert par TODO › Exécution › Mobile › « Banc
d'essai mobile (TUI) » ou par `ECRAN_DU_BANC` depuis la racine
d'ERPLibre, les démarre tous deux par la touche s de son onglet 1
Serveur. Sur un banc qui tourne sans pair web, s arrête le banc, et un
second s le redémarre. Une base sans conversation directe entre le
téléphone et le pair se remet à zéro par la touche r du même onglet :
elle se recopie du gabarit, qui crée cette conversation, et perd ce qui
y a été écrit depuis.

L'app du téléphone démarre APRÈS l'Odoo du banc : une app ouverte avant
lui garde son bus déconnecté, et l'invitation du pair ne lui parvient
pas. Quand le pair appelle (m6, m7), le script attend donc,
ATTENTE_INVITATION secondes au plus, la ligne `invite` de l'app, lue
depuis l'instant d'avant l'appel, avant de faire répondre à la page. Sans
elle, il raccroche le pair et refuse, avec la commande `am force-stop`
qui arrête l'app, à rouvrir sur /debug/call-spike en `bench_phone` ; une
invitation sur un autre canal que celui de l'appel est aussi un refus,
qui nomme les deux canaux.

```
.venv.erplibre/bin/python long_test/mobile_bench_calls_spike.py \\
  --root <checkout du banc> --serial <série> --measure m1 \\
  --report tasks/mobile_calls_spike.md
```

`--rejudge <relevés bruts>` refait le verdict de m3 d'un passage
enregistré, sans téléphone ni pair (voir `rejuger_m3`) : les conditions
s'affichent comme en direct, et ne s'ajoutent au rapport qu'avec
`--report` ; `--serial` n'y est pas exigé.

Chaque texte affiché ou écrit au rapport passe par `t()` de
script/todo/todo_i18n.py, dans la langue de `EL_LANG` ; un gabarit se
traduit avant que `.format()` le remplisse. Restent les mêmes dans les
deux langues : les marques PASS, FAIL, ABOVE et info d'une condition,
GATE, STALL, les identifiants mN, les noms des routes (ceux des boutons
de la page) et les genres des lignes `[spike]`. Rien ne relit le
rapport ; ces jetons fixes le gardent lisible par grep quand des
passages des deux langues s'y suivent.

Code de sortie : 0 quand chaque condition jugée d'une porte tient, et
aussi quand une mesure qui n'est pas une porte ne fait que manquer ses
cibles (ABOVE) ; 1 sur l'échec d'une porte ou d'une condition Bloquante
(le passage OFF de m4), ou d'une mesure qui n'a pu aller au bout
(attente échouée, interruption) ; 2 sur un refus (banc arrêté, pair
absent ou trop ancien pour donner l'`id` de ses connexions,
téléphone absent, app qui survit à `am force-stop` ou ancienne connexion
qui ne tombe pas en m5, téléphone pas vu dans l'état de m1 ou qui le
quitte, invitation du pair que l'app ne reçoit pas sur le canal de
l'appel).
"""

import argparse
import collections
import http.client
import json
import math
import re
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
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
#: L'étiquette logcat sous laquelle android.telecom.ConnectionService, dans
#: le processus de l'app, écrit chaque CallAudioState reçu, et le nom de la
#: classe de la sonde qui préfixe ces lignes.
ETIQUETTE_TELECOM = "TelecomFramework"
CONNEXION_APP = "SpikeConnectionService"
PAIR = "gate"
TELEPHONE = mb.USERS[0]
PAIR_LOGIN = mb.USERS[1]
#: L'écran du banc lancé seul, depuis la racine d'ERPLibre : la commande
#: que lance l'entrée « Mobile test bench (TUI) » du menu Mobile de TODO.
ECRAN_DU_BANC = ".venv.erplibre/bin/python script/todo/mobile_bench_tui.py"

FENETRE = 10
M1_MINIMUM_FENETRE = 400
#: Le seuil des crêtes : la part des relevés de 1 s au-dessus n'est plus
#: qu'une information, la parole a des pauses qui la font tomber.
M1_NIVEAU = 0.01
#: Le RMS minimal d'une fenêtre de 10 s qui porte la voix. Provisoire :
#: le passage d'étalonnage (`--foreground`, écran allumé, app visible)
#: donne le RMS d'une voix qui passe, et ce plancher se règle sur lui.
M1_RMS_FLOOR = 0.005
M1_PART_RMS = 0.9
#: L'attente, en secondes, de l'état du passage (écran éteint et app en
#: arrière-plan ; pour l'étalonnage, écran allumé et app au premier plan)
#: avant que l'horloge de m1 parte.
M1_ATTENTE_ETAT = 120
#: Le pas, en secondes, du contrôle de l'écran et du premier plan pendant
#: m1, en plus du contrôle fait à chaque question et à la fin.
M1_CONTROLE = 10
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
#: Combien de fois m3 demande d'éteindre le casque Bluetooth encore
#: connecté pour les appels avant l'étape de l'écouteur ou du
#: haut-parleur, qu'il saute ensuite.
M3_RAPPELS_CASQUE = 3
#: Le temps, en secondes, laissé à la route BLUETOOTH pour quitter les
#: routes offertes après chaque demande d'éteindre le casque.
M3_RETRAIT_CASQUE = 5
#: Le temps, en secondes, laissé au casque pour se connecter aux appels
#: avant que la route Bluetooth échoue.
M3_CONNEXION_CASQUE = 30
#: Le temps, en secondes, laissé à la route demandée pour se lire après
#: la consigne d'appuyer sur son bouton : Entrée part parfois avant le
#: toucher, et le CallAudioState de logcat se lit en retard.
M3_ATTENTE_ROUTE = 5
M4_DUREE = 60
M4_CALE = 2850
M5_ESSAIS = 5
M5_CIBLE = 4.0
#: Le temps laissé au pair pour lâcher la connexion de l'app fermée.
M5_LIBERATION = 20
#: Le temps laissé au processus de l'app pour disparaître après
#: `am force-stop`.
M5_ARRET = 10
#: The apps m5 measures (`--app`): `probe`, the phase 0 call probe, which
#: writes `[spike]` lines and starts from `am start --es spike_join`;
#: `call`, the phase 1 app, which writes `[call]` lines and starts from
#: the Answer of its call notification.
APPS = ("probe", "call")
#: The logcat tags of the `[call]` lines: the WebView console, then the
#: native code of the calls (CallPlugin.TAG), which writes
#: `activity_create`.
ETIQUETTES_APPEL = ("Capacitor/Console", "ErplibreCall")
#: The `[call]` kinds the page writes after `activity_create` on a cold
#: answer, in their order; m5 shows each one's delay. `bus_ready` is
#: absent from an app that does not write it.
M5_ETAPES = ("boot_join", "join_start", "bus_ready", "joined", "first_audio")
#: The Back presses m5 gives the app to close its activity: Back goes back
#: one screen, and only the first screen's Back finishes the activity.
M5_RETOURS = 6
#: The time, in seconds, the native call watch has after the activity
#: closes to log its takeover of the bus (`watch` `native`) and the open
#: socket of an account (`watch_socket` `open`): the page hands the bus
#: over as its activity is destroyed, so nothing else could ring.
M5_ECOUTE = 5
#: The labels of the Answer and Decline actions of the app's call
#: notification, in French and in English, compared casefolded: the page
#: gives them in its own language.
M5_REPONDRE = ("répondre", "answer")
M5_REFUSER = ("refuser", "decline")
#: Where `uiautomator dump` writes the screen on the phone; removed after
#: each read.
CONTENU_UI = "/data/local/tmp/m5_ui.xml"
#: L'attente, en secondes, de `pip_action` après la consigne de toucher
#: « Hang up » dans la fenêtre PiP.
M6_ATTENTE = 60
M7_DUREE = 20
M7_MINIMUM = 800
#: L'attente, en secondes, de la ligne `invite` de l'app après l'appel du
#: pair : sans elle, le bus de l'app ne porte pas l'invitation.
ATTENTE_INVITATION = 15

#: Le retard toléré d'une ligne `stats` du téléphone sur son pas de 10 s.
STATS_JEU_MS = 1500

#: La route de Telecom (CallAudioState.audioRouteToString) que doit
#: prendre chaque route de m3.
ROUTES_TELECOM = {
    "earpiece": "EARPIECE",
    "speaker": "SPEAKER",
    "wired": "WIRED_HEADSET",
    "bluetooth": "BLUETOOTH",
}
#: La première version d'Android (API 31, Android 12) où la route
#: Bluetooth d'une app exige la permission BLUETOOTH_CONNECT.
SDK_BLUETOOTH_CONNECT = 31
#: La première version d'Android (API 33, Android 13) dont `dumpsys
#: telecom` écrit l'état de CallAudioRouteStateMachine (voir
#: _ETAT_ROUTAGE) ; avant, il n'en donne que les messages en attente.
SDK_ETAT_ROUTAGE = 33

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
#: The `[call] {...}` line of the phase 1 app, native or page.
_APPEL = re.compile(r"\[call\] (\{.*\})\s*$")
#: An activity record of the task list in `dumpsys activity activities`
#: (`* Hist #0: ActivityRecord{1a2b3c u0 ca.erplibre.home/.MainActivity
#: t42}`), its inside captured. The `mLast…` and `Resumed…` lines name
#: records too, sometimes after their activity is gone: only the `Hist`
#: lines list the activities alive.
_HISTOIRE = re.compile(
    r"^\s*\*?\s*Hist\s*#\s*\d+:\s*ActivityRecord\{([^}]*)\}", re.MULTILINE
)
#: The bounds `[x1,y1][x2,y2]` of a uiautomator node.
_BORNES = re.compile(r"^\[(\d+),(\d+)\]\[(\d+),(\d+)\]$")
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
#: CallAudioState.toString(), tel que l'écrit dans logcat le
#: ConnectionService de l'app (voir `etat_audio_app`) ; aucun dump de
#: Telecom ne le porte : `[AudioState isMuted: false, route:
#: SPEAKER, supportedRouteMask: EARPIECE, SPEAKER, activeBluetoothDevice:
#: [...], ...]` ; avant Android 9, le masque finit la chaîne. Les groupes :
#: la route, puis les routes offertes jointes par `, `.
_ETAT_AUDIO = re.compile(
    r"\[AudioState\b[^\]]*?\broute: ([A-Z_]+),"
    r" supportedRouteMask: ([A-Z_]+(?:, [A-Z_]+)*)"
)
#: L'état courant de CallAudioRouteStateMachine dans `dumpsys telecom`,
#: à partir d'Android 13 (SDK_ETAT_ROUTAGE) : l'en-tête seul sur sa ligne,
#: puis `Current state: <état>` sur la suivante. CallAudioModeStateMachine
#: et BluetoothRouteManager écrivent aussi un `Current state:`, sous leur
#: propre en-tête. D'Android 11 à 12, le dump n'a que la ligne
#: `CallAudioRouteStateMachine pending messages:` suivie du Looper, sans
#: état : rien ne s'y lit.
_ETAT_ROUTAGE = re.compile(
    r"^[ \t]*CallAudioRouteStateMachine:[ \t]*\n[ \t]*Current state: (\w+)",
    re.MULTILINE,
)
#: Les états actifs de CallAudioRouteStateMachine (Active…Route, et
#: RingingBluetoothRoute pendant la sonnerie) et leur route. Un état
#: Quiescent…Route dit que l'appel ne tient pas le son : aucune route.
_ETAT_ROUTE = re.compile(
    r"^(?:Active|Ringing)(Earpiece|Speaker|Headset|Bluetooth)Route$"
)
_ROUTE_D_ETAT = {
    "Earpiece": "EARPIECE",
    "Speaker": "SPEAKER",
    "Headset": "WIRED_HEADSET",
    "Bluetooth": "BLUETOOTH",
}
#: L'état de veille de `dumpsys power` : `mWakefulness=Awake`, ou
#: `getWakefulnessLocked()=Awake` selon la version d'Android.
_VEILLE = re.compile(r"(?:\bmWakefulness|getWakefulnessLocked\(\))=(\w+)")
#: Les états de veille d'un écran éteint. Dreaming, l'écran de veille
#: d'Android, garde l'écran allumé.
ECRAN_ETEINT = ("Asleep", "Dozing")
#: Les lignes de l'activité reprise de `dumpsys activity activities`, sous
#: les noms qu'elles portent selon la version d'Android ; un nom plus long
#: (`mLastResumedActivity`) n'y répond pas.
_REPRISE = re.compile(
    r"^\s*(?:mResumedActivity|ResumedActivity|topResumedActivity)\s*[:=](.*)$",
    re.MULTILINE,
)
#: La ligne d'un processus dans la « Process LRU list » de `dumpsys
#: activity processes` (ActivityManagerService.dumpProcessOomList,
#: Android 11) :
#:
#:     Proc #12: fg     b/A/TPSL ---  t: 0 12345:ca.erplibre.home/u0a234 (top-sleeping)
#:
#: `Proc` (`PERS` pour un processus persistant), le rang, l'oom_adj, qui
#: peut porter une espace (`cch+ 5`), puis trois champs joints par `/` :
#: le groupe d'ordonnancement ; `A` quand le processus a une activité au
#: premier plan (hasForegroundActivities), `S` quand il n'a qu'un service
#: au premier plan, une espace sinon ; l'état du processus abrégé sur
#: quatre colonnes (ActivityManager.procStateToString : `TOP`, `TPSL` pour
#: TOP_SLEEPING, `FGS`, `BFGS`, `SVC`, `CEM`…). Suivent les capacités, le
#: niveau de mémoire `t:` et `pid:processus/uid`. Les groupes : le
#: drapeau, l'état, le nom du processus.
_PROCESSUS = re.compile(
    r"^\s*(?:Proc|PERS)\s*#\s*\d+:.*?\s[A-Za-z?]/([AS ])/([A-Z]+)\s"
    r".*?\s\d+:([^\s/]+)/",
    re.MULTILINE,
)
#: L'en-tête de la liste que lit `_PROCESSUS` : présent, la sortie est
#: lisible même quand l'app n'y figure pas.
_LISTE_PROCESSUS = "Process LRU list"
#: Les états de processus d'une app devant l'écran : TOP, écran allumé ;
#: TPSL (TOP_SLEEPING), restée devant sous l'écran éteint.
ETATS_DEVANT = ("TOP", "TPSL")
#: L'état du processus de l'app quand la liste se lit sans la nommer.
ABSENT = "absent"


#: Un relevé du pair : `t` en secondes depuis le début, `paquets` reçus,
#: `niveau` le plus haut audioLevel, `energie` la somme des
#: totalAudioEnergy (None quand le pair ne la donne pas), `connexion` le
#: tuple trié des `id` des connexions établies.
Releve = collections.namedtuple(
    "Releve", ("t", "paquets", "niveau", "energie", "connexion"), defaults=(None, None)
)


class Echec(Exception):
    """Le pair, le téléphone ou la base ne répond pas comme l'essai l'exige."""


class Refus(Exception):
    """L'essai ne peut pas commencer : banc, pair ou téléphone absent."""


def ouvrir_le_banc():
    """Les deux lignes, en retrait, qui suivent le refus d'un banc arrêté,
    sans pair web ou sans conversation téléphone–pair : l'entrée de TODO
    qui ouvre l'écran du banc, puis la commande qui l'ouvre seul. Le refus
    lui-même nomme l'onglet et la touche."""
    return (
        "\n  "
        + t("bench screen: TODO › Execute › Mobile › Mobile test bench (TUI)")
        + "\n  "
        + t("or, from the ERPLibre root: {command}").format(command=ECRAN_DU_BANC)
    )


# ─── Lecture pure ─────────────────────────────────────────────────────────


def parse_spike_line(ligne):
    """Le dict JSON d'une ligne logcat qui finit par `[spike] {...}`, ou
    None : autre ligne, ou JSON illisible ou qui n'est pas un objet."""
    return _objet_de_ligne(_SPIKE, ligne)


def parse_call_line(ligne):
    """The JSON dict of a logcat line that ends with `[call] {...}`, the
    timing lines of the phase 1 app, or None, as `parse_spike_line`."""
    return _objet_de_ligne(_APPEL, ligne)


def _objet_de_ligne(motif, ligne):
    """The JSON object `motif` captures at the end of `ligne`, or None:
    no match, unreadable JSON, or JSON that is not an object."""
    trouve = motif.search(ligne or "")
    if not trouve:
        return None
    try:
        valeur = json.loads(trouve.group(1))
    except ValueError:
        return None
    return valeur if isinstance(valeur, dict) else None


def activite_ouverte(texte, app=APP):
    """True when a `Hist` line of `dumpsys activity activities` (see
    _HISTOIRE) names an activity of `app`: the activity is alive, and an
    Answer would reach it by onNewIntent instead of creating it."""
    return any(f" {app}/" in f" {r}" for r in _HISTOIRE.findall(texte or ""))


def bouton_repondre(texte):
    """The centre (x, y) of the Answer action of the app's call
    notification in a `uiautomator dump`, or None.

    An Answer is a node whose text, or content-desc without text, is one
    of M5_REPONDRE, casefolded; it counts only when its parent also holds
    a Decline (M5_REFUSER): the Reply of a messaging notification, also
    « Répondre » in French, has no Decline beside it. Two such Answers,
    two calls on screen, and none is chosen; an unreadable dump gives
    None as well."""
    debut = (texte or "").find("<")
    if debut < 0:
        return None
    try:
        racine = ET.fromstring(texte[debut:])
    except ET.ParseError:
        return None

    def libelle(noeud):
        return (noeud.get("text") or noeud.get("content-desc") or "").strip().casefold()

    trouves = []
    for parent in racine.iter("node"):
        enfants = list(parent)
        if not any(libelle(n) in M5_REFUSER for n in enfants):
            continue
        for noeud in enfants:
            bornes = _BORNES.match(noeud.get("bounds") or "")
            if libelle(noeud) in M5_REPONDRE and bornes:
                x1, y1, x2, y2 = map(int, bornes.groups())
                trouves.append(((x1 + x2) // 2, (y1 + y2) // 2))
    return trouves[0] if len(trouves) == 1 else None


def etapes_appel(evenements):
    """(seconds from `activity_create` to `first_audio` or None, the
    delays of M5_ETAPES) of a cold answer, read in the `[call]` lines
    `evenements`.

    The start is the first `activity_create`; each kind of M5_ETAPES
    counts its first line after it, in seconds of the phone's clock (`t`,
    in ms), in the order of M5_ETAPES. Without `activity_create`, nothing
    is timed: (None, {})."""
    creations = de_genre(evenements, "activity_create")
    if not creations:
        return None, {}
    debut = creations[0]["t"]
    etapes = {}
    for genre in M5_ETAPES:
        apres = [e for e in de_genre(evenements, genre) if e.get("t", -1) >= debut]
        if apres:
            etapes[genre] = (apres[0]["t"] - debut) / 1000
    return etapes.get("first_audio"), etapes


def rms_entre(a, b):
    """(rms, remise) entre deux relevés `a` puis `b` : rms =
    sqrt(Δenergie/Δt), la moyenne quadratique de l'audioLevel entre eux,
    puisque totalAudioEnergy cumule le carré du niveau multiplié par la
    durée. `remise` est vrai quand les deux relevés n'ont pas la même
    connexion ou que l'énergie décroît : le compteur est reparti de zéro
    et rms vaut None, jamais un nombre négatif. rms vaut aussi None sans
    énergie à l'un des bouts ou sans durée."""
    if a.energie is None or b.energie is None:
        return None, False
    if a.connexion != b.connexion or b.energie < a.energie:
        return None, True
    if b.t <= a.t:
        return None, False
    return math.sqrt((b.energie - a.energie) / (b.t - a.t)), False


def fenetres(releves, fenetre=FENETRE):
    """Les fenêtres complètes de `releves`, liste triée de Releve ou de
    tuples dans son ordre (`energie` et `connexion` facultatifs), `t` en
    secondes depuis le début. Pour la fenêtre k, `[k*fenetre,
    (k+1)*fenetre)`, un dict :

    - `debut` ; `delta`, les paquets du premier relevé à partir de la fin
      moins ceux du premier à partir du début ;
    - `mediane`, `maximum` et `part` (la part au-dessus de M1_NIVEAU) des
      niveaux relevés dans la fenêtre, None sans relevé ;
    - `rms` et `remise`, de `rms_entre` sur ces deux mêmes relevés.

    Une fenêtre sans relevé à son début ou après sa fin manque."""
    releves = [Releve(*r) for r in releves]

    def premier(depuis):
        return next((r for r in releves if r.t >= depuis), None)

    sortie = []
    k = 0
    while True:
        debut, fin = k * fenetre, (k + 1) * fenetre
        a, b = premier(debut), premier(fin)
        if a is None or b is None:
            return sortie
        niveaux = [r.niveau for r in releves if debut <= r.t < fin]
        rms, remise = rms_entre(a, b)
        sortie.append(
            {
                "debut": debut,
                "delta": b.paquets - a.paquets,
                "mediane": statistics.median(niveaux) if niveaux else None,
                "maximum": max(niveaux) if niveaux else None,
                "part": part(niveaux, lambda n: n > M1_NIVEAU) if niveaux else None,
                "rms": rms,
                "remise": remise,
            }
        )
        k += 1


def micro_telephone(evenements):
    """Le son du micro du téléphone d'après ses lignes `stats`, un dict
    par ligne : `hote` (sa réception), `niveau` (`srcLevel`, l'audioLevel
    instantané de `media-source`, ou None) et `rms` = sqrt(ΔsrcE/Δt)
    depuis la ligne `stats` précédente, horloge du téléphone (`t`).
    `srcE` est le totalAudioEnergy de `media-source` : le son du micro
    avant l'encodeur, ce que le pair ne peut pas distinguer d'une perte
    en route. `rms` vaut None sur la première ligne, quand `srcE` manque à
    l'un des bouts (app antérieure à ces champs, ou pas de piste) et quand
    il décroît (piste remplacée)."""
    sortie = []
    avant = None
    for e in de_genre(evenements, "stats"):
        rms = None
        if (
            avant is not None
            and isinstance(e.get("srcE"), (int, float))
            and isinstance(avant.get("srcE"), (int, float))
            and e["srcE"] >= avant["srcE"]
            and e.get("t", 0) > avant.get("t", 0)
        ):
            rms = math.sqrt((e["srcE"] - avant["srcE"]) * 1000 / (e["t"] - avant["t"]))
        sortie.append(
            {"hote": e.get("hote", 0), "niveau": e.get("srcLevel"), "rms": rms}
        )
        avant = e
    return sortie


def resume_evenement(e):
    """Le libellé d'une ligne `[spike]` dans le tableau : son genre ; pour
    `stats`, `in` et l'état de la piste du micro quand il n'est pas
    normal (`micMuted` vrai, `micEnabled` faux, `micState` autre que
    live) ; pour `visibility` et `track_*`, l'état entre parenthèses. Une
    ligne sans ces champs garde la forme qu'elle avait avant eux."""
    genre = e.get("kind", "?")
    if genre == "stats":
        details = [f"in={e.get('in')}"]
        if e.get("micMuted"):
            details.append("mic=muted")
        if e.get("micEnabled") is False:
            details.append("mic=disabled")
        if e.get("micState") not in (None, "live"):
            details.append(f"mic={e['micState']}")
        return f"stats({','.join(details)})"
    if genre == "visibility" or genre.startswith("track_"):
        return f"{genre}({e.get('state', '?')})"
    return genre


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


def lire_etat_audio(texte):
    """(route, routes offertes) du dernier CallAudioState de `texte`
    (voir _ETAT_AUDIO), les routes offertes en tuple dans l'ordre du
    masque ; None sans CallAudioState."""
    etats = _ETAT_AUDIO.findall(texte or "")
    if not etats:
        return None
    route, masque = etats[-1]
    return route, tuple(masque.split(", "))


def route_telecom(texte):
    """La route de l'appel, au nom de CallAudioState (EARPIECE, SPEAKER,
    WIRED_HEADSET, BLUETOOTH), d'après l'état courant de
    CallAudioRouteStateMachine dans la sortie de `dumpsys telecom` (voir
    _ETAT_ROUTAGE) ; None sans état actif ou sans état lisible, ce qui
    est toujours le cas avant Android 13. Telecom n'a qu'une machine de
    routage pour tous ses appels, et pendant m3 l'appel autogéré de l'app
    est le seul. Le dump ne porte pas les routes offertes."""
    courant = _ETAT_ROUTAGE.search(texte or "")
    if not courant:
        return None
    actif = _ETAT_ROUTE.match(courant.group(1))
    return _ROUTE_D_ETAT[actif.group(1)] if actif else None


def etat_audio_app(ligne):
    """(route, routes offertes) d'une ligne logcat où le ConnectionService
    de l'app (CONNEXION_APP) reçoit un CallAudioState
    (`onAudioStateChanged`), ou None pour toute autre ligne."""
    if f"{CONNEXION_APP}: onAudioStateChanged" not in (ligne or ""):
        return None
    return lire_etat_audio(ligne)


def version_sdk(texte):
    """La version d'API d'Android que donne `getprop
    ro.build.version.sdk`, ou None quand la sortie n'est pas un entier."""
    texte = (texte or "").strip()
    return int(texte) if texte.isdigit() else None


def route_correspond(route, jeton):
    """Vrai quand le type `jeton` de dumpsys est exactement l'un des types
    de la route `route`."""
    return jeton in ROUTES[route]


def veille(texte):
    """L'état de veille que donne la sortie de `dumpsys power` (Awake,
    Asleep, Dozing, Dreaming), ou None sans ligne qui le porte."""
    trouve = _VEILLE.search(texte or "")
    return trouve.group(1) if trouve else None


def app_au_premier_plan(texte, app=APP):
    """Vrai quand une ligne d'activité reprise de `dumpsys activity
    activities` (voir _REPRISE) nomme une activité de `app`.

    L'activité reprise dit l'état à l'instant de la lecture, sans
    dépendre du tampon de logcat ni des étiquettes que Logcat filtre.
    Écran éteint, aucune activité n'est reprise : elle juge le passage
    d'étalonnage, écran allumé ; l'arrière-plan se juge à l'état du
    processus (voir `processus_app`)."""
    return any(f"{app}/" in ligne for ligne in _REPRISE.findall(texte or ""))


def processus_app(texte, app=APP):
    """L'état du processus principal de `app`, celui qui porte le nom du
    paquet, d'après la sortie de `dumpsys activity processes` (voir
    _PROCESSUS) : `drapeau/état`, le drapeau `A`, `S` ou `-` pour une
    espace, l'état abrégé (`A/TPSL`, `S/FGS`, `-/CEM`) ; ABSENT quand la
    liste se lit sans nommer ce processus ; None quand la sortie ne porte
    pas la liste."""
    texte = texte or ""
    for drapeau, etat, nom in _PROCESSUS.findall(texte):
        if nom == app:
            return f"{drapeau.strip() or '-'}/{etat}"
    if _LISTE_PROCESSUS in texte or _PROCESSUS.search(texte):
        return ABSENT
    return None


def processus_devant(processus):
    """Vrai quand l'état `processus` de `processus_app` met l'app devant
    l'écran : un état d'ETATS_DEVANT, ou le drapeau `A`. Le drapeau compte
    à lui seul parce qu'un service au premier plan prime sur TOP_SLEEPING
    dans l'état du processus : une app qui en tient un, restée devant
    sous l'écran éteint, s'y lit FGS, et seul le drapeau `A` la montre."""
    if processus in (None, ABSENT):
        return False
    drapeau, _barre, etat = processus.partition("/")
    return drapeau == "A" or etat in ETATS_DEVANT


def ecart_etat(premier_plan, etat, instant):
    """Le message, traduit, de l'écart entre `etat`, (veille, activité
    reprise de l'app, état de son processus), et l'état que le passage
    exige à `instant` secondes : écran éteint (ECRAN_ETEINT) et app hors
    du premier plan, ni reprise ni devant d'après son processus (voir
    `processus_devant`) ; pour l'étalonnage (`premier_plan` vrai), écran
    allumé (Awake) et activité de l'app reprise, le processus n'y compte
    pas. None quand l'état tient. Une veille illisible, ou en
    arrière-plan un état de processus illisible, est un écart : le
    passage ne se prouve plus."""
    etat_veille, app_devant, processus = etat
    if etat_veille is None:
        return t("screen state unreadable (dumpsys power) at t={seconds:.0f} s").format(
            seconds=instant
        )
    if not premier_plan:
        if etat_veille not in ECRAN_ETEINT:
            return t(
                "run not in background: screen turned on at t={seconds:.0f} s"
                " ({wakefulness})"
            ).format(seconds=instant, wakefulness=etat_veille)
        if processus is None:
            return t(
                "app process state unreadable (dumpsys activity processes)"
                " at t={seconds:.0f} s"
            ).format(seconds=instant)
        if app_devant or processus_devant(processus):
            return t(
                "run not in background: app came to the foreground at t={seconds:.0f} s"
                " (process {process})"
            ).format(seconds=instant, process=processus)
        return None
    if etat_veille != "Awake":
        return t(
            "calibration run not in foreground: screen turned off at t={seconds:.0f} s"
            " ({wakefulness})"
        ).format(seconds=instant, wakefulness=etat_veille)
    if not app_devant:
        return t(
            "calibration run not in foreground: app left the foreground at"
            " t={seconds:.0f} s"
        ).format(seconds=instant)
    return None


def micro_une_fois(texte):
    """Vrai quand la sortie de `dumpsys package` donne la permission
    RECORD_AUDIO avec le drapeau ONE_TIME : une autorisation « seulement
    cette fois », qu'Android peut retirer quand l'app passe en
    arrière-plan, et le micro avec elle."""
    return any(
        "android.permission.RECORD_AUDIO:" in ligne and "ONE_TIME" in ligne
        for ligne in (texte or "").splitlines()
    )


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


def mesure_audio(connexions):
    """Ce que le pair reçoit sur ses connexions établies, un dict :
    `paquets` (somme des packetsReceived), `niveau` (le plus haut
    audioLevel), `energie` (somme des totalAudioEnergy, None quand aucune
    connexion ne la porte), `connexion` (tuple trié de leurs `id`, 0 pour
    une connexion sans `id`) et `etablie` (au moins une)."""
    etablies = [c for c in connexions if etablie(c)]
    energies = [c["totalAudioEnergy"] for c in etablies if "totalAudioEnergy" in c]
    return {
        "paquets": sum(c.get("packetsReceived", 0) for c in etablies),
        "niveau": max((c.get("audioLevel", 0) for c in etablies), default=0.0),
        "energie": sum(energies) if energies else None,
        "connexion": tuple(sorted(c.get("id") or 0 for c in etablies)),
        "etablie": bool(etablies),
    }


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


def nom_rms():
    """Le nom, traduit, de la condition de m1 sur le son reçu."""
    return t("peer RMS >= {floor:.1e} in >= {share:.0%} of {window} s windows").format(
        floor=M1_RMS_FLOOR, share=M1_PART_RMS, window=FENETRE
    )


def detail_rms(part_voix, fenetres_jugees, remises):
    """Le détail, traduit, de la condition de m1 sur le son reçu : la part
    des fenêtres où passe la voix, leur nombre, et les remises à zéro,
    une clé par cas (aucune, une, plusieurs) pour que le nom s'accorde
    en anglais comme en français."""
    if remises == 0:
        gabarit = t("{share:.1%} of {count} windows, no resets")
    elif remises == 1:
        gabarit = t("{share:.1%} of {count} windows, 1 reset")
    else:
        gabarit = t("{share:.1%} of {count} windows, {resets} resets")
    return gabarit.format(share=part_voix, count=fenetres_jugees, resets=remises)


def verdict_m1(releves, evenements, entendu, session_finale, duree, premier_plan=False):
    """Les conditions de m1 sur un passage de `duree` secondes : `releves`
    du pair (voir `fenetres`), `evenements` les lignes `[spike]` reçues
    depuis le début, bornées ici au passage mesuré (voir `passage`),
    `entendu` {minute: bool} des réponses de l'utilisateur,
    `session_finale` l'âge de la session à la fin (None : disparue),
    `premier_plan` vrai pour le passage d'étalonnage, écran allumé.

    Le son reçu se juge par fenêtre : au moins M1_PART_RMS des fenêtres
    attendues ont un RMS >= M1_RMS_FLOOR ; une fenêtre absente ou remise
    à zéro compte comme muette. La part des relevés de 1 s au-dessus de
    M1_NIVEAU et le RMS du micro du téléphone sont relevés seulement."""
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
    jugees = max(attendues, len(fen))
    voix = sum(1 for f in fen if f["rms"] is not None and f["rms"] >= M1_RMS_FLOOR)
    part_voix = voix / jugees if jugees else 0.0
    conditions.append(
        (
            nom_rms(),
            part_voix >= M1_PART_RMS,
            detail_rms(part_voix, jugees, sum(1 for f in fen if f["remise"])),
        )
    )
    niveaux = [Releve(*r).niveau for r in releves]
    conditions.append(
        (
            t("peer audioLevel > {level} in 1 s samples").format(level=M1_NIVEAU),
            None,
            t("{share:.1%} of {count}").format(
                share=part(niveaux, lambda n: n > M1_NIVEAU), count=len(niveaux)
            ),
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
    micro = [m["rms"] for m in micro_telephone(evenements) if m["rms"] is not None]
    conditions.append(
        (
            t("phone mic RMS (media-source), median of the stats intervals"),
            None,
            t("{rms:.2e} over {count}").format(
                rms=statistics.median(micro), count=len(micro)
            )
            if micro
            else t("no srcE in the phone's stats lines"),
        )
    )
    tonalite = (
        t("tone heard at minute {minute:g}, screen on")
        if premier_plan
        else t("tone heard at minute {minute:g}, screen off")
    )
    for minute, oui in sorted(entendu.items()):
        conditions.append((tonalite.format(minute=minute), oui, oui_non(oui)))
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
    (None : session absente). Sans aucun relevé, l'âge n'est pas mesuré
    (tenue None) ; moins de deux `ping` en tout le passage manquent la
    cible, l'écart couvrant alors le passage entier."""
    pings = [e["t"] for e in de_genre(passage(evenements, duree), "ping")]
    ecart = ecart_max(pings)
    presents = [a for a in ages if a is not None]
    nom_age = t("rtc session age <= {seconds} s at every poll").format(seconds=M2_AGE)
    if not ages:
        age = (nom_age, None, t("not measured (no poll of the session age)"))
    else:
        age = (
            nom_age,
            len(presents) == len(ages) and max(presents) <= M2_AGE,
            t("{count} polls, {missing} missing, max {highest}").format(
                count=len(ages),
                missing=len(ages) - len(presents),
                highest=f"{max(presents):.0f} s" if presents else t("n/a"),
            ),
        )
    return [
        (
            t("max gap between pings <= {seconds} s").format(seconds=M2_ECART_PING),
            ecart is not None and ecart <= M2_ECART_PING,
            t("{count} pings, max gap {gap}").format(
                count=len(pings),
                gap=t("n/a") if ecart is None else f"{ecart:.1f} s",
            ),
        ),
        age,
    ]


def verdict_m3_route(
    route, entendu, parole, silence, jeton, telecom=(), instants=(), encore=None
):
    """Les conditions d'une route de m3 : `entendu` la réponse de
    l'utilisateur, `parole` et `silence` les niveaux du pair relevés
    pendant chaque phase, `jeton` le type du périphérique de communication
    courant de `dumpsys audio`, `telecom` les routes Telecom relues (None
    pour une lecture illisible), `instants` leurs instants en secondes
    depuis l'appel établi (vide : non donnés), `encore` la route lue
    toujours autre au bout de M3_ATTENTE_ROUTE s (voir `attendre_route`)
    ou None. La parole tient quand au moins M3_PART_PAROLE des relevés
    dépassent M3_PAROLE, le silence quand au moins M3_PART_SILENCE restent
    sous M3_SILENCE ; aucun relevé, c'est 0 %. La route tient quand chaque route Telecom lue est celle de
    ROUTES_TELECOM ; sans aucune, `jeton` en décide ; sans lui non plus,
    la condition est informative (None) : à vérifier à la main."""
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
        condition_route(route, jeton, telecom, instants, encore),
    ]


def condition_route(route, jeton, telecom, instants=(), encore=None):
    """La condition de la route prise de `verdict_m3_route`. Avec
    `instants`, chaque route lue porte le sien (t=…) dans le détail. Une
    route BLUETOOTH lue ailleurs qu'à l'étape Bluetooth dit la reprise du
    casque ; sinon, `encore` demande si le bouton a été pressé."""
    attendue = ROUTES_TELECOM[route]
    nom = t(
        "{route}: Telecom route {expected} after the button and after the silence"
    ).format(route=route, expected=attendue)
    lues = [r for r in telecom if r]
    if lues:
        lectures = [r or t("not read") for r in telecom]
        if instants:
            lectures = [f"{r} (t={i:.1f} s)" for r, i in zip(lectures, instants)]
        detail = ", ".join(lectures)
        if ROUTES_TELECOM["bluetooth"] in lues and route != "bluetooth":
            detail = reprise_casque(detail)
        elif encore:
            detail = t(
                "{read}; route still {actual} after {seconds:g} s:"
                " was the button pressed?"
            ).format(read=detail, actual=encore, seconds=M3_ATTENTE_ROUTE)
        return nom, all(r == attendue for r in lues), detail
    if jeton:
        detail = jeton
        if route != "bluetooth" and route_correspond("bluetooth", jeton):
            detail = reprise_casque(detail)
        return (
            t("{route}: dumpsys current communication device").format(route=route),
            route_correspond(route, jeton),
            detail,
        )
    return (
        nom,
        None,
        t(
            "Telecom route unreadable and no current device in dumpsys audio:"
            " check by hand"
        ),
    )


def reprise_casque(detail):
    """Le `detail` de la route prise d'une route autre que Bluetooth où
    l'appel est passé au Bluetooth : un casque connecté pour les appels
    (HFP) reprend le son de l'appel quelques secondes après chaque bascule
    vers l'écouteur ou le haut-parleur."""
    return t("{read}; a Bluetooth headset took the call audio back").format(read=detail)


def en_vigueur(evenements, genre, debut, fin):
    """Les lignes `[spike]` de `genre` qui disent l'état entre `debut` et
    `fin`, horloge de l'hôte (clé `hote`) : la dernière reçue jusqu'à
    `debut` compris, dont l'état tient jusqu'à la suivante, puis celles
    reçues strictement entre `debut` et `fin` ; une ligne reçue à `fin`
    dit déjà l'étape suivante. Une ligne `speakerphone` écrite `cleared`
    suit la fin d'un appel et n'en dit rien : elle est écartée."""
    lignes = [e for e in de_genre(evenements, genre) if e.get("by") != "cleared"]
    avant = [e for e in lignes if e.get("hote", 0) <= debut]
    return avant[-1:] + [e for e in lignes if debut < e.get("hote", 0) < fin]


def ligne_de_route(e, route):
    """Vrai quand la ligne `speakerphone` `e` dit le drapeau de la route de
    m3 `route` : sa clé `route`, la route Telecom que l'app voit en
    l'écrivant, vaut ROUTES_TELECOM[route], casse ignorée. Une ligne sans
    clé `route`, celle d'une app plus ancienne, compte toujours."""
    lue = e.get("route")
    return lue is None or str(lue).upper() == ROUTES_TELECOM[route]


def garde_vivante(evenements, instant):
    """Le numéro du garde de l'appel vivant à `instant`, horloge de l'hôte
    (clé `hote`) : la clé `guard` de la dernière ligne `telecom_active`
    reçue jusqu'à `instant` compris qui en porte une ; None sans telle
    ligne, celle d'une app qui ne numérote pas ses gardes."""
    gardes = [
        e["guard"]
        for e in de_genre(evenements, "telecom_active")
        if e.get("hote", 0) <= instant and e.get("guard") is not None
    ]
    return gardes[-1] if gardes else None


def de_la_garde_vivante(e, evenements):
    """Vrai quand la ligne `e` vient du garde de l'appel vivant à sa
    réception (voir `garde_vivante`), faux quand elle vient d'un autre
    garde, None quand la ligne ou l'appel ne porte pas de numéro : un
    second garde ne s'y distingue alors pas de celui de l'appel."""
    garde = e.get("guard")
    vivante = garde_vivante(evenements, e.get("hote", 0))
    if garde is None or vivante is None:
        return None
    return garde == vivante


def lignes_jugees(evenements, route):
    """Les lignes `speakerphone` qui jugent le drapeau de la route de m3
    `route` : écrites pour sa route Telecom (voir `ligne_de_route`) par le
    garde de l'appel vivant ou sans numéro de garde (voir
    `de_la_garde_vivante`)."""
    return [
        e
        for e in de_genre(evenements, "speakerphone")
        if ligne_de_route(e, route) and de_la_garde_vivante(e, evenements) is not False
    ]


def corrections_sans_effet(evenements, route, debut, fin):
    """Les lignes `speakerphone` écrites `ineffective` qui jugent la route
    de m3 `route` (voir `lignes_jugees`), reçues de `debut` compris à `fin`
    exclu, horloge de l'hôte, que ne suit avant `fin` aucune ligne jugée
    au drapeau voulu (levé pour le haut-parleur, baissé ailleurs) : l'app
    y dit qu'elle a corrigé le drapeau et qu'il ne l'est pas resté. La
    suite se lit dans l'ordre de réception, qui départage deux lignes
    reçues au même instant."""
    voulu = route == "speaker"
    lignes = [
        e for e in lignes_jugees(evenements, route) if debut <= e.get("hote", 0) < fin
    ]
    return [
        e
        for i, e in enumerate(lignes)
        if e.get("by") == "ineffective"
        and not any(s.get("on") is voulu for s in lignes[i + 1 :])
    ]


def lignes_hors_route(evenements, route, debut, fin):
    """(autres, etrangeres, inconnues) : les lignes `speakerphone` reçues
    de `debut` compris à `fin` exclu, horloge de l'hôte, qui ne jugent pas
    le drapeau de la route de m3 `route` (voir `lignes_jugees`), hors
    `cleared`, qui suit la fin d'un appel. `autres` : celles du garde de
    l'appel vivant pour une autre route Telecom, celle que Telecom tenait
    à leur écriture. `etrangeres` : celles d'un autre garde, toutes
    routes, celui d'une connexion qui n'est plus l'appel vivant.
    `inconnues` : celles sans numéro de garde pour une autre route, d'une
    app qui ne numérote pas ses gardes : leur garde peut être un second
    garde comme celui de l'appel vivant (voir `de_la_garde_vivante`)."""
    autres, etrangeres, inconnues = [], [], []
    for e in de_genre(evenements, "speakerphone"):
        if not debut <= e.get("hote", 0) < fin or e.get("by") == "cleared":
            continue
        vivante = de_la_garde_vivante(e, evenements)
        if vivante is False:
            etrangeres.append(e)
        elif not ligne_de_route(e, route):
            (autres if vivante else inconnues).append(e)
    return autres, etrangeres, inconnues


def drapeau(e, origine=0.0):
    """La ligne `speakerphone` `e` pour un détail : son état, son `by` et
    son instant t=… compté depuis `origine`."""
    return (
        f"{t('flag on') if e.get('on') else t('flag off')}"
        f" ({e.get('by', '?')}, t={e.get('hote', 0) - origine:.1f} s)"
    )


def condition_haut_parleur(route, lignes, origine=0.0, sans_effet=(), autres=()):
    """La condition du drapeau speakerphone d'AudioManager pendant la
    parole et le silence de l'étape `route` : `lignes`, les lignes
    `speakerphone` de la route de l'étape en vigueur (voir `en_vigueur`
    et `ligne_de_route`), chacune détaillée par `drapeau`, ses instants
    comptés depuis `origine`, l'appel établi, horloge de l'hôte. Le
    drapeau levé force le son de l'appel sur le haut-parleur quelle que
    soit la route de Telecom : il doit l'être à l'étape du haut-parleur,
    et baissé aux autres. `sans_effet`, les corrections de l'app restées
    sans effet pendant l'étape (voir `corrections_sans_effet`), fait
    échouer la condition et s'ajoute au détail avec leurs instants.
    `autres`, les lignes de l'étape que le garde de l'appel vivant écrit
    pour une autre route (voir `lignes_hors_route`), ne jugent rien et
    s'ajoutent au détail avec leur route. Sans ligne de la route ni
    correction sans effet, la condition est informative (None)."""
    voulu = route == "speaker"
    nom = (
        t("{route}: speakerphone on during the step")
        if voulu
        else t("{route}: speakerphone off during the step")
    ).format(route=route)
    if not lignes and not sans_effet:
        detail = t("no speakerphone line from the app (older APK?)")
        tenue = None
    else:
        detail = ", ".join(drapeau(e, origine) for e in lignes)
        if sans_effet:
            detail = t(
                "{read}; the app's speakerphone correction did not take (t={times})"
            ).format(
                read=detail,
                times=", ".join(
                    f"{e.get('hote', 0) - origine:.1f} s" for e in sans_effet
                ),
            )
        tenue = not sans_effet and all(e.get("on") is voulu for e in lignes)
    if autres:
        detail = t("{read}; live call's line for another route: {lines}").format(
            read=detail,
            lines=", ".join(f"{e.get('route')}: {drapeau(e, origine)}" for e in autres),
        )
    return nom, tenue, detail


def condition_autre_garde(route, etrangeres, inconnues, parole, origine=0.0):
    """La condition des lignes `speakerphone` de l'étape `route` que le
    garde de l'appel vivant n'a pas, ou pas sûrement, écrites (voir
    `lignes_hors_route`) ; None quand il n'y en a aucune. Une ligne d'un
    autre garde (`etrangeres`) la fait échouer : ce garde, resté inscrit
    après son appel, règle le drapeau pour une route que l'appel vivant
    n'a pas. Une ligne sans numéro d'une autre route (`inconnues`) la fait
    échouer quand, reçue à partir de `parole`, le début de la parole, elle
    porte le drapeau contraire à l'étape : de là à la fin du silence, le
    drapeau doit être celui de l'étape ; sinon, la condition est
    informative, un second garde n'étant pas écarté. Chaque ligne est
    détaillée par sa route, son numéro de garde (#n) et `drapeau`."""
    if not etrangeres and not inconnues:
        return None
    voulu = route == "speaker"
    nom = t("{route}: speakerphone lines only from the live call's guard").format(
        route=route
    )
    lignes = sorted(etrangeres + inconnues, key=lambda e: e.get("hote", 0))
    detail = ", ".join(
        f"{e.get('route')}"
        + ("" if e.get("guard") is None else f" #{e['guard']}")
        + f": {drapeau(e, origine)}"
        for e in lignes
    )
    if etrangeres:
        return (
            nom,
            False,
            t("{read}; written by a guard other than the live call's").format(
                read=detail
            ),
        )
    if any(e.get("hote", 0) >= parole and e.get("on") is not voulu for e in inconnues):
        return (
            nom,
            False,
            t(
                "{read}; the flag differs from the step during the speech or the silence"
            ).format(read=detail),
        )
    return (
        nom,
        None,
        t(
            "{read}; no guard number (older APK): a second guard is not ruled out"
        ).format(read=detail),
    )


def condition_sco(route, lignes, origine=0.0):
    """La condition, informative, de l'état audio SCO du Bluetooth que
    l'app voit pendant l'étape `route` : `lignes` les lignes `sco` de
    l'app en vigueur (voir `en_vigueur`), chacune avec son instant t=…
    depuis `origine`. La WebView démarre le SCO elle-même par
    AudioManager.startBluetoothSco, hors de l'état que l'app suit : la
    ligne peut dire déconnecté pendant que le son passe par le micro du
    casque, d'où l'information seule."""
    nom = t(
        "{route}: SCO state as seen by the app (the WebView starts SCO itself:"
        " not authoritative)"
    ).format(route=route)
    if not lignes:
        return nom, None, t("no sco line from the app")
    return (
        nom,
        None,
        ", ".join(
            f"{e.get('state', '?')} (t={e.get('hote', 0) - origine:.1f} s)"
            for e in lignes
        ),
    )


def micro_pendant(evenements, debut, fin):
    """Les intervalles entre deux lignes `stats` consécutives du téléphone
    qui recouvrent `[debut, fin]`, horloge de l'hôte, un dict chacun :
    `rms` du micro sur l'intervalle et `niveau` (`srcLevel`) de la ligne
    qui le ferme (voir `micro_telephone`), `fin` sa réception et
    `recouvre`, les secondes communes avec `[debut, fin]`. Une ligne
    `stats` part toutes les 10 s : une phase de 5 s tombe dans un ou deux
    intervalles, et leur part de recouvrement situe la voix."""
    micro = micro_telephone(evenements)
    sortie = []
    for avant, apres in zip(micro, micro[1:]):
        recouvre = min(fin, apres["hote"]) - max(debut, avant["hote"])
        if recouvre > 0:
            sortie.append(
                {
                    "rms": apres["rms"],
                    "niveau": apres["niveau"],
                    "fin": apres["hote"],
                    "recouvre": recouvre,
                }
            )
    return sortie


def detail_micro(intervalles):
    """Le RMS du micro du téléphone pendant la parole, d'après les
    `intervalles` de `micro_pendant`, pour le détail de la condition de
    parole de m3 : chaque RMS avec les secondes de parole qu'il couvre,
    `-` sans `srcE`."""
    if not intervalles:
        return t("phone mic RMS during speech: no stats interval covers it")
    valeurs = ", ".join(
        t("{rms} over {seconds:.1f} s of the speech").format(
            rms="-" if i["rms"] is None else f"{i['rms']:.2e}",
            seconds=i["recouvre"],
        )
        for i in intervalles
    )
    return t("phone mic RMS during speech: {values}").format(values=valeurs)


def condition_son_faible(route, parole):
    """La part, informative, des relevés de parole du pair au-dessus de
    M3_SILENCE : un son arrivé, même sous M3_PAROLE, distingue une voix
    trop faible d'une voix absente."""
    return (
        t("{route}: peer level > {level} in speech samples").format(
            route=route, level=M3_SILENCE
        ),
        None,
        t("{share:.0%} of {count}").format(
            share=part(parole, lambda n: n > M3_SILENCE), count=len(parole)
        ),
    )


def verdict_m4(delta_on, delta_off):
    """m4 : un passage cale sous M4_CALE paquets en M4_DUREE s. Le passage
    OFF est le défaut de l'app : sa condition est Bloquante, sa calée un
    FAIL qui fait échouer m4. Le passage ON est le mode optionnel à
    l'essai : sa calée n'est qu'une information (ABOVE)."""
    return [
        (
            t("switch ON (WebView paused): {packets}+ packets in {seconds} s").format(
                packets=M4_CALE, seconds=M4_DUREE
            ),
            delta_on >= M4_CALE,
            f"+{delta_on}" + (" STALL" if delta_on < M4_CALE else ""),
        ),
        Bloquante(
            (
                t("switch OFF (app default): {packets}+ packets in {seconds} s").format(
                    packets=M4_CALE, seconds=M4_DUREE
                ),
                delta_off >= M4_CALE,
                f"+{delta_off}"
                + (
                    " STALL: " + t("the app default drops the call in background")
                    if delta_off < M4_CALE
                    else ""
                ),
            )
        ),
    ]


def verdict_m5(essais, app="probe"):
    """m5 : `essais` liste de (secondes côté téléphone ou None, secondes
    côté pair ou None). Médianes relevées, cible M5_CIBLE ; un côté
    qu'aucun essai n'a chronométré n'est pas mesuré (tenue None).
    With `app` "call", the peer side counts from the Answer tap instead
    of `am start`."""
    if app == "call":
        cote_pair = t("peer first packet - Answer tap < {target:g} s")
    else:
        cote_pair = t("peer first packet - am start < {target:g} s")
    conditions = []
    for gabarit, rang in (
        (t("phone first_audio - activity_create < {target:g} s"), 0),
        (cote_pair, 1),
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
            conditions.append((nom, None, t("not measured (no run gave a time)")))
    return conditions


def entree_pip(evenements, depuis):
    """La première ligne `pip_mode` portant `active` vrai reçue à partir de
    `depuis` (horloge de l'hôte), ou None : PiP jamais ouvert, ou app qui
    n'écrit pas cette ligne."""
    return next(
        (
            e
            for e in de_genre(evenements, "pip_mode", depuis)
            if e.get("active") is True
        ),
        None,
    )


def _images(e):
    """Le compteur d'images vidéo décodées d'une ligne `stats` :
    `videoFramesDecoded`, à défaut `framesDecoded`, ou None quand la
    valeur n'est pas un nombre (null, booléen, absente)."""
    v = e.get("videoFramesDecoded", e.get("framesDecoded"))
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def images_decodees(evenements, debut, fin):
    """(croissance de `videoFramesDecoded`, secondes couvertes) entre la
    première et la dernière ligne `stats` reçues de `debut` à `fin`
    (horloge de l'hôte) dont le compteur d'images est un nombre (voir
    `_images`) ; les secondes viennent du `t` du téléphone. None sans deux
    telles lignes : champ absent d'une app plus ancienne, null sans vidéo
    entrante, ou intervalle plus court que le pas de 10 s des lignes
    `stats`."""
    lignes = [
        e
        for e in de_genre(evenements, "stats", debut)
        if e.get("hote", 0) <= fin and _images(e) is not None
    ]
    if len(lignes) < 2:
        return None
    premiere, derniere = lignes[0], lignes[-1]
    return (
        _images(derniere) - _images(premiere),
        (derniere["t"] - premiere["t"]) / 1000,
    )


def verdict_m6(entree, bouge, images, action):
    """Les conditions de m6, toutes d'information (tenue None) : `entree`
    vrai quand une ligne `pip_mode` active est venue, `bouge` la réponse
    de l'utilisateur, `images` le rendu de `images_decodees`, `action`
    vrai quand `pip_action` est venue."""
    return [
        (
            t("PiP: pip_mode active seen"),
            None,
            t("yes") if entree else t("PiP not entered"),
        ),
        (t("PiP: the peer's video keeps moving"), None, oui_non(bouge)),
        (
            t("PiP: inbound video framesDecoded grows"),
            None,
            t("not measured")
            if images is None
            else t("+{frames} frames over {seconds:.0f} s").format(
                frames=images[0], seconds=images[1]
            ),
        ),
        (t("PiP: « Hang up » logs pip_action"), None, oui_non(action)),
    ]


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


class Bloquante(tuple):
    """Une condition (nom, tenue, détail) qui bloque même dans une mesure
    qui n'est pas une porte : non tenue, elle se marque FAIL, le bilan de
    sa mesure dit « fail » et le code de sortie vaut 1. Un tuple de trois
    éléments comme toute condition, qui se défait de la même façon."""


def bloque(condition, porte):
    """Vrai quand `condition`, non tenue, fait échouer : dans une porte
    (`porte` vrai) ou Bloquante."""
    return porte or isinstance(condition, Bloquante)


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
        mesure = mesure_audio(self.connexions())
        return mesure["paquets"], mesure["niveau"], mesure["etablie"]


class Logcat:
    """Les lignes `[spike]` du téléphone `serial`, lues de `adb logcat`
    depuis le lancement ; chaque dict reçoit `hote`, l'instant de
    réception (time.monotonic). Garde aussi le dernier état audio reçu
    par le ConnectionService de l'app (voir `etat_audio_app`).

    With `app` "call" (APPS), it reads the `[call]` lines of the phase 1
    app instead, under ETIQUETTES_APPEL, and leaves the `[spike]` ones."""

    def __init__(
        self, serial, popen=subprocess.Popen, clock=time.monotonic, app="probe"
    ):
        self.serial = serial
        self._popen = popen
        self._clock = clock
        self._appel = app == "call"
        self._verrou = threading.Lock()
        self._lignes = []
        self._etat_audio = None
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
            *(f"{e}:V" for e in (ETIQUETTES_APPEL if self._appel else ETIQUETTES)),
            f"{ETIQUETTE_TELECOM}:I",
        ]

    def start(self):
        self._processus = self._popen(
            self.argv(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
        )
        threading.Thread(target=self._lire, daemon=True).start()

    def _lire(self):
        for ligne in self._processus.stdout:
            valeur = (parse_call_line if self._appel else parse_spike_line)(ligne)
            if valeur is not None:
                valeur["hote"] = self._clock()
                with self._verrou:
                    self._lignes.append(valeur)
                continue
            etat = etat_audio_app(ligne)
            if etat is not None:
                with self._verrou:
                    self._etat_audio = etat

    def etat_audio(self):
        """(route, routes offertes) du dernier CallAudioState de l'app, ou
        None avant le premier."""
        with self._verrou:
            return self._etat_audio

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


def type_de_canal(canal, run=subprocess.run):
    """The channel_type of discuss.channel `canal` ("chat", "channel",
    "group"...), or None when no such channel exists."""
    sortie = srv.psql(
        "SELECT channel_type FROM discuss_channel WHERE id = :'canal'",
        db=mb.DB,
        run=run,
        variables={"canal": canal},
    )
    return sortie or None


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
        app="probe",
    ):
        self.pair = pair
        self.logcat = logcat
        self.canal = canal
        self.serial = serial
        #: The app m5 measures (APPS), which picks the m5 of `jouer`.
        self.app = app
        self.run = run
        self._ask = ask
        self._vider = vider
        self.sleep = sleep
        self.clock = clock
        self.lignes = []
        #: Les relevés bruts d'une mesure qui en garde (m1, m3), que main
        #: écrit en JSON à côté de --report ; None sinon.
        self.brut = None
        #: Les indications que main écrit après les conditions.
        self.notes = []
        #: Chaque réponse de l'utilisateur, Entrée comprise : (instant de
        #: l'horloge de l'essai, pris au retour de l'invite, texte de
        #: l'invite ou de la consigne, réponse frappée).
        self.entrees = []

    def dire(self, texte=""):
        print(texte, flush=True)
        self.lignes.append(texte)

    def signaler(self, texte):
        """Une ligne à l'écran seulement, hors du rapport."""
        print(texte, flush=True)

    def demander(self, invite, texte=None):
        """La réponse à `invite`, l'entrée frappée avant elle jetée.
        L'instant du retour s'ajoute à `entrees`, avec `texte`, la
        consigne ou la question sans ses marques, ou `invite` à défaut."""
        self._vider()
        reponse = self._ask(invite)
        self.entrees.append((self.clock(), invite if texte is None else texte, reponse))
        return reponse

    def faire(self, texte):
        """Une consigne à l'utilisateur, `texte` déjà traduit ; rend quand
        il appuie sur Entrée."""
        self.demander(f"\a>>> {texte}\n    {t('[Enter]')} ", texte)

    def oui(self, question):
        """Vrai sur y/yes/o/oui, faux sur n/no/non, dans les deux langues ;
        l'invite montre [y/n] ou [o/n] selon la langue. Toute autre réponse
        affiche un rappel sur sa propre ligne et repose la question.
        `question` arrive déjà traduite."""
        while True:
            reponse = self.demander(f"\a??? {question} {t('[y/n]')} ", question)
            reponse = reponse.strip().lower()
            if reponse in ("y", "o", "yes", "oui"):
                return True
            if reponse in ("n", "no", "non"):
                return False
            self.signaler("    " + t("answer y or n"))

    def patienter(self, secondes, jusqu_a, interrompre=None):
        """Dort `secondes` après avoir annoncé l'attente, `jusqu_a` déjà
        traduit : ce qui est frappé pendant ce temps sera jeté à l'invite
        suivante. Avec `interrompre`, dort par pas d'une seconde au plus
        et rend dès que `interrompre()` est vrai."""
        self.signaler(
            t(
                "waiting until {until} (about {seconds:.0f} s); typing now is ignored"
            ).format(until=jusqu_a, seconds=secondes)
        )
        if interrompre is None:
            self.sleep(secondes)
            return
        fin = self.clock() + secondes
        while not interrompre():
            reste = fin - self.clock()
            if reste <= 0:
                return
            self.sleep(min(1.0, reste))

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
        """Avertit d'une permission du micro accordée une seule fois (voir
        `micro_une_fois`), puis connecte le pair et ouvre le canal."""
        if micro_une_fois(self.adb("shell", "dumpsys", "package", APP).stdout):
            self.dire(
                t(
                    "the microphone permission of {app} is a one-time grant: Android"
                    " may revoke it in the background; in the app's settings choose"
                    " « Allow only while using the app », then run again"
                ).format(app=APP)
            )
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
        """Le pair appelle le canal, puis l'utilisateur répond à la page,
        une fois l'invitation vue dans logcat (voir `invitation_recue`)."""
        depart = self.clock()
        self.pair.run("call", channel_id=self.canal, kind=genre)
        self.invitation_recue(depart)
        self.faire(t("The phone rings: press « Answer last invite » on the page"))
        self.attendre(t("call connected with audio at the peer"), self.connecte, 60)
        self.dire(t("call connected (peer -> phone, {kind})").format(kind=genre))

    def invitation_recue(self, depart):
        """Rend quand une ligne `invite` de l'app, reçue à partir de
        `depart` (pris avant l'appel du pair), porte le canal de l'appel.
        Attend ATTENTE_INVITATION secondes une ligne `invite` sur ce canal,
        sans s'arrêter à celle d'un autre canal (l'app note les invitations
        de tous ses comptes) ; sans elle, raccroche le pair et lève Refus,
        qui nomme les autres canaux reçus s'il y en a. Une app démarrée avant l'Odoo du banc garde son bus
        déconnecté : aucune invitation ne lui parvient, et la page n'a rien
        à répondre."""

        def canaux():
            return [
                e.get("channelId")
                for e in de_genre(self.logcat.evenements(depart), "invite")
            ]

        try:
            self.attendre(
                t("the invitation on the phone"),
                lambda: self.canal in canaux(),
                ATTENTE_INVITATION,
            )
            return
        except Echec:
            recus = canaux()
        try:
            self.pair.run("hangup")
        except Echec:
            pass
        if recus:
            raise Refus(
                t(
                    "the phone received the invitation on channel {received},"
                    " not on the call's channel {channel}: check the account"
                    " and the channel of the page, then run the measure again"
                ).format(received=", ".join(str(c) for c in recus), channel=self.canal)
            )
        raise Refus(
            t(
                "the phone did not receive the invitation within {seconds} s:"
                " the app probably started before the bench; stop it, open it"
                " again on /debug/call-spike with the {account} account, then"
                " run the measure again"
            ).format(seconds=ATTENTE_INVITATION, account=TELEPHONE)
            + f"\n  adb -s {self.serial} shell am force-stop {APP}"
        )

    def raccrocher(self):
        self.pair.run("hangup")
        self.faire(t("Press « Hang up » on the page (if the call is still shown)"))


class Surveillance:
    """L'état du téléphone pendant m1, lu par `dumpsys power`, `dumpsys
    activity activities` et `dumpsys activity processes` de l'app, en
    lecture seule : écran éteint et app hors du premier plan ; pour
    l'étalonnage (`premier_plan` vrai), écran allumé et app au premier
    plan. `releves` garde (instant, veille, activité de l'app reprise,
    état de son processus) de chaque lecture, `violation` le premier
    écart (voir `ecart_etat`). Le fil de l'Echantillonneur et celui des
    questions lisent tous deux : un verrou garde ces deux attributs."""

    def __init__(self, essai, premier_plan=False):
        self.essai = essai
        self.premier_plan = premier_plan
        self.releves = []
        self.violation = None
        self._verrou = threading.Lock()

    def lire(self):
        """(veille, activité de l'app reprise, état de son processus), lus
        maintenant (voir `veille`, `app_au_premier_plan` et
        `processus_app`)."""
        adb = self.essai.adb
        puissance = adb("shell", "dumpsys", "power").stdout
        activites = adb("shell", "dumpsys", "activity", "activities").stdout
        processus = adb("shell", "dumpsys", "activity", "processes", APP).stdout
        return (
            veille(puissance),
            app_au_premier_plan(activites),
            processus_app(processus),
        )

    def verifier(self, instant):
        """Lit l'état à `instant` secondes du début et le garde ; rend la
        première violation relevée, celle-ci ou une plus ancienne, ou None
        tant que l'état a tenu."""
        etat = self.lire()
        ecart = ecart_etat(self.premier_plan, etat, instant)
        with self._verrou:
            self.releves.append((instant, *etat))
            if self.violation is None:
                self.violation = ecart
            return self.violation

    def attendre(self, delai=M1_ATTENTE_ETAT, pas=1.0):
        """Relit l'état tous les `pas` secondes jusqu'à ce qu'il tienne ;
        Refus après `delai` secondes, avec le dernier état lu."""
        e = self.essai
        e.signaler(
            (
                t(
                    "waiting up to {seconds:g} s for the app in the foreground,"
                    " screen on"
                )
                if self.premier_plan
                else t(
                    "waiting up to {seconds:g} s for the screen off, app in the"
                    " background"
                )
            ).format(seconds=delai)
        )
        limite = e.clock() + delai
        while True:
            etat = self.lire()
            if ecart_etat(self.premier_plan, etat, 0) is None:
                return
            if e.clock() >= limite:
                break
            e.sleep(pas)
        if self.premier_plan:
            gabarit = t(
                "the phone was not seen awake with the app in the foreground within"
                " {seconds:g} s (screen: {wakefulness}, app in the foreground:"
                " {foreground}): open /debug/call-spike, keep the screen on, and run"
                " the calibration again"
            )
        else:
            gabarit = t(
                "the phone was not seen asleep with the app in the background within"
                " {seconds:g} s (screen: {wakefulness}, app process: {process}):"
                " press Home, then the power button, and run m1 again"
            )
        raise Refus(
            gabarit.format(
                seconds=delai,
                wakefulness=etat[0] or t("unreadable (dumpsys power)"),
                foreground=oui_non(etat[1]),
                process=etat[2] or t("unreadable (dumpsys activity processes)"),
            )
        )


class Echantillonneur(threading.Thread):
    """Relève les connexions du pair en Releve toutes les `pas` secondes
    et l'âge de la session toutes les FENETRE secondes, de 0 à `duree`
    compris. Avec `surveillance`, vérifie aussi l'état du téléphone toutes
    les M1_CONTROLE secondes et à `duree`, et s'arrête au premier écart ;
    `arreter()` l'arrête au relevé suivant."""

    def __init__(self, essai, duree, pas=1.0, surveillance=None):
        super().__init__(daemon=True)
        self.essai = essai
        self.duree = duree
        self.pas = pas
        self.surveillance = surveillance
        self.debut = None
        self.releves = []
        self.ages = []
        self.erreur = None
        self._arret = threading.Event()

    def arreter(self):
        self._arret.set()

    def run(self):
        e = self.essai
        self.debut = e.clock()
        prochain_age = 0.0
        prochain_controle = 0.0
        try:
            while not self._arret.is_set():
                instant = e.clock() - self.debut
                mesure = mesure_audio(e.pair.connexions())
                self.releves.append(
                    Releve(
                        instant,
                        mesure["paquets"],
                        mesure["niveau"],
                        mesure["energie"],
                        mesure["connexion"],
                    )
                )
                if instant >= prochain_age:
                    self.ages.append((instant, age_session(e.canal, e.run)))
                    prochain_age += FENETRE
                if self.surveillance is not None and (
                    instant >= prochain_controle or instant >= self.duree
                ):
                    while prochain_controle <= instant:
                        prochain_controle += M1_CONTROLE
                    if self.surveillance.verifier(instant) is not None:
                        return
                if instant >= self.duree:
                    return
                e.sleep(min(self.pas, self.duree - instant))
        except (Echec, mb.BenchError) as erreur:
            self.erreur = erreur


def tableau(essai, ech, evenements):
    """Le tableau par fenêtre : paquets du pair, médiane et maximum de
    son niveau, part des relevés au-dessus de M1_NIVEAU, RMS de la
    fenêtre (« restarted » traduit quand le compteur est reparti), RMS du
    micro du téléphone d'après la première ligne `stats` reçue dans la
    fenêtre, âge de la session, lignes `[spike]` reçues (voir
    `resume_evenement`). Chaque colonne est assez large pour son titre et
    ses valeurs dans les deux langues : rien ne décale la suite."""

    def nombre(valeur, forme):
        return "-" if valeur is None else format(valeur, forme)

    micro = micro_telephone(evenements)
    essai.dire(
        f"{t('t (s)'):>6} {t('peer +pkts'):>10} {t('lvl med'):>7}"
        f" {t('lvl max'):>7} {'>' + str(M1_NIVEAU):>5} {'RMS':>9}"
        f" {t('mic RMS'):>9} {t('age (s)'):>7}  {t('phone [spike]')}"
    )
    for f in fenetres(ech.releves):
        debut, fin = f["debut"], f["debut"] + FENETRE
        ages = [a for instant, a in ech.ages if debut <= instant < fin]
        age = "-" if not ages else (t("gone") if ages[0] is None else f"{ages[0]:.0f}")
        dans = [m for m in micro if debut <= m["hote"] - ech.debut < fin]
        resume = " ".join(
            resume_evenement(e)
            for e in evenements
            if debut <= e["hote"] - ech.debut < fin
        )
        rms = t("restarted") if f["remise"] else nombre(f["rms"], ".2e")
        essai.dire(
            f"{debut:>6} {f['delta']:>10} {nombre(f['mediane'], '.3f'):>7}"
            f" {nombre(f['maximum'], '.3f'):>7} {nombre(f['part'], '.0%'):>5}"
            f" {rms:>9} {nombre(dans[0]['rms'] if dans else None, '.2e'):>9}"
            f" {age:>7}  {resume}"
        )


def releves_bruts(ech, evenements, surveillance=None):
    """Les relevés bruts d'un passage, prêts pour JSON : `samples` du pair
    (t, connexion, audioLevel, totalAudioEnergy, packetsReceived), `ages`
    de la session, `phone`, les lignes `[spike]`, leur `hote` ramené en
    secondes depuis le début, et `phone_state`, les lectures de
    `surveillance` (t, wakefulness, foreground, process) quand elle est
    donnée."""
    etats = [] if surveillance is None else list(surveillance.releves)
    return {
        "phone_state": [
            {
                "t": round(instant, 3),
                "wakefulness": v,
                "foreground": devant,
                "process": processus,
            }
            for instant, v, devant, processus in etats
        ],
        "samples": [echantillon_brut(Releve(*r)) for r in ech.releves],
        "ages": [{"t": round(instant, 3), "age": age} for instant, age in ech.ages],
        "phone": [
            {**e, "hote": round(e.get("hote", 0) - ech.debut, 3)} for e in evenements
        ],
    }


def echantillon_brut(releve, origine=0.0):
    """Le Releve `releve` du pair prêt pour JSON, `t` en secondes depuis
    `origine` : t, connexion, audioLevel, totalAudioEnergy,
    packetsReceived."""
    return {
        "t": round(releve.t - origine, 3),
        "connection": None if releve.connexion is None else list(releve.connexion),
        "audioLevel": releve.niveau,
        "totalAudioEnergy": releve.energie,
        "packetsReceived": releve.paquets,
    }


def chemin_brut(rapport, mesure, horodatage):
    """Le fichier JSON des relevés bruts, à côté de `rapport` : son nom
    sans extension, puis `.<mesure>-<horodatage>.json`."""
    return rapport.with_name(f"{rapport.stem}.{mesure}-{horodatage}.json")


def ecouter(essai, debut, duree, premier_plan=False, controler=None, interrompre=None):
    """{minute: bool} : la question de la tonalité, posée aux instants
    M1_QUESTIONS inférieurs à `duree` puis à `duree`, en secondes depuis
    `debut` (horloge de l'essai). Un instant déjà passé est posé sans
    attendre. `controler()`, appelé avant chaque question, lève pour
    arrêter le passage ; `interrompre()` vrai abrège l'attente."""
    question = (
        t("minute {minute:g}: do you hear the 440 Hz tone?")
        if premier_plan
        else t("minute {minute:g}: screen still off, do you hear the 440 Hz tone?")
    )
    entendu = {}
    for instant in [q for q in M1_QUESTIONS if q < duree] + [duree]:
        reste = instant - (essai.clock() - debut)
        if reste > 0:
            essai.patienter(
                reste, t("minute {minute:g}").format(minute=instant / 60), interrompre
            )
        if controler is not None:
            controler()
        entendu[instant / 60] = essai.oui(question.format(minute=instant / 60))
    return entendu


def consigne_m1(premier_plan=False):
    """La consigne de m1, traduite : la source sonore, puis l'état du
    téléphone que le passage exige. La source est une VOIX continue : le
    traitement d'appel du téléphone (annulation d'écho, suppression de
    bruit) retire un son stationnaire et la tonalité que le téléphone
    joue lui-même, si bien qu'ils n'arrivent pas au pair."""
    source = t(
        "Play a continuous VOICE (talk radio, podcast or sung music) from the"
        " computer or another device about 30 cm from the bottom of the phone, at"
        " normal conversation volume, for the whole run; keyboard or room noise,"
        " steady tones (fan, beep) and the phone's own 440 Hz tone do not count"
        " (call processing removes them)."
    )
    if premier_plan:
        etat = t(
            "Calibration run: keep the screen ON and the app visible on"
            " /debug/call-spike (screen timeout longer than the run); DO NOT touch"
            " the phone until the end; answer the questions here. Enter starts the"
            " run"
        )
    else:
        etat = t(
            "Press Enter here, then on the phone: Home, power button, then DO NOT"
            " touch the phone until the end; answer the questions here"
        )
    return f"{source}\n    {etat}"


def mesure_m1(essai, duree, premier_plan=False):
    """m1 et m2 sur un même passage de `duree` secondes. L'horloge part
    quand le téléphone est vu dans l'état du passage (voir Surveillance),
    contrôlé ensuite toutes les M1_CONTROLE secondes et à `duree` par
    l'Echantillonneur, et avant chaque question posée jusqu'à `duree` :
    un écart est un Refus, après le tableau de ce qui a été relevé. Une
    question posée après `duree`, l'utilisateur ayant tardé à répondre à
    la précédente, ne relit plus le téléphone, ni la fin : le passage est
    fini, et ce qui suit ne le juge pas. L'indication sur la source
    sonore suit le seul échec du son reçu parmi les conditions de m1 ;
    celles de m2 n'y comptent pas. `premier_plan` vrai : le passage
    d'étalonnage, écran allumé et app visible. Rend deux blocs, ("m1",
    conditions) et ("m2", conditions) : m2 n'est pas une porte."""
    essai.preparer()
    essai.appel_du_telephone()
    essai.faire(consigne_m1(premier_plan))
    surveillance = Surveillance(essai, premier_plan)
    surveillance.attendre()
    ech = Echantillonneur(essai, duree, surveillance=surveillance)
    ech.start()
    while ech.debut is None:
        essai.sleep(0.05)

    def controler():
        instant = essai.clock() - ech.debut
        if instant <= duree:
            surveillance.verifier(instant)
        if surveillance.violation is not None:
            raise Refus(surveillance.violation)

    def releve():
        evenements = essai.logcat.evenements(ech.debut)
        essai.brut = {
            "foreground": premier_plan,
            **releves_bruts(ech, passage(evenements, duree), surveillance),
        }
        tableau(essai, ech, passage(evenements, duree))
        return evenements

    try:
        entendu = ecouter(
            essai,
            ech.debut,
            duree,
            premier_plan,
            controler,
            lambda: surveillance.violation is not None,
        )
        ech.join()
        if surveillance.violation is not None:
            raise Refus(surveillance.violation)
    except Refus:
        ech.arreter()
        ech.join(5)
        releve()
        raise
    if ech.erreur is not None:
        raise Echec(t("sampling stopped: {error}").format(error=ech.erreur))
    evenements = releve()
    # Le dernier âge relevé, à `duree` : la fin du passage, pas l'instant
    # de la dernière réponse de l'utilisateur.
    finale = ech.ages[-1][1] if ech.ages else None
    conditions = verdict_m1(
        ech.releves, evenements, entendu, finale, duree, premier_plan
    )
    if [nom for nom, ok, _d in conditions if ok is False] == [nom_rms()]:
        essai.notes.append(
            t("no voice detected: check the sound source (see the instruction)")
        )
    m2 = verdict_m2(evenements, [a for _t, a in ech.ages], duree)
    essai.raccrocher()
    return [("m1", conditions), ("m2", m2)]


def description_route(route):
    """La route `route` en clair, pour la question qui la propose ; la
    route Bluetooth a sa propre question (voir `casque_connecte`)."""
    return {
        "earpiece": t(
            "the phone's built-in earpiece at the top of the screen, phone held"
            " against the ear"
        ),
        "speaker": t("the phone's loudspeaker, hands-free"),
        "wired": t("a headset plugged in by cable"),
    }[route]


def absence_route(route):
    """Pourquoi le téléphone n'offre pas la route `route`."""
    return {
        "earpiece": t("the phone has no built-in earpiece"),
        "speaker": t("the phone offers no loudspeaker"),
        "wired": t("no wired headset connected"),
        "bluetooth": t("no Bluetooth headset connected for calls"),
    }[route]


def consigne_parole(route):
    """La consigne de la phase de parole de `route` : où placer le
    téléphone, ce qui se fait AVANT Entrée, puis dans quel micro compter à
    voix haute, sans pause, après Entrée. La parole se relève dès Entrée :
    une voix qui commence en retard, le temps de porter le téléphone à
    l'oreille, ou qui s'interrompt, laisse des relevés muets."""
    return {
        "earpiece": t(
            "Hold the phone to your ear now; then press Enter and count aloud"
            " without stopping for {seconds} s"
        ),
        "speaker": t(
            "Place the phone on the table about 50 cm from you now; then press"
            " Enter and count aloud towards it without stopping for {seconds} s"
        ),
        "wired": t(
            "Place the phone 2 m away and cover its microphone now; then press"
            " Enter and count aloud into the headset microphone without stopping"
            " for {seconds} s"
        ),
        "bluetooth": t(
            "Place the phone 2 m away now; then press Enter and count aloud into"
            " the headset microphone without stopping for {seconds} s"
        ),
    }[route].format(seconds=M3_DUREE)


def relever_route(essai, sdk, releves, debut, route, moment):
    """(route lue, routes offertes, instant) de `lire_route`, l'instant en
    secondes depuis `debut` (horloge de l'essai), pris avant la lecture.
    La lecture s'ajoute à `releves`, la liste des relevés bruts de m3 :
    la route de m3 `route`, `moment` (button, wait ou silence), l'instant,
    la route Telecom lue et les routes offertes."""
    instant = round(essai.clock() - debut, 3)
    lue, offertes = lire_route(essai, sdk)
    releves.append(
        {
            "route": route,
            "moment": moment,
            "t": instant,
            "telecom": lue,
            "offered": None if offertes is None else list(offertes),
        }
    )
    return lue, offertes, instant


def attendre_route(essai, route, relire):
    """(lecture, encore) après la consigne d'appuyer sur le bouton de la
    route `route` : `relire(moment)` rend une lecture (route lue, routes
    offertes, instant), `moment` valant button pour la première, wait
    pour les suivantes. Une lecture lisible autre que ROUTES_TELECOM[route]
    est relue chaque seconde, M3_ATTENTE_ROUTE s au plus, l'attente
    annoncée par une ligne ; elle rend dès que la route demandée se lit.
    La lecture rendue est la dernière ; `encore` est la route lue toujours
    autre au bout de l'attente, None sinon. Une lecture illisible
    n'attend pas : `dumpsys audio` en décide."""
    attendue = ROUTES_TELECOM[route]
    derniere = [relire("button")]
    if derniere[0][0] in (None, attendue):
        return derniere[0], None

    def prise():
        derniere[0] = relire("wait")
        return derniere[0][0] == attendue

    essai.patienter(
        M3_ATTENTE_ROUTE,
        t("Telecom takes the {route} route").format(route=attendue),
        interrompre=prise,
    )
    lue = derniere[0][0]
    return derniere[0], None if lue in (None, attendue) else lue


def lire_route(essai, sdk):
    """(route, routes offertes) de l'appel sur un téléphone d'API `sdk`
    (None : inconnue), None pour ce qui ne se lit pas. Les routes offertes
    et, d'Android 11 à 12, la route viennent du dernier CallAudioState
    que l'app a reçu dans logcat (`Logcat.etat_audio`). À partir de
    SDK_ETAT_ROUTAGE, ou sur une version inconnue, la route de `dumpsys
    telecom` (voir `route_telecom`) passe devant ; avant, ce dump n'en
    porte aucune et n'est pas lu."""
    route, offertes = essai.logcat.etat_audio() or (None, None)
    if sdk is None or sdk >= SDK_ETAT_ROUTAGE:
        telecom = route_telecom(essai.adb("shell", "dumpsys", "telecom").stdout)
        route = telecom or route
    return route, offertes


def bluetooth_offert(essai):
    """Vrai quand le dernier CallAudioState que l'app a reçu (voir
    `Logcat.etat_audio`) offre la route BLUETOOTH, c'est-à-dire qu'un
    casque est connecté pour les appels ; faux quand il ne l'offre pas ;
    None sans CallAudioState."""
    etat = essai.logcat.etat_audio()
    if etat is None:
        return None
    return ROUTES_TELECOM["bluetooth"] in etat[1]


def casque_eteint(essai, route):
    """Vrai quand aucun casque Bluetooth n'est connecté pour les appels
    avant l'étape `route`, ou qu'aucun CallAudioState ne le dit ; un
    casque connecté reprendrait le son de l'appel en pleine étape. Tant
    qu'il l'est, demande de l'éteindre, au plus M3_RAPPELS_CASQUE fois,
    puis relit les routes offertes pendant M3_RETRAIT_CASQUE s au plus ;
    faux quand le casque reste connecté."""
    for _rappel in range(M3_RAPPELS_CASQUE):
        if not bluetooth_offert(essai):
            return True
        essai.faire(
            t(
                "{route}: a Bluetooth headset is connected for calls: switch it"
                " off, then Enter"
            ).format(route=route)
        )
        essai.patienter(
            M3_RETRAIT_CASQUE,
            t("the headset leaves the call"),
            interrompre=lambda: not bluetooth_offert(essai),
        )
    return not bluetooth_offert(essai)


def casque_connecte(essai):
    """L'étape Bluetooth de m3 avant son bouton : None quand l'utilisateur
    n'a pas de casque à tester ; sinon vrai quand la route BLUETOOTH est
    offerte, déjà ou dans les M3_CONNEXION_CASQUE s qui suivent la
    consigne de connecter le casque, faux quand elle ne l'est pas. Sans
    CallAudioState, rien ne se juge et l'étape se joue (vrai)."""
    if not essai.oui(t("Do you have a Bluetooth headset to test?")):
        return None
    if bluetooth_offert(essai):
        return True
    essai.faire(
        t(
            "Switch the headset on and connect it for calls (Settings > Connected"
            " devices > headset ⚙ > Phone calls), then Enter"
        )
    )
    essai.patienter(
        M3_CONNEXION_CASQUE,
        t("the headset is connected for calls"),
        interrompre=lambda: bluetooth_offert(essai) is not False,
    )
    return bluetooth_offert(essai) is not False


def route_jouable(essai, route):
    """(jouable, conditions) de l'étape `route` de m3 : jouable est vrai
    quand elle se joue ; sinon, le rapport dit pourquoi elle est sautée,
    ou les conditions portent l'échec de l'étape Bluetooth dont le casque
    ne s'est pas connecté. Une route absente des routes offertes
    (supportedRouteMask) est sautée, sauf Bluetooth : le casque, éteint au
    début de m3, se connecte à son étape. L'écouteur et le haut-parleur se
    jouent casque Bluetooth éteint (voir `casque_eteint`)."""
    if route == "bluetooth":
        connecte = casque_connecte(essai)
        if connecte is None:
            essai.dire(t("{route}: no headset to test, skipped").format(route=route))
        elif not connecte:
            nom = t("{route}: headset connected for calls").format(route=route)
            return False, [(nom, False, absence_route(route))]
        return bool(connecte), []
    _route, offertes = essai.logcat.etat_audio() or (None, None)
    if offertes is not None and ROUTES_TELECOM[route] not in offertes:
        essai.dire(
            t("{route}: not offered by the phone ({reason}), skipped").format(
                route=route, reason=absence_route(route)
            )
        )
        return False, []
    if not essai.oui(
        t("Do you want to test the {route} route ({description})?").format(
            route=route, description=description_route(route)
        )
    ):
        return False, []
    if route in ("earpiece", "speaker") and not casque_eteint(essai, route):
        essai.dire(
            t("{route}: a Bluetooth headset stays connected for calls, skipped").format(
                route=route
            )
        )
        return False, []
    return True, []


def mesure_m3(essai):
    premiere_entree = len(essai.entrees)
    essai.signaler(
        t(
            "m3 measures your own voice: stop the voice source used for m1"
            " (radio, podcast) before the call"
        )
    )
    essai.faire(
        t(
            "Switch OFF any Bluetooth headset for now: it would take the audio of"
            " the earpiece and speaker steps"
        )
    )
    sdk = version_sdk(essai.adb("shell", "getprop", "ro.build.version.sdk").stdout)
    depart = essai.clock()
    essai.preparer()
    essai.appel_du_telephone()
    debut = essai.clock()
    releves = []
    bruts = []
    essai.brut = {"routes": releves, "steps": bruts}
    #: Une liste de conditions par route sautée ou échouée avant son
    #: bouton, un dict (voir `etape_m3`) par route jouée, que complètent
    #: les lignes `[spike]` reçues à la fin.
    blocs = []
    for route in ROUTES:
        jouable, echecs = route_jouable(essai, route)
        blocs.append(echecs)
        if not jouable:
            continue

        def relever(moment, route=route):
            return relever_route(essai, sdk, releves, debut, route, moment)

        debut_etape = essai.clock()
        essai.faire(t("Press the {route} button on the page").format(route=route))
        (apres_bouton, offertes, instant_bouton), encore = attendre_route(
            essai, route, relever
        )
        jeton = None
        if apres_bouton is None:
            jeton, ligne = communication_device(
                essai.adb("shell", "dumpsys", "audio").stdout
            )
            essai.dire(
                t("{route}: dumpsys says {line}").format(
                    route=route, line=ligne or t("nothing about communication")
                )
            )
        else:
            essai.dire(
                t("{route}: Telecom route {actual}, offered: {offered}").format(
                    route=route,
                    actual=apres_bouton,
                    offered=", ".join(offertes or ()) or "?",
                )
            )
        entendu = essai.oui(
            t("Do you hear the tone on the {route} only?").format(route=route)
        )
        essai.faire(consigne_parole(route))
        debut_parole = essai.clock()
        parole = releve_niveaux(essai, M3_DUREE)
        fin_parole = essai.clock()
        essai.faire(
            t(
                "Now stop any other sound source and stay silent for {seconds} s"
                " after Enter; the peer's tone keeps playing, that is expected"
            ).format(seconds=M3_DUREE)
        )
        debut_silence = essai.clock()
        silence = releve_niveaux(essai, M3_DUREE)
        fin_silence = essai.clock()
        apres_silence, _offertes, instant_silence = relever("silence")
        resultat = verdict_m3_route(
            route,
            entendu,
            [r.niveau for r in parole],
            [r.niveau for r in silence],
            jeton,
            (apres_bouton, apres_silence),
            (instant_bouton, instant_silence),
            encore,
        )
        if route == "bluetooth" and resultat[-1][1] is not True and not tenu(resultat):
            essai.dire(indice_bluetooth(sdk))
        blocs.append(
            {
                "route": route,
                "debut": debut_etape,
                "bornes": (debut_parole, fin_parole, debut_silence, fin_silence),
                "parole": parole,
                "silence": silence,
                "jeton": jeton,
                "conditions": resultat,
            }
        )
    etapes = [b for b in blocs if isinstance(b, dict)]
    if etapes:
        derniere = etapes[-1]["bornes"][1]
        essai.patienter(
            FENETRE + STATS_JEU_MS / 1000,
            t("the phone's stats line after the last speech arrives"),
            interrompre=lambda: bool(
                de_genre(essai.logcat.evenements(depart), "stats", derniere)
            ),
        )
    evenements = essai.logcat.evenements(depart)
    conditions = []
    for bloc in blocs:
        if isinstance(bloc, dict):
            conditions += etape_m3(bloc, evenements, debut)
            bruts.append(etape_brute(bloc, evenements, debut))
        else:
            conditions += bloc
    essai.brut["phone"] = [relatif(e, debut) for e in evenements]
    essai.brut["enters"] = [
        {"t": round(instant - debut, 3), "prompt": texte, "answer": reponse}
        for instant, texte, reponse in essai.entrees[premiere_entree:]
    ]
    essai.raccrocher()
    return conditions


def etape_m3(etape, evenements, origine):
    """Les conditions d'une route jouée de m3, celles de `verdict_m3_route`
    complétées par les lignes `[spike]` du téléphone, `evenements`, la clé
    `hote` sur l'horloge de l'essai. `etape` est un dict : `route`,
    `debut` (avant la consigne du bouton), `bornes` (début et fin de la
    parole, début et fin du silence), `parole` et `silence` (les relevés
    du pair, Releve sur l'horloge de l'essai), `jeton` (le périphérique de
    communication de `dumpsys audio`, ou None), `conditions` (celles de
    `verdict_m3_route`).
    S'ajoutent : au détail de la parole, le RMS du micro du téléphone
    pendant la parole (voir `detail_micro`) ; à l'étape Bluetooth, la part
    des relevés de parole au-dessus de M3_SILENCE ; le drapeau
    speakerphone de la route de l'étape du début de la parole à la fin du
    silence, après la bascule du bouton, jugé sur les lignes du garde de
    l'appel vivant pour la route de l'étape (voir `lignes_jugees`), que
    fait échouer une correction sans effet de l'app dans l'étape, bouton
    compris, qu'aucune ligne jugée au bon drapeau ne suit (voir
    `corrections_sans_effet`) ; quand l'étape en a, la condition des
    lignes d'un autre garde ou sans numéro d'une autre route (voir
    `condition_autre_garde`) ; à l'étape Bluetooth, l'état SCO que voit
    l'app sur toute l'étape, bouton compris. Les instants t=… se comptent depuis `origine`, l'appel
    établi."""
    route = etape["route"]
    ton, parle, tait, prise = etape["conditions"]
    debut_parole, fin_parole, _debut_silence, fin = etape["bornes"]
    micro = detail_micro(micro_pendant(evenements, debut_parole, fin_parole))
    sortie = [ton, (parle[0], parle[1], f"{parle[2]}; {micro}")]
    if route == "bluetooth":
        sortie.append(condition_son_faible(route, [r.niveau for r in etape["parole"]]))
    haut_parleur = en_vigueur(
        lignes_jugees(evenements, route), "speakerphone", debut_parole, fin
    )
    sans_effet = corrections_sans_effet(evenements, route, etape["debut"], fin)
    autres, etrangeres, inconnues = lignes_hors_route(
        evenements, route, etape["debut"], fin
    )
    sortie += [
        tait,
        prise,
        condition_haut_parleur(route, haut_parleur, origine, sans_effet, autres),
    ]
    garde = condition_autre_garde(route, etrangeres, inconnues, debut_parole, origine)
    if garde is not None:
        sortie.append(garde)
    if route == "bluetooth":
        sco = en_vigueur(evenements, "sco", etape["debut"], fin)
        sortie.append(condition_sco(route, sco, origine))
    return sortie


def relatif(e, origine):
    """La ligne `[spike]` `e`, sa clé `hote` ramenée en secondes depuis
    `origine`, pour les relevés bruts."""
    return {**e, "hote": round(e.get("hote", 0) - origine, 3)}


def etape_brute(etape, evenements, origine):
    """Les relevés bruts d'une route jouée de m3 (voir `etape_m3`), prêts
    pour JSON, les instants en secondes depuis `origine` : `start` (avant
    la consigne du bouton), `speech_window` et `silence_window` (début,
    au retour de l'Entrée de la consigne, et fin de chaque phase),
    `speech` et `silence` (les relevés du pair, un à un, comme ceux de m1 :
    voir `echantillon_brut`), `phone_mic` (voir `micro_pendant`),
    `speakerphone` et `sco` (les lignes de l'app en vigueur pendant
    l'étape, bouton compris, toutes routes) et `device` (le périphérique
    de communication de `dumpsys audio`, lu quand la route Telecom ne se
    lit pas, None sinon) : assez pour que `rejuger_m3` refasse le
    verdict."""

    def fenetre(debut, fin):
        return [round(debut - origine, 3), round(fin - origine, 3)]

    debut_parole, fin_parole, debut_silence, fin = etape["bornes"]
    micro = micro_pendant(evenements, debut_parole, fin_parole)
    return {
        "route": etape["route"],
        "device": etape.get("jeton"),
        "start": round(etape["debut"] - origine, 3),
        "speech_window": fenetre(debut_parole, fin_parole),
        "silence_window": fenetre(debut_silence, fin),
        "speech": [echantillon_brut(r, origine) for r in etape["parole"]],
        "silence": [echantillon_brut(r, origine) for r in etape["silence"]],
        "phone_mic": [
            {
                "rms": i["rms"],
                "srcLevel": i["niveau"],
                "end": round(i["fin"] - origine, 3),
                "overlap": round(i["recouvre"], 3),
            }
            for i in micro
        ],
        "speakerphone": [
            relatif(e, origine)
            for e in en_vigueur(evenements, "speakerphone", etape["debut"], fin)
        ],
        "sco": [
            relatif(e, origine)
            for e in en_vigueur(evenements, "sco", etape["debut"], fin)
        ],
    }


def releve_brut(echantillon):
    """Le Releve d'un relevé du pair des relevés bruts, l'inverse de
    `echantillon_brut` ; un audioLevel absent vaut 0."""
    connexion = echantillon.get("connection")
    return Releve(
        echantillon.get("t", 0.0),
        echantillon.get("packetsReceived"),
        echantillon.get("audioLevel") or 0.0,
        echantillon.get("totalAudioEnergy"),
        None if connexion is None else tuple(connexion),
    )


def lectures_route(lectures, route):
    """(telecom, instants, encore) de l'étape `route` de m3, tirés des
    lectures de route des relevés bruts (voir `relever_route`) tels que
    `mesure_m3` les passe à `verdict_m3_route` : la dernière lecture
    d'après le bouton (moment button ou wait, voir `attendre_route`) et
    celle d'après le silence, leurs instants, et la route lue en dernier
    après le bouton quand elle est lisible et autre que la route
    demandée."""
    de_route = [r for r in lectures if r.get("route") == route]
    bouton = [r for r in de_route if r.get("moment") in ("button", "wait")]
    silence = [r for r in de_route if r.get("moment") == "silence"]
    choisies = bouton[-1:] + silence[-1:]
    derniere = bouton[-1].get("telecom") if bouton else None
    return (
        tuple(r.get("telecom") for r in choisies),
        tuple(r.get("t", 0.0) for r in choisies),
        None if derniere in (None, ROUTES_TELECOM[route]) else derniere,
    )


def reponse_tonalite(entrees, debut, debut_parole):
    """La réponse à la question de la tonalité de l'étape de m3 commencée
    à `debut`, avant la consigne de son bouton, lue dans les entrées des
    relevés bruts (`t`, `prompt`, `answer`) : la consigne de parole est la
    dernière entrée reçue au plus tard à `debut_parole`, à l'arrondi près,
    et seule la question de la tonalité, reposée tant que la réponse n'est
    ni oui ni non (voir `Essai.oui`), se répond ainsi entre le bouton et
    elle ; la dernière réponse oui ou non, dans l'une ou l'autre langue,
    est la sienne. None quand aucune ne se lit."""
    avant = [e for e in entrees if debut <= e.get("t", 0.0) <= debut_parole + 0.01]
    for e in reversed(avant[:-1]):
        reponse = str(e.get("answer", "")).strip().lower()
        if reponse in ("y", "o", "yes", "oui"):
            return True
        if reponse in ("n", "no", "non"):
            return False
    return None


def rejuger_m3(brut):
    """Les conditions de m3 refaites des relevés bruts `brut`, le JSON
    qu'écrit main à côté de --report, sans téléphone ni pair : les étapes
    (`steps`, voir `etape_brute`), les lectures de route (`routes`), les
    lignes `[spike]` (`phone`) et les entrées (`enters`), leurs instants
    en secondes depuis l'appel établi, l'origine de tous les t=…. Seules
    les routes jouées y laissent une étape : une route sautée ou un casque
    jamais connecté n'est pas rejugé. Sans réponse lisible à la question
    de la tonalité, sa condition devient informative."""
    evenements = brut.get("phone", [])
    conditions = []
    for etape in brut.get("steps", []):
        route = etape["route"]
        debut_parole, fin_parole = etape["speech_window"]
        debut_silence, fin_silence = etape["silence_window"]
        parole = [releve_brut(e) for e in etape.get("speech", [])]
        silence = [releve_brut(e) for e in etape.get("silence", [])]
        telecom, instants, encore = lectures_route(brut.get("routes", []), route)
        debut = etape.get("start", debut_parole)
        entendu = reponse_tonalite(brut.get("enters", []), debut, debut_parole)
        resultat = verdict_m3_route(
            route,
            entendu,
            [r.niveau for r in parole],
            [r.niveau for r in silence],
            etape.get("device"),
            telecom,
            instants,
            encore,
        )
        if entendu is None:
            resultat[0] = (resultat[0][0], None, t("not read"))
        bloc = {
            "route": route,
            "debut": debut,
            "bornes": (debut_parole, fin_parole, debut_silence, fin_silence),
            "parole": parole,
            "silence": silence,
            "jeton": etape.get("device"),
            "conditions": resultat,
        }
        conditions += etape_m3(bloc, evenements, 0.0)
    return conditions


def ligne_condition(condition, porte=True):
    """La ligne du bilan d'une condition (nom, tenue, détail) : sa marque
    PASS, FAIL ou info, son nom et son détail. Hors d'une porte (`porte`
    faux), une condition non tenue et non Bloquante se marque ABOVE et
    finit par « above target (info) » : elle informe, elle ne fait pas
    échouer."""
    nom, ok, detail = condition
    if ok is False and not bloque(condition, porte):
        return f"- ABOVE {nom}: {detail} — {t('above target (info)')}"
    marque = {True: "PASS", False: "FAIL", None: "info"}[ok]
    return f"- {marque} {nom}: {detail}"


def bilan_mesure(mesure, conditions):
    """La ligne de bilan de `mesure` jouée jusqu'au bout : « pass » quand
    ses conditions tiennent, sinon « fail » pour une porte (PORTES) ou
    quand une condition Bloquante échoue, et « above target (info) »
    pour une autre mesure."""
    if tenu(conditions):
        gabarit = t("{measure}: pass")
    elif not bloquantes_tenues(mesure, conditions):
        gabarit = t("{measure}: fail")
    else:
        gabarit = t("{measure}: above target (info)")
    return gabarit.format(measure=mesure)


def bloquantes_tenues(mesure, conditions):
    """Vrai quand aucune condition de `mesure` qui bloque (voir `bloque`)
    n'échoue : toutes celles d'une porte, les Bloquante d'une autre."""
    porte = mesure in PORTES
    return tenu([c for c in conditions if bloque(c, porte)])


def code_sortie(blocs):
    """0 quand chaque condition qui bloque de `blocs`, des (mesure,
    conditions), tient : celles d'une porte, et les Bloquante d'une autre
    mesure ; 1 sinon."""
    return 0 if all(bloquantes_tenues(m, c) for m, c in blocs) else 1


def rejuger(chemin, rapport=None):
    """Le code de sortie de --rejudge : le verdict de m3 refait des
    relevés bruts du fichier `chemin` (voir `rejuger_m3`), ses conditions
    affichées comme celles d'un passage, puis ajoutées à `rapport` quand
    il est donné ; rien d'autre ne s'écrit. 2 quand le fichier ne se lit
    pas ou ne porte pas les relevés de m3."""
    try:
        brut = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(t("refused: {error}").format(error=e), flush=True)
        return 2
    if not isinstance(brut, dict) or brut.get("measure") != "m3":
        probleme = t("{path} holds no m3 raw samples").format(path=chemin)
        print(t("refused: {error}").format(error=probleme), flush=True)
        return 2
    conditions = rejuger_m3(brut)
    code = 0 if tenu(conditions) else 1
    bilan = t("{measure}: pass") if code == 0 else t("{measure}: fail")
    lignes = [
        t("## {measure} (GATE) — rejudged from {path}").format(
            measure="m3", path=chemin
        ),
        "",
        *(ligne_condition(c) for c in conditions),
        bilan.format(measure="m3"),
    ]
    print("\n".join(lignes), flush=True)
    if rapport is not None:
        with rapport.open("a", encoding="utf-8") as f:
            f.write("\n".join(lignes) + "\n\n")
    return code


def indice_bluetooth(sdk):
    """Ce qu'il faut vérifier quand la route Bluetooth n'a pas été prise,
    selon la version d'API `sdk` (None : inconnue). BLUETOOTH_CONNECT
    n'existe qu'à partir de SDK_BLUETOOTH_CONNECT ; avant, la route ne
    dépend que du casque connecté avec son profil d'appel (HFP)."""
    if sdk is not None and sdk >= SDK_BLUETOOTH_CONNECT:
        return t(
            "bluetooth failed: grant BLUETOOTH_CONNECT by hand"
            " (Settings > Apps > permissions) and run m3 again"
        )
    return t(
        "Bluetooth route not taken: check the headset is connected for calls (HFP)"
    )


def releve_niveaux(essai, duree, pas=0.25):
    """Les relevés du pair pendant `duree` secondes, tous les `pas`
    secondes, en Releve comme ceux de m1 (voir `mesure_audio`), sauf `t`,
    l'instant de l'horloge de l'essai pris avant la lecture."""
    releves = []
    limite = essai.clock() + duree
    while essai.clock() < limite:
        instant = essai.clock()
        mesure = mesure_audio(essai.pair.connexions())
        releves.append(
            Releve(
                instant,
                mesure["paquets"],
                mesure["niveau"],
                mesure["energie"],
                mesure["connexion"],
            )
        )
        essai.sleep(pas)
    return releves


def passage_arriere_plan(essai, consigne):
    """Un passage de m4 : `consigne` (déjà traduite), puis M4_DUREE
    secondes à partir d'Entrée. Rend (paquets reçus par le pair pendant
    ces secondes, (instant où la consigne s'affiche, fin du passage)) :
    les gestes de la consigne, bascule et Accueil, se font AVANT Entrée,
    si bien que leurs lignes se cherchent dès l'affichage."""
    affichee = essai.clock()
    essai.faire(consigne)
    avant = essai.pair.audio()[0]
    essai.patienter(
        M4_DUREE, t("the end of the {seconds} s run").format(seconds=M4_DUREE)
    )
    return essai.pair.audio()[0] - avant, (affichee, essai.clock())


def preuves_pause(evenements, debut, fin):
    """Les genres, triés, des lignes `[spike]` reçues (clé `hote`) de
    `debut` à `fin` qui disent la WebView en pause : `webview_pause`,
    écrite par onPause quand Accueil quitte l'app, ou `pause_webview`
    portant `pause` vrai, écrite par la bascule de la page."""
    return sorted(
        {
            e["kind"]
            for e in evenements
            if debut <= e.get("hote", 0) <= fin
            and (
                e.get("kind") == "webview_pause"
                or (e.get("kind") == "pause_webview" and e.get("pause") is True)
            )
        }
    )


def mesure_m4(essai):
    essai.preparer()
    essai.appel_du_telephone()
    on, (affichee, fin_on) = passage_arriere_plan(
        essai,
        t(
            "Set « Pause WebView: on », press Home then the power button;"
            " Enter starts {seconds} s"
        ).format(seconds=M4_DUREE),
    )
    pauses = preuves_pause(essai.logcat.evenements(affichee), affichee, fin_on)
    essai.dire(
        t("ON run: +{packets} packets, WebView pause logged: {logged}").format(
            packets=on, logged=", ".join(pauses) if pauses else t("no")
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


def arreter_app(essai, n, delai=M5_ARRET):
    """Arrête l'app par `am force-stop`, puis attend, `delai` secondes au
    plus, que `pidof` ne trouve plus son processus ; Refus quand adb
    échoue ou que le processus survit. Annonce l'arrêt de l'essai `n` à
    l'écran."""
    arret = essai.adb("shell", "am", "force-stop", APP)
    if arret.returncode != 0:
        raise Refus(
            t("am force-stop {app} failed: {error}").format(
                app=APP, error=(arret.stderr or arret.stdout or "").strip()
            )
        )

    def disparu():
        trouve = essai.adb("shell", "pidof", APP)
        return trouve.returncode != 0 and not (trouve.stdout or "").strip()

    try:
        essai.attendre(t("app process gone after am force-stop"), disparu, delai)
    except Echec as e:
        raise Refus(
            t(
                "the process of {app} is still alive {seconds:g} s after"
                " am force-stop: no cold start can be measured"
            ).format(app=APP, seconds=delai)
        ) from e
    essai.signaler(
        t("run {run}/{runs}: app stopped (am force-stop)").format(run=n, runs=M5_ESSAIS)
    )


def pair_dans_l_appel(essai):
    """Met le pair dans l'appel du canal quand il n'y est pas ; vrai
    quand il a fallu l'y mettre. `call` bascule l'appel (toggleCall) :
    joué sur un pair déjà dans l'appel, il l'en ferait sortir, d'où la
    lecture de `state` d'abord."""
    if essai.pair.run("state").get("channelId") == essai.canal:
        return False
    essai.pair.run("call", channel_id=essai.canal, kind="voice")
    return True


def mesure_m5(essai):
    """Cinq démarrages à froid, l'app arrêtée par le script avant chacun
    (voir l'en-tête) ; rend les conditions de `verdict_m5`."""
    essai.preparer()
    essai.faire(
        t(
            "Do not press Call during m5: the script stops and restarts the app"
            " {runs} times; keep the phone unlocked and the screen on"
        ).format(runs=M5_ESSAIS)
    )
    essais = []
    for n in range(1, M5_ESSAIS + 1):
        arreter_app(essai, n)
        if pair_dans_l_appel(essai) and n > 1:
            essai.dire(t("the peer had left the call: it calls again"))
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


def processus_vivant(essai):
    """True when `pidof` finds the process of APP."""
    trouve = essai.adb("shell", "pidof", APP)
    return trouve.returncode == 0 and bool((trouve.stdout or "").strip())


def fermer_activite(essai, n, retours=M5_RETOURS):
    """Closes the activity of APP and keeps its process: Back, one press a
    second, until `dumpsys activity activities` lists no activity of APP
    (activite_ouverte), `retours` presses at most. Returns the number of
    presses, 0 when the activity was already closed. Refus when the
    process is not running at a read (pidof), when dumpsys fails, or when
    the activity outlives the presses. Announces the close of run `n` on
    screen."""
    for appui in range(retours + 1):
        if not processus_vivant(essai):
            raise Refus(
                t(
                    "the process of {app} is not running: m5 --app call needs it"
                    " alive behind a closed activity; open the app on the"
                    " {account} account, an APK with voice calls on"
                    " (CALL_VOICE=1), then run m5 again"
                ).format(app=APP, account=TELEPHONE)
            )
        lecture = essai.adb("shell", "dumpsys", "activity", "activities")
        if lecture.returncode != 0:
            raise Refus(
                t("dumpsys activity activities failed: {error}").format(
                    error=(lecture.stderr or lecture.stdout or "").strip()
                )
            )
        if not activite_ouverte(lecture.stdout):
            essai.signaler(
                t("run {run}/{runs}: app activity closed, process alive").format(
                    run=n, runs=M5_ESSAIS
                )
            )
            return appui
        if appui == retours:
            break
        essai.adb("shell", "input", "keyevent", "KEYCODE_BACK")
        essai.sleep(1.0)
    raise Refus(
        t(
            "the activity of {app} is still open after {count} Back presses:"
            " bring the app to its first screen, then run m5 again"
        ).format(app=APP, count=retours)
    )


def ecoute_native(evenements):
    """The `watch` lines of `evenements` whose state is `native` with at
    least one account: the native call watch owns the bus of the
    voice-callable accounts the page handed over."""
    return [
        e
        for e in de_genre(evenements, "watch")
        if e.get("state") == "native"
        and isinstance(e.get("accounts"), int)
        and e["accounts"] > 0
    ]


def socket_natif_ouvert(evenements):
    """The `watch_socket` lines of `evenements` whose event is `open`: a
    native socket of the call watch connected to an account's bus."""
    return [e for e in de_genre(evenements, "watch_socket") if e.get("event") == "open"]


def etat_ecoute(evenements):
    """The lines of `evenements` that tell the call watch's state now: the
    last `watch` line, then the last `watch_socket` line of each account.
    A takeover read from the start of the logcat counts only while no
    later line undid it."""
    montres = de_genre(evenements, "watch")[-1:]
    sockets = {}
    for e in de_genre(evenements, "watch_socket"):
        sockets[e.get("acct")] = e
    return montres + list(sockets.values())


def attendre_ecoute_native(essai, depuis, delai=M5_ECOUTE):
    """Waits until the logcat lines read since `depuis` hold a native
    watch (ecoute_native), then an open native socket
    (socket_natif_ouvert), both within `delai` seconds of the call.

    `watch` `native` is written as the watch takes over, before its
    socket subscribes: the two refusals tell a watch that never took over
    (an APK without native ringing, or no voice-callable account handed
    over by the page) from a socket that does not open.

    `depuis` None is an activity already closed before the run: the
    takeover happened earlier, so the lines are read from the start of
    the logcat, and only the watch's state now counts (etat_ecoute)."""
    limite = essai.clock() + delai

    def lues():
        if depuis is None:
            return etat_ecoute(essai.logcat.evenements(None))
        return essai.logcat.evenements(depuis)

    try:
        essai.attendre(
            "watch native",
            lambda: ecoute_native(lues()),
            delai,
            0.2,
        )
    except Echec:
        if depuis is None:
            raise Refus(
                t(
                    "the activity of {app} was already closed before m5 pressed"
                    " Back, and no native call watch read since the bench"
                    " started owns the bus now: open the app on the {account}"
                    " account, then run m5 again"
                ).format(app=APP, account=TELEPHONE)
            ) from None
        raise Refus(
            t(
                "the native call watch did not take over within {seconds} s of"
                " the activity closing: the APK has no native ringing, or the"
                " page handed it no voice-callable account; open the app on"
                " the {account} account, an APK of the phase 1 app with native"
                " ringing, then run m5 again"
            ).format(seconds=delai, account=TELEPHONE)
        ) from None
    try:
        essai.attendre(
            "watch_socket open",
            lambda: socket_natif_ouvert(lues()),
            max(0.0, limite - essai.clock()),
            0.2,
        )
    except Echec:
        raise Refus(
            t(
                "the native call watch took over but opened no socket within"
                " {seconds} s of the activity closing: the phone does not reach"
                " the server, or the session of the {account} account is no"
                " longer valid; open the app on that account, then run m5 again"
            ).format(seconds=delai, account=TELEPHONE)
        ) from None


def lire_ecran(essai):
    """The text of a `uiautomator dump` of the phone's screen, "" when it
    fails (an animation in progress); the dump file is removed after."""
    essai.adb("shell", "uiautomator", "dump", CONTENU_UI)
    try:
        return essai.adb("shell", "cat", CONTENU_UI).stdout or ""
    finally:
        essai.adb("shell", "rm", "-f", CONTENU_UI)


def toucher_repondre(essai, delai=ATTENTE_INVITATION):
    """Opens the notification shade, reads the screen until two reads in
    a row place the Answer of the app's call notification at the same
    point (bouton_repondre), `delai` seconds at most, then taps it there.
    Returns the host instant (essai.clock) taken just before the tap.

    Two reads that agree keep the tap off a shade that still moves: the
    point of an older read could fall on Decline. Without an Answer, the
    shade closes, the peer hangs up and Refus says what the app needs."""
    essai.adb("shell", "cmd", "statusbar", "expand-notifications")
    limite = essai.clock() + delai
    precedent = None
    while True:
        point = bouton_repondre(lire_ecran(essai))
        if point is not None and point == precedent:
            instant = essai.clock()
            essai.adb("shell", "input", "tap", str(point[0]), str(point[1]))
            return instant
        precedent = point
        if essai.clock() > limite:
            break
        essai.sleep(0.5)
    essai.adb("shell", "cmd", "statusbar", "collapse")
    try:
        essai.pair.run("hangup")
    except Echec:
        pass
    raise Refus(
        t(
            "no call notification with « Répondre » within {seconds} s: the APK"
            " must turn voice calls on (CALL_VOICE=1), and the app must have"
            " started after the bench, on the {account} account; then run m5"
            " again"
        ).format(seconds=delai, account=TELEPHONE)
    )


def mesure_m5_appel(essai):
    """m5 of the phase 1 app (`--app call`), five cold answers; returns
    the conditions of `verdict_m5`.

    Each run closes the app's activity with its process alive
    (fermer_activite), waits for the native call watch that rings while
    no page owns the bus, read since the run's first Back, or as it
    stands now when the activity was already closed
    (attendre_ecoute_native), lets the peer drop its last connection
    (liberer), has the peer ring the phone's account, then taps
    « Répondre » in the app's call notification (toucher_repondre).
    That Answer creates the activity: native code accepts an Answer
    intent only with its per-process key and for the call it holds, so
    no `am start` can stand for it. The phone side is `first_audio -
    activity_create` of the `[call]` lines (etapes_appel), whose other
    kinds are shown per run; the peer side, the first packet on a new
    connection after the tap. The peer hangs up after each run, which
    ends the call of a chat channel on the phone; ouvrir refuses any
    other channel. A run with `activity_create` and no line of the page,
    or with no `activity_create` at all, adds a note on why."""
    essai.preparer()
    essai.faire(
        t(
            "m5 of the phase 1 app: open the app on the {account} account, an"
            " APK with voice calls on (CALL_VOICE=1), keep the phone unlocked"
            " and the screen on, then leave it: the script closes the app, the"
            " peer rings it and the script answers in the notification, {runs}"
            " times"
        ).format(account=TELEPHONE, runs=M5_ESSAIS)
    )
    essais = []
    sans_page = sans_creation = False
    for n in range(1, M5_ESSAIS + 1):
        depuis = essai.clock()
        appuis = fermer_activite(essai, n)
        attendre_ecoute_native(essai, depuis if appuis else None)
        if essai.pair.run("state").get("channelId") == essai.canal:
            essai.pair.run("hangup")
        connues = liberer(essai)
        essai.pair.run("call", channel_id=essai.canal, kind="voice")
        t0 = toucher_repondre(essai)
        try:
            essai.attendre(
                t("peer audio on a new connection after the Answer tap"),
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
        except Echec:
            pass
        cote_tel, etapes = etapes_appel(essai.logcat.evenements(t0))
        if not de_genre(essai.logcat.evenements(t0), "activity_create"):
            sans_creation = True
        elif not etapes:
            sans_page = True
        essai.dire(
            t("run {run}: phone {phone}, peer {peer}").format(
                run=n,
                phone=t("n/a") if cote_tel is None else f"{cote_tel:.2f} s",
                peer=t("n/a") if cote_pair is None else f"{cote_pair:.2f} s",
            )
        )
        if etapes:
            essai.dire(
                "  [call] " + ", ".join(f"{g} +{s:.2f} s" for g, s in etapes.items())
            )
        essais.append((cote_tel, cote_pair))
        essai.pair.run("hangup")
        essai.sleep(5)
    if sans_page:
        essai.notes.append(
            t(
                "the phone wrote activity_create and no [call] line of the page:"
                " the page writes its timing lines in a development web build only"
            )
        )
    if sans_creation:
        essai.notes.append(
            t(
                "no activity_create after the Answer tap: the APK is not a debug"
                " build, or the Answer reached an activity still open"
            )
        )
    return verdict_m5(essais, app="call")


def mesure_m6(essai):
    """Appel vidéo du pair, puis PiP (voir l'en-tête) ; rend les
    conditions de `verdict_m6`. Les lignes `stats` se comptent de l'entrée
    en PiP, la ligne `pip_mode` ou à défaut le retour de la consigne, à
    `pip_action` ou à défaut la fin de son attente."""
    essai.preparer()
    essai.appel_du_pair("video")
    t0 = essai.clock()
    essai.faire(
        t(
            "Press PiP on the page: the app shrinks to a small window that"
            " shows only the peer's video"
        )
    )
    apres_consigne = essai.clock()
    # La description est la mire de la caméra factice de Chromium, que
    # filme le pair (--use-fake-device-for-media-stream sans fichier vidéo).
    bouge = essai.oui(
        t(
            "Does the peer's video keep moving in the small window? The peer"
            " sends Chromium's test camera: a light-green disc that fills round"
            " like a clock hand, under a running clock and frame counter, on a"
            " green background"
        )
    )
    consigne = t(
        "Tap the small window once to show its buttons, then tap the Hang up"
        " icon (a handset laid flat)"
    )
    essai.faire(consigne)

    def actions():
        return de_genre(essai.logcat.evenements(t0), "pip_action")

    if not actions():
        essai.signaler(
            t("waiting for pip_action, at most {seconds} s: {instruction}").format(
                seconds=M6_ATTENTE, instruction=consigne
            )
        )
    try:
        fin = essai.attendre("pip_action", actions, M6_ATTENTE)[0]["hote"]
        action = True
    except Echec:
        fin = essai.clock()
        action = False
    essai.pair.run("hangup")
    evenements = essai.logcat.evenements(t0)
    entree = entree_pip(evenements, t0)
    debut = apres_consigne if entree is None else entree["hote"]
    return verdict_m6(
        entree is not None, bouge, images_decodees(evenements, debut, fin), action
    )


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


def jouer(essai, mesure, minutes, premier_plan=False):
    """Les blocs (mesure, conditions) que juge le passage de `mesure` :
    un seul, sauf m1 et m2, jugées sur le même passage."""
    if mesure in ("m1", "m2"):
        return mesure_m1(essai, int(minutes * 60), premier_plan)
    return [
        (
            mesure,
            {
                "m3": mesure_m3,
                "m4": mesure_m4,
                "m5": mesure_m5_appel if essai.app == "call" else mesure_m5,
                "m6": mesure_m6,
                "m7": mesure_m7,
            }[mesure](essai),
        )
    ]


def ouvrir(args, run=subprocess.run):
    """(pair, canal) prêts, ou Refus qui dit quoi démarrer."""
    p = mb.paths(args.root.resolve())
    etat, _probleme = mb.load_state(p.state)
    base = f"http://127.0.0.1:{etat['ports']['odoo']}"
    if not srv.health_odoo(base):
        raise Refus(
            t(
                "the bench Odoo does not answer on {url}: start the bench"
                " (tab 1 Server, key s), then run the measure again"
            ).format(url=base)
            + ouvrir_le_banc()
        )
    secrets, probleme = mb.load_env(p.env)
    if probleme:
        raise Refus(probleme)
    jeton = secrets.get("BENCH_CALLPEER_TOKEN")
    url = srv.callpeer_url(p)
    if not jeton or not url or not srv.health_callpeer(url):
        raise Refus(
            t(
                "the bench web peer is not running: restart the bench (tab 1"
                " Server, s stops it, s again starts it), then run the measure"
                " again"
            )
            + ouvrir_le_banc()
        )
    if not adb_connecte(args.serial, run):
        raise Refus(
            t("adb does not list {serial} as a device").format(serial=args.serial)
        )
    # m5 --app call ends each run by hanging up the peer, which ends the
    # phone's call only in a chat: in any other channel the phone stays in
    # the call and the next run never rings.
    if args.app == "call" and args.channel:
        genre = type_de_canal(args.channel, run)
        if genre != "chat":
            raise Refus(
                t(
                    "m5 --app call needs a chat channel, the {phone}–{peer}"
                    " chat by default: channel {channel} is {kind}; leave out"
                    " --channel, then run m5 again"
                ).format(
                    phone=TELEPHONE,
                    peer=PAIR_LOGIN,
                    channel=args.channel,
                    kind=genre or t("not found"),
                )
            )
    canal = args.channel or conversation_directe(run)
    if not canal:
        raise Refus(
            t(
                "{database} has no {phone}–{peer} chat: reset the database (tab 1"
                " Server, key r; it is copied again from the template, and what"
                " was written in it since is lost), then run the measure again"
            ).format(database=mb.DB, phone=TELEPHONE, peer=PAIR_LOGIN)
            + ouvrir_le_banc()
        )
    return Pair(url, jeton), canal


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=t("Does a real phone's WebView carry a call worthy of a phone?"),
        epilog=t(
            "Gates: {gates}; m4: the OFF run is blocking, the ON run is"
            " information. Exit code: 0 pass, also when a measure that is"
            " not a gate only misses its targets (ABOVE, above target"
            " (info)); 1 a gate or m4's OFF run fails, or the run cannot"
            " finish; 2 refused."
        ).format(gates=", ".join(PORTES)),
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=RACINE,
        help=t("ERPLibre checkout that holds odoo18.0/ and the bench"),
    )
    parser.add_argument(
        "--serial", help=t("adb serial of the phone (required unless --rejudge)")
    )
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
        "--measure",
        choices=MESURES,
        default="m1",
        help=t(
            "the measure to run; {gates} are gates (FAIL), the others"
            " only inform (ABOVE when a target is missed); m4: the OFF run"
            " is blocking, the ON run is information"
        ).format(gates=", ".join(PORTES)),
    )
    parser.add_argument(
        "--app",
        choices=APPS,
        default="probe",
        help=t(
            "m5 only: the app measured, probe (the phase 0 call probe, started"
            " by am start) or call (the phase 1 app, answered in its call"
            " notification)"
        ),
    )
    parser.add_argument(
        "--report", type=Path, help=t("append the table and the verdict to this file")
    )
    parser.add_argument(
        "--foreground",
        action="store_true",
        help=t(
            "m1/m2 calibration run: screen on, app visible on /debug/call-spike;"
            " information, never the GATE verdict"
        ),
    )
    parser.add_argument(
        "--rejudge",
        type=Path,
        metavar="JSON",
        help=t(
            "m3 only: judge again the raw samples JSON of a past run, without"
            " phone or peer; --report appends the verdict"
        ),
    )
    args = parser.parse_args(argv)
    if args.foreground and (args.rejudge or args.measure not in ("m1", "m2")):
        parser.error(t("--foreground applies to m1 and m2 only"))
    if args.app == "call" and (args.rejudge or args.measure != "m5"):
        parser.error(t("--app call applies to m5 only"))
    if args.rejudge is not None:
        return rejuger(args.rejudge, args.report)
    if not args.serial:
        parser.error(t("--serial is required unless --rejudge is given"))
    try:
        pair, canal = ouvrir(args)
    except (Refus, mb.BenchError) as e:
        print(t("refused: {error}").format(error=e), flush=True)
        return 2
    logcat = Logcat(args.serial, app=args.app)
    logcat.start()
    essai = Essai(pair, logcat, canal, args.serial, app=args.app)
    etalonnage = t("calibration run, information only: not the GATE verdict")
    if args.foreground:
        porte = f" ({etalonnage})"
    else:
        porte = " (GATE)" if args.measure in PORTES else ""
    maintenant = time.localtime()
    essai.dire(
        t("## {measure}{gate} — channel {channel}, {when}").format(
            measure=args.measure + (" --app call" if args.app == "call" else ""),
            gate=porte,
            channel=canal,
            when=time.strftime("%Y-%m-%d %H:%M", maintenant),
        )
    )
    code = 0
    bilans = None
    try:
        blocs = jouer(essai, args.measure, args.minutes, args.foreground)
        essai.dire()
        for mesure, conditions in blocs:
            for condition in conditions:
                essai.dire(ligne_condition(condition, mesure in PORTES))
        for note in essai.notes:
            essai.dire(note)
        code = code_sortie(blocs)
        bilans = [bilan_mesure(mesure, conditions) for mesure, conditions in blocs]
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
    if bilans is None:
        bilan = {2: t("{measure}: refused")}.get(code, t("{measure}: fail"))
        bilans = [bilan.format(measure=args.measure)]
    for bilan in bilans:
        essai.dire(f"{bilan} ({etalonnage})" if args.foreground else bilan)
    if args.report is not None and essai.brut is not None:
        chemin = chemin_brut(
            args.report, args.measure, time.strftime("%Y%m%d-%H%M%S", maintenant)
        )
        contenu = {"measure": args.measure, "channel": canal, **essai.brut}
        chemin.write_text(json.dumps(contenu, indent=1) + "\n", encoding="utf-8")
        essai.dire(t("raw samples: {path}").format(path=chemin))
    if args.report is not None:
        with args.report.open("a", encoding="utf-8") as f:
            f.write("\n".join(essai.lignes) + "\n\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
