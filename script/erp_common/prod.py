# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Pièces communes de l'installation native de PRODUCTION d'un ERP.

Un compte système par instance fait tourner ses services ; ces services
sont des unités du gestionnaire systemd du système, rendues ici en texte
pur (render_system_unit), écrites sous sudo quand elles diffèrent, puis
activées au démarrage et démarrées (install_system_units). Les
installateurs de script/tryton/ et de script/erpnext/ s'en servent.
"""

import os
import re

from script.erp_common.steps import run_or_fail, sudo_read, t


def nologin():
    """Le shell de refus de la distribution."""
    for path in ("/usr/sbin/nologin", "/usr/bin/nologin", "/sbin/nologin"):
        if os.path.exists(path):
            return path
    return "/bin/false"


def ensure_system_user(runner, user, home):
    """Le compte système `user`, de groupe à son nom, sans shell, chez lui
    dans `home`, que useradd ne crée pas : l'installateur le pose avec ses
    droits. Rend « already done » quand le compte existe ; lève StepError
    quand useradd échoue."""
    res = runner.probe(["id", "-u", user])
    if res and res[0] == 0:
        return t("already done")
    run_or_fail(
        runner,
        [
            "sudo",
            "useradd",
            "--system",
            "--user-group",
            "--no-create-home",
            "--home-dir",
            home,
            "--shell",
            nologin(),
            user,
        ],
        t("Cannot create the system account."),
    )
    return user


def no_space(*values):
    """Lève ValueError pour une valeur à espace, qu'une ligne ExecStart,
    Environment ou ReadWritePaths couperait."""
    for value in values:
        if re.search(r"\s", value):
            raise ValueError(f"path with whitespace: {value!r}")


def render_system_unit(
    description,
    user,
    workdir,
    exec_start,
    wants=(),
    after=(),
    environment=(),
    read_write=(),
    extra=(),
):
    """Texte d'une unité système qui lance `exec_start` sous `user`, dans
    `workdir`, relancée sur échec et activée au démarrage
    (WantedBy=multi-user.target).

    `wants` et `after` nomment les unités voulues et celles après
    lesquelles elle démarre, network-online.target toujours en tête des
    secondes ; `environment`, des lignes « NOM=valeur » ; `read_write`, les
    seuls dossiers où elle écrit sous ProtectSystem=strict ; `extra`, des
    lignes ajoutées à la fin de [Service].
    """
    env = "".join(f"Environment={line}\n" for line in environment)
    wanted = f"Wants={' '.join(wants)}\n" if wants else ""
    rest = "".join(f"{line}\n" for line in extra)
    return (
        "[Unit]\n"
        f"Description={description}\n"
        f"{wanted}"
        f"After={' '.join(('network-online.target', *after))}\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"User={user}\n"
        f"Group={user}\n"
        f"{env}"
        f"WorkingDirectory={workdir}\n"
        f"ExecStart={exec_start}\n"
        "Restart=on-failure\n"
        "RestartSec=5\n"
        "NoNewPrivileges=yes\n"
        "ProtectSystem=strict\n"
        "ProtectHome=yes\n"
        "PrivateTmp=yes\n"
        f"ReadWritePaths={' '.join(read_write)}\n"
        f"{rest}"
        "\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def install_system_units(runner, systemd_dir, texts, restart, start=None):
    """Écrit sous `systemd_dir` chaque unité de `texts` ({nom: texte}) qui
    diffère de son fichier, root:root en 0644, puis recharge systemd,
    active au démarrage les unités de `texts` et démarre celles de
    `start` (toutes par défaut). Elles sont relancées quand une unité a
    changé ou que `restart` est vrai : un service qui tourne garde en
    mémoire ce qu'il a chargé. Rend vrai quand une unité a changé ; lève
    StepError quand systemctl échoue."""
    names = list(texts)
    started = list(names if start is None else start)
    changed = False
    for name, text in texts.items():
        path = os.path.join(systemd_dir, name)
        if sudo_read(runner, path) == text:
            continue
        runner.write(
            path, text, mode=0o644, sudo=True, owner="root", group="root"
        )
        changed = True
    verb = "restart" if (changed or restart) else "start"
    for argv in (
        ["sudo", "systemctl", "daemon-reload"],
        ["sudo", "systemctl", "enable", *names],
        ["sudo", "systemctl", verb, *started],
    ):
        run_or_fail(
            runner,
            argv,
            t("systemctl does not answer: %s") % " ".join(argv),
        )
    return changed
