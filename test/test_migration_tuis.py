#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les trois écrans Textual de la migration, pilotés au clavier.

`check_stale_scss_tui`, `reset_stale_cow_tui` et `cow_drift_tui` partagent
une forme : une liste à gauche, un panneau à droite qui montre soit ce que la
copie a changé, soit pourquoi elle casse, l'espace pour basculer et « c »
pour copier. Chaque écran est conduit par `App.run_test()` : on lit ce que
le panneau AFFICHE, la commande que « c » met dans le presse-papier, et ce
que `run_tui` dit quand il refuse de s'ouvrir.

Toutes les données sont inventées ; aucune base, aucun réseau, aucun
sous-processus.
"""

import asyncio
import io
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "script", "odoo", "migration"))

import check_stale_scss as scss  # noqa: E402
import check_stale_scss_tui as scss_tui  # noqa: E402
import cow_drift  # noqa: E402
import cow_drift_tui as drift_tui  # noqa: E402
import reset_stale_cow_tui as reset_tui  # noqa: E402
import reset_stale_cow_views as reset  # noqa: E402

from script.todo import textual_setup  # noqa: E402


def scss_finding(**override):
    """Une copie SCSS inventée, dans la forme que rend `check_stale_scss`."""
    finding = {
        "id": 501,
        "url": "/demo_theme/static/src/scss/demo_primary.custom.scss",
        "base_url": "/demo_theme/static/src/scss/demo_primary.scss",
        "bundle": "web.assets_frontend",
        "database": "demo_scss",
        "version_dir": "odoo18.0",
        "missing": ["demo-old-color", "demo-old-size"],
        "module_path": "addons/demo_theme/static/src/scss/demo_primary.scss",
        "module_content": "body {\n  color: $demo-new-color;\n}\n",
        "custom": "body {\n  color: $demo-old-color;\n  margin: 0;\n}\n",
    }
    finding.update(override)
    return finding


def cow_finding(cow=None, module="default", broken=None):
    """(copie, jumelle module, enfants cassés), comme `reset.analyse`."""
    cow_view = {
        "id": 4101,
        "key": "demo_website.page_demo",
        "website_id": 2,
        "arch": "<t>\n  <div/>\n  <span>ancien</span>\n  <span>demo</span>\n</t>",
    }
    cow_view.update(cow or {})
    if module == "default":
        module = {
            "id": 1201,
            "key": "demo_website.page_demo",
            "website_id": None,
            "arch": "<t>\n  <div/>\n  <section id='demo_anchor'/>\n</t>",
        }
    if broken is None:
        broken = [(4302, "//section[@id='demo_anchor']")]
    return cow_view, module, broken


def drift_finding(**override):
    """Une copie COW à risque, dans la forme que rend `cow_drift.collect`."""
    finding = {
        "id": 3101,
        "key": "demo_website.layout_demo",
        "website_id": 1,
        "reason": "The template became an extension.",
        "module_id": 3001,
        "module_arch": "<t>\n  <div/>\n</t>",
        "copy_arch": "<t>\n  <div/>\n  <p>demo</p>\n</t>",
        "decl_current": None,
        "decl_target": None,
        "current_version": "odoo16.0",
        "target_version": "odoo17.0",
    }
    finding.update(override)
    return finding


class FakeTerminal(io.StringIO):
    """Une sortie qui se dit terminal, et garde ce qu'on y écrit."""

    def isatty(self):
        return True


