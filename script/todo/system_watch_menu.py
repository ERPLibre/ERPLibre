#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu Système › Surveillance en arrière-plan : l'état du service systemd
utilisateur de la surveillance, son installation ou sa régénération, ses
réglages, une passe à blanc lancée tout de suite, et sa désinstallation.

L'état et les plans viennent de system_watch_service, la copie figée de
system_watch_copie, sans phrase : ce fichier traduit leurs codes par
RAISONS_WATCH et ALERTES_WATCH et passe les plans à
system_plan_menu.appliquer, qui montre les fichiers et les commandes avant
le oui. Les réglages s'écrivent par system_watch_service.ecrire_reglages
après un oui ; la passe à blanc se lance après un oui, sa sortie affichée.

Une saisie invalide, EOF ou Ctrl-C à une question ramène au sous-menu sans
rien écrire ni lancer.

Mixin de la classe TODO : ses méthodes vivent sur la même instance que
celles des autres fichiers, elles s'appellent donc par « self. ».
"""

import datetime
import json
import os
import re
import shlex
import subprocess
import tempfile

import click

from script.todo import (
    system_plan_menu,
    system_watch,
    system_watch_copie,
    system_watch_service,
    todo_i18n,
)
from script.todo.system_menu import affichable, entier
from script.todo.todo_i18n import t

# Les refus des plans d'installation -> leur clé de traduction.
RAISONS_WATCH = {
    "no-python": "No system Python 3.8 or newer outside $HOME, a venv or a version manager: the watch cannot be installed.",
    "no-user-systemd": "No systemd user manager answers here (WSL, container, no user session): the watch cannot run.",
    "bad-path": "A path holds a control character, which a systemd unit cannot carry: the watch is not installed.",
}

# Les mises en garde des plans d'installation -> leur clé de traduction.
ALERTES_WATCH = {
    "no-linger": "Linger is off: the timer runs only while a session of this account is open.",
    "replace": "The installed service is replaced. Old ExecStart: {ancien} · New ExecStart: {nouveau}",
}

# Les vérifications que les réglages activent, dans l'ordre affiché : la
# clé des réglages, puis la clé de traduction de son nom.
VERIFICATIONS = (
    ("fd", "Watch check: open file descriptors"),
    ("crash", "Watch check: crashes"),
    ("oom", "Watch check: out of memory"),
    ("io", "Watch check: IO pressure"),
)

# Les paliers de descripteurs : NB_PALIERS entiers strictement croissants,
# chacun de PALIER_MIN à PALIER_MAX.
NB_PALIERS = 3
PALIER_MIN = 50
PALIER_MAX = 99
SEUIL_IO_MAX = 100

# La passe à blanc de « Tester maintenant » a le temps d'un passage du
# service (TimeoutStartSec).
DELAI_TEST = system_watch_service.DELAI_PASSAGE_S

# Ce qui sépare les nombres d'une saisie : blancs ou virgules.
_RE_SEPARATEURS = re.compile(r"[\s,]+")


def version_erplibre(racine=system_watch_copie.RACINE):
    """La version d'ERPLibre, lue dans le package.json du checkout
    `racine` ; « ? » si le fichier manque ou ne la porte pas."""
    try:
        with open(os.path.join(racine, "package.json"), encoding="utf-8") as fh:
            version = json.load(fh).get("version")
    except (OSError, ValueError, AttributeError):
        return "?"
    return version if isinstance(version, str) and version else "?"


def lire_paliers(texte):
    """Les paliers d'une saisie « 80 90 95 » (blancs ou virgules) : une
    liste de NB_PALIERS entiers strictement croissants, chacun de
    PALIER_MIN à PALIER_MAX. None pour toute autre saisie."""
    morceaux = [m for m in _RE_SEPARATEURS.split(texte.strip()) if m]
    if len(morceaux) != NB_PALIERS:
        return None
    paliers = [entier(m) for m in morceaux]
    if any(p is None or not PALIER_MIN <= p <= PALIER_MAX for p in paliers):
        return None
    if any(a >= b for a, b in zip(paliers, paliers[1:])):
        return None
    return paliers


def _date(temps_us):
    """Un horodatage du journal (µs) en date locale, « ? » s'il manque."""
    if temps_us is None:
        return "?"
    try:
        return datetime.datetime.fromtimestamp(temps_us / 1e6).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
    except (OverflowError, OSError, ValueError):
        return "?"


