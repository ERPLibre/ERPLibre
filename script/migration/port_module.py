#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Porter le CODE de modules Odoo d'une version vers une version cible.

Une seule chaîne, deux étapes par module, dans cet ordre :

1. `odoo_module_migrate` de l'OCA (script/OCA_odoo-module-migrator), de
   `--from` à `--to`. Le migrateur parcourt lui-même les versions
   intermédiaires : il enchaîne ses paliers de `--init-version-name`
   jusqu'à `--target-version-name` et applique chaque script
   `migrate_XXX_YYY` du parcours. Il est lancé un module à la fois, dans
   son propre processus : ses scripts gardent un état de classe qui se
   cumule d'un module à l'autre dans un même processus.
2. `upgrade_code` d'Odoo 18, quand la cible est 18.0 ou plus et que la
   source est 17.0 ou moins. Le fichier `odoo/cli/upgrade_code.py` est
   exécuté SEUL, par l'interpréteur du venv d'Odoo 18 : en mode autonome
   il ne lit que `--addons-path`, alors que `odoo-bin upgrade_code` y
   ajoute les addons du cœur et parcourt tout Odoo. Chaque script de
   `odoo/upgrade_code/` dont la version tombe dans l'intervalle passe par
   `--script`, sauf les exemples : `17.5-00-example` se déclare lui-même
   cassé. `--glob <module>/**/*` borne la réécriture au module.

Ce qu'une étape a changé se mesure par une empreinte des fichiers du
module avant et après : la mesure vaut avec ou sans git, et pour les deux
outils, dont aucun ne rapporte ses écritures de façon exploitable.

`--dry-run` travaille sur une COPIE temporaire de chaque module et
imprime le diff entre l'original et la copie portée. Le migrateur n'a pas
de mode à blanc, et `upgrade_code --dry-run` ne verrait pas ce que le
migrateur aurait écrit avant lui : seule une copie montre l'effet cumulé
des deux étapes. Rien n'est écrit hors du dossier temporaire.

Les avertissements et les erreurs du migrateur (ses `text_warnings` et
`text_errors`) sont ce qui reste à faire à la main. Ils sont lus dans le
journal que le migrateur écrit par `--log-path`, sans couleurs, et
regroupés dans le rapport final.

Le portage s'écrit en place : un arbre git sale pour un module est refusé
(sauf `--force`), car le résultat doit se relire par `git diff`. Rien
n'est commité par défaut ; `--commit` commite chaque étape qui a changé
quelque chose dans le dépôt du module.

`--copy-to DOSSIER` copie d'abord chaque module dans DOSSIER/<module>, en
remplaçant ce qui s'y trouve, puis porte la copie : c'est le passage d'un
arbre `odoo<V>.0/addons/<dépôt>` à celui de la version suivante.

Un Ctrl+C arrête le portage : les modules en file ne commencent pas, les
outils en cours sont tués, et l'étape interrompue n'est pas commitée. Le
migrateur et upgrade_code tournent dans leur propre session, hors du
groupe de premier plan du terminal : le migrateur avale KeyboardInterrupt
et sort en 0, si bien que son code de sortie ne dirait pas l'arrêt. Seul
port_module.py reçoit le signal, et c'est lui qui tue les outils.

Codes de sortie : 0 tout a passé, 1 une étape a échoué, 2 refus avant
tout portage (arguments, arbre sale, outil absent, versions en désaccord),
130 portage interrompu par Ctrl+C.
"""

from __future__ import annotations

import argparse
import ast
import concurrent.futures
import difflib
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.append(RACINE)

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


DOSSIER_MIGRATEUR = os.path.join("script", "OCA_odoo-module-migrator")
PAQUET_MIGRATEUR = "odoo_module_migrate"
VENV_MIGRATEUR = ".venv"
UPGRADE_CODE = os.path.join("odoo18.0", "odoo", "odoo", "cli", "upgrade_code.py")
DOSSIER_SCRIPTS_UPGRADE_CODE = os.path.join("odoo18.0", "odoo", "odoo", "upgrade_code")
# Le venv d'Odoo 18 porte les deux versions dans son nom
# (`.venv.odoo18.0_python3.12.16`) : il se cherche, il ne se compose pas.
MOTIF_VENV_ODOO18 = ".venv.odoo18.0*"

NOMS_MANIFESTE = ("__manifest__.py", "__openerp__.py")
# Ce qui n'est pas du code du module : ni empreinte, ni copie, ni diff.
IGNORES = (".git", "__pycache__")

# Les versions proposées par le formulaire. Le migrateur couvre 8.0 → 19.0 ;
# ERPLibre installe 12.0 à 18.0, et 19.0 reste une cible.
VERSIONS_SOURCE = tuple(f"{n}.0" for n in range(12, 19))
VERSIONS_CIBLE = tuple(f"{n}.0" for n in range(13, 20))
# La première version dont upgrade_code porte des scripts (17.5-*) : un
# module déjà en 18.0 n'a plus rien à y gagner.
VERSION_UPGRADE_CODE = 18

ETAPE_MIGRATEUR = "odoo_module_migrate"
ETAPE_UPGRADE_CODE = "upgrade_code"
ETAPE_COPIE = "copy"

# Une ligne du journal du migrateur, au format de son FileHandler :
# « AAAA-MM-JJ hh:mm:ss,mmm,mmm odoo_module_migrate.log WARNING texte ».
# Les lignes qui ne commencent pas ainsi prolongent le message précédent.
LIGNE_JOURNAL = re.compile(
    r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+,\d+ \S+ "
    r"(DEBUG|INFO|WARNING|ERROR|CRITICAL) (.*)$"
)

# Les appels git et l'affichage passent par un seul verrou chacun :
# deux `git commit` concurrents dans un même dépôt se disputent index.lock.
VERROU_GIT = threading.Lock()
VERROU_SORTIE = threading.Lock()

# Posé par le premier Ctrl+C : les modules qui le voient s'arrêtent sans
# commiter, et un outil qui démarre après lui est tué aussitôt.
INTERRUPTION = threading.Event()
# Les outils lancés dans leur propre session, que l'interruption tue.
PROCESSUS = set()
VERROU_PROCESSUS = threading.Lock()
CODE_INTERRUPTION = 130


def executer(commande, capture_output=False, check=False, **options):
    """`subprocess.run`, qui inscrit l'outil lancé par `start_new_session`.

    Un processus inscrit est tué par `arreter_processus`. L'inscription et
    la lecture de INTERRUPTION se font sous le même verrou que l'arrêt :
    un outil qui démarre pendant l'arrêt est vu par l'un ou par l'autre.
    """
    if capture_output:
        options["stdout"] = options["stderr"] = subprocess.PIPE
    isole = options.get("start_new_session", False)
    with subprocess.Popen(commande, **options) as processus:
        if isole:
            with VERROU_PROCESSUS:
                PROCESSUS.add(processus)
                if INTERRUPTION.is_set():
                    tuer(processus)
        try:
            sortie, erreur = processus.communicate()
        finally:
            with VERROU_PROCESSUS:
                PROCESSUS.discard(processus)
    fini = subprocess.CompletedProcess(commande, processus.returncode, sortie, erreur)
    if check:
        fini.check_returncode()
    return fini


def tuer(processus):
    """SIGTERM au groupe du processus : ses propres sous-processus compris."""
    try:
        os.killpg(processus.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass


def arreter_processus():
    """Poser INTERRUPTION et tuer les outils en cours."""
    with VERROU_PROCESSUS:
        INTERRUPTION.set()
        for processus in list(PROCESSUS):
            tuer(processus)


# Le lanceur de sous-processus, remplaçable par les tests.
lancer = executer


# --------------------------------------------------------------------------- #
# Versions et manifestes
# --------------------------------------------------------------------------- #
def majeure(version):
    """« 16.0 » → 16 ; toute autre forme → None."""
    trouve = re.fullmatch(r"(\d+)\.0", str(version or "").strip())
    return int(trouve.group(1)) if trouve else None


def chemin_manifeste(chemin_module):
    """Le manifeste du module, ou None si le dossier n'en porte pas."""
    for nom in NOMS_MANIFESTE:
        chemin = os.path.join(chemin_module, nom)
        if os.path.isfile(chemin):
            return chemin
    return None


