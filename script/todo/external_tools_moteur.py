#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le moteur des fiches d'outils externes : chemins, commandes, contexte.

Ce fichier ne pose aucune question. Pour chaque type de mode d'une fiche
(external_tools_spec), il dit où l'installation vit, si elle est là, quelle
commande l'installe et quelle commande lance l'outil. Le menu générique
(external_tools_generique.py) affiche ces commandes, demande, puis lance.

Chaque installation locale vit dans private/external_tools/<clé>/ :

- bin/ : un binaire statique, vérifié contre la somme sha256 de la fiche,
  avec bin/.version qui dit la version posée ;
- venv/ : l'environnement virtuel Python ;
- npm/ : le projet npm isolé ;
- src/ : le clone git ;
- gems/ : le GEM_HOME privé.

Le navigateur est le Chromium de la distribution, jamais Chrome ni « Chrome
for Testing » : npm s'installe avec PUPPETEER_SKIP_DOWNLOAD, et l'outil
reçoit le chemin du Chromium par CHROME_PATH et PUPPETEER_EXECUTABLE_PATH.
"""

import hashlib
import ipaddress
import json
import os
import platform
import re
import shutil
import socket
import sys
import tarfile
import urllib.request
import zipfile

from script.todo import container_runtime
from script.todo import external_tools as et
from script.todo.external_tools_spec import (
    TYPES_CONTENEUR,
    TYPES_LOCAUX,
    Contexte,
    etiquette_locale,
)
from script.todo.todo_i18n import get_lang

# Les variables qui empêchent npm de tirer un navigateur (voir
# external_tools.SANS_TELECHARGEMENT_NAVIGATEUR).
SANS_TELECHARGEMENT_NAVIGATEUR = et.SANS_TELECHARGEMENT_NAVIGATEUR

# Les noms du Chromium de la distribution, dans l'ordre de recherche.
NOMS_CHROMIUM = ("chromium", "chromium-browser")
# Les marques d'un navigateur refusé, cherchées dans le chemin et dans son
# chemin réel : Google Chrome (/opt/google/), Chrome for Testing sous ses
# noms et là où Puppeteer et Playwright le posent (un cache de l'utilisateur,
# « chrome-linux64/ », « chrome-headless-shell »). Le Chromium d'une
# distribution ne vit jamais dans un cache de l'utilisateur.
_REFUSES = re.compile(
    r"google-chrome|chrome-for-testing|chrome-headless-shell|/opt/google/"
    r"|/puppeteer/|/ms-playwright/|chrome-linux64/|/\.cache/",
    re.I,
)

# Les interprètes Python cherchés, du plus récent au plus ancien.
PYTHONS = tuple(f"python3.{n}" for n in range(15, 8, -1)) + ("python3",)

# Le montage des scénarios, vu de l'intérieur du conteneur.
MONTAGE_SCENARIOS = "/scenarios"
# L'extension d'une cible « fichier » que garde sa copie : une extension
# simple (« .gz », « .log ») ; toute autre est omise.
_EXTENSION_ENTREE = re.compile(r"^\.[A-Za-z0-9]{1,8}$")


# ----------------------------------------------------------------------
# Les fiches


def outil(cle):
    """La fiche de l'outil `cle` ; KeyError si elle manque."""
    return et.registre()[cle]


def mode_par_nom(fiche, nom):
    """Le mode de la fiche nommé `nom`, ou None."""
    for mode in fiche.modes:
        if mode.nom == nom:
            return mode
    return None


def modes_locaux(fiche):
    """Les noms des modes dont l'installation vit dans le dossier privé."""
    return tuple(m.nom for m in fiche.modes if m.TYPE in TYPES_LOCAUX)


def en_conteneur(mode):
    """Le mode tourne-t-il dans un conteneur ?"""
    return mode.TYPE in TYPES_CONTENEUR


def image_du_mode(fiche, mode):
    """L'image que lance un mode conteneur, ou None."""
    if mode.TYPE == "conteneur":
        return mode.image
    if mode.TYPE == "image_locale":
        return etiquette_locale(fiche.cle, mode)
    return None


# ----------------------------------------------------------------------
# Les dossiers des installations locales


def dossier(cle, sous, racine=et.RACINE):
    """Un sous-dossier du dossier privé de l'outil."""
    return os.path.join(et.chemin_prive(cle, racine), sous)


