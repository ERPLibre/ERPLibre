#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'écran de sélection des tests longs, et la question qui l'ouvre.

Trois niveaux de preuve :

- les fonctions PURES qui bâtissent les arguments, et ce que chaque script
  en fait par sa propre fonction de lecture (`plan`, `systemes_demandes`,
  `courses_de_liste`) ;
- le menu : le dernier choix de chaque question de cible ouvre l'écran,
  dont le retour repose la question, et un écran impossible le dit ;
- un pilotage RÉEL par `run_test()` : cases cochées, options activées ou
  non, durée estimée récrite, validation et retour.

Rien ici ne touche l'hôte : le lancement est retenu par un faux, l'écran
est remplacé par un faux dans les tests du menu, et l'estimation lit des
durées passées en argument, jamais les rapports du disque.
"""

import asyncio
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

import call_infra as lt  # noqa: E402
import install_erplibre_home as sd  # noqa: E402
import qemu_cache as qc  # noqa: E402

from script.todo import longtest_selection as sel  # noqa: E402
from script.todo import todo_i18n  # noqa: E402
from script.todo.longtest_menu import LongTestMenuMixin as L  # noqa: E402
from script.todo.todo import TODO  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

try:
    import textual  # noqa: F401

    TEXTUAL = True
except ImportError:  # pragma: no cover - textual peut manquer
    TEXTUAL = False

SANS_TEXTUAL = "textual est absent de cet interpréteur : lancer sous .venv.erplibre"


def ctx_home(options=""):
    """Le contexte de l'écran pour ERPLibre Home, comme le menu le bâtit."""
    cibles = L._longtest_systemes_erplibre_home(sd)
    return sel.contexte(
        "titre",
        cibles,
        [sd.cle(e) for e in sd.MATRICE],
        "",
        "--only",
        options,
        garder=True,
        extras=sd.SYSTEME_EXTRAS,
    )


def ctx_cache(options=""):
    systemes = sorted(qc.systemes_mesurables())
    return sel.contexte(
        "titre",
        [(f"--distro {d}", d) for d in systemes],
        systemes,
        "--distro tous",
        "--distro",
        options,
    )


def ctx_call_infra(options=""):
    """Le contexte des courses, sur des durées sans rapport : les
    constantes du script, jamais les rapports du disque."""
    toutes = lt.courses()
    durees, _s = lt.durees_estimees(toutes, {})
    cibles = L._longtest_courses_call_infra(lt, durees)
    return L._longtest_contexte_call_infra(lt, toutes, cibles, {}, options)


def choix(retenues, a_blanc=False, garder=False, extras=False, paralleles=1):
    return {
        "retenues": list(retenues),
        "a_blanc": a_blanc,
        "garder": garder,
        "extras": extras,
        "paralleles": paralleles,
    }


