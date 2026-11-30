#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Catégorie « Liens et exploration » : liens cassés et parcours d'un site.

Ports par défaut : 4500 à 4599 (PLAGES_PORTS["liens"]) ; aucun outil de la
catégorie ne sert d'interface web.

La charge et la garde. Chaque outil part avec des plafonds prudents, que
plafonner() réapplique : robots.txt suivi par défaut, profondeur ou débit
bornés, peu de connexions simultanées, une attente entre deux pages chez
wget et Scrapy. Ainsi réglés, lychee (une seule page), LinkChecker, muffet,
wget et Scrapy chargent leur cible comme un robot d'indexation poli : ils
restent hors de la garde. muffet, sans limite de profondeur, porte en plus
une durée maximale que le moteur applique (duree_max). HTTrack seul porte
intrusif=True : il télécharge le site entier, fichiers lourds compris, et
la copie d'un site engage aussi le droit d'auteur.

Les crochets `apres` lisent le rapport sur l'hôte et en rendent un résumé
dans la langue du CLI ; ils n'écrivent rien. Le rapport de wget est son
journal, que wget_lire_journal() lit faute de sortie structurée.

muffet n'écrit son rapport que sur sa sortie standard : le moteur la
garde en <souche>.json (sortie_standard), en local comme en conteneur, ce
qui laisse muffet à un binaire épinglé et à son image publiée.

Les codes de sortie qui disent des liens cassés, rapport complet, sont
déclarés en codes_constat : 2 pour lychee, 1 pour LinkChecker et muffet.
Celui de wget (8) dit aussi toute autre erreur d'un serveur : son résumé
le précise selon le journal.
"""

import csv
import io
import json
import os
import posixpath
import re
import urllib.parse
from collections import Counter

from script.todo.external_tools_spec import (
    CODE_DUREE_MAX,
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
    tr,
)
from script.todo.todo_i18n import get_lang

# Les lignes de détail qu'un résumé affiche au plus : le reste est dans le
# rapport.
LIGNES_MAX = 20

TOTAUX = Texte(
    en="{total} links: {ok} valid, {erreurs} broken, {autres} other",
    fr="{total} liens : {ok} valides, {erreurs} cassés, {autres} autres",
)
PROBLEMES = Texte(
    en="{erreurs} broken links, {avertissements} warnings",
    fr="{erreurs} liens cassés, {avertissements} avertissements",
)
CASSES = Texte(en="{nombre} broken links", fr="{nombre} liens cassés")
AUCUN_CASSE = Texte(en="No broken link found.", fr="Aucun lien cassé trouvé.")
ET_PLUS = Texte(
    en="... and {nombre} more in the report.",
    fr="… et {nombre} de plus dans le rapport.",
)
CODE_CASSES = Texte(
    en="Code {code}: broken links were found; the tool itself ran.",
    fr="Code {code} : des liens cassés ont été trouvés ; l'outil a tourné.",
)
RESEAU = Texte(
    en="Code 4: a network failure (unreachable host, refused connection).",
    fr="Code 4 : une panne réseau (hôte injoignable, connexion refusée).",
)
PAGES = Texte(
    en="{pages} responses: {codes}",
    fr="{pages} réponses : {codes}",
)
VERIFIEES = Texte(
    en="{nombre} URLs answered",
    fr="{nombre} adresses ont répondu",
)
DOSSIER = Texte(en="Folder: {chemin}", fr="Dossier : {chemin}")
ERREURS = Texte(en="{nombre} errors", fr="{nombre} erreurs")
RAPPORT_VIDE = Texte(
    en="No report: muffet stopped before checking; its message is above.",
    fr="Aucun rapport : muffet s'est arrêté avant de vérifier ; son message"
    " est plus haut.",
)
ROBOTS_ABSENT = Texte(
    en="When robots.txt is followed, a site without one (404) stops"
    " muffet. Answering n crawls the whole host: only on a site you are"
    " allowed to crawl.",
    fr="Quand robots.txt est suivi, un site qui n'en a pas (404) arrête"
    " muffet. Répondre n parcourt tout l'hôte : seulement sur un site qu'on"
    " a le droit de parcourir.",
)
DUREE_ATTEINTE = Texte(
    en="Maximum duration reached: muffet was stopped and its report is"
    " incomplete. Narrow the crawl (start page only) or raise the"
    " duration.",
    fr="Durée maximale atteinte : muffet a été arrêté et son rapport est"
    " incomplet. Restreindre le parcours (page de départ seule) ou allonger"
    " la durée.",
)


def _dire(texte, **valeurs):
    """`texte` dans la langue courante du CLI, ses champs remplis."""
    return tr(texte, get_lang()).format(**valeurs)


def _limiter(lignes):
    """Les LIGNES_MAX premières lignes, et le nombre des autres dit."""
    if len(lignes) <= LIGNES_MAX:
        return list(lignes)
    reste = len(lignes) - LIGNES_MAX
    return list(lignes[:LIGNES_MAX]) + [_dire(ET_PLUS, nombre=reste)]


def _lire(chemin):
    """Le texte du fichier, ou None s'il manque ou ne se lit pas."""
    try:
        with open(chemin, encoding="utf-8", errors="replace") as fichier:
            return fichier.read()
    except OSError:
        return None


