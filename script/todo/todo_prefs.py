#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Préférences persistantes du CLI TODO.

Réglages qui survivent d'une session à l'autre et qui appartiennent à
l'UTILISATEUR, pas au dépôt : ils vivent donc dans ~/.erplibre (comme la
télémétrie de navigation) et non dans un fichier versionné.

- get(key, default) / set(key, value) : accès unitaire.
- reset() : efface tout et revient aux défauts.

Tout est best-effort : une préférence illisible ou un disque plein ne doivent
JAMAIS empêcher le CLI de démarrer.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

# Clés connues et leur valeur par défaut. Une clé absente de ce dictionnaire
# reste lisible/écrivable, mais n'apparaît pas dans l'écran de configuration.
DEFAULTS = {
    # Interface du déploiement QEMU : "ask" pose la question à chaque fois,
    # "tui" ouvre le formulaire directement, "cli" garde les invites en ligne.
    "qemu_deploy_ui": "ask",
    # Affichage pendant le déploiement : "cli" (sortie texte, facile à copier
    # depuis le terminal) ou "tui" (blocs repliables + copie OSC 52).
    "qemu_deploy_progress": "cli",
    # Affichage pendant l'installation d'Apertus : "cli" (sortie texte,
    # facile à copier) ou "tui" (une étape par bloc). "ask" demande.
    "apertus_progress": "ask",
    # Où l'installation d'Apertus fait écouter le moteur, proposé par défaut
    # à la question posée à chaque installation, qui retient la dernière
    # réponse : "loopback" (la machine seule) ou "network" (toutes les
    # interfaces).
    "apertus_listen": "loopback",
    # Interface de la conversation avec un modèle : "cli" garde les tours
    # en ligne, faciles à copier depuis le terminal ; "tui" ouvre un écran
    # où la réponse se peint à mesure et s'annule sans attendre sa fin.
    "chat_ui": "ask",
    # Interface de la migration Odoo : "ask" / "tui" / "cli".
    "migration_ui": "ask",
    # PostgreSQL de la migration : "system" (le serveur du système) ou "16"
    # (cluster de script/database/migration_cluster.py, pour une sauvegarde
    # produite par un PostgreSQL 16 ou plus ancien).
    "migration_postgresql": "system",
    # Lot de migrations (script/todo/migration_batch_tui.py) : True fait
    # migrer la première base du lot dans ce checkout, les autres dans des
    # checkouts de travail ; False donne un checkout de travail à chacune.
    "migration_batch_first_here": False,
    # Largeur du volet latéral de chaque écran du lot (+ / - / 0), en
    # colonnes : {"prepare": <n>, "dashboard": <n>}. Une entrée absente
    # garde la largeur par défaut de l'écran
    # (migration_batch_tui.PANE_DEFAULT).
    "migration_batch_pane_widths": {},
    # Multiplexeur des sessions de migration (script/todo/tmux_session.py) :
    # "byobu" (tmux habillé, F6 détache) ou "tmux". byobu absent → tmux.
    "migration_multiplexer": "byobu",
    # Checkouts de travail (script/git/worktree_checkout.py), un par
    # migration en parallèle : "common" les range sous worktree_root,
    # "beside" à côté du checkout principal, « <checkout>_<nom> ».
    "worktree_location": "common",
    "worktree_root": "~/erplibre_worktree",
    # D'où ils empruntent leurs objets git : "main" (le checkout principal)
    # ou "mirror" (le miroir dédié worktree_mirror, qu'on crée à part).
    "worktree_reference": "main",
    "worktree_mirror": "~/erplibre_worktree/.mirror",
    # Balayage de découverte des serveurs LLM : connexions en vol. Sert
    # seulement quand il est INFÉRIEUR au nombre de sondes, le balayage
    # plafonnant à celui-ci — un /24 sur douze ports en compte 3 048. Monter
    # raccourcit en groupant les vagues ; descendre allège la salve sur un
    # commutateur qui perd des paquets sous charge.
    "assistant_sweep_workers": 1024,
    # Délai d'une connexion du balayage, en secondes. Le SEUL réglage d'ici
    # qui fabrique des faux négatifs : sous charge, un hôte joignable en une
    # milliseconde se manque à 0,05 s. Le descendre annonce des réseaux vides
    # qui ne le sont pas.
    "assistant_sweep_timeout": 0.30,
    # Apparence de l'écran vivant de la conversation LLM (touche F2). Le
    # thème est un des thèmes livrés par Textual ; les deux couleurs sont un
    # rôle du thème (« $accent ») ou une couleur hexadécimale. Voir
    # `script.todo.assistant.perf_tui`, dont les résolveurs retombent sur un
    # défaut devant toute valeur qu'ils ne reconnaissent pas.
    "assistant_tui_theme": "textual-dark",
    "assistant_tui_question": "$accent",
    "assistant_tui_reponse": "",
    # Les jetons de réflexion d'un modèle qui raisonne : comptés et payés
    # dans les jetons de réponse, invisibles tant qu'on ne les demande pas.
    "assistant_tui_raisonnement": False,
    # Le tableau des durées au démarrage, et les colonnes qu'il porte.
    "assistant_tui_durees": True,
    "assistant_tui_horodatage": False,
    "assistant_tui_colonnes": [
        "rang",
        "duree",
        "invite",
        "reponse",
        "debit",
        "premier",
        "fin",
    ],
    # Cache courriel : mode par DÉFAUT. Un compte peut le surcharger via
    # sa clé `cache_mode` dans accounts.json ; `null` là-bas veut dire
    # « hérite d'ici ». Valeurs : clear | encrypted | ephemeral.
    "mail_cache_mode": "clear",
    # Rafraîchissement automatique des boîtes, en secondes, ACTIF seulement
    # tant que le TUI courriel est à l'écran. 0 désactive.
    "mail_refresh_sec": 300,
    # Délai d'une lecture IMAP, en secondes. Il ne borne pas la passe mais
    # CHAQUE lecture : un LIST lent sur une grande boîte le dépasse parfois
    # — vu chez un grand fournisseur — et la socket est alors marquée morte
    # par Python pour de bon. Le client rouvre désormais le lien, mais
    # monter ce délai évite la coupure plutôt que de la réparer.
    "mail_timeout_sec": 30,
    # Disposition des volets du client courriel (touche `v`). Voir
    # `script.todo.mail.tui.MAIL_LAYOUTS` pour les valeurs valides ;
    # `resolve_layout` y retombe sur "columns" si la valeur stockée n'en fait
    # plus partie.
    "mail_layout": "columns",
    # Tailles personnalisées des volets (`+`/`-`/`0`, et la souris de la
    # tâche suivante), UNE entrée PAR disposition : {"<layout>": {"folders":
    # <cellules>, "list_pane": <cellules>}}. Une disposition ou un volet
    # absent de ce dictionnaire veut dire « pas encore personnalisé » — la
    # feuille de style de la disposition décide seule. Voir
    # `script.todo.mail.tui.resolve_pane_sizes`, qui retombe sur {} pour
    # toute valeur absente ou corrompue.
    "mail_pane_sizes": {},
}


