#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le tableau de bord de TODO › Execute › Security : une ligne par outil.

Chaque module d'outil de Security expose `resume_tableau_de_bord(base)`,
qui relit sa dernière exécution rangée sous `private/security/` et rend un
dict de `security_tools.resume()`, ou une liste de ces dicts. Ce module les
réunit, du plus grave au moins grave, et les affiche : un écran Textual
quand le terminal et Textual le permettent, un tableau texte sinon.

Lecture seule, sans exception : ni l'écran ni le tableau ne lancent un
outil, n'ouvrent le réseau ou n'écrivent un fichier. Lancer un audit reste
l'affaire du sous-menu de chaque outil.

Les modules sont importés à la demande, par leur nom dans MODULES : un
module absent, ou qui n'expose pas encore `resume_tableau_de_bord`, est
sauté sans un mot ; un module qui lève à l'import ou à la lecture devient
une ligne ETAT_INCONNU qui le nomme, et les autres s'affichent quand même.

Une exécution de plus de JOURS_PERIME jours est signalée périmée : la ligne
le dit, et un état « ok » y devient « attention », puisque l'absence de
constat ne vaut que pour le jour de l'exécution.

Les fonctions du haut sont pures pour se tester sans terminal ; l'écran
Textual est construit par `build_app`, qui seul importe Textual.
"""

import datetime
import importlib
import sys
import unicodedata

from script.todo import security_tools
from script.todo.todo_i18n import t

PAQUET = "script.todo"
# L'ordre d'affichage à état égal suit le nom ; cet ordre-ci est celui de la
# collecte, et donc des lignes ETAT_INCONNU d'un même module.
MODULES = (
    "security_lynis",
    "security_ssh_audit",
    "security_osv",
    "security_gitleaks",
    "security_odoo_config",
    "security_updates",
    "security_trivy",
    "security_testssl",
    "security_bandit",
    "security_hygiene",
)
FONCTION = "resume_tableau_de_bord"
JOURS_PERIME = 30
FORMAT_DATE = "%Y-%m-%d %H:%M"

ICONES = {
    security_tools.ETAT_CRITIQUE: "🔴",
    security_tools.ETAT_ATTENTION: "🟠",
    security_tools.ETAT_INCONNU: "⚪",
    security_tools.ETAT_JAMAIS: "⚫",
    security_tools.ETAT_OK: "🟢",
}

CSS = """
Screen { layout: vertical; }
#head { height: 3; padding: 0 1; background: $panel; color: $text; }
#body { height: 1fr; }
#outils { width: 3fr; border-right: solid $accent; }
#detail { width: 2fr; padding: 0 1; }
"""


def libelle_etat(etat):
    """Le nom lisible d'un état ETAT_*."""
    return {
        security_tools.ETAT_CRITIQUE: t("critical"),
        security_tools.ETAT_ATTENTION: t("needs attention"),
        security_tools.ETAT_INCONNU: t("unknown"),
        security_tools.ETAT_JAMAIS: t("never run"),
        security_tools.ETAT_OK: t("ok"),
    }.get(etat, etat)


# --- Collecte --------------------------------------------------------------


def _rang(etat):
    try:
        return security_tools.ORDRE_ETATS.index(etat)
    except ValueError:
        return security_tools.ORDRE_ETATS.index(security_tools.ETAT_INCONNU)


def _ligne_inconnue(nom, raison):
    """La ligne ETAT_INCONNU d'un module dont la lecture a échoué."""
    return security_tools.resume(
        nom, security_tools.ETAT_INCONNU, f"{nom}: {raison}"
    )


def _normaliser(brut, nom):
    """Un dict rendu par un module, ramené aux champs de `resume()` ; une
    valeur qui n'est pas un dict devient une ligne ETAT_INCONNU."""
    if not isinstance(brut, dict):
        return _ligne_inconnue(nom, t("unexpected summary"))
    details = brut.get("details") or ()
    if isinstance(details, str):
        details = [details]
    ligne = security_tools.resume(
        str(brut.get("outil") or nom),
        brut.get("etat"),
        str(brut.get("titre") or ""),
        str(brut.get("dossier") or ""),
        details,
        cle=str(brut.get("cle") or ""),
    )
    # Une date fournie sans dossier horodaté est gardée telle quelle.
    if not ligne["date"] and brut.get("date"):
        ligne["date"] = str(brut["date"])
    return ligne


