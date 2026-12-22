#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Copies de site : ce que l'outillage voit, et ce qu'il refuse d'effacer.

- `hasclass()` est évaluée pour de vrai : un ancrage absent ne passe plus
  pour présent ;
- les copies retouchées (`arch_updated`) sont examinées même avec un
  `arch_fs` ;
- la trace QWeb nomme la copie par sa ligne `Node: <t t-call=...>` ;
- une copie qui porte des retouches n'est jamais réinitialisée sans
  consentement explicite, et la sauvegarde liste ce qui a été retiré ;
- `fetch` demande une langue.

Toutes les valeurs sont inventées.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.append(REPO)

from script.odoo.migration import fix_cow_render as cow  # noqa: E402
from script.odoo.migration import reset_stale_cow_views as stale  # noqa: E402
from script.odoo.migration import smoke_public_url as smoke  # noqa: E402
from script.todo import todo_i18n  # noqa: E402

ARCH_MODULE = (
    "<t t-name='demo.registration'>"
    "<div class='o_demo_box'>"
    "<div class='o_demo_price_range col'><span t-out='price'/></div>"
    "<a t-if='event.can_register' href='/register'>Register</a>"
    "</div></t>"
)
# Copie figée sur une version d'avant : l'élément à classe a disparu, la
# directive porte son ancien nom.
ARCH_COPIE_VIEILLIE = (
    "<t t-name='demo.registration'>"
    "<div class='o_demo_box'>"
    "<a t-if='event.can_register' href='/register'>Register</a>"
    "<span t-raw='price'/>"
    "</div></t>"
)
# Même copie, retouchée : une condition et un texte ajoutés.
ARCH_COPIE_RETOUCHEE = (
    "<t t-name='demo.registration'>"
    "<div class='o_demo_box o_demo_dark'>"
    "<a t-if='event.can_register and show_cta' href='/register'>Register</a>"
    "<p>Bring your own lantern</p>"
    "</div></t>"
)


class EnAnglais(unittest.TestCase):
    def setUp(self):
        self.addCleanup(
            setattr, todo_i18n, "_current_lang", todo_i18n._current_lang
        )
        todo_i18n._current_lang = "en"


class TestHasclass(unittest.TestCase):
    def test_a_class_xpath_is_found_where_it_is(self):
        self.assertTrue(
            cow.locates(ARCH_MODULE, "//div[hasclass('o_demo_price_range')]")
        )

    def test_a_class_xpath_is_missing_where_it_is_not(self):
        # Avant l'enregistrement : erreur d'évaluation, comptée « trouvé ».
        self.assertFalse(
            cow.locates(
                ARCH_COPIE_VIEILLIE, "//div[hasclass('o_demo_price_range')]"
            )
        )

    def test_every_class_is_required(self):
        self.assertTrue(
            cow.locates(
                ARCH_MODULE, "//div[hasclass('o_demo_price_range', 'col')]"
            )
        )
        self.assertFalse(
            cow.locates(
                ARCH_MODULE, "//div[hasclass('o_demo_price_range', 'x')]"
            )
        )

    def test_registering_twice_is_harmless(self):
        self.assertTrue(cow.register_hasclass())
        self.assertTrue(cow.register_hasclass())

    def test_the_reset_tool_sees_it_too(self):
        etree = stale.require_lxml()
        self.assertFalse(
            stale.resolve(
                etree,
                ARCH_COPIE_VIEILLIE,
                "//div[hasclass('o_demo_price_range')]",
            )
        )


class Doublure(unittest.TestCase):
    def remplacer(self, module, nom, valeur):
        original = getattr(module, nom)
        setattr(module, nom, valeur)
        self.addCleanup(setattr, module, nom, original)


