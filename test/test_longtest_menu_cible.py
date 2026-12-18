#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le menu des tests longs demande la cible : tout le lot, ou une seule.

Le test ERPLibre Home crée une VM par système. Le menu demande d'abord
lequel : [1], par défaut, garde le lot entier ; chaque autre choix passe
« --only <distro:version> ». Les systèmes offerts sont lus dans le script
lui-même, chargé à l'appel, et jamais recopiés. Rien ici ne touche l'hôte :
le lancement est retenu par un faux, et les questions sont simulées.
"""

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.argv = ["todo.py"]

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "long_test"))

import install_erplibre_home as sd  # noqa: E402

from script.todo import todo_i18n  # noqa: E402
from script.todo.longtest_menu import LongTestMenuMixin as L  # noqa: E402
from script.todo.todo import TODO  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

SCRIPT = "install_erplibre_home.py"


class FauxExecute:
    """Retient ce qu'on lui demande de lancer, sans rien lancer."""

    def __init__(self):
        self.commandes = []

    def exec_command_live(self, cmd, **_kw):
        self.commandes.append(cmd)


def nouveau_menu():
    """Un menu dont le lancement est retenu, et dont les scripts sont lus
    à la racine du dépôt quel que soit le répertoire courant."""
    todo = TODO.__new__(TODO)
    todo.execute = FauxExecute()
    todo.fill_help_info = lambda choix: ""
    todo._longtest_script = lambda nom: str(RACINE / "long_test" / nom)
    return todo


def jouer(todo, reponses, saisie=None, confirmer=True):
    """Le menu des tests longs, mené par `reponses` (click.prompt).

    `saisie` : les réponses à `input`, ou None pour exiger qu'aucune ne
    soit demandée. Rend (sortie, confirm), confirm étant le faux de
    click.confirm."""
    if saisie is None:
        entree = mock.patch(
            "builtins.input", side_effect=AssertionError("input inattendu")
        )
    else:
        entree = mock.patch("builtins.input", side_effect=list(saisie))
    sortie = io.StringIO()
    with (
        mock.patch(
            "script.todo.longtest_menu.click.prompt", side_effect=list(reponses)
        ),
        mock.patch(
            "script.todo.longtest_menu.click.confirm", return_value=confirmer
        ) as confirm,
        entree,
        contextlib.redirect_stdout(sortie),
    ):
        todo.prompt_execute_longtest()
    return sortie.getvalue(), confirm


def queue(commande):
    """Ce qui suit le nom du script dans la commande lancée."""
    return commande.split(SCRIPT, 1)[1].strip()


class LesSystemesOfferts(unittest.TestCase):
    def test_the_offered_targets_are_the_matrix(self):
        cibles = L._longtest_systemes_erplibre_home(sd)
        self.assertEqual(
            [a for a, _l in cibles],
            [f"--only {sd.cle(e)}" for e in sd.MATRICE],
        )
        refuses = {f"{e['distro']}:{e['version']}" for e in sd.NON_SUPPORTES}
        for args, _l in cibles:
            with self.subTest(args=args):
                self.assertNotIn(args.split()[-1], refuses)

    def test_every_offered_key_is_accepted_by_plan(self):
        for args, _l in L._longtest_systemes_erplibre_home(sd):
            cle = args.split()[-1]
            with self.subTest(cle=cle):
                retenus = sd.plan(cle)
                self.assertEqual([cle], [sd.cle(e) for e in retenus])

    def test_a_rolling_system_says_so(self):
        cibles = dict(L._longtest_systemes_erplibre_home(sd))
        for entree in sd.MATRICE:
            libelle = cibles[f"--only {sd.cle(entree)}"]
            with self.subTest(cle=sd.cle(entree)):
                self.assertIn(entree["gnome_attendu"], libelle)
                self.assertEqual(entree["roulante"], t("rolling") in libelle, libelle)

    def test_the_menu_reads_the_file_it_runs(self):
        """Le module chargé est le fichier que `_longtest_script` désigne,
        celui-là même que `_longtest_run` exécute."""
        todo = nouveau_menu()
        module = todo._longtest_module(SCRIPT)
        self.assertEqual(
            Path(module.__file__).resolve(), (RACINE / "long_test" / SCRIPT)
        )
        self.assertEqual(
            [module.cle(e) for e in module.MATRICE],
            [sd.cle(e) for e in sd.MATRICE],
        )

    def test_loading_leaves_sys_path_as_it_was(self):
        """Le script ajoute deux entrées à sys.path en se chargeant ; une
        question reposée ne doit pas les empiler dans le menu."""
        todo = nouveau_menu()
        avant = list(sys.path)
        todo._longtest_module(SCRIPT)
        todo._longtest_module(SCRIPT)
        self.assertEqual(sys.path, avant)

    def test_a_missing_script_loads_nothing(self):
        todo = nouveau_menu()
        todo._longtest_script = lambda nom: ""
        self.assertIsNone(todo._longtest_module(SCRIPT))


