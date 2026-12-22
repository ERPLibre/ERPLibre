#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Une VM ERPNext de développement ou de production s'installe-t-elle et
tient-elle ?

Trois VM amd64, profil ERPNext 16 : Debian 13 en développement sans
application optionnelle, Ubuntu 24.04 en développement avec hrms, crm et
payments cochées, Ubuntu 24.04 en production avec l'accès web « HTTPS
auto-signé ». Chacune est créée, installée puis jugée depuis l'hôte, sur
ce que l'instance répond vraiment. Les systèmes qu'ERPNext refuse sont
éprouvés par leurs refus, sans VM.

Il vit dans long_test/ et non dans test/ : il crée de vraies machines et
prend d'une à trois heures.

CE QU'IL ENVOIE : LE CHEMIN DU MENU

La spec a la forme que la CLI et le formulaire produisent (install :
branch, prod, access, cmd, app, version, options, monitor) ; les cases des
applications optionnelles y passent par la commande du descripteur
(install_cmd_for), comme le formulaire les y met. La mémoire de chaque VM
est le min_ram_mb du descripteur : raise_app_ram n'a rien à relever. Le
reste du chemin est celui d'install_tryton.py, dont ce test reprend la
spec, la ligne de création, la commande d'installation, l'entrée du suivi
et la machinerie de VM (VmEprouvee) : seul ce qui touche ERPNext est
redéfini ici.

CE QUI EST ÉPROUVÉ : LE CODE DE L'HÔTE, SUR UN CLONE PUBLIÉ

L'invité clone la branche --branche depuis le dépôt PUBLIC :
install_native.py, run.py et demo_data.py sont ceux du commit publié. Le
plan nomme ce commit, et avertit quand HEAD ou script/erpnext/ en
diffèrent.

LE VERDICT EST LA RÉPONSE, PAS LE CODE DE RETOUR

Pour chaque VM : l'installation rend 0 ; la sonde du descripteur répond ;
le serveur socketio répond dans l'invité ; par la voie du suivi (le
tunnel en développement, https://<adresse>/ en production), frappe.ping
rend « pong », /assets sert une image de frappe, et /api/method/login
d'Administrator réussit, mot de passe lu par credentials_cmd et jamais
affiché. Sous cette session, l'API REST lit les réglages du système
(Canada, langue fr, CAD), la société de démonstration (CAD, Canada), un
exercice qui couvre la date du jour, le modèle de taxes de vente de
demo_data (TPS 5 % et TVQ 9,975 %, chacune sur son compte de taxe et sur
deux comptes distincts) et les applications installées sur le site :
frappe, erpnext et exactement celles que la cible coche.

En développement, l'unité systemd --user est activée et active, linger est
posé. En production, les sept unités du système sont activées et actives ;
http://<adresse>/ redirige en 301 vers https://<adresse>/, ni gunicorn ni
socketio ne répondent sur l'adresse de la VM, le certificat servi porte le
nom d'hôte en CN et le nom et l'adresse en subjectAltName, sa clé est
0600 et à root ; /socket.io, par nginx, accepte la poignée de main
Engine.IO puis la connexion à l'espace du site sous la session
d'Administrator.

La relance du suivi (restart_cmd_for) doit laisser le site répondre, et
remplacer le processus principal de chaque unité. Le redémarrage de
l'invité doit ramener la sonde, les unités et la connexion. La mémoire et
le disque occupés après l'installation et après le redémarrage vont au
rapport.

Une VM qui échoue reste en place pour être inspectée ; une course réussie
les défait, sauf --garder. --detruire défait ce que le dernier rapport
nomme, par UUID.

  ./long_test/install_erpnext.py                     # trois VM
  ./long_test/install_erpnext.py --dry-run           # le plan, rien de créé
  ./long_test/install_erpnext.py --cibles debian13-dev   # une seule VM
  ./long_test/install_erpnext.py --cibles ubuntu2404-prod  # la production
  ./long_test/install_erpnext.py --garder            # garder les VM
  ./long_test/install_erpnext.py --detruire          # défaire la course
"""

import argparse
import contextlib
import datetime
import http.client
import io
import json
import os
import re
import shlex
import shutil
import socket
import ssl
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)
sys.path.insert(0, os.path.join(RACINE, "long_test"))

from descente import (  # noqa: E402
    Famille,
    autre_descente,
    capacite_hote,
    cle_publique,
    detruire,
    detruire_etage1,
    dire,
    retirer_alias,
)
from install_tryton import Course as CourseTryton  # noqa: E402
from install_tryton import VmEprouvee as VmTryton  # noqa: E402
from install_tryton import (  # noqa: E402
    argv_creation,
    commande_installation,
    port_libre,
)
from qemu_web_access import (  # noqa: E402
    _ajouter,
    _git,
    branche_par_defaut,
    rafraichir_sudo,
    todo_menu,
    utilisateur_vm,
)

from script.erpnext import demo_data, lib_erpnext  # noqa: E402
from script.todo.qemu_erp import erpnext as profil  # noqa: E402

OUTIL = "install_erpnext"
NOM_BASE = "long-erpnext"

ARCH = "amd64"
SERIE = "16"
MODE_DEV = "dev"
MODE_PROD = "prod"
# La case Production de chaque mode et son accès web, une clé de
# script.todo.qemu_erp.access ; "" laisse access.fields juger, ce qui vaut
# l'accès direct hors production.
PRODUCTION = {MODE_DEV: False, MODE_PROD: True}
ACCES = {MODE_DEV: "", MODE_PROD: "selfsigned"}


class Cible(NamedTuple):
    """Une VM de la course : son système, le mode d'installation et les
    applications optionnelles cochées, des clés d'APP_OPTIONS."""

    distro: str
    version: str
    mode: str
    options: tuple = ()

    @property
    def cle(self):
        """« debian13-dev » : le système sans point, puis le mode."""
        return f"{self.distro}{self.version.replace('.', '')}-{self.mode}"