class TestWhichCopiesAreExamined(Doublure):
    def requetes(self, colonnes):
        vues = []

        def psql(database, sql, read_only=True):
            vues.append(sql)
            for colonne in colonnes:
                if f"column_name='{colonne}'" in sql:
                    return colonne + "\n"
            if "information_schema" in sql:
                return ""
            return "[]"

        self.remplacer(cow, "run_psql", psql)
        cow.cow_copies("db", True)
        return [r for r in vues if "FROM ir_ui_view" in r]

    def test_an_edited_copy_with_a_file_is_examined(self):
        (sql,) = self.requetes(["website_id", "arch_updated"])
        self.assertIn("OR arch_updated", sql)
        self.assertIn("coalesce(arch_fs, '') = ''", sql)

    def test_without_the_column_only_fileless_copies(self):
        (sql,) = self.requetes(["website_id"])
        self.assertNotIn("arch_updated", sql)
        self.assertIn("coalesce(arch_fs, '') = ''", sql)


class TestTheAuditIsDifferential(Doublure):
    def auditer(self, arch_jumelle, expr):
        enfant = (
            f'<data><xpath expr="{expr}" position="inside">'
            "<b>x</b></xpath></data>"
        )
        self.remplacer(cow, "arch_is_jsonb", lambda db: False)
        self.remplacer(
            cow,
            "cow_copies",
            lambda db, j: [
                {
                    "id": 7,
                    "key": "demo.registration",
                    "arch": ARCH_COPIE_VIEILLIE,
                }
            ],
        )
        self.remplacer(cow, "known_keys", lambda db: {"demo.registration"})
        self.remplacer(
            cow,
            "children_of",
            lambda db, j, ids: {7: [{"id": 8, "arch": enfant}]},
        )
        self.remplacer(
            cow,
            "module_twins",
            lambda db, j, cles: (
                {"demo.registration": arch_jumelle} if arch_jumelle else {}
            ),
        )
        return cow.audit("db")["views"]

    def test_an_anchor_the_module_has_is_reported(self):
        vues = self.auditer(
            ARCH_MODULE, "//div[hasclass('o_demo_price_range')]"
        )
        self.assertEqual(1, len(vues))
        self.assertEqual(8, vues[0]["anchors"][0]["enfant"])

    def test_an_anchor_further_up_the_chain_is_not(self):
        # Ni la copie ni la vue module ne l'ont : il vient d'un ancêtre.
        self.assertEqual([], self.auditer(ARCH_MODULE, "//header"))

    def test_without_a_module_view_the_copy_alone_decides(self):
        self.assertEqual(1, len(self.auditer(None, "//header")))

    def test_one_line_per_anchor_not_per_language(self):
        rapport = {
            "database": "db",
            "jsonb": True,
            "views": [
                {
                    "id": 7,
                    "key": "demo.registration",
                    "anchors": [
                        {"enfant": 8, "expr": "//x", "langue": "en_US"},
                        {"enfant": 8, "expr": "//x", "langue": "fr_FR"},
                    ],
                    "calls": [],
                }
            ],
        }
        texte = "\n".join(cow.render(rapport, []))
        self.assertEqual(1, texte.count("//x"))


class TestTheNodeLineNamesTheCopy(Doublure):
    TRACE = [
        "odoo.addons.base.models.ir_qweb.QWebException: Error while render",
        "Template: demo.event_page",
        "Path: /t/t/div[2]",
        'Node: <t t-call="demo.registration"/>',
    ]

    def test_the_called_template_is_read(self):
        self.assertEqual(
            ["demo.registration"],
            [c for _g, c in smoke.RE_NODE_CALL.findall(self.TRACE[3])],
        )

    def test_single_quotes_and_other_attributes(self):
        ligne = "Node: <t t-if='x' t-call='demo.other' t-lang='y'/>"
        self.assertEqual(
            ["demo.other"], [c for _g, c in smoke.RE_NODE_CALL.findall(ligne)]
        )

    def test_a_node_without_call_names_nothing(self):
        self.assertEqual(
            [], smoke.RE_NODE_CALL.findall('Node: <div t-att-class="x"/>')
        )

    def test_the_callee_is_proposed_when_only_it_has_a_copy(self):
        vu = {}

        def psql(db, sql):
            vu["sql"] = sql
            return [["demo.registration"]]

        self.remplacer(smoke, "run_psql", psql)
        self.assertEqual(
            ["demo.registration"], smoke.template_keys(self.TRACE, "db")
        )
        self.assertIn("'demo.event_page'", vu["sql"])
        self.assertIn("'demo.registration'", vu["sql"])


