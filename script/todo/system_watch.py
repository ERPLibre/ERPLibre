#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La surveillance en arrière-plan : un passage, de l'observation à la
notification.

Un passage lit les descripteurs des processus du compte, les plantages et
les manques de mémoire apparus depuis le passage précédent, et la pression
IO. passage() décide, sans rien lire ni écrire, de ce qui mérite une
notification ; executer() l'entoure de la lecture et de l'écriture de
l'état, des observations et des envois.

Le module est recopié dans un programme autonome que lance un minuteur
systemd utilisateur : il n'emploie que la bibliothèque standard et la
syntaxe de Python 3.8. Les fonctions qu'il importe du dépôt (REPRIS) sont
recopiées avec lui sous leur nom, d'où les imports de noms nus, et aucun
nom défini ici ne recouvre un nom de system_fd, system_crash ou system_io.

Il ne traduit rien lui-même. Ses textes sont des clés i18n (CLES), en
anglais, avec des champs à la .format() : rendre_texte() les cherche dans
la table qu'on lui passe, et la clé sert de texte anglais quand la table
manque. Une notification ne porte que le nom court, le pid et le
pourcentage d'un processus, ou le nom de l'exécutable d'un plantage :
jamais une ligne de commande ni un chemin.
"""

import errno
import html
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from email.message import EmailMessage

from script.todo.system_crash import lister
from script.todo.system_fd import (
    _lire,
    _uid,
    compter_stdlib,
    lire_limites,
    lire_stat,
    soft_suggeree,
    tendance,
)
from script.todo.system_io import pression

# Les fonctions du dépôt que ce module appelle, par module : la copie
# autonome les recopie, avec ce dont elles dépendent dans leur module.
REPRIS = (
    ("system_fd", "_lire"),
    ("system_fd", "_uid"),
    ("system_fd", "compter_stdlib"),
    ("system_fd", "lire_limites"),
    ("system_fd", "lire_stat"),
    ("system_fd", "soft_suggeree"),
    ("system_fd", "tendance"),
    ("system_crash", "lister"),
    ("system_io", "pression"),
)

IDENT = "erplibre-system-watch"
# Les paliers par défaut ; franchir le plus haut des paliers réglés rend
# la notification critique.
PALIERS = (80, 90, 95)
HYSTERESIS = 10
DELAI_GRACE_S = 900
FENETRE_MAX_S = 900
SEUIL_IO = 20.0
DUREE_IO_S = 180
ETA_RAPIDE_S = 1800
# La hausse rapide se juge sur au moins 3 échantillons couvrant 120 s.
ECHANTILLONS_MIN = 3
DUREE_PENTE_S = 120
MAX_ECHANTILLONS = 6
# Processus nommés dans le corps d'une notification ; les autres se
# comptent sur une ligne.
MAX_CORPS = 5
DELAI_NOTIFICATION_S = 5
DELAI_COURRIEL_S = 10
DELAI_JOURNAL_S = 30
DELAI_SONDE_S = 5
# Les lectures d'un passage (coredumpctl, la sonde et les portées du
# journal) partagent une échéance : chacune reçoit le temps restant, et au
# moins DELAI_MIN_S. Le reste du budget de l'unité va à l'écriture de
# l'état et aux envois.
BUDGET_LECTURES_S = 20
DELAI_MIN_S = 1
# Le mode --action attend le clic au plus le temps d'affichage de la
# notification (--expire-time), plus une marge.
EXPIRATION_MS = 600000
ATTENTE_ACTION_S = 660
SENDMAIL = ("/usr/sbin/sendmail", "/usr/bin/sendmail")
# La valeur par défaut du noyau pour fs.nr_open, prise quand
# /proc/sys/fs/nr_open ne se lit pas.
NR_OPEN_NOYAU = 1048576
_US = 1000000

REGLAGES_DEFAUT = {
    "fd": True,
    "crash": True,
    "oom": True,
    "io": True,
    "paliers": [80, 90, 95],
    "seuil_io": 20.0,
    "langue": "fr",
    "courriel": "",
}

# Titres et lignes de corps d'une notification.
TITRE = "System watch"
TITRE_CRITIQUE = "A process is about to reach its open file limit"
C_FD = "{nom} (pid {pid}): {pourcentage}% of its open file limit"
C_PLUS = "… and {nombre} more processes"
C_RAPIDE = "{nom} (pid {pid}): open files climbing, limit in about {minutes} min"
C_PLANTAGES = "Crashes: {liste}"
C_OOM = "Out of memory: {liste}"
C_IO = "IO fully stalled {pourcentage}% of the time for {minutes} min"
C_MENU = "TODO › Execute › System › File descriptors › Limit of a process"
C_COMMANDE = "Or copy: {commande}"
C_BOUTON = "Open TODO"

# Les codes de LIGNES qui annoncent une alerte, tue ou non.
_ALERTES = ("fd-tier", "fd-rapid", "crash", "oom", "io")

# Les lignes écrites sur stdout, que journald garde sous IDENT, par code.
LIGNES = {
    "base": "Watch: baseline recorded, nothing is notified on this pass.",
    "boot": "Watch: new boot, the previous state is cleared.",
    "state-unreadable": ("Watch: state unreadable, this pass records a new baseline."),
    "settings-unreadable": (
        "Watch: settings file unreadable, the last good settings are used."
    ),
    "state-unwritable": (
        "Watch: state cannot be written ({erreur}), nothing is notified."
    ),
    "gap": (
        "Watch: {duree} since the previous pass, only the last {fenetre} min are read."
    ),
    "fd-tier": (
        "Descriptors: {nom} (pid {pid}) at {pourcentage}% of its limit"
        " ({ouverts}/{soft}), tier {palier}%."
    ),
    "fd-rapid": (
        "Descriptors: {nom} (pid {pid}) climbs, its limit is reached in"
        " about {minutes} min."
    ),
    "crash": "Crash: {exe} ×{nombre}.",
    "crash-unreadable": "Crashes: the list cannot be read.",
    "crash-missing": ("Crashes: coredumpctl is missing, crashes are not watched."),
    "oom": "Out of memory: {qui}, seen by {source}.",
    "oom-unreadable": "Out of memory: the {source} scope cannot be read.",
    "io": "IO: fully stalled {pourcentage}% of the time for {minutes} min.",
    "grace": "Grace period, not notified: {categories}.",
    "notify-failed": ("Desktop notification failed: the alert stays in this journal."),
    "action-failed": ("Notification button unavailable: simple notification instead."),
    "mail-failed": "Mail failed, not retried.",
    "would-notify": "Dry run, would notify ({urgence}): {titre}",
    "would-base": "Dry run: a baseline would be recorded, nothing notified.",
    "dry-run-seen": (
        "Dry run, last {fenetre} min: crashes {plantages}, out-of-memory kills {oom}."
    ),
    "summary": "Watch: {processus} processes checked, {alertes} alerts.",
    "summary-one": "Watch: {processus} processes checked, {alertes} alert.",
}

CLES = (
    TITRE,
    TITRE_CRITIQUE,
    C_FD,
    C_PLUS,
    C_RAPIDE,
    C_PLANTAGES,
    C_OOM,
    C_IO,
    C_MENU,
    C_COMMANDE,
    C_BOUTON,
) + tuple(LIGNES.values())

_RE_COURRIEL = re.compile(r"[^@\s,;<>\"'()\[\]\\]+@[^@\s,;<>\"'()\[\]\\]+")
_RE_TUE = re.compile(r"Killed process ([0-9]+) \(([^)]*)\)")
_RE_OOM_KILL = re.compile(r"oom-kill:.*[:,]task=([^,]*),pid=([0-9]+)")
_RE_OOMD = re.compile(r"Killed (\S+) due to memory pressure")


# --- Réglages et état ------------------------------------------------------


def courriel_valide(adresse):
    """Vrai pour "" (aucun envoi) ou une adresse d'une seule pièce : ni
    espace, ni saut de ligne, ni séparateur d'adresses, ce qui interdit
    d'ajouter un en-tête ou un second destinataire."""
    if adresse == "":
        return True
    return len(adresse) <= 254 and bool(_RE_COURRIEL.fullmatch(adresse))