def version_du_manifeste(chemin_module):
    """La série Odoo que déclare le manifeste, ou None.

    La clé « version » d'un module Odoo s'écrit « <série>.<x>.<y>.<z> »,
    ex. « 16.0.1.0.0 ». Une version sans série (« 1.0 ») ne dit rien de
    la version d'Odoo et rend None, comme un manifeste illisible.
    """
    manifeste = chemin_manifeste(chemin_module)
    if not manifeste:
        return None
    try:
        with open(manifeste, encoding="utf-8") as fichier:
            contenu = ast.literal_eval(fichier.read())
    except (OSError, SyntaxError, ValueError):
        return None
    if not isinstance(contenu, dict):
        return None
    trouve = re.match(r"^(\d+)\.0\.\d", str(contenu.get("version", "")))
    if not trouve or not 8 <= int(trouve.group(1)) <= 19:
        return None
    return f"{trouve.group(1)}.0"


def detecter_source(modules):
    """La version source commune aux modules, et les raisons d'un refus.

    Rend `(version, erreurs)`. Des modules en désaccord, ou un module dont
    la version ne se lit pas, sont un refus : porter un module 15.0 avec
    les scripts 16.0 → 17.0 l'abîmerait sans bruit.
    """
    par_version = {}
    for nom, chemin in modules:
        par_version.setdefault(version_du_manifeste(chemin), []).append(nom)
    erreurs = []
    illisibles = par_version.pop(None, [])
    if illisibles:
        erreurs.append(
            t("Cannot read the Odoo version of these manifests, pass --from:")
            + " "
            + ", ".join(sorted(illisibles))
        )
    if len(par_version) > 1:
        detail = "; ".join(
            f"{version}: {', '.join(sorted(noms))}"
            for version, noms in sorted(par_version.items())
        )
        erreurs.append(t("The modules do not declare the same version:") + " " + detail)
    if erreurs or not par_version:
        return None, erreurs
    return next(iter(par_version)), []


# --------------------------------------------------------------------------- #
# Chemins
# --------------------------------------------------------------------------- #
def developper_chemins(chemins, filtre=None):
    """Les modules désignés, en `[(nom, chemin absolu)]` triés par nom.

    Un chemin est un module (il porte un manifeste) ou un dossier d'addons
    (chaque sous-dossier qui porte un manifeste). `filtre` garde les seuls
    noms cités ; un nom cité que rien ne fournit est une erreur, comme un
    chemin qui n'est ni l'un ni l'autre. Rend `(modules, erreurs)`.
    """
    modules = []
    erreurs = []
    for brut in chemins:
        chemin = os.path.abspath(brut)
        if chemin_manifeste(chemin):
            modules.append((os.path.basename(chemin), chemin))
            continue
        if not os.path.isdir(chemin):
            erreurs.append(t("Path not found:") + " " + brut)
            continue
        trouves = [
            (nom, os.path.join(chemin, nom))
            for nom in sorted(os.listdir(chemin))
            if chemin_manifeste(os.path.join(chemin, nom))
        ]
        if not trouves:
            erreurs.append(t("No Odoo module in this directory:") + " " + brut)
        modules.extend(trouves)
    if filtre:
        noms = set(filtre)
        absents = noms - {nom for nom, _chemin in modules}
        if absents:
            erreurs.append(
                t("Modules not found in the given paths:")
                + " "
                + ", ".join(sorted(absents))
            )
        modules = [(nom, chemin) for nom, chemin in modules if nom in noms]
    # Un module désigné deux fois (son dossier d'addons, puis lui-même) se
    # porte une fois : deux portages du même dossier se marcheraient dessus.
    uniques, vus = [], set()
    for nom, chemin in sorted(modules):
        if os.path.realpath(chemin) not in vus:
            vus.add(os.path.realpath(chemin))
            uniques.append((nom, chemin))
    return uniques, erreurs


def doublons(modules):
    """Les noms portés par plus d'un chemin."""
    vus = {}
    for nom, chemin in modules:
        vus.setdefault(nom, []).append(chemin)
    return {nom: chemins for nom, chemins in vus.items() if len(chemins) > 1}