def dossier_mode(cle, mode, racine=et.RACINE):
    """Le dossier où vit l'installation locale du mode, ou None."""
    sous = {
        "binaire": "bin",
        "venv": "venv",
        "npm": "npm",
        "git": "src",
        "gem": "gems",
    }.get(mode.TYPE)
    if mode.TYPE == "perso":
        return et.chemin_prive(cle, racine)
    return dossier(cle, sous, racine) if sous else None


def executable(cle, mode, racine=et.RACINE):
    """Le chemin du programme installé par le mode, s'il existe ; None.

    Un paquet se cherche dans le PATH ; un mode conteneur n'en a pas.
    """
    if mode.TYPE == "paquet":
        for nom in mode.binaires:
            chemin = shutil.which(nom)
            if chemin:
                return chemin
        return None
    base = dossier_mode(cle, mode, racine)
    if mode.TYPE == "binaire":
        chemin = os.path.join(base, mode.executable)
        if version_binaire_posee(cle, racine) != mode.version:
            return None
    elif mode.TYPE == "venv":
        chemin = os.path.join(base, "bin", mode.executable)
    elif mode.TYPE == "npm":
        chemin = os.path.join(base, "node_modules", ".bin", mode.executable)
    elif mode.TYPE == "git":
        chemin = os.path.join(base, mode.executable)
    elif mode.TYPE == "gem":
        chemin = os.path.join(base, "bin", mode.executable)
    elif mode.TYPE == "perso":
        return mode.executable(base)
    else:
        return None
    return chemin if os.path.exists(chemin) else None


def _gabarit(texte, cle, mode, racine):
    """`texte` où « {dossier} » et « {prive} » prennent leur valeur."""
    return texte.replace(
        "{dossier}", dossier_mode(cle, mode, racine) or ""
    ).replace("{prive}", et.chemin_prive(cle, racine))


def environnement_mode(cle, mode, racine=et.RACINE):
    """Les variables à poser pour installer ou lancer le mode."""
    env = {}
    if mode.TYPE == "venv":
        base = dossier_mode(cle, mode, racine)
        env["VIRTUAL_ENV"] = base
        env["PATH"] = (
            os.path.join(base, "bin") + os.pathsep + os.environ.get("PATH", "")
        )
    elif mode.TYPE == "gem":
        base = dossier_mode(cle, mode, racine)
        env["GEM_HOME"] = base
        env["GEM_PATH"] = base
    elif mode.TYPE == "git":
        env.update(
            {
                nom: _gabarit(valeur, cle, mode, racine)
                for nom, valeur in mode.environnement.items()
            }
        )
    if mode.TYPE in ("npm", "git"):
        env.update(SANS_TELECHARGEMENT_NAVIGATEUR)
    return env


# ----------------------------------------------------------------------
# Paquet


def paquets_mode(mode, famille):
    """(paquets, inconnus) du mode pour `famille` ; None si la fiche dit
    que la famille ne l'empaquette pas.

    Les noms logiques résolus sont ceux de `commun` suivis de ceux que
    `par_famille[famille]` ajoute : un paquet propre à une seule famille se
    déclare là seulement.
    """
    from script.todo import todo_install

    if famille in mode.par_famille and mode.par_famille[famille] is None:
        return None
    par_famille = {f: v for f, v in mode.par_famille.items() if v is not None}
    logiques = list(mode.commun)
    logiques += [n for n in par_famille.get(famille, {}) if n not in logiques]
    return todo_install.resolve(
        logiques,
        commun=mode.commun,
        par_famille=par_famille,
        famille=famille,
    )


# ----------------------------------------------------------------------
# Binaire


def arch_binaire(mode, machine=None):
    """Le nom d'architecture de la publication pour cette machine, ou None."""
    machine = (machine or platform.machine()).lower()
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    return mode.archs.get(machine)


def url_binaire(mode, arch):
    """L'URL de l'archive pour `arch`."""
    return mode.url.format(v=mode.version, arch=arch)


def membre_binaire(mode, arch):
    """Le chemin du binaire dans l'archive pour `arch`, ou None."""
    if mode.membre is None:
        return None
    return mode.membre.format(v=mode.version, arch=arch)


def version_binaire_posee(cle, racine=et.RACINE):
    """La version écrite dans bin/.version, ou None."""
    try:
        with open(
            os.path.join(dossier(cle, "bin", racine), ".version"),
            encoding="utf-8",
        ) as fichier:
            return fichier.read().strip() or None
    except OSError:
        return None


def somme_sha256(chemin):
    """La somme sha256 hexadécimale du fichier."""
    calcul = hashlib.sha256()
    with open(chemin, "rb") as fichier:
        for bloc in iter(lambda: fichier.read(1 << 20), b""):
            calcul.update(bloc)
    return calcul.hexdigest()


