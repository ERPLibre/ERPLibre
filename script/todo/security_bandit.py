#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Bandit : l'analyse statique de sécurité du code Python, et ses rapports.

Bandit lit chaque fichier `.py` d'une cible, en construit l'arbre syntaxique
et y applique ses tests (B101 à B7xx) : appel de shell, désérialisation,
mot de passe écrit en dur, SQL composé à la main. Chaque constat porte une
sévérité et une confiance, chacune LOW, MEDIUM ou HIGH. Ce module pose
Bandit, lance l'analyse d'un module Odoo, d'un dépôt d'addons, du dossier
`script/` d'ERPLibre ou d'un chemin choisi, puis lit le rapport JSON :
résumé, constats filtrés, détail d'un constat, comparaison de deux
analyses, export Markdown.

Bandit lit le code sur place et n'envoie rien sur le réseau ; seule son
installation en a besoin, et son plan s'affiche avant la question. Le code
analysé n'est jamais modifié : aucun `# nosec` n'est ajouté.

La ligne de commande s'en tient aux options présentes de 1.6.2 (Debian 12,
Ubuntu 24.04) à la série 1.9 : `-r`, `-f json`, `-o`, `-x`, `-s`, `--ini`,
`-c`. Aucun filtre de niveau n'est passé : le rapport garde tout, et le
filtre se fait à la lecture, ce qui garde deux analyses comparables.

Bandit sort en 0 sans constat, en 1 avec au moins un constat, en 2 sur une
erreur d'usage ou de configuration. Un fichier qu'il n'a pas pu lire ne
change pas ce code : il va dans `errors[]` du rapport, que le résumé
affiche.

Un `.bandit` de la cible fixe des options de la ligne de commande : à
partir de 1.7, le niveau et la confiance minimum, une référence qui tait
les constats connus, les tests lancés. Bandit le lit sans le dire ; ici,
ses options s'affichent et il n'est lu qu'avec l'accord de l'utilisateur.
`--ini` est toujours passé, vers ce `.bandit` ou vers un fichier neutre du
dossier d'exécution, et Bandit ne cherche alors aucun `.bandit` lui-même.

`-x` REMPLACE la liste d'exclusion par défaut de Bandit (1.6 n'en a pas) :
EXCLUSIONS la reprend donc, sous forme de motifs, avec ce qui ne doit
jamais être lu
(tests, environnements virtuels, node_modules). Bandit compare chaque
entrée de `-x` au chemin par fnmatch ET par inclusion de sous-chaîne : un
mot nu comme `tests` écarterait aussi `contests.py`, d'où les motifs
`*/tests/*`. L'analyse tourne DANS le dossier de la cible, qui vaut « . » :
les chemins du rapport sont relatifs à la cible, et le motif `*/x/*`
s'applique aux sous-dossiers sans dépendre de l'endroit où la cible vit.

