# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""L'addons_path et les modules server-wide d'une instance Odoo.

Odoo lit le manifeste de chaque module de chaque dossier de l'addons_path
à son démarrage, puis, en Odoo 16+, chaque worker relit tout l'addons_path
au premier fichier statique qu'il sert pour bâtir `Application.statics`.
Un dossier qui ne porte aucun module installé coûte ces lectures sans rien
servir.

- `analyser` dresse, pour une valeur d'addons_path, les dossiers, leurs
  modules et ceux qui n'en portent aucun d'installé. Un dossier absent, un
  dossier qui porte `base` ou `web`, un module server-wide ou le module de
  préchargement est toujours gardé.
- `server_wide` et `addons_path_effectif` lisent ce que l'instance charge
  vraiment : la ligne de commande (`--load`, `--addons-path`) l'emporte sur
  la configuration, comme chez Odoo.
- `remplacer_cle` rend le texte d'un fichier de configuration où une clé
  de [options] prend une nouvelle valeur ; le reste du fichier, commentaires
  compris, est gardé octet pour octet.

Le module de préchargement (`PRECHARGEMENT`) est un module server-wide :
chargé par le processus maître avant le fork des workers, il bâtit
`Application.statics` une seule fois, et chaque worker en hérite.

Ce module ne lit aucune base et ne traduit rien. Bibliothèque standard
seulement, sans syntaxe postérieure à Python 3.7.
"""

from __future__ import annotations

import os
import re

from script.lib_ops import odoo_instance

PRECHARGEMENT = "erplibre_preload_statics"
# `Application.statics`, paresseux, existe à partir de cette version ;
# avant, le module de préchargement ne fait rien.
VERSION_PRECHARGEMENT = 16
# Un dossier qui porte l'un d'eux est le cœur d'Odoo : toujours gardé.
NOYAU = ("base", "web")
# Les modules server-wide quand ni `--load` ni `server_wide_modules` n'en
# donnent : le défaut d'Odoo 12 à 18.
SERVER_WIDE_DEFAUT = ("base", "web")
# `base` vit dans le dossier d'addons interne d'Odoo, qu'Odoo ajoute de
# lui-même à l'addons_path : il n'a pas à y figurer.
IMPLICITES = ("base",)
MANIFESTES = ("__manifest__.py", "__openerp__.py")

RE_SECTION = re.compile(r"^\s*\[(?P<nom>[^\]]+)\]")
RE_CLE = re.compile(r"^(?P<retrait>[ \t]*)(?P<cle>[^=:\s][^=:]*?)\s*[=:]")


def liste(valeur):
    """Les éléments non vides d'une liste à virgules (retours à la ligne
    d'une valeur continuée compris), dans l'ordre, sans doublon."""
    elements = []
    for brut in str(valeur or "").replace("\n", ",").split(","):
        brut = brut.strip()
        if brut and brut not in elements:
            elements.append(brut)
    return elements


def server_wide(argv, config):
    """(modules server-wide, origine) que l'instance charge : `--load` de
    la ligne de commande, sinon `server_wide_modules` de la configuration,
    sinon le défaut d'Odoo. `origine` vaut "argv", "config" ou "default".
    Une valeur vide, « None » ou « False » vaut le défaut, comme chez
    Odoo."""
    valeur = odoo_instance.valeur_argv(list(argv or ()), (), ("--load",))
    origine = "argv"
    if valeur is None:
        valeur = (config or {}).get("server_wide_modules")
        origine = "config"
    modules = liste(valeur)
    if not modules or modules in (["None"], ["False"]):
        return list(SERVER_WIDE_DEFAUT), "default"
    return modules, origine


def addons_path_effectif(argv, config):
    """(valeur brute, origine) de l'addons_path que l'instance lit :
    `--addons-path` de la ligne de commande ("argv"), sinon celui de la
    configuration ("config") ; ("", "") sans l'un ni l'autre."""
    valeur = odoo_instance.valeur_argv(list(argv or ()), (), ("--addons-path",))
    if valeur is not None:
        return valeur, "argv"
    valeur = (config or {}).get("addons_path") or ""
    return valeur, ("config" if liste(valeur) else "")


def modules_du_dossier(dossier):
    """Les noms des modules posés directement dans `dossier` (un
    sous-dossier qui porte un manifeste), triés ; [] pour un dossier
    illisible."""
    try:
        noms = os.listdir(dossier)
    except OSError:
        return []
    return sorted(
        nom
        for nom in noms
        if any(
            os.path.isfile(os.path.join(dossier, nom, manifeste))
            for manifeste in MANIFESTES
        )
    )


class Dossier:
    """Un élément de l'addons_path : `brut` tel qu'écrit, `chemin` résolu
    depuis le dossier de travail, `existe`, `modules` qu'il porte."""

    def __init__(self, brut, chemin, existe, modules):
        self.brut = brut
        self.chemin = chemin
        self.existe = existe
        self.modules = modules

    def json(self):
        return {
            "path": self.chemin,
            "exists": self.existe,
            "modules": len(self.modules),
        }


