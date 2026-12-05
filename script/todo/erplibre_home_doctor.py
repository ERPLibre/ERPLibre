#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le docteur d'ERPLibre Home : le catalogue des problèmes connus, leurs
sondes et leurs réparations.

Un seul catalogue pour deux lecteurs : TODO › ERPLibre Home › Diagnostic,
et le programme du deck, qui lance ce fichier avec .venv.erplibre et lit
sa sortie --json (contrat du deck 1.2). Les identifiants de PROBLEMS et
de REPAIRS sont stables : le deck les garde dans son historique d'alertes
et les nomme à l'extension.

Un problème a :

- id, group (la touche de surveillance qui le porte), severity
  (« broken » : une fonction ne marche plus ; « degraded » : elle marche
  moins bien) ;
- source : « probe » quand diagnose() le sonde, « deck » quand seul le
  deck le voit, sur une erreur qu'il a reçue (une raison rendue par
  l'extension), « manual » quand personne ne le sonde ;
- title, un libellé traduit, et la liste de ses réparations.

Une réparation a un id, un kind et un label traduit :

- dbus_install_extension : org.gnome.Shell.Extensions.InstallRemoteExtension
  de `uuid` ; GNOME Shell montre sa propre fenêtre de consentement, sans
  sudo ;
- gnome_extension_enable : « gnome-extensions enable `uuid` » ;
- extension_reload : la méthode `method` (HotReload) de l'extension
  ERPLibre Home ; `command` est la cible make équivalente. Elle n'est
  offerte qu'à un problème où l'interface D-Bus répond encore : une
  extension en erreur ou sans interface ne se répare pas par elle ;
- systemctl_user : chaque argv de `argv`, préfixé de « systemctl
  --user », dans l'ordre ;
- terminal : `command`, à lancer dans un terminal, depuis la racine du
  dépôt ; `sudo` dit qu'il demande un mot de passe, au terminal seul.
  « --run-repair <id> » le montre, demande confirmation et le lance ;
- manual : `command` n'est qu'un texte à montrer.

Aucune réparation ne passe par pkexec, et rien ne lance une commande qui
ne vient pas de ce catalogue : --repair-command et --run-repair refusent
un identifiant qui n'est pas celui d'une réparation « terminal ».

