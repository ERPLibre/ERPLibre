#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La RAM d'une VM bouge-t-elle à chaud, par le ballon puis par virtio-mem ?

Une vraie Debian 13 (image « generic », noyau standard) déployée par
deploy_qemu.py avec un ballon et un périphérique virtio-mem : RAM 2 Gio
au démarrage, RAM de démarrage 3 Gio (le plafond du ballon), 6 Gio
atteignables VM allumée. Chaque étape passe par ce que le menu lance —
hw.live_memory_state, hw.live_memory_plan, hw.hw_plan, hw.build_want, les
invites de la console — et non par une copie de leur logique ; seules les
commandes partent sans question.

1. deploy : la VM est créée, nommée au rapport avec son UUID, joignable ;
2. xml : maxMemory 6 Gio à un emplacement, une cellule NUMA de 3 Gio, le
   virtio-mem de 3 Gio (bloc 2 Mio, rien de demandé), le ballon virtio ;
3. guest : le pilote virtio_mem de l'invité tient le périphérique, et la
   mémoire ajoutée se met en ligne d'elle-même ;
4. stats : la période de collecte du ballon, armée, publie les compteurs
   de l'invité ; MemTotal fixe la réserve du noyau ;
5. plug : 2 → 5 Gio, le ballon dégonflé puis 2 Gio branchés ;
6. unplug-partial : 5 → 4 Gio ;
7. unplug-full : 4 → 3 Gio, un reste d'un bloc toléré ;
8. balloon : 3 → 2 Gio, par le ballon seul ;
9. refusals : 7 Gio (au-dessus du virtio-mem), 256 Mio (sous la mémoire
   occupée), puis 2 Gio quand 1 Gio est branché (4 Gio en tout) — chacun
   refusé avec sa raison ;
10. reboot : « virsh reboot » garde la taille demandée, l'invité la
    rebranche ;
11. form : VM éteinte, le formulaire matériel porte le plafond à 8 Gio,
    retire le périphérique, le repose à 4 Gio ; la VM redémarre et 1 Gio
    se branche ;
12. plat : VM éteinte, sa définition aplatie (ni cellule NUMA, ni
    maxMemory, ni périphérique mémoire) ; les invites de la console
    demandent « RAM à chaud (virtio-mem) » avec « [—] », et 4 Gio y
    posent virtio-mem en trois appels virt-xml ; la VM redémarre et 1 Gio
    se branche.

Une étape qui échoue arrête celles qui en dépendent (DEPENDANCES), et le
verdict nomme le premier contrôle tombé : FAILED(plug-current). Le
nettoyage passe quand même, sauf --garder.

Il vit dans long_test/ et non dans test/ : il crée une vraie VM, et la
mène pendant de longues minutes.

CE QU'IL TOUCHE, ET COMMENT IL LE DÉFAIT

Le rapport nomme la VM AVANT sa création, puis son UUID. « --detruire »
ne défait que ce domaine, et seulement s'il porte encore cet UUID, et
l'entrée ~/.ssh/config qui le nomme.

  ./long_test/qemu_memory.py               # les douze étapes
  ./long_test/qemu_memory.py --dry-run     # le plan, rien de créé
  ./long_test/qemu_memory.py --garder      # garder la VM après la course
  ./long_test/qemu_memory.py --detruire    # défaire la course
