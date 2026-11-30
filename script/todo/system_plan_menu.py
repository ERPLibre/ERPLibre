#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le protocole commun qui montre un plan du menu Système, le fait
confirmer, puis le lance.

Un plan a la forme de system_plan.resultat : {ok, reason, details, plan,
files, warnings, nix}. Ce module ne sait rien de ce que le plan change :
l'appelant lui passe les tables code -> clé de traduction de ses refus et de
ses mises en garde, les codes qui exigent une seconde confirmation, et ses
propres affichages et vérifications autour du protocole. numero() lit le
numéro d'un choix dans une liste, borné à cette liste.
"""

import collections
import hashlib
import shlex

from script.todo.system_menu import affichable, entier
from script.todo.todo_i18n import t

# Au-delà de ce nombre de lignes, un fichier du plan ne s'affiche que par son
# chemin, son nombre de lignes et son sha256 : une copie générée de plus
# de mille lignes repousserait les mises en garde hors de l'écran.
LIGNES_AFFICHEES = 40

# Ce qui valide le mot de passe de sudo avant un plan qui passe par sudo.
SUDO_V = ["sudo", "-v"]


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


def message(table, code, details, champs=None):
    """La phrase traduite de `code` dans `table`, ses champs {…} remplis par
    champs(details) (_champs par défaut) ; le code lui-même s'il n'est pas
    dans la table."""
    cle = table.get(code)
    if cle is None:
        return affichable(code) or "?"
    return t(cle).format_map((champs or _champs)(details))


def oui(todo, invite, abandon=False):
    """Vrai sur un oui à la question `invite`, lu par `todo._is_yes` ; non
    par défaut. `abandon` sur EOF ou Ctrl-C, faux sauf demande : l'appelant
    qui enchaîne d'autres questions passe None pour distinguer
    l'interruption d'un non, et revenir au sous-menu. La confirmation de
    tout le menu Système."""
    try:
        return todo._is_yes(input(invite))
    except (EOFError, KeyboardInterrupt):
        print()
        return abandon


def numero(todo, invite, maximum, defaut=None):
    """Le numéro tapé à la question `invite`, un entier de 1 à `maximum` ;
    `defaut` sur Entrée. None sur EOF ou Ctrl-C, et sur 0, qui vaut retour
    comme dans les menus, sans message. None aussi pour toute autre
    saisie, après « Not a valid choice: » suivi de la saisie rendue
    affichable. `todo` n'est pas lu : la signature est celle de oui()."""
    try:
        reponse = input(invite).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    if not reponse:
        return defaut
    valeur = entier(reponse)
    if valeur == 0:
        return None
    if valeur is None or not 1 <= valeur <= maximum:
        print(f"  ⚠ {t('Not a valid choice:')} {affichable(reponse)}")
        return None
    return valeur


def afficher_nix(extrait):
    """L'extrait NixOS `extrait`, précédé de la phrase qui dit où le
    copier."""
    print(
        f"  {t('NixOS is configured declaratively: add this to /etc/nixos/configuration.nix, then rebuild.')}"
    )
    for ligne in extrait.splitlines():
        print(f"    {ligne}")


def _contenu(contenu):
    """Les lignes du contenu d'un fichier, préfixées pour l'affichage."""
    return [f"    │ {ligne}" for ligne in contenu.splitlines() or [""]]


def _oui_ou_voir(todo, invite, montrer, rappel):
    """La réponse à `invite` : vrai sur un oui, faux sinon, et sur EOF ou
    Ctrl-C. « v » appelle montrer(), s'il est donné, puis la question
    revient ; sans lui, « v » est un non. `rappel`, s'il n'est pas vide,
    s'affiche juste avant chaque question."""
    while True:
        if rappel:
            print(rappel)
        try:
            reponse = input(invite)
        except (EOFError, KeyboardInterrupt):
            print()
            return False
        if montrer is None or reponse.strip().lower() != "v":
            return todo._is_yes(reponse)
        montrer()


def _sudo_v(todo):
    """Lance `sudo -v` par exec_command_live, sans délai : sudo y demande
    son mot de passe. Vrai s'il réussit ; faux sur un refus ou Ctrl-C."""
    try:
        return not todo.execute.exec_command_live(
            shlex.join(SUDO_V), source_erplibre=False
        )
    except KeyboardInterrupt:
        print()
        return False


