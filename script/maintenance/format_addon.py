#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Formate un dépôt d'addons selon la norme qu'IL déclare.

Un dépôt d'addons est formaté par l'outil que son .pre-commit-config.yaml
lance, à la version qu'il y fige et avec sa configuration. La version de
ruff d'ERPLibre n'y a aucune voix : d'une version à l'autre, le style de
ruff-format change, et un dépôt propre à sa version ne l'est plus à une
autre.

Unité de décision : le dossier d'un dépôt d'addons (odoo<v>/addons/<dépôt>),
le dépôt privé odoo<v>/addons/addons, reconnu par son chemin, un dépôt git
séparé du checkout ERPLibre (un clone Google Repo sous script/ ou mobile/),
ou un dossier hors de tout dépôt. Dans une unité, chaque fichier suit la
déclaration la plus proche, sans remonter au-dessus de l'unité. Précédence :

  0. le cœur odoo<v>/odoo : seuls ses fichiers indexés (git diff --cached)
     ou nommés, chaque langage par l'outil que le cœur déclare.
     - Python : jamais formaté ni corrigé. En --check seulement, le lint de
       son ruff.toml, à la version que nomme son en-tête, moins les règles
       qu'il dit « not enabled on runbot » ; signalé, sans effet sur le
       code de retour.
     - JavaScript : addons/web/tooling, eslint --fix réglé par
       _eslintrc.json (prettier et des règles eslint), dans la liste blanche
       de _eslintignore et le static/ des modules PoS, hors lib/, libs/ et
       o_spreadsheet.js, comme le test_eslint du cœur ; aux versions de
       conf/eslint.coeur.toml. Un fichier indexé corrigé est réindexé,
       comme le fait le hook du cœur, sauf si son arbre de travail
       divergeait de l'index ; --check lit alors sa version indexée.
     - XML, SCSS, po et le reste : rien, le cœur n'en déclare aucun outil.
  1. un hook de formatage du .pre-commit-config.yaml (ruff, ruff-format,
     black, isort) : l'outil à sa rev, avec ses args et ses exclude/files ;
  2. ces déclarations dans des sous-dossiers, rien à la racine : chaque
     sous-arbre suit 1 ou 3 ;
  3. une configuration ruff sans hook : ruff à son required-version, sinon
     à la version du profil OCA ;
  4. rien, ou un linter seul : le profil OCA (conf/ruff.addons.toml) sur les
     seules lignes modifiées d'un dépôt git, sans tri d'imports. Le dépôt
     privé et un dossier hors dépôt le reçoivent en entier.

La famille prettier (JS, MJS, TS, CSS, SCSS, HTML, XML) d'un dépôt git
séparé suit la configuration prettier la plus proche qu'il déclare
(.prettierrc*, prettier.config.*, ou la clé « prettier » d'un
package.json) : --config la nomme, sans aucune option de style d'ERPLibre,
avec son .prettierignore. Version : celle que son package.json fige dans
ses devDependencies, sinon celle de node_modules d'ERPLibre ; le plugin XML
d'ERPLibre, sauf s'il le fige aussi. Sans configuration, rien : ses
fichiers ne prennent jamais les options d'ERPLibre. Un dépôt d'addons garde
prettier.sh et prettier_xml.sh, que format.sh lui applique.

Chaque outil tourne dans un venv à sa version, en cache sous
~/.cache/erplibre/format_tools/<outil>-<version>/, créé à la première
utilisation, sauf ruff à la version de celui de .venv.erplibre, qui sert
alors tel quel ; les paquets npm, ensemble sous node-eslint-<empreinte>/ pour
le cœur, node-prettier-<empreinte>/ pour un prettier figé autre que celui
d'ERPLibre. Une version Python qui ne s'installe pas cède la place au
profil OCA, à la largeur du dépôt, et un message nomme l'outil, la version
et la commande d'installation ; le cœur et prettier n'ont pas de repli.

  format_addon.py [--check] [--explain] [--sans-installation]
                  [--serie 18.0] CHEMIN...

En --check, chaque fichier qui changerait se signale sur une ligne
« <unité> : <fichier> à reformater (<outil> <version>, <rôle>) ». Un
constat de lint du cœur, en Python ou en JavaScript que --fix ne corrige
pas, s'écrit « <unité> : lint <constat> », et ne compte pas. Les fichiers
Python qu'aucun outil n'a vus se comptent par cause : « <unité> : N
fichier(s) non examiné(s) : <cause> », par exemple faute de ligne modifiée
sous la règle 4.
--sans-installation n'installe rien : une zone dont l'outil manque au
cache est ignorée, avec la commande qui l'installe.

Codes de retour : 0 ; 1 en --check si un fichier changerait ; 2 pour un
refus, une erreur d'usage, l'échec d'un outil ou une zone ignorée.
"""

import argparse
import dataclasses
import fcntl
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

import tomllib
import yaml

RACINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE_OUTILS = os.path.join(
    os.path.expanduser("~"), ".cache", "erplibre", "format_tools"
)
PROFIL_OCA = os.path.join("conf", "ruff.addons.toml")
VERSIONS = os.path.join("conf", "supported_version_erplibre.json")
PAQUETS_ESLINT = os.path.join("conf", "eslint.coeur.toml")
# Le nom du venv d'ERPLibre, relatif à la racine, sur une ligne.
VENV_ERPLIBRE = os.path.join("conf", "python-erplibre-venv")

PRECOMMIT = ".pre-commit-config.yaml"
# L'ordre de recherche de ruff lui-même : le premier présent gagne, sans
# fusion. Un pyproject.toml ne compte que s'il porte [tool.ruff].
CONFIGS_RUFF = (".ruff.toml", "ruff.toml", "pyproject.toml")
EXTENSIONS = (".py", ".pyi")
LARGEUR_OCA = 88
SERIE = re.compile(r"odoo(\d+\.\d+)")
# Les dossiers qu'une unité hors git ne parcourt pas.
DOSSIERS_IGNORES = ("__pycache__", "node_modules")
# Au-delà, la liste de fichiers est découpée en plusieurs appels.
LOT = 1000
# Le pre-commit du gabarit OCA exclut de tous ses hooks les bibliothèques
# embarquées d'un module : le profil OCA, qui l'imite, les laisse aussi.
EXCLUSION_OCA = ("profil OCA", None, r"(^|/)static/(src/)?lib/")

# (dépôt du hook, id) -> (outil, rôle). Seuls ces hooks touchent à la mise
# en page ; les autres (flake8, pylint…) ne font que signaler.
HOOKS_FORMATAGE = {}
for _depot in ("astral-sh/ruff-pre-commit", "charliermarsh/ruff-pre-commit"):
    HOOKS_FORMATAGE[(_depot, "ruff")] = ("ruff", "imports")
    HOOKS_FORMATAGE[(_depot, "ruff-check")] = ("ruff", "imports")
    HOOKS_FORMATAGE[(_depot, "ruff-format")] = ("ruff", "format")
for _depot in ("psf/black", "psf/black-pre-commit-mirror"):
    HOOKS_FORMATAGE[(_depot, "black")] = ("black", "format")
HOOKS_FORMATAGE[("pycqa/isort", "isort")] = ("isort", "imports")

# Des options qui changent ce que fait l'outil et non sa norme : la passe
# de vérification et l'application les fixent elles-mêmes.
DRAPEAUX_BLACK = {"--check", "--diff", "-q", "--quiet", "-v", "--verbose"}
DRAPEAUX_ISORT = {
    "--check-only",
    "--check",
    "-c",
    "--diff",
    "-q",
    "--quiet",
    "-v",
    "--verbose",
}
# Des variables qu'un hook git exporte et qui détourneraient « git -C ».
ENV_RETIREES = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_COMMON_DIR",
    "GIT_PREFIX",
    "PYTHONPATH",
    "PYTHONHOME",
)


class Refus(Exception):
    """Une demande que l'outil ne sert pas : code de retour 2."""


class ErreurFormatage(Exception):
    """Un outil de formatage a échoué sur le texte qu'on lui a donné."""


class OutilIndisponible(Exception):
    """Un outil à une version donnée ne s'installe pas ou ne fonctionne pas.

    Porte la commande d'installation, que le message de repli cite.
    """

    def __init__(self, outil, version, raison, commande):
        super().__init__(f"{outil} {version} : {raison}")
        self.raison = raison
        self.commande = commande


class OutilHorsCache(OutilIndisponible):
    """Un outil absent du cache quand l'installation est désactivée
    (--sans-installation) : sa zone est ignorée, sans repli."""


def env_propre():
    """L'environnement des sous-processus, sans ce qui détournerait git ou
    l'interpréteur d'un venv d'outil.

    eslint 8 passe à la configuration « flat » dès qu'il trouve un
    eslint.config.js en remontant du dossier courant : forcé à faux, il
    garde --no-eslintrc et -c, que le cœur déclare.
    """
    env = dict(os.environ)
    for cle in ENV_RETIREES:
        env.pop(cle, None)
    env["ESLINT_USE_FLAT_CONFIG"] = "false"
    return env


def lancer(argv, cwd=None, entree=None):
    """Lance ARGV et rend un CompletedProcess texte ; un exécutable absent
    rend le code 127 plutôt qu'une exception."""
    try:
        return subprocess.run(
            argv,
            cwd=cwd,
            input=entree,
            capture_output=True,
            text=True,
            env=env_propre(),
        )
    except OSError as erreur:
        return subprocess.CompletedProcess(argv, 127, "", str(erreur))


# ---------------------------------------------------------------- séries --


def lire_odoo_version(racine):
    try:
        with open(os.path.join(racine, ".odoo-version")) as fichier:
            return fichier.read().strip() or None
    except OSError:
        return None


def cible_python(serie, racine=RACINE):
    """Rend (« py312 », « 3.12.16 ») pour la série « 18.0 ».

    La clé « odoo<série>_python<X.Y.Z> » de supported_version_erplibre.json
    fait autorité ; une série absente est un refus. Une série en Python 2
    (Odoo 8 à 10) est aussi un refus : ni ruff ni black n'acceptent de
    cible « py27 ».
    """
    try:
        with open(os.path.join(racine, VERSIONS)) as fichier:
            versions = json.load(fichier)
    except (OSError, ValueError) as erreur:
        raise Refus(f"{VERSIONS} illisible : {erreur}") from erreur
    for cle in versions:
        trouve = re.fullmatch(r"odoo(\d+\.\d+)_python((\d+)\.(\d+)\.\d+)", cle)
        if trouve and trouve.group(1) == serie:
            majeur, mineur = trouve.group(3), trouve.group(4)
            if int(majeur) < 3:
                raise Refus(
                    f"série Odoo {serie} en Python {trouve.group(2)} :"
                    " ruff et black ne formatent pas du Python 2"
                )
            return f"py{majeur}{mineur}", trouve.group(2)
    raise Refus(f"série Odoo {serie} absente de {VERSIONS}")


def serie_du_chemin(chemin):
    """La série du dossier « odoo<v> » le plus proche, ou None."""
    for partie in reversed(chemin.split(os.sep)):
        trouve = SERIE.fullmatch(partie)
        if trouve:
            return trouve.group(1)
    return None


# ---------------------------------------------------------- configurations --


def lire_toml(chemin):
    try:
        with open(chemin, "rb") as fichier:
            return tomllib.load(fichier)
    except (OSError, tomllib.TOMLDecodeError):
        return None


def lire_texte(chemin):
    try:
        with open(chemin, encoding="utf-8", errors="replace") as fichier:
            return fichier.read()
    except OSError:
        return ""


def lire_json(chemin):
    """Le contenu JSON de CHEMIN, None s'il est absent ou illisible."""
    try:
        with open(chemin, encoding="utf-8") as fichier:
            return json.load(fichier)
    except (OSError, ValueError):
        return None


def pyproject_a(chemin, outil):
    """Le pyproject.toml CHEMIN porte-t-il une section [tool.<outil>] ?

    Un fichier que tomllib refuse est lu ligne à ligne, pour ne pas taire
    une section que l'outil, lui, lirait peut-être.
    """
    donnees = lire_toml(chemin)
    if donnees is not None:
        return outil in (donnees.get("tool") or {})
    motif = rf"^\s*\[\s*tool\.{re.escape(outil)}\s*[\].]"
    return re.search(motif, lire_texte(chemin), re.MULTILINE) is not None


def section_outil(chemin, outil):
    """Le réglage d'OUTIL dans CHEMIN : [tool.<outil>] d'un pyproject.toml,
    le fichier entier sinon ; {} s'il est illisible."""
    donnees = lire_toml(chemin) or {}
    if os.path.basename(chemin) == "pyproject.toml":
        return (donnees.get("tool") or {}).get(outil) or {}
    return donnees


def config_ruff(dossier):
    """La configuration ruff de DOSSIER, dans l'ordre de ruff, ou None."""
    for nom in CONFIGS_RUFF:
        chemin = os.path.join(dossier, nom)
        if os.path.isfile(chemin) and (
            nom != "pyproject.toml" or pyproject_a(chemin, "ruff")
        ):
            return chemin
    return None


def cible_declaree_ruff(config):
    """La configuration ruff fixe-t-elle sa cible Python ?

    Un pyproject.toml la fixe aussi par [project] requires-python, que ruff
    lit à défaut de target-version.
    """
    if config is None:
        return False
    if section_outil(config, "ruff").get("target-version"):
        return True
    if os.path.basename(config) == "pyproject.toml":
        projet = (lire_toml(config) or {}).get("project") or {}
        return bool(projet.get("requires-python"))
    return False


def largeur_config(config, outil):
    if config is None:
        return None
    valeur = section_outil(config, outil).get("line-length")
    return valeur if isinstance(valeur, int) else None


def version_requise(config):
    """Le required-version d'une configuration ruff : (version exacte ou
    None, texte brut ou None)."""
    brut = section_outil(config, "ruff").get("required-version")
    if not brut:
        return None, None
    exacte = re.fullmatch(r"\s*(?:==)?\s*v?(\d+(?:\.\d+)*)\s*", str(brut))
    return (exacte.group(1) if exacte else None), str(brut)


def version_oca(profil):
    """La version de ruff que le profil OCA fige par son required-version."""
    exacte, brut = version_requise(profil)
    if not exacte:
        raise Refus(
            f"{profil} doit figer la version de ruff "
            f'(required-version = "==X.Y.Z"), il porte {brut!r}'
        )
    return exacte


def config_black(dossier, racine):
    """Le pyproject.toml à [tool.black] le plus proche, de DOSSIER à
    RACINE, ou None : black prend alors ses défauts."""
    for courant in ancetres(dossier, racine):
        chemin = os.path.join(courant, "pyproject.toml")
        if os.path.isfile(chemin) and pyproject_a(chemin, "black"):
            return chemin
    return None


def config_isort(dossier, racine):
    """Le fichier de réglages d'isort le plus proche, de DOSSIER à RACINE,
    dans l'ordre qu'isort lui-même parcourt, ou None."""
    for courant in ancetres(dossier, racine):
        for nom, section in (
            (".isort.cfg", None),
            ("pyproject.toml", "tool.isort"),
            ("setup.cfg", "isort"),
            ("tox.ini", "isort"),
        ):
            chemin = os.path.join(courant, nom)
            if not os.path.isfile(chemin):
                continue
            if section is None:
                return chemin
            if nom == "pyproject.toml":
                if pyproject_a(chemin, "isort"):
                    return chemin
            elif re.search(r"^\[(tool:)?isort\]", lire_texte(chemin), re.MULTILINE):
                return chemin
    return None


