#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La fiche déclarative d'un outil externe : sa forme, et ce qui la valide.

Ce fichier ne dépend que de la bibliothèque standard. Il ne connaît aucun
outil : les fiches vivent dans script/todo/external_tools_specs/, un module
par catégorie, et le moteur (external_tools_moteur.py, puis les menus) les
lit sans branche par outil.

Une fiche (Outil) dit :

- qui est l'outil : clé, libellé, résumé bilingue (Texte), catégorie, rang
  dans la catégorie, licence SPDX contrôlée contre LICENCES_LIBRES ;
- comment il s'installe : `modes`, dans l'ordre de préférence, chacun d'un
  type (Paquet, Binaire, Venv, Npm, Git, Gem, Conteneur, ImageLocale,
  Perso). Le `nom` d'un mode est la valeur retenue dans state.json ;
- ce qu'il analyse : le genre de `cible`, les `options` (Question) et trois
  crochets purs, `arguments`, `fichiers` et `apres`, qui reçoivent un
  Contexte ;
- s'il sert une interface web : `service` (Service), déployée par compose
  depuis conf/external_tools/<clé>/docker-compose.yml.

Les chaînes propres à un outil sont des Texte, bilingues sur place ; les
chaînes du moteur passent par todo_i18n.
"""

import dataclasses
import posixpath
import re
from typing import Callable, ClassVar

# Les genres d'outil, et le menu générique de chacun. Une fiche qui porte
# `menu` garde son menu sur mesure.
GENRES = ("cli", "service", "cli+service")
MENUS_PAR_GENRE = {
    "cli": "_ext_menu_cli",
    "service": "_ext_compose_menu",
    "cli+service": "_ext_menu_cli_service",
}

# Les genres de cible. « tls » est hôte[:port] ; « fichier », un fichier
# local lu par l'outil (un journal d'accès) ; « domaine », un nom DNS
# d'au moins deux étiquettes, jamais une adresse IP (une source publique
# interrogée à son sujet) ; « aucune », un outil sans cible (un serveur
# seul).
CIBLES = ("url", "hote", "tls", "fichier", "domaine", "aucune")

TYPES_QUESTION = ("int", "duree", "choix", "texte", "bool")

# Le code de sortie d'un lancement que le moteur arrête à sa durée
# maximale (Outil.duree_max), celui que rend « timeout » de coreutils.
CODE_DUREE_MAX = 124

# Les sous-dossiers du dossier privé qu'un volume de mode conteneur ne peut
# pas prendre : ils portent les rapports, les scénarios, une installation
# locale ou la configuration d'un service.
VOLUMES_RESERVES = frozenset(
    {"reports", "scenarios", "bin", "venv", "npm", "src", "gems", "home"}
)

# Les catégories, dans l'ordre du menu. La clé est AUSSI le nom du module de
# external_tools_specs/ qui en déclare les outils ; le titre passe par t().
CATEGORIES = (
    ("generale", "General analysis"),
    ("accessibilite", "Accessibility"),
    ("performance", "Performance"),
    ("ecoconception", "Eco-design"),
    ("vie_privee", "Privacy"),
    ("liens", "Links and crawling"),
    ("securite", "Active security (authorised targets)"),
    ("charge", "Load testing (authorised targets)"),
    ("audience", "Audience and monitoring (your own sites)"),
    ("renseignement", "Passive reconnaissance"),
)
CLES_CATEGORIES = tuple(cle for cle, _ in CATEGORIES)

# Les catégories dont chaque outil doit porter intrusif=True : la garde
# (hôte retapé, plafonds, consentement écrit) s'y applique sans exception.
CATEGORIES_INTRUSIVES = ("securite", "charge")
# Les cibles dont la garde tire un hôte à faire retaper : un outil intrusif
# en déclare une, faute de quoi aucun lancement ne passerait la garde.
CIBLES_INTRUSIVES = ("url", "hote", "tls")

# Les marques, dans une référence d'image, d'un navigateur autre que le
# Chromium d'une distribution : Google Chrome, Chrome for Testing, l'image de
# Puppeteer qui le tire, une variante « -with-browser ».
_IMAGE_NAVIGATEUR_REFUSE = re.compile(
    r"google-chrome|chrome-for-testing|chrome-headless-shell|puppeteer"
    r"|-with-browser",
    re.I,
)
# Les images publiées revues : leur navigateur est le Chromium d'une
# distribution. Hors d'ici, une fiche `navigateur` lance en conteneur une
# ImageLocale, construite depuis son Dockerfile versionné.
IMAGES_NAVIGATEUR_REVUES = frozenset()

# Le bloc de ports par défaut de chaque catégorie, bornes comprises : deux
# fiches écrites en parallèle ne prennent jamais le même défaut. Le menu
# vérifie de toute façon qu'un port est libre au déploiement.
PLAGES_PORTS = {
    "generale": (3000, 3099),
    "accessibilite": (4100, 4199),
    "performance": (4200, 4299),
    "ecoconception": (4300, 4399),
    "vie_privee": (4400, 4499),
    "liens": (4500, 4599),
    "securite": (4600, 4699),
    "charge": (4700, 4799),
    "audience": (4800, 4899),
    "renseignement": (4900, 4999),
}

# Les défauts antérieurs aux plages, gardés tels quels : un .env déjà écrit
# et la documentation les citent. Eux seuls échappent au contrôle des plages
# et de l'unicité.
PORTS_HERITES = {
    ("asqatasun", "ASQATASUN_WEB_PORT"): 8080,
    ("asqatasun", "ASQATASUN_API_PORT"): 8081,
    ("wec", "WEC_PORT"): 8080,
}

# La liste blanche des licences libres, en identifiants SPDX. Une fiche, et
# chaque image de sa pile, doit en relever : une licence absente d'ici fait
# échouer test_external_tools_specs.
LICENCES_LIBRES = frozenset(
    {
        "0BSD",
        "AGPL-3.0-only",
        "AGPL-3.0-or-later",
        "Apache-2.0",
        "Artistic-2.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "BSL-1.0",
        "CC0-1.0",
        "EPL-2.0",
        "EUPL-1.2",
        "GPL-2.0-only",
        "GPL-2.0-or-later",
        "GPL-3.0-only",
        "GPL-3.0-or-later",
        "ISC",
        "LGPL-2.1-only",
        "LGPL-2.1-or-later",
        "LGPL-3.0-only",
        "LGPL-3.0-or-later",
        "MIT",
        "MPL-2.0",
        "PostgreSQL",
        "PSF-2.0",
        "Python-2.0",
        "Ruby",
        "Unlicense",
        "Zlib",
    }
)

# Les étiquettes et références qui bougent sous les pieds : refusées dans
# une fiche, qui épingle une version nommée.
FLOTTANTES = frozenset(
    {
        "latest",
        "stable",
        "edge",
        "main",
        "master",
        "head",
        "develop",
        "dev",
        "trunk",
        "nightly",
        "weekly",
        "next",
        "rolling",
        "current",
        "lts",
    }
)


# ----------------------------------------------------------------------
# Les textes


@dataclasses.dataclass(frozen=True)
class Texte:
    """Une chaîne propre à un outil, dans les deux langues du CLI."""

    en: str
    fr: str


def tr(texte, langue="fr"):
    """La chaîne de `texte` dans `langue` ; une str est rendue telle quelle.

    Le menu passe une str par t() (clé de todo_i18n) et un Texte par ici.
    """
    if isinstance(texte, Texte):
        return texte.fr if langue == "fr" else texte.en
    return texte


# ----------------------------------------------------------------------
# Les modes d'installation. TYPE dit au moteur quel installateur et quel
# lanceur employer ; `nom` est la valeur retenue dans state.json, à garder
# stable d'une version à l'autre.


@dataclasses.dataclass(frozen=True)
class Paquet:
    """Le paquet de la distribution, installé par todo_install.

    `binaires` : les noms cherchés dans le PATH, le premier trouvé l'emporte.
    `commun` : {nom logique: paquet} pour les quatre familles ;
    `par_famille` : {famille: {nom logique: paquet}} qui le corrige, ou
    {famille: None} quand la famille ne l'empaquette pas. `darwin` : la
    commande à suggérer sous macOS. `notes` : {famille: Texte} affiché avant
    l'installation (un dépôt tiers à activer, par exemple).
    """

    TYPE: ClassVar[str] = "paquet"
    binaires: tuple
    commun: dict
    par_famille: dict = dataclasses.field(default_factory=dict)
    darwin: str = None
    notes: dict = dataclasses.field(default_factory=dict)
    nom: str = "package"


@dataclasses.dataclass(frozen=True)
class Binaire:
    """Un binaire statique publié, vérifié par une somme ÉPINGLÉE ici.

    `url` et `membre` portent {v} (la version) et {arch} (la valeur de
    `archs` pour la machine). `sha256` : {arch: somme hexadécimale} de
    l'archive téléchargée. `membre` : le chemin du binaire dans l'archive
    (.tar.gz, .tgz, .tar.xz, .zip) ; None quand le téléchargement est le
    binaire lui-même. Il s'extrait en private/external_tools/<clé>/bin/
    <executable>.
    """

    TYPE: ClassVar[str] = "binaire"
    url: str
    version: str
    sha256: dict
    executable: str
    membre: str = None
    archs: dict = dataclasses.field(
        default_factory=lambda: {"x86_64": "amd64", "aarch64": "arm64"}
    )
    nom: str = "binary"


@dataclasses.dataclass(frozen=True)
class Venv:
    """Un environnement virtuel Python dans le dossier privé de l'outil.

    `exigences` : des « paquet==version », épinglées. `python_min` : la
    version minimale de l'interprète ; `python_max`, la borne EXCLUE
    ((3, 15) admet 3.14 et refuse 3.15), ou None. `binaires_seuls` passe
    « --only-binary=:all: » à pip, pour refuser une compilation.
    """

    TYPE: ClassVar[str] = "venv"
    exigences: tuple
    executable: str
    python_min: tuple = (3, 10)
    binaires_seuls: bool = False
    python_max: tuple = None
    nom: str = "venv"


@dataclasses.dataclass(frozen=True)
class Npm:
    """Un projet npm isolé dans le dossier privé de l'outil, rien de global.

    `paquet`@`version` est épinglé (--save-exact) ; `supplements` : d'autres
    « paquet@version » posés avec lui. `node_min` : la version minimale de
    Node, sinon mise, sinon le conteneur ; `node_max`, la borne EXCLUE
    ((23,) admet 22.x et refuse 23), ou None. `npmrc` : le contenu du
    .npmrc du projet (un registre de portée), ou None.
    """

    TYPE: ClassVar[str] = "npm"
    paquet: str
    version: str
    executable: str
    node_min: tuple
    supplements: tuple = ()
    npmrc: str = None
    node_max: tuple = None
    nom: str = "npm"


@dataclasses.dataclass(frozen=True)
class Git:
    """Un clone superficiel d'une référence épinglée, puis des étapes.

    `executable` : son chemin dans le clone. `etapes` : des commandes
    lancées dans le clone après lui (« npm ci », « bundle install ») ;
    `node_min` les préfixe du Node choisi quand elles en demandent un, et
    `node_max` en exclut les versions à partir de cette borne.
    `environnement` : des variables posées aux étapes et à l'exécution, où
    « {dossier} » vaut le clone et « {prive} » le dossier privé de l'outil.
    """

    TYPE: ClassVar[str] = "git"
    depot: str
    reference: str
    executable: str
    etapes: tuple = ()
    node_min: tuple = None
    environnement: dict = dataclasses.field(default_factory=dict)
    node_max: tuple = None
    nom: str = "source"


@dataclasses.dataclass(frozen=True)
class Gem:
    """Des gems Ruby dans un GEM_HOME privé, sans toucher au système.

    `gems` : des couples (nom, version). `executable` : le nom posé dans
    gems/bin/.
    """

    TYPE: ClassVar[str] = "gem"
    gems: tuple
    executable: str
    nom: str = "gem"


@dataclasses.dataclass(frozen=True)
class Conteneur:
    """Une image publiée, à étiquette épinglée.

    `rapports` : le point de montage du dossier reports/ dans le conteneur.
    `options` : des options de « run » ajoutées (« --shm-size=1g »).
    `navigateur` : le chemin du Chromium de l'image, pour un outil qui en
    demande un. `volumes` : {sous-dossier privé: chemin du conteneur},
    des dossiers de private/external_tools/<clé>/ montés en écriture et
    créés s'ils manquent, qui survivent au conteneur (une collection de
    modèles, un cache). `reseau_hote` : faux, le moteur ne propose jamais
    « --network=host » pour une cible en boucle locale ; pour un outil qui
    ouvre dans le conteneur un service à l'écoute de toutes ses interfaces,
    que le réseau de l'hôte publierait.
    """

    TYPE: ClassVar[str] = "conteneur"
    image: str
    rapports: str = "/reports"
    options: tuple = ()
    navigateur: str = "/usr/bin/chromium"
    volumes: dict = dataclasses.field(default_factory=dict)
    reseau_hote: bool = True
    nom: str = "container"


@dataclasses.dataclass(frozen=True)
class ImageLocale:
    """Une image construite ici depuis conf/external_tools/<clé>/Dockerfile.

    Le Dockerfile versionné fixe la base et ce qu'elle installe ; un outil
    qui pilote un navigateur y pose le Chromium d'une distribution plutôt
    que de tirer une image publiée qui embarque Chrome. L'étiquette est
    « erplibre/<clé>:<version> » (etiquette_locale) ; `arguments_build`
    devient des « --build-arg ». `volumes` et `reseau_hote` : comme pour
    Conteneur.
    """

    TYPE: ClassVar[str] = "image_locale"
    version: str
    rapports: str = "/reports"
    options: tuple = ()
    arguments_build: dict = dataclasses.field(default_factory=dict)
    navigateur: str = "/usr/bin/chromium"
    volumes: dict = dataclasses.field(default_factory=dict)
    reseau_hote: bool = True
    nom: str = "local-image"


@dataclasses.dataclass(frozen=True)
class Perso:
    """Un mode que la catégorie décrit elle-même, par deux crochets purs.

    `commandes(dossier)` rend la liste des étapes d'installation, chacune
    (arguments, variables, répertoire) ; `executable(dossier)` rend le
    chemin du programme installé, ou None. `dossier` est le dossier privé
    de l'outil. Le moteur affiche chaque étape avant de la lancer.
    """

    TYPE: ClassVar[str] = "perso"
    nom: str
    libelle: Texte
    commandes: Callable
    executable: Callable


TYPES_MODE = (
    Paquet,
    Binaire,
    Venv,
    Npm,
    Git,
    Gem,
    Conteneur,
    ImageLocale,
    Perso,
)
# Les types qui tournent dans un conteneur ; les autres tournent ici.
TYPES_CONTENEUR = ("conteneur", "image_locale")
# Les types dont l'installation vit dans le dossier privé : l'effacer rend
# le mode retenu caduc.
TYPES_LOCAUX = ("binaire", "venv", "npm", "git", "gem", "perso")


# ----------------------------------------------------------------------
# Le reste de la fiche


@dataclasses.dataclass(frozen=True)
class Version:
    """Comment lire la version d'un binaire local : `args` passés au
    binaire, `motif` dont les groupes sont les nombres, `minimum` exigé."""

    args: tuple
    motif: str
    minimum: tuple = None


@dataclasses.dataclass(frozen=True)
class Port:
    """Un port publié : sa variable du .env, son défaut, sa question (une
    clé de todo_i18n ou un Texte)."""

    variable: str
    defaut: int
    question: object


# Les alphabets d'un Secret : lettres et chiffres par défaut, ou des
# chiffres hexadécimaux en minuscules pour un service qui exige cette forme.
ALPHABETS_SECRET = ("alnum", "hex")


@dataclasses.dataclass(frozen=True)
class Secret:
    """Un secret du .env, tiré au premier déploiement et jamais réécrit.

    `alphabet` parmi ALPHABETS_SECRET. Une valeur déjà présente au .env se
    garde telle quelle, même d'une autre forme.
    """

    variable: str
    longueur: int = 32
    alphabet: str = "alnum"


@dataclasses.dataclass(frozen=True)
class Admin:
    """L'indice du compte d'administration, affiché après le démarrage.

    `compte` : son identifiant s'il est fixe ; `variable` : la variable du
    .env qui porte son mot de passe.
    """

    indice: Texte
    compte: str = None
    variable: str = None


@dataclasses.dataclass(frozen=True)
class Service:
    """Le service compose d'un outil.

    `projet` : le nom de projet compose (« erplibre_<clé> »), à ne jamais
    changer une fois publié : il nomme conteneurs et volumes. `bind` : la
    variable de l'interface. `ports` : les Port dans l'ordre des questions.
    `port_web` : la variable du port de l'interface. `sonde` : le chemin
    que la disponibilité interroge, `codes` : les codes qui disent prêt.
    `env(contexte)` : un crochet pur qui rend des variables calculées
    (une URL publique), où `contexte` porte « interface », « ports »,
    « ancien » et « url ». `exposition_confirmee` : une interface sans
    garde, dont l'exposition au réseau se confirme ; `exposition` dit le
    danger propre à l'outil. `indice_demarrage` : un Texte affiché après
    chaque démarrage, qui n'a pas trait à un compte (le réseau du
    conteneur, ce que l'interface lance). `image_locale` : l'ImageLocale
    dont l'étiquette figure dans `images`, construite par le moteur depuis
    conf/external_tools/<clé>/Dockerfile avant chaque déploiement et
    jamais tirée d'un registre.
    """

    projet: str
    images: tuple
    bind: str
    ports: tuple
    port_web: str
    sonde: str = "/"
    codes: tuple = (200,)
    delai_pret: int = 120
    secrets: tuple = ()
    admin: Admin = None
    exposition_confirmee: bool = False
    exposition: Texte = None
    env: Callable = None
    indice_demarrage: Texte = None
    image_locale: ImageLocale = None


@dataclasses.dataclass(frozen=True)
class Question:
    """Une option demandée avant l'analyse.

    `type` parmi TYPES_QUESTION. `minimum` et `maximum` bornent un « int »
    et une « duree » (alors des durées, « 30s », « 10m ») ; `maximum` est le
    plafond que plafonner() réapplique avant le lancement. `choix` : les
    valeurs admises d'un « choix ».
    """

    variable: str
    texte: Texte
    type: str
    defaut: object
    minimum: object = None
    maximum: object = None
    choix: tuple = ()


@dataclasses.dataclass(frozen=True)
class Contexte:
    """Ce que les crochets d'une fiche reçoivent ; construit par le moteur.

    `cible` : la cible validée, vue du processus (un fichier monté dans un
    conteneur y porte son chemin intérieur). `sortie(ext)` : la souche du
    rapport suivie de `ext`, vue du processus. `fichier(nom)` : le chemin,
    vu du processus, d'un fichier que `fichiers` a écrit à côté du rapport.
    `scenario` : le script de l'opérateur choisi, vu du processus, ou None.
    `navigateur` : le chemin du Chromium, ou None. `souche` : la souche du
    rapport sur l'hôte. `langue` : celle du CLI (« fr », « en »), que
    dire() applique à un Texte.
    """

    cle: str
    mode: str
    cible: str
    options: dict
    en_root: bool
    souche: str
    sortie: Callable
    fichier: Callable
    navigateur: str = None
    scenario: str = None
    conteneur: bool = False
    dossier: str = None
    langue: str = "fr"

    def dire(self, texte, **valeurs):
        """`texte` (un Texte) dans la langue du lancement, `valeurs`
        posées par str.format quand il y en a."""
        rendu = tr(texte, self.langue)
        return rendu.format(**valeurs) if valeurs else rendu


@dataclasses.dataclass(frozen=True)
class Ailleurs:
    """Une ligne de `apres` qui dit où le résultat est parti, quand il ne
    s'écrit pas sous la souche (téléversé vers un serveur, par exemple).

    Le moteur l'affiche comme un rapport : un lancement de code admis qui
    en rend une réussit, même sans fichier.
    """

    texte: str


@dataclasses.dataclass(frozen=True)
class Outil:
    """La fiche d'un outil ; voir l'en-tête du fichier.

    `arguments(ctx)` rend (arguments, variables) ; `fichiers(ctx)` rend
    {nom: contenu} écrits à côté du rapport avant le lancement ;
    `apres(ctx, code)` rend des lignes à afficher (chemins de rapports ou
    messages), chacune une str ou un Ailleurs. `rapports` : les suffixes
    attendus après la souche. `codes_constat` : les codes de sortie, non
    nuls, par lesquels l'outil dit avoir TROUVÉ quelque chose, rapport
    complet (des liens cassés, des seuils franchis). `sortie_standard` :
    l'extension du fichier qui reçoit la sortie standard de l'outil
    (« .txt », « .json »), en local comme en conteneur ;
    `erreurs_standard`, celle de sa sortie d'erreur, qui sinon s'affiche ;
    `sortie_ecran` : la sortie standard capturée s'affiche aussi. La sortie
    d'erreur capturée ne prouve jamais un rapport ; la sortie standard non
    plus quand `rapports` attend un autre suffixe : elle n'est alors que la
    console de l'outil (captures_console du moteur).
    `duree_max` : la variable d'une Question « duree » qui borne le
    lancement ; le moteur arrête l'outil à l'échéance (code
    CODE_DUREE_MAX).
    `navigateur` : l'outil pilote Chromium. `scenarios` : les extensions
    des scripts de l'opérateur rangés dans scenarios/, proposés à côté du
    scénario généré ; vide, aucun choix. `licences_images` : {image: SPDX}
    pour une image de la pile dont la licence n'est pas celle de l'outil.
    `menu` : le nom d'un menu sur mesure, à la place du menu du genre.
    """

    cle: str
    libelle: str
    resume: Texte
    categorie: str
    rang: int
    genre: str
    licence: str
    modes: tuple = ()
    version: Version = None
    cible: str = "url"
    options: tuple = ()
    arguments: Callable = None
    fichiers: Callable = None
    apres: Callable = None
    rapports: tuple = (".json",)
    intrusif: bool = False
    service: Service = None
    menu: str = None
    icone: str = ""
    navigateur: bool = False
    scenarios: tuple = ()
    licences_images: dict = dataclasses.field(default_factory=dict)
    note: Texte = None
    depot: str = None
    codes_constat: tuple = ()
    sortie_standard: str = None
    erreurs_standard: str = None
    sortie_ecran: bool = True
    duree_max: str = None


# ----------------------------------------------------------------------
# Les contrôles purs

_CLE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_VARIABLE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_EXIGENCE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._-]+\])?"
    r"==[0-9][0-9A-Za-z.+!-]*$"
)
_DUREE = re.compile(r"^(\d+)(ms|s|m|h)$")
_EXTENSION = re.compile(r"^\.[a-z0-9]{1,8}$")
_VOLUME = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
_VERSION_NPM = re.compile(r"^\d+\.\d+\.\d+([-+][0-9A-Za-z.-]+)?$")
_PAQUET_NPM = re.compile(
    r"^(@[a-z0-9][\w.-]*/)?[a-zA-Z0-9][\w.-]*@\d+\.\d+\.\d+"
)


def licence_libre(expression):
    """L'expression SPDX ne nomme-t-elle que des licences libres ?

    « A OR B » : l'une suffit ; « A AND B » : toutes ; « A WITH exception » :
    A décide. Les parenthèses sont ignorées, ce qui suffit aux expressions
    à un seul niveau des fiches.
    """
    texte = (expression or "").replace("(", " ").replace(")", " ")
    if not texte.strip():
        return False
    for alternative in re.split(r"\s+OR\s+", texte.strip()):
        parties = re.split(r"\s+AND\s+", alternative.strip())
        if all(
            re.split(r"\s+WITH\s+", p.strip())[0] in LICENCES_LIBRES
            for p in parties
        ):
            return True
    return False


def image_epinglee(reference):
    """L'image porte-t-elle une étiquette nommée ou un condensé ?

    Refusées : pas d'étiquette, une étiquette de FLOTTANTES, ou un numéro
    de version majeure seul (« 16 », « v3 », « 16-alpine »), qui suit les
    versions mineures. Une date (« 20261124-stable ») reste épinglée.
    """
    if "@sha256:" in (reference or ""):
        return True
    dernier = (reference or "").rsplit("/", 1)[-1]
    if ":" not in dernier:
        return False
    etiquette = dernier.rsplit(":", 1)[1]
    if not etiquette or etiquette.lower() in FLOTTANTES:
        return False
    if re.match(r"^v?\d{1,3}(-|$)", etiquette):
        return False
    return any(c.isdigit() for c in etiquette)


def reference_epinglee(reference):
    """Une référence git nommée : étiquette, branche de version ou commit
    complet (40 caractères hexadécimaux).

    Un commit abrégé est refusé : « fetch origin <référence> » ne le
    résout pas. L'abrégé se reconnaît à 7 à 39 caractères hexadécimaux dont
    au moins une lettre, ce qui laisse passer une étiquette datée
    (« 20260101 »).
    """
    reference = (reference or "").strip()
    if not reference or reference.lower() in FLOTTANTES:
        return False
    abrege = re.match(r"^[0-9a-f]{7,39}$", reference) and re.search(
        r"[a-f]", reference
    )
    return not abrege


def exigence_epinglee(exigence):
    """« paquet==version » (extras admis) ; tout autre opérateur flotte."""
    return bool(_EXIGENCE.match(exigence or ""))


def etiquette_locale(cle, mode):
    """L'étiquette de l'image construite localement pour l'outil `cle`."""
    return f"erplibre/{cle}:{mode.version}"


