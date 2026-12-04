#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu Système › Journaux : lire le journal systemd avec une recherche
prête (OOM, descripteurs, plantages, un programme, une regex), et rendre
le journal persistant.

Les paramètres d'une lecture viennent d'un formulaire Textual sur un
terminal, sinon de questions en ligne ; les deux passent par `valider`.
journalctl est lu en flux (Flux) : une inondation ne charge jamais toute sa
sortie en mémoire, la lecture s'arrête après DELAI_LECTURE secondes, et un
Ctrl-C garde ce qui est lu. Une portée illisible se lit par sudo, dont la
sortie est montrée, paginée et sauvée en tant qu'utilisateur.

Les requêtes et les plans viennent de system_journal, sans phrase : ce
fichier traduit leurs codes par RAISONS_JOURNAL et ALERTES_JOURNAL et passe
les plans à system_plan_menu.appliquer.

Mixin de la classe TODO : ses méthodes vivent sur la même instance que
celles des autres fichiers, elles s'appellent donc par « self. ».
"""

import collections
import datetime
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

import click

from script.todo import system_journal, system_plan_menu, system_rapport
from script.todo.system_menu import affichable, entier, octets
from script.todo.todo_i18n import t

# Le refus de plan_persistance -> sa clé de traduction. « nixos » n'est pas
# un refus : le plan porte alors l'extrait à copier.
RAISONS_JOURNAL = {
    "bad-size": "The size is a number followed by K, M or G (e.g. 500M).",
}

# Les mises en garde de plan_persistance -> leur clé de traduction.
ALERTES_JOURNAL = {
    "already-persistent": "The journal is already persistent: only its size cap changes.",
    "low-space": "The free space of /var/log is under four times this cap.",
    "space-unknown": "The free space of /var/log could not be read: check it before choosing this cap.",
    "overridden": "{path} applies after the ERPLibre drop-in and sets {key} again: the new value has no effect while it does.",
}

# Les refus de `valider` -> leur clé de traduction.
MESSAGES_SAISIE = {
    "bad-start": "The start is not a date (YYYY-MM-DD HH:MM, or HH:MM for today).",
    "bad-end": "The end is not a date (YYYY-MM-DD HH:MM, or HH:MM for today).",
    "end-before-start": "The end must come after the start.",
    "no-pattern": "A regular expression is needed for this search.",
    "no-app": "A program name is needed for this search.",
}

# Les choix de chaque champ, dans l'ordre des questions : (code, clé). Le
# code None est « aucun filtre ».
OPTIONS = {
    "periode": [
        ("1h", "The last hour"),
        ("24h", "The last 24 hours"),
        ("today", "Since midnight"),
        ("boot", "Since the current boot"),
        ("prev-boot", "The previous boot"),
        ("range", "Between two dates"),
    ],
    "portee": [
        ("system", "System services"),
        ("user", "My user services"),
        ("kernel", "Kernel messages"),
    ],
    "priorite": [
        (None, "Every priority"),
        ("warning", "Warnings and worse"),
        ("err", "Errors and worse"),
    ],
    "recherche": [
        (None, "No search: the last lines"),
        ("oom", "Out of memory (OOM killer)"),
        ("fd", "Too many open files"),
        ("crash", "Crashes (segfault, abort, core dump)"),
        ("app", "One program, by its syslog identifier"),
        ("libre", "A regular expression"),
    ],
}

TITRES = {
    "periode": "Period to read:",
    "portee": "Logs to read:",
    "priorite": "Minimum priority:",
    "recherche": "Ready search:",
    "debut": "Start (YYYY-MM-DD HH:MM, or HH:MM for today): ",
    "fin": "End, Enter for now: ",
    "motif": "Regular expression: ",
    "app": "Syslog identifier of the program: ",
}

DEFAUTS = {
    "periode": "boot",
    "debut": None,
    "fin": None,
    "portee": "system",
    "priorite": None,
    "recherche": None,
    "motif": None,
    "app": None,
    "lignes": 200,
}

# Au-delà, journalctl est arrêté et ce qui est lu s'affiche.
DELAI_LECTURE = 120
# Les dernières lignes gardées pour le détail d'un groupe.
LIGNES_DETAIL = 50
# Les groupes affichés en ligne ; less et la sauvegarde les ont tous.
GROUPES_AFFICHES = 30
# L'attente de la fin de journalctl une fois son tube fermé.
_DELAI_FIN = 5

# Rendu par _choix et _date pour une saisie fautive.
_ANNULE = object()

# Flux._precedent tant qu'aucun gestionnaire de SIGINT n'est à remettre :
# None est une valeur que signal.signal peut rendre.
_SANS_GESTIONNAIRE = object()

# Le code de sortie de timeout quand il arrête la commande au délai.
_STATUT_TIMEOUT = 124


def valider(champs, maintenant):
    """(params, None) prêts pour system_journal.argv, ou (None, code) avec
    un code de MESSAGES_SAISIE. `champs` porte les mêmes clés que DEFAUTS ;
    debut, fin, motif et app y sont du texte brut. Les dates ne comptent
    que pour la période « range », le motif que pour « libre », le
    programme que pour « app »."""
    params = dict(DEFAUTS)
    for cle in ("periode", "portee", "priorite", "recherche"):
        params[cle] = champs.get(cle) or DEFAUTS[cle]
    if params["periode"] == "range":
        debut = system_journal.lire_date(champs.get("debut"), maintenant)
        if debut is None:
            return None, "bad-start"
        fin = None
        if (champs.get("fin") or "").strip():
            fin = system_journal.lire_date(champs["fin"], maintenant)
            if fin is None:
                return None, "bad-end"
            # Même format, donc l'ordre du texte est celui des dates.
            if fin <= debut:
                return None, "end-before-start"
        params["debut"], params["fin"] = debut, fin
    if params["recherche"] == "libre":
        params["motif"] = (champs.get("motif") or "").strip() or None
        if params["motif"] is None:
            return None, "no-pattern"
    if params["recherche"] == "app":
        params["app"] = (champs.get("app") or "").strip() or None
        if params["app"] is None:
            return None, "no-app"
    return params, None


def _choix(entree, champ, defaut):
    """Le code choisi par son numéro dans OPTIONS[champ] ; `defaut` sur
    Entrée ; _ANNULE pour un numéro hors de la liste."""
    options = OPTIONS[champ]
    print(f"  {t(TITRES[champ])}")
    for i, (_, libelle) in enumerate(options, 1):
        print(f"    [{i}] {t(libelle)}")
    rang = [code for code, _ in options].index(defaut) + 1
    reponse = entree(t("Choice, Enter for {n}: ").format(n=rang)).strip()
    if not reponse:
        return defaut
    numero = entier(reponse)
    if numero is None or not 1 <= numero <= len(options):
        print(f"  ⚠ {t('Not a valid choice:')} {affichable(reponse)}")
        return _ANNULE
    return options[numero - 1][0]


def _date(entree, champ, maintenant, apres=None):
    """Le texte tapé, une fois que lire_date l'accepte ; None si `champ`
    est la fin laissée vide ; _ANNULE après deux saisies fautives. Une fin
    qui ne vient pas après le texte `apres` est fautive. Le texte, et non
    la date normalisée, est rendu : `valider` le relit."""
    debut = apres and system_journal.lire_date(apres, maintenant)
    for _ in range(2):
        texte = entree(t(TITRES[champ])).strip()
        if champ == "fin" and not texte:
            return None
        date = system_journal.lire_date(texte, maintenant)
        if date is None:
            code = "bad-start" if champ == "debut" else "bad-end"
        elif debut and date <= debut:
            code = "end-before-start"
        else:
            return texte
        print(f"  ⚠ {t(MESSAGES_SAISIE[code])}")
    return _ANNULE


def questions_journal(entree=None, maintenant=None):
    """Les paramètres d'une lecture, demandés en ligne : période, dates si
    « range », portée, priorité, recherche, puis le motif ou le programme.
    Rend None pour un choix hors liste, une date fautive deux fois, un
    motif ou un programme vide, EOF ou Ctrl-C. `entree` vaut input,
    résolu à l'appel et non à la définition."""
    entree = entree or input
    maintenant = maintenant or datetime.datetime.now()
    champs = {}
    try:
        champs["periode"] = _choix(entree, "periode", DEFAUTS["periode"])
        if champs["periode"] is _ANNULE:
            return None
        if champs["periode"] == "range":
            champs["debut"] = _date(entree, "debut", maintenant)
            if champs["debut"] is _ANNULE:
                return None
            champs["fin"] = _date(entree, "fin", maintenant, champs["debut"])
            if champs["fin"] is _ANNULE:
                return None
        for champ in ("portee", "priorite", "recherche"):
            champs[champ] = _choix(entree, champ, DEFAUTS[champ])
            if champs[champ] is _ANNULE:
                return None
        if champs["recherche"] in ("libre", "app"):
            cle = "motif" if champs["recherche"] == "libre" else "app"
            champs[cle] = entree(t(TITRES[cle]))
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    params, code = valider(champs, maintenant)
    if code:
        print(f"  ⚠ {t(MESSAGES_SAISIE[code])}")
    return params


