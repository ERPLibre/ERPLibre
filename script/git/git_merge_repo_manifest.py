#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import argparse
import copy
import csv
import logging
import os
import sys

new_path = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.append(new_path)

from script.git.git_freeze_manifest import (
    freeze_sources,
    honored_freeze_sources,
    honored_sources,
    read_sources,
)
from script.git.git_tool import GitTool
from script.git.manifest_freeze import (
    FORK_UPSTREAM_FREEZE_ATTR,
    FREEZE_ATTR,
    apply_freeze,
)
from script.setops import engine as setops_engine
from script.version.erplibre_state import get_version_extra

_logger = logging.getLogger(__name__)


DEFAULT_PATH_MANIFEST_CONF = os.path.join("conf", "git_manifest.csv")
DEFAULT_PATH_MANIFEST_MOBILE_CONF = os.path.join("conf", "git_manifest_mobile.csv")
DEFAULT_PATH_MANIFEST_STREAMDECK_CONF = os.path.join(
    "conf", "git_manifest_streamdeck.csv"
)
DEFAULT_PATH_MANIFEST_ERPLIBRE_HOME_CONF = os.path.join(
    "conf", "git_manifest_erplibre_home.csv"
)
DEFAULT_PATH_MANIFEST_ODOO_CONF = os.path.join("conf", "git_manifest_odoo.csv")
DEFAULT_PATH_MANIFEST_SETOPS_CONF = os.path.join("conf", "git_manifest_setops.csv")
DEFAULT_PATH_MANIFEST_PRIVATE_CONF = os.path.join("private", "default_git_manifest.csv")
DEFAULT_PATH_INSTALLED_ODOO_VERSION = os.path.join(
    ".repo", "installed_odoo_version.txt"
)
MOBILE_PATH = os.path.join("mobile", "erplibre_home_mobile")
# Le programme du deck et les jeux du Stream Deck : comme le mobile, leur
# liste n'entre que si l'un de leurs répertoires existe
# (install_erplibre_home.sh --stream-deck les y pose par repo sync) ou avec
# --with_streamdeck. Un serveur Odoo ne les a pas.
STREAMDECK_DECK_PATH = os.path.join("script", "stream_deck", "deck")
STREAMDECK_GAMES_PATH = os.path.join("script", "stream_deck", "games")
# L'extension GNOME ERPLibre Home, de même : son manifeste n'entre que si son
# répertoire existe (install_erplibre_home.sh l'y pose par repo sync) ou
# avec --with_erplibre_home. Sa liste est à part de celle du Stream Deck : la
# base d'ERPLibre Home s'installe sans le deck.
ERPLIBRE_HOME_EXTENSION_PATH = os.path.join(
    "script", "gnome-extension", "erplibre_home"
)
ODOO_VERSION_PATH = ".odoo-version"


def get_config(argv=None):
    """Parse command line arguments, extracting the config file name,
    returning the union of config file and command line arguments

    :return: dict of config file settings and command line arguments
    """
    # TODO update description
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="""Replace revision field in input2 from input1 if existing, create an output of new manifest.""",
        epilog="""\
""",
    )
    parser.add_argument(
        "--input",
        help="First manifest to merge into input2. Second manifest, overwrite by input1.",
    )
    parser.add_argument(
        "--output",
        default=".repo/local_manifests/erplibre_manifest.xml",
        help="Output of new manifest",
    )
    parser.add_argument(
        "--att_revision_only",
        action="store_true",
        help="Output of new manifest",
    )
    parser.add_argument("--with_OCA", action="store_true", help="Add OCA manifest")
    parser.add_argument(
        "--with_mobile",
        action="store_true",
        help="Add mobile project manifest",
    )
    parser.add_argument(
        "--with_streamdeck",
        action="store_true",
        help="Add the Stream Deck manifest list (deck program and games)",
    )
    parser.add_argument(
        "--with_erplibre_home",
        action="store_true",
        help="Add the ERPLibre Home GNOME extension manifest",
    )
    parser.add_argument(
        "--with_setops",
        action="store_true",
        help=(
            "Add Set-OPS engine manifest (manifest/git_manifest_setops.xml)."
            " Without this flag, it is added only when .repo/project.list"
            " already lists its path."
        ),
    )
    parser.add_argument(
        "--with_extra",
        action="store_true",
        help=(
            "Add extra modules manifest for current Odoo version"
            " (e.g. CybroOdoo). Version read from .odoo-version."
        ),
    )
    parser.add_argument(
        "--with_new_manifest",
        action="store_true",
        help="Will overwrite local manifest",
    )
    parser.add_argument(
        "--freeze",
        action="store_true",
        help=(
            f"Pin every project to the commit of its @{FREEZE_ATTR},"
            " keeping its branch in @upstream and @dest-branch. The"
            " manifests of the active Odoo version and of the installed"
            " ones (.repo/installed_odoo_version.txt), their private"
            " manifests and the common ones are frozen; a project without"
            " one follows its branch, with a warning."
        ),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=(
            "With --freeze, refuse a project without a commit instead of"
            " letting it follow its branch: nothing is written."
        ),
    )
    args = parser.parse_args(argv)
    return args


