#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu Système › Descripteurs de fichiers : les processus les plus proches
de leur limite, le détail d'un processus, sa surveillance, et les trois plans
de limite (un processus par prlimit, une application par une copie de son
lanceur, la session par un drop-in systemd).

Les lectures et les plans viennent de system_fd, sans phrase : ce fichier
traduit leurs codes par RAISONS_FD et ALERTES_FD, pose les questions, et
passe les plans à system_plan_menu.appliquer.

Mixin de la classe TODO : ses méthodes vivent sur la même instance que
celles des autres fichiers, elles s'appellent donc par « self. ».
"""

import datetime
import hashlib
import os
import resource
import shlex
import sys
import tempfile
import time

import click

from script.todo import system_fd, system_plan_menu, system_rapport, system_resources
from script.todo.system_menu import affichable, duree, entier
from script.todo.todo_i18n import get_lang, t

# Chaque refus de plan_prlimit, plan_appli et plan_session -> sa clé de
# traduction ; les champs {…} reçoivent les « details » du plan. « nixos »
# n'est pas un refus : le plan porte alors l'extrait à copier.
RAISONS_FD = {
    "pid-1": "PID 1 is the init of the system: its limit is not changed from here.",
    "kernel-thread": "{nom} ({pid}) is a kernel thread: it has no descriptor limit to change.",
    "unknown-open": "The open descriptors of {nom} ({pid}) cannot be counted from this account, so the margin cannot be checked: see the whole machine (sudo).",
    "soft-above-hard": "The soft limit {soft} cannot exceed the hard limit.",
    "above-nr-open": "The limit asked exceeds fs.nr_open, the kernel maximum of {max} descriptors per process.",
    "below-margin": "{nom} ({pid}) needs a soft limit of at least {min}: its open descriptors plus a margin of 25 %, 64 at least.",
    "lower-other-account": "{nom} ({pid}) belongs to another account: its limit is never lowered from here.",
    "below-floor": "A session needs a soft limit of at least 1024 and a hard limit of at least 4096.",
    "above-manager-hard": "The hard limit {hard} exceeds that of the user manager (systemd --user), {max}: it would be cut down without a word.",
    "pid-changed": "Process {pid} is no longer {nom}: its number was reused or it started another program. Nothing was run.",
    "no-user-manager": "No user manager (systemd --user) runs for this account: a default limit of the session would apply to nothing.",
    "bad-value": "Both limits, soft and hard, are needed.",
    "no-desktop": "No desktop entry with a command to launch is found for {id}.",
    "already-wrapped": "{id} already starts under prlimit: nothing more to wrap.",
    "systemd-service": "{id} is started by its own systemd unit, which ignores the command of its D-Bus service: its limit is not changed from here.",
}

# Les refus de plan_appli : ceux de RAISONS_FD, sauf below-floor, dont le
# plancher d'une application ne porte que sur la soft.
RAISONS_APPLI = {
    **RAISONS_FD,
    "below-floor": "An application needs a soft limit of at least 1024.",
}

# Chaque mise en garde des plans -> sa clé de traduction ; les champs
# viennent de l'alerte, puis des details du plan.
ALERTES_FD = {
    "lower-hard": "Lowering the hard limit cannot be undone without root: {nom} ({pid}) can never raise it again.",
    "above-1m": "Above 1048576, some programs loop over close() up to the limit and slow down.",
    "lost-on-restart": "The change is lost when {nom} restarts.",
    "lower-session": "This lowers the default limit of the session: too low a value can keep the desktop from starting. Repair it from a text console (Ctrl+Alt+F3) with the revert command.",
    "unknown-current": "The current limit of the session cannot be read: this may lower it, and too low a value can keep the desktop from starting. Repair it from a text console (Ctrl+Alt+F3) with the revert command.",
    "select-soft": "A soft limit above 1024 breaks the programs that still use select() (FD_SETSIZE): this is why systemd keeps 1024.",
    "big-soft": "A soft limit above 65536 is rarely needed: the limit of a single process is a narrower change.",
    "overridden": "{path} applies after this file and overrides it: the new value has no effect while it sets the limit.",
    "open-sessions": "Other sessions of this account are open (ssh, tmux): the new value waits until they are all closed.",
    "manager-unknown": "The hard limit of the user manager (systemd --user) cannot be read: a higher hard limit would be cut down to it without a word.",
    "linger": "Linger is on: the user manager outlives the sessions and keeps the old limit until it restarts.",
    "relogin": "Only the processes started afterwards get the new limit.",
    "close-all-windows": "A single-instance application keeps its limits while one of its windows stays open: close all its windows, then start it again.",
}

# Les mises en garde qui exigent un second oui : une baisse sans retour, ou
# qui peut empêcher le bureau de démarrer.
DEUX_FOIS_FD = frozenset({"lower-hard", "lower-session", "unknown-current"})

# La valeur par défaut du noyau pour fs.nr_open (1024 * 1024), prise quand
# la vue ne l'a pas lue.
NR_OPEN_DEFAUT = 1048576

INTERVALLE_DEFAUT = 5
DUREE_DEFAUT_MIN = 10

# La soft proposée pour une application : huit fois celle de systemd.
SOFT_APPLI_DEFAUT = 8192

# Le nombre de processus du palmarès : ceux qu'il affiche sont ceux dont on
# peut taper le numéro.
PALMARES = 15

# Rendu par _system_fd_nombre quand la saisie est vide sans défaut, n'est
# pas un nombre, ou est interrompue.
_ANNULE = object()


# La plus grande valeur d'un long signé de 64 bits.
LONG_MAX = 2**63 - 1


def delai(secondes):
    """Le temps estimé avant la limite : en secondes sous une minute, où
    `duree` arrondirait à « 0 min », sinon par `duree`."""
    if secondes < 60:
        return t("{n} seconds").format(n=int(secondes))
    return duree(secondes)


def _limite(valeur):
    "Une limite pour l'affichage : None (illimitée) devient « ∞ »."
    return "∞" if valeur is None else str(valeur)


def type_dominant(types):
    """« type (nombre) » du type le plus nombreux, hors sous-types
    « anon:… » ; « — » sans répartition. À égalité, l'ordre de
    system_fd.TYPES départage."""
    genres = [g for g in types if ":" not in g]
    if not genres:
        return "—"
    rang = {g: i for i, g in enumerate(system_fd.TYPES)}
    g = min(genres, key=lambda g: (-types[g], rang.get(g, len(rang))))
    return f"{affichable(g)} ({types[g]})"


def lignes_palmares(vue, n=None):
    """Les `n` premiers processus de `vue` (lister ou lister_sudo), PALMARES
    par défaut, lu à l'appel, une ligne numérotée chacun : pid, nom,
    ouverts/soft, pourcentage, type dominant. Suivent les illisibles,
    hidepid s'il s'applique, le total du système (file-nr, nr_open), puis
    la commande équivalente."""
    n = PALMARES if n is None else n
    lignes = [
        f"  {'':4} {'PID':>7}  {t('Name'):<16} {t('open/soft'):>15}"
        f" {'%':>8}  {t('main type')}"
    ]
    premiers = vue["processus"][:n]
    for i, p in enumerate(premiers, 1):
        pct = "—" if p["pourcentage"] is None else f"{p['pourcentage']:.1f} %"
        compte = f"{p['ouverts']}/{_limite(p['soft'])}"
        lignes.append(
            f"  {f'[{i}]':>4} {p['pid']:>7}  {affichable(p['nom']):<16.16}"
            f" {compte:>15} {pct:>8}  {type_dominant(p['types'])}"
        )
    if not premiers:
        lignes.append(f"  {t('No process to show.')}")
    if vue["illisibles"]:
        lignes.append(
            "  "
            + t(
                "{n} processes cannot be read (other accounts, or not dumpable): see the whole machine (sudo) to count them."
            ).format(n=vue["illisibles"])
        )
    if vue["hidepid"]:
        lignes.append(
            "  "
            + t(
                "/proc is mounted with hidepid: the processes of other accounts are invisible, not only unreadable."
            )
        )
    s = vue["systeme"]
    valeurs = {
        cle: "?" if s.get(cle) is None else s[cle]
        for cle in ("alloues", "max", "nr_open")
    }
    # fs.file-max vaut LONG_MAX quand le noyau ne borne pas le nombre de
    # descripteurs du système.
    if isinstance(s.get("max"), int) and s["max"] >= LONG_MAX:
        valeurs["max"] = t("unlimited")
    lignes.append(
        "  "
        + t(
            "Whole system: {alloues} descriptors allocated out of {max} (fs.file-nr), at most {nr_open} per process (fs.nr_open)."
        ).format(**valeurs)
    )
    pid = premiers[0]["pid"] if premiers else "PID"
    lignes.append(
        f"  {t('Equivalent:')} ls /proc/{pid}/fd | wc -l ;"
        f" grep 'open files' /proc/{pid}/limits"
    )
    return lignes


def _attendre_fermeture(stdin=None):
    """Attend Entrée quand l'entrée standard est un terminal ; EOF et
    Ctrl-C terminent aussi l'attente. Sans terminal (tests, tube), ne
    fait rien."""
    stdin = sys.stdin if stdin is None else stdin
    try:
        if not stdin.isatty():
            return
        input(f"\n{t('Press Enter to close.')}")
    except (EOFError, KeyboardInterrupt, OSError, ValueError):
        print()


def langue_bureau():
    """La langue des noms d'applications : celle de TODO (« fr », « en »),
    précisée par la locale de l'environnement quand elle est de la même
    langue (LC_ALL, puis LC_MESSAGES, puis LANG ; « fr_CA.UTF-8 » donne
    « fr_CA »)."""
    langue = get_lang()
    for variable in ("LC_ALL", "LC_MESSAGES", "LANG"):
        valeur = os.environ.get(variable)
        if valeur:
            locale = valeur.split(".")[0].split("@")[0]
            if locale.split("_")[0] == langue:
                return locale
            return langue
    return langue


class SystemFdMenuMixin:
    def _system_fd(self):
        """Le sous-menu des descripteurs de fichiers."""
        choices = [
            {"prompt_description": t("Processes closest to their limit")},
            {"prompt_description": t("Descriptors of one process")},
            {"prompt_description": t("Watch a process")},
            {"prompt_description": t("Limit of a process")},
            {"prompt_description": t("Default limit of the session")},
            {"prompt_description": t("Limit of an application")},
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._system_fd_palmares()
            elif status == "2":
                self._system_fd_detail()
            elif status == "3":
                self._system_fd_surveiller()
            elif status == "4":
                self._system_fd_prlimit()
            elif status == "5":
                self._system_fd_session()
            elif status == "6":
                self._system_fd_appli()
            else:
                print(t("Command not found !"))

    def _system_fd_sous_alerte_oui(self, cible):
        """Vrai quand le parcours continue vers la nouvelle limite : `cible`
        ouvre au moins system_resources.FD_CRIT de sa soft (l'alerte de la
        jauge FD), ou sa part ne se lit pas, ou on répond oui à « changer
        quand même ». Sous l'alerte, la part est dite d'abord ; non par
        défaut, et non sur EOF ou Ctrl-C."""
        ouverts, soft = cible.get("ouverts"), cible.get("soft")
        if not ouverts or not soft:
            return True
        part = ouverts / soft
        if part >= system_resources.FD_CRIT:
            return True
        print(
            "  "
            + t(
                "{pct}% of its soft limit, under the {alerte}% alert: nothing to change."
            ).format(
                pct=round(100 * part),
                alerte=round(100 * system_resources.FD_CRIT),
            )
        )
        try:
            reponse = input(t("Change the limit anyway? [y/N] ")).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return False
        return reponse in ("o", "oui", "y", "yes")

    def _system_fd_nombre(self, invite, vide=_ANNULE):
        """L'entier tapé ; `vide` sur Entrée ; _ANNULE pour ce qui n'est
        pas un entier positif écrit en chiffres, ou sur EOF et Ctrl-C."""
        try:
            reponse = input(invite).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return _ANNULE
        if not reponse:
            return vide
        valeur = entier(reponse)
        if valeur is None:
            print(f"  ⚠ {t('Not a number:')} {affichable(reponse)}")
            return _ANNULE
        return valeur

    def _system_fd_sudo_oui(self):
        """Montre la commande sudo, puis le nombre de lignes et le sha256
        du programme que root lira sur son entrée standard, AVANT de
        demander. « v » affiche ce programme et repose la question ; non
        par défaut. None sur EOF ou Ctrl-C, distinct du non : l'appelant
        revient au sous-menu au lieu de passer à la question suivante."""
        code = system_fd.code_sudo()
        print(
            f"  {t('Will execute:')} sudo -v ; sudo -n -- python3 -I -"
            f" <{t('read-only reading of /proc/*/fd and /proc/*/limits')}>"
        )
        print(
            "  "
            + t("Program passed on stdin: {n} lines, sha256 {sha}").format(
                n=len(code.splitlines()),
                sha=hashlib.sha256(code.encode("utf-8")).hexdigest(),
            )
        )
        while True:
            try:
                reponse = input(
                    t("See the whole machine (sudo)? v shows the program. (y/N/v): ")
                )
            except (EOFError, KeyboardInterrupt):
                print()
                return None
            if reponse.strip().lower() != "v":
                return self._is_yes(reponse)
            for ligne in code.splitlines():
                print(f"    │ {ligne}")

    def _system_fd_vue(self):
        """Les processus du compte, ou de toute la machine si l'on accepte
        sudo ; None, sans rien lire, sur EOF ou Ctrl-C à la question sudo.
        Un refus de sudo, un Ctrl-C au mot de passe ou un plantage du
        programme lancé en root (sa trace est affichée) ramènent à la vue
        du compte."""
        accepte = self._system_fd_sudo_oui()
        if accepte is None:
            return None
        if accepte:
            vue = None
            try:
                vue = system_fd.lister_sudo()
            except system_fd.ErreurSudo as e:
                print(f"  ⚠ {t('The program run as root failed:')}")
                for ligne in e.trace.splitlines()[:20]:
                    print(f"    {affichable(ligne)}")
            if vue is not None:
                return vue
            print(f"  ⚠ {t('sudo failed: showing what reads without root.')}")
        return system_fd.lister(uid=os.getuid(), detail=True)

    def _system_fd_vue_compte(self):
        """La vue du compte seule, sans proposer sudo, précédée d'une ligne
        qui le dit. Détail et Surveillance relisent le processus choisi
        sans root : un processus que seule la vue sudo montre ne s'y lirait
        pas, et ceux que le compte lit sont tous dans sa propre vue."""
        print(
            f"  {t('Detail and watch read only the processes of this account, without sudo.')}"
        )
        return system_fd.lister(uid=os.getuid(), detail=True)

    def _system_fd_choisir(self, vue):
        """Le processus dont on tape le numéro dans le palmarès de `vue`,
        lu par system_plan_menu.numero ; None pour annuler ou pour un
        numéro hors des PALMARES premiers."""
        lignes = lignes_palmares(vue)
        print("\n".join(lignes))
        premiers = vue["processus"][:PALMARES]
        if not premiers:
            return None
        numero = system_plan_menu.numero(
            self, t("Process number, Enter to cancel: "), len(premiers)
        )
        if numero is None:
            return None
        return premiers[numero - 1]

    def _system_fd_palmares(self):
        """Le palmarès, puis sa sauvegarde après un oui. Un palmarès lu par
        sudo, qui nomme les processus de tous les comptes, demande un
        second oui après la mise en garde, comme les journaux et les
        plantages. Une OSError de la sauvegarde s'affiche."""
        vue = self._system_fd_vue()
        if vue is None:
            return
        lignes = lignes_palmares(vue)
        print("\n".join(lignes))
        print()
        if not system_plan_menu.oui(
            self, t("Save this report in private/diagnostic/? (y/N): ")
        ):
            return
        if vue.get("sudo"):
            print(
                f"  ⚠ {t('This output was read as root: it may hold data of other accounts, and the saved file is readable by this account.')}"
            )
            if not system_plan_menu.oui(self, t("Save it anyway? (y/N): ")):
                return
        try:
            chemin = system_rapport.sauver("descripteurs", lignes)
        except OSError as e:
            print(f"  ⚠ {affichable(e)}")
            return
        print(f"  ✓ {t('Report saved:')} {chemin}")

    def _system_fd_detail(self):
        """La répartition par type des descripteurs d'un processus choisi,
        relue à neuf, du type le plus nombreux au moins nombreux."""
        cible = self._system_fd_choisir(self._system_fd_vue_compte())
        if cible is None:
            return
        p = system_fd.processus(cible["pid"], detail=True)
        if p is None:
            print(f"  ⚠ {t('The process is gone.')}")
            return
        # nom vaut None quand stat est refusé : les limites sont inconnues.
        if p["nom"] is not None:
            print(
                "  "
                + t(
                    "{nom} ({pid}): {ouverts} open, soft limit {soft}, hard {hard}."
                ).format(
                    nom=affichable(p["nom"]),
                    pid=p["pid"],
                    ouverts="?" if p["ouverts"] is None else p["ouverts"],
                    soft=_limite(p["soft"]),
                    hard=_limite(p["hard"]),
                )
            )
        if not p["lisible"]:
            print(f"  ⚠ {t('Its descriptors cannot be read from this account.')}")
            return
        for genre, nombre in sorted(p["types"].items(), key=lambda kv: (-kv[1], kv[0])):
            print(f"    {affichable(genre):<24} {nombre:>7}")
        print(f"  {t('Equivalent:')} ls -l /proc/{p['pid']}/fd")
        print()

    def _system_fd_surveiller(self, dormir=time.sleep, horloge=time.monotonic):
        """Un échantillon du nombre de descripteurs d'un processus toutes
        les `intervalle` secondes pendant la durée choisie, puis la
        tendance et le temps estimé avant la limite soft. Ctrl-C arrête la
        boucle et affiche le bilan. Les dates viennent de `horloge`, une
        horloge monotone, et non du nombre d'attentes : une lecture lente
        ne fausse pas le rythme."""
        cible = self._system_fd_choisir(self._system_fd_vue_compte())
        if cible is None:
            return
        intervalle = self._system_fd_nombre(
            t("Interval in seconds, Enter for {value}: ").format(
                value=INTERVALLE_DEFAUT
            ),
            vide=INTERVALLE_DEFAUT,
        )
        if intervalle is _ANNULE or intervalle < 1:
            return
        minutes = self._system_fd_nombre(
            t("Duration in minutes, Enter for {value}: ").format(
                value=DUREE_DEFAUT_MIN
            ),
            vide=DUREE_DEFAUT_MIN,
        )
        if minutes is _ANNULE or minutes < 1:
            return
        print(
            "  "
            + t("Watching {nom} ({pid}), Ctrl-C to stop.").format(
                nom=affichable(cible["nom"]), pid=cible["pid"]
            )
        )
        echantillons = []
        soft = cible["soft"]
        debut = None
        try:
            while True:
                p = system_fd.processus(cible["pid"])
                if (
                    p is None
                    or p["starttime"] != cible["starttime"]
                    or p["ouverts"] is None
                ):
                    print(
                        f"  ⚠ {t('The process ended, changed, or cannot be read: watch stopped.')}"
                    )
                    break
                maintenant = horloge()
                if debut is None:
                    debut = maintenant
                ecoule = maintenant - debut
                soft = p["soft"]
                echantillons.append((ecoule, p["ouverts"]))
                pct = "—" if p["pourcentage"] is None else f"{p['pourcentage']:.1f} %"
                print(f"  {ecoule:>7.0f} s  {p['ouverts']:>7}/{_limite(soft)}  {pct}")
                if ecoule >= minutes * 60:
                    break
                dormir(intervalle)
        except KeyboardInterrupt:
            print()
        self._system_fd_bilan(echantillons, soft)

    def _system_fd_bilan(self, echantillons, soft):
        """La tendance des échantillons et le temps estimé avant `soft`."""
        print(f"  {t('Summary:')}")
        tend = system_fd.tendance(echantillons, soft)
        if tend["pente_min"] is None:
            print(f"  {t('Not enough samples for a trend.')}")
            return
        print(
            "  "
            + t("Trend: {pente} descriptors per minute.").format(
                pente=f"{tend['pente_min']:+.1f}"
            )
        )
        if tend["eta_s"] is not None:
            print(
                "  "
                + t("At this rate, the soft limit is reached in {duree}.").format(
                    duree=delai(tend["eta_s"])
                )
            )
        elif tend["pente_min"] <= 0:
            print(f"  {t('No growth: the limit is not getting closer.')}")
        print()

    def fd_limit_cli(self, argv):
        """« todo.py fd-limit <pid> » : _system_fd_prlimit sur ce pid, sans
        palmarès. Rend le code de sortie : 0 une fois le parcours fini,
        quelle qu'en soit l'issue, 1 pour un pid absent, mal écrit, ou
        d'un processus qui n'existe pas. Le terminal que le deck ouvre se
        ferme avec la commande : sur un terminal, la sortie attend Entrée,
        pour que le résultat reste lisible."""
        pid = entier(argv[0]) if len(argv) == 1 else None
        if not pid or system_fd.processus(pid) is None:
            print(
                f"❌ {t('Usage: todo.py fd-limit <pid>, the number of a running process.')}"
            )
            code = 1
        else:
            self._system_fd_prlimit(pid=pid)
            code = 0
        _attendre_fermeture()
        return code

    def _system_fd_prlimit(self, pid=None):
        """Changer la limite d'un processus : celui de `pid` quand il est
        donné, sinon celui choisi dans le palmarès. La soft, et la hard si
        on la tape. Le plan de plan_prlimit passe par
        system_plan_menu.appliquer ; juste avant d'exécuter, le pid est
        revérifié (meme_processus), puis la limite est relue. Sans palmarès,
        fs.nr_open se lit par system_fd.nr_open ; un processus dont stat est
        refusé (nom à None) n'a pas de limite lisible, et rien n'est
        proposé."""
        if pid is None:
            vue = self._system_fd_vue()
            if vue is None:
                return
            cible = self._system_fd_choisir(vue)
            nr_open = vue["systeme"].get("nr_open")
        else:
            cible = system_fd.processus(pid)
            nr_open = system_fd.nr_open()
            if cible is None:
                print(f"  ⚠ {t('The process is gone.')}")
                return
            if cible["nom"] is None:
                print(f"  ⚠ {t('Its limit cannot be read from this account.')}")
                return
            print(
                "  "
                + t(
                    "{nom} ({pid}): {ouverts} open, soft limit {soft}, hard {hard}."
                ).format(
                    nom=affichable(cible["nom"]),
                    pid=cible["pid"],
                    ouverts="?" if cible["ouverts"] is None else cible["ouverts"],
                    soft=_limite(cible["soft"]),
                    hard=_limite(cible["hard"]),
                )
            )
            if not self._system_fd_sous_alerte_oui(cible):
                return
        if cible is None:
            return
        print(
            "  "
            + t("Current limit: soft {soft}, hard {hard}.").format(
                soft=_limite(cible["soft"]), hard=_limite(cible["hard"])
            )
        )
        soft = self._system_fd_nombre(t("New soft limit, Enter to cancel: "))
        if soft is _ANNULE:
            return
        hard = self._system_fd_nombre(
            t("New hard limit, Enter to keep {hard}: ").format(
                hard=_limite(cible["hard"])
            ),
            vide=None,
        )
        if hard is _ANNULE:
            return
        res = system_fd.plan_prlimit(
            cible, soft, hard, nr_open or NR_OPEN_DEFAUT, os.getuid()
        )

        def avant():
            if system_fd.meme_processus(cible):
                return True
            print("  ⚠ " + system_plan_menu.message(RAISONS_FD, "pid-changed", cible))
            return False

        if not system_plan_menu.appliquer(
            self, res, RAISONS_FD, ALERTES_FD, DEUX_FOIS_FD, avant
        ):
            return
        p = system_fd.processus(cible["pid"])
        if p is None:
            print(f"  ⚠ {t('The process is gone.')}")
            return
        if p["nom"] is None:
            print(f"  ⚠ {t('Its limit can no longer be read from this account.')}")
            return
        print(
            "  "
            + t("Limit now: soft {soft}, hard {hard}.").format(
                soft=_limite(p["soft"]), hard=_limite(p["hard"])
            )
        )

    def _system_fd_session(self):
        """La limite par défaut des services de la session : l'état (les
        fichiers qui la fixent dans l'ordre, les sessions ouvertes, le
        linger), les nouvelles valeurs, puis le plan de plan_session. Sans
        gestionnaire utilisateur, le refus vient avant toute question. La
        commande de retour s'affiche, et se sauve dans private/diagnostic/
        avant toute écriture : si elle ne se sauve pas, rien ne s'écrit.
        Après coup, daemon-reload est proposé (Ctrl-C l'interrompt et
        ramène au sous-menu), l'état relu dit si la valeur est en vigueur,
        puis s'affiche la ligne « Max open files » du gestionnaire
        utilisateur lui-même."""
        etat = system_fd.etat_session()
        if etat["lecture_ok"]:
            actuel = t(
                "Current default of the session: soft {soft}, hard {hard}."
            ).format(soft=_limite(etat["soft"]), hard=_limite(etat["hard"]))
        else:
            actuel = t(
                "Current default of the session: soft {soft}, hard {hard}."
            ).format(soft=t("unavailable"), hard=t("unavailable"))
        print(f"  {actuel}")
        if system_fd.sans_gestionnaire(etat):
            print("  ⚠ " + system_plan_menu.message(RAISONS_FD, "no-user-manager", {}))
            return
        if etat["setters"]:
            print(f"  {t('Set by, in order of application (the last one wins):')}")
            for s in etat["setters"]:
                print(f"    {affichable(s['path'])} ({affichable(s['value'])})")
        else:
            print(f"  {t('No file sets it: the systemd default applies.')}")
        print("  " + t("Open sessions of this account: {n}").format(n=etat["sessions"]))
        # Ce que linger implique est la mise en garde « linger » du plan.
        if etat["linger"]:
            print(f"  {t('Linger is on.')}")
        else:
            print(f"  {t('Linger is off.')}")
        print(
            f"  {t('A narrower change is safer: the limit of a single process [4] touches nothing else.')}"
        )
        soft = self._system_fd_nombre(
            t("New soft limit of the session, Enter to cancel: ")
        )
        if soft is _ANNULE:
            return
        if etat["lecture_ok"] and etat["hard"] is not None:
            hard = self._system_fd_nombre(
                t("New hard limit of the session, Enter for {hard}: ").format(
                    hard=etat["hard"]
                ),
                vide=etat["hard"],
            )
        else:
            hard = self._system_fd_nombre(
                t("New hard limit of the session, Enter to cancel: ")
            )
        if hard is _ANNULE:
            return
        with tempfile.TemporaryDirectory(prefix="erplibre_nofile_") as dossier:
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            res = system_fd.plan_session(etat, soft, hard, dossier, stamp)
            retour = [shlex.join(c) for c in res["details"].get("revert", [])]
            if res["ok"] and retour:
                print(
                    f"  {t('To undo it, from a text console (Ctrl+Alt+F3) if the desktop no longer starts:')}"
                )
                for ligne in retour:
                    print(f"    {ligne}")

            def avant():
                # Sans commande de retour sauvée, rien ne s'écrit.
                try:
                    chemin = system_rapport.sauver("retour_limite_session", retour)
                except OSError as e:
                    print(
                        "  ⚠ "
                        + t("The revert command could not be saved: {error}").format(
                            error=affichable(e)
                        )
                    )
                    print(f"  {t('Nothing changed.')}")
                    return False
                print(f"  ✓ {t('Revert command saved:')} {chemin}")
                return True

            if not system_plan_menu.appliquer(
                self, res, RAISONS_FD, ALERTES_FD, DEUX_FOIS_FD, avant
            ):
                return
        recharger = system_fd.plan_recharger()
        for cmd in recharger:
            print(f"  {t('Will execute:')} {shlex.join(cmd)}")
        recharge = system_plan_menu.oui(
            self, t("Reload the user manager now? (y/N): "), abandon=None
        )
        if recharge is None:
            return
        if recharge:
            for cmd in recharger:
                try:
                    statut = self.execute.exec_command_live(
                        shlex.join(cmd), source_erplibre=False
                    )
                except KeyboardInterrupt:
                    print(f"\n  ⚠ {t('Interrupted at:')} {shlex.join(cmd)}")
                    return
                if statut:
                    print(f"  ⚠ {t('Command failed:')} {shlex.join(cmd)}")
                    break
        if system_fd.en_vigueur(system_fd.etat_session(), soft, hard):
            print(f"  ✓ {t('The new limit is in effect.')}")
        else:
            print(
                f"  ⚠ {t('The new limit is not yet in effect: restart the graphical session.')}"
            )
        # La limite que le gestionnaire lui-même porte : une hard au-delà de
        # la sienne est rabattue sans erreur.
        gestionnaire = system_fd.limites_gestionnaire()
        if gestionnaire is not None and gestionnaire["ligne"]:
            print(
                "  "
                + t("User manager (systemd --user, pid {pid}):").format(
                    pid=gestionnaire["pid"]
                )
                + f" {affichable(gestionnaire['ligne'])}"
            )

    def _system_fd_choisir_appli(self, apps):
        """L'application dont on tape le numéro dans la liste numérotée de
        `apps` ; un texte qui n'est pas un numéro filtre la liste par nom
        ou par id, sans casse, et la réaffiche. None sur Entrée, EOF,
        Ctrl-C ou un numéro hors de la liste."""
        liste = apps
        while True:
            for i, app in enumerate(liste, 1):
                ligne = f"  [{i}] {affichable(app['nom'])} ({affichable(app['id'])})"
                if app["enveloppee"]:
                    ligne += f" — {t('limit raised by ERPLibre')}"
                if app["source_changee"]:
                    ligne += f" — ⚠ {t('the source has changed since (package update): redo')}"
                print(ligne)
            try:
                reponse = input(
                    t(
                        "Application number, or text to filter the list, Enter to cancel: "
                    )
                ).strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return None
            if not reponse:
                return None
            numero = entier(reponse)
            if numero is not None:
                if 1 <= numero <= len(liste):
                    return liste[numero - 1]
                print(f"  ⚠ {t('Not a valid choice:')} {affichable(reponse)}")
                return None
            filtre = reponse.casefold()
            liste = [
                a
                for a in apps
                if filtre in a["nom"].casefold() or filtre in a["id"].casefold()
            ]
            if not liste:
                print(f"  ⚠ {t('No application matches:')} {affichable(reponse)}")
                liste = apps

    def _system_fd_appli(self):
        """La limite d'une application, choisie parmi toutes celles du
        bureau. Une application que lance déjà une copie d'ERPLibre se
        voit proposer le retrait de cette copie (plan_retrait_appli) ; une
        autre, une soft (SOFT_APPLI_DEFAUT sur Entrée), puis le plan de
        plan_appli, borné par la hard de TODO lui-même : celle de la
        session, dont une application du bureau hérite aussi. La commande
        de retour s'affiche avant la question."""
        apps = system_fd.applications(langue=langue_bureau())
        if not apps:
            print(f"  {t('No application found.')}")
            return
        app = self._system_fd_choisir_appli(apps)
        if app is None:
            return
        if app["enveloppee"]:
            print(
                "  "
                + t(
                    "{nom} already starts under a raised limit set by ERPLibre: this removes it."
                ).format(nom=affichable(app["nom"]))
            )
            res = system_fd.plan_retrait_appli(app["id"])
            system_plan_menu.appliquer(self, res, RAISONS_APPLI, ALERTES_FD)
            return
        soft = self._system_fd_nombre(
            t("Soft limit for {nom}, Enter for {defaut}: ").format(
                nom=affichable(app["nom"]), defaut=SOFT_APPLI_DEFAUT
            ),
            vide=SOFT_APPLI_DEFAUT,
        )
        if soft is _ANNULE:
            return
        hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
        if hard == resource.RLIM_INFINITY:
            hard = None
        with tempfile.TemporaryDirectory(prefix="erplibre_appli_") as dossier:
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            res = system_fd.plan_appli(
                app["id"], soft, "/", None, dossier, stamp, hard=hard
            )
            retour = [shlex.join(c) for c in res["details"].get("revert", [])]
            if res["ok"] and retour:
                print(f"  {t('To undo it:')}")
                for ligne in retour:
                    print(f"    {ligne}")
            system_plan_menu.appliquer(self, res, RAISONS_APPLI, ALERTES_FD)
