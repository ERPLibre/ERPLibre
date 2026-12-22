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

from script.erp_common import prod as common_prod

# Processus gunicorn de production. Chacun charge les modules et la base
# (TRYTOND_DATABASE_NAMES) avant de servir : deux tiennent dans la RAM
# minimale de la VM. Derrière nginx, qui lit la requête entière avant de la
# transmettre, chacun traite une requête à la fois (ouvrier sync).
GUNICORN_WORKERS = 2
# Ouvrier de gunicorn sur une adresse joignable d'ailleurs que la boucle
# locale (--web direct), sans mandataire qui tamponne : gthread et ses fils.
# L'ouvrier sync y reste bloqué sur un client lent à envoyer sa requête ;
# gthread (gunicorn 27) rend au sélecteur une connexion NOUVELLE qui
# n'envoie rien dans les 5 s et sert les autres sur ses fils. Une
# connexion qui a envoyé ses premiers octets et fait traîner le reste de
# sa requête tient encore un fil sans échéance, et --timeout ne le reprend
# pas : le fil principal continue de signaler le processus vivant. Seul
# --web proxy, où nginx lit la requête entière, en protège pleinement.
# L'application WSGI de trytond tient des fils : son serveur werkzeug en
# sert un par requête.
GUNICORN_DIRECT_CLASS = "gthread"
GUNICORN_DIRECT_THREADS = 4
# Adresses de liaison où seul l'hôte lui-même joint gunicorn.
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")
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
    return common_prod.render_system_unit(
        description,
        user,
        data,
        exec_start,
        wants=("postgresql.service",),
        after=("postgresql.service",),
        environment=environment,
        read_write=(data,),
    )


def render_prod_units(instance, user, venv, config, data, db, host, port):
    """{nom d'unité: texte} des trois unités de production de l'instance.

    Le serveur lance gunicorn sur `host`:`port` ; TRYTOND_CONFIG lui donne
    trytond.conf, TRYTOND_DATABASE_NAMES lui fait charger la base `db`
    avant de servir. --no-control-socket : sans lui, gunicorn ouvre une
    socket de contrôle sous $HOME ou $XDG_RUNTIME_DIR, hors du seul
    dossier où l'unité écrit. trytond-cron et trytond-worker ne prennent
    qu'un processus (-n 1) chacun. Un `host` hors de LOOPBACK_HOSTS sert
    les clients sans mandataire : gunicorn y prend GUNICORN_DIRECT_CLASS
    et ses fils. Lève ValueError pour un chemin à espace, qu'une ligne
    ExecStart couperait.
    """
    _no_space(venv, config, data)
    server, cron, worker = prod_unit_names(instance)
    fils = (
        ""
        if host in LOOPBACK_HOSTS
        else f" --worker-class {GUNICORN_DIRECT_CLASS}"
        f" --threads {GUNICORN_DIRECT_THREADS}"
    )
    gunicorn = (
        f"{venv}/bin/gunicorn --no-control-socket"
        f" --workers {GUNICORN_WORKERS}{fils} --bind {host}:{port}"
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