def lignes_du_module(nom, base=None, importer=importlib.import_module):
    """Les lignes que rend le module `nom` de PAQUET.

    [] si le module n'existe pas ou n'expose pas FONCTION. Une exception à
    l'import — une dépendance qui manque, une erreur de syntaxe — ou à
    l'appel rend une seule ligne ETAT_INCONNU qui nomme le module.
    """
    complet = f"{PAQUET}.{nom}"
    try:
        module = importer(complet)
    except ModuleNotFoundError as erreur:
        if erreur.name in (complet, PAQUET):
            return []
        return [_ligne_inconnue(nom, erreur)]
    # Un module cassé n'arrête pas les autres ; SystemExit compris, que lève
    # un `sys.exit()` posé au niveau du module.
    except (Exception, SystemExit) as erreur:
        return [_ligne_inconnue(nom, erreur)]
    fonction = getattr(module, FONCTION, None)
    if not callable(fonction):
        return []
    try:
        brut = fonction(base=base)
        if isinstance(brut, (list, tuple)):
            return [_normaliser(b, nom) for b in brut]
        return [_normaliser(brut, nom)]
    # Le protocole dit « ne lève jamais » ; un dict mal formé (des
    # `details` qui ne s'itèrent pas) lève dans `_normaliser`, et devient
    # lui aussi la ligne du module.
    except (Exception, SystemExit) as erreur:
        return [_ligne_inconnue(nom, erreur)]


def age_en_jours(date, maintenant=None):
    """Les jours écoulés depuis `date`, ou None si elle est vide ou
    illisible. Jamais négatif.

    `date` est `AAAA-MM-JJ HH:MM` (celle de `date_du_dossier`) ou une date
    ISO 8601 qu'un module fournit sans dossier horodaté ; un fuseau éventuel
    est retiré, l'heure locale suffisant à compter des jours.
    """
    try:
        moment = datetime.datetime.strptime(date or "", FORMAT_DATE)
    except ValueError:
        try:
            moment = datetime.datetime.fromisoformat(str(date or ""))
        except ValueError:
            return None
        moment = moment.replace(tzinfo=None)
    maintenant = maintenant or datetime.datetime.now()
    return max(0, (maintenant - moment).days)


def marquer_perime(ligne, maintenant=None, jours=JOURS_PERIME):
    """Ajoute à `ligne` `age` (jours, ou None) et `perime` (booléen).

    Une ligne périmée porte une ligne de détail de plus, et un état
    ETAT_OK y devient ETAT_ATTENTION ; les autres états sont déjà plus
    graves et restent.
    """
    ligne["age"] = age_en_jours(ligne.get("date"), maintenant=maintenant)
    ligne["perime"] = ligne["age"] is not None and ligne["age"] > jours
    if ligne["perime"]:
        ligne["details"] = [
            f"⏳ {t('Last run more than %s days ago.') % jours}"
        ] + list(ligne.get("details") or [])
        if ligne["etat"] == security_tools.ETAT_OK:
            ligne["etat"] = security_tools.ETAT_ATTENTION
    return ligne


def trier(lignes):
    """Les lignes du plus grave au moins grave, puis par nom d'outil."""
    return sorted(
        lignes,
        key=lambda x: (_rang(x.get("etat")), str(x.get("outil")).lower()),
    )


def collecter(base=None, modules=MODULES, maintenant=None, importer=None):
    """Toutes les lignes du tableau de bord, marquées et triées.

    `base` est la racine du dépôt (celle de `security_tools.racine()` par
    défaut) ; `importer` remplace `importlib.import_module` dans les tests.
    """
    importer = importer or importlib.import_module
    lignes = []
    for nom in modules:
        for ligne in lignes_du_module(nom, base=base, importer=importer):
            lignes.append(marquer_perime(ligne, maintenant=maintenant))
    return trier(lignes)


# --- Rendu -----------------------------------------------------------------


def date_et_age(ligne):
    """« AAAA-MM-JJ HH:MM · N jours », suivi de ⏳ si la ligne est périmée ;
    la date seule sans âge, "—" sans date."""
    date = ligne.get("date") or ""
    if not date:
        return "—"
    age = ligne.get("age")
    if age is None:
        return date
    texte = f"{date} · {age} {t('days')}"
    return f"{texte} ⏳" if ligne.get("perime") else texte


