#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""La reprise du thème du site d'une version à l'autre.

Le plan de palette (12-13 nommée, 14+ numérotée), les réglages du thème
et la correspondance des en-têtes retirés en 17, le dépôt des vues de copie
de la 14 par le correctif de palier 14 → 15, la vérification que le bundle
du site charge ce qui est écrit, et la section du rapport. Les couleurs et
les URL de copie sont inventées.
"""

import ast
import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.append(RACINE)
sys.path.insert(0, os.path.join(RACINE, "script", "odoo", "migration"))

import report_migration as report  # noqa: E402
import theme_palette_repair as repair  # noqa: E402

CORRECTIF = os.path.join(
    RACINE,
    "script",
    "odoo",
    "migration",
    "fix_migration_odoo140_to_odoo150.sql",
)

# Palette 12-13 inventée : primary pour boutons et liens, alpha à part.
PALETTE_12 = {
    "alpha": "#a1b2c3",
    "beta": "#112233",
    "primary": "#0a7f5e",
    "menu": "#e9e4d0",
}
# Palette 14 inventée, déjà numérotée.
PALETTE_14 = {
    "o-color-1": "#7A1F1F",
    "o-color-2": "#9C9A90",
    "o-color-3": "#B07D3A",
    "o-color-4": "#101010",
    "o-color-5": "#101010",
}


class TestPlanFromTwelve(unittest.TestCase):
    def test_primary_takes_the_first_colour_without_alpha_classes(self):
        plan = report.theme_plan(PALETTE_12, alpha_used=False)
        self.assertEqual(plan["o-color-1"], "#0a7f5e")
        self.assertEqual(plan["o-color-2"], "#112233")

    def test_alpha_keeps_the_first_colour_when_pages_use_it(self):
        plan = report.theme_plan(PALETTE_12, alpha_used=True)
        self.assertEqual(plan["o-color-1"], "#a1b2c3")
        # o-color-2 est pris par beta : primary va au premier libre.
        self.assertEqual(plan["o-color-3"], "#0a7f5e")
        self.assertNotIn("o-color-4", plan)

    def test_no_free_slot_leaves_primary_out(self):
        pleine = {
            "alpha": "#010101",
            "beta": "#020202",
            "gamma": "#030303",
            "epsilon": "#050505",
            "primary": "#0a0a0a",
        }
        plan = report.theme_plan(pleine, alpha_used=True)
        self.assertNotIn("#0a0a0a", plan.values())

    def test_a_menu_colour_without_preset_goes_to_custom(self):
        plan = report.theme_plan(PALETTE_12, target_version="18.0")
        self.assertEqual(plan["menu-custom"], "#e9e4d0")
        self.assertNotIn("menu", plan)

    def test_fourteen_reads_a_free_colour_in_the_zone_itself(self):
        plan = report.theme_plan(PALETTE_12, target_version="14.0")
        self.assertEqual(plan["menu"], "#e9e4d0")
        self.assertNotIn("menu-custom", plan)

    def test_a_menu_colour_of_the_palette_takes_its_preset(self):
        plan = report.theme_plan(
            {"alpha": "#a1b2c3", "beta": "#112233", "menu": "#112233"}
        )
        self.assertEqual(plan["menu"], "3")

    def test_no_footer_setting_keeps_the_footer_light(self):
        self.assertEqual(report.theme_plan(PALETTE_12)["footer"], "1")
        avec = dict(PALETTE_12, footer="#112233")
        self.assertEqual(report.theme_plan(avec)["footer"], "3")

    def test_an_empty_palette_gives_an_empty_plan(self):
        self.assertEqual(report.theme_plan({}), {})


class TestPlanFromFourteen(unittest.TestCase):
    def test_numbered_colours_pass_as_they_are(self):
        plan = report.theme_plan(PALETTE_14, target_version="15.0")
        self.assertEqual(plan, PALETTE_14)

    def test_no_footer_default_is_forced_on_a_numbered_palette(self):
        self.assertNotIn("footer", report.theme_plan(PALETTE_14))

    def test_zones_follow_the_target(self):
        source = dict(PALETTE_14, menu="#445566", footer="2")
        plan = report.theme_plan(source, target_version="16.0")
        self.assertEqual(plan["menu-custom"], "#445566")
        self.assertEqual(plan["footer"], "2")


class TestThemeSettings(unittest.TestCase):
    VALEURS = {
        "logo-height": "7rem",
        "header-template": "'centered_logo'",
        "footer-template": "'links'",
        "google-local-fonts": "('Font': 4)",
        "color-palettes-name": "'x'",
    }

    def test_a_removed_header_takes_its_seventeen_equivalent(self):
        plan = report.values_plan(self.VALEURS, "17.0")
        self.assertEqual(plan["header-template"], "'default'")
        self.assertEqual(plan["footer-template"], "'links'")
        self.assertEqual(plan["logo-height"], "7rem")

    def test_before_seventeen_the_header_keeps_its_name(self):
        plan = report.values_plan(self.VALEURS, "16.0")
        self.assertEqual(plan["header-template"], "'centered_logo'")

    def test_settings_with_side_effects_are_not_replayed(self):
        plan = report.values_plan(self.VALEURS, "18.0")
        self.assertNotIn("google-local-fonts", plan)
        self.assertNotIn("color-palettes-name", plan)

    def test_every_removed_header_maps_to_a_seventeen_header(self):
        seventeen = {
            "default", "hamburger", "stretch", "vertical", "search",
            "sales_one", "sales_two", "sales_three", "sales_four",
            "sidebar", "boxed",
        }  # fmt: skip
        for ancien, nouveau in report.HEADER_TEMPLATES_17.items():
            self.assertIn(nouveau, seventeen, ancien)
        self.assertEqual(report.header_template_17("boxed"), "boxed")

    def test_the_settings_file_is_read_line_by_line(self):
        texte = (
            "$o-user-website-values: map-merge($o-user-website-values,"
            " o-map-omit((\n"
            "    'logo-height': 7rem,\n"
            "    'header-template': 'centered_logo',\n"
            "    'font': null,\n"
            "    // -- hook --\n)));"
        )
        self.assertEqual(
            dict(report.RE_SCSS_VALUE.findall(texte)),
            {
                "logo-height": "7rem",
                "header-template": "'centered_logo'",
                "font": "null",
            },
        )

    def test_settings_are_only_read_from_a_fourteen_source(self):
        with mock.patch.object(
            report, "read_palette", return_value={}
        ), mock.patch.object(
            report, "read_user_values", return_value={"logo-height": "7rem"}
        ) as lire:
            douze = report.source_theme("s", {}, "12.0", "18.0")
            quatorze = report.source_theme("s", {}, "14.0", "18.0")
        self.assertEqual(douze["values_plan"], {})
        self.assertEqual(quatorze["values_plan"], {"logo-height": "7rem"})
        lire.assert_called_once()


class TestTheScript(unittest.TestCase):
    def script(self):
        return report.THEME_SCRIPT % {"data": "{}"}

    def test_it_stays_formattable_and_valid_python(self):
        ast.parse(self.script())

    def test_fourteen_copies_get_their_rule_before_writing(self):
        script = report.THEME_SCRIPT
        self.assertIn('Param.get_param(data["stash_key"])', script)
        self.assertIn('"directive": "replace"', script)
        self.assertLess(
            script.index("reprendre_vues(IrAsset, sites)\n"),
            script.index("Assets.make_scss_customization(url, plan)"),
        )

    def test_a_moved_copy_keeps_its_content(self):
        script = report.THEME_SCRIPT
        corps = script.split("def normaliser(", 1)[1].split("\ndef ", 1)[0]
        # Le contenu est lu avant la suppression, réécrit après.
        self.assertLess(
            corps.index("reprise = contenu("), corps.index("perimees.unlink()")
        )
        self.assertLess(
            corps.index("perimees.unlink()"), corps.index("Site.save_asset(")
        )

    def test_the_loaded_bundle_is_read_after_the_commit(self):
        script = report.THEME_SCRIPT
        principal = script.split("def principal(", 1)[1]
        self.assertLess(
            principal.index("env.cr.commit()"),
            principal.index("verifier(Assets, site, ecrits)"),
        )
        self.assertIn("_get_asset_paths(", script)

    def test_the_settings_are_written_before_the_palette(self):
        script = report.THEME_SCRIPT
        self.assertLess(
            script.index('(data["values_url"], data["values"], "values")'),
            script.index('(data["url"], data["plan"], "palette")'),
        )

    def test_apply_theme_sends_both_files(self):
        fait = mock.Mock(stdout='ERPLIBRE_THEME {"palette": true}\n')
        with mock.patch.object(
            report, "shell_argv", return_value=["x"]
        ), mock.patch.object(
            report.subprocess, "run", return_value=fait
        ) as run:
            report.apply_theme(
                "db", "15.0", {"o-color-1": "#010203"}, {}, values={"a": "1"}
            )
        envoye = run.call_args.kwargs["input"]
        self.assertIn(report.USER_VALUES_URL, envoye)
        self.assertIn(report.VIEW_ASSETS_KEY, envoye)


class _Enregistrements(list):
    """Un recordset minimal : liste vraie si non vide, tranches, filtres."""

    def __getitem__(self, cle):
        rendu = list.__getitem__(self, cle)
        return _Enregistrements(rendu) if isinstance(cle, slice) else rendu

    def filtered(self, fonction):
        return _Enregistrements(e for e in self if fonction(e))

    def __getattr__(self, champ):
        # Un champ se lit sur le premier enregistrement, comme sur un
        # recordset d'un seul élément.
        return getattr(self[0], champ) if self else False


class _Site:
    def __init__(self, ident):
        self.id = ident


class _Piece:
    def __init__(self, url, website_id, datas):
        self.url, self.website_id, self.datas = url, website_id, datas


def _correspond(enregistrement, domaine):
    for champ, operateur, valeur in (d for d in domaine if d != "|"):
        actuelle = getattr(enregistrement, champ)
        if operateur == "=" and actuelle != valeur:
            return False
        if operateur == "in" and actuelle not in valeur:
            return False
    return True


class _Modele:
    _fields = {"website_id": None}

    def __init__(self, lignes=()):
        self.lignes = list(lignes)
        self.crees = []

    def sudo(self):
        return self

    def search(self, domaine, order=None, limit=None):
        trouves = [
            ligne for ligne in self.lignes if _correspond(ligne, domaine)
        ]
        trouves.sort(key=lambda ligne: ligne.website_id is False)
        return _Enregistrements(trouves[:limit] if limit else trouves)

    def _get_related_bundle(self, cible, racine):
        return racine

    def create(self, valeurs):
        self.crees.append(valeurs)
        return valeurs


class _Parametres:
    def __init__(self, valeur):
        self.valeur = valeur

    def sudo(self):
        return self

    def get_param(self, cle):
        return self.valeur

    def set_param(self, cle, valeur):
        self.valeur = valeur


class _Curseur:
    @staticmethod
    def savepoint():
        return contextlib.nullcontext()


class _Env(dict):
    cr = _Curseur()


class TestTheFourteenCopiesInTheShell(unittest.TestCase):
    """reprendre_vues exécuté avec un faux environnement Odoo."""

    CARTE = report.THEME_OPTIONS_PREFIX + "colors/palette_inventee.scss"
    FICHIER = "/website/static/src/js/fichier_invente.js"

    def executer(self, entrees, pieces, regles=(), declares=()):
        import base64
        import json

        params = _Parametres(json.dumps(entrees))
        IrAsset = _Modele(regles)
        env = _Env(
            {
                "ir.config_parameter": params,
                "ir.attachment": _Modele(
                    _Piece(u, w, base64.b64encode(b"x")) for u, w in pieces
                ),
            }
        )
        espace = {"env": env}
        donnees = {
            "stash_key": report.VIEW_ASSETS_KEY,
            "maps_prefix": report.THEME_OPTIONS_PREFIX,
        }
        with redirect_stdout(io.StringIO()):
            exec(report.THEME_SCRIPT % {"data": json.dumps(donnees)}, espace)
        espace["declares"] = lambda site: set(declares)
        espace["reprendre_vues"](
            IrAsset, _Enregistrements([_Site(1), _Site(2)])
        )
        return espace["resultat"]["assets"], IrAsset.crees, params.valeur

    def test_two_websites_sharing_a_copy_url_each_get_their_rule(self):
        chemin = "/copie.custom.web.assets_common.scss"
        regle_site_1 = mock.Mock(
            path=chemin, directive="replace", website_id=1
        )
        etats, crees, reste = self.executer(
            [
                {"path": chemin, "target": self.CARTE, "website_id": 1},
                {"path": chemin, "target": self.CARTE, "website_id": 2},
            ],
            [(chemin, 1), (chemin, 2)],
            regles=[regle_site_1],
        )
        self.assertEqual([e for _, e in etats], ["exists", "created"])
        self.assertEqual(crees[0]["website_id"], 2)
        self.assertTrue(crees[0]["active"])
        self.assertFalse(reste)

    def test_a_whole_file_copy_gets_an_inactive_rule(self):
        chemin = "/fichier.custom.web.assets_frontend.js"
        etats, crees, _ = self.executer(
            [{"path": chemin, "target": self.FICHIER, "website_id": 1}],
            [(chemin, 1)],
            declares={self.FICHIER.lstrip("/")},
        )
        self.assertFalse(crees[0]["active"])
        self.assertIn("inactive", etats[0][1])

    def test_a_copy_whose_target_left_the_bundle_gets_no_rule(self):
        chemin = "/fichier.custom.web.assets_frontend.js"
        etats, crees, _ = self.executer(
            [{"path": chemin, "target": self.FICHIER, "website_id": 1}],
            [(chemin, 1)],
        )
        self.assertEqual(crees, [])
        self.assertTrue(etats[0][1].startswith("not carried"))

    def test_an_entry_in_error_stays_in_the_stash(self):
        chemin = "/copie.custom.web.assets_common.scss"
        entree = {"path": chemin, "target": self.CARTE, "website_id": 1}
        with mock.patch.object(
            _Modele, "create", side_effect=RuntimeError("cible introuvable")
        ):
            etats, _, reste = self.executer([entree], [(chemin, 1)])
        self.assertTrue(etats[0][1].startswith("error"))
        self.assertEqual(json.loads(reste), [entree])

    def test_the_attachment_of_another_website_is_never_read(self):
        chemin = "/copie.custom.web.assets_common.scss"
        etats, crees, _ = self.executer(
            [{"path": chemin, "target": self.CARTE, "website_id": 2}],
            [(chemin, 1)],
        )
        self.assertEqual(etats, [[chemin, "missing"]])
        self.assertEqual(crees, [])


class TestTheVerdict(unittest.TestCase):
    def verdict(self, charge):
        sortie = io.StringIO()
        with redirect_stdout(sortie):
            code = report.report_theme_result("db", {"loaded": charge})
        return code, sortie.getvalue()

    def test_a_loaded_palette_is_announced(self):
        code, texte = self.verdict(
            {report.PALETTE_URL: {"ok": True, "declared": True, "missing": []}}
        )
        self.assertEqual(code, 0)
        self.assertIn("✅", texte)

    def test_a_palette_the_bundle_ignores_is_a_failure(self):
        code, texte = self.verdict(
            {
                report.PALETTE_URL: {
                    "ok": False,
                    "declared": False,
                    "missing": [],
                    "path": "/copie.custom.x.scss",
                }
            }
        )
        self.assertEqual(code, 2)
        self.assertIn("/copie.custom.x.scss", texte)
        self.assertNotIn("✅", texte)

    def test_a_missing_setting_is_named(self):
        code, texte = self.verdict(
            {
                report.PALETTE_URL: {
                    "ok": False,
                    "declared": True,
                    "missing": ["o-color-1"],
                }
            }
        )
        self.assertEqual(code, 2)
        self.assertIn("o-color-1", texte)


class TestTheRepairRuns(unittest.TestCase):
    def lancer(self, plan, en_attente, rendu):
        theme = {"plan": plan, "values_plan": {}}
        with mock.patch.object(
            report, "database_version", return_value="16.0"
        ), mock.patch.object(
            report, "read_settings", return_value={}
        ), mock.patch.object(
            report, "source_theme", return_value=theme
        ), mock.patch.object(
            report, "theme_pending", return_value=en_attente
        ), mock.patch.object(
            report, "apply_theme", return_value=rendu
        ) as apply_theme, redirect_stdout(
            io.StringIO()
        ):
            code = repair.repair("src", "db", apply=True)
        return code, apply_theme

    def test_pending_copies_run_the_shell_without_a_palette(self):
        code, apply_theme = self.lancer({}, True, {"loaded": {}})
        self.assertEqual(code, 1)
        apply_theme.assert_called_once()

    def test_nothing_pending_and_no_palette_does_nothing(self):
        code, apply_theme = self.lancer({}, False, None)
        self.assertEqual(code, 0)
        apply_theme.assert_not_called()

    def test_a_palette_not_loaded_is_a_failure(self):
        rendu = {
            "loaded": {
                report.PALETTE_URL: {
                    "ok": False,
                    "declared": False,
                    "missing": [],
                }
            }
        }
        code, _ = self.lancer({"o-color-1": "#010203"}, False, rendu)
        self.assertEqual(code, 2)


class TestTheFourteenViews(unittest.TestCase):
    """Le correctif 14 → 15, passé par psql à une petite base inventée :
    chaque vue de copie de l'éditeur devient une entrée du paramètre que
    theme_palette_repair relit en 15."""

    BASE = f"tmp_fix_140_150_views_{os.getpid()}"
    ARCH = (
        '<data inherit_id="website._assets_primary_variables">'
        "<xpath expr=\"//link[@href='/website/static/a/palette.scss']\""
        ' position="attributes"><attribute name="href">'
        "/website/static/a/palette.custom.web.assets_common.scss"
        "</attribute></xpath></data>"
    )
    ARCH_JS = (
        "<data><xpath expr=\"//script[@src='/website/static/a/code.js']\""
        ' position="attributes"><attribute name="src">'
        "/website/static/a/code.custom.web.assets_frontend_lazy.js"
        "</attribute></xpath></data>"
    )

    @classmethod
    def setUpClass(cls):
        import shutil

        if not shutil.which("psql") or not shutil.which("createdb"):
            raise unittest.SkipTest("PostgreSQL absent")
        subprocess.run(["dropdb", "-w", "--if-exists", cls.BASE], capture_output=True)
        if subprocess.run(["createdb", "-w", cls.BASE], capture_output=True).returncode:
            raise unittest.SkipTest("createdb impossible")

    @classmethod
    def tearDownClass(cls):
        subprocess.run(["dropdb", "-w", "--if-exists", cls.BASE], capture_output=True)

    def psql(self, *args):
        fait = subprocess.run(
            ["psql", "-X", "-w", "-q", "-v", "ON_ERROR_STOP=1", "-d", self.BASE, *args],
            capture_output=True,
            text=True,
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        return fait.stdout.strip()

    def setUp(self):
        self.psql(
            "-c",
            "DROP TABLE IF EXISTS ir_module_module, ir_model_data,"
            " ir_ui_view, ir_config_parameter, ir_asset;"
            " CREATE TABLE ir_module_module (id serial PRIMARY KEY,"
            " name varchar, state varchar);"
            " CREATE TABLE ir_model_data (id serial PRIMARY KEY,"
            " model varchar, res_id integer);"
            " CREATE TABLE ir_ui_view (id serial PRIMARY KEY, key varchar,"
            " arch_db text, active boolean, website_id integer);"
            " CREATE TABLE ir_config_parameter (id serial PRIMARY KEY,"
            " key varchar UNIQUE, value text, create_date timestamp,"
            " write_date timestamp)",
        )

    def vue(self, cle, arch, website_id="NULL", active="true"):
        arch = arch.replace("'", "''")
        self.psql(
            "-c",
            "INSERT INTO ir_ui_view (key, arch_db, active, website_id)"
            f" VALUES ('{cle}', '{arch}', {active}, {website_id})",
        )

    def copies(self):
        self.psql("-f", CORRECTIF)
        valeur = self.psql(
            "-tAc",
            "SELECT value FROM ir_config_parameter"
            f" WHERE key = '{report.VIEW_ASSETS_KEY}'",
        )
        return json.loads(valeur) if valeur else []

    def test_each_copy_view_gives_its_path_and_target(self):
        self.vue("web_editor.scss_a", self.ARCH, website_id=1)
        self.vue("web_editor.js_b", self.ARCH_JS)
        self.assertEqual(
            self.copies(),
            [
                {
                    "path": "/website/static/a/palette.custom"
                    ".web.assets_common.scss",
                    "target": "/website/static/a/palette.scss",
                    "website_id": 1,
                },
                {
                    "path": "/website/static/a/code.custom"
                    ".web.assets_frontend_lazy.js",
                    "target": "/website/static/a/code.js",
                    "website_id": False,
                },
            ],
        )

    def test_a_view_that_is_not_a_copy_is_ignored(self):
        self.vue(
            "web_editor.js_c",
            '<data><xpath expr="//script" position="after"/>.custom.</data>',
        )
        self.vue("web_editor.scss_d", self.ARCH, active="false")
        self.assertEqual(self.copies(), [])

    def test_the_parameter_is_only_written_on_a_fourteen_schema(self):
        self.vue("web_editor.scss_a", self.ARCH)
        self.psql("-c", "CREATE TABLE ir_asset (id serial PRIMARY KEY)")
        self.assertEqual(self.copies(), [])

    def test_a_second_pass_replaces_the_parameter(self):
        self.vue("web_editor.scss_a", self.ARCH)
        self.copies()
        self.assertEqual(len(self.copies()), 1)


class TestTheSection(unittest.TestCase):
    def test_a_source_palette_shows_the_section_even_without_a_plan(self):
        rapport = {"theme": {"source": {"delta": "#334455"}, "plan": {}}}
        sortie = report.theme_html(rapport, "Odoo 12.0", "Odoo 18.0")
        self.assertIn("background:#334455", sortie)
        self.assertIn("Odoo 18.0", sortie)

    def test_primary_is_shown_as_the_origin_of_the_first_colour(self):
        plan = report.theme_plan(PALETTE_12)
        rapport = {"theme": {"source": PALETTE_12, "plan": plan}}
        sortie = report.theme_html(rapport, "a", "b")
        self.assertIn("<small>(primary)</small>", sortie)
        # alpha, sans place dans le plan, est listée comme non reprise.
        self.assertIn("<code>alpha</code>", sortie)

    def test_settings_have_their_own_table(self):
        rapport = {
            "theme": {
                "source": PALETTE_14,
                "plan": PALETTE_14,
                "values": {"header-template": "'centered_logo'"},
                "values_plan": {"header-template": "'vertical'"},
                "target_values": {},
            }
        }
        sortie = report.theme_html(rapport, "a", "b")
        self.assertIn("&#x27;vertical&#x27;", sortie.replace("'", "&#x27;"))
        self.assertIn("header-template", sortie)

    def test_nothing_in_the_source_hides_the_section(self):
        self.assertEqual(report.theme_html({"theme": {}}, "a", "b"), "")

    def test_the_origin_of_a_zone_colour(self):
        self.assertEqual(
            report.plan_origin({"menu": "#e9e4d0"}, "menu-custom", "#e9e4d0"),
            ("menu", "#e9e4d0"),
        )
        self.assertEqual(
            report.plan_origin({"alpha": "#a1b2c3"}, "o-color-1", "#a1b2c3"),
            ("alpha", "#a1b2c3"),
        )


if __name__ == "__main__":
    unittest.main()
