#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""VM ERPNext des formulaires de déploiement QEMU et Proxmox.

Le profil « ERPNext » installe, dans la VM, un bench frappe sur MariaDB,
sans Odoo : script/erpnext/install_native.py, lancé depuis le clone
ERPLibre de l'invité par le python3 du système. Aucun
« make install_os » : l'installateur apporte ses paquets, uv et le Python
de la série, nvm et Node, yarn et frappe-bench, à des versions épinglées
par conf/supported_version_erpnext.json, comme frappe, erpnext et chaque
application optionnelle, épinglées par étiquette et commit.

En développement, « bench start » tourne dans une unité systemd --user que
linger relance au démarrage. Son serveur web écoute sur toutes les
interfaces de la VM au port 8000, débogueur Werkzeug compris
(frappe.app.serve : run_simple("0.0.0.0")), et son serveur socketio de
même au port 9000 ; le suivi sonde le site et l'ouvre par 127.0.0.1, dans
un tunnel SSH. Le client de frappe sous « bench start » joint socketio
sur le port 9000 de l'hôte de la page : le tunnel du suivi n'y mène pas,
le bureau s'y ouvre sans mises à jour en temps réel, et web_note le dit
avant d'ouvrir la page.

En production, le clone vit dans /opt/erplibre et l'installateur reçoit
--mode prod (prod_cmd) : gunicorn, socketio, deux ouvriers, le
planificateur et les deux redis du bench en services du système, sous un
compte à l'instance. Les quatre modes d'accès web d'access.py s'y
offrent : nginx devant gunicorn, lié à 127.0.0.1, qui sert lui-même
/assets et les fichiers publics depuis sites/ et mène /socket.io au
serveur socketio, tenu sur la boucle locale (--web proxy) ; ou gunicorn
seul sur toutes les interfaces au port 8000, qui sert /assets et /files
(--web direct). En accès direct, le client de production demande
/socket.io à l'origine de la page, que gunicorn ne sert pas : le bureau
n'a de temps réel par aucune voie, et web_note le dit. Le suivi sonde
gunicorn sur la boucle locale de la VM, qui sert le site à toute
adresse.

Les applications optionnelles hrms, crm et payments sont des app_options :
une case chacune, décochées par défaut, et la commande de la version les
passe à l'installateur par --apps, dans l'ordre de
lib_erpnext.OPTIONAL_APPS ; parse_cmd du registre reconnaît chaque
combinaison.

