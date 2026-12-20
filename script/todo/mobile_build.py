#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les sources du code que l'APK ERPLibre Home embarque pour son outil Code,
et les variables d'environnement qui les choisissent.

Deux étages décident de ce que l'APK porte :

- la compilation web (vite.config.ts du dépôt mobile) archive chaque dépôt du
  manifeste lu à ERPLIBRE_MANIFEST_PATH dans `src/public/repos/`, ou n'en
  archive aucun sous BUNDLE_SKIP_REPOS=1. Elle prend pour racine des dépôts
  `dirname(manifeste)/../..` : un manifeste réduit vit donc DEUX niveaux sous
  la racine ERPLibre, d'où `mobile/.bundle/manifest.xml` ;
- l'empaquetage Android (android/app/build.gradle) exclut de l'APK ces
  archives (`repos/`) ET la source de l'application (`repo/`), sauf sous la
  propriété gradle `slimApk=false`. Gradle la lit aussi dans la variable
  ORG_GRADLE_PROJECT_slimApk, ce qui la fait passer par `npx cap run
  android`, qui ne transmet aucune propriété.

Deux autres sources ne dépendent pas de `slimApk` : la racine du workspace
(`src/public/erplibre/`, Code › Bundle › ERPLibre), copiée sauf sous
BUNDLE_SKIP_ERPLIBRE=1, et les documents d'affichage (`src/public/test/`,
Code › Bundle › Test), toujours copiés. NONE et ERPLIBRE décident eux-mêmes
de la racine du workspace, l'un l'exclut, l'autre la garde ; les choix qui
embarquent la source de l'application la laissent à une question à part
(`asks_erplibre`).

Le module traduit un choix en préfixe d'environnement et produit le manifeste
réduit. Les fonctions travaillent sur des chaînes et des listes, sans I/O,
sauf `missing_on_disk` et `write_reduced_manifest`, minces enveloppes qui
lisent et écrivent le disque. Aucune phrase affichée : todo.py traduit.
"""

import copy
import os
import posixpath
import shlex
import xml.etree.ElementTree as ET

#: Aucune source, pas même la racine du workspace : la compilation la plus
#: rapide, et l'APK le plus léger.
NONE = "1"
#: La racine du workspace seulement (Code › Bundle › ERPLibre), plus de
#: 100 Mo : ni la source de l'application ni aucun dépôt.
ERPLIBRE_ONLY = "2"
#: La source de l'application seulement (Code › Bundle › Mobile).
APP = "3"
#: La source de l'application et les dépôts choisis (Code › Git URL).
SELECTED = "4"
#: La source de l'application et tous les dépôts du manifeste.
ALL = "5"
#: Les choix, dans l'ordre du menu.
CHOICES = (NONE, ERPLIBRE_ONLY, APP, SELECTED, ALL)

#: Les variables qui portent le choix des sources, dans l'ordre où le
#: préfixe les écrit.
SOURCE_VARIABLES = (
    "BUNDLE_SKIP_REPOS",
    "ORG_GRADLE_PROJECT_slimApk",
    "ERPLIBRE_MANIFEST_PATH",
    "BUNDLE_SKIP_ERPLIBRE",
)

#: Le manifeste complet du workspace, relatif à sa racine.
WORKSPACE_MANIFEST = os.path.join(
    ".repo", "local_manifests", "erplibre_manifest.xml"
)
#: Le manifeste réduit, relatif à la racine : deux niveaux sous elle, comme
#: l'exige la compilation web pour retrouver la racine des dépôts.
BUNDLE_MANIFEST = os.path.join("mobile", ".bundle", "manifest.xml")

_ENTETE = '<?xml version="1.0" encoding="UTF-8"?>\n'


def default_paths(odoo_version):
    """Le jeu de test : un petit dépôt et un dépôt d'addons, assez gros pour
    que la progression d'un transfert se voie. `odoo_version` est le contenu
    de `.odoo-version`, par exemple « 18.0 »."""
    return [
        "script/gnome-extension/erplibre_home",
        f"odoo{odoo_version.strip()}/addons/ERPLibre_erplibre_addons",
    ]


def normalize_path(path):
    """Un chemin de projet comparable à l'attribut `path` du manifeste :
    séparateurs POSIX, sans « ./ » de tête ni « / » final. Rend "" pour un
    chemin vide."""
    path = path.strip().replace("\\", "/")
    if not path:
        return ""
    path = posixpath.normpath(path)
    return "" if path == "." else path


def parse_paths(text):
    """Les chemins d'une réponse séparée par des virgules, normalisés, sans
    doublon ni entrée vide, dans l'ordre de saisie."""
    vus = []
    for morceau in text.split(","):
        chemin = normalize_path(morceau)
        if chemin and chemin not in vus:
            vus.append(chemin)
    return vus