def application_journal(defauts, maintenant=None):
    """L'application Textual du formulaire, ou None si Textual manque. À
    part de son lancement pour qu'un test la pilote. Elle rend les params
    de `valider` sur « Lire », None sur « Annuler » ou Échap ; une saisie
    fautive s'affiche et garde le formulaire ouvert."""
    try:
        from rich.text import Text
        from textual.app import App
        from textual.containers import Horizontal, VerticalScroll
        from textual.widgets import (
            Button,
            Footer,
            Header,
            Input,
            Label,
            Select,
            Static,
        )
    except ImportError:
        return None

    # Select n'accepte pas None comme valeur : « aucun filtre » s'y écrit
    # AUCUN.
    AUCUN = "-"
    listes = ("periode", "portee", "priorite", "recherche")
    textes = ("debut", "fin", "motif", "app")

    class FormulaireJournal(App):
        TITLE = t("System logs")
        CSS = """
        Label { margin: 1 0 0 0; }
        #erreur { color: $error; margin: 1 0 0 0; }
        #boutons { height: auto; padding: 1 0 0 0; }
        Button { margin: 0 2 0 0; }
        """
        BINDINGS = [("escape", "annuler", t("Cancel"))]

        def compose(self):
            yield Header()
            with VerticalScroll():
                for champ in listes:
                    yield Label(Text(t(TITRES[champ])))
                    yield Select(
                        [
                            (Text(t(libelle)), code or AUCUN)
                            for code, libelle in OPTIONS[champ]
                        ],
                        value=defauts.get(champ) or AUCUN,
                        allow_blank=False,
                        id=champ,
                    )
                for champ in textes:
                    yield Label(Text(t(TITRES[champ]).strip()))
                    yield Input(value=defauts.get(champ) or "", id=champ)
                yield Static("", id="erreur")
            with Horizontal(id="boutons"):
                yield Button(t("Read"), id="lire", variant="primary")
                yield Button(t("Cancel"), id="annuler")
            yield Footer()

        def on_button_pressed(self, event):
            if event.button.id != "lire":
                self.exit(None)
                return
            champs = {}
            for champ in listes:
                valeur = self.query_one(f"#{champ}", Select).value
                champs[champ] = None if valeur == AUCUN else valeur
            for champ in textes:
                champs[champ] = self.query_one(f"#{champ}", Input).value
            params, code = valider(champs, maintenant or datetime.datetime.now())
            if code:
                self.query_one("#erreur", Static).update(
                    Text(f"⚠ {t(MESSAGES_SAISIE[code])}")
                )
                return
            self.exit(params)

        def action_annuler(self):
            self.exit(None)

    return FormulaireJournal()