def telecharger(url, destination, delai=120):
    """Écrit le contenu de `url` dans `destination` ; rend son chemin.

    Lève OSError (urllib.error.URLError en est une) si rien ne vient. Les
    mandataires de l'environnement s'appliquent : la source est publique.
    """
    temporaire = destination + ".part"
    with urllib.request.urlopen(url, timeout=delai) as reponse:
        with open(temporaire, "wb") as fichier:
            shutil.copyfileobj(reponse, fichier, 1 << 20)
    os.replace(temporaire, destination)
    return destination


def _lire_membre(archive, membre):
    """Les octets de `membre` dans l'archive ; KeyError s'il manque.

    Seul ce membre est lu, par son nom exact : rien d'autre ne s'écrit sur
    disque, ce qui ferme la porte aux chemins « ../ » d'une archive.
    """
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as paquet:
            return paquet.read(membre)
    with tarfile.open(archive) as paquet:
        info = paquet.getmember(membre)
        if not info.isfile():
            raise KeyError(membre)
        lu = paquet.extractfile(info)
        if lu is None:
            raise KeyError(membre)
        return lu.read()


def poser_binaire(archive, mode, arch, destination):
    """Pose le binaire de l'archive vérifiée en `destination`, 0755.

    Sans `membre`, l'archive EST le binaire. L'écriture passe par un
    fichier voisin puis un renommage.
    """
    membre = membre_binaire(mode, arch)
    if membre is None:
        with open(archive, "rb") as fichier:
            octets = fichier.read()
    else:
        octets = _lire_membre(archive, membre)
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    temporaire = destination + ".tmp"
    with open(temporaire, "wb") as fichier:
        fichier.write(octets)
    os.chmod(temporaire, 0o755)
    os.replace(temporaire, destination)
    return destination


def noter_version_binaire(cle, version, racine=et.RACINE):
    """Écrit bin/.version : la version posée, qu'executable() compare."""
    with open(
        os.path.join(dossier(cle, "bin", racine), ".version"),
        "w",
        encoding="utf-8",
    ) as fichier:
        fichier.write(f"{version}\n")


# ----------------------------------------------------------------------
# Python


def lire_version(sortie, motif=r"(\d+)\.(\d+)(?:\.(\d+))?"):
    """Le premier numéro de version de `sortie` en tuple d'entiers ; None.

    Les séquences de couleur ANSI sont retirées d'abord. Un groupe absent
    du motif ne compte pas.
    """
    sortie = re.sub(r"\x1b\[[0-9;]*m", "", sortie or "")
    trouve = re.search(motif, sortie)
    if not trouve:
        return None
    return tuple(int(g) for g in trouve.groups() if g is not None)


def interpretes_python(lanceur=container_runtime.lancer):
    """[(version, chemin)] des Python du PATH, du plus récent au plus vieux,
    sans doublon de chemin réel."""
    trouves, vus = [], set()
    for nom in PYTHONS:
        chemin = shutil.which(nom)
        if not chemin or os.path.realpath(chemin) in vus:
            continue
        vus.add(os.path.realpath(chemin))
        code, sortie = lanceur([chemin, "--version"])
        version = lire_version(sortie) if code == 0 else None
        if version:
            trouves.append((version, chemin))
    return sorted(trouves, reverse=True)


def dans_bornes(version, minimum, maximum=None):
    """`version` est-elle au moins `minimum` et, avec `maximum`, sous lui ?

    Les tuples se comparent sur la longueur de chaque borne : (3, 14, 2)
    est sous (3, 15), (24, 11, 0) atteint (24,). Sans version, False.
    """
    if not version:
        return False
    version = tuple(version)
    if minimum and version[: len(minimum)] < tuple(minimum):
        return False
    return not maximum or version[: len(maximum)] < tuple(maximum)


def python_mise(mode):
    """La version que mise doit fournir : majeure et mineure du minimum."""
    return "python@" + ".".join(map(str, mode.python_min[:2]))


def choix_python(mode, interpretes, uv=None, mise=None):
    """(« uv », chemin), (« python », chemin), (« mise », chemin) ou
    (None, meilleure version).

    uv l'emporte quand il est là : il trouve, ou tire sous le compte de
    l'utilisateur, un Python entre `python_min` et `python_max`. Sinon le
    Python le plus récent du PATH qui tient dans ces bornes. Sinon mise,
    qui pose python_mise(mode) sous le compte de l'utilisateur. Sinon
    (None, la meilleure version vue, ou None), que le menu dit.
    """
    if uv:
        return "uv", uv
    for version, chemin in interpretes:
        if dans_bornes(version, mode.python_min, mode.python_max):
            return "python", chemin
    if mise:
        return "mise", mise
    return None, interpretes[0][0] if interpretes else None


