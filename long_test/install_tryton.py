#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Une VM Tryton de développement ou de production s'installe-t-elle et
tient-elle ?

Trois VM amd64, profil Tryton 8.0 : Debian 13 et Ubuntu 24.04 en
développement (case Production décochée), Ubuntu 24.04 en production avec
l'accès web « HTTPS auto-signé ». Chacune est créée, installée puis jugée
depuis l'hôte, sur ce que l'instance répond vraiment. Les systèmes que
Tryton refuse sont éprouvés par leurs refus, sans VM.

Il vit dans long_test/ et non dans test/ : il crée de vraies machines et
prend de trente minutes à une heure et demie.

CE QU'IL ENVOIE : LE CHEMIN DU MENU

La spec a la forme que la CLI et le formulaire produisent (install :
branch, prod, access, cmd, app, version, monitor). Le registre la juge par
install_refusals, la porte de _qemu_run_spec. La création est la ligne de
_qemu_deploy_parts_for, sous « sudo -n » ; elle porte « --app tryton ».
L'installation est la commande de _qemu_erplibre_remote_cmd, composée
comme _qemu_install_erplibre_monitored la compose pour une VM du suivi, et
envoyée en UN argument ssh ; en production, elle porte la commande de
production du descripteur (prod_cmd) puis nginx. Les sondes sont celles du
suivi : la sonde dans l'invité (guest_probe_argv), la page qu'ouvre le
suivi (web_target : le tunnel de guest_tunnel_argv en développement,
https://<adresse>/ en production), la relance (restart_cmd_for) et
l'identifiant (credentials_cmd du descripteur). Seule l'orchestration est
au test.

CE QUI EST ÉPROUVÉ : LE CODE DE L'HÔTE, SUR UN CLONE PUBLIÉ

L'invité clone la branche --branche depuis le dépôt PUBLIC : ce qui
s'exécute dans la VM — install_native.py, run.py, demo_data.py — est celui
du commit publié. De l'hôte ne viennent que la commande générée, le kit
nginx qu'elle embarque et les sondes. La branche par défaut est la branche
courante quand origin la porte, sinon « develop » ; le plan nomme le
commit publié, et avertit quand HEAD ou script/tryton/ en diffèrent.

LE VERDICT EST LA RÉPONSE, PAS LE CODE DE RETOUR

Pour chaque VM : l'installation rend 0 ; la sonde du descripteur répond ;
la page de sao est servie par la voie du suivi (200 et la signature de
sao) ; JSON-RPC common.db.list nomme la base de l'instance, et
common.db.login d'« admin » y réussit, mot de passe lu par credentials_cmd
et jamais affiché ; la société est en CAD, les taxes de demo_data.TAXES
existent à leur taux, chacune sur son propre compte et sur deux comptes
distincts, le compte de charges par défaut des catégories est un compte
de charges du compte de résultat, un exercice couvre la date du jour.

En développement, l'unité systemd --user est activée et active, linger est
posé. En production, les trois unités du système (gunicorn, trytond-cron,
trytond-worker) sont activées et actives ; https://<adresse>/ sert sao,
http://<adresse>/ y redirige en 301, gunicorn ne répond pas sur l'adresse
de la VM, le certificat servi porte le nom d'hôte en CN et le nom et
l'adresse en subjectAltName, sa clé est 0600 et à root.

Les outils d'exploitation tournent ensuite dans l'invité, depuis son
clone : backup.py create écrit une archive, backup.py restore --force la
remet sur l'instance (sauvegarde de sûreté, base rechargée, trytond-admin
--all -p), puis sao et la connexion doivent répondre comme avant, et
doctor.py doit rendre 0. Ils viennent du commit publié comme le reste :
le plan avertit quand il ne les porte pas.

La relance du suivi (restart_cmd_for) doit laisser le serveur répondre ;
« restart-relance-vraiment » compare le PID principal du serveur avant et
après, et échoue quand la commande laisse le même processus ; en
production, cron et worker doivent changer de processus aussi. Le
redémarrage de l'invité doit ramener la sonde, les unités et la
connexion.

Une VM qui échoue reste en place pour être inspectée ; une course réussie
les défait, sauf --garder. --detruire défait ce que le dernier rapport
nomme, par UUID.

  ./long_test/install_tryton.py                     # trois VM
  ./long_test/install_tryton.py --dry-run           # le plan, rien de créé
  ./long_test/install_tryton.py --cibles debian13-dev   # une seule VM
  ./long_test/install_tryton.py --cibles ubuntu2404-prod  # la production
  ./long_test/install_tryton.py --garder            # garder les VM
  ./long_test/install_tryton.py --detruire          # défaire la course
"""

import contextlib
import copy
import datetime
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from decimal import Decimal, InvalidOperation
from typing import NamedTuple

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)
sys.path.insert(0, os.path.join(RACINE, "long_test"))

import lib_erp_vm  # noqa: E402
from descente import (  # noqa: E402
    Descente,
    autre_descente,
    cle_publique,
    dire,
)
from lib_erp_vm import (  # noqa: E402,F401 - repris par install_erpnext
    argv_creation,
    commande_installation,
    port_libre,
)
from qemu_web_access import (  # noqa: E402
    _ajouter,
    _git,
    analyser_certificat,
    certificat_servi,
    commit_publie,
    lancer,
    requete,
    ssh_base,
    todo_menu,
    utilisateur_vm,
)

OUTIL = "install_tryton"
NOM_BASE = "long-tryton"

ARCH = "amd64"
SERIE = "8.0"
MODE_DEV = "dev"
MODE_PROD = "prod"
# La case Production de chaque mode. Un mode de plus est une entrée de plus
# ici, dans ACCES, dans CIBLES et dans VmEprouvee.CONTROLES.
PRODUCTION = {MODE_DEV: False, MODE_PROD: True}
# L'accès web de chaque mode, une clé de script.todo.qemu_erp.access ; ""
# laisse access.fields juger, ce qui vaut l'accès direct hors production.
ACCES = {MODE_DEV: "", MODE_PROD: "selfsigned"}


class Cible(NamedTuple):
    """Une VM de la course : son système et le mode d'installation."""

    distro: str
    version: str
    mode: str

    @property
    def cle(self):
        """« debian13-dev » : le système sans point, puis le mode."""
        return f"{self.distro}{self.version.replace('.', '')}-{self.mode}"


