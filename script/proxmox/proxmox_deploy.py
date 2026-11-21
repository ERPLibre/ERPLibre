#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Déploiement de VM SUR un hôte Proxmox VE, piloté à distance par SSH.

Différence de nature avec `script/qemu/deploy_qemu.py` : là-bas, l'hyperviseur
est la machine qui exécute le script. Ici, il est AILLEURS — « on n'exécute pas
dessus ». Tout ce que ce module produit part donc sur l'hôte choisi, et rien
n'exige de privilège local.

Pourquoi SSH et `qm` plutôt que l'API REST : l'API demande un jeton ou un
ticket à créer et à renouveler, quand `qm` est la voie que tout administrateur
Proxmox connaît, et que le dépôt sait déjà gérer des accès SSH (~/.ssh/config,
ProxyJump, clés). Les commandes restent lisibles dans le journal, donc
rejouables à la main, ce qui rend chaque panne de ce module diagnosticable
depuis le journal.

Découpage voulu : TOUT ce qui construit une commande ou lit une sortie est une
fonction PURE, vérifiable sans hôte Proxmox. Seul `run()` parle au réseau.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import shlex

# Réglages par défaut d'une VM Proxmox. Chacun a sa raison :
#
# - virtio-scsi-single : le contrôleur que Proxmox recommande depuis PVE 7, et
#   le seul qui donne l'iothread par disque.
# - agent enabled=1 : sans l'agent invité, « qm guest cmd » ne rend aucune
#   adresse IP et le menu ne peut pas dire où joindre la VM.
# - serial0 socket + vga serial0 : c'est ce qui rend « qm terminal » utilisable.
#   Une console graphique seule obligerait à passer par l'interface web.
# - ostype l26 : Linux 2.6+, ce qui règle les horloges et les pilotes.
DEFAULT_BRIDGE = "vmbr0"
DEFAULT_STORAGE = ""  # vide = on choisit d'après « pvesm status »
IMAGE_DIR = "/var/lib/vz/template/iso"
VMID_MIN = 100

# Stockages qui savent héberger un disque de VM. « pvesm status » liste aussi
# des stockages de sauvegarde ou d'ISO, où un disque ne peut PAS aller : les
# proposer produirait un « qm set » refusé après le téléchargement de l'image.
DISK_CONTENT = ("images", "rootdir")


# Le transport ssh vit dans script/remote/ : il ne sait rien de Proxmox, et
# une seconde appliance en aurait fait une copie. Ces noms restent lisibles
# ici — une quarantaine d'appels et leurs tests les nomment ainsi, et un test
# qui REMPLACE `run` le fait sur ce module.
from script.remote.appliance_ssh import (  # noqa: E402,F401
    collapse_progress,
    run,
    ssh_argv,
    strip_ssh_noise,
    wrap_privilege,
)
from script.vm import verbs as vm_verbs  # noqa: E402
from script.vm.backend import pve_handle  # noqa: E402


def timed_out(code: int, out: str) -> bool:
    """`run` a-t-il rendu « délai dépassé » ? L'issue est alors INCONNUE.

    Le délai expiré, le client ssh est tué, pas la commande distante : sans
    terminal, elle continue sur l'hôte ou s'interrompt à mi-course. Ni
    succès ni échec ne se déduit de cette réponse. Le code 255 seul ne la
    distingue pas — ssh injoignable et les erreurs de « qm » ou de « pvesm »
    rendent 255 aussi — : c'est la sortie que `run` pose alors qui la
    marque.
    """
    return code == 255 and (out or "").strip() == "timeout"


# --------------------------------------------------------------------------- #
# Lecture des sorties de l'hôte — fonctions pures
# --------------------------------------------------------------------------- #
def parse_pveversion(text: str) -> str:
    """« pve-manager/9.2.11/f6997e69 (running kernel: …) » -> 9.2.11.

    Sert de PREUVE que l'hôte est bien un Proxmox : une adresse saisie à la
    main peut être n'importe quoi, et la première commande `qm` échouerait
    alors sur un message qui ne dit pas pourquoi.
    """
    m = re.search(r"pve-manager/(\d[\w.]*)", text or "")
    return m.group(1) if m else ""


# D'abord le fichier de systemd-resolved, qui porte les serveurs RÉELS :
# /etc/resolv.conf n'y renvoie qu'un stub sur 127.0.0.53, inutilisable pour un
# invité. On tente les deux, dans cet ordre.
RESOLV_CMD = "cat /run/systemd/resolve/resolv.conf 2>/dev/null || cat /etc/resolv.conf"


def parse_nameservers(text: str) -> list:
    """Résolveurs UTILISABLES PAR UN INVITÉ, tirés d'un resolv.conf.

    Les adresses de boucle sont écartées : « nameserver 127.0.0.53 » est le
    stub de systemd-resolved, qui n'existe que sur l'hôte. Une VM qui le
    reçoit n'a pas de DNS : le NAT passe, mais rien ne se résout, et
    « apt update » échoue sans dire pourquoi.
    """
    serveurs = []
    for ligne in (text or "").splitlines():
        parts = ligne.split()
        if len(parts) >= 2 and parts[0] == "nameserver":
            adresse = parts[1].strip()
            if adresse.startswith("127.") or adresse in ("::1", "localhost"):
                continue
            if adresse not in serveurs:
                serveurs.append(adresse)
    return serveurs


def parse_kernel(text: str) -> str:
    """Noyau ANNONCÉ par pveversion, ou ''.

    « pve-manager/9.2.11/abc (running kernel: 6.12.95+deb13-cloud-amd64) » ->
    « 6.12.95+deb13-cloud-amd64 ». Ce n'est pas un détail : tant que l'hôte
    tourne le noyau de la distribution, il n'a ni le module bridge ni la table
    NAT, donc pas de pont et pas de VM.
    """
    trouve = re.search(r"running kernel:\s*([^)\s]+)", text or "")
    return trouve.group(1) if trouve else ""


# Ce qu'il faut savoir AVANT d'écrire un pont NAT, en un aller-retour.
#
# Le noyau seul ne suffit pas à juger : « -pve » dans son nom est un indice,
# pas une preuve, et l'inverse non plus — c'est la table NAT elle-même qu'on
# interroge. « iptables -t nat -S » échoue avec « Table does not exist » quand
# aucun module netfilter n'est chargeable, et réussit sinon.
NAT_CHECK_CMD = (
    "uname -r; echo '---ERPLIBRE-NAT---'; "
    "iptables -t nat -S >/dev/null 2>&1 && echo NAT-OK || echo NAT-KO; "
    "echo '---ERPLIBRE-PVE-KERNEL---'; "
    "ls -1 /lib/modules 2>/dev/null | grep -- -pve | sort -V | tail -1"
)


def parse_nat_check(text: str) -> dict:
    """{"kernel": …, "nat": bool, "pve_kernel": …} depuis NAT_CHECK_CMD.

    `nat` à False sans `pve_kernel` veut dire que l'installation Proxmox n'est
    pas allée au bout ; avec, qu'elle attend un redémarrage."""
    brut = strip_ssh_noise(text or "")
    parts = brut.split("---ERPLIBRE-NAT---")
    kernel = parts[0].strip().splitlines()
    reste = parts[1] if len(parts) > 1 else ""
    suite = reste.split("---ERPLIBRE-PVE-KERNEL---")
    pve_kernel = suite[1].strip().splitlines() if len(suite) > 1 else []
    return {
        "kernel": kernel[-1].strip() if kernel else "",
        "nat": "NAT-OK" in (suite[0] if suite else ""),
        "pve_kernel": pve_kernel[-1].strip() if pve_kernel else "",
    }


def parse_qm_list(text: str) -> list:
    """Sortie de « qm list » -> [{vmid, name, status, mem, disk}].

    L'en-tête et les lignes vides sont écartés. Les colonnes sont séparées par
    des espaces, mais un NOM peut en contenir : on découpe donc par la
    GAUCHE (vmid) et par la DROITE (status, mem, bootdisk, pid), et ce qui
    reste au milieu est le nom.
    """
    out = []
    for ligne in (text or "").splitlines():
        parts = ligne.split()
        if len(parts) < 6 or not parts[0].isdigit():
            continue
        vmid = parts[0]
        pid = parts[-1]
        bootdisk = parts[-2]
        mem = parts[-3]
        status = parts[-4]
        nom = " ".join(parts[1:-4])
        out.append(
            {
                "vmid": int(vmid),
                "name": nom,
                "status": status,
                "mem": mem,
                "disk": bootdisk,
                "pid": pid,
            }
        )
    return out


# De quoi savoir POURQUOI il n'y a aucun stockage, en un aller-retour.
#
# « pvesm » ne parle qu'à travers /etc/pve, un système de fichiers monté par
# pmxcfs. pmxcfs à terre, la commande répond « Connection refused » et la liste
# est vide — l'écran conclut « il manque le stockage » alors que le défaut est
# trois étages plus bas.
CLUSTER_CHECK_CMD = (
    "systemctl is-active pve-cluster 2>/dev/null || true; "
    "echo '---ERPLIBRE-PVE-FS---'; "
    # « .version » et non « storage.cfg » : ce dernier N'EXISTE PAS sur une
    # installation neuve — Proxmox se contente alors de ses stockages par
    # défaut, et « local » répond parfaitement. Le tester revenait à déclarer
    # /etc/pve absent sur un hôte sain. « .version » est un fichier virtuel de
    # pmxcfs : il est là si et seulement si le montage est là.
    "test -e /etc/pve/.version && echo MONTE || echo ABSENT; "
    "echo '---ERPLIBRE-HOSTNAME-IP---'; "
    "hostname --ip-address 2>/dev/null || true"
)


def _usable_address(adresse: str) -> bool:
    """Cette adresse permet-elle à pmxcfs de s'identifier ?

    Ni bouclage, ni LIEN-LOCAL. Le lien-local est le piège : mesuré,
    « hostname --ip-address » peut ne rendre QUE des fe80::, et une adresse
    APIPA en 169.254 passait le seul test « ne commence pas par 127. ». Dans
    les deux cas pmxcfs n'a rien d'utilisable, mais le diagnostic concluait
    « le nom résout vers une adresse routable » — et renvoyait vers
    journalctl au lieu de /etc/hosts, sur un hôte qu'on ne peut inspecter que
    par ssh."""
    try:
        adr = ipaddress.ip_address(adresse)
    except ValueError:
        return False
    return not (adr.is_loopback or adr.is_link_local)


def parse_cluster_check(text: str) -> dict:
    """{"actif", "monte", "adresses", "routables", "lu"} depuis
    CLUSTER_CHECK_CMD.

    `routables` vide est la cause la plus fréquente : pmxcfs parcourt les
    adresses du nom d'hôte jusqu'à en trouver une qui ne soit pas de
    bouclage, et l'entrée « 127.0.1.1 <nom> » de l'image cloud le mène dans
    le mur.

    `lu` dit si la sonde a RÉPONDU — les deux sentinelles sont là. Sans lui,
    un dépassement de délai rendrait « monte: False, adresses: [] », et
    l'appelant affirmerait « le nom d'hôte ne résout que vers ? » sans que
    rien ne l'établisse : une cause non constatée, qui enverrait réécrire
    /etc/hosts sur une machine peut-être saine."""
    brut = strip_ssh_noise(text or "")
    tete, sep1, reste = brut.partition("---ERPLIBRE-PVE-FS---")
    milieu, sep2, queue = reste.partition("---ERPLIBRE-HOSTNAME-IP---")
    # Filtré sur ce qu'EST une adresse, pas sur sa ponctuation. run() colle
    # stderr après stdout, donc tout ce que sudo écrit atterrit dans cette
    # queue — et « sudo: unable to resolve host <nom>: … » se produit
    # précisément dans la panne qu'on diagnostique. Un filtre sur la
    # ponctuation prendrait les mots de ce message pour des adresses résolues.
    adresses = []
    for jeton in queue.split():
        try:
            ipaddress.ip_address(jeton)
        except ValueError:
            continue
        adresses.append(jeton)
    return {
        "lu": bool(sep1 and sep2),
        "actif": "active" in tete and "inactive" not in tete,
        "monte": "MONTE" in milieu,
        "adresses": adresses,
        "routables": [a for a in adresses if _usable_address(a)],
    }


# Marqueur de NOTRE ligne dans /etc/hosts. Il rend la réécriture exactement
# idempotente : on retire ce qui porte la marque, puis on ajoute. Sans lui, la
# garde s'indexerait sur l'ADRESSE — et en DHCP une adresse qui change
# ajouterait une ligne de plus à chaque passage sans retirer la précédente.
HOSTS_MARK = "erplibre-hosts"

# Services relancés par la réparation. pve-firewall n'y est PAS : sa
# configuration vit dans /var/lib/pve-cluster/config.db, invisible tant que
# /etc/pve n'est pas monté — c'est-à-dire exactement l'état qu'on répare. Le
# démarrer appliquerait des règles illisibles sur la seule voie d'accès à la
# machine.
#
# rrdcached d'abord : pve-cluster le requiert, et une limite de démarrage
# atteinte sur lui fait échouer pve-cluster sur « dependency » sans que
# reset-failed sur pve-cluster n'y change quoi que ce soit.
PVE_UNITS = ("rrdcached", "pve-cluster", "pvestatd", "pvedaemon", "pveproxy")


