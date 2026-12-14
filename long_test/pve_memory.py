#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La RAM d'une VM Proxmox monte-t-elle à chaud, modules branchés et vus ?

Une vraie Debian 13 déployée sur un nœud Proxmox EXISTANT (--hote) par
les commandes du menu, case « mémoire à chaud » cochée : 2 Gio au départ,
3 Gio par le menu avec le ballon, un échec réel de Proxmox et l'annulation
de sa valeur en attente, puis 4 Gio sur la même VM privée de son ballon.
Chaque geste passe par le code du menu — TODO._pve_vm_commands,
TODO._pve_balloon_live, TODO._pve_memory_check — et non par une copie de
sa logique ; ses questions reçoivent des réponses choisies d'après le
TEXTE de l'invite, et une invite inconnue fait tomber l'étape.

1. node : le nœud joint (sudo déduit), pveversion, son nom, un stockage
   d'images qui accepte les extraits cloud-init (le plus libre, ou
   --stockage), un pont (créé interne
   avec --creer-pont), la mémoire libre ; le VMID au rapport ;
2. deploy : « qm create » porte --numa 1 et --hotplug …,memory, la VM
   tourne avec cette configuration en vigueur ;
3. guest : l'agent invité répond, MemTotal fixe la réserve du noyau ;
4. raise : 2 → 3 Gio par le menu ; la config, rien en attente, et
   MemTotal de l'invité, qui prouve les modules mis en ligne ;
5. revert : 512 Mio envoyés à la main, que Proxmox refuse et laisse en
   attente ; le menu propose l'annulation et l'attente disparaît ;
6. noballoon : la VM arrêtée, « --balloon 0 », relancée ; le menu dit
   « pas de ballon », demande quand même la taille, et 4 Gio passent par
   les seuls modules.

Une étape qui échoue arrête celles qui en dépendent (DEPENDANCES), et le
verdict nomme le premier contrôle tombé : FAILED(raise-memtotal). Le
nettoyage passe quand même, sauf --garder.

Il vit dans long_test/ et non dans test/ : il crée une vraie VM sur un
vrai nœud.

CE QU'IL TOUCHE, ET COMMENT IL LE DÉFAIT

Le rapport nomme le nœud (cible et rebond), le VMID et le nom de la VM
AVANT la première commande qui la crée, puis l'extrait cloud-init que le
déploiement écrit. « --detruire » relit le nœud dans le rapport seul,
déduit sudo à nouveau, et ne détruit la VM que si ce VMID porte encore
exactement ce nom ; l'extrait part avec elle. Restent en place, comme
l'infrastructure du nœud : l'image cloud téléchargée (un cache que le
déploiement suivant réutilise) et le pont créé par --creer-pont, que le
rapport signale par « pont_cree » et que le nettoyage comme --detruire
nomment.

  ./long_test/pve_memory.py --hote ALIAS              # les six étapes
  ./long_test/pve_memory.py --hote ALIAS --dry-run    # le plan, rien lancé
  ./long_test/pve_memory.py --hote ALIAS --garder     # garder la VM
  ./long_test/pve_memory.py --hote ALIAS --stockage S # disques et extrait sur S
  ./long_test/pve_memory.py --detruire                # défaire la course
"""

import argparse
import builtins
import contextlib
import io
import json
import os
import re
import shlex
import sys
import time

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)
sys.path.insert(0, os.path.join(RACINE, "long_test"))

from descente import (  # noqa: E402
    autre_descente,
    cle_publique,
    descente_vivante,
    dire,
    joindre_racine,
)

from script.proxmox import proxmox_deploy as pve  # noqa: E402
from script.todo import qemu_hardware as hw  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

OUTIL = "pve_memory"
NOM_BASE = "pve-mem"

DISTRO, VERSION, ARCH = "debian", "13", "amd64"
VCPUS = 2
# Le plus petit disque que propose le formulaire de déploiement.
DISQUE = "20G"

# La VM, en Mio. RAM : celle du déploiement, un total de modules exact
# (pve.dimm_total), donc posée telle quelle. HAUSSE : la cible du menu
# avec le ballon. SANS_BALLON : la cible du menu sur la VM sans ballon.
RAM_MIB = 2048
HAUSSE_MIB = 3072
SANS_BALLON_MIB = 4096
# Sous la RAM fixe de Proxmox (pve.DIMM_STATIC_MIB) : refusé à chaud, et
# laissé en attente.
TROP_BAS_MIB = 512

# Ce que le nœud doit avoir de libre au départ : le plus haut que la course
# pose, et de quoi ne pas faire échanger le nœud pendant qu'elle tourne.
MARGE_NOEUD_MIB = 1024

# MemTotal de l'invité suit sa RAM moins une réserve du noyau, que
# mesurer_reserve lit après chaque démarrage. RESERVE_MAX_MIB borne une
# réserve plausible ;
# TOLERANCE_MEMTOTAL_MIB l'écart admis d'une mesure à l'autre.
RESERVE_MAX_MIB = 512
TOLERANCE_MEMTOTAL_MIB = 128

# Les attentes, en secondes. L'agent invité s'installe au premier
# démarrage par le user-data du dépôt, paquets téléchargés compris.
DELAI_COMMANDE = 180
DELAI_CREATION = 1800
DELAI_AGENT = 900
DELAI_DEMARRAGE = 120
DELAI_ARRET = 180
DELAI_MEMTOTAL = 120

# Les invites du menu auxquelles la course répond, par leur clé i18n : la
# réponse va à l'invite qui contient la clé traduite.
INVITE_TAILLE = "New RAM (e.g. 6G):"
INVITE_APPLIQUER = "Apply these changes? (y/N): "
INVITE_ANNULER = "Revert the pending memory value? (y/N): "

# Les lectures du nœud, dans l'ordre de l'étape « node ». « id -u » les
# précède : joindre_racine en déduit sudo.
CMD_PVEVERSION = "pveversion"
CMD_HOSTNAME = "hostname"
CMD_STOCKAGES = "pvesm status --content images"
CMD_EXTRAITS = "pvesm status --content snippets"
CMD_PONTS = "ip -o link show type bridge"
CMD_INTERFACES = "cat /etc/network/interfaces"
CMD_MEMOIRE_NOEUD = "grep '^MemAvailable:' /proc/meminfo"
CMD_VMID = "pvesh get /cluster/nextid"
CMD_LISTE = "qm list"
LECTURES_NOEUD = (
    "id -u",
    CMD_PVEVERSION,
    CMD_HOSTNAME,
    CMD_STOCKAGES,
    CMD_EXTRAITS,
    CMD_PONTS,
    CMD_INTERFACES,
    pve.RESOLV_CMD,
    CMD_MEMOIRE_NOEUD,
    CMD_VMID,
)

# --dry-run montre les commandes qui portent un VMID et un nœud avant de
# les connaître : construites sur ces deux valeurs, puis le VMID remplacé
# par « <vmid> » dans le texte.
VMID_GABARIT = 987654321
NOEUD_GABARIT = "<nœud>"

ETAPES = ("node", "deploy", "guest", "raise", "revert", "noballoon")
DEPENDANCES = {
    "node": (),
    "deploy": ("node",),
    "guest": ("deploy",),
    "raise": ("guest",),
    "revert": ("guest",),
    "noballoon": ("guest",),
}

DESCRIPTION = {
    "node": "pveversion, nom, stockage et extraits, pont, mémoire, VMID",
    "deploy": f"{DISTRO} {VERSION}, {RAM_MIB} Mio, mémoire à chaud, ballon",
    "guest": "agent invité, MemTotal et réserve du noyau",
    "raise": f"{RAM_MIB} → {HAUSSE_MIB} Mio par le menu, avec le ballon",
    "revert": f"{TROP_BAS_MIB} Mio refusés, l'attente annulée par le menu",
    "noballoon": f"--balloon 0, puis {SANS_BALLON_MIB} Mio par les modules",
}


# ---------------------------------------------------------------------------
# Ce qui se calcule sans rien toucher : noms, commandes, lectures.
# ---------------------------------------------------------------------------


def nom_vm(horodatage):
    """La VM de la course : NOM_BASE et l'horodatage. Deux courses ne
    nomment jamais la même VM ; [a-z0-9-] seulement, ce que « qm create
    --name » accepte comme nom DNS."""
    return f"{NOM_BASE}-{horodatage}"


def taille(mib):
    """`mib` comme le champ du menu le reçoit : « 3G »."""
    return f"{mib // 1024}G"


def cmd_ping(vmid):
    return f"qm guest cmd {int(vmid)} ping"


def cmd_meminfo(vmid):
    """/proc/meminfo de l'invité par l'agent : rien à joindre en ssh, donc
    aucune entrée ~/.ssh/config à défaire."""
    return f"qm guest exec {int(vmid)} -- cat /proc/meminfo"


def cmd_statut(vmid):
    return f"qm status {int(vmid)}"


def cmd_arret(vmid):
    return f"qm shutdown {int(vmid)} --timeout {DELAI_ARRET}"


def cmd_stop(vmid):
    return f"qm stop {int(vmid)} --skiplock 1"


def cmd_sans_ballon(vmid):
    """Retire le périphérique ballon : à poser VM arrêtée, une VM allumée
    le garderait en attente."""
    return f"qm set {int(vmid)} --balloon 0"


def cmd_demarrer(vmid):
    return f"qm start {int(vmid)}"


def cmd_detruire(vmid):
    """La destruction du menu (pve.destroy_cmds) : « --purge » emporte les
    disques et les entrées de sauvegarde, « --destroy-unreferenced-disks »
    les volumes de ce VMID qu'aucune config ne nomme, ceux d'une création
    coupée entre l'allocation du disque et l'écriture de la config."""
    return pve.destroy_cmds(int(vmid))[1]


def volume_extrait(stockage, vmid):
    """Le volume de l'extrait cloud-init que create_cmds écrit pour `vmid`
    sur `stockage`."""
    return f"{stockage}:snippets/{pve.snippet_name(vmid)}"


def cmd_retrait_extrait(volume):
    """Retire l'extrait `volume` : le chemin est demandé à Proxmox, comme
    snippet_write_cmd le demande pour l'écrire."""
    return f'f=$(pvesm path {shlex.quote(volume)}) && rm -f "$f"'