def dossier_de(ligne, base=None):
    """Le dossier de l'exécution lue, ou à défaut celui des rapports de
    l'outil ; "" quand la ligne ne nomme ni l'un ni l'autre."""
    if ligne.get("dossier"):
        return ligne["dossier"]
    if ligne.get("cle"):
        return security_tools.dossier_rapports(ligne["cle"], base=base)
    return ""


def detail(ligne, base=None):
    """Le panneau de détail d'une ligne : en-tête, détails, dossier."""
    textes = [
        f"{ICONES.get(ligne.get('etat'), ' ')} {ligne.get('outil')}"
        f" — {libelle_etat(ligne.get('etat'))}",
        ligne.get("titre") or "",
        f"{t('Date:')} {date_et_age(ligne)}",
    ]
    details = [str(d) for d in ligne.get("details") or []]
    if details:
        textes += [""] + details
    dossier = dossier_de(ligne, base=base)
    if dossier:
        textes += ["", f"{t('Reports folder:')} {dossier}"]
    return "\n".join(textes)


def bilan(lignes):
    """« 🔴 1 · 🟠 2 · … » : le nombre de lignes par état présent, dans
    l'ordre de gravité."""
    comptes = {}
    for ligne in lignes:
        comptes[ligne.get("etat")] = comptes.get(ligne.get("etat"), 0) + 1
    return " · ".join(
        f"{ICONES[etat]} {libelle_etat(etat)} {comptes[etat]}"
        for etat in security_tools.ORDRE_ETATS
        if comptes.get(etat)
    )


def largeur(texte):
    """Les colonnes qu'occupe `texte` au terminal : deux pour un caractère
    large (les pastilles d'état), zéro pour un caractère combinant ou un
    sélecteur de variante, un pour le reste."""
    total = 0
    for car in texte:
        if unicodedata.combining(car) or unicodedata.category(car) in (
            "Mn",
            "Me",
            "Cf",
        ):
            continue
        total += 2 if unicodedata.east_asian_width(car) in ("W", "F") else 1
    return total


def _colonne(textes, largeur_max):
    return min(largeur_max, max((largeur(x) for x in textes), default=0))


def _cadrer(texte, colonnes):
    """`texte` coupé par « … » puis complété d'espaces jusqu'à `colonnes`
    colonnes du terminal."""
    if largeur(texte) > colonnes:
        while texte and largeur(texte) > colonnes - 1:
            texte = texte[:-1]
        texte += "…"
    return texte + " " * (colonnes - largeur(texte))


def texte_tableau(lignes, base=None):
    """Le tableau de bord en texte : bilan, tableau, puis le détail de
    chaque ligne qui porte des détails, avec son dossier. Même contenu que
    l'écran Textual, où une ligne sans détail montre aussi son dossier."""
    if not lignes:
        return t("No security tool provides a summary.")
    entete = (t("Tool"), t("State"), t("Date"), t("Title"))
    rangees = [
        (
            str(x.get("outil") or ""),
            f"{ICONES.get(x.get('etat'), ' ')} {libelle_etat(x.get('etat'))}",
            date_et_age(x),
            str(x.get("titre") or ""),
        )
        for x in lignes
    ]
    largeurs = [
        _colonne([entete[i]] + [r[i] for r in rangees], borne)
        for i, borne in enumerate((24, 22, 34, 70))
    ]

    def formater(rangee):
        return "  ".join(
            _cadrer(c, largeurs[i]) for i, c in enumerate(rangee)
        ).rstrip()

    sortie = [
        f"── {t('Security dashboard')} ──",
        bilan(lignes),
        t("Read only: nothing is run from here."),
        "",
        formater(entete),
        formater(tuple("─" * n for n in largeurs)),
    ]
    sortie += [formater(r) for r in rangees]
    for ligne in lignes:
        if ligne.get("details"):
            sortie += ["", detail(ligne, base=base)]
    return "\n".join(sortie)


# --- Écran Textual ---------------------------------------------------------


