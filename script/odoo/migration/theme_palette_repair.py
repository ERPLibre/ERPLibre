#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Reporter la palette et les réglages du thème de la source dans une base
migrée en 14+.

Odoo 12 et 13 nomment les couleurs du thème alpha à epsilon, dans
`user_theme_color_palette` ; la 14 les numérote o-color-1 à 5, dans
`user_color_palette`. OpenUpgrade convertit les classes des blocs
(bg-alpha devient bg-o-color-1) sans convertir la palette : les mêmes
blocs prennent alors les couleurs par défaut d'Odoo, et l'en-tête comme
le pied de page perdent les leurs. Rien ne le signale, la page répond.

Depuis une source 14 et plus, la palette numérotée passe telle quelle, avec
les réglages du thème (`user_values` : taille du logo, gabarits d'en-tête
et de pied de page) — un gabarit d'en-tête retiré en 17 prend son plus
proche équivalent. La 15 supprime les vues qui chargeaient ces fichiers en
14 : le correctif de palier 14 → 15 les dépose, et l'écriture leur crée la
règle ir.asset qui les charge de nouveau.

La palette est lue dans la base SOURCE, où ses fichiers personnalisés sont
encore lus par Odoo. Elle est écrite par `make_scss_customization`, l'API
du choix de couleurs de l'éditeur, que l'Odoo de la version de la base
exécute — de la 14 à la 19, même URL et même signature. L'écriture
fusionne : la rejouer donne la même palette. Après l'écriture, le bundle du
site est relu : « Palette écrite » n'est affiché que s'il déclare la copie
et qu'elle porte chaque réglage.

Codes de sortie : 0 rien à faire, 1 il y a à faire (ou c'est fait), 2 échec
— y compris une palette écrite que le site ne charge pas.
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
# La première version dont les copies de fichiers passent par ir.asset.
FIRST_IR_ASSET = 15


def repair(source, database, config_path="./config.conf", apply=False):
    """Écrire dans <database> la palette et les réglages convertis de
    <source>, et raccrocher les copies de fichiers que la version ne
    charge plus."""
    version = report.database_version(database)
    if not version:
        print(f"❌ {t('Cannot read the Odoo version of')} '{database}'.")
        return 2
    majeure = int(version.split(".")[0])
    if majeure < FIRST_NUMBERED:
        return 0
    settings = report.read_settings(config_path)
    theme = report.source_theme(
        source, settings, report.database_version(source), version
    )
    plan, valeurs = theme["plan"], theme["values_plan"]
    en_attente = majeure >= FIRST_IR_ASSET and report.theme_pending(database)
    if not plan and not valeurs and not en_attente:
        print(f"ℹ {t('No custom theme palette in')} '{source}'.")
        return 0
    for cle, valeur in {**valeurs, **plan}.items():
        print(f"   {cle}: {valeur}")
    if not apply:
        print(
            f"ℹ {t('Dry-run. Add --apply to write the palette of')} '{database}'."
        )
        return 1
    resultat = report.apply_theme(
        database, version, plan, settings, values=valeurs
    )
    if resultat is None:
        return 2
    if report.report_theme_result(database, resultat):
        return 2
    return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "-s", "--source", required=True, help="database before the migration"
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
