#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""image_db_guard : aucune archive .zip déposée dans image_db/ n'est committable.

Dépôts git jetables ; image_db/ y est cloné comme repo le clone, son .git
étant un lien vers .repo/projects/image_db.git.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.database import image_db_guard

RACINE = Path(__file__).resolve().parents[1]
IDENTITE = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@exemple.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@exemple.invalid",
}


def git(chemin, *args):
    return subprocess.run(
        ["git", "-C", chemin, *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.dict(os.environ, IDENTITE)
        patch.start()
        self.addCleanup(patch.stop)
        self.racine = self.tmp.name
        self.clone = os.path.join(self.racine, "image_db")

    def cloner_comme_repo(self):
        """image_db/ avec une image suivie ; son dépôt git vit sous
        .repo/projects/, comme le pose repo sync."""
        os.makedirs(self.clone)
        git(self.clone, "init", "-q", "-b", "master")
        Path(self.clone, "odoo18.0_base.zip").write_text("image")
        git(self.clone, "add", "odoo18.0_base.zip")
        git(self.clone, "commit", "-qm", "image")
        projets = os.path.join(self.racine, ".repo", "projects")
        os.makedirs(projets)
        os.rename(
            os.path.join(self.clone, ".git"), os.path.join(projets, "image_db.git")
        )
        os.symlink(
            os.path.join("..", ".repo", "projects", "image_db.git"),
            os.path.join(self.clone, ".git"),
        )


class TestLaGarde(Base):
    def setUp(self):
        super().setUp()
        self.cloner_comme_repo()

    def test_a_dropped_backup_is_neither_shown_nor_staged(self):
        chemin, ecrit = image_db_guard.proteger(self.racine)
        self.assertTrue(ecrit)
        # Le fichier vit dans le dépôt de repo, que le lien .git désigne.
        self.assertEqual(
            os.path.realpath(chemin),
            os.path.realpath(
                os.path.join(
                    self.racine, ".repo", "projects", "image_db.git", "info", "exclude"
                )
            ),
        )
        Path(self.clone, "base_exemple_2026-01-01.zip").write_text("sauvegarde")
        self.assertEqual(git(self.clone, "status", "--porcelain"), "")
        git(self.clone, "add", "-A")
        self.assertEqual(git(self.clone, "diff", "--cached", "--name-only"), "")

    def test_an_untracked_file_other_than_a_zip_stays_visible(self):
        image_db_guard.proteger(self.racine)
        Path(self.clone, "notes.txt").write_text("notes")
        self.assertEqual(git(self.clone, "status", "--porcelain"), "?? notes.txt\n")

    def test_a_tracked_image_stays_visible_and_force_still_adds(self):
        image_db_guard.proteger(self.racine)
        Path(self.clone, "odoo18.0_base.zip").write_text("nouvelle image")
        self.assertIn("odoo18.0_base.zip", git(self.clone, "status", "--porcelain"))
        Path(self.clone, "odoo19.0_base.zip").write_text("image")
        git(self.clone, "add", "-f", "odoo19.0_base.zip")
        self.assertIn(
            "odoo19.0_base.zip", git(self.clone, "diff", "--cached", "--name-only")
        )

    def test_written_once(self):
        chemin, _ = image_db_guard.proteger(self.racine)
        self.assertEqual(image_db_guard.proteger(self.racine), (chemin, False))
        self.assertEqual(Path(chemin).read_text().count(image_db_guard.MARQUE), 1)

    def test_an_existing_exclude_is_kept(self):
        chemin = image_db_guard.fichier_exclusion(self.racine)
        Path(chemin).write_text("# local\n*.tmp")
        image_db_guard.proteger(self.racine)
        texte = Path(chemin).read_text()
        self.assertTrue(texte.startswith("# local\n*.tmp\n"), texte)
        self.assertTrue(texte.endswith("\n*.zip\n"), texte)


class TestSansClone(Base):
    def test_no_image_db_does_nothing(self):
        self.assertEqual(image_db_guard.proteger(self.racine), (None, False))
        self.assertEqual(image_db_guard.main(["--root", self.racine]), 0)

    def test_a_plain_folder_never_touches_the_enclosing_repository(self):
        git(self.racine, "init", "-q")
        os.makedirs(self.clone)
        self.assertEqual(image_db_guard.proteger(self.racine), (None, False))
        exclude = Path(self.racine, ".git", "info", "exclude")
        if exclude.exists():
            self.assertNotIn(image_db_guard.MARQUE, exclude.read_text())


class TestLesAppels(unittest.TestCase):
    """Chaque synchronisation qui peut poser image_db/ pose aussi la garde,
    après le sync, sans masquer son code de sortie."""

    def test_every_sync_script_calls_the_guard_after_repo_sync(self):
        for nom in (
            "update_manifest_local_dev.sh",
            "update_manifest_local_prod.sh",
            "update_manifest_local_dev_code_generator.sh",
            "update_manifest_prod.sh",
        ):
            with self.subTest(nom=nom):
                texte = Path(RACINE, "script", "manifest", nom).read_text()
                sync = texte.index(".venv.erplibre/bin/repo sync")
                self.assertGreater(texte.find("image_db_guard.py", sync), sync)

    def test_the_sync_status_is_the_script_status(self):
        for nom in ("update_manifest_local_dev.sh", "update_manifest_prod.sh"):
            with self.subTest(nom=nom):
                texte = Path(RACINE, "script", "manifest", nom).read_text()
                self.assertIn("STATUS_SYNC=$?", texte)
                self.assertTrue(texte.rstrip().endswith("exit ${STATUS_SYNC}"))

    def test_make_repo_sync_calls_the_guard(self):
        texte = Path(RACINE, "Makefile").read_text()
        recette = texte.split("\nrepo_sync:\n", 1)[1].split("\n\n", 1)[0]
        self.assertIn("image_db_guard.py", recette)


if __name__ == "__main__":
    unittest.main()
