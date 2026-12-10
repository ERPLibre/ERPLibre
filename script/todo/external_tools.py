#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les outils externes d'analyse de sites : la logique, sans une question.

Ce fichier rend des FAITS et des CHEMINS ; il n'affiche rien et ne demande
rien. Le menu (external_tools_menu.py) pose les questions, ce fichier dit si
la réponse tient : une interface est une adresse IPv4, un port est libre ou ne
l'est pas, une URL est en http ou https, un rapport atterrit sous reports/.

Deux arborescences, et une seule est versionnée :

- conf/external_tools/<outil>/docker-compose.yml, le gabarit, sans aucun
  secret : l'interface et les ports y sont des variables ;
- private/external_tools/<outil>/, ignoré par git, où le déploiement copie
  le gabarit et écrit le .env (mode 0600) qui donne leur valeur aux variables.
  Les rapports vivent dans son sous-dossier reports/, les installations
  locales (clone de testssl.sh, projet npm du collecteur) à côté.

Le .env est RELU avant d'être réécrit : une clé que le menu ne connaît pas
reste en place, et un redéploiement repropose les valeurs déjà choisies. Le
mot de passe d'une base n'est tiré qu'une fois, parce que le volume garde
celui du premier démarrage.

Les modes mémorisés (testssl.sh par paquet, sources ou conteneur ; le
collecteur par npm ou conteneur) vivent dans private/external_tools/
state.json, un seul fichier pour tous les outils.
"""

import base64
import collections.abc
import datetime
import errno
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import socket
import stat
import string
import sys
import urllib.error
import urllib.parse
import urllib.request

from script.todo import container_runtime
from script.todo import external_tools_spec as spec
from script.todo.external_tools_spec import plafonner  # noqa: F401

# La racine du dépôt : les chemins rendus sont absolus, pour qu'une commande
# lancée depuis un autre répertoire courant vise les mêmes fichiers.
RACINE = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
CONF = os.path.join("conf", "external_tools")
PRIVE = os.path.join("private", "external_tools")
GABARIT = "docker-compose.yml"
ENV = ".env"
RAPPORTS = "reports"
ETAT = "state.json"

# Les sous-dossiers du dossier privé qui portent une INSTALLATION locale et
# non une configuration : les effacer retire l'outil, pas ses réglages.
INSTALLATIONS = ("src", "npm", "venv", "bin", "gems")
# Le sous-dossier des scripts de l'opérateur (scénarios de charge, plans) :
# une catégorie à part, jamais pré-cochée à l'effacement.
SCENARIOS = "scenarios"

# L'interface par défaut : la boucle locale n'expose rien au réseau.
INTERFACE_DEFAUT = "127.0.0.1"
TOUTES_INTERFACES = "0.0.0.0"

# Les images épinglées. Une étiquette flottante (« latest ») changerait
# l'outil sous les pieds d'un redéploiement ; une version nommée se change
# ici, exprès.
IMAGE_WEB_CHECK = "docker.io/lissy93/web-check:2.4.5"
IMAGE_ASQATASUN_SERVEUR = "docker.io/asqatasun/asqatasun-server:6.0.0-rc.10"
IMAGE_ASQATASUN_WEB = "docker.io/asqatasun/asqatasun-webapp:6.0.0-rc.10"
IMAGE_SELENIUM = "docker.io/selenium/standalone-firefox:4.54.0-20261124"
IMAGE_MARIADB = "docker.io/library/mariadb:10.6"
IMAGE_TESTSSL = "ghcr.io/testssl/testssl.sh:3.2"
IMAGE_WEC = (
    "code.europa.eu:4567/edps/website-evidence-collector/"
    "website-evidence-collector:v5.0.0"
)


class _Vue(collections.abc.Mapping):
    """Un dictionnaire calculé à la première lecture depuis le registre.

    Le registre (external_tools_specs) importe ce module pour ses
    constantes : le calcul attend donc la première lecture, quand les deux
    modules sont chargés en entier.
    """

    def __init__(self, calcul):
        self._calcul = calcul
        self._donnees = None

    def _d(self):
        if self._donnees is None:
            self._donnees = self._calcul(registre())
        return self._donnees

    def __getitem__(self, cle):
        return self._d()[cle]

    def __iter__(self):
        return iter(self._d())

    def __len__(self):
        return len(self._d())


def registre():
    """{clé: Outil} de toutes les fiches de external_tools_specs/."""
    from script.todo.external_tools_specs import REGISTRE

    return REGISTRE


def _vue_outils(fiches):
    """La vue historique de chaque fiche : libellé, projet compose, images,
    variable d'interface, ports ((variable, défaut), …) dans l'ordre des
    questions, port de l'interface web. Un outil sans service a un projet
    None."""
    vue = {}
    for cle, outil in fiches.items():
        service = outil.service
        vue[cle] = {
            "libelle": outil.libelle,
            "projet": service.projet if service else None,
            "images": spec.images_outil(outil),
            "bind": service.bind if service else None,
            "ports": tuple((p.variable, p.defaut) for p in service.ports)
            if service
            else (),
            "port_web": service.port_web if service else None,
        }
    return vue


def _vue_modes(fiches):
    """{clé: noms des modes}, le premier étant le défaut ; un outil sans
    mode n'y figure pas."""
    return {
        cle: tuple(m.nom for m in outil.modes)
        for cle, outil in fiches.items()
        if outil.modes
    }


# Le registre des outils, vu comme avant les fiches : « ports » liste
# (variable du .env, défaut) dans l'ordre où le menu les demande ; « bind »
# nomme la variable de l'interface. Un outil sans « projet » n'a pas de
# service compose.
OUTILS = _Vue(_vue_outils)

# Ce que web-check refuse d'analyser quand il écoute ailleurs que sur la
# boucle locale : les plages privées, de lien local et partagées, et les noms
# locaux. La comparaison de web-check porte sur le NOM saisi et non sur
# l'adresse résolue, et ignore les plages IPv6 : la protection est partielle,
# ce que le menu dit en la posant.
HOTES_PRIVES = (
    "127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,169.254.0.0/16,"
    "100.64.0.0/10,0.0.0.0/8,localhost,local,::1"
)


def fusionner_hotes(existant, ajout=HOTES_PRIVES):
    """La liste d'hôtes refusés `existant` complétée par `ajout`.

    Les entrées séparées par des virgules gardent leur ordre, celles
    d'`ajout` qui manquent suivent : un nom ajouté à la main reste refusé.
    """
    entrees = []
    for texte in (existant or "", ajout):
        for entree in texte.split(","):
            entree = entree.strip()
            if entree and entree not in entrees:
                entrees.append(entree)
    return ",".join(entrees)


# Les modes d'installation admis par outil, le premier étant le défaut.
MODES = _Vue(_vue_modes)


# ----------------------------------------------------------------------
# Les chemins


def chemin_conf(cle, racine=RACINE):
    """Le dossier versionné du gabarit de l'outil."""
    return os.path.join(racine, CONF, cle)


def chemin_gabarit(cle, racine=RACINE):
    """Le docker-compose.yml versionné de l'outil."""
    return os.path.join(chemin_conf(cle, racine), GABARIT)


def chemin_prive(cle=None, racine=RACINE):
    """Le dossier privé de l'outil, ou celui de tous sans `cle`."""
    base = os.path.join(racine, PRIVE)
    return os.path.join(base, cle) if cle else base


