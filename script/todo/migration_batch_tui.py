#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La TUI d'un lot de migrations : préparer, lancer, suivre, répondre.

Deux écrans dans une même application Textual :

- « Préparer » : choisir une ou plusieurs sauvegardes (arbre de image_db/,
  espace ou Entrée coche un zip, champ chemin), corriger le tableau qui en
  découle (nom de base, cible, auto-réponse), voir les ressources de la
  machine et ce que le lot en demande, puis lancer dans la TUI ou continuer
  en ligne de commande.
- « Tableau de bord » : les sessions du lot (migration_batch.load), leur état
  et leur étape ; pour celle qu'on choisit, sa sortie en direct, un champ de
  réponse envoyé à la session, la case d'auto-réponse (le drapeau que relit
  auto_ask), et l'état de sa progression (migration_status_tui).

Chaque migration tourne dans sa session tmux (tmux_session) : quitter la TUI
n'arrête rien, et le tableau de bord se rouvre par
`./todo.sh migration --dashboard`.

`run(pending)` est le point d'entrée qu'appelle `TODO._run_pending_tui`, avec
le dict `pending_tui` de TodoUpgrade. Il rend None quand tout s'est fait
dans la TUI, ou un dict de préréglages (todo_upgrade.parse_migration_args)
pour continuer la migration en ligne de commande dans ce checkout.
"""

import datetime
import os
import re
import shutil
import subprocess
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
)

from script.git import worktree_checkout  # noqa: E402
from script.todo import (  # noqa: E402
    auto_ask,
    migration_batch,
    migration_problems,
    migration_state,
    migration_status,
    migration_status_tui,
    migration_views,
    tmux_session,
)

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


# Lignes d'historique relues dans la session à chaque rafraîchissement.
CAPTURE_LINES = 1000
# Période de rafraîchissement du tableau de bord, en secondes.
REFRESH = 1.0
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\r")

# Volet latéral de chaque écran (+ / - / 0) : largeur par défaut, en
# colonnes. Le CSS en est GÉNÉRÉ (voir `_PANE_CSS`) : « 0 » revient donc
# exactement à la largeur que la feuille de style donnerait seule.
PANE_DEFAULT = {"prepare": 44, "dashboard": 62}
# Plancher du volet latéral, et ce qu'il laisse au volet principal : un
# volet élargi jusqu'au bord ne laisserait plus rien à lire de l'autre côté.
PANE_MIN = 20
MAIN_MIN = 40
PANE_STEP = 4
# La préférence qui garde la largeur choisie, une entrée par écran ; une
# entrée absente veut dire « la largeur par défaut ».
PANE_PREF = "migration_batch_pane_widths"

STATUS_LABEL = {
    migration_batch.STATUS_RUNNING: ("▶", "Running"),
    migration_batch.STATUS_WAITING: ("⏳", "Waiting for an answer"),
    migration_batch.STATUS_DONE: ("✅", "Finished"),
    migration_batch.STATUS_FAILED: ("❌", "Failed"),
    migration_batch.STATUS_GONE: ("·", "Session closed"),
}


# --- Fonctions pures, testables sans Textual -------------------------------


def fallback(pending):
    """Ce que rend `run` quand la TUI ne peut pas s'ouvrir.

    Préparer : {} — la migration continue en ligne de commande, invites
    ordinaires. Reprise du principal (launch_here) : {"resume": "c"}.
    Tableau de bord seul : None, il n'y a rien à continuer.
    """
    pending = pending or {}
    if pending.get("screen") == "prepare":
        return {}
    if pending.get("launch_here"):
        return {"resume": "c"}
    return None


def count_line(statuses):
    """Le compte du lot, au-dessus de sa liste : « 🗂 9 bases · 6 en cours
    — ▶ 4  ⏳ 2  ✅ 3 ». « En cours » réunit celles qui tournent et celles
    qui attendent une réponse : ce qui migre à la fois. Le détail suit
    l'ordre et les icônes de la colonne État, un état absent n'y figure
    pas. "" pour un lot vide."""
    if not statuses:
        return ""
    comptes = {}
    for st in statuses:
        comptes[st["status"]] = comptes.get(st["status"], 0) + 1
    en_cours = comptes.get(migration_batch.STATUS_RUNNING, 0) + comptes.get(
        migration_batch.STATUS_WAITING, 0
    )
    detail = "  ".join(
        f"{STATUS_LABEL[etat][0]} {comptes[etat]}"
        for etat in STATUS_LABEL
        if comptes.get(etat)
    )
    return (
        f"🗂 {len(statuses)} {t('database(s) in the batch')}"
        f" · {en_cours} {t('in progress')} — {detail}"
    )


def checked_targets(entries, statuses, checked, current, finished):
    """Les entrées sur lesquelles « Arrêter » ou « Nettoyer » agit.

    `checked` : les sessions cochées ; `current` : la session choisie.
    Avec des cases cochées, ce sont elles ; sans, la ligne choisie, comme
    avant les cases. `finished` garde les migrations arrêtées (nettoyer),
    sinon celles qui tournent encore (arrêter). Rend [entrée], dans
    l'ordre du tableau.
    """
    sessions = set(checked) if checked else {current}
    return [
        e
        for e, st in zip(entries, statuses)
        if e["session"] in sessions
        and (st["status"] in migration_batch.FINISHED) == finished
    ]


def resource_line(res, est=None):
    """Le bandeau des ressources : mémoire, cœurs, charge, disque, et ce
    que le lot demande quand `est` (migration_batch.estimate) est donné."""
    size = migration_batch.human_size
    charge = "?" if res.get("load1") is None else f"{res['load1']:.2f}"
    ligne = (
        f"{t('Memory')} {size(res.get('mem_available'))}"
        f" / {size(res.get('mem_total'))}"
        f"  ·  {res.get('cpus')} {t('cores')}"
        f"  ·  {t('load')} {charge}"
        f"  ·  {t('free disk')} {size(res.get('disk_free'))}"
    )
    if est is not None:
        ligne += (
            f"\n{t('Estimated need of the batch')} :"
            f" {t('memory')} {size(est['ram_needed'])}"
            f"  ·  {t('disk')} {size(est['disk_needed'])}"
        )
    return ligne


def messages_text(errors, warnings):
    """Les erreurs (⛔, bloquent le départ) puis les avertissements (⚠),
    sous une ligne qui les compte : la zone défile, le total dit s'il en
    reste plus bas."""
    lignes = [f"⛔ {e}" for e in errors] + [f"⚠ {w}" for w in warnings]
    if not lignes:
        return ""
    total = (
        f"⛔ {len(errors)} {t('error(s)')} · ⚠ {len(warnings)}"
        f" {t('warning(s)')}"
    )
    if len(lignes) > 1:
        total += f"  ({t('scroll to read them all')})"
    return "\n".join([total, *lignes])


def cli_preset(rows):
    """Les préréglages de « Continuer en CLI » : la ligne unique du tableau,
    ou {} sans ligne. Plus d'une ligne : None, la ligne de commande ne
    migre qu'une base à la fois dans ce checkout."""
    if not rows:
        return {}
    if len(rows) > 1:
        return None
    row = rows[0]
    preset = {
        "file": row["file"],
        "auto": bool(row.get("auto")),
        "neutralize": not row.get("production"),
    }
    if row.get("database"):
        preset["database"] = row["database"]
    if row.get("target"):
        preset["target"] = row["target"]
    return preset


def zip_files(chemin):
    """Les sauvegardes .zip que désigne chemin : lui-même s'il est un
    fichier, celles de premier niveau s'il est un dossier."""
    chemin = os.path.abspath(os.path.expanduser(chemin))
    if os.path.isdir(chemin):
        return sorted(
            os.path.join(chemin, nom)
            for nom in os.listdir(chemin)
            if nom.lower().endswith(".zip")
            and os.path.isfile(os.path.join(chemin, nom))
        )
    return [chemin] if os.path.isfile(chemin) else []


def problem_cell(problemes):
    """La cellule « Problème détecté » : vide tant que le détecteur
    (migration_problems.update) n'a relevé aucune erreur ni aucun
    avertissement inconnu, sinon « ⚠ » et leurs nombres."""
    if not migration_problems.detected(problemes):
        return ""
    resume = migration_problems.summary(problemes)
    parties = []
    if resume["errors"]:
        parties.append(f"{resume['errors']} {t('error(s)')}")
    if resume["warnings"]:
        parties.append(f"{resume['warnings']} {t('warning(s)')}")
    return "⚠ " + " · ".join(parties)


def status_cells(entry, st, tps=None, problemes=None):
    """Les cellules d'une ligne du tableau de bord : base, état, problème
    détecté, durée, étape. L'état est celui de la session seule ; les
    problèmes relevés dans son journal ont leur colonne (problem_cell).
    tps est le dict de migration_batch.timing, ou None ; la durée est
    alors vide."""
    icone, libelle = STATUS_LABEL.get(st["status"], ("?", st["status"]))
    etat = f"{icone} {t(libelle)}"
    if st["status"] == migration_batch.STATUS_FAILED:
        etat += f" ({st.get('exit_status')})"
    duree = migration_batch.human_duration(tps and tps["seconds"])
    return (
        entry["database"],
        etat,
        problem_cell(problemes),
        duree,
        st.get("step") or "",
    )


def _clock(epoch, date=True):
    """Une heure locale lisible, avec ou sans sa date."""
    forme = "%Y-%m-%d %H:%M:%S" if date else "%H:%M:%S"
    return datetime.datetime.fromtimestamp(epoch).strftime(forme)


def duration_line(tps):
    """La ligne de durée de la migration choisie, "" sans tps.

    En cours : « ⏱ Elapsed: 12 min 05 s (started …) », qui avance à chaque
    rafraîchissement. Finie : « ⏱ Duration: 1 h 23 min (début → fin) » ;
    la date de la fin ne se répète que si elle diffère de celle du début.
    Fin inconnue : seul le départ est dit.
    """
    if not tps:
        return ""
    debut = _clock(tps["start"])
    if tps["live"]:
        duree = migration_batch.human_duration(tps["seconds"])
        return f"⏱ {t('Elapsed')}: {duree} ({t('started')} {debut})"
    if tps["end"] is None:
        return f"⏱ {t('started')} {debut}"
    jour = datetime.date.fromtimestamp
    meme_jour = jour(tps["start"]) == jour(tps["end"])
    fin = _clock(tps["end"], date=not meme_jour)
    duree = migration_batch.human_duration(tps["seconds"])
    return f"⏱ {t('Duration')}: {duree} ({debut} → {fin})"


def read_progression(entry):
    """La progression du checkout de la migration, ou None."""
    if not entry.get("worktree"):
        return None
    return migration_status.read(
        migration_state.progression_path(entry["worktree"])
    )


def state_text(dct):
    """L'onglet « État » : l'en-tête de la migration et le détail de sa
    dernière étape, tels que les rend migration_status_tui."""
    if not dct:
        return t("Nothing to show yet.")
    lst = migration_status_tui.rows(dct)
    etapes = [r for r in lst if r["kind"] == "step"]
    ligne = etapes[-1] if etapes else (lst[-1] if lst else None)
    return (
        migration_status_tui.head_text(dct)
        + "\n\n"
        + migration_status_tui.pane_text(dct, ligne, colour=True)
    )


# Ordre d'affichage et libellé des situations d'un module manquant.
MODULE_SITUATION = [
    ("source", "No code from the source: code to provide"),
    ("failed", "Reinstall failed"),
    ("blocked", "Reinstall blocked"),
    ("not_loaded", "Reinstalled but not loaded"),
    ("hop", "No code at the current hop"),
    ("no_code_at_target", "No code at the target: removed"),
    ("pending", "To reinstall at the target"),
    ("updated", "Reinstalled, updated"),
    ("ok", "Reinstalled"),
]


