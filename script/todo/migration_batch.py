#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Un lot de migrations : plusieurs bases, chacune dans sa session tmux.

Préparer : `make_row` décrit une sauvegarde (nom de base déduit, version
source, cibles possibles, cible par défaut, écrasement), `check_rows` dit ce
qui bloque le départ et ce qui mérite un avertissement, `resources` et
`estimate` comparent ce que la machine offre à ce que le lot demande,
`plan` répartit les bases entre le checkout principal et des checkouts de
travail.

Lancer : `new_entry` puis `launch` démarre une session tmux dans le checkout
principal. La session exécute la sous-commande `run` de ce fichier, qui crée
le checkout de travail puis remplace son processus par
`./todo.sh migration` dans ce checkout : toute la sortie, création comprise,
reste lisible dans la session.

Suivre : l'état du lot vit dans `private/migration/batch.json` du checkout
principal, une entrée par session ; `status` combine l'état de la session,
l'invite en attente (auto_ask) et l'étape lue dans la progression du
checkout de la migration ; `timing` en tire la durée, du départ de la
session à la mort de son panneau. Les fichiers propres à une session (drapeau
d'auto-réponse, invite en attente, journal) sont rangés sous
`private/migration/batch/`.
"""

import argparse
import contextlib
import datetime
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
)

from script.git import worktree_checkout  # noqa: E402
from script.todo import (  # noqa: E402
    auto_ask,
    migration_state,
    migration_status,
    tmux_session,
)
from script.todo.migration_problems import (  # noqa: E402
    ATTEMPT_MARK,
    RESUME_MARK,
)
from script.todo.todo_upgrade import (  # noqa: E402
    TodoUpgrade,
    database_name_from_file,
    default_target_index,
    erplibre_default_version,
    get_odoo_version,
    migration_file_problem,
    names_written_by_migration,
)

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


BATCH_FILE = os.path.join(migration_state.STATE_DIR, "batch.json")
BATCH_LOCK = os.path.join(migration_state.STATE_DIR, "batch.lock")
# Sérialise la création des checkouts de travail : les sessions d'un lot
# partent ensemble, et chaque création écrit dans le même dépôt principal
# (`git worktree add`, `repo init`).
CREATE_LOCK = os.path.join(migration_state.STATE_DIR, "batch_create.lock")
SESSION_DIR = os.path.join(migration_state.STATE_DIR, "batch")
PYTHON_BIN = os.path.join(".venv.erplibre", "bin", "python3")
SCRIPT = os.path.join("script", "todo", "migration_batch.py")
ENV_AUTO_FILE = "ERPLIBRE_AUTO_FILE"
ENV_PROMPT_FILE = "ERPLIBRE_PROMPT_FILE"

# Estimations, pas des mesures : elles servent à avertir, jamais à bloquer.
# Mémoire d'une migration : un Odoo et son PostgreSQL qui travaillent.
RAM_PER_MIGRATION = int(1.5 * 1024**3)
# Disque d'une migration : la sauvegarde décompressée, puis une base et un
# filestore par palier, proportionnels à la taille du zip.
DISK_FACTOR = 8

# Les états que rend `status`.
STATUS_RUNNING = "running"
STATUS_WAITING = "waiting"
STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUS_GONE = "gone"
FINISHED = (STATUS_DONE, STATUS_FAILED, STATUS_GONE)

DATABASE_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
# Le suffixe « _NN » d'un nom de checkout déjà pris doit tenir dans NAME_RE.
WORKTREE_NAME_MAX = 37


class BatchError(Exception):
    """Une demande que le lot refuse ; args[0] dit pourquoi."""


# --- Préparer ---------------------------------------------------------------


def source_version(chemin):
    """La version d'Odoo de la sauvegarde (« 12.0 »), lue dans son
    manifest.json, ou None quand le zip n'en porte pas."""
    try:
        with zipfile.ZipFile(chemin, "r") as zip_ref:
            with zip_ref.open("manifest.json") as fichier:
                version = json.load(fichier).get("version")
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None
    try:
        float(version)
    except (TypeError, ValueError):
        return None
    return version


def catalogue_versions():
    """Les versions d'Odoo du catalogue, « 18.0 », en ordre croissant."""
    lst_version, _installed, _actuelle = get_odoo_version()
    return sorted(
        {str(v.get("odoo_version")) for v in lst_version},
        key=float,
    )


def default_target(targets, source):
    """La cible proposée : celle de default_target_index, plafonnée à la
    version par défaut d'ERPLibre ; None sans cible possible."""
    index = default_target_index(
        targets, source, plafond=erplibre_default_version()
    )
    return targets[index - 1] if index else None


def overwritten(database, source, target, existing=None):
    """Les bases existantes que la migration de database écraserait."""
    if not source or not target:
        return []
    existing = existing or TodoUpgrade.existing_databases
    return existing(
        names_written_by_migration(
            database, int(float(source)), int(float(target))
        )
    )


def make_row(path, versions=None, existing=None):
    """Une ligne du tableau de préparation pour la sauvegarde path.

    Rend {file, database, source, targets, target, auto, production,
    overwrite, problem}. `production` : migrer sans neutraliser. `file` est absolu : la migration tourne dans un autre
    checkout. `overwrite` liste les bases existantes que la migration
    réécrirait (vide : aucune). `versions` et `existing` remplacent le
    catalogue et l'interrogation du serveur PostgreSQL.
    """
    chemin = os.path.abspath(path) if path else path
    probleme = migration_file_problem(chemin)
    source = None if probleme else source_version(chemin)
    if not probleme and source is None:
        probleme = f"{t('No Odoo version found in manifest.json of')} {chemin}"
    targets = []
    if source:
        versions = versions if versions is not None else catalogue_versions()
        targets = [v for v in versions if float(v) > float(source)]
    row = {
        "file": chemin,
        "database": database_name_from_file(chemin),
        "source": source,
        "targets": targets,
        "target": default_target(targets, source) if targets else None,
        "auto": False,
        "production": False,
        "overwrite": [],
        "problem": probleme,
    }
    refresh_row(row, existing=existing)
    return row


def refresh_row(row, existing=None):
    """Recalcule `overwrite` après une modification du nom ou de la cible.
    Rend row."""
    row["overwrite"] = (
        overwritten(row["database"], row["source"], row["target"], existing)
        if not row.get("problem") and DATABASE_RE.match(row["database"] or "")
        else []
    )
    return row


def check_rows(rows, active=()):
    """(erreurs, avertissements) du lot, deux listes de phrases.

    Bloque le départ : un fichier inutilisable, un nom de base invalide, une
    cible absente ou hors des cibles possibles, deux lignes du lot sur la
    même base, une base déjà migrée par une session du tableau (`active`,
    noms de bases). Avertit seulement : une base existante écrasée.
    """
    erreurs = []
    avertissements = []
    if not rows:
        erreurs.append(t("No database to migrate."))
    vus = {}
    for row in rows:
        nom = row.get("database") or ""
        fichier = os.path.basename(row.get("file") or "?")
        if row.get("problem"):
            erreurs.append(row["problem"])
            continue
        if not DATABASE_RE.match(nom):
            erreurs.append(
                f"{t('Invalid database name')} '{nom}' ({fichier}) :"
                f" {t('lowercase letters, digits and _ only')}"
            )
        if not row.get("target") or row["target"] not in row.get(
            "targets", []
        ):
            erreurs.append(f"{t('No target version for')} {fichier}")
        if nom in vus:
            erreurs.append(
                f"{t('Same database name twice in the batch:')} {nom}"
                f" ({vus[nom]}, {fichier})"
            )
        else:
            vus[nom] = fichier
        if nom in active:
            erreurs.append(
                f"{t('A migration of this database is already in the dashboard:')}"
                f" {nom}"
            )
        if row.get("overwrite"):
            # La sauvegarde et la base nommées d'abord : sur un lot, la
            # liste seule ne disait pas à quelle ligne elle appartenait.
            avertissements.append(
                f"{fichier} → {nom} : {t('Will overwrite existing databases:')}"
                f" {len(row['overwrite'])} ({', '.join(row['overwrite'])})"
            )
    return erreurs, avertissements


def _meminfo(chemin="/proc/meminfo"):
    """{clé: octets} de /proc/meminfo ; {} quand il est illisible."""
    dct = {}
    try:
        with open(chemin, encoding="utf-8") as fichier:
            for ligne in fichier:
                cle, _sep, reste = ligne.partition(":")
                morceaux = reste.split()
                if morceaux and morceaux[0].isdigit():
                    facteur = 1024 if morceaux[1:2] == ["kB"] else 1
                    dct[cle] = int(morceaux[0]) * facteur
    except OSError:
        pass
    return dct


def resources(principal=None):
    """{mem_available, mem_total, cpus, load1, disk_free} de la machine.

    Mémoire en octets (None hors Linux), disque libre en octets là où
    vivent les bases : `private/postgresql` du principal (le cluster de
    migration), sinon la racine du principal.
    """
    principal = worktree_checkout.main_root(principal or ".")
    mem = _meminfo()
    try:
        load1 = os.getloadavg()[0]
    except OSError:
        load1 = None
    chemin = os.path.join(principal, "private", "postgresql")
    if not os.path.isdir(chemin):
        chemin = principal
    try:
        disk_free = shutil.disk_usage(chemin).free
    except OSError:
        disk_free = None
    return {
        "mem_available": mem.get("MemAvailable"),
        "mem_total": mem.get("MemTotal"),
        "cpus": os.cpu_count() or 1,
        "load1": load1,
        "disk_free": disk_free,
    }


def human_size(octets):
    """Octets en unités binaires (« 1.5 GiB »), une décimale."""
    if octets is None:
        return "?"
    valeur = float(octets)
    for unite in ("B", "KiB", "MiB", "GiB"):
        if valeur < 1024:
            return f"{valeur:.1f} {unite}"
        valeur /= 1024
    return f"{valeur:.1f} TiB"


def estimate(rows, res=None):
    """{ram_needed, disk_needed, warnings} du lot rows, toutes ses
    migrations parallèles. res : le résultat de `resources`, relu sinon.
    Les avertissements ne bloquent rien."""
    res = res if res is not None else resources()
    nombre = len(rows)
    ram = nombre * RAM_PER_MIGRATION
    disque = 0
    for row in rows:
        try:
            disque += os.path.getsize(row["file"]) * DISK_FACTOR
        except (OSError, TypeError):
            pass
    avertissements = []
    if res.get("mem_available") is not None and ram > res["mem_available"]:
        avertissements.append(
            f"{t('Estimated memory need exceeds available memory:')}"
            f" {human_size(ram)} > {human_size(res['mem_available'])}"
        )
    if res.get("disk_free") is not None and disque > res["disk_free"]:
        avertissements.append(
            f"{t('Estimated disk need exceeds free disk space:')}"
            f" {human_size(disque)} > {human_size(res['disk_free'])}"
        )
    if res.get("cpus") and nombre > res["cpus"]:
        avertissements.append(
            f"{t('More migrations than CPU cores:')} {nombre} > {res['cpus']}"
        )
    return {
        "ram_needed": ram,
        "disk_needed": disque,
        "warnings": avertissements,
    }


def first_here_allowed(principal=None):
    """Vrai quand le checkout principal peut prendre la première migration :
    aucun verrou de migration pris, aucune progression en cours."""
    principal = worktree_checkout.main_root(principal or ".")
    if worktree_checkout.is_busy(principal):
        return False
    return not migration_status.read(
        migration_state.progression_path(principal)
    )


def worktree_base_name(database):
    """Le nom de checkout de travail que suggère database (NAME_RE)."""
    nom = re.sub(r"[^a-z0-9_-]+", "_", (database or "").lower()).strip("_-")
    nom = nom[:WORKTREE_NAME_MAX].rstrip("_-")
    if not nom:
        return "migration"
    if not re.match(r"[a-z0-9]", nom):
        nom = "m" + nom
    return nom


def free_worktree_name(database, taken=(), principal=None, reglages=None):
    """Le premier nom libre parmi base, base_2, base_3… : ni dans taken, ni
    un checkout de travail existant, ni un chemin déjà occupé."""
    principal = worktree_checkout.main_root(principal or ".")
    reglages = reglages or worktree_checkout.prefs()
    try:
        pris = {w["name"] for w in worktree_checkout.list_worktrees(principal)}
    except (OSError, subprocess.SubprocessError):
        pris = set()
    pris |= set(taken)
    base = worktree_base_name(database)
    numero = 1
    while True:
        nom = base if numero == 1 else f"{base}_{numero}"
        chemin = worktree_checkout.path_for(nom, principal, reglages)
        if nom not in pris and not os.path.lexists(chemin):
            return nom
        numero += 1


def plan(rows, first_here=False, principal=None):
    """[{database, session, cwd, worktree_name}] : où tourne chaque ligne.

    cwd vaut la racine du principal pour la première ligne quand
    first_here, sinon None (checkout de travail à créer, sous
    worktree_name). Le nom n'est qu'une proposition : `run` le revérifie
    au moment de créer, d'autres sessions ayant pu le prendre entre-temps.
    """
    principal = worktree_checkout.main_root(principal or ".")
    lst = []
    pris = []
    for i, row in enumerate(rows):
        ici = first_here and i == 0
        nom = (
            None
            if ici
            else free_worktree_name(row["database"], pris, principal)
        )
        if nom:
            pris.append(nom)
        lst.append(
            {
                "database": row["database"],
                "session": tmux_session.session_name(row["database"]),
                "cwd": principal if ici else None,
                "worktree_name": nom,
            }
        )
    return lst


# --- État du lot ------------------------------------------------------------


def _path(principal, relatif):
    return os.path.join(worktree_checkout.main_root(principal or "."), relatif)


@contextlib.contextmanager
def _locked(principal=None, relatif=BATCH_LOCK):
    """Verrou exclusif (flock) autour d'une lecture-modification-écriture."""
    chemin = _path(principal, relatif)
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "a+") as fichier:
        fcntl.flock(fichier.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fichier.fileno(), fcntl.LOCK_UN)