def build_app(charger, base=None):
    """L'application Textual du tableau de bord. Importe Textual ici
    seulement, pour que le module reste importable sans lui.

    `charger()` rend les lignes (`collecter` en temps normal) : appelé au
    montage, puis à chaque `r`. Les cellules et le détail passent en texte
    brut, sans balisage : un « [AUTH-9999] » de Lynis n'est pas une balise.
    """
    from rich.text import Text
    from textual.app import App, ComposeResult
    from textual.containers import Horizontal, VerticalScroll
    from textual.widgets import DataTable, Footer, Header, Static

    class TableauDeBordApp(App):
        CSS = globals()["CSS"]
        BINDINGS = [
            ("q,escape", "quit", t("Quit")),
            ("r", "rafraichir", t("Refresh")),
        ]

        def __init__(self):
            super().__init__()
            self.lignes = []

        def compose(self) -> ComposeResult:
            yield Header()
            yield Static("", id="head", markup=False)
            with Horizontal(id="body"):
                yield DataTable(id="outils", cursor_type="row")
                with VerticalScroll(id="detail"):
                    yield Static("", id="corps", markup=False)
            yield Footer()

        def on_mount(self):
            self.title = t("Security dashboard")
            table = self.query_one("#outils", DataTable)
            table.add_columns(t("Tool"), t("State"), t("Date"), t("Title"))
            self.action_rafraichir()

        def action_rafraichir(self):
            """Relit les lignes et garde le curseur sur la même rangée,
            bornée au nouveau nombre de lignes."""
            self.lignes = charger()
            table = self.query_one("#outils", DataTable)
            rangee = table.cursor_row if table.row_count else 0
            table.clear()
            for ligne in self.lignes:
                table.add_row(
                    Text(str(ligne.get("outil") or "")),
                    Text(ICONES.get(ligne.get("etat"), " ")),
                    Text(date_et_age(ligne)),
                    Text(str(ligne.get("titre") or "")),
                )
            self.query_one("#head", Static).update(
                f"{bilan(self.lignes)}\n"
                f"{t('Read only: nothing is run from here.')}"
            )
            rangee = max(0, min(rangee, len(self.lignes) - 1))
            if self.lignes:
                table.move_cursor(row=rangee)
            self._montrer(rangee)

        def _montrer(self, index):
            corps = self.query_one("#corps", Static)
            if not self.lignes:
                corps.update(t("No security tool provides a summary."))
                return
            index = max(0, min(index, len(self.lignes) - 1))
            corps.update(detail(self.lignes[index], base=base))

        def on_data_table_row_highlighted(self, event):
            if event.data_table.id == "outils":
                self._montrer(event.cursor_row)

        def on_data_table_row_selected(self, event):
            if event.data_table.id == "outils":
                self._montrer(event.cursor_row)
                self.query_one("#detail", VerticalScroll).focus()

    return TableauDeBordApp()


def ouvrir_ecran(charger, base=None, run_app=True, assurer=None, flux=None):
    """Ouvre l'écran Textual ; rend True s'il s'est ouvert (ou, avec
    `run_app=False`, l'application construite), False sinon — et dit
    pourquoi, pour que le tableau texte qui suit ne passe pas pour l'écran.

    Hors terminal, ou Textual absent et son installation refusée, rien ne
    s'ouvre. `assurer` remplace `textual_setup.ensure` dans les tests ;
    `flux` est le couple (entrée, sortie) dont on vérifie qu'il est un TTY.
    """
    entree, sortie = flux or (sys.stdin, sys.stdout)
    try:
        terminal = entree.isatty() and sortie.isatty()
    except (AttributeError, ValueError):
        terminal = False
    if not terminal:
        print(f"ℹ️  {t('Not a terminal: showing the text report instead.')}")
        return False
    if assurer is None:
        from script.todo import textual_setup

        assurer = textual_setup.ensure
    if not assurer():
        return False
    try:
        app = build_app(charger, base=base)
    except ImportError:
        print(
            f"ℹ️  {t('Textual is missing from this interpreter:')}"
            f" {sys.executable}"
        )
        return False
    if not run_app:
        return app
    app.run()
    return True


# --- Menu ------------------------------------------------------------------


class SecurityDashboardMenuMixin(security_tools.SecurityToolMixin):
    """TODO › Execute › Security › Security dashboard."""

    def execute_security_dashboard(self):
        """Ouvre le tableau de bord : l'écran Textual s'il s'ouvre, le
        tableau texte sinon. Rien n'y lance un outil."""
        if self._tdb_ouvrir_ecran():
            return
        print(texte_tableau(self._tdb_collecter()))

    def _tdb_collecter(self):
        return collecter()

    def _tdb_ouvrir_ecran(self):
        return ouvrir_ecran(self._tdb_collecter)
