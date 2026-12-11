#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import argparse
import json
import logging
import os
import sys
import zipfile

new_path = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.append(new_path)

from script.execute import execute

_logger = logging.getLogger(__name__)


def get_config():
    """Parse command line arguments, extracting the config file name,
    returning the union of config file and command line arguments

    :return: dict of config file settings and command line arguments
    """
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="""\
        Extract all repo paths from a list of installed modules.
        Use --module "module_a;module_b"
""",
        epilog="""\
""",
    )
    parser.add_argument("--module", required=True, help="Module list separate by ;")
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Will show all debug and execution information",
    )
    args = parser.parse_args()

    # argparse exige --module, mais laisse passer une valeur vide, que
    # produit un appelant qui ne trouve aucun module : elle ne nommerait
    # aucun module et ne rendrait aucun dépôt sans dire pourquoi.
    die(not args.module, "Take --module")

    return args


def main():
    config = get_config()

    lst_module = set(config.module.split(";"))

    cmd = "parallel ::: " + " ".join(
        [
            f"'./script/addons/check_addons_exist.py --output_path -m \"{a}\"'"
            for a in lst_module
        ]
    )
    execute_cmd = execute.Execute()
    status, output = execute_cmd.exec_command_live(
        cmd,
        quiet=not config.debug,
        source_erplibre=False,
        single_source_erplibre=True,
        return_status_and_output=True,
    )
    for path_repo in repos_from_lines(output):
        print(path_repo)


def repos_from_lines(lines):
    """Rend, triés et sans doublon, les dépôts des modules trouvés.

    `lines` est la sortie fusionnée de check_addons_exist.py : un chemin de
    module par module trouvé, mais aussi, sur la même sortie, le journal
    d'un module absent ou en conflit. Seule une ligne qui nomme un dossier
    existant est un module ; le dépôt est son parent.
    """
    repos = set()
    for line in lines:
        path_module = line.strip()
        if path_module and os.path.isdir(path_module):
            repos.add(os.path.dirname(path_module))
    return sorted(repos)


def die(cond, message, code=1):
    if cond:
        print(message, file=sys.stderr)
        sys.exit(code)


if __name__ == "__main__":
    # La journalisation se règle ici et non à l'import : un module qui
    # l'importe garde la sienne.
    logging.basicConfig(level=os.environ.get("LOGLEVEL", "INFO"))
    main()