Les sondes sont celles d'erplibre_home_status.collect(), plus celles de
ce module ; chacune est bornée dans le temps (run_command, 20 s) et
aucune ne demande sudo.
"""

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from script.todo import erplibre_home_service as service  # noqa: E402
from script.todo import erplibre_home_status as statut  # noqa: E402
from script.todo import gnome_suggested_extensions as suggested  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

JSON_VERSION = 1

RACINE = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
)

BROKEN = "broken"
DEGRADED = "degraded"

SOURCE_PROBE = "probe"
SOURCE_DECK = "deck"
SOURCE_MANUAL = "manual"

TRACKER_UUID = suggested.TRACKER_UUID

# L'objet D-Bus de l'extension ERPLibre Home, et le contrat qui liste les
# méthodes qu'ERPLibre en attend.
DBUS_DEST = "org.gnome.Shell"
DBUS_PATH = "/org/gnome/Shell/Extensions/ERPLibreHome"
DBUS_IFACE = "org.gnome.Shell.Extensions.ERPLibreHome"
EXTENSION_CONTRACT = "script/gnome-extension/erplibre_home/CONTRACT.md"
CMD_INTROSPECT = (
    "gdbus",
    "introspect",
    "--session",
    "--dest",
    DBUS_DEST,
    "--object-path",
    DBUS_PATH,
)

# Les clones d'ERPLibre Home qui ne sont pas suivis par le dépôt
# ERPLibre : git n'y lance les hooks de script/git/hooks que si leur
# core.hooksPath y pointe. commit-msg refuse alors un message hors
# convention (sujet, trailers, données identifiantes) ; pre-commit liste
# l'hygiène des commentaires sans bloquer.
HOOK_CLONES = ("script/stream_deck/deck", "script/gnome-extension/erplibre_home")
HOOKS_DIR = os.path.join(RACINE, "script", "git", "hooks")

# Les terminaux que le deck sait ouvrir, dans son ordre de préférence.
TERMINALS = ("ptyxis", "gnome-terminal", "kgx", "xterm")

# Les fichiers JSON du deck, sous ~/.config/erplibre-home : un fichier
# invalide est ignoré en silence par le deck.
DECK_JSON_FILES = ("settings.json", "layouts.json", "keymap.json")

# La commande d'installation d'un paquet, par clé de
# gnome_suggested_extensions.PKGS. Sans « -y » : le gestionnaire pose sa
# propre question au terminal.
INSTALL_PREFIX = {
    "apt": "sudo apt-get install",
    "dnf": "sudo dnf install",
    "zypper": "sudo zypper install",
    "pacman": "sudo pacman -S --needed",
}
# Le paquet qui fournit chaque outil, par gestionnaire.
TOOL_PACKAGES = {
    "terminal": {
        "apt": "gnome-terminal",
        "dnf": "gnome-terminal",
        "zypper": "gnome-terminal",
        "pacman": "gnome-terminal",
    },
    "zenity": {
        "apt": "zenity",
        "dnf": "zenity",
        "zypper": "zenity",
        "pacman": "zenity",
    },
    "wpctl": {
        "apt": "wireplumber",
        "dnf": "wireplumber",
        "zypper": "wireplumber",
        "pacman": "wireplumber",
    },
    "bluetoothctl": {
        "apt": "bluez",
        "dnf": "bluez",
        "zypper": "bluez",
        "pacman": "bluez-utils",
    },
}


def _gdbus_shell_extensions(method, *args):
    return (
        "gdbus",
        "call",
        "--session",
        "--dest",
        "org.gnome.Shell.Extensions",
        "--object-path",
        "/org/gnome/Shell/Extensions",
        "--method",
        "org.gnome.Shell.Extensions." + method,
        *args,
    )


CMD_TRACKER_INFO = _gdbus_shell_extensions("GetExtensionInfo", TRACKER_UUID)
CMD_TRACKER_INSTALL = _gdbus_shell_extensions("InstallRemoteExtension", TRACKER_UUID)


# ------------------------------------------------------------------ #
# Le catalogue


def _systemctl(*verbes):
    return [[verbe, service.UNIT_NAME] for verbe in verbes]


def _repairs(which=None):
    """{id: réparation} ; les commandes qui dépendent du poste (paquets,
    sudo) sont calculées d'après `which`, shutil.which par défaut."""
    gestionnaire = suggested.package_manager(which)
    unite = service.UNIT_NAME

    def paquet(outil, label):
        if gestionnaire is None:
            return {
                "kind": "manual",
                "label": label,
                "command": t("install it with the system package manager"),
                "sudo": False,
            }
        return {
            "kind": "terminal",
            "label": label,
            "command": "%s %s"
            % (
                INSTALL_PREFIX[gestionnaire],
                TOOL_PACKAGES[outil][gestionnaire],
            ),
            "sudo": True,
        }

    return {
        "home_install": {
            "kind": "terminal",
            "label": t("Install ERPLibre Home"),
            "command": "make erplibre_home_install",
            "sudo": True,
        },
        "streamdeck_install": {
            "kind": "terminal",
            "label": t("Install the Stream Deck level"),
            "command": statut.STREAMDECK_INSTALL,
            "sudo": True,
        },
        "relogin": {
            "kind": "manual",
            "label": t("Log out and back in"),
            "command": t("log out and back in"),
            "sudo": False,
        },
        "extension_enable": {
            "kind": "gnome_extension_enable",
            "label": t("Enable the ERPLibre Home extension"),
            "uuid": statut.EXTENSION_UUID,
            "command": "gnome-extensions enable %s" % statut.EXTENSION_UUID,
            "sudo": False,
        },
        # Au terminal plutôt que par HotExit : la cible make referme la
        # copie par D-Bus quand elle répond, puis la désactive, l'efface
        # et réactive l'UUID principal sans D-Bus, ce qui répare aussi
        # une copie dont l'interface n'est plus exportée.
        "extension_hot_exit": {
            "kind": "terminal",
            "label": t("Close the hot-reload copy"),
            "command": statut.HOT_EXIT,
            "sudo": False,
        },
        "extension_reload": {
            "kind": "extension_reload",
            "label": t("Reload the extension"),
            "method": "HotReload",
            "command": "make erplibre_home_reload",
            "sudo": False,
        },
        "journal_read": {
            "kind": "manual",
            "label": t("Read the extension's journal"),
            "command": statut.JOURNAL_GREP,
            "sudo": False,
        },
        "journal_access": {
            "kind": "manual",
            "label": t("Make the journal readable"),
            "command": statut.JOURNAL_HINT,
            "sudo": True,
        },
        "tracker_install": {
            "kind": "dbus_install_extension",
            "label": t("Install the tracker extension (GNOME asks)"),
            "uuid": TRACKER_UUID,
            "command": shlex.join(CMD_TRACKER_INSTALL),
            "sudo": False,
        },
        "suggested_extensions": {
            "kind": "terminal",
            "label": t("Install the suggested GNOME extensions"),
            "command": suggested.local_cmd(t, which),
            "sudo": gestionnaire is not None,
        },
        "tracker_enable": {
            "kind": "gnome_extension_enable",
            "label": t("Enable the tracker extension"),
            "uuid": TRACKER_UUID,
            "command": "gnome-extensions enable %s" % TRACKER_UUID,
            "sudo": False,
        },
        "tracker_update": {
            "kind": "manual",
            "label": t("Update the tracker extension"),
            "command": t(
                "update the tracker and ERPLibre Home extensions,"
                " then log out and back in"
            ),
            "sudo": False,
        },
        "unit_start": {
            "kind": "systemctl_user",
            "label": t("Start the deck service"),
            "argv": _systemctl("start"),
            "command": "systemctl --user start %s" % unite,
            "sudo": False,
        },
        "unit_reset_start": {
            "kind": "systemctl_user",
            "label": t("Reset the start limit and start the service"),
            "argv": _systemctl("reset-failed", "start"),
            "command": "systemctl --user reset-failed %s"
            " && systemctl --user start %s" % (unite, unite),
            "sudo": False,
        },
        "unit_restart": {
            "kind": "systemctl_user",
            "label": t("Restart the deck service"),
            "argv": _systemctl("restart"),
            "command": "systemctl --user restart %s" % unite,
            "sudo": False,
        },
        "lock_release": {
            "kind": "manual",
            "label": t("Close the program holding the deck"),
            "command": "",
            "sudo": False,
        },
        "todo_setting": {
            "kind": "manual",
            "label": t("Fix the setting from TODO"),
            "command": "",
            "sudo": False,
        },
        "config_home_environment": {
            "kind": "manual",
            "label": t("Give systemd --user the same XDG_CONFIG_HOME"),
            "command": t(
                "set XDG_CONFIG_HOME in ~/.config/environment.d/*.conf,"
                " then log out and back in"
            ),
            "sudo": False,
        },
        "restart_after_game_set": {
            "kind": "manual",
            "label": t("Rewrite RESTART_AFTER_GAME with the installer"),
            "command": statut.STREAMDECK_RESTART,
            "sudo": False,
        },
        "plug_deck": {
            "kind": "manual",
            "label": t("Plug a Stream Deck in"),
            "command": t("plug a Stream Deck in"),
            "sudo": False,
        },
        "desktop_session": {
            "kind": "manual",
            "label": t("Run it from the desktop session"),
            "command": t("run it from the desktop session"),
            "sudo": False,
        },
        "json_fix": {
            "kind": "manual",
            "label": t("Fix or move the invalid file aside"),
            "command": "",
            "sudo": False,
        },
        "install_terminal": paquet("terminal", t("Install a terminal")),
        "install_zenity": paquet("zenity", t("Install zenity")),
        "install_wpctl": paquet("wpctl", t("Install wpctl (WirePlumber)")),
        "install_bluetoothctl": paquet(
            "bluetoothctl", t("Install bluetoothctl (BlueZ)")
        ),
        "translator_doctor": {
            "kind": "terminal",
            "label": t("Check the translator's tools"),
            "command": "make streamdeck_translator_doctor",
            "sudo": False,
        },
        "translator_install_whisper": {
            "kind": "terminal",
            "label": t("Install whisper.cpp for the translator"),
            "command": "make streamdeck_translator_install_whisper",
            "sudo": False,
        },
        "claude_hooks_install": {
            "kind": "terminal",
            "label": t("Install the Claude hooks"),
            "command": "python3 script/gnome-extension/erplibre_home/"
            "hooks/install_claude_hooks.py",
            "sudo": False,
        },
        # Le chemin absolu : un chemin relatif se lirait depuis la racine
        # du clone. Un clone absent est sauté ; --local écrit dans le seul
        # .git du clone, jamais dans la configuration globale.
        "git_hooks_path": {
            "kind": "terminal",
            "label": t("Point the clones at the ERPLibre git hooks"),
            "command": 'for d in %s; do if [ -e "$d/.git" ]; then'
            ' git -C "$d" config --local core.hooksPath %s || exit 1;'
            " fi; done" % (" ".join(HOOK_CLONES), shlex.quote(HOOKS_DIR)),
            "sudo": False,
        },
        "mpv_wrapper": {
            "kind": "manual",
            "label": t("Launch mpv through the ERPLibre Home wrapper"),
            "command": t("see the mpv section of the extension's README"),
            "sudo": False,
        },
    }


