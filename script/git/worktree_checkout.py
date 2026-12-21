#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les checkouts de travail : un ERPLibre de plus, pour une migration de plus.

Un checkout n'a qu'une version d'Odoo active, que chaque palier d'une
migration rebascule : deux migrations en parallèle demandent deux checkouts.
Un checkout de travail est :

- un `git worktree` d'ERPLibre, détaché sur le HEAD du checkout principal ;
- ses dépôts par `repo`, dont les objets git sont EMPRUNTÉS (`--reference`)
  au checkout principal ou à un miroir dédié : seuls les fichiers extraits
  occupent le disque, environ 2,3 Go pour Odoo 18 ;
- les versions d'Odoo synchronisées à la demande (`add-version`) : le groupe
  `odooNN.0` de repo, OpenUpgrade compris, et son venv ;
- `.venv.erplibre`, lié à celui du principal, l'état d'une migration vivant
  dans `private/migration/` (script/todo/migration_state.py) ;
- `private/odoo` et `private/postgresql` liés au principal : les listes de
  modules par base, les rapports, et LE cluster PostgreSQL de migration,
  dont le port est unique sur la machine ;
- les fichiers privés que lit l'outillage (private_files) liés un à un,
  jamais private/conf, propre à chaque checkout ;
- image_db/ gardé après chaque synchronisation, comme par `make repo_sync`.

Le fichier MARKER, à la racine du checkout de travail, dit d'où il vient et
comment il a été fait ; il est ignoré par git.

Sous-commandes : create, add-version, list, remove, mirror. Codes de
sortie : 0 fait, 1 refusé, 2 échec d'une commande.
"""

import argparse
import contextlib
import csv
import datetime
import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
)

from script import lib_processus  # noqa: E402
from script.todo import migration_state  # noqa: E402

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


MARKER = ".erplibre-worktree.json"
DEFAULT_ROOT = os.path.join("~", "erplibre_worktree")
DEFAULT_MIRROR = os.path.join("~", "erplibre_worktree", ".mirror")
# Les préférences (script/todo/todo_prefs.py) qui règlent l'emplacement.
PREF_LOCATION = "worktree_location"
PREF_ROOT = "worktree_root"
PREF_REFERENCE = "worktree_reference"
PREF_MIRROR = "worktree_mirror"
# Ce qui reste commun à tous les checkouts, lié depuis le principal.
SHARED = (
    ".venv.erplibre",
    os.path.join("private", "odoo"),
    os.path.join("private", "postgresql"),
)
# Les fichiers privés que lisent l'outillage et ses gardes : la liste des
# manifestes privés (git_tool.private_only_paths y trie les dépôts privés hors
# du generate_config.sh suivi) et les noms interdits (check_comment_hygiene,
# hook commit-msg). Liés depuis le principal quand il les porte, sans créer
# de source : un fichier absent garde son sens d'absence.
PRIVATE_MANIFEST_LIST = os.path.join("private", "default_git_manifest.csv")
PRIVATE_NAMES = os.path.join("private", "noms_interdits.txt")
# Propre à chaque checkout : jamais lié, même nommé par la liste.
PRIVATE_OWN = os.path.join("private", "conf")
DEFAULT_MANIFEST = "./manifest/git_manifest_erplibre.xml"
INSTALLED = os.path.join(".repo", "installed_odoo_version.txt")
STATE_FILE = ".erplibre-state.json"
VERSIONS_FILE = os.path.join("conf", "supported_version_erplibre.json")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")


class Refused(Exception):
    """Une demande que l'outil refuse ; args[0] dit pourquoi."""


def read_marker(racine):
    """Le MARKER de racine, ou None hors d'un checkout de travail."""
    try:
        with open(os.path.join(racine, MARKER), encoding="utf-8") as fichier:
            return json.load(fichier)
    except (OSError, ValueError):
        return None


def write_marker(racine, marker):
    with open(os.path.join(racine, MARKER), "w", encoding="utf-8") as fichier:
        json.dump(marker, fichier, indent=2)


def main_root(racine="."):
    """Le checkout principal : celui que nomme le MARKER, sinon racine.

    Un checkout de travail créé depuis un autre se rattache ainsi au même
    principal, et ses objets git ne dépendent jamais d'un pair.
    """
    racine = os.path.abspath(racine)
    marker = read_marker(racine)
    return marker["main"] if marker and marker.get("main") else racine


def prefs():
    """Les préférences d'emplacement, avec leurs défauts."""
    try:
        from script.todo import todo_prefs

        lire = todo_prefs.get
    except Exception:  # pragma: no cover - préférences illisibles

        def lire(_cle, defaut=None):
            return defaut

    return {
        "location": lire(PREF_LOCATION, "common") or "common",
        "root": lire(PREF_ROOT, DEFAULT_ROOT) or DEFAULT_ROOT,
        "reference": lire(PREF_REFERENCE, "main") or "main",
        "mirror": lire(PREF_MIRROR, DEFAULT_MIRROR) or DEFAULT_MIRROR,
    }


def path_for(nom, principal, reglages):
    """Où vit le checkout de travail nom : « common » le range sous la
    racine commune, « beside » à côté du principal, `<principal>_<nom>`."""
    if reglages["location"] == "beside":
        return os.path.join(
            os.path.dirname(principal),
            f"{os.path.basename(principal)}_{nom}",
        )
    return os.path.join(os.path.expanduser(reglages["root"]), nom)