def load(principal=None):
    """Les entrées du lot ; [] quand batch.json est absent ou illisible."""
    try:
        with open(_path(principal, BATCH_FILE), encoding="utf-8") as fichier:
            donnees = json.load(fichier)
    except (OSError, ValueError):
        return []
    return donnees if isinstance(donnees, list) else []


def save(entries, principal=None):
    """Écrit batch.json d'un coup (fichier temporaire puis replace) : un
    lecteur ne voit jamais un fichier à moitié écrit."""
    chemin = _path(principal, BATCH_FILE)
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    temporaire = f"{chemin}.tmp{os.getpid()}"
    with open(temporaire, "w", encoding="utf-8") as fichier:
        json.dump(entries, fichier, indent=2)
    os.replace(temporaire, chemin)


def add(entry, principal=None):
    """Ajoute entry, ou remplace l'entrée de la même session."""
    with _locked(principal):
        lst = [e for e in load(principal) if e["session"] != entry["session"]]
        lst.append(entry)
        save(lst, principal)


def update(session, principal=None, **champs):
    """Modifie les champs de l'entrée session ; rend l'entrée ou None."""
    with _locked(principal):
        lst = load(principal)
        trouvee = None
        for entree in lst:
            if entree["session"] == session:
                entree.update(champs)
                trouvee = entree
        if trouvee is not None:
            save(lst, principal)
        return trouvee


def forget(session, principal=None):
    """Retire l'entrée session du tableau : tue sa session tmux si elle
    subsiste, efface son drapeau d'auto-réponse et son invite. Le journal
    reste. Rend l'entrée retirée ou None."""
    with _locked(principal):
        lst = load(principal)
        retiree = next((e for e in lst if e["session"] == session), None)
        if retiree is None:
            return None
        save([e for e in lst if e["session"] != session], principal)
    if tmux_session.exists(session):
        tmux_session.kill(session)
    for cle in ("auto_file", "prompt_file"):
        with contextlib.suppress(OSError, TypeError):
            os.remove(retiree.get(cle))
    return retiree


def active_databases(principal=None):
    """Les bases des entrées du tableau qui ne sont pas finies."""
    return [
        e["database"]
        for e in load(principal)
        if status(e)["status"] not in FINISHED
    ]


# --- Lancer -----------------------------------------------------------------


def new_entry(row, item, principal=None):
    """L'entrée de batch.json d'une ligne et de son élément de `plan`.

    `worktree` vaut la racine du principal pour une migration « ici », et
    None tant que `run` n'a pas créé le checkout de travail.
    """
    principal = worktree_checkout.main_root(principal or ".")
    dossier = os.path.join(principal, SESSION_DIR)
    session = item["session"]
    return {
        "session": session,
        "database": row["database"],
        "file": os.path.abspath(row["file"]),
        "target": row["target"],
        "auto": bool(row.get("auto")),
        "production": bool(row.get("production")),
        "here": item["cwd"] is not None,
        "worktree_name": item["worktree_name"],
        "worktree": item["cwd"],
        "auto_file": os.path.join(dossier, f"{session}.auto"),
        "prompt_file": os.path.join(dossier, f"{session}.prompt.json"),
        "log": os.path.join(dossier, f"{session}.log"),
        "created": datetime.datetime.now().isoformat(timespec="seconds"),
    }


# L'avertissement de drift_warning, entier pour la traduction.
MSG_LOCAL_CHANGES = (
    "repositories of the main checkout carry uncommitted changes or commits"
    " absent from their remote; each working checkout receives a copy"
)
# Marque de l'outillage qui comprend les préréglages de « run » ; sans elle,
# `./todo.sh migration` ignore --file, --target… et repose chaque question.
PRESET_MARK = 'dest="neutralize"'


def tooling_drift(principal=None):
    """Les dépôts du principal qui portent du travail absent du dépôt
    distant — outillage non commité de la racine, modifications non
    commitées, commits non poussés d'un projet repo : [{path, dirty,
    ahead}], [] si rien ne répond. Un checkout de travail en reçoit une
    copie (worktree_checkout.carry_local_changes)."""
    try:
        return worktree_checkout.local_changes(principal)
    except (OSError, subprocess.SubprocessError):
        return []


def drift_warning(drift, limite=6):
    """L'avertissement qui va avec tooling_drift, ou "" sans écart."""
    if not drift:
        return ""
    noms = [d["path"] if d["path"] != "." else "ERPLibre" for d in drift]
    suite = " …" if len(noms) > limite else ""
    return (
        f"{len(drift)} {t(MSG_LOCAL_CHANGES)} : "
        + ", ".join(noms[:limite])
        + suite
    )


