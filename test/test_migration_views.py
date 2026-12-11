#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les vues modifiées d'une migration, lues dans ses instantanés."""

import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

from script.todo import migration_views as mv  # noqa: E402
from script.todo import todo_i18n  # noqa: E402

STD = '<t t-name="x_site.x_home"><div id="wrap"/></t>'
COPIE = '<t name="Home" t-name="x_site.x_home"><div id="wrap"><p>x_ajout</p></div></t>'


def vue(id_, key, arch, **kw):
    dct = {
        "id": str(id_),
        "key": key,
        "name": key,
        "website_id": "1",
        "active": "True",
        "mode": "primary",
        "arch_db": arch,
        "arch_md5": str(hash(arch)),
        "arch_len": str(len(arch)),
    }
    dct.update(kw)
    return dct


class Base(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "en"
        self.racine = tempfile.mkdtemp(prefix="migration_views_")
        self.addCleanup(shutil.rmtree, self.racine, ignore_errors=True)

    def instantane(self, version, phase, vues, base="x_db_neutralize"):
        dossier = os.path.join(
            self.racine, "private", "odoo", "migration",
            f"{base}_upgrade_{version}", "cow_snapshots",
        )
        os.makedirs(dossier, exist_ok=True)
        with open(os.path.join(dossier, f"{phase}_{version}.json"), "w") as fh:
            json.dump({"views": vues}, fh)


class TestTimeline(Base):
    def test_snapshots_in_migration_order_for_both_namings(self):
        self.instantane(14, "after", [])
        self.instantane(13, "after", [])
        self.instantane(13, "before", [])
        self.instantane(14, "before", [], base="x_db")
        etapes = [(v, p) for v, p, _c in mv.snapshot_files("x_db", self.racine)]
        self.assertEqual(
            etapes, [(13, "before"), (13, "after"), (14, "before"), (14, "after")]
        )

    def test_a_view_is_followed_by_key_and_impacts_are_attributed(self):
        self.instantane(13, "before", [vue(5, "x_site.x_home", COPIE), vue(6, "x_site.x_gone", COPIE)])
        # Le palier recrée la copie sous un nouvel id, même arch.
        self.instantane(13, "after", [vue(9, "x_site.x_home", COPIE), vue(6, "x_site.x_gone", COPIE)])
        # L'outil archive une copie avant le palier suivant, une autre part.
        self.instantane(14, "before", [vue(9, "zz_cow_archive.x_site.x_home", COPIE, active="False")])
        self.instantane(14, "after", [vue(9, "zz_cow_archive.x_site.x_home", COPIE, active="False")])
        items, etapes = mv.timeline("x_db", self.racine)
        self.assertEqual(len(etapes), 4)
        par_cle = {i["key"]: i for i in items}
        home = par_cle["x_site.x_home"]
        self.assertEqual(home["first_impact"], "hop 13")
        self.assertIn("recreated under a new id", home["events"][0]["change"])
        self.assertEqual(home["events"][1]["when"], "tool, before hop 14")
        self.assertIn("archived by the tool", home["events"][1]["change"])
        self.assertIn("deactivated", home["events"][1]["change"])
        self.assertTrue(home["present_at_end"])
        gone = par_cle["x_site.x_gone"]
        self.assertFalse(gone["present_at_end"])
        self.assertEqual(gone["events"][0]["change"], "disappeared")
        self.assertEqual(gone["last"][0], "after_13")

    def test_odoo_version_of_a_snapshot(self):
        self.assertEqual(mv.odoo_version("before_13"), 12)
        self.assertEqual(mv.odoo_version("after_13"), 13)
        self.assertIsNone(mv.odoo_version("x"))


class TestStandard(Base):
    def test_the_snapshot_standard_comes_first(self):
        arch, origine = mv.standard_arch(
            vue(1, "x_site.x_home", COPIE, std_arch_db=json.dumps({"en_US": STD})),
            13, [self.racine],
        )
        self.assertEqual(arch, STD)
        self.assertEqual(origine, "standard view of the database")

    def test_the_module_file_declaring_the_key_is_found(self):
        dossier = os.path.join(self.racine, "odoo13.0", "x_repo", "x_site", "views")
        os.makedirs(dossier)
        with open(os.path.join(dossier, "x.xml"), "w") as fh:
            fh.write('<odoo><template id="x_home" name="Home"><div id="wrap"/></template></odoo>')
        arch, origine = mv.standard_arch(vue(1, "x_site.x_home", COPIE), 13, [self.racine])
        self.assertIn('<div id="wrap" />', arch)
        self.assertEqual(origine, os.path.join("x_site", "views", "x.xml"))
        arch, origine = mv.standard_arch(vue(2, "x_site.x_page_12", COPIE), 13, [self.racine])
        self.assertIsNone(arch)
        self.assertIn("page or block created on the site", origine)

    def test_diff_ignores_the_wrapper_and_shows_the_addition(self):
        lignes = mv.diff_lines(STD, json.dumps({"en_US": COPIE}))
        self.assertIn("+  <p>x_ajout</p>", lignes)
        self.assertIn("+</div>", lignes)
        self.assertFalse([l for l in lignes if "t-name" in l])
        self.assertEqual(mv.diff_lines(STD, STD), [])


if __name__ == "__main__":
    unittest.main()