def chemin_compose(cle, racine=RACINE):
    """La copie du gabarit que lancent les commandes compose."""
    return os.path.join(chemin_prive(cle, racine), GABARIT)


def chemin_env(cle, racine=RACINE):
    """Le .env de l'outil, lu par compose à côté de son fichier."""
    return os.path.join(chemin_prive(cle, racine), ENV)


def chemin_rapports(cle, racine=RACINE):
    """Le dossier des rapports de l'outil."""
    return os.path.join(chemin_prive(cle, racine), RAPPORTS)


def creer_dossier_prive(chemin):
    """Crée `chemin` et ses parents en 0700 ; rend `chemin`.

    Le mode est reposé sur le dossier même s'il existait : un .env y porte
    des secrets, et un umask permissif l'aurait créé lisible de tous.
    """
    os.makedirs(chemin, mode=0o700, exist_ok=True)
    os.chmod(chemin, 0o700)
    return chemin


def deploye(cle, racine=RACINE):
    """Le service compose de l'outil a-t-il été déployé ici ?"""
    return os.path.isfile(chemin_compose(cle, racine)) and os.path.isfile(
        chemin_env(cle, racine)
    )


# Les fichiers du dossier versionné qui ne suivent pas le gabarit dans le
# dossier privé : le Dockerfile se construit depuis conf/, et un fichier
# caché (.env, .gitignore) n'est jamais un réglage du service.
_NON_COPIES = re.compile(r"^(\.|Dockerfile)")
# Un fichier que le gabarit monte depuis le dossier de sa copie :
# « ./clickhouse.xml:/etc/...:ro ». Le nom suit « ./ », sans sous-dossier.
_VOISIN_CITE = re.compile(r"(?<![\w./-])\./([A-Za-z0-9_][A-Za-z0-9_.-]*)")


def fichiers_voisins(cle, racine=RACINE):
    """Les noms des fichiers voisins du gabarit qu'il cite en « ./<nom> »,
    triés : les réglages qu'un service monte depuis le dossier de sa copie.

    Un voisin que le gabarit ne cite pas (l'aide d'un mode local, par
    exemple) reste dans conf/. Ni sous-dossier, ni lien symbolique, ni
    fichier caché, ni Dockerfile : le dossier versionné ne porte aucun
    secret, et le .env du dossier privé n'est donc jamais écrasé.
    """
    conf = chemin_conf(cle, racine)
    try:
        with open(chemin_gabarit(cle, racine), encoding="utf-8") as fichier:
            cites = set(_VOISIN_CITE.findall(fichier.read()))
    except OSError:
        return []
    return sorted(
        nom
        for nom in cites
        if nom != GABARIT
        and not _NON_COPIES.match(nom)
        and os.path.isfile(os.path.join(conf, nom))
        and not os.path.islink(os.path.join(conf, nom))
    )


def copier_gabarit(cle, racine=RACINE):
    """Copie le gabarit versionné et les fichiers voisins qu'il cite dans le
    dossier privé ; rend la copie du gabarit.

    Les copies sont écrasées à chaque déploiement, leur mode compris (un
    script monté garde son bit d'exécution) : elles appartiennent au
    dossier versionné, et c'est le .env, jamais elles, qui porte les choix
    de l'opérateur. Les voisins se lisent par « volumes » relatifs, car
    podman-compose ignore « configs ».
    """
    prive = creer_dossier_prive(chemin_prive(cle, racine))
    cible = chemin_compose(cle, racine)
    shutil.copyfile(chemin_gabarit(cle, racine), cible)
    for nom in fichiers_voisins(cle, racine):
        source = os.path.join(chemin_conf(cle, racine), nom)
        copie = os.path.join(prive, nom)
        shutil.copyfile(source, copie)
        shutil.copymode(source, copie)
    return cible


# ----------------------------------------------------------------------
# Le .env

_NOM_ENV = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# Les caractères qu'une valeur peut porter sans guillemets : compose lit
# « $ » comme une interpolation et « # » précédé d'une espace comme un
# commentaire, deux pièges qu'une valeur entre apostrophes évite.
_VALEUR_NUE = re.compile(r"^[A-Za-z0-9_./:,@+=-]*$")


def lire_env(chemin):
    """Les variables du .env, dans l'ordre du fichier ; {} s'il manque.

    Les commentaires, les lignes vides et les lignes sans « = » sont sautés.
    Une valeur entourée d'apostrophes ou de guillemets les perd.
    """
    try:
        with open(chemin, encoding="utf-8") as fichier:
            texte = fichier.read()
    except OSError:
        return {}
    valeurs = {}
    for ligne in texte.splitlines():
        nu = ligne.strip()
        if not nu or nu.startswith("#"):
            continue
        if nu.startswith("export "):
            nu = nu[len("export ") :].lstrip()
        nom, egal, valeur = nu.partition("=")
        nom = nom.strip()
        if not egal or not _NOM_ENV.match(nom):
            continue
        valeur = valeur.strip()
        if len(valeur) >= 2 and valeur[0] == valeur[-1] and valeur[0] in "'\"":
            valeur = valeur[1:-1]
        valeurs[nom] = valeur
    return valeurs


def rendre_valeur(valeur):
    """La valeur telle qu'elle s'écrit dans le .env.

    Lève ValueError sur un saut de ligne, un NUL ou une apostrophe : le
    premier ouvrirait une nouvelle variable, la dernière fermerait les
    apostrophes qui rendent la valeur littérale.
    """
    valeur = str(valeur)
    if any(c in valeur for c in "\n\r\0'"):
        raise ValueError("unsupported character in a .env value")
    return valeur if _VALEUR_NUE.match(valeur) else f"'{valeur}'"


def rendre_env(valeurs, entete=()):
    """Le texte du .env : l'en-tête en commentaires, puis une ligne par clé."""
    lignes = [f"# {ligne}".rstrip() for ligne in entete]
    for nom, valeur in valeurs.items():
        if not _NOM_ENV.match(nom):
            raise ValueError(f"invalid variable name: {nom!r}")
        lignes.append(f"{nom}={rendre_valeur(valeur)}")
    return "\n".join(lignes) + "\n"


def fusionner_env(existant, nouvelles):
    """`existant` mis à jour par `nouvelles` ; une valeur None retire la clé.

    L'ordre d'`existant` est gardé et les clés nouvelles suivent : une clé
    que le menu ne connaît pas survit à la réécriture.
    """
    fusion = dict(existant)
    for nom, valeur in nouvelles.items():
        if valeur is None:
            fusion.pop(nom, None)
        else:
            fusion[nom] = str(valeur)
    return fusion


