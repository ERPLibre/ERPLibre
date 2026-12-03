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
import subprocess
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
)

from script.git import worktree_checkout  # noqa: E402
from script.todo import (  # noqa: E402
    auto_ask,
    migration_batch,
    migration_state,
    migration_status,
    migration_status_tui,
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
    """Les erreurs (⛔, bloquent le départ) puis les avertissements (⚠)."""
    lignes = [f"⛔ {e}" for e in errors] + [f"⚠ {w}" for w in warnings]
    return "\n".join(lignes)


def cli_preset(rows):
    """Les préréglages de « Continuer en CLI » : la ligne unique du tableau,
    ou {} sans ligne. Plus d'une ligne : None, la ligne de commande ne
    migre qu'une base à la fois dans ce checkout."""
    if not rows:
        return {}
    if len(rows) > 1:
        return None
    row = rows[0]
    preset = {"file": row["file"], "auto": bool(row.get("auto"))}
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


def status_cells(entry, st, tps=None):
    """Les cellules d'une ligne du tableau de bord : base, état, durée,
    étape. tps est le dict de migration_batch.timing, ou None ; la durée
    est alors vide."""
    icone, libelle = STATUS_LABEL.get(st["status"], ("?", st["status"]))
    etat = f"{icone} {t(libelle)}"
    if st["status"] == migration_batch.STATUS_FAILED:
        etat += f" ({st.get('exit_status')})"
    duree = migration_batch.human_duration(tps and tps["seconds"])
    return entry["database"], etat, duree, st.get("step") or ""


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


# --- Application Textual ----------------------------------------------------

CSS = """
#resources { height: auto; padding: 0 1; background: $panel; }
#prep_body { height: 1fr; }
#picker { width: 44; border-right: solid $accent; }
#path { margin: 0 0 1 0; }
#b_reload { width: 100%; margin: 0 0 1 0; }
#right { width: 1fr; }
#rows { height: 1fr; min-height: 6; }
#edit, #options, #prep_buttons, #dash_buttons, #answer_bar {
    height: auto;
}
#edit Input { width: 1fr; }
#edit Select { width: 16; }
#messages { height: auto; max-height: 8; padding: 0 1; }
#dash_body { height: 1fr; }
#entries { width: 62; height: 100%; border-right: solid $accent; }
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
"""


def build_app(pending, principal=None):
    """L'application, sans la lancer. Textual est importé ici : le module
    reste importable, et ses fonctions testables, sans lui."""
    from rich.text import Text
    from textual.app import App, ComposeResult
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

    class PrepareScreen(Screen):
        """Choisir les sauvegardes, corriger le tableau, lancer."""

        BINDINGS = [
            ("escape", "cancel", t("Cancel")),
            ("ctrl+l", "launch", t("Launch in the TUI")),
            ("f5", "reload_tree", t("Refresh the files")),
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
            # Écart entre l'outillage du principal et son dernier commit,
            # relu à l'ouverture et par F5.
            self.drift = migration_batch.tooling_drift(principal)

        def compose(self) -> ComposeResult:
            yield Header()
            yield Static("", id="resources")
            with Horizontal(id="prep_body"):
                with Vertical(id="picker"):
                    yield Input(
                        placeholder=t(
                            "Path of a zip or a folder, Enter = add"
                        ),
                        id="path",
                    )
                    yield Button(
                        f"⟳ {t('Refresh the files')} (F5)", id="b_reload"
                    )
                    racine = os.path.join(principal, "image_db")
                    yield ZipTree(
                        racine if os.path.isdir(racine) else principal,
                        id="tree",
                    )
                with Vertical(id="right"):
                    yield DataTable(id="rows", cursor_type="row")
                    with Horizontal(id="edit"):
                        yield Input(placeholder=t("Database"), id="name")
                        yield Select([], prompt=t("Target"), id="target")
                        yield Checkbox(t("Auto-answer"), id="row_auto")
                        yield Button(t("Remove"), id="b_remove")
                    with Horizontal(id="options"):
                        yield Button(
                            t("Apply the target to all"), id="b_apply_all"
                        )
                        yield Checkbox(
                            t("First here, the others in working checkouts"),
                            id="first_here",
                        )
                    yield Static("", id="messages")
                    with Horizontal(id="prep_buttons"):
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
            table = self.query_one("#rows", DataTable)
            table.add_columns(
                t("File"),
                t("Database"),
                t("Source version"),
                t("Target"),
                t("Auto-answer"),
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
            for widget in (nom, cible, auto):
                widget.disabled = row is None
            with nom.prevent(Input.Changed), cible.prevent(
                Select.Changed
            ), auto.prevent(Checkbox.Changed):
                if row is None:
                    nom.value = ""
                    cible.set_options([])
                    auto.value = False
                    return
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
            if event.checkbox.id != "row_auto":
                return
            index, row = self.current()
            if row is None:
                return
            row["auto"] = bool(event.value)
            self.refresh_view(select=index)

        def on_button_pressed(self, event) -> None:
            bouton = event.button.id
            if bouton == "b_reload":
                self.action_reload_tree()
            elif bouton == "b_remove":
                index, row = self.current()
                if row is not None:
                    del self.rows[index]
                    self.refresh_view()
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

        def action_reload_tree(self):
            """Relit le dossier de l'arbre : une sauvegarde déposée après
            l'ouverture de l'écran y apparaît, les cases cochées restent
            (elles vivent dans les lignes, pas dans l'arbre)."""
            self.query_one("#tree", ZipTree).reload()
            self.drift = migration_batch.tooling_drift(principal)
            self.refresh_view()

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
            if self.back_to_dashboard:
                self.app.switch_screen(DashboardScreen())
                return
            self.app.result = None
            self.app.exit()

    class DashboardScreen(Screen):
        """Les sessions du lot, et la vue de celle qu'on choisit."""

        BINDINGS = [
            ("escape", "leave", t("Quit, the migrations keep running")),
            ("ctrl+o", "attach", t("Open in CLI")),
        ]

        def __init__(self, launch_here=False):
            super().__init__()
            self.launch_here = launch_here
            self.entries = []
            self.statuses = []
            self.timings = []
            self.session = None
            self.last_output = None

        def compose(self) -> ComposeResult:
            yield Header()
            yield Static("", id="resources")
            with Horizontal(id="dash_body"):
                yield DataTable(id="entries", cursor_type="row")
                with Vertical():
                    yield Static("", id="elapsed")
                    with TabbedContent(id="tabs"):
                        with TabPane(t("Output"), id="tab_out"):
                            with VerticalScroll(id="out_scroll"):
                                yield Static("", id="output")
                        with TabPane(t("State"), id="tab_state"):
                            with VerticalScroll(id="state_scroll"):
                                yield Static("", id="state")
                    yield Static("", id="prompt")
                    with Horizontal(id="answer_bar"):
                        yield Input(
                            placeholder=t("Answer, Enter = send"),
                            id="answer",
                        )
                        yield Checkbox(t("Auto-answer"), id="auto")
            with Horizontal(id="dash_buttons"):
                yield Button(t("Open in CLI"), id="b_attach")
                yield Button(t("Stop"), variant="error", id="b_stop")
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
            )
            yield Footer()

        def on_mount(self) -> None:
            self.app.title = t("Migration dashboard")
            self.query_one("#entries", DataTable).add_columns(
                t("Database"), t("State"), t("Duration"), t("Step")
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
            self.entries = migration_batch.load(principal)
            self.statuses = [migration_batch.status(e) for e in self.entries]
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
                    table.add_row(*status_cells(entry, st, tps))
                if self.session in sessions:
                    table.move_cursor(row=sessions.index(self.session))
            self.query_one("#resources", Static).update(
                Text(resource_line(migration_batch.resources(principal)))
            )
            self.refresh_selected()

        def refresh_selected(self):
            entry, st = self.selected()
            sortie = self.query_one("#output", Static)
            invite = self.query_one("#prompt", Static)
            auto = self.query_one("#auto", Checkbox)
            for widget_id in ("#answer", "#auto", "#b_attach", "#b_stop"):
                self.query_one(widget_id).disabled = entry is None or (
                    st["status"] in migration_batch.FINISHED
                )
            arretee = entry is not None and (
                st["status"] in migration_batch.FINISHED
            )
            self.query_one("#b_forget", Button).disabled = not arretee
            self.query_one("#b_clean", Button).disabled = not arretee
            self.query_one("#elapsed", Static).update(
                Text(duration_line(self.selected_timing()))
            )
            if entry is None:
                sortie.update(t("No migration in the dashboard."))
                invite.update("")
                self.query_one("#state", Static).update("")
                return
            texte = output_text(entry)
            if texte != self.last_output:
                self.last_output = texte
                defile = self.query_one("#out_scroll", VerticalScroll)
                au_bout = defile.scroll_y >= defile.max_scroll_y - 1
                sortie.update(Text(texte))
                if au_bout:
                    defile.call_after_refresh(defile.scroll_end, animate=False)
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
            self.query_one("#state", Static).update(
                Text.from_ansi(state_text(read_progression(entry)))
            )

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
            if event.input.id != "answer":
                return
            entry, _st = self.selected()
            if entry is None:
                return
            tmux_session.send_line(entry["session"], event.value)
            event.input.value = ""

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

        def stop(self):
            entry, _st = self.selected()
            if entry is None:
                return

            def retirer(oui):
                if oui:
                    self.clean_in_background(entry)

            def apres(oui):
                if not oui:
                    return
                tmux_session.kill(entry["session"])
                self.refresh_all()
                if entry.get("worktree") and not entry.get("here"):
                    # Non par défaut : le checkout garde de quoi relancer
                    # les tests et le rapport.
                    self.app.push_screen(
                        ConfirmScreen(
                            f"{t('Also remove its working checkout')}"
                            f" {entry['worktree']} ?"
                            f" {t('Its databases stay.')}",
                            yes=t("Yes, remove the checkout"),
                            no=t("No, keep it"),
                        ),
                        retirer,
                    )

            self.app.push_screen(
                ConfirmScreen(
                    f"{t('Stop the migration of')} {entry['database']} ?"
                ),
                apres,
            )

        def clean(self):
            """Retire le checkout de travail et l'entrée d'une migration
            arrêtée, après un oui."""
            entry, st = self.selected()
            if entry is None or st["status"] not in migration_batch.FINISHED:
                return
            quoi = (
                f"{t('its working checkout')} {entry['worktree']} {t('and')} "
                if entry.get("worktree") and not entry.get("here")
                else ""
            )
            self.app.push_screen(
                ConfirmScreen(
                    f"{t('Clean the environment of')} {entry['database']} :"
                    f" {t('remove')} {quoi}{t('its dashboard entry')} ?"
                    f" {t('Its databases and its log stay.')}",
                    yes=t("Yes, clean"),
                    no=t("No, keep it"),
                ),
                lambda oui: oui and self.clean_in_background(entry),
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
            self.app.result = None
            self.app.exit()

    class BatchApp(App):
        CSS = globals()["CSS"]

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