def lire_vmid(texte):
    """Le VMID que rend « pvesh get /cluster/nextid » (« 105 », ou
    « "105" » en JSON), 0 sans lui. Le prochain libre de la GRAPPE, là où
    « qm list » ne voit que ce nœud."""
    for ligne in pve.strip_ssh_noise(texte).splitlines():
        trouve = re.fullmatch(r'\s*"?(\d+)"?\s*', ligne)
        if trouve:
            return int(trouve.group(1))
    return 0


def lire_statut(texte):
    """« status: running » -> « running » ; "" sans cette ligne."""
    trouve = re.search(r"^status:\s*(\S+)", texte or "", re.M)
    return trouve.group(1) if trouve else ""


def lire_memtotal_agent(texte):
    """MemTotal en Mio de la sortie de cmd_meminfo, 0 si illisible.

    « qm guest exec » rend un objet JSON : « exitcode » de la commande dans
    l'invité, « out-data » sa sortie. Un code non nul, ou une sortie sans
    ligne MemTotal, rend 0."""
    brut = texte or ""
    try:
        data = json.loads(brut[brut.find("{") : brut.rfind("}") + 1])
    except ValueError:
        return 0
    if not isinstance(data, dict) or data.get("exitcode") != 0:
        return 0
    for ligne in str(data.get("out-data") or "").splitlines():
        champs = ligne.split()
        if len(champs) >= 2 and champs[0] == "MemTotal:" and champs[1].isdigit():
            return int(champs[1]) // 1024
    return 0


def lire_attente(texte):
    """« memory » en attente, en Mio, de la sortie de pve.pending_cmd : 0
    sans valeur en attente, None quand la sortie n'est pas la liste JSON
    attendue. Une attente illisible n'est pas une attente vide."""
    brut = (texte or "").strip()
    try:
        entrees = json.loads(brut[brut.find("[") : brut.rfind("]") + 1])
    except ValueError:
        return None
    if not isinstance(entrees, list):
        return None
    return pve.pending_memory_mib(json.dumps(entrees))


def options_qm(cmd):
    """{« --option »: valeur} d'une ligne « qm » ; une option sans valeur
    vaut ""."""
    mots = shlex.split(cmd)
    options = {}
    for rang, mot in enumerate(mots):
        if mot.startswith("--"):
            suivant = mots[rang + 1] if rang + 1 < len(mots) else ""
            options[mot] = "" if suivant.startswith("--") else suivant
    return options


def creation_conforme(cmds):
    """(vrai si le « qm create » de `cmds` porte la mémoire à chaud, la
    RAM du déploiement et le ballon par défaut ; la ligne lue)."""
    creation = next((c for c in cmds if c.startswith("qm create ")), "")
    options = options_qm(creation) if creation else {}
    fonctions = ",".join(pve.HOTPLUG_DEFAULT + ("memory",))
    ok = (
        options.get("--numa") == "1"
        and options.get("--hotplug") == fonctions
        and options.get("--memory") == str(RAM_MIB)
        and "--balloon" not in options
    )
    return ok, creation


def memtotal_conforme(memtotal_mib, ram_mib, reserve_mib):
    """Vrai quand MemTotal vaut `ram_mib` moins la réserve du noyau, à
    TOLERANCE_MEMTOTAL_MIB près."""
    if memtotal_mib <= 0:
        return False
    return abs(ram_mib - reserve_mib - memtotal_mib) <= TOLERANCE_MEMTOTAL_MIB


class InviteInattendue(Exception):
    """Une invite du menu que la course ne sait pas reconnaître."""


def repondeur(reponses, vues):
    """Un remplaçant d'input() : la réponse de la première paire (clé i18n,
    réponse) de `reponses` dont la clé, traduite par t(), figure dans
    l'invite. Chaque invite reçue s'ajoute à `vues` ; une invite qu'aucune
    clé ne reconnaît lève InviteInattendue, si bien qu'un menu qui change
    ses questions fait tomber la course au lieu d'y répondre au hasard."""

    def repondre(invite=""):
        vues.append(invite)
        for cle, reponse in reponses:
            if t(cle) in invite:
                return reponse
        raise InviteInattendue(invite)

    return repondre


def invite_vue(vues, cle):
    """Vrai quand une invite de `vues` contient la clé `cle` traduite."""
    return any(t(cle) in invite for invite in vues)


def bloquee_par(etape, verdicts):
    """Les étapes dont `etape` dépend et qui n'ont pas réussi, d'après
    `verdicts` ({étape: "PASSED" | "FAILED(…)" | "SKIPPED(…)"}). Vide :
    l'étape peut partir."""
    return [d for d in DEPENDANCES[etape] if verdicts.get(d, "") != "PASSED"]