CIBLES = (
    Cible("debian", "13", MODE_DEV),
    Cible("ubuntu", "24.04", MODE_DEV),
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

# Le gabarit d'une VM. Le menu ajoute 5 Go de disque pour ERPLibre
# (ERPLIBRE_EXTRA_DISK_GB).
VCPUS = 2
MEMOIRE_MO = 4096
DISQUE = "20G"
# Ce qu'une installation Tryton écrit (système, PostgreSQL, Python d'uv,
# Node, sao et ses node_modules), à comparer à l'espace libre de l'hôte :
# un qcow2 ne prend que ce qu'on y écrit.
DISQUE_ECRIT_GO = 10
MARGE_RAM_MO = 1024
MARGE_DISQUE_GO = 8
GABARIT = lib_erp_vm.Gabarit(
    VCPUS, MEMOIRE_MO, DISQUE, DISQUE_ECRIT_GO, MARGE_RAM_MO, MARGE_DISQUE_GO
)

DELAI_CREATION = 1200
DELAI_SSH = 1200
# L'installation prend de 15 à 40 minutes ; le délai laisse un miroir lent
# finir plutôt que de couper une installation qui avance.
DELAI_INSTALL = 5400
DELAI_TRYTON = 600
DELAI_RELANCE = 300
DELAI_REDEMARRAGE = 900
DELAI_CONTROLE = 180
# Une sauvegarde ou une restauration de la base de démonstration, avec
# trytond-admin --all, tient en quelques minutes ; le délai couvre un
# disque lent.
DELAI_SAUVEGARDE = 900
DELAI_TUNNEL = 30

UNITE_ENV = 'export XDG_RUNTIME_DIR="/run/user/$(id -u)"; '


def _erp():
    from script.todo import qemu_erp

    return qemu_erp


def _app():
    """Le descripteur Tryton du registre."""
    erp = _erp()
    return erp.get(erp.APP_TRYTON)


def _moniteur():
    from script.todo import qemu_install_monitor

    return qemu_install_monitor


def _demo():
    from script.tryton import demo_data

    return demo_data


def base_instance():
    """La base de l'instance que le profil pose : « tryton_<instance> »."""
    from script.erp_common.db import db_name
    from script.todo.qemu_erp import tryton
    from script.tryton.lib_tryton import ERP

    return db_name(ERP, tryton.INSTANCE)


def unite_instance():
    """L'unité systemd --user de l'instance de développement."""
    from script.todo.qemu_erp import tryton
    from script.tryton.units import unit_name

    return unit_name(tryton.INSTANCE)


def unites_prod():
    """(serveur, cron, worker) : les unités du système de l'instance de
    production, le serveur d'abord."""
    from script.todo.qemu_erp import tryton
    from script.tryton.units import prod_unit_names

    return prod_unit_names(tryton.INSTANCE)


# ── La spec, comme la CLI la compose ──────────────────────────────────────


def commande_tryton():
    """La commande du profil Tryton SERIE, prise au registre."""
    return _app().install_cmd_for(SERIE)


def bloc_installation(branche, mode=MODE_DEV):
    """Le bloc « install » de la spec, aux clés que la CLI écrit : la case
    Production de `mode` et son accès web, passés par access.fields comme
    la CLI les passe."""
    erp = _erp()
    cmd = commande_tryton()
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
    arch)] au GABARIT (lib_erp_vm.spec_de)."""
    return lib_erp_vm.spec_de(GABARIT, vms_def, install, cle_pub)


def entree_suivi(nom, ip, utilisateur, identite, cmd, prod=False, acces=""):
    """L'entrée de manifeste que le suivi lit pour une VM : son ERP
    (« app »), son adresse, son compte, sa clé et, hors accès direct, son
    accès web (« access »), écrits comme _qemu_install_erplibre_monitored
    les écrit. Les sondes du suivi et web_target n'en lisent pas plus."""
    erp = _erp()
    entree = {
        "name": nom,
        "ip": ip,
        "user": utilisateur,
        "app": erp.profile_app(cmd),
    }
    if identite:
        entree["identity"] = identite
    champs = erp.access.fields({"prod": prod, "access": acces})
    mode = erp.effective_access(prod, cmd, champs["access"])
    if mode != erp.access.DIRECT:
        entree["access"] = mode
    return entree


# ── Règles pures, éprouvées par test/test_longtest_install_tryton.py ─────


def commande_outil(script, *args):
    """La commande qui lance script/tryton/`script` avec `args` depuis le
    clone de l'invité (pinned.cd_clone : celui du développement, sinon
    celui de la production), comme la relance du suivi."""
    from script.todo.qemu_erp import pinned, tryton

    cd = pinned.cd_clone(_moniteur().EL_DIR, pinned.PROD_EL_DIR)
    return cd + " ".join(
        [tryton.PYTHON, f"script/tryton/{script}"]
        + [shlex.quote(a) for a in args]
    )


def commande_sauvegarde():
    from script.todo.qemu_erp import tryton

    return commande_outil("backup.py", "create", "--instance", tryton.INSTANCE)


def commande_restauration(archive):
    from script.todo.qemu_erp import tryton

    return commande_outil(
        "backup.py",
        "restore",
        "--instance",
        tryton.INSTANCE,
        "--archive",
        archive,
        "--confirm",
        tryton.INSTANCE,
        "--force",
    )


def commande_bilan():
    from script.todo.qemu_erp import tryton

    return commande_outil("doctor.py", "--instance", tryton.INSTANCE)


def archive_ecrite(sortie):
    """Le chemin de l'archive que backup.py create annonce en dernier, ""
    sans archive : le chemin se lit quelle que soit la langue du
    message."""
    trouves = re.findall(r"(/\S+\.tar\.gz)\s*$", sortie or "", re.M)
    return trouves[-1] if trouves else ""


def outils_publies(publie):
    """Les outils d'exploitation que le commit `publie` ne porte pas,
    parmi backup.py, restore.py et doctor.py."""
    return [
        f
        for f in ("backup.py", "restore.py", "doctor.py")
        if not _git("ls-tree", "--name-only", publie, f"script/tryton/{f}")
    ]


def nom_vm(cle, horodatage):
    """Le domaine libvirt d'une cible de ce test (lib_erp_vm.nom_vm)."""
    return lib_erp_vm.nom_vm(NOM_BASE, cle, horodatage)


def disposition(coeurs, ram_mo, disque_go, n, memoire=MEMOIRE_MO):
    """« parallele », « sequentiel » ou "" pour `n` VM du GABARIT, de
    `memoire` Mo chacune (lib_erp_vm.disposition)."""
    return lib_erp_vm.disposition(
        GABARIT, coeurs, ram_mo, disque_go, n, memoire
    )