class LaQuestionDuSysteme(unittest.TestCase):
    def setUp(self):
        self.todo = nouveau_menu()
        self.premier = sd.cle(sd.MATRICE[0])

    def test_enter_keeps_the_whole_matrix(self):
        """Le défaut est le lot entier, comme avant la question : aucun
        « --only », aucun « --garder », et rien n'est demandé de plus."""
        _sortie, confirm = jouer(self.todo, ["10", "1", "11", "1", "0"])
        self.assertEqual(
            ["--dry-run", ""],
            [queue(c) for c in self.todo.execute.commandes],
        )
        self.assertEqual(
            t("Run the ERPLibre Home test on every system?"),
            confirm.call_args.args[0],
        )

    def test_one_system_passes_only(self):
        _sortie, confirm = jouer(self.todo, ["11", "2", "0"], saisie=["n"])
        self.assertEqual(
            [f"--only {self.premier}"],
            [queue(c) for c in self.todo.execute.commandes],
        )
        self.assertEqual(
            t("Run the ERPLibre Home test on this system?"),
            confirm.call_args.args[0],
        )

    def test_keep_is_offered_for_one_system_on_a_real_run(self):
        jouer(self.todo, ["11", "2", "0"], saisie=["y"])
        self.assertEqual(
            [f"--only {self.premier} --garder"],
            [queue(c) for c in self.todo.execute.commandes],
        )

    def test_the_plan_of_one_system_asks_nothing_more(self):
        """À blanc, rien n'est gardé : « --garder » n'est pas demandé, et
        le plan ne pose aucune confirmation."""
        _sortie, confirm = jouer(self.todo, ["10", "2", "0"])
        self.assertEqual(
            [f"--only {self.premier} --dry-run"],
            [queue(c) for c in self.todo.execute.commandes],
        )
        self.assertFalse(confirm.called)

    def test_back_runs_nothing(self):
        _sortie, confirm = jouer(self.todo, ["11", "0", "0"])
        self.assertEqual([], self.todo.execute.commandes)
        self.assertFalse(confirm.called)

    def test_a_typo_asks_again(self):
        """Une réponse hors liste ne retombe pas sur le lot entier : la
        question revient, et seul le « 1 » explicite le lance."""
        sortie, _confirm = jouer(self.todo, ["11", "99", "abc", "1", "0"])
        self.assertEqual(2, sortie.count(t("Command not found !")))
        self.assertEqual([""], [queue(c) for c in self.todo.execute.commandes])

    def test_a_load_failure_cancels(self):
        """Un script illisible annule : jamais de repli sur les onze VM."""
        self.todo._longtest_module = mock.Mock(side_effect=SyntaxError("x"))
        sortie, confirm = jouer(self.todo, ["11", "0"])
        self.assertEqual([], self.todo.execute.commandes)
        self.assertFalse(confirm.called)
        self.assertIn(t("Cannot read the long test:"), sortie)

    def test_a_missing_script_cancels(self):
        self.todo._longtest_script = lambda nom: ""
        sortie, _confirm = jouer(self.todo, ["11", "0"])
        self.assertEqual([], self.todo.execute.commandes)
        self.assertIn(t("Script not found:"), sortie)

    def test_undo_asks_no_system(self):
        """Le défaire lit les rapports : il ne demande aucun système et ne
        charge aucun test long."""
        self.todo._longtest_module = mock.Mock(
            side_effect=AssertionError("chargé par le défaire")
        )
        lances = []
        self.todo._longtest_run = lambda nom, args="", demander=None: lances.append(
            (nom, args)
        )
        jouer(self.todo, ["12", "0"], saisie=["n"] * 20)
        self.assertIn((SCRIPT, "--detruire --dry-run"), lances)
        self.assertFalse(self.todo._longtest_module.called)


class LaConfirmation(unittest.TestCase):
    def test_the_question_matches_the_target(self):
        tous = L._longtest_question("", SCRIPT)
        un = L._longtest_question("--only debian:13", SCRIPT)
        garde = L._longtest_question("--only debian:13 --garder", SCRIPT)
        detruire = L._longtest_question("--detruire", SCRIPT)
        self.assertEqual(4, len({tous, un, garde, detruire}))
        self.assertEqual(L._longtest_question("--detruire"), detruire)
        self.assertIn("running", garde[0])
        for cle in tous + un + garde:
            with self.subTest(cle=cle):
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("fr"))
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("en"))

    def test_the_new_prompts_are_translated(self):
        for cle in (
            "Every system, one after another",
            "Keep the VM after its verdict? (y/N): ",
            "Cannot read the long test:",
            "rolling",
        ):
            with self.subTest(cle=cle):
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("fr"))
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("en"))


class LaFormeDesQuestions(unittest.TestCase):
    def test_the_cache_question_shares_the_long_test_one(self):
        todo = TODO.__new__(TODO)
        with mock.patch.object(TODO, "_longtest_choisir", return_value=2) as choisir:
            self.assertEqual(2, todo._cache_choisir("titre", ["a", "b", "c"]))
        choisir.assert_called_once_with("titre", ["a", "b", "c"])


if __name__ == "__main__":
    unittest.main()
