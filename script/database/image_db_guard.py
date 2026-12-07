#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Rendre non committable toute archive .zip déposée dans image_db/.

image_db/ est un clone du dépôt PUBLIC ERPLibre_image_db, posé par repo
sync. TODO y écrit par défaut une sauvegarde créée ou téléchargée, et un
nom nu passé à db_restore.py y est cherché : la sauvegarde d'une base de
client y devient un fichier non suivi d'un dépôt public, qu'un
« git add -A » dans ce clone indexe.

La garde écrit « *.zip » dans le fichier d'exclusion LOCAL de ce clone
(« git rev-parse --git-path info/exclude », dans .repo/projects/ quand
repo l'a cloné) : aucune archive .zip non suivie n'y apparaît plus à
« git status » ni n'entre par « git add -A ». Tout autre fichier non suivi
reste visible, comme dans n'importe quel dépôt. Les images déjà suivies
restent suivies et leurs modifications restent visibles : une règle
d'exclusion ne s'applique pas à un fichier suivi. Ajouter une nouvelle
image au dépôt public demande « git add -f », un geste délibéré.

L'exclusion locale plutôt qu'un .gitignore commité dans ERPLibre_image_db :
elle protège chaque checkout dès sa prochaine synchronisation, quel que soit
le commit gelé de ce dépôt, et n'impose rien à qui clone le dépôt d'images
pour y travailler. Le fichier d'exclusion n'est réécrit par aucune commande
de repo ni de git.

L'exclusion a un prix : pour git, une archive non suivie IGNORÉE est jetable.
Quand l'amont ajoute un fichier du même nom, le sync ou le pull suivant
l'écrase sans rien dire, là où un fichier non suivi visible le fait
refuser (« untracked working tree files would be overwritten »). Une
sauvegarde gardée ici ne porte donc jamais le nom d'une image publiée
(odoo<version>_*.zip) ; celle d'un client vit hors du checkout et se
restaure par son chemin.

Sans effet quand image_db/ n'est pas la racine d'un clone git : écrire
ailleurs toucherait l'exclusion du dépôt qui le contient.

    image_db_guard.py [--root RACINE]   # rend 0, même sans image_db/
"""

import argparse
import os
import subprocess
import sys

DOSSIER = "image_db"
MARQUE = "# ERPLibre script/database/image_db_guard.py"
BLOC = (
    f"{MARQUE}\n"
    "# Clone of a public repository: an untracked .zip (a database backup)\n"
    "# is never shown nor staged here. A new image needs « git add -f ».\n"
    "*.zip\n"
)


def _git(clone, *args):
    res = subprocess.run(
        ["git", "-C", clone, *args], capture_output=True, text=True, check=False
    )
    return res.returncode, res.stdout.strip()


def fichier_exclusion(racine="."):
    """Le fichier info/exclude du clone image_db/ de `racine`, absolu, ou
    None quand image_db/ n'est pas la racine d'un clone git."""
    clone = os.path.join(racine, DOSSIER)
    if not os.path.isdir(clone):
        return None
    code, top = _git(clone, "rev-parse", "--show-toplevel")
    if code or os.path.realpath(top) != os.path.realpath(clone):
        return None
    code, chemin = _git(clone, "rev-parse", "--git-path", "info/exclude")
    if code or not chemin:
        return None
    return chemin if os.path.isabs(chemin) else os.path.join(clone, chemin)


def proteger(racine="."):
    """Pose BLOC dans l'exclusion locale d'image_db/, une seule fois.
    Rend (chemin du fichier, vrai s'il a été écrit), ou (None, False)
    quand il n'y a pas de clone à protéger."""
    chemin = fichier_exclusion(racine)
    if not chemin:
        return None, False
    try:
        with open(chemin, encoding="utf-8") as fh:
            texte = fh.read()
    except FileNotFoundError:
        texte = ""
    if MARQUE in texte:
        return chemin, False
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    separateur = "" if not texte or texte.endswith("\n") else "\n"
    with open(chemin, "a", encoding="utf-8") as fh:
        fh.write(f"{separateur}{BLOC}")
    return chemin, True


def main(argv=None):
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
    )
    parser.add_argument("--root", default=".", help="ERPLibre root (default: .)")
    args = parser.parse_args(argv)
    chemin, ecrit = proteger(args.root)
    if ecrit:
        print(f"image_db: untracked .zip files are now excluded ({chemin})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
