# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le formulaire de test_module.py : un module Odoo, sa base jetable et
chaque option de test qu'Odoo 18 accepte pour lui.

Deux couches. Les fonctions de tête sont PURES — valeurs initiales tirées
d'une configuration, lecture et contrôle des champs, ligne de commande
qui en résulte — et se testent sans Textual. L'écran, dans `run_tui`,
importe Textual à l'appel : test_module.py n'importe ce module qu'au
moment d'ouvrir le formulaire, après le test du terminal.

Le formulaire ne lance rien : il rend la ligne de commande de
test_module.py, que celui-ci relit par le même analyseur que sa ligne de
commande. Les deux chemins ne peuvent donc pas diverger.
"""

import os
import shlex
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if RACINE not in sys.path:
    sys.path.append(RACINE)

from script.test import test_module as tm  # noqa: E402

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


# Les champs texte, dans l'ordre de l'écran : (clé, libellé, aide). La clé
# est l'attribut de la configuration de test_module.py ; l'aide se lit
# sous le champ.
CHAMPS_TEXTE = (
    ("module", "Module to test", "Required. Its name, as in its folder."),
    ("db", "Disposable database", "Dropped first if it exists. Empty: test_MODULE."),
    ("extra", "Extra modules", "Installed before the tests: m1,m2."),
    ("test_tags", "Test tags", tm.AIDE_TAGS),
    ("test_file", "Test file", tm.AIDE_FICHIER),
    (
        "log_handler",
        "Log handlers",
        "PREFIX:LEVEL, separated by spaces, e.g. odoo.sql_db:DEBUG.",
    ),
    (
        "without_demo",
        "Without demo data",
        "all, or m1,m2: modules installed by the test run without demo data.",
    ),
    ("screenshots", "Screenshots folder", "Browser tests: DIR/<database>/screenshots."),
    ("screencasts", "Screencasts folder", "Browser tests: DIR/<database>/screencasts."),
    ("failure_retries", "Failure retries", "Run a failed test again, up to N times."),
    (
        "max_failed_tests",
        "Max failed tests",
        "Stop after N failed tests. Empty: never.",
    ),
    ("browser_bin", "Browser binary", "Chrome used by the browser tests."),
    ("http_port", "HTTP port", "Empty: a free port, drawn at launch."),
    ("odoo_args", "Other Odoo options", "Passed as is, shell quoting, e.g. --dev xml."),
)

# Le libellé de chaque mode, dans la liste « Mode ».
LIBELLES_MODE = {
    "update": "update: install, then test with -u",
    "install": "install: test while installing, with -i",
}

# Chaque champ texte et la fonction qui le contrôle. Ce sont les types de
# l'analyseur de test_module.py : un champ accepté ici l'est aussi là.
CONTROLES = {
    "module": tm._module,
    "db": tm._base,
    "extra": tm._liste_modules,
    "without_demo": lambda v: v if v == "all" else tm._liste_modules(v),
    "failure_retries": tm._entier_positif,
    "max_failed_tests": tm._entier_positif,
    "http_port": tm._entier_positif,
}


def valeurs_de(config):
    """Les valeurs initiales du formulaire, tirées d'une configuration de
    test_module.py : du texte pour les champs, des booléens pour les cases."""
    valeurs = {}
    for cle, _libelle, _aide in CHAMPS_TEXTE:
        valeur = getattr(config, cle, None)
        if cle == "log_handler":
            valeur = " ".join(valeur or [])
        elif cle == "odoo_args":
            valeur = shlex.join(valeur or [])
        elif cle in ("failure_retries", "max_failed_tests", "http_port"):
            valeur = str(valeur) if valeur else ""
        valeurs[cle] = valeur or ""
    valeurs["mode"] = getattr(config, "mode", None) or "update"
    valeurs["log_level"] = getattr(config, "log_level", None) or tm.NIVEAU_DEFAUT
    valeurs["coverage"] = bool(getattr(config, "coverage", False))
    valeurs["keep"] = bool(getattr(config, "keep", False))
    return valeurs


def erreurs(valeurs):
    """Les erreurs des champs, une phrase chacune ; vide quand tout passe."""
    lst = []
    if not valeurs.get("module", "").strip():
        lst.append(t("The module to test is required."))
    for cle, controle in CONTROLES.items():
        valeur = valeurs.get(cle, "").strip()
        if not valeur:
            continue
        try:
            controle(valeur)
        except Exception as erreur:  # noqa: BLE001
            lst.append(f"{t(libelle(cle))}: {erreur}")
    try:
        shlex.split(valeurs.get("odoo_args", ""))
    except ValueError as erreur:
        lst.append(f"{t(libelle('odoo_args'))}: {erreur}")
    return lst


def libelle(cle):
    for nom, texte, _aide in CHAMPS_TEXTE:
        if nom == cle:
            return texte
    return cle


def argv_de(valeurs):
    """La ligne de commande de test_module.py qui porte `valeurs`, sans le
    nom du script. À n'appeler que sur des valeurs sans `erreurs`."""
    argv = [valeurs["module"].strip()]
    options = (
        "db",
        "extra",
        "test_tags",
        "test_file",
        "without_demo",
        "screenshots",
        "screencasts",
        "failure_retries",
        "max_failed_tests",
        "browser_bin",
        "http_port",
    )
    for cle in options:
        valeur = valeurs.get(cle, "").strip()
        if valeur:
            # « --option=valeur » : un filtre de tags commence souvent par
            # « - », qu'argparse lirait sinon comme une option.
            argv.append(f"--{cle.replace('_', '-')}={valeur}")
    for cle in ("mode", "log_level"):
        if valeurs.get(cle) and valeurs[cle] != tm.DEFAUTS[cle]:
            argv.append(f"--{cle.replace('_', '-')}={valeurs[cle]}")
    for handler in valeurs.get("log_handler", "").split():
        argv.append(f"--log-handler={handler}")
    for drapeau in ("coverage", "keep"):
        if valeurs.get(drapeau):
            argv.append(f"--{drapeau}")
    odoo_args = shlex.split(valeurs.get("odoo_args", ""))
    if odoo_args:
        argv += ["--", *odoo_args]
    return argv