def ssh_server_ip(text: str) -> str:
    """Adresse de l'hôte telle que NOTRE ssh l'atteint, depuis $SSH_CONNECTION.

    « client_ip client_port SERVER_ip server_port » : le troisième champ. C'est
    la seule adresse dont on SAIT qu'elle mène à la machine, rebond compris.

    Les candidats habituels se trompent ici. Sur une Proxmox imbriquée,
    « hostname -I » rend PLUSIEURS adresses, et l'une d'elles est le pont
    interne que notre propre code vient de créer. La poser dans /etc/hosts
    ferait s'identifier le nœud par une adresse que personne ne joint.
    """
    champs = strip_ssh_noise(text or "").split()
    return champs[2] if len(champs) >= 4 and _usable_address(champs[2]) else ""


# Deux sources pour les noms, dans cet ordre. La seconde est indispensable au
# REJEU : au second passage il n'y a plus de ligne 127.0.1.1 — la première
# l'a retirée — et sans elle un vrai FQDN serait remplacé par
# « <court>.local ». Avec elle, la commande reste idempotente sur ce qu'elle a
# elle-même préservé.
_NOMS_DEPUIS_LOOPBACK = (
    r"sed -nE 's/^[[:space:]]*127\.0\.1\.1[[:space:]]+([^#]*).*$/\1/p'"
)
_NOMS_DEPUIS_MARQUE = (
    r"sed -nE 's/^[^[:space:]]+[[:space:]]+([^#]*)#[[:space:]]*"
    + HOSTS_MARK
    + r"[[:space:]]*$/\1/p'"
)
# Normalise les séparateurs. L'installeur Debian écrit /etc/hosts avec des
# TABULATIONS : un test du nom court qui cherche des ESPACES ajouterait le nom
# court une fois de plus à chaque rejeu.
_ROGNE = r"sed -E 's/[[:space:]]+/ /g; s/^ //; s/ $//'"


def hosts_repair_cmd(ip: str) -> str:
    """UNE écriture ATOMIQUE de /etc/hosts, ou "" sans adresse utilisable.

    « sed -i » puis « printf >> » feraient DEUX écritures, sans set -e et sans
    retour en arrière, et trois états de /etc les séparent — en lecture
    seule, fichier rendu immuable par chattr, quota atteint :

    * sed refusé, ajout réussi -> la ligne 127.0.1.1 survit et reste PREMIÈRE,
      donc gagnante, et notre ligne s'ajoute UNE FOIS PAR TENTATIVE : le
      marqueur ne retire rien quand c'est le sed qui porte la suppression.
    * sed réussi, ajout refusé -> l'hôte n'a PLUS d'entrée pour son nom. Sur
      une machine qu'on ne joint que par ssh, chaque sudo attend ensuite le
      résolveur puis répond « unable to resolve host ».

    Donc : on construit le fichier ENTIER dans un temporaire du même
    répertoire, on vérifie ce qu'il contient, et on ne le recopie qu'ensuite.
    « cat > » et non « mv » : le renommage remplace l'inode et perdrait mode,
    propriétaire et contexte SELinux de /etc/hosts.

    Bénéfice supplémentaire : « sed » sans -i ajoute le saut de ligne final
    manquant. Sans lui, un /etc/hosts non terminé par \\n — cloud-init
    « write_files » n'en met pas — verrait notre ligne se coller à la
    précédente, et le nom du nœud partirait sur l'adresse d'une AUTRE machine.

    POSIX seulement (dash), et aucun « sudo » dedans : c'est wrap_privilege
    qui porte le privilège, et sur un hôte root@ il n'enrobe rien.
    """
    if not _usable_address(ip):
        return ""
    tmp = "/etc/hosts.erplibre.$$"
    return (
        "short=$(hostname -s); "
        f"noms=$({_NOMS_DEPUIS_LOOPBACK} /etc/hosts | head -1 | {_ROGNE}); "
        f'[ -n "$noms" ] || noms=$({_NOMS_DEPUIS_MARQUE} /etc/hosts'
        f" | head -1 | {_ROGNE}); "
        '[ -n "$noms" ] || noms="$short.local $short"; '
        # Le nom court DOIT y être : c'est lui que pmxcfs résout. Le test se
        # fait sur des séparateurs NORMALISÉS — l'installeur Debian écrit des
        # tabulations, et « case " $noms " in *" $short "* » ne les voyait pas,
        # d'où un « srv srv » au rejeu.
        'case " $noms " in *" $short "*) ;; *) noms="$noms $short";; esac; '
        # Le fichier complet d'abord, dans le MÊME répertoire : un temporaire
        # ailleurs ne se recopierait pas forcément (montages séparés).
        "{ "
        # awk et non sed : « print » émet un saut de ligne par
        # enregistrement, donc un /etc/hosts non terminé par \n est
        # NORMALISÉ. sed, lui, préserve l'absence — vérifié — et notre ligne
        # se collait alors à la précédente : le nom du nœud partait sur
        # l'adresse d'une autre machine. mawk 1.3.4, celui de Debian, fait
        # bien ce qu'on attend.
        r"awk '!/^[ \t]*127\.0\.1\.1[ \t]/"
        f" && !/#[ \\t]*{HOSTS_MARK}[ \\t]*$/' /etc/hosts"
        f" && printf '%s\\t%s\\t# {HOSTS_MARK}\\n' {shlex.quote(ip)} \"$noms\""
        f" ; }} > {tmp} || {{ rm -f {tmp}; echo HOSTS-KO; exit 0; }}; "
        # On vérifie le TEMPORAIRE avant de toucher à l'original : notre ligne
        # présente une seule fois, et plus aucune 127.0.1.1.
        f"vu=$(sed -nE 's/^([^#[:space:]]+)[[:space:]].*#[[:space:]]*"
        f"{HOSTS_MARK}[[:space:]]*$/\\1/p' {tmp}); "
        f'if [ "$vu" != {shlex.quote(ip)} ] '
        rf"|| grep -qE '^[[:space:]]*127\.0\.1\.1[[:space:]]' {tmp}; then "
        f"rm -f {tmp}; echo HOSTS-KO; exit 0; fi; "
        # La seule écriture destructive, et elle est la dernière.
        f"cat {tmp} > /etc/hosts || {{ rm -f {tmp}; echo HOSTS-KO; exit 0; }}; "
        f"rm -f {tmp}; echo HOSTS-OK"
    )


def cloud_hosts_freeze_cmd() -> str:
    """Empêche cloud-init de réécrire /etc/hosts au prochain démarrage.

    Gardé sur le CONTENU et non sur l'existence : « printf … > » TRONQUE avant
    d'écrire, donc une coupure laisse zéro octet et une garde à l'existence
    annonce « déjà gelé » pour toujours. Une redirection est de toute façon
    idempotente : il n'y a rien d'autre à protéger.
    """
    fichier = "/etc/cloud/cloud.cfg.d/99-erplibre-hosts.cfg"
    return (
        "[ -d /etc/cloud ] || { echo FREEZE-SANS-OBJET; exit 0; }; "
        f"grep -qE '^[[:space:]]*manage_etc_hosts:[[:space:]]*false' {fichier}"
        " 2>/dev/null && { echo FREEZE-DEJA; exit 0; }; "
        "mkdir -p /etc/cloud/cloud.cfg.d; "
        "printf '%s\\n' "
        "'# Posé par ERPLibre : pmxcfs exige une adresse routable.' "
        "'manage_etc_hosts: false' "
        f"> {fichier} && echo FREEZE-OK || echo FREEZE-KO"
    )


def pve_unit_cmd(unite: str, remonte: bool = False) -> str:
    """Relance UNE unité, sans jamais être fatale.

    Par unité et non toutes ensemble : « systemctl start » BLOQUE jusqu'à
    TimeoutStartSec (90 s par défaut), et cinq unités groupées dépassent le
    délai de l'appel — on recevrait « timeout » sans savoir laquelle.

    « restart » quand pve-cluster est ACTIF mais /etc/pve absent : le montage
    FUSE est alors périmé (pmxcfs tué par l'OOM killer), et « start » sur une
    unité active est un no-op qui rend 0 — la réparation ne convergeait jamais
    et ne nommait rien.

    Le journal accompagne un échec : c'est la seule façon de dire la cause à
    quelqu'un dont le seul accès à l'hôte est cet outil.
    """
    u = shlex.quote(unite)
    # « active » ne prouve RIEN sur le lien à pmxcfs. Pour pve-cluster c'était
    # déjà admis : actif sans /etc/pve, le montage FUSE est périmé et « start »
    # est un no-op qui rend 0. Le même raisonnement vaut pour ses dépendants —
    # pvestatd, pvedaemon et pveproxy tournaient pendant toute la panne, en
    # échouant sur ipcc_send_rec. Les laisser en place après avoir remonté
    # /etc/pve donnait une GUI qui répond « communication failure » juste
    # après notre ✓. `remonte` dit que le montage était absent au diagnostic.
    if unite == "pve-cluster":
        actif = (
            "[ -e /etc/pve/.version ] "
            f'&& {{ echo "DEJA {unite}"; exit 0; }}; '
            f"systemctl restart {u}"
        )
    elif remonte:
        actif = f"systemctl restart {u}"
    else:
        actif = f'echo "DEJA {unite}"; exit 0'
    return (
        f"systemctl list-unit-files {u}.service >/dev/null 2>&1"
        f' || {{ echo "SKIP {unite}"; exit 0; }}; '
        f"etat=$(systemctl is-active {u} 2>/dev/null || true); "
        f'if [ "$etat" = active ]; then {actif}; else '
        f"systemctl reset-failed {u} 2>/dev/null || true; "
        f"systemctl start {u}; fi "
        f'|| {{ echo "KO {unite}"; '
        f"journalctl -u {u} -n 20 --no-pager -o cat 2>/dev/null; }}"
    )


def mount_wait_cmd(tours: int = 20, repos: int = 5) -> str:
    """Attend le montage de /etc/pve, puis le RECONFIRME.

    En une seule commande : une boucle côté Python rouvrirait une connexion
    par tour — deux poignées de main à travers un rebond, vingt fois — et si
    le chemin vient d'être perdu, tous les tours rendraient « timeout » et on
    accuserait pmxcfs de ce qui est une perte de contact.

    Reconfirmé après une pause, parce qu'une seule observation ne prouve rien :
    reset-failed vient d'effacer la limite de relance, donc un pmxcfs qui
    battait repart pour une salve entière. Le voir monter puis mourir se lit
    dans NRestarts, qu'on rend aussi.
    """
    return (
        f"i=0; while [ $i -lt {int(tours)} ]; do "
        "[ -e /etc/pve/.version ] && break; sleep 1; i=$((i+1)); done; "
        "if [ -e /etc/pve/.version ]; then "
        f"sleep {int(repos)}; "
        "if [ -e /etc/pve/.version ]; then echo MONTE; "
        "else echo BATTEMENT; fi; "
        "else echo ABSENT; fi; "
        "printf 'NRESTARTS %s\\n' "
        '"$(systemctl show -p NRestarts --value pve-cluster 2>/dev/null)"'
    )


def parse_mount_wait(text: str) -> dict:
    """{"verdict": MONTE|BATTEMENT|ABSENT|INCONNU, "relances": int|None}.

    INCONNU quand rien de lisible n'est revenu — délai dépassé, coupure. Ce
    n'est pas « absent » : conclure « /etc/pve n'est pas monté » d'une perte
    de contact envoie chercher dans journalctl une panne qui n'existe pas.
    """
    brut = strip_ssh_noise(text or "")
    verdict = "INCONNU"
    for mot in ("BATTEMENT", "MONTE", "ABSENT"):
        if mot in brut:
            verdict = mot
            break
    trouve = re.search(r"NRESTARTS\s+(\d+)", brut)
    return {
        "verdict": verdict,
        "relances": int(trouve.group(1)) if trouve else None,
    }


def parse_storages(text: str) -> list:
    """Sortie de « pvesm status --content images » -> [{name, type, avail}]."""
    out = []
    for ligne in (text or "").splitlines():
        parts = ligne.split()
        if len(parts) < 6 or parts[0] == "Name":
            continue
        try:
            avail = int(parts[5])
        except ValueError:
            continue
        out.append(
            {
                "name": parts[0],
                "type": parts[1],
                "actif": parts[2] == "active",
                "avail": avail * 1024,  # pvesm compte en Kio
            }
        )
    return out


# « 2: vmbr0: <BROADCAST,MULTICAST,UP> mtu 1500 … » — l'index, le nom, les
# drapeaux. Exiger cette forme, et pas « quelque chose avant deux-points » :
# n'importe quelle ligne de bruit devenait sinon un nom de pont.
_RE_LIEN = re.compile(r"^\s*\d+:\s*([A-Za-z0-9][A-Za-z0-9._@-]*):\s*<")


def parse_bridges(text: str) -> list:
    """Sortie de « ip -o link show type bridge » -> ['vmbr0', …].

    Rien d'autre ne passe : un avertissement de ssh a déjà été pris pour un
    pont, et son « (ED25519) » a fait échouer le « qm create » qui suivait sur
    une erreur de syntaxe shell incompréhensible.
    """
    ponts = []
    for ligne in (text or "").splitlines():
        trouve = _RE_LIEN.match(ligne)
        if trouve:
            ponts.append(trouve.group(1).split("@")[0])
    return ponts


