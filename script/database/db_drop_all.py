#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import argparse
import logging
import subprocess
import sys

_logger = logging.getLogger(__name__)


def execute_shell(cmd):
    result = subprocess.run(
        cmd,
        shell=True,
        capture_output=True,
        text=True,
    )
    output = (result.stdout or "") + (result.stderr or "")
    return result.returncode, output.strip()


def get_config():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="""\
        Drop all database, caution!
""",
        epilog="""\
""",
    )
    parser.add_argument(
        "--test_only",
        help="test and test_* and other by system test.",
        action="store_true",
    )
    parser.add_argument(
        "--database",
        help="Specify database to delete, separate by coma",
    )
    args = parser.parse_args()
    return args


def main():
    config = get_config()

    status, out_db = execute_shell("./odoo_bin.sh db list")
    if status:
        # La sortie d'une liste en échec est un message d'erreur : chacune
        # de ses lignes passerait pour un nom de base à détruire.
        print("Database list failed, nothing deleted :", file=sys.stderr)
        if out_db:
            print(out_db, file=sys.stderr)
        return status
    # Une ligne blanche n'est pas une base : sans ce filtre, une liste vide
    # lance « db drop » sans nom.
    lst_db = [a.strip() for a in out_db.splitlines() if a.strip()]

    lst_database_to_delete = []
    if config.database:
        lst_database_to_delete = [
            a.strip() for a in config.database.split(",")
        ]

    cmd_all = "parallel :::"
    cmd_end = ""
    lst_db_name = []
    for db_name in lst_db:
        if config.test_only and not (
            db_name in ("test",)
            or db_name.startswith("test_")
            or db_name.startswith("new_project_")
        ):
            continue
        if lst_database_to_delete and db_name not in lst_database_to_delete:
            continue

        cmd_end += f' "./odoo_bin.sh db drop {db_name}"'
        lst_db_name.append(db_name)
    if cmd_end:
        code, sortie = execute_shell(cmd_all + cmd_end)
        if code:
            # Une destruction qui annonce un succès qu'elle n'a pas obtenu
            # est pire que celle qui échoue : l'opérateur passe à la suite en
            # croyant ses bases parties. Le cas s'atteint dès que « parallel »
            # manque du PATH — le shell rend 127 et pas une base n'est
            # touchée, pendant que la liste s'affiche.
            print("Database NOT deleted :", file=sys.stderr)
            if sortie:
                print(sortie, file=sys.stderr)
            return code
        print("Database deleted :")
        for db_name in lst_db_name:
            print(db_name)
    return 0


if __name__ == "__main__":
    # La journalisation se règle ici et non à l'import : un module qui
    # l'importe garde la sienne.
    logging.basicConfig(level=logging.DEBUG)
    sys.exit(main())