def check_name(nom):
    if not NAME_RE.match(nom or ""):
        raise Refused(
            f"{t('Invalid working checkout name')} '{nom}' :"
            f" {t('lowercase letters, digits, - and _ only')}"
        )


def repo_argv(principal):
    """Lance l'outil repo du principal avec le Python de son venv : le
    lanceur de `.venv.erplibre/bin/repo` porte un interpréteur relatif."""
    return [
        os.path.join(principal, ".venv.erplibre", "bin", "python"),
        os.path.join(principal, ".repo", "repo", "repo"),
    ]


def _run(argv, cwd, runner):
    print(f"$ {' '.join(argv)}", flush=True)
    done = runner(argv, cwd=cwd)
    if done.returncode:
        raise subprocess.CalledProcessError(done.returncode, argv)
    return done


def registered_missing(dest, principal):
    """Vrai quand git inscrit encore un checkout à dest alors que son
    dossier n'existe plus."""
    if os.path.lexists(dest):
        return False
    sortie = _git_out(["git", "worktree", "list", "--porcelain"], principal)
    cible = os.path.realpath(dest)
    for ligne in sortie.splitlines():
        if ligne.startswith("worktree "):
            if os.path.realpath(ligne[len("worktree ") :]) == cible:
                return True
    return False


def _git_out(argv, cwd):
    """La sortie de argv dans cwd ; « » si cwd manque ou si la commande
    échoue : l'appelant a sa valeur de repli."""
    try:
        done = subprocess.run(argv, cwd=cwd, capture_output=True, text=True)
    except OSError:
        return ""
    return done.stdout.strip() if not done.returncode else ""


def _sync(principal, racine, lst_chemin, runner):
    """`repo sync` des projets lst_chemin (tous si vide), réessayé.

    Le fetch passe par le réseau même quand les objets sont empruntés, et
    un serveur git répond parfois 5xx un instant : repo réessaie chaque
    fetch (--retry-fetches), puis la commande entière est rejouée une fois.
    """
    argv = (
        repo_argv(principal)
        + [
            "sync",
            "-c",
            "-j8",
            "--retry-fetches=3",
        ]
        + list(lst_chemin)
    )
    try:
        return _run(argv, racine, runner)
    except subprocess.CalledProcessError:
        print(f"⟳ {t('Sync failed, trying once more')}", flush=True)
        return _run(argv, racine, runner)


# Les fichiers non suivis de la racine qui suivent un checkout de travail :
# l'outillage. Le reste de la racine (bases, sauvegardes, dépôts, venvs) a
# son propre chemin ou reste au principal.
ROOT_UNTRACKED = ("script", "conf", "manifest", "test", "Makefile", "todo.sh")
# Un non suivi qui n'est pas du code ne suit pas : compilé, archive,
# sauvegarde de base, journal, ou plus gros que UNTRACKED_MAX_BYTES.
UNTRACKED_SKIP = (
    ".pyc", ".pyo", ".zip", ".gz", ".tgz", ".tar", ".xz", ".bz2", ".7z",
    ".dump", ".backup", ".log", ".sqlite", ".db",
)
UNTRACKED_MAX_BYTES = 10 * 1024 * 1024


def _code_file(racine, nom):
    """Vrai pour un fichier non suivi qui mérite de suivre : du code ou
    des données d'un module, pas un produit ni une sauvegarde."""
    if "__pycache__" in nom.split("/") or nom.lower().endswith(UNTRACKED_SKIP):
        return False
    try:
        taille = os.path.getsize(os.path.join(racine, nom))
    except OSError:
        return False
    return taille <= UNTRACKED_MAX_BYTES


def _git(argv, cwd, entree=None):
    """CompletedProcess de git dans cwd, sans lever."""
    return subprocess.run(
        ["git", *argv],
        cwd=cwd,
        input=entree,
        capture_output=True,
    )


def local_state(chemin, lst_untracked=None):
    """Ce que le dépôt chemin porte en propre : {"dirty": [fichiers
    modifiés ou non suivis], "ahead": commits absents de toute branche
    distante}. lst_untracked restreint les non suivis à ces chemins ;
    None les prend tous. Rend None pour un dossier qui n'est pas un
    dépôt git."""
    statut = _git(
        ["status", "--porcelain", "--untracked-files=all", "-z"], chemin
    )
    if statut.returncode:
        return None
    sales = []
    for entree in statut.stdout.decode(errors="replace").split("\0"):
        if len(entree) < 4:
            continue
        nom = entree[3:]
        if entree.startswith("??"):
            if lst_untracked is not None and not any(
                nom == r or nom.startswith(r + "/") for r in lst_untracked
            ):
                continue
            if not _code_file(chemin, nom):
                continue
        sales.append(nom)
    compte = _git(
        ["rev-list", "--count", "HEAD", "--not", "--remotes"], chemin
    )
    try:
        en_avance = 0 if compte.returncode else int(compte.stdout or 0)
    except ValueError:
        en_avance = 0
    return {"dirty": sales, "ahead": en_avance}


