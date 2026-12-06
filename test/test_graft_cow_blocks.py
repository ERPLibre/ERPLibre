#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les copies de site qui appellent une méthode retirée, greffées du bloc
équivalent de la vue module (graft_cow_blocks.py)."""

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from script.odoo.migration import graft_cow_blocks as gcb  # noqa: E402
from script.odoo.migration import report_migration as rm  # noqa: E402
from script.todo import todo_upgrade as tu  # noqa: E402
from script.todo.todo_upgrade import TodoUpgrade  # noqa: E402

PILOTE = pathlib.Path(tu.__file__)

ABSENTS = {"_old_links": "17.0"}

# La vue module telle que l'ancienne version la livre.
OLD = """<data inherit_id="x.base">
  <xpath expr="//head" position="inside">
    <meta name="a_meta"/>
    <t t-if="website and website.a_flag">
      <t t-set="links" t-value="website._old_links(a_param=1)"/>
      <link t-foreach="links" t-as="l" t-att-href="l"/>
    </t>
    <meta name="b_meta"/>
  </xpath>
  <xpath expr="//footer" position="inside">
    <p>A footer text</p>
  </xpath>
</data>"""

# La même à la cible : le bloc change de méthode, le reste est égal.
TARGET = """<data inherit_id="x.base">
  <xpath expr="//head" position="inside">
    <meta name="a_meta"/>
    <t t-set="a_domain" t-value="website.get_base_url()"/>
    <t t-if="website._new_links()">
      <link t-foreach="website._new_links()" t-as="l" t-att-href="l"/>
    </t>
    <meta name="b_meta"/>
  </xpath>
  <xpath expr="//footer" position="inside">
    <p>A footer text</p>
  </xpath>
