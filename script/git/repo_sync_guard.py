#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Avertir, avant un « repo sync », des dépôts posés sur une branche datée.

La mise à niveau (`repo_apply`) rebase chaque fork sur une copie datée,
« <branche>_maj_<AAAAMMJJ> », et y laisse HEAD. « repo sync » remet chaque
dépôt sur la révision du manifeste en DÉTACHANT HEAD, sans un mot : la
branche datée garde ses commits, mais le travail en cours semble avoir
disparu de l'arbre. Ce module nomme ces dépôts et la commande qui y
ramène, avant que le sync ne parte.

Il ne fait que lire et ne bloque jamais : il rend toujours 0, et un
checkout sans « .repo/project.list » n'a rien à signaler. Deux dépôts n'y
figurent pas :

- celui dont un rebase est en cours : HEAD y est déjà détachée, et
  « repo sync » refuse lui-même de toucher à ce dépôt ;
- celui dont le manifeste local suit la branche datée elle-même (sa
  « revision », ou son « upstream » une fois gelé) : le sync vise cette
  même branche, et quand HEAD est déjà sur sa cible, il la laisse en place.

    python script/git/repo_sync_guard.py [--racine DOSSIER] [CHEMIN ...]

Sans CHEMIN, tous les projets de « .repo/project.list » sont lus ; avec,
seulement ceux-là, comme un « repo sync CHEMIN ».
"""

import argparse
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
)

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


REPO_ROOT = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
)
LISTE_PROJETS = os.path.join(".repo", "project.list")
MANIFESTE_LOCAL = os.path.join(
    ".repo", "local_manifests", "erplibre_manifest.xml"
)

# Les noms de `repo_apply.nom_branche` (« _maj_ ») et de
# `repo_apply.nom_par_defaut_branche` (« _avant_maj_ ») : la copie datée
# et la sauvegarde d'avant la passe.
BRANCHE_DATEE = re.compile(r"_maj_\d{8}$")


def projets(racine):
    """Les chemins de « .repo/project.list », relatifs à `racine`, ou []."""
    try:
        with open(os.path.join(racine, LISTE_PROJETS), encoding="utf-8") as fh:
            return [x.strip() for x in fh if x.strip()]
    except OSError:
        return []


def suivies(racine):
    """{chemin: branches nommées par le manifeste local}, ou {} quand il
    manque ou ne se lit pas.

    Les branches d'un projet sont sa « revision » (celle de « <default> »
    à défaut), son « upstream » et sa « dest-branch » : un manifeste gelé
    porte le commit dans « revision » et la branche dans les deux autres.
    """
    try:
        arbre = ET.parse(os.path.join(racine, MANIFESTE_LOCAL)).getroot()
    except (OSError, ET.ParseError):
        return {}
    defaut = arbre.find("default")
    revision = defaut.get("revision") if defaut is not None else None
    par_chemin = {}
    for projet in arbre.findall("project"):
        noms = {
            projet.get("revision") or revision,
            projet.get("upstream"),
            projet.get("dest-branch"),
        }
        chemin = projet.get("path") or projet.get("name")
        par_chemin[chemin] = {x for x in noms if x}
    return par_chemin


def branche_courante(chemin):
    """La branche de HEAD, ou None quand HEAD est détachée ou que `chemin`
    n'est pas un clone."""
    if not os.path.isdir(chemin):
        return None
    res = subprocess.run(
        ["git", "-C", chemin, "symbolic-ref", "-q", "--short", "HEAD"],
        capture_output=True,
        text=True,
    )
    if res.returncode:
        return None
    return res.stdout.strip() or None


def branches_datees(racine, chemins=None):
    """[(chemin relatif, branche)] des dépôts dont HEAD est sur une branche
    datée que le manifeste local ne suit pas, dans l'ordre de `chemins`
    (ou de « project.list »)."""
    manifeste = suivies(racine)
    lst = []
    for relatif in chemins or projets(racine):
        branche = branche_courante(os.path.join(racine, relatif))
        if (
            branche
            and BRANCHE_DATEE.search(branche)
            and branche not in manifeste.get(relatif, ())
        ):
            lst.append((relatif, branche))
    return lst


def rendu(lst):
    """Le texte de l'avertissement, vide quand `lst` l'est."""
    if not lst:
        return ""
    lignes = [
        f"⚠️  {t('repo sync will detach HEAD from these dated upgrade branches:')}"
    ]
    for chemin, branche in lst:
        lignes.append(f"   {chemin} ({branche})")
    lignes.append(
        f"   {t('The branches keep their commits. To return to one after the sync:')}"
    )
    for chemin, branche in lst:
        lignes.append(f"   git -C {chemin} switch {branche}")
    return "\n".join(lignes)


def avertir(racine=REPO_ROOT, chemins=None, sortie=None):
    """Écrit l'avertissement sur `sortie` (stderr par défaut). Rend la liste
    des dépôts signalés."""
    lst = branches_datees(racine, chemins)
    if lst:
        print(rendu(lst), file=sortie or sys.stderr, flush=True)
    return lst


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--racine", default=REPO_ROOT)
    parser.add_argument("chemins", nargs="*")
    args = parser.parse_args(argv)
    avertir(args.racine, args.chemins or None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