def _lien(url, origine):
    """« url ← origine », ou l'url seule sans origine."""
    return f"{url} ← {origine}" if origine else str(url)


# ----------------------------------------------------------------------
# lychee : les liens d'une page, sans parcours récursif

LYCHEE_VERSION = "0.24.2"
# Les requêtes simultanées vers un même hôte, quelle que soit l'option
# « concurrence » : le plafond qui ménage le site analysé.
LYCHEE_PAR_HOTE = 2


def motif_hote_interne(cible):
    """L'expression régulière (syntaxe de lychee, crate regex) des adresses
    du même hôte que `cible`, port quelconque ; « » sans hôte.

    Une adresse IPv6 s'écrit entre crochets dans une URL : le motif les
    exige. re.escape n'échappe que de la ponctuation, que la crate regex
    accepte échappée.
    """
    hote = urllib.parse.urlsplit(cible).hostname or ""
    if not hote:
        return ""
    hote = re.escape(hote)
    if ":" in hote:
        hote = rf"\[{hote}\]"
    return rf"^https?://{hote}(:\d+)?([/?#]|$)"


def _lychee_arguments(ctx):
    options = ctx.options
    args = [
        ctx.cible,
        "--no-progress",
        "--format",
        "json",
        "--output",
        ctx.sortie(".json"),
        "--max-concurrency",
        str(options["concurrence"]),
        "--host-concurrency",
        str(min(options["concurrence"], LYCHEE_PAR_HOTE)),
        "--host-request-interval",
        options["intervalle"],
        "--timeout",
        str(options["delai"]),
        "--max-retries",
        "2",
    ]
    motif = motif_hote_interne(ctx.cible)
    if not options["externes"] and motif:
        # --include l'emporte sur toute exclusion : seul l'hôte passe.
        args += ["--include", motif, "--exclude", ".*"]
    return args, {}


def lychee_resume(donnees):
    """Les lignes du résumé d'un rapport JSON de lychee ; [] s'il n'a pas
    la forme attendue.

    Les totaux, puis chaque lien en erreur ou en délai dépassé : son code
    (ou le texte de son état), son adresse et la page qui le porte.
    """
    if not isinstance(donnees, dict) or "total" not in donnees:
        return []
    total = donnees.get("total", 0)
    ok = donnees.get("successful", 0)
    erreurs = donnees.get("errors", 0) + donnees.get("timeouts", 0)
    lignes = [
        _dire(
            TOTAUX,
            total=total,
            ok=ok,
            erreurs=erreurs,
            autres=max(total - ok - erreurs, 0),
        )
    ]
    details = []
    for carte in ("error_map", "timeout_map"):
        for source, liens in (donnees.get(carte) or {}).items():
            for lien in liens or []:
                if not isinstance(lien, dict):
                    continue
                etat = lien.get("status") or {}
                # Le texte d'une erreur réseau redit l'adresse entre
                # parenthèses : seule sa première partie reste.
                texte = str(etat.get("text") or "?").split(" (", 1)[0]
                code = etat.get("code") or texte
                details.append(f"{code} {_lien(lien.get('url'), source)}")
    return lignes + _limiter(details)


def _lychee_apres(ctx, code):
    try:
        with open(ctx.souche + ".json", encoding="utf-8") as fichier:
            lignes = lychee_resume(json.load(fichier))
    except (OSError, ValueError):
        return []
    return lignes


LYCHEE = Outil(
    cle="lychee",
    libelle="lychee",
    icone="🔗",
    resume=Texte(
        en="Links of one page, checked fast",
        fr="Liens d'une page, vérifiés vite",
    ),
    categorie="liens",
    rang=10,
    genre="cli",
    licence="Apache-2.0 OR MIT",
    modes=(
        Binaire(
            url="https://github.com/lycheeverse/lychee/releases/download/"
            "lychee-v{v}/lychee-{arch}-unknown-linux-musl.tar.gz",
            version=LYCHEE_VERSION,
            sha256={
                "x86_64": "73657a111819a30c47c08352896796f2"
                "3d64e4eb2b3ed39b6d32149241566fc5",
                "aarch64": "5d0b0e3aeab240f41920c633a6eaf975"
                "99be6eedda034b36e858ede7dba5e535",
            },
            executable="lychee",
            membre="lychee-{arch}-unknown-linux-musl/lychee",
            archs={"x86_64": "x86_64", "aarch64": "aarch64"},
        ),
        Paquet(
            binaires=("lychee",),
            commun={"lychee": "lychee"},
            par_famille={"apt-get": None, "dnf": None},
            darwin="brew install lychee",
        ),
        Conteneur(
            image=f"docker.io/lycheeverse/lychee:{LYCHEE_VERSION}-alpine"
        ),
    ),
    version=Version(("--version",), r"lychee (\d+)\.(\d+)\.(\d+)", (0, 24, 0)),
    options=(
        Question(
            "concurrence",
            Texte(
                en="Simultaneous requests (all hosts)",
                fr="Requêtes simultanées (tous hôtes)",
            ),
            "int",
            8,
            1,
            32,
        ),
        Question(
            "intervalle",
            Texte(
                en="Minimum interval between two requests to one host",
                fr="Intervalle minimal entre deux requêtes à un même hôte",
            ),
            "duree",
            "500ms",
            "100ms",
            "10s",
        ),
        Question(
            "delai",
            Texte(
                en="Timeout per request (seconds)",
                fr="Délai par requête (secondes)",
            ),
            "int",
            20,
            5,
            120,
        ),
        Question(
            "externes",
            Texte(
                en="Also check links to other sites",
                fr="Vérifier aussi les liens vers d'autres sites",
            ),
            "bool",
            True,
        ),
    ),
    arguments=_lychee_arguments,
    apres=_lychee_apres,
    codes_constat=(2,),
    rapports=(".json",),
    note=Texte(
        en="lychee checks the links of the given page only, without"
        " following them to other pages.",
        fr="lychee vérifie les liens de la page donnée seulement, sans les"
        " suivre vers d'autres pages.",
    ),
    depot="https://github.com/lycheeverse/lychee",
)


# ----------------------------------------------------------------------
# LinkChecker : parcours récursif, rapports CSV et HTML

LINKCHECKER_VERSION = "10.6.0"


def _linkchecker_arguments(ctx):
    options = ctx.options
    # LinkChecker écrit sa configuration et ses données sous les dossiers
    # XDG dès son premier lancement : ils restent dans le dossier privé,
    # et dans /tmp en conteneur, où HOME n'est pas celui de l'appelant.
    if ctx.conteneur:
        xdg = "/tmp/linkchecker"
    else:
        xdg = os.path.join(ctx.dossier, "xdg")
    args = [
        f"--recursion-level={options['profondeur']}",
        f"--threads={options['fils']}",
        f"--timeout={options['delai']}",
        "--file-output",
        f"csv/utf-8/{ctx.sortie('.csv')}",
        "--file-output",
        f"html/utf-8/{ctx.sortie('.html')}",
    ]
    if options["externes"]:
        args.append("--check-extern")
    args.append(ctx.cible)
    return args, {
        "XDG_CONFIG_HOME": f"{xdg}/config",
        "XDG_DATA_HOME": f"{xdg}/data",
    }


def linkchecker_lire_csv(texte):
    """Les lignes du CSV de LinkChecker en dictionnaires ; [] sans en-tête.

    Le fichier s'ouvre et se ferme sur des commentaires « # » ; le
    séparateur est « ; ».
    """
    lignes = [
        ligne
        for ligne in (texte or "").splitlines()
        if ligne.strip() and not ligne.startswith("#")
    ]
    if not lignes or not lignes[0].startswith("urlname;"):
        return []
    return list(csv.DictReader(io.StringIO("\n".join(lignes)), delimiter=";"))


def linkchecker_resume(lignes):
    """Le résumé des lignes du CSV : les comptes, puis chaque lien en
    erreur (valid = False) avec son résultat et sa page d'origine."""
    erreurs = [ligne for ligne in lignes if ligne.get("valid") == "False"]
    resume = [
        _dire(
            PROBLEMES,
            erreurs=len(erreurs),
            avertissements=len(lignes) - len(erreurs),
        )
    ]
    details = [
        f"{ligne.get('result') or '?'} "
        + _lien(
            ligne.get("url") or ligne.get("urlname"), ligne.get("parentname")
        )
        for ligne in erreurs
    ]
    return resume + _limiter(details)


def _linkchecker_apres(ctx, code):
    texte = _lire(ctx.souche + ".csv")
    if texte is None:
        return []
    return linkchecker_resume(linkchecker_lire_csv(texte))


LINKCHECKER = Outil(
    cle="linkchecker",
    libelle="LinkChecker",
    icone="🕸",
    resume=Texte(
        en="Broken links of a whole site, CSV and HTML reports",
        fr="Liens cassés d'un site entier, rapports CSV et HTML",
    ),
    categorie="liens",
    rang=20,
    genre="cli",
    licence="GPL-2.0-or-later",
    modes=(
        Venv(
            exigences=(f"LinkChecker=={LINKCHECKER_VERSION}",),
            executable="linkchecker",
            python_min=(3, 10),
        ),
        Paquet(
            binaires=("linkchecker",),
            commun={"linkchecker": "linkchecker"},
            par_famille={
                "pacman": None,
                "zypper": {"linkchecker": "python3-linkchecker"},
            },
        ),
        Conteneur(
            image=f"ghcr.io/linkchecker/linkchecker:{LINKCHECKER_VERSION}"
        ),
    ),
    options=(
        Question(
            "profondeur",
            Texte(
                en="Recursion depth (pages followed from the start)",
                fr="Profondeur (pages suivies depuis le départ)",
            ),
            "int",
            3,
            1,
            10,
        ),
        Question(
            "fils",
            Texte(
                en="Simultaneous checks",
                fr="Vérifications simultanées",
            ),
            "int",
            4,
            1,
            10,
        ),
        Question(
            "delai",
            Texte(
                en="Connection timeout (seconds)",
                fr="Délai de connexion (secondes)",
            ),
            "int",
            30,
            5,
            120,
        ),
        Question(
            "externes",
            Texte(
                en="Also check links to other sites (not followed further)",
                fr="Vérifier aussi les liens vers d'autres sites (sans les"
                " suivre)",
            ),
            "bool",
            False,
        ),
    ),
    arguments=_linkchecker_arguments,
    apres=_linkchecker_apres,
    codes_constat=(1,),
    rapports=(".csv", ".html"),
    note=Texte(
        en="The container image is published for x86_64 only.",
        fr="L'image de conteneur n'est publiée que pour x86_64.",
    ),
    depot="https://github.com/linkchecker/linkchecker",
)


# ----------------------------------------------------------------------
# muffet : parcours rapide d'un hôte, rapport JSON par sa sortie standard

MUFFET_VERSION = "2.11.10"
IMAGE_MUFFET = f"docker.io/raviqqe/muffet:{MUFFET_VERSION}"
MUFFET_SHA256 = {
    "amd64": "ce8d1709624333a57dc5b40d1f37406b6dd603443da019ee5fa8ab9de83be798",
    "arm64": "6036ad2d25383f1e4b459856f43add532d155ff31d18b2b401273a4cb31589a5",
}
MUFFET_URL = (
    "https://github.com/raviqqe/muffet/releases/download/v{v}/"
    "muffet_linux_{arch}.tar.gz"
)
# Les connexions ouvertes au plus, tous hôtes confondus (512 par défaut).
MUFFET_CONNEXIONS = 16


def _muffet_arguments(ctx):
    """Le rapport JSON sur la sortie standard, que le moteur garde en
    <souche>.json ; les plafonds de connexions, de débit et de délai.
    La durée maximale ne passe pas par muffet, qui n'en a aucune : le
    moteur arrête le lancement à son échéance (duree_max)."""
    options = ctx.options
    args = [
        "--format=json",
        f"--max-connections={MUFFET_CONNEXIONS}",
        f"--max-connections-per-host={options['connexions']}",
        f"--rate-limit={options['debit']}",
        f"--timeout={options['delai']}",
        "--buffer-size=8192",
        "--color=never",
    ]
    if options["robots"]:
        args.append("--follow-robots-txt")
    if options["une_page"]:
        args.append("--one-page-only")
    return args + [ctx.cible], {}


def muffet_casses(donnees):
    """[(page, lien, erreur)] du rapport JSON de muffet ; [] s'il n'a pas
    la forme attendue (une liste de pages, chacune avec ses liens)."""
    if not isinstance(donnees, list):
        return []
    trouves = []
    for page in donnees:
        if not isinstance(page, dict):
            continue
        for lien in page.get("links") or []:
            if isinstance(lien, dict) and lien.get("error"):
                trouves.append(
                    (page.get("url"), lien.get("url"), lien["error"])
                )
    return trouves


def _muffet_apres(ctx, code):
    """Le résumé du rapport. Sans rapport (une sortie standard vide ne se
    garde pas), la cause se dit : la durée maximale atteinte
    (CODE_DUREE_MAX, rapport tronqué), ou un arrêt avant toute page, que
    muffet explique sur sa sortie d'erreur ; l'absence de robots.txt n'est
    évoquée que s'il était suivi."""
    if code == CODE_DUREE_MAX:
        return [_dire(DUREE_ATTEINTE)]
    texte = _lire(ctx.souche + ".json")
    if not (texte or "").strip():
        if not code:
            return []
        lignes = [_dire(RAPPORT_VIDE)]
        if ctx.options.get("robots"):
            lignes.append(_dire(ROBOTS_ABSENT))
        return lignes
    try:
        casses = muffet_casses(json.loads(texte))
    except ValueError:
        return []
    if not casses:
        return [_dire(AUCUN_CASSE)]
    details = [f"{err} {_lien(lien, page)}" for page, lien, err in casses]
    return [_dire(CASSES, nombre=len(casses))] + _limiter(details)


MUFFET = Outil(
    cle="muffet",
    libelle="muffet",
    icone="🧁",
    resume=Texte(
        en="Fast broken-link crawl of one host",
        fr="Parcours rapide des liens cassés d'un hôte",
    ),
    categorie="liens",
    rang=30,
    genre="cli",
    licence="MIT",
    modes=(
        Binaire(
            url=MUFFET_URL,
            version=MUFFET_VERSION,
            sha256=MUFFET_SHA256,
            executable="muffet",
            membre="muffet",
        ),
        Conteneur(image=IMAGE_MUFFET),
    ),
    version=Version(("--version",), r"(\d+)\.(\d+)\.(\d+)", (2, 0, 0)),
    options=(
        Question(
            "connexions",
            Texte(
                en="Simultaneous connections to the site",
                fr="Connexions simultanées vers le site",
            ),
            "int",
            4,
            1,
            8,
        ),
        Question(
            "debit",
            Texte(
                en="Requests per second, at most",
                fr="Requêtes par seconde, au plus",
            ),
            "int",
            5,
            1,
            20,
        ),
        Question(
            "delai",
            Texte(
                en="Timeout per request (seconds)",
                fr="Délai par requête (secondes)",
            ),
            "int",
            20,
            5,
            120,
        ),
        Question(
            "robots",
            Texte(
                en="Follow robots.txt (muffet stops if the site has none)",
                fr="Suivre robots.txt (muffet s'arrête si le site n'en a pas)",
            ),
            "bool",
            True,
        ),
        Question(
            "une_page",
            Texte(
                en="Only the links of the start page",
                fr="Seulement les liens de la page de départ",
            ),
            "bool",
            False,
        ),
        Question(
            "duree_max",
            Texte(
                en="Maximum duration of the crawl",
                fr="Durée maximale du parcours",
            ),
            "duree",
            "30m",
            "1m",
            "4h",
        ),
    ),
    arguments=_muffet_arguments,
    apres=_muffet_apres,
    rapports=(".json",),
    codes_constat=(1,),
    sortie_standard=".json",
    sortie_ecran=False,
    duree_max="duree_max",
    note=Texte(
        en="muffet follows every page of the host (no depth limit), at the"
        " capped rate and within the maximum duration, and checks each"
        " outgoing link once.",
        fr="muffet suit chaque page de l'hôte (sans limite de profondeur), au"
        " débit plafonné et dans la durée maximale, et vérifie une fois"
        " chaque lien sortant.",
    ),
    depot="https://github.com/raviqqe/muffet",
)


# ----------------------------------------------------------------------
# wget --spider : parcours récursif, journal mis en forme

_WGET_REPONSE = re.compile(r"\sURL: ?(\S+)")
_WGET_CASSES = re.compile(r"^Found (\d+|no) broken links?\.$")


def _wget_arguments(ctx):
    options = ctx.options
    rapports = posixpath.dirname(ctx.sortie(""))
    return (
        [
            "--spider",
            "--recursive",
            f"--level={options['profondeur']}",
            # Les pages lues pour en tirer les liens passent par reports/
            # puis s'effacent : rien ne s'écrit ailleurs.
            "--no-directories",
            f"--directory-prefix={rapports}",
            "--no-verbose",
            f"--wait={options['attente']}",
            "--random-wait",
            "--execute=robots=on",
            "--tries=2",
            f"--timeout={options['delai']}",
            f"--output-file={ctx.sortie('.log')}",
            ctx.cible,
        ],
        # Le journal en anglais : wget traduit ses messages, que
        # wget_lire_journal reconnaît.
        {"LC_ALL": "C"},
    )


def wget_lire_journal(texte):
    """{« verifiees », « casses », « termine »} d'un journal de
    « wget --spider --no-verbose » écrit sous LC_ALL=C.

    « verifiees » : les adresses qui ont répondu, sans doublon, dans
    l'ordre ; « casses » : la liste qui suit « Found N broken links. » ;
    « termine » : le journal porte sa ligne de fin (« FINISHED »).
    """
    verifiees, casses, termine = [], [], False
    lignes = (texte or "").splitlines()
    rang = 0
    while rang < len(lignes):
        ligne = lignes[rang].strip()
        rang += 1
        if ligne.startswith("FINISHED"):
            termine = True
        trouve = _WGET_REPONSE.search(ligne)
        if trouve and trouve.group(1) not in verifiees:
            verifiees.append(trouve.group(1))
        trouve = _WGET_CASSES.match(ligne)
        if not trouve or trouve.group(1) == "no":
            continue
        while rang < len(lignes) and not lignes[rang].strip():
            rang += 1
        while rang < len(lignes) and lignes[rang].strip():
            casses.append(lignes[rang].strip())
            rang += 1
    return {"verifiees": verifiees, "casses": casses, "termine": termine}


def _wget_apres(ctx, code):
    """Le résumé du journal <souche>.log ; [] sans journal."""
    texte = _lire(ctx.souche + ".log")
    if texte is None:
        return []
    lu = wget_lire_journal(texte)
    lignes = [_dire(VERIFIEES, nombre=len(lu["verifiees"]))]
    if lu["casses"]:
        lignes.append(_dire(CASSES, nombre=len(lu["casses"])))
        lignes += _limiter(lu["casses"])
    else:
        lignes.append(_dire(AUCUN_CASSE))
    if code == 8 and lu["casses"]:
        lignes.append(_dire(CODE_CASSES, code=code))
    elif code == 4:
        lignes.append(_dire(RESEAU))
    return lignes


WGET_SPIDER = Outil(
    cle="wget_spider",
    libelle="Wget --spider",
    icone="🕷",
    resume=Texte(
        en="Recursive link check of a site, one request at a time",
        fr="Vérification récursive des liens d'un site, une requête à la fois",
    ),
    categorie="liens",
    rang=40,
    genre="cli",
    licence="GPL-3.0-or-later",
    modes=(
        Paquet(
            # wget1 d'abord : chez Fedora, « wget » est Wget2, dont le
            # journal n'a pas la même forme.
            binaires=("wget1", "wget"),
            commun={"wget": "wget"},
            par_famille={"dnf": {"wget": "wget1"}},
            darwin="brew install wget",
            notes={
                "dnf": Texte(
                    en="On Fedora, GNU Wget 1.x is the wget1 package; wget"
                    " is Wget2 there.",
                    fr="Chez Fedora, GNU Wget 1.x est le paquet wget1 ; wget"
                    " y est Wget2.",
                )
            },
        ),
        ImageLocale(version="1.25.0"),
    ),
    # « GNU Wget2 » ne répond pas au motif : Wget2 se fait refuser. \s
    # admet l'espace insécable des messages traduits.
    version=Version(
        ("--version",), r"GNU Wget\s(\d+)\.(\d+)(?:\.(\d+))?", (1, 20)
    ),
    options=(
        Question(
            "profondeur",
            Texte(
                en="Recursion depth (pages followed from the start)",
                fr="Profondeur (pages suivies depuis le départ)",
            ),
            "int",
            3,
            1,
            10,
        ),
        Question(
            "attente",
            Texte(
                en="Wait between two requests (seconds, randomised)",
                fr="Attente entre deux requêtes (secondes, aléatoire)",
            ),
            "int",
            1,
            1,
            10,
        ),
        Question(
            "delai",
            Texte(
                en="Timeout per request (seconds)",
                fr="Délai par requête (secondes)",
            ),
            "int",
            20,
            5,
            120,
        ),
    ),
    arguments=_wget_arguments,
    apres=_wget_apres,
    rapports=(".log",),
    note=Texte(
        en="wget stays on the start host: links to other sites are not"
        " checked.",
        fr="wget reste sur l'hôte de départ : les liens vers d'autres sites"
        " ne sont pas vérifiés.",
    ),
    depot="https://www.gnu.org/software/wget/",
)


# ----------------------------------------------------------------------
# Scrapy : araignée générique fournie, rapport JSON Lines

SCRAPY_VERSION = "2.20.0"

# L'araignée générique écrite à côté du rapport (crochet `fichiers`).
# « __CIBLE__ » y devient la cible, littéral Python.
ARAIGNEE_SCRAPY = '''"""Araignée générique : parcourt un site sans quitter son hôte.

Elle part de start_url (« -a start_url=... », sinon CIBLE), suit les liens
des pages HTML du même hôte et rend un élément par réponse : adresse, code
HTTP, page d'origine, profondeur, type de contenu, titre.

Seul l'hôte exact de start_url est suivi, port quelconque : allowed_domains
admet aussi tous ses sous-domaines, d'où garder_hote(), qui écarte toute
requête extraite vers un autre nom. Une redirection vers un autre hôte est
lue une fois, comme un lien vérifié, et ses liens ne se suivent que vers
l'hôte de départ. Les réponses 4xx
et 5xx lui parviennent par HTTPERROR_ALLOW_ALL, posé sur la ligne de
commande avec la profondeur, le nombre de pages, l'attente et robots.txt.
Elle n'écrit aucun fichier et ne soumet aucun formulaire.
"""

from urllib.parse import urlsplit

from scrapy.http import TextResponse
from scrapy.linkextractors import LinkExtractor
from scrapy.spiders import CrawlSpider, Rule

CIBLE = __CIBLE__


class AraigneeSite(CrawlSpider):
    name = "erplibre_site"
    rules = (
        Rule(
            LinkExtractor(),
            callback="parse_page",
            follow=True,
            process_request="garder_hote",
        ),
    )

    def __init__(self, start_url=None, *args, **kwargs):
        start_url = start_url or CIBLE
        self.start_urls = [start_url]
        self.hote = urlsplit(start_url).hostname
        self.allowed_domains = [self.hote]
        super().__init__(*args, **kwargs)

    def garder_hote(self, request, response):
        """La requête si son hôte est exactement celui de départ ; None
        l'écarte."""
        if urlsplit(request.url).hostname == self.hote:
            return request
        return None

    def parse_start_url(self, response):
        return self.parse_page(response)

    def parse_page(self, response):
        referer = response.request.headers.get("Referer") or b""
        content_type = response.headers.get("Content-Type") or b""
        titre = None
        if isinstance(response, TextResponse):
            titre = response.css("title::text").get()
        yield {
            "url": response.url,
            "status": response.status,
            "referer": referer.decode("latin-1") or None,
            "depth": response.meta.get("depth", 0),
            "content_type": content_type.decode("latin-1"),
            "title": titre.strip() if titre else None,
        }
'''