def _p(ident, group, severity, title, repairs, source=SOURCE_PROBE):
    return {
        "id": ident,
        "group": group,
        "severity": severity,
        "source": source,
        "title": title,
        "repairs": repairs,
    }


def problems():
    """Le catalogue, dans l'ordre où corriger : chaque problème sans
    détail ni résultat de sonde. Les titres sont traduits à l'appel."""
    return [
        _p(
            "home_not_installed",
            "extension",
            BROKEN,
            t("ERPLibre Home is not installed"),
            ["home_install"],
        ),
        _p(
            "extension_not_loaded",
            "extension",
            BROKEN,
            t("The extension is not loaded in this session"),
            ["relogin"],
        ),
        _p(
            "extension_hot_reload_copy",
            "extension",
            DEGRADED,
            t("A hot-reload copy of the extension runs"),
            ["extension_hot_exit"],
        ),
        _p(
            "extension_disabled",
            "extension",
            BROKEN,
            t("The extension is disabled"),
            ["extension_enable"],
        ),
        _p(
            "extension_error",
            "extension",
            BROKEN,
            t("The extension is in error"),
            ["journal_read", "relogin"],
        ),
        _p(
            "extension_dbus_missing",
            "extension",
            BROKEN,
            t("The extension's D-Bus interface is missing"),
            ["relogin"],
        ),
        _p(
            "extension_contract_old",
            "extension",
            DEGRADED,
            t("The running extension is older than its checkout"),
            ["extension_reload", "relogin"],
        ),
        _p(
            "journal_unreadable",
            "extension",
            DEGRADED,
            t("The journal is not readable by this user"),
            ["journal_access"],
        ),
        _p(
            "indicators_failed",
            "extension",
            DEGRADED,
            t("Indicators failed to mount"),
            ["journal_read", "extension_reload"],
        ),
        _p(
            "tracker_absent",
            "tracker",
            BROKEN,
            t("The tracker extension is not installed"),
            ["tracker_install", "suggested_extensions"],
        ),
        _p(
            "tracker_disabled",
            "tracker",
            BROKEN,
            t("The tracker extension is disabled"),
            ["tracker_enable"],
        ),
        _p(
            "tracker_error",
            "tracker",
            BROKEN,
            t("The tracker extension is in error"),
            ["tracker_update", "suggested_extensions"],
        ),
        _p(
            "tracker_api_changed",
            "tracker",
            BROKEN,
            t("The tracker extension no longer answers as expected"),
            ["tracker_update"],
            SOURCE_DECK,
        ),
        _p(
            "streamdeck_level_missing",
            "service",
            BROKEN,
            t("The Stream Deck level is not installed"),
            ["streamdeck_install"],
        ),
        _p(
            "udev_rule_missing",
            "service",
            BROKEN,
            t("The Stream Deck udev rule is missing"),
            ["streamdeck_install"],
        ),
        _p(
            "deck_program_missing",
            "service",
            BROKEN,
            t("The deck program is not installed"),
            ["streamdeck_install"],
        ),
        _p(
            "games_value_invalid",
            "settings",
            DEGRADED,
            t("Invalid GAMES setting"),
            ["todo_setting"],
        ),
        _p(
            "restart_after_game_invalid",
            "settings",
            DEGRADED,
            t("Invalid RESTART_AFTER_GAME setting"),
            ["restart_after_game_set"],
        ),
        _p(
            "plugins_off_unknown",
            "settings",
            DEGRADED,
            t("Unknown plugin in DECK_PLUGINS_OFF"),
            ["todo_setting"],
        ),
        _p(
            "session_refresh_invalid",
            "settings",
            DEGRADED,
            t("Invalid DECK_SESSION_REFRESH_SEC"),
            ["todo_setting"],
        ),
        _p(
            "settings_json_invalid",
            "settings",
            DEGRADED,
            t("A deck JSON file is invalid"),
            ["json_fix"],
        ),
        _p(
            "unit_missing",
            "service",
            BROKEN,
            t("The deck service is not installed"),
            ["streamdeck_install"],
        ),
        _p(
            "config_home_mismatch",
            "service",
            DEGRADED,
            t("The shell and systemd --user disagree on XDG_CONFIG_HOME"),
            ["config_home_environment"],
        ),
        _p(
            "deck_program_unknown",
            "service",
            BROKEN,
            t("Unknown DECK_PROGRAM"),
            ["todo_setting"],
        ),
        _p(
            "no_deck_plugged",
            "service",
            DEGRADED,
            t("No Stream Deck plugged in"),
            ["plug_deck"],
        ),
        _p(
            "deck_lock_held",
            "service",
            BROKEN,
            t("The deck is held by another program"),
            ["lock_release"],
        ),
        _p(
            "unit_start_limit",
            "service",
            BROKEN,
            t("The deck service hit its start limit"),
            ["unit_reset_start"],
        ),
        _p(
            "unit_stopped",
            "service",
            BROKEN,
            t("The deck service is not running"),
            ["unit_start"],
        ),
        _p(
            "unit_state_unreadable",
            "service",
            DEGRADED,
            t("The deck service state could not be read"),
            ["desktop_session"],
        ),
        _p(
            "service_other_checkout",
            "service",
            DEGRADED,
            t("The deck service runs another checkout"),
            ["unit_restart"],
        ),
        _p(
            "no_terminal",
            "tools",
            BROKEN,
            t("No terminal for the TODO key"),
            ["install_terminal"],
        ),
        _p(
            "zenity_missing",
            "tools",
            DEGRADED,
            t("zenity is missing: the timers' CSV export does nothing"),
            ["install_zenity"],
        ),
        _p(
            "wpctl_missing",
            "tools",
            BROKEN,
            t("wpctl is missing: the sound page cannot work"),
            ["install_wpctl"],
        ),
        _p(
            "bluetoothctl_missing",
            "tools",
            BROKEN,
            t("bluetoothctl is missing: the Bluetooth page cannot work"),
            ["install_bluetoothctl"],
        ),
        _p(
            "translator_deps",
            "translator",
            DEGRADED,
            t("The translator lacks a tool"),
            ["translator_doctor", "translator_install_whisper"],
            SOURCE_DECK,
        ),
        _p(
            "git_hooks_unset",
            "hooks",
            DEGRADED,
            t("A clone does not run the ERPLibre git hooks"),
            ["git_hooks_path"],
        ),
        _p(
            "claude_hook_missing",
            "hooks",
            DEGRADED,
            t("The Claude hook is not installed"),
            ["claude_hooks_install"],
            SOURCE_MANUAL,
        ),
        _p(
            "mpv_wrapper_missing",
            "hooks",
            DEGRADED,
            t("mpv is not launched through the wrapper"),
            ["mpv_wrapper"],
            SOURCE_MANUAL,
        ),
    ]


