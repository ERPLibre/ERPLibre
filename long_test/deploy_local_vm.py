#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le moteur deploy_local déploie-t-il pour de vrai, sur une VM jetable ?

Une VM neuve (Ubuntu 24.04 par défaut, Debian 12 avec --distro debian
--version 12) est créée par deploy_qemu.py, puis chaque phase lance la
ligne de commande du moteur, « python3 -m script.deploy_local », comme un
opérateur le ferait, contre cette VM jointe par SSH — par l'alias que la
course écrit dans ~/.ssh/config (--acces alias, le défaut), ou par adresse,
compte et clé donnés en clair (--acces explicite) :

1. vm : la VM créée, nommée au rapport avec son UUID, joignable en ssh,
   cloud-init fini et les listes apt à jour ;
2. probe : « probe » répond, sur un rapport non vide ;
3. docker : le moteur de conteneurs posé par install_container.sh ;
   « probe --config » ne bloque pas ; « apply deploy » d'un workspace
   Docker (image publiée, nginx, certificat auto-signé) ; Odoo répond par
   nginx, vu de cette machine ;
4. redeploy : le même workspace redéployé sur d'autres ports ; le nouveau
   port écoute, l'ancien non, et Odoo répond encore par nginx ;
5. git : un second workspace, git clone sous une unité systemd ; l'unité
   est active et Odoo répond sur son port, vu de cette machine ;
6. firewall : l'état d'avant relevé, « firewall plan » puis « apply » ;
   une NOUVELLE connexion ssh passe (la garde anti-verrouillage n'a pas
   sauté), un outil est actif, aucune garde en attente, nginx répond, le
   port d'Odoo du workspace Docker est fermé de l'extérieur ;
7. fail2ban : « fail2ban apply », puis « fail2ban-client -t » et la
   prison sshd sur la VM ;
8. check-external : SSH, port 80 et ports d'Odoo comme attendus ; le
   certificat auto-signé est la seule raison admise d'un HTTPS refusé ;
9. firewall-remove : « firewall remove », une nouvelle connexion ssh
   passe, et l'état relu est celui d'avant la phase 6.

Les phases partagent une seule VM, dans cet ordre : chacune part de l'état
que laissent celles dont elle dépend (DEPENDANCES). Une phase qui échoue
arrête celles-là, et le verdict nomme le premier contrôle tombé :
FAILED(redeploy-odoo). --phases n'en lance qu'une partie, dépendances
comprises. Chaque phase écrit une ligne PASS ou FAIL ; le code de sortie
n'est 0 que si toutes ont réussi, nettoyage compris.

Il vit dans long_test/ et non dans test/ : il crée une vraie VM et y
installe deux Odoo, l'un par une image Docker, l'autre par make.

CE QU'IL TOUCHE, ET COMMENT IL LE DÉFAIT

Le rapport nomme la VM AVANT sa création, puis son UUID, et l'adresse que
--acces explicite inscrit dans ~/.ssh/known_hosts. « --detruire » ne
défait que ce domaine, et seulement s'il porte encore cet UUID, l'entrée
~/.ssh/config qui le nomme et cette ligne de known_hosts.

  ./long_test/deploy_local_vm.py                          # les neuf phases
  ./long_test/deploy_local_vm.py --distro debian --version 12
  ./long_test/deploy_local_vm.py --phases docker,redeploy # vm comprise
  ./long_test/deploy_local_vm.py --dry-run                # le plan, rien de créé
  ./long_test/deploy_local_vm.py --garder                 # garder la VM
  ./long_test/deploy_local_vm.py --detruire               # défaire la course
"""

import argparse
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import time

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)
sys.path.insert(0, os.path.join(RACINE, "long_test"))

from deep_qemu import PREPARE_APT_CMD  # noqa: E402
from descente import (  # noqa: E402
    Descente,
    autre_descente,
    capacite_hote,
    cle_publique,
    descente_vivante,
    detruire_etage1,
    dire,
    drapeaux_cache,
    retirer_alias,
)
from install_erplibre_home import (  # noqa: E402
    UTILISATEUR,
    adresse_de,
    attendre_ssh,
    rafraichir_sudo,
    ssh_base,
)

OUTIL = "deploy_local_vm"
NOM_BASE = "deploy-local"

DEPLOY = os.path.join(RACINE, "script/qemu/deploy_qemu.py")
PYTHON_VENV = os.path.join(RACINE, ".venv.erplibre/bin/python")
INSTALL_CONTENEUR = os.path.join(RACINE, "script/install/install_container.sh")

# Les systèmes que la course sait mener : la version par défaut de chaque
# distribution. deploy_qemu.py porte les deux images ; install_container.sh
# y trouve Docker et sa composition dans les dépôts de la distribution.
SYSTEMES = {"ubuntu": ("24.04",), "debian": ("12",)}
DISTRO_DEFAUT = "ubuntu"

# La VM : deux Odoo, deux PostgreSQL et une image Docker de quelques Gio.
VCPUS = 4
RAM_MIB = 6144
DISQUE_GO = 40
MARGE_RAM_MIB = 1024
MARGE_DISQUE_GO = 5

# Les workspaces, sous le HOME du compte de la VM : le moteur développe
# « ~ » avec le HOME de la cible. Le domaine est réservé à la
# documentation (RFC 6761) : seul --resolve de curl le fait pointer sur la
# VM, aucun DNS n'est touché.
WS_DOCKER = "~/erplibre_dl_docker"
WS_GIT = "~/erplibre_dl_git"
SERVICE_GIT = "erplibre_dl_git"
DOMAINE = "deploy-local.example.test"
PORTS_DOCKER = {"http": 8169, "longpolling": 8172}
PORTS_REDEPLOY = {"http": 8269, "longpolling": 8272}
PORTS_GIT = {"http": 8369, "longpolling": 8372}

# La route d'Odoo qui répond sans base ni session (auth="none") : elle
# prouve qu'Odoo lui-même répond, pas seulement nginx.
ROUTE_VERSION = "/web/webclient/version_info"
CORPS_VERSION = '{"jsonrpc": "2.0", "method": "call", "params": {}}'

PHASES = (
    "vm",
    "probe",
    "docker",
    "redeploy",
    "git",
    "firewall",
    "fail2ban",
    "check-external",
    "firewall-remove",
)
DEPENDANCES = {
    "vm": (),
    "probe": ("vm",),
    "docker": ("vm",),
    "redeploy": ("docker",),
    "git": ("vm",),
    "firewall": ("redeploy",),
    "fail2ban": ("firewall",),
    "check-external": ("firewall",),
    "firewall-remove": ("firewall",),
}
DESCRIPTION = {
    "vm": "VM créée par deploy_qemu.py, joignable, apt prêt",
    "probe": "probe : le rapport des sondes de l'hôte",
    "docker": "Docker posé, probe --config, apply deploy (image, nginx,"
    " auto-signé), Odoo par nginx",
    "redeploy": f"apply deploy sur le port {PORTS_REDEPLOY['http']}, Odoo par nginx",
    "git": "second workspace git clone sous systemd, Odoo sur son port",
    "firewall": "firewall plan, apply, status ; ssh neuf, garde désarmée",
    "fail2ban": "fail2ban apply, fail2ban-client -t, prison sshd",
    "check-external": "check-external : SSH, 80, ports d'Odoo, HTTPS",
    "firewall-remove": "firewall remove ; ssh neuf, état d'avant rendu",
}

# Les attentes, en secondes.
DELAI_CREATION = 1800
DELAI_SSH = 600
DELAI_PREPARATION = 1800
DELAI_MOTEUR = 900
DELAI_DOCKER = 3600
DELAI_GIT = 3 * 3600
DELAI_ODOO = 900
DELAI_CURL = 20
DELAI_TCP = 5

# Les champs de `firewall status --json` qui disent l'état de l'hôte, hors
# de ce que le paquet installé ajoute : la présence d'un outil et sa
# version restent après « remove », qui ne désinstalle rien.
CHAMPS_PARE_FEU = (
    "ufw_active",
    "ufw_added",
    "firewalld_running",
    "firewalld_policy",
    "nft_table",
    "nft_unit_active",
    "rollback_armed",
    "guard_pending",
)


# ---------------------------------------------------------------------------
# Ce qui se calcule sans rien toucher : noms, commandes, configs, lectures.
# ---------------------------------------------------------------------------


def systeme_valide(distro, version):
    """Vrai quand la course sait mener `distro` `version`."""
    return version in SYSTEMES.get(distro, ())


def nom_vm(distro, version, horodatage):
    """La VM de la course : NOM_BASE, le système et l'horodatage.

    [a-z0-9-] seulement, le point de la version retiré : le nom sert aussi
    d'alias ssh et de nom d'hôte, où un point sépare les domaines.
    """
    return f"{NOM_BASE}-{distro}-{version.replace('.', '')}-{horodatage}"


def argv_deploiement(nom, distro, version, cle_pub="", drapeaux=()):
    """deploy_qemu.py pour la VM, sans « sudo » : le système, les tailles,
    la clé ssh, puis `drapeaux` (le cache). --no-upgrade : le moteur fait
    lui-même « apt-get update » avant chaque paquet qu'il pose."""
    argv = [
        PYTHON_VENV,
        DEPLOY,
        "--distro",
        distro,
        "--version",
        version,
        "--name",
        nom,
        "--vcpus",
        str(VCPUS),
        "--memory",
        str(RAM_MIB),
        "--disk-size",
        f"{DISQUE_GO}G",
        "--no-upgrade",
    ]
    if cle_pub:
        argv += ["--ssh-key", cle_pub]
    return argv + list(drapeaux)


def acces_moteur(mode, alias, adresse="", cle=""):
    """Les options globales du moteur qui désignent la VM.

    « alias » : l'entrée de ~/.ssh/config, le compte et la clé lus dans son
    bloc (--ssh-config). « explicite » : l'adresse, UTILISATEUR et la clé
    privée `cle`, sans rien lire de ~/.ssh/config.
    """
    if mode == "alias":
        return ["--ssh-host", alias, "--ssh-config"]
    if mode == "explicite":
        argv = ["--ssh-host", adresse, "--ssh-user", UTILISATEUR]
        return argv + (["--ssh-key", cle] if cle else [])
    raise ValueError(f"accès inconnu : {mode}")


def argv_moteur(acces, *args):
    """« python3 -m script.deploy_local » avec l'accès `acces`, sudo sans
    mot de passe (la VM l'accorde par cloud-init), puis la sous-commande
    `args`. L'interpréteur est celui qui mène la course."""
    return [
        sys.executable,
        "-m",
        "script.deploy_local",
        *acces,
        "--sudo-mode",
        "nopasswd",
        *args,
    ]


def config_docker(ports):
    """La config JSON (DeployConfig.to_dict) du workspace Docker : l'image
    publiée par défaut, nginx devant, un certificat auto-signé pour
    DOMAINE, les ports `ports`."""
    return {
        "workspace": WS_DOCKER,
        "mode": "docker",
        "ports": dict(ports),
        "nginx": True,
        "domains": [DOMAINE],
        "ssl_mode": "selfsigned",
    }


def config_git():
    """La config JSON du workspace git : clone, dépendances système
    (install_os pose aussi PostgreSQL), unité systemd SERVICE_GIT, sans
    nginx : Odoo répond sur PORTS_GIT."""
    return {
        "workspace": WS_GIT,
        "mode": "git",
        "run_mode": "systemd",
        "service_name": SERVICE_GIT,
        "install": True,
        "install_os": True,
        "ports": dict(PORTS_GIT),
    }


