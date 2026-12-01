#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import os
import shlex
import subprocess
import sys

IGNORE_EXTENSION = []
IGNORE_FILE_NAME = ["Makefile"]


def execute_shell(cmd):
    result = subprocess.run(
        cmd,
        shell=True,
        capture_output=True,
        text=True,
    )
    output = (result.stdout or "") + (result.stderr or "")
    return result.returncode, output.strip()


def get_modified_files():
    lst_cmd_git_status = ["git", "status", "--porcelain"]
    path_repo_bin = ".venv.erplibre/bin/repo"
    if os.path.exists(path_repo_bin):
        lst_cmd_git_status_repo = [
            path_repo_bin,
            "forall",
            "-p",
            "-c",
            "git status -s",
        ]
    else:
        lst_cmd_git_status_repo = []
    try:
        print(" ".join(lst_cmd_git_status))
        result = subprocess.run(
            lst_cmd_git_status,
            capture_output=True,
            text=True,
            check=True,
        )
        lines_local = result.stdout.strip().split("\n")

        lst_lines = [(".", lines_local)]

        lines_project = []
        if lst_cmd_git_status_repo:
            print(" ".join(lst_cmd_git_status_repo))

            # Google Repo est FACULTATIF ici : il n'ajoute que les dépôts
            # rapatriés. Son échec laissait pourtant tomber la liste locale
            # déjà obtenue, et « make format » rendait 0 sans avoir formaté
            # une ligne. Il est donc joué sans check, et ce qu'il a écrit est
            # RELAYÉ : capturée puis jetée, sa sortie d'erreur emportait la
            # seule explication — le hashbang de bin/repo est relatif, si bien
            # qu'un lancement hors de la racine échoue sans dire pourquoi.
            result = subprocess.run(
                lst_cmd_git_status_repo,
                capture_output=True,
                text=True,
            )
            if result.returncode:
                print(
                    f"repo forall a rendu {result.returncode} : les depots"
                    " rapatries sont ignores, les fichiers locaux sont"
                    " formates quand meme."
                )
                for flux in (result.stderr, result.stdout):
                    if flux and flux.strip():
                        print(f"  {flux.strip()}")
            else:
                lines_project = result.stdout.strip().split("\n\n")

        if os.path.isfile(".odoo-version"):
            with open(".odoo-version") as txt:
                odoo_version = txt.read()
            path_addons = os.path.join(f"odoo{odoo_version}", "addons", "addons")
            if os.path.exists(os.path.join(path_addons, ".git")):
                # Detected hidden private repository
                result = subprocess.run(
                    ["git", "status", "--porcelain"],
                    cwd=path_addons,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                output = result.stdout.strip()
                if output:
                    lines_addons_project = f"project {path_addons}/\n" + output
                    lines_project.append(lines_addons_project)

        for str_project_line in lines_project:
            line_repo = str_project_line.split("\n")
            projet_name = line_repo[0]
            lines_local = line_repo[1:]
            directory_project = projet_name[len("project ") :]
            lst_lines.append((directory_project, lines_local))

        modified_files = []
        for directory, lines in lst_lines:
            for line in lines:
                if not line:
                    continue

                try:
                    has_space = False
                    file_path_space = ""
                    if '"' in line:
                        has_space = True
                        file_path_space = line[line.index('"') + 1 : line.rindex('"')]
                        line = line.replace(f'"{file_path_space}"', "replace")
                    if "->" in line:
                        # Example : M file_01 -> file_02
                        status, old_file_path, code, file_path = (
                            line.strip().replace("  ", " ").split(" ")
                        )
                    else:
                        # Example : M file_01
                        status, file_path = line.strip().replace("  ", " ").split(" ")
                    if has_space:
                        file_path = file_path_space
                    # Remove ignoring
                    if (
                        file_path.endswith(".zip")
                        or file_path.endswith(".tar.gz")
                        or file_path.endswith("__pycache__/")
                    ):
                        continue
                    file_path = os.path.join(directory, file_path)

                except Exception as e:
                    print(f"'{line}'")
                    raise e

                if (
                    status == "M"
                    or status == "A"
                    or status == "AM"
                    or status == "MM"
                    or status == "R"
                    or status == "RM"
                    or status == "??"
                ):
                    modified_files.append((status, file_path))
                elif status == "D":
                    # Ignore to format removed file
                    pass
                else:
                    print(f"Not supported status '{status}'")

        return modified_files
    except subprocess.CalledProcessError as e:
        print(f"Error execution with git command: {e}")
        return None


def commande_format(fichiers):
    """La commande qui formate FICHIERS [(statut, chemin)] : UN appel de
    format.sh pour tous les chemins, qui ne lit ainsi la norme de chaque
    dépôt d'addons qu'une fois. Les chemins sont cités pour le shell."""
    chemins = [chemin for _statut, chemin in fichiers]
    return shlex.join(["./script/maintenance/format.sh", *chemins])


if __name__ == "__main__":
    files = get_modified_files()
    if files:
        for status, path in files:
            print(f"Statut: '{status}', Fichier: {path}")
        cmd_format = commande_format(files)
        print(cmd_format)
        status, output = execute_shell(cmd_format)
        if status != 0:
            print(output)
        sys.exit(status)
    elif files is None:
        # get_modified_files a échoué sur le dépôt lui-même : rendre 0
        # laisserait croire que tout est formaté.
        sys.exit(1)
    else:
        print("Aucun fichier modifie a formater.")
