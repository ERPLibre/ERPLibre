#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La garde de rétrécissement avant un repo sync.

Tout repo sync supprime, .git compris, chaque chemin de
.repo/project.list que le manifeste ne retient plus : un projet sorti du
manifeste, les jeux d'un manifeste qui ne les nomme plus par exemple, part
avec ses branches locales. script/manifest/repo_shrink_guard.sh porte la
garde ; ces tests gardent :

- repo_shrink_paths écrit chaque chemin de project.list encore sur le
  disque que « repo list -p --all » ne nomme plus, rien sans project.list,
  et rend 2 quand repo list échoue ;
- manifest_shrink_guard refuse, sur stderr, en nommant chaque chemin et
  le remède, et laisse passer un rétrécissement qui ne supprime rien ;
- chaque script/manifest/update_manifest_*.sh source la garde et la lance
  après son dernier repo init et avant son repo sync, qu'un refus empêche ;
- l'installateur d'ERPLibre Home emploie la même garde.
"""

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
GARDE = RACINE / "script/manifest/repo_shrink_guard.sh"
SCRIPTS = sorted((RACINE / "script/manifest").glob("update_manifest_*.sh"))
INSTALLEUR = RACINE / "script/install/install_erplibre_home.sh"

# Un faux repo : « list -p --all » rend $RETENUS, ou échoue avec ECHEC.
FAUX_REPO = (
    "#!/bin/sh\n"
    '[ "$1 $2 $3" = "list -p --all" ] || exit 9\n'
    '[ -z "${ECHEC:-}" ] || { echo "repo: manifest illisible" >&2; exit 1; }\n'
    'printf "%s" "$RETENUS"\n'
)


class LaGarde(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.tmp = Path(dossier.name)
        self.depot = self.tmp / "depot"
        (self.depot / ".repo").mkdir(parents=True)
        self.repo = self.tmp / "repo"
        self.repo.write_text(FAUX_REPO, encoding="utf-8")
        self.repo.chmod(0o755)

    def projet(self, chemin):
        """Un projet sur le disque : son .git suffit à la garde."""
        (self.depot / chemin / ".git").mkdir(parents=True)

    def liste(self, *chemins):
        (self.depot / ".repo/project.list").write_text(
            "".join(c + "\n" for c in chemins), encoding="utf-8"
        )

    def lancer(self, appel, retenus, echec=False):
        env = {k: v for k, v in os.environ.items() if k != "ECHEC"}
        env["RETENUS"] = retenus
        if echec:
            env["ECHEC"] = "1"
        return subprocess.run(
            ["bash", "-c", '. "$1"\n' + appel, "garde", str(GARDE)],
            cwd=self.depot,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_a_project_on_disk_the_manifest_drops_is_named(self):
        self.liste("odoo18.0/addons/OCA_web", "script/stream_deck/games")
        self.projet("odoo18.0/addons/OCA_web")
        self.projet("script/stream_deck/games")
        fait = self.lancer(
            'repo_shrink_paths . "%s"' % self.repo,
            "odoo18.0/addons/OCA_web\n",
        )
        self.assertEqual(0, fait.returncode, fait.stderr)
        self.assertEqual("script/stream_deck/games\n", fait.stdout)

    def test_a_dropped_project_gone_from_disk_is_not_named(self):
        """Absent du disque, il n'a rien à perdre : repo ne supprime rien."""
        self.liste("script/stream_deck/games", "doc/exemple")
        (self.depot / "doc/exemple").mkdir(parents=True)
        fait = self.lancer('repo_shrink_paths . "%s"' % self.repo, "")
        self.assertEqual(0, fait.returncode, fait.stderr)
        self.assertEqual("", fait.stdout)

    def test_without_project_list_repo_is_not_even_asked(self):
        fait = self.lancer(
            'repo_shrink_paths . "%s"' % self.repo, "", echec=True
        )
        self.assertEqual(0, fait.returncode, fait.stderr)
        self.assertEqual("", fait.stdout)

    def test_a_failing_repo_list_returns_two(self):
        self.liste("script/stream_deck/games")
        self.projet("script/stream_deck/games")
        fait = self.lancer(
            'repo_shrink_paths . "%s"' % self.repo, "", echec=True
        )
        self.assertEqual(2, fait.returncode)
        self.assertEqual("", fait.stdout)
        self.assertIn("manifest illisible", fait.stderr)

    def test_the_manifest_guard_refuses_and_names_the_remedy(self):
        self.liste("a/un", "script/stream_deck/games", "b/deux")
        for chemin in ("a/un", "script/stream_deck/games", "b/deux"):
            self.projet(chemin)
        fait = self.lancer(
            'manifest_shrink_guard "%s" && echo synchronise' % self.repo,
            "a/un\n",
        )
        self.assertEqual(1, fait.returncode)
        self.assertNotIn("synchronise", fait.stdout)
        self.assertIn("  script/stream_deck/games\n  b/deux\n", fait.stderr)
        self.assertNotIn("a/un", fait.stderr)
        self.assertIn("local branches", fait.stderr)
        self.assertIn("Move each one aside", fait.stderr)

    def test_the_manifest_guard_passes_when_nothing_is_deleted(self):
        self.liste("a/un")
        self.projet("a/un")
        fait = self.lancer(
            'manifest_shrink_guard "%s" && echo synchronise' % self.repo,
            "a/un\nc/trois\n",
        )
        self.assertEqual(0, fait.returncode, fait.stderr)
        self.assertEqual("synchronise\n", fait.stdout)
        self.assertEqual("", fait.stderr)

    def test_the_manifest_guard_refuses_when_repo_list_fails(self):
        self.liste("a/un")
        self.projet("a/un")
        fait = self.lancer(
            'manifest_shrink_guard "%s" && echo synchronise' % self.repo,
            "",
            echec=True,
        )
        self.assertEqual(1, fait.returncode)
        self.assertNotIn("synchronise", fait.stdout)
        self.assertIn("repo list", fait.stderr)


class LesScriptsDeManifeste(unittest.TestCase):
    def test_every_update_script_guards_between_init_and_sync(self):
        self.assertTrue(SCRIPTS)
        for script in SCRIPTS:
            with self.subTest(script=script.name):
                lignes = script.read_text(encoding="utf-8").splitlines()
                code = [
                    (n, ligne.strip())
                    for n, ligne in enumerate(lignes)
                    if not ligne.lstrip().startswith("#")
                ]
                source = [
                    n
                    for n, l in code
                    if l == ". ./script/manifest/repo_shrink_guard.sh"
                ]
                garde = [
                    n
                    for n, l in code
                    if re.fullmatch(
                        r"manifest_shrink_guard \.venv\.erplibre/bin/repo"
                        r" \|\| exit 1",
                        l,
                    )
                ]
                init = [n for n, l in code if l.startswith("repo_init ")]
                sync = [n for n, l in code if " sync" in l and "repo" in l]
                self.assertEqual(1, len(source), "source")
                self.assertEqual(1, len(garde), "guard")
                self.assertTrue(init and sync, "init and sync")
                self.assertLess(source[0], garde[0])
                self.assertLess(max(init), garde[0])
                self.assertLess(garde[0], min(sync))

    def test_the_installer_uses_the_same_guard(self):
        texte = INSTALLEUR.read_text(encoding="utf-8")
        self.assertIn("/script/manifest/repo_shrink_guard.sh", texte)
        self.assertIn("repo_shrink_paths", texte)


if __name__ == "__main__":
    unittest.main()