PROBLEM_IDS = tuple(p["id"] for p in problems())


def repair_ids():
    """Les identifiants de toutes les réparations."""
    return tuple(_repairs())


# ------------------------------------------------------------------ #
# Les sondes propres au docteur


def probe_tracker(run):
    """(id du problème du tracker, détail) d'après GetExtensionInfo :
    ("", "") quand le tracker est actif, (None, None) quand GNOME Shell ne
    répond pas et que rien n'est sondé."""
    code, sortie = run(CMD_TRACKER_INFO)
    if code != 0:
        return None, None
    info = statut.parse_extension_info(sortie)
    etat = info["state"]
    if etat is None:
        return "tracker_absent", TRACKER_UUID
    if etat == statut.STATE_ACTIVE and not info["error"]:
        return "", ""
    if statut.state_disabled(etat):
        return "tracker_disabled", TRACKER_UUID
    return "tracker_error", info["error"] or "%s %g" % (t("state"), etat)


_METHODE = re.compile(r"^\s*([A-Z]\w*)\(", re.MULTILINE)
_LIGNE_CONTRAT = re.compile(r"^\s*\|\s*`([A-Z]\w*)`\s*\|", re.MULTILINE)


def contract_methods(text):
    """Les méthodes D-Bus que le CONTRACT.md de l'extension dit
    qu'ERPLibre appelle : les lignes de la table de sa section D-Bus,
    jusqu'au premier paragraphe qui la suit."""
    texte = text or ""
    debut = texte.find("**D-Bus.**")
    if debut < 0:
        return []
    fin = texte.find("\n\n   The interface", debut)
    section = texte[debut : fin if fin > 0 else len(texte)]
    return _LIGNE_CONTRAT.findall(section)