def mot_de_passe_de(sortie, etiquette):
    """Le mot de passe que credentials_cmd affiche après `etiquette` sur
    sa dernière ligne non vide, ou "" quand cette ligne ne la porte pas ou
    ne porte rien après elle."""
    lignes = [ligne for ligne in (sortie or "").splitlines() if ligne.strip()]
    if not lignes or not lignes[-1].startswith(etiquette):
        return ""
    return lignes[-1][len(etiquette) :].strip()


def decoder_tryton(objet):
    """object_hook de json : les Decimal et les dates que le JSON-RPC de
    trytond encode en {"__class__": …}."""
    classe = objet.get("__class__")
    try:
        if classe == "Decimal":
            return Decimal(objet["decimal"])
        if classe == "date":
            return datetime.date(objet["year"], objet["month"], objet["day"])
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return objet
    return objet


def date_tryton(jour):
    """`jour` sous la forme que le JSON-RPC de trytond décode en date."""
    return {
        "__class__": "date",
        "year": jour.year,
        "month": jour.month,
        "day": jour.day,
    }


def jeton_session(login, uid, jeton):
    """L'en-tête Authorization d'une session trytond : « Session » puis
    base64 de « login:uid:jeton »."""
    import base64

    brut = f"{login}:{uid}:{jeton}".encode()
    return "Session " + base64.b64encode(brut).decode()


def taxes_manquantes(lues):
    """Les noms de demo_data.TAXES qu'aucune taxe de `lues` ({"name",
    "rate"}) ne porte à son taux."""
    return [
        nom
        for nom, taux, *_compte in _demo().TAXES
        if not any(
            t.get("name") == nom and t.get("rate") == taux for t in lues or ()
        )
    ]


def taxes_mal_posees(lues):
    """Les noms de demo_data.TAXES dont la taxe de `lues` ne porte pas ses
    montants sur le compte de code attendu. Une lecture de
    « invoice_account.code » rend ce code sous « invoice_account. »."""
    attendus = {nom: code for nom, _taux, code, _n in _demo().TAXES}
    return [
        t.get("name")
        for t in lues or ()
        if t.get("name") in attendus
        and ((t.get("invoice_account.") or {}).get("code"))
        != attendus[t.get("name")]
    ]


def comptes_taxes_distincts(lues):
    """Vrai si les taxes de demo_data.TAXES lues dans `lues` portent leurs
    montants sur autant de comptes distincts qu'il y a de taxes. Une taxe
    absente ou sans compte rend faux. Le compte est l'identifiant lu sous
    « invoice_account »."""
    noms = [nom for nom, *_r in _demo().TAXES]
    comptes = {
        t.get("name"): t.get("invoice_account")
        for t in lues or ()
        if t.get("name") in noms
    }
    ids = [comptes.get(nom) for nom in noms]
    return all(isinstance(i, int) for i in ids) and len(set(ids)) == len(ids)


def code_modele(xml_id):
    """Le code de compte du modèle d'identifiant XML `xml_id` du plan
    universel en français : « account.account_template_5_1_1_fr » rend
    « 5.1.1 ». Chaque modèle à code d'account_chart_fr.xml (série 8.0)
    porte son code dans son identifiant, chiffres séparés par « _ » ;
    "" pour un identifiant d'une autre forme."""
    trouve = re.fullmatch(
        r"(?:\w+\.)?account_template_(\d+(?:_\d+)*)_fr", xml_id or ""
    )
    return trouve.group(1).replace("_", ".") if trouve else ""


def code_charges_attendu():
    """Le code du compte que demo_data pose en compte de charges par
    défaut des catégories (default_category_account_expense)."""
    return next(
        (
            code_modele(xml_id)
            for _champ, conf, xml_id, _domaine in _demo().DEFAULT_ACCOUNTS
            if conf == "default_category_account_expense"
        ),
        "",
    )


def compte_charges_conforme(compte):
    """Vrai si `compte` ({"code", "type.": {"statement", "expense"}}) est
    le compte de charges que demo_data pose : son code, et un type de
    charges du compte de résultat. Le type seul ne suffit pas : le plan
    donne aussi le type « Dépenses » à 2.2.1, un passif."""
    compte = compte or {}
    genre = compte.get("type.") or {}
    attendu = code_charges_attendu()
    return (
        bool(attendu)
        and compte.get("code") == attendu
        and genre.get("statement") == "income"
        and genre.get("expense") is True
    )


def exercice_couvre(lus, jour):
    """Vrai si un exercice de `lus` ({"start_date", "end_date"}) couvre
    `jour`."""
    for exercice in lus or ():
        debut, fin = exercice.get("start_date"), exercice.get("end_date")
        if (
            isinstance(debut, datetime.date)
            and isinstance(fin, datetime.date)
            and debut <= jour <= fin
        ):
            return True
    return False


class Origine(NamedTuple):
    """Où l'hôte joint la page d'une VM : hôte, port, HTTPS ou non."""

    hote: str
    port: int
    https: bool


def origine_de(url):
    """L'Origine de l'URL `url` que rend web_target, ou None. Le port
    absent vaut celui du schéma."""
    lue = urllib.parse.urlsplit(url or "")
    if lue.scheme not in ("http", "https") or not lue.hostname:
        return None
    https = lue.scheme == "https"
    return Origine(lue.hostname, lue.port or (443 if https else 80), https)


def port_ecoute(port, delai):
    """Vrai dès que 127.0.0.1:`port` accepte une connexion, au plus
    `delai` secondes."""
    fin = time.time() + delai
    while True:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                return True
        except OSError:
            if time.time() >= fin:
                return False
            time.sleep(1)


def refus_systemes(journal, branche="develop"):
    """{« refus-<distro>-<version>-<arch> »: bool} des SYSTEMES, chacun
    jugé sur la spec de ce test (lib_erp_vm.refus_systemes)."""
    return lib_erp_vm.refus_systemes(
        journal,
        SYSTEMES,
        _app(),
        lambda nom, distro, version, arch: spec_de(
            [(nom, distro, version, arch)], bloc_installation(branche)
        ),
        lambda cle: nom_vm(cle, "essai"),
    )


# ── JSON-RPC par la voie du suivi ──────────────────────────────────────────


