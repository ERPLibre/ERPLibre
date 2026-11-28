#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Unité systemd --user d'une instance Tryton de développement.

Rendu pur. Le serveur trytond tourne sous le compte du développeur, dans
le gestionnaire systemd de ce compte ; linger, posé par l'installateur,
démarre ce gestionnaire avec la machine, et l'unité avec lui
(WantedBy=default.target). run.py la démarre, l'arrête et la lit.
"""

import re


def unit_name(instance):
    """Unité systemd --user de l'instance de développement `instance`."""
    return f"erplibre-tryton-{instance}.service"


def render_user_unit(instance, venv, config, log):
    """Unité systemd --user qui lance le serveur trytond de l'instance.

    Restart=on-failure relance le serveur, au démarrage compris : une unité
    utilisateur ne peut pas s'ordonner après postgresql.service, qui vit
    dans le gestionnaire du système. La sortie va dans `log`, que run.py
    logs relit sans dépendre du journal persistant. Lève ValueError pour un
    chemin à espace, qu'une ligne ExecStart couperait.
    """
    for path in (venv, config, log):
        if re.search(r"\s", path):
            raise ValueError(f"path with whitespace: {path!r}")
    return (
        "[Unit]\n"
        f"Description=Tryton server, instance {instance} (ERPLibre)\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart={venv}/bin/trytond -c {config}\n"
        "Restart=on-failure\n"
        "RestartSec=5\n"
        f"StandardOutput=append:{log}\n"
        "StandardError=inherit\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )
