#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le contrôle du filestore à la restauration, jusqu'au rapport HTML.

`db_restore.py --filestore_json` écrit le contrôle (comptes, rangement
proposé, réponse et sa provenance, comptes d'après), le pilote le reporte
dans la progression, `report_migration` l'affiche et `migration_archive`
l'archive dans le dossier de l'essai. Ni base ni Odoo : des dossiers
temporaires et un `check_filestore` dont seul le contrôle est simulé.
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)

from script.analyse import check_filestore  # noqa: E402
from script.database import db_restore  # noqa: E402
from script.odoo.migration import migration_archive as ma  # noqa: E402
from script.odoo.migration import report_migration as rm  # noqa: E402
from script.todo import auto_ask, migration_state  # noqa: E402

DATABASE = "base_essai_filestore"
VARIABLES = (
    auto_ask.ENV_ENABLED,
    auto_ask.ENV_DELAY,
    auto_ask.ENV_AUTO_FILE,
    auto_ask.ENV_PROMPT_FILE,
    auto_ask.ENV_ANSWERS_FILE,
)


def controle(root, placed, nested, missing=0, expected=3):
    return {
        "database": DATABASE,
        "zip": "img.zip",
        "expected": expected,
        "placed": placed,
        "nested": nested,
        "missing": missing,
        "nested_in_backup": 0,
        "root": root,
    }


class TestRecordWrittenByTheRestore(unittest.TestCase):
    """`verify_filestore` écrit l'enregistrement, rangement compris."""

    def setUp(self):
        self.racine = tempfile.mkdtemp()
        self.base = os.path.join(self.racine, DATABASE)
        # Un fichier déjà en place et sa copie nichée identique, plus un
        # fichier seulement niché : un doublon à effacer, un à remonter.
        for chemin in ("aa/deja", "filestore/aa/deja", "filestore/bb/absent"):
            complet = os.path.join(self.base, chemin)
            os.makedirs(os.path.dirname(complet), exist_ok=True)
            with open(complet, "w", encoding="utf-8") as handle:
                handle.write("x")
        self.image = os.path.join(self.racine, "img.zip")
        open(self.image, "w").close()
        self.json = os.path.join(self.racine, "out", "restore.json")
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        for nom in VARIABLES:
            os.environ.pop(nom, None)

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.racine)

    def verifier(self, controles, stdin_text=None, auto=True):
        """verify_filestore avec `controles` comme résultats successifs du
        contrôle ; stdin porte `stdin_text`, fermé aussitôt après."""
        faux = mock.Mock()
        faux.verify_restore.side_effect = controles
        faux.render_verify.side_effect = check_filestore.render_verify
        faux.tidy_nested_plan.side_effect = check_filestore.tidy_nested_plan
        faux.tidy_nested.side_effect = check_filestore.tidy_nested
        if auto:
            os.environ[auto_ask.ENV_ENABLED] = "1"
            os.environ[auto_ask.ENV_DELAY] = "1"
        lecture, ecriture = os.pipe()
        if stdin_text:
            os.write(ecriture, stdin_text.encode())
        os.close(ecriture)
        sortie = io.StringIO()
        with os.fdopen(lecture) as stdin, mock.patch.object(
            sys, "stdin", stdin
        ), mock.patch.object(
            db_restore, "chemin_image", return_value=self.image
        ), mock.patch(
            "script.analyse.check_filestore", faux, create=True
        ), mock.patch.dict(
            sys.modules, {"script.analyse.check_filestore": faux}
        ), redirect_stdout(
            sortie
        ):
            db_restore.verify_filestore(DATABASE, "img", self.json)
        with open(self.json, encoding="utf-8") as handle:
            return json.load(handle)

    def test_a_clean_restore_is_recorded_without_tidy(self):
        record = self.verifier([controle(self.base, 3, 0)], auto=False)
        self.assertEqual(record["database"], DATABASE)
        self.assertEqual((record["placed"], record["expected"]), (3, 3))
        self.assertIsNone(record["tidy"])
        self.assertIsNone(record["after"])
        self.assertNotIn("root", record)

    def test_an_auto_tidy_records_answer_how_and_counts_after(self):
        record = self.verifier(
            [controle(self.base, 1, 2), controle(self.base, 3, 0)]
        )
        tidy = record["tidy"]
        self.assertTrue(tidy["asked"])
        self.assertEqual((tidy["answer"], tidy["how"]), ("y", "auto"))
        self.assertEqual((tidy["moved"], tidy["removed"]), (1, 1))
        self.assertEqual(record["after"]["placed"], 3)
        self.assertEqual(record["after"]["nested"], 0)

    def test_enter_is_recorded_as_enter(self):
        record = self.verifier(
            [controle(self.base, 1, 2), controle(self.base, 3, 0)], "\n"
        )
        self.assertEqual(record["tidy"]["how"], "enter")
        self.assertEqual(record["tidy"]["moved"], 1)

    def test_a_typed_no_is_recorded_and_nothing_moves(self):
        record = self.verifier([controle(self.base, 1, 2)], "n\n")
        tidy = record["tidy"]
        self.assertEqual((tidy["answer"], tidy["how"]), ("n", "typed"))
        self.assertNotIn("moved", tidy)
        self.assertIsNone(record["after"])
        self.assertTrue(
            os.path.isfile(
                os.path.join(self.base, "filestore", "bb", "absent")
            )
        )

    def test_an_io_error_is_recorded_and_followed_by_a_check(self):
        with mock.patch.object(
            check_filestore.shutil, "move", side_effect=PermissionError(13)
        ):
            record = self.verifier(
                [controle(self.base, 1, 2), controle(self.base, 1, 2)]
            )
        tidy = record["tidy"]
        self.assertTrue(tidy["asked"])
        self.assertEqual(tidy["error"], "PermissionError")
        self.assertEqual((tidy["moved"], tidy["removed"]), (0, 0))
        self.assertEqual(record["after"]["nested"], 2)

    def test_a_failure_partway_keeps_what_was_done(self):
        # Deux fichiers à remonter : le premier passe, le second échoue.
        # Le second contrôle dit l'état réel, les comptes ce qui a bougé.
        complet = os.path.join(self.base, "filestore", "cc", "autre")
        os.makedirs(os.path.dirname(complet))
        with open(complet, "w", encoding="utf-8") as handle:
            handle.write("y")
        vrai_move = shutil.move
        appels = []

        def move(source, cible):
            appels.append(source)
            if len(appels) == 2:
                raise PermissionError(
                    13, "Permission denied", os.path.abspath(source)
                )
            return vrai_move(source, cible)

        with mock.patch.object(check_filestore.shutil, "move", move):
            record = self.verifier(
                [controle(self.base, 1, 3), controle(self.base, 2, 2)]
            )
        tidy = record["tidy"]
        self.assertEqual((tidy["moved"], tidy["removed"]), (1, 0))
        self.assertEqual(tidy["error"], "Permission denied (autre)")
        self.assertNotIn(self.racine, tidy["error"])
        self.assertEqual(record["after"]["placed"], 2)
        self.assertTrue(
            os.path.isfile(os.path.join(self.base, "bb", "absent"))
        )

    def test_no_terminal_and_no_auto_mode_is_recorded_as_skipped(self):
        record = self.verifier([controle(self.base, 1, 2)], auto=False)
        self.assertFalse(record["tidy"]["asked"])
        self.assertEqual(record["tidy"]["skipped"], "no_terminal")

    def test_without_a_path_nothing_is_written(self):
        sortie = io.StringIO()
        faux = mock.Mock()
        faux.verify_restore.return_value = controle(self.base, 3, 0)
        faux.render_verify.return_value = []
        with mock.patch.object(
            db_restore, "chemin_image", return_value=self.image
        ), mock.patch.dict(
            sys.modules, {"script.analyse.check_filestore": faux}
        ), mock.patch(
            "script.analyse.check_filestore", faux, create=True
        ), redirect_stdout(
            sortie
        ):
            db_restore.verify_filestore(DATABASE, "img")
        self.assertFalse(os.path.exists(os.path.dirname(self.json)))


class TestBothRestorePathsPassThePath(unittest.TestCase):
    """La restauration directe et celle du cache reçoivent le chemin."""

    def lancer(self, ignore_cache):
        config = SimpleNamespace(
            image="essai",
            database="essai_db",
            ignore_cache=ignore_cache,
            neutralize=False,
            filestore_json="/chemin/inexistant.json",
        )
        verrou = mock.MagicMock()
        verrou.return_value.__enter__.return_value = verrou
        with mock.patch.object(
            db_restore, "verify_filestore"
        ) as verifier, mock.patch.object(
            db_restore, "restaurer"
        ), mock.patch.object(
            db_restore, "Verrou", verrou
        ), mock.patch.object(
            db_restore, "get_list_db_cache", return_value=([], [])
        ), mock.patch.object(
            db_restore, "check_output", return_value=b""
        ), redirect_stdout(
            io.StringIO()
        ):
            db_restore.restore_or_clone(config, "./odoo_bin.sh db", "_cache_x")
        return verifier

    def test_direct_restore(self):
        verifier = self.lancer(True)
        verifier.assert_called_once_with(
            "essai_db", "essai", "/chemin/inexistant.json"
        )

    def test_cache_restore(self):
        verifier = self.lancer(False)
        verifier.assert_called_once_with(
            "_cache_x", "essai", "/chemin/inexistant.json"
        )


