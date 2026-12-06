#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les tests uiautomator de l'application mobile, vus du TODO : leur
lanceur, leur ligne de commande et leur fichier de configuration.

Le lanceur, `test-uiautomator/run.py`, vit dans le dépôt de l'application
(APP_MOBILE sous la racine) et pilote le téléphone par adb depuis le PC :

    python3 run.py [scénario ...] [--serial S] [--list]

Il sort en 0 quand rien n'a échoué, en 1 quand une vérification a échoué,
en 2 quand il n'a pas pu démarrer. Sa configuration est un fichier
`CLÉ=VALEUR`, `private/mobile/uiautomator.env` à la racine du dépôt ou
celui que nomme UIA_CONFIG ; une variable d'environnement UIA_* l'emporte
sur la même clé du fichier. Ce module en lit et en écrit les mêmes règles.

Le module ne contient aucune phrase affichée ni aucune invite : le menu
(mobile_menu) traduit et affiche.
"""

import contextlib
import os
import tempfile
from pathlib import Path

from script.todo import mobile_adb

#: Le dépôt de l'application mobile, relatif à la racine du dépôt.
APP_MOBILE = Path("mobile") / "erplibre_home_mobile"

#: Le lanceur des tests, relatif au dépôt de l'application.
RUN_PY = Path("test-uiautomator") / "run.py"

#: Le scénario en lecture seule, et ceux qui créent des notes sur le
#: téléphone et les synchronisent vers le serveur configuré.
LECTURE_SEULE = "migration_history"
CREE_ET_SYNCHRONISE = "create_and_sync"
ETOILES = "sync_stars"
ECRIVENT = (CREE_ET_SYNCHRONISE, ETOILES)

SERVEUR = "UIA_SYNC_SERVER"
PROJET = "UIA_SYNC_PROJECT"
SERIE = "UIA_SERIAL"

#: Le code de sortie de run.py -> sa signification, clé du menu.
CODES = {0: "ok", 1: "failed", 2: "not_started"}


def app_dir(racine):
    """Le dépôt de l'application mobile sous `racine`."""
    return Path(racine) / APP_MOBILE


def run_py(racine):
    """Le chemin de run.py, ou None quand le dépôt de l'application ne le
    porte pas (absent, ou sur une branche qui ne l'a pas)."""
    chemin = app_dir(racine) / RUN_PY
    return chemin if chemin.is_file() else None


def config_path(racine, environ=None):
    """Le fichier de configuration que run.py lira : UIA_CONFIG s'il est
    posé, sinon `<racine>/private/mobile/uiautomator.env`.

    run.py part du dépôt de l'application (le menu y fait `cd`) et lit un
    UIA_CONFIG relatif depuis ce dossier : le même chemin relatif est donc
    résolu ici contre app_dir(racine), et non contre le dossier courant du
    TODO, pour que les deux lisent le même fichier."""
    env = os.environ if environ is None else environ
    if env.get("UIA_CONFIG"):
        chemin = Path(env["UIA_CONFIG"])
        return chemin if chemin.is_absolute() else app_dir(racine) / chemin
    return Path(racine) / "private" / "mobile" / "uiautomator.env"


def _sans_export(ligne):
    """La ligne nettoyée, préfixe `export ` retiré ; "" pour une ligne vide
    ou un commentaire, que run.py saute."""
    ligne = ligne.strip()
    if not ligne or ligne.startswith("#"):
        return ""
    if ligne.startswith("export "):
        ligne = ligne[len("export ") :].lstrip()
    return ligne


def _cle_valeur(ligne):
    """(clé, valeur) d'une ligne `CLÉ=VALEUR`, ou None pour une ligne vide,
    un commentaire ou une ligne sans `=`. Préfixe `export ` accepté, une
    paire de guillemets identiques autour de la valeur retirée : la lecture
    de run.py. Une ligne sans `=`, que run.py refuse, est ignorée ici ;
    lines_without_equals la signale."""
    ligne = _sans_export(ligne)
    if "=" not in ligne:
        return None
    cle, valeur = ligne.split("=", 1)
    cle, valeur = cle.strip(), valeur.strip()
    if len(valeur) >= 2 and valeur[0] == valeur[-1] and valeur[0] in "\"'":
        valeur = valeur[1:-1]
    return cle, valeur