def duree_secondes(texte):
    """« 30s », « 5m », « 1h », « 500ms » en secondes (float) ; None sinon."""
    trouve = _DUREE.match(str(texte or "").strip())
    if not trouve:
        return None
    nombre, unite = int(trouve.group(1)), trouve.group(2)
    return nombre * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[unite]


def images_outil(outil):
    """Les images de l'outil, sans doublon : service, conteneur, locale."""
    images = []
    if outil.service:
        images.extend(outil.service.images)
    for mode in outil.modes:
        if mode.TYPE == "conteneur":
            images.append(mode.image)
        elif mode.TYPE == "image_locale":
            images.append(etiquette_locale(outil.cle, mode))
    return tuple(dict.fromkeys(images))


def textes(outil):
    """Chaque Texte de la fiche, pour le contrôle des deux langues."""
    trouves = [outil.resume]
    if outil.note:
        trouves.append(outil.note)
    trouves += [q.texte for q in outil.options]
    trouves += [m.libelle for m in outil.modes if m.TYPE == "perso"]
    for mode in outil.modes:
        if mode.TYPE == "paquet":
            trouves += list(mode.notes.values())
    if outil.service:
        trouves += [
            p.question
            for p in outil.service.ports
            if isinstance(p.question, Texte)
        ]
        if outil.service.admin:
            trouves.append(outil.service.admin.indice)
        if outil.service.exposition:
            trouves.append(outil.service.exposition)
        if outil.service.indice_demarrage:
            trouves.append(outil.service.indice_demarrage)
    return trouves