def contrainte_python(mode):
    """La contrainte de version que reçoit « uv venv --python »."""
    contrainte = ">=" + ".".join(map(str, mode.python_min))
    if mode.python_max:
        contrainte += ",<" + ".".join(map(str, mode.python_max))
    return contrainte


def commandes_venv(cle, mode, choix, chemin, racine=et.RACINE):
    """Les commandes qui créent le venv et y posent les exigences.

    uv reçoit « --allow-existing » : une réinstallation garde le venv en
    place au lieu d'échouer sur le dossier existant.
    """
    base = dossier_mode(cle, mode, racine)
    options = ["--only-binary=:all:"] if mode.binaires_seuls else []
    python = os.path.join(base, "bin", "python")
    if choix == "uv":
        return [
            [
                chemin,
                "venv",
                "--allow-existing",
                "--python",
                contrainte_python(mode),
                base,
            ],
            [chemin, "pip", "install", "--python", python]
            + options
            + list(mode.exigences),
        ]
    if choix == "mise":
        creation = [chemin, "exec", python_mise(mode), "--", "python3"]
    else:
        creation = [chemin]
    return [
        creation + ["-m", "venv", base],
        [
            python,
            "-m",
            "pip",
            "install",
            "--no-input",
            "--disable-pip-version-check",
        ]
        + options
        + list(mode.exigences),
    ]


# ----------------------------------------------------------------------
# Node


def mise_node(node_min):
    """La version que mise doit fournir : la majeure du minimum."""
    return f"node@{node_min[0]}"


def choix_node(node_min, version, npm_present, mise_present, node_max=None):
    """« systeme », « mise » ou None, d'après ce que la machine offre.

    Le Node du PATH sert s'il tient entre `node_min` et `node_max` (borne
    exclue) et que npm l'accompagne ; sinon mise, qui pose la majeure du
    minimum.
    """
    if dans_bornes(version, node_min, node_max) and npm_present:
        return "systeme"
    if mise_present:
        return "mise"
    return None


def node_au_lancement(mode, retenu, version, mise_present):
    """Le Node d'un lancement : « systeme », « mise » ou None.

    Le choix de l'installation se revérifie : un Node du PATH mis à jour
    depuis peut être sorti des bornes du mode. « mise » retenu reste ;
    « systeme » reste tant que le node du PATH tient dans les bornes, puis
    cède à mise s'il est là. None : aucun Node convenable, ce que
    l'appelant dit.
    """
    if retenu == "mise":
        return "mise"
    if dans_bornes(version, mode.node_min, mode.node_max):
        return "systeme"
    return "mise" if mise_present else None


def commande_npm(cle, mode, choix, racine=et.RACINE):
    """npm install du paquet épinglé dans le projet de l'outil."""
    return et.prefixe_node(choix, mise_node(mode.node_min)) + [
        "npm",
        "install",
        "--prefix",
        dossier_mode(cle, mode, racine),
        "--no-fund",
        "--no-audit",
        "--save-exact",
        f"{mode.paquet}@{mode.version}",
        *mode.supplements,
    ]


# ----------------------------------------------------------------------
# Git et Gem


def commandes_git(cle, mode, choix=None, racine=et.RACINE):
    """[(commande, répertoire)] : la mise du clone à la référence, puis les
    étapes du mode, lancées dans le clone.

    La référence se va chercher par « fetch --depth 1 origin <référence> »
    puis s'extrait détachée : le même chemin sert une étiquette, une
    branche et un commit complet, que « clone --branch » refuse. Sans clone,
    « git init » et « remote add » le précèdent ; un clone existant suit la
    fiche sans reclonage. Les étapes passent par le Node `choix` quand le
    mode en exige un.
    """
    base = dossier_mode(cle, mode, racine)
    commandes = []
    if not os.path.isdir(os.path.join(base, ".git")):
        commandes += [
            (["git", "init", "--quiet", base], None),
            (["git", "-C", base, "remote", "add", "origin", mode.depot], None),
        ]
    commandes += [
        (
            ["git", "-C", base, "fetch", "--depth", "1", "origin"]
            + [mode.reference],
            None,
        ),
        (["git", "-C", base, "checkout", "--detach", "FETCH_HEAD"], None),
    ]
    prefixe = (
        et.prefixe_node(choix or "systeme", mise_node(mode.node_min))
        if mode.node_min
        else []
    )
    for etape in mode.etapes:
        commandes.append(
            (prefixe + [_gabarit(a, cle, mode, racine) for a in etape], base)
        )
    return commandes