class TuiCase(unittest.TestCase):
    """L'anglais pour des messages stables, et un pilote d'écran."""

    def setUp(self):
        from script.todo import todo_i18n

        self.addCleanup(
            setattr, todo_i18n, "_current_lang", todo_i18n._current_lang
        )
        todo_i18n._current_lang = "en"

    def drive(self, app, *keys, clipboard=None):
        """Monter `app`, presser `keys`, et rendre ce que l'écran affiche.

        Le presse-papier et les notifications sont remplacés sur l'instance :
        on lit ce que « c » y aurait mis sans toucher au terminal.
        `clipboard` remplace le presse-papier enregistreur, pour simuler un
        terminal qui le refuse.
        """
        seen = {"copied": [], "notes": []}
        app.copy_to_clipboard = clipboard or seen["copied"].append
        app.notify = lambda message, **kw: seen["notes"].append(message)

        async def scenario():
            async with app.run_test() as pilot:
                for key in keys:
                    await pilot.press(key)
                    await pilot.pause()
                seen["head"] = str(app.query_one("#head").content)
                seen["content"] = str(app.query_one("#content").content)
                seen["head_shown"] = str(app.query_one("#head").render())
                seen["content_shown"] = str(app.query_one("#content").render())
                table = app.query_one("DataTable")
                seen["rows"] = [
                    [str(cell) for cell in table.get_row_at(i)]
                    for i in range(table.row_count)
                ]
                seen["index"] = app.index

        asyncio.run(scenario())
        return seen

    def run_on_terminal(self, run_tui, *args, **kwargs):
        """Appeler `run_tui` comme depuis un terminal ; (résultat, sortie)."""
        out = FakeTerminal()
        with mock.patch("sys.stdout", out):
            result = run_tui(*args, **kwargs)
        return result, out.getvalue()


# ---------------------------------------------------------------- SCSS ----


class TestScssWhyItBreaks(TuiCase):
    """Le texte « pourquoi ça casse » de l'écran SCSS."""

    def test_every_missing_variable_is_listed_with_its_sigil(self):
        """Chaque variable absente de la cible apparaît précédée de « $ »."""
        text = scss_tui.render_missing(scss_finding())
        self.assertIn("$demo-old-color", text)
        self.assertIn("$demo-old-size", text)
        self.assertIn("odoo18.0", text)

    def test_the_module_file_a_reset_restores_is_named(self):
        """Le fichier que la réinitialisation rend est nommé en clair."""
        text = scss_tui.render_missing(scss_finding())
        self.assertIn(
            "addons/demo_theme/static/src/scss/demo_primary.scss", text
        )

    def test_a_target_without_the_file_says_there_is_nothing(self):
        """Sans fichier module, l'écran dit qu'il n'y a rien à rendre."""
        text = scss_tui.render_missing(scss_finding(module_path=None))
        self.assertIn("the target no longer ships this file", text)