def introspected_methods(text):
    """Les méthodes de l'interface ERPLibreHome dans la sortie de
    « gdbus introspect » ; None quand l'interface n'y est pas."""
    texte = text or ""
    debut = texte.find("interface %s {" % DBUS_IFACE)
    if debut < 0:
        return None
    fin = texte.find("\n  };", debut)
    return set(_METHODE.findall(texte[debut : fin if fin > 0 else None]))


def probe_dbus(run, root):
    """{id: (en défaut, détail)} pour l'interface D-Bus de l'extension :
    extension_dbus_missing quand l'introspection ne la montre pas,
    extension_contract_old quand une méthode du contrat du checkout lui
    manque (le second n'est pas sondé sans contrat lisible)."""
    code, sortie = run(CMD_INTROSPECT)
    methodes = introspected_methods(sortie) if code == 0 else None
    res = {"extension_dbus_missing": (methodes is None, DBUS_PATH)}
    if methodes is None:
        return res
    try:
        with open(os.path.join(root, EXTENSION_CONTRACT), encoding="utf-8") as fh:
            attendues = contract_methods(fh.read())
    except OSError:
        attendues = []
    if attendues:
        manquent = [m for m in attendues if m not in methodes]
        res["extension_contract_old"] = (bool(manquent), ", ".join(manquent))
    return res