"""

import argparse
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from unittest import mock

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)
sys.path.insert(0, os.path.join(RACINE, "long_test"))

from descente import (  # noqa: E402
    Descente,
    autre_descente,
    cle_publique,
    descente_vivante,
    detruire_etage1,
    dire,
    drapeaux_cache,
    retirer_alias,
)
from install_erplibre_home import (  # noqa: E402
    CMD_BOOT_ID,
    adresse_de,
    attendre_ssh,
    rafraichir_sudo,
    ssh_base,
)

from script.todo import qemu_hardware as hw  # noqa: E402
from script.todo.qemu_privilege import system_path  # noqa: E402
from script.todo.system_swap import (  # noqa: E402
    CHEMIN_AUTO_ONLINE,
    CHEMIN_VIRTIO_MEM,
)
from script.todo.todo_i18n import t  # noqa: E402

OUTIL = "qemu_memory"
NOM_BASE = "qemu-mem"
URI = hw.CONNECT

DISTRO, VERSION = "debian", "13"
DEPLOY = os.path.join(RACINE, "script/qemu/deploy_qemu.py")
PYTHON_VENV = os.path.join(RACINE, ".venv.erplibre/bin/python")

# La VM, en Mio. RAM : la cible du ballon au démarrage. RAM_MAX : la RAM de
# démarrage, plafond du ballon. HOTPLUG : la plus haute atteignable VM
# allumée ; le virtio-mem en porte l'écart avec RAM_MAX.
RAM_MIB = 2048
RAM_MAX_MIB = 3072
HOTPLUG_MIB = 6144
VMEM_MIB = HOTPLUG_MIB - RAM_MAX_MIB
VCPUS = 2
DISQUE = "10G"

# Les cibles des étapes, en Mio. Chacune suppose l'état que la précédente
# laisse : PLUG part de RAM_MIB, BALLON d'un virtio-mem débranché.
PLUG_MIB = 5120
PARTIEL_MIB = 4096
BALLON_MIB = 2048
TROP_HAUT_MIB = HOTPLUG_MIB + 1024
# Sous toute mémoire occupée plus LIVE_MARGIN_MIB, quel que soit l'invité.
TROP_BAS_MIB = 256
# Le formulaire, VM éteinte : le plafond relevé, puis le périphérique
# retiré (« 0 »), puis reposé. build_want lit ces chaînes comme le champ.
FORM_HAUSSE = "8G"
FORM_RETRAIT = "0"
FORM_RETOUR = "4G"
# La VM aplatie, sans virtio-mem : la réponse à l'invite « RAM à chaud ».
PLAT_HOTPLUG = "4G"
# Le plus d'invites que repondeur accepte avant de lever : une invite qui
# redemande sur une réponse vide tournerait sinon sans fin, sortie captée.
INVITES_MAX = 50

# Les valeurs de auto_online_blocks qui mettent la mémoire ajoutée en ligne
# (system_swap.CHEMIN_AUTO_ONLINE) ; « offline » la laisse hors ligne.
AUTO_ONLINE_UTILES = ("online", "online_movable", "online_kernel")

# MemTotal de l'invité suit sa RAM moins une réserve du noyau, lue à
# l'étape « stats » : les tables de pages de la RAM de démarrage, réservées
# au démarrage, ne bougent plus ensuite. RESERVE_MAX_MIB borne une réserve
# plausible ; TOLERANCE_MEMTOTAL_MIB l'écart admis d'une mesure à l'autre.
RESERVE_MAX_MIB = 512
TOLERANCE_MEMTOTAL_MIB = 128

# Ce que l'hôte doit avoir de libre au départ : le plus haut que la course
# branche, la marge que le plan exige, et de quoi ne pas faire échanger
# l'hôte pendant qu'elle tourne.
MARGE_HOTE_MIB = 1024

ETAPES = (
    "deploy",
    "xml",
    "guest",
    "stats",
    "plug",
    "unplug-partial",
    "unplug-full",
    "balloon",
    "refusals",
    "reboot",
    "form",
    "plat",
)
DEPENDANCES = {
    "deploy": (),
    "xml": ("deploy",),
    "guest": ("deploy",),
    "stats": ("guest",),
    "plug": ("xml", "stats"),
    "unplug-partial": ("plug",),
    "unplug-full": ("unplug-partial",),
    "balloon": ("unplug-full",),
    "refusals": ("balloon",),
    "reboot": ("refusals",),
    "form": ("xml", "stats"),
    "plat": ("xml", "stats"),
}

DESCRIPTION = {
    "deploy": f"{DISTRO} {VERSION}, RAM {RAM_MIB}/{RAM_MAX_MIB},"
    f" virtio-mem jusqu'à {HOTPLUG_MIB} Mio",
    "xml": "maxMemory, cellule NUMA, virtio-mem, ballon dans le XML vivant",
    "guest": "pilote virtio_mem lié, auto_online_blocks, MemTotal",
    "stats": "période de collecte armée, compteurs de l'invité, réserve",
    "plug": f"{RAM_MIB} → {PLUG_MIB} Mio : ballon dégonflé, virtio-mem",
    "unplug-partial": f"{PLUG_MIB} → {PARTIEL_MIB} Mio par virtio-mem",
    "unplug-full": f"{PARTIEL_MIB} → {RAM_MAX_MIB} Mio, tout débranché",
    "balloon": f"{RAM_MAX_MIB} → {BALLON_MIB} Mio par le ballon seul",
    "refusals": f"{TROP_HAUT_MIB} Mio, {TROP_BAS_MIB} Mio, puis"
    f" {BALLON_MIB} Mio avec {PARTIEL_MIB - RAM_MAX_MIB} Mio branchés :"
    " refusés",
    "reboot": "virsh reboot : la taille demandée reste, l'invité rebranche",
    "form": f"VM éteinte : {FORM_HAUSSE}, retrait, {FORM_RETOUR} ;"
    " redémarrée, rebranchée",
    "plat": f"VM éteinte et aplatie : invite RAM à chaud {PLAT_HOTPLUG},"
    " trois appels virt-xml ; redémarrée, rebranchée",
}

# Les attentes, en secondes. Les compteurs du ballon arrivent à la période
# de collecte (5 s) : le premier rapport avant ATTENTE_STATS.
ATTENTE_STATS = 6
DELAI_CREATION = 1800
DELAI_SSH = 600
DELAI_VIRSH = 120
DELAI_ARRET = 180
DELAI_MEMTOTAL = 60
# Relectures des compteurs quand le dernier rapport précède un changement.
RELECTURES_STATS = 3
# Le pilote virtio_mem de l'invité retente un changement resté court (blocs
# occupés, mémoire manquante) au bout de 50 s au moins, puis d'un délai qui
# double jusqu'à 300 s (VIRTIO_MEM_RETRY_TIMER_MIN_MS et _MAX_MS) : un
# <current> immobile depuis moins longtemps n'est pas bloqué. La borne
# couvre la première reprise ; BALLOON_WAIT_MAX_S borne toujours le tout.
IMMOBILE_VMEM_S = 65


# ---------------------------------------------------------------------------
# Ce qui se calcule sans rien toucher : noms, commandes, lectures.
# ---------------------------------------------------------------------------


def nom_vm(horodatage):
    """La VM de la course : NOM_BASE, la distribution et l'horodatage.

    Deux courses ne nomment jamais le même domaine. [a-z0-9-] seulement :
    le nom sert aussi d'alias ssh et de nom d'hôte.
    """
    return f"{NOM_BASE}-{DISTRO}-{VERSION}-{horodatage}"


def argv_deploiement(nom, cle_pub="", drapeaux=()):
    """deploy_qemu.py pour la VM, sans « sudo » : la distribution et la
    version du test, ses tailles, la clé ssh, puis `drapeaux` (le cache).
    --no-upgrade : la mise à jour des paquets au premier démarrage n'apprend
    rien sur la mémoire et coûte des minutes."""
    argv = [
        PYTHON_VENV,
        DEPLOY,
        "--distro",
        DISTRO,
        "--version",
        VERSION,
        "--name",
        nom,
        "--vcpus",
        str(VCPUS),
        "--memory",
        str(RAM_MIB),
        "--max-memory",
        str(RAM_MAX_MIB),
        "--hotplug-memory",
        str(HOTPLUG_MIB),
        "--disk-size",
        DISQUE,
        "--no-upgrade",
    ]
    if cle_pub:
        argv += ["--ssh-key", cle_pub]
    return argv + list(drapeaux)


# Trois lignes étiquetées : les entrées du pilote virtio_mem, la valeur de
# auto_online_blocks, la ligne MemTotal de /proc/meminfo. Une entrée ou un
# fichier absent donne une valeur vide, pas une erreur.
CMD_MEMOIRE_INVITE = (
    "printf 'virtio_mem=%s\\n' "
    f"\"$(ls {CHEMIN_VIRTIO_MEM} 2>/dev/null | tr '\\n' ' ')\"; "
    "printf 'auto_online=%s\\n' "
    f'"$(cat {CHEMIN_AUTO_ONLINE} 2>/dev/null)"; '
    "grep '^MemTotal:' /proc/meminfo"
)


def lire_memoire_invite(texte):
    """Les lignes de CMD_MEMOIRE_INVITE -> {"virtio_mem": [entrées],
    "auto_online": str, "memtotal_mib": int}. Les lignes qu'ssh mêle à la
    sortie sont ignorées ; une valeur absente reste vide, ou 0."""
    lu = {"virtio_mem": [], "auto_online": "", "memtotal_mib": 0}
    for ligne in (texte or "").splitlines():
        if ligne.startswith("virtio_mem="):
            lu["virtio_mem"] = ligne.split("=", 1)[1].split()
        elif ligne.startswith("auto_online="):
            lu["auto_online"] = ligne.split("=", 1)[1].strip()
        elif ligne.startswith("MemTotal:"):
            champs = ligne.split()
            if len(champs) >= 2 and champs[1].isdigit():
                lu["memtotal_mib"] = int(champs[1]) // 1024
    return lu


_BOOT_ID = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")


def lire_boot_id(texte):
    """La ligne de `texte` qui a la forme d'un boot_id du noyau, "" sans
    elle. ssh mêle ses avertissements à la sortie, avant comme après."""
    for ligne in (texte or "").splitlines():
        if _BOOT_ID.match(ligne.strip()):
            return ligne.strip()
    return ""


def pilote_lie(entrees):
    """Vrai quand le pilote virtio_mem tient un périphérique : une entrée
    « virtio… », comme system_swap.virtio_mem_actif le lit sur place."""
    return any(e.startswith("virtio") for e in entrees or ())


def memtotal_conforme(memtotal_mib, ram_mib, reserve_mib):
    """Vrai quand MemTotal vaut `ram_mib` moins la réserve du noyau, à
    TOLERANCE_MEMTOTAL_MIB près."""
    attendu = ram_mib - reserve_mib
    return abs(attendu - memtotal_mib) <= TOLERANCE_MEMTOTAL_MIB


def en_retard(stats, etat):
    """Vrai quand le relevé `stats` précède le dernier changement de la VM
    d'état `etat`, au sens où le plan le refuserait : comparé à la RAM de
    l'invité (hw.guest_ram_mib), et aussi à « actual » seul tant que le
    virtio-mem ne tient rien, où le plan est celui du ballon."""
    vmem = etat.get("vmem") or {}
    branche = vmem.get("current_mib") or 0
    total = hw.guest_ram_mib(
        (stats.get("actual") or 0) // 1024, etat.get("max_mem_mib"), branche
    )
    if hw.stats_lag(stats, total * 1024):
        return True
    return branche <= hw.BALLOON_TOLERANCE_MIB and hw.stats_lag(stats)


def degonfle_d_abord(actual_mib, boot_mib):
    """Vrai quand le ballon retient des pages sous la RAM de démarrage, à la
    tolérance près : un plan virtio-mem commence alors par « setmem »."""
    return actual_mib + hw.BALLOON_TOLERANCE_MIB < boot_mib


def signature(cmds, nom):
    """Les commandes d'un plan à chaud sans le « virsh --connect URI »
    commun ni le domaine : « setmem 3072M --live --config ». None quand une
    commande n'a pas cette forme, ou vise un autre domaine que `nom`."""
    lignes = []
    for argv in cmds or ():
        if list(argv[:3]) != ["virsh", "--connect", URI] or len(argv) < 5:
            return None
        if argv[4] != nom:
            return None
        lignes.append(" ".join([argv[3], *argv[5:]]))
    return lignes