def verdict_texte(ligne):
    """« PASSED », « FAILED(contrôle) » ou « SKIPPED(raison) »."""
    if ligne.get("detail"):
        return f"{ligne['verdict']}({ligne['detail']})"
    return ligne["verdict"]


def resume(etapes):
    """Le tableau de fin de course, une chaîne par ligne."""
    lignes = [f"  {'étape':<20} {'durée':>7}  verdict"]
    for e in etapes:
        duree = f"{e.get('duree_s', 0):>6.1f}s"
        lignes.append(f"  {e['etape']:<20} {duree}  {verdict_texte(e)}")
    return lignes


def code_sortie(etapes):
    """0 quand chaque étape a réussi, ou a été sautée À LA DEMANDE
    (--garder) ; 1 sinon, nettoyage compris."""
    for e in etapes:
        if e["verdict"] == "PASSED":
            continue
        if e["verdict"] == "SKIPPED" and e.get("detail") == "--garder":
            continue
        return 1
    return 0


# ---------------------------------------------------------------------------
# Le menu, piloté sans terminal.
# ---------------------------------------------------------------------------


def nouveau_menu(hote=None):
    """Une instance de TODO sans son __init__, l'hôte Proxmox retenu
    (`_pve_host_cache`) valant `hote` : ses lectures et ses commandes vont
    à ce nœud, jamais à celui des préférences, et il ne demande pas
    l'hôte."""
    argv = sys.argv
    sys.argv = ["todo.py"]
    try:
        from script.todo.todo import TODO
    finally:
        sys.argv = argv
    todo = TODO.__new__(TODO)
    todo._pve_host_cache = hote
    return todo


@contextlib.contextmanager
def substitue(objet, nom, valeur):
    """`objet.nom` vaut `valeur` le temps du bloc, puis redevient ce qu'il
    était, exception comprise."""
    avant = getattr(objet, nom)
    setattr(objet, nom, valeur)
    try:
        yield
    finally:
        setattr(objet, nom, avant)


def preparer_deploiement(todo, nom, vmid, stockage, pont, ipconfig, dns, creer=True):
    """Les commandes de création de la VM, telles que le formulaire du menu
    les produit : la ligne de VM et la spec de build_spec, case « mémoire à
    chaud » cochée et ballon au défaut de Proxmox, puis
    TODO._pve_vm_commands. Sans installation ni bureau, le disque n'a pas
    de marge (_pve_disk_with_margin rendrait DISQUE) ; le compte n'a pas
    de mot de passe et n'ouvre que par la clé. Le user-data du dépôt, qui
    installe l'agent invité, suit la clé publique locale. `creer` faux (un
    aperçu) nomme la clé jetable des tests longs sans la créer."""
    from script.todo import proxmox_deploy_form as pform

    todo._pve_disk_with_margin = lambda vm, spec: vm["disk"]
    todo._qemu_vm_password_hash = lambda spec: ""
    vm = {
        "name": nom,
        "distro": DISTRO,
        "version": VERSION,
        "arch": ARCH,
        "ram": RAM_MIB,
        "vcpus": VCPUS,
        "vmid": vmid,
        "ipconfig": ipconfig,
        "disk": DISQUE,
        "desktop": "",
    }
    form = {
        "host": todo._pve_host_cache,
        "storage": stockage,
        "bridge": pont,
        "nameservers": dns,
        "res_label": "x1",
        "ssh_key": cle_publique(creer=creer),
        "start": True,
        "add_ssh_config": False,
        "install": None,
        "monitor": False,
        "parallelism": 1,
        "balloon": None,
        "memory_hotplug": True,
    }
    spec = pform.build_spec([vm], [], form)
    # _pve_vm_commands tire le user-data de « ssh_key_local », sinon de
    # ~/.ssh : sur un hôte sans clé, seule cette entrée y porte la clé jetable.
    spec["ssh_key_local"] = spec["ssh_key"]
    spec["password_hash"] = todo._qemu_vm_password_hash(spec)
    return todo._pve_vm_commands(todo._qemu_import_module(), vm, spec)


def gabarit(cmd):
    """`cmd` construite sur VMID_GABARIT, le VMID rendu « <vmid> »."""
    return cmd.replace(str(VMID_GABARIT), "<vmid>")


def abrege(cmd, largeur=160):
    """`cmd` sur une ligne, coupée à `largeur` caractères : l'extrait
    cloud-init en ligne de commande fait des dizaines de lignes."""
    ligne = " ".join(cmd.split())
    return ligne if len(ligne) <= largeur else ligne[: largeur - 1] + "…"


# ---------------------------------------------------------------------------
# La course : ce qui touche au nœud.
# ---------------------------------------------------------------------------


class Echec(Exception):
    """Le premier contrôle tombé d'une étape : son nom fait le verdict."""


def chemins_de_course():
    """(journal, rapport, horodatage) de la course, sous
    ~/.erplibre/longtest, préfixés de NOM_BASE."""
    horodatage = time.strftime("%Y%m%d-%H%M%S")
    base = os.path.expanduser(f"~/.erplibre/longtest/{NOM_BASE}-{horodatage}")
    os.makedirs(os.path.dirname(base), exist_ok=True)
    return base + ".log", base + ".json", horodatage