def service_checkout(cmdline):
    """Le checkout ERPLibre d'une ligne de commande du service (argv
    séparé par des NUL, comme /proc/<pid>/cmdline) : le préfixe du premier
    argument qui passe par .venv.streamdeck ou script/stream_deck ; None
    sans un tel argument."""
    for arg in (cmdline or "").split("\0"):
        for marque in ("/.venv.streamdeck/", "/script/stream_deck/"):
            i = arg.find(marque)
            if arg.startswith("/") and i > 0:
                return arg[:i]
    return None


def hooks_path_ok(clone, value, root):
    """Vrai si `value`, le core.hooksPath de `clone`, désigne
    script/git/hooks de `root`. Un chemin relatif se lit depuis la racine
    du clone, comme git le lit pour un dépôt non nu ; un « ~ » en tête se
    développe comme git le fait."""
    chemin = os.path.join(clone, os.path.expanduser(value))
    return os.path.realpath(chemin) == os.path.realpath(
        os.path.join(root, "script", "git", "hooks")
    )


def probe_git_hooks(run, root):
    """(en défaut, détail) : les clones de HOOK_CLONES dont le
    core.hooksPath effectif ne désigne pas script/git/hooks de `root`,
    nommés par leur chemin relatif. Un clone absent, ou que git ne lit
    pas, n'est pas sondé ; None quand aucun ne l'est."""
    fautifs = []
    sondes = 0
    for relatif in HOOK_CLONES:
        clone = os.path.join(root, relatif)
        if not os.path.exists(os.path.join(clone, ".git")):
            continue
        code, sortie = run(("git", "-C", clone, "config", "--get", "core.hooksPath"))
        valeur = (sortie or "").strip()
        if code == 1 or (code == 0 and not valeur):
            fautifs.append(relatif)
        elif code == 0:
            if not hooks_path_ok(clone, valeur, root):
                fautifs.append("%s → %s" % (relatif, valeur))
        else:
            continue
        sondes += 1
    if not sondes:
        return None
    return bool(fautifs), ", ".join(fautifs)


def probe_service_checkout(run, root, proc="/proc"):
    """(en défaut, détail) : le processus principal du service tourne
    depuis un autre checkout que `root` ; None quand ce n'est pas lisible
    (pas de PID, cmdline illisible, programme hors d'ERPLibre)."""
    code, sortie = run(statut.cmd_unit_property("MainPID"))
    pid = (sortie or "").strip()
    if code != 0 or not pid.isdigit() or pid == "0":
        return None
    try:
        with open(os.path.join(proc, pid, "cmdline"), "rb") as fh:
            cmdline = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    checkout = service_checkout(cmdline)
    if checkout is None:
        return None
    autre = os.path.realpath(checkout) != os.path.realpath(root)
    return autre, checkout if autre else ""