class TestWhatACopyCarries(unittest.TestCase):
    def test_an_aged_copy_carries_nothing(self):
        # Ce qui manque à la copie et la directive renommée ne comptent pas.
        self.assertEqual(
            [], stale.customer_edits(ARCH_COPIE_VIEILLIE, ARCH_MODULE)
        )

    def test_an_edited_copy_lists_its_edits(self):
        lignes = stale.customer_edits(ARCH_COPIE_RETOUCHEE, ARCH_MODULE)
        texte = "\n".join(lignes)
        self.assertIn("Bring your own lantern", texte)
        self.assertIn("show_cta", texte)
        self.assertIn("o_demo_dark", texte)
        self.assertEqual(3, len(lignes))

    def test_editor_attributes_are_ignored(self):
        copie = ARCH_MODULE.replace(
            "<div class='o_demo_box'>",
            "<div class='o_demo_box' data-oe-id='3' contenteditable='true'>",
        )
        self.assertEqual([], stale.customer_edits(copie, ARCH_MODULE))

    def test_an_unreadable_copy_is_not_called_clean(self):
        self.assertEqual(1, len(stale.customer_edits("<t>", ARCH_MODULE)))

    def test_each_language_against_the_same_language(self):
        fr = ARCH_MODULE.replace("Register", "Inscription")
        copie = {"arch_raw": json.dumps({"en_US": ARCH_MODULE, "fr_FR": fr})}
        module = {"arch_raw": json.dumps({"en_US": ARCH_MODULE, "fr_FR": fr})}
        self.assertEqual([], stale.copy_edits(copie, module))

    def test_an_edit_in_every_language_is_listed_once(self):
        copie = {
            "arch_raw": json.dumps(
                {"en_US": ARCH_COPIE_RETOUCHEE, "fr_FR": ARCH_COPIE_RETOUCHEE}
            )
        }
        module = {
            "arch_raw": json.dumps(
                {"en_US": ARCH_MODULE, "fr_FR": ARCH_MODULE}
            )
        }
        self.assertEqual(3, len(stale.copy_edits(copie, module)))

    def test_an_edit_in_one_language_names_it(self):
        copie = {
            "arch_raw": json.dumps(
                {"en_US": ARCH_MODULE, "fr_FR": ARCH_COPIE_RETOUCHEE}
            )
        }
        module = {
            "arch_raw": json.dumps(
                {"en_US": ARCH_MODULE, "fr_FR": ARCH_MODULE}
            )
        }
        lignes = stale.copy_edits(copie, module)
        self.assertTrue(lignes)
        self.assertTrue(all(l.startswith("[fr_FR]") for l in lignes), lignes)


class TestWhatAnEditRemoved(EnAnglais):
    def test_a_directive_comes_before_a_text(self):
        lignes = stale.customer_edits(ARCH_COPIE_RETOUCHEE, ARCH_MODULE)
        self.assertTrue(lignes[0].startswith("t-if="), lignes)
        self.assertIn("Bring your own lantern", lignes[-1])

    def test_a_hand_edited_copy_that_only_removed_is_flagged(self):
        # La copie a retiré le lien : rien d'ajouté, mais arch_updated.
        copie = ARCH_MODULE.replace(
            "<a t-if='event.can_register' href='/register'>Register</a>", ""
        )
        module = {"arch_raw": ARCH_MODULE}
        self.assertEqual([], stale.copy_edits({"arch_raw": copie}, module))
        lignes = stale.copy_edits(
            {"arch_raw": copie, "arch_updated": True}, module
        )
        self.assertEqual(1, len(lignes))
        self.assertIn("removed or moved", lignes[0])

    def test_a_copy_never_written_by_hand_stays_unflagged(self):
        copie = {"arch_raw": ARCH_COPIE_VIEILLIE, "arch_updated": False}
        self.assertEqual(
            [], stale.copy_edits(copie, {"arch_raw": ARCH_MODULE})
        )

    def test_the_column_is_read_without_failing_on_a_twelve_base(self):
        vu = {}

        def psql(db, sql):
            vu["sql"] = sql
            return "[]"

        with mock.patch.object(stale, "run_psql", psql):
            stale.fetch_views("db")
        self.assertIn("to_jsonb(v) -> 'arch_updated'", vu["sql"])


