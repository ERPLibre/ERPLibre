#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'accès web de production d'une VM QEMU tient-il de bout en bout ?

Deux VM Ubuntu 24.04, Odoo 18.0, case Production cochée : l'une en
« HTTPS auto-signé », l'autre en « HTTP (TLS terminé ailleurs) ». Chacune
est créée, installée puis jugée depuis l'hôte, sur ce que nginx et Odoo
répondent vraiment. Let's Encrypt exige un domaine public : il n'est
éprouvé que par ses refus, sans VM.

Il vit dans long_test/ et non dans test/ : il crée de vraies machines et
prend une à deux heures.

CE QU'IL ENVOIE : LE CHEMIN DU MENU

La spec a la forme que la CLI et le formulaire produisent (install :
branch, prod, access, cmd, monitor). Le registre la juge par
install_refusals, la porte de _qemu_run_spec. La création est la ligne de
_qemu_deploy_parts_for, point de passage unique des deux interfaces, sous
« sudo -n ». L'installation est la commande de _qemu_erplibre_remote_cmd,
avec le bloc d'installation pour accès web, comme _qemu_install_erplibre_vm
la compose, envoyée en UN argument ssh comme le menu l'envoie. Seule
l'orchestration est au test : chaque VM a son fil, son journal et son code
de retour, là où la voie synchrone du menu installe en série sans rendre de
verdict.

CE QUI EST ÉPROUVÉ : LE CODE DE L'HÔTE, SUR UN CLONE PUBLIÉ

L'invité clone la branche --branche depuis le dépôt PUBLIC. Ce qui vient de
l'hôte, et que ce test éprouve, est la commande générée et le kit nginx
qu'elle embarque (nginx_kit_b64) : un correctif de ces fichiers voyage avec
la commande, poussé ou non. Ce qui s'exécute depuis le clone — run.sh,
generate_config.sh, le Makefile — est celui de la branche publiée. La
branche par défaut est la branche courante quand origin la porte, sinon
« develop » ; le plan nomme le commit publié qui sera cloné.

LE VERDICT EST LA RÉPONSE, PAS LE CODE DE RETOUR

Auto-signé : https://<ip>/web/login rend 200, http://<ip>/ redirige vers
https, le certificat servi porte le nom d'hôte en CN et l'adresse en
subjectAltName, la clé est 0600 et à root, config.conf porte proxy_mode,
l'unité et le processus Odoo portent --proxy-mode, Odoo répond toujours
sur :8069, et la location /websocket mène au port qu'annonce config.conf.
HTTP : http://<ip>/web/login rend 200, et le X-Forwarded-Proto d'un proxy
TLS d'amont atteint Odoo.

Le mode proxy se prouve par web.base.url d'une base sonde : Odoo l'écrit à
chaque connexion d'un administrateur, d'après l'URL qu'il croit servir.
Remise à une valeur fausse avant chaque connexion, elle vaut ensuite
https://<ip> derrière le certificat, http://<ip> en HTTP sans en-tête, et
https://<ip>:<port du tunnel> avec X-Forwarded-Proto et un Host à port :
sans mode proxy, Odoo y écrit le nom de l'upstream nginx. Les redirections
ne prouvent rien ici : Odoo 18 les rend relatives.

La VM auto-signée passe ensuite la ligne de mise à jour que son guide de
connexion annonce (« git pull && make install_odoo_18 » dans /opt/erplibre),
puis script/generate_config.sh, qui réécrit config.conf sans proxy_mode ;
après le redémarrage du service, le processus garde --proxy-mode et
web.base.url revient en https : c'est le complément systemd qui tient.

Une VM qui échoue reste en place pour être inspectée ; une course réussie
les défait, sauf --garder. --detruire défait ce que le dernier rapport
nomme, par UUID.

  ./long_test/qemu_web_access.py                  # deux VM, en parallèle
  ./long_test/qemu_web_access.py --dry-run        # le plan, rien de créé
  ./long_test/qemu_web_access.py --modes http     # une seule VM
  ./long_test/qemu_web_access.py --mise-a-jour config   # sans le make
  ./long_test/qemu_web_access.py --garder         # garder les VM
  ./long_test/qemu_web_access.py --detruire       # défaire la course