def commandes_gem(cle, mode, racine=et.RACINE):
    """« gem install » de chaque gem épinglée dans le GEM_HOME privé."""
    base = dossier_mode(cle, mode, racine)
    return [
        [
            "gem",
            "install",
            "--no-document",
            "--install-dir",
            base,
            "--bindir",
            os.path.join(base, "bin"),
            nom,
            "-v",
            str(version),
        ]
        for nom, version in mode.gems
    ]


# ----------------------------------------------------------------------
# Conteneurs


def commande_build(fiche_moteur, cle, mode, racine=et.RACINE):
    """La construction de l'image locale depuis conf/external_tools/<clé>/."""
    conf = et.chemin_conf(cle, racine)
    args = ["build", "-t", etiquette_locale(cle, mode)]
    for nom, valeur in mode.arguments_build.items():
        args += ["--build-arg", f"{nom}={valeur}"]
    args += ["-f", os.path.join(conf, "Dockerfile"), conf]
    return container_runtime.commande(fiche_moteur, args)


def commande_pull(fiche_moteur, image):
    """Le téléchargement d'une image."""
    return container_runtime.commande(fiche_moteur, ["pull", image])


def image_service_locale(fiche):
    """L'étiquette de l'image que le service construit ici, ou None."""
    service = fiche.service
    if not service or not service.image_locale:
        return None
    return etiquette_locale(fiche.cle, service.image_locale)


def images_service_a_tirer(fiche):
    """Les images publiées du service, sans celle qu'il construit ici."""
    locale = image_service_locale(fiche)
    return [i for i in fiche.service.images if i != locale]


# ----------------------------------------------------------------------
# Le réseau d'un conteneur

# Les options de « run » qui choisissent déjà le réseau du conteneur.
_OPTION_RESEAU = re.compile(r"^--(network|net)(=|$)")
OPTION_RESEAU_HOTE = "--network=host"


def cible_boucle_locale(cible):
    """La cible vise-t-elle cette machine par une adresse qui, dans un
    conteneur, désigne le conteneur lui-même ? La boucle locale
    (127.0.0.0/8, ::1, localhost) et l'adresse non spécifiée (0.0.0.0, ::),
    que Linux relie à la machine locale, y compris sous les écritures
    abrégées que la libc accepte (« 127.1 », « 0 »)."""
    hote = et.hote_canonique(cible)
    if not hote:
        return False
    if hote == "localhost" or hote.endswith(".localhost"):
        return True
    adresse = _adresse_ip(hote)
    return bool(adresse) and (adresse.is_loopback or adresse.is_unspecified)


def _adresse_ip(hote):
    """L'adresse IP que désigne `hote`, None pour un nom.

    Outre les formes canoniques, une écriture IPv4 abrégée ou non décimale
    (« 127.1 », « 0x7f.1 », « 2130706433 ») se lit comme inet_aton, que
    suivent les outils en C et curl.
    """
    try:
        return ipaddress.ip_address(hote)
    except ValueError:
        pass
    if not re.fullmatch(r"[0-9a-fx.]+", hote):
        return None
    try:
        return ipaddress.IPv4Address(socket.inet_aton(hote))
    except (OSError, ValueError):
        return None


def reseau_choisi(options):
    """Les options de « run » choisissent-elles déjà un réseau ?"""
    return any(_OPTION_RESEAU.match(str(o)) for o in options)


def reseau_hote_possible(fiche_moteur, systeme=None, environ=None):
    """« --network=host » met-il le conteneur sur le réseau de CETTE
    machine ? Vrai sous Linux avec Podman (avec ou sans privilège) ou
    Docker en root, joints par leur socket locale ; faux pour Docker sans
    privilège (le réseau de RootlessKit), hors Linux, et pour un moteur
    joint ailleurs : DOCKER_HOST ou CONTAINER_HOST qui n'est pas une socket
    unix, CONTAINER_CONNECTION, ou un contexte Docker autre que « default »
    (Docker Desktop tourne dans une machine virtuelle), où le réseau de
    l'hôte est celui d'une autre machine. `environ` : l'environnement du
    client, os.environ par défaut."""
    systeme = systeme or sys.platform
    environ = os.environ if environ is None else environ
    if not fiche_moteur or not systeme.startswith("linux"):
        return False
    if fiche_moteur.get("moteur") == "podman":
        return _socket_locale(
            environ.get("CONTAINER_HOST")
        ) and not environ.get("CONTAINER_CONNECTION")
    if fiche_moteur.get("moteur") == "docker":
        return (
            not fiche_moteur.get("rootless")
            and not fiche_moteur.get("docker_host")
            and _socket_locale(environ.get("DOCKER_HOST"))
            and contexte_docker(environ) in ("", "default")
        )
    return False