def supports_presets(chemin):
    """L'outillage du checkout chemin comprend-il les préréglages ?"""
    fichier = os.path.join(chemin, "script", "todo", "todo_upgrade.py")
    try:
        with open(fichier, encoding="utf-8") as fh:
            return PRESET_MARK in fh.read()
    except OSError:
        return False


def neutralize_flag(entry):
    """Le préréglage de neutralisation d'une entrée : une migration de
    production ne l'est jamais, les autres le sont sans question."""
    return "--production" if entry.get("production") else "--neutralize"


def run_argv(entry, principal=None):
    """La commande que la session exécute, depuis le checkout principal."""
    principal = worktree_checkout.main_root(principal or ".")
    argv = [
        os.path.join(principal, PYTHON_BIN),
        os.path.join(principal, SCRIPT),
        "run",
        "--session",
        entry["session"],
        "--file",
        entry["file"],
        "--database",
        entry["database"],
        "--target",
        entry["target"],
        "--auto-file",
        entry["auto_file"],
        "--prompt-file",
        entry["prompt_file"],
        "--auto" if entry.get("auto") else "--no-auto",
        neutralize_flag(entry),
    ]
    if entry.get("here"):
        argv.append("--here")
    else:
        argv += ["--worktree-name", entry.get("worktree_name") or ""]
    return argv


def resumable(entry, st):
    """Vrai pour une migration à reprendre : finie en échec ou session
    fermée, avec un checkout où sa progression attend — le principal pour
    une migration « ici », son checkout de travail sinon. Une migration
    réussie n'a rien à reprendre."""
    if st.get("status") not in (STATUS_FAILED, STATUS_GONE):
        return False
    cwd = entry.get("worktree")
    return bool(cwd) and os.path.isdir(cwd)


def resume_argv(entry, principal=None):
    """La commande de la session qui reprend entry dans son checkout."""
    principal = worktree_checkout.main_root(principal or ".")
    return [
        os.path.join(principal, PYTHON_BIN),
        os.path.join(principal, SCRIPT),
        "run",
        "--session",
        entry["session"],
        "--file",
        entry["file"],
        "--database",
        entry["database"],
        "--target",
        entry["target"],
        "--auto-file",
        entry["auto_file"],
        "--prompt-file",
        entry["prompt_file"],
        "--auto" if entry.get("auto") else "--no-auto",
        neutralize_flag(entry),
        "--resume-in",
        entry["worktree"],
    ]


def resume(entry, principal=None, auto=None):
    """Reprend une migration finie dans son checkout ; rend l'entrée neuve.

    La session garde son nom et son journal, qui reçoit la suite ; son
    entrée est réinscrite avec l'heure de la reprise. `auto` remplace le
    drapeau d'auto-réponse quand il est donné. BatchError quand la
    migration n'est pas à reprendre ou que tmux refuse la session.
    """
    principal = worktree_checkout.main_root(principal or ".")
    if not resumable(entry, status(entry)):
        raise BatchError(
            f"{t('Nothing to resume for')} {entry.get('database')}"
        )
    neuve = dict(
        entry,
        created=datetime.datetime.now().isoformat(timespec="seconds"),
    )
    if auto is not None:
        neuve["auto"] = bool(auto)
    release_session(neuve["session"], principal)
    return start_session(neuve, resume_argv(neuve, principal), principal)


def session_running(session):
    """Une session tmux de ce nom existe-t-elle avec son processus vivant ?
    Un panneau mort, gardé par remain-on-exit, ne compte pas."""
    if not tmux_session.exists(session):
        return False
    return bool(tmux_session.state(session).get("alive"))


def release_session(session, principal=None):
    """Libère le nom session avant un nouveau départ.

    Une session finie (panneau mort) est retirée du tableau et tuée ; son
    journal reste, et la nouvelle session y ajoute sa sortie. Refuse
    (BatchError) quand la session tourne encore.
    """
    if session_running(session):
        raise BatchError(f"{t('This tmux session already exists:')} {session}")
    if forget(session, principal) is None and tmux_session.exists(session):
        tmux_session.kill(session)


def start_session(entry, argv, principal):
    """Inscrit entry au tableau puis démarre sa session tmux, le drapeau
    d'auto-réponse posé à sa valeur de départ et l'invite d'une session
    précédente du même nom effacée. Quand tmux refuse la session, l'entrée
    est retirée et BatchError le dit."""
    session = entry["session"]
    os.makedirs(os.path.dirname(entry["auto_file"]), exist_ok=True)
    auto_ask.set_auto(entry["auto_file"], bool(entry.get("auto")))
    with contextlib.suppress(OSError):
        os.remove(entry["prompt_file"])
    add(entry, principal)
    demarree = tmux_session.start(
        session,
        principal,
        argv,
        env={
            ENV_AUTO_FILE: entry["auto_file"],
            ENV_PROMPT_FILE: entry["prompt_file"],
        },
        log_path=entry["log"],
    )
    if not demarree:
        forget(session, principal)
        raise BatchError(f"{t('tmux could not start the session:')} {session}")
    return entry


def launch(entry, principal=None):
    """Démarre la session tmux de entry et l'inscrit au tableau.

    Une session finie du même nom est d'abord retirée (release_session) ;
    une session qui tourne encore est refusée (BatchError).
    """
    principal = worktree_checkout.main_root(principal or ".")
    release_session(entry["session"], principal)
    return start_session(entry, run_argv(entry, principal), principal)


def launch_all(rows, first_here=False, principal=None):
    """Planifie puis lance chaque ligne ; rend les entrées lancées.

    Toutes les sessions prévues sont vérifiées AVANT le premier départ :
    une session qui tourne encore refuse le lot entier (BatchError), sans
    en laisser une partie lancée.
    """
    principal = worktree_checkout.main_root(principal or ".")
    items = plan(rows, first_here, principal)
    occupees = [i["session"] for i in items if session_running(i["session"])]
    if occupees:
        raise BatchError(
            f"{t('This tmux session already exists:')} {', '.join(occupees)}"
        )
    return [
        launch(new_entry(row, item, principal), principal)
        for row, item in zip(rows, items)
    ]


def clean_entry(entry, principal=None, attente=10.0, sleep=None):
    """Nettoie l'environnement d'une migration arrêtée ou finie ; rend le
    chemin du checkout retiré, ou None quand il n'y en avait pas.

    Tue la session si elle reste (panneau mort), retire le checkout de
    travail (worktree_checkout.remove, qui défait d'abord les liens vers le
    principal), efface le drapeau et l'invite, puis retire l'entrée du
    tableau. Les bases, leur filestore et le journal restent. Le checkout
    principal (« here ») n'est jamais retiré.

    Le verrou de la migration ne part qu'avec son processus : après un
    arrêt, attente secondes au plus pour qu'il soit libéré. Une session
    qui tourne encore, ou un checkout toujours verrouillé, lève
    BatchError sans rien retirer.
    """
    import time

    sleep = sleep or time.sleep
    principal = worktree_checkout.main_root(principal or ".")
    session = entry["session"]
    if session_running(session):
        raise BatchError(f"{t('A migration is running in')} {session}")
    if tmux_session.exists(session):
        tmux_session.kill(session)
    chemin = entry.get("worktree")
    retire = None
    if chemin and not entry.get("here") and os.path.isdir(chemin):
        pas = 0.5
        for _ in range(int(attente / pas)):
            if not worktree_checkout.is_busy(chemin):
                break
            sleep(pas)
        try:
            retire = worktree_checkout.remove(chemin, principal)
        except worktree_checkout.Refused as exc:
            raise BatchError(exc.args[0]) from exc
        except subprocess.CalledProcessError as exc:
            raise BatchError(str(exc)) from exc
    elif chemin and not entry.get("here"):
        # Dossier déjà effacé : ses serveurs détachés peuvent tourner
        # encore, et git le garde dans sa liste.
        try:
            worktree_checkout.prune(chemin, principal)
        except worktree_checkout.Refused as exc:
            raise BatchError(exc.args[0]) from exc
        except subprocess.CalledProcessError as exc:
            raise BatchError(str(exc)) from exc
    for cle in ("auto_file", "prompt_file"):
        if entry.get(cle):
            with contextlib.suppress(OSError):
                os.remove(entry[cle])
    forget(session, principal)
    return retire