def ancetres(dossier, racine=None):
    """DOSSIER puis ses parents, jusqu'à RACINE incluse, jamais au-delà ;
    jusqu'à la racine du système de fichiers si RACINE est None."""
    courant = dossier
    while True:
        yield courant
        if courant == racine:
            return
        parent = os.path.dirname(courant)
        if parent == courant:
            return
        if racine is not None and not courant.startswith(racine + os.sep):
            return
        courant = parent


def valeur_option(args, *noms):
    """La dernière valeur de l'une des options NOMS dans ARGS, ou None.

    Accepte « --opt val », « --opt=val » et, pour une option courte,
    « -l100 ».
    """
    valeur = None
    for indice, arg in enumerate(args):
        for nom in noms:
            if arg == nom and indice + 1 < len(args):
                valeur = args[indice + 1]
            elif nom.startswith("--") and arg.startswith(nom + "="):
                valeur = arg[len(nom) + 1 :]
            elif (
                not nom.startswith("--") and arg.startswith(nom) and len(arg) > len(nom)
            ):
                valeur = arg[len(nom) :]
    return valeur


def entier(valeur):
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


@dataclasses.dataclass
class Hook:
    outil: str
    role: str
    ident: str
    version: str
    args: list
    exclude: str | None
    files: str | None


@dataclasses.dataclass
class PreCommit:
    hooks: list
    autres: list
    exclude: str | None
    files: str | None

    def hook(self, role):
        for hook in self.hooks:
            if hook.role == role:
                return hook
        return None


def nom_depot_hook(url):
    """« https://github.com/PyCQA/isort.git » -> « pycqa/isort »."""
    url = str(url or "").strip().rstrip("/")
    if url.endswith(".git"):
        url = url[: -len(".git")]
    return "/".join(url.lower().split("/")[-2:])


def lire_precommit(dossier):
    """Le .pre-commit-config.yaml de DOSSIER, lu par yaml.safe_load : un
    hook commenté n'y existe pas. None si le fichier est absent.

    Seul ce nom compte : un -autofix.yaml ou un -optional.yaml n'est lancé
    par aucun « pre-commit run » ordinaire.
    """
    chemin = os.path.join(dossier, PRECOMMIT)
    if not os.path.isfile(chemin):
        return None
    try:
        with open(chemin, encoding="utf-8") as fichier:
            donnees = yaml.safe_load(fichier)
    except (OSError, yaml.YAMLError) as erreur:
        raise Refus(f"{chemin} illisible : {erreur}") from erreur
    if not isinstance(donnees, dict):
        donnees = {}
    hooks, autres = [], []
    for depot in donnees.get("repos") or []:
        if not isinstance(depot, dict):
            continue
        nom = nom_depot_hook(depot.get("repo"))
        version = re.sub(r"^v", "", str(depot.get("rev") or ""))
        for hook in depot.get("hooks") or []:
            if not isinstance(hook, dict):
                continue
            ident = str(hook.get("id") or "")
            outil_role = HOOKS_FORMATAGE.get((nom, ident))
            if outil_role is None:
                autres.append(ident)
                continue
            hooks.append(
                Hook(
                    outil=outil_role[0],
                    role=outil_role[1],
                    ident=ident,
                    version=version,
                    args=[str(arg) for arg in hook.get("args") or []],
                    exclude=hook.get("exclude"),
                    files=hook.get("files"),
                )
            )
    return PreCommit(
        hooks=hooks,
        autres=autres,
        exclude=donnees.get("exclude"),
        files=donnees.get("files"),
    )


# ---------------------------------------------------------------- unités --


@dataclasses.dataclass
class Unite:
    """Un dossier formaté d'un seul passage.

    nature : « coeur », « depot » (git ou sous odoo<v>/addons),
    « prive » (odoo<v>/addons/addons) ou « hors_depot ».
    separe : un dépôt git séparé du checkout ERPLibre, ni le cœur ni un
    dépôt d'addons ; sa famille prettier suit la configuration qu'il
    déclare.
    """

    racine: str
    nature: str
    selection: list = dataclasses.field(default_factory=list)
    serie: str | None = None
    cible: str | None = None
    separe: bool = False

    @property
    def est_git(self):
        return os.path.lexists(os.path.join(self.racine, ".git"))

    def nomme(self, extensions):
        """L'appel vise-t-il des fichiers d'EXTENSIONS : un dossier de
        l'unité, ou un fichier nommé qui en est ?"""
        return any(
            os.path.isdir(chemin) or chemin.endswith(extensions)
            for chemin in self.selection
        )


def est_checkout_erplibre(dossier):
    return os.path.isfile(os.path.join(dossier, VERSIONS))


def trouver_unite(chemin):
    """L'unité qui contient CHEMIN (absolu, résolu)."""
    dossier = chemin if os.path.isdir(chemin) else os.path.dirname(chemin)
    for courant in ancetres(dossier):
        parent = os.path.dirname(courant)
        nom_parent = os.path.basename(parent)
        grand_parent = os.path.basename(os.path.dirname(parent))
        if os.path.basename(courant) == "odoo" and SERIE.fullmatch(nom_parent):
            return Unite(courant, "coeur")
        if nom_parent == "addons" and SERIE.fullmatch(grand_parent):
            nature = "prive" if os.path.basename(courant) == "addons" else "depot"
            return Unite(courant, nature)
    for courant in ancetres(dossier):
        if os.path.lexists(os.path.join(courant, ".git")):
            if est_checkout_erplibre(courant):
                raise Refus(
                    f"{chemin} appartient à l'outillage d'ERPLibre, que "
                    "script/maintenance/format_python.sh formate"
                )
            return Unite(courant, "depot", separe=True)
    return Unite(dossier, "hors_depot")


def deplier(chemin):
    """Un dossier odoo<v> ou odoo<v>/addons se déplie en ses unités."""
    if not os.path.isdir(chemin):
        return [chemin]
    nom = os.path.basename(chemin)
    if nom == "addons" and SERIE.fullmatch(os.path.basename(os.path.dirname(chemin))):
        return sorted(
            os.path.join(chemin, enfant)
            for enfant in os.listdir(chemin)
            if os.path.isdir(os.path.join(chemin, enfant))
        )
    if SERIE.fullmatch(nom):
        resultat = []
        if os.path.isdir(os.path.join(chemin, "addons")):
            resultat += deplier(os.path.join(chemin, "addons"))
        if os.path.isdir(os.path.join(chemin, "odoo")):
            resultat.append(os.path.join(chemin, "odoo"))
        return resultat
    return [chemin]


def regrouper(chemins, contexte):
    """Les unités des CHEMINS, chacune une seule fois, avec sa série et sa
    cible. Lève Refus avant toute écriture."""
    unites = {}
    for brut in chemins:
        if not os.path.exists(brut):
            raise Refus(f"chemin introuvable : {brut}")
        for chemin in deplier(os.path.realpath(brut)):
            unite = trouver_unite(chemin)
            existante = unites.setdefault(unite.racine, unite)
            existante.selection.append(chemin)
    # Un dossier hors dépôt contenu dans un autre n'est pas une unité de
    # plus : un seul passage par arbre.
    hors = sorted(
        (u for u in unites.values() if u.nature == "hors_depot"),
        key=lambda u: len(u.racine),
    )
    for interieure in hors:
        for exterieure in hors:
            if interieure is not exterieure and interieure.racine.startswith(
                exterieure.racine + os.sep
            ):
                exterieure.selection += interieure.selection
                unites.pop(interieure.racine, None)
                break
    for unite in unites.values():
        if unite.nature == "coeur":
            # Le cœur déclare sa cible dans son ruff.toml : la série ne sert
            # qu'à l'explication.
            unite.serie = serie_du_chemin(unite.racine)
            continue
        unite.serie = serie_de(unite, contexte)
        unite.cible, _ = cible_python(unite.serie, contexte.racine)
    return sorted(unites.values(), key=lambda u: u.racine)


def serie_de(unite, contexte):
    """La série du chemin, sinon --serie, sinon .odoo-version."""
    du_chemin = serie_du_chemin(unite.racine)
    if du_chemin and contexte.serie and du_chemin != contexte.serie:
        raise Refus(
            f"{unite.racine} est sous odoo{du_chemin}, "
            f"--serie {contexte.serie} le contredit"
        )
    serie = du_chemin or contexte.serie or lire_odoo_version(contexte.racine)
    if not serie:
        raise Refus(
            f"série Odoo introuvable pour {unite.racine} : ni odoo<v>/ dans "
            "le chemin, ni --serie, ni .odoo-version"
        )
    return serie


# ----------------------------------------------------------------- plan --


@dataclasses.dataclass
class Etape:
    """Un outil appliqué à une zone : le tri des imports ou la mise en
    page."""

    role: str
    outil: str
    version: str
    origine: str
    config: str | None = None
    args: list = dataclasses.field(default_factory=list)
    cible: str | None = None
    largeur: int = LARGEUR_OCA
    exclusions: list = dataclasses.field(default_factory=list)
    # Le formatage ne touche que les lignes modifiées (ruff --range).
    plages: bool = False
    # L'outil ne voit que les fichiers modifiés ou non suivis.
    modifies: bool = False
    # Le dossier où l'outil tourne, None pour celui de la zone. ruff
    # résout les chemins relatifs d'un --config (exclude, src) depuis là.
    dossier: str | None = None


@dataclasses.dataclass
class Zone:
    regle: str
    dossier: str
    etapes: list
    fichiers: list = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class Plan:
    unite: Unite
    regle: str
    zones: list
    residuels: list
    fichiers: list
    non_suivis: set
    profil: str


def lister_fichiers(unite, contexte, extensions=EXTENSIONS):
    """Les fichiers d'EXTENSIONS de l'unité (absolus), par défaut ses
    .py/.pyi, et ceux que git ne suit pas.

    Une unité git les tient de git, non suivis compris : un module neuf
    s'y formate avant son premier commit. Un fichier nommé que git ignore
    compte aussi comme non suivi. Une autre unité se parcourt par os.walk,
    jamais par git : « git -C » sur le dépôt privé, qui n'a pas son propre
    .git, agirait sur ERPLibre.
    """
    suivis = set()
    if unite.est_git:
        suivis = set(git_liste(unite, contexte, ["--cached"]))
        autres = git_liste(unite, contexte, ["--others", "--exclude-standard"])
        tous = sorted(suivis | set(autres))
    else:
        tous = []
        for dossier, sous_dossiers, noms in os.walk(unite.racine):
            sous_dossiers[:] = sorted(
                nom
                for nom in sous_dossiers
                if not nom.startswith(".") and nom not in DOSSIERS_IGNORES
            )
            tous += [os.path.join(dossier, nom) for nom in sorted(noms)]
    # Un lien symbolique n'est pas formaté à travers : sa cible peut être
    # hors de l'unité, et pre-commit ne le passe pas non plus à un hook
    # Python.
    fichiers = [
        chemin
        for chemin in tous
        if chemin.endswith(extensions)
        and os.path.isfile(chemin)
        and not os.path.islink(chemin)
    ]
    retenus = selectionner(unite, fichiers, extensions)
    non_suivis = set()
    if unite.est_git:
        non_suivis = {chemin for chemin in retenus if chemin not in suivis}
    return retenus, non_suivis


def git_liste(unite, contexte, options):
    resultat = contexte.executer(
        ["git", "-C", unite.racine, "ls-files", "-z", *options],
        cwd=unite.racine,
    )
    if resultat.returncode != 0:
        raise Refus(
            f"git ls-files échoue dans {unite.racine} : {resultat.stderr.strip()}"
        )
    return [
        os.path.join(unite.racine, nom) for nom in resultat.stdout.split("\0") if nom
    ]


def selectionner(unite, fichiers, extensions=EXTENSIONS):
    """Restreint FICHIERS à ce que l'appel a nommé : la racine de l'unité
    les garde tous, un fichier nommé d'EXTENSIONS est retenu même si git
    l'ignore."""
    if unite.racine in unite.selection:
        return fichiers
    retenus = set()
    for chemin in unite.selection:
        if os.path.isfile(chemin):
            if chemin.endswith(extensions):
                retenus.add(chemin)
            continue
        prefixe = chemin + os.sep
        retenus.update(f for f in fichiers if f.startswith(prefixe))
    return sorted(retenus)