def signature_vmem(boot_mib, demande_mib, degonfle):
    """La signature qu'attend un plan virtio-mem : « setmem » à la RAM de
    démarrage si le ballon est gonflé, puis la taille demandée, en direct
    puis dans la définition — deux appels, réunis libvirt refuse."""
    lignes = [f"setmem {boot_mib}M --live --config"] if degonfle else []
    return lignes + [
        f"update-memory-device --requested-size {demande_mib}M {portee}"
        for portee in ("--live", "--config")
    ]


def signature_ballon(cible_mib):
    """La signature qu'attend un plan par le ballon seul."""
    return [f"setmem {cible_mib}M --live --config"]


def aplatir_xml(xml, boot_mib, ram_mib):
    """Le XML de domaine `xml` sans rien de la mémoire à chaud : ni
    <maxMemory>, ni <numa> sous <cpu>, ni aucun périphérique <memory> ;
    <memory> vaut `boot_mib` et <currentMemory> `ram_mib`, en KiB. C'est la
    définition que deploy_qemu.py pose sans --hotplug-memory. Les autres
    éléments et attributs, mode du CPU, ballon et UUID compris, restent ;
    chaque préfixe d'espace de noms garde son nom (inscrit au registre
    global d'ElementTree), mais sa déclaration xmlns remonte sur <domain>.
    Lève ET.ParseError sur un XML illisible."""
    for _evenement, (prefixe, uri) in ET.iterparse(
        io.StringIO(xml), events=("start-ns",)
    ):
        # ElementTree refuse d'inscrire un préfixe de sa forme « ns0 ».
        if prefixe:
            with contextlib.suppress(ValueError):
                ET.register_namespace(prefixe, uri)
    racine = ET.fromstring(xml)
    for element in racine.findall("maxMemory"):
        racine.remove(element)
    for cpu in racine.findall("cpu"):
        for numa in cpu.findall("numa"):
            cpu.remove(numa)
    for peripheriques in racine.findall("devices"):
        for memoire in peripheriques.findall("memory"):
            peripheriques.remove(memoire)
    for balise, mib in (("memory", boot_mib), ("currentMemory", ram_mib)):
        element = racine.find(balise)
        if element is None:
            element = ET.SubElement(racine, balise)
        element.set("unit", "KiB")
        element.text = str(mib * 1024)
    return ET.tostring(racine, encoding="unicode")


def plan_plat_attendu(boot_mib, hotplug_mib, vcpus):
    """Les arguments des trois appels virt-xml qui posent virtio-mem sur une
    VM plate, après le « virt-xml --connect URI <domaine> --define »
    commun : la cellule NUMA 0 à la RAM de démarrage, <maxMemory> à
    `hotplug_mib` sur un emplacement, puis le périphérique de l'écart, rien
    de demandé. Un périphérique plus grand que <memory> sans cellule est
    refusé par libvirt : l'ordre est imposé."""
    return [
        [
            "--edit",
            "--cpu",
            f"numa.cell0.id=0,numa.cell0.cpus=0-{vcpus - 1}"
            f",numa.cell0.memory={boot_mib},numa.cell0.unit=MiB",
        ],
        ["--edit", "--memory", f"maxMemory={hotplug_mib},maxMemory.slots=1"],
        [
            "--add-device",
            "--memdev",
            f"{hw.VIRTIO_MEM_MODEL},target.node=0"
            f",target.size={hotplug_mib - boot_mib}"
            f",target.block={hw.VIRTIO_MEM_BLOCK_KIB},target.requested=0",
        ],
    ]


def args_virt_xml(plan, nom):
    """Les arguments de chaque entrée de `plan` (hw_plan) après le
    « virt-xml --connect URI <nom> --define » commun. None quand une entrée
    n'est pas une commande de cette forme : une entrée « skip », une autre
    commande, un autre domaine."""
    prefixe = ["virt-xml", "--connect", URI, nom, "--define"]
    args = []
    for entree in plan or ():
        cmd = entree.get("cmd") or []
        if cmd[: len(prefixe)] != prefixe:
            return None
        args.append(cmd[len(prefixe) :])
    return args


def repondeur(vues, cle, reponse, borne=INVITES_MAX):
    """Un input() de remplacement : chaque invite reçue s'ajoute à `vues` ;
    celle qui contient `cle` reçoit `reponse`, toute autre "" — la valeur
    actuelle gardée, comme une touche Entrée. Au-delà de `borne` invites,
    lève Echec en les nommant : une question qui se repose sur "" fait
    tomber l'étape au lieu de la bloquer."""

    def lire(invite=""):
        if len(vues) >= borne:
            raise Echec(f"plus de {borne} invites : {[v.strip() for v in vues]}")
        vues.append(invite)
        return reponse if cle in invite else ""

    return lire


def suivre(
    lire,
    cible,
    dormir=time.sleep,
    pas=hw.BALLOON_POLL_S,
    immobile_max=hw.BALLOON_STALL_S,
):
    """Suit `lire()` (Mio, ou None si illisible) jusqu'à `cible` (Mio).

    Mêmes bornes que l'écran du menu, hw.balloon_wait_state : la cible à
    BALLOON_TOLERANCE_MIB près, une valeur qui ne bouge plus depuis
    BALLOON_STALL_S secondes, BALLOON_WAIT_MAX_S au plus. `immobile_max`
    allonge la deuxième : une valeur immobile ne compte qu'à partir de
    lui, et jamais avant BALLOON_STALL_S. Le temps se compte en relevés de
    `pas` secondes. Rend (état, dernière valeur), l'état valant aussi
    « unreadable »."""
    derniere, immobile, ecoule = None, 0, 0
    while True:
        lu = lire()
        if lu is None:
            return "unreadable", derniere
        immobile = 0 if lu != derniere else immobile
        derniere = lu
        compte = immobile if immobile >= immobile_max else 0
        etat = hw.balloon_wait_state(cible, lu, compte, ecoule)
        if etat != "moving":
            return etat, lu
        dormir(pas)
        immobile += pas
        ecoule += pas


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
# La course : ce qui touche à l'hôte.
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


def env_systeme():
    """L'environnement des commandes du plan : LC_ALL=C, et le PATH sans
    le venv. virt-xml est un script Python du système : amorcé sur
    l'interpréteur du venv, il échoue sur des modules qu'il n'y trouve
    pas."""
    return dict(os.environ, LC_ALL="C", PATH=system_path())


