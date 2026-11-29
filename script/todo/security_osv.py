#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""OSV-Scanner : les vulnérabilités connues des dépendances, et leur lecture.

OSV-Scanner lit les fichiers de verrouillage et les manifestes d'un projet
(`poetry.lock`, `requirements*.txt`, `package-lock.json`, …), en extrait
chaque paquet avec sa version, et confronte cette liste à la base
d'osv.dev. Ce module pose l'outil, choisit la syntaxe de sa ligne de
commande selon sa version, range chaque analyse dans son propre dossier
horodaté, puis relit le JSON produit : résumé, liste filtrée, détail d'une
vulnérabilité, comparaison de deux analyses, export Markdown.

En ligne, le nom et la version de chaque paquet partent vers l'API
d'osv.dev ; aucun code source ne quitte le poste. Un manifeste sans
fichier de verrouillage peut en plus être résolu par deps.dev ou le
registre de paquets. L'analyse d'un dossier active aussi, en v2, le
préréglage `directory` : l'empreinte MD5 et le chemin relatif des fichiers
C/C++ rangés sous un dossier `vendor`, `third_party`, `deps`, `libs`…
partent vers osv.dev pour en déduire la version, et le commit des sous-
modules git y est rapporté. Hors ligne (`--offline`, qui coupe aussi la
résolution), l'outil télécharge les bases de vulnérabilités par écosystème
et compare sur place.

Les deux grandes versions de la ligne de commande :

- v2 : `osv-scanner scan source [-r] [--lockfile F] DOSSIER…`, hors ligne
  par `--offline` (qui active aussi `--offline-vulnerabilities` et
  `--no-resolve`) et `--download-offline-databases` ;
- v1 : `osv-scanner [-r] [--lockfile F] DOSSIER…`, hors ligne par
  `--experimental-offline` et `--experimental-download-offline-databases`.

Le JSON part sur la sortie standard, tout le reste sur l'erreur standard :
la sortie standard est redirigée vers le fichier du rapport, ce qui vaut
pour les deux versions sans dépendre du nom de l'option de sortie, qui a
changé d'une version à l'autre.

Codes de sortie : 0 aucune vulnérabilité, 1 vulnérabilités trouvées, 128
aucun paquet trouvé ; tout autre code est une erreur. Une erreur du journal
— un fichier de la descente que l'outil ne sait pas lire — passe après les
vulnérabilités : elle rend 127 quand rien n'est trouvé, alors que le JSON
des autres fichiers est écrit. Ce JSON est gardé, marqué partiel.