class Planificateur:
    """Décide, fichier par fichier, la zone qui le formate."""

    def __init__(self, unite, contexte):
        self.unite = unite
        self.contexte = contexte
        self.profil = contexte.profil_oca()
        self.lus = {}
        self._ruff = {}
        self.zones = {}

    def precommit(self, dossier):
        """Le pre-commit de DOSSIER s'il lance un hook de formatage."""
        if dossier not in self.lus:
            self.lus[dossier] = lire_precommit(dossier)
        lu = self.lus[dossier]
        return lu if lu and lu.hooks else None

    def ruff(self, dossier):
        if dossier not in self._ruff:
            self._ruff[dossier] = config_ruff(dossier)
        return self._ruff[dossier]

    def declaration(self, dossier):
        """(règle, dossier de la zone, config ruff, pre-commit)."""
        racine = self.unite.racine
        hook_dossier = precommit = config = None
        for courant in ancetres(dossier, racine):
            if precommit is None and self.precommit(courant):
                hook_dossier, precommit = courant, self.precommit(courant)
            if config is None and self.ruff(courant):
                config = self.ruff(courant)
        if precommit:
            # Une config ruff plus proche que le pre-commit ne compte que
            # si ce pre-commit lance ruff, qui la trouverait lui-même ; à
            # côté d'un black, elle fait de son sous-arbre une zone à part.
            plus_proche = config and len(os.path.dirname(config)) > len(hook_dossier)
            lance_ruff = any(h.outil == "ruff" for h in precommit.hooks)
            if not plus_proche or lance_ruff:
                return "1", hook_dossier, config, precommit
        if config:
            return "3", os.path.dirname(config), config, None
        return "4", racine, None, None

    def zone(self, dossier):
        regle, zone_dossier, config, precommit = self.declaration(dossier)
        cle = (regle, zone_dossier, config)
        if cle not in self.zones:
            if regle == "1":
                etapes = self.etapes_hooks(precommit, zone_dossier, config)
            elif regle == "3":
                etapes = self.etapes_config(config)
            else:
                etapes = self.etapes_oca(imports=True, exclusions=[])
            self.zones[cle] = Zone(regle, zone_dossier, etapes)
        return self.zones[cle]

    def etape_oca(self, role, exclusions):
        tiers = self.unite.nature == "depot"
        return Etape(
            role=role,
            outil="ruff",
            version=self.contexte.version_oca(),
            origine="profil OCA" + (", lignes modifiées seulement" if tiers else ""),
            config=self.profil,
            cible=self.unite.cible,
            exclusions=[*exclusions, EXCLUSION_OCA],
            plages=tiers,
            modifies=tiers,
        )

    def etapes_oca(self, imports, exclusions):
        """Le profil OCA : en entier pour le dépôt privé et un dossier hors
        dépôt, sur les seules lignes modifiées d'un dépôt tiers, qui garde
        alors ses imports tels quels (ruff check n'a pas de --range)."""
        etapes = []
        if imports and self.unite.nature != "depot":
            etapes.append(self.etape_oca("imports", exclusions))
        etapes.append(self.etape_oca("format", exclusions))
        return etapes

    def etapes_config(self, config):
        exacte, brut = version_requise(config)
        version = exacte or self.contexte.version_oca()
        if exacte:
            origine = f"configuration sans hook, required-version {brut}"
        elif brut:
            origine = (
                f"configuration sans hook, required-version {brut} non "
                "exacte : version du profil OCA"
            )
        else:
            origine = "configuration sans hook : version du profil OCA"
        cible = None if cible_declaree_ruff(config) else self.unite.cible
        largeur = largeur_config(config, "ruff") or LARGEUR_OCA
        return [
            Etape(role, "ruff", version, origine, config, [], cible, largeur)
            for role in ("imports", "format")
        ]

    def etapes_hooks(self, precommit, dossier, config):
        globale = ("globale", precommit.files, precommit.exclude)
        etapes = []
        for role in ("imports", "format"):
            hook = precommit.hook(role)
            if hook is None:
                continue
            exclusions = [
                globale,
                (f"hook {hook.ident}", hook.files, hook.exclude),
            ]
            if hook.outil == "ruff":
                etape = self.etape_ruff(hook, dossier, config)
            elif hook.outil == "black":
                etape = self.etape_black(hook, dossier)
            else:
                etape = self.etape_isort(hook, dossier)
            etape.exclusions = exclusions
            etapes.append(etape)
        if precommit.hook("format") is None:
            # Un pre-commit qui ne trie que les imports (isort seul) garde
            # la main sur eux ; la mise en page relève de la règle 4.
            if self.unite.nature == "depot":
                for etape in etapes:
                    etape.modifies = True
            etapes += self.etapes_oca(imports=False, exclusions=[globale])
        return etapes

    def etape_ruff(self, hook, dossier, config):
        """Le hook ruff de DOSSIER. Une configuration que ruff découvre
        seul, plus profonde ou plus haute que le hook, le fait tourner
        depuis son dossier : ruff y résout ses chemins relatifs, comme
        sous pre-commit. Une configuration nommée par --config se résout
        depuis le dossier du hook, d'où pre-commit lance ruff."""
        args = []
        cwd = os.path.dirname(config) if config else None
        valeur = valeur_option(hook.args, "--config")
        if valeur:
            chemin = os.path.join(dossier, valeur)
            if os.path.isfile(chemin):
                config, cwd = chemin, None
            else:
                # « --config clé=valeur » : un réglage en ligne.
                args += ["--config", valeur]
        largeur = entier(valeur_option(hook.args, "--line-length"))
        if largeur:
            args += ["--line-length", str(largeur)]
        cible_args = valeur_option(hook.args, "--target-version")
        if cible_args:
            args += ["--target-version", cible_args]
        if "--preview" in hook.args:
            args.append("--preview")
        declaree = cible_args or cible_declaree_ruff(config)
        return Etape(
            role=hook.role,
            outil="ruff",
            version=hook.version,
            origine=f"hook {hook.ident}",
            config=config,
            args=args,
            cible=None if declaree else self.unite.cible,
            largeur=largeur or largeur_config(config, "ruff") or LARGEUR_OCA,
            dossier=cwd,
        )

    def etape_black(self, hook, dossier):
        explicite = valeur_option(hook.args, "--config")
        config = (
            os.path.join(dossier, explicite)
            if explicite
            else config_black(dossier, self.unite.racine)
        )
        largeur = entier(valeur_option(hook.args, "--line-length", "-l"))
        return Etape(
            role="format",
            outil="black",
            version=hook.version,
            origine=f"hook {hook.ident}",
            config=config,
            args=[a for a in hook.args if a not in DRAPEAUX_BLACK],
            largeur=largeur or largeur_config(config, "black") or LARGEUR_OCA,
        )

    def etape_isort(self, hook, dossier):
        explicite = valeur_option(
            hook.args,
            "--settings",
            "--settings-path",
            "--settings-file",
            "--sp",
        )
        if explicite:
            config = os.path.normpath(os.path.join(dossier, explicite))
            if os.path.isdir(config):
                # « --settings=. » : un dossier où isort cherche ses
                # réglages, sans remonter.
                config = config_isort(config, config)
        else:
            config = config_isort(dossier, self.unite.racine)
        largeur = entier(
            valeur_option(hook.args, "--line-length", "--line-width", "-l")
        )
        return Etape(
            role="imports",
            outil="isort",
            version=hook.version,
            origine=f"hook {hook.ident}",
            config=config,
            args=[a for a in hook.args if a not in DRAPEAUX_ISORT],
            largeur=largeur or LARGEUR_OCA,
        )

    def regle_unite(self):
        racine = self.unite.racine
        if self.precommit(racine):
            return "1"
        if self.ruff(racine):
            return "3"
        if any(
            z.regle in ("1", "3") and z.dossier != racine for z in self.zones.values()
        ):
            return "2"
        return "4"


# Les réglages d'un outil sans section propre : (fichier, outil, section
# qui doit y figurer, None si le fichier entier lui appartient).
REGLAGES_AUTRES = (
    (".isort.cfg", "isort", None),
    ("setup.cfg", "isort", r"(tool:)?isort"),
    ("tox.ini", "isort", r"(tool:)?isort"),
    (".flake8", "flake8", None),
    ("setup.cfg", "flake8", "flake8"),
    ("tox.ini", "flake8", "flake8"),
    (".pylintrc", "pylint", None),
)


def reglages_du_dossier(dossier):
    """Les fichiers de réglage de DOSSIER : (chemin, outil, libellé), pour
    ruff, black, isort, flake8 et pylint."""
    candidats = []
    for nom in CONFIGS_RUFF:
        chemin = os.path.join(dossier, nom)
        if os.path.isfile(chemin) and (
            nom != "pyproject.toml" or pyproject_a(chemin, "ruff")
        ):
            candidats.append((chemin, "ruff", nom))
    pyproject = os.path.join(dossier, "pyproject.toml")
    if os.path.isfile(pyproject):
        for outil in ("black", "isort"):
            if pyproject_a(pyproject, outil):
                candidats.append((pyproject, outil, f"pyproject.toml [tool.{outil}]"))
    for nom, outil, section in REGLAGES_AUTRES:
        chemin = os.path.join(dossier, nom)
        if not os.path.isfile(chemin):
            continue
        if section and not re.search(
            rf"^\[{section}\]", lire_texte(chemin), re.MULTILINE
        ):
            continue
        libelle = nom if section is None else f"{nom} [{outil}]"
        candidats.append((chemin, outil, libelle))
    return candidats


def residuels(planificateur):
    """Les fichiers de réglage qu'aucune étape n'applique : un [tool.black]
    sans hook black, une seconde config ruff, un .flake8 sans flake8.

    Ils sont signalés, jamais appliqués : un outil qu'aucun hook ne lance
    n'a pas de voix sur la mise en page du dépôt.
    """
    zones = list(planificateur.zones.values())
    employes = {(e.config, e.outil) for z in zones for e in z.etapes if e.config}
    outils = {e.outil for z in zones for e in z.etapes}
    dossiers = {planificateur.unite.racine} | {z.dossier for z in zones}
    for dossier in dossiers:
        planificateur.precommit(dossier)
    lances = {
        ident
        for precommit in planificateur.lus.values()
        if precommit
        for ident in precommit.autres
    }
    trouves = []
    for dossier in sorted(dossiers):
        for chemin, outil, libelle in reglages_du_dossier(dossier):
            if (chemin, outil) in employes:
                continue
            if outil in ("flake8", "pylint") and any(
                outil in ident for ident in lances
            ):
                continue
            relatif = os.path.relpath(chemin, planificateur.unite.racine)
            libelle = os.path.join(os.path.dirname(relatif), libelle)
            raison = (
                f"{outil} lit une autre configuration"
                if outil in outils
                else f"aucun hook ne lance {outil}"
            )
            trouves.append((libelle, raison))
    return trouves


def planifier(unite, contexte):
    fichiers, non_suivis = lister_fichiers(unite, contexte)
    planificateur = Planificateur(unite, contexte)
    for chemin in fichiers:
        planificateur.zone(os.path.dirname(chemin)).fichiers.append(chemin)
    if not planificateur.zones:
        # Sans fichier, l'explication dit tout de même ce que la racine
        # déclare.
        planificateur.zone(unite.racine)
    return Plan(
        unite=unite,
        regle=planificateur.regle_unite(),
        zones=sorted(planificateur.zones.values(), key=lambda z: (z.dossier, z.regle)),
        residuels=residuels(planificateur),
        fichiers=fichiers,
        non_suivis=non_suivis,
        profil=planificateur.profil,
    )


def compiler(motif, origine):
    if not motif:
        return None
    try:
        return re.compile(str(motif))
    except re.error as erreur:
        raise Refus(f"motif {origine} invalide : {erreur}") from erreur


def filtrer(zone, etape):
    """Les fichiers de ZONE que l'étape traite, selon les files/exclude
    du pre-commit, appliqués comme pre-commit le fait : re.search sur le
    chemin relatif au dossier de la configuration."""
    filtres = [
        (compiler(files, f"files {nom}"), compiler(exclude, f"exclude {nom}"))
        for nom, files, exclude in etape.exclusions
    ]
    retenus = []
    for chemin in zone.fichiers:
        relatif = os.path.relpath(chemin, zone.dossier).replace(os.sep, "/")
        if all(
            (files is None or files.search(relatif))
            and (exclude is None or not exclude.search(relatif))
            for files, exclude in filtres
        ):
            retenus.append(chemin)
    return retenus


# -------------------------------------------------------------- plages --


def plages_modifiees(unite, contexte):
    """{fichier absolu: [(début, fin exclue), ...]} des lignes que
    « git diff -U0 HEAD » donne pour modifiées, indexées ou non.

    Rend None sans commit : tout fichier y est neuf.
    """
    tete = contexte.executer(
        ["git", "-C", unite.racine, "rev-parse", "--verify", "-q", "HEAD"],
        cwd=unite.racine,
    )
    if tete.returncode != 0:
        return None
    resultat = contexte.executer(
        [
            "git",
            "-C",
            unite.racine,
            "-c",
            "core.quotepath=off",
            "diff",
            "-U0",
            "-M",
            "--no-color",
            "--no-ext-diff",
            # Des préfixes fixes : diff.noprefix, diff.mnemonicPrefix ou
            # diff.dstPrefix les changeraient, et analyser_diff ne
            # reconnaîtrait plus aucun fichier.
            "--src-prefix=a/",
            "--dst-prefix=b/",
            "HEAD",
            "--",
            *[f"*{ext}" for ext in EXTENSIONS],
        ],
        cwd=unite.racine,
    )
    if resultat.returncode != 0:
        raise Refus(f"git diff échoue dans {unite.racine} : {resultat.stderr.strip()}")
    return analyser_diff(resultat.stdout, unite.racine)


ECHAPPEMENTS_GIT = {
    "a": 7,
    "b": 8,
    "t": 9,
    "n": 10,
    "v": 11,
    "f": 12,
    "r": 13,
    '"': 34,
    "\\": 92,
}


def nom_git(brut):
    """Un nom de fichier tel qu'un en-tête de diff l'écrit : git le cite
    entre guillemets, avec des échappements à la C (« \\" », « \\t »,
    « \\303 »), dès qu'il porte un guillemet, une barre oblique inverse ou
    un caractère de contrôle. Rend le nom en clair."""
    if len(brut) < 2 or not (brut.startswith('"') and brut.endswith('"')):
        return brut
    octets, texte, indice = bytearray(), brut[1:-1], 0
    while indice < len(texte):
        car = texte[indice]
        if car != "\\" or indice + 1 == len(texte):
            octets += car.encode("utf-8", "surrogateescape")
            indice += 1
            continue
        suivant = texte[indice + 1]
        octal = re.match(r"[0-7]{3}", texte[indice + 1 :])
        if octal:
            octets.append(int(octal.group(0), 8) & 0xFF)
            indice += 4
        elif suivant in ECHAPPEMENTS_GIT:
            octets.append(ECHAPPEMENTS_GIT[suivant])
            indice += 2
        else:
            octets += suivant.encode("utf-8", "surrogateescape")
            indice += 2
    return os.fsdecode(bytes(octets))


def analyser_diff(texte, racine):
    plages, courant = {}, None
    for ligne in texte.splitlines():
        if ligne.startswith("+++ "):
            nom = nom_git(ligne[4:].rstrip("\t"))
            courant = os.path.join(racine, nom[2:]) if nom.startswith("b/") else None
        elif ligne.startswith("@@") and courant:
            trouve = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", ligne)
            if not trouve:
                continue
            debut = int(trouve.group(1))
            nombre = int(trouve.group(2)) if trouve.group(2) else 1
            if nombre > 0:
                plages.setdefault(courant, []).append((debut, debut + nombre))
    return plages


# ------------------------------------------------------------ exécution --


def empreinte(chemin):
    try:
        with open(chemin, "rb") as fichier:
            return hashlib.sha256(fichier.read()).hexdigest()
    except OSError:
        return None


def argv_etape(base, etape, check, plage=None):
    """La ligne de commande d'ETAPE, sans ses fichiers.

    ruff reçoit toujours sa configuration par --config (--isolated sans
    configuration) : sans elle, il remonte chercher celle d'ERPLibre. Les
    .ruff.toml du gabarit OCA portent « fix = true » : la vérification
    passe donc --no-fix, et l'application ne corrige que le tri des
    imports, jamais les règles UP ou B, qui touchent au comportement.
    """
    if etape.outil == "ruff":
        commun = ["--config", etape.config] if etape.config else ["--isolated"]
        commun += etape.args
        if etape.cible:
            commun += ["--target-version", etape.cible]
        commun += ["--force-exclude", "--no-cache"]
        if etape.role == "imports":
            return base + [
                "check",
                *commun,
                "--select",
                "I",
                "--no-fix" if check else "--fix",
            ]
        argv = base + ["format", *commun]
        if plage:
            argv.append(f"--range={plage[0]}-{plage[1]}")
        return argv + (["--check"] if check else [])
    if etape.outil == "black":
        argv = base + list(etape.args)
        if valeur_option(etape.args, "--config") is None:
            # Sans --config, black remonterait jusqu'au pyproject.toml
            # d'ERPLibre depuis une unité sans .git, et en appliquerait
            # le [tool.black] s'il en portait un.
            argv += ["--config", etape.config or os.devnull]
        return argv + (["--check"] if check else [])
    argv = base + list(etape.args)
    if not any(
        valeur_option(etape.args, nom)
        for nom in ("--settings", "--settings-path", "--settings-file", "--sp")
    ):
        # Sans réglages trouvés, ceux du dossier de la zone (cwd) : isort
        # ne va pas chercher ceux d'ERPLibre.
        argv += ["--settings-path", etape.config or "."]
    return argv + (["--check-only"] if check else [])