def parse_guest_ips(text: str) -> list:
    """Adresses IPv4 rendues par « qm guest cmd <id> network-get-interfaces ».

    L'agent invité répond du JSON. Les adresses de bouclage sont écartées : la
    question posée est « où joindre cette VM », et 127.0.0.1 n'y répond pas.
    """
    try:
        data = json.loads(text or "")
    except (ValueError, TypeError):
        return []
    ips = []
    for iface in data if isinstance(data, list) else []:
        for addr in iface.get("ip-addresses") or []:
            ip = addr.get("ip-address") or ""
            if addr.get("ip-address-type") == "ipv4" and not ip.startswith("127."):
                ips.append(ip)
    return ips


def mac_from_config(text: str) -> str:
    """MAC de net0 dans « qm config <id> ».

    C'est le seul lien entre une VM Proxmox et son adresse IP quand l'agent
    invité n'est pas là : l'image cloud Debian ne l'embarque PAS, et Proxmox ne
    distribue pas les baux lui-même — il ne peut donc pas répondre.
    """
    m = re.search(
        r"^net0:.*?([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})",
        text or "",
        re.M,
    )
    return m.group(1).lower() if m else ""


def ip_from_neigh(text: str, mac: str) -> str:
    """Adresse vue par le voisinage de l'hôte (« ip neigh »), pour cette MAC.

    Marche dès que la VM a émis un paquet — un bail DHCP suffit. C'est le
    repli quand l'agent invité manque, et il ne demande rien à l'invité.
    """
    if not mac:
        return ""
    cible = mac.lower()
    for ligne in (text or "").splitlines():
        if cible in ligne.lower():
            parts = ligne.split()
            if parts and re.match(r"^\d+\.\d+\.\d+\.\d+$", parts[0]):
                return parts[0]
    return ""


def next_vmid(existing, mini: int = VMID_MIN, reserves=()) -> int:
    """Premier VMID libre à partir de `mini`, `reserves` comprises.

    Proxmox refuse un VMID déjà pris, et le message (« CT/VM 100 already
    exists ») arrive APRÈS le téléchargement de l'image : on choisit donc
    avant, d'après ce que l'hôte déclare.

    `reserves` porte les VMID qu'un plan Set-OPS DÉCLARE sans les avoir
    encore matérialisés. Les ignorer poserait une VM là où la flotte veut la
    sienne, et la collision ne se verrait qu'au déploiement du moteur — or
    on n'en sort pas en renommant : on change l'index de la flotte et on
    régénère, ce qui coûte des heures.
    """
    pris = {int(v["vmid"]) for v in existing or () if str(v["vmid"]).isdigit()}
    pris |= {int(v) for v in reserves or () if isinstance(v, int)}
    vmid = max(mini, VMID_MIN)
    while vmid in pris:
        vmid += 1
    return vmid


def pick_storage(storages, voulu: str = "") -> str:
    """Stockage où poser le disque : celui demandé, sinon le plus libre.

    Aucun repli sur un nom devinné (« local-lvm » n'existe pas partout) : sans
    stockage utilisable, on rend une chaîne vide et l'appelant le dit.
    """
    utiles = [s for s in storages or () if s.get("actif")]
    if voulu:
        return voulu if any(s["name"] == voulu for s in utiles) else ""
    if not utiles:
        return ""
    return max(utiles, key=lambda s: s.get("avail") or 0)["name"]


def pick_bridge(bridges, voulu: str = "") -> str:
    """Pont réseau : celui demandé, sinon vmbr0, sinon le premier déclaré."""
    ponts = list(bridges or ())
    if voulu:
        return voulu if voulu in ponts else ""
    if DEFAULT_BRIDGE in ponts:
        return DEFAULT_BRIDGE
    return ponts[0] if ponts else ""


# --------------------------------------------------------------------------- #
# Construction des commandes — fonctions pures
# --------------------------------------------------------------------------- #
# Réseau interne proposé quand l'hôte n'a AUCUN pont. Choisi pour être sûr :
# un pont sans port physique ne peut pas couper l'accès SSH à l'hôte, alors
# qu'ajouter « bridge-ports enp1s0 » déplace l'adresse et coupe la session en
# cours — sur une machine distante, c'est un aller sans retour.
INTERNAL_BRIDGE = "vmbr0"
INTERNAL_CIDR = "10.10.10.1/24"

# Le réseau interne ne peut PAS être une constante : un Proxmox dans un
# Proxmox hérite du réseau interne de son parent, et l'adresse de
# INTERNAL_CIDR y est celle de sa propre PASSERELLE. La poser sur son pont rend
# tout le /24 local — la passerelle devient injoignable et la machine s'isole
# instantanément, au milieu de la commande qui la configure : « ifup » ne rend
# jamais la main, et la machine ne répond plus ni en ssh ni en ping.
#
# On choisit donc un /24 que l'hôte ne connaît pas encore. La liste va du plus
# attendu au plus improbable : un parc imbriqué descend d'un cran par étage.
INTERNAL_CANDIDATES = (
    "10.10.10.1/24",
    "10.10.20.1/24",
    "10.10.30.1/24",
    "10.10.40.1/24",
    "10.20.10.1/24",
    "10.30.10.1/24",
    "172.31.10.1/24",
    "192.168.210.1/24",
)

# Tout ce que l'hôte sait déjà d'IPv4 : ses adresses ET ses routes. Les deux,
# parce qu'une route sans adresse locale suffit à créer le conflit — une
# route par défaut « via » la passerelle d'un parent en est l'exemple exact.
USED_NETS_CMD = "ip -o -4 addr show; ip -4 route show"


def parse_used_nets(text: str) -> set:
    """Réseaux IPv4 lus dans la sortie de USED_NETS_CMD.

    Une adresse nue compte pour un /32 : c'est honnête, et le
    chevauchement avec un /24 candidat se calcule pareil. Un préfixe plus
    large qu'un /24 — « 10.0.0.0/8 » — écarte donc bien tous nos candidats
    en 10.x, ce qu'un test sur les trois premiers octets aurait raté."""
    import ipaddress

    nets = set()
    motif = r"\b(\d{1,3}(?:\.\d{1,3}){3})(?:/(\d{1,2}))?\b"
    for adresse, prefixe in re.findall(motif, text or ""):
        try:
            nets.add(ipaddress.ip_network(f"{adresse}/{prefixe or 32}", strict=False))
        except ValueError:
            continue
    return nets


def pick_internal_cidr(text: str, candidats=INTERNAL_CANDIDATES) -> str:
    """Le premier candidat qui ne chevauche RIEN de ce que l'hôte connaît.

    Chaîne vide quand tous sont pris : le dire, plutôt que d'en écraser un.
    Écraser, ici, c'est couper la seule voie d'accès à la machine."""
    import ipaddress

    utilises = parse_used_nets(text)
    for candidat in candidats:
        reseau = ipaddress.ip_network(candidat, strict=False)
        if not any(reseau.overlaps(u) for u in utilises):
            return candidat
    return ""


def parse_bridge_config(text: str) -> dict:
    """/etc/network/interfaces -> {pont: {ports, address}}.

    Sert à savoir si un pont donne sur le LAN (il a des ports) ou s'il est
    interne (« bridge-ports none ») : les VM du premier prennent leur adresse
    en DHCP, celles du second n'en auraient aucune et doivent recevoir une
    adresse fixe.
    """
    ponts = {}
    courant = ""
    for ligne in (text or "").splitlines():
        nu = ligne.strip()
        m = re.match(r"^iface\s+(\S+)\s", nu)
        if m:
            courant = m.group(1)
            continue
        if not courant:
            continue
        if nu.startswith("bridge-ports") or nu.startswith("bridge_ports"):
            ports = nu.split(None, 1)[1].strip() if " " in nu else ""
            ponts.setdefault(courant, {})["ports"] = (
                "" if ports in ("none", "") else ports
            )
        elif nu.startswith("address"):
            ponts.setdefault(courant, {})["address"] = nu.split()[1]
    return ponts


# Le plus grand VID que 802.1Q permet : douze bits, 4095 réservé. Le moteur
# Set-OPS dérive ses VLAN sous cette borne, et un pont qui n'annonce pas la
# plage entière refuserait celles du haut.
VLAN_MAX = 4094


def bridge_setup_cmds(
    nom: str = INTERNAL_BRIDGE,
    cidr: str = INTERNAL_CIDR,
    uplink: str = "",
    vlan_aware: bool = False,
) -> list:
    """Crée un pont INTERNE, et le masque derrière l'uplink si demandé.

    « bridge-ports none » : aucune interface physique n'est touchée, donc
    l'accès à l'hôte survit. Les lignes post-up/post-down de masquerading sont
    celles que documente Proxmox pour un hôte à une seule adresse routée : sans
    elles les VM se parlent entre elles mais ne sortent pas.

    `vlan_aware` ajoute `bridge-vlan-aware` et la plage de VID. IL FAUT LE
    DEMANDER, et le défaut ne l'est pas : un pont qui devient conscient des
    VLAN filtre ce qu'il laissait passer, et les usages déjà posés dessus n'ont
    pas demandé ce changement. En revanche, une carte de VM TAGUÉE sur un pont
    qui ne l'est pas démarre et reste injoignable — la panne ne se voit ni à la
    création, ni dans un code de retour.

    La plage part de 2 : le VID 1 est le VLAN natif, non tagué, et l'inclure
    ferait passer le trafic sans étiquette pour du trafic étiqueté 1.

    REFUSE PAR UNE LISTE VIDE plutôt que de bâtir. Un nom vide produisait une
    strophe « auto » sans interface, que l'hôte recharge en silence ; un CIDR
    vide levait une erreur d'indice depuis un découpage fait AVANT qu'on sache
    s'il sert — sur un chemin qui pose le réseau d'un hyperviseur. L'appelant
    qui joue une liste vide doit la lire comme un refus : rien n'a tourné.

    Le réseau à masquer est DÉRIVÉ de l'interface, non recomposé à la main. Le
    découpage de chaîne remplaçait le dernier octet par zéro, ce qui est juste
    en /24 et faux dès que le préfixe ne tombe pas sur un octet : un /25
    masquait la moitié basse du réseau quand l'adresse était dans la haute.
    """
    # LE PRÉFIXE EST EXIGÉ, écrit. Sans lui, la dérivation le suppose à /32 et
    # la strophe sort avec une adresse sans masque, qu'`inet static` refuse —
    # l'ancien découpage de chaîne l'exigeait, et le relâcher serait un recul.
    if "/" not in (cidr or ""):
        return []
    try:
        interface = ipaddress.ip_interface(cidr)
    except (ValueError, TypeError):
        return []
    if not (nom or "").strip():
        return []
    reseau = str(interface.network)
    mac = mac_du_pont(nom)
    bloc = [
        "",
        f"auto {nom}",
        f"iface {nom} inet static",
        f"    address {cidr}",
        # UNE MAC FIXE, parce que le pont n'a aucun port physique. Le noyau
        # donne à un pont l'adresse de ses ports ; quand le dernier part — la
        # dernière VM s'arrête —, la sienne tombe à 00:00:00:00:00:00, et une
        # interface de VLAN créée à ce moment refuse de monter (« Cannot assign
        # requested address ») pendant qu'ifup rend 0.
        f"    hwaddress {mac}",
        "    bridge-ports none",
        "    bridge-stp off",
        "    bridge-fd 0",
    ]
    if vlan_aware:
        bloc += [
            "    bridge-vlan-aware yes",
            f"    bridge-vids 2-{VLAN_MAX}",
        ]
    bloc += _lignes_masquage(reseau, uplink)
    return _poser_interface(
        nom,
        bloc,
        cidr,
        reseau,
        uplink,
        f"ip link add {nom} address {mac} type bridge",
    )


def mac_du_pont(nom: str) -> str:
    """La MAC fixe d'un pont interne, dérivée de son nom.

    ADMINISTRÉE LOCALEMENT ET UNICAST : premier octet à `02`, bit de groupe
    éteint, si bien qu'elle ne peut ni prendre l'adresse d'une carte réelle ni
    passer pour une diffusion. Dérivée du nom, elle est la même à chaque pose
    du même pont, et deux ponts d'un même hôte en ont deux différentes ; le
    pont n'ayant aucun port physique, elle ne sort jamais de l'hôte.
    """
    empreinte = hashlib.sha256((nom or "").strip().encode()).digest()[:5]
    return ":".join(["02"] + [f"{octet:02x}" for octet in empreinte])


def _lignes_masquage(reseau, uplink):
    """Les deux lignes de strophe qui masquent `reseau` derrière `uplink`.

    Partagées par le pont et l'interface routée d'une VLAN : sans elles, les VM
    se parlent entre elles mais ne sortent pas — et une flotte qui ne sort pas
    n'installe rien.
    """
    if not uplink:
        return []
    return [
        f"    post-up   iptables -t nat -A POSTROUTING -s '{reseau}'"
        f" -o {uplink} -j MASQUERADE",
        f"    post-down iptables -t nat -D POSTROUTING -s '{reseau}'"
        f" -o {uplink} -j MASQUERADE",
    ]


