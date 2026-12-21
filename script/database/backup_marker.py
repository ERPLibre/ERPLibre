#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Ce qu'une migration dit de son zip final, porté DANS le zip.

Le membre `erplibre_migration.json` s'ajoute à la sauvegarde d'Odoo en mode
« a » : quelques octets, sans recopier le filestore, et il voyage avec le
zip jusqu'à la machine qui le restaure. La restauration d'Odoo n'extrait
que dump.sql et le filestore, et l'ignore.

Il dit si la base est la production migrée — `{"production": true}` — et
rien qui la nomme. Une copie de production restaurée « copie » reçoit un
nouveau database.uuid et un nouveau database.secret : les sessions et les
liens signés déjà envoyés cessent de valider. Les lecteurs proposent donc
« déplacée » pour un zip marqué production.

Python 3.7 au moins, bibliothèque standard seulement : odoo_bin.sh le lance
sous le venv de la version active.

    backup_marker.py --warn-load db load [-f] [--move] [BASE] (ZIP | --image NOM)

avertit, sur la sortie d'erreur, qu'un zip marqué production va être
restauré en copie ; sort toujours en 0.
"""
import json
import os
import sys
import zipfile

MEMBER = "erplibre_migration.json"


def mark(zip_path, info):
    """Ajoute `info` au zip, sauf si le membre y est déjà. Rend True s'il
    a été écrit.

    Lève ValueError sur un fichier qui n'est pas un zip : le mode « a » de
    zipfile y accrocherait un nouveau zip au lieu d'échouer.
    """
    if not zipfile.is_zipfile(zip_path):
        raise ValueError("not a zip: {}".format(zip_path))
    with zipfile.ZipFile(zip_path, "a") as archive:
        if MEMBER in archive.namelist():
            return False
        archive.writestr(MEMBER, json.dumps(info, sort_keys=True))
    return True


def read(zip_path):
    """Le marqueur du zip, ou {} : membre absent, zip illisible ou JSON
    invalide ne font jamais échouer une restauration."""
    try:
        with zipfile.ZipFile(zip_path) as archive:
            if MEMBER not in archive.namelist():
                return {}
            donnees = json.loads(archive.read(MEMBER).decode("utf-8"))
    except (OSError, ValueError, zipfile.BadZipFile, KeyError):
        return {}
    return donnees if isinstance(donnees, dict) else {}


def is_production(zip_path):
    return read(zip_path).get("production") is True


def image_path(value):
    """Le zip d'un --image, comme erplibre_odoo_cli_base et
    odoo_db_legacy le résolvent : « .zip » ajouté, un nom nu dans
    ./image_db/."""
    if not value.endswith(".zip"):
        value += ".zip"
    if "/" in value:
        return value
    return os.path.join(".", "image_db", value)


def load_zip(args):
    """Le zip que charge `db load <args>`, et si --move est demandé.

    `args` commence après « load ». --image NOM ou --image=NOM l'emporte ;
    sinon le dernier argument positionnel qui finit par .zip. None quand
    rien ne désigne un zip.
    """
    move = "--move" in args
    zip_path = None
    positionnels = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--image" and i + 1 < len(args):
            zip_path = image_path(args[i + 1])
            i += 2
            continue
        if arg.startswith("--image="):
            zip_path = image_path(arg[len("--image="):])
        elif not arg.startswith("-"):
            positionnels.append(arg)
        i += 1
    if zip_path is None:
        zips = [p for p in positionnels if p.endswith(".zip")]
        zip_path = zips[-1] if zips else None
    return zip_path, move


def warn_load(argv):
    """L'avertissement de `db load` devant un zip de production, ou ""."""
    if len(argv) < 2 or argv[0] != "db" or argv[1] != "load":
        return ""
    zip_path, move = load_zip(argv[2:])
    if move or not zip_path or not os.path.isfile(zip_path):
        return ""
    if not is_production(zip_path):
        return ""
    return (
        "⚠ {}: the production database of a migration, restored here as a"
        " copy. A copy gets a new database.uuid and database.secret: sessions"
        " and signed links already sent stop working. To put it in"
        " production, restore it with: ./odoo_bin.sh db load --move ..."
    ).format(zip_path)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--warn-load"]:
        message = warn_load(argv[1:])
        if message:
            print(message, file=sys.stderr)
        return 0
    print(__doc__.strip().splitlines()[0], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