def formulaire_journal(defauts):
    """Les params choisis au formulaire ; None si on annule, « sans-tui »
    si Textual manque (l'appelant pose alors les questions en ligne)."""
    app = application_journal(defauts)
    return "sans-tui" if app is None else app.run()


def _tuer(proc):
    """SIGKILL à `proc`, sans lever si le signal est refusé. Il n'atteint
    que `proc` : un descendant qui tient encore la sortie, comme la
    commande que sudo lance en root, survit. S'il écrit, il meurt de
    SIGPIPE une fois le tube fermé ; s'il se tait, la lecture attend sa
    fin. La commande de sudo doit donc finir d'elle-même (voir
    _system_journal_sudo)."""
    try:
        proc.kill()
    except OSError:
        pass


class Flux:
    """Les lignes de la sortie de `cmd`, lues à mesure.

    journalctl tourne sous LC_ALL=C, sa sortie décodée avec
    errors="replace". La lecture s'arrête après `delai` secondes, comptées
    par `horloge` à chaque ligne et par une minuterie qui tue l'enfant
    resté muet ; `arret` vaut alors « delai ». À la fin, ou à `fermer()`,
    l'enfant qui tourne encore est tué, et `statut` reçoit son code de
    sortie (None s'il ne finit pas à temps). Popen n'est appelé qu'à la
    première ligne demandée, et son OSError remonte au consommateur.

    Utilisé comme contexte (`with Flux(cmd) as flux:`), il remplace le
    gestionnaire de SIGINT jusqu'à la sortie du bloc : un Ctrl-C met
    `arret` à « interrompu » et tue l'enfant, sans lever. Le flux finit
    alors comme une sortie close, et toute la chaîne qui le consomme
    (décodage, filtre, regroupement) termine sur ce qui est lu, où que le
    signal tombe. `arret` se relit avant chaque ligne rendue et au retour
    de Popen : un descendant qui survit au SIGKILL et continue d'écrire,
    ou un Ctrl-C tombé avant que l'enfant soit connu, arrêtent tout de
    même la lecture au premier Ctrl-C. Un descendant qui survit et se
    tait garde le tube ouvert : la ligne suivante n'arrive qu'à sa fin,
    et la lecture dure jusque-là. Un second Ctrl-C lève
    KeyboardInterrupt. Hors contexte, un Ctrl-C pendant la lecture
    elle-même la termine de la même façon.

    À la sortie du bloc, le gestionnaire d'avant revient. signal.signal
    rend None pour un gestionnaire posé hors de Python, qui ne se remet
    pas : signal.default_int_handler le remplace alors, pour que les
    questions suivantes reçoivent KeyboardInterrupt. Hors du fil
    principal, rien n'est détourné ni remis."""

    horloge = staticmethod(time.monotonic)

    def __init__(self, cmd, delai=DELAI_LECTURE):
        self.cmd = cmd
        self.delai = delai
        self.arret = None
        self.statut = None
        self._proc = None
        self._precedent = _SANS_GESTIONNAIRE
        self._lignes = self._lire()

    def __iter__(self):
        return self._lignes

    def __enter__(self):
        try:
            self._precedent = signal.signal(signal.SIGINT, self._interrompre)
        except ValueError:
            # Hors du fil principal, le signal ne se détourne pas.
            self._precedent = _SANS_GESTIONNAIRE
        return self

    def __exit__(self, *exc):
        precedent = self._precedent
        if precedent is not _SANS_GESTIONNAIRE:
            if precedent is None:
                precedent = signal.default_int_handler
            signal.signal(signal.SIGINT, precedent)
            self._precedent = _SANS_GESTIONNAIRE
        self.fermer()
        return False

    def fermer(self):
        self._lignes.close()

    def _interrompre(self, signum, frame):
        if self.arret == "interrompu":
            raise KeyboardInterrupt
        self.arret = "interrompu"
        if self._proc is not None:
            _tuer(self._proc)

    def _expirer(self, proc):
        self.arret = "delai"
        _tuer(proc)

    def _lire(self):
        if self.arret:
            return
        proc = self._proc = subprocess.Popen(
            self.cmd,
            stdout=subprocess.PIPE,
            text=True,
            errors="replace",
            env=dict(os.environ, LC_ALL="C"),
        )
        fin = self.horloge() + self.delai
        minuterie = threading.Timer(self.delai, self._expirer, (proc,))
        minuterie.daemon = True
        minuterie.start()
        complet = False
        try:
            # Un Ctrl-C tombé pendant Popen() n'a pas trouvé d'enfant à tuer.
            for ligne in () if self.arret else proc.stdout:
                if self.arret:
                    break
                if self.horloge() > fin:
                    self.arret = "delai"
                    break
                yield ligne
            else:
                complet = True
        except KeyboardInterrupt:
            self.arret = "interrompu"
        finally:
            minuterie.cancel()
            if not complet or self.arret:
                _tuer(proc)
            try:
                proc.stdout.close()
            except (OSError, AttributeError):
                pass
            try:
                proc.wait(timeout=_DELAI_FIN)
            except subprocess.TimeoutExpired:
                pass
            self.statut = proc.returncode


def _date_us(us):
    """Une date du journal (µs depuis l'époque) en heure locale ; « ? »
    sans date, ou pour une valeur hors de ce que l'horloge représente :
    le champ vient d'une entrée que tout programme peut écrire."""
    if us is None:
        return "?"
    try:
        return datetime.datetime.fromtimestamp(us / 1e6).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return "?"


def _cle(entree):
    "La clé de groupe de system_journal.regrouper : (programme, pid)."
    programme = entree.get("SYSLOG_IDENTIFIER") or entree.get("_COMM") or ""
    return programme, entree.get("_PID")


def ligne_entree(cle, us, message):
    """Une entrée gardée par `grouper` en une ligne : date, programme[pid],
    message."""
    us = int(us) if str(us or "").isdigit() else None
    programme, pid = cle
    return affichable(f"{_date_us(us)} {programme}[{pid}]: {message}")


def grouper(flux, regex):
    """(groupes, derniers) d'une sortie `-o json` : les groupes de
    system_journal.regrouper après filtrer(regex), et pour chaque clé
    (programme, pid) les LIGNES_DETAIL dernières entrées en couples
    (horodatage, message). Les couples, et non les entrées entières,
    bornent la mémoire à quelques chaînes par ligne gardée ; leur mise en
    forme attend qu'on les montre. Une regex invalide lève re.error à la
    première entrée."""
    derniers = {}

    def garder(entrees):
        for e in entrees:
            cle = _cle(e)
            pile = derniers.get(cle)
            if pile is None:
                pile = derniers[cle] = collections.deque(maxlen=LIGNES_DETAIL)
            pile.append((e.get("__REALTIME_TIMESTAMP"), e.get("MESSAGE", "")))
            yield e

    groupes = system_journal.regrouper(
        garder(system_journal.filtrer(system_journal.entrees(flux), regex))
    )
    return groupes, derniers