def ports_defaut(outil):
    """[(variable, défaut)] des ports du service de l'outil."""
    if not outil.service:
        return []
    return [(p.variable, p.defaut) for p in outil.service.ports]


def _erreur_question(question):
    """La raison pour laquelle une Question est mal formée, ou « »."""
    if not _CLE.match(question.variable):
        return f"question variable {question.variable!r}"
    if question.type not in TYPES_QUESTION:
        return f"question type {question.type!r}"
    if question.type == "choix" and not question.choix:
        return f"question {question.variable}: choix without values"
    if question.type == "duree":
        for borne in (question.minimum, question.maximum):
            if borne is not None and duree_secondes(borne) is None:
                return f"question {question.variable}: bad duration {borne!r}"
    _, erreur = valider_option(question, question.defaut)
    if erreur:
        return f"question {question.variable}: default {erreur}"
    return ""


def _erreurs_mode(outil, mode):
    """Les raisons pour lesquelles un mode de la fiche est mal formé."""
    erreurs = []
    nom = f"{outil.cle}/{mode.nom}"
    if mode.TYPE == "binaire":
        if "{v}" not in mode.url and mode.version not in mode.url:
            erreurs.append(f"{nom}: url without {{v}}")
        if not mode.sha256:
            erreurs.append(f"{nom}: no sha256")
        for arch, somme in mode.sha256.items():
            if not _SHA256.match(somme or ""):
                erreurs.append(f"{nom}: sha256 of {arch} is not pinned")
        for arch in mode.archs.values():
            if arch not in mode.sha256:
                erreurs.append(f"{nom}: no sha256 for {arch}")
    elif mode.TYPE == "venv":
        if mode.python_max and tuple(mode.python_max) <= tuple(
            mode.python_min
        ):
            erreurs.append(f"{nom}: python_max not above python_min")
        for exigence in mode.exigences:
            if not exigence_epinglee(exigence):
                erreurs.append(f"{nom}: requirement not pinned {exigence!r}")
        if not mode.exigences:
            erreurs.append(f"{nom}: no requirement")
    elif mode.TYPE == "npm":
        if not _VERSION_NPM.match(mode.version or ""):
            erreurs.append(f"{nom}: version not pinned {mode.version!r}")
        for supplement in mode.supplements:
            if not _PAQUET_NPM.match(supplement):
                erreurs.append(f"{nom}: supplement not pinned {supplement!r}")
        if not mode.node_min:
            erreurs.append(f"{nom}: no node_min")
    elif mode.TYPE == "git":
        if mode.node_max and not mode.node_min:
            erreurs.append(f"{nom}: node_max without node_min")
        if not reference_epinglee(mode.reference):
            erreurs.append(f"{nom}: floating reference {mode.reference!r}")
        if not mode.depot.startswith("https://"):
            erreurs.append(f"{nom}: repository not in https")
    elif mode.TYPE == "gem":
        for gem in mode.gems:
            if len(gem) != 2 or not _VERSION_NPM.match(str(gem[1])):
                erreurs.append(f"{nom}: gem not pinned {gem!r}")
    elif mode.TYPE == "conteneur":
        if not image_epinglee(mode.image):
            erreurs.append(f"{nom}: image not pinned {mode.image!r}")
    elif mode.TYPE == "image_locale":
        if not mode.version or mode.version.lower() in FLOTTANTES:
            erreurs.append(f"{nom}: local image version not pinned")
    elif mode.TYPE == "perso":
        if not callable(mode.commandes) or not callable(mode.executable):
            erreurs.append(f"{nom}: commandes and executable must be callable")
    if mode.TYPE in ("npm", "git") and mode.node_max and mode.node_min:
        if tuple(mode.node_max) <= tuple(mode.node_min):
            erreurs.append(f"{nom}: node_max not above node_min")
    if mode.TYPE in ("conteneur", "image_locale"):
        erreurs += _erreurs_volumes(nom, mode)
        if not mode.reseau_hote and any(
            _RESEAU_HOTE.match(str(o)) for o in mode.options
        ):
            erreurs.append(f"{nom}: host network with reseau_hote=False")
    return erreurs


