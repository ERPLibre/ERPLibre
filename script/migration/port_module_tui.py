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

« Parcourir… » ouvre le navigateur de dossiers de TODO
(`script/todo/todo_file_browser.py`, en urwid) : le formulaire Textual se
suspend le temps du choix, puis reprend l'écran. Le dossier choisi
s'ajoute au champ des autres chemins, sauf s'il y est déjà ou si son nom
porte une virgule, le séparateur du champ.
"""

from __future__ import annotations

import os
import signal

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


def chemins_saisis(saisie):
    """Les chemins d'un champ séparé par des virgules, sans les vides."""
    return [c.strip() for c in (saisie or "").split(",") if c.strip()]


def depart_parcours(ctx, source, cible, saisie):
    """Le dossier où s'ouvre le navigateur.

    Le PARENT du dernier chemin saisi qui est un dossier : un dépôt choisi,
    le suivant est son voisin. Sinon `odoo<source>/addons`, où vivent les
    modules à porter, puis `odoo<cible>/addons`, puis la racine d'ERPLibre,
    puis le répertoire courant. Un chemin se lit comme port_module.py le
    lit, relatif au répertoire courant et sans développer `~`.
    """
    for chemin in reversed(chemins_saisis(saisie)):
        chemin = os.path.abspath(chemin)
        if os.path.isdir(chemin):
            return os.path.dirname(chemin)
    racine = ctx.get("root", "")
    versions = [v for v in (source, cible) if v and v != SOURCE_AUTO]
    for version in versions:
        chemin = os.path.join(racine, f"odoo{version}", "addons")
        if racine and os.path.isdir(chemin):
            return chemin
    if racine and os.path.isdir(racine):
        return racine
    return os.getcwd()


def ajouter_chemin(saisie, chemin):
    """Le champ des chemins, `chemin` ajouté à la fin, ou None s'il y est.

    Deux chemins qui désignent le même dossier, lus comme port_module.py
    les lit, sont le même : le doublon se lirait comme deux cibles.
    """
    presents = chemins_saisis(saisie)
    vise = os.path.normpath(os.path.abspath(chemin))
    if any(os.path.normpath(os.path.abspath(c)) == vise for c in presents):
        return None
    return ", ".join(presents + [chemin])


def parcourir_dossier(app, depart):
    """Ouvrir le navigateur de dossiers de TODO, `app` suspendue.

    Rend le dossier choisi, ou "" si l'on quitte par q, Échap ou Ctrl+C.
    Lève ImportError quand urwid manque ou ne s'importe pas, et
    SuspendNotSupported de textual quand l'application ne peut pas rendre
    le terminal (sans écran, sous les tests).

    Rien ne traverse le bloc suspendu : textual ne reprend l'écran qu'à la
    sortie NORMALE du `with`, et une exception qui le traverse laisse le
    formulaire figé, l'écran rendu au shell. Toute erreur du navigateur,
    import d'urwid compris, est donc relevée après la reprise. urwid
    s'importe DANS la suspension : son écran retient `sys.stdout` à
    l'import, et sous textual c'est une capture sans descripteur, que la
    suspension seule remplace par le vrai terminal.

    Le terminal suspendu change Ctrl+C en SIGINT, que la boucle asyncio de
    textual prendrait pour l'annulation du formulaire entier. Du début à la
    fin de l'appel, SIGINT passe donc à un gestionnaire qui lève
    KeyboardInterrupt une seule fois, et seulement pendant le navigateur :
    le premier Ctrl+C annule le navigateur, les suivants ne font rien. Le
    gestionnaire d'asyncio ne revient qu'après la reprise, quand le
    terminal ne change plus Ctrl+C en signal.
    """
    from script.todo import todo_file_browser

    choisi, erreur = [], None
    actif = [False]

    def sur_sigint(signum, frame):
        if actif[0]:
            actif[0] = False
            raise KeyboardInterrupt

    try:
        precedent = signal.signal(signal.SIGINT, sur_sigint)
        installe = True
    except ValueError:  # hors du fil principal : SIGINT reste à asyncio
        installe = False
    try:
        with app.suspend():
            try:
                actif[0] = True
                navigateur = todo_file_browser.FileBrowser  # importe urwid
                navigateur(depart, choisi.append, open_dir=True).run_main_frame()
            except KeyboardInterrupt:
                choisi.clear()
            except Exception as exc:
                erreur = exc
            finally:
                actif[0] = False
    finally:
        if installe:
            # None : le gestionnaire d'avant ne venait pas de Python.
            signal.signal(
                signal.SIGINT,
                signal.default_int_handler if precedent is None else precedent,
            )
    if erreur is not None:
        raise erreur
    return choisi[-1] if choisi else ""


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
    saisis = chemins_saisis(chemins)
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
    from textual.app import App, ComposeResult, SuspendNotSupported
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
        .rangee > Input { width: 1fr; }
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
                with Horizontal(classes="rangee"):
                    yield Input(id="chemins")
                    yield Button(t("Browse…"), id="parcourir")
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
            elif event.button.id == "parcourir":
                self.action_parcourir()

        def action_parcourir(self) -> None:
            champ = self.query_one("#chemins", Input)
            depart = depart_parcours(
                ctx,
                self.query_one("#source", Select).value,
                self.query_one("#cible", Select).value,
                champ.value,
            )
            erreurs = self.query_one("#erreurs", Static)

            def dire(message):
                # Sur un terminal court, #erreurs est sous le bas de l'écran.
                erreurs.update(message)
                if message:
                    erreurs.scroll_visible()

            champ.focus()
            try:
                choisi = parcourir_dossier(self, depart)
            except SuspendNotSupported:
                dire(t("This terminal cannot open the browser: type the path."))
                return
            except ImportError as exc:
                if getattr(exc, "name", None) == "urwid":
                    dire(t("urwid is not installed: type the path."))
                else:
                    dire(t("The browser failed: {error}").format(error=exc))
                return
            except Exception as exc:
                dire(t("The browser failed: {error}").format(error=exc))
                return
            if not choisi:
                dire("")
                return
            if "," in choisi:
                dire(
                    t(
                        "A directory whose name holds a comma cannot go in"
                        " this field: {path}"
                    ).format(path=choisi)
                )
                return
            nouveau = ajouter_chemin(champ.value, choisi)
            if nouveau is None:
                dire(t("Already in the list: {path}").format(path=choisi))
                return
            champ.value = nouveau
            dire("")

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
