#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Résoudre l'écart d'un dépôt d'addons à son gel.

Les dépôts viennent de `repo_state.py snapshot` : chaque entrée porte
« path », « url » (celle du manifeste), « head », « branch »,
« manifest_branch », « freeze_revision » et « freeze », l'écart de HEAD au
commit gelé (« alignment »). Ce module ÉCRIT : il déplace des HEAD et
réécrit les fichiers du gel, et chaque appelant demande d'abord.

Deux résolutions, selon le sens de l'écart :

- remettre au gel — HEAD est en retard sur le gel, ou le commit gelé manque
  au clone. Le commit est rapatrié depuis l'URL du manifeste et non depuis
  le remote du clone : un projet dont le manifeste a changé de fork garde
  l'ancien remote jusqu'à la prochaine synchronisation, et le commit gelé
  n'y est pas. Un clone tronqué le reçoit en profondeur 1. HEAD est ensuite
  détaché sur lui, comme git-repo le laisse ; une branche locale reste où
  elle était. Une HEAD détachée dont le commit n'est tenu par aucune
  référence ni publié à l'URL du manifeste n'est jamais déplacée : ses
  commits ne seraient plus que dans le reflog.
- mettre à jour le gel — HEAD porte des commits que le gel n'a pas, ou le
  dépôt n'a encore aucun gel (« sans_gel »). HEAD devient le gel, dans les
  fichiers sources qui portaient l'ancien (`fichiers_manifeste`), ou, sans
  ancien gel, dans le fichier de la version active qui déclare le dépôt ;
  mais seulement s'il est publié : un gel que personne d'autre ne peut
  rapatrier casse l'installation suivante.

Un dépôt aux fichiers modifiés n'est jamais touché. Un écart dans les deux
sens (« decale »), ou que le clone tronqué ne permet pas de mesurer
(« indetermine »), demande un choix humain : il est seulement classé.
"""

import glob
import os
import re
import shlex
import subprocess

from script.git import git_freeze_manifest, manifest_freeze

DELAI_GIT = 60
DELAI_RESEAU = 300

# L'écart d'un dépôt cloné qu'aucun « freeze-revision » ne fige encore.
SANS_GEL = "sans_gel"
# Les états de `repo_state` d'une entrée qui n'est pas un clone du
# manifeste à geler.
ETATS_NON_GELABLES = ("absent", "hors_manifeste", "erreur")

REMETTRE = "remettre"
MAJ_GEL = "maj_gel"
SALES = "sales"
MANUELS = "manuels"
# L'alignement de « freeze » qui mène à chaque résolution.
PAR_ALIGNEMENT = {
    "en_retard": REMETTRE,
    "introuvable": REMETTRE,
    "en_avance": MAJ_GEL,
    SANS_GEL: MAJ_GEL,
    "decale": MANUELS,
    "indetermine": MANUELS,
    "erreur": MANUELS,
}


def git(clone, *args, delai=DELAI_GIT):
    """`git -C clone args` ; rend le CompletedProcess, sans lever : le code
    127 dit que git manque, 124 que le délai a expiré."""
    try:
        return subprocess.run(
            ["git", "-C", clone, *args],
            capture_output=True,
            text=True,
            timeout=delai,
            stdin=subprocess.DEVNULL,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", "timeout")
    except OSError as exc:
        return subprocess.CompletedProcess(args, 127, "", str(exc))


def hors_gel(depot):
    """L'alignement de `depot` à son gel quand il n'y est pas, sinon None.

    SANS_GEL pour un clone du manifeste dont HEAD se lit et qui n'a aucun
    « freeze-revision » : rien ne le fige, il suit sa branche."""
    alignement = (depot.get("freeze") or {}).get("alignment")
    if (
        alignement is None
        and not depot.get("freeze_revision")
        and depot.get("head")
        and depot.get("state") not in ETATS_NON_GELABLES
    ):
        return SANS_GEL
    return None if alignement in (None, "conforme") else alignement


def classer(depots, est_sale):
    """{résolution: [dépôts]} pour les dépôts hors de leur gel.

    `est_sale(depot)` dit si le clone a des fichiers modifiés : un tel dépôt
    va dans SALES quel que soit son écart, et rien ne le déplace."""
    classes = {REMETTRE: [], MAJ_GEL: [], SALES: [], MANUELS: []}
    for depot in depots:
        alignement = hors_gel(depot)
        if not alignement:
            continue
        if est_sale(depot):
            classes[SALES].append(depot)
        else:
            classes[PAR_ALIGNEMENT.get(alignement, MANUELS)].append(depot)
    return classes


class _Git:
    """`git -C <clone>` pour un dépôt du checkout. Chaque appel passe
    d'abord à `noter`, quand il est donné, sous la forme qu'on retaperait
    depuis la racine : « git -C <chemin relatif> … »."""

    def __init__(self, racine, chemin, noter=None):
        self.clone = os.path.join(racine, chemin)
        self.chemin = chemin
        self.noter = noter

    def __call__(self, *args, delai=DELAI_GIT):
        if self.noter:
            self.noter(shlex.join(["git", "-C", self.chemin, *args]))
        return git(self.clone, *args, delai=delai)


def _sale(g):
    """Vrai si le clone a des fichiers suivis modifiés ou des fichiers non
    suivis que rien n'ignore ; None si git ne répond pas."""
    fait = g("status", "--porcelain")
    if fait.returncode != 0:
        return None
    return bool(fait.stdout.strip())


def _a_le_commit(g, sha):
    return g("cat-file", "-e", f"{sha}^{{commit}}").returncode == 0


def _superficiel(g):
    return g("rev-parse", "--is-shallow-repository").stdout.strip() == "true"


def _tete_tenue(g, depot):
    """Vrai si le commit de HEAD est gardé ailleurs que par HEAD : une
    branche locale ou distante, ou une étiquette, du clone le contient, ou
    il est publié à l'URL du manifeste (`_publie_a_l_url`). Les références
    du clone se lisent d'abord, sans réseau ; l'URL n'est interrogée qu'à
    défaut, ce qui couvre un commit rapatrié seul (FETCH_HEAD), comme le
    laisse un changement de fork. Dans un clone tronqué, un commit que
    seule HEAD atteint et qui est un bord du clone (son parent manque) a
    forcément été rapatrié d'un distant : il est tenu, sans réseau ; l'URL
    n'y est lue que pour ses pointes, sans approfondir le clone. Faux dans
    le doute : git ou l'URL qui ne répondent pas."""
    fait = g(
        "for-each-ref",
        "--count=1",
        "--contains",
        "HEAD",
        "refs/heads",
        "refs/remotes",
        "refs/tags",
    )
    if fait.returncode == 0 and fait.stdout.strip():
        return True
    head = g("rev-parse", "HEAD").stdout.strip()
    if not head:
        return False
    tronque = _superficiel(g)
    if tronque and _seulement_des_bords(g):
        return True
    return _publie_a_l_url(g, depot, head, approfondir=not tronque) is True


def _seulement_des_bords(g):
    """Vrai si chaque commit que seule HEAD atteint est un bord du clone
    tronqué, listé dans son fichier « shallow » : aucun n'a été créé ici,
    puisqu'un commit local a toujours son parent."""
    fait = g("rev-list", "HEAD", "--not", "--branches", "--remotes", "--tags")
    seuls = fait.stdout.split()
    if fait.returncode != 0 or not seuls:
        return False
    chemin = g("rev-parse", "--git-path", "shallow").stdout.strip()
    try:
        with open(os.path.join(g.clone, chemin)) as fh:
            bords = set(fh.read().split())
    except OSError:
        return False
    return all(sha in bords for sha in seuls)


def _publie_a_l_url(g, depot, head, approfondir=True):
    """True si `head` est la pointe d'une branche à l'URL du manifeste, ou,
    avec `approfondir`, un ancêtre de la branche du manifeste ou de la
    branche locale courante une fois rapatriées ; False sinon ; None quand
    l'URL manque ou ne répond pas."""
    url = depot.get("url")
    if not url or not head:
        return None
    tetes = _tetes_distantes(g, url)
    if tetes is None:
        return None
    if head in tetes:
        return True
    if not approfondir:
        return False
    branches = [b for b in (depot.get("manifest_branch"), depot.get("branch")) if b]
    return any(_contenu_dans(g, url, b, head) for b in dict.fromkeys(branches))


def _laisse_des_orphelins(g, sha, depot):
    """Vrai si détacher HEAD sur `sha` laisse des commits que rien ne
    garde : HEAD n'est pas un ancêtre de `sha`, et son commit n'est tenu
    par aucune référence ni publié (`_tete_tenue`). C'est le cas d'une HEAD
    détachée qui porte des commits locaux : le reflog seul les
    retiendrait."""
    if g("merge-base", "--is-ancestor", "HEAD", sha).returncode == 0:
        return False
    return not _tete_tenue(g, depot)


def _courriel_du_committer(g):
    """Le courriel du committer tel que git-repo le lit (« git var
    GIT_COMMITTER_IDENT »), qui suit GIT_COMMITTER_EMAIL, `user.email`
    et l'adresse déduite par git ; "" quand git ne le donne pas."""
    ident = g("var", "GIT_COMMITTER_IDENT").stdout
    trouve = re.search(r"<([^>]*)>", ident)
    return trouve.group(1) if trouve else ""


def _branche_perdrait(g, branche, cible):
    """Vrai si « repo sync » ferait perdre des commits à la branche locale
    `branche`, extraite, en la posant sur `cible` (None : inconnue).

    La règle est celle de git-repo : une branche sans amont suivi
    (« branch.<nom>.merge ») est quittée, et garde ses commits. Une branche
    qui suit un amont garde, rebasés, ses commits locaux depuis le plus
    ancien de ceux dont le committer est l'utilisateur
    (`_courriel_du_committer`), et perd ceux d'avant
    — tous, quand aucun n'est de lui (« reset --hard »). Ces commits ne sont
    perdus que si aucune autre référence (une autre branche, un distant, une
    étiquette) ne contient le plus récent d'entre eux. Faux dans le doute
    seulement quand git ne répond pas pour la configuration : l'échec du
    journal compte comme une perte."""
    if g("config", "--get", f"branch.{branche}.merge").returncode != 0:
        return False
    moi = _courriel_du_committer(g)
    if cible and not _a_le_commit(g, cible):
        # Pas encore rapatriée : la synchronisation la rapatrie d'abord.
        cible = None
    plage = [f"{cible}..HEAD"] if cible else ["HEAD", "--not", "--remotes"]
    fait = g("log", "--format=%H %ce", *plage)
    if fait.returncode != 0:
        return True
    commits = [ligne.split(" ", 1) for ligne in fait.stdout.splitlines() if ligne]
    # Du plus récent au plus ancien : ceux d'après le plus ancien des miens
    # sont jetés.
    miens = [i for i, (_c, courriel) in enumerate(commits) if courriel == moi]
    perdus = commits[miens[-1] + 1 :] if miens else commits
    if not perdus:
        return False
    fait = g(
        "for-each-ref",
        "--format=%(refname)",
        "--contains",
        perdus[0][0],
        "refs/heads",
        "refs/remotes",
        "refs/tags",
    )
    if fait.returncode != 0:
        return True
    autres = [ref for ref in fait.stdout.split() if ref != f"refs/heads/{branche}"]
    return not autres


def synchro_perdrait(racine, depot, gel=True, noter=None):
    """Vrai si une synchronisation (« repo sync ») ferait perdre des
    commits de `depot`, une entrée de `repo_state.snapshot`.

    Sa cible est le commit gelé avec `gel` (une synchronisation en mode
    gelé, FREEZE=1), sinon, ou sans gel, la cible du manifeste local
    (« target »). Une HEAD qui est la cible ou l'un de ses ancêtres avance
    sans rien perdre. Une HEAD détachée qui s'en écarte est déplacée
    (« discarding N commits ») : ses commits sont perdus si rien d'autre ne
    les tient (`_tete_tenue`). Une branche suit la règle de git-repo
    (`_branche_perdrait`). `noter` comme pour `remettre_au_gel`."""
    head = depot.get("head")
    if not head or not depot.get("path"):
        return False
    cible = (depot.get("freeze_revision") if gel else None) or depot.get("target")
    if cible and cible == head:
        return False
    g = _Git(racine, depot["path"], noter)
    if cible and g("merge-base", "--is-ancestor", "HEAD", cible).returncode == 0:
        return False
    if not depot.get("branch"):
        return not _tete_tenue(g, depot)
    return _branche_perdrait(g, depot["branch"], cible)