# Une option de « run » qui met le conteneur sur le réseau de l'hôte.
_RESEAU_HOTE = re.compile(r"^--(network|net)=host$")


def _erreurs_volumes(nom, mode):
    """Les défauts des volumes d'un mode conteneur : un nom simple hors de
    VOLUMES_RESERVES, monté sur un chemin absolu sans « .. », ni « : » ni
    « , », qui n'est ni la racine, ni dans le montage des rapports ou des
    scénarios, ni la destination d'un autre volume. Les chemins se
    comparent normalisés : « /reports/ » et « /reports/./x » sont bien
    dans les rapports."""
    erreurs = []
    reserves = [_chemin_conteneur(mode.rapports), "/scenarios"]
    vus = set()
    for sous, interieur in mode.volumes.items():
        if not _VOLUME.match(sous) or sous in VOLUMES_RESERVES:
            erreurs.append(f"{nom}: volume folder {sous!r}")
        brut = str(interieur or "")
        chemin = _chemin_conteneur(brut)
        if (
            not brut.startswith("/")
            or ".." in brut.split("/")
            or ":" in brut
            or "," in brut
            or chemin == "/"
            or any(_sous_chemin(chemin, r) for r in reserves)
        ):
            erreurs.append(f"{nom}: volume mount point {interieur!r}")
        elif chemin in vus:
            erreurs.append(f"{nom}: volume mount point {interieur!r} twice")
        vus.add(chemin)
    return erreurs