CIBLES = (
    Cible("debian", "13", MODE_DEV),
    Cible("ubuntu", "24.04", MODE_DEV, lib_erpnext.OPTIONAL_APPS),
    Cible("ubuntu", "24.04", MODE_PROD),
)

# (distro, version, arch, refusé ?) jugés sans VM. Les clés de distro sont
# celles du catalogue DISTROS ; une version absente du catalogue (Ubuntu
# 22.04) reste jugée : le refus porte sur le couple, pas sur l'offre.
SYSTEMES = (
    ("fedora", "44", ARCH, True),
    ("arch", "latest", ARCH, True),
    ("nixos", "25.11", ARCH, True),
    ("debian", "12", ARCH, True),
    ("ubuntu", "22.04", ARCH, True),
    ("debian", "13", "arm64", True),
    ("debian", "13", ARCH, False),
    ("ubuntu", "24.04", ARCH, False),
)

# Le gabarit d'une VM : la RAM minimale du descripteur. Le menu ajoute au
# disque la marge d'ERPLibre et celle du descripteur (extra_disk_gb).
VCPUS = 2
MEMOIRE_MO = profil.MIN_RAM_MB
DISQUE = "20G"
# Ce qu'une installation écrit, à comparer à l'espace libre de l'hôte : un
# qcow2 ne prend que ce qu'on y écrit. L'estimation du descripteur.
DISQUE_ECRIT_GO = profil.EXTRA_DISK_GB
MARGE_RAM_MO = 1024
MARGE_DISQUE_GO = 8

# L'installation clone frappe, erpnext et les applications, installe leurs
# dépendances Python et JavaScript et construit leurs ressources ; le délai
# laisse un miroir lent finir plutôt que de couper une installation qui
# avance.
DELAI_INSTALL = 7200
DELAI_ERPNEXT = 900
# run.py restart relance les sept unités de production, dont deux ouvriers
# qui finissent leur travail en cours, puis attend le ping.
DELAI_RELANCE = 900
DELAI_TUNNEL = 30
# Connexion TCP de l'hôte à un port de la VM qui ne doit pas répondre :
# un paquet écarté par un filtre IP ne rend aucun refus, seul le délai.
DELAI_TCP = 10
DELAI_HTTP = 120

# Une image que frappe livre dans frappe/public, que « bench build » lie
# sous sites/assets/frappe (frappe.bundler.generate_assets_map).
ASSET = "/assets/frappe/images/default-avatar.png"
PING = "/api/method/ping"
LOGIN = "/api/method/login"
VERSIONS = "/api/method/frappe.utils.change_log.get_versions"
SOCKETIO = "/socket.io/?EIO=4&transport=polling"
# La langue des données de démonstration : celle de l'outillage du clone
# de l'invité (EL_LANG de env_var.sh), que l'installateur passe à
# demo_data.py par --lang ; le code que l'assistant pose dans les réglages.
LANGUE = "fr"
# Séparateur des paquets d'une réponse Engine.IO v4 en long-polling.
SEPARATEUR_EIO = "\x1e"


def _erp():
    from script.todo import qemu_erp

    return qemu_erp


def _app():
    """Le descripteur ERPNext du registre."""
    erp = _erp()
    return erp.get(erp.APP_ERPNEXT)


def _moniteur():
    from script.todo import qemu_install_monitor

    return qemu_install_monitor


def site_instance():
    """Le site frappe de l'instance du profil : « erpnext.localhost »."""
    return lib_erpnext.site_name(profil.INSTANCE)


def unite_instance():
    """L'unité systemd --user de l'instance de développement."""
    from script.erpnext.units import unit_name

    return unit_name(profil.INSTANCE)


def unites_prod():
    """Les sept unités du système de l'instance de production, le serveur
    web d'abord."""
    from script.erpnext.units import prod_unit_names

    return prod_unit_names(profil.INSTANCE)


def role_unite(unite):
    """Le nom court d'une unité : « erplibre-erpnext-erpnext-socketio
    .service » rend « erpnext-socketio »."""
    return re.sub(r"^erplibre-erpnext-|\.service$", "", unite)


# ── La spec, comme la CLI la compose ──────────────────────────────────────


def commande_erpnext(options=()):
    """La commande du profil ERPNext SERIE avec les applications
    `options`, prise au registre."""
    return _app().install_cmd_for(SERIE, options)


def bloc_installation(branche, mode=MODE_DEV, options=()):
    """Le bloc « install » de la spec, aux clés que la CLI écrit : la case
    Production de `mode`, son accès web passé par access.fields, et la
    commande qui porte les applications `options`."""
    erp = _erp()
    cmd = commande_erpnext(options)
    version = _app().find_version(SERIE)
    return {
        "branch": branche,
        "prod": PRODUCTION[mode],
        **erp.access.fields({"prod": PRODUCTION[mode], "access": ACCES[mode]}),
        "label": version.profile_label if version else "",
        "cmd": cmd,
        **erp.choice_fields(cmd),
        "monitor": False,
    }


def spec_de(vms_def, install, cle_pub=""):
    """La spec d'un déploiement des VM `vms_def` [(nom, distro, version,
    arch)] à MEMOIRE_MO, à la forme de _qemu_collect_options_cli : aucune
    VM existante, pas de bureau, compte par défaut, suivi décoché."""
    todo_cls = type(todo_menu())
    vms = [
        todo_cls._qemu_make_vm(
            distro, version, arch, MEMOIRE_MO, DISQUE, VCPUS, nom
        )
        for nom, distro, version, arch in vms_def
    ]
    return {
        "res_label": "",
        "vms": vms,
        "existing": [],
        "ssh_key": cle_pub,
        "timezone": None,
        "locale": None,
        "desktop": "",
        "vm_tools": (),
        "python_provider": "",
        "app_store": "deb",
        "install": install,
        "monitor": False,
        "gpu3d": False,
        "usb_hostdev": [],
        "spice_usbredir": False,
        "cache_bypass": False,
        "ai_agent": "",
        "git_name": "",
        "git_email": "",
        "add_ssh_config": True,
        "parallelism": len(vms) or 1,
        "user": utilisateur_vm(),
        "login_default": True,
        "keep_login_in_vm": False,
    }


# ── Règles pures, éprouvées par test/test_longtest_install_erpnext.py ────


def nom_vm(cle, horodatage):
    """Le domaine libvirt d'une cible : la base, la cible, l'horodatage de
    la course. Réduit à [a-z0-9-] : il sert aussi de nom d'hôte et d'alias
    ssh."""
    brut = f"{NOM_BASE}-{cle}-{horodatage}".lower()
    return re.sub(r"[^a-z0-9-]+", "-", brut)


def disposition(coeurs, ram_mo, disque_go, n):
    """« parallele », « sequentiel » ou "" pour `n` VM sur un hôte de
    `coeurs`, `ram_mo` disponibles et `disque_go` libres : en parallèle
    quand les `n` VM tiennent ensemble en RAM, en disque et en cœurs, en
    série quand une seule tient, "" quand aucune."""
    if ram_mo < MEMOIRE_MO + MARGE_RAM_MO or disque_go < (
        DISQUE_ECRIT_GO + MARGE_DISQUE_GO
    ):
        return ""
    if (
        n > 1
        and ram_mo >= n * MEMOIRE_MO + MARGE_RAM_MO
        and disque_go >= n * DISQUE_ECRIT_GO + MARGE_DISQUE_GO
        and coeurs >= n * VCPUS
    ):
        return "parallele"
    return "sequentiel"


def json_de(corps):
    """Le dict JSON de `corps` (octets), {} pour tout autre contenu."""
    try:
        donnees = json.loads(corps or b"{}")
    except ValueError:
        return {}
    return donnees if isinstance(donnees, dict) else {}


def sid_de(entetes):
    """La valeur du cookie « sid » que posent les en-têtes Set-Cookie de
    `entetes` [(nom, valeur)], ou "" ; « Guest », la session anonyme de
    frappe, rend "" aussi."""
    sid = ""
    for nom, valeur in entetes or ():
        if nom.lower() != "set-cookie":
            continue
        # « nom=valeur » précède le premier « ; », les attributs suivent.
        cle, _egal, lue = (valeur or "").split(";", 1)[0].partition("=")
        if cle.strip() == "sid":
            sid = lue.strip()
    return "" if sid == "Guest" else sid


def url_ressource(doctype, nom="", champs=(), filtres=(), limite=0):
    """Le chemin REST de frappe (/api/resource) du doctype `doctype`, du
    document `nom` quand il est donné ; `champs`, `filtres` et `limite`
    deviennent fields, filters et limit_page_length, encodés en JSON."""
    chemin = "/api/resource/" + urllib.parse.quote(doctype, safe="")
    if nom:
        chemin += "/" + urllib.parse.quote(nom, safe="")
    parametres = {}
    if champs:
        parametres["fields"] = json.dumps(list(champs))
    if filtres:
        parametres["filters"] = json.dumps([list(f) for f in filtres])
    if limite:
        parametres["limit_page_length"] = str(limite)
    if parametres:
        chemin += "?" + urllib.parse.urlencode(parametres)
    return chemin


def reglages_conformes(reglages):
    """Vrai si les réglages du système `reglages` portent le pays, la
    devise de demo_data et la langue LANGUE."""
    reglages = reglages or {}
    return (
        reglages.get("country") == demo_data.COUNTRY
        and reglages.get("currency") == demo_data.CURRENCY
        and reglages.get("language") == LANGUE
    )


def societe_conforme(societes):
    """Vrai si `societes` ({"name", "default_currency", "country"}) porte
    la société de démonstration, en CAD et au Canada."""
    return any(
        s.get("name") == demo_data.COMPANY_NAME
        and s.get("default_currency") == demo_data.CURRENCY
        and s.get("country") == demo_data.COUNTRY
        for s in societes or ()
    )


def exercice_couvre(lus, jour):
    """Vrai si un exercice de `lus` ({"year_start_date", "year_end_date"},
    dates ISO) couvre `jour`."""
    for exercice in lus or ():
        try:
            debut = datetime.date.fromisoformat(exercice["year_start_date"])
            fin = datetime.date.fromisoformat(exercice["year_end_date"])
        except (KeyError, TypeError, ValueError):
            continue
        if debut <= jour <= fin:
            return True
    return False


def _ligne_de(lignes, description):
    """La ligne de `lignes` de description `description`, ou {}."""
    return next(
        (lg for lg in lignes or () if lg.get("description") == description),
        {},
    )


def taxes_manquantes(lignes):
    """Les descriptions de demo_data.TAXES qu'aucune ligne de `lignes`
    (« taxes » du modèle : description, rate) ne porte à son taux."""
    manquent = []
    for description, taux, _compte in demo_data.TAXES:
        ligne = _ligne_de(lignes, description)
        try:
            ok = float(ligne.get("rate")) == taux
        except (TypeError, ValueError):
            ok = False
        if not ok:
            manquent.append(description)
    return manquent


def comptes_distincts(lignes):
    """Vrai si les taxes de demo_data.TAXES portent leurs montants sur
    autant de comptes (account_head) distincts qu'il y a de taxes. Une
    taxe absente ou sans compte rend faux."""
    comptes = [
        _ligne_de(lignes, description).get("account_head")
        for description, _t, _c in demo_data.TAXES
    ]
    return all(comptes) and len(set(comptes)) == len(comptes)


def taxes_mal_posees(lignes, comptes):
    """Les descriptions de demo_data.TAXES dont la ligne de `lignes` ne
    porte pas ses montants sur le compte attendu de `comptes` ({"name",
    "account_name", "account_type", "tax_rate"}) : son nom de compte, le
    type « Tax » et le taux de la taxe."""
    par_nom = {c.get("name"): c for c in comptes or ()}
    mal = []
    for description, taux, compte in demo_data.TAXES:
        lu = par_nom.get(_ligne_de(lignes, description).get("account_head"))
        try:
            ok = (
                lu is not None
                and lu.get("account_name") == compte
                and lu.get("account_type") == "Tax"
                and float(lu.get("tax_rate")) == taux
            )
        except (TypeError, ValueError):
            ok = False
        if not ok:
            mal.append(description)
    return mal


