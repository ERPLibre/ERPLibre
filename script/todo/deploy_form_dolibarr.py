#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La configuration Dolibarr dans les formulaires de déploiement.

`DolibarrScreen` saisit une configuration setup_config ; `DolibarrMixin` la
tient dans `dolibarr_config` (la commune, que l'historique relève) ou dans la
surcharge « dolibarr » d'une rangée, et la rend à la spec par
`dolibarr_install_values`. Le déploiement lit l'une ou l'autre par
qemu_dolibarr.config_for.

Le formulaire ne fait aucune entrée-sortie : la configuration de départ
arrive par `ctx["defaults"]["dolibarr"]`, la configuration commune
enregistrée repart par le rappel `ctx["dolibarr_sink"]`. La surcharge d'une
rangée n'y repart pas : elle ne vaut que pour sa VM.

Les widgets de l'écran portent des ids « dlb_* », qu'aucun gestionnaire du
formulaire ne reconnaît, et ses gestionnaires arrêtent leurs messages : un
Changed qui remonterait jusqu'à l'App y serait traité comme une saisie du
formulaire et enregistré dans l'historique.
"""

import copy

from script.dolibarr import setup_config as sc
from script.todo import qemu_dolibarr as qd
from script.todo.deploy_form_lib import t

# (clé, libellé) des coordonnées de la société, dans l'ordre affiché.
COMPANY_LABELS = (
    ("name", "Company name"),
    ("address", "Address"),
    ("zip", "Zip code"),
    ("town", "Town"),
    ("email", "Email"),
    ("phone", "Phone"),
    ("web", "Website"),
)

# Ce que la démonstration officielle apporte elle-même : ces champs se
# grisent quand elle est choisie, comme les invites texte les sautent.
OFFICIAL_FIXED = tuple(f"dlb_{k}" for k, _l in COMPANY_LABELS) + (
    "dlb_country",
    "dlb_state",
    "dlb_preset",
    "dlb_extra",
)


def _text(value):
    """Une valeur de champ texte : une valeur non textuelle, qu'un fichier
    de dernière saisie modifié à la main peut porter, s'affiche vide."""
    return value if isinstance(value, str) else ""


def official_ready(cfg):
    """`cfg` prêt pour la démonstration officielle : chaque coordonnée de
    société, le pays, la région et les modules que validate refuse sont
    remis à vide. La démonstration apporte les siens et ces valeurs ne
    servent pas ; setup.py valide pourtant la configuration entière, et
    les garder ferait échouer l'installation. Chaque champ est jugé seul,
    dans une configuration vierge par ailleurs : une valeur valide reste."""
    out = copy.deepcopy(cfg)
    for key in sc.COMPANY_FIELDS:
        trial = sc.empty()
        trial["company"][key] = out["company"].get(key, "")
        if sc.validate(trial):
            out["company"][key] = ""
    for key in ("country", "state"):
        trial = sc.empty()
        trial[key] = out.get(key, "")
        if sc.validate(trial):
            out[key] = ""
    trial = sc.empty()
    trial["modules"] = out.get("modules")
    if sc.validate(trial):
        out["modules"] = sc.empty()["modules"]
    return out


# L'écran est construit à l'APPEL, pas à l'import : ce module se lit sans
# Textual installé.
_ECRANS = {}


def _build_screen():
    from textual.app import ComposeResult
    from textual.containers import Horizontal, Vertical, VerticalScroll
    from textual.screen import ModalScreen
    from textual.widgets import Button, Checkbox, Input, Select, Static

    null = getattr(Select, "NULL", Select.BLANK)

    class DolibarrScreen(ModalScreen):
        """Une configuration Dolibarr. Enregistrer rend la configuration
        normalisée, et seulement quand validate n'a rien à redire ; Échap
        rend None."""

        BINDINGS = [("escape", "cancel", t("Cancel"))]

        def __init__(self, config, title):
            super().__init__()
            self._cfg = sc.normalize(config)
            self._title = title

        def _row(self, label, widget):
            return Horizontal(
                Static(t(label), classes="dlblabel"), widget, classes="dlbrow"
            )

        def compose(self) -> ComposeResult:
            cfg = self._cfg
            deduced = sc.effective(cfg)
            with Vertical(id="dlbbox"):
                yield Static(
                    f"{self._title}   ({t('Esc to close')})", id="dlbtitle"
                )
                with VerticalScroll(id="dlbbody"):
                    yield self._row(
                        "Demonstration data:",
                        Select(
                            [(c, c) for c in sc.DEMO_CHOICES],
                            value=(
                                cfg["demo"]
                                if cfg["demo"] in sc.DEMO_CHOICES
                                else "none"
                            ),
                            allow_blank=False,
                            id="dlb_demo",
                        ),
                    )
                    note = Static(
                        t(
                            "Official demo: company, country and modules"
                            " come from it."
                        ),
                        id="dlb_official",
                    )
                    note.display = False
                    yield note
                    for key, label in COMPANY_LABELS:
                        yield self._row(
                            label,
                            Input(
                                value=_text(cfg["company"][key]),
                                id=f"dlb_{key}",
                            ),
                        )
                    yield self._row(
                        "Country (2 letters)",
                        Input(value=_text(cfg["country"]), id="dlb_country"),
                    )
                    yield self._row(
                        "State or region",
                        Input(value=_text(cfg["state"]), id="dlb_state"),
                    )
                    yield self._row(
                        "Currency",
                        Input(
                            value=_text(cfg["currency"]),
                            placeholder=deduced["currency"],
                            id="dlb_currency",
                        ),
                    )
                    yield self._row(
                        "Language",
                        Input(
                            value=_text(cfg["lang"]),
                            placeholder=deduced["lang"],
                            id="dlb_lang",
                        ),
                    )
                    yield Checkbox(
                        t("Subject to VAT?"),
                        value=cfg["vat_subject"] is True,
                        id="dlb_vat",
                    )
                    preset = cfg["modules"]["preset"]
                    yield self._row(
                        "Modules preset:",
                        Select(
                            [(p, p) for p in sc.PRESETS],
                            value=(
                                preset
                                if isinstance(preset, str)
                                and preset in sc.PRESETS
                                else null
                            ),
                            id="dlb_preset",
                        ),
                    )
                    yield self._row(
                        "Extra modules (comma list)",
                        Input(
                            value=", ".join(
                                n
                                for n in cfg["modules"]["extra"]
                                if isinstance(n, str)
                            ),
                            id="dlb_extra",
                        ),
                    )
                    yield Checkbox(
                        t("Enable the REST API?"),
                        value=cfg["api"] is True,
                        id="dlb_api",
                    )
                with Horizontal(id="dlbbtns"):
                    yield Button(t("Cancel"), id="dlb_cancel")
                    yield Button(t("Save"), variant="primary", id="dlb_save")

        def on_mount(self) -> None:
            self._sync_demo()

        def _sync_demo(self) -> None:
            """Grise ce que la démonstration officielle apporte, et dit
            pourquoi. Les valeurs restent dans les champs : elles reviennent
            telles quelles si l'on quitte la démonstration officielle."""
            official = self.query_one("#dlb_demo", Select).value == "official"
            for wid in OFFICIAL_FIXED:
                self.query_one(f"#{wid}").disabled = official
            self.query_one("#dlb_official").display = official

        def _sync_deduced(self) -> None:
            """Devise et langue vides montrent ce que le pays en déduit."""
            deduced = sc.effective(self.values())
            self.query_one("#dlb_currency", Input).placeholder = deduced[
                "currency"
            ]
            self.query_one("#dlb_lang", Input).placeholder = deduced["lang"]

        def values(self):
            """La configuration saisie, normalisée et non validée."""

            def text(wid):
                return self.query_one(f"#{wid}", Input).value

            preset = self.query_one("#dlb_preset", Select).value
            return sc.normalize(
                {
                    "company": {
                        k: text(f"dlb_{k}") for k, _l in COMPANY_LABELS
                    },
                    "country": text("dlb_country"),
                    "state": text("dlb_state"),
                    "currency": text("dlb_currency"),
                    "lang": text("dlb_lang"),
                    "vat_subject": bool(
                        self.query_one("#dlb_vat", Checkbox).value
                    ),
                    "api": bool(self.query_one("#dlb_api", Checkbox).value),
                    "demo": self.query_one("#dlb_demo", Select).value,
                    "modules": {
                        "preset": preset if isinstance(preset, str) else "",
                        "extra": [
                            n
                            for n in text("dlb_extra").split(",")
                            if n.strip()
                        ],
                    },
                }
            )

        def on_input_changed(self, event) -> None:
            event.stop()
            if event.input.id in ("dlb_country", "dlb_state"):
                self._sync_deduced()

        def on_input_submitted(self, event) -> None:
            event.stop()

        def on_select_changed(self, event) -> None:
            event.stop()
            if event.select.id == "dlb_demo":
                self._sync_demo()

        def on_checkbox_changed(self, event) -> None:
            event.stop()

        def on_button_pressed(self, event) -> None:
            event.stop()
            if event.button.id == "dlb_save":
                self.action_save()
            else:
                self.dismiss(None)

        def action_save(self) -> None:
            """Avec la démonstration officielle, les champs grisés ne
            bloquent pas : official_ready vide ceux que validate refuse."""
            cfg = self.values()
            if cfg["demo"] == "official":
                cfg = official_ready(cfg)
            errors = sc.validate(cfg)
            if errors:
                self.notify("\n".join(errors), severity="error", markup=False)
                return
            self.dismiss(cfg)

        def action_cancel(self) -> None:
            self.dismiss(None)

    return DolibarrScreen


def dolibarr_screen():
    """La classe DolibarrScreen, construite au premier appel."""
    if not _ECRANS:
        _ECRANS["dolibarr"] = _build_screen()
    return _ECRANS["dolibarr"]


class DolibarrMixin:
    """La configuration Dolibarr d'un formulaire de déploiement.

    Le formulaire hôte fournit ce que PlanMixin, ExtrasMixin et HistoryMixin
    portent déjà : `rows`, `_row_key`, `_row_ids`, `_set_override`,
    `_recompute`, `_hist_touch`, `_hist_wait`, `_extras`, `_row_dolibarr`,
    `_dolibarr_chosen`. Il appelle `dolibarr_init(ctx)` après
    `extras_init`, et nomme `dolibarr_config` dans `_hist_model_attrs`."""

    def dolibarr_init(self, ctx) -> None:
        """Configuration de départ : celle du contexte, normalisée, sinon
        une configuration vierge. Aucune lecture de disque ici."""
        start = (ctx.get("defaults") or {}).get("dolibarr")
        self.dolibarr_config = (
            sc.normalize(start) if isinstance(start, dict) else sc.empty()
        )
        self._extras["dolibarr_sink"] = ctx.get("dolibarr_sink")

    def _dolibarr_prune(self) -> None:
        """Retire « dolibarr » des VM de `vms` qui n'installent pas
        Dolibarr : une rangée revenue à un profil Odoo ne porte pas dans la
        spec une configuration qui ne la concerne plus. La surcharge reste,
        et revient avec le profil Dolibarr. À appeler après la pose des
        commandes imposées, que `install_cmd` porte alors."""
        installe = self._install_state()[0]
        commun = self._profile_cmd()
        for vm in self.vms:
            cmd = vm.get("install_cmd") or commun
            if not installe or qd.profile_app(cmd) != qd.APP_DOLIBARR:
                vm.pop("dolibarr", None)

    def dolibarr_install_values(self) -> dict:
        """{"dolibarr": configuration commune} quand le profil commun ou une
        rangée installe Dolibarr, {} sinon. Une copie : la spec ne partage
        rien avec le modèle que l'historique relève."""
        if not self._dolibarr_chosen():
            return {}
        return {"dolibarr": copy.deepcopy(self.dolibarr_config)}

    def _dolibarr_saved(self, cfg, remember=True) -> None:
        """Après un enregistrement : si `remember`, le rappel garde la
        saisie pour la fois suivante ; puis le plan et l'historique la
        prennent en compte. Un rappel qui échoue n'empêche pas le
        déploiement de s'en servir."""
        sink = self._extras.get("dolibarr_sink") if remember else None
        if sink is not None:
            try:
                sink(cfg)
            except OSError as exc:
                self.notify(
                    t("Dolibarr configuration not kept for next time: %s")
                    % exc,
                    severity="warning",
                    markup=False,
                )
        self._hist_touch()
        self._recompute()

    def action_dolibarr_config(self) -> None:
        """Ouvre l'écran sur la configuration commune."""
        if self._hist_wait(self.action_dolibarr_config):
            return
        if not self._dolibarr_chosen():
            self.notify(t("No VM installs Dolibarr."), severity="warning")
            return

        def done(cfg):
            if cfg is None:
                return
            self.dolibarr_config = cfg
            self._dolibarr_saved(cfg)

        self.push_screen(
            dolibarr_screen()(
                self.dolibarr_config, t("Common Dolibarr configuration")
            ),
            done,
        )

    def action_dolibarr_config_row(self, index: int) -> None:
        """Ouvre l'écran sur la configuration de la rangée `index` : la
        sienne, sinon la commune. Le résultat devient sa surcharge
        « dolibarr », retirée quand il égale la configuration commune. Il
        ne va pas au rappel : la fois suivante part de la commune.

        La VM est retrouvée par sa clé à la fermeture : le plan a pu changer
        pendant que l'écran était ouvert."""
        if self._hist_wait(lambda: self.action_dolibarr_config_row(index)):
            return
        if not (0 <= index < len(self.rows)) or not self._row_dolibarr(index):
            return
        key = self._row_key(index)
        vm = self.rows[index]["vm"]
        start = vm.get("dolibarr") or self.dolibarr_config

        def done(cfg):
            if cfg is None:
                return
            ids = self._row_ids()
            if key not in ids:
                return
            self._set_override(
                ids.index(key),
                "dolibarr",
                None if cfg == self.dolibarr_config else cfg,
            )
            self._dolibarr_saved(cfg, remember=False)

        self.push_screen(
            dolibarr_screen()(
                start, f"{t('Dolibarr configuration')} — {vm['name']}"
            ),
            done,
        )