"""

import argparse
import contextlib
import copy
import http.client
import io
import json
import os
import re
import shlex
import shutil
import ssl
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)
sys.path.insert(0, os.path.join(RACINE, "long_test"))

from descente import (  # noqa: E402
    Descente,
    Famille,
    autre_descente,
    capacite_hote,
    cle_publique,
    detruire,
    detruire_etage1,
    dire,
    retirer_alias,
)

OUTIL = "qemu_web_access"
NOM_BASE = "long-web"

DISTRO = "ubuntu"
VERSION = "24.04"
ARCH = "amd64"
ODOO_VERSION = "18.0"
# Les modes à VM, dans l'ordre du plan : les clés de qemu_erp.access.
MODES_VM = ("selfsigned", "http")
REPERTOIRE = "/opt/erplibre"

# Le gabarit d'une VM. Le menu ajoute 5 Go de disque pour ERPLibre
# (ERPLIBRE_EXTRA_DISK_GB) : le disque virtuel fait 40 Go, creux.
VCPUS = 4
MEMOIRE_MO = 4096
DISQUE = "35G"
# Ce qu'une installation Odoo 18 de production écrit, à comparer à l'espace
# libre de l'hôte : un qcow2 ne prend que ce qu'on y écrit.
DISQUE_ECRIT_GO = 20
MARGE_RAM_MO = 1024
MARGE_DISQUE_GO = 8

DELAI_CREATION = 1200
DELAI_SSH = 1200
DELAI_INSTALL = 10800
DELAI_MISE_A_JOUR = 7200
DELAI_BASE = 1200
DELAI_ODOO = 600
DELAI_CONTROLE = 180
DELAI_SUDO = 120

# La base sonde et le compte que « -i base » y crée.
BASE_SONDE = "el_web_probe"
COMPTE_SONDE = ("admin", "admin")
# web.base.url posée avant chaque connexion : une valeur qu'Odoo ne peut
# pas produire lui-même, pour qu'une lecture inchangée se voie.
URL_REMISE = "http://reset.invalid"

# Let's Encrypt : des valeurs inventées, sous le domaine réservé .test.
LE_DOMAINE = "erp-essai.exemple.test"
LE_COURRIEL = "admin@exemple.test"

OPTIONS_SSH = [
    "-o",
    "StrictHostKeyChecking=no",
    "-o",
    "UserKnownHostsFile=/dev/null",
    "-o",
    "BatchMode=yes",
    "-o",
    "ConnectTimeout=15",
    "-o",
    "ServerAliveInterval=60",
]


def _erp():
    from script.todo import qemu_erp

    return qemu_erp


def todo_menu():
    """Une instance du TODO du menu, sans son initialisation : seules ses
    méthodes de déploiement servent. sys.argv est posé avant l'import, que
    todo.py lit au chargement."""
    sys.argv = ["todo.py"]
    from script.todo.todo import TODO

    return TODO.__new__(TODO)


def utilisateur_vm():
    from script.todo.deploy_form_lib import VM_USER_DEFAULT

    return VM_USER_DEFAULT


# ── Branche publiée ───────────────────────────────────────────────────────


def _git(*args):
    """La sortie de « git -C RACINE args », ou "" si git échoue."""
    try:
        fini = subprocess.run(
            ["git", "-C", RACINE, *args],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return fini.stdout.strip() if fini.returncode == 0 else ""


def commit_publie(branche):
    """Le commit de origin/<branche> tel que le dernier fetch le connaît,
    ou "". Lu dans les références locales : le plan ne joint pas le
    réseau."""
    return _git(
        "rev-parse", "--verify", "-q", f"refs/remotes/origin/{branche}"
    )


def branche_par_defaut():
    """La branche courante quand origin la porte, sinon « develop »."""
    courante = _git("rev-parse", "--abbrev-ref", "HEAD")
    if courante and courante != "HEAD" and commit_publie(courante):
        return courante
    return "develop"


# ── La spec, comme la CLI la compose ──────────────────────────────────────


def commande_odoo():
    """La commande du profil Odoo ODOO_VERSION, prise au registre."""
    return _erp().get(_erp().APP_ODOO).install_cmd_for(ODOO_VERSION)


def bloc_installation(branche, mode, domaine="", courriel=""):
    """Le bloc « install » de la spec, aux clés que la CLI écrit."""
    erp = _erp()
    cmd = commande_odoo()
    version = erp.get(erp.APP_ODOO).find_version(ODOO_VERSION)
    return {
        "branch": branche,
        "prod": True,
        "access": mode,
        "domain": domaine,
        "email": courriel,
        "label": version.profile_label if version else "",
        "cmd": cmd,
        **erp.choice_fields(cmd),
        "monitor": False,
    }


def spec_de(noms, install, cle_pub=""):
    """La spec d'un déploiement des VM `noms`, à la forme de
    _qemu_collect_options_cli : aucune VM existante, pas de bureau, compte
    par défaut, suivi décoché."""
    todo_cls = type(todo_menu())
    vms = [
        todo_cls._qemu_make_vm(
            DISTRO, VERSION, ARCH, MEMOIRE_MO, DISQUE, VCPUS, nom
        )
        for nom in noms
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


def argv_creation(todo, spec, dry_run=False):
    """La ligne deploy_qemu.py de la première VM de `spec`, celle du menu :
    « sudo -n » en tête hors essai à blanc, « --dry-run » en fin sinon."""
    return todo._qemu_deploy_parts_for(
        spec["vms"][0], spec, dry_run=dry_run, sudo_n=not dry_run
    )


def commande_installation(todo, spec):
    """La commande distante de la première VM de `spec`, composée comme
    _qemu_install_erplibre_vm la compose : sans bureau ni outil, accès web
    de la VM ou, à défaut, du bloc d'installation."""
    erp = _erp()
    install = spec["install"]
    vm = spec["vms"][0]
    acces = erp.vm_access_map([vm], install).get(vm["name"], install)
    return todo._qemu_erplibre_remote_cmd(
        install["branch"],
        install["cmd"],
        install["prod"],
        "",
        spec["python_provider"],
        spec["app_store"],
        todo._qemu_tools_for((), ARCH, "", DISTRO),
        spec["ai_agent"],
        distro=DISTRO,
        keep_login=False,
        web_access=acces,
    )


def ligne_mise_a_jour(todo, cmd):
    """La ligne « git pull && make <cible> » que le guide de connexion
    d'une VM de production annonce, prise à deploy_qemu.erplibre_guide."""
    from script.qemu.deploy_qemu import erplibre_guide

    lignes = erplibre_guide(REPERTOIRE, todo._qemu_make_target(cmd))
    return next(c for c, _fr, _en in lignes if c.startswith("git pull"))


# ── Règles pures, éprouvées par test/test_longtest_qemu_web_access.py ────


def nom_vm(mode, horodatage):
    """Le domaine libvirt d'un mode : la base, le mode, l'horodatage de la
    course. Réduit à [a-z0-9-] : il sert aussi de nom d'hôte et d'alias
    ssh."""
    brut = f"{NOM_BASE}-{mode}-{horodatage}".lower()
    return re.sub(r"[^a-z0-9-]+", "-", brut)