def apercu(valeurs):
    """Le texte sous le formulaire : la commande qui sera lancée, ou les
    erreurs qui l'empêchent."""
    lst = erreurs(valeurs)
    if lst:
        return "\n".join(f"❌ {ligne}" for ligne in lst)
    commande = shlex.join([tm.COMMANDE, *argv_de(valeurs)])
    base = valeurs.get("db", "").strip() or f"test_{valeurs['module'].strip()}"
    if valeurs.get("keep"):
        sort = t("Database {name}, kept after the tests.")
    else:
        sort = t("Database {name}, dropped after the tests.")
    return f"{t('Command:')} {commande}\n{sort.format(name=base)}"


CSS = """
#form { height: 1fr; padding: 0 1; }
.label { color: $accent; text-style: bold; padding: 1 0 0 0; }
.help { color: $text-muted; }
#checks { height: auto; padding: 1 0 0 0; }
#preview { height: auto; max-height: 8; border: solid $accent; padding: 0 1; }
#buttons { height: auto; padding: 0 1; }
#buttons Button { margin: 0 2 0 0; }
"""


def champs(initiales, modules):
    """Les widgets des champs, dans l'ordre de CHAMPS_TEXTE : un titre, la
    saisie, sa ligne d'aide. Le mode suit les modules en plus, le niveau
    de journal suit le fichier de test. Le nom du module se complète
    depuis `modules`."""
    from rich.text import Text
    from textual.suggester import SuggestFromList
    from textual.widgets import Input, Select, Static

    for cle, texte, aide in CHAMPS_TEXTE:
        yield Static(t(texte), classes="label")
        suggestion = None
        if cle == "module" and modules:
            suggestion = SuggestFromList(modules, case_sensitive=False)
        yield Input(value=initiales[cle], id=f"f_{cle}", suggester=suggestion)
        # Text brut : l'aide des tags porte des crochets.
        yield Static(Text(t(aide)), classes="help")
        if cle == "extra":
            yield Static(t("Mode"), classes="label")
            yield Select(
                [(t(LIBELLES_MODE[m]), m) for m in tm.MODES],
                value=initiales["mode"],
                allow_blank=False,
                id="f_mode",
            )
        if cle == "test_file":
            yield Static(t("Log level"), classes="label")
            yield Select(
                [(n, n) for n in tm.NIVEAUX_LOG],
                value=initiales["log_level"],
                allow_blank=False,
                id="f_log_level",
            )


