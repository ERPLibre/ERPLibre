#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""erplibre-dist : un ERPLibre installé devient UN dépôt livrable versionné.

Un serveur d'hébergement lit une application dans un seul dépôt, à une
étiquette, et installe ses dépendances Python SANS index. ERPLibre assemble
son code par Google Repo depuis plus d'une centaine de dépôts, et tire ses
dépendances de PyPI. Ce constructeur part d'un ERPLibre DÉJÀ installé (Google
Repo synchronisé, venv posé) et en tire un dossier qui se suffit :

- `odoo<v>/odoo` et `odoo<v>/addons/<org>_<dépôt>`, tirés du commit par
  `git archive` — ni `.git`, ni fichier local non commité —, des seuls
  projets de l'arbre Odoo de la version, dans les groupes demandés (le cœur
  et `base`, `addons` par défaut), à leur commit figé EXACT : un projet qui
  suit sa branche fait refuser. `make repo_configure_all FREEZE=1` pose ces
  commits — dans `revision`, d'où `freeze-revision` est retiré — et
  synchronise les dépôts ; c'est le geste qui précède la construction ;
- sans les modules sous licence propriétaire (OPL-1, OEEL-1, « Other
  proprietary »), que le livrable ne peut pas redistribuer ;
- `roues/` : une roue par dépendance du venv, et `requirements.lock.txt` qui
  les nomme avec leur empreinte, pour une installation `--no-index
  --require-hashes` ;
- la configuration d'ERPLibre qui dit ses versions (`.erplibre-version`,
  `.odoo-version`, `conf/supported_version_erplibre.json`) : l'hôte y lit le
  Python à poser, rien n'est écrit ailleurs ; et ses images de base de
  données (`conf/module_list_image_db_odoo.json`), dont `odoo<v>_base` est le
  PROFIL, les modules d'une base neuve. Un module du profil absent du
  livrable — exclu pour sa licence, ou d'un dépôt hors des groupes — fait
  refuser ;
- `config.conf` dont l'`addons_path` est RELATIF à la racine du livrable, le
  lanceur `script/deployment/erplibre_serve.py`, et `PROVENANCE.lock` ;
- `setops-app.yml`, le contrat d'application de Set-OPS : l'interpréteur que
  `mise lock` verrouille pour le Python du couple (une archive
  python-build-standalone x86_64 glibc, nommée par sa somme), les roues et
  leur verrou, les paquets Debian des bibliothèques que lient les roues
  compilées sur cet hôte (`ldd`, puis `dpkg -S`), et la commande de service.
  Une bibliothèque introuvable fait refuser ; la construction tourne donc
  sur le système de la cible.

L'ÉPREUVE suit la construction : un venv neuf, bâti sur l'interpréteur
déclaré — téléchargé une fois dans ~/.cache/erplibre-dist, somme vérifiée —
et installé depuis `roues/` sans index, doit initialiser le profil dans une
base jetable. Un livrable qui ne s'installe pas hors ligne n'est pas rendu
comme prêt.

`--figer` joue d'abord les gardes du menu Git repository › Repo › Switch to
production — un gel présent dans manifest/, aucun commit local qu'une
synchronisation jetterait —, puis `make repo_configure_all FREEZE=1`. Sans
`--figer`, un projet dont le manifeste local diffère du gel de manifest/
est signalé, et la construction continue sur le manifeste local. `--detache
JOURNAL` relance le même constructeur hors de toute session, sa sortie dans
JOURNAL, puis recopie ce journal jusqu'au verdict : une connexion perdue
n'arrête que le suivi, et le relancer reprend le suivi de la construction
en cours au lieu d'en démarrer une autre.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import NamedTuple

# Lancé comme script, le dossier du script ouvre sys.path, pas la racine du
# dépôt : le paquet `script` ne s'y trouverait pas.
sys.path.append(str(Path(__file__).resolve().parents[2]))

from script import lib_processus  # noqa: E402
from script.git.manifest_freeze import is_sha  # noqa: E402

GROUPES_DEFAUT = ("odoo", "base", "addons")
PROPRIETAIRES = frozenset({"OPL-1", "OEEL-1", "Other proprietary"})
# La licence d'un module qui n'en déclare pas, d'après le chargeur d'Odoo.
LICENCE_PAR_DEFAUT = "LGPL-3"
MANIFESTE_FUSIONNE = (
    Path(".repo") / "local_manifests" / "erplibre_manifest.xml"
)
FICHIERS_DE_VERSION = (
    ".erplibre-version",
    ".odoo-version",
    "conf/supported_version_erplibre.json",
    "conf/module_list_image_db_odoo.json",
    "script/deployment/erplibre_serve.py",
)
BASE_EPREUVE = "erplibre_dist_epreuve"
# LE CONTRAT SET-OPS, à la racine du livrable : ce que l'hôte doit poser
# pour servir ce dépôt. Il est DÉRIVÉ à chaque construction, jamais saisi.
CONTRAT = "setops-app.yml"
# L'interpréteur que le contrat déclare : un CPython précompilé de
# python-build-standalone, que `mise lock` nomme avec sa somme et sa
# provenance. Une seule cible, celle des roues compilées : x86_64 glibc.
PLATEFORME_MISE = "linux-x64"
URL_PBS = re.compile(
    r"https://github\.com/astral-sh/python-build-standalone/releases/"
    r"download/(?P<pub>\d{8})/cpython-(?P<version>\d+\.\d+\.\d+)"
    r"(?:\+|%2B)(?P=pub)-x86_64-unknown-linux-gnu-install_only_stripped"
    r"\.tar\.gz"
)
# Les paquets qu'une installation Debian porte toujours : les nommer dans
# le contrat n'apprendrait rien à l'hôte.
PRIORITES_DE_BASE = frozenset({"required", "important"})
CIBLE_FIGER = (
    "make",
    "--no-print-directory",
    "repo_configure_all",
    "FREEZE=1",
)
# La dernière ligne d'un constructeur détaché : son code de sortie.
MARQUE_FIN = "erplibre-dist rc="
# Le Python d'ERPLibre, relatif à la racine. Le constructeur tourne sous le
# Python du système, sans les dépendances de todo : ce qui lit l'état des
# dépôts ou les fichiers de manifest/ s'exécute dans ce venv, en
# sous-processus, la racine pour dossier courant.
PYTHON_ERPLIBRE = Path(".venv.erplibre") / "bin" / "python"