class Analyse:
    """Les dossiers d'un addons_path jugés contre les modules installés.

    `installes` est l'ensemble des modules installés dans les bases de
    l'instance, ou None quand il ne se lit pas : aucun dossier n'est alors
    déclaré inutile. `inutiles` : les dossiers existants qui ne portent ni
    module installé, ni module du noyau, ni module server-wide, ni le
    module de préchargement ; `gardes` : tous les autres, dans l'ordre.
    `manquants` : les modules installés qu'aucun dossier ne porte (hors
    IMPLICITES)."""

    def __init__(self, dossiers, installes, modules_server_wide):
        self.dossiers = dossiers
        self.installes = installes
        self.server_wide = list(modules_server_wide)
        proteges = set(NOYAU) | set(self.server_wide) | {PRECHARGEMENT}
        self.inutiles, self.gardes = [], []
        for dossier in dossiers:
            noms = set(dossier.modules)
            inutile = (
                installes is not None
                and dossier.existe
                and not noms & set(installes)
                and not noms & proteges
            )
            (self.inutiles if inutile else self.gardes).append(dossier)
        portes = {nom for d in dossiers for nom in d.modules}
        self.manquants = sorted(set(installes or ()) - portes - set(IMPLICITES))

    @property
    def modules(self):
        return sum(len(d.modules) for d in self.dossiers)

    @property
    def modules_inutiles(self):
        return sum(len(d.modules) for d in self.inutiles)

    @property
    def absents(self):
        return [d for d in self.dossiers if not d.existe]

    @property
    def dossier_prechargement(self):
        """Le premier dossier qui porte le module de préchargement — celui
        qu'Odoo charge —, ou None."""
        for dossier in self.dossiers:
            if PRECHARGEMENT in dossier.modules:
                return dossier
        return None

    @property
    def prechargement_actif(self):
        return PRECHARGEMENT in self.server_wide

    def json(self):
        prechargement = self.dossier_prechargement
        return {
            "paths": len(self.dossiers),
            "modules": self.modules,
            "installed": (None if self.installes is None else len(self.installes)),
            "unused_paths": [d.chemin for d in self.inutiles],
            "unused_modules": self.modules_inutiles,
            "missing_paths": [d.chemin for d in self.absents],
            "installed_not_found": self.manquants,
            "server_wide_modules": self.server_wide,
            "preload": self.prechargement_actif,
            "preload_path": prechargement.chemin if prechargement else None,
        }


def analyser(valeur, dossier_travail, installes, modules_server_wide):
    """L'`Analyse` de l'addons_path `valeur` (texte brut à virgules), dont
    les chemins relatifs se lisent depuis `dossier_travail`, comme Odoo les
    lit depuis le sien. Un chemin donné deux fois ne compte qu'une fois."""
    dossiers, vus = [], set()
    for brut in liste(valeur):
        chemin = os.path.expanduser(brut)
        if not os.path.isabs(chemin):
            chemin = os.path.join(dossier_travail or "", chemin)
        chemin = os.path.normpath(chemin)
        if chemin in vus:
            continue
        vus.add(chemin)
        existe = os.path.isdir(chemin)
        modules = modules_du_dossier(chemin) if existe else []
        dossiers.append(Dossier(brut, chemin, existe, modules))
    return Analyse(
        dossiers,
        None if installes is None else set(installes),
        modules_server_wide,
    )


