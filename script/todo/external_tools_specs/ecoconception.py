#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Catégorie « Écoconception ».

Ports par défaut : 4300 à 4399 (PLAGES_PORTS["ecoconception"]). Aucun outil
de la catégorie ne sert d'interface web : aucun port n'y est pris.

GreenIT-Analysis (cnumr/GreenIT-Analysis-cli) mesure l'EcoIndex d'une page
(empreinte eau et gaz à effet de serre) et contrôle ses bonnes pratiques,
en la chargeant dans Chromium par Puppeteer. Il n'est pas publié sur npm :

- en local (mode « source », Perso), un clone épinglé dans src/ et un Node
  24 épinglé que mise pose DANS le dossier privé (bin/mise/, données, cache
  et état compris) ; « npm ci » ne tire aucun navigateur, et l'outil reçoit
  le Chromium de la distribution par un lanceur qui lui rend son bac à
  sable (bin/chromium, voir greenit_arguments) ;
- en repli, une image construite ici depuis
  conf/external_tools/greenit/Dockerfile, Node sur Debian avec le Chromium
  de Debian. L'image communautaire que cite le projet n'est jamais employée :
  elle pose le navigateur propriétaire de Google.

Le Node 24 est le sien, et non celui du système, parce que l'outil exige
une version MAXIMALE de Node, que le mode Git ne sait pas dire (node_min
seulement). Son programme charge yargs 17 par require('yargs/yargs'), un
fichier sans extension d'un paquet « type: module » : Node 26 le lit comme
un module ES et l'outil meurt au démarrage, « require is not defined in ES
module scope ». Le mode Perso lance donc ce Node-là, avec le chemin du
programme en premier argument (greenit_arguments).

L'entrée de l'outil est une liste YAML de pages, et non une URL : le crochet
`fichiers` la génère depuis la cible. Un scénario de l'opérateur (YAML,
plusieurs pages, actions) la remplace ; voir la note de la fiche.

Les résultats intermédiaires (un JSON par page, globalReport.json) vont dans
« <racine de l'outil>/<dossier du rapport>/json », un dossier que l'outil
efface au début de chaque analyse. La racine de l'outil est le dossier de
son programme, pas le répertoire courant ; d'où le chemin RELATIF
« ../reports/<souche>/<fichier> » passé comme rapport :

- en local, l'outil tourne dans reports/ et sa racine est src/, deux
  dossiers frères du dossier privé : « ../reports » désigne reports/ depuis
  l'un comme depuis l'autre ;
- en conteneur, le Dockerfile pose l'outil en /greenit et le répertoire de
  travail en /reports, deux dossiers de premier niveau : « ../reports »
  désigne encore le montage des rapports.

