# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le formulaire de `port_module.py`, en TUI.

`run_tui(ctx, run_app=True)` rend les valeurs choisies, ou None si l'on
annule ; `run_app=False` rend l'application sans la lancer (tests
headless).

`ctx` vient de `port_module.contexte_formulaire()` : de la donnée pure,
lue avant l'ouverture. L'écran ne lit aucun fichier et ne lance rien ; il
rend des valeurs que `port_module.argv_depuis_formulaire()` traduit en
ligne de commande. Tous les imports de textual sont dans `run_tui` : le
script principal s'importe sans textual, et les libellés ne sont évalués
qu'après le choix de la langue.
"""

from __future__ import annotations

import os

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


# La valeur de la source « lue dans les manifestes ». Une chaîne et non
# None : Select réserve sa propre sentinelle au « rien de choisi ».
SOURCE_AUTO = "auto"


def depots_pour(ctx, source):
    """Les dépôts proposés pour une source : ceux de odoo<source>/addons/,
    ou tous quand la source se lit dans les manifestes."""
    if source and source != SOURCE_AUTO:
        return list(ctx["repositories"].get(source, []))
    return [
        d
        for version in sorted(ctx["repositories"])
        for d in ctx["repositories"][version]
    ]


def valeurs_depuis_etat(
    ctx, source, cible, depots, chemins, modules, dry_run, commit, jobs
):
    """Les valeurs rendues à l'appelant, au format de `argv_depuis_formulaire`.

    Les dépôts cochés sont relatifs à la racine d'ERPLibre et deviennent
    absolus : le script peut être lancé d'ailleurs. Les chemins saisis
    restent tels quels, relatifs au répertoire courant comme en ligne de
    commande.
    """
    racine = ctx.get("root", "")
    saisis = [c.strip() for c in (chemins or "").split(",") if c.strip()]
    return {
        "from": None if source in (None, "", SOURCE_AUTO) else source,
        "to": cible,
        "paths": [os.path.join(racine, d) for d in depots] + saisis,
        "modules": modules or "",
        "dry_run": bool(dry_run),
        "commit": bool(commit),
        "jobs": str(jobs or "1").strip(),
    }


def run_tui(ctx, run_app: bool = True):
    """Ouvrir le formulaire. Rend un dict de valeurs, ou None si annulé."""
    from textual.app import App, ComposeResult
    from textual.containers import Horizontal, VerticalScroll
    from textual.widgets import (
        Button,
        Checkbox,
        Footer,
        Header,
        Input,
        Label,
        Select,
        SelectionList,
        Static,
    )
    from textual.widgets.selection_list import Selection

    from script.migration import port_module

    resultat = {"valeurs": None}

    class Formulaire(App):
        CSS = """
        #corps { padding: 0 1; }
        .rangee { height: auto; }
        .rangee > Select { width: 1fr; }
        #depots { height: 12; border: solid $accent; }
        #erreurs { color: $error; height: auto; }
        Label { margin-top: 1; }
        """
        BINDINGS = [
            ("f5", "lancer", t("Run")),
            ("escape", "annuler", t("Cancel")),
        ]

        def compose(self) -> ComposeResult:
            yield Header()
            with VerticalScroll(id="corps"):
                yield Label(t("Source and target Odoo versions"))
                with Horizontal(classes="rangee"):
                    yield Select(
                        [(t("read from the manifests"), SOURCE_AUTO)]
                        + [(v, v) for v in ctx["sources"]],
                        value=SOURCE_AUTO,
                        allow_blank=False,
                        id="source",
                    )
                    yield Select(
                        [(v, v) for v in ctx["targets"]],
                        value="18.0"
                        if "18.0" in ctx["targets"]
                        else ctx["targets"][-1],
                        allow_blank=False,
                        id="cible",
                    )
                yield Label(t("Addons repositories to port"))
                yield SelectionList(
                    *self._selections(SOURCE_AUTO),
                    id="depots",
                )
                yield Label(
                    t("Other paths, comma separated (module or addons directory)")
                )
                yield Input(id="chemins")
                yield Label(t("Only these modules, comma separated (empty: all)"))
                yield Input(id="modules")
                yield Label(t("Modules in parallel"))
                yield Input(value=str(ctx.get("jobs", 1)), id="jobs")
                yield Checkbox(
                    t("Dry run: show the diff, write nothing"), value=True, id="dry_run"
                )
                yield Checkbox(t("Commit each step"), value=False, id="commit")
                yield Static("", id="erreurs")
                with Horizontal(classes="rangee"):
                    yield Button(t("Run"), variant="primary", id="lancer")
                    yield Button(t("Cancel"), id="annuler")
            yield Footer()

        def on_mount(self) -> None:
            self.title = t("Port Odoo modules")

        @staticmethod
        def _selections(source):
            return [Selection(d, d, False) for d in depots_pour(ctx, source)]

        def on_select_changed(self, event) -> None:
            """La liste des dépôts suit la version source."""
            if event.select.id != "source":
                return
            liste = self.query_one("#depots", SelectionList)
            liste.clear_options()
            liste.add_options(self._selections(event.value))

        def on_button_pressed(self, event) -> None:
            if event.button.id == "lancer":
                self.action_lancer()
            elif event.button.id == "annuler":
                self.action_annuler()

        def valeurs(self):
            return valeurs_depuis_etat(
                ctx,
                self.query_one("#source", Select).value,
                self.query_one("#cible", Select).value,
                list(self.query_one("#depots", SelectionList).selected),
                self.query_one("#chemins", Input).value,
                self.query_one("#modules", Input).value,
                self.query_one("#dry_run", Checkbox).value,
                self.query_one("#commit", Checkbox).value,
                self.query_one("#jobs", Input).value,
            )

        def action_lancer(self) -> None:
            valeurs = self.valeurs()
            erreurs = port_module.erreurs_formulaire(valeurs)
            if erreurs:
                self.query_one("#erreurs", Static).update("\n".join(erreurs))
                return
            resultat["valeurs"] = valeurs
            self.exit()

        def action_annuler(self) -> None:
            resultat["valeurs"] = None
            self.exit()

    app = Formulaire()
    # Lu par les tests headless, qui pilotent l'app sans écran.
    app._resultat = resultat
    if not run_app:
        return app
    app.run()
    return resultat["valeurs"]