class TestScssScreen(TuiCase):
    """La liste, les deux vues et « c » de l'écran SCSS."""

    def two_findings(self):
        return [
            scss_finding(),
            scss_finding(
                id=502,
                url="/demo_theme/static/src/scss/demo_second.custom.scss",
                base_url="/demo_theme/static/src/scss/demo_second.scss",
                module_path=None,
                missing=["demo-gone"],
            ),
        ]

    def test_each_row_shows_file_weight_and_missing_count(self):
        """Une ligne par copie : nom de fichier, poids du diff, manquantes."""
        seen = self.drive(scss_tui.build_app(self.two_findings()))
        self.assertEqual(
            seen["rows"],
            [
                ["demo_primary.custom.scss", "+2/-1", "2"],
                ["demo_second.custom.scss", "—", "1"],
            ],
        )

    def test_a_long_file_name_is_cut_to_the_column(self):
        """Le nom de fichier est tronqué à 30 caractères dans la liste."""
        url = "/demo/" + "x" * 40 + ".custom.scss"
        seen = self.drive(scss_tui.build_app([scss_finding(url=url)]))
        self.assertEqual(seen["rows"][0][0], ("x" * 40)[:30])

    def test_the_screen_opens_on_the_same_diff_as_the_cli(self):
        """La vue de départ est exactement le diff du rapport texte."""
        finding = scss_finding()
        seen = self.drive(scss_tui.build_app([finding]))
        self.assertEqual(seen["content"], scss.render_diff(finding))
        self.assertIn("what the copy changed", seen["head"])

    def test_space_switches_to_why_and_back(self):
        """L'espace passe à « pourquoi », un second espace revient."""
        finding = scss_finding()
        once = self.drive(scss_tui.build_app([finding]), "space")
        self.assertEqual(once["content"], scss_tui.render_missing(finding))
        self.assertIn("why it breaks", once["head"])
        twice = self.drive(scss_tui.build_app([finding]), "space", "space")
        self.assertEqual(twice["content"], scss.render_diff(finding))

    def test_moving_down_shows_the_second_copy(self):
        """Descendre d'une ligne affiche la copie de cette ligne."""
        findings = self.two_findings()
        seen = self.drive(scss_tui.build_app(findings), "down")
        self.assertEqual(seen["index"], 1)
        self.assertIn("id=502", seen["head"])
        self.assertEqual(seen["content"], scss.render_diff(findings[1]))

    def test_c_copies_the_reset_command_of_the_highlighted_copy_only(self):
        """« c » copie la commande de la SEULE copie surlignée."""
        findings = self.two_findings()
        seen = self.drive(scss_tui.build_app(findings), "down", "c")
        self.assertEqual(
            seen["copied"],
            [scss.reset_command([findings[1]], "demo_scss")],
        )
        self.assertIn("demo_second.scss", seen["copied"][0])
        self.assertNotIn("demo_primary.scss", seen["copied"][0])
        self.assertEqual(seen["notes"], ["Reset command copied."])

    def test_a_refused_clipboard_shows_the_command_instead(self):
        """Presse-papier refusé : la commande s'affiche en notification."""
        app = scss_tui.build_app([scss_finding()])
        refuse = mock.Mock(side_effect=RuntimeError("no clipboard"))
        seen = self.drive(app, "c", clipboard=refuse)
        refuse.assert_called_once()
        self.assertEqual(
            seen["notes"], [scss.reset_command([scss_finding()], "demo_scss")]
        )

    @unittest.expectedFailure
    def test_the_header_shows_which_view_is_on_screen(self):
        """Défaut : l'en-tête affiché ne dit pas quelle vue est montrée.

        `_show` écrit « [what the copy changed] » dans un `Static`, qui lit
        les crochets comme du balisage Textual et les efface : l'écran
        affiché perd l'étiquette, seul « — space to switch » reste.
        """
        seen = self.drive(scss_tui.build_app([scss_finding()]))
        self.assertIn("what the copy changed", seen["head_shown"])

    @unittest.expectedFailure
    def test_an_attribute_selector_survives_on_screen(self):
        """Défaut : un sélecteur d'attribut SCSS disparaît du diff affiché.

        `[data-demo]` est pris pour une balise Textual : la ligne affichée
        devient « { color: red; } », sans le sélecteur que la copie ajoute.
        """
        finding = scss_finding(custom="[data-demo] { color: red; }\n")
        seen = self.drive(scss_tui.build_app([finding]))
        self.assertIn("[data-demo]", seen["content_shown"])

    @unittest.expectedFailure
    def test_a_stray_closing_bracket_does_not_crash_the_screen(self):
        """Défaut : « [/x] » dans une copie fait planter l'écran.

        Le `Static` lève `MarkupError: closing tag '[/x]' does not match
        any open tag` au montage : l'écran se ferme au lieu de montrer la
        copie. Un commentaire SCSS peut porter n'importe quel texte.
        """
        finding = scss_finding(custom="// voir [/demo]\nbody {}\n")
        # Textual imprime la trace du plantage : on la garde hors du rapport.
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            seen = self.drive(scss_tui.build_app([finding]))
        self.assertIn("[/demo]", seen["content_shown"])