Chaque analyse écrit ainsi tout ce qu'elle produit dans un dossier
reports/<souche>/ : le rapport, une page HTML par scénario, les captures,
et json/ que le crochet `apres` lit. Deux analyses simultanées n'y partagent
rien.
"""

import json
import os
import re
import shutil

from script.todo import external_tools as et
from script.todo.external_tools_moteur import SANS_TELECHARGEMENT_NAVIGATEUR
from script.todo.external_tools_spec import (
    ImageLocale,
    Outil,
    Perso,
    Question,
    Texte,
    duree_secondes,
    tr,
)
from script.todo.todo_i18n import get_lang

# ----------------------------------------------------------------------
# GreenIT-Analysis

GREENIT_DEPOT = "https://github.com/cnumr/GreenIT-Analysis-cli"
GREENIT_VERSION = "0.2.0"
# Le commit de l'étiquette v0.2.0, en entier : « fetch origin <commit> » ne
# suit pas une étiquette qu'on déplacerait. Le Dockerfile porte le même,
# passé aussi en --build-arg (test_external_tools_ecoconception le vérifie).
GREENIT_COMMIT = "c4fec990458591d48871d9bd0668d79962d1a9a3"

# Le Node qui fait tourner le clone local : celui de l'image du projet
# (node:24-slim), épinglé à la même version que la base du Dockerfile.
GREENIT_NODE = "24.22.3"

# Le lanceur versionné qui rend son bac à sable au Chromium du mode local,
# copié exécutable dans bin/ à l'installation.
GREENIT_LANCEUR = os.path.join(
    et.chemin_conf("greenit"), "chromium-bac-a-sable"
)

# Les appareils que simule l'outil : les clés de src/conf/sizes.js au
# commit épinglé. Une autre valeur fait refuser la commande par yargs.
GREENIT_APPAREILS = (
    "desktop",
    "galaxyS9",
    "galaxyS20",
    "iPhone8",
    "iPhone8Plus",
    "iPhoneX",
    "iPad",
)

# Le fichier du rapport dans le dossier de l'analyse, par format. Le HTML
# s'accompagne d'une page par scénario, écrite à côté de lui.
GREENIT_RAPPORTS = {
    "html": "greenit-rapport.html",
    "xlsx": "greenit-rapport.xlsx",
}

# Les essais d'une page en échec : 2 par défaut chez l'outil, réduits à un
# pour ne pas recharger trois fois un site qui répond mal.
GREENIT_ESSAIS = 1

# Le résumé affiché après l'analyse : une ligne par mesure de page, au plus
# GREENIT_LIGNES, dans la langue de l'interface (le rapport suit l'option
# « langue »). Les unités sont celles des rapports de l'outil : eau en
# centilitres, gaz à effet de serre en grammes équivalent CO2, poids
# transféré en Ko de 1000 octets (responsesSize / 1000, comme
# reportHtml.js et reportExcel.js). Les règles les moins suivies gardent
# leur clé (CompressHttp…), celle que le rapport traduit.
GREENIT_LIGNES = 10
GREENIT_OCTETS_PAR_KO = 1000
_GREENIT_RESUME = {
    "mesure": Texte(
        en=(
            "{titre}: EcoIndex {ecoindex} ({note}) · water {eau} cl ·"
            " GHG {ges} gCO2e · {requetes} requests · {ko} KB ·"
            " best practices to correct: {pratiques}"
        ),
        fr=(
            "{titre} : EcoIndex {ecoindex} ({note}) · eau {eau} cl ·"
            " GES {ges} gCO2e · {requetes} requêtes · {ko} Ko ·"
            " bonnes pratiques à corriger : {pratiques}"
        ),
    ),
    "suite": Texte(
        en="… and {n} more measures in the report",
        fr="… et {n} autres mesures dans le rapport",
    ),
    "echecs": Texte(
        en="Failed pages: {n} ({urls})",
        fr="Pages en échec : {n} ({urls})",
    ),
    "pires": Texte(
        en="Least followed rules: {regles}",
        fr="Règles les moins suivies : {regles}",
    ),
}
# Les résultats d'une page dans json/ : « 1.json », « 2.json »… ; le reste
# (globalReport.json) est la synthèse.
_GREENIT_JSON_PAGE = re.compile(r"^(\d+)\.json$")


def _greenit_texte(cle, **valeurs):
    """La ligne `cle` du résumé dans la langue de l'interface, remplie."""
    return tr(_GREENIT_RESUME[cle], get_lang()).format(**valeurs)


def greenit_chemins(dossier):
    """{« src », « mise », « node », « chromium », « programme »,
    « bundle »} : les chemins du mode local sous le dossier privé
    `dossier`.

    mise/ et le lanceur de Chromium sont rangés sous bin/, un dossier que
    les écrans des données comptent comme installation : l'effacer retire
    aussi le Node privé. « node » suit la disposition de mise
    (installs/node/<version>/bin/node) ; « bundle » est le fichier que le
    postinstall de « npm ci » construit, la preuve que l'installation est
    allée au bout.
    """
    src = os.path.join(dossier, "src")
    binaires = os.path.join(dossier, "bin")
    mise = os.path.join(binaires, "mise")
    return {
        "src": src,
        "mise": mise,
        "node": os.path.join(
            mise, "installs", "node", GREENIT_NODE, "bin", "node"
        ),
        "chromium": os.path.join(binaires, "chromium"),
        "programme": os.path.join(src, "greenit"),
        "bundle": os.path.join(src, "dist", "greenItBundle.js"),
    }


def greenit_env_mise(chemins):
    """Les variables qui gardent mise dans bin/mise/ : ses données (le Node
    installé), son cache de téléchargement et son état, qui iraient sinon
    sous le dossier personnel."""
    return {
        "MISE_DATA_DIR": chemins["mise"],
        "MISE_CACHE_DIR": os.path.join(chemins["mise"], "cache"),
        "MISE_STATE_DIR": os.path.join(chemins["mise"], "state"),
    }


