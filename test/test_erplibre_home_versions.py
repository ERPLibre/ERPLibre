#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les lignes de composants d'ERPLibre Home que `make version` affiche.

Chaque test monte un faux checkout dans un dossier temporaire : un dépôt
git pour ERPLibre lui-même, des clones créés par « git init » sous les
chemins des composants, et les fichiers de contrat et de manifeste que le
module lit. Rien ne touche le réseau ni le checkout réel.
"""

import json
import logging
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from script.version import erplibre_home_versions as ehv

EXTENSION = ehv.COMPONENTS[0]
DECK = ehv.COMPONENTS[1]
MOBILE = ehv.COMPONENTS[3]


def _git(cwd, *args):
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.invalid",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
    )
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _ecrire(chemin, texte):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "w", encoding="utf-8") as fichier:
        fichier.write(texte)


@unittest.skipUnless(shutil.which("git"), "git is required")
class TestComponentLine(unittest.TestCase):
    def setUp(self):
        self.racine = tempfile.mkdtemp()
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.racine)
        self.addCleanup(shutil.rmtree, self.home)
        # Le checkout est lui-même un dépôt : un composant absent ne doit
        # jamais rendre son HEAD.
        _git(self.racine, "init", "-q")
        _ecrire(os.path.join(self.racine, "README"), "x\n")
        _git(self.racine, "add", "README")
        _git(self.racine, "commit", "-q", "-m", "root")

    def _clone(self, composant, contrat="1.4"):
        chemin = os.path.join(self.racine, composant["path"])
        os.makedirs(chemin)
        _git(chemin, "init", "-q")
        _ecrire(
            os.path.join(chemin, "CONTRACT.md"),
            f"# Contract\n\n**Contract version: {contrat}**\n",
        )
        _git(chemin, "add", "CONTRACT.md")
        _git(chemin, "commit", "-q", "-m", "one")
        return chemin, _git(chemin, "rev-parse", "HEAD")

    def _exige(self, composant, version):
        _ecrire(
            os.path.join(self.racine, composant["required"]), version + "\n"
        )

    def _gel(self, composant, sha):
        _ecrire(
            os.path.join(self.racine, composant["manifest"]),
            '<?xml version="1.0"?>\n<manifest><project name="x" '
            f'path="{composant["path"]}" revision="main" '
            f'freeze-revision="{sha}"/></manifest>\n',
        )

    def test_missing_clone_is_not_installed(self):
        ligne = ehv.component_line(self.racine, DECK, self.home)
        self.assertTrue(ligne.endswith(": not installed"), ligne)

    def test_empty_dir_never_reports_parent_head(self):
        os.makedirs(os.path.join(self.racine, DECK["path"]))
        self.assertIsNone(
            ehv.git_head(os.path.join(self.racine, DECK["path"]))
        )
        ligne = ehv.component_line(self.racine, DECK, self.home)
        self.assertTrue(ligne.endswith(": not installed"), ligne)

    def test_frozen_clone(self):
        _chemin, head = self._clone(DECK, "1.4")
        self._exige(DECK, "1.3")
        self._gel(DECK, head)
        ligne = ehv.component_line(self.racine, DECK, self.home)
        self.assertIn(f"v1.4.{head[:7]} (requires 1.3, frozen)", ligne)

    def test_ahead_and_behind_freeze(self):
        chemin, premier = self._clone(DECK)
        _git(chemin, "commit", "-q", "--allow-empty", "-m", "two")
        second = _git(chemin, "rev-parse", "HEAD")
        self._gel(DECK, premier)
        self.assertIn(
            "ahead of freeze", ehv.component_line(self.racine, DECK, self.home)
        )
        self._gel(DECK, second)
        _git(chemin, "checkout", "-q", premier)
        self.assertIn(
            "behind freeze", ehv.component_line(self.racine, DECK, self.home)
        )

    def test_freeze_commit_missing_from_clone(self):
        self._clone(DECK)
        self._gel(DECK, "1" * 40)
        self.assertIn(
            "freeze commit not in clone",
            ehv.component_line(self.racine, DECK, self.home),
        )

    def test_diverged_from_freeze(self):
        chemin, premier = self._clone(DECK)
        _git(chemin, "commit", "-q", "--allow-empty", "-m", "two")
        second = _git(chemin, "rev-parse", "HEAD")
        _git(chemin, "checkout", "-q", premier)
        _git(chemin, "commit", "-q", "--allow-empty", "-m", "other")
        self._gel(DECK, second)
        self.assertIn(
            "diverged from freeze",
            ehv.component_line(self.racine, DECK, self.home),
        )

    def test_git_failure_is_unknown(self):
        # cat-file trouve le gel, puis merge-base échoue : délai, git
        # absent ou refus ne disent rien de la position.
        for code in (124, 127, 128):

            def faux_git(args, _cwd, code=code):
                return ("", 0) if args[0] == "cat-file" else ("", code)

            with mock.patch.object(ehv, "_git", side_effect=faux_git):
                etat = ehv.freeze_state(self.racine, "a" * 40, "b" * 40)
            self.assertEqual(etat, "freeze state unknown", code)
        # Un délai sur cat-file ne prouve pas que le gel manque.
        for code in (124, 127):
            with mock.patch.object(ehv, "_git", return_value=("", code)):
                etat = ehv.freeze_state(self.racine, "a" * 40, "b" * 40)
            self.assertEqual(etat, "freeze state unknown", code)

    def test_shallow_clone_never_reads_diverged(self):
        def faux_git(args, _cwd):
            if args[0] == "merge-base":
                return "", 1
            if args[:2] == ["rev-parse", "--is-shallow-repository"]:
                return "true\n", 0
            return "", 0

        with mock.patch.object(ehv, "_git", side_effect=faux_git):
            etat = ehv.freeze_state(self.racine, "a" * 40, "b" * 40)
        self.assertEqual(etat, "freeze state unknown")

    def test_folder_with_contract_is_not_a_git_clone(self):
        _ecrire(
            os.path.join(self.racine, DECK["path"], "CONTRACT.md"),
            "**Contract version: 1.4**\n",
        )
        head_racine = _git(self.racine, "rev-parse", "HEAD")
        ligne = ehv.component_line(self.racine, DECK, self.home)
        self.assertIn(": v1.4 (not a git clone)", ligne)
        self.assertNotIn(head_racine[:7], ligne)

    def test_incompatible_contract(self):
        self._clone(DECK, "1.2")
        self._exige(DECK, "1.3")
        self.assertIn(
            "requires 1.3: incompatible",
            ehv.component_line(self.racine, DECK, self.home),
        )
        self._exige(DECK, "2.0")
        self.assertIn(
            "requires 2.0: incompatible",
            ehv.component_line(self.racine, DECK, self.home),
        )

    def test_extension_seen_by_gnome_shell(self):
        chemin, _head = self._clone(EXTENSION)
        self.assertIn(
            "not installed in GNOME Shell",
            ehv.component_line(self.racine, EXTENSION, self.home),
        )
        pose = os.path.join(
            self.home, ehv.GNOME_EXTENSIONS_DIR, EXTENSION["gnome_uuid"]
        )
        os.makedirs(os.path.dirname(pose))
        os.symlink(chemin, pose)
        ligne = ehv.component_line(self.racine, EXTENSION, self.home)
        self.assertIn("installed in GNOME Shell)", ligne)
        self.assertNotIn("not installed", ligne)

    def test_extension_loaded_from_another_path(self):
        self._clone(EXTENSION)
        ailleurs = os.path.join(self.home, "elsewhere")
        os.makedirs(ailleurs)
        pose = os.path.join(
            self.home, ehv.GNOME_EXTENSIONS_DIR, EXTENSION["gnome_uuid"]
        )
        os.makedirs(os.path.dirname(pose))
        os.symlink(ailleurs, pose)
        self.assertIn(
            f"GNOME Shell loads it from {os.path.realpath(ailleurs)}",
            ehv.component_line(self.racine, EXTENSION, self.home),
        )

    def test_mobile_reads_package_json(self):
        chemin = os.path.join(self.racine, MOBILE["path"])
        _ecrire(
            os.path.join(chemin, "package.json"),
            json.dumps({"name": "m", "version": "0.3.1"}),
        )
        _git(chemin, "init", "-q")
        _git(chemin, "add", "package.json")
        _git(chemin, "commit", "-q", "-m", "one")
        head = _git(chemin, "rev-parse", "HEAD")
        ligne = ehv.component_line(self.racine, MOBILE, self.home)
        self.assertTrue(ligne.endswith(f": v0.3.1.{head[:7]}"), ligne)

    def test_log_versions_writes_one_line_per_component(self):
        with self.assertLogs("ehv-test", level="INFO") as journal:
            ehv.log_versions(
                logging.getLogger("ehv-test"), self.racine, self.home
            )
        self.assertEqual(len(journal.output), 1 + len(ehv.COMPONENTS))
        self.assertIn("ERPLibre Home components:", journal.output[0])


@unittest.skipUnless(shutil.which("git"), "git is required")
class TestPinsOffFreeze(unittest.TestCase):
    """pins_off_freeze juge l'épingle contre le contrat du commit gelé,
    pas contre l'arbre de travail. Même faux checkout que
    TestComponentLine."""

    setUp = TestComponentLine.setUp
    _clone = TestComponentLine._clone
    _exige = TestComponentLine._exige
    _gel = TestComponentLine._gel

    def _contrat_suivant(self, chemin, contrat):
        _ecrire(
            os.path.join(chemin, "CONTRACT.md"),
            f"# Contract\n\n**Contract version: {contrat}**\n",
        )
        _git(chemin, "commit", "-q", "-am", contrat)
        return _git(chemin, "rev-parse", "HEAD")

    def test_each_verdict(self):
        for epingle, gelee, verdict in (
            ("1.14", "1.15", ehv.PIN_BELOW),
            ("1.15", "1.14", ehv.PIN_ABOVE),
            ("1.14", "2.0", ehv.PIN_MAJOR),
        ):
            with self.subTest(epingle=epingle, gelee=gelee):
                chemin = os.path.join(self.racine, DECK["path"])
                shutil.rmtree(chemin, ignore_errors=True)
                _, sha = self._clone(DECK, gelee)
                self._exige(DECK, epingle)
                self._gel(DECK, sha)
                self.assertEqual(
                    [
                        {
                            "label": DECK["label"],
                            "path": DECK["path"],
                            "required": DECK["required"],
                            "pin": epingle,
                            "frozen": gelee,
                            "freeze": sha,
                            "verdict": verdict,
                        }
                    ],
                    ehv.pins_off_freeze(self.racine),
                )

    def test_the_frozen_commit_decides_not_the_worktree(self):
        chemin, gel = self._clone(DECK, "1.11")
        self._contrat_suivant(chemin, "1.12")
        self._exige(DECK, "1.11")
        self._gel(DECK, gel)
        self.assertEqual([], ehv.pins_off_freeze(self.racine))
        chemin, _ = self._clone(EXTENSION, "1.14")
        tete = self._contrat_suivant(chemin, "1.15")
        self._exige(EXTENSION, "1.14")
        self._gel(EXTENSION, tete)
        ecarts = ehv.pins_off_freeze(self.racine)
        self.assertEqual(
            [(EXTENSION["path"], "1.14", "1.15")],
            [(e["path"], e["pin"], e["frozen"]) for e in ecarts],
        )

    def test_nothing_to_judge_is_skipped(self):
        """Sans clone, sans gel, sans épingle, ou un gel absent du clone."""
        self.assertEqual([], ehv.pins_off_freeze(self.racine))
        _, sha = self._clone(DECK, "1.11")
        self._exige(DECK, "1.10")
        self.assertEqual([], ehv.pins_off_freeze(self.racine))
        self._gel(DECK, "0" * 40)
        self.assertEqual([], ehv.pins_off_freeze(self.racine))
        self._gel(DECK, sha)
        os.remove(os.path.join(self.racine, DECK["required"]))
        self.assertEqual([], ehv.pins_off_freeze(self.racine))


class TestReaders(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier)

    def test_contract_needs_exactly_one_line(self):
        chemin = os.path.join(self.dossier, "CONTRACT.md")
        _ecrire(
            chemin, "**Contract version: 1.2**\n**Contract version: 1.3**\n"
        )
        self.assertIsNone(ehv.read_contract(chemin))
        _ecrire(chemin, "intro\n**Contract version: 12.40**\n")
        self.assertEqual(ehv.read_contract(chemin), "12.40")
        self.assertIsNone(ehv.read_contract(chemin + ".absent"))

    def test_required_rejects_garbage(self):
        chemin = os.path.join(self.dossier, "x_contract")
        _ecrire(chemin, "v1\n")
        self.assertIsNone(ehv.read_required(chemin))
        _ecrire(chemin, "3.0\n")
        self.assertEqual(ehv.read_required(chemin), "3.0")

    def test_freeze_ignores_branch_and_other_paths(self):
        chemin = os.path.join(self.dossier, "m.xml")
        _ecrire(
            chemin,
            '<manifest><project path="a" freeze-revision="main"/>'
            f'<project path="b" freeze-revision="{"a" * 40}"/></manifest>',
        )
        self.assertIsNone(ehv.read_freeze(chemin, "a"))
        self.assertEqual(ehv.read_freeze(chemin, "b"), "a" * 40)
        self.assertIsNone(ehv.read_freeze(chemin, "c"))

    def test_contract_ok(self):
        self.assertTrue(ehv.contract_ok("1.12", "1.12"))
        self.assertTrue(ehv.contract_ok("1.12", "1.9"))
        self.assertFalse(ehv.contract_ok("1.8", "1.9"))
        self.assertFalse(ehv.contract_ok("2.0", "1.9"))


if __name__ == "__main__":
    unittest.main()