def missing_module_rows(progression):
    """Les modules qu'une migration a trouvés sans code, d'après sa
    progression : [{module, situation, removed_at, reason, reinstalled_at,
    detail}], dans l'ordre de MODULE_SITUATION.

    lst_module_missing : installés sans code dès la source — du code
    propre au client qu'il faut fournir, le plus souvent ;
    state_4_lst_module_missing : sans code au palier en cours ;
    modules_reinstalled : chaque module retiré en chemin, avec son motif et
    ce qu'il est devenu à la cible."""
    dct = progression or {}
    lignes = {}
    for module, entree in (dct.get("modules_reinstalled") or {}).items():
        lignes[module] = {
            "module": module,
            "situation": entree.get("status") or "",
            "removed_at": entree.get("removed_at") or "",
            "reason": entree.get("reason") or "",
            "reinstalled_at": entree.get("reinstalled_at") or "",
            "detail": entree.get("detail") or "",
        }
    for cle, situation in (
        ("state_4_lst_module_missing", "hop"),
        ("lst_module_missing", "source"),
    ):
        for module in dct.get(cle) or []:
            ligne = lignes.setdefault(
                module,
                {
                    "module": module,
                    "removed_at": "",
                    "reason": "",
                    "reinstalled_at": "",
                    "detail": "",
                },
            )
            ligne["situation"] = situation
    ordre = {cle: i for i, (cle, _l) in enumerate(MODULE_SITUATION)}
    return sorted(
        lignes.values(),
        key=lambda l: (ordre.get(l["situation"], len(ordre)), l["module"]),
    )


def module_situation_label(situation):
    return t(dict(MODULE_SITUATION).get(situation, situation or "?"))


def log_tail(chemin, lines=CAPTURE_LINES):
    """La fin du journal d'une session, sans ses séquences de terminal."""
    try:
        with open(chemin, encoding="utf-8", errors="replace") as fichier:
            texte = fichier.read()
    except (OSError, TypeError):
        return ""
    return "\n".join(_ANSI.sub("", texte).splitlines()[-lines:])


def output_text(entry):
    """La sortie de la session : l'écran tmux tant qu'elle existe, la fin
    de son journal ensuite."""
    if tmux_session.exists(entry["session"]):
        return tmux_session.capture(entry["session"], CAPTURE_LINES)
    return log_tail(entry.get("log"))


def resume_here_entry(principal=None, auto=False):
    """L'entrée du tableau pour reprendre la migration du checkout
    principal dans une session tmux, ou None sans progression."""
    principal = worktree_checkout.main_root(principal or ".")
    dct = migration_status.read(migration_state.progression_path(principal))
    if not dct:
        return None
    database = dct.get("config_database_name") or os.path.basename(principal)
    row = {
        "database": database,
        "file": dct.get("migration_file") or principal,
        "target": dct.get("target_odoo_version") or "",
        "auto": bool(auto),
    }
    item = {
        "session": tmux_session.session_name(database),
        "cwd": principal,
        "worktree_name": None,
    }
    entry = migration_batch.new_entry(row, item, principal)
    entry["resume"] = True
    return entry


def resume_argv(principal):
    """`./todo.sh migration` qui reprend la progression où elle s'est
    arrêtée ; l'auto-exécution suit le drapeau de la session."""
    return [
        os.path.join(principal, "todo.sh"),
        "migration",
        "--resume",
        "c",
        "--ui",
        "cli",
    ]


def launch_resume_here(principal=None, auto=False):
    """Démarre la reprise du principal dans une session tmux et l'inscrit
    au tableau ; rend l'entrée. Une session du même nom qui tourne encore
    est rendue telle quelle, sans rien relancer ; une session finie
    (panneau mort) est retirée puis la reprise repart. BatchError quand
    tmux refuse la session."""
    principal = worktree_checkout.main_root(principal or ".")
    entry = resume_here_entry(principal, auto)
    if entry is None:
        return None
    if migration_batch.session_running(entry["session"]):
        connue = [
            e
            for e in migration_batch.load(principal)
            if e["session"] == entry["session"]
        ]
        return connue[0] if connue else entry
    migration_batch.release_session(entry["session"], principal)
    return migration_batch.start_session(
        entry, resume_argv(principal), principal
    )


def first_here_default():
    """La préférence migration_batch_first_here (False sans préférences)."""
    try:
        from script.todo import todo_prefs

        return bool(todo_prefs.get("migration_batch_first_here"))
    except Exception:  # pragma: no cover - préférences illisibles
        return False


def clamp_width(value, total=None):
    """La largeur `value` du volet latéral, bornée : jamais sous PANE_MIN,
    et, quand `total` (la largeur que se partagent les deux volets) est
    connu et positif, jamais au point de laisser moins de MAIN_MIN au
    volet principal. `total` vaut 0 tant que l'écran n'est pas rendu : seul
    le plancher s'applique alors."""
    largeur = max(PANE_MIN, int(value))
    if total and total > 0:
        largeur = min(largeur, max(PANE_MIN, total - MAIN_MIN))
    return largeur


def _pane_prefs():
    """Le dict de la préférence PANE_PREF, copié ; {} s'il est absent,
    d'un autre type, ou si les préférences sont illisibles."""
    try:
        from script.todo import todo_prefs

        valeur = todo_prefs.get(PANE_PREF)
    except Exception:  # pragma: no cover - préférences illisibles
        return {}
    return dict(valeur) if isinstance(valeur, dict) else {}


def stored_width(screen):
    """La largeur gardée du volet latéral de `screen` (« prepare » ou
    « dashboard »), ou sa largeur par défaut. Une valeur qui n'est pas un
    entier positif (un booléen en est un pour Python) est ignorée."""
    valeur = _pane_prefs().get(screen)
    if isinstance(valeur, int) and not isinstance(valeur, bool) and valeur > 0:
        return valeur
    return PANE_DEFAULT[screen]


def store_width(screen, width):
    """Garde la largeur du volet de `screen` ; None ou la largeur par
    défaut retirent l'entrée. Une préférence impossible à écrire ne lève
    pas : la largeur vaut alors pour cette session seulement."""
    dct = _pane_prefs()
    if width is None or width == PANE_DEFAULT[screen]:
        dct.pop(screen, None)
    else:
        dct[screen] = int(width)
    try:
        from script.todo import todo_prefs

        todo_prefs.set(PANE_PREF, dct)
    except Exception:  # pragma: no cover - disque plein, dossier refusé
        pass


def next_waiting(entries, statuses, session):
    """La session suivante, après `session` et en bouclant, qui attend une
    réponse ; celle-ci même si elle est la seule ; None si aucune."""
    sessions = [e["session"] for e in entries]
    attente = [
        i
        for i, st in enumerate(statuses)
        if st["status"] == migration_batch.STATUS_WAITING
    ]
    if not attente:
        return None
    courant = sessions.index(session) if session in sessions else -1
    suivantes = [i for i in attente if i > courant]
    return sessions[(suivantes or attente)[0]]


def matches_filter(entry, texte):
    """Vrai quand le nom de base de `entry` contient `texte`, sans égard à
    la casse ; un filtre vide garde tout."""
    texte = (texte or "").strip().lower()
    return not texte or texte in (entry.get("database") or "").lower()


def report_path(entry, principal):
    """Le rapport HTML de la migration de `entry` : là où
    report_migration.default_output l'écrit, relatif au checkout où la
    migration tourne (son checkout de travail, ou le principal).

    La base du lot est nommée sans suffixe, et le rapport l'est sous le nom
    que l'étape 1 lui donne, `<base>_neutralize` : ce chemin est pris quand
    son rapport existe, le nom nu sinon."""
    racine = entry.get("worktree") or principal
    noms = [entry["database"]]
    if not entry["database"].endswith("_neutralize"):
        noms.insert(0, f"{entry['database']}_neutralize")
    chemins = [
        os.path.join(
            racine,
            "private",
            "odoo",
            "migration",
            nom,
            "report_migration",
            "index.html",
        )
        for nom in noms
    ]
    return next((c for c in chemins if os.path.isfile(c)), chemins[-1])


def pager_argv(chemin):
    """La commande qui ouvre le journal `chemin` dans un pager, à la fin :
    `less -R +G` (garde les couleurs), sinon `more` ; None sans l'un ni
    l'autre."""
    if shutil.which("less"):
        return ["less", "-R", "+G", chemin]
    if shutil.which("more"):
        return ["more", chemin]
    return None


# --- Application Textual ----------------------------------------------------

CSS = """
#resources { height: auto; padding: 0 1; background: $panel; }
#prep_body { height: 1fr; }
#picker { border-right: solid $accent; }
#path { margin: 0 0 1 0; }
#right { width: 1fr; }
#rows { height: 1fr; min-height: 6; }
#edit, #options, #prep_buttons, #dash_buttons, #answer_bar {
    height: auto;
}
#edit Input { width: 1fr; }
#edit Select { width: 16; }
#messages_scroll { height: auto; max-height: 10; }
#messages { height: auto; padding: 0 1; }
#dash_body { height: 1fr; }
#side { height: 100%; border-right: solid $accent; }
#entries { height: 1fr; }
#count { margin: 0 0 1 0; }
#check_bar { height: auto; margin: 0 0 1 0; }
#check_bar Button { min-width: 8; margin: 0 1 0 0; }
#filter { display: none; }
#filter.shown { display: block; }
#main { width: 1fr; }
#modes { height: auto; color: $text-muted; padding: 0 1; }
.fullscreen .side_pane, .fullscreen .chrome { display: none; }
#tabs { height: 1fr; }
#tabs TabPane { height: 1fr; padding: 0; }
#out_scroll, #state_scroll { height: 1fr; }
#prompt { height: auto; color: $warning; padding: 0 1; }
#elapsed { height: auto; padding: 0 1; }
#answer { width: 1fr; }
#hint { height: auto; color: $text-muted; padding: 0 1; }
#confirm { width: 60; height: auto; padding: 1 2; border: thick $error;
    background: $surface; }
ConfirmScreen { align: center middle; }
HelpScreen { align: center middle; }
#problems_view, #views_view, #modules_view { height: 1fr; }
#view_rows { height: 2fr; }
#view_bar { height: auto; }
#view_bar Button { min-width: 8; margin: 0 1 0 0; }
#view_bar Select { width: 22; }
#view_scroll { height: 3fr; }
#module_rows { height: 1fr; }
#problem_head { height: auto; }
#problem_rows { height: 1fr; }
#problem_detail { height: auto; max-height: 8; padding: 1 0 0 0; }
#help { width: 84; max-width: 100%; height: 90%; padding: 1 2;
    border: thick $accent; background: $surface; }
#help_body { height: 1fr; }
#help_close { height: auto; color: $text-muted; padding: 1 0 0 0; }
"""

# GÉNÉRÉ depuis les constantes, jamais recopié : une largeur en dur ici
# dériverait du jour où PANE_DEFAULT change, et « 0 » ne ramènerait plus à
# la largeur que dessine la feuille de style. Le volet principal n'a PAS de
# min-width : elle le pousserait au-delà du bord droit quand le volet latéral
# et elle dépassent le terminal. Son plancher, MAIN_MIN, vient de
# clamp_width, appliqué au rendu et à chaque redimensionnement.
_PANE_CSS = f"""
#picker {{ width: {PANE_DEFAULT["prepare"]}; }}
#side {{ width: {PANE_DEFAULT["dashboard"]}; }}
"""