def attendre_que(sonde, delai, pas=0.5):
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

    Le rapport porte « outil », qui filtre les rapports, « pid », qui
    empêche de défaire sous une course vivante, « hote » (cible et
    rebond), d'où --detruire rejoint le nœud, et la VM : « vmid », « nom »,
    « snippet », remis à vide quand ils sont défaits.

    Chaque commande passe par `lancer`, qui l'inscrit avec son code et sa
    sortie ; `controle(nom, ok, preuve)` écrit au journal « ── contrôle
    <nom> : réussi|ÉCHEC », la preuve, chaque commande inscrite depuis le
    contrôle précédent et, sur un échec, leurs sorties ; un échec lève
    Echec(nom). Une lecture répétée (`noter=False`) n'inscrit que sa
    dernière commande, au contrôle qui suit.
    """

    def __init__(self, args, journal, chemin, horodatage):
        self.args = args
        self.journal = journal
        self.chemin = chemin
        self.horodatage = horodatage
        self.hote = None
        self.node = ""
        self.vmid = 0
        self.nom = ""
        self.stockage = ""
        self.pont = ""
        self.ipconfig = ""
        self.dns = []
        self.reserve = 0
        self.lus = []
        self.sonde = None
        self.rapport = {
            "outil": OUTIL,
            "dry_run": args.dry_run,
            "pid": os.getpid(),
            "horodatage": horodatage,
            "hote": {"target": args.hote or "", "jump": args.jump or ""},
            "node": "",
            "vmid": None,
            "nom": "",
            "snippet": "",
            "pont_cree": False,
            "etapes": [],
        }

    # -- rapport ----------------------------------------------------------

    def ecrire(self):
        with open(self.chemin, "w", encoding="utf-8") as fh:
            json.dump(self.rapport, fh, indent=2)

    def noter(self, vmid, nom):
        """Inscrit la VM au rapport, à appeler AVANT la première commande
        qui peut la créer : une création interrompue laisse une VM que
        --detruire doit pouvoir nommer. Un VMID noté pour une VM qui
        n'existera jamais ne coûte rien, le défaire la dit absente."""
        self.vmid, self.nom = vmid, nom
        self.rapport.update(vmid=vmid, nom=nom, node=self.node)
        self.ecrire()

    def dire(self, message):
        dire(message, self.journal)

    # -- commandes --------------------------------------------------------

    def lancer(self, remote, delai=DELAI_COMMANDE, noter=True):
        """(code, sortie) de `remote` sur le nœud, par pve.run, qui ne lève
        jamais ; inscrits pour le prochain contrôle, ou gardés comme
        dernière sonde sans `noter`."""
        code, sortie = pve.run(self.hote, remote, delai)
        trace = (remote, code, sortie)
        if noter:
            self.noter_sonde()
            self.lus.append(trace)
        else:
            self.sonde = trace
        return code, sortie

    def noter_sonde(self):
        """Inscrit la dernière commande d'une lecture répétée, une fois."""
        if self.sonde:
            self.lus.append(self.sonde)
            self.sonde = None

    def controle(self, nom, ok, preuve=""):
        self.noter_sonde()
        lignes = [f"── contrôle {nom} : {'réussi' if ok else 'ÉCHEC'}"]
        if preuve:
            lignes.append(f"   {preuve}")
        for commande, code, sortie in self.lus:
            lignes.append(f"   $ {abrege(commande)}  → {code}")
            if not ok:
                for ligne in (sortie or "(rien)").rstrip().splitlines()[-15:]:
                    lignes.append(f"     {ligne}")
        self.lus = []
        for ligne in lignes:
            self.dire("    " + ligne)
        if not ok:
            raise Echec(nom)
        return True

    # -- lectures ---------------------------------------------------------

    def sonde_vm(self, noter=True):
        """parse_balloon_probe() de la VM : {status, config, now,
        meminfo}, la config étant celle EN VIGUEUR ; {} sans réponse."""
        code, sortie = self.lancer(
            pve.balloon_probe_cmd(self.node, self.vmid), noter=noter
        )
        return pve.parse_balloon_probe(sortie) if code == 0 else {}

    def config(self, noter=True):
        """La config en vigueur de la VM, {} sans réponse."""
        return self.sonde_vm(noter=noter).get("config") or {}

    def attente(self):
        """lire_attente() de la VM ; None sans réponse."""
        code, sortie = self.lancer(pve.pending_cmd(self.node, self.vmid))
        return lire_attente(sortie) if code == 0 else None

    def statut(self, noter=True):
        code, sortie = self.lancer(cmd_statut(self.vmid), noter=noter)
        return lire_statut(sortie) if code == 0 else ""

    def agent_repond(self, noter=True):
        code, _ = self.lancer(cmd_ping(self.vmid), delai=60, noter=noter)
        return code == 0

    def memtotal(self, noter=True):
        code, sortie = self.lancer(cmd_meminfo(self.vmid), delai=60, noter=noter)
        return lire_memtotal_agent(sortie) if code == 0 else 0

    def ligne_vm(self):
        """La ligne de « qm list » de la VM, celle que le menu passe à
        _pve_balloon_live ; {} sans elle."""
        code, sortie = self.lancer(CMD_LISTE)
        lignes = pve.parse_qm_list(sortie) if code == 0 else []
        return next((v for v in lignes if v["vmid"] == self.vmid), {})


# ---------------------------------------------------------------------------
# Les gestes partagés par plusieurs étapes.
# ---------------------------------------------------------------------------


def piloter_menu(course, appel, reponses, prefixe):
    """appel(todo) sur un TODO dont l'hôte retenu est le nœud de la course.

    input() reçoit repondeur(reponses) ; la sortie du menu est capturée,
    puis écrite au journal ; chaque commande que le menu envoie au nœud
    passe par pve.run, épié : elle est inscrite pour le prochain contrôle,
    et sa ligne ajoutée aux envoyées. Une invite inconnue fait tomber le
    contrôle « <prefixe>-prompt ». Rend (résultat, invites vues, commandes
    envoyées, texte affiché)."""
    todo = nouveau_menu(course.hote)
    vues, envoyes = [], []
    original = pve.run

    def espion(host, remote, timeout=120):
        code, sortie = original(host, remote, timeout)
        envoyes.append(remote)
        course.noter_sonde()
        course.lus.append((remote, code, sortie))
        return code, sortie

    tampon = io.StringIO()
    resultat, inattendue = None, None
    try:
        with (
            substitue(pve, "run", espion),
            substitue(builtins, "input", repondeur(reponses, vues)),
            contextlib.redirect_stdout(tampon),
        ):
            resultat = appel(todo)
    except InviteInattendue as invite:
        inattendue = str(invite)
    finally:
        for ligne in tampon.getvalue().splitlines():
            course.dire(f"      │ {ligne}")
    if inattendue is not None:
        course.controle(
            f"{prefixe}-prompt", False, f"invite inattendue : {inattendue!r}"
        )
    return resultat, vues, envoyes, tampon.getvalue()


def attendre_agent(course, prefixe):
    """L'agent invité répond, DELAI_AGENT secondes au plus."""
    ok = attendre_que(lambda: course.agent_repond(noter=False), DELAI_AGENT, pas=10)
    course.controle(
        f"{prefixe}-agent",
        bool(ok),
        "l'agent invité répond"
        if ok
        else f"aucune réponse de l'agent en {DELAI_AGENT} s : le user-data du"
        " dépôt l'installe au premier démarrage",
    )


def mesurer_reserve(course, ram_mib, prefixe):
    """La réserve du noyau de l'invité : `ram_mib`, sa RAM au démarrage,
    moins MemTotal. Elle sert de base aux contrôles qui suivent."""
    memtotal = course.memtotal()
    course.reserve = ram_mib - memtotal
    course.controle(
        f"{prefixe}-reserve",
        memtotal > 0 and 0 <= course.reserve <= RESERVE_MAX_MIB,
        f"MemTotal {memtotal} Mio pour {ram_mib} Mio, réserve {course.reserve} Mio",
    )
    return memtotal


def attendre_memtotal(course, ram_mib, prefixe):
    """MemTotal de l'invité dès qu'il vaut `ram_mib` moins la réserve :
    un module branché n'y compte qu'une fois mis en ligne par l'invité.
    C'est la seule preuve qu'il l'a été — la config de Proxmox et le
    ballon le comptent dès qu'il est branché."""
    lu = {"v": 0}

    def sonde():
        lu["v"] = course.memtotal(noter=False)
        return memtotal_conforme(lu["v"], ram_mib, course.reserve)

    ok = attendre_que(sonde, DELAI_MEMTOTAL, pas=3)
    course.controle(
        f"{prefixe}-memtotal",
        bool(ok),
        f"MemTotal {lu['v']} Mio pour {ram_mib} Mio, réserve {course.reserve} Mio",
    )
    return lu["v"]


def attendre_statut(course, voulu, delai):
    """Vrai dès que « qm status » dit `voulu`, `delai` secondes au plus."""
    return bool(attendre_que(lambda: course.statut(noter=False) == voulu, delai, pas=3))


# ---------------------------------------------------------------------------
# Les étapes. Chacune rend la preuve de son dernier contrôle, ou lève Echec.
# ---------------------------------------------------------------------------


