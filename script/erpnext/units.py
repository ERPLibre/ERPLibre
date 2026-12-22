#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Unité systemd --user d'une instance ERPNext de développement.

Rendu pur. Le serveur de développement est « bench start » : honcho lance
les processus du Procfile du bench (les deux redis, le serveur web, le
serveur socketio, l'observateur des ressources, le planificateur et un
ouvrier) et les arrête tous dès que l'un sort. Il tourne sous le compte du
développeur, dans le gestionnaire systemd de ce compte ; linger, posé par
l'installateur, démarre ce gestionnaire avec la machine, et l'unité avec
lui (WantedBy=default.target).
"""

import re


def unit_name(instance):
    """Unité systemd --user de l'instance de développement `instance`."""
    return f"erplibre-erpnext-{instance}.service"


def render_user_unit(instance, bench_dir, bench_bin, path, log):
    """Unité systemd --user qui lance « bench start » dans `bench_dir`.

    `bench_bin` est la commande bench du venv de frappe-bench ; `path`, le
    PATH du service, porte Node, yarn, uv et bench, que bench et ses
    processus appellent par leur nom. Restart=on-failure relance le tout
    quand honcho sort sur l'arrêt d'un processus, au démarrage compris :
    une unité utilisateur ne peut pas s'ordonner après mariadb.service, qui
    vit dans le gestionnaire du système. La sortie va dans `log`, que
    run.py logs relit sans dépendre du journal persistant. Lève ValueError
    pour un chemin à espace, qu'une ligne ExecStart ou Environment
    couperait.
    """
    for value in (bench_dir, bench_bin, path, log):
        if re.search(r"\s", value):
            raise ValueError(f"path with whitespace: {value!r}")
    return (
        "[Unit]\n"
        f"Description=ERPNext development server, instance {instance}"
        " (ERPLibre)\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={bench_dir}\n"
        f"Environment=PATH={path}\n"
        f"ExecStart={bench_bin} start\n"
        "Restart=on-failure\n"
        "RestartSec=5\n"
        f"StandardOutput=append:{log}\n"
        "StandardError=inherit\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )
