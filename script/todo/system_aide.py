#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'aide-mémoire des commandes de diagnostic : une table pure.

THEMES associe à chaque thème (une clé i18n) la liste ordonnée des
commandes que les outils du poste affichent, chacune avec la clé i18n de sa
ligne d'explication. Le module ne contient aucun `t()` et ne lance rien : le
menu traduit les clés et affiche le texte. PID, EXE et CORE y tiennent la
place de ce que l'utilisateur remplace.

test_system_aide vérifie que figure ici chaque exécutable cité par une
ligne « Equivalent: » des menus Descripteurs, Entrées/sorties, Plantages,
Journaux et Surveillance, par les commandes de lecture de leurs modules
(coredumpctl, journalctl), par leurs outils externes, et par les commandes
et les retours de leurs plans, que les lignes « Will execute: » et « To
undo it: » affichent. N'y figurent pas sudo, l'interpréteur python3, ni
les commandes de fichiers génériques (install, cp, mv, mkdir, rm) par
lesquelles les plans écrivent et défont. L'identifiant du service de
surveillance vient de system_watch.IDENT, sa seule définition.
"""

from script.todo.system_watch import IDENT

THEMES = {
    "Cheat sheet: file descriptors": [
        ("ls -l /proc/PID/fd", "Cheat: lists the descriptors of a process"),
        (
            "ls /proc/PID/fd | wc -l",
            "Cheat: counts the descriptors of a process",
        ),
        (
            "grep 'open files' /proc/PID/limits",
            "Cheat: soft and hard limit on open files of a process",
        ),
        ("lsof -p PID", "Cheat: open files of a process with their targets"),
    ],
    "Cheat sheet: input/output": [
        ("cat /proc/pressure/io", "Cheat: share of time waiting for the disk"),
        ("cat /proc/diskstats", "Cheat: sector counters of each disk"),
        ("cat /proc/PID/io", "Cheat: bytes read and written by a process"),
        ("iotop -o", "Cheat: processes doing IO now, root required"),
        ("iotop-c -o", "Cheat: processes doing IO now, root required"),
        ("pidstat -d 1", "Cheat: disk IO of each process every second"),
        ("iostat -x 1", "Cheat: throughput and load of each disk"),
        ("btop", "Cheat: interactive monitor with disk IO"),
    ],
    "Cheat sheet: crashes": [
        (
            "coredumpctl list --no-pager --since=-24h",
            "Cheat: crashes of the last 24 hours",
        ),
        ("coredumpctl info PID", "Cheat: detail of one crash"),
        ("coredumpctl debug PID", "Cheat: opens a crash in the debugger"),
        ("gdb EXE CORE", "Cheat: debugger on a binary and its core file"),
        (
            "journalctl --no-pager COREDUMP_PID=PID",
            "Cheat: journal entry of a crash",
        ),
    ],
    "Cheat sheet: logs": [
        (
            "journalctl --no-pager -n 200",
            "Cheat: last 200 lines of the journal",
        ),
        ("journalctl -b -p err", "Cheat: errors since the last boot"),
        (
            "journalctl --since=-1h --grep=PATTERN",
            "Cheat: lines matching a pattern in the last hour",
        ),
        ("journalctl --list-boots", "Cheat: boots the journal remembers"),
        ("journalctl --disk-usage", "Cheat: space the journal takes"),
        (
            "sudo systemd-tmpfiles --create --prefix /var/log/journal",
            "Cheat: gives the persistent journal folder its owner and rights",
        ),
        ("sudo journalctl --flush", "Cheat: moves the journal to disk"),
        (
            "sudo systemctl restart systemd-journald",
            "Cheat: applies a journald configuration change",
        ),
    ],
    "Cheat sheet: limits": [
        ("ulimit -n", "Cheat: open files limit of the current shell"),
        (
            "prlimit --pid PID --nofile",
            "Cheat: reads the open files limit of a running process",
        ),
        (
            "cat /proc/sys/fs/file-nr",
            "Cheat: descriptors allocated system-wide",
        ),
        (
            "cat /proc/sys/fs/nr_open",
            "Cheat: ceiling of the per-process limit",
        ),
        (
            "systemctl --user show --property=DefaultLimitNOFILE",
            "Cheat: default limit of the user session",
        ),
        (
            "systemctl --user daemon-reload",
            "Cheat: reloads the user manager after a change",
        ),
        (
            "prlimit --nofile=SOFT: COMMAND",
            "Cheat: starts a program under a raised open files limit",
        ),
        (
            "busctl --user call org.freedesktop.DBus /org/freedesktop/DBus"
            " org.freedesktop.DBus ReloadConfig",
            "Cheat: makes the session bus reread its service files",
        ),
    ],
    "Cheat sheet: background watch": [
        (
            f"systemctl --user status {IDENT}.timer",
            "Cheat: state of the watch timer and of its last pass",
        ),
        (
            f"systemctl --user list-timers {IDENT}.timer",
            "Cheat: next and previous pass of the watch",
        ),
        (
            f"journalctl --user -t {IDENT} -n 10",
            "Cheat: last lines written by the watch",
        ),
        (
            f"systemctl --user start {IDENT}.service",
            "Cheat: runs one pass of the watch now",
        ),
        (
            f"systemctl --user disable --now {IDENT}.timer",
            "Cheat: stops the watch until it is enabled again",
        ),
        (
            "loginctl enable-linger",
            "Cheat: keeps the user timers running without an open session",
        ),
    ],
}