def ecrire_config(chemin, config):
    """Écrit `config` en JSON dans `chemin`, mode 0600 comme l'assistant
    écrit les siennes ; rend `chemin`."""
    descripteur = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descripteur, "w", encoding="utf-8") as fh:
        json.dump(config, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return chemin


def argv_version_https(domaine, adresse, port=443):
    """curl vers ROUTE_VERSION par nginx : `domaine` résolu en `adresse`
    pour cette seule requête, certificat non vérifié (auto-signé)."""
    return [
        "curl",
        "-sk",
        "--max-time",
        str(DELAI_CURL),
        "--resolve",
        f"{domaine}:{port}:{adresse}",
        "-H",
        "Content-Type: application/json",
        "-d",
        CORPS_VERSION,
        f"https://{domaine}:{port}{ROUTE_VERSION}",
    ]


def argv_version_http(adresse, port):
    """curl vers ROUTE_VERSION d'un Odoo servi sans nginx."""
    return [
        "curl",
        "-s",
        "--max-time",
        str(DELAI_CURL),
        "-H",
        "Content-Type: application/json",
        "-d",
        CORPS_VERSION,
        f"http://{adresse}:{port}{ROUTE_VERSION}",
    ]


def lire_version(texte):
    """La « server_version » d'une réponse JSON-RPC de ROUTE_VERSION, ""
    pour toute autre réponse (page d'erreur, vide, JSON sans résultat)."""
    try:
        reponse = json.loads(texte or "")
    except ValueError:
        return ""
    if not isinstance(reponse, dict) or not isinstance(reponse.get("result"), dict):
        return ""
    return str(reponse["result"].get("server_version") or "")


def dernier_json(texte):
    """Le dernier objet JSON d'une sortie du moteur en --json (un objet par
    ligne), {} sans aucun."""
    for ligne in reversed((texte or "").splitlines()):
        ligne = ligne.strip()
        if not ligne.startswith("{"):
            continue
        try:
            objet = json.loads(ligne)
        except ValueError:
            continue
        if isinstance(objet, dict):
            return objet
    return {}


def adresses_a_l_ecoute(texte, port):
    """Les adresses locales qui écoutent sur `port` d'après « ss -Hltn »
    (4e colonne « adresse:port », crochets IPv6 retirés)."""
    adresses = []
    for ligne in (texte or "").splitlines():
        champs = ligne.split()
        if len(champs) < 4:
            continue
        adresse, _, lu = champs[3].rpartition(":")
        if lu == str(port):
            adresses.append(adresse.strip("[]"))
    return adresses


def signature_pare_feu(faits):
    """L'état du pare-feu à comparer avant et après, tiré du dict
    « firewall » de `firewall status --json`.

    None et False se valent (une lecture indéterminée ou un outil absent ne
    filtre rien) ; les règles ajoutées se comparent triées.
    """
    signature = {}
    for champ in CHAMPS_PARE_FEU:
        valeur = (faits or {}).get(champ)
        if champ == "ufw_added":
            valeur = sorted(valeur or [])
        elif valeur in (None, False):
            valeur = False
        signature[champ] = valeur
    return signature


def pare_feu_actif(signature):
    """Vrai quand un des trois outils filtre : ufw actif, firewalld en
    marche, ou notre table nftables chargée."""
    return bool(
        signature.get("ufw_active")
        or signature.get("firewalld_running")
        or signature.get("nft_table")
    )


def ecarts_pare_feu(avant, apres):
    """Les champs de deux signatures qui diffèrent, triés."""
    return sorted(c for c in CHAMPS_PARE_FEU if avant.get(c) != apres.get(c))


def juger_externe(rapport, domaine, ports_fermes):
    """Les écarts d'un rapport de `check-external --json` (son objet
    « report »), [] quand tout est comme attendu.

    SSH, port 80 et chaque port de `ports_fermes` : « ok ». HTTPS de
    `domaine` : « ok », ou « block » pour la seule raison d'un certificat
    non vérifié — l'auto-signé que la course a demandé.
    """
    items = {i.get("key"): i for i in (rapport or {}).get("items") or []}
    attendus = ["external.ssh", "external.web.80"]
    attendus += [f"external.odoo.{p}" for p in ports_fermes]
    ecarts = []
    for cle in attendus:
        item = items.get(cle)
        if item is None:
            ecarts.append(f"{cle} absent")
        elif item.get("status") != "ok":
            ecarts.append(f"{cle} {item.get('status')} ({item.get('value')})")
    cle = f"external.https.{domaine}"
    item = items.get(cle)
    if item is None:
        ecarts.append(f"{cle} absent")
    elif item.get("status") != "ok":
        valeur = item.get("value") or {}
        auto_signe = (
            item.get("status") == "block"
            and isinstance(valeur, dict)
            and valeur.get("verified") is False
        )
        if not auto_signe:
            ecarts.append(f"{cle} {item.get('status')} ({valeur})")
    return ecarts


def phases_choisies(texte=""):
    """Les phases à lancer, dans l'ordre de PHASES : celles de `texte`
    (« a,b »), plus chacune dont elles dépendent ; toutes sans `texte`.
    Lève ValueError sur un nom inconnu."""
    if not texte:
        return list(PHASES)
    voulues = [p.strip() for p in texte.split(",") if p.strip()]
    inconnues = [p for p in voulues if p not in DEPENDANCES]
    if inconnues:
        raise ValueError(", ".join(inconnues))
    retenues = set()
    pile = list(voulues)
    while pile:
        phase = pile.pop()
        if phase not in retenues:
            retenues.add(phase)
            pile.extend(DEPENDANCES[phase])
    return [p for p in PHASES if p in retenues]


def bloquee_par(phase, verdicts):
    """Les phases dont `phase` dépend et qui n'ont pas réussi, d'après
    `verdicts` ({phase: "PASSED" | "FAILED" | "SKIPPED"}). Vide : la phase
    peut partir."""
    return [d for d in DEPENDANCES[phase] if verdicts.get(d, "") != "PASSED"]


def verdict_texte(ligne):
    """« PASSED », « FAILED(contrôle) » ou « SKIPPED(raison) »."""
    if ligne.get("detail"):
        return f"{ligne['verdict']}({ligne['detail']})"
    return ligne["verdict"]


def ligne_verdict(ligne):
    """La ligne PASS / FAIL / SKIP d'une phase, telle que la course
    l'écrit à la fin de la phase."""
    marque = {"PASSED": "PASS", "SKIPPED": "SKIP"}.get(ligne["verdict"], "FAIL")
    return f"  {marque} {ligne['etape']} : {verdict_texte(ligne)}"


def resume(etapes):
    """Le tableau de fin de course, une chaîne par ligne."""
    lignes = [f"  {'phase':<16} {'durée':>8}  verdict"]
    for e in etapes:
        duree = f"{e.get('duree_s', 0):>7.1f}s"
        lignes.append(f"  {e['etape']:<16} {duree}  {verdict_texte(e)}")
    return lignes


def code_sortie(etapes):
    """0 quand chaque phase a réussi, ou que le nettoyage a été sauté À LA
    DEMANDE (--garder) ; 1 sinon."""
    for e in etapes:
        if e["verdict"] == "PASSED":
            continue
        if e["verdict"] == "SKIPPED" and e.get("detail") == "--garder":
            continue
        return 1
    return 0


def etat_tcp(adresse, port, delai=DELAI_TCP):
    """« open » quand une connexion TCP aboutit, « closed » quand elle est
    refusée ou n'aboutit pas dans `delai` secondes."""
    try:
        with socket.create_connection((adresse, port), timeout=delai):
            return "open"
    except OSError:
        return "closed"


# ---------------------------------------------------------------------------
# La course : ce qui touche à l'hôte et à la VM.
# ---------------------------------------------------------------------------


class Echec(Exception):
    """Le premier contrôle tombé d'une phase : son nom fait le verdict."""


def chemins_de_course():
    """(journal, rapport, dossier des configs, horodatage) de la course,
    sous ~/.erplibre/longtest, préfixés de NOM_BASE."""
    horodatage = time.strftime("%Y%m%d-%H%M%S")
    base = os.path.expanduser(f"~/.erplibre/longtest/{NOM_BASE}-{horodatage}")
    os.makedirs(os.path.dirname(base), exist_ok=True)
    return base + ".log", base + ".json", base, horodatage


def attendre_que(sonde, delai, pas=10):
    """La première valeur vraie de `sonde()`, essayée toutes les `pas`
    secondes ; la dernière valeur lue au bout de `delai` secondes."""
    fin = time.time() + delai
    while True:
        valeur = sonde()
        if valeur or time.time() >= fin:
            return valeur
        time.sleep(pas)


class Course:
    """Le rapport et le journal d'une course, et ce qu'elle lance.

    Le rapport suit la forme du défaire partagé (descente.py) : « outil »
    filtre les rapports, « pid » empêche de défaire sous une course vivante,
    « etages » nomme la VM encore en vie avec son UUID, « known_hosts »
    l'adresse que --acces explicite fait inscrire.

    `controle(nom, ok, preuve)` écrit au journal « ── contrôle <nom> :
    réussi|ÉCHEC » et la preuve ; un échec lève Echec(nom).
    """

    def __init__(self, args, journal, chemin, dossier, horodatage):
        self.args = args
        self.journal = journal
        self.chemin = chemin
        self.dossier = dossier
        self.dom = nom_vm(args.distro, args.version, horodatage)
        self.adresse = ""
        self.pare_feu_avant = None
        self.rapport = {
            "outil": OUTIL,
            "dry_run": args.dry_run,
            "pid": os.getpid(),
            "horodatage": horodatage,
            "systeme": f"{args.distro} {args.version}",
            "acces": args.acces,
            "etages": [],
            "known_hosts": [],
            "etapes": [],
        }

    # -- rapport ----------------------------------------------------------

    def ecrire(self):
        with open(self.chemin, "w", encoding="utf-8") as fh:
            json.dump(self.rapport, fh, indent=2)

    def inscrire(self, nom, alias=""):
        """Inscrit le domaine `nom` au rapport, avant sa création."""
        etage = {"niveau": 1, "nom": nom, "uuid": "", "alias": alias, "cree": True}
        self.rapport["etages"].append(etage)
        self.ecrire()
        return etage

    def dire(self, message):
        dire(message, self.journal)

    def controle(self, nom, ok, preuve=""):
        self.dire(f"    ── contrôle {nom} : {'réussi' if ok else 'ÉCHEC'}")
        if preuve:
            self.dire(f"       {preuve}")
        if not ok:
            raise Echec(nom)
        return True

    # -- commandes --------------------------------------------------------

    def lancer(self, argv, delai, entree=None):
        """Code de `argv`, sa sortie et ses erreurs ajoutées au journal.
        Un délai dépassé ou une commande absente rend 124 ou 127."""
        self.dire("    $ " + shlex.join(argv))
        try:
            with open(self.journal, "a", encoding="utf-8") as fh:
                fini = subprocess.run(
                    argv,
                    input=entree,
                    stdin=None if entree is not None else subprocess.DEVNULL,
                    stdout=fh,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=delai,
                    cwd=RACINE,
                )
            code = fini.returncode
        except FileNotFoundError:
            code = 127
        except subprocess.TimeoutExpired:
            code = 124
        self.dire(f"      → {code}")
        return code

    def lire(self, argv, delai, montrer=True):
        """(code, stdout) de `argv` ; stderr va au journal. Pour les
        sorties à lire : le JSON du moteur, curl, ss."""
        if montrer:
            self.dire("    $ " + shlex.join(argv))
        try:
            fini = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=delai,
                cwd=RACINE,
            )
            code, sortie, erreurs = fini.returncode, fini.stdout, fini.stderr
        except FileNotFoundError as souci:
            code, sortie, erreurs = 127, "", str(souci)
        except subprocess.TimeoutExpired:
            code, sortie, erreurs = 124, "", f"délai de {delai} s dépassé"
        if erreurs.strip():
            with open(self.journal, "a", encoding="utf-8") as fh:
                fh.write(erreurs if erreurs.endswith("\n") else erreurs + "\n")
        if montrer:
            self.dire(f"      → {code}")
        return code, sortie

    def acces(self):
        """Les options du moteur qui désignent la VM, selon --acces."""
        pub = cle_publique()
        return acces_moteur(self.args.acces, self.dom, self.adresse, pub[:-4])

    def moteur(self, *args, delai=DELAI_MOTEUR):
        """Le moteur sur la VM, sortie au journal ; rend son code."""
        return self.lancer(argv_moteur(self.acces(), *args), delai)

    def moteur_json(self, *args, delai=DELAI_MOTEUR):
        """(code, dernier objet JSON) du moteur lancé avec --json."""
        code, sortie = self.lire(argv_moteur(self.acces(), "--json", *args), delai)
        with open(self.journal, "a", encoding="utf-8") as fh:
            fh.write(sortie[-4000:])
        return code, dernier_json(sortie)

    def ssh(self, commande, delai=120, entree=None):
        """`commande` sur la VM par une NOUVELLE connexion ssh ; son code."""
        return self.lancer(ssh_base(self.dom) + [commande], delai, entree=entree)

    def ssh_lire(self, commande, delai=120):
        return self.lire(ssh_base(self.dom) + [commande], delai)

    def config(self, nom, contenu):
        """Écrit la config `nom`.json dans le dossier de la course ; rend
        son chemin."""
        os.makedirs(self.dossier, exist_ok=True)
        chemin = ecrire_config(os.path.join(self.dossier, nom + ".json"), contenu)
        self.dire(f"    config {chemin} : {json.dumps(contenu, sort_keys=True)}")
        return chemin

    def version_https(self):
        """La version qu'Odoo rend par nginx, vu de cette machine ; ""."""
        _code, sortie = self.lire(
            argv_version_https(DOMAINE, self.adresse), DELAI_CURL + 10, False
        )
        return lire_version(sortie)

    def version_http(self, port):
        _code, sortie = self.lire(
            argv_version_http(self.adresse, port), DELAI_CURL + 10, False
        )
        return lire_version(sortie)

    def pare_feu(self):
        """La signature de `firewall status --json`, None sans réponse."""
        code, objet = self.moteur_json("firewall", "status")
        if code != 0 or "firewall" not in objet:
            return None
        return signature_pare_feu(objet["firewall"])


