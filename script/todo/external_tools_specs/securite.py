#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Catégorie « Sécurité active (cibles autorisées) ».

Ports par défaut : 4600 à 4699 (PLAGES_PORTS["securite"]). Aucun outil de
la catégorie ne sert d'interface web : le bloc reste libre.

Chaque fiche porte intrusif=True : la garde (hôte retapé, plafonds,
consentement écrit) précède chaque lancement.

Trois outils, et ce que chacun s'interdit :

- ZAP tourne dans son image STABLE, épinglée par son étiquette datée. Le
  défaut est zap-baseline.py (exploration puis règles passives) ;
  zap-full-scan.py (attaques) se choisit. « -silent » coupe tout appel au
  serveur de mises à jour de ZAP : seules les règles de l'image servent.
  Webswing, l'interface graphique de l'image, ne démarre jamais ;
- Wapiti renvoie ses charges de rappel vers un domaine « .invalid », qui
  ne se résout jamais, n'envoie aucun rapport de plantage, et ne lance
  jamais ssrf, xxe, log4shell ni nikto, dont la détection passe par un
  serveur tiers ou une base non libre ;
- Nuclei tourne sans interactsh (aucun rappel vers un serveur public),
  sans les modèles « dos » et « fuzz », à débit plafonné. Ses modèles
  vivent dans le dossier privé de l'outil, en local comme en conteneur.

Dans un conteneur, 127.0.0.1 désigne le conteneur lui-même. Celui de ZAP
ne partage jamais le réseau de l'hôte (reseau_hote=False) : le scan actif
y ouvre l'API de ZAP sans clé sur toutes ses interfaces, que
« --network=host » publierait sur celles de l'hôte. Wapiti et Nuclei
n'écoutent rien : pour une cible en boucle locale, le moteur leur propose
le réseau de l'hôte.
"""

import json
import os

from script.todo.external_tools_spec import (
    Binaire,
    Conteneur,
    ImageLocale,
    Outil,
    Paquet,
    Question,
    Texte,
    Venv,
    Version,
    duree_secondes,
)

# Les familles de paquets, pour dire laquelle empaquette un outil.
FAMILLES = ("apt-get", "dnf", "pacman", "zypper")


def _seulement(famille, paquet):
    """par_famille d'un outil empaqueté par la seule `famille`, sous le nom
    logique et le nom de paquet `paquet`."""
    return {f: ({paquet: paquet} if f == famille else None) for f in FAMILLES}


def _lire_json(chemin):
    """Le JSON de `chemin`, ou None s'il manque ou ne se lit pas."""
    try:
        with open(chemin, encoding="utf-8") as fichier:
            return json.load(fichier)
    except (OSError, ValueError):
        return None


def _home(ctx):
    """Le HOME de l'outil : un dossier privé en local, /tmp en conteneur.

    Rien ne s'écrit ainsi dans le HOME de l'opérateur, ni dans celui de
    l'image, qui appartient à son propre compte.
    """
    if ctx.conteneur:
        return "/tmp"
    return os.path.join(ctx.dossier, "home")


# ----------------------------------------------------------------------
# OWASP ZAP

ZAP_VERSION = "2.17.0"
# L'étiquette datée de l'image stable : « 2.17.0 » est reconstruite chaque
# mois, la date ne bouge plus.
IMAGE_ZAP = "ghcr.io/zaproxy/zaproxy:20261103-stable"
# Le dossier de travail des scripts empaquetés : ils y lisent et écrivent
# chaque fichier nommé en argument.
ZAP_TRAVAIL = "/zap/wrk"
# Le dossier personnel de ZAP dans le conteneur (« -dir ») : sous /tmp,
# inscriptible par tout compte, là où /home/zap et /zap n'appartiennent
# qu'à l'uid 1000 de l'image. Le répertoire courant (« zap.out » s'y écrit)
# et HOME (zap-baseline.py y écrit son plan zap.yaml) valent /tmp pour la
# même raison : sous --userns=keep-id, le compte de l'hôte garde son uid,
# et HOME resterait sinon celui de l'image.
ZAP_DOSSIER_CONTENEUR = "/tmp/zap"
ZAP_SCRIPTS = {"passive": "zap-baseline.py", "active": "zap-full-scan.py"}
# Les threads de l'analyse active par hôte : fixés ici, ils ne suivent pas
# le défaut de l'image.
ZAP_THREADS = 2
# L'attente plafonnée de la fin des règles passives, en minutes.
ZAP_ATTENTE_PASSIVE = 10
# Le libellé de chaque niveau de risque du rapport JSON (« riskcode »),
# celui que porte le rapport HTML.
ZAP_RISQUES = (
    ("3", "High"),
    ("2", "Medium"),
    ("1", "Low"),
    ("0", "Informational"),
)