# --------------------------------------------------------------------------- #
# Outils externes
# --------------------------------------------------------------------------- #
def trouver_migrateur(racine, python=None):
    """`(python, dossier, erreur)` du migrateur OCA.

    L'erreur, quand il y en a une, dit quoi taper depuis la racine
    d'ERPLibre : le clone vient du manifeste de dev par `repo sync`, et
    son venv se crée comme le fait le menu TODO › Upgrade Module.
    """
    dossier = os.path.join(racine, DOSSIER_MIGRATEUR)
    if not os.path.isfile(os.path.join(dossier, PAQUET_MIGRATEUR, "__main__.py")):
        return (
            None,
            dossier,
            t("The OCA odoo-module-migrator is not cloned in")
            + f" {DOSSIER_MIGRATEUR}. "
            + t("It comes from manifest/git_manifest_erplibre_odoo_dev.xml.")
            + " "
            + t("From the ERPLibre root, run:")
            + "\n  make repo_configure_all",
        )
    python = python or os.path.join(dossier, VENV_MIGRATEUR, "bin", "python")
    if not os.access(python, os.X_OK):
        return (
            None,
            dossier,
            t("The OCA odoo-module-migrator has no venv. From the ERPLibre root, run:")
            + f"\n  cd {DOSSIER_MIGRATEUR} && python3 -m venv {VENV_MIGRATEUR}"
            + f" && {VENV_MIGRATEUR}/bin/pip install -r requirements.txt",
        )
    return python, dossier, None


def trouver_python_odoo18(racine):
    """L'interpréteur du venv d'Odoo 18, ou None."""
    for venv in sorted(glob.glob(os.path.join(racine, MOTIF_VENV_ODOO18))):
        python = os.path.join(venv, "bin", "python")
        if os.access(python, os.X_OK):
            return python
    return None


def version_tuple(texte):
    """« 17.5 » → (17, 5), pour comparer les préfixes des scripts."""
    return tuple(int(part) for part in re.findall(r"\d+", texte))


def scripts_upgrade_code(racine, source, cible):
    """Les scripts d'upgrade_code à jouer pour `source` → `cible`.

    Un script `<version>-<nn>-<nom>.py` se joue quand
    source < version <= cible. Les exemples sont écartés.
    """
    if majeure(source) is None or majeure(cible) is None:
        return []
    bas, haut = version_tuple(source), version_tuple(cible)
    retenus = []
    motif = os.path.join(racine, DOSSIER_SCRIPTS_UPGRADE_CODE, "*.py")
    for chemin in sorted(glob.glob(motif)):
        nom = os.path.splitext(os.path.basename(chemin))[0]
        if "example" in nom or "-" not in nom:
            continue
        if bas < version_tuple(nom.partition("-")[0]) <= haut:
            retenus.append(nom)
    return retenus


def upgrade_code_concerne(source, cible):
    """Vrai quand la cible atteint 18.0 depuis une source d'avant 18.0."""
    return majeure(source) < VERSION_UPGRADE_CODE <= majeure(cible)


def commande_migrateur(python, dossier_addons, nom, source, cible, journal):
    """La commande du migrateur OCA pour un module, sans commit ni pre-commit.

    `--no-pre-commit` est obligatoire et non une préférence : le migrateur
    lance `pre-commit run -a`, c'est-à-dire sur TOUT le dépôt du module,
    dès que son répertoire courant porte un `.pre-commit-config.yaml`.

    `--no-remove-migration-folder` aussi : le migrateur retire `migrations/`
    par `rm -r <chemin>` passé au shell sans guillemets, si bien qu'un
    chemin à espace supprime un dossier étranger au module.
    `retirer_migrations` le fait à sa place.
    """
    return [
        python,
        "-m",
        PAQUET_MIGRATEUR,
        "--directory",
        dossier_addons,
        "--modules",
        nom,
        "--init-version-name",
        source,
        "--target-version-name",
        cible,
        "--no-commit",
        "--no-pre-commit",
        "--no-remove-migration-folder",
        "--log-level",
        "INFO",
        "--log-path",
        journal,
    ]


def commande_upgrade_code(racine, python, dossier_addons, nom, script):
    """La commande d'upgrade_code autonome, bornée à un module et un script."""
    return [
        python,
        os.path.join(racine, UPGRADE_CODE),
        "--addons-path",
        dossier_addons,
        "--glob",
        f"{nom}/**/*",
        "--script",
        script,
    ]


def sur_pour_le_shell(chemin):
    """Vrai quand `chemin` passe tel quel dans une commande shell.

    Le migrateur renomme `__openerp__.py` par `mv <ancien> <nouveau>` passé
    au shell sans guillemets : un espace ou un métacaractère y coupe le
    chemin ou y ajoute une commande.
    """
    return shlex.quote(chemin) == chemin


def retirer_migrations(dossier_module):
    """Retirer le dossier `migrations/` du module, comme le migrateur.

    Les scripts de migration d'une version ne valent plus dans la
    suivante. Rend vrai quand il y avait quelque chose à retirer.
    """
    chemin = os.path.join(dossier_module, "migrations")
    if os.path.islink(chemin):
        os.unlink(chemin)
        return True
    if os.path.isdir(chemin):
        shutil.rmtree(chemin)
        return True
    return False


def lire_journal(texte, remplacer=None):
    """`(avertissements, erreurs)` du journal du migrateur.

    Un message s'étend sur plusieurs lignes quand il cite le fichier en
    cause ; les lignes de suite lui sont rattachées. `remplacer` =
    `(ancien, nouveau)` réécrit un chemin dans les messages : le migrateur
    cite les fichiers en absolu, et à blanc dans la copie temporaire.

    Un même message n'est gardé qu'une fois : les scripts du migrateur
    partagent leurs tables de motifs par un attribut de classe, si bien
    qu'un motif d'un palier se signale de nouveau à chaque palier suivant.
    """
    enregistrements = []
    for ligne in texte.splitlines():
        trouve = LIGNE_JOURNAL.match(ligne)
        if trouve:
            enregistrements.append([trouve.group(1), trouve.group(2)])
        elif enregistrements and ligne.strip():
            enregistrements[-1][1] += " " + ligne.strip()
    avertissements, erreurs = [], []
    for niveau, message in enregistrements:
        if remplacer:
            message = message.replace(*remplacer)
        if niveau == "WARNING":
            liste = avertissements
        elif niveau in ("ERROR", "CRITICAL"):
            liste = erreurs
        else:
            continue
        if message not in liste:
            liste.append(message)
    return avertissements, erreurs