def server_wide_avec_prechargement(modules):
    """La liste server-wide qui charge le module de préchargement : `base`
    et `web` en tête quand ils manquent, la liste donnée ensuite, le module
    en dernier."""
    resultat = [nom for nom in NOYAU if nom not in modules]
    resultat += [nom for nom in modules if nom != PRECHARGEMENT]
    resultat.append(PRECHARGEMENT)
    return resultat


def _bornes_valeur(lignes, debut):
    """L'indice qui suit la dernière ligne de la valeur commencée à
    `debut` : les lignes plus indentées que la clé la continuent, une
    ligne vide ou de commentaire entre deux d'entre elles aussi, comme
    configparser les lit."""
    retrait = len(lignes[debut]) - len(lignes[debut].lstrip(" \t"))
    fin = debut + 1
    suivant = fin
    while suivant < len(lignes):
        ligne = lignes[suivant].rstrip("\r\n")
        if not ligne.strip() or ligne.strip().startswith(("#", ";")):
            suivant += 1
            continue
        if len(ligne) - len(ligne.lstrip(" \t")) > retrait:
            suivant += 1
            fin = suivant
            continue
        break
    return fin


def remplacer_cle(texte, cle, valeur):
    """Le texte où la clé `cle` de [options] vaut `valeur`, sur une seule
    ligne `cle = valeur` à la place de l'ancienne et de ses lignes de
    continuation ; ajoutée juste après l'en-tête [options] quand elle
    manque, et une section [options] créée en tête quand le fichier n'en a
    pas. Le fichier doit être valide pour Odoo (une clé au plus une fois
    par section) : seule la première occurrence est remplacée.

    Les lignes se lisent comme configparser les lit : une clé peut être
    indentée, et seule une ligne plus indentée que la dernière clé la
    continue. La ligne écrite garde le retrait de celle qu'elle remplace,
    ou prend celui de la première clé de la section quand elle s'ajoute :
    une clé indentée qui la suit reste une clé, et non la continuation de
    la nouvelle."""
    lignes = texte.splitlines(True)
    fin_de_ligne = "\r\n" if "\r\n" in texte else "\n"
    section = None
    entete = None
    retrait_insertion = None
    # Retrait de la dernière clé lue ; None juste après un en-tête, où
    # aucune valeur n'est ouverte.
    retrait_cle = None
    for indice, ligne in enumerate(lignes):
        brute = ligne.strip()
        if not brute or brute.startswith(("#", ";")):
            continue
        retrait = len(ligne) - len(ligne.lstrip(" \t"))
        if retrait_cle is not None and retrait > retrait_cle:
            continue
        trouve = RE_SECTION.match(ligne)
        if trouve:
            section = trouve.group("nom").strip()
            retrait_cle = None
            if section == "options" and entete is None:
                entete = indice
            continue
        retrait_cle = retrait
        if section != "options":
            continue
        if retrait_insertion is None and entete is not None:
            retrait_insertion = ligne[:retrait]
        trouve = RE_CLE.match(ligne)
        if trouve and trouve.group("cle").strip().lower() == cle:
            fin = _bornes_valeur(lignes, indice)
            nouvelle = f"{ligne[:retrait]}{cle} = {valeur}{fin_de_ligne}"
            return "".join(lignes[:indice] + [nouvelle] + lignes[fin:])
    nouvelle = f"{retrait_insertion or ''}{cle} = {valeur}{fin_de_ligne}"
    if entete is None:
        return f"[options]{fin_de_ligne}{nouvelle}" + texte
    if not lignes[entete].endswith(("\n", "\r")):
        lignes[entete] += fin_de_ligne
    return "".join(lignes[: entete + 1] + [nouvelle] + lignes[entete + 1 :])
