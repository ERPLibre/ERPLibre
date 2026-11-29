#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les mises à jour de sécurité en attente du système d'exploitation.

Chaque famille de distribution a sa propre source, choisie par l'ID de
`/etc/os-release` puis par la famille de `todo_install` :

- Arch (pacman) : `arch-audit --json`, qui confronte les paquets installés
  au traqueur de sécurité d'Arch Linux ; les versions installées viennent de
  `pacman -Q` ;
- Debian (ID `debian`, `raspbian`) : `debsecan --suite <nom de code>
  --format detail`, qui lit le traqueur de sécurité de Debian. Ses données
  ne valent que pour Debian : une dérivée (Ubuntu, Mint…) prend la voie
  suivante. La simulation d'apt complète ce que debsecan n'écrit pas, la
  version candidate de chaque paquet ;
- Ubuntu et les autres dérivées d'apt : `apt-get --simulate dist-upgrade`,
  dont seules les lignes `Inst` venues d'une poche `-security` sont gardées.
  Cette voie ne connaît ni avis ni CVE ;
- Fedora et RHEL (dnf) : dnf4 `updateinfo list --security`, deux fois — avec
  et sans `--with-cve`, qui remplace l'identifiant de l'avis par celui de la
  CVE — ; dnf5 `advisory list --security --json`, de même. Les versions
  installées viennent de `rpm -qa` ;
- openSUSE et SLES (zypper) : `zypper --xmlout list-patches --category
  security`, dont le XML suit `xmlout.rnc` de zypper. Le code 106, un dépôt
  écarté faute de rafraîchissement, rend un relevé marqué partiel, qui ne
  passe jamais pour « rien en attente ».

macOS n'est pas couvert : `softwareupdate` ne relie aucune mise à jour à
une CVE, et ce module n'invente pas de données.

Chaque relevé rend une liste d'entrées de même forme — paquet, version
installée, version corrigée, avis, CVE, palier de sévérité, correctif
disponible — rangée en JSON avec la sortie brute des commandes dans
`private/security/security-updates/<horodatage>_<source>/`, en 0700 et 0600.
Aucun relevé ne demande sudo ; appliquer les mises à jour, si. Les
sorties rangées et l'erreur affichée passent par `execute.redact_secrets` :
une URL de dépôt peut porter un identifiant et un mot de passe.

Les fonctions du haut sont pures pour se tester sans outil ni réseau ; le
mixin du bas porte le dialogue.
"""

import datetime
import json
import os
import re
import shlex
import subprocess
import sys
import xml.etree.ElementTree as ElementTree
from collections import Counter, namedtuple

import click

from script.todo import security_tools, todo_install
from script.todo.todo_i18n import t

OUTIL = "security-updates"
NOM_JSON = "security-updates.json"
NOM_BRUT = "raw-output.txt"
NOM_MARKDOWN = "security-updates.md"
FORMAT_RAPPORT = 1
# Un relevé dnf peut d'abord rafraîchir les métadonnées des dépôts.
DELAI_RELEVE = 900

SOURCE_ARCH = "arch-audit"
SOURCE_DEBSECAN = "debsecan"
SOURCE_APT = "apt-simulation"
SOURCE_DNF4 = "dnf4"
SOURCE_DNF5 = "dnf5"
SOURCE_ZYPPER = "zypper"
SOURCES_APT = (SOURCE_DEBSECAN, SOURCE_APT)
SOURCES_DNF = (SOURCE_DNF4, SOURCE_DNF5)

# Le traqueur de Debian ne décrit que Debian : une dérivée publie ses
# propres correctifs, sous d'autres versions.
OS_ID_DEBSECAN = ("debian", "raspbian")
OS_ID_TUMBLEWEED = ("opensuse-tumbleweed",)

URL_ARCH_AUDIT = "https://archlinux.org/packages/extra/x86_64/arch-audit/"
URL_DEBSECAN = "https://packages.debian.org/stable/debsecan"
URL_TRAQUEUR_ARCH = "https://security.archlinux.org/{}"
URL_TRAQUEUR_DEBIAN = "https://security-tracker.debian.org/tracker/{}"
URL_CVE = "https://www.cve.org/CVERecord?id={}"

INSTALLATION_ARCH = security_tools.Installation(
    "arch-audit",
    "arch-audit",
    paquets={"pacman": ["arch-audit"]},
    url=URL_ARCH_AUDIT,
)
INSTALLATION_DEBSECAN = security_tools.Installation(
    "debsecan",
    "debsecan",
    paquets={"apt-get": ["debsecan"]},
    url=URL_DEBSECAN,
)

# Du plus grave au moins grave ; « unknown » ferme la marche.
NIVEAUX = ("critical", "high", "medium", "low", "unknown")
# Les libellés des quatre familles ramenés à NIVEAUX : arch-audit
# (Critical…Low), debsecan (« high urgency »), dnf et zypper (Critical,
# Important, Moderate, Low, None / unspecified).
_NIVEAUX_TEXTE = {
    "critical": "critical",
    "high": "high",
    "important": "high",
    "medium": "medium",
    "moderate": "medium",
    "low": "low",
}

# Une mise à jour en attente, ou une vulnérabilité connue sans correctif.
# `avis` et `cves` sont des listes ; `correctif` dit qu'une version corrigée
# est installable maintenant ; `note` porte le texte libre de la source
# (résumé du correctif, poche d'apt, « remotely exploitable »).
Entree = namedtuple(
    "Entree",
    (
        "paquet",
        "installe",
        "corrige",
        "avis",
        "cves",
        "niveau",
        "severite",
        "correctif",
        "note",
    ),
)

# rpm interprète lui-même les échappements `\t` et `\n` du format.
FORMAT_RPM = "%{NAME}\\t%{EPOCH}:%{VERSION}-%{RELEASE}\\n"

_CODENAME = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_NOM_PAQUET = re.compile(r"^[a-z0-9][a-z0-9+.-]*(:[a-z0-9-]+)?$")
_CVE = re.compile(r"^CVE-\d{4}-\d+$", re.IGNORECASE)
# Pas d'ancre de fin : apt ajoute « [<paquet> on <paquet>] » après la
# parenthèse quand un conflit ou une prédépendance reste à résoudre.
_APT_INST = re.compile(r"^Inst (\S+) (?:\[([^\]]*)\] )?\((\S+) ([^()]*)\)")
_DNF4_LIGNE = re.compile(r"^(\S+)\s+(\S+)\s+(\S+)\s*$")


# --- Choix de la source ----------------------------------------------------


def lire_os_release(texte):
    """Les paires `CLÉ=valeur` d'un `/etc/os-release`, guillemets ôtés."""
    valeurs = {}
    for ligne in (texte or "").splitlines():
        ligne = ligne.strip()
        if not ligne or ligne.startswith("#") or "=" not in ligne:
            continue
        cle, valeur = ligne.split("=", 1)
        valeurs[cle.strip()] = valeur.strip().strip("\"'")
    return valeurs


def os_release(chemin="/etc/os-release"):
    """Le contenu de `/etc/os-release` en dict, {} s'il est illisible."""
    try:
        with open(chemin, encoding="utf-8", errors="replace") as fichier:
            return lire_os_release(fichier.read())
    except OSError:
        return {}