def disposition(coeurs, ram_mo, disque_go, n, memoire=MEMOIRE_MO):
    """« parallele », « sequentiel » ou "" pour `n` VM sur un hôte de
    `coeurs`, `ram_mo` disponibles et `disque_go` libres.

    En parallèle quand les `n` VM tiennent ensemble en RAM et en disque,
    et que leurs vCPU ne dépassent pas les cœurs : un hôte surengagé
    allonge l'installation sans rien prouver de plus. En série quand une
    seule tient ; "" quand aucune."""
    ram = memoire + MARGE_RAM_MO
    disque = DISQUE_ECRIT_GO
    if ram_mo < ram or disque_go < disque + MARGE_DISQUE_GO:
        return ""
    if (
        n > 1
        and ram_mo >= n * memoire + MARGE_RAM_MO
        and disque_go >= n * disque + MARGE_DISQUE_GO
        and coeurs >= n * VCPUS
    ):
        return "parallele"
    return "sequentiel"


def analyser_certificat(texte):
    """(CN, [entrées subjectAltName]) de la sortie de « openssl x509
    -noout -subject -ext subjectAltName ». Les entrées gardent leur forme
    « DNS:nom » et « IP Address:a.b.c.d »."""
    cn = ""
    trouve = re.search(r"CN\s*=\s*([^,/\n]+)", texte or "")
    if trouve:
        cn = trouve.group(1).strip()
    sans = []
    lignes = (texte or "").splitlines()
    for i, ligne in enumerate(lignes):
        if "Subject Alternative Name" in ligne and i + 1 < len(lignes):
            sans = [s.strip() for s in lignes[i + 1].split(",") if s.strip()]
    return cn, sans


def port_websocket_attendu(workers):
    """Le port de /websocket pour la valeur `workers` de config.conf :
    8072 avec des workers, 8069 en mode threadé, où Odoo le sert sur son
    port HTTP."""
    try:
        return 8072 if int(str(workers).strip() or 0) > 0 else 8069
    except ValueError:
        return 8069


def port_websocket_du_site(config_nginx):
    """Le port de l'upstream « …_chat » dans la configuration nginx
    `config_nginx` (sortie de « nginx -T »), ou 0."""
    trouve = re.search(
        r"upstream\s+\S+_chat\s*\{[^}]*?server\s+[\d.]+:(\d+)\s*;",
        config_nginx or "",
    )
    return int(trouve.group(1)) if trouve else 0


def base_attendue(schema, ip, port=None):
    """web.base.url qu'Odoo écrit pour une connexion reçue en `schema`
    sur `ip`, `port` compris quand il est donné."""
    return f"{schema}://{ip}" + (f":{port}" if port else "")


def cas_letsencrypt():
    """[(nom, [(domaine, courriel) par VM], fragment attendu dans un refus)]
    des spécs Let's Encrypt refusées, puis le témoin « valide », dont le
    fragment est None : aucun refus attendu. Les fragments viennent des
    validateurs du registre, dans la langue du menu."""
    acces = _erp().access
    return [
        ("sans-domaine", [("", LE_COURRIEL)], acces.domain_error("")),
        (
            "domaine-invalide",
            [("sans_point", LE_COURRIEL)],
            acces.domain_error("sans_point"),
        ),
        ("sans-courriel", [(LE_DOMAINE, "")], acces.email_error("")),
        (
            "courriel-invalide",
            [(LE_DOMAINE, "admin;id@exemple.test")],
            acces.email_error("admin;id@exemple.test"),
        ),
        (
            "domaine-partage",
            [(LE_DOMAINE, LE_COURRIEL), (LE_DOMAINE, LE_COURRIEL)],
            LE_DOMAINE,
        ),
        ("valide", [(LE_DOMAINE, LE_COURRIEL)], None),
    ]


def spec_letsencrypt(nom_cas, vms, branche="develop"):
    """La spec d'un cas de cas_letsencrypt : une VM par couple, chacune
    avec son domaine et son courriel ; le bloc commun porte ceux de la
    première."""
    erp = _erp()
    noms = [f"{NOM_BASE}-le-{nom_cas}-{i}" for i in range(1, len(vms) + 1)]
    domaine, courriel = vms[0]
    spec = spec_de(
        noms,
        bloc_installation(branche, erp.access.LETSENCRYPT, domaine, courriel),
    )
    for vm, (dom, mel) in zip(spec["vms"], vms):
        vm["access"] = erp.access.LETSENCRYPT
        vm["access_domain"] = dom
        vm["access_email"] = mel
    return spec


def refus_letsencrypt(journal, branche="develop"):
    """{cas: bool} : chaque spec Let's Encrypt fautive est refusée avant
    toute création, le témoin valide ne l'est pas.

    Un cas refusé passe deux épreuves : install_refusals nomme le
    fragment attendu, et _qemu_run_spec rend None sans atteindre la clé
    ssh, première étape qui mène à une création. Une garde remplace cette
    étape et rend False : même un refus manqué ne crée rien. Le témoin
    n'est jugé que par install_refusals et n'est jamais lancé."""
    erp = _erp()
    resultats = {}
    for nom, vms, fragment in cas_letsencrypt():
        spec = spec_letsencrypt(nom, vms, branche)
        refus = erp.install_refusals(spec)
        if fragment is None:
            ok = refus == []
            dire(
                f"    {'✓' if ok else '✗'} le-{nom} : "
                + ("accepté" if ok else f"refusé à tort : {refus}"),
                journal,
            )
            resultats[f"le-{nom}"] = ok
            continue
        todo = todo_menu()
        atteinte = []

        def garde(_spec, atteinte=atteinte):
            atteinte.append(True)
            return False

        todo._qemu_ensure_spec_ssh_key = garde
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            rendu = todo._qemu_run_spec(spec)
        nomme = any(fragment in ligne for ligne in refus)
        ok = nomme and rendu is None and not atteinte
        detail = "; ".join(refus) or "aucun refus"
        dire(f"    {'✓' if ok else '✗'} le-{nom} : {detail}", journal)
        if atteinte:
            dire("      ✗ _qemu_run_spec a passé le refus", journal)
        resultats[f"le-{nom}"] = ok
    return resultats


