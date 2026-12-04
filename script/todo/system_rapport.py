#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Sauvegarde des rapports du menu Système.

Un rapport décrit un poste (processus, chemins, journaux) : il est écrit
dans `<checkout>/private/diagnostic/`, dossier en 0700, fichier en 0600.
Le dossier est ancré à la racine du checkout et non au répertoire courant,
sinon le rapport tombe là où l'on a lancé la commande.
"""

import datetime
import os
from pathlib import Path


def racine_checkout():
    """Racine du checkout qui contient ce module."""
    return str(Path(__file__).resolve().parents[2])


def sauver(nom, lignes, racine=None, maintenant=None):
    """Écrit `lignes` dans `<racine>/private/diagnostic/<nom>_<horodatage>.txt`
    et rend le chemin.

    Le fichier est créé en 0600 avec O_EXCL : un nom déjà pris reçoit le
    suffixe `_2`, `_3`… plutôt que d'être écrasé. Le dossier repasse en
    0700 même s'il existait : le mode de makedirs ne vaut qu'à la création,
    et l'umask le rogne. Une OSError (disque plein, droits) remonte à
    l'appelant.
    """
    racine = racine or racine_checkout()
    maintenant = maintenant or datetime.datetime.now()
    dossier = os.path.join(racine, "private", "diagnostic")
    os.makedirs(dossier, mode=0o700, exist_ok=True)
    os.chmod(dossier, 0o700)
    base = f"{nom}_{maintenant.strftime('%Y-%m-%d_%H%M%S')}"
    rang = 1
    while True:
        suffixe = "" if rang == 1 else f"_{rang}"
        chemin = os.path.join(dossier, f"{base}{suffixe}.txt")
        try:
            fd = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            rang += 1
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lignes) + "\n")
        return chemin