class Course:
    """Le rapport et le journal d'une course, et ce qu'elle lance.

    Le rapport suit la forme du défaire partagé (descente.py) : « outil »
    filtre les rapports, « pid » empêche de défaire sous une course vivante,
    « etages » nomme la VM encore en vie avec son UUID.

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
        self.dom = nom_vm(horodatage)
        self.lus = []
        self.sonde = None
        self.virsh_prefixe = []
        self.reserve = 0
        self.rapport = {
            "outil": OUTIL,
            "dry_run": args.dry_run,
            "pid": os.getpid(),
            "horodatage": horodatage,
            "etages": [],
            "etapes": [],
        }

    # -- rapport ----------------------------------------------------------

    def ecrire(self):
        with open(self.chemin, "w", encoding="utf-8") as fh:
            json.dump(self.rapport, fh, indent=2)

    def inscrire(self, nom, alias=""):
        """Inscrit le domaine `nom` avec son UUID dès qu'il existe."""
        etage = {
            "niveau": 1,
            "nom": nom,
            "uuid": Descente.uuid_libvirt(nom),
            "alias": alias,
            "cree": True,
        }
        self.rapport["etages"].append(etage)
        self.ecrire()
        return etage

    def dire(self, message):
        dire(message, self.journal)

    # -- commandes --------------------------------------------------------

    def lancer(self, argv, entree=None, delai=DELAI_VIRSH, env=None, noter=True):
        """(code, sortie et erreurs mêlées) de `argv`, inscrits pour le
        prochain contrôle — ou gardés comme dernière sonde sans `noter`.
        Un délai dépassé ou une commande absente rend le code 124 ou 127,
        jamais une exception."""
        try:
            fini = subprocess.run(
                argv,
                input=entree,
                capture_output=True,
                text=True,
                timeout=delai,
                env=env,
            )
            sortie = (fini.stdout or "") + (fini.stderr or "")
            code = fini.returncode
        except FileNotFoundError as souci:
            code, sortie = 127, str(souci)
        except subprocess.TimeoutExpired:
            code, sortie = 124, f"délai de {delai} s dépassé"
        trace = (shlex.join(argv), code, sortie)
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

    def virsh(self, *args, delai=DELAI_VIRSH, noter=True):
        """virsh sur URI, en LC_ALL=C : ses messages se lisent en anglais
        quelle que soit la langue de l'opérateur."""
        argv = [*self.virsh_prefixe, "virsh", "--connect", URI, *args]
        return self.lancer(
            argv, delai=delai, env=dict(os.environ, LC_ALL="C"), noter=noter
        )

    def executer(self, argv):
        """Une commande d'un plan de qemu_hardware (virsh, virt-xml), avec
        le préfixe de virsh et le PATH du système. Rend son code."""
        code, _ = self.lancer([*self.virsh_prefixe, *argv], env=env_systeme())
        return code

    def executer_tout(self, cmds):
        """Les commandes d'un plan dans l'ordre ; la première qui échoue
        arrête la suite, qui supposait son effet. Vrai si toutes rendent 0."""
        for argv in cmds:
            if self.executer(argv) != 0:
                return False
        return bool(cmds)

    def invite(self, commande, delai=60, noter=True):
        return self.lancer(ssh_base(self.dom) + [commande], delai=delai, noter=noter)

    def controle(self, nom, ok, preuve=""):
        self.noter_sonde()
        lignes = [f"── contrôle {nom} : {'réussi' if ok else 'ÉCHEC'}"]
        if preuve:
            lignes.append(f"   {preuve}")
        for commande, code, sortie in self.lus:
            lignes.append(f"   $ {commande}  → {code}")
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

    def xml(self, inactive=False, noter=True):
        """Le XML de la VM, vivant ou sa définition ; "" sans réponse."""
        args = ["dumpxml", self.dom] + (["--inactive"] if inactive else [])
        code, xml = self.virsh(*args, noter=noter)
        return xml if code == 0 else ""

    def etat(self, inactive=False, noter=True):
        """hw_state() de la vue vivante, ou de la définition."""
        return hw.hw_state(self.xml(inactive, noter=noter))

    def etat_vivant(self):
        """L'état que le menu passe à live_memory_plan."""
        return hw.live_memory_state(self.etat(), self.etat(inactive=True))

    def releve(self, noter=True):
        """parse_dommemstat() de la VM, {} sans réponse."""
        code, sortie = self.virsh("dommemstat", self.dom, noter=noter)
        return hw.parse_dommemstat(sortie if code == 0 else "")

    def releve_frais(self, etat):
        """Un relevé qui ne précède pas le dernier changement : relu à la
        période de collecte, RELECTURES_STATS fois au plus, comme le menu
        le relit une fois."""
        stats = self.releve()
        for _ in range(RELECTURES_STATS):
            if not en_retard(stats, etat):
                break
            time.sleep(ATTENTE_STATS)
            stats = self.releve()
        return stats

    def memoire_invite(self, noter=True):
        """lire_memoire_invite() de l'invité, sur ssh."""
        code, sortie = self.invite(CMD_MEMOIRE_INVITE, noter=noter)
        return lire_memoire_invite(sortie if code == 0 else "")

    def memtotal(self, noter=True):
        return self.memoire_invite(noter=noter)["memtotal_mib"]

    def hote_disponible(self):
        """MemAvailable de l'hôte, en Mio ; 0 si illisible."""
        try:
            with open("/proc/meminfo", encoding="utf-8") as fh:
                return hw.meminfo_available_mib(fh.read())
        except OSError:
            return 0

    def etat_domaine(self, noter=True):
        code, sortie = self.virsh("domstate", self.dom, noter=noter)
        return sortie.strip() if code == 0 else ""

    def boot_id(self):
        """L'identifiant du démarrage en cours de l'invité, "" sans
        réponse."""
        code, sortie = self.invite(CMD_BOOT_ID, delai=30, noter=False)
        return lire_boot_id(sortie) if code == 0 else ""


# ---------------------------------------------------------------------------
# Les gestes partagés par plusieurs étapes.
# ---------------------------------------------------------------------------


def armer_stats(course, prefixe):
    """Arme la période de collecte du ballon, puis exige les compteurs de
    l'invité. « --live » seulement : à refaire après chaque démarrage et
    chaque redémarrage. Rend le relevé."""
    code, _ = course.lancer(
        [*course.virsh_prefixe, *hw.period_cmd(course.dom)],
        env=dict(os.environ, LC_ALL="C"),
    )
    course.controle(f"{prefixe}-period", code == 0, "période de 5 s")
    time.sleep(ATTENTE_STATS)
    stats = course.releve()
    course.controle(
        f"{prefixe}-reports",
        hw.guest_reports(stats, time.time()),
        f"usable {stats.get('usable', '—')} KiB,"
        f" last_update {stats.get('last_update', '—')}",
    )
    return stats


def attendre_memtotal(course, ram_mib):
    """MemTotal de l'invité dès qu'il vaut `ram_mib` moins la réserve : la
    mémoire branchée se met en ligne bloc par bloc, après <current>."""
    lu = {"v": 0}

    def sonde():
        lu["v"] = course.memtotal(noter=False)
        return memtotal_conforme(lu["v"], ram_mib, course.reserve)

    ok = attendre_que(sonde, DELAI_MEMTOTAL, pas=2)
    return bool(ok), lu["v"]


def suivre_courant(course, cible):
    """Suit le <current> du virtio-mem, lu dans le XML vivant, avec la
    borne d'immobilité du pilote invité, IMMOBILE_VMEM_S."""

    def lire():
        return (course.etat(noter=False).get("vmem") or {}).get("current_mib")

    return suivre(lire, cible, immobile_max=IMMOBILE_VMEM_S)


def suivre_ballon(course, cible):
    """Suit « actual » du ballon, lu par dommemstat."""

    def lire():
        stats = course.releve(noter=False)
        return stats["actual"] // 1024 if "actual" in stats else None

    return suivre(lire, cible)