def svi_setup_cmds(pont: str, vlan, cidr: str, uplink: str = "") -> list:
    """L'interface ROUTÉE d'une VLAN sur un pont conscient des VLAN.

    C'EST CE QUI RÉPOND À LA PASSERELLE D'UNE FLOTTE. Un pont conscient des VLAN
    sépare les domaines de diffusion mais ne ROUTE rien : une VM dont la carte
    est étiquetée démarre dans un domaine où aucune adresse ne répond, sa
    passerelle reste muette, et elle ne joint que ses voisines de la même
    étiquette. La panne ressemble à un pare-feu et n'en est pas un.

    LE VID PART DE 2 : le 1 est le VLAN natif, non étiqueté, et lui poser une
    interface routée dédoublerait l'adresse que le pont porte déjà.

    Refuse par une liste VIDE plutôt que de bâtir : un pont sans nom, un VID hors
    de la plage 802.1Q, un CIDR sans préfixe explicite — sans lui la dérivation
    le suppose à /32 et la strophe sort sans masque.
    """
    if not (pont or "").strip():
        return []
    try:
        vid = int(vlan)
    except (TypeError, ValueError):
        return []
    if not 2 <= vid <= VLAN_MAX:
        return []
    if "/" not in (cidr or ""):
        return []
    try:
        interface = ipaddress.ip_interface(cidr)
    except (ValueError, TypeError):
        return []
    parent = pont.strip()
    nom = f"{parent}.{vid}"
    bloc = [
        "",
        f"auto {nom}",
        f"iface {nom} inet static",
        f"    address {cidr}",
        # DÉCLARÉ plutôt que deviné du nom : ifupdown2 le déduirait, mais un
        # humain qui relit le fichier ne devrait pas avoir à le déduire.
        f"    vlan-raw-device {parent}",
    ]
    bloc += _lignes_masquage(str(interface.network), uplink)
    return _poser_interface(
        nom,
        bloc,
        cidr,
        str(interface.network),
        uplink,
        f"ip link add link {parent} name {nom} type vlan id {vid}",
    )


def interface_teardown_cmds(
    nom: str, reseau: str = "", uplink: str = ""
) -> list:
    """Retire une interface posée par ce module : strophe, lien, règle de NAT.

    LE NOM S'APPARIE PAR CHAMP, jamais par expression régulière. Celui d'une
    interface de VLAN porte un point, qui serait un joker : une comparaison de
    champ exacte ne peut pas emporter l'interface voisine dont seul ce caractère
    diffère — et cette interface-là porte peut-être la session ssh.

    LA STROPHE PART D'UN SEUL BLOC. Le filtre saute la ligne `auto`/`iface` qui
    porte le nom, puis TOUT ce qui suit jusqu'à la prochaine ligne `auto`/`iface`
    — les attributs sont indentés, donc ils ne la terminent pas. Une suppression
    par plage d'expressions régulières s'arrêterait à la première ligne vide, et
    en avalerait la strophe suivante si l'on en a posé deux.

    ÉCRITURE ATOMIQUE : le fichier est reconstruit à côté puis déplacé. Réécrit
    en place, une coupure au mauvais moment laisserait l'hôte sans configuration
    réseau du tout.

    L'interface est DESCENDUE d'abord, pour que l'état courant suive le fichier.
    Les échecs y sont tolérés : une interface déjà absente n'est pas une panne.
    """
    if not (nom or "").strip():
        return []
    cible = nom.strip()
    fichier = "/etc/network/interfaces"
    filtre = (
        "awk -v n=" + shlex.quote(cible) + " '"
        "/^(auto|iface) /{saute = ($2 == n)} saute{next} {print}"
        "' " + fichier + " > " + fichier + ".banc"
        " && mv " + fichier + ".banc " + fichier
    )
    cmds = [
        f"ifdown {shlex.quote(cible)} 2>/dev/null; true",
        f"ip link del {shlex.quote(cible)} 2>/dev/null; true",
        # Idempotent : on ne réécrit le fichier que si la strophe y est.
        f"grep -qE '^(auto|iface) {re.escape(cible)}( |$)' {fichier}"
        f" && {{ {filtre}; }} || true",
    ]
    if uplink and reseau:
        regle = f"POSTROUTING -s {reseau} -o {uplink} -j MASQUERADE"
        cmds.append(
            f"iptables -t nat -C {regle} 2>/dev/null"
            f" && iptables -t nat -D {regle} || true"
        )
    return cmds


def _poser_interface(nom, bloc, cidr, reseau, uplink, creer):
    """Les commandes qui rendent `bloc` persistant, puis montent `nom`.

    PARTAGÉ par le pont et son interface de VLAN, et ce n'est pas de
    l'économie : toutes les leçons du montage d'une interface à DISTANCE sont
    ici, et une seconde copie les perdrait une à une.

    `creer` est la commande qui fabrique l'interface à la main, en repli. Elle
    seule diffère d'une sorte d'interface à l'autre.
    """
    texte = "\n".join(bloc) + "\n"
    cmds = [
        # Idempotent : on n'ajoute la strophe que si l'interface n'y est pas
        # déjà. LE NOM EST ÉCHAPPÉ, et ce n'est pas du zèle : celui d'une
        # interface de VLAN porte un point, qui est un JOKER dans une expression
        # régulière — le motif reconnaîtrait alors un nom voisin dont seul ce
        # caractère diffère, et la strophe ne serait jamais ajoutée.
        f"grep -qE '^(auto|iface) {re.escape(nom)}( |$)'"
        f" /etc/network/interfaces"
        f" || printf '%s' {shlex.quote(texte)} >> /etc/network/interfaces",
    ]
    if uplink:
        cmds.append(
            "printf 'net.ipv4.ip_forward=1\\n' >"
            " /etc/sysctl.d/99-erplibre-nat.conf && sysctl -q -p"
            " /etc/sysctl.d/99-erplibre-nat.conf"
        )
    # ifup plutôt qu'« ifreload -a » : recharger TOUTE la configuration d'un
    # hôte distant peut emporter l'interface qui porte la session.
    #
    # « mkdir -p /run/network » d'abord : ifupdown2 y pose son verrou, et
    # quand le répertoire manque il annonce « Another instance of this program
    # is already running » — son lockFile() attrape aussi le fichier
    # introuvable. Le message est un MENSONGE, et il a caché deux heures la
    # vraie panne. Sur une Debian installée en image cloud, networking.service
    # n'a jamais démarré, donc personne n'a créé le répertoire.
    #
    # Et l'erreur d'ifup n'est PAS masquée : « 2>/dev/null » cachait
    # « operation failed with 'Operation not supported' » — le noyau cloud n'a
    # pas le module bridge, et c'est ce qu'il fallait lire.
    # Et SURTOUT pas « ifreload -a » en repli : il recharge TOUTES les
    # interfaces, y compris celle qui porte la session ssh, et sur une image
    # cloud l'interface principale est décrite ailleurs (interfaces.d, ou
    # netplan) — ifupdown2 la descend alors sans la remonter. Le repli est
    # donc CHIRURGICAL : on monte le pont à la main, sans toucher à rien
    # d'autre. La strophe, elle, le rend persistant au prochain démarrage.
    manuel = [
        f"ip link show {nom} >/dev/null 2>&1 || {creer}",
        f"ip addr add {cidr} dev {nom} 2>/dev/null || true",
        f"ip link set {nom} up",
    ]
    if uplink:
        regle = f"POSTROUTING -s {reseau} -o {uplink} -j MASQUERADE"
        manuel.append(
            f"iptables -t nat -C {regle} 2>/dev/null || iptables -t nat -A {regle}"
        )
    # LE MONTAGE SE CONSTATE, IL NE SE CROIT PAS. ifup rend 0 en laissant une
    # interface de VLAN éteinte quand son pont n'a pas d'adresse MAC : la ligne
    # qui pose la passerelle d'une flotte réussit alors, la flotte reste
    # injoignable, et rien ne nomme l'interface en cause.
    # Le drapeau UP de `ip -o link` est l'état ADMINISTRATIF : il ne dépend
    # pas d'un port branché, qu'un pont sans VM n'a pas.
    constat = (
        f"ip -o link show {nom} | grep -qE '[<,]UP[,>]'"
        f" || {{ echo '{nom} : posée mais pas montée' >&2; false; }}"
    )
    cmds.append(
        f"mkdir -p /run/network; {{ ifup {nom} || {{ "
        + "; ".join(manuel)
        + f"; }}; }}; {constat}"
    )
    return cmds


def ipconfig_for(pont_info: dict, vmid: int) -> str:
    """« ip=dhcp » sur un pont qui donne sur le LAN, adresse FIXE sur un pont
    interne — où aucun serveur DHCP ne répondrait.

    L'adresse est dérivée du VMID : deux VM déployées à la suite ne peuvent pas
    se retrouver avec la même, et le lien entre les deux reste lisible.
    """
    info = pont_info or {}
    adresse = info.get("address") or ""
    if info.get("ports") or not adresse:
        return "ip=dhcp"
    base, _, masque = adresse.partition("/")
    tronc = base.rsplit(".", 1)[0]
    hote = 50 + (int(vmid) % 200)
    return f"ip={tronc}.{hote}/{masque or '24'},gw={base}"


def ip_from_ipconfig(ipconfig: str) -> str:
    """Adresse fixe d'un « ip=192.0.2.50/24,gw=… », ou '' si c'est du DHCP.

    Quand c'est NOUS qui avons attribué l'adresse, la chercher ensuite est
    absurde : elle est connue avant que la VM ne démarre. La découverte (agent
    invité, voisinage de l'hôte) ne sert qu'au DHCP.
    """
    m = re.search(r"ip=(\d+\.\d+\.\d+\.\d+)", ipconfig or "")
    return m.group(1) if m else ""


def image_fetch_cmd(
    url: str, nom: str, repertoire: str = IMAGE_DIR, sha256: str = ""
) -> str:
    """Télécharge l'image cloud SUR l'hôte Proxmox, une seule fois.

    C'est là que le disque de la VM sera écrit : faire descendre l'image chez
    soi pour la renvoyer ensuite doublerait le transfert. Le test de présence
    évite de retélécharger 325 Mio à chaque VM.

    `sha256` : la somme que le dépôt porte pour cette image, quand il en a
    une. Elle ne concerne que ce qu'aucune distribution ne publie — une image
    rebâtie par un tiers —, et c'est la seule chose qui distingue celle qui a
    été revue de n'importe quel fichier servi sous la même URL.

    Vérifiée AUSSI quand l'image était déjà là : le cas qu'on veut prendre
    est précisément celui d'un fichier substitué ou tronqué entre deux
    déploiements, et le test de présence seul ne regarde que la taille.

    Une somme qui ne correspond pas fait ÉCHOUER la commande, donc la suite :
    continuer reviendrait à installer un système que personne n'a regardé.
    """
    cible = f"{repertoire}/{nom}"
    partiel = f"{cible}.partiel"
    somme = lambda f: (  # noqa: E731 - une expression, pas une fonction
        f"echo {shlex.quote(f'{sha256}  {f}')} | sha256sum -c -"
    )
    # Le téléchargement va dans un nom PROVISOIRE, et n'est renommé qu'une
    # fois complet. « wget -O » écrivait dans la cible : une coupure —
    # réseau, disque plein, Ctrl-C — y figeait une image tronquée que le
    # « [ -s ] » ci-dessous acceptait à chaque déploiement suivant. Avec une
    # somme, elle échouait pour toujours sans dire quoi effacer ; sans somme,
    # elle servait à créer une VM.
    recuperation = f"wget -nv -O {shlex.quote(partiel)} {shlex.quote(url)}"
    if sha256:
        # Vérifiée AVANT d'être mise en place : une image fausse ne devient
        # jamais celle que le prochain déploiement trouvera « déjà présente ».
        recuperation += f" && {somme(partiel)}"
    recuperation += f" && mv {shlex.quote(partiel)} {shlex.quote(cible)}"

    cmd = (
        f"mkdir -p {shlex.quote(repertoire)} && "
        f"if [ -s {shlex.quote(cible)} ]; then "
        f'echo "image déjà présente : {cible}"; else '
        f"{recuperation}; "
        f"fi"
    )
    if sha256:
        # Et la cible elle-même, fraîche ou déjà en cache : le cas visé est un
        # fichier substitué entre deux déploiements, qu'aucun test de présence
        # ne voit.
        #
        # L'échec nomme le remède, parce que le remède ORDINAIRE ne suffit
        # pas : cet hôte peut être une VM derrière le cache de
        # téléchargement, et effacer l'image la fera resservir à l'identique
        # depuis le magasin. L'entrée s'en retire d'abord — « --purge »
        # efface tout, et « --purge-older-than » n'atteint jamais un objet
        # que chaque service rajeunit.
        # L'URL est DANS la commande proposée. Sans elle, « printf %s » n'a
        # pas d'opérande, n'écrit rien, et « --oublie » lit un flux vide puis
        # sort à 0 : l'opérateur croit avoir purgé, efface l'image, relance,
        # et le magasin ressert les mêmes octets. Un remède qui réussit sans
        # rien faire est pire que pas de remède.
        aide = (
            f"rm -f {shlex.quote(cible)} et relancer ;"
            " derrière un cache de téléchargement, en retirer l'entrée"
            " d'abord : printf '%s\\n' "
            + shlex.quote(f"GET {url}")
            + " | sudo erplibre_go_qemu_cache --oublie"
        )
        cmd += (
            f" && {{ {somme(cible)} || {{ echo {shlex.quote(aide)} >&2; false; }}; }}"
        )
    return cmd


