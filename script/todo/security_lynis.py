#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Lynis : l'audit de durcissement du système, et la lecture de ses rapports.

Lynis inspecte le système hôte — noyau, authentification, SSH, pare-feu,
paquets, permissions — et écrit deux fichiers : un rapport `clé=valeur`
lisible par machine et un journal qui détaille chaque test. Ce module pose
Lynis par le gestionnaire de paquets de la machine, range chaque audit dans
son propre dossier horodaté, puis lit ces fichiers : résumé, constats
filtrés, détail d'un test, comparaison de deux audits, export Markdown.

Les rapports vont dans `private/security/lynis/`, que `.gitignore` exclut :
un audit décrit les faiblesses d'une machine nommée, et `private/` peut être
poussé vers un dépôt. Le dossier est créé en 0700 et les fichiers rendus à
l'utilisateur en 0600 après un audit lancé par sudo.

Les fonctions du haut sont pures — chaînes et listes en entrée, structures en
sortie — pour se tester sans Lynis ; le mixin du bas porte le dialogue.
"""

import datetime
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections import Counter, namedtuple

import click

from script.todo import security_tools, todo_install
from script.todo.todo_i18n import t

BINAIRE = "lynis"
# Le paquet porte le même nom dans les quatre familles.
PAQUETS = {famille: [BINAIRE] for famille in todo_install.FAMILIES}
# Les dérivées de RHEL ne livrent Lynis que par EPEL ; Fedora l'a dans ses
# dépôts. epel-release s'installe donc avant, sur ces seuls ID.
OS_ID_EPEL = ("rhel", "centos", "almalinux", "rocky")
URL_PROJET = "https://cisofy.com/lynis/"
URL_SOURCES = "https://github.com/CISOfy/lynis"
# Chaque test a sa fiche publique, qui explique le contrôle et le correctif.
URL_CONTROLE = "https://cisofy.com/lynis/controls/{}/"

NOM_RAPPORT = "lynis-report.dat"
NOM_JOURNAL = "lynis.log"
NOM_MARKDOWN = "lynis-report.md"
# Le préfixe du nom de dossier se trie comme la date : le plus récent est le
# dernier par ordre alphabétique.
FORMAT_HORODATAGE = "%Y%m%d-%H%M%S"

MODE_COMPLET = "full"
MODE_SANS_PRIVILEGE = "unprivileged"
MODE_GROUPE = "group"

# Constat d'un audit : `genre` vaut "warning" ou "suggestion" ; `details` et
# `solution` valent "" quand Lynis écrit « - ».
Constat = namedtuple(
    "Constat", ("genre", "test_id", "message", "details", "solution")
)

# Le journal ouvre chaque test par cette ligne ; la suivante du même genre,
# ou un séparateur de section, le ferme.
_DEBUT_TEST = re.compile(r"Performing test ID (\S+)")
_SEPARATEUR = re.compile(r"^.*={3}-{5,}")
_ID_GROUPE_VALIDE = re.compile(r"^[A-Za-z0-9_.-]+$")


# --- Installation ----------------------------------------------------------


# Debian pose lynis dans /usr/sbin, absent du PATH d'un utilisateur
# ordinaire : sans ces replis, un Lynis installé passe pour absent.
REPLIS_SBIN = ("/usr/sbin", "/usr/local/sbin", "/sbin")


def binaire(which=shutil.which, replis=REPLIS_SBIN):
    """Le chemin de lynis, par le PATH puis les dossiers sbin ; ou None."""
    trouve = which(BINAIRE)
    if trouve:
        return trouve
    for dossier in replis:
        candidat = os.path.join(dossier, BINAIRE)
        if os.path.isfile(candidat) and os.access(candidat, os.X_OK):
            return candidat
    return None


def install_plan(famille=None, os_id=None, plateforme=None, which=None):
    """Les étapes qui posent Lynis ici, en listes d'arguments.

    Les quatre familles de `todo_install`, avec EPEL d'abord sur une dérivée
    de RHEL ; Homebrew sur macOS. Liste vide quand aucun de ces chemins
    n'existe : l'appelant dit alors où trouver les sources, plutôt que de
    proposer une commande qui échouera après le mot de passe sudo.
    """
    which = which or shutil.which
    plateforme = plateforme or sys.platform
    if plateforme == "darwin":
        return [["brew", "install", BINAIRE]] if which("brew") else []
    famille = famille or todo_install.family()
    if not famille:
        return []
    etapes = todo_install.install_steps(PAQUETS, famille=famille)
    os_id = todo_install.os_id() if os_id is None else os_id
    if etapes and famille == "dnf" and os_id in OS_ID_EPEL:
        etapes.insert(
            0, todo_install.install_command(["epel-release"], famille="dnf")
        )
    return etapes


def upgrade_plan(famille=None, plateforme=None, which=None):
    """Les étapes qui mettent Lynis à jour. Vide si aucun chemin connu.

    apt-get, pacman et zypper mettent à jour par leur commande
    d'installation ; dnf et Homebrew répondent « déjà installé » et
    demandent leur verbe `upgrade`.
    """
    which = which or shutil.which
    plateforme = plateforme or sys.platform
    if plateforme == "darwin":
        return [["brew", "upgrade", BINAIRE]] if which("brew") else []
    famille = famille or todo_install.family()
    if famille == "dnf":
        return [["sudo", "dnf", "upgrade", "-y", BINAIRE]]
    if not famille:
        return []
    return todo_install.install_steps(PAQUETS, famille=famille)


# --- Audit -----------------------------------------------------------------


def racine():
    """La racine du dépôt, quel que soit le répertoire courant."""
    return os.path.normpath(
        os.path.join(os.path.dirname(__file__), "..", "..")
    )


def dossier_rapports(base=None):
    """Le dossier qui reçoit un sous-dossier par audit."""
    return os.path.join(base or racine(), "private", "security", "lynis")


def nom_dossier_audit(mode, groupe=None, maintenant=None):
    """`AAAAMMJJ-HHMMSS_<mode>[-<groupe>]` : la date d'abord, pour le tri."""
    maintenant = maintenant or datetime.datetime.now()
    suffixe = f"{mode}-{groupe}" if groupe else mode
    return f"{maintenant.strftime(FORMAT_HORODATAGE)}_{suffixe}"


