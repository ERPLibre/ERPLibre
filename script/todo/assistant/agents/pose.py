#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Poser et retirer les hooks de télémétrie, aux deux endroits possibles.

Claude Code lit ses réglages à deux endroits que ce dépôt peut écrire, et le
choix n'est pas indifférent :

| Endroit | Portée | Ce que ça coûte |
|---|---|---|
| `~/.claude/settings.json` | tous les dépôts de la machine | rien de suivi ne bouge |
| `.claude/settings.json` du dépôt | ce dépôt, tout clone | fichier SUIVI par git |

Le second n'est pas une idée neuve : ce dépôt y pose déjà un bloc `env`. Mais
il s'applique à quiconque travaille ici, alors que le premier ne mesure que la
machine de celui qui l'a posé. L'écran offre les deux et DIT lequel est actif —
sans quoi un utilisateur qui pose le global et voit ses appels manquer ne
saurait pas que le dépôt en avait un autre.

**Le bloc est FUSIONNÉ, jamais écrasé.** Un fichier de réglages porte
volontiers d'autres hooks — un formateur, un garde-fou de projet — et les
remplacer par les nôtres retirerait silencieusement le travail de quelqu'un
d'autre. La pose n'ajoute que ses propres entrées, reconnaissables à leur
commande, et le retrait n'enlève que celles-là.

**La commande laisse passer quand son script manque.** Un hook qui sort en 2
fait refuser l'appel d'outil (`PreToolUse`) ou la requête
(`UserPromptSubmit`), et `python3` sort justement en 2 sur un script
introuvable : un checkout déplacé, effacé, ou ramené sur une révision qui ne
porte pas encore le hook bloquerait alors toutes les sessions qui lisent ce
fichier de réglages. La commande teste donc l'existence du script avant de le
lancer et finit toujours par `exit 0`, et ses chemins sont cités pour le
shell, si bien qu'une espace dans un chemin ne la casse pas non plus.

**L'écriture est atomique.** Un fichier de réglages à moitié écrit empêche
Claude Code de démarrer, donc le nouveau contenu passe par un temporaire du
même répertoire puis un `os.replace`, qui ne laisse jamais de fichier
tronqué.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import tempfile

from script.todo.assistant.agents import journal
from script.todo.todo_i18n import t

# Les deux endroits, et la clé qui les nomme dans le menu.
GLOBAL = "global"
DEPOT = "depot"

CHEMINS = {
    GLOBAL: "~/.claude/settings.json",
    DEPOT: ".claude/settings.json",
}

# Ce qui reconnaît NOS entrées parmi celles d'un autre. Le chemin du script
# suffit et ne dépend pas du répertoire d'où le menu a été lancé.
SIGNATURE = "assistant/agents/hooks/evenement.py"

# Le hook vu depuis la racine du dépôt. Le répertoire courant d'un hook est
# celui de la session, qui n'est pas toujours la racine : la commande du dépôt
# le préfixe donc de $CLAUDE_PROJECT_DIR, que Claude Code pose pour chaque
# hook. Il est entre guillemets DOUBLES, les seuls qui laissent le shell
# développer la variable tout en gardant une espace du chemin dans le mot.
RELATIF = "script/todo/assistant/agents/hooks/evenement.py"
PROJET = f'"$CLAUDE_PROJECT_DIR/{RELATIF}"'

# La fin de toute commande posée : le code de sortie du hook ne dépend ni de
# la présence du script ni de celle de l'interpréteur. C'est aussi ce qui
# distingue la forme sûre d'une forme antérieure à réécrire.
SORTIE_SURE = "; exit 0"

# Le délai laissé au hook, en secondes. Il écrit une ligne : au-delà d'une
# seconde, quelque chose est cassé et il vaut mieux que Claude Code passe
# outre que d'attendre.
DELAI = 5


def _script() -> str:
    """Le chemin absolu du hook, tel qu'il sera écrit dans les réglages."""
    return os.path.abspath(
        os.path.join(os.path.dirname(__file__), "hooks", "evenement.py")
    )