# --------------------------------------------------------------------------- #
# Fichiers
# --------------------------------------------------------------------------- #
def empreinte(dossier):
    """{chemin relatif: sha1} des fichiers du dossier, hors IGNORES."""
    resultat = {}
    for racine, dossiers, fichiers in os.walk(dossier):
        dossiers[:] = [d for d in dossiers if d not in IGNORES]
        for nom in fichiers:
            chemin = os.path.join(racine, nom)
            with open(chemin, "rb") as fichier:
                resultat[os.path.relpath(chemin, dossier)] = hashlib.sha1(
                    fichier.read()
                ).hexdigest()
    return resultat


def comparer(avant, apres):
    """Ce qui a changé entre deux empreintes, en listes triées."""
    return {
        "added": sorted(set(apres) - set(avant)),
        "removed": sorted(set(avant) - set(apres)),
        "modified": sorted(n for n in set(avant) & set(apres) if avant[n] != apres[n]),
    }


def nb_changes(changes):
    return sum(len(v) for v in changes.values())


def copier_module(source, destination):
    """Remplacer `destination` par une copie de `source`, hors IGNORES."""
    if os.path.isdir(destination):
        shutil.rmtree(destination)
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns(*IGNORES))


def lire_texte(chemin):
    """Les lignes d'un fichier texte, ou None pour un fichier binaire."""
    try:
        with open(chemin, encoding="utf-8") as fichier:
            return fichier.read().splitlines(keepends=True)
    except (UnicodeDecodeError, OSError):
        return None


def diff_unifie(original, porte, nom):
    """Le diff unifié de `original` à `porte`, chemins préfixés par `nom`."""
    avant, apres = empreinte(original), empreinte(porte)
    morceaux = []
    for relatif in sorted(set(avant) | set(apres)):
        if avant.get(relatif) == apres.get(relatif):
            continue
        ancien = lire_texte(os.path.join(original, relatif)) if relatif in avant else []
        nouveau = lire_texte(os.path.join(porte, relatif)) if relatif in apres else []
        etiquette = f"{nom}/{relatif}"
        if ancien is None or nouveau is None:
            morceaux.append(f"Binary file {etiquette} differs\n")
            continue
        morceaux.extend(
            difflib.unified_diff(
                ancien,
                nouveau,
                fromfile=f"a/{etiquette}" if relatif in avant else "/dev/null",
                tofile=f"b/{etiquette}" if relatif in apres else "/dev/null",
            )
        )
    return "".join(m if m.endswith("\n") else m + "\n" for m in morceaux)


# --------------------------------------------------------------------------- #
# Git
# --------------------------------------------------------------------------- #
def git(chemin, *arguments):
    return lancer(
        ["git", "-C", chemin, *arguments], capture_output=True, text=True, check=False
    )


def etat_git(chemin):
    """None si le module est dans un arbre git propre, sinon la raison.

    Un dossier qui n'existe pas encore (destination de `--copy-to`) n'a
    rien à perdre : seul compte que son parent soit dans un dépôt, celui
    où il va naître.

    Un chemin que le dépôt englobant IGNORE n'est pas suivi : `git status`
    ne le liste jamais, si bien qu'il paraîtrait propre alors que git n'en
    garde aucune copie. C'est le cas de `odoo<V>/addons/addons`, ignoré
    par le `.gitignore` d'ERPLibre.
    """
    existe = os.path.isdir(chemin)
    lieu = chemin if existe else os.path.dirname(chemin)
    if not os.path.isdir(lieu) or git(lieu, "rev-parse", "--show-toplevel").returncode:
        return t("not in a git repository")
    if not git(lieu, "check-ignore", "-q", "--", os.path.abspath(chemin)).returncode:
        return t("ignored by its git repository")
    if not existe:
        return None
    sortie = git(lieu, "status", "--porcelain", "--", ".").stdout.strip()
    if sortie:
        return t("uncommitted changes:") + " " + ", ".join(sortie.splitlines()[:5])
    return None


def raison_tete_detachee(chemin, racine):
    """None si HEAD du dépôt de `chemin` est une branche, sinon la raison.

    Un commit sur une HEAD détachée n'appartient à aucune branche : le
    `repo sync` suivant remet la révision du manifeste, et le commit ne
    se retrouve plus que par le reflog. La raison dit quelle branche créer.
    """
    lieu = chemin if os.path.isdir(chemin) else os.path.dirname(chemin)
    if not git(lieu, "symbolic-ref", "-q", "HEAD").returncode:
        return None
    depot = git(lieu, "rev-parse", "--show-toplevel").stdout.strip() or lieu
    relatif = os.path.relpath(depot, racine)
    if relatif.startswith(os.pardir):
        geste = f"git -C {shlex.quote(depot)} switch -c dev/<name>"
    else:
        geste = (
            ".venv.erplibre/bin/python script/git/manifest_repo.py branch"
            f" {shlex.quote(relatif)} dev/<name>"
        )
    return (
        f"{depot}: "
        + t("HEAD is detached, a commit would belong to no branch.")
        + " "
        + t("Create a branch first, from the ERPLibre root:")
        + f"\n  {geste}"
    )


def commiter(chemin_module, message):
    """Commiter ce qui a changé sous `chemin_module` ; rend le sha ou l'erreur.

    `git commit -- <chemin>` ne prend que ce chemin, même si l'index du
    dépôt porte autre chose.
    """
    with VERROU_GIT:
        ajout = git(chemin_module, "add", "-A", "--", ".")
        if ajout.returncode != 0:
            return None, ajout.stderr.strip()
        fait = git(chemin_module, "commit", "-m", message, "--", ".")
        if fait.returncode != 0:
            return None, (fait.stderr or fait.stdout).strip()
        sha = git(chemin_module, "rev-parse", "--short", "HEAD").stdout.strip()
        return sha, None


# --------------------------------------------------------------------------- #
# Portage
# --------------------------------------------------------------------------- #
def lancer_etape(nom_etape, commande, dossier_module, cwd, apres=None):
    """Lancer une commande et mesurer ce qu'elle change dans le module.

    L'outil tourne dans sa propre session : un Ctrl+C du terminal n'atteint
    que port_module.py, qui le tue (voir `arreter_processus`). `apres()`,
    joué quand l'outil a réussi, compte dans les changements de l'étape.
    """
    avant = empreinte(dossier_module)
    try:
        fini = lancer(
            commande,
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            start_new_session=True,
        )
        code, sortie, erreur = fini.returncode, fini.stdout or "", fini.stderr or ""
    except OSError as exc:
        code, sortie, erreur = 127, "", str(exc)
    if code == 0 and apres and not INTERRUPTION.is_set():
        apres()
    return {
        "step": nom_etape,
        "command": commande,
        "returncode": code,
        "stdout": sortie,
        "stderr": erreur,
        "changed": comparer(avant, empreinte(dossier_module)),
        "warnings": [],
        "errors": [],
        "status": "ok",
    }


