#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""La page « Contactez-nous » garde son formulaire de piste après la 15.

Jusqu'à la 14, une extension met le formulaire à la place du bouton
« Envoyez-nous un email » ; la 15 la retire. contactus_form_bake.py
l'inscrit dans la page avant la montée, contactus_form_repair.py le
greffe dans une base déjà migrée en 16+.
"""

import ast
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

import contactus_form_bake as bake  # noqa: E402
import contactus_form_repair as repair  # noqa: E402
from script.todo import todo_i18n  # noqa: E402

PAGE = """<t t-name="website.contactus"><t t-call="website.layout">
<div id="wrap"><p>Texte du site</p>
<div class="text-center" name="mail_button"><a id="o_contact_mail">Mail</a></div>
</div></t></t>"""

GENERIQUE = """<t t-name="website.contactus"><t t-call="website.layout">
<t t-set="contactus_form_values" t-value="{}"/>
<span class="hidden" data-for="contactus_form"/>
<div id="wrap"><section class="s_website_form"><div class="container">
<form id="contactus_form" data-model_name="mail.mail">
<div class="s_website_form_field s_website_form_custom">
<input class="form-control s_website_form_input" name="name"/></div>
<div class="s_website_form_field s_website_form_custom">
<input class="form-control s_website_form_input" name="company"/></div>
<div class="s_website_form_field s_website_form_model_required">
<input class="form-control s_website_form_input" name="subject"/></div>
<div class="s_website_form_field s_website_form_dnone">
<input class="form-control s_website_form_input" name="email_to"/></div>
</form></div></section></div></t></t>"""


def fonctions_du_shell():
    """Les fonctions du script de réparation, sans l'exécuter sur une base."""
    source = repair.build_script(True).split("\ntry:\n")[0]
    espace = {}
    exec(compile(source, "repair", "exec"), espace)
    return espace


class TestTheGraft(unittest.TestCase):
    def setUp(self):
        self.greffer = fonctions_du_shell()["greffer"]

    def test_the_button_becomes_a_lead_form(self):
        from lxml import etree

        arbre = etree.fromstring(self.greffer(PAGE, GENERIQUE, True))
        self.assertFalse(arbre.xpath("//div[@name='mail_button']"))
        form = arbre.xpath("//form[@id='contactus_form']")[0]
        self.assertEqual(form.get("data-model_name"), "crm.lead")
        noms = [e.get("name") for e in form.xpath(".//input")]
        self.assertEqual(noms, ["contact_name", "partner_name", "name"])
        # Le texte du site reste, et l'ancre de website_crm arrive.
        self.assertTrue(arbre.xpath("//p[.='Texte du site']"))
        self.assertTrue(arbre.xpath("//t[@t-set='contactus_form_values']"))
        champ = form.xpath(".//input[@name='contact_name']/..")[0]
        self.assertNotIn("s_website_form_custom", champ.get("class"))

    def test_without_crm_the_generic_form_stays(self):
        from lxml import etree

        arbre = etree.fromstring(self.greffer(PAGE, GENERIQUE, False))
        form = arbre.xpath("//form[@id='contactus_form']")[0]
        self.assertEqual(form.get("data-model_name"), "mail.mail")

    def test_a_page_with_its_form_is_left_alone(self):
        greffe = self.greffer(PAGE, GENERIQUE, True)
        self.assertIsNone(self.greffer(greffe, GENERIQUE, True))


class TestTheShellScripts(unittest.TestCase):
    def test_both_scripts_parse(self):
        for module in (bake, repair):
            for dry in (True, False):
                ast.parse(module.build_script(dry))

    def test_the_bake_hides_the_extensions_behind_inactive_copies(self):
        script = bake.build_script(False)
        self.assertIn('"website_form.contactus_form"', script)
        self.assertIn('"website_crm.contactus_form"', script)
        self.assertIn("SET active = false, inherit_id", script)
        self.assertIn("INSERT INTO ir_translation", script)

    def test_the_bake_runs_only_on_14(self):
        with mock.patch.object(
            bake.report, "database_version", return_value="15.0"
        ), mock.patch.object(bake, "run") as run:
            self.assertEqual(bake.main(["-d", "db", "--apply"]), 0)
        run.assert_not_called()

    def test_the_repair_needs_16(self):
        with mock.patch.object(
            repair.report, "database_version", return_value="15.0"
        ), mock.patch.object(repair, "run") as run, mock.patch(
            "builtins.print"
        ):
            self.assertEqual(repair.main(["-d", "db"]), 0)
        run.assert_not_called()

    def test_the_dry_run_reports_what_is_left(self):
        rapport = {
            "pages": [
                {"view": 1, "form": True, "key": True, "model": "crm.lead"}
            ],
            "dropped": ["/contactus-1"],
        }
        with mock.patch.object(
            repair.report, "database_version", return_value="18.0"
        ), mock.patch.object(
            repair.report, "read_settings", return_value={}
        ), mock.patch.object(
            repair, "run", return_value=rapport
        ), mock.patch(
            "builtins.print"
        ):
            self.assertEqual(repair.main(["-d", "db"]), 1)


