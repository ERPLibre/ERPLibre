#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le protocole commun qui montre un plan du menu Système, le fait
confirmer, puis le lance.

Un plan a la forme de system_swap : {ok, reason, details, plan, files,
warnings, nix}. Ce module ne sait rien de ce que le plan change : l'appelant
lui passe les tables code -> clé de traduction de ses refus et de ses mises
en garde, les codes qui exigent une seconde confirmation, et une
vérification de dernière minute.
"""

import collections
import shlex

from script.todo.system_menu import affichable
from script.todo.todo_i18n import t


def _champs(details):
    """details -> valeurs prêtes pour format_map : chaque valeur rendue
    affichable telle quelle (un nombre reste un nombre, sans conversion en
    taille), une liste jointe par des virgules, « ? » pour ce qui manque."""
    valeurs = collections.defaultdict(lambda: "?")
    for cle, v in details.items():
        if v is None:
            continue
        if isinstance(v, (list, tuple, set)):
            valeurs[cle] = ", ".join(affichable(x) for x in v)
        else:
            valeurs[cle] = affichable(v)
    return valeurs


def message(table, code, details):
    """La phrase traduite de `code` dans `table`, ses champs {…} remplis par
    `details` ; le code lui-même s'il n'est pas dans la table."""
    cle = table.get(code)
    if cle is None:
        return affichable(code) or "?"
    return t(cle).format_map(_champs(details))


def oui(todo, invite):
    """Vrai sur un oui à la question `invite`, lu par `todo._is_yes` ; non
    par défaut, et non sur EOF ou Ctrl-C. La confirmation de tout le menu
    Système."""
    try:
        return todo._is_yes(input(invite))
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def appliquer(
    todo,
    res,
    raisons,
    alertes,
    deux_fois=frozenset(),
    avant_execution=None,
):
    """Montre puis lance le plan `res` ; rend vrai si toutes ses commandes
    ont réussi.

    Un refus affiche sa raison (table `raisons`) et rend faux sans rien
    demander. Sinon chaque mise en garde s'affiche (table `alertes`, ses
    champs pris dans l'alerte puis dans details) ; un extrait NixOS
    s'affiche à la place des commandes, et rien ne se lance. Puis le
    contenu de chaque fichier de `files`, chaque commande, et une question
    au non par défaut. Une mise en garde dont le code est dans `deux_fois`
    est répétée, suivie d'une seconde question.

    Après le ou les oui, `avant_execution()` (s'il est donné) est la
    dernière vérification : faux annule tout. Ensuite seulement les
    fichiers temporaires de `files` sont écrits, puis les commandes
    lancées une à une par exec_command_live, arrêtées à la première qui
    rend un statut non nul ou que Ctrl-C interrompt."""
    details = res["details"]
    if not res["ok"]:
        print(f"  ⚠ {message(raisons, res['reason'], details)}")
        return False
    graves = []
    for alerte in res["warnings"]:
        phrase = message(alertes, alerte["code"], {**details, **alerte})
        print(f"  ⚠ {phrase}")
        if alerte["code"] in deux_fois:
            graves.append(phrase)
    if res["nix"]:
        print(
            f"  {t('NixOS is configured declaratively: add this to /etc/nixos/configuration.nix, then rebuild.')}"
        )
        for ligne in res["nix"].splitlines():
            print(f"    {ligne}")
        return False
    if not res["plan"]:
        print(f"  {t('Nothing to do.')}")
        return False
    for chemin, contenu in res["files"].items():
        print(f"  {t('Content to write to')} {chemin} :")
        for ligne in contenu.splitlines() or [""]:
            print(f"    │ {ligne}")
    for cmd in res["plan"]:
        print(f"  {t('Will execute:')} {shlex.join(cmd)}")
    if any(cmd[:1] == ["sudo"] for cmd in res["plan"]):
        invite = t(
            "Run these commands? sudo asks its password in the terminal. (y/N): "
        )
    else:
        invite = t("Run these commands? (y/N): ")
    if not oui(todo, invite):
        print(f"  {t('Nothing changed.')}")
        return False
    for phrase in graves:
        print(f"  ⚠ {phrase}")
        if not oui(
            todo, t("Confirm a second time, knowing this risk? (y/N): ")
        ):
            print(f"  {t('Nothing changed.')}")
            return False
    if avant_execution is not None and not avant_execution():
        return False
    for chemin, contenu in res["files"].items():
        with open(chemin, "w", encoding="utf-8") as fh:
            fh.write(contenu)
    for i, cmd in enumerate(res["plan"]):
        # Les commandes suivantes supposent celle-ci faite : un statut non
        # nul ou un Ctrl-C arrête le plan.
        try:
            statut = todo.execute.exec_command_live(
                shlex.join(cmd), source_erplibre=False
            )
            echec = t("Command failed:")
        except KeyboardInterrupt:
            statut = 1
            echec = t("Interrupted at:")
        if statut:
            print(f"\n  ⚠ {echec} {shlex.join(cmd)}")
            suite = res["plan"][i + 1 :]
            if suite:
                print(f"  {t('Not run:')}")
                for reste in suite:
                    print(f"    {shlex.join(reste)}")
            return False
    print(f"  ✓ {t('Done.')}")
    return True