# ── Hôte : requêtes et commandes ──────────────────────────────────────────


def requete(
    ip,
    port,
    chemin,
    https=False,
    methode="GET",
    corps=None,
    entetes=None,
    lire=True,
):
    """(statut, {en-tête en minuscules: valeur}, corps) d'une requête de
    l'hôte vers la VM, ou (0, {}, b"") sans réponse. HTTPS sans vérifier le
    certificat ; un « Host » dans `entetes` remplace celui de la
    connexion. Aucune redirection n'est suivie. `lire` faux laisse le corps
    non lu et rend b"" : un 101 de websocket garde la connexion ouverte, et
    sa lecture attendrait le délai entier."""
    try:
        if https:
            conn = http.client.HTTPSConnection(
                ip,
                port,
                timeout=DELAI_CONTROLE,
                context=ssl._create_unverified_context(),
            )
        else:
            conn = http.client.HTTPConnection(ip, port, timeout=DELAI_CONTROLE)
        conn.request(methode, chemin, body=corps, headers=entetes or {})
        reponse = conn.getresponse()
        contenu = reponse.read() if lire else b""
        tetes = {k.lower(): v for k, v in reponse.getheaders()}
        conn.close()
        return reponse.status, tetes, contenu
    except (OSError, http.client.HTTPException, ssl.SSLError):
        return 0, {}, b""


def suivre(ip, port, chemin, https=False, sauts=5):
    """Le statut final de `chemin` après au plus `sauts` redirections,
    et les sauts [(statut, Location)]. Une Location relative reste sur la
    même origine ; une absolue y est ramenée si elle désigne `ip`."""
    trajet = []
    for _ in range(sauts + 1):
        statut, tetes, _c = requete(ip, port, chemin, https)
        lieu = tetes.get("location", "")
        trajet.append((statut, lieu))
        if statut not in (301, 302, 303, 307, 308) or not lieu:
            return statut, trajet
        absolu = re.match(r"^(https?)://([^/:]+)(?::(\d+))?(/.*)?$", lieu)
        if absolu:
            if absolu.group(2) != ip:
                return statut, trajet
            https = absolu.group(1) == "https"
            port = int(absolu.group(3) or (443 if https else 80))
            chemin = absolu.group(4) or "/"
        else:
            chemin = lieu if lieu.startswith("/") else "/" + lieu
    return 0, trajet


def certificat_servi(ip):
    """La sortie d'openssl sur le certificat que nginx sert sur ip:443,
    ou ""."""
    try:
        pem = ssl.get_server_certificate((ip, 443), timeout=DELAI_CONTROLE)
        fini = subprocess.run(
            [
                "openssl",
                "x509",
                "-noout",
                "-subject",
                "-ext",
                "subjectAltName",
            ],
            input=pem,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, ssl.SSLError, subprocess.SubprocessError):
        return ""
    return fini.stdout if fini.returncode == 0 else ""


def ssh_base(cible, identite=""):
    argv = ["ssh"] + OPTIONS_SSH
    if identite:
        argv += ["-i", identite]
    return argv + [cible]


def _ajouter(log, texte):
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(texte.rstrip("\n") + "\n")


def lancer(argv, log, delai):
    """Lance `argv`, sortie ajoutée au journal `log`. Rend le code de
    retour, ou None quand la commande n'aboutit pas dans son délai."""
    try:
        with open(log, "a", encoding="utf-8") as fh:
            fini = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=fh,
                stderr=subprocess.STDOUT,
                timeout=delai,
            )
    except (OSError, subprocess.SubprocessError) as souci:
        _ajouter(log, f"✗ {argv[0]} interrompu : {souci}")
        return None
    return fini.returncode


def rafraichir_sudo(journal):
    """Renouvelle le jeton de sudo ; vrai s'il est valide. « sudo -v »
    devant un terminal, « sudo -n -v » sinon, qui échoue au lieu
    d'attendre un mot de passe que personne ne tape."""
    terminal = sys.stdin is not None and sys.stdin.isatty()
    argv = ["sudo", "-v"] if terminal else ["sudo", "-n", "-v"]
    try:
        fini = subprocess.run(argv, timeout=DELAI_SUDO)
    except (OSError, subprocess.SubprocessError) as souci:
        dire(f"  ✗ {' '.join(argv)} : {souci}", journal)
        return False
    if fini.returncode != 0:
        dire(f"  ✗ {' '.join(argv)} a échoué", journal)
    return fini.returncode == 0


# ── La course ─────────────────────────────────────────────────────────────