class LesArguments(unittest.TestCase):
    def test_the_entry_mode_starts_the_screen_and_leaves_the_options(self):
        ctx = ctx_cache("--hors-ligne --dry-run")
        self.assertTrue(ctx["a_blanc"])
        self.assertEqual("--hors-ligne", ctx["options"])
        self.assertFalse(ctx_cache("--hors-ligne")["a_blanc"])

    def test_every_checked_is_the_whole_batch(self):
        tout = range(len(sd.MATRICE))
        self.assertEqual("", sel.args_de_selection(ctx_home(), choix(tout)))
        tous = range(len(qc.systemes_mesurables()))
        self.assertEqual(
            "--distro tous", sel.args_de_selection(ctx_cache(), choix(tous))
        )
        self.assertEqual(
            "", sel.args_de_selection(ctx_call_infra(), choix(range(len(lt.courses()))))
        )

    def test_one_checked_is_the_numbered_choice(self):
        ctx = ctx_home()
        self.assertEqual(
            ctx["cibles"][2]["args"], sel.args_de_selection(ctx, choix([2]))
        )
        premiere = L._longtest_courses_call_infra(
            lt, lt.durees_estimees(lt.courses(), {})[0]
        )[0][0]
        self.assertEqual(premiere, sel.args_de_selection(ctx_call_infra(), choix([0])))

    def test_a_subset_is_a_list_in_the_list_order(self):
        cles = [sd.cle(e) for e in sd.MATRICE]
        self.assertEqual(
            f"--only {cles[0]},{cles[3]}",
            sel.args_de_selection(ctx_home(), choix([3, 0])),
        )

    def test_nothing_checked_builds_nothing(self):
        self.assertIsNone(sel.args_de_selection(ctx_home(), choix([])))

    def test_keep_needs_one_target_and_a_real_run(self):
        ctx = ctx_home()
        self.assertTrue(
            sel.args_de_selection(ctx, choix([1], garder=True)).endswith("--garder")
        )
        for refus in (
            choix([1, 2], garder=True),
            choix([1], garder=True, a_blanc=True),
        ):
            with self.subTest(refus=refus):
                self.assertNotIn("--garder", sel.args_de_selection(ctx, refus))
        # Le cache n'a pas l'option : jamais offerte.
        self.assertNotIn(
            "--garder", sel.args_de_selection(ctx_cache(), choix([0], garder=True))
        )

    def test_extras_needs_its_system(self):
        ctx = ctx_home()
        rang = [c["cle"] for c in ctx["cibles"]].index(sd.SYSTEME_EXTRAS)
        autre = 0 if rang else 1
        self.assertIn(
            "--extras", sel.args_de_selection(ctx, choix([rang], extras=True))
        )
        self.assertNotIn(
            "--extras", sel.args_de_selection(ctx, choix([autre], extras=True))
        )

    def test_parallel_runs_need_several_runs(self):
        ctx = ctx_call_infra()
        self.assertEqual(
            "--courses "
            + ",".join(lt.cle_course(*c) for c in lt.courses()[:2])
            + " --paralleles 2",
            sel.args_de_selection(ctx, choix([0, 1], paralleles=2)),
        )
        self.assertNotIn(
            "--paralleles", sel.args_de_selection(ctx, choix([0], paralleles=2))
        )
        self.assertEqual(
            "--paralleles 3",
            sel.args_de_selection(ctx, choix(range(len(lt.courses())), paralleles=3)),
        )
        self.assertNotIn(
            "--paralleles",
            sel.args_de_selection(ctx_home(), choix([0, 1], paralleles=3)),
        )

    def test_the_mode_and_entry_options_come_last(self):
        self.assertEqual(
            "--distro a,c --hors-ligne --dry-run",
            sel.args_de_selection(
                sel.contexte(
                    "t",
                    [("--distro a", "a"), ("--distro b", "b"), ("--distro c", "c")],
                    ["a", "b", "c"],
                    "--distro tous",
                    "--distro",
                    "--hors-ligne",
                ),
                choix([0, 2], a_blanc=True),
            ),
        )

    def test_the_parallel_count_is_a_whole_number(self):
        for texte, attendu in (
            ("3", 3),
            (" 1 ", 1),
            ("0", None),
            ("", None),
            ("-2", None),
            ("x", None),
        ):
            with self.subTest(texte=texte):
                self.assertEqual(attendu, sel.lire_paralleles(texte))


class LesScriptsAcceptentLaListe(unittest.TestCase):
    """Ce que l'écran rend, chaque script le lit par sa propre fonction."""

    def test_erplibre_home_reads_the_only_list(self):
        args = sel.args_de_selection(ctx_home(), choix([0, 2]))
        retenus = sd.plan(args.split()[1])
        self.assertEqual(
            [sd.cle(sd.MATRICE[0]), sd.cle(sd.MATRICE[2])], [sd.cle(e) for e in retenus]
        )

    def test_the_cache_reads_the_distro_list(self):
        systemes = sorted(qc.systemes_mesurables())
        args = sel.args_de_selection(ctx_cache(), choix([0, 1]))
        self.assertEqual(systemes[:2], qc.systemes_demandes(args.split()[1]))

    def test_call_infra_reads_the_course_list(self):
        args = sel.args_de_selection(ctx_call_infra(), choix([1, 4]))
        courses = lt.courses()
        self.assertEqual([courses[1], courses[4]], lt.courses_de_liste(args.split()[1]))


class LEstimation(unittest.TestCase):
    def test_it_is_the_script_estimation(self):
        courses = lt.courses()[:3]
        _o, _d, total, _s = lt.estimation(courses, 2, {})
        texte = sel.texte_estimation(lt, courses, 2, {})
        self.assertIn(f"~{lt.duree_lisible(total)}", texte)
        self.assertIn(f"3 {t('run(s),')} 2 {t('at a time')}", texte)
        self.assertIn(f"{t('per-scenario constants:')} 3", texte)

    def test_the_count_is_capped_to_the_runs(self):
        courses = lt.courses()[:2]
        self.assertIn(f"2 {t('at a time')}", sel.texte_estimation(lt, courses, 9, {}))

    def test_a_measured_run_is_counted(self):
        courses = lt.courses()[:2]
        texte = sel.texte_estimation(lt, courses, 1, {courses[0]: 600})
        self.assertIn(f"{t('Durations measured by previous reports:')} 1", texte)

    def test_nothing_checked_says_so(self):
        self.assertEqual(t("Check at least one."), sel.texte_estimation(lt, [], 1, {}))


