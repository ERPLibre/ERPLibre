#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Faire tourner une migration dans une session tmux qu'on quitte sans tuer.

Une migration dure des heures ; la TUI qui la suit peut se fermer, le
terminal aussi. La session tmux, elle, survit : la migration continue, et
on la retrouve par son nom.

Toutes les commandes passent par un socket dédié (`tmux -L
erplibre_migration`) : le serveur tmux de l'usager, ses sessions et ses
réglages ne sont ni lus ni modifiés.

Le module n'est fait que d'appels `subprocess` : aucune dépendance Python,
et chaque fonction rend un résultat simple (bool, str, liste, dict) qu'une
TUI ou un test lit sans connaître tmux.
"""

import os
import re
import shlex
import shutil
import subprocess
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
)

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


SOCKET = "erplibre_migration"
SESSION_PREFIX = "mig_"
# Taille de la fenêtre d'une session détachée : sans client attaché, tmux
# coupe la sortie à cette largeur, et 80 colonnes tronqueraient les lignes
# de journal d'Odoo.
WIDTH = 220
HEIGHT = 50

# Gestionnaire de paquets → commande d'installation de `{paquet}`, dans
# l'ordre de détection. brew s'exécute sans sudo : il refuse de tourner en
# root.
_INSTALLERS = (
    ("pacman", ["pacman", "-S", "--needed", "{paquet}"], True),
    ("apt-get", ["apt-get", "install", "-y", "{paquet}"], True),
    ("dnf", ["dnf", "install", "-y", "{paquet}"], True),
    ("brew", ["brew", "install", "{paquet}"], False),
)

# byobu n'est pas dans les dépôts d'Arch, seulement dans l'AUR : il passe
# par un assistant AUR, sans sudo — l'assistant le demande lui-même et
# refuse de tourner en root.
_AUR_HELPERS = ("yay", "paru")

# Multiplexeurs proposés, le préféré d'abord. byobu habille tmux : les
# sessions restent pilotées par tmux, byobu ne change que leur allure et
# la touche qui détache.
MULTIPLEXERS = ("byobu", "tmux")
PREF_MULTIPLEXER = "migration_multiplexer"


def available():
    """tmux est-il dans le PATH ? byobu en dépend : il le faut dans les deux
    cas."""
    return shutil.which("tmux") is not None


def multiplexer():
    """« byobu » ou « tmux » : la préférence `migration_multiplexer`, sauf
    byobu absent, qui retombe sur tmux."""
    try:
        from script.todo import todo_prefs

        choix = todo_prefs.get(PREF_MULTIPLEXER) or "byobu"
    except Exception:
        choix = "byobu"
    if choix == "byobu" and shutil.which("byobu-tmux") is None:
        return "tmux"
    return choix if choix in MULTIPLEXERS else "tmux"


def detach_keys():
    """Touche qui détache une session attachée et rend la main."""
    return "F6" if multiplexer() == "byobu" else "Ctrl-b d"


def install_command(paquet="tmux"):
    """Rendre l'argv qui installe `paquet` (« tmux » ou « byobu »), ou None
    si aucun gestionnaire connu ne le fournit.

    `sudo` préfixe la commande sauf pour brew et les assistants AUR, et
    sauf si le processus est déjà root (sudo peut alors manquer, sur un
    conteneur minimal). byobu sur pacman passe par yay ou paru ; sans eux,
    None.
    """
    for manager, argv, needs_root in _INSTALLERS:
        if shutil.which(manager) is None:
            continue
        if manager == "pacman" and paquet == "byobu":
            for aide in _AUR_HELPERS:
                if shutil.which(aide):
                    return [aide, "-S", "--needed", "byobu"]
            return None
        argv = [a.format(paquet=paquet) for a in argv]
        if needs_root and os.geteuid() != 0:
            return ["sudo"] + argv
        return argv
    return None


def _save_choice(choix):
    try:
        from script.todo import todo_prefs

        todo_prefs.set(PREF_MULTIPLEXER, choix)
    except Exception:
        pass


def offer_install(ask, out=print):
    """Proposer d'installer byobu (le défaut) ou tmux ; rendre True si tmux
    est disponible après.

    `ask(prompt)` rend la réponse tapée (str). « 1 » ou Entrée choisit
    byobu, « 2 » tmux, tout le reste renonce. Le choix devient la
    préférence `migration_multiplexer`. byobu sans assistant AUR sur Arch
    est dit, puis tmux est proposé à la place. La commande s'exécute dans
    le terminal courant, pour que sudo puisse y demander son mot de passe.
    """
    if available():
        return True
    out(t("The migration TUI needs tmux, which is missing. Install:"))
    out(f"  [1] byobu * ({t('tmux with a status bar; F6 detaches')})")
    out(f"  [2] tmux")
    out(f"  [0] {t('Nothing, stay in CLI')}")
    answer = (ask(t("Choice (Enter = 1): ")) or "").strip()
    if answer not in ("", "1", "2"):
        return False
    paquet = "tmux" if answer == "2" else "byobu"
    argv = install_command(paquet)
    if argv is None and paquet == "byobu":
        out(
            t(
                "byobu is only in the AUR here, and neither yay nor paru is installed."
            )
        )
        reponse = (ask(t("Install tmux instead? [y/N] ")) or "").strip()
        if not reponse.lower().startswith(("y", "o")):
            return False
        paquet = "tmux"
        argv = install_command(paquet)
    if argv is None:
        out(t("tmux is not installed and no known package manager was found."))
        return False
    out("  $ " + shlex.join(argv))
    try:
        subprocess.run(argv, check=False)
    except OSError as exc:
        out(t("tmux installation failed:") + " " + str(exc))
        return False
    if available():
        _save_choice(paquet)
        return True
    out(t("tmux installation failed:") + " " + shlex.join(argv))
    return False


def session_name(base):
    """Nom de session de la base `base` : « mig_ » suivi du nom assaini.

    tmux refuse « . » et « : » dans un nom de session (séparateurs de
    cible) ; tout ce qui n'est pas lettre, chiffre, « _ » ou « - » devient
    « _ ». Un nom vide donne « mig_unnamed ».
    """
    clean = re.sub(r"[^A-Za-z0-9_-]", "_", base or "")
    return SESSION_PREFIX + (clean or "unnamed")


def _env():
    """Environnement des appels tmux, sans `TMUX`.

    Lancé depuis l'intérieur d'une session tmux de l'usager, tmux
    refuserait d'en imbriquer une autre tant que `TMUX` est posé.
    """
    env = dict(os.environ)
    env.pop("TMUX", None)
    return env


def _launcher():
    """Début d'argv qui joint le socket dédié. byobu-tmux charge le profil
    de byobu ; il ne compte qu'au démarrage du serveur, d'où son usage pour
    créer une session et pour s'y attacher seulement."""
    binaire = "byobu-tmux" if multiplexer() == "byobu" else "tmux"
    return [binaire, "-L", SOCKET]