def _socket_locale(adresse):
    """Une adresse de moteur absente, ou une socket unix de cette
    machine ?"""
    return not adresse or adresse.startswith("unix://")


def contexte_docker(environ=None):
    """Le contexte Docker actif : DOCKER_CONTEXT, sinon le
    « currentContext » du config.json du client (DOCKER_CONFIG, sinon
    ~/.docker) ; « » quand rien n'en choisit, ou que le fichier est
    illisible."""
    environ = os.environ if environ is None else environ
    if environ.get("DOCKER_CONTEXT"):
        return environ["DOCKER_CONTEXT"]
    dossier = environ.get("DOCKER_CONFIG") or os.path.join(
        environ.get("HOME") or os.path.expanduser("~"), ".docker"
    )
    try:
        with open(os.path.join(dossier, "config.json"), encoding="utf-8") as f:
            contexte = json.load(f).get("currentContext")
    except (OSError, ValueError, AttributeError):
        return ""
    return contexte if isinstance(contexte, str) else ""


# ----------------------------------------------------------------------
# Le navigateur


def navigateur_refuse(chemin):
    """Le chemin désigne-t-il Google Chrome ou Chrome for Testing ?

    Le lien est suivi : un « chromium » qui pointe vers Chrome, ou vers le
    Chrome for Testing d'un cache Puppeteer ou Playwright, est refusé.
    """
    if not chemin:
        return False
    return bool(
        _REFUSES.search(chemin) or _REFUSES.search(os.path.realpath(chemin))
    )


def est_snap(chemin):
    """Le Chromium est-il celui du snap (Ubuntu) ?

    Le paquet deb d'Ubuntu n'est qu'un lanceur du snap, dont le
    confinement refuse les dossiers cachés et une partie de /tmp : un outil
    piloté y échoue souvent, d'où le conteneur en repli.
    """
    reel = os.path.realpath(chemin or "")
    if reel.startswith("/snap/") or "/snap/" in reel:
        return True
    try:
        with open(reel, "rb") as fichier:
            debut = fichier.read(4096)
    except OSError:
        return False
    return debut.startswith(b"#!") and b"/snap/" in debut


def chromium_distribution(which=shutil.which):
    """(chemin, snap) du Chromium de la distribution, ou (None, False).

    Seuls les noms de NOMS_CHROMIUM se cherchent, et un chemin refusé
    (navigateur_refuse) est sauté : jamais google-chrome.
    """
    for nom in NOMS_CHROMIUM:
        chemin = which(nom)
        if chemin and not navigateur_refuse(chemin):
            return chemin, est_snap(chemin)
    return None, False


def paquet_chromium(distribution):
    """Le nom du paquet Chromium : « chromium » chez Arch, Debian, Fedora et
    openSUSE ; « chromium-browser » chez Ubuntu, où il pose le snap."""
    return "chromium-browser" if distribution == "ubuntu" else "chromium"


def environnement_navigateur(chemin):
    """Les variables qui désignent le Chromium à l'outil."""
    if not chemin:
        return dict(SANS_TELECHARGEMENT_NAVIGATEUR)
    return {
        "CHROME_PATH": chemin,
        "PUPPETEER_EXECUTABLE_PATH": chemin,
        **SANS_TELECHARGEMENT_NAVIGATEUR,
    }


# ----------------------------------------------------------------------
# Les scénarios de l'opérateur


def dossier_scenarios(cle, racine=et.RACINE):
    """Le dossier des scripts de l'opérateur pour l'outil."""
    return dossier(cle, et.SCENARIOS, racine)


def scenarios(fiche, racine=et.RACINE):
    """Les scripts de l'opérateur de scenarios/, triés, aux extensions de
    la fiche ; [] si elle n'en déclare aucune."""
    if not fiche.scenarios:
        return []
    base = dossier_scenarios(fiche.cle, racine)
    try:
        noms = sorted(os.listdir(base))
    except OSError:
        return []
    return [
        os.path.join(base, nom)
        for nom in noms
        if os.path.splitext(nom)[1].lower() in fiche.scenarios
        and os.path.isfile(os.path.join(base, nom))
    ]