def groupe_valide(groupe):
    """Un nom de groupe Lynis : lettres, chiffres, `_ . -`. Refuse ce qui
    entrerait dans un nom de dossier ou une commande comme autre chose."""
    return bool(groupe and _ID_GROUPE_VALIDE.match(groupe))


def commande_audit(
    mode, rapport, journal, groupe=None, est_root=None, lynis=BINAIRE
):
    """La commande d'un audit, en liste d'arguments.

    `--quick` retire les pauses entre sections ; `--report-file` et
    `--log-file` détournent les deux fichiers de /var/log vers le dossier de
    l'audit. Le mode sans privilège (`--pentest`) tourne sans sudo et saute
    les tests qui exigent root. sudo est omis quand le processus est déjà
    root. `lynis` est le chemin du binaire, quand il n'est pas sur le PATH.
    """
    if est_root is None:
        est_root = os.geteuid() == 0
    commande = [lynis, "audit", "system", "--quick"]
    if mode == MODE_SANS_PRIVILEGE:
        commande.append("--pentest")
    elif not est_root:
        commande.insert(0, "sudo")
    if mode == MODE_GROUPE:
        if not groupe_valide(groupe):
            raise ValueError(groupe)
        commande += ["--tests-from-group", groupe]
    return commande + ["--report-file", rapport, "--log-file", journal]


def commande_rendre(fichiers, uid=None, gid=None):
    """Le chown qui rend à l'utilisateur les fichiers écrits par root."""
    uid = os.getuid() if uid is None else uid
    gid = os.getgid() if gid is None else gid
    return ["sudo", "chown", f"{uid}:{gid}", *fichiers]


def groupes_depuis_sortie(sortie):
    """Les groupes de tests lus dans la sortie de `lynis show groups`, un par
    ligne ; les lignes qui ne sont pas un nom de groupe sont écartées."""
    groupes = []
    for ligne in sortie.splitlines():
        nom = ligne.strip()
        if groupe_valide(nom) and nom not in groupes:
            groupes.append(nom)
    return groupes