class TestScssRunTui(TuiCase):
    """Les refus de `check_stale_scss_tui.run_tui`, chacun expliqué."""

    def test_nothing_to_show_stays_silent(self):
        """Une liste vide rend False sans rien écrire."""
        result, out = self.run_on_terminal(scss_tui.run_tui, [])
        self.assertFalse(result)
        self.assertEqual(out, "")

    def test_a_pipe_is_explained(self):
        """Sur une sortie qui n'est pas un terminal, le refus est dit."""
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertFalse(scss_tui.run_tui([scss_finding()]))
        self.assertIn("Not a terminal", out.getvalue())

    def test_a_terminal_gets_the_app(self):
        """Sur un terminal avec Textual, `run_app=False` rend l'écran."""
        with mock.patch.object(textual_setup, "ensure", return_value=True):
            app, out = self.run_on_terminal(
                scss_tui.run_tui, [scss_finding()], run_app=False
            )
        self.assertEqual(type(app).__name__, "StaleScssApp")
        self.assertEqual(out, "")

    def test_the_app_is_run_by_default(self):
        """Sans `run_app=False`, l'écran est lancé et True est rendu."""
        fake = mock.Mock()
        with (
            mock.patch.object(textual_setup, "ensure", return_value=True),
            mock.patch.object(scss_tui, "build_app", return_value=fake),
        ):
            result, _out = self.run_on_terminal(
                scss_tui.run_tui, [scss_finding()]
            )
        self.assertIs(result, True)
        fake.run.assert_called_once_with()

    def test_declined_install_refuses(self):
        """Textual absent et non installé : False, sans construire l'écran."""
        with (
            mock.patch.object(textual_setup, "available", return_value=False),
            mock.patch.object(textual_setup, "in_venv", return_value=True),
            mock.patch.object(textual_setup, "ensure", return_value=False),
            mock.patch.object(scss_tui, "build_app") as build,
        ):
            result, out = self.run_on_terminal(
                scss_tui.run_tui, [scss_finding()]
            )
        self.assertFalse(result)
        build.assert_not_called()
        self.assertNotIn("Run it with", out)

    def test_outside_the_venv_points_at_the_venv(self):
        """Hors venv, l'écran nomme l'interpréteur et conseille le venv."""
        with (
            mock.patch.object(textual_setup, "available", return_value=False),
            mock.patch.object(textual_setup, "in_venv", return_value=False),
            mock.patch.object(textual_setup, "ensure", return_value=False),
        ):
            result, out = self.run_on_terminal(
                scss_tui.run_tui, [scss_finding()]
            )
        self.assertFalse(result)
        self.assertIn(sys.executable, out)
        self.assertIn(".venv.erplibre/bin/python3", out)

    def test_an_import_error_is_explained(self):
        """Un ImportError à la construction rend False et nomme le python."""
        with (
            mock.patch.object(textual_setup, "ensure", return_value=True),
            mock.patch.object(scss_tui, "build_app", side_effect=ImportError),
        ):
            result, out = self.run_on_terminal(
                scss_tui.run_tui, [scss_finding()]
            )
        self.assertFalse(result)
        self.assertIn("Textual is missing", out)
        self.assertIn(sys.executable, out)


# ----------------------------------------------------------- COW reset ----