Les fonctions du haut sont pures, pour se tester sans Bandit ; le mixin du
bas porte le dialogue.
"""

import configparser
import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter, namedtuple

import click

from script.todo import security_tools, todo_install
from script.todo.security_gitleaks import depots_project_list
from script.todo.todo_i18n import t

OUTIL = "bandit"
BINAIRE = "bandit"
NOM_TABLEAU = "Bandit"
URL_PROJET = "https://github.com/PyCQA/bandit"
# Debian et Ubuntu livrent `python3-bandit`, qui porte /usr/bin/bandit, et
# le métapaquet `bandit`, qui en dépend sans version : installer ou mettre à
# jour ce dernier laisse `python3-bandit` à sa version, d'où le nom du vrai
# paquet. openSUSE ne livre que `python3-bandit`. Toutes les versions de
# distribution n'ont pas le paquet : `paquet_disponible` interroge le
# gestionnaire avant qu'un plan soit proposé, et pip prend le relais sans
# paquet.
PAQUETS = {
    "apt-get": ["python3-bandit"],
    "dnf": ["bandit"],
    "pacman": ["bandit"],
    "zypper": ["python3-bandit"],
}
FORMULE_BREW = "bandit"
PAQUET_PIP = "bandit"
# Le code 0 dit que le paquet est proposé par un dépôt configuré, sans
# dépendre de la langue de la sortie. Chaque commande lit les index déjà
# présents sur la machine et n'ouvre pas le réseau : `-C` (cache seul) pour
# dnf, `--no-refresh` pour zypper ; apt-cache et `pacman -Si` ne lisent que
# le local. Un index absent donne faux, et pip prend le relais.
DISPONIBILITE = {
    "apt-get": ["apt-cache", "show", "python3-bandit"],
    "dnf": ["dnf", "-q", "-C", "info", "bandit"],
    "pacman": ["pacman", "-Si", "bandit"],
    "zypper": [
        "zypper",
        "--no-refresh",
        "--non-interactive",
        "--quiet",
        "search",
        "--match-exact",
        "python3-bandit",
    ],
}
# dnf charge ses métadonnées en cache avant de répondre.
DELAI_DISPONIBILITE = 120
# Les préfixes d'un binaire posé par un gestionnaire de paquets ou Homebrew :
# lui seul se met à jour par ce gestionnaire.
PREFIXES_SYSTEME = ("/usr/", "/opt/homebrew/", "/home/linuxbrew/")

NOM_MANIFESTE = "bandit-run.json"
NOM_RAPPORT = "bandit-report.json"
NOM_MARKDOWN = "bandit-report.md"
NOM_INI = ".bandit"
# Le `--ini` d'une analyse sans `.bandit` : une section [bandit] vide, que
# Bandit lit sans erreur et dont il ne tire aucune option.
NOM_INI_NEUTRE = "bandit-neutral.ini"
CONTENU_INI_NEUTRE = "[bandit]\n"
NOM_PYPROJECT = "pyproject.toml"
# Une ligne par dépôt, chemin relatif à la racine d'ERPLibre (Google Repo).
PROJECT_LIST = os.path.join(".repo", "project.list")
DOSSIER_SCRIPTS = "script"
FICHIERS_MANIFESTE = ("__manifest__.py", "__openerp__.py")
# La première version dont `-c` lit un `.toml` (section [tool.bandit]) ;
# une version plus ancienne, ou illisible, ne reçoit pas `-c pyproject.toml`.
VERSION_TOML = (1, 7, 4)
_SECTION_TOML = re.compile(r"^\s*\[tool\.bandit\]\s*$", re.MULTILINE)

# Les exclusions par défaut de Bandit (`.svn`, `CVS`, `.bzr`, `.hg`, `.git`,
# `__pycache__`, `.tox`, `.eggs`, `*.egg`) en motifs, puis celles qu'ajoute
# ce module.
EXCLUSIONS = (
    "*/.svn/*",
    "*/CVS/*",
    "*/.bzr/*",
    "*/.hg/*",
    "*/.git/*",
    "*/.tox/*",
    "*/.eggs/*",
    "*.egg/*",
    "*/__pycache__/*",
    "*/tests/*",
    "*/.venv*",
    "*/node_modules/*",
)

NIVEAUX = ("HIGH", "MEDIUM", "LOW", "UNDEFINED")
RANG = {"UNDEFINED": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3}
# Ce qu'on tape pour un niveau minimum.
SAISIES_NIVEAU = {
    "h": "HIGH",
    "high": "HIGH",
    "m": "MEDIUM",
    "medium": "MEDIUM",
    "l": "LOW",
    "low": "LOW",
}
# Les tests du mot de passe écrit en dur : leur code porte le secret, que
# l'affichage masque et que l'export ne reprend jamais.
TESTS_SECRETS = ("B105", "B106", "B107")
_ID_TEST = re.compile(r"B\d{3}")
_NOM_MODULE = re.compile(r"[A-Za-z0-9_]+")
_LIGNE_CODE = re.compile(r"^(\d+)[ \t]?(.*)$")
# Une chaîne Python, ligne par ligne : triple guillemet fermé, triple
# guillemet ouvert jusqu'au bout de la ligne (le groupe `ouvert` : une
# chaîne qui continue sur les lignes suivantes), puis guillemet simple
# fermé, puis ouvert.
_CHAINE = re.compile(
    r'""".*?"""|'
    r"'''.*?'''|"
    r"(?P<ouvert>\"\"\"|''').*$|"
    r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[\"'].*$"
)
# Bandit écrit « Possible hardcoded password: '<valeur>' » sans échapper la
# valeur : tout ce qui suit le premier guillemet est masqué, une apostrophe
# dans le mot de passe comprise.
_APRES_GUILLEMET = re.compile(r"[\"'].*$", re.DOTALL)
MASQUE = '"***"'
# Les caractères de contrôle C0 et C1 (la tabulation exceptée) et ceux qui
# renversent le sens d'affichage : le code et les noms de fichiers viennent
# du dépôt analysé, et une séquence d'échappement imprimée telle quelle
# pilote le terminal.
_CONTROLE = re.compile(
    "[\x00-\x08\x0a-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e"
    "\u2066-\u2069]"
)

ETAT_PROPRE = "clean"
ETAT_CONSTATS = "findings"
ETAT_ECHEC = "failed"

TYPE_MODULE = "module"
TYPE_DEPOT = "repository"
TYPE_SCRIPTS = "scripts"
TYPE_CHEMIN = "path"

# Au-delà, une liste de modules ou de dépôts demande un filtre plus précis.
CHOIX_MAX = 60
CONSTATS_CITES = 3

Constat = namedtuple(
    "Constat",
    (
        "fichier",
        "ligne",
        "plage",
        "colonne",
        "severite",
        "confiance",
        "test_id",
        "test_nom",
        "texte",
        "cwe",
        "lien_cwe",
        "plus_info",
        "code",
    ),
)


# --- Installation ----------------------------------------------------------


INSTALLATION = security_tools.Installation(
    "Bandit",
    BINAIRE,
    paquets=PAQUETS,
    brew=FORMULE_BREW,
    pip=PAQUET_PIP,
    url=URL_PROJET,
)
# La même installation sans paquet : `SecurityToolMixin._secu_installer`
# passe alors directement à pip, dans le venv dédié.
INSTALLATION_SANS_PAQUET = security_tools.Installation(
    "Bandit", BINAIRE, pip=PAQUET_PIP, url=URL_PROJET
)


def paquet_disponible(famille=None, plateforme=None, executer=None):
    """Le gestionnaire de paquets de cette machine propose-t-il Bandit ?

    Sur macOS, Homebrew a la formule : vrai. Sous Linux, la commande de
    DISPONIBILITE de la famille doit sortir en 0 ; une famille inconnue,
    une commande absente ou trop lente donnent faux. `executer(commande)`
    rend (code, sortie).
    """
    plateforme = plateforme or sys.platform
    if plateforme == "darwin":
        return True
    famille = famille or todo_install.family()
    commande = DISPONIBILITE.get(famille)
    if not commande:
        return False
    executer = executer or (
        lambda c: security_tools.sortie(c, timeout=DELAI_DISPONIBILITE)
    )
    code, _ = executer(commande)
    return code == 0


def plan_mise_a_jour(famille=None, plateforme=None, which=None):
    """Les étapes qui mettent Bandit à jour par le gestionnaire de paquets.

    apt-get, pacman et zypper mettent à jour par leur commande
    d'installation ; dnf et Homebrew demandent leur verbe `upgrade`. Vide
    si aucun chemin connu.
    """
    which = which or shutil.which
    plateforme = plateforme or sys.platform
    if plateforme == "darwin":
        return [["brew", "upgrade", FORMULE_BREW]] if which("brew") else []
    famille = famille or todo_install.family()
    if famille == "dnf":
        return [["sudo", "dnf", "upgrade", "-y", *PAQUETS["dnf"]]]
    return security_tools.plan_paquets(
        PAQUETS, famille=famille, plateforme=plateforme, which=which
    )


def origine(chemin, base=None):
    """D'où vient le binaire : "venv" (le venv dédié, mis à jour par pip),
    "systeme" (un gestionnaire de paquets ou Homebrew), ou "" quand ni
    l'un ni l'autre ne le possède."""
    # Le chemin tel quel décide du venv, que résoudre un lien ferait
    # quitter ; le chemin résolu décide du système.
    venv = os.path.abspath(security_tools.chemin_venv(base)) + os.sep
    if os.path.abspath(chemin).startswith(venv):
        return "venv"
    if os.path.realpath(chemin).startswith(PREFIXES_SYSTEME):
        return "systeme"
    return ""


def lire_version(texte):
    """La version de la sortie de `bandit --version` (« bandit 1.9.4 »,
    suivi de la version de Python), ou None."""
    return security_tools.version(texte)


# --- Commande --------------------------------------------------------------


def lire_skips(texte):
    """Les identifiants de test tapés, séparés par des virgules ou des
    espaces, en majuscules et sans doublon ; [] pour une saisie vide. Lève
    ValueError sur ce qui n'est pas un identifiant `Bnnn`."""
    tests = []
    for mot in re.split(r"[,\s]+", (texte or "").strip()):
        if not mot:
            continue
        mot = mot.upper()
        if not _ID_TEST.fullmatch(mot):
            raise ValueError(mot)
        if mot not in tests:
            tests.append(mot)
    return tests


def commande_scan(
    rapport,
    source=".",
    exclusions=EXCLUSIONS,
    skips=(),
    ini="",
    config="",
    bandit=BINAIRE,
):
    """La commande d'une analyse, en liste d'arguments.

    `rapport` est un chemin absolu : la commande tourne dans le dossier de
    la cible, et `source` est « . » ou un fichier de ce dossier, préfixé de
    `./` pour qu'un nom en `-` ne se lise pas comme une option. `ini` et
    `config` sont des chemins absolus, vides pour s'en passer. Lève
    ValueError sur une exclusion qui porte une virgule, que Bandit
    couperait en deux.
    """
    if any("," in motif for motif in exclusions):
        raise ValueError(exclusions)
    if source != "." and not source.startswith("./"):
        source = f"./{source}"
    commande = [
        bandit,
        "-r",
        "-f",
        "json",
        "-o",
        rapport,
        "-x",
        ",".join(exclusions),
    ]
    if skips:
        commande += ["-s", ",".join(skips)]
    if ini:
        commande += ["--ini", ini]
    if config:
        commande += ["-c", config]
    commande.append(source)
    return commande


def issue(code, rapport_valide):
    """L'état d'une analyse : ETAT_PROPRE sur 0, ETAT_CONSTATS sur 1, tous
    deux avec un rapport lisible ; ETAT_ECHEC sinon (2 sur une erreur de
    configuration, 1 sans rapport sur une exception de Bandit)."""
    if not rapport_valide:
        return ETAT_ECHEC
    if code == 0:
        return ETAT_PROPRE
    if code == 1:
        return ETAT_CONSTATS
    return ETAT_ECHEC


def fichiers_ini(dossier, source="."):
    """Les `.bandit` que Bandit trouvera sous la cible, chemins relatifs à
    `dossier`, triés. Bandit parcourt toute la cible, dossiers exclus
    compris, et refuse de démarrer s'il en trouve plus d'un sans `--ini`.
    Une cible fichier n'en a aucun."""
    depart = os.path.join(dossier, source)
    if not os.path.isdir(depart):
        return []
    trouves = []
    for racine_walk, _, noms in os.walk(depart):
        if NOM_INI in noms:
            trouves.append(
                os.path.relpath(os.path.join(racine_walk, NOM_INI), dossier)
            )
    return sorted(trouves)


def options_ini(chemin):
    """Les options de la section [bandit] d'un `.bandit`, lues comme Bandit
    les lit (configparser, interpolation comprise) ; {} quand le fichier,
    la section ou une valeur ne se lit pas, cas où Bandit n'en tire rien
    non plus."""
    lecteur = configparser.ConfigParser()
    try:
        with open(chemin, encoding="utf-8", errors="replace") as fichier:
            lecteur.read_string(fichier.read())
        return dict(lecteur.items("bandit"))
    except (OSError, configparser.Error, KeyError, TypeError):
        return {}


