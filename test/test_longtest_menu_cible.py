#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le menu des tests longs demande la cible : tout le lot, ou une seule.

Le test ERPLibre Home crée une VM par système, celui de l'infrastructure
d'appel une VM par course, celui du cache deux VM par système. Le menu
demande d'abord laquelle : [1], par défaut, garde le lot entier ; chaque
autre choix passe les options qui ne retiennent que celle-là, « --only
<distro:version> », « --distro, --scenario, --moteur » ou « --distro ».
Les cibles offertes sont lues dans le script lui-même, chargé à l'appel,
et jamais recopiées. Rien ici ne touche l'hôte :
le lancement est retenu par un faux, et les questions sont simulées.
"""

import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.argv = ["todo.py"]

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "long_test"))

import call_infra as lt  # noqa: E402
import install_erplibre_home as sd  # noqa: E402
import qemu_cache as qc  # noqa: E402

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


def maison_vide(test):
    """Pose HOME sur un dossier vide pour la durée de `test` : les durées
    estimées lisent les rapports de ~/.erplibre/longtest, que ni le
    contenu ni la taille du dossier réel ne doivent changer."""
    maison = tempfile.mkdtemp(prefix="longtest-menu-")
    test.addCleanup(shutil.rmtree, maison, ignore_errors=True)
    patch = mock.patch.dict(os.environ, {"HOME": maison})
    patch.start()
    test.addCleanup(patch.stop)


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


def queue(commande, script=SCRIPT):
    """Ce qui suit le nom du script dans la commande lancée."""
    return commande.split(script, 1)[1].strip()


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


class LaQuestionDeLaCourse(unittest.TestCase):
    """L'infrastructure d'appel : une VM par course, et la même question,
    toutes les courses par défaut ou une seule."""

    CALL_INFRA = "call_infra.py"

    def setUp(self):
        maison_vide(self)
        self.todo = nouveau_menu()

    def lances(self):
        return [queue(c, self.CALL_INFRA) for c in self.todo.execute.commandes]

    def test_the_offered_runs_are_those_of_the_script(self):
        cibles = L._longtest_courses_call_infra(lt)
        self.assertEqual(len(lt.courses()), len(cibles))
        for (args, libelle), (distro, scenario, moteur) in zip(cibles, lt.courses()):
            with self.subTest(args=args):
                attendu = f"--distro {distro} --scenario {scenario}"
                if moteur:
                    attendu += f" --moteur {moteur}"
                self.assertEqual(attendu, args)
                self.assertIn(distro, libelle)
                self.assertIn(scenario, libelle)

    def test_enter_keeps_every_run(self):
        """[1] puis une course à la fois, les deux par défaut : les
        options d'avant, aucune."""
        _sortie, confirm = jouer(self.todo, ["22", "1", "1", "23", "1", "1", "0"])
        self.assertEqual(["--dry-run", ""], self.lances())
        self.assertEqual(
            t("Run the call infrastructure test?"), confirm.call_args.args[0]
        )

    def test_one_run_passes_its_options(self):
        premiere = L._longtest_courses_call_infra(lt)[0][0]
        _sortie, confirm = jouer(self.todo, ["23", "2", "0"], saisie=["n"])
        self.assertEqual([premiere], self.lances())
        self.assertEqual(
            t("Run the call infrastructure test for this run?"),
            confirm.call_args.args[0],
        )

    def test_keep_is_offered_for_one_run_only(self):
        premiere = L._longtest_courses_call_infra(lt)[0][0]
        jouer(self.todo, ["23", "2", "0"], saisie=["y"])
        self.assertEqual([f"{premiere} --garder"], self.lances())

    def test_the_plan_of_one_engine_asks_nothing_more(self):
        cibles = L._longtest_courses_call_infra(lt)
        rang = next(i for i, (a, _l) in enumerate(cibles) if "--moteur" in a)
        _sortie, confirm = jouer(self.todo, ["22", str(rang + 2), "0"])
        self.assertEqual([f"{cibles[rang][0]} --dry-run"], self.lances())
        self.assertFalse(confirm.called)

    def test_back_runs_nothing(self):
        _sortie, confirm = jouer(self.todo, ["23", "0", "0"])
        self.assertEqual([], self.todo.execute.commandes)
        self.assertFalse(confirm.called)

    def _plusieurs(self):
        """Le rang du choix « plusieurs courses », après la dernière."""
        return str(len(lt.courses()) + 2)

    def test_every_run_several_at_once(self):
        sortie, _c = jouer(self.todo, ["22", "1", "3", "0"])
        self.assertEqual(["--paralleles 3 --dry-run"], self.lances())
        # La durée totale estimée pour chaque nombre de courses à la fois.
        for n in range(1, 5):
            self.assertIn(f"  {n} {t('at once:')} ~", sortie)
        self.assertIn(t("per-scenario constants:"), sortie)
        # Le menu ne sonde pas l'hôte : il dit que le script ramène N.
        self.assertIn(t(L._LONGTEST_PLAFOND_HOTE), sortie)

    def test_several_runs_chosen_by_number(self):
        courses = lt.courses()
        _sortie, confirm = jouer(self.todo, ["23", self._plusieurs(), "4, 2", "2", "0"])
        cles = ",".join(lt.cle_course(*c) for c in (courses[2], courses[0]))
        self.assertEqual([f"--courses {cles} --paralleles 2"], self.lances())
        self.assertEqual(
            t("Run the call infrastructure test for these runs?"),
            confirm.call_args.args[0],
        )
        # Ce que le menu passe, le script l'accepte, dans cet ordre.
        self.assertEqual([courses[2], courses[0]], lt.courses_de_liste(cles))

    def test_several_runs_one_after_another(self):
        jouer(self.todo, ["22", self._plusieurs(), "3,5", "1", "0"])
        cles = ",".join(lt.cle_course(*lt.courses()[i]) for i in (1, 3))
        self.assertEqual([f"--courses {cles} --dry-run"], self.lances())

    def test_a_wrong_number_asks_again(self):
        sortie, _c = jouer(self.todo, ["22", self._plusieurs(), "1,99", "x", "2", "0"])
        # Un seul numéro retenu : la cible de cette course, sans question
        # sur le nombre à la fois.
        premiere = L._longtest_courses_call_infra(lt)[0][0]
        self.assertEqual([f"{premiere} --dry-run"], self.lances())
        self.assertIn(t("Numbers between 2 and"), sortie)

    def test_back_from_the_numbers_or_the_count_runs_nothing(self):
        """« 0 » aux numéros ou au nombre à la fois repose la question des
        courses, comme le retour de l'écran ; son « 0 » ramène au menu."""
        for reponses in (
            ["23", self._plusieurs(), "0", "0", "0"],
            ["23", "1", "0", "0", "0"],
        ):
            with self.subTest(reponses=reponses):
                sortie, _c = jouer(self.todo, reponses)
                self.assertEqual(2, sortie.count(t("Which run?")))
        self.assertEqual([], self.todo.execute.commandes)

    def test_back_from_the_count_then_another_choice(self):
        premiere = L._longtest_courses_call_infra(lt)[0][0]
        jouer(self.todo, ["22", "1", "0", "2", "0"])
        self.assertEqual([f"{premiere} --dry-run"], self.lances())

    def test_each_label_carries_its_estimate(self):
        for _args, libelle in L._longtest_courses_call_infra(lt):
            with self.subTest(libelle=libelle):
                self.assertRegex(libelle, r"~\d+ (min|h \d\d)$")

    def test_the_question_matches_the_target(self):
        plusieurs = L._longtest_question("--courses debian:dev", self.CALL_INFRA)
        self.assertEqual(
            plusieurs, L._longtest_question("--paralleles 2", self.CALL_INFRA)
        )
        for cle in plusieurs:
            with self.subTest(cle=cle):
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("fr"))
        tous = L._longtest_question("", self.CALL_INFRA)
        une = L._longtest_question("--distro debian --scenario odoo", self.CALL_INFRA)
        garde = L._longtest_question(
            "--distro debian --scenario odoo --garder", self.CALL_INFRA
        )
        detruire = L._longtest_question("--detruire", self.CALL_INFRA)
        self.assertEqual(5, len({tous, une, garde, detruire, plusieurs}))
        self.assertIn("running", garde[0])
        for cle in une + garde + ("Which run?", "All runs"):
            with self.subTest(cle=cle):
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("fr"))
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("en"))