def _projets(racine):
    """Les `<project>` qui portent un `path` : la compilation web ignore les
    autres, ils ne peuvent donc pas être choisis."""
    return [p for p in racine.findall("project") if p.get("path")]


def unknown_paths(manifest_xml, paths):
    """Les chemins de `paths` qu'aucun `<project path=…>` du manifeste ne
    porte, dans l'ordre de `paths`."""
    connus = {
        normalize_path(p.get("path"))
        for p in _projets(ET.fromstring(manifest_xml))
    }
    return [c for c in paths if normalize_path(c) not in connus]


def _texte(element):
    """L'élément sérialisé seul, sans le blanc qui le suit dans la source."""
    seul = copy.copy(element)
    seul.tail = None
    return ET.tostring(seul, encoding="unicode")


def reduce_manifest(manifest_xml, paths):
    """Le manifeste réduit aux projets dont le `path` figure dans `paths`.

    Les `<project>` retenus sont copiés tels quels, dans l'ordre de la source.
    Restent avec eux les `<remote>` qu'ils nomment, le `<default>` s'il
    existe et le `<remote>` qu'il nomme. Lève ValueError si un chemin n'est
    porté par aucun projet, ou si `paths` est vide : un manifeste sans projet
    produirait un transfert vide.
    """
    if not paths:
        raise ValueError("aucun chemin")
    inconnus = unknown_paths(manifest_xml, paths)
    if inconnus:
        raise ValueError(
            "chemins absents du manifeste : " + ", ".join(inconnus)
        )
    racine = ET.fromstring(manifest_xml)
    voulus = {normalize_path(c) for c in paths}
    projets = [
        p for p in _projets(racine) if normalize_path(p.get("path")) in voulus
    ]
    defaut = racine.find("default")
    noms = {p.get("remote") for p in projets if p.get("remote")}
    if defaut is not None and defaut.get("remote"):
        noms.add(defaut.get("remote"))
    remotes = [r for r in racine.findall("remote") if r.get("name") in noms]

    lignes = [_ENTETE + "<manifest>"]
    lignes += ["  " + _texte(r) for r in remotes]
    if defaut is not None:
        lignes.append("  " + _texte(defaut))
    lignes += ["  " + _texte(p) for p in projets]
    lignes.append("</manifest>")
    return "\n".join(lignes) + "\n"


def asks_erplibre(sources):
    """Vrai quand le choix `sources` laisse Bundle › ERPLibre à une question
    à part : APP, SELECTED et ALL. NONE l'exclut et ERPLIBRE_ONLY le garde
    d'office ; None, le livereload, n'embarque rien."""
    return sources in (APP, SELECTED, ALL)


