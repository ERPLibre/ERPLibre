#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Bases PostgreSQL jetables des tests : une par processus.

Un nom fixe se partage entre deux passages simultanés du même fichier —
deux lanceurs branchés sur le même serveur, ou `--repeat` — qui se
suppriment la base l'un sous l'autre. Le nom porte donc le pid du
processus : `<prefixe>_<pid>`.

Un passage tué avant son `tearDownClass` laisse sa base derrière lui, et un
`dropdb` refusé parce qu'une session finit de sortir en laisse une autre.
`nettoyer_les_restes` supprime, au démarrage, les bases du même préfixe
dont le pid ne désigne plus aucun processus. Le doute garde la base : un
pid vivant, même recyclé par un processus sans rapport, la conserve, et un
nom qui ne suit pas exactement le motif n'est jamais touché — l'ancien nom
fixe sans pid compris, qu'un lanceur d'une version antérieure peut encore
utiliser.

Le pid se lit dans l'espace de processus de cet hôte : un lanceur d'un
autre espace (un conteneur) qui partagerait le même serveur verrait ses
bases prises pour des restes. Les tests parlent au serveur local, par le
socket par défaut de psql.
"""

import os
import re
import subprocess


def nom_de_base(prefixe, pid=None):
    """`<prefixe>_<pid>`, le pid du processus courant par défaut."""
    return f"{prefixe}_{os.getpid() if pid is None else pid}"


def pid_vivant(pid):
    """Vrai si `pid` désigne un processus existant sur cet hôte.

    `os.kill(pid, 0)` n'envoie aucun signal, il vérifie seulement que le
    processus existe. Un refus de permission vient d'un processus qui
    existe sous un autre utilisateur : vivant.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OverflowError, ValueError):
        # Hors de la plage des pid : aucun processus ne le porte.
        return False
    return True


def restes_a_supprimer(noms, prefixe, vivant=pid_vivant, soi=None):
    """Les noms de `noms` qui sont des restes de `prefixe`, dans l'ordre.

    Un reste s'écrit exactement `<prefixe>_<pid>` — pid décimal sans zéro
    de tête, comme `nom_de_base` l'écrit — et son pid n'est ni `soi` (le
    processus courant par défaut) ni un processus pour lequel `vivant` rend
    vrai. Fonction pure si `vivant` l'est : aucune base n'est lue ni
    supprimée ici.
    """
    soi = os.getpid() if soi is None else soi
    motif = re.compile(re.escape(prefixe) + r"_([1-9][0-9]{0,9})")
    restes = []
    for nom in noms:
        trouve = motif.fullmatch(nom)
        if not trouve:
            continue
        pid = int(trouve.group(1))
        if pid == soi or vivant(pid):
            continue
        restes.append(nom)
    return restes


def nettoyer_les_restes(prefixe, executer=subprocess.run):
    """Supprime les restes de `prefixe` sur le serveur ; rend leurs noms.

    Liste les bases depuis `template1`, qui existe sur tout serveur, puis
    `dropdb --if-exists` sur chaque reste. Un échec de lecture ou de
    suppression n'interrompt rien : le nettoyage est un ménage, le test
    garde son propre nom de base. `executer` reçoit les mêmes arguments
    que `subprocess.run`.
    """
    lu = executer(
        [
            "psql",
            "-X",
            "-w",
            "-At",
            "-d",
            "template1",
            "-c",
            "SELECT datname FROM pg_database",
        ],
        capture_output=True,
        text=True,
    )
    if lu.returncode:
        return []
    restes = restes_a_supprimer(lu.stdout.split(), prefixe)
    supprimes = []
    for nom in restes:
        fait = executer(["dropdb", "--if-exists", nom], capture_output=True, text=True)
        if not fait.returncode:
            supprimes.append(nom)
    return supprimes