class TestResetScreen(TuiCase):
    """La liste, les deux vues et « c » de l'écran de réinitialisation."""

    def two_findings(self):
        return [
            cow_finding(),
            cow_finding(
                cow={"id": 4102, "key": "", "website_id": 3},
                module=None,
                broken=[],
            ),
        ]

    def test_each_row_shows_key_weight_and_broken_count(self):
        """Une ligne par copie ; sans clé, l'id tient lieu de nom."""
        seen = self.drive(reset_tui.build_app(self.two_findings(), "demo_db"))
        self.assertEqual(
            seen["rows"],
            [
                ["demo_website.page_demo", "+2/-1", "1"],
                ["4102", "—", "0"],
            ],
        )

    def test_the_screen_opens_on_the_cli_diff(self):
        """La vue de départ est le diff de la ligne de commande."""
        cow, module, _broken = cow_finding()
        seen = self.drive(reset_tui.build_app([cow_finding()], "demo_db"))
        self.assertEqual(
            seen["content"], reset.render_diff(module, cow, indent="  ")
        )
        self.assertIn("website=2", seen["head"])
        self.assertIn("what the copy holds", seen["head"])

    def test_space_shows_the_failing_children(self):
        """L'espace passe à la liste des enfants qui ne s'ancrent plus."""
        seen = self.drive(
            reset_tui.build_app([cow_finding()], "demo_db"), "space"
        )
        self.assertEqual(seen["content"], reset.render_broken(*cow_finding()))
        self.assertIn("why it breaks", seen["head"])

    def test_a_copy_without_module_twin_says_there_is_nothing_to_reset(self):
        """Sans jumelle module, le diff laisse place à une phrase claire."""
        seen = self.drive(
            reset_tui.build_app(self.two_findings(), "demo_db"), "down"
        )
        self.assertEqual(seen["index"], 1)
        self.assertIn("No module view carries this key", seen["content"])

    def test_c_copies_the_command_for_the_highlighted_key(self):
        """« c » copie la commande exacte, base et clé de la ligne choisie."""
        findings = [
            cow_finding(),
            cow_finding(cow={"id": 4103, "key": "demo_website.other"}),
        ]
        seen = self.drive(
            reset_tui.build_app(findings, "demo_db"), "down", "c"
        )
        self.assertEqual(
            seen["copied"],
            [
                "./script/odoo/migration/reset_stale_cow_views.py"
                " -d demo_db --reset demo_website.other --apply"
            ],
        )
        self.assertEqual(seen["notes"], ["Reset command copied."])

    def test_a_refused_clipboard_shows_the_command_instead(self):
        """Presse-papier refusé : la commande s'affiche en notification."""
        app = reset_tui.build_app([cow_finding()], "demo_db")
        refuse = mock.Mock(side_effect=RuntimeError("no clipboard"))
        seen = self.drive(app, "c", clipboard=refuse)
        refuse.assert_called_once()
        self.assertEqual(len(seen["notes"]), 1)
        self.assertIn("--reset demo_website.page_demo", seen["notes"][0])

    @unittest.expectedFailure
    def test_the_header_shows_which_view_is_on_screen(self):
        """Défaut : l'étiquette « [what the copy holds] » est effacée.

        Le `Static` de l'en-tête lit les crochets comme du balisage : l'écran
        affiché ne dit plus si l'on regarde le diff ou la raison.
        """
        seen = self.drive(reset_tui.build_app([cow_finding()], "demo_db"))
        self.assertIn("what the copy holds", seen["head_shown"])

    @unittest.expectedFailure
    def test_the_failing_xpath_is_shown_whole(self):
        """Défaut : le prédicat de l'xpath en échec disparaît à l'écran.

        `render_broken` écrit « //section[@id='demo_anchor'] », mais le
        `Static` affiche « //section » : le prédicat, qui dit QUEL ancrage
        manque, est lu comme une balise et effacé.
        """
        seen = self.drive(
            reset_tui.build_app([cow_finding()], "demo_db"), "space"
        )
        self.assertIn("//section[@id='demo_anchor']", seen["content_shown"])


class TestResetRunTui(TuiCase):
    """Les chemins de `reset_stale_cow_tui.run_tui` que le refus ne couvre pas."""

    def test_a_terminal_gets_the_app_for_this_database(self):
        """Sur un terminal, l'écran est construit pour la base donnée."""
        with mock.patch.object(textual_setup, "ensure", return_value=True):
            app, _out = self.run_on_terminal(
                reset_tui.run_tui, [cow_finding()], "demo_db", run_app=False
            )
        self.assertEqual(type(app).__name__, "StaleCowApp")
        self.assertEqual(app.database, "demo_db")

    def test_the_app_is_run_by_default(self):
        """Sans `run_app=False`, l'écran est lancé et True est rendu."""
        fake = mock.Mock()
        with (
            mock.patch.object(textual_setup, "ensure", return_value=True),
            mock.patch.object(reset_tui, "build_app", return_value=fake),
        ):
            result, _out = self.run_on_terminal(
                reset_tui.run_tui, [cow_finding()], "demo_db"
            )
        self.assertIs(result, True)
        fake.run.assert_called_once_with()

    def test_outside_the_venv_points_at_the_venv(self):
        """Hors venv et sans Textual, le conseil nomme le venv."""
        with (
            mock.patch.object(textual_setup, "available", return_value=False),
            mock.patch.object(textual_setup, "in_venv", return_value=False),
            mock.patch.object(textual_setup, "ensure", return_value=False),
        ):
            result, out = self.run_on_terminal(
                reset_tui.run_tui, [cow_finding()], "demo_db"
            )
        self.assertFalse(result)
        self.assertIn(".venv.erplibre/bin/python3", out)

    def test_an_import_error_is_explained(self):
        """Un ImportError à la construction rend False, et le dit."""
        with (
            mock.patch.object(textual_setup, "ensure", return_value=True),
            mock.patch.object(reset_tui, "build_app", side_effect=ImportError),
        ):
            result, out = self.run_on_terminal(
                reset_tui.run_tui, [cow_finding()], "demo_db"
            )
        self.assertFalse(result)
        self.assertIn("Textual is missing", out)