def commande(endroit=GLOBAL, *, python=None, script=None) -> str:
    """La ligne que Claude Code lancera, nommée selon l'endroit qui la porte.

    Dans `~/.claude/settings.json`, tout est ABSOLU. Ce fichier ne vaut que
    pour cette machine, et l'interpréteur nommé en entier ne dépend pas du
    PATH du shell qui a lancé la session — un « python3 » qui ne résout pas
    fait tomber la télémétrie en silence.

    Dans le `.claude/settings.json` du dépôt, RIEN ne l'est, et pour deux
    raisons qui vont dans le même sens. Ce fichier est suivi par git : un
    chemin absolu y inscrit le nom du compte qui a posé les hooks, ce que les
    conventions du dépôt interdisent partout hors de `private/`. Et il désigne
    un répertoire qu'aucun autre clone n'a, ce qui vide de son sens l'entrée
    « pour tout clone ». Le hook n'importe rien du dépôt et ne demande que la
    bibliothèque standard, donc `python3` suffit, et le script se nomme
    depuis « $CLAUDE_PROJECT_DIR », comme les autres hooks de ce fichier.

    Aux deux endroits, la ligne a la forme `[ -f S ] && PY S; exit 0` : le
    script ne se lance que s'il existe, et la sortie vaut zéro quoi qu'il
    arrive. Un `script` passé en argument est cité comme un chemin ; seul le
    chemin par défaut du dépôt garde ses guillemets doubles, qui laissent le
    shell développer `$CLAUDE_PROJECT_DIR`.
    """
    import sys

    if endroit == DEPOT:
        interprete = shlex.quote(python or "python3")
        cible = PROJET if script is None else shlex.quote(script)
    else:
        interprete = shlex.quote(python or sys.executable)
        cible = shlex.quote(script or _script())
    return f"[ -f {cible} ] && {interprete} {cible}{SORTIE_SURE}"


def forme_sure(ligne) -> bool:
    """Vrai si une commande posée laisse passer quand son script manque.

    Une entrée à nous qui ne l'est pas vient d'une pose antérieure : elle se
    réécrit en reposant les hooks au même endroit, puisque la fusion remplace
    nos entrées plutôt que de les doubler.
    """
    ligne = str(ligne or "").strip()
    return ligne.startswith("[ -f ") and ligne.endswith(SORTIE_SURE)


def bloc(endroit=GLOBAL, *, python=None, script=None) -> dict:
    """Le bloc `hooks` que la pose ajoute, un matcher par événement.

    `matcher` vaut « * » sur les événements d'outil : ce qui est compté, c'est
    l'appel de N'IMPORTE QUEL outil, et une liste d'outils à jour serait à
    refaire à chaque version de Claude Code.
    """
    ligne = commande(endroit, python=python, script=script)
    entree = {"hooks": [{"type": "command", "command": ligne, "timeout": DELAI}]}
    hooks = {}
    for evenement in journal.EVENEMENTS:
        forme = dict(entree)
        # Tout événement d'OUTIL porte un matcher : ce qui est compté est
        # l'appel de n'importe quel outil, échec compris.
        if "Tool" in evenement:
            forme = {"matcher": "*", **entree}
        hooks[evenement] = [forme]
    return hooks


def _charger(chemin) -> dict | None:
    """Les réglages d'un fichier, ou None quand il y a là quelque chose
    d'illisible.

    None et `{}` disent le contraire l'un de l'autre : le second est « il n'y
    a pas de fichier », le premier « il y en a un, et le décodage le
    refuse ». Les confondre fait écrire un fichier NEUF par-dessus des
    réglages existants — une virgule en trop suffit alors à effacer les hooks,
    les permissions et les variables de quelqu'un d'autre.
    """
    try:
        with open(chemin, encoding="utf-8") as fh:
            donnees = json.load(fh)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return donnees if isinstance(donnees, dict) else None


def _forme_attendue(reglages) -> bool:
    """Vrai si `hooks` est absent, ou un objet dont chaque valeur est une liste.

    C'est la forme que Claude Code lit. Une autre — un objet seul à la place
    de la liste d'un événement, une chaîne à la place de `hooks` — ferait
    lire à la fusion les CLÉS de l'objet comme des entrées, et réécrire le
    fichier avec l'entrée de l'utilisateur réduite à ces clés.
    """
    if not isinstance(reglages, dict):
        return False
    hooks = reglages.get("hooks")
    if hooks is None:
        return True
    if not isinstance(hooks, dict):
        return False
    return all(isinstance(v, list) for v in hooks.values())


