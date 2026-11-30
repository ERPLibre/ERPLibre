#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Catégorie « Performance » : le temps de chargement et la qualité d'une
page, chargée dans un vrai navigateur.

Ports par défaut : 4200 à 4299 (PLAGES_PORTS["performance"]).

- Lighthouse : projet npm isolé, piloté par le Chromium de la
  distribution ; en repli, une image construite ici (Node et le Chromium
  de Debian).
- Lighthouse CI : la même mesure, téléversée vers son serveur (historique,
  comparaison) quand un jeton de projet est donné, sinon écrite en
  rapports. Le serveur tourne par compose, sur une base SQLite en volume ;
  son image ne contient aucun navigateur.
- sitespeed.io : projet npm isolé piloté par le Firefox de la
  distribution ; en repli, l'image « -slim » publiée, qui ne porte que
  Firefox.
- Yellow Lab Tools : projet dormant, lancé sous Node 22 au plus. Son image
  communautaire embarque Chrome for Testing : la ligne de commande et le
  serveur tournent tous deux dans une image construite ici.

Les quatre chargent la page comme un visiteur, quelques fois : aucun n'est
intrusif.
"""

import hashlib
import json
import os
import re

from script.todo import external_tools as et
from script.todo.external_tools_moteur import SANS_TELECHARGEMENT_NAVIGATEUR
from script.todo.external_tools_spec import (
    Admin,
    Ailleurs,
    Conteneur,
    ImageLocale,
    Npm,
    Outil,
    Perso,
    Port,
    Question,
    Service,
    Texte,
    Version,
    tr,
)
from script.todo.todo_i18n import get_lang

LIGHTHOUSE_VERSION = "13.6.0"
LHCI_VERSION = "0.16.1"
SITESPEED_VERSION = "43.0.0"
YLT_VERSION = "3.0.1"
# Le serveur de Yellow Lab Tools n'a pas d'étiquette de version : le commit
# épinglé est celui dont le package.json demande yellowlabtools 3.0.1.
YLT_SERVEUR_DEPOT = "https://github.com/YellowLabTools/YellowLabTools-server"
YLT_SERVEUR_COMMIT = "96825a9cc14ced3ba591a47cba8861e91c58b90f"

IMAGE_LHCI_SERVEUR = f"docker.io/patrickhulce/lhci-server:{LHCI_VERSION}"
IMAGE_SITESPEED = (
    f"docker.io/sitespeedio/sitespeed.io:{SITESPEED_VERSION}-slim"
)
# Lighthouse 13 et @lhci/cli 0.16 exigent Node 22.19 au moins.
NODE_LIGHTHOUSE = (22, 19, 0)

# La version d'un outil npm, telle que « <outil> --version » l'imprime.
_VERSION_NPM = Version(("--version",), r"(\d+)\.(\d+)\.(\d+)")

_APPAREIL = Question(
    "appareil",
    Texte(en="Emulated device", fr="Appareil émulé"),
    "choix",
    "mobile",
    choix=("mobile", "desktop"),
)


def _t(texte, **valeurs):
    """`texte` (un Texte) dans la langue du CLI, valeurs posées."""
    return tr(texte, get_lang()).format(**valeurs)


def _lire_json(chemin):
    """Le contenu JSON de `chemin`, ou None s'il manque ou ne se lit pas."""
    try:
        with open(chemin, encoding="utf-8") as fichier:
            return json.load(fichier)
    except (OSError, ValueError):
        return None


def _drapeaux_chromium(ctx):
    """Les drapeaux de Chromium : sans écran ; sans bac à sable en root
    dans un conteneur, où Chromium refuse sinon de démarrer."""
    drapeaux = "--headless=new"
    if ctx.en_root:
        drapeaux += " --no-sandbox"
    return drapeaux


def _scores_lighthouse(categories):
    """« Performance 73 · SEO 100… » d'après les catégories d'un rapport
    Lighthouse ({id: {title, score}} ou {id: score}) ; « » sans score."""
    if not isinstance(categories, dict):
        return ""
    morceaux = []
    for cle, valeur in categories.items():
        if isinstance(valeur, dict):
            titre, score = valeur.get("title") or cle, valeur.get("score")
        else:
            titre, score = cle, valeur
        if isinstance(score, (int, float)):
            morceaux.append(f"{titre} {round(score * 100)}")
        else:
            morceaux.append(f"{titre} ?")
    return " · ".join(morceaux)