def greenit_commandes(dossier):
    """[(arguments, variables, répertoire)] de l'installation locale.

    Le clone suit le chemin du mode Git : « git init » et « remote add »
    s'il manque, puis « fetch --depth 1 origin <commit> » et l'extraction
    détachée, qui servent aussi la mise à jour. « install » copie ensuite
    le lanceur de Chromium dans bin/, exécutable. mise pose Node
    GREENIT_NODE sous bin/mise/ (greenit_env_mise) et « npm ci » tourne
    sous ce Node, sans navigateur (SANS_TELECHARGEMENT_NAVIGATEUR) ; le
    postinstall construit dist/greenItBundle.js, d'où l'absence de
    --ignore-scripts. Sans mise dans le PATH, l'étape échoue sur « mise »
    introuvable : le mode conteneur reste.
    """
    chemins = greenit_chemins(dossier)
    src = chemins["src"]
    mise = shutil.which("mise") or "mise"
    env = {**greenit_env_mise(chemins), **SANS_TELECHARGEMENT_NAVIGATEUR}
    etapes = []
    if not os.path.isdir(os.path.join(src, ".git")):
        etapes += [
            (["git", "init", "--quiet", src], None, None),
            (
                ["git", "-C", src, "remote", "add", "origin", GREENIT_DEPOT],
                None,
                None,
            ),
        ]
    etapes += [
        (
            ["git", "-C", src, "fetch", "--depth", "1", "origin"]
            + [GREENIT_COMMIT],
            None,
            None,
        ),
        (["git", "-C", src, "checkout", "--detach", "FETCH_HEAD"], None, None),
        (
            ["install", "-D", "-m", "0755", GREENIT_LANCEUR]
            + [chemins["chromium"]],
            None,
            None,
        ),
        ([mise, "install", f"node@{GREENIT_NODE}"], env, dossier),
        (
            [mise, "exec", f"node@{GREENIT_NODE}", "--", "npm", "ci"]
            + ["--omit=dev", "--no-fund", "--no-audit"],
            env,
            src,
        ),
    ]
    return etapes


def greenit_executable(dossier):
    """Le Node privé quand l'installation est complète (Node, lanceur de
    Chromium exécutable et bundle présents), sinon None : c'est lui que le
    moteur lance, le programme venant en premier argument."""
    chemins = greenit_chemins(dossier)
    if (
        os.path.isfile(chemins["node"])
        and os.path.isfile(chemins["bundle"])
        and os.access(chemins["chromium"], os.X_OK)
    ):
        return chemins["node"]
    return None


GREENIT_SOURCE = Perso(
    nom="source",
    libelle=Texte(
        en="pinned clone, its own Node 24 set up by mise",
        fr="clone épinglé, son propre Node 24 posé par mise",
    ),
    commandes=greenit_commandes,
    executable=greenit_executable,
)


def _yaml_chaine(valeur):
    """`valeur` en scalaire YAML entre guillemets doubles.

    La forme JSON est un scalaire YAML valide : guillemets, barres obliques
    inverses et caractères de contrôle y sont échappés, et rien de la
    valeur (« : », « # », « - » en tête) n'est lu comme de la syntaxe.
    """
    return json.dumps(str(valeur), ensure_ascii=False)


def greenit_dossier_analyse(ctx):
    """Le nom du dossier de l'analyse dans reports/ : celui de la souche."""
    return os.path.basename(ctx.souche)


def greenit_rapport_relatif(ctx):
    """« ../reports/<souche>/<fichier> » : le rapport, vu à la fois du
    répertoire courant et de la racine de l'outil (voir l'en-tête).

    Le nom du dossier des rapports est lu dans ctx.sortie(), le chemin vu
    du processus : « reports » en local, le dernier élément de
    Conteneur.rapports en conteneur.
    """
    rapports = os.path.basename(os.path.dirname(ctx.sortie("")))
    return "/".join(
        (
            os.pardir,
            rapports,
            greenit_dossier_analyse(ctx),
            GREENIT_RAPPORTS[ctx.options["format"]],
        )
    )


def greenit_fichiers(ctx):
    """{« urls.yaml »: la liste YAML d'une page, la cible}.

    Le nom de la page est la souche : l'outil en tire le nom de sa page
    HTML de détail et l'affiche en titre du scénario. Une attente non nulle
    devient « waitForTimeout » (des millisecondes après le chargement), pour
    une page qui se construit en JavaScript.
    """
    lignes = [
        "# GreenIT-Analysis : pages à analyser, générées depuis la cible.",
        f"- name: {_yaml_chaine(greenit_dossier_analyse(ctx))}",
        f"  url: {_yaml_chaine(ctx.cible)}",
    ]
    attente = int(duree_secondes(ctx.options.get("attente", "0s")) * 1000)
    if attente > 0:
        lignes.append(f"  waitForTimeout: {attente}")
    return {"urls.yaml": "\n".join(lignes) + "\n"}