# Les gardes de Git repository › Repo › Switch to production, jouées avant
# `CIBLE_FIGER` : un gel vide dans manifest/ ne fige rien, et une
# synchronisation sur les commits gelés jetterait les commits locaux qu'aucune
# branche ne tient. Rend 1 et nomme chaque refus sur sa sortie standard.
SCRIPT_GARDE = """\
import sys
from script.git import freeze_resolution
from script.todo.git_repo_menu import gel_des_sources

sources = gel_des_sources(".")
if sources is not None and not sources[0]:
    print("aucun commit gelé dans manifest/")
    sys.exit(1)
perdus = freeze_resolution.depots_en_danger(".", gel=True)
for d in perdus:
    print(
        f"{d['path']} : la synchronisation perdrait des commits locaux,"
        f" les mettre d'abord sur une branche : git -C {d['path']}"
        " switch -c <branche>"
    )
sys.exit(1 if perdus else 0)
"""

# Le gel des fichiers de manifest/ dont la fusion applique le gel : chemin →
# commit, en JSON. Comme dans la fusion, la dernière définition d'un projet
# parmi ces fichiers l'emporte, et son gel avec elle.
SCRIPT_GEL_MANIFESTE = """\
import json
from script.git import git_freeze_manifest as g, manifest_freeze as m

gel = {}
for definitions in g.read_sources(g.honored_freeze_sources()).values():
    _fichier, attrs = definitions[-1]
    sha = attrs.get(m.FREEZE_ATTR)
    if sha:
        gel[attrs.get("path") or attrs.get("name")] = sha
print(json.dumps(gel))
"""


class Projet(NamedTuple):
    nom: str
    chemin: str
    url: str
    freeze: str


def projets(textes_xml, groupes=GROUPES_DEFAUT, prefixe="") -> list[Projet]:
    """Les projets des manifestes `textes_xml` sous `prefixe` qui portent au
    moins un des `groupes`. Un projet en commentaire n'est pas lu, ce qui est
    voulu.

    Le commit figé est la `freeze-revision`, ou la `revision` quand elle est
    déjà un commit : c'est là que la fusion en mode figé le met."""
    remotes, retenus = {}, {}
    for texte in textes_xml:
        racine = ET.fromstring(texte)
        for r in racine.iter("remote"):
            remotes[r.get("name")] = r.get("fetch") or ""
        for p in racine.iter("project"):
            portes = set((p.get("groups") or "").split(","))
            if not portes & set(groupes):
                continue
            chemin = p.get("path") or p.get("name")
            if not chemin.startswith(prefixe):
                continue
            retenus[chemin] = (p.get("name"), p.get("remote"), p)
    rendus = []
    for chemin, (nom, remote, p) in sorted(retenus.items()):
        rendus.append(
            Projet(
                nom,
                chemin,
                remotes.get(remote, "") + nom,
                p.get("freeze-revision")
                or (p.get("revision") if is_sha(p.get("revision")) else ""),
            )
        )
    return rendus


def ecarts_de_freeze(liste, tetes) -> list[str]:
    """Les projets qui ne sont pas à leur commit figé. `tetes` : chemin →
    commit lu. Un projet qui suit sa branche est un écart : son contenu
    dépendrait du jour de la construction."""
    ecarts = []
    for p in liste:
        tete = tetes.get(p.chemin, "")
        if not p.freeze:
            ecarts.append(f"{p.chemin} : suit sa branche, aucun commit figé")
        elif tete != p.freeze:
            ecarts.append(
                f"{p.chemin} : {tete or 'illisible'} au lieu de {p.freeze}"
            )
    return ecarts


def licence_de(texte_manifeste: str) -> str:
    """La licence qu'un `__manifest__.py` déclare, ou celle d'Odoo par
    défaut. Lue sans exécuter le fichier."""
    try:
        valeur = ast.literal_eval(texte_manifeste)
    except (ValueError, SyntaxError):
        return ""
    if not isinstance(valeur, dict):
        return ""
    return str(valeur.get("license") or LICENCE_PAR_DEFAUT)


def modules_proprietaires(dossier: Path) -> list[tuple[str, str]]:
    """(module, licence) de chaque module propriétaire sous `dossier`."""
    exclus = []
    for manifeste in sorted(dossier.glob("*/__manifest__.py")):
        licence = licence_de(manifeste.read_text("utf-8", errors="replace"))
        if licence in PROPRIETAIRES:
            exclus.append((manifeste.parent.name, licence))
    return exclus


# Une roue : nom-version(-construction)?-python-abi-plateforme.whl (PEP 427).
_ROUE = re.compile(r"^([^-]+)-([^-]+)(?:-\d[^-]*)?-[^-]+-[^-]+-[^-]+\.whl$")