class Executeur:
    def __init__(self, plan, contexte, check):
        self.plan = plan
        self.unite = plan.unite
        self.contexte = contexte
        self.check = check
        self._plages = False
        self.rc = 0
        self.signales = set()
        self.annonces = set()
        self.nom = contexte.nom(plan.unite.racine)
        # Les fichiers qu'un outil a reçus ; ceux qu'une étape « modifies »
        # écarte faute de ligne modifiée ; ceux dont l'outil manque.
        self.examines = set()
        self.inchanges = set()
        self.sans_outil = set()

    def dire(self, message):
        print(message, file=self.contexte.sortie)

    def signaler(self, message):
        print(message, file=self.contexte.erreurs)

    def plages(self):
        """Les plages modifiées de l'unité, relues après toute étape qui a
        écrit (voir etape)."""
        if self._plages is False:
            self._plages = (
                plages_modifiees(self.unite, self.contexte)
                if self.unite.est_git
                else {}
            )
        return self._plages

    def cibles(self, zone, etape):
        """Les fichiers qu'ETAPE traite, et les plages de ceux qu'elle ne
        formate qu'en partie.

        Une étape « modifies » ne voit que les fichiers modifiés ou non
        suivis ; avec « plages », un fichier suivi n'est formaté que sur
        ses lignes modifiées, un fichier non suivi l'est en entier.
        """
        fichiers = filtrer(zone, etape)
        if not etape.modifies:
            return fichiers, {}
        if not self.unite.est_git:
            return [], {}
        modifiees = self.plages()
        if modifiees is None:
            # Sans commit, tout fichier est neuf.
            return fichiers, {}
        neufs = self.plan.non_suivis
        fichiers = [f for f in fichiers if f in neufs or f in modifiees]
        if not etape.plages:
            return fichiers, {}
        return fichiers, {f: modifiees[f] for f in fichiers if f not in neufs}

    def executer(self):
        for zone in self.plan.zones:
            for etape in zone.etapes:
                self.etape(zone, etape)
        if self.check:
            self.bilan()
        return self.rc

    def bilan(self):
        """En --check, le compte des fichiers qu'aucun outil n'a vus, une
        ligne par cause, « <unité> : N fichier(s) non examiné(s) : <cause> » :
        un fichier n'est pas vérifié du seul fait d'être passé en argument."""
        causes = (
            (
                self.inchanges,
                "aucune ligne modifiée, et leur norme ne juge que les lignes modifiées",
            ),
            (self.sans_outil, "outil absent, zone ignorée"),
        )
        for fichiers, cause in causes:
            nombre = len(fichiers - self.examines)
            if nombre:
                self.dire(f"{self.nom} : {nombre} fichier(s) non examiné(s) : {cause}")

    def commande(self, zone, etape):
        """L'outil d'ETAPE, ou le profil OCA à la largeur du dépôt quand
        la version figée ne s'installe pas. None si rien ne s'installe."""
        try:
            return self.contexte.commande(
                etape.outil, etape.version, self.unite.serie
            ), etape
        except OutilHorsCache as manque:
            self.ignorer(
                zone,
                f"{etape.outil} {etape.version} absent du cache, "
                "installation désactivée",
                f"{etape.outil} {etape.version}",
                manque.commande,
            )
            return None, etape
        except OutilIndisponible as manque:
            version = self.contexte.version_oca()
            if (etape.outil, etape.version) == ("ruff", version):
                # L'outil manquant est déjà celui du profil OCA : il n'y a
                # pas de repli à annoncer.
                self.ignorer(
                    zone,
                    f"ruff {version} (profil OCA) indisponible ({manque.raison})",
                    f"ruff {version}",
                    manque.commande,
                )
                return None, etape
            self.signaler_une_fois(
                f"{self.nom} : {etape.outil} {etape.version} indisponible "
                f"({manque.raison}). Repli sur le profil OCA (ruff "
                f"{version}) à {etape.largeur} colonnes. Pour installer "
                f"{etape.outil} {etape.version} : {manque.commande}"
            )
            repli = dataclasses.replace(
                etape,
                outil="ruff",
                version=version,
                origine=f"repli de {etape.outil} {etape.version}",
                config=self.plan.profil,
                args=["--line-length", str(etape.largeur)],
                cible=self.unite.cible,
            )
        try:
            return self.contexte.commande("ruff", version, self.unite.serie), repli
        except OutilIndisponible as manque:
            self.ignorer(
                zone,
                f"ni {etape.outil} {etape.version} ni le profil OCA (ruff "
                f"{version}) ne s'installent ({manque.raison})",
                f"ruff {version}",
                manque.commande,
            )
            return None, repli

    def ignorer(self, zone, cause, outil, commande):
        """Signale une zone laissée telle quelle faute d'outil, avec la
        commande qui installe OUTIL ; le passage rendra 2."""
        relatif = os.path.relpath(zone.dossier, self.unite.racine)
        self.signaler_une_fois(
            f"{self.nom} : {cause} ; zone {relatif} ignorée. Pour installer "
            f"{outil} : {commande}"
        )
        self.rc = 2

    def signaler_une_fois(self, message):
        if message not in self.signales:
            self.signales.add(message)
            self.signaler(message)

    def etape(self, zone, etape):
        fichiers, plages = self.cibles(zone, etape)
        if etape.modifies:
            self.inchanges.update(set(filtrer(zone, etape)) - set(fichiers))
        if not fichiers:
            return
        base, etape = self.commande(zone, etape)
        if base is None:
            self.sans_outil.update(fichiers)
            return
        self.examines.update(fichiers)
        cwd = etape.dossier or zone.dossier
        avant = {f: empreinte(f) for f in fichiers}
        entiers = [f for f in fichiers if f not in plages]
        for debut in range(0, len(entiers), LOT):
            lot = entiers[debut : debut + LOT]
            relatifs = [os.path.relpath(f, cwd) for f in lot]
            self.lancer(
                argv_etape(base, etape, self.check) + ["--", *relatifs],
                cwd,
                etape,
            )
        for chemin, liste in sorted(plages.items()):
            # Du bas vers le haut : formater une plage décale les lignes
            # qui la suivent, jamais celles qui la précèdent.
            for plage in sorted(liste, reverse=True):
                self.lancer(
                    argv_etape(base, etape, self.check, plage)
                    + ["--", os.path.relpath(chemin, cwd)],
                    cwd,
                    etape,
                )
        if not self.check:
            changes = [f for f in fichiers if empreinte(f) != avant[f]]
            if changes:
                # Le tri des imports décale les lignes : les plages de
                # l'étape suivante se relisent dans le fichier réécrit.
                self._plages = False
            for chemin in changes:
                relatif = os.path.relpath(chemin, self.unite.racine)
                self.dire(
                    f"{self.nom} : {relatif} modifié "
                    f"({etape.outil} {etape.version}, {etape.role})"
                )

    def annoncer(self, chemin, etape):
        """Une ligne par fichier et par étape, même si plusieurs plages du
        fichier sont à reprendre."""
        relatif = os.path.relpath(chemin, self.unite.racine)
        role = "imports" if etape.role == "imports" else "mise en page"
        cle = (relatif, etape.outil, etape.role)
        if cle in self.annonces:
            return
        self.annonces.add(cle)
        self.dire(
            f"{self.nom} : {relatif} à reformater "
            f"({etape.outil} {etape.version}, {role})"
        )

    def lancer(self, argv, cwd, etape):
        resultat = self.contexte.executer(argv, cwd=cwd)
        sortie = (resultat.stdout + resultat.stderr).strip()
        if resultat.returncode == 0:
            return
        if self.check and resultat.returncode == 1:
            self.rc = max(self.rc, 1)
            fautifs = fichiers_a_reformater(etape.outil, sortie, cwd)
            for chemin in fautifs:
                self.annoncer(chemin, etape)
            if sortie and not fautifs:
                self.dire(f"{self.nom} ({etape.outil} {etape.version}) :")
                self.dire(sortie)
            return
        if (
            not self.check
            and etape.outil == "ruff"
            and etape.role == "imports"
            and resultat.returncode == 1
        ):
            # Une violation que --fix ne corrige pas : signalée, pas fatale.
            self.signaler(sortie)
            return
        self.rc = 2
        self.signaler(
            f"{self.nom} : {etape.outil} {etape.version} échoue "
            f"(code {resultat.returncode}) : {sortie}"
        )


# Ce que chaque outil écrit, en vérification, d'un fichier à reprendre.
# ruff check (--select I seul) situe chaque violation par « chemin:l:c »,
# au début de la ligne ou après « --> » selon le format de sa version.
RE_FAUTIF = {
    "ruff": (
        re.compile(r"^Would reformat: (.+)$"),
        re.compile(r"^\s*(?:-->\s*)?(\S.*?):\d+:\d+(?::|$)"),
    ),
    "black": (
        re.compile(r"^would reformat (.+)$"),
        re.compile(r"^error: cannot format (.+?): "),
    ),
    "isort": (re.compile(r"^ERROR: (.+?) Imports are "),),
}


def fichiers_a_reformater(outil, sortie, dossier):
    """Les fichiers (absolus, sans doublon, dans l'ordre) qu'une
    vérification d'OUTIL déclare à reprendre dans SORTIE. Un chemin relatif
    l'est à DOSSIER, la cwd de l'appel."""
    fautifs = []
    for ligne in sortie.splitlines():
        for motif in RE_FAUTIF.get(outil, ()):
            trouve = motif.match(ligne)
            if trouve:
                chemin = os.path.normpath(
                    os.path.join(dossier, trouve.group(1).strip())
                )
                if chemin not in fautifs:
                    fautifs.append(chemin)
                break
    return fautifs


# ---------------------------------------------------------- explication --

LIBELLES_REGLE = {
    "0": (
        "cœur d'Odoo : ses seuls fichiers indexés ou nommés, chaque langage "
        "par l'outil que le cœur déclare"
    ),
    "1": "hook de formatage déclaré (.pre-commit-config.yaml)",
    "2": "configuration imbriquée : chaque sous-arbre selon sa déclaration",
    "3": "configuration ruff sans hook",
}


def libelle_regle_4(unite):
    if unite.nature == "prive":
        return "dépôt privé sans configuration : profil OCA complet"
    if unite.nature == "hors_depot":
        return "dossier hors dépôt : profil OCA complet"
    if not unite.est_git:
        return (
            "rien ou linter seul, sans .git : lignes modifiées inconnues, "
            "rien n'est formaté"
        )
    return (
        "rien ou linter seul : profil OCA sur les seules lignes modifiées, "
        "sans tri d'imports"
    )


def abreger(motif, limite=100):
    texte = " ".join(str(motif).split())
    return texte if len(texte) <= limite else texte[: limite - 1] + "…"


def decrire_etape(plan, zone, etape, contexte, executeur):
    """Les lignes de --explain pour une étape : outil, version, origine,
    config, cible, nombre de fichiers, args et exclusions propres."""
    compte = f"{len(filtrer(zone, etape))} fichier(s)"
    if etape.modifies:
        touches, plages = executeur.cibles(zone, etape)
        compte += (
            f", dont {len(touches)} modifié(s) ou non suivi(s)"
            f" ({sum(len(p) for p in plages.values())} plage(s))"
        )
    if etape.config is None:
        config = "aucune (défauts de l'outil)"
    elif etape.config == plan.profil:
        config = "profil OCA " + os.path.relpath(etape.config, contexte.racine)
    else:
        config = os.path.relpath(etape.config, plan.unite.racine)
    if etape.outil != "ruff":
        cible = f"cible : celle que {etape.outil} déduit"
    elif etape.cible:
        cible = f"cible {etape.cible} (série)"
    else:
        cible = "cible déclarée par la configuration"
    etat = etat_outil(contexte.outils, etape.outil, etape.version)
    role = "imports" if etape.role == "imports" else "mise en page"
    lignes = [
        f"    {role:<12} : {etape.outil} {etape.version}{etat} — "
        f"{etape.origine} ; config {config} ; {cible} ; {compte}"
    ]
    if etape.args:
        lignes.append(f"      args : {' '.join(etape.args)}")
    for origine, files, exclude in etape.exclusions:
        if origine == "globale":
            continue
        if files:
            lignes.append(f"      files {origine} : « {abreger(files)} »")
        if exclude:
            lignes.append(f"      exclude {origine} : « {abreger(exclude)} »")
    return lignes


def libelle_regle(regle, unite):
    return libelle_regle_4(unite) if regle == "4" else LIBELLES_REGLE[regle]


def expliquer(plan, contexte, executeur):
    """Écrit sur la sortie, pour une unité : la règle, la série et la
    cible, puis chaque zone et ses étapes, puis les fichiers résiduels."""
    unite = plan.unite

    def dire(texte):
        print(texte, file=contexte.sortie)

    dire(contexte.nom(unite.racine))
    dire(f"  règle {plan.regle} — {libelle_regle(plan.regle, unite)}")
    if unite.separe:
        dire(
            "  dépôt git séparé du checkout ERPLibre : la norme qu'il déclare, "
            "sinon celle d'un dépôt tiers ; jamais .ruff.toml d'ERPLibre"
        )
    source = "git, suivis et non suivis" if unite.est_git else "os.walk"
    dire(
        f"  série {unite.serie}, cible de la série {unite.cible} ; "
        f"{len(plan.fichiers)} fichier(s) Python ({source})"
    )
    for zone in plan.zones:
        relatif = os.path.relpath(zone.dossier, unite.racine)
        dire(
            f"  zone {relatif} — règle {zone.regle}, {libelle_regle(zone.regle, unite)}"
        )
        globales = {
            (files, exclude)
            for etape in zone.etapes
            for origine, files, exclude in etape.exclusions
            if origine == "globale"
        }
        for files, exclude in sorted(globales, key=str):
            if files:
                dire(f"    files global : « {abreger(files)} »")
            if exclude:
                dire(f"    exclude global : « {abreger(exclude)} »")
        for etape in zone.etapes:
            for ligne in decrire_etape(plan, zone, etape, contexte, executeur):
                dire(ligne)
    for libelle, raison in plan.residuels:
        dire(f"  résiduel : {libelle} — {raison}")


# ------------------------------------------------------- localisateur --

# prettier déborde la pile par défaut de node (RangeError) sur un gros
# fichier de données du cœur, comme emoji_data.js.
PILE_NODE = "--stack-size=30000"
# Les versions exactes, sans audit réseau ni appel aux dons.
OPTIONS_NPM = ["--save-exact", "--no-audit", "--no-fund", "--loglevel=error"]
# La configuration minimale du contrôle de santé : prettier seul.
SANTE_ESLINT = {"root": True, "extends": ["plugin:prettier/recommended"]}


def etat_outil(outils, outil, version):
    """Pour --explain, d'où viendrait OUTIL à VERSION : « (en cache) »,
    « (celui de .venv.erplibre) » ou « (à installer) » ; "" pour un
    localisateur qui n'en dit rien."""
    installe = getattr(outils, "est_installe", None)
    if installe is None:
        return ""
    erplibre = getattr(outils, "ruff_erplibre", None)
    if outil == "ruff" and erplibre is not None and erplibre(version):
        return " (celui de .venv.erplibre)"
    return " (en cache)" if installe(outil, version) else " (à installer)"