# ---------------------------------------------------------------------------
# Les phases. Chacune rend la preuve de son dernier contrôle, ou lève Echec.
# ---------------------------------------------------------------------------


def phase_vm(course):
    """La VM créée par deploy_qemu.py, joignable, cloud-init fini, apt
    prêt : sans cela, le premier paquet que le moteur pose bute sur le
    verrou d'apt-daily."""
    dom = course.dom
    if Descente.uuid_libvirt(dom):
        course.controle("vm-name-free", False, f"{dom} existe déjà")
    argv = ["sudo"] + argv_deploiement(
        dom, course.args.distro, course.args.version, cle_publique(), drapeaux_cache()
    )
    # Le nom au rapport AVANT la création : une création interrompue à
    # mi-chemin laisse un domaine que --detruire doit pouvoir nommer.
    etage = course.inscrire(dom, alias=dom)
    ok = course.lancer(argv, DELAI_CREATION) == 0
    # L'UUID se lit par « sudo -n » : une création plus longue que le
    # jeton de sudo le rendrait vide, domaine créé ou non.
    rafraichir_sudo(course.journal)
    etage["uuid"] = Descente.uuid_libvirt(dom)
    course.ecrire()
    course.controle("vm-create", ok and bool(etage["uuid"]), f"{dom} {etage['uuid']}")
    course.adresse = adresse_de(dom, course.journal)
    course.rapport["adresse"] = course.adresse
    course.ecrire()
    joint = bool(course.adresse) and attendre_ssh(dom, course.journal, DELAI_SSH)
    course.controle("vm-ssh", joint, f"{dom} {course.adresse}")
    if course.args.acces == "explicite":
        # L'accès explicite passe par ~/.ssh/known_hosts (accept-new) : une
        # ligne laissée par une VM précédente à la même adresse ferait
        # refuser la clé de celle-ci.
        course.rapport["known_hosts"].append(course.adresse)
        course.ecrire()
        course.lancer(["ssh-keygen", "-R", course.adresse], 30)
    course.ssh("sudo cloud-init status --wait >/dev/null 2>&1; true", DELAI_PREPARATION)
    code = course.ssh(f"sudo sh -c {shlex.quote(PREPARE_APT_CMD)}", DELAI_PREPARATION)
    course.controle("vm-apt", code == 0, "apt-get update")
    return f"{dom} ({etage['uuid']}) {course.adresse}"