def ligne_lock(nom_roue: str, empreinte: str) -> str:
    """La ligne de `requirements.lock.txt` qui exige cette roue exacte."""
    m = _ROUE.match(nom_roue)
    if not m:
        raise ValueError(f"nom de roue illisible : {nom_roue}")
    return f"{m.group(1)}=={m.group(2)} --hash=sha256:{empreinte}"


def addons_path_relatif(chemins_absolus: str, racine: str, copies) -> str:
    """L'`addons_path` d'ERPLibre, ses entrées rendues relatives à `racine`.

    Seules restent les entrées qui tombent dans un projet de `copies` : une
    entrée hors de la racine, ou dans un dossier que le livrable ne porte
    pas, nommerait un chemin absent, qu'Odoo refuse au démarrage.

    La configuration d'ERPLibre écrit le chemin LOGIQUE du checkout ; la
    racine reçue peut être son chemin physique. Une entrée est donc lue
    sous ses deux formes, telle quelle et résolue."""
    prefixes = {
        racine.rstrip("/") + "/",
        os.path.realpath(racine).rstrip("/") + "/",
    }
    rendu = []
    for entree in chemins_absolus.split(","):
        entree = entree.strip().rstrip("/")
        relatif = None
        for forme in (entree, os.path.realpath(entree)):
            prefixe = next((p for p in prefixes if forme.startswith(p)), None)
            if prefixe:
                relatif = forme[len(prefixe) :]
                break
        if relatif is None:
            continue
        if any(relatif == c or relatif.startswith(c + "/") for c in copies):
            rendu.append(relatif)
    return ",".join(rendu)


def extraire_commit(
    source: Path, sha: str, dest: Path, popen=subprocess.Popen
):
    """Écrit dans `dest` l'arbre du commit `sha` du dépôt `source`, et rien
    d'autre. Lève RuntimeError si git ou l'archive échoue.

    Le COMMIT, pas l'arbre de travail : un correctif local non commité, un
    fichier non suivi ou ignoré (un `.env`, des fichiers générés) restent
    dehors, et le livrable est bien celui que PROVENANCE.lock nomme. Le
    filtre « data » de tarfile refuse un lien qui sortirait de `dest`."""
    dest.mkdir(parents=True, exist_ok=True)
    # Le `with` ferme les deux tubes et attend git, même sur une exception.
    with popen(
        ["git", "-C", str(source), "archive", "--format=tar", sha],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as proc:
        try:
            with tarfile.open(fileobj=proc.stdout, mode="r|") as archive:
                archive.extractall(dest, filter="data")
        except (tarfile.TarError, OSError) as souci:
            proc.kill()
            erreur = proc.stderr.read().decode("utf-8", "replace")
            raise RuntimeError(
                f"{source} : {souci} {erreur[-300:]}"
            ) from souci
        erreur = proc.stderr.read().decode("utf-8", "replace")
        code = proc.wait()
    if code != 0:
        raise RuntimeError(f"{source} : git archive — {erreur[-300:]}")


def retirer_proprietaires(dest: Path) -> list[tuple[str, str]]:
    """Retire de `dest` ses modules propriétaires ; rend (module, licence).
    Jugés sur ce qui a été extrait, donc sur ce qui serait livré."""
    exclus = modules_proprietaires(dest)
    for module, _licence in exclus:
        shutil.rmtree(dest / module)
    return exclus


def ecarts_de_sortie(racine: Path, sortie: Path) -> list[str]:
    """Pourquoi `sortie` ne peut pas être vidée puis remplie, ou [].

    La sortie est vidée avant chaque construction : elle ne doit ni
    contenir la racine, ni s'y trouver, ni être un dossier qui n'est pas un
    livrable précédent — un `~` ou un checkout y passeraient en entier."""
    r, s = racine.resolve(), sortie.resolve()
    if s == r or s in r.parents or r in s.parents:
        return [f"la sortie {s} chevauche la racine {r}"]
    if (
        s.is_dir()
        and any(n.name != ".git" for n in s.iterdir())
        and not (s / "PROVENANCE.lock").is_file()
    ):
        return [f"{s} n'est pas un livrable précédent : rien n'y est effacé"]
    return []


def vider_sortie(sortie: Path) -> None:
    """Vide `sortie` en gardant son `.git` : le livrable est un dépôt, et
    chaque reconstruction en devient un commit."""
    sortie.mkdir(parents=True, exist_ok=True)
    for entree in sortie.iterdir():
        if entree.name == ".git":
            continue
        if entree.is_dir() and not entree.is_symlink():
            shutil.rmtree(entree)
        else:
            entree.unlink()


# Une ligne de `pip freeze` : `nom==version`, ou `nom @ url` pour une
# dépendance tirée d'un dépôt git ou d'une URL (PEP 610).
_LIGNE_GEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\[\],-]*(==| @ )\S")


def lignes_du_gel(texte: str) -> tuple[list[str], list[str]]:
    """(gardées, refusées) parmi les lignes de `pip freeze`.

    Une dépendance tirée de git s'écrit `nom @ git+…@commit` : elle est
    gardée, et sa roue se construit comme les autres. Une ligne d'une autre
    forme n'a pas de version reproductible : elle est REFUSÉE, jamais
    écartée en silence."""
    gardees, refusees = [], []
    for ligne in (lg.strip() for lg in texte.splitlines()):
        if not ligne or ligne.startswith("#"):
            continue
        if re.match(r"^pkg[-_]resources==0\.0\.0$", ligne):
            continue
        (gardees if _LIGNE_GEL.match(ligne) else refusees).append(ligne)
    return gardees, refusees


