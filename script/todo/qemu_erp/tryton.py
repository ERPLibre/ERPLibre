#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""VM Tryton des formulaires de déploiement QEMU et Proxmox.

Le profil « Tryton » installe, dans la VM, une instance native sur
PostgreSQL, sans Odoo : script/tryton/install_native.py, lancé depuis le
clone ERPLibre de l'invité par le python3 du système. Aucun « make
install_os » : l'installateur apporte ses paquets, uv, son Python, nvm et
Node, à des versions épinglées par conf/supported_version_tryton.json.

En développement, le serveur trytond tourne dans une unité systemd --user
sur 127.0.0.1. En production, le clone vit dans /opt/erplibre et
l'installateur reçoit --mode prod (prod_cmd) : gunicorn, trytond-cron et
trytond-worker en services du système, sous un compte à l'instance. Les
quatre modes d'accès web d'access.py s'y offrent : nginx devant gunicorn,
lié à 127.0.0.1 et qui lit les X-Forwarded-* (--web proxy), ou gunicorn
seul sur toutes les interfaces au port 8000 (--web direct).

Ce module en tient la partie pure : une version offerte par série de cet
épinglage, la commande de chacune, reconnue par égalité, et sa forme de
production ; le refus d'un système, jugé par lib_tryton.system_support sur
le système, sa version et son architecture ; la commande qui relance
l'instance et celle qui en affiche l'identifiant ; les actions du suivi
qu'une VM Tryton refuse ; la RAM minimale de la VM. APP est son
descripteur dans le registre script.todo.qemu_erp.