# --- Rapports --------------------------------------------------------------


class Rapport:
    """Le contenu d'un `lynis-report.dat`.

    Le fichier porte une paire `clé=valeur` par ligne ; une clé suivie de
    `[]` se répète et forme une liste. `valeurs` garde les scalaires,
    `listes` les répétées, et les propriétés nomment ce qu'on en lit.
    """

    def __init__(self, texte, dossier=""):
        self.dossier = dossier
        self.valeurs = {}
        self.listes = {}
        for ligne in texte.splitlines():
            if not ligne or ligne.startswith("#") or "=" not in ligne:
                continue
            cle, valeur = ligne.split("=", 1)
            if cle.endswith("[]"):
                self.listes.setdefault(cle[:-2], []).append(valeur)
            else:
                self.valeurs[cle] = valeur

    @classmethod
    def lire(cls, dossier):
        """Le rapport du dossier d'un audit ; lève OSError s'il est
        illisible."""
        with open(
            os.path.join(dossier, NOM_RAPPORT),
            encoding="utf-8",
            errors="replace",
        ) as fichier:
            return cls(fichier.read(), dossier=dossier)

    @property
    def nom(self):
        return os.path.basename(self.dossier.rstrip(os.sep))

    @property
    def indice(self):
        """L'indice de durcissement, de 0 à 100, ou None s'il manque."""
        try:
            return int(self.valeurs.get("hardening_index", ""))
        except ValueError:
            return None

    @property
    def date(self):
        return self.valeurs.get("report_datetime_start", "")

    @property
    def version(self):
        return self.valeurs.get("lynis_version", "")

    @property
    def systeme(self):
        return (
            self.valeurs.get("os_fullname")
            or " ".join(
                v
                for v in (
                    self.valeurs.get("os_name", ""),
                    self.valeurs.get("os_version", ""),
                )
                if v
            )
            or self.valeurs.get("os", "")
        )

    @property
    def tests_faits(self):
        """Le nombre de tests exécutés."""
        brut = self.valeurs.get("lynis_tests_done", "")
        if brut.isdigit():
            return int(brut)
        executes = self.valeurs.get("tests_executed", "")
        return len([x for x in executes.split("|") if x])

    @property
    def avertissements(self):
        return _constats(self.listes.get("warning", []), "warning")

    @property
    def suggestions(self):
        return _constats(self.listes.get("suggestion", []), "suggestion")

    @property
    def constats(self):
        return self.avertissements + self.suggestions


def _constats(lignes, genre):
    """Les constats d'une liste `warning[]` ou `suggestion[]`.

    Chaque valeur est `TEST-ID|message|détails|solution|` ; Lynis écrit « - »
    pour un champ vide, rendu ici par "".
    """
    resultat = []
    for ligne in lignes:
        champs = [c.strip() for c in ligne.split("|")]
        champs += [""] * (4 - len(champs))
        test_id, message, details, solution = champs[:4]
        resultat.append(
            Constat(
                genre,
                test_id,
                message,
                "" if details == "-" else details,
                "" if solution == "-" else solution,
            )
        )
    return resultat


def categorie(test_id):
    """Le préfixe d'un identifiant de test : `SSH` pour `SSH-7408`."""
    return test_id.split("-", 1)[0] if test_id else ""


def par_categorie(constats):
    """[(catégorie, nombre)], la plus chargée d'abord."""
    return Counter(categorie(c.test_id) for c in constats).most_common()


def filtrer(constats, filtre):
    """Les constats dont l'identifiant ou la catégorie commence par `filtre`,
    sans égard à la casse ; tous si `filtre` est vide."""
    filtre = (filtre or "").strip().upper()
    if not filtre:
        return list(constats)
    return [c for c in constats if c.test_id.upper().startswith(filtre)]


def url_controle(test_id):
    """La fiche publique du test, qui explique le contrôle et le correctif."""
    return URL_CONTROLE.format(test_id)


def rapports_connus(dossier=None):
    """Les dossiers d'audit qui portent un rapport, le plus récent d'abord."""
    dossier = dossier or dossier_rapports()
    try:
        noms = os.listdir(dossier)
    except OSError:
        return []
    return [
        os.path.join(dossier, nom)
        for nom in sorted(noms, reverse=True)
        if os.path.isfile(os.path.join(dossier, nom, NOM_RAPPORT))
    ]