def ecrire_env(chemin, valeurs, entete=()):
    """Écrit le .env en 0600, par un fichier voisin puis un renommage.

    Le fichier temporaire naît en 0600 (os.open avec le mode) : à aucun
    instant le secret n'existe sur disque avec les droits de l'umask. Le
    renommage remplace l'ancien d'un coup, sans état à moitié écrit.
    """
    texte = rendre_env(valeurs, entete)
    creer_dossier_prive(os.path.dirname(chemin))
    temporaire = chemin + ".tmp"
    try:
        os.unlink(temporaire)
    except FileNotFoundError:
        pass
    fd = os.open(temporaire, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fichier:
        fichier.write(texte)
    os.replace(temporaire, chemin)
    os.chmod(chemin, 0o600)
    return chemin


# ----------------------------------------------------------------------
# L'interface et les ports


def valider_interface(texte):
    """L'adresse IPv4 normalisée, ou None.

    IPv4 seulement : la forme courte « interface:port:port » des gabarits ne
    sait pas écrire une adresse IPv6 sans crochets. Qu'une adresse valide
    appartienne bien à cette machine, c'est le bind de test de port_libre
    qui le dit (« adresse_absente »).
    """
    try:
        adresse = ipaddress.ip_address((texte or "").strip())
    except ValueError:
        return None
    if adresse.version != 4:
        return None
    return str(adresse)


def valider_port(texte):
    """Le port en entier, entre 1 et 65535, ou None."""
    texte = str(texte or "").strip()
    if not (texte.isascii() and texte.isdigit()):
        return None
    port = int(texte)
    return port if 1 <= port <= 65535 else None


def port_libre(interface, port):
    """« » si `port` se lie sur `interface`, sinon le code du refus.

    Codes : « occupe » (un autre programme écoute, y compris sur 0.0.0.0
    quand on teste la boucle locale, ou l'inverse), « adresse_absente »
    (l'adresse n'est pas celle de cette machine), « privilegie » (un port
    sous 1024 sans droit), « refus » sinon. Le socket se lie puis se ferme
    sans jamais appeler listen() : lié à 0.0.0.0, il n'accepte aucune
    connexion et n'expose rien. SO_REUSEADDR évite qu'une connexion fermée
    depuis peu, en TIME_WAIT, passe pour un port occupé : sous Linux il
    n'autorise jamais le bind face à un socket en écoute.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((interface, port))
    except OSError as err:
        if err.errno == errno.EADDRINUSE:
            return "occupe"
        if err.errno == errno.EADDRNOTAVAIL:
            return "adresse_absente"
        if err.errno == errno.EACCES:
            return "privilegie"
        return "refus"
    finally:
        sock.close()
    return ""


def ports_reserves(sauf=None, racine=RACINE):
    """{port: (outil, variable)} des ports inscrits au .env des AUTRES outils.

    Un outil arrêté ne tient pas son port, et le bind de test le dirait
    libre : son .env, lui, dit qu'il le reprendra au prochain démarrage. La
    comparaison porte sur le numéro seul, quelle que soit l'interface.
    """
    pris = {}
    for cle, outil in OUTILS.items():
        if cle == sauf:
            continue
        env = lire_env(chemin_env(cle, racine))
        for variable, _ in outil["ports"]:
            port = valider_port(env.get(variable))
            if port:
                pris[port] = (cle, variable)
    return pris


def port_suivant(interface, depart, exclus=(), essais=200):
    """Le premier port libre à partir de `depart`, hors `exclus`, ou None."""
    for port in range(depart, min(depart + essais, 65536)):
        if port in exclus:
            continue
        if port_libre(interface, port) == "":
            return port
    return None


def adresse_cliente(interface):
    """L'adresse où joindre un service lié à `interface`.

    Un service lié à toutes les interfaces se joint par la boucle locale.
    """
    if not interface or interface == TOUTES_INTERFACES:
        return INTERFACE_DEFAUT
    return interface


def url_service(cle, env, variable=None):
    """L'URL locale du service, d'après son .env ; None si incomplet."""
    outil = OUTILS[cle]
    variable = variable or outil["port_web"]
    port = valider_port(env.get(variable))
    if not port:
        return None
    hote = adresse_cliente(env.get(outil["bind"]))
    return f"http://{hote}:{port}/"


# ----------------------------------------------------------------------
# Les cibles : URL, hôte, nom de rapport

_ETIQUETTE = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_ZONE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def _ascii(hote):
    """L'hôte en ASCII (IDNA pour un nom accentué), ou None."""
    try:
        return hote.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None


def valider_hote(hote):
    """L'hôte normalisé — adresse IP ou nom DNS en ASCII —, ou None.

    Un nom ne commence jamais par un tiret : passé à un outil en ligne de
    commande, il serait lu comme une option. La zone d'une adresse IPv6
    (« %eth0 ») n'admet que lettres, chiffres, « _ », « . » et « - » :
    ipaddress accepte n'importe quel caractère après « % », et la valeur
    finit dans les arguments d'outils écrits en shell.
    """
    hote = (hote or "").strip().rstrip(".")
    if not hote:
        return None
    try:
        adresse = ipaddress.ip_address(hote)
    except ValueError:
        pass
    else:
        zone = getattr(adresse, "scope_id", None)
        if zone is not None and not _ZONE.match(zone):
            return None
        return str(adresse)
    hote = _ascii(hote)
    if not hote or len(hote) > 253:
        return None
    if all(_ETIQUETTE.match(etiquette) for etiquette in hote.split(".")):
        return hote
    return None


# Une dernière étiquette en chiffres ou en 0x… : la forme d'une adresse
# IPv4 abrégée, jamais un domaine de premier niveau.
_TLD_NUMERIQUE = re.compile(r"^(?:[0-9]+|0x[0-9a-f]*)$")


def valider_domaine(texte):
    """Le nom de domaine normalisé, ou None.

    Un nom DNS d'au moins deux étiquettes, comme valider_hote le
    normalise ; une adresse IP est refusée, y compris sous une forme
    abrégée ou hexadécimale (« 127.1 », « 0x7f.1 ») qu'ipaddress ignore
    mais qu'inet_aton admet : aucun domaine de premier niveau n'est
    numérique. Un « *. » ou un « %. » de
    tête, la syntaxe des jokers de crt.sh, tombe : la recherche couvre déjà
    les sous-domaines.
    """
    texte = (texte or "").strip()
    if texte[:2] in ("*.", "%."):
        texte = texte[2:]
    try:
        ipaddress.ip_address(texte.rstrip("."))
    except ValueError:
        pass
    else:
        return None
    domaine = valider_hote(texte)
    if not domaine or "." not in domaine:
        return None
    if _TLD_NUMERIQUE.match(domaine.rsplit(".", 1)[-1]):
        return None
    return domaine


def _controle(texte):
    """Le texte porte-t-il une espace ou un caractère de contrôle ?"""
    return any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in texte)


def valider_url(texte):
    """L'URL http ou https normalisée, ou None.

    Sans schéma, « https:// » est posé devant. L'hôte doit passer
    valider_hote ; les espaces et les caractères de contrôle sont refusés,
    parce qu'ils couperaient la valeur partout où elle passe.
    """
    texte = (texte or "").strip()
    if not texte or _controle(texte):
        return None
    if "://" not in texte:
        texte = "https://" + texte
    try:
        morceaux = urllib.parse.urlsplit(texte)
        # .port lève ValueError sur un port hors bornes ou non numérique.
        port = morceaux.port
    except ValueError:
        return None
    if port == 0 or morceaux.scheme.lower() not in ("http", "https"):
        return None
    hote = valider_hote(morceaux.hostname or "")
    if not hote:
        return None
    return urllib.parse.urlunsplit(morceaux)


def valider_cible_tls(texte):
    """« hôte:port » pour testssl.sh, ou None.

    Accepte une URL (son port, sinon 443), « hôte » ou « hôte:port ». Une
    adresse IPv6 est rendue entre crochets, que testssl.sh attend.
    """
    texte = (texte or "").strip()
    if not texte or _controle(texte):
        return None
    if "://" not in texte:
        texte = "//" + texte
    try:
        morceaux = urllib.parse.urlsplit(texte)
        port = morceaux.port
    except ValueError:
        return None
    port = 443 if port is None else port
    if not 1 <= port <= 65535:
        return None
    if morceaux.scheme and morceaux.scheme.lower() not in ("http", "https"):
        return None
    hote = valider_hote(morceaux.hostname or "")
    if not hote:
        return None
    if ":" in hote:
        hote = f"[{hote}]"
    return f"{hote}:{port}"


