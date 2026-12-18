#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Ce que la configuration IA d'ici devient chez une autre installation.

Le module FABRIQUE : la charge des serveurs connus et les blocs shell qui
l'écrivent chez la cible. Il n'exécute rien — c'est le menu qui lance, par
l'exécuteur de `erplibre_target_menu.py`, ici par `bash` ou là-bas par ssh.

Le chemin de la cible passe par `erplibre_target.chemin_shell`, le même que
la pose : un tilde cité désignerait un répertoire NOMMÉ « ~ », et
l'écriture atterrirait hors de l'arbre visé.
"""

from __future__ import annotations

import shlex

from script.todo.erplibre_target import chemin_shell


def payload_serveurs(serveurs) -> list:
    """Les serveurs à écrire chez la cible, sous la forme que `servers` lit.

    La poignée n'y est pas : elle se rattribue au chargement, et un rang figé
    survivrait à la suppression d'un voisin.
    """
    return [
        {
            "label": s.label,
            "host": s.host,
            "port": s.port,
            "software": s.software,
            "model": s.model,
            "hosting": s.hosting,
            "secret_ref": s.secret_ref,
        }
        for s in serveurs
    ]


def bloc_ecrire_config(path, keys) -> str:
    """Le shell qui écrit une section de configuration chez la cible.

    La charge arrive par l'ENTRÉE STANDARD et jamais par la ligne de
    commande : elle porte des adresses, et une ligne de commande se lit dans
    un journal comme dans la table des processus de la machine.

    L'écriture passe par `set_config_value`, et par lui seul : il vise le
    seul des trois fichiers fusionnés qui soit gitignored, il crée son
    répertoire en 0700 et son fichier en 0600, et il écrit atomiquement. Un
    `>` de shell ferait les trois autrement, et le mauvais des trois fichiers
    est celui que le dépôt suit.

    La section est REMPLACÉE et non étendue : la fusion des listes concatène,
    et deux poses successives numéroteraient des doublons.
    """
    programme = (
        "import json,sys;"
        "from script.config.config_file import ConfigFile;"
        f"ConfigFile().set_config_value({list(keys)!r},"
        "json.load(sys.stdin))"
    )
    return (
        f"cd {chemin_shell(path)} && "
        f".venv.erplibre/bin/python -c {shlex.quote(programme)}"
    )


def bloc_commandes_claude(path, gabarits) -> str:
    """Le shell qui pose les commandes Claude Code depuis le clone de la CIBLE.

    Rien de `~/.claude` d'ici ne part : les gabarits viennent du dépôt que la
    cible vient de recevoir, donc à la version qu'elle exécute, et sans le nom
    ni le courriel de l'opérateur d'ici, que les gabarits d'ici portent déjà
    substitués.

    `gabarits` est la table (nom, fichier) que le CLI porte déjà. Un nom qui
    ne serait pas un identifiant nu est ÉCARTÉ : la destination laisse le
    tilde hors des guillemets pour que le shell de là-bas le développe, et
    ce qui n'est pas cité doit alors être sûr par construction.
    """
    racine = chemin_shell(path)
    lignes = ["mkdir -p ~/.claude/commands"]
    for nom, fichier in gabarits:
        if not _nu(nom):
            continue
        source = shlex.quote(f"conf/{fichier}")
        lignes.append(f"cp -f {racine}/{source} ~/.claude/commands/{nom}.md")
    # « && » et non « ; » : chaîné par point-virgule, le bloc rend le code du
    # DERNIER `cp` seul, et un échec au milieu se rapporterait comme un succès.
    return " && ".join(lignes)


def _nu(nom) -> bool:
    """Vrai quand ce nom ne porte que des lettres, des chiffres et des
    soulignés, et peut donc entrer non cité dans un chemin."""
    return bool(nom) and all(c.isalnum() or c == "_" for c in str(nom))
