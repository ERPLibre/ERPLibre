#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""script/git/hooks/pre-commit : refuse un commit écrit sur master, et
laisse passer ce qui conclut une opération sur des commits existants.

Chaque test pose un dépôt jetable et commit par le vrai git, avec un
core.hooksPath qui ne porte que ce hook : le hook commit-msg, voisin, ne
juge pas les messages de ces tests.

Ce que ces tests gardent :

- un commit sur une branche dev/ passe ; sur master, il est refusé, HEAD
  ne bouge pas, et le message nomme la branche, la commande qui emporte
  l'index sur une branche dev/ et `--no-verify` ;
- la commande donnée fonctionne : le changement indexé suit la branche ;
- `--no-verify` passe outre ;
- passent sur master : une fusion --no-ff, une fusion conclue après un
  conflit, un cherry-pick et un revert repris après un conflit, un rebase
  repris après un conflit, un `--amend` qui ne change que le message, le
  premier commit d'un dépôt ;
- une fusion --squash conclue sur master est refusée : elle écrit un commit
  neuf, sans fusion ;
- les marques d'opération sont lues dans le worktree où l'on commit ;
- le hook est un script Python exécutable et valide.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
HOOK = RACINE / "script/git/hooks/pre-commit"
IDENTITE = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
SANS_EDITEUR = ["-c", "core.editor=true"]