def probe_deck_json(environ):
    """Les chemins des fichiers de DECK_JSON_FILES présents qui ne sont
    pas un objet JSON valide ; [] quand tous le sont ou qu'aucun n'existe.
    Le deck lit chacun comme un dictionnaire : une liste ou un nombre,
    du JSON valide pourtant, l'empêche de démarrer."""
    dossier = os.path.join(environ.get("HOME", ""), ".config", "erplibre-home")
    invalides = []
    for nom in DECK_JSON_FILES:
        chemin = os.path.join(dossier, nom)
        try:
            with open(chemin, encoding="utf-8") as fh:
                contenu = json.load(fh)
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            invalides.append(chemin)
            continue
        if not isinstance(contenu, dict):
            invalides.append(chemin)
    return invalides


def _plugin_actif(facts, ident):
    """Le plugin `ident` est sur disque et DECK_PLUGINS_OFF ne le coupe
    pas."""
    return ident in facts.get("plugin_ids", ()) and ident not in (
        service.plugins_off(facts.get("settings", {}))
    )


# Les outils que réclame un plugin : (problème, plugin, binaires dont un
# suffit).
TOOL_PROBES = (
    ("no_terminal", "todo_terminals", TERMINALS),
    ("zenity_missing", "timers", ("zenity",)),
    ("wpctl_missing", "sound", ("wpctl",)),
    ("bluetoothctl_missing", "bluetooth", ("bluetoothctl",)),
)


# ------------------------------------------------------------------ #
# Le diagnostic


def probe(facts, run, root, environ, which=None, proc="/proc"):
    """{id: (probe_ok, détail, correction)} des problèmes sondés ; un
    problème absent n'a pas été sondé. `facts` vient de
    erplibre_home_status.collect(). La correction, quand elle est là,
    remplace la commande d'une réparation « manual » sans commande fixe."""
    which = which or shutil.which
    res = {}
    trouves, verifies = statut.diagnosis_checked(facts)
    ouverts = {ident: (texte, fix) for ident, texte, fix in trouves}
    for ident in verifies:
        texte, fix = ouverts.get(ident, ("", ""))
        res[ident] = (ident not in ouverts, texte, fix)
    hooks = probe_git_hooks(run, root)
    if hooks is not None:
        res["git_hooks_unset"] = (not hooks[0], hooks[1], "")
    if not facts["extension_linked"]:
        return _phrases(res, verifies)
    tracker, detail = probe_tracker(run)
    if tracker is not None:
        for ident in ("tracker_absent", "tracker_disabled", "tracker_error"):
            res[ident] = (
                tracker != ident,
                detail if tracker == ident else "",
                "",
            )
    etat = facts["extension"]["state"]
    if etat == statut.STATE_ACTIVE or facts.get("reload_copies"):
        for ident, (en_defaut, texte) in probe_dbus(run, root).items():
            res[ident] = (not en_defaut, texte if en_defaut else "", "")
    if not (facts["venv"] and facts["deck_program"]):
        return _phrases(res, verifies)
    invalides = probe_deck_json(environ)
    res["settings_json_invalid"] = (
        not invalides,
        ", ".join(invalides),
        " ; ".join(
            "mv %s %s" % (shlex.quote(c), shlex.quote(c + ".bak")) for c in invalides
        ),
    )
    for ident, plugin, binaires in TOOL_PROBES:
        if _plugin_actif(facts, plugin):
            manque = not any(which(b) for b in binaires)
            res[ident] = (
                not manque,
                " / ".join(binaires) if manque else "",
                "",
            )
    if facts["unit_file"] and facts["unit_active"] == "active":
        checkout = probe_service_checkout(run, root, proc)
        if checkout is not None:
            res["service_other_checkout"] = (not checkout[0], checkout[1], "")
    return _phrases(res, verifies)


def _phrases(res, verifies):
    """`res` où le détail d'une sonde du docteur devient une phrase,
    « titre (détail) » : celui d'erplibre_home_status (`verifies`) en est
    déjà une."""
    titres = {p["id"]: p["title"] for p in problems()}
    return {
        ident: (
            ok,
            "%s (%s)" % (titres[ident], detail)
            if detail and ident not in verifies
            else detail,
            fix,
        )
        for ident, (ok, detail, fix) in res.items()
    }