def _scrapy_fichiers(ctx):
    return {
        "araignee.py": ARAIGNEE_SCRAPY.replace("__CIBLE__", repr(ctx.cible))
    }


def _scrapy_arguments(ctx):
    options = ctx.options
    script = ctx.scenario or ctx.fichier("araignee.py")
    reglages = {
        "DEPTH_LIMIT": options["profondeur"],
        "CLOSESPIDER_PAGECOUNT": options["pages"],
        "CLOSESPIDER_TIMEOUT": int(duree_secondes(options["duree_max"])),
        "DOWNLOAD_DELAY": f"{duree_secondes(options['attente']):g}",
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "AUTOTHROTTLE_ENABLED": True,
        "ROBOTSTXT_OBEY": True,
        "HTTPERROR_ALLOW_ALL": True,
        # La console telnet et le contrôle à distance ouvrent chacun un port
        # local qui exécute du code dans le processus ; le second écrit en
        # plus un fichier de travail dans le profil de l'utilisateur.
        "TELNETCONSOLE_ENABLED": False,
        "REMOTE_CONTROL_ENABLED": False,
        "LOG_LEVEL": "INFO",
    }
    args = ["runspider", script, "-a", f"start_url={ctx.cible}"]
    args += ["-O", ctx.sortie(".jsonl")]
    for nom, valeur in reglages.items():
        args += ["-s", f"{nom}={valeur}"]
    # runspider importe l'araignée : sans cette variable, Python écrirait
    # __pycache__/ dans reports/, hors des produits de la souche.
    return args, {"PYTHONDONTWRITEBYTECODE": "1"}


def scrapy_resume(texte):
    """Le résumé d'un rapport JSON Lines de l'araignée : le nombre de
    réponses par code HTTP, puis chaque réponse 4xx ou 5xx avec sa page
    d'origine. Une ligne illisible est sautée ; [] sans réponse."""
    elements = []
    for ligne in (texte or "").splitlines():
        try:
            element = json.loads(ligne)
        except ValueError:
            continue
        if isinstance(element, dict) and "status" in element:
            elements.append(element)
    if not elements:
        return []
    codes = Counter(str(e.get("status")) for e in elements)
    resume = [
        _dire(
            PAGES,
            pages=len(elements),
            codes=", ".join(f"{c}×{n}" for c, n in sorted(codes.items())),
        )
    ]
    details = [
        f"{e.get('status')} {_lien(e.get('url'), e.get('referer'))}"
        for e in elements
        if isinstance(e.get("status"), int) and e["status"] >= 400
    ]
    return resume + _limiter(details)


def _scrapy_apres(ctx, code):
    texte = _lire(ctx.souche + ".jsonl")
    return scrapy_resume(texte) if texte is not None else []


SCRAPY = Outil(
    cle="scrapy",
    libelle="Scrapy",
    icone="🪲",
    resume=Texte(
        en="Polite crawl of a site, one line per page (JSON Lines)",
        fr="Parcours poli d'un site, une ligne par page (JSON Lines)",
    ),
    categorie="liens",
    rang=50,
    genre="cli",
    licence="BSD-3-Clause",
    modes=(
        Venv(
            exigences=(f"scrapy=={SCRAPY_VERSION}",),
            executable="scrapy",
            python_min=(3, 11),
            binaires_seuls=True,
        ),
        Paquet(
            binaires=("scrapy",),
            commun={"scrapy": "python3-scrapy"},
            par_famille={
                "pacman": {"scrapy": "scrapy"},
                "zypper": {"scrapy": "python313-Scrapy"},
            },
            darwin="brew install scrapy",
        ),
        ImageLocale(version=SCRAPY_VERSION),
    ),
    version=Version(("version",), r"Scrapy (\d+)\.(\d+)\.(\d+)", (2, 8, 0)),
    options=(
        Question(
            "profondeur",
            Texte(
                en="Depth (links followed from the start)",
                fr="Profondeur (liens suivis depuis le départ)",
            ),
            "int",
            3,
            1,
            20,
        ),
        Question(
            "pages",
            Texte(
                en="Pages at most, then the crawl stops",
                fr="Pages au plus, puis le parcours s'arrête",
            ),
            "int",
            500,
            1,
            5000,
        ),
        Question(
            "attente",
            Texte(
                en="Minimum wait between two pages",
                fr="Attente minimale entre deux pages",
            ),
            "duree",
            "1s",
            "500ms",
            "10s",
        ),
        Question(
            "duree_max",
            Texte(
                en="Maximum duration of the crawl",
                fr="Durée maximale du parcours",
            ),
            "duree",
            "30m",
            "1m",
            "4h",
        ),
    ),
    fichiers=_scrapy_fichiers,
    arguments=_scrapy_arguments,
    apres=_scrapy_apres,
    rapports=(".jsonl",),
    scenarios=(".py",),
    note=Texte(
        en="The generated spider stays on the target host; your own spiders"
        " (.py) go in scenarios/.",
        fr="L'araignée générée reste sur l'hôte de la cible ; vos propres"
        " araignées (.py) vont dans scenarios/.",
    ),
    depot="https://github.com/scrapy/scrapy",
)