def nom_de_domaine(cible):
    """Le nom de l'hôte de `cible`, réduit à [a-z0-9.-] ; « site » s'il ne
    reste rien.

    Le nom sert de début de nom de fichier : tout autre caractère devient
    « _ », les points répétés se réduisent à un, et les points et tirets de
    bord tombent. « .. » ne peut donc jamais en sortir, ni un séparateur de
    chemin.
    """
    texte = (cible or "").strip()
    if "://" not in texte:
        texte = "//" + texte
    try:
        hote = urllib.parse.urlsplit(texte).hostname or ""
    except ValueError:
        hote = ""
    hote = _ascii(hote) or hote.lower()
    hote = re.sub(r"[^a-z0-9.-]", "_", hote)
    hote = re.sub(r"\.{2,}", ".", hote).strip(".-_")[:100]
    return hote or "site"


def souche_rapport(cle, cible, maintenant=None, racine=RACINE):
    """Le chemin, sans extension, du prochain rapport de `cible`.

    « reports/<domaine>_<AAAAMMJJ-HHMMSS> », suffixé « -2 », « -3 »… quand
    un rapport de la même seconde existe déjà, sous ce nom exact ou avec une
    extension. L'appelant ajoute « .json », « .html », ou s'en sert comme
    dossier. Le dossier reports/ est créé ; le parent du chemin rendu est
    vérifié être lui, faute de quoi ValueError.
    """
    dossier = creer_dossier_prive(chemin_rapports(cle, racine))
    horodatage = (maintenant or datetime.datetime.now()).strftime(
        "%Y%m%d-%H%M%S"
    )
    base = f"{nom_de_domaine(cible)}_{horodatage}"
    existants = set(os.listdir(dossier))
    nom, rang = base, 1
    while any(e == nom or e.startswith(nom + ".") for e in existants):
        rang += 1
        nom = f"{base}-{rang}"
    chemin = os.path.join(dossier, nom)
    if os.path.dirname(os.path.realpath(chemin)) != os.path.realpath(dossier):
        raise ValueError("report path outside of the reports directory")
    return chemin


# ----------------------------------------------------------------------
# La garde des outils intrusifs


def hote_canonique(texte):
    """L'hôte de `texte` (URL, hôte, hôte:port, [IPv6]:port) en ASCII IDNA,
    minuscules, sans point final ; None s'il n'y en a pas.

    Une adresse IP se rend normalisée (ipaddress) : deux écritures de la
    même adresse IPv6 se comparent égales.
    """
    texte = (texte or "").strip()
    if not texte or _controle(texte):
        return None
    # Une adresse IPv6 nue, sans crochets, se lit avant l'URL : le premier
    # « : » y serait pris pour celui du port.
    adresse = valider_hote(texte.strip("[]")) if ":" in texte else None
    if adresse and ":" in adresse:
        return adresse
    if "://" not in texte:
        texte = "//" + texte
    try:
        hote = urllib.parse.urlsplit(texte).hostname or ""
    except ValueError:
        return None
    return valider_hote(hote)


def refus_intrusif(cible, saisie):
    """None si `saisie` redit exactement l'hôte de `cible`, sinon la raison.

    « vide » : rien de saisi ; « different » : un autre hôte. Rien ne se
    déduit : « y », un domaine parent, un sous-domaine ou un joker sont
    refusés, et une adresse IP se redit à l'identique.
    """
    if not (saisie or "").strip():
        return "vide"
    attendu, donne = hote_canonique(cible), hote_canonique(saisie)
    return None if attendu and donne == attendu else "different"


def adresses_resolues(hote, resolveur=socket.getaddrinfo):
    """Les adresses IP de `hote`, triées et sans doublon ; [] sinon.

    Une adresse IP se rend elle-même, sans requête DNS.
    """
    hote = hote_canonique(hote)
    if not hote:
        return []
    try:
        return [str(ipaddress.ip_address(hote))]
    except ValueError:
        pass
    try:
        reponses = resolveur(hote, None)
    except (OSError, UnicodeError):
        return []
    return sorted({r[4][0] for r in reponses})


def ecrire_consentement(souche, outil, cible, adresses, options, version):
    """Écrit <souche>.consent.json ; rend son chemin.

    La trace d'un lancement intrusif confirmé : l'heure, l'outil, la cible,
    les adresses résolues au moment de la confirmation, les options
    plafonnées et la version de l'outil. Elle se range avec le rapport, et
    rien ne la relit pour sauter une confirmation.
    """
    donnees = {
        "horodatage": datetime.datetime.now()
        .astimezone()
        .isoformat(timespec="seconds"),
        "outil": outil,
        "cible": cible,
        "hote": hote_canonique(cible),
        "adresses": list(adresses),
        "options": dict(options),
        "version": version,
    }
    return ecrire_json(souche + ".consent.json", donnees)


# ----------------------------------------------------------------------
# L'état mémorisé


def chemin_etat(racine=RACINE):
    """Le state.json commun à tous les outils."""
    return os.path.join(chemin_prive(racine=racine), ETAT)


def lire_etat(racine=RACINE):
    """Le contenu de state.json, {} s'il manque ou ne se lit pas."""
    try:
        with open(chemin_etat(racine), encoding="utf-8") as fichier:
            etat = json.load(fichier)
    except (OSError, ValueError):
        return {}
    return etat if isinstance(etat, dict) else {}


def ecrire_etat(etat, racine=RACINE):
    """Écrit state.json par un fichier voisin et un renommage."""
    chemin = chemin_etat(racine)
    creer_dossier_prive(os.path.dirname(chemin))
    temporaire = chemin + ".tmp"
    with open(temporaire, "w", encoding="utf-8") as fichier:
        json.dump(etat, fichier, indent=2, sort_keys=True)
        fichier.write("\n")
    os.replace(temporaire, chemin)


def mode_retenu(cle, racine=RACINE):
    """Le mode mémorisé de l'outil s'il est admis, sinon None."""
    mode = (lire_etat(racine).get(cle) or {}).get("mode")
    return mode if mode in MODES.get(cle, ()) else None


def retenir(cle, racine=RACINE, **valeurs):
    """Mémorise des valeurs de l'outil ; une valeur None retire la clé.

    « mode » est vérifié contre MODES : ValueError sinon.
    """
    mode = valeurs.get("mode")
    if mode is not None and mode not in MODES.get(cle, ()):
        raise ValueError(f"unknown mode for {cle}: {mode!r}")
    etat = lire_etat(racine)
    entree = etat.get(cle) if isinstance(etat.get(cle), dict) else {}
    for nom, valeur in valeurs.items():
        if valeur is None:
            entree.pop(nom, None)
        else:
            entree[nom] = valeur
    etat[cle] = entree
    ecrire_etat(etat, racine)
    return entree


def lu(cle, nom, racine=RACINE):
    """Une valeur mémorisée de l'outil, ou None."""
    return (lire_etat(racine).get(cle) or {}).get(nom)


# ----------------------------------------------------------------------
# Les tailles et les rapports