class Course:
    """Le rapport d'une course, réécrit à chaque changement, sous verrou :
    les VM avancent chacune dans son fil.

    Sa forme est le contrat du défaire partagé (descente.py) : « outil »
    filtre les rapports, « pid » empêche de détruire sous une course
    vivante, « etages » nomme une entrée de niveau 1 par VM encore en vie.
    « vms » et « letsencrypt » sont à ce test seul."""

    def __init__(self, args, journal, dossier):
        self.args = args
        self.journal = journal
        self.dossier = dossier
        self.horodatage = os.path.basename(dossier)[len(NOM_BASE) + 1 :]
        self.chemin = journal[:-4] + (
            "-dryrun.json" if args.dry_run else ".json"
        )
        self.verrou = threading.Lock()
        self.rapport = {
            "outil": OUTIL,
            "dry_run": args.dry_run,
            "pid": os.getpid(),
            "branche": args.branche,
            "commit_publie": commit_publie(args.branche),
            "head_local": _git("rev-parse", "HEAD"),
            "etages": [],
            "vms": {},
            "letsencrypt": {},
        }

    def ecrire(self):
        with self.verrou:
            with open(self.chemin, "w", encoding="utf-8") as fh:
                json.dump(self.rapport, fh, indent=2)

    def inscrire(self, etage):
        """Inscrit la VM avant sa création : une course qui meurt en route
        laisse de quoi la défaire. `etage` reste l'objet du rapport, qu'on
        complète sous `verrou` puis qu'on réécrit par ecrire()."""
        with self.verrou:
            self.rapport["etages"].append(etage)
        self.ecrire()

    def retirer(self, etage):
        with self.verrou:
            self.rapport["etages"].remove(etage)
        self.ecrire()

    def noter_vm(self, mode, etat):
        """Copie l'état de la VM au rapport. La copie est prise dans le fil
        de la VM, seul à modifier `etat` : json.dump ne parcourt jamais un
        dictionnaire qu'un autre fil agrandit."""
        copie = copy.deepcopy(etat)
        with self.verrou:
            self.rapport["vms"][mode] = copie
        self.ecrire()

    def log_de(self, mode):
        return os.path.join(self.dossier, f"{mode}.log")


def chemins_de_course():
    """(journal, dossier) de la course : le dossier porte le nom du
    journal sans extension et reçoit un « .log » par VM. dernier_rapport ne
    lit que les « .json » du premier niveau."""
    base = os.path.expanduser(
        f"~/.erplibre/longtest/{NOM_BASE}-{time.strftime('%Y%m%d-%H%M%S')}"
    )
    os.makedirs(os.path.dirname(base), exist_ok=True)
    return base + ".log", base