class TestPilotRecordsIntoTheProgression(unittest.TestCase):
    def setUp(self):
        from script.todo.todo_upgrade import TodoUpgrade

        self.racine = tempfile.mkdtemp()
        self.obj = TodoUpgrade.__new__(TodoUpgrade)
        self.obj.dct_progression = {}
        self.obj.write_config = mock.Mock()

    def tearDown(self):
        shutil.rmtree(self.racine)

    def test_the_path_lives_in_the_state_dir(self):
        chemin = self.obj.restore_filestore_path(DATABASE)
        self.assertEqual(
            chemin,
            os.path.join(
                migration_state.STATE_DIR,
                f"restore_filestore_{DATABASE}.json",
            ),
        )

    def test_the_record_lands_in_the_progression(self):
        chemin = os.path.join(self.racine, "r.json")
        with open(chemin, "w", encoding="utf-8") as handle:
            json.dump({"expected": 4, "placed": 4, "nested": 0}, handle)
        record = self.obj.record_restore_filestore(DATABASE, chemin)
        self.assertIs(self.obj.dct_progression["restore_filestore"], record)
        self.assertTrue(record["checked"])
        self.assertEqual(record["database"], DATABASE)
        self.obj.write_config.assert_called_once()

    def test_a_missing_file_is_recorded_as_not_checked(self):
        record = self.obj.record_restore_filestore(
            DATABASE, os.path.join(self.racine, "absent.json")
        )
        self.assertEqual(record, {"checked": False, "database": DATABASE})

    def test_the_restore_command_passes_the_path(self):
        racine = os.path.normpath(
            os.path.join(os.path.dirname(__file__), "..")
        )
        with open(
            os.path.join(racine, "script", "todo", "todo_upgrade.py"),
            encoding="utf-8",
        ) as handle:
            src = handle.read()
        debut = src.index("self.restore_command(")
        fin = src.index("state_1_restore_database", debut)
        self.assertIn("self.record_restore_filestore(", src[debut:fin])
        # Le chemin du contrôle va bien à db_restore.py.
        from script.todo.todo_upgrade import TodoUpgrade

        cmd = TodoUpgrade.restore_command("x_base", "/x/s.zip", "/x/f.json", False)
        self.assertIn("--filestore_json /x/f.json", cmd)


