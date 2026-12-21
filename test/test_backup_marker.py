# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le marqueur que la migration ajoute à son zip final."""
import contextlib
import glob
import io
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, RACINE)

from script.database import backup_marker as bm  # noqa: E402
from script.todo.todo_upgrade import TodoUpgrade  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.zip = os.path.join(self._tmp.name, "finale.zip")
        with zipfile.ZipFile(self.zip, "w") as z:
            z.writestr("dump.sql", "x" * 100)
            z.writestr("filestore/ab/cd", "y")


class TestMarquer(Base):
    def test_le_marqueur_se_relit(self):
        self.assertTrue(bm.mark(self.zip, {"production": True}))
        self.assertEqual(bm.read(self.zip), {"production": True})
        self.assertTrue(bm.is_production(self.zip))

    def test_la_sauvegarde_d_odoo_reste_intacte(self):
        bm.mark(self.zip, {"production": True})
        with zipfile.ZipFile(self.zip) as z:
            self.assertEqual(z.read("dump.sql"), b"x" * 100)
            self.assertEqual(
                sorted(z.namelist()), ["dump.sql", bm.MEMBER, "filestore/ab/cd"]
            )

    def test_jamais_deux_fois(self):
        bm.mark(self.zip, {"production": True})
        self.assertFalse(bm.mark(self.zip, {"production": False}))
        self.assertTrue(bm.is_production(self.zip))

    def test_sans_marqueur_ni_zip_rien_n_echoue(self):
        self.assertEqual(bm.read(self.zip), {})
        self.assertEqual(bm.read(os.path.join(self._tmp.name, "absent.zip")), {})
        faux = os.path.join(self._tmp.name, "faux.zip")
        with open(faux, "w") as fichier:
            fichier.write("pas un zip")
        self.assertEqual(bm.read(faux), {})

    def test_un_marqueur_neutralise_n_est_pas_la_production(self):
        bm.mark(self.zip, {"production": False})
        self.assertFalse(bm.is_production(self.zip))


class TestDbLoad(Base):
    def test_le_zip_positionnel_ou_par_image(self):
        self.assertEqual(bm.load_zip(["base", "/x/a.zip"]), ("/x/a.zip", False))
        self.assertEqual(
            bm.load_zip(["-f", "--image", "nom", "--move"]),
            (os.path.join(".", "image_db", "nom.zip"), True),
        )
        self.assertEqual(bm.load_zip(["--image=/y/b"]), ("/y/b.zip", False))
        self.assertEqual(bm.load_zip(["base"]), (None, False))

    def test_avertit_une_copie_de_production(self):
        bm.mark(self.zip, {"production": True})
        message = bm.warn_load(["db", "load", "base", self.zip])
        self.assertIn("--move", message)
        self.assertIn(self.zip, message)

    def test_silence_avec_move_ou_sans_marqueur(self):
        self.assertEqual(bm.warn_load(["db", "load", "base", self.zip]), "")
        bm.mark(self.zip, {"production": True})
        self.assertEqual(bm.warn_load(["db", "load", "--move", "b", self.zip]), "")
        self.assertEqual(bm.warn_load(["db", "dump", "b", self.zip]), "")

    def test_la_ligne_de_commande_sort_toujours_en_zero(self):
        bm.mark(self.zip, {"production": True})
        erreur = io.StringIO()
        with contextlib.redirect_stderr(erreur):
            code = bm.main(["--warn-load", "db", "load", "b", self.zip])
        self.assertEqual(code, 0)
        self.assertIn("production", erreur.getvalue())

    def test_odoo_bin_sh_l_appelle_avant_de_charger(self):
        with open(os.path.join(RACINE, "odoo_bin.sh"), encoding="utf-8") as f:
            source = f.read()
        appel = source.index("backup_marker.py --warn-load")
        self.assertLess(appel, source.index('case "${1:-}" in'))
        self.assertLess(source.index("ERPLIBRE_ODOO_CLI_LEGACY:-}\" ]; then\n  python3"), appel)

    def test_tourne_sous_le_python_3_7_du_checkout(self):
        venvs = sorted(glob.glob(os.path.join(RACINE, ".venv.odoo1[23].0_*")))
        pythons = [os.path.join(v, "bin", "python") for v in venvs]
        pythons = [p for p in pythons if os.access(p, os.X_OK)]
        if not pythons:
            self.skipTest("aucun venv Odoo 12 ou 13 dans ce checkout")
        bm.mark(self.zip, {"production": True})
        fait = subprocess.run(
            [pythons[0], os.path.join(RACINE, "script", "database", "backup_marker.py"),
             "--warn-load", "db", "load", "b", self.zip],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60,
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("--move", fait.stderr)


class TestLaMigrationMarque(Base):
    def migration(self, neutralize):
        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.dct_progression = {"target_odoo_version": "18.0"}
        if neutralize is not None:
            obj.dct_progression["config_neutralize"] = neutralize
        obj.mark_final_backup(self.zip)
        return bm.read(self.zip)

    def test_la_production_est_marquee(self):
        self.assertEqual(
            self.migration(False), {"production": True, "target_version": "18.0"}
        )

    def test_une_copie_neutralisee_est_marquee_comme_telle(self):
        self.assertFalse(bm.is_production(self.zip) or self.migration(True)["production"])

    def test_sans_decision_rien_n_est_ecrit(self):
        self.assertEqual(self.migration(None), {})

    def test_le_marqueur_ne_nomme_rien(self):
        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.dct_progression = {
            "config_neutralize": False,
            "config_database_name": "base_inventee_73",
            "migration_file": "/x/base_inventee_73.zip",
        }
        obj.mark_final_backup(self.zip)
        with zipfile.ZipFile(self.zip) as z:
            self.assertNotIn(b"base_inventee_73", z.read(bm.MEMBER))

    def test_un_zip_illisible_n_arrete_pas_la_migration(self):
        with open(self.zip, "w") as fichier:
            fichier.write("abime")
        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.dct_progression = {"config_neutralize": False}
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            obj.mark_final_backup(self.zip)
        self.assertIn("⚠", sortie.getvalue())

    def test_appele_apres_un_dump_reussi(self):
        import inspect

        source = inspect.getsource(TodoUpgrade.prompt_final_backup)
        self.assertLess(
            source.index('self.dct_progression["final_backup"] = chemin'),
            source.index("self.mark_final_backup(chemin)"),
        )


if __name__ == "__main__":
    unittest.main()
