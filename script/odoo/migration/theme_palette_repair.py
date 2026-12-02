#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Reporter la palette du site d'Odoo 12-13 dans une base migrée en 14+.

Odoo 12 et 13 nomment les couleurs du thème alpha à epsilon, dans
`user_theme_color_palette` ; la 14 les numérote o-color-1 à 5, dans
`user_color_palette`. OpenUpgrade convertit les classes des blocs
(bg-alpha devient bg-o-color-1) sans convertir la palette : les mêmes
blocs prennent alors les couleurs par défaut d'Odoo, et l'en-tête comme
le pied de page perdent les leurs. Rien ne le signale, la page répond.

La palette est lue dans la base SOURCE, d'avant la 14 : ses fichiers
personnalisés y sont encore lus par Odoo. Elle est écrite par
`make_scss_customization`, l'API du choix de couleurs de l'éditeur, que
l'Odoo de la version de la base exécute — de la 14 à la 19, même URL et
même signature. L'écriture fusionne : la rejouer donne la même palette.

Codes de sortie : 0 rien à faire, 1 il y a à faire (ou c'est fait), 2 échec.
"""

import argparse
import os
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import report_migration as report  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

# La première version dont la palette ne lit plus alpha à epsilon.
FIRST_NUMBERED = 14


def repair(source, database, config_path="./config.conf", apply=False):
    """Écrire dans <database> la palette convertie de <source>."""
    version = report.database_version(database)
    if not version:
        print(f"❌ {t('Cannot read the Odoo version of')} '{database}'.")
        return 2
    if int(version.split(".")[0]) < FIRST_NUMBERED:
        return 0
    settings = report.read_settings(config_path)
    plan = report.theme_plan(report.read_palette(source, settings))
    if not plan:
        print(f"ℹ {t('No custom theme palette in')} '{source}'.")
        return 0
    for cle, valeur in plan.items():
        print(f"   {cle}: {valeur}")
    if not apply:
        print(
            f"ℹ {t('Dry-run. Add --apply to write the palette of')} '{database}'."
        )
        return 1
    resultat = report.apply_theme(database, version, plan, settings)
    if resultat is None:
        return 2
    print(f"✅ -> {t('Palette written to')} '{database}'.")
    return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "-s", "--source", required=True, help="database before Odoo 14"
    )
    parser.add_argument(
        "-d", "--database", required=True, help="migrated database"
    )
    parser.add_argument("-c", "--config", default="./config.conf")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    return repair(args.source, args.database, args.config, args.apply)


if __name__ == "__main__":
    sys.exit(main())