def config_pyproject(dossier):
    """Le `pyproject.toml` à la racine de la cible quand il porte une
    section `[tool.bandit]`, sinon "". Bandit ne le lit que par `-c`."""
    chemin = os.path.join(dossier, NOM_PYPROJECT)
    try:
        with open(chemin, encoding="utf-8", errors="replace") as fichier:
            texte = fichier.read()
    except OSError:
        return ""
    return chemin if _SECTION_TOML.search(texte) else ""


def lit_le_toml(version):
    """`-c pyproject.toml` est-il compris par cette version ?"""
    return version is not None and version >= VERSION_TOML


# --- Cibles ----------------------------------------------------------------


def depots_addons(chemins):
    """Les chemins de `.repo/project.list` qui sont des dépôts d'addons :
    un composant `addons` dans le chemin (`odooXX.0/addons/<dépôt>`)."""
    return [
        c for c in chemins if "addons" in c.replace("\\", "/").split("/")[:-1]
    ]


def depots_par_dossier(racine):
    """Les dépôts d'addons trouvés sans `.repo/project.list` : les dossiers
    de `addons/` et de `odoo*/addons/`, relatifs à `racine`, triés."""
    trouves = []
    for motif in ("addons", os.path.join("odoo*", "addons")):
        for chemin in glob.glob(os.path.join(racine, motif, "*", "")):
            trouves.append(os.path.relpath(chemin, racine))
    return sorted(set(trouves))


def est_module(dossier):
    """Le dossier est-il un module Odoo (un manifeste à sa racine) ?"""
    return any(
        os.path.isfile(os.path.join(dossier, nom))
        for nom in FICHIERS_MANIFESTE
    )


def modules_de(dossier):
    """Les noms des modules Odoo de `dossier`, triés ; le dépôt lui-même
    n'en fait pas partie."""
    try:
        noms = os.listdir(dossier)
    except OSError:
        return []
    return sorted(
        nom
        for nom in noms
        if not nom.startswith(".") and est_module(os.path.join(dossier, nom))
    )


def nom_module_valide(nom):
    return bool(_NOM_MODULE.fullmatch(nom or ""))


def chercher_modules(racine, depots, nom):
    """Les modules nommés `nom` dans `depots`, en chemins relatifs à
    `racine` ; à défaut de nom exact, ceux dont le nom le contient, sans
    égard à la casse."""
    exacts, proches = [], []
    cherche = nom.lower()
    for depot in depots:
        for module in modules_de(os.path.join(racine, depot)):
            chemin = os.path.join(depot, module)
            if module == nom:
                exacts.append(chemin)
            elif cherche in module.lower():
                proches.append(chemin)
    return exacts or proches


def chemin_saisi_valide(texte):
    """Un chemin tapé est-il acceptable ? Non vide, sans `-` en tête qui se
    lirait comme une option, sans retour à la ligne."""
    return bool(
        texte
        and not texte.startswith("-")
        and "\n" not in texte
        and "\r" not in texte
        and "\0" not in texte
    )


def cible(chemin, base, genre=TYPE_CHEMIN):
    """La cible d'une analyse : {"chemin", "dossier", "source", "type"}.

    `chemin` est relatif à `base` ou absolu ; `dossier` est le dossier où
    Bandit tourne, `source` ce qu'il y lit : « . » pour un dossier, le nom
    du fichier pour un fichier seul.
    """
    absolu = os.path.normpath(os.path.join(base, os.path.expanduser(chemin)))
    if os.path.isfile(absolu):
        return {
            "chemin": chemin,
            "dossier": os.path.dirname(absolu),
            "source": os.path.basename(absolu),
            "type": genre,
        }
    return {"chemin": chemin, "dossier": absolu, "source": ".", "type": genre}


# --- Rapport ---------------------------------------------------------------


def _entier(valeur, defaut=0):
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return defaut


def _texte(valeur):
    """`valeur` en chaîne, "" pour None."""
    return "" if valeur is None else str(valeur)


def _niveau(valeur):
    valeur = _texte(valeur).upper()
    return valeur if valeur in RANG else "UNDEFINED"


def chemin_relatif(nom):
    """Le chemin d'un fichier du rapport sans ses `./` de tête : Bandit en
    ajoute un, deux pour un fichier nommé seul."""
    nom = _texte(nom)
    while nom.startswith("./"):
        nom = nom[2:]
    return nom


def affichable(texte):
    """`texte` sur une ligne, chaque caractère de _CONTROLE remplacé par
    `?` : ce qui vient du code analysé s'imprime sans piloter le
    terminal."""
    return _CONTROLE.sub("?", _texte(texte))


def constat_depuis(brut):
    """Un Constat d'une entrée de `results[]` ; None si ce n'est pas un
    dict. `issue_cwe` et `col_offset` manquent jusqu'à 1.7.0, et
    `more_info` en 1.6 : le constat porte alors 0, None et "". Une colonne
    négative (la valeur par défaut de Bandit) vaut None.

    Pour les tests de TESTS_SECRETS, Bandit cite le mot de passe dans
    `issue_text` : tout ce qui suit le premier guillemet y est masqué dès
    la lecture, et rien de ce qui s'affiche, se compare ou s'exporte ne
    porte la valeur. Les champs de texte passent par `affichable`."""
    if not isinstance(brut, dict):
        return None
    test_id = affichable(brut.get("test_id"))
    texte = affichable(brut.get("issue_text"))
    if test_id in TESTS_SECRETS:
        texte = _APRES_GUILLEMET.sub(MASQUE, texte)
    ligne = _entier(brut.get("line_number"))
    plage = brut.get("line_range")
    if isinstance(plage, list):
        plage = tuple(_entier(n) for n in plage if _entier(n, None))
    else:
        plage = ()
    cwe = brut.get("issue_cwe")
    if not isinstance(cwe, dict):
        cwe = {}
    colonne = _entier(brut.get("col_offset"), -1)
    return Constat(
        fichier=affichable(chemin_relatif(brut.get("filename"))),
        ligne=ligne,
        plage=plage or (ligne,),
        colonne=colonne if colonne >= 0 else None,
        severite=_niveau(brut.get("issue_severity")),
        confiance=_niveau(brut.get("issue_confidence")),
        test_id=test_id,
        test_nom=affichable(brut.get("test_name")),
        texte=texte,
        cwe=_entier(cwe.get("id")),
        lien_cwe=affichable(cwe.get("link")),
        plus_info=affichable(brut.get("more_info")),
        code=_texte(brut.get("code")),
    )


def lire_rapport(brut):
    """(constats, erreurs, totaux) d'un rapport JSON de Bandit.

    `erreurs` : [(fichier, raison)] de `errors[]`, les fichiers que Bandit
    n'a pas pu lire ; `totaux` : le dict `metrics._totals`, {} s'il manque.
    Lève ValueError si `brut` n'est pas un dict à `results` en liste.
    """
    if not isinstance(brut, dict) or not isinstance(brut.get("results"), list):
        raise ValueError(NOM_RAPPORT)
    constats = [c for c in (constat_depuis(r) for r in brut["results"]) if c]
    erreurs = []
    for erreur in brut.get("errors") or []:
        if isinstance(erreur, dict):
            erreurs.append(
                (
                    affichable(chemin_relatif(erreur.get("filename"))),
                    affichable(erreur.get("reason")),
                )
            )
    metriques = brut.get("metrics")
    totaux = {}
    if isinstance(metriques, dict) and isinstance(
        metriques.get("_totals"), dict
    ):
        totaux = metriques["_totals"]
    return constats, erreurs, totaux


