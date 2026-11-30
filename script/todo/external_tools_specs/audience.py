#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Catégorie « Audience et surveillance (vos propres sites) ».

Ports par défaut : 4800 à 4899 (PLAGES_PORTS["audience"]).

Six outils, dont cinq services compose et un outil en ligne de commande :

- Matomo, Plausible CE et Umami mesurent l'audience d'un site que l'on
  exploite, par un traceur qu'on y pose ; aucun n'analyse une URL ;
- GoAccess lit un journal d'accès (cible « fichier ») et en tire un rapport
  HTML et JSON ;
- Uptime Kuma sonde à intervalle régulier les adresses qu'on lui donne ;
- changedetection.io relève les changements des pages qu'on surveille.

Chaque interface écoute par défaut sur 127.0.0.1. Celles qui restent
ouvertes tant qu'un premier compte n'existe pas (assistant de Matomo,
inscription de Plausible, compte par défaut d'Umami, assistant d'Uptime
Kuma, changedetection.io sans mot de passe) portent `exposition_confirmee` :
les exposer au réseau se confirme, avec le danger propre à chacune.
"""

import json
from urllib.parse import urlsplit

from script.todo import external_tools as et
from script.todo.external_tools_spec import (
    Admin,
    Conteneur,
    Outil,
    Paquet,
    Port,
    Question,
    Secret,
    Service,
    Texte,
    Version,
)

# Les images de chaque pile, épinglées. Plausible n'est jamais déployé sous
# v3.2.2 : les versions v2.1.0 à v3.2.1 portent une exécution de code à
# distance que v3.2.2 corrige (test_external_tools_audience le vérifie).
IMAGE_MATOMO = "docker.io/library/matomo:6.0.0-apache"
IMAGE_MARIADB = "docker.io/library/mariadb:12.3.4"
IMAGE_PLAUSIBLE = "ghcr.io/plausible/community-edition:v3.2.2"
PLAUSIBLE_MINIMUM = (3, 2, 2)
IMAGE_PLAUSIBLE_PG = "docker.io/library/postgres:16.16-alpine"
IMAGE_CLICKHOUSE = "docker.io/clickhouse/clickhouse-server:24.12.6.70-alpine"
IMAGE_UMAMI = "ghcr.io/umami-software/umami:3.5.0"
IMAGE_UMAMI_PG = "docker.io/library/postgres:15.20-alpine"
IMAGE_GOACCESS = "docker.io/allinurl/goaccess:1.12"
# La variante « slim » n'embarque ni MariaDB ni navigateur : la première
# sonde « navigateur » fait installer le Chromium de Debian par apt dans le
# conteneur, couche perdue quand il est recréé.
IMAGE_UPTIME_KUMA = "docker.io/louislam/uptime-kuma:2.5.12-slim"
IMAGE_CHANGEDETECTION = "ghcr.io/dgtlmoon/changedetection.io:0.70.4"

# Les formats de journal prédéfinis de GoAccess proposés, le premier par
# défaut : celui d'Apache et de nginx. Tous existent dès GoAccess 1.5, le
# minimum de la fiche. TRAEFIKCLF, venu en 1.9, n'en est pas : un paquet de
# distribution entre 1.5 et 1.8 passe le contrôle de version et le refuse.
FORMATS_GOACCESS = (
    "COMBINED",
    "VCOMBINED",
    "COMMON",
    "VCOMMON",
    "W3C",
    "CADDY",
    "CLOUDFRONT",
    "AWSELB",
    "SQUID",
)

# Les hôtes qu'une URL calculée par le déploiement peut porter : une URL de
# base dont l'hôte est ailleurs a été posée par l'opérateur et se garde.
_HOTES_CALCULES = ("127.0.0.1", "localhost", "0.0.0.0")

_PORT_WEB = Texte(
    en="Host port of the web interface",
    fr="Port de l'interface web sur l'hôte",
)


def url_publique(contexte, variable, bind, port):
    """L'URL de base du service, pour la variable `variable` du .env.

    `contexte` est celui que le déploiement passe à Service.env :
    « interface », « url » (http://<adresse cliente>:<port>/) et « ancien »
    (le .env précédent) ; `bind` et `port` nomment les variables de
    l'interface et du port web. L'URL calculée suit l'interface et le port
    à chaque déploiement. Une valeur précédente se garde quand elle vient
    de l'opérateur (un nom public derrière un mandataire inverse) : son
    hôte n'est ni une boucle locale ni l'interface liée, et elle diffère de
    l'URL que le .env précédent aurait calculée, sans quoi un service
    ramené d'une interface du réseau vers la boucle locale garderait
    l'ancienne adresse. Rendue sans « / » final.
    """
    calculee = (contexte.get("url") or "").rstrip("/")
    ancien = contexte.get("ancien") or {}
    ancienne = ancien.get(variable, "").strip().rstrip("/")
    if not ancienne:
        return calculee
    try:
        hote = urlsplit(ancienne).hostname
    except ValueError:
        return calculee
    if not hote or hote in (*_HOTES_CALCULES, contexte.get("interface")):
        return calculee
    ancien_port = (ancien.get(port) or "").strip()
    if ancien_port:
        ancien_hote = et.adresse_cliente((ancien.get(bind) or "").strip())
        if ancienne == f"http://{ancien_hote}:{ancien_port}":
            return calculee
    return ancienne


# ----------------------------------------------------------------------
# Matomo


MATOMO = Outil(
    cle="matomo",
    libelle="Matomo",
    icone="📊",
    resume=Texte(
        en="Web analytics of your own sites (tracker or log import)",
        fr="Mesure d'audience de vos sites (traceur ou import de journaux)",
    ),
    categorie="audience",
    rang=10,
    genre="service",
    licence="GPL-3.0-or-later",
    cible="aucune",
    licences_images={IMAGE_MARIADB: "GPL-2.0-only"},
    note=Texte(
        en="Visitor addresses are personal data: enable IP anonymisation"
        " in Matomo, and only track sites you operate.",
        fr="Les adresses des visiteurs sont des données personnelles :"
        " activer l'anonymisation des IP dans Matomo, et ne mesurer que"
        " vos propres sites.",
    ),
    service=Service(
        projet="erplibre_matomo",
        images=(IMAGE_MATOMO, IMAGE_MARIADB),
        bind="MATOMO_BIND",
        ports=(Port("MATOMO_PORT", 4800, _PORT_WEB),),
        port_web="MATOMO_PORT",
        sonde="/",
        delai_pret=300,
        secrets=(
            Secret("MATOMO_DB_PASSWORD"),
            Secret("MATOMO_DB_ROOT_PASSWORD"),
        ),
        admin=Admin(
            indice=Texte(
                en="Finish the installation wizard now: until the super"
                " user exists, whoever reaches the page creates it. The"
                " database step is prefilled (server db, user matomo).",
                fr="Terminer l'assistant d'installation tout de suite :"
                " tant que le super-utilisateur n'existe pas, le premier"
                " qui joint la page le crée. L'étape de la base est"
                " préremplie (serveur db, compte matomo).",
            )
        ),
        exposition_confirmee=True,
        exposition=Texte(
            en="Until its wizard is finished, anyone who reaches it creates"
            " the super user and reads the database settings.",
            fr="Tant que son assistant n'est pas terminé, quiconque la"
            " joint crée le super-utilisateur et lit les réglages de la"
            " base.",
        ),
    ),
    depot="https://github.com/matomo-org/matomo",
)


# ----------------------------------------------------------------------
# Plausible CE


def _plausible_env(contexte):
    """BASE_URL de Plausible : l'adresse que les navigateurs joignent.

    Plausible s'en sert pour ses liens et pour refuser les WebSocket d'une
    autre origine : une valeur fausse casse les tableaux de bord en direct.
    """
    return {
        "PLAUSIBLE_BASE_URL": url_publique(
            contexte, "PLAUSIBLE_BASE_URL", "PLAUSIBLE_BIND", "PLAUSIBLE_PORT"
        )
    }


PLAUSIBLE = Outil(
    cle="plausible",
    libelle="Plausible CE",
    icone="🌿",
    resume=Texte(
        en="Lightweight cookieless analytics of your own sites",
        fr="Mesure d'audience légère, sans cookie, de vos sites",
    ),
    categorie="audience",
    rang=20,
    genre="service",
    licence="AGPL-3.0-or-later",
    cible="aucune",
    licences_images={
        IMAGE_PLAUSIBLE_PG: "PostgreSQL",
        IMAGE_CLICKHOUSE: "Apache-2.0",
    },
    note=Texte(
        en="ClickHouse wants about 2 GB of RAM and a CPU with SSE 4.2 (or"
        " NEON). BASE_URL follows the interface and port at each"
        " deployment, unless the .env carries a public address.",
        fr="ClickHouse demande environ 2 Go de mémoire et un processeur"
        " SSE 4.2 (ou NEON). BASE_URL suit l'interface et le port à chaque"
        " déploiement, sauf si le .env porte une adresse publique.",
    ),
    service=Service(
        projet="erplibre_plausible",
        images=(IMAGE_PLAUSIBLE, IMAGE_PLAUSIBLE_PG, IMAGE_CLICKHOUSE),
        bind="PLAUSIBLE_BIND",
        ports=(Port("PLAUSIBLE_PORT", 4810, _PORT_WEB),),
        port_web="PLAUSIBLE_PORT",
        sonde="/api/health",
        delai_pret=300,
        secrets=(
            Secret("PLAUSIBLE_SECRET_KEY_BASE", 64),
            Secret("PLAUSIBLE_DB_PASSWORD"),
        ),
        admin=Admin(
            indice=Texte(
                en="Register the first account now: it owns the instance,"
                " and registration then closes to invitations.",
                fr="Créer le premier compte tout de suite : il possède"
                " l'instance, puis l'inscription se ferme aux invitations.",
            )
        ),
        exposition_confirmee=True,
        exposition=Texte(
            en="Until the first account exists, anyone who reaches it"
            " registers and owns the instance.",
            fr="Tant que le premier compte n'existe pas, quiconque la joint"
            " s'inscrit et possède l'instance.",
        ),
        env=_plausible_env,
    ),
    depot="https://github.com/plausible/community-edition",
)


# ----------------------------------------------------------------------
# Umami


UMAMI = Outil(
    cle="umami",
    libelle="Umami",
    icone="📈",
    resume=Texte(
        en="Privacy-friendly web analytics of your own sites",
        fr="Mesure d'audience respectueuse de vos sites",
    ),
    categorie="audience",
    rang=30,
    genre="service",
    licence="MIT",
    cible="aucune",
    licences_images={IMAGE_UMAMI_PG: "PostgreSQL"},
    service=Service(
        projet="erplibre_umami",
        images=(IMAGE_UMAMI, IMAGE_UMAMI_PG),
        bind="UMAMI_BIND",
        ports=(Port("UMAMI_PORT", 4820, _PORT_WEB),),
        port_web="UMAMI_PORT",
        sonde="/api/heartbeat",
        delai_pret=240,
        # UMAMI_2FA_KEY : la clé de chiffrement de la double
        # authentification, qu'Umami n'accepte qu'en 64 caractères
        # hexadécimaux.
        secrets=(
            Secret("UMAMI_DB_PASSWORD"),
            Secret("UMAMI_APP_SECRET", 64),
            Secret("UMAMI_2FA_KEY", 64, "hex"),
        ),
        admin=Admin(
            indice=Texte(
                en="First login: admin / umami. Umami asks to change the"
                " password at once; until then, anyone who reaches the"
                " page logs in as administrator.",
                fr="Première connexion : admin / umami. Umami demande aussitôt"
                " de changer le mot de passe ; d'ici là, quiconque joint la"
                " page entre en administrateur.",
            ),
            compte="admin",
        ),
        exposition_confirmee=True,
        exposition=Texte(
            en="Until the default password admin / umami is changed,"
            " anyone who reaches it logs in as administrator.",
            fr="Tant que le mot de passe par défaut admin / umami n'est pas"
            " changé, quiconque la joint entre en administrateur.",
        ),
    ),
    depot="https://github.com/umami-software/umami",
)


# ----------------------------------------------------------------------
# GoAccess


def _goaccess_arguments(ctx):
    """goaccess <journal> au format choisi, rapports HTML et JSON.

    « --no-global-config » écarte le goaccess.conf du système, qui
    changerait le format ou les sorties d'une machine à l'autre.
    """
    args = [
        ctx.cible,
        f"--log-format={ctx.options['format']}",
        "--no-global-config",
        "--json-pretty-print",
        "-o",
        ctx.sortie(".html"),
        "-o",
        ctx.sortie(".json"),
    ]
    if ctx.options.get("anonymiser"):
        args.append("--anonymize-ip")
    if ctx.options.get("robots"):
        args.append("--ignore-crawlers")
    return args, {}


def _goaccess_apres(ctx, code):
    """Le bilan lu dans le rapport JSON : requêtes, visiteurs, période.

    GoAccess qui ne reconnaît pas le format du journal sort en code 1 sans
    écrire de rapport : un code non nul sans rapport lisible désigne le
    format choisi. Un rapport dont aucune requête n'est valide aussi. Code
    nul et rapport absent ou illisible : [].
    """
    try:
        with open(ctx.souche + ".json", encoding="utf-8") as fichier:
            general = json.load(fichier)["general"]
        total = int(general.get("total_requests", 0))
        valides = int(general.get("valid_requests", 0))
        visiteurs = int(general.get("unique_visitors", 0))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return [_goaccess_format(ctx)] if code else []
    lignes = [
        ctx.dire(
            Texte(
                en="Requests: {valides} valid of {total}, unique visitors:"
                " {visiteurs}",
                fr="Requêtes : {valides} valides sur {total}, visiteurs"
                " uniques : {visiteurs}",
            ),
            valides=valides,
            total=total,
            visiteurs=visiteurs,
        )
    ]
    debut, fin = general.get("start_date"), general.get("end_date")
    if debut and fin:
        lignes.append(
            ctx.dire(
                Texte(
                    en="Period: {debut} to {fin}",
                    fr="Période : {debut} au {fin}",
                ),
                debut=debut,
                fin=fin,
            )
        )
    if total and not valides:
        lignes.append(_goaccess_format(ctx))
    return lignes


def _goaccess_format(ctx):
    """La ligne qui désigne le format choisi comme cause probable."""
    return ctx.dire(
        Texte(
            en="No valid request: the log is probably not in the {format}"
            " format.",
            fr="Aucune requête valide : le journal n'est sans doute pas au"
            " format {format}.",
        ),
        format=ctx.options.get("format", "?"),
    )


GOACCESS = Outil(
    cle="goaccess",
    libelle="GoAccess",
    icone="📜",
    resume=Texte(
        en="Report from a web server access log",
        fr="Rapport d'un journal d'accès de serveur web",
    ),
    categorie="audience",
    rang=40,
    genre="cli",
    licence="MIT",
    cible="fichier",
    modes=(
        Paquet(binaires=("goaccess",), commun={"goaccess": "goaccess"}),
        Conteneur(image=IMAGE_GOACCESS),
    ),
    version=Version(("--version",), r"GoAccess - (\d+)\.(\d+)", (1, 5)),
    options=(
        Question(
            "format",
            Texte(en="Log format", fr="Format du journal"),
            "choix",
            FORMATS_GOACCESS[0],
            choix=FORMATS_GOACCESS,
        ),
        Question(
            "anonymiser",
            Texte(
                en="Anonymise visitor addresses in the report",
                fr="Anonymiser les adresses des visiteurs dans le rapport",
            ),
            "bool",
            True,
        ),
        Question(
            "robots",
            Texte(en="Ignore crawlers", fr="Ignorer les robots d'indexation"),
            "bool",
            False,
        ),
    ),
    arguments=_goaccess_arguments,
    apres=_goaccess_apres,
    rapports=(".html", ".json"),
    note=Texte(
        en="The log holds visitor addresses: the reports stay in the"
        " private folder.",
        fr="Le journal porte les adresses des visiteurs : les rapports"
        " restent dans le dossier privé.",
    ),
    depot="https://github.com/allinurl/goaccess",
)


# ----------------------------------------------------------------------
# Uptime Kuma


UPTIME_KUMA = Outil(
    cle="uptime_kuma",
    libelle="Uptime Kuma",
    icone="🟢",
    resume=Texte(
        en="Availability monitoring of your sites and services",
        fr="Surveillance de disponibilité de vos sites et services",
    ),
    categorie="audience",
    rang=50,
    genre="service",
    licence="MIT",
    cible="aucune",
    note=Texte(
        en="Its monitors probe their targets at every interval: monitor"
        " only hosts you own or may probe. The first browser monitor makes"
        " it install Debian Chromium inside the container (network, several"
        " hundred MB, lost when the container is recreated).",
        fr="Ses sondes interrogent leurs cibles à chaque intervalle : ne"
        " surveiller que des hôtes à soi ou qu'on a le droit de sonder. La"
        " première sonde « navigateur » lui fait installer le Chromium de"
        " Debian dans le conteneur (réseau, plusieurs centaines de Mo,"
        " perdus quand le conteneur est recréé).",
    ),
    service=Service(
        projet="erplibre_uptime_kuma",
        images=(IMAGE_UPTIME_KUMA,),
        bind="UPTIME_KUMA_BIND",
        ports=(Port("UPTIME_KUMA_PORT", 4830, _PORT_WEB),),
        port_web="UPTIME_KUMA_PORT",
        sonde="/api/entry-page",
        delai_pret=180,
        admin=Admin(
            indice=Texte(
                en="Create the administrator account now in the setup"
                " wizard: whoever reaches it first claims it.",
                fr="Créer le compte administrateur tout de suite dans"
                " l'assistant : le premier qui le joint le prend.",
            )
        ),
        exposition_confirmee=True,
        exposition=Texte(
            en="Until its setup wizard is finished, anyone who reaches it"
            " creates the administrator and probes from this machine.",
            fr="Tant que son assistant n'est pas terminé, quiconque la joint"
            " crée l'administrateur et sonde depuis cette machine.",
        ),
    ),
    depot="https://github.com/louislam/uptime-kuma",
)


# ----------------------------------------------------------------------
# changedetection.io


def _changedetection_env(contexte):
    """BASE_URL de changedetection.io : les liens de ses notifications."""
    return {
        "CHANGEDETECTION_BASE_URL": url_publique(
            contexte,
            "CHANGEDETECTION_BASE_URL",
            "CHANGEDETECTION_BIND",
            "CHANGEDETECTION_PORT",
        )
    }


CHANGEDETECTION = Outil(
    cle="changedetection",
    libelle="changedetection.io",
    icone="🔔",
    resume=Texte(
        en="Watch pages of your sites for changes",
        fr="Surveillance des changements des pages de vos sites",
    ),
    categorie="audience",
    rang=60,
    genre="service",
    licence="Apache-2.0",
    cible="aucune",
    note=Texte(
        en="Plain HTTP fetcher only: the published browser companions ship"
        " Google Chrome or carry no licence. Watch only pages you may"
        " fetch on a schedule.",
        fr="Récupération HTTP simple seulement : les navigateurs compagnons"
        " publiés embarquent Google Chrome ou n'ont pas de licence. Ne"
        " surveiller que des pages qu'on a le droit de relever.",
    ),
    service=Service(
        projet="erplibre_changedetection",
        images=(IMAGE_CHANGEDETECTION,),
        bind="CHANGEDETECTION_BIND",
        ports=(Port("CHANGEDETECTION_PORT", 4840, _PORT_WEB),),
        port_web="CHANGEDETECTION_PORT",
        sonde="/",
        delai_pret=180,
        admin=Admin(
            indice=Texte(
                en="Set a password now in Settings: the interface is open"
                " until then.",
                fr="Poser un mot de passe tout de suite dans Settings :"
                " l'interface reste ouverte d'ici là.",
            )
        ),
        exposition_confirmee=True,
        exposition=Texte(
            en="Without a password, anyone who reaches it reads the watched"
            " pages and makes this machine fetch any address.",
            fr="Sans mot de passe, quiconque la joint lit les pages"
            " surveillées et fait chercher n'importe quelle adresse par"
            " cette machine.",
        ),
        env=_changedetection_env,
    ),
    depot="https://github.com/dgtlmoon/changedetection.io",
)


OUTILS_CATEGORIE = [
    MATOMO,
    PLAUSIBLE,
    UMAMI,
    GOACCESS,
    UPTIME_KUMA,
    CHANGEDETECTION,
]