# ----------------------------------------------------------------------
# Lighthouse


def _lighthouse_arguments(ctx):
    """Un rapport JSON et un HTML : avec deux sorties, Lighthouse suffixe
    la souche de « .report.json » et « .report.html ». Le moteur désigne
    le Chromium par CHROME_PATH."""
    args = [
        ctx.cible,
        "--quiet",
        "--output=json",
        "--output=html",
        f"--output-path={ctx.sortie('')}",
        f"--chrome-flags={_drapeaux_chromium(ctx)}",
    ]
    if ctx.options.get("appareil") == "desktop":
        args.append("--preset=desktop")
    return args, {}


def _lighthouse_apres(ctx, code):
    """Le score de chaque catégorie, lu dans le rapport JSON ; l'erreur
    d'exécution que Lighthouse y consigne, s'il y en a une."""
    rapport = _lire_json(ctx.souche + ".report.json")
    if not isinstance(rapport, dict):
        return []
    lignes = []
    erreur = rapport.get("runtimeError")
    if isinstance(erreur, dict) and erreur.get("message"):
        lignes.append(f"⚠ {erreur['message']}")
    scores = _scores_lighthouse(rapport.get("categories"))
    if scores:
        lignes.append(scores)
    return lignes


LIGHTHOUSE = Outil(
    cle="lighthouse",
    libelle="Lighthouse",
    icone="💡",
    resume=Texte(
        en="Performance, accessibility, SEO, best practices",
        fr="Performance, accessibilité, SEO, bonnes pratiques",
    ),
    categorie="performance",
    rang=10,
    genre="cli",
    licence="Apache-2.0",
    navigateur=True,
    modes=(
        Npm(
            paquet="lighthouse",
            version=LIGHTHOUSE_VERSION,
            executable="lighthouse",
            node_min=NODE_LIGHTHOUSE,
        ),
        ImageLocale(
            version=LIGHTHOUSE_VERSION,
            arguments_build={"LIGHTHOUSE_VERSION": LIGHTHOUSE_VERSION},
        ),
    ),
    version=_VERSION_NPM,
    options=(_APPAREIL,),
    arguments=_lighthouse_arguments,
    apres=_lighthouse_apres,
    rapports=(".report.json", ".report.html"),
    depot="https://github.com/GoogleChrome/lighthouse",
)


# ----------------------------------------------------------------------
# Lighthouse CI

# La branche sous laquelle les mesures se rangent : celle que « lhci
# wizard » propose comme branche de référence d'un nouveau projet.
LHCI_BRANCHE = "main"
LHCI_SERVEUR_DEFAUT = "http://127.0.0.1:4210"
_HORODATAGE_SOUCHE = re.compile(r"_(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)")


def _lhci_televerse(ctx):
    """Un jeton de projet est-il donné ? Alors la mesure va au serveur."""
    return bool((ctx.options.get("jeton") or "").strip())


def _lhci_serveur(ctx):
    """L'URL du serveur, normalisée et sans « / » final ; ValueError si
    elle ne tient pas (le moteur dit alors que la commande n'a pu se
    construire)."""
    url = et.valider_url(ctx.options.get("serveur") or LHCI_SERVEUR_DEFAUT)
    if not url:
        raise ValueError(
            _t(
                Texte(
                    en="not an http or https URL for the server: {url!r}",
                    fr="URL du serveur qui n'est ni http ni https : {url!r}",
                ),
                url=ctx.options.get("serveur"),
            )
        )
    return url.rstrip("/")