@unittest.skipUnless(shutil.which("git"), "git absent")
class LeHook(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.tmp = Path(dossier.name)
        self.hooks = self.tmp / "hooks"
        self.hooks.mkdir()
        (self.hooks / "pre-commit").symlink_to(HOOK)
        self.depot = self.tmp / "depot"
        self.git("init", "-q", "-b", "master", str(self.depot), cwd=self.tmp)
        self.ecrire("f", "a\n")
        self.git("add", "f")
        self.git("commit", "-q", "-m", "init", "--no-verify")

    def git(self, *args, cwd=None, check=True):
        return subprocess.run(
            ["git", *IDENTITE, *SANS_EDITEUR]
            + ["-c", "core.hooksPath=%s" % self.hooks, *args],
            cwd=str(cwd or self.depot),
            check=check,
            capture_output=True,
            text=True,
        )

    def ecrire(self, nom, texte, cwd=None):
        (Path(cwd or self.depot) / nom).write_text(texte)

    def commit(self, *args, cwd=None):
        return self.git("commit", "-q", *args, cwd=cwd, check=False)

    def tete(self, cwd=None):
        return self.git("rev-parse", "HEAD", cwd=cwd).stdout.strip()

    def changer(self, nom="g", texte="b\n", cwd=None):
        self.ecrire(nom, texte, cwd=cwd)
        self.git("add", nom, cwd=cwd)

    def conflit(self):
        """dev/x et master modifient f chacun de leur côté."""
        self.git("switch", "-q", "-c", "dev/x")
        self.ecrire("f", "x\n")
        self.git("commit", "-q", "-am", "x", "--no-verify")
        self.git("switch", "-q", "master")
        self.ecrire("f", "m\n")
        self.git("commit", "-q", "-am", "m", "--no-verify")

    def assertRefuse(self, fini, branche):
        self.assertNotEqual(0, fini.returncode)
        self.assertIn(branche, fini.stderr)
        self.assertIn("git switch -c dev/", fini.stderr)
        self.assertIn("git merge --no-ff dev/", fini.stderr)
        self.assertIn("git commit --no-verify", fini.stderr)

    def test_a_commit_on_a_dev_branch_passes(self):
        self.git("switch", "-q", "-c", "dev/x")
        self.changer()
        fini = self.commit("-m", "x")
        self.assertEqual(0, fini.returncode, fini.stderr)

    def test_a_commit_on_master_is_refused_and_head_stays(self):
        avant = self.tete()
        self.changer()
        self.assertRefuse(self.commit("-m", "x"), "master")
        self.assertEqual(avant, self.tete())

    def test_commit_all_on_master_is_refused(self):
        self.ecrire("f", "changé\n")
        self.assertRefuse(self.commit("-am", "x"), "master")

    def test_the_way_out_carries_the_staged_change(self):
        self.changer()
        self.commit("-m", "x")
        self.git("switch", "-q", "-c", "dev/x")
        fini = self.commit("-m", "x")
        self.assertEqual(0, fini.returncode, fini.stderr)
        self.assertEqual("b\n", self.git("show", "dev/x:g").stdout)
        self.git("switch", "-q", "master")
        fini = self.git("merge", "--no-ff", "--no-edit", "dev/x", check=False)
        self.assertEqual(0, fini.returncode, fini.stderr)
        self.assertEqual("b\n", self.git("show", "master:g").stdout)

    def test_no_verify_overrides(self):
        self.changer()
        fini = self.commit("-m", "x", "--no-verify")
        self.assertEqual(0, fini.returncode, fini.stderr)

    def test_a_conflicted_merge_concluded_on_master_passes(self):
        self.conflit()
        self.git("merge", "--no-ff", "--no-edit", "dev/x", check=False)
        self.ecrire("f", "résolu\n")
        self.git("add", "f")
        fini = self.commit("--no-edit")
        self.assertEqual(0, fini.returncode, fini.stderr)
        self.assertEqual(2, len(self.git("log", "-1", "--format=%P").stdout.split()))

    def test_a_merge_no_commit_concluded_on_master_passes(self):
        self.git("switch", "-q", "-c", "dev/x")
        self.changer()
        self.commit("-m", "x")
        self.git("switch", "-q", "master")
        self.git("merge", "--no-ff", "--no-commit", "dev/x")
        fini = self.commit("--no-edit")
        self.assertEqual(0, fini.returncode, fini.stderr)

    def test_a_squash_merge_concluded_on_master_is_refused(self):
        self.git("switch", "-q", "-c", "dev/x")
        self.changer()
        self.commit("-m", "x")
        self.git("switch", "-q", "master")
        self.git("merge", "--squash", "dev/x")
        self.assertRefuse(self.commit("-m", "squash"), "master")

    def test_cherry_pick_continued_on_master_passes(self):
        self.conflit()
        self.git("cherry-pick", "dev/x", check=False)
        self.ecrire("f", "résolu\n")
        self.git("add", "f")
        fini = self.git("cherry-pick", "--continue", check=False)
        self.assertEqual(0, fini.returncode, fini.stderr)

    def test_revert_continued_on_master_passes(self):
        self.ecrire("f", "b\n")
        self.git("commit", "-q", "-am", "b", "--no-verify")
        self.ecrire("f", "c\n")
        self.git("commit", "-q", "-am", "c", "--no-verify")
        self.git("revert", "--no-edit", "HEAD~1", check=False)
        self.ecrire("f", "résolu\n")
        self.git("add", "f")
        fini = self.git("revert", "--continue", check=False)
        self.assertEqual(0, fini.returncode, fini.stderr)

    def test_rebase_of_master_continued_after_a_conflict_passes(self):
        self.conflit()
        self.git("rebase", "dev/x", check=False)
        self.ecrire("f", "résolu\n")
        self.git("add", "f")
        fini = self.git("rebase", "--continue", check=False)
        self.assertEqual(0, fini.returncode, fini.stderr)
        self.assertEqual("master", self.git("branch", "--show-current").stdout.strip())

    def test_amend_that_only_rewords_passes(self):
        fini = self.commit("--amend", "-m", "reformulé")
        self.assertEqual(0, fini.returncode, fini.stderr)

    def test_amend_that_adds_a_change_is_refused(self):
        self.changer()
        self.assertRefuse(self.commit("--amend", "--no-edit"), "master")

    def test_the_first_commit_of_a_repository_passes(self):
        neuf = self.tmp / "neuf"
        self.git("init", "-q", "-b", "master", str(neuf), cwd=self.tmp)
        self.changer(cwd=neuf)
        fini = self.commit("-m", "init", cwd=neuf)
        self.assertEqual(0, fini.returncode, fini.stderr)

    def test_marks_are_read_in_the_worktree_that_commits(self):
        self.conflit()
        self.git("switch", "-q", "dev/x")
        arbre = self.tmp / "arbre"
        self.git("worktree", "add", "-q", str(arbre), "master")
        self.changer(cwd=arbre)
        self.assertRefuse(self.commit("-m", "x", cwd=arbre), "master")
        self.git("reset", "-q", "--hard", cwd=arbre)
        self.git("merge", "--no-ff", "--no-edit", "dev/x", cwd=arbre, check=False)
        self.ecrire("f", "résolu\n", cwd=arbre)
        self.git("add", "f", cwd=arbre)
        fini = self.commit("--no-edit", cwd=arbre)
        self.assertEqual(0, fini.returncode, fini.stderr)

    def test_it_is_an_executable_valid_python_script(self):
        self.assertTrue(os.access(HOOK, os.X_OK))
        compile(HOOK.read_text(encoding="utf-8"), str(HOOK), "exec")


if __name__ == "__main__":
    unittest.main()