def etape_node(course):
    """Étape 1 : le nœud se prête à la course ; la VM au rapport.

    Le code de retour de chaque LECTURE est regardé : une liste illisible
    n'est pas une liste vide, et de « pas de pont » la course peut
    reconfigurer le réseau du nœud (voir Descente.preparer_parent)."""
    cible = course.rapport["hote"]
    course.hote = joindre_racine(cible["target"], cible["jump"])
    course.controle(
        "node-reach",
        bool(course.hote),
        f"{cible['target']}, sudo {'oui' if (course.hote or {}).get('sudo') else 'non'}",
    )
    code, sortie = course.lancer(CMD_PVEVERSION)
    version = pve.parse_pveversion(sortie) if code == 0 else ""
    course.controle("node-pve", bool(version), f"pve-manager {version or '?'}")
    code, sortie = course.lancer(CMD_HOSTNAME)
    lignes = pve.strip_ssh_noise(sortie).split()
    course.node = lignes[0] if code == 0 and lignes else ""
    course.controle("node-name", bool(course.node), course.node)

    voulu = course.args.stockage
    code, sortie = course.lancer(CMD_STOCKAGES)
    images = pve.parse_storages(sortie) if code == 0 else []
    course.stockage = pve.pick_storage(images, voulu)
    course.controle(
        "node-storage",
        bool(course.stockage),
        course.stockage
        or (
            f"{voulu} n'est pas un stockage d'images actif"
            if voulu and code == 0
            else "aucun stockage d'images actif lisible"
        ),
    )
    code, sortie = course.lancer(CMD_EXTRAITS)
    extraits = [s["name"] for s in pve.parse_storages(sortie) if s.get("actif")]
    candidats = [s["name"] for s in images if s.get("actif") and s["name"] in extraits]
    course.controle("node-snippets-read", code == 0, "stockages d'extraits")
    # Le déploiement écrit l'extrait sur le stockage des IMAGES : il faut un
    # stockage par fichiers (dir, nfs, cifs) qui porte les deux contenus. Un
    # lvmthin, que pick_storage choisit souvent parce que le plus libre,
    # n'en porte jamais.
    if candidats:
        remede = f" : --stockage {candidats[0]} le choisit"
    else:
        remede = (
            " (« pvesm set <stockage> --content <contenus>,snippets »),"
            " puis --stockage le choisit"
        )
    course.controle(
        "node-snippets",
        course.stockage in extraits,
        f"{course.stockage} porte images et extraits"
        if course.stockage in extraits
        else f"le déploiement écrit son extrait cloud-init sur {course.stockage},"
        " qui n'accepte pas les extraits ; il faut un stockage par fichiers"
        " (dir, nfs, cifs) qui porte images et extraits" + remede,
    )

    code, sortie = course.lancer(CMD_PONTS)
    course.controle("node-bridges-read", code == 0, "liste des ponts")
    ponts = pve.parse_bridges(sortie)
    if not ponts and course.args.creer_pont:
        (pont, raison), _v, _e, _t = piloter_menu(
            course, lambda todo: todo._pve_make_internal_bridge(), [], "node-bridge"
        )
        course.rapport["pont_cree"] = bool(pont)
        course.ecrire()
        course.controle("node-bridge-created", bool(pont), pont or raison)
        ponts = [pont]
    course.pont = pve.pick_bridge(ponts)
    course.controle(
        "node-bridge",
        bool(course.pont),
        course.pont
        or "aucun pont : --creer-pont en crée un interne (sans port physique,"
        " NAT par l'uplink), que le nettoyage laisse en place",
    )
    # Un fichier illisible ferait d'un pont interne un pont « inconnu »,
    # donc une VM en DHCP là où personne ne répond : sans réseau, l'agent
    # invité ne s'installe pas, et c'est l'étape guest qui tomberait.
    code, interfaces = course.lancer(CMD_INTERFACES)
    course.controle("node-interfaces", code == 0, CMD_INTERFACES)
    code, resolv = course.lancer(pve.RESOLV_CMD)
    course.controle("node-resolv", code == 0, "resolv.conf du nœud")
    course.dns = pve.parse_nameservers(resolv)

    code, sortie = course.lancer(CMD_MEMOIRE_NOEUD)
    libre = hw.meminfo_available_mib(sortie) if code == 0 else 0
    besoin = SANS_BALLON_MIB + MARGE_NOEUD_MIB
    course.controle(
        "node-memory", libre >= besoin, f"MemAvailable {libre} Mio, {besoin} exigés"
    )
    code, sortie = course.lancer(CMD_VMID)
    vmid = lire_vmid(sortie) if code == 0 else 0
    course.controle("node-vmid", vmid > 0, f"VMID {vmid or '?'}")
    info_pont = pve.parse_bridge_config(interfaces).get(course.pont, {})
    course.ipconfig = pve.ipconfig_for(info_pont, vmid)
    # Une adresse fixe ne reçoit de résolveur que de « --nameserver » : sans
    # lui, l'invité ne résout rien et apt n'installe pas l'agent.
    course.controle(
        "node-dns",
        "dhcp" in course.ipconfig or bool(course.dns),
        f"{course.ipconfig}, résolveurs : {', '.join(course.dns) or 'aucun'}",
    )
    course.noter(vmid, nom_vm(course.horodatage))
    return (
        f"{course.node} (pve-manager {version}), {course.stockage},"
        f" {course.pont}, VMID {vmid}"
    )


def etape_deploy(course):
    """Étape 2 : les commandes du menu, case « mémoire à chaud » cochée,
    lancées une à une ; la VM tourne avec la configuration demandée."""
    cmds = preparer_deploiement(
        nouveau_menu(course.hote),
        course.nom,
        course.vmid,
        course.stockage,
        course.pont,
        course.ipconfig,
        course.dns,
    )
    ok, creation = creation_conforme(cmds)
    course.controle("deploy-cmd", ok, creation)
    volume = volume_extrait(course.stockage, course.vmid)
    if any(pve.snippet_name(course.vmid) in c for c in cmds):
        # Au rapport AVANT de l'écrire, comme la VM : --detruire le retire.
        course.rapport["snippet"] = volume
        course.ecrire()
    # Une à une, et la première qui échoue arrête la suite : la suivante
    # supposait son effet.
    tombee = ""
    for cmd in cmds:
        course.dire(f"    $ {abrege(cmd)}")
        code, _ = course.lancer(cmd, delai=DELAI_CREATION)
        if code:
            tombee = cmd
            break
    course.controle(
        "deploy-run",
        not tombee,
        f"tombée : {abrege(tombee)}" if tombee else f"{len(cmds)} commandes",
    )
    course.controle(
        "deploy-running",
        attendre_statut(course, "running", DELAI_DEMARRAGE),
        cmd_statut(course.vmid),
    )
    config = course.config()
    course.controle(
        "deploy-config",
        pve.memory_hotplug_on(config)
        and pve.memory_mib(config.get("memory")) == RAM_MIB
        and "balloon" not in config,
        f"numa {config.get('numa')}, hotplug {config.get('hotplug')},"
        f" memory {config.get('memory')}, balloon {config.get('balloon', '—')}",
    )
    return f"{course.nom} ({course.vmid}) : {abrege(creation, 120)}"


def etape_guest(course):
    """Étape 3 : l'agent invité répond ; MemTotal fixe la réserve."""
    attendre_agent(course, "guest")
    memtotal = mesurer_reserve(course, RAM_MIB, "guest")
    return f"MemTotal {memtotal} Mio, réserve du noyau {course.reserve} Mio"