class LocalisateurOutils:
    """Rend la commande d'un outil à une version, dans un venv en cache, ou
    le ruff de .venv.erplibre quand il est à la version demandée.

    Le venv se crée à la première demande (python -m venv puis pip install
    <outil>==<version>), sous un verrou : deux appels simultanés n'en
    construisent qu'un. Un contrôle de santé sur du code MAL formaté le
    valide : black 22.3.0 sous Python 3.15 ne casse (« ast.Str ») que sur
    un fichier à modifier, et passe sur un fichier propre.

    ruff tourne sous n'importe quel interpréteur ; black et isort sous
    celui de la série, que leurs anciennes versions exigent.
    """

    SANTE = {
        "ruff": (
            ["format", "--isolated", "--no-cache", "--check", "-"],
            "x=1\n",
        ),
        "black": (["--check", "-"], "x=1\n"),
        "isort": (["--check-only", "-"], "import sys\nimport os\n"),
    }

    def __init__(
        self,
        racine=RACINE,
        cache=CACHE_OUTILS,
        journal=None,
        executer=None,
        installer=True,
        which=None,
    ):
        self.racine = racine
        self.cache = cache
        self.journal = journal or sys.stderr
        self.executer = executer or lancer
        # Le chemin d'un exécutable du PATH (node, npm), ou None.
        self.which = which or shutil.which
        # Faux : un outil absent du cache n'est pas installé (aucun réseau).
        self.installer = installer

    def dossier(self, outil, version):
        return os.path.join(self.cache, f"{outil}-{version}")

    def est_installe(self, outil, version):
        if outil == "ruff" and self.ruff_erplibre(version):
            return True
        return os.path.isfile(os.path.join(self.dossier(outil, version), ".pret"))

    def ruff_erplibre(self, version):
        """[ruff] de .venv.erplibre s'il est à VERSION, None sinon : la même
        version n'a pas à se télécharger dans le cache, et sert même sans
        installation. Rien ne se lance : la version se lit au nom du
        dist-info que pip pose dans le venv."""
        try:
            with open(os.path.join(self.racine, VENV_ERPLIBRE)) as fichier:
                venv = fichier.read().strip()
        except OSError:
            return None
        ruff = os.path.join(self.racine, venv, "bin", "ruff")
        if not venv or not os.access(ruff, os.X_OK):
            return None
        motif = os.path.join(
            self.racine, venv, "lib", "python*", "site-packages", "ruff-*.dist-info"
        )
        versions = {
            os.path.basename(d)[len("ruff-") : -len(".dist-info")]
            for d in glob.glob(motif)
        }
        return [ruff] if version in versions else None

    def argv(self, outil, version):
        dossier = self.dossier(outil, version)
        if outil == "ruff":
            return [os.path.join(dossier, "bin", "ruff")]
        return [os.path.join(dossier, "bin", "python"), "-m", outil]

    def interpreteur(self, outil, serie):
        """L'interpréteur du venv : celui-ci pour ruff, celui de la série
        pour black et isort, cherché dans le venv Odoo de la série, puis
        python3.X du PATH, puis les installations de mise."""
        if outil == "ruff":
            return sys.executable
        _, version = cible_python(serie, self.racine)
        majeur_mineur = ".".join(version.split(".")[:2])
        mise = os.path.join(
            os.path.expanduser("~"), ".local", "share", "mise", "installs"
        )
        candidats = sorted(
            glob.glob(
                os.path.join(
                    self.racine,
                    f".venv.odoo{serie}_python{majeur_mineur}*",
                    "bin",
                    "python",
                )
            )
        )
        candidats.append(shutil.which(f"python{majeur_mineur}"))
        candidats.append(os.path.join(mise, "python", version, "bin", "python"))
        candidats += sorted(
            glob.glob(
                os.path.join(mise, "python", f"{majeur_mineur}*", "bin", "python")
            )
        )
        for candidat in candidats:
            if candidat and os.access(candidat, os.X_OK):
                return candidat
        return None

    def commande_installation(self, outil, version, interpreteur):
        dossier = self.dossier(outil, version)
        return (
            f"{interpreteur or 'python3'} -m venv {dossier} && "
            f"{dossier}/bin/python -m pip install {outil}=={version}"
        )

    def commande(self, outil, version, serie):
        # La version vient du pre-commit d'un dépôt tiers et compose un
        # chemin que l'installation efface : ni « / » ni « .. » n'y passent.
        if not re.fullmatch(r"[0-9][0-9A-Za-z.]*", version) or ".." in version:
            raise OutilIndisponible(outil, version, "version illisible", "aucune")
        dossier = self.dossier(outil, version)
        argv = self.argv(outil, version)
        pret = os.path.join(dossier, ".pret")
        if os.path.isfile(pret):
            return argv
        erplibre = self.ruff_erplibre(version) if outil == "ruff" else None
        if erplibre:
            return erplibre
        interpreteur = self.interpreteur(outil, serie)
        installation = self.commande_installation(outil, version, interpreteur)
        if not self.installer:
            raise OutilHorsCache(outil, version, "absent du cache", installation)
        if interpreteur is None:
            raise OutilIndisponible(
                outil,
                version,
                f"aucun interpréteur Python pour la série {serie}",
                installation,
            )
        os.makedirs(self.cache, exist_ok=True)
        with open(dossier + ".lock", "w") as verrou:
            fcntl.flock(verrou, fcntl.LOCK_EX)
            if os.path.isfile(pret):
                return argv
            shutil.rmtree(dossier, ignore_errors=True)
            print(
                f"Installation de {outil} {version} dans {dossier} "
                "(première utilisation)…",
                file=self.journal,
            )
            for etape in (
                [interpreteur, "-m", "venv", dossier],
                [
                    os.path.join(dossier, "bin", "python"),
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "--no-input",
                    "--quiet",
                    f"{outil}=={version}",
                ],
            ):
                resultat = self.executer(etape)
                if resultat.returncode != 0:
                    shutil.rmtree(dossier, ignore_errors=True)
                    raise OutilIndisponible(
                        outil,
                        version,
                        derniere_ligne(resultat) or "installation échouée",
                        installation,
                    )
            options, entree = self.SANTE[outil]
            resultat = self.executer(argv + options, entree=entree)
            if resultat.returncode != 1:
                shutil.rmtree(dossier, ignore_errors=True)
                raise OutilIndisponible(
                    outil,
                    version,
                    "contrôle de santé échoué : "
                    + (derniere_ligne(resultat) or f"code {resultat.returncode}"),
                    installation,
                )
            with open(pret, "w") as fichier:
                fichier.write(f"{outil}=={version} {interpreteur}\n")
        return argv

    def commande_eslint(self, paquets):
        """(argv, dossier) : eslint, lancé par node, et le dossier de ses
        plugins, que --resolve-plugins-relative-to doit nommer.

        PAQUETS {nom: version exacte} s'installent par paquets_npm ; le
        contrôle de santé veut que prettier refuse « x=1 ».
        """
        version = paquets.get("eslint", "?")
        node, dossier = self.paquets_npm("eslint", version, paquets, self.sante_eslint)
        return [node, PILE_NODE, script_eslint(dossier)], dossier

    def sante_eslint(self, node, dossier):
        sante = os.path.join(dossier, "sante.json")
        with open(sante, "w") as fichier:
            json.dump(SANTE_ESLINT, fichier)
        resultat = self.executer(
            [
                node,
                PILE_NODE,
                script_eslint(dossier),
                "--no-eslintrc",
                "-c",
                sante,
                "--resolve-plugins-relative-to",
                dossier,
                "--stdin",
                "--stdin-filename",
                "sante.js",
            ],
            cwd=dossier,
            entree="x=1\n",
        )
        if resultat.returncode != 1:
            return derniere_ligne(resultat) or f"code {resultat.returncode}"
        return ""

    def commande_prettier(self, paquets):
        """(argv, plugin XML ou None) : prettier, lancé par node, aux
        versions PAQUETS ({"prettier": exacte}, plus le plugin XML s'il est
        figé lui aussi).

        {} ou les versions de node_modules d'ERPLibre : celui-ci, sans
        installation. Sinon paquets_npm les installe ; le plugin XML
        d'ERPLibre complète un prettier dont le plugin n'est pas figé.
        """
        erplibre = prettier_installe(os.path.join(self.racine, "node_modules"))
        version = paquets.get("prettier") or (erplibre.version if erplibre else "?")
        if erplibre and erplibre.satisfait(paquets):
            node = self.which("node")
            if node is None:
                raise OutilIndisponible(
                    "prettier",
                    version,
                    "node introuvable dans le PATH",
                    "installer Node.js",
                )
            return [node, erplibre.script], erplibre.plugin
        if not paquets:
            raise OutilIndisponible(
                "prettier",
                version,
                "absent de node_modules d'ERPLibre",
                f"cd {self.racine} && npm install",
            )
        node, dossier = self.paquets_npm(
            "prettier", version, paquets, self.sante_prettier
        )
        installe = prettier_installe(os.path.join(dossier, "node_modules"))
        if installe is None:
            raise OutilIndisponible(
                "prettier", version, f"{dossier} incomplet", f"rm -r {dossier}"
            )
        plugin = installe.plugin if PLUGIN_XML in paquets else None
        if plugin is None and erplibre is not None:
            plugin = erplibre.plugin
        return [node, installe.script], plugin

    def sante_prettier(self, node, dossier):
        """Le prettier installé doit écrire « x = 1; » pour « x=1 »,
        hors de toute configuration."""
        installe = prettier_installe(os.path.join(dossier, "node_modules"))
        if installe is None:
            return "prettier introuvable après l'installation"
        resultat = self.executer(
            [
                node,
                installe.script,
                "--no-config",
                "--no-editorconfig",
                "--stdin-filepath",
                "sante.js",
            ],
            cwd=dossier,
            entree="x=1\n",
        )
        if resultat.returncode != 0 or resultat.stdout != "x = 1;\n":
            return derniere_ligne(resultat) or f"code {resultat.returncode}"
        return ""

    def paquets_npm(self, outil, version, paquets, sante):
        """(node, dossier) : PAQUETS {nom: version exacte} installés
        ensemble par npm dans node-<outil>-<empreinte>/, sous verrou.

        SANTE(node, dossier) valide une installation neuve : "" si elle
        fonctionne, sinon la raison. Lève OutilHorsCache sans installation
        permise, OutilIndisponible sans node ou npm, pour un paquet
        illisible, ou si l'installation échoue ; chacun porte la commande
        qui installe. VERSION ne sert qu'aux messages.
        """
        for nom, exacte in paquets.items():
            # Ils composent un chemin que l'installation efface, et une
            # ligne de commande : ni « / » de trop, ni « .. », ni plage.
            if not re.fullmatch(r"(@[a-z0-9._-]+/)?[a-z0-9._-]+", nom) or not (
                re.fullmatch(r"\d+(\.\d+)*", str(exacte))
            ):
                raise OutilIndisponible(
                    outil, version, f"paquet illisible : {nom} {exacte}", "aucune"
                )
        dossier = self.dossier(f"node-{outil}", empreinte_paquets(paquets))
        specs = [f"{nom}@{exacte}" for nom, exacte in sorted(paquets.items())]
        installation = shlex.join(["npm", "install", "--prefix", dossier, *specs])
        node = self.which("node")
        if node is None:
            raise OutilIndisponible(
                outil,
                version,
                "node introuvable dans le PATH",
                f"installer Node.js et npm, puis : {installation}",
            )
        pret = os.path.join(dossier, ".pret")
        if os.path.isfile(pret):
            return node, dossier
        if not self.installer:
            raise OutilHorsCache(outil, version, "absent du cache", installation)
        npm = self.which("npm")
        if npm is None:
            raise OutilIndisponible(
                outil,
                version,
                "npm introuvable dans le PATH",
                f"installer npm, puis : {installation}",
            )
        os.makedirs(self.cache, exist_ok=True)
        with open(dossier + ".lock", "w") as verrou:
            fcntl.flock(verrou, fcntl.LOCK_EX)
            if os.path.isfile(pret):
                return node, dossier
            shutil.rmtree(dossier, ignore_errors=True)
            os.makedirs(dossier)
            print(
                f"Installation de {', '.join(specs)} dans {dossier} "
                "(première utilisation)…",
                file=self.journal,
            )
            resultat = self.executer(
                [npm, "install", "--prefix", dossier, *OPTIONS_NPM, *specs],
                cwd=dossier,
            )
            if resultat.returncode != 0:
                shutil.rmtree(dossier, ignore_errors=True)
                raise OutilIndisponible(
                    outil,
                    version,
                    derniere_ligne(resultat) or "installation échouée",
                    installation,
                )
            raison = sante(node, dossier)
            if raison:
                shutil.rmtree(dossier, ignore_errors=True)
                raise OutilIndisponible(
                    outil, version, f"contrôle de santé échoué : {raison}", installation
                )
            with open(pret, "w") as fichier:
                fichier.write(" ".join(specs) + f" {node}\n")
        return node, dossier


def script_eslint(dossier):
    return os.path.join(dossier, "node_modules", "eslint", "bin", "eslint.js")


@dataclasses.dataclass
class PrettierInstalle:
    """Un prettier présent sous un node_modules : sa version, son script
    exécutable, et le plugin XML voisin s'il y est."""

    version: str
    script: str
    plugin: str | None
    version_plugin: str | None

    def satisfait(self, paquets):
        """Répond-il aux versions PAQUETS ? {} : à n'importe lesquelles."""
        return paquets.get("prettier", self.version) == self.version and (
            paquets.get(PLUGIN_XML) in (None, self.version_plugin)
        )


def prettier_installe(modules):
    """Le PrettierInstalle sous MODULES (un dossier node_modules), None
    s'il n'y est pas. Le script vient du champ « bin » de son package.json,
    qui change d'une version majeure à l'autre ; le plugin XML, de son
    champ « main » : prettier 3 importe un plugin en module ES, qui
    n'accepte pas un dossier."""
    paquet = lire_json(os.path.join(modules, "prettier", "package.json"))
    if not isinstance(paquet, dict) or "version" not in paquet:
        return None
    binaire = paquet.get("bin")
    if isinstance(binaire, dict):
        binaire = binaire.get("prettier")
    if not isinstance(binaire, str):
        return None
    dossier = os.path.join(modules, *PLUGIN_XML.split("/"))
    du_plugin = lire_json(os.path.join(dossier, "package.json"))
    plugin = None
    if isinstance(du_plugin, dict):
        entree = du_plugin.get("main")
        plugin = os.path.normpath(
            os.path.join(dossier, entree if isinstance(entree, str) else "index.js")
        )
    else:
        du_plugin = {}
    return PrettierInstalle(
        version=str(paquet["version"]),
        script=os.path.normpath(os.path.join(modules, "prettier", binaire)),
        plugin=plugin,
        version_plugin=du_plugin.get("version"),
    )


def empreinte_paquets(paquets):
    """12 caractères qui changent avec la moindre version de PAQUETS."""
    texte = json.dumps(sorted(paquets.items()))
    return hashlib.sha256(texte.encode()).hexdigest()[:12]


def derniere_ligne(resultat):
    lignes = (resultat.stderr or resultat.stdout or "").strip().splitlines()
    return lignes[-1] if lignes else ""