# ----------------------------------------------------------------------
# HTTrack : copie d'un site, plafonnée ; WebHTTrack n'est pas offert

_HTTRACK_ERREUR = re.compile(r"\bError:\s*(.*)$")
_HTTRACK_FIN = re.compile(r"mirror complete in .*$")


def _httrack_arguments(ctx):
    options = ctx.options
    args = [ctx.cible, "-O", ctx.sortie(".httrack")]
    if options["action"] == "links":
        args.append("--spider")
    else:
        args.append(f"-M{options['taille_mo'] * 1000 * 1000}")
    args += [
        f"-r{options['profondeur']}",
        f"-c{options['connexions']}",
        f"-%c{options['par_seconde']}",
        f"-A{options['debit_ko'] * 1000}",
        f"-E{int(duree_secondes(options['duree_max']))}",
        # robots.txt toujours suivi ; aucune question posée.
        "-s2",
        "-q",
    ]
    return args, {}


def httrack_resume(texte):
    """Le résumé de hts-log.txt : la ligne de fin (liens parcourus,
    fichiers écrits), puis chaque erreur ; [] sans journal."""
    if not texte:
        return []
    resume, erreurs = [], []
    for ligne in texte.splitlines():
        fin = _HTTRACK_FIN.search(ligne)
        if fin:
            resume = [fin.group(0).strip()]
        erreur = _HTTRACK_ERREUR.search(ligne)
        if erreur:
            erreurs.append(erreur.group(1).strip())
    if erreurs:
        resume.append(_dire(ERREURS, nombre=len(erreurs)))
    return resume + _limiter(erreurs)


def _httrack_apres(ctx, code):
    dossier = ctx.souche + ".httrack"
    lignes = httrack_resume(_lire(os.path.join(dossier, "hts-log.txt")))
    if os.path.isdir(dossier):
        lignes.append(_dire(DOSSIER, chemin=dossier))
    return lignes


HTTRACK = Outil(
    cle="httrack",
    libelle="HTTrack",
    icone="🪞",
    resume=Texte(
        en="Copy of a site for offline reading, capped",
        fr="Copie d'un site pour lecture hors ligne, plafonnée",
    ),
    categorie="liens",
    rang=60,
    genre="cli",
    licence="GPL-3.0-or-later",
    modes=(
        Paquet(
            binaires=("httrack",),
            commun={"httrack": "httrack"},
            darwin="brew install httrack",
        ),
        ImageLocale(version="3.49.6"),
    ),
    options=(
        Question(
            "action",
            Texte(
                en="mirror: copy the site; links: test the links, nothing"
                " kept",
                fr="mirror : copier le site ; links : tester les liens, rien"
                " gardé",
            ),
            "choix",
            "mirror",
            choix=("mirror", "links"),
        ),
        Question(
            "profondeur",
            Texte(
                en="Depth (links followed from the start)",
                fr="Profondeur (liens suivis depuis le départ)",
            ),
            "int",
            3,
            1,
            10,
        ),
        Question(
            "connexions",
            Texte(
                en="Simultaneous connections",
                fr="Connexions simultanées",
            ),
            "int",
            2,
            1,
            4,
        ),
        Question(
            "par_seconde",
            Texte(
                en="New connections per second, at most",
                fr="Nouvelles connexions par seconde, au plus",
            ),
            "int",
            2,
            1,
            5,
        ),
        Question(
            "debit_ko",
            Texte(
                en="Bandwidth, at most (kB/s)",
                fr="Bande passante, au plus (ko/s)",
            ),
            "int",
            250,
            10,
            2000,
        ),
        Question(
            "taille_mo",
            Texte(
                en="Size of the copy, at most (MB)",
                fr="Taille de la copie, au plus (Mo)",
            ),
            "int",
            200,
            1,
            2000,
        ),
        Question(
            "duree_max",
            Texte(
                en="Maximum duration",
                fr="Durée maximale",
            ),
            "duree",
            "30m",
            "1m",
            "4h",
        ),
    ),
    arguments=_httrack_arguments,
    apres=_httrack_apres,
    rapports=(".httrack",),
    intrusif=True,
    note=Texte(
        en="HTTrack downloads the site, heavy files included: copying a site"
        " also needs the right to copy it. The WebHTTrack interface is not"
        " offered.",
        fr="HTTrack télécharge le site, fichiers lourds compris : le copier"
        " demande aussi d'en avoir le droit. L'interface WebHTTrack n'est"
        " pas offerte.",
    ),
    depot="https://github.com/xroche/httrack",
)


OUTILS_CATEGORIE = [LYCHEE, LINKCHECKER, MUFFET, WGET_SPIDER, SCRAPY, HTTRACK]
