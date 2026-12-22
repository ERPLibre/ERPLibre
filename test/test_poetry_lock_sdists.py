#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les paquets sans roue que pip construit avant « poetry install » sous
Python 3.7 : script/poetry/poetry_lock_sdists.py et son appel."""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "script" / "poetry"))

import poetry_lock_sdists as pls  # noqa: E402

ACCEPTEES = {
    "cp37-cp37m-manylinux_2_17_x86_64",
    "cp37-abi3-manylinux1_x86_64",
    "py3-none-any",
    "py37-none-any",
}

VERROU = """
[[package]]
name = "x-pur-source"
version = "1.0"
files = [
    {file = "x-pur-source-1.0.tar.gz", hash = "sha256:aa"},
]

[[package]]
name = "x_roue_universelle"
version = "2.0"
files = [
    {file = "x_roue_universelle-2.0-py2.py3-none-any.whl", hash = "sha256:bb"},
    {file = "x_roue_universelle-2.0.tar.gz", hash = "sha256:cc"},
]

[[package]]
name = "x-roue-cp38"
version = "3.0"
files = [
    {file = "x_roue_cp38-3.0-cp38-cp38-manylinux_2_17_x86_64.whl", hash = "sha256:dd"},
    {file = "x-roue-cp38-3.0.zip", hash = "sha256:ee"},
]

[[package]]
name = "x-roue-seule"
version = "4.0"
files = [
    {file = "x_roue_seule-4.0-cp39-cp39-win_amd64.whl", hash = "sha256:ff"},
]

[[package]]
name = "x-depuis-git"
version = "5.0"
files = []

[package.source]
type = "git"
url = "https://example.invalid/x-depuis-git.git"
reference = "main"
resolved_reference = "0000000000000000000000000000000000000000"

[[package]]
name = "x-windows-source"
version = "6.0"
files = [
    {file = "x-windows-source-6.0.tar.gz", hash = "sha256:gg"},
]
"""

# Ce que « poetry export » écrit : x-windows-source n'y est pas, Poetry ne
# l'installerait pas dans ce venv.
EXPORT = """x-pur-source==1.0 ; python_version >= "3.7" and python_version < "3.8" \\
    --hash=sha256:aa
x-roue-cp38==3.0 ; python_version >= "3.7" \\
    --hash=sha256:dd \\
    --hash=sha256:ee
x-roue-seule==4.0 ; python_version >= "3.7" \\
    --hash=sha256:ff
x_roue_universelle==2.0 ; python_version >= "3.7" \\
    --hash=sha256:bb \\
    --hash=sha256:cc
x-depuis-git @ git+https://example.invalid/x-depuis-git.git@main ; python_version >= "3.7"
"""


def verrou():
    import tomllib

    return tomllib.loads(VERROU)


class TestEtiquettes(unittest.TestCase):
    def test_compressed_tags_expand(self):
        self.assertEqual(
            pls.etiquettes_roue("x-1.0-py2.py3-none-any.whl"),
            {"py2-none-any", "py3-none-any"},
        )

    def test_build_number_is_skipped(self):
        self.assertEqual(
            pls.etiquettes_roue("x-1.0-1-cp37-cp37m-manylinux1_x86_64.whl"),
            {"cp37-cp37m-manylinux1_x86_64"},
        )

    def test_not_a_wheel(self):
        self.assertEqual(pls.etiquettes_roue("x-1.0.tar.gz"), set())


class TestSelection(unittest.TestCase):
    def test_only_source_packages_without_a_usable_wheel(self):
        gardees = pls.selection(EXPORT, verrou(), ACCEPTEES)
        noms = [re.match(r"[^=\s]+", g).group(0) for g in gardees]
        # x-roue-cp38 : sa roue vise 3.8, son archive source sert sous 3.7.
        self.assertEqual(noms, ["x-pur-source", "x-roue-cp38"])

    def test_the_line_keeps_its_markers_and_every_hash(self):
        (premiere, seconde) = pls.selection(EXPORT, verrou(), ACCEPTEES)
        self.assertIn('python_version < "3.8"', premiere)
        self.assertIn("--hash=sha256:aa", premiere)
        self.assertIn("--hash=sha256:dd", seconde)
        self.assertIn("--hash=sha256:ee", seconde)

    def test_a_wheel_only_package_is_left_to_poetry(self):
        """Sans archive source, pip n'a rien de mieux à faire que Poetry."""
        self.assertNotIn("x-roue-seule", pls.sources_seules(
            pls.fichiers_du_verrou(verrou()), ACCEPTEES
        ))

    def test_git_sources_are_left_to_poetry(self):
        self.assertNotIn("x-depuis-git", pls.fichiers_du_verrou(verrou()))

    def test_a_package_poetry_would_not_install_is_left_out(self):
        gardees = "\n".join(pls.selection(EXPORT, verrou(), ACCEPTEES))
        self.assertNotIn("x-windows-source", gardees)

    def test_a_newer_interpreter_needs_nothing(self):
        acceptees = ACCEPTEES | {"cp38-cp38-manylinux_2_17_x86_64"}
        gardees = pls.selection(EXPORT, verrou(), acceptees)
        self.assertEqual(
            [g.split("==")[0] for g in gardees], ["x-pur-source"]
        )


class TestMain(unittest.TestCase):
    def lancer(self, etiquettes):
        with tempfile.TemporaryDirectory() as dossier:
            chemins = {}
            for nom, contenu in (
                ("poetry.lock", VERROU),
                ("export.txt", EXPORT),
                ("tags.txt", etiquettes),
            ):
                chemins[nom] = os.path.join(dossier, nom)
                with open(chemins[nom], "w", encoding="utf-8") as fichier:
                    fichier.write(contenu)
            return subprocess.run(
                [
                    sys.executable,
                    str(RACINE / "script" / "poetry" / "poetry_lock_sdists.py"),
                    "--export",
                    chemins["export.txt"],
                    "--tags",
                    chemins["tags.txt"],
                    chemins["poetry.lock"],
                ],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
            )

    def test_prints_a_pip_requirements_file(self):
        fait = self.lancer("\n".join(sorted(ACCEPTEES)) + "\n")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertTrue(fait.stdout.startswith("x-pur-source==1.0 ;"))

    def test_no_tags_is_a_tool_failure(self):
        fait = self.lancer("")
        self.assertEqual(fait.returncode, 2)
        self.assertEqual(fait.stdout, "")


class TestInstallScript(unittest.TestCase):
    TEXTE = (RACINE / "script" / "install" / "install_locally.sh").read_text(
        encoding="utf-8"
    )

    def test_pip_runs_before_poetry_install_for_python_3_7_only(self):
        appel = self.TEXTE.index("./script/poetry/poetry_lock_sdists.py")
        installe = self.TEXTE.index(
            '"${POETRY_ODOO_PATH}" install --no-root ${POETRY_VERBOSE}'
        )
        self.assertLess(appel, installe)
        bloc = self.TEXTE[self.TEXTE.rindex("case ", 0, appel) : appel]
        self.assertIn('"${PYTHON_VERSION_MAJOR}"', bloc)
        self.assertIn("3.[0-7])", bloc)

    def test_pip_is_pinned_by_the_lock_hashes(self):
        appel = self.TEXTE.index("./script/poetry/poetry_lock_sdists.py")
        suite = self.TEXTE[appel : appel + 1200]
        self.assertIn("--require-hashes", suite)
        self.assertIn("--no-deps", suite)


if __name__ == "__main__":
    unittest.main()