class Vue:
    """Une vue d'extension réduite à son nom et à un remplacement xpath."""

    def __init__(self, nom, cible, contenu):
        self.nom, self.cible, self.contenu = nom, cible, contenu


def appliquer(vue, arbre):
    from lxml import etree

    noeuds = arbre.xpath(vue.cible)
    if not noeuds:
        raise ValueError(f"Element {vue.cible} cannot be located")
    noeuds[0].getparent().replace(noeuds[0], etree.fromstring(vue.contenu))
    return arbre


class TestTheBakeChain(unittest.TestCase):
    """L'extension de site périmée cède la place à la vue de son module."""

    def setUp(self):
        from lxml import etree

        self.source = etree.fromstring(PAGE)
        self.form = Vue(
            "x_form",
            "//div[@name='mail_button']",
            '<form id="contactus_form"><input name="name"/></form>',
        )
        self.module = Vue(
            "x_crm_module",
            "//input[@name='name']",
            '<input name="contact_name"/>',
        )
        # La copie de site d'une version plus ancienne vise encore le bouton
        # que l'extension précédente a déjà remplacé.
        self.perimee = Vue(
            "x_crm_site", "//div[@name='mail_button']", "<p>ancien</p>"
        )

    def test_a_stale_site_copy_falls_back_to_its_module_view(self):
        perimees = []
        arbre = bake.apply_chain(
            "page",
            self.source,
            {"page": [self.form], self.form: [self.perimee]},
            appliquer,
            lambda vue: self.module if vue is self.perimee else None,
            perimees,
        )
        self.assertTrue(arbre.xpath("//input[@name='contact_name']"))
        self.assertFalse(arbre.xpath("//p[.='ancien']"))
        self.assertEqual(perimees, [(self.perimee, self.module)])

    def test_without_a_module_view_the_error_stands(self):
        with self.assertRaises(ValueError):
            bake.apply_chain(
                "page",
                self.source,
                {"page": [self.form], self.form: [self.perimee]},
                appliquer,
                lambda vue: None,
                [],
            )

    def test_a_valid_chain_applies_unchanged(self):
        perimees = []
        arbre = bake.apply_chain(
            "page",
            self.source,
            {"page": [self.form], self.form: [self.module]},
            appliquer,
            lambda vue: None,
            perimees,
        )
        self.assertTrue(arbre.xpath("//input[@name='contact_name']"))
        self.assertEqual(perimees, [])

    def test_the_shell_script_carries_the_chain(self):
        script = bake.build_script(False)
        self.assertIn("def apply_chain(", script)
        self.assertNotIn("_apply_view_inheritance(source", script)

    def test_without_website_the_bake_does_nothing(self):
        with mock.patch.object(
            bake.report, "database_version", return_value="14.0"
        ), mock.patch.object(
            bake.report, "module_installed", return_value=False
        ), mock.patch.object(
            bake, "run"
        ) as run, mock.patch(
            "builtins.print"
        ) as sortie:
            self.assertEqual(bake.main(["-d", "test_db", "--apply"]), 0)
        run.assert_not_called()
        self.assertTrue(sortie.call_args[0][0].startswith("ℹ"))


class TestTheMigrationRunsIt(unittest.TestCase):
    def test_the_bake_comes_before_openupgrade_15(self):
        chemin = os.path.join(
            os.path.dirname(__file__),
            "..",
            "script",
            "todo",
            "todo_upgrade.py",
        )
        with open(chemin, encoding="utf-8") as fichier:
            source = fichier.read()
        bake_at = source.index(
            "./script/odoo/migration/contactus_form_bake.py"
        )
        self.assertIn(
            "if next_version == 15:", source[bake_at - 300 : bake_at]
        )
        # OpenUpgrade est lancé par la commande cmd_upgrade, plus bas, après
        # les réparations qui le précèdent dans le même palier.
        self.assertLess(source.index("cmd_upgrade,", bake_at) - bake_at, 3000)


class TestTheMessagesAreTranslated(unittest.TestCase):
    def test_every_key_exists_in_both_languages(self):
        for cle in (
            "The contact page already has its form.",
            "Contact page",
            "form",
            "key restored",
            "Duplicate page removed",
            "Dry-run. Add --apply to repair",
            "Contact page repaired in",
            "The contact form repair needs Odoo 16 or later:",
            "Dry-run. Add --apply to write the form into the page of",
            "Form written into the contact page of",
            "The website module is not installed in",
            "Outdated website copy replaced by its module view:",
        ):
            entree = todo_i18n.TRANSLATIONS.get(cle)
            self.assertIsNotNone(entree, cle)
            self.assertTrue(entree.get("fr") and entree.get("en"), cle)


if __name__ == "__main__":
    unittest.main()
