#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Trivy : les images Docker d'ERPLibre, leurs fichiers, et la lecture des
rapports.

Trivy cherche trois genres de constats : les vulnérabilités connues des
paquets (ceux du système de l'image et ceux des langages), les erreurs de
configuration (Dockerfile, Kubernetes, Terraform…) et les secrets écrits en
clair. Ce module pose l'outil, lance quatre analyses — une image locale
(`trivy image`), les fichiers Docker du dépôt (`trivy config`), un dossier
(`trivy fs`), la nomenclature CycloneDX d'une image — range chacune dans
son propre dossier horodaté, puis relit le JSON : résumé par sévérité et
par classe, constats filtrés, détail d'un identifiant, comparaison de deux
analyses, export Markdown.

Ce qui sort du poste :

- la base des vulnérabilités, une image OCI tirée de mirror.gcr.io puis de
  ghcr.io, téléchargée au premier scan puis rafraîchie quand sa date
  `NextUpdate` est passée ; la base Java ne vient que si l'analyse
  rencontre des archives Java ; le paquet des règles de configuration vient
  du même miroir, avec les règles embarquées dans le binaire pour repli ;
- rien de ce qui est analysé : l'image se lit par le moteur local
  (`--image-src docker`) ou par une archive `save`, jamais par un registre,
  et `--offline-scan` empêche les requêtes à Maven Central ;
- la télémétrie et la vérification de version, une même requête vers
  check.trivy.dev, sont coupées par TRIVY_DISABLE_TELEMETRY et
  TRIVY_SKIP_VERSION_CHECK, posées par `env` devant chaque commande : une
  version qui ignore ces variables les ignore sans échouer, là où un
  drapeau inconnu la ferait sortir en erreur.

Le JSON part sur la sortie standard, redirigée vers un fichier ouvert en
0600 par TODO : jamais un fichier de root, même quand le moteur exige sudo.
Trivy masque la valeur d'un secret, mais garde les lignes qui l'entourent ;
`assainir` retire ces extraits, le code cité par une erreur de
configuration et la configuration de l'image (ses variables d'environnement)
avant que rien ne s'affiche ou ne se range.

`--exit-code` déplace « des constats » sur CODE_CONSTATS, sans quoi Trivy
sort en 0 même avec des constats ; 0 dit alors « rien trouvé » et tout
autre code une erreur.

