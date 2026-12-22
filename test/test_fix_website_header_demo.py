#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""L'en-tête du site et la démo d'Odoo après le palier 17.

fix_website_header_demo.py fait correspondre l'en-tête de la source à un
en-tête de 17, garde un seul `template_header_*` actif par site, éteint le
texte et le bouton de démonstration de l'en-tête et remplace le bloc
d'entreprise factice de la page de remerciement.
"""

import os
import sys
import unittest
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)
sys.path.insert(
    0,
    os.path.normpath(
        os.path.join(
            os.path.dirname(__file__), "..", "script", "odoo", "migration"
        )
    ),
)

import fix_website_header_demo as fix  # noqa: E402

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))

H = "website.template_header_"

# Page de remerciement de série en 17 : le nom dans la liste.
MERCI_17 = """<t t-name="website.contactus_thanks"><t t-call="website.layout">
<div id="wrap"><div class="row">
<div class="col-lg-7"><h1>Merci</h1></div>
<div class="col-lg-4">
<ul class="list-unstyled mb-0 ps-2">
<li>My Company</li>
<li><span class="o_force_ltr">3575 Fake Buena Vista Avenue</span></li>
<li><span class="o_force_ltr">+1 555-555-5556</span></li>
<li><span>info@yourcompany.example.com</span></li>
</ul>
</div></div></div></t></t>"""

# Page de remerciement de série en 18 : le nom en titre au-dessus.
MERCI_18 = """<t t-name="website.contactus_thanks"><t t-call="website.layout">
<div id="wrap"><div class="row">
<div class="col-lg-6"><h1>Merci</h1></div>
<div class="col-lg-4 offset-lg-1">
<h5>Ma société</h5>
<ul class="list-unstyled mb-0 ps-2">
<li><span class="o_force_ltr">3575 Fake Buena Vista Avenue</span></li>
</ul>
</div></div></div></t></t>"""

# Une page retouchée : une liste réelle, sans marqueur de démonstration.
MERCI_REEL = """<t t-name="website.contactus_thanks"><div class="col-lg-4">
<h5>Atelier Exemple</h5><ul><li>12, rue Inventée</li></ul></div></t>"""


class TestSourceState(unittest.TestCase):
    def test_inactive_site_copy_masks_active_generic(self):
        rows = [
            (H + "default", "0", "t"),
            (H + "default", "1", "f"),
            (H + "centered_logo", "1", "t"),
            ("website.header_call_to_action", "0", "t"),
        ]
        etat = fix.source_state(rows, ["1"])
        self.assertEqual(etat[1]["headers"], [H + "centered_logo"])
        self.assertTrue(etat[1]["cta"])
        self.assertIsNone(etat[1]["text"])

    def test_generic_applies_without_site_copy(self):
        rows = [(H + "default", 0, True), (H + "hamburger", 0, False)]
        etat = fix.source_state(rows, [3])
        self.assertEqual(etat[3]["headers"], [H + "default"])

    def test_site_zones_listed_separately(self):
        rows = [
            (H + "slogan", "2", "t"),
            (H + "slogan_oe_structure_header_slogan_1", "2", "t"),
        ]
        etat = fix.source_state(rows, [2])
        self.assertEqual(etat[2]["headers"], [H + "slogan"])
        self.assertEqual(
            etat[2]["zones"], [H + "slogan_oe_structure_header_slogan_1"]
        )

    def test_old_version_has_no_header(self):
        etat = fix.source_state([], [1])
        self.assertEqual(etat[1]["headers"], [])
        self.assertIsNone(etat[1]["cta"])


class TestDesiredHeader(unittest.TestCase):
    def voulu(self, lst):
        return fix.desired_header(lst, fix.REMOVED_HEADERS, fix.REMOVED_ALIGNS)

    def test_every_removed_header_maps_to_a_17_header(self):
        for cle in fix.REMOVED_HEADERS:
            main, align = self.voulu([cle])
            self.assertIn(main, fix.MAIN_HEADERS_17, cle)
            if align:
                self.assertTrue(align.startswith(main + "_align"), cle)

    def test_centered_logo_becomes_centered_default(self):
        self.assertEqual(
            self.voulu([H + "centered_logo"]),
            (H + "default", H + "default_align_center"),
        )

    def test_removed_alignment_follows_its_target(self):
        self.assertEqual(
            self.voulu([H + "slogan", H + "slogan_align_right"]),
            (H + "default", H + "default_align_right"),
        )
        self.assertEqual(
            self.voulu([H + "hamburger", H + "hamburger_align_center"]),
            (H + "hamburger", None),
        )

    def test_kept_header_keeps_its_alignment(self):
        self.assertEqual(
            self.voulu([H + "default", H + "default_align_right"]),
            (H + "default", H + "default_align_right"),
        )

    def test_a_chosen_header_wins_over_the_default(self):
        self.assertEqual(
            self.voulu([H + "default", H + "boxed"]), (H + "boxed", None)
        )

    def test_no_header_in_source(self):
        self.assertEqual(self.voulu([]), (None, None))
        self.assertEqual(self.voulu([H + "mobile"]), (None, None))


class TestReplaceDemoContact(unittest.TestCase):
    def remplacer(self, arch):
        return fix.replace_demo_contact(
            arch, list(fix.DEMO_CONTACT), fix.COMPANY_CARD
        )

    def test_list_style_of_17(self):
        neuf = self.remplacer(MERCI_17)
        self.assertNotIn("Fake Buena Vista", neuf)
        self.assertNotIn("My Company", neuf)
        self.assertIn('t-field="res_company.partner_id"', neuf)
        self.assertIn("<h1>Merci</h1>", neuf)

    def test_heading_style_of_18_drops_the_heading(self):
        neuf = self.remplacer(MERCI_18)
        self.assertNotIn("Ma société", neuf)
        self.assertIn("res_company.partner_id", neuf)
        self.assertIn('class="col-lg-4 offset-lg-1"', neuf)

    def test_real_content_untouched_and_idempotent(self):
        self.assertIsNone(self.remplacer(MERCI_REEL))
        self.assertIsNone(self.remplacer(self.remplacer(MERCI_17)))


class TestPlaceholders(unittest.TestCase):
    def test_contained_placeholder_not_repeated(self):
        self.assertEqual(
            fix.find_placeholders(
                "Appelez +1 555-555-5556", ["+1 555-555-5556", "555-555-5556"]
            ),
            ["+1 555-555-5556"],
        )
        self.assertEqual(fix.find_placeholders(None, ["x"]), [])


class TestScriptAndData(unittest.TestCase):
    def test_script_compiles_with_its_pure_functions(self):
        data = fix.build_data(14, {1: {"headers": [], "zones": []}}, True)
        script = fix.build_script(data)
        compile(script, "shell", "exec")
        self.assertIn("def replace_demo_contact", script)
        self.assertIn('"website.header_%"', script)
        self.assertIn(fix.SENTINEL, script)

    def test_zones_kept_only_for_a_removed_header(self):
        etat = {
            1: {
                "headers": [H + "slogan"],
                "zones": [H + "slogan_oe_structure_header_slogan_1"],
            },
            2: {
                "headers": [H + "boxed"],
                "zones": [H + "boxed_oe_structure_header_boxed_1"],
            },
        }
        data = fix.build_data(14, etat, False)
        self.assertEqual(len(data["source"]["1"]["zones"]), 1)
        self.assertEqual(data["source"]["2"]["zones"], [])
        self.assertEqual(data["wanted"]["1"], (H + "default", None))
        self.assertFalse(data["dry"])

    def test_without_source_button_is_not_judged(self):
        data = fix.build_data(None, None, True)
        self.assertIsNone(data["source"])
        self.assertEqual(data["wanted"], {})


# La page /contactus de série en 18 : formulaire à gauche, bloc factice à
# droite sous un titre.
CONTACT_18 = """<t t-name="website.contactus"><t t-call="website.layout">
<div id="wrap"><section class="s_text_block"><div class="row">
<div class="col-lg-7"><section class="s_website_form"><form>
<span class="s_website_form_label_content">Your Company</span>
</form></section></div>
<div class="col-lg-4 offset-lg-1 mt-4 mt-lg-0">
<h5>Ma société</h5>
<ul class="list-unstyled mb-0 ps-2">
<li><span class="o_force_ltr">3575 Fake Buena Vista Avenue</span></li>
<li><span class="o_force_ltr">+1 555-555-5556</span></li>
</ul>
</div></div></section></div></t></t>"""


class TestTheContactPage(unittest.TestCase):
    def test_the_contact_page_gets_the_company_card(self):
        neuf = fix.replace_demo_contact(
            CONTACT_18, fix.DEMO_CONTACT, fix.COMPANY_CARD
        )
        self.assertNotIn("Fake Buena Vista", neuf)
        self.assertNotIn("<h5>", neuf)
        self.assertIn('t-field="res_company.partner_id"', neuf)
        # Le formulaire et sa colonne restent en place.
        self.assertIn("s_website_form_label_content", neuf)
        self.assertIn("col-lg-4 offset-lg-1", neuf)

    def test_both_contact_views_are_repaired(self):
        corps = fix.SCRIPT_BODY
        self.assertIn(
            'for cle in ("website.contactus", "website.contactus_thanks"):',
            corps,
        )

    def test_the_card_is_written_in_place_without_freezing_a_copy(self):
        corps = fix.SCRIPT_BODY.split("def carte_societe(", 1)[1]
        corps = corps.split("\ndef ", 1)[0]
        self.assertNotIn("arch_updated", corps)
        self.assertNotIn(".write(", corps)

    def test_the_form_label_is_not_called_demo_content(self):
        donnees = fix.build_data(17, {}, True)
        self.assertNotIn("Your Company", donnees["placeholders"])
        self.assertIn("Fake Buena Vista Avenue", donnees["placeholders"])
        self.assertEqual(
            [],
            fix.find_placeholders(
                CONTACT_18.split("<h5>")[0], donnees["placeholders"]
            ),
        )


class TestMain(unittest.TestCase):
    def setUp(self):
        installe = mock.patch.object(
            fix.report, "module_installed", return_value=True
        )
        self.module_installed = installe.start()
        self.addCleanup(installe.stop)

    def test_without_website_nothing_runs(self):
        self.module_installed.return_value = False
        with mock.patch.object(
            fix.report, "database_version", return_value="18.0"
        ), mock.patch.object(fix, "run") as run, mock.patch(
            "builtins.print"
        ) as sortie:
            self.assertEqual(fix.main(["-d", "base_inventee", "--apply"]), 0)
        run.assert_not_called()
        self.module_installed.assert_called_with("base_inventee", "website")
        self.assertTrue(sortie.call_args[0][0].startswith("ℹ"))

    def test_the_shell_reads_the_website_models_inside_its_try(self):
        avant, apres = fix.SCRIPT_BODY.split("\ntry:\n", 1)
        self.assertNotIn('env["theme.utils"]', avant)
        self.assertIn('env["theme.utils"]', apres)

    def test_before_17_nothing_runs(self):
        with mock.patch.object(
            fix.report, "database_version", return_value="16.0"
        ), mock.patch.object(fix, "run") as run, mock.patch("builtins.print"):
            self.assertEqual(fix.main(["-d", "base_inventee"]), 0)
        run.assert_not_called()

    def test_dry_run_with_actions_returns_1(self):
        rapport = {
            "sites": [
                {
                    "site": 1,
                    "actions": [
                        {
                            "action": "disable",
                            "key": "website.header_text_element",
                            "reason": "demo_text",
                        }
                    ],
                }
            ],
            "warnings": [],
            "placeholders": [
                {"site": 1, "view": 9, "key": "k", "url": "/x", "found": ["y"]}
            ],
        }
        with mock.patch.object(
            fix.report, "database_version", return_value="18.0"
        ), mock.patch.object(fix, "run", return_value=rapport), mock.patch(
            "builtins.print"
        ):
            self.assertEqual(fix.main(["-d", "base_inventee"]), 1)
            self.assertEqual(fix.main(["-d", "base_inventee", "--apply"]), 0)

    def test_error_returns_2(self):
        with mock.patch.object(
            fix.report, "database_version", return_value="17.0"
        ), mock.patch.object(
            fix, "run", return_value={"error": "boom"}
        ), mock.patch(
            "builtins.print"
        ):
            self.assertEqual(fix.main(["-d", "base_inventee"]), 2)


class TestHook(unittest.TestCase):
    def test_upgrade_runs_the_repair_from_17(self):
        with open(
            os.path.join(RACINE, "script", "todo", "todo_upgrade.py"),
            encoding="utf-8",
        ) as fichier:
            source = fichier.read()
        position = source.index("fix_website_header_demo.py")
        avant = source[max(0, position - 1200) : position]
        self.assertIn("next_version >= 17", avant)
        self.assertIn("--apply", source[position : position + 400])


class TestTheRepairsAfterAHop(unittest.TestCase):
    """post_upgrade_repairs : une fois par palier, rejouée à la reprise."""

    def upgrade(self, progression=None):
        from script.todo.todo_upgrade import TodoUpgrade

        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.dct_progression = dict(progression or {})
        obj.commandes = []
        obj.run_captured = obj.commandes.append
        obj.write_config = lambda: None
        obj.renommages = []
        obj.rename_view_fields = lambda base, version: obj.renommages.append(
            (base, version)
        )
        obj.menus = []
        obj.repair_menu_actions = lambda base, version: obj.menus.append(
            (base, version)
        )
        return obj

    def test_from_17_both_tools_run_and_the_hop_is_marked(self):
        obj = self.upgrade()
        obj.post_upgrade_repairs("src", "src_upgrade_17", 17, 1, 3)
        self.assertEqual(len(obj.commandes), 2)
        self.assertIn("theme_palette_repair.py", obj.commandes[0])
        self.assertIn("fix_website_header_demo.py", obj.commandes[1])
        self.assertEqual(
            obj.dct_progression["state_4_post_repair_odoo_lst"],
            [False, True, False],
        )

    def test_a_marked_hop_runs_nothing(self):
        obj = self.upgrade({"state_4_post_repair_odoo_lst": [True]})
        obj.post_upgrade_repairs("src", "src_upgrade_18", 18, 0, 1)
        self.assertEqual(obj.commandes, [])
        self.assertEqual(obj.renommages, [])

    def test_every_hop_rewrites_the_renamed_fields_of_its_views(self):
        obj = self.upgrade()
        obj.post_upgrade_repairs("src", "src_upgrade_13", 13, 0, 1)
        self.assertEqual(obj.renommages, [("src_upgrade_13", "13.0")])
        self.assertEqual(obj.menus, [("src_upgrade_13", 13)])

    def test_before_14_nothing_runs_but_the_hop_is_marked(self):
        obj = self.upgrade()
        obj.post_upgrade_repairs("src", "src_upgrade_13", 13, 0, 1)
        self.assertEqual(obj.commandes, [])
        self.assertEqual(
            obj.dct_progression["state_4_post_repair_odoo_lst"], [True]
        )

    def test_the_resume_branch_calls_the_repairs_too(self):
        with open(
            os.path.join(RACINE, "script", "todo", "todo_upgrade.py"),
            encoding="utf-8",
        ) as fichier:
            source = fichier.read()
        branche = source.split(
            "t('Database upgrade already done for Odoo')", 1
        )[1][:900]
        self.assertIn("self.post_upgrade_repairs(", branche)


if __name__ == "__main__":
    unittest.main()