def lignes_de_code(constat):
    """[(numéro, texte)] du champ `code`, dont chaque ligne s'écrit
    « <numéro> <texte> » (`issue.get_code` de Bandit) ; une ligne sans
    numéro est ignorée, le texte passe par `affichable`."""
    lignes = []
    for brute in constat.code.splitlines():
        trouve = _LIGNE_CODE.match(brute)
        if trouve:
            lignes.append((int(trouve.group(1)), affichable(trouve.group(2))))
    return lignes


def masquer(texte):
    """`texte` dont chaque chaîne littérale devient MASQUE."""
    return masquer_lignes([texte])[0]


def masquer_lignes(textes):
    """Les lignes `textes`, chaque chaîne littérale devenue MASQUE.

    Une chaîne à triple guillemet ouverte sur une ligne et fermée plus bas
    masque aussi les lignes qu'elle couvre, jusqu'à son délimiteur de
    fin : un mot de passe écrit sur sa propre ligne ne s'affiche pas."""
    sorties = []
    ouvert = ""
    for texte in textes:
        tete = ""
        if ouvert:
            fin = texte.find(ouvert)
            if fin < 0:
                sorties.append(MASQUE)
                continue
            tete, texte, ouvert = MASQUE, texte[fin + 3 :], ""
        delimiteurs = []

        def remplacer(trouve):
            if trouve.group("ouvert"):
                delimiteurs.append(trouve.group("ouvert"))
            return MASQUE

        sorties.append(tete + _CHAINE.sub(remplacer, texte))
        if delimiteurs:
            ouvert = delimiteurs[-1]
    return sorties


def code_affichable(constat):
    """[(numéro, texte, signalée)] des lignes de code du constat, les
    chaînes masquées pour les tests de TESTS_SECRETS."""
    lignes = lignes_de_code(constat)
    textes = [texte for _, texte in lignes]
    if constat.test_id in TESTS_SECRETS:
        textes = masquer_lignes(textes)
    return [
        (numero, texte, numero in constat.plage)
        for (numero, _), texte in zip(lignes, textes)
    ]


def code_normalise(constat):
    """Les lignes signalées du constat, espaces réduits, une par ligne :
    ce qui reste vrai quand le code bouge dans le fichier. Les lignes de
    contexte, que Bandit ajoute autour, n'y entrent pas : elles changent
    dès que le code voisin change. Le texte du constat à défaut de code."""
    lignes = [
        " ".join(texte.split())
        for numero, texte in lignes_de_code(constat)
        if numero in constat.plage
    ]
    lignes = [ligne for ligne in lignes if ligne]
    return "\n".join(lignes) or constat.texte


def cle_constat(constat):
    """Le même constat d'une analyse à l'autre : même fichier, même test,
    même code signalé. Le numéro de ligne n'y entre pas : une ligne ajoutée
    plus haut ne fait ni apparaître ni disparaître un constat."""
    return (constat.fichier, constat.test_id, code_normalise(constat))


def comparer(ancien, nouveau):
    """{"apparus", "resolus"} de la liste `ancien` à la liste `nouveau`,
    chacune dans l'ordre de son rapport.

    Deux constats de même clé (le même appel répété dans un fichier) se
    comptent : un troisième exemplaire apparaît, le premier n'est pas
    résolu.
    """

    def surplus(source, autre):
        reste = Counter(cle_constat(c) for c in autre)
        sortie = []
        for c in source:
            cle = cle_constat(c)
            if reste[cle]:
                reste[cle] -= 1
            else:
                sortie.append(c)
        return sortie

    return {
        "apparus": surplus(nouveau, ancien),
        "resolus": surplus(ancien, nouveau),
    }


def lire_niveau(texte):
    """Le niveau minimum tapé (h, m, l ou le mot anglais), "" pour une
    saisie vide ; lève ValueError sinon."""
    texte = (texte or "").strip().lower()
    if not texte:
        return ""
    if texte not in SAISIES_NIVEAU:
        raise ValueError(texte)
    return SAISIES_NIVEAU[texte]


def filtrer(constats, severite="", confiance="", test="", chemin=""):
    """Les constats d'au moins `severite` et `confiance` (rangs de RANG),
    dont l'identifiant de test commence par `test` ou dont le nom le
    contient, et dont le fichier contient `chemin` — les deux derniers sans
    égard à la casse. Un critère vide laisse tout passer."""
    test = (test or "").strip().lower()
    chemin = (chemin or "").strip().lower()
    return [
        c
        for c in constats
        if RANG[c.severite] >= RANG.get(severite, 0)
        and RANG[c.confiance] >= RANG.get(confiance, 0)
        and (
            not test
            or c.test_id.lower().startswith(test)
            or test in c.test_nom.lower()
        )
        and (not chemin or chemin in c.fichier.lower())
    ]


def trier(constats):
    """Les constats du plus grave au moins grave, puis par fichier et
    ligne."""
    return sorted(
        constats,
        key=lambda c: (
            -RANG[c.severite],
            -RANG[c.confiance],
            c.fichier,
            c.ligne,
        ),
    )


def matrice(constats):
    """{(sévérité, confiance): nombre} pour chaque couple de NIVEAUX."""
    compte = Counter((c.severite, c.confiance) for c in constats)
    return {(s, c): compte[(s, c)] for s in NIVEAUX for c in NIVEAUX}


def par_severite(constats):
    """{niveau: nombre} pour chaque niveau de NIVEAUX."""
    compte = Counter(c.severite for c in constats)
    return {niveau: compte[niveau] for niveau in NIVEAUX}


def par_test(constats, limite=None):
    """[((identifiant, nom), nombre)], le plus fréquent d'abord."""
    return Counter((c.test_id, c.test_nom) for c in constats).most_common(
        limite
    )


def par_fichier(constats, limite=10):
    return Counter(c.fichier for c in constats).most_common(limite)


def libelle_niveau(niveau):
    return {
        "HIGH": t("high"),
        "MEDIUM": t("medium"),
        "LOW": t("low"),
    }.get(niveau, t("undefined"))


def ligne_constat(constat, numero=None):
    """La ligne qui présente un constat dans une liste."""
    tete = f"{numero}: " if numero else ""
    return (
        f"{tete}[{constat.severite[0]}/{constat.confiance[0]}]"
        f" {constat.test_id} {constat.fichier}:{constat.ligne}"
        f" — {constat.texte}"
    )


# --- Analyse gardée --------------------------------------------------------


def manifeste(
    une_cible,
    version,
    etat,
    code,
    exclusions=EXCLUSIONS,
    skips=(),
    ini="",
    config="",
    maintenant=None,
):
    """Le manifeste d'une analyse, prêt pour json.dumps ; ses champs sont
    décrits par Execution."""
    maintenant = maintenant or datetime.datetime.now()
    return {
        "outil": OUTIL,
        "version": ".".join(str(n) for n in version) if version else "",
        "date": maintenant.isoformat(timespec="seconds"),
        "cible": dict(une_cible),
        "rapport": NOM_RAPPORT,
        "etat": etat,
        "code": code,
        "exclusions": list(exclusions),
        "skips": list(skips),
        "ini": ini,
        "config": config,
    }