def local_changes(principal=None, lst_chemin=None, workers=8):
    """[{path, dirty, ahead}] des dépôts du principal qui portent du travail
    absent du dépôt distant : la racine ERPLibre (son outillage) et chaque
    projet repo de lst_chemin (tous si None). Un checkout de travail ne le
    reçoit que par carry_local_changes."""
    from concurrent.futures import ThreadPoolExecutor

    principal = main_root(principal or ".")
    if lst_chemin is None:
        lst_chemin = _git_out(
            repo_argv(principal) + ["list", "-p"], principal
        ).split()
    trouves = []
    # La racine d'un checkout de travail part du dernier commit du
    # principal : seul ce qui n'est pas commité lui manque.
    racine = local_state(principal, ROOT_UNTRACKED)
    if racine and racine["dirty"]:
        trouves.append(dict(racine, path=".", ahead=0))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        etats = pool.map(
            lambda c: (c, local_state(os.path.join(principal, c))),
            lst_chemin,
        )
        for chemin, etat in etats:
            if etat and (etat["dirty"] or etat["ahead"]):
                trouves.append(dict(etat, path=chemin))
    return trouves


def _carry_one(source, dest, lst_untracked=None):
    """Porte dans dest ce que source a en propre ; rend {commits, files,
    skipped} ou None quand il n'y a rien.

    Les commits : dest prend le HEAD de source quand il en descend (git
    fetch depuis le dossier local) ; un HEAD de source plus ancien que
    celui de dest, ou divergent, reste à dest et est signalé. Puis les
    modifications non commitées, en patch, et les fichiers non suivis,
    copiés."""
    tete = _git(["rev-parse", "HEAD"], source).stdout.decode().strip()
    cible = _git(["rev-parse", "HEAD"], dest).stdout.decode().strip()
    if not tete or not cible:
        return None
    fait = {"commits": 0, "files": 0, "skipped": []}
    if tete != cible:
        ancetre = _git(["merge-base", "--is-ancestor", cible, tete], source)
        if ancetre.returncode == 0:
            compte = _git(["rev-list", "--count", f"{cible}..{tete}"], source)
            if (
                _git(["fetch", "-q", source, tete], dest).returncode == 0
                and _git(["checkout", "-q", "--detach", tete], dest).returncode
                == 0
            ):
                fait["commits"] = int(compte.stdout.strip() or 0)
            else:
                fait["skipped"].append("commits not carried")
        else:
            fait["skipped"].append("different revision")
    patch = _git(["diff", "--binary", "HEAD"], source).stdout
    if patch:
        if fait["skipped"]:
            fait["skipped"].append("uncommitted changes not applied")
        else:
            applique = _git(
                ["apply", "--binary", "--whitespace=nowarn", "-"], dest, patch
            )
            if applique.returncode:
                fait["skipped"].append("uncommitted changes not applied")
            else:
                fait["files"] += len(
                    _git(["diff", "--name-only", "HEAD"], source)
                    .stdout.decode()
                    .split()
                )
    etat = local_state(source, lst_untracked) or {"dirty": []}
    suivis = set(
        _git(["diff", "--name-only", "HEAD"], source).stdout.decode().split()
    )
    for nom in etat["dirty"]:
        if nom in suivis:
            continue
        depart = os.path.join(source, nom)
        if not os.path.isfile(depart) or os.path.islink(depart):
            continue
        arrivee = os.path.join(dest, nom)
        if os.path.islink(arrivee):
            # Déjà lié au principal (fichiers privés partagés) : le copier
            # sur son lien l'écrirait sur lui-même.
            continue
        os.makedirs(os.path.dirname(arrivee), exist_ok=True)
        shutil.copy2(depart, arrivee)
        fait["files"] += 1
    if not (fait["commits"] or fait["files"] or fait["skipped"]):
        return None
    return fait


def carry_local_changes(principal, racine, lst_chemin, root=False):
    """Porte dans le checkout de travail racine ce que les dépôts du
    principal ont en propre : commits absents du dépôt distant,
    modifications non commitées, fichiers non suivis. Un checkout de
    travail part du dépôt distant (repo sync) et du dernier commit de la
    racine : un correctif en cours au principal n'y serait pas, et la
    migration y échouerait comme s'il n'existait pas. root porte aussi
    l'outillage de la racine. Rend [{path, commits, files, skipped}], gardé
    dans le marqueur."""
    portes = []
    if root:
        fait = _carry_one(principal, racine, ROOT_UNTRACKED)
        if fait:
            portes.append(dict(fait, path="."))
    for chemin in lst_chemin:
        source = os.path.join(principal, chemin)
        dest = os.path.join(racine, chemin)
        if not (os.path.isdir(source) and os.path.isdir(dest)):
            continue
        fait = _carry_one(source, dest)
        if fait:
            portes.append(dict(fait, path=chemin))
    for p in portes:
        detail = ", ".join(t(x) for x in p["skipped"])
        print(
            f"⇢ {t('Carried from the main checkout:')} {p['path']}"
            f" ({p['commits']} commit(s), {p['files']} {t('file(s)')})"
            + (f" ⚠ {detail}" if detail else ""),
            flush=True,
        )
    if portes:
        marker = read_marker(racine) or {}
        deja = {p["path"]: p for p in marker.get("carried") or []}
        deja.update({p["path"]: p for p in portes})
        marker["carried"] = list(deja.values())
        write_marker(racine, marker)
    return portes


