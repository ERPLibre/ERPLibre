#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Unités systemd d'une instance Tryton.

Rendu pur. En développement, le serveur trytond tourne sous le compte du
développeur, dans le gestionnaire systemd de ce compte ; linger, posé par
l'installateur, démarre ce gestionnaire avec la machine, et l'unité avec
lui (WantedBy=default.target).

En production, trois unités du système tournent sous le compte de
l'instance : gunicorn, qui sert l'application WSGI de trytond et sao ;
trytond-cron, les tâches planifiées ; trytond-worker, les tâches de la file
([queue] worker = True). Chacune s'ordonne après PostgreSQL, démarre avec
la machine (WantedBy=multi-user.target) et n'écrit que dans le dossier de
données. run.py les démarre, les arrête et les lit.
"""

import re

# Processus gunicorn de production. Chacun charge les modules et la base
# (TRYTOND_DATABASE_NAMES) avant de servir, et traite une requête à la
# fois : deux tiennent dans la RAM minimale de la VM.
GUNICORN_WORKERS = 2
# Secondes avant que gunicorn tue un processus muet : plus que le
# chargement de la base au démarrage, et que [request] timeout (60 s) de
# trytond.
GUNICORN_TIMEOUT = 120


def unit_name(instance):
    """Unité systemd --user de l'instance de développement `instance`."""
    return f"erplibre-tryton-{instance}.service"


def prod_unit_names(instance):
    """(serveur, cron, worker) : les unités système de l'instance de
    production `instance`, le serveur d'abord."""
    base = f"erplibre-tryton-{instance}"
    return f"{base}.service", f"{base}-cron.service", f"{base}-worker.service"


def render_user_unit(instance, venv, config, log):
    """Unité systemd --user qui lance le serveur trytond de l'instance.

    Restart=on-failure relance le serveur, au démarrage compris : une unité
    utilisateur ne peut pas s'ordonner après postgresql.service, qui vit
    dans le gestionnaire du système. La sortie va dans `log`, que run.py
    logs relit sans dépendre du journal persistant. Lève ValueError pour un
    chemin à espace, qu'une ligne ExecStart couperait.
    """
    _no_space(venv, config, log)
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


def _no_space(*paths):
    for path in paths:
        if re.search(r"\s", path):
            raise ValueError(f"path with whitespace: {path!r}")


def _system_unit(description, user, data, environment, exec_start):
    """Une unité système : sous `user`, après PostgreSQL, confinée en
    écriture à `data`, relancée sur échec."""
    env = "".join(f"Environment={line}\n" for line in environment)
    return (
        "[Unit]\n"
        f"Description={description}\n"
        "Wants=postgresql.service\n"
        "After=network-online.target postgresql.service\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"User={user}\n"
        f"Group={user}\n"
        f"{env}"
        f"WorkingDirectory={data}\n"
        f"ExecStart={exec_start}\n"
        "Restart=on-failure\n"
        "RestartSec=5\n"
        "NoNewPrivileges=yes\n"
        "ProtectSystem=strict\n"
        "ProtectHome=yes\n"
        "PrivateTmp=yes\n"
        f"ReadWritePaths={data}\n"
        "\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def render_prod_units(instance, user, venv, config, data, db, host, port):
    """{nom d'unité: texte} des trois unités de production de l'instance.

    Le serveur lance gunicorn sur `host`:`port` ; TRYTOND_CONFIG lui donne
    trytond.conf, TRYTOND_DATABASE_NAMES lui fait charger la base `db`
    avant de servir. --no-control-socket : sans lui, gunicorn ouvre une
    socket de contrôle sous $HOME ou $XDG_RUNTIME_DIR, hors du seul
    dossier où l'unité écrit. trytond-cron et trytond-worker ne prennent
    qu'un processus (-n 1) chacun. Lève ValueError pour un chemin à
    espace, qu'une ligne ExecStart couperait.
    """
    _no_space(venv, config, data)
    server, cron, worker = prod_unit_names(instance)
    gunicorn = (
        f"{venv}/bin/gunicorn --no-control-socket"
        f" --workers {GUNICORN_WORKERS} --bind {host}:{port}"
        f" --timeout {GUNICORN_TIMEOUT} --access-logfile -"
        " trytond.application:app"
    )
    return {
        server: _system_unit(
            f"Tryton server (gunicorn), instance {instance} (ERPLibre)",
            user,
            data,
            (f"TRYTOND_CONFIG={config}", f"TRYTOND_DATABASE_NAMES={db}"),
            gunicorn,
        ),
        cron: _system_unit(
            f"Tryton scheduled tasks, instance {instance} (ERPLibre)",
            user,
            data,
            (),
            f"{venv}/bin/trytond-cron -c {config} -d {db} -n 1",
        ),
        worker: _system_unit(
            f"Tryton task queue worker, instance {instance} (ERPLibre)",
            user,
            data,
            (),
            f"{venv}/bin/trytond-worker -c {config} -d {db} -n 1",
        ),
    }