def _lhci_contexte_build(ctx):
    """Les variables qui tiennent lieu de commit git au serveur.

    lhci range chaque mesure sous un commit : sans ces variables, il lit
    le dépôt git du répertoire courant, qui serait celui d'ERPLibre. Le
    « commit » est ici l'analyse : son empreinte vient du nom de la souche
    (unique), sa date de l'horodatage que la souche porte. GIT_DIR vers un
    chemin qui n'est pas un dépôt fait échouer, sans rien lire, les appels
    à git que lhci tente encore (l'ancêtre, facultatif).
    """
    nom = os.path.basename(ctx.souche)
    trouve = _HORODATAGE_SOUCHE.search(nom)
    if trouve:
        a, mo, j, h, mi, s = trouve.groups()
        date = f"{a}-{mo}-{j}T{h}:{mi}:{s}"
    else:
        date = "1970-01-01T00:00:00"
    return {
        "GIT_DIR": "/dev/null",
        "LHCI_BUILD_CONTEXT__CURRENT_HASH": hashlib.sha1(
            nom.encode("utf-8")
        ).hexdigest(),
        "LHCI_BUILD_CONTEXT__COMMIT_TIME": date,
        "LHCI_BUILD_CONTEXT__CURRENT_BRANCH": LHCI_BRANCHE,
        "LHCI_BUILD_CONTEXT__COMMIT_MESSAGE": ctx.cible,
        "LHCI_BUILD_CONTEXT__AUTHOR": "ERPLibre TODO",
        # Non vide, sinon lhci le déduit de git ; une URL « data: » vide
        # n'envoie le tableau de bord vers aucun service d'avatars.
        "LHCI_BUILD_CONTEXT__AVATAR_URL": "data:,",
    }


def _lhci_fichiers(ctx):
    """Le lighthouserc.json de l'analyse : la collecte, puis le
    téléversement vers le serveur, ou vers un dossier <souche>/ (rapports
    HTML et JSON, manifest.json) sans jeton.

    Le jeton n'y figure pas : il passe par LHCI_TOKEN (_lhci_arguments),
    et ce fichier reste dans reports/.
    """
    reglages = {"chromeFlags": _drapeaux_chromium(ctx)}
    if ctx.options.get("appareil") == "desktop":
        reglages["preset"] = "desktop"
    if _lhci_televerse(ctx):
        televersement = {"target": "lhci", "serverBaseUrl": _lhci_serveur(ctx)}
    else:
        televersement = {"target": "filesystem", "outputDir": ctx.sortie("")}
    configuration = {
        "ci": {
            "collect": {
                "url": [ctx.cible],
                "numberOfRuns": int(ctx.options.get("passages", 1)),
                "settings": reglages,
            },
            "upload": televersement,
        }
    }
    return {"lighthouserc.json": json.dumps(configuration, indent=2) + "\n"}


def _lhci_arguments(ctx):
    """« lhci autorun » sur le lighthouserc.json écrit à côté du rapport.

    Le jeton de projet passe par LHCI_TOKEN : un jeton de téléversement,
    qui ne permet ni de modifier ni d'effacer les mesures déjà reçues. En
    conteneur, la variable se lit dans la commande affichée (« -e »).
    """
    env = _lhci_contexte_build(ctx)
    if _lhci_televerse(ctx):
        _lhci_serveur(ctx)
        env["LHCI_TOKEN"] = ctx.options["jeton"].strip()
    return ["autorun", f"--config={ctx.fichier('lighthouserc.json')}"], env


def _lhci_apres(ctx, code):
    """Sans jeton, le score de la mesure représentative, lu dans le
    manifest.json du dossier <souche>/. Avec un jeton, l'adresse du
    tableau de bord : la mesure vit sur le serveur, et la copie locale
    reste dans reports/.lighthouseci/ (remplacée à chaque collecte), hors
    du conteneur seulement.

    Un téléversement n'écrit rien sous la souche : sur un code 0, la ligne
    du tableau de bord est un Ailleurs, que le moteur compte comme le
    résultat de l'analyse. Sur un échec, elle reste une simple ligne.
    """
    if _lhci_televerse(ctx):
        try:
            serveur = _lhci_serveur(ctx)
        except ValueError:
            return []
        ligne = _t(
            Texte(
                en="Results on the server: {url}",
                fr="Résultats sur le serveur : {url}",
            ),
            url=f"{serveur}/app/",
        )
        return [Ailleurs(ligne) if code == 0 else ligne]
    manifeste = _lire_json(os.path.join(ctx.souche, "manifest.json"))
    if not isinstance(manifeste, list):
        return []
    lignes = []
    for mesure in manifeste:
        if isinstance(mesure, dict) and mesure.get("isRepresentativeRun"):
            scores = _scores_lighthouse(mesure.get("summary"))
            if scores:
                lignes.append(
                    _t(
                        Texte(en="{url}: {scores}", fr="{url} : {scores}"),
                        url=mesure.get("url", ""),
                        scores=scores,
                    )
                )
    return lignes