def texte_provenance(liste, exclus, couple, interp=None) -> str:
    """`PROVENANCE.lock` : la première ligne identifie la version du code,
    ce que le lanceur lit pour décider d'une migration ; l'interpréteur
    déclaré suit, sans entrer dans cette clé."""
    empreinte = hashlib.sha256(
        "\n".join(f"{p.chemin}={p.freeze}" for p in liste).encode()
    ).hexdigest()[:16]
    lignes = [f"{couple}-{empreinte}", ""]
    if interp is not None:
        lignes += [
            f"interpreteur\t{interp.url}\tsha256:{interp.sha256}"
            f"\t{interp.provenance}",
            "",
        ]
    for p in liste:
        lignes.append(f"{p.chemin}\t{p.url}\t{p.freeze}")
    if exclus:
        lignes += ["", "# exclus pour leur licence"]
        lignes += [f"{c}/{m}\t{lic}" for c, m, lic in exclus]
    return "\n".join(lignes) + "\n"


def _jouer(executer, argv, **kw):
    vu = executer(argv, capture_output=True, text=True, **kw)
    if vu.returncode != 0:
        raise RuntimeError(
            f"{' '.join(map(str, argv[:4]))}… : "
            f"{(vu.stderr or vu.stdout)[-300:]}"
        )
    return vu.stdout


def _python_erplibre(racine: Path) -> Path | None:
    python = racine / PYTHON_ERPLIBRE
    return python if os.access(python, os.X_OK) else None


def ecarts_avec_manifest(racine: Path, liste, executer=subprocess.run):
    """Les projets de `liste` dont le commit du manifeste local n'est pas
    celui que manifest/ gèle, une ligne chacun ; ou la ligne qui dit que ce
    gel n'a pas pu être lu. Un projet que manifest/ ne gèle pas n'est pas
    comparé."""
    python = _python_erplibre(racine)
    if python is None:
        return [
            f"gel de manifest/ non lu : {racine / PYTHON_ERPLIBRE} absent,"
            " l'écart avec le manifeste local n'est pas vérifié"
        ]
    vu = executer(
        [str(python), "-c", SCRIPT_GEL_MANIFESTE],
        cwd=str(racine),
        capture_output=True,
        text=True,
    )
    try:
        gel = json.loads(vu.stdout) if vu.returncode == 0 else None
    except ValueError:
        gel = None
    if not isinstance(gel, dict):
        return [
            "gel de manifest/ non lu, l'écart avec le manifeste local n'est"
            f" pas vérifié : {(vu.stderr or vu.stdout)[-300:]}"
        ]
    lignes = []
    for p in liste:
        attendu = gel.get(p.chemin)
        if attendu and attendu != p.freeze:
            lignes.append(
                f"{p.chemin} : manifeste local sur"
                f" {p.freeze or 'sa branche'}, manifest/ gèle {attendu}"
                " — relancer avec --figer pour suivre manifest/"
            )
    return lignes


def modules_absents(
    sortie: Path, addons_path: str, odoo: str, modules
) -> list[str]:
    """Les `modules` qu'aucun dossier d'addons du livrable ne porte.

    Un module est présent si `<entrée>/<module>/__manifest__.py` existe pour
    une entrée de `addons_path` (relative à `sortie`) ou pour les addons du
    cœur, `odoo<odoo>/odoo/odoo/addons`, qu'Odoo ajoute de lui-même.
    """
    dossiers = [sortie / e.strip() for e in addons_path.split(",") if e]
    dossiers.append(sortie / f"odoo{odoo}" / "odoo" / "odoo" / "addons")
    return [
        m
        for m in modules
        if not any((d / m / "__manifest__.py").is_file() for d in dossiers)
    ]


class Interpreteur(NamedTuple):
    """Une archive python-build-standalone, telle que `mise lock` la
    verrouille : sa version de CPython, son url, sa somme, sa provenance."""

    version: str
    url: str
    sha256: str
    provenance: str

    @property
    def nom(self) -> str:
        return urllib.parse.unquote(self.url.rsplit("/", 1)[-1])


def version_python(racine: Path, v) -> str:
    from script.deployment import erplibre_serve as S

    return S.version_python(racine, v)


def lire_verrou_mise(texte: str, version: str) -> Interpreteur:
    """L'interpréteur `version` d'un `mise.lock`, pour `PLATEFORME_MISE`.

    Lève ValueError si l'entrée manque, si sa somme n'est pas un sha256, ou
    si son url n'est pas une archive python-build-standalone de CETTE
    version pour x86_64 glibc, saveur `install_only_stripped`."""
    import tomllib

    try:
        verrou = tomllib.loads(texte)
    except tomllib.TOMLDecodeError as souci:
        raise ValueError(f"mise.lock illisible : {souci}") from None
    entrees = (verrou.get("tools") or {}).get("python") or []
    if isinstance(entrees, dict):
        entrees = [entrees]
    for entree in entrees:
        if str(entree.get("version")) != version:
            continue
        cle = f"platforms.{PLATEFORME_MISE}"
        plateforme = entree.get(cle) or (entree.get("platforms") or {}).get(
            PLATEFORME_MISE
        )
        if not isinstance(plateforme, dict):
            raise ValueError(f"mise.lock : python {version} sans {cle}")
        somme = str(plateforme.get("checksum") or "")
        url = str(plateforme.get("url") or "")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", somme):
            raise ValueError(f"mise.lock : somme « {somme} » hors sha256")
        m = URL_PBS.fullmatch(url)
        if not m or m["version"] != version:
            raise ValueError(
                f"mise.lock : « {url} » n'est pas l'archive"
                f" install_only_stripped x86_64 de CPython {version}"
            )
        return Interpreteur(
            version,
            url,
            somme.split(":", 1)[1],
            str(plateforme.get("provenance") or ""),
        )
    raise ValueError(f"mise.lock : aucune entrée python {version}")