def _lignes_installation(etat):
    """L'installation (system_watch_service.installe), complète ou non, et
    le minuteur, puis le dernier passage s'il y a une unité : sa fin, son
    code, son résultat et sa durée, à comparer au TimeoutStartSec du
    service."""
    if not system_watch_service.installe(etat):
        return [f"  {t('Not installed.')}"]
    if not (etat["service_present"] and etat["timer_present"]):
        lignes = [f"  ⚠ {t('Partly installed: regenerate or uninstall it.')}"]
    elif etat["actif"]:
        lignes = [f"  ✓ {t('Installed, and its timer is active.')}"]
    else:
        lignes = [f"  ⚠ {t('Installed, but its timer is not active.')}"]
    dernier = etat["dernier"]
    if dernier is None:
        lignes.append(f"  {t('Last pass: systemctl does not answer.')}")
    elif not dernier.get("fin"):
        lignes.append(f"  {t('Last pass: none yet.')}")
    else:
        champs = {
            cle: affichable("?" if dernier.get(cle) is None else dernier[cle])
            for cle in ("fin", "code", "resultat")
        }
        duree = dernier.get("duree_s")
        champs["duree"] = "?" if duree is None else f"{duree:.1f}"
        lignes.append(
            "  "
            + t(
                "Last pass: {fin}, exit code {code} ({resultat}), lasted {duree} s."
            ).format(**champs)
        )
    return lignes


def _lignes_copie(etat, candidat):
    """La copie figée (absente, périmée selon system_watch_service.perimee,
    ou à jour), puis l'interpréteur : celui de l'unité installée, sinon
    `candidat`, celui qu'une installation prendrait."""
    if not etat["copie_presente"]:
        lignes = [f"  {t('Copy: absent.')}"]
    elif system_watch_service.perimee(etat):
        lignes = [
            "  ⚠ "
            + t(
                "Copy: out of date (code or language changed), Install or regenerate updates it."
            )
        ]
    else:
        lignes = [f"  ✓ {t('Copy: up to date.')}"]
    if etat["service_present"]:
        python = affichable(etat["python"] or "?")
        if etat["python_present"]:
            lignes.append("  " + t("Interpreter: {python}").format(python=python))
        else:
            lignes.append(
                "  ⚠ " + t("Interpreter missing: {python}").format(python=python)
            )
    elif candidat:
        lignes.append(
            "  "
            + t("Interpreter an install would use: {python}").format(
                python=affichable(candidat)
            )
        )
    else:
        lignes.append(f"  ⚠ {t(RAISONS_WATCH['no-python'])}")
    return lignes