def _chemin_conteneur(chemin):
    """Le chemin absolu normalisé, sans « // » de tête ni « / » final."""
    return "/" + posixpath.normpath("/" + str(chemin or "")).lstrip("/")


def _sous_chemin(chemin, parent):
    """`chemin` est-il `parent` ou l'un de ses descendants ?"""
    return chemin == parent or chemin.startswith(parent.rstrip("/") + "/")


def valider_outil(outil):
    """Les défauts de la fiche, en phrases courtes ; [] si elle tient."""
    erreurs = []
    if not _CLE.match(outil.cle or ""):
        erreurs.append(f"key {outil.cle!r}")
    if outil.categorie not in CLES_CATEGORIES:
        erreurs.append(f"{outil.cle}: unknown category {outil.categorie!r}")
    if outil.genre not in GENRES:
        erreurs.append(f"{outil.cle}: unknown genre {outil.genre!r}")
    if outil.cible not in CIBLES:
        erreurs.append(f"{outil.cle}: unknown target {outil.cible!r}")
    if not licence_libre(outil.licence):
        erreurs.append(f"{outil.cle}: licence not free {outil.licence!r}")
    if not isinstance(outil.resume, Texte):
        erreurs.append(f"{outil.cle}: resume must be a Texte")
    for texte in textes(outil):
        if not isinstance(texte, Texte):
            erreurs.append(f"{outil.cle}: a text is not a Texte")
        elif not (texte.en or "").strip() or not (texte.fr or "").strip():
            erreurs.append(f"{outil.cle}: text missing a language {texte}")
    if "cli" in outil.genre and not outil.modes:
        erreurs.append(f"{outil.cle}: a cli needs at least one mode")
    if "service" in outil.genre and not outil.service:
        erreurs.append(f"{outil.cle}: a service genre needs a Service")
    if outil.service and "service" not in outil.genre:
        erreurs.append(f"{outil.cle}: a Service needs a service genre")
    noms = [m.nom for m in outil.modes]
    if len(noms) != len(set(noms)):
        erreurs.append(f"{outil.cle}: duplicate mode names {noms}")
    for mode in outil.modes:
        if not isinstance(mode, TYPES_MODE):
            erreurs.append(f"{outil.cle}: unknown mode type {mode!r}")
            continue
        erreurs += _erreurs_mode(outil, mode)
    for image in images_outil(outil):
        if image.startswith("erplibre/"):
            continue
        if not image_epinglee(image):
            erreurs.append(f"{outil.cle}: image not pinned {image!r}")
        licence = outil.licences_images.get(image, outil.licence)
        if not licence_libre(licence):
            erreurs.append(f"{outil.cle}: image licence not free {image}")
    for image in images_outil(outil):
        if _IMAGE_NAVIGATEUR_REFUSE.search(image):
            erreurs.append(f"{outil.cle}: image ships a browser {image}")
    if outil.navigateur:
        for mode in outil.modes:
            if (
                mode.TYPE == "conteneur"
                and mode.image not in IMAGES_NAVIGATEUR_REVUES
            ):
                erreurs.append(
                    f"{outil.cle}/{mode.nom}: a browser tool runs an"
                    " ImageLocale, not an unreviewed published image"
                )
    for question in outil.options:
        erreur = _erreur_question(question)
        if erreur:
            erreurs.append(f"{outil.cle}: {erreur}")
    if outil.categorie in CATEGORIES_INTRUSIVES and not outil.intrusif:
        erreurs.append(f"{outil.cle}: category {outil.categorie} is intrusive")
    if outil.intrusif and outil.cible not in CIBLES_INTRUSIVES:
        erreurs.append(
            f"{outil.cle}: an intrusive tool needs a host target, not"
            f" {outil.cible!r}"
        )
    if outil.menu is None and "cli" in outil.genre and not outil.arguments:
        erreurs.append(f"{outil.cle}: a generic cli needs arguments()")
    for hook in ("arguments", "fichiers", "apres"):
        valeur = getattr(outil, hook)
        if valeur is not None and not callable(valeur):
            erreurs.append(f"{outil.cle}: {hook} must be callable")
    if outil.service:
        service = outil.service
        if not service.projet.startswith("erplibre_"):
            erreurs.append(f"{outil.cle}: project must start with erplibre_")
        if not _VARIABLE.match(service.bind or ""):
            erreurs.append(f"{outil.cle}: bind variable {service.bind!r}")
        variables = [p.variable for p in service.ports]
        if service.port_web not in variables:
            erreurs.append(f"{outil.cle}: port_web is not one of the ports")
        for port in service.ports:
            if not _VARIABLE.match(port.variable):
                erreurs.append(f"{outil.cle}: port variable {port.variable}")
            if not 1024 <= port.defaut <= 65535:
                erreurs.append(f"{outil.cle}: default port {port.defaut}")
        for secret in service.secrets:
            if not _VARIABLE.match(secret.variable) or secret.longueur < 16:
                erreurs.append(f"{outil.cle}: secret {secret.variable}")
        if not service.sonde.startswith("/"):
            erreurs.append(f"{outil.cle}: probe path must start with /")
        for secret in service.secrets:
            if secret.alphabet not in ALPHABETS_SECRET:
                erreurs.append(
                    f"{outil.cle}: secret alphabet {secret.alphabet!r}"
                )
        locales = [i for i in service.images if i.startswith("erplibre/")]
        attendue = (
            etiquette_locale(outil.cle, service.image_locale)
            if service.image_locale
            else None
        )
        if attendue and attendue not in service.images:
            erreurs.append(f"{outil.cle}: image_locale not in images")
        for image in locales:
            if image != attendue:
                erreurs.append(
                    f"{outil.cle}: {image} is built by nothing (image_locale)"
                )
        if outil.intrusif and not service.exposition_confirmee:
            erreurs.append(
                f"{outil.cle}: an intrusive service needs exposition_confirmee"
            )
    for extension in outil.scenarios:
        if not _EXTENSION.match(extension):
            erreurs.append(f"{outil.cle}: scenario extension {extension!r}")
    erreurs += _erreurs_lancement(outil)
    return erreurs