def _cle(constat):
    """Ce qui fait qu'un constat est « le même » d'un audit à l'autre :
    les détails en font partie, une suggestion SSH visant une autre option
    est un autre constat."""
    return (constat.genre, constat.test_id, constat.message, constat.details)


def comparer(ancien, nouveau):
    """Ce qui change de l'audit `ancien` à l'audit `nouveau`.

    Rend un dict : `indice` (avant, après), `apparus` et `resolus`, deux
    listes de constats dans l'ordre du rapport qui les porte.
    """
    avant = {_cle(c) for c in ancien.constats}
    apres = {_cle(c) for c in nouveau.constats}
    return {
        "indice": (ancien.indice, nouveau.indice),
        "apparus": [c for c in nouveau.constats if _cle(c) not in avant],
        "resolus": [c for c in ancien.constats if _cle(c) not in apres],
    }


def section_journal(texte, test_id):
    """Les lignes du journal qui concernent `test_id`.

    D'abord le bloc du test, de son « Performing test ID » au début du test
    suivant ou au prochain séparateur de section ; puis, hors de ce bloc,
    les lignes qui le citent (le constat que Lynis répète en fin d'audit).
    Liste vide si le test n'apparaît nulle part.
    """
    lignes = texte.splitlines()
    bloc, dans_bloc = [], False
    for ligne in lignes:
        debut = _DEBUT_TEST.search(ligne)
        if debut:
            dans_bloc = debut.group(1) == test_id
        elif _SEPARATEUR.match(ligne):
            dans_bloc = False
        if dans_bloc:
            bloc.append(ligne)
    deja = set(bloc)
    citations = [
        ligne for ligne in lignes if test_id in ligne and ligne not in deja
    ]
    return bloc + citations


def en_markdown(rapport):
    """Le rapport en Markdown : en-tête, puis avertissements et suggestions
    en tableaux, chaque test lié à sa fiche publique."""

    def cellule(texte):
        return (texte or "").replace("|", "\\|").replace("\n", " ")

    lignes = [
        f"# Lynis — {rapport.nom}",
        "",
        f"- {t('Hardening index:')} {_indice_lisible(rapport.indice)}",
        f"- {t('Date:')} {rapport.date}",
        f"- {t('System:')} {rapport.systeme}",
        f"- {t('Lynis version:')} {rapport.version}",
        f"- {t('Tests performed:')} {rapport.tests_faits}",
        "",
    ]
    for titre, constats in (
        (t("Warnings"), rapport.avertissements),
        (t("Suggestions"), rapport.suggestions),
    ):
        lignes += [f"## {titre} ({len(constats)})", ""]
        if not constats:
            lignes += [t("None."), ""]
            continue
        lignes += [
            f"| {t('Test')} | {t('Finding')} | {t('Details')} |"
            f" {t('Solution')} |",
            "|---|---|---|---|",
        ]
        for c in constats:
            lignes.append(
                f"| [{c.test_id}]({url_controle(c.test_id)})"
                f" | {cellule(c.message)} | {cellule(c.details)}"
                f" | {cellule(c.solution)} |"
            )
        lignes.append("")
    return "\n".join(lignes)


def _indice_lisible(indice):
    return "?" if indice is None else f"{indice}/100"


# --- Tableau de bord -------------------------------------------------------

NOM_TABLEAU = "Lynis"
# Le nom du dossier sous private/security/, celui de dossier_rapports().
CLE_TABLEAU = "lynis"
# Les avertissements cités un à un dans le détail ; le compte dit le reste.
AVERTISSEMENTS_CITES = 5