def snippet_name(vmid: int) -> str:
    """Le nom de l'extrait cloud-init d'une VM.

    Porté par le VMID et non par le nom de la VM : deux VM peuvent porter le
    même nom sur deux nœuds, jamais le même VMID sur un cluster. Un extrait
    écrasé par un homonyme donnerait à une VM le compte d'une autre.
    """
    return f"erplibre-{int(vmid)}.yml"


def snippet_write_cmd(storage: str, nom: str, contenu: str) -> str:
    """Écrit un extrait cloud-init SUR l'hôte Proxmox, à l'endroit qu'il dit.

    Le chemin n'est pas déduit : « pvesm path » le demande à Proxmox. Un
    stockage « dir » range ses extraits sous son propre répertoire, et le
    supposer en /var/lib/vz marcherait pour « local » et pour lui seul.

    « printf '%s' » et non « echo » : le contenu est un YAML de plusieurs
    dizaines de lignes, et echo interprète les séquences d'échappement sur
    certains shells — un « \n » dans un mot de passe haché suffirait à le
    corrompre en silence.
    """
    cible = f"{storage}:snippets/{nom}"
    return (
        f"f=$(pvesm path {shlex.quote(cible)}) && "
        'mkdir -p "$(dirname "$f")" && '
        f"printf '%s' {shlex.quote(contenu)} > \"$f\""
    )


def create_cmds(vmid: int, spec: dict) -> list:
    """Séquence complète de création d'une VM, dans l'ordre.

    Une liste et non une seule commande : chaque étape est lisible dans le
    journal, et un échec nomme celle qui a échoué. C'est le contraire d'un
    « qm create » géant dont on ne sait pas quel morceau a cédé.
    """
    nom = spec["name"]
    stockage = spec["storage"]
    image = f"{spec.get('image_dir', IMAGE_DIR)}/{spec['image']}"
    # L'écran de la VM. « serial0 » fait de la console série l'affichage :
    # c'est ce que « qm terminal » attend, et c'est le défaut d'une machine
    # de serveur. La 3D demande un vrai périphérique vidéo — « virtio-gl »
    # pose un virtio-gpu que le VIRGL de l'hôte accélère. Le port série reste
    # posé dans les deux cas, donc la console série ne se perd jamais ; seule
    # la nature de l'écran change.
    vga = "virtio-gl" if spec.get("gpu3d") else "serial0"
    # UEFI seulement pour les images qui n'ont pas de secteur d'amorçage BIOS,
    # jamais par défaut : l'image NixOS, en SeaBIOS, se déclare « running »
    # avec une console MUETTE et ne démarre qu'en OVMF, quand Debian 13
    # démarre en SeaBIOS — d'où un marqueur par distribution plutôt qu'un
    # défaut renversé pour tous.
    #
    # Secure Boot désactivé (« pre-enrolled-keys=0 ») pour la raison qui vaut
    # déjà côté qemu : un chargeur non signé par les clés Microsoft est refusé,
    # et l'image ne démarre pas du tout.
    uefi = bool(spec.get("uefi"))
    # La RAM min du ballon virtio (« spec['balloon'] », en Mio). Absente ou
    # None : aucun drapeau, le défaut de Proxmox — un périphérique ballon,
    # sans minimum, donc sans auto-ballooning. Un entier pose « --balloon N »
    # juste après « --memory » ; 0 passe aussi, explicitement : il retire le
    # périphérique ballon. La valider (0 <= N <= memory) revient à
    # l'appelant, qui peut nommer le champ fautif.
    ballon = spec.get("balloon")
    # La mémoire à chaud (« spec['memory_hotplug'] ») : « --numa 1 », et
    # « memory » ajouté aux fonctions à chaud par défaut de Proxmox, qui
    # restent. La RAM monte alors au total de modules qui la couvre
    # (dimm_total) : hors de ces totaux, la VM ne démarre pas. Le minimum du
    # ballon, borné par la RAM demandée, le reste par celle-ci.
    memoire = int(spec["memory"])
    a_chaud = ""
    if spec.get("memory_hotplug"):
        memoire = dimm_total(memoire, up=True)
        fonctions = ",".join(HOTPLUG_DEFAULT + ("memory",))
        a_chaud = f" --numa 1 --hotplug {fonctions}"
    cmds = [
        # 1. La coquille : processeur, mémoire, réseau, contrôleur, agent.
        "qm create {id} --name {nom} --memory {mem}{ballon}{a_chaud}"
        " --cores {cpu} --cpu host --ostype l26 --scsihw virtio-scsi-single"
        " --net0 virtio,bridge={pont} --agent enabled=1"
        " --serial0 socket --vga {vga}{bios}".format(
            id=vmid,
            nom=shlex.quote(nom),
            mem=memoire,
            ballon="" if ballon is None else f" --balloon {int(ballon)}",
            a_chaud=a_chaud,
            cpu=int(spec["vcpus"]),
            pont=spec["bridge"],
            vga=vga,
            bios=" --bios ovmf" if uefi else "",
        ),
        # 2. Le disque, importé DEPUIS l'image cloud. « import-from » (PVE 8+)
        #    remplace l'ancien « qm importdisk » en une seule étape et attache
        #    le disque du même coup.
        f"qm set {vmid} --scsi0"
        f" {stockage}:0,import-from={shlex.quote(image)},discard=on,ssd=1",
        # 3. Le lecteur cloud-init, et l'ordre d'amorçage. Sans « boot order »,
        #    Proxmox laisse le disque importé hors de la liste et la VM démarre
        #    sur le réseau.
        #
        #    Sur le bus SCSI et non en IDE, contrairement à ce que la
        #    documentation de Proxmox montre : une image cloud bâtie pour
        #    virtio seul, comme celle de NixOS, n'a pas de pilote ATA, et le
        #    lecteur IDE lui est INVISIBLE : cloud-init passe alors aux sources
        #    RÉSEAU faute de source locale, et la VM démarre sans compte ni
        #    clé. En scsi1 le lecteur est visible, et le contrôleur
        #    virtio-scsi est déjà là pour le disque.
        f"qm set {vmid} --scsi1 {stockage}:cloudinit"
        f" --boot order=scsi0 --bootdisk scsi0",
    ]
    if uefi:
        # Le disque EFI porte les variables du firmware. Sans lui, « --bios
        # ovmf » démarre quand même mais ne retient RIEN : l'entrée d'amorçage
        # que l'invité écrit à sa première installation est perdue au
        # redémarrage suivant.
        cmds.append(
            f"qm set {vmid} --efidisk0 {stockage}:0,efitype=4m,pre-enrolled-keys=0"
        )
    # 4. cloud-init. Deux formes, et la première est celle qu'on veut.
    #
    # « --cicustom user= » quand un user-data est fourni : c'est CELUI du
    # dépôt, le même que le chemin qemu envoie, avec son bloc « users: »
    # explicite. « --ciuser » et « --sshkeys » s'en remettent au compte par
    # DÉFAUT de l'image, et une image qui en déclare un autre les ignore — le
    # cloud.cfg de NixOS nomme « nixos » : la VM démarre avec ce compte-là,
    # sans la clé, donc injoignable.
    #
    # Le réseau reste à Proxmox (« --ipconfig0 ») : « --cicustom user= » ne
    # remplace que la moitié utilisateur du cloud-init.
    if spec.get("user_data"):
        cmds.append(snippet_write_cmd(stockage, snippet_name(vmid), spec["user_data"]))
        ci = f"qm set {vmid} --cicustom user={stockage}:snippets/{snippet_name(vmid)}"
    else:
        # La forme d'avant, gardée pour qui n'a pas de user-data à donner.
        # La clé est un FICHIER sur l'hôte — « --sshkeys » n'accepte pas la
        # clé en ligne.
        ci = f"qm set {vmid} --ciuser {shlex.quote(spec.get('user') or 'erplibre')}"
        if spec.get("sshkey_path"):
            ci += f" --sshkeys {shlex.quote(spec['sshkey_path'])}"
        # L'empreinte SHA-512 crypt, jamais le clair : « qm set » la prend
        # telle quelle, et la commande s'affiche et se journalise.
        if spec.get("password_hash"):
            ci += f" --cipassword {shlex.quote(spec['password_hash'])}"
    ci += f" --ipconfig0 {spec.get('ipconfig') or 'ip=dhcp'}"
    # « --ipconfig0 » ne porte PAS le DNS : une VM en adresse fixe n'a alors
    # aucun résolveur, et rien ne le dit. En DHCP le bail s'en charge.
    serveurs = [s for s in (spec.get("nameservers") or ()) if s]
    if serveurs and "dhcp" not in (spec.get("ipconfig") or "dhcp"):
        ci += f" --nameserver {shlex.quote(' '.join(serveurs))}"
    cmds.append(ci)
    # 5. La taille. L'image cloud fait 2 Gio : sans agrandissement, il ne reste
    #    rien pour installer quoi que ce soit.
    if spec.get("disk"):
        cmds.append(f"qm resize {vmid} scsi0 {spec['disk']}")
    # 6. Les périphériques USB du nœud (spec["usb_hostdev"] : « VID:PID »
    #    ou « bus-port »), un port usbN chacun à partir de usb0, AVANT le
    #    démarrage : la VM naît avec eux. Un périphérique absent au
    #    démarrage n'empêche pas la VM de démarrer ; QEMU le prend quand il
    #    apparaît.
    for slot, selector in enumerate(usb_hostdevs(spec.get("usb_hostdev"))):
        cmds.append(usb_set_cmd(vmid, slot, selector))
    if spec.get("start", True):
        cmds.append(f"qm start {vmid}")
    return cmds


def destroy_cmd(vmid: int, name: str, purge: bool = True) -> str:
    """Arrêt puis suppression, garde d'identité en tête. UNE seule chaîne.

    « --purge » retire aussi les disques et les entrées de sauvegarde : sans
    lui, le stockage garde des volumes orphelins que rien ne réclame plus.

    LE VMID ADRESSE, LE NOM PROUVE. Un VMID libéré est RÉATTRIBUÉ : détruire
    « le 101 » d'un écran d'il y a trois questions, c'est détruire ce qui
    porte le 101 maintenant — avec ses disques et ses sauvegardes.

    UNE CHAÎNE ET NON DEUX. Rendues en deux morceaux, elles étaient jouées
    dans deux shells distants : le « exit 1 » du garde ne fermait que le
    premier, et la destruction partait quand même.

    Le corps vient du verbe partagé, jamais recopié ici : deux copies
    divergent, et c'est celle du menu qui perdrait le garde.
    """
    return vm_verbs.pve_delete_suite(pve_handle({"vmid": vmid}, name), purge)


def resize_cmd(vmid: int, taille: str, disque: str = "scsi0") -> str:
    """« +10G » agrandit, « 40G » fixe. Proxmox REFUSE de rétrécir un disque —
    le dire ici évite de croire à un bug de l'outil."""
    return f"qm resize {vmid} {disque} {taille}"


# -- USB : un périphérique du nœud passé à une VM -------------------------- #
#
# « qm set <id> -usbN host=… » écrit la configuration de la VM
# (/etc/pve/qemu-server/<id>.conf) : l'attachement est TOUJOURS persistant,
# il n'existe pas de choix live/config comme avec libvirt. Sur une VM en
# marche, Proxmox le branche à chaud quand l'option « hotplug » de la VM
# contient « usb » ; sinon il prend effet au démarrage suivant.
#
# host=VID:PID suit le périphérique d'un rebranchement à l'autre, quel que
# soit le port : aucune règle udev n'est nécessaire côté Proxmox.
# host=BUS-PORT (« 1-2.3 », la forme d'un nom sysfs) épingle un port
# physique : c'est ce qui départage deux périphériques identiques.

# Ports usbN d'une VM : usb0 à usb13 depuis PVE 8 (type de machine 7.1 ou
# plus, celui des VM qu'il crée), usb0 à usb4 avant.
USB_SLOTS = 14
USB_SLOTS_LEGACY = 5

_RE_USB_LIGNE = re.compile(r"^usb(\d+):\s*(\S.*?)\s*$", re.M)
_RE_USB_HOST = re.compile(r"(?:^|,)host=([^,]+)")


def usb_slot_count(version: str) -> int:
    """Nombre de ports usbN qu'accepte une VM d'un hôte de cette version
    (« 9.2.11 »). Une version illisible rend le plafond ancien : un port
    de moins coûte moins qu'un « qm set » refusé."""
    m = re.match(r"^\s*(\d+)", str(version or ""))
    return USB_SLOTS if m and int(m.group(1)) >= 8 else USB_SLOTS_LEGACY


def usb_list_cmd(node: str) -> str:
    """Périphériques USB du nœud, en JSON (« pvesh », sans lsusb).

    Un nom de nœud inconnu donne « localhost », que pvesh résout vers le
    nœud qui exécute la commande."""
    chemin = f"/nodes/{node or 'localhost'}/hardware/usb"
    return f"pvesh get {shlex.quote(chemin)} --output-format json"