def _erreurs_lancement(outil):
    """Les défauts des champs qui règlent le lancement : codes de constat,
    sorties capturées, durée maximale."""
    erreurs = []
    for code in outil.codes_constat:
        if not isinstance(code, int) or not 1 <= code <= 255:
            erreurs.append(f"{outil.cle}: codes_constat {code!r}")
        elif code == CODE_DUREE_MAX and outil.duree_max:
            erreurs.append(
                f"{outil.cle}: codes_constat takes the timeout code"
            )
    for champ in ("sortie_standard", "erreurs_standard"):
        extension = getattr(outil, champ)
        if extension is not None and not _EXTENSION.match(extension):
            erreurs.append(f"{outil.cle}: {champ} {extension!r}")
    if outil.erreurs_standard and not outil.sortie_standard:
        erreurs.append(f"{outil.cle}: erreurs_standard needs sortie_standard")
    if (
        outil.sortie_standard
        and outil.sortie_standard == outil.erreurs_standard
    ):
        erreurs.append(f"{outil.cle}: stdout and stderr share a file")
    if outil.duree_max is not None:
        questions = {q.variable: q for q in outil.options}
        question = questions.get(outil.duree_max)
        if question is None or question.type != "duree":
            erreurs.append(
                f"{outil.cle}: duree_max must name a duration question"
            )
    return erreurs