def apps_attendues(options):
    """Les applications d'un site du profil aux applications optionnelles
    `options` : frappe, erpnext puis celles-là, dans l'ordre déclaré."""
    return ["frappe", "erpnext", *_app().chosen_options(options)]


def paquets_eio(corps):
    """Les paquets d'une réponse Engine.IO v4 en long-polling (texte)."""
    return [p for p in (corps or "").split(SEPARATEUR_EIO) if p]


def sid_eio(corps):
    """L'identifiant de session du paquet « open » (« 0{…} ») qui ouvre
    `corps`, ou ""."""
    paquets = paquets_eio(corps)
    if not paquets or not paquets[0].startswith("0"):
        return ""
    try:
        ouverture = json.loads(paquets[0][1:])
    except ValueError:
        return ""
    sid = ouverture.get("sid") if isinstance(ouverture, dict) else None
    return sid if isinstance(sid, str) else ""


def connexion_espace(corps, espace):
    """(acceptée, détail) de la réponse du serveur socketio à la connexion
    à l'espace `espace` : le paquet « 40/<espace>, » l'accepte, le paquet
    « 44/<espace>, » la refuse avec son message ; sans l'un ni l'autre,
    (False, "aucune réponse")."""
    for paquet in paquets_eio(corps):
        if paquet.startswith(f"40/{espace},"):
            return True, "acceptée"
        if paquet.startswith(f"44/{espace},"):
            try:
                refus = json.loads(paquet[len(espace) + 4 :])
            except ValueError:
                refus = {}
            message = refus.get("message") if isinstance(refus, dict) else ""
            return False, f"refusée : {message or paquet}"
    return False, "aucune réponse"


def ressources_de(sortie):
    """{ram_totale_mo, ram_utilisee_mo, ram_disponible_mo,
    disque_utilise_mo, disque_total_mo} lus dans `sortie` : la ligne
    « total utilisée disponible » de free -m, puis « utilisé total » de
    df -BM. {} pour une sortie d'une autre forme."""
    lignes = [lg.split() for lg in (sortie or "").splitlines() if lg.strip()]
    if len(lignes) < 2 or len(lignes[0]) != 3 or len(lignes[1]) != 2:
        return {}
    try:
        ram = [int(v) for v in lignes[0]]
        disque = [int(v.rstrip("M")) for v in lignes[1]]
    except ValueError:
        return {}
    return {
        "ram_totale_mo": ram[0],
        "ram_utilisee_mo": ram[1],
        "ram_disponible_mo": ram[2],
        "disque_utilise_mo": disque[0],
        "disque_total_mo": disque[1],
    }


# La commande de l'invité que ressources_de lit.
RESSOURCES_CMD = (
    "free -m | awk '/^Mem:/{print $2, $3, $7}';"
    " df -BM --output=used,size / | tail -n 1"
)


def tcp_ouvert(ip, port, delai=DELAI_TCP):
    """Vrai si `ip`:`port` accepte une connexion TCP en `delai`
    secondes."""
    try:
        with socket.create_connection((ip, port), timeout=delai):
            return True
    except OSError:
        return False


def requete_brute(origine, chemin, methode="GET", corps=None, entetes=None):
    """(statut, [(en-tête, valeur)], corps) d'une requête à l'Origine
    `origine`, ou (0, [], b"") sans réponse. Les en-têtes restent une
    liste : frappe pose plusieurs Set-Cookie, qu'un dict confondrait. HTTPS
    sans vérifier le certificat ; aucune redirection n'est suivie."""
    try:
        if origine.https:
            conn = http.client.HTTPSConnection(
                origine.hote,
                origine.port,
                timeout=DELAI_HTTP,
                context=ssl._create_unverified_context(),
            )
        else:
            conn = http.client.HTTPConnection(
                origine.hote, origine.port, timeout=DELAI_HTTP
            )
        conn.request(methode, chemin, body=corps, headers=entetes or {})
        reponse = conn.getresponse()
        contenu = reponse.read()
        tetes = reponse.getheaders()
        conn.close()
        return reponse.status, tetes, contenu
    except (OSError, http.client.HTTPException, ssl.SSLError):
        return 0, [], b""


def refus_systemes(journal, branche="develop"):
    """{« refus-<distro>-<version>-<arch> »: bool} : chaque système
    qu'ERPNext refuse l'est avant toute création, avec la raison du
    descripteur ; chaque système reçu ne l'est pas.

    Un système refusé passe deux épreuves : install_refusals nomme la
    raison de distro_refusal, et _qemu_run_spec rend None sans atteindre la
    clé ssh, première étape qui mène à une création. Une garde remplace
    cette étape et rend False : même un refus manqué ne crée rien. Un
    système reçu n'est jugé que par install_refusals et n'est jamais
    lancé."""
    erp = _erp()
    app = _app()
    resultats = {}
    for distro, version, arch, refuse in SYSTEMES:
        cle = f"refus-{distro}-{version}-{arch}"
        nom = nom_vm(cle, "essai")
        spec = spec_de(
            [(nom, distro, version, arch)], bloc_installation(branche)
        )
        refus = erp.install_refusals(spec)
        raison = app.distro_refusal(distro, version, arch)
        if not refuse:
            ok = refus == [] and not raison
            dire(
                f"    {'✓' if ok else '✗'} {distro} {version} {arch} : "
                + ("reçu" if ok else f"refusé à tort : {refus}"),
                journal,
            )
            resultats[cle] = ok
            continue
        todo = todo_menu()
        atteinte = []

        def garde(_spec, atteinte=atteinte):
            atteinte.append(True)
            return False

        todo._qemu_ensure_spec_ssh_key = garde
        with contextlib.redirect_stdout(io.StringIO()):
            rendu = todo._qemu_run_spec(spec)
        nomme = bool(raison) and any(raison in ligne for ligne in refus)
        ok = nomme and rendu is None and not atteinte
        detail = "; ".join(refus) or "aucun refus"
        dire(
            f"    {'✓' if ok else '✗'} {distro} {version} {arch} : {detail}",
            journal,
        )
        if atteinte:
            dire("      ✗ _qemu_run_spec a passé le refus", journal)
        resultats[cle] = ok
    return resultats


