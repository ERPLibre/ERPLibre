#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Aucune lecture clavier nue dans ce qu'une migration lance sans personne.

Une invite qui ne passe pas par `auto_ask` ignore le mode auto : elle
attend une frappe qui ne vient pas, et la migration s'arrête là sans rien
dire, invisible aussi pour la TUI du lot. L'épreuve lit l'arbre syntaxique
des fichiers de la chaîne et refuse tout `input()`, `click.prompt`,
`click.confirm` ou `getpass.getpass` qui n'est pas dans la liste blanche.

Chaque entrée de la liste blanche nomme la fonction qui porte l'appel et
la raison pour laquelle personne ne l'atteint sans être devant l'écran.
"""

import ast
import glob
import os
import re
import sys
import types
import unittest

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))

FICHIERS = (
    "script/todo/todo_upgrade.py",
    "script/todo/migration_status.py",
    "script/todo/migration_form.py",
    "script/git/worktree_checkout.py",
    "script/code/odoo_upgrade_code_with_dir_module.py",
    "script/code/git_commit_migration_addons_path.py",
    "script/database/*.py",
    "script/odoo/migration/*.py",
    "script/addons/*.py",
    "script/analyse/*.py",
)

# Le pilote de la migration : ce qu'il importe et les scripts Python qu'il
# lance s'ajoutent à la liste, sans qu'on ait à les y recopier.
PILOTE = "script/todo/todo_upgrade.py"

APPELS = {
    ("click", "prompt"),
    ("click", "confirm"),
    ("getpass", "getpass"),
}

# (fichier, fonction qualifiée) -> (nombre de lectures, raison). Le nombre
# borne la tolérance : une deuxième lecture ajoutée dans une fonction déjà
# admise fait échouer l'épreuve au lieu de passer sous son couvert.
AUTORISES = {
    # Atteint seulement après « s » (statistiques) puis « 3 » à l'écran
    # de reprise : quelqu'un vient de taper.
    ("script/todo/todo_upgrade.py", "TodoUpgrade.stats_cow"): (1, "menu"),
    # Atteint seulement après « b » à une invite : quelqu'un a demandé
    # de rembobiner.
    ("script/todo/todo_upgrade.py", "TodoUpgrade.rewind_to_chosen_step"): (
        1,
        "menu",
    ),
    # Migration de code d'un module, lancée à la main depuis le menu.
    ("script/todo/todo_upgrade.py", "TodoUpgrade.execute_module_upgrade"): (
        9,
        "menu",
    ),
    # `auto_ask` lui-même : la lecture que tout le reste emprunte.
    ("script/todo/auto_ask.py", "ask_how"): (1, "implémentation"),
    ("script/todo/auto_ask.py", "_ask_timed"): (1, "implémentation"),
    ("script/todo/auto_ask.py", "_ask_live"): (1, "implémentation"),
    # Un secret ne se devine pas ; demandé seulement quand la
    # configuration porte un mot de passe maître autre que celui d'usage.
    ("script/database/db_restore.py", "get_master_password"): (1, "secret"),
    # Replis quand `auto_ask` est introuvable.
    ("script/database/db_restore.py", "_input_or_default"): (1, "repli"),
    ("script/odoo/migration/check_stale_scss.py", "prompt"): (1, "repli"),
    ("script/odoo/migration/smoke_public_url.py", "prompt"): (1, "repli"),
    ("script/addons/theme_leftover.py", "prompt"): (1, "repli"),
    # Écran interactif de qualité, lancé à la main, jamais par la chaîne.
    ("script/analyse/check_migration_quality_tui.py", "ask_yes"): (
        1,
        "écran",
    ),
    ("script/analyse/check_migration_quality_tui.py", "run_in_terminal"): (
        1,
        "écran",
    ),
}


def _module_en_chemin(module):
    """`script.a.b` -> chemin relatif du fichier ou du paquet, ou None."""
    base = os.path.join(RACINE, *module.split("."))
    for chemin in (base + ".py", os.path.join(base, "__init__.py")):
        if os.path.isfile(chemin):
            return os.path.relpath(chemin, RACINE)
    return None


def dependances_du_pilote():
    """Les fichiers Python du dépôt que le pilote importe ou lance.

    Un niveau : les modules `script.*` importés (y compris les sous-modules
    nommés dans `from script.x import y`) et les chaînes `script/....py`
    qu'il passe à un sous-processus.
    """
    with open(os.path.join(RACINE, PILOTE), encoding="utf-8") as handle:
        arbre = ast.parse(handle.read(), PILOTE)
    trouves = set()
    for noeud in ast.walk(arbre):
        candidats = []
        if isinstance(noeud, ast.ImportFrom) and (
            noeud.module or ""
        ).startswith("script"):
            candidats.append(noeud.module)
            candidats.extend(f"{noeud.module}.{a.name}" for a in noeud.names)
        elif isinstance(noeud, ast.Import):
            candidats.extend(
                a.name for a in noeud.names if a.name.startswith("script.")
            )
        elif isinstance(noeud, ast.Constant) and isinstance(noeud.value, str):
            for brut in re.findall(r"script/[\w/]+\.py", noeud.value):
                if os.path.isfile(os.path.join(RACINE, brut)):
                    trouves.add(brut)
        for module in candidats:
            chemin = _module_en_chemin(module)
            if chemin:
                trouves.add(chemin)
    return trouves


def fichiers():
    lst = set()
    for motif in FICHIERS:
        lst.update(glob.glob(os.path.join(RACINE, motif)))
    lst.update(os.path.join(RACINE, f) for f in dependances_du_pilote())
    return sorted(lst)


def lectures_clavier(chemin):
    """[(ligne, fonction qualifiée, appel)] pour un fichier Python."""
    with open(chemin, encoding="utf-8") as handle:
        arbre = ast.parse(handle.read(), chemin)
    trouve = []

    def parcourir(noeud, pile):
        for enfant in ast.iter_child_nodes(noeud):
            sous = pile
            if isinstance(
                enfant, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            ):
                sous = pile + [enfant.name]
            if isinstance(enfant, ast.Call):
                fn = enfant.func
                nom = None
                if isinstance(fn, ast.Name) and fn.id in (
                    "input",
                    "raw_input",
                ):
                    nom = fn.id
                elif (
                    isinstance(fn, ast.Attribute)
                    and isinstance(fn.value, ast.Name)
                    and (fn.value.id, fn.attr) in APPELS
                ):
                    nom = f"{fn.value.id}.{fn.attr}"
                if nom:
                    trouve.append((enfant.lineno, ".".join(pile), nom))
            parcourir(enfant, sous)

    parcourir(arbre, [])
    return trouve


class TestNoBarePromptInTheMigrationChain(unittest.TestCase):
    def test_the_chain_is_found(self):
        # Un motif qui ne trouve plus rien rendrait l'épreuve muette.
        relatifs = {os.path.relpath(f, RACINE) for f in fichiers()}
        self.assertIn("script/database/db_restore.py", relatifs)
        self.assertIn("script/todo/todo_upgrade.py", relatifs)

    def test_the_driver_dependencies_are_followed(self):
        # Importés ou lancés par le pilote, hors des motifs ci-dessus.
        relatifs = {os.path.relpath(f, RACINE) for f in fichiers()}
        for attendu in (
            "script/git/git_tool.py",
            "script/git/git_repo_update_group.py",
            "script/execute/execute.py",
            "script/todo/migration_state.py",
            "script/todo/auto_ask.py",
        ):
            self.assertIn(attendu, relatifs)

    def test_every_keyboard_read_is_on_the_allowlist(self):
        hors_liste = []
        comptes = {}
        for chemin in fichiers():
            relatif = os.path.relpath(chemin, RACINE)
            for ligne, fonction, appel in lectures_clavier(chemin):
                cle = (relatif, fonction)
                if cle not in AUTORISES:
                    hors_liste.append(f"{relatif}:{ligne} {fonction} {appel}")
                comptes[cle] = comptes.get(cle, 0) + 1
        for cle, (permis, _raison) in AUTORISES.items():
            if comptes.get(cle, 0) > permis:
                hors_liste.append(
                    f"{cle[0]} {cle[1]}: {comptes[cle]} lectures, {permis}"
                    " admise(s)"
                )
        self.assertEqual(
            hors_liste,
            [],
            "invite hors `auto_ask` : le mode auto ne la verra pas",
        )

    def test_a_branch_without_remote_asks_through_auto_ask(self):
        # Atteint par l'étape de migration du code, sans personne.
        appels = lectures_clavier(os.path.join(RACINE, PILOTE))
        fonctions = [f for _l, f, _a in appels]
        self.assertNotIn(
            "TodoUpgrade.check_and_clone_source_to_target_migration_code",
            fonctions,
        )
        self.assertNotIn(
            "TodoUpgrade.get_local_branch_remote_actual_branch_git", fonctions
        )

    def test_the_restore_tidy_question_goes_through_auto_ask(self):
        appels = lectures_clavier(
            os.path.join(RACINE, "script/database/db_restore.py")
        )
        self.assertNotIn("offer_tidy", [f for _l, f, _a in appels])


class TestAskGitRemote(unittest.TestCase):
    """Le distant demandé quand une branche ne suit rien."""

    def setUp(self):
        sys.path.insert(0, RACINE)
        from script.todo.todo_upgrade import TodoUpgrade

        self.fn = TodoUpgrade.ask_git_remote

    def demande(self, reponse, with_branch):
        faux = types.SimpleNamespace(ask=lambda prompt, default="": reponse)
        return self.fn(faux, "addons/depot_essai", with_branch=with_branch)

    def test_a_remote_and_branch_are_split(self):
        self.assertEqual(self.demande("origin/18.0", True), ("origin", "18.0"))

    def test_a_bare_remote_is_accepted(self):
        self.assertEqual(self.demande("origin/", False), ("origin", ""))

    def test_the_empty_auto_answer_fails_loudly(self):
        # Le compte à rebours rend le défaut vide : l'étape échoue en
        # nommant le dépôt, au lieu d'attendre ou de casser sur un split.
        for with_branch in (True, False):
            with self.assertRaises(RuntimeError) as erreur:
                self.demande("", with_branch)
            self.assertIn("addons/depot_essai", str(erreur.exception))

    def test_a_malformed_answer_fails_loudly(self):
        with self.assertRaises(RuntimeError):
            self.demande("origin", True)


if __name__ == "__main__":
    unittest.main()