def resume_tableau_de_bord(base=None):
    """La ligne de Lynis au tableau de bord, lue dans le dernier audit rangé
    sous `base` (la racine du dépôt par défaut).

    ETAT_CRITIQUE dès que le rapport porte un `warning[]` : la
    documentation de Lynis les décrit comme des évènements qui demandent
    une action. ETAT_ATTENTION quand il ne porte que des `suggestion[]`,
    une marge d'amélioration selon la même documentation — l'état ordinaire
    d'un hôte qui n'a pas suivi chaque conseil de durcissement —, ou quand
    l'indice de durcissement manque : Lynis l'écrit à la fin de l'audit,
    donc un rapport sans lui vient d'un audit inachevé, dont l'absence de
    constat ne prouve rien. ETAT_OK sinon. L'indice, dans le titre, nuance
    l'état sans le décider : Lynis ne publie aucun seuil. Rend
    `resume_jamais` sans audit rangé, ETAT_INCONNU sur un rapport
    illisible ; ne lance rien et ne lève jamais.
    """
    dossier = ""
    try:
        rapports = rapports_connus(dossier_rapports(base))
        if not rapports:
            return security_tools.resume_jamais(NOM_TABLEAU, cle=CLE_TABLEAU)
        dossier = rapports[0]
        rapport = Rapport.lire(dossier)
        avertissements = rapport.avertissements
        suggestions = rapport.suggestions
        if avertissements:
            etat = security_tools.ETAT_CRITIQUE
        elif suggestions or rapport.indice is None:
            etat = security_tools.ETAT_ATTENTION
        else:
            etat = security_tools.ETAT_OK
        titre = t("Hardening index %s, %s warning(s), %s suggestion(s)") % (
            _indice_lisible(rapport.indice),
            len(avertissements),
            len(suggestions),
        )
        details = []
        if rapport.indice is None:
            details.append(
                f"⚠ {t('No hardening index: the audit did not finish.')}"
            )
        if _mode_du_dossier(dossier) == MODE_SANS_PRIVILEGE:
            details.append(t("Audit without privileges"))
        if rapport.systeme:
            details.append(f"{t('System:')} {rapport.systeme}")
        if rapport.version:
            details.append(f"{t('Lynis version:')} {rapport.version}")
        details.append(f"{t('Tests performed:')} {rapport.tests_faits}")
        for c in avertissements[:AVERTISSEMENTS_CITES]:
            details.append(f"⚠ [{c.test_id}] {c.message}")
        if len(avertissements) > AVERTISSEMENTS_CITES:
            details.append(f"… {len(avertissements) - AVERTISSEMENTS_CITES}")
        categories = par_categorie(rapport.constats)
        if categories:
            details.append(
                f"{t('Findings by category:')} "
                + ", ".join(f"{nom} {nombre}" for nom, nombre in categories)
            )
        return security_tools.resume(
            NOM_TABLEAU, etat, titre, dossier, details, cle=CLE_TABLEAU
        )
    except Exception as erreur:  # le tableau de bord ne lève jamais
        return security_tools.resume(
            NOM_TABLEAU,
            security_tools.ETAT_INCONNU,
            f"{t('Report not readable:')} {erreur}",
            dossier,
            cle=CLE_TABLEAU,
        )


def _mode_du_dossier(dossier):
    """Le mode d'audit lu dans `AAAAMMJJ-HHMMSS_<mode>[-<groupe>]`, ou ""."""
    nom = os.path.basename((dossier or "").rstrip(os.sep))
    suffixe = nom.split("_", 1)[1] if "_" in nom else ""
    for mode in (MODE_SANS_PRIVILEGE, MODE_GROUPE, MODE_COMPLET):
        if suffixe == mode or suffixe.startswith(f"{mode}-"):
            return mode
    return ""


# --- Menu ------------------------------------------------------------------


