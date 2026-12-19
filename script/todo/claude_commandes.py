#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les commandes `/…` de Claude Code qu'ERPLibre déploie, et l'état de
chaque copie déployée face à son gabarit de `conf/`.

Le module ne dépend que de la bibliothèque standard et de `todo_i18n` : le
menu du TODO et le healthcheck en ligne de commande le partagent sans que
l'un importe l'autre. Rien n'y écrit.
"""

import difflib
import os

from script.todo.todo_i18n import t

# {commande: gabarit dans conf/}. La liste et l'écran de contexte du TODO en
# dérivent l'état de chaque copie ; le menu nomme les siens en littéraux, que
# les tests relient à `conf/`.
GABARITS = {
    "commit": "template_claude_commands_commit.md",
    "git_prepare_merge": "template_claude_commands_git_prepare_merge.md",
    "todo_add_command": "template_claude_commands_todo_add_command.md",
    "todo_generate_code": "template_claude_commands_todo_generate_code.md",
    "todo_plan_max": "template_claude_commands_todo_plan_max.md",
}


def lignes_stables(chemin):
    """Les lignes d'un fichier, hors celles qui portent l'identité git.

    Le déploiement de /commit y substitue le nom et le courriel : les
    comparer déclarerait périmée toute copie personnalisée.
    """
    with open(chemin, encoding="utf-8", errors="replace") as fh:
        return [x for x in fh if "user.name=" not in x]


def diff(deploye, gabarit):
    """Le diff unifié de la copie déployée vers le gabarit.

    Rend une liste de lignes, vide quand les deux concordent hors identité
    git. Les lignes « + » sont ce qu'un redéploiement apporte, les lignes
    « - » ce qu'il retire.
    """
    return list(
        difflib.unified_diff(
            lignes_stables(deploye),
            lignes_stables(gabarit),
            fromfile=t("installed copy"),
            tofile=t("template"),
        )
    )


def etat(deploye, gabarit):
    """La copie déployée d'une commande suit-elle encore le gabarit ?

    Rend un libellé traduit : « up to date », « missing », « redeploy
    needed », ou « not in the repository » quand le gabarit manque. La
    comparaison ignore les lignes d'identité git (voir `lignes_stables`).
    """
    if not os.path.isfile(gabarit):
        return t("not in the repository")
    if not os.path.isfile(deploye):
        return t("missing")
    try:
        if not diff(deploye, gabarit):
            return t("up to date")
    except OSError:
        return t("missing")
    return t("redeploy needed")