Les rapports vont dans `private/security/osv-scanner/`. Les fonctions du
haut sont pures pour se tester sans l'outil ; le mixin du bas porte le
dialogue.
"""

import datetime
import json
import os
import re
import shutil
import subprocess
from collections import Counter, namedtuple

import click

from script.todo import security_tools, todo_install
from script.todo.todo_i18n import t

BINAIRE = "osv-scanner"
OUTIL = "osv-scanner"
DEPOT = "google/osv-scanner"
URL_PROJET = "https://google.github.io/osv-scanner/"
URL_VULNERABILITE = "https://osv.dev/vulnerability/{}"

NOM_JSON = "osv-scanner.json"
NOM_META = "execution.json"
NOM_MARKDOWN = "osv-scanner.md"

# Arch le livre dans `extra`, openSUSE dans Factory, donc Tumbleweed
# seulement. Debian, Ubuntu et Fedora n'ont pas de paquet : la release
# GitHub prend le relais.
PAQUETS = {"pacman": [BINAIRE]}
OS_ID_ZYPPER = ("opensuse-tumbleweed",)
FORMULE_BREW = BINAIRE

CODE_SANS_VULNERABILITE = 0
CODE_VULNERABILITES = 1
CODE_AUCUN_PAQUET = 128
CODE_ERREUR_JOURNAL = 127

SYNTAXE_V1 = "v1"
SYNTAXE_V2 = "v2"

CIBLE_RACINE = "root"
CIBLE_MOBILE = "mobile"
CIBLE_ADDONS = "addons"
CIBLE_CHEMIN = "path"

# Du plus grave au moins grave ; « unknown » ferme la marche.
NIVEAUX = ("critical", "high", "medium", "low", "unknown")
# Les libellés qu'une base écrit à la place d'un score (GitHub, Ubuntu).
_NIVEAUX_TEXTE = {
    "critical": "critical",
    "high": "high",
    "important": "high",
    "medium": "medium",
    "moderate": "medium",
    "low": "low",
    "negligible": "low",
}

# Une vulnérabilité d'un paquet : un groupe d'OSV-Scanner, c'est-à-dire les
# identifiants qui se désignent l'un l'autre par alias (GHSA, PYSEC, CVE…).
Constat = namedtuple(
    "Constat",
    (
        "ecosysteme",
        "paquet",
        "version",
        "source",
        "ids",
        "alias",
        "resume",
        "corrections",
        "score",
        "niveau",
    ),
)

_VERSION_OUTIL = re.compile(
    r"osv-scanner version:\s*v?(\d+)\.(\d+)(?:\.(\d+))?", re.IGNORECASE
)


# --- Installation ----------------------------------------------------------


def paquets(os_id=None):
    """{famille: [noms]} des familles dont les dépôts officiels livrent
    l'outil ici ; zypper n'y figure que sur Tumbleweed."""
    os_id = todo_install.os_id() if os_id is None else os_id
    resultat = dict(PAQUETS)
    if os_id in OS_ID_ZYPPER:
        resultat["zypper"] = [BINAIRE]
    return resultat


def motifs_release(systeme, arch):
    """(motif de l'asset, motif des sommes) : la release publie le binaire
    nu, `osv-scanner_<système>_<arch>`, et un `osv-scanner_SHA256SUMS`."""
    return (
        rf"osv-scanner_{re.escape(systeme)}_{re.escape(arch)}",
        r"osv-scanner_SHA256SUMS",
    )


def installation(os_id=None):
    """Les voies d'installation d'OSV-Scanner pour `security_tools`."""
    return security_tools.Installation(
        "OSV-Scanner",
        BINAIRE,
        paquets=paquets(os_id),
        brew=FORMULE_BREW,
        release=(DEPOT, motifs_release),
        url=URL_PROJET,
    )


# --- Version et commande ---------------------------------------------------


def version_outil(texte):
    """La version lue dans la sortie de `osv-scanner --version`, en tuple.

    La ligne `osv-scanner version: X.Y.Z` d'abord : la sortie nomme aussi
    la version d'osv-scalibr, qui n'est pas celle de l'outil. Sinon le
    premier `X.Y[.Z]` du texte ; None s'il n'y en a aucun.
    """
    trouve = _VERSION_OUTIL.search(texte or "")
    if trouve:
        return tuple(int(g) for g in trouve.groups() if g is not None)
    return security_tools.version(texte)


def syntaxe(version):
    """`v1` pour une version 1.x, `v2` sinon — y compris pour une version
    illisible, puisque les dépôts et la release livrent la 2."""
    if version and version[0] < 2:
        return SYNTAXE_V1
    return SYNTAXE_V2


def _est_requirements(nom):
    return nom.endswith(".txt") and "requirements" in nom


def argument_lockfile(chemin, syntaxe_cli):
    """L'argument de `--lockfile` pour `chemin`.

    L'outil lit `type:chemin` quand un deux-points précède le chemin. Un
    chemin qui en porte un reçoit le préfixe `:` seul, qui demande dans les
    deux syntaxes de déduire l'analyseur du nom. En v1, un
    `requirements…txt` au nom non standard reçoit le préfixe
    `requirements.txt:` qui force son analyseur ; la v2 reconnaît d'elle-
    même tout `.txt` dont le nom contient `requirements`.
    """
    if ":" in chemin:
        return f":{chemin}"
    nom = os.path.basename(chemin)
    if (
        syntaxe_cli == SYNTAXE_V1
        and _est_requirements(nom)
        and nom != "requirements.txt"
    ):
        return f"requirements.txt:{chemin}"
    return chemin


def commande_scan(
    syntaxe_cli,
    dossiers=(),
    fichiers=(),
    recursif=False,
    hors_ligne=False,
    sans_ignore=False,
    osv=BINAIRE,
):
    """La commande d'une analyse, en liste d'arguments, JSON sur stdout.

    `dossiers` sont analysés en place (`recursif` descend dans les sous-
    dossiers), `fichiers` un à un par `--lockfile`. En v2, `--all-packages`
    fait figurer au JSON les paquets sans vulnérabilité, ce qui permet de
    les compter. `sans_ignore` ajoute `--no-ignore`, sans quoi l'outil
    saute ce que `.gitignore` exclut. Lève ValueError sans cible.
    """
    if not dossiers and not fichiers:
        raise ValueError("no target")
    if syntaxe_cli == SYNTAXE_V1:
        commande = [osv, "--format", "json"]
        if hors_ligne:
            commande += [
                "--experimental-offline",
                "--experimental-download-offline-databases",
            ]
    else:
        commande = [osv, "scan", "source", "--format", "json"]
        commande.append("--all-packages")
        if hors_ligne:
            commande += ["--offline", "--download-offline-databases"]
    if recursif:
        commande.append("-r")
    if sans_ignore:
        commande.append("--no-ignore")
    for fichier in fichiers:
        commande += ["--lockfile", argument_lockfile(fichier, syntaxe_cli)]
    return commande + list(dossiers)


def tous_paquets_listes(syntaxe_cli):
    """La commande de cette syntaxe liste-t-elle aussi les paquets sains ?"""
    return syntaxe_cli == SYNTAXE_V2


# --- Cibles ----------------------------------------------------------------


# Les noms de fichiers de verrouillage et de manifestes que l'outil lit,
# hors trois formes reconnues à part : `requirements*.txt`
# (`_est_requirements`), `*.deps.json` (.NET) et
# `gradle/verification-metadata.xml`, qui ne compte que dans un dossier
# `gradle`.
NOMS_VERROUILLAGE = frozenset(
    (
        "conan.lock",
        "package_config.json",
        "mix.lock",
        "cabal.project.freeze",
        "stack.yaml.lock",
        "pom.xml",
        "packages.config",
        "packages.lock.json",
        "renv.lock",
        "gems.locked",
        "Pipfile.lock",
        "poetry.lock",
        "pdm.lock",
        "pylock.toml",
        "uv.lock",
        "bun.lock",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "composer.lock",
        "Gemfile.lock",
        "Cargo.lock",
        "go.mod",
        "pubspec.lock",
        "gradle.lockfile",
        "buildscript-gradle.lockfile",
    )
)
# Sautés pendant la recherche : les dépendances installées
# (`node_modules`, un venv) dupliquent ce que le fichier de verrouillage
# déclare déjà, et un dossier caché n'est jamais une source du projet.
DOSSIERS_SAUTES = frozenset(("node_modules", "build", "dist", "__pycache__"))


SUFFIXE_DEPS_JSON = ".deps.json"
NOM_GRADLE_VERIFICATION = "verification-metadata.xml"


def est_verrouillage(nom, parent=""):
    """`nom`, rangé dans le dossier `parent`, est-il un fichier que l'outil
    sait lire ?"""
    if nom == NOM_GRADLE_VERIFICATION:
        return os.path.basename(os.path.normpath(parent or ".")) == "gradle"
    return (
        nom in NOMS_VERROUILLAGE
        or nom.endswith(SUFFIXE_DEPS_JSON)
        or _est_requirements(nom)
    )


def fichiers_verrouillage(dossier, recursif=False):
    """Les fichiers de verrouillage de `dossier`, triés, en chemins.

    Sans `recursif`, le seul niveau de `dossier`. Avec, la descente saute
    DOSSIERS_SAUTES, les dossiers cachés et les venvs (`venv*`, `.venv*`)
    et ne suit aucun lien de dossier. Un lien vers un fichier compte :
    `poetry.lock` à la racine en est un.
    """
    trouves = []
    for parent, dossiers, fichiers in os.walk(dossier):
        dossiers[:] = sorted(
            d
            for d in dossiers
            if recursif
            and d not in DOSSIERS_SAUTES
            and not d.startswith((".", "venv"))
        )
        trouves += [
            os.path.join(parent, f)
            for f in sorted(fichiers)
            if est_verrouillage(f, parent)
            and os.path.isfile(os.path.join(parent, f))
        ]
    return trouves


def version_odoo(base=None):
    """Le contenu de `.odoo-version` (« 18.0 »), ou "" s'il est illisible."""
    chemin = os.path.join(base or security_tools.racine(), ".odoo-version")
    try:
        with open(chemin, encoding="utf-8") as fichier:
            return fichier.read().strip()
    except OSError:
        return ""


def dossier_addons(base=None, version=None):
    """L'arbre des addons de la version active : `odoo<version>/addons`,
    puis `addons/` à la racine ; None si aucun n'existe."""
    base = base or security_tools.racine()
    version = version_odoo(base) if version is None else version
    candidats = []
    if version:
        candidats.append(os.path.join(base, f"odoo{version}", "addons"))
    candidats.append(os.path.join(base, "addons"))
    for candidat in candidats:
        if os.path.isdir(candidat):
            return candidat
    return None


def dossier_mobile(base=None):
    """Le dossier `mobile/` de la racine, ou None s'il n'existe pas."""
    chemin = os.path.join(base or security_tools.racine(), "mobile")
    return chemin if os.path.isdir(chemin) else None


# --- Sévérité --------------------------------------------------------------


def lire_score(texte):
    """Le score CVSS d'un `max_severity` (« 7.5 ») en nombre, ou None."""
    try:
        score = float(str(texte).strip())
    except (TypeError, ValueError):
        return None
    return score if 0 <= score <= 10 else None


def niveau_depuis_score(score):
    """Le palier d'un score CVSS : critical ≥ 9, high ≥ 7, medium ≥ 4,
    low > 0 ; unknown sans score ou à 0."""
    if score is None or score <= 0:
        return "unknown"
    if score >= 9:
        return "critical"
    if score >= 7:
        return "high"
    if score >= 4:
        return "medium"
    return "low"


def niveau_depuis_texte(texte):
    """Le palier d'un libellé de sévérité (« HIGH », « MODERATE »…)."""
    return _NIVEAUX_TEXTE.get(str(texte or "").strip().lower(), "unknown")


def rang(niveau):
    """La position de `niveau` dans NIVEAUX, 0 pour le plus grave."""
    try:
        return NIVEAUX.index(niveau)
    except ValueError:
        return len(NIVEAUX) - 1


def _plus_grave(niveaux):
    return min(niveaux, key=rang, default="unknown")


# --- Rapport ---------------------------------------------------------------


def _normaliser(nom):
    """Le nom d'un paquet comparable d'une base à l'autre : casse ignorée,
    `-`, `_` et `.` confondus comme le fait PyPI."""
    return re.sub(r"[-_.]+", "-", (nom or "").strip().lower())


def corrections(vulnerabilite, paquet):
    """Les versions qui corrigent `vulnerabilite` pour `paquet` : les
    évènements `fixed` des plages de ses entrées `affected` à ce nom."""
    cible = _normaliser(paquet)
    trouvees = []
    for affecte in vulnerabilite.get("affected") or []:
        nom = (affecte.get("package") or {}).get("name", "")
        if _normaliser(nom) != cible:
            continue
        for plage in affecte.get("ranges") or []:
            for evenement in plage.get("events") or []:
                fixe = evenement.get("fixed")
                if fixe and fixe not in trouvees:
                    trouvees.append(fixe)
    return trouvees


def _resume(vulnerabilite):
    """Le `summary`, ou la première ligne de `details` à défaut."""
    resume = (vulnerabilite.get("summary") or "").strip()
    if resume:
        return resume
    details = (vulnerabilite.get("details") or "").strip()
    return details.splitlines()[0][:200] if details else ""


def _niveau_base(vulnerabilite):
    """Le palier que la base d'origine écrit en toutes lettres, s'il y en a
    un (`database_specific.severity`)."""
    specifique = vulnerabilite.get("database_specific") or {}
    return niveau_depuis_texte(specifique.get("severity"))


def constats_du_paquet(entree, source=""):
    """Les constats d'une entrée `packages[]` du JSON, un par groupe.

    Un groupe réunit les identifiants qui se désignent par alias ; une
    vulnérabilité qu'aucun groupe ne nomme (JSON ancien, sans `groups`)
    forme le sien, pour que le résumé et la comparaison la voient. Le score
    est le `max_severity` du groupe ; sans lui, le palier vient du libellé
    `database_specific.severity` le plus grave des vulnérabilités du groupe.
    """
    paquet = entree.get("package") or {}
    nom = paquet.get("name", "")
    vulns = {
        v.get("id", ""): v
        for v in entree.get("vulnerabilities") or []
        if v.get("id")
    }
    groupes = list(entree.get("groups") or [])
    groupes_ids = {i for g in groupes for i in g.get("ids") or []}
    groupes += [
        {"ids": [ident], "aliases": [], "max_severity": ""}
        for ident in vulns
        if ident not in groupes_ids
    ]
    resultat = []
    for groupe in groupes:
        ids = tuple(groupe.get("ids") or [])
        if not ids:
            continue
        membres = [vulns[i] for i in ids if i in vulns]
        alias = set(groupe.get("aliases") or []) | set(ids)
        for v in membres:
            alias.update(v.get("aliases") or [])
        fixes = []
        for v in membres:
            fixes += [f for f in corrections(v, nom) if f not in fixes]
        score = lire_score(groupe.get("max_severity"))
        niveau = niveau_depuis_score(score)
        if niveau == "unknown":
            niveau = niveau_depuis_texte(groupe.get("max_severity"))
        if niveau == "unknown":
            niveau = _plus_grave([_niveau_base(v) for v in membres])
        resultat.append(
            Constat(
                paquet.get("ecosystem", ""),
                nom,
                paquet.get("version", ""),
                source,
                ids,
                tuple(sorted(a for a in alias if a.startswith("CVE-"))),
                next((r for r in map(_resume, membres) if r), ""),
                tuple(fixes),
                score,
                niveau,
            )
        )
    return resultat


class Rapport:
    """Le JSON d'une analyse, et les métadonnées que TODO garde à côté.

    `donnees` est le dict lu (`results[]`), `meta` celui de `execution.json`
    — cible, version de l'outil, mode, code de sortie — ou {}.
    """

    def __init__(self, donnees, dossier="", meta=None):
        self.donnees = donnees if isinstance(donnees, dict) else {}
        self.dossier = dossier
        self.meta = meta or {}

    @classmethod
    def lire(cls, dossier):
        """Le rapport d'un dossier d'analyse ; lève OSError ou ValueError si
        le JSON est illisible. Des métadonnées illisibles valent {}."""
        donnees = security_tools.lire_json(os.path.join(dossier, NOM_JSON))
        try:
            meta = security_tools.lire_json(os.path.join(dossier, NOM_META))
        except (OSError, ValueError):
            meta = {}
        return cls(donnees, dossier=dossier, meta=meta)

    @property
    def nom(self):
        return os.path.basename(self.dossier.rstrip(os.sep))

    @property
    def resultats(self):
        return [r for r in self.donnees.get("results") or [] if r]

    @property
    def sources(self):
        """[(chemin, type)] des fichiers analysés."""
        return [
            (
                (r.get("source") or {}).get("path", ""),
                (r.get("source") or {}).get("type", ""),
            )
            for r in self.resultats
        ]

    def _entrees(self):
        for resultat in self.resultats:
            source = (resultat.get("source") or {}).get("path", "")
            for entree in resultat.get("packages") or []:
                yield source, entree

    @staticmethod
    def _identite(entree):
        paquet = entree.get("package") or {}
        return (
            paquet.get("ecosystem", ""),
            paquet.get("name", ""),
            paquet.get("version", ""),
        )

    @property
    def paquets(self):
        """Le nombre de paquets distincts listés, ou None quand l'analyse
        ne liste que les paquets vulnérables."""
        if not self.meta.get("tous_paquets"):
            return None
        return len({self._identite(e) for _, e in self._entrees()})

    @property
    def paquets_vulnerables(self):
        return len(
            {
                self._identite(e)
                for _, e in self._entrees()
                if e.get("vulnerabilities") or e.get("groups")
            }
        )

    @property
    def constats(self):
        """Tous les constats, du plus grave au moins grave."""
        resultat = []
        for source, entree in self._entrees():
            resultat += constats_du_paquet(entree, source=source)
        return sorted(
            resultat,
            key=lambda c: (
                rang(c.niveau),
                -(c.score or 0),
                c.paquet.lower(),
                c.version,
                c.ids,
            ),
        )

    def vulnerabilites(self, ident):
        """[(paquet, vulnérabilité)] dont l'`id` ou un alias vaut `ident`,
        sans égard à la casse ; `paquet` est le dict `package` du JSON."""
        cible = (ident or "").strip().upper()
        trouvees = []
        for _, entree in self._entrees():
            for v in entree.get("vulnerabilities") or []:
                noms = [v.get("id", "")] + list(v.get("aliases") or [])
                if cible and cible in (n.upper() for n in noms):
                    trouvees.append((entree.get("package") or {}, v))
        return trouvees


def par_ecosysteme(constats):
    """[(écosystème, nombre)], le plus chargé d'abord."""
    return Counter(c.ecosysteme or "?" for c in constats).most_common()


def par_niveau(constats):
    """[(palier, nombre)] dans l'ordre de NIVEAUX, paliers vides compris."""
    compte = Counter(c.niveau for c in constats)
    return [(niveau, compte.get(niveau, 0)) for niveau in NIVEAUX]


def filtrer(constats, ecosysteme="", paquet="", ident="", niveau_min=""):
    """Les constats qui passent tous les filtres non vides, sans égard à la
    casse : `ecosysteme` égal, `paquet` contenu dans le nom, `ident`
    contenu dans un identifiant ou un alias, `niveau_min` (un palier de
    NIVEAUX connu, de critical à low) atteint ou dépassé — un palier inconnu
    ne l'atteint jamais. Lève ValueError pour tout autre `niveau_min`, y
    compris « unknown », qui n'est pas un minimum."""
    ecosysteme = (ecosysteme or "").strip().lower()
    paquet = (paquet or "").strip().lower()
    ident = (ident or "").strip().upper()
    niveau_min = (niveau_min or "").strip().lower()
    if niveau_min and niveau_min not in NIVEAUX[:-1]:
        raise ValueError(niveau_min)
    resultat = []
    for c in constats:
        if ecosysteme and c.ecosysteme.lower() != ecosysteme:
            continue
        if paquet and paquet not in c.paquet.lower():
            continue
        if ident and not any(ident in n.upper() for n in c.ids + c.alias):
            continue
        if niveau_min and (
            c.niveau == "unknown" or rang(c.niveau) > rang(niveau_min)
        ):
            continue
        resultat.append(c)
    return resultat


def _cle_paquet(constat):
    return (constat.ecosysteme, constat.paquet, constat.version)


def _noms(constat):
    """Les identifiants et les CVE d'un constat, en ensemble."""
    return set(constat.ids) | set(constat.alias)


def _sans_equivalent(constats, references):
    """Les constats de `constats` qu'aucun constat de `references` ne
    désigne : même paquet, même version, et au moins un identifiant ou une
    CVE en commun. Un doublon (même paquet lu dans deux sources) ne sort
    qu'une fois."""
    index = {}
    for ref in references:
        index.setdefault(_cle_paquet(ref), []).append(_noms(ref))
    vus, resultat = set(), []
    for c in constats:
        if any(_noms(c) & noms for noms in index.get(_cle_paquet(c), ())):
            continue
        cle = _cle_paquet(c) + (c.ids,)
        if cle not in vus:
            vus.add(cle)
            resultat.append(c)
    return sorted(resultat, key=lambda c: _cle_paquet(c) + (c.ids,))


def comparer(ancien, nouveau):
    """Ce qui change de l'analyse `ancien` à l'analyse `nouveau` : un dict
    `apparus` / `resolus`, deux listes triées de constats.

    L'unité est le groupe d'alias d'un paquet à une version, comme dans le
    résumé : deux groupes qui partagent un identifiant ou une CVE sont la
    même vulnérabilité, si bien qu'un alias publié après coup ne fait rien
    apparaître. Une mise à jour du paquet résout l'ancien groupe."""
    avant, apres = ancien.constats, nouveau.constats
    return {
        "apparus": _sans_equivalent(apres, avant),
        "resolus": _sans_equivalent(avant, apres),
    }


def url_vulnerabilite(ident):
    """La fiche publique de la vulnérabilité sur osv.dev, l'identifiant
    dans sa casse : un GHSA porte des segments en minuscules, et sa forme
    en majuscules n'ouvre pas la fiche."""
    return URL_VULNERABILITE.format((ident or "").strip())


def json_exploitable(chemin):
    """Le JSON de `chemin` porte-t-il au moins un résultat (`results`
    non vide) ? Faux s'il est absent, vide ou illisible."""
    try:
        donnees = security_tools.lire_json(chemin)
    except (OSError, ValueError):
        return False
    return (
        isinstance(donnees, dict)
        and isinstance(donnees.get("results"), list)
        and bool(donnees["results"])
    )


def score_lisible(constat):
    """« HIGH 7.5 », « MEDIUM », « UNKNOWN »."""
    niveau = constat.niveau.upper()
    return f"{niveau} {constat.score:g}" if constat.score else niveau


def en_markdown(rapport):
    """Le rapport en Markdown : en-tête, comptes, puis un tableau des
    paquets vulnérables, chaque identifiant lié à sa fiche osv.dev."""

    def cellule(texte):
        return (texte or "").replace("|", "\\|").replace("\n", " ")

    constats = rapport.constats
    meta = rapport.meta
    paquets_vus = rapport.paquets
    lignes = [
        f"# OSV-Scanner — {rapport.nom}",
        "",
        f"- {t('Date:')} {meta.get('date', '')}",
        f"- {t('Target:')} {meta.get('cible', '')}",
        f"- {t('OSV-Scanner version:')} {meta.get('version', '')}",
        f"- {t('Mode:')} {_mode_lisible(meta.get('hors_ligne'))}",
    ]
    if meta.get("partiel"):
        lignes.append(f"- ⚠ {_texte_partiel()}")
    lignes += [
        f"- {t('Sources scanned:')} {len(rapport.sources)}",
        f"- {t('Packages:')} {'?' if paquets_vus is None else paquets_vus}",
        f"- {t('Vulnerable packages:')} {rapport.paquets_vulnerables}",
        f"- {t('Vulnerabilities:')} {len(constats)}",
        "",
        f"## {t('By severity')}",
        "",
    ]
    lignes += [f"- {n}: {c}" for n, c in par_niveau(constats)]
    lignes += ["", f"## {t('Vulnerable packages')} ({len(constats)})", ""]
    if not constats:
        lignes += [t("None."), ""]
        return "\n".join(lignes)
    lignes += [
        f"| {t('Package')} | {t('Version')} | {t('Ecosystem')} |"
        f" {t('Severity')} | {t('IDs')} | CVE | {t('Fixed in')} |"
        f" {t('Summary')} |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for c in constats:
        ids = ", ".join(f"[{i}]({url_vulnerabilite(i)})" for i in c.ids)
        lignes.append(
            f"| {cellule(c.paquet)} | {cellule(c.version)}"
            f" | {cellule(c.ecosysteme)} | {score_lisible(c)} | {ids}"
            f" | {', '.join(c.alias)} | {cellule(', '.join(c.corrections))}"
            f" | {cellule(c.resume)} |"
        )
    lignes.append("")
    return "\n".join(lignes)


def _texte_partiel():
    return t(
        "Partial scan: OSV-Scanner could not read some files; their errors"
        " were shown during the scan."
    )


def _mode_lisible(hors_ligne):
    if hors_ligne is None:
        return "?"
    return t("offline") if hors_ligne else t("online")


def sortie_complete(commande, timeout=60):
    """stdout et stderr réunis d'une commande courte, ou "" si elle ne se
    lance pas : `--version` écrit par le journal de l'outil, qui peut viser
    l'une ou l'autre."""
    try:
        fini = subprocess.run(
            commande,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return fini.stdout or ""


# --- Tableau de bord -------------------------------------------------------

NOM_TABLEAU = "OSV-Scanner"
# Les paliers qui rendent la ligne critique ; les autres la mettent en
# attention, « unknown » compris : une vulnérabilité sans score reste une
# vulnérabilité connue.
NIVEAUX_CRITIQUES = ("critical", "high")


def resume_tableau_de_bord(base=None):
    """La ligne d'OSV-Scanner au tableau de bord, lue dans la dernière
    analyse rangée sous `base`, quelle que soit sa cible.

    ETAT_CRITIQUE dès qu'un constat est `critical` ou `high`, ETAT_ATTENTION
    pour tout autre constat ou pour une analyse partielle, ETAT_OK sinon. Le
    titre compte les paquets vulnérables et les constats ; le détail les
    range par palier. Ne lance rien, n'interroge pas osv.dev et ne lève
    jamais.
    """
    dossier = ""
    try:
        rapports = security_tools.executions_connues(
            OUTIL, NOM_JSON, base=base
        )
        if not rapports:
            return security_tools.resume_jamais(NOM_TABLEAU, cle=OUTIL)
        dossier = rapports[0]
        rapport = Rapport.lire(dossier)
        constats = rapport.constats
        niveaux = par_niveau(constats)
        # Un execution.json qui n'est pas un objet ne rend pas l'analyse
        # illisible : il ne dit simplement rien de la cible ni du mode.
        meta = rapport.meta if isinstance(rapport.meta, dict) else {}
        if any(c.niveau in NIVEAUX_CRITIQUES for c in constats):
            etat = security_tools.ETAT_CRITIQUE
        elif constats or meta.get("partiel"):
            etat = security_tools.ETAT_ATTENTION
        else:
            etat = security_tools.ETAT_OK
        titre = (
            f"{rapport.paquets_vulnerables} {t('vulnerable package(s)')},"
            f" {len(constats)} {t('vulnerability(ies)')}"
        )
        graves = [f"{n} {c}" for n, c in niveaux if c]
        if graves:
            titre += f" — {', '.join(graves)}"
        details = []
        if meta.get("cible"):
            details.append(f"{t('Target:')} {meta['cible']}")
        details.append(f"{t('Mode:')} {_mode_lisible(meta.get('hors_ligne'))}")
        if meta.get("partiel"):
            details.append(f"⚠ {_texte_partiel()}")
        details.append(f"{t('Sources scanned:')} {len(rapport.sources)}")
        details.append(f"{t('By severity')}:")
        details += [f"  {n}: {c}" for n, c in niveaux]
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


class OsvMenuMixin(security_tools.SecurityToolMixin):
    """TODO › Execute › Security › OSV-Scanner."""

    def prompt_execute_osv(self):
        print(t("OSV-Scanner - Known vulnerabilities of the dependencies"))
        choices = [
            {"section": t("OSV-Scanner: installation")},
            {"prompt_description": t("Status of OSV-Scanner and its reports")},
            {"prompt_description": t("Install or update OSV-Scanner")},
            {"prompt_description": t("Online or offline scanning mode")},
            {"section": t("OSV-Scanner: scan")},
            {"prompt_description": t("Scan the ERPLibre root lockfiles")},
            {"prompt_description": t("Scan the mobile application")},
            {"prompt_description": t("Scan the addons tree (large)")},
            {"prompt_description": t("Scan a folder or a lockfile")},
            {"section": t("OSV-Scanner: analysis")},
            {"prompt_description": t("Summary of a report")},
            {"prompt_description": t("Vulnerable packages of a report")},
            {"prompt_description": t("Details of a vulnerability")},
            {"prompt_description": t("Compare two scans")},
            {"prompt_description": t("Export a report to Markdown")},
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.execute_osv_status()
            elif status == "2":
                self.execute_osv_install()
            elif status == "3":
                self.execute_osv_mode()
            elif status == "4":
                self.execute_osv_scan(CIBLE_RACINE)
            elif status == "5":
                self.execute_osv_scan(CIBLE_MOBILE)
            elif status == "6":
                self.execute_osv_scan(CIBLE_ADDONS)
            elif status == "7":
                self.execute_osv_scan(CIBLE_CHEMIN)
            elif status == "8":
                self.execute_osv_summary()
            elif status == "9":
                self.execute_osv_list()
            elif status == "10":
                self.execute_osv_details()
            elif status == "11":
                self.execute_osv_compare()
            elif status == "12":
                self.execute_osv_export()
            else:
                print(t("Command not found !"))

    # --- Installation ---

    def execute_osv_status(self):
        chemin = security_tools.binaire(BINAIRE)
        if chemin:
            print(f"✅ {t('OSV-Scanner installed:')} {chemin}")
            version = version_outil(sortie_complete([chemin, "--version"]))
            if version:
                print(
                    f"\t{t('OSV-Scanner version:')}"
                    f" {'.'.join(map(str, version))}"
                    f" ({t('command line')} {syntaxe(version)})"
                )
        else:
            print(f"⚠ {t('%s is not installed.') % 'OSV-Scanner'}")
        mode = getattr(self, "_osv_hors_ligne", None)
        print(
            f"{t('Mode:')} "
            + (
                t("not chosen yet, asked before the first scan")
                if mode is None
                else _mode_lisible(mode)
            )
        )
        dossier = security_tools.dossier_rapports(OUTIL)
        rapports = security_tools.executions_connues(OUTIL, NOM_JSON)
        print(f"{t('Reports folder:')} {dossier}")
        print(f"{t('Scans kept:')} {len(rapports)}")
        for chemin_rapport in rapports[:5]:
            self._osv_ligne_rapport(chemin_rapport)

    def execute_osv_install(self):
        chemin = security_tools.binaire(BINAIRE)
        if not chemin:
            self._secu_installer(installation())
            return
        print(f"✅ {t('OSV-Scanner installed:')} {chemin}")
        version = version_outil(sortie_complete([chemin, "--version"]))
        if version:
            print(
                f"\t{t('OSV-Scanner version:')}"
                f" {'.'.join(map(str, version))}"
            )
        self._secu_installer(installation(), mise_a_jour=True)

    def execute_osv_mode(self):
        self._osv_choisir_mode()

    def _osv_choisir_mode(self):
        """Dit ce qui sort du poste en ligne, propose le mode hors ligne, et
        retient le choix pour la session ; rend True pour hors ligne."""
        print(
            t(
                "Online, OSV-Scanner sends the name and version of every"
                " package it finds to the osv.dev API; no source code leaves"
                " this machine."
            )
        )
        print(
            t(
                "A manifest without lockfile (pom.xml, requirements.txt"
                " without pins) may also be resolved through deps.dev or"
                " the package registry."
            )
        )
        print(
            t(
                "A folder scan may also send the MD5 hash and relative path"
                " of C/C++ files under vendored folders (vendor, third_party,"
                " deps, libs…) and the commit hashes of git submodules."
            )
        )
        print(
            t(
                "Offline, it first downloads the vulnerability databases of"
                " the ecosystems it meets, then compares locally."
            )
        )
        self._osv_hors_ligne = bool(
            self._is_yes(
                input(
                    f"💬 {t('Scan offline, downloading the databases? (y/N): ')}"
                )
            )
        )
        print(f"{t('Mode:')} {_mode_lisible(self._osv_hors_ligne)}")
        return self._osv_hors_ligne

    def _osv_mode_session(self):
        """Le mode de la session ; la première analyse le demande."""
        mode = getattr(self, "_osv_hors_ligne", None)
        if mode is None:
            return self._osv_choisir_mode()
        return mode

    # --- Analyse ---

    def execute_osv_scan(self, cible):
        """Analyse `cible` (CIBLE_*) et garde le JSON dans son dossier."""
        cadre = self._osv_cadre(cible)
        if not cadre:
            return
        libelle, dossiers, fichiers, recursif, sans_ignore = cadre
        chemin = self._secu_assurer(installation())
        if not chemin:
            return
        version = version_outil(sortie_complete([chemin, "--version"]))
        syntaxe_cli = syntaxe(version)
        hors_ligne = self._osv_mode_session()
        try:
            commande = commande_scan(
                syntaxe_cli,
                dossiers=dossiers,
                fichiers=fichiers,
                recursif=recursif,
                hors_ligne=hors_ligne,
                sans_ignore=sans_ignore,
                osv=chemin,
            )
        except ValueError as erreur:
            print(f"❌ {t('Path not usable by OSV-Scanner:')} {erreur}")
            return
        try:
            dossier = security_tools.creer_dossier(OUTIL, libelle)
        except OSError as erreur:
            print(f"❌ {t('Cannot create the reports folder:')} {erreur}")
            return
        rapport_json = os.path.join(dossier, NOM_JSON)
        security_tools.afficher_commande(commande)
        print(f"\t> {rapport_json}")
        code = self._osv_lancer_vers(commande, rapport_json)
        security_tools.proteger(rapport_json)
        if code == CODE_AUCUN_PAQUET:
            print(f"⚠ {t('OSV-Scanner found no package to scan here.')}")
            if dossiers and not sans_ignore:
                print(
                    t(
                        "Files excluded by .gitignore were skipped; scanning"
                        " them too may find packages."
                    )
                )
            shutil.rmtree(dossier, ignore_errors=True)
            return
        partiel = False
        if code not in (CODE_SANS_VULNERABILITE, CODE_VULNERABILITES):
            if code == CODE_ERREUR_JOURNAL and json_exploitable(rapport_json):
                partiel = True
                print(f"⚠ {_texte_partiel()}")
            else:
                print(f"❌ {t('OSV-Scanner failed, exit code')}: {code}")
                shutil.rmtree(dossier, ignore_errors=True)
                return
        meta = {
            "date": datetime.datetime.now().isoformat(timespec="seconds"),
            "cible": libelle,
            "chemins": list(dossiers) + list(fichiers),
            "recursif": recursif,
            "version": ".".join(map(str, version)) if version else "",
            "syntaxe": syntaxe_cli,
            "hors_ligne": hors_ligne,
            "tous_paquets": tous_paquets_listes(syntaxe_cli),
            "code": code,
            "partiel": partiel,
            "commande": commande,
        }
        try:
            security_tools.ecrire_prive(
                os.path.join(dossier, NOM_META),
                json.dumps(meta, indent=2),
            )
            rapport = Rapport.lire(dossier)
        except (OSError, ValueError) as erreur:
            print(f"❌ {t('Report not readable:')} {erreur}")
            shutil.rmtree(dossier, ignore_errors=True)
            return
        print(f"\n✅ {t('Scan kept in:')} {dossier}")
        self._osv_resume(rapport)

    def _osv_cadre(self, cible):
        """(libellé, dossiers, fichiers, récursif, sans_ignore) de `cible`,
        ou None.

        La racine et `mobile/` passent leurs fichiers un à un par
        `--lockfile` : `.gitignore` exclut le `poetry.lock` de la racine et
        l'application mobile entière, et l'outil saute ce qu'il exclut lors
        d'une analyse de dossier. La racine se lit sans descendre — `addons/`,
        `node_modules/` et les venvs relèvent d'autres entrées. L'arbre des
        addons, que le même dépôt exclut, s'analyse avec `--no-ignore`. Un
        chemin donné est vérifié avant tout ; un dossier donné passe par
        `--no-ignore` sauf refus, puisque `.gitignore` exclut tout
        `poetry.lock` et l'outil ne s'arrête pas aux frontières d'un dépôt.
        """
        if cible == CIBLE_RACINE:
            return self._osv_cadre_fichiers(
                CIBLE_RACINE, security_tools.racine(), recursif=False
            )
        if cible == CIBLE_MOBILE:
            mobile = dossier_mobile()
            if not mobile:
                print(f"⚠ {t('No mobile folder in this checkout.')}")
                return None
            return self._osv_cadre_fichiers(
                CIBLE_MOBILE, mobile, recursif=True
            )
        if cible == CIBLE_ADDONS:
            addons = dossier_addons()
            if not addons:
                print(f"⚠ {t('No addons tree in this checkout.')}")
                return None
            print(
                t(
                    "The addons tree is large: the scan reads every lockfile"
                    " and requirements file under %s and can take several"
                    " minutes."
                )
                % addons
            )
            if not self._is_yes_default_yes(
                input(f"💬 {t('Continue? (Y/n): ')}")
            ):
                print(t("Nothing to do."))
                return None
            return CIBLE_ADDONS, [addons], [], True, True
        return self._osv_cadre_chemin()

    @staticmethod
    def _osv_cadre_fichiers(libelle, dossier, recursif):
        fichiers = fichiers_verrouillage(dossier, recursif=recursif)
        if not fichiers:
            print(f"⚠ {t('No lockfile found in %s.') % dossier}")
            return None
        for fichier in fichiers:
            print(f"\t{fichier}")
        return libelle, [], fichiers, False, False

    def _osv_cadre_chemin(self):
        reponse = input(f"💬 {t('Folder or lockfile to scan: ')}").strip()
        if not reponse:
            print(t("Nothing to do."))
            return None
        chemin = os.path.abspath(os.path.expanduser(reponse))
        if os.path.isfile(chemin):
            nom = os.path.basename(chemin)
            return nom, [], [chemin], False, False
        if os.path.isdir(chemin):
            recursif = self._is_yes(
                input(f"💬 {t('Include the subfolders? (y/N): ')}")
            )
            sans_ignore = self._is_yes_default_yes(
                input(
                    f"💬 {t('Also scan the files excluded by .gitignore? (Y/n): ')}"
                )
            )
            return (
                os.path.basename(chemin) or "x",
                [chemin],
                [],
                recursif,
                sans_ignore,
            )
        print(f"❌ {t('Path not found:')} {chemin}")
        return None

    def execute_osv_summary(self):
        rapport = self._osv_choisir_rapport()
        if rapport:
            self._osv_resume(rapport)

    def execute_osv_list(self):
        rapport = self._osv_choisir_rapport()
        if not rapport:
            return
        ecosysteme = input(
            f"💬 {t('Ecosystem, e.g. PyPI or npm (Enter: all): ')}"
        )
        paquet = input(f"💬 {t('Package name contains (Enter: all): ')}")
        ident = input(
            f"💬 {t('Vulnerability ID or CVE contains (Enter: all): ')}"
        )
        niveau = input(
            f"💬 {t('Minimum severity: critical, high, medium, low (Enter: all): ')}"
        )
        try:
            constats = filtrer(
                rapport.constats,
                ecosysteme=ecosysteme,
                paquet=paquet,
                ident=ident,
                niveau_min=niveau,
            )
        except ValueError:
            print(f"{t('Error, cannot understand value')} '{niveau.strip()}'")
            return
        if not constats:
            print(t("No finding matches."))
            return
        for c in constats:
            self._osv_afficher_constat(c)
        print(
            "\n"
            + t(
                "%s vulnerability(ies); entry « Details of a vulnerability »"
                " shows the full record of one of them."
            )
            % len(constats)
        )

    def execute_osv_details(self):
        rapport = self._osv_choisir_rapport()
        if not rapport:
            return
        ident = input(
            f"💬 {t('Vulnerability ID or CVE, e.g. GHSA-xxxx-xxxx-xxxx: ')}"
        ).strip()
        if not ident:
            return
        trouvees = rapport.vulnerabilites(ident)
        if not trouvees:
            print(t("This vulnerability does not appear in this report."))
            print(f"{t('Public record:')} {url_vulnerabilite(ident)}")
            return
        for paquet, v in trouvees:
            self._osv_afficher_vulnerabilite(paquet, v)

    def execute_osv_compare(self):
        if len(security_tools.executions_connues(OUTIL, NOM_JSON)) < 2:
            print(t("Two scans are needed to compare."))
            return
        print(t("Older scan:"))
        ancien = self._osv_choisir_rapport(defaut=1)
        if not ancien:
            return
        print(t("Newer scan:"))
        nouveau = self._osv_choisir_rapport(defaut=0)
        if not nouveau:
            return
        if ancien.meta.get("cible") != nouveau.meta.get("cible"):
            print(
                f"⚠ {t('The two scans do not cover the same target.')}"
                f" ({ancien.meta.get('cible', '?')} →"
                f" {nouveau.meta.get('cible', '?')})"
            )
        ecart = comparer(ancien, nouveau)
        for titre, constats, signe in (
            (t("New vulnerabilities"), ecart["apparus"], "+"),
            (t("Resolved vulnerabilities"), ecart["resolus"], "-"),
        ):
            print(f"\n── {titre} ({len(constats)}) ──")
            for c in constats:
                print(
                    f" {signe} {c.paquet} {c.version} ({c.ecosysteme})"
                    f" {', '.join(c.ids)}"
                    + (f" — {c.resume}" if c.resume else "")
                )

    def execute_osv_export(self):
        rapport = self._osv_choisir_rapport()
        if not rapport:
            return
        cible = os.path.join(rapport.dossier, NOM_MARKDOWN)
        try:
            security_tools.ecrire_prive(cible, en_markdown(rapport))
        except OSError as erreur:
            print(f"❌ {erreur}")
            return
        print(f"✅ {t('Markdown written:')} {cible}")

    # --- Aides ---

    def _osv_lancer_vers(self, commande, chemin_json):
        """Lance `commande` au terminal, sa sortie standard — le JSON —
        dans `chemin_json` créé en 0600 ; l'erreur standard, où l'outil dit
        sa progression, reste à l'écran. Rend le code de sortie, 127 si la
        commande ne se lance pas."""
        from script.todo import todo_journal

        try:
            descripteur = os.open(
                chemin_json, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
            )
            with os.fdopen(descripteur, "wb") as fichier:
                return todo_journal.lancer_au_terminal(
                    commande, stdout=fichier
                ).returncode
        except (OSError, subprocess.SubprocessError) as erreur:
            print(f"❌ {erreur}")
            return 127

    def _osv_choisir_rapport(self, defaut=0):
        """Le rapport choisi parmi les analyses gardées, ou None."""
        rapports = security_tools.executions_connues(OUTIL, NOM_JSON)
        if not rapports:
            print(
                t("No scan yet: run « %s » first.")
                % t("Scan the ERPLibre root lockfiles")
            )
            return None
        for i, chemin in enumerate(rapports, 1):
            self._osv_ligne_rapport(chemin, numero=i)
        index = self._secu_choisir(
            rapports, t("Scan number (default: %s): "), defaut=defaut
        )
        if index is None:
            return None
        try:
            return Rapport.lire(rapports[index])
        except (OSError, ValueError) as erreur:
            print(f"❌ {t('Report not readable:')} {erreur}")
            return None

    def _osv_ligne_rapport(self, chemin, numero=None):
        tete = f"\t{numero}: " if numero else "\t"
        try:
            rapport = Rapport.lire(chemin)
        except (OSError, ValueError):
            print(f"{tete}{os.path.basename(chemin)} — {t('unreadable')}")
            return
        print(
            f"{tete}{rapport.nom} — {rapport.paquets_vulnerables}"
            f" {t('vulnerable package(s)')}, {len(rapport.constats)}"
            f" {t('vulnerability(ies)')},"
            f" {_mode_lisible(rapport.meta.get('hors_ligne'))}"
        )

    def _osv_resume(self, rapport):
        constats = rapport.constats
        meta = rapport.meta
        paquets_vus = rapport.paquets
        print(f"\n── {t('OSV-Scanner report')} {rapport.nom} ──")
        if meta:
            print(f"{t('Date:')} {meta.get('date', '')}")
            print(f"{t('Target:')} {meta.get('cible', '')}")
            print(f"{t('OSV-Scanner version:')} {meta.get('version', '')}")
            print(f"{t('Mode:')} {_mode_lisible(meta.get('hors_ligne'))}")
        if meta.get("partiel"):
            print(f"⚠ {_texte_partiel()}")
        print(f"{t('Sources scanned:')} {len(rapport.sources)}")
        for chemin, genre in rapport.sources:
            print(f"\t{chemin} ({genre})")
        print(
            f"{t('Packages:')} {'?' if paquets_vus is None else paquets_vus}"
        )
        print(f"{t('Vulnerable packages:')} {rapport.paquets_vulnerables}")
        print(f"{t('Vulnerabilities:')} {len(constats)}")
        if not constats:
            return
        print(f"{t('By ecosystem:')}")
        print(
            "\t"
            + ", ".join(
                f"{nom} {nombre}" for nom, nombre in par_ecosysteme(constats)
            )
        )
        print(f"{t('By severity')}:")
        print(
            "\t"
            + ", ".join(
                f"{nom} {nombre}" for nom, nombre in par_niveau(constats)
            )
        )
        for c in constats:
            if c.niveau in ("critical", "high"):
                print(
                    f"\t⚠ [{score_lisible(c)}] {c.paquet} {c.version}"
                    f" — {', '.join(c.ids)}"
                )

    def _osv_afficher_constat(self, constat):
        icone = "⚠" if rang(constat.niveau) <= rang("high") else "•"
        alias = f" ({', '.join(constat.alias)})" if constat.alias else ""
        print(
            f"\n{icone} [{score_lisible(constat)}] {constat.paquet}"
            f" {constat.version} ({constat.ecosysteme})"
            f" → {', '.join(constat.ids)}{alias}"
        )
        if constat.resume:
            print(f"\t{constat.resume}")
        if constat.corrections:
            print(f"\t{t('Fixed in:')} {', '.join(constat.corrections)}")
        else:
            print(f"\t{t('No fixed version published.')}")
        if constat.source:
            print(f"\t{t('Source:')} {constat.source}")

    def _osv_afficher_vulnerabilite(self, paquet, v):
        ident = v.get("id", "")
        nom = paquet.get("name", "")
        print(
            f"\n── {ident} — {nom} {paquet.get('version', '')}"
            f" ({paquet.get('ecosystem', '')}) ──"
        )
        if v.get("aliases"):
            print(f"{t('Aliases:')} {', '.join(v['aliases'])}")
        if v.get("summary"):
            print(f"{t('Summary')}: {v['summary']}")
        for cle, libelle in (
            ("published", t("Published:")),
            ("modified", t("Modified:")),
        ):
            if v.get(cle):
                print(f"{libelle} {v[cle]}")
        for severite in v.get("severity") or []:
            print(
                f"{t('Severity')}: {severite.get('type', '')}"
                f" {severite.get('score', '')}"
            )
        base = (v.get("database_specific") or {}).get("severity")
        if base:
            print(f"{t('Severity')} ({t('database')}): {base}")
        fixes = corrections(v, nom)
        if fixes:
            print(f"{t('Fixed in:')} {', '.join(fixes)}")
        else:
            print(t("No fixed version published."))
        if v.get("details"):
            print(f"\n{v['details'].strip()}\n")
        references = [r.get("url") for r in v.get("references") or []]
        for url in [r for r in references if r][:10]:
            print(f"\t{url}")
        print(f"{t('Public record:')} {url_vulnerabilite(ident)}")