def greenit_arguments(ctx):
    """(arguments, variables) de « greenit analyse ».

    En local, le moteur lance le Node privé : le programme du clone vient
    en tête. En conteneur, le point d'entrée de l'image le porte déjà.
    L'entrée est le scénario de l'opérateur s'il en a choisi un, sinon la
    liste générée. --max_tab (40 par défaut chez l'outil) borne les pages
    ouvertes en parallèle, --retry les nouveaux essais d'une page en échec.

    L'outil lance toujours Chromium avec --no-sandbox et
    --disable-setuid-sandbox. En local, le Chromium de l'hôte charge des
    pages tierces avec les droits de l'utilisateur : PUPPETEER_EXECUTABLE_PATH
    et CHROME_PATH désignent donc le lanceur bin/chromium, qui retire ces
    deux drapeaux et exécute le Chromium du moteur (GREENIT_CHROMIUM). En
    conteneur, le bac à sable reste coupé, en root comme sans : le
    conteneur fait la frontière, rien à ajouter. TZ y suit celle de l'hôte
    quand elle est posée : sans elle, les dates du rapport sont en UTC.
    """
    options = ctx.options
    delai = int(duree_secondes(options["delai"]) * 1000)
    arguments = (
        [] if ctx.conteneur else [greenit_chemins(ctx.dossier)["programme"]]
    )
    arguments += [
        "analyse",
        ctx.scenario or ctx.fichier("urls.yaml"),
        greenit_rapport_relatif(ctx),
        f"--format={options['format']}",
        f"--language={options['langue']}",
        f"--device={options['appareil']}",
        f"--max_tab={options['onglets']}",
        f"--retry={GREENIT_ESSAIS}",
        f"--timeout={delai}",
    ]
    variables = {}
    if ctx.conteneur:
        if os.environ.get("TZ"):
            variables["TZ"] = os.environ["TZ"]
    elif ctx.navigateur:
        lanceur = greenit_chemins(ctx.dossier)["chromium"]
        variables = {
            "PUPPETEER_EXECUTABLE_PATH": lanceur,
            "CHROME_PATH": lanceur,
            "GREENIT_CHROMIUM": ctx.navigateur,
        }
    return arguments, variables


def _greenit_pratiques(page):
    """Le nombre de règles d'une page dont le niveau n'est pas « A » ; un
    niveau absent vaut « A », comme dans les rapports de l'outil."""
    return sum(
        1
        for regle in (page.get("bestPractices") or {}).values()
        if ((regle or {}).get("complianceLevel") or "A") != "A"
    )


def _greenit_mesures(page):
    """Les lignes d'une page analysée, une par mesure : le chargement
    puis chaque action du scénario, titrée par l'URL puis par le nom de
    l'action."""
    lignes = []
    pratiques = _greenit_pratiques(page)
    for rang, action in enumerate(page.get("actions") or []):
        titre = page.get("url") or page.get("name") or "?"
        if rang:
            titre = f"{titre} › {action.get('name') or rang}"
        lignes.append(
            _greenit_texte(
                "mesure",
                titre=titre,
                ecoindex=action["ecoIndex"],
                note=action["grade"],
                eau=action["waterConsumption"],
                ges=action["greenhouseGasesEmission"],
                requetes=action["nbRequest"],
                ko=round(action["responsesSize"] / GREENIT_OCTETS_PAR_KO),
                pratiques=pratiques,
            )
        )
    return lignes


def _greenit_lire_json(chemin):
    """Le contenu JSON de `chemin`, ou None s'il manque ou ne se lit pas."""
    try:
        with open(chemin, encoding="utf-8") as fichier:
            return json.load(fichier)
    except (OSError, ValueError):
        return None


def greenit_apres(ctx, code):
    """Le résumé lu dans <souche>/json/ ; [] s'il n'y a rien à lire.

    Les mesures viennent des JSON de page et non de globalReport.json, dont
    l'EcoIndex moyen (« ecoIndex ») et le compte des bonnes pratiques à
    corriger restent vides ou nuls au commit épinglé : l'outil les cherche
    au niveau du scénario, où ils ne sont jamais posés. La synthèse ne
    fournit que les règles les moins suivies (« worstRules »). Un JSON
    abîmé est sauté, jamais levé.
    """
    dossier = os.path.join(ctx.souche, "json")
    try:
        noms = os.listdir(dossier)
    except OSError:
        return []
    pages = sorted(
        (int(trouve.group(1)), nom)
        for nom in noms
        for trouve in [_GREENIT_JSON_PAGE.match(nom)]
        if trouve
    )
    mesures, echecs = [], []
    for _, nom in pages:
        scenario = _greenit_lire_json(os.path.join(dossier, nom))
        if not isinstance(scenario, dict):
            continue
        if not scenario.get("success"):
            echecs.append(str(scenario.get("url") or "?"))
            continue
        for page in scenario.get("pages") or []:
            try:
                mesures += _greenit_mesures(page)
            except (KeyError, TypeError, AttributeError, ValueError):
                continue
    lignes = mesures[:GREENIT_LIGNES]
    if len(mesures) > GREENIT_LIGNES:
        lignes.append(_greenit_texte("suite", n=len(mesures) - GREENIT_LIGNES))
    if echecs:
        lignes.append(
            _greenit_texte("echecs", n=len(echecs), urls=", ".join(echecs))
        )
    synthese = _greenit_lire_json(os.path.join(dossier, "globalReport.json"))
    regles = []
    if isinstance(synthese, dict) and isinstance(
        synthese.get("worstRules"), list
    ):
        regles = [r for r in synthese["worstRules"] if isinstance(r, str)]
    if regles:
        lignes.append(_greenit_texte("pires", regles=", ".join(regles)))
    return lignes


