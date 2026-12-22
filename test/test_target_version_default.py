#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""« Vers quelle version migrer ? » : Entrée vise la plus haute atteinte.

C'est le choix qu'on fait presque toujours — migrer, c'est aller au bout — et
il fallait le taper. `click.prompt` reçoit donc un défaut : il affiche
« [6] » et rend « 6 » sur Entrée, si bien que la réponse suit le chemin
normal, sans second comportement à tenir d'accord avec le premier.

Deux pièges, tous deux vérifiés ici :

- SANS `default`, click redemande en silence sur une ligne vide. Une valeur
  par défaut ajoutée sans lui n'aurait jamais été atteinte, et rien ne
  l'aurait signalé.
- « 6 » est le rang de 18.0 AUJOURD'HUI. Une version de plus au catalogue le
  déplace ; écrit en dur, il ferait choisir 18.0 quand l'écran propose 19.0.

La plus haute s'entend de saut en saut : `default_target_index` s'arrête au
premier palier sans OpenUpgrade (voir test_migration_openupgrade).
"""

import ast
import inspect
import os
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from script.todo.todo_upgrade import (  # noqa: E402
    TodoUpgrade,
    default_target_index,
)


def prompt_call(source):
    """Le voisinage de l'invite de version, où se joue le défaut.

    Ce n'est plus click.prompt : lui ne sait pas rendre la main après un
    délai, et le mode auto se serait arrêté à la première question.
    """
    start = source.index("Which version do you want to upgrade to?")
    return source[start : start + 1400]


class TestTheSource(unittest.TestCase):
    """Le choix se joue dans une boucle interactive de mille lignes.

    On vérifie donc les décisions là où elles s'écrivent : que click reçoive
    un défaut, qu'il soit calculé, et que la question dise la version.
    """

    def source(self):
        return inspect.getsource(TodoUpgrade.execute_odoo_upgrade)

    def test_the_prompt_receives_a_default(self):
        window = prompt_call(self.source())
        self.assertIn("default=", window)
        self.assertIn("default_index", window)

    def test_it_goes_through_the_auto_aware_reader(self):
        # `self.ask` porte le mode auto ; click.prompt bloquerait pour
        # toujours sur une invite que personne ne vient servir.
        window = prompt_call(self.source())
        self.assertIn("self.ask(", window)
        self.assertNotIn("click.prompt(", window)

    def test_the_default_is_not_written_by_hand(self):
        window = prompt_call(self.source())
        self.assertNotIn('default="6"', window)
        self.assertNotIn("default=6", window)

    def test_the_rank_is_computed_by_the_function(self):
        # Le rang se calcule sur la liste affichée, par la fonction que
        # TestTheRankItself rejoue : pas de second calcul à tenir d'accord.
        source = self.source()
        self.assertIn("default_target_index(", source)
        self.assertIn('v.get("prompt_description")', source)

    def test_an_empty_catalogue_shows_no_default(self):
        # Afficher « [] » se lirait comme un choix possible : la marque
        # n'est posée que s'il y a vraiment un défaut.
        self.assertIn(
            'marque = f" [{default_index}]" if default_index else ""',
            prompt_call(self.source()),
        )

    def test_the_question_announces_the_version_not_the_rank(self):
        # click montre « [6] » ; seul le texte dit que c'est 18.0.
        source = self.source()
        self.assertIn("Enter =", source)
        self.assertIn("default_version", source)

    def test_an_empty_answer_still_takes_the_default(self):
        # click rendait « 6 » lui-même ; `self.ask` ne le fait qu'en mode
        # AUTO. Hors mode auto, Entrée rend une chaîne vide, et sans ce cas
        # le défaut ne servirait que la moitié du temps.
        window = prompt_call(self.source())
        self.assertIn("if not str(status).strip()", window)


class TestTheRankItself(unittest.TestCase):
    """Le calcul du défaut, rejoué sur des catalogues réels."""

    def rank(self, lst_version):
        """Le rang affiché de la plus haute version, chaque saut couvert.

        Le point de départ est la plus basse moins un : la liste affichée
        commence au palier suivant celui de la base.
        """
        if not lst_version:
            return default_target_index(lst_version, "0.0")
        depart = min(int(float(v)) for v in lst_version) - 1
        tous = set(int(float(v)) for v in lst_version)
        return default_target_index(
            lst_version, f"{depart}.0", lambda v: v in tous
        )

    def test_the_case_reported(self):
        # Base en 12.0 : la liste proposée va de 13.0 à 18.0, donc [6].
        self.assertEqual(self.rank(["13.0", "14.0", "15.0", "16.0", "17.0", "18.0"]), 6)

    def test_it_follows_a_new_version(self):
        # LE point : le jour où 19.0 entre au catalogue, le défaut devient
        # [7] sans que personne ne touche au code.
        self.assertEqual(
            self.rank(["13.0", "14.0", "15.0", "16.0", "17.0", "18.0", "19.0"]),
            7,
        )

    def test_the_erplibre_default_caps_it(self):
        # 19.0 au catalogue, 18.0 par défaut d'ERPLibre : une base en 12.0
        # vise 18.0 ([6]), 19.0 reste au choix.
        lst = ["13.0", "14.0", "15.0", "16.0", "17.0", "18.0", "19.0"]
        self.assertEqual(
            default_target_index(lst, "12.0", lambda v: True, plafond=18), 6
        )

    def test_a_database_at_the_default_goes_beyond(self):
        self.assertEqual(
            default_target_index(["19.0"], "18.0", lambda v: True, plafond=18),
            1,
        )

    def test_the_default_comes_from_the_version_catalogue(self):
        from script.todo.todo_upgrade import erplibre_default_version

        chemin = os.path.join(
            os.path.dirname(__file__),
            "..",
            "conf",
            "supported_version_erplibre.json",
        )
        self.assertIsInstance(erplibre_default_version(chemin), int)
        self.assertIsNone(erplibre_default_version("/nulle/part.json"))

    def test_an_unsorted_list_points_at_the_highest(self):
        self.assertEqual(self.rank(["18.0", "16.0", "17.0"]), 1)

    def test_versions_compare_as_numbers(self):
        # « 9.0 » se trie après « 10.0 » en chaînes : la comparaison
        # numérique est ce qui évite de proposer une version antérieure.
        self.assertEqual(self.rank(["9.0", "10.0"]), 2)

    def test_a_single_choice(self):
        self.assertEqual(self.rank(["18.0"]), 1)

    def test_no_choice_at_all_has_no_rank(self):
        # Une base déjà à la version maximale : pas de défaut plutôt qu'une
        # erreur là où il n'y a rien à faire.
        self.assertIsNone(self.rank([]))


class TestClickReallyReturnsIt(unittest.TestCase):
    """Ce que click fait vraiment, mesuré et non supposé."""

    def answer(self, typed, default):
        import io
        import sys

        import click

        original = sys.stdin
        sys.stdin = io.StringIO(typed)
        try:
            return click.prompt(
                "", default=default, show_default=True, prompt_suffix=""
            )
        finally:
            sys.stdin = original

    def test_enter_returns_the_default(self):
        self.assertEqual(self.answer("\n", "6"), "6")

    def test_a_typed_value_wins(self):
        self.assertEqual(self.answer("2\n", "6"), "2")

    def test_without_a_default_enter_is_swallowed(self):
        # La raison d'être du `default` : ici click redemande, et c'est la
        # SECONDE ligne qui revient. Entrée n'aurait rien déclenché.
        import io
        import sys

        import click

        original = sys.stdin
        sys.stdin = io.StringIO("\n2\n")
        try:
            self.assertEqual(click.prompt("", prompt_suffix=""), "2")
        finally:
            sys.stdin = original


class TestTheModuleStillParses(unittest.TestCase):
    def test_it_parses(self):
        path = os.path.join(REPO, "script", "todo", "todo_upgrade.py")
        with open(path) as handle:
            ast.parse(handle.read())


if __name__ == "__main__":
    unittest.main()