def main():
    config = get_config()
    git_tool = GitTool()

    if config.input:
        input_paths = [a for a in config.input.split(";") if a]
    else:
        input_paths = default_input_paths(
            with_OCA=config.with_OCA,
            with_mobile=config.with_mobile,
            with_streamdeck=config.with_streamdeck,
            with_erplibre_home=config.with_erplibre_home,
            with_setops=config.with_setops,
            with_extra=config.with_extra,
            with_new_manifest=config.with_new_manifest,
        )

    remotes_total = {}
    projects_total = {}
    default_remote_total = None

    # Un fichier cité deux fois ne compte qu'une fois, à sa première place.
    # L'ordre reste celui de la liste : le dernier fichier qui définit un
    # projet l'emporte, et un ensemble rendrait ce gagnant aléatoire.
    input_paths = list(dict.fromkeys(input_paths))
    fichiers_geles = honored_sources()
    # Un CSV peut écrire « ./private/… » : la comparaison se fait sur le
    # chemin normalisé.
    geles_normalises = {os.path.normpath(f) for f in fichiers_geles}
    hors_portee = []

    for index, input_path in enumerate(input_paths):
        (
            remotes,
            projects,
            default_remote,
        ) = git_tool.get_manifest_xml_info(filename=input_path, add_root=True)

        # Support multiple version odoo
        projects_copy = projects
        projects = {}
        for key, value in projects_copy.items():
            new_key = f"{key}+{value.get('@path')}"
            projects[new_key] = value
        if os.path.normpath(input_path) not in geles_normalises:
            hors_portee += strip_freeze(projects)

        if len(input_paths) == 1:
            # Only 1 input, same output
            remotes_total = remotes
            projects_total = projects
            break
        elif not index:
            # Preparation to accumulate data
            remotes_total = copy.deepcopy(remotes)
            projects_total = copy.deepcopy(projects)
            continue
        for key, value in projects.items():
            if key in projects_total:
                # Le commit gelé et sa base amont suivent la définition qui
                # l'emporte : ceux d'un fichier antérieur ne survivent pas à
                # une redéfinition qui n'en porte pas, et qui peut changer
                # de branche.
                for attr in (FREEZE_ATTR, FORK_UPSTREAM_FREEZE_ATTR):
                    projects_total[key].pop(f"@{attr}", None)
                if config.att_revision_only:
                    revision = value.get("@revision")
                    if revision:
                        projects_total[key]["@revision"] = revision
                    for attr in (FREEZE_ATTR, FORK_UPSTREAM_FREEZE_ATTR):
                        sha = value.get(f"@{attr}")
                        if sha:
                            projects_total[key][f"@{attr}"] = sha
                else:
                    projects_total[key].update(value)
            else:
                projects_total[key] = copy.deepcopy(value)

        for key, value in remotes.items():
            if key in remotes_total:
                remotes_total[key].update(value)
            else:
                remotes_total[key] = copy.deepcopy(value)

    geles, manquants = apply_freeze(projects_total, config.freeze)
    if config.freeze:
        print(f"Freeze: {len(geles)} projects pinned to their commit.")
        print_missing_freeze(manquants, fichiers_geles)
        if hors_portee:
            print(
                f"WARNING: {len(hors_portee)} {FREEZE_ATTR} outside the"
                " manifests of the installed Odoo versions, their private"
                " manifests and the common ones are ignored; remove them with"
                " make repo_unfreeze:"
            )
            for cle in sorted(hors_portee):
                print(f"  - {cle}")
        if config.strict and manquants:
            print(
                f"ERROR: {len(manquants)} projects have no {FREEZE_ATTR}"
                " and --strict refuses a branch; nothing was written:"
            )
            for cle in sorted(manquants):
                print(f"  - {cle}")
            return 1

    git_tool.generate_repo_manifest(
        remotes_config=remotes_total,
        projects_config=projects_total,
        output=config.output,
        default_remote=default_remote_total,
    )


