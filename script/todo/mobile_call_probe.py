#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les dépôts de l'application ERPLibre Home qui portent la sonde d'appel de
la phase 0, et la commande qui en construit l'APK du banc avec la sonde.

Un dépôt porte la sonde quand il a ses deux moitiés, `src/call_probe/` (le
web, que vite.config.ts n'inclut que sous CALL_SPIKE=1) et
`android/app/src/callspike/` (le natif, que android/app/build.gradle
n'ajoute que sous la propriété callSpike). Les candidats sont le dépôt
principal, `mobile/erplibre_home_mobile` relatif à la racine ERPLibre, puis
les autres worktrees git de l'application, dans l'ordre de `git worktree
list --porcelain`.

Les fonctions travaillent sur des chaînes, sans I/O, sauf
`worktree_porcelain`, mince enveloppe autour de git ; le disque se lit par
le prédicat `is_dir` que reçoit `candidates`. Aucune phrase affichée :
mobile_menu traduit.
"""

import os
import subprocess
from dataclasses import dataclass

from script.todo import mobile_build

#: Le dépôt principal de l'application, relatif à la racine ERPLibre : la
#: valeur par défaut de MOBILE_APP_DIR dans compile_and_run.sh.
APP_MOBILE = os.path.join("mobile", "erplibre_home_mobile")

#: Les deux moitiés de la sonde, relatives au dépôt de l'application.
PROBE_DIRS = (
    os.path.join("android", "app", "src", "callspike"),
    os.path.join("src", "call_probe"),
)

#: La compilation : l'APK du banc (HTTP en clair, autorités de
#: l'utilisateur) avec la sonde.
COMMAND = "./mobile/compile_and_run.sh --bench --call-probe"


@dataclass(frozen=True)
class Checkout:
    """Un dépôt de l'application qui porte la sonde.

    `path` est la valeur de MOBILE_APP_DIR : APP_MOBILE pour le dépôt
    principal, le chemin absolu de git pour un worktree. `branch` est la
    branche sans `refs/heads/`, None sur une tête détachée ou hors git ;
    `head`, le commit, "" quand git ne l'a pas donné."""

    path: str
    branch: str | None
    head: str
    main: bool


def parse_worktrees(porcelain):
    """Les blocs de `git worktree list --porcelain`, dans leur ordre : un
    dict par worktree, clés `path`, `head`, `branch` (None sans ligne
    `branch`) et `bare`. Les lignes inconnues sont ignorées."""
    blocs = []
    courant = None
    for ligne in porcelain.splitlines():
        cle, _, valeur = ligne.partition(" ")
        if cle == "worktree":
            courant = {"path": valeur, "head": "", "branch": None, "bare": False}
            blocs.append(courant)
        elif courant is None:
            continue
        elif cle == "HEAD":
            courant["head"] = valeur
        elif cle == "branch":
            courant["branch"] = valeur.removeprefix("refs/heads/")
        elif cle == "bare":
            courant["bare"] = True
    return blocs


def carries_probe(path, is_dir):
    """Vrai quand le dépôt `path` porte les deux moitiés de la sonde."""
    return all(is_dir(os.path.join(path, d)) for d in PROBE_DIRS)


def candidates(porcelain, root, is_dir, main_dir=APP_MOBILE):
    """Les dépôts qui portent la sonde : le principal d'abord, puis les
    worktrees, en Checkout.

    `root` est la racine ERPLibre, absolue et sans lien symbolique pour
    se comparer aux chemins de git ; `main_dir`, le dépôt principal relatif
    à elle. La branche du dépôt principal vient du bloc de git qui porte son
    chemin ; à défaut, du premier bloc, le worktree principal de git. Sous
    Google Repo, `.git` est un lien vers `.repo/projects/…git`, et git
    nomme ce dossier-là à la place du dépôt : ce premier bloc n'est alors
    pas un autre dépôt, et ne devient pas un candidat. Un bloc `bare`, ou
    dont le dossier ne porte pas la sonde, est écarté ; `is_dir` reçoit des
    chemins sous `root` ou absolus."""
    blocs = parse_worktrees(porcelain)
    principal_abs = os.path.normpath(os.path.join(root, main_dir))
    principal = next(
        (b for b in blocs if os.path.normpath(b["path"]) == principal_abs),
        blocs[0] if blocs else None,
    )
    rendus = []
    if carries_probe(principal_abs, is_dir):
        rendus.append(
            Checkout(
                main_dir,
                principal["branch"] if principal else None,
                principal["head"] if principal else "",
                True,
            )
        )
    for bloc in blocs:
        if bloc is principal or bloc["bare"]:
            continue
        if carries_probe(bloc["path"], is_dir):
            rendus.append(Checkout(bloc["path"], bloc["branch"], bloc["head"], False))
    return rendus


def build_command(app_dir, target):
    """La ligne de commande de la compilation : MOBILE_APP_DIR=`app_dir`,
    sans dépôt ni racine du workspace dans l'APK (mobile_build.NONE), sur
    l'appareil `target` (une série adb, ou None pour laisser compile_and_run
    poser par `adb` sans série)."""
    prefixe = mobile_build.env_prefix(mobile_build.NONE, target=target, app_dir=app_dir)
    return f"{prefixe}{COMMAND}"


def worktree_porcelain(app_path):
    """La sortie de `git worktree list --porcelain` dans `app_path`, ou ""
    quand git manque ou refuse : le dépôt principal reste alors le seul
    candidat."""
    try:
        fini = subprocess.run(
            ["git", "-C", str(app_path), "worktree", "list", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return fini.stdout if fini.returncode == 0 else ""
