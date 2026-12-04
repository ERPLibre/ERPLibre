#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu Système › Entrées/sorties : l'état instantané (la pression d'IO,
les débits des disques, les processus qui lisent ou écrivent le plus) et
les outils externes (iotop, pidstat, iostat, btop).

Les relevés viennent de system_io, sans phrase : ce fichier les met en
lignes, pose les questions, et lance les outils. La vue de toute la machine
passe par system_io.lecture_sudo, dont le programme s'affiche avec son
sha256 avant la question ; un refus, un Ctrl-C au mot de passe ou un
plantage du programme ramènent à la vue du compte. Les outils qui exigent
root (system_io.RACINE) ne se lancent par sudo qu'après un oui qui le dit.

Mixin de la classe TODO : ses méthodes vivent sur la même instance que
celles des autres fichiers, elles s'appellent donc par « self. ».
"""

import hashlib
import os
import shlex
import shutil
import signal
import subprocess

import click

from script.todo import system_cpu, system_fd, system_io, system_plan_menu
from script.todo.system_menu import affichable, octets
from script.todo.todo_i18n import t

INTERVALLE_DEFAUT = 5
INTERVALLE_MAX = 60

# Le nombre de lecteurs, puis d'écrivains, du palmarès.
PALMARES = 10

# Les genres de system_io.disques que le menu traduit ; dm, loop et zram
# s'affichent tels quels.
GENRES = {"partition": "partition", "autre": "other device"}


def debit(octets_s):
    """Un débit en octets par seconde, « 1.5 Kio/s »."""
    return f"{octets(octets_s)}/s"


def lignes_pression(psi):
    """La pression d'IO : some et full en avg10, avg60 et avg300 ; une
    phrase psi-unavailable sans PSI."""
    if psi is None:
        return [
            "  "
            + t(
                "IO pressure is not available: PSI is off in this kernel (psi=0), or this is a container."
            )
        ]
    lignes = [
        f"  {t('IO pressure, share of the time spent waiting for IO (10 s, 60 s, 300 s):')}"
    ]
    for cle, sens in (
        ("some", t("at least one task waits")),
        ("full", t("all tasks wait at once")),
    ):
        v = psi.get(cle)
        if not v:
            continue
        moyennes = "  ".join(
            f"{v.get(a, 0.0):6.2f} %" for a in ("avg10", "avg60", "avg300")
        )
        lignes.append(f"    {cle:<5} {moyennes}   · {sens}")
    return lignes


def lignes_disques(debits, secondes):
    """Les disques entiers, puis leur total, puis les autres périphériques
    (partitions, dm, loop, zram), listés à part et jamais additionnés : ils
    comptent une seconde fois les octets de leur disque."""
    total = next(d for d in debits if d["genre"] == "total")
    appareils = [d for d in debits if d["genre"] != "total"]
    entiers = [d for d in appareils if d["entier"]]
    autres = [d for d in appareils if not d["entier"]]
    lignes = [
        "  " + t("Whole disks over {s:.1f} s:").format(s=secondes),
        f"    {t('Disk'):<14} {t('Read/s'):>14} {t('Written/s'):>14}",
    ]
    for d in entiers:
        lignes.append(
            f"    {affichable(d['nom']):<14} {debit(d['lus_s']):>14}"
            f" {debit(d['ecrits_s']):>14}"
        )
    if not entiers:
        lignes.append(f"    {t('No whole disk.')}")
    lignes.append(
        f"    {t('Total'):<14} {debit(total['lus_s']):>14}"
        f" {debit(total['ecrits_s']):>14}"
    )
    if autres:
        lignes.append(
            f"  {t('Other devices, never added (partitions, dm, loop, zram):')}"
        )
        for d in autres:
            genre = GENRES.get(d["genre"])
            genre = t(genre) if genre else affichable(d["genre"])
            nom = f"{affichable(d['nom'])} ({genre})"
            lignes.append(
                f"    {nom:<24} {debit(d['lus_s']):>14} {debit(d['ecrits_s']):>14}"
            )
    return lignes


def lignes_processus(titre, vide, rangs):
    """Un palmarès : le titre, puis pid, nom, lus et écrits par seconde ;
    la phrase `vide` sans processus actif."""
    lignes = [f"  {titre}"]
    if not rangs:
        lignes.append(f"    {vide}")
        return lignes
    lignes.append(
        f"    {'PID':>7}  {t('Name'):<16} {t('Read/s'):>14} {t('Written/s'):>14}"
    )
    for p in rangs:
        lignes.append(
            f"    {p['pid']:>7}  {affichable(p['nom'] or '?'):<16.16}"
            f" {debit(p['lus_s']):>14} {debit(p['ecrits_s']):>14}"
        )
    return lignes


def lignes_etat(psi, releve, sudo, hidepid, n=None):
    """L'état instantané en lignes : la pression, les disques, la portée
    de la vue, les N premiers lecteurs puis écrivains (PALMARES par
    défaut, lu à l'appel), les illisibles, hidepid dans la vue du compte,
    puis les fichiers équivalents à lire soi-même. `releve` a la forme de
    system_io.releve ; ses secondes sont l'intervalle mesuré."""
    n = PALMARES if n is None else n
    secondes = releve["secondes"]
    debits = system_io.debits(
        releve["disques_avant"], releve["disques_apres"], secondes
    )
    top = system_io.palmares(releve["avant"], releve["apres"], secondes, n)
    lignes = lignes_pression(psi) + [""] + lignes_disques(debits, secondes)
    lignes.append("")
    if sudo:
        lignes.append(f"  {t('Scope: the whole machine, read as root.')}")
    else:
        lignes.append(f"  {t('Scope: the processes of this account.')}")
    lignes += lignes_processus(
        t("Processes that read the most:"),
        t("No process read from storage during the interval."),
        top["lecteurs"],
    )
    lignes += lignes_processus(
        t("Processes that write the most:"),
        t("No process wrote to storage during the interval."),
        top["ecrivains"],
    )
    if top["illisibles"]:
        lignes.append(
            "  "
            + t(
                "{n} processes cannot be read (other accounts, or not dumpable): see the whole machine (sudo) to count them."
            ).format(n=top["illisibles"])
        )
    if hidepid and not sudo:
        lignes.append(
            "  "
            + t(
                "/proc is mounted with hidepid: the processes of other accounts are invisible, not only unreadable."
            )
        )
    premiers = top["lecteurs"] or top["ecrivains"]
    pid = premiers[0]["pid"] if premiers else "PID"
    lignes.append(
        f"  {t('Equivalent:')} cat /proc/pressure/io ; cat /proc/diskstats ;"
        f" cat /proc/{pid}/io"
    )
    return lignes


# Le refus d'un outil que root lancerait, par code de system_io.refus_racine.
REFUS_RACINE = {
    "not-root": "{path} does not belong to root: it is not run as root.",
    "writable": "{path} can be modified by another account than root: it is not run as root.",
    "unreadable": "{path} cannot be read: it is not run as root.",
}


def chemin_outil(nom):
    """Le chemin de `nom` dans le PATH du compte, ou, pour un outil qui
    exige root, dans les seuls dossiers du système
    (system_io.chemin_racine). None s'il n'est nulle part."""
    if nom in system_io.RACINE:
        return system_io.chemin_racine(nom)
    return shutil.which(nom)


def commande_nix(nom, args, racine):
    """La commande qui lance `nom` sans l'installer, sur NixOS. Pour un
    outil qui exige root, sudo -n s'exécute DANS le nix-shell, sur le
    chemin que le shell y trouve : sudo ne voit pas le PATH du nix-shell."""
    paquet = system_io.PAQUETS[nom]["nix"]
    if racine:
        lancer = f'sudo -n -- "$(command -v {nom})" {shlex.join(args)}'
    else:
        lancer = shlex.join([nom] + args)
    return ["nix-shell", "-p", paquet, "--run", lancer.rstrip()]


def _sans_signal(signum, frame):
    """Le gestionnaire de SIGINT pendant un outil lancé par sudo : le
    Ctrl-C revient à l'outil, qui finit de lui-même, et subprocess.run ne
    tue pas sudo par SIGKILL, ce qui ne lui laisserait pas le temps de
    rendre le terminal dans l'état où il l'a pris. Un gestionnaire, et non
    SIG_IGN, parce qu'un signal ignoré le reste chez l'enfant après
    exec."""


class SystemIoMenuMixin:
    def _system_io(self):
        """Le sous-menu des entrées/sorties."""
        choices = [
            {"prompt_description": t("Current state")},
            {"prompt_description": t("External tools")},
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._system_io_etat()
            elif status == "2":
                self._system_io_outils()
            else:
                print(t("Command not found !"))

    def _system_io_sudo_oui(self, secondes):
        """Montre la commande sudo, puis le nombre de lignes et le sha256
        du programme que root lira sur son entrée standard, AVANT de
        demander. « v » affiche ce programme et repose la question ; non
        par défaut. None sur EOF ou Ctrl-C, distinct du non."""
        code = system_io.code_sudo()
        args = shlex.join(["python3", "-I", "-", f"{secondes:g}", "/proc", "/sys"])
        print(
            f"  {t('Will execute:')} sudo -v ; sudo -n -- {args}"
            f" <{t('read-only reading of /proc/*/io and /proc/diskstats')}>"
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

    def _system_io_releve(self, secondes, sudo):
        """Le relevé de toute la machine par sudo si `sudo`, sinon, ou en
        repli, celui des processus du compte. Le repli suit un refus de
        sudo, un Ctrl-C au mot de passe ou pendant la mesure en root, et le
        plantage du programme root, dont la trace s'affiche. Un Ctrl-C
        pendant la mesure du compte remonte (KeyboardInterrupt)."""
        if sudo:
            print(
                "  "
                + t("Measuring for {s} s as root, after the sudo password.").format(
                    s=secondes
                )
            )
            releve = None
            try:
                releve = system_io.lecture_sudo(secondes=secondes)
            except system_fd.ErreurSudo as e:
                print(f"  ⚠ {t('The program run as root failed:')}")
                for ligne in e.trace.splitlines()[:20]:
                    print(f"    {affichable(ligne)}")
            if releve is not None:
                return releve
            print(f"  ⚠ {t('sudo failed: showing what reads without root.')}")
        print("  " + t("Measuring for {s} s, Ctrl-C to stop.").format(s=secondes))
        return system_io.releve(secondes=secondes, uid=os.getuid())

    def _system_io_etat(self):
        """L'intervalle (1 à INTERVALLE_MAX secondes), la question sudo,
        puis la mesure et ses lignes. Une saisie invalide, EOF ou Ctrl-C à
        une question, comme un Ctrl-C pendant la mesure du compte, ramène
        au sous-menu sans rien afficher."""
        secondes = system_plan_menu.numero(
            self,
            t("Interval in seconds (1 to {max}), Enter for {value}: ").format(
                max=INTERVALLE_MAX, value=INTERVALLE_DEFAUT
            ),
            INTERVALLE_MAX,
            defaut=INTERVALLE_DEFAUT,
        )
        if secondes is None:
            return
        sudo = self._system_io_sudo_oui(secondes)
        if sudo is None:
            return
        psi = system_io.pression()
        try:
            releve = self._system_io_releve(secondes, sudo)
        except KeyboardInterrupt:
            print(f"\n  ⚠ {t('Measurement interrupted: nothing is shown.')}")
            return
        par_sudo = bool(releve.get("sudo"))
        hidepid = False if par_sudo else system_fd.hidepid()
        print("\n".join(lignes_etat(psi, releve, par_sudo, hidepid)))
        print()

    def _system_io_outils(self):
        """Chaque outil de system_io.OUTILS et son état ; celui qu'on choisit
        est installé au besoin, puis lancé. Sur NixOS, un outil absent se
        lance dans un nix-shell éphémère. Un outil de system_io.RACINE se
        cherche dans les seuls dossiers du système, n'est lancé que si
        system_io.refus_racine accepte son chemin, et ne passe par sudo
        qu'après un oui qui le dit. Une saisie invalide, EOF
        ou Ctrl-C à une question ramène au sous-menu sans rien lancer."""
        nix = system_cpu.gestionnaire() == "nix"
        for i, (nom, _) in enumerate(system_io.OUTILS, 1):
            chemin = chemin_outil(nom)
            if chemin:
                note = f"✓ {chemin}"
            elif nix:
                note = f"✗ {t('not installed: runs in a nix-shell')}"
            elif system_cpu.plan_installation(nom, paquets=system_io.PAQUETS):
                note = f"✗ {t('not installed: can be installed')}"
            else:
                note = f"✗ {t('not installed, unknown package manager')}"
            if nom in system_io.RACINE:
                note += f"  · {t('needs root: runs through sudo')}"
            print(f"  [{i}] {nom:<8} {note}")
        numero = system_plan_menu.numero(
            self, t("Tool number, Enter for none: "), len(system_io.OUTILS)
        )
        if numero is None:
            return
        nom, args = system_io.OUTILS[numero - 1]
        racine = nom in system_io.RACINE and os.geteuid() != 0
        chemin = chemin_outil(nom)
        dans_nix = not chemin and nix
        if chemin:
            commande = [chemin] + args
        elif dans_nix:
            commande = commande_nix(nom, args, racine)
        else:
            plan = system_cpu.plan_installation(nom, paquets=system_io.PAQUETS)
            try:
                if not self._installer_outil(nom, plan):
                    return
            except (EOFError, KeyboardInterrupt):
                print()
                return
            chemin = chemin_outil(nom)
            if not chemin:
                print(f"  ⚠ {nom} {t('is still not in the PATH.')}")
                return
            commande = [chemin] + args
        if nom in system_io.RACINE and not dans_nix:
            refus = system_io.refus_racine(chemin)
            if refus:
                code, fautif = refus
                print(f"  ⚠ {t(REFUS_RACINE[code]).format(path=affichable(fautif))}")
                return
        if racine:
            self._system_io_lancer_root(nom, commande, dans_nix)
            return
        print(f"  {t('Will execute:')} {shlex.join(commande)}")
        try:
            subprocess.run(commande)
        except OSError as e:
            print(f"  ⚠ {affichable(e)}")
        except KeyboardInterrupt:
            print()

    def _system_io_lancer_root(self, nom, commande, dans_nix):
        """`commande` par sudo après un oui : `sudo -v` demande d'abord le
        mot de passe, puis `sudo -n --` lance l'outil sans plus rien
        demander, ou, dans un nix-shell, la commande y porte déjà son sudo
        -n. Pendant l'outil, le Ctrl-C lui revient (_sans_signal).

        Une interface interactive en root fait exception à la règle qui
        n'en lance aucune : iotop n'a pas d'autre mode. La question le dit,
        et le chemin lancé a passé system_io.refus_racine."""
        if not dans_nix:
            commande = ["sudo", "-n", "--"] + commande
        print(f"  {t('Will execute:')} sudo -v ; {shlex.join(commande)}")
        if not system_plan_menu.oui(
            self,
            t(
                "{name} needs root: run this interactive interface as root through sudo? sudo asks its password in the terminal. (y/N): "
            ).format(name=nom),
        ):
            return
        try:
            if subprocess.run(["sudo", "-v"]).returncode:
                print(f"  ⚠ {t('sudo failed: nothing was run.')}")
                return
        except OSError as e:
            print(f"  ⚠ {affichable(e)}")
            return
        except KeyboardInterrupt:
            print()
            return
        precedent = signal.signal(signal.SIGINT, _sans_signal)
        try:
            subprocess.run(commande)
        except OSError as e:
            print(f"  ⚠ {affichable(e)}")
        finally:
            # None : un gestionnaire posé hors de Python, qui ne se remet
            # pas ; celui de Python rend alors Ctrl-C aux questions.
            signal.signal(signal.SIGINT, precedent or signal.default_int_handler)