def _zap_plan(ctx):
    """Le plan du cadre d'automatisation de ZAP pour le mode local : un
    dictionnaire, écrit en JSON (le YAML de ZAP lit le JSON).

    Exploration plafonnée, analyse active si elle est choisie, attente des
    règles passives, puis les rapports HTML et JSON à côté de la souche.
    """
    nom = os.path.basename(ctx.sortie(""))
    dossier = os.path.dirname(ctx.sortie(""))
    taches = [
        {
            "type": "spider",
            "parameters": {
                "context": "cible",
                "maxDuration": ctx.options["exploration"],
            },
        }
    ]
    if ctx.options["analyse"] == "active":
        taches.append(
            {
                "type": "activeScan",
                "parameters": {
                    "context": "cible",
                    "maxScanDurationInMins": ctx.options["attaque"],
                    "threadPerHost": ZAP_THREADS,
                },
            }
        )
    taches.append(
        {
            "type": "passiveScan-wait",
            "parameters": {"maxDuration": ZAP_ATTENTE_PASSIVE},
        }
    )
    for gabarit, extension in (
        ("traditional-html", ".html"),
        ("traditional-json", ".json"),
    ):
        taches.append(
            {
                "type": "report",
                "parameters": {
                    "template": gabarit,
                    "reportDir": dossier,
                    "reportFile": nom + extension,
                },
            }
        )
    return {
        "env": {
            "contexts": [{"name": "cible", "urls": [ctx.cible]}],
            "parameters": {
                "failOnError": True,
                "failOnWarning": False,
                "progressToStdout": True,
            },
        },
        "jobs": taches,
    }


def _zap_fichiers(ctx):
    """Le plan généré, pour le mode local seulement : en conteneur, les
    scripts empaquetés n'en lisent aucun."""
    if ctx.conteneur:
        return {}
    return {"plan.yaml": json.dumps(_zap_plan(ctx), indent=2) + "\n"}


def _zap_environnement(ctx):
    """Les variables de ZAP : HOME (voir _home), puis celles qu'un plan de
    l'opérateur cite en ${…} : la cible, le dossier des rapports et le nom
    de la souche."""
    return {
        "HOME": _home(ctx),
        "ZAP_CIBLE": ctx.cible,
        "ZAP_RAPPORTS": os.path.dirname(ctx.sortie("")),
        "ZAP_SOUCHE": os.path.basename(ctx.sortie("")),
    }


def _zap_options_zap(ctx):
    """Les options de ZAP lui-même, que les scripts empaquetés reçoivent
    par « -z » : sans appel au serveur de mises à jour, dossier personnel
    sous /tmp, et la durée de l'analyse active plafonnée."""
    options = ["-silent", "-dir", ZAP_DOSSIER_CONTENEUR]
    if ctx.options["analyse"] == "active":
        options += [
            "-config",
            f"scanner.maxScanDurationInMins={ctx.options['attaque']}",
            "-config",
            f"scanner.threadPerHost={ZAP_THREADS}",
        ]
    return " ".join(options)


def _zap_arguments(ctx):
    """(arguments, variables) de ZAP.

    Plan de l'opérateur : « -cmd -autorun » sur ce plan, dans les deux
    modes. Sinon, en conteneur : le script empaqueté de l'analyse choisie,
    les rapports nommés relativement à /zap/wrk, « -I » pour qu'un simple
    avertissement ne rende pas un code d'échec. En local : le plan généré.
    """
    env = _zap_environnement(ctx)
    dossier_zap = ZAP_DOSSIER_CONTENEUR if ctx.conteneur else _home(ctx)
    if ctx.scenario or not ctx.conteneur:
        plan = ctx.scenario or ctx.fichier("plan.yaml")
        prefixe = ["zap.sh"] if ctx.conteneur else []
        return (
            prefixe
            + ["-cmd", "-silent", "-dir", dossier_zap, "-autorun", plan],
            env,
        )
    nom = os.path.basename(ctx.sortie(""))
    return (
        [
            ZAP_SCRIPTS[ctx.options["analyse"]],
            "-t",
            ctx.cible,
            "-m",
            str(ctx.options["exploration"]),
            "-r",
            nom + ".html",
            "-J",
            nom + ".json",
            "-w",
            nom + ".md",
            "-I",
            "-z",
            _zap_options_zap(ctx),
        ],
        env,
    )