def phase_probe(course):
    """« probe » répond, sur un rapport non vide."""
    code, objet = course.moteur_json("probe")
    items = (objet.get("report") or {}).get("items") or []
    course.controle("probe-exit", code == 0, f"code {code}")
    course.controle("probe-report", bool(items), f"{len(items)} sonde(s)")
    return f"{len(items)} sonde(s)"


def phase_docker(course):
    """Docker posé, la config vérifiée par probe, le workspace déployé, et
    Odoo qui répond par nginx."""
    with open(INSTALL_CONTENEUR, encoding="utf-8") as fh:
        script = fh.read()
    code = course.ssh("sudo bash -s -- docker", DELAI_PREPARATION, entree=script)
    course.controle("docker-engine", code == 0, "install_container.sh docker")
    config = course.config("docker", config_docker(PORTS_DOCKER))
    code, objet = course.moteur_json("probe", "--config", config)
    bloque = (objet.get("checklist") or {}).get("blocked")
    course.controle("docker-probe-config", code == 0, f"code {code}, bloqué {bloque}")
    code = course.moteur("plan", "deploy", "--config", config)
    course.controle("docker-plan", code == 0, f"code {code}")
    code = course.moteur(
        "--yes", "apply", "deploy", "--config", config, delai=DELAI_DOCKER
    )
    course.controle("docker-apply", code == 0, f"code {code}")
    version = attendre_que(course.version_https, DELAI_ODOO)
    course.controle("docker-odoo", bool(version), f"https://{DOMAINE} → {version!r}")
    return f"Odoo {version} par nginx"


def phase_redeploy(course):
    """Le workspace Docker redéployé sur PORTS_REDEPLOY : le nouveau port
    écoute, l'ancien non, et Odoo répond encore par nginx."""
    config = course.config("docker-redeploy", config_docker(PORTS_REDEPLOY))
    code = course.moteur(
        "--yes", "apply", "deploy", "--config", config, delai=DELAI_DOCKER
    )
    course.controle("redeploy-apply", code == 0, f"code {code}")
    nouveau, ancien = PORTS_REDEPLOY["http"], PORTS_DOCKER["http"]
    vu = {"neuf": [], "vieux": []}

    def nouveau_seul():
        """Vrai quand seul le nouveau port écoute ; `vu` garde la dernière
        lecture pour la preuve."""
        _code, sortie = course.ssh_lire("ss -Hltn")
        vu["neuf"] = adresses_a_l_ecoute(sortie, nouveau)
        vu["vieux"] = adresses_a_l_ecoute(sortie, ancien)
        return bool(vu["neuf"]) and not vu["vieux"]

    course.controle(
        "redeploy-ports",
        attendre_que(nouveau_seul, 300),
        f"{nouveau} : {vu['neuf']}, {ancien} : {vu['vieux']}",
    )
    version = attendre_que(course.version_https, DELAI_ODOO)
    course.controle("redeploy-odoo", bool(version), f"https://{DOMAINE} → {version!r}")
    return f"port {nouveau} sur {vu['neuf']}, Odoo {version}"


def phase_git(course):
    """Le workspace git déployé sous systemd : l'unité est active et Odoo
    répond sur son port, vu de cette machine."""
    config = course.config("git", config_git())
    code = course.moteur(
        "--yes", "apply", "deploy", "--config", config, delai=DELAI_GIT
    )
    course.controle("git-apply", code == 0, f"code {code}")
    code = course.ssh(f"systemctl is-active --quiet {SERVICE_GIT}")
    course.controle("git-unit", code == 0, f"{SERVICE_GIT} actif")
    port = PORTS_GIT["http"]
    version = attendre_que(lambda: course.version_http(port), DELAI_ODOO)
    course.controle("git-odoo", bool(version), f"{course.adresse}:{port} → {version!r}")
    return f"{SERVICE_GIT}, Odoo {version} sur {port}"


def phase_firewall(course):
    """Le pare-feu planifié puis appliqué sous la garde SSH : une nouvelle
    connexion passe, un outil filtre, aucune garde n'attend, nginx répond
    et le port d'Odoo du workspace Docker est fermé de l'extérieur."""
    avant = course.pare_feu()
    course.controle("firewall-before", avant is not None, f"{avant}")
    course.pare_feu_avant = avant
    course.rapport["pare_feu_avant"] = avant
    course.ecrire()
    code = course.moteur("firewall", "plan")
    course.controle("firewall-plan", code == 0, f"code {code}")
    code = course.moteur("--yes", "firewall", "apply", delai=DELAI_PREPARATION)
    course.controle("firewall-apply", code == 0, f"code {code}")
    code = course.ssh("true", 60)
    course.controle("firewall-ssh-fresh", code == 0, "nouvelle connexion ssh")
    apres = course.pare_feu()
    course.controle(
        "firewall-active",
        apres is not None and pare_feu_actif(apres) and not apres["guard_pending"],
        f"{apres}",
    )
    version = course.version_https()
    course.controle("firewall-nginx", bool(version), f"https://{DOMAINE} → {version!r}")
    port = PORTS_REDEPLOY["http"]
    etat = etat_tcp(course.adresse, port)
    course.controle("firewall-odoo-closed", etat == "closed", f"{port} : {etat}")
    verdicts = {e["etape"]: e["verdict"] for e in course.rapport["etapes"]}
    if verdicts.get("git") == "PASSED":
        # Sans nginx, le pare-feu ouvre exprès les ports d'Odoo.
        port = PORTS_GIT["http"]
        version = course.version_http(port)
        course.controle("firewall-git-direct", bool(version), f"{port} → {version!r}")
    actifs = [c for c in ("ufw_active", "firewalld_running", "nft_table") if apres[c]]
    return ", ".join(actifs)


def phase_fail2ban(course):
    """fail2ban appliqué : sa configuration se relit sans erreur et la
    prison sshd tourne."""
    code = course.moteur("--yes", "fail2ban", "apply", delai=DELAI_PREPARATION)
    course.controle("fail2ban-apply", code == 0, f"code {code}")
    code = course.ssh("sudo fail2ban-client -t")
    course.controle("fail2ban-test", code == 0, "fail2ban-client -t")
    code = course.ssh("sudo fail2ban-client status sshd")
    course.controle("fail2ban-sshd", code == 0, "prison sshd")
    code = course.ssh("true", 60)
    course.controle("fail2ban-ssh-fresh", code == 0, "nouvelle connexion ssh")
    return "fail2ban-client -t, sshd"


def phase_externe(course):
    """check-external vu de cette machine, jugé point par point."""
    # Le moteur développe « ~ » avec le HOME de la cible.
    code, objet = course.moteur_json(
        "check-external", "--workspace", WS_DOCKER, "--address", course.adresse
    )
    # 1 : un point bloquant, ici l'auto-signé attendu ; au-delà, le moteur
    # n'a pas pu vérifier.
    course.controle("external-exit", code in (0, 1), f"code {code}")
    ports = list(PORTS_REDEPLOY.values())
    ecarts = juger_externe(objet.get("report") or {}, DOMAINE, ports)
    course.controle("external-report", not ecarts, "; ".join(ecarts) or "conforme")
    return f"SSH, 80, {ports} fermés, HTTPS auto-signé"


def phase_firewall_remove(course):
    """Le pare-feu retiré : une nouvelle connexion passe et l'état relu est
    celui d'avant la phase firewall."""
    code = course.moteur("--yes", "firewall", "remove", delai=DELAI_PREPARATION)
    course.controle("firewall-remove", code == 0, f"code {code}")
    code = course.ssh("true", 60)
    course.controle("firewall-remove-ssh-fresh", code == 0, "nouvelle connexion ssh")
    apres = course.pare_feu()
    course.controle("firewall-remove-status", apres is not None, f"{apres}")
    ecarts = ecarts_pare_feu(course.pare_feu_avant or {}, apres)
    course.controle(
        "firewall-remove-restored", not ecarts, ", ".join(ecarts) or "état d'avant"
    )
    return "état d'avant rendu"


FONCTIONS = {
    "vm": phase_vm,
    "probe": phase_probe,
    "docker": phase_docker,
    "redeploy": phase_redeploy,
    "git": phase_git,
    "firewall": phase_firewall,
    "fail2ban": phase_fail2ban,
    "check-external": phase_externe,
    "firewall-remove": phase_firewall_remove,
}


# ---------------------------------------------------------------------------
# Défaire : la fin de course et --detruire partagent ce code.
# ---------------------------------------------------------------------------


def defaire(rapport, ecrire, journal):
    """Détruit chaque domaine que `rapport` nomme, s'il porte encore son
    UUID, retire son alias ssh, puis les lignes de known_hosts notées.
    `ecrire()` récrit le rapport après chaque retrait. Rend ce qui reste
    debout."""
    debout = []
    for etage in list(rapport.get("etages") or []):
        if detruire_etage1(journal, etage["nom"], attendu=etage.get("uuid") or None):
            if etage.get("alias"):
                retirer_alias({"etages": [etage]}, journal, NOM_BASE)
            rapport["etages"].remove(etage)
            ecrire()
        else:
            debout.append(etage["nom"])
    for adresse in list(rapport.get("known_hosts") or []):
        subprocess.run(
            ["ssh-keygen", "-R", adresse], capture_output=True, text=True, check=False
        )
        rapport["known_hosts"].remove(adresse)
        ecrire()
    return debout


