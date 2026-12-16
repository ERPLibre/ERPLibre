#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les archives des migrations : un dossier commun, un sous-dossier par essai.

Chaque migration écrit son rapport, sa progression et ses réponses dans SON
checkout ; un checkout de travail retiré les emporte. Ce module en garde une
copie dans `private/migration/reports/` du checkout PRINCIPAL, que les
checkouts de travail résolvent (main_root) et remplissent directement :

    reports/
      index.html              toutes les migrations, liens relatifs
      <base>/<AAAA-MM-JJ_HHhMM>/
        attempt.json          ce que l'index affiche de l'essai
        report_migration/     le rapport HTML et ses captures
        migration.log         la sortie de la session tmux du lot
        answers.jsonl         les réponses aux invites
        progression.json      la progression et les décisions
        step_log/             les journaux par étape
        tools/                les JSON des outils de la migration

Un essai n'écrase jamais un autre : un horodatage déjà pris reçoit un
suffixe « _2 ». Seul un essai qui porte le même identifiant (`id` de
attempt.json) est remplacé, ce qui rend `import` rejouable. Les originaux
restent en place : `report_migration.py --restore-theme`,
`--restore-pages` et `--apply-redirects` relisent les chemins de leur
report.json, qui désignent toujours le checkout de la migration.