def usb_host_value(selector) -> str:
    """Valeur normalisée de « host= », ou "" si `selector` ne se lit pas.

    - « 0x0FD9:0x0080 », « 0fd9:0080 » -> « 0fd9:0080 »
    - « 1-2.3 » (bus-port, nom sysfs) -> « 1-2.3 »
    """
    from script.todo import qemu_usb as qu

    texte = str(selector or "").strip()
    sel = qu.parse_selector(texte)
    if sel and sel.get("vid"):
        return f"{sel['vid']}:{sel['pid']}"
    return texte if qu.valid_sysname(texte) else ""


def parse_hardware_usb(json_text: str) -> list:
    """Périphériques passables rendus par usb_list_cmd(), decks en tête.

    Chaque dict a la forme de qemu_usb.read_usb_device() — vid, pid,
    busnum, devnum, product, manufacturer, serial, device_class, is_deck —
    et « sysname » porte la forme bus-port de « host= » (« 1-2.3 »), ou ""
    quand pvesh ne donne pas le chemin. pvesh rend « usbpath » sans le bus
    (« 2.3 ») : le bus y est ajouté. Concentrateurs et concentrateurs
    racines sont écartés par qemu_usb.is_usable(). Un JSON illisible rend
    [].
    """
    from script.todo import qemu_usb as qu

    try:
        data = json.loads(json_text or "")
    except (ValueError, TypeError):
        return []
    devs = []
    for d in data if isinstance(data, list) else []:
        if not isinstance(d, dict):
            continue
        vid = qu.norm_hex(d.get("vendid"))
        pid = qu.norm_hex(d.get("prodid"))
        bus = _usb_int(d.get("busnum"))
        num = _usb_int(d.get("devnum"))
        if not vid or not pid or bus is None or num is None:
            continue
        chemin = str(d.get("usbpath") or "").strip()
        if chemin and "-" not in chemin:
            chemin = f"{bus}-{chemin}"
        classe = d.get("class")
        if isinstance(classe, int):
            classe = f"{classe:02x}"
        dev = {
            "sysname": chemin if qu.valid_sysname(chemin) else "",
            "busnum": bus,
            "devnum": num,
            "vid": vid,
            "pid": pid,
            "product": str(d.get("product") or "").strip(),
            "manufacturer": str(d.get("manufacturer") or "").strip(),
            "serial": str(d.get("serial") or "").strip(),
            "device_class": str(classe or "").strip().lower().zfill(2),
            "is_deck": vid == qu.DECK_VENDOR,
        }
        if qu.is_usable(dev):
            devs.append(dev)
    return qu.sort_devices(devs)


def _usb_int(value):
    try:
        return int(str(value).strip(), 10)
    except (TypeError, ValueError):
        return None


def usb_selector_for(dev: dict, devs) -> str:
    """« host= » pour `dev` parmi les périphériques `devs` du nœud.

    VID:PID seul, qui survit au rebranchement, sauf quand un autre
    périphérique branché porte le même VID:PID : la valeur désignerait
    alors l'un ou l'autre, et le port bus-port épingle le bon. Sans chemin
    connu, VID:PID reste la seule forme possible."""
    from script.todo import qemu_usb as qu

    if dev.get("sysname") and qu.ambiguous(devs, dev["vid"], dev["pid"]):
        return dev["sysname"]
    return f"{dev['vid']}:{dev['pid']}"


def usb_host_for(selector, devs) -> str:
    """« host= » pour un sélecteur, ou "" s'il ne désigne rien.

    VID:PID et bus-port passent par usb_host_value().
    « bus.périphérique » (la forme de virt-install, que Proxmox ne lit pas)
    se traduit en bus-port d'après `devs` (parse_hardware_usb) : le
    périphérique qui porte ce bus et ce numéro, s'il a un chemin connu."""
    from script.todo import qemu_usb as qu

    hote = usb_host_value(selector)
    if hote:
        return hote
    sel = qu.parse_selector(str(selector or ""))
    if not sel or sel.get("bus") is None:
        return ""
    for dev in qu.find_devices(devs or [], bus=sel["bus"], dev=sel["dev"]):
        if dev.get("sysname"):
            return dev["sysname"]
    return ""


def parse_qm_config_usb(text: str) -> dict:
    """{numéro: valeur} des lignes « usbN: » de « qm config <id> »,
    par exemple {0: "host=0fd9:0080,usb3=1"}."""
    return {int(m.group(1)): m.group(2) for m in _RE_USB_LIGNE.finditer(text or "")}


def usb_host_of(value: str) -> str:
    """Le périphérique d'une valeur « usbN » : « host= » normalisé par
    usb_host_value(), « spice » pour un port de redirection SPICE, ""
    sinon."""
    texte = str(value or "").strip()
    if texte.split(",")[0] == "spice":
        return "spice"
    m = _RE_USB_HOST.search(texte)
    return usb_host_value(m.group(1)) if m else ""


def usb_slots_for(config_usb: dict, selector) -> list:
    """Numéros des ports usbN de `config_usb` (parse_qm_config_usb) qui
    portent déjà `selector`, triés."""
    cible = usb_host_value(selector)
    if not cible:
        return []
    return sorted(n for n, v in (config_usb or {}).items() if usb_host_of(v) == cible)


def next_usb_slot(used, max_slot: int = USB_SLOTS):
    """Premier port usbN libre, ou None quand les `max_slot` ports
    (usb0 à usb{max_slot-1}) sont pris.

    `used` : numéros occupés — une liste, ou le dict de
    parse_qm_config_usb(). Le défaut vaut pour PVE 8 et plus ; un hôte
    plus ancien n'accepte que USB_SLOTS_LEGACY ports, que usb_slot_count()
    rend d'après sa version."""
    pris = {int(n) for n in used or ()}
    for n in range(int(max_slot)):
        if n not in pris:
            return n
    return None


def usb_set_cmd(vmid: int, slot: int, selector, usb3: bool = True) -> str:
    """« qm set <id> -usbN host=VID:PID[,usb3=1] » ; `selector` accepte
    aussi la forme bus-port (« 1-2.3 »).

    usb3=1 place le périphérique sur le contrôleur xHCI de la VM, qui sert
    aussi un périphérique USB 2. Lève ValueError pour un sélecteur ou un
    port illisible : la commande part dans un shell distant en root."""
    host = usb_host_value(selector)
    if not host:
        raise ValueError(f"USB selector: {selector!r}")
    n = int(slot)
    if n < 0:
        raise ValueError(f"USB slot: {slot!r}")
    return f"qm set {int(vmid)} -usb{n} host={host}" + (",usb3=1" if usb3 else "")


def usb_del_cmd(vmid: int, slot: int) -> str:
    """Retire le port usbN de la configuration (et de la VM en marche,
    selon son option « hotplug »)."""
    return f"qm set {int(vmid)} -delete usb{int(slot)}"


# Ce que Proxmox branche à chaud sans option « hotplug », et ce que vaut « 1 ».
HOTPLUG_DEFAULT = ("network", "disk", "usb")


def hotplug_features(value) -> list:
    """Option « hotplug » d'une config -> liste de ses fonctions, dans l'ordre.

    Absente ou vide : le défaut de Proxmox, HOTPLUG_DEFAULT. « 1 » vaut ce
    même défaut, « 0 » désactive tout et rend [] ; sinon, une liste séparée
    par des virgules, espaces et doublons retirés. Accepte la chaîne de la
    config ou l'entier que rend le JSON de pvesh."""
    if value is None or isinstance(value, bool):
        brut = "1" if value is None or value else "0"
    else:
        brut = str(value).strip()
    if brut in ("", "1"):
        return list(HOTPLUG_DEFAULT)
    if brut == "0":
        return []
    out = []
    for morceau in brut.split(","):
        morceau = morceau.strip()
        if morceau and morceau not in out:
            out.append(morceau)
    return out


def usb_hotplug(config_text: str) -> bool:
    """Vrai quand la VM de « qm config » branche l'USB à chaud.

    Lit la ligne « hotplug: » du texte et la juge par hotplug_features : sans
    elle, le défaut de Proxmox branche l'USB."""
    m = re.search(r"^hotplug:\s*(\S+)", config_text or "", re.M)
    return "usb" in hotplug_features(m.group(1) if m else None)


def usb_hostdevs(valeur) -> list:
    """Sélecteurs de spec["usb_hostdev"] : une chaîne seule ou une suite
    de chaînes, doublons retirés dans l'ordre. Toute autre valeur (un
    booléen que le menu n'a pas résolu, None) n'en donne aucun."""
    if isinstance(valeur, str):
        valeur = [valeur]
    if not isinstance(valeur, (list, tuple)):
        return []
    vus = []
    for s in valeur:
        if isinstance(s, str) and s.strip() and s.strip() not in vus:
            vus.append(s.strip())
    return vus


# -- SPICE : un périphérique du POSTE redirigé vers une VM ----------------- #
#
# Le pendant de la redirection USB de libvirt : le deck reste branché sur le
# poste qui ouvre la console, et spice-gtk (remote-viewer) le transmet à la
# VM par le canal SPICE. Il faut à la VM :
#
# - un affichage SPICE : qemu-server lance le serveur SPICE pour un « vga »
#   qxl, qxl2 à qxl4, virtio ou virtio-gl. Un changement d'affichage ne
#   prend effet qu'au démarrage suivant de la VM, que « qm reboot »
#   provoque en appliquant la configuration en attente ;
# - un port « usbN: spice » par périphérique redirigé en même temps. Sur
#   une VM SPICE en marche, il se branche à chaud comme un « host= ».
#
# Le client lit un fichier .vv : celui que « pvesh create
# /nodes/<nœud>/qemu/<id>/spiceproxy » rend en JSON, mis en INI. Il porte un
# mot de passe à usage unique que le nœud fait expirer trente secondes après
# l'avoir posé (« expire_password +30 »), et « delete-this-file=1 », qui
# fait effacer le fichier par remote-viewer dès sa lecture.
#
# La connexion passe par le proxy SPICE du nœud (spiceproxy, port 3128),
# qui ouvre la VM désignée par le jeton du champ « host ». Le poste le joint
# par un tunnel ssh sur le chemin du menu, rebond compris : aucun port du
# nœud n'a à être joignable du poste, et le TLS de bout en bout reste
# vérifié par « ca » et « host-subject ».

# Affichage posé quand la VM n'a pas d'affichage SPICE.
SPICE_VGA = "qxl"
_RE_SPICE_VGA = re.compile(r"^(qxl[234]?|virtio|virtio-gl)$")
_RE_VGA = re.compile(r"^vga:\s*(\S+)", re.M)
SPICE_PROXY_PORT = 3128
# Secondes pendant lesquelles le tunnel attend la première connexion de
# remote-viewer ; il reste ensuite ouvert tant qu'une connexion le traverse.
SPICE_TUNNEL_WAIT = 60
# Clé d'un fichier .vv : celles de virt-viewer sont des mots à tirets. Une
# autre clé (ou une fin de ligne dans une valeur) ajouterait des lignes au
# fichier.
_RE_VV_CLE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*$")


def vga_type(config_text: str) -> str:
    """Type d'affichage de « qm config » : « vga: qxl,memory=32 » ->
    « qxl », « vga: type=virtio » -> « virtio ». Ligne absente : « std »,
    le défaut de Proxmox."""
    m = _RE_VGA.search(config_text or "")
    if not m:
        return "std"
    premier = m.group(1).split(",")[0]
    return premier.split("=", 1)[1] if premier.startswith("type=") else premier


def spice_display(config_text: str) -> bool:
    """Vrai quand l'affichage de la VM lance le serveur SPICE."""
    return bool(_RE_SPICE_VGA.match(vga_type(config_text)))


def spice_usb_slots(config_usb: dict) -> list:
    """Numéros des ports « usbN: spice » de `config_usb`
    (parse_qm_config_usb), triés."""
    return sorted(n for n, v in (config_usb or {}).items() if usb_host_of(v) == "spice")


def spice_ready(config_text: str) -> bool:
    """Vrai quand la VM décrite redirige l'USB par SPICE : un affichage
    SPICE et au moins un port « usbN: spice »."""
    return spice_display(config_text) and bool(
        spice_usb_slots(parse_qm_config_usb(config_text))
    )


def spice_plan(config_text: str, wanted: int = 1, max_slot: int = USB_SLOTS):
    """Ce qui manque à la VM de « qm config » pour rediriger `wanted`
    périphériques à la fois.

    Rend {"vga": vrai quand l'affichage doit devenir SPICE_VGA, "have":
    ports spice déjà là, "slots": ports libres à ajouter, pris par
    next_usb_slot(), "short": ports qui manquent faute de place}."""
    ports = parse_qm_config_usb(config_text)
    have = spice_usb_slots(ports)
    pris = set(ports)
    slots = []
    for _ in range(max(0, int(wanted) - len(have))):
        n = next_usb_slot(pris, max_slot)
        if n is None:
            break
        pris.add(n)
        slots.append(n)
    return {
        "vga": not spice_display(config_text),
        "have": have,
        "slots": slots,
        "short": max(0, int(wanted) - len(have) - len(slots)),
    }


def spice_set_cmd(vmid: int, plan: dict) -> str:
    """Un seul « qm set » pour tout le plan (spice_plan) : l'affichage,
    puis un « -usbN spice » par port ajouté. "" quand rien ne manque."""
    opts = []
    if plan.get("vga"):
        opts.append(f"-vga {SPICE_VGA}")
    opts += [f"-usb{int(n)} spice" for n in plan.get("slots") or ()]
    return f"qm set {int(vmid)} " + " ".join(opts) if opts else ""