def default_input_paths(
    with_OCA=False,
    with_mobile=False,
    with_streamdeck=False,
    with_erplibre_home=False,
    with_setops=False,
    with_extra=False,
    with_new_manifest=False,
):
    """Les fichiers sources du manifeste local, dans leur ordre de fusion.

    Sans `with_new_manifest`, les drapeaux se déduisent du checkout : la
    version d'Odoo active, les versions installées, l'application mobile,
    le programme du deck et les jeux du Stream Deck, l'extension GNOME,
    le moteur Set-OPS que Google Repo gère déjà, les modules extra. Un
    fichier cité deux fois n'est gardé qu'à sa PREMIÈRE place, et l'ordre
    est celui de la liste : lors de la fusion, le dernier fichier qui
    définit un projet l'emporte.
    """
    odoo_version = None
    if os.path.isfile(ODOO_VERSION_PATH):
        with open(ODOO_VERSION_PATH, "r") as f:
            odoo_version = f.readline().strip()

    # Add local manifest
    if not with_new_manifest:
        if odoo_version:
            with_OCA = True
        if os.path.isdir(MOBILE_PATH):
            with_mobile = True
        if os.path.isdir(STREAMDECK_DECK_PATH) or os.path.isdir(STREAMDECK_GAMES_PATH):
            with_streamdeck = True
        if os.path.isdir(ERPLIBRE_HOME_EXTENSION_PATH):
            with_erplibre_home = True
        if odoo_version and get_version_extra(odoo_version.strip()):
            with_extra = True
        if setops_is_managed():
            with_setops = True

    input_paths = []
    if with_OCA:
        append_file_path_manifest(input_paths, DEFAULT_PATH_MANIFEST_ODOO_CONF)
        if os.path.exists(".odoo-version"):
            if odoo_version:
                path_manifest_odoo_version = os.path.join(
                    "manifest", f"git_manifest_odoo{odoo_version}.xml"
                )
                if os.path.exists(path_manifest_odoo_version):
                    input_paths.append(path_manifest_odoo_version)
                else:
                    print(f"ERROR: {path_manifest_odoo_version} does not exist")
                path_manifest_odoo_version = os.path.join(
                    "manifest", f"git_manifest_odoo{odoo_version}_dev.xml"
                )
                if os.path.exists(path_manifest_odoo_version):
                    input_paths.append(path_manifest_odoo_version)

        if os.path.exists(DEFAULT_PATH_INSTALLED_ODOO_VERSION):
            with open(DEFAULT_PATH_INSTALLED_ODOO_VERSION, "r") as f:
                installed_versions = [a.strip() for a in f.readlines()]
            if installed_versions:
                for installed_odoo_version in installed_versions:
                    path_manifest_odoo_version = os.path.join(
                        "manifest",
                        f"git_manifest_{installed_odoo_version}.xml",
                    )
                    if os.path.exists(path_manifest_odoo_version):
                        input_paths.append(path_manifest_odoo_version)
                    else:
                        print(f"ERROR: {path_manifest_odoo_version} does not exist")
                    path_manifest_odoo_version = os.path.join(
                        "manifest",
                        f"git_manifest_{installed_odoo_version}_dev.xml",
                    )
                    if os.path.exists(path_manifest_odoo_version):
                        input_paths.append(path_manifest_odoo_version)

    if with_mobile:
        append_file_path_manifest(input_paths, DEFAULT_PATH_MANIFEST_MOBILE_CONF)
    if with_streamdeck:
        append_file_path_manifest(input_paths, DEFAULT_PATH_MANIFEST_STREAMDECK_CONF)
    if with_erplibre_home:
        append_file_path_manifest(input_paths, DEFAULT_PATH_MANIFEST_ERPLIBRE_HOME_CONF)
    if with_setops:
        append_file_path_manifest(input_paths, DEFAULT_PATH_MANIFEST_SETOPS_CONF)
    if with_extra and odoo_version:
        path_extra = os.path.join(
            "manifest",
            f"git_manifest_extra_odoo{odoo_version.strip()}.xml",
        )
        if os.path.exists(path_extra):
            input_paths.append(path_extra)
        else:
            print(f"WARNING: {path_extra} does not exist, skipping extra")
    if not with_mobile or not with_OCA:
        append_file_path_manifest(input_paths, DEFAULT_PATH_MANIFEST_CONF)
    append_file_path_manifest(input_paths, DEFAULT_PATH_MANIFEST_PRIVATE_CONF)

    return list(dict.fromkeys(input_paths))


def strip_freeze(projects):
    """Retire « freeze-revision » et « fork-upstream-freeze-revision » des
    projets d'un fichier. Rend les clés qui portaient l'un ou l'autre.

    La fusion n'applique que le gel des fichiers de `honored_sources` : les
    versions d'Odoo active et installées, leurs manifestes privés et les
    fragments communs.
    Celui d'un autre fichier est retiré avant la fusion, et son projet suit
    sa branche.
    """
    retires = []
    for cle, valeur in projects.items():
        sha = valeur.pop(f"@{FREEZE_ATTR}", None)
        base = valeur.pop(f"@{FORK_UPSTREAM_FREEZE_ATTR}", None)
        if sha or base:
            retires.append(cle)
    return retires


