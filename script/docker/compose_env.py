#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Écrire le fichier .env d'un compose ERP depuis son modèle.

    python3 script/docker/compose_env.py docker/tryton.env.example
    python3 script/docker/compose_env.py docker/erpnext.env.example

Le fichier écrit porte le nom du modèle sans « .example », en mode 0600 ;
git l'ignore. Chaque ligne « NOM_PASSWORD= » sans valeur y reçoit un secret
aléatoire de 32 caractères hexadécimaux, sûr dans une URI, un argument
shell et un JSON ; toute autre ligne passe telle quelle. Les noms générés
sont affichés, jamais les valeurs.

Un fichier déjà présent n'est jamais réécrit : la base d'un volume déjà
initialisé garde les mots de passe de sa création, et un nouveau tirage ne
la laisserait plus ouvrir.

Codes de sortie : 0 écrit, 1 refus, 2 modèle illisible.
"""

import argparse
import os
import re
import secrets
import sys

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

SUFFIX = ".example"
SECRET_BYTES = 16
_EMPTY_PASSWORD = re.compile(r"^([A-Z][A-Z0-9_]*_PASSWORD)=[ \t]*$")


def t(key):
    """Traduction si l'outillage TODO est là ; la clé sinon."""
    try:
        from script.todo.todo_i18n import t as _t
    except Exception:
        return key
    return _t(key)


def fill(text, token=None):
    """(texte, noms) : `text` où chaque « NOM_PASSWORD= » vide reçoit
    `token()`, et les noms remplis dans l'ordre du modèle.

    Les fins de ligne sont gardées telles quelles ; `token` vaut
    secrets.token_hex(16) par défaut, les tests le remplacent.
    """
    token = token or (lambda: secrets.token_hex(SECRET_BYTES))
    out, names = [], []
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        m = _EMPTY_PASSWORD.match(body)
        if m:
            names.append(m.group(1))
            line = f"{m.group(1)}={token()}" + line[len(body) :]
        out.append(line)
    return "".join(out), names


def output_path(example):
    """Le chemin écrit pour le modèle `example`, ou None s'il ne finit pas
    par « .example »."""
    if not example.endswith(SUFFIX) or len(example) == len(SUFFIX):
        return None
    return example[: -len(SUFFIX)]


def write_private(path, text):
    """Crée `path` en 0600 avec `text` ; lève FileExistsError s'il existe.

    O_EXCL ferme la course entre le test d'existence et l'écriture, et le
    mode est posé à la création : le secret n'est jamais lisible d'autrui,
    même un instant.
    """
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def main(argv=None):
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
    )
    parser.add_argument("example", help="docker/<erp>.env.example")
    parser.add_argument(
        "--output",
        help="File to write (default: the example without .example)",
    )
    args = parser.parse_args(argv)

    target = args.output or output_path(args.example)
    if not target:
        print(t("%s does not end with .example.") % args.example)
        return 1
    if os.path.abspath(target) == os.path.abspath(args.example):
        print(t("The output cannot be the template itself."))
        return 1
    try:
        with open(args.example, encoding="utf-8", newline="") as f:
            template = f.read()
    except OSError as e:
        print(t("Cannot read %s: %s") % (args.example, e))
        return 2
    if os.path.lexists(target):
        print(t("%s exists: nothing written.") % target)
        print(
            t(
                "Its passwords are those the volumes were created with;"
                " delete it only together with the volumes."
            )
        )
        return 1
    text, names = fill(template)
    try:
        write_private(target, text)
    except FileExistsError:
        print(t("%s exists: nothing written.") % target)
        return 1
    except OSError as e:
        print(t("Cannot write %s: %s") % (target, e))
        return 1
    print(t("Written %s (mode 0600).") % target)
    if names:
        print(t("Generated: %s") % ", ".join(names))
    return 0


if __name__ == "__main__":
    sys.exit(main())