def read_file(chemin):
    """Les valeurs du fichier, {} s'il n'existe pas."""
    chemin = Path(chemin)
    if not chemin.is_file():
        return {}
    valeurs = {}
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        paire = _cle_valeur(ligne)
        if paire:
            valeurs[paire[0]] = paire[1]
    return valeurs


def lines_without_equals(chemin):
    """Les numéros (à partir de 1) des lignes du fichier qui ne sont ni
    vides, ni un commentaire, ni `CLÉ=VALEUR` : run.py refuse un fichier
    qui en porte une. [] quand le fichier n'existe pas."""
    chemin = Path(chemin)
    if not chemin.is_file():
        return []
    return [
        numero
        for numero, ligne in enumerate(
            chemin.read_text(encoding="utf-8").splitlines(), start=1
        )
        if _sans_export(ligne) and "=" not in _sans_export(ligne)
    ]


def effective(fichier, environ=None):
    """Les valeurs que run.py verra : celles du fichier, puis chaque UIA_*
    non vide de l'environnement par-dessus (UIA_CONFIG excepté)."""
    env = os.environ if environ is None else environ
    valeurs = dict(fichier)
    for cle, valeur in env.items():
        if cle.startswith("UIA_") and cle != "UIA_CONFIG" and valeur != "":
            valeurs[cle] = valeur
    return valeurs


def write_file(racine, chemin, valeurs):
    """Pose `valeurs` dans le fichier `chemin`, en gardant ses autres
    lignes — clés, commentaires — à leur place ; une clé absente s'ajoute
    à la fin. Le fichier est écrit en 0600 : il nomme un serveur.

    L'écriture passe par un fichier temporaire du même dossier, créé en
    0600, qui remplace l'ancien par os.replace : une interruption laisse
    l'ancien fichier entier, jamais un fichier à moitié écrit.

    Sous `<racine>/private/mobile`, le dossier est créé ou remis en 0700
    par mobile_adb.private_dir ; ailleurs (UIA_CONFIG), seul un dossier
    manquant est créé, en 0700, et un dossier existant garde ses droits.
    ValueError, sans rien écrire : une valeur porte une fin de ligne, ou
    le fichier porte une ligne sans `=` (lines_without_equals)."""
    chemin = Path(chemin)
    for cle, valeur in valeurs.items():
        if "\n" in valeur or "\r" in valeur:
            raise ValueError(cle)
    if lines_without_equals(chemin):
        raise ValueError(str(chemin))
    prive = Path(racine) / "private" / "mobile"
    if chemin.parent.resolve() == prive.resolve():
        mobile_adb.private_dir(racine)
    else:
        chemin.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lignes = []
    if chemin.is_file():
        lignes = chemin.read_text(encoding="utf-8").splitlines()
    restantes = dict(valeurs)
    for i, ligne in enumerate(lignes):
        paire = _cle_valeur(ligne)
        if paire and paire[0] in restantes:
            lignes[i] = f"{paire[0]}={restantes.pop(paire[0])}"
    lignes += [f"{cle}={valeur}" for cle, valeur in restantes.items()]
    # mkstemp crée le fichier en 0600, exclusif à ce processus.
    fd, temporaire = tempfile.mkstemp(
        dir=chemin.parent, prefix=f".{chemin.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lignes) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporaire, chemin)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporaire)
        raise


def argv(python, run, scenarios=(), serial=None, lister=False):
    """L'argv de run.py : `python run [scénario ...] [--serial S]`, ou
    `python run --list`. Sans scénario, run.py les lance tous."""
    if lister:
        return [str(python), str(run), "--list"]
    commande = [str(python), str(run), *scenarios]
    if serial:
        commande += ["--serial", serial]
    return commande


def writes(scenarios):
    """Vrai quand l'un des `scenarios` écrit sur le serveur ; la liste vide
    les lance tous, donc aussi ceux qui écrivent."""
    return not scenarios or any(s in ECRIVENT for s in scenarios)


def meaning(code):
    """La clé de CODES pour le code de sortie de run.py, "other" pour un
    code que run.py ne rend pas (interruption, interpréteur absent)."""
    return CODES.get(code, "other")
