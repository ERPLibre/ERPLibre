#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Unités systemd d'une instance ERPNext.

Rendu pur. Le serveur de développement est « bench start » : honcho lance
les processus du Procfile du bench (les deux redis, le serveur web, le
serveur socketio, l'observateur des ressources, le planificateur et un
ouvrier) et les arrête tous dès que l'un sort. Il tourne sous le compte du
développeur, dans le gestionnaire systemd de ce compte ; linger, posé par
l'installateur, démarre ce gestionnaire avec la machine, et l'unité avec
lui (WantedBy=default.target).

En production, sept unités du système tournent sous le compte de
l'instance, à la place du supervisor que « bench setup production »
poserait, avec les commandes de son gabarit (bench/config/templates/
supervisor.conf de frappe-bench) : gunicorn, qui sert l'application WSGI
de frappe ; le serveur socketio de frappe sous Node
(apps/frappe/socketio.js), tenu sur la boucle locale ; deux ouvriers rq,
« short,default » et « long,default,short » (la consommation multiple
des files de frappe 15 et suivants) ; le planificateur ; et les deux
redis du bench, lancés sur la configuration que « bench setup redis »
écrit dans config/, sur la boucle locale et aux ports de l'instance. Ces
redis-là plutôt que celui de la distribution : chaque instance garde les
siens, à ses ports, avec le cache borné et sans persistance que
frappe-bench règle, comme en développement. Les unités de frappe
démarrent après MariaDB et ces deux redis ; toutes démarrent avec la
machine (WantedBy=multi-user.target) et n'écrivent que dans le bench et
le dossier personnel du compte.
"""

import re

from script.erp_common import prod as common_prod

# gunicorn de production : les processus et fils de frappe_docker
# (GUNICORN_WORKERS=2, GUNICORN_THREADS=4, worker-class gthread), qui
# tiennent dans la RAM minimale de la VM ; le délai, le délai d'arrêt et le
# recyclage des processus de frappe-bench (http_timeout 120,
# --graceful-timeout 30, gunicorn_max_requests 5000, gigue de 10 %).
#
# Le cookie de session porte Secure quand la requête est en https pour
# frappe (CookieManager.set_cookie : request.scheme). gunicorn (le fork de
# frappe) en croit le X-Forwarded-Proto de nginx parce qu'il vient de
# 127.0.0.1, l'une des forwarded_allow_ips par défaut (« 127.0.0.1,::1 ») :
# la commande ne la change pas, l'unité ne pose pas FORWARDED_ALLOW_IPS.
GUNICORN_WORKERS = 2
GUNICORN_THREADS = 4
# Option de gunicorn sur une adresse joignable d'ailleurs que la boucle
# locale (--web direct), sans mandataire qui tamponne. Le gthread du fork
# de frappe confie une connexion à un fil dès son acceptation, et ce fil
# attend la requête sans délai : quatre clients muets par processus
# arrêtent le site. --enable-adaptive-queueing (fork de frappe, fils >= 2,
# sans TLS) tient la connexion dans le sélecteur jusqu'à ce que sa ligne de
# requête soit arrivée et ferme au bout du keepalive celle qui n'arrive pas
# ; les fils se partagent alors en une voie rapide et une voie lente. Un
# client qui fait traîner ses en-têtes ou son corps après la ligne de
# requête tient encore un fil : seul --web proxy, où nginx lit la requête
# entière, en protège pleinement.
GUNICORN_DIRECT_OPTION = "--enable-adaptive-queueing"
# Adresses de liaison où seul l'hôte lui-même joint gunicorn.
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")
GUNICORN_TIMEOUT = 120
GUNICORN_GRACEFUL = 30
GUNICORN_MAX_REQUESTS = 5000
GUNICORN_JITTER = 500
# Secondes que systemd laisse à gunicorn pour s'arrêter, plus que son délai
# d'arrêt (stopwaitsecs=40 de frappe-bench).
WEB_STOP_SEC = 40

# Module WSGI que gunicorn charge depuis le dossier config/ du bench
# (render_wsgi).
WSGI_MODULE = "erplibre_wsgi"

# (suffixe de l'unité, files consommées, secondes laissées à un travail en
# cours à l'arrêt) des ouvriers rq, d'après les programmes short-worker et
# long-worker de frappe-bench (stopwaitsecs 360 et 1560).
#
# L'arrêt d'un ouvrier est un arrêt à chaud : rq (2.6.1, que frappe épingle)
# fait exécuter chaque travail par un processus fils, le « work horse », qui
# garde le SIGTERM par défaut (Worker.setup_work_horse_signals) et meurt
# donc au premier qu'il reçoit ; le processus principal, lui, reçoit son
# premier SIGTERM comme une demande d'arrêt qui attend la fin du travail en
# cours (Worker.request_stop), et seulement le second comme un arrêt à
# froid. Le KillMode=control-group par défaut de systemd enverrait SIGTERM
# aux deux et tuerait le travail. STOP_MODE le réserve au processus
# principal et n'envoie SIGKILL au reste du groupe qu'à l'échéance de
# TimeoutStopSec : la sémantique du supervisor de frappe-bench, sans
# stopasgroup et avec killasgroup=true.
WORKERS = (
    ("worker-short", "short,default", 360),
    ("worker-long", "long,default,short", 1560),
)

# Mode d'arrêt des unités de gunicorn et des ouvriers (voir WORKERS) :
# SIGTERM au seul processus principal, SIGKILL au groupe après
# TimeoutStopSec. Le maître de gunicorn arrête alors ses processus dans son
# délai d'arrêt (--graceful-timeout), comme sous le supervisor de
# frappe-bench.
STOP_MODE = "KillMode=mixed"

# Lignes de l'unité socketio qui la tiennent sur la boucle locale :
# socketio.js de frappe écoute sur toutes les interfaces (server.listen du
# seul port), et ces filtres IP de systemd (eBPF des cgroups v2) écartent
# tout paquet venu d'ailleurs ou destiné ailleurs que 127.0.0.0/8 et ::1.
# nginx l'atteint par 127.0.0.1 ; ses propres connexions, à ses redis et à
# gunicorn (webserver_host 127.0.0.1), restent sur la boucle. Sans eBPF des
# cgroups, systemd ignore ces lignes et le port reste ouvert.
SOCKETIO_LOOPBACK = ("IPAddressDeny=any", "IPAddressAllow=localhost")

# redis-server du paquet redis-server de Debian 13 et d'Ubuntu 24.04.
REDIS_SERVER = "/usr/bin/redis-server"
REDIS_CONFS = (
    ("redis-cache", "redis_cache.conf"),
    ("redis-queue", "redis_queue.conf"),
)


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


def prod_unit_names(instance):
    """Les sept unités système de l'instance de production `instance` : le
    serveur web d'abord, puis socketio, les deux ouvriers, le planificateur
    et les deux redis (redis_unit_names)."""
    base = f"erplibre-erpnext-{instance}"
    frappe = [f"{base}.service", f"{base}-socketio.service"]
    frappe += [f"{base}-{suffix}.service" for suffix, _q, _s in WORKERS]
    frappe.append(f"{base}-schedule.service")
    return (*frappe, *redis_unit_names(instance))


def redis_unit_names(instance):
    """(cache, file) : les unités des deux redis de l'instance."""
    base = f"erplibre-erpnext-{instance}"
    return tuple(f"{base}-{suffix}.service" for suffix, _c in REDIS_CONFS)