def depots_en_danger(racine, gel=True, depots=None, parallele=8):
    """Les dépôts dont une synchronisation ferait perdre des commits
    (`synchro_perdrait`), dans l'ordre de `depots`.

    Sans `depots`, ils viennent d'un instantané lu à l'instant
    (`repo_state.snapshot`) : un commit fait depuis un bilan plus ancien
    compte. `parallele` dépôts se vérifient à la fois ; seule une HEAD
    détachée qu'aucune référence ne tient interroge le réseau."""
    if depots is None:
        from script.git import repo_state

        donnees, _code = repo_state.snapshot(str(racine))
        depots = (donnees or {}).get("repos") or []
    # « repo sync » ne touche qu'aux projets du manifeste.
    depots = [d for d in depots if d.get("state") not in ETATS_NON_GELABLES]
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=parallele) as pool:
        verdicts = list(pool.map(lambda d: synchro_perdrait(racine, d, gel), depots))
    return [d for d, perd in zip(depots, verdicts) if perd]


def remettre_au_gel(racine, depot, noter=None):
    """Détache HEAD sur le commit gelé de `depot`. Rend (réussi, message).

    Refuse un clone modifié, et une HEAD détachée dont les commits ne sont
    tenus par rien (`_laisse_des_orphelins`) : les quitter les perdrait. Rapatrie d'abord le
    commit s'il manque, depuis l'URL du manifeste. `noter(commande)` reçoit
    chaque commande git avant qu'elle tourne."""
    g = _Git(racine, depot["path"], noter)
    sha = depot.get("freeze_revision")
    if not sha:
        return False, "no freeze-revision"
    etat = _sale(g)
    if etat is None:
        return False, "git status failed"
    if etat:
        return False, "modified files"
    if not _a_le_commit(g, sha):
        url = depot.get("url")
        if not url:
            return False, "no manifest URL to fetch the frozen commit from"
        profondeur = ["--depth=1"] if _superficiel(g) else []
        fait = g("fetch", "--quiet", *profondeur, url, sha, delai=DELAI_RESEAU)
        if fait.returncode != 0 or not _a_le_commit(g, sha):
            return False, (fait.stderr.strip() or "fetch failed")
    if _laisse_des_orphelins(g, sha, depot):
        return False, "detached HEAD has commits on no branch"
    fait = g("checkout", "--quiet", "--detach", sha)
    if fait.returncode != 0:
        return False, fait.stderr.strip() or "checkout failed"
    return True, sha[:10]


def _tetes_distantes(g, url):
    """{sha: [branches]} des branches publiées à `url`, ou None."""
    fait = g("ls-remote", "--heads", url, delai=DELAI_RESEAU)
    if fait.returncode != 0:
        return None
    tetes = {}
    for ligne in fait.stdout.splitlines():
        sha, _, ref = ligne.partition("\t")
        tetes.setdefault(sha, []).append(ref.removeprefix("refs/heads/"))
    return tetes


def _contenu_dans(g, url, branche, head):
    """Vrai si `head` est un ancêtre de `branche` publiée à `url`."""
    profondeur = ["--depth=200"] if _superficiel(g) else []
    fait = g("fetch", "--quiet", *profondeur, url, branche, delai=DELAI_RESEAU)
    if fait.returncode != 0:
        return False
    return g("merge-base", "--is-ancestor", head, "FETCH_HEAD").returncode == 0


def publication(racine, depot, noter=None):
    """(publié, détail) pour le HEAD de `depot`.

    Publié quand HEAD est la pointe d'une branche à l'URL du manifeste, ou
    un ancêtre de la branche du manifeste ou de la branche locale courante
    une fois rapatriées. Sinon, le détail dit quoi pousser : la branche
    courante, ou, HEAD détaché, qu'il faut d'abord une branche. None quand
    l'URL ne répond pas. `noter` comme pour `remettre_au_gel`."""
    g = _Git(racine, depot["path"], noter)
    url, head = depot.get("url"), depot.get("head")
    if not url or not head:
        return None, "no manifest URL"
    tetes = _tetes_distantes(g, url)
    if tetes is None:
        return None, f"{url} unreachable"
    if head in tetes:
        return True, ", ".join(tetes[head])
    branches = [b for b in (depot.get("manifest_branch"), depot.get("branch")) if b]
    for branche in dict.fromkeys(branches):
        if _contenu_dans(g, url, branche, head):
            return True, branche
    if depot.get("branch"):
        return False, f"git -C {depot['path']} push {url} {depot['branch']}"
    return False, "detached HEAD"