LHCI = Outil(
    cle="lhci",
    libelle="Lighthouse CI",
    icone="📉",
    resume=Texte(
        en="Lighthouse history and comparison (server)",
        fr="Historique et comparaison Lighthouse (serveur)",
    ),
    categorie="performance",
    rang=20,
    genre="cli+service",
    licence="Apache-2.0",
    navigateur=True,
    modes=(
        Npm(
            paquet="@lhci/cli",
            version=LHCI_VERSION,
            executable="lhci",
            node_min=NODE_LIGHTHOUSE,
        ),
        # Le réseau de l'hôte : le serveur écoute d'ordinaire sur la boucle
        # locale de l'hôte, que le réseau propre d'un conteneur ne joint pas.
        ImageLocale(
            version=LHCI_VERSION,
            arguments_build={"LHCI_VERSION": LHCI_VERSION},
            options=("--network=host",),
        ),
    ),
    version=_VERSION_NPM,
    options=(
        _APPAREIL,
        Question(
            "passages",
            Texte(en="Runs per URL", fr="Passages par URL"),
            "int",
            1,
            1,
            5,
        ),
        Question(
            "serveur",
            Texte(
                en="Lighthouse CI server URL",
                fr="URL du serveur Lighthouse CI",
            ),
            "texte",
            LHCI_SERVEUR_DEFAUT,
        ),
        Question(
            "jeton",
            Texte(
                en="Build token of the project (empty: local report only)",
                fr="Jeton de téléversement du projet (vide : rapport local"
                " seulement)",
            ),
            "texte",
            None,
        ),
    ),
    fichiers=_lhci_fichiers,
    arguments=_lhci_arguments,
    apres=_lhci_apres,
    rapports=("/manifest.json", "/*.report.html"),
    note=Texte(
        en=(
            "The server keeps the history; a measure reaches it with the"
            " build token of a project. Create one with « lhci wizard »"
            " (new-project) against the server, or POST /v1/projects; keep"
            " the admin token it prints, it alone edits or deletes. Without"
            " a token, the report stays in reports/. With one, nothing is"
            " written there: the measure lives on the server, whose address"
            " ends the run."
        ),
        fr=(
            "Le serveur garde l'historique ; une mesure l'atteint avec le"
            " jeton de téléversement d'un projet. En créer un par « lhci"
            " wizard » (new-project) contre le serveur, ou POST"
            " /v1/projects ; garder le jeton d'administration qu'il"
            " affiche, lui seul modifie ou efface. Sans jeton, le rapport"
            " reste dans reports/. Avec un jeton, rien ne s'y écrit : la"
            " mesure vit sur le serveur, dont l'adresse clôt l'analyse."
        ),
    ),
    service=Service(
        projet="erplibre_lhci",
        images=(IMAGE_LHCI_SERVEUR,),
        bind="LHCI_BIND",
        ports=(
            Port(
                "LHCI_PORT",
                4210,
                Texte(
                    en="Host port of the web interface",
                    fr="Port de l'interface web sur l'hôte",
                ),
            ),
        ),
        port_web="LHCI_PORT",
        sonde="/healthz",
        delai_pret=120,
        admin=Admin(
            indice=Texte(
                en=(
                    "No account: create a project with « lhci wizard »"
                    " (new-project) against this address; Run an analysis"
                    " asks its build token."
                ),
                fr=(
                    "Aucun compte : créer un projet par « lhci wizard »"
                    " (new-project) contre cette adresse ; Lancer une"
                    " analyse demande son jeton de téléversement."
                ),
            )
        ),
        exposition_confirmee=True,
        exposition=Texte(
            en=(
                "Anyone who reaches it reads every result, creates projects"
                " and uploads measures."
            ),
            fr=(
                "Quiconque la joint lit tous les résultats, crée des"
                " projets et téléverse des mesures."
            ),
        ),
    ),
    depot="https://github.com/GoogleChrome/lighthouse-ci",
)