def a_defaire(rapport):
    """Vrai quand `rapport` nomme un domaine ou une ligne de known_hosts."""
    return bool(rapport.get("etages") or rapport.get("known_hosts"))


def dernier_rapport_a_defaire(dossier=None):
    """(chemin, rapport) du rapport le plus récent de ce test qui nomme
    quelque chose à défaire, ou ("", {}). Un rapport à blanc n'a rien
    créé ; celui d'une course VIVANTE est écarté."""
    dossier = dossier or os.path.expanduser("~/.erplibre/longtest")
    try:
        fichiers = sorted(
            f
            for f in os.listdir(dossier)
            if f.startswith(NOM_BASE + "-") and f.endswith(".json")
        )
    except OSError:
        return "", {}
    for nom in reversed(fichiers):
        chemin = os.path.join(dossier, nom)
        try:
            with open(chemin, encoding="utf-8") as fh:
                rapport = json.load(fh)
        except (OSError, ValueError):
            continue
        if rapport.get("outil") != OUTIL or rapport.get("dry_run"):
            continue
        if descente_vivante(rapport.get("pid")):
            dire(f"  ⏳ course EN COURS ({rapport['pid']}) : {nom} ignoré")
            continue
        if a_defaire(rapport):
            return chemin, rapport
    return "", {}


def detruire(journal, dry_run=False):
    """--detruire : défait ce que le dernier rapport nomme, après une
    confirmation « OUI »."""
    autres = autre_descente()
    if autres:
        dire(
            f"  ⛔ un test long tourne ({', '.join(map(str, autres))}) :"
            " rien ne sera défait.",
            journal,
        )
        return 1
    chemin, rapport = dernier_rapport_a_defaire()
    if not rapport:
        dire("  aucun rapport à défaire : rien à faire.", journal)
        return 0
    dire(f"  rapport : {chemin}", journal)
    for etage in rapport.get("etages") or []:
        dire(f"    domaine  {etage['nom']} ({etage.get('uuid') or '?'})", journal)
    for adresse in rapport.get("known_hosts") or []:
        dire(f"    known_hosts  {adresse}", journal)
    if dry_run:
        dire("\n  --dry-run : rien ne sera défait.", journal)
        return 0
    if input("\n  Défaire tout cela ? (tapez OUI) : ").strip() != "OUI":
        dire("  annulé.", journal)
        return 1
    rafraichir_sudo(journal)

    def ecrire():
        with open(chemin, "w", encoding="utf-8") as fh:
            json.dump(rapport, fh, indent=2)

    debout = defaire(rapport, ecrire, journal)
    if debout:
        dire(f"\n  ⚠ encore debout : {', '.join(debout)}", journal)
        return 1
    dire("\n  tout est défait.", journal)
    return 0


# ---------------------------------------------------------------------------
# Le plan, les prérequis, la course.
# ---------------------------------------------------------------------------


def annoncer(course, phases):
    """Le plan : la VM, l'accès, chaque phase retenue et ses dépendances."""
    d = course.dire
    d(f"  VM : {course.dom} ({course.args.distro} {course.args.version})")
    d(f"  {VCPUS} vCPU, RAM {RAM_MIB} Mio, disque {DISQUE_GO} Gio")
    d(f"  accès du moteur : {course.args.acces}")
    d("  phases :")
    for rang, phase in enumerate(phases, 1):
        apres = ", ".join(DEPENDANCES[phase]) or "—"
        d(f"    {rang:>2}. {phase:<16} {DESCRIPTION[phase]}")
        d(f"        après : {apres}")


def montrer_commandes(course, phases):
    """Les commandes de la course, telles qu'elles partiront (--dry-run).
    L'adresse de la VM n'est connue qu'à sa création : <adresse> la tient."""
    d = course.dire
    course.adresse = course.adresse or "<adresse>"
    a = course.acces()

    def moteur(*args):
        d(f"    $ {shlex.join(argv_moteur(a, *args))}")

    d("  commandes :")
    if "vm" in phases:
        argv = ["sudo"] + argv_deploiement(
            course.dom,
            course.args.distro,
            course.args.version,
            cle_publique(),
            drapeaux_cache(),
        )
        d(f"    $ {shlex.join(argv)}")
        d(f"    $ ssh {course.dom} sudo sh -c '<apt-get update, verrou apt>'")
    if "probe" in phases:
        moteur("--json", "probe")
    if "docker" in phases:
        d(f"    $ ssh {course.dom} sudo bash -s -- docker < {INSTALL_CONTENEUR}")
        d(f"    config docker.json : {json.dumps(config_docker(PORTS_DOCKER))}")
        moteur("--json", "probe", "--config", "docker.json")
        moteur("plan", "deploy", "--config", "docker.json")
        moteur("--yes", "apply", "deploy", "--config", "docker.json")
        d(f"    $ {shlex.join(argv_version_https(DOMAINE, course.adresse))}")
    if "redeploy" in phases:
        redeploy = json.dumps(config_docker(PORTS_REDEPLOY))
        d(f"    config docker-redeploy.json : {redeploy}")
        moteur("--yes", "apply", "deploy", "--config", "docker-redeploy.json")
        d(f"    $ ssh {course.dom} ss -Hltn")
    if "git" in phases:
        d(f"    config git.json : {json.dumps(config_git())}")
        moteur("--yes", "apply", "deploy", "--config", "git.json")
        d(f"    $ ssh {course.dom} systemctl is-active --quiet {SERVICE_GIT}")
        d(f"    $ {shlex.join(argv_version_http(course.adresse, PORTS_GIT['http']))}")
    if "firewall" in phases:
        moteur("--json", "firewall", "status")
        moteur("firewall", "plan")
        moteur("--yes", "firewall", "apply")
        d(f"    $ ssh {course.dom} true")
    if "fail2ban" in phases:
        moteur("--yes", "fail2ban", "apply")
        d(f"    $ ssh {course.dom} sudo fail2ban-client -t")
        d(f"    $ ssh {course.dom} sudo fail2ban-client status sshd")
    if "check-external" in phases:
        moteur(
            "--json",
            "check-external",
            "--workspace",
            WS_DOCKER,
            "--address",
            course.adresse,
        )
    if "firewall-remove" in phases:
        moteur("--yes", "firewall", "remove")
        d(f"    $ ssh {course.dom} true")
        moteur("--json", "firewall", "status")


