#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les couleurs du TODO, et les entrées « [0] Retour » et « [0] Quitter ».

La couleur ne s'écrit que vers un terminal qui la montre : pas quand
NO_COLOR est défini (https://no-color.org), ni sous TERM=dumb, ni quand la
sortie n'est pas un terminal — un tube, un fichier, la capture d'un test y
reçoivent le texte nu. Le journal de session retire de toute façon les
séquences ANSI.
"""

import os
import sys

from script.todo.todo_i18n import t

# Bleu poudre (#B0E0E6) en couleur vraie ; le plus proche des 256 couleurs
# (152, #AFD7D7) pour un terminal qui n'annonce pas la couleur vraie.
BLEU_POUDRE_VRAI = "\x1b[38;2;176;224;230m"
BLEU_POUDRE_256 = "\x1b[38;5;152m"
# Orange (#FFA500) en couleur vraie ; le 256 couleurs 214 (#FFAF00) en est le
# plus proche. Il se lit sur un fond sombre comme sur un fond clair, et se
# distingue du bleu poudre comme du rouge d'une erreur.
ORANGE_VRAI = "\x1b[38;2;255;165;0m"
ORANGE_256 = "\x1b[38;5;214m"
# Vert (#5FAF00, 256 couleurs 70) et magenta (#D75FD7, 256 couleurs 170) : deux
# mesures côte à côte sur une même ligne, assez saturées pour un fond clair
# comme sombre, et distinctes du bleu poudre, de l'orange et du rouge.
VERT_VRAI = "\x1b[38;2;95;175;0m"
VERT_256 = "\x1b[38;5;70m"
MAGENTA_VRAI = "\x1b[38;2;215;95;215m"
MAGENTA_256 = "\x1b[38;5;170m"
FIN = "\x1b[0m"


def couleurs_actives(flux=None, environ=None):
    """Vrai quand `flux` (sys.stdout par défaut) montrera la couleur."""
    environ = os.environ if environ is None else environ
    if "NO_COLOR" in environ or environ.get("TERM") == "dumb":
        return False
    flux = sys.stdout if flux is None else flux
    try:
        return bool(flux.isatty())
    except (AttributeError, ValueError):
        return False


def _teinter(texte, vraie, palette, flux, environ):
    """`texte` entre la séquence `vraie` (couleur vraie, quand COLORTERM
    l'annonce) ou `palette` (256 couleurs) et FIN ; tel quel quand la
    couleur ne s'affiche pas."""
    environ = os.environ if environ is None else environ
    if not couleurs_actives(flux, environ):
        return texte
    annoncee = environ.get("COLORTERM", "").lower() in ("truecolor", "24bit")
    return f"{vraie if annoncee else palette}{texte}{FIN}"


def bleu_poudre(texte, flux=None, environ=None):
    """`texte` en bleu poudre, ou tel quel quand la couleur ne s'affiche pas."""
    return _teinter(texte, BLEU_POUDRE_VRAI, BLEU_POUDRE_256, flux, environ)


def orange(texte, flux=None, environ=None):
    """`texte` en orange, ou tel quel quand la couleur ne s'affiche pas."""
    return _teinter(texte, ORANGE_VRAI, ORANGE_256, flux, environ)


def vert(texte, flux=None, environ=None):
    """`texte` en vert, ou tel quel quand la couleur ne s'affiche pas."""
    return _teinter(texte, VERT_VRAI, VERT_256, flux, environ)


def magenta(texte, flux=None, environ=None):
    """`texte` en magenta, ou tel quel quand la couleur ne s'affiche pas."""
    return _teinter(texte, MAGENTA_VRAI, MAGENTA_256, flux, environ)


def retour(libelle=None, flux=None, environ=None):
    """L'entrée « [0] 🔙 Retour » d'un menu, en bleu poudre.

    `libelle` vient du `t` de l'appelant : un module qui a son propre repli
    de traduction, ou un test qui remplace ce `t`, le voit respecté.
    """
    texte = f"[0] {t('Back') if libelle is None else libelle}"
    return bleu_poudre(texte, flux, environ)


def quitter(libelle=None, flux=None, environ=None):
    """L'entrée « [0] 🚪 Quitter » du menu principal, en bleu poudre.

    Même couleur que « [0] 🔙 Retour » : les deux sortent du menu courant,
    et la même touche se reconnaît à la même teinte.
    """
    texte = f"[0] 🚪 {t('Quit') if libelle is None else libelle}"
    return bleu_poudre(texte, flux, environ)