def etape_migrateur(module, travail, options):
    """L'étape du migrateur OCA sur le dossier `travail` du module."""
    descripteur, journal = tempfile.mkstemp(prefix="port_module_", suffix=".log")
    os.close(descripteur)
    try:
        commande = commande_migrateur(
            options["migrator_python"],
            os.path.dirname(travail),
            module["name"],
            options["from"],
            options["to"],
            journal,
        )
        etape = lancer_etape(
            ETAPE_MIGRATEUR,
            commande,
            travail,
            options["migrator_dir"],
            apres=lambda: retirer_migrations(travail),
        )
        with open(journal, encoding="utf-8", errors="replace") as fichier:
            texte = fichier.read()
    finally:
        os.unlink(journal)
    # Le migrateur cite les fichiers par leur chemin RÉSOLU ; le rapport les
    # cite depuis le nom du module, qu'il ait travaillé en place, sur une
    # copie temporaire ou dans la destination de --copy-to.
    remplacer = (os.path.realpath(travail), module["name"])
    etape["warnings"], etape["errors"] = lire_journal(texte, remplacer)
    if etape["returncode"] != 0:
        etape["status"] = "failed"
    return etape


def etape_upgrade_code(module, travail, options, script):
    """Un script d'upgrade_code sur le dossier `travail` du module.

    upgrade_code sort en 1 quand il a réécrit un fichier, et une exception
    non rattrapée sort aussi en 1 : seule la trace sur stderr les sépare.

    upgrade_code découpe `--addons-path` sur les virgules : un dossier
    d'addons qui en porte une deviendrait deux chemins absents, et l'étape
    passerait sans rien réécrire. Il reçoit alors un dossier temporaire où
    un lien symbolique au nom du module mène au dossier `travail`.
    """
    dossier_addons = os.path.dirname(travail)
    lien = None
    if "," in dossier_addons:
        lien = tempfile.mkdtemp(prefix="port_module_")
        os.symlink(travail, os.path.join(lien, module["name"]))
        dossier_addons = lien
    try:
        commande = commande_upgrade_code(
            options["root"],
            options["odoo18_python"],
            dossier_addons,
            module["name"],
            script,
        )
        etape = lancer_etape(f"{ETAPE_UPGRADE_CODE} {script}", commande, travail, None)
    finally:
        if lien:
            shutil.rmtree(lien, ignore_errors=True)
    if etape["returncode"] not in (0, 1) or "Traceback" in etape["stderr"]:
        etape["status"] = "failed"
    return etape


def etapes_du_module(options):
    """Les étapes à jouer, en `[(nom, fonction(module, travail, options))]`."""
    etapes = [(ETAPE_MIGRATEUR, etape_migrateur)]
    for script in options.get("upgrade_code_scripts", []):
        etapes.append(
            (
                f"{ETAPE_UPGRADE_CODE} {script}",
                lambda m, w, o, s=script: etape_upgrade_code(m, w, o, s),
            )
        )
    return etapes


def message_commit(nom, etape, cible):
    if etape == ETAPE_MIGRATEUR:
        return f"[MIG] {nom}: Migration to {cible}"
    return f"[MIG] {nom}: {etape}"


def preparer_travail(module, options, temporaire):
    """Le dossier où porter le module, et l'étape de copie s'il y en a une."""
    if options["dry_run"]:
        travail = os.path.join(temporaire, module["name"])
        copier_module(module["path"], travail)
        return travail, None
    if not options.get("copy_to"):
        return module["path"], None
    travail = os.path.join(options["copy_to"], module["name"])
    # Copier un module sur lui-même commencerait par l'effacer.
    if os.path.realpath(travail) == os.path.realpath(module["path"]):
        return module["path"], None
    avant = empreinte(travail) if os.path.isdir(travail) else {}
    copier_module(module["path"], travail)
    etape = {
        "step": ETAPE_COPIE,
        "command": ["copy", module["path"], travail],
        "returncode": 0,
        "changed": comparer(avant, empreinte(travail)),
        "warnings": [],
        "errors": [],
        "status": "ok",
    }
    return travail, etape


def porter_module(module, options):
    """Porter un module ; rend son rapport.

    Une étape qui échoue arrête le module : la suivante travaillerait sur
    un résultat incomplet. Les autres modules continuent.

    Avec `--commit`, la copie de `--copy-to` n'a pas de commit à elle :
    elle entre dans le premier commit d'étape, ou dans un commit d'étape
    vide de changements propres, pour ne jamais rester hors de l'historique.

    Après un Ctrl+C (INTERRUPTION), le module s'arrête à la fin de l'étape
    en cours, que l'arrêt a tuée, et cette étape n'est pas commitée : le
    statut `interrupted` le dit. Les étapes finies avant l'arrêt gardent
    leur commit. Un module qui n'avait pas commencé reste intact,
    au statut `not_started`.
    """
    rapport = {
        "name": module["name"],
        "path": module["path"],
        "target_path": module["path"],
        "steps": [],
        "status": "ok",
    }
    if INTERRUPTION.is_set():
        rapport["status"] = "not_started"
        return rapport
    temporaire = tempfile.mkdtemp(prefix="port_module_") if options["dry_run"] else None
    try:
        travail, copie = preparer_travail(module, options, temporaire)
        en_attente = bool(copie and nb_changes(copie["changed"]))
        if copie:
            rapport["target_path"] = travail
            rapport["steps"].append(copie)
        for nom_etape, fonction in etapes_du_module(options):
            etape = fonction(module, travail, options)
            rapport["steps"].append(etape)
            if INTERRUPTION.is_set():
                etape["status"] = rapport["status"] = "interrupted"
                break
            if etape["status"] != "ok":
                rapport["status"] = "failed"
                break
            if options["commit"] and (en_attente or nb_changes(etape["changed"])):
                en_attente = False
                sha, erreur = commiter(
                    travail, message_commit(module["name"], nom_etape, options["to"])
                )
                etape["commit"] = sha
                if erreur:
                    etape["status"] = "failed"
                    etape["stderr"] = erreur
                    rapport["status"] = "failed"
                    break
        if options["dry_run"] and rapport["status"] != "interrupted":
            rapport["diff"] = diff_unifie(module["path"], travail, module["name"])
    finally:
        if temporaire:
            shutil.rmtree(temporaire, ignore_errors=True)
    return rapport