class Execution:
    """Une analyse gardée : son manifeste et le rapport de Bandit.

    Le manifeste `bandit-run.json` porte `version`, `date`, `cible`
    ({"chemin", "dossier", "source", "type"}), `rapport` (nom du JSON dans
    le dossier), `etat`, `code`, `exclusions`, `skips`, `ini` (le
    `.bandit` lu, relatif à la cible) et `config` (le `pyproject.toml` lu
    par `-c`), ces deux derniers vides quand rien n'a été lu.
    """

    def __init__(
        self, manifeste, constats=(), erreurs=(), totaux=None, dossier=""
    ):
        self.manifeste = manifeste
        self.constats = list(constats)
        self.erreurs = list(erreurs)
        self.totaux = totaux or {}
        self.dossier = dossier

    @classmethod
    def lire(cls, dossier):
        """L'analyse d'un dossier ; lève OSError ou ValueError si le
        manifeste est illisible, ou si le rapport l'est alors que l'analyse
        n'a pas échoué."""
        manifeste = security_tools.lire_json(
            os.path.join(dossier, NOM_MANIFESTE)
        )
        if not isinstance(manifeste, dict):
            raise ValueError(NOM_MANIFESTE)
        execution = cls(manifeste, dossier=dossier)
        nom = os.path.basename(_texte(manifeste.get("rapport"))) or NOM_RAPPORT
        chemin = os.path.join(dossier, nom)
        if execution.etat == ETAT_ECHEC and not os.path.isfile(chemin):
            return execution
        constats, erreurs, totaux = lire_rapport(
            security_tools.lire_json(chemin)
        )
        execution.constats = constats
        execution.erreurs = erreurs
        execution.totaux = totaux
        return execution

    @property
    def nom(self):
        return os.path.basename(self.dossier.rstrip(os.sep))

    @property
    def version(self):
        return _texte(self.manifeste.get("version"))

    @property
    def date(self):
        return _texte(self.manifeste.get("date"))

    @property
    def etat(self):
        return _texte(self.manifeste.get("etat"))

    @property
    def cible(self):
        valeur = self.manifeste.get("cible")
        return valeur if isinstance(valeur, dict) else {}

    @property
    def chemin(self):
        return _texte(self.cible.get("chemin"))

    @property
    def skips(self):
        valeur = self.manifeste.get("skips")
        return [_texte(v) for v in valeur] if isinstance(valeur, list) else []

    @property
    def exclusions(self):
        valeur = self.manifeste.get("exclusions")
        return [_texte(v) for v in valeur] if isinstance(valeur, list) else []

    @property
    def ini(self):
        return _texte(self.manifeste.get("ini"))

    @property
    def config(self):
        return _texte(self.manifeste.get("config"))

    @property
    def lignes_lues(self):
        """Les lignes de code lues (`loc` des métriques), ou None."""
        valeur = self.totaux.get("loc")
        return None if valeur is None else _entier(valeur)

    @property
    def nosec(self):
        """Les constats tus par un `# nosec` du code (`nosec`), ou None."""
        valeur = self.totaux.get("nosec")
        return None if valeur is None else _entier(valeur)


def avertissements_comparaison(ancien, nouveau):
    """Les raisons, traduites, pour lesquelles l'écart entre deux
    Executions ne se lit pas comme « corrigé » ou « introduit ». [] quand
    les deux analyses couvrent la même chose de la même façon."""
    messages = []
    if ancien.chemin != nouveau.chemin:
        messages.append(
            t(
                "The two scans do not cover the same target: their findings"
                " do not compare."
            )
        )
    if ancien.version != nouveau.version:
        messages.append(
            t(
                "The two scans ran different Bandit versions: a test added"
                " or changed shows as new or resolved findings."
            )
        )
    if (
        ancien.skips != nouveau.skips
        or ancien.ini != nouveau.ini
        or ancien.config != nouveau.config
        or ancien.exclusions != nouveau.exclusions
    ):
        messages.append(
            t(
                "The two scans use different tests, exclusions or"
                " configuration files."
            )
        )
    if ancien.erreurs or nouveau.erreurs:
        messages.append(
            t(
                "At least one scan could not read some files: their"
                " findings show as new or resolved."
            )
        )
    return messages