def _zap_apres(ctx, code):
    """Le compte des alertes par niveau de risque, lu dans le rapport
    JSON ; [] sans rapport lisible."""
    rapport = _lire_json(ctx.souche + ".json")
    if not isinstance(rapport, dict):
        return []
    comptes = {code_risque: 0 for code_risque, _ in ZAP_RISQUES}
    try:
        for site in rapport.get("site") or []:
            for alerte in site.get("alerts") or []:
                risque = str(alerte.get("riskcode"))
                if risque in comptes:
                    comptes[risque] += 1
    except (AttributeError, TypeError):
        return []
    detail = ", ".join(
        f"{libelle}: {comptes[code_risque]}"
        for code_risque, libelle in ZAP_RISQUES
    )
    return [f"ZAP — {detail}"]


ZAP = Outil(
    cle="zap",
    libelle="OWASP ZAP",
    icone="🕷",
    resume=Texte(
        en="Web application scanner (passive baseline or active scan)",
        fr="Analyse d'application web (passive ou active)",
    ),
    categorie="securite",
    rang=10,
    genre="cli",
    licence="Apache-2.0",
    modes=(
        Conteneur(
            image=IMAGE_ZAP,
            rapports=ZAP_TRAVAIL,
            options=("--workdir=/tmp",),
            reseau_hote=False,
        ),
        Paquet(
            binaires=("zaproxy",),
            commun={},
            par_famille=_seulement("pacman", "zaproxy"),
            notes={
                "pacman": Texte(
                    en="The package needs Java 17 or later; it runs the"
                    " generated automation plan.",
                    fr="Le paquet demande Java 17 ou plus ; il lance le plan"
                    " d'automatisation généré.",
                )
            },
        ),
    ),
    options=(
        Question(
            "analyse",
            Texte(
                en="Scan: passive (baseline) or active (attacks)",
                fr="Analyse : passive (baseline) ou active (attaques)",
            ),
            "choix",
            "passive",
            choix=("passive", "active"),
        ),
        Question(
            "exploration",
            Texte(
                en="Spider duration, in minutes",
                fr="Durée de l'exploration, en minutes",
            ),
            "int",
            1,
            1,
            10,
        ),
        Question(
            "attaque",
            Texte(
                en="Active scan duration cap, in minutes",
                fr="Plafond de l'analyse active, en minutes",
            ),
            "int",
            10,
            1,
            60,
        ),
    ),
    arguments=_zap_arguments,
    fichiers=_zap_fichiers,
    apres=_zap_apres,
    rapports=(".html", ".json", ".md"),
    intrusif=True,
    scenarios=(".yaml",),
    note=Texte(
        en="Image of about 1.2 GB, 1 to 2 GB of RAM per scan. Only the scan"
        " rules of the pinned image run: nothing is downloaded from ZAP's"
        " add-on server. From the container, 127.0.0.1 is the container"
        " itself: target a server of this machine by its network address."
        " Your automation plans (.yaml) receive ZAP_CIBLE, ZAP_RAPPORTS and"
        " ZAP_SOUCHE.",
        fr="Image d'environ 1,2 Go, 1 à 2 Go de mémoire par analyse. Seules"
        " les règles de l'image épinglée tournent : rien ne se télécharge du"
        " serveur de modules de ZAP. Dans le conteneur, 127.0.0.1 est le"
        " conteneur lui-même : visez un serveur de cette machine par son"
        " adresse réseau. Vos plans d'automatisation (.yaml) reçoivent"
        " ZAP_CIBLE, ZAP_RAPPORTS et ZAP_SOUCHE.",
    ),
    depot="https://github.com/zaproxy/zaproxy",
)


# ----------------------------------------------------------------------
# Wapiti