def taille(chemin):
    """Les octets de `chemin`, dossier parcouru ; 0 s'il manque.

    Les liens symboliques comptent pour eux-mêmes et ne sont pas suivis ;
    ce qui ne se lit pas est sauté.
    """
    try:
        info = os.lstat(chemin)
    except OSError:
        return 0
    if not stat.S_ISDIR(info.st_mode):
        return info.st_size
    total = 0
    for dossier, _, fichiers in os.walk(chemin, onerror=lambda _err: None):
        for nom in fichiers:
            try:
                total += os.lstat(os.path.join(dossier, nom)).st_size
            except OSError:
                pass
    return total


def rapports(cle, racine=RACINE):
    """Les rapports de l'outil, du plus ancien au plus récent.

    Chacun en {"chemin", "nom", "date" (epoch), "taille"}, fichier ou
    dossier.
    """
    dossier = chemin_rapports(cle, racine)
    try:
        noms = os.listdir(dossier)
    except OSError:
        return []
    trouves = []
    for nom in noms:
        chemin = os.path.join(dossier, nom)
        try:
            date = os.lstat(chemin).st_mtime
        except OSError:
            continue
        trouves.append(
            {
                "chemin": chemin,
                "nom": nom,
                "date": date,
                "taille": taille(chemin),
            }
        )
    return sorted(trouves, key=lambda r: r["date"])


def rapports_plus_vieux(cle, jours, maintenant=None, racine=RACINE):
    """Les rapports dont la date précède maintenant de plus de `jours`."""
    maintenant = (
        maintenant
        if maintenant is not None
        else datetime.datetime.now().timestamp()
    )
    seuil = maintenant - jours * 86400
    return [r for r in rapports(cle, racine) if r["date"] < seuil]


def categories_fichiers(cle, racine=RACINE):
    """Les données de l'outil sur disque, par catégorie.

    [{"categorie", "chemins", "taille"}] parmi « install » (src/, npm/,
    venv/, bin/, gems/), « scenarios » (les scripts de l'opérateur),
    « config » (le reste du dossier privé, .env compris) et « rapports ».
    Une catégorie vide n'est pas rendue.
    """
    prive = chemin_prive(cle, racine)
    try:
        noms = sorted(os.listdir(prive))
    except OSError:
        return []
    groupes = {"install": [], "scenarios": [], "config": [], "rapports": []}
    for nom in noms:
        chemin = os.path.join(prive, nom)
        if nom == RAPPORTS:
            # Un dossier de rapports vide n'est rien à effacer.
            if rapports(cle, racine):
                groupes["rapports"].append(chemin)
        elif nom in INSTALLATIONS:
            groupes["install"].append(chemin)
        elif nom == SCENARIOS:
            groupes["scenarios"].append(chemin)
        else:
            groupes["config"].append(chemin)
    return [
        {
            "categorie": categorie,
            "chemins": chemins,
            "taille": sum(taille(c) for c in chemins),
        }
        for categorie, chemins in groupes.items()
        if chemins
    ]


def effacer(chemin):
    """Efface un fichier ou un dossier ; rend True si plus rien n'y est."""
    try:
        if os.path.isdir(chemin) and not os.path.islink(chemin):
            shutil.rmtree(chemin)
        else:
            os.unlink(chemin)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return not os.path.lexists(chemin)


# ----------------------------------------------------------------------
# La machine


# Les caractères de chaque alphabet de spec.ALPHABETS_SECRET.
ALPHABETS = {
    "alnum": string.ascii_letters + string.digits,
    "hex": "0123456789abcdef",
}


def mot_de_passe(longueur=32, alphabet="alnum"):
    """Un secret tiré par `secrets`, de lettres et de chiffres, ou de
    chiffres hexadécimaux en minuscules (« hex »).

    Sans ponctuation : il passe tel quel dans un .env, une URL JDBC et une
    requête SQL, sans échappement à prévoir. KeyError sur un alphabet
    inconnu.
    """
    caracteres = ALPHABETS[alphabet]
    return "".join(secrets.choice(caracteres) for _ in range(longueur))


