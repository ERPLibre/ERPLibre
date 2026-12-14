#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Conversion de la sortie json1 de ShellCheck en SARIF, et liste des
scripts shell que le flux de travail ShellCheck vérifie.

La conversion se teste sur des sorties json1 inventées : aucun binaire
ShellCheck n'est nécessaire. La liste se teste dans un dépôt git
temporaire.
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "script", "analyse"))

import shellcheck_files  # noqa: E402
import shellcheck_sarif  # noqa: E402


def _comment(code, level="warning", path="script/exemple.sh", line=3, **extra):
    """Un commentaire json1 inventé."""
    comment = {
        "file": path,
        "line": line,
        "endLine": line,
        "column": 5,
        "endColumn": 9,
        "level": level,
        "code": code,
        "message": f"message inventé {code}",
        "fix": None,
    }
    comment.update(extra)
    return comment


def _results(sarif):
    return sarif["runs"][0]["results"]


def _rules(sarif):
    return sarif["runs"][0]["tool"]["driver"]["rules"]


class TestConvert(unittest.TestCase):
    def test_schema_basics(self):
        sarif = shellcheck_sarif.convert({"comments": [_comment(2034)]})
        self.assertEqual(sarif["version"], "2.1.0")
        self.assertIn("sarif-2.1.0", sarif["$schema"])
        self.assertEqual(len(sarif["runs"]), 1)
        driver = sarif["runs"][0]["tool"]["driver"]
        self.assertEqual(driver["name"], "ShellCheck")
        self.assertEqual(driver["informationUri"], "https://www.shellcheck.net")
        self.assertNotIn("version", driver)

    def test_tool_version(self):
        sarif = shellcheck_sarif.convert(None, tool_version="9.8.7")
        self.assertEqual(sarif["runs"][0]["tool"]["driver"]["version"], "9.8.7")

    def test_empty_input(self):
        for data in (None, {}, {"comments": []}):
            with self.subTest(data=data):
                sarif = shellcheck_sarif.convert(data)
                self.assertEqual(_results(sarif), [])
                self.assertEqual(_rules(sarif), [])
        self.assertIsNone(shellcheck_sarif.parse_json1(""))
        self.assertIsNone(shellcheck_sarif.parse_json1(" \n"))

    def test_level_mapping(self):
        attendu = {
            "error": "error",
            "warning": "warning",
            "info": "note",
            "style": "note",
        }
        comments = [_comment(2000 + i, level=level) for i, level in enumerate(attendu)]
        sarif = shellcheck_sarif.convert({"comments": comments})
        self.assertEqual([r["level"] for r in _results(sarif)], list(attendu.values()))

    def test_rules_deduplicated(self):
        comments = [
            _comment(2086, line=1, message="premier"),
            _comment(2034, line=2),
            _comment(2086, line=4, message="second"),
        ]
        sarif = shellcheck_sarif.convert({"comments": comments})
        rules = _rules(sarif)
        self.assertEqual([r["id"] for r in rules], ["SC2086", "SC2034"])
        # La description de la règle est générique ; le texte propre à chaque
        # occurrence reste dans le message de son résultat.
        self.assertEqual(rules[0]["shortDescription"]["text"], "ShellCheck SC2086")
        self.assertEqual(rules[1]["shortDescription"]["text"], "ShellCheck SC2034")
        results = _results(sarif)
        self.assertEqual([r["ruleId"] for r in results], ["SC2086", "SC2034", "SC2086"])
        self.assertEqual([r["ruleIndex"] for r in results], [0, 1, 0])
        self.assertEqual(results[0]["message"]["text"], "premier")
        self.assertEqual(results[2]["message"]["text"], "second")

    def test_help_uri(self):
        sarif = shellcheck_sarif.convert({"comments": [_comment(1091)]})
        self.assertEqual(
            _rules(sarif)[0]["helpUri"], "https://www.shellcheck.net/wiki/SC1091"
        )

    def test_region(self):
        comment = _comment(2034, line=7, endLine=8, column=2, endColumn=11)
        sarif = shellcheck_sarif.convert({"comments": [comment]})
        location = _results(sarif)[0]["locations"][0]["physicalLocation"]
        self.assertEqual(
            location["region"],
            {"startLine": 7, "startColumn": 2, "endLine": 8, "endColumn": 11},
        )

    def test_region_end_before_start_dropped(self):
        comment = _comment(2034, line=7, endLine=6, column=2, endColumn=11)
        sarif = shellcheck_sarif.convert({"comments": [comment]})
        region = _results(sarif)[0]["locations"][0]["physicalLocation"]["region"]
        self.assertEqual(region, {"startLine": 7, "startColumn": 2})