# ----------------------------------------------------------------------
# Les options


def _oui_non(texte):
    """True, False, ou None si `texte` n'est ni oui ni non."""
    if isinstance(texte, bool):
        return texte
    texte = str(texte or "").strip().lower()
    if texte in ("y", "yes", "o", "oui", "true", "1"):
        return True
    if texte in ("n", "no", "non", "false", "0"):
        return False
    return None


def valider_option(question, texte):
    """(valeur, « ») si `texte` répond à `question`, sinon (None, code).

    Codes : « nombre », « petit », « grand », « duree », « choix »,
    « texte », « tiret », « bool » ; le menu les traduit. Une durée garde sa
    forme écrite (« 30s »), comparée en secondes aux bornes. Un « texte »
    qui commence par « - » est refusé : passé seul en argument, l'outil le
    lirait comme une de ses options.
    """
    if question.type == "int":
        try:
            valeur = int(str(texte).strip())
        except ValueError:
            return None, "nombre"
        if question.minimum is not None and valeur < question.minimum:
            return None, "petit"
        if question.maximum is not None and valeur > question.maximum:
            return None, "grand"
        return valeur, ""
    if question.type == "duree":
        valeur = str(texte or "").strip()
        secondes = duree_secondes(valeur)
        if secondes is None:
            return None, "duree"
        if question.minimum is not None and secondes < duree_secondes(
            question.minimum
        ):
            return None, "petit"
        if question.maximum is not None and secondes > duree_secondes(
            question.maximum
        ):
            return None, "grand"
        return valeur, ""
    if question.type == "choix":
        valeur = str(texte or "").strip()
        return (valeur, "") if valeur in question.choix else (None, "choix")
    if question.type == "bool":
        valeur = _oui_non(texte)
        return (valeur, "") if valeur is not None else (None, "bool")
    valeur = str(texte if texte is not None else "")
    if len(valeur) > 500 or any(ord(c) < 32 or ord(c) == 127 for c in valeur):
        return None, "texte"
    if valeur.startswith("-"):
        return None, "tiret"
    return valeur, ""