class VmEprouvee:
    """Une VM de la course et les contrôles qu'on y mène.

    Chaque contrôle s'inscrit dans `controles` sous un nom unique, avec un
    détail qui va au journal de la VM : le premier faux nomme le verdict."""

    def __init__(self, course, mode):
        self.course = course
        self.mode = mode
        self.nom = nom_vm(mode, course.horodatage)
        self.log = course.log_de(mode)
        self.todo = todo_menu()
        self.utilisateur = utilisateur_vm()
        pub = cle_publique()
        self.identite = self.todo._ssh_private_key(pub) if pub else ""
        self.spec = spec_de(
            [self.nom], bloc_installation(course.args.branche, mode), pub
        )
        self.ip = ""
        self.etat = {
            "nom": self.nom,
            "ip": "",
            "echec": "",
            "controles": {},
            "notes": [],
        }

    @property
    def cible(self):
        return f"{self.utilisateur}@{self.ip}"

    def dire(self, texte):
        dire(f"  [{self.mode}] {texte}", self.course.journal)
        _ajouter(self.log, texte)

    def noter(self, nom, ok, detail=""):
        self.etat["controles"][nom] = bool(ok)
        self.dire(
            f"{'✓' if ok else '✗'} {nom}" + (f" : {detail}" if detail else "")
        )
        self.course.noter_vm(self.mode, self.etat)
        return bool(ok)

    def echouer(self, etape):
        self.etat["echec"] = self.etat["echec"] or etape
        self.course.noter_vm(self.mode, self.etat)
        return False

    def invite(self, commande, delai=DELAI_CONTROLE):
        """(code, sortie) d'une commande dans la VM ; code None quand ssh
        n'aboutit pas dans le délai."""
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
        _ajouter(
            self.log,
            f"$ {commande}\n{fini.stdout}{fini.stderr}(code {fini.returncode})",
        )
        return fini.returncode, fini.stdout.strip()

    def invite_journal(self, commande, delai):
        """Code de retour d'une longue commande dans la VM, sortie au
        journal de la VM, ou None hors délai."""
        _ajouter(self.log, f"$ {commande}")
        return lancer(
            ssh_base(self.cible, self.identite) + [commande], self.log, delai
        )

    # ── Création et installation ──

    def creer(self):
        argv = argv_creation(self.todo, self.spec)
        self.dire("création : " + " ".join(shlex.quote(a) for a in argv))
        if Descente.uuid_libvirt(self.nom):
            self.dire(f"✗ {self.nom} existe déjà, elle n'est pas à la course")
            return self.echouer("vm-existante")
        # Inscrite avant la création, sans UUID : une course tuée pendant
        # deploy_qemu.py laisse un rapport qui nomme la VM, et le défaire la
        # cherche alors par son nom. L'UUID s'y ajoute dès que le domaine
        # existe ; l'entrée part si une création finie n'en a laissé aucun.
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

    def joindre(self):
        self.ip = self.todo._qemu_vm_ip(self.nom, timeout=DELAI_SSH) or ""
        self.etat["ip"] = self.ip
        if not self.ip:
            self.dire("✗ aucune adresse")
            return self.echouer("adresse")
        with self.course.verrou:
            self.todo._write_ssh_config_entry(
                self.nom,
                self.utilisateur,
                self.ip,
                identity_file=self.identite or None,
            )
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
            DELAI_INSTALL,
        )
        self.etat["secondes_installation"] = int(time.time() - debut)
        return self.noter("installation", code == 0, f"code {code}")

    # ── Sondes ──

    def odoo_repond(self, delai=DELAI_ODOO):
        """Vrai dès qu'Odoo rend un code [1-4]xx sur 127.0.0.1:8069 dans
        la VM."""
        fin = time.time() + delai
        while time.time() < fin:
            _code, sortie = self.invite(
                "curl -s -o /dev/null -m 10 -w '%{http_code}'"
                " http://127.0.0.1:8069/web/login || true"
            )
            if re.fullmatch(r"[1-4]\d\d", sortie or ""):
                return True
            time.sleep(10)
        return False

    def psql(self, requete_sql):
        """(code, sortie) de `requete_sql` sur la base sonde, sous le
        db_user de config.conf, par le socket local."""
        conf = shlex.quote(f"{REPERTOIRE}/config.conf")
        return self.invite(
            f"U=$(sed -n 's/^db_user *= *//p' {conf} | head -n1); "
            'cd / && psql -XAt -U "${U:-$(whoami)}" '
            f"-d {BASE_SONDE} -c {shlex.quote(requete_sql)}"
        )

    def creer_base_sonde(self):
        """La base sonde, par l'odoo-bin du dépôt, sans HTTP : le service
        garde son port. Rend vrai quand le compte admin y existe."""
        code = self.invite_journal(
            f"cd {REPERTOIRE} && ./odoo_bin.sh -c config.conf"
            f" -d {BASE_SONDE} -i base --stop-after-init --no-http",
            DELAI_BASE,
        )
        _c, compte = self.psql(
            f"select login from res_users where login = '{COMPTE_SONDE[0]}'"
        )
        return self.noter(
            "base-sonde",
            code == 0 and compte == COMPTE_SONDE[0],
            f"code {code}",
        )

    def base_url(self, port, https=False, entetes=None):
        """web.base.url après une connexion admin reçue par nginx sur
        `port`, remise d'abord à URL_REMISE ; "" si la remise ou la
        connexion échoue. Sans remise prouvée, la valeur lue pourrait être
        celle qu'un contrôle précédent a laissée : la remise s'inscrit
        alors en contrôle faux, « base-url-remise »."""
        code, sortie = self.psql(
            f"update ir_config_parameter set value = '{URL_REMISE}'"
            " where key = 'web.base.url'"
        )
        if code != 0 or (sortie or "").strip() != "UPDATE 1":
            self.noter("base-url-remise", False, f"code {code}, {sortie!r}")
            return ""
        corps = json.dumps(
            {
                "jsonrpc": "2.0",
                "method": "call",
                "params": {
                    "db": BASE_SONDE,
                    "login": COMPTE_SONDE[0],
                    "password": COMPTE_SONDE[1],
                },
            }
        )
        tetes = {"Content-Type": "application/json", **(entetes or {})}
        statut, _t, contenu = requete(
            self.ip,
            port,
            "/web/session/authenticate",
            https=https,
            methode="POST",
            corps=corps,
            entetes=tetes,
        )
        try:
            uid = (json.loads(contenu or b"{}").get("result") or {}).get("uid")
        except (ValueError, AttributeError):
            uid = None
        _ajouter(self.log, f"authenticate : HTTP {statut}, uid {uid}")
        if not uid:
            return ""
        _c, valeur = self.psql(
            "select value from ir_config_parameter"
            " where key = 'web.base.url'"
        )
        return valeur

    def controler_base_url(self, nom, attendue, port, https, entetes=None):
        lue = self.base_url(port, https, entetes)
        return self.noter(
            nom, lue == attendue, f"{lue!r}, attendu {attendue!r}"
        )

    def controler_proxy_mode(self, suffixe=""):
        conf = f"{REPERTOIRE}/config.conf"
        code, _s = self.invite(f"grep -Eq '^proxy_mode *= *True' {conf}")
        if not suffixe:
            self.noter("proxy-mode-config", code == 0)
        _c, unite = self.invite("systemctl cat erplibre.service")
        self.noter(
            "proxy-mode-unite" + suffixe,
            "--proxy-mode" in unite,
            "complément systemd",
        )
        _c, n = self.invite(
            "ps -eo args= | grep -c '[o]doo-bin.*--proxy-mode'"
        )
        self.noter(
            "proxy-mode-processus" + suffixe,
            (n or "0").strip() not in ("", "0"),
            f"{n or 0} processus",
        )
        return code == 0

    def attendre_odoo(self):
        """Attend qu'Odoo réponde dans la VM, au plus DELAI_ODOO. La
        commande d'installation finit sur le redémarrage du service mis en
        mode proxy (Type=simple : systemctl rend la main aussitôt), et un
        contrôle lancé avant que 8069 n'écoute échouerait sans faute."""
        return self.noter("odoo-demarre", self.odoo_repond())

    def controler_8069(self):
        statut, trajet = suivre(self.ip, 8069, "/web/login")
        return self.noter("odoo-8069", statut == 200, f"{trajet}")

    def controler_websocket(self, https):
        _c, conf = self.invite(
            f"sed -n 's/^workers *= *//p' {REPERTOIRE}/config.conf | head -n1"
        )
        attendu = port_websocket_attendu(conf)
        _c, site = self.invite("sudo nginx -T 2>/dev/null")
        port = port_websocket_du_site(site)
        self.noter(
            "websocket-port",
            port == attendu,
            f"upstream {port}, workers {conf or '—'} → {attendu}",
        )
        statut, _t, _c = requete(
            self.ip,
            443 if https else 80,
            "/websocket",
            https=https,
            entetes={
                "Connection": "Upgrade",
                "Upgrade": "websocket",
                "Sec-WebSocket-Version": "13",
                "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
                "Origin": f"{'https' if https else 'http'}://{self.ip}",
            },
            lire=False,
        )
        # Odoo 18 refuse la poignée de main sans « Origin » (400), et en
        # dégrade la session quand l'origine ne répète pas l'hôte et le
        # schéma de la requête. Seul 101 prouve la montée en websocket à
        # travers nginx : un 400, un 404 ou un 426 sortent d'une poignée de
        # main qui n'a pas eu lieu, et nginx ne relaie la montée que si son
        # bloc /websocket parle HTTP/1.1 à l'upstream
        # (« proxy_http_version 1.1 »). 502 à 504 : nginx ne joint pas
        # l'upstream ; 0 : rien ne répond.
        return self.noter(
            "websocket-repond",
            statut == 101,
            f"HTTP {statut}, attendu 101",
        )

    # ── Les deux modes ──

    def controler_selfsigned(self):
        self.attendre_odoo()
        self.controler_8069()
        self.creer_base_sonde()
        statut, trajet = suivre(self.ip, 443, "/web/login", https=True)
        self.noter("https-login", statut == 200, f"{trajet}")
        statut, tetes, _c = requete(self.ip, 80, "/")
        lieu = tetes.get("location", "")
        self.noter(
            "http-redirige-https",
            statut in (301, 308) and lieu.startswith(f"https://{self.ip}/"),
            f"HTTP {statut} → {lieu or '—'}",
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
        _c, droits = self.invite(
            "sudo stat -c '%a %U %G' /etc/ssl/erplibre/privkey.pem"
        )
        self.noter("cle-0600-root", droits == "600 root root", droits)
        self.controler_proxy_mode()
        self.controler_websocket(https=True)
        self.controler_base_url(
            "base-url-https", base_attendue("https", self.ip), 443, True
        )
        self.survivre()

    def survivre(self):
        """La ligne de mise à jour du guide, puis la régénération de
        config.conf et un redémarrage : le mode proxy doit tenir."""
        if self.course.args.mise_a_jour == "guide":
            ligne = ligne_mise_a_jour(self.todo, commande_odoo())
            code = self.invite_journal(
                f"cd {REPERTOIRE} && {ligne}", DELAI_MISE_A_JOUR
            )
            self.noter("ligne-du-guide", code == 0, f"{ligne} : code {code}")
        code = self.invite_journal(
            f"cd {REPERTOIRE} && ./script/generate_config.sh", DELAI_BASE
        )
        self.noter("config-regeneree", code == 0, f"code {code}")
        retire, _s = self.invite(
            f"grep -Eq '^proxy_mode *= *True' {REPERTOIRE}/config.conf"
        )
        note = (
            "config.conf régénéré sans proxy_mode"
            if retire
            else "config.conf garde proxy_mode : la survie n'est pas"
            " mise à l'épreuve par ce fichier"
        )
        self.etat["notes"].append(note)
        self.dire(f"note : {note}")
        code, _s = self.invite("sudo systemctl restart erplibre.service")
        self.noter("odoo-relance", code == 0 and self.odoo_repond())
        self.controler_proxy_mode("-apres")
        statut, trajet = suivre(self.ip, 443, "/web/login", https=True)
        self.noter("https-login-apres", statut == 200, f"{trajet}")
        self.controler_base_url(
            "base-url-https-apres", base_attendue("https", self.ip), 443, True
        )

    def controler_http(self):
        self.attendre_odoo()
        self.controler_8069()
        self.creer_base_sonde()
        statut, trajet = suivre(self.ip, 80, "/web/login")
        self.noter("http-login", statut == 200, f"{trajet}")
        self.controler_proxy_mode()
        self.controler_websocket(https=False)
        _c, site = self.invite("sudo nginx -T 2>/dev/null")
        self.noter(
            "en-tete-proto-transmis",
            "$http_x_forwarded_proto $erplibre_forwarded_proto" in site
            and "X-Forwarded-Proto $erplibre_forwarded_proto" in site,
            "map et proxy_set_header du site",
        )
        self.controler_base_url(
            "base-url-sans-en-tete", base_attendue("http", self.ip), 80, False
        )
        tunnel = _erp().access.get(_erp().access.HTTP).tunnel_port
        self.controler_base_url(
            "base-url-tls-amont",
            base_attendue("https", self.ip, tunnel),
            80,
            False,
            {"X-Forwarded-Proto": "https", "Host": f"{self.ip}:{tunnel}"},
        )

    def mener(self):
        """De la création au verdict ; l'état reste au rapport."""
        debut = time.time()
        try:
            if self.creer() and self.joindre() and self.installer():
                if self.mode == _erp().access.SELF_SIGNED:
                    self.controler_selfsigned()
                else:
                    self.controler_http()
        except Exception as souci:  # noqa: BLE001 - une VM, pas la course
            self.dire(f"✗ exception : {souci!r}")
            self.echouer(f"exception ({souci})")
        rates = [n for n, ok in self.etat["controles"].items() if not ok]
        if rates and not self.etat["echec"]:
            self.etat["echec"] = rates[0]
        self.etat["secondes"] = int(time.time() - debut)
        self.course.noter_vm(self.mode, self.etat)
        return self.etat


# ── Plan, prérequis, défaire ──────────────────────────────────────────────


def annoncer(course, modes, journal, mode_course):
    args = course.args
    publie = course.rapport["commit_publie"]
    dire(
        f"  {len(modes)} VM {DISTRO} {VERSION}, Odoo {ODOO_VERSION},"
        f" production ; chacune {VCPUS} vCPU, {MEMOIRE_MO} Mo, {DISQUE}"
        " + la marge ERPLibre du menu",
        journal,
    )
    dire(
        f"  branche clonée par l'invité : {args.branche}"
        f" (origin : {publie[:12] if publie else 'INCONNUE du dernier fetch'})",
        journal,
    )
    head = course.rapport["head_local"]
    if publie and head and head != publie:
        dire(
            "  ⚠ HEAD local diffère du commit publié : la commande et le kit"
            " nginx viennent du checkout, le clone de l'invité non",
            journal,
        )
    dire(f"  disposition : {mode_course or 'AUCUNE VM NE TIENT'}", journal)
    dire(
        "  après installation, VM auto-signée : "
        + (
            "ligne du guide, puis generate_config.sh"
            if args.mise_a_jour == "guide"
            else "generate_config.sh seul"
        )
        + ", redémarrage, mode proxy rejugé",
        journal,
    )


def prerequis(journal):
    """Les manques qui empêchent une course réelle, nommés avant toute
    création."""
    manque = []
    if not os.path.exists("/dev/kvm"):
        manque.append("/dev/kvm absent")
    for outil in ("ssh", "openssl", "virsh"):
        if not shutil.which(outil):
            manque.append(f"{outil} introuvable")
    if not cle_publique():
        manque.append("aucune clé ssh publique dans ~/.ssh")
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
        "--modes",
        default=",".join(MODES_VM),
        help=f"modes à VM, parmi {','.join(MODES_VM)}",
    )
    parseur.add_argument(
        "--mise-a-jour",
        choices=("guide", "config"),
        default="guide",
        help="guide : la ligne du guide puis generate_config.sh ;"
        " config : generate_config.sh seul",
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

    # `detruire_une` défait une VM IMBRIQUÉE ; ce test n'en crée aucune, et
    # le défaire partagé ne l'appelle donc jamais. Elle le dit plutôt que
    # d'être None.
    def pas_d_imbrique(parent_alias, identite, nom, log=None):
        dire(f"      ✗ {nom} : ce test ne crée pas de VM imbriquée", log)
        return False

    if args.detruire:
        famille = Famille(OUTIL, NOM_BASE, pas_d_imbrique)
        return detruire(famille, journal, dry_run=args.dry_run)

    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    inconnus = [m for m in modes if m not in MODES_VM]
    if inconnus or not modes:
        dire(f"  ✗ modes inconnus : {', '.join(inconnus) or '—'}", journal)
        return 1

    dire(f"  journal : {journal}", journal)
    course = Course(args, journal, dossier)
    coeurs, ram, disque = capacite_hote()
    dire(
        f"  machine locale : {coeurs} cœurs, {ram} Mo disponibles,"
        f" {disque} Go de disque",
        journal,
    )
    mode_course = disposition(coeurs, ram, disque, len(modes))
    if args.sequentiel and mode_course:
        mode_course = "sequentiel"
    annoncer(course, modes, journal, mode_course)

    dire("  Let's Encrypt, refus sans VM :", journal)
    course.rapport["letsencrypt"] = refus_letsencrypt(journal, args.branche)
    course.ecrire()

    if args.dry_run:
        todo = todo_menu()
        for mode in modes:
            vm = VmEprouvee(course, mode)
            dire(f"  [{mode}] {vm.nom}", journal)
            argv_vm = argv_creation(todo, vm.spec, dry_run=True)
            dire("      " + " ".join(shlex.quote(a) for a in argv_vm), journal)
            commande = commande_installation(todo, vm.spec)
            dire(
                f"      installation : {len(commande)} caractères de"
                " commande distante, celle du menu",
                journal,
            )
        dire(
            "  ligne du guide : " + ligne_mise_a_jour(todo, commande_odoo()),
            journal,
        )
        prerequis(journal)
        course.ecrire()
        dire(f"  rapport : {course.chemin}", journal)
        dire("  --dry-run : rien n'a été créé.", journal)
        return 0 if all(course.rapport["letsencrypt"].values()) else 1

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
    if not prerequis(journal) or not rafraichir_sudo(journal):
        return 1
    os.makedirs(dossier, exist_ok=True)
    course.ecrire()
    dire(f"  rapport : {course.chemin}", journal)

    vms = [VmEprouvee(course, mode) for mode in modes]
    fils = len(vms) if mode_course == "parallele" else 1
    with ThreadPoolExecutor(max_workers=fils) as pool:
        etats = list(pool.map(lambda vm: vm.mener(), vms))

    ok_le = all(course.rapport["letsencrypt"].values())
    ok_vms = True
    for mode, etat in zip(modes, etats):
        ok = not etat["echec"] and all(etat["controles"].values())
        ok_vms = ok_vms and ok
        marque = "✅" if ok else f"❌ ({etat['echec']})"
        dire(f"  {marque} {mode} : {etat['nom']} {etat['ip']}", journal)
    dire(f"  {'✅' if ok_le else '❌'} Let's Encrypt : refus", journal)

    if ok_vms and not args.garder:
        debout = defaire_la_course(course, journal)
        if debout:
            dire(f"  ✗ toujours en vie : {', '.join(debout)}", journal)
    if course.rapport["etages"]:
        dire(
            f"  {len(course.rapport['etages'])} VM gardée(s) pour inspection"
            " ; pour les défaire : ./long_test/qemu_web_access.py --detruire",
            journal,
        )
    return 0 if ok_vms and ok_le else 1


if __name__ == "__main__":
    sys.exit(mener(sys.argv[1:]))