WAPITI_VERSION = "3.3.5"
WAPITI_EXIGENCE = f"wapiti3=={WAPITI_VERSION}"
# wapiti3 exige Python >= 3.12 et < 3.15 : les bornes du mode venv, que le
# moteur applique au Python du PATH, à uv et à mise.
WAPITI_PYTHON_MIN = (3, 12)
WAPITI_PYTHON_MAX = (3, 15)
# Le point de rappel des charges : un domaine « .invalid » (RFC 2606) ne
# se résout jamais, la cible n'appelle donc aucun serveur tiers.
WAPITI_POINT = "http://wapiti-endpoint.invalid/"
WAPITI_POINT_DNS = "wapiti-endpoint.invalid"
# Les modules jamais lancés : ssrf, xxe et log4shell détectent par un
# rappel vers le point ci-dessus ; nikto télécharge une base non libre.
WAPITI_EXCLUS = ("ssrf", "xxe", "log4shell", "nikto")
# Les forces d'analyse proposées, de la plus douce à « normal » : les
# forces « aggressive » et « insane » ne se proposent pas.
WAPITI_FORCES = ("paranoid", "sneaky", "polite", "normal")


def _wapiti_modules(ctx):
    """La valeur de « -m » : le préréglage choisi, privé des modules
    exclus. Retirer un module que le préréglage n'active pas est sans
    effet chez Wapiti : la liste reste la même pour les deux."""
    return ",".join(
        [ctx.options["modules"]] + [f"-{m}" for m in WAPITI_EXCLUS]
    )


def _wapiti_arguments(ctx):
    """(arguments, variables) de Wapiti.

    Le rapport HTML est un DOSSIER (Wapiti y copie ses feuilles de style) :
    la souche elle-même. Le JSON est « <souche>.json ». La session se vide
    à chaque lancement et vit, comme la configuration, sous le HOME privé.
    """
    secondes = int(duree_secondes(ctx.options["duree"]))
    if ctx.options["format"] == "json":
        sortie = ctx.sortie(".json")
    else:
        sortie = ctx.sortie("")
    return (
        [
            "-u",
            ctx.cible,
            "-m",
            _wapiti_modules(ctx),
            "-S",
            ctx.options["force"],
            "--tasks",
            str(ctx.options["taches"]),
            "--max-scan-time",
            str(secondes),
            "--flush-session",
            "--no-bugreport",
            "--endpoint",
            WAPITI_POINT,
            "--dns-endpoint",
            WAPITI_POINT_DNS,
            "-f",
            ctx.options["format"],
            "-o",
            sortie,
        ],
        {"HOME": _home(ctx)},
    )


def _wapiti_apres(ctx, code):
    """Le nombre de vulnérabilités et d'anomalies du rapport JSON, et les
    catégories touchées ; [] sans rapport JSON lisible (le rapport HTML ne
    se résume pas)."""
    rapport = _lire_json(ctx.souche + ".json")
    if not isinstance(rapport, dict):
        return []
    lignes = []
    for cle, libelle in (
        ("vulnerabilities", "vulnerabilities"),
        ("anomalies", "anomalies"),
    ):
        groupes = rapport.get(cle)
        if not isinstance(groupes, dict):
            continue
        touches = {
            nom: len(trouves)
            for nom, trouves in groupes.items()
            if isinstance(trouves, list) and trouves
        }
        detail = ", ".join(f"{n}: {c}" for n, c in sorted(touches.items()))
        ligne = f"Wapiti — {libelle}: {sum(touches.values())}"
        lignes.append(ligne + (f" ({detail})" if detail else ""))
    return lignes


