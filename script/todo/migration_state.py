#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Où vit l'état d'une migration de base : progression et verrou.

Il appartient au CHECKOUT, pas au venv : un checkout de travail lie
souvent le `.venv.erplibre` du checkout principal, et deux migrations y
partageraient leur progression. `private/migration/` est propre à chaque
checkout ; il porte des noms de bases clientes, d'où `private/` et son
exclusion du suivi git (private/.gitignore).

Les chemins sont relatifs à la racine du checkout, le répertoire courant de
tous les outils de migration.
"""

import os

STATE_DIR = os.path.join("private", "migration")
PROGRESSION = os.path.join(STATE_DIR, "odoo_database_migration_log.json")
LOCK = os.path.join(STATE_DIR, "odoo_database_migration.lock")
# L'emplacement d'avant, relu une fois par adopt_legacy.
LEGACY_PROGRESSION = os.path.join(
    ".venv.erplibre", "odoo_database_migration_log.json"
)


def adopt_legacy(racine="."):
    """Déplace la progression de l'ancien emplacement ; rend le nouveau
    chemin quand elle a été déplacée, sinon None.

    Rien ne bouge quand une progression existe déjà au nouvel emplacement,
    ni quand `.venv.erplibre` est un lien : l'ancien fichier est alors celui
    d'un AUTRE checkout, qui le reprendra lui-même. Une migration en cours
    garde ainsi sa reprise.
    """
    ancien = os.path.join(racine, LEGACY_PROGRESSION)
    neuf = os.path.join(racine, PROGRESSION)
    if os.path.exists(neuf) or not os.path.isfile(ancien):
        return None
    if os.path.islink(os.path.join(racine, ".venv.erplibre")):
        return None
    os.makedirs(os.path.dirname(neuf), exist_ok=True)
    os.replace(ancien, neuf)
    return neuf


def progression_path(racine="."):
    """Le fichier de progression du checkout, après adopt_legacy."""
    adopt_legacy(racine)
    return os.path.join(racine, PROGRESSION)