class TestNoSilentReset(EnAnglais, Doublure):
    def setUp(self):
        super().setUp()
        self.ecrit = []
        self.remplacer(
            stale, "reset", lambda db, c, m: self.ecrit.append(c["id"]) or 1
        )
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.dossier, True)

    def vues(self, arch_copie):
        copie = {
            "id": 7,
            "key": "demo.registration",
            "website_id": 1,
            "arch": arch_copie,
        }
        module = {
            "id": 3,
            "key": "demo.registration",
            "website_id": None,
            "arch": ARCH_MODULE,
        }
        return copie, module

    def appeler(self, arch_copie, overwrite=(), apply=True):
        copie, module = self.vues(arch_copie)
        config = types.SimpleNamespace(
            overwrite_edits=list(overwrite), apply=apply
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            issue = stale.reset_or_keep(
                "db", copie, module, self.dossier, config
            )
        return issue, out.getvalue()

    def test_an_edited_copy_is_kept_and_its_edits_listed(self):
        issue, texte = self.appeler(ARCH_COPIE_RETOUCHEE)
        self.assertEqual("kept", issue)
        self.assertEqual([], self.ecrit)
        self.assertIn("Bring your own lantern", texte)
        self.assertIn("--overwrite-edits demo.registration", texte)
        self.assertEqual([], os.listdir(self.dossier))

    def test_consent_resets_saves_and_lists_what_went(self):
        issue, texte = self.appeler(
            ARCH_COPIE_RETOUCHEE, overwrite=["demo.registration"]
        )
        self.assertEqual("reset", issue)
        self.assertEqual([7], self.ecrit)
        self.assertIn("Bring your own lantern", texte)
        (fichier,) = os.listdir(self.dossier)
        with open(os.path.join(self.dossier, fichier), encoding="utf-8") as fh:
            sauvegarde = json.load(fh)
        self.assertEqual(ARCH_COPIE_RETOUCHEE, sauvegarde["arch_db"])
        self.assertEqual(3, len(sauvegarde["removed_edits"]))

    def test_all_is_consent_for_every_key(self):
        issue, _ = self.appeler(ARCH_COPIE_RETOUCHEE, overwrite=["all"])
        self.assertEqual("reset", issue)

    def test_an_aged_copy_is_reset_without_asking(self):
        issue, _ = self.appeler(ARCH_COPIE_VIEILLIE)
        self.assertEqual("reset", issue)
        self.assertEqual([7], self.ecrit)

    def test_every_language_is_saved(self):
        copie, _module = self.vues(ARCH_COPIE_VIEILLIE)
        copie["arch_raw"] = json.dumps(
            {"en_US": ARCH_COPIE_VIEILLIE, "fr_FR": "<t>fr</t>"}
        )
        chemin = stale.backup("db", copie, self.dossier)
        with open(chemin, encoding="utf-8") as fh:
            self.assertEqual(
                ["en_US", "fr_FR"], sorted(json.load(fh)["arch_db_all"])
            )

    def test_the_command_says_nothing_was_written(self):
        copie, module = self.vues(ARCH_COPIE_RETOUCHEE)
        self.remplacer(stale, "analyse", lambda db: [(copie, module, [])])
        self.remplacer(stale, "fetch_views", lambda db: {})
        with contextlib.redirect_stdout(io.StringIO()):
            code = stale.main(
                [
                    "-d",
                    "db",
                    "--reset",
                    "all",
                    "--apply",
                    "--backup-dir",
                    self.dossier,
                ]
            )
        self.assertEqual(stale.EXIT_KEPT, code)
        self.assertEqual([], self.ecrit)


class TestTheSmokePrompt(EnAnglais, Doublure):
    CLES = ["demo.plain", "demo.edited"]

    def setUp(self):
        super().setUp()
        self.appels = []
        self.remplacer(
            smoke,
            "apply_reset",
            lambda db, keys, overwrite=(): (
                self.appels.append((list(keys), list(overwrite))),
                (0, "ok"),
            )[1],
        )
        self.remplacer(
            smoke,
            "edited_copies",
            lambda db, keys: {"demo.edited": ["text : « Lantern night »"]},
        )

    def repondre(self, reponse, cles=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fait = smoke.prompt(
                "db",
                [("http://h/a", 500, [], "http://h/a")],
                cles or self.CLES,
                ask=lambda question: reponse,
            )
        return fait, out.getvalue()

    def test_all_leaves_the_edited_copy_alone(self):
        fait, texte = self.repondre("a")
        self.assertEqual(["demo.plain"], fait)
        self.assertEqual([(["demo.plain"], [])], self.appels)
        self.assertIn("✋", texte)
        self.assertIn("Lantern night", texte)

    def test_a_number_is_explicit_consent(self):
        fait, _ = self.repondre("2")
        self.assertEqual(["demo.edited"], fait)
        self.assertEqual([(["demo.edited"], ["demo.edited"])], self.appels)

    def test_all_on_edited_copies_only_resets_nothing(self):
        fait, texte = self.repondre("a", cles=["demo.edited"])
        self.assertEqual([], fait)
        self.assertEqual([], self.appels)
        self.assertIn("kept", texte)

    def test_a_kept_answer_from_the_tool_is_not_a_repair(self):
        self.remplacer(
            smoke,
            "apply_reset",
            lambda db, keys, overwrite=(): (smoke.RESET_EXIT_KEPT, "kept"),
        )
        fait, _ = self.repondre("1")
        self.assertEqual([], fait)

    def test_the_auto_path_filters_edited_copies_too(self):
        import inspect

        source = inspect.getsource(smoke.run)
        self.assertIn("edited_copies(", source)


class TestFetchInALanguage(Doublure):
    def test_no_language_no_header(self):
        self.assertEqual({}, smoke.lang_headers(None))

    def test_a_regional_language(self):
        entetes = smoke.lang_headers("fr_CA")
        self.assertEqual("fr-CA,fr;q=0.9", entetes["Accept-Language"])
        self.assertEqual("frontend_lang=fr_CA", entetes["Cookie"])

    def test_a_bare_language(self):
        self.assertEqual("eo", smoke.lang_headers("eo")["Accept-Language"])

    def test_fetch_sends_them(self):
        vus = []

        class Reponse:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def getcode(self):
                return 200

            def read(self):
                return b"ok"

            def geturl(self):
                return "http://h/fr/"

        def urlopen(demande, timeout=30):
            vus.append(demande)
            return Reponse()

        self.remplacer(smoke.urllib.request, "urlopen", urlopen)
        self.assertEqual(
            (200, "ok", "http://h/fr/"), smoke.fetch("http://h/", lang="fr_CA")
        )
        self.assertEqual(
            "fr-CA,fr;q=0.9", vus[0].get_header("Accept-language")
        )

    def test_check_urls_passes_the_language(self):
        vus = []

        def faux(url, timeout=30, lang=None):
            vus.append(lang)
            return 200, "", url

        self.remplacer(smoke, "fetch", faux)
        smoke.check_urls(["http://h/a"], lang="fr_CA")
        smoke.check_urls(["http://h/a"])
        self.assertEqual(["fr_CA", None], vus)


if __name__ == "__main__":
    unittest.main()