def memoire(champ="MemAvailable"):
    """Un champ de /proc/meminfo en octets, ou None hors Linux."""
    try:
        with open("/proc/meminfo", encoding="ascii") as fichier:
            for ligne in fichier:
                nom, _, reste = ligne.partition(":")
                if nom == champ:
                    return int(reste.split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def architecture_amd64():
    """La machine est-elle en x86-64 ?"""
    return platform.machine().lower() in ("x86_64", "amd64")


# ----------------------------------------------------------------------
# HTTP


def requete(url, auth=None, methode="GET", corps=None, delai=10):
    """(code, octets) d'une requête HTTP ; (0, b"") si rien ne répond.

    Sans mandataire : les services visés sont locaux, et un HTTP_PROXY de
    l'environnement les ferait chercher ailleurs. `auth` est (compte, mot de
    passe) en Basic ; `corps`, un objet, part en JSON.
    """
    entetes = {"Accept": "application/json, */*"}
    donnees = None
    if corps is not None:
        donnees = json.dumps(corps).encode("utf-8")
        entetes["Content-Type"] = "application/json"
    if auth:
        jeton = base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
        entetes["Authorization"] = f"Basic {jeton}"
    demande = urllib.request.Request(
        url, data=donnees, headers=entetes, method=methode
    )
    ouvreur = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with ouvreur.open(demande, timeout=delai) as reponse:
            return reponse.status, reponse.read()
    except urllib.error.HTTPError as err:
        try:
            return err.code, err.read()
        except OSError:
            return err.code, b""
    except (urllib.error.URLError, OSError, ValueError):
        return 0, b""


def json_ou_none(octets):
    """Le JSON décodé, ou None."""
    try:
        return json.loads(octets.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, AttributeError):
        return None


def ecrire_json(chemin, donnees):
    """Écrit `donnees` en JSON indenté, UTF-8 lisible."""
    with open(chemin, "w", encoding="utf-8") as fichier:
        json.dump(donnees, fichier, indent=2, ensure_ascii=False)
        fichier.write("\n")
    return chemin


def pret(cle, env, auth=None, delai=5):
    """Le service compose de l'outil répond-il, prêt à servir ?

    web-check : /healthz rend « ready » vrai, ses routes s'enregistrant
    après l'écoute. Asqatasun : la page de connexion de l'interface web rend
    200 et l'API répond, 200 avec le bon compte ou 401 sans — l'Actuator
    n'étant jamais publié, c'est la seule sonde joignable de l'hôte. Le
    collecteur : /health rend 200. Tout autre outil : la `sonde` de son
    Service rend l'un de ses `codes`.
    """
    if cle == "web_check":
        url = url_service(cle, env)
        if not url:
            return False
        code, corps = requete(url + "healthz", delai=delai)
        donnees = json_ou_none(corps) or {}
        return code == 200 and bool(donnees.get("ready"))
    if cle == "asqatasun":
        web = url_service(cle, env)
        api = url_service(cle, env, "ASQATASUN_API_PORT")
        if not web or not api:
            return False
        if requete(web + "login", delai=delai)[0] != 200:
            return False
        code, _ = requete(api + "api/v0/contract", auth=auth, delai=delai)
        return code in (200, 401)
    if cle == "wec":
        url = url_service(cle, env)
        return bool(url) and requete(url + "health", delai=delai)[0] == 200
    outil = registre().get(cle)
    service = outil.service if outil else None
    url = url_service(cle, env) if service else None
    if not url:
        return False
    code, _ = requete(url + service.sonde.lstrip("/"), auth=auth, delai=delai)
    return code in service.codes


def admin_asqatasun(env, delai=5):
    """Le mot de passe que le compte administrateur accepte.

    « genere » : celui du .env ; « defaut » : celui de la documentation
    publique, que la migration initiale pose ; « » : ni l'un ni l'autre,
    ou l'API ne répond pas.
    """
    api = url_service("asqatasun", env, "ASQATASUN_API_PORT")
    if not api:
        return ""
    sonde = api + "api/v0/contract"
    genere = env.get("ASQATASUN_ADMIN_PASSWORD")
    if (
        genere
        and requete(sonde, (ASQATASUN_ADMIN, genere), delai=delai)[0] == 200
    ):
        return "genere"
    defaut = (ASQATASUN_ADMIN, ASQATASUN_ADMIN_DEFAUT)
    if requete(sonde, defaut, delai=delai)[0] == 200:
        return "defaut"
    return ""


# ----------------------------------------------------------------------
# Les commandes du moteur


def lancer_silencieux(cmd, timeout=10):
    """container_runtime.lancer, sudo rendu non interactif.

    Pour les commandes qui ne s'AFFICHENT pas (un état, une taille) : un
    « sudo » de tête devient « sudo -n », qui échoue plutôt que de demander
    un mot de passe pour une commande que l'opérateur n'a pas vue.
    """
    if cmd[:1] == ["sudo"] and cmd[1:2] != ["-n"]:
        cmd = ["sudo", "-n"] + list(cmd[1:])
    return container_runtime.lancer(cmd, timeout=timeout)


def compose_de(fiche):
    """La commande de composition du moteur, en liste.

    Celle que le moteur a détectée, sinon « <moteur> compose » : un moteur
    joint par sudo seulement a pu taire la sienne.
    """
    return list(fiche.get("compose") or [fiche["moteur"], "compose"])


def socket_podman(fiche, lanceur=lancer_silencieux):
    """La socket de l'API Podman que vise « podman compose ».

    Podman la nomme lui-même (« info ») ; à défaut, le chemin de systemd.
    """
    code, sortie = lanceur(
        container_runtime.commande(
            fiche, ["info", "--format", "{{.Host.RemoteSocket.Path}}"]
        )
    )
    lignes = sortie.strip().splitlines() if code == 0 else []
    if lignes and lignes[-1].startswith("/"):
        return lignes[-1].strip()
    if fiche.get("sans_sudo"):
        session = (
            os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        )
        return os.path.join(session, "podman", "podman.sock")
    return "/run/podman/podman.sock"


def socket_requise(fiche, systeme=None, lanceur=lancer_silencieux):
    """Le chemin de la socket Podman que compose exigera, ou None.

    « podman compose » délègue souvent à docker-compose, qui parle l'API
    Docker : il lui faut la socket de Podman. Seul le cas qui se vérifie
    est rendu : Linux, compte sans sudo — la socket de root ne se lit pas
    d'ici, et hors Linux Podman passe par une machine virtuelle dont il
    transmet lui-même la socket. podman-compose, appelé directement, s'en
    passe.
    """
    systeme = systeme or sys.platform
    if (
        systeme.startswith("linux")
        and fiche.get("moteur") == "podman"
        and fiche.get("sans_sudo")
        and compose_de(fiche)[:2] == ["podman", "compose"]
    ):
        return socket_podman(fiche, lanceur=lanceur)
    return None


def socket_repond(chemin, delai=1.0):
    """True si un service accepte une connexion sur la socket Unix `chemin`.

    L'existence du fichier ne suffit pas : une unité arrêtée, ou un service
    tué, laisse son fichier de socket derrière lui, et compose échoue alors
    sur « Cannot connect ».
    """
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(delai)
    try:
        client.connect(chemin)
        return True
    except OSError:
        return False
    finally:
        client.close()


def reseau_pont_impossible(
    release=None, modules="/lib/modules", sys_module="/sys/module"
):
    """True si le noyau en cours ne peut pas créer le réseau d'un compose.

    Un réseau compose en pont relie chaque conteneur par une paire veth.
    Un noyau mis à jour sans redémarrage a perdu son arbre
    `/lib/modules/<release>` et ne charge plus aucun module : sans veth
    déjà chargé (`/sys/module/veth`), le premier conteneur échoue sur une
    erreur Netlink et compose interrompt les autres. Un veth compilé dans
    le noyau sans paramètre n'apparaît pas sous /sys/module : ce cas rend
    un faux positif, que l'appelant présente comme un avertissement et non
    comme un refus.
    """
    release = release or os.uname().release
    if os.path.isdir(os.path.join(modules, release)):
        return False
    return not os.path.isdir(os.path.join(sys_module, "veth"))


# Ce que netavark (Podman) et le démon Docker écrivent quand la paire veth
# ne peut pas se créer.
_ECHEC_VETH = re.compile(
    r"veth pair|veth.*operation not supported|failed to add the host .*veth",
    re.IGNORECASE,
)


def echec_veth(lignes):
    """True si la sortie `lignes` d'un « up » montre l'échec de la paire
    veth, et non une autre cause : une dépendance malsaine, un port pris
    ou une image absente gardent leur propre message."""
    return any(_ECHEC_VETH.search(ligne) for ligne in lignes)


_INTERPOLATION = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)")


def variables_compose(cle, racine=RACINE):
    """Les variables que le déploiement de l'outil interpole.

    Celles que le fichier compose cite (la copie privée, sinon le gabarit)
    et celles du .env : compose préfère une variable de l'environnement à
    celle du .env, et seul ce dernier doit décider.
    """
    texte = ""
    for chemin in (chemin_compose(cle, racine), chemin_gabarit(cle)):
        try:
            with open(chemin, encoding="utf-8") as fichier:
                texte = fichier.read()
            break
        except OSError:
            continue
    noms = set(_INTERPOLATION.findall(texte))
    return noms | set(lire_env(chemin_env(cle, racine)))


def commande_compose(fiche, cle, args, racine=RACINE, environ=None):
    """La commande compose complète pour l'outil, en liste.

    Le nom de projet est EXPLICITE (« -p ») : sans lui, compose le tirerait
    du nom du dossier, et deux checkouts nommés pareil partageraient leurs
    conteneurs. Le .env est lu à côté du fichier, qui fixe le dossier de
    projet.

    Un préfixe « env » règle l'environnement, pour que la commande affichée
    soit celle qui tourne : « -u » retire de `environ` (os.environ par
    défaut) chaque variable du déploiement qui s'y trouve — un GITHUB_TOKEN
    ou un *_PORT exporté passerait sinon devant le .env, jusque dans le
    conteneur. Sous Podman, DOCKER_HOST est retiré aussi : « podman
    compose » pose lui-même celui de sa connexion quand il manque, et en
    hériterait un qui vise un démon Docker. Sous Docker, celui de la fiche
    (démon sans privilège) est posé.
    """
    environ = os.environ if environ is None else environ
    retirees = sorted(
        n for n in variables_compose(cle, racine) if n in environ
    )
    reglages = []
    for nom in retirees:
        reglages += ["-u", nom]
    if fiche.get("moteur") == "podman":
        if "DOCKER_HOST" in environ and "DOCKER_HOST" not in retirees:
            reglages += ["-u", "DOCKER_HOST"]
    elif fiche.get("docker_host"):
        reglages.append(f"DOCKER_HOST={fiche['docker_host']}")
    prefixe = [] if fiche.get("sans_sudo") else ["sudo"]
    if reglages:
        prefixe += ["env"] + reglages
    return (
        prefixe
        + compose_de(fiche)
        + ["-p", OUTILS[cle]["projet"], "-f", chemin_compose(cle, racine)]
        + list(args)
    )