def print_missing_freeze(manquants, fichiers=None):
    """Liste les projets restés sur leur branche en mode --freeze.

    Seuls ceux des `fichiers` dont le gel est appliqué (par défaut,
    `honored_sources`) sont un avertissement ; ceux des autres fichiers ne
    sont jamais gelés et ne font l'objet que d'un compte. Un projet oublié
    dans un fichier qui gèle d'autres projets est nommé un par un. Un
    fichier qui n'en gèle aucun, celui d'une version installée jamais
    gelée par exemple, ne vaut qu'une ligne : le nommer projet par projet
    noierait les vrais oublis sous des centaines de lignes.
    """
    if fichiers is None:
        fichiers = honored_sources()
    try:
        definitions = read_sources(fichiers)
    except OSError:
        definitions = {c: [] for c in manquants}
    geles = {
        fichier
        for defs in definitions.values()
        for fichier, attrs in defs
        if attrs.get(FREEZE_ATTR)
    }
    oublies, sans_gel = [], {}
    for cle in sorted(c for c in manquants if c in definitions):
        siens = [fichier for fichier, _ in definitions[cle]]
        if not siens or any(f in geles for f in siens):
            oublies.append(cle)
        else:
            sans_gel.setdefault(siens[-1], []).append(cle)
    hors = len(manquants) - len(oublies) - sum(map(len, sans_gel.values()))
    if oublies:
        print(
            f"WARNING: {len(oublies)} projects have no"
            f" {FREEZE_ATTR} and follow their branch:"
        )
        for cle in oublies:
            print(f"  - {cle}")
    # Le fichier d'une version installée qui n'est pas l'active : seul
    # --all-versions l'écrit.
    installes = set(honored_freeze_sources()) - set(freeze_sources())
    for fichier, cles in sorted(sans_gel.items()):
        conseil = (
            " (make repo_freeze ALL_VERSIONS=1 freezes the installed Odoo versions)"
            if os.path.normpath(fichier) in installes
            else ""
        )
        print(
            f"WARNING: {fichier} freezes none of its {len(cles)} projects:"
            f" they follow their branch{conseil}."
        )
    if hors:
        print(f"{hors} projects outside the frozen files follow their branch.")


def common_input_paths(racine=""):
    """Les fragments communs à toutes les versions d'Odoo, dans leur ordre :
    ceux que listent les CSV de conf/, sans les manifestes privés. Ceux
    d'ERPLibre Home (l'extension GNOME, le programme du deck, les jeux du
    Stream Deck) en sont, même quand la fusion ne les lit pas faute de
    leur répertoire : leur gel ne dépend d'aucune version d'Odoo.

    Les CSV se lisent sous `racine` (le dossier courant par défaut) ; les
    chemins rendus restent tels que les CSV les écrivent, relatifs à elle.
    """
    chemins = []
    for conf in (
        DEFAULT_PATH_MANIFEST_ODOO_CONF,
        DEFAULT_PATH_MANIFEST_MOBILE_CONF,
        DEFAULT_PATH_MANIFEST_STREAMDECK_CONF,
        DEFAULT_PATH_MANIFEST_ERPLIBRE_HOME_CONF,
        DEFAULT_PATH_MANIFEST_CONF,
    ):
        append_file_path_manifest(chemins, os.path.join(racine, conf))
    return [c for c in dict.fromkeys(chemins) if c.endswith(".xml")]


def setops_is_managed(racine="."):
    """Vrai seulement si Google Repo gère déjà le chemin du moteur Set-OPS.

    Le chemin se lit dans le manifeste du moteur, jamais recopié ici. Seule
    `.repo/project.list` décide : un dossier présent au même chemin peut être
    un clone manuel, et l'ajouter au manifeste local ferait échouer le
    prochain `repo sync` sur un chemin occupé. Une déclaration illisible ou
    un `.repo/` absent n'allument rien.

    À l'inverse, un chemin que la liste porte reste dans la fusion quoi qui
    l'occupe : le sync suivant supprimerait sinon l'arbre qui s'y trouve,
    s'il est propre — un clone manuel et ses commits non poussés compris.
    """
    decl = setops_engine.declaration(racine)
    if decl is None:
        return False
    return setops_engine.managed_by_repo(racine, decl.path) is True


def append_file_path_manifest(input_paths, path_manifest):
    if os.path.exists(path_manifest):
        with open(path_manifest, "r") as f:
            csv_file = csv.DictReader(f)
            for row in csv_file:
                filepath = row.get("filepath")
                input_paths.append(filepath)


if __name__ == "__main__":
    sys.exit(main())