def etape_raise(course):
    """Étape 4 : la hausse par le menu, ballon présent."""
    ligne = course.ligne_vm()
    course.controle("raise-row", ligne.get("status") == "running", f"{ligne}")
    reponses = [(INVITE_TAILLE, taille(HAUSSE_MIB)), (INVITE_APPLIQUER, "y")]
    _r, vues, envoyes, _texte = piloter_menu(
        course, lambda todo: todo._pve_balloon_live([ligne]), reponses, "raise"
    )
    pose = pve.memory_set_cmd(course.node, course.vmid, HAUSSE_MIB)
    course.controle(
        "raise-asked",
        invite_vue(vues, INVITE_TAILLE) and invite_vue(vues, INVITE_APPLIQUER),
        f"invites : {vues}",
    )
    course.controle("raise-sent", pose in envoyes, pose)
    config = course.config()
    course.controle(
        "raise-config",
        pve.memory_mib(config.get("memory")) == HAUSSE_MIB,
        f"memory en vigueur {config.get('memory')}",
    )
    attente = course.attente()
    course.controle("raise-pending", attente == 0, f"en attente : {attente}")
    memtotal = attendre_memtotal(course, HAUSSE_MIB, "raise")
    return f"memory {HAUSSE_MIB}, MemTotal {memtotal} Mio"


def effacer_attente(course):
    """Efface la « memory » en attente de la VM, s'il en reste une ou si
    l'attente est illisible : Proxmox l'appliquerait au prochain démarrage,
    et l'étape qui redémarre la VM tomberait pour une cause qui n'est pas
    la sienne. La commande et son code vont au journal directement, la
    trace des commandes d'une étape tombée sur une exception étant vidée."""
    attente = course.attente()
    if attente == 0:
        return
    annuler = pve.memory_revert_cmd(course.node, course.vmid)
    code, _ = course.lancer(annuler)
    course.dire(f"    en attente : {attente} ; $ {annuler}  → {code}")


def etape_revert(course):
    """Étape 5 : un échec réel de Proxmox, puis l'annulation du menu.

    Le plan du menu ne pose que des hausses, que Proxmox accepte : aucun
    échec ne s'y atteint. Sous pve.DIMM_STATIC_MIB, en revanche, Proxmox
    refuse le changement et garde la valeur EN ATTENTE ; la commande part
    donc à la main, puis _pve_memory_check, le code que le menu appelle
    après chaque memory_set_cmd, lit l'état qu'elle laisse. Une étape
    tombée avant que le menu l'efface laisse l'attente à effacer_attente."""
    try:
        return revert_par_le_menu(course)
    except Exception:
        effacer_attente(course)
        raise


def revert_par_le_menu(course):
    """Le corps de etape_revert, qui pose l'attente que le menu efface."""
    avant = pve.memory_mib(course.config().get("memory"))
    code, sortie = course.lancer(
        pve.memory_set_cmd(course.node, course.vmid, TROP_BAS_MIB)
    )
    course.controle(
        "revert-refused",
        code != 0 and str(pve.DIMM_STATIC_MIB) in sortie,
        f"code {code}, plancher {pve.DIMM_STATIC_MIB} Mio cité",
    )
    attente = course.attente()
    course.controle(
        "revert-pending-before", attente == TROP_BAS_MIB, f"en attente : {attente}"
    )
    reponses = [(INVITE_ANNULER, "y")]
    echec, vues, envoyes, _texte = piloter_menu(
        course,
        lambda todo: todo._pve_memory_check(
            course.node, course.vmid, TROP_BAS_MIB, code
        ),
        reponses,
        "revert",
    )
    annuler = pve.memory_revert_cmd(course.node, course.vmid)
    course.controle(
        "revert-offered",
        bool(echec) and invite_vue(vues, INVITE_ANNULER) and annuler in envoyes,
        f"{echec!r} ; invites : {vues}",
    )
    attente = course.attente()
    course.controle("revert-pending-after", attente == 0, f"en attente : {attente}")
    apres = pve.memory_mib(course.config().get("memory"))
    course.controle(
        "revert-config",
        bool(avant) and apres == avant,
        f"memory en vigueur {apres}, {avant} avant",
    )
    return f"{TROP_BAS_MIB} refusé, attente annulée, memory {apres}"


def etape_noballoon(course):
    """Étape 6 : la VM sans ballon ; seule une hausse par les modules passe,
    et le menu la propose malgré le refus du ballon.

    Rien ne doit attendre avant l'arrêt : « qm start » appliquerait la
    valeur en attente, et l'étape mesurerait une autre VM que la sienne."""
    attente = course.attente()
    course.controle("noballoon-clean", attente == 0, f"en attente : {attente}")
    course.lancer(cmd_arret(course.vmid), delai=DELAI_ARRET + 60)
    if not attendre_statut(course, "stopped", DELAI_ARRET):
        course.lancer(cmd_stop(course.vmid), delai=DELAI_ARRET)
    course.controle(
        "noballoon-stopped",
        attendre_statut(course, "stopped", DELAI_ARRET),
        cmd_statut(course.vmid),
    )
    code, _ = course.lancer(cmd_sans_ballon(course.vmid))
    course.controle("noballoon-set", code == 0, cmd_sans_ballon(course.vmid))
    code, _ = course.lancer(cmd_demarrer(course.vmid), delai=DELAI_DEMARRAGE)
    course.controle(
        "noballoon-start",
        code == 0 and attendre_statut(course, "running", DELAI_DEMARRAGE),
        cmd_demarrer(course.vmid),
    )
    attendre_agent(course, "noballoon")
    config = course.config()
    depart = pve.memory_mib(config.get("memory"))
    course.controle(
        "noballoon-device",
        str(config.get("balloon")) == "0" and 0 < depart < SANS_BALLON_MIB,
        f"balloon {config.get('balloon')}, memory {depart}",
    )
    mesurer_reserve(course, depart, "noballoon")

    ligne = course.ligne_vm()
    reponses = [(INVITE_TAILLE, taille(SANS_BALLON_MIB)), (INVITE_APPLIQUER, "y")]
    _r, vues, envoyes, texte = piloter_menu(
        course, lambda todo: todo._pve_balloon_live([ligne]), reponses, "noballoon"
    )
    course.controle(
        "noballoon-refusal",
        t("this VM has no balloon device") in texte and invite_vue(vues, INVITE_TAILLE),
        f"invites : {vues}",
    )
    pose = pve.memory_set_cmd(course.node, course.vmid, SANS_BALLON_MIB)
    moniteur = [c for c in envoyes if "/monitor" in c]
    course.controle(
        "noballoon-sent",
        pose in envoyes and not moniteur,
        f"{pose} ; moniteur : {moniteur or 'rien'}",
    )
    config = course.config()
    course.controle(
        "noballoon-config",
        pve.memory_mib(config.get("memory")) == SANS_BALLON_MIB
        and str(config.get("balloon")) == "0",
        f"memory {config.get('memory')}, balloon {config.get('balloon')}",
    )
    attente = course.attente()
    course.controle("noballoon-pending", attente == 0, f"en attente : {attente}")
    memtotal = attendre_memtotal(course, SANS_BALLON_MIB, "noballoon")
    return f"{depart} → {SANS_BALLON_MIB} sans ballon, MemTotal {memtotal} Mio"


FONCTIONS = {
    "node": etape_node,
    "deploy": etape_deploy,
    "guest": etape_guest,
    "raise": etape_raise,
    "revert": etape_revert,
    "noballoon": etape_noballoon,
}


# ---------------------------------------------------------------------------
# Défaire : la fin de course et --detruire partagent ce code.
# ---------------------------------------------------------------------------