# ----------------------------------------------------------------------
# Le lancement


def contexte(
    fiche,
    mode,
    cible,
    options,
    souche,
    en_root=False,
    navigateur=None,
    scenario=None,
    racine=et.RACINE,
    langue=None,
):
    """(Contexte, montages) du lancement.

    En conteneur, reports/ se monte sur `mode.rapports`, scenarios/ sur
    /scenarios en lecture seule, et chaque volume du mode sur son chemin
    (volumes_mode, que l'appelant crée) ; les chemins du Contexte sont ceux
    de l'intérieur. Une cible « fichier » y est la copie que l'appelant
    pose dans reports/ (entree_a_copier) : aucun dossier de l'utilisateur
    n'est monté, ni donc réétiqueté par « :z ». En local, les chemins sont
    ceux de l'hôte et le fichier se lit en place. `langue` : celle du
    Contexte, la langue du CLI quand elle n'est pas donnée.
    """
    nom = os.path.basename(souche)
    montages = []
    conteneur = en_conteneur(mode)
    if conteneur:
        interieur = mode.rapports.rstrip("/")
        montages.append((os.path.dirname(souche), interieur))

        def sortie(ext=""):
            return f"{interieur}/{nom}{ext}"

        def fichier(nom_fichier):
            return f"{interieur}/{nom}.{nom_fichier}"

        if scenario:
            montages.append(
                (os.path.dirname(scenario), MONTAGE_SCENARIOS, True)
            )
            scenario = f"{MONTAGE_SCENARIOS}/{os.path.basename(scenario)}"
        if fiche.cible == "fichier" and cible:
            copie = os.path.basename(chemin_copie_entree(souche, cible))
            cible = f"{interieur}/{copie}"
        if fiche.navigateur:
            navigateur = mode.navigateur
        montages += volumes_mode(fiche, mode, racine)
    else:

        def sortie(ext=""):
            return souche + ext

        def fichier(nom_fichier):
            return f"{souche}.{nom_fichier}"

    ctx = Contexte(
        cle=fiche.cle,
        mode=mode.nom,
        cible=cible,
        options=dict(options),
        en_root=bool(en_root),
        souche=souche,
        sortie=sortie,
        fichier=fichier,
        navigateur=navigateur if fiche.navigateur else None,
        scenario=scenario,
        conteneur=conteneur,
        dossier=et.chemin_prive(fiche.cle, racine),
        langue=langue or get_lang(),
    )
    return ctx, montages


def volumes_mode(fiche, mode, racine=et.RACINE):
    """[(dossier de l'hôte, chemin du conteneur)] des volumes du mode
    conteneur : des sous-dossiers du dossier privé de l'outil."""
    if not en_conteneur(mode):
        return []
    return [
        (dossier(fiche.cle, sous, racine), interieur)
        for sous, interieur in mode.volumes.items()
    ]


def chemin_copie_entree(souche, cible):
    """« <souche>.input », suivi de l'extension de `cible` quand elle est
    simple : le chemin, sur l'hôte, de la copie d'une cible « fichier »."""
    extension = os.path.splitext(cible)[1]
    if not _EXTENSION_ENTREE.match(extension):
        extension = ""
    return f"{souche}.input{extension}"


def entree_a_copier(fiche, mode, cible, souche):
    """(source, copie) quand le mode conteneur lit une cible « fichier »,
    sinon None ; pur.

    Le conteneur ne voit que les dossiers de l'outil : le fichier y entre
    par une copie dans reports/, que l'appelant pose avant le lancement et
    retire après. Une copie et non un lien dur : le « :z » de reports/
    réétiquetterait l'inode du fichier d'origine.
    """
    if fiche.cible != "fichier" or not cible or not en_conteneur(mode):
        return None
    return cible, chemin_copie_entree(souche, cible)


def fichiers_a_ecrire(fiche, ctx):
    """{chemin sur l'hôte: contenu} des fichiers du crochet `fichiers`.

    Chaque nom est un nom simple, sans séparateur : ValueError sinon. Le
    fichier se pose à côté du rapport, « <souche>.<nom> ».
    """
    if not fiche.fichiers:
        return {}
    rendu = {}
    for nom, contenu in (fiche.fichiers(ctx) or {}).items():
        if not nom or nom in (".", "..") or os.sep in nom or "/" in nom:
            raise ValueError(f"file name {nom!r}")
        rendu[f"{ctx.souche}.{nom}"] = contenu
    return rendu


