#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""script/claude/claude_impact.py sur des dépôts git jetables.

Chaque dépôt se construit dans un dossier temporaire, isolé de la config
git du compte : une branche « dev » fourchée de « master » y supprime,
renomme, modifie et ajoute des fichiers que cite une documentation
d'agents inventée. Le vrai checkout n'est jamais lu.
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT = os.path.join(RACINE, "script", "claude", "claude_impact.py")
_spec = importlib.util.spec_from_file_location("claude_impact", SCRIPT)
impact = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(impact)

ENV_GIT = {
    "GIT_AUTHOR_NAME": "Essai",
    "GIT_AUTHOR_EMAIL": "essai@exemple.invalid",
    "GIT_COMMITTER_NAME": "Essai",
    "GIT_COMMITTER_EMAIL": "essai@exemple.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def outil(nom):
    """Un point d'entrée au contenu propre à ``nom`` : deux fichiers
    semblables à plus de 50 % feraient voir à git un renommage entre une
    suppression et un ajout. Six lignes sur neuf portent donc le nom."""
    corps = "".join('X%d = "%s"\n' % (i, nom) for i in range(6))
    return "#!/usr/bin/env python3\n" + corps + 'if __name__ == "__main__":\n    pass\n'


# La documentation des agents de master et le code qu'elle cite.
MASTER = {
    "CLAUDE.md": (
        "Run `script/tool/old.py`, then `./script/tool/keep.py --x`.\n"
        "Doc: `doc/GUIDE.md`.\n"
        "make old_target\n"
        "`make keep_target`\n"
        "The new tool idea is not written yet.\n"
        "Log: `CHANGELOG.base.md`.\n"
        "Not citations: script/tool/keep.py.bak, other/script/tool/old.py.\n"
        "Never make old_target the default.\n"
    ),
    ".claude/skills/demo/SKILL.md": (
        "keep.py is cited by its bare name.\n"
        "Move me: script/tool/move_me.py.\n"
        "The module script.tool.dotted is imported.\n"
        "gone.sh runs alone.\n"
        "same.py moves without changing name.\n"
        "dup.py is ambiguous.\n"
    ),
    ".claude/settings.json": (
        '{"command": "python3 \\"$CLAUDE_PROJECT_DIR/script/tool/keep.py\\""}\n'
    ),
    "conf/template_claude_commands_demo.md": "Use `script/tool/` tools.\n",
    "Makefile": "old_target:\n\techo old\nkeep_target:\n\techo keep\n",
    "script/tool/old.py": outil("script/tool/old.py"),
    "script/tool/keep.py": outil("script/tool/keep.py"),
    "script/tool/move_me.py": outil("script/tool/move_me.py"),
    "script/tool/dotted.py": "X = 1\n",
    "script/tool/gone.sh": "#!/bin/sh\n",
    "script/a/same.py": outil("script/a/same.py"),
    "script/x/dup.py": "X = 1\n",
    "script/y/dup.py": "X = 1\n",
    "doc/GUIDE.base.md": "guide\n",
    "doc/GUIDE.md": "guide\n",
    "doc/GUIDE.fr.md": "guide\n",
    "CHANGELOG.base.md": "# Changelog\n",
}


def ecrire(depot, fichiers):
    for chemin, texte in fichiers.items():
        complet = os.path.join(depot, chemin)
        os.makedirs(os.path.dirname(complet), exist_ok=True)
        with open(complet, "w", encoding="utf-8") as fh:
            fh.write(texte)


def git(depot, *args):
    return subprocess.run(
        ["git", "-C", depot, *args],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, **ENV_GIT},
    ).stdout.strip()


def commit(depot, message="x"):
    git(depot, "add", "-A")
    git(depot, "commit", "-q", "--allow-empty", "-m", message)


def nouveau_depot(dossier, fichiers=None, branche="master"):
    git(dossier, "init", "-q", "-b", branche)
    ecrire(dossier, fichiers if fichiers is not None else MASTER)
    commit(dossier, "base")
    git(dossier, "switch", "-q", "-c", "dev")


def lancer(*args, cwd, env=None):
    """``(code, stdout, stderr)`` du script lancé en sous-processus, en
    anglais quelle que soit la langue du compte ; ``env`` s'ajoute à
    l'environnement."""
    fait = subprocess.run(
        [sys.executable, SCRIPT, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env={**os.environ, **ENV_GIT, "EL_LANG": "en", **(env or {})},
    )
    return fait.returncode, fait.stdout, fait.stderr


class Scenario(unittest.TestCase):
    """Une branche qui touche à tout, analysée une seule fois."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.depot = depot = cls._tmp.name
        nouveau_depot(depot)
        git(depot, "rm", "-q", "script/tool/old.py", "script/tool/gone.sh")
        git(depot, "mv", "script/tool/move_me.py", "script/tool/moved.py")
        os.makedirs(os.path.join(depot, "script", "b"))
        git(depot, "mv", "script/a/same.py", "script/b/same.py")
        ecrire(
            depot,
            {
                "script/tool/keep.py": outil("keep") + "# changed\n",
                "script/tool/dotted.py": "X = 2\n",
                "script/x/dup.py": "X = 2\n",
                "doc/GUIDE.base.md": "guide v2\n",
                "doc/GUIDE.md": "guide v2\n",
                "doc/GUIDE.fr.md": "guide v2\n",
                "CHANGELOG.base.md": "# Changelog\n- entry\n",
                "script/tool/new_tool.py": outil("script/tool/new_tool.py")
                + 'CMD = ["./script/tool/keep.py", "absent.sh"]\n',
                "script/tool/helper_lib.py": "def f():\n    return 1\n",
                "script/tool/runner.py": "#!/usr/bin/env python3\nX = 1\n",
                "script/tool/uses_runner.py": "from script.tool import runner\n",
                "test/test_new_tool.py": outil("test"),
                "Makefile": (
                    "VAR := x\nkeep_target:\n\techo keep\nnew_target:\n\techo new\n"
                ),
                ".claude/skills/demo/SKILL.md": MASTER[".claude/skills/demo/SKILL.md"]
                + "One more line.\n",
            },
        )
        commit(depot, "branch work")
        # Une skill d'Odoo, copie amont que git ignore : jamais lue.
        ecrire(
            depot,
            {".claude/skills/odoo-x/SKILL.md": "script/tool/new_tool.py\n"},
        )
        with mock.patch.dict(os.environ, ENV_GIT):
            cls.rapport = impact.analyser(depot)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def chemins(self, section):
        return [constat["path"] for constat in self.rapport[section]]

    def test_stale_deleted_full_path(self):
        constat = next(c for c in self.rapport["stale"] if c["path"].endswith("old.py"))
        self.assertIsNone(constat["renamed_to"])
        self.assertEqual(
            [(c["file"], c["line"]) for c in constat["citations"]], [("CLAUDE.md", 1)]
        )

    def test_stale_rename_names_the_new_path(self):
        constat = next(
            c for c in self.rapport["stale"] if c["path"] == "script/tool/move_me.py"
        )
        self.assertEqual(constat["renamed_to"], "script/tool/moved.py")
        self.assertIn("move_me.py", constat["citations"][0]["text"])

    def test_stale_bare_name(self):
        self.assertIn("script/tool/gone.sh", self.chemins("stale"))

    def test_rename_keeping_its_name_leaves_the_bare_name_valid(self):
        self.assertNotIn("script/a/same.py", self.chemins("stale"))

    def test_changed_cited_full_path_and_bare_name(self):
        constat = next(
            c
            for c in self.rapport["changed_cited"]
            if c["path"] == "script/tool/keep.py"
        )
        self.assertEqual(
            [(c["file"], c["line"]) for c in constat["citations"]],
            [
                (".claude/settings.json", 1),
                (".claude/skills/demo/SKILL.md", 1),
                ("CLAUDE.md", 1),
            ],
            "ni keep.py.bak ni other/script/tool/old.py ne citent keep.py",
        )

    def test_changed_cited_dotted_module(self):
        self.assertIn("script/tool/dotted.py", self.chemins("changed_cited"))

    def test_ambiguous_bare_name_is_not_a_citation(self):
        self.assertNotIn("script/x/dup.py", self.chemins("changed_cited"))

    def test_generated_pair_counts_for_its_base(self):
        changes = self.chemins("changed_cited")
        self.assertIn("doc/GUIDE.base.md", changes)
        self.assertNotIn("doc/GUIDE.md", changes)
        self.assertNotIn("doc/GUIDE.fr.md", changes)

    def test_changelog_and_tests_are_ignored(self):
        """CLAUDE.md cite CHANGELOG.base.md, que la branche modifie."""
        tous = [
            chemin
            for section in ("stale", "changed_cited", "new_uncited")
            for chemin in self.chemins(section)
        ]
        self.assertFalse([c for c in tous if "CHANGELOG" in c or c.startswith("test/")])

    def test_new_entry_point_cited_nowhere(self):
        self.assertEqual(
            self.chemins("new_uncited"),
            ["script/tool/new_tool.py"],
            "ni la bibliothèque, ni le script à shebang importé, ni le test",
        )

    def test_new_entry_point_siblings_and_related(self):
        constat = self.rapport["new_uncited"][0]
        self.assertEqual(
            [v["file"] for v in constat["siblings"]],
            [
                "CLAUDE.md",
                ".claude/settings.json",
                ".claude/skills/demo/SKILL.md",
                "conf/template_claude_commands_demo.md",
            ],
        )
        self.assertEqual(
            [(c["file"], c["line"]) for c in constat["related"]], [("CLAUDE.md", 5)]
        )

    def test_new_entry_point_passages_citing_what_it_calls(self):
        constat = self.rapport["new_uncited"][0]
        self.assertEqual(constat["calls"], ["script/tool/keep.py"])
        self.assertEqual(
            [(c["file"], c["line"]) for c in constat["call_passages"]],
            [
                (".claude/settings.json", 1),
                (".claude/skills/demo/SKILL.md", 1),
                ("CLAUDE.md", 1),
            ],
        )

    def test_settings_are_corpus_untracked_files_are_not(self):
        self.assertEqual(self.rapport["corpus_files"], 4)

    def test_make_targets(self):
        """« make old_target » en prose n'est pas une commande ; « VAR := x »
        n'est pas une cible."""
        cibles = self.rapport["make_targets"]
        self.assertEqual(
            [
                (c["target"], [(p["file"], p["line"]) for p in c["citations"]])
                for c in cibles["removed_cited"]
            ],
            [("old_target", [("CLAUDE.md", 3)])],
        )
        self.assertEqual(cibles["added_uncited"], ["new_target"])

    def test_corpus_touched(self):
        self.assertEqual(
            self.rapport["corpus_touched"],
            [
                {
                    "status": "M",
                    "path": ".claude/skills/demo/SKILL.md",
                    "old": ".claude/skills/demo/SKILL.md",
                }
            ],
        )

    def test_base_falls_back_to_master(self):
        self.assertIn("master", self.rapport["base"]["source"])
        self.assertNotIn("origin", self.rapport["base"]["source"])
        self.assertEqual(self.rapport["commits"], 1)

    def test_text_exit_code_and_sections(self):
        """La skill non suivie n'est pas un changement non commité."""
        code, sortie, erreur = lancer(cwd=self.depot)
        self.assertEqual(code, 1)
        self.assertNotIn("uncommitted", erreur)
        for section in ("a. STALE", "b. CHANGED", "c. NEW", "d. MAKE", "e. AGENT"):
            self.assertIn(section, sortie)
        self.assertIn("(renamed to script/tool/moved.py)", sortie)

    def test_limit_abridges_the_text(self):
        code, sortie, _ = lancer("--limit", "1", cwd=self.depot)
        self.assertEqual(code, 1)
        self.assertIn("… 2 more (--json lists them all)", sortie)

    def test_json_shape(self):
        code, sortie, _ = lancer("--json", cwd=self.depot)
        self.assertEqual(code, 1)
        rapport = json.loads(sortie)
        self.assertEqual(
            set(rapport),
            {
                "base",
                "head",
                "commits",
                "files_changed",
                "corpus_files",
                "stale",
                "changed_cited",
                "new_uncited",
                "make_targets",
                "corpus_touched",
                "findings",
                "uncommitted_changes",
            },
        )
        self.assertEqual(set(rapport["base"]), {"commit", "source"})
        self.assertEqual(
            set(rapport["stale"][0]["citations"][0]), {"file", "line", "text"}
        )
        self.assertEqual(rapport["findings"], 9)


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.depot = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def test_nothing_to_review_exits_zero(self):
        nouveau_depot(self.depot)
        ecrire(self.depot, {"test/test_only.py": "X = 1\n"})
        commit(self.depot)
        code, sortie, _ = lancer(cwd=self.depot)
        self.assertEqual(code, 0, sortie)
        self.assertIn("Nothing to review", sortie)

    def test_origin_master_is_preferred(self):
        """origin/master en retard sur master : la base est la fourche
        d'avec origin/master, et le commit de master compte dans la plage."""
        nouveau_depot(self.depot)
        fourche = git(self.depot, "rev-parse", "HEAD")
        git(self.depot, "update-ref", "refs/remotes/origin/master", fourche)
        git(self.depot, "switch", "-q", "master")
        commit(self.depot, "later on master")
        git(self.depot, "switch", "-q", "-C", "dev")
        code, sortie, _ = lancer("--json", cwd=self.depot)
        rapport = json.loads(sortie)
        self.assertEqual(code, 0)
        self.assertIn("origin/master", rapport["base"]["source"])
        self.assertEqual(rapport["base"]["commit"], fourche)
        self.assertEqual(rapport["commits"], 1)

    def test_base_option_narrows_the_range(self):
        nouveau_depot(self.depot)
        git(self.depot, "rm", "-q", "script/tool/old.py")
        commit(self.depot, "first")
        premier = git(self.depot, "rev-parse", "HEAD")
        ecrire(self.depot, {"script/tool/keep.py": outil("keep") + "# v2\n"})
        commit(self.depot, "second")
        code, sortie, _ = lancer("--json", "--base", premier, cwd=self.depot)
        rapport = json.loads(sortie)
        self.assertEqual(code, 1)
        self.assertEqual(rapport["commits"], 1)
        self.assertEqual(rapport["stale"], [])
        self.assertEqual(
            [c["path"] for c in rapport["changed_cited"]], ["script/tool/keep.py"]
        )

    def test_repo_option(self):
        nouveau_depot(self.depot)
        git(self.depot, "rm", "-q", "script/tool/old.py")
        commit(self.depot)
        with tempfile.TemporaryDirectory() as ailleurs:
            code, sortie, _ = lancer("-C", self.depot, "--json", cwd=ailleurs)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(sortie)["stale"][0]["path"], "script/tool/old.py")

    def test_uncommitted_changes_warn_and_are_left_out(self):
        nouveau_depot(self.depot)
        ecrire(self.depot, {"script/tool/keep.py": outil("keep") + "# dirty\n"})
        code, sortie, erreur = lancer("--json", cwd=self.depot)
        self.assertEqual(code, 0)
        self.assertIn("uncommitted", erreur)
        self.assertTrue(json.loads(sortie)["uncommitted_changes"])

    def test_unknown_base_exits_two(self):
        nouveau_depot(self.depot)
        code, _, erreur = lancer("--base", "no_such_ref", cwd=self.depot)
        self.assertEqual(code, 2)
        self.assertIn("git rev-parse --verify no_such_ref", erreur)

    def test_no_master_exits_two_and_names_base(self):
        nouveau_depot(self.depot, branche="main")
        code, _, erreur = lancer(cwd=self.depot)
        self.assertEqual(code, 2)
        self.assertIn("--base <ref>", erreur)

    def test_not_a_repository_exits_two(self):
        """Le plafond empêche git de trouver un dépôt qui engloberait le
        dossier temporaire."""
        plafond = {"GIT_CEILING_DIRECTORIES": os.path.dirname(self.depot)}
        code, _, erreur = lancer(cwd=self.depot, env=plafond)
        self.assertEqual(code, 2)
        self.assertIn("-C <ERPLibre root>", erreur)

    def test_bad_option_exits_two(self):
        code, _, _ = lancer("--no-such-option", cwd=self.depot)
        self.assertEqual(code, 2)


class Cas(unittest.TestCase):
    """Un dépôt par cas : master porte ``fichiers``, la branche « dev » y
    applique ses changements, puis ``rapport`` l'analyse."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.depot = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def rapport(self, base=None):
        with mock.patch.dict(os.environ, ENV_GIT):
            return impact.analyser(self.depot, base)

    def test_hook_path_with_project_dir_variable_is_cited(self):
        nouveau_depot(
            self.depot,
            {
                ".claude/settings.json": (
                    '{"command": "python3 \\"$CLAUDE_PROJECT_DIR/script/c/hook.py\\""}\n'
                ),
                "CLAUDE.md": "`${CLAUDE_PROJECT_DIR}/script/c/hook.py` runs first.\n",
                "script/c/hook.py": outil("script/c/hook.py"),
            },
        )
        git(self.depot, "mv", "script/c/hook.py", "script/c/hook_run.py")
        commit(self.depot)
        perimes = self.rapport()["stale"]
        self.assertEqual(
            [(c["file"], c["line"]) for c in perimes[0]["citations"]],
            [(".claude/settings.json", 1), ("CLAUDE.md", 1)],
        )

    def test_make_fragment_targets_and_path(self):
        """Cibles d'un conf/make.*.Makefile ; une cible retirée citée par
        son seul nom entre accents graves ; le fragment modifié et cité par
        son chemin."""
        nouveau_depot(
            self.depot,
            {
                "CLAUDE.md": (
                    "`conf/make.ssh.Makefile` : `ssh_check`, `ssh_push`.\n"
                    "make db_gone\n"
                    "To clean up, never make clean the default.\n"
                ),
                "conf/make.ssh.Makefile": "ssh_check:\n\tx\nssh_push:\n\tx\n",
                "conf/make.db.Makefile": "db_gone:\n\tx\nclean:\n\tx\n",
            },
        )
        ecrire(
            self.depot,
            {
                "conf/make.ssh.Makefile": "ssh_check:\n\tx\n",
                "conf/make.db.Makefile": "db_other:\n\tx\n",
            },
        )
        commit(self.depot)
        rapport = self.rapport()
        cibles = rapport["make_targets"]
        self.assertEqual(
            [c["target"] for c in cibles["removed_cited"]], ["db_gone", "ssh_push"]
        )
        self.assertEqual(cibles["added_uncited"], ["db_other"])
        self.assertEqual(
            [c["path"] for c in rapport["changed_cited"]], ["conf/make.ssh.Makefile"]
        )

    def test_renamed_make_fragment_is_stale(self):
        nouveau_depot(
            self.depot,
            {
                "CLAUDE.md": "`conf/make.ssh.Makefile` : `ssh_check`.\n",
                "conf/make.ssh.Makefile": "ssh_check:\n\tx\n",
            },
        )
        git(self.depot, "mv", "conf/make.ssh.Makefile", "conf/make.remote.Makefile")
        commit(self.depot)
        perimes = self.rapport()["stale"]
        self.assertEqual(
            [(c["path"], c["renamed_to"]) for c in perimes],
            [("conf/make.ssh.Makefile", "conf/make.remote.Makefile")],
        )

    def test_entry_points_without_shebang(self):
        """Un .sh sans shebang se lance s'il n'est pas sourcé ; un .sh
        sourcé est une bibliothèque, shebang ou non ; un .py à garde
        __main__ se lance sans shebang."""
        nouveau_depot(self.depot, {"CLAUDE.md": "Nothing yet.\n"})
        ecrire(
            self.depot,
            {
                "script/s/plain.sh": ". ./script/s/lib_env.sh\necho plain\n",
                "script/s/lib_env.sh": "#!/usr/bin/env bash\nX=1\n",
                "script/s/guarded.py": 'if __name__ == "__main__":\n    pass\n',
            },
        )
        commit(self.depot)
        self.assertEqual(
            [c["path"] for c in self.rapport()["new_uncited"]],
            ["script/s/guarded.py", "script/s/plain.sh"],
        )

    def test_new_entry_point_cited_by_the_branch_is_left_out(self):
        nouveau_depot(self.depot, {"CLAUDE.md": "Nothing yet.\n"})
        ecrire(
            self.depot,
            {
                "script/x/tool.py": outil("script/x/tool.py"),
                ".claude/skills/x/SKILL.md": "Run script/x/tool.py.\n",
            },
        )
        commit(self.depot)
        rapport = self.rapport()
        self.assertEqual(rapport["new_uncited"], [])
        self.assertEqual(rapport["findings"], 0)

    def test_rename_into_excluded_directory_is_judged_by_its_old_path(self):
        nouveau_depot(self.depot)
        os.makedirs(os.path.join(self.depot, "private"))
        git(self.depot, "mv", "script/tool/old.py", "private/old.py")
        commit(self.depot)
        self.assertEqual(
            [(c["path"], c["renamed_to"]) for c in self.rapport()["stale"]],
            [("script/tool/old.py", "private/old.py")],
        )

    def test_base_is_the_fork_point_when_master_moves_on(self):
        """master modifie un fichier cité après la fourche : ni la base par
        défaut ni --base master ne l'attribuent à la branche."""
        nouveau_depot(self.depot)
        ecrire(self.depot, {"other.txt": "x\n"})
        commit(self.depot, "branch work")
        git(self.depot, "switch", "-q", "master")
        ecrire(self.depot, {"script/tool/keep.py": outil("keep") + "# master\n"})
        commit(self.depot, "later on master")
        git(self.depot, "switch", "-q", "dev")
        for base in (None, "master"):
            rapport = self.rapport(base)
            self.assertEqual(
                (rapport["commits"], rapport["files_changed"], rapport["findings"]),
                (1, 1, 0),
                base,
            )


if __name__ == "__main__":
    unittest.main()