def prerequis(course):
    """[raison] de refuser la course, [] quand l'hôte s'y prête."""
    raisons = []
    if not os.path.exists("/dev/kvm"):
        raisons.append("/dev/kvm absent")
    if not os.access(PYTHON_VENV, os.X_OK):
        raisons.append(f"{PYTHON_VENV} absent : deploy_qemu.py s'y lance")
    if not cle_publique():
        raisons.append("aucune clé ssh publique : la VM serait injoignable")
    if not os.path.isfile(INSTALL_CONTENEUR):
        raisons.append(f"{INSTALL_CONTENEUR} absent")
    for outil in ("curl", "ssh-keygen"):
        if not shutil.which(outil):
            raisons.append(f"{outil} introuvable")
    _coeurs, ram, disque = capacite_hote()
    if ram < RAM_MIB + MARGE_RAM_MIB:
        raisons.append(f"MemAvailable {ram} Mio < {RAM_MIB + MARGE_RAM_MIB} Mio")
    if disque < DISQUE_GO + MARGE_DISQUE_GO:
        raisons.append(f"disque libre {disque} Gio < {DISQUE_GO + MARGE_DISQUE_GO} Gio")
    autres = autre_descente()
    if autres:
        raisons.append(f"un autre test long tourne ({', '.join(map(str, autres))})")
    return raisons


def mener_phases(course, phases):
    """Chaque phase retenue dans l'ordre, sautée quand une dépendance a
    manqué ; une ligne PASS / FAIL / SKIP à la fin de chacune."""
    verdicts = {}
    for phase in phases:
        debut = time.time()
        ligne = {"etape": phase, "verdict": "PASSED", "detail": ""}
        manque = bloquee_par(phase, verdicts)
        if manque:
            ligne.update(verdict="SKIPPED", detail=f"after {','.join(manque)}")
        else:
            course.dire(f"  ── {phase} : {DESCRIPTION[phase]}")
            try:
                ligne["preuve"] = FONCTIONS[phase](course)
            except Echec as echec:
                ligne.update(verdict="FAILED", detail=str(echec))
            except Exception as souci:  # noqa: BLE001 - une phase, pas tout
                ligne.update(
                    verdict="FAILED", detail=f"exception {type(souci).__name__}"
                )
                course.dire(f"    ✗ {type(souci).__name__} : {souci}")
        ligne["duree_s"] = round(time.time() - debut, 1)
        verdicts[phase] = ligne["verdict"]
        course.rapport["etapes"].append(ligne)
        course.ecrire()
        course.dire(ligne_verdict(ligne))
    return course.rapport["etapes"]


def nettoyer(course):
    """Le nettoyage de fin de course, verdict « cleanup » : la VM détruite
    (sauf --garder), puis relue pour n'en trouver aucun reste."""
    debut = time.time()
    course.dire("  ── cleanup")
    restes = []
    if not course.args.garder:
        rafraichir_sudo(course.journal)
        restes += defaire(course.rapport, course.ecrire, course.journal)
        if Descente.uuid_libvirt(course.dom):
            restes.append(f"domaine {course.dom}")
    ligne = {
        "etape": "cleanup",
        "verdict": "FAILED" if restes else "PASSED",
        "detail": ", ".join(sorted(set(restes)))[:200] if restes else "",
        "duree_s": round(time.time() - debut, 1),
    }
    if course.args.garder:
        ligne.update(verdict="SKIPPED", detail="--garder")
    course.rapport["etapes"].append(ligne)
    course.ecrire()
    course.dire(ligne_verdict(ligne))


def analyser(argv):
    """Les arguments de la course ; --version prend la version par défaut
    de --distro, et un système que la course ne sait pas mener est refusé
    ici, avant tout journal."""
    parseur = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parseur.add_argument("--distro", choices=sorted(SYSTEMES), default=DISTRO_DEFAUT)
    parseur.add_argument("--version", default="")
    parseur.add_argument(
        "--acces",
        choices=("alias", "explicite"),
        default="alias",
        help="alias de ~/.ssh/config (--ssh-config), ou adresse, compte et clé",
    )
    parseur.add_argument(
        "--phases",
        default="",
        help=f"phases à lancer, séparées par des virgules : {','.join(PHASES)}",
    )
    parseur.add_argument("--dry-run", action="store_true")
    parseur.add_argument("--garder", action="store_true", help="garder la VM")
    parseur.add_argument("--detruire", action="store_true")
    args = parseur.parse_args(argv)
    args.version = args.version or SYSTEMES[args.distro][0]
    if not systeme_valide(args.distro, args.version):
        parseur.error(f"{args.distro} {args.version} : système non mené par ce test")
    try:
        args.liste_phases = phases_choisies(args.phases)
    except ValueError as inconnues:
        parseur.error(f"phase inconnue : {inconnues}")
    return args


def mener(argv):
    args = analyser(argv)
    journal, chemin, dossier, horodatage = chemins_de_course()
    if args.detruire:
        return detruire(journal, dry_run=args.dry_run)

    if args.dry_run:
        chemin = chemin[:-5] + "-dryrun.json"
    course = Course(args, journal, chemin, dossier, horodatage)
    phases = args.liste_phases
    course.dire(f"  journal : {journal}")
    annoncer(course, phases)
    if args.dry_run:
        montrer_commandes(course, phases)
        course.ecrire()
        course.dire(f"  rapport : {chemin}")
        course.dire("  --dry-run : rien n'a été créé.")
        return 0

    raisons = prerequis(course)
    if not raisons and not rafraichir_sudo(journal):
        raisons.append("sudo ne répond pas sans mot de passe")
    if raisons:
        for raison in raisons:
            course.dire(f"  ✗ {raison}")
        course.dire("  la course ne part pas : rien n'a été touché.")
        return 1
    course.ecrire()
    course.dire(f"  rapport : {chemin}")
    try:
        mener_phases(course, phases)
    finally:
        nettoyer(course)
    for ligne in resume(course.rapport["etapes"]):
        course.dire(ligne)
    if args.garder:
        course.dire("  la VM est gardée : --detruire la défait")
    return code_sortie(course.rapport["etapes"])


if __name__ == "__main__":
    sys.exit(mener(sys.argv[1:]))