def lire_widgets(query_one):
    """L'état du formulaire, sous la forme que lisent les fonctions pures
    de tête. `query_one` est celui de l'application montée."""
    from textual.widgets import Checkbox, Input, Select

    valeurs = {
        cle: query_one(f"#f_{cle}", Input).value for cle, _texte, _aide in CHAMPS_TEXTE
    }
    for cle in ("mode", "log_level"):
        valeurs[cle] = query_one(f"#f_{cle}", Select).value
    for cle in ("coverage", "keep"):
        valeurs[cle] = query_one(f"#f_{cle}", Checkbox).value
    return valeurs


def run_tui(config, run_app=True, modules=None):
    """Ouvrir le formulaire, prérempli de `config`.

    Rend la ligne de commande de test_module.py (sans le nom du script),
    ou None sur annulation. `run_app=False` rend l'application sans la
    lancer, pour les tests headless. `modules` nourrit la complétion du
    nom de module ; None les lit dans l'addons_path de la configuration.
    """
    from rich.text import Text
    from textual.app import App, ComposeResult
    from textual.containers import Horizontal, VerticalScroll
    from textual.widgets import Button, Checkbox, Footer, Header, Input, Static

    if modules is None:
        modules = tm.modules_disponibles()
    initiales = valeurs_de(config)
    resultat = {"argv": None}

    class Formulaire(App):
        CSS = globals()["CSS"]
        BINDINGS = [
            ("f5", "lancer", t("Run")),
            ("ctrl+r", "lancer", t("Run")),
            ("escape", "annuler", t("Cancel")),
        ]

        def compose(self) -> ComposeResult:
            yield Header()
            with VerticalScroll(id="form"):
                yield from champs(initiales, modules)
                with Horizontal(id="checks"):
                    yield Checkbox(
                        t("Code coverage"), value=initiales["coverage"], id="f_coverage"
                    )
                    yield Checkbox(
                        t("Keep the database"), value=initiales["keep"], id="f_keep"
                    )
            yield Static("", id="preview")
            with Horizontal(id="buttons"):
                yield Button(t("Run"), id="lancer", variant="primary")
                yield Button(t("Cancel"), id="annuler")
            yield Footer()

        def on_mount(self) -> None:
            self.title = t("Test an Odoo module")
            self.query_one("#f_module", Input).focus()
            self._rafraichir()

        def valeurs(self):
            return lire_widgets(self.query_one)

        def _rafraichir(self):
            # Text brut : un filtre de tags ou une option porte des
            # crochets, que le balisage prendrait pour les siens.
            self.query_one("#preview", Static).update(Text(apercu(self.valeurs())))

        def on_input_changed(self, _event) -> None:
            self._rafraichir()

        # Tout changement redessine l'aperçu, d'où qu'il vienne.
        on_select_changed = on_input_changed
        on_checkbox_changed = on_input_changed

        def on_button_pressed(self, event) -> None:
            if event.button.id == "lancer":
                self.action_lancer()
            else:
                self.action_annuler()

        def action_lancer(self) -> None:
            valeurs = self.valeurs()
            lst = erreurs(valeurs)
            if lst:
                self.notify("\n".join(lst), severity="error")
                return
            resultat["argv"] = argv_de(valeurs)
            self.exit()

        def action_annuler(self) -> None:
            resultat["argv"] = None
            self.exit()

    app = Formulaire()
    # Lu par les tests headless, qui pilotent l'app sans écran.
    app._resultat = resultat
    if not run_app:
        return app
    app.run()
    return resultat["argv"]