def _tmux(*args, launcher=None):
    """Exécuter `tmux -L SOCKET args…` ; rendre le CompletedProcess.

    Ne lève jamais sur un code de retour non nul : sans serveur, sur ce
    socket, la plupart des commandes échouent, ce qui veut dire « aucune
    session » et non une erreur. Si tmux est introuvable, rend un résultat
    de code 127.
    """
    argv = (launcher or ["tmux", "-L", SOCKET]) + list(args)
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            check=False,
            env=_env(),
        )
    except OSError as exc:
        return subprocess.CompletedProcess(argv, 127, "", str(exc))


def _session_target(name):
    """Cible de session exacte : « = » empêche qu'un préfixe corresponde."""
    return "=" + name


def _pane_target(name):
    """Cible du panneau actif de la session `name`."""
    return "=" + name + ":"


def start(name, cwd, argv, env=None, log_path=None):
    """Démarrer la session détachée `name` qui exécute `argv` dans `cwd`.

    `env` (dict) s'ajoute à l'environnement de la commande, par un préfixe
    `env K=V` : cela marche quelle que soit la version de tmux, là où
    `new-session -e` exige tmux 3.0. La commande est passée comme UNE
    chaîne protégée par shlex, que tmux confie à `sh -c`.

    `remain-on-exit` garde le panneau après la fin du processus, pour lire
    son code de sortie et sa dernière sortie. Il est posé dans la même
    invocation que `new-session` : tmux exécute la liste de commandes d'un
    seul tenant, avant de traiter la fin d'un processus trop bref.

    `log_path` : toute la sortie y est ajoutée (`pipe-pane -o`).

    Rend True si la session existe au retour.
    """
    command = list(argv)
    if env:
        command = (
            ["env"] + ["%s=%s" % (k, v) for k, v in env.items()] + command
        )
    args = [
        "new-session",
        "-d",
        "-s",
        name,
        "-c",
        cwd,
        "-x",
        str(WIDTH),
        "-y",
        str(HEIGHT),
        shlex.join(command),
        ";",
        "set-window-option",
        "-t",
        _pane_target(name),
        "remain-on-exit",
        "on",
    ]
    if log_path:
        args += [
            ";",
            "pipe-pane",
            "-o",
            "-t",
            _pane_target(name),
            "cat >> " + shlex.quote(log_path),
        ]
    result = _tmux(*args, launcher=_launcher())
    return result.returncode == 0