def appliquer(
    todo,
    res,
    raisons,
    alertes,
    deux_fois=frozenset(),
    avant_execution=None,
    afficher_details=None,
    champs=None,
    apres_echec=None,
):
    """Montre puis lance le plan `res` ; rend vrai si toutes ses commandes
    ont réussi.

    Un refus affiche sa raison (table `raisons`) et rend faux sans rien
    demander. Sinon chaque mise en garde s'affiche (table `alertes`, ses
    champs pris dans l'alerte puis dans details), puis
    afficher_details(res) s'il est donné ; un extrait NixOS s'affiche à
    la place des commandes, et rien ne se lance. Puis le contenu de chaque
    fichier de `files`, chaque commande, et une question au non par
    défaut. Un fichier de plus de LIGNES_AFFICHEES lignes ne s'affiche que
    par son chemin, son nombre de lignes et son sha256, comme le programme
    que root lit sur stdin : la question accepte alors « v », qui affiche
    ces fichiers en entier et la repose, et les mises en garde sont
    répétées en une ligne juste avant elle. Une mise en garde dont le code
    est dans `deux_fois` est répétée, suivie d'une seconde question.
    `champs(details)`, s'il est donné, rend les valeurs des champs {…} des
    phrases à la place de _champs.

    Un plan dont une commande commence par sudo affiche « sudo -v » en tête
    de ses commandes et le lance juste après le ou les oui : le mot de
    passe se tape avant la dernière vérification, et non entre elle et la
    commande qu'elle protège. Un refus ou Ctrl-C à sudo -v annule tout.

    Après le ou les oui et sudo -v, `avant_execution()` (s'il est donné)
    est la dernière vérification : faux annule tout. Ensuite seulement les
    fichiers temporaires de `files` sont écrits, puis les commandes
    lancées une à une par exec_command_live, arrêtées à la première qui
    rend un statut non nul ou que Ctrl-C interrompt. Cette commande
    arrêtée, apres_echec(i) (s'il est donné) reçoit son indice dans le
    plan, après la liste de celles qui ne sont pas lancées."""
    details = res["details"]
    if not res["ok"]:
        print(f"  ⚠ {message(raisons, res['reason'], details, champs)}")
        return False
    graves = []
    phrases = []
    for alerte in res["warnings"]:
        phrase = message(alertes, alerte["code"], {**details, **alerte}, champs)
        print(f"  ⚠ {phrase}")
        phrases.append(phrase)
        if alerte["code"] in deux_fois:
            graves.append(phrase)
    if afficher_details is not None:
        afficher_details(res)
    if res["nix"]:
        afficher_nix(res["nix"])
        return False
    if not res["plan"]:
        print(f"  {t('Nothing to do.')}")
        return False
    resumes = {}
    for chemin, contenu in res["files"].items():
        lignes = contenu.splitlines()
        if len(lignes) <= LIGNES_AFFICHEES:
            print(f"  {t('Content to write to')} {chemin} :")
            print("\n".join(_contenu(contenu)))
            continue
        resumes[chemin] = contenu
        print(
            "  "
            + t("File to write: {path}, {n} lines, sha256 {sha}").format(
                path=chemin,
                n=len(lignes),
                sha=hashlib.sha256(contenu.encode("utf-8")).hexdigest(),
            )
        )
    sudo = any(cmd[:1] == ["sudo"] for cmd in res["plan"])
    if sudo:
        print(f"  {t('Will execute:')} {shlex.join(SUDO_V)}")
    for cmd in res["plan"]:
        print(f"  {t('Will execute:')} {shlex.join(cmd)}")
    if resumes and sudo:
        invite = t(
            "Run these commands? sudo asks its password in the terminal. v shows the summarized files. (y/N/v): "
        )
    elif resumes:
        invite = t("Run these commands? v shows the summarized files. (y/N/v): ")
    elif sudo:
        invite = t(
            "Run these commands? sudo asks its password in the terminal. (y/N): "
        )
    else:
        invite = t("Run these commands? (y/N): ")

    def montrer():
        for chemin, contenu in resumes.items():
            print(f"  {t('Content to write to')} {chemin} :")
            print("\n".join(_contenu(contenu)))

    rappel = f"  ⚠ {' · '.join(phrases)}" if resumes and phrases else ""
    if not _oui_ou_voir(todo, invite, montrer if resumes else None, rappel):
        print(f"  {t('Nothing changed.')}")
        return False
    for phrase in graves:
        print(f"  ⚠ {phrase}")
        if not oui(todo, t("Confirm a second time, knowing this risk? (y/N): ")):
            print(f"  {t('Nothing changed.')}")
            return False
    if sudo and not _sudo_v(todo):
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
            if apres_echec is not None:
                apres_echec(i)
            return False
    print(f"  ✓ {t('Done.')}")
    return True
