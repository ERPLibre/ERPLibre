#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Une page de site ne part pas avec la vue de module qu'elle remplace.

Quand une version ne livre plus une vue de module, la mise à jour supprime
la vue générique, et Odoo supprime avec elle chaque copie de site de même
clé. La page réécrite pour le site disparaît donc sans qu'aucune erreur ne
le dise. La détecter, et lui donner une clé à elle, la garde.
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

import check_cow_views as check  # noqa: E402
import neutralize_cow_views as neutralize  # noqa: E402
from script.todo import todo_i18n  # noqa: E402


class TestTheDoomedPagesAreFound(unittest.TestCase):
    def test_only_a_page_without_counterpart_in_the_target_is_doomed(self):
        # 101 : la cible ne livre plus la vue → condamnée.
        # 102 : la cible livre encore la vue → la mise à jour la garde.
        sortie = "101|website.aboutus|1\n102|website.contactus|1\n"
        sans_cible = [(101, "website.aboutus", "primary", "1")]
        with mock.patch.object(check, "run_sql", return_value=sortie):
            self.assertEqual(
                check.doomed_with_generic("db", "odoo14.0", sans_cible),
                [(101, "website.aboutus", "1")],
            )

    def test_nothing_without_counterpart_means_no_query(self):
        with mock.patch.object(check, "run_sql") as run_sql:
            self.assertEqual(check.doomed_with_generic("db", "x", []), [])
        run_sql.assert_not_called()

    def test_the_query_keeps_only_page_copies_of_module_views(self):
        sql = check.SQL_PAGE_COPIES_OF_MODULE_VIEWS
        # Une page : pas d'inherit_id. Une copie d'extension part de toute
        # façon avec son parent, par la clé étrangère.
        self.assertIn("c.inherit_id IS NULL", sql)
        self.assertIn("c.website_id IS NOT NULL", sql)
        # La générique est une vue de MODULE : son xml id est sa clé.
        self.assertIn("d.module || '.' || d.name = g.key", sql)


class TestAQualifiedIdIsStillAModuleView(unittest.TestCase):
    """`<template id="website.contactus">` déclare la même vue que
    `id="contactus"` : la lire comme absente détache la page de site, et la
    mise à jour crée alors une seconde page « -1 » à l'URL voisine."""

    def ecrire(self, dossier, ident):
        os.makedirs(os.path.join(dossier, "website", "data"))
        with open(
            os.path.join(dossier, "website", "data", "d.xml"), "w"
        ) as fichier:
            fichier.write(
                f'<odoo><template id="{ident}" name="x"><div/></template>'
                "</odoo>"
            )
        return os.path.join(dossier, "website")

    def test_both_spellings_are_found(self):
        import tempfile

        for ident in ("contactus", "website.contactus"):
            with tempfile.TemporaryDirectory() as dossier:
                module = self.ecrire(dossier, ident)
                self.assertEqual(
                    check.declared_view_shape(module, "contactus"),
                    ("primary", False),
                    ident,
                )

    def test_another_module_prefix_is_not_this_view(self):
        import tempfile

        with tempfile.TemporaryDirectory() as dossier:
            module = self.ecrire(dossier, "autre.contactus")
            self.assertIsNone(check.declared_view_shape(module, "contactus"))


class TestTheDetachKeepsThePage(unittest.TestCase):
    def setUp(self):
        self.sql = []
        patcher = mock.patch.object(
            neutralize,
            "run_psql",
            side_effect=lambda db, sql: self.sql.append(sql) or "1",
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_key_is_renamed_and_the_page_stays_active(self):
        self.assertEqual(neutralize.detach("db", [1107]), 1)
        sql = self.sql[0]
        self.assertIn("key = key || '_page' || id", sql)
        self.assertNotIn("active", sql)
        self.assertIn("website_id IS NOT NULL", sql)

    def test_a_second_run_does_not_suffix_twice(self):
        neutralize.detach("db", [1107])
        self.assertIn("key NOT LIKE '%_page' || id", self.sql[0])

    def test_the_restore_strips_exactly_the_suffix(self):
        neutralize.restore_detached("db")
        self.assertIn(
            "left(key, length(key) - length('_page' || id))", self.sql[0]
        )

    def test_nothing_to_detach_writes_nothing(self):
        self.assertEqual(neutralize.detach("db", []), 0)
        self.assertEqual(self.sql, [])

    def test_the_restore_gives_back_the_module_key(self):
        # Le motif SQL, rejoué en Python sur une clé réelle.
        cle, view_id = "website.aboutus_page1107", 1107
        suffixe = f"{neutralize.DETACH_SUFFIX}{view_id}"
        self.assertTrue(cle.endswith(suffixe))
        self.assertEqual(cle[: len(cle) - len(suffixe)], "website.aboutus")


class TestTheMessagesAreTranslated(unittest.TestCase):
    def test_every_key_exists_in_both_languages(self):
        for cle in (
            "website page(s) would be deleted with the module view",
            "they replace, which",
            "no longer ships:",
            "Keep them by detaching their key:",
            "No website page is deleted with its module view in",
            "Dry-run. Add --apply to give them a key of their own;",
            "they stay active and keep their URL.",
            "website page(s) detached: they stay active",
            "and keep their URL. Undo with --detach --restore.",
            "detached website page(s) given back their",
            "key on",
        ):
            entree = todo_i18n.TRANSLATIONS.get(cle)
            self.assertIsNotNone(entree, cle)
            self.assertTrue(entree.get("fr") and entree.get("en"), cle)


if __name__ == "__main__":
    unittest.main()
