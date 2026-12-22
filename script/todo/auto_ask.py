#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Lire une réponse, ou prendre le défaut au bout du délai.

Le mode auto de la migration ne vaut que si TOUTES les invites le
connaissent. Or six d'entre elles vivent dans des outils lancés en
sous-processus — le désinstalleur de thème, le détecteur de SCSS figé, le
test de fumée. Elles ne partagent ni l'objet du pilote ni sa mémoire ; sans
rien de commun, elles attendraient indéfiniment une frappe qui ne vient
pas, et l'automatisation s'arrêterait là sans rien dire.

Ce qui traverse un `fork`, c'est l'environnement. Le pilote y pose
`ERPLIBRE_AUTO_EXECUTE`, chaque outil le lit, et il n'existe qu'une seule
implémentation du compte à rebours.

`select` plutôt qu'un fil ou une alarme : la question est « quelque chose
est-il LISIBLE maintenant », et il faut pouvoir renoncer. Un fil laisserait
derrière lui un `input()` toujours bloqué, qui volerait la frappe suivante.

Deux fichiers, quand une interface pilote la migration de l'extérieur (la
TUI du lot, qui la fait tourner dans une session tmux) :

- `ERPLIBRE_AUTO_FILE` nomme un fichier drapeau. Posé, il fait autorité :
  `enabled()` le relit à chaque appel, et une invite déjà en attente le
  relit chaque seconde. Cocher l'auto-réponse dans la TUI répond donc aussi
  à la question affichée, après le compte à rebours.
- `ERPLIBRE_PROMPT_FILE` nomme un fichier JSON qui existe tant qu'une
  invite attend : {prompt, default, since, auto}. Il dit à la TUI « attend
  une réponse », et quelle réponse vaut Entrée.

Les deux traversent un `fork` comme le reste de l'environnement, et
`export()` ne les retire jamais : les outils lancés en sous-processus les
lisent comme le pilote.

`ERPLIBRE_ANSWERS_FILE` nomme le journal des réponses : chaque invite y
ajoute une ligne JSON {time, prompt, default, answer, how}, où `how` dit
d'où vient la réponse — « typed » (une frappe), « enter » (Entrée, donc le
défaut) ou « auto » (le compte à rebours, ou un stdin fermé en mode auto).
Il traverse un `fork` comme les deux autres : les invites des outils en
sous-processus s'y inscrivent à la suite de celles du pilote.
"""

import datetime
import json
import os
import re
import sys
import time

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..")))

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


ENV_ENABLED = "ERPLIBRE_AUTO_EXECUTE"
ENV_DELAY = "ERPLIBRE_AUTO_DELAY"
ENV_AUTO_FILE = "ERPLIBRE_AUTO_FILE"
ENV_PROMPT_FILE = "ERPLIBRE_PROMPT_FILE"
ENV_ANSWERS_FILE = "ERPLIBRE_ANSWERS_FILE"
DEFAULT_DELAY = 15
# Pas de relecture du drapeau pendant une invite : assez court pour qu'une
# case cochée se voie tout de suite, assez long pour ne rien coûter.
POLL = 1.0

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _write_atomic(path, text):
    """Écrire `text` dans `path` d'un bloc : tmp voisin puis os.replace.

    Un lecteur concurrent (la TUI) voit l'ancien contenu ou le nouveau,
    jamais un fichier à moitié écrit. Crée le dossier au besoin.
    """
    dossier = os.path.dirname(path)
    if dossier:
        os.makedirs(dossier, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as handle:
        handle.write(text)
    os.replace(tmp, path)


def set_auto(path, on):
    """Poser le drapeau d'auto-réponse : « 1 » actif, « 0 » inactif."""
    _write_atomic(path, "1\n" if on else "0\n")


def read_auto(path):
    """Le drapeau vaut-il « 1 » ? Un fichier absent ou illisible vaut non."""
    try:
        with open(path) as handle:
            return handle.read().strip() == "1"
    except OSError:
        return False


def read_prompt(path):
    """L'invite en attente décrite par `path`, en dict, ou None.

    None quand aucune invite n'attend (fichier absent) ou que le fichier ne
    se lit pas en JSON.
    """
    try:
        with open(path) as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def auto_file():
    """Le chemin du drapeau d'auto-réponse, ou "" hors pilotage externe."""
    return os.environ.get(ENV_AUTO_FILE, "")


def enabled():
    """Le mode auto est-il actif pour CE processus ?

    Avec `ERPLIBRE_AUTO_FILE`, le fichier drapeau décide et
    `ERPLIBRE_AUTO_EXECUTE` est ignoré : c'est ce qui permet de basculer
    en cours de route, y compris dans un sous-processus déjà lancé.
    """
    chemin = auto_file()
    if chemin:
        return read_auto(chemin)
    return os.environ.get(ENV_ENABLED, "") == "1"