def appel_rpc(origine, chemin, methode, params, session=""):
    """(statut HTTP, result, error) d'un appel JSON-RPC à trytond joint à
    l'Origine `origine`. Les Decimal et les dates sont décodés."""
    corps = json.dumps({"id": 1, "method": methode, "params": params})
    entetes = {"Content-Type": "application/json"}
    if session:
        entetes["Authorization"] = session
    statut, _t, contenu = requete(
        origine.hote,
        origine.port,
        chemin,
        https=origine.https,
        methode="POST",
        corps=corps,
        entetes=entetes,
    )
    try:
        donnees = json.loads(contenu or b"{}", object_hook=decoder_tryton)
    except ValueError:
        donnees = {}
    if not isinstance(donnees, dict):
        donnees = {}
    return statut, donnees.get("result"), donnees.get("error")


# ── La course ─────────────────────────────────────────────────────────────


class Course:
    """Le rapport d'une course, réécrit à chaque changement, sous verrou :
    les VM avancent chacune dans son fil.

    Sa forme est le contrat du défaire partagé (descente.py) : « outil »
    filtre les rapports, « pid » empêche de détruire sous une course
    vivante, « etages » nomme une entrée de niveau 1 par VM encore en vie.
    « vms » et « refus » sont à ce test seul. OUTIL, NOM_BASE et SERIE
    nomment le test, le préfixe de ses dossiers et la série éprouvée : une
    sous-classe les remplace pour un autre ERP."""

    OUTIL = OUTIL
    NOM_BASE = NOM_BASE
    SERIE = SERIE

    def __init__(self, args, journal, dossier):
        self.args = args
        self.journal = journal
        self.dossier = dossier
        self.horodatage = os.path.basename(dossier)[len(self.NOM_BASE) + 1 :]
        self.chemin = journal[:-4] + (
            "-dryrun.json" if args.dry_run else ".json"
        )
        self.verrou = threading.Lock()
        # Un seul tunnel à la fois : toutes les VM le prennent sur le même
        # port de l'hôte, celui du descripteur.
        self.verrou_tunnel = threading.Lock()
        self.rapport = {
            "outil": self.OUTIL,
            "dry_run": args.dry_run,
            "pid": os.getpid(),
            "branche": args.branche,
            "commit_publie": commit_publie(args.branche),
            "head_local": _git("rev-parse", "HEAD"),
            "serie": self.SERIE,
            "etages": [],
            "vms": {},
            "refus": {},
        }

    def ecrire(self):
        """Réécrit le rapport par un fichier voisin renommé : le rapport
        précédent reste entier tant que le nouveau n'est pas écrit en
        entier. Un disque plein n'interrompt pas la course, qui garde son
        état en mémoire et peut encore défaire ses VM."""
        provisoire = self.chemin + ".tmp"
        with self.verrou:
            try:
                with open(provisoire, "w", encoding="utf-8") as fh:
                    json.dump(self.rapport, fh, indent=2)
                os.replace(provisoire, self.chemin)
            except OSError as e:
                with contextlib.suppress(OSError):
                    os.remove(provisoire)
                print(
                    f"  (rapport non écrit : {e})", file=sys.stderr, flush=True
                )

    def inscrire(self, etage):
        """Inscrit la VM avant sa création : une course qui meurt en route
        laisse de quoi la défaire."""
        with self.verrou:
            self.rapport["etages"].append(etage)
        self.ecrire()

    def retirer(self, etage):
        with self.verrou:
            self.rapport["etages"].remove(etage)
        self.ecrire()

    def noter_vm(self, cle, etat):
        """Copie l'état de la VM au rapport, prise dans le fil de la VM,
        seul à modifier `etat`."""
        copie = copy.deepcopy(etat)
        with self.verrou:
            self.rapport["vms"][cle] = copie
        self.ecrire()

    def log_de(self, cle):
        return os.path.join(self.dossier, f"{cle}.log")


def chemins_de_course():
    """(journal, dossier) de la course (lib_erp_vm.chemins_de_course)."""
    return lib_erp_vm.chemins_de_course(NOM_BASE)


