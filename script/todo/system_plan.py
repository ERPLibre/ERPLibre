#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le constructeur commun des plans système.

Un plan est un dict à sept clés, que system_plan_menu.appliquer montre
puis exécute :

    {"ok": bool, "reason": code ou None, "details": {...},
     "plan": [[argv], ...], "files": {fichier temporaire: contenu},
     "warnings": [{"code": ..., ...}], "nix": texte ou None}

resultat et refus le construisent ; une valeur omise devient une liste ou
un dict neuf, jamais partagé d'un appel à l'autre, et une valeur donnée est
gardée telle quelle, sans copie. sous, existe et installer_fichier lisent
sous la racine de `etat` (« / » par défaut) : un test fabrique son
arborescence et la lui donne.

Ce module ne rend que des codes et des argv, jamais une phrase ; il ne
lance rien.
"""

import os


def resultat(
    ok=True,
    reason=None,
    details=None,
    plan=None,
    files=None,
    warnings=None,
    nix=None,
):
    """Le plan aux sept clés ; details, plan, files et warnings omis (None)
    valent un dict ou une liste neuve."""
    return {
        "ok": ok,
        "reason": reason,
        "details": {} if details is None else details,
        "plan": [] if plan is None else plan,
        "files": {} if files is None else files,
        "warnings": [] if warnings is None else warnings,
        "nix": nix,
    }


def refus(reason, details=None, warnings=None):
    """Le plan refusé pour `reason` : ok faux, plan et files vides."""
    return resultat(False, reason, details=details, warnings=warnings)


def sous(racine, chemin):
    """`chemin` absolu, lu sous `racine`."""
    return os.path.join(racine, chemin.lstrip("/"))


def existe(etat, chemin):
    """Vrai si `chemin` existe sous la racine de `etat`, lien cassé
    compris."""
    return os.path.lexists(sous(etat.get("racine", "/"), chemin))


def installer_fichier(etat, dossier_tmp, nom_tmp, dest, contenu, stamp):
    """(plan, files) qui remplacent le fichier de root `dest` par
    `contenu` : une copie de sauvegarde s'il existe, puis « sudo install »
    depuis un fichier temporaire de l'utilisateur."""
    tmp = os.path.join(dossier_tmp, nom_tmp)
    plan = []
    if existe(etat, dest):
        plan.append(["sudo", "cp", "-a", dest, f"{dest}.bak-{stamp}"])
    plan.append(["sudo", "install", "-D", "-m", "0644", tmp, dest])
    return plan, {tmp: contenu}