def _mise() -> str | None:
    """Le binaire mise, même hors du PATH : son installateur le pose dans
    ~/.local/bin, comme `lib_python_provider.sh` le cherche."""
    trouve = shutil.which("mise")
    if trouve:
        return trouve
    defaut = Path(
        os.environ.get("MISE_INSTALL_PATH")
        or Path.home() / ".local" / "bin" / "mise"
    )
    return str(defaut) if os.access(defaut, os.X_OK) else None


def verrouiller_interpreteur(
    version: str, dossier: Path, executer=subprocess.run
) -> Interpreteur:
    """`mise lock` de CPython `version` dans `dossier`, jetable : aucune
    configuration mise de l'utilisateur ni du dépôt n'y entre, et mise ne
    compile jamais. Lève RuntimeError ou ValueError."""
    mise = _mise()
    if mise is None:
        raise RuntimeError("mise absent : il verrouille l'interpréteur")
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / "mise.toml").write_text(
        f'[tools]\npython = "{version}"\n', "utf-8"
    )
    (dossier / "mise.lock").write_text("", "utf-8")
    env = dict(
        os.environ,
        MISE_CEILING_PATHS=str(dossier.parent),
        MISE_PYTHON_COMPILE="false",
    )
    _jouer(
        executer,
        [mise, "lock", "--platform", PLATEFORME_MISE, "python"],
        cwd=str(dossier),
        env=env,
    )
    return lire_verrou_mise(
        (dossier / "mise.lock").read_text("utf-8"), version
    )