def config_current_cmd(vmid: int) -> str:
    """Configuration en vigueur dans la VM, sans les changements en
    attente que « qm config » seul affiche déjà appliqués."""
    return f"qm config {int(vmid)} --current"


def spiceproxy_cmd(node: str, vmid: int) -> str:
    """Billet SPICE de la VM, en JSON. La VM doit tourner, avec un
    affichage SPICE. Un nom de nœud inconnu donne « localhost »."""
    chemin = f"/nodes/{node or 'localhost'}/qemu/{int(vmid)}/spiceproxy"
    return f"pvesh create {shlex.quote(chemin)} --output-format json"


def _billet_spice(data) -> bool:
    """Vrai pour un objet JSON qui porte « host », « password » et
    « proxy » non vides : la forme d'un billet de spiceproxy_cmd()."""
    return isinstance(data, dict) and all(
        data.get(k) for k in ("host", "password", "proxy")
    )


def parse_spiceproxy(json_text: str) -> dict:
    """Le dict de spiceproxy_cmd(), ou {} quand la sortie ne porte pas de
    billet SPICE (objet JSON avec « host », « password » et « proxy »).

    La sortie lue mêle stdout et stderr du nœud : un avertissement de sudo
    ou de perl peut précéder ou suivre l'objet. Le premier objet JSON qui
    s'ouvre en début de ligne et a la forme d'un billet est rendu, le reste
    du texte est ignoré."""
    texte = json_text or ""
    if not isinstance(texte, str):
        return {}
    lecteur = json.JSONDecoder()
    for m in re.finditer(r"^[ \t]*\{", texte, re.M):
        try:
            data, _fin = lecteur.raw_decode(texte, m.end() - 1)
        except ValueError:
            continue
        if _billet_spice(data):
            return data
    return {}


def spiceproxy_noise(out: str) -> list[str]:
    """Les lignes de la sortie de spiceproxy_cmd() qu'un message d'échec
    peut montrer : toute ligne d'allure JSON (ouverte par « { », « } »,
    « [ », « ] » ou « " ») et toute ligne qui nomme « password » ou
    « pvespiceproxy » en est retirée, car un billet, même incomplet ou
    mêlé à du bruit, porte un mot de passe et un jeton du proxy."""
    gardees = []
    for ligne in (out or "").splitlines():
        nue = ligne.strip()
        if not nue or nue[0] in '{}[]"':
            continue
        if "password" in nue or "pvespiceproxy" in nue:
            continue
        gardees.append(ligne)
    return gardees


def spice_vv_text(data: dict, proxy: str = "") -> str:
    """Le fichier .vv de remote-viewer pour le billet `data`
    (parse_spiceproxy) : la section [virt-viewer], une ligne « clé=valeur »
    par champ, dans l'ordre reçu.

    `proxy` remplace l'adresse du proxy SPICE, celle du tunnel du poste.
    Une valeur multiligne (le certificat « ca ») s'écrit avec des « \\n »
    littéraux, que virt-viewer relit en fins de ligne ; une clé hors de la
    forme de virt-viewer est écartée. Un booléen s'écrit 1 ou 0."""
    champs = dict(data or {})
    if proxy:
        champs["proxy"] = proxy
    lignes = ["[virt-viewer]"]
    for cle, valeur in champs.items():
        if not _RE_VV_CLE.match(str(cle)):
            continue
        if isinstance(valeur, bool):
            valeur = int(valeur)
        texte = str(valeur).replace("\r", "").replace("\n", "\\n")
        lignes.append(f"{cle}={texte}")
    return "\n".join(lignes) + "\n"


def spice_tunnel_argv(host: dict, local_port: int, wait=SPICE_TUNNEL_WAIT):
    """ssh qui porte 127.0.0.1:<local_port> du poste vers le proxy SPICE
    du nœud, sur le chemin de ssh_argv (port, rebond, alias).

    « -f » rend la main une fois le transfert en place ; la commande
    distante « sleep » garde le tunnel `wait` secondes, puis ssh ne se
    ferme qu'avec la dernière connexion qui le traverse. Un port local
    déjà pris fait échouer ssh (ExitOnForwardFailure)."""
    argv = ssh_argv(host, f"sleep {int(wait)}")
    transfert = f"127.0.0.1:{int(local_port)}:localhost:{SPICE_PROXY_PORT}"
    return (
        argv[:1] + ["-f", "-o", "ExitOnForwardFailure=yes", "-L", transfert] + argv[1:]
    )


def spice_tunnel_proxy(local_port: int) -> str:
    """Adresse du proxy SPICE à écrire dans le .vv quand le tunnel de
    spice_tunnel_argv() écoute sur `local_port`."""
    return f"http://127.0.0.1:{int(local_port)}"


def remote_viewer_argv(vv_path: str, auto_vendors=None) -> list:
    """argv de remote-viewer pour le fichier .vv, avec les options
    spice-gtk de qemu_usb.virt_viewer_argv : les périphériques des
    vendeurs auto_vendors (les Stream Deck par défaut) passent d'office
    dans la VM, au branchement comme à la connexion. auto_vendors vide :
    aucune option, la sélection reste au menu USB de remote-viewer."""
    from script.todo import qemu_usb as qu

    if auto_vendors is None:
        auto_vendors = (qu.DECK_VENDOR,)
    # virt_viewer_argv rend « virt-viewer -c <uri> [options] <cible> » ;
    # remote-viewer prend les mêmes options spice-gtk, sans « -c ».
    vv = qu.virt_viewer_argv("", vv_path, usbredir=True, auto_vendors=auto_vendors)
    return ["remote-viewer", *vv[3:]]


def status_cmd(vmid: int) -> str:
    return f"qm status {vmid} --verbose"


def guest_ip_cmd(vmid: int) -> str:
    return f"qm guest cmd {vmid} network-get-interfaces"


def console_cmd(vmid: int) -> str:
    """Console série. `qm terminal` demande serial0, que create_cmds pose."""
    return f"qm terminal {vmid}"


def orphan_disks_cmd() -> str:
    """Volumes de disque qui n'appartiennent à aucune VM déclarée.

    Proxmox ne les efface pas tout seul : un « qm destroy » sans « --purge »,
    ou une création interrompue, en laisse. On les LISTE, on n'efface rien
    sans demander.

    « --content images » sur chaque stockage : un stockage répertoire porte
    aussi des sauvegardes, des ISO et des gabarits, et « pvesm list » les
    rend tous. La colonne VMID d'une sauvegarde est celle de la VM
    sauvegardée ; une VM détruite y ferait passer sa sauvegarde pour un
    disque orphelin.

    L'erreur standard reste : le transport la colle APRÈS la sortie, où
    `parse_orphans`, qui ne garde que les lignes « images », ne la lit pas,
    et c'est elle qui dit pourquoi un stockage refuse. Le code rendu est
    celui du dernier « pvesm list », ou celui de « pvesm status » quand
    celui-ci échoue : la boucle tournerait sinon à vide, et rendrait 0. Un
    stockage en panne avant le dernier ne retire de la liste que ses propres
    volumes, qui ne sont donc jamais offerts.
    """
    return (
        "stockages=$(pvesm status --content images) || exit; "
        "for s in $(printf '%s\\n' \"$stockages\" | awk 'NR>1 {print $1}'); "
        'do pvesm list "$s" --content images; done'
    )


def cluster_vms_cmd() -> str:
    """Les VM de TOUTE la grappe, en JSON — la référence de l'orphelinat.

    « qm list » ne voit que les VM du nœud où il tourne, alors qu'un
    stockage partagé porte aussi les disques des VM des autres nœuds.
    « --type vm » rend les VM QEMU, les conteneurs LXC et les gabarits :
    tous ont des volumes. Un nœud seul répond aussi, en grappe d'un nœud.

    L'erreur standard reste : le transport la colle APRÈS la sortie, où
    `parse_cluster_vmids` ne lit plus, et c'est elle qui dit pourquoi un
    « pvesh » refuse — trop ancien pour « --output-format », droits
    insuffisants. Le code de retour reste à lire par l'appelant.
    """
    return "pvesh get /cluster/resources --type vm --output-format json"


def parse_cluster_vmids(text: str):
    """Ensemble des VMID de la grappe, ou None si la sortie ne se lit pas.

    Fermé par défaut : un document qui n'est pas une liste, ou une seule
    entrée sans VMID entier, rend None — jamais un ensemble partiel, qui
    ferait passer pour orphelins les disques des VM omises. Une liste vide
    est une réponse : une grappe sans aucune VM.

    Seul le PREMIER document est lu : le transport colle l'erreur standard
    après la sortie, et une bannière sshd, un avertissement du client ssh
    ou de sudo y suivent le document sans le rendre illisible. Un document
    tronqué, ou précédé d'autre chose, rend None.
    """
    try:
        entrees, _fin = json.JSONDecoder().raw_decode((text or "").lstrip())
    except ValueError:
        return None
    if not isinstance(entrees, list):
        return None
    vmids = set()
    for entree in entrees:
        vmid = entree.get("vmid") if isinstance(entree, dict) else None
        if isinstance(vmid, bool) or not isinstance(vmid, int):
            return None
        vmids.add(vmid)
    return vmids


def parse_cluster_guests(text: str):
    """[(vmid, nom, nœud, pool)] de la grappe, ou None si ça ne se lit pas.

    Même document que `parse_cluster_vmids`, et même appel : la liste de
    grappe porte DÉJÀ le pool de chaque VM, si bien que savoir qui en est le
    maître ne coûte aucun aller-retour de plus.

    Fermé par défaut, pour la même raison qu'à côté : une entrée sans VMID
    entier rend None, jamais une liste partielle — une VM omise passerait
    pour libre. Le nom, le nœud et le pool sont facultatifs et valent « »
    quand la grappe ne les donne pas ; un VMID, lui, est toujours là.
    """
    try:
        entrees, _fin = json.JSONDecoder().raw_decode((text or "").lstrip())
    except ValueError:
        return None
    if not isinstance(entrees, list):
        return None
    lus = []
    for entree in entrees:
        if not isinstance(entree, dict):
            return None
        vmid = entree.get("vmid")
        if isinstance(vmid, bool) or not isinstance(vmid, int):
            return None
        lus.append(
            (
                vmid,
                _texte(entree.get("name")),
                _texte(entree.get("node")),
                _texte(entree.get("pool")),
            )
        )
    return lus


def _texte(valeur) -> str:
    """La valeur si c'est une chaîne, « » sinon : un champ facultatif que la
    grappe rend sous une autre forme ne doit pas devenir « None »."""
    return valeur.strip() if isinstance(valeur, str) else ""


def parse_orphans(text: str, vmids) -> list:
    """[(volid, taille)] des disques de VM dont le VMID n'existe plus.

    Seul le type « images » est retenu, quelle que soit la commande qui a
    produit `text` : ce que rend cette fonction part à « pvesm free », et
    une sauvegarde, un ISO ou un gabarit n'y vont jamais. Une ligne dont
    les colonnes ne tombent pas à leur place est écartée de même.
    """
    connus = {str(v) for v in vmids or ()}
    out = []
    for ligne in (text or "").splitlines():
        parts = ligne.split()
        if len(parts) < 5 or parts[2] != "images":
            continue
        volid, vmid = parts[0], parts[-1]
        if vmid.isdigit() and vmid not in connus:
            try:
                taille = int(parts[3])
            except ValueError:
                taille = 0
            out.append((volid, taille))
    return out


# --------------------------------------------------------------------------- #
# Ballon virtio d'une VM allumée — commandes et lectures, fonctions pures
# --------------------------------------------------------------------------- #
# Proxmox compte en octets dans « status/current » ; la mémoire d'une VM se
# règle en Mio.
MIB = 1024 * 1024

# Sépare les trois sections de la sonde du ballon, qui part en un seul ssh.
BALLOON_MARK = "---ERPLIBRE-BALLOON---"


def _vm_api_path(node, vmid, tail) -> str:
    """Chemin d'API d'une VM ; un nœud vide vaut « localhost ».

    pvesh accepte « localhost » pour le nœud qui l'exécute, et relaie de
    lui-même vers le bon nœud d'une grappe.
    """
    return f"/nodes/{node or 'localhost'}/qemu/{int(vmid)}/{tail}"


def balloon_status_cmd(node, vmid) -> str:
    """État vivant de la VM en JSON, « ballooninfo » si le ballon répond."""
    chemin = shlex.quote(_vm_api_path(node, vmid, "status/current"))
    return f"pvesh get {chemin} --output-format json"


def balloon_probe_cmd(node, vmid) -> str:
    """Sonde du ballon en un aller-retour : état, config vivante, horloge et
    MemAvailable du nœud, séparés par BALLOON_MARK.

    « --current 1 » lit la config EN VIGUEUR, sans les changements en
    attente. L'horloge est celle du NŒUD : « last_update » du pilote invité
    est horodaté par lui, et un décalage avec la machine locale au-delà de
    l'âge maximal d'un relevé ferait paraître chaque relevé périmé.
    """
    config = shlex.quote(_vm_api_path(node, vmid, "config"))
    return (
        f"{balloon_status_cmd(node, vmid)}; echo {BALLOON_MARK}; "
        f"pvesh get {config} --current 1 --output-format json; "
        f"echo {BALLOON_MARK}; date +%s; grep '^MemAvailable:' /proc/meminfo"
    )