Les rapports vont dans `private/security/trivy/`. Les fonctions du haut sont
pures pour se tester sans l'outil ; le mixin du bas porte le dialogue.
"""

import datetime
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter, namedtuple

import click

from script.todo import container_runtime, security_tools, todo_install
from script.todo.todo_i18n import t

OUTIL = "trivy"
BINAIRE = "trivy"
NOM_TABLEAU = "Trivy"
DEPOT = "aquasecurity/trivy"
URL_PROJET = "https://trivy.dev/"

NOM_JSON = "trivy.json"
# La sortie brute de Trivy, effacée dès que NOM_JSON est assaini : ni une
# analyse interrompue ni un rapport non assaini ne comptent comme exécution.
NOM_BRUT = "trivy.brut.json"
NOM_META = "execution.json"
NOM_MARKDOWN = "trivy.md"
NOM_SBOM = "sbom.cdx.json"
NOM_ARCHIVE = "image.tar"

# Le paquet s'appelle trivy partout où il existe, mais seulement dans
# certaines versions : Arch (extra), Fedora et EPEL, Debian unstable,
# openSUSE Tumbleweed ; Ubuntu n'en a pas. `paquet_disponible` interroge le
# gestionnaire avant de proposer son plan ; sans paquet, la release GitHub.
PAQUETS = {famille: [BINAIRE] for famille in todo_install.FAMILIES}
FORMULE_BREW = "trivy"
# Le code 0 dit que le paquet est proposé par un dépôt configuré, sans
# dépendre de la langue de la sortie.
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

# Préfixe de toute commande Trivy : coupe la requête vers check.trivy.dev.
VARIABLES_DISCRETION = (
    "TRIVY_DISABLE_TELEMETRY=true",
    "TRIVY_SKIP_VERSION_CHECK=true",
)

# Code demandé par `--exit-code` quand Trivy trouve un constat ; 1 reste
# celui de l'erreur.
CODE_CONSTATS = 3
SCANNERS = "vuln,misconfig,secret"
# Le délai par défaut de Trivy, 5 minutes, ne suffit pas à une image de
# plusieurs Go au premier passage.
DELAI_SCAN = "30m"
# Trivy reconnaît `Dockerfile`, `Dockerfile.<ext>` et `<nom>.Dockerfile` ;
# `Dockerfile.prod.pkg` lui échappe sans ce motif.
MOTIF_DOCKERFILE = r"dockerfile:Dockerfile\..+"
DOSSIER_DOCKER = "docker"
SAUTER_BASE = "--skip-db-update"
SAUTER_JAVA = "--skip-java-db-update"
SAUTER_REGLES = "--skip-check-update"
SAUTER_MISE_A_JOUR = (SAUTER_BASE, SAUTER_JAVA, SAUTER_REGLES)

GENRE_IMAGE = "image"
GENRE_CONFIG = "config"
GENRE_FS = "fs"
GENRE_SBOM = "sbom"

VULNERABILITE = "vulnerability"
CONFIGURATION = "misconfiguration"
SECRET = "secret"
GENRES_CONSTAT = (VULNERABILITE, CONFIGURATION, SECRET)

# Du plus grave au moins grave ; « unknown » ferme la marche.
NIVEAUX = ("critical", "high", "medium", "low", "unknown")
NIVEAUX_CRITIQUES = ("critical", "high")
# Les statuts d'une règle de configuration qui ne sont pas un échec.
STATUTS_SANS_ECHEC = ("PASS", "EXCEPTION")

# Ce qui survit à `assainir`. Un secret garde sa règle et sa position, sans
# `Match` ni `Code` ; une erreur de configuration perd le code cité.
CHAMPS_SECRET = (
    "RuleID",
    "Category",
    "Severity",
    "Title",
    "StartLine",
    "EndLine",
)
CHAMPS_COUCHE = ("Digest", "DiffID")
CHAMPS_CAUSE = ("Resource", "Provider", "Service", "StartLine", "EndLine")
CHAMPS_METADONNEES = ("OS", "ImageID", "RepoTags", "RepoDigests")
CHAMPS_CONFIG_RETIRES = ("Traces",)

URL_NVD = "https://nvd.nist.gov/vuln/detail/{}"
URL_GHSA = "https://github.com/advisories/{}"

# Un constat de Trivy, sans rien qui dérive d'un secret.
Constat = namedtuple(
    "Constat",
    (
        "genre",
        "ident",
        "niveau",
        "cible",
        "classe",
        "type",
        "paquet",
        "version",
        "correction",
        "titre",
        "url",
        "ligne",
    ),
)

_IMAGE_COMPOSE = re.compile(r"^\s*image:\s*[\"']?([^\s\"'#]+)", re.MULTILINE)
_NOM_COMPOSE = re.compile(r"^(docker-)?compose.*\.ya?ml$")
_DATE_GO = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})")


# --- Installation ----------------------------------------------------------


def motifs_release(systeme, arch):
    """(motif de l'archive, motif des sommes) d'une release GitHub.

    Les archives se nomment `trivy_<X.Y.Z>_<Système>-<Arch>.tar.gz`, où
    linux s'écrit Linux, darwin macOS, amd64 64bit et arm64 ARM64 ; les
    sommes, `trivy_<X.Y.Z>_checksums.txt`, au format de sha256sum.
    """
    nom_systeme = {"linux": "Linux", "darwin": "macOS"}[systeme]
    nom_arch = {"amd64": "64bit", "arm64": "ARM64"}[arch]
    return (
        rf"trivy_\d+\.\d+\.\d+_{nom_systeme}-{nom_arch}\.tar\.gz",
        r"trivy_\d+\.\d+\.\d+_checksums\.txt",
    )


INSTALLATION = security_tools.Installation(
    "Trivy",
    BINAIRE,
    paquets=PAQUETS,
    brew=FORMULE_BREW,
    release=(DEPOT, motifs_release),
    url=URL_PROJET,
)
# La même, sans paquet : `_secu_installer` passe alors à la release.
INSTALLATION_SANS_PAQUET = security_tools.Installation(
    "Trivy",
    BINAIRE,
    release=(DEPOT, motifs_release),
    url=URL_PROJET,
)


def paquet_disponible(famille=None, plateforme=None, executer=None):
    """Le gestionnaire de paquets de cette machine propose-t-il trivy ?

    Sur macOS, Homebrew a la formule : vrai. Sous Linux, la commande de
    DISPONIBILITE de la famille doit sortir en 0 ; une famille inconnue, une
    commande absente ou trop lente donnent faux. `executer(commande)` rend
    (code, sortie).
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
    """Les étapes qui mettent Trivy à jour par le gestionnaire de paquets.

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
    if not famille:
        return []
    return todo_install.install_steps(PAQUETS, famille=famille)


def vient_d_une_release(chemin):
    """Le binaire est-il celui que la release a posé dans `~/.local/bin` ?"""
    dossier = os.path.expanduser(security_tools.DOSSIER_LOCAL_BIN)
    return os.path.dirname(os.path.abspath(chemin)) == os.path.normpath(
        dossier
    )


# --- Version et base -------------------------------------------------------


def prefixe_env(docker_host=None):
    """`env` et ses variables, à poser devant le binaire de Trivy.

    `docker_host` vise la socket d'un démon sans privilège, que le client
    Docker de Trivy lit dans DOCKER_HOST comme le client `docker`."""
    prefixe = ["env", *VARIABLES_DISCRETION]
    if docker_host:
        prefixe.append(f"DOCKER_HOST={docker_host}")
    return prefixe


def commande_version(trivy=BINAIRE):
    """`trivy version --format json`, qui lit le cache sans réseau."""
    return prefixe_env() + [trivy, "version", "--format", "json"]


def _date_go(texte):
    """Une date RFC 3339 de Go (« 2026-01-02T03:04:05.678Z ») en datetime
    UTC, ou None. Les fractions et le fuseau sont ignorés : Trivy écrit ces
    dates en UTC."""
    trouve = _DATE_GO.match(str(texte or ""))
    if not trouve:
        return None
    try:
        return datetime.datetime.strptime(
            f"{trouve.group(1)} {trouve.group(2)}", "%Y-%m-%d %H:%M:%S"
        ).replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def _infos_base(base):
    """{"mise_a_jour", "prochaine"} d'une entrée `VulnerabilityDB` ou
    `JavaDB`, deux datetime, ou None si l'une des dates manque."""
    if not isinstance(base, dict):
        return None
    mise_a_jour = _date_go(base.get("UpdatedAt"))
    prochaine = _date_go(base.get("NextUpdate"))
    if mise_a_jour and prochaine:
        return {"mise_a_jour": mise_a_jour, "prochaine": prochaine}
    return None


def lire_infos_version(texte):
    """{"version": tuple ou None, "base": dict ou None, "java": dict ou
    None} depuis la sortie de `trivy version --format json`.

    `base` et `java` portent `mise_a_jour` et `prochaine`, deux datetime,
    quand la base des vulnérabilités, ou la base Java, est dans le cache ;
    None sinon. Une sortie qui n'est pas du JSON — version ancienne,
    binaire cassé — ne donne que le premier `X.Y.Z` qu'elle contient.
    """
    try:
        donnees = json.loads(texte or "")
    except ValueError:
        return {
            "version": security_tools.version(texte),
            "base": None,
            "java": None,
        }
    if not isinstance(donnees, dict):
        return {"version": None, "base": None, "java": None}
    return {
        "version": security_tools.version(str(donnees.get("Version", ""))),
        "base": _infos_base(donnees.get("VulnerabilityDB")),
        "java": _infos_base(donnees.get("JavaDB")),
    }


def options_sans_mise_a_jour(infos):
    """Les options qui interdisent tout téléchargement de base, pour un
    scan sur le cache. `--skip-java-db-update` n'y est que si la base Java
    est déjà dans le cache : Trivy le refuse au premier passage, et sort en
    erreur dès qu'il rencontre une archive Java."""
    options = [SAUTER_BASE, SAUTER_REGLES]
    if infos.get("java"):
        options.insert(1, SAUTER_JAVA)
    return options


def base_perimee(infos_base, maintenant=None):
    """La base doit-elle être téléchargée avant l'analyse ? Vrai sans base
    ou quand sa date `NextUpdate` est passée."""
    if not infos_base:
        return True
    maintenant = maintenant or datetime.datetime.now(datetime.timezone.utc)
    return infos_base["prochaine"] <= maintenant


def dossier_cache(environ=None, plateforme=None):
    """Le cache de Trivy pour ce compte : TRIVY_CACHE_DIR, sinon
    `trivy` sous le cache de l'utilisateur — XDG_CACHE_HOME ou
    `~/.cache` sous Linux, `~/Library/Caches` sous macOS."""
    environ = os.environ if environ is None else environ
    plateforme = plateforme or sys.platform
    if environ.get("TRIVY_CACHE_DIR"):
        return environ["TRIVY_CACHE_DIR"]
    if plateforme == "darwin":
        parent = os.path.join("~", "Library", "Caches")
    else:
        parent = environ.get("XDG_CACHE_HOME") or os.path.join("~", ".cache")
    return os.path.join(os.path.expanduser(parent), "trivy")


# --- Commandes -------------------------------------------------------------


def valider_image(reference):
    """`reference` nettoyée, ou ValueError : une référence d'image ne porte
    ni espace ni tiret initial, qui la ferait lire comme une option."""
    reference = (reference or "").strip()
    if (
        not reference
        or reference.startswith("-")
        or re.search(r"\s", reference)
    ):
        raise ValueError(reference)
    return reference


def valider_chemin(chemin):
    """Le chemin absolu de `chemin`, ou ValueError s'il n'existe pas ou
    commence par un tiret. Absolu, il commence par `/` et ne peut plus
    passer pour une option."""
    chemin = (chemin or "").strip()
    if not chemin or chemin.startswith("-"):
        raise ValueError(chemin)
    absolu = os.path.abspath(os.path.expanduser(chemin))
    if not os.path.exists(absolu):
        raise ValueError(absolu)
    return absolu


def _options_communes(severites=(), sauter=()):
    """`--severity` si `severites`, puis les options de `sauter` qui sont
    l'une de SAUTER_MISE_A_JOUR ; toute autre valeur est ignorée."""
    options = []
    if severites:
        options += ["--severity", ",".join(s.upper() for s in severites)]
    return options + [o for o in sauter if o in SAUTER_MISE_A_JOUR]


def commande_image(
    trivy=BINAIRE,
    image=None,
    archive=None,
    docker_host=None,
    severites=(),
    sauter=(),
):
    """La commande d'une analyse d'image, JSON sur la sortie standard.

    `image` se lit dans le démon Docker local et nulle part ailleurs
    (`--image-src docker`, sans repli sur un registre) ; `archive`, un tar
    produit par `save`, se lit par `--input`. L'un des deux, sinon
    ValueError. `severites` restreint les paliers rapportés, `sauter` porte
    les options de SAUTER_MISE_A_JOUR à poser.
    """
    if bool(image) == bool(archive):
        raise ValueError("image or archive")
    commande = prefixe_env(docker_host) + [
        trivy,
        "image",
        "--format",
        "json",
        "--scanners",
        SCANNERS,
        "--exit-code",
        str(CODE_CONSTATS),
        "--offline-scan",
        "--timeout",
        DELAI_SCAN,
    ]
    commande += _options_communes(severites, sauter)
    if archive:
        return commande + ["--input", archive]
    return commande + ["--image-src", "docker", valider_image(image)]


def commande_config(trivy=BINAIRE, dossier=".", severites=(), sauter=()):
    """La commande d'une analyse de configuration de `dossier`. Seule
    `--skip-check-update` de `sauter` s'y applique : `trivy config` ne lit
    aucune base de vulnérabilités."""
    commande = prefixe_env() + [
        trivy,
        "config",
        "--format",
        "json",
        "--exit-code",
        str(CODE_CONSTATS),
        "--file-patterns",
        MOTIF_DOCKERFILE,
    ]
    if SAUTER_REGLES in sauter:
        commande.append(SAUTER_REGLES)
    if severites:
        commande += ["--severity", ",".join(s.upper() for s in severites)]
    return commande + [valider_chemin(dossier)]


def commande_fs(trivy=BINAIRE, chemin=".", severites=(), sauter=()):
    """La commande d'une analyse de dossier : paquets, configuration,
    secrets."""
    commande = prefixe_env() + [
        trivy,
        "fs",
        "--format",
        "json",
        "--scanners",
        SCANNERS,
        "--exit-code",
        str(CODE_CONSTATS),
        "--offline-scan",
        "--timeout",
        DELAI_SCAN,
    ]
    commande += _options_communes(severites, sauter)
    return commande + [valider_chemin(chemin)]


def commande_sbom(trivy=BINAIRE, image=None, archive=None, docker_host=None):
    """La nomenclature CycloneDX d'une image, sur la sortie standard.

    Sans `--scanners`, le format CycloneDX coupe la recherche de
    vulnérabilités, donc la base des vulnérabilités ; la base Java sert
    encore à reconnaître les archives Java de l'image."""
    if bool(image) == bool(archive):
        raise ValueError("image or archive")
    commande = prefixe_env(docker_host) + [
        trivy,
        "image",
        "--format",
        "cyclonedx",
        "--offline-scan",
        "--timeout",
        DELAI_SCAN,
    ]
    if archive:
        return commande + ["--input", archive]
    return commande + ["--image-src", "docker", valider_image(image)]


def lecture_directe(fiche):
    """Trivy peut-il lire l'image dans le démon, sans archive ?

    Seulement Docker joignable sans sudo : Podman ne s'atteint que par une
    socket qu'il faut activer à part, et un Docker qui exige sudo
    obligerait à lancer Trivy en root. Les deux passent par `save`."""
    return fiche.get("moteur") == "docker" and bool(fiche.get("sans_sudo"))


# --- Fichiers du dépôt -----------------------------------------------------


def fichiers_compose(base=None):
    """Les fichiers compose de la racine et de `docker/`, triés."""
    base = base or security_tools.racine()
    trouves = []
    for dossier in (base, os.path.join(base, DOSSIER_DOCKER)):
        try:
            noms = sorted(os.listdir(dossier))
        except OSError:
            continue
        trouves += [
            os.path.join(dossier, n)
            for n in noms
            if _NOM_COMPOSE.match(n)
            and os.path.isfile(os.path.join(dossier, n))
        ]
    return trouves


def images_compose(fichiers):
    """[(fichier, image)] des clés `image:` des fichiers compose, dans
    l'ordre de lecture et sans doublon ; un fichier illisible est sauté."""
    vues, resultat = set(), []
    for chemin in fichiers:
        try:
            with open(chemin, encoding="utf-8", errors="replace") as f:
                texte = f.read()
        except OSError:
            continue
        for image in _IMAGE_COMPOSE.findall(texte):
            if image not in vues:
                vues.add(image)
                resultat.append((chemin, image))
    return resultat


def nom_image(image):
    """`dépôt:étiquette` d'une image de `container_runtime.lister_images`."""
    return container_runtime.reference_image(image)


# --- Rapport ---------------------------------------------------------------


def niveau(texte):
    """Le palier d'une sévérité de Trivy (« HIGH »), en minuscules ;
    « unknown » pour tout ce qui n'est pas l'un des cinq."""
    bas = str(texte or "").strip().lower()
    return bas if bas in NIVEAUX else "unknown"


def rang(palier):
    """La position de `palier` dans NIVEAUX, 0 pour le plus grave."""
    try:
        return NIVEAUX.index(palier)
    except ValueError:
        return len(NIVEAUX) - 1


def _garder(dictionnaire, champs):
    return {
        c: dictionnaire[c]
        for c in champs
        if isinstance(dictionnaire, dict) and c in dictionnaire
    }


def assainir(donnees):
    """Une copie du rapport sans rien qui dérive d'un secret ni du code lu.

    Un secret ne garde que CHAMPS_SECRET et l'empreinte de sa couche ; une
    erreur de configuration perd `CauseMetadata.Code` et ses traces Rego ;
    les métadonnées ne gardent que CHAMPS_METADONNEES — la configuration de
    l'image porte ses variables d'environnement, où un mot de passe se
    glisse. Un document qui n'est pas un dict rend {}.
    """
    if not isinstance(donnees, dict):
        return {}
    propre = {
        k: v for k, v in donnees.items() if k not in ("Metadata", "Results")
    }
    propre["Metadata"] = _garder(donnees.get("Metadata"), CHAMPS_METADONNEES)
    resultats = []
    for resultat in _entrees(donnees, "Results"):
        copie = dict(resultat)
        secrets = []
        for secret in _entrees(resultat, "Secrets"):
            garde = _garder(secret, CHAMPS_SECRET)
            couche = _garder(secret.get("Layer"), CHAMPS_COUCHE)
            if couche:
                garde["Layer"] = couche
            secrets.append(garde)
        if "Secrets" in resultat:
            copie["Secrets"] = secrets
        configurations = []
        for config in _entrees(resultat, "Misconfigurations"):
            garde = {
                k: v
                for k, v in config.items()
                if k not in CHAMPS_CONFIG_RETIRES + ("CauseMetadata",)
            }
            cause = _garder(config.get("CauseMetadata"), CHAMPS_CAUSE)
            if cause:
                garde["CauseMetadata"] = cause
            configurations.append(garde)
        if "Misconfigurations" in resultat:
            copie["Misconfigurations"] = configurations
        resultats.append(copie)
    propre["Results"] = resultats
    return propre


def _ligne(entree):
    """« 12 » ou « 12-14 » depuis StartLine/EndLine, ou ""."""
    cause = entree.get("CauseMetadata")
    cause = cause if isinstance(cause, dict) else {}
    debut = entree.get("StartLine") or cause.get("StartLine")
    fin = entree.get("EndLine") or cause.get("EndLine")
    if not debut:
        return ""
    return f"{debut}-{fin}" if fin and fin != debut else str(debut)


def _texte(valeur):
    """`valeur` en texte, "" pour None : un champ nul du JSON ne casse ni
    un tri ni un `lower()`."""
    return "" if valeur is None else str(valeur)


def _entrees(resultat, cle):
    """Les dicts de la liste `resultat[cle]` ; [] si ce n'est pas une
    liste, et tout élément qui n'est pas un dict est sauté."""
    valeur = resultat.get(cle) if isinstance(resultat, dict) else None
    if not isinstance(valeur, list):
        return []
    return [e for e in valeur if isinstance(e, dict)]


def constats_du_resultat(resultat):
    """Les constats d'une entrée `Results[]`, dans l'ordre du JSON.

    Une règle de configuration réussie (PASS) ou exemptée (EXCEPTION) n'est
    pas un constat : Trivy ne les écrit qu'avec `--include-non-failures`.
    Tous les champs sont rendus en texte, "" quand ils manquent.
    """
    if not isinstance(resultat, dict):
        return []
    cible = _texte(resultat.get("Target"))
    classe = _texte(resultat.get("Class"))
    genre_cible = _texte(resultat.get("Type"))
    constats = []
    for v in _entrees(resultat, "Vulnerabilities"):
        constats.append(
            Constat(
                VULNERABILITE,
                _texte(v.get("VulnerabilityID")),
                niveau(v.get("Severity")),
                cible,
                classe,
                genre_cible,
                _texte(v.get("PkgName")),
                _texte(v.get("InstalledVersion")),
                _texte(v.get("FixedVersion")),
                _texte(v.get("Title")),
                _texte(v.get("PrimaryURL")),
                "",
            )
        )
    for m in _entrees(resultat, "Misconfigurations"):
        if _texte(m.get("Status")).upper() in STATUTS_SANS_ECHEC:
            continue
        constats.append(
            Constat(
                CONFIGURATION,
                _texte(m.get("ID") or m.get("AVDID")),
                niveau(m.get("Severity")),
                cible,
                classe,
                _texte(m.get("Type")) or genre_cible,
                "",
                "",
                "",
                _texte(m.get("Title")),
                _texte(m.get("PrimaryURL")),
                _ligne(m),
            )
        )
    for s in _entrees(resultat, "Secrets"):
        constats.append(
            Constat(
                SECRET,
                _texte(s.get("RuleID")),
                niveau(s.get("Severity")),
                cible,
                classe,
                genre_cible,
                "",
                "",
                "",
                _texte(s.get("Title")),
                "",
                _ligne(s),
            )
        )
    return constats


def _cle_tri(c):
    return (
        rang(c.niveau),
        GENRES_CONSTAT.index(c.genre),
        c.cible,
        c.paquet.lower(),
        c.ident,
    )


class Rapport:
    """Le JSON assaini d'une analyse, et les métadonnées gardées à côté.

    `donnees` est le dict lu (`Results[]`), `meta` celui de
    `execution.json` — genre, cible, version, code de sortie — ou {}.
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
        if not isinstance(donnees, dict):
            raise ValueError(NOM_JSON)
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
        return _entrees(self.donnees, "Results")

    @property
    def cibles(self):
        """[(Target, Class, Type)] des résultats."""
        return [
            (
                _texte(r.get("Target")),
                _texte(r.get("Class")),
                _texte(r.get("Type")),
            )
            for r in self.resultats
        ]

    @property
    def paquets(self):
        """Le nombre de paquets que Trivy a listés (`--list-all-pkgs`)."""
        return sum(len(_entrees(r, "Packages")) for r in self.resultats)

    @property
    def constats(self):
        """Tous les constats, du plus grave au moins grave."""
        resultat = []
        for r in self.resultats:
            resultat += constats_du_resultat(r)
        return sorted(resultat, key=_cle_tri)

    def entrees(self, ident):
        """[(résultat, genre, entrée)] dont l'identifiant vaut `ident`, sans
        égard à la casse : VulnerabilityID, ID ou AVDID, RuleID."""
        cible = (ident or "").strip().upper()
        trouvees = []
        if not cible:
            return trouvees
        for r in self.resultats:
            for genre, cle, champs in (
                (VULNERABILITE, "Vulnerabilities", ("VulnerabilityID",)),
                (CONFIGURATION, "Misconfigurations", ("ID", "AVDID")),
                (SECRET, "Secrets", ("RuleID",)),
            ):
                for entree in _entrees(r, cle):
                    noms = [_texte(entree.get(c)).upper() for c in champs]
                    if cible in noms:
                        trouvees.append((r, genre, entree))
        return trouvees


def par_niveau(constats, genre=None):
    """[(palier, nombre)] dans l'ordre de NIVEAUX, paliers vides compris ;
    `genre` restreint aux constats de ce genre."""
    compte = Counter(
        c.niveau for c in constats if genre is None or c.genre == genre
    )
    return [(n, compte.get(n, 0)) for n in NIVEAUX]


def par_genre(constats):
    """[(genre, nombre)] dans l'ordre de GENRES_CONSTAT."""
    compte = Counter(c.genre for c in constats)
    return [(g, compte.get(g, 0)) for g in GENRES_CONSTAT]


def par_classe(constats):
    """[(classe Trivy, nombre)], la plus chargée d'abord : `os-pkgs`,
    `lang-pkgs`, `config`, `secret`…"""
    return Counter(c.classe or "?" for c in constats).most_common()


def filtrer(constats, niveau_min="", paquet="", ident="", genre=""):
    """Les constats qui passent tous les filtres non vides, sans égard à la
    casse : `niveau_min` (critical à low) atteint ou dépassé — un palier
    inconnu ne l'atteint jamais —, `paquet` contenu dans le nom du paquet
    ou dans la cible, `ident` contenu dans l'identifiant, `genre` égal.
    Lève ValueError pour un palier ou un genre qui n'existe pas."""
    niveau_min = (niveau_min or "").strip().lower()
    paquet = (paquet or "").strip().lower()
    ident = (ident or "").strip().upper()
    genre = (genre or "").strip().lower()
    if niveau_min and niveau_min not in NIVEAUX[:-1]:
        raise ValueError(niveau_min)
    if genre and genre not in GENRES_CONSTAT:
        raise ValueError(genre)
    resultat = []
    for c in constats:
        if genre and c.genre != genre:
            continue
        if niveau_min and (
            c.niveau == "unknown" or rang(c.niveau) > rang(niveau_min)
        ):
            continue
        if paquet and not (
            paquet in c.paquet.lower() or paquet in c.cible.lower()
        ):
            continue
        if ident and ident not in c.ident.upper():
            continue
        resultat.append(c)
    return resultat


def cle_constat(c):
    """Ce qui fait l'identité d'un constat d'une analyse à l'autre.

    Une vulnérabilité d'un paquet du système se reconnaît sans sa cible,
    qui nomme la version de la distribution et change avec elle ; celle
    d'un paquet de langage garde la sienne, le fichier qui la déclare.
    Un secret ou une erreur de configuration se reconnaît à sa cible et à
    sa règle, pas à sa ligne, qui bouge à chaque modification du fichier.
    """
    if c.genre == VULNERABILITE:
        cible = "" if c.classe == "os-pkgs" else c.cible
        return (c.genre, c.classe, cible, c.paquet, c.version, c.ident)
    return (c.genre, c.cible, c.ident)


def comparer(ancien, nouveau):
    """{"apparus": [...], "resolus": [...]} de `ancien` à `nouveau`, deux
    listes triées de constats, un par clé de `cle_constat`."""

    def index(rapport):
        vus = {}
        for c in rapport.constats:
            vus.setdefault(cle_constat(c), c)
        return vus

    avant, apres = index(ancien), index(nouveau)
    return {
        "apparus": sorted(
            (c for k, c in apres.items() if k not in avant), key=_cle_tri
        ),
        "resolus": sorted(
            (c for k, c in avant.items() if k not in apres), key=_cle_tri
        ),
    }


def url_publique(ident, url=""):
    """La fiche d'un identifiant : `url` (le PrimaryURL de Trivy) s'il est
    donné, sinon NVD pour une CVE et GitHub pour un GHSA ; "" pour les
    autres, que seul le rapport sait relier à leur fiche."""
    if url:
        return url
    ident = (ident or "").strip()
    if ident.upper().startswith("CVE-"):
        return URL_NVD.format(ident.upper())
    if ident.upper().startswith("GHSA-"):
        return URL_GHSA.format(ident)
    return ""


def json_exploitable(chemin):
    """Le fichier porte-t-il un rapport JSON de Trivy (un dict) ?"""
    try:
        return isinstance(security_tools.lire_json(chemin), dict)
    except (OSError, ValueError):
        return False


def libelle_genre(genre):
    return {
        VULNERABILITE: t("Vulnerabilities:"),
        CONFIGURATION: t("Misconfigurations:"),
        SECRET: t("Secrets:"),
    }.get(genre, genre)


def _texte_partiel():
    return t(
        "Partial scan: Trivy ended with an error after writing its report;"
        " its messages were shown during the scan."
    )


def en_markdown(rapport):
    """Le rapport en Markdown : en-tête, comptes par genre et par palier,
    puis un tableau des constats, chacun lié à sa fiche quand elle est
    connue. Ni secret ni extrait : le rapport assaini n'en porte plus."""

    def cellule(texte):
        return str(texte or "").replace("|", "\\|").replace("\n", " ")

    constats = rapport.constats
    meta = rapport.meta
    lignes = [
        f"# Trivy — {rapport.nom}",
        "",
        f"- {t('Date:')} {meta.get('date', '')}",
        f"- {t('Scan type:')} {meta.get('genre', '')}",
        f"- {t('Target:')} {meta.get('cible', '')}",
        f"- {t('Trivy version:')} {meta.get('version', '')}",
    ]
    if meta.get("partiel"):
        lignes.append(f"- ⚠ {_texte_partiel()}")
    lignes += [f"- {libelle_genre(g)} {n}" for g, n in par_genre(constats)]
    lignes += ["", f"## {t('By severity')}", ""]
    lignes += [f"- {n}: {c}" for n, c in par_niveau(constats)]
    lignes += ["", f"## {t('Findings')} ({len(constats)})", ""]
    if not constats:
        lignes += [t("None."), ""]
        return "\n".join(lignes)
    lignes += [
        f"| {t('Severity')} | {t('Type')} | ID | {t('Target')} |"
        f" {t('Package')} | {t('Version')} | {t('Fixed in')} |"
        f" {t('Title')} |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for c in constats:
        url = url_publique(c.ident, c.url)
        ident = f"[{cellule(c.ident)}]({url})" if url else cellule(c.ident)
        cible = c.cible + (f":{c.ligne}" if c.ligne else "")
        lignes.append(
            f"| {c.niveau.upper()} | {c.genre} | {ident} | {cellule(cible)}"
            f" | {cellule(c.paquet)} | {cellule(c.version)}"
            f" | {cellule(c.correction)} | {cellule(c.titre)} |"
        )
    lignes.append("")
    return "\n".join(lignes)


# --- Tableau de bord -------------------------------------------------------


def resume_tableau_de_bord(base=None):
    """La ligne de Trivy au tableau de bord, lue dans la dernière analyse
    rangée sous `base`, quel que soit son genre ; une nomenclature seule
    n'est pas une analyse et n'y compte pas.

    ETAT_CRITIQUE dès qu'un constat est `critical` ou `high`, ou qu'un
    secret est trouvé ; ETAT_ATTENTION pour tout autre constat ou pour une
    analyse partielle ; ETAT_OK sinon. Ne lance rien, n'ouvre pas le réseau
    et ne lève jamais.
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
        meta = rapport.meta
        secrets = sum(1 for c in constats if c.genre == SECRET)
        if secrets or any(c.niveau in NIVEAUX_CRITIQUES for c in constats):
            etat = security_tools.ETAT_CRITIQUE
        elif constats or meta.get("partiel"):
            etat = security_tools.ETAT_ATTENTION
        else:
            etat = security_tools.ETAT_OK
        titre = f"{len(constats)} {t('finding(s)')}"
        graves = [f"{n} {c}" for n, c in par_niveau(constats) if c]
        if graves:
            titre += f" — {', '.join(graves)}"
        details = []
        if meta.get("cible"):
            details.append(
                f"{t('Target:')} {meta['cible']} ({meta.get('genre', '?')})"
            )
        if meta.get("partiel"):
            details.append(f"⚠ {_texte_partiel()}")
        details += [f"{libelle_genre(g)} {n}" for g, n in par_genre(constats)]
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


class TrivyMenuMixin(security_tools.SecurityToolMixin):
    """TODO › Execute › Security › Trivy."""

    def prompt_execute_trivy(self):
        print(t("Trivy - Docker images and container files"))
        choices = [
            {"section": t("Trivy: installation")},
            {"prompt_description": t("Status of Trivy and its reports")},
            {"prompt_description": t("Install or update Trivy")},
            {"section": t("Trivy: scan")},
            {"prompt_description": t("Scan a local container image")},
            {"prompt_description": t("Scan the ERPLibre Docker files")},
            {"prompt_description": t("Scan a folder (trivy fs)")},
            {"prompt_description": t("SBOM of a local image (CycloneDX)")},
            {"section": t("Trivy: analysis")},
            {"prompt_description": t("Summary of a report")},
            {"prompt_description": t("Findings of a report")},
            {"prompt_description": t("Details of a finding")},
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
                self.execute_trivy_status()
            elif status == "2":
                self.execute_trivy_install()
            elif status == "3":
                self.execute_trivy_scan_image()
            elif status == "4":
                self.execute_trivy_scan_config()
            elif status == "5":
                self.execute_trivy_scan_fs()
            elif status == "6":
                self.execute_trivy_sbom()
            elif status == "7":
                self.execute_trivy_summary()
            elif status == "8":
                self.execute_trivy_list()
            elif status == "9":
                self.execute_trivy_details()
            elif status == "10":
                self.execute_trivy_compare()
            elif status == "11":
                self.execute_trivy_export()
            else:
                print(t("Command not found !"))

    # --- Installation ---

    def execute_trivy_status(self):
        chemin = security_tools.binaire(BINAIRE)
        if chemin:
            print(f"✅ {t('Trivy installed:')} {chemin}")
            infos = self._trivy_infos(chemin)
            self._trivy_afficher_infos(infos)
        else:
            print(f"⚠ {t('%s is not installed.') % 'Trivy'}")
        print(f"{t('Trivy cache:')} {dossier_cache()}")
        fiches = container_runtime.etats()
        for fiche in fiches:
            if fiche["binaire"]:
                acces = (
                    t("reachable")
                    if fiche["sans_sudo"]
                    else (
                        t("reachable with sudo")
                        if fiche["avec_sudo"]
                        else t("not reachable")
                    )
                )
                print(f"{fiche['moteur']}: {acces}")
        dossier = security_tools.dossier_rapports(OUTIL)
        rapports = security_tools.executions_connues(OUTIL, NOM_JSON)
        print(f"{t('Reports folder:')} {dossier}")
        print(f"{t('Scans kept:')} {len(rapports)}")
        for chemin_rapport in rapports[:5]:
            self._trivy_ligne_rapport(chemin_rapport)

    def execute_trivy_install(self):
        chemin = security_tools.binaire(BINAIRE)
        if not chemin:
            chemin = self._secu_installer(self._trivy_installation())
        elif vient_d_une_release(chemin) and security_tools.systeme_et_arch():
            self._trivy_afficher_infos(self._trivy_infos(chemin))
            chemin = self._secu_installer_release(
                INSTALLATION, security_tools.systeme_et_arch()
            )
        else:
            self._trivy_afficher_infos(self._trivy_infos(chemin))
            etapes = plan_mise_a_jour() if paquet_disponible() else []
            if not etapes:
                print(t("Update Trivy from where it was installed."))
                return
            todo_install.ask_and_install(
                self.execute,
                etapes,
                f"💬 {t('Update Trivy through the package manager? (y/N): ')}",
                self._is_yes,
            )
            chemin = security_tools.binaire(BINAIRE)
        if chemin:
            self._trivy_afficher_infos(self._trivy_infos(chemin))

    def _trivy_installation(self):
        """INSTALLATION quand le gestionnaire de paquets propose trivy,
        sinon INSTALLATION_SANS_PAQUET, qui mène à la release."""
        if paquet_disponible():
            return INSTALLATION
        print(t("The package manager offers no trivy package here."))
        return INSTALLATION_SANS_PAQUET

    def _trivy_assurer(self):
        """Le chemin de Trivy, installé au besoin ; None si refusé."""
        return security_tools.binaire(BINAIRE) or self._secu_installer(
            self._trivy_installation()
        )

    def _trivy_infos(self, chemin):
        _, texte = security_tools.sortie(commande_version(chemin))
        return lire_infos_version(texte)

    def _trivy_afficher_infos(self, infos):
        if infos["version"]:
            print(
                f"\t{t('Trivy version:')}"
                f" {'.'.join(map(str, infos['version']))}"
            )
        base = infos["base"]
        if not base:
            print(f"\t{t('Vulnerability database: not downloaded yet')}")
            return
        print(
            f"\t{t('Vulnerability database updated:')}"
            f" {base['mise_a_jour']:%Y-%m-%d %H:%M} UTC"
            f" — {t('next update:')} {base['prochaine']:%Y-%m-%d %H:%M} UTC"
        )

    # --- Réseau ---

    def _trivy_preparer_reseau(self, chemin, genre):
        """Annonce ce que l'analyse de `genre` télécharge et ce qu'elle
        n'envoie pas, puis rend les options de SAUTER_MISE_A_JOUR à ajouter
        ([] pour laisser Trivy rafraîchir ses bases), ou None si
        l'opérateur renonce.

        La base des vulnérabilités absente est annoncée avec sa taille et
        demande un accord ; périmée, elle laisse choisir entre son
        rafraîchissement et une analyse sur le cache. La base Java et le
        paquet de règles s'annoncent sans question : Trivy ne les tire que
        si l'analyse en a besoin, et les règles ont un repli embarqué.
        """
        print(
            t(
                "Trivy never sends the scanned files, images or results; TODO"
                " turns off its usage telemetry and version check"
                " (check.trivy.dev)."
            )
        )
        if genre in (GENRE_CONFIG, GENRE_IMAGE, GENRE_FS):
            print(
                t(
                    "The misconfiguration checks bundle is downloaded from"
                    " mirror.gcr.io; the checks embedded in Trivy are the"
                    " fallback."
                )
            )
        if genre == GENRE_CONFIG:
            return []
        infos = self._trivy_infos(chemin)
        if base_perimee(infos["java"]):
            print(
                t(
                    "The Java database (about 1 GB) is downloaded or"
                    " refreshed from mirror.gcr.io only when the scan meets"
                    " Java archives (JAR, WAR)."
                )
            )
        if genre == GENRE_SBOM:
            return []
        print(
            t(
                "Java packages missing from the Trivy index are not looked"
                " up on Maven Central (--offline-scan)."
            )
        )
        base = infos["base"]
        if not base:
            print(
                t(
                    "First scan: Trivy downloads its vulnerability database"
                    " (over 100 MB compressed) from mirror.gcr.io, or ghcr.io"
                    " as a fallback, into %s."
                )
                % dossier_cache()
            )
            if not self._is_yes_default_yes(
                input(f"💬 {t('Continue? (Y/n): ')}")
            ):
                print(t("Nothing to do."))
                return None
            return []
        self._trivy_afficher_infos(infos)
        if not base_perimee(base):
            return []
        print(
            t(
                "The vulnerability database is out of date: Trivy downloads"
                " the update from mirror.gcr.io before scanning."
            )
        )
        if self._is_yes_default_yes(
            input(f"💬 {t('Update the vulnerability database? (Y/n): ')}")
        ):
            return []
        print(t("The scan uses the cached database."))
        return options_sans_mise_a_jour(infos)

    # --- Analyse ---

    def execute_trivy_scan_image(self):
        chemin = self._trivy_assurer()
        if not chemin:
            return
        choix = self._trivy_choisir_image()
        if not choix:
            return
        fiche, image = choix
        options = self._trivy_preparer_reseau(chemin, GENRE_IMAGE)
        if options is None:
            return
        reference = nom_image(image)
        meta = {"genre": GENRE_IMAGE, "cible": reference}
        self._trivy_scan_par_image(
            fiche,
            image,
            meta,
            lambda image=None, archive=None, docker_host=None: commande_image(
                chemin,
                image=image,
                archive=archive,
                docker_host=docker_host,
                sauter=options,
            ),
            NOM_JSON,
        )

    def execute_trivy_sbom(self):
        chemin = self._trivy_assurer()
        if not chemin:
            return
        choix = self._trivy_choisir_image()
        if not choix:
            return
        fiche, image = choix
        if self._trivy_preparer_reseau(chemin, GENRE_SBOM) is None:
            return
        meta = {"genre": GENRE_SBOM, "cible": nom_image(image)}
        self._trivy_scan_par_image(
            fiche,
            image,
            meta,
            lambda image=None, archive=None, docker_host=None: commande_sbom(
                chemin, image=image, archive=archive, docker_host=docker_host
            ),
            NOM_SBOM,
        )

    def execute_trivy_scan_config(self):
        chemin = self._trivy_assurer()
        if not chemin:
            return
        base = security_tools.racine()
        dossier_docker = os.path.join(base, DOSSIER_DOCKER)
        if not os.path.isdir(dossier_docker):
            print(f"❌ {t('Path not found:')} {dossier_docker}")
            return
        options = self._trivy_preparer_reseau(chemin, GENRE_CONFIG)
        if options is None:
            return
        commande = commande_config(chemin, dossier_docker, sauter=options)
        meta = {"genre": GENRE_CONFIG, "cible": DOSSIER_DOCKER}
        self._trivy_executer(commande, meta, f"config_{DOSSIER_DOCKER}")
        composes = fichiers_compose(base)
        if not composes:
            return
        print(
            "\n"
            + t(
                "Trivy has no check for compose files; the images they"
                " name are scanned with « %s »:"
            )
            % t("Scan a local container image")
        )
        for fichier, image in images_compose(composes):
            print(f"\t{image}  ({os.path.relpath(fichier, base)})")

    def execute_trivy_scan_fs(self):
        chemin = self._trivy_assurer()
        if not chemin:
            return
        reponse = input(f"💬 {t('Folder or file to scan: ')}").strip()
        if not reponse:
            print(t("Nothing to do."))
            return
        try:
            cible = valider_chemin(reponse)
        except ValueError as erreur:
            print(f"❌ {t('Path not found:')} {erreur}")
            return
        options = self._trivy_preparer_reseau(chemin, GENRE_FS)
        if options is None:
            return
        commande = commande_fs(chemin, cible, sauter=options)
        meta = {"genre": GENRE_FS, "cible": cible}
        self._trivy_executer(
            commande, meta, f"fs_{os.path.basename(cible) or 'racine'}"
        )

    def _trivy_scan_par_image(self, fiche, image, meta, fabrique, nom):
        """Lance `fabrique(...)` sur l'image, directement dans le démon
        Docker ou par une archive `save` rangée dans le dossier de
        l'exécution et effacée après ; `nom` est le fichier produit."""
        reference = nom_image(image)
        try:
            dossier = security_tools.creer_dossier(
                OUTIL, f"{meta['genre']}_{reference}"
            )
        except OSError as erreur:
            print(f"❌ {t('Cannot create the reports folder:')} {erreur}")
            return
        archive = None
        try:
            if lecture_directe(fiche):
                commande = fabrique(
                    image=reference, docker_host=fiche.get("docker_host")
                )
            else:
                archive = os.path.join(dossier, NOM_ARCHIVE)
                export = container_runtime.commande(fiche, ["save", reference])
                print(
                    t(
                        "The image (%s) is first exported to a temporary"
                        " archive, deleted after the scan."
                    )
                    % (image.get("taille") or "?")
                )
                security_tools.afficher_commande(export)
                print(f"\t> {archive}")
                if self._trivy_lancer_vers(export, archive):
                    print(f"❌ {t('The image export failed.')}")
                    shutil.rmtree(dossier, ignore_errors=True)
                    return
                commande = fabrique(archive=archive)
        except ValueError as erreur:
            print(f"❌ {t('Image name not usable:')} {erreur}")
            shutil.rmtree(dossier, ignore_errors=True)
            return
        try:
            self._trivy_executer(commande, meta, dossier=dossier, nom=nom)
        finally:
            if archive and os.path.lexists(archive):
                os.unlink(archive)

    def _trivy_executer(
        self, commande, meta, suffixe="", dossier=None, nom=NOM_JSON
    ):
        """Lance `commande`, sa sortie vers le dossier de l'exécution (créé
        ici sans `dossier`), assainit le JSON, écrit les métadonnées et
        affiche le résumé. Rend le dossier gardé, ou None ; un échec ne
        laisse aucun dossier.

        Pour une analyse (`nom` vaut NOM_JSON), Trivy écrit dans NOM_BRUT,
        effacé dans tous les cas : seul le JSON assaini prend le nom que
        relisent le menu et le tableau de bord. Une nomenclature s'écrit
        directement sous `nom`."""
        if dossier is None:
            try:
                dossier = security_tools.creer_dossier(OUTIL, suffixe)
            except OSError as erreur:
                print(f"❌ {t('Cannot create the reports folder:')} {erreur}")
                return None
        sortie_fichier = os.path.join(dossier, nom)
        analyse = nom == NOM_JSON
        brut = os.path.join(dossier, NOM_BRUT) if analyse else sortie_fichier
        security_tools.afficher_commande(commande)
        print(f"\t> {brut}")
        try:
            return self._trivy_ranger(
                commande, meta, dossier, brut, sortie_fichier
            )
        finally:
            if analyse and os.path.lexists(brut):
                os.unlink(brut)

    def _trivy_ranger(self, commande, meta, dossier, brut, sortie_fichier):
        """Le corps de `_trivy_executer`, de l'exécution au résumé."""
        analyse = brut != sortie_fichier
        code = self._trivy_lancer_vers(commande, brut)
        security_tools.proteger(brut)
        lisible = json_exploitable(brut)
        partiel = False
        if code not in (0, CODE_CONSTATS) or not lisible:
            if lisible and analyse:
                partiel = True
                print(f"⚠ {_texte_partiel()}")
            else:
                print(f"❌ {t('Trivy failed, exit code')}: {code}")
                shutil.rmtree(dossier, ignore_errors=True)
                return None
        meta = dict(meta)
        meta.update(
            {
                "date": datetime.datetime.now().isoformat(timespec="seconds"),
                "version": self._trivy_version_texte(commande),
                "code": code,
                "partiel": partiel,
                "commande": commande,
            }
        )
        try:
            if analyse:
                donnees = security_tools.lire_json(brut)
                security_tools.ecrire_prive(
                    sortie_fichier, json.dumps(assainir(donnees), indent=1)
                )
            security_tools.ecrire_prive(
                os.path.join(dossier, NOM_META), json.dumps(meta, indent=2)
            )
            rapport = Rapport.lire(dossier) if analyse else None
        except (OSError, ValueError) as erreur:
            print(f"❌ {t('Report not readable:')} {erreur}")
            shutil.rmtree(dossier, ignore_errors=True)
            return None
        if rapport is None:
            print(f"\n✅ {t('SBOM written:')} {sortie_fichier}")
            return dossier
        print(f"\n✅ {t('Scan kept in:')} {dossier}")
        self._trivy_resume(rapport)
        return dossier

    def _trivy_version_texte(self, commande):
        """La version du binaire de `commande`, en « X.Y.Z », ou ""."""
        binaire = next(
            (c for c in commande if os.path.basename(c) == BINAIRE), BINAIRE
        )
        version = self._trivy_infos(binaire)["version"]
        return ".".join(map(str, version)) if version else ""

    def _trivy_choisir_image(self):
        """(fiche du moteur, image) choisie dans la liste du moteur local,
        ou None. Docker sans sudo d'abord, comme `container_runtime`."""
        fiches = container_runtime.etats()
        moteur = container_runtime.moteur_par_defaut(fiches)
        if not moteur:
            print(f"⚠ {t('No container engine answers (docker, podman).')}")
            return None
        fiche = next(f for f in fiches if f["moteur"] == moteur)
        if not fiche["sans_sudo"]:
            print(t("%s answers only through sudo.") % moteur)
        images = [
            i
            for i in container_runtime.lister_images(fiche)
            if i.get("id") or i.get("depot")
        ]
        if not images:
            print(t("No local image."))
            return None
        print(f"{t('Images of')} {moteur}:")
        for numero, image in enumerate(images, 1):
            print(
                f"\t{numero}: {nom_image(image)}"
                f" ({image.get('taille', '')}, {image.get('age', '')})"
            )
        index = self._secu_choisir(images, t("Image number (default: %s): "))
        if index is None:
            return None
        try:
            valider_image(nom_image(images[index]))
        except ValueError as erreur:
            print(f"❌ {t('Image name not usable:')} {erreur}")
            return None
        return fiche, images[index]

    def execute_trivy_summary(self):
        rapport = self._trivy_choisir_rapport()
        if rapport:
            self._trivy_resume(rapport)

    def execute_trivy_list(self):
        rapport = self._trivy_choisir_rapport()
        if not rapport:
            return
        genre = input(
            f"💬 {t('Type: vulnerability, misconfiguration, secret (Enter: all): ')}"
        )
        niveau_min = input(
            f"💬 {t('Minimum severity: critical, high, medium, low (Enter: all): ')}"
        )
        paquet = input(f"💬 {t('Package or target contains (Enter: all): ')}")
        ident = input(f"💬 {t('ID contains (Enter: all): ')}")
        try:
            constats = filtrer(
                rapport.constats,
                niveau_min=niveau_min,
                paquet=paquet,
                ident=ident,
                genre=genre,
            )
        except ValueError as erreur:
            print(f"{t('Error, cannot understand value')} '{erreur}'")
            return
        if not constats:
            print(t("No finding matches."))
            return
        for c in constats:
            self._trivy_afficher_constat(c)
        print(
            "\n"
            + t(
                "%s finding(s); entry « Details of a finding » shows the full"
                " record of one of them."
            )
            % len(constats)
        )

    def execute_trivy_details(self):
        rapport = self._trivy_choisir_rapport()
        if not rapport:
            return
        ident = input(f"💬 {t('Finding ID (CVE-…, GHSA-…, DS…): ')}").strip()
        if not ident:
            return
        trouvees = rapport.entrees(ident)
        if not trouvees:
            print(t("This ID does not appear in this report."))
            url = url_publique(ident)
            if url:
                print(f"{t('Public record:')} {url}")
            return
        for resultat, genre, entree in trouvees:
            self._trivy_afficher_entree(resultat, genre, entree)

    def execute_trivy_compare(self):
        if len(security_tools.executions_connues(OUTIL, NOM_JSON)) < 2:
            print(t("Two scans are needed to compare."))
            return
        print(t("Older scan:"))
        ancien = self._trivy_choisir_rapport(defaut=1)
        if not ancien:
            return
        print(t("Newer scan:"))
        nouveau = self._trivy_choisir_rapport(defaut=0)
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
            (t("New findings"), ecart["apparus"], "+"),
            (t("Resolved findings"), ecart["resolus"], "-"),
        ):
            print(f"\n── {titre} ({len(constats)}) ──")
            for c in constats:
                quoi = f"{c.paquet} {c.version}".strip() or c.cible
                print(
                    f" {signe} [{c.niveau.upper()}] {c.ident} — {quoi}"
                    + (f" — {c.titre}" if c.titre else "")
                )

    def execute_trivy_export(self):
        rapport = self._trivy_choisir_rapport()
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

    def _trivy_lancer_vers(self, commande, chemin):
        """Lance `commande` au terminal, sa sortie standard dans `chemin`
        créé en 0600 par ce compte ; l'erreur standard, où Trivy et le
        moteur disent leur progression, reste à l'écran. Rend le code de
        sortie, 127 si la commande ne se lance pas."""
        from script.todo import todo_journal

        try:
            drapeaux = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
            drapeaux |= getattr(os, "O_NOFOLLOW", 0)
            descripteur = os.open(chemin, drapeaux, 0o600)
            with os.fdopen(descripteur, "wb") as fichier:
                return todo_journal.lancer_au_terminal(
                    commande, stdout=fichier
                ).returncode
        except (OSError, subprocess.SubprocessError) as erreur:
            print(f"❌ {erreur}")
            return 127

    def _trivy_choisir_rapport(self, defaut=0):
        """Le rapport choisi parmi les analyses gardées, ou None."""
        rapports = security_tools.executions_connues(OUTIL, NOM_JSON)
        if not rapports:
            print(
                t("No scan yet: run « %s » first.")
                % t("Scan a local container image")
            )
            return None
        for i, chemin in enumerate(rapports, 1):
            self._trivy_ligne_rapport(chemin, numero=i)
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

    def _trivy_ligne_rapport(self, chemin, numero=None):
        tete = f"\t{numero}: " if numero else "\t"
        try:
            rapport = Rapport.lire(chemin)
        except (OSError, ValueError):
            print(f"{tete}{os.path.basename(chemin)} — {t('unreadable')}")
            return
        constats = rapport.constats
        graves = sum(1 for c in constats if c.niveau in NIVEAUX_CRITIQUES)
        print(
            f"{tete}{rapport.nom} — {len(constats)} {t('finding(s)')},"
            f" {graves} critical/high"
        )

    def _trivy_resume(self, rapport):
        constats = rapport.constats
        meta = rapport.meta
        print(f"\n── {t('Trivy report')} {rapport.nom} ──")
        if meta:
            print(f"{t('Date:')} {meta.get('date', '')}")
            print(f"{t('Scan type:')} {meta.get('genre', '')}")
            print(f"{t('Target:')} {meta.get('cible', '')}")
            print(f"{t('Trivy version:')} {meta.get('version', '')}")
        if meta.get("partiel"):
            print(f"⚠ {_texte_partiel()}")
        metadonnees = rapport.donnees.get("Metadata")
        systeme = (
            metadonnees.get("OS") if isinstance(metadonnees, dict) else None
        )
        systeme = systeme if isinstance(systeme, dict) else {}
        if systeme.get("Family"):
            print(
                f"{t('Operating system:')} {systeme.get('Family')}"
                f" {systeme.get('Name', '')}"
                + (" (EOSL)" if systeme.get("EOSL") else "")
            )
        print(f"{t('Targets scanned:')} {len(rapport.cibles)}")
        print(f"{t('Packages:')} {rapport.paquets}")
        for genre, nombre in par_genre(constats):
            paliers = ", ".join(
                f"{n} {c}" for n, c in par_niveau(constats, genre) if c
            )
            print(
                f"{libelle_genre(genre)} {nombre}"
                + (f" ({paliers})" if paliers else "")
            )
        if not constats:
            return
        print(f"{t('By severity')}:")
        print("\t" + ", ".join(f"{n} {c}" for n, c in par_niveau(constats)))
        print(f"{t('By class:')}")
        print("\t" + ", ".join(f"{n} {c}" for n, c in par_classe(constats)))
        for c in constats:
            if c.niveau in NIVEAUX_CRITIQUES or c.genre == SECRET:
                quoi = f"{c.paquet} {c.version}".strip() or c.cible
                print(f"\t⚠ [{c.niveau.upper()}] {c.ident} — {quoi}")

    def _trivy_afficher_constat(self, c):
        icone = "⚠" if c.niveau in NIVEAUX_CRITIQUES else "•"
        print(f"\n{icone} [{c.niveau.upper()}] {c.genre} {c.ident}")
        if c.titre:
            print(f"\t{c.titre}")
        if c.paquet:
            print(f"\t{t('Package')}: {c.paquet} {c.version}")
            if c.correction:
                print(f"\t{t('Fixed in:')} {c.correction}")
            else:
                print(f"\t{t('No fixed version published.')}")
        cible = c.cible + (f":{c.ligne}" if c.ligne else "")
        print(f"\t{t('Target:')} {cible}")

    def _trivy_afficher_entree(self, resultat, genre, entree):
        """Le détail d'une entrée du JSON assaini : rien n'y dérive plus
        d'un secret, tout peut s'afficher."""
        ident = (
            entree.get("VulnerabilityID")
            or entree.get("ID")
            or entree.get("RuleID")
            or ""
        )
        palier = niveau(entree.get("Severity")).upper()
        print(f"\n── {ident} — {genre} [{palier}] ──")
        print(f"{t('Target:')} {resultat.get('Target', '')}")
        for cle, libelle in (
            ("PkgName", t("Package")),
            ("InstalledVersion", t("Version")),
            ("FixedVersion", t("Fixed in")),
            ("Status", t("Status")),
            ("Title", t("Title")),
            ("Category", t("Category")),
            ("Message", t("Message")),
            ("Resolution", t("Resolution")),
            ("PublishedDate", t("Published:").rstrip(":")),
        ):
            if entree.get(cle):
                print(f"{libelle}: {entree[cle]}")
        ligne = _ligne(entree)
        if ligne:
            print(f"{t('Line')}: {ligne}")
        cvss = entree.get("CVSS")
        cvss = cvss if isinstance(cvss, dict) else {}
        for source, valeurs in sorted(cvss.items()):
            if isinstance(valeurs, dict):
                score = valeurs.get("V3Score") or valeurs.get("V2Score")
                vecteur = valeurs.get("V3Vector") or valeurs.get("V2Vector")
                print(f"CVSS ({source}): {score or ''} {vecteur or ''}")
        if entree.get("Description"):
            print(f"\n{str(entree['Description']).strip()}\n")
        references = entree.get("References")
        references = references if isinstance(references, list) else []
        for url in [r for r in references if r][:10]:
            print(f"\t{url}")
        url = url_publique(ident, entree.get("PrimaryURL", ""))
        if url:
            print(f"{t('Public record:')} {url}")
