#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Ouvre des onglets dans le terminal qui fait tourner le processus.

`detecter` reconnaît un multiplexeur par sa variable d'environnement, un
terminal graphique par les noms des processus ancêtres ; `argv_onglet`
rend la commande qui ouvre un onglet sur un dossier ; `ouvrir_onglets` lance
ces commandes détachées, sans shell, et rend le nom du terminal utilisé, ou
None quand aucun ne sait ouvrir d'onglet ici : l'appelant affiche alors les
`cd` à taper.
"""

import os
import shutil
import subprocess

# Les terminaux reconnus d'abord par une variable que chacun pose dans ses
# shells, du plus intérieur au plus extérieur : un tmux lancé dans ptyxis
# ouvre ses fenêtres dans tmux, pas un onglet de ptyxis qui n'y serait pas
# attaché. Chacun ouvre l'onglet par son propre canal, attaché à la session
# que nomme la variable.
PAR_VARIABLE_MULTIPLEXEUR = (
    ("tmux", "TMUX"),
    ("wezterm", "WEZTERM_PANE"),
    ("kitty", "KITTY_WINDOW_ID"),
)

# Les variables des terminaux graphiques. Un processus lancé depuis un autre
# terminal en hérite : une Console lancée depuis GNOME Terminal garde
# GNOME_TERMINAL_SCREEN, et l'onglet s'ouvrirait dans l'autre fenêtre. Elles
# ne servent donc que lorsque la remontée des ancêtres est impossible ; sinon
# ce sont les ancêtres qui désignent le terminal.
PAR_VARIABLE_GRAPHIQUE = (
    ("konsole", "KONSOLE_VERSION"),
    ("tilix", "TILIX_ID"),
    ("ptyxis", "PTYXIS_VERSION"),
    ("gnome-terminal", "GNOME_TERMINAL_SCREEN"),
    ("gnome-terminal", "GNOME_TERMINAL_SERVICE"),
)

# Le nom de processus (`/proc/<pid>/comm`, tronqué à 15 caractères par le
# noyau) d'un ancêtre qui désigne le terminal. ptyxis lance ses shells par
# « ptyxis-agent », gnome-terminal par « gnome-terminal-server ».
PAR_PROCESSUS = {
    "ptyxis": "ptyxis",
    "ptyxis-agent": "ptyxis",
    "gnome-terminal-": "gnome-terminal",
    "gnome-terminal": "gnome-terminal",
    "kgx": "kgx",
    "konsole": "konsole",
    "xfce4-terminal": "xfce4-terminal",
    "tilix": "tilix",
    "wezterm-gui": "wezterm",
    "kitty": "kitty",
}

# Les terminaux qui ouvrent l'onglet par leur propre canal (socket de tmux,
# de wezterm, contrôle à distance de kitty) : ils n'ont besoin d'aucun
# affichage graphique, et marchent aussi par SSH.
SANS_AFFICHAGE = ("tmux", "wezterm", "kitty")

# La remontée des ancêtres s'arrête là : au-delà, le processus est la
# session graphique elle-même ou init.
PROFONDEUR_MAX = 12


def argv_onglet(terminal, chemin):
    """La commande qui ouvre dans `terminal` un onglet dont le dossier
    courant est `chemin`, absolu. Le chemin est un argument à part ou
    collé à son option : jamais interprété par un shell, et un chemin
    absolu ne se lit pas comme une option."""
    commandes = {
        "ptyxis": ["ptyxis", "--tab", f"--working-directory={chemin}"],
        "gnome-terminal": [
            "gnome-terminal",
            "--tab",
            f"--working-directory={chemin}",
        ],
        "kgx": ["kgx", "--tab", f"--working-directory={chemin}"],
        "konsole": ["konsole", "--new-tab", "--workdir", chemin],
        "xfce4-terminal": [
            "xfce4-terminal",
            "--tab",
            f"--working-directory={chemin}",
        ],
        "tilix": [
            "tilix",
            "--action=app-new-session",
            f"--working-directory={chemin}",
        ],
        "kitty": ["kitty", "@", "launch", "--type=tab", f"--cwd={chemin}"],
        "wezterm": ["wezterm", "cli", "spawn", "--cwd", chemin],
        "tmux": ["tmux", "new-window", "-c", chemin],
    }
    return commandes[terminal]


def _ancetres(pid=None):
    """Les noms des processus ancêtres de `pid` (le processus courant par
    défaut), du parent vers la racine, lus dans /proc ; [] hors Linux."""
    noms = []
    pid = pid or os.getpid()
    for _ in range(PROFONDEUR_MAX):
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
                stat = fh.read()
        except OSError:
            break
        # « pid (comm) état ppid … » : comm peut contenir espaces et
        # parenthèses, le ppid suit la DERNIÈRE parenthèse fermante.
        champs = stat[stat.rfind(")") + 2 :].split()
        try:
            pid = int(champs[1])
        except (IndexError, ValueError):
            break
        if pid <= 1:
            break
        try:
            with open(f"/proc/{pid}/comm", encoding="utf-8") as fh:
                noms.append(fh.read().strip())
        except OSError:
            break
    return noms


def detecter(env=None, ancetres=None, which=shutil.which):
    """Le terminal où ouvrir les onglets, ou None.

    `env` vaut os.environ, `ancetres` les noms des processus ancêtres,
    `which` cherche un exécutable. Un multiplexeur se reconnaît à sa
    variable ; sinon le premier ancêtre qui est un terminal le désigne. La
    variable d'un terminal graphique ne compte que si les ancêtres sont
    illisibles (liste vide) : lisibles, ils disent seuls quel terminal
    porte ce processus, et une variable héritée d'un autre n'y figure pas.
    Un terminal graphique exige DISPLAY ou WAYLAND_DISPLAY ; kitty exige
    son contrôle à distance (KITTY_LISTEN_ON). Un terminal reconnu dont
    l'exécutable manque, comme un ptyxis en flatpak, rend None plutôt qu'un
    terminal voisin : l'onglet s'ouvrirait dans une autre fenêtre que celle
    qu'on regarde."""
    env = os.environ if env is None else env
    trouve = next(
        (nom for nom, variable in PAR_VARIABLE_MULTIPLEXEUR if env.get(variable)),
        None,
    )
    if trouve is None:
        noms = _ancetres() if ancetres is None else ancetres
        trouve = next((PAR_PROCESSUS[n] for n in noms if n in PAR_PROCESSUS), None)
        if trouve is None and not noms:
            trouve = next(
                (nom for nom, variable in PAR_VARIABLE_GRAPHIQUE if env.get(variable)),
                None,
            )
    if trouve is None:
        return None
    if trouve == "kitty" and not env.get("KITTY_LISTEN_ON"):
        return None
    if trouve not in SANS_AFFICHAGE and not (
        env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")
    ):
        return None
    if not which(argv_onglet(trouve, "/")[0]):
        return None
    return trouve


def _lancer_detache(argv):
    """Lance `argv` hors du groupe de processus du TODO, sans attendre :
    rend True si le processus a démarré."""
    try:
        subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return False
    return True


def ouvrir_onglets(chemins, terminal=None, lancer=None, noter=None):
    """Ouvre un onglet par chemin de `chemins` dans `terminal` (détecté par
    défaut). Rend (terminal, ratés) : le terminal utilisé ou None quand
    aucun ne sait ouvrir d'onglet, et les chemins dont la commande n'a pas
    démarré — tous quand le terminal est None. `lancer(argv)` rend True au
    démarrage ; `noter(argv)` reçoit chaque commande avant qu'elle tourne."""
    terminal = terminal or detecter()
    if terminal is None:
        return None, list(chemins)
    lancer = lancer or _lancer_detache
    rates = []
    for chemin in chemins:
        argv = argv_onglet(terminal, chemin)
        if noter:
            noter(argv)
        if not lancer(argv):
            rates.append(chemin)
    return terminal, rates