def env_prefix(
    sources,
    manifest_path=None,
    skip_whisper=False,
    all_abis=False,
    include_erplibre=True,
    target=None,
    app_dir=None,
    debug_dev=False,
):
    """Le préfixe placé devant `compile_and_run.sh`, terminé par une espace.

    `debug_dev` pose toujours VITE_DEBUG_DEV, à true ou à false : la
    compilation web, sous l'un et l'autre script, le lit dans
    import.meta.env, et Vite fait primer une variable VITE_ de
    l'environnement sur `src/.env.<mode>`. La réponse de TODO décide seule,
    sans que le fichier soit réécrit : ni un VITE_DEBUG_DEV=true resté dans
    le fichier, ni une variable exportée dans le shell de TODO ne la
    contredit.

    `target`, le numéro de série adb de l'appareil choisi, pose CAP_TARGET :
    compile_and_run.sh construit alors par gradle et installe par `adb -s`,
    compile_and_run_livereload.sh le passe à `npx cap run android --target`.
    Il vaut dans les deux modes. None laisse Capacitor choisir sa cible, et
    `env -u` retire alors un CAP_TARGET hérité du shell de TODO : il
    désignerait un appareil que TODO n'a pas choisi.

    `app_dir` pose MOBILE_APP_DIR, en tête des affectations : le dépôt de
    l'application que compile_and_run.sh construit, relatif à la racine
    ERPLibre ou absolu. None n'y touche pas.

    `sources` vaut une des CHOICES, ou None quand la question ne s'applique
    pas (le mode livereload sert `src/` depuis le serveur Vite et ne lit pas
    les archives de l'APK). SELECTED exige `manifest_path`, chemin ABSOLU :
    la compilation web le résout depuis le dossier du dépôt mobile.
    NONE pose toujours BUNDLE_SKIP_ERPLIBRE=1 et ERPLIBRE_ONLY ne le pose
    jamais : le choix décide seul de Code › Bundle › ERPLibre.
    `include_erplibre` ne vaut que pour les choix où `asks_erplibre` est
    vrai ; faux, il pose BUNDLE_SKIP_ERPLIBRE=1 et l'APK perd Code › Bundle ›
    ERPLibre.

    Un choix fixe chacune des SOURCE_VARIABLES : celles qu'il ne pose pas,
    `env -u` les retire. La commande part d'une copie de l'environnement de
    TODO, et une variable exportée dans son shell contredirait sinon le
    choix. Une valeur vide ne suffit pas à l'effacer : la compilation web
    prend ERPLIBRE_MANIFEST_PATH dès qu'elle est définie, même vide.
    """
    poses = {}
    if sources == NONE:
        poses["BUNDLE_SKIP_REPOS"] = "1"
        poses["BUNDLE_SKIP_ERPLIBRE"] = "1"
    elif sources == ERPLIBRE_ONLY:
        poses["BUNDLE_SKIP_REPOS"] = "1"
    elif sources == APP:
        poses["BUNDLE_SKIP_REPOS"] = "1"
        poses["ORG_GRADLE_PROJECT_slimApk"] = "false"
    elif sources == SELECTED:
        if not manifest_path or not os.path.isabs(manifest_path):
            raise ValueError("SELECTED exige un manifest_path absolu")
        poses["ORG_GRADLE_PROJECT_slimApk"] = "false"
        poses["ERPLIBRE_MANIFEST_PATH"] = shlex.quote(manifest_path)
    elif sources == ALL:
        poses["ORG_GRADLE_PROJECT_slimApk"] = "false"
    elif sources is not None:
        raise ValueError(f"choix inconnu : {sources!r}")
    if asks_erplibre(sources) and not include_erplibre:
        poses["BUNDLE_SKIP_ERPLIBRE"] = "1"
    morceaux = []
    retires = []
    if sources is not None:
        retires = [v for v in SOURCE_VARIABLES if v not in poses]
    if not target:
        retires.append("CAP_TARGET")
    if retires:
        morceaux.append("env " + " ".join(f"-u {v}" for v in retires))
    if app_dir:
        morceaux.append(f"MOBILE_APP_DIR={shlex.quote(app_dir)}")
    morceaux += [f"{v}={poses[v]}" for v in SOURCE_VARIABLES if v in poses]
    if skip_whisper:
        morceaux.append("BUNDLE_SKIP_WHISPER=1")
    if all_abis:
        morceaux.append("ALL_ABIS=1")
    morceaux.append(f"VITE_DEBUG_DEV={'true' if debug_dev else 'false'}")
    if target:
        morceaux.append(f"CAP_TARGET={shlex.quote(target)}")
    return "".join(m + " " for m in morceaux)


def missing_on_disk(workspace, paths):
    """Les chemins de `paths` qui ne sont pas un dossier sous `workspace`."""
    return [c for c in paths if not os.path.isdir(os.path.join(workspace, c))]


def write_reduced_manifest(workspace, paths):
    """Écrit le manifeste réduit à `paths` dans BUNDLE_MANIFEST sous
    `workspace`, depuis WORKSPACE_MANIFEST, et rend son chemin absolu. Lève
    ValueError comme `reduce_manifest`, OSError si la source manque."""
    with open(
        os.path.join(workspace, WORKSPACE_MANIFEST), encoding="utf-8"
    ) as fh:
        texte = reduce_manifest(fh.read(), paths)
    cible = os.path.abspath(os.path.join(workspace, BUNDLE_MANIFEST))
    os.makedirs(os.path.dirname(cible), exist_ok=True)
    with open(cible, "w", encoding="utf-8") as fh:
        fh.write(texte)
    return cible