def lignes_etat(etat, candidat=None):
    """L'état de la surveillance en lignes, d'après
    system_watch_service.etat : l'absence de systemd utilisateur, puis
    l'installation, le dernier passage, la copie, l'interpréteur (installé,
    sinon `candidat`), le linger, NixOS, les dernières lignes de la
    surveillance dans le journal, rendues affichables, et les commandes
    équivalentes."""
    lignes = []
    if not etat["systemd_utilisateur"]:
        lignes.append(f"  ⚠ {t(RAISONS_WATCH['no-user-systemd'])}")
    lignes += _lignes_installation(etat)
    lignes += _lignes_copie(etat, candidat)
    if etat["linger"]:
        lignes.append(f"  {t('Linger is on: the timer runs without an open session.')}")
    else:
        lignes.append(f"  ⚠ {t(ALERTES_WATCH['no-linger'])}")
    if etat["nix"]:
        lignes.append(
            "  "
            + t(
                "NixOS: the units are declared in configuration.nix; Install or regenerate writes the copy, then shows the snippet."
            )
        )
    if etat["alertes"]:
        lignes.append(
            "  "
            + t("Last {n} lines of the watch in the journal:").format(
                n=len(etat["alertes"])
            )
        )
        for alerte in etat["alertes"]:
            lignes.append(
                f"    {_date(alerte['temps_us'])} {affichable(alerte['message'])}"
            )
    else:
        lignes.append(f"  {t('No line of the watch in the journal.')}")
    lignes.append(
        f"  {t('Equivalent:')} systemctl --user status"
        f" {system_watch_service.TIMER} ; journalctl --user -t"
        f" {system_watch.IDENT} -n {system_watch_service.NB_ALERTES}"
    )
    return lignes


def lignes_reglages(reglages):
    """Les réglages en lignes : chaque vérification, active ou non, les
    paliers, le seuil IO et l'adresse des courriels."""
    lignes = []
    for i, (cle, nom) in enumerate(VERIFICATIONS, 1):
        coche = "✓" if reglages[cle] else "✗"
        lignes.append(f"  [{i}] {coche} {t(nom)}")
    lignes.append(
        "  "
        + t("Tiers of open file descriptors: {paliers} %").format(
            paliers=" ".join(str(p) for p in reglages["paliers"])
        )
    )
    lignes.append(
        "  "
        + t("IO threshold: {seuil:g} % of the time fully stalled").format(
            seuil=reglages["seuil_io"]
        )
    )
    lignes.append(
        "  "
        + t("Mail address for alerts: {adresse}").format(
            adresse=affichable(reglages["courriel"]) or t("none")
        )
    )
    return lignes


def _langue():
    """La langue de TODO, celle de la copie : fr ou en."""
    langue = todo_i18n.get_lang()
    return langue if langue in ("fr", "en") else "en"