class TestResetToolOpensTheScreen(TuiCase):
    """`reset_stale_cow_views.py --tui` ouvre l'écran sur ce qu'il a trouvé."""

    def run_main(self, *argv):
        findings = [cow_finding()]
        with (
            mock.patch.object(
                sys, "argv", ["reset_stale_cow_views.py", *argv]
            ),
            mock.patch.object(reset, "analyse", return_value=findings),
            mock.patch.object(reset, "reset") as write,
            mock.patch.object(reset, "backup") as save,
            mock.patch.object(
                reset_tui, "run_tui", return_value=True
            ) as screen,
            redirect_stdout(io.StringIO()),
        ):
            code = reset.main()
        write.assert_not_called()
        save.assert_not_called()
        return code, screen, findings

    def test_tui_with_a_dry_reset_opens_the_screen(self):
        """`--tui --reset all` sans `--apply` ouvre l'écran, n'écrit rien."""
        code, screen, findings = self.run_main(
            "-d", "demo_db", "--tui", "--reset", "all"
        )
        screen.assert_called_once_with(findings, "demo_db")
        self.assertEqual(code, 0)

    @unittest.expectedFailure
    def test_tui_alone_opens_the_screen(self):
        """Défaut : `--tui` seul n'ouvre jamais l'écran.

        `main` sort par « Nothing changed » dès que `--reset` manque, AVANT
        le bloc `--tui`. Or l'option 4 du menu d'erreur de la migration lance
        précisément `reset_stale_cow_views.py -d <base> --tui` : l'écran
        promis ne s'ouvre pas, seul le rapport texte défile.
        """
        _code, screen, findings = self.run_main("-d", "demo_db", "--tui")
        screen.assert_called_once_with(findings, "demo_db")


# ----------------------------------------------------------- COW drift ----