class VmEprouvee:
    """Une VM de la course et les contrôles qu'on y mène.

    Chaque contrôle s'inscrit dans `controles` sous un nom unique, avec un
    détail qui va au journal de la VM : le premier faux nomme le verdict.
    Le mot de passe admin reste dans `_mot_de_passe`, hors de `etat` : le
    rapport et les journaux ne le portent jamais.

    app() rend le descripteur de l'ERP ; DELAI_INSTALL, DELAI_SONDE,
    DELAI_RELANCE et DELAI_TUNNEL bornent l'installation, l'attente de la
    sonde, la commande de relance et l'ouverture du tunnel ; RELANCE_AUTRES nomme le contrôle de relance des
    unités autres que le serveur. Une sous-classe les remplace pour un
    autre ERP."""

    # Les contrôles de chaque mode, après une installation réussie.
    CONTROLES = {MODE_DEV: "controler_dev", MODE_PROD: "controler_prod"}
    DELAI_INSTALL = DELAI_INSTALL
    DELAI_SONDE = DELAI_TRYTON
    DELAI_RELANCE = DELAI_RELANCE
    DELAI_TUNNEL = DELAI_TUNNEL
    RELANCE_AUTRES = "restart-relance-cron-worker"

    def __init__(self, course, cible):
        self.course = course
        self.cible_vm = cible
        self.cle = cible.cle
        self.prod = PRODUCTION[cible.mode]
        # Le nom des contrôles de la page : le tunnel du suivi en
        # développement, nginx en HTTPS sur l'adresse de la VM en production.
        self.voie = "https" if self.prod else "tunnel"
        self.nom = nom_vm(cible.cle, course.horodatage)
        self.log = course.log_de(cible.cle)
        self.todo = todo_menu()
        self.utilisateur = utilisateur_vm()
        pub = cle_publique()
        self.identite = self.todo._ssh_private_key(pub) if pub else ""
        self.spec = spec_de(
            [(self.nom, cible.distro, cible.version, ARCH)],
            bloc_installation(course.args.branche, cible.mode),
            pub,
        )
        self.ip = ""
        self._mot_de_passe = ""
        self.etat = {
            "nom": self.nom,
            "systeme": f"{cible.distro} {cible.version}",
            "mode": cible.mode,
            "ip": "",
            "echec": "",
            "controles": {},
            "notes": [],
        }

    @staticmethod
    def app():
        """Le descripteur de l'ERP de la VM, pris au registre."""
        return _app()

    @property
    def cible(self):
        return f"{self.utilisateur}@{self.ip}"

    @property
    def entree(self):
        install = self.spec["install"]
        return entree_suivi(
            self.nom,
            self.ip,
            self.utilisateur,
            self.identite,
            install["cmd"],
            install["prod"],
            install.get("access") or "",
        )

    def dire(self, texte):
        dire(f"  [{self.cle}] {texte}", self.course.journal)
        _ajouter(self.log, texte)

    def noter(self, nom, ok, detail=""):
        self.etat["controles"][nom] = bool(ok)
        self.dire(
            f"{'✓' if ok else '✗'} {nom}" + (f" : {detail}" if detail else "")
        )
        self.course.noter_vm(self.cle, self.etat)
        return bool(ok)

    def note(self, texte):
        self.etat["notes"].append(texte)
        self.dire(f"note : {texte}")
        self.course.noter_vm(self.cle, self.etat)

    def echouer(self, etape):
        self.etat["echec"] = self.etat["echec"] or etape
        self.course.noter_vm(self.cle, self.etat)
        return False

    def invite(self, commande, delai=DELAI_CONTROLE, muet=False):
        """(code, sortie) d'une commande dans la VM ; code None quand ssh
        n'aboutit pas dans le délai. `muet` : la sortie ne va pas au
        journal, seuls la commande et son code y vont."""
        try:
            fini = subprocess.run(
                ssh_base(self.cible, self.identite) + [commande],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=delai,
            )
        except (OSError, subprocess.SubprocessError) as souci:
            _ajouter(self.log, f"$ {commande}\n✗ {souci}")
            return None, ""
        sortie = (
            "(sortie non journalisée)\n"
            if muet
            else f"{fini.stdout}{fini.stderr}"
        )
        _ajouter(self.log, f"$ {commande}\n{sortie}(code {fini.returncode})")
        return fini.returncode, fini.stdout.strip()

    # ── Création et installation ──

    def creer(self):
        argv = argv_creation(self.todo, self.spec)
        self.dire("création : " + " ".join(shlex.quote(a) for a in argv))
        if Descente.uuid_libvirt(self.nom):
            self.dire(f"✗ {self.nom} existe déjà, elle n'est pas à la course")
            return self.echouer("vm-existante")
        # Inscrite avant la création, sans UUID : une course tuée pendant
        # deploy_qemu.py laisse un rapport qui nomme la VM. L'UUID s'y ajoute
        # dès que le domaine existe ; l'entrée part si une création finie
        # n'en a laissé aucun.
        etage = {
            "niveau": 1,
            "nom": self.nom,
            "uuid": "",
            "alias": self.nom,
            "cree": True,
        }
        self.course.inscrire(etage)
        code = lancer(argv, self.log, DELAI_CREATION)
        uuid = Descente.uuid_libvirt(self.nom)
        if uuid:
            with self.course.verrou:
                etage["uuid"] = uuid
            self.course.ecrire()
        elif code not in (None, 0):
            self.course.retirer(etage)
        if code != 0:
            self.dire(f"✗ création : code {code}")
            return self.echouer("creation")
        return True

    def ecrire_alias(self):
        with self.course.verrou:
            self.todo._write_ssh_config_entry(
                self.nom,
                self.utilisateur,
                self.ip,
                identity_file=self.identite or None,
            )

    def joindre(self):
        self.ip = self.todo._qemu_vm_ip(self.nom, timeout=DELAI_SSH) or ""
        self.etat["ip"] = self.ip
        if not self.ip:
            self.dire("✗ aucune adresse")
            return self.echouer("adresse")
        self.ecrire_alias()
        self.dire(f"adresse : {self.ip}")
        if not self.todo._qemu_wait_ssh(
            self.ip, user=self.utilisateur, timeout=DELAI_SSH
        ):
            self.dire("✗ ssh injoignable")
            return self.echouer("ssh")
        return True

    def installer(self):
        commande = commande_installation(self.todo, self.spec)
        self.dire(f"installation : {len(commande)} caractères de commande")
        debut = time.time()
        _ajouter(self.log, "$ <commande distante du menu>")
        code = lancer(
            ssh_base(self.cible, self.identite) + [commande],
            self.log,
            self.DELAI_INSTALL,
        )
        self.etat["secondes_installation"] = int(time.time() - debut)
        return self.noter("installation", code == 0, f"code {code}")

    # ── Sondes de l'invité ──

    def sonde_repond(self):
        """Vrai si la sonde du suivi (guest_probe_argv) répond."""
        try:
            fini = subprocess.run(
                _moniteur().guest_probe_argv(self.entree),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return fini.returncode == 0

    def attendre_sonde(self, nom, delai=None):
        """Attend que la sonde du descripteur réponde, au plus `delai`
        secondes, DELAI_SONDE par défaut."""
        delai = delai or self.DELAI_SONDE
        debut = time.time()
        while time.time() - debut < delai:
            if self.sonde_repond():
                return self.noter(
                    nom, True, f"en {int(time.time() - debut)} s"
                )
            time.sleep(10)
        return self.noter(nom, False, f"muette après {delai} s")

    def unites(self):
        """Les unités de l'instance, le serveur d'abord : l'unité --user en
        développement, les trois unités du système en production."""
        return list(unites_prod()) if self.prod else [unite_instance()]

    def systemctl(self, *args):
        """(code, sortie) de systemctl `args` dans la VM : « --user » en
        développement, le gestionnaire du système en production. Les
        lectures (show, is-active, is-enabled) n'y demandent pas sudo."""
        argv = " ".join(map(shlex.quote, args))
        if self.prod:
            return self.invite("systemctl " + argv)
        return self.invite(UNITE_ENV + "systemctl --user " + argv)

    def pid_principal(self, unite=None):
        """Le PID principal de `unite`, le serveur par défaut, ou ""."""
        _c, pid = self.systemctl(
            "show", "-p", "MainPID", "--value", unite or self.unites()[0]
        )
        return pid if (pid or "").isdigit() and pid != "0" else ""

    def controler_unite(self, suffixe=""):
        """L'unité --user active, et sans `suffixe` activée et linger
        posé. L'unité est la première de unites()."""
        unite = self.unites()[0]
        _c, actif = self.systemctl("is-active", unite)
        self.noter("unite-active" + suffixe, actif == "active", actif)
        if suffixe:
            return
        _c, active = self.systemctl("is-enabled", unite)
        self.noter("unite-activee", active == "enabled", active)
        _c, linger = self.invite(
            'loginctl show-user "$(id -un)" -p Linger --value'
        )
        self.noter("linger", linger == "yes", linger or "—")

    def controler_services(self, suffixe=""):
        """Les trois unités du système actives, et sans `suffixe` activées
        au démarrage. Chaque contrôle porte le rôle de l'unité : trytond
        (gunicorn), trytond-cron, trytond-worker."""
        roles = ("trytond", "trytond-cron", "trytond-worker")
        for role, unite in zip(roles, unites_prod()):
            _c, actif = self.systemctl("is-active", unite)
            self.noter(f"{role}-active{suffixe}", actif == "active", actif)
            if not suffixe:
                _c, active = self.systemctl("is-enabled", unite)
                self.noter(f"{role}-activee", active == "enabled", active)

    def lire_identifiants(self):
        """Lit le mot de passe admin par la credentials_cmd du descripteur.
        La sortie ne va ni au journal ni au rapport."""
        code, sortie = self.invite(self.app().credentials_cmd(), muet=True)
        self._mot_de_passe = mot_de_passe_de(sortie, _erp().t("Password:"))
        return self.noter(
            "identifiants-lus",
            code == 0 and bool(self._mot_de_passe),
            f"code {code}, mot de passe "
            + ("lu (non affiché)" if self._mot_de_passe else "absent"),
        )

    # ── Le tunnel du suivi ──

    @contextlib.contextmanager
    def tunnel(self):
        """Ouvre le tunnel du suivi vers l'instance, sous le verrou de la
        course ; rend "" quand il est ouvert, sinon la raison. Il se
        referme en sortie.

        BatchMode s'ajoute en tête : ssh garde la première valeur d'une
        option, et un tunnel sans terminal ne doit pas attendre de mot de
        passe. Chaque port local du tunnel (ErpApp.tunnel_ports) doit être
        libre : avec ExitOnForwardFailure, un seul pris fait sortir ssh.
        ssh n'écoute qu'une fois authentifié : le tunnel n'est rendu ouvert
        que lorsque le port de la page accepte une connexion, au plus
        DELAI_TUNNEL secondes."""
        moniteur = _moniteur()
        ports = self.app().tunnel_ports()
        port = ports[0]
        with self.course.verrou_tunnel:
            pris = [p for p in ports if not port_libre(p)]
            if pris:
                yield f"port local {pris[0]} déjà pris"
                return
            argv = moniteur.guest_tunnel_argv(self.entree)
            argv[1:1] = ["-o", "BatchMode=yes"]
            _ajouter(self.log, "$ " + " ".join(map(shlex.quote, argv)))
            with open(self.log, "a", encoding="utf-8") as fh:
                proc, raison = moniteur.open_tunnel(
                    argv,
                    popen=lambda a: subprocess.Popen(
                        a,
                        stdin=subprocess.DEVNULL,
                        stdout=fh,
                        stderr=fh,
                        start_new_session=True,
                    ),
                )
            if proc is not None and not port_ecoute(port, self.DELAI_TUNNEL):
                raison = f"tunnel sans écoute sur {port}"
            try:
                yield raison
            finally:
                if proc is not None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()

    @contextlib.contextmanager
    def acces_web(self):
        """Ouvre la voie de la page ; rend "" quand elle est ouverte, sinon
        la raison. Le tunnel du suivi en développement ; rien à ouvrir en
        production, nginx répond sur l'adresse de la VM."""
        if self.prod:
            yield ""
            return
        with self.tunnel() as raison:
            yield raison

    def origine(self):
        """L'Origine de la page que le suivi ouvre (web_target) :
        127.0.0.1 et le port du tunnel en développement, l'adresse de la VM
        en HTTPS en production."""
        _argv, url = _moniteur().web_target(self.entree)
        return origine_de(url)

    def controler_sao(self, suffixe=""):
        from script.tryton.run import serves_sao

        o = self.origine()
        statut, _t, corps = requete(o.hote, o.port, "/", https=o.https)
        page = corps.decode("utf-8", "replace")
        return self.noter(
            f"sao-{self.voie}" + suffixe,
            statut == 200 and serves_sao(page),
            f"HTTP {statut}, signature de sao "
            + ("présente" if serves_sao(page) else "absente"),
        )

    def connexion(self, suffixe=""):
        """L'en-tête de session d'admin sur la base de l'instance, ou ""."""
        base = base_instance()
        statut, resultat, erreur = appel_rpc(
            self.origine(),
            f"/{base}/rpc/",
            "common.db.login",
            [_app_login(), {"password": self._mot_de_passe}, "fr"],
        )
        uid, jeton = None, None
        if isinstance(resultat, list) and len(resultat) >= 2:
            uid, jeton = resultat[0], resultat[1]
        ok = bool(self._mot_de_passe) and isinstance(uid, int) and bool(jeton)
        self.noter(
            "rpc-connexion" + suffixe,
            ok,
            f"common.db.login sur {base} : HTTP {statut}"
            + (", réussie" if ok else f", échec {erreur or ''}".rstrip()),
        )
        return jeton_session(_app_login(), uid, jeton) if ok else ""

    def controler_liste(self):
        statut, bases, erreur = appel_rpc(
            self.origine(), "/rpc/", "common.db.list", []
        )
        base = base_instance()
        return self.noter(
            "rpc-db-list",
            isinstance(bases, list) and base in bases,
            f"HTTP {statut}, {bases if bases is not None else erreur}",
        )

    def controler_demo(self, session):
        """La société en CAD, les taxes de demo_data.TAXES et leurs
        comptes, le compte de charges par défaut, l'exercice du jour, lus
        par JSON-RPC sous le contexte des préférences d'admin, comme sao le
        prend."""
        origine = self.origine()
        chemin = f"/{base_instance()}/rpc/"

        def appel(methode, params):
            statut, resultat, erreur = appel_rpc(
                origine, chemin, methode, params, session
            )
            _ajouter(
                self.log,
                f"rpc {methode} : HTTP {statut}"
                + (f", erreur {erreur}" if erreur else ""),
            )
            return resultat

        contexte = appel("model.res.user.get_preferences", [True, {}])
        if not isinstance(contexte, dict):
            contexte = {}

        def lire(modele, domaine, champs):
            lus = appel(
                f"model.{modele}.search_read",
                [domaine, 0, None, None, champs, contexte],
            )
            return lus if isinstance(lus, list) else []

        demo = _demo()
        societes = lire("company.company", [], ["rec_name", "currency"])
        devises = lire(
            "currency.currency",
            [["id", "in", [s.get("currency") for s in societes]]],
            ["code"],
        )
        codes = sorted({d.get("code") for d in devises})
        self.noter(
            "demo-societe-cad",
            bool(societes) and codes == [demo.CURRENCY["code"]],
            f"{len(societes)} société(s), devise(s) {codes}",
        )
        taxes = lire(
            "account.tax",
            [],
            ["name", "rate", "invoice_account", "invoice_account.code"],
        )
        manquent = taxes_manquantes(taxes)
        self.noter(
            "demo-taxes",
            not manquent,
            f"{len(taxes)} taxe(s)"
            + (f", manquent {manquent}" if manquent else ""),
        )
        mal_posees = taxes_mal_posees(taxes)
        self.noter(
            "demo-taxes-comptes",
            not manquent and not mal_posees,
            ", ".join(
                f"{t.get('name')} → "
                f"{(t.get('invoice_account.') or {}).get('code')}"
                for t in taxes
            ),
        )
        self.noter(
            "demo-taxes-comptes-distincts",
            comptes_taxes_distincts(taxes),
            "comptes "
            + ", ".join(
                f"{t.get('name')} → {t.get('invoice_account')}" for t in taxes
            ),
        )
        configuration = appel(
            "model.account.configuration.read",
            [[1], ["default_category_account_expense"], contexte],
        )
        charges = None
        if isinstance(configuration, list) and configuration:
            charges = (configuration[0] or {}).get(
                "default_category_account_expense"
            )
        comptes = (
            lire(
                "account.account",
                [["id", "=", charges]],
                ["code", "name", "type.statement", "type.expense"],
            )
            if isinstance(charges, int)
            else []
        )
        compte = comptes[0] if comptes else {}
        genre = compte.get("type.") or {}
        self.noter(
            "demo-compte-charges",
            compte_charges_conforme(compte),
            f"{compte.get('code') or '—'} {compte.get('name') or ''},"
            f" type {genre.get('statement')}/charges {genre.get('expense')},"
            f" attendu {code_charges_attendu()}",
        )
        jour = datetime.date.today()
        exercices = lire(
            "account.fiscalyear",
            [
                ["start_date", "<=", date_tryton(jour)],
                ["end_date", ">=", date_tryton(jour)],
            ],
            ["name", "start_date", "end_date"],
        )
        self.noter(
            "demo-exercice",
            exercice_couvre(exercices, jour),
            f"{[e.get('name') for e in exercices]} pour {jour.isoformat()}",
        )

    def par_le_web(self, suffixe="", complet=False):
        """sao et la connexion par la voie du suivi ; `complet` y ajoute
        common.db.list et les données de démonstration."""
        with self.acces_web() as raison:
            if raison:
                return self.noter("tunnel" + suffixe, False, raison)
            self.controler_sao(suffixe)
            if complet:
                self.controler_liste()
            session = self.connexion(suffixe)
            if complet and session:
                self.controler_demo(session)
        return True

    # ── Sauvegarde, restauration, bilan ──

    def controler_sauvegarde(self):
        """backup.py create, puis backup.py restore --force de l'archive
        écrite sur la même instance : la sonde, sao et la connexion
        d'« admin » doivent répondre ensuite (le mot de passe de
        secrets.env, que -p repose), et doctor.py rendre 0."""
        code, sortie = self.invite(commande_sauvegarde(), DELAI_SAUVEGARDE)
        archive = archive_ecrite(sortie)
        if not self.noter(
            "sauvegarde",
            code == 0 and bool(archive),
            archive or f"code {code}",
        ):
            return
        code, _s = self.invite(
            commande_restauration(archive), DELAI_SAUVEGARDE
        )
        self.noter("restauration", code == 0, f"code {code}")
        self.attendre_sonde("sonde-apres-restauration")
        self.par_le_web("-apres-restauration")
        code, sortie = self.invite(commande_bilan())
        self.noter(
            "bilan-doctor",
            code == 0,
            " | ".join(sortie.splitlines()[-3:]) or f"code {code}",
        )

    # ── Relance et redémarrage ──

    def relancer(self):
        """L'action Relancer du suivi (restart_cmd_for) : le serveur doit
        répondre ensuite, et « restart-relance-vraiment » dit si son
        processus a changé ; en production, « restart-relance-cron-worker »
        le dit des deux autres unités."""
        unites = self.unites()
        avant = {u: self.pid_principal(u) for u in unites}
        code, _s = self.invite(
            _moniteur().restart_cmd_for(self.entree), self.DELAI_RELANCE
        )
        self.noter("relance-commande", code == 0, f"code {code}")
        self.attendre_sonde("relance-sonde")
        apres = {u: self.pid_principal(u) for u in unites}

        def change(u):
            return bool(avant[u]) and bool(apres[u]) and avant[u] != apres[u]

        def detail(u):
            return f"{u} MainPID {avant[u] or '—'} → {apres[u] or '—'}"

        serveur, autres = unites[0], unites[1:]
        self.noter(
            "restart-relance-vraiment", change(serveur), detail(serveur)
        )
        if avant[serveur] and avant[serveur] == apres[serveur]:
            self.note(
                "la commande de relance laisse le même processus : elle"
                " doit passer par run.py restart"
            )
        if autres:
            self.noter(
                self.RELANCE_AUTRES,
                all(change(u) for u in autres),
                ", ".join(detail(u) for u in autres),
            )
        self.par_le_web("-apres-relance")

    def identifiant_demarrage(self):
        code, boot = self.invite(
            "cat /proc/sys/kernel/random/boot_id", delai=30
        )
        return boot if code == 0 else ""

    def redemarrer(self):
        """Redémarre l'invité, attend un nouvel identifiant de démarrage,
        puis rejuge la sonde, les unités et la connexion. L'adresse est relue
        au bail pendant l'attente : une VM peut en changer."""
        avant = self.identifiant_demarrage()
        self.invite("sudo systemctl reboot", delai=60)
        debut = time.time()
        apres = ""
        while time.time() - debut < DELAI_REDEMARRAGE:
            time.sleep(20)
            ip = self.todo._qemu_vm_ip_now(self.nom) or ""
            if ip and ip != self.ip:
                self.dire(f"adresse après redémarrage : {ip}")
                self.ip = self.etat["ip"] = ip
                self.ecrire_alias()
            boot = self.identifiant_demarrage()
            if boot and boot != avant:
                apres = boot
                break
        if not self.noter(
            "redemarrage",
            bool(avant) and bool(apres),
            (
                f"de retour en {int(time.time() - debut)} s"
                if apres
                else f"pas de nouveau démarrage en {DELAI_REDEMARRAGE} s"
            ),
        ):
            return
        self.attendre_sonde("sonde-apres-redemarrage")
        if self.prod:
            self.controler_services("-apres-redemarrage")
        else:
            self.controler_unite("-apres-redemarrage")
        self.par_le_web("-apres-redemarrage")

    # ── Les modes ──

    def controler_https(self):
        """Ce que nginx sert en HTTPS auto-signé : la page que le suivi
        ouvre est https://<adresse>/, http://<adresse>/ y redirige en 301,
        gunicorn ne répond pas sur l'adresse de la VM, le certificat servi
        porte le nom d'hôte en CN et le nom et l'adresse en subjectAltName,
        sa clé est 0600 et à root."""
        o = self.origine()
        self.noter(
            "acces-web-cible",
            o == Origine(self.ip, 443, True),
            f"{o}",
        )
        statut, tetes, _c = requete(self.ip, 80, "/")
        lieu = tetes.get("location", "")
        self.noter(
            "http-redirige-https",
            statut == 301 and lieu.startswith(f"https://{self.ip}/"),
            f"HTTP {statut} → {lieu or '—'}",
        )
        port = self.app().port
        statut, _t, _c = requete(self.ip, port, "/")
        self.noter(
            "gunicorn-non-expose",
            statut == 0,
            f"{self.ip}:{port} : "
            + ("sans réponse" if statut == 0 else f"HTTP {statut}"),
        )
        _c, hote = self.invite("cat /proc/sys/kernel/hostname")
        cn, sans = analyser_certificat(certificat_servi(self.ip))
        self.noter(
            "certificat",
            bool(hote)
            and cn == hote
            and f"DNS:{hote}" in sans
            and f"IP Address:{self.ip}" in sans,
            f"CN {cn!r}, SAN {sans}, hôte {hote!r}",
        )
        cle = f"{self.todo._QEMU_SELF_SIGNED_DIR}/privkey.pem"
        _c, droits = self.invite(f"sudo stat -c '%a %U %G' {cle}")
        self.noter("cle-0600-root", droits == "600 root root", droits)

    def controler_dev(self):
        self.attendre_sonde("sonde-invite")
        self.lire_identifiants()
        self.controler_unite()
        self.par_le_web(complet=True)
        self.controler_sauvegarde()
        self.relancer()
        self.redemarrer()

    def controler_prod(self):
        self.attendre_sonde("sonde-invite")
        self.lire_identifiants()
        self.controler_services()
        self.controler_https()
        self.par_le_web(complet=True)
        self.controler_sauvegarde()
        self.relancer()
        self.redemarrer()

    def mener(self):
        """De la création au verdict ; l'état reste au rapport."""
        debut = time.time()
        try:
            if self.creer() and self.joindre() and self.installer():
                getattr(self, self.CONTROLES[self.cible_vm.mode])()
        except Exception as souci:  # noqa: BLE001 - une VM, pas la course
            self.dire(f"✗ exception : {souci!r}")
            self.echouer(f"exception ({souci})")
        rates = [n for n, ok in self.etat["controles"].items() if not ok]
        if rates and not self.etat["echec"]:
            self.etat["echec"] = rates[0]
        self.etat["secondes"] = int(time.time() - debut)
        self.course.noter_vm(self.cle, self.etat)
        return self.etat


def _app_login():
    from script.todo.qemu_erp import tryton

    return tryton.ADMIN_LOGIN


# ── Plan, prérequis, défaire ──────────────────────────────────────────────


def annoncer(course, cibles, journal, mode_course):
    args = course.args
    publie = course.rapport["commit_publie"]
    app = _app()
    modes = ", ".join(
        f"{sum(c.mode == m for c in cibles)} en {nom}"
        for m, nom in ((MODE_DEV, "développement"), (MODE_PROD, "production"))
        if any(c.mode == m for c in cibles)
    )
    dire(
        f"  {len(cibles)} VM, Tryton {SERIE} ({modes}) ; chacune"
        f" {VCPUS} vCPU, {MEMOIRE_MO} Mo, {DISQUE} + la marge ERPLibre du"
        " menu",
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
        ecarts = _git("diff", "--name-only", publie, "--", "script/tryton")
        if ecarts:
            dire(
                "  ⚠ script/tryton/ du checkout diffère du commit publié :"
                f" {', '.join(ecarts.splitlines())}",
                journal,
            )
    dire(
        "  par VM, après la page : backup.py create → backup.py restore"
        " --force → doctor.py, depuis le clone de l'invité",
        journal,
    )
    manquants = outils_publies(publie) if publie else []
    if manquants:
        dire(
            "  ⚠ le commit publié ne porte pas script/tryton/"
            f"{', '.join(manquants)} : la sauvegarde échouera dans l'invité",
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
                f" gunicorn sur 127.0.0.1:{app.port} de l'invité",
                journal,
            )
    dire(f"  disposition : {mode_course or 'AUCUNE VM NE TIENT'}", journal)


def prerequis(journal, tunnel=True):
    """Les manques qui empêchent une course réelle (lib_erp_vm.prerequis) ;
    `tunnel` : une VM de développement passe par le port local du suivi,
    qui doit être libre."""
    return lib_erp_vm.prerequis(
        journal,
        _app().tunnel_ports(),
        tunnel,
        port_libre=port_libre,
        autre_descente=autre_descente,
    )


def defaire_la_course(course, journal):
    """Défait chaque VM du rapport, par UUID (lib_erp_vm.defaire_la_course).
    Rend les noms encore debout."""
    return lib_erp_vm.defaire_la_course(course, journal, NOM_BASE)


def banc():
    """Ce test, tel que lib_erp_vm.mener le mène."""
    return lib_erp_vm.Banc(
        outil=OUTIL,
        nom_base=NOM_BASE,
        description=__doc__.splitlines()[0],
        cibles=CIBLES,
        production=PRODUCTION,
        course=Course,
        vm=VmEprouvee,
        app=_app,
        commandes=lambda _cibles: bool(commande_tryton()),
        absent=f"le registre n'offre pas Tryton {SERIE}",
        gabarit=GABARIT,
        annoncer=annoncer,
        refus=refus_systemes,
        prerequis=prerequis,
    )


def mener(argv):
    return lib_erp_vm.mener(argv, banc())


if __name__ == "__main__":
    sys.exit(mener(sys.argv[1:]))