Hors ligne, chaque téléchargement de l'installateur est un GET HTTPS que le
cache de téléchargement garde et rejoue, et chaque clone git passe par son
miroir : la spec n'est pas refusée. offline_files nomme les archives que le
cache doit déjà détenir, offline_repos les dépôts dont il doit tenir le
miroir, pour que le pré-vol le dise avant de déployer.
"""

import functools
import json
import sys
from pathlib import Path

from script.erpnext import lib_erpnext
from script.todo.qemu_erp import (
    APP_ERPNEXT,
    AppOption,
    ErpApp,
    ErpVersion,
    access,
    odoo_actions_refusal,
    secrets_credentials_cmd,
    t,
)

# La racine du dépôt, quel que soit le répertoire courant.
RACINE = Path(__file__).resolve().parents[3]
INSTANCE = "erpnext"
# Port du serveur web du bench dans l'invité, ouvert sur toutes ses
# interfaces ; le suivi l'atteint par un tunnel SSH vers 127.0.0.1, ouvert
# sur TUNNEL_PORT de l'hôte. Tryton écoute aussi sur 8000 dans sa propre
# VM : le port du tunnel, lui, désigne un seul ERP. SOCKETIO_PORT est celui
# du serveur socketio du bench : sur toutes les interfaces en
# développement, sur la seule boucle locale en production.
PORT = lib_erpnext.DEFAULT_PORT
TUNNEL_PORT = 18800
SOCKETIO_PORT = lib_erpnext.BASE_PORTS["socketio_port"]
ADMIN_LOGIN = lib_erpnext.ADMIN_LOGIN
# Le fichier de l'invité qui garde le mot de passe de l'administrateur,
# dans le dossier d'état de l'instance (install_native.state_dir).
# Le compte qui installe le garde en développement comme en production.
SECRETS_FILE = f"$HOME/.local/share/ERPLibre/erpnext/{INSTANCE}/secrets.env"
PYTHON = lib_erpnext.PYTHON
# Clone ERPLibre d'une VM de production, où vit le registre des instances.
PROD_EL_DIR = "/opt/erplibre"
# Le site nginx d'ERPNext : son gabarit, gunicorn sur PORT, socketio sur
# SOCKETIO_PORT, le dossier sites/ du bench de production et son site.
NGINX_SITE_ARGS = (
    f"--erp erpnext --default_port_http {PORT}"
    f" --default_port_websocket {SOCKETIO_PORT}"
    f" --sites_path {lib_erpnext.prod_layout(INSTANCE)['sites']}"
    f" --frappe_site {lib_erpnext.site_name(INSTANCE)}"
)
# Ce que la sonde de nginx demande : frappe.ping, ouvert aux invités.
NGINX_PROBE_PATH = "/api/method/ping"

# Clés i18n : l'appelant les traduit par t().
PROFILE_LABEL = "ERPNext %s (MariaDB)"

# Les applications optionnelles, dans l'ordre de lib_erpnext.OPTIONAL_APPS,
# celui où l'installateur les pose.
APP_OPTIONS = (
    AppOption("hrms", "HRMS", "human resources and payroll"),
    AppOption("crm", "CRM", "Frappe CRM, leads and deals"),
    AppOption("payments", "Payments", "online payment gateways"),
)

# RAM minimale de la VM, à laquelle raise_app_ram relève une VM plus
# petite : les 4 Go que frappe_docker demande d'accorder à son
# environnement de développement, dont « bench build » est le pic. La
# production construit les mêmes ressources une fois, puis tient deux
# processus gunicorn, deux ouvriers, le planificateur et socketio ; frappe
# ne publie aucun minimum pour l'ensemble. L'installateur avertit encore
# sous lib_erpnext.RAM_RECOMMENDED_MB.
MIN_RAM_MB = lib_erpnext.RAM_MIN_MB

# Disque ajouté à la marge d'ERPLibre : le bench (clones de frappe,
# d'erpnext et des applications, node_modules, venv), le Python d'uv, Node,
# Chromium et la base MariaDB ; en production s'y ajoutent les ressources
# construites par « bench build --production » et les paquets que uv copie
# de son cache au lieu de les lier (UV_LINK_MODE=copy). Estimation, à
# mesurer.
EXTRA_DISK_GB = 15


def install_cmd(series, web=None, apps=()):
    """La commande du profil de la série `series`, lancée depuis le clone
    ERPLibre de l'invité ; `apps`, des clés d'APP_OPTIONS, ajoute
    « --apps » dans l'ordre reçu.

    `web`, un mode de lib_erpnext.WEB_MODES, en fait celle de la
    production ; toute autre valeur que None lève ValueError plutôt que de
    rendre une commande que l'installateur refuserait.

    L'installateur ne demande que le python3 du système. --yes évite la
    confirmation des paquets, qui bloquerait sous « ssh -n » ; -u rend sa
    sortie au journal du suivi au fil de l'eau. Le mot de passe de
    l'administrateur est généré dans l'invité et n'y quitte pas
    secrets.env. run.py start démarre l'unité systemd --user, ou les
    services de production, et rend la main quand le site répond.
    """
    if web is not None and web not in lib_erpnext.WEB_MODES:
        raise ValueError(f"ERPNext: unknown production web mode {web!r}")
    choisies = f" --apps {','.join(apps)}" if apps else ""
    prod = f" --mode prod --web {web}" if web else ""
    return (
        f"{PYTHON} -u script/erpnext/install_native.py --instance {INSTANCE}"
        f" --port {PORT} --series {series}{choisies}{prod} --yes"
        f" && {PYTHON} script/erpnext/run.py start --instance {INSTANCE}"
    )


@functools.lru_cache(maxsize=1)
def _pins():
    """{série: épinglage à plat (lib_erpnext.parse_pin)} des séries
    valides, et la série par défaut, lus une fois.

    Un fichier illisible rend ({}, "") et le dit une fois sur stderr : sans
    lui, ERPNext disparaîtrait du sélecteur sans raison visible. Une série
    que parse_pin refuse est écartée de même, et nommée."""
    chemin = RACINE / lib_erpnext.PIN_JSON
    try:
        data = json.loads(chemin.read_text(encoding="utf-8"))
        series = list((data.get("series") or {}).keys())
        defaut = data.get("default") or ""
    except (OSError, ValueError, AttributeError) as e:
        print(
            t("%s unreadable (%s): ERPNext is not offered.")
            % (lib_erpnext.PIN_JSON, str(e) or type(e).__name__),
            file=sys.stderr,
        )
        return {}, ""
    pins = {}
    for serie in series:
        try:
            pins[serie] = lib_erpnext.parse_pin(data, serie)
        except lib_erpnext.PinError as e:
            print(t("ERPNext series not offered: %s") % e, file=sys.stderr)
    return pins, defaut


def versions():
    """Une version par série valide de l'épinglage, dans l'ordre du
    fichier ; celle de « default » est le défaut du sélecteur."""
    pins, defaut = _pins()
    return tuple(
        ErpVersion(
            key=serie,
            label=serie,
            cmd=install_cmd(serie),
            profile_label=t(PROFILE_LABEL) % serie,
            default=serie == defaut,
        )
        for serie in pins
    )


def prod_cmd(cmd, mode):
    """La commande de production qui remplace `cmd`, la commande d'une
    version et de ses applications optionnelles, pour le mode d'accès web
    `mode` : gunicorn derrière nginx pour un mode nginx, sur toutes les
    interfaces pour access.DIRECT. Rend `cmd` telle quelle quand elle n'est
    celle d'aucune version."""
    trouve = APP.parse_cmd(cmd)
    if trouve is None:
        return cmd
    series, apps = trouve
    m = access.get(mode)
    web = (
        lib_erpnext.WEB_PROXY
        if m is not None and m.nginx
        else lib_erpnext.WEB_DIRECT
    )
    return install_cmd(series, web, apps)