class LaConfirmationDesListes(unittest.TestCase):
    def test_a_list_has_its_own_question(self):
        cache_liste = L._longtest_question("--distro debian,arch", "qemu_cache.py")
        cache_un = L._longtest_question("--distro debian", "qemu_cache.py")
        cache_tous = L._longtest_question("--distro tous", "qemu_cache.py")
        self.assertEqual(3, len({cache_liste, cache_un, cache_tous}))
        home_un = L._longtest_question("--only debian:13", "install_erplibre_home.py")
        home_liste = L._longtest_question(
            "--only debian:13,fedora:44 --extras", "install_erplibre_home.py"
        )
        self.assertNotEqual(home_un, home_liste)
        for cle in cache_liste + home_liste:
            with self.subTest(cle=cle):
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("fr"))
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("en"))

    def test_the_value_of_an_option(self):
        self.assertEqual("a,b", L._longtest_valeur("--only a,b --dry-run", "--only"))
        self.assertEqual("", L._longtest_valeur("--dry-run", "--only"))
        self.assertEqual("", L._longtest_valeur("--only", "--only"))


class FauxExecute:
    def __init__(self):
        self.commandes = []

    def exec_command_live(self, cmd, **_kw):
        self.commandes.append(cmd)


def nouveau_menu(ecran):
    """Un menu dont le lancement est retenu et dont l'écran est `ecran`,
    un faux qui reçoit le contexte et rend des arguments ou None."""
    todo = TODO.__new__(TODO)
    todo.execute = FauxExecute()
    todo.fill_help_info = lambda choix: ""
    todo._longtest_script = lambda nom: str(RACINE / "long_test" / nom)
    todo._longtest_ecran = ecran
    return todo


def jouer(todo, reponses, confirmer=True):
    with (
        mock.patch(
            "script.todo.longtest_menu.click.prompt", side_effect=list(reponses)
        ),
        mock.patch(
            "script.todo.longtest_menu.click.confirm", return_value=confirmer
        ) as confirm,
        mock.patch("builtins.input", side_effect=AssertionError("input inattendu")),
        mock.patch.object(lt, "durees_mesurees", return_value={}),
        contextlib.redirect_stdout(io.StringIO()) as sortie,
    ):
        todo.prompt_execute_longtest()
    return sortie.getvalue(), confirm


class LaQuestionOuvreLEcran(unittest.TestCase):
    def _queue(self, todo, script):
        return [c.split(script, 1)[1].strip() for c in todo.execute.commandes]

    def test_the_last_choice_opens_the_screen_for_each_test(self):
        """Le dernier choix, après toutes les cibles (et, pour les courses,
        après « plusieurs ») ; ses arguments partent tels quels."""
        vus = []

        def ecran(ctx):
            vus.append(ctx)
            return "ARGS"

        nombres = {
            "6": ("qemu_cache.py", len(qc.systemes_mesurables()) + 2),
            "11": ("install_erplibre_home.py", len(sd.MATRICE) + 2),
            "23": ("call_infra.py", len(lt.courses()) + 3),
        }
        for entree, (script, dernier) in nombres.items():
            with self.subTest(script=script):
                todo = nouveau_menu(ecran)
                with (
                    mock.patch.object(lt, "durees_mesurees", return_value={}),
                    mock.patch.object(
                        L,
                        "_longtest_module",
                        lambda self, nom: {
                            "qemu_cache.py": qc,
                            "install_erplibre_home.py": sd,
                            "call_infra.py": lt,
                        }[nom],
                    ),
                ):
                    jouer(todo, [entree, str(dernier), "0"])
                self.assertEqual(["ARGS"], self._queue(todo, script))
        self.assertEqual("--distro", vus[0]["option_liste"])
        self.assertEqual("--only", vus[1]["option_liste"])
        self.assertEqual(sd.SYSTEME_EXTRAS, vus[1]["extras"])
        self.assertTrue(vus[1]["garder"])
        self.assertFalse(vus[0]["garder"])
        self.assertEqual("--courses", vus[2]["option_liste"])
        self.assertTrue(vus[2]["paralleles"])
        self.assertIsNotNone(vus[2]["estimer"])

    def test_the_entry_mode_reaches_the_screen(self):
        vus = []
        todo = nouveau_menu(lambda ctx: vus.append(ctx) or None)
        with mock.patch.object(L, "_longtest_module", lambda self, nom: qc):
            jouer(
                todo,
                [
                    "5",
                    str(len(qc.systemes_mesurables()) + 2),
                    "0",
                    "7",
                    str(len(qc.systemes_mesurables()) + 2),
                    "0",
                    "0",
                ],
            )
        self.assertEqual([True, False], [c["a_blanc"] for c in vus])
        self.assertEqual(["", "--hors-ligne"], [c["options"] for c in vus])

    def test_back_from_the_screen_asks_again_and_runs_nothing(self):
        appels = []
        todo = nouveau_menu(lambda ctx: appels.append(ctx) or None)
        dernier = str(len(sd.MATRICE) + 2)
        with mock.patch.object(L, "_longtest_module", lambda self, nom: sd):
            _s, confirm = jouer(todo, ["11", dernier, dernier, "0", "0"])
        self.assertEqual(2, len(appels))
        self.assertEqual([], todo.execute.commandes)
        self.assertFalse(confirm.called)

    def test_a_real_run_from_the_screen_is_still_confirmed(self):
        cle = sd.cle(sd.MATRICE[0])
        todo = nouveau_menu(lambda ctx: f"--only {cle},{sd.cle(sd.MATRICE[1])}")
        with mock.patch.object(L, "_longtest_module", lambda self, nom: sd):
            _s, confirm = jouer(todo, ["10", str(len(sd.MATRICE) + 2), "0"])
        self.assertEqual(
            t("Run the ERPLibre Home test on these systems?"), confirm.call_args.args[0]
        )

    def test_the_option_is_translated(self):
        for cle in (L._LONGTEST_ECRAN, L._LONGTEST_ECRAN_IMPOSSIBLE):
            with self.subTest(cle=cle):
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("fr"))
                self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("en"))