def render_wsgi(site, statics):
    """Texte du module WSGI_MODULE que gunicorn charge.

    Il désigne `site` à frappe.app pour toute requête, comme le serveur de
    développement de frappe le fait (frappe.app.serve, _site) : le bench ne
    porte qu'un site, qui répond alors à l'adresse de la VM, à un tunnel et
    à la sonde du suivi, et non au seul nom que l'en-tête
    X-Frappe-Site-Name ou Host porterait. `statics` enveloppe
    l'application de frappe.app.application_with_statics, qui sert /assets
    et /files depuis sites/ : en accès direct, aucun nginx ne les sert.
    Lève ValueError pour un nom de site hors de [A-Za-z0-9._-].
    """
    if not re.fullmatch(r"[A-Za-z0-9._-]+", site or ""):
        raise ValueError(f"bad site name {site!r}")
    app = (
        "frappe.app.application_with_statics()"
        if statics
        else "frappe.app.application"
    )
    return (
        "# ERPLibre : application WSGI de frappe pour gunicorn.\n"
        "import frappe.app\n"
        "\n"
        f'frappe.app._site = "{site}"\n'
        f"application = {app}\n"
    )


def render_prod_units(instance, user, bench, node, path, home, host, port):
    """{nom d'unité: texte} des sept unités de production de l'instance.

    `bench` est le bench, `node` le binaire de Node, `path` le PATH des
    services (Node, uv, frappe-bench, système), `home` le dossier personnel
    du compte `user`. gunicorn écoute sur `host`:`port` et charge
    WSGI_MODULE depuis config/ ; socketio n'échange que sur la boucle
    locale (SOCKETIO_LOOPBACK), quel que soit `host` ; les ouvriers et le
    planificateur passent par frappe.utils.bench_helper depuis sites/,
    comme « bench worker » et « bench schedule ». gunicorn et les ouvriers
    s'arrêtent à chaud (STOP_MODE), dans leur TimeoutStopSec. Un `host`
    hors de LOOPBACK_HOSTS sert les clients sans mandataire : gunicorn y
    prend GUNICORN_DIRECT_OPTION. Lève ValueError pour un chemin à espace.
    """
    common_prod.no_space(bench, node, path, home)
    sites = f"{bench}/sites"
    python = f"{bench}/env/bin/python"
    names = prod_unit_names(instance)
    web, socketio = names[0], names[1]
    workers = names[2 : 2 + len(WORKERS)]
    schedule = names[2 + len(WORKERS)]
    redis = redis_unit_names(instance)
    deps = ("mariadb.service", *redis)
    env = (f"PATH={path}", f"HOME={home}")
    rw = (bench, home)

    def frappe_unit(description, workdir, exec_start, extra=()):
        return common_prod.render_system_unit(
            f"{description}, instance {instance} (ERPLibre)",
            user,
            workdir,
            exec_start,
            wants=deps,
            after=deps,
            environment=env,
            read_write=rw,
            extra=extra,
        )

    direct = "" if host in LOOPBACK_HOSTS else f" {GUNICORN_DIRECT_OPTION}"
    gunicorn = (
        f"{bench}/env/bin/gunicorn --chdir {sites}"
        f" --pythonpath {bench}/config --bind {host}:{port}"
        f" --workers {GUNICORN_WORKERS} --threads {GUNICORN_THREADS}"
        " --worker-class gthread --worker-tmp-dir /dev/shm"
        f"{direct} --timeout {GUNICORN_TIMEOUT}"
        f" --graceful-timeout {GUNICORN_GRACEFUL}"
        f" --max-requests {GUNICORN_MAX_REQUESTS}"
        f" --max-requests-jitter {GUNICORN_JITTER}"
        f" --preload --access-logfile - {WSGI_MODULE}:application"
    )
    helper = f"{python} -m frappe.utils.bench_helper frappe"
    texts = {
        web: frappe_unit(
            "ERPNext web server (gunicorn)",
            sites,
            gunicorn,
            (STOP_MODE, f"TimeoutStopSec={WEB_STOP_SEC}"),
        ),
        socketio: frappe_unit(
            "ERPNext realtime server (socketio)",
            bench,
            f"{node} {bench}/apps/frappe/socketio.js",
            SOCKETIO_LOOPBACK,
        ),
    }
    for unit, (_suffix, queues, stop) in zip(workers, WORKERS):
        texts[unit] = frappe_unit(
            f"ERPNext background worker ({queues})",
            sites,
            f"{helper} worker --queue {queues}",
            (STOP_MODE, f"TimeoutStopSec={stop}"),
        )
    texts[schedule] = frappe_unit(
        "ERPNext scheduler", sites, f"{helper} schedule"
    )
    texts.update(render_redis_units(instance, user, bench))
    return texts


def render_redis_units(instance, user, bench):
    """{nom d'unité: texte} des deux redis de l'instance, lancés sur
    config/redis_cache.conf et config/redis_queue.conf du bench, qui
    écrivent leur pid et leur sauvegarde dans config/pids."""
    common_prod.no_space(bench)
    texts = {}
    for unit, (suffix, conf) in zip(redis_unit_names(instance), REDIS_CONFS):
        texts[unit] = common_prod.render_system_unit(
            f"ERPNext {suffix}, instance {instance} (ERPLibre)",
            user,
            f"{bench}/sites",
            f"{REDIS_SERVER} {bench}/config/{conf}",
            read_write=(f"{bench}/config/pids",),
        )
    return texts
