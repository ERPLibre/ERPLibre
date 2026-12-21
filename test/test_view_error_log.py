#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les problèmes de vues lus dans les journaux des paliers d'OpenUpgrade.

Chaque forme de message (cadre d'OpenUpgrade 15 à 19, OpenUpgrade 12 et
13, `_log_view_warning` d'Odoo 16 et plus), en anglais et en français, se
range dans son type ; une section reprise ne double pas les comptes. Les
données sont inventées.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(
    0,
    os.path.normpath(
        os.path.join(os.path.dirname(__file__), "..", "script", "odoo", "migration")
    ),
)

import view_error_log as vel  # noqa: E402

DB = "base_inventee"
FRAMEWORK = (
    "odoo.addons.openupgrade_framework.odoo_patch.odoo.addons.base.models.ir_ui_view"
)
CORE = "odoo.addons.base.models.ir_ui_view"


def head(version, message, logger=FRAMEWORK, level="WARNING", db=None):
    db = db or f"{DB}_upgrade_{version}"
    return f"2026-01-02 03:04:05,678 4242 {level} {db} {logger}: {message}"


def custom(version, xmlid, model, error, prefix="Error"):
    return [
        head(
            version,
            f"Can't render custom view {xmlid} for model {model}. Assuming you "
            "are migrating between major versions of Odoo.",
        ),
        f"{prefix}: {error} ",
    ]


def section(nom="4.0.J - Migrate database"):
    return f"===== 2026-01-02 03:04:05.000000 — {nom} ====="


def one(lines):
    lst = [vel.classify(r) for r in vel.iter_records(lines)]
    lst = [x for x in lst if x]
    assert len(lst) == 1, lst
    return lst[0]


class TestTheShapes(unittest.TestCase):
    def test_framework_shape_reads_view_model_and_error(self):
        item = one(
            custom(
                17,
                "base.vue_inventee",
                "res.partner",
                "Element '<xpath expr=\"//x\">' cannot be located in parent view",
            )
            + ["View: res.partner.inventee (base.vue_inventee) in views.xml"]
        )
        self.assertEqual(item["kind"], "not_located")
        self.assertEqual(item["view"], "base.vue_inventee")
        self.assertEqual(item["model"], "res.partner")
        self.assertTrue(item["message"].startswith("Element"))

    def test_framework_shape_without_xmlid_takes_the_view_line(self):
        lignes = [
            head(
                17,
                "Can't render custom view  for model False. Assuming you are"
                " migrating between major versions of Odoo.",
            ),
            'Error: Since 17.0, the "attrs" and "states" attributes are no'
            " longer used.",
            "View: res.partner.inventee in module_invente/views/vue.xml",
        ]
        item = one(lignes)
        self.assertEqual(item["kind"], "attrs_states")
        self.assertIsNone(item["model"])
        self.assertEqual(
            item["view"], "res.partner.inventee (module_invente/views/vue.xml)"
        )

    def test_odoo_12_13_bracket_line(self):
        lignes = [
            head(13, "Field `champ_invente` does not exist", CORE, "INFO"),
            "",
            "Error context:",
            "View `res.partner.inventee`",
            "[view_id: 77, xml_id: base.vue_inventee, model: res.partner,"
            " parent_id: 12] ",
        ]
        item = one(lignes)
        self.assertEqual(item["kind"], "field_missing")
        self.assertEqual(item["view"], "base.vue_inventee")
        self.assertEqual(item["model"], "res.partner")
        self.assertEqual(item["message"], "Field `champ_invente` does not exist")

    def test_odoo_13_model_not_available_is_none(self):
        lignes = [
            head(
                13,
                "Élément '<xpath expr=\"//x\">' ne peut être localisé dans la"
                " vue parente",
                CORE,
                "INFO",
            ),
            "",
            "Contexte de l'erreur :",
            "Vue `Disposition inventée`",
            "[view_id: 5, xml_id: website.vue_inventee, model: n/a, parent_id: 4]",
        ]
        item = one(lignes)
        self.assertEqual(item["kind"], "not_located")
        self.assertIsNone(item["model"])
        self.assertEqual(item["view"], "website.vue_inventee")

    def test_odoo_16_core_warning_with_its_context_dict(self):
        lignes = [
            head(
                16,
                "Using active_id, active_ids and active_model in expressions"
                " is deprecated, found active_id",
                CORE,
            ),
            "View error context:",
            "{'file': 'module_invente/views/vue.xml',",
            " 'line': 3,",
            " 'view.model': 'res.partner',",
            " 'xmlid': 'module_invente.vue_inventee'}",
        ]
        item = one(lignes)
        self.assertEqual(item["kind"], "deprecated_active_id")
        self.assertEqual(item["view"], "module_invente.vue_inventee")
        self.assertEqual(item["model"], "res.partner")
        self.assertNotIn("context", item["message"])

    def test_multi_line_block_stays_one_record(self):
        lignes = custom(18, "base.vue_inventee", "res.partner", "x") + [
            "ligne 2",
            "",
            "ligne 4",
            head(18, "loading base/views/vue.xml", "odoo.modules.loading", "INFO"),
        ]
        self.assertEqual(len(list(vel.iter_records(lignes))), 2)
        self.assertEqual(one(lignes)["message"], "x")


class TestTheKinds(unittest.TestCase):
    CAS = (
        ("Element '<div>' cannot be located in parent view", "not_located"),
        (
            "L'élément '<div>' ne peut être localisé dans la vue parente",
            "not_located",
        ),
        (
            "L'élément '<xpath expr=\"//div\">' ne peut pas être situé dans la"
            " vue parent",
            "not_located",
        ),
        ('Field "champ" does not exist in model "res.partner"', "field_missing"),
        (
            "Le champ « champ » n'existe pas dans le modèle « res.partner »",
            "field_missing",
        ),
        ("Field `champ` does not exist", "field_missing"),
        ("Le champ `champ` n'existe pas", "field_missing"),
        ('Since 17.0, the "attrs" and "states" attributes', "attrs_states"),
        ('Depuis 17.0, les attributs "attrs" et "states"', "attrs_states"),
        ("action_inventee is not a valid action on res.partner", "invalid_action"),
        (
            "action_inventee n'est pas une action valide sur res.partner",
            "invalid_action",
        ),
        ("action_inventee on res.partner is private and cannot", "private_action"),
        ("action_inventee sur res.partner est privée et ne peut", "private_action"),
        (
            "The group base.groupe_invente defined in view x does not exist!",
            "group_missing",
        ),
        ("Le groupe base.groupe_invente n'existe pas", "group_missing"),
        (
            "Using active_id, active_ids and active_model in expressions",
            "deprecated_active_id",
        ),
        ('Unknown field "champ" in "group_by"', "other"),
    )

    def test_each_kind_in_english_and_french(self):
        for message, kind in self.CAS:
            with self.subTest(message=message):
                item = one(custom(16, "base.vue_inventee", "res.partner", message))
                self.assertEqual(item["kind"], kind)
                item = one(
                    custom(
                        16,
                        "base.vue_inventee",
                        "res.partner",
                        message,
                        prefix="Erreur ",
                    )
                )
                self.assertEqual(item["kind"], kind)

    def test_error_while_validating_view_keeps_the_cause(self):
        for tete in (
            "Error while validating view near:",
            "Erreur lors de la validation de la vue :",
        ):
            with self.subTest(tete=tete):
                item = one(
                    custom(17, "base.vue_inventee", "res.partner", tete)
                    + [
                        "",
                        "    <form>",
                        '        <field name="champ"/>',
                        "    </form>",
                        "",
                        "Field `champ` does not exist",
                        "View: Vue inventée (base.vue_inventee) in vue.xml",
                    ]
                )
                self.assertEqual(item["kind"], "field_missing")
                self.assertEqual(item["message"], "Field `champ` does not exist")

    def test_other_loggers_and_debug_are_ignored(self):
        lignes = [
            head(16, "Field `x` does not exist", "odoo.models"),
            head(16, "Field `x` does not exist", CORE, "DEBUG"),
        ]
        self.assertEqual(
            [vel.classify(r) for r in vel.iter_records(lignes)], [None, None]
        )

    def test_hop_version(self):
        self.assertEqual(vel.hop_version("base_inventee_upgrade_17"), "17.0")
        self.assertIsNone(vel.hop_version("base_inventee"))
        self.assertIsNone(vel.hop_version("?"))


class TestTheStepLogs(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="vel-")
        self.addCleanup(__import__("shutil").rmtree, self.dossier, True)

    def ecrire(self, nom, lignes):
        with open(os.path.join(self.dossier, nom), "w", encoding="utf-8") as f:
            f.write("\n".join(lignes) + "\n")

    def bloc(self, version, n, xmlid="base.vue_inventee"):
        lignes = []
        for _i in range(n):
            lignes += custom(
                version,
                xmlid,
                "res.partner",
                "Element '<div>' cannot be located in parent view",
            )
        return lignes

    def test_missing_directory(self):
        self.assertEqual(vel.scan_step_logs(os.path.join(self.dossier, "absent")), {})
        self.assertEqual(vel.scan_step_logs(None), {})

    def test_two_sections_keep_the_maximum_not_the_sum(self):
        self.ecrire(
            "4.3.j_migrate-database.log",
            [section()]
            + self.bloc(16, 3)
            + [section()]
            + self.bloc(16, 5, "base.autre_vue_inventee"),
        )
        resume = vel.scan_step_logs(self.dossier)["16.0"]
        self.assertEqual(resume["total"], 5)
        self.assertEqual(resume["attempts"], 2)
        self.assertEqual(resume["rows"][0]["view"], "base.autre_vue_inventee")

    def test_files_with_two_letters_are_both_read(self):
        self.ecrire("4.0.i_migrate-database.log", [section()] + self.bloc(13, 2))
        self.ecrire("4.2.j_migrate-database.log", [section()] + self.bloc(15, 1))
        self.ecrire("4.2.h_check-the-modules.log", self.bloc(15, 9))
        resultat = vel.scan_step_logs(self.dossier)
        self.assertEqual(resultat["13.0"]["total"], 2)
        self.assertEqual(resultat["15.0"]["total"], 1)

    def test_identical_messages_make_one_row(self):
        self.ecrire("4.5.j_migrate-database.log", [section()] + self.bloc(18, 50))
        resume = vel.scan_step_logs(self.dossier)["18.0"]
        self.assertEqual(resume["total"], 50)
        self.assertEqual(resume["distinct"], 1)
        self.assertEqual(len(resume["rows"]), 1)
        self.assertEqual(resume["rows"][0]["count"], 50)
        self.assertEqual(resume["by_kind"], {"not_located": 50})
        self.assertEqual(resume["dropped"], 0)

    def test_rows_are_capped(self):
        lignes = [section()]
        for i in range(vel.MAX_ROWS + 7):
            lignes += self.bloc(18, 1, f"base.vue_inventee_{i}")
        self.ecrire("4.5.j_migrate-database.log", lignes)
        resume = vel.scan_step_logs(self.dossier)["18.0"]
        self.assertEqual(len(resume["rows"]), vel.MAX_ROWS)
        self.assertEqual(resume["dropped"], 7)
        self.assertEqual(resume["distinct"], vel.MAX_ROWS + 7)

    def test_lines_of_another_database_are_not_counted(self):
        autre = custom(16, "base.vue_inventee", "res.partner", "x")
        autre[0] = autre[0].replace(f"{DB}_upgrade_16", f"{DB}_upgrade_15")
        inconnue = custom(16, "base.vue_inventee", "res.partner", "x")
        inconnue[0] = inconnue[0].replace(f"{DB}_upgrade_16", "?")
        self.ecrire(
            "4.3.j_migrate-database.log",
            [section()] + self.bloc(16, 2) + autre + inconnue,
        )
        resultat = vel.scan_step_logs(self.dossier)
        self.assertEqual(resultat["16.0"]["total"], 2)
        self.assertEqual(resultat["16.0"]["attempts"], 1)
        self.assertNotIn("15.0", resultat)

    def test_previous_hop_database_is_not_an_attempt_of_that_hop(self):
        self.ecrire("4.0.j_migrate-database.log", [section()] + self.bloc(13, 2))
        self.ecrire(
            "4.1.j_migrate-database.log",
            [section()]
            + self.bloc(13, 3, "base.autre_vue_inventee")
            + [head(14, "loading base/views/vue.xml", "odoo.modules.loading", "INFO")],
        )
        resultat = vel.scan_step_logs(self.dossier)
        self.assertEqual(resultat["13.0"]["total"], 2)
        self.assertEqual(resultat["13.0"]["attempts"], 1)
        self.assertEqual(resultat["13.0"]["rows"][0]["view"], "base.vue_inventee")

    def test_hop_file_without_its_own_database_counts_for_no_hop(self):
        self.ecrire("4.0.j_migrate-database.log", [section()] + self.bloc(13, 2))
        self.ecrire(
            "4.1.j_migrate-database.log",
            [section()] + self.bloc(13, 3, "base.autre_vue_inventee"),
        )
        resultat = vel.scan_step_logs(self.dossier)
        self.assertEqual(resultat["13.0"]["total"], 2)
        self.assertEqual(resultat["13.0"]["attempts"], 1)

    def test_hop_14_is_not_logged(self):
        self.ecrire(
            "4.1.j_migrate-database.log",
            [
                section(),
                head(14, "loading base/views/vue.xml", "odoo.modules.loading", "INFO"),
            ],
        )
        self.ecrire(
            "4.2.j_migrate-database.log",
            [
                section(),
                head(15, "loading base/views/vue.xml", "odoo.modules.loading", "INFO"),
            ],
        )
        resultat = vel.scan_step_logs(self.dossier)
        self.assertFalse(resultat["14.0"]["logged"])
        self.assertEqual(resultat["14.0"]["total"], 0)
        self.assertEqual(resultat["14.0"]["attempts"], 0)
        self.assertTrue(resultat["15.0"]["logged"])
        self.assertEqual(resultat["15.0"]["total"], 0)


if __name__ == "__main__":
    unittest.main()