def detruire_vm(hote, vmid, nom, journal):
    """Arrête puis détruit la VM `vmid` du nœud `hote`, si elle porte
    exactement le nom `nom`. Rend True si elle n'existe plus.

    Par le VMID et par égalité stricte du nom : le VMID d'une VM détruite
    hors de la course peut être repris par une autre, qu'un « --purge »
    emporterait avec ses disques et ses sauvegardes. L'arrêt est constaté
    avant la destruction : « qm stop » rend la main dès la tâche lancée,
    et « qm destroy » refuse une VM qui tourne encore."""
    code, sortie = pve.run(hote, CMD_LISTE, DELAI_COMMANDE)
    if code:
        dire(f"    ✗ « qm list » illisible sur {hote['target']} : rien touché", journal)
        return False
    presentes = {v["vmid"]: v.get("name") or "" for v in pve.parse_qm_list(sortie)}
    if vmid not in presentes:
        dire(f"    — {vmid} déjà absente de {hote['target']}", journal)
        return True
    if presentes[vmid] != nom:
        dire(
            f"    ✗ {vmid} s'appelle « {presentes[vmid]} », pas « {nom} » :"
            " rien touché",
            journal,
        )
        return False
    pve.run(hote, cmd_stop(vmid) + " || true", DELAI_ARRET + 120)
    for _ in range(30):
        _c, etat = pve.run(hote, cmd_statut(vmid), DELAI_COMMANDE)
        if lire_statut(etat) == "stopped":
            break
        time.sleep(6)
    code, sortie = pve.run(hote, cmd_detruire(vmid), 600)
    if code:
        dire(f"    ✗ {cmd_detruire(vmid)} : code {code}", journal)
        for ligne in sortie.strip().splitlines()[-3:]:
            dire(f"      {ligne}", journal)
        return False
    dire(f"    ✓ {nom} ({vmid}) détruite", journal)
    return True


def a_defaire(rapport):
    """Vrai quand `rapport` nomme une VM ou un extrait encore à défaire."""
    return bool(rapport.get("vmid") or rapport.get("snippet"))


def defaire(rapport, ecrire, journal):
    """Défait la VM et l'extrait que `rapport` nomme, sur le nœud qu'il
    nomme ; sudo est déduit à nouveau par joindre_racine. L'extrait ne part
    qu'une fois la VM absente : il porte son VMID, et une autre VM qui l'a
    repris s'en sert. `ecrire()` récrit le rapport après chaque pièce
    défaite. Rend la liste de ce qui reste debout."""
    if not a_defaire(rapport):
        return []
    vmid, nom = rapport.get("vmid"), rapport.get("nom") or ""
    volume = rapport.get("snippet") or ""
    cible = rapport.get("hote") or {}
    hote = joindre_racine(cible.get("target") or "", cible.get("jump") or "")
    if not hote:
        return [f"VM {vmid} ({nom})" if vmid else f"extrait {volume}"]
    if vmid:
        if not detruire_vm(hote, int(vmid), nom, journal):
            return [f"VM {vmid} ({nom})"]
        rapport["vmid"] = None
        ecrire()
    if volume:
        code, _ = pve.run(hote, cmd_retrait_extrait(volume), DELAI_COMMANDE)
        if code:
            dire(f"    ✗ extrait {volume} : code {code}", journal)
            return [f"extrait {volume}"]
        dire(f"    ✓ extrait {volume} retiré", journal)
        rapport["snippet"] = ""
        ecrire()
    return []


def dernier_rapport_a_defaire(dossier=None):
    """(chemin, rapport) du rapport le plus récent de ce test qui nomme
    quelque chose à défaire, ou ("", {}). Un rapport à blanc n'a rien
    créé ; celui d'une course VIVANTE est écarté : défaire sous elle
    détruirait la VM qu'elle mesure."""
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


def pont_laisse(rapport):
    """La ligne qui dit le pont que --creer-pont a posé et que rien ne
    défait, "" quand la course n'en a pas créé. Ce pont est de
    l'infrastructure du nœud : sa strophe dans /etc/network/interfaces et
    sa règle MASQUERADE restent, et d'autres VM s'y branchent ensuite."""
    if not rapport.get("pont_cree"):
        return ""
    return (
        f"pont {pve.INTERNAL_BRIDGE} créé par la course, laissé en place"
        " (infrastructure du nœud)"
    )


def detruire(journal, dry_run=False):
    """--detruire : défait ce que le dernier rapport nomme, après une
    confirmation « OUI ». Le nœud vient du rapport : le menu des défaires
    lance ce script sans --hote."""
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
    cible = rapport.get("hote") or {}
    dire(f"  rapport : {chemin}", journal)
    rebond = f" (rebond {cible['jump']})" if cible.get("jump") else ""
    dire(f"    nœud     {cible.get('target') or '?'}{rebond}", journal)
    if rapport.get("vmid"):
        dire(f"    VM       {rapport['vmid']} « {rapport.get('nom') or '?'} »", journal)
    if rapport.get("snippet"):
        dire(f"    extrait  {rapport['snippet']}", journal)
    if pont_laisse(rapport):
        dire(f"    reste    {pont_laisse(rapport)}", journal)
    if dry_run:
        dire("\n  --dry-run : rien ne sera défait.", journal)
        return 0
    if input("\n  Défaire tout cela ? (tapez OUI) : ").strip() != "OUI":
        dire("  annulé.", journal)
        return 1

    def ecrire():
        with open(chemin, "w", encoding="utf-8") as fh:
            json.dump(rapport, fh, indent=2)

    debout = defaire(rapport, ecrire, journal)
    if debout:
        dire(f"\n  ⚠ encore debout : {', '.join(debout)}", journal)
        return 1
    if pont_laisse(rapport):
        dire(
            f"\n  la VM et son extrait sont défaits ; {pont_laisse(rapport)}.", journal
        )
    else:
        dire("\n  tout est défait.", journal)
    return 0


# ---------------------------------------------------------------------------
# Le plan, les prérequis, la course.
# ---------------------------------------------------------------------------


def annoncer(course):
    """Le plan : le nœud, la VM, ses tailles, chaque étape et ce dont elle
    dépend."""
    d = course.dire
    cible = course.rapport["hote"]
    rebond = f" par {cible['jump']}" if cible["jump"] else ""
    d(f"  nœud : {cible['target']}{rebond}")
    d(
        f"  VM : {nom_vm(course.horodatage)}, {DISTRO} {VERSION}, {VCPUS} vCPU,"
        f" disque {DISQUE}, RAM {RAM_MIB} → {HAUSSE_MIB} → {SANS_BALLON_MIB} Mio"
    )
    d("  étapes :")
    for rang, etape in enumerate(ETAPES, 1):
        apres = ", ".join(DEPENDANCES[etape]) or "—"
        d(f"    {rang:>2}. {etape:<10} {DESCRIPTION[etape]}")
        d(f"        après : {apres}")