def _path() -> Path:
    base = Path(os.path.expanduser("~/.erplibre"))
    base.mkdir(parents=True, exist_ok=True)
    return base / "todo_prefs.json"


def load() -> dict:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: dict) -> None:
    """Écrit le fichier de façon atomique.

    Le contenu va d'abord dans un fichier temporaire du MÊME dossier, est
    synchronisé sur disque, puis remplace l'ancien par `os.replace`. Un
    échec à n'importe quelle étape laisse l'ancien fichier intact et retire
    le temporaire.
    """
    tmp = None
    try:
        cible = _path()
        fd, tmp = tempfile.mkstemp(
            dir=cible.parent, prefix=cible.name + ".", suffix=".tmp"
        )
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(data, ensure_ascii=False, indent=2))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, cible)
        tmp = None
    except OSError:
        pass
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def get(key: str, default=None):
    """Valeur d'une préférence : fichier, puis DEFAULTS, puis `default`."""
    if default is None:
        default = DEFAULTS.get(key)
    return load().get(key, default)


def set(key: str, value) -> None:  # noqa: A001 - API voulue : prefs.set(...)
    data = load()
    data[key] = value
    _save(data)


def reset() -> int:
    """Efface toutes les préférences. Renvoie le nombre de clés effacées."""
    count = len(load())
    _save({})
    return count