# --- Suivre -----------------------------------------------------------------


def status(entry):
    """{status, step, prompt, exit_status} de entry.

    status : « gone » quand la session n'existe plus, « done » ou
    « failed » selon le code de sortie d'une session terminée (le panneau
    reste, remain-on-exit), « waiting » quand une invite attend une
    réponse, sinon « running ». step : l'étape lue dans la progression du
    checkout de la migration, None tant qu'il n'existe pas.
    """
    prompt = None
    exit_status = None
    if not tmux_session.exists(entry["session"]):
        etat = STATUS_GONE
    else:
        dct = tmux_session.state(entry["session"])
        exit_status = dct.get("exit_status")
        if dct.get("dead"):
            etat = STATUS_DONE if exit_status == 0 else STATUS_FAILED
        else:
            prompt = auto_ask.read_prompt(entry.get("prompt_file"))
            etat = STATUS_WAITING if prompt else STATUS_RUNNING
    step = None
    if entry.get("worktree"):
        dct = migration_status.read(
            migration_state.progression_path(entry["worktree"])
        )
        if dct:
            step = migration_status.overview(dct)["step"]
    return {
        "status": etat,
        "step": step,
        "prompt": prompt,
        "exit_status": exit_status,
    }


def pane_dead_time(session):
    """L'heure (epoch, int) où le processus de la session s'est terminé,
    lue dans `#{pane_dead_time}` de tmux ; None quand la session n'existe
    pas, que son processus tourne encore ou que tmux ne répond pas."""
    result = tmux_session._tmux(
        "list-panes",
        "-s",
        "-t",
        tmux_session._session_target(session),
        "-F",
        "#{pane_dead_time}",
    )
    if result.returncode != 0:
        return None
    for ligne in result.stdout.splitlines():
        if ligne.strip().isdigit() and int(ligne.strip()) > 0:
            return int(ligne.strip())
    return None