class UnEcranImpossible(unittest.TestCase):
    def setUp(self):
        self.todo = TODO.__new__(TODO)

    def test_without_a_terminal_it_says_so(self):
        # redirect_stdout remplace sys.stdout : son isatty est celui du faux.
        with mock.patch("sys.stdin.isatty", return_value=False):
            with contextlib.redirect_stdout(io.StringIO()) as sortie:
                self.assertIsNone(self.todo._longtest_ecran({}))
        self.assertIn(t(L._LONGTEST_ECRAN_IMPOSSIBLE), sortie.getvalue())

    def test_without_textual_it_says_so(self):
        with (
            mock.patch.object(sys.stdin, "isatty", return_value=True, create=True),
            mock.patch("script.todo.textual_setup.available", return_value=False),
            mock.patch.object(sel, "run_selection", side_effect=AssertionError),
        ):
            faux = io.StringIO()
            faux.isatty = lambda: True
            with contextlib.redirect_stdout(faux):
                self.assertIsNone(self.todo._longtest_ecran({}))
        self.assertIn(t(L._LONGTEST_ECRAN_IMPOSSIBLE), faux.getvalue())

    def test_with_both_it_opens(self):
        with (
            mock.patch.object(sys.stdin, "isatty", return_value=True, create=True),
            mock.patch("script.todo.textual_setup.available", return_value=True),
            mock.patch.object(sel, "run_selection", return_value="--only a") as lancer,
        ):
            faux = io.StringIO()
            faux.isatty = lambda: True
            with contextlib.redirect_stdout(faux):
                self.assertEqual("--only a", self.todo._longtest_ecran({"x": 1}))
        lancer.assert_called_once_with({"x": 1})