def publie_en_root(fiche):
    """Le moteur publie-t-il les ports avec les droits de root ?

    Alors un port sous 1024 se publie, même si le bind de test, lancé sous
    le compte de l'appelant, le refuse. Sans privilège — Podman sans sudo,
    Docker en mode rootless —, le moteur bute sur la même limite.
    """
    if not fiche or not fiche.get("sans_sudo"):
        return bool(fiche)
    if fiche.get("moteur") == "docker":
        return fiche.get("rootless") is False and not fiche.get("docker_host")
    return False


def options_utilisateur(fiche):
    """Les options de « run » qui rendent les fichiers écrits à l'appelant.

    Podman sans privilège : --userns=keep-id fait du compte de l'hôte celui
    du conteneur, quel que soit le USER de l'image. Docker sans privilège
    (rootless, ou joint par la socket de session) : root dans le conteneur
    EST le compte de l'hôte. Docker en root (ou Podman par sudo) : le
    conteneur prend l'uid et le gid de l'appelant.
    """
    if fiche.get("moteur") == "podman" and fiche.get("sans_sudo"):
        return ["--userns=keep-id"]
    if fiche.get("moteur") == "docker" and (
        fiche.get("rootless") or fiche.get("docker_host")
    ):
        return ["--user", "0:0"]
    return ["--user", f"{os.getuid()}:{os.getgid()}"]


def conteneur_en_root(fiche):
    """Le conteneur tourne-t-il en root (uid 0 de son espace de noms) ?

    Chrome refuse alors de démarrer sans « --no-sandbox ». Ce root est celui
    d'un moteur sans privilège : sur l'hôte, il n'est que le compte de
    l'appelant.
    """
    return options_utilisateur(fiche) == ["--user", "0:0"]


def commande_conteneur(
    fiche, image, args, montages=(), environnement=None, options=()
):
    """« run --rm » de `image` avec `args`, montages et variables.

    `montages` est une suite de (chemin de l'hôte, chemin du conteneur),
    monté avec « :z » pour SELinux (sans effet ailleurs) ; un troisième
    élément vrai le monte en lecture seule. HOME vaut /tmp sauf si
    `environnement` le pose : le HOME de l'image appartient à son propre
    compte, que le conteneur n'emprunte pas (il tourne sous l'uid de
    l'appelant, options_utilisateur), et keep-id ne le rejoint que si cet
    uid se trouve être le sien. `options` s'ajoute aux options de « run ».
    """
    utilisateur = options_utilisateur(fiche)
    environnement = dict(environnement or {})
    environnement.setdefault("HOME", "/tmp")
    cmd = ["run", "--rm"] + utilisateur + list(options)
    for hote, conteneur, *lecture in montages:
        drapeaux = "ro,z" if lecture and lecture[0] else "z"
        cmd += ["-v", f"{hote}:{conteneur}:{drapeaux}"]
    for nom, valeur in environnement.items():
        cmd += ["-e", f"{nom}={valeur}"]
    cmd += [image] + list(args)
    return container_runtime.commande(fiche, cmd)


def image_presente(fiche, image, lanceur=lancer_silencieux):
    """L'image est-elle dans le stockage du moteur ?"""
    code, _ = lanceur(
        container_runtime.commande(fiche, ["image", "inspect", image])
    )
    return code == 0


def taille_image(fiche, image, lanceur=lancer_silencieux):
    """Les octets de l'image, ou None si elle manque."""
    code, sortie = lanceur(
        container_runtime.commande(
            fiche, ["image", "inspect", "--format", "{{.Size}}", image]
        )
    )
    if code != 0:
        return None
    for ligne in sortie.split():
        if ligne.isdigit():
            return int(ligne)
    return None


def taille_volume(fiche, volume, lanceur=lancer_silencieux):
    """Les octets d'un volume quand son point de montage se lit, sinon None.

    Sous Podman sans privilège le dossier appartient au compte ; sous Docker
    il appartient à root et la taille reste inconnue, ce qui se dit plutôt
    que d'afficher zéro.
    """
    code, sortie = lanceur(
        container_runtime.commande(
            fiche, ["volume", "inspect", "--format", "{{.Mountpoint}}", volume]
        )
    )
    if code != 0:
        return None
    chemin = sortie.strip().splitlines()[-1] if sortie.strip() else ""
    if not chemin or not os.access(chemin, os.R_OK | os.X_OK):
        return None
    return taille(chemin)


# ----------------------------------------------------------------------
# testssl.sh

TESTSSL_DEPOT = "https://github.com/testssl/testssl.sh.git"
TESTSSL_BRANCHE = "3.2"
# Le paquet porte « testssl.sh » partout sauf chez Fedora et EPEL ; le
# binaire posé s'appelle « testssl » ou « testssl.sh » selon la famille.
TESTSSL_PAQUETS = {"testssl": "testssl.sh"}
TESTSSL_PAQUETS_FAMILLE = {"dnf": {"testssl": "testssl"}}
TESTSSL_BINAIRES = ("testssl", "testssl.sh")
SEVERITES = ("LOW", "MEDIUM", "HIGH", "CRITICAL")
# testssl.sh résout les noms par l'un de ces outils, et s'arrête sans aucun.
OUTILS_DNS = ("dig", "host", "drill", "nslookup")
DNS_PAQUETS = {"dig": "bind-utils"}
DNS_PAQUETS_FAMILLE = {
    "apt-get": {"dig": "dnsutils"},
    "pacman": {"dig": "bind"},
}

_VERSION_TESTSSL = re.compile(
    r"testssl\.sh\s+(?:version\s+)?"
    r"(\d+\.\d+(?:\.\d+)?(?:[~.-]?(?:rc|dev)\d*)?)",
    re.I,
)


def sources_testssl(racine=RACINE):
    """Le dossier du clone de testssl.sh."""
    return os.path.join(chemin_prive("testssl", racine), "src")


def binaire_testssl_sources(racine=RACINE):
    """Le testssl.sh du clone s'il existe, sinon None."""
    chemin = os.path.join(sources_testssl(racine), "testssl.sh")
    return chemin if os.path.isfile(chemin) else None


def binaire_testssl_systeme():
    """Le testssl du PATH, sous l'un de ses deux noms, ou None."""
    for nom in TESTSSL_BINAIRES:
        chemin = shutil.which(nom)
        if chemin:
            return chemin
    return None


def outil_dns():
    """Le premier outil DNS du PATH que testssl.sh sait employer, ou None."""
    for nom in OUTILS_DNS:
        chemin = shutil.which(nom)
        if chemin:
            return chemin
    return None


def lire_version_testssl(sortie):
    """La version que testssl.sh annonce dans `sortie`, ou None.

    Les séquences de couleur ANSI sont retirées d'abord : la bannière met
    le numéro en gras, au milieu de la phrase que l'expression attend.
    """
    sortie = re.sub(r"\x1b\[[0-9;]*m", "", sortie or "")
    trouve = _VERSION_TESTSSL.search(sortie)
    return trouve.group(1) if trouve else None


def version_testssl(binaire, lanceur=container_runtime.lancer):
    """La version du binaire, ou None."""
    if not binaire:
        return None
    code, sortie = lanceur([binaire, "--version"], timeout=30)
    return lire_version_testssl(sortie)