class LynisMenuMixin:
    """TODO › Execute › Security › Lynis."""

    def prompt_execute_lynis(self):
        print(t("Lynis - System hardening audit"))
        choices = [
            {"section": t("Lynis: installation")},
            {"prompt_description": t("Status of Lynis and its reports")},
            {"prompt_description": t("Install or update Lynis")},
            {"section": t("Lynis: audit")},
            {"prompt_description": t("Full audit (sudo)")},
            {"prompt_description": t("Audit without privileges")},
            {"prompt_description": t("Audit one group of tests (sudo)")},
            {"section": t("Lynis: analysis")},
            {"prompt_description": t("Summary of a report")},
            {"prompt_description": t("Warnings and suggestions of a report")},
            {"prompt_description": t("Details of a test")},
            {"prompt_description": t("Compare two audits")},
            {"prompt_description": t("Export a report to Markdown")},
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.execute_lynis_status()
            elif status == "2":
                self.execute_lynis_install()
            elif status == "3":
                self.execute_lynis_audit(MODE_COMPLET)
            elif status == "4":
                self.execute_lynis_audit(MODE_SANS_PRIVILEGE)
            elif status == "5":
                self.execute_lynis_audit_group()
            elif status == "6":
                self.execute_lynis_summary()
            elif status == "7":
                self.execute_lynis_findings()
            elif status == "8":
                self.execute_lynis_details()
            elif status == "9":
                self.execute_lynis_compare()
            elif status == "10":
                self.execute_lynis_export()
            else:
                print(t("Command not found !"))

    # --- Installation ---

    def execute_lynis_status(self):
        chemin = binaire()
        if chemin:
            print(f"✅ {t('Lynis installed:')} {chemin}")
            version = self._lynis_sortie([chemin, "show", "version"])
            if version:
                print(f"\t{t('Lynis version:')} {version.strip()}")
        else:
            print(f"⚠ {t('Lynis is not installed.')}")
        dossier = dossier_rapports()
        rapports = rapports_connus(dossier)
        print(f"{t('Reports folder:')} {dossier}")
        print(f"{t('Audits kept:')} {len(rapports)}")
        for chemin_audit in rapports[:5]:
            self._lynis_ligne_rapport(chemin_audit)

    def execute_lynis_install(self):
        chemin = binaire()
        if not chemin:
            self._lynis_installer()
            return
        print(f"✅ {t('Lynis installed:')} {chemin}")
        # Interroge le serveur de CISOfy : la seule entrée qui sort du poste.
        self._lynis_lancer([chemin, "update", "info"])
        etapes = upgrade_plan()
        if not etapes:
            print(t("Update Lynis from where it was installed."))
            return
        todo_install.ask_and_install(
            self.execute,
            etapes,
            f"💬 {t('Update Lynis through the package manager? (y/N): ')}",
            self._is_yes,
        )

    def _lynis_installer(self):
        """Propose la pose de Lynis ; rend son chemin, ou None."""
        print(f"⚠ {t('Lynis is not installed.')}")
        etapes = install_plan()
        if etapes:
            todo_install.ask_and_install(
                self.execute,
                etapes,
                f"💬 {t('Install Lynis now? (Y/n): ')}",
                self._is_yes_default_yes,
            )
        else:
            conseil = todo_install.conseil_sans_gestionnaire()
            if conseil:
                print(f"  {conseil}")
            print(
                t("No package known here; Lynis runs from its sources: %s")
                % URL_SOURCES
            )
            print(f"  {URL_PROJET}")
        return binaire()

    def _lynis_assurer(self):
        """Le chemin de lynis, installé au besoin ; None si refusé."""
        return binaire() or self._lynis_installer()

    # --- Audit ---

    def execute_lynis_audit(self, mode, groupe=None):
        chemin = self._lynis_assurer()
        if not chemin:
            return
        racine_rapports = dossier_rapports()
        dossier = os.path.join(
            racine_rapports, nom_dossier_audit(mode, groupe=groupe)
        )
        try:
            os.makedirs(racine_rapports, mode=0o700, exist_ok=True)
            os.makedirs(dossier, mode=0o700)
        except OSError as erreur:
            print(f"❌ {t('Cannot create the reports folder:')} {erreur}")
            return
        rapport = os.path.join(dossier, NOM_RAPPORT)
        journal = os.path.join(dossier, NOM_JOURNAL)
        commande = commande_audit(
            mode, rapport, journal, groupe=groupe, lynis=chemin
        )
        if mode == MODE_SANS_PRIVILEGE:
            print(
                t(
                    "Without privileges, Lynis skips the tests that need root:"
                    " the hardening index is not comparable to a full audit."
                )
            )
        print(f"{t('Will execute:')} {shlex.join(commande)}")
        code = self._lynis_lancer(commande)
        if commande[0] == "sudo":
            presents = [f for f in (rapport, journal) if os.path.exists(f)]
            if presents:
                self._lynis_lancer(commande_rendre(presents))
        for fichier in (rapport, journal):
            if os.path.isfile(fichier):
                try:
                    os.chmod(fichier, 0o600)
                except OSError:
                    pass
        if not os.path.isfile(rapport):
            print(f"❌ {t('Lynis wrote no report, exit code')}: {code}")
            shutil.rmtree(dossier, ignore_errors=True)
            return
        print(f"\n✅ {t('Audit kept in:')} {dossier}")
        try:
            self._lynis_resume(Rapport.lire(dossier))
        except OSError as erreur:
            # Le chown refusé laisse le rapport à root, illisible ici.
            print(f"❌ {t('Report not readable:')} {erreur}")

    def execute_lynis_audit_group(self):
        chemin = self._lynis_assurer()
        if not chemin:
            return
        groupes = groupes_depuis_sortie(
            self._lynis_sortie([chemin, "show", "groups"]) or ""
        )
        if not groupes:
            print(f"❌ {t('Lynis listed no group of tests.')}")
            return
        for i, nom in enumerate(groupes, 1):
            print(f"\t{i}: {nom}")
        reponse = input(f"💬 {t('Group of tests (number or name): ')}").strip()
        if reponse.isdigit() and 1 <= int(reponse) <= len(groupes):
            groupe = groupes[int(reponse) - 1]
        elif reponse in groupes:
            groupe = reponse
        else:
            print(f"{t('Error, cannot understand value')} '{reponse}'")
            return
        self.execute_lynis_audit(MODE_GROUPE, groupe=groupe)

    # --- Analyse ---

    def execute_lynis_summary(self):
        rapport = self._lynis_choisir_rapport()
        if rapport:
            self._lynis_resume(rapport)

    def execute_lynis_findings(self):
        rapport = self._lynis_choisir_rapport()
        if not rapport:
            return
        filtre = input(
            f"💬 {t('Filter by category or test ID, e.g. SSH (Enter: all): ')}"
        )
        constats = filtrer(rapport.constats, filtre)
        if not constats:
            print(t("No finding matches."))
            return
        for c in constats:
            self._lynis_afficher_constat(c)
        print(
            "\n"
            + t(
                "%s finding(s); entry « Details of a test » shows what Lynis"
                " logged for one of them."
            )
            % len(constats)
        )

    def execute_lynis_details(self):
        rapport = self._lynis_choisir_rapport()
        if not rapport:
            return
        test_id = input(f"💬 {t('Test ID, e.g. SSH-7408: ')}").strip().upper()
        if not test_id:
            return
        for c in rapport.constats:
            if c.test_id == test_id:
                self._lynis_afficher_constat(c)
        journal = os.path.join(rapport.dossier, NOM_JOURNAL)
        try:
            with open(journal, encoding="utf-8", errors="replace") as f:
                lignes = section_journal(f.read(), test_id)
        except OSError as erreur:
            print(f"⚠ {t('Log not readable:')} {erreur}")
            lignes = []
        if lignes:
            print(f"\n── {t('Log of the test')} {test_id} ──")
            print("\n".join(lignes))
        else:
            print(t("This test does not appear in the log of this audit."))
        print(f"\n{t('Description of the control:')} {url_controle(test_id)}")

    def execute_lynis_compare(self):
        rapports = rapports_connus()
        if len(rapports) < 2:
            print(t("Two audits are needed to compare."))
            return
        print(t("Older audit:"))
        ancien = self._lynis_choisir_rapport(defaut=1)
        if not ancien:
            return
        print(t("Newer audit:"))
        nouveau = self._lynis_choisir_rapport(defaut=0)
        if not nouveau:
            return
        ecart = comparer(ancien, nouveau)
        avant, apres = ecart["indice"]
        delta = ""
        if avant is not None and apres is not None:
            delta = f" ({apres - avant:+d})"
        print(
            f"\n{t('Hardening index:')} {_indice_lisible(avant)} → "
            f"{_indice_lisible(apres)}{delta}"
        )
        for titre, constats, signe in (
            (t("New findings"), ecart["apparus"], "+"),
            (t("Resolved findings"), ecart["resolus"], "-"),
        ):
            print(f"\n── {titre} ({len(constats)}) ──")
            for c in constats:
                print(f" {signe} [{c.test_id}] {c.message}")
                if c.details:
                    print(f"     {c.details}")

    def execute_lynis_export(self):
        rapport = self._lynis_choisir_rapport()
        if not rapport:
            return
        cible = os.path.join(rapport.dossier, NOM_MARKDOWN)
        try:
            descripteur = os.open(
                cible, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
            )
            with os.fdopen(descripteur, "w", encoding="utf-8") as f:
                f.write(en_markdown(rapport))
        except OSError as erreur:
            print(f"❌ {erreur}")
            return
        print(f"✅ {t('Markdown written:')} {cible}")

    # --- Aides ---

    def _lynis_choisir_rapport(self, defaut=0):
        """Le rapport choisi parmi les audits gardés, ou None.

        Entrée seule prend le `defaut`-ième, le plus récent par défaut.
        """
        rapports = rapports_connus()
        if not rapports:
            print(
                t("No audit yet: run « %s » first.") % t("Full audit (sudo)")
            )
            return None
        for i, chemin in enumerate(rapports, 1):
            self._lynis_ligne_rapport(chemin, numero=i)
        defaut = min(defaut, len(rapports) - 1)
        reponse = input(
            f"💬 {t('Audit number (default: %s): ') % (defaut + 1)}"
        ).strip()
        if not reponse:
            index = defaut
        elif reponse.isdigit() and 1 <= int(reponse) <= len(rapports):
            index = int(reponse) - 1
        else:
            print(f"{t('Error, cannot understand value')} '{reponse}'")
            return None
        try:
            return Rapport.lire(rapports[index])
        except OSError as erreur:
            print(f"❌ {t('Report not readable:')} {erreur}")
            return None

    def _lynis_ligne_rapport(self, chemin, numero=None):
        try:
            rapport = Rapport.lire(chemin)
        except OSError:
            return
        tete = f"\t{numero}: " if numero else "\t"
        print(
            f"{tete}{rapport.nom} — {t('index')}"
            f" {_indice_lisible(rapport.indice)},"
            f" {len(rapport.avertissements)} {t('warning(s)')},"
            f" {len(rapport.suggestions)} {t('suggestion(s)')}"
        )

    def _lynis_resume(self, rapport):
        print(f"\n── {t('Lynis report')} {rapport.nom} ──")
        print(f"{t('Hardening index:')} {_indice_lisible(rapport.indice)}")
        print(f"{t('Date:')} {rapport.date}")
        print(f"{t('System:')} {rapport.systeme}")
        print(f"{t('Lynis version:')} {rapport.version}")
        print(f"{t('Tests performed:')} {rapport.tests_faits}")
        print(
            f"{t('Warnings')}: {len(rapport.avertissements)}"
            f" — {t('Suggestions')}: {len(rapport.suggestions)}"
        )
        for c in rapport.avertissements:
            print(f"\t⚠ [{c.test_id}] {c.message}")
        categories = par_categorie(rapport.constats)
        if categories:
            print(f"{t('Findings by category:')}")
            print(
                "\t"
                + ", ".join(f"{nom} {nombre}" for nom, nombre in categories)
            )

    def _lynis_afficher_constat(self, constat):
        icone = "⚠" if constat.genre == "warning" else "💡"
        print(f"\n{icone} [{constat.test_id}] {constat.message}")
        if constat.details:
            print(f"\t{t('Details')}: {constat.details}")
        if constat.solution:
            print(f"\t{t('Solution')}: {constat.solution}")
        print(f"\t{url_controle(constat.test_id)}")

    def _lynis_lancer(self, commande):
        """Lance au terminal — sudo y demande son mot de passe ; rend le
        code de sortie, 127 si la commande ne se lance pas."""
        from script.todo import todo_journal

        try:
            return todo_journal.lancer_au_terminal(commande).returncode
        except (OSError, subprocess.SubprocessError) as erreur:
            print(f"❌ {erreur}")
            return 127

    @staticmethod
    def _lynis_sortie(commande):
        """La sortie standard d'une commande courte, ou None."""
        try:
            fini = subprocess.run(
                commande, capture_output=True, text=True, timeout=60
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return fini.stdout if fini.returncode == 0 else None