class SystemWatchMenuMixin:
    def _system_watch(self):
        """Le sous-menu de la surveillance en arrière-plan."""
        choices = [
            {"prompt_description": t("Watch state")},
            {"prompt_description": t("Install or regenerate")},
            {"prompt_description": t("Watch settings")},
            {"prompt_description": t("Test now")},
            {"prompt_description": t("Uninstall the watch")},
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._system_watch_etat()
            elif status == "2":
                self._system_watch_installer()
            elif status == "3":
                self._system_watch_regler()
            elif status == "4":
                self._system_watch_tester()
            elif status == "5":
                self._system_watch_desinstaller()
            else:
                print(t("Command not found !"))

    def _system_watch_etat(self):
        """L'état lu par system_watch_service.etat ; sans unité installée,
        choisir_python dit quel interpréteur une installation prendrait."""
        etat = system_watch_service.etat()
        candidat = (
            None if etat["service_present"] else system_watch_service.choisir_python()
        )
        print("\n".join(lignes_etat(etat, candidat)))
        print()

    def _system_watch_installer(self):
        """Génère la copie dans la langue de TODO, puis passe à appliquer
        le plan de régénération si l'unité minuteur existe (son activation
        appartient alors à l'utilisateur et reste telle quelle), sinon
        celui d'installation, qui l'active ; ses fichiers vont dans un
        dossier temporaire privé, et
        sa première commande est une passe à blanc de la copie, dont
        l'échec arrête tout avant l'écriture des unités. Rend vrai si le
        plan a tourné jusqu'au bout. Le Bilan de santé et l'ouverture de
        TODO régénèrent par elle.

        Sur NixOS, le plan n'écrit que la copie ; une fois qu'il a tourné
        jusqu'au bout, l'extrait des unités à déclarer s'affiche."""
        etat = system_watch_service.etat()
        python = system_watch_service.choisir_python()
        texte = system_watch_copie.generer(version_erplibre(), _langue())
        if etat["timer_present"]:
            planifier = system_watch_service.plan_regenerer
        else:
            planifier = system_watch_service.plan_installer
        with tempfile.TemporaryDirectory(prefix="erplibre_watch_") as dossier:
            res = planifier(etat, python, texte, dossier)
            fait = system_plan_menu.appliquer(self, res, RAISONS_WATCH, ALERTES_WATCH)
        extrait = res["details"].get("extrait_nix")
        if fait and extrait:
            system_plan_menu.afficher_nix(extrait)
        return fait

    def _system_watch_verifications(self, reglages):
        """Les numéros des vérifications à basculer ; rend les réglages
        changés, ou None sur une saisie invalide, EOF ou Ctrl-C."""
        try:
            reponse = input(
                t(
                    "Numbers of the checks to switch on or off (e.g. 1 3), Enter for none: "
                )
            ).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        nouveaux = dict(reglages)
        for morceau in _RE_SEPARATEURS.split(reponse):
            if not morceau:
                continue
            numero = entier(morceau)
            if numero is None or not 1 <= numero <= len(VERIFICATIONS):
                print(f"  ⚠ {t('Not a valid choice:')} {affichable(morceau)}")
                return None
            cle = VERIFICATIONS[numero - 1][0]
            nouveaux[cle] = not reglages[cle]
        return nouveaux

    def _system_watch_paliers(self, actuels):
        """Les paliers saisis, `actuels` sur Entrée ; None sur une saisie
        invalide, EOF ou Ctrl-C."""
        try:
            reponse = input(
                t(
                    "Tiers: {n} increasing whole numbers from {min} to {max} (e.g. 80 90 95), Enter keeps {paliers}: "
                ).format(
                    n=NB_PALIERS,
                    min=PALIER_MIN,
                    max=PALIER_MAX,
                    paliers=" ".join(str(p) for p in actuels),
                )
            ).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if not reponse:
            return list(actuels)
        paliers = lire_paliers(reponse)
        if paliers is None:
            print(f"  ⚠ {t('Not a valid choice:')} {affichable(reponse)}")
        return paliers

    def _system_watch_courriel(self, actuel):
        """L'adresse des courriels saisie : `actuel` sur Entrée, "" sur
        « - » ; None sur une adresse invalide, EOF ou Ctrl-C."""
        try:
            reponse = input(
                t(
                    "Mail address for alerts, Enter keeps {adresse}, - for none: "
                ).format(adresse=affichable(actuel) or t("none"))
            ).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if not reponse:
            return actuel
        if reponse == "-":
            return ""
        if not system_watch.courriel_valide(reponse):
            print(f"  ⚠ {t('Not a valid mail address:')} {affichable(reponse)}")
            return None
        return reponse

    def _system_watch_regler(self):
        """Les réglages actuels, puis une question par réglage (les
        vérifications à basculer, les paliers, le seuil IO de 1 à
        SEUIL_IO_MAX %, l'adresse des courriels), Entrée gardant la valeur
        actuelle. Les nouveaux réglages s'affichent et ne s'écrivent, par
        ecrire_reglages, qu'après un oui ; rien ne s'écrit s'ils ne
        changent pas."""
        chemin = system_watch_service.chemins()["reglages"]
        actuels = system_watch.charger_reglages(chemin)
        print("\n".join(lignes_reglages(actuels)))
        nouveaux = self._system_watch_verifications(actuels)
        if nouveaux is None:
            return
        paliers = self._system_watch_paliers(actuels["paliers"])
        if paliers is None:
            return
        nouveaux["paliers"] = paliers
        seuil = system_plan_menu.numero(
            self,
            t("IO threshold in % (1 to {max}), Enter keeps {value:g}: ").format(
                max=SEUIL_IO_MAX, value=actuels["seuil_io"]
            ),
            SEUIL_IO_MAX,
            defaut=actuels["seuil_io"],
        )
        if seuil is None:
            return
        nouveaux["seuil_io"] = float(seuil)
        courriel = self._system_watch_courriel(actuels["courriel"])
        if courriel is None:
            return
        nouveaux["courriel"] = courriel
        if nouveaux == actuels:
            print(f"  {t('Nothing to do.')}")
            return
        print(f"  {t('New settings:')}")
        print("\n".join(lignes_reglages(nouveaux)))
        if not system_plan_menu.oui(
            self,
            t("Write these settings to {path}? (y/N): ").format(path=chemin),
        ):
            print(f"  {t('Nothing changed.')}")
            return
        try:
            system_watch_service.ecrire_reglages(chemin, nouveaux)
        except OSError as e:
            print(f"  ⚠ {affichable(e)}")
            return
        print(f"  ✓ {t('Settings saved: the next pass reads them.')}")

    def _system_watch_tester(self):
        """Une passe à blanc (--once --verbose --dry-run : ni état ni
        notification) de la copie installée, ou, sans elle, d'une copie
        générée dans un dossier temporaire. L'interpréteur est celui de
        l'unité s'il existe encore, sinon celui de choisir_python. La
        commande s'affiche avant la question ; après un oui, elle tourne au
        plus DELAI_TEST s, puis sa sortie s'affiche, rendue affichable,
        avec son code."""
        etat = system_watch_service.etat()
        python = etat["python"] if etat["python_present"] else None
        if python is None:
            python = system_watch_service.choisir_python()
        if python is None:
            print(f"  ⚠ {t(RAISONS_WATCH['no-python'])}")
            return
        if etat["copie_presente"]:
            self._system_watch_passe(python, etat["chemins"]["copie"])
            return
        texte = system_watch_copie.generer(version_erplibre(), _langue())
        with tempfile.TemporaryDirectory(prefix="erplibre_watch_") as dossier:
            copie = os.path.join(dossier, system_watch_service.COPIE)
            with open(copie, "w", encoding="utf-8") as fh:
                fh.write(texte)
            self._system_watch_passe(python, copie)

    def _system_watch_passe(self, python, copie):
        """Affiche la commande de la passe à blanc de `copie` par `python`,
        puis la lance après un oui et affiche sa sortie."""
        argv = [python, "-I", copie, "--once", "--verbose", "--dry-run"]
        print(f"  {t('Will execute:')} {shlex.join(argv)}")
        if not system_plan_menu.oui(self, t("Run this dry pass now? (y/N): ")):
            return
        try:
            r = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                errors="replace",
                stdin=subprocess.DEVNULL,
                timeout=DELAI_TEST,
            )
        except subprocess.TimeoutExpired:
            print(
                "  ⚠ " + t("The pass did not finish within {s} s.").format(s=DELAI_TEST)
            )
            return
        except OSError as e:
            print(f"  ⚠ {affichable(e)}")
            return
        except KeyboardInterrupt:
            print()
            return
        for ligne in ((r.stdout or "") + (r.stderr or "")).splitlines():
            print(f"    {affichable(ligne)}")
        marque = "✓" if r.returncode == 0 else "⚠"
        print(f"  {marque} {t('Exit code: {code}').format(code=r.returncode)}")

    def _system_watch_desinstaller(self):
        """Demande si l'état et les réglages s'effacent aussi (non par
        défaut), puis passe le plan de désinstallation à appliquer. Sans
        unité ni copie, il le dit et ne demande rien."""
        etat = system_watch_service.etat()
        if not (
            etat["service_present"] or etat["timer_present"] or etat["copie_presente"]
        ):
            print(f"  {t('The watch is not installed.')}")
            return
        effacer = system_plan_menu.oui(
            self,
            t("Also erase the state and the settings of the watch? (y/N): "),
            abandon=None,
        )
        if effacer is None:
            return
        res = system_watch_service.plan_desinstaller(etat, effacer)
        system_plan_menu.appliquer(self, res, RAISONS_WATCH, ALERTES_WATCH)
