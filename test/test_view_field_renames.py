#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les vues personnalisées qui nomment un champ renommé par le palier.

Les renommages se lisent dans les scripts du fork OpenUpgrade et dans la
table de l'outil, le registre de la cible les confirme ; l'arch d'une
copie de site est réécrite là où le modèle se déduit, et ce qui ne se
déduit pas est rendu sans être touché. Le pilote pose la question, oui
par défaut, et garde ce qui a été fait pour le rapport.
"""

import ast
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.odoo.migration import report_migration as rm
from script.odoo.migration import view_field_renames as vfr
from script.todo import todo_upgrade as tu
from script.todo.todo_upgrade import TodoUpgrade

# Le registre d'une cible 13 inventée : les modèles du triple image ont
# suivi `image.mixin`, `x_flag.country` garde son champ `image`.
REGISTRY = {
    "product.template": ["name", "image_1920", "image_128"],
    "product.product": [
        "name",
        "image_1920",
        "image_128",
        "image_variant_1920",
    ],
    "res.partner": ["name", "image_1920", "image_128"],
    "x_flag.country": ["name", "image"],
}

RENAMES = [
    {"model": m, "old": o, "new": n, "source": "curated"}
    for m, o, n in (
        ("product.template", "image", "image_1920"),
        ("product.template", "image_medium", "image_128"),
        ("product.template", "image_small", "image_128"),
        ("product.product", "image", "image_1920"),
        ("product.product", "image_medium", "image_128"),
        ("product.product", "image_small", "image_128"),
        ("product.product", "image_variant", "image_variant_1920"),
        ("res.partner", "image", "image_1920"),
        ("res.partner", "image_small", "image_128"),
        # Le registre ne la confirme pas : le modèle n'existe pas.
        ("x_gone.model", "image", "image_1920"),
    )
]


def index():
    return vfr.Index(RENAMES, REGISTRY)


def rewrite(arch, **kw):
    return vfr.rewrite_arch(arch, index(), **kw)


class TestSources(unittest.TestCase):
    SCRIPT = (
        "from openupgradelib import openupgrade\n"
        "_field_renames = [\n"
        "    ('x_shop.item', 'x_shop_item', 'picture', 'picture_1920'),\n"
        "    ('x_shop.item', 'other_table', 'a', 'b'),\n"
        "    ('noxmodel', 'noxmodel', 'a', 'b'),\n"
        "]\n"
        "openupgrade.rename_fields(env, [\n"
        "    ('x_shop.order', 'x_shop_order', 'amount', 'amount_total'),\n"
        "])\n"
    )

    def test_rename_tuples_are_read_and_the_others_ignored(self):
        self.assertEqual(
            vfr.renames_in_source(self.SCRIPT),
            [
                ("x_shop.item", "picture", "picture_1920"),
                ("x_shop.order", "amount", "amount_total"),
            ],
        )

    def test_an_unreadable_script_yields_nothing(self):
        self.assertEqual(vfr.renames_in_source("def ("), [])

    def test_both_layouts_of_the_fork_are_searched(self):
        with tempfile.TemporaryDirectory() as racine:
            for chemin in (
                "odoo13.0/OCA_OpenUpgrade/addons/x_shop/migrations/"
                "13.0.1.0/pre-migration.py",
                "odoo14.0/OCA_OpenUpgrade/openupgrade_scripts/scripts/"
                "x_shop/14.0.1.0/pre-migration.py",
            ):
                fichier = Path(racine) / chemin
                fichier.parent.mkdir(parents=True)
                fichier.write_text(self.SCRIPT, encoding="utf-8")
            for version in (13, 14):
                self.assertEqual(
                    [
                        (r["model"], r["old"])
                        for r in vfr.openupgrade_renames(version, racine)
                    ],
                    [("x_shop.item", "picture"), ("x_shop.order", "amount")],
                )

    def test_the_fork_wins_over_the_table(self):
        fork = [
            {
                "model": "product.template",
                "old": "image",
                "new": "image_x",
                "source": "openupgrade",
            }
        ]
        with mock.patch.object(vfr, "openupgrade_renames", return_value=fork):
            lst = vfr.all_renames(13)
        retenus = [
            r
            for r in lst
            if (r["model"], r["old"]) == ("product.template", "image")
        ]
        self.assertEqual(retenus, fork)
        self.assertIn(
            ("product.product", "image_variant", "image_variant_1920"),
            [(r["model"], r["old"], r["new"]) for r in lst],
        )

    def test_the_table_covers_the_13_image_fields(self):
        triples = {
            (r["model"], r["old"], r["new"]) for r in vfr.curated_renames(13)
        }
        for attendu in (
            ("product.template", "image", "image_1920"),
            ("product.template", "image_medium", "image_128"),
            ("res.partner", "image_small", "image_128"),
        ):
            self.assertIn(attendu, triples)
        self.assertEqual(vfr.curated_renames(17), [])


class TestIndex(unittest.TestCase):
    def test_the_registry_confirms_each_rename(self):
        idx = index()
        self.assertEqual([r["model"] for r in idx.rejected], ["x_gone.model"])
        self.assertNotIn(("x_gone.model", "image"), idx.by_model)

    def test_a_rename_whose_old_field_still_exists_is_rejected(self):
        idx = vfr.Index(
            [
                {
                    "model": "x_flag.country",
                    "old": "image",
                    "new": "name",
                    "source": "curated",
                }
            ],
            REGISTRY,
        )
        self.assertEqual(len(idx.rejected), 1)

    def test_the_variable_name_chooses_the_model(self):
        idx = index()
        verdict = idx.resolve("image", receiver="line.partner_id")
        self.assertEqual(verdict[0], "rename")
        self.assertEqual(verdict[1]["model"], "res.partner")

    def test_a_variable_naming_a_model_that_keeps_the_field_is_left(self):
        self.assertIsNone(index().resolve("image", receiver="country"))

    def test_without_a_hint_a_field_another_model_keeps_is_ambiguous(self):
        verdict = index().resolve("image", receiver="o")
        self.assertEqual(verdict[0], "ambiguous")

    def test_without_a_hint_a_unique_rename_applies(self):
        verdict = index().resolve("image_small", receiver="o")
        self.assertEqual(verdict[0], "rename")
        self.assertEqual(verdict[1]["new"], "image_128")


class TestRewrite(unittest.TestCase):
    def test_the_variant_image_of_a_product_page(self):
        neuf, changes, unmapped = rewrite(
            '<t t-name="x"><t t-set="variant_img" t-value="product_variant'
            ' and product_variant.image_variant"/></t>'
        )
        self.assertIn("product_variant.image_variant_1920", neuf)
        self.assertEqual(changes[0]["model"], "product.product")
        self.assertEqual(unmapped, [])

    def test_a_t_field_and_its_preview_image(self):
        neuf, changes, _u = rewrite(
            '<t><span t-field="product.image" t-options=\'{"widget":'
            ' "image", "preview_image": "image_medium"}\'/></t>'
        )
        self.assertIn('t-field="product.image_1920"', neuf)
        self.assertIn("image_128", neuf)
        self.assertNotIn("image_medium", neuf)
        self.assertEqual(
            {c["where"] for c in changes}, {"t-field", "t-options"}
        )

    def test_image_url_image_data_uri_and_a_call_in_the_chain(self):
        neuf, _c, _u = rewrite(
            "<t><img t-att-src=\"website.image_url(product, 'image_small')\"/>"
            '<img t-att-src="image_data_uri(partner.image_small)"/>'
            '<span t-esc="product.sudo().image_small"/></t>'
        )
        self.assertNotIn("image_small", neuf)
        self.assertEqual(neuf.count("image_128"), 3)

    def test_a_web_image_url_names_its_model(self):
        neuf, changes, _u = rewrite(
            '<t><img t-attf-src="/web/image/product.template/'
            '{{product.id}}/image_medium"/>'
            '<img src="/web/image?model=res.partner&amp;id=1&amp;'
            'field=image_small"/></t>'
        )
        self.assertIn(
            "/web/image/product.template/{{product.id}}/image_128", neuf
        )
        self.assertIn("field=image_128", neuf)
        self.assertEqual(
            {c["model"] for c in changes}, {"product.template", "res.partner"}
        )

    def test_a_website_image_url_with_a_size_suffix(self):
        neuf, changes, _u = rewrite(
            '<img t-attf-src="/website/image/product.template/'
            '{{product.id}}/image/90x90"/>'
        )
        self.assertIn(
            "/website/image/product.template/{{product.id}}/image_1920/90x90",
            neuf,
        )
        self.assertEqual([c["model"] for c in changes], ["product.template"])

    def test_a_method_and_a_string_are_not_fields(self):
        neuf, changes, _u = rewrite(
            '<t><span t-esc="product.image_small(1)"/>'
            "<span t-esc=\"'product.image_small'\"/></t>"
        )
        self.assertIsNone(neuf)
        self.assertEqual(changes, [])

    def test_what_cannot_be_decided_is_reported_and_left(self):
        neuf, changes, unmapped = rewrite(
            '<t><span t-esc="o.image"/><span t-field="product.x_lost_field"/>'
            '<span t-esc="country.image"/></t>'
        )
        self.assertIsNone(neuf)
        self.assertEqual(changes, [])
        self.assertEqual(
            sorted((u["field"], u["reason"]) for u in unmapped),
            [("image", "ambiguous"), ("x_lost_field", "unknown")],
        )

    def test_a_form_view_names_fields_of_its_model(self):
        neuf, changes, _u = rewrite(
            '<form><field name="image_small" widget="image"/>'
            '<field name="child_ids"><tree><field name="image"/></tree>'
            "</field></form>",
            view_model="res.partner",
            view_type="form",
        )
        self.assertIn('<field name="image_128" widget="image"/>', neuf)
        # La sous-vue est celle du comodèle : on n'y touche pas.
        self.assertIn('<field name="image"/>', neuf)
        self.assertEqual(changes[0]["where"], "field")

    def test_kanban_record_and_kanban_image_use_the_view_model(self):
        neuf, _c, _u = rewrite(
            '<kanban><templates><t t-name="kanban-box">'
            "<img t-att-src=\"kanban_image('res.partner', 'image_small',"
            ' record.id.raw_value)"/>'
            '<span t-if="record.image.raw_value"/>'
            "</t></templates></kanban>",
            view_model="res.partner",
            view_type="kanban",
        )
        self.assertIn("'image_128'", neuf)
        self.assertIn("record.image_1920.raw_value", neuf)

    def test_a_second_pass_changes_nothing(self):
        neuf, _c, _u = rewrite(
            '<t><span t-esc="product_variant.image_variant"/></t>'
        )
        self.assertIsNone(rewrite(neuf)[0])

    def test_every_language_of_the_arch_is_rewritten(self):
        vue = {
            "id": 7,
            "key": "x_shop.page",
            "name": "page",
            "type": "qweb",
            "model": None,
            "active": True,
            "arch": {
                "en_US": '<t><span t-esc="product.image_small"/></t>',
                "fr_FR": '<t><span t-esc="product.image_small"/> fr</t>',
            },
        }
        plan = vfr.plan_views([vue], index())
        self.assertEqual(len(plan), 1)
        for texte in plan[0]["langs"].values():
            self.assertIn("product.image_128", texte)
        sql = vfr.fcr.write_arch_sql(7, plan[0]["langs"], True)
        self.assertIn("fr_FR", sql)
        self.assertIn("en_US", sql)


# Une cible 13 inventée avec ses relations : `x_shop.photo` a suivi
# `image.mixin` sans qu'aucune table ne le nomme ; `x_shop.card` le porte
# aussi mais garde `image`.
MIXIN = ["image_1920", "image_1024", "image_512", "image_128"]
REGISTRY_REL = {
    "models": {
        "x_shop.item": ["name", "photo_ids", "card_ids"] + MIXIN,
        "x_shop.photo": ["name"] + MIXIN,
        "x_shop.card": ["name", "image"] + MIXIN,
        "res.partner": ["name"] + MIXIN,
    },
    "relations": {
        "x_shop.item": {"photo_ids": "x_shop.photo", "card_ids": "x_shop.card"}
    },
}
RENAMES_REL = [
    {"model": "x_shop.item", "old": o, "new": n, "source": "openupgrade"}
    for o, n in (("image", "image_1920"), ("old_photo_ids", "photo_ids"))
] + [
    {
        "model": "res.partner",
        "old": "image",
        "new": "image_128",
        "source": "openupgrade",
    }
]


def index_rel():
    modeles, relations = vfr.split_registry(REGISTRY_REL)
    renommages = RENAMES_REL + vfr.registry_renames(
        13, modeles, {(r["model"], r["old"]) for r in RENAMES_REL}
    )
    return vfr.Index(renommages, modeles, relations)


class TestRegistryAndTypes(unittest.TestCase):
    def test_a_model_that_carries_image_mixin_gets_the_image_renames(self):
        modeles = REGISTRY_REL["models"]
        trouves = {
            (r["model"], r["old"], r["new"])
            for r in vfr.registry_renames(
                13, modeles, {("x_shop.item", "image")}
            )
        }
        self.assertIn(("x_shop.photo", "image", "image_1920"), trouves)
        self.assertIn(("x_shop.photo", "image_small", "image_128"), trouves)
        # Il garde `image` : pas de renommage.
        self.assertFalse([m for m, _o, _n in trouves if m == "x_shop.card"])
        # Une autre source le nomme déjà : elle l'emporte.
        self.assertNotIn(("x_shop.item", "image", "image_1920"), trouves)
        self.assertEqual(vfr.registry_renames(14, modeles), [])

    def test_a_loop_variable_takes_the_comodel(self):
        neuf, changes, unmapped = vfr.rewrite_arch(
            '<t><t t-set="pics" t-value="item.old_photo_ids"/>'
            '<t t-foreach="pics" t-as="p"><div t-field="p.image"/></t></t>',
            index_rel(),
        )
        self.assertIn('t-field="p.image_1920"', neuf)
        self.assertIn('t-value="item.photo_ids"', neuf)
        self.assertIn(
            ("image", "x_shop.photo"),
            {(c["field"], c["model"]) for c in changes},
        )
        self.assertEqual(unmapped, [])

    def test_a_variable_set_to_two_models_decides_nothing(self):
        index = index_rel()
        racine = vfr.fcr.parse(
            '<t><t t-foreach="item.photo_ids" t-as="p"/>'
            '<t t-foreach="item.card_ids" t-as="p"/></t>'
        )
        self.assertIsNone(vfr.infer_types(racine, index)["p"])

    def test_a_loop_over_a_model_that_keeps_the_field_is_left(self):
        neuf, _c, _u = vfr.rewrite_arch(
            '<t><t t-foreach="item.card_ids" t-as="c">'
            '<span t-esc="c.image"/></t></t>',
            index_rel(),
        )
        self.assertIsNone(neuf)

    def test_scan_names_the_version_like_the_other_steps(self):
        with mock.patch.object(
            vfr.fcr, "arch_is_jsonb", return_value=False
        ), mock.patch.object(vfr, "customized_views", return_value=[]):
            rapport = vfr.scan("x_base", "13", registry=REGISTRY_REL)
        self.assertEqual(rapport["version"], "13.0")
        self.assertEqual(rapport["error"], "")


class TestShellScript(unittest.TestCase):
    def test_it_compiles_and_stays_python_2(self):
        script = vfr.build_registry_script()
        arbre = ast.parse(script)
        self.assertFalse(
            [n for n in ast.walk(arbre) if isinstance(n, ast.JoinedStr)]
        )
        self.assertIn("from __future__ import print_function", script)

    def test_it_dumps_the_fields_of_every_model(self):
        import contextlib
        import io
        import json

        class Champ:
            def __init__(self, comodele=None):
                if comodele:
                    self.comodel_name = comodele

        class Modele:
            def __init__(self, champs, liens=None):
                self._fields = {c: Champ() for c in champs}
                for c, comodele in (liens or {}).items():
                    self._fields[c] = Champ(comodele)

        class Env(dict):
            class registry:
                models = {"x_a.one": None, "x_b.two": None}

        env = Env(
            {
                "x_a.one": Modele(["b", "a"], {"c_ids": "x_b.two"}),
                "x_b.two": Modele(["c"]),
            }
        )
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            exec(vfr.build_registry_script(), {"env": env})
        corps = sortie.getvalue().split(vfr.database_cleanup.START)[1]
        corps = corps.split(vfr.database_cleanup.END)[0]
        self.assertEqual(
            json.loads(corps),
            {
                "models": {"x_a.one": ["a", "b", "c_ids"], "x_b.two": ["c"]},
                "relations": {"x_a.one": {"c_ids": "x_b.two"}},
            },
        )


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


def releve(changes=True, error=""):
    vue = {
        "id": 7,
        "key": "x_shop.page",
        "name": "page",
        "type": "qweb",
        "active": True,
        "langs": {"": "<t/>"} if changes else {},
        "changes": (
            [
                {
                    "field": "image_variant",
                    "new": "image_variant_1920",
                    "model": "product.product",
                    "source": "curated",
                    "where": "t-value",
                }
            ]
            if changes
            else []
        ),
        "unmapped": [
            {
                "field": "image",
                "reason": "ambiguous",
                "models": ["a.b", "c.d"],
                "where": "t-esc",
            }
        ],
    }
    return {
        "version": "13",
        "renames": 4,
        "rejected": 1,
        "views": [vue] if not error else [],
        "error": error,
        "registry": {},
    }


class TestPilot(unittest.TestCase):
    def lancer(self, obj, scans, applique=True):
        with mock.patch.object(
            vfr, "scan", side_effect=scans
        ) as scan, mock.patch.object(
            vfr, "apply", return_value=applique
        ) as apply, mock.patch(
            "builtins.print"
        ):
            rendu = TodoUpgrade.rename_view_fields(obj, "x_base_13", 13)
        return rendu, scan, apply

    def test_rewritten_by_default_verified_and_recorded(self):
        obj = FauxPilote(reponse=None)
        rendu, scan, apply = self.lancer(
            obj, [releve(), releve(changes=False)]
        )
        self.assertEqual(obj.questions[0][1], "y")
        apply.assert_called_once()
        # La vérification relit avec le registre déjà lu.
        self.assertIn("registry", scan.call_args_list[1].kwargs)
        rec = obj.dct_progression["view_field_renames"]["x_base_13"]
        self.assertEqual(rec["action"], "rewritten")
        self.assertNotIn("langs", rec["views"][0])
        self.assertTrue(rendu)

    def test_declined_is_recorded_and_nothing_written(self):
        obj = FauxPilote(reponse="n")
        _r, _s, apply = self.lancer(obj, [releve()])
        apply.assert_not_called()
        rec = obj.dct_progression["view_field_renames"]["x_base_13"]
        self.assertEqual(rec["action"], "declined")

    def test_nothing_to_rewrite_asks_nothing(self):
        obj = FauxPilote()
        rendu, _s, apply = self.lancer(obj, [releve(changes=False)])
        self.assertIsNone(rendu)
        self.assertEqual(obj.questions, [])
        apply.assert_not_called()

    def test_a_failed_check_is_recorded(self):
        obj = FauxPilote()
        rendu, _s, _a = self.lancer(obj, [releve(error="no report")])
        self.assertIs(rendu, False)
        rec = obj.dct_progression["view_field_renames"]["x_base_13"]
        self.assertEqual(rec["error"], "no report")

    def test_a_write_that_did_not_hold_is_a_failure(self):
        obj = FauxPilote()
        self.lancer(obj, [releve(), releve()])
        rec = obj.dct_progression["view_field_renames"]["x_base_13"]
        self.assertEqual(rec["action"], "failed")


class TestWiringAndReport(unittest.TestCase):
    def test_run_by_the_repairs_of_every_hop(self):
        source = (
            Path(__file__).resolve().parent.parent
            / "script"
            / "todo"
            / "todo_upgrade.py"
        ).read_text(encoding="utf-8")
        corps = source.split("    def post_upgrade_repairs(", 1)[1]
        corps = corps.split("\n    def ", 1)[0]
        self.assertIn("self.rename_view_fields(database_name_upgrade", corps)
        self.assertIn("view_field_renames", tu.STEP_OWNED_KEY[4])

    def test_report_rows_and_section(self):
        rec = vfr.public(releve())
        rec["action"] = "rewritten"
        lignes = rm.view_field_rename_rows(
            {"view_field_renames": {"x_base_13": rec}}
        )
        self.assertEqual(
            [r["action"] for r in lignes], ["rewritten", "ambiguous"]
        )
        html = rm.decisions_html({"decisions": {"view_field_renames": lignes}})
        self.assertIn(rm.esc(rm.t("Renamed fields in customized views")), html)
        self.assertIn("image_variant → image_variant_1920", html)
        self.assertIn(rm.esc(rm.t("tool table")), html)
        self.assertEqual(lignes[0]["version"], "13.0")

    def test_the_sources_of_a_row_are_translated_one_by_one(self):
        ligne = {
            "database": "x",
            "version": "13.0",
            "view": "[1] v",
            "field": "image",
            "new": "image_1920",
            "model": "a.b",
            "where": "t-field",
            "action": "rewritten",
            "detail": "curated, openupgrade",
        }
        with mock.patch.object(rm, "t", side_effect=lambda c: f"<{c}>"):
            html = rm.view_field_rename_row_html(ligne)
        self.assertIn(rm.esc("<tool table>, <OpenUpgrade scripts>"), html)
        ligne.update(action="check_failed", detail="a, b")
        with mock.patch.object(rm, "t", side_effect=lambda c: c):
            self.assertIn("a, b", rm.view_field_rename_row_html(ligne))

    def test_an_empty_check_and_a_failed_one_are_rows(self):
        lignes = rm.view_field_rename_rows(
            {
                "view_field_renames": {
                    "a": {"version": "13", "views": [], "error": ""},
                    "b": {"version": "13", "error": "no report"},
                }
            }
        )
        self.assertEqual(
            [r["action"] for r in lignes], ["nothing_found", "check_failed"]
        )

    def test_messages_are_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        cles = [
            tu.MSG_VIEW_RENAMES_ASK,
            rm.VIEW_RENAMES_INTRO,
            "Renamed fields in customized views",
            "No customized view names a renamed field",
            "customized view(s) name a field the version renamed",
            "several models, cannot choose",
            "no model of the version has it",
        ] + list(rm.VIEW_RENAME_ACTION.values())
        cles += list(rm.VIEW_RENAME_SOURCE.values())
        for cle in cles:
            self.assertIn(cle, TRANSLATIONS)


if __name__ == "__main__":
    unittest.main()