def delay():
    """Combien de secondes attendre. Une valeur illisible ne bloque rien."""
    try:
        value = float(os.environ.get(ENV_DELAY, DEFAULT_DELAY))
    except (TypeError, ValueError):
        return DEFAULT_DELAY
    # Un délai nul ou négatif rendrait la reprise en main impossible : on
    # ne peut pas interrompre ce qui ne laisse aucune fenêtre.
    return value if value > 0 else DEFAULT_DELAY


def export(on, seconds=None):
    """Poser le mode auto dans l'environnement, pour tout ce qu'on lancera.

    C'est le seul canal qu'un sous-processus partage avec nous. Le retirer
    quand on l'éteint, plutôt que d'y écrire « 0 », évite qu'un reste de
    session précédente décide à notre place.

    `ERPLIBRE_AUTO_FILE` et `ERPLIBRE_PROMPT_FILE` ne sont jamais touchés :
    ils appartiennent à l'interface qui a lancé la migration.
    """
    if on:
        os.environ[ENV_ENABLED] = "1"
        os.environ[ENV_DELAY] = str(seconds if seconds is not None else DEFAULT_DELAY)
    else:
        os.environ.pop(ENV_ENABLED, None)
        os.environ.pop(ENV_DELAY, None)


def _publish(prompt, default, since, auto):
    """Écrire l'invite en attente dans `ERPLIBRE_PROMPT_FILE`, s'il est posé.

    Les codes de couleur ANSI sont retirés : le JSON se lit tel quel. Une
    erreur d'écriture n'empêche jamais de poser la question.
    """
    chemin = os.environ.get(ENV_PROMPT_FILE, "")
    if not chemin:
        return
    payload = {
        "prompt": _ANSI.sub("", str(prompt)),
        "default": default,
        "since": since,
        "auto": auto,
    }
    try:
        _write_atomic(chemin, json.dumps(payload, ensure_ascii=False))
    except OSError:
        pass


def _withdraw():
    """Effacer le fichier d'invite en attente : la réponse est arrivée."""
    chemin = os.environ.get(ENV_PROMPT_FILE, "")
    if chemin:
        try:
            os.remove(chemin)
        except OSError:
            pass