def _sha256(chemin: Path) -> str:
    h = hashlib.sha256()
    with chemin.open("rb") as fichier:
        for bloc in iter(lambda: fichier.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def _telecharger(url: str, chemin: Path) -> None:
    with urllib.request.urlopen(url, timeout=120) as reponse:
        with chemin.open("wb") as fichier:
            shutil.copyfileobj(reponse, fichier)


def dossier_cache() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "erplibre-dist"


def archive_interpreteur(
    interp: Interpreteur, cache: Path, telecharger=_telecharger
) -> Path:
    """L'archive de `interp` dans `cache`, de somme vérifiée : reprise du
    cache si sa somme est la bonne, téléchargée sinon. Lève RuntimeError si
    la somme téléchargée diffère ; rien de faux ne reste dans le cache."""
    cache.mkdir(parents=True, exist_ok=True)
    cible = cache / interp.nom
    if cible.is_file() and _sha256(cible) == interp.sha256:
        return cible
    partiel = cible.with_name(cible.name + ".partiel")
    try:
        telecharger(interp.url, partiel)
        vu = _sha256(partiel)
        if vu != interp.sha256:
            raise RuntimeError(
                f"{interp.nom} : somme {vu}, le verrou dit {interp.sha256}"
            )
        partiel.replace(cible)
    finally:
        partiel.unlink(missing_ok=True)
    return cible


def extraire_interpreteur(archive: Path, dossier: Path) -> Path:
    """Extrait l'archive dans `dossier` et rend son `python/bin/python3`.
    Le filtre `data` refuse liens absolus, remontées et fichiers spéciaux."""
    with tarfile.open(archive) as tar:
        tar.extractall(dossier, filter="data")
    python = dossier / "python" / "bin" / "python3"
    if not python.is_file():
        raise RuntimeError(f"{archive.name} : pas de python/bin/python3")
    return python


def paquets_systeme(roues: Path, executer=subprocess.run) -> list[str]:
    """Les paquets Debian qui portent les bibliothèques que lient les roues
    compilées sur l'hôte de construction (étiquette `linux_*`) ; une roue
    `manylinux` embarque les siennes. Une bibliothèque introuvable lève
    RuntimeError : l'hôte ne la trouverait pas davantage."""
    with tempfile.TemporaryDirectory(prefix="erplibre-dist-so-") as tmp:
        bibliotheques = set()
        for roue in sorted(roues.glob("*.whl")):
            if not re.search(r"-linux_[a-z0-9_]+\.whl$", roue.name):
                continue
            dossier = Path(tmp) / roue.name
            with zipfile.ZipFile(roue) as z:
                noms = [
                    n for n in z.namelist() if re.search(r"\.so(\.|$)", n)
                ]
                z.extractall(dossier, noms)
            for nom in noms:
                sortie = _jouer(executer, ["ldd", str(dossier / nom)])
                for ligne in sortie.splitlines():
                    if "not found" in ligne:
                        raise RuntimeError(
                            f"{roue.name} : {ligne.strip()}"
                        )
                    m = re.search(r"=>\s*(/\S+)", ligne)
                    if m and not m[1].startswith(tmp):
                        bibliotheques.add(os.path.realpath(m[1]))
        if not bibliotheques:
            return []
        sortie = _jouer(executer, ["dpkg", "-S", *sorted(bibliotheques)])
        paquets = {
            ligne.split(":", 1)[0].split(",")[0].strip()
            for ligne in sortie.splitlines()
            if ": " in ligne
        }
        priorites = _jouer(
            executer,
            ["dpkg-query", "-W", "-f", "${Package}\t${Priority}\n"]
            + sorted(paquets),
        )
        de_base = {
            ligne.split("\t")[0]
            for ligne in priorites.splitlines()
            if ligne.split("\t")[-1] in PRIORITES_DE_BASE
        }
        return sorted(paquets - de_base)


def texte_contrat(interp: Interpreteur, paquets) -> str:
    """Le `setops-app.yml` du livrable. Le service lance le lanceur par le
    `python3` du venv que l'hôte a posé ; l'état d'Odoo vit dans `donnees`,
    que l'hôte monte hors du code."""
    lignes = [
        "# Généré par erplibre-dist : ne pas éditer, reconstruire.",
        "norme: 1",
        "execution: python",
        "interpreteur: mise",
        f'version_runtime: "{interp.version}"',
        f"interpreteur_sha256: {interp.sha256}",
        "dependances: livrees",
        "roues: roues",
        "roues_verrou: requirements.lock.txt",
    ]
    lignes += ["paquets:"] + [f"  - {p}" for p in paquets] if paquets else [
        "paquets: []"
    ]
    lignes += [
        'demarrer: "python3 script/deployment/erplibre_serve.py'
        ' --venv-courant --port {port} --etat donnees"',
        "sante: /web/health",
        "etat:",
        "  base: postgresql",
        "  dossier: donnees",
        "secrets:",
        "  - ODOO_ADMIN_PASSWD",
    ]
    return "\n".join(lignes) + "\n"


def construire(
    racine: Path,
    sortie: Path,
    groupes=GROUPES_DEFAUT,
    executer=subprocess.run,
    epreuve=True,
    dire=print,
    popen=subprocess.Popen,
    fige=False,
    cache=None,
    telecharger=_telecharger,
) -> list[str]:
    """Construit le livrable de `racine` dans `sortie`. Rend les écarts ;
    une liste vide veut dire un livrable construit ET éprouvé.

    Sans `fige` — `figer` n'a pas tourné —, chaque projet dont le commit
    diffère du gel de manifest/ est signalé par `dire`, sans refus : le
    manifeste local a été généré avant le dernier gel, ou sans lui."""
    from script.deployment import erplibre_serve as S

    v = S.versions(racine)
    if v is None:
        return ["versions d'ERPLibre illisibles"]
    manifeste = racine / MANIFESTE_FUSIONNE
    if not manifeste.is_file():
        return [f"manifeste fusionné absent : {manifeste}"]
    liste = projets([manifeste.read_text("utf-8")], groupes, f"odoo{v.odoo}/")
    if not liste:
        return ["aucun projet dans les groupes demandés"]
    if not fige:
        for ligne in ecarts_avec_manifest(racine, liste, executer):
            dire(f"  ⚠ {ligne}")
    tetes = {}
    for p in liste:
        vu = executer(
            ["git", "-C", str(racine / p.chemin), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
        )
        tetes[p.chemin] = vu.stdout.strip() if vu.returncode == 0 else ""
    ecarts = ecarts_de_freeze(liste, tetes)
    if ecarts:
        return ecarts

    ecarts = ecarts_de_sortie(racine, sortie)
    if ecarts:
        return ecarts
    version = version_python(racine, v)
    if not version:
        return [f"Python du couple {v.couple} illisible"]
    try:
        with tempfile.TemporaryDirectory(prefix="erplibre-dist-mise-") as tmp:
            interp = verrouiller_interpreteur(
                version, Path(tmp) / "verrou", executer
            )
    except (RuntimeError, ValueError) as souci:
        return [f"interpréteur : {souci}"]
    dire(f"  · interpréteur : {interp.nom}")
    vider_sortie(sortie)
    exclus = []
    for p in liste:
        cible = sortie / p.chemin
        try:
            extraire_commit(racine / p.chemin, p.freeze, cible, popen)
        except RuntimeError as souci:
            return [f"copie : {souci}"]
        exclus += [
            (p.chemin, m, lic) for m, lic in retirer_proprietaires(cible)
        ]
    dire(f"  · {len(liste)} projets copiés, {len(exclus)} modules exclus")

    for rel in FICHIERS_DE_VERSION:
        cible = sortie / rel
        cible.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(racine / rel, cible)
    absolu = S.addons_path_de(
        (racine / "config.conf").read_text("utf-8", errors="replace")
    )
    relatif = addons_path_relatif(
        absolu, str(racine), [p.chemin for p in liste]
    )
    (sortie / "config.conf").write_text(
        f"[options]\naddons_path = {relatif}\n", "utf-8"
    )
    try:
        modules = S.profil(sortie, v)
    except ValueError as souci:
        return [f"profil : {souci}"]
    absents = modules_absents(sortie, relatif, v.odoo, modules)
    if absents:
        return [f"module du profil absent du livrable : {m}" for m in absents]
    dire(f"  · profil : {len(modules)} modules, tous présents")
    (sortie / "PROVENANCE.lock").write_text(
        texte_provenance(liste, exclus, v.couple, interp), "utf-8"
    )

    python, odoo_bin = S.chemins(racine, v)
    gel = _jouer(
        executer, [str(python), "-m", "pip", "freeze", "--exclude-editable"]
    )
    gardees, refusees = lignes_du_gel(gel)
    if refusees:
        return [
            f"dépendance sans version reproductible : {l}" for l in refusees
        ]
    requis = sortie / "requirements.txt"
    requis.write_text("\n".join(gardees) + "\n", "utf-8")
    roues = sortie / "roues"
    _jouer(
        executer,
        [
            str(python),
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "-r",
            str(requis),
            "-w",
            str(roues),
        ],
    )
    lignes = []
    for roue in sorted(roues.glob("*.whl")):
        empreinte = hashlib.sha256(roue.read_bytes()).hexdigest()
        lignes.append(ligne_lock(roue.name, empreinte))
    (sortie / "requirements.lock.txt").write_text(
        "\n".join(lignes) + "\n", "utf-8"
    )
    if len(lignes) != len(gardees):
        return [f"{len(gardees)} dépendances mais {len(lignes)} roues"]
    dire(f"  · {len(lignes)} roues")
    try:
        paquets = paquets_systeme(roues, executer)
    except RuntimeError as souci:
        return [f"bibliothèque système : {souci}"]
    (sortie / CONTRAT).write_text(texte_contrat(interp, paquets), "utf-8")
    dire(f"  · {CONTRAT} : {len(paquets)} paquets Debian")
    if not epreuve:
        return []
    return eprouver(sortie, interp, executer, dire, cache, telecharger)


def eprouver(
    sortie: Path,
    interp: Interpreteur,
    executer=subprocess.run,
    dire=print,
    cache=None,
    telecharger=_telecharger,
) -> list[str]:
    """Un venv neuf, bâti sur l'interpréteur que le contrat déclare et
    installé depuis `roues/` SANS index, doit initialiser le profil dans une
    base jetable, détruite ensuite."""
    from script.deployment import erplibre_serve as S

    v = S.versions(sortie)
    venv = sortie / f".venv.{v.couple}"
    with tempfile.TemporaryDirectory(prefix="erplibre-dist-py-") as tmp:
        try:
            archive = archive_interpreteur(
                interp, cache or dossier_cache(), telecharger
            )
            base = extraire_interpreteur(archive, Path(tmp))
            vu = _jouer(
                executer,
                [
                    str(base),
                    "-c",
                    "import platform; print(platform.python_version())",
                ],
            ).strip()
            if vu != interp.version:
                raise RuntimeError(
                    f"{interp.nom} rend Python {vu}, pas {interp.version}"
                )
            _jouer(executer, [str(base), "-m", "venv", str(venv)])
            _jouer(
                executer,
                [
                    str(venv / "bin" / "python"),
                    "-m",
                    "pip",
                    "install",
                    "--no-index",
                    "--find-links",
                    str(sortie / "roues"),
                    "--require-hashes",
                    "-r",
                    str(sortie / "requirements.lock.txt"),
                ],
            )
            _python, odoo_bin = S.chemins(sortie, v)
            chemins = ",".join(
                str(sortie / e)
                for e in S.addons_path_de(
                    (sortie / "config.conf").read_text("utf-8")
                ).split(",")
                if e
            )
            _jouer(
                executer,
                [
                    str(venv / "bin" / "python"),
                    str(odoo_bin),
                    "--addons-path",
                    chemins,
                    "-d",
                    BASE_EPREUVE,
                    "-i",
                    ",".join(S.profil(sortie, v)),
                    "--stop-after-init",
                    "--without-demo",
                    "all",
                ],
            )
        except (RuntimeError, ValueError, OSError, tarfile.TarError) as souci:
            return [f"épreuve : {souci}"]
        finally:
            # Verdict ignoré : `--if-exists` rend 0 sans base, et un échec ici
            # ne change pas celui de l'épreuve, déjà rendu.
            executer(
                ["dropdb", "--if-exists", BASE_EPREUVE],
                capture_output=True,
                text=True,
            )
            shutil.rmtree(venv, ignore_errors=True)
    dire(f"  · épreuve : venv hors ligne sur {interp.nom}, base initialisée")
    return []


def garder(racine: Path, executer=subprocess.run) -> list[str]:
    """Les refus de `SCRIPT_GARDE`, joué dans le venv d'ERPLibre, ou [].
    Un venv absent est un refus : rien ne dirait alors ce que la
    synchronisation perdrait."""
    python = _python_erplibre(racine)
    if python is None:
        return [
            f"garde : {racine / PYTHON_ERPLIBRE} absent, rien n'est figé"
        ]
    vu = executer(
        [str(python), "-c", SCRIPT_GARDE],
        cwd=str(racine),
        capture_output=True,
        text=True,
    )
    if vu.returncode == 0:
        return []
    lignes = (vu.stdout or "").strip().splitlines()
    return [f"garde : {ligne}" for ligne in lignes] or [
        f"garde : {(vu.stderr or '')[-300:]}"
    ]


def figer(racine: Path, executer=subprocess.run, dire=print) -> list[str]:
    """Met chaque projet sur son commit figé par la cible d'ERPLibre, qui
    fusionne le manifeste en mode figé et synchronise. Rend les écarts.

    `garder` passe d'abord : un refus est un écart, et la cible ne tourne
    pas."""
    ecarts = garder(racine, executer)
    if ecarts:
        return ecarts
    vu = executer(
        list(CIBLE_FIGER), cwd=str(racine), capture_output=True, text=True
    )
    if vu.returncode != 0:
        return [f"figer : {(vu.stderr or vu.stdout)[-300:]}"]
    dire("  · dépôts figés")
    return []


def argv_enfant(argv) -> list[str]:
    """L'argv du constructeur détaché : le même, sans `--detache` ni sa
    valeur, marqué pour écrire son verdict en dernière ligne."""
    rendu, sauter = [], False
    for mot in argv:
        if sauter:
            sauter = False
        elif mot == "--detache":
            sauter = True
        elif not mot.startswith("--detache="):
            rendu.append(mot)
    return [sys.executable, str(Path(__file__).resolve()), *rendu, "--marquer"]


def fichier_pid(journal: Path) -> Path:
    return Path(f"{journal}.pid")


# Ce que porte l'argv de tout constructeur détaché (`argv_enfant`), chaque
# élément entier : un fichier pid sans empreinte n'est reconnu que par eux.
MARQUEURS = (str(Path(__file__).resolve()), "--marquer")


def construction_en_cours(journal: Path) -> str | None:
    """L'empreinte complète (« pid:démarrage ») de la construction encore
    en cours sur `journal`, ou None.

    Le fichier pid porte l'empreinte du constructeur : un numéro réattribué
    à un autre processus ne la reprend pas. Un fichier qui ne porte qu'un
    numéro n'est reconnu que si le processus porte les `MARQUEURS`."""
    try:
        texte = fichier_pid(journal).read_text()
    except OSError:
        return None
    pid = lib_processus.retrouver(texte, MARQUEURS)
    return lib_processus.empreinte(pid) if pid else None


def lancer_detache(argv, journal: Path, popen=subprocess.Popen):
    """Lance `argv` dans une session à lui, sortie dans `journal`, et
    écrit son pid à côté. Rend le processus.

    Sa PROPRE session : un ssh qui se ferme envoie SIGHUP à son groupe, et
    la construction ne doit pas en faire partie."""
    journal.parent.mkdir(parents=True, exist_ok=True)
    with open(journal, "w", encoding="utf-8") as sortie:
        proc = popen(
            argv,
            stdout=sortie,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            env=dict(os.environ, PYTHONUNBUFFERED="1"),
        )
    # Sorti avant d'être lu, le constructeur n'a plus d'empreinte : son
    # numéro seul reste reconnaissable par les `MARQUEURS`.
    trace = lib_processus.empreinte(proc.pid) or str(proc.pid)
    fichier_pid(journal).write_text(f"{trace}\n")
    return proc


def verdict_du_journal(texte: str) -> int | None:
    """Le code que la dernière marque de fin porte, ou None sans marque."""
    for ligne in reversed(texte.splitlines()):
        if ligne.startswith(MARQUE_FIN):
            reste = ligne[len(MARQUE_FIN) :].strip()
            return int(reste) if reste.isdigit() else 1
    return None


def suivre(journal: Path, termine, dormir=time.sleep, ecrire=None, pas=5.0):
    """Recopie `journal` au fil de l'eau jusqu'à sa marque de fin, et rend
    le code qu'elle porte.

    `termine()` dit si le constructeur est fini. Fini SANS marque, il a été
    interrompu : c'est un échec, jamais un silence qu'on attendrait."""
    ecrire = ecrire or (lambda s: print(s, end="", flush=True))
    lu = 0
    while True:
        fini = termine()
        try:
            texte = journal.read_text("utf-8", errors="replace")
        except OSError:
            texte = ""
        if len(texte) > lu:
            ecrire(texte[lu:])
            lu = len(texte)
        code = verdict_du_journal(texte)
        if code is not None:
            return code
        # `fini` est lu AVANT le journal : un verdict écrit juste avant la
        # fin est donc toujours vu.
        if fini:
            ecrire("✗ construction interrompue, aucun verdict écrit\n")
            return 1
        dormir(pas)


def detacher(argv, journal: Path) -> int:
    """Lance ou reprend la construction détachée de `journal`, la suit
    jusqu'au verdict et le rend.

    Le fichier pid dit qu'un verdict n'a pas encore été rendu. Encore
    vivant, la construction est SUIVIE, pas relancée ; finie hors
    connexion, son verdict est rendu au lieu d'être écrasé par une
    construction neuve. Une fois rendu, le fichier est retiré, et l'appel
    suivant construit à nouveau."""
    if fichier_pid(journal).exists():
        cible = construction_en_cours(journal)
        if cible is not None:
            print(f"construction déjà en cours, suivie : {journal}")
            # L'empreinte, et non la ligne de commande : un processus qui
            # sort vide sa ligne de commande avant d'être récolté.
            code = suivre(
                journal, lambda: not lib_processus.retrouver(cible)
            )
        else:
            print(
                f"construction finie hors connexion, son verdict : {journal}"
            )
            code = suivre(journal, lambda: True)
    else:
        proc = lancer_detache(argv_enfant(argv), journal)
        print(f"construction détachée, journal : {journal}")
        code = suivre(journal, lambda: proc.poll() is not None)
    fichier_pid(journal).unlink(missing_ok=True)
    return code


def principal(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    # Sans abréviation : `--detach` vaudrait `--detache`, que l'enfant ne
    # se verrait pas retirer, et il se détacherait à son tour.
    analyseur = argparse.ArgumentParser(
        description=__doc__.splitlines()[0], allow_abbrev=False
    )
    analyseur.add_argument("--racine", type=Path, required=True)
    analyseur.add_argument("--sortie", type=Path, required=True)
    analyseur.add_argument("--groupes", default=",".join(GROUPES_DEFAUT))
    analyseur.add_argument("--sans-epreuve", action="store_true")
    analyseur.add_argument("--figer", action="store_true")
    analyseur.add_argument("--detache", type=Path, metavar="JOURNAL")
    analyseur.add_argument(
        "--marquer", action="store_true", help=argparse.SUPPRESS
    )
    args = analyseur.parse_args(argv)
    if args.detache:
        return detacher(argv, args.detache.expanduser().resolve())
    racine = args.racine.resolve()
    ecarts = figer(racine) if args.figer else []
    if not ecarts:
        ecarts = construire(
            racine,
            args.sortie.resolve(),
            tuple(g for g in args.groupes.split(",") if g),
            epreuve=not args.sans_epreuve,
            fige=args.figer,
        )
    for ecart in ecarts:
        print(f"✗ {ecart}", file=sys.stderr, flush=True)
    if not ecarts:
        print(f"✓ livrable prêt : {args.sortie}", flush=True)
    code = 1 if ecarts else 0
    if args.marquer:
        print(f"{MARQUE_FIN}{code}", flush=True)
    return code


if __name__ == "__main__":
    sys.exit(principal())