def brancher(course, cible, prefixe):
    """Amène la RAM de la VM allumée à `cible` Mio par virtio-mem, comme le
    menu : l'état et le plan de qemu_hardware, la signature attendue, les
    commandes, <current> suivi jusqu'à la taille demandée, la définition
    qui la garde, MemTotal de l'invité. Rend la preuve."""
    etat = course.etat_vivant()
    stats = course.releve_frais(etat)
    boot = etat.get("max_mem_mib") or 0
    actual = (stats.get("actual") or 0) // 1024
    plan = hw.live_memory_plan(
        etat, stats, cible, course.hote_disponible(), time.time()
    )
    demande = plan.get("target_mib") or 0
    attendu = signature_vmem(boot, demande, degonfle_d_abord(actual, boot))
    vu = signature(plan["cmds"], course.dom)
    course.controle(
        f"{prefixe}-plan",
        plan["ok"] and plan["follow"] == "vmem" and vu == attendu,
        f"{plan['what'] or plan['reason']} ; {vu}",
    )
    course.controle(f"{prefixe}-run", course.executer_tout(plan["cmds"]), plan["what"])
    etat_suivi, dernier = suivre_courant(course, demande)
    course.controle(
        f"{prefixe}-current",
        etat_suivi == "done",
        f"<current> {dernier} Mio pour {demande} Mio demandés ({etat_suivi})",
    )
    vivant = course.etat().get("vmem") or {}
    defini = course.etat(inactive=True).get("vmem") or {}
    course.controle(
        f"{prefixe}-requested",
        vivant.get("requested_mib") == demande
        and defini.get("requested_mib") == demande,
        f"demandé : vivant {vivant.get('requested_mib')},"
        f" défini {defini.get('requested_mib')}",
    )
    ok, memtotal = attendre_memtotal(course, boot + demande)
    course.controle(
        f"{prefixe}-memtotal",
        ok,
        f"MemTotal {memtotal} Mio pour {boot + demande} Mio, réserve {course.reserve}",
    )
    return f"{plan['what']} ; MemTotal {memtotal} Mio"


def refus(course, cible, cle):
    """(vrai si le plan de `cible` Mio est refusé pour la raison `cle`,
    traduite comme le menu la traduit ; la raison lue)."""
    etat = course.etat_vivant()
    stats = course.releve_frais(etat)
    plan = hw.live_memory_plan(
        etat, stats, cible, course.hote_disponible(), time.time()
    )
    ok = not plan["ok"] and not plan["cmds"] and plan["reason"].startswith(t(cle))
    return ok, plan["reason"] or plan["what"]


def plan_formulaire(etat, hotplug):
    """Le plan du formulaire matériel sur la définition `etat` (hw_state),
    avec le seul champ « RAM à chaud » rempli : `hotplug` tel que le champ
    le reçoit (« 8G », « 0 »). Les autres champs restent vides, et
    build_want les retombe sur l'état actuel, comme le menu."""
    voulu = hw.build_want(
        etat, None, None, False, etat.get("autostart"), hotplug_ram=hotplug
    )
    return hw.hw_plan(etat, voulu, "")


def plan_memoire_seule(plan):
    """Vrai quand `plan` n'est pas vide et que chaque entrée est une
    commande virt-xml sur la mémoire : le virtio-mem (« --memdev ») ou
    maxMemory. Une entrée « skip », ou qui toucherait autre chose, rend
    faux : le formulaire ne change que ce qu'on lui demande."""
    if not plan:
        return False
    for entree in plan:
        cmd = entree.get("cmd") or []
        if not cmd or cmd[0] != "virt-xml" or "--define" not in cmd:
            return False
        if "--memdev" not in cmd and not any(a.startswith("maxMemory=") for a in cmd):
            return False
    return True


def appliquer_formulaire(course, hotplug, prefixe):
    """plan_formulaire sur la définition relue, VM éteinte, chaque entrée
    lancée. Rend l'état relu."""
    plan = plan_formulaire(course.etat(inactive=True), hotplug)
    quoi = [str(e.get("what") or e.get("skip") or "") for e in plan]
    course.controle(f"{prefixe}-plan", plan_memoire_seule(plan), f"{hotplug} : {quoi}")
    course.controle(
        f"{prefixe}-run",
        course.executer_tout([e["cmd"] for e in plan]),
        "; ".join(quoi),
    )
    return course.etat(inactive=True)


def invites_console(etat, reponse, dire=lambda _ligne: None):
    """Les invites matérielles de la console (_qemu_hw_prompts, celles du
    menu sans Textual) sur la VM d'état `etat`, sans hôte de rendu : la
    question « RAM à chaud (virtio-mem) » reçoit `reponse`, chaque autre
    "". Rend (voulu, invites reçues).

    La sortie captée tient la transcription d'un terminal : ce que le menu
    affiche, chaque invite suivie de la réponse donnée. Elle passe ligne à
    ligne à `dire`, même quand les invites lèvent."""
    from script.todo.todo import TODO

    vues = []
    lire = repondeur(vues, t("RAM hotplug (virtio-mem)"), reponse)

    def lire_en_echo(invite=""):
        rendu = lire(invite)
        print(f"{invite}{rendu}")
        return rendu

    sortie = io.StringIO()
    try:
        with (
            mock.patch("builtins.input", lire_en_echo),
            contextlib.redirect_stdout(sortie),
        ):
            voulu = TODO.__new__(TODO)._qemu_hw_prompts([etat], "", None)
    finally:
        for ligne in sortie.getvalue().splitlines():
            dire(f"      {ligne}")
    return voulu.get(etat.get("name"), {}), vues


def joindre(course, prefixe):
    """L'adresse de la VM (l'entrée ~/.ssh/config récrite), puis ssh."""
    joint = bool(adresse_de(course.dom, course.journal)) and attendre_ssh(
        course.dom, course.journal, DELAI_SSH
    )
    course.controle(f"{prefixe}-ssh", joint, course.dom)


# ---------------------------------------------------------------------------
# Les étapes. Chacune rend la preuve de son dernier contrôle, ou lève Echec.
# ---------------------------------------------------------------------------


def etape_deploy(course):
    """Étape 1 : la VM créée par deploy_qemu.py, joignable en ssh."""
    dom = course.dom
    if Descente.uuid_libvirt(dom):
        course.controle("deploy-name-free", False, f"{dom} existe déjà")
    argv = ["sudo"] + argv_deploiement(dom, cle_publique(), drapeaux_cache())
    course.dire("    $ " + shlex.join(argv))
    # Le nom au rapport AVANT la création : une création interrompue à
    # mi-chemin laisse un domaine que --detruire doit pouvoir nommer.
    etage = course.inscrire(dom, alias=dom)
    try:
        with open(course.journal, "a", encoding="utf-8") as fh:
            fini = subprocess.run(
                argv,
                stdout=fh,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                timeout=DELAI_CREATION,
            )
        ok = fini.returncode == 0
    except (OSError, subprocess.SubprocessError) as souci:
        course.dire(f"    ✗ déploiement interrompu : {souci}")
        ok = False
    # L'UUID se lit par « sudo -n » : une création plus longue que le
    # jeton de sudo le rendrait vide, domaine créé ou non.
    rafraichir_sudo(course.journal)
    etage["uuid"] = Descente.uuid_libvirt(dom)
    course.ecrire()
    course.controle("deploy-vm", ok and bool(etage["uuid"]), dom)
    joindre(course, "deploy")
    return f"{dom} ({etage['uuid']})"


def etape_xml(course):
    """Étape 2 : le XML vivant porte ce que deploy_qemu.py a demandé."""
    etat = course.etat()
    course.controle(
        "xml-max-memory",
        etat.get("max_memory_mib") == HOTPLUG_MIB
        and etat.get("max_memory_slots") == 1
        and etat.get("arch") == "x86_64",
        f"maxMemory {etat.get('max_memory_mib')} Mio,"
        f" {etat.get('max_memory_slots')} emplacement(s), {etat.get('arch')}",
    )
    course.controle(
        "xml-numa",
        etat.get("numa_cells") == 1
        and etat.get("numa_mib") == RAM_MAX_MIB
        and etat.get("max_mem_mib") == RAM_MAX_MIB,
        f"{etat.get('numa_cells')} cellule(s), {etat.get('numa_mib')} Mio",
    )
    vmem = etat.get("vmem") or {}
    course.controle(
        "xml-virtio-mem",
        vmem.get("size_mib") == VMEM_MIB
        and vmem.get("block_kib") == hw.VIRTIO_MEM_BLOCK_KIB
        and vmem.get("requested_mib") == 0
        and vmem.get("current_mib") == 0,
        f"virtio-mem {vmem}",
    )
    # <currentMemory> se lit dans la DÉFINITION : la vue vivante y reporte
    # le « actual » du ballon, qui converge vers la cible en quelques
    # dizaines de secondes après le démarrage et la dépasse en attendant.
    defini = course.etat(inactive=True)
    course.controle(
        "xml-balloon",
        etat.get("balloon") == hw.BALLOON_MODEL
        and defini.get("cur_mem_mib") == RAM_MIB,
        f"ballon {etat.get('balloon')!r}, currentMemory {defini.get('cur_mem_mib')}"
        f" Mio défini, {etat.get('cur_mem_mib')} Mio vivant",
    )
    return (
        f"maxMemory {HOTPLUG_MIB}, cellule {RAM_MAX_MIB}, virtio-mem"
        f" {VMEM_MIB} Mio, ballon {etat.get('balloon')}"
    )


def etape_invite(course):
    """Étape 3 : l'invité tient le périphérique et met la mémoire en
    ligne de lui-même."""
    lu = course.memoire_invite()
    course.controle(
        "guest-virtio-mem-bound",
        pilote_lie(lu["virtio_mem"]),
        f"{CHEMIN_VIRTIO_MEM} : {lu['virtio_mem'] or 'rien'}",
    )
    course.controle(
        "guest-auto-online",
        lu["auto_online"] in AUTO_ONLINE_UTILES,
        f"auto_online_blocks {lu['auto_online'] or '—'}",
    )
    course.controle(
        "guest-memtotal", lu["memtotal_mib"] > 0, f"{lu['memtotal_mib']} Mio"
    )
    return (
        f"pilote {' '.join(lu['virtio_mem'])}, {lu['auto_online']},"
        f" MemTotal {lu['memtotal_mib']} Mio"
    )


def etape_stats(course):
    """Étape 4 : les compteurs de l'invité, et la réserve de son noyau."""
    armer_stats(course, "stats")
    # Le ballon se gonfle jusqu'à <currentMemory> après le démarrage : la
    # réserve ne se mesure qu'une fois arrivé.
    etat_suivi, _ = suivre_ballon(course, RAM_MIB)
    stats = course.releve()
    etat = course.etat_vivant()
    vmem = etat.get("vmem") or {}
    total = hw.guest_ram_mib(
        (stats.get("actual") or 0) // 1024,
        etat.get("max_mem_mib"),
        vmem.get("current_mib"),
    )
    memtotal = course.memtotal()
    course.reserve = total - memtotal
    course.controle(
        "stats-baseline",
        abs(total - RAM_MIB) <= hw.BALLOON_TOLERANCE_MIB
        and memtotal > 0
        and 0 <= course.reserve <= RESERVE_MAX_MIB,
        f"RAM {total} Mio ({etat_suivi}), MemTotal {memtotal} Mio, réserve"
        f" {course.reserve} Mio",
    )
    return f"RAM {total} Mio, réserve du noyau {course.reserve} Mio"


def etape_plug(course):
    """Étape 5 : au-delà de la RAM de démarrage, par virtio-mem."""
    return brancher(course, PLUG_MIB, "plug")


def etape_partiel(course):
    """Étape 6 : une partie de la mémoire branchée repart."""
    return brancher(course, PARTIEL_MIB, "partial")


def etape_complet(course):
    """Étape 7 : tout repart ; <current> peut garder un bloc, que
    balloon_wait_state tolère et que live_memory_plan compte pour rien."""
    return brancher(course, RAM_MAX_MIB, "full")


def etape_ballon(course):
    """Étape 8 : sous la RAM de démarrage, le ballon seul."""
    etat = course.etat_vivant()
    stats = course.releve_frais(etat)
    plan = hw.live_memory_plan(
        etat, stats, BALLON_MIB, course.hote_disponible(), time.time()
    )
    vu = signature(plan["cmds"], course.dom)
    course.controle(
        "balloon-plan",
        plan["ok"]
        and plan["follow"] == "balloon"
        and vu == signature_ballon(BALLON_MIB),
        f"{plan['what'] or plan['reason']} ; {vu}",
    )
    course.controle("balloon-run", course.executer_tout(plan["cmds"]), plan["what"])
    etat_suivi, dernier = suivre_ballon(course, BALLON_MIB)
    course.controle(
        "balloon-actual",
        etat_suivi == "done",
        f"actual {dernier} Mio pour {BALLON_MIB} Mio ({etat_suivi})",
    )
    defini = course.etat(inactive=True)
    course.controle(
        "balloon-config",
        defini.get("cur_mem_mib") == BALLON_MIB,
        f"currentMemory défini {defini.get('cur_mem_mib')} Mio",
    )
    ok, memtotal = attendre_memtotal(course, BALLON_MIB)
    course.controle(
        "balloon-memtotal",
        ok,
        f"MemTotal {memtotal} Mio pour {BALLON_MIB} Mio",
    )
    return f"{plan['what']} ; MemTotal {memtotal} Mio"


def etape_refus(course):
    """Étape 9 : trois demandes que le plan refuse, chacune avec sa
    raison. La dernière suppose de la mémoire branchée : la course en
    branche, et l'étape suivante en part."""
    ok, raison = refus(course, TROP_HAUT_MIB, "above the virtio-mem ceiling of the VM")
    course.controle("refusal-ceiling", ok, f"{TROP_HAUT_MIB} Mio : {raison}")
    ok, raison = refus(
        course, TROP_BAS_MIB, "below the memory the guest uses, plus a margin"
    )
    course.controle("refusal-used", ok, f"{TROP_BAS_MIB} Mio : {raison}")
    brancher(course, PARTIEL_MIB, "refusal-plug")
    ok, raison = refus(
        course,
        BALLON_MIB,
        "below the boot RAM while virtio-mem memory is plugged",
    )
    course.controle("refusal-boot", ok, f"{BALLON_MIB} Mio : {raison}")
    return "trois refus, chacun sa raison"


def etape_reboot(course):
    """Étape 10 : un redémarrage de l'invité garde la taille demandée ;
    QEMU débranche tout à la réinitialisation, l'invité rebranche."""
    demande = PARTIEL_MIB - RAM_MAX_MIB
    avant = course.boot_id()
    code, _ = course.virsh("reboot", course.dom)
    course.controle("reboot-sent", code == 0 and bool(avant), avant)
    nouveau = attendre_que(
        lambda: course.boot_id() not in ("", avant), DELAI_SSH, pas=5
    )
    course.controle("reboot-new-boot", bool(nouveau), course.boot_id())
    armer_stats(course, "reboot")
    etat_suivi, dernier = suivre_courant(course, demande)
    vmem = course.etat().get("vmem") or {}
    course.controle(
        "reboot-requested",
        vmem.get("requested_mib") == demande and etat_suivi == "done",
        f"demandé {vmem.get('requested_mib')}, <current> {dernier} Mio",
    )
    ok, memtotal = attendre_memtotal(course, PARTIEL_MIB)
    course.controle(
        "reboot-memtotal",
        ok,
        f"MemTotal {memtotal} Mio pour {PARTIEL_MIB} Mio",
    )
    return f"{demande} Mio rebranchés, MemTotal {memtotal} Mio"


def arreter(course):
    """Arrête la VM : ACPI d'abord, « destroy » au bout de DELAI_ARRET.
    Rend comment elle s'est arrêtée."""
    course.virsh("shutdown", course.dom)
    if attendre_que(
        lambda: course.etat_domaine(noter=False) == "shut off",
        DELAI_ARRET,
        pas=2,
    ):
        return "arrêt ACPI"
    course.virsh("destroy", course.dom)
    attendre_que(lambda: course.etat_domaine(noter=False) == "shut off", 30, pas=1)
    return f"destroy après {DELAI_ARRET} s"