def porter(modules, options, annoncer=None):
    """Porter tous les modules, `options["jobs"]` à la fois.

    `annoncer(rapport_module)` est appelé à la fin de chaque module, dans
    l'ordre où ils finissent. Le rapport rendu suit l'ordre des modules ;
    les résultats sont rangés par chemin, propre à chaque module.

    Un KeyboardInterrupt n'atteint que ce thread, dans `as_completed`. Il
    pose INTERRUPTION, tue les outils en cours, retire de la file les
    modules qui n'ont pas commencé, puis attend que les modules en cours
    constatent l'arrêt : le rapport rendu dit ce qui a été interrompu.
    """
    INTERRUPTION.clear()
    entrees = [{"name": nom, "path": chemin} for nom, chemin in modules]
    resultats = {}

    def noter(futur, entree):
        if futur.cancelled():
            resultat = {**entree, "steps": [], "status": "not_started"}
        else:
            try:
                resultat = futur.result()
            except Exception as exc:  # un module qui casse n'arrête pas les autres
                resultat = {**entree, "steps": [], "status": "failed"}
                resultat["exception"] = repr(exc)
        resultats[entree["path"]] = resultat
        if annoncer:
            with VERROU_SORTIE:
                annoncer(resultat)

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, options["jobs"]))
    futurs = {pool.submit(porter_module, e, options): e for e in entrees}
    try:
        for futur in concurrent.futures.as_completed(futurs):
            noter(futur, futurs[futur])
    except KeyboardInterrupt:
        arreter_processus()
        pool.shutdown(wait=True, cancel_futures=True)
        for futur, entree in futurs.items():
            if entree["path"] not in resultats:
                noter(futur, entree)
    finally:
        pool.shutdown(wait=True)
    rapport = assembler(options, [resultats[e["path"]] for e in entrees])
    rapport["stopped"] = INTERRUPTION.is_set()
    return rapport


def assembler(options, rapports):
    """Le rapport complet : options, modules, et totaux."""
    return {
        "from": options["from"],
        "to": options["to"],
        "dry_run": options["dry_run"],
        "commit": options["commit"],
        "copy_to": options.get("copy_to"),
        "upgrade_code_scripts": options.get("upgrade_code_scripts", []),
        "upgrade_code_skipped": options.get("upgrade_code_note"),
        "modules": rapports,
        "warnings": [
            {"module": r["name"], "message": m}
            for r in rapports
            for e in r["steps"]
            for m in e.get("warnings", [])
        ],
        "errors": [
            {"module": r["name"], "message": m}
            for r in rapports
            for e in r["steps"]
            for m in e.get("errors", [])
        ],
        "failed": [r["name"] for r in rapports if r["status"] == "failed"],
        "interrupted": [r["name"] for r in rapports if r["status"] == "interrupted"],
        "not_started": [r["name"] for r in rapports if r["status"] == "not_started"],
        "stopped": False,
    }


# --------------------------------------------------------------------------- #
# Affichage
# --------------------------------------------------------------------------- #
def ligne_module(rapport):
    """« ✅ nom  odoo_module_migrate 3, upgrade_code … 1 » : une ligne."""
    icone = {"ok": "✅", "failed": "❌"}.get(rapport["status"], "🛑")
    parties = [
        f"{e['step']} {nb_changes(e['changed'])}"
        for e in rapport["steps"]
        if "changed" in e
    ]
    return (f"{icone} {rapport['name']}  " + ", ".join(parties)).rstrip()


def queue(texte, lignes=15):
    """Les dernières lignes d'une sortie : le début d'une trace est du bruit."""
    return "\n".join((texte or "").strip().splitlines()[-lignes:])


def rendu_etape(etape):
    icone = {"ok": "✅", "failed": "❌"}.get(etape["status"], "🛑")
    lignes = [f"   {icone} {etape['step']}"]
    for genre in ("added", "removed", "modified"):
        for relatif in etape["changed"][genre]:
            signe = {"added": "+", "removed": "-", "modified": "~"}[genre]
            lignes.append(f"      {signe} {relatif}")
    if etape.get("commit"):
        lignes.append(f"      {t('commit')} {etape['commit']}")
    if etape["status"] != "ok":
        lignes.append(f"      $ {shlex.join(etape['command'])}")
        for ligne in queue(etape.get("stderr") or etape.get("stdout")).splitlines():
            lignes.append(f"      | {ligne}")
    return lignes


def rendu_texte(rapport):
    """Le rapport en clair : diff à blanc, étapes, puis ce qui reste à faire."""
    lignes = []
    for module in rapport["modules"]:
        if module.get("diff"):
            lignes.append(module["diff"].rstrip("\n"))
    titre = t("Module port") + f" {rapport['from']} → {rapport['to']}"
    if rapport["dry_run"]:
        titre += f"  ({t('dry run: nothing was written')})"
    lignes += ["", f"📦 {titre}"]
    if rapport["upgrade_code_skipped"]:
        lignes.append(f"ℹ️  {rapport['upgrade_code_skipped']}")
    for module in rapport["modules"]:
        lignes.append(ligne_module(module))
        if module.get("exception"):
            lignes.append(f"   | {module['exception']}")
        for etape in module["steps"]:
            lignes.extend(rendu_etape(etape))
    for cle, icone, libelle in (
        ("warnings", "⚠️", t("Warnings: to check by hand")),
        ("errors", "❌", t("Errors: to fix by hand")),
    ):
        if rapport[cle]:
            lignes += ["", f"{icone}  {libelle} ({len(rapport[cle])})"]
            lignes += [f"   [{x['module']}] {x['message']}" for x in rapport[cle]]
    lignes.append("")
    if rapport["failed"]:
        lignes.append(f"❌ {t('Failed modules:')} {', '.join(rapport['failed'])}")
    if rapport["interrupted"]:
        lignes.append(
            f"🛑 {t('Interrupted, the stopped step is not committed, review it with git diff:')}"
            f" {', '.join(rapport['interrupted'])}"
        )
    if rapport["not_started"]:
        lignes.append(
            f"🛑 {t('Not ported, the stop came before their turn:')}"
            f" {', '.join(rapport['not_started'])}"
        )
    if rapport["stopped"] and not (rapport["interrupted"] or rapport["not_started"]):
        lignes.append(f"🛑 {t('Interrupted after the last module.')}")
    if not (
        rapport["failed"]
        or rapport["interrupted"]
        or rapport["not_started"]
        or rapport["stopped"]
    ):
        lignes.append(
            f"✅ {len(rapport['modules'])} {t('module(s) ported')}"
            f" · {len(rapport['warnings'])} {t('warning(s)')}"
            f" · {len(rapport['errors'])} {t('error(s)')}"
        )
    return lignes


