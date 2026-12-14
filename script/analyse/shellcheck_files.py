#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Liste les scripts shell suivis par git, ceux que ShellCheck vérifie.

Un fichier en fait partie s'il est suivi par git (« git ls-files ») et
présent sur disque, et :

- s'il finit par « .sh » ;
- ou si son nom n'a pas d'extension et que sa première ligne est un shebang
  sh ou bash (« #!/bin/sh », « #!/usr/bin/env bash », …) — les hooks git,
  par exemple.

Les dépôts que Google Repo clone dans le checkout ne sont pas suivis par ce
dépôt : git ls-files les ignore d'office. Un lien symbolique est écarté, sa
cible étant vérifiée sous son propre nom si elle est suivie.

    script/analyse/shellcheck_files.py          # un chemin par ligne
    script/analyse/shellcheck_files.py -z       # séparés par NUL, pour xargs -0

Le chemin de chaque fichier est relatif à la racine du dépôt, qui est le
dossier courant ou celui que donne --root.
"""

import argparse
import os
import re
import subprocess
import sys

# « #! », un chemin absolu, puis sh ou bash, nommé directement ou passé à
# env (options de env comprises). zsh, python et les autres n'y répondent pas.
SHEBANG = re.compile(rb"^#!\s*/\S*/(?:env\s+(?:-\S+\s+)*)?(?:ba)?sh(?:\s|$)")


def is_shell_script(path):
    """Vrai si `path` est un script shell au sens de ce module."""
    if os.path.islink(path) or not os.path.isfile(path):
        return False
    name = os.path.basename(path)
    if name.endswith(".sh"):
        return True
    if "." in name:
        return False
    with open(path, "rb") as stream:
        first_line = stream.readline(256)
    return bool(SHEBANG.match(first_line))


def tracked_shell_scripts(root="."):
    """Les scripts shell suivis sous `root`, triés, relatifs à `root`."""
    listing = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=root,
        capture_output=True,
        check=True,
    ).stdout
    paths = [p.decode("utf-8") for p in listing.split(b"\0") if p]
    return sorted(p for p in paths if is_shell_script(os.path.join(root, p)))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="List the shell scripts tracked by git."
    )
    parser.add_argument(
        "-z", action="store_true", help="separate paths with NUL, not newline"
    )
    parser.add_argument(
        "--root", default=".", help="repository root; the current directory"
    )
    args = parser.parse_args(argv)
    end = "\0" if args.z else "\n"
    sys.stdout.write("".join(p + end for p in tracked_shell_scripts(args.root)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