def etape_formulaire(course):
    """Étape 11 : le formulaire matériel, VM éteinte, puis la VM
    redémarrée qui branche ce que le formulaire a reposé."""
    comment = arreter(course)
    course.controle("form-shut-off", course.etat_domaine() == "shut off", comment)

    haut = hw.parse_ram(FORM_HAUSSE)
    etat = appliquer_formulaire(course, FORM_HAUSSE, "form-raise")
    vmem = etat.get("vmem") or {}
    # Le champ est la RAM la plus haute atteignable : RAM de démarrage plus
    # périphérique. La taille de celui-ci est donc l'écart.
    course.controle(
        "form-raise-xml",
        etat.get("max_memory_mib") == haut
        and vmem.get("size_mib") == haut - RAM_MAX_MIB,
        f"maxMemory {etat.get('max_memory_mib')}, virtio-mem"
        f" {vmem.get('size_mib')} Mio",
    )
    etat = appliquer_formulaire(course, FORM_RETRAIT, "form-remove")
    course.controle(
        "form-remove-xml",
        etat.get("vmem") is None
        and etat.get("max_memory_mib") == haut
        and etat.get("numa_cells") == 1
        and etat.get("numa_mib") == RAM_MAX_MIB,
        f"virtio-mem {etat.get('vmem')}, maxMemory"
        f" {etat.get('max_memory_mib')}, cellule {etat.get('numa_mib')} Mio",
    )
    retour = hw.parse_ram(FORM_RETOUR)
    etat = appliquer_formulaire(course, FORM_RETOUR, "form-readd")
    vmem = etat.get("vmem") or {}
    course.controle(
        "form-readd-xml",
        vmem.get("size_mib") == retour - RAM_MAX_MIB
        and vmem.get("requested_mib") == 0
        and vmem.get("block_kib") == hw.VIRTIO_MEM_BLOCK_KIB,
        f"virtio-mem {vmem}",
    )

    code, _ = course.virsh("start", course.dom)
    course.controle("form-start", code == 0 and course.etat_domaine() == "running", "")
    joindre(course, "form")
    armer_stats(course, "form-stats")
    preuve = brancher(course, retour, "form-plug")
    return f"{comment} ; formulaire 8 Go, retrait, 4 Go ; {preuve}"


def etape_plat(course):
    """Étape 12 : une VM sans rien de la mémoire à chaud reçoit virtio-mem
    par les invites de la console. La définition est aplatie VM éteinte,
    quel que soit l'état où « form » l'a laissée ; les invites doivent
    demander « RAM à chaud » à une VM qui n'a pas de périphérique, et le
    plan la convertir en trois appels virt-xml dont chaque définition
    intermédiaire passe chez libvirt. La VM redémarrée branche ensuite par
    le plan à chaud du menu, comme « plug »."""
    comment = arreter(course)
    course.controle("plat-shut-off", course.etat_domaine() == "shut off", comment)

    xml = course.xml(inactive=True)
    avant = hw.hw_state(xml)
    fichier = os.path.splitext(course.chemin)[0] + "-plat.xml"
    code = 1
    if xml:
        with open(fichier, "w", encoding="utf-8") as fh:
            fh.write(aplatir_xml(xml, RAM_MAX_MIB, RAM_MIB))
        code, _ = course.virsh("define", fichier)
    course.controle("plat-define", code == 0, fichier)
    etat = course.etat(inactive=True)
    course.controle(
        "plat-flat-xml",
        etat.get("numa_cells") == 0
        and etat.get("max_memory_mib") == 0
        and etat.get("vmem") is None
        and etat.get("other_memdevs") == 0
        and etat.get("max_mem_mib") == RAM_MAX_MIB
        and etat.get("cur_mem_mib") == RAM_MIB,
        f"{etat.get('numa_cells')} cellule(s), maxMemory"
        f" {etat.get('max_memory_mib')}, virtio-mem {etat.get('vmem')},"
        f" RAM {etat.get('cur_mem_mib')}/{etat.get('max_mem_mib')} Mio",
    )

    haut = hw.parse_ram(PLAT_HOTPLUG)
    voulu, vues = invites_console(etat, PLAT_HOTPLUG, course.dire)
    cle = t("RAM hotplug (virtio-mem)")
    posees = [v.strip() for v in vues if cle in v]
    course.controle(
        "plat-prompt",
        len(posees) == 1 and "[—]" in posees[0] and voulu.get("hotplug_ram") == haut,
        f"{posees} ; RAM à chaud voulue {voulu.get('hotplug_ram')} Mio ;"
        f" {len(vues)} invites",
    )
    plan = hw.hw_plan(etat, voulu, "")
    vu = args_virt_xml(plan, course.dom)
    course.controle(
        "plat-plan",
        vu == plan_plat_attendu(RAM_MAX_MIB, haut, VCPUS),
        f"{[str(e.get('what') or e.get('skip') or '') for e in plan]} ; {vu}",
    )
    course.controle(
        "plat-run",
        course.executer_tout([e["cmd"] for e in plan]),
        "; ".join(str(e.get("what") or "") for e in plan),
    )

    etat = course.etat(inactive=True)
    vmem = etat.get("vmem") or {}
    course.controle(
        "plat-converted-xml",
        etat.get("max_memory_mib") == haut
        and etat.get("max_memory_slots") == 1
        and etat.get("numa_cells") == 1
        and etat.get("numa_mib") == RAM_MAX_MIB
        and etat.get("max_mem_mib") == RAM_MAX_MIB
        and etat.get("total_mem_mib") == haut
        and vmem.get("size_mib") == haut - RAM_MAX_MIB
        and vmem.get("block_kib") == hw.VIRTIO_MEM_BLOCK_KIB
        and vmem.get("requested_mib") == 0,
        f"maxMemory {etat.get('max_memory_mib')} ({etat.get('max_memory_slots')}),"
        f" cellule {etat.get('numa_mib')} Mio, <memory>"
        f" {etat.get('total_mem_mib')} Mio, virtio-mem {vmem}",
    )
    # La cellule posée sous <currentMemory> ne doit pas le ramener à la RAM
    # de démarrage : la VM démarrerait sur une RAM que personne n'a saisie.
    course.controle(
        "plat-kept",
        etat.get("cur_mem_mib") == RAM_MIB
        and etat.get("cpu") == avant.get("cpu")
        and etat.get("vcpus") == VCPUS
        and etat.get("balloon") == hw.BALLOON_MODEL,
        f"currentMemory {etat.get('cur_mem_mib')} Mio, CPU {etat.get('cpu')!r}"
        f" (avant {avant.get('cpu')!r}), {etat.get('vcpus')} vCPU,"
        f" ballon {etat.get('balloon')!r}",
    )

    code, _ = course.virsh("start", course.dom)
    course.controle("plat-start", code == 0 and course.etat_domaine() == "running", "")
    joindre(course, "plat")
    lu = course.memoire_invite()
    course.controle(
        "plat-guest-bound",
        pilote_lie(lu["virtio_mem"]),
        f"{CHEMIN_VIRTIO_MEM} : {lu['virtio_mem'] or 'rien'}",
    )
    armer_stats(course, "plat-stats")
    etat_suivi, dernier = suivre_ballon(course, RAM_MIB)
    course.controle(
        "plat-balloon",
        etat_suivi == "done",
        f"actual {dernier} Mio pour {RAM_MIB} Mio ({etat_suivi})",
    )
    preuve = brancher(course, haut, "plat-plug")
    return f"{comment} ; aplatie, invite {PLAT_HOTPLUG}, trois appels ; {preuve}"