EXEMPLE = (
    ".venv.erplibre/bin/python script/migration/port_module.py"
    " --from 16.0 --to 18.0 --dry-run odoo18.0/addons/<repository>"
)


def usage_sans_terminal():
    """Le message quand rien n'est donné et qu'aucun écran ne s'ouvre."""
    return "\n".join(
        [
            t("port_module.py needs the versions and the paths to port."),
            t("Example:"),
            f"  {EXEMPLE}",
            t("Without argument in a terminal, a form asks for them."),
            t("Full help: port_module.py --help"),
        ]
    )


# --------------------------------------------------------------------------- #
# Formulaire : logique pure, l'écran est dans port_module_tui.py
# --------------------------------------------------------------------------- #
def depots_addons(racine):
    """{version: [chemins relatifs des dépôts de odoo<V>/addons/]}."""
    resultat = {}
    for version in VERSIONS_SOURCE + VERSIONS_CIBLE:
        dossier = os.path.join(racine, f"odoo{version}", "addons")
        if version in resultat or not os.path.isdir(dossier):
            continue
        resultat[version] = [
            os.path.join(f"odoo{version}", "addons", nom)
            for nom in sorted(os.listdir(dossier))
            if os.path.isdir(os.path.join(dossier, nom))
        ]
    return resultat


def contexte_formulaire(racine):
    """Ce que l'écran affiche, en données pures : aucune lecture depuis l'écran."""
    return {
        "root": racine,
        "sources": list(VERSIONS_SOURCE),
        "targets": list(VERSIONS_CIBLE),
        "repositories": depots_addons(racine),
        "jobs": min(4, os.cpu_count() or 1),
    }


def erreurs_formulaire(valeurs):
    """Ce qui empêche de lancer, en phrases ; liste vide si tout va."""
    erreurs = []
    source, cible = valeurs.get("from"), valeurs.get("to")
    if not cible:
        erreurs.append(t("Choose a target version."))
    elif source and majeure(source) >= majeure(cible):
        erreurs.append(t("The target version must follow the source version."))
    if not valeurs.get("paths"):
        erreurs.append(t("Choose at least one path."))
    jobs = str(valeurs.get("jobs", "1")).strip()
    if not jobs.isdigit() or int(jobs) < 1:
        erreurs.append(t("Jobs must be a whole number of at least 1."))
    if valeurs.get("dry_run") and valeurs.get("commit"):
        erreurs.append(t("A dry run writes nothing: it cannot commit."))
    return erreurs


def argv_depuis_formulaire(valeurs):
    """Les arguments de ligne de commande équivalents au formulaire."""
    argv = []
    if valeurs.get("from"):
        argv += ["--from", valeurs["from"]]
    argv += ["--to", valeurs["to"]]
    modules = [m.strip() for m in (valeurs.get("modules") or "").split(",")]
    if any(modules):
        argv += ["--modules", ",".join(m for m in modules if m)]
    if valeurs.get("dry_run"):
        argv.append("--dry-run")
    if valeurs.get("commit"):
        argv.append("--commit")
    argv += ["--jobs", str(valeurs.get("jobs", 1)).strip()]
    return argv + list(valeurs["paths"])


def ouvrir_formulaire(racine):
    """Ouvrir l'écran ; rend l'argv choisi, ou None si l'on annule."""
    from script.todo import textual_setup

    if not textual_setup.ensure():
        return None
    from script.migration.port_module_tui import run_tui

    valeurs = run_tui(contexte_formulaire(racine))
    if valeurs is None:
        return None
    argv = argv_depuis_formulaire(valeurs)
    print(f"$ {os.path.relpath(__file__, racine)} {shlex.join(argv)}")
    return argv


# --------------------------------------------------------------------------- #
# Ligne de commande
# --------------------------------------------------------------------------- #
def parser():
    analyseur = argparse.ArgumentParser(
        description=(
            "Port the code of Odoo modules to a target version: OCA"
            " odoo-module-migrator, then Odoo 18 upgrade_code when the"
            " target is 18.0 or above. Nothing is committed unless --commit."
        ),
        epilog="Example: " + EXEMPLE,
    )
    analyseur.add_argument(
        "paths", nargs="*", help="module directories or addons directories"
    )
    analyseur.add_argument(
        "--from",
        dest="source",
        help="source version, e.g. 16.0 (default: read from the manifests)",
    )
    analyseur.add_argument("--to", dest="cible", help="target version, e.g. 18.0")
    analyseur.add_argument("--modules", help="only these modules, comma separated")
    analyseur.add_argument(
        "--dry-run",
        action="store_true",
        help="port a temporary copy and print the diff; write nothing",
    )
    analyseur.add_argument(
        "--commit",
        action="store_true",
        help="commit each step that changed a module, in its repository",
    )
    analyseur.add_argument(
        "--copy-to",
        help="copy each module into this addons directory, then port the copy",
    )
    analyseur.add_argument(
        "--force",
        action="store_true",
        help="port even when the module's git tree is dirty or absent",
    )
    analyseur.add_argument("--jobs", type=int, default=1, help="modules in parallel")
    analyseur.add_argument("--json", action="store_true", help="machine output")
    analyseur.add_argument(
        "--migrator-python",
        help="python of the OCA migrator (default: its .venv in the clone)",
    )
    return analyseur


def refuser(messages):
    for message in messages:
        print(f"❌ {message}", file=sys.stderr)
    return 2


