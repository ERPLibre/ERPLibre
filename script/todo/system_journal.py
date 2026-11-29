#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le journal systemd : construction des requêtes journalctl, lecture des
entrées JSON, filtre et regroupement.

Le module ne contient aucune phrase affichée : le menu traduit et affiche.
Les lectures sont paresseuses, une entrée à la fois, pour qu'un démon qui
inonde le journal ne charge pas toute la sortie en mémoire."""

import json
import os
import re
import subprocess
from datetime import datetime

# Identifiant syslog du service de surveillance : ses propres lignes citent
# les motifs recherchés et se retrouveraient sinon dans les résultats.
IDENT_SURVEILLANCE = "erplibre-system-watch"

RECHERCHES = {
    "oom": (
        "Out of memory|oom-kill|invoked oom-killer|Killed process|"
        "due to memory pressure|oom_reaper|OOM killer"
    ),
    "fd": "Too many open files|Trop de fichiers ouverts|EMFILE|ENFILE",
    "crash": "segfault|SIGSEGV|SIGABRT|core dumped|general protection",
}

PERIODES = ("1h", "24h", "today", "boot", "prev-boot", "range")

_LIGNES_DEFAUT = 200
_DELAI_SONDE = 5
# La correspondance qui retient les messages du noyau, sur toute période.
_NOYAU = "_TRANSPORT=kernel"


def lire_date(texte, maintenant):
    """Lit `AAAA-MM-JJ HH:MM` ou `HH:MM` (le jour de `maintenant`) et rend
    `AAAA-MM-JJ HH:MM:00`, ou None si le texte n'est pas une date valide."""
    texte = (texte or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%H:%M"):
        try:
            d = datetime.strptime(texte, fmt)
        except ValueError:
            continue
        if fmt == "%H:%M":
            d = d.replace(
                year=maintenant.year,
                month=maintenant.month,
                day=maintenant.day,
            )
        return d.strftime("%Y-%m-%d %H:%M:00")
    return None


def _argv(params, grep_ok, sortie):
    """Assemble la commande : portée, période, priorité, puis sortie et
    recherche, enfin `--no-pager -q`. `sortie` vaut `json` ou `short-iso`.

    La portée noyau est la correspondance `_TRANSPORT=kernel` et non `-k` :
    `-k` implique `-b`, et une période plus longue que le démarrage en
    cours y serait ignorée sans un mot."""
    a = ["journalctl"]
    portee = params.get("portee")
    if portee == "user":
        a.append("--user")
    elif portee == "kernel":
        a.append(_NOYAU)
    periode = params.get("periode")
    if periode == "1h":
        a.append("--since=-1h")
    elif periode == "24h":
        a.append("--since=-24h")
    elif periode == "today":
        a.append("--since=today")
    elif periode == "boot":
        a.append("-b")
    elif periode == "prev-boot":
        a += ["-b", "-1"]
    elif periode == "range":
        a.append("--since=%s" % params.get("debut"))
        if params.get("fin"):
            a.append("--until=%s" % params["fin"])
    if params.get("priorite"):
        a += ["-p", params["priorite"]]
    recherche = params.get("recherche")
    if not recherche:
        a += ["-o", sortie, "-n", str(params.get("lignes") or _LIGNES_DEFAUT)]
    else:
        a += ["-o", sortie]
        motif = None
        if recherche == "app":
            a.append("SYSLOG_IDENTIFIER=%s" % params.get("app"))
        elif recherche == "libre":
            motif = params.get("motif")
        else:
            motif = RECHERCHES[recherche]
        if motif is not None and grep_ok:
            # --grep est sensible à la casse dès qu'une majuscule paraît
            # dans le motif ; --case-sensitive=no uniformise.
            a += ["--grep=%s" % motif, "--case-sensitive=no"]
    a += ["--no-pager", "-q"]
    return a


def argv(params, grep_ok):
    """Commande journalctl exécutée : sans recherche, une sortie `short-iso`
    bornée par `lignes` ; avec recherche, une sortie JSON que `entrees`
    relit. Sans `--grep` disponible, le motif reste à appliquer par
    `filtrer`."""
    return _argv(
        params, grep_ok, "json" if params.get("recherche") else "short-iso"
    )


def argv_lisible(params):
    """La même commande en `short-iso`, avec `--grep` : celle que
    l'utilisateur peut recopier dans un terminal."""
    return _argv(params, True, "short-iso")


def grep_disponible(lancer=subprocess.run):
    """Vrai si journalctl sait filtrer par motif. Une build sans PCRE2 le
    dit sur stderr ; le code de sortie ne départage pas, car « aucune
    correspondance » rend aussi 1."""
    cmd = [
        "journalctl",
        "--user",
        "-q",
        "--no-pager",
        "--grep=x",
        "--since=now",
        "--until=now",
    ]
    env = dict(os.environ, LC_ALL="C")
    try:
        r = lancer(
            cmd,
            capture_output=True,
            text=True,
            env=env,
            timeout=_DELAI_SONDE,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    err = (r.stderr or "").lower()
    return "without pattern matching" not in err and "pcre" not in err


def _message(valeur):
    """MESSAGE vaut un texte, une liste d'octets (contenu non UTF-8) ou
    None (champ au-delà de la taille maximale)."""
    if valeur is None:
        return ""
    if isinstance(valeur, list):
        try:
            return bytes(valeur).decode("utf-8", errors="replace")
        except (TypeError, ValueError):
            return ""
    return str(valeur)


def entrees(lignes):
    """Itère les entrées d'une sortie `-o json` (un objet par ligne), avec
    MESSAGE normalisé en texte. Une ligne illisible est ignorée."""
    for brut in lignes:
        brut = brut.strip()
        if not brut:
            continue
        try:
            e = json.loads(brut)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        e["MESSAGE"] = _message(e.get("MESSAGE"))
        yield e


def filtrer(entrees, regex):
    """Écarte les lignes du service de surveillance, puis garde celles dont
    MESSAGE correspond à `regex` (sans tenir compte de la casse). La regex
    est compilée une fois ; une regex invalide lève `re.error`, que
    l'appelant attrape."""
    motif = re.compile(regex, re.IGNORECASE) if regex else None
    for e in entrees:
        if e.get("SYSLOG_IDENTIFIER") == IDENT_SURVEILLANCE:
            continue
        if motif is not None and not motif.search(e.get("MESSAGE") or ""):
            continue
        yield e


def _micros(valeur):
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


def regrouper(entrees):
    """Regroupe par (programme, pid) en un seul passage, à mémoire bornée
    par le nombre de groupes. Chaque groupe rend nombre, première et
    dernière date (µs, None si absente) et le premier message ; tri par
    nombre décroissant, puis programme."""
    groupes = {}
    for e in entrees:
        programme = e.get("SYSLOG_IDENTIFIER") or e.get("_COMM") or ""
        cle = (programme, e.get("_PID"))
        t = _micros(e.get("__REALTIME_TIMESTAMP"))
        g = groupes.get(cle)
        if g is None:
            groupes[cle] = {
                "programme": programme,
                "pid": e.get("_PID"),
                "nombre": 1,
                "premiere": t,
                "derniere": t,
                "exemple": e.get("MESSAGE", ""),
            }
            continue
        g["nombre"] += 1
        if t is not None:
            if g["premiere"] is None or t < g["premiere"]:
                g["premiere"] = t
            if g["derniere"] is None or t > g["derniere"]:
                g["derniere"] = t
    return sorted(
        groupes.values(), key=lambda g: (-g["nombre"], g["programme"])
    )


# Ce que journalctl écrit, sous LC_ALL=C, à un compte hors des groupes
# adm, systemd-journal et wheel : il ne lit que ses propres fichiers, et
# sort pourtant avec le code 0. `-q` masque cette ligne.
_INDICE_PARTIEL = "not seeing messages from other users"


def droits(lancer=subprocess.run):
    """Dit quels journaux l'utilisateur courant lit. `journalctl -n1` sous
    LC_ALL=C : une erreur, un délai dépassé ou un code non nul veut dire
    illisible. Le système et le noyau se sondent sans `-q`, et la mention
    « not seeing messages from other users » (sortie ou erreur, sans tenir
    compte de la casse) veut dire illisible malgré un code 0 : le compte
    ne voit alors que ses propres entrées. Le journal --user est toujours
    le sien : la mention n'y compte pas."""
    sondes = {
        "user": ["--user", "-q"],
        "system": [],
        "kernel": [_NOYAU],
    }
    env = dict(os.environ, LC_ALL="C")
    res = {}
    for nom, opts in sondes.items():
        cmd = ["journalctl"] + opts + ["-n1", "--no-pager"]
        try:
            r = lancer(
                cmd,
                capture_output=True,
                text=True,
                env=env,
                timeout=_DELAI_SONDE,
            )
        except (OSError, subprocess.SubprocessError):
            res[nom] = False
            continue
        texte = f"{r.stdout or ''}\n{r.stderr or ''}".lower()
        partiel = nom != "user" and _INDICE_PARTIEL in texte
        res[nom] = r.returncode == 0 and not partiel
    return res