FONCTIONS = {
    "deploy": etape_deploy,
    "xml": etape_xml,
    "guest": etape_invite,
    "stats": etape_stats,
    "plug": etape_plug,
    "unplug-partial": etape_partiel,
    "unplug-full": etape_complet,
    "balloon": etape_ballon,
    "refusals": etape_refus,
    "reboot": etape_reboot,
    "form": etape_formulaire,
    "plat": etape_plat,
}


# ---------------------------------------------------------------------------
# Défaire : la fin de course et --detruire partagent ce code.
# ---------------------------------------------------------------------------


def defaire(rapport, ecrire, journal):
    """Détruit chaque domaine que `rapport` nomme, s'il porte encore son
    UUID, et retire son alias ssh. `ecrire()` récrit le rapport après
    chaque domaine défait. Rend la liste de ce qui reste debout."""
    debout = []
    for etage in list(rapport.get("etages") or []):
        if detruire_etage1(journal, etage["nom"], attendu=etage.get("uuid") or None):
            if etage.get("alias"):
                retirer_alias({"etages": [etage]}, journal, NOM_BASE)
            rapport["etages"].remove(etage)
            ecrire()
        else:
            debout.append(etage["nom"])
    return debout


def a_defaire(rapport):
    """Vrai quand `rapport` nomme un domaine encore debout."""
    return bool(rapport.get("etages"))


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
        dire(
            f"    domaine  {etage['nom']} ({etage.get('uuid') or '?'})",
            journal,
        )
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


def annoncer(course):
    """Le plan : la VM, ses tailles, chaque étape et ce dont elle dépend."""
    d = course.dire
    d(f"  VM : {course.dom}")
    d(
        f"  RAM {RAM_MIB} Mio, RAM de démarrage {RAM_MAX_MIB} Mio, virtio-mem"
        f" {VMEM_MIB} Mio (jusqu'à {HOTPLUG_MIB} Mio), {VCPUS} vCPU,"
        f" disque {DISQUE}"
    )
    d("  étapes :")
    for rang, etape in enumerate(ETAPES, 1):
        apres = ", ".join(DEPENDANCES[etape]) or "—"
        d(f"    {rang:>2}. {etape:<15} {DESCRIPTION[etape]}")
        d(f"        après : {apres}")


def montrer_commandes(course):
    """Les commandes de la course, telles qu'elles partiront (--dry-run).
    Les plans à chaud se calculent sur l'état lu : leur forme attendue est
    montrée, sans le préfixe « virsh --connect » ni le domaine."""
    d = course.dire
    d("  commandes :")
    # creer=False : un aperçu ne crée pas la clé propre aux tests longs.
    deploiement = ["sudo"] + argv_deploiement(
        course.dom, cle_publique(creer=False), drapeaux_cache()
    )
    d(f"    $ {shlex.join(deploiement)}")
    d(f"    $ {shlex.join(hw.period_cmd(course.dom))}")
    d(f"    invité : {CMD_MEMOIRE_INVITE}")
    boot = RAM_MAX_MIB
    for etape, lignes in (
        ("plug", signature_vmem(boot, PLUG_MIB - boot, True)),
        ("unplug-partial", signature_vmem(boot, PARTIEL_MIB - boot, False)),
        ("unplug-full", signature_vmem(boot, 0, False)),
        ("balloon", signature_ballon(BALLON_MIB)),
    ):
        for ligne in lignes:
            d(f"    {etape:<15} virsh {ligne}")
    d(f"    {'reboot':<15} virsh reboot {course.dom}")
    d(
        f"    {'form':<15} virsh shutdown, puis virt-xml --define :"
        f" RAM à chaud {FORM_HAUSSE}, {FORM_RETRAIT}, {FORM_RETOUR}"
    )
    haut = hw.parse_ram(PLAT_HOTPLUG)
    d(
        f"    {'plat':<15} virsh shutdown, virsh define du XML aplati, invite"
        f" RAM à chaud {PLAT_HOTPLUG}, puis virt-xml --define :"
    )
    for args in plan_plat_attendu(boot, haut, VCPUS):
        d(f"    {'plat':<15} virt-xml {shlex.join(args)}")
    d(f"    {'plat':<15} virsh start {course.dom}")
    for ligne in signature_vmem(boot, haut - boot, True):
        d(f"    {'plat':<15} virsh {ligne}")


def prerequis(course):
    """[raison] de refuser la course, [] quand l'hôte s'y prête."""
    raisons = []
    if os.uname().machine not in hw.VIRTIO_MEM_ARCHES:
        raisons.append("virtio-mem n'est proposé que sur un hôte x86_64")
    if not os.path.exists("/dev/kvm"):
        raisons.append("/dev/kvm absent")
    if not shutil.which("virt-xml", path=system_path()):
        raisons.append("virt-xml introuvable dans le PATH du système")
    try:
        fini = subprocess.run(
            ["virsh", "help", "update-memory-device"],
            capture_output=True,
            text=True,
        )
        connu = fini.returncode == 0
    except OSError:
        connu = False
    if not connu:
        raisons.append("virsh absent, ou sans update-memory-device")
    if not os.access(PYTHON_VENV, os.X_OK):
        raisons.append(f"{PYTHON_VENV} absent : deploy_qemu.py s'y lance")
    if not cle_publique():
        raisons.append("aucune clé ssh publique : l'invité serait injoignable")
    besoin = PLUG_MIB + hw.LIVE_MARGIN_MIB + MARGE_HOTE_MIB
    libre = course.hote_disponible()
    if libre < besoin:
        raisons.append(f"MemAvailable {libre} Mio < {besoin} Mio")
    autres = autre_descente()
    if autres:
        raisons.append(f"un autre test long tourne ({', '.join(map(str, autres))})")
    return raisons


def choisir_virsh(course):
    """Le préfixe de virsh : rien quand le compte joint URI (groupe
    libvirt), « sudo -n » sinon."""
    fini = subprocess.run(
        ["virsh", "--connect", URI, "uri"], capture_output=True, text=True
    )
    course.virsh_prefixe = [] if fini.returncode == 0 else ["sudo", "-n"]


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
            course.dire(f"       $ {commande}  → {code}")
        course.lus = []
        ligne["duree_s"] = round(time.time() - debut, 1)
        verdicts[etape] = ligne["verdict"]
        course.rapport["etapes"].append(ligne)
        course.ecrire()
        marque = {"PASSED": "✅", "SKIPPED": "⚪"}.get(ligne["verdict"], "❌")
        course.dire(f"  {marque} {etape} : {verdict_texte(ligne)}")
    return course.rapport["etapes"]


def nettoyer(course):
    """Le nettoyage de fin de course, verdict « cleanup » : la VM détruite
    (sauf --garder), puis relue pour n'en trouver aucun reste."""
    debut = time.time()
    course.dire("  ── cleanup")
    restes = []
    if not course.args.garder:
        # Le défaire lit libvirt par « sudo -n ». Les étapes, elles, passent
        # sans sudo quand le compte est du groupe libvirt : le jeton a pu
        # expirer, et « sudo -n » refusé laisserait la VM debout.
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
    marque = {"PASSED": "✅", "SKIPPED": "⚪"}.get(ligne["verdict"], "❌")
    course.dire(f"  {marque} cleanup : {verdict_texte(ligne)}")


def mener(argv):
    parseur = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parseur.add_argument("--dry-run", action="store_true")
    parseur.add_argument(
        "--garder",
        action="store_true",
        help="garder la VM après la course",
    )
    parseur.add_argument("--detruire", action="store_true")
    args = parseur.parse_args(argv)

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
    choisir_virsh(course)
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