def detail_groupe(groupe, derniers):
    "Les dernières lignes d'un groupe de `grouper`, mises en forme."
    cle = (groupe["programme"], groupe["pid"])
    return [f"    {ligne_entree(cle, us, m)}" for us, m in derniers.get(cle, ())]


def ligne_groupe(numero, groupe):
    """Une ligne par groupe : programme[pid] ×nombre, de la première à la
    dernière date, et le premier message."""
    return f"  [{numero}] " + t(
        "{programme}[{pid}] ×{nombre}, from {debut} to {fin}: {exemple}"
    ).format(
        programme=affichable(groupe["programme"]),
        pid=affichable(groupe["pid"]),
        nombre=groupe["nombre"],
        debut=_date_us(groupe["premiere"]),
        fin=_date_us(groupe["derniere"]),
        exemple=affichable(groupe["exemple"])[:160],
    )


def lignes_persistance(etat):
    """L'état de system_journal.etat_persistance en lignes : le dossier,
    Storage et le fichier qui le fixe, les démarrages gardés, l'usage,
    l'espace libre, le maximum par défaut et SystemMaxUse, puis si le
    journal survit au redémarrage."""

    def val(x):
        return "?" if x is None else x

    dossier = t("present") if etat.get("dossier") else t("absent (volatile journal)")
    storage = etat.get("storage") or t("unset (auto)")
    source = etat.get("storage_source") or t("no file sets it")
    lignes = [
        f"  /var/log/journal : {dossier}",
        f"  Storage={affichable(storage)} ({affichable(source)})",
        "  " + t("Boots kept: {n}").format(n=val(etat.get("boots"))),
        "  " + t("Space used: {size}").format(size=val(octets(etat.get("usage")))),
        "  "
        + t("Free space of /var/log: {size}").format(
            size=val(octets(etat.get("libre")))
        ),
        "  "
        + t("Default maximum: {size} (10 % of the file system, 4 GiB at most)").format(
            size=val(octets(etat.get("max_defaut")))
        ),
        "  SystemMaxUse=" + affichable(etat.get("max_use") or t("unset (default)")),
    ]
    if system_journal.persistant(etat):
        lignes.append(f"  ✓ {t('The journal is persistent: it survives a restart.')}")
    else:
        lignes.append(
            f"  ⚠ {t('The journal is volatile: it is lost at each restart.')}"
        )
    lignes.append(
        f"  {t('Equivalent:')} journalctl --disk-usage ; journalctl --list-boots"
    )
    return lignes


class SystemJournalMenuMixin:
    def _system_journal(self):
        """Le sous-menu des journaux."""
        choices = [
            {"prompt_description": t("Read the logs")},
            {"prompt_description": t("Persistent journal")},
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._system_journal_lire()
            elif status == "2":
                self._system_journal_persistance()
            else:
                print(t("Command not found !"))

    def _system_journal_params(self):
        """Le formulaire sur un terminal, les questions sinon ou sans
        Textual ; None si l'on annule."""
        terminal = sys.stdin.isatty() and sys.stdout.isatty()
        params = None
        if terminal:
            params = formulaire_journal(dict(DEFAUTS))
        if params == "sans-tui" or not terminal:
            params = questions_journal()
        return params

    def _system_journal_sudo(self, params, cmd):
        """La commande qui lit une portée illisible par sudo, ou None. La
        commande s'affiche avant la question ; sudo -v demande le mot de
        passe dans le terminal, puis `sudo -n` lit sans plus rien
        demander. Le propre journal --user ne passe jamais par sudo.

        La commande de sudo tourne en root, hors d'atteinte du SIGKILL de
        Flux, et garde la sortie tant qu'elle vit. `timeout DELAI_LECTURE`,
        lancé en root, la borne donc de son côté, même quand journalctl se
        tait. `--foreground` laisse journalctl dans le groupe au premier
        plan du terminal : sans lui, timeout prend un groupe à lui, et le
        Ctrl-C tapé n'atteint ni timeout ni journalctl ; sudo sans pty ne
        relaie pas un signal venu du clavier, que la commande est censée
        recevoir directement, et une lecture muette dure jusqu'au délai.
        Avec lui, le Ctrl-C arrête journalctl aussitôt et ferme le tube.
        L'option ne borne plus les enfants de la commande, et journalctl
        --no-pager n'en lance pas."""
        portee = dict(OPTIONS["portee"])[params["portee"]]
        print(
            "  ⚠ "
            + t("{scope}: cannot be read from this account.").format(scope=t(portee))
        )
        if params["portee"] == "user":
            return None
        cmd = [
            "sudo",
            "-n",
            "--",
            "timeout",
            "--foreground",
            str(DELAI_LECTURE),
        ] + cmd
        print(f"  {t('Will execute:')} sudo -v ; {shlex.join(cmd)}")
        if not system_plan_menu.oui(self, t("Read them through sudo? (y/N): ")):
            return None
        try:
            if subprocess.run(["sudo", "-v"]).returncode:
                print(f"  ⚠ {t('sudo failed: nothing was read.')}")
                return None
        except (OSError, KeyboardInterrupt):
            print(f"\n  ⚠ {t('sudo failed: nothing was read.')}")
            return None
        return cmd

    def _system_journal_lire(self):
        """Une lecture du journal : les paramètres, la commande
        équivalente, sudo si la portée est illisible, puis la lecture en
        flux, bornée aux dernières lignes sans recherche et regroupée par
        programme avec recherche. Ensuite less et la sauvegarde."""
        if shutil.which("journalctl") is None:
            print(f"  ⚠ {t('journalctl is not available on this system.')}")
            return
        params = self._system_journal_params()
        if params is None:
            return
        recherche = params.get("recherche")
        grep_ok = bool(recherche) and system_journal.grep_disponible()
        cmd = system_journal.argv(params, grep_ok)
        equivalent = shlex.join(system_journal.argv_lisible(params))
        print(f"  {t('Equivalent:')} {equivalent}")
        par_sudo = False
        portee = params["portee"]
        if not system_journal.droits(portee=portee).get(portee):
            cmd = self._system_journal_sudo(params, cmd)
            if cmd is None:
                return
            par_sudo = True
        # Seule la lecture tourne sous le gestionnaire de SIGINT du flux :
        # les questions qui suivent retrouvent un Ctrl-C ordinaire.
        try:
            with Flux(cmd) as flux:
                if recherche:
                    lu = self._system_journal_chercher(params, grep_ok, flux)
                else:
                    n = params.get("lignes") or DEFAUTS["lignes"]
                    lu = collections.deque(flux, maxlen=n)
        except OSError as e:
            print(f"  ⚠ {t('journalctl could not be started:')} {e}")
            return
        except KeyboardInterrupt:
            print(f"\n  ⚠ {t('Reading abandoned: nothing is kept.')}")
            return
        if lu is None:
            return
        # Après la lecture, un Ctrl-C ordinaire, tombé pendant l'affichage,
        # ramène au sous-menu ; les questions attrapent déjà le leur.
        try:
            self._system_journal_montrer(flux, lu, recherche, equivalent, par_sudo)
        except KeyboardInterrupt:
            print()

    def _system_journal_montrer(self, flux, lu, recherche, equivalent, par_sudo):
        """Ce qui est lu, après le bilan de la lecture : les groupes d'une
        recherche ou les dernières lignes, puis less et la sauvegarde."""
        indice = None
        if recherche:
            self._system_journal_bilan(flux, not lu[0], par_sudo)
            vu = self._system_journal_groupes(*lu)
            if vu is None:
                return
            lignes, produire, indice = vu
        else:
            self._system_journal_bilan(flux, not lu, par_sudo)
            lignes, produire = self._system_journal_dernieres(lu)
        if not lignes:
            print(f"  {t('No entry found.')}")
            return
        self._system_journal_apres(
            f"{t('Equivalent:')} {equivalent}", produire, par_sudo, indice
        )

    def _system_journal_bilan(self, flux, vide, par_sudo=False):
        """Dit pourquoi la lecture a fini, sauf une fin normale : le délai
        dépassé, un Ctrl-C, ou un code de sortie non nul (1 sans rien lu
        est « aucune correspondance » pour --grep). Par sudo, 124 est le
        timeout lancé en root qui arrête journalctl, et 1 sans rien lu est
        aussi le refus de sudo -n ou de timeout, dont sudo écrit la raison
        sur la sortie d'erreur. Appelé dès la fin de la lecture, avant
        l'affichage de ce qui est lu."""
        if flux.arret == "delai":
            print(
                "  ⚠ "
                + t("Reading stopped after {s} s: here is what was read.").format(
                    s=DELAI_LECTURE
                )
            )
        elif flux.arret == "interrompu":
            print(f"  ⚠ {t('Reading interrupted: here is what was read.')}")
        elif par_sudo and flux.statut == _STATUT_TIMEOUT:
            print(
                "  ⚠ "
                + t(
                    "Reading stopped by timeout on the root side after {s} s: here is what was read."
                ).format(s=DELAI_LECTURE)
            )
        elif par_sudo and flux.statut == 1 and vide:
            if any(a.startswith("--grep=") for a in flux.cmd):
                cle = "Status 1 without output: sudo or timeout was refused, or no entry matches."
            else:
                cle = "Status 1 without output: sudo or timeout was refused."
            print(f"  ⚠ {t(cle)}")
        elif flux.statut and not (flux.statut == 1 and vide):
            print("  ⚠ " + t("journalctl ended with status {n}.").format(n=flux.statut))

    def _system_journal_dernieres(self, brutes):
        """Les dernières lignes lues, affichées ; rend (lignes, produire),
        où produire() rend le texte de less et de la sauvegarde."""
        lignes = [affichable(x.rstrip("\n")) for x in brutes]
        for ligne in lignes:
            print(ligne)
        return lignes, lambda: lignes

    def _system_journal_chercher(self, params, grep_ok, flux):
        """(groupes, derniers) de `grouper` sur les entrées JSON du flux,
        avec la regex en Python quand journalctl ne sait pas --grep ; None
        pour une regex invalide."""
        recherche = params["recherche"]
        regex = None
        if not grep_ok:
            regex = system_journal.RECHERCHES.get(recherche)
            if recherche == "libre":
                regex = params.get("motif")
        try:
            return grouper(flux, regex)
        except re.error as e:
            print(f"  ⚠ {t('Invalid regular expression:')} {affichable(e)}")
            return None

    def _system_journal_groupes(self, groupes, derniers):
        """Une ligne pour chacun des GROUPES_AFFICHES premiers groupes, puis
        le détail d'un groupe au choix. Rend (résumé, produire, indice), où
        produire() rend le résumé complet suivi des dernières lignes de
        chaque groupe pour less et la sauvegarde, et indice est la ligne qui
        compte les groupes non affichés (None s'il n'y en a pas) ; None
        quand la question du groupe est abandonnée."""
        resume = [ligne_groupe(i, g) for i, g in enumerate(groupes, 1)]
        for ligne in resume[:GROUPES_AFFICHES]:
            print(ligne)
        reste = len(resume) - GROUPES_AFFICHES
        indice = None
        if reste > 0:
            indice = "  … " + t(
                "{n} more groups: open the output in less, or save it."
            ).format(n=reste)
        if groupes:
            # 0 sur Entrée : passer le détail. None, une saisie invalide,
            # EOF ou Ctrl-C, ramène au sous-menu.
            numero = system_plan_menu.numero(
                self,
                t("Group number for its last {n} lines, Enter to skip: ").format(
                    n=LIGNES_DETAIL
                ),
                len(groupes),
                defaut=0,
            )
            if numero is None:
                return None
            if numero:
                for ligne in detail_groupe(groupes[numero - 1], derniers):
                    print(ligne)

        def produire():
            lignes = list(resume)
            for ligne, g in zip(resume, groupes):
                lignes += ["", ligne] + detail_groupe(g, derniers)
            return lignes

        return resume, produire, indice

    def _system_journal_apres(self, entete, produire, par_sudo, indice=None):
        """`indice`, s'il est donné, puis less sur un terminal qui l'a,
        lancé en tant qu'utilisateur même pour une lecture par sudo ; puis
        la sauvegarde, précédée d'une mise en garde et d'un second oui pour
        une lecture par sudo. EOF ou Ctrl-C à l'une des questions, comme un
        Ctrl-C dans less, ramène au sous-menu sans rien de plus. Le texte,
        `entete` puis produire(), n'est construit qu'à la première des deux
        qui le demande."""
        texte = []

        def contenu():
            if not texte:
                texte.extend([entete] + produire())
            return texte

        if indice:
            print(indice)
        if sys.stdout.isatty() and shutil.which("less"):
            pager = system_plan_menu.oui(
                self, t("Open the full output in less? (y/N): "), abandon=None
            )
            if pager is None:
                return
        else:
            pager = False
        if pager:
            # Le Ctrl-C tombé dans less arrive aussi à ce processus :
            # subprocess.run tue less et relance KeyboardInterrupt.
            try:
                subprocess.run(
                    ["less", "-R"],
                    input="\n".join(contenu()) + "\n",
                    text=True,
                )
            except KeyboardInterrupt:
                print()
                return
            except OSError:
                print()
        if not system_plan_menu.oui(
            self, t("Save this output in private/diagnostic/? (y/N): ")
        ):
            return
        if par_sudo:
            print(
                f"  ⚠ {t('This output was read as root: it may hold data of other accounts, and the saved file is readable by this account.')}"
            )
            if not system_plan_menu.oui(self, t("Save it anyway? (y/N): ")):
                return
        chemin = system_rapport.sauver("journal", contenu())
        print(f"  ✓ {t('Report saved:')} {chemin}")

    def _system_journal_persistance(self):
        """L'état du journal persistant, puis une action. Volatil : le
        rendre persistant ; persistant : changer son plafond de taille
        (plan_persistance rend alors le drop-in de taille, le
        redémarrage de journald et le flush). Quand un drop-in d'ERPLibre
        existe, son retrait est un second choix numéroté, jamais la suite
        d'un refus. Après un plan réussi, l'état est relu."""
        etat = system_journal.etat_persistance()
        print("\n".join(lignes_persistance(etat)))
        if system_journal.persistant(etat):
            action = t("Change the size cap of the journal")
            question = t("Change the size cap of the journal? (y/N): ")
        else:
            action = t("Make the journal persistent")
            question = t("Make the journal persistent? (y/N): ")
        retrait = system_journal.plan_annuler_persistance(etat)
        if retrait["plan"]:
            print(f"  [1] {action}")
            print(f"  [2] {t('Remove the journald drop-ins written by ERPLibre')}")
            choix = system_plan_menu.numero(self, t("Choice, Enter to do nothing: "), 2)
        else:
            choix = 1 if system_plan_menu.oui(self, question) else None
        if choix == 1:
            self._system_journal_taille(etat)
        elif choix == 2:
            if system_plan_menu.appliquer(
                self, retrait, RAISONS_JOURNAL, ALERTES_JOURNAL
            ):
                self._system_journal_relire()

    def _system_journal_taille(self, etat):
        """Le plafond demandé (500M sur Entrée), puis le plan de
        plan_persistance, ses fichiers dans un dossier temporaire privé."""
        try:
            taille = input(
                t("Maximum size of the journal, Enter for {size}: ").format(size="500M")
            ).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        taille = taille.upper() or "500M"
        with tempfile.TemporaryDirectory(prefix="erplibre_journald_") as dossier:
            res = system_journal.plan_persistance(
                etat,
                taille,
                dossier_tmp=dossier,
                stamp=datetime.datetime.now().strftime("%Y%m%d-%H%M%S"),
            )
            ok = system_plan_menu.appliquer(self, res, RAISONS_JOURNAL, ALERTES_JOURNAL)
        if ok:
            self._system_journal_relire()

    def _system_journal_relire(self):
        print("\n".join(lignes_persistance(system_journal.etat_persistance())))
