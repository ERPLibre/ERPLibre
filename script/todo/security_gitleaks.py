#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Gitleaks : les secrets commités dans les dépôts, et la lecture des scans.

Gitleaks cherche des secrets — jetons, clés, mots de passe — par des règles
d'expressions régulières et d'entropie, soit dans l'historique git d'un
dépôt (`git log -p`), soit dans les fichiers d'un dossier, soit dans ce qui
est indexé pour le prochain commit. Ce module pose Gitleaks, lance le scan
dans un dossier horodaté, puis lit les rapports JSON : résumé, constats
filtrés, comparaison de deux scans, faux positif, export Markdown.

La ligne de commande dépend de la version, lue dans `gitleaks version` :

- à partir de 8.19.1, les sous-commandes `git [dépôt]` et `dir [chemin]`
  (8.19.0 les déclare, mais y lit un drapeau `--source` qu'elles n'ont
  pas : leur argument n'y fonctionne pas) ;
- `git --staged` ne lit l'index qu'à partir de 8.20.0 : de 8.19.1 à
  8.19.3, le drapeau est accepté puis ignoré, et le scan parcourt tout
  l'historique. L'index passe donc par `protect --staged` avant 8.20 ;
- avant 8.19.1, `detect --source X` (avec `--no-git` pour les fichiers)
  et `protect --staged --source X`. Ces deux-là restent acceptées,
  cachées, par les versions récentes : une version illisible prend donc
  cette voie, qui fonctionne sur toute la série 8. La série 7 a une autre
  syntaxe et est refusée.

Le secret ne quitte jamais Gitleaks : `--redact` le masque dans ses
journaux et dans le rapport, puis `assainir` ne garde du rapport que des
champs qui n'en dérivent pas — `Secret`, `Match` et `Line` sont retirés, de
même que le courriel de l'auteur et le lien vers la forge. Rien de ce qui
s'affiche, se compare ou s'exporte ne porte donc la valeur.

Gitleaks sort en 1 sur une fuite comme sur une erreur ; `--exit-code`
déplace la fuite sur CODE_FUITES pour que 1 ne signifie plus que l'erreur
(un scan partiel, dont le rapport est écrit quand même). Avant 8.18.2, la
syntaxe ancienne journalise certaines erreurs de scan sans changer son
code : 0 sans constat. Ces scans-là tournent sortie capturée, et une ligne
de niveau erreur dans leur journal les rend partiels.

Chaque scan tourne DANS le dossier scanné, la source valant « . » : les
chemins du rapport et les empreintes sont relatifs au dépôt, et le
`.gitleaksignore` lu est celui de sa racine, là où le faux positif
s'ajoute. Sans `--config`, Gitleaks prend ses règles de GITLEAKS_CONFIG,
de GITLEAKS_CONFIG_TOML, puis du `.gitleaks.toml` de la source : un dépôt
scanné peut donc redéfinir ses propres règles. Le manifeste le note, le
résumé et l'export l'affichent.

Les fonctions du haut sont pures, pour se tester sans Gitleaks ; le mixin du
bas porte le dialogue.
"""

import datetime
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from collections import Counter, namedtuple

import click

from script.todo import security_tools, todo_install
from script.todo.todo_i18n import t

OUTIL = "gitleaks"
BINAIRE = "gitleaks"
DEPOT = "gitleaks/gitleaks"
URL_PROJET = "https://github.com/gitleaks/gitleaks"
# Le paquet s'appelle gitleaks dans les quatre familles, mais pas dans
# chaque version : Debian 12 et les dérivées de RHEL n'en ont pas, même
# dans EPEL. `paquet_disponible` interroge le gestionnaire avant que son
# plan soit proposé ; sans paquet, la voie est la release GitHub. Les
# versions empaquetées par les distributions à support long précèdent
# 8.19 : la syntaxe ancienne leur reste nécessaire.
PAQUETS = {famille: [BINAIRE] for famille in todo_install.FAMILIES}
FORMULE_BREW = "gitleaks"
# La question posée au gestionnaire : le code 0 dit que le paquet est
# proposé par un dépôt configuré, sans dépendre de la langue de la sortie.
DISPONIBILITE = {
    "apt-get": ["apt-cache", "show", BINAIRE],
    "dnf": ["dnf", "-q", "info", BINAIRE],
    "pacman": ["pacman", "-Si", BINAIRE],
    "zypper": [
        "zypper",
        "--non-interactive",
        "--quiet",
        "search",
        "--match-exact",
        BINAIRE,
    ],
}
# dnf peut rafraîchir ses métadonnées avant de répondre.
DELAI_DISPONIBILITE = 120

NOM_MANIFESTE = "gitleaks-run.json"
NOM_MARKDOWN = "gitleaks-report.md"
NOM_IGNORE = ".gitleaksignore"
NOM_CONFIG = ".gitleaks.toml"
# Les variables qui imposent des règles à Gitleaks, avant le .gitleaks.toml
# de la source.
VARIABLES_CONFIG = ("GITLEAKS_CONFIG", "GITLEAKS_CONFIG_TOML")
# Une ligne par dépôt, chemin relatif à la racine d'ERPLibre (Google Repo).
PROJECT_LIST = os.path.join(".repo", "project.list")

MODE_HISTORIQUE = "git"
MODE_FICHIERS = "dir"
MODE_INDEXE = "staged"

SYNTAXE_MODERNE = "modern"
SYNTAXE_ANCIENNE = "legacy"
# Les versions où la ligne de commande change.
VERSION_SOUS_COMMANDES = (8, 19, 1)
VERSION_INDEXE_MODERNE = (8, 20)
VERSION_SANS_BANNIERE = (8, 13)
VERSION_LOG_OPTS = (8, 16)
VERSION_MIN = (8, 0)
# La première version dont la syntaxe ancienne sort en 1 sur toute erreur
# de scan.
VERSION_SORTIE_SUR_ERREUR = (8, 18, 2)

# Le niveau d'une ligne du journal de Gitleaks (zerolog) : trois lettres,
# entourées de codes de couleur même hors terminal.
_COULEUR = re.compile(r"\x1b\[[0-9;]*m")
_NIVEAU_ERREUR = re.compile(r"(?:^|\s)(?:ERR|FTL|PNC)(?:\s|$)", re.MULTILINE)
LIGNES_ERREUR = 5
# Ouvrir le .gitleaksignore sans suivre un lien symbolique.
_SANS_LIEN = getattr(os, "O_NOFOLLOW", 0)

# Code de sortie demandé pour « des fuites trouvées » ; 0 et 1 gardent leur
# sens (rien, erreur), 2 est celui d'un panic Go et 126 d'un drapeau inconnu.
CODE_FUITES = 3

ETAT_PROPRE = "clean"
ETAT_FUITES = "leaks"
ETAT_PARTIEL = "partial"
ETAT_ECHEC = "failed"

# Les champs du rapport Gitleaks qui survivent à `assainir`.
CHAMPS_GARDES = (
    "RuleID",
    "Description",
    "File",
    "SymlinkFile",
    "StartLine",
    "EndLine",
    "StartColumn",
    "EndColumn",
    "Commit",
    "Date",
    "Author",
    "Tags",
    "Entropy",
    "Fingerprint",
)

# Constat d'un scan, sans rien qui dérive du secret.
Constat = namedtuple(
    "Constat",
    (
        "depot",
        "regle",
        "fichier",
        "ligne",
        "commit",
        "date",
        "empreinte",
        "description",
    ),
)


# --- Installation ----------------------------------------------------------


def motifs_release(systeme, arch):
    """(motif de l'archive, motif des sommes) d'une release GitHub.

    Les archives se nomment `gitleaks_<X.Y.Z>_<système>_<arch>.tar.gz`, où
    amd64 s'écrit x64 ; les sommes, `gitleaks_<X.Y.Z>_checksums.txt`.
    """
    nom_arch = {"amd64": "x64", "arm64": "arm64"}[arch]
    return (
        rf"gitleaks_\d+\.\d+\.\d+_{systeme}_{nom_arch}\.tar\.gz",
        r"gitleaks_\d+\.\d+\.\d+_checksums\.txt",
    )


INSTALLATION = security_tools.Installation(
    "Gitleaks",
    BINAIRE,
    paquets=PAQUETS,
    brew=FORMULE_BREW,
    release=(DEPOT, motifs_release),
    url=URL_PROJET,
)
# La même installation, sans paquet : là où le gestionnaire n'en propose
# pas, `SecurityToolMixin._secu_installer` passe ainsi à la release.
INSTALLATION_SANS_PAQUET = security_tools.Installation(
    "Gitleaks",
    BINAIRE,
    release=(DEPOT, motifs_release),
    url=URL_PROJET,
)


def paquet_disponible(famille=None, plateforme=None, executer=None):
    """Le gestionnaire de paquets de cette machine propose-t-il gitleaks ?

    Sur macOS, Homebrew a toujours la formule : vrai. Sous Linux, la
    commande de DISPONIBILITE de la famille doit sortir en 0 ; une famille
    inconnue, une commande absente ou trop lente donnent faux, et la
    release prend le relais. `executer(commande)` rend (code, sortie).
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
    """Les étapes qui mettent Gitleaks à jour par le gestionnaire de paquets.

    apt-get, pacman et zypper mettent à jour par leur commande
    d'installation ; dnf et Homebrew répondent « déjà installé » et
    demandent leur verbe `upgrade`. Vide si aucun chemin connu.
    """
    which = which or shutil.which
    plateforme = plateforme or sys.platform
    if plateforme == "darwin":
        return [["brew", "upgrade", FORMULE_BREW]] if which("brew") else []
    famille = famille or todo_install.family()
    if famille == "dnf":
        return [["sudo", "dnf", "upgrade", "-y", BINAIRE]]
    return security_tools.plan_paquets(
        PAQUETS, famille=famille, plateforme=plateforme, which=which
    )


def vient_d_une_release(chemin):
    """Le binaire est-il celui que la release a posé dans `~/.local/bin` ?
    Il se met alors à jour par la release, aucun paquet ne le possède."""
    dossier = os.path.expanduser(security_tools.DOSSIER_LOCAL_BIN)
    return os.path.dirname(os.path.abspath(chemin)) == os.path.normpath(
        dossier
    )


# --- Version et commande ---------------------------------------------------


def lire_version(texte):
    """La version de la sortie de `gitleaks version` (« 8.30.1 » ou
    « v8.18.4 »), ou None quand le binaire a été construit sans version."""
    return security_tools.version(texte)


def version_installee(chemin, executer=None):
    """(texte, version) : la sortie de `gitleaks version` et la version
    qu'on en tire, ou, quand le binaire n'en annonce pas, celle du paquet
    installé. `version` vaut None si aucune des deux ne se lit."""
    executer = executer or security_tools.sortie
    _, texte = executer([chemin, "version"])
    version = lire_version(texte)
    if version is None:
        version = security_tools.version_paquet(BINAIRE, executer=executer)
    return texte, version


def syntaxe(version):
    """SYNTAXE_MODERNE à partir de 8.19.1, SYNTAXE_ANCIENNE avant ou quand
    la version est inconnue, None pour une version antérieure à la série
    8."""
    if version is None:
        return SYNTAXE_ANCIENNE
    if version < VERSION_MIN:
        return None
    if version >= VERSION_SOUS_COMMANDES:
        return SYNTAXE_MODERNE
    return SYNTAXE_ANCIENNE


def verbe(mode, version):
    """Les mots qui suivent le binaire pour `mode` : la sous-commande et le
    drapeau qui choisit ce qui est lu. Lève ValueError sur un mode inconnu
    ou une version hors série 8.

    En syntaxe moderne, l'index passe encore par `protect --staged` avant
    8.20, où `git --staged` scannerait tout l'historique.
    """
    forme = syntaxe(version)
    if forme is None or mode not in (
        MODE_HISTORIQUE,
        MODE_FICHIERS,
        MODE_INDEXE,
    ):
        raise ValueError(mode)
    if mode == MODE_INDEXE:
        if forme == SYNTAXE_MODERNE and version >= VERSION_INDEXE_MODERNE:
            return ["git", "--staged"]
        return ["protect", "--staged"]
    if forme == SYNTAXE_MODERNE:
        return ["dir" if mode == MODE_FICHIERS else "git"]
    if mode == MODE_FICHIERS:
        return ["detect", "--no-git"]
    return ["detect"]


def sous_commandes(version):
    """Les trois façons de lancer Gitleaks pour `version`, historique,
    fichiers puis index, chacune en une chaîne ; [] hors série 8."""
    if syntaxe(version) is None:
        return []
    return [
        " ".join(verbe(mode, version))
        for mode in (MODE_HISTORIQUE, MODE_FICHIERS, MODE_INDEXE)
    ]


def peut_taire_une_erreur(version):
    """La commande de `version` peut-elle journaliser une erreur de scan et
    sortir en 0 ? Vrai pour la syntaxe ancienne avant 8.18.2, et pour une
    version inconnue, qui prend cette syntaxe."""
    if syntaxe(version) != SYNTAXE_ANCIENNE:
        return False
    return version is None or version < VERSION_SORTIE_SUR_ERREUR


def erreur_journalisee(texte):
    """Le journal de Gitleaks porte-t-il une ligne de niveau erreur (ERR,
    FTL ou PNC) ? Les codes de couleur sont retirés avant la recherche."""
    return bool(_NIVEAU_ERREUR.search(_COULEUR.sub("", texte or "")))


def dernieres_lignes(texte, nombre=LIGNES_ERREUR):
    """Les `nombre` dernières lignes non vides de `texte`, sans couleur."""
    lignes = [
        ligne
        for ligne in _COULEUR.sub("", texte or "").splitlines()
        if ligne.strip()
    ]
    return "\n".join(lignes[-nombre:])


def accepte_log_opts(version):
    """`--log-opts` n'est vérifié sur `detect` qu'à partir de 8.16 ; une
    version inconnue ne le reçoit pas."""
    return version is not None and version >= VERSION_LOG_OPTS


def options_historique(nombre):
    """La valeur de `--log-opts` qui borne l'historique aux `nombre` derniers
    commits de toutes les branches ; "" pour l'historique entier.

    Gitleaks remplace ses options `git log` par celles-ci : `--all` et
    `--full-history` y sont donc repris. Lève ValueError sous 1.
    """
    if not nombre:
        return ""
    nombre = int(nombre)
    if nombre < 1:
        raise ValueError(nombre)
    return f"--all --full-history --max-count={nombre}"


def commande_scan(
    mode, rapport, version, source=".", log_opts="", gitleaks=BINAIRE
):
    """La commande d'un scan, en liste d'arguments.

    `mode` : MODE_HISTORIQUE, MODE_FICHIERS ou MODE_INDEXE. `rapport` est un
    chemin absolu : la commande tourne dans le dossier scanné. La
    sous-commande vient de `verbe` ; `git` et `dir` prennent la source en
    dernier argument, `detect` et `protect` par `--source`. `--redact` est
    toujours là ; `--no-banner` seulement à partir de 8.13, où il existe.
    `log_opts` ne vaut que pour l'historique et passe en
    `--log-opts=<valeur>` : sa valeur commence par `--`, que la forme
    séparée ferait lire comme un drapeau. Lève ValueError sur un mode
    inconnu, une version hors série 8, ou des `log_opts` qu'elle n'accepte
    pas.
    """
    mots = verbe(mode, version)
    if log_opts and (mode != MODE_HISTORIQUE or not accepte_log_opts(version)):
        raise ValueError(log_opts)
    positionnelle = mots[0] in ("git", "dir")
    commande = [gitleaks, *mots]
    if not positionnelle:
        commande += ["--source", source]
    commande += [
        "--redact",
        "--report-format",
        "json",
        "--report-path",
        rapport,
        "--exit-code",
        str(CODE_FUITES),
    ]
    if version is not None and version >= VERSION_SANS_BANNIERE:
        commande.append("--no-banner")
    if log_opts:
        commande.append(f"--log-opts={log_opts}")
    if positionnelle:
        commande.append(source)
    return commande


def issue(code, rapport_present, erreur_au_journal=False):
    """L'état d'un scan d'après son code de sortie, son rapport, et une
    erreur lue dans son journal.

    Une fuite annoncée sans rapport est un échec : rien ne la décrit. Un
    autre code avec rapport est un scan partiel, que Gitleaks écrit avant
    de sortir en erreur. `erreur_au_journal` rend partiel, ou en échec sans
    rapport, un scan dont le code dit propre ou fuites.
    """
    if not erreur_au_journal:
        if code == 0:
            return ETAT_PROPRE
        if code == CODE_FUITES and rapport_present:
            return ETAT_FUITES
    if rapport_present and (code != CODE_FUITES or erreur_au_journal):
        return ETAT_PARTIEL
    return ETAT_ECHEC


def variables_config(environ=None):
    """Les variables de VARIABLES_CONFIG posées et non vides dans
    `environ` (os.environ par défaut) : elles imposent les règles."""
    environ = os.environ if environ is None else environ
    return [nom for nom in VARIABLES_CONFIG if environ.get(nom)]


def config_du_depot(une):
    """La cible porte-t-elle un `.gitleaks.toml` que Gitleaks lira ? Il est
    cherché dans la source, et seulement quand c'est un dossier."""
    return une.get("source") == "." and os.path.isfile(
        os.path.join(une.get("dossier", ""), NOM_CONFIG)
    )


# --- Cibles ----------------------------------------------------------------


def depots_project_list(texte):
    """Les chemins de `.repo/project.list`, un par ligne, relatifs à la
    racine. Les lignes vides, les commentaires, les chemins absolus et ceux
    qui remontent par `..` sont écartés, les doublons aussi."""
    depots = []
    for ligne in texte.splitlines():
        chemin = ligne.strip()
        if not chemin or chemin.startswith("#") or os.path.isabs(chemin):
            continue
        if ".." in chemin.replace("\\", "/").split("/"):
            continue
        if chemin not in depots:
            depots.append(chemin)
    return depots


def est_depot_git(dossier):
    """Le dossier porte-t-il un `.git` — dossier, fichier d'un worktree, ou
    lien de Google Repo ?"""
    return os.path.lexists(os.path.join(dossier, ".git"))


def cible(chemin, base):
    """La cible d'un scan : {"chemin", "dossier", "source"}.

    `chemin` est relatif à `base` ou absolu. `dossier` est le dossier où le
    scan tourne, `source` ce qu'il y lit : « . » pour un dossier, le nom du
    fichier pour un fichier seul.
    """
    absolu = os.path.normpath(os.path.join(base, os.path.expanduser(chemin)))
    if os.path.isfile(absolu):
        return {
            "chemin": chemin,
            "dossier": os.path.dirname(absolu),
            "source": os.path.basename(absolu),
        }
    return {"chemin": chemin, "dossier": absolu, "source": "."}


def nom_rapport(numero, chemin):
    """Le nom du JSON d'une cible dans le dossier du scan : numéroté, pour
    que deux chemins réduits au même suffixe ne s'écrasent pas."""
    libelle = "erplibre" if chemin in (".", "") else chemin
    return f"{numero:03d}_{security_tools.suffixe_sur(libelle)}.json"


# --- Rapports --------------------------------------------------------------


def assainir(brut):
    """Le rapport JSON de Gitleaks réduit à CHAMPS_GARDES, constat par
    constat. Tout ce qui n'est pas une liste de dicts donne []."""
    if not isinstance(brut, list):
        return []
    return [
        {cle: constat[cle] for cle in CHAMPS_GARDES if cle in constat}
        for constat in brut
        if isinstance(constat, dict)
    ]


def _entier(valeur):
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return 0


def _texte(valeur):
    """`valeur` en chaîne, "" pour None : un champ nul du rapport ne devient
    pas « None »."""
    return "" if valeur is None else str(valeur)


def empreinte_de(constat):
    """L'empreinte de Gitleaks, ou celle qu'il aurait calculée :
    `commit:fichier:règle:ligne`, sans le commit hors historique."""
    if constat.get("Fingerprint"):
        return _texte(constat["Fingerprint"])
    champs = [
        _texte(constat.get("File")),
        _texte(constat.get("RuleID")),
        str(_entier(constat.get("StartLine"))),
    ]
    if constat.get("Commit"):
        champs.insert(0, _texte(constat["Commit"]))
    return ":".join(champs)


def constats_depuis(brut, depot):
    """Les constats d'un rapport JSON, assaini au passage."""
    return [
        Constat(
            _texte(depot),
            _texte(c.get("RuleID")),
            _texte(c.get("File")),
            _entier(c.get("StartLine")),
            _texte(c.get("Commit")),
            _texte(c.get("Date")),
            empreinte_de(c),
            _texte(c.get("Description")),
        )
        for c in assainir(brut)
    ]


class Execution:
    """Un scan gardé : son manifeste et les constats de toutes ses cibles.

    Le manifeste `gitleaks-run.json` porte `mode`, `version`, `date`,
    `log_opts` (la fenêtre d'historique, "" pour tout), `complet` (faux
    tant que le scan n'est pas allé au bout de ses cibles), `config_env`
    (les VARIABLES_CONFIG posées) et `depots`, une entrée par cible :
    `chemin`, `dossier`, `source`, `rapport` (nom du JSON dans le dossier
    du scan), `etat`, `code`, `config_depot`.
    """

    def __init__(self, manifeste, constats, dossier="", illisibles=()):
        self.manifeste = manifeste
        self.constats = constats
        self.dossier = dossier
        self.illisibles = list(illisibles)

    @classmethod
    def lire(cls, dossier):
        """Le scan d'un dossier ; lève OSError ou ValueError si son
        manifeste est illisible ou si `depots` n'y est pas une liste. Une
        entrée qui n'est pas un dict est ignorée ; un rapport illisible est
        compté dans `illisibles` sans arrêter la lecture."""
        manifeste = security_tools.lire_json(
            os.path.join(dossier, NOM_MANIFESTE)
        )
        if not isinstance(manifeste, dict) or not isinstance(
            manifeste.get("depots"), list
        ):
            raise ValueError(NOM_MANIFESTE)
        execution = cls(manifeste, [], dossier=dossier)
        for entree in execution.depots:
            nom = os.path.basename(_texte(entree.get("rapport")))
            if not nom:
                continue
            chemin = _texte(entree.get("chemin"))
            try:
                brut = security_tools.lire_json(os.path.join(dossier, nom))
            except (OSError, ValueError):
                execution.illisibles.append(chemin or nom)
                continue
            execution.constats += constats_depuis(brut, chemin)
        return execution

    @property
    def nom(self):
        return os.path.basename(self.dossier.rstrip(os.sep))

    @property
    def mode(self):
        return self.manifeste.get("mode", "")

    @property
    def version(self):
        return self.manifeste.get("version", "")

    @property
    def date(self):
        return self.manifeste.get("date", "")

    @property
    def log_opts(self):
        return _texte(self.manifeste.get("log_opts"))

    @property
    def complet(self):
        return self.manifeste.get("complet", True) is not False

    @property
    def config_env(self):
        valeur = self.manifeste.get("config_env")
        return [_texte(v) for v in valeur] if isinstance(valeur, list) else []

    @property
    def depots(self):
        """Les entrées du manifeste qui sont des dicts non vides."""
        depots = self.manifeste.get("depots")
        if not isinstance(depots, list):
            return []
        return [d for d in depots if isinstance(d, dict) and d]

    @property
    def chemins(self):
        return {_texte(d.get("chemin")) for d in self.depots}

    @property
    def configs_depots(self):
        """Les chemins des cibles scannées avec leur propre .gitleaks.toml."""
        return [
            _texte(d.get("chemin"))
            for d in self.depots
            if d.get("config_depot")
        ]

    def entree(self, chemin):
        """L'entrée du manifeste de la cible `chemin`, ou None."""
        for depot in self.depots:
            if depot.get("chemin") == chemin:
                return depot
        return None


def resume(constats, limite=10):
    """{"regles", "depots", "fichiers"} : [(nom, nombre)], le plus chargé
    d'abord, `limite` au plus chacun. Un fichier se nomme avec son dépôt."""
    return {
        "regles": Counter(c.regle for c in constats).most_common(limite),
        "depots": Counter(c.depot for c in constats).most_common(limite),
        "fichiers": Counter(
            _lieu(c.depot, c.fichier) for c in constats
        ).most_common(limite),
    }


def _lieu(depot, fichier):
    return fichier if depot in (".", "") else f"{depot}/{fichier}"


def filtrer(constats, filtre):
    """Les constats dont la règle commence par `filtre`, ou dont le dépôt ou
    le fichier le contient, sans égard à la casse ; tous si `filtre` est
    vide."""
    filtre = (filtre or "").strip().lower()
    if not filtre:
        return list(constats)
    return [
        c
        for c in constats
        if c.regle.lower().startswith(filtre)
        or filtre in _lieu(c.depot, c.fichier).lower()
    ]


def _cle(constat):
    """Le même constat d'un scan à l'autre : même dépôt, même empreinte."""
    return (constat.depot, constat.empreinte)


def comparer(ancien, nouveau):
    """{"apparus", "resolus"} de la liste `ancien` à la liste `nouveau`,
    chacune dans l'ordre du scan qui la porte.

    L'empreinte porte le commit dans un scan d'historique et pas dans un
    scan de fichiers : deux scans de modes différents ne se comparent pas
    constat à constat.
    """
    avant = {_cle(c) for c in ancien}
    apres = {_cle(c) for c in nouveau}
    return {
        "apparus": [c for c in nouveau if _cle(c) not in avant],
        "resolus": [c for c in ancien if _cle(c) not in apres],
    }


def avertissements_comparaison(ancien, nouveau):
    """Les raisons, traduites, pour lesquelles l'écart entre deux
    Executions ne se lit pas comme « corrigé » ou « introduit » : modes
    différents, fenêtre d'historique bornée, cibles différentes, scan
    interrompu. [] quand les deux scans couvrent la même chose."""
    messages = []
    if ancien.mode != nouveau.mode:
        messages.append(
            t(
                "The two scans use different modes: their fingerprints do"
                " not match."
            )
        )
    if ancien.log_opts or nouveau.log_opts:
        messages.append(
            t(
                "At least one scan reads only the last commits: a finding"
                " whose commit left that window shows as resolved, yet stays"
                " in the history."
            )
        )
    if ancien.chemins != nouveau.chemins:
        messages.append(
            t(
                "The two scans do not cover the same targets: the findings"
                " of a target scanned only once show as new or resolved."
            )
        )
    if not (ancien.complet and nouveau.complet):
        messages.append(
            t("At least one scan was interrupted before its last target.")
        )
    return messages


def ligne_ignore_valide(empreinte):
    """Une empreinte que `.gitleaksignore` lira comme telle : non vide, sur
    une seule ligne, sans `#` au début qui en ferait un commentaire."""
    return bool(
        empreinte
        and empreinte == empreinte.strip()
        and "\n" not in empreinte
        and "\r" not in empreinte
        and not empreinte.startswith("#")
    )


def ajouter_ignore(texte, empreinte):
    """(texte, ajoutée) : `texte` d'un `.gitleaksignore` avec `empreinte` en
    dernière ligne, et False quand elle y était déjà. Gitleaks rogne chaque
    ligne : la comparaison le fait aussi. Lève ValueError sur une empreinte
    invalide."""
    if not ligne_ignore_valide(empreinte):
        raise ValueError(empreinte)
    texte = texte or ""
    if empreinte in (ligne.strip() for ligne in texte.splitlines()):
        return texte, False
    if texte and not texte.endswith("\n"):
        texte += "\n"
    return f"{texte}{empreinte}\n", True


def refus_ignore(fichier):
    """None quand `fichier` peut recevoir une empreinte, sinon la raison,
    traduite, du refus.

    Le `.gitleaksignore` est à la racine d'un dépôt scanné, souvent tiers :
    un lien symbolique y ferait écrire ailleurs, et un tube nommé bloquerait
    la lecture. Seul un fichier ordinaire, ou un fichier absent qui sera
    créé, est accepté.
    """
    try:
        etat = os.lstat(fichier)
    except FileNotFoundError:
        return None
    except OSError as erreur:
        return str(erreur)
    if stat.S_ISLNK(etat.st_mode):
        return t("%s is a symbolic link: it is left untouched.") % fichier
    if not stat.S_ISREG(etat.st_mode):
        return t("%s is not a regular file: it is left untouched.") % fichier
    return None


def commit_court(commit):
    return commit[:12]


def en_markdown(execution):
    """Le scan en Markdown : en-tête, cibles en échec, comptes par règle,
    puis un tableau des constats. Ni secret, ni extrait, ni auteur."""

    def cellule(texte):
        return str(texte or "").replace("|", "\\|").replace("\n", " ")

    constats = execution.constats
    lignes = [
        f"# Gitleaks — {execution.nom}",
        "",
        f"- {t('Date:')} {execution.date}",
        f"- {t('Gitleaks version:')} {execution.version or '?'}",
        f"- {t('Scan mode:')} {execution.mode}",
    ]
    if execution.log_opts:
        lignes.append(f"- {t('History limited by:')} `{execution.log_opts}`")
    lignes += [
        f"- {t('Targets scanned:')} {len(execution.depots)}",
        f"- {t('Findings:')} {len(constats)}",
        "",
    ]
    if not execution.complet:
        lignes += [
            f"⚠ {t('Scan interrupted: only the targets listed here were scanned.')}",
            "",
        ]
    if execution.config_env:
        lignes += [
            f"⚠ {t('Rules set by the environment:')}"
            f" {', '.join(execution.config_env)}",
            "",
        ]
    configs = execution.configs_depots
    if configs:
        lignes += [
            f"## {t('Targets with their own .gitleaks.toml')}"
            f" ({len(configs)})",
            "",
        ]
        lignes += [f"- {cellule(c)}" for c in configs]
        lignes.append("")
    echecs = [
        d for d in execution.depots if d.get("etat") in (ETAT_ECHEC, None)
    ]
    if echecs:
        lignes += [f"## {t('Failed targets')} ({len(echecs)})", ""]
        lignes += [f"- {cellule(d.get('chemin'))}" for d in echecs]
        lignes.append("")
    lignes += [f"## {t('Findings by rule')}", ""]
    if not constats:
        return "\n".join(lignes + [t("None."), ""])
    lignes += [f"| {t('Rule')} | {t('Count')} |", "|---|---|"]
    for regle, nombre in resume(constats, limite=None)["regles"]:
        lignes.append(f"| {cellule(regle)} | {nombre} |")
    lignes += [
        "",
        f"## {t('Findings')}",
        "",
        f"| {t('Rule')} | {t('Repository')} | {t('File')} | {t('Line')}"
        f" | {t('Commit')} | {t('Date')} | {t('Fingerprint')} |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in constats:
        lignes.append(
            f"| {cellule(c.regle)} | {cellule(c.depot)}"
            f" | {cellule(c.fichier)} | {c.ligne}"
            f" | {cellule(commit_court(c.commit))} | {cellule(c.date)}"
            f" | `{cellule(c.empreinte)}` |"
        )
    lignes.append("")
    return "\n".join(lignes)


def manifeste(
    mode,
    version,
    depots,
    maintenant=None,
    log_opts="",
    complet=True,
    config_env=(),
):
    """Le manifeste d'un scan, prêt pour json.dumps ; ses champs sont
    décrits par Execution."""
    maintenant = maintenant or datetime.datetime.now()
    return {
        "outil": OUTIL,
        "mode": mode,
        "version": ".".join(str(n) for n in version) if version else "",
        "date": maintenant.isoformat(timespec="seconds"),
        "log_opts": log_opts,
        "complet": complet,
        "config_env": list(config_env),
        "depots": depots,
    }


# --- Tableau de bord -------------------------------------------------------

NOM_TABLEAU = "Gitleaks"
# Les règles, les dépôts et les cibles incomplètes cités dans le détail,
# les plus chargés d'abord.
ELEMENTS_CITES = 5


def resume_tableau_de_bord(base=None):
    """La ligne de Gitleaks au tableau de bord, lue dans le dernier scan
    rangé sous `base`.

    ETAT_CRITIQUE dès que le scan porte un constat : un secret commité reste
    lisible dans l'historique même après sa suppression. Sans constat,
    ETAT_ATTENTION quand le scan n'a pas tout lu — interrompu, une cible en
    échec ou partielle, un rapport illisible — puisque « rien trouvé » n'y
    vaut que pour ce qui a été lu ; ETAT_OK sinon. Le détail nomme les
    règles et les dépôts, jamais un secret : les constats sont déjà
    assainis à la lecture. Ne lance rien et ne lève jamais.
    """
    dossier = ""
    try:
        executions = security_tools.executions_connues(
            OUTIL, NOM_MANIFESTE, base=base
        )
        if not executions:
            return security_tools.resume_jamais(NOM_TABLEAU, cle=OUTIL)
        dossier = executions[0]
        execution = Execution.lire(dossier)
        constats = execution.constats
        incomplets = [
            d
            for d in execution.depots
            if d.get("etat") not in (ETAT_PROPRE, ETAT_FUITES)
        ]
        if constats:
            etat = security_tools.ETAT_CRITIQUE
        elif incomplets or execution.illisibles or not execution.complet:
            etat = security_tools.ETAT_ATTENTION
        else:
            etat = security_tools.ETAT_OK
        titre = (
            f"{len(constats)} {t('finding(s)')},"
            f" {len(execution.depots)} {t('target(s)')}"
        )
        details = [
            f"{t('Scan mode:')} {execution.mode or '?'}",
            f"{t('Gitleaks version:')} {execution.version or '?'}",
        ]
        if execution.log_opts:
            details.append(f"{t('History limited by:')} {execution.log_opts}")
        if not execution.complet:
            details.append(
                f"⚠ {t('Scan interrupted: only the targets listed here were scanned.')}"
            )
        for d in incomplets[:ELEMENTS_CITES]:
            if d.get("etat") == ETAT_PARTIEL:
                raison = t("partial scan, exit code")
            else:
                raison = t("failed, exit code")
            details.append(
                f"⚠ {d.get('chemin', '?')} ({raison} {d.get('code', '?')})"
            )
        if len(incomplets) > ELEMENTS_CITES:
            details.append(f"… {len(incomplets) - ELEMENTS_CITES}")
        if execution.illisibles:
            details.append(
                f"❌ {t('Report not readable:')}"
                f" {', '.join(execution.illisibles[:5])}"
            )
        if execution.config_env:
            details.append(
                f"⚠ {t('Rules set by the environment:')}"
                f" {', '.join(execution.config_env)}"
            )
        groupes = resume(constats, limite=ELEMENTS_CITES)
        if groupes["regles"]:
            details.append(t("By rule:"))
            details += [f"  {n:>4}  {r}" for r, n in groupes["regles"]]
        if groupes["depots"]:
            details.append(t("By repository:"))
            details += [f"  {n:>4}  {d}" for d, n in groupes["depots"]]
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


class GitleaksMenuMixin(security_tools.SecurityToolMixin):
    """TODO › Execute › Security › Gitleaks."""

    def prompt_execute_gitleaks(self):
        print(t("Gitleaks - Secrets committed in the repositories"))
        choices = [
            {"section": t("Gitleaks: installation")},
            {"prompt_description": t("Status of Gitleaks and its scans")},
            {"prompt_description": t("Install or update Gitleaks")},
            {"section": t("Gitleaks: scan")},
            {
                "prompt_description": t(
                    "Scan the git history of the ERPLibre repository"
                )
            },
            {
                "prompt_description": t(
                    "Scan the files of the ERPLibre folder, without git"
                )
            },
            {
                "prompt_description": t(
                    "Scan what is staged for the next commit"
                )
            },
            {
                "prompt_description": t(
                    "Scan every repository of .repo/project.list (long)"
                )
            },
            {"prompt_description": t("Scan a path of your choice")},
            {"section": t("Gitleaks: analysis")},
            {"prompt_description": t("Summary of a scan")},
            {"prompt_description": t("Findings of a scan, filtered")},
            {"prompt_description": t("Compare two scans")},
            {
                "prompt_description": t(
                    "Mark a finding as a false positive (.gitleaksignore)"
                )
            },
            {"prompt_description": t("Export a scan to Markdown")},
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.execute_gitleaks_status()
            elif status == "2":
                self.execute_gitleaks_install()
            elif status == "3":
                self.execute_gitleaks_scan_erplibre(MODE_HISTORIQUE)
            elif status == "4":
                self.execute_gitleaks_scan_erplibre(MODE_FICHIERS)
            elif status == "5":
                self.execute_gitleaks_scan_staged()
            elif status == "6":
                self.execute_gitleaks_scan_all()
            elif status == "7":
                self.execute_gitleaks_scan_path()
            elif status == "8":
                self.execute_gitleaks_summary()
            elif status == "9":
                self.execute_gitleaks_findings()
            elif status == "10":
                self.execute_gitleaks_compare()
            elif status == "11":
                self.execute_gitleaks_ignore()
            elif status == "12":
                self.execute_gitleaks_export()
            else:
                print(t("Command not found !"))

    # --- Installation ---

    def execute_gitleaks_status(self):
        chemin = security_tools.binaire(BINAIRE)
        if chemin:
            print(f"✅ {t('Gitleaks installed:')} {chemin}")
            self._gitleaks_afficher_version(chemin)
        else:
            print(f"⚠ {t('%s is not installed.') % INSTALLATION.nom}")
        dossier = security_tools.dossier_rapports(OUTIL)
        executions = security_tools.executions_connues(OUTIL, NOM_MANIFESTE)
        print(f"{t('Reports folder:')} {dossier}")
        print(f"{t('Scans kept:')} {len(executions)}")
        for chemin_scan in executions[:5]:
            self._gitleaks_ligne_execution(chemin_scan)

    def execute_gitleaks_install(self):
        chemin = security_tools.binaire(BINAIRE)
        if not chemin:
            chemin = self._secu_installer(self._gitleaks_installation())
        elif vient_d_une_release(chemin) and security_tools.systeme_et_arch():
            self._gitleaks_afficher_version(chemin)
            chemin = self._secu_installer_release(
                INSTALLATION, security_tools.systeme_et_arch()
            )
        else:
            self._gitleaks_afficher_version(chemin)
            etapes = plan_mise_a_jour() if paquet_disponible() else []
            if not etapes:
                print(t("Update Gitleaks from where it was installed."))
                return
            todo_install.ask_and_install(
                self.execute,
                etapes,
                f"💬 {t('Update Gitleaks through the package manager? (y/N): ')}",
                self._is_yes,
            )
            chemin = security_tools.binaire(BINAIRE)
        if chemin:
            self._gitleaks_afficher_version(chemin)

    def _gitleaks_installation(self):
        """INSTALLATION quand le gestionnaire de paquets propose gitleaks,
        sinon INSTALLATION_SANS_PAQUET, qui mène à la release : un plan
        de paquet qui échouerait après le mot de passe sudo n'est jamais
        proposé."""
        if paquet_disponible():
            return INSTALLATION
        print(t("The package manager offers no gitleaks package here."))
        return INSTALLATION_SANS_PAQUET

    def _gitleaks_assurer(self):
        """Le chemin de Gitleaks, installé au besoin ; None si refusé."""
        return security_tools.binaire(BINAIRE) or self._secu_installer(
            self._gitleaks_installation()
        )

    def _gitleaks_afficher_version(self, chemin):
        """Affiche la version et les commandes qui en découlent ; rend la
        version en tuple, ou None."""
        texte, version = version_installee(chemin)
        lue = ".".join(str(n) for n in version) if version else ""
        print(f"\t{t('Gitleaks version:')} {lue or texte.strip() or '?'}")
        commandes = sous_commandes(version)
        if not commandes:
            print(
                f"\t⚠ {t('Gitleaks before 8.0 is not supported: update it.')}"
            )
            return version
        print(f"\t{t('Commands:')} {', '.join(commandes)}")
        if peut_taire_une_erreur(version):
            print(
                f"\t{t('Before 8.18.2, a scan error may not change the exit code: TODO reads the log of the scan.')}"
            )
        return version

    # --- Scan ---

    def execute_gitleaks_scan_erplibre(self, mode):
        if mode == MODE_FICHIERS:
            print(
                t(
                    "Without git, Gitleaks reads every file of the folder,"
                    " ignored ones included (virtual environments, addons,"
                    " private/): it may take a while and report the secrets"
                    " kept in private/."
                )
            )
        racine = security_tools.racine()
        self._gitleaks_scanner([cible(".", racine)], mode, f"{mode}-erplibre")

    def execute_gitleaks_scan_staged(self):
        racine = security_tools.racine()
        reponse = input(
            f"💬 {t('Repository to check (Enter: ERPLibre): ')}"
        ).strip()
        chemin = reponse or "."
        dossier = os.path.normpath(
            os.path.join(racine, os.path.expanduser(chemin))
        )
        if not (os.path.isdir(dossier) and est_depot_git(dossier)):
            print(f"❌ {t('Not a git repository:')} {dossier}")
            return
        self._gitleaks_scanner(
            [cible(chemin, racine)],
            MODE_INDEXE,
            f"staged-{os.path.basename(dossier) or 'erplibre'}",
        )

    def execute_gitleaks_scan_all(self):
        racine = security_tools.racine()
        liste = os.path.join(racine, PROJECT_LIST)
        try:
            with open(liste, encoding="utf-8", errors="replace") as f:
                depots = depots_project_list(f.read())
        except OSError as erreur:
            print(f"❌ {t('Cannot read the repository list:')} {erreur}")
            return
        presents = [
            d for d in depots if os.path.isdir(os.path.join(racine, d))
        ]
        absents = len(depots) - len(presents)
        print(
            t("%s repositories to scan, %s listed but missing.")
            % (len(presents), absents)
        )
        if not presents:
            return
        mode, log_opts = self._gitleaks_choisir_mode_depots()
        if mode is None:
            return
        print(
            t(
                "Each repository is scanned in turn and keeps its own JSON in"
                " the same folder: this may take a long while."
            )
        )
        if not self._is_yes_default_yes(input(f"💬 {t('Start? (Y/n): ')}")):
            print(t("Nothing to do."))
            return
        self._gitleaks_scanner(
            [cible(d, racine) for d in presents],
            mode,
            f"{mode}-all-repos",
            log_opts=log_opts,
            capturer=True,
        )

    def _gitleaks_choisir_mode_depots(self):
        """(mode, log_opts) pour les dépôts de Google Repo, ou (None, "")."""
        reponse = input(
            f"💬 {t('1. git history, 2. files without git (default: 1): ')}"
        ).strip()
        if reponse == "2":
            return MODE_FICHIERS, ""
        if reponse not in ("", "1"):
            print(f"{t('Error, cannot understand value')} '{reponse}'")
            return None, ""
        nombre = input(
            f"💬 {t('Last commits per repository (Enter: whole history): ')}"
        ).strip()
        if not nombre:
            return MODE_HISTORIQUE, ""
        if not nombre.isdigit() or int(nombre) < 1:
            print(f"{t('Error, cannot understand value')} '{nombre}'")
            return None, ""
        return MODE_HISTORIQUE, options_historique(int(nombre))

    def execute_gitleaks_scan_path(self):
        reponse = input(f"💬 {t('Path to scan: ')}").strip()
        if not reponse:
            print(t("Nothing to do."))
            return
        absolu = os.path.abspath(os.path.expanduser(reponse))
        if not os.path.exists(absolu):
            print(f"❌ {t('Path not found:')} {absolu}")
            return
        mode = MODE_FICHIERS
        if os.path.isdir(absolu) and est_depot_git(absolu):
            choix = input(
                f"💬 {t('1. git history, 2. files without git (default: 1): ')}"
            ).strip()
            if choix in ("", "1"):
                mode = MODE_HISTORIQUE
            elif choix != "2":
                print(f"{t('Error, cannot understand value')} '{choix}'")
                return
        self._gitleaks_scanner(
            [cible(absolu, os.sep)],
            mode,
            f"{mode}-{os.path.basename(absolu.rstrip(os.sep)) or 'path'}",
        )

    def _gitleaks_scanner(
        self, cibles, mode, suffixe, log_opts="", capturer=False
    ):
        """Scanne chaque cible dans un même dossier d'exécution, écrit le
        manifeste, puis résume. Rend le dossier, ou None.

        `capturer` garde la sortie de Gitleaks hors du terminal et affiche
        une ligne de progression par cible : un échec s'y affiche, le
        scan continue avec la suivante. Avec plusieurs cibles, le
        manifeste est réécrit après chacune, `complet` à faux : un scan
        tué ou interrompu par Ctrl-C garde ce qu'il a déjà scanné, lisible
        par l'analyse. Ctrl-C est ensuite relancé.
        """
        chemin = self._gitleaks_assurer()
        if not chemin:
            return None
        texte, version = version_installee(chemin)
        if syntaxe(version) is None:
            print(
                f"❌ {t('Gitleaks before 8.0 is not supported: update it.')}"
            )
            return None
        if log_opts and not accepte_log_opts(version):
            print(
                t(
                    "This Gitleaks scans the whole history: update it to 8.16"
                    " or later to limit it."
                )
            )
            log_opts = ""
        try:
            dossier = security_tools.creer_dossier(OUTIL, suffixe)
        except OSError as erreur:
            print(f"❌ {t('Cannot create the reports folder:')} {erreur}")
            return None
        entrees = []
        config_env = variables_config()

        def garder(complet):
            security_tools.ecrire_prive(
                os.path.join(dossier, NOM_MANIFESTE),
                json.dumps(
                    manifeste(
                        mode,
                        version,
                        entrees,
                        log_opts=log_opts,
                        complet=complet,
                        config_env=config_env,
                    ),
                    indent=1,
                ),
            )

        try:
            for numero, une in enumerate(cibles, 1):
                if capturer:
                    print(
                        f"[{numero}/{len(cibles)}] {une['chemin']}", flush=True
                    )
                entree = self._gitleaks_une_cible(
                    chemin,
                    une,
                    mode,
                    dossier,
                    numero,
                    version,
                    log_opts,
                    capturer,
                )
                entrees.append(entree)
                self._gitleaks_ligne_cible(entree)
                if len(cibles) > 1:
                    garder(False)
        except KeyboardInterrupt:
            if entrees:
                garder(False)
                print(
                    f"\n⚠ {t('Scan interrupted: %s target(s) kept in %s') % (len(entrees), dossier)}"
                )
            else:
                shutil.rmtree(dossier, ignore_errors=True)
            raise
        if len(entrees) == 1 and entrees[0]["etat"] == ETAT_ECHEC:
            shutil.rmtree(dossier, ignore_errors=True)
            return None
        garder(True)
        print(f"\n✅ {t('Scan kept in:')} {dossier}")
        try:
            self._gitleaks_resume(Execution.lire(dossier))
        except (OSError, ValueError) as erreur:
            print(f"❌ {t('Report not readable:')} {erreur}")
        return dossier

    def _gitleaks_une_cible(
        self, chemin, une, mode, dossier, numero, version, log_opts, capturer
    ):
        """Scanne une cible ; rend son entrée de manifeste. Le rapport de
        Gitleaks est ramené à 0600 puis réécrit assaini.

        Une version qui peut taire une erreur tourne sortie capturée même
        hors `capturer` : son journal, masqué par `--redact`, s'affiche
        après le scan, et une ligne de niveau erreur y rend le scan
        partiel."""
        nom = nom_rapport(numero, une["chemin"])
        rapport = os.path.join(dossier, nom)
        commande = commande_scan(
            mode,
            rapport,
            version,
            source=une["source"],
            log_opts=log_opts,
            gitleaks=chemin,
        )
        surveiller = peut_taire_une_erreur(version)
        if capturer or surveiller:
            if not capturer:
                security_tools.afficher_commande(commande)
                print(t("The output of Gitleaks is shown once the scan ends."))
            code, journal = self._gitleaks_capturer(commande, une["dossier"])
            if not capturer and journal.strip():
                print(journal.rstrip())
        else:
            security_tools.afficher_commande(commande)
            code, journal = self._gitleaks_lancer(commande, une["dossier"]), ""
        present = os.path.isfile(rapport)
        etat = issue(code, present, surveiller and erreur_journalisee(journal))
        nombre = 0
        if present:
            security_tools.proteger(rapport)
            try:
                propre = assainir(security_tools.lire_json(rapport))
            except (OSError, ValueError):
                propre, etat = [], ETAT_ECHEC
            security_tools.ecrire_prive(rapport, json.dumps(propre, indent=1))
            nombre = len(propre)
        elif etat == ETAT_PROPRE:
            security_tools.ecrire_prive(rapport, "[]")
        entree = dict(
            une,
            rapport=nom,
            etat=etat,
            code=code,
            nombre=nombre,
            config_depot=config_du_depot(une),
        )
        if etat in (ETAT_ECHEC, ETAT_PARTIEL) and journal.strip():
            entree["erreur"] = dernieres_lignes(journal)
        return entree

    def _gitleaks_lancer(self, commande, dossier):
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

    @staticmethod
    def _gitleaks_capturer(commande, dossier):
        """(code, journal) d'un scan lancé sans terminal ni entrée, sans
        limite de durée : l'historique d'un gros dépôt prend des minutes.
        Le journal est stderr puis stdout, masqué par `--redact` ; (127,
        message) si la commande ne se lance pas."""
        try:
            fini = subprocess.run(
                commande,
                capture_output=True,
                text=True,
                cwd=dossier,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError) as erreur:
            return 127, str(erreur)
        return fini.returncode, (fini.stderr or "") + (fini.stdout or "")

    # --- Analyse ---

    def execute_gitleaks_summary(self):
        execution = self._gitleaks_choisir_execution()
        if execution:
            self._gitleaks_resume(execution)

    def execute_gitleaks_findings(self):
        execution = self._gitleaks_choisir_execution()
        if not execution:
            return
        constats = self._gitleaks_filtrer(execution)
        if not constats:
            return
        for numero, c in enumerate(constats, 1):
            self._gitleaks_afficher_constat(c, numero)
        print(f"\n{t('%s finding(s).') % len(constats)}")

    def execute_gitleaks_compare(self):
        if len(security_tools.executions_connues(OUTIL, NOM_MANIFESTE)) < 2:
            print(t("Two scans are needed to compare."))
            return
        print(t("Older scan:"))
        ancien = self._gitleaks_choisir_execution(defaut=1)
        if not ancien:
            return
        print(t("Newer scan:"))
        nouveau = self._gitleaks_choisir_execution(defaut=0)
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
            for c in constats:
                print(
                    f" {signe} [{c.regle}] {_lieu(c.depot, c.fichier)}:"
                    f"{c.ligne}"
                )

    def execute_gitleaks_ignore(self):
        execution = self._gitleaks_choisir_execution()
        if not execution:
            return
        constats = self._gitleaks_filtrer(execution)
        if not constats:
            return
        for numero, c in enumerate(constats, 1):
            self._gitleaks_afficher_constat(c, numero)
        index = self._secu_choisir(
            constats, t("Finding to mark as a false positive (default: %s): ")
        )
        if index is None:
            return
        constat = constats[index]
        entree = execution.entree(constat.depot) or {}
        if not entree.get("dossier"):
            print(f"❌ {t('The scan does not say where this repository is.')}")
            return
        fichier = os.path.join(entree["dossier"], NOM_IGNORE)
        self._gitleaks_ecrire_ignore(fichier, constat.empreinte)

    def _gitleaks_ecrire_ignore(self, fichier, empreinte):
        """Ajoute `empreinte` à `fichier` après confirmation, sans jamais
        doubler une ligne. `refus_ignore` écarte d'abord un lien ou un
        fichier spécial, et la lecture comme l'écriture ouvrent avec
        O_NOFOLLOW : un lien posé entre les deux n'est pas suivi non plus.
        """
        refus = refus_ignore(fichier)
        if refus:
            print(f"❌ {refus}")
            return
        try:
            descripteur = os.open(
                fichier, os.O_RDONLY | os.O_NONBLOCK | _SANS_LIEN
            )
        except FileNotFoundError:
            texte = ""
        except OSError as erreur:
            print(f"❌ {erreur}")
            return
        else:
            with os.fdopen(
                descripteur, encoding="utf-8", errors="replace"
            ) as f:
                texte = f.read()
        try:
            nouveau, ajoutee = ajouter_ignore(texte, empreinte)
        except ValueError:
            print(f"❌ {t('This fingerprint cannot go in .gitleaksignore.')}")
            return
        if not ajoutee:
            print(f"{t('Already in')} {fichier}")
            return
        print(f"{t('Line to add:')} {empreinte}")
        print(f"{t('File:')} {os.path.realpath(fichier)}")
        print(
            t(
                "Gitleaks then skips this finding; commit the file so that"
                " every scan of the repository does the same."
            )
        )
        if not self._is_yes(input(f"💬 {t('Confirm? (y/N): ')}")):
            print(t("Cancelled."))
            return
        try:
            descripteur = os.open(
                fichier,
                os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _SANS_LIEN,
                0o644,
            )
            with os.fdopen(descripteur, "w", encoding="utf-8") as f:
                f.write(nouveau)
        except OSError as erreur:
            print(f"❌ {erreur}")
            return
        print(f"✅ {t('Added to')} {fichier}")

    def execute_gitleaks_export(self):
        execution = self._gitleaks_choisir_execution()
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

    def _gitleaks_choisir_execution(self, defaut=0):
        """Le scan choisi parmi ceux gardés, le plus récent par défaut ; ou
        None."""
        executions = security_tools.executions_connues(OUTIL, NOM_MANIFESTE)
        if not executions:
            print(
                t("No scan yet: run « %s » first.")
                % t("Scan the git history of the ERPLibre repository")
            )
            return None
        for numero, chemin in enumerate(executions, 1):
            self._gitleaks_ligne_execution(chemin, numero=numero)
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

    def _gitleaks_filtrer(self, execution):
        """Les constats du scan qui passent le filtre demandé ; [] avec un
        message s'il n'en reste aucun."""
        filtre = input(f"💬 {t('Filter by rule ID or path (Enter: all): ')}")
        constats = filtrer(execution.constats, filtre)
        if not constats:
            print(t("No finding matches."))
        return constats

    def _gitleaks_ligne_execution(self, chemin, numero=None):
        try:
            execution = Execution.lire(chemin)
        except (OSError, ValueError):
            return
        tete = f"\t{numero}: " if numero else "\t"
        print(
            f"{tete}{execution.nom} — {len(execution.depots)}"
            f" {t('target(s)')}, {len(execution.constats)}"
            f" {t('finding(s)')}"
        )

    def _gitleaks_ligne_cible(self, entree):
        icone = {
            ETAT_PROPRE: "✅",
            ETAT_FUITES: "⚠",
            ETAT_PARTIEL: "⚠",
        }.get(entree["etat"], "❌")
        texte = (
            f"\t{icone} {entree['chemin']}: {entree['nombre']}"
            f" {t('finding(s)')}"
        )
        if entree["etat"] == ETAT_PARTIEL:
            texte += f" ({t('partial scan, exit code')} {entree['code']})"
        elif entree["etat"] == ETAT_ECHEC:
            texte += f" ({t('failed, exit code')} {entree['code']})"
        print(texte)
        if entree.get("erreur"):
            print("\t\t" + entree["erreur"].replace("\n", "\n\t\t"))

    def _gitleaks_resume(self, execution):
        constats = execution.constats
        print(f"\n── {t('Gitleaks scan')} {execution.nom} ──")
        print(f"{t('Date:')} {execution.date}")
        print(f"{t('Gitleaks version:')} {execution.version or '?'}")
        print(f"{t('Scan mode:')} {execution.mode}")
        if execution.log_opts:
            print(f"{t('History limited by:')} {execution.log_opts}")
        print(f"{t('Targets scanned:')} {len(execution.depots)}")
        if not execution.complet:
            print(
                f"⚠ {t('Scan interrupted: only the targets listed here were scanned.')}"
            )
        if execution.config_env:
            print(
                f"⚠ {t('Rules set by the environment:')}"
                f" {', '.join(execution.config_env)}"
            )
        configs = execution.configs_depots
        if configs:
            print(
                f"⚠ {t('Targets with their own .gitleaks.toml')}:"
                f" {len(configs)}"
            )
            for chemin in configs[:10]:
                print(f"\t{chemin}")
        echecs = [d for d in execution.depots if d.get("etat") == ETAT_ECHEC]
        if echecs:
            print(f"❌ {t('Failed targets')}: {len(echecs)}")
            for depot in echecs[:10]:
                print(f"\t{depot.get('chemin')}")
        print(f"{t('Findings:')} {len(constats)}")
        groupes = resume(constats)
        for titre, cle in (
            (t("By rule:"), "regles"),
            (t("By repository:"), "depots"),
            (t("By file:"), "fichiers"),
        ):
            if groupes[cle]:
                print(titre)
                for nom, nombre in groupes[cle]:
                    print(f"\t{nombre:>4}  {nom}")

    def _gitleaks_afficher_constat(self, constat, numero):
        print(
            f"\n{numero}: [{constat.regle}]"
            f" {_lieu(constat.depot, constat.fichier)}:{constat.ligne}"
        )
        if constat.description:
            print(f"\t{constat.description}")
        if constat.commit:
            print(
                f"\t{t('Commit')} {commit_court(constat.commit)}"
                f" {constat.date}"
            )
        print(f"\t{t('Fingerprint')}: {constat.empreinte}")