def manifest_settings(principal):
    """(branche ou commit, nom du manifeste) du checkout principal."""
    revision = _git_out(["git", "branch", "--show-current"], principal) or (
        _git_out(["git", "rev-parse", "HEAD"], principal)
    )
    nom = _git_out(
        [
            "git",
            "config",
            "-f",
            os.path.join(".repo", "manifests.git", "config"),
            "repo.syncstate.options.manifestname",
        ],
        principal,
    )
    return revision, nom or DEFAULT_MANIFEST


def repo_depth(principal):
    """La profondeur de clonage du checkout principal, « » sans profondeur.

    `repo init --depth=N` l'écrit dans repo.depth de
    .repo/manifests.git/config, que lisent les syncs suivants ;
    EL_REPO_DEPTH la pose à l'installation (update_manifest_local_dev.sh).
    """
    config = os.path.join(principal, ".repo", "manifests.git", "config")
    if not os.path.isfile(config):
        return ""
    return _git_out(["git", "config", "--file", config, "repo.depth"], principal)


def init_source_args(principal, source_objets):
    """Les options de `repo init` qui disent d'où viennent les objets.

    Un principal cloné sans historique transmet sa profondeur. Il ne sert
    alors pas de référence : git refuse un dépôt superficiel comme
    référence, et repo, qui écrit lui-même les alternates, contournerait ce
    refus — les objets empruntés n'auraient pas les frontières
    superficielles du principal. Un miroir dédié reste une référence.
    """
    profondeur = repo_depth(principal)
    lst = []
    if profondeur:
        lst.append(f"--depth={profondeur}")
    meme = os.path.abspath(source_objets) == os.path.abspath(principal)
    if not (profondeur and meme):
        lst.append(f"--reference={source_objets}")
    return lst


def reference_for(principal, reference, miroir):
    """Le dossier dont repo emprunte les objets."""
    if reference == "mirror":
        miroir = os.path.expanduser(miroir)
        if not os.path.isdir(os.path.join(miroir, ".repo")):
            raise Refused(
                f"{t('The dedicated mirror does not exist yet:')} {miroir}"
            )
        return miroir
    return principal


def private_files(principal):
    """Les chemins relatifs des fichiers privés à lier depuis principal :
    PRIVATE_MANIFEST_LIST, chaque « filepath » qu'elle énumère (relatif à
    la racine), puis PRIVATE_NAMES. Écarte un chemin absolu, qui sort de la
    racine ou qui tombe sous PRIVATE_OWN ; ne vérifie pas l'existence."""
    lst = [PRIVATE_MANIFEST_LIST]
    try:
        with open(
            os.path.join(principal, PRIVATE_MANIFEST_LIST), newline=""
        ) as fichier:
            lignes = list(csv.DictReader(fichier))
    except (OSError, csv.Error, UnicodeDecodeError):
        lignes = []
    for ligne in lignes:
        relatif = (ligne.get("filepath") or "").strip()
        if not relatif or os.path.isabs(relatif):
            continue
        relatif = os.path.normpath(relatif)
        if relatif == os.pardir or relatif.startswith(os.pardir + os.sep):
            continue
        if relatif == PRIVATE_OWN or relatif.startswith(PRIVATE_OWN + os.sep):
            continue
        if relatif not in lst:
            lst.append(relatif)
    lst.append(PRIVATE_NAMES)
    return lst


def _link_shared(principal, dest):
    """Lie les SHARED et les private_files du principal dans dest ; rend
    les chemins relatifs des private_files liés.

    Les dossiers SHARED de private/ sont créés dans le principal s'ils
    manquent : sans lien, un checkout de travail initialiserait son PROPRE
    cluster de migration, sur le même port que celui du principal. Un
    fichier privé absent du principal n'est pas lié, et une cible qui
    existe déjà dans dest (suivie, ou sous un dossier lié) reste telle.
    """
    for relatif in SHARED:
        source = os.path.join(principal, relatif)
        cible = os.path.join(dest, relatif)
        if relatif.startswith("private"):
            os.makedirs(source, exist_ok=True)
        if not os.path.exists(source) or os.path.lexists(cible):
            continue
        os.makedirs(os.path.dirname(cible) or dest, exist_ok=True)
        os.symlink(source, cible)
    lies = []
    for relatif in private_files(principal):
        source = os.path.join(principal, relatif)
        cible = os.path.join(dest, relatif)
        if not os.path.isfile(source) or os.path.lexists(cible):
            continue
        os.makedirs(os.path.dirname(cible), exist_ok=True)
        os.symlink(source, cible)
        lies.append(relatif)
    return lies


def _guard_image_db(racine):
    """Exclut les .zip non suivis du clone image_db/ de racine, comme
    « make repo_sync » après chaque synchronisation (image_db_guard). Un
    échec d'écriture avertit sans interrompre le checkout déjà synchronisé."""
    from script.database import image_db_guard

    try:
        image_db_guard.proteger(racine)
    except OSError as exc:
        print(f"⚠️ image_db_guard: {exc}", file=sys.stderr)


