#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Tout script shell suivi commence par « #!/usr/bin/env bash ».

La liste des scripts est celle que vérifie ShellCheck en CI
(script/analyse/shellcheck_files.py) : les « .sh » suivis, et les fichiers
sans extension dont la première ligne est un shebang sh ou bash. Une
bibliothèque seulement chargée par « source » porte le même shebang : il
dit le dialecte à ShellCheck et au lecteur, et le fichier reste en mode
644. ShellCheck accepte aussi « # shellcheck shell=bash », « #!/bin/bash »
ou « #!/bin/sh » ; ce test les refuse pour qu'un seul en-tête existe.
"""

import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "script", "analyse"))

import shellcheck_files  # noqa: E402

SHEBANG = "#!/usr/bin/env bash"


def first_line(path):
    """La première ligne de `path`, sans fin de ligne."""
    with open(path, encoding="utf-8", errors="replace") as stream:
        return stream.readline().rstrip("\r\n")


def wrong_shebang(root):
    """Les scripts shell suivis sous `root` qui n'ouvrent pas sur SHEBANG,
    avec leur première ligne, triés par chemin."""
    return [
        (path, first_line(os.path.join(root, path)))
        for path in shellcheck_files.tracked_shell_scripts(root)
        if first_line(os.path.join(root, path)) != SHEBANG
    ]


class TestLeDepotSuitLaRegle(unittest.TestCase):
    def test_every_tracked_shell_script_starts_with_the_bash_shebang(self):
        self.assertEqual(wrong_shebang(ROOT), [])


class TestLeControleVoitCeQuIlRefuse(unittest.TestCase):
    """Le contrôle lui-même, dans un dépôt git temporaire aux noms inventés."""

    def depot(self, fichiers):
        dossier = tempfile.mkdtemp(prefix="shebang-")
        self.addCleanup(subprocess.run, ["rm", "-rf", dossier], check=False)
        subprocess.run(["git", "init", "-q", dossier], check=True)
        for nom, contenu in fichiers.items():
            chemin = os.path.join(dossier, nom)
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(chemin, "w", encoding="utf-8") as stream:
                stream.write(contenu)
        subprocess.run(["git", "-C", dossier, "add", "--", *fichiers], check=True)
        return dossier

    def test_other_headers_are_refused_and_the_rule_passes(self):
        dossier = self.depot(
            {
                "bon.sh": SHEBANG + "\necho ok\n",
                "bibliotheque.sh": SHEBANG + "\nfonction() { :; }\n",
                "binbash.sh": "#!/bin/bash\necho\n",
                "binsh.sh": "#!/bin/sh\necho\n",
                "directive.sh": "# shellcheck shell=bash\necho\n",
                "vide.sh": "echo sans en-tete\n",
                "hooks/sans-extension": "#!/bin/sh\necho\n",
                "outil.py": "#!/usr/bin/env python3\n",
            }
        )
        self.assertEqual(
            wrong_shebang(dossier),
            [
                ("binbash.sh", "#!/bin/bash"),
                ("binsh.sh", "#!/bin/sh"),
                ("directive.sh", "# shellcheck shell=bash"),
                ("hooks/sans-extension", "#!/bin/sh"),
                ("vide.sh", "echo sans en-tete"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