def resoudre_versions(arguments, modules):
    """`(source, cible, erreurs)` à partir des arguments et des manifestes."""
    erreurs = []
    source = arguments.source
    if source is None:
        source, erreurs = detecter_source(modules)
    if arguments.cible is None:
        erreurs.append(t("--to is required."))
    for version in (source, arguments.cible):
        if version is not None and majeure(version) is None:
            erreurs.append(
                t("Not an Odoo version (expected e.g. 16.0):") + f" {version}"
            )
    if not erreurs and majeure(source) >= majeure(arguments.cible):
        erreurs.append(t("The target version must follow the source version."))
    return source, arguments.cible, erreurs


def verifier_arbres(modules, arguments, racine=RACINE):
    """Les refus liés à git, avant toute écriture.

    Avec `--commit`, le dépôt de chaque module doit aussi être sur une
    branche ; une HEAD détachée est dite une fois par dépôt.
    """
    if arguments.dry_run:
        return []
    erreurs = []
    conseil = False
    for nom, chemin in modules:
        cible = (
            os.path.join(os.path.abspath(arguments.copy_to), nom)
            if arguments.copy_to
            else chemin
        )
        raison = etat_git(cible)
        if not raison:
            if arguments.commit:
                detachee = raison_tete_detachee(cible, racine)
                if detachee and detachee not in erreurs:
                    erreurs.append(detachee)
            continue
        if arguments.commit:
            # --force n'y peut rien : le commit d'une étape emporterait ce
            # qui traînait déjà dans le module.
            erreurs.append(
                f"{cible}: {raison} ({t('--commit needs a clean git tree')})"
            )
        elif not arguments.force:
            erreurs.append(f"{cible}: {raison}")
            conseil = True
    if conseil:
        erreurs.append(
            t("Commit or stash first: a port must be reviewable with git diff.")
            + " "
            + t("--force skips this check.")
        )
    return erreurs


def chemins_hors_shell(modules, arguments):
    """Les modules à `__openerp__.py` dont le chemin de travail casse le shell.

    Le migrateur renomme `__openerp__.py` en `__manifest__.py` par un `mv`
    passé au shell sans guillemets (voir `sur_pour_le_shell`). Ce renommage
    se refuse avant toute écriture ; un module à `__manifest__.py` passe,
    quel que soit son chemin.
    """
    erreurs = []
    for nom, chemin in modules:
        if not os.path.isfile(os.path.join(chemin, "__openerp__.py")):
            continue
        if arguments.dry_run:
            travail = os.path.join(tempfile.gettempdir(), "port_module_", nom)
        elif arguments.copy_to:
            travail = os.path.join(os.path.abspath(arguments.copy_to), nom)
        else:
            travail = chemin
        if not sur_pour_le_shell(travail):
            erreurs.append(
                t("The migrator renames __openerp__.py through the shell, and")
                + " "
                + t("this path would break the command:")
                + f" {travail}. "
                + t("Rename it to __manifest__.py first.")
            )
    return erreurs


def preparer_upgrade_code(options, racine):
    """Les scripts d'upgrade_code à jouer, ou la raison de s'en passer."""
    options["upgrade_code_scripts"] = []
    options["upgrade_code_note"] = None
    if not upgrade_code_concerne(options["from"], options["to"]):
        return
    python = trouver_python_odoo18(racine)
    if not os.path.isfile(os.path.join(racine, UPGRADE_CODE)) or not python:
        options["upgrade_code_note"] = (
            t("Odoo 18 is not installed: upgrade_code is skipped.")
            + " "
            + t("From the ERPLibre root, run:")
            + " make install_odoo_18"
        )
        return
    options["odoo18_python"] = python
    options["upgrade_code_scripts"] = scripts_upgrade_code(
        racine, options["from"], options["to"]
    )


def construire_options(arguments, modules, racine):
    """Toutes les vérifications, puis les options du portage.

    Rend `(options, erreurs)` ; aucune écriture n'a lieu ici.
    """
    erreurs = [
        t("Two modules carry the same name:") + f" {nom} ({', '.join(chemins)})"
        for nom, chemins in doublons(modules).items()
    ]
    if arguments.dry_run and arguments.commit:
        erreurs.append(t("A dry run writes nothing: it cannot commit."))
    source, cible, erreurs_versions = resoudre_versions(arguments, modules)
    erreurs += erreurs_versions
    # Le migrateur se lance depuis son clone (cwd) : un chemin relatif à
    # l'appelant y désignerait un autre fichier, ou aucun.
    python_migrateur = (
        os.path.abspath(arguments.migrator_python)
        if arguments.migrator_python
        else None
    )
    python, dossier, erreur = trouver_migrateur(racine, python_migrateur)
    if erreur:
        erreurs.append(erreur)
    if arguments.jobs < 1:
        erreurs.append(t("Jobs must be a whole number of at least 1."))
    erreurs += chemins_hors_shell(modules, arguments)
    if erreurs:
        return None, erreurs
    erreurs = verifier_arbres(modules, arguments, racine)
    if erreurs:
        return None, erreurs
    options = {
        "root": racine,
        "from": source,
        "to": cible,
        "dry_run": arguments.dry_run,
        "commit": arguments.commit,
        "copy_to": os.path.abspath(arguments.copy_to) if arguments.copy_to else None,
        "jobs": arguments.jobs,
        "migrator_python": python,
        "migrator_dir": dossier,
    }
    preparer_upgrade_code(options, racine)
    return options, []


def main(argv=None, racine=RACINE):
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            print(usage_sans_terminal(), file=sys.stderr)
            return 2
        argv = ouvrir_formulaire(racine)
        if argv is None:
            return 2
    arguments = parser().parse_args(argv)
    if not arguments.paths:
        return refuser([t("Give at least one module or addons path.")])
    filtre = [m.strip() for m in (arguments.modules or "").split(",") if m.strip()]
    modules, erreurs = developper_chemins(arguments.paths, filtre)
    if erreurs or not modules:
        return refuser(erreurs or [t("No module to port.")])
    options, erreurs = construire_options(arguments, modules, racine)
    if erreurs:
        return refuser(erreurs)
    annoncer = None if arguments.json else (lambda r: print(ligne_module(r)))
    rapport = porter(modules, options, annoncer)
    if arguments.json:
        print(json.dumps(rapport, indent=2, ensure_ascii=False))
    else:
        print("\n".join(rendu_texte(rapport)))
    if rapport["stopped"]:
        return CODE_INTERRUPTION
    return 1 if rapport["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
