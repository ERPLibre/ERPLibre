#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Retirer des checkouts de travail : plusieurs à la fois, une seule
confirmation, un refus n'arrête pas les autres."""

import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from script.todo import worktree_checkout_menu as menu  # noqa: E402

LISTE = [
    {
        "name": f"c{i}",
        "path": f"/wt/c{i}",
        "busy": False,
        "versions": [],
        "venv": "link",
    }
    for i in range(1, 6)
]


class Menu(menu.WorktreeCheckoutMenuMixin):
    pass


class TestRetirerPlusieurs(unittest.TestCase):
    def setUp(self):
        for cible, valeur in (
            ("list_worktrees", mock.Mock(return_value=LISTE)),
            ("remove", mock.Mock()),
        ):
            patcher = mock.patch.object(menu.wt, cible, valeur)
            setattr(self, cible, patcher.start())
            self.addCleanup(patcher.stop)
        sortie = mock.patch("builtins.print")
        sortie.start()
        self.addCleanup(sortie.stop)

    def retirer(self, *reponses):
        with mock.patch("builtins.input", side_effect=list(reponses)):
            return Menu()._wt_checkout_retirer()

    def retires(self):
        return [c.args[0] for c in self.remove.call_args_list]

    def test_plusieurs_numeros_une_confirmation(self):
        self.assertEqual(
            self.retirer("1 2 3 4 5", "y"), [c["path"] for c in LISTE]
        )
        self.assertEqual(self.retires(), [c["path"] for c in LISTE])

    def test_a_pour_tous(self):
        self.retirer("a", "o")
        self.assertEqual(len(self.retires()), 5)

    def test_virgules_et_plages(self):
        self.retirer("1,3-4", "y")
        self.assertEqual(self.retires(), ["/wt/c1", "/wt/c3", "/wt/c4"])

    def test_refus_ne_retire_rien(self):
        self.assertEqual(self.retirer("a", ""), [])
        self.remove.assert_not_called()

    def test_saisie_fautive_redemandee(self):
        self.retirer("1 9", "2", "y")
        self.assertEqual(self.retires(), ["/wt/c2"])

    def test_entree_annule(self):
        self.assertEqual(self.retirer(""), [])
        self.remove.assert_not_called()

    def test_un_checkout_verrouille_n_arrete_pas_les_autres(self):
        self.remove.side_effect = [None, menu.wt.Refused("occupé"), None]
        self.assertEqual(self.retirer("1-3", "y"), ["/wt/c1", "/wt/c3"])


if __name__ == "__main__":
    unittest.main()