def suite_debian(valeurs):
    """Le nom de code Debian (`VERSION_CODENAME`) que debsecan attend en
    `--suite`, ou "" s'il manque ou n'a pas la forme d'un nom de code."""
    nom = (valeurs or {}).get("VERSION_CODENAME", "").strip().lower()
    return nom if _CODENAME.match(nom) else ""


def source_pour(famille, os_id, plateforme=None):
    """La source du relevé pour ce système, ou None s'il n'est pas couvert.

    Rend SOURCE_ARCH, SOURCE_DEBSECAN, SOURCE_APT, SOURCE_ZYPPER, ou "dnf"
    — la version de dnf se tranche ensuite par `syntaxe_dnf`. macOS et une
    famille inconnue rendent None.
    """
    plateforme = plateforme or sys.platform
    if plateforme == "darwin":
        return None
    if famille == "pacman":
        return SOURCE_ARCH
    if famille == "apt-get":
        return SOURCE_DEBSECAN if os_id in OS_ID_DEBSECAN else SOURCE_APT
    if famille == "dnf":
        return "dnf"
    if famille == "zypper":
        return SOURCE_ZYPPER
    return None


def syntaxe_dnf(texte_version, chemin_reel=""):
    """SOURCE_DNF5 ou SOURCE_DNF4 selon `dnf --version` et le binaire.

    Un `dnf` qui est un lien vers `dnf5`, une sortie qui nomme dnf5 ou une
    version 5 et plus désignent dnf5 ; tout le reste, dnf4 — dont la sortie
    commence par sa version nue, 4.x.
    """
    if os.path.basename(chemin_reel or "") == "dnf5":
        return SOURCE_DNF5
    texte = texte_version or ""
    if "dnf5" in texte.lower():
        return SOURCE_DNF5
    version = security_tools.version(texte)
    if version and version[0] >= 5:
        return SOURCE_DNF5
    return SOURCE_DNF4


# --- Commandes -------------------------------------------------------------


def commandes_releve(source, binaire=None, suite=""):
    """Les commandes d'un relevé, en listes d'arguments, dans l'ordre.

    La première est la source elle-même ; les suivantes complètent les
    versions (installées ou candidates). Aucune ne demande sudo. Lève
    ValueError pour une source inconnue.
    """
    if source == SOURCE_ARCH:
        return [[binaire or "arch-audit", "--json"], ["pacman", "-Q"]]
    if source == SOURCE_DEBSECAN:
        commande = [binaire or "debsecan"]
        if suite:
            commande += ["--suite", suite]
        commande += ["--format", "detail"]
        return [commande, ["apt-get", "--simulate", "dist-upgrade"]]
    if source == SOURCE_APT:
        return [["apt-get", "--simulate", "dist-upgrade"]]
    if source in SOURCES_DNF:
        dnf = binaire or "dnf"
        rpm = ["rpm", "-qa", "--qf", FORMAT_RPM]
        if source == SOURCE_DNF5:
            base = [dnf, "advisory", "list", "--security", "--json"]
            avec_cve = base[:4] + ["--with-cve", "--json"]
        else:
            base = [dnf, "-q", "updateinfo", "list", "--security"]
            avec_cve = base + ["--with-cve"]
        return [base, avec_cve, rpm]
    if source == SOURCE_ZYPPER:
        return [
            [
                binaire or "zypper",
                "--non-interactive",
                "--xmlout",
                "list-patches",
                "--category",
                "security",
            ]
        ]
    raise ValueError(source)


# ZYPPER_EXIT_INF_REPOS_SKIPPED de zypper(8).
CODES_PARTIELS_ZYPPER = (106,)


def codes_acceptes(source):
    """Les codes de sortie de la commande principale qui rendent un relevé
    lisible. Pour zypper, 100 et 101 disent que des correctifs attendent,
    et 106 qu'un dépôt n'a pu se rafraîchir et a été écarté : la liste
    vient alors des autres dépôts (voir `codes_partiels`)."""
    if source == SOURCE_ZYPPER:
        return (0, 100, 101) + CODES_PARTIELS_ZYPPER
    return (0,)


def codes_partiels(source):
    """Les codes acceptés dont le relevé peut manquer des correctifs."""
    return CODES_PARTIELS_ZYPPER if source == SOURCE_ZYPPER else ()


# zypper(8) : 102, un redémarrage est conseillé après le correctif ; 103,
# zypper s'est mis à jour lui-même et la commande est à relancer. Les deux
# suivent une installation réussie.
APPLICATION_REDEMARRAGE = 102
APPLICATION_RELANCER = 103


def issue_application(source, code):
    """ "ok", "redemarrage", "relancer" ou "echec" pour le code de sortie
    d'une étape d'application."""
    if code == 0:
        return "ok"
    if source == SOURCE_ZYPPER and code == APPLICATION_REDEMARRAGE:
        return "redemarrage"
    if source == SOURCE_ZYPPER and code == APPLICATION_RELANCER:
        return "relancer"
    return "echec"


def paquets_valides(noms):
    """Les noms de `noms` qui ont la forme d'un paquet Debian, dédoublonnés
    et triés : un nom qui commencerait par `-` passerait pour une option."""
    return sorted({n for n in noms if n and _NOM_PAQUET.match(n)})


def commandes_application(source, paquets=(), binaire_dnf="dnf"):
    """Les étapes qui appliquent les mises à jour de sécurité, ou [].

    apt n'a pas de filtre de sécurité : les paquets en attente du dernier
    relevé s'installent ensemble par `--only-upgrade`, après un
    rafraîchissement des index. dnf et zypper filtrent eux-mêmes. Arch ne
    supporte pas la mise à jour partielle : seule une mise à jour complète
    `pacman -Syu` est sûre. Aucune étape n'est non interactive : le
    gestionnaire montre sa transaction et demande à son tour.
    """
    if source in SOURCES_APT:
        noms = paquets_valides(paquets)
        if not noms:
            return []
        return [
            ["sudo", "apt-get", "update"],
            ["sudo", "apt-get", "install", "--only-upgrade", *noms],
        ]
    if source in SOURCES_DNF:
        dnf = os.path.basename(binaire_dnf or "dnf") or "dnf"
        return [["sudo", dnf, "upgrade", "--security"]]
    if source == SOURCE_ZYPPER:
        return [["sudo", "zypper", "patch", "--category", "security"]]
    if source == SOURCE_ARCH:
        return [["sudo", "pacman", "-Syu"]]
    return []


# --- Sévérité --------------------------------------------------------------


def niveau_depuis_texte(texte):
    """Le palier de NIVEAUX d'un libellé de sévérité, sans égard à la casse
    ni aux suffixes (« Important/Sec. », « high urgency », « High risk »)."""
    mots = re.split(r"[\s/]+", str(texte or "").strip().lower())
    for mot in mots:
        if mot in _NIVEAUX_TEXTE:
            return _NIVEAUX_TEXTE[mot]
    return "unknown"


def rang(niveau):
    """La position de `niveau` dans NIVEAUX, 0 pour le plus grave."""
    try:
        return NIVEAUX.index(niveau)
    except ValueError:
        return len(NIVEAUX) - 1


# --- Analyse : versions installées -----------------------------------------


def versions_pacman(texte):
    """{paquet: version} de la sortie de `pacman -Q`, « nom version »."""
    versions = {}
    for ligne in (texte or "").splitlines():
        champs = ligne.split()
        if len(champs) == 2:
            versions[champs[0]] = champs[1]
    return versions


def versions_rpm(texte):
    """{paquet: "v1, v2"} de `rpm -qa --qf "%{NAME}\\t%{EPOCH}:…"`.

    rpm écrit `(none)` pour une époque absente, ôtée ici avec son `:`.
    Un paquet installé en plusieurs versions (le noyau) les garde toutes.
    """
    versions = {}
    for ligne in (texte or "").splitlines():
        if "\t" not in ligne:
            continue
        nom, version = ligne.split("\t", 1)
        version = version.strip()
        if version.startswith("(none):"):
            version = version[len("(none):") :]
        if nom and version:
            versions.setdefault(nom, [])
            if version not in versions[nom]:
                versions[nom].append(version)
    return {nom: ", ".join(v) for nom, v in versions.items()}


def decouper_nevra(nevra):
    """(nom, [époque:]version-release, arch) d'un NEVRA rpm ;
    ("", "", "") s'il n'en a pas la forme."""
    if not nevra or "." not in nevra:
        return "", "", ""
    reste, arch = nevra.rsplit(".", 1)
    morceaux = reste.rsplit("-", 2)
    if len(morceaux) != 3 or not all(morceaux):
        return "", "", ""
    nom, version, release = morceaux
    return nom, f"{version}-{release}", arch


# --- Analyse : une source après l'autre ------------------------------------


def _liste(valeur):
    if isinstance(valeur, (list, tuple)):
        return [str(v) for v in valeur if v]
    return [str(valeur)] if valeur else []


def _entree(**champs):
    defauts = {
        "paquet": "",
        "installe": "",
        "corrige": "",
        "avis": [],
        "cves": [],
        "niveau": "unknown",
        "severite": "",
        "correctif": False,
        "note": "",
    }
    defauts.update(champs)
    return Entree(**defauts)


def analyser_arch(texte_json, texte_pacman=""):
    """Les entrées de `arch-audit --json`, une par paquet et par AVG.

    Le JSON est la liste des AVG qui touchent ce système : `name`,
    `packages`, `status` (Vulnerable, Fixed, Testing, Unknown), `type`,
    `severity`, `fixed` (ou null) et `issues` (les CVE). Seul `Fixed` porte
    un correctif installable depuis les dépôts stables. Lève ValueError si
    le JSON n'est pas une liste.
    """
    donnees = json.loads(texte_json or "null")
    if not isinstance(donnees, list):
        raise ValueError("arch-audit: JSON list expected")
    installes = versions_pacman(texte_pacman)
    entrees = []
    for avg in donnees:
        if not isinstance(avg, dict):
            continue
        statut = str(avg.get("status") or "")
        fixe = str(avg.get("fixed") or "")
        severite = str(avg.get("severity") or "")
        for paquet in _liste(avg.get("packages")):
            entrees.append(
                _entree(
                    paquet=paquet,
                    installe=installes.get(paquet, ""),
                    corrige=fixe,
                    avis=_liste(avg.get("name")),
                    cves=_liste(avg.get("issues")),
                    niveau=niveau_depuis_texte(severite),
                    severite=severite,
                    correctif=statut == "Fixed" and bool(fixe),
                    note=" ".join(
                        x for x in (str(avg.get("type") or ""), statut) if x
                    ),
                )
            )
    return entrees


def analyser_apt(texte, securite_seule=True):
    """Les lignes `Inst` d'une simulation apt, en entrées.

    Une ligne a la forme `Inst <paquet> [<installée>] (<candidate>
    <origine>[, <origine>…] [<arch>])` ; une origine `Libellé:version/suite`
    est de sécurité quand sa suite finit par `-security` ou que son libellé
    nomme Security. `securite_seule` écarte les autres.
    """
    entrees = []
    for ligne in (texte or "").splitlines():
        trouve = _APT_INST.match(ligne.strip())
        if not trouve:
            continue
        paquet, installe, candidate, reste = trouve.groups()
        reste = re.sub(r"\s*\[[^\]]*\]\s*$", "", reste).strip()
        origines = [o.strip() for o in reste.split(",") if o.strip()]
        securite = any(_origine_securite(o) for o in origines)
        if securite_seule and not securite:
            continue
        entrees.append(
            _entree(
                paquet=paquet,
                installe=installe or "",
                corrige=candidate,
                correctif=True,
                note=", ".join(origines),
            )
        )
    return entrees


def _origine_securite(origine):
    libelle, _, suite = origine.partition("/")
    return suite.lower().endswith("-security") or (
        "security" in libelle.lower()
    )


def candidates_apt(texte):
    """{paquet: version candidate} de toutes les lignes `Inst`."""
    return {
        e.paquet: e.corrige for e in analyser_apt(texte, securite_seule=False)
    }


def analyser_debsecan(texte, suite="", texte_apt=""):
    """Les entrées de `debsecan --format detail`, une par vulnérabilité et
    par paquet binaire.

    Un bloc s'ouvre sur une ligne non indentée, `<nom> (<notes>)` ou
    `<nom>` seul ; les notes disent `fixed`, `remotely exploitable` et
    `<low|medium|high> urgency`. Suivent, indentées, la description, puis
    `installed: <paquet> <version>`. Le bloc se borne à la tête suivante et
    non à une ligne vide : une description vide s'écrit en ligne blanche.
    `fixed` ne vaut qu'avec une `suite`. Sans suite, un correctif est la
    présence d'une version candidate dans la simulation apt `texte_apt`,
    qui donne aussi la version corrigée.
    """
    candidates = candidates_apt(texte_apt)
    entrees = []
    for lignes in _blocs_debsecan(texte):
        tete = re.match(r"^(\S+)(?: \((.*)\))?\s*$", lignes[0])
        if not tete:
            continue
        nom, notes = tete.group(1), tete.group(2) or ""
        paquet, installe, description = "", "", ""
        for ligne in lignes[1:]:
            installe_ligne = re.match(r"^\s+installed:\s+(\S+)\s+(\S+)", ligne)
            if installe_ligne:
                paquet, installe = installe_ligne.groups()
            elif not paquet and not description:
                # Seule la ligne qui précède `installed:` est la
                # description ; après viennent les versions.
                description = ligne.strip()
        if not paquet:
            continue
        drapeaux = [n.strip() for n in notes.split(",") if n.strip()]
        urgence = next((n for n in drapeaux if n.endswith("urgency")), "")
        if suite:
            correctif = "fixed" in drapeaux
        else:
            correctif = paquet in candidates
        entrees.append(
            _entree(
                paquet=paquet,
                installe=installe,
                corrige=candidates.get(paquet, "") if correctif else "",
                avis=[nom],
                cves=[nom] if _CVE.match(nom) else [],
                niveau=niveau_depuis_texte(urgence),
                severite=urgence,
                correctif=correctif,
                note="; ".join(
                    x
                    for x in (
                        ", ".join(d for d in drapeaux if d != urgence),
                        description,
                    )
                    if x
                ),
            )
        )
    return entrees


def _blocs_debsecan(texte):
    """Les blocs de `debsecan --format detail` : chacun est la liste de ses
    lignes non blanches, la tête non indentée en premier."""
    blocs = []
    for ligne in (texte or "").splitlines():
        if not ligne.strip():
            continue
        if not ligne[0].isspace():
            blocs.append([ligne])
        elif blocs:
            blocs[-1].append(ligne)
    return blocs


def _lignes_dnf4(texte):
    """[(identifiant, sévérité, nevra)] des lignes de sécurité de
    `dnf updateinfo list`, dont la colonne du milieu vaut
    `<Sévérité>/Sec.` ; les lignes d'en-tête ou d'expiration sont sautées."""
    resultat = []
    for ligne in (texte or "").splitlines():
        trouve = _DNF4_LIGNE.match(ligne.strip())
        if not trouve:
            continue
        ident, genre, nevra = trouve.groups()
        if "sec" not in genre.lower() or not decouper_nevra(nevra)[0]:
            continue
        severite = genre.split("/", 1)[0] if "/" in genre else ""
        resultat.append((ident, severite, nevra))
    return resultat


def analyser_dnf4(texte_liste, texte_cve="", texte_rpm=""):
    """Les entrées de dnf4, une par avis et par NEVRA.

    `texte_liste` vient de `updateinfo list --security` (avis, sévérité,
    NEVRA) ; `texte_cve` de la même commande avec `--with-cve`, où la CVE
    tient la place de l'avis : elle se rattache par le NEVRA.
    """
    cves = {}
    for ident, _, nevra in _lignes_dnf4(texte_cve):
        if _CVE.match(ident):
            cves.setdefault(nevra, [])
            if ident not in cves[nevra]:
                cves[nevra].append(ident)
    return _entrees_rpm(
        [
            (ident, severite, nevra, cves.get(nevra, []))
            for ident, severite, nevra in _lignes_dnf4(texte_liste)
        ],
        versions_rpm(texte_rpm),
    )


def _liste_json_dnf5(texte):
    """La liste d'objets d'une sortie `--json` de dnf5 : la liste elle-même,
    ou la première liste d'un objet qui l'enveloppe."""
    donnees = json.loads(texte or "null")
    if isinstance(donnees, dict):
        donnees = next(
            (v for v in donnees.values() if isinstance(v, list)), None
        )
    if not isinstance(donnees, list):
        raise ValueError("dnf5: JSON list expected")
    return [d for d in donnees if isinstance(d, dict)]


def analyser_dnf5(texte_json, texte_json_cve="", texte_rpm=""):
    """Les entrées de dnf5, une par avis et par NEVRA.

    `advisory list --json` rend `name`, `type`, `severity`, `nevra` ;
    avec `--with-cve`, `advisory_name`, `advisory_severity`, `nevra` et
    `references` (`reference_id`, `reference_type`). Lève ValueError si
    la première sortie n'est pas une liste JSON.
    """
    cves = {}
    if (texte_json_cve or "").strip():
        try:
            references = _liste_json_dnf5(texte_json_cve)
        except ValueError:
            references = []
        for item in references:
            cle = (item.get("advisory_name", ""), item.get("nevra", ""))
            for ref in item.get("references") or []:
                if not isinstance(ref, dict):
                    continue
                ident = str(ref.get("reference_id") or "")
                genre = str(ref.get("reference_type") or "").lower()
                if ident and (genre == "cve" or _CVE.match(ident)):
                    cves.setdefault(cle, [])
                    if ident not in cves[cle]:
                        cves[cle].append(ident)
    lignes = []
    for item in _liste_json_dnf5(texte_json):
        nom = str(item.get("name") or item.get("advisory_name") or "")
        nevra = str(item.get("nevra") or "")
        severite = str(
            item.get("severity") or item.get("advisory_severity") or ""
        )
        if nom and nevra:
            lignes.append((nom, severite, nevra, cves.get((nom, nevra), [])))
    return _entrees_rpm(lignes, versions_rpm(texte_rpm))


def _entrees_rpm(lignes, installes):
    entrees = []
    for ident, severite, nevra, cves in lignes:
        nom, version, _ = decouper_nevra(nevra)
        if not nom:
            continue
        entrees.append(
            _entree(
                paquet=nom,
                installe=installes.get(nom, ""),
                corrige=version,
                avis=[ident],
                cves=list(cves),
                niveau=niveau_depuis_texte(severite),
                severite=severite,
                correctif=True,
                note=nevra,
            )
        )
    return entrees


def analyser_zypper(texte_xml):
    """Les entrées de `zypper --xmlout list-patches`, une par correctif.

    Chaque `<update kind="patch">` porte `name`, `edition`, `status`,
    `category`, `severity`, un `<summary>` et un `<issue-list>` dont les
    `<issue type="cve" id=…>` sont les CVE. Un correctif bloqué par une
    mise à jour de la pile logicielle (`blocked-update-list`) reste listé,
    marqué. Un correctif d'une autre catégorie que `security`, ou déjà
    appliqué, est écarté. Lève ValueError si le XML est illisible ou ne
    porte aucun `<update-status>` : un flux qui n'a que des messages
    d'erreur ne vaut pas « rien en attente ».
    """
    try:
        racine_xml = ElementTree.fromstring(texte_xml or "")
    except ElementTree.ParseError as erreur:
        raise ValueError(f"zypper: {erreur}") from erreur
    if racine_xml.tag != "update-status" and (
        racine_xml.find(".//update-status") is None
    ):
        raise ValueError("zypper: no update-status element")
    entrees = []
    for liste in racine_xml.iter():
        if liste.tag not in ("update-list", "blocked-update-list"):
            continue
        bloque = liste.tag == "blocked-update-list"
        for update in liste.findall("update"):
            if update.get("kind") != "patch":
                continue
            if (update.get("category") or "").lower() != "security":
                continue
            statut = update.get("status") or ""
            if statut in ("applied", "not-needed", "unwanted"):
                continue
            cves = [
                issue.get("id", "")
                for issue in update.iter("issue")
                if (issue.get("type") or "").lower() == "cve"
                and issue.get("id")
            ]
            resume = (update.findtext("summary") or "").strip()
            severite = update.get("severity") or ""
            nom = update.get("name") or ""
            entrees.append(
                _entree(
                    paquet=nom,
                    corrige=update.get("edition") or "",
                    avis=[nom] if nom else [],
                    cves=cves,
                    niveau=niveau_depuis_texte(severite),
                    severite=severite,
                    correctif=not bloque and statut in ("", "needed"),
                    note="; ".join(
                        x
                        for x in (
                            resume,
                            statut,
                            (
                                t("blocked by a package manager update")
                                if bloque
                                else ""
                            ),
                        )
                        if x
                    ),
                )
            )
    return entrees


def analyser(source, sorties, suite=""):
    """Les entrées d'un relevé : `sorties` est la liste des stdout des
    commandes de `commandes_releve`, dans le même ordre."""
    sorties = list(sorties) + [""] * 3
    if source == SOURCE_ARCH:
        return analyser_arch(sorties[0], sorties[1])
    if source == SOURCE_DEBSECAN:
        return analyser_debsecan(sorties[0], suite=suite, texte_apt=sorties[1])
    if source == SOURCE_APT:
        return analyser_apt(sorties[0])
    if source == SOURCE_DNF4:
        return analyser_dnf4(sorties[0], sorties[1], sorties[2])
    if source == SOURCE_DNF5:
        return analyser_dnf5(sorties[0], sorties[1], sorties[2])
    if source == SOURCE_ZYPPER:
        return analyser_zypper(sorties[0])
    raise ValueError(source)