</data>"""


def copie(bloc=None, pied="A customer footer", base=OLD):
    """Une copie de `base` : pied de page retouché, bloc fautif au
    choix."""
    texte = base.replace("A footer text", pied)
    if bloc:
        texte = texte.replace('t-if="website and website.a_flag"', bloc)
    return texte


class TestDetection(unittest.TestCase):
    def test_reads_on_known_receivers_calls_on_any(self):
        racine = gcb.fcr.parse(
            '<t><t t-set="a" t-value="website._x() or other._y()"/>'
            '<a t-attf-href="/a/{{ request.website._z }}"/>'
            '<i t-att-href="a_item.a_field"/>'
            '<b t-att-title="\'website._w\'"/></t>'
        )
        # Lire un champ sur un receveur inconnu ne compte pas ; l'appeler,
        # si : `a_item.a_field` est écarté, `other._y()` est retenu.
        self.assertEqual(gcb.names_in(racine), {"_x", "_y", "_z"})

    def test_python_methods_on_any_receiver_are_not_model_methods(self):
        racine = gcb.fcr.parse(
            '<t><t t-esc="a_post.a_date.strftime(\'%Y\')"/>'
            '<t t-esc="a_lang.upper()"/><t t-esc="a_name.decode()"/></t>'
        )
        self.assertEqual(gcb.names_in(racine), set())

    def test_call_on_a_loop_variable_is_described(self):
        racine = gcb.fcr.parse(
            '<t><a t-foreach="a_menus" t-as="a_menu"'
            ' t-att-href="a_menu.a_old_url()"/></t>'
        )
        fautifs = gcb.faulty(racine, {"a_old_url": "16.0"})
        self.assertEqual(len(fautifs), 1)
        self.assertEqual(
            gcb.describe(fautifs[0], {"a_old_url"})["names"],
            ["a_menu.a_old_url"],
        )

    def test_a_definition_in_tests_does_not_count(self):
        with tempfile.TemporaryDirectory() as racine:
            for v, sous, code in (
                (16, "x", "def a_old_url(self):\n    pass\n"),
                (18, "x/tests", "def a_old_url(self, url):\n    pass\n"),
            ):
                dossier = os.path.join(racine, f"odoo{v}.0", sous)
                os.makedirs(dossier)
                with open(os.path.join(dossier, "m.py"), "w") as fh:
                    fh.write(code)
            absents = gcb.absent_names({"a_old_url"}, 18, racine)
        self.assertEqual(absents, {"a_old_url": "16.0"})

    def test_absent_only_when_an_older_version_defined_it(self):
        with tempfile.TemporaryDirectory() as racine:
            for v, code in (
                (17, "def _old_links(self):\n    pass\n"),
                (18, "def _new_links(self):\n    pass\n"),
            ):
                dossier = os.path.join(racine, f"odoo{v}.0", "x")
                os.makedirs(dossier)
                with open(os.path.join(dossier, "m.py"), "w") as fh:
                    fh.write(code)
            absents = gcb.absent_names(
                {"_old_links", "_new_links", "_never_seen"}, 18, racine
            )
        self.assertEqual(absents, {"_old_links": "17.0"})


class TestPlan(unittest.TestCase):
    def plan(self, arch, cible=TARGET, olds=((17, OLD),)):
        return gcb.plan_arch(arch, list(olds), cible, ABSENTS)

    def test_graft_replaces_only_the_block(self):
        neuve, items = self.plan(copie())
        self.assertEqual([i["status"] for i in items], [gcb.GRAFT])
        self.assertEqual(items[0]["names"], ["website._old_links"])
        self.assertEqual(items[0]["version"], 17)
        self.assertNotIn("_old_links", neuve)
        self.assertIn("website._new_links()", neuve)
        self.assertIn("a_domain", neuve)
        # La retouche hors du bloc reste.
        self.assertIn("A customer footer", neuve)
        self.assertEqual(neuve.count('name="a_meta"'), 1)
        self.assertEqual(neuve.count('name="b_meta"'), 1)

    def test_edited_block_is_kept_and_reported(self):
        arch = copie(bloc='t-if="website and website.a_flag and a_mine"')
        neuve, items = self.plan(arch)
        self.assertIsNone(neuve)
        self.assertEqual([i["status"] for i in items], [gcb.EDITED])

    def test_edited_neighbour_inside_the_block_is_kept(self):
        arch = copie().replace(
            '<link t-foreach="links"', '<link class="a_class" t-foreach="links"'
        )
        neuve, items = self.plan(arch)
        self.assertIsNone(neuve)
        self.assertEqual(items[0]["status"], gcb.EDITED)

    def test_ambiguous_counterpart_is_reported(self):
        # Rien d'égal autour du bloc : l'alignement n'a pas d'ancrage.
        cible = TARGET.replace('name="a_meta"', 'name="c_meta"').replace(
            'name="b_meta"', 'name="d_meta"'
        )
        neuve, items = self.plan(copie(), cible=cible)
        self.assertIsNone(neuve)
        self.assertEqual(items[0]["status"], gcb.AMBIGUOUS)

    def test_dropped_block_has_no_equivalent(self):
        debut = TARGET.index("    <t t-set")
        fin = TARGET.index('    <meta name="b')
        cible = TARGET.replace(TARGET[debut:fin], "")
        neuve, items = self.plan(copie(), cible=cible)
        self.assertIsNone(neuve)
        self.assertEqual(items[0]["status"], gcb.NO_EQUIVALENT)

    def test_nothing_to_do(self):
        neuve, items = self.plan(TARGET)
        self.assertIsNone(neuve)
        self.assertEqual(items, [])

    def test_the_best_matching_old_version_wins(self):
        autre = OLD.replace("a_param=1", "a_param=2")
        neuve, items = self.plan(copie(), olds=((16, autre), (17, OLD)))
        self.assertEqual(items[0]["status"], gcb.GRAFT)
        self.assertEqual(items[0]["version"], 17)

    def test_every_language_or_none(self):
        langs = {
            "en_US": copie(),
            "fr_CA": copie(pied="Un pied de page"),
        }
        vue = gcb.plan_view(langs, [(17, OLD)], {"en_US": TARGET}, ABSENTS)
        self.assertEqual(sorted(vue["langs"]), ["en_US", "fr_CA"])
        self.assertIn("Un pied de page", vue["langs"]["fr_CA"])
        self.assertNotIn("_old_links", vue["langs"]["fr_CA"])
        langs["fr_CA"] = copie(bloc='t-if="a_mine"')
        vue = gcb.plan_view(langs, [(17, OLD)], {"en_US": TARGET}, ABSENTS)
        self.assertEqual(vue["langs"], {})
        self.assertEqual(vue["items"][0]["status"], gcb.EDITED)

    def test_edited_text_between_block_elements_is_kept(self):
        # Le texte entre deux éléments du bloc n'est dans aucun élément.
        fin = "    </t>\n    <meta name=\"b_meta\"/>"
        ancienne = OLD.replace(fin, "    </t> | <i>a_sep</i>\n" + fin[9:])
        arch = copie(base=ancienne).replace(" | <i>", " A sep <i>")
        neuve, items = self.plan(arch, olds=((17, ancienne),))
        self.assertIsNone(neuve)
        self.assertEqual(items[0]["status"], gcb.EDITED)
        self.assertEqual(items[0]["detail"], "block text")
        neuve, items = self.plan(
            arch.replace("A sep", "|"), olds=((17, ancienne),)
        )
        self.assertEqual(items[0]["status"], gcb.GRAFT)
        self.assertNotIn("a_sep", neuve)


# Un bloc qui porte un texte, pour éprouver les traductions.
OLD_TEXT = OLD.replace(
    '<link t-foreach="links" t-as="l" t-att-href="l"/>',
    '<p t-if="links">Hello</p>',
)
TARGET_TEXT = TARGET.replace(
    '<link t-foreach="website._new_links()" t-as="l" t-att-href="l"/>',
    '<p>Hello</p>',
)


class TestScan(unittest.TestCase):
    def scan(self, arch, cle="x.a_view", jumelles=None):
        copies = [{"id": 7, "key": cle, "arch": arch}]
        if jumelles is None:
            jumelles = {"x.a_view": TARGET}
        with (
            mock.patch.object(gcb.fcr, "arch_is_jsonb", return_value=False),
            mock.patch.object(gcb.fcr, "cow_copies", return_value=copies),
            mock.patch.object(gcb, "absent_names", return_value=ABSENTS),
            mock.patch.object(gcb.fcr, "module_twins", return_value=jumelles),
            mock.patch.object(gcb, "available_versions", return_value=[17, 18]),
            mock.patch.object(
                gcb,
                "source_arch",
                side_effect=lambda v, k, r=".": OLD if v == 17 else None,
            ),
        ):
            return gcb.scan("x_base_18", 18)

    def test_graftable_copy_is_grafted_not_archived(self):
        rapport = self.scan(copie())
        self.assertEqual(len(gcb.to_graft(rapport)), 1)
        self.assertEqual(gcb.to_archive(rapport), [])

    def test_edited_block_archives_the_whole_copy(self):
        rapport = self.scan(
            copie(bloc='t-if="website and website.a_flag and a_mine"')
        )
        self.assertEqual(gcb.to_graft(rapport), [])
        self.assertEqual([v["id"] for v in gcb.to_archive(rapport)], [7])
        self.assertEqual(gcb.remaining(rapport), [])
        self.assertTrue(gcb.public(rapport)["views"][0]["archive"])

    def test_a_copy_without_module_view_is_never_archived(self):
        # Une page ou un gabarit de l'éditeur : archivé, il quitterait le
        # site. Une clé absente ne désigne pas de vue module non plus.
        for cle in ("x.a_view", None):
            rapport = self.scan(copie(), cle=cle, jumelles={})
            self.assertEqual(gcb.to_archive(rapport), [], cle)
            self.assertTrue(gcb.remaining(rapport), cle)


class TestTranslations(unittest.TestCase):
    def vue(self, fr, cibles):
        langs = {"en_US": copie(base=OLD_TEXT), "fr_CA": fr}
        return gcb.plan_view(langs, [(17, OLD_TEXT)], cibles, ABSENTS)

    def test_translation_known_to_the_module_is_grafted(self):
        fr_cible = TARGET_TEXT.replace(">Hello<", ">Bonjour<")
        vue = self.vue(
            copie(base=OLD_TEXT).replace(">Hello<", ">Bonjour<"),
            {"en_US": TARGET_TEXT, "fr_CA": fr_cible},
        )
        self.assertEqual(vue["items"][0]["status"], gcb.GRAFT)
        self.assertNotIn("terms", vue["items"][0])
        self.assertIn("<p>Bonjour</p>", vue["langs"]["fr_CA"])

    def test_edited_translation_is_kept(self):
        fr_cible = TARGET_TEXT.replace(">Hello<", ">Bonjour<")
        vue = self.vue(
            copie(base=OLD_TEXT).replace(">Hello<", ">A customer text<"),
            {"en_US": TARGET_TEXT, "fr_CA": fr_cible},
        )
        self.assertEqual(vue["langs"], {})
        self.assertEqual(vue["items"][0]["status"], gcb.EDITED)
        self.assertEqual(vue["items"][0]["detail"], "translation")

    def test_language_missing_from_the_module_needs_the_reference_text(self):
        traduite = copie(base=OLD_TEXT).replace(">Hello<", ">Bonjour<")
        vue = self.vue(traduite, {"en_US": TARGET_TEXT})
        self.assertEqual(vue["langs"], {})
        self.assertEqual(vue["items"][0]["status"], gcb.EDITED)
        # Non traduite, elle prend le bloc de référence, comme Odoo.
        vue = self.vue(copie(base=OLD_TEXT), {"en_US": TARGET_TEXT})
        self.assertEqual(vue["items"][0]["status"], gcb.GRAFT)
        self.assertIn("<p>Hello</p>", vue["langs"]["fr_CA"])


class FauxPilote:
    def __init__(self, reponse="y"):
        self.reponse = reponse
        self.questions = []
        self.dct_progression = {}
        self.lst_command_executed = []

    def ask(self, prompt, default=""):
        self.questions.append((prompt, default))
        return self.reponse if self.reponse is not None else default

    def write_config(self):
        pass


def rapport(statut=gcb.GRAFT, langs=True, archive=False):
    return {
        "database": "x_base_18",
        "version": "18.0",
        "jsonb": True,
        "error": "",
        "absent": ABSENTS,
        "views": [
            {
                "id": 7,
                "key": "x.a_view",
                "langs": {"en_US": "<t/>"} if langs else {},
                "archive": archive,
                "arch_all": {"en_US": "<t/>"},
                "items": [
                    {
                        "names": ["website._old_links"],
                        "where": 't-value="website._old_links()"',
                        "status": statut,
                        "detail": "",
                        "version": 17,
                    }
                ],
            }
        ],
    }


class TestPilot(unittest.TestCase):
    def lancer(self, obj, scans, fait=("x.json",)):
        with (
            mock.patch.object(gcb, "scan", side_effect=scans),
            mock.patch.object(gcb, "apply", return_value=fait) as apply,
            mock.patch("builtins.print"),
        ):
            rendu = TodoUpgrade.graft_cow_blocks(obj, "x_base_18", 18)
        return rendu, apply

    def rec(self, obj):
        return obj.dct_progression["cow_block_grafts"]["x_base_18"]

    def test_yes_by_default_grafts_and_keeps_the_trace(self):
        obj = FauxPilote(reponse=None)
        apres = dict(rapport(), views=[])
        _rendu, apply = self.lancer(obj, [rapport(), apres])
        self.assertEqual(obj.questions[0][1], "y")
        apply.assert_called_once()
        self.assertEqual(self.rec(obj)["action"], "grafted")
        lignes = rm.cow_block_graft_rows(obj.dct_progression)
        self.assertEqual([r["action"] for r in lignes], ["grafted"])
        self.assertEqual(lignes[0]["detail"], "17.0 → 18.0")

    def test_declined_changes_nothing(self):
        obj = FauxPilote(reponse="n")
        _rendu, apply = self.lancer(obj, [rapport()])
        apply.assert_not_called()
        self.assertEqual(self.rec(obj)["action"], "declined")

    def test_failure_is_recorded(self):
        obj = FauxPilote()
        _rendu, _apply = self.lancer(obj, [rapport()], fait=None)
        self.assertEqual(self.rec(obj)["action"], "failed")

    def test_nothing_found_asks_nothing(self):
        obj = FauxPilote()
        rendu, apply = self.lancer(obj, [dict(rapport(), views=[])])
        self.assertIsNone(rendu)
        self.assertEqual(obj.questions, [])
        apply.assert_not_called()
        lignes = rm.cow_block_graft_rows(obj.dct_progression)
        self.assertEqual([r["action"] for r in lignes], ["nothing_found"])

    def test_a_copy_that_cannot_be_grafted_is_archived(self):
        obj = FauxPilote(reponse=None)
        avant = rapport(statut=gcb.EDITED, langs=False, archive=True)
        _rendu, apply = self.lancer(obj, [avant, dict(avant, views=[])])
        self.assertEqual(obj.questions[0][1], "y")
        apply.assert_called_once()
        self.assertTrue(self.rec(obj)["views"][0]["archive"])
        lignes = rm.cow_block_graft_rows(obj.dct_progression)
        self.assertEqual([r["action"] for r in lignes], ["archived"])
        self.assertIn("s-modified", rm.cow_block_graft_row_html(lignes[0]))

    def test_declined_archive_stays_declined(self):
        obj = FauxPilote(reponse="n")
        avant = rapport(statut=gcb.EDITED, langs=False, archive=True)
        _rendu, apply = self.lancer(obj, [avant])
        apply.assert_not_called()
        lignes = rm.cow_block_graft_rows(obj.dct_progression)
        self.assertEqual([r["action"] for r in lignes], ["declined"])

    def test_check_failure_is_kept(self):
        obj = FauxPilote()
        rendu, _ = self.lancer(obj, [dict(rapport(), error="boom", views=[])])
        self.assertIs(rendu, False)
        self.assertEqual(self.rec(obj)["error"], "boom")
        lignes = rm.cow_block_graft_rows(obj.dct_progression)
        self.assertEqual([r["action"] for r in lignes], ["check_failed"])

    def test_write_left_unchanged_is_a_failure(self):
        obj = FauxPilote()
        self.lancer(obj, [rapport(), rapport()])
        self.assertEqual(self.rec(obj)["action"], "failed")

    def test_unreadable_check_after_writing_is_a_failure(self):
        obj = FauxPilote()
        relu = dict(rapport(), error="boom", views=[])
        self.lancer(obj, [rapport(), relu])
        self.assertEqual(self.rec(obj)["action"], "failed")
        self.assertEqual(self.rec(obj)["error"], "boom")
        lignes = rm.cow_block_graft_rows(obj.dct_progression)
        self.assertIn("check_failed", [r["action"] for r in lignes])


def _psql_disponible():
    try:
        return (
            subprocess.run(
                ["psql", "-X", "-w", "-d", "postgres", "-tAc", "SELECT 1"],
                capture_output=True,
                timeout=10,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


SCHEMA = """
CREATE TABLE ir_ui_view (id int PRIMARY KEY, key varchar, active boolean,
    website_id int, arch_db jsonb);