def version_suffisante(version):
    """3.2 ou plus, hors préversion : les 3.0 ne savent pas TLS 1.3 entier,
    et une « rc » n'est pas la version publiée."""
    if not version or re.search(r"rc|dev", version, re.I):
        return False
    try:
        majeur, mineur = (int(n) for n in version.split(".")[:2])
    except ValueError:
        return False
    return (majeur, mineur) >= (3, 2)


def arguments_testssl(cible, json_, html, severite=None):
    """Les arguments de l'analyse : JSON indenté, HTML, sans question.

    « --warnings batch » répond seul aux avertissements qui, sinon,
    attendraient une saisie ; « --severity » ne filtre que le JSON.
    """
    args = ["--warnings", "batch", "--jsonfile-pretty", json_, "--htmlfile"]
    args.append(html)
    if severite:
        if severite not in SEVERITES:
            raise ValueError(f"unknown severity: {severite!r}")
        args += ["--severity", severite]
    return args + [cible]


# ----------------------------------------------------------------------
# Website Evidence Collector

WEC_PAQUET = "@EDPS/website-evidence-collector"
WEC_VERSION = "5.0.0"
WEC_REGISTRE = "https://code.europa.eu/api/v4/projects/812/packages/npm/"
NODE_MINIMUM = (24, 22, 1)
NODE_MISE = "node@24"

# Les variables qui empêchent npm de tirer un navigateur : Puppeteer (deux
# générations de nom) et le chromedriver d'axe téléchargent sinon « Chrome
# for Testing » à l'installation.
SANS_TELECHARGEMENT_NAVIGATEUR = {
    "PUPPETEER_SKIP_DOWNLOAD": "true",
    "PUPPETEER_SKIP_CHROMIUM_DOWNLOAD": "true",
    "CHROMEDRIVER_SKIP_DOWNLOAD": "true",
}


def dossier_npm(racine=RACINE):
    """Le projet npm isolé du collecteur."""
    return os.path.join(chemin_prive("wec", racine), "npm")


def cache_navigateur_npm(racine=RACINE):
    """Le dossier où le puppeteer du collecteur range Chrome for Testing
    quand son téléchargement n'est pas coupé ; l'installation npm
    l'efface, le collecteur pilotant le Chromium de la distribution."""
    return os.path.join(dossier_npm(racine), "puppeteer-cache")


def binaire_wec(racine=RACINE):
    """Le binaire du collecteur installé par npm, ou None."""
    chemin = os.path.join(
        dossier_npm(racine),
        "node_modules",
        ".bin",
        "website-evidence-collector",
    )
    return chemin if os.path.exists(chemin) else None


def npmrc_wec():
    """Le .npmrc du projet : la portée @EDPS vient du registre européen."""
    return f"@EDPS:registry={WEC_REGISTRE}\n"


def lire_version_node(sortie):
    """« v26.13.1 » -> (26, 13, 1) ; None si illisible."""
    trouve = re.search(r"v?(\d+)\.(\d+)\.(\d+)", sortie or "")
    return tuple(int(n) for n in trouve.groups()) if trouve else None


def version_node(lanceur=container_runtime.lancer):
    """La version du node du PATH, ou None."""
    if not shutil.which("node"):
        return None
    code, sortie = lanceur(["node", "--version"])
    return lire_version_node(sortie) if code == 0 else None


def prefixe_node(choix, mise=NODE_MISE):
    """Le préfixe qui fournit le bon Node à npm et à l'outil.

    « systeme » : rien, le node du PATH suffit. « mise » : mise exec `mise`
    (« node@24 » pour le collecteur), qui pose ce Node sous le compte de
    l'utilisateur au premier appel.
    """
    if choix == "mise":
        return [shutil.which("mise") or "mise", "exec", mise, "--"]
    return []


def environnement_npm(navigateur=None):
    """Les variables de npm et du collecteur.

    SANS_TELECHARGEMENT_NAVIGATEUR toujours : aucun puppeteer de l'arbre ne
    télécharge Chrome, ni à l'installation ni au lancement. `navigateur`,
    le Chromium de la distribution, passe par PUPPETEER_EXECUTABLE_PATH,
    que le puppeteer du collecteur lit faute d'executablePath.
    """
    env = dict(SANS_TELECHARGEMENT_NAVIGATEUR)
    if navigateur:
        env["PUPPETEER_EXECUTABLE_PATH"] = navigateur
        env["CHROME_PATH"] = navigateur
    return env


def commande_installation_npm(choix, racine=RACINE):
    """npm install du collecteur dans son projet, rien de global."""
    return prefixe_node(choix) + [
        "npm",
        "install",
        "--prefix",
        dossier_npm(racine),
        "--no-fund",
        "--no-audit",
        f"{WEC_PAQUET}@{WEC_VERSION}",
    ]


def dossier_paquet_wec(racine=RACINE):
    """Le dossier du paquet, où se lit sa version."""
    return os.path.join(
        dossier_npm(racine),
        "node_modules",
        "@EDPS",
        "website-evidence-collector",
    )


def arguments_collecte(
    url, sortie, maximum=0, profondeur=None, sans_bac_a_sable=False
):
    """Les arguments de « collect » : silencieux, vers `sortie`.

    « -o » toujours : sans lui, le collecteur écrit dans ./output sous le
    dossier courant. `sans_bac_a_sable` passe « --no-sandbox » à Chromium,
    qui refuse sinon de démarrer en root (conteneur_en_root). La forme
    « --browser-options=… » est obligatoire : séparé, « --no-sandbox » serait
    lu par l'analyseur d'options comme la négation d'une option « sandbox ».
    """
    args = ["collect", "-q", "-o", sortie]
    if sans_bac_a_sable:
        args.append("--browser-options=--no-sandbox")
    if maximum:
        args += ["--max", str(int(maximum))]
    if profondeur is not None:
        args += ["--depth", str(int(profondeur))]
    return args + [url]


# ----------------------------------------------------------------------
# Asqatasun

ASQATASUN_ADMIN = "admin@asqatasun.org"
ASQATASUN_ADMIN_DEFAUT = "myAsqaPassword"
ASQATASUN_RAM = 4 * 1024**3
REFERENTIELS = ("RGAA_4_1_2", "RGAA_4_0", "SEO")
NIVEAUX = ("A", "AA", "AAA")
STATUTS_FINAUX = ("COMPLETED", "ERROR")


def sql_mot_de_passe_admin(nouveau):
    """La requête qui change le mot de passe du compte administrateur.

    Asqatasun le stocke en MD5 et aucune variable ne le fixe : la migration
    initiale pose celui de la documentation. Le secret n'admet que lettres
    et chiffres, ce qui exclut toute injection dans la requête.
    """
    if not re.fullmatch(r"[A-Za-z0-9]{8,128}", nouveau or ""):
        raise ValueError("the admin password must be 8+ letters or digits")
    return (
        f"UPDATE USERS SET Password=MD5('{nouveau}') "
        f"WHERE Email1='{ASQATASUN_ADMIN}';\n"
    )


def corps_audit(url, referentiel="RGAA_4_1_2", niveau="AA", contrat=1):
    """Le corps de POST /api/v0/audit/page/run."""
    if referentiel not in REFERENTIELS or niveau not in NIVEAUX:
        raise ValueError("unknown referential or level")
    return {
        "urls": [url],
        "referential": referentiel,
        "level": niveau,
        "contractId": contrat,
        "tags": ["erplibre"],
    }
