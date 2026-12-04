#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le flux commun des programmes de lecture lancés en root.

programme_root() enchaîne deux temps. « sudo -v » authentifie en
interactif, sur le terminal de l'appelant, sans délai ni capture : la
saisie du mot de passe n'est pas comptée, et rien ne s'exécute en root.
Puis « sudo -n -- python3 -I - » lance le programme, passé sur l'entrée
standard : il ne figure pas dans la liste des processus, et root n'exécute
que ce texte, sans le venv ni le dépôt dans son chemin d'import. Un délai
écoulé tue sudo, ce qu'on ne fait jamais pendant l'invite du mot de passe.

La sortie standard porte le JSON du programme ; la sortie d'erreur est
capturée pour classer un échec, et n'est jamais écrite telle quelle :
l'appelant affiche une trace par system_menu.affichable(). Ce module ne
contient aucune phrase.
"""

import json
import subprocess

# Ce qu'imprime un programme Python qui plante : une trace, ou, pour une
# SyntaxError qui n'en imprime pas, sa position dans l'entrée standard.
_MARQUES_TRACE = ("Traceback", 'File "<stdin>"', "SyntaxError")


def programme_root(code, args=(), delai=30, lancer=subprocess.run):
    """(sortie_json, None) quand le programme `code`, lancé en root avec
    les arguments `args` et `delai` secondes au plus, réussit : sortie_json
    est sa sortie standard décodée en JSON.

    (None, None) pour un refus : sudo -v refusé, absent ou interrompu,
    sudo -n refusé, délai écoulé, Ctrl-C que seul le programme root reçoit
    (code -2 ou 130, ou trace KeyboardInterrupt), sortie qui n'est pas du
    JSON. (None, trace) quand le programme plante : trace est sa sortie
    d'erreur, que l'appelant affiche."""
    try:
        if lancer(["sudo", "-v"]).returncode != 0:
            return None, None
    except (OSError, KeyboardInterrupt):
        return None, None
    try:
        res = lancer(
            ["sudo", "-n", "--", "python3", "-I", "-", *args],
            input=code,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            timeout=delai,
        )
    except (
        OSError,
        KeyboardInterrupt,
        subprocess.TimeoutExpired,
        UnicodeDecodeError,
    ):
        return None, None
    erreur = res.stderr or ""
    if res.returncode != 0:
        if res.returncode in (-2, 130) or "KeyboardInterrupt" in erreur:
            return None, None
        if any(m in erreur for m in _MARQUES_TRACE):
            return None, erreur
        return None, None
    try:
        return json.loads(res.stdout or ""), None
    except ValueError:
        return None, None
