#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Catégorie « Accessibilité ».

Ports par défaut : 4100 à 4199 (PLAGES_PORTS["accessibilite"]). Les ports
d'Asqatasun (8080, 8081) précèdent les plages et restent dans
PORTS_HERITES.

Asqatasun garde son menu sur mesure : mot de passe administrateur posé par
SQL, audits suivis par l'API.

axe-core CLI et Pa11y (par pa11y-ci) pilotent le Chromium de la
distribution, en npm isolé d'abord, en image construite ici ensuite ; aucun
des deux ne télécharge de navigateur. axe passe par Selenium : il lui faut
aussi le chromedriver de la distribution, cherché à côté du Chromium.

pa11y-dashboard est un service : son image se construit depuis
conf/external_tools/pa11y_dashboard/Dockerfile au premier « up », et sa
base est FerretDB sur PostgreSQL, qui tient le protocole de MongoDB sans la
licence SSPL.
"""

import json
import os
import urllib.parse

from script.todo import external_tools as et
from script.todo.external_tools_spec import (
    Admin,
    ImageLocale,
    Npm,
    Outil,
    Port,
    Question,
    Secret,
    Service,
    Texte,
    tr,
)
from script.todo.todo_i18n import get_lang

ASQATASUN = Outil(
    cle="asqatasun",
    libelle="Asqatasun",
    icone="♿",
    resume=Texte(en="RGAA accessibility", fr="Accessibilité RGAA"),
    categorie="accessibilite",
    rang=10,
    genre="service",
    licence="AGPL-3.0-or-later",
    service=Service(
        projet="erplibre_asqatasun",
        images=(
            et.IMAGE_ASQATASUN_SERVEUR,
            et.IMAGE_ASQATASUN_WEB,
            et.IMAGE_SELENIUM,
            et.IMAGE_MARIADB,
        ),
        bind="ASQATASUN_BIND",
        ports=(
            Port("ASQATASUN_WEB_PORT", 8080, "Host port of the web interface"),
            Port("ASQATASUN_API_PORT", 8081, "Host port of the REST API"),
        ),
        port_web="ASQATASUN_WEB_PORT",
        sonde="/login",
        delai_pret=900,
    ),
    licences_images={
        et.IMAGE_SELENIUM: "Apache-2.0 AND MPL-2.0",
        et.IMAGE_MARIADB: "GPL-2.0-only",
    },
    menu="_ext_menu_asqatasun",
    depot="https://gitlab.com/asqatasun/Asqatasun",
)


# ----------------------------------------------------------------------
# Les morceaux communs aux deux outils à navigateur


def options_chromium(ctx, tirets):
    """Les options de Chromium pour le lancement décrit par `ctx`.

    « disable-dev-shm-usage » toujours : le /dev/shm d'un conteneur (64 Mo
    par défaut) fait tomber l'onglet d'une page lourde. « no-sandbox »
    seulement quand le conteneur tourne en root, où Chromium refuse sinon
    de démarrer ; ailleurs le bac à sable reste. `tirets` préfixe chaque
    option (« -- » pour Puppeteer, « » pour axe, qui les ajoute lui-même).
    """
    options = ["disable-dev-shm-usage"]
    if ctx.en_root:
        options.append("no-sandbox")
    return [tirets + option for option in options]


def _lignes(texte, **valeurs):
    """`texte` (un Texte) dans la langue du CLI, formaté par `valeurs`."""
    return tr(texte, get_lang()).format(**valeurs)


def _lire_json(chemin):
    """Le contenu JSON de `chemin`, ou None s'il manque ou ne se lit pas."""
    try:
        with open(chemin, encoding="utf-8") as fichier:
            return json.load(fichier)
    except (OSError, ValueError):
        return None


# ----------------------------------------------------------------------
# axe-core CLI

# Les jeux de règles proposés, en étiquettes d'axe-core : chaque niveau
# reprend ceux qu'il étend. « toutes » ne passe aucune étiquette, ce qui
# ajoute les bonnes pratiques hors WCAG.
AXE_ETIQUETTES = {
    "wcag2a": ("wcag2a",),
    "wcag2aa": ("wcag2a", "wcag2aa"),
    "wcag21aa": ("wcag2a", "wcag2aa", "wcag21a", "wcag21aa"),
    "wcag22aa": ("wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"),
    "toutes": (),
}
# Le temps qu'axe a pour une page, en secondes (son défaut est 90).
AXE_DELAI = 120
# Les gravités d'axe-core, de la plus lourde à la plus légère.
AXE_GRAVITES = ("critical", "serious", "moderate", "minor")