def create(
    nom,
    reference=None,
    venv="link",
    principal=None,
    reglages=None,
    runner=subprocess.run,
):
    """Crée le checkout de travail nom ; rend son chemin.

    Sans version d'Odoo : `add_version` les ajoute une à une, à la demande
    de la migration. venv vaut « link » ou « create » et s'applique à
    chaque version ajoutée ensuite.
    """
    check_name(nom)
    principal = main_root(principal or ".")
    reglages = reglages or prefs()
    reference = reference or reglages["reference"]
    dest = path_for(nom, principal, reglages)
    if os.path.lexists(dest):
        raise Refused(f"{t('This path already exists:')} {dest}")
    source_objets = reference_for(principal, reference, reglages["mirror"])
    revision, manifeste = manifest_settings(principal)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    # Un checkout dont le dossier a été effacé à la main reste inscrit
    # chez git, qui refuse alors d'en créer un au même chemin (« arbre de
    # travail manquant mais déjà enregistré »). `prune` ne retire que les
    # inscriptions dont le dossier manque.
    if registered_missing(dest, principal):
        _run(["git", "worktree", "prune"], principal, runner)
    _run(
        ["git", "worktree", "add", "--detach", dest, "HEAD"], principal, runner
    )
    locaux = os.path.join(principal, ".repo", "local_manifests")
    if os.path.isdir(locaux):
        shutil.copytree(locaux, os.path.join(dest, ".repo", "local_manifests"))
    lies = _link_shared(principal, dest)
    write_marker(
        dest,
        {
            "main": principal,
            "links": lies,
            "name": nom,
            "reference": source_objets,
            "venv": venv,
            "groups": ["base"],
            "manifest": manifeste,
            "revision": revision,
            "created": datetime.datetime.now().isoformat(timespec="seconds"),
        },
    )
    _run(
        repo_argv(principal)
        + [
            "init",
            "-u",
            f"file://{principal}",
            "-b",
            revision,
            "-m",
            manifeste,
            *init_source_args(principal, source_objets),
            "-g",
            repo_groups(["base"], principal),
            f"--repo-url={os.path.join(principal, '.repo', 'repo')}",
            "--repo-rev="
            + (
                _git_out(
                    ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                    os.path.join(principal, ".repo", "repo"),
                )
                or "stable"
            ),
            "--no-repo-verify",
        ],
        dest,
        runner,
    )
    _sync(principal, dest, [], runner)
    _guard_image_db(dest)
    carry_local_changes(
        principal,
        dest,
        _git_out(repo_argv(principal) + ["list", "-p"], dest).split(),
        root=True,
    )
    return dest


def shared_tool_paths(principal):
    """Les chemins des projets du groupe « odoo » sans groupe de version.

    Ce sont les outils hors des dossiers de version, comme le migrateur de
    modules d'OCA. Le groupe « odoo » porte aussi le cœur d'Odoo de TOUTES
    les versions : on les nomme donc un à un (`path:<chemin>`), d'après les
    manifestes locaux du principal.
    """
    import glob
    import xml.etree.ElementTree as ET

    lst = []
    motif = os.path.join(principal, ".repo", "local_manifests", "*.xml")
    for chemin in sorted(glob.glob(motif)):
        try:
            racine = ET.parse(chemin).getroot()
        except ET.ParseError:
            continue
        for projet in racine.iter("project"):
            groupes = (projet.get("groups") or "").split(",")
            if "odoo" in groupes and not any(
                re.match(r"^odoo\d+\.0$", g) for g in groupes
            ):
                lst.append(projet.get("path") or projet.get("name"))
    return sorted(set(lst))


def repo_groups(groupes, principal):
    """Les groupes de `repo init` d'un checkout de travail : « base », les
    outils communs (shared_tool_paths) et les versions ajoutées."""
    return ",".join(
        ["base"]
        + [f"path:{p}" for p in shared_tool_paths(principal)]
        + [g for g in groupes if g != "base"]
    )


def venv_key(version, principal):
    """La clé de conf/supported_version_erplibre.json pour version
    (« 18 » ou « 18.0 ») : « odoo18.0_python3.12.16 », ou None."""
    version = f"{int(float(version))}.0"
    with open(os.path.join(principal, VERSIONS_FILE)) as fichier:
        donnees = json.load(fichier)
    for cle, valeur in donnees.items():
        if valeur.get("odoo_version") == version:
            return cle
    return None


def _mark_installed(racine, version, principal):
    """Inscrit odoo<version> comme installé, comme le fait l'installation :
    `.repo/installed_odoo_version.txt` et `.erplibre-state.json`, dont
    l'entrée est copiée du principal."""
    chemin = os.path.join(racine, INSTALLED)
    ligne = f"odoo{version}"
    lignes = []
    if os.path.isfile(chemin):
        with open(chemin) as fichier:
            lignes = fichier.read().split()
    if ligne not in lignes:
        with open(chemin, "a") as fichier:
            fichier.write(ligne + "\n")
    try:
        with open(os.path.join(principal, STATE_FILE)) as fichier:
            entree = json.load(fichier)["odoo_versions"].get(version)
    except (OSError, ValueError, KeyError):
        entree = None
    etat_chemin = os.path.join(racine, STATE_FILE)
    try:
        with open(etat_chemin) as fichier:
            etat = json.load(fichier)
    except (OSError, ValueError):
        etat = {"odoo_versions": {}}
    etat.setdefault("odoo_versions", {})[version] = entree or {
        "installed": True
    }
    with open(etat_chemin, "w") as fichier:
        json.dump(etat, fichier, indent=4)