def en_markdown(execution):
    """L'analyse en Markdown : en-tête, sévérité × confiance, comptes par
    test, fichiers non lus, puis un tableau des constats. Le code n'y est
    jamais repris : celui d'un mot de passe écrit en dur porte le secret."""

    def cellule(texte):
        return str(texte or "").replace("|", "\\|").replace("\n", " ")

    constats = trier(execution.constats)
    lignes = [
        f"# Bandit — {execution.nom}",
        "",
        f"- {t('Date:')} {execution.date}",
        f"- {t('Bandit version:')} {execution.version or '?'}",
        f"- {t('Target:')} {cellule(execution.chemin)}",
    ]
    if execution.lignes_lues is not None:
        lignes.append(f"- {t('Lines of code read:')} {execution.lignes_lues}")
    if execution.skips:
        lignes.append(f"- {t('Tests skipped:')} {', '.join(execution.skips)}")
    for libelle, valeur in (
        (t("Project file:"), execution.ini),
        (t("Configuration file:"), execution.config),
    ):
        if valeur:
            lignes.append(f"- {libelle} `{cellule(valeur)}`")
    if execution.nosec:
        lignes.append(
            f"- {t('Findings silenced by # nosec:')} {execution.nosec}"
        )
    lignes += [f"- {t('Findings:')} {len(constats)}", ""]
    if execution.erreurs:
        lignes += [
            f"## {t('Files not read')} ({len(execution.erreurs)})",
            "",
        ]
        lignes += [
            f"- {cellule(fichier)} — {cellule(raison)}"
            for fichier, raison in execution.erreurs
        ]
        lignes.append("")
    lignes += [f"## {t('Severity by confidence')}", ""]
    if not constats:
        return "\n".join(lignes + [t("None."), ""])
    tableau = matrice(constats)
    lignes += [
        f"| {t('Severity')} \\ {t('Confidence')} | "
        + " | ".join(libelle_niveau(c) for c in NIVEAUX)
        + " |",
        "|---|" + "---|" * len(NIVEAUX),
    ]
    for s in NIVEAUX:
        lignes.append(
            f"| {libelle_niveau(s)} | "
            + " | ".join(str(tableau[(s, c)]) for c in NIVEAUX)
            + " |"
        )
    lignes += [
        "",
        f"## {t('Findings by test')}",
        "",
        f"| {t('Test')} | {t('Name')} | {t('Count')} |",
        "|---|---|---|",
    ]
    for (test_id, test_nom), nombre in par_test(constats):
        lignes.append(
            f"| {cellule(test_id)} | {cellule(test_nom)} | {nombre} |"
        )
    lignes += [
        "",
        f"## {t('Findings')}",
        "",
        f"| {t('Severity')} | {t('Confidence')} | {t('Test')}"
        f" | {t('File')} | {t('Line')} | CWE | {t('Description')} |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in constats:
        test = cellule(c.test_id)
        if c.plus_info.startswith("https://"):
            test = f"[{test}]({cellule(c.plus_info)})"
        cwe = f"CWE-{c.cwe}" if c.cwe else ""
        lignes.append(
            f"| {libelle_niveau(c.severite)} | {libelle_niveau(c.confiance)}"
            f" | {test} | {cellule(c.fichier)} | {c.ligne} | {cwe}"
            f" | {cellule(c.texte)} |"
        )
    lignes.append("")
    return "\n".join(lignes)


# --- Tableau de bord -------------------------------------------------------


def etat_tableau(execution):
    """L'état d'une analyse au tableau de bord.

    ETAT_CRITIQUE dès qu'un constat est de sévérité HIGH avec une confiance
    MEDIUM ou HIGH : Bandit y voit une faille probable. ETAT_ATTENTION pour
    tout autre constat MEDIUM ou HIGH, ou quand des fichiers n'ont pas été
    lus. ETAT_OK sinon : les constats LOW (un `assert`, l'import de
    `subprocess`) sont l'état ordinaire d'un code Python et n'appellent
    pas, seuls, une action. ETAT_INCONNU pour une analyse en échec.
    """
    if execution.etat == ETAT_ECHEC:
        return security_tools.ETAT_INCONNU
    constats = execution.constats
    if any(
        c.severite == "HIGH" and RANG[c.confiance] >= RANG["MEDIUM"]
        for c in constats
    ):
        return security_tools.ETAT_CRITIQUE
    if execution.erreurs or any(
        RANG[c.severite] >= RANG["MEDIUM"] for c in constats
    ):
        return security_tools.ETAT_ATTENTION
    return security_tools.ETAT_OK


def resume_tableau_de_bord(base=None):
    """La ligne de Bandit au tableau de bord, lue dans la dernière analyse
    rangée sous `base` (la racine du dépôt par défaut), quelle que soit sa
    cible : le titre la nomme. L'état vient d'`etat_tableau`. Rend
    `resume_jamais` sans analyse rangée, ETAT_INCONNU sur un rapport
    illisible ; ne lance rien et ne lève jamais."""
    dossier = ""
    try:
        executions = security_tools.executions_connues(
            OUTIL, NOM_MANIFESTE, base=base
        )
        if not executions:
            return security_tools.resume_jamais(NOM_TABLEAU, cle=OUTIL)
        dossier = executions[0]
        execution = Execution.lire(dossier)
        etat = etat_tableau(execution)
        if execution.etat == ETAT_ECHEC:
            titre = t("Last scan of %s failed") % (execution.chemin or "?")
        else:
            compte = par_severite(execution.constats)
            titre = t("%s: %s high, %s medium, %s low finding(s)") % (
                execution.chemin or "?",
                compte["HIGH"],
                compte["MEDIUM"],
                compte["LOW"] + compte["UNDEFINED"],
            )
        details = []
        if execution.version:
            details.append(f"{t('Bandit version:')} {execution.version}")
        if execution.erreurs:
            details.append(
                f"⚠ {t('Files not read')}: {len(execution.erreurs)}"
            )
        if execution.skips:
            details.append(
                f"{t('Tests skipped:')} {', '.join(execution.skips)}"
            )
        graves = [
            c
            for c in trier(execution.constats)
            if RANG[c.severite] >= RANG["MEDIUM"]
        ]
        for c in graves[:CONSTATS_CITES]:
            details.append(f"[{c.test_id}] {c.fichier}:{c.ligne} {c.texte}")
        if len(graves) > CONSTATS_CITES:
            details.append(f"… {len(graves) - CONSTATS_CITES}")
        return security_tools.resume(
            NOM_TABLEAU, etat, titre, dossier, details, cle=OUTIL
        )
    except Exception as erreur:  # le tableau de bord ne lève jamais
        return security_tools.resume(
            NOM_TABLEAU,
            security_tools.ETAT_INCONNU,
            f"{t('Report not readable:')} {erreur}",
            dossier,
            cle=OUTIL,
        )


# --- Menu ------------------------------------------------------------------


class BanditMenuMixin(security_tools.SecurityToolMixin):
    """TODO › Execute › Security › Bandit."""

    def prompt_execute_bandit(self):
        print(t("Bandit - Security analysis of the Python code"))
        choices = [
            {"section": t("Bandit: installation")},
            {"prompt_description": t("Status of Bandit and its scans")},
            {"prompt_description": t("Install or update Bandit")},
            {"section": t("Bandit: scan")},
            {"prompt_description": t("Scan one Odoo module")},
            {"prompt_description": t("Scan one addons repository")},
            {"prompt_description": t("Scan the ERPLibre script/ folder")},
            {"prompt_description": t("Scan a path of your choice")},
            {"section": t("Bandit: analysis")},
            {"prompt_description": t("Summary of a scan")},
            {"prompt_description": t("Findings of a scan, filtered")},
            {"prompt_description": t("Details of a finding, with its code")},
            {"prompt_description": t("Compare two scans")},
            {"prompt_description": t("Export a scan to Markdown")},
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.execute_bandit_status()
            elif status == "2":
                self.execute_bandit_install()
            elif status == "3":
                self.execute_bandit_scan_module()
            elif status == "4":
                self.execute_bandit_scan_repository()
            elif status == "5":
                self.execute_bandit_scan_scripts()
            elif status == "6":
                self.execute_bandit_scan_path()
            elif status == "7":
                self.execute_bandit_summary()
            elif status == "8":
                self.execute_bandit_findings()
            elif status == "9":
                self.execute_bandit_details()
            elif status == "10":
                self.execute_bandit_compare()
            elif status == "11":
                self.execute_bandit_export()
            else:
                print(t("Command not found !"))

    # --- Installation ---

    def execute_bandit_status(self):
        chemin = security_tools.binaire(BINAIRE)
        if chemin:
            print(f"✅ {t('Bandit installed:')} {chemin}")
            self._bandit_version(chemin, afficher=True)
        else:
            print(f"⚠ {t('%s is not installed.') % INSTALLATION.nom}")
        print(
            t(
                "Bandit reads the code on this machine and sends nothing"
                " over the network."
            )
        )
        dossier = security_tools.dossier_rapports(OUTIL)
        executions = security_tools.executions_connues(OUTIL, NOM_MANIFESTE)
        print(f"{t('Reports folder:')} {dossier}")
        print(f"{t('Scans kept:')} {len(executions)}")
        for chemin_scan in executions[:5]:
            self._bandit_ligne_execution(chemin_scan)

    def execute_bandit_install(self):
        chemin = security_tools.binaire(BINAIRE)
        if not chemin:
            chemin = self._secu_installer(self._bandit_installation())
        else:
            self._bandit_version(chemin, afficher=True)
            provenance = origine(chemin)
            if provenance == "venv":
                chemin = self._secu_installer_pip(INSTALLATION_SANS_PAQUET)
            elif provenance == "systeme" and paquet_disponible():
                etapes = plan_mise_a_jour()
                if not etapes:
                    print(t("Update Bandit from where it was installed."))
                    return
                todo_install.ask_and_install(
                    self.execute,
                    etapes,
                    f"💬 {t('Update Bandit through the package manager? (y/N): ')}",
                    self._is_yes,
                )
                chemin = security_tools.binaire(BINAIRE)
            else:
                print(t("Update Bandit from where it was installed."))
                return
        if chemin:
            self._bandit_version(chemin, afficher=True)

    def _bandit_installation(self):
        """INSTALLATION quand le gestionnaire de paquets propose Bandit,
        sinon INSTALLATION_SANS_PAQUET, qui mène à pip : un plan de paquet
        qui échouerait après le mot de passe sudo n'est jamais proposé."""
        if paquet_disponible():
            return INSTALLATION
        print(t("The package manager offers no %s package here.") % BINAIRE)
        return INSTALLATION_SANS_PAQUET

    def _bandit_assurer(self):
        """Le chemin de Bandit, installé au besoin ; None si refusé."""
        return security_tools.binaire(BINAIRE) or self._secu_installer(
            self._bandit_installation()
        )

    def _bandit_version(self, chemin, afficher=False):
        """La version de Bandit en tuple, ou None ; `afficher` l'imprime."""
        _, texte = security_tools.sortie([chemin, "--version"])
        if afficher:
            premiere = (texte.strip().splitlines() or ["?"])[0]
            print(f"\t{t('Bandit version:')} {premiere}")
        return lire_version(texte)

    # --- Cibles ---

    def execute_bandit_scan_module(self):
        racine = security_tools.racine()
        depots = self._bandit_depots(racine)
        if not depots:
            return
        nom = input(
            f"💬 {t('Odoo module, technical name or part of it: ')}"
        ).strip()
        if not nom:
            print(t("Nothing to do."))
            return
        if not nom_module_valide(nom):
            print(f"{t('Error, cannot understand value')} '{nom}'")
            return
        modules = chercher_modules(racine, depots, nom)
        chemin = self._bandit_choisir_chemin(
            modules, t("Module number (default: %s): ")
        )
        if chemin:
            self._bandit_scanner(
                cible(chemin, racine, TYPE_MODULE),
                f"module-{os.path.basename(chemin)}",
            )

    def execute_bandit_scan_repository(self):
        racine = security_tools.racine()
        depots = self._bandit_depots(racine)
        if not depots:
            return
        filtre = input(f"💬 {t('Filter repositories (Enter: all): ')}")
        filtre = filtre.strip().lower()
        retenus = [d for d in depots if filtre in d.lower()]
        chemin = self._bandit_choisir_chemin(
            retenus, t("Repository number (default: %s): ")
        )
        if chemin:
            self._bandit_scanner(
                cible(chemin, racine, TYPE_DEPOT),
                f"repo-{os.path.basename(chemin.rstrip(os.sep))}",
            )

    def execute_bandit_scan_scripts(self):
        racine = security_tools.racine()
        if not os.path.isdir(os.path.join(racine, DOSSIER_SCRIPTS)):
            print(f"❌ {t('Path not found:')} {DOSSIER_SCRIPTS}")
            return
        self._bandit_scanner(
            cible(DOSSIER_SCRIPTS, racine, TYPE_SCRIPTS), "scripts"
        )

    def execute_bandit_scan_path(self):
        reponse = input(f"💬 {t('Path to scan: ')}").strip()
        if not reponse:
            print(t("Nothing to do."))
            return
        if not chemin_saisi_valide(reponse):
            print(f"{t('Error, cannot understand value')} '{reponse}'")
            return
        absolu = os.path.abspath(os.path.expanduser(reponse))
        if not os.path.exists(absolu):
            print(f"❌ {t('Path not found:')} {absolu}")
            return
        nom = os.path.basename(absolu.rstrip(os.sep)) or "path"
        self._bandit_scanner(cible(absolu, os.sep, TYPE_CHEMIN), f"path-{nom}")

    def _bandit_depots(self, racine):
        """Les dépôts d'addons présents, relatifs à `racine` : ceux de
        `.repo/project.list`, ou les dossiers d'`addons/` sans liste."""
        liste = os.path.join(racine, PROJECT_LIST)
        try:
            with open(liste, encoding="utf-8", errors="replace") as f:
                chemins = depots_addons(depots_project_list(f.read()))
        except OSError:
            chemins = depots_par_dossier(racine)
        presents = [
            c for c in chemins if os.path.isdir(os.path.join(racine, c))
        ]
        if not presents:
            print(f"❌ {t('No addons repository found.')}")
        return presents

    def _bandit_choisir_chemin(self, chemins, libelle):
        """Le chemin choisi dans `chemins`, numérotés à l'écran ; None si
        la liste est vide, trop longue ou le choix invalide."""
        if not chemins:
            print(t("Nothing matches."))
            return None
        if len(chemins) > CHOIX_MAX:
            print(t("Too many matches (%s): be more precise.") % len(chemins))
            return None
        for numero, chemin in enumerate(chemins, 1):
            print(f"\t{numero}: {chemin}")
        index = self._secu_choisir(chemins, libelle)
        return None if index is None else chemins[index]

    # --- Analyse ---

    def _bandit_scanner(self, une_cible, suffixe):
        """Analyse `une_cible` dans un nouveau dossier d'exécution, écrit le
        manifeste, puis résume. Rend le dossier, ou None.

        Un `.bandit` de la cible ou un `pyproject.toml` à `[tool.bandit]`
        n'est lu qu'avec l'accord de l'utilisateur ; sans `.bandit` retenu,
        `--ini` désigne le fichier neutre écrit dans le dossier
        d'exécution. Une analyse en échec ou interrompue ne laisse aucun
        dossier.
        """
        chemin = self._bandit_assurer()
        if not chemin:
            return None
        version = self._bandit_version(chemin)
        dossier_cible = une_cible["dossier"]
        ini = self._bandit_choisir_ini(une_cible)
        if ini is None:
            return None
        config = self._bandit_choisir_config(dossier_cible, version)
        reponse = input(
            f"💬 {t('Tests to skip, comma-separated, e.g. B101 (Enter: none): ')}"
        )
        try:
            skips = lire_skips(reponse)
        except ValueError as erreur:
            print(f"{t('Error, cannot understand value')} '{erreur}'")
            return None
        try:
            dossier = security_tools.creer_dossier(OUTIL, suffixe)
        except OSError as erreur:
            print(f"❌ {t('Cannot create the reports folder:')} {erreur}")
            return None
        rapport = os.path.join(dossier, NOM_RAPPORT)
        if ini:
            chemin_ini = os.path.join(dossier_cible, ini)
        else:
            chemin_ini = os.path.join(dossier, NOM_INI_NEUTRE)
            try:
                security_tools.ecrire_prive(chemin_ini, CONTENU_INI_NEUTRE)
            except OSError as erreur:
                print(f"❌ {t('Cannot create the reports folder:')} {erreur}")
                shutil.rmtree(dossier, ignore_errors=True)
                return None
        commande = commande_scan(
            rapport,
            source=une_cible["source"],
            skips=skips,
            ini=chemin_ini,
            config=config,
            bandit=chemin,
        )
        print(f"{t('Target:')} {dossier_cible}")
        security_tools.afficher_commande(commande)
        try:
            code = self._bandit_lancer(commande, dossier_cible)
        except KeyboardInterrupt:
            shutil.rmtree(dossier, ignore_errors=True)
            raise
        valide = False
        if os.path.isfile(rapport):
            security_tools.proteger(rapport)
            try:
                lire_rapport(security_tools.lire_json(rapport))
                valide = True
            except (OSError, ValueError):
                valide = False
        etat = issue(code, valide)
        if etat == ETAT_ECHEC:
            print(f"❌ {t('Bandit failed, exit code')} {code}")
            shutil.rmtree(dossier, ignore_errors=True)
            return None
        security_tools.ecrire_prive(
            os.path.join(dossier, NOM_MANIFESTE),
            json.dumps(
                manifeste(
                    une_cible,
                    version,
                    etat,
                    code,
                    skips=skips,
                    ini=ini,
                    config=(
                        os.path.relpath(config, dossier_cible)
                        if config
                        else ""
                    ),
                ),
                indent=1,
            ),
        )
        print(f"\n✅ {t('Scan kept in:')} {dossier}")
        try:
            self._bandit_resume(Execution.lire(dossier))
        except (OSError, ValueError) as erreur:
            print(f"❌ {t('Report not readable:')} {erreur}")
        return dossier

    def _bandit_choisir_ini(self, une_cible):
        """Le `.bandit` à passer par `--ini`, relatif au dossier de la
        cible : "" quand il n'y en a aucun, qu'il ne pose aucune option ou
        que l'utilisateur le refuse ; None sur un numéro invalide.

        Ses options s'affichent avant la question : elles peuvent écarter
        des tests, taire les constats sous un niveau ou ceux d'une
        référence, et un `.bandit` rangé dans un dossier exclu (un venv,
        node_modules) s'appliquerait à toute l'analyse."""
        dossier = une_cible["dossier"]
        trouves = fichiers_ini(dossier, une_cible["source"])
        if not trouves:
            return ""
        choisi = trouves[0]
        if len(trouves) > 1:
            print(
                t(
                    "Bandit refuses to start with several .bandit files:"
                    " choose the one it reads."
                )
            )
            for numero, chemin in enumerate(trouves, 1):
                print(f"\t{numero}: {chemin}")
            index = self._secu_choisir(
                trouves, t("Project file number (default: %s): ")
            )
            if index is None:
                return None
            choisi = trouves[index]
        options = options_ini(os.path.join(dossier, choisi))
        if not options:
            print(t("%s sets no option: ignored.") % choisi)
            return ""
        print(t("Options of %s: %s") % (choisi, ", ".join(sorted(options))))
        print(
            t(
                "A .bandit file can skip tests and hide findings by level"
                " or baseline."
            )
        )
        question = t("Use it? (Y/n): ")
        if self._is_yes_default_yes(input(f"💬 {question}")):
            return choisi
        return ""

    def _bandit_choisir_config(self, dossier, version):
        """Le `pyproject.toml` à passer par `-c`, ou "" : il faut une
        section `[tool.bandit]`, une version qui lit le TOML, et l'accord
        de l'utilisateur, la section pouvant écarter des tests."""
        config = config_pyproject(dossier)
        if not config:
            return ""
        if not lit_le_toml(version):
            print(
                t(
                    "%s has a [tool.bandit] section, ignored: this Bandit"
                    " reads it from 1.7.4 on."
                )
                % NOM_PYPROJECT
            )
            return ""
        print(
            t(
                "%s has a [tool.bandit] section: it can skip tests or"
                " exclude paths."
            )
            % NOM_PYPROJECT
        )
        question = t("Use it? (Y/n): ")
        if self._is_yes_default_yes(input(f"💬 {question}")):
            return config
        return ""

    def _bandit_lancer(self, commande, dossier):
        """Lance au terminal dans `dossier` ; rend le code de sortie, 127 si
        la commande ne se lance pas."""
        from script.todo import todo_journal

        try:
            return todo_journal.lancer_au_terminal(
                commande, cwd=dossier
            ).returncode
        except (OSError, subprocess.SubprocessError) as erreur:
            print(f"❌ {erreur}")
            return 127

    # --- Lecture ---

    def execute_bandit_summary(self):
        execution = self._bandit_choisir_execution()
        if execution:
            self._bandit_resume(execution)

    def execute_bandit_findings(self):
        execution = self._bandit_choisir_execution()
        if not execution:
            return
        constats = self._bandit_filtrer(execution)
        for numero, c in enumerate(constats, 1):
            print(ligne_constat(c, numero))
        if constats:
            print(f"\n{t('%s finding(s).') % len(constats)}")

    def execute_bandit_details(self):
        execution = self._bandit_choisir_execution()
        if not execution:
            return
        constats = self._bandit_filtrer(execution)
        if not constats:
            return
        for numero, c in enumerate(constats, 1):
            print(ligne_constat(c, numero))
        index = self._secu_choisir(
            constats, t("Finding number (default: %s): ")
        )
        if index is not None:
            self._bandit_detail(constats[index])

    def execute_bandit_compare(self):
        if len(security_tools.executions_connues(OUTIL, NOM_MANIFESTE)) < 2:
            print(t("Two scans are needed to compare."))
            return
        print(t("Older scan:"))
        ancien = self._bandit_choisir_execution(defaut=1)
        if not ancien:
            return
        print(t("Newer scan:"))
        nouveau = self._bandit_choisir_execution(defaut=0)
        if not nouveau:
            return
        for avertissement in avertissements_comparaison(ancien, nouveau):
            print(f"⚠ {avertissement}")
        ecart = comparer(ancien.constats, nouveau.constats)
        for titre, constats, signe in (
            (t("New findings"), ecart["apparus"], "+"),
            (t("Resolved findings"), ecart["resolus"], "-"),
        ):
            print(f"\n── {titre} ({len(constats)}) ──")
            for c in trier(constats):
                print(f" {signe} {ligne_constat(c)}")

    def execute_bandit_export(self):
        execution = self._bandit_choisir_execution()
        if not execution:
            return
        cible_md = os.path.join(execution.dossier, NOM_MARKDOWN)
        try:
            security_tools.ecrire_prive(cible_md, en_markdown(execution))
        except OSError as erreur:
            print(f"❌ {erreur}")
            return
        print(f"✅ {t('Markdown written:')} {cible_md}")

    # --- Aides ---

    def _bandit_choisir_execution(self, defaut=0):
        """L'analyse choisie parmi celles gardées, la plus récente par
        défaut ; ou None."""
        executions = security_tools.executions_connues(OUTIL, NOM_MANIFESTE)
        if not executions:
            print(
                t("No scan yet: run « %s » first.")
                % t("Scan the ERPLibre script/ folder")
            )
            return None
        for numero, chemin in enumerate(executions, 1):
            self._bandit_ligne_execution(chemin, numero=numero)
        index = self._secu_choisir(
            executions, t("Scan number (default: %s): "), defaut=defaut
        )
        if index is None:
            return None
        try:
            return Execution.lire(executions[index])
        except (OSError, ValueError) as erreur:
            print(f"❌ {t('Report not readable:')} {erreur}")
            return None

    def _bandit_filtrer(self, execution):
        """Les constats de l'analyse qui passent les filtres demandés, du
        plus grave au moins grave ; [] avec un message s'il n'en reste
        aucun ou si un niveau tapé ne se lit pas."""
        try:
            severite = lire_niveau(
                input(f"💬 {t('Minimum severity, h/m/l (Enter: all): ')}")
            )
            confiance = lire_niveau(
                input(f"💬 {t('Minimum confidence, h/m/l (Enter: all): ')}")
            )
        except ValueError as erreur:
            print(f"{t('Error, cannot understand value')} '{erreur}'")
            return []
        test = input(f"💬 {t('Test ID or name, e.g. B602 (Enter: all): ')}")
        chemin = input(f"💬 {t('Part of the file path (Enter: all): ')}")
        constats = trier(
            filtrer(execution.constats, severite, confiance, test, chemin)
        )
        if not constats:
            print(t("No finding matches."))
        return constats

    def _bandit_ligne_execution(self, chemin, numero=None):
        try:
            execution = Execution.lire(chemin)
        except (OSError, ValueError):
            return
        tete = f"\t{numero}: " if numero else "\t"
        compte = par_severite(execution.constats)
        print(
            f"{tete}{execution.nom} — {execution.chemin},"
            f" {len(execution.constats)} {t('finding(s)')}"
            f" (H {compte['HIGH']}, M {compte['MEDIUM']})"
        )

    def _bandit_resume(self, execution):
        constats = execution.constats
        print(f"\n── {t('Bandit scan')} {execution.nom} ──")
        print(f"{t('Date:')} {execution.date}")
        print(f"{t('Bandit version:')} {execution.version or '?'}")
        print(f"{t('Target:')} {execution.chemin}")
        if execution.lignes_lues is not None:
            print(f"{t('Lines of code read:')} {execution.lignes_lues}")
        if execution.skips:
            print(f"{t('Tests skipped:')} {', '.join(execution.skips)}")
        if execution.ini:
            print(f"{t('Project file:')} {execution.ini}")
        if execution.config:
            print(f"{t('Configuration file:')} {execution.config}")
        if execution.nosec:
            print(f"{t('Findings silenced by # nosec:')} {execution.nosec}")
        if execution.erreurs:
            print(f"⚠ {t('Files not read')}: {len(execution.erreurs)}")
            for fichier, raison in execution.erreurs[:10]:
                print(f"\t{fichier} — {raison}")
        print(f"{t('Findings:')} {len(constats)}")
        if not constats:
            return
        tableau = matrice(constats)
        print(f"{t('Severity by confidence')}:")
        print(
            f"\t{'':<10}"
            + "".join(f"{libelle_niveau(c):>10}" for c in NIVEAUX)
        )
        for s in NIVEAUX:
            print(
                f"\t{libelle_niveau(s):<10}"
                + "".join(f"{tableau[(s, c)]:>10}" for c in NIVEAUX)
            )
        print(t("By test:"))
        for (test_id, test_nom), nombre in par_test(constats, limite=15):
            print(f"\t{nombre:>4}  {test_id} {test_nom}")
        print(t("By file:"))
        for fichier, nombre in par_fichier(constats):
            print(f"\t{nombre:>4}  {fichier}")

    def _bandit_detail(self, constat):
        print(f"\n[{constat.test_id}] {constat.test_nom}")
        print(
            f"{t('Severity')}: {libelle_niveau(constat.severite)},"
            f" {t('Confidence')}: {libelle_niveau(constat.confiance)}"
        )
        lieu = f"{constat.fichier}:{constat.ligne}"
        if constat.colonne is not None:
            lieu += f":{constat.colonne + 1}"
        print(f"{t('File')}: {lieu}")
        print(constat.texte)
        if constat.cwe:
            lien = f" {constat.lien_cwe}" if constat.lien_cwe else ""
            print(f"CWE-{constat.cwe}{lien}")
        lignes = code_affichable(constat)
        if lignes:
            if constat.test_id in TESTS_SECRETS:
                print(t("String literals are masked: they may hold a secret."))
            largeur = len(str(lignes[-1][0]))
            for numero, texte, signalee in lignes:
                marque = ">" if signalee else " "
                print(f"\t{marque} {numero:>{largeur}} {texte}")
        if constat.plus_info:
            print(f"{t('More information:')} {constat.plus_info}")