# Le paquet du chromedriver, par famille, dit quand il manque. Le paquet
# d'Ubuntu est une transition vers le snap chromium, qui porte déjà
# « chromium.chromedriver » ; Arch le livre avec chromium.
PAQUETS_CHROMEDRIVER = Texte(
    en="Debian: chromium-driver; Ubuntu: chromium-chromedriver (the"
    " chromium snap's chromium.chromedriver); Fedora, openSUSE:"
    " chromedriver; Arch: in chromium.",
    fr="Debian : chromium-driver ; Ubuntu : chromium-chromedriver (le"
    " chromium.chromedriver du snap chromium) ; Fedora, openSUSE :"
    " chromedriver ; Arch : dans chromium.",
)
_AXE_RESUME = Texte(
    en="{regles} rules violated on {elements} elements ({gravites});"
    " {incomplets} to check by hand.",
    fr="{regles} règles enfreintes sur {elements} éléments ({gravites}) ;"
    " {incomplets} à vérifier à la main.",
)
_AXE_SANS_VIOLATION = Texte(
    en="No violation found; {incomplets} to check by hand.",
    fr="Aucune infraction trouvée ; {incomplets} à vérifier à la main.",
)
_AXE_PILOTE_ABSENT = Texte(
    en="chromedriver is missing beside Chromium: {pilote} ({paquets})",
    fr="chromedriver manque à côté de Chromium : {pilote} ({paquets})",
)


def chromedriver_voisin(navigateur):
    """Le chromedriver de la distribution, posé à côté de `navigateur`.

    Debian, Fedora, openSUSE et Arch le rangent dans le même dossier que
    Chromium (/usr/bin/chromedriver) ; le snap d'Ubuntu le nomme
    « chromium.chromedriver ». None sans navigateur. Pur : rien n'est
    vérifié sur le disque.
    """
    if not navigateur:
        return None
    dossier = os.path.dirname(navigateur)
    if "/snap/" in navigateur:
        return os.path.join(dossier, "chromium.chromedriver")
    return os.path.join(dossier, "chromedriver")


def _axe_arguments(ctx):
    """Les arguments d'axe : le rapport JSON en <souche>.json, le Chromium
    et le chromedriver de la distribution nommés, l'URL en dernier.

    CHROME_TEST_PATH et CHROMEDRIVER_TEST_PATH sont posés vides : axe les
    lit sinon dans ~/.browser-driver-manager/.env, sans écraser une
    variable déjà présente, et la première ajouterait « no-sandbox » en
    silence.
    """
    sortie = ctx.sortie(".json")
    args = [
        "--dir",
        os.path.dirname(sortie),
        "--save",
        os.path.basename(sortie),
        "--timeout",
        str(AXE_DELAI),
        "--load-delay",
        str(ctx.options["attente"]),
        "--chrome-options=" + ",".join(options_chromium(ctx, "")),
    ]
    etiquettes = AXE_ETIQUETTES[ctx.options["regles"]]
    if etiquettes:
        args += ["--tags", ",".join(etiquettes)]
    if ctx.navigateur:
        args += [
            "--chrome-path",
            ctx.navigateur,
            "--chromedriver-path",
            chromedriver_voisin(ctx.navigateur),
        ]
    args.append(ctx.cible)
    return args, {"CHROME_TEST_PATH": "", "CHROMEDRIVER_TEST_PATH": ""}


def resume_axe(resultats):
    """(règles enfreintes, éléments, {gravité: règles}, incomplets) des
    résultats d'axe (une liste, une entrée par URL) ; None si la forme
    n'est pas celle d'axe."""
    if not isinstance(resultats, list) or not resultats:
        return None
    regles, elements, incomplets = 0, 0, 0
    gravites = dict.fromkeys(AXE_GRAVITES, 0)
    for page in resultats:
        if not isinstance(page, dict):
            return None
        violations = page.get("violations")
        if not isinstance(violations, list):
            return None
        for violation in violations:
            regles += 1
            elements += len(violation.get("nodes") or ())
            gravite = violation.get("impact")
            if gravite in gravites:
                gravites[gravite] += 1
        incomplets += len(page.get("incomplete") or ())
    return regles, elements, gravites, incomplets


