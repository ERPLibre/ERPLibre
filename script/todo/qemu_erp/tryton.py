#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""VM Tryton des formulaires de déploiement QEMU et Proxmox.

Le profil « Tryton » installe, dans la VM, une instance de développement
native sur PostgreSQL, sans Odoo : script/tryton/install_native.py, lancé
depuis le clone ERPLibre de l'invité par le python3 du système. Aucun
« make install_os » : l'installateur apporte ses paquets, uv, son Python,
nvm et Node, à des versions épinglées par conf/supported_version_tryton.json.

Ce module en tient la partie pure : une version offerte par série de cet
épinglage, la commande de chacune, reconnue par égalité ; le refus d'un
système, jugé par lib_tryton.system_support sur le système, sa version et
son architecture ; la commande qui relance l'instance et celle qui en
affiche l'identifiant ; les actions du suivi qu'une VM Tryton refuse. APP
est son descripteur dans le registre script.todo.qemu_erp.

Hors ligne, chaque téléchargement de l'installateur est un GET HTTPS que le
cache de téléchargement garde et rejoue : la spec n'est pas refusée, et
offline_files nomme ce que le cache doit déjà détenir pour que le pré-vol le
dise avant de déployer.
"""

import functools
import json
import shlex
import sys
from pathlib import Path

from script.todo.qemu_erp import APP_TRYTON, ErpApp, ErpVersion, t
from script.tryton import lib_tryton

# La racine du dépôt, quel que soit le répertoire courant.
RACINE = Path(__file__).resolve().parents[3]
INSTANCE = "tryton"
# Port du serveur trytond dans l'invité, sur 127.0.0.1 seulement ; le suivi
# l'atteint par un tunnel SSH ouvert sur TUNNEL_PORT de l'hôte.
PORT = lib_tryton.DEFAULT_PORT
TUNNEL_PORT = 18000
ADMIN_LOGIN = lib_tryton.ADMIN_LOGIN
# Le fichier de l'invité qui garde le mot de passe admin généré.
SECRETS_FILE = f"$HOME/.local/share/ERPLibre/tryton/{INSTANCE}/secrets.env"
PYTHON = lib_tryton.PYTHON

# Clés i18n : l'appelant les traduit par t().
PROFILE_LABEL = "Tryton %s (development, PostgreSQL)"
PROD_NOTE = (
    "Tryton installs in development only: production is not offered yet."
)


def install_cmd(series):
    """La commande du profil de la série `series`, lancée depuis le clone
    ERPLibre de l'invité.

    L'installateur ne demande que le python3 du système. --yes évite la
    confirmation des paquets, qui bloquerait sous « ssh -n » ; -u rend sa
    sortie au journal du suivi au fil de l'eau. Le mot de passe admin est
    généré dans l'invité et n'y quitte pas secrets.env. run.py start démarre
    l'unité systemd --user que l'installateur a activée.
    """
    return (
        f"{PYTHON} -u script/tryton/install_native.py --instance {INSTANCE}"
        f" --port {PORT} --series {series} --yes"
        f" && {PYTHON} script/tryton/run.py start --instance {INSTANCE}"
    )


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


def restart_cmd(el_dir):
    """Relance l'instance depuis le clone `el_dir` de l'invité.

    Sans clone, la commande échoue sans rien lancer. run.py start passe par
    systemctl --user : l'instance survit à la fin de la session SSH."""
    return (
        f"cd {el_dir} || exit 1; "
        f"{PYTHON} script/tryton/run.py start --instance {INSTANCE}"
    )


def credentials_cmd():
    """Commande de l'invité qui affiche l'identifiant et le mot de passe
    admin, lus dans SECRETS_FILE ; sans ce fichier, le dit et sort en 1.
    Le mot de passe n'apparaît qu'à l'écran de l'invité, jamais sur l'hôte.
    """
    login = shlex.quote(f"{t('Login:')} {ADMIN_LOGIN}")
    mdp = shlex.quote(t("Password:"))
    absent = shlex.quote(
        t("No %s: the Tryton install has not finished.") % SECRETS_FILE
    )
    return (
        f'f="{SECRETS_FILE}"; '
        f'if [ ! -r "$f" ]; then echo {absent}; exit 1; fi; '
        f"echo {login}; "
        f"printf '%s ' {mdp}; "
        "sed -n 's/^ADMIN_PASSWORD=//p' \"$f\""
    )


def action_refusal(kind, parts):
    """La raison de refuser l'action `kind` du suivi, ou une chaîne vide.

    Une VM Tryton n'a ni base Odoo à restaurer ni dépendances Python
    d'Odoo à mettre à jour ; la mise à jour du système et du dépôt git lui
    sert, elle."""
    if kind == "dbrestore":
        return t("Tryton VM: no Odoo database to restore.")
    if kind == "update" and "python" in (parts or ()):
        return t(
            "Tryton VM: the Python dependencies update is Odoo's; untick it."
        )
    return ""


def web_hint(ssh, el_dir):
    """Les lignes qui disent où vérifier l'instance quand le navigateur
    sort en erreur : `ssh` entre dans la VM, `el_dir` est son clone."""
    return [
        t("Tryton does not answer in the VM. Check it there:"),
        f"   {ssh} 'cd {el_dir} && {PYTHON} script/tryton/run.py status'",
    ]


def offline_files():
    """Les fragments d'URL des archives épinglées de la série par défaut
    que le cache doit avoir servies pour qu'une VM hors ligne s'installe :
    sao, uv, nvm.sh et la roue de trytond. Le reste (Python d'uv, Node,
    dépendances PyPI et npm) se résout par des index que seul un
    déploiement en ligne remplit, et que le journal des manques nomme
    après une coupure. Vide quand l'épinglage est illisible."""
    pins, defaut = _pins()
    pin = pins.get(defaut)
    if not pin:
        return ()
    return (
        f"tryton-sao-{pin['sao_version']}.tgz",
        f"/{pin['uv_version']}/uv-x86_64-unknown-linux-gnu.tar.gz",
        f"/nvm/{pin['nvm_version']}/nvm.sh",
        f"/trytond-{pin['trytond']}-",
    )


APP = ErpApp(
    key=APP_TRYTON,
    name="Tryton",
    port=PORT,
    tunnel_port=TUNNEL_PORT,
    restart_button="Restart Tryton",
    restart_title="Restarting Tryton",
    dev_only=True,
    prod_note=PROD_NOTE,
    distro_refusal=distro_refusal,
    guest_probe=True,
    restart_cmd=restart_cmd,
    credentials_cmd=credentials_cmd,
    credentials_button="Show the Tryton login and password",
    credentials_title="Tryton login",
    action_refusal=action_refusal,
    web_hint=web_hint,
    versions=versions,
    offline_files=offline_files,
)
