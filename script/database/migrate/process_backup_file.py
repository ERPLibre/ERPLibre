#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import argparse
import sys
import zipfile


def process_zip(
    path_backup_zip, path_output_zip, word_to_delete, file_to_modify
):
    # Ouvrir le zip d'entrée en lecture
    try:
        with zipfile.ZipFile(path_backup_zip, "r") as zin:
            # Les fichiers visés se décodent et se filtrent AVANT que la
            # sortie soit ouverte : un échec de décodage sort sans laisser
            # sur disque un zip valide d'où manquerait le fichier visé.
            dct_new_data = {}
            for index, item in enumerate(zin.infolist()):
                if item.filename != file_to_modify:
                    continue
                try:
                    # On suppose un fichier texte en UTF-8
                    text = zin.read(item).decode("utf-8")
                except UnicodeDecodeError:
                    print(
                        f"Erreur : impossible de décoder {file_to_modify} en UTF-8",
                        file=sys.stderr,
                    )
                    sys.exit(1)

                # Filtrer les lignes qui NE contiennent PAS le mot à supprimer
                lines = text.splitlines(
                    keepends=True
                )  # garder les fins de lignes
                filtered_lines = [
                    line for line in lines if word_to_delete not in line
                ]
                dct_new_data[index] = "".join(filtered_lines).encode("utf-8")

            # La sortie a sa propre erreur : un dossier de sortie absent ou
            # non inscriptible ne se confond pas avec une source introuvable.
            try:
                zout = zipfile.ZipFile(path_output_zip, "w")
            except OSError as exc:
                print(
                    f"Erreur : zip de sortie impossible à écrire :"
                    f" {path_output_zip} ({exc.strerror})",
                    file=sys.stderr,
                )
                sys.exit(1)
            with zout:
                for index, item in enumerate(zin.infolist()):
                    if index in dct_new_data:
                        # Écrire la version modifiée dans le nouveau zip
                        zout.writestr(item, dct_new_data[index])
                    else:
                        # Pour les autres fichiers, on recopie tel quel
                        zout.writestr(item, zin.read(item))

    except FileNotFoundError:
        print(
            f"Erreur : fichier zip source introuvable : {path_backup_zip}",
            file=sys.stderr,
        )
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        description="Modifier un fichier dans un zip en supprimant les lignes contenant un mot donné."
    )
    parser.add_argument(
        "--path_backup_zip",
        required=True,
        help="Chemin vers le zip original",
    )
    parser.add_argument(
        "--path_output_zip",
        required=True,
        help="Chemin vers le nouveau zip à créer",
    )
    parser.add_argument(
        "--word_to_delete",
        required=True,
        help="Mot clé à supprimer (lignes contenant ce mot seront retirées)",
    )
    parser.add_argument(
        "--file_to_modify",
        default="dump.sql",
        help="Nom du fichier à modifier à l'intérieur du zip (chemin interne)",
    )

    args = parser.parse_args()

    process_zip(
        args.path_backup_zip,
        args.path_output_zip,
        args.word_to_delete,
        args.file_to_modify,
    )


if __name__ == "__main__":
    main()