# ------------------------------------------------------------- contexte --


@dataclasses.dataclass
class Contexte:
    """Ce qui entoure un passage : la racine d'ERPLibre (conf/,
    .odoo-version), le localisateur d'outils et les sorties. Les tests le
    remplacent pièce par pièce."""

    racine: str = RACINE
    outils: object = None
    serie: str | None = None
    profil: str | None = None
    sortie: object = None
    erreurs: object = None
    executer: object = None
    cwd: str | None = None
    # Faux : aucun outil ne s'installe, ceux du cache servent seuls.
    installer: bool = True
    # (outil, version) -> OutilIndisponible : une installation qui échoue
    # n'est pas retentée dans le même passage.
    manques: dict = dataclasses.field(default_factory=dict)

    def __post_init__(self):
        self.sortie = self.sortie or sys.stdout
        self.erreurs = self.erreurs or sys.stderr
        self.executer = self.executer or lancer
        self.outils = self.outils or LocalisateurOutils(
            racine=self.racine, journal=self.erreurs, installer=self.installer
        )
        self.cwd = self.cwd or os.getcwd()

    def profil_oca(self):
        return self.profil or os.path.join(self.racine, PROFIL_OCA)

    def commande(self, outil, version, serie):
        """La commande de l'outil, par le localisateur ; un échec est
        mémorisé pour le reste du passage."""
        cle = (outil, version)
        if cle in self.manques:
            raise self.manques[cle]
        try:
            return self.outils.commande(outil, version, serie)
        except OutilIndisponible as manque:
            self.manques[cle] = manque
            raise

    def commande_eslint(self, paquets):
        """(argv, dossier des plugins) d'eslint aux versions PAQUETS, par
        le localisateur ; un échec est mémorisé comme pour commande."""
        cle = ("node-eslint", empreinte_paquets(paquets))
        if cle in self.manques:
            raise self.manques[cle]
        try:
            return self.outils.commande_eslint(paquets)
        except OutilIndisponible as manque:
            self.manques[cle] = manque
            raise

    def commande_prettier(self, paquets):
        """(argv, plugin XML) de prettier aux versions PAQUETS, {} pour
        celui d'ERPLibre, par le localisateur ; un échec est mémorisé."""
        cle = ("node-prettier", empreinte_paquets(paquets))
        if cle in self.manques:
            raise self.manques[cle]
        try:
            return self.outils.commande_prettier(paquets)
        except OutilIndisponible as manque:
            self.manques[cle] = manque
            raise

    def version_oca(self):
        return version_oca(self.profil_oca())

    def nom(self, chemin):
        """CHEMIN relatif au dossier courant quand il s'y trouve."""
        relatif = os.path.relpath(chemin, os.path.realpath(self.cwd))
        return chemin if relatif.startswith("..") else relatif


# ----------------------------------------------------------------- cœur --

OUTILLAGE_JS = os.path.join("addons", "web", "tooling")
# Ce que le test_eslint du cœur (test_lint) ne vérifie jamais : les
# bibliothèques embarquées et le code généré. La liste blanche de
# _eslintignore en laisse passer, qu'un --fix réécrirait.
EXCLUSION_JS_COEUR = re.compile(r"(^|/)libs?/|(^|/)o_spreadsheet/o_spreadsheet\.js$")
# Les modules que le test_eslint du cœur vérifie en strict, par
# web/tooling/_eslintrc.json et avec --no-ignore : sa regex (test_lint,
# tests/test_eslint.py), sur leur seul static/. Leur JS y est soumis même
# hors de la liste blanche de _eslintignore.
RE_JS_POS_COEUR = re.compile(
    r"^(?:odoo/)?addons/"
    r"(?:point_of_sale|pos_[^/]*|[^/]*_pos|[^/]*_pos_[^/]*)/static/"
)
# Les commentaires de tête du ruff.toml du cœur, que le runbot génère.
RE_VERSION_COEUR = re.compile(r"\bfor ruff version v?(\d+(?:\.\d+)+)")
RE_NON_ACTIVEES = re.compile(r"\bnot (?:yet )?enabled on runbot\b")
RE_TOLEREES_TESTS = re.compile(r"\bignored on runbot in test files\b")
RE_CODE_REGLE = re.compile(r"""["']([A-Z]+[0-9]*)["']""")
# Les fichiers de test du cœur, où son en-tête dit le runbot plus tolérant.
TESTS_COEUR = "**/tests/**"
# Le message d'eslint pour un fichier nommé que son ignore-path écarte.
ESLINT_IGNORE = "File ignored"


def entete_ruff_coeur(config):
    """(version, non activées, tolérées dans les tests) d'après les
    commentaires de tête du ruff.toml CONFIG du cœur.

    version : celle de « for ruff version X (or higher) », prise exacte,
    None sans cette ligne. Les deux listes : les codes cités sur la ligne
    qui dit « not enabled on runbot », et sur celle qui dit « ignored on
    runbot in test files ». La tête s'arrête à la première ligne qui n'est
    ni vide ni un commentaire.
    """
    version, non_activees, tolerees = None, [], []
    for ligne in lire_texte(config).splitlines():
        if not ligne.lstrip().startswith("#"):
            if ligne.strip():
                break
            continue
        trouve = RE_VERSION_COEUR.search(ligne)
        if trouve and version is None:
            version = trouve.group(1)
        if RE_NON_ACTIVEES.search(ligne):
            non_activees += RE_CODE_REGLE.findall(ligne)
        if RE_TOLEREES_TESTS.search(ligne):
            tolerees += RE_CODE_REGLE.findall(ligne)
    return version, non_activees, tolerees


def lire_paquets(racine):
    """{paquet: version exacte} de conf/eslint.coeur.toml ; Refus s'il est
    illisible ou vide."""
    chemin = os.path.join(racine, PAQUETS_ESLINT)
    paquets = (lire_toml(chemin) or {}).get("paquets")
    if not isinstance(paquets, dict) or "eslint" not in paquets:
        raise Refus(f"{PAQUETS_ESLINT} illisible ou sans [paquets] eslint")
    return {nom: str(version) for nom, version in paquets.items()}


def plages_npm(tooling):
    """{paquet: plage} des devDependencies du _package.json de TOOLING ;
    {} s'il est illisible."""
    try:
        with open(os.path.join(tooling, "_package.json")) as fichier:
            donnees = json.load(fichier)
    except (OSError, ValueError):
        return {}
    plages = donnees.get("devDependencies") if isinstance(donnees, dict) else None
    return plages if isinstance(plages, dict) else {}


def satisfait(version, plage):
    """La VERSION exacte entre-t-elle dans la PLAGE npm : « ^8.27.0 »,
    « ~2.7.1 », « >=1.0 », « 2.8.8 » ? None pour une autre forme (« alpha »,
    « 1.x », une union), que l'appelant ne juge pas."""
    trouve = re.fullmatch(
        r"\s*(\^|~|>=|=)?\s*v?(\d+)(?:\.(\d+))?(?:\.(\d+))?\s*", str(plage)
    )
    exacte = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
    if not trouve or not exacte:
        return None
    operateur = trouve.group(1) or "="
    donnees = [int(g) for g in trouve.groups()[1:] if g is not None]
    borne = tuple(donnees + [0] * (3 - len(donnees)))
    valeur = tuple(int(g) for g in exacte.groups())
    if operateur == ">=":
        return valeur >= borne
    if operateur == "=":
        return valeur[: len(donnees)] == tuple(donnees)
    if operateur == "~":
        fixes = 2 if len(donnees) > 1 else 1
    else:
        # « ^ » fixe le premier élément non nul : ^0.6.1 n'admet que 0.6.x.
        fixes = next((i + 1 for i, g in enumerate(borne) if g), 3)
        fixes = min(fixes, len(donnees)) or 1
    return valeur[:fixes] == borne[:fixes] and valeur >= borne


@dataclasses.dataclass
class PlanCoeur:
    """Ce qu'un passage fait du cœur : ses fichiers visés, répartis par
    langage, et ce que le cœur déclare pour chacun."""

    unite: Unite
    python: list
    javascript: list
    # Les .js visés que le cœur n'analyse jamais (EXCLUSION_JS_COEUR).
    bibliotheques: list
    autres: list
    ruff_toml: str | None
    version_ruff: str | None
    non_activees: list
    tolerees: list
    # addons/web/tooling, None si _eslintrc.json ou _eslintignore manque.
    tooling: str | None


def fichiers_indexes(unite, contexte):
    """Les fichiers du cœur que l'index de git porte, ajoutés, modifiés ou
    renommés : ce que le hook pre-commit du cœur passe à eslint. [] sans
    .git."""
    if not unite.est_git:
        return []
    resultat = contexte.executer(
        [
            "git",
            "-C",
            unite.racine,
            "diff",
            "--cached",
            "--name-only",
            "--diff-filter=ACMR",
            "-z",
        ],
        cwd=unite.racine,
    )
    if resultat.returncode != 0:
        raise Refus(
            f"git diff --cached échoue dans {unite.racine} : {resultat.stderr.strip()}"
        )
    chemins = [os.path.join(unite.racine, n) for n in resultat.stdout.split("\0") if n]
    return [c for c in chemins if os.path.isfile(c) and not os.path.islink(c)]


def fichiers_coeur(unite, contexte):
    """Les fichiers du cœur que l'appel vise : chaque fichier nommé, et,
    sous un dossier nommé, ceux que l'index porte.

    Jamais le cœur entier : une série stable d'Odoo n'admet aucun
    reformatage, et le diff du fork reste minimal pour ses fusions.
    """
    indexes = None
    retenus = set()
    for chemin in unite.selection:
        if os.path.isfile(chemin):
            retenus.add(chemin)
            continue
        if indexes is None:
            indexes = fichiers_indexes(unite, contexte)
        if chemin == unite.racine:
            retenus.update(indexes)
        else:
            retenus.update(f for f in indexes if f.startswith(chemin + os.sep))
    return sorted(retenus)


def planifier_coeur(unite, contexte):
    fichiers = fichiers_coeur(unite, contexte)
    python = [f for f in fichiers if f.endswith(EXTENSIONS)]
    scripts = [f for f in fichiers if f.endswith(".js")]
    bibliotheques = [
        f
        for f in scripts
        if EXCLUSION_JS_COEUR.search(
            os.path.relpath(f, unite.racine).replace(os.sep, "/")
        )
    ]
    ruff_toml = os.path.join(unite.racine, "ruff.toml")
    if not os.path.isfile(ruff_toml):
        ruff_toml = None
    version, non_activees, tolerees = (
        entete_ruff_coeur(ruff_toml) if ruff_toml else (None, [], [])
    )
    tooling = os.path.join(unite.racine, OUTILLAGE_JS)
    if not all(
        os.path.isfile(os.path.join(tooling, nom))
        for nom in ("_eslintrc.json", "_eslintignore")
    ):
        tooling = None
    return PlanCoeur(
        unite=unite,
        python=python,
        javascript=[f for f in scripts if f not in bibliotheques],
        bibliotheques=bibliotheques,
        autres=[f for f in fichiers if f not in python and f not in scripts],
        ruff_toml=ruff_toml,
        version_ruff=version,
        non_activees=non_activees,
        tolerees=tolerees,
        tooling=tooling,
    )


def argv_lint_coeur(base, plan):
    """ruff check du cœur : sa configuration, sans jamais corriger, moins
    les règles que le runbot n'impose pas encore, et ses tolérances dans
    les tests ; une ligne par constat (concise)."""
    argv = base + [
        "check",
        "--config",
        plan.ruff_toml,
        "--no-fix",
        "--no-cache",
        "--force-exclude",
        "--output-format",
        "concise",
        "--quiet",
    ]
    if plan.non_activees:
        argv += ["--extend-ignore", ",".join(plan.non_activees)]
    if plan.tolerees:
        tolerees = json.dumps(plan.tolerees)
        argv += [
            "--config",
            f'lint.extend-per-file-ignores = {{"{TESTS_COEUR}" = {tolerees}}}',
        ]
    return argv


def regle_prettier_isolee(tooling):
    """La règle prettier/prettier du _eslintrc.json de TOOLING, ses
    options intactes, plus usePrettierrc à faux ; None si le fichier n'est
    pas du JSON strict ou ne l'active pas.

    eslint-plugin-prettier fusionne sinon, sous les options de la règle,
    le .prettierrc ou le .editorconfig le plus proche, qu'il cherche en
    remontant AU-DESSUS du cœur : celui d'ERPLibre ou de l'utilisateur
    changerait la mise en page que le cœur déclare.
    """
    try:
        with open(os.path.join(tooling, "_eslintrc.json")) as fichier:
            regles = json.load(fichier).get("rules") or {}
    except (OSError, ValueError, AttributeError):
        return None
    regle = regles.get("prettier/prettier")
    if regle is None:
        return None
    regle = list(regle) if isinstance(regle, list) else [regle]
    options = regle[1] if len(regle) > 1 and isinstance(regle[1], dict) else {}
    reglages = regle[2] if len(regle) > 2 and isinstance(regle[2], dict) else {}
    return [regle[0], options, {**reglages, "usePrettierrc": False}]


def argv_eslint_coeur(base, dossier, plan, check, pos=False):
    """eslint du cœur : sa configuration et sa liste blanche, ses plugins
    pris dans le cache ; --fix hors vérification. Lancé depuis la racine
    du cœur, à laquelle les motifs de _eslintignore se rapportent. POS :
    --no-ignore à la place de la liste blanche, comme le test_eslint du
    cœur pour ces modules."""
    if pos:
        perimetre = ["--no-ignore"]
    else:
        perimetre = ["--ignore-path", os.path.join(plan.tooling, "_eslintignore")]
    argv = base + [
        "--no-eslintrc",
        "-c",
        os.path.join(plan.tooling, "_eslintrc.json"),
        *perimetre,
        "--resolve-plugins-relative-to",
        dossier,
        "--format",
        "json",
    ]
    regle = regle_prettier_isolee(plan.tooling)
    if regle is not None:
        argv += ["--rule", json.dumps({"prettier/prettier": regle})]
    return argv + ([] if check else ["--fix"])