def _ecrire(chemin, donnees) -> None:
    """Écriture atomique : un temporaire du même répertoire, puis `os.replace`.

    Un fichier de réglages à moitié écrit empêche Claude Code de démarrer.

    Le chemin est d'abord résolu. Un `settings.json` est volontiers un lien
    vers un dépôt de fichiers de configuration, et `os.replace` sur le LIEN le
    remplacerait par un fichier ordinaire : le fichier se détacherait de son
    dépôt sans que rien ne le dise.
    """
    chemin = os.path.realpath(chemin)
    dossier = os.path.dirname(chemin) or "."
    os.makedirs(dossier, exist_ok=True)
    fd, provisoire = tempfile.mkstemp(dir=dossier, suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(donnees, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(provisoire, chemin)
    except Exception:
        try:
            os.unlink(provisoire)
        except OSError:
            pass
        raise


def _est_le_notre(entree) -> bool:
    """Vrai si cette entrée de hook est celle que ce dépôt pose.

    Une entrée dont `hooks` n'est pas une liste n'est pas la nôtre : elle
    vient d'un autre, et la lire comme une liste lèverait.
    """
    if not isinstance(entree, dict) or not isinstance(entree.get("hooks"), list):
        return False
    for hook in entree["hooks"]:
        if isinstance(hook, dict) and SIGNATURE in str(hook.get("command") or ""):
            return True
    return False


def fusionner(reglages, nouveau) -> dict:
    """Ajouter nos entrées SANS toucher à celles des autres. Fonction pure.

    Une entrée à nous déjà présente est remplacée — le chemin de
    l'interpréteur change quand l'environnement virtuel est refait — et tout
    le reste est laissé exactement où il est.
    """
    fusion = dict(reglages)
    hooks = dict(fusion.get("hooks") or {})
    for evenement, entrees in nouveau.items():
        gardees = [e for e in (hooks.get(evenement) or []) if not _est_le_notre(e)]
        hooks[evenement] = gardees + list(entrees)
    fusion["hooks"] = hooks
    return fusion


def retirer_de(reglages) -> dict:
    """Enlever nos entrées et rien d'autre. Fonction pure.

    Un événement qui n'a plus que les nôtres perd sa clé, et un fichier qui
    n'a plus aucun hook perd la clé `hooks` : laisser des coquilles vides
    ferait croire à une pose partielle.
    """
    fusion = dict(reglages)
    hooks = {}
    for evenement, entrees in (fusion.get("hooks") or {}).items():
        gardees = [e for e in (entrees or []) if not _est_le_notre(e)]
        if gardees:
            hooks[evenement] = gardees
    if hooks:
        fusion["hooks"] = hooks
    else:
        fusion.pop("hooks", None)
    return fusion


def actifs(reglages) -> tuple[str, ...]:
    """Les événements où NOS hooks sont posés, dans l'ordre du journal."""
    hooks = reglages.get("hooks") or {}
    return tuple(
        evenement
        for evenement in journal.EVENEMENTS
        if any(_est_le_notre(e) for e in (hooks.get(evenement) or []))
    )


def a_reecrire(reglages) -> tuple[str, ...]:
    """Les événements où l'une de NOS entrées n'a pas la forme sûre."""
    hooks = reglages.get("hooks") if isinstance(reglages, dict) else None
    if not isinstance(hooks, dict):
        return ()
    trouves = []
    for evenement in journal.EVENEMENTS:
        entrees = hooks.get(evenement)
        if not isinstance(entrees, list):
            continue
        for entree in entrees:
            if not _est_le_notre(entree):
                continue
            if any(
                SIGNATURE in str(h.get("command") or "")
                and not forme_sure(h.get("command"))
                for h in entree.get("hooks") or ()
                if isinstance(h, dict)
            ):
                trouves.append(evenement)
                break
    return tuple(trouves)


def chemin_de(endroit, *, racine_depot=None) -> str:
    """Le fichier de réglages d'un endroit, chemin absolu."""
    brut = CHEMINS[endroit]
    if endroit == DEPOT:
        base = racine_depot or os.getcwd()
        return os.path.join(base, brut)
    return os.path.expanduser(brut)


def etat(*, racine_depot=None, charger=None) -> dict:
    """{endroit: (chemin, événements actifs)} — ce que l'écran affiche.

    Les deux endroits sont TOUJOURS rendus, même absents : c'est ce qui permet
    de dire « posé ici, pas là » plutôt que de taire celui qui manque. Les
    événements valent None quand le fichier est là sans être relisible, ce qui
    n'est pas « aucun hook posé » : on ne sait pas. Un bloc `hooks` d'une
    forme que Claude Code ne lit pas vaut de même None.
    """
    charger = charger or _charger
    rapport = {}
    for endroit in (GLOBAL, DEPOT):
        chemin = chemin_de(endroit, racine_depot=racine_depot)
        reglages = charger(chemin)
        rapport[endroit] = (
            chemin,
            actifs(reglages) if _forme_attendue(reglages) else None,
        )
    return rapport


def anciennes_formes(*, racine_depot=None, charger=None) -> dict:
    """{endroit: événements à réécrire}, pour les endroits qui en ont.

    Un fichier illisible n'apparaît pas : `etat` le signale déjà, et on ne
    sait rien de ses entrées.
    """
    charger = charger or _charger
    rapport = {}
    for endroit in (GLOBAL, DEPOT):
        reglages = charger(chemin_de(endroit, racine_depot=racine_depot))
        if not _forme_attendue(reglages):
            continue
        evenements = a_reecrire(reglages)
        if evenements:
            rapport[endroit] = evenements
    return rapport


def cibles(reglages) -> tuple[tuple[str, str], ...]:
    """Les couples (interpréteur, script) que nomment NOS entrées, sans doublon.

    Les mots sont lus comme le shell les lirait, guillemets retirés, sans
    rien développer : `$CLAUDE_PROJECT_DIR` reste écrit tel quel. Le script
    est le dernier mot qui porte la signature, le `;` qui le suit dans la
    forme sûre retiré ; l'interpréteur est le mot qui le précède. Une ligne
    que le shell ne saurait découper est ignorée.
    """
    hooks = reglages.get("hooks") if isinstance(reglages, dict) else None
    if not isinstance(hooks, dict):
        return ()
    trouves = []
    for entrees in hooks.values():
        for entree in entrees if isinstance(entrees, list) else ():
            if not _est_le_notre(entree):
                continue
            for hook in entree.get("hooks") or ():
                if not isinstance(hook, dict):
                    continue
                try:
                    mots = [
                        m.rstrip(";")
                        for m in shlex.split(str(hook.get("command") or ""))
                    ]
                except ValueError:
                    continue
                rangs = [i for i, mot in enumerate(mots) if SIGNATURE in mot]
                if not rangs or rangs[-1] == 0:
                    continue
                couple = (mots[rangs[-1] - 1], mots[rangs[-1]])
                if couple not in trouves:
                    trouves.append(couple)
    return tuple(trouves)


def _manque(chemin, racine_depot) -> bool:
    """Vrai si le fichier qu'une commande nomme est introuvable.

    `$CLAUDE_PROJECT_DIR` se lit comme la racine du dépôt, qui est le projet
    des sessions que mesure le fichier du dépôt, et un chemin relatif part de
    cette même racine. Un nom nu se cherche dans le PATH, comme le shell le
    ferait.
    """
    racine = racine_depot or os.getcwd()
    projet = "$CLAUDE_PROJECT_DIR"
    if chemin.startswith(projet):
        chemin = racine + chemin[len(projet) :]
    if os.sep not in chemin:
        return shutil.which(chemin) is None
    chemin = os.path.join(racine, os.path.expanduser(chemin))
    return not os.path.isfile(chemin)


def introuvables(*, racine_depot=None, charger=None) -> dict:
    """{endroit: chemins introuvables}, pour les endroits qui en ont.

    Sous la forme sûre, un interpréteur ou un script qui manque ne bloque
    rien et n'enregistre plus rien non plus : la télémétrie se tait sans
    qu'aucun écran le dise. Un fichier illisible n'apparaît pas, comme dans
    `anciennes_formes`.
    """
    charger = charger or _charger
    rapport = {}
    for endroit in (GLOBAL, DEPOT):
        reglages = charger(chemin_de(endroit, racine_depot=racine_depot))
        if not _forme_attendue(reglages):
            continue
        manquants = []
        for couple in cibles(reglages):
            for chemin in couple:
                if chemin not in manquants and _manque(chemin, racine_depot):
                    manquants.append(chemin)
        if manquants:
            rapport[endroit] = tuple(manquants)
    return rapport


def _relire(chemin, charger) -> dict:
    """Les réglages à modifier, ou une erreur qui refuse d'écrire à l'aveugle.

    C'est le seul endroit qui transforme « illisible » en refus. Écrire
    par-dessus un fichier qu'on n'a pas su relire remplacerait tout ce qu'il
    portait par nos seules entrées. Un bloc `hooks` d'une forme inattendue
    est refusé de même, par une OSError que l'écran de pose rapporte.
    """
    reglages = charger(chemin)
    if reglages is None:
        raise OSError(f"{t('Unreadable settings, nothing is written:')} {chemin}")
    if not _forme_attendue(reglages):
        raise OSError(
            f"{t('The hooks block has an unexpected shape, nothing is written:')}"
            f" {chemin}"
        )
    return reglages


def poser(endroit, *, racine_depot=None, charger=None, ecrire=None, **kw):
    """Poser nos hooks à un endroit. Rend le chemin écrit."""
    charger = charger or _charger
    ecrire = ecrire or _ecrire
    chemin = chemin_de(endroit, racine_depot=racine_depot)
    ecrire(chemin, fusionner(_relire(chemin, charger), bloc(endroit, **kw)))
    return chemin


def retirer(endroit, *, racine_depot=None, charger=None, ecrire=None):
    """Retirer nos hooks d'un endroit. Rend le chemin écrit."""
    charger = charger or _charger
    ecrire = ecrire or _ecrire
    chemin = chemin_de(endroit, racine_depot=racine_depot)
    ecrire(chemin, retirer_de(_relire(chemin, charger)))
    return chemin