def _axe_apres(ctx, code):
    """Le résumé du rapport JSON ; sur un échec en local, le chromedriver
    absent et son paquet."""
    lignes = []
    resume = resume_axe(_lire_json(ctx.souche + ".json"))
    if resume:
        regles, elements, gravites, incomplets = resume
        if regles:
            detail = ", ".join(f"{g} {n}" for g, n in gravites.items() if n)
            lignes.append(
                _lignes(
                    _AXE_RESUME,
                    regles=regles,
                    elements=elements,
                    gravites=detail,
                    incomplets=incomplets,
                )
            )
        else:
            lignes.append(_lignes(_AXE_SANS_VIOLATION, incomplets=incomplets))
    if code and not ctx.conteneur and ctx.navigateur:
        pilote = chromedriver_voisin(ctx.navigateur)
        if not os.path.exists(pilote):
            lignes.append(
                _lignes(
                    _AXE_PILOTE_ABSENT,
                    pilote=pilote,
                    paquets=_lignes(PAQUETS_CHROMEDRIVER),
                )
            )
    return lignes


AXE_CORE = Outil(
    cle="axe_core",
    libelle="axe-core CLI",
    icone="🪓",
    resume=Texte(
        en="WCAG rules of a page, by axe-core",
        fr="Règles WCAG d'une page, par axe-core",
    ),
    categorie="accessibilite",
    rang=20,
    genre="cli",
    licence="MPL-2.0",
    navigateur=True,
    modes=(
        # chromedriver est une dépendance du paquet ; son téléchargement
        # est empêché par le moteur (CHROMEDRIVER_SKIP_DOWNLOAD).
        Npm(
            paquet="@axe-core/cli",
            version="4.14.1",
            executable="axe",
            node_min=(22, 12, 0),
        ),
        ImageLocale(version="4.14.1"),
    ),
    options=(
        Question(
            "regles",
            Texte(
                en="Rule set (WCAG level; toutes = every rule, best"
                " practices included)",
                fr="Jeu de règles (niveau WCAG ; toutes = chaque règle,"
                " bonnes pratiques comprises)",
            ),
            "choix",
            "wcag2aa",
            choix=tuple(AXE_ETIQUETTES),
        ),
        Question(
            "attente",
            Texte(
                en="Wait after the page load, in milliseconds",
                fr="Attente après le chargement de la page, en millisecondes",
            ),
            "int",
            1000,
            0,
            30000,
        ),
    ),
    arguments=_axe_arguments,
    apres=_axe_apres,
    rapports=(".json",),
    note=Texte(
        en="axe drives Chromium through chromedriver: both come from the"
        " distribution, of the same version. " + PAQUETS_CHROMEDRIVER.en,
        fr="axe pilote Chromium par chromedriver : les deux viennent de la"
        " distribution, de la même version. " + PAQUETS_CHROMEDRIVER.fr,
    ),
    depot="https://github.com/dequelabs/axe-core-npm",
)


# ----------------------------------------------------------------------
# Pa11y, par pa11y-ci

# Les moteurs de règles de Pa11y : axe-core, HTML_CodeSniffer, ou les deux.
PA11Y_MOTEURS = {
    "axe+htmlcs": ("axe", "htmlcs"),
    "axe": ("axe",),
    "htmlcs": ("htmlcs",),
}
PA11Y_NORMES = ("WCAG2A", "WCAG2AA", "WCAG2AAA")
# Le temps qu'une page a pour se charger et s'analyser, en millisecondes.
PA11Y_DELAI_MS = 60000
# Le rapporteur HTML, un paquet npm du projet : pa11y-ci le résout par son
# nom.
PA11Y_RAPPORTEUR_HTML = "pa11y-ci-reporter-html"
# Le dossier du rapport HTML, après la souche : index.html et une page par
# URL.
PA11Y_SUFFIXE_HTML = ".report"