class LaQuestionDuSystemeDuCache(unittest.TestCase):
    """Le cache de téléchargement, entrées 5 à 7 : tous les systèmes par
    défaut, par « --distro tous », ou un seul par « --distro <système> ».
    Le script n'a pas « --garder », qui n'est donc jamais demandé."""

    CACHE = "qemu_cache.py"

    def setUp(self):
        self.todo = nouveau_menu()
        self.systemes = sorted(qc.systemes_mesurables())

    def lances(self):
        return [queue(c, self.CACHE) for c in self.todo.execute.commandes]

    def test_the_offered_systems_are_those_the_script_measures(self):
        """Les systèmes offerts sont ceux que « --distro tous » enchaîne,
        dans le même ordre, et chacun est accepté par le script."""
        cibles = self.todo._longtest_systemes_cache(qc)
        self.assertEqual(
            [f"--distro {d}" for d in qc.systemes_demandes("tous")],
            [a for a, _l in cibles],
        )
        for args, libelle in cibles:
            distro = args.split()[-1]
            with self.subTest(distro=distro):
                self.assertEqual([distro], qc.systemes_demandes(distro))
                self.assertIn(qc.distro_label(distro, qc.DISTROS[distro][1]), libelle)

    def test_the_labels_are_those_of_the_cache_menu(self):
        cibles = self.todo._longtest_systemes_cache(qc)
        self.assertEqual(
            [libelle for _d, libelle in self.todo._cache_systemes(qc)],
            [libelle for _a, libelle in cibles],
        )

    def test_enter_runs_every_system(self):
        _sortie, confirm = jouer(self.todo, ["5", "1", "6", "1", "7", "1", "0"])
        self.assertEqual(
            ["--distro tous --dry-run", "--distro tous", "--distro tous --hors-ligne"],
            self.lances(),
        )
        self.assertEqual(
            t("Run the download cache test on every system?"),
            confirm.call_args.args[0],
        )

    def test_one_system_passes_distro_and_never_asks_keep(self):
        """Aucune saisie n'est demandée : « --garder » n'existe pas ici."""
        _sortie, confirm = jouer(self.todo, ["6", "2", "7", "3", "0"])
        self.assertEqual(
            [
                f"--distro {self.systemes[0]}",
                f"--distro {self.systemes[1]} --hors-ligne",
            ],
            self.lances(),
        )
        self.assertEqual(
            t("Run the download cache test on this system?"),
            confirm.call_args.args[0],
        )

    def test_the_plan_of_one_system_asks_nothing_more(self):
        _sortie, confirm = jouer(self.todo, ["5", "2", "0"])
        self.assertEqual([f"--distro {self.systemes[0]} --dry-run"], self.lances())
        self.assertFalse(confirm.called)

    def test_back_runs_nothing(self):
        _sortie, confirm = jouer(self.todo, ["6", "0", "0"])
        self.assertEqual([], self.todo.execute.commandes)
        self.assertFalse(confirm.called)

    def test_a_load_failure_cancels(self):
        """Un script illisible annule : jamais de repli sur tous les systèmes."""
        self.todo._longtest_module = mock.Mock(side_effect=SyntaxError("x"))
        sortie, confirm = jouer(self.todo, ["6", "0"])
        self.assertEqual([], self.todo.execute.commandes)
        self.assertFalse(confirm.called)
        self.assertIn(t("Cannot read the long test:"), sortie)

    def test_the_question_matches_the_target(self):
        tous = L._longtest_question("--distro tous", self.CACHE)
        un = L._longtest_question("--distro debian", self.CACHE)
        hors_ligne = L._longtest_question("--distro debian --hors-ligne", self.CACHE)
        detruire = L._longtest_question("--detruire", self.CACHE)
        self.assertEqual(un, hors_ligne)
        self.assertEqual(3, len({tous, un, detruire}))
        self.assertEqual(L._longtest_question("--detruire"), detruire)
        for cle in tous + un:
            with self.subTest(cle=cle):
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("fr"))
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("en"))

    def test_the_entry_labels_name_one_or_every_system(self):
        """Les libellés des entrées 5 à 7 disent que le lot peut couvrir
        chaque système, comme ceux d'ERPLibre Home ; celui qui lance compte
        les VM par système."""
        cles = (
            "Download cache on one or every system: plan only (dry-run)",
            "Download cache on one or every system: two VMs per system, measure",
            "Download cache on one or every system: measure, then cut the upstream",
        )
        vus = []
        self.todo.fill_help_info = lambda choix: vus.extend(choix) or ""
        jouer(self.todo, ["0"])
        self.assertEqual(
            [t(cle) for cle in cles],
            [c["prompt_description"] for c in vus[4:7]],
        )
        for cle in cles:
            with self.subTest(cle=cle):
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("fr"))
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("en"))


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