# --- Rapport ---------------------------------------------------------------


def contenu_rapport(source, entrees, meta=None):
    """Le dict rangé en JSON : la source, les métadonnées du relevé et les
    entrées en dicts."""
    contenu = {"format": FORMAT_RAPPORT, "source": source}
    contenu.update(meta or {})
    contenu["entrees"] = [dict(e._asdict()) for e in entrees]
    return contenu


def entree_depuis_dict(donnees):
    """Une Entree d'un dict lu en JSON ; les champs manquants prennent
    leur valeur vide, les champs inconnus sont ignorés."""
    donnees = donnees if isinstance(donnees, dict) else {}
    return _entree(
        paquet=str(donnees.get("paquet") or ""),
        installe=str(donnees.get("installe") or ""),
        corrige=str(donnees.get("corrige") or ""),
        avis=_liste(donnees.get("avis")),
        cves=_liste(donnees.get("cves")),
        niveau=(
            donnees.get("niveau")
            if donnees.get("niveau") in NIVEAUX
            else "unknown"
        ),
        severite=str(donnees.get("severite") or ""),
        correctif=bool(donnees.get("correctif")),
        note=str(donnees.get("note") or ""),
    )


class Rapport:
    """Un relevé rangé : `security-updates.json` d'un dossier d'exécution."""

    def __init__(self, donnees, dossier=""):
        if not isinstance(donnees, dict) or not isinstance(
            donnees.get("entrees"), list
        ):
            raise ValueError(t("Report not readable:"))
        self.donnees = donnees
        self.dossier = dossier
        self.entrees = sorted(
            (entree_depuis_dict(e) for e in donnees["entrees"]),
            key=lambda e: (
                not e.correctif,
                rang(e.niveau),
                e.paquet.lower(),
                e.avis,
            ),
        )

    @classmethod
    def lire(cls, dossier):
        """Le relevé du dossier ; lève OSError ou ValueError s'il est
        illisible."""
        return cls(
            security_tools.lire_json(os.path.join(dossier, NOM_JSON)),
            dossier=dossier,
        )

    @property
    def nom(self):
        return os.path.basename((self.dossier or "").rstrip(os.sep))

    @property
    def source(self):
        return str(self.donnees.get("source") or "")

    @property
    def date(self):
        return str(self.donnees.get("date") or "")

    @property
    def en_attente(self):
        """Les entrées dont la correction s'installe maintenant."""
        return [e for e in self.entrees if e.correctif]

    @property
    def sans_correctif(self):
        """Les vulnérabilités connues qu'aucune version publiée ne corrige
        encore (arch-audit, debsecan)."""
        return [e for e in self.entrees if not e.correctif]

    @property
    def paquets_en_attente(self):
        return sorted({e.paquet for e in self.en_attente})

    def chercher(self, terme):
        """Les entrées dont le paquet, un avis ou une CVE vaut `terme`, sans
        égard à la casse ; à défaut, celles dont le paquet le contient."""
        cible = (terme or "").strip().lower()
        if not cible:
            return []
        exactes = [
            e
            for e in self.entrees
            if cible == e.paquet.lower()
            or cible in (x.lower() for x in e.avis + e.cves)
        ]
        if exactes:
            return exactes
        return [e for e in self.entrees if cible in e.paquet.lower()]


def par_niveau(entrees):
    """[(palier, nombre)] dans l'ordre de NIVEAUX, paliers vides compris."""
    compte = Counter(e.niveau for e in entrees)
    return [(niveau, compte.get(niveau, 0)) for niveau in NIVEAUX]


def _identite(entree):
    """Ce qui fait qu'une entrée est « la même » d'un relevé à l'autre : le
    paquet et ses identifiants, ou sa version corrigée quand la source n'en
    donne aucun (simulation apt)."""
    ids = tuple(sorted(set(entree.avis) | set(entree.cves)))
    return (entree.paquet, ids or (entree.corrige,))


def comparer(ancien, nouveau):
    """Ce qui change d'un relevé à l'autre, en mises à jour en attente :
    `apparues` et `reglees`, deux listes d'entrées."""
    avant = {_identite(e) for e in ancien.en_attente}
    apres = {_identite(e) for e in nouveau.en_attente}
    return {
        "apparues": [
            e for e in nouveau.en_attente if _identite(e) not in avant
        ],
        "reglees": [e for e in ancien.en_attente if _identite(e) not in apres],
    }


def urls(entree, source=""):
    """Les fiches publiques d'une entrée : le traqueur d'Arch pour un AVG
    ou une CVE d'arch-audit, celui de Debian pour debsecan, cve.org pour
    toute CVE."""
    liens = []
    for ident in entree.avis + entree.cves:
        if source == SOURCE_ARCH and re.match(r"^(AVG|CVE)-", ident):
            lien = URL_TRAQUEUR_ARCH.format(ident)
        elif source == SOURCE_DEBSECAN:
            lien = URL_TRAQUEUR_DEBIAN.format(ident)
        elif _CVE.match(ident):
            lien = URL_CVE.format(ident.upper())
        else:
            continue
        if lien not in liens:
            liens.append(lien)
    return liens


def lignes_brutes(texte, terme, limite=40):
    """Les lignes de la sortie brute qui citent `terme`, au plus `limite`."""
    cible = (terme or "").strip().lower()
    if not cible:
        return []
    return [x for x in (texte or "").splitlines() if cible in x.lower()][
        :limite
    ]


def nom_source(source):
    """Le nom lisible d'une source."""
    return {
        SOURCE_ARCH: "arch-audit",
        SOURCE_DEBSECAN: "debsecan",
        SOURCE_APT: t("apt simulation"),
        SOURCE_DNF4: "dnf4 updateinfo",
        SOURCE_DNF5: "dnf5 advisory",
        SOURCE_ZYPPER: "zypper list-patches",
    }.get(source, source or "?")


def en_markdown(rapport):
    """Le relevé en Markdown : en-tête, comptes par palier, puis les
    mises à jour en attente et les vulnérabilités sans correctif."""

    def cellule(texte):
        return (texte or "").replace("|", "\\|").replace("\n", " ")

    donnees = rapport.donnees
    lignes = [
        f"# {t('Security updates')} — {rapport.nom}",
        "",
        f"- {t('Date:')} {rapport.date}",
        f"- {t('System:')} {donnees.get('os_id', '')}",
        f"- {t('Source:')} {nom_source(rapport.source)}",
        f"- {t('Pending updates:')} {len(rapport.en_attente)}"
        f" ({len(rapport.paquets_en_attente)} {t('package(s)')})",
        f"- {t('Known vulnerabilities without fix:')}"
        f" {len(rapport.sans_correctif)}",
    ]
    if donnees.get("partiel"):
        lignes.append(f"- {_texte_partiel()}")
    lignes += [
        "",
        f"## {t('By severity')}",
        "",
    ]
    lignes += [f"- {n}: {c}" for n, c in par_niveau(rapport.en_attente)]
    for titre, entrees in (
        (t("Pending updates"), rapport.en_attente),
        (t("Known vulnerabilities without fix"), rapport.sans_correctif),
    ):
        lignes += ["", f"## {titre} ({len(entrees)})", ""]
        if not entrees:
            lignes.append(t("None."))
            continue
        lignes += [
            f"| {t('Package')} | {t('Installed version')} |"
            f" {t('Fixed in')} | {t('Severity')} | {t('Advisories')} |"
            f" CVE |",
            "|---|---|---|---|---|---|",
        ]
        for e in entrees:
            lignes.append(
                f"| {cellule(e.paquet)} | {cellule(e.installe)}"
                f" | {cellule(e.corrige)} | {e.niveau}"
                f" | {cellule(', '.join(e.avis))}"
                f" | {cellule(', '.join(e.cves))} |"
            )
    lignes.append("")
    return "\n".join(lignes)