def options_cmd(series, apps):
    """La commande de la série `series` qui installe aussi les
    applications `apps`, un tuple de clés d'APP_OPTIONS dans leur ordre."""
    return install_cmd(series, apps=apps)


def distro_refusal(distro, version="", arch=""):
    """La raison traduite du refus de `distro`, `version`, `arch` (clés du
    catalogue DISTROS et architecture générique amd64, arm64, s390x), ou
    une chaîne vide.

    Une version vide n'est pas jugée : seul le système et l'architecture le
    sont, et install_native.py juge la version dans l'invité avant toute
    action. Une architecture vide vaut amd64, celle du catalogue par
    défaut."""
    bornes = lib_erpnext.SUPPORTED_SYSTEMS.get(distro or "")
    if not version and bornes:
        version = ".".join(str(p) for p in bornes[0])
    ok, raison = lib_erpnext.system_support(
        distro or "", version, arch or "amd64"
    )
    return "" if ok else lib_erpnext.refusal_text(raison, t)


def _cd(el_dir):
    """Shell qui se place dans le clone ERPLibre de l'invité : `el_dir`,
    celui du développement, sinon PROD_EL_DIR, celui de la production ;
    sort en 1 sans l'un ni l'autre. Le tilde d'`el_dir` s'étend : il n'est
    pas cité."""
    return f"cd {el_dir} 2>/dev/null || cd {PROD_EL_DIR} || exit 1; "


def restart_cmd(el_dir):
    """Relance l'instance depuis le clone de l'invité (_cd).

    Sans clone, la commande échoue sans rien lancer. run.py restart passe
    par systemctl restart, --user en développement, sudo pour les sept
    services de production : de nouveaux processus même quand le site
    répond déjà, et l'instance survit à la fin de la session SSH. La
    commande rend 0 quand le site répond ensuite."""
    return (
        _cd(el_dir)
        + f"{PYTHON} script/erpnext/run.py restart --instance {INSTANCE}"
    )


# Affiche l'identifiant et le mot de passe de l'administrateur, lus dans
# SECRETS_FILE.
credentials_cmd = secrets_credentials_cmd("ERPNext", SECRETS_FILE, ADMIN_LOGIN)

# Une VM ERPNext n'a ni base Odoo à restaurer ni dépendances Python d'Odoo
# à mettre à jour ; la mise à jour « git » se refuse par erplibre_venv.
action_refusal = odoo_actions_refusal("ERPNext")


def web_hint(ssh, el_dir):
    """Les lignes qui disent où vérifier l'instance quand le navigateur
    sort en erreur : `ssh` entre dans la VM, `el_dir` est son clone."""
    return [
        t("ERPNext does not answer in the VM. Check it there:"),
        f"   {ssh} '{_cd(el_dir)}{PYTHON} script/erpnext/run.py status'",
    ]