def timing(entry, st, now=None, dead_time=None):
    """{start, end, seconds, live} de entry, ou None sans heure de départ.

    start : `created` de l'entrée (heure locale, écrite par `new_entry`),
    en epoch. Tant que la session tourne ou attend une réponse, end vaut
    now et live True : la durée avance à chaque appel. Une session finie
    prend l'heure de la mort de son panneau (dead_time, pane_dead_time par
    défaut), sinon la dernière écriture de son journal ; une session
    fermée, cette dernière seulement. end None : la fin est inconnue,
    seconds aussi. seconds n'est jamais négatif. Une reprise inscrit une
    entrée neuve : la durée est celle de la session en cours, sans le
    temps des sessions précédentes de la même migration.
    """
    try:
        start = datetime.datetime.fromisoformat(entry["created"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return None
    now = time.time() if now is None else now
    dead_time = dead_time or pane_dead_time
    live = st["status"] not in FINISHED
    end = None
    if live:
        end = now
    else:
        if st["status"] != STATUS_GONE:
            end = dead_time(entry["session"])
        if end is None:
            with contextlib.suppress(OSError, TypeError):
                end = os.path.getmtime(entry.get("log"))
    return {
        "start": start,
        "end": end,
        "seconds": None if end is None else max(0, int(end - start)),
        "live": live,
    }


def human_duration(seconds):
    """Une durée lisible : « 45 s », « 12 min 05 s », « 1 h 23 min » ;
    "" quand seconds vaut None. Au-delà d'une heure, les secondes
    tombent ; les heures ne se convertissent pas en jours."""
    if seconds is None:
        return ""
    seconds = max(0, int(seconds))
    heures, reste = divmod(seconds, 3600)
    minutes, secondes = divmod(reste, 60)
    if heures:
        return f"{heures} h {minutes:02d} min"
    if minutes:
        return f"{minutes} min {secondes:02d} s"
    return f"{secondes} s"


# --- Sous-commande « run », exécutée dans la session ------------------------


def migration_argv(entry_args):
    """`./todo.sh migration` avec les préréglages de la session.

    Sans --auto ni --no-auto : le drapeau ERPLIBRE_AUTO_FILE, posé par
    `launch` et modifiable depuis le tableau de bord, décide seul.
    """
    return [
        "./todo.sh",
        "migration",
        "--file",
        entry_args.file,
        "--database",
        entry_args.database,
        "--target",
        entry_args.target,
        neutralize_flag(vars(entry_args)),
        "--ui",
        "cli",
    ]


# La reprise d'une progression : « c » continue là où elle s'est arrêtée,
# et une base de palier à moitié migrée est reconstruite.
RESUME_ARGV = ["./todo.sh", "migration", "--resume", "c", "--ui", "cli"]


def create_worktree(nom, database, principal, create=None):
    """Crée le checkout de travail sous nom, ou sous le premier nom libre
    quand nom est pris ; rend son chemin. Une création à la fois par
    principal (CREATE_LOCK)."""
    create = create or worktree_checkout.create
    with _locked(principal, CREATE_LOCK):
        reglages = worktree_checkout.prefs()
        chemin = (
            worktree_checkout.path_for(nom, principal, reglages)
            if nom
            else None
        )
        if not nom or os.path.lexists(chemin):
            nom = free_worktree_name(database, (), principal, reglages)
        print(f"➤ {t('Creating the working checkout')} {nom}", flush=True)
        return create(nom, principal=principal, reglages=reglages)


def run(argv=None, execv=os.execv):
    """Sous-commande `run` : prépare le checkout, puis devient la migration.

    Rend un code de sortie quand la création échoue ; sinon ne revient
    pas (execv).
    """
    parser = argparse.ArgumentParser(prog="migration_batch.py run")
    parser.add_argument("--session", required=True)
    parser.add_argument("--file", required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--auto-file", required=True)
    parser.add_argument("--prompt-file", required=True)
    parser.add_argument("--auto", action="store_true")
    parser.add_argument("--no-auto", dest="auto", action="store_false")
    parser.add_argument("--here", action="store_true")
    parser.add_argument("--worktree-name", default="")
    # store_const et un défaut explicite : avec store_false, le défaut de
    # --neutralize vaudrait True, et une session sans option partirait en
    # production.
    neutraliser = parser.add_mutually_exclusive_group()
    neutraliser.add_argument(
        "--neutralize", dest="production", action="store_const", const=False
    )
    neutraliser.add_argument(
        "--production", dest="production", action="store_const", const=True
    )
    parser.set_defaults(production=False)
    # Reprendre la progression de ce checkout plutôt qu'en créer un.
    parser.add_argument("--resume-in", default="")
    args = parser.parse_args(argv)
    principal = worktree_checkout.main_root(".")
    if args.resume_in:
        if not os.path.isdir(args.resume_in):
            print(f"⛔ {t('No checkout to resume:')} {args.resume_in}", flush=True)
            return 1
        os.environ[ENV_AUTO_FILE] = args.auto_file
        os.environ[ENV_PROMPT_FILE] = args.prompt_file
        print(
            f"\n{RESUME_MARK}\n➤ {t('Resuming the migration of')}"
            f" {args.database} : {args.resume_in}\n",
            flush=True,
        )
        os.chdir(args.resume_in)
        commande = RESUME_ARGV + [neutralize_flag(vars(args))]
        execv(commande[0], commande)
        return 0  # pragma: no cover - execv ne revient pas
    avertissement = (
        "" if args.here else drift_warning(tooling_drift(principal))
    )
    if avertissement:
        print(f"⚠ {avertissement}", flush=True)
    if args.here:
        cwd = principal
    else:
        try:
            cwd = create_worktree(args.worktree_name, args.database, principal)
        except worktree_checkout.Refused as exc:
            print(f"⛔ {exc.args[0]}", flush=True)
            return 1
        except subprocess.CalledProcessError as exc:
            print(f"❌ {exc}", flush=True)
            return 2
        update(args.session, principal, worktree=cwd)
        if not supports_presets(cwd):
            # Lancer l'ancien outillage poserait toutes ses questions,
            # auto-réponse et fichier compris, sans rien dire du pourquoi.
            print(
                f"⛔ {t('This working checkout comes from a commit whose migration does not take the batch presets: commit the tooling of the main checkout, then launch again.')}"
                f" ({cwd})",
                flush=True,
            )
            return 3
    os.environ[ENV_AUTO_FILE] = args.auto_file
    os.environ[ENV_PROMPT_FILE] = args.prompt_file
    print(
        f"\n{ATTEMPT_MARK}\n➤ {t('Migration of the database')}"
        f" {args.database} : {cwd}\n",
        flush=True,
    )
    os.chdir(cwd)
    commande = migration_argv(args)
    execv(commande[0], commande)
    return 0  # pragma: no cover - execv ne revient pas


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["run"]:
        return run(argv[1:])
    print("usage: migration_batch.py run --session S --file F ...")
    return 1


if __name__ == "__main__":
    sys.exit(main())
