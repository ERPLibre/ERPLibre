#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'aide-mémoire : une table pure, et sa couverture des commandes que les
menus Descripteurs, Entrées/sorties, Plantages, Journaux et Surveillance
affichent."""

import os
import re
import shlex
import sys
import unittest

sys.argv = ["todo.py"]
from script.todo import (  # noqa: E402
    system_aide,  # noqa: E402
    system_crash,
    system_io,
    system_journal,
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
# Ce que les menus lancent en interne et qu'aucun outil n'affiche.
INTERNES = {"sudo", "python3", "rm"}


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


if __name__ == "__main__":
    unittest.main()