GREENIT = Outil(
    cle="greenit",
    libelle="GreenIT-Analysis",
    icone="🌱",
    resume=Texte(
        en="EcoIndex and eco-design best practices of a page",
        fr="EcoIndex et bonnes pratiques d'écoconception d'une page",
    ),
    categorie="ecoconception",
    rang=10,
    genre="cli",
    # Le fichier LICENSE et les en-têtes des sources disent AGPL v3 ou
    # ultérieure ; le champ « license » de package.json (ISC) les contredit
    # et ne fait pas foi.
    licence="AGPL-3.0-or-later",
    navigateur=True,
    modes=(
        GREENIT_SOURCE,
        ImageLocale(
            version=GREENIT_VERSION,
            # /dev/shm de 64 Mo par défaut : trop peu pour Chromium, dont
            # les onglets plantent sans le dire.
            options=("--shm-size=1g",),
            arguments_build={"GREENIT_COMMIT": GREENIT_COMMIT},
        ),
    ),
    options=(
        Question(
            "format",
            Texte(en="Report format", fr="Format du rapport"),
            "choix",
            "html",
            choix=tuple(GREENIT_RAPPORTS),
        ),
        Question(
            "langue",
            Texte(
                en="Report language (the summary follows the interface)",
                fr="Langue du rapport (le résumé suit l'interface)",
            ),
            "choix",
            "fr",
            choix=("fr", "en"),
        ),
        Question(
            "appareil",
            Texte(en="Device to emulate", fr="Appareil simulé"),
            "choix",
            "desktop",
            choix=GREENIT_APPAREILS,
        ),
        Question(
            "attente",
            Texte(
                en="Extra wait after the page load",
                fr="Attente après le chargement de la page",
            ),
            "duree",
            "0s",
            "0s",
            "30s",
        ),
        Question(
            "delai",
            Texte(en="Timeout per page", fr="Délai maximal par page"),
            "duree",
            "60s",
            "10s",
            "5m",
        ),
        Question(
            "onglets",
            Texte(
                en="Pages analysed at once (your scenarios)",
                fr="Pages analysées à la fois (vos scénarios)",
            ),
            "int",
            2,
            1,
            5,
        ),
    ),
    fichiers=greenit_fichiers,
    arguments=greenit_arguments,
    apres=greenit_apres,
    rapports=("/greenit-rapport.html", "/greenit-rapport.xlsx"),
    scenarios=(".yaml", ".yml"),
    note=Texte(
        en=(
            "Loads each page in Chromium with its cache disabled. A YAML"
            " scenario of yours (several pages, clicks, scrolling) replaces"
            " the generated page: the URL asked then only names the report."
            " The local mode needs mise, which sets up Node 24 in the"
            " tool's folder, and keeps Chromium's sandbox, which needs"
            " unprivileged user namespaces; without them, choose the"
            " container mode, where the container is the boundary."
            " Analyse only sites you are allowed to."
        ),
        fr=(
            "Charge chaque page dans Chromium, cache désactivé. Un scénario"
            " YAML à vous (plusieurs pages, clics, défilement) remplace la"
            " page générée : l'URL demandée ne nomme alors que le rapport."
            " Le mode local demande mise, qui pose Node 24 dans le dossier"
            " de l'outil, et garde le bac à sable de Chromium, qui demande"
            " les espaces de noms utilisateur ; sans eux, choisir le mode"
            " conteneur, où le conteneur fait la frontière."
            " N'analysez que des sites que vous avez le droit d'analyser."
        ),
    ),
    depot=GREENIT_DEPOT,
)

OUTILS_CATEGORIE = [GREENIT]