def fichiers_manifeste(racine):
    """Les fichiers où un gel se met à jour, chemins sous `racine` : chaque
    `manifest/*.xml`, puis le manifeste privé de chaque version d'Odoo
    honorée (`git_freeze_manifest.honored_versions`) quand il existe. Celui
    d'une autre version n'en fait pas partie : la fusion n'applique pas son
    gel."""
    fichiers = sorted(glob.glob(os.path.join(racine, "manifest", "*.xml")))
    for version in git_freeze_manifest.honored_versions(racine=racine):
        prive = git_freeze_manifest.private_source(version, racine=racine)
        if prive:
            fichiers.append(os.path.join(racine, prive))
    return fichiers


def sources_de_version(racine):
    """Les fichiers où le gel des versions d'Odoo honorées s'écrit
    (`git_freeze_manifest.honored_versions` : l'active, puis les
    installées), chemins sous `racine` : `git_manifest_odoo<V>.xml`, son
    `_dev` et, pour l'active seule, son `extra` dans `manifest/`, puis le
    manifeste privé de la version, ceux qui existent ; aucun sans
    version."""
    fichiers = []
    for rang, version in enumerate(git_freeze_manifest.honored_versions(racine=racine)):
        noms = (
            f"git_manifest_odoo{version}.xml",
            f"git_manifest_odoo{version}_dev.xml",
        )
        if not rang:
            # La fusion ne lit les modules extra que de la version active.
            noms += (f"git_manifest_extra_odoo{version}.xml",)
        chemins = [os.path.join(racine, "manifest", nom) for nom in noms]
        fichiers += [f for f in chemins if os.path.isfile(f)]
        prive = git_freeze_manifest.private_source(version, racine=racine)
        if prive:
            fichiers.append(os.path.join(racine, prive))
    return fichiers


def mettre_a_jour_gel(racine, depots, ecrire=True):
    """Pose le HEAD de chaque dépôt comme « freeze-revision » dans les
    fichiers de `fichiers_manifeste` qui portent son ancien gel. Rend
    ({fichier relatif: [clés]}, [clés qui perdent leur base amont]).

    Seul l'élément `<project>` dont le gel vaut l'ancien commit change : un
    même projet gelé ailleurs sur un autre commit n'est pas touché. Un
    dépôt sans ancien gel ne reçoit le sien que dans les fichiers des
    versions d'Odoo honorées (`sources_de_version`) : le même projet sans
    gel dans le manifeste d'une autre version reste tel quel. Changer le gel
    retire « fork-upstream-freeze-revision », qui ne vaut que pour le
    commit à côté de lui."""
    anciens = {
        manifest_freeze.project_key(d.get("name"), d["path"]): (
            d.get("freeze_revision"),
            d["head"],
        )
        for d in depots
    }
    changes, sans_base = {}, []
    de_version = set(sources_de_version(racine))
    for fichier in fichiers_manifeste(racine):
        with open(fichier) as fh:
            texte = fh.read()
        a_geler = {}
        for _debut, _fin, attrs in manifest_freeze.iter_projects(texte):
            cle = manifest_freeze.project_key(attrs.get("name"), attrs.get("path"))
            if (
                cle in anciens
                and attrs.get(manifest_freeze.FREEZE_ATTR) == (anciens[cle][0])
                and (anciens[cle][0] or fichier in de_version)
            ):
                a_geler[cle] = anciens[cle][1]
                if attrs.get(manifest_freeze.FORK_UPSTREAM_FREEZE_ATTR):
                    sans_base.append(cle)
        if not a_geler:
            continue
        neuf, cles = manifest_freeze.rewrite(texte, freeze=a_geler)
        if not cles:
            continue
        changes[os.path.relpath(fichier, racine)] = cles
        if ecrire:
            with open(fichier, "w") as fh:
                fh.write(neuf)
    return changes, sorted(set(sans_base))


def sans_fichier(changes, depots):
    """Les dépôts de `depots` dont aucun fichier de `changes` (le premier
    rendu de `mettre_a_jour_gel`) n'a changé le gel alors qu'ils en ont
    un : aucun fichier de `fichiers_manifeste` ne porte ce gel. Un dépôt
    sans gel (SANS_GEL) n'y figure pas : hors des fichiers de version, rien
    ne lui en donne un, et il n'a pas de gel à retrouver. Rend les dépôts
    dans leur ordre."""
    ecrites = {cle for cles in changes.values() for cle in cles}
    return [
        d
        for d in depots
        if d.get("freeze_revision")
        and manifest_freeze.project_key(d.get("name"), d["path"]) not in ecrites
    ]