class TestReport(unittest.TestCase):
    def html(self, record):
        ligne = rm.restore_filestore_row({"restore_filestore": record})
        return rm.restore_filestore_html(ligne)

    def test_an_old_progression_shows_nothing(self):
        self.assertIsNone(rm.restore_filestore_row({}))
        self.assertEqual(rm.restore_filestore_html(None), "")

    def test_a_clean_filestore_shows_a_short_ok_line(self):
        html = self.html(
            {
                "checked": True,
                "database": DATABASE,
                "expected": 5,
                "placed": 5,
                "nested": 0,
                "missing": 0,
                "tidy": None,
                "after": None,
            }
        )
        self.assertIn(rm.t("Filestore OK:"), html)
        self.assertIn("5/5", html)
        self.assertNotIn("<table>", html)

    def test_an_auto_tidy_shows_before_answer_moved_and_after(self):
        html = self.html(
            {
                "checked": True,
                "database": DATABASE,
                "expected": 5,
                "placed": 1,
                "nested": 4,
                "missing": 0,
                "tidy": {
                    "asked": True,
                    "answer": "y",
                    "how": "auto",
                    "to_move": 3,
                    "duplicates": 1,
                    "moved": 3,
                    "removed": 1,
                },
                "after": {"expected": 5, "placed": 5, "nested": 0},
            }
        )
        self.assertIn("1/5", html)
        self.assertIn(rm.t("automatic (default)"), html)
        self.assertIn(f"3 {rm.t('moved up')}", html)
        self.assertIn(f"1 {rm.t('duplicate(s) removed')}", html)
        self.assertIn(rm.t("In place after tidying"), html)
        self.assertIn("5/5", html)
        self.assertNotIn("s-modified", html)

    def test_a_refusal_stays_highlighted(self):
        html = self.html(
            {
                "checked": True,
                "expected": 5,
                "placed": 1,
                "nested": 4,
                "tidy": {"asked": True, "answer": "n", "how": "typed"},
                "after": None,
            }
        )
        self.assertIn("s-modified", html)
        self.assertIn(f"n ({rm.t('typed')})", html)
        self.assertNotIn(rm.t("In place after tidying"), html)

    def test_an_error_is_shown(self):
        html = self.html(
            {
                "checked": True,
                "expected": 5,
                "placed": 1,
                "nested": 4,
                "tidy": {
                    "asked": True,
                    "answer": "y",
                    "how": "enter",
                    "error": "[Errno 13] refusé",
                },
                "after": None,
            }
        )
        self.assertIn(rm.t("Tidying failed:"), html)
        self.assertIn("[Errno 13] refusé", html)
        self.assertIn(rm.t("Enter (default)"), html)

    def test_an_unknown_how_is_shown_raw(self):
        html = self.html(
            {
                "checked": True,
                "expected": 2,
                "placed": 0,
                "nested": 2,
                "tidy": {"asked": True, "answer": "y", "how": "relayed"},
            }
        )
        self.assertIn("y (relayed)", html)
        self.assertNotIn(rm.t("typed"), html)
        html = self.html(
            {
                "checked": True,
                "expected": 2,
                "placed": 0,
                "nested": 2,
                "tidy": {"asked": True, "answer": "y"},
            }
        )
        self.assertIn("<td>y</td>", html)

    def test_skipped_and_not_checked_say_so(self):
        html = self.html(
            {
                "checked": True,
                "expected": 2,
                "placed": 0,
                "nested": 2,
                "tidy": {"asked": False, "skipped": "no_terminal"},
            }
        )
        self.assertIn(rm.t("Not asked: no terminal and no auto mode"), html)
        html = self.html({"checked": False, "database": DATABASE})
        self.assertIn(rm.t("Not checked:"), html)

    def decisions_de(self, progression):
        with mock.patch.object(
            rm, "header_demo_chain", return_value=([], [])
        ), mock.patch.object(
            rm, "uninstalled_per_step", return_value=[]
        ), mock.patch.object(
            rm, "cow_resets", return_value=[]
        ), mock.patch.object(
            rm, "code_at_target", return_value=[]
        ), mock.patch.object(
            rm, "is_neutralized", return_value=False
        ):
            return rm.decisions(progression, [], [], "src", "dst", "18.0", [])

    def test_the_final_backup_path_is_shown_in_full(self):
        d = self.decisions_de({"final_backup": "/srv/principal/private/image_db/b.zip"})
        html = rm.decisions_html({"decisions": d})
        self.assertIn(rm.t("Final backup"), html)
        self.assertIn("/srv/principal/private/image_db/b.zip", html)

    def test_no_final_backup_no_row(self):
        html = rm.decisions_html({"decisions": self.decisions_de({})})
        self.assertNotIn(rm.t("Final backup"), html)

    def test_decisions_carry_it_into_the_section(self):
        progression = {
            "restore_filestore": {
                "checked": True,
                "expected": 2,
                "placed": 2,
                "nested": 0,
            }
        }
        with mock.patch.object(
            rm, "header_demo_chain", return_value=([], [])
        ), mock.patch.object(
            rm, "uninstalled_per_step", return_value=[]
        ), mock.patch.object(
            rm, "cow_resets", return_value=[]
        ), mock.patch.object(
            rm, "code_at_target", return_value=[]
        ), mock.patch.object(
            rm, "is_neutralized", return_value=False
        ):
            d = rm.decisions(progression, [], [], "src", "dst", "18.0", [])
        self.assertEqual(d["restore_filestore"]["placed"], 2)
        html = rm.decisions_html({"decisions": d})
        self.assertIn(rm.t("Filestore at restore"), html)
        self.assertIn("2/2", html)


class TestArchive(unittest.TestCase):
    def test_the_restore_json_goes_into_the_attempt(self):
        racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, racine)
        dossier = os.path.join(racine, migration_state.STATE_DIR)
        os.makedirs(dossier)
        for nom in (
            f"restore_filestore_{DATABASE}.json",
            f"restore_filestore_autre_{DATABASE}.json",
        ):
            with open(os.path.join(dossier, nom), "w") as handle:
                handle.write("{}")
        noms = [n for _s, n in ma.attempt_sources(racine, DATABASE)]
        self.assertIn(
            os.path.join("tools", f"restore_filestore_{DATABASE}.json"), noms
        )
        self.assertNotIn(
            os.path.join("tools", f"restore_filestore_autre_{DATABASE}.json"),
            noms,
        )


if __name__ == "__main__":
    unittest.main()
