#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'écran de sélection des tests longs : une liste à cocher et ses options.

La question numérotée du menu des tests longs retient une cible ou toutes ;
cet écran en retient n'importe quel sous-ensemble, et pose sur le même écran
les options qui en dépendent : le plan ou la vraie course, « --garder »,
« --extras » et le nombre de courses à la fois.

Deux couches, séparées pour que la seconde se teste sans écran :

- `contexte(...)` et `args_de_selection(ctx, choix)` sont PURES : le
  contexte est de la donnée bâtie par le menu, le choix un dict, et la
  chaîne d'arguments rendue est celle que le script reçoit ;
- `run_selection(ctx, run_app=True)` monte l'écran et rend cette chaîne, ou
  None quand l'opérateur revient en arrière. `run_app=False` rend l'app sans
  la lancer, pour un pilotage par `run_test()`.

Textual n'est importé que dans `run_selection` : le menu charge ce module
pour ses fonctions pures, et un ImportError ne sort qu'à l'ouverture de
l'écran, où le menu le rattrape et retombe sur la question numérotée.
"""

from __future__ import annotations

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


A_BLANC = "--dry-run"


def contexte(
    titre,
    cibles,
    cles,
    tous_args,
    option_liste,
    options,
    garder=False,
    extras=None,
    paralleles=False,
    estimer=None,
):
    """Le contexte de l'écran, en donnée pure.

    `cibles` : [(arguments d'une cible seule, libellé)], celles de la
    question numérotée, dans son ordre ; `cles` : l'élément de liste de
    chacune, que `option_liste` (« --only », « --distro », « --courses »)
    joint par des virgules. `tous_args` : les arguments du lot entier.
    `options` : les options de l'entrée du menu ; « --dry-run » y donne le
    mode de départ et en est retiré, l'écran le reposant selon la case.
    `garder` : le script connaît « --garder » ; `extras` : la clé dont la
    présence rend « --extras » utile, ou None ; `paralleles` : le nombre
    de courses à la fois est demandé ; `estimer(rangs, paralleles)` : le
    texte de la durée estimée, ou None pour ne rien afficher.
    """
    morceaux = (options or "").split()
    return {
        "titre": titre,
        "cibles": [
            {"cle": cle, "args": args, "libelle": libelle}
            for (args, libelle), cle in zip(cibles, cles)
        ],
        "tous_args": tous_args,
        "option_liste": option_liste,
        "a_blanc": A_BLANC in morceaux,
        "options": " ".join(m for m in morceaux if m != A_BLANC),
        "garder": garder,
        "extras": extras,
        "paralleles": paralleles,
        "estimer": estimer,
    }


def garder_permis(ctx, retenues, a_blanc):
    """« --garder » vaut pour UNE cible et une vraie course : les VM
    gardées d'un lot s'empileraient, et un plan ne crée rien à garder."""
    return bool(ctx["garder"]) and len(retenues) == 1 and not a_blanc


def extras_permis(ctx, retenues):
    """« --extras » ne change que la cible `ctx["extras"]` : ailleurs le
    script l'ignore en le disant, et la case n'aurait aucun effet."""
    return bool(ctx["extras"]) and any(
        ctx["cibles"][r]["cle"] == ctx["extras"] for r in retenues
    )


def lire_paralleles(texte):
    """Le nombre de courses à la fois saisi, ou None s'il n'est pas un
    entier de 1 au moins."""
    texte = (texte or "").strip()
    return int(texte) if texte.isdigit() and int(texte) >= 1 else None


def args_de_selection(ctx, choix):
    """La chaîne d'arguments du script pour `choix`.

    `choix` : {"retenues": rangs cochés, "a_blanc", "garder", "extras",
    "paralleles"}. Une seule cible rend ses arguments, ceux du choix
    numéroté ; toutes, quand la liste en compte plusieurs, ceux du lot
    entier ; un sous-ensemble, `option_liste` suivi des clés dans l'ordre
    de la liste. Une option hors de ce que `garder_permis` ou
    `extras_permis` admettent est écartée ici aussi, l'écran n'étant pas
    le seul appelant ; « --paralleles » ne passe qu'au-delà de 1 et pour
    plusieurs cibles. Les options de l'entrée suivent, puis « --dry-run »
    pour un plan. Rend "" pour aucune option, None sans cible retenue.
    """
    retenues = sorted(set(choix.get("retenues") or ()))
    if not retenues:
        return None
    cibles = ctx["cibles"]
    a_blanc = bool(choix.get("a_blanc"))
    if len(retenues) == 1:
        morceaux = [cibles[retenues[0]]["args"]]
    elif len(retenues) == len(cibles):
        morceaux = [ctx["tous_args"]]
    else:
        morceaux = [
            f"{ctx['option_liste']} " + ",".join(cibles[r]["cle"] for r in retenues)
        ]
    if choix.get("garder") and garder_permis(ctx, retenues, a_blanc):
        morceaux.append("--garder")
    if choix.get("extras") and extras_permis(ctx, retenues):
        morceaux.append("--extras")
    paralleles = choix.get("paralleles") or 1
    if ctx["paralleles"] and paralleles > 1 and len(retenues) > 1:
        morceaux.append(f"--paralleles {paralleles}")
    morceaux.append(ctx["options"])
    if a_blanc:
        morceaux.append(A_BLANC)
    return " ".join(m for m in morceaux if m)


def texte_estimation(module, courses, paralleles, mesurees):
    """La durée totale estimée de `courses` menées `paralleles` à la fois,
    par `estimation` du test long `module`, et le compte de ses sources.

    `paralleles` est ramené au nombre de courses, comme le fait le script ;
    il ne connaît pas ici ce que l'hôte porte, qui peut le réduire encore."""
    if not courses:
        return t("Check at least one.")
    places = max(1, min(paralleles, len(courses)))
    _ordre, _durees, total, _source = module.estimation(courses, places, mesurees)
    _durees, sources = module.durees_estimees(courses, mesurees)
    mesures = sum(1 for s in sources.values() if s == "rapport")
    return (
        f"{t('Estimated total duration:')} ~{module.duree_lisible(total)}"
        f" · {len(courses)} {t('run(s),')} {places} {t('at a time')}"
        f" · {t('Durations measured by previous reports:')} {mesures},"
        f" {t('per-scenario constants:')} {len(sources) - mesures}"
    )


def run_selection(ctx, run_app: bool = True):
    """L'écran de sélection. Rend la chaîne d'arguments validée, ou None
    quand l'opérateur revient en arrière. `run_app=False` rend l'app sans
    la lancer (tests sans terminal)."""
    # Les imports de Textual ICI : les libellés des BINDINGS sont évalués à
    # l'appel, après le choix de la langue, et le menu importe ce module
    # sans Textual pour ses fonctions pures.
    from rich.text import Text
    from textual.app import App, ComposeResult
    from textual.containers import Horizontal, Vertical
    from textual.widgets import (
        Checkbox,
        Footer,
        Header,
        Input,
        SelectionList,
        Static,
    )
    from textual.widgets.selection_list import Selection

    resultat = {"args": None}

    class EcranSelection(App):
        CSS = """
        #aide { height: auto; color: $text-muted; padding: 0 1; }
        #elements { height: 1fr; min-height: 5; border: solid $accent; }
        #options { height: auto; padding: 0 1; }
        #ligne_paralleles { height: auto; }
        #etiquette_paralleles { width: auto; padding: 1 1 0 0; }
        #paralleles { width: 12; }
        #estimation { height: auto; color: $accent; padding: 0 1; }
        #commande { height: auto; padding: 0 1; }
        """
        BINDINGS = [
            ("f2", "tout", t("Check all")),
            ("f3", "rien", t("Uncheck all")),
            ("f5", "valider", t("Run")),
            ("escape", "annuler", t("Cancel")),
        ]

        def compose(self) -> ComposeResult:
            yield Header()
            yield Static(
                Text(
                    t(
                        "Space checks or unchecks, F2 checks all, F3 unchecks"
                        " all, F5 runs, Escape goes back."
                    )
                ),
                id="aide",
            )
            # Le libellé en `Text` : Rich lirait des crochets comme une
            # balise de style et les avalerait.
            yield SelectionList(
                *(
                    Selection(Text(c["libelle"]), rang, True)
                    for rang, c in enumerate(ctx["cibles"])
                ),
                id="elements",
            )
            with Vertical(id="options"):
                yield Checkbox(t("Plan only (dry-run)"), ctx["a_blanc"], id="a_blanc")
                if ctx["garder"]:
                    yield Checkbox(
                        t("Keep the VM after its verdict (--garder)"),
                        False,
                        id="garder",
                    )
                if ctx["extras"]:
                    yield Checkbox(
                        f"{t('Install with extras (--extras) on')} {ctx['extras']}",
                        False,
                        id="extras",
                    )
                if ctx["paralleles"]:
                    with Horizontal(id="ligne_paralleles"):
                        yield Static(t("Runs at once:"), id="etiquette_paralleles")
                        yield Input("1", type="integer", id="paralleles")
            if ctx["estimer"] is not None:
                yield Static("", id="estimation")
            yield Static("", id="commande")
            yield Footer()

        def on_mount(self) -> None:
            self.title = ctx["titre"]
            self.query_one("#elements", SelectionList).focus()
            self._rafraichir()

        # -- état ------------------------------------------------------- #
        def _case(self, ident):
            """La case `ident`, ou None quand l'écran ne la pose pas."""
            trouves = self.query(f"#{ident}")
            return trouves.first(Checkbox) if trouves else None

        def _paralleles(self):
            """Le nombre saisi, 1 sans champ, None s'il est invalide."""
            trouves = self.query("#paralleles")
            if not trouves:
                return 1
            return lire_paralleles(trouves.first(Input).value)

        def choix(self):
            """L'état de l'écran, dans la forme que `args_de_selection` lit."""
            garder = self._case("garder")
            extras = self._case("extras")
            return {
                "retenues": sorted(self.query_one("#elements", SelectionList).selected),
                "a_blanc": self._case("a_blanc").value,
                "garder": bool(garder and garder.value and not garder.disabled),
                "extras": bool(extras and extras.value and not extras.disabled),
                "paralleles": self._paralleles() or 1,
            }

        def _rafraichir(self):
            """Active les options que la sélection permet et récrit la durée
            estimée et les arguments. Une case désactivée est décochée : elle
            ne garde pas une réponse qu'elle ne peut plus porter."""
            choix = self.choix()
            for ident, permis in (
                ("garder", garder_permis(ctx, choix["retenues"], choix["a_blanc"])),
                ("extras", extras_permis(ctx, choix["retenues"])),
            ):
                case = self._case(ident)
                if case is None:
                    continue
                case.disabled = not permis
                if not permis and case.value:
                    case.value = False
            if ctx["estimer"] is not None:
                self.query_one("#estimation", Static).update(
                    Text(ctx["estimer"](choix["retenues"], choix["paralleles"]))
                )
            args = args_de_selection(ctx, self.choix())
            self.query_one("#commande", Static).update(
                Text(
                    f"{t('Arguments:')} {args or '—'}"
                    if args is not None
                    else t("Check at least one.")
                )
            )

        # -- événements ------------------------------------------------- #
        def on_selection_list_selected_changed(self, _event) -> None:
            self._rafraichir()

        def on_checkbox_changed(self, _event) -> None:
            self._rafraichir()

        def on_input_changed(self, _event) -> None:
            self._rafraichir()

        # -- actions ---------------------------------------------------- #
        def action_tout(self) -> None:
            self.query_one("#elements", SelectionList).select_all()

        def action_rien(self) -> None:
            self.query_one("#elements", SelectionList).deselect_all()

        def action_valider(self) -> None:
            """Refuse une sélection vide ou un nombre invalide plutôt que de
            retomber sur un défaut : le défaut lance souvent le lot entier."""
            if self._paralleles() is None:
                self.notify(t("Runs at once: a whole number, 1 or more."))
                return
            args = args_de_selection(ctx, self.choix())
            if args is None:
                self.notify(t("Check at least one."))
                return
            resultat["args"] = args
            self.exit()

        def action_annuler(self) -> None:
            resultat["args"] = None
            self.exit()

    app = EcranSelection()
    # Lu par les tests, qui pilotent l'app sans terminal.
    app._resultat = resultat
    if not run_app:
        return app
    app.run()
    return resultat["args"]