WAPITI = Outil(
    cle="wapiti",
    libelle="Wapiti",
    icone="🦌",
    resume=Texte(
        en="Web vulnerability scanner (passive preset or injections)",
        fr="Analyse de vulnérabilités web (passive ou injections)",
    ),
    categorie="securite",
    rang=20,
    genre="cli",
    licence="GPL-2.0-or-later",
    modes=(
        Venv(
            exigences=(WAPITI_EXIGENCE,),
            executable="wapiti",
            python_min=WAPITI_PYTHON_MIN,
            python_max=WAPITI_PYTHON_MAX,
        ),
        Paquet(
            binaires=("wapiti",),
            commun={},
            par_famille=_seulement("apt-get", "wapiti"),
            notes={
                "apt-get": Texte(
                    en="Debian packages Wapiti 3.3 in its development"
                    " releases only; an older version is refused.",
                    fr="Debian n'empaquette Wapiti 3.3 que dans ses versions"
                    " en développement ; une version plus ancienne est"
                    " refusée.",
                )
            },
        ),
        ImageLocale(
            version=WAPITI_VERSION,
            arguments_build={"WAPITI_VERSION": WAPITI_VERSION},
        ),
    ),
    version=Version(("--version",), r"(\d+)\.(\d+)\.(\d+)", (3, 3, 0)),
    options=(
        Question(
            "modules",
            Texte(
                en="Modules: passive (headers, cookies, CSP) or common"
                " (injections)",
                fr="Modules : passive (en-têtes, cookies, CSP) ou common"
                " (injections)",
            ),
            "choix",
            "passive",
            choix=("passive", "common"),
        ),
        Question(
            "force",
            Texte(
                en="Scan force (number of URLs attacked)",
                fr="Force de l'analyse (nombre d'URL attaquées)",
            ),
            "choix",
            "polite",
            choix=WAPITI_FORCES,
        ),
        Question(
            "taches",
            Texte(
                en="Concurrent crawling tasks",
                fr="Tâches d'exploration simultanées",
            ),
            "int",
            4,
            1,
            16,
        ),
        Question(
            "duree",
            Texte(en="Maximum scan duration", fr="Durée maximale"),
            "duree",
            "10m",
            "1m",
            "1h",
        ),
        Question(
            "format",
            Texte(
                en="Report: html (folder) or json (summarised here)",
                fr="Rapport : html (dossier) ou json (résumé ici)",
            ),
            "choix",
            "html",
            choix=("html", "json"),
        ),
    ),
    arguments=_wapiti_arguments,
    apres=_wapiti_apres,
    rapports=("", ".json"),
    intrusif=True,
    note=Texte(
        en="Needs Python 3.12 to 3.14: uv, or python3.12 to python3.14 on"
        " the PATH, or mise, which installs Python 3.12 under your account."
        " Callback payloads point to a .invalid domain; the ssrf, xxe,"
        " log4shell and nikto modules never run, and no crash report is"
        " sent.",
        fr="Demande Python 3.12 à 3.14 : uv, ou python3.12 à python3.14 dans"
        " le PATH, ou mise, qui installe Python 3.12 sous votre compte. Les"
        " charges de rappel visent un domaine .invalid ; les modules ssrf,"
        " xxe, log4shell et nikto ne tournent jamais, et aucun rapport de"
        " plantage ne part.",
    ),
    depot="https://github.com/wapiti-scanner/wapiti",
)


# ----------------------------------------------------------------------
# Nuclei

NUCLEI_VERSION = "3.11.1"
IMAGE_NUCLEI = f"docker.io/projectdiscovery/nuclei:v{NUCLEI_VERSION}"
# Les étiquettes de modèles jamais lancées : déni de service et fuzzing.
NUCLEI_ETIQUETTES_EXCLUES = "dos,fuzz"
# Le HOME de Nuclei en conteneur : le sous-dossier privé « home-conteneur »
# y est monté, et ses modèles comme sa configuration survivent ainsi au
# conteneur. Distinct du HOME du mode local, dont la configuration porte les
# chemins de l'hôte.
NUCLEI_HOME_CONTENEUR = "/nuclei"
NUCLEI_VOLUME = "home-conteneur"
# Les gravités, de la plus faible à la plus forte : « -s » reçoit la
# gravité choisie et toutes celles au-dessus.
NUCLEI_GRAVITES = ("info", "low", "medium", "high", "critical")


def _nuclei_gravites(minimum):
    """La valeur de « -s » : `minimum` et les gravités supérieures."""
    return ",".join(NUCLEI_GRAVITES[NUCLEI_GRAVITES.index(minimum) :])


def _nuclei_arguments(ctx):
    """(arguments, variables) de Nuclei.

    Sans mise à jour demandée, « -duc » coupe toute vérification en ligne ;
    avec, Nuclei pose ou met à jour ses modèles sous son HOME avant
    d'analyser : le dossier privé home/ en local, le volume
    NUCLEI_HOME_CONTENEUR en conteneur, qui gardent tous deux la collection
    d'un lancement à l'autre. Un modèle de l'opérateur remplace la
    collection.
    """
    args = [
        "-u",
        ctx.cible,
        "-ni",
        "-nc",
        "-rl",
        str(ctx.options["debit"]),
        "-c",
        str(ctx.options["concurrence"]),
        "-bs",
        "1",
        "-timeout",
        "10",
        "-retries",
        "1",
        "-s",
        _nuclei_gravites(ctx.options["gravite"]),
        "-etags",
        NUCLEI_ETIQUETTES_EXCLUES,
        "-je",
        ctx.sortie(".json"),
        "-o",
        ctx.sortie(".txt"),
    ]
    if not ctx.options["maj_modeles"]:
        args.append("-duc")
    if ctx.options.get("etiquettes"):
        args += ["-tags", ctx.options["etiquettes"]]
    if ctx.scenario:
        args += ["-t", ctx.scenario]
    home = NUCLEI_HOME_CONTENEUR if ctx.conteneur else _home(ctx)
    return args, {"HOME": home}


