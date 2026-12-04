#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu Système › Plantages : les plantages enregistrés par
systemd-coredump sur une période, puis le détail de l'un d'eux — les
descripteurs ouverts au plantage, `coredumpctl info`, puis
`coredumpctl debug` dans gdb — et la sauvegarde de la liste et de l'info.

Les lectures et les argv viennent de system_crash, sans phrase : ce
fichier les traduit et pose les questions. Rien d'interactif ne tourne en
root : le plantage d'un autre compte ne se lit que par `coredumpctl info`
sous `sudo -n`, sortie capturée puis montrée en tant qu'utilisateur, et
`coredumpctl debug` n'est jamais proposé par sudo ni depuis root.

Mixin de la classe TODO : ses méthodes vivent sur la même instance que
celles des autres fichiers, elles s'appellent donc par « self. ».
"""

import datetime
import glob
import os
import pwd
import re
import shlex
import shutil
import signal
import subprocess
import sys

import click

from script.todo import (
    system_crash,
    system_journal,
    system_plan_menu,
    system_rapport,
)
from script.todo.system_fd_menu import type_dominant
from script.todo.system_menu import affichable, octets
from script.todo.todo_i18n import t

# Les périodes du sous-menu, dans l'ordre de leurs numéros : (--since, clé).
# None demande une date.
PERIODES = [
    ("-24h", "Crashes of the last 24 hours"),
    ("-7d", "Crashes of the last 7 days"),
    ("-30d", "Crashes of the last 30 days"),
    (None, "Crashes since a date"),
]

# Le champ corefile de coredumpctl -> sa clé de traduction.
CORES = {
    "present": "core present",
    "missing": "core missing",
    "none": "no core",
    "inaccessible": "core inaccessible",
}

# Les plantages affichés en ligne ; la sauvegarde les a tous.
AFFICHES = 30

# Au-delà de soft − MARGE_LIMITE descripteurs ouverts, le plantage est dit
# « à la limite » : le processus n'avait plus de quoi ouvrir un fichier.
MARGE_LIMITE = 2

DELAI_LECTURE = 30

# Le serveur fédérateur d'elfutils, quand ni l'environnement ni
# /etc/debuginfod n'en nomment un.
DEBUGINFOD_DEFAUT = "https://debuginfod.elfutils.org/"

# Une ligne de champ de `coredumpctl info` : le nom aligné à droite, puis
# « : ». Les lignes de suite d'un champ sur plusieurs lignes n'ont pas de
# nom à la colonne du deux-points.
_RE_CHAMP = re.compile(r"^(\s*)([A-Z][A-Za-z ]*):(\s|$)")


def _date(us):
    """Une date de coredumpctl (µs depuis l'époque) en heure locale ; « ? »
    sans date ou hors de ce que l'horloge représente."""
    if us is None:
        return "?"
    try:
        return datetime.datetime.fromtimestamp(us / 1e6).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return "?"


def compte(uid):
    """Le compte d'un plantage : « vous » pour l'uid courant, sinon le nom
    du compte, sinon l'uid lui-même quand il n'a pas d'entrée passwd ;
    « ? » sans uid. Le nom vient de la base des comptes : il passe par
    `affichable`."""
    if uid is None:
        return "?"
    if uid == os.getuid():
        return t("you")
    try:
        return affichable(pwd.getpwuid(uid).pw_name)
    except KeyError:
        return str(uid)


def ligne_plantage(numero, entree):
    """Une ligne par plantage : date locale, pid, compte, signal,
    exécutable, état du core et sa taille sur disque (« — » si elle est
    inconnue)."""
    sig = entree.get("signal") or entree.get("sig")
    core = entree.get("corefile")
    taille = octets(entree.get("size")) or "—"
    return (
        f"  [{numero}] {_date(entree.get('time'))}"
        f"  {entree.get('pid')}"
        f"  {compte(entree.get('uid'))}"
        f"  {affichable(sig if sig is not None else '?')}"
        f"  {affichable(entree.get('exe') or '?')}"
        f"  · {t(CORES[core]) if core in CORES else affichable(core or '?')}"
        f"  {taille}"
    )


def a_la_limite(descripteurs):
    """Vrai quand les descripteurs ouverts atteignent la limite soft moins
    MARGE_LIMITE ; jamais pour une limite illimitée (None)."""
    soft = descripteurs.get("soft")
    return soft is not None and descripteurs["ouverts"] >= soft - MARGE_LIMITE


def sans_environnement(lignes):
    """Les lignes de `coredumpctl info` sans le champ Environment ni ses
    lignes de suite : l'environnement d'un processus porte souvent des
    secrets. Le champ finit à la ligne qui porte un nom de champ au même
    deux-points ; sans elle, tout ce qui suit est retiré plutôt que gardé à
    tort."""
    res = []
    colonne = None
    for ligne in lignes:
        m = _RE_CHAMP.match(ligne)
        if colonne is not None:
            if m and m.end(2) == colonne:
                colonne = None
            else:
                continue
        if m and m.group(2) == "Environment":
            colonne = m.end(2)
            continue
        res.append(ligne)
    return res


def urls_debuginfod(environ, dossier="/etc/debuginfod"):
    """Les serveurs debuginfod : DEBUGINFOD_URLS de `environ`, sinon les
    fichiers `*.urls` de `dossier` (ceux que les profils de shell des
    distributions lisent), sinon DEBUGINFOD_DEFAUT."""
    if environ.get("DEBUGINFOD_URLS", "").strip():
        return environ["DEBUGINFOD_URLS"].strip()
    urls = []
    for chemin in sorted(glob.glob(os.path.join(dossier, "*.urls"))):
        try:
            with open(chemin, encoding="utf-8", errors="replace") as f:
                urls += f.read().split()
        except OSError:
            continue
    return " ".join(urls) or DEBUGINFOD_DEFAUT


def cache_debuginfod(environ):
    """Le cache du client debuginfod : DEBUGINFOD_CACHE_PATH, sinon
    $XDG_CACHE_HOME/debuginfod_client, sinon ~/.cache/debuginfod_client."""
    if environ.get("DEBUGINFOD_CACHE_PATH"):
        return environ["DEBUGINFOD_CACHE_PATH"]
    base = environ.get("XDG_CACHE_HOME") or os.path.join(
        os.path.expanduser("~"), ".cache"
    )
    return os.path.join(base, "debuginfod_client")


def _sans_signal(signum, frame):
    """Le gestionnaire de SIGINT pendant gdb : le Ctrl-C revient à gdb, qui
    s'en sert pour interrompre le programme, et non à ce processus. Un
    gestionnaire, et non SIG_IGN, parce qu'un signal ignoré le reste chez
    l'enfant après exec."""


class SystemCrashMenuMixin:
    def _system_crash(self):
        """La disponibilité, puis le sous-menu des périodes. Sans
        coredumpctl, rien n'est proposé ; un core_pattern qui ne passe pas
        par systemd-coredump et Storage=none se disent, et la liste reste
        proposée : elle montre ce qui est déjà enregistré."""
        dispo = system_crash.disponibilite()
        if not dispo["binaire"]:
            print(
                f"  ⚠ {t('coredumpctl is not installed: systemd-coredump records no crash here.')}"
            )
            return False
        if not dispo["par_systemd"]:
            print(
                "  ⚠ "
                + t(
                    "The kernel does not hand its core dumps to systemd-coredump (core_pattern: {pattern}): new crashes are not recorded."
                ).format(pattern=affichable(dispo["core_pattern"] or "?"))
            )
        if dispo["storage"] == "none":
            print(
                f"  ⚠ {t('Storage=none: the crashes are listed without their core file, so they cannot be debugged.')}"
            )
        choices = [{"prompt_description": t(cle)} for _, cle in PERIODES]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            if status not in [str(i) for i in range(1, len(PERIODES) + 1)]:
                print(t("Command not found !"))
                continue
            depuis = PERIODES[int(status) - 1][0] or self._system_crash_date()
            if depuis:
                self._system_crash_lister(depuis, dispo)

    def _system_crash_date(self):
        """Le début tapé, au format de system_journal.lire_date ; None pour
        une date fautive, EOF ou Ctrl-C."""
        try:
            texte = input(t("Start (YYYY-MM-DD HH:MM, or HH:MM for today): "))
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        date = system_journal.lire_date(texte, datetime.datetime.now())
        if date is None:
            print(
                f"  ⚠ {t('The start is not a date (YYYY-MM-DD HH:MM, or HH:MM for today).')}"
            )
        return date

    def _system_crash_lister(self, depuis, dispo):
        """La liste depuis `depuis`, du plus récent au plus ancien, les
        AFFICHES premiers en ligne ; puis le détail d'un plantage au choix
        (Entrée le passe) et la sauvegarde. Une saisie invalide, EOF ou
        Ctrl-C à une question ramène au sous-menu."""
        equivalent = shlex.join(
            ["coredumpctl", "list", "--no-pager", f"--since={depuis}"]
        )
        print(f"  {t('Equivalent:')} {equivalent}")
        entrees = system_crash.lister(depuis)
        if entrees is None:
            print(f"  ⚠ {t('coredumpctl could not list the crashes.')}")
            return
        if not entrees:
            print(f"  {t('No crash in this period.')}")
            return
        recents = list(reversed(entrees))
        liste = [ligne_plantage(i, e) for i, e in enumerate(recents, 1)]
        for ligne in liste[:AFFICHES]:
            print(ligne)
        if len(liste) > AFFICHES:
            print(
                "  … "
                + t("{n} more crashes: save the list to keep them all.").format(
                    n=len(liste) - AFFICHES
                )
            )
        numero = system_plan_menu.numero(
            self,
            t("Crash number for its detail, Enter to skip: "),
            min(len(recents), AFFICHES),
            defaut=0,
        )
        if numero is None:
            return
        info, par_sudo = [], False
        if numero:
            vu = self._system_crash_detail(recents[numero - 1], dispo)
            if vu is None:
                return
            info, par_sudo = vu
        self._system_crash_sauver(
            [f"{t('Equivalent:')} {equivalent}"] + liste, info, par_sudo
        )

    def _system_crash_detail(self, entree, dispo):
        """Les descripteurs au plantage, l'info, puis l'offre de debug.
        Rend (lignes de l'info, vrai si elles ont été lues par sudo), sans
        ligne si l'info n'est pas lue, ou None quand une question est
        abandonnée."""
        self._system_crash_descripteurs(entree)
        autre = entree.get("uid") != os.getuid() and os.geteuid() != 0
        if autre:
            print(
                "  "
                + t(
                    "This crash belongs to another account (uid {uid}): only its info is offered, through sudo."
                ).format(uid=affichable(entree.get("uid")))
            )
        info = self._system_crash_info(entree, autre)
        if info is None:
            return None
        if autre or os.geteuid() == 0:
            return info, autre and bool(info)
        if dispo["storage"] == "none":
            return info, False
        if entree.get("corefile") != "present":
            print(
                "  "
                + t("No core file to debug ({core}).").format(
                    core=t(CORES.get(entree.get("corefile"), "no core"))
                )
            )
            return info, False
        if self._system_crash_debug(entree, dispo) is None:
            return None
        return info, False

    def _system_crash_descripteurs(self, entree):
        """« ouverts / soft, type dominant » au plantage, lus dans l'entrée
        du journal ; la mise en garde « à la limite » si ouverts ≥ soft − 2."""
        argv = system_crash.argv_descripteurs(entree)
        print(f"  {t('Will execute:')} {shlex.join(argv)}")
        fds = system_crash.descripteurs_au_plantage(entree)
        if fds is None:
            print(
                f"  {t('Descriptors at crash: unknown (the journal entry cannot be read, or does not carry them).')}"
            )
            return
        soft = "∞" if fds["soft"] is None else fds["soft"]
        print(
            "  "
            + t(
                "Descriptors at crash: {open} open / {soft} soft, mostly {type}"
            ).format(
                open=fds["ouverts"],
                soft=soft,
                type=type_dominant(fds["types"]),
            )
        )
        if a_la_limite(fds):
            print(
                f"  ⚠ {t('The process was at the limit of its descriptors when it crashed: running out of them may be the cause.')}"
            )

    def _system_crash_info(self, entree, par_sudo):
        """`coredumpctl info` après un oui, capturé puis montré sans son
        champ Environment : par less sur un terminal qui l'a, en tant
        qu'utilisateur, sinon à l'écran. Par sudo, `sudo -v` demande d'abord
        le mot de passe, puis `sudo -n` lit sans plus rien demander. Rend
        les lignes montrées, [] sur un non ou un échec, None sur EOF ou
        Ctrl-C."""
        argv = system_crash.argv_info(entree)
        if par_sudo:
            argv = ["sudo", "-n", "--"] + argv
            print(f"  {t('Will execute:')} sudo -v ; {shlex.join(argv)}")
            invite = t("Read its info through sudo? (y/N): ")
        else:
            print(f"  {t('Will execute:')} {shlex.join(argv)}")
            invite = t("Show the coredumpctl info? (y/N): ")
        accepte = system_plan_menu.oui(self, invite, abandon=None)
        if accepte is None:
            return None
        if not accepte:
            return []
        try:
            if par_sudo and subprocess.run(["sudo", "-v"]).returncode:
                print(f"  ⚠ {t('sudo failed: nothing was read.')}")
                return []
            r = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                errors="replace",
                env=dict(os.environ, LC_ALL="C"),
                timeout=DELAI_LECTURE,
            )
        except KeyboardInterrupt:
            print()
            return None
        except (OSError, subprocess.SubprocessError) as e:
            print(f"  ⚠ {affichable(e)}")
            return []
        if r.returncode:
            print(
                "  ⚠ "
                + t("coredumpctl info ended with status {n}.").format(n=r.returncode)
            )
            for ligne in (r.stderr or "").splitlines()[:5]:
                print(f"    {affichable(ligne)}")
            return []
        lignes = [
            affichable(x) for x in sans_environnement((r.stdout or "").splitlines())
        ]
        if sys.stdout.isatty() and shutil.which("less"):
            # Le Ctrl-C tombé dans less arrive aussi à ce processus :
            # subprocess.run tue less et relance KeyboardInterrupt.
            try:
                subprocess.run(
                    ["less", "-R"], input="\n".join(lignes) + "\n", text=True
                )
            except KeyboardInterrupt:
                print()
                return None
            except OSError:
                print("\n".join(lignes))
        else:
            print("\n".join(lignes))
        return [f"{t('Will execute:')} {shlex.join(argv)}"] + lignes

    def _system_crash_debug(self, entree, dispo):
        """`coredumpctl debug` dans gdb, sous le compte de l'utilisateur.
        D'abord la taille du core et la place libre de /var/tmp, où il est
        décompressé : refus si elle manque. Puis gdb, installé au besoin
        par l'installateur des outils CPU, et debuginfod sur un oui
        explicite seulement : DEBUGINFOD_URLS n'est posé que dans
        l'environnement de cette commande, et retiré sinon. Rend vrai,
        faux pour un refus ou un non, None sur EOF ou Ctrl-C à l'une de
        ses questions, celles de l'installation de gdb et du cache
        comprises."""
        place = system_crash.place_debug(entree)
        print(
            "  "
            + t(
                "Core size on disk: {size} (larger once decompressed); free in /var/tmp: {free}"
            ).format(
                size=octets(place["taille"]) or "?",
                free=octets(place["libre_var_tmp"]) or "?",
            )
        )
        if place["assez"] is False:
            print(
                f"  ⚠ {t('There is not enough room in /var/tmp to decompress this core: debug is not offered.')}"
            )
            return False
        if place["assez"] is None:
            print(
                f"  ⚠ {t('The room needed in /var/tmp cannot be checked: debug may fill it.')}"
            )
        argv = system_crash.argv_debug(entree)
        print(f"  {t('Will execute:')} {shlex.join(argv)}")
        accepte = system_plan_menu.oui(
            self, t("Open this core in gdb? (y/N): "), abandon=None
        )
        if not accepte:
            return accepte
        gdb = self._system_crash_gdb(dispo["nix"])
        if not gdb:
            return gdb
        env = {k: v for k, v in os.environ.items() if k != "DEBUGINFOD_URLS"}
        urls = urls_debuginfod(os.environ)
        debuginfod = system_plan_menu.oui(
            self,
            t(
                "debuginfod fetches the missing debug symbols from {urls}: it sends build-ids to a remote server, fills ~/.cache/debuginfod_client. Use it for this session? (y/N): "
            ).format(urls=affichable(urls)),
            abandon=None,
        )
        if debuginfod is None:
            return None
        commande = shlex.join(argv)
        if debuginfod:
            env["DEBUGINFOD_URLS"] = urls
            commande = f"DEBUGINFOD_URLS={shlex.quote(urls)} {commande}"
        print(f"  {t('Will execute:')} {commande}")
        print(f"  {t('In gdb, bt shows the stack, quit leaves.')}")
        precedent = signal.signal(signal.SIGINT, _sans_signal)
        try:
            subprocess.run(argv, env=env)
        except OSError as e:
            print(f"  ⚠ {affichable(e)}")
        finally:
            # None : un gestionnaire posé hors de Python, qui ne se remet
            # pas ; celui de Python rend alors Ctrl-C aux questions.
            signal.signal(signal.SIGINT, precedent or signal.default_int_handler)
        if debuginfod and self._system_crash_cache() is None:
            return None
        return True

    def _system_crash_gdb(self, nix):
        """Vrai quand gdb est dans le PATH, au besoin après son installation
        par _system_cpu_installer ; sur NixOS, la commande nix-shell à
        lancer soi-même. Faux sur un non ou un échec, None sur EOF ou
        Ctrl-C à la question d'installation."""
        if shutil.which("gdb"):
            return True
        print(f"  ⚠ {t('gdb is not installed.')}")
        if nix:
            print(f"  {t('On NixOS, run it inside: nix-shell -p gdb')}")
            return False
        try:
            if not self._system_cpu_installer("gdb"):
                return False
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if not shutil.which("gdb"):
            print(f"  ⚠ gdb {t('is still not in the PATH.')}")
            return False
        return True

    def _system_crash_cache(self):
        """Après une session debuginfod, propose de vider son cache. Rend
        vrai s'il est vidé, faux sans cache ou sur un non, None sur EOF ou
        Ctrl-C."""
        cache = cache_debuginfod(os.environ)
        if not os.path.isdir(cache):
            return False
        print(f"  {t('Will execute:')} {shlex.join(['rm', '-rf', cache])}")
        vider = system_plan_menu.oui(
            self, t("Empty the debuginfod cache? (y/N): "), abandon=None
        )
        if vider:
            shutil.rmtree(cache, ignore_errors=True)
        return vider

    def _system_crash_sauver(self, liste, info, par_sudo):
        """La liste et l'info dans private/diagnostic/, après la mise en
        garde sur les secrets de la ligne de commande ; une info lue par
        sudo demande un second oui. L'environnement n'y est jamais : l'info
        arrive déjà sans lui."""
        print(
            f"  ⚠ {t('The command line of a process may hold secrets (passwords, tokens): check the file before sharing it. The environment is never saved.')}"
        )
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
        lignes = list(liste)
        if info:
            lignes += [""] + info
        try:
            chemin = system_rapport.sauver("plantage", lignes)
        except OSError as e:
            print(f"  ⚠ {affichable(e)}")
            return
        print(f"  ✓ {t('Report saved:')} {chemin}")