INSERT INTO ir_ui_view VALUES
    (7, 'x.a_view', true, 1, '{"en_US": "<t>a_old</t>"}'),
    (8, 'x.b_view', true, 1, '{"en_US": "<t>b_old</t>"}'),
    (9, 'x.b_view', true, NULL, '{"en_US": "<t>b_module</t>"}');
"""


@unittest.skipUnless(_psql_disponible(), "PostgreSQL absent")
class TestOnARealDatabase(unittest.TestCase):
    """Une base inventée, créée et détruite par le test."""

    def setUp(self):
        self.base = f"test_graft_cow_blocks_{os.getpid()}"
        subprocess.run(
            ["dropdb", "--if-exists", self.base],
            check=True,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(["createdb", self.base], check=True)
        self.addCleanup(
            subprocess.run,
            ["dropdb", "--if-exists", self.base],
            stderr=subprocess.DEVNULL,
        )
        self.assertIsNotNone(
            gcb.fcr.run_psql(self.base, SCHEMA, read_only=False)
        )
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier, True)

    def vues(self):
        return gcb.fcr.fetch(
            self.base,
            "SELECT id, key, active, arch_db->>'en_US' AS arch"
            " FROM ir_ui_view ORDER BY id",
        )

    def rapport(self, graft_id=7):
        vues = [
            {
                "id": graft_id,
                "key": "x.a_view",
                "langs": {"en_US": "<t>a_new</t>"},
                "archive": False,
                "arch_all": {"en_US": "<t>a_old</t>"},
                "items": [],
            },
            {
                "id": 8,
                "key": "x.b_view",
                "langs": None,
                "archive": True,
                "arch_all": {"en_US": "<t>b_old</t>"},
                "items": [],
            },
        ]
        return {"jsonb": True, "views": vues}

    def test_grafts_and_archives_in_one_go_then_restore(self):
        chemins = gcb.apply(self.base, self.rapport(), self.dossier)
        self.assertEqual(len(chemins), 2)
        self.assertEqual(
            [(v["id"], v["key"], v["active"], v["arch"]) for v in self.vues()],
            [
                (7, "x.a_view", True, "<t>a_new</t>"),
                (8, "zz_cow_archive.x.b_view", False, "<t>b_old</t>"),
                (9, "x.b_view", True, "<t>b_module</t>"),
            ],
        )
        # Une seconde passe ne préfixe pas deux fois.
        gcb.apply(self.base, self.rapport(), self.dossier)
        self.assertEqual(self.vues()[1]["key"], "zz_cow_archive.x.b_view")
        self.assertEqual(
            gcb.ncv.restore(self.base, gcb.ncv.DEFAULT_PREFIX), 1
        )
        self.assertEqual(
            (self.vues()[1]["key"], self.vues()[1]["active"]),
            ("x.b_view", True),
        )

    def test_a_failed_write_archives_nothing(self):
        rapport = self.rapport()
        rapport["views"][0]["langs"] = {"en_US": "$elcow$ broken"}
        self.assertIsNone(gcb.apply(self.base, rapport, self.dossier))
        self.assertEqual(
            [(v["key"], v["active"]) for v in self.vues()][1],
            ("x.b_view", True),
        )


class TestWiring(unittest.TestCase):
    def test_graft_right_after_the_render_repair(self):
        texte = PILOTE.read_text(encoding="utf-8")
        rendu = texte.index("self.repair_cow_render(database_name_upgrade)")
        greffe = texte.index(
            "self.graft_cow_blocks(database_name_upgrade, next_version)"
        )
        self.assertLess(rendu, greffe)
        openupgrade = texte.index("lst_upgrade_odoo[index] = cmd_upgrade")
        self.assertLess(greffe, openupgrade)

    def test_a_rewind_forgets_it(self):
        self.assertIn("cow_block_grafts", tu.STEP_OWNED_KEY[4])

    def test_messages_are_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        cles = [
            tu.MSG_COW_GRAFT_ASK,
            rm.COW_GRAFT_INTRO,
            "Blocks grafted into website copies",
            "Method",
            "Cannot check the website copies of",
            "website copy(ies) still call a removed method",
            "website copy(ies) grafted or archived",
            "archived whole: the site shows the module view",
            "No website copy calls a method the version removed",
            "website copy(ies) call a method the version removed",
            "No sources for the target version:",
            "Cannot read the database: ",
            "The correction failed.",
            "Database",
            "Version",
            "View",
            "Action",
        ]
        cles += list(rm.COW_GRAFT_ACTION.values())
        cles += list(gcb.STATUS_LABEL.values())
        for cle in cles:
            self.assertIn(cle, TRANSLATIONS)
            self.assertTrue(TRANSLATIONS[cle].get("fr"), cle)
            self.assertEqual(TRANSLATIONS[cle].get("en"), cle)

    def test_section_in_the_report(self):
        html = rm.decisions_html(
            {
                "decisions": {
                    "cow_block_grafts": rm.cow_block_graft_rows(
                        {
                            "cow_block_grafts": {
                                "x_base_18": {
                                    "version": "18.0",
                                    "views": [],
                                    "error": "",
                                }
                            }
                        }
                    )
                }
            }
        )
        self.assertIn(rm.t("Blocks grafted into website copies"), html)


if __name__ == "__main__":
    unittest.main()