# --- Tableau de bord -------------------------------------------------------


def resume_tableau_de_bord(base=None):
    """La ligne du tableau de bord : le dernier relevé rangé, relu.

    Critique quand une mise à jour en attente est critique ou haute,
    attention pour toute autre mise à jour en attente — sévérité inconnue
    comprise —, ok sans mise à jour en attente. Une vulnérabilité sans
    correctif ne change pas l'état : rien ne s'installe pour elle, elle va
    aux détails. Ne lance rien, ne lève jamais.
    """
    nom = t("Security updates")
    try:
        executions = security_tools.executions_connues(
            OUTIL, NOM_JSON, base=base
        )
        if not executions:
            return security_tools.resume_jamais(nom, cle=OUTIL)
        dossier = executions[0]
        try:
            rapport = Rapport.lire(dossier)
        except (OSError, ValueError) as erreur:
            return security_tools.resume(
                nom,
                security_tools.ETAT_INCONNU,
                f"{t('Report not readable:')} {type(erreur).__name__}",
                dossier=dossier,
                cle=OUTIL,
            )
        attente = rapport.en_attente
        paquets = rapport.paquets_en_attente
        if not attente:
            etat = security_tools.ETAT_OK
            titre = t("No pending security update.")
        else:
            graves = [e for e in attente if rang(e.niveau) <= rang("high")]
            etat = (
                security_tools.ETAT_CRITIQUE
                if graves
                else security_tools.ETAT_ATTENTION
            )
            titre = t("%s package(s) with a pending security update") % len(
                paquets
            )
        details = [f"{t('Source:')} {nom_source(rapport.source)}"]
        if attente:
            details.append(
                f"{t('By severity')}: "
                + ", ".join(f"{n} {c}" for n, c in par_niveau(attente) if c)
            )
        if rapport.sans_correctif:
            details.append(
                f"{t('Known vulnerabilities without fix:')}"
                f" {len(rapport.sans_correctif)}"
            )
        if rapport.source == SOURCE_APT:
            details.append(_texte_sans_identifiants())
        if rapport.donnees.get("partiel"):
            # Un dépôt écarté peut cacher des correctifs : le relevé ne
            # peut pas affirmer qu'il ne reste rien.
            details.append(_texte_partiel())
            if etat == security_tools.ETAT_OK:
                etat = security_tools.ETAT_ATTENTION
        return security_tools.resume(
            nom, etat, titre, dossier=dossier, details=details, cle=OUTIL
        )
    # Le protocole du tableau de bord interdit de lever : toute erreur
    # imprévue devient un état inconnu.
    except Exception as erreur:
        return security_tools.resume(
            nom,
            security_tools.ETAT_INCONNU,
            f"{t('Report not readable:')} {type(erreur).__name__}",
            cle=OUTIL,
        )


def _texte_sans_identifiants():
    return t("The apt simulation gives no advisory or CVE identifier.")


def _texte_partiel():
    return t(
        "A repository could not be refreshed and was skipped: the listing may be incomplete."
    )


# --- Lancement -------------------------------------------------------------


def capturer(commande, timeout=DELAI_RELEVE):
    """(code, stdout, stderr) d'une commande de relevé lancée en locale C,
    pour que les sorties gardent la forme que les analyseurs attendent ;
    (127, "", raison) si elle ne se lance pas. L'entrée standard est fermée : une
    question posée par la commande reçoit une fin de fichier au lieu
    d'attendre, invisible, jusqu'au délai. La commande et son code vont au
    journal de TODO."""
    from script.todo import todo_journal

    env = dict(os.environ, LC_ALL="C", LANG="C")
    try:
        fini = todo_journal.lancer_au_terminal(
            commande,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            text=True,
            timeout=timeout,
            env=env,
        )
    except (OSError, subprocess.SubprocessError) as erreur:
        return 127, "", str(erreur)
    return fini.returncode, fini.stdout or "", fini.stderr or ""


def caviarder(texte):
    """`texte` passé par `execute.redact_secrets` : une URL de dépôt qui
    porte `utilisateur:mot-de-passe@`, une option ou un jeton de secret
    sont masqués avant d'aller au rapport ou à l'écran."""
    from script.execute import execute

    return execute.redact_secrets(texte or "") or ""


def texte_brut(commandes, resultats):
    """La sortie brute rangée à côté du JSON : chaque commande, son code,
    puis son stdout et son stderr, caviardés. L'analyse lit la sortie
    d'origine ; seul ce qui est rangé est masqué."""
    morceaux = []
    for i, (code, sortie_std, erreur) in enumerate(resultats):
        commande = commandes[i] if i < len(commandes) else []
        morceaux += [
            f"$ {shlex.join(commande)}",
            f"[code {code}]",
            caviarder(sortie_std).rstrip("\n"),
        ]
        if erreur.strip():
            morceaux += ["[stderr]", caviarder(erreur).rstrip("\n")]
        morceaux.append("")
    return "\n".join(morceaux)


# --- Menu ------------------------------------------------------------------