def _journal(prompt, default, answer, how):
    """Ajouter la réponse au journal `ERPLIBRE_ANSWERS_FILE`, s'il est posé.

    Une ligne JSON par invite, en ajout : un journal interrompu au milieu
    d'une écriture garde toutes ses lignes précédentes. Les codes ANSI sont
    retirés de l'invite. Une erreur d'écriture n'empêche jamais de rendre
    la réponse.
    """
    chemin = os.environ.get(ENV_ANSWERS_FILE, "")
    if not chemin:
        return
    ligne = {
        "time": datetime.datetime.now().isoformat(timespec="seconds"),
        "prompt": _ANSI.sub("", str(prompt)).strip(),
        "default": "" if default is None else str(default),
        "answer": "" if answer is None else str(answer),
        "how": how,
    }
    try:
        dossier = os.path.dirname(chemin)
        if dossier:
            os.makedirs(dossier, exist_ok=True)
        with open(chemin, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _typed_or_enter(line, default):
    """(réponse, how) pour une ligne lue au clavier, fin de ligne retirée."""
    if line:
        return line, "typed"
    return default, "enter"


def ask(prompt, default="", seconds=None):
    """Poser la question. Rendre `default` si rien n'arrive à temps.

    Hors mode auto, c'est un `input()` ordinaire — sauf qu'une réponse vide
    vaut le défaut, comme partout ailleurs en ligne de commande. C'est ce
    qui permet d'écrire l'attendu dans la question : « (Y/n) » doit dire la
    vérité pour la personne qui appuie sur Entrée, pas seulement pour le
    compte à rebours.

    Avec `ERPLIBRE_AUTO_FILE`, la lecture passe par `_ask_live`, qui relit le
    drapeau chaque seconde. `ERPLIBRE_PROMPT_FILE` décrit l'invite pendant
    toute l'attente, dans tous les modes, et disparaît à la réponse.
    """
    return ask_how(prompt, default, seconds)[0]


def ask_how(prompt, default="", seconds=None):
    """`ask`, qui rend (réponse, how) : how vaut « typed », « enter » ou
    « auto », la valeur que le journal des réponses inscrit.

    Pour l'outil qui garde lui-même la trace de sa question, dans un
    rapport qu'il écrit à part du journal.
    """
    since = time.time()
    _publish(prompt, default, since, enabled())
    try:
        if auto_file():
            answer, how = _ask_live(prompt, default, seconds, since)
        elif not enabled():
            answer, how = _typed_or_enter(input(prompt), default)
        else:
            answer, how = _ask_timed(prompt, default, seconds)
    finally:
        _withdraw()
    _journal(prompt, default, answer, how)
    return answer, how


def _announce_default(default):
    # « Entrée », parce que c'est ce que l'invite a proposé. Elle annonce
    # « Entrée = effacer, k = garder » et ne mentionne nulle part « d » :
    # afficher la valeur brute nommerait une réponse qui n'est pas au
    # menu. La valeur reste, entre parenthèses, pour qui veut la précision.
    detail = f" ({default})" if default else ""
    print(f" ⏱ → {t('Enter')}{detail}")


def _ask_timed(prompt, default, seconds):
    """Le compte à rebours du mode auto par l'environnement.

    Rend (réponse, how) : « auto » quand le délai expire ou que stdin est
    fermé, sinon ce que dit _typed_or_enter.
    """
    import select

    attente = delay() if seconds is None else seconds
    # DIRE qu'on répondra tout seul, et dans combien de temps. Une invite
    # qui a l'air d'attendre indéfiniment n'invite pas à s'absenter, et
    # c'est pourtant tout l'intérêt du mode auto. Devant l'invite plutôt
    # qu'après : elle se lit avant qu'on décide de partir.
    sys.stdout.write(f"⏱{attente:g}s {prompt}")
    sys.stdout.flush()
    try:
        ready, _, _ = select.select([sys.stdin], [], [], attente)
    except (OSError, ValueError):
        # stdin n'est pas sélectionnable : on ne devine pas, on demande.
        return _typed_or_enter(input(""), default)
    if ready:
        line = sys.stdin.readline()
        # Une réponse VIDE vaut « prends le défaut » : c'est tout le propos
        # du mode auto. Un stdin fermé — exécution non interactive — est
        # lisible tout de suite et rend une ligne vide ; sans ceci, le
        # défaut ne servirait jamais là. Il ne porte aucune frappe : le
        # journal l'inscrit « auto », comme le compte à rebours.
        if not line:
            return default, "auto"
        return _typed_or_enter(line.rstrip("\n"), default)
    _announce_default(default)
    return default, "auto"


def _ask_live(prompt, default, seconds, since):
    """Lire stdin par tranches de POLL secondes en relisant le drapeau.

    Drapeau actif : compte à rebours de `seconds` (ou `delay()`), puis le
    défaut. Drapeau qui passe à « 1 » pendant l'attente : le compte à
    rebours part de là. Drapeau qui repasse à « 0 » : il s'annule et
    l'invite attend une frappe. Chaque bascule réécrit le fichier d'invite
    et s'annonce sur la sortie.

    stdin en fin de fichier : le défaut en mode auto, EOFError sinon,
    comme `input()`. Rend (réponse, how), comme _ask_timed.
    """
    import select

    attente = delay() if seconds is None else seconds
    actif = enabled()
    echeance = time.monotonic() + attente if actif else None
    marque = f"⏱{attente:g}s " if actif else ""
    sys.stdout.write(f"{marque}{prompt}")
    sys.stdout.flush()
    while True:
        tranche = POLL
        if echeance is not None:
            tranche = max(0.0, min(POLL, echeance - time.monotonic()))
        try:
            ready, _, _ = select.select([sys.stdin], [], [], tranche)
        except (OSError, ValueError):
            return _typed_or_enter(input(""), default)
        if ready:
            line = sys.stdin.readline()
            if not line:
                if not actif:
                    raise EOFError
                return default, "auto"
            return _typed_or_enter(line.rstrip("\n"), default)
        maintenant = enabled()
        if maintenant != actif:
            actif = maintenant
            _publish(prompt, default, since, actif)
            if actif:
                echeance = time.monotonic() + attente
                sys.stdout.write(
                    f"\n⏱{attente:g}s {t('Auto-answer on')} : {prompt}"
                )
            else:
                echeance = None
                sys.stdout.write(
                    f"\n{t('Auto-answer off, waiting for an answer')} :"
                    f" {prompt}"
                )
            sys.stdout.flush()
        if echeance is not None and time.monotonic() >= echeance:
            _announce_default(default)
            return default, "auto"


def make_ask(default, seconds=None):
    """Un `ask` à un seul argument, pour les outils qui en injectent un.

    Ils appellent `ask(question)` sans savoir ce qu'est un défaut : celui-ci
    appartient à l'outil, pas à l'appelant, et se fige donc ici.
    """

    def ask_one(prompt=""):
        return ask(prompt, default=default, seconds=seconds)

    return ask_one