def exists(name):
    """La session `name` existe-t-elle (vivante ou panneau mort gardé) ?"""
    return _tmux("has-session", "-t", _session_target(name)).returncode == 0


def list_sessions():
    """Noms des sessions du socket dédié ; [] si aucun serveur ne tourne."""
    result = _tmux("list-sessions", "-F", "#{session_name}")
    if result.returncode != 0:
        return []
    return [line for line in result.stdout.splitlines() if line.strip()]


def state(name):
    """État de la session : {alive, dead, exit_status}.

    - alive : la session existe et son processus tourne ;
    - dead : la session existe, son processus est fini (remain-on-exit) ;
      exit_status est alors son code de sortie (int) ;
    - ni l'un ni l'autre : la session n'existe pas (tuée, ou serveur
      arrêté) ; exit_status vaut None.
    """
    result = _tmux(
        "list-panes",
        "-s",
        "-t",
        _session_target(name),
        "-F",
        "#{pane_dead} #{pane_dead_status}",
    )
    gone = {"alive": False, "dead": False, "exit_status": None}
    if result.returncode != 0:
        return gone
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        return gone
    parts = lines[0].split()
    if parts[0] != "1":
        return {"alive": True, "dead": False, "exit_status": None}
    status = None
    if len(parts) > 1:
        try:
            status = int(parts[1])
        except ValueError:
            status = None
    return {"alive": False, "dead": True, "exit_status": status}


def capture(name, lines=2000):
    """Texte des `lines` dernières lignes du panneau, historique compris.

    `-J` recolle les lignes que tmux a repliées à la largeur de la fenêtre.
    Rend "" si la session n'existe pas.
    """
    result = _tmux(
        "capture-pane",
        "-p",
        "-J",
        "-S",
        "-%d" % int(lines),
        "-t",
        _pane_target(name),
    )
    if result.returncode != 0:
        return ""
    return result.stdout


def send_line(name, text):
    """Taper `text` puis Entrée dans la session, comme au clavier.

    `-l` envoie le texte littéralement : sans lui, un mot comme « Enter »
    ou « C-c » serait interprété comme une touche. Entrée part dans un
    second appel, cette fois comme nom de touche. Rend True si les deux
    envois ont réussi.
    """
    target = _pane_target(name)
    if text:
        sent = _tmux("send-keys", "-t", target, "-l", "--", text)
        if sent.returncode != 0:
            return False
    return _tmux("send-keys", "-t", target, "Enter").returncode == 0


def kill(name):
    """Tuer la session `name` et son processus ; True si tmux l'a fait."""
    return _tmux("kill-session", "-t", _session_target(name)).returncode == 0


def attach_argv(name):
    """argv qui attache le terminal courant à la session `name`.

    Préfixé de `env -u TMUX` : depuis une session tmux de l'usager, tmux
    refuserait sinon l'attachement imbriqué. `detach_keys()` détache et rend la
    main à l'appelant.
    """
    return (
        ["env", "-u", "TMUX"]
        + _launcher()
        + [
            "attach",
            "-t",
            _session_target(name),
        ]
    )