def commande_lancement(
    fiche,
    mode,
    ctx,
    montages,
    fiche_moteur=None,
    node=None,
    racine=et.RACINE,
    options=(),
):
    """(commande, variables à ajouter, répertoire) qui lance l'analyse.

    Les arguments et les variables viennent du crochet `arguments` de la
    fiche. En conteneur, les variables passent par « -e », `options`
    s'ajoute à celles du mode (« --network=host ») et le répertoire reste
    celui de l'appelant ; en local, l'outil tourne dans reports/, où
    atterrit tout fichier qu'il écrirait sans qu'on le lui demande.
    ValueError si `options` pose le réseau de l'hôte sur un mode qui le
    refuse (reseau_hote=False).
    """
    if (
        en_conteneur(mode)
        and not mode.reseau_hote
        and OPTION_RESEAU_HOTE in options
    ):
        raise ValueError(f"{fiche.cle}: the host network is refused")
    args, env = fiche.arguments(ctx) if fiche.arguments else ([], {})
    args, env = list(args), {k: str(v) for k, v in (env or {}).items()}
    if ctx.navigateur:
        env = {**environnement_navigateur(ctx.navigateur), **env}
    if en_conteneur(mode):
        cmd = et.commande_conteneur(
            fiche_moteur,
            image_du_mode(fiche, mode),
            args,
            montages=montages,
            environnement=env,
            options=tuple(mode.options) + tuple(options),
        )
        return cmd, None, None
    programme = executable(fiche.cle, mode, racine)
    prefixe = []
    if mode.TYPE == "npm" or (mode.TYPE == "git" and mode.node_min):
        prefixe = et.prefixe_node(node or "systeme", mise_node(mode.node_min))
    variables = {**environnement_mode(fiche.cle, mode, racine), **env}
    return (
        prefixe + [programme] + args,
        variables,
        et.chemin_rapports(fiche.cle, racine),
    )


def produits(souche):
    """Les fichiers et dossiers de reports/ nés de la souche, triés ; le
    consentement exclu."""
    dossier_rapports = os.path.dirname(souche)
    nom = os.path.basename(souche)
    try:
        noms = sorted(os.listdir(dossier_rapports))
    except OSError:
        return []
    return [
        os.path.join(dossier_rapports, n)
        for n in noms
        if (n == nom or n.startswith(nom + "."))
        and not n.endswith(".consent.json")
    ]


def captures_console(fiche, souche):
    """Les fichiers capturés qui ne prouvent aucun rapport : la sortie
    d'erreur toujours, et la sortie standard quand la fiche attend aussi
    un autre rapport ; elle n'est alors que la console de l'outil, écrite
    même quand il échoue avant d'analyser."""
    captures = []
    if fiche.erreurs_standard:
        captures.append(souche + fiche.erreurs_standard)
    autres = [
        s
        for s in fiche.rapports
        if s not in (fiche.sortie_standard, fiche.erreurs_standard)
    ]
    if fiche.sortie_standard and autres:
        captures.append(souche + fiche.sortie_standard)
    return captures


def version_declaree(fiche, mode):
    """La version que la fiche épingle pour le mode, en texte ; « » pour
    un paquet, dont la version est celle de la distribution."""
    if mode.TYPE in ("binaire", "image_locale"):
        return mode.version
    if mode.TYPE == "npm":
        return f"{mode.paquet}@{mode.version}"
    if mode.TYPE == "venv":
        return " ".join(mode.exigences)
    if mode.TYPE == "git":
        return mode.reference
    if mode.TYPE == "gem":
        return " ".join(f"{n}:{v}" for n, v in mode.gems)
    if mode.TYPE == "conteneur":
        return mode.image
    return ""


def version_locale(fiche, chemin, lanceur=container_runtime.lancer):
    """La version du binaire local selon fiche.version, ou None."""
    if not fiche.version or not chemin:
        return None
    code, sortie = lanceur([chemin, *fiche.version.args], timeout=30)
    return lire_version(sortie, fiche.version.motif)


def version_suffisante(fiche, version):
    """La version atteint-elle fiche.version.minimum ? Vrai sans minimum."""
    if not fiche.version or not fiche.version.minimum:
        return True
    return bool(version) and tuple(version) >= tuple(fiche.version.minimum)


def octets_lisibles(contenu):
    """`contenu` (str ou bytes) en octets UTF-8."""
    if isinstance(contenu, bytes):
        return contenu
    return contenu.encode("utf-8")