Hors ligne, chaque téléchargement de l'installateur est un GET HTTPS que le
cache de téléchargement garde et rejoue : la spec n'est pas refusée, et
offline_files nomme ce que le cache doit déjà détenir pour que le pré-vol le
dise avant de déployer.
"""

import functools
import json
import sys
from pathlib import Path

from script.todo.qemu_erp import (
    APP_TRYTON,
    ErpApp,
    ErpVersion,
    access,
    odoo_actions_refusal,
    secrets_credentials_cmd,
    t,
)
from script.tryton import lib_tryton

# La racine du dépôt, quel que soit le répertoire courant.
RACINE = Path(__file__).resolve().parents[3]
INSTANCE = "tryton"
# Port du serveur trytond dans l'invité, sur 127.0.0.1 sauf en production
# directe ; le suivi l'atteint par un tunnel SSH ouvert sur TUNNEL_PORT de
# l'hôte.
PORT = lib_tryton.DEFAULT_PORT
TUNNEL_PORT = 18000
ADMIN_LOGIN = lib_tryton.ADMIN_LOGIN
# Le fichier de l'invité qui garde le mot de passe admin généré, dans le
# dossier d'état du compte qui installe, en développement comme en
# production.
SECRETS_FILE = f"$HOME/.local/share/ERPLibre/tryton/{INSTANCE}/secrets.env"
PYTHON = lib_tryton.PYTHON
# Clone ERPLibre d'une VM de production, où vit le registre des instances.
PROD_EL_DIR = "/opt/erplibre"
# Le site nginx de Tryton : son gabarit, et gunicorn sur PORT.
NGINX_SITE_ARGS = f"--erp tryton --default_port_http {PORT}"

# Clés i18n : l'appelant les traduit par t().
PROFILE_LABEL = "Tryton %s (PostgreSQL)"


def install_cmd(series, web=None):
    """La commande du profil de la série `series`, lancée depuis le clone
    ERPLibre de l'invité ; `web`, un mode de lib_tryton.WEB_MODES, en fait
    celle de la production.

    L'installateur ne demande que le python3 du système. --yes évite la
    confirmation des paquets, qui bloquerait sous « ssh -n » ; -u rend sa
    sortie au journal du suivi au fil de l'eau. Le mot de passe admin est
    généré dans l'invité et n'y quitte pas secrets.env. run.py start démarre
    l'unité systemd --user, ou les services de production, que
    l'installateur a activés, et attend que sao réponde.
    """
    prod = f" --mode prod --web {web}" if web else ""
    return (
        f"{PYTHON} -u script/tryton/install_native.py --instance {INSTANCE}"
        f" --port {PORT} --series {series}{prod} --yes"
        f" && {PYTHON} script/tryton/run.py start --instance {INSTANCE}"
    )


def prod_cmd(cmd, mode):
    """La commande de production qui remplace `cmd`, la commande d'une
    version, pour le mode d'accès web `mode` : gunicorn derrière nginx pour
    un mode nginx, sur toutes les interfaces pour access.DIRECT. Rend `cmd`
    telle quelle quand elle n'est celle d'aucune version."""
    series = APP.version_for_cmd(cmd)
    if series is None:
        return cmd
    m = access.get(mode)
    web = (
        lib_tryton.WEB_PROXY
        if m is not None and m.nginx
        else lib_tryton.WEB_DIRECT
    )
    return install_cmd(series, web)


@functools.lru_cache(maxsize=1)
def _pins():
    """{série: épinglage à plat (lib_tryton.parse_pin)} des séries valides,
    et la série par défaut, lus une fois.

    Un fichier illisible rend ({}, "") et le dit une fois sur stderr : sans
    lui, Tryton disparaîtrait du sélecteur sans raison visible. Une série
    que parse_pin refuse est écartée de même, et nommée."""
    chemin = RACINE / lib_tryton.PIN_JSON
    try:
        data = json.loads(chemin.read_text(encoding="utf-8"))
        series = list((data.get("series") or {}).keys())
        defaut = data.get("default") or ""
    except (OSError, ValueError, AttributeError) as e:
        print(
            t("%s unreadable (%s): Tryton is not offered.")
            % (lib_tryton.PIN_JSON, str(e) or type(e).__name__),
            file=sys.stderr,
        )
        return {}, ""
    pins = {}
    for serie in series:
        try:
            pins[serie] = lib_tryton.parse_pin(data, serie)
        except lib_tryton.PinError as e:
            print(t("Tryton series not offered: %s") % e, file=sys.stderr)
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


def distro_refusal(distro, version="", arch=""):
    """La raison traduite du refus de `distro`, `version`, `arch` (clés du
    catalogue DISTROS et architecture générique amd64, arm64, s390x), ou
    une chaîne vide.

    Une version vide n'est pas jugée : seul le système et l'architecture le
    sont, et install_native.py juge la version dans l'invité avant toute
    action. Une architecture vide vaut amd64, celle du catalogue par
    défaut."""
    bornes = lib_tryton.SUPPORTED_SYSTEMS.get(distro or "")
    if not version and bornes:
        version = ".".join(str(p) for p in bornes[0])
    ok, raison = lib_tryton.system_support(
        distro or "", version, arch or "amd64"
    )
    return "" if ok else lib_tryton.refusal_text(raison, t)


def _cd(el_dir):
    """Shell qui se place dans le clone ERPLibre de l'invité : `el_dir`,
    celui du développement, sinon PROD_EL_DIR, celui de la production ;
    sort en 1 sans l'un ni l'autre. Le tilde d'`el_dir` s'étend : il n'est
    pas cité."""
    return f"cd {el_dir} 2>/dev/null || cd {PROD_EL_DIR} || exit 1; "


def restart_cmd(el_dir):
    """Relance l'instance depuis le clone de l'invité (_cd).

    Sans clone, la commande échoue sans rien lancer. run.py restart passe
    par systemctl restart, --user en développement, sudo pour les trois
    services de production : un nouveau processus principal même quand le
    serveur répond déjà, et l'instance survit à la fin de la session SSH.
    La commande rend 0 quand la page de sao répond ensuite."""
    return (
        _cd(el_dir)
        + f"{PYTHON} script/tryton/run.py restart --instance {INSTANCE}"
    )


# Affiche l'identifiant et le mot de passe admin, lus dans SECRETS_FILE.
credentials_cmd = secrets_credentials_cmd("Tryton", SECRETS_FILE, ADMIN_LOGIN)

# Une VM Tryton n'a ni base Odoo à restaurer ni dépendances Python d'Odoo à
# mettre à jour ; la mise à jour « git » se refuse par erplibre_venv.
action_refusal = odoo_actions_refusal("Tryton")


def web_hint(ssh, el_dir):
    """Les lignes qui disent où vérifier l'instance quand le navigateur
    sort en erreur : `ssh` entre dans la VM, `el_dir` est son clone."""
    return [
        t("Tryton does not answer in the VM. Check it there:"),
        f"   {ssh} '{_cd(el_dir)}{PYTHON} script/tryton/run.py status'",
    ]


def offline_files(version=""):
    """Les fragments d'URL des archives épinglées de la série `version`
    (la série par défaut quand elle est vide) que le cache doit avoir
    servies pour qu'une VM hors ligne s'installe : sao, uv, nvm.sh et la
    roue de trytond. Le reste (Python d'uv, Node, dépendances PyPI et npm)
    se résout par des index que seul un déploiement en ligne remplit, et
    que le journal des manques nomme après une coupure. Vide quand
    l'épinglage est illisible ou ne porte pas la série."""
    pins, defaut = _pins()
    pin = pins.get(version or defaut)
    if not pin:
        return ()
    return (
        f"tryton-sao-{pin['sao_version']}.tgz",
        f"/{pin['uv_version']}/uv-x86_64-unknown-linux-gnu.tar.gz",
        f"/nvm/{pin['nvm_version']}/nvm.sh",
        f"/trytond-{pin['trytond']}-",
    )


# RAM minimale de la VM, à laquelle raise_app_ram relève une VM plus
# petite. Au repos, l'instance de développement tient en environ 500 Mo
# (trytond ~100 Mo, PostgreSQL ~140 Mo) ; la production y ajoute un
# processus par ouvrier gunicorn, trytond-cron et trytond-worker, chacun
# de la taille d'un trytond. Le pic de l'installation, trytond-admin puis
# npm install, n'a pas de borne connue : 2 Go laissent PostgreSQL,
# trytond-admin et npm tenir ensemble.
MIN_RAM_MB = 2048


APP = ErpApp(
    key=APP_TRYTON,
    name="Tryton",
    port=PORT,
    tunnel_port=TUNNEL_PORT,
    restart_button="Restart Tryton",
    restart_title="Restarting Tryton",
    distro_refusal=distro_refusal,
    guest_probe=True,
    restart_cmd=restart_cmd,
    credentials_cmd=credentials_cmd,
    credentials_button="Show the Tryton login and password",
    credentials_title="Tryton login",
    action_refusal=action_refusal,
    web_hint=web_hint,
    versions=versions,
    access_modes=access.ALL_KEYS,
    prod_cmd=prod_cmd,
    nginx_site_args=NGINX_SITE_ARGS,
    nginx_probe_path="/",
    offline_files=offline_files,
    min_ram_mb=MIN_RAM_MB,
    # L'installateur ne demande que le python3 du système : ni
    # .venv.erplibre, ni dépôt d'addons Odoo.
    erplibre_venv=False,
    clones_addons=False,
)