def charger_reglages(chemin):
    """Les réglages du fichier JSON `chemin`, par lire_reglages() ; un
    fichier illisible rend aussi le défaut. Ne lève jamais. Rend une
    copie, que l'appelant peut modifier."""
    reglages, _ = lire_reglages(chemin)
    return reglages if reglages is not None else normaliser_reglages({})


def lire_reglages(chemin):
    """(réglages, lisibles) du fichier JSON `chemin`. Un fichier absent
    rend (REGLAGES_DEFAUT, True) : rien n'a été réglé. Un fichier qui ne se
    lit pas, n'est pas du JSON ou pas un objet rend (None, False) : le
    passage reprend alors la dernière lecture réussie. Ne lève jamais."""
    try:
        with open(chemin, encoding="utf-8") as fh:
            lu = json.load(fh)
    except FileNotFoundError:
        return normaliser_reglages({}), True
    except (OSError, ValueError, RecursionError):
        return None, False
    if not isinstance(lu, dict):
        return None, False
    return normaliser_reglages(lu), True


def normaliser_reglages(lu):
    """Les réglages du dict `lu`, complétés par REGLAGES_DEFAUT : une clé
    absente, d'un mauvais type ou hors bornes garde sa valeur par défaut.
    Rend une copie."""
    res = json.loads(json.dumps(REGLAGES_DEFAUT))
    if not isinstance(lu, dict):
        return res
    for cle in ("fd", "crash", "oom", "io"):
        if isinstance(lu.get(cle), bool):
            res[cle] = lu[cle]
    paliers = lu.get("paliers")
    if (
        isinstance(paliers, list)
        and paliers
        and all(
            isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= 100
            for p in paliers
        )
    ):
        res["paliers"] = sorted(set(paliers))
    seuil = lu.get("seuil_io")
    if (
        isinstance(seuil, (int, float))
        and not isinstance(seuil, bool)
        and 0 < seuil <= 100
    ):
        res["seuil_io"] = float(seuil)
    if lu.get("langue") in ("fr", "en"):
        res["langue"] = lu["langue"]
    courriel = lu.get("courriel")
    if isinstance(courriel, str) and courriel_valide(courriel.strip()):
        res["courriel"] = courriel.strip()
    return res


def ecrire_json_atomique(chemin, donnees):
    """Écrit `donnees` en JSON dans `chemin`, en mode 0600 : un fichier
    temporaire du même dossier reçoit le texte, fsync, puis os.replace le
    met en place d'un seul coup. Un lecteur voit l'ancien fichier ou le
    nouveau, jamais un fichier tronqué. Le dossier est créé en 0700 s'il
    manque. Lève OSError en cas d'échec, sans laisser de temporaire."""
    dossier = os.path.dirname(os.path.abspath(chemin))
    os.makedirs(dossier, mode=0o700, exist_ok=True)
    fd, temporaire = tempfile.mkstemp(
        prefix="." + os.path.basename(chemin) + ".", dir=dossier
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(donnees, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temporaire, chemin)
    except BaseException:
        try:
            os.unlink(temporaire)
        except OSError:
            pass
        raise


def _nombre(valeur):
    return isinstance(valeur, (int, float)) and not isinstance(valeur, bool)


def etat_lisible(etat):
    """Vrai si `etat` a la forme qu'écrit passage() : un JSON d'une autre
    forme se traite comme un état illisible."""
    if not isinstance(etat, dict):
        return False
    if not isinstance(etat.get("boot_id"), str):
        return False
    if not isinstance(etat.get("fd"), dict):
        return False
    if not isinstance(etat.get("grace"), dict):
        return False
    if not isinstance(etat.get("base_faite"), bool):
        return False
    dernier = etat.get("dernier_us")
    if dernier is not None and not isinstance(dernier, int):
        return False
    if etat.get("io_depuis") is not None and not _nombre(etat["io_depuis"]):
        return False
    if not isinstance(etat.get("reglages", {}), dict):
        return False
    signales = etat.get("signales", [])
    if not (isinstance(signales, list) and all(isinstance(c, str) for c in signales)):
        return False
    if not all(_nombre(t) for t in etat["grace"].values()):
        return False
    for entree in etat["fd"].values():
        if not isinstance(entree, dict):
            return False
        if not isinstance(entree.get("palier_max"), int):
            return False
        echantillons = entree.get("echantillons")
        if not isinstance(echantillons, list):
            return False
        for e in echantillons:
            if not (
                isinstance(e, list) and len(e) == 2 and _nombre(e[0]) and _nombre(e[1])
            ):
                return False
    return True


def lire_etat(chemin):
    """(état, lisible) du fichier d'état. Un fichier absent rend
    (None, True) : c'est le premier passage. Un fichier illisible, qui
    n'est pas du JSON, ou d'une autre forme, rend (None, False)."""
    try:
        with open(chemin, encoding="utf-8") as fh:
            etat = json.load(fh)
    except FileNotFoundError:
        return None, True
    except (OSError, ValueError, RecursionError):
        return None, False
    if not etat_lisible(etat):
        return None, False
    return etat, True


# --- Observations ----------------------------------------------------------


def observer_fd(proc="/proc", uid=None):
    """[{pid, nom, starttime, ouverts, soft, hard}] des processus de la
    racine `proc` dont le compte réel vaut `uid` (tous si None), triés par
    pid. Le nombre se compte par listdir de fd/, sans readlink ; les
    limites viennent de <pid>/limits. Un processus sans limite soft, dont
    fd/ est refusé, ou disparu pendant la lecture, est omis."""
    try:
        noms = os.listdir(proc)
    except OSError:
        return []
    res = []
    for nom in noms:
        if not nom.isdigit():
            continue
        dossier = os.path.join(proc, nom)
        if uid is not None:
            if _uid(_lire(os.path.join(dossier, "status"))) != uid:
                continue
        brut = _lire(os.path.join(dossier, "stat"))
        if brut is None:
            continue
        try:
            st = lire_stat(brut)
            lim = lire_limites(_lire(os.path.join(dossier, "limits")) or "")
        except (ValueError, IndexError):
            continue
        if not lim["soft"]:
            continue
        try:
            ouverts = compter_stdlib(int(nom), proc)
        except ProcessLookupError:
            continue
        if ouverts is None:
            continue
        res.append(
            {
                "pid": int(nom),
                "nom": st["comm"],
                "starttime": st["starttime"],
                "ouverts": ouverts,
                "soft": lim["soft"],
                "hard": lim["hard"],
            }
        )
    res.sort(key=lambda p: p["pid"])
    return res


def observer_plantages(depuis_us, lancer, delai=None):
    """Les plantages de `coredumpctl list --json=short` depuis la seconde
    de `depuis_us`, par system_crash.lister : [{time (µs), pid, exe…}],
    ou None si la liste ne se lit pas ou dépasse son délai. `delai` est
    celui de lister."""
    return lister("@%d" % (depuis_us // _US), lancer=lancer, delai=delai)


# Les trois portées d'une recherche de manque de mémoire : le noyau, oomd,
# et les messages de systemd sur les unités touchées par le tueur du noyau.
# Chacune se cherche par un champ que journald pose lui-même (préfixe
# « _ »), qu'aucun programme ne peut écrire ; _source_sure() les revérifie
# entrée par entrée.
PORTEES_OOM = (
    ("kernel", ["_TRANSPORT=kernel"]),
    ("systemd-oomd", ["_SYSTEMD_UNIT=systemd-oomd.service"]),
    (
        "systemd",
        ["_COMM=systemd", "--grep=OOM killer", "--case-sensitive=no"],
    ),
)


# Ce que journalctl écrit sans -q, sous LC_ALL=C, à un compte qui ne lit
# du journal système que ses propres entrées, tout en sortant en 0 (comme
# system_journal.droits) ; les portées du journal système valent alors
# illisibles.
INDICE_PARTIEL = "not seeing messages from other users"
PORTEES_SYSTEME = ("kernel", "systemd-oomd")


def _journal_partiel(lancer, delai):
    """Vrai si la sonde `journalctl -n1 --no-pager`, lancée sans -q, porte
    INDICE_PARTIEL (sortie ou erreur, sans tenir compte de la casse). Une
    sonde qui ne se lance pas rend faux : chaque portée dit alors
    elle-même si elle se lit. `delai` est celui de observer_oom."""
    try:
        r = lancer(
            ["journalctl", "-n1", "--no-pager"],
            capture_output=True,
            text=True,
            errors="replace",
            env=dict(os.environ, LC_ALL="C"),
            timeout=min(DELAI_SONDE_S, delai()),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    texte = ("%s\n%s" % (r.stdout or "", r.stderr or "")).lower()
    return INDICE_PARTIEL in texte


def _message(entree):
    """Le MESSAGE d'une entrée `journalctl -o json`, qui l'écrit en tableau
    d'octets quand il n'est pas de l'UTF-8 valide."""
    message = entree.get("MESSAGE")
    if isinstance(message, list):
        try:
            return bytes(message).decode("utf-8", "replace")
        except (TypeError, ValueError):
            return ""
    return message if isinstance(message, str) else ""


def _tues(source, entree):
    """Les (pid_tue, nom) qu'annonce une entrée d'une portée. Le noyau
    nomme le pid tué deux fois (« Killed process », « oom-kill: … pid= ») ;
    oomd et systemd nomment une unité, sans pid. La ligne « invoked
    oom-killer » désigne le processus qui a déclenché le tueur, non sa
    victime : elle ne compte pas."""
    message = _message(entree)
    if source == "kernel":
        m = _RE_TUE.search(message)
        if m:
            return [(int(m.group(1)), m.group(2))]
        m = _RE_OOM_KILL.search(message)
        if m:
            return [(int(m.group(2)), m.group(1))]
        return []
    if source == "systemd-oomd":
        m = _RE_OOMD.search(message)
        if m:
            return [(None, m.group(1).rstrip("/").rsplit("/", 1)[-1])]
        return []
    unite = entree.get("USER_UNIT") or entree.get("UNIT")
    if isinstance(unite, str) and unite:
        return [(None, unite)]
    return []


def _source_sure(source, entree, uid):
    """Vrai si les champs de confiance de `entree` désignent la source de
    sa portée : le transport du noyau ; l'unité systemd-oomd.service ; pour
    systemd, le gestionnaire du système (_PID 1, _UID 0) ou celui du compte
    `uid` (init.scope de user@<uid>.service). _COMM, qu'un processus choisit
    en se nommant « systemd », ne suffit pas."""
    if source == "kernel":
        return entree.get("_TRANSPORT") == "kernel"
    if source == "systemd-oomd":
        return entree.get("_SYSTEMD_UNIT") == "systemd-oomd.service"
    if entree.get("_PID") == "1" and entree.get("_UID") == "0":
        return True
    return (
        entree.get("_UID") == str(uid)
        and entree.get("_SYSTEMD_UNIT") == "user@%d.service" % uid
        and entree.get("_SYSTEMD_USER_UNIT") == "init.scope"
    )


def observer_oom(depuis_us, lancer, uid=None, delai=None):
    """Les manques de mémoire depuis la seconde de `depuis_us`, cherchés
    PAR CHAMP dans trois portées (PORTEES_OOM) par `journalctl -o json`.
    Rend [{pid_tue, nom, source, time (µs)}], plus {illisible: True,
    source} pour chaque portée dont la lecture échoue. Une sonde sans -q,
    une par appel, voit si le compte ne lit que ses propres entrées du
    journal système (_journal_partiel) : les PORTEES_SYSTEME valent alors
    illisibles sans être lues, plutôt que vides.

    Une entrée que _source_sure() ne rattache pas à sa portée est écartée,
    tout comme une entrée écrite par le service lui-même (SYSLOG_IDENTIFIER
    = IDENT) : ses lignes d'alerte ne se relisent jamais comme un nouveau
    manque. `uid` (le compte courant par défaut) désigne le gestionnaire
    systemd du compte. Le message d'origine n'est jamais rendu.

    `delai`, une fonction sans argument, donne le délai de chaque appel au
    moment de le lancer, borné par DELAI_SONDE_S pour la sonde et
    DELAI_JOURNAL_S pour une portée ; une lecture qui le dépasse vaut
    illisible."""
    if uid is None:
        uid = os.getuid()
    if delai is None:

        def delai():
            return DELAI_JOURNAL_S

    base = [
        "journalctl",
        "-o",
        "json",
        "--no-pager",
        "-q",
        "--since=@%d" % (depuis_us // _US),
    ]
    res = []
    partiel = _journal_partiel(lancer, delai)
    for source, filtre in PORTEES_OOM:
        if partiel and source in PORTEES_SYSTEME:
            res.append({"illisible": True, "source": source})
            continue
        try:
            r = lancer(
                base + filtre,
                capture_output=True,
                text=True,
                errors="replace",
                env=dict(os.environ, LC_ALL="C"),
                timeout=min(DELAI_JOURNAL_S, delai()),
            )
        except (OSError, subprocess.SubprocessError):
            r = None
        # Un --grep sans résultat rend 1, sans rien écrire sous -q.
        if r is None or not (
            r.returncode == 0
            or (
                r.returncode == 1
                and not (r.stdout or "").strip()
                and not (r.stderr or "").strip()
            )
        ):
            res.append({"illisible": True, "source": source})
            continue
        sortie = r.stdout or ""
        for ligne in sortie.splitlines():
            try:
                entree = json.loads(ligne)
            except ValueError:
                continue
            if not isinstance(entree, dict):
                continue
            if entree.get("SYSLOG_IDENTIFIER") == IDENT:
                continue
            if not _source_sure(source, entree, uid):
                continue
            try:
                quand = int(entree.get("__REALTIME_TIMESTAMP"))
            except (TypeError, ValueError):
                continue
            for pid, nom in _tues(source, entree):
                res.append(
                    {
                        "pid_tue": pid,
                        "nom": nom,
                        "source": source,
                        "time": quand,
                    }
                )
    return res


def observer_io(proc="/proc"):
    """Le `full avg60` de <proc>/pressure/io, en pourcentage, ou None sans
    PSI."""
    lu = pression(proc)
    if not lu:
        return None
    return lu.get("full", {}).get("avg60")


# --- Un passage ------------------------------------------------------------


def _vierge(boot_id):
    return {
        "boot_id": boot_id,
        "dernier_us": None,
        "fd": {},
        "grace": {},
        "io_depuis": None,
        "base_faite": False,
        "signales": [],
    }


def _de_base(etat, boot_id):
    """Vrai si `etat` est un état de référence de ce démarrage, depuis
    lequel un passage peut alerter."""
    return (
        etat_lisible(etat)
        and etat.get("base_faite") is True
        and etat.get("boot_id") == boot_id
        and isinstance(etat.get("dernier_us"), int)
    )


def fenetre(etat, maintenant, boot_id):
    """(depuis_us, trou_s) : le début de la fenêtre où chercher plantages
    et manques de mémoire, et la durée du trou depuis le passage précédent
    quand elle dépasse FENETRE_MAX_S (None sinon). La fenêtre se borne aux
    FENETRE_MAX_S dernières secondes. (None, None) quand le passage sert
    de base : il n'a rien à chercher."""
    if not _de_base(etat, boot_id):
        return None, None
    m_us = int(maintenant * _US)
    ecart = m_us - etat["dernier_us"]
    if ecart > FENETRE_MAX_S * _US:
        return m_us - FENETRE_MAX_S * _US, ecart // _US
    return etat["dernier_us"], None


def _propre(valeur, longueur=40):
    """Un nom affichable sur une ligne : tout caractère non imprimable
    devient « ? », et le texte se coupe à `longueur`."""
    texte = "".join(c if c.isprintable() else "?" for c in str(valeur))
    if len(texte) > longueur:
        texte = texte[: longueur - 1] + "…"
    return texte


def _court(exe):
    """Le nom de fichier d'un exécutable, sans son dossier."""
    if not isinstance(exe, str) or not exe.strip("/"):
        return "?"
    return _propre(exe.rstrip("/").rsplit("/", 1)[-1])


def _duree(secondes):
    """« 3 h 05 min », « 14 min » ou « 40 s » : des unités communes aux
    deux langues."""
    secondes = int(secondes)
    if secondes >= 3600:
        return "%d h %02d min" % (secondes // 3600, secondes % 3600 // 60)
    if secondes >= 60:
        return "%d min" % (secondes // 60)
    return "%d s" % secondes


def commande_prlimit(p, nr_open):
    """La commande à copier pour élever la soft du processus, à la valeur
    de soft_suggeree, celle qu'appliquerait le menu nommé dans la même
    notification ; None quand aucune soft ne convient sous la hard."""
    soft = soft_suggeree(p["ouverts"], p["soft"], p.get("hard"), nr_open)
    if soft is None:
        return None
    return "prlimit --pid %d --nofile=%d:" % (p["pid"], soft)


def _rapide(echantillons, soft):
    """Le délai estimé, en secondes, avant que la série atteigne `soft`,
    quand la hausse est rapide : au moins ECHANTILLONS_MIN échantillons
    couvrant DUREE_PENTE_S, une pente positive et un délai sous
    ETA_RAPIDE_S. None sinon."""
    if len(echantillons) < ECHANTILLONS_MIN:
        return None
    if echantillons[-1][0] - echantillons[0][0] < DUREE_PENTE_S:
        return None
    tend = tendance([(t, o) for t, o in echantillons], soft)
    if tend["pente_min"] is None or tend["pente_min"] <= 0:
        return None
    if tend["eta_s"] is None or tend["eta_s"] >= ETA_RAPIDE_S:
        return None
    return tend["eta_s"]


def _passage_fd(ancien, observes, maintenant, paliers, base):
    """(fd, franchis, rapides) : le nouvel état des descripteurs, les
    paliers franchis [(palier, pourcentage, processus)] et les hausses
    rapides [(eta_s, processus)]. Un palier se franchit quand le
    pourcentage l'atteint et dépasse palier_max ; il se réarme sous
    palier - HYSTERESIS. Un processus absent de `observes` sort de l'état.
    Un passage de base enregistre sans rien rendre à alerter."""
    fd = {}
    franchis = []
    rapides = []
    for p in observes:
        if not p.get("soft"):
            continue
        cle = "%d:%d" % (p["pid"], p["starttime"])
        avant = ancien.get(cle) or {}
        pct = 100.0 * p["ouverts"] / p["soft"]
        palier_max = max(
            [
                x
                for x in paliers
                if x <= avant.get("palier_max", 0) and pct >= x - HYSTERESIS
            ],
            default=0,
        )
        atteint = max([x for x in paliers if pct >= x and x > palier_max], default=None)
        if atteint is not None:
            palier_max = atteint
            if not base:
                franchis.append((atteint, pct, p))
        echantillons = [
            list(e)
            for e in avant.get("echantillons", [])
            if maintenant - e[0] <= FENETRE_MAX_S and e[0] < maintenant
        ]
        echantillons.append([maintenant, p["ouverts"]])
        echantillons = echantillons[-MAX_ECHANTILLONS:]
        rapide = bool(avant.get("rapide"))
        if not base and not rapide:
            eta = _rapide(echantillons, p["soft"])
            if eta is not None:
                rapide = True
                rapides.append((eta, p))
        fd[cle] = {
            "palier_max": palier_max,
            "echantillons": echantillons,
            "rapide": rapide,
        }
    return fd, franchis, rapides


def _oom_retenus(ooms, depuis):
    """Les manques de mémoire de la fenêtre, un par victime : le noyau se
    dédoublonne par pid tué, oomd et systemd par unité. Les messages de
    systemd répètent ceux du noyau, unité par unité : ils ne comptent que
    si le noyau n'a rien dit de lisible."""
    vus = {}
    noyau = False
    for o in ooms:
        if o.get("illisible") or o.get("time", 0) <= depuis:
            continue
        if o["source"] == "kernel":
            noyau = True
    for o in ooms:
        if o.get("illisible") or o.get("time", 0) <= depuis:
            continue
        if o["source"] == "systemd" and noyau:
            continue
        if o.get("pid_tue") is not None:
            cle = ("pid", o["pid_tue"])
        else:
            cle = (o["source"], o["nom"])
        vus.setdefault(cle, o)
    return list(vus.values())


def _qui(o):
    nom = _propre(o.get("nom") or "?")
    if o.get("pid_tue") is None:
        return nom
    return "%s (pid %d)" % (nom, o["pid_tue"])


def passage(etat, obs, maintenant, reglages, boot_id, repeter=False):
    """(état, notification, lignes) d'un passage, sans rien lire ni écrire.

    `obs` porte les observations : « fd » (observer_fd), « plantages »
    (observer_plantages, None si illisible), « coredumpctl_absent »
    (vrai quand coredumpctl manque), « oom » (observer_oom), « io »
    (observer_io), « nr_open » (fs.nr_open, NR_OPEN_NOYAU s'il manque).
    Une clé absente est une vérification non faite.
    `maintenant` est l'heure réelle en secondes.

    Une ligne d'état durable (crash-unreadable, crash-missing,
    oom-unreadable) ne s'écrit qu'au passage où elle apparaît : l'état
    garde dans « signales » celles du passage, et la suivante identique se
    tait. `repeter` les écrit toutes, pour la passe à blanc.

    Le premier passage, un état vide ou d'un autre démarrage (boot_id)
    sert de base : il enregistre sans notifier. Ensuite chaque catégorie
    alerte au plus une fois par DELAI_GRACE_S : « fd:<palier> » par palier,
    « rapide:<pid>:<starttime> », « crash », « oom », « io ». Toute alerte
    écrit sa ligne, même tue ; la notification, une seule par passage, ne
    regroupe que celles qui ne sont pas tues.

    `notification` vaut None ou {urgence, titre_cle, corps: [(clé,
    champs)]}, `lignes` est la liste des (code de LIGNES, champs)."""
    lignes = []
    m_us = int(maintenant * _US)
    if etat_lisible(etat) and etat["boot_id"] != boot_id:
        lignes.append(("boot", {}))
        etat = None
    base = not (etat_lisible(etat) and etat.get("base_faite") is True)
    depuis, trou = fenetre(etat, maintenant, boot_id)
    if base:
        lignes.append(("base", {}))
        etat = _vierge(boot_id)
    nouveau = json.loads(json.dumps(etat))
    nouveau["boot_id"] = boot_id
    if trou is not None:
        lignes.append(("gap", {"duree": _duree(trou), "fenetre": FENETRE_MAX_S // 60}))
    grace = {
        cat: t
        for cat, t in nouveau["grace"].items()
        if 0 <= maintenant - t < DELAI_GRACE_S
    }
    alertes = []  # (catégorie, genre, données)
    avant = set(nouveau.get("signales") or [])
    signales = []

    def signaler(code, champs):
        cle = ":".join([code] + [str(v) for v in champs.values()])
        signales.append(cle)
        if repeter or cle not in avant:
            lignes.append((code, champs))

    paliers = reglages.get("paliers") or list(PALIERS)
    if "fd" in obs:
        fd, franchis, rapides = _passage_fd(
            nouveau["fd"], obs["fd"] or [], maintenant, paliers, base
        )
        nouveau["fd"] = fd
        for palier, pct, p in sorted(franchis, key=lambda f: -f[1]):
            lignes.append(
                (
                    "fd-tier",
                    {
                        "nom": _propre(p["nom"]),
                        "pid": p["pid"],
                        "pourcentage": int(pct),
                        "ouverts": p["ouverts"],
                        "soft": p["soft"],
                        "palier": palier,
                    },
                )
            )
            alertes.append(("fd:%d" % palier, "fd", (palier, pct, p)))
        for eta, p in rapides:
            minutes = int(eta // 60)
            lignes.append(
                (
                    "fd-rapid",
                    {
                        "nom": _propre(p["nom"]),
                        "pid": p["pid"],
                        "minutes": minutes,
                    },
                )
            )
            cat = "rapide:%d:%d" % (p["pid"], p["starttime"])
            alertes.append((cat, "rapide", (minutes, p)))
    else:
        nouveau["fd"] = {}

    dernier_us = m_us
    if "plantages" in obs and not base and depuis is not None:
        if obs.get("coredumpctl_absent"):
            signaler("crash-missing", {})
        elif obs["plantages"] is None:
            signaler("crash-unreadable", {})
        else:
            groupes = {}
            for c in obs["plantages"]:
                quand = c.get("time")
                if not isinstance(quand, int) or quand <= depuis:
                    continue
                dernier_us = max(dernier_us, quand)
                exe = _court(c.get("exe"))
                groupes[exe] = groupes.get(exe, 0) + 1
            for exe, nombre in groupes.items():
                lignes.append(("crash", {"exe": exe, "nombre": nombre}))
            if groupes:
                alertes.append(("crash", "crash", groupes))

    if "oom" in obs and not base and depuis is not None:
        for o in obs["oom"] or []:
            if o.get("illisible"):
                signaler("oom-unreadable", {"source": o["source"]})
        retenus = _oom_retenus(obs["oom"] or [], depuis)
        for o in retenus:
            dernier_us = max(dernier_us, o["time"])
            lignes.append(("oom", {"qui": _qui(o), "source": o["source"]}))
        if retenus:
            alertes.append(("oom", "oom", retenus))

    if "io" in obs:
        valeur = obs["io"]
        io_depuis = nouveau.get("io_depuis")
        continu = (
            not base
            and isinstance(etat.get("dernier_us"), int)
            and m_us - etat["dernier_us"] <= DUREE_IO_S * _US
        )
        if valeur is None or valeur <= reglages.get("seuil_io", SEUIL_IO):
            io_depuis = None
        else:
            if io_depuis is None or not continu:
                io_depuis = maintenant
            duree = maintenant - io_depuis
            if not base and duree >= DUREE_IO_S:
                champs = {
                    "pourcentage": int(valeur),
                    "minutes": int(duree // 60),
                }
                lignes.append(("io", champs))
                alertes.append(("io", "io", champs))
        nouveau["io_depuis"] = io_depuis
    else:
        nouveau["io_depuis"] = None

    tues = []
    retenues = []
    for cat, genre, donnees in alertes:
        if cat in grace:
            if cat not in tues:
                tues.append(cat)
            continue
        retenues.append((cat, genre, donnees))
    if tues:
        lignes.append(("grace", {"categories": ", ".join(tues)}))
    for cat, _, _ in retenues:
        grace[cat] = maintenant

    nouveau["grace"] = grace
    nouveau["signales"] = signales
    nouveau["dernier_us"] = dernier_us
    nouveau["base_faite"] = True
    nr_open = obs.get("nr_open") or NR_OPEN_NOYAU
    notification = _notification(retenues, max(paliers), nr_open)
    return nouveau, notification, lignes


def _notification(retenues, palier_haut, nr_open):
    """La notification qui regroupe les alertes retenues, ou None. Elle
    est critique quand un processus franchit `palier_haut`, le plus haut
    des paliers réglés : titre TITRE_CRITIQUE, chemin du menu et, si
    soft_suggeree en trouve une, la commande prlimit bornée par
    `nr_open`."""
    if not retenues:
        return None
    corps = []
    franchis = [d for _, g, d in retenues if g == "fd"]
    franchis.sort(key=lambda f: -f[1])
    for _, pct, p in franchis[:MAX_CORPS]:
        corps.append(
            (
                C_FD,
                {
                    "nom": _propre(p["nom"]),
                    "pid": p["pid"],
                    "pourcentage": int(pct),
                },
            )
        )
    if len(franchis) > MAX_CORPS:
        corps.append((C_PLUS, {"nombre": len(franchis) - MAX_CORPS}))
    for _, genre, donnees in retenues:
        if genre == "rapide":
            minutes, p = donnees
            corps.append(
                (
                    C_RAPIDE,
                    {
                        "nom": _propre(p["nom"]),
                        "pid": p["pid"],
                        "minutes": minutes,
                    },
                )
            )
        elif genre == "crash":
            liste = ", ".join("%s ×%d" % (e, n) for e, n in donnees.items())
            corps.append((C_PLANTAGES, {"liste": liste}))
        elif genre == "oom":
            corps.append((C_OOM, {"liste": ", ".join(_qui(o) for o in donnees)}))
        elif genre == "io":
            corps.append((C_IO, dict(donnees)))
    critiques = [f for f in franchis if f[0] >= palier_haut]
    if critiques:
        corps.append((C_MENU, {}))
        commande = commande_prlimit(critiques[0][2], nr_open)
        if commande is not None:
            corps.append((C_COMMANDE, {"commande": commande}))
    return {
        "urgence": "critical" if critiques else "normal",
        "titre_cle": TITRE_CRITIQUE if critiques else TITRE,
        "corps": corps,
    }


# --- Rendu et envois -------------------------------------------------------


def rendre_texte(cle, champs, textes=None, langue="fr"):
    """Le texte de la clé `cle` dans `langue`, d'après `textes` (une table
    {clé: {fr, en}} comme TRANSLATIONS), champs remplis. Sans table ou sans
    entrée, la clé, qui est le texte anglais, sert de modèle."""
    modele = cle
    entree = (textes or {}).get(cle)
    if isinstance(entree, dict):
        modele = entree.get(langue) or entree.get("en") or cle
    try:
        return modele.format(**champs)
    except (KeyError, IndexError, ValueError):
        return modele


def rendre_notification(notification, textes=None, langue="fr"):
    """(titre, corps) d'une notification : le corps a une ligne par
    élément."""
    titre = rendre_texte(notification["titre_cle"], {}, textes, langue)
    corps = "\n".join(
        rendre_texte(cle, champs, textes, langue)
        for cle, champs in notification["corps"]
    )
    return titre, corps


def notifier_bureau(urgence, titre, corps, lancer=subprocess.run):
    """Vrai si `notify-send` a affiché la notification dans le délai. Le
    corps est échappé : un serveur de notification y lit du balisage.
    Absent, en échec ou trop lent, notify-send rend faux : la présence du
    bus ne prouve pas qu'un serveur de notification tourne."""
    argv = [
        "notify-send",
        "--app-name=ERPLibre",
        "--urgency=%s" % urgence,
        titre,
        html.escape(corps, quote=False),
    ]
    try:
        r = lancer(
            argv,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=DELAI_NOTIFICATION_S,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def envoyer_courriel(
    adresse,
    titre,
    corps,
    lancer=subprocess.run,
    candidats=SENDMAIL,
    which=shutil.which,
):
    """Vrai si le courriel est remis à l'outil d'envoi local. L'outil est
    le premier exécutable de `candidats`, sinon `sendmail` puis `msmtp`
    trouvés par `which` ; les destinataires se lisent dans les en-têtes
    (-t), jamais dans l'argv. Sujet « [ERPLibre] <titre> », corps en texte.
    Sans outil, en échec ou au-delà de DELAI_COURRIEL_S : faux, et pas de
    nouvel essai."""
    cmd = None
    for chemin in candidats:
        if os.path.isfile(chemin) and os.access(chemin, os.X_OK):
            cmd = [chemin, "-t", "-oi"]
            break
    if cmd is None:
        trouve = which("sendmail")
        if trouve:
            cmd = [trouve, "-t", "-oi"]
        else:
            trouve = which("msmtp")
            if trouve:
                cmd = [trouve, "-t"]
    if cmd is None:
        return False
    try:
        message = EmailMessage()
        message["To"] = adresse
        message["Subject"] = "[ERPLibre] " + titre
        message.set_content(corps)
        texte = message.as_string()
    except (TypeError, ValueError):
        return False
    try:
        r = lancer(
            cmd,
            input=texte,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=DELAI_COURRIEL_S,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def _config_action(action):
    """Vrai si `action` décrit de quoi poser le bouton « Ouvrir TODO » :
    l'interpréteur et la copie à relancer, le terminal et le checkout."""
    return (
        isinstance(action, dict)
        and isinstance(action.get("python"), str)
        and isinstance(action.get("copie"), str)
        and isinstance(action.get("checkout"), str)
        and isinstance(action.get("terminal"), list)
        and bool(action["terminal"])
        and all(isinstance(m, str) for m in action["terminal"])
    )


def lancer_action(action, dossier, titre, corps, libelle, numero, lancer):
    """Vrai si la notification critique part avec son bouton : ses textes
    vont dans un JSON temporaire 0600 de `dossier`, puis `systemd-run
    --user` lance, détaché, la copie en mode --action sur ce fichier, sous
    l'identifiant syslog IDENT, et rend la main sans attendre le clic. Faux, fichier effacé, si
    systemd-run échoue ou dépasse DELAI_NOTIFICATION_S."""
    try:
        fd, fichier = tempfile.mkstemp(prefix="action-", suffix=".json", dir=dossier)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "titre": titre,
                    "corps": corps,
                    "libelle": libelle,
                    "terminal": action["terminal"],
                    "checkout": action["checkout"],
                },
                fh,
            )
    except OSError:
        return False
    argv = [
        "systemd-run",
        "--user",
        "--collect",
        "--quiet",
        "--unit=%s-action-%d" % (IDENT, numero),
        "-p",
        "SyslogIdentifier=%s" % IDENT,
        "--",
        action["python"],
        "-I",
        action["copie"],
        "--action",
        fichier,
    ]
    try:
        r = lancer(
            argv,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=DELAI_NOTIFICATION_S,
        )
    except (OSError, subprocess.SubprocessError):
        r = None
    if r is not None and r.returncode == 0:
        return True
    try:
        os.unlink(fichier)
    except OSError:
        pass
    return False


def action(fichier, lancer=subprocess.run, ecrire=None, textes=None, langue="fr"):
    """Le mode --action : lit puis efface `fichier`, affiche la
    notification critique avec le bouton « open » et attend le clic au
    plus EXPIRATION_MS. Sur le clic, ouvre le terminal sur `./todo.sh` du
    checkout.

    Un notify-send qui refuse --action (code non nul) ou manque fait
    repartir la notification sans bouton, par notifier_bureau, et écrit
    la ligne action-failed par `ecrire` (stdout, que journald garde sous
    IDENT), puis notify-failed si celle-là échoue aussi. Rend 0, ou 1 si
    le fichier fait défaut ou qu'aucune notification ne s'affiche."""
    ecrire = ecrire or _ecrire_stdout
    try:
        with open(fichier, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return 1
    finally:
        try:
            os.unlink(fichier)
        except OSError:
            pass
    if not (
        isinstance(d, dict)
        and all(
            isinstance(d.get(k), str) for k in ("titre", "corps", "libelle", "checkout")
        )
        and isinstance(d.get("terminal"), list)
        and all(isinstance(m, str) for m in d["terminal"])
    ):
        return 1
    argv = [
        "notify-send",
        "--app-name=ERPLibre",
        "--urgency=critical",
        "--action=open=%s" % d["libelle"],
        "--wait",
        "--expire-time=%d" % EXPIRATION_MS,
        d["titre"],
        html.escape(d["corps"], quote=False),
    ]
    try:
        r = lancer(
            argv,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=ATTENTE_ACTION_S,
        )
    except OSError:
        r = None
    except subprocess.SubprocessError:
        return 1
    if r is None or r.returncode != 0:
        ecrire(rendre_texte(LIGNES["action-failed"], {}, textes, langue))
        if notifier_bureau("critical", d["titre"], d["corps"], lancer):
            return 0
        ecrire(rendre_texte(LIGNES["notify-failed"], {}, textes, langue))
        return 1
    if (r.stdout or "").strip() != "open":
        return 0
    cmd = list(d["terminal"]) + [
        "sh",
        "-c",
        "cd %s && exec ./todo.sh" % shlex.quote(d["checkout"]),
    ]
    try:
        lancer(cmd)
    except (OSError, subprocess.SubprocessError):
        return 1
    return 0


def code_resume(alertes, langue):
    """Le code de LIGNES du résumé selon le nombre d'alertes : le
    singulier pour 1, et pour 0 en français (« 0 alerte ») ; le pluriel
    sinon."""
    if alertes == 1 or (alertes == 0 and langue == "fr"):
        return "summary-one"
    return "summary"


def _ecrire_stdout(texte):
    print(texte, flush=True)


def observer(
    etat,
    maintenant,
    reglages,
    boot_id,
    lancer,
    proc,
    uid,
    horloge=None,
    a_blanc=False,
):
    """Les observations d'un passage, selon les vérifications actives.
    Plantages et manques de mémoire ne se cherchent que si l'état permet
    d'alerter : un passage de base n'en ferait rien. Un coredumpctl
    introuvable (FileNotFoundError au lancement) se distingue d'une liste
    illisible par « coredumpctl_absent ».

    Les descripteurs s'observent d'abord, sans délai : ils ne dépendent
    d'aucune commande. Les lectures qui suivent partagent l'échéance
    BUDGET_LECTURES_S, comptée sur `horloge` (time.monotonic par
    défaut). `a_blanc` fait lire plantages et manques de mémoire même sans
    état de référence, sur les FENETRE_MAX_S dernières secondes : la passe
    à blanc les montre au lieu de les sauter."""
    horloge = horloge or time.monotonic
    obs = {}
    if reglages.get("fd", True):
        obs["fd"] = observer_fd(proc, uid)
        nr_open = _lire(os.path.join(proc, "sys", "fs", "nr_open"))
        if nr_open is not None and nr_open.strip().isdigit():
            obs["nr_open"] = int(nr_open)
    echeance = horloge() + BUDGET_LECTURES_S

    def restant():
        return max(DELAI_MIN_S, echeance - horloge())

    depuis, _ = fenetre(etat, maintenant, boot_id)
    if depuis is None and a_blanc:
        depuis = int(maintenant * _US) - FENETRE_MAX_S * _US
    if depuis is not None:
        if reglages.get("crash", True):
            absent = []

            def lancer_note(argv, **kw):
                try:
                    return lancer(argv, **kw)
                except FileNotFoundError:
                    absent.append(argv[0])
                    raise

            obs["plantages"] = observer_plantages(depuis, lancer_note, restant)
            if obs["plantages"] is None and absent:
                obs["coredumpctl_absent"] = True
        if reglages.get("oom", True):
            obs["oom"] = observer_oom(depuis, lancer, uid, restant)
    if reglages.get("io", True):
        obs["io"] = observer_io(proc)
    return obs


def _vu_a_blanc(obs, depuis):
    """Les lignes d'une passe à blanc sans état de référence : l'état de
    chaque lecture, puis le compte des plantages et des manques de mémoire
    vus depuis `depuis` (µs), « ? » pour une liste illisible."""
    lignes = []
    plantages = "?"
    if obs.get("coredumpctl_absent"):
        lignes.append(("crash-missing", {}))
    elif "plantages" in obs and obs["plantages"] is None:
        lignes.append(("crash-unreadable", {}))
    elif "plantages" in obs:
        plantages = sum(
            1
            for c in obs["plantages"]
            if isinstance(c.get("time"), int) and c["time"] > depuis
        )
    for o in obs.get("oom") or []:
        if o.get("illisible"):
            lignes.append(("oom-unreadable", {"source": o["source"]}))
    oom = len(_oom_retenus(obs.get("oom") or [], depuis))
    lignes.append(
        (
            "dry-run-seen",
            {
                "plantages": plantages,
                "oom": oom,
                "fenetre": FENETRE_MAX_S // 60,
            },
        )
    )
    return lignes


def _diffuser(notification, chemins, reglages, lancer, notifier, maintenant, textes):
    """Envoie la notification : le bouton par lancer_action() si elle est
    critique et que chemins["action"] le permet, sinon `notifier` ; puis
    le courriel si une adresse est réglée. Rend les lignes d'échec."""
    langue = reglages.get("langue", "fr")
    titre, corps = rendre_notification(notification, textes, langue)
    urgence = notification["urgence"]
    lignes = []
    bouton = False
    action_cfg = chemins.get("action")
    if urgence == "critical" and _config_action(action_cfg):
        bouton = lancer_action(
            action_cfg,
            os.path.dirname(os.path.abspath(chemins["etat"])),
            titre,
            corps,
            rendre_texte(C_BOUTON, {}, textes, langue),
            int(maintenant),
            lancer,
        )
        if not bouton:
            lignes.append(("action-failed", {}))
    if not bouton and not notifier(urgence, titre, corps):
        lignes.append(("notify-failed", {}))
    adresse = reglages.get("courriel") or ""
    if adresse and not envoyer_courriel(adresse, titre, corps, lancer):
        lignes.append(("mail-failed", {}))
    return lignes


def executer(
    chemins,
    reglages,
    lancer,
    notifier,
    maintenant,
    boot_id,
    dry_run=False,
    textes=None,
    ecrire=None,
    verbeux=False,
    proc="/proc",
    uid=None,
    horloge=None,
    reglages_lisibles=True,
):
    """Un passage complet ; rend le code de sortie du service.

    Lit l'état de chemins["etat"] (illisible : le passage repart de la
    base), observe, appelle passage(), puis écrit l'état par
    ecrire_json_atomique(). Un état impossible à écrire ne notifie PAS :
    le passage suivant renotifierait la même chose ; il écrit la ligne
    state-unwritable et rend 1. Ensuite toutes les lignes s'écrivent,
    puis seulement la notification part (`notifier(urgence, titre, corps)`,
    vrai si affichée) ; seuls ses échecs s'écrivent après elle, et ils ne
    sont pas une erreur du passage.

    dry_run n'écrit ni l'état ni ne notifie : les lignes, et la
    notification qui serait partie, sont affichées ; sans état de
    référence, plantages et manques de mémoire se lisent quand même sur la
    dernière fenêtre, et leur compte s'affiche. Chaque ligne passe
    par `ecrire` (stdout par défaut) ; verbeux ajoute un résumé. uid None
    prend le compte courant ; `horloge` est celle de observer().

    L'état garde, sous « reglages », la dernière lecture réussie des
    réglages. reglages_lisibles faux (fichier de réglages illisible) fait
    reprendre cette lecture, à défaut REGLAGES_DEFAUT, en gardant la langue
    de `reglages`, et écrit la ligne settings-unreadable."""
    ecrire = ecrire or _ecrire_stdout
    langue = reglages.get("langue", "fr")
    if uid is None:
        uid = os.getuid()
    sortie = []
    etat, lisible = lire_etat(chemins["etat"])
    if not lisible:
        sortie.append(("state-unreadable", {}))
    dernier_bon = (etat or {}).get("reglages")
    if reglages_lisibles:
        dernier_bon = reglages
    else:
        sortie.append(("settings-unreadable", {}))
        reglages = dict(normaliser_reglages(dernier_bon), langue=langue)
    # Sans état de référence, la passe à blanc observe quand même la
    # dernière fenêtre : passage() n'en fait rien, _vu_a_blanc() le dit.
    sans_base = dry_run and fenetre(etat, maintenant, boot_id)[0] is None
    obs = observer(
        etat,
        maintenant,
        reglages,
        boot_id,
        lancer,
        proc,
        uid,
        horloge,
        a_blanc=sans_base,
    )
    etat, notification, lignes = passage(
        etat, obs, maintenant, reglages, boot_id, repeter=dry_run
    )
    etat.pop("reglages", None)
    if dernier_bon is not None:
        etat["reglages"] = dernier_bon
    if not lisible and lignes[:1] == [("base", {})]:
        lignes = lignes[1:]
    if dry_run:
        lignes = [
            ("would-base", {}) if c == "base" else (c, champs) for c, champs in lignes
        ]
    sortie.extend(lignes)
    if sans_base and ("plantages" in obs or "oom" in obs):
        sortie.extend(_vu_a_blanc(obs, int(maintenant * _US) - FENETRE_MAX_S * _US))
    code = 0
    if not dry_run:
        try:
            ecrire_json_atomique(chemins["etat"], etat)
        except OSError as exc:
            nom = errno.errorcode.get(exc.errno or 0, type(exc).__name__)
            sortie.append(("state-unwritable", {"erreur": nom}))
            notification = None
            code = 1
    supplement = []
    if notification is not None and dry_run:
        titre, corps = rendre_notification(notification, textes, langue)
        sortie.append(
            (
                "would-notify",
                {"urgence": notification["urgence"], "titre": titre},
            )
        )
        supplement = ["  " + ligne for ligne in corps.splitlines()]
    if verbeux and code == 0:
        alertes = sum(1 for c, _ in lignes if c in _ALERTES)
        # Sans table, le texte affiché est la clé anglaise.
        sortie.append(
            (
                code_resume(alertes, langue if textes else "en"),
                {"processus": len(obs.get("fd") or []), "alertes": alertes},
            )
        )
    # Les lignes, alertes comprises, s'écrivent avant tout envoi : un
    # passage tué pendant les envois (délai de l'unité) les laisse dans le
    # journal. Après les envois ne s'écrivent que leurs échecs.
    for cle, champs in sortie:
        ecrire(rendre_texte(LIGNES[cle], champs, textes, langue))
    for texte in supplement:
        ecrire(texte)
    if notification is not None and not dry_run:
        echecs = _diffuser(
            notification,
            chemins,
            reglages,
            lancer,
            notifier,
            maintenant,
            textes,
        )
        for cle, champs in echecs:
            ecrire(rendre_texte(LIGNES[cle], champs, textes, langue))
    return code