_PA11Y_RESUME = Texte(
    en="{pages} page(s), {sans} without issue, {problemes} issue(s)"
    " ({types}).",
    fr="{pages} page(s), {sans} sans problème, {problemes} problème(s)"
    " ({types}).",
)
_PA11Y_ECHECS = Texte(
    en="{n} page(s) could not be analysed: {message}",
    fr="{n} page(s) n'ont pu être analysées : {message}",
)
_PA11Y_CODE_2 = Texte(
    en="Code 2 means issues were found: the report is complete.",
    fr="Le code 2 signifie que des problèmes ont été trouvés : le rapport"
    " est complet.",
)
_PA11Y_HTML = Texte(en="HTML report: {chemin}", fr="Rapport HTML : {chemin}")


def plan_du_site(cible):
    """L'URL du plan du site : `cible` si son chemin finit par .xml, sinon
    /sitemap.xml à la racine de son site."""
    morceaux = urllib.parse.urlsplit(cible)
    if morceaux.path.lower().endswith(".xml"):
        return cible
    return urllib.parse.urlunsplit(
        (morceaux.scheme, morceaux.netloc, "/sitemap.xml", "", "")
    )


def configuration_pa11y(ctx):
    """La configuration de pa11y-ci (un dict prêt pour JSON).

    Les rapporteurs écrivent le JSON en <souche>.json et le HTML dans le
    dossier <souche>.report/ ; « cli » garde le compte rendu au terminal.
    Chromium est nommé par executablePath (le moteur pose aussi
    PUPPETEER_EXECUTABLE_PATH). Une page à la fois. En portée « page »,
    `urls` porte la cible ; en « sitemap », elle reste vide et --sitemap
    la remplit.
    """
    lancement = {"args": options_chromium(ctx, "--")}
    if ctx.navigateur:
        lancement["executablePath"] = ctx.navigateur
    defauts = {
        "standard": ctx.options["norme"],
        "runners": list(PA11Y_MOTEURS[ctx.options["moteurs"]]),
        "includeWarnings": bool(ctx.options["avertissements"]),
        "includeNotices": False,
        "timeout": PA11Y_DELAI_MS,
        "concurrency": 1,
        "chromeLaunchConfig": lancement,
        "reporters": [
            "cli",
            ["json", {"fileName": ctx.sortie(".json")}],
            [
                PA11Y_RAPPORTEUR_HTML,
                {"destination": ctx.sortie(PA11Y_SUFFIXE_HTML)},
            ],
        ],
    }
    urls = [] if ctx.options["portee"] == "sitemap" else [ctx.cible]
    return {"defaults": defauts, "urls": urls}


def _pa11y_fichiers(ctx):
    return {"pa11yci.json": json.dumps(configuration_pa11y(ctx), indent=2)}


def _pa11y_arguments(ctx):
    """--config toujours : sans lui, pa11y-ci chargerait un .pa11yci du
    répertoire courant."""
    args = ["--config", ctx.fichier("pa11yci.json")]
    if ctx.options["portee"] == "sitemap":
        args += ["--sitemap", plan_du_site(ctx.cible)]
    return args, {}


def resume_pa11y(rapport):
    """(pages, sans problème, problèmes, {type: nombre}, échecs, premier
    message d'échec) du rapport JSON de pa11y-ci ; None si la forme n'est
    pas la sienne.

    Une page qui n'a pu s'analyser porte, à la place de ses problèmes, une
    entrée {"message": ...} sans « type ».
    """
    if not isinstance(rapport, dict):
        return None
    resultats = rapport.get("results")
    if not isinstance(resultats, dict):
        return None
    types, echecs, message = {}, 0, ""
    for entrees in resultats.values():
        for entree in entrees if isinstance(entrees, list) else ():
            if not isinstance(entree, dict):
                continue
            if "type" in entree:
                types[entree["type"]] = types.get(entree["type"], 0) + 1
            elif "message" in entree:
                echecs += 1
                message = message or str(entree["message"])
    problemes = sum(types.values())
    return (
        int(rapport.get("total") or len(resultats)),
        int(rapport.get("passes") or 0),
        problemes,
        types,
        echecs,
        message,
    )


def _pa11y_apres(ctx, code):
    """Le résumé du JSON, le chemin du rapport HTML et le sens du code 2.

    pa11y-ci rend 2 quand une page a des problèmes, ET quand une page n'a
    pu s'analyser : le moteur le prend pour un constat (codes_constat), et
    le résumé ne le dit « rapport complet » que si des problèmes sont
    comptés et qu'aucune page n'a échoué.
    """
    lignes = []
    resume = resume_pa11y(_lire_json(ctx.souche + ".json"))
    if resume:
        pages, sans, problemes, types, echecs, message = resume
        detail = ", ".join(f"{t} {n}" for t, n in sorted(types.items()))
        lignes.append(
            _lignes(
                _PA11Y_RESUME,
                pages=pages,
                sans=sans,
                problemes=problemes,
                types=detail or "-",
            )
        )
        if echecs:
            lignes.append(_lignes(_PA11Y_ECHECS, n=echecs, message=message))
    index = os.path.join(ctx.souche + PA11Y_SUFFIXE_HTML, "index.html")
    if os.path.isfile(index):
        lignes.append(_lignes(_PA11Y_HTML, chemin=index))
    if code == 2 and resume and resume[2] and not resume[4]:
        lignes.append(_lignes(_PA11Y_CODE_2))
    return lignes


PA11Y = Outil(
    cle="pa11y",
    libelle="Pa11y",
    icone="🧑‍🦯",
    resume=Texte(
        en="WCAG audit of a page or a sitemap (pa11y-ci)",
        fr="Audit WCAG d'une page ou d'un plan du site (pa11y-ci)",
    ),
    categorie="accessibilite",
    rang=30,
    genre="cli",
    licence="LGPL-3.0-only",
    navigateur=True,
    modes=(
        # pa11y est déjà une dépendance de pa11y-ci : l'épingler à côté
        # fixe la version que l'arbre retient. Les paquets admettent Node
        # ^22.13 || ^24.11 || >=26 (l'intersection de leurs « engines ») ;
        # un minimum ne dit pas une plage, et 24.11 écarte 23 et 24.0 à
        # 24.10, au prix d'un Node 22 qui passe alors par mise. Node 25,
        # impair et hors support, reste admis à tort.
        Npm(
            paquet="pa11y-ci",
            version="5.0.0",
            executable="pa11y-ci",
            node_min=(24, 11, 0),
            supplements=("pa11y@10.0.0", PA11Y_RAPPORTEUR_HTML + "@9.0.0"),
        ),
        ImageLocale(version="5.0.0"),
    ),
    options=(
        Question(
            "portee",
            Texte(
                en="Scope: page = this URL; sitemap = every URL of its"
                " sitemap (the URL if it ends in .xml, else /sitemap.xml)",
                fr="Portée : page = cette URL ; sitemap = chaque URL de son"
                " plan du site (l'URL si elle finit par .xml, sinon"
                " /sitemap.xml)",
            ),
            "choix",
            "page",
            choix=("page", "sitemap"),
        ),
        Question(
            "norme",
            Texte(en="Standard", fr="Norme"),
            "choix",
            "WCAG2AA",
            choix=PA11Y_NORMES,
        ),
        Question(
            "moteurs",
            Texte(
                en="Rule engines (axe-core, HTML_CodeSniffer)",
                fr="Moteurs de règles (axe-core, HTML_CodeSniffer)",
            ),
            "choix",
            "axe+htmlcs",
            choix=tuple(PA11Y_MOTEURS),
        ),
        Question(
            "avertissements",
            Texte(
                en="Include warnings (y/n)",
                fr="Inclure les avertissements (o/n)",
            ),
            "bool",
            False,
        ),
    ),
    fichiers=_pa11y_fichiers,
    arguments=_pa11y_arguments,
    apres=_pa11y_apres,
    rapports=(".json", PA11Y_SUFFIXE_HTML),
    codes_constat=(2,),
    note=Texte(
        en="A sitemap is tested page after page, each one loaded once: a"
        " large site takes long. Code 2 means issues were found. Supported"
        " Node: 22.13+ (22.x), 24.11+ (24.x), 26 or later.",
        fr="Un plan du site se teste page après page, chacune chargée une"
        " fois : un grand site prend du temps. Le code 2 signifie que des"
        " problèmes ont été trouvés. Node pris en charge : 22.13+ (22.x),"
        " 24.11+ (24.x), 26 ou plus.",
    ),
    depot="https://github.com/pa11y/pa11y-ci",
)


# ----------------------------------------------------------------------
# pa11y-dashboard

# L'image construite par le moteur depuis le Dockerfile versionné, avant
# chaque déploiement (Service.image_locale), et la pile FerretDB qui
# remplace MongoDB. L'étiquette de postgres-documentdb s'ouvre
# sur la version majeure de PostgreSQL (« 17-… »), forme que
# image_epinglee prend pour une version flottante : le condensé de l'index
# multi-architecture l'épingle.
PA11Y_DASHBOARD_IMAGE = ImageLocale(version="5.2.1")
IMAGE_PA11Y_DASHBOARD = "erplibre/pa11y_dashboard:5.2.1"
IMAGE_FERRETDB = "ghcr.io/ferretdb/ferretdb:2.7.0"
IMAGE_POSTGRES_DOCUMENTDB = (
    "ghcr.io/ferretdb/postgres-documentdb:17-0.107.0-ferretdb-2.7.0"
    "@sha256:2386795ec2aa7ae559304361979f1dc5708d383ee9020ae63dadc2940dfe58f7"
)

PA11Y_DASHBOARD = Outil(
    cle="pa11y_dashboard",
    libelle="pa11y-dashboard",
    icone="📋",
    resume=Texte(
        en="Accessibility dashboard, tasks rerun on a schedule",
        fr="Tableau de bord d'accessibilité, tâches relancées à heure fixe",
    ),
    categorie="accessibilite",
    rang=40,
    genre="service",
    licence="GPL-3.0-or-later",
    cible="aucune",
    licences_images={
        IMAGE_FERRETDB: "Apache-2.0",
        # DocumentDB (MIT) exige pg_cron, pgvector, rum (PostgreSQL) et
        # PostGIS (GPL-2.0-or-later), que l'image porte.
        IMAGE_POSTGRES_DOCUMENTDB: ("PostgreSQL AND MIT AND GPL-2.0-or-later"),
    },
    service=Service(
        projet="erplibre_pa11y_dashboard",
        images=(
            IMAGE_PA11Y_DASHBOARD,
            IMAGE_FERRETDB,
            IMAGE_POSTGRES_DOCUMENTDB,
        ),
        image_locale=PA11Y_DASHBOARD_IMAGE,
        bind="PA11Y_DASHBOARD_BIND",
        ports=(
            Port(
                "PA11Y_DASHBOARD_PORT",
                4110,
                Texte(
                    en="Host port of the web interface",
                    fr="Port de l'interface web sur l'hôte",
                ),
            ),
        ),
        port_web="PA11Y_DASHBOARD_PORT",
        # La page d'accueil liste les tâches : elle ne répond qu'une fois le
        # service web et FerretDB joints.
        sonde="/",
        delai_pret=240,
        secrets=(Secret("PA11Y_DASHBOARD_DB_PASSWORD"),),
        admin=Admin(
            indice=Texte(
                en="No account. Every task reruns at 00:30 UTC each night"
                " (PA11Y_DASHBOARD_CRON in the .env, a six-field cron);"
                " PA11Y_DASHBOARD_READONLY=true makes the interface read"
                " only. Chromium keeps its sandbox; only if the logs say"
                " 'No usable sandbox', append ,--no-sandbox to"
                " PA11Y_DASHBOARD_CHROMIUM_FLAGS. The first deployment"
                " builds the image: several minutes.",
                fr="Aucun compte. Chaque tâche se relance chaque nuit à"
                " 00:30 UTC (PA11Y_DASHBOARD_CRON dans le .env, un cron à"
                " six champs) ; PA11Y_DASHBOARD_READONLY=true met"
                " l'interface en lecture seule. Chromium garde son bac à"
                " sable ; seulement si les journaux disent « No usable"
                " sandbox », ajouter ,--no-sandbox à"
                " PA11Y_DASHBOARD_CHROMIUM_FLAGS. Le premier déploiement"
                " construit l'image : plusieurs minutes.",
            )
        ),
        exposition_confirmee=True,
        exposition=Texte(
            en="Anyone who reaches it adds, runs and deletes tasks; each"
            " task loads its URL from this machine, again every night.",
            fr="Quiconque la joint ajoute, lance et efface des tâches ;"
            " chacune charge son URL depuis cette machine, chaque nuit à"
            " nouveau.",
        ),
    ),
    depot="https://github.com/pa11y/pa11y-dashboard",
)

OUTILS_CATEGORIE = [ASQATASUN, AXE_CORE, PA11Y, PA11Y_DASHBOARD]