def defauts(outil):
    """{variable: défaut} des options de l'outil."""
    return {q.variable: q.defaut for q in outil.options}


def plafonner(outil, options):
    """Les options de l'outil ramenées dans leurs bornes ; pure.

    Seules les variables déclarées passent ; une absente ou invalide prend
    son défaut. Un entier ou une durée hors bornes prend la borne : c'est
    le plafond qui s'applique, même à une valeur rejouée sans question.
    """
    rendu = {}
    for question in outil.options:
        valeur = (options or {}).get(question.variable, question.defaut)
        if question.type == "int":
            try:
                valeur = int(valeur)
            except (TypeError, ValueError):
                valeur = question.defaut
            if question.minimum is not None:
                valeur = max(valeur, question.minimum)
            if question.maximum is not None:
                valeur = min(valeur, question.maximum)
        elif question.type == "duree":
            secondes = duree_secondes(valeur)
            if secondes is None:
                valeur, secondes = (
                    question.defaut,
                    duree_secondes(question.defaut),
                )
            if question.maximum is not None and secondes > duree_secondes(
                question.maximum
            ):
                valeur = question.maximum
            elif question.minimum is not None and secondes < duree_secondes(
                question.minimum
            ):
                valeur = question.minimum
        else:
            valeur, erreur = valider_option(question, valeur)
            if erreur:
                valeur = question.defaut
        rendu[question.variable] = valeur
    return rendu