def montrer_commandes(course):
    """Les commandes distantes de la course (--dry-run), sans rien lancer
    ni lire du nœud : ce qui dépend de lui (VMID, nom du nœud, stockage,
    pont, adresse) y figure entre chevrons."""
    d = course.dire
    v, n = VMID_GABARIT, NOEUD_GABARIT
    d("  commandes, sur le nœud :")
    for remote in LECTURES_NOEUD:
        d(f"    {'node':<10} $ {remote}")
    if course.args.creer_pont:
        d(
            f"    {'node':<10} sans pont : TODO._pve_make_internal_bridge"
            " (pont sans port physique, NAT par l'uplink)"
        )
    cmds = preparer_deploiement(
        nouveau_menu(),
        nom_vm(course.horodatage),
        v,
        course.args.stockage or "<stockage>",
        "<pont>",
        "<ipconfig>",
        (),
        creer=False,
    )
    if not any(pve.snippet_name(v) in c for c in cmds):
        d(f"    {'deploy':<10} aucune clé ssh locale : pas d'extrait cloud-init")
    for cmd in cmds + [cmd_statut(v), pve.balloon_probe_cmd(n, v)]:
        d(f"    {'deploy':<10} $ {abrege(gabarit(cmd))}")
    for cmd in (cmd_ping(v), cmd_meminfo(v)):
        d(f"    {'guest':<10} $ {gabarit(cmd)}")
    for etape, cmds in (
        ("raise", [pve.memory_set_cmd(n, v, HAUSSE_MIB), pve.pending_cmd(n, v)]),
        (
            "revert",
            [
                pve.memory_set_cmd(n, v, TROP_BAS_MIB),
                pve.pending_cmd(n, v),
                pve.memory_revert_cmd(n, v),
            ],
        ),
        (
            "noballoon",
            [
                pve.pending_cmd(n, v),
                cmd_arret(v),
                cmd_sans_ballon(v),
                cmd_demarrer(v),
                pve.memory_set_cmd(n, v, SANS_BALLON_MIB),
            ],
        ),
        (
            "cleanup",
            [
                cmd_stop(v) + " || true",
                cmd_detruire(v),
                cmd_retrait_extrait(
                    volume_extrait(course.args.stockage or "<stockage>", v)
                ),
                CMD_LISTE,
            ],
        ),
    ):
        for cmd in cmds:
            d(f"    {etape:<10} $ {gabarit(cmd)}")
    d(
        f"    {'raise':<10} le menu : TODO._pve_balloon_live, taille"
        f" {taille(HAUSSE_MIB)}, puis « y »"
    )
    d(f"    {'revert':<10} le menu : TODO._pve_memory_check, « y » à l'annulation")


def prerequis(course):
    """[raison] de refuser la course, [] quand ce poste s'y prête. Le nœud,
    lui, est éprouvé par l'étape « node »."""
    raisons = []
    if not cle_publique():
        raisons.append(
            "aucune clé ssh publique : sans elle, pas de user-data, donc pas"
            " d'agent invité"
        )
    autres = autre_descente()
    if autres:
        raisons.append(f"un autre test long tourne ({', '.join(map(str, autres))})")
    return raisons


def mener_etapes(course):
    """Chaque étape dans l'ordre, sautée quand une dépendance a manqué.
    Rend les lignes du rapport, une par étape."""
    verdicts = {}
    for etape in ETAPES:
        debut = time.time()
        ligne = {"etape": etape, "verdict": "PASSED", "detail": ""}
        manque = bloquee_par(etape, verdicts)
        if manque:
            ligne.update(verdict="SKIPPED", detail=f"after {','.join(manque)}")
        else:
            course.dire(f"  ── {etape} : {DESCRIPTION[etape]}")
            try:
                ligne["preuve"] = FONCTIONS[etape](course)
            except Echec as echec:
                ligne.update(verdict="FAILED", detail=str(echec))
            except Exception as souci:  # noqa: BLE001 - une étape, pas tout
                course.lus = []
                ligne.update(
                    verdict="FAILED",
                    detail=f"exception {type(souci).__name__}",
                )
                course.dire(f"    ✗ {type(souci).__name__} : {souci}")
        # Ce que l'étape a lancé après son dernier contrôle va au journal
        # sous elle, pas sous l'étape suivante.
        course.noter_sonde()
        for commande, code, _sortie in course.lus:
            course.dire(f"       $ {abrege(commande)}  → {code}")
        course.lus = []
        ligne["duree_s"] = round(time.time() - debut, 1)
        verdicts[etape] = ligne["verdict"]
        course.rapport["etapes"].append(ligne)
        course.ecrire()
        marque = {"PASSED": "✅", "SKIPPED": "⚪"}.get(ligne["verdict"], "❌")
        course.dire(f"  {marque} {etape} : {verdict_texte(ligne)}")
    return course.rapport["etapes"]


def nettoyer(course):
    """Le nettoyage de fin de course, verdict « cleanup » : la VM et son
    extrait défaits (sauf --garder), puis « qm list » relu pour n'y
    trouver aucun reste."""
    debut = time.time()
    course.dire("  ── cleanup")
    restes = []
    if not course.args.garder:
        vmid = course.rapport.get("vmid")
        restes += defaire(course.rapport, course.ecrire, course.journal)
        if vmid and not restes:
            code, sortie = pve.run(course.hote, CMD_LISTE, DELAI_COMMANDE)
            presentes = [v["vmid"] for v in pve.parse_qm_list(sortie)]
            if code:
                restes.append("qm list illisible après la destruction")
            elif int(vmid) in presentes:
                restes.append(f"VM {vmid}")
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
    marque = {"PASSED": "✅", "SKIPPED": "⚪"}.get(ligne["verdict"], "❌")
    course.dire(f"  {marque} cleanup : {verdict_texte(ligne)}")
    if pont_laisse(course.rapport):
        course.dire(f"  {pont_laisse(course.rapport)}")


def mener(argv):
    parseur = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parseur.add_argument(
        "--hote",
        default="",
        help="le nœud Proxmox : alias ssh ou utilisateur@adresse",
    )
    parseur.add_argument("--jump", default="", help="l'hôte de rebond ssh")
    parseur.add_argument("--dry-run", action="store_true")
    parseur.add_argument(
        "--garder",
        action="store_true",
        help="garder la VM après la course",
    )
    parseur.add_argument("--detruire", action="store_true")
    parseur.add_argument(
        "--stockage",
        default="",
        help="le stockage des disques et de l'extrait cloud-init (défaut : le"
        " stockage d'images le plus libre, comme le menu)",
    )
    parseur.add_argument(
        "--creer-pont",
        action="store_true",
        help="sans pont sur le nœud, en créer un interne (NAT, sans port)",
    )
    args = parseur.parse_args(argv)
    if not args.detruire and not args.hote:
        parseur.error("--hote est requis, sauf avec --detruire")

    journal, chemin, horodatage = chemins_de_course()
    if args.detruire:
        return detruire(journal, dry_run=args.dry_run)

    if args.dry_run:
        chemin = chemin[:-5] + "-dryrun.json"
    course = Course(args, journal, chemin, horodatage)
    course.dire(f"  journal : {journal}")
    annoncer(course)
    if args.dry_run:
        montrer_commandes(course)
        course.ecrire()
        course.dire(f"  rapport : {chemin}")
        course.dire("  --dry-run : rien n'a été lancé sur le nœud.")
        return 0

    raisons = prerequis(course)
    if raisons:
        for raison in raisons:
            course.dire(f"  ✗ {raison}")
        course.dire("  la course ne part pas : rien n'a été touché.")
        return 1
    course.ecrire()
    course.dire(f"  rapport : {chemin}")
    try:
        mener_etapes(course)
    finally:
        nettoyer(course)
    for ligne in resume(course.rapport["etapes"]):
        course.dire(ligne)
    if course.args.garder:
        course.dire("  la VM est gardée : --detruire la défait")
    return code_sortie(course.rapport["etapes"])


if __name__ == "__main__":
    sys.exit(mener(sys.argv[1:]))