@unittest.skipUnless(TEXTUAL, SANS_TEXTUAL)
class LePilotage(unittest.TestCase):
    """L'écran répond-il ? Seul un pilotage le prouve."""

    def _piloter(self, ctx, scenario):
        app = sel.run_selection(ctx, run_app=False)

        async def tourner():
            async with app.run_test(size=(110, 40)) as pilote:
                await pilote.pause()
                await scenario(app, pilote)

        asyncio.run(tourner())
        return app

    @staticmethod
    def _texte(app, ident):
        return str(app.query_one(f"#{ident}").render())

    def test_everything_is_checked_and_f5_runs_the_batch(self):
        vu = {}

        async def scenario(app, pilote):
            vu["retenues"] = app.choix()["retenues"]
            await pilote.press("f5")

        app = self._piloter(ctx_home("--dry-run"), scenario)
        self.assertEqual(list(range(len(sd.MATRICE))), vu["retenues"])
        self.assertEqual("--dry-run", app._resultat["args"])

    def test_space_unchecks_and_the_arguments_follow(self):
        vu = {}

        async def scenario(app, pilote):
            await pilote.press("space")
            await pilote.pause()
            vu["commande"] = self._texte(app, "commande")
            await pilote.press("f5")

        app = self._piloter(ctx_cache(), scenario)
        reste = sorted(qc.systemes_mesurables())[1:]
        attendu = (
            f"--distro {reste[0]}" if len(reste) == 1 else f"--distro {','.join(reste)}"
        )
        self.assertEqual(attendu, app._resultat["args"])
        self.assertIn(attendu, vu["commande"])

    def test_keep_is_enabled_for_one_real_run_only(self):
        vu = {}

        async def scenario(app, pilote):
            garder = app.query_one("#garder")
            vu["tous"] = garder.disabled
            liste = app.query_one("#elements")
            liste.deselect_all()
            liste.select(1)
            await pilote.pause()
            vu["un"] = garder.disabled
            garder.value = True
            await pilote.pause()
            vu["args_un"] = app.choix()
            app.query_one("#a_blanc").value = True
            await pilote.pause()
            vu["a_blanc"] = (garder.disabled, garder.value)
            app.query_one("#a_blanc").value = False
            await pilote.pause()
            await pilote.press("f5")

        app = self._piloter(ctx_home(), scenario)
        self.assertTrue(vu["tous"])
        self.assertFalse(vu["un"])
        self.assertTrue(vu["args_un"]["garder"])
        self.assertEqual((True, False), vu["a_blanc"])
        # La case a été décochée en passant au plan : la course n'est pas gardée.
        self.assertEqual(f"--only {sd.cle(sd.MATRICE[1])}", app._resultat["args"])

    def test_extras_follows_its_system(self):
        vu = {}
        ctx = ctx_home()
        rang = [c["cle"] for c in ctx["cibles"]].index(sd.SYSTEME_EXTRAS)

        async def scenario(app, pilote):
            extras = app.query_one("#extras")
            vu["tous"] = extras.disabled
            liste = app.query_one("#elements")
            liste.deselect(rang)
            await pilote.pause()
            vu["sans"] = extras.disabled
            liste.select(rang)
            await pilote.pause()
            extras.value = True
            await pilote.pause()
            await pilote.press("f5")

        app = self._piloter(ctx, scenario)
        self.assertFalse(vu["tous"])
        self.assertTrue(vu["sans"])
        self.assertEqual("--extras", app._resultat["args"])

    def test_the_estimate_follows_the_count_and_the_runs(self):
        vu = {}

        async def scenario(app, pilote):
            vu["un"] = self._texte(app, "estimation")
            champ = app.query_one("#paralleles")
            champ.value = "3"
            await pilote.pause()
            vu["trois"] = self._texte(app, "estimation")
            app.query_one("#elements").deselect_all()
            await pilote.pause()
            vu["rien"] = self._texte(app, "estimation")
            app.query_one("#elements").select_all()
            await pilote.pause()
            await pilote.press("f5")

        app = self._piloter(ctx_call_infra("--dry-run"), scenario)
        toutes = lt.courses()
        for cle, n in (("un", 1), ("trois", 3)):
            with self.subTest(n=n):
                _o, _d, total, _s = lt.estimation(toutes, n, {})
                self.assertIn(f"~{lt.duree_lisible(total)}", vu[cle])
                self.assertIn(f"{n} {t('at a time')}", vu[cle])
        self.assertIn(t("Check at least one."), vu["rien"])
        self.assertEqual("--paralleles 3 --dry-run", app._resultat["args"])

    def test_an_empty_or_invalid_choice_is_refused(self):
        vu = {}

        async def scenario(app, pilote):
            await pilote.press("f3")
            await pilote.press("f5")
            await pilote.pause()
            vu["vide"] = app.is_running
            await pilote.press("f2")
            app.query_one("#paralleles").value = "0"
            await pilote.pause()
            await pilote.press("f5")
            await pilote.pause()
            vu["zero"] = app.is_running
            await pilote.press("escape")

        app = self._piloter(ctx_call_infra(), scenario)
        self.assertTrue(vu["vide"])
        self.assertTrue(vu["zero"])
        self.assertIsNone(app._resultat["args"])

    def test_escape_returns_nothing(self):
        async def scenario(app, pilote):
            await pilote.press("escape")

        app = self._piloter(ctx_cache(), scenario)
        self.assertIsNone(app._resultat["args"])


if __name__ == "__main__":
    unittest.main()