# ----------------------------------------------------------------------
# sitespeed.io

# Le programme de sitespeed.io dans l'image, lancé par Node : l'entrée de
# l'image (start.sh) change d'utilisateur par chroot, ce qu'un conteneur
# lancé sous le compte de l'appelant ne peut pas.
_SITESPEED_IMAGE_PROGRAMME = "/usr/src/app/bin/sitespeed.js"


def _sitespeed_arguments(ctx):
    """Firefox sans écran, sans vidéo ni métriques visuelles (ni ffmpeg ni
    modules Python requis) ; le site HTML dans le dossier <souche>/, les
    résumés JSON dans <souche>/data/ (greffon analysisstorer)."""
    args = [
        ctx.cible,
        "-b",
        "firefox",
        "--headless",
        "-n",
        str(ctx.options.get("passages", 1)),
        "--video",
        "false",
        "--visualMetrics",
        "false",
        "--plugins.add",
        "analysisstorer",
        "--outputFolder",
        ctx.sortie(""),
    ]
    if not ctx.conteneur:
        return args, {}
    return (
        ["--max-old-space-size=2048", _SITESPEED_IMAGE_PROGRAMME] + args,
        {"HOME": "/tmp"},
    )


def _mediane(donnees, *chemin):
    """La médiane au bout de `chemin` dans un résumé sitespeed, ou None."""
    for cle in chemin:
        if not isinstance(donnees, dict):
            return None
        donnees = donnees.get(cle)
    if isinstance(donnees, dict):
        donnees = donnees.get("median")
    return donnees if isinstance(donnees, (int, float)) else None


def _sitespeed_apres(ctx, code):
    """Le score du Coach, les temps médians (FCP, LCP, chargement complet)
    et la page d'accueil du rapport HTML."""
    donnees = os.path.join(ctx.souche, "data")
    lignes = []
    coach = _lire_json(os.path.join(donnees, "coach.summary-total.json"))
    score = _mediane(coach, "score")
    if score is not None:
        lignes.append(
            _t(Texte(en="Coach: {n}/100", fr="Coach : {n}/100"), n=score)
        )
    temps = _lire_json(os.path.join(donnees, "browsertime.summary-total.json"))
    mesures = [
        ("FCP", _mediane(temps, "googleWebVitals", "firstContentfulPaint")),
        ("LCP", _mediane(temps, "googleWebVitals", "largestContentfulPaint")),
        ("fullyLoaded", _mediane(temps, "timings", "fullyLoaded")),
    ]
    morceaux = [f"{nom} {ms} ms" for nom, ms in mesures if ms is not None]
    if morceaux:
        lignes.append(" · ".join(morceaux))
    accueil = os.path.join(ctx.souche, "index.html")
    if os.path.isfile(accueil):
        lignes.append(
            _t(
                Texte(en="HTML report: {f}", fr="Rapport HTML : {f}"),
                f=accueil,
            )
        )
    return lignes


SITESPEED = Outil(
    cle="sitespeed",
    libelle="sitespeed.io",
    icone="⏱",
    resume=Texte(
        en="Load timings and best practices (Firefox)",
        fr="Temps de chargement et bonnes pratiques (Firefox)",
    ),
    categorie="performance",
    rang=30,
    genre="cli",
    licence="MIT",
    modes=(
        Npm(
            paquet="sitespeed.io",
            version=SITESPEED_VERSION,
            executable="sitespeed.io",
            node_min=(22, 0, 0),
        ),
        Conteneur(
            image=IMAGE_SITESPEED,
            rapports="/sitespeed.io",
            options=("--shm-size=2g", "--entrypoint=node"),
        ),
    ),
    version=_VERSION_NPM,
    options=(
        Question(
            "passages",
            Texte(en="Runs per URL", fr="Passages par URL"),
            "int",
            1,
            1,
            5,
        ),
    ),
    arguments=_sitespeed_arguments,
    apres=_sitespeed_apres,
    rapports=("/index.html", "/data/"),
    note=Texte(
        en=(
            "Local npm drives the Firefox of the distribution (install it"
            " first); on the first run, sitespeed.io downloads geckodriver"
            " from Mozilla's releases into its npm folder. The container"
            " (-slim image) carries its own Firefox, and nothing else."
        ),
        fr=(
            "Le npm local pilote le Firefox de la distribution (l'installer"
            " d'abord) ; au premier lancement, sitespeed.io télécharge"
            " geckodriver des publications de Mozilla dans son dossier npm."
            " Le conteneur (image -slim) porte son propre Firefox, et rien"
            " d'autre."
        ),
    ),
    depot="https://github.com/sitespeedio/sitespeed.io",
)


# ----------------------------------------------------------------------
# Yellow Lab Tools

# L'image construite ici depuis conf/external_tools/yellowlabtools/ : le mode
# « image construite ici » de la ligne de commande, et l'image du serveur,
# que le déploiement construit (Service.image_locale) avant « up ».
YLT_IMAGE = ImageLocale(
    version=YLT_VERSION,
    arguments_build={
        "YLT_SERVEUR_DEPOT": YLT_SERVEUR_DEPOT,
        "YLT_SERVEUR_COMMIT": YLT_SERVEUR_COMMIT,
    },
)
IMAGE_YLT = f"erplibre/yellowlabtools:{YLT_VERSION}"
_YLT_APPAREILS = ("phone", "tablet", "desktop", "desktop-hd")


def _ylt_commandes(dossier):
    """L'installation locale : le lanceur et son sélecteur de Node copiés
    depuis conf/, puis yellowlabtools sans aucun script d'installation —
    Puppeteer n'a rien à télécharger —, puis la reconstruction de sharp
    seul, qui pose sa bibliothèque native publiée (la libvips du système,
    d'une autre version, est ignorée). Les binaires d'optimisation
    d'images manquent : cette part de l'audit reste vide en local."""
    npm = os.path.join(dossier, "npm")
    conf = et.chemin_conf("yellowlabtools")
    noeud = os.path.join(npm, "ylt-node")
    env = {
        **SANS_TELECHARGEMENT_NAVIGATEUR,
        "SHARP_IGNORE_GLOBAL_LIBVIPS": "1",
    }
    return [
        (["mkdir", "-p", npm], None, None),
        (
            ["install", "-m", "0755", os.path.join(conf, "ylt-node"), noeud],
            None,
            None,
        ),
        (
            [
                "install",
                "-m",
                "0644",
                os.path.join(conf, "ylt-rapport.cjs"),
                os.path.join(npm, "ylt-rapport.cjs"),
            ],
            None,
            None,
        ),
        (
            [
                noeud,
                "npm",
                "install",
                "--prefix",
                npm,
                "--no-fund",
                "--no-audit",
                "--save-exact",
                "--ignore-scripts",
                f"yellowlabtools@{YLT_VERSION}",
            ],
            env,
            npm,
        ),
        ([noeud, "npm", "rebuild", "--prefix", npm, "sharp"], env, npm),
    ]


def _ylt_executable(dossier):
    """Le sélecteur de Node, quand le paquet et le lanceur sont posés."""
    npm = os.path.join(dossier, "npm")
    noeud = os.path.join(npm, "ylt-node")
    poses = (
        noeud,
        os.path.join(npm, "ylt-rapport.cjs"),
        os.path.join(npm, "node_modules", "yellowlabtools", "package.json"),
    )
    return noeud if all(os.path.isfile(p) for p in poses) else None