def _nuclei_apres(ctx, code):
    """Le compte des résultats par gravité, lu dans le rapport JSON ; [] si
    le rapport manque (aucun résultat) ou ne se lit pas."""
    resultats = _lire_json(ctx.souche + ".json")
    if not isinstance(resultats, list):
        return []
    comptes = dict.fromkeys(reversed(NUCLEI_GRAVITES), 0)
    for resultat in resultats:
        try:
            gravite = resultat["info"]["severity"]
        except (KeyError, TypeError):
            continue
        if gravite in comptes:
            comptes[gravite] += 1
    detail = ", ".join(f"{g}: {n}" for g, n in comptes.items())
    return [f"Nuclei — {len(resultats)} ({detail})"]


NUCLEI = Outil(
    cle="nuclei",
    libelle="Nuclei",
    icone="☢",
    resume=Texte(
        en="Template-based vulnerability scanner",
        fr="Analyse de vulnérabilités par modèles",
    ),
    categorie="securite",
    rang=30,
    genre="cli",
    licence="MIT",
    modes=(
        Binaire(
            url="https://github.com/projectdiscovery/nuclei/releases/download"
            "/v{v}/nuclei_{v}_linux_{arch}.zip",
            version=NUCLEI_VERSION,
            sha256={
                "amd64": "ea63d4ae232808cd7c6bc00d0142428e"
                "231fab59dae01042246097d195835ab6",
                "arm64": "8044e3d9768ba0a744b2872c1a87e813"
                "006f013da97ca9f50f7661a4203bec07",
            },
            executable="nuclei",
            membre="nuclei",
        ),
        Paquet(
            binaires=("nuclei",),
            commun={},
            par_famille=_seulement("dnf", "nuclei"),
            notes={
                "dnf": Texte(
                    en="Fedora packages Nuclei; on RHEL and its rebuilds,"
                    " the package comes from EPEL.",
                    fr="Fedora empaquette Nuclei ; sur RHEL et ses"
                    " reconstructions, le paquet vient d'EPEL.",
                )
            },
        ),
        Conteneur(
            image=IMAGE_NUCLEI,
            volumes={NUCLEI_VOLUME: NUCLEI_HOME_CONTENEUR},
        ),
    ),
    options=(
        Question(
            "debit",
            Texte(
                en="Requests per second",
                fr="Requêtes par seconde",
            ),
            "int",
            10,
            1,
            50,
        ),
        Question(
            "concurrence",
            Texte(
                en="Templates run in parallel",
                fr="Modèles lancés en parallèle",
            ),
            "int",
            5,
            1,
            10,
        ),
        Question(
            "gravite",
            Texte(en="Minimum severity", fr="Gravité minimale"),
            "choix",
            "info",
            choix=NUCLEI_GRAVITES,
        ),
        Question(
            "etiquettes",
            Texte(
                en="Template tags to run (comma-separated, empty: all)",
                fr="Étiquettes de modèles (séparées par des virgules, vide :"
                " toutes)",
            ),
            "texte",
            None,
        ),
        Question(
            "maj_modeles",
            Texte(
                en="Install or update the templates first (about 90 MB)",
                fr="Poser ou mettre à jour les modèles d'abord (environ"
                " 90 Mo)",
            ),
            "bool",
            True,
        ),
    ),
    arguments=_nuclei_arguments,
    apres=_nuclei_apres,
    rapports=(".json", ".txt"),
    intrusif=True,
    scenarios=(".yaml",),
    note=Texte(
        en="The templates (about 90 MB) live in the private folder of the"
        " tool, one copy for the local modes and one for the container. No"
        " interactsh callback, no dos or fuzz template. Your own templates"
        " (.yaml) replace the collection when chosen.",
        fr="Les modèles (environ 90 Mo) vivent dans le dossier privé de"
        " l'outil, une copie pour les modes locaux et une pour le conteneur."
        " Aucun rappel interactsh, aucun modèle dos ni fuzz. Vos propres"
        " modèles (.yaml) remplacent la collection quand ils sont choisis.",
    ),
    depot="https://github.com/projectdiscovery/nuclei",
)

OUTILS_CATEGORIE = [ZAP, WAPITI, NUCLEI]