def web_note(ip, prod=False):
    """Les lignes affichées avant d'ouvrir le site par le tunnel du suivi
    d'une VM d'adresse `ip`, de production si `prod` : le bureau y perd le
    temps réel. En développement, l'adresse directe et le tunnel du guide
    de connexion le donnent ; en production sans nginx, aucune voie ne le
    donne, faute de /socket.io servi à l'origine de la page."""
    if prod:
        return [
            t(
                "Without nginx the ERPNext desk has no real-time updates:"
                " gunicorn does not serve /socket.io."
            ),
            t("Real-time updates need an nginx web access mode."),
        ]
    return [
        t(
            "Through this tunnel the ERPNext desk has no real-time updates:"
            " socketio listens on port %d of the VM."
        )
        % SOCKETIO_PORT,
        t(
            "With them: http://%s:%d on a private network, or the tunnel"
            " ssh -L %d -L %d of the login guide."
        )
        % (ip, PORT, PORT, SOCKETIO_PORT),
    ]


def _pin(version):
    """L'épinglage de la série `version`, de la série par défaut quand elle
    est vide ; None quand il est illisible ou ne la porte pas."""
    pins, defaut = _pins()
    return pins.get(version or defaut)


def offline_files(version=""):
    """Les fragments d'URL des archives épinglées de la série `version`
    (la série par défaut quand elle est vide) que le cache doit avoir
    servies pour qu'une VM hors ligne s'installe : uv, nvm.sh, la roue de
    frappe-bench, l'archive de yarn, et chaque dépendance yarn qu'il
    télécharge par codeload.github.com. Le reste (Python d'uv, Node,
    Chromium, dépendances PyPI et npm) se résout par des index que seul un
    déploiement en ligne remplit, et que le journal des manques nomme après
    une coupure. Vide quand l'épinglage est illisible ou ne porte pas la
    série."""
    pin = _pin(version)
    if not pin:
        return ()
    archives = tuple(
        "/" + url.split("://", 1)[1].split("/", 1)[1]
        for url in lib_erpnext.tarball_urls(pin)
    )
    return (
        f"/{pin['uv_version']}/uv-x86_64-unknown-linux-gnu.tar.gz",
        f"/nvm/{pin['nvm_version']}/nvm.sh",
        f"/frappe_bench-{pin['bench']}-",
        f"/yarn-{pin['yarn']}.tgz",
        *archives,
    )


def offline_repos(version="", options=()):
    """Les URL des dépôts git que l'installation de la série `version` (la
    série par défaut quand elle est vide) clone avec les applications
    `options` (ErpApp.chosen_options) : frappe, erpnext, ces applications
    et leurs dépendances git (lib_erpnext.git_repositories). Vide quand
    l'épinglage est illisible ou ne porte pas la série."""
    pin = _pin(version)
    if not pin:
        return ()
    apps = APP.chosen_options(options)
    return tuple(lib_erpnext.git_repositories(pin, apps))


APP = ErpApp(
    key=APP_ERPNEXT,
    name="ERPNext",
    port=PORT,
    tunnel_port=TUNNEL_PORT,
    restart_button="Restart ERPNext",
    restart_title="Restarting ERPNext",
    distro_refusal=distro_refusal,
    guest_probe=True,
    restart_cmd=restart_cmd,
    credentials_cmd=credentials_cmd,
    credentials_button="Show the ERPNext login and password",
    credentials_title="ERPNext login",
    action_refusal=action_refusal,
    web_hint=web_hint,
    web_note=web_note,
    versions=versions,
    access_modes=access.ALL_KEYS,
    prod_cmd=prod_cmd,
    nginx_site_args=NGINX_SITE_ARGS,
    nginx_probe_path=NGINX_PROBE_PATH,
    offline_files=offline_files,
    offline_repos=offline_repos,
    min_ram_mb=MIN_RAM_MB,
    extra_disk_gb=EXTRA_DISK_GB,
    app_options=APP_OPTIONS,
    options_cmd=options_cmd,
    # L'installateur ne demande que le python3 du système : ni
    # .venv.erplibre, ni dépôt d'addons Odoo.
    erplibre_venv=False,
    clones_addons=False,
)