def _ylt_arguments(ctx):
    """Le lanceur ylt-rapport.cjs écrit <souche>.json et la capture
    <souche>.png. En local, le sélecteur de Node le lance (« node
    <lanceur> ») ; en conteneur, il est l'entrée de l'image. Phantomas
    trouve le Chromium par PHANTOMAS_CHROMIUM_EXECUTABLE."""
    args = [
        ctx.cible,
        ctx.sortie(".json"),
        f"--device={ctx.options.get('appareil', 'desktop')}",
        f"--screenshot={ctx.sortie('.png')}",
    ]
    if not ctx.conteneur:
        lanceur = os.path.join(ctx.dossier, "npm", "ylt-rapport.cjs")
        args = ["node", lanceur] + args
    env = {}
    if ctx.navigateur:
        env["PHANTOMAS_CHROMIUM_EXECUTABLE"] = ctx.navigateur
    return args, env


def _ylt_apres(ctx, code):
    """La note globale et celle de chaque catégorie du profil générique."""
    rapport = _lire_json(ctx.souche + ".json")
    try:
        profil = rapport["scoreProfiles"]["generic"]
        categories = profil["categories"]
    except (KeyError, TypeError):
        return []
    if not isinstance(profil, dict) or not isinstance(categories, dict):
        return []
    lignes = [
        _t(
            Texte(en="Global score: {n}/100", fr="Note globale : {n}/100"),
            n=profil.get("globalScore", "?"),
        )
    ]
    morceaux = [
        f"{valeur.get('label') or cle} {valeur.get('categoryScore', '?')}"
        for cle, valeur in categories.items()
        if isinstance(valeur, dict)
    ]
    if morceaux:
        lignes.append(" · ".join(morceaux))
    return lignes


YELLOWLABTOOLS = Outil(
    cle="yellowlabtools",
    libelle="Yellow Lab Tools",
    icone="🧪",
    resume=Texte(
        en="Front-end quality audit (weight, DOM, JS, CSS)",
        fr="Audit de qualité front-end (poids, DOM, JS, CSS)",
    ),
    categorie="performance",
    rang=40,
    genre="cli+service",
    licence="GPL-2.0-only",
    navigateur=True,
    modes=(
        Perso(
            nom="npm",
            libelle=Texte(
                en="local npm under Node 18 to 22 (mise if needed)",
                fr="npm local sous Node 18 à 22 (mise au besoin)",
            ),
            commandes=_ylt_commandes,
            executable=_ylt_executable,
        ),
        YLT_IMAGE,
    ),
    options=(
        Question(
            "appareil",
            Texte(en="Emulated device", fr="Appareil émulé"),
            "choix",
            "desktop",
            choix=_YLT_APPAREILS,
        ),
    ),
    arguments=_ylt_arguments,
    apres=_ylt_apres,
    rapports=(".json", ".png"),
    note=Texte(
        en=(
            "Yellow Lab Tools is dormant (last release 2023): Puppeteer 21,"
            " Node 22 at most, aging dependencies. The web interface runs"
            " the image built here, which each deployment builds first."
        ),
        fr=(
            "Yellow Lab Tools est en sommeil (dernière publication en"
            " 2023) : Puppeteer 21, Node 22 au plus, dépendances"
            " vieillissantes. L'interface web tourne sur l'image construite"
            " ici, que chaque déploiement construit d'abord."
        ),
    ),
    service=Service(
        projet="erplibre_yellowlabtools",
        images=(IMAGE_YLT,),
        image_locale=YLT_IMAGE,
        bind="YLT_BIND",
        ports=(
            Port(
                "YLT_PORT",
                4230,
                Texte(
                    en="Host port of the web interface",
                    fr="Port de l'interface web sur l'hôte",
                ),
            ),
        ),
        port_web="YLT_PORT",
        sonde="/",
        delai_pret=120,
        exposition_confirmee=True,
        exposition=Texte(
            en=(
                "Anyone who reaches it makes this machine load the address"
                " of their choice, private networks included."
            ),
            fr=(
                "Quiconque la joint fait charger par ce poste l'adresse de"
                " son choix, réseaux privés compris."
            ),
        ),
    ),
    depot="https://github.com/YellowLabTools/YellowLabTools",
)

OUTILS_CATEGORIE = [LIGHTHOUSE, LHCI, SITESPEED, YELLOWLABTOOLS]