def add_version(version, racine=".", venv=None, runner=subprocess.run):
    """Synchronise Odoo version dans le checkout de travail racine.

    Ajoute le groupe `odooNN.0` (le code, ses addons, OpenUpgrade) et
    resynchronise ; puis le venv : lié à celui du principal, ou créé par
    l'installation locale (`install_locally.sh`, sans toucher aux dépôts).
    """
    racine = os.path.abspath(racine)
    marker = read_marker(racine)
    if not marker:
        raise Refused(f"{t('Not a working checkout:')} {racine}")
    principal = marker["main"]
    version = f"{int(float(version))}.0"
    venv = venv or marker.get("venv", "link")
    cle = venv_key(version, principal)
    if not cle:
        raise Refused(f"{t('Unknown Odoo version:')} {version}")
    groupe = f"odoo{version}"
    groupes = list(marker.get("groups") or ["base"])
    if groupe not in groupes:
        groupes.append(groupe)
        _run(
            # repo ne garde pas le manifeste d'un init à l'autre.
            repo_argv(principal)
            + [
                "init",
                "-m",
                marker.get("manifest") or DEFAULT_MANIFEST,
                "-g",
                repo_groups(groupes, principal),
            ],
            racine,
            runner,
        )
        marker["groups"] = groupes
        write_marker(racine, marker)
    # Les seuls projets du groupe : un sync complet refetcherait sur le
    # réseau chaque version déjà présente, à chaque version ajoutée.
    lst_chemin = _git_out(
        # -a : sans lui, repo ne nomme que les projets déjà extraits, et
        # une version neuve n'en a aucun.
        repo_argv(principal) + ["list", "-a", "-g", groupe, "-p"],
        racine,
    ).split()
    _sync(principal, racine, lst_chemin, runner)
    _guard_image_db(racine)
    carry_local_changes(principal, racine, lst_chemin)
    # Dossier d'addons locaux de la version, cité par config.conf
    # (generate_config.sh) : l'installation le crée, le lien non. Sans lui,
    # Odoo s'arrête au premier listage de ses addons.
    os.makedirs(
        os.path.join(racine, f"odoo{version}", "addons", "addons"),
        exist_ok=True,
    )
    coeur = os.path.join(racine, f"odoo{version}", "odoo")
    if not os.path.isdir(coeur):
        raise Refused(f"{t('Odoo itself was not synced:')} {coeur}")
    nom_venv = f".venv.{cle}"
    if venv == "link":
        source = os.path.join(principal, nom_venv)
        if not os.path.isdir(source):
            raise Refused(
                f"{t('The main checkout has no venv for Odoo')} {version} :"
                f" {source}"
            )
        if not os.path.lexists(os.path.join(racine, nom_venv)):
            os.symlink(source, os.path.join(racine, nom_venv))
        _mark_installed(racine, version, principal)
    else:
        _run(
            [
                "./script/version/update_env_version.py",
                "--erplibre_version",
                cle,
            ],
            racine,
            runner,
        )
        _run(["./script/install/install_locally.sh"], racine, runner)
    # Un checkout neuf n'a encore aucune version active : la migration lit
    # `.odoo-version` dès la première installée. La première ajoutée le
    # devient, comme après « make install_odoo_<N> » ; les suivantes
    # attendent la bascule de la migration.
    if not os.path.isfile(os.path.join(racine, ".odoo-version")):
        _run(["make", f"switch_odoo_{version.split('.')[0]}"], racine, runner)
    return cle