class TestNormalizePath(unittest.TestCase):
    def test_leading_dot_slash(self):
        self.assertEqual(
            shellcheck_sarif.normalize_path("./script/x.sh"), "script/x.sh"
        )

    def test_relative_untouched(self):
        self.assertEqual(shellcheck_sarif.normalize_path("script/x.sh"), "script/x.sh")

    def test_absolute_under_root(self):
        with tempfile.TemporaryDirectory() as racine:
            chemin = os.path.join(racine, "outil", "x.sh")
            self.assertEqual(
                shellcheck_sarif.normalize_path(chemin, racine), "outil/x.sh"
            )

    def test_absolute_outside_root_stays(self):
        with tempfile.TemporaryDirectory() as racine:
            ailleurs = os.path.join(os.path.dirname(racine), "autre", "x.sh")
            self.assertEqual(
                shellcheck_sarif.normalize_path(ailleurs, racine), ailleurs
            )

    def test_uri_in_result(self):
        comment = _comment(2034, path="./outil/y.sh")
        sarif = shellcheck_sarif.convert({"comments": [comment]})
        location = _results(sarif)[0]["locations"][0]["physicalLocation"]
        self.assertEqual(location["artifactLocation"]["uri"], "outil/y.sh")


class TestMain(unittest.TestCase):
    def test_file_to_file(self):
        with tempfile.TemporaryDirectory() as dossier:
            entree = os.path.join(dossier, "sc.json")
            sortie = os.path.join(dossier, "sc.sarif")
            with open(entree, "w", encoding="utf-8") as stream:
                json.dump({"comments": [_comment(2148, level="error")]}, stream)
            code = shellcheck_sarif.main(
                [entree, "-o", sortie, "--tool-version", "1.2.3"]
            )
            self.assertEqual(code, 0)
            with open(sortie, encoding="utf-8") as stream:
                sarif = json.load(stream)
        self.assertEqual(_results(sarif)[0]["level"], "error")
        self.assertEqual(sarif["runs"][0]["tool"]["driver"]["version"], "1.2.3")

    def test_empty_file_to_stdout(self):
        with tempfile.TemporaryDirectory() as dossier:
            entree = os.path.join(dossier, "vide.json")
            open(entree, "w").close()
            sortie = io.StringIO()
            with redirect_stdout(sortie):
                shellcheck_sarif.main([entree])
        sarif = json.loads(sortie.getvalue())
        self.assertEqual(_results(sarif), [])


class TestShellcheckFiles(unittest.TestCase):
    def setUp(self):
        # Un GIT_DIR hérité, celui d'un hook par exemple, ferait lire à git
        # un autre dépôt que le dossier temporaire.
        propre = {
            k: v
            for k, v in os.environ.items()
            if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
        }
        patcher = mock.patch.dict(os.environ, propre, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _depot(self, dossier, fichiers):
        for nom, contenu in fichiers.items():
            chemin = os.path.join(dossier, nom)
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(chemin, "w", encoding="utf-8") as stream:
                stream.write(contenu)
        subprocess.run(["git", "init", "-q", dossier], check=True)
        subprocess.run(["git", "-C", dossier, "add", "--", *fichiers], check=True)

    def test_selection(self):
        fichiers = {
            "a.sh": "echo sans shebang\n",
            "outil/hook": "#!/usr/bin/env bash\necho\n",
            "outil/posix": "#!/bin/sh\necho\n",
            "outil/env_opt": "#!/usr/bin/env -S bash -e\necho\n",
            "outil/zsh": "#!/bin/zsh\necho\n",
            "outil/py": "#!/usr/bin/env python3\nprint()\n",
            "outil/texte": "rien\n",
            "outil/x.py": "#!/bin/bash\n",
        }
        with tempfile.TemporaryDirectory() as dossier:
            self._depot(dossier, fichiers)
            with open(os.path.join(dossier, "non_suivi.sh"), "w") as stream:
                stream.write("echo\n")
            os.symlink("a.sh", os.path.join(dossier, "lien.sh"))
            subprocess.run(["git", "-C", dossier, "add", "lien.sh"], check=True)
            trouves = shellcheck_files.tracked_shell_scripts(dossier)
        self.assertEqual(
            trouves,
            ["a.sh", "outil/env_opt", "outil/hook", "outil/posix"],
        )


if __name__ == "__main__":
    unittest.main()