class TestDriftScreen(TuiCase):
    """La liste, les deux vues et « c » de l'écran de dérive COW."""

    def test_each_row_shows_key_and_weight(self):
        """Une ligne par copie ; sans jumelle, le poids est « — »."""
        findings = [
            drift_finding(),
            drift_finding(id=3102, key="", module_id=None),
        ]
        seen = self.drive(drift_tui.build_app(findings))
        self.assertEqual(
            seen["rows"],
            [["demo_website.layout_demo", "+1/-0"], ["3102", "—"]],
        )

    def test_a_long_key_is_cut_to_the_column(self):
        """La clé est tronquée à 28 caractères dans la liste."""
        key = "demo_website." + "k" * 40
        seen = self.drive(drift_tui.build_app([drift_finding(key=key)]))
        self.assertEqual(seen["rows"][0][0], key[:28])

    def test_space_switches_between_diff_and_declarations(self):
        """L'espace passe du diff aux déclarations, et l'en-tête le dit."""
        finding = drift_finding()
        first = self.drive(drift_tui.build_app([finding]))
        self.assertEqual(first["content"], cow_drift.render_diff(finding))
        self.assertIn("what the copy changed", first["head"])
        second = self.drive(drift_tui.build_app([finding]), "space")
        self.assertEqual(second["content"], cow_drift.render_shape(finding))
        self.assertIn("declarations", second["head"])

    def test_moving_down_shows_the_second_copy(self):
        """Descendre d'une ligne affiche la copie de cette ligne."""
        findings = [drift_finding(), drift_finding(id=3102, key="demo.b")]
        seen = self.drive(drift_tui.build_app(findings), "down")
        self.assertEqual(seen["index"], 1)
        self.assertIn("id=3102", seen["head"])

    def test_c_copies_the_view_on_screen(self):
        """« c » copie le texte de la vue affichée, déclarations comprises."""
        finding = drift_finding()
        seen = self.drive(drift_tui.build_app([finding]), "space", "c")
        self.assertEqual(seen["copied"], [cow_drift.render_shape(finding)])
        self.assertEqual(seen["notes"], ["Copied."])

    def test_a_long_copy_keeps_its_end(self):
        """Au-delà de 100 000 caractères, la copie garde la FIN du diff."""
        finding = drift_finding(
            copy_arch="<t>\n"
            + "\n".join(f"<p>{i}</p>" for i in range(20000))
            + "\n</t>"
        )
        # L'action est appelée sans monter l'écran : afficher 20 000 lignes
        # dans un Static coûte des secondes et ne prouve rien ici.
        app = drift_tui.build_app([finding])
        copied = []
        app.copy_to_clipboard = copied.append
        app.notify = mock.Mock()
        app.action_copy()
        full = cow_drift.render_diff(finding)
        self.assertGreater(len(full), 100_000)
        self.assertEqual(copied, [full[-100_000:]])

    def test_c_on_an_empty_list_does_nothing(self):
        """Sur une liste vide, « c » ne copie rien et ne lève rien."""
        seen = self.drive(drift_tui.build_app([]), "c")
        self.assertEqual(seen["copied"], [])
        self.assertEqual(seen["rows"], [])

    @unittest.expectedFailure
    def test_the_header_shows_which_view_is_on_screen(self):
        """Défaut : l'en-tête affiché perd « [what the copy changed] ».

        Le docstring du module promet que l'en-tête dit TOUJOURS quelle vue
        est montrée ; le `Static` efface les crochets comme une balise.
        """
        seen = self.drive(drift_tui.build_app([drift_finding()]))
        self.assertIn("what the copy changed", seen["head_shown"])

    @unittest.expectedFailure
    def test_a_bracketed_text_in_the_copy_survives_on_screen(self):
        """Défaut : un texte entre crochets dans la copie est effacé.

        Une page faite dans l'éditeur porte le texte de l'utilisateur :
        « [demo] » y est lu comme une balise Textual et n'apparaît pas dans
        le diff affiché.
        """
        finding = drift_finding(copy_arch="<t>\n  <p>[demo]</p>\n</t>")
        seen = self.drive(drift_tui.build_app([finding]))
        self.assertIn("[demo]", seen["content_shown"])


class TestDriftRunTui(TuiCase):
    """Les chemins de `cow_drift_tui.run_tui` que le refus ne couvre pas."""

    def test_the_app_is_run_by_default(self):
        """Sans `run_app=False`, l'écran est lancé et True est rendu."""
        fake = mock.Mock()
        with (
            mock.patch.object(textual_setup, "ensure", return_value=True),
            mock.patch.object(drift_tui, "build_app", return_value=fake),
        ):
            result, _out = self.run_on_terminal(
                drift_tui.run_tui, [drift_finding()]
            )
        self.assertIs(result, True)
        fake.run.assert_called_once_with()

    def test_declined_install_refuses_without_building(self):
        """Textual absent et non installé : False, écran jamais construit."""
        with (
            mock.patch.object(textual_setup, "available", return_value=False),
            mock.patch.object(textual_setup, "in_venv", return_value=False),
            mock.patch.object(textual_setup, "ensure", return_value=False),
            mock.patch.object(drift_tui, "build_app") as build,
        ):
            result, out = self.run_on_terminal(
                drift_tui.run_tui, [drift_finding()]
            )
        self.assertFalse(result)
        build.assert_not_called()
        self.assertIn(".venv.erplibre/bin/python3", out)

    def test_an_import_error_points_at_the_venv(self):
        """Un ImportError à la construction nomme le venv à utiliser."""
        with (
            mock.patch.object(textual_setup, "ensure", return_value=True),
            mock.patch.object(drift_tui, "build_app", side_effect=ImportError),
        ):
            result, out = self.run_on_terminal(
                drift_tui.run_tui, [drift_finding()]
            )
        self.assertFalse(result)
        self.assertIn(sys.executable, out)
        self.assertIn(".venv.erplibre/bin/python3", out)


if __name__ == "__main__":
    unittest.main()