Sous-commandes : archive (la progression d'un checkout, maintenant), index
(régénère index.html, --open l'ouvre), import (rapatrie les rapports
dispersés dans les checkouts, --dry-run n'écrit rien). Codes de sortie :
0 fait, 1 rien à faire.
"""

import argparse
import contextlib
import datetime
import fcntl
import glob
import html
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)

from script.git import worktree_checkout  # noqa: E402
from script.todo import auto_ask, migration_state  # noqa: E402

try:
    from script.todo.todo_i18n import get_lang, t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key

    def get_lang() -> str:
        return "en"


REPORTS_DIR = os.path.join(migration_state.STATE_DIR, "reports")
INDEX_FILE = "index.html"
ATTEMPT_FILE = "attempt.json"
LOCK_FILE = ".archive.lock"
STAMP_FORMAT = "%Y-%m-%d_%Hh%M"
# Le suffixe que l'étape 1 ajoute au nom choisi pour la base : les essais
# d'une même base se rangent sous le nom sans lui.
NEUTRALIZE_SUFFIX = "_neutralize"
# Le marqueur de la dernière étape dans command_executed : todo_upgrade
# l'écrit par add_comment_progression quand la migration aboutit.
FINISHED_MARK = "# 6 - Migration finished"
PATH_MIGRATION_PRIVATE = os.path.join("private", "odoo", "migration")
BATCH_DIR = os.path.join(migration_state.STATE_DIR, "batch")
BATCH_FILE = os.path.join(migration_state.STATE_DIR, "batch.json")
ANSWERS_FILE = os.path.join(migration_state.STATE_DIR, "answers.jsonl")
# Les JSON de private/migration/ qui appartiennent au checkout et non à une
# base : ils ne vont jamais dans tools/.
STATE_JSON = {
    os.path.basename(migration_state.PROGRESSION),
    os.path.basename(BATCH_FILE),
}
# Les préfixes des JSON d'outils que la migration écrit dans
# private/migration/, suivis de la base du palier (`<base>_upgrade_<N>`).
# Ancrer sur le préfixe écarte la base « autre_<base> », dont le nom finit
# pareil.
# `restore_filestore` est le contrôle du filestore que db_restore.py écrit
# à la restauration ; la progression en garde une copie, ce JSON l'original.
TOOL_JSON_PREFIXES = ("website_header_demo", "restore_filestore")
# Tolérance sur l'heure de modification d'un fichier comparée au début de
# l'essai : la date de la progression est écrite à la seconde près.
SINCE_SLACK = datetime.timedelta(seconds=2)
# Le journal de session d'un lot n'est rattaché à une progression importée
# que s'il a été écrit pendant elle ou peu après : la session reste ouverte
# sur l'invite de fin, mais un `mig_<base>.log` réécrit par une migration
# ultérieure de la même base ne l'est plus.
LOG_SLACK = datetime.timedelta(hours=12)

STATE_SUCCEEDED = "succeeded"
STATE_FAILED = "failed"
# Un essai interrompu par un retour en arrière (« b » à une invite) : la
# migration reprend ensuite depuis l'étape choisie.
STATE_REWOUND = "rewound"
STATE_UNKNOWN = "unknown"

# Les fichiers d'un essai, dans l'ordre de la colonne « Fichiers » de
# l'index : (nom dans l'essai, libellé).
FILE_LINKS = (
    ("migration.log", "Session log"),
    ("answers.jsonl", "Answers"),
    ("progression.json", "Progression"),
    ("step_log", "Step logs"),
    ("tools", "Tool reports"),
)


# --- Emplacements ------------------------------------------------------------


def main_root(racine="."):
    """Le checkout principal de racine, en chemin absolu.

    D'abord le MARKER d'un checkout de travail (worktree_checkout.main_root),
    puis `git rev-parse --git-common-dir` pour un `git worktree` fait sans
    l'outil : son répertoire commun est le `.git` du principal. Hors d'un
    dépôt git, racine elle-même.
    """
    racine = os.path.abspath(racine)
    principal = worktree_checkout.main_root(racine)
    if principal != racine:
        return principal
    try:
        sortie = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=racine,
            capture_output=True,
            text=True,
        )
    except OSError:
        return racine
    commun = sortie.stdout.strip()
    if sortie.returncode or not commun:
        return racine
    commun = os.path.abspath(os.path.join(racine, commun))
    if os.path.basename(commun) == ".git":
        return os.path.dirname(commun)
    return racine


def reports_root(principal):
    return os.path.join(principal, REPORTS_DIR)


def index_path(principal):
    return os.path.join(reports_root(principal), INDEX_FILE)


def base_name(database):
    """Le nom sous lequel les essais d'une base se rangent : celui de la
    base sans le suffixe de neutralisation."""
    database = database or "unknown"
    if database.endswith(NEUTRALIZE_SUFFIX):
        database = database[: -len(NEUTRALIZE_SUFFIX)]
    return database or "unknown"


def session_log_from_env(environ=None):
    """Le journal de la session tmux du lot qui fait tourner ce processus,
    ou None hors d'un lot.

    migration_batch range les fichiers d'une session côte à côte :
    `<session>.prompt.json`, que nomme ERPLIBRE_PROMPT_FILE, et
    `<session>.log`, la sortie du panneau.
    """
    environ = os.environ if environ is None else environ
    invite = environ.get(auto_ask.ENV_PROMPT_FILE) or ""
    if not invite.endswith(".prompt.json"):
        return None
    journal = invite[: -len(".prompt.json")] + ".log"
    return journal if os.path.isfile(journal) else None


# --- Ce que dit une progression ---------------------------------------------


def parse_date(valeur):
    """Un datetime depuis un datetime ou une chaîne ISO ; None sinon."""
    if isinstance(valeur, datetime.datetime):
        return valeur
    try:
        return datetime.datetime.fromisoformat(str(valeur))
    except (TypeError, ValueError):
        return None


def version_label(valeur):
    """« 12.0 » pour 12, « 12.0 » ou 12.0 ; None quand ce n'est pas un
    nombre."""
    try:
        return f"{float(valeur):.1f}"
    except (TypeError, ValueError):
        return None


def version_hops(dct):
    """Les versions que la boucle de l'étape 4 traverse, ex. [13, …, 18].

    Même calcul que TodoUpgrade.version_bumps, sans importer todo_upgrade :
    les listes par palier finissent toutes sur la cible, le premier palier
    est donc « cible - longueur + 1 ». [] avant l'étape 4.
    """
    total = max(
        [
            len(valeur)
            for cle, valeur in dct.items()
            if cle.startswith("state_4_")
            and cle.endswith("_odoo_lst")
            and isinstance(valeur, list)
        ]
        or [0]
    )
    try:
        cible = int(float(dct["target_odoo_version"]))
    except (KeyError, TypeError, ValueError):
        return []
    if not total:
        return []
    return list(range(cible - total + 1, cible + 1))


def last_step(dct):
    """Le dernier marqueur d'étape « # N - … » de command_executed, sans
    le « # », ou None."""
    for ligne in reversed(dct.get("command_executed") or []):
        if isinstance(ligne, str) and ligne.startswith("# "):
            return ligne[2:]
    return None


def is_finished(dct):
    return FINISHED_MARK in (dct.get("command_executed") or [])


def summarize(dct, finished=None, source_version=None, rewound=False):
    """L'état d'un essai d'après sa progression.

    `finished` None : déduit du marqueur de la dernière étape. Un essai qui
    n'a pas abouti est « failed » ; failed_hop vaut [x, y] quand il s'est
    arrêté sur le palier x → y de l'étape 4, None quand il s'est arrêté
    avant (last_step dit alors où). `rewound` marque l'essai « rewound »,
    failed_hop disant où il en était. La version source vient de
    `source_version`, sinon du premier palier.
    """
    if finished is None:
        finished = is_finished(dct)
    hops = version_hops(dct)
    faits = dct.get("state_4_upgrade_odoo_lst") or []
    source = version_label(source_version)
    if source is None and hops:
        source = version_label(hops[0] - 1)
    failed_hop = None
    if not finished:
        for i, version in enumerate(hops):
            if not (i < len(faits) and faits[i]):
                failed_hop = [version - 1, version]
                break
    return {
        "database": dct.get("config_database_name"),
        "source_version": source,
        "target_version": version_label(dct.get("target_odoo_version")),
        "state": (
            STATE_REWOUND
            if rewound
            else STATE_SUCCEEDED if finished else STATE_FAILED
        ),
        "failed_hop": failed_hop,
        "last_step": last_step(dct),
        "migration_started": dct.get("date_create"),
        "progression_key": progression_key(dct),
    }


def progression_key(dct):
    """Ce qui identifie une progression telle qu'elle est : sa base, sa
    création et sa dernière écriture. `import` saute une progression dont
    un essai archivé porte déjà la clé."""
    return "@".join(
        str(dct.get(cle) or "")
        for cle in ("config_database_name", "date_create", "date_update")
    )


# --- Copier un essai ---------------------------------------------------------


def _recent(chemin, since):
    """Vrai quand chemin a été modifié depuis since (None : toujours)."""
    if since is None:
        return True
    try:
        mtime = datetime.datetime.fromtimestamp(os.path.getmtime(chemin))
    except OSError:
        return False
    return mtime >= since - SINCE_SLACK


def attempt_sources(
    racine, database, session_log=None, progression=None, since=None
):
    """[(chemin source, nom dans l'essai)] de ce qui existe pour database
    dans le checkout racine.

    `progression` remplace la progression courante du checkout (une
    progression archivée sous migration_log/). Les JSON d'outils sont ceux
    de private/migration/ nommés `<préfixe>_<base>.json` ou
    `<préfixe>_<base>_upgrade_<N>.json`, préfixe pris dans
    TOOL_JSON_PREFIXES.

    `since` (datetime) écarte ce qui date d'avant l'essai : le dossier
    private/odoo/migration/<base>/ survit d'un essai à l'autre, et le
    rapport et les journaux d'étape d'un essai antérieur y restent. Ces
    deux dossiers sont alors listés fichier par fichier, seuls les
    fichiers modifiés depuis since retenus ; les JSON d'outils sont
    filtrés de même.
    """
    racine = os.path.abspath(racine)
    since = parse_date(since)
    lst = []

    def ajouter(chemin, nom):
        if chemin and os.path.exists(chemin):
            lst.append((chemin, nom))

    def ajouter_recents(dossier, nom):
        if since is None:
            ajouter(dossier, nom)
            return
        for parent, _sous, fichiers in sorted(os.walk(dossier)):
            for fichier in sorted(fichiers):
                chemin = os.path.join(parent, fichier)
                if _recent(chemin, since):
                    relatif = os.path.relpath(chemin, dossier)
                    lst.append((chemin, os.path.join(nom, relatif)))

    ajouter(
        progression or os.path.join(racine, migration_state.PROGRESSION),
        "progression.json",
    )
    if progression:
        ajouter(
            os.path.splitext(progression)[0] + ".answers.jsonl",
            "answers.jsonl",
        )
    else:
        ajouter(os.path.join(racine, ANSWERS_FILE), "answers.jsonl")
    ajouter(session_log, "migration.log")
    if progression is None:
        dossier = os.path.join(racine, PATH_MIGRATION_PRIVATE, database)
        ajouter_recents(
            os.path.join(dossier, "report_migration"), "report_migration"
        )
        ajouter_recents(os.path.join(dossier, "step_log"), "step_log")
        prefixes = "|".join(re.escape(p) for p in TOOL_JSON_PREFIXES)
        motif = re.compile(
            rf"^({prefixes})_{re.escape(database)}(_upgrade_\d+)?\.json$"
        )
        for chemin in sorted(
            glob.glob(
                os.path.join(racine, migration_state.STATE_DIR, "*.json")
            )
        ):
            nom = os.path.basename(chemin)
            if (
                nom not in STATE_JSON
                and motif.search(nom)
                and _recent(chemin, since)
            ):
                lst.append((chemin, os.path.join("tools", nom)))
    return lst


def _copy(source, cible):
    """Copie un fichier ou un dossier ; les liens symboliques sont suivis,
    l'archive ne dépend ainsi d'aucun checkout."""
    os.makedirs(os.path.dirname(cible), exist_ok=True)
    if os.path.isdir(source):
        shutil.copytree(source, cible, dirs_exist_ok=True)
    else:
        shutil.copy2(source, cible)


@contextlib.contextmanager
def _locked(principal):
    """Sérialise l'allocation des dossiers et l'écriture de l'index : deux
    checkouts de travail peuvent finir en même temps."""
    dossier = reports_root(principal)
    os.makedirs(dossier, exist_ok=True)
    with open(os.path.join(dossier, LOCK_FILE), "a+") as verrou:
        fcntl.flock(verrou.fileno(), fcntl.LOCK_EX)
        yield


def read_attempt(dossier):
    try:
        with open(
            os.path.join(dossier, ATTEMPT_FILE), encoding="utf-8"
        ) as fichier:
            meta = json.load(fichier)
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) else None


def iter_attempts(principal):
    """Les essais archivés, chacun avec `base`, `folder` (relatif au dossier
    des rapports) et `path` ; les dossiers cachés (copies en cours) sont
    ignorés."""
    racine = reports_root(principal)
    for base in sorted(os.listdir(racine)) if os.path.isdir(racine) else []:
        dossier_base = os.path.join(racine, base)
        if base.startswith(".") or not os.path.isdir(dossier_base):
            continue
        for essai in sorted(os.listdir(dossier_base)):
            chemin = os.path.join(dossier_base, essai)
            if essai.startswith(".") or not os.path.isdir(chemin):
                continue
            meta = read_attempt(chemin)
            if meta is None:
                continue
            meta = dict(meta, base=base, folder=f"{base}/{essai}")
            meta["path"] = chemin
            yield meta


def _target_folder(dossier_base, stamp, attempt_id):
    """Le dossier de l'essai : celui qui porte déjà attempt_id, sinon le
    premier nom libre parmi stamp, stamp_2, stamp_3…"""
    if os.path.isdir(dossier_base):
        for nom in sorted(os.listdir(dossier_base)):
            meta = read_attempt(os.path.join(dossier_base, nom))
            if meta and meta.get("id") == attempt_id:
                return os.path.join(dossier_base, nom)
    chemin = os.path.join(dossier_base, stamp)
    suffixe = 2
    while os.path.exists(chemin):
        chemin = os.path.join(dossier_base, f"{stamp}_{suffixe}")
        suffixe += 1
    return chemin


def archive_attempt(
    principal,
    dct,
    sources,
    started,
    ended=None,
    finished=None,
    source_version=None,
    attempt_id=None,
    origin="session",
    index=True,
    rewound=False,
):
    """Copie un essai dans le dossier commun ; rend son chemin, ou None
    quand la progression ne nomme aucune base.

    `sources` : la liste de attempt_sources. `started` nomme le dossier
    (STAMP_FORMAT) ; `ended` vaut maintenant par défaut. La copie se fait
    dans un dossier caché puis remplace d'un coup l'essai de même
    identifiant : l'index ne voit jamais un essai à moitié copié. Une
    source illisible est notée dans `missing` sans arrêter les autres.
    `report_html` dit si la copie porte report_migration/index.html :
    un dossier de rapport sans lui (captures seules) n'est pas un rapport.
    """
    database = dct.get("config_database_name")
    if not database:
        return None
    started = parse_date(started) or datetime.datetime.now()
    ended = parse_date(ended) or datetime.datetime.now()
    base = base_name(database)
    attempt_id = attempt_id or f"{database}@{started.isoformat()}"
    meta = summarize(
        dct,
        finished=finished,
        source_version=source_version,
        rewound=rewound,
    )
    meta.update(
        {
            "id": attempt_id,
            "base": base,
            "origin": origin,
            "started": started.isoformat(timespec="seconds"),
            "ended": ended.isoformat(timespec="seconds"),
            "duration_s": max(0, int((ended - started).total_seconds())),
        }
    )
    dossier_base = os.path.join(reports_root(principal), base)
    with _locked(principal):
        cible = _target_folder(
            dossier_base, started.strftime(STAMP_FORMAT), attempt_id
        )
        partiel = os.path.join(
            dossier_base, f".{os.path.basename(cible)}.partial"
        )
        shutil.rmtree(partiel, ignore_errors=True)
        try:
            os.makedirs(partiel)
            copies, manquants = [], []
            for source, nom in sources:
                try:
                    _copy(source, os.path.join(partiel, nom))
                    copies.append(nom)
                except (OSError, shutil.Error):
                    manquants.append(nom)
            meta["files"] = sorted({nom.split(os.sep)[0] for nom in copies})
            meta["missing"] = sorted(
                {nom.split(os.sep)[0] for nom in manquants}
            )
            meta["report_html"] = os.path.isfile(
                os.path.join(partiel, "report_migration", INDEX_FILE)
            )
            with open(
                os.path.join(partiel, ATTEMPT_FILE), "w", encoding="utf-8"
            ) as fichier:
                json.dump(meta, fichier, indent=2)
            if os.path.isdir(cible):
                shutil.rmtree(cible)
            os.replace(partiel, cible)
        except BaseException:
            # Disque plein, droit refusé, Ctrl-C : la copie partielle part,
            # aucun dossier caché ne traîne derrière l'erreur.
            shutil.rmtree(partiel, ignore_errors=True)
            raise
        if index:
            _write_index(principal)
    return cible


def archive_session(
    racine,
    dct,
    started,
    finished,
    source_version=None,
    session_log=None,
    principal=None,
    rewound=False,
):
    """L'essai d'une session de migration, à sa fin, réussie ou non : ce
    que le checkout racine porte pour sa base et a écrit depuis started,
    copié chez le principal. Rend le chemin de l'essai, ou None sans base
    nommée."""
    database = dct.get("config_database_name")
    if not database:
        return None
    principal = principal or main_root(racine)
    if session_log is None:
        session_log = session_log_from_env()
    return archive_attempt(
        principal,
        dct,
        attempt_sources(
            racine, database, session_log=session_log, since=started
        ),
        started=started,
        finished=finished,
        source_version=source_version,
        rewound=rewound,
    )


# --- L'index -----------------------------------------------------------------


def format_duration(secondes):
    """« 2 h 05 min », « 1 j 03 h » ou « 12 min », comme
    migration_stats.fmt_delay."""
    try:
        secondes = int(secondes)
    except (TypeError, ValueError):
        return "?"
    jours, reste = divmod(max(0, secondes), 86400)
    heures, reste = divmod(reste, 3600)
    minutes = reste // 60
    if jours:
        return f"{jours} j {heures:02d} h"
    if heures:
        return f"{heures} h {minutes:02d} min"
    return f"{minutes} min"


def state_label(meta):
    """Le libellé de l'état d'un essai, traduit."""
    if meta.get("state") == STATE_SUCCEEDED:
        return t("Succeeded")
    hop = meta.get("failed_hop")
    etape = meta.get("last_step")
    if meta.get("state") == STATE_REWOUND:
        if hop and len(hop) == 2:
            return f"{t('Rewound at')} {hop[0]} → {hop[1]}"
        if etape:
            return f"{t('Rewound')} — {t('last step:')} {etape}"
        return t("Rewound")
    if meta.get("state") == STATE_FAILED and hop and len(hop) == 2:
        return f"{t('Failed at')} {hop[0]} → {hop[1]}"
    if meta.get("state") == STATE_FAILED:
        # Le dernier marqueur peut être celui d'une étape réussie : il dit
        # où la migration s'est arrêtée, pas ce qui a échoué.
        if etape:
            return f"{t('Stopped')} — {t('last step:')} {etape}"
        return t("Failed")
    return t("Unknown")


def _href(*morceaux):
    """Un lien relatif à l'index, chaque morceau encodé pour l'URL."""
    return "/".join(urllib.parse.quote(m) for m in morceaux if m)


def _link(href, texte):
    return (
        f'<a href="{html.escape(href, quote=True)}">'
        f"{html.escape(texte)}</a>"
    )


def attempts_by_base(attempts):
    """{base: [essais du plus ancien au plus récent]}, chacun avec
    `previous`, l'essai qui le précède sur la même base, ou None."""
    groupes = {}
    for meta in attempts:
        groupes.setdefault(meta["base"], []).append(meta)
    for lst in groupes.values():
        lst.sort(key=lambda m: (m.get("started") or "", m["folder"]))
        precedent = None
        for meta in lst:
            meta["previous"] = precedent
            precedent = meta
    return groupes


def has_report(meta):
    """Vrai quand l'essai porte un rapport HTML : `report_html` de
    attempt.json, sinon la présence de report_migration/index.html dans
    son dossier."""
    if "report_html" in meta:
        return bool(meta["report_html"])
    chemin = meta.get("path")
    return bool(chemin) and os.path.isfile(
        os.path.join(chemin, "report_migration", INDEX_FILE)
    )


def _attempt_target(meta):
    """Le lien d'un essai : son rapport HTML, sinon son dossier."""
    if has_report(meta):
        return _href(
            *meta["folder"].split("/"), "report_migration", INDEX_FILE
        )
    return _href(*meta["folder"].split("/")) + "/"


def _row(meta):
    source = meta.get("source_version") or "?"
    cible = meta.get("target_version") or "?"
    fichiers = [
        _link(
            _href(*meta["folder"].split("/"), nom)
            + ("/" if nom in ("step_log", "tools") else ""),
            t(libelle),
        )
        for nom, libelle in FILE_LINKS
        if nom in (meta.get("files") or [])
    ]
    rapport = (
        _link(_attempt_target(meta), t("HTML report"))
        if has_report(meta)
        else _link(_attempt_target(meta), t("Folder, no HTML report"))
    )
    precedent = meta.get("previous")
    lien_precedent = (
        _link(
            _attempt_target(precedent),
            f"{(precedent.get('started') or '?').replace('T', ' ')}"
            f" — {state_label(precedent)}",
        )
        if precedent
        else "—"
    )
    etat = meta.get("state") or STATE_UNKNOWN
    return (
        "<tr>"
        f"<td>{html.escape(meta.get('database') or meta['base'])}</td>"
        f"<td>{html.escape(source)} → {html.escape(cible)}</td>"
        f'<td><span class="state {html.escape(etat)}">'
        f"{html.escape(state_label(meta))}</span></td>"
        f"<td>{html.escape((meta.get('started') or '?').replace('T', ' '))}</td>"
        f"<td>{html.escape(format_duration(meta.get('duration_s')))}</td>"
        f"<td>{rapport}</td>"
        f"<td>{' · '.join(fichiers) or '—'}</td>"
        f"<td>{lien_precedent}</td>"
        "</tr>"
    )


CSS = """
:root { color-scheme: light dark; --bg: #ffffff; --fg: #1f2328;
  --muted: #59636e; --line: #d1d9e0; --head: #f6f8fa; --ok: #1a7f37;
  --ko: #cf222e; --link: #0969da; }
@media (prefers-color-scheme: dark) { :root { --bg: #0d1117;
  --fg: #e6edf3; --muted: #9198a1; --line: #3d444d; --head: #151b23;
  --ok: #3fb950; --ko: #f85149; --link: #4493f8; } }
body { margin: 0; padding: 24px 16px; background: var(--bg);
  color: var(--fg); font: 14px/1.5 system-ui, sans-serif; }
h1 { font-size: 22px; margin: 0 0 4px; }
h2 { font-size: 16px; margin: 28px 0 8px; }
p.meta { color: var(--muted); margin: 0 0 16px; }
.wrap { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; }
th, td { border-bottom: 1px solid var(--line); padding: 6px 8px;
  text-align: left; vertical-align: top; }
th { background: var(--head); font-weight: 600; }
a { color: var(--link); }
.state.succeeded { color: var(--ok); font-weight: 600; }
.state.failed { color: var(--ko); font-weight: 600; }
.state.rewound { color: var(--muted); font-weight: 600; }
"""


def render_index(attempts, now=None):
    """Le HTML de l'index : une section par base, l'essai le plus récent
    en premier, chaque lien relatif au dossier des rapports."""
    now = now or datetime.datetime.now()
    groupes = attempts_by_base(list(attempts))
    entetes = (
        "Database",
        "Versions",
        "State",
        "Started",
        "Duration",
        "Report",
        "Files",
        "Previous attempt",
    )
    tete = "".join(f"<th>{html.escape(t(e))}</th>" for e in entetes)
    sections = []
    for base in sorted(groupes):
        lignes = "".join(_row(m) for m in reversed(groupes[base]))
        sections.append(
            f"<h2>{html.escape(base)}</h2>"
            f'<div class="wrap"><table><thead><tr>{tete}</tr></thead>'
            f"<tbody>{lignes}</tbody></table></div>"
        )
    total = sum(len(lst) for lst in groupes.values())
    titre = html.escape(t("Migration reports"))
    resume = html.escape(
        f"{len(groupes)}"
        f" {t('database') if len(groupes) == 1 else t('databases')},"
        f" {total} {t('attempt') if total == 1 else t('attempts')}"
        f" — {t('Generated on')} {now:%Y-%m-%d %H:%M}"
    )
    corps = "".join(sections) or (
        f"<p>{html.escape(t('No migration archived yet.'))}</p>"
    )
    return (
        "<!doctype html>"
        f'<html lang="{html.escape(get_lang() or "en")}"><head>'
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{titre}</title><style>{CSS}</style></head><body>"
        f'<h1>{titre}</h1><p class="meta">{resume}</p>{corps}'
        "</body></html>\n"
    )


def _write_index(principal):
    """Écrit index.html, le verrou déjà pris : un fichier temporaire puis
    os.replace, un navigateur ne lit jamais un index tronqué."""
    chemin = index_path(principal)
    temporaire = f"{chemin}.tmp"
    with open(temporaire, "w", encoding="utf-8") as fichier:
        fichier.write(render_index(iter_attempts(principal)))
    os.replace(temporaire, chemin)
    return chemin


def write_index(principal):
    """Régénère index.html ; rend son chemin."""
    with _locked(principal):
        return _write_index(principal)


def open_in_browser(chemin, popen=subprocess.Popen):
    """Ouvre chemin par xdg-open, détaché ; False sans xdg-open."""
    if not shutil.which("xdg-open"):
        return False
    popen(
        ["xdg-open", chemin],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return True


# --- Rapatrier l'existant ----------------------------------------------------


def _read_json(chemin):
    try:
        with open(chemin, encoding="utf-8") as fichier:
            valeur = json.load(fichier)
    except (OSError, ValueError):
        return None
    return valeur if isinstance(valeur, dict) else None


def source_version_of_zip(chemin):
    """La version d'Odoo de la sauvegarde, lue dans son manifest.json ;
    None quand le zip a disparu ou n'en porte pas."""
    import zipfile

    try:
        with zipfile.ZipFile(chemin, "r") as zip_ref:
            with zip_ref.open("manifest.json") as fichier:
                return json.load(fichier).get("version")
    except (OSError, KeyError, ValueError, TypeError, zipfile.BadZipFile):
        return None


def batch_logs(principal):
    """{base: [(journal de session, checkout ou None)]} du lot du
    principal : les entrées de batch.json, avec le checkout où leur
    session a tourné, puis les `mig_<base>.log` de
    private/migration/batch/ qu'aucune entrée ne nomme, sans checkout
    connu."""
    journaux = {}
    entrees = []
    try:
        with open(
            os.path.join(principal, BATCH_FILE), encoding="utf-8"
        ) as fichier:
            entrees = json.load(fichier)
    except (OSError, ValueError):
        pass
    for entree in entrees if isinstance(entrees, list) else []:
        journal = isinstance(entree, dict) and entree.get("log")
        if journal and os.path.isfile(journal) and entree.get("database"):
            journaux.setdefault(base_name(entree["database"]), []).append(
                (journal, entree.get("worktree") or None)
            )
    connus = {
        os.path.realpath(j) for lst in journaux.values() for j, _w in lst
    }
    for journal in glob.glob(os.path.join(principal, BATCH_DIR, "mig_*.log")):
        if os.path.realpath(journal) in connus:
            continue
        nom = os.path.basename(journal)[len("mig_") : -len(".log")]
        journaux.setdefault(base_name(nom), []).append((journal, None))
    return journaux


def log_of_progression(candidats, racine, dct):
    """Le journal de session de candidats (batch_logs) qui appartient à la
    progression dct du checkout racine, ou None.

    Un même `mig_<base>.log` sert à chaque migration de la base : il n'est
    retenu que si son entrée de lot a tourné dans racine (quand elle le
    dit) et qu'il a été écrit pour la dernière fois entre la création de
    la progression et LOG_SLACK après sa dernière écriture.
    """
    debut = parse_date(dct.get("date_create"))
    fin = parse_date(dct.get("date_update"))
    reel = os.path.realpath(racine)
    for journal, checkout in candidats or []:
        if checkout and os.path.realpath(checkout) != reel:
            continue
        try:
            mtime = datetime.datetime.fromtimestamp(os.path.getmtime(journal))
        except OSError:
            continue
        if debut and mtime < debut - SINCE_SLACK:
            continue
        if fin and mtime > fin + LOG_SLACK:
            continue
        return journal
    return None


def checkouts(principal, extra=()):
    """Le principal, ses checkouts de travail (git worktree list) et les
    dossiers `extra`, sans doublon de chemin réel."""
    lst = [principal]
    try:
        lst += [w["path"] for w in worktree_checkout.list_worktrees(principal)]
    except (OSError, subprocess.SubprocessError):
        pass
    lst += list(extra)
    vus, uniques = set(), []
    for chemin in lst:
        reel = os.path.realpath(chemin)
        if reel not in vus and os.path.isdir(chemin):
            vus.add(reel)
            uniques.append(os.path.abspath(chemin))
    return uniques


def plan_import(principal, extra=(), known=None, running=None):
    """Les essais à rapatrier : [{dct, sources, started, ended, id,
    checkout}].

    Pour chaque checkout, sa progression courante — avec son rapport, ses
    journaux d'étape et ses JSON d'outils écrits depuis sa création, et le
    journal de session du lot qui lui appartient (log_of_progression) —
    puis les progressions archivées sous
    private/odoo/migration/<base>/migration_log/, avec leurs réponses.
    Une progression dont la clé (progression_key) est déjà archivée, ou
    déjà vue par un chemin réel identique, est sautée. La progression
    courante d'un checkout dont une migration tient le verrou l'est aussi :
    elle s'archivera elle-même à sa fin ; son checkout est ajouté à
    `running` quand c'est une liste.
    """
    if known is None:
        known = {m.get("progression_key") for m in iter_attempts(principal)}
    journaux = batch_logs(principal)
    vus_fichiers, vus_cles, plan = set(), set(known), []

    def prevoir(racine, chemin, sources):
        reel = os.path.realpath(chemin)
        dct = _read_json(chemin)
        if reel in vus_fichiers or not dct:
            return
        vus_fichiers.add(reel)
        cle = progression_key(dct)
        if not dct.get("config_database_name") or cle in vus_cles:
            return
        vus_cles.add(cle)
        plan.append(
            {
                "dct": dct,
                "sources": sources(dct),
                "started": parse_date(dct.get("date_create"))
                or datetime.datetime.fromtimestamp(os.path.getmtime(chemin)),
                "ended": parse_date(dct.get("date_update"))
                or datetime.datetime.fromtimestamp(os.path.getmtime(chemin)),
                "id": f"import@{cle}",
                "checkout": racine,
                "source_version": source_version_of_zip(
                    dct.get("migration_file") or ""
                ),
            }
        )

    for racine in checkouts(principal, extra):
        courante = os.path.join(racine, migration_state.PROGRESSION)
        if os.path.isfile(courante) and worktree_checkout.is_busy(racine):
            if running is not None:
                running.append(racine)
        elif os.path.isfile(courante):
            prevoir(
                racine,
                courante,
                lambda dct, r=racine: attempt_sources(
                    r,
                    dct["config_database_name"],
                    session_log=log_of_progression(
                        journaux.get(base_name(dct["config_database_name"])),
                        r,
                        dct,
                    ),
                    since=dct.get("date_create"),
                ),
            )
        motif = os.path.join(
            racine, PATH_MIGRATION_PRIVATE, "*", "migration_log", "*.json"
        )
        for archive in sorted(glob.glob(motif)):
            prevoir(
                racine,
                archive,
                lambda dct, r=racine, a=archive: attempt_sources(
                    r, dct["config_database_name"], progression=a
                ),
            )
    return plan


def run_import(principal, extra=(), dry_run=False, log=print):
    """Rapatrie les essais de plan_import ; rend leur nombre. Les originaux
    sont copiés, jamais déplacés."""
    en_cours = []
    plan = plan_import(principal, extra, running=en_cours)
    for racine in en_cours:
        log(
            f"⏳ {t('Migration running, it archives itself at its end:')} {racine}"
        )
    for item in plan:
        meta = summarize(item["dct"], source_version=item["source_version"])
        log(
            f"{'·' if dry_run else '📦'}"
            f" {base_name(meta['database'])}"
            f" {item['started']:%Y-%m-%d %H:%M}"
            f" {state_label(meta)}"
            f" — {len(item['sources'])} {t('items')}"
            f" ({item['checkout']})"
        )
        if dry_run:
            continue
        archive_attempt(
            principal,
            item["dct"],
            item["sources"],
            started=item["started"],
            ended=item["ended"],
            source_version=item["source_version"],
            attempt_id=item["id"],
            origin="import",
            index=False,
        )
    if plan and not dry_run:
        write_index(principal)
    return len(plan)


# --- Ligne de commande -------------------------------------------------------


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=t("Archive the migration reports in a common folder.")
    )
    parser.add_argument(
        "--checkout",
        default=".",
        help=t("Checkout to read; its main checkout holds the archive."),
    )
    sous = parser.add_subparsers(dest="command", required=True)
    sous.add_parser(
        "archive", help=t("Archive the current migration of the checkout.")
    )
    index = sous.add_parser("index", help=t("Regenerate index.html."))
    index.add_argument(
        "--open", action="store_true", help=t("Open it in the browser.")
    )
    importer = sous.add_parser(
        "import",
        help=t("Bring back the reports scattered in the checkouts."),
    )
    importer.add_argument(
        "--dry-run", action="store_true", help=t("List, write nothing.")
    )
    importer.add_argument(
        "--from",
        dest="extra",
        action="append",
        default=[],
        help=t("Another checkout to read (repeatable)."),
    )
    args = parser.parse_args(argv)
    principal = main_root(args.checkout)

    if args.command == "archive":
        dct = _read_json(
            os.path.join(args.checkout, migration_state.PROGRESSION)
        )
        chemin = dct and archive_session(
            args.checkout,
            dct,
            started=parse_date(dct.get("date_create")),
            finished=None,
            source_version=source_version_of_zip(
                dct.get("migration_file") or ""
            ),
            principal=principal,
        )
        if not chemin:
            print(f"ℹ️  {t('No migration to archive in this checkout.')}")
            return 1
        print(f"🗂️ {t('Migration reports archived in')} : {chemin}")
        print(f"   {index_path(principal)}")
        return 0
    if args.command == "import":
        nombre = run_import(principal, args.extra, dry_run=args.dry_run)
        if not nombre:
            print(f"ℹ️  {t('Nothing to bring back.')}")
            return 1
        if args.dry_run:
            print(f"ℹ️  {nombre} {t('attempts would be archived.')}")
        else:
            print(f"🗂️ {nombre} {t('attempts archived in')}")
            print(f"   {index_path(principal)}")
        return 0
    chemin = write_index(principal)
    print(chemin)
    if args.open and not open_in_browser(chemin):
        print(f"ℹ️  {t('No xdg-open: open the file above in a browser.')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