def balloon_set_cmd(node, vmid, mib) -> str:
    """Pose la cible du ballon à chaud, par le moniteur QEMU de la VM.

    La commande HMP « balloon » compte en Mo. Elle exige Sys.Modify sur la
    VM, que root@pam (sous sudo) détient. La cible n'est pas écrite dans la
    config : elle se perd à l'arrêt de la VM.
    """
    chemin = shlex.quote(_vm_api_path(node, vmid, "monitor"))
    commande = shlex.quote(f"balloon {int(mib)}")
    return f"pvesh create {chemin} --command {commande}"


def monitor_error(text) -> str:
    """L'erreur que rend la sortie de « pvesh create …/monitor », ou ''.

    L'API « monitor » attrape l'échec de la commande HMP et le rend comme
    résultat, « ERROR: <message> », sans mourir : pvesh l'imprime en texte
    et sort avec 0, une VM arrêtée comprise. Une commande HMP dit aussi ses
    propres refus dans sa sortie, sur une ligne « Error: … ». Un argument
    que HMP ne sait pas lire n'a pas de préfixe : son message est suivi de
    « Try "help <commande>" for more information ». Rend la première ligne
    de l'une ou l'autre forme — pour la dernière, le message qui précède
    l'invitation à l'aide —, débarrassée de ses espaces.
    """
    precedente = ""
    for ligne in (text or "").splitlines():
        brut = ligne.strip()
        if brut.startswith(("ERROR:", "Error:")):
            return brut
        if brut.startswith('Try "help'):
            return precedente or brut
        if brut:
            precedente = brut
    return ""


def _json_dict(text) -> dict:
    """Le dict JSON de `text`, ou {} ; tolère du bruit autour de l'objet."""
    brut = (text or "").strip()
    for essai in (brut, brut[brut.find("{") : brut.rfind("}") + 1]):
        if not essai:
            continue
        try:
            valeur = json.loads(essai)
        except ValueError:
            continue
        if isinstance(valeur, dict):
            return valeur
    return {}


def parse_balloon_probe(text) -> dict:
    """Sortie de balloon_probe_cmd -> {status, config, now, meminfo}.

    `status` et `config` sont des dicts, {} quand la section est absente ou
    illisible ; `now` est l'horloge du nœud en secondes, 0 si absente ;
    `meminfo` le reste de la dernière section. Ne lève jamais.
    """
    sections = (text or "").split(BALLOON_MARK)
    sections += [""] * (3 - len(sections))
    now, reste = 0, []
    for ligne in sections[2].splitlines():
        brut = ligne.strip()
        if not now and brut.isdigit():
            now = int(brut)
        else:
            reste.append(ligne)
    return {
        "status": _json_dict(sections[0]),
        "config": _json_dict(sections[1]),
        "now": now,
        "meminfo": "\n".join(reste),
    }


def memory_mib(value) -> int:
    """Option « memory » de la config -> Mio : 8192, « 8192 » ou
    « current=8192 » ; 0 si illisible."""
    if isinstance(value, int) and not isinstance(value, bool):
        return max(value, 0)
    for morceau in str(value or "").split(","):
        cle, _sep, val = morceau.strip().rpartition("=")
        if cle in ("", "current") and val.strip().isdigit():
            return int(val.strip())
    return 0


def _entier(value) -> int:
    """Entier positif de `value`, 0 si absent ou illisible."""
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


def balloon_view(status, config) -> dict:
    """Vue du ballon d'une VM, tirée de « status/current » et de sa config.

    Rend {running, device, min_mib, auto, max_mib, actual_mib, used_mib,
    stats, conf_mib, features, hotplug, hotplug_block}. `running` exige
    « qmpstatus » à « running » : une VM en pause ne rend pas de mémoire.
    `device` est faux seulement pour « balloon: 0 » : sans l'option, Proxmox
    pose le périphérique. `auto` dit que pvestatd gère la VM — un minimum,
    et « shares » non nul (1000 par défaut).

    `stats` a la forme de parse_dommemstat (KiB, « last_update » en
    secondes) pour que les bornes communes à libvirt s'appliquent telles
    quelles : « usable » vaut actual - (total_mem - free_mem), et la mémoire
    occupée qui s'en déduit est celle que Proxmox affiche lui-même. Sans
    total_mem, free_mem et last_update, seul « actual » y figure.

    `conf_mib` est le « memory » de la config en vigueur, `features` ses
    fonctions à chaud (hotplug_features), `hotplug` dit si un module de
    mémoire s'y branche (memory_hotplug_on) et `hotplug_block` ce qui
    l'interdirait (memory_hotplug_blocker).
    """
    status = status if isinstance(status, dict) else {}
    config = config if isinstance(config, dict) else {}
    info = status.get("ballooninfo")
    info = info if isinstance(info, dict) else {}
    etat = status.get("qmpstatus") or status.get("status")
    minimum = _entier(config.get("balloon"))
    try:
        parts = int(config.get("shares", 1000))
    except (TypeError, ValueError):
        parts = 1000
    max_octets = _entier(info.get("max_mem")) or _entier(status.get("maxmem"))
    actual = _entier(info.get("actual")) or _entier(status.get("balloon"))
    total = _entier(info.get("total_mem"))
    occupe = max(0, total - _entier(info.get("free_mem"))) if total else 0
    stats = {}
    if actual:
        stats["actual"] = actual // 1024
        dernier = _entier(info.get("last_update"))
        if total and "free_mem" in info and dernier:
            stats["usable"] = max(0, actual - occupe) // 1024
            stats["available"] = total // 1024
            stats["last_update"] = dernier
    return {
        "running": etat == "running",
        "device": str(config.get("balloon")) != "0",
        "min_mib": minimum,
        "auto": minimum > 0 and parts != 0,
        "max_mib": max_octets // MIB or memory_mib(config.get("memory")),
        "actual_mib": actual // MIB,
        "used_mib": occupe // MIB,
        "stats": stats,
        "conf_mib": memory_mib(config.get("memory")),
        "features": hotplug_features(config.get("hotplug")),
        "hotplug": memory_hotplug_on(config),
        "hotplug_block": memory_hotplug_blocker(config),
    }


def balloon_actual_mib(json_text):
    """Taille du ballon en Mio, lue dans « status/current » ; None sinon."""
    status = _json_dict(json_text)
    info = status.get("ballooninfo")
    info = info if isinstance(info, dict) else {}
    actual = _entier(info.get("actual")) or _entier(status.get("balloon"))
    return actual // MIB if actual else None


# --------------------------------------------------------------------------- #
# Mémoire branchée à chaud (modules pc-dimm) — fonctions pures
# --------------------------------------------------------------------------- #
# Avec « numa: 1 » et « memory » dans « hotplug », Proxmox démarre la VM sur
# DIMM_STATIC_MIB de RAM fixe et pose le reste en modules pc-dimm :
# DIMM_ROUNDS tours de DIMM_PER_ROUND modules, de DIMM_FIRST_MIB au premier
# tour, la taille doublant à chaque tour (foreach_dimm de qemu-server). Les
# seules RAM possibles sont donc ces totaux : 1024 + k × 512 jusqu'à 17408,
# puis par pas de 1024 jusqu'à 50176, puis de 2048, et ainsi de suite.
DIMM_STATIC_MIB = 1024
DIMM_FIRST_MIB = 512
DIMM_PER_ROUND = 32
DIMM_ROUNDS = 8


def memory_hotplug_on(config) -> bool:
    """Vrai quand la config EN VIGUEUR permet de brancher de la mémoire.

    `config` est le JSON de « config --current 1 » : il faut « numa » à 1,
    entier ou chaîne, et « memory » parmi les fonctions de « hotplug ». Une
    config en attente ne compte pas : Proxmox ne l'applique qu'au prochain
    démarrage, et d'ici là un changement de « memory » reste en attente sans
    rien dire."""
    config = config if isinstance(config, dict) else {}
    return _entier(config.get("numa")) == 1 and "memory" in hotplug_features(
        config.get("hotplug")
    )


def memory_hotplug_blocker(config) -> str:
    """L'entrée de config qui interdit la mémoire à chaud, « clé: valeur »,
    ou ''.

    qemu-server refuse de démarrer une VM qui a la mémoire à chaud et une
    topologie NUMA à la main (« numaN »), ou virtio-fs (« virtiofsN »). Les
    pages énormes (« hugepages ») changent la taille des modules et la RAM
    fixe ; elles sont refusées ici plutôt que modélisées."""
    config = config if isinstance(config, dict) else {}
    for cle in sorted(config):
        if re.fullmatch(r"(numa|virtiofs)\d+", str(cle)):
            return f"{cle}: {config[cle]}"
    if str(config.get("hugepages") or "").strip():
        return f"hugepages: {config['hugepages']}"
    return ""


def dimm_total(mib, up=True) -> int:
    """Le total de modules le plus proche de `mib` (Mio) : le premier qui
    l'atteint si `up`, le dernier qui ne le dépasse pas sinon.

    Jamais sous DIMM_STATIC_MIB, ni au-delà du dernier module du dernier
    tour. Proxmox arrondit de même une VM allumée — vers le haut en
    branchant, vers le bas en débranchant —, mais écrit tel quel le
    « memory » d'une VM arrêtée : une valeur hors de ces totaux l'empêche
    alors de démarrer (« memory size must be aligned »)."""
    want = _entier(mib)
    total = DIMM_STATIC_MIB
    taille = DIMM_FIRST_MIB
    for _tour in range(DIMM_ROUNDS):
        for _module in range(DIMM_PER_ROUND):
            if total >= want:
                return total
            if total + taille > want and not up:
                return total
            total += taille
        taille *= 2
    return total


def memory_set_cmd(node, vmid, mib) -> str:
    """Change « memory » d'une VM, par l'appel SYNCHRONE de l'API (PUT).

    « pvesh set » rend la main quand le changement est fait, avec un code
    non nul et le message de Proxmox en cas d'échec. « pvesh create » (POST)
    lance une tâche et sort avec 0 même quand elle échoue : il ne convient
    pas ici. Sur une VM allumée sans mémoire à chaud, le PUT réussit aussi,
    mais la valeur reste EN ATTENTE : relire la config en vigueur après."""
    chemin = shlex.quote(_vm_api_path(node, vmid, "config"))
    return f"pvesh set {chemin} --memory {int(mib)}"


def memory_revert_cmd(node, vmid) -> str:
    """Efface la valeur de « memory » en attente, sans toucher à celle en
    vigueur. Sans cela, Proxmox l'applique au prochain démarrage."""
    chemin = shlex.quote(_vm_api_path(node, vmid, "config"))
    return f"pvesh create {chemin} --revert memory"


def pending_cmd(node, vmid) -> str:
    """Valeurs en vigueur et en attente de la config, en JSON."""
    chemin = shlex.quote(_vm_api_path(node, vmid, "pending"))
    return f"pvesh get {chemin} --output-format json"


def pending_memory_mib(text) -> int:
    """La valeur de « memory » en attente dans la sortie de pending_cmd, en
    Mio ; 0 sans valeur en attente ou pour une sortie illisible.

    La sortie est une liste d'entrées {key, value, pending, delete} : seule
    une entrée « memory » qui porte « pending » compte."""
    brut = (text or "").strip()
    entrees = None
    for essai in (brut, brut[brut.find("[") : brut.rfind("]") + 1]):
        try:
            entrees = json.loads(essai)
        except ValueError:
            continue
        break
    if not isinstance(entrees, list):
        return 0
    for entree in entrees:
        if isinstance(entree, dict) and entree.get("key") == "memory":
            if "pending" in entree:
                return memory_mib(entree["pending"])
    return 0


def memory_hotplug_enable_cmds(vmid, features, memory_mib=0) -> list:
    """Les deux commandes qui ouvrent la mémoire à chaud à une VM.

    `features` est la liste de hotplug_features de sa config : elle est
    gardée, « memory » ajouté à la fin, et une VM à « hotplug: 0 » ne reçoit
    que « memory ». « qm set » laisse « numa » et « hotplug » en attente sur
    une VM allumée ; « qm reboot » les applique en recréant le processus
    QEMU, ce qu'un redémarrage lancé depuis l'invité ne fait pas.

    `memory_mib` est son « memory » actuel. Avec la mémoire à chaud,
    qemu-server refuse de démarrer une VM sous DIMM_STATIC_MIB ou hors des
    totaux de modules : un « memory » qui n'en est pas un monte alors au
    total suivant (dimm_total) dans le même « qm set », sans quoi
    « qm reboot » arrêterait la VM sans pouvoir la relancer. 0 n'y touche
    pas."""
    liste = [f for f in (features or []) if f != "memory"] + ["memory"]
    pose = f"qm set {int(vmid)} --numa 1 --hotplug {','.join(liste)}"
    actuelle = _entier(memory_mib)
    if actuelle and dimm_total(actuelle, up=True) != actuelle:
        pose += f" --memory {dimm_total(actuelle, up=True)}"
    return [pose, f"qm reboot {int(vmid)}"]