def diagnose(run, root, environ=None, which=None, proc="/proc", facts=None, **collect):
    """Le diagnostic complet, dans la forme de --json : {version, root,
    problems}. Chaque problème du catalogue y est, avec probe_ok (True :
    sondé et sain ; False : ouvert ; None : non sondé), detail ("" quand il
    n'est pas ouvert) et ses réparations développées. `facts` None les
    collecte par erplibre_home_status.collect(run, root, environ,
    **collect)."""
    environ = os.environ if environ is None else environ
    if facts is None:
        facts = statut.collect(run, root, environ=environ, **collect)
    sondes = probe(facts, run, root, environ, which, proc)
    reparations = _repairs(which)
    sortie = []
    for p in problems():
        ok, detail, fix = sondes.get(p["id"], (None, "", ""))
        liste = []
        for rid in p["repairs"]:
            r = dict(reparations[rid], id=rid)
            if r["kind"] == "manual" and not r["command"]:
                r["command"] = fix
            liste.append(r)
        sortie.append(
            dict(
                p,
                detail=detail if ok is False else "",
                probe_ok=ok,
                repairs=liste,
            )
        )
    return {"version": JSON_VERSION, "root": root, "problems": sortie}


def open_problems(report):
    """Les problèmes ouverts d'un rapport de diagnose()."""
    return [p for p in report["problems"] if p["probe_ok"] is False]


# Au-delà, une commande ne se lit plus sur une ligne de TODO : son libellé
# la remplace.
REPORT_COMMAND_MAX = 120


def report_lines(report):
    """Les lignes que TODO affiche pour un rapport : pour chaque problème
    ouvert, son détail (sinon son titre), puis une ligne par réparation,
    sa commande quand elle en a une et qu'elle tient en
    REPORT_COMMAND_MAX caractères, sinon son libellé. [] quand rien n'est
    ouvert."""
    lignes = []
    for p in open_problems(report):
        lignes.append("❌ %s" % (p["detail"] or p["title"]))
        for r in p["repairs"]:
            commande = r["command"]
            if not commande or len(commande) > REPORT_COMMAND_MAX:
                commande = r["label"]
            lignes.append("   → %s" % commande)
    return lignes


# ------------------------------------------------------------------ #
# Les réparations au terminal


def terminal_command(repair_id, which=None):
    """La commande exacte de la réparation « terminal » `repair_id`, à
    lancer depuis la racine du dépôt ; None pour un identifiant inconnu
    ou d'un autre kind."""
    r = _repairs(which).get(repair_id)
    if not r or r["kind"] != "terminal":
        return None
    return r["command"]


def run_repair(repair_id, root=RACINE, which=None, ask=input):
    """Montre la commande de `repair_id`, demande confirmation par
    `ask`, puis la lance par bash depuis `root`, sur le terminal : un
    mot de passe sudo se tape là, jamais ailleurs. Rend le code de sortie,
    2 pour un identifiant refusé, 1 sans confirmation."""
    commande = terminal_command(repair_id, which)
    if commande is None:
        print(
            "%s %s" % (t("Not a terminal repair:"), repair_id),
            file=sys.stderr,
        )
        return 2
    print(_repairs(which)[repair_id]["label"])
    print()
    print("  %s" % commande)
    print()
    reponse = ask(t("Run this command? (y/N): "))
    if (reponse or "").strip().lower() not in ("y", "yes", "o", "oui"):
        return 1
    return subprocess.run(["bash", "-c", commande], cwd=root).returncode


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="ERPLibre Home doctor: known problems and repairs."
    )
    groupe = parser.add_mutually_exclusive_group()
    groupe.add_argument(
        "--json", action="store_true", help="print the diagnosis as JSON"
    )
    groupe.add_argument(
        "--repair-command",
        metavar="REPAIR_ID",
        help="print the exact command of a terminal repair",
    )
    groupe.add_argument(
        "--run-repair",
        metavar="REPAIR_ID",
        help="show a terminal repair, ask, then run it (for a terminal)",
    )
    args = parser.parse_args(argv)
    if args.repair_command:
        commande = terminal_command(args.repair_command)
        if commande is None:
            print(
                "%s %s" % (t("Not a terminal repair:"), args.repair_command),
                file=sys.stderr,
            )
            return 2
        print(commande)
        return 0
    if args.run_repair:
        code = run_repair(args.run_repair)
        try:
            input(t("Press Enter to close."))
        except EOFError:
            pass
        return code
    rapport = diagnose(service.run_command, RACINE)
    if args.json:
        print(json.dumps(rapport, ensure_ascii=False))
        return 0
    lignes = report_lines(rapport)
    print("\n".join(lignes) if lignes else "✅ %s" % t("Nothing to fix."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