def is_busy(racine):
    """Vrai quand une migration tient le verrou du checkout racine."""
    chemin = os.path.join(racine, migration_state.LOCK)
    if not os.path.isfile(chemin):
        return False
    with open(chemin, "a+") as fichier:
        try:
            fcntl.flock(fichier.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
    return False


def list_worktrees(principal=None):
    """[{name, path, busy, versions, venv}] des checkouts de travail du
    principal, d'après `git worktree list` : un dossier effacé à la main
    n'y figure plus après `git worktree prune`."""
    principal = main_root(principal or ".")
    sortie = _git_out(["git", "worktree", "list", "--porcelain"], principal)
    lst = []
    for ligne in sortie.splitlines():
        if not ligne.startswith("worktree "):
            continue
        chemin = ligne[len("worktree ") :]
        marker = read_marker(chemin)
        if not marker or os.path.abspath(chemin) == principal:
            continue
        lst.append(
            {
                "name": marker.get("name") or os.path.basename(chemin),
                "path": chemin,
                "busy": is_busy(chemin),
                "versions": [
                    g[len("odoo") :]
                    for g in marker.get("groups") or []
                    if g.startswith("odoo")
                ],
                "venv": marker.get("venv", "link"),
            }
        )
    return lst


def remove(chemin, principal=None, runner=subprocess.run):
    """Retire le checkout de travail chemin : ses fichiers, pas ses bases.

    Refuse un checkout dont une migration tient le verrou. Les liens vers le
    principal partent avec le dossier, sans toucher à leur cible.
    """
    chemin = os.path.abspath(chemin)
    marker = read_marker(chemin)
    if not marker:
        raise Refused(f"{t('Not a working checkout:')} {chemin}")
    if is_busy(chemin):
        raise Refused(f"{t('A migration is running in')} {chemin}")
    principal = main_root(principal or marker["main"])
    # Aucune migration n'y tient le verrou : un serveur Odoo détaché qui y
    # tourne encore est orphelin, et écrirait dans le dossier qu'on efface.
    stop_holders(chemin)
    # Les liens d'abord : « git worktree remove » ne doit rien suivre.
    for relatif in SHARED:
        cible = os.path.join(chemin, relatif)
        if os.path.islink(cible):
            os.unlink(cible)
    # Les fichiers privés liés à la création, et ceux que la liste du
    # principal nomme aujourd'hui. Seul un lien dont le dossier est DANS le
    # checkout part : un chemin qui passe encore par un lien vers le
    # principal désignerait un fichier du principal.
    dedans = os.path.realpath(chemin) + os.sep
    for relatif in list(marker.get("links") or []) + private_files(principal):
        cible = os.path.join(chemin, relatif)
        parent = os.path.realpath(os.path.dirname(cible)) + os.sep
        if parent.startswith(dedans) and os.path.islink(cible):
            os.unlink(cible)
    for nom in os.listdir(chemin):
        if nom.startswith(".venv.") and os.path.islink(
            os.path.join(chemin, nom)
        ):
            os.unlink(os.path.join(chemin, nom))
    # « git worktree remove » retire l'entrée de git même quand il échoue à
    # effacer le dossier (fichier sans droit d'écriture, écrit pendant
    # l'effacement) : son code de retour ne dit donc rien du dossier, et un
    # second essai ne le reconnaît plus. Le dossier restant s'efface ici ;
    # les liens vers le principal sont déjà partis, rmtree ne suit pas les
    # autres.
    print(f"$ git worktree remove --force {chemin}", flush=True)
    runner(["git", "worktree", "remove", "--force", chemin], cwd=principal)
    if os.path.lexists(chemin):
        _rmtree_force(chemin)
    if os.path.lexists(chemin):
        raise Refused(_leftover_message(chemin))
    # Les entrées de git dont le dossier a disparu (« prunable »).
    _run(["git", "worktree", "prune"], principal, runner)
    return chemin


def _rmtree_force(chemin):
    """Efface chemin, en rendant inscriptible le dossier d'une entrée que
    le système refuse d'effacer ; ce qui résiste reste, sans exception."""

    def reessayer(fonction, cible, _exc):
        with contextlib.suppress(OSError):
            parent = os.path.dirname(cible)
            os.chmod(parent, os.stat(parent).st_mode | stat.S_IWUSR)
            if os.path.isdir(cible) and not os.path.islink(cible):
                os.chmod(cible, os.stat(cible).st_mode | stat.S_IRWXU)
            fonction(cible)

    if sys.version_info >= (3, 12):
        shutil.rmtree(chemin, onexc=reessayer)
    else:
        shutil.rmtree(chemin, onerror=reessayer)


# Ce que le noyau ajoute au lien /proc d'un dossier ou d'un fichier effacé.
DELETED = " (deleted)"
# Les lanceurs d'un serveur Odoo, par le nom d'un de leurs arguments.
SERVER_PROGRAMS = ("odoo-bin", "openerp-server", "run.sh", "odoo_bin.sh")


def _prefixes(chemin):
    """Le chemin tel qu'écrit et résolu : /proc donne le chemin résolu,
    un lien symbolique sur le chemin ne doit pas masquer un processus."""
    return {
        os.path.join(os.path.abspath(chemin), ""),
        os.path.join(os.path.realpath(chemin), ""),
    }


def _under(cible, prefixes):
    if cible.endswith(DELETED):
        cible = cible[: -len(DELETED)]
    return any(os.path.join(cible, "").startswith(p) for p in prefixes)


def _holder_pids(chemin):
    """{pid: commande} des processus dont le dossier courant ou un fichier
    ouvert est sous chemin, y compris quand chemin est déjà effacé ; lu
    dans /proc, vide ailleurs. Le processus courant et ses ancêtres n'y
    figurent jamais."""
    prefixes = _prefixes(chemin)
    exclus = _self_and_ancestors()
    trouves = {}
    for pid in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if not pid.isdigit() or int(pid) in exclus:
            continue
        liens = [os.path.join("/proc", pid, "cwd")]
        with contextlib.suppress(OSError):
            dossier_fd = os.path.join("/proc", pid, "fd")
            liens += [
                os.path.join(dossier_fd, f) for f in os.listdir(dossier_fd)
            ]
        for lien in liens:
            try:
                cible = os.readlink(lien)
            except OSError:
                continue
            if _under(cible, prefixes):
                trouves[int(pid)] = " ".join(_argv(pid))[:80]
                break
    return trouves


def _argv(pid):
    """Les arguments de pid, vides s'il est illisible."""
    try:
        with open(os.path.join("/proc", str(pid), "cmdline"), "rb") as f:
            brut = f.read()
    except OSError:
        return []
    return [a.decode(errors="replace") for a in brut.split(b"\0") if a]


def _detached_server(pid, prefixes):
    """Vrai pour un serveur Odoo détaché qui tourne dans le checkout :
    sans terminal de contrôle, son dossier courant sous le checkout, et
    l'un de ses arguments nomme un lanceur Odoo. Un shell, un éditeur ou
    un serveur tmux qui s'y trouve n'en est pas un, et reste."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as fichier:
            champs = fichier.read().rsplit(b")", 1)[1].split()
        cwd = os.readlink(f"/proc/{pid}/cwd")
    except (OSError, IndexError):
        return False
    # champs[4] : tty_nr, 0 sans terminal de contrôle.
    if len(champs) < 5 or champs[4] != b"0" or not _under(cwd, prefixes):
        return False
    return any(
        os.path.basename(a) in SERVER_PROGRAMS for a in _argv(pid)[:3]
    )


def _self_and_ancestors():
    """Le pid courant et ceux de ses ancêtres, lus dans /proc."""
    lst = set()
    pid = os.getpid()
    while pid > 1 and pid not in lst:
        lst.add(pid)
        try:
            with open(f"/proc/{pid}/stat", "rb") as fichier:
                pid = int(fichier.read().rsplit(b")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            break
    return lst


def _holders(chemin):
    """[« pid commande »] des processus qui tiennent chemin."""
    return [f"{pid} {cmd}" for pid, cmd in _holder_pids(chemin).items()]


def stop_holders(chemin, grace=10.0):
    """Arrête les serveurs Odoo détachés qui tournent dans chemin, et le
    groupe que chacun mène : SIGTERM, puis SIGKILL après grace secondes.
    Lancé dans sa propre session, un tel serveur survit à la session tmux
    de sa migration, écrit encore dans le dossier qu'on efface et garde ses
    connexions à la base. Tout autre processus qui tient chemin reste, et
    le refus de remove le nomme. Rend [« pid commande »] de ceux arrêtés."""
    prefixes = _prefixes(chemin)
    # L'empreinte se prend au balayage : un numéro libéré pendant la grâce
    # d'un autre ne désigne plus le même processus, et n'est pas signalé.
    cibles = [
        (lib_processus.empreinte(pid), pid, commande)
        for pid, commande in _holder_pids(chemin).items()
        if _detached_server(pid, prefixes)
    ]
    arretes = []
    for texte, pid, commande in cibles:
        if not texte:
            continue
        print(f"⏹ {t('Stopping')} {pid} {commande}", flush=True)
        if lib_processus.arreter_detache(texte, grace=grace):
            arretes.append(f"{pid} {commande}")
    return arretes


def prune(chemin, principal=None, runner=subprocess.run):
    """Oublie le checkout de travail chemin, dont le dossier a disparu :
    arrête ses serveurs détachés, puis `git worktree prune`. Un chemin dont
    le dossier existe encore est refusé, son verrou pouvant être tenu."""
    principal = main_root(principal or ".")
    if os.path.lexists(chemin):
        raise Refused(f"{t('The working checkout still exists:')} {chemin}")
    stop_holders(chemin)
    _run(["git", "worktree", "prune"], principal, runner)
    return chemin


def _leftover_message(chemin, limite=5):
    """Pourquoi chemin reste : ses premières entrées et qui les tient."""
    restes = []
    for racine, dossiers, fichiers in os.walk(chemin):
        restes += [os.path.join(racine, n) for n in dossiers + fichiers]
        if len(restes) >= limite:
            break
    message = f"{t('Could not remove the working checkout:')} {chemin}"
    if restes:
        message += " — " + ", ".join(restes[:limite])
    tenants = _holders(chemin)
    if tenants:
        message += f" — {t('still held by')} " + "; ".join(tenants[:limite])
    return message


def mirror(principal=None, chemin=None, runner=subprocess.run):
    """Crée ou met à jour le miroir dédié : `repo init --mirror` puis
    `repo sync`. Il ne fait que des fetch ; aucun checkout n'y travaille."""
    principal = main_root(principal or ".")
    chemin = os.path.expanduser(chemin or prefs()["mirror"])
    revision, manifeste = manifest_settings(principal)
    os.makedirs(chemin, exist_ok=True)
    if not os.path.isdir(os.path.join(chemin, ".repo")):
        locaux = os.path.join(principal, ".repo", "local_manifests")
        if os.path.isdir(locaux):
            shutil.copytree(
                locaux, os.path.join(chemin, ".repo", "local_manifests")
            )
        _run(
            repo_argv(principal)
            + [
                "init",
                "--mirror",
                "-u",
                f"file://{principal}",
                "-b",
                revision,
                "-m",
                manifeste,
                f"--repo-url={os.path.join(principal, '.repo', 'repo')}",
                "--no-repo-verify",
            ],
            chemin,
            runner,
        )
    _run(repo_argv(principal) + ["sync", "-j8"], chemin, runner)
    return chemin


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sous = parser.add_subparsers(dest="cmd", required=True)
    creer = sous.add_parser("create")
    creer.add_argument("name")
    creer.add_argument("--reference", choices=("main", "mirror"))
    creer.add_argument("--venv", choices=("link", "create"), default="link")
    ajout = sous.add_parser("add-version")
    ajout.add_argument("version")
    ajout.add_argument("--venv", choices=("link", "create"))
    sous.add_parser("list")
    retrait = sous.add_parser("remove")
    retrait.add_argument("path")
    sous.add_parser("mirror")
    elague = sous.add_parser("prune")
    elague.add_argument("path")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "create":
            print(create(args.name, args.reference, args.venv))
        elif args.cmd == "add-version":
            add_version(args.version, venv=args.venv)
        elif args.cmd == "list":
            for wt in list_worktrees():
                etat = "🔒" if wt["busy"] else "  "
                print(
                    f"{etat} {wt['name']:<20} {wt['path']}"
                    f"  [{', '.join(wt['versions']) or '-'}] venv={wt['venv']}"
                )
        elif args.cmd == "remove":
            remove(args.path)
        elif args.cmd == "mirror":
            print(mirror())
        elif args.cmd == "prune":
            prune(args.path)
    except Refused as exc:
        print(f"⛔ {exc.args[0]}")
        return 1
    except subprocess.CalledProcessError as exc:
        print(f"❌ {exc}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