class SecurityUpdatesMenuMixin(security_tools.SecurityToolMixin):
    """TODO › Execute › Security › Security updates of the operating system."""

    def prompt_execute_security_updates(self):
        print(t("Security updates of the operating system"))
        choices = [
            {"section": t("Security updates: method")},
            {
                "prompt_description": t(
                    "Method used on this machine and runs kept"
                )
            },
            {"section": t("Security updates: listing")},
            {"prompt_description": t("List the pending security updates")},
            {"prompt_description": t("Summary of a report")},
            {"prompt_description": t("Details of a package or advisory")},
            {"section": t("Security updates: action")},
            {"prompt_description": t("Apply the security updates")},
            {"section": t("Security updates: history")},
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
                self.execute_majsecu_status()
            elif status == "2":
                self.execute_majsecu_list()
            elif status == "3":
                self.execute_majsecu_summary()
            elif status == "4":
                self.execute_majsecu_details()
            elif status == "5":
                self.execute_majsecu_apply()
            elif status == "6":
                self.execute_majsecu_compare()
            elif status == "7":
                self.execute_majsecu_export()
            else:
                print(t("Command not found !"))

    # --- Méthode ---

    def execute_majsecu_status(self):
        source = self._majsecu_source_ici(verbeux=True)
        if source:
            print(f"{t('Source:')} {nom_source(source)}")
            outil = {
                SOURCE_ARCH: INSTALLATION_ARCH,
                SOURCE_DEBSECAN: INSTALLATION_DEBSECAN,
            }.get(source)
            if outil:
                chemin = security_tools.binaire(outil.binaire)
                if chemin:
                    print(f"✅ {t('Installed:')} {chemin}")
                else:
                    print(f"⚠ {t('%s is not installed.') % outil.nom}")
            for ligne in self._majsecu_annonce(source):
                print(f"\t{ligne}")
        dossier = security_tools.dossier_rapports(OUTIL)
        rapports = security_tools.executions_connues(OUTIL, NOM_JSON)
        print(f"{t('Reports folder:')} {dossier}")
        print(f"{t('Scans kept:')} {len(rapports)}")
        for chemin_rapport in rapports[:5]:
            self._majsecu_ligne_rapport(chemin_rapport)

    def _majsecu_source_ici(self, verbeux=False):
        """La source de ce système (SOURCE_*, dnf tranché), ou None après
        avoir dit pourquoi le système n'est pas couvert."""
        if sys.platform == "darwin":
            print(
                f"⚠ {t('macOS is not covered: softwareupdate lists no advisory or CVE, and no data is made up.')}"
            )
            return None
        famille = todo_install.family()
        os_id = todo_install.os_id()
        if verbeux:
            print(
                f"{t('System:')} {os_id or '?'} —"
                f" {t('package manager')} {famille or '?'}"
            )
        source = source_pour(famille, os_id)
        if source is None:
            print(
                f"⚠ {t('This system is not covered: no known package manager here.')}"
            )
            return None
        if source == "dnf":
            chemin = security_tools.binaire("dnf") or "dnf"
            _, texte = security_tools.sortie([chemin, "--version"])
            source = syntaxe_dnf(texte, os.path.realpath(chemin))
        return source

    def _majsecu_annonce(self, source):
        """Ce qui sort du poste pendant un relevé de `source`, en phrases."""
        if source == SOURCE_ARCH:
            return [
                t(
                    "arch-audit downloads the Arch Linux security tracker data (https://security.archlinux.org/all.json); the list of installed packages stays on this machine."
                )
            ]
        if source == SOURCE_DEBSECAN:
            return [
                t(
                    "debsecan downloads the Debian security tracker data of this release from security-tracker.debian.org; the list of installed packages stays on this machine."
                ),
                t(
                    "The apt simulation then reads the local package indexes and sends nothing."
                ),
            ]
        if source == SOURCE_APT:
            return [
                t(
                    "The apt simulation reads the local package indexes and sends nothing; refreshing them first contacts the configured mirrors."
                )
            ]
        if source in SOURCES_DNF:
            return [
                t(
                    "dnf may refresh the repository metadata from the configured mirrors, as any dnf command does; the list of installed packages stays on this machine."
                )
            ]
        if source == SOURCE_ZYPPER:
            return [
                t(
                    "zypper reads its repository metadata and may contact the configured repositories; the list of installed packages stays on this machine."
                )
            ]
        return []

    # --- Relevé ---

    def execute_majsecu_list(self):
        source = self._majsecu_source_ici()
        if not source:
            return
        binaire_source = None
        if source == SOURCE_ARCH:
            binaire_source = self._secu_assurer(INSTALLATION_ARCH)
            if not binaire_source:
                return
        elif source == SOURCE_DEBSECAN:
            binaire_source = self._secu_assurer(INSTALLATION_DEBSECAN)
            if not binaire_source:
                print(
                    t(
                        "Without debsecan, the apt simulation lists the updates from the security pockets."
                    )
                )
                source = SOURCE_APT
        elif source in SOURCES_DNF:
            binaire_source = security_tools.binaire("dnf") or "dnf"
        elif source == SOURCE_ZYPPER:
            binaire_source = security_tools.binaire("zypper") or "zypper"
        valeurs = os_release()
        suite = suite_debian(valeurs) if source == SOURCE_DEBSECAN else ""
        if source == SOURCE_DEBSECAN and not suite:
            print(
                f"⚠ {t('No Debian codename in /etc/os-release: debsecan cannot tell which vulnerabilities have a fix for this release.')}"
            )
        if source == SOURCE_ZYPPER and todo_install.os_id() in (
            OS_ID_TUMBLEWEED
        ):
            print(
                f"⚠ {t('Tumbleweed is updated as a whole by zypper dist-upgrade; its list of patches may be empty.')}"
            )
        # L'annonce précède toute question : le rafraîchissement d'apt
        # contacte déjà les miroirs.
        for ligne in self._majsecu_annonce(source):
            print(ligne)
        if source == SOURCE_APT:
            self._majsecu_rafraichir_apt()
        commandes = commandes_releve(
            source, binaire=binaire_source, suite=suite
        )
        for commande in commandes:
            security_tools.afficher_commande(commande)
        if not self._is_yes_default_yes(input(f"💬 {t('Continue? (Y/n): ')}")):
            print(t("Nothing to do."))
            return
        resultats = [capturer(c) for c in commandes]
        code = resultats[0][0]
        if code not in codes_acceptes(source):
            print(f"❌ {t('The listing failed, exit code')}: {code}")
            erreur = caviarder(resultats[0][2]).strip()
            if erreur:
                print("\n".join(erreur.splitlines()[-10:]))
            return
        partiel = code in codes_partiels(source)
        if partiel:
            print(f"⚠ {_texte_partiel()}")
        try:
            entrees = analyser(source, [r[1] for r in resultats], suite=suite)
        except ValueError as erreur:
            print(f"❌ {t('Output not understood:')} {erreur}")
            return
        meta = {
            "date": datetime.datetime.now().isoformat(timespec="seconds"),
            "os_id": todo_install.os_id(),
            "famille": todo_install.family() or "",
            "suite": suite,
            "binaire": binaire_source or "",
            "commandes": commandes,
            "codes": [r[0] for r in resultats],
            "partiel": partiel,
        }
        try:
            dossier = security_tools.creer_dossier(OUTIL, source)
        except OSError as erreur:
            print(f"❌ {t('Cannot create the reports folder:')} {erreur}")
            return
        try:
            security_tools.ecrire_prive(
                os.path.join(dossier, NOM_JSON),
                json.dumps(
                    contenu_rapport(source, entrees, meta),
                    indent=2,
                    ensure_ascii=False,
                ),
            )
            security_tools.ecrire_prive(
                os.path.join(dossier, NOM_BRUT),
                texte_brut(commandes, resultats),
            )
            rapport = Rapport.lire(dossier)
        except (OSError, ValueError) as erreur:
            print(f"❌ {t('Report not readable:')} {erreur}")
            return
        print(f"\n✅ {t('Scan kept in:')} {dossier}")
        self._majsecu_resume(rapport)

    def _majsecu_rafraichir_apt(self):
        """Propose de rafraîchir les index d'apt avant la simulation, défaut
        Non : sans lui, la simulation lit les index du dernier
        rafraîchissement."""
        commande = todo_install.refresh_command("apt-get")
        security_tools.afficher_commande(commande)
        if self._is_yes(
            input(
                f"💬 {t('Refresh the package indexes first (sudo)? (y/N): ')}"
            )
        ):
            code = security_tools.lancer_au_terminal(commande)
            if code:
                print(
                    f"⚠ {t('Refreshing the package indexes failed; the listing reads the indexes as they are.')}"
                )

    # --- Analyse ---

    def execute_majsecu_summary(self):
        rapport = self._majsecu_choisir_rapport()
        if rapport:
            self._majsecu_resume(rapport)

    def execute_majsecu_details(self):
        rapport = self._majsecu_choisir_rapport()
        if not rapport:
            return
        terme = input(
            f"💬 {t('Package, advisory or CVE, e.g. openssl: ')}"
        ).strip()
        if not terme:
            return
        trouvees = rapport.chercher(terme)
        if not trouvees:
            print(t("No finding matches."))
        for entree in trouvees:
            self._majsecu_afficher(entree, rapport.source)
        try:
            with open(
                os.path.join(rapport.dossier, NOM_BRUT),
                encoding="utf-8",
                errors="replace",
            ) as fichier:
                brutes = lignes_brutes(fichier.read(), terme)
        except OSError:
            brutes = []
        if brutes:
            print(f"\n── {t('Raw output lines')} ──")
            print("\n".join(brutes))

    # --- Application ---

    def execute_majsecu_apply(self):
        source = self._majsecu_source_ici()
        if not source:
            return
        paquets = []
        if source in SOURCES_APT:
            rapport = self._majsecu_dernier(SOURCES_APT)
            if not rapport:
                print(
                    t("No scan yet: run « %s » first.")
                    % t("List the pending security updates")
                )
                return
            paquets = rapport.paquets_en_attente
            print(
                t(
                    "apt has no security filter: the packages pending in the scan %s are upgraded, and only them."
                )
                % rapport.nom
            )
        elif source == SOURCE_ARCH:
            print(
                f"⚠ {t('Arch Linux does not support partial upgrades: the security fixes come with a full system upgrade.')}"
            )
        etapes = commandes_application(
            source,
            paquets,
            binaire_dnf=security_tools.binaire("dnf") or "dnf",
        )
        if not etapes:
            print(t("No pending security update."))
            return
        for etape in etapes:
            security_tools.afficher_commande(etape)
        if not self._is_yes(
            input(f"💬 {t('Run these commands now? (y/N): ')}")
        ):
            print(t("Nothing to do."))
            return
        for etape in etapes:
            code = security_tools.lancer_au_terminal(etape)
            issue = issue_application(source, code)
            if issue == "redemarrage":
                print(
                    f"⚠ {t('A reboot is suggested to complete the update.')}"
                )
            elif issue == "relancer":
                print(
                    f"⚠ {t('The package manager updated itself: run « %s » again to install the remaining patches.') % t('Apply the security updates')}"
                )
                return
            elif issue == "echec":
                print(f"❌ {t('Command failed, exit code')}: {code}")
                return
        print(
            f"✅ {t('Done; « %s » shows what is left.') % t('List the pending security updates')}"
        )

    def _majsecu_dernier(self, sources):
        """Le relevé le plus récent dont la source est dans `sources`, ou
        None."""
        for chemin in security_tools.executions_connues(OUTIL, NOM_JSON):
            try:
                rapport = Rapport.lire(chemin)
            except (OSError, ValueError):
                continue
            if rapport.source in sources:
                return rapport
        return None

    # --- Historique ---

    def execute_majsecu_compare(self):
        if len(security_tools.executions_connues(OUTIL, NOM_JSON)) < 2:
            print(t("Two scans are needed to compare."))
            return
        print(t("Older scan:"))
        ancien = self._majsecu_choisir_rapport(defaut=1)
        if not ancien:
            return
        print(t("Newer scan:"))
        nouveau = self._majsecu_choisir_rapport(defaut=0)
        if not nouveau:
            return
        if ancien.source != nouveau.source:
            print(
                f"⚠ {t('The two scans do not come from the same source.')}"
                f" ({nom_source(ancien.source)} →"
                f" {nom_source(nouveau.source)})"
            )
        ecart = comparer(ancien, nouveau)
        for titre, entrees, signe in (
            (t("New pending updates"), ecart["apparues"], "+"),
            (t("Updates no longer pending"), ecart["reglees"], "-"),
        ):
            print(f"\n── {titre} ({len(entrees)}) ──")
            for e in entrees:
                ids = ", ".join(
                    e.avis + [c for c in e.cves if c not in e.avis]
                )
                print(
                    f" {signe} [{e.niveau}] {e.paquet} {e.corrige}"
                    + (f" — {ids}" if ids else "")
                )

    def execute_majsecu_export(self):
        rapport = self._majsecu_choisir_rapport()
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

    def _majsecu_choisir_rapport(self, defaut=0):
        """Le relevé choisi parmi ceux gardés, ou None."""
        rapports = security_tools.executions_connues(OUTIL, NOM_JSON)
        if not rapports:
            print(
                t("No scan yet: run « %s » first.")
                % t("List the pending security updates")
            )
            return None
        for i, chemin in enumerate(rapports, 1):
            self._majsecu_ligne_rapport(chemin, numero=i)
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

    def _majsecu_ligne_rapport(self, chemin, numero=None):
        tete = f"\t{numero}: " if numero else "\t"
        try:
            rapport = Rapport.lire(chemin)
        except (OSError, ValueError):
            print(f"{tete}{os.path.basename(chemin)} — {t('unreadable')}")
            return
        print(
            f"{tete}{rapport.nom} — {nom_source(rapport.source)},"
            f" {len(rapport.paquets_en_attente)} {t('package(s)')}"
            f" {t('with a pending security update')}"
        )

    def _majsecu_resume(self, rapport):
        attente = rapport.en_attente
        print(f"\n── {t('Security updates')} {rapport.nom} ──")
        print(f"{t('Date:')} {rapport.date}")
        print(f"{t('System:')} {rapport.donnees.get('os_id', '')}")
        print(f"{t('Source:')} {nom_source(rapport.source)}")
        print(
            f"{t('Pending updates:')} {len(attente)}"
            f" ({len(rapport.paquets_en_attente)} {t('package(s)')})"
        )
        print(f"{t('By severity')}:")
        print(
            "\t"
            + ", ".join(
                f"{nom} {nombre}" for nom, nombre in par_niveau(attente)
            )
        )
        for e in attente:
            if rang(e.niveau) <= rang("high"):
                print(
                    f"\t⚠ [{e.niveau}] {e.paquet} {e.installe} → {e.corrige}"
                    f" — {', '.join(e.avis)}"
                )
        if rapport.sans_correctif:
            print(
                f"{t('Known vulnerabilities without fix:')}"
                f" {len(rapport.sans_correctif)}"
            )
        if rapport.source == SOURCE_APT:
            print(_texte_sans_identifiants())
        if rapport.donnees.get("partiel"):
            print(f"⚠ {_texte_partiel()}")

    def _majsecu_afficher(self, entree, source):
        icone = "⚠" if rang(entree.niveau) <= rang("high") else "•"
        etat = (
            t("fix available") if entree.correctif else t("no fix available")
        )
        print(f"\n{icone} [{entree.niveau}] {entree.paquet} — {etat}")
        if entree.installe:
            print(f"\t{t('Installed version')}: {entree.installe}")
        if entree.corrige:
            print(f"\t{t('Fixed in:')} {entree.corrige}")
        if entree.severite:
            print(f"\t{t('Severity')}: {entree.severite}")
        if entree.avis:
            print(f"\t{t('Advisories')}: {', '.join(entree.avis)}")
        if entree.cves:
            print(f"\tCVE: {', '.join(entree.cves)}")
        if entree.note:
            print(f"\t{entree.note}")
        for lien in urls(entree, source):
            print(f"\t{lien}")
