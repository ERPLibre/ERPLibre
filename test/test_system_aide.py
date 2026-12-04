#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'aide-mémoire : une table pure, et sa couverture des commandes que les
menus Descripteurs, Entrées/sorties, Plantages, Journaux et Surveillance
affichent, sur leurs lignes « Equivalent: » comme dans les commandes et les
retours de leurs plans. Les plans se construisent sur une arborescence
fabriquée dans un dossier temporaire : rien ne se lance."""

import os
import re
import shlex
import sys
import tempfile
import unittest

sys.argv = ["todo.py"]
from script.todo import (  # noqa: E402
    system_aide,  # noqa: E402
    system_crash,
    system_fd,
    system_io,
    system_journal,
    system_watch_service,
    todo_i18n,  # noqa: E402
)

DOSSIER = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "script", "todo"
)
MENUS = (
    "system_fd_menu.py",
    "system_io_menu.py",
    "system_crash_menu.py",
    "system_journal_menu.py",
    "system_watch_menu.py",
)
# Ce que la table ne cite pas : sudo, qui précède une commande citée,
# l'interpréteur des programmes et de la passe à blanc, et les commandes de
# fichiers génériques par lesquelles les plans écrivent et défont.
INTERNES = {"sudo", "python3", "rm", "install", "cp", "mv", "mkdir"}


def executables_de_la_table():
    noms = set()
    for lignes in system_aide.THEMES.values():
        for commande, _cle in lignes:
            for morceau in re.split(r"[;|]", commande):
                mots = shlex.split(morceau)
                if mots[0] == "sudo":
                    mots = mots[1:]
                noms.add(mots[0])
    return noms


def executables_des_menus():
    """Les exécutables cités par les menus : les argv des modules de
    lecture, les outils proposés, et le texte des lignes « Équivalent : »
    relues dans le source des menus."""
    noms = {"prlimit", "systemctl"}
    entree = {"time": 1_700_000_000_000_000, "pid": 42}
    noms.add(system_crash.argv_info(entree)[0])
    noms.add(system_crash.argv_debug(entree)[0])
    noms.add(system_crash.argv_descripteurs(entree)[0])
    noms.add(system_journal.argv_lisible({"portee": "system"})[0])
    noms.update(nom for nom, _args in system_io.OUTILS)
    for fichier in MENUS:
        with open(os.path.join(DOSSIER, fichier), encoding="utf-8") as fh:
            lignes = fh.read().splitlines()
        for i, ligne in enumerate(lignes):
            if "Equivalent:')}" not in ligne:
                continue
            texte = ligne.split("Equivalent:')}", 1)[1].strip()
            if i + 1 < len(lignes) and not texte.endswith(('")', '"')):
                texte += " " + lignes[i + 1].strip()
            for morceau in re.split(r"[;|]", texte):
                mot = morceau.strip().strip("\"'f").split(" ")[0]
                if re.fullmatch(r"[a-z][a-z0-9-]*", mot):
                    noms.add(mot)
    return noms - INTERNES


def _premier(argv):
    """L'exécutable d'un argv de plan : le mot après sudo (et ses options
    « -n -- »), réduit à son nom de base."""
    mots = list(argv)
    if mots and mots[0] == "sudo":
        mots = [m for m in mots[1:] if m not in ("-n", "--")]
    return os.path.basename(mots[0])


def _ecrire(chemin, texte):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "w", encoding="utf-8") as fh:
        fh.write(texte)


def plans_des_menus(racine):
    """Les plans que les menus [10] à [14] montrent sur leurs lignes « Will
    execute: », construits sur une arborescence fabriquée sous `racine` :
    chaque variante qui ajoute une commande (hard élevée par sudo, service
    D-Bus, journal volatil ou sans dossier, drop-in déjà présent)."""
    home = os.path.join(racine, "home")
    apps = os.path.join(racine, "usr/share/applications")
    _ecrire(
        os.path.join(apps, "org.exemple.Bus.desktop"),
        "[Desktop Entry]\nName=Bus\nExec=bus\nDBusActivatable=true\n",
    )
    _ecrire(
        os.path.join(racine, "usr/share/dbus-1/services/org.exemple.Bus.service"),
        "[D-BUS Service]\nName=org.exemple.Bus\nExec=/usr/bin/bus\n",
    )
    _ecrire(
        os.path.join(apps, "appli.desktop"),
        "[Desktop Entry]\nName=A\nExec=a\n",
    )
    cible = {
        "pid": 4242,
        "nom": "appli",
        "uid": os.getuid(),
        "ppid": 100,
        "starttime": 500,
        "ouverts": 10,
        "soft": 1024,
        "hard": 4096,
    }
    session = {
        "lecture_ok": True,
        "soft": 1024,
        "hard": 524288,
        "manager_hard": 524288,
        "setters": [],
        "sessions": 1,
        "linger": False,
        "nix": False,
        "racine": racine,
        "home": home,
    }
    _ecrire(system_fd_dropin(racine), "[Manager]\n")
    journal = {"racine": racine, "nix": False, "libre": 10**12}
    watch = {
        "chemins": system_watch_service.chemins({"HOME": home}),
        "installe": True,
        "timer_present": True,
        "service_present": True,
        "exec_start": None,
        "linger": True,
        "systemd_utilisateur": True,
        "nix": False,
        "dernier": {"resultat": "exit-code"},
    }
    tmp = os.path.join(racine, "tmp")
    plans = [
        system_fd.plan_prlimit(cible, 8192, 8192, 1048576, os.getuid()),
        system_fd.resultat(plan=system_fd.plan_recharger()),
        system_fd.plan_session(session, 4096, 524288, tmp, "S1"),
        system_fd.plan_appli("org.exemple.Bus", 8192, racine, home, tmp, "S1"),
        system_fd.plan_appli("appli", 8192, racine, home, tmp, "S1"),
        system_journal.plan_persistance(
            dict(journal, storage="volatile"), dossier_tmp=tmp, stamp="S1"
        ),
        system_journal.plan_persistance(
            dict(journal, storage="auto"), dossier_tmp=tmp, stamp="S1"
        ),
        system_journal.plan_annuler_persistance(dict(journal, racine=racine)),
        system_watch_service.plan_installer(watch, "/usr/bin/python3", "", tmp),
        system_watch_service.plan_regenerer(watch, "/usr/bin/python3", "", tmp),
        system_watch_service.plan_desinstaller(watch, effacer_etat=True),
    ]
    # La copie du service D-Bus, telle que son plan l'écrit : le retrait
    # a alors quelque chose à défaire.
    bus = plans[3]
    _ecrire(bus["details"]["path"], next(iter(bus["files"].values())))
    plans.append(system_fd.plan_retrait_appli("org.exemple.Bus", home))
    return plans


def system_fd_dropin(racine):
    return os.path.join(racine, system_fd.DROPIN_SESSION.lstrip("/"))


def executables_des_plans():
    """Les exécutables des commandes des plans de plans_des_menus et de
    leurs commandes de retour (details.revert), que l'utilisateur lit sur
    les lignes « Will execute: » ou « To undo it: »."""
    noms = set()
    with tempfile.TemporaryDirectory() as racine:
        for plan in plans_des_menus(racine):
            assert plan["ok"], plan
            commandes = plan["plan"] + plan["details"].get("revert", [])
            noms.update(_premier(c) for c in commandes)
    return noms - INTERNES


class TestLaTable(unittest.TestCase):
    def test_every_theme_has_commands(self):
        self.assertGreaterEqual(len(system_aide.THEMES), 5)
        for theme, lignes in system_aide.THEMES.items():
            self.assertTrue(lignes, theme)

    def test_every_key_exists_in_both_languages(self):
        cles = list(system_aide.THEMES)
        for lignes in system_aide.THEMES.values():
            cles += [cle for _commande, cle in lignes]
        for cle in cles:
            self.assertIn(cle, todo_i18n.TRANSLATIONS, cle)
            self.assertTrue(todo_i18n.TRANSLATIONS[cle]["fr"], cle)
            self.assertTrue(todo_i18n.TRANSLATIONS[cle]["en"], cle)

    def test_commands_parse_and_do_not_repeat(self):
        vues = set()
        for lignes in system_aide.THEMES.values():
            for commande, _cle in lignes:
                shlex.split(commande)
                self.assertNotIn(commande, vues)
                vues.add(commande)

    def test_the_menus_commands_are_all_in_the_table(self):
        manquants = executables_des_menus() - executables_de_la_table()
        self.assertEqual(manquants, set())

    def test_the_plans_commands_are_all_in_the_table(self):
        vus = executables_des_plans()
        # Les plans écrits ici portent bien prlimit, systemctl, busctl,
        # systemd-tmpfiles et journalctl : le parcours n'est pas vide.
        self.assertTrue(
            {"prlimit", "systemctl", "busctl", "systemd-tmpfiles"} <= vus, vus
        )
        manquants = vus - executables_de_la_table()
        self.assertEqual(manquants, set())


if __name__ == "__main__":
    unittest.main()