def build_app(pending, principal=None):
    """L'application, sans la lancer. Textual est importé ici : le module
    reste importable, et ses fonctions testables, sans lui."""
    from rich.text import Text
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical, VerticalScroll
    from textual.screen import ModalScreen, Screen
    from textual.widgets import (
        Button,
        Checkbox,
        DataTable,
        DirectoryTree,
        Footer,
        Header,
        Input,
        Select,
        Static,
        TabbedContent,
        TabPane,
    )

    principal = worktree_checkout.main_root(principal or ".")

    class ZipTree(DirectoryTree):
        """Arbre des sauvegardes : dossiers et .zip seulement ; espace sur
        un zip le coche ou le décoche, sur un dossier l'ouvre."""

        def filter_paths(self, paths):
            return [
                p
                for p in paths
                if not p.name.startswith(".")
                and (p.is_dir() or p.suffix.lower() == ".zip")
            ]

        def action_toggle_node(self):
            node = self.cursor_node
            chemin = getattr(getattr(node, "data", None), "path", None)
            if chemin is not None and chemin.is_file():
                self.screen.toggle_file(str(chemin))
                return
            super().action_toggle_node()

    class ConfirmScreen(ModalScreen):
        """Une question oui/non ; dismiss(True) sur « Oui »."""

        def __init__(self, question, yes=None, no=None):
            super().__init__()
            self.question = question
            self.yes = yes or t("Yes, stop it")
            self.no = no or t("No, keep it running")

        def compose(self) -> ComposeResult:
            with Vertical(id="confirm"):
                yield Static(self.question)
                with Horizontal():
                    yield Button(self.yes, variant="error", id="c_yes")
                    yield Button(self.no, variant="primary", id="c_no")

        def on_button_pressed(self, event) -> None:
            event.stop()
            self.dismiss(event.button.id == "c_yes")

    class HelpScreen(ModalScreen):
        """Touche h : les raccourcis de l'écran qui l'ouvre, par groupe.

        `groups` est une liste de (titre, [(touches, description)]),
        engendrée depuis les BINDINGS de l'écran (PaneScreen.help_groups) :
        une liste recopiée à la main dériverait à la première touche
        ajoutée. Un second h ne rouvre rien : sous un écran modal, Textual
        ne consulte plus les liaisons sans priorité des écrans dessous.
        """

        BINDINGS = [
            Binding("escape,h,q", "close_help", t("Close"), show=False),
        ]

        def __init__(self, title, groups):
            super().__init__()
            self.title_text = title
            self.groups = groups

        def compose(self) -> ComposeResult:
            from rich.table import Table

            table = Table.grid(padding=(0, 2))
            table.add_column(style="bold", no_wrap=True)
            table.add_column()
            for titre, lignes in self.groups:
                table.add_row(Text(titre, style="underline"), "")
                for touches, description in lignes:
                    table.add_row(touches, Text(description))
                table.add_row("", "")
            with Vertical(id="help"):
                yield Static(Text(self.title_text, style="bold"))
                with VerticalScroll(id="help_body"):
                    yield Static(table, id="help_keys")
                # Hors du bloc qui défile : la façon de sortir et la règle
                # des champs de saisie restent visibles sans défiler.
                yield Static(
                    Text(
                        t("Escape, h or q closes this help.")
                        + "\n"
                        + t(
                            "In a text field, letters are typed into it:"
                            " leave the field (Tab or a click) to use"
                            " them as shortcuts."
                        )
                    ),
                    id="help_close",
                )

        def action_close_help(self):
            self.dismiss(None)

    class ProblemsView(Vertical):
        """L'onglet « Problèmes » du tableau de bord : ce que le détecteur
        a relevé dans le journal de la migration choisie, une ligne par
        signature, dans l'ordre des étapes. Le détail de la ligne sous le
        curseur — les étapes où elle revient, un exemple, la raison quand
        elle est connue — s'affiche dessous.

        show() est appelé à chaque rafraîchissement du tableau de bord : le
        tableau ne se reconstruit que si la migration ou ses problèmes ont
        changé, et le curseur garde sa ligne tant que la migration est la
        même."""

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.items = []
            self.empreinte = None
            self.database = None

        def compose(self) -> ComposeResult:
            yield Static("", id="problem_head")
            yield DataTable(id="problem_rows", cursor_type="row")
            yield Static("", id="problem_detail")
            yield Static("", id="problem_log")

        def on_mount(self) -> None:
            self.query_one("#problem_rows", DataTable).add_columns(
                t("Step"), t("Severity"), t("Count"), t("Signature")
            )

        def show(self, database, etat, log_path):
            """Affiche les problèmes de database ; etat est celui du
            détecteur (migration_problems.update), None tant que le
            journal n'a pas encore été lu."""
            items = migration_problems.problems(etat)
            empreinte = (
                database,
                etat is None,
                tuple(
                    (i.get("signature"), i.get("count"), i.get("known"))
                    for i in items
                ),
            )
            if empreinte == self.empreinte:
                return
            meme_base = database == self.database
            self.empreinte = empreinte
            self.database = database
            self.items = items
            table = self.query_one("#problem_rows", DataTable)
            garde = table.cursor_row if meme_base else 0
            with table.prevent(DataTable.RowHighlighted):
                table.clear()
                for item in items:
                    gravite = (
                        f"✓ {t('known')}"
                        if item.get("known")
                        else ("❌ " if item["severity"] == "error" else "⚠ ")
                        + t(item["severity"])
                    )
                    table.add_row(
                        item.get("step") or "-",
                        gravite,
                        str(item.get("count", 0)),
                        item.get("signature", ""),
                    )
                if items:
                    table.move_cursor(row=max(0, min(garde, len(items) - 1)))
            tete = self.query_one("#problem_head", Static)
            if database is None:
                tete.update("")
            elif etat is None:
                tete.update(Text(t("Reading the log…"), style="dim"))
            else:
                resume = migration_problems.summary(etat)
                ecartes = sum((etat.get("dropped") or {}).values())
                tete.update(
                    Text(
                        f"{t('Problems detected')} — {database} : "
                        f"{resume['errors']} {t('error(s)')}, "
                        f"{resume['warnings']} {t('warning(s)')}, "
                        f"{resume['known']} {t('known')}"
                        + (
                            f" — {ecartes} {t('more not listed (limit reached)')}"
                            if ecartes
                            else ""
                        ),
                        style="bold",
                    )
                )
            self.query_one("#problem_log", Static).update(
                Text(f"{t('Log')} : {log_path}", style="dim")
                if log_path
                else ""
            )
            if items:
                self.show_detail(table.cursor_row)
            else:
                self.query_one("#problem_detail", Static).update(
                    t("Nothing detected in this migration's log.")
                    if etat is not None
                    else ""
                )

        def show_detail(self, index):
            if not 0 <= index < len(self.items):
                return
            item = self.items[index]
            lignes = [
                f"{t('Steps')} : {', '.join(s or '-' for s in item.get('steps', []))}",
                f"{t('Example')} : {item.get('sample', '')}",
            ]
            if item.get("known"):
                lignes.append(f"{t('Known')} : {item['known']}")
            self.query_one("#problem_detail", Static).update(
                Text("\n".join(lignes))
            )

        def on_data_table_row_highlighted(self, event) -> None:
            if event.data_table.id == "problem_rows":
                event.stop()
                self.show_detail(event.cursor_row)

    class ViewsView(Vertical):
        """L'onglet « Vues modifiées » : les copies COW de site de la
        migration choisie (migration_views.timeline), une ligne par clé et
        par site, avec le palier où elle a été touchée la première fois.

        Sous la liste, la vue sous le curseur, au choix : son contenu, sa
        différence avec la vue standard de même clé, ou son historique —
        chaque changement d'un instantané au suivant, avec le diff de son
        arch. Le menu choisit l'instantané montré, le dernier par défaut."""

        MODES = ("arch", "diff", "history")

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.items = []
            self.etapes = []
            self.empreinte = None
            self.racines = [principal]
            self.mode = "diff"
            self.label = None

        def compose(self) -> ComposeResult:
            yield Static("", id="views_head")
            yield DataTable(id="view_rows", cursor_type="row")
            with Horizontal(id="view_bar"):
                yield Button(t("Content"), id="b_view_arch")
                yield Button(t("Difference with the standard"), id="b_view_diff")
                yield Button(t("History"), id="b_view_history")
                yield Select([], prompt=t("Snapshot"), id="view_label")
            with VerticalScroll(id="view_scroll"):
                yield Static("", id="view_detail")

        def on_mount(self) -> None:
            self.query_one("#view_rows", DataTable).add_columns(
                t("View"), t("Website"), t("At the end"), t("First impact"),
                t("Changes"),
            )

        def show(self, database, worktree):
            """Relit les instantanés de database quand ils ont changé."""
            fichiers = (
                migration_views.snapshot_files(database, principal)
                if database
                else []
            )
            empreinte = (
                database,
                tuple(
                    (c, os.path.getmtime(c))
                    for _v, _p, c in fichiers
                    if os.path.exists(c)
                ),
            )
            if empreinte == self.empreinte:
                return
            meme_base = self.empreinte and self.empreinte[0] == database
            self.empreinte = empreinte
            self.racines = [r for r in (worktree, principal) if r]
            self.items, self.etapes = (
                migration_views.timeline(database, principal)
                if database
                else ([], [])
            )
            table = self.query_one("#view_rows", DataTable)
            garde = table.cursor_row if meme_base else 0
            with table.prevent(DataTable.RowHighlighted):
                table.clear()
                for item in self.items:
                    if item["present_at_end"]:
                        fin = (
                            f"🗄 {t('archived')}"
                            if (item["last"][1].get("key") or "").startswith(
                                migration_views.ARCHIVE_PREFIX
                            )
                            else f"✅ {t('present')}"
                        )
                    else:
                        fin = f"❌ {t('disappeared')}"
                    table.add_row(
                        item["key"],
                        item["website_id"],
                        fin,
                        item["first_impact"] or "-",
                        str(len(item["events"])),
                    )
                if self.items:
                    table.move_cursor(
                        row=max(0, min(garde, len(self.items) - 1))
                    )
            tete = self.query_one("#views_head", Static)
            if not database:
                tete.update("")
            elif not self.etapes:
                tete.update(
                    Text(
                        t("No website copy snapshot for this migration yet."),
                        style="dim",
                    )
                )
            else:
                touchees = sum(1 for i in self.items if i["events"])
                tete.update(
                    Text(
                        f"{len(self.items)} {t('modified view(s)')} · "
                        f"{touchees} {t('touched by the migration')} · "
                        f"{t('snapshots')} "
                        + ", ".join(
                            migration_views.label(v, p) for v, p in self.etapes
                        ),
                        style="bold",
                    )
                )
            self.show_detail()

        def current(self):
            index = self.query_one("#view_rows", DataTable).cursor_row
            if 0 <= index < len(self.items):
                return self.items[index]
            return None

        def fill_labels(self, item):
            """Le menu des instantanés où la vue existe ; garde le choix
            s'il y figure encore, sinon le dernier."""
            choix = self.query_one("#view_label", Select)
            labels = [
                migration_views.label(v, p)
                for v, p in self.etapes
                if item and item["states"].get(migration_views.label(v, p))
            ]
            if self.label not in labels:
                self.label = labels[-1] if labels else None
            with choix.prevent(Select.Changed):
                choix.set_options([(l, l) for l in labels])
                if self.label:
                    choix.value = self.label

        def show_detail(self):
            item = self.current()
            self.fill_labels(item)
            detail = self.query_one("#view_detail", Static)
            if item is None or self.label is None:
                detail.update("")
                return
            vue = item["states"][self.label]
            if self.mode == "arch":
                texte = Text(
                    f"{item['key']} — {self.label} (id {vue.get('id')})\n\n",
                    style="bold",
                )
                texte.append(
                    "\n".join(
                        migration_views.pretty_lines(vue.get("arch_db"))
                    )
                )
            elif self.mode == "diff":
                version = migration_views.odoo_version(self.label)
                std, origine = migration_views.standard_arch(
                    vue, version, self.racines
                )
                texte = Text(
                    f"{item['key']} — {self.label} — {t('standard')} :"
                    f" {origine}\n\n",
                    style="bold",
                )
                if std is None:
                    texte.append(
                        t("No standard view to compare: the whole content is"
                          " the site's own.")
                    )
                else:
                    diff_text(
                        texte,
                        migration_views.diff_lines(
                            std,
                            vue.get("arch_db"),
                            t("standard"),
                            f"{t('copy')} {self.label}",
                        ),
                        t("Identical to the standard view."),
                    )
            else:
                texte = Text(f"{item['key']}\n\n", style="bold")
                if not item["events"]:
                    texte.append(t("Untouched by the migration."))
                for ev in item["events"]:
                    texte.append(
                        f"● {ev['when']} ({ev['label']}) : {ev['change']}\n",
                        style="bold yellow",
                    )
                    avant, apres = ev["before"], ev["after"]
                    if avant and apres and (
                        avant.get("arch_md5") != apres.get("arch_md5")
                    ):
                        diff_text(
                            texte,
                            migration_views.diff_lines(
                                avant.get("arch_db"),
                                apres.get("arch_db"),
                                t("before"),
                                t("after"),
                            )[:120],
                            "",
                        )
                    texte.append("\n")
            detail.update(texte)

        def on_data_table_row_highlighted(self, event) -> None:
            if event.data_table.id == "view_rows":
                event.stop()
                self.show_detail()

        def on_button_pressed(self, event) -> None:
            modes = {
                "b_view_arch": "arch",
                "b_view_diff": "diff",
                "b_view_history": "history",
            }
            if event.button.id in modes:
                event.stop()
                self.mode = modes[event.button.id]
                self.show_detail()

        def on_select_changed(self, event) -> None:
            if event.select.id == "view_label":
                event.stop()
                if event.value != Select.BLANK:
                    self.label = event.value
                    self.show_detail()

    def diff_text(texte, lignes, vide):
        """Ajoute un diff unifié coloré à texte (rich.Text)."""
        if not lignes:
            texte.append(vide)
            return
        for ligne in lignes:
            if ligne.startswith(("+++", "---")):
                style = "bold"
            elif ligne.startswith("+"):
                style = "green"
            elif ligne.startswith("-"):
                style = "red"
            elif ligne.startswith("@@"):
                style = "cyan"
            else:
                style = ""
            texte.append(ligne + "\n", style=style)

    class ModulesView(Vertical):
        """L'onglet « Modules manquants » : les modules que la migration
        choisie a trouvés sans code (missing_module_rows), ceux qu'il faut
        fournir en tête."""

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.empreinte = None

        def compose(self) -> ComposeResult:
            yield Static("", id="modules_head")
            yield DataTable(id="module_rows", cursor_type="row")

        def on_mount(self) -> None:
            self.query_one("#module_rows", DataTable).add_columns(
                t("Module"), t("Situation"), t("Removed at"), t("Reason"),
                t("Reinstalled at"),
            )

        def show(self, progression, has_entry=True):
            lignes = missing_module_rows(progression)
            empreinte = (has_entry, tuple(tuple(l.values()) for l in lignes))
            if empreinte == self.empreinte:
                return
            self.empreinte = empreinte
            table = self.query_one("#module_rows", DataTable)
            with table.prevent(DataTable.RowHighlighted):
                table.clear()
                for l in lignes:
                    marque = {"source": "🔒 ", "failed": "❌ "}.get(
                        l["situation"], ""
                    )
                    table.add_row(
                        l["module"],
                        marque + module_situation_label(l["situation"]),
                        l["removed_at"],
                        l["reason"],
                        l["reinstalled_at"] or l["detail"],
                    )
            tete = self.query_one("#modules_head", Static)
            if not has_entry:
                tete.update("")
                return
            if progression is None:
                tete.update(Text(t("No progression for this migration."), style="dim"))
                return
            source = [l["module"] for l in lignes if l["situation"] == "source"]
            sans_code = sum(
                1 for l in lignes if l["situation"] == "no_code_at_target"
            )
            texte = Text()
            if source:
                texte.append(
                    f"🔒 {len(source)} {t('module(s) without code from the source: their code must be provided')}"
                    f" — {', '.join(source)}\n",
                    style="bold red",
                )
            texte.append(
                f"{len(lignes)} {t('module(s) without code during the migration')}"
                f" · {sans_code} {t('removed for lack of code at the target')}",
                style="bold",
            )
            tete.update(texte)

        def on_data_table_row_highlighted(self, event) -> None:
            if event.data_table.id == "module_rows":
                event.stop()

    class PaneScreen(Screen):
        """Ce que les deux écrans partagent : l'aide (h), la largeur du
        volet latéral (+, -, 0, gardée dans les préférences) et le plein
        écran du volet principal (z).

        Chaque sous-classe nomme PANE_KEY (« prepare » ou « dashboard »,
        la clé de PANE_DEFAULT et de la préférence), PANE_ID (le volet
        latéral, classe CSS « side_pane ») et BODY_ID (le conteneur que les
        deux volets se partagent), et HELP_GROUPS : (titre, [actions]).
        Le plein écran est la classe « fullscreen » de l'écran : elle
        masque `.side_pane` et `.chrome` (bandeaux et boutons).

        Les lettres sont liées SANS priority=True : avec la priorité,
        Textual les chercherait aussi sous un écran modal (h rouvrirait
        l'aide par-dessus elle-même, z basculerait sous une confirmation).
        Sans elle, un champ de saisie focalisé garde ses caractères
        imprimables (Input.check_consume_key retire leurs liaisons de la
        chaîne), et taper une réponse ne déclenche aucune action.
        Échap n'est PAS liée ici : chaque écran la garde pour sa sortie,
        et sa méthode quitte d'abord le plein écran (leave_fullscreen).
        """

        PANE_KEY = ""
        PANE_ID = ""
        BODY_ID = ""
        HELP_GROUPS = []
        # Le widget qui reçoit le focus en entrant en plein écran
        # (main_focus, MAIN_FOCUS par défaut) et en en sortant
        # (SIDE_FOCUS). Aucun des deux ne garde les lettres : un champ de
        # saisie les avalerait, et z ne rendrait plus la main.
        MAIN_FOCUS = ""
        SIDE_FOCUS = ""

        # h EN PREMIER : le pied d'écran montre les liaisons dans l'ordre,
        # et c'est elle qui explique les autres quand la place manque.
        BINDINGS = [
            Binding("h", "show_help", t("Help")),
            Binding("plus", "grow_pane", t("Widen the side pane")),
            Binding("minus", "shrink_pane", t("Narrow the side pane")),
            Binding(
                "0",
                "reset_pane",
                t("Default width of the side pane"),
                show=False,
            ),
            Binding("z", "toggle_fullscreen", t("Full screen")),
        ]

        def __init__(self):
            super().__init__()
            # pane_wanted : la largeur demandée (préférence, +, -), bornée
            # par le seul plancher. pane_width : celle qui est posée, bornée
            # aussi par le terminal. Un terminal rétréci puis rélargi
            # retrouve ainsi la largeur demandée.
            self.pane_wanted = stored_width(self.PANE_KEY)
            self.pane_width = self.pane_wanted

        def apply_stored_width(self):
            """Pose la largeur gardée à l'ouverture de l'écran, puis la
            borne au premier rendu, quand la largeur du conteneur est
            connue : une largeur gardée sur un terminal plus large ne
            masque pas le volet principal."""
            self.query_one(self.PANE_ID).styles.width = self.pane_width
            self.call_after_refresh(self.fit_pane_width)

        def fit_pane_width(self):
            """Borne la largeur demandée sur la largeur actuelle du
            conteneur, sans toucher à la préférence."""
            self.set_pane_width(self.pane_wanted, persist=False)

        def on_resize(self, event) -> None:
            self.call_after_refresh(self.fit_pane_width)

        # -- volet latéral ---------------------------------------------- #
        def set_pane_width(self, largeur, persist=True):
            """Pose la largeur du volet latéral, bornée par clamp_width sur
            la largeur actuelle du conteneur ; la garde si `persist`."""
            total = self.query_one(self.BODY_ID).size.width
            self.pane_wanted = clamp_width(largeur)
            self.pane_width = clamp_width(largeur, total)
            self.query_one(self.PANE_ID).styles.width = self.pane_width
            if persist:
                self.pane_wanted = self.pane_width
                store_width(self.PANE_KEY, self.pane_width)

        def action_grow_pane(self):
            self.set_pane_width(self.pane_width + PANE_STEP)

        def action_shrink_pane(self):
            self.set_pane_width(self.pane_width - PANE_STEP)

        def action_reset_pane(self):
            self.set_pane_width(PANE_DEFAULT[self.PANE_KEY], persist=False)
            store_width(self.PANE_KEY, None)

        # -- plein écran ------------------------------------------------ #
        def action_toggle_fullscreen(self):
            if self.leave_fullscreen():
                return
            self.add_class("fullscreen")
            # Le focus quitte le volet masqué : Textual le donnerait sinon
            # au premier widget focalisable restant, un champ de saisie
            # masqué lui aussi, où les lettres suivantes se taperaient.
            focus = self.focused
            volet = self.query_one(self.PANE_ID)
            if focus is None or volet in focus.ancestors_with_self:
                self.query_one(self.main_focus()).focus()

        def main_focus(self):
            """Le sélecteur du widget du volet principal qui reçoit le
            focus en plein écran."""
            return self.MAIN_FOCUS

        def leave_fullscreen(self):
            """Quitte le plein écran et rend le focus au volet latéral ;
            True s'il était actif (Échap s'arrête alors là, sans quitter
            l'écran)."""
            if not self.has_class("fullscreen"):
                return False
            self.remove_class("fullscreen")
            self.query_one(self.SIDE_FOCUS).focus()
            return True

        # -- aide ------------------------------------------------------- #
        def help_groups(self):
            """Les groupes de l'aide : pour chaque (titre, actions) de
            HELP_GROUPS, les touches de chaque action prises dans les
            BINDINGS de la classe et de ses parents, dans cet ordre."""
            liaisons = []
            for cls in type(self).__mro__:
                for liaison in cls.__dict__.get("BINDINGS", []):
                    if not isinstance(liaison, Binding):
                        liaison = Binding(*liaison)
                    liaisons.append(liaison)
            groupes = []
            for titre, actions in self.HELP_GROUPS:
                lignes = []
                for action in actions:
                    trouvees = [b for b in liaisons if b.action == action]
                    if not trouvees:
                        continue
                    touches = " / ".join(
                        self.app.get_key_display(Binding(k.strip(), action))
                        for b in trouvees
                        for k in b.key.split(",")
                    )
                    lignes.append((touches, trouvees[0].description))
                if lignes:
                    groupes.append((titre, lignes))
            return groupes

        def action_show_help(self):
            self.app.push_screen(
                HelpScreen(
                    f"{t('Keyboard shortcuts')} — {self.app.title}",
                    self.help_groups(),
                )
            )

    class PrepareScreen(PaneScreen):
        """Choisir les sauvegardes, corriger le tableau, lancer."""

        PANE_KEY = "prepare"
        PANE_ID = "#picker"
        BODY_ID = "#prep_body"
        MAIN_FOCUS = "#rows"
        SIDE_FOCUS = "#tree"
        # L'arbre d'abord, pas le champ chemin : une lettre tapée dans un
        # champ y reste, et les raccourcis de l'écran ne répondraient pas
        # avant qu'on en sorte.
        AUTO_FOCUS = "#tree"
        BINDINGS = [
            Binding("escape", "cancel", t("Cancel")),
            Binding("ctrl+l", "launch", t("Launch in the TUI")),
            Binding("f5", "reload_tree", t("Refresh the files")),
            Binding("a", "toggle_all_auto", t("Auto-answer on every row")),
            Binding("delete,x", "remove_row", t("Remove the selected row")),
            Binding("f2,n", "rename_row", t("Rename the database")),
        ]
        HELP_GROUPS = [
            (
                t("Batch"),
                ["launch", "reload_tree", "cancel"],
            ),
            (t("Rows"), ["rename_row", "toggle_all_auto", "remove_row"]),
            (
                t("Display"),
                [
                    "grow_pane",
                    "shrink_pane",
                    "reset_pane",
                    "toggle_fullscreen",
                    "show_help",
                ],
            ),
        ]

        def __init__(self, back_to_dashboard=False):
            """`back_to_dashboard` : ouvert depuis le tableau de bord,
            « Annuler » y revient au lieu de quitter la TUI."""
            super().__init__()
            self.back_to_dashboard = back_to_dashboard
            self.rows = []
            self.active = []
            self.errors = []
            # id() des lignes dont le nom a changé sans relire les bases
            # existantes : leur alerte d'écrasement est à recalculer.
            self.stale = set()
            # Le travail des dépôts du principal absent du dépôt distant,
            # relu à l'ouverture et par F5, hors du fil de l'écran : le
            # relevé passe sur chaque dépôt.
            self.drift = []

        def compose(self) -> ComposeResult:
            yield Header()
            yield Static("", id="resources", classes="chrome")
            with Horizontal(id="prep_body"):
                with Vertical(id="picker", classes="side_pane"):
                    yield Input(
                        placeholder=t(
                            "Path of a zip or a folder, Enter = add"
                        ),
                        id="path",
                    )
                    racine = os.path.join(principal, "image_db")
                    yield ZipTree(
                        racine if os.path.isdir(racine) else principal,
                        id="tree",
                    )
                with Vertical(id="right"):
                    yield DataTable(id="rows", cursor_type="row")
                    with Horizontal(id="edit"):
                        yield Input(
                            placeholder=t("Database"),
                            id="name",
                            tooltip=t(
                                "Name of the migrated database, taken from"
                                " the zip: rename it (F2) to keep the"
                                " existing databases"
                            ),
                        )
                        yield Select([], prompt=t("Target"), id="target")
                        yield Checkbox(t("Auto-answer"), id="row_auto")
                        yield Checkbox(t("Production"), id="row_production")
                        yield Button(t("Remove"), id="b_remove")
                    with Horizontal(id="options", classes="chrome"):
                        yield Button(
                            t("Apply the target to all"), id="b_apply_all"
                        )
                        yield Checkbox(
                            t("First here, the others in working checkouts"),
                            id="first_here",
                        )
                    # Défilable : un lot de plusieurs bases peut aligner
                    # plus d'avertissements que la zone n'a de lignes.
                    with VerticalScroll(id="messages_scroll"):
                        yield Static("", id="messages")
                    with Horizontal(id="prep_buttons", classes="chrome"):
                        yield Button(
                            t("Launch in the TUI"),
                            variant="primary",
                            id="b_launch",
                        )
                        yield Button(t("Continue in CLI"), id="b_cli")
                        yield Button(t("Dashboard"), id="b_dashboard")
                        yield Button(t("Cancel"), id="b_cancel")
            yield Footer()

        def on_mount(self) -> None:
            self.app.title = t("Prepare a migration batch")
            self.apply_stored_width()
            table = self.query_one("#rows", DataTable)
            table.add_columns(
                t("File"),
                t("Database"),
                t("Source version"),
                t("Target"),
                t("Auto-answer"),
                t("Production"),
                t("Alert"),
            )
            self.active = migration_batch.active_databases(principal)
            premiere = self.query_one("#first_here", Checkbox)
            permis = migration_batch.first_here_allowed(principal)
            premiere.value = permis and first_here_default()
            premiere.disabled = not permis
            if not permis:
                premiere.tooltip = t(
                    "This checkout has a migration in progress or locked."
                )
            self.refresh_view()
            self.read_drift()

        # -- lignes ----------------------------------------------------- #
        def toggle_file(self, chemin):
            """Ajoute la sauvegarde chemin au tableau, ou l'en retire."""
            chemin = os.path.abspath(chemin)
            for i, row in enumerate(self.rows):
                if row["file"] == chemin:
                    del self.rows[i]
                    self.refresh_view()
                    return
            row = migration_batch.make_row(chemin)
            # L'auto-exécution acceptée avant la TUI coche la case de
            # chaque nouvelle ligne ; elle reste modifiable par ligne.
            row["auto"] = self.app.default_auto
            self.rows.append(row)
            self.refresh_view(select=len(self.rows) - 1)

        def current(self):
            table = self.query_one("#rows", DataTable)
            index = table.cursor_row
            if self.rows and 0 <= index < len(self.rows):
                return index, self.rows[index]
            return None, None

        def refresh_view(self, select=None, edit=True):
            """Repeint le tableau, les messages et le bandeau, puis active
            ou non « Lancer ». `edit` repeint aussi la barre d'édition ;
            False pendant qu'on y tape.

            Le tableau se reconstruit sans émettre RowHighlighted : ses
            déplacements de curseur ne sont pas ceux de l'utilisateur."""
            table = self.query_one("#rows", DataTable)
            garde = table.cursor_row if select is None else select
            with table.prevent(DataTable.RowHighlighted):
                table.clear()
                for row in self.rows:
                    alerte = "⛔" if row.get("problem") else ""
                    if row.get("overwrite"):
                        alerte += (
                            f"⚠ {t('overwrites')} {len(row['overwrite'])}"
                        )
                    table.add_row(
                        os.path.basename(row["file"]),
                        row.get("database") or "",
                        row.get("source") or "?",
                        row.get("target") or "?",
                        "☑" if row.get("auto") else "☐",
                        "🏭" if row.get("production") else "",
                        alerte,
                    )
                if self.rows:
                    table.move_cursor(
                        row=max(0, min(garde, len(self.rows) - 1))
                    )
            if edit:
                self.fill_edit()
            erreurs, avertissements = migration_batch.check_rows(
                self.rows, self.active
            )
            res = migration_batch.resources(principal)
            est = migration_batch.estimate(self.rows, res)
            self.errors = erreurs
            derive = migration_batch.drift_warning(self.drift)
            self.query_one("#messages", Static).update(
                Text(
                    messages_text(
                        erreurs,
                        ([derive] if derive and self.rows else [])
                        + avertissements
                        + (
                            [t("F2: rename the database to keep them.")]
                            if any(r.get("overwrite") for r in self.rows)
                            else []
                        )
                        + est["warnings"],
                    )
                )
            )
            self.query_one("#resources", Static).update(
                Text(resource_line(res, est if self.rows else None))
            )
            self.query_one("#b_launch", Button).disabled = bool(erreurs)

        def fill_edit(self):
            """La barre d'édition reflète la ligne sous le curseur, sans
            émettre les événements de modification de ses champs."""
            _index, row = self.current()
            nom = self.query_one("#name", Input)
            cible = self.query_one("#target", Select)
            auto = self.query_one("#row_auto", Checkbox)
            prod = self.query_one("#row_production", Checkbox)
            for widget in (nom, cible, auto, prod):
                widget.disabled = row is None
            with nom.prevent(Input.Changed), cible.prevent(
                Select.Changed
            ), auto.prevent(Checkbox.Changed), prod.prevent(Checkbox.Changed):
                if row is None:
                    nom.value = ""
                    cible.set_options([])
                    auto.value = False
                    prod.value = False
                    return
                prod.value = bool(row.get("production"))
                nom.value = row.get("database") or ""
                cible.set_options([(v, v) for v in row.get("targets", [])])
                if row.get("target") in row.get("targets", []):
                    cible.value = row["target"]
                auto.value = bool(row.get("auto"))

        # -- événements ------------------------------------------------- #
        def on_directory_tree_file_selected(self, event) -> None:
            event.stop()
            self.toggle_file(str(event.path))

        def on_data_table_row_highlighted(self, event) -> None:
            if event.data_table.id == "rows":
                if self.recompute_stale():
                    self.refresh_view(select=event.cursor_row)
                    return
                self.fill_edit()

        def on_input_blurred(self, event) -> None:
            if event.input.id == "name" and self.recompute_stale():
                index, _row = self.current()
                self.refresh_view(select=index, edit=False)

        def recompute_stale(self):
            """Relit les bases existantes des lignes renommées sans
            validation ; rend True quand une alerte d'écrasement change."""
            change = False
            for row in self.rows:
                if id(row) not in self.stale:
                    continue
                avant = list(row.get("overwrite") or [])
                migration_batch.refresh_row(row)
                change = change or avant != list(row.get("overwrite") or [])
            self.stale.clear()
            return change

        def on_input_submitted(self, event) -> None:
            if event.input.id == "path":
                chemins = zip_files(event.value.strip())
                if not chemins:
                    self.notify(
                        t("No zip file at this path."), severity="warning"
                    )
                for chemin in chemins:
                    if chemin not in [r["file"] for r in self.rows]:
                        self.toggle_file(chemin)
                event.input.value = ""
            elif event.input.id == "name":
                self.edit_name(event.value, recompute=True)
                # Entrée rend la main au tableau : ses raccourcis répondent
                # de nouveau, et la ligne suivante se renomme par F2.
                self.query_one("#rows", DataTable).focus()

        def on_input_changed(self, event) -> None:
            if event.input.id == "name":
                self.edit_name(event.value, recompute=False)

        def edit_name(self, valeur, recompute):
            """Renomme la base de la ligne courante. `recompute` relit les
            bases existantes (requête au serveur) : à la validation
            seulement, pas à chaque touche."""
            index, row = self.current()
            if row is None:
                return
            row["database"] = valeur.strip()
            if recompute:
                migration_batch.refresh_row(row)
                self.stale.discard(id(row))
            else:
                self.stale.add(id(row))
            self.refresh_view(select=index, edit=False)

        def on_select_changed(self, event) -> None:
            if event.select.id != "target":
                return
            index, row = self.current()
            if row is None or not isinstance(event.value, str):
                return
            row["target"] = event.value
            migration_batch.refresh_row(row)
            self.refresh_view(select=index)

        def on_checkbox_changed(self, event) -> None:
            if event.checkbox.id not in ("row_auto", "row_production"):
                return
            index, row = self.current()
            if row is None:
                return
            cle = "auto" if event.checkbox.id == "row_auto" else "production"
            row[cle] = bool(event.value)
            self.refresh_view(select=index)

        def on_button_pressed(self, event) -> None:
            bouton = event.button.id
            if bouton == "b_remove":
                self.action_remove_row()
            elif bouton == "b_apply_all":
                self.apply_to_all()
            elif bouton == "b_launch":
                self.action_launch()
            elif bouton == "b_cli":
                self.continue_cli()
            elif bouton == "b_dashboard":
                self.app.switch_screen(DashboardScreen())
            elif bouton == "b_cancel":
                self.action_cancel()

        def action_remove_row(self):
            """Retire la ligne sous le curseur ; le curseur reste à sa
            place, sur la ligne qui la suit."""
            index, row = self.current()
            if row is not None:
                del self.rows[index]
                self.refresh_view(select=index)

        def action_rename_row(self):
            """Place le curseur dans le champ du nom de la base de la ligne
            courante, le nom sélectionné : la frappe le remplace, Entrée
            valide et relit l'alerte d'écrasement."""
            _index, row = self.current()
            if row is None:
                self.notify(t("No database to migrate."), severity="warning")
                return
            nom = self.query_one("#name", Input)
            nom.focus()
            nom.select_all()

        def action_toggle_all_auto(self):
            """Coche l'auto-réponse de toutes les lignes, ou les décoche
            toutes quand elles l'étaient déjà."""
            if not self.rows:
                return
            valeur = not all(r.get("auto") for r in self.rows)
            for row in self.rows:
                row["auto"] = valeur
            index, _row = self.current()
            self.refresh_view(select=index)

        def action_reload_tree(self):
            """Relit le dossier de l'arbre : une sauvegarde déposée après
            l'ouverture de l'écran y apparaît, les cases cochées restent
            (elles vivent dans les lignes, pas dans l'arbre). Les bases
            existantes sont relues pour chaque ligne : une base effacée
            depuis ne figure plus dans l'alerte d'écrasement, une base
            créée depuis y entre."""
            self.query_one("#tree", ZipTree).reload()
            for row in self.rows:
                migration_batch.refresh_row(row)
            self.read_drift()
            self.refresh_view()

        def read_drift(self):
            """Relit tooling_drift dans un fil, puis repeint."""

            def travail():
                ecart = migration_batch.tooling_drift(principal)

                def poser():
                    self.drift = ecart
                    self.refresh_view(edit=False)

                self.app.call_from_thread(poser)

            self.run_worker(travail, thread=True, exclusive=True)

        def apply_to_all(self):
            """La cible de la ligne courante, à toutes les lignes qui
            l'offrent ; les autres sont nommées."""
            _index, row = self.current()
            if row is None or not row.get("target"):
                return
            cible = row["target"]
            ignorees = []
            for autre in self.rows:
                if cible in autre.get("targets", []):
                    autre["target"] = cible
                    migration_batch.refresh_row(autre)
                elif autre is not row:
                    ignorees.append(os.path.basename(autre["file"]))
            if ignorees:
                self.notify(
                    f"{t('Target not offered for')} {', '.join(ignorees)}",
                    severity="warning",
                )
            self.refresh_view()

        def action_launch(self):
            if self.recompute_stale():
                # Une alerte d'écrasement vient d'apparaître ou de changer :
                # elle se lit avant le départ, pas après.
                self.refresh_view()
                self.notify(
                    t("Check the alerts, then launch again."),
                    severity="warning",
                )
                return
            if self.errors or not self.rows:
                self.notify(
                    t("Fix the errors before launching."), severity="error"
                )
                return
            production = [r["database"] for r in self.rows if r.get("production")]
            if production and not getattr(self, "production_confirmed", False):
                # Une migration de production garde ses serveurs de courriel
                # et ses paiements : cela se confirme, nommément, avant le
                # départ.
                def suite(oui):
                    if oui:
                        self.production_confirmed = True
                        self.action_launch()

                self.app.push_screen(
                    ConfirmScreen(
                        f"{t('Migrate WITHOUT neutralization (production):')}"
                        f" {', '.join(production)} ?"
                        f" {t('Mail servers, payments and backups stay as they are; during the migration, mail, backups, scheduled actions and outbound network are blocked.')}",
                        yes=t("Yes, production"),
                        no=t("No, go back"),
                    ),
                    suite,
                )
                return
            self.production_confirmed = False
            premiere = self.query_one("#first_here", Checkbox)
            ici = premiere.value and not premiere.disabled
            try:
                migration_batch.launch_all(self.rows, ici, principal)
            except migration_batch.BatchError as exc:
                self.notify(str(exc.args[0]), severity="error")
                # Une partie du lot a pu partir avant le refus : ses lignes
                # quittent le tableau, et le suivi passe au tableau de bord.
                avant = set(self.active)
                self.active = migration_batch.active_databases(principal)
                parties = set(self.active) - avant
                if parties:
                    self.app.switch_screen(DashboardScreen())
                    return
                self.refresh_view()
                return
            self.app.switch_screen(DashboardScreen())

        def continue_cli(self):
            preset = cli_preset(self.rows)
            if preset is None:
                self.notify(
                    t("The CLI migrates one database at a time."),
                    severity="error",
                )
                return
            if preset.get("file") and migration_status.read(
                migration_state.progression_path(principal)
            ):
                # Sans réponse de reprise, la ligne de commande reprendrait
                # la progression du principal et ignorerait ce fichier :
                # repartir de zéro (« n », progression archivée) se confirme.
                def suite(oui):
                    if oui:
                        self.exit_cli(dict(preset, resume="n"))

                self.app.push_screen(
                    ConfirmScreen(
                        t(
                            "A migration is in progress in this checkout."
                            " Archive it and start this one in CLI?"
                        ),
                        yes=t("Yes, archive and start"),
                        no=t("No, go back"),
                    ),
                    suite,
                )
                return
            self.exit_cli(preset)

        def exit_cli(self, preset):
            self.app.result = preset
            self.app.exit()

        def action_cancel(self):
            if self.leave_fullscreen():
                return
            if self.back_to_dashboard:
                self.app.switch_screen(DashboardScreen())
                return
            self.app.result = None
            self.app.exit()

    class DashboardScreen(PaneScreen):
        """Les sessions du lot, et la vue de celle qu'on choisit."""

        PANE_KEY = "dashboard"
        PANE_ID = "#side"
        BODY_ID = "#dash_body"
        SIDE_FOCUS = "#entries"
        # La liste, nommée : le filtre la précède dans l'arbre, et le
        # premier focus de Textual tombe sur lui avant que sa règle
        # « display: none » ne l'en écarte ; ses lettres s'y taperaient.
        AUTO_FOCUS = "#entries"
        # Lettres libres : DataTable, TabbedContent, Checkbox et Button ne
        # lient aucune lettre nue dans Textual 8.2.8, et le champ de réponse
        # garde les siennes (voir PaneScreen). show=False : dans l'aide,
        # pas dans un pied d'écran qui n'a pas la largeur de tout montrer.
        BINDINGS = [
            Binding("escape", "leave", t("Quit, the migrations keep running")),
            Binding("ctrl+o", "attach", t("Open in CLI")),
            Binding("w", "next_waiting", t("Next waiting migration")),
            Binding("e", "answer_default", t("Answer with the default")),
            Binding(
                "a", "toggle_auto", t("Toggle the auto-answer"), show=False
            ),
            Binding(
                "A",
                "auto_all",
                t("Auto-answer for every running migration"),
                show=False,
            ),
            Binding("t", "switch_tab", t("Next tab")),
            Binding("f", "toggle_follow", t("Follow the output")),
            Binding("l", "open_log", t("Open the full log"), show=False),
            Binding("o", "open_report", t("Open the HTML report"), show=False),
            Binding(
                "i",
                "open_reports_index",
                t("Open the index of all migration reports"),
                show=False,
            ),
            Binding("r", "refresh_now", t("Refresh now"), show=False),
            Binding("slash", "filter", t("Filter by database")),
            Binding(
                "space", "toggle_check", t("Check or uncheck the migration")
            ),
            Binding("p", "show_problems", t("Show the problems detected")),
        ]
        HELP_GROUPS = [
            (
                t("Selected migration"),
                [
                    "answer_default",
                    "toggle_auto",
                    "show_problems",
                    "attach",
                    "open_log",
                    "open_report",
                ],
            ),
            (
                t("Batch"),
                [
                    "next_waiting",
                    "toggle_check",
                    "auto_all",
                    "filter",
                    "open_reports_index",
                    "refresh_now",
                    "leave",
                ],
            ),
            (
                t("Display"),
                [
                    "switch_tab",
                    "toggle_follow",
                    "grow_pane",
                    "shrink_pane",
                    "reset_pane",
                    "toggle_fullscreen",
                    "show_help",
                ],
            ),
        ]

        def __init__(self, launch_here=False):
            super().__init__()
            self.launch_here = launch_here
            self.entries = []
            self.statuses = []
            self.timings = []
            # Le lot entier, filtre ignoré : « A » vise toutes les
            # migrations en cours, pas seulement celles qu'on voit.
            self.all_entries = []
            self.all_statuses = []
            self.session = None
            self.last_output = None
            # Défilement de la sortie jusqu'au bout à chaque nouveauté (f).
            self.follow = True
            self.filter_text = ""
            # Les sessions cochées : « Arrêter » et « Nettoyer » agissent
            # sur elles toutes, sinon sur la ligne choisie.
            self.checked = set()
            # {session: état du détecteur de problèmes}, lu hors du fil de
            # l'écran : un journal pèse jusqu'à 100 Mo à la première lecture.
            self.problem_states = {}
            self.reading_problems = False

        def compose(self) -> ComposeResult:
            yield Header()
            yield Static("", id="resources", classes="chrome")
            with Horizontal(id="dash_body"):
                with Vertical(id="side", classes="side_pane"):
                    yield Input(
                        placeholder=t(
                            "Database name, Enter = keep, Escape = clear"
                        ),
                        id="filter",
                    )
                    yield Static("", id="count")
                    with Horizontal(id="check_bar"):
                        yield Button(t("Check all"), id="b_check_all")
                        yield Button(t("Uncheck all"), id="b_uncheck_all")
                    yield DataTable(id="entries", cursor_type="row")
                with Vertical(id="main"):
                    yield Static("", id="elapsed")
                    yield Static("", id="modes")
                    with TabbedContent(id="tabs"):
                        with TabPane(t("Output"), id="tab_out"):
                            with VerticalScroll(id="out_scroll"):
                                yield Static("", id="output")
                        with TabPane(t("State"), id="tab_state"):
                            with VerticalScroll(id="state_scroll"):
                                yield Static("", id="state")
                        with TabPane(t("Problems"), id="tab_problems"):
                            yield ProblemsView(id="problems_view")
                        with TabPane(t("Modified views"), id="tab_views"):
                            yield ViewsView(id="views_view")
                        with TabPane(t("Missing modules"), id="tab_modules"):
                            yield ModulesView(id="modules_view")
                    yield Static("", id="prompt")
                    with Horizontal(id="answer_bar"):
                        yield Input(
                            placeholder=t("Answer, Enter = send"),
                            id="answer",
                        )
                        yield Checkbox(t("Auto-answer"), id="auto")
            with Horizontal(id="dash_buttons", classes="chrome"):
                yield Button(t("Open in CLI"), id="b_attach")
                yield Button(t("Stop"), variant="error", id="b_stop")
                yield Button(t("Resume"), variant="primary", id="b_resume")
                yield Button(t("Remove from the dashboard"), id="b_forget")
                yield Button(
                    t("Clean the environment"),
                    variant="warning",
                    id="b_clean",
                )
                yield Button(t("New migration"), id="b_new")
                yield Button(t("Quit"), id="b_quit")
            yield Static(
                t(
                    "Quitting stops nothing: each migration keeps running"
                    " in its tmux session."
                )
                + "  ./todo.sh migration --dashboard",
                id="hint",
                classes="chrome",
            )
            yield Footer()

        def on_mount(self) -> None:
            self.app.title = t("Migration dashboard")
            self.apply_stored_width()
            self.query_one("#entries", DataTable).add_columns(
                "✓",
                t("Database"),
                t("State"),
                t("Problem detected"),
                t("Duration"),
                t("Step"),
            )
            if self.launch_here:
                try:
                    entry = launch_resume_here(
                        principal, auto=self.app.default_auto
                    )
                except migration_batch.BatchError as exc:
                    self.notify(str(exc.args[0]), severity="error")
                else:
                    self.follow_resume(entry)
            self.refresh_all()
            self.set_interval(REFRESH, self.refresh_all)

        def follow_resume(self, entry):
            """Suit la session de reprise, ou dit qu'il n'y a rien à
            reprendre."""
            if entry is not None:
                self.session = entry["session"]
            else:
                self.notify(
                    t("No migration in progress to resume."),
                    severity="warning",
                )

        # -- lecture ---------------------------------------------------- #
        def selected(self):
            for entry, st in zip(self.entries, self.statuses):
                if entry["session"] == self.session:
                    return entry, st
            return None, None

        def selected_timing(self):
            """Le timing de la session choisie, ou None."""
            for entry, tps in zip(self.entries, self.timings):
                if entry["session"] == self.session:
                    return tps
            return None

        def refresh_all(self):
            """Relit le lot, repeint la liste, puis la session choisie."""
            self.all_entries = migration_batch.load(principal)
            self.all_statuses = [
                migration_batch.status(e) for e in self.all_entries
            ]
            gardees = [
                (e, st)
                for e, st in zip(self.all_entries, self.all_statuses)
                if matches_filter(e, self.filter_text)
            ]
            self.entries = [e for e, _st in gardees]
            self.statuses = [st for _e, st in gardees]
            self.timings = [
                migration_batch.timing(e, st)
                for e, st in zip(self.entries, self.statuses)
            ]
            sessions = [e["session"] for e in self.entries]
            if self.session not in sessions:
                self.session = sessions[0] if sessions else None
            table = self.query_one("#entries", DataTable)
            # Reconstruit sans RowHighlighted : seul un déplacement de
            # l'utilisateur change la session choisie.
            with table.prevent(DataTable.RowHighlighted):
                table.clear()
                for entry, st, tps in zip(
                    self.entries, self.statuses, self.timings
                ):
                    coche = "☑" if entry["session"] in self.checked else "☐"
                    table.add_row(
                        coche,
                        *status_cells(
                            entry,
                            st,
                            tps,
                            self.problem_states.get(entry["session"]),
                        ),
                    )
                if self.session in sessions:
                    table.move_cursor(row=sessions.index(self.session))
            self.query_one("#resources", Static).update(
                Text(resource_line(migration_batch.resources(principal)))
            )
            # Une session sortie du tableau n'est plus cochée.
            self.checked &= {e["session"] for e in self.all_entries}
            compte = count_line(self.all_statuses)
            avec_probleme = sum(
                1
                for e in self.all_entries
                if migration_problems.detected(
                    self.problem_states.get(e["session"])
                )
            )
            if avec_probleme:
                compte += f" · ⚠ {avec_probleme} {t('with a problem detected')}"
            if self.checked:
                compte += f" · ☑ {len(self.checked)} {t('checked')}"
            self.query_one("#count", Static).update(Text(compte))
            self.read_problems()
            self.refresh_modes()
            self.refresh_selected()

        def refresh_modes(self):
            """La ligne des modes : suivi de la sortie, filtre actif."""
            morceaux = [
                f"f {t('Follow the output')}: "
                + (t("on") if self.follow else t("off"))
            ]
            if self.filter_text:
                morceaux.append(
                    f"/ {t('Filter')}: « {self.filter_text} »"
                    f" ({len(self.entries)}/{len(self.all_entries)})"
                )
            self.query_one("#modes", Static).update(
                Text("  ·  ".join(morceaux))
            )

        def refresh_selected(self):
            entry, st = self.selected()
            sortie = self.query_one("#output", Static)
            invite = self.query_one("#prompt", Static)
            auto = self.query_one("#auto", Checkbox)
            for widget_id in ("#answer", "#auto", "#b_attach"):
                self.query_one(widget_id).disabled = entry is None or (
                    st["status"] in migration_batch.FINISHED
                )
            arretee = entry is not None and (
                st["status"] in migration_batch.FINISHED
            )
            self.query_one("#b_forget", Button).disabled = not arretee
            self.query_one("#b_stop", Button).disabled = not self.targets(
                finished=False
            )
            self.query_one("#b_clean", Button).disabled = not self.targets(
                finished=True
            )
            self.query_one("#b_resume", Button).disabled = not self.resumable()
            self.query_one("#elapsed", Static).update(
                Text(duration_line(self.selected_timing()))
            )
            vue = self.query_one("#problems_view", ProblemsView)
            onglets = self.query_one("#tabs", TabbedContent)
            if entry is None:
                sortie.update(t("No migration in the dashboard."))
                invite.update("")
                self.query_one("#state", Static).update("")
                vue.show(None, None, None)
                self.query_one("#views_view", ViewsView).show(None, None)
                self.query_one("#modules_view", ModulesView).show(None, False)
                return
            # Les instantanés de vues pèsent plusieurs Mo : relus seulement
            # quand leur onglet est visible.
            if onglets.active == "tab_views":
                self.query_one("#views_view", ViewsView).show(
                    entry["database"], entry.get("worktree")
                )
            vue.show(
                entry["database"],
                self.problem_states.get(entry["session"]),
                entry.get("log"),
            )
            texte = output_text(entry)
            if texte != self.last_output:
                self.last_output = texte
                sortie.update(Text(texte))
                if self.follow:
                    self.scroll_output_end()
            prompt = st.get("prompt")
            if prompt:
                defaut = prompt.get("default") or ""
                invite.update(
                    Text(
                        f"⏳ {prompt.get('prompt', '').strip()}"
                        + (f"  [{defaut}]" if defaut else "")
                    )
                )
            elif arretee and entry.get("worktree") and not entry.get("here"):
                # Une migration arrêtée garde son checkout de travail :
                # le dire là où l'on regarde, avec le bouton qui le retire.
                invite.update(
                    Text(
                        f"🧹 {t('Stopped: « Clean the environment » removes its working checkout; its databases stay.')}"
                    )
                )
            else:
                invite.update("")
            with auto.prevent(Checkbox.Changed):
                auto.value = auto_ask.read_auto(entry.get("auto_file"))
            progression = read_progression(entry)
            self.query_one("#state", Static).update(
                Text.from_ansi(state_text(progression))
            )
            self.query_one("#modules_view", ModulesView).show(progression)

        def on_tabbed_content_tab_activated(self, event) -> None:
            if event.tabbed_content.id == "tabs" and (
                event.tabbed_content.active == "tab_views"
            ):
                self.refresh_selected()

        # -- événements ------------------------------------------------- #
        def on_data_table_row_highlighted(self, event) -> None:
            index = event.cursor_row
            if 0 <= index < len(self.entries):
                session = self.entries[index]["session"]
                if session != self.session:
                    self.session = session
                    self.last_output = None
                    self.refresh_selected()

        def on_input_submitted(self, event) -> None:
            if event.input.id == "filter":
                # Entrée garde le filtre et rend la main à la liste.
                self.query_one("#entries", DataTable).focus()
                return
            if event.input.id != "answer":
                return
            entry, _st = self.selected()
            if entry is None:
                return
            tmux_session.send_line(entry["session"], event.value)
            event.input.value = ""

        def on_input_changed(self, event) -> None:
            if event.input.id == "filter":
                self.filter_text = event.value.strip()
                self.last_output = None
                self.refresh_all()

        def on_checkbox_changed(self, event) -> None:
            if event.checkbox.id != "auto":
                return
            entry, _st = self.selected()
            if entry is not None:
                auto_ask.set_auto(entry["auto_file"], bool(event.value))

        def on_button_pressed(self, event) -> None:
            bouton = event.button.id
            if bouton == "b_attach":
                self.action_attach()
            elif bouton == "b_stop":
                self.stop()
            elif bouton == "b_forget":
                self.forget()
            elif bouton == "b_clean":
                self.clean()
            elif bouton == "b_resume":
                self.resume()
            elif bouton == "b_check_all":
                self.check_all(True)
            elif bouton == "b_uncheck_all":
                self.check_all(False)
            elif bouton == "b_new":
                self.app.switch_screen(PrepareScreen(back_to_dashboard=True))
            elif bouton == "b_quit":
                self.action_leave()

        def action_attach(self):
            """La session dans ce terminal ; `detach_keys()` revient ici."""
            entry, _st = self.selected()
            if entry is None or not tmux_session.exists(entry["session"]):
                return
            with self.app.suspend():
                print(
                    f"{t('To come back to the dashboard, detach with')}"
                    f" {tmux_session.detach_keys()}"
                )
                subprocess.call(tmux_session.attach_argv(entry["session"]))
            self.refresh_all()

        def targets(self, finished):
            """checked_targets sur le lot entier : une case cochée puis
            cachée par le filtre compte encore."""
            return checked_targets(
                self.all_entries,
                self.all_statuses,
                self.checked,
                self.session,
                finished,
            )

        def resumable(self):
            """Les migrations cochées, sinon celle choisie, finies en échec
            ou fermées et dont le checkout existe encore."""
            statut = {
                e["session"]: st
                for e, st in zip(self.all_entries, self.all_statuses)
            }
            return [
                e
                for e in self.targets(finished=True)
                if migration_batch.resumable(e, statut[e["session"]])
            ]

        def resume(self):
            """Reprend les migrations reprenables cochées, sinon celle
            choisie, dans leur checkout, après un oui : la progression
            continue (« c »), et une base de palier à moitié migrée est
            reconstruite."""
            cibles = self.resumable()
            if not cibles:
                return
            noms = ", ".join(e["database"] for e in cibles)

            def reprendre(oui):
                if not oui:
                    return
                for entry in cibles:
                    try:
                        migration_batch.resume(entry, principal)
                    except migration_batch.BatchError as exc:
                        self.notify(str(exc.args[0]), severity="error")
                self.checked -= {e["session"] for e in cibles}
                self.refresh_all()

            self.app.push_screen(
                ConfirmScreen(
                    f"{t('Resume the migration of')} {noms} ?"
                    f" {t('It continues where it stopped, in its checkout.')}",
                    yes=t("Yes, resume"),
                    no=t("No"),
                ),
                reprendre,
            )

        def read_problems(self):
            """Met à jour, hors du fil de l'écran, ce que le détecteur
            relève dans le journal de chaque migration du lot ; repeint la
            liste quand c'est fait. Une lecture à la fois."""
            if self.reading_problems:
                return
            self.reading_problems = True
            entrees = list(self.all_entries)

            def travail():
                etats = {}
                for entry in entrees:
                    if entry.get("log"):
                        etats[entry["session"]] = migration_problems.update(
                            entry["log"], entry.get("database") or ""
                        )

                def poser():
                    change = etats != self.problem_states
                    self.problem_states = etats
                    self.reading_problems = False
                    if change:
                        self.refresh_all()

                self.app.call_from_thread(poser)

            self.run_worker(
                travail, thread=True, exclusive=True, group="problems"
            )

        def action_show_problems(self):
            """Touche p : l'onglet « Problèmes » de la migration choisie,
            sa liste focalisée."""
            self.query_one("#tabs", TabbedContent).active = "tab_problems"
            self.query_one("#problem_rows", DataTable).focus()

        def action_toggle_check(self):
            """Espace : coche ou décoche la migration choisie."""
            if self.session is None:
                return
            self.checked ^= {self.session}
            self.refresh_all()

        def check_all(self, oui):
            """Coche les migrations que montre la liste (le filtre
            compris), ou décoche tout."""
            if oui:
                self.checked |= {e["session"] for e in self.entries}
            else:
                self.checked = set()
            self.refresh_all()

        def stop(self):
            """Arrête les migrations cochées qui tournent, sinon la
            migration choisie, après un oui ; puis propose de retirer leurs
            checkouts de travail, non par défaut."""
            cibles = self.targets(finished=False)
            if not cibles:
                return
            noms = ", ".join(e["database"] for e in cibles)

            def retirer(oui):
                if oui:
                    for entry in cibles:
                        if entry.get("worktree") and not entry.get("here"):
                            self.clean_in_background(entry)

            def apres(oui):
                if not oui:
                    return
                for entry in cibles:
                    tmux_session.kill(entry["session"])
                self.checked -= {e["session"] for e in cibles}
                self.refresh_all()
                checkouts = [
                    e["worktree"]
                    for e in cibles
                    if e.get("worktree") and not e.get("here")
                ]
                if checkouts:
                    # Non par défaut : le checkout garde de quoi relancer
                    # les tests et le rapport.
                    self.app.push_screen(
                        ConfirmScreen(
                            f"{t('Also remove its working checkout')}"
                            f" {', '.join(checkouts)} ?"
                            f" {t('Its databases stay.')}",
                            yes=t("Yes, remove the checkout"),
                            no=t("No, keep it"),
                        ),
                        retirer,
                    )

            self.app.push_screen(
                ConfirmScreen(f"{t('Stop the migration of')} {noms} ?"),
                apres,
            )

        def clean(self):
            """Retire le checkout de travail et l'entrée des migrations
            arrêtées cochées, sinon de la migration choisie, après un
            oui."""
            cibles = self.targets(finished=True)
            if not cibles:
                return
            noms = ", ".join(e["database"] for e in cibles)
            checkouts = [
                e["worktree"]
                for e in cibles
                if e.get("worktree") and not e.get("here")
            ]
            quoi = (
                f"{t('its working checkout')} {', '.join(checkouts)} {t('and')} "
                if checkouts
                else ""
            )

            def nettoyer(oui):
                if not oui:
                    return
                self.checked -= {e["session"] for e in cibles}
                for entry in cibles:
                    self.clean_in_background(entry)

            self.app.push_screen(
                ConfirmScreen(
                    f"{t('Clean the environment of')} {noms} :"
                    f" {t('remove')} {quoi}{t('its dashboard entry')} ?"
                    f" {t('Its databases and its log stay.')}",
                    yes=t("Yes, clean"),
                    no=t("No, keep it"),
                ),
                nettoyer,
            )

        def clean_in_background(self, entry):
            """migration_batch.clean_entry dans un fil : retirer un checkout
            de plusieurs Go, et attendre que le verrou d'une migration
            arrêtée parte, ne doit pas figer l'écran."""
            self.notify(f"🧹 {t('Cleaning')} {entry['database']}…")

            def travail():
                try:
                    chemin = migration_batch.clean_entry(entry, principal)
                except migration_batch.BatchError as exc:
                    self.app.call_from_thread(
                        self.notify, str(exc.args[0]), severity="error"
                    )
                else:
                    self.app.call_from_thread(
                        self.notify,
                        f"✅ {t('Cleaned')} {entry['database']}"
                        + (f" ({chemin})" if chemin else ""),
                    )
                if self.session == entry["session"]:
                    self.session = None
                self.app.call_from_thread(self.refresh_all)

            self.run_worker(travail, thread=True, exclusive=False)

        def forget(self):
            entry, st = self.selected()
            if entry is None or st["status"] not in migration_batch.FINISHED:
                return
            migration_batch.forget(entry["session"], principal)
            self.session = None
            self.refresh_all()

        def action_leave(self):
            """Échap : quitte d'abord le plein écran, puis efface le
            filtre, et seulement ensuite la TUI."""
            if self.leave_fullscreen():
                return
            champ = self.query_one("#filter", Input)
            if champ.has_class("shown") or self.filter_text:
                self.clear_filter()
                return
            self.app.result = None
            self.app.exit()

        # -- raccourcis ------------------------------------------------- #
        def select_session(self, session):
            """Choisit `session` dans la liste et repeint sa vue."""
            if session != self.session:
                self.session = session
                self.last_output = None
            self.refresh_all()

        def action_next_waiting(self):
            session = next_waiting(self.entries, self.statuses, self.session)
            if session is None:
                self.notify(t("No migration is waiting for an answer."))
                return
            self.select_session(session)

        def action_answer_default(self):
            """Envoie une ligne vide, l'Entrée qui accepte la réponse par
            défaut de l'invite ; seulement à une migration qui attend."""
            entry, st = self.selected()
            if entry is None or not st.get("prompt"):
                self.notify(
                    t("This migration is not waiting for an answer."),
                    severity="warning",
                )
                return
            tmux_session.send_line(entry["session"], "")
            defaut = st["prompt"].get("default") or ""
            self.notify(
                f"{t('Default answer sent to')} {entry['database']}"
                + (f" [{defaut}]" if defaut else "")
            )

        def action_toggle_auto(self):
            """Même effet que la case : le drapeau que relit auto_ask."""
            entry, st = self.selected()
            if entry is None or st["status"] in migration_batch.FINISHED:
                return
            valeur = not auto_ask.read_auto(entry.get("auto_file"))
            auto_ask.set_auto(entry["auto_file"], valeur)
            self.notify(
                f"{t('Auto-answer')} {entry['database']}: "
                + (t("on") if valeur else t("off"))
            )
            self.refresh_selected()

        def action_auto_all(self):
            """Auto-réponse pour toutes les migrations en cours, filtre
            ignoré, après un oui."""
            cibles = [
                e
                for e, st in zip(self.all_entries, self.all_statuses)
                if st["status"] not in migration_batch.FINISHED
            ]
            if not cibles:
                self.notify(t("No running migration."))
                return

            def apres(oui):
                if not oui:
                    return
                for entry in cibles:
                    auto_ask.set_auto(entry["auto_file"], True)
                self.notify(
                    f"{t('Auto-answer turned on for')} {len(cibles)}"
                    f" {t('migrations')}"
                )
                self.refresh_selected()

            self.app.push_screen(
                ConfirmScreen(
                    t("Turn the auto-answer on for every running migration?")
                    + f" ({len(cibles)})",
                    yes=t("Yes, answer automatically"),
                    no=t("No, keep asking"),
                ),
                apres,
            )

        TABS = {
            "tab_out": "#out_scroll",
            "tab_state": "#state_scroll",
            "tab_problems": "#problem_rows",
            "tab_views": "#view_rows",
            "tab_modules": "#module_rows",
        }

        def main_focus(self):
            """Le défilement de l'onglet visible : celui des autres onglets
            est masqué et ne peut pas recevoir le focus."""
            onglets = self.query_one("#tabs", TabbedContent)
            return self.TABS.get(onglets.active, "#out_scroll")

        def action_switch_tab(self):
            onglets = self.query_one("#tabs", TabbedContent)
            # Le défilement focalisé est masqué avec son onglet : le focus
            # passe à celui du nouvel onglet plutôt qu'au champ de réponse,
            # qui avalerait les lettres suivantes.
            avait = self.focused is self.query_one(self.main_focus())
            ordre = list(self.TABS)
            courant = ordre.index(onglets.active) if onglets.active in ordre else -1
            onglets.active = ordre[(courant + 1) % len(ordre)]
            if avait:
                self.query_one(self.main_focus()).focus()

        def scroll_output_end(self):
            defile = self.query_one("#out_scroll", VerticalScroll)
            defile.call_after_refresh(defile.scroll_end, animate=False)

        def action_toggle_follow(self):
            self.follow = not self.follow
            if self.follow:
                self.scroll_output_end()
            self.refresh_modes()

        def action_open_log(self):
            """Le journal entier de la session dans un pager, la TUI
            suspendue le temps de le lire."""
            entry, _st = self.selected()
            chemin = entry and entry.get("log")
            if not chemin or not os.path.isfile(chemin):
                self.notify(
                    t("No log for this migration yet."), severity="warning"
                )
                return
            argv = pager_argv(chemin)
            if argv is None:
                self.notify(
                    f"{t('No pager found (less or more):')} {chemin}",
                    severity="warning",
                )
                return
            with self.app.suspend():
                subprocess.call(argv)
            self.refresh_all()

        def action_open_report(self):
            """Le rapport HTML dans le navigateur par xdg-open ; absent, ou
            sans xdg-open, son chemin est dit."""
            entry, _st = self.selected()
            if entry is None:
                return
            chemin = report_path(entry, principal)
            if not os.path.isfile(chemin):
                self.notify(
                    f"{t('No HTML report yet; it is written to')} {chemin}",
                    severity="warning",
                )
                return
            if not shutil.which("xdg-open"):
                self.notify(f"{t('HTML report:')} {chemin}")
                return
            subprocess.Popen(
                ["xdg-open", chemin],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.notify(f"{t('Opening the report')} {chemin}")

        def action_open_reports_index(self):
            """L'index de l'archive commune des rapports
            (migration_archive), régénéré puis ouvert par xdg-open ; sans
            xdg-open, son chemin est dit."""
            from script.odoo.migration import migration_archive

            # La même résolution du principal que la fin de migration qui
            # archive : MARKER, puis `git rev-parse --git-common-dir` pour
            # un `git worktree` fait sans l'outil.
            try:
                chemin = migration_archive.write_index(
                    migration_archive.main_root(principal)
                )
            except OSError as exc:
                self.notify(str(exc), severity="error")
                return
            if not migration_archive.open_in_browser(chemin):
                self.notify(f"{t('Index of the migration reports:')} {chemin}")
                return
            self.notify(f"{t('Opening the index of the reports')} {chemin}")

        def action_refresh_now(self):
            self.last_output = None
            self.refresh_all()

        def action_filter(self):
            # Le filtre est dans le volet latéral : le plein écran le
            # cacherait pendant qu'on y tape.
            self.leave_fullscreen()
            champ = self.query_one("#filter", Input)
            champ.add_class("shown")
            champ.focus()

        def clear_filter(self):
            """Efface et masque le filtre, rend la main à la liste."""
            champ = self.query_one("#filter", Input)
            with champ.prevent(Input.Changed):
                champ.value = ""
            champ.remove_class("shown")
            self.filter_text = ""
            self.query_one("#entries", DataTable).focus()
            self.refresh_all()

    class BatchApp(App):
        CSS = globals()["CSS"] + _PANE_CSS

        def __init__(self, pending):
            super().__init__()
            self.pending = dict(pending or {})
            self.result = None
            # Défaut de la case auto-réponse : la réponse donnée à
            # l'auto-exécution avant d'ouvrir la TUI.
            self.default_auto = bool(self.pending.get("auto"))

        def on_mount(self) -> None:
            if self.pending.get("screen") == "prepare":
                self.push_screen(PrepareScreen())
            else:
                self.push_screen(
                    DashboardScreen(
                        launch_here=bool(self.pending.get("launch_here"))
                    )
                )

    return BatchApp(pending)


def run(pending, ask=input, run_app=True, principal=None):
    """Ouvre l'écran que demande pending ; rend None ou des préréglages.

    tmux absent : proposition de l'installer, dans le terminal, avant
    Textual ; refus ou échec, et de même hors terminal ou sans Textual :
    `fallback(pending)`, avec un message. `run_app=False` rend
    l'application sans la lancer (tests headless).
    """
    pending = dict(pending or {})
    if run_app and not sys.stdout.isatty():
        print(f"ℹ️  {t('Not a terminal: the migration TUI cannot open.')}")
        return fallback(pending)
    if not tmux_session.available() and not tmux_session.offer_install(ask):
        print(
            f"⚠️  {t('tmux is required to follow the migrations in the TUI.')}"
        )
        return fallback(pending)
    try:
        from script.todo import textual_setup
    except Exception:
        textual_setup = None
    if run_app and textual_setup and not textual_setup.ensure():
        return fallback(pending)
    try:
        app = build_app(pending, principal=principal)
    except ImportError:
        print(
            f"ℹ️  {t('Textual is missing from this interpreter:')}"
            f" {sys.executable}"
        )
        return fallback(pending)
    if not run_app:
        return app
    app.run()
    if app.result is None and migration_batch.load(principal):
        print(
            f"ℹ️  {t('The migrations keep running in tmux. Dashboard:')}"
            " ./todo.sh migration --dashboard"
        )
    return app.result


if __name__ == "__main__":
    print(run({"screen": "dashboard"}))
