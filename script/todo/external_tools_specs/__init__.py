#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le registre des outils externes : un module par catégorie.

Chaque module de ce paquet porte le nom d'une clé de
external_tools_spec.CATEGORIES et expose OUTILS_CATEGORIE, une liste
d'Outil dont la `categorie` est ce nom. Les modules sont découverts par
pkgutil : ajouter un outil ne touche que le module de sa catégorie.

REGISTRE est {clé: Outil}, chargé une fois, dans l'ordre du menu : les
catégories dans l'ordre de CATEGORIES, chacune triée par rang puis clé. Tout
ce qui parcourt le registre (le nettoyage, les ports réservés) suit donc la
numérotation du menu. Une clé en double, ou une fiche rangée dans le module
d'une autre catégorie, lève ValueError au chargement : deux fiches écrites
en parallèle ne s'écrasent pas en silence.

choix_menu() rend la liste du menu « Outils externes » : un intertitre par
catégorie non vide, dans l'ordre de CATEGORIES, puis la maintenance. Les
intertitres ne prennent pas de numéro (fill_help_info) : la numérotation
reste continue d'une catégorie à l'autre.
"""

import importlib
import pkgutil

from script.todo.external_tools_spec import (
    CATEGORIES,
    CLES_CATEGORIES,
    tr,
)
from script.todo.todo_i18n import get_lang, t


def charger():
    """{clé: Outil} de tous les modules du paquet, dans l'ordre du menu
    (ordre_menu)."""
    registre = {}
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda i: i.name):
        if info.name.startswith("_"):
            continue
        if info.name not in CLES_CATEGORIES:
            raise ValueError(f"module without a category: {info.name}")
        module = importlib.import_module(f"{__name__}.{info.name}")
        for outil in getattr(module, "OUTILS_CATEGORIE", ()):
            if outil.categorie != info.name:
                raise ValueError(
                    f"{outil.cle} declared in {info.name}, category"
                    f" {outil.categorie}"
                )
            if outil.cle in registre:
                raise ValueError(f"duplicate tool key: {outil.cle}")
            registre[outil.cle] = outil
    return ordre_menu(registre)


def ordre_menu(registre):
    """`registre` réordonné comme le menu : catégorie dans l'ordre de
    CATEGORIES, puis rang, puis clé. Une catégorie inconnue passe en
    dernier."""

    def rang(outil):
        if outil.categorie in CLES_CATEGORIES:
            position = CLES_CATEGORIES.index(outil.categorie)
        else:
            position = len(CLES_CATEGORIES)
        return position, outil.rang, outil.cle

    return {o.cle: o for o in sorted(registre.values(), key=rang)}


REGISTRE = charger()


def par_categorie(registre=None):
    """[(clé de catégorie, titre, [Outil trié par rang puis clé])], les
    catégories vides omises."""
    registre = REGISTRE if registre is None else registre
    rendu = []
    for categorie, titre in CATEGORIES:
        outils = sorted(
            (o for o in registre.values() if o.categorie == categorie),
            key=lambda o: (o.rang, o.cle),
        )
        if outils:
            rendu.append((categorie, titre, outils))
    return rendu


def libelle_menu(outil, langue=None):
    """« <icône> <libellé> - <résumé> », l'entrée de l'outil au menu."""
    resume = tr(outil.resume, langue or get_lang())
    return f"{outil.icone} {outil.libelle} - {resume}".strip()


def choix_menu(registre=None):
    """La liste du menu Outils externes, prête pour fill_help_info.

    Chaque outil porte « method » (_ext_outil) et « kwargs » ({"cle"}) ;
    _lancer_par_methodes les passe à la méthode.
    """
    choix = []
    for _, titre, outils in par_categorie(registre):
        choix.append({"section": t(titre)})
        for outil in outils:
            choix.append(
                {
                    "prompt_description": libelle_menu(outil),
                    "method": "_ext_outil",
                    "kwargs": {"cle": outil.cle},
                }
            )
    choix.append({"section": t("Maintenance")})
    # La clé et non sa traduction : fill_help_info la traduit, et l'arbre
    # de la télémétrie garde le libellé source, comme pour les autres menus.
    choix.append(
        {
            "prompt_description_key": "Clean up - Data of every external tool",
            "method": "_ext_nettoyer",
        }
    )
    return choix
