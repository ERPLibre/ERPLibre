# -*- coding: utf-8 -*-
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Aucun module installé ni désinstallé pendant le chargement du registre.

`button_immediate_install` et `button_immediate_uninstall` font l'opération
puis reconstruisent le registre, tout de suite. Appelés par les données d'un
module pendant la montée — typiquement un `<function model=
"res.config.settings" name="execute">` —, ils reconstruisent un registre
dans le registre en construction : la reconstruction attend les verrous que
la transaction de la montée tient sur ses propres tables, et la montée
s'arrête (« lock timeout », puis « Failed to initialize database ») ; Odoo 16
et plus le refuse d'emblée par une UserError.

`execute` désinstalle chaque module dont la case module_* est fausse. Un
enregistrement de réglages créé à une version antérieure ne porte pas les
colonnes module_* ajoutées depuis : elles se lisent fausses, et rejouer
l'enregistrement désinstallerait des modules que la base utilise.

Pendant que le registre se charge (`ready` faux ou `_init` vrai), les deux
méthodes ne font donc RIEN : un avertissement nomme les modules et les
données en cours de chargement, et une ligne JSON par module s'ajoute au
fichier que nomme la variable d'environnement JOURNAL_ENV, pour le rapport
de migration. Le registre prêt, elles se comportent comme avant.

Le code reste lisible par Python 2.7 : OpenUpgrade 8 à 10 en dépend.
"""

import functools
import inspect
import json
import logging
import os
import sys

_logger = logging.getLogger(__name__)

JOURNAL_ENV = "ERPLIBRE_MODULE_GUARD_JOURNAL"

# Un id en Python 2 peut être un long.
try:
    long_type = long  # noqa: F821 - Python 2
except NameError:
    long_type = int

# Le modèle ir.module.module, du plus récent au plus ancien emplacement :
# models/ir_module.py depuis 12, module/module.py en 10 et 11, et sous le
# paquet openerp en 8 et 9.
EMPLACEMENTS = (
    "odoo.addons.base.models.ir_module",
    "odoo.addons.base.module.module",
    "openerp.addons.base.module.module",
)

OPERATIONS = (
    ("button_immediate_install", "install"),
    ("button_immediate_uninstall", "uninstall"),
)


def registre_en_chargement(registre):
    """Vrai quand registre n'a pas fini de se construire.

    `ready` passe à vrai et `_init` à faux à la fin de load_modules, de 8 à
    20. Un registre sans ces attributs passe pour prêt : la garde ne
    s'interpose alors jamais.
    """
    if registre is None:
        return False
    return not getattr(registre, "ready", True) or bool(
        getattr(registre, "_init", False)
    )


def donnees_en_cours():
    """« module/fichier » des données XML en cours de chargement, ou "".

    Remonte la pile jusqu'au xml_import d'Odoo, qui porte `module` et
    `xml_filename` ; un appel venu d'ailleurs rend "".
    """
    cadre = sys._getframe(1)
    while cadre is not None:
        objet = cadre.f_locals.get("self")
        if type(objet).__name__ == "xml_import":
            return chemin_relatif(
                getattr(objet, "module", "") or "",
                getattr(objet, "xml_filename", "") or "",
            )
        cadre = cadre.f_back
    return ""


def chemin_relatif(module, fichier):
    """« module/chemin » d'un fichier de données, ou module seul.

    Odoo passe à xml_import le chemin absolu du fichier : il est coupé
    après le dernier dossier qui porte le nom du module, ou réduit à son
    nom quand aucun ne le porte.
    """
    if not fichier:
        return module
    if os.path.isabs(fichier):
        marque = "/%s/" % module
        position = fichier.rfind(marque) if module else -1
        if position < 0:
            fichier = os.path.basename(fichier)
        else:
            fichier = fichier[position + 1 :]
    if module and not fichier.startswith(module + "/"):
        fichier = module + "/" + fichier
    return fichier


def journaliser(operation, modules, source, chemin=None):
    """Ajoute une ligne JSON par module au journal ; sans journal, rien.

    Chaque ligne : {"operation": "install"|"uninstall", "module": nom,
    "source": données en cours}. Une erreur d'écriture est consignée sans
    interrompre la montée.
    """
    chemin = chemin or os.environ.get(JOURNAL_ENV)
    if not chemin:
        return
    try:
        with open(chemin, "a") as fichier:
            for module in modules:
                fichier.write(
                    json.dumps(
                        {
                            "operation": operation,
                            "module": module,
                            "source": source,
                        },
                        sort_keys=True,
                    )
                    + "\n"
                )
    except (IOError, OSError) as erreur:
        _logger.warning("module guard: journal %s: %s", chemin, erreur)


def _bloquer(operation, registre, noms):
    """Consigne l'opération écartée ; rend vrai si elle doit l'être."""
    if not registre_en_chargement(registre):
        return False
    noms = sorted(noms)
    source = donnees_en_cours()
    _logger.warning(
        "module guard: %s of %s skipped, the registry is loading%s",
        operation,
        ", ".join(noms),
        " (data %s)" % source if source else "",
    )
    journaliser(operation, noms, source)
    return True


def envelopper(methode, operation):
    """methode, sauf pendant le chargement du registre, où elle rend {}.

    La garde prend (self, *args, **kwargs) et les transmet tels quels à
    methode. Sans argument, c'est un appel de la nouvelle API sur un
    recordset ; avec, l'ancienne API de 8 et 9 : (cr, uid, ids, context)
    sur le modèle du registre. En 8 et 9, l'ORM remplace à la création de
    la classe chaque méthode par une enveloppe (self, *args, **kwargs) qui
    choisit l'API à l'appel : la signature de methode ne dit donc pas
    l'API, le nombre d'arguments reçus la dit. functools.wraps recopie
    `_api` et `_orig`, que l'ORM lit sur les classes qui en héritent.
    """
    if getattr(methode, "_erplibre_module_guard", False):
        return methode

    @functools.wraps(methode)
    def garde(self, *args, **kwargs):
        registre = getattr(self, "pool", None)
        if registre is None:
            registre = self.env.registry
        if len(args) >= 3:
            cr, uid, ids = args[:3]
            context = args[3] if len(args) > 3 else kwargs.get("context")
            if isinstance(ids, (int, long_type)):
                ids = [ids]
            noms = [m.name for m in self.browse(cr, uid, ids, context=context)]
        else:
            noms = self.mapped("name")
        if _bloquer(operation, registre, noms):
            return {}
        return methode(self, *args, **kwargs)

    garde._erplibre_module_guard = True
    return garde


def classe_module():
    """La classe Python qui définit ir.module.module, ou None."""
    import importlib

    for chemin in EMPLACEMENTS:
        try:
            paquet = importlib.import_module(chemin)
        except ImportError:
            continue
        for valeur in vars(paquet).values():
            if (
                inspect.isclass(valeur)
                and getattr(valeur, "_name", None) == "ir.module.module"
                and valeur.__module__ == paquet.__name__
            ):
                return valeur
    return None


def appliquer(classe):
    """Enveloppe les opérations immédiates de classe ; rend leurs noms."""
    remplaces = []
    for nom, operation in OPERATIONS:
        methode = classe.__dict__.get(nom)
        if methode is None or getattr(
            methode, "_erplibre_module_guard", False
        ):
            continue
        setattr(classe, nom, envelopper(methode, operation))
        remplaces.append(nom)
    return remplaces