# ── La course ─────────────────────────────────────────────────────────────


class Course(CourseTryton):
    """Le rapport d'une course, celui d'install_tryton.Course sous le nom
    de ce test."""

    OUTIL = OUTIL
    NOM_BASE = NOM_BASE
    SERIE = SERIE


def chemins_de_course():
    """(journal, dossier) de la course : le dossier porte le nom du
    journal sans extension et reçoit un « .log » par VM."""
    base = os.path.expanduser(
        f"~/.erplibre/longtest/{NOM_BASE}-{time.strftime('%Y%m%d-%H%M%S')}"
    )
    os.makedirs(os.path.dirname(base), exist_ok=True)
    return base + ".log", base


class VmEprouvee(VmTryton):
    """Une VM ERPNext de la course et les contrôles qu'on y mène.

    La création, ssh, la sonde, le tunnel, la relance et le redémarrage
    sont ceux d'install_tryton.VmEprouvee, menés sur le descripteur
    ERPNext (app). Le mot de passe d'Administrator reste dans
    `_mot_de_passe` et la session frappe dans `_sid`, hors de `etat` : le
    rapport et les journaux ne portent ni l'un ni l'autre."""

    DELAI_INSTALL = DELAI_INSTALL
    DELAI_SONDE = DELAI_ERPNEXT
    DELAI_RELANCE = DELAI_RELANCE
    RELANCE_AUTRES = "restart-relance-autres-unites"

    def __init__(self, course, cible):
        self.course = course
        self.cible_vm = cible
        self.cle = cible.cle
        self.prod = PRODUCTION[cible.mode]
        self.options = tuple(cible.options)
        self.voie = "https" if self.prod else "tunnel"
        self.nom = nom_vm(cible.cle, course.horodatage)
        self.log = course.log_de(cible.cle)
        self.todo = todo_menu()
        self.utilisateur = utilisateur_vm()
        pub = cle_publique()
        self.identite = self.todo._ssh_private_key(pub) if pub else ""
        self.spec = spec_de(
            [(self.nom, cible.distro, cible.version, ARCH)],
            bloc_installation(course.args.branche, cible.mode, cible.options),
            pub,
        )
        self.ip = ""
        self._mot_de_passe = ""
        self._sid = ""
        self.etat = {
            "nom": self.nom,
            "systeme": f"{cible.distro} {cible.version}",
            "mode": cible.mode,
            "options": list(cible.options),
            "ip": "",
            "echec": "",
            "controles": {},
            "notes": [],
            "ressources": {},
        }

    @staticmethod
    def app():
        return _app()

    def unites(self):
        """L'unité --user en développement, les sept unités du système en
        production, le serveur web d'abord."""
        return list(unites_prod()) if self.prod else [unite_instance()]

    def controler_services(self, suffixe=""):
        """Les sept unités du système actives, et sans `suffixe` activées
        au démarrage ; chaque contrôle porte le rôle de l'unité."""
        for unite in unites_prod():
            role = role_unite(unite)
            _c, actif = self.systemctl("is-active", unite)
            self.noter(f"{role}-active{suffixe}", actif == "active", actif)
            if not suffixe:
                _c, active = self.systemctl("is-enabled", unite)
                self.noter(f"{role}-activee", active == "enabled", active)

    def relever_ressources(self, moment):
        """La mémoire et le disque occupés dans l'invité, au rapport sous
        `moment` et en note ; rien quand la lecture échoue."""
        code, sortie = self.invite(RESSOURCES_CMD)
        lu = ressources_de(sortie) if code == 0 else {}
        if not lu:
            self.note(f"ressources ({moment}) illisibles")
            return
        self.etat["ressources"][moment] = lu
        self.note(
            f"ressources ({moment}) : RAM {lu['ram_utilisee_mo']} Mo"
            f" utilisés sur {lu['ram_totale_mo']} Mo,"
            f" {lu['ram_disponible_mo']} Mo disponibles ; disque"
            f" {lu['disque_utilise_mo']} Mo sur {lu['disque_total_mo']} Mo"
        )

    def controler_socketio_invite(self, suffixe=""):
        """Le serveur socketio répond à la poignée de main Engine.IO dans
        l'invité, sur la boucle locale au port du descripteur."""
        url = f"http://127.0.0.1:{profil.SOCKETIO_PORT}{SOCKETIO}"
        code, sortie = self.invite(f"curl -fsS -m 10 {shlex.quote(url)}")
        return self.noter(
            "socketio-invite" + suffixe,
            code == 0 and bool(sid_eio(sortie)),
            f"code {code}, session Engine.IO "
            + ("ouverte" if sid_eio(sortie) else "absente"),
        )

    # ── L'API REST de frappe, par la voie du suivi ──

    def lire(self, chemin):
        """Le JSON d'un GET authentifié sur `chemin`, {} en échec ; le
        statut va au journal de la VM, la session jamais."""
        statut, _t, corps = requete_brute(
            self.origine(), chemin, entetes={"Cookie": f"sid={self._sid}"}
        )
        _ajouter(self.log, f"GET {chemin} : HTTP {statut}")
        return json_de(corps) if statut == 200 else {}

    def controler_page(self, suffixe=""):
        """frappe.ping rend « pong » et /assets sert une image de frappe,
        par la voie du suivi."""
        from script.erpnext.run import answers

        o = self.origine()
        statut, _t, corps = requete_brute(o, PING)
        page = corps.decode("utf-8", "replace")
        self.noter(
            f"ping-{self.voie}" + suffixe,
            statut == 200 and answers(page),
            f"HTTP {statut}" + (", pong" if answers(page) else ", sans pong"),
        )
        if suffixe:
            return
        statut, _t, corps = requete_brute(o, ASSET)
        self.noter(
            f"assets-{self.voie}",
            statut == 200 and bool(corps),
            f"{ASSET} : HTTP {statut}, {len(corps)} octets",
        )

    def connexion(self, suffixe=""):
        """Ouvre une session frappe d'Administrator par /api/method/login ;
        vrai quand la réponse dit « Logged In » et pose un cookie sid. Le
        corps de la requête porte le mot de passe : il ne va nulle part."""
        corps = urllib.parse.urlencode(
            {"usr": profil.ADMIN_LOGIN, "pwd": self._mot_de_passe}
        )
        statut, tetes, contenu = requete_brute(
            self.origine(),
            LOGIN,
            methode="POST",
            corps=corps,
            entetes={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
        )
        message = json_de(contenu).get("message")
        self._sid = sid_de(tetes) if statut == 200 else ""
        ok = (
            bool(self._mot_de_passe)
            and message == "Logged In"
            and bool(self._sid)
        )
        self.noter(
            "api-connexion" + suffixe,
            ok,
            f"{LOGIN} : HTTP {statut}, {message or '—'}, session "
            + ("ouverte" if self._sid else "absente"),
        )
        return ok

    def controler_demo(self):
        """Les réglages du système, la société, l'exercice du jour et le
        modèle de taxes de vente de demo_data, lus par l'API REST."""
        reglages = self.lire(
            url_ressource("System Settings", "System Settings")
        ).get("data")
        reglages = reglages if isinstance(reglages, dict) else {}
        self.noter(
            "demo-reglages",
            reglages_conformes(reglages),
            f"pays {reglages.get('country')}, devise"
            f" {reglages.get('currency')}, langue {reglages.get('language')}",
        )
        societes = self.lire(
            url_ressource(
                "Company", champs=("name", "default_currency", "country")
            )
        ).get("data")
        societes = societes if isinstance(societes, list) else []
        self.noter(
            "demo-societe-cad",
            societe_conforme(societes),
            ", ".join(
                f"{s.get('name')} ({s.get('default_currency')},"
                f" {s.get('country')})"
                for s in societes
            )
            or "aucune société",
        )
        jour = datetime.date.today()
        exercices = self.lire(
            url_ressource(
                "Fiscal Year",
                champs=("name", "year_start_date", "year_end_date"),
                limite=100,
            )
        ).get("data")
        exercices = exercices if isinstance(exercices, list) else []
        self.noter(
            "demo-exercice",
            exercice_couvre(exercices, jour),
            f"{[e.get('name') for e in exercices]} pour {jour.isoformat()}",
        )
        self.controler_taxes()

    def controler_taxes(self):
        """Le modèle de taxes de vente demo_data.TEMPLATE_TITLE : ses deux
        taxes à leur taux, chacune sur son compte de taxe, sur deux comptes
        distincts."""
        doctype = "Sales Taxes and Charges Template"
        modeles = self.lire(
            url_ressource(
                doctype,
                champs=("name",),
                filtres=(("title", "=", demo_data.TEMPLATE_TITLE),),
            )
        ).get("data")
        nom = (modeles[0] or {}).get("name") if modeles else ""
        doc = self.lire(url_ressource(doctype, nom)).get("data") if nom else {}
        lignes = (doc or {}).get("taxes") or []
        manquent = taxes_manquantes(lignes)
        self.noter(
            "demo-taxes",
            bool(nom) and not manquent,
            f"modèle {nom or 'absent'}, {len(lignes)} ligne(s)"
            + (f", manquent {manquent}" if manquent else ""),
        )
        tetes = sorted({lg.get("account_head") or "" for lg in lignes})
        comptes = (
            self.lire(
                url_ressource(
                    "Account",
                    champs=(
                        "name",
                        "account_name",
                        "account_type",
                        "tax_rate",
                    ),
                    filtres=(("name", "in", tetes),),
                )
            ).get("data")
            if tetes
            else []
        )
        comptes = comptes if isinstance(comptes, list) else []
        mal = taxes_mal_posees(lignes, comptes)
        self.noter(
            "demo-taxes-comptes",
            not manquent and not mal,
            ", ".join(
                f"{lg.get('description')} → {lg.get('account_head')}"
                for lg in lignes
            )
            + (f" ; mal posées {mal}" if mal else ""),
        )
        self.noter(
            "demo-taxes-comptes-distincts",
            comptes_distincts(lignes),
            f"comptes {tetes}",
        )

    def controler_apps(self):
        """Les applications installées sur le site (get_versions) sont
        frappe, erpnext et exactement les applications cochées."""
        versions = self.lire(VERSIONS).get("message")
        lues = sorted(versions) if isinstance(versions, dict) else []
        attendues = apps_attendues(self.options)
        self.noter(
            "apps-installees",
            lues == sorted(attendues),
            f"installées {lues}, attendues {attendues}",
        )

    def controler_socketio(self):
        """Par nginx, /socket.io accepte la poignée de main Engine.IO sous
        la session d'Administrator, puis la connexion à l'espace du site.

        Le serveur socketio lit le cookie sid dans la requête de poignée de
        main, et le nom du site dans X-Frappe-Site-Name, que nginx pose ;
        sa connexion acceptée prouve que son authentification joint
        gunicorn."""
        o = self.origine()
        biscuit = {"Cookie": f"sid={self._sid}"}
        statut, _t, corps = requete_brute(o, SOCKETIO, entetes=biscuit)
        session = sid_eio(corps.decode("utf-8", "replace"))
        self.noter(
            "socketio-poignee",
            statut == 200 and bool(session),
            f"HTTP {statut}, session Engine.IO "
            + ("ouverte" if session else "absente"),
        )
        if not session:
            return
        espace = site_instance()
        chemin = f"{SOCKETIO}&sid={urllib.parse.quote(session)}"
        statut, _t, _c = requete_brute(
            o,
            chemin,
            methode="POST",
            corps=f"40/{espace},",
            entetes={**biscuit, "Content-Type": "text/plain;charset=UTF-8"},
        )
        # Un GET d'Engine.IO peut ne rendre qu'un ping : la réponse de
        # l'espace vient au plus au troisième.
        ok, detail = False, "aucune réponse"
        for _essai in range(3):
            _s, _t, reponse = requete_brute(o, chemin, entetes=biscuit)
            ok, detail = connexion_espace(
                reponse.decode("utf-8", "replace"), espace
            )
            if ok or detail != "aucune réponse":
                break
        self.noter(
            "socketio-espace",
            statut == 200 and ok,
            f"espace /{espace} : POST HTTP {statut}, {detail}",
        )

    def par_le_web(self, suffixe="", complet=False):
        """La page et la connexion par la voie du suivi ; `complet` y
        ajoute les données de démonstration, les applications et, en
        production, socketio par nginx."""
        with self.acces_web() as raison:
            if raison:
                return self.noter("tunnel" + suffixe, False, raison)
            self.controler_page(suffixe)
            connecte = self.connexion(suffixe)
            if complet and connecte:
                self.controler_demo()
                self.controler_apps()
                if self.prod:
                    self.controler_socketio()
        return True

    def controler_https(self):
        """Celui d'install_tryton (cible, redirection, gunicorn absent de
        l'adresse, certificat, clé), et socketio absent de l'adresse de la
        VM : les filtres IP de son unité le tiennent sur la boucle
        locale."""
        super().controler_https()
        ouvert = tcp_ouvert(self.ip, profil.SOCKETIO_PORT)
        self.noter(
            "socketio-non-expose",
            not ouvert,
            f"{self.ip}:{profil.SOCKETIO_PORT} : "
            + ("connexion acceptée" if ouvert else "sans réponse"),
        )

    def redemarrer(self):
        """Celui d'install_tryton, puis les ressources occupées une fois
        l'instance revenue."""
        super().redemarrer()
        if self.etat["controles"].get("redemarrage"):
            self.relever_ressources("apres-redemarrage")

    def controler_dev(self):
        self.relever_ressources("apres-installation")
        self.attendre_sonde("sonde-invite")
        self.lire_identifiants()
        self.controler_unite()
        self.controler_socketio_invite()
        self.par_le_web(complet=True)
        self.relancer()
        self.redemarrer()

    def controler_prod(self):
        self.relever_ressources("apres-installation")
        self.attendre_sonde("sonde-invite")
        self.lire_identifiants()
        self.controler_services()
        self.controler_socketio_invite()
        self.controler_https()
        self.par_le_web(complet=True)
        self.relancer()
        self.redemarrer()


# ── Plan, prérequis, défaire ──────────────────────────────────────────────


def annoncer(course, cibles, journal, mode_course):
    args = course.args
    publie = course.rapport["commit_publie"]
    app = _app()
    for c in cibles:
        dire(
            f"  {c.cle} : ERPNext {SERIE}"
            f" ({'production' if PRODUCTION[c.mode] else 'développement'}),"
            f" applications {', '.join(c.options) or 'aucune'}",
            journal,
        )
    dire(
        f"  chaque VM : {VCPUS} vCPU, {MEMOIRE_MO} Mo (min_ram_mb du"
        f" descripteur), {DISQUE} + la marge ERPLibre et"
        f" {app.extra_disk_gb} Go du menu",
        journal,
    )
    origine = publie[:12] if publie else "INCONNUE du dernier fetch"
    dire(
        f"  branche clonée par l'invité : {args.branche}"
        f" (origin : {origine})",
        journal,
    )
    dire(
        "  install_native.py, run.py et demo_data.py viennent du clone de"
        " l'invité, donc de ce commit publié",
        journal,
    )
    head = course.rapport["head_local"]
    if publie and head and head != publie:
        dire(
            "  ⚠ HEAD local diffère du commit publié : seule la commande"
            " générée vient du checkout",
            journal,
        )
    if publie:
        ecarts = _git("diff", "--name-only", publie, "--", "script/erpnext")
        if ecarts:
            dire(
                "  ⚠ script/erpnext/ du checkout diffère du commit publié :"
                f" {', '.join(ecarts.splitlines())}",
                journal,
            )
    if any(not PRODUCTION[c.mode] for c in cibles):
        dire(
            f"  tunnel du suivi : 127.0.0.1:{app.tunnel_port} de l'hôte vers"
            f" 127.0.0.1:{app.port} de l'invité, une VM de développement à"
            " la fois",
            journal,
        )
    for c in cibles:
        if PRODUCTION[c.mode]:
            dire(
                f"  production {c.cle} : nginx ({ACCES[c.mode]}) sur"
                " l'adresse de la VM, jointe directement depuis l'hôte ;"
                f" gunicorn sur 127.0.0.1:{app.port} et socketio sur"
                f" 127.0.0.1:{profil.SOCKETIO_PORT} de l'invité",
                journal,
            )
    dire(f"  disposition : {mode_course or 'AUCUNE VM NE TIENT'}", journal)


def prerequis(journal, tunnel=True):
    """Les manques qui empêchent une course réelle, nommés avant toute
    création. `tunnel` : une VM de développement passe par le port local
    du suivi, qui doit être libre."""
    manque = []
    if not os.path.exists("/dev/kvm"):
        manque.append("/dev/kvm absent")
    for outil in ("ssh", "virsh"):
        if not shutil.which(outil):
            manque.append(f"{outil} introuvable")
    if not cle_publique():
        manque.append("aucune clé ssh publique dans ~/.ssh")
    port = _app().tunnel_port
    if tunnel and not port_libre(port):
        manque.append(
            f"port local {port} pris : le tunnel du suivi ne s'ouvrirait pas"
        )
    autres = autre_descente()
    if autres:
        manque.append(
            "un autre test long tourne (" + ", ".join(map(str, autres)) + ")"
        )
    for ligne in manque:
        dire(f"  ✗ {ligne}", journal)
    return not manque


def defaire_la_course(course, journal):
    """Défait chaque VM du rapport, par UUID, sans question : la course
    vient de les créer. Rend les noms encore debout."""
    rafraichir_sudo(journal)
    for etage in list(course.rapport["etages"]):
        if detruire_etage1(
            journal, etage["nom"], attendu=etage["uuid"] or None
        ):
            retirer_alias({"etages": [etage]}, journal, NOM_BASE)
            course.retirer(etage)
    return [e["nom"] for e in course.rapport["etages"]]


def mener(argv):
    cles = [c.cle for c in CIBLES]
    parseur = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parseur.add_argument("--dry-run", action="store_true")
    parseur.add_argument("--detruire", action="store_true")
    parseur.add_argument(
        "--branche",
        default=None,
        help="branche publiée que l'invité clone (défaut : la branche"
        " courante si origin la porte, sinon develop)",
    )
    parseur.add_argument(
        "--cibles",
        default=",".join(cles),
        help=f"VM à créer, parmi {','.join(cles)}",
    )
    parseur.add_argument(
        "--sequentiel",
        action="store_true",
        help="une VM après l'autre, même si l'hôte les tient ensemble",
    )
    parseur.add_argument(
        "--garder",
        action="store_true",
        help="garder les VM d'une course réussie",
    )
    args = parseur.parse_args(argv)
    args.branche = args.branche or branche_par_defaut()

    journal, dossier = chemins_de_course()

    # Ce test ne crée aucune VM imbriquée : le défaire partagé n'appelle
    # jamais `detruire_une`, qui le dit plutôt que d'être None.
    def pas_d_imbrique(parent_alias, identite, nom, log=None):
        dire(f"      ✗ {nom} : ce test ne crée pas de VM imbriquée", log)
        return False

    if args.detruire:
        famille = Famille(OUTIL, NOM_BASE, pas_d_imbrique)
        return detruire(famille, journal, dry_run=args.dry_run)

    demandees = [c.strip() for c in args.cibles.split(",") if c.strip()]
    inconnues = [c for c in demandees if c not in cles]
    if inconnues or not demandees:
        dire(f"  ✗ cibles inconnues : {', '.join(inconnues) or '—'}", journal)
        return 1
    cibles = [c for c in CIBLES if c.cle in demandees]
    besoin_tunnel = any(not PRODUCTION[c.mode] for c in cibles)

    dire(f"  journal : {journal}", journal)
    course = Course(args, journal, dossier)
    if not all(commande_erpnext(c.options) for c in cibles):
        dire(f"  ✗ le registre n'offre pas ERPNext {SERIE}", journal)
        return 1
    coeurs, ram, disque = capacite_hote()
    dire(
        f"  machine locale : {coeurs} cœurs, {ram} Mo disponibles,"
        f" {disque} Go de disque",
        journal,
    )
    mode_course = disposition(coeurs, ram, disque, len(cibles))
    if args.sequentiel and mode_course:
        mode_course = "sequentiel"
    annoncer(course, cibles, journal, mode_course)

    dire("  systèmes, refus sans VM :", journal)
    course.rapport["refus"] = refus_systemes(journal, args.branche)
    course.ecrire()
    ok_refus = all(course.rapport["refus"].values())

    if args.dry_run:
        todo = todo_menu()
        for cible in cibles:
            vm = VmEprouvee(course, cible)
            dire(f"  [{cible.cle}] {vm.nom}", journal)
            argv_vm = argv_creation(todo, vm.spec, dry_run=True)
            dire("      " + " ".join(shlex.quote(a) for a in argv_vm), journal)
            commande = commande_installation(todo, vm.spec)
            dire(
                f"      installation : {len(commande)} caractères de"
                " commande distante, celle du menu",
                journal,
            )
        dire(
            "  relance : " + _moniteur().restart_cmd_for({"app": _app().key}),
            journal,
        )
        prerequis(journal, tunnel=besoin_tunnel)
        course.ecrire()
        dire(f"  rapport : {course.chemin}", journal)
        dire("  --dry-run : rien n'a été créé.", journal)
        return 0 if ok_refus else 1

    if not course.rapport["commit_publie"]:
        dire(
            f"  ✗ origin/{args.branche} inconnue du dernier fetch : l'invité"
            " ne pourrait pas la cloner",
            journal,
        )
        return 1
    if not mode_course:
        dire("  ✗ l'hôte ne tient pas une VM", journal)
        return 1
    if not prerequis(journal, besoin_tunnel) or not rafraichir_sudo(journal):
        return 1
    os.makedirs(dossier, exist_ok=True)
    course.ecrire()
    dire(f"  rapport : {course.chemin}", journal)

    vms = [VmEprouvee(course, cible) for cible in cibles]
    fils = len(vms) if mode_course == "parallele" else 1
    with ThreadPoolExecutor(max_workers=fils) as pool:
        etats = list(pool.map(lambda vm: vm.mener(), vms))

    ok_vms = True
    for vm, etat in zip(vms, etats):
        rates = [n for n, ok in etat["controles"].items() if not ok]
        ok = not etat["echec"] and not rates
        ok_vms = ok_vms and ok
        marque = "✅" if ok else f"❌ ({etat['echec']})"
        dire(f"  {marque} {vm.cle} : {etat['nom']} {etat['ip']}", journal)
        if rates:
            dire(f"      contrôles en échec : {', '.join(rates)}", journal)
        for moment, lu in etat.get("ressources", {}).items():
            dire(
                f"      {moment} : RAM {lu['ram_utilisee_mo']} Mo,"
                f" disque {lu['disque_utilise_mo']} Mo",
                journal,
            )
    dire(f"  {'✅' if ok_refus else '❌'} refus des systèmes", journal)

    if ok_vms and not args.garder:
        debout = defaire_la_course(course, journal)
        if debout:
            dire(f"  ✗ toujours en vie : {', '.join(debout)}", journal)
    if course.rapport["etages"]:
        dire(
            f"  {len(course.rapport['etages'])} VM gardée(s) pour inspection"
            " ; pour les défaire : ./long_test/install_erpnext.py --detruire",
            journal,
        )
    return 0 if ok_vms and ok_refus else 1


if __name__ == "__main__":
    sys.exit(mener(sys.argv[1:]))