class TraitementCoeur:
    """Applique ou vérifie le plan du cœur ; executer rend le code de
    retour : 1 en --check si eslint --fix changerait un JS, 2 pour un
    outil absent ou qui échoue. Un constat de lint, Python ou JS que --fix
    ne corrige pas, ne compte jamais."""

    def __init__(self, plan, contexte, check):
        self.plan = plan
        self.unite = plan.unite
        self.contexte = contexte
        self.check = check
        self.rc = 0
        self.nom = contexte.nom(plan.unite.racine)

    def dire(self, message):
        print(f"{self.nom} : {message}", file=self.contexte.sortie)

    def signaler(self, message):
        print(f"{self.nom} : {message}", file=self.contexte.erreurs)

    def relatif(self, chemin):
        return os.path.relpath(chemin, self.unite.racine)

    def relatifs(self, chemins):
        """Relatifs à la racine du cœur, jamais pris pour une option."""
        resultat = []
        for chemin in chemins:
            relatif = self.relatif(chemin)
            resultat.append(
                os.path.join(".", relatif) if relatif.startswith("-") else relatif
            )
        return resultat

    def ignorer(self, langage, manque):
        self.signaler(
            f"{manque} ; {langage} du cœur ignoré. Pour installer : {manque.commande}"
        )
        self.rc = 2

    def executer(self):
        plan = self.plan
        if not (plan.python or plan.javascript or plan.bibliotheques or plan.autres):
            self.dire("cœur d'Odoo, aucun fichier indexé ni nommé.")
            return 0
        self.python()
        self.javascript()
        return self.rc

    def python(self):
        plan = self.plan
        if not plan.python:
            return
        if not self.check:
            self.dire(
                f"{len(plan.python)} fichier(s) Python du cœur laissé(s) tel(s) "
                "quel(s) : jamais formaté, lint par --check seulement."
            )
            return
        if plan.version_ruff is None:
            self.dire(
                "aucun lint Python : pas de ruff.toml, ou sans « for ruff "
                "version » en tête."
            )
            return
        try:
            base = self.contexte.commande("ruff", plan.version_ruff, self.unite.serie)
        except OutilIndisponible as manque:
            self.ignorer("Python", manque)
            return
        argv = argv_lint_coeur(base, plan)
        for debut in range(0, len(plan.python), LOT):
            lot = self.relatifs(plan.python[debut : debut + LOT])
            resultat = self.contexte.executer(argv + lot, cwd=self.unite.racine)
            if resultat.returncode not in (0, 1):
                self.rc = 2
                self.signaler(
                    f"ruff {plan.version_ruff} échoue (code "
                    f"{resultat.returncode}) : {derniere_ligne(resultat)}"
                )
                continue
            for ligne in resultat.stdout.splitlines():
                if ligne.strip():
                    self.dire(f"lint {ligne.strip()} (ruff {plan.version_ruff})")

    def javascript(self):
        plan = self.plan
        for chemin in plan.bibliotheques:
            self.dire(
                f"{self.relatif(chemin)} bibliothèque ou code généré : laissé tel quel."
            )
        if not plan.javascript:
            return
        if plan.tooling is None:
            self.dire(
                f"aucun outil JavaScript déclaré ({OUTILLAGE_JS} incomplet) : "
                f"{len(plan.javascript)} fichier(s) laissé(s) tel(s) quel(s)."
            )
            return
        paquets = lire_paquets(self.contexte.racine)
        hors = hors_plages(paquets, plan.tooling)
        if hors:
            self.rc = 2
            self.signaler(
                f"{hors} : mettre {PAQUETS_ESLINT} à jour ; JavaScript du cœur ignoré."
            )
            return
        try:
            base, dossier = self.contexte.commande_eslint(paquets)
        except OutilIndisponible as manque:
            self.ignorer("JavaScript", manque)
            return
        version = paquets["eslint"]
        indexes, divergents = self.etat_index(plan.javascript)
        if self.check:
            # Ce que le commit prendra : la version indexée d'un fichier
            # dont l'arbre de travail diffère de l'index.
            par_index = sorted(indexes & divergents)
            sur_disque = [f for f in plan.javascript if f not in par_index]
            self.eslint(base, dossier, sur_disque, version)
            for chemin in par_index:
                self.eslint_index(base, dossier, chemin, version)
            return
        avant = {f: empreinte(f) for f in plan.javascript}
        self.eslint(base, dossier, plan.javascript, version)
        for chemin in plan.javascript:
            if empreinte(chemin) == avant[chemin]:
                continue
            relatif = self.relatif(chemin)
            if chemin not in indexes:
                self.dire(f"{relatif} modifié (eslint {version} --fix)")
            elif chemin in divergents:
                self.dire(
                    f"{relatif} modifié (eslint {version} --fix) dans l'arbre de "
                    "travail seulement : sa version indexée porte d'autres "
                    "changements, à réindexer après relecture."
                )
            elif self.reindexer(chemin):
                self.dire(f"{relatif} modifié et réindexé (eslint {version} --fix)")

    def etat_index(self, fichiers):
        """(indexés, divergents) parmi FICHIERS : ceux que l'index porte
        modifiés, et ceux dont l'arbre de travail diffère de l'index ; deux
        ensembles vides hors de git."""
        if not self.unite.est_git:
            return set(), set()
        indexes = set(fichiers_indexes(self.unite, self.contexte))
        resultat = self.contexte.executer(
            ["git", "-C", self.unite.racine, "diff", "--name-only", "-z"],
            cwd=self.unite.racine,
        )
        if resultat.returncode != 0:
            raise Refus(
                f"git diff échoue dans {self.unite.racine} : {resultat.stderr.strip()}"
            )
        divergents = {
            os.path.join(self.unite.racine, n) for n in resultat.stdout.split("\0") if n
        }
        return indexes & set(fichiers), divergents & set(fichiers)

    def reindexer(self, chemin):
        """git add de CHEMIN, comme le hook lint-staged du cœur après
        eslint --fix : sinon le commit prend la version d'avant la
        correction. Faux, signalé, s'il échoue."""
        resultat = self.contexte.executer(
            ["git", "-C", self.unite.racine, "add", "--", self.relatif(chemin)],
            cwd=self.unite.racine,
        )
        if resultat.returncode == 0:
            return True
        self.rc = 2
        self.signaler(
            f"{self.relatif(chemin)} corrigé mais non réindexé : "
            f"{derniere_ligne(resultat)}"
        )
        return False

    def est_pos(self, chemin):
        return bool(RE_JS_POS_COEUR.match(self.relatif(chemin).replace(os.sep, "/")))

    def eslint(self, base, dossier, fichiers, version):
        """eslint sur FICHIERS tels qu'ils sont sur disque, par lots : ceux
        de la liste blanche, puis ceux des modules PoS en --no-ignore."""
        for pos in (False, True):
            groupe = [f for f in fichiers if self.est_pos(f) == pos]
            argv = argv_eslint_coeur(base, dossier, self.plan, self.check, pos)
            for debut in range(0, len(groupe), LOT):
                lot = groupe[debut : debut + LOT]
                resultat = self.contexte.executer(
                    argv + self.relatifs(lot), cwd=self.unite.racine
                )
                self.lire_eslint(resultat, version)

    def eslint_index(self, base, dossier, chemin, version):
        """eslint, sans correction, sur la version indexée de CHEMIN, que
        --stdin lui passe sous son nom."""
        (relatif,) = self.relatifs([chemin])
        contenu = self.contexte.executer(
            ["git", "-C", self.unite.racine, "show", f":{self.relatif(chemin)}"],
            cwd=self.unite.racine,
        )
        if contenu.returncode != 0:
            self.rc = 2
            self.signaler(
                f"{relatif} : version indexée illisible : {derniere_ligne(contenu)}"
            )
            return
        argv = argv_eslint_coeur(base, dossier, self.plan, True, self.est_pos(chemin))
        resultat = self.contexte.executer(
            argv + ["--stdin", "--stdin-filename", relatif],
            cwd=self.unite.racine,
            entree=contenu.stdout,
        )
        self.lire_eslint(resultat, version, " (version indexée)")

    def lire_eslint(self, resultat, version, origine=""):
        """Lit la sortie JSON d'eslint. Un fichier hors liste blanche est
        dit laissé tel quel. En --check, une erreur que --fix corrige rend
        1. Une erreur qu'il ne corrige pas, comme celles qui restent après
        lui, est un constat « lint » sans effet sur le code de retour,
        comme le lint Python du cœur. ORIGINE suit le nom du fichier."""
        try:
            rapports = json.loads(resultat.stdout) if resultat.returncode < 2 else None
        except ValueError:
            rapports = None
        if not isinstance(rapports, list):
            self.rc = 2
            self.signaler(
                f"eslint {version} échoue (code {resultat.returncode}) : "
                f"{derniere_ligne(resultat)}"
            )
            return
        for rapport in rapports:
            relatif = self.relatif(rapport.get("filePath", ""))
            messages = rapport.get("messages") or []
            if any(
                str(m.get("message", "")).startswith(ESLINT_IGNORE) for m in messages
            ):
                self.dire(
                    f"{relatif} hors de la liste blanche de _eslintignore : "
                    "laissé tel quel."
                )
                continue
            erreurs = [m for m in messages if m.get("severity") == 2]
            corrigeables = [m for m in erreurs if self.check and m.get("fix")]
            for message in erreurs:
                if message in corrigeables:
                    continue
                self.dire(
                    f"lint {relatif}{origine}:{message.get('line', 0)}:"
                    f"{message.get('column', 0)} "
                    f"{message.get('ruleId') or 'eslint'} : "
                    f"{message.get('message', '')} (eslint {version})"
                )
            if not corrigeables:
                continue
            self.rc = max(self.rc, 1)
            regles = sorted({m.get("ruleId") or "eslint" for m in corrigeables})
            roles = ["mise en page"] if "prettier/prettier" in regles else []
            autres = [r for r in regles if r != "prettier/prettier"]
            if autres:
                roles.append("lint " + ", ".join(autres))
            self.dire(
                f"{relatif}{origine} à reformater (eslint {version}, "
                f"{', '.join(roles)})"
            )


def hors_plages(paquets, tooling):
    """Les PAQUETS dont la version sort de la plage que fixe le
    _package.json de TOOLING, en une phrase ; "" s'il n'y en a aucun."""
    plages = plages_npm(tooling)
    hors = [
        f"{nom} {version} hors de « {plages[nom]} »"
        for nom, version in sorted(paquets.items())
        if nom in plages and satisfait(version, plages[nom]) is False
    ]
    if not hors:
        return ""
    return ", ".join(hors) + f" ({os.path.join(OUTILLAGE_JS, '_package.json')})"


def expliquer_coeur(plan, contexte):
    """Écrit sur la sortie ce qu'un passage ferait du cœur, langage par
    langage, sans rien lancer."""
    unite = plan.unite

    def dire(texte):
        print(texte, file=contexte.sortie)

    def etat(outil, version):
        return etat_outil(contexte.outils, outil, version)

    total = len(plan.python + plan.javascript + plan.bibliotheques + plan.autres)
    dire(contexte.nom(unite.racine))
    dire(f"  règle 0 — {LIBELLES_REGLE['0']}")
    dire(
        f"  série {unite.serie or 'inconnue'} ; {total} fichier(s) indexé(s) "
        "(git diff --cached) ou nommé(s)"
    )
    if plan.version_ruff:
        dire(
            f"    python       : ruff {plan.version_ruff}"
            f"{etat('ruff', plan.version_ruff)} — lint seul, en --check "
            "seulement, jamais formaté ni corrigé, sans effet sur le code de "
            f"retour ; config ruff.toml ; {len(plan.python)} fichier(s)"
        )
        if plan.non_activees:
            dire(
                "      extend-ignore (not enabled on runbot) : "
                + ",".join(plan.non_activees)
            )
        if plan.tolerees:
            dire(f"      tolérées dans {TESTS_COEUR} : " + ",".join(plan.tolerees))
    else:
        raison = (
            "ruff.toml sans « for ruff version »"
            if plan.ruff_toml
            else "pas de ruff.toml"
        )
        dire(f"    python       : rien ({raison}) ; {len(plan.python)} fichier(s)")
    if plan.tooling:
        try:
            paquets = lire_paquets(contexte.racine)
        except Refus as refus:
            dire(f"    javascript   : {refus}")
        else:
            version = paquets["eslint"]
            dire(
                f"    javascript   : eslint {version}"
                f"{etat('node-eslint', empreinte_paquets(paquets))} — "
                f"{OUTILLAGE_JS} : --fix par _eslintrc.json (prettier et les "
                "règles eslint qu'il active), liste blanche de _eslintignore, "
                "et static/ des modules PoS en --no-ignore comme le test_eslint "
                f"du cœur ; {len(plan.javascript)} fichier(s)"
            )
            dire(
                "      paquets : "
                + ", ".join(f"{n} {v}" for n, v in sorted(paquets.items()))
                + f" ({PAQUETS_ESLINT})"
            )
            hors = hors_plages(paquets, plan.tooling)
            if hors:
                dire(f"      refusés : {hors}")
    else:
        dire(
            f"    javascript   : rien ({OUTILLAGE_JS} incomplet) ; "
            f"{len(plan.javascript)} fichier(s)"
        )
    if plan.bibliotheques:
        dire(
            "      exclus (lib/, libs/, o_spreadsheet.js) : "
            f"{len(plan.bibliotheques)} fichier(s)"
        )
    dire(
        "    autres       : rien (XML, SCSS, po… : le cœur n'en déclare aucun "
        f"outil) ; {len(plan.autres)} fichier(s)"
    )


# ------------------------------------------------------------- prettier --

# La famille prettier d'un dépôt git séparé. TypeScript en est : un tel
# dépôt n'est formaté que sous la configuration prettier qu'il déclare.
EXTENSIONS_PRETTIER = (
    ".js",
    ".mjs",
    ".ts",
    ".tsx",
    ".css",
    ".scss",
    ".html",
    ".xml",
)
# Les noms que prettier cherche dans un dossier, dans son ordre : le
# premier présent gagne. Un package.json ne compte que s'il porte une clé
# « prettier ».
CONFIGS_PRETTIER = (
    "package.json",
    ".prettierrc",
    ".prettierrc.json",
    ".prettierrc.yaml",
    ".prettierrc.yml",
    ".prettierrc.json5",
    ".prettierrc.js",
    ".prettierrc.cjs",
    ".prettierrc.mjs",
    "prettier.config.js",
    "prettier.config.cjs",
    "prettier.config.mjs",
    ".prettierrc.toml",
)
IGNORE_PRETTIER = ".prettierignore"
PLUGIN_XML = "@prettier/plugin-xml"
# Une version npm figée : « 2.8.8 », « =2.8.8 », « ==2.8.8 », « v2.8.8 ».
RE_EXACTE_NPM = re.compile(r"\s*=*\s*v?(\d+\.\d+\.\d+)\s*")


def config_prettier(dossier):
    """La configuration prettier que DOSSIER porte lui-même, ou None."""
    for nom in CONFIGS_PRETTIER:
        chemin = os.path.join(dossier, nom)
        if not os.path.isfile(chemin):
            continue
        if nom == "package.json":
            donnees = lire_json(chemin)
            if not (isinstance(donnees, dict) and "prettier" in donnees):
                continue
        return chemin
    return None


def plus_proche(dossier, racine, trouver):
    """Le premier TROUVER(dossier) non vide de DOSSIER à RACINE incluse."""
    for courant in ancetres(dossier, racine):
        trouve = trouver(courant)
        if trouve:
            return trouve
    return None


def ignore_prettier(dossier):
    chemin = os.path.join(dossier, IGNORE_PRETTIER)
    return chemin if os.path.isfile(chemin) else None


def dependances_prettier(dossier):
    """(package.json, {paquet: spec}) si le package.json de DOSSIER nomme
    prettier dans ses devDependencies : prettier, et le plugin XML s'il
    y est ; None sinon."""
    chemin = os.path.join(dossier, "package.json")
    donnees = lire_json(chemin) if os.path.isfile(chemin) else None
    dev = donnees.get("devDependencies") if isinstance(donnees, dict) else None
    if not isinstance(dev, dict) or "prettier" not in dev:
        return None
    return chemin, {
        nom: str(dev[nom]) for nom in ("prettier", PLUGIN_XML) if nom in dev
    }


def exacte_npm(spec):
    """La version d'une spec npm figée (« ==2.8.8 »), None pour une plage."""
    trouve = RE_EXACTE_NPM.fullmatch(str(spec or ""))
    return trouve.group(1) if trouve else None


@dataclasses.dataclass
class ZonePrettier:
    """Les fichiers qu'une configuration prettier déclarée régit, et le
    prettier qui la lit."""

    config: str
    ignore: str | None
    # {paquet: version exacte} ; {} : le prettier d'ERPLibre.
    paquets: dict
    # Le package.json qui fige la version, None pour celle d'ERPLibre.
    source: str | None = None
    # La plage non figée de prettier dans ce package.json.
    plage: str | None = None
    # La raison de laisser la zone telle quelle, avant tout outil.
    refus: str | None = None
    fichiers: list = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class PlanPrettier:
    unite: Unite
    zones: list
    # Les fichiers qu'aucune configuration déclarée ne régit.
    sans_config: list
    # node_modules d'ERPLibre, None sans prettier.
    erplibre: PrettierInstalle | None


def zone_prettier(config, unite, erplibre):
    """La ZonePrettier de CONFIG : son .prettierignore le plus proche et la
    version que fige le package.json le plus proche qui nomme prettier,
    sans remonter au-dessus de l'unité."""
    dossier = os.path.dirname(config)
    zone = ZonePrettier(
        config=config,
        ignore=plus_proche(dossier, unite.racine, ignore_prettier),
        paquets={},
    )
    trouve = plus_proche(dossier, unite.racine, dependances_prettier)
    if trouve is None:
        return zone
    source, specs = trouve
    relatif = os.path.relpath(source, unite.racine)
    exacte = exacte_npm(specs["prettier"])
    if exacte is None:
        zone.plage = specs["prettier"]
        if erplibre and satisfait(erplibre.version, zone.plage) is False:
            zone.refus = (
                f"prettier « {zone.plage} » dans {relatif} exclut celui "
                f"d'ERPLibre ({erplibre.version}) : y figer une version exacte"
            )
        return zone
    zone.source = source
    zone.paquets = {"prettier": exacte}
    plugin = exacte_npm(specs.get(PLUGIN_XML))
    if plugin:
        zone.paquets[PLUGIN_XML] = plugin
    return zone


def planifier_prettier(unite, contexte):
    fichiers, _ = lister_fichiers(unite, contexte, EXTENSIONS_PRETTIER)
    erplibre = prettier_installe(os.path.join(contexte.racine, "node_modules"))
    configs, zones, sans_config = {}, {}, []
    for chemin in fichiers:
        dossier = os.path.dirname(chemin)
        if dossier not in configs:
            configs[dossier] = plus_proche(dossier, unite.racine, config_prettier)
        config = configs[dossier]
        if config is None:
            sans_config.append(chemin)
            continue
        if config not in zones:
            zones[config] = zone_prettier(config, unite, erplibre)
        zones[config].fichiers.append(chemin)
    return PlanPrettier(
        unite=unite,
        zones=sorted(zones.values(), key=lambda z: z.config),
        sans_config=sans_config,
        erplibre=erplibre,
    )


def version_zone(zone, plan):
    if zone.paquets:
        return zone.paquets["prettier"]
    return plan.erplibre.version if plan.erplibre else "?"


def argv_prettier(base, zone, plugin, check):
    """prettier sous la seule configuration déclarée, sans aucune option
    de style d'ERPLibre. --config nomme celle que le plan a retenue : la
    recherche propre à prettier, dont les noms changent d'une version
    majeure à l'autre, ne peut en prendre une autre.

    Le plugin XML va à tous les fichiers : sans lui, prettier 3 avertit
    des options xml* d'une configuration, et prettier 2 le charge de
    toute façon depuis son propre node_modules."""
    argv = base + ["--config", zone.config]
    if zone.ignore:
        argv += ["--ignore-path", zone.ignore]
    if plugin:
        argv += ["--plugin", plugin]
    return argv + ["--list-different" if check else "--write"]


class TraitementPrettier:
    """Applique ou vérifie le plan prettier d'un dépôt séparé ; executer
    rend le code de retour : 1 en --check si un fichier changerait, 2
    pour une zone refusée, un outil absent ou qui échoue."""

    def __init__(self, plan, contexte, check):
        self.plan = plan
        self.unite = plan.unite
        self.contexte = contexte
        self.check = check
        self.rc = 0
        self.nom = contexte.nom(plan.unite.racine)

    def dire(self, message):
        print(f"{self.nom} : {message}", file=self.contexte.sortie)

    def signaler(self, message):
        print(f"{self.nom} : {message}", file=self.contexte.erreurs)

    def relatif(self, chemin):
        return os.path.relpath(chemin, self.unite.racine)

    def executer(self):
        for zone in self.plan.zones:
            self.zone(zone)
        if self.plan.sans_config:
            self.dire(
                f"{len(self.plan.sans_config)} fichier(s) sans configuration "
                "prettier déclarée : laissé(s) tel(s) quel(s), jamais aux "
                "options d'ERPLibre."
            )
        return self.rc

    def zone(self, zone):
        config = self.relatif(zone.config)
        if zone.refus:
            self.signaler(f"{zone.refus} ; zone {config} ignorée.")
            self.rc = 2
            return
        try:
            base, plugin = self.contexte.commande_prettier(zone.paquets)
        except OutilIndisponible as manque:
            self.signaler(
                f"{manque} ; zone {config} ignorée. Pour installer : {manque.commande}"
            )
            self.rc = 2
            return
        version = version_zone(zone, self.plan)
        avant = {f: empreinte(f) for f in zone.fichiers}
        argv = argv_prettier(base, zone, plugin, self.check)
        for debut in range(0, len(zone.fichiers), LOT):
            lot = zone.fichiers[debut : debut + LOT]
            self.lancer(argv + self.relatifs(lot), version)
        if self.check:
            return
        for chemin in zone.fichiers:
            if empreinte(chemin) != avant[chemin]:
                self.dire(
                    f"{self.relatif(chemin)} modifié (prettier {version}, mise en page)"
                )

    def relatifs(self, chemins):
        """Relatifs à la racine de l'unité, jamais pris pour une option."""
        resultat = []
        for chemin in chemins:
            relatif = self.relatif(chemin)
            resultat.append(
                os.path.join(".", relatif) if relatif.startswith("-") else relatif
            )
        return resultat

    def lancer(self, argv, version):
        resultat = self.contexte.executer(argv, cwd=self.unite.racine)
        if resultat.returncode == 0:
            return
        # prettier 3 rend 1 pour une erreur comme pour un fichier à
        # reprendre : une ligne « [error] » est un échec, un « [warn] » non.
        erreur = "\n".join(
            ligne
            for ligne in resultat.stderr.splitlines()
            if ligne.startswith("[error]")
        )
        if self.check and resultat.returncode == 1:
            # --list-different : un fichier à reprendre par ligne, tel
            # qu'il a été nommé.
            self.rc = max(self.rc, 1)
            for ligne in resultat.stdout.splitlines():
                if ligne.strip():
                    self.dire(
                        f"{os.path.normpath(ligne.strip())} à reformater "
                        f"(prettier {version}, mise en page)"
                    )
            if not erreur:
                return
        self.rc = 2
        sortie = erreur or (resultat.stderr or resultat.stdout).strip()
        self.signaler(
            f"prettier {version} échoue (code {resultat.returncode}) : {sortie}"
        )


def expliquer_prettier(plan, contexte):
    """Écrit sur la sortie ce qu'un passage ferait de la famille prettier
    d'un dépôt séparé, zone par zone, sans rien lancer."""
    unite = plan.unite

    def dire(texte):
        print(texte, file=contexte.sortie)

    installe = getattr(contexte.outils, "est_installe", None)
    total = sum(len(z.fichiers) for z in plan.zones) + len(plan.sans_config)
    dire(contexte.nom(unite.racine))
    dire(
        "  prettier — dépôt séparé : la configuration prettier qu'il déclare, "
        "sans aucune option d'ERPLibre ; rien sans elle"
    )
    dire(
        f"  {total} fichier(s) {', '.join(e[1:] for e in EXTENSIONS_PRETTIER)} "
        "(git, suivis et non suivis)"
    )
    for zone in plan.zones:
        version = version_zone(zone, plan)
        etat = ""
        if plan.erplibre and plan.erplibre.satisfait(zone.paquets):
            etat = " (node_modules d'ERPLibre)"
        elif zone.paquets and installe is not None:
            cle = empreinte_paquets(zone.paquets)
            etat = " (en cache)" if installe("node-prettier", cle) else " (à installer)"
        if zone.source:
            origine = f"figée par {os.path.relpath(zone.source, unite.racine)}"
        else:
            origine = "celle d'ERPLibre, aucun package.json ne la fige"
        ignore = os.path.relpath(zone.ignore, unite.racine) if zone.ignore else "aucun"
        dire(
            f"    zone {os.path.relpath(zone.config, unite.racine)} : prettier "
            f"{version}{etat} — version {origine} ; ignore {ignore} ; "
            f"{len(zone.fichiers)} fichier(s)"
        )
        if PLUGIN_XML in zone.paquets:
            dire(f"      plugin XML : {zone.paquets[PLUGIN_XML]}, figé aussi")
        if zone.plage:
            dire(f"      plage « {zone.plage} » non figée")
        if zone.refus:
            dire(f"      refusée : {zone.refus}")
    if not plan.zones:
        config = config_prettier(unite.racine)
        dire(
            "    configuration à la racine : "
            + (os.path.relpath(config, unite.racine) if config else "aucune")
        )
    if plan.sans_config:
        dire(
            f"    sans configuration : {len(plan.sans_config)} fichier(s) "
            "laissé(s) tel(s) quel(s), jamais aux options d'ERPLibre"
        )


# ---------------------------------------------------------------- texte --


def formater_texte_oca(
    texte,
    serie=None,
    nom_fichier="module.py",
    outils=None,
    racine=RACINE,
    profil=None,
):
    """Rend TEXTE formaté au profil OCA : imports triés, puis ruff format.

    nom_fichier règle ce qui dépend du nom (un __init__.py garde l'ordre de
    ses imports). La série vient de SERIE, sinon de .odoo-version. Lève
    Refus (série inconnue), OutilIndisponible (ruff du profil absent) ou
    ErreurFormatage (texte que ruff refuse, une erreur de syntaxe).
    """
    serie = serie or lire_odoo_version(racine)
    if not serie:
        raise Refus("série Odoo introuvable : ni serie, ni .odoo-version")
    cible, _ = cible_python(serie, racine)
    profil = profil or os.path.join(racine, PROFIL_OCA)
    outils = outils or LocalisateurOutils(racine=racine)
    base = outils.commande("ruff", version_oca(profil), serie)
    commun = [
        "--config",
        profil,
        "--target-version",
        cible,
        "--no-cache",
        "--stdin-filename",
        nom_fichier,
    ]
    # Un dossier vide pour cwd : ruff y fixe la racine du projet, et rien
    # n'y passe pour un module de première partie.
    with tempfile.TemporaryDirectory() as vide:
        for argv in (
            ["check", *commun, "--select", "I", "--fix", "--exit-zero", "-"],
            ["format", *commun, "-"],
        ):
            resultat = lancer(base + argv, cwd=vide, entree=texte)
            if resultat.returncode != 0:
                raise ErreurFormatage(resultat.stderr.strip())
            texte = resultat.stdout
    return texte


# ------------------------------------------------------------------ CLI --


def traiter(chemins, contexte, check=False, explain=False):
    """Formate, vérifie ou explique CHEMINS ; rend le code de retour."""
    try:
        unites = regrouper(chemins, contexte)
    except Refus as refus:
        print(f"format_addon : {refus}", file=contexte.erreurs)
        return 2
    rc = 0
    for unite in unites:
        if unite.nature == "coeur":
            passes = [passe_coeur]
        else:
            passes = [passe_python]
            if unite.separe:
                passes.append(passe_prettier)
        for passe in passes:
            try:
                rc = max(rc, passe(unite, contexte, check, explain))
            except Refus as refus:
                print(f"format_addon : {refus}", file=contexte.erreurs)
                rc = 2
    return rc


def passe_coeur(unite, contexte, check, explain):
    plan = planifier_coeur(unite, contexte)
    if explain:
        expliquer_coeur(plan, contexte)
        if not check:
            return 0
    return TraitementCoeur(plan, contexte, check).executer()


def passe_python(unite, contexte, check, explain):
    # Un dépôt séparé dont l'appel ne nomme que d'autres fichiers (format.sh
    # lui passe son JS à part) : rien de Python à faire ni à dire.
    if unite.separe and not unite.nomme(EXTENSIONS):
        return 0
    plan = planifier(unite, contexte)
    executeur = Executeur(plan, contexte, check)
    if explain:
        expliquer(plan, contexte, executeur)
        if not check:
            return 0
    return executeur.executer()


def passe_prettier(unite, contexte, check, explain):
    if not unite.nomme(EXTENSIONS_PRETTIER):
        return 0
    plan = planifier_prettier(unite, contexte)
    if explain:
        expliquer_prettier(plan, contexte)
        if not check:
            return 0
    return TraitementPrettier(plan, contexte, check).executer()


def main(argv=None, contexte=None):
    parser = argparse.ArgumentParser(
        prog="format_addon.py",
        description=(
            "Formate des dépôts d'addons, et tout dépôt git séparé du "
            "checkout ERPLibre, selon la norme que chacun déclare "
            "(.pre-commit-config.yaml, configuration ruff), à la version "
            "d'outil qu'il fige ; le JS, TS, CSS, SCSS, HTML et XML d'un "
            "dépôt séparé, par la configuration prettier qu'il déclare ; du "
            "cœur odoo<v>/odoo, les seuls fichiers indexés ou nommés, par "
            "l'outil qu'il déclare."
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="ne rien écrire ; code 1 si un fichier changerait",
    )
    parser.add_argument(
        "--explain",
        action="store_true",
        help="dire, par unité, la règle, l'outil, la config et la cible ; "
        "ne formate rien (sauf avec --check, qui vérifie aussi)",
    )
    parser.add_argument(
        "--sans-installation",
        action="store_true",
        help="n'installer aucun outil : une zone dont l'outil manque au "
        "cache est ignorée (code 2), sans repli",
    )
    parser.add_argument(
        "--serie",
        help="série Odoo (18.0) d'un chemin qui ne la porte pas ; "
        "défaut : .odoo-version",
    )
    parser.add_argument("chemins", nargs="+", metavar="CHEMIN")
    args = parser.parse_args(argv)
    if args.serie and not re.fullmatch(r"\d+\.\d+", args.serie):
        parser.error(f"--serie attend une série comme 18.0, pas {args.serie}")
    if contexte is None:
        contexte = Contexte(installer=not args.sans_installation)
    elif args.sans_installation:
        contexte.installer = False
        if hasattr(contexte.outils, "installer"):
            contexte.outils.installer = False
    contexte.serie = args.serie or contexte.serie
    return traiter(args.chemins, contexte, check=args.check, explain=args.explain)


if __name__ == "__main__":
    sys.exit(main())
