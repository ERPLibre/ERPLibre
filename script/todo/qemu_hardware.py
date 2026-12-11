#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Ressources matérielles d'une VM libvirt : lecture, et plan de modification.

Le menu d'état de `todo.py` démarre des VM. C'est le seul moment où leur
matériel est modifiable : libvirt refuse de changer vCPU, RAM ou écran d'un
domaine allumé, et l'accélération 3D n'est lue qu'au démarrage de QEMU. Ce
module tient la logique pure de ce moment-là.

- hw_state(xml)  : ce que la VM a aujourd'hui, lu dans son XML.
- hw_plan(...)   : les commandes qui l'amènent à l'état voulu, et RIEN de plus
                   — un plan vide quand rien ne change, et une ligne « skip »
                   expliquée quand une demande n'a pas d'objet.
- build_want(...) / run_hardware_form(...) : le formulaire Textual.
- parse_dommemstat(...) / live_ram_plan(...) : la RAM d'une VM ALLUMÉE,
  déplacée par le ballon virtio entre ~0 et son <memory>, jamais au-delà.
- virtio-mem : un périphérique mémoire branché par blocs au-delà de la RAM
  de démarrage, posé, redimensionné ou retiré VM éteinte par hw_plan, et
  dont live_memory_plan règle la taille demandée VM allumée.

Aucune commande n'est lancée ici : `todo.py` les exécute, sous sudo, et les
affiche avant. Le plan reste donc vérifiable sans hyperviseur.

Deux pièges, appris sur l'hôte :

- « virt-xml --memory N » ne change que <currentMemory>, la cible du ballon.
  Élever la RAM au-delà du maximum exige les deux champs à la fois, sinon la
  VM plafonne en silence à son ancien maximum. Le plan les écrit donc
  toujours ensemble, et garde l'écart entre eux : c'est la marge que le
  ballon peut rendre à chaud.
- « --add-device --graphics type=egl-headless » n'est PAS idempotent : appelé
  deux fois, il pose deux affichages. D'où la lecture de l'état AVANT le plan.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from script.todo.qemu_deploy_form import parse_ram, positive_int

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


# URI système : sous sudo, root y va de lui-même, mais l'expliciter écarte le
# piège documenté dans deploy_qemu.py — un appel non root visant
# qemu:///session, où les domaines du parc n'existent pas.
CONNECT = "qemu:///system"

# Le virtio-gpu est le SEUL modèle qui porte virgl. Poser accel3d sur un qxl
# ou un cirrus est accepté par le schéma et ne fait rien.
GPU_VIDEO_MODEL = "virtio"

# Modes CPU proposés. « host-passthrough » donne les instructions du
# processeur hôte telles quelles — c'est ce qui rend la virtualisation
# IMBRIQUÉE possible dans la VM, et ce que virt-install pose par défaut ;
# « host-model » décrit un modèle équivalent, migrable vers une autre machine.
# Les attributs check/migratable accompagnent le passthrough, comme
# virt-install les écrit : sans eux libvirt vérifie un modèle qu'il n'a pas
# calculé.
CPU_MODES = ("host-passthrough", "host-model")
CPU_EXTRA = {"host-passthrough": ",check=none,migratable=on"}

# « vram » n'est PAS proposé : sur un virtio-gpu, libvirt l'écrit dans le XML
# et QEMU ne le reçoit jamais — vérifié par « virsh domxml-to-native », qui
# ne montre que « max_outputs » (les écrans). Ce serait un bouton sans effet.
# Seul qxl consomme vram, et le parc n'utilise pas qxl.

# Affichages qui donnent un écran à la VM. « egl-headless » n'en est pas un :
# il n'ouvre aucun port et n'existe que pour porter le contexte OpenGL.
SCREEN_TYPES = ("vnc", "spice", "sdl", "desktop")
EGL = "egl-headless"

# Modèle du ballon posé quand un plafond dépasse la RAM. virt-install pose le
# même par défaut (« <memballoon model='virtio'/> ») ; libvirt y ajoute
# lui-même freePageReporting à la définition.
BALLOON_MODEL = "virtio"

# virtio-mem : un périphérique mémoire que l'invité branche et débranche par
# blocs, VM allumée, au-delà de la RAM de démarrage. libvirt l'exige dans une
# cellule NUMA et sous un <maxMemory slots='N'>, et compte sa taille DANS
# <memory> : dès qu'une cellule existe, la RAM de démarrage est la somme des
# cellules, et <memory> n'est plus qu'un total recalculé à la définition.
VIRTIO_MEM_MODEL = "virtio-mem"
# Bloc en KiB : la taille des pages énormes transparentes sur x86_64, le plus
# petit bloc que libvirt accepte (une puissance de deux, au moins elle). La
# taille du périphérique et la taille demandée en sont des multiples.
VIRTIO_MEM_BLOCK_KIB = 2048
# Architectures où le périphérique est proposé ; ailleurs, la machine QEMU
# n'est pas vérifiée et le plan refuse plutôt que de l'essayer.
VIRTIO_MEM_ARCHES = ("x86_64",)

# Marge, en Mio, que le plan à chaud garde de part et d'autre : au-dessus de
# la mémoire occupée de l'invité quand le ballon se gonfle, au-dessus de la
# MemAvailable de l'hôte quand il se dégonfle. Sous elle, l'invité tue des
# processus ou l'hôte se met à échanger.
LIVE_MARGIN_MIB = 512

# Âge maximal, en secondes, d'un relevé du pilote invité. Le ballon ne
# publie « usable » et « available » qu'avec une période de collecte armée ;
# sans elle, ils restent figés sur le dernier rapport, et une mémoire
# occupée lue il y a une heure ne borne plus rien.
LIVE_STATS_MAX_AGE = 30

# « available », la RAM que l'invité se voit (MemTotal), reste sous la RAM
# qu'on lui donne de ce que son noyau garde pour lui : une réserve de l'ordre
# de 1,6 % de la RAM de démarrage (les structures de pages), plus quelques
# dizaines de Mio. Un écart au-delà de la plus grande de ces deux bornes,
# LIVE_LAG_SHARE de la RAM ou LIVE_MARGIN_MIB, ne vient pas de la réserve :
# le rapport décrit la RAM d'avant une hausse.
LIVE_LAG_SHARE = 0.04

# Suivi du ballon après « setmem » : le pilote invité rend la mémoire page
# par page, une réduction de plusieurs Gio prend donc des dizaines de
# secondes, une hausse quelques-unes. L'écran relit « actual » chaque
# BALLOON_POLL_S secondes et s'arrête à la cible (à BALLOON_TOLERANCE_MIB
# près), quand la valeur ne bouge plus depuis BALLOON_STALL_S secondes —
# l'invité ne libère plus rien —, ou après BALLOON_WAIT_MAX_S secondes. Le
# ballon, lui, continue sans l'écran : arrêter de le suivre n'annule rien.
BALLOON_POLL_S = 1
BALLOON_TOLERANCE_MIB = 16
BALLOON_STALL_S = 15
BALLOON_WAIT_MAX_S = 300

# libvirt écrit KiB pour la mémoire, mais le schéma autorise les deux systèmes
# d'unités — KB vaut mille octets, KiB en vaut 1024. On convertit en octets
# d'abord : une table « à peu près » ferait dériver l'affichage de la VM.
_UNIT_BYTES = {
    "b": 1,
    "bytes": 1,
    "kb": 1000,
    "k": 1024,
    "kib": 1024,
    "mb": 1000**2,
    "m": 1024**2,
    "mib": 1024**2,
    "gb": 1000**3,
    "g": 1024**3,
    "gib": 1024**3,
    "tb": 1000**4,
    "t": 1024**4,
    "tib": 1024**4,
}


def _bytes(value, unit) -> int:
    """Taille libvirt (texte, unité) -> octets ; KiB sans unité, 0 illisible."""
    factor = _UNIT_BYTES.get((unit or "KiB").lower(), 1024)
    try:
        return int(float(str(value or "0").strip()) * factor)
    except ValueError:
        return 0


def _mib(node) -> int:
    """Valeur d'un élément mémoire libvirt, en mébioctets."""
    if node is None:
        return 0
    return _bytes(node.text, node.get("unit")) // (1024 * 1024)


def ram_field(mib) -> str:
    """Valeur du champ RAM : « 32G » plutôt que « 32768 ».

    parse_ram relit les deux, mais cinq chiffres ne tiennent pas dans le
    champ : la VM de 32 Go y affichait « 3276 », et un nombre tronqué qu'on
    valide sans regarder rétrécit la machine.
    """
    try:
        mib = int(mib or 0)
    except (TypeError, ValueError):
        return ""
    if mib <= 0:
        return ""
    return f"{mib // 1024}G" if mib % 1024 == 0 else str(mib)


def fmt_mib(mib) -> str:
    """1024 -> « 1 Go », 3072 -> « 3 Go », 1536 -> « 1,5 Go », 512 -> « 512 Mo »."""
    try:
        mib = int(mib)
    except (TypeError, ValueError):
        return "?"
    if mib <= 0:
        return "?"
    if mib % 1024 == 0:
        return f"{mib // 1024} Go"
    if mib > 1024:
        return f"{mib / 1024:.1f}".replace(".", ",") + " Go"
    return f"{mib} Mo"


def vmem_align_down(mib, block_kib=VIRTIO_MEM_BLOCK_KIB) -> int:
    """Mio arrondis au bloc virtio-mem INFÉRIEUR ; 0 sous un bloc.

    libvirt arrondit au-dessus une taille hors bloc, ce qui peut dépasser
    <maxMemory> : une taille de périphérique s'aligne donc vers le bas.
    """
    bloc = max(1, positive_int(block_kib, VIRTIO_MEM_BLOCK_KIB) // 1024)
    try:
        mib = int(mib)
    except (TypeError, ValueError):
        return 0
    return max(0, mib) // bloc * bloc


def vmem_align_up(mib, block_kib=VIRTIO_MEM_BLOCK_KIB) -> int:
    """Mio arrondis au bloc virtio-mem SUPÉRIEUR ; 0 pour 0 ou moins.

    libvirt refuse une taille demandée hors bloc, et virsh ne l'aligne pas :
    une cible à chaud monte au bloc suivant, jamais sous la demande.
    """
    bloc = max(1, positive_int(block_kib, VIRTIO_MEM_BLOCK_KIB) // 1024)
    try:
        mib = int(mib)
    except (TypeError, ValueError):
        return 0
    return -(-max(0, mib) // bloc) * bloc


def _cell_cpus(vcpus) -> str:
    """Liste des vCPU d'une cellule NUMA unique : 1 -> « 0 », 4 -> « 0-3 »."""
    vcpus = positive_int(vcpus, 1)
    return "0" if vcpus <= 1 else f"0-{vcpus - 1}"


def _read_vmem(dev) -> dict:
    """Valeurs d'un <memory model='virtio-mem'> : tailles en Mio, bloc en KiB.

    <current> n'existe que dans le XML VIVANT : c'est ce que l'invité a
    réellement branché. Absent de la définition, il vaut None, pas 0.
    """
    target = dev.find("target")
    if target is None:
        target = ET.Element("target")
    block = target.find("block")
    block_kib = VIRTIO_MEM_BLOCK_KIB
    if block is not None:
        block_kib = (
            _bytes(block.text, block.get("unit")) // 1024
        ) or VIRTIO_MEM_BLOCK_KIB
    current = target.find("current")
    alias = dev.find("alias")
    try:
        node = int((target.findtext("node") or "0").strip())
    except ValueError:
        node = 0
    return {
        "size_mib": _mib(target.find("size")),
        "requested_mib": _mib(target.find("requested")),
        "current_mib": _mib(current) if current is not None else None,
        "block_kib": block_kib,
        "node": node,
        "alias": (alias.get("name") or "") if alias is not None else "",
    }


def hw_state(xml: str, autostart=None) -> dict:
    """État matériel lu dans le XML du domaine.

    `autostart` n'est pas dans le XML — il vit dans un lien symbolique côté
    libvirt — donc l'appelant le passe (via « virsh dominfo »).

    `max_mem_mib` est la RAM de DÉMARRAGE, plafond du ballon : la somme des
    cellules NUMA quand il y en a, sinon <memory> moins la taille des
    périphériques mémoire. libvirt compte ces derniers dans <memory> et,
    avec une cellule, ignore la valeur écrite pour la recalculer. Sans
    cellule ni périphérique, c'est <memory>, comme avant.
    """
    state = {
        "name": "",
        "vcpus": 0,
        "mem_mib": 0,
        "max_mem_mib": 0,
        # <memory> brut, périphériques mémoire compris.
        "total_mem_mib": 0,
        # <currentMemory> brut : une hausse à chaud par virtio-mem l'écrit
        # au-dessus de la RAM de démarrage, que `mem_mib` ne dépasse pas.
        "cur_mem_mib": 0,
        # <maxMemory> et son nombre d'emplacements ; 0 sans l'élément.
        "max_memory_mib": 0,
        "max_memory_slots": 0,
        "numa_cells": 0,
        "numa_mib": 0,
        "arch": "",
        # Périphériques mémoire autres que LE virtio-mem lu dans `vmem`.
        "other_memdevs": 0,
        "vmem": None,
        "video": "",
        "accel3d": False,
        # Device QEMU figé par libvirt (attribut « device » du <model>,
        # depuis libvirt 12.5.0). Vide sur les versions antérieures.
        "video_device": "",
        "egl": False,
        "render": "",
        "screen": False,
        "heads": 1,
        "cpu": "",
        # PREMIÈRE interface seulement : c'est celle que « virt-xml --edit
        # --network » modifie, et une VM du parc n'en a qu'une.
        "net": "",
        "autostart": bool(autostart),
        # Modèle du ballon (« virtio »…) ; vide sans <memballoon> ET avec
        # model='none', qui en tient lieu de refus explicite.
        "balloon": "",
        # Un <memballoon> existe-t-il, quel que soit son modèle ? Un second
        # serait refusé par libvirt : model='none' se modifie en place.
        "balloon_elem": False,
        "free_page_reporting": False,
    }
    try:
        root = ET.fromstring(xml or "")
    except ET.ParseError:
        return state
    state["name"] = (root.findtext("name") or "").strip()
    try:
        state["vcpus"] = int((root.findtext("vcpu") or "0").strip())
    except ValueError:
        state["vcpus"] = 0
    total = _mib(root.find("memory"))
    state["total_mem_mib"] = total
    maxmem = root.find("maxMemory")
    if maxmem is not None:
        state["max_memory_mib"] = _mib(maxmem)
        state["max_memory_slots"] = positive_int(maxmem.get("slots"), 0)
    ostype = root.find("./os/type")
    if ostype is not None:
        state["arch"] = ostype.get("arch") or ""
    cells = root.findall("./cpu/numa/cell")
    state["numa_cells"] = len(cells)
    state["numa_mib"] = sum(
        _bytes(c.get("memory"), c.get("unit")) // (1024 * 1024) for c in cells
    )
    devices_mib = 0
    for dev in root.findall("./devices/memory"):
        devices_mib += _mib(dev.find("./target/size"))
        if dev.get("model") == VIRTIO_MEM_MODEL and state["vmem"] is None:
            state["vmem"] = _read_vmem(dev)
        else:
            state["other_memdevs"] += 1
    if cells:
        boot = state["numa_mib"]
    else:
        boot = total - devices_mib if total > devices_mib else total
    state["max_mem_mib"] = boot
    cur = _mib(root.find("currentMemory")) or boot
    state["cur_mem_mib"] = cur
    state["mem_mib"] = min(cur, boot) if boot else cur
    cpu = root.find("cpu")
    if cpu is not None:
        state["cpu"] = cpu.get("mode") or ""
    balloon = root.find("./devices/memballoon")
    if balloon is not None:
        state["balloon_elem"] = True
        model = balloon.get("model") or ""
        state["balloon"] = "" if model == "none" else model
        state["free_page_reporting"] = balloon.get("freePageReporting") == "on"
    iface = root.find("./devices/interface")
    if iface is not None:
        source = iface.find("source")
        state["net"] = net_token(
            iface.get("type") or "",
            source if source is not None else None,
        )
    model = root.find("./devices/video/model")
    if model is not None:
        state["video"] = model.get("type") or ""
        try:
            state["heads"] = int(model.get("heads") or 1)
        except ValueError:
            state["heads"] = 1
        state["video_device"] = model.get("device") or ""
        accel = model.find("acceleration")
        state["accel3d"] = accel is not None and accel.get("accel3d") == "yes"
    for graphics in root.findall("./devices/graphics"):
        kind = graphics.get("type") or ""
        if kind in SCREEN_TYPES:
            state["screen"] = True
        elif kind == EGL:
            state["egl"] = True
            gl = graphics.find("gl")
            state["render"] = (gl.get("rendernode") or "") if gl is not None else ""
    return state


def pin_defeats_3d(state) -> bool:
    """L'ABI figée annule-t-elle la 3D pourtant demandée ?

    Depuis libvirt 12.5.0, le <model> vidéo porte un attribut « device »
    qui GRAVE le device QEMU retenu — « virtio-vga », « virtio-vga-gl »,
    et leurs équivalents sans VGA. Il existe pour tenir l'ABI de l'invité
    stable d'un démarrage à l'autre, et il l'emporte sur « accel3d ».

    Le mode de défaillance qu'il produit : une VM démarrée une première
    fois sans 3D — parce que le module GL manquait, ou parce que l'option
    n'était pas cochée — garde le device non accéléré. Cocher la 3D
    ensuite écrit « accel3d=yes » et ne change RIEN à ce que QEMU reçoit.
    La définition et la ligne de commande se contredisent alors sans que
    rien ne le signale : seul le suffixe « -gl » du device dit la vérité.
    """
    fige = state.get("video_device") or ""
    return bool(state.get("accel3d")) and bool(fige) and not fige.endswith("-gl")


def net_token(kind: str, source) -> str:
    """Identité du réseau d'une interface : « network:default », « bridge:br0 ».

    Un seul jeton pour comparer, choisir et appliquer : le type et le nom vont
    toujours ensemble — « br0 » ne veut rien dire sans savoir que c'est un
    pont, et libvirt refuse type='network' avec un pont pour source.
    """
    if not kind:
        return ""
    name = ""
    if source is not None:
        name = source.get("network") or source.get("bridge") or source.get("dev") or ""
    return f"{kind}:{name}" if name else kind


def net_label(token: str) -> str:
    """« network:default » -> « default », « bridge:br0 » -> « br0 (pont) ».

    Le réseau libvirt ne porte pas de suffixe : c'est le cas ordinaire, et le
    nommer allongeait le libellé au-delà de la liste déroulante. Seul le pont
    est marqué, parce que c'est lui qui change le comportement de la VM.
    """
    if not token:
        return "—"
    kind, _, name = token.partition(":")
    if kind == "network":
        return name
    if kind == "bridge":
        return f"{name} ({t('bridge')})"
    return token


# Les modes CPU s'affichent en court : la valeur écrite dans le XML reste
# entière, seul le libellé raccourcit.
CPU_LABELS = {"host-passthrough": "passthrough", "host-model": "model"}


def cpu_label(mode: str) -> str:
    return CPU_LABELS.get(mode, mode or "—")


def net_spec(token: str) -> str:
    """Jeton -> argument « --network » de virt-xml.

    UN JETON À DEUX-POINTS NE SE REND PAS BRUT. virt-install lit le premier
    mot comme un TYPE d'interface : « direct:eno1 » produit
    « <interface type="direct:eno1"> », que libvirt refuse. Mesuré contre
    l'outil, sur le pilote d'essai.

    Un jeton SANS deux-points, lui, est déjà un type valide — « user »
    rend « <interface type="user"> » — et se rend donc tel quel.
    """
    kind, sep, name = token.partition(":")
    if kind == "network":
        return f"network={name}"
    if kind == "bridge":
        return f"bridge={name}"
    if kind == "direct":
        # macvtap. « bridge » est le mode qui laisse les VM se parler entre
        # elles ; sans mode explicite libvirt applique « vepa », qui exige
        # un commutateur qui sait se répondre à lui-même et coupe le parc
        # en silence sur un commutateur ordinaire.
        return f"type=direct,source={name},source_mode=bridge"
    if sep:
        raise ValueError(
            f"« {token} » : type d'interface inconnu."
            " Rendu brut, virt-install en ferait un type que libvirt refuse."
        )
    return token


def _virt_xml(name: str, *args) -> list:
    """Commande virt-xml qui ÉCRIT la définition persistante du domaine.

    « --define » explicite : sans lui, virt-xml interroge l'utilisateur quand
    le domaine tourne, et une invite dans un menu piloté par un script bloque
    sans rien dire.
    """
    return ["virt-xml", "--connect", CONNECT, name, "--define", *args]


def hw_plan(state: dict, want: dict, node: str = "") -> list:
    """Commandes menant de `state` à `want`, dans l'ordre.

    Chaque entrée est un dict : {'what': …, 'cmd': [...]} pour ce qui sera
    lancé, {'what': …, 'skip': raison} pour ce qui est demandé mais sans
    objet. Rien à changer -> liste vide, et l'appelant n'exécute rien.
    """
    name = state.get("name") or want.get("name") or ""
    plan = []
    if not name:
        return plan

    vcpus = positive_int(want.get("vcpus"), 0)
    if vcpus and vcpus != state.get("vcpus"):
        # libvirt refuse une cellule NUMA qui nomme plus de vCPU que <vcpu> :
        # une baisse resserre d'abord la cellule. Une hausse passe telle
        # quelle, libvirt donnant les vCPU en plus au nœud 0.
        if state.get("numa_cells") == 1 and vcpus < (state.get("vcpus") or 0):
            plan.append(
                {
                    "what": f"{t('NUMA cell')} 0 : vCPU {_cell_cpus(vcpus)}",
                    "cmd": _virt_xml(
                        name,
                        "--edit",
                        "--cpu",
                        f"numa.cell0.cpus={_cell_cpus(vcpus)}",
                    ),
                }
            )
        plan.append(
            {
                "what": f"vCPU {state.get('vcpus')} → {vcpus}",
                "cmd": _virt_xml(name, "--edit", "--vcpus", str(vcpus)),
            }
        )

    plan += _memory_plan(name, state, want)

    cpu = (want.get("cpu") or "").strip()
    if cpu and cpu != state.get("cpu"):
        plan.append(
            {
                "what": f"CPU {state.get('cpu') or '—'} → {cpu}",
                "cmd": _virt_xml(name, "--edit", "--cpu", cpu + CPU_EXTRA.get(cpu, "")),
            }
        )

    heads = positive_int(want.get("heads"), 0)
    if heads and heads != state.get("heads"):
        if not state.get("video"):
            # « --edit --video » n'a aucun périphérique à modifier : virt-xml
            # sortirait en erreur au milieu du lot.
            plan.append(
                {
                    "what": t("Screens"),
                    "skip": t("this VM has no virtual screen"),
                }
            )
        else:
            plan.append(
                {
                    "what": f"{t('Screens')} {state.get('heads')} → {heads}",
                    "cmd": _virt_xml(name, "--edit", "--video", f"model.heads={heads}"),
                }
            )

    net = (want.get("net") or "").strip()
    if net and net != state.get("net"):
        if not state.get("net"):
            plan.append({"what": t("Network"), "skip": t("this VM has no interface")})
        else:
            plan.append(
                {
                    "what": f"{t('Network')} {net_label(state.get('net'))}"
                    f" → {net_label(net)}",
                    "cmd": _virt_xml(name, "--edit", "--network", net_spec(net)),
                }
            )

    gpu = want.get("gpu")
    if gpu is not None:
        plan += _gpu_plan(name, state, bool(gpu), node)

    auto = want.get("autostart")
    if auto is not None and bool(auto) != bool(state.get("autostart")):
        args = ["virsh", "--connect", CONNECT, "autostart"]
        if not auto:
            args.append("--disable")
        plan.append(
            {
                "what": t("Autostart") + (" : on" if auto else " : off"),
                "cmd": args + [name],
            }
        )
    return plan


def _ram_targets(state: dict, want: dict):
    """RAM et plafond voulus : (actuelle, ancien plafond, RAM, plafond, skip).

    `want["ram"]` est <currentMemory>, `want["max_ram"]` la RAM de
    démarrage. Un plafond absent, ou égal à l'actuel, vaut « n'y touche
    pas » : changer la RAM seule garde alors le plafond, et le relève à la
    RAM quand elle le dépasse. Un plafond CHOISI sous la RAM n'a pas de sens
    — libvirt refuse currentMemory > memory — et rend une ligne « skip ».
    Rend None quand la VM n'a aucune RAM lisible.
    """
    cur = positive_int(state.get("mem_mib"), 0)
    old_max = positive_int(state.get("max_mem_mib"), 0) or cur
    ram = positive_int(want.get("ram"), 0) or cur
    wanted_max = positive_int(want.get("max_ram"), 0)
    if not ram:
        return None
    if wanted_max and wanted_max != old_max:
        if wanted_max < ram:
            return (
                cur,
                old_max,
                ram,
                old_max,
                {
                    "what": f"{t('RAM max')} {fmt_mib(wanted_max)}",
                    "skip": t("below the RAM of the VM") + f" ({fmt_mib(ram)})",
                },
            )
        return cur, old_max, ram, wanted_max, None
    return cur, old_max, ram, max(old_max, ram), None


def _vmem_target(state: dict, want: dict, new_max: int):
    """Action virtio-mem : (« keep »|« add »|« resize »|« remove », Mio, skip).

    `want["hotplug_ram"]` est la RAM la plus haute atteignable VM allumée :
    None n'y touche pas, 0 retire le périphérique. Au-dessus de la RAM de
    démarrage `new_max`, l'écart aligné au bloc inférieur devient la taille
    du périphérique. Le plan ne sait poser qu'UN virtio-mem, dans UNE
    cellule, sur x86_64 : le reste est une ligne « skip » expliquée.

    Un virtio-mem sans cellule NUMA n'est ni redimensionné ni retiré : le
    plan ne sait le toucher qu'à travers la cellule 0, et _numa_memory_plan
    poserait sinon un SECOND périphérique au lieu d'enlever le premier.
    """
    wanted = want.get("hotplug_ram")
    vmem = state.get("vmem")
    if wanted is None:
        return "keep", 0, None
    wanted = positive_int(wanted, 0)
    quoi = f"virtio-mem {fmt_mib(wanted)}"
    if vmem and not state.get("numa_cells"):
        return "keep", 0, {"what": quoi, "skip": t("this VM has no NUMA cell")}
    if not wanted or wanted <= new_max:
        if vmem:
            return "remove", 0, None
        if wanted:
            return (
                "keep",
                0,
                {
                    "what": quoi,
                    "skip": t("not above the RAM max of the VM")
                    + f" ({fmt_mib(new_max)})",
                },
            )
        return "keep", 0, None
    raison = ""
    if (state.get("numa_cells") or 0) > 1:
        raison = t("this VM has several NUMA cells")
    elif state.get("other_memdevs"):
        raison = t("this VM has other memory devices")
    elif state.get("arch") not in VIRTIO_MEM_ARCHES:
        raison = t("virtio-mem is offered for x86_64 VMs only")
    if raison:
        return "keep", 0, {"what": quoi, "skip": raison}
    bloc = (vmem or {}).get("block_kib") or VIRTIO_MEM_BLOCK_KIB
    size = vmem_align_down(wanted - new_max, bloc)
    if not size:
        return (
            "keep",
            0,
            {
                "what": quoi,
                "skip": t("not above the RAM max of the VM") + f" ({fmt_mib(new_max)})",
            },
        )
    if not vmem:
        return "add", size, None
    if size == vmem.get("size_mib"):
        return "keep", size, None
    return "resize", size, None


def _balloon_entry(name: str, state: dict, ram: int, new_max: int) -> list:
    """Le ballon qui retient l'invité sous sa RAM quand le plafond la dépasse.

    Sans lui, l'invité démarre avec tout le plafond. model='none' est un
    élément existant : en ajouter un second serait refusé, on le modifie en
    place.
    """
    if new_max <= ram or state.get("balloon"):
        return []
    action = "--edit" if state.get("balloon_elem") else "--add-device"
    return [
        {
            "what": f"{t('Balloon')} : {BALLOON_MODEL}",
            "cmd": _virt_xml(name, action, "--memballoon", f"model={BALLOON_MODEL}"),
        }
    ]


def _memory_plan(name: str, state: dict, want: dict) -> list:
    """Volet mémoire du plan : RAM, plafond, ballon et virtio-mem.

    Sans cellule NUMA ni changement virtio-mem, une seule commande écrit
    les deux valeurs : « --memory N » seul ne toucherait que
    <currentMemory>. Quand le plafond dépasse la RAM, c'est le ballon qui
    retient l'invité sous la RAM : le plan en pose un s'il manque.

    Avec une cellule, ou pour poser virtio-mem, le plan passe par
    _numa_memory_plan : libvirt n'y lit plus <memory>.
    """
    cibles = _ram_targets(state, want)
    if cibles is None:
        return []
    cur, old_max, ram, new_max, skip = cibles
    if skip:
        return [skip]
    action, size, vskip = _vmem_target(state, want, new_max)
    extra = [vskip] if vskip else []
    if not state.get("numa_cells") and action == "keep":
        plan = _flat_memory_entry(name, cur, old_max, ram, new_max)
        if plan:
            plan += _balloon_entry(name, state, ram, new_max)
        return plan + extra
    return (
        _numa_memory_plan(name, state, want, (cur, old_max, ram, new_max), action, size)
        + extra
    )


def _flat_memory_entry(name, cur, old_max, ram, new_max) -> list:
    """RAM et plafond d'une VM sans cellule NUMA : un seul « --memory »,
    ou rien quand les deux sont inchangés."""
    if ram == cur and new_max == old_max:
        return []
    quoi = []
    if ram != cur:
        quoi.append(f"RAM {fmt_mib(cur)} → {fmt_mib(ram)}")
    if new_max != old_max:
        quoi.append(f"{t('RAM max')} {fmt_mib(old_max)} → {fmt_mib(new_max)}")
    return [
        {
            "what": ", ".join(quoi),
            "cmd": _virt_xml(
                name,
                "--edit",
                "--memory",
                f"memory={new_max},currentMemory={ram}",
            ),
        }
    ]


def _vmem_add_entry(name: str, new_max: int, size: int) -> dict:
    """Pose du périphérique : tout débranché, l'invité démarre sans lui."""
    return {
        "what": f"virtio-mem : — → {fmt_mib(new_max + size)}",
        "cmd": _virt_xml(
            name,
            "--add-device",
            "--memdev",
            f"{VIRTIO_MEM_MODEL},target.node=0,target.size={size}"
            f",target.block={VIRTIO_MEM_BLOCK_KIB},target.requested=0",
        ),
    }


def _numa_memory_plan(name, state, want, cibles, action, size) -> list:
    """Volet mémoire d'une VM à cellule NUMA, ou qui en reçoit une.

    virt-xml n'accepte qu'UNE modification par appel, et chaque définition
    intermédiaire doit rester valide pour libvirt :

    - sans cellule, l'ajout passe par la cellule 0 (la RAM de démarrage),
      puis <maxMemory>, puis le périphérique — un périphérique plus grand
      que <memory> sans cellule est refusé ;
    - avec une cellule, <maxMemory> monte AVANT la cellule (une cellule
      au-dessus de lui est refusée), et <currentMemory> s'écrit APRÈS elle,
      sans quoi libvirt le ramène en silence au total d'alors.

    « --memory memory= » n'y sert plus : libvirt recalcule <memory> comme
    la somme des cellules et des périphériques.
    """
    cur, old_max, ram, new_max = cibles
    vmem = state.get("vmem") or {}
    plan = []
    if not state.get("numa_cells"):
        # Seul « add » arrive ici sans cellule : la VM est encore plate.
        plan += _flat_memory_entry(name, cur, old_max, ram, new_max)
        vcpus = positive_int(want.get("vcpus"), 0) or state.get("vcpus") or 1
        plan.append(
            {
                "what": f"{t('NUMA cell')} 0 : {fmt_mib(new_max)}",
                "cmd": _virt_xml(
                    name,
                    "--edit",
                    "--cpu",
                    f"numa.cell0.id=0,numa.cell0.cpus={_cell_cpus(vcpus)}"
                    f",numa.cell0.memory={new_max},numa.cell0.unit=MiB",
                ),
            }
        )
        plan.append(
            {
                "what": f"maxMemory — → {fmt_mib(new_max + size)}",
                "cmd": _virt_xml(
                    name,
                    "--edit",
                    "--memory",
                    f"maxMemory={new_max + size},maxMemory.slots=1",
                ),
            }
        )
        plan.append(_vmem_add_entry(name, new_max, size))
        return plan + _balloon_entry(name, state, ram, new_max)

    old_size = positive_int(vmem.get("size_mib"), 0)
    new_size = {"keep": old_size, "remove": 0}.get(action, size)
    besoin = new_max + max(old_size, new_size)
    maxmem = positive_int(state.get("max_memory_mib"), 0)
    if (maxmem and besoin > maxmem) or (not maxmem and max(old_size, new_size)):
        arg = f"maxMemory={besoin}"
        if not state.get("max_memory_slots"):
            arg += ",maxMemory.slots=1"
        plan.append(
            {
                "what": "maxMemory "
                + (fmt_mib(maxmem) if maxmem else "—")
                + f" → {fmt_mib(besoin)}",
                "cmd": _virt_xml(name, "--edit", "--memory", arg),
            }
        )
    if new_max != old_max:
        if (state.get("numa_cells") or 0) > 1:
            plan.append(
                {
                    "what": f"{t('RAM max')} {fmt_mib(new_max)}",
                    "skip": t("this VM has several NUMA cells"),
                }
            )
        else:
            plan.append(
                {
                    "what": f"{t('RAM max')} {fmt_mib(old_max)} → {fmt_mib(new_max)}",
                    "cmd": _virt_xml(
                        name,
                        "--edit",
                        "--cpu",
                        f"numa.cell0.memory={new_max},numa.cell0.unit=MiB",
                    ),
                }
            )
    if ram != cur:
        plan.append(
            {
                "what": f"RAM {fmt_mib(cur)} → {fmt_mib(ram)}",
                "cmd": _virt_xml(name, "--edit", "--memory", f"currentMemory={ram}"),
            }
        )
    if action == "add":
        plan.append(_vmem_add_entry(name, new_max, size))
    elif action == "resize":
        arg = f"target.size={size}"
        demande = positive_int(vmem.get("requested_mib"), 0)
        if demande > size:
            # libvirt refuse une taille demandée au-dessus de la taille ;
            # elle s'écrit en KiB bruts, alignée au bloc.
            bloc = vmem.get("block_kib") or VIRTIO_MEM_BLOCK_KIB
            arg += f",target.requested={vmem_align_down(size, bloc) * 1024}"
        # La portée (RAM max plus périphérique) ET la taille : avec une RAM
        # max qui change, une portée égale peut cacher un périphérique
        # rétréci.
        plan.append(
            {
                "what": f"virtio-mem {fmt_mib(old_max + old_size)}"
                f" → {fmt_mib(new_max + size)}"
                f" (+{fmt_mib(old_size)} → +{fmt_mib(size)})",
                "cmd": _virt_xml(
                    name,
                    "--edit",
                    f"model={VIRTIO_MEM_MODEL}",
                    "--memdev",
                    arg,
                ),
            }
        )
    elif action == "remove":
        plan.append(
            {
                "what": t("virtio-mem: removed"),
                "cmd": _virt_xml(
                    name,
                    "--remove-device",
                    "--memdev",
                    f"model={VIRTIO_MEM_MODEL}",
                ),
            }
        )
    return plan + _balloon_entry(name, state, ram, new_max)


def _gpu_plan(name: str, state: dict, gpu: bool, node: str) -> list:
    """Volet 3D du plan : accélération sur l'écran, et contexte GL."""
    plan = []
    if gpu:
        if not state.get("screen"):
            return [
                {
                    "what": t("3D acceleration (host GPU)"),
                    "skip": t("this VM has no virtual screen"),
                }
            ]
        if not node:
            return [
                {
                    "what": t("3D acceleration (host GPU)"),
                    "skip": t("no render node on the host"),
                }
            ]
        if not state.get("accel3d") or state.get("video") != GPU_VIDEO_MODEL:
            plan.append(
                {
                    "what": t("3D acceleration (host GPU)") + " : on",
                    "cmd": _virt_xml(
                        name,
                        "--edit",
                        "--video",
                        f"model.type={GPU_VIDEO_MODEL},model.acceleration.accel3d=on",
                    ),
                }
            )
        if state.get("render") != node:
            if state.get("egl"):
                # Déjà un affichage GL, mais sur un autre nœud : le corriger
                # en place. L'ajouter une seconde fois en poserait DEUX.
                plan.append(
                    {
                        "what": f"{t('Render node')} → {node}",
                        "cmd": _virt_xml(
                            name,
                            "--edit",
                            f"type={EGL}",
                            "--graphics",
                            f"gl.rendernode={node}",
                        ),
                    }
                )
            else:
                plan.append(
                    {
                        "what": f"{t('Render node')} : {node}",
                        "cmd": _virt_xml(
                            name,
                            "--add-device",
                            "--graphics",
                            f"type={EGL},gl.rendernode={node}",
                        ),
                    }
                )
        return plan
    if state.get("accel3d"):
        plan.append(
            {
                "what": t("3D acceleration (host GPU)") + " : off",
                "cmd": _virt_xml(
                    name,
                    "--edit",
                    "--video",
                    f"model.type={state.get('video') or GPU_VIDEO_MODEL}"
                    ",model.acceleration.accel3d=off",
                ),
            }
        )
    if state.get("egl"):
        # Ciblé par type : la console VNC de la VM, elle, doit survivre.
        plan.append(
            {
                "what": t("Render node") + " : —",
                "cmd": _virt_xml(name, "--remove-device", "--graphics", f"type={EGL}"),
            }
        )
    return plan


def build_want(
    state: dict,
    vcpus,
    ram,
    gpu,
    autostart,
    cpu="",
    heads="",
    net="",
    max_ram="",
    hotplug_ram="",
) -> dict:
    """Valeurs de widgets -> intention, en retombant sur l'état actuel.

    Un champ vidé ou illisible ne veut pas dire « zéro vCPU » : il veut dire
    « n'y touche pas ». Sans ce repli, valider le formulaire sans rien saisir
    proposerait de rétrécir la VM à néant.

    `max_ram` (le plafond <memory>) retombe sur le plafond actuel : hw_plan
    lit cette égalité comme « inchangé », et relève alors le plafond à la
    RAM au besoin plutôt que de refuser.

    `hotplug_ram` (la RAM la plus haute atteignable par virtio-mem) vide ou
    illisible vaut None, « n'y touche pas » ; « 0 » vaut 0, qui retire le
    périphérique.
    """
    hotplug = str(hotplug_ram or "").strip()
    if not hotplug:
        hotplug = None
    elif hotplug == "0":
        hotplug = 0
    else:
        hotplug = parse_ram(hotplug) or None
    return {
        "name": state.get("name") or "",
        "vcpus": positive_int(vcpus, state.get("vcpus") or 0),
        "ram": parse_ram(ram) or state.get("mem_mib") or 0,
        "max_ram": parse_ram(max_ram) or state.get("max_mem_mib") or 0,
        "gpu": bool(gpu),
        "autostart": bool(autostart),
        "cpu": (cpu or state.get("cpu") or "").strip(),
        "heads": positive_int(heads, state.get("heads") or 1),
        "net": (net or state.get("net") or "").strip(),
        "hotplug_ram": hotplug,
    }


def hotplug_reach(state: dict, max_ram="") -> int:
    """RAM la plus haute atteignable que garde un champ « RAM à chaud » vide.

    Vide veut dire « garde la TAILLE du périphérique » : la portée suit donc
    la RAM max, celle saisie dans `max_ram` ou, à défaut, l'actuelle. C'est
    la valeur que l'invite affiche entre crochets et que le formulaire
    affiche en indication, pour que les deux disent ce qu'un champ vide
    applique. 0 sans virtio-mem.
    """
    vmem = state.get("vmem") or {}
    size = positive_int(vmem.get("size_mib"), 0)
    if not size:
        return 0
    plafond = parse_ram(max_ram or "") or state.get("max_mem_mib") or 0
    return positive_int(plafond, 0) + size


def gpu_allowed(state: dict, node: str) -> str:
    """'' si la 3D est proposable pour cette VM, sinon la raison du refus."""
    if not node:
        return t("no render node on the host")
    if not state.get("screen"):
        return t("this VM has no virtual screen")
    return ""


def hw_summary(state: dict) -> str:
    """Ligne d'état lisible : « 8 vCPU, 32 Go, 3D on (renderD128) ».

    La RAM porte son plafond quand il la dépasse — « 4 Go (max 16 Go) » —
    et le ballon est toujours nommé : c'est lui qui rend ce plafond
    atteignable à chaud. Un virtio-mem ajoute la RAM la plus haute qu'il
    rend atteignable au-delà.
    """
    ram = fmt_mib(state.get("mem_mib"))
    plafond = positive_int(state.get("max_mem_mib"), 0)
    if plafond > positive_int(state.get("mem_mib"), 0):
        ram += f" (max {fmt_mib(plafond)})"
    bits = [f"{state.get('vcpus') or '?'} vCPU", ram]
    vmem = state.get("vmem")
    if vmem and vmem.get("size_mib"):
        # La RAM la plus haute atteignable à chaud, et ce qui est demandé à
        # l'invité au-delà de la RAM de démarrage.
        marque = f"virtio-mem → {fmt_mib(plafond + vmem['size_mib'])}"
        if vmem.get("requested_mib"):
            marque += f" (+{fmt_mib(vmem['requested_mib'])})"
        bits.append(marque)
    if state.get("balloon"):
        bits.append(f"{t('balloon')} {state['balloon']}")
    else:
        bits.append(t("no balloon"))
    if state.get("accel3d") or state.get("render"):
        node = state.get("render") or "?"
        marque = f"3D {node.rsplit('/', 1)[-1]}"
        # Une VM dont l'ABI est figée sur un device sans GL tourne SANS 3D,
        # quoi que dise « accel3d ». Afficher « 3D » tout court y ferait
        # croire l'inverse, et c'est la ligne sur laquelle on décide.
        if pin_defeats_3d(state):
            marque += f" ⚠ {t('frozen on')} {state['video_device']}"
        bits.append(marque)
    elif state.get("screen"):
        bits.append(t("software rendering"))
    if (state.get("heads") or 1) > 1:
        bits.append(f"{state['heads']} {t('Screens').lower()}")
    if state.get("net"):
        bits.append(net_label(state["net"]))
    # Le mode CPU n'est dit que s'il n'est PAS le passthrough : c'est le défaut
    # du parc, et une ligne de résumé ne doit porter que l'inattendu.
    if state.get("cpu") and state["cpu"] != "host-passthrough":
        bits.append(f"CPU {state['cpu']}")
    return ", ".join(bits)


def parse_dommemstat(text: str) -> dict:
    """Sortie de « virsh dommemstat » -> {champ: valeur entière}.

    Une ligne par champ, « actual 4194304 » ; les tailles sont en KiB,
    « last_update » en secondes depuis l'époque, horloge de l'HÔTE (QEMU
    l'horodate à la réception). Le tiret de « last-update », qu'écrivent
    d'anciens libvirt, devient un souligné : une seule clé à lire.
    """
    stats = {}
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        try:
            stats[parts[0].replace("-", "_")] = int(parts[1])
        except ValueError:
            continue
    return stats


def guest_reports(stats: dict, now=None) -> bool:
    """Le pilote du ballon, DANS l'invité, publie-t-il ses compteurs ?

    « actual » vient de QEMU et existe toujours ; « usable » et « available »
    ne viennent que du pilote invité, et seulement quand une période de
    collecte est armée. `now` (secondes, horloge de l'hôte) fait aussi
    écarter un relevé plus vieux que LIVE_STATS_MAX_AGE : la mémoire occupée
    qu'il annonce ne borne plus rien.
    """
    if "usable" not in stats or "available" not in stats:
        return False
    if now is None:
        return True
    last = stats.get("last_update") or 0
    return bool(last) and now - last <= LIVE_STATS_MAX_AGE


def stats_lag(stats: dict, total_kib=None) -> bool:
    """Le dernier rapport de l'invité précède-t-il le dernier changement ?

    « usable », ce que l'invité peut encore prendre sans échanger, ne
    dépasse jamais la RAM qu'il a : `total_kib`, « actual » par défaut. Au-
    dessus, à BALLOON_TOLERANCE_MIB près, le rapport décrit la RAM d'avant
    le dernier mouvement du ballon, la mémoire occupée qu'on en tirerait
    tombe à zéro et le plancher ne protège plus rien.

    Après une hausse, c'est l'inverse : « available », la RAM que l'invité
    se voit, reste à l'ancienne taille, et la mémoire occupée qu'on en tire
    gonfle de toute la hausse — une baisse légitime est alors refusée sous
    un plancher faux. Un écart à `total` au-delà de LIVE_LAG_SHARE de la RAM
    et de LIVE_MARGIN_MIB le trahit. Le rapport suivant arrive à la période
    de collecte.
    """
    total = stats.get("actual", 0) if total_kib is None else total_kib
    if stats.get("usable", 0) > total + BALLOON_TOLERANCE_MIB * 1024:
        return True
    vue = stats.get("available")
    if not vue:
        return False
    seuil = max(LIVE_MARGIN_MIB * 1024, total * LIVE_LAG_SHARE)
    return total - vue > seuil


def meminfo_available_mib(text: str) -> int:
    """MemAvailable de /proc/meminfo, en Mio ; 0 si absente ou illisible."""
    for line in (text or "").splitlines():
        if line.startswith("MemAvailable:"):
            try:
                return int(line.split()[1]) // 1024
            except (IndexError, ValueError):
                return 0
    return 0


def period_cmd(name: str, seconds: int = 5) -> list:
    """Commande qui arme la collecte du pilote invité, à chaud seulement.

    « --live » : la période ne s'écrit pas dans la définition, elle se perd
    au prochain arrêt du domaine. Rien d'autre n'est modifié.
    """
    return [
        "virsh",
        "--connect",
        CONNECT,
        "dommemstat",
        name,
        "--period",
        str(seconds),
        "--live",
    ]


def balloon_wait_state(want_mib, actual_mib, idle_s, elapsed_s) -> str:
    """Où en est le ballon qui va vers `want_mib` ?

    `actual_mib` est la dernière valeur lue, `idle_s` le temps depuis
    qu'elle a changé, `elapsed_s` le temps depuis « setmem ». Rend « done »
    à la cible, « stalled » quand la valeur ne bouge plus, « timeout » au
    bout du délai, « moving » sinon. La cible l'emporte sur les deux autres.
    """
    if abs(actual_mib - want_mib) <= BALLOON_TOLERANCE_MIB:
        return "done"
    if idle_s >= BALLOON_STALL_S:
        return "stalled"
    if elapsed_s >= BALLOON_WAIT_MAX_S:
        return "timeout"
    return "moving"


def _live_guards(state, stats, want_mib, now=None) -> str:
    """Refus communs aux plans à chaud de libvirt ; '' sans opposition.

    Une VM sans nom lisible, sans ballon, dont le pilote invité ne publie
    pas de compteurs récents, ou une cible illisible : sans les compteurs,
    la mémoire occupée de l'invité n'est pas connue, et rien ne borne une
    baisse.
    """
    if not (state.get("name") or ""):
        return t("Unreadable VM definition.")
    if not state.get("balloon"):
        return t("this VM has no balloon device")
    if not guest_reports(stats, now):
        return t("the guest balloon driver reports no statistics")
    if not positive_int(want_mib, 0):
        return t("unreadable RAM value")
    return ""


def _live_ram_bounds(
    stats, want_mib, max_mib, host_avail_mib, max_hint, now=None
) -> dict:
    """Bornes d'une RAM à chaud, communes à libvirt et à Proxmox.

    `stats` a la forme de parse_dommemstat (KiB, « last_update » en
    secondes), `max_mib` est le plafond que le ballon ne passe pas (0 : non
    borné), `host_avail_mib` la MemAvailable de l'hôte, `max_hint` la fin de
    la raison d'un refus au-dessus du plafond : la façon de le relever
    propre à chaque hyperviseur. Rend {ok, reason, what, warnings}, sans
    commande : l'appelant pose la sienne quand `ok`.

    Refusé, dans cet ordre : sans compteurs du pilote invité ; une cible
    illisible ; au-dessus du plafond ; sous la mémoire occupée de l'invité
    (actual - usable) plus LIVE_MARGIN_MIB ; la taille actuelle ; une hausse
    que la MemAvailable de l'hôte ne couvre pas avec la même marge. Une
    baisse ne regarde pas l'hôte et porte un avertissement.
    """
    out = {"ok": False, "reason": "", "what": "", "warnings": []}
    if not guest_reports(stats, now):
        out["reason"] = t("the guest balloon driver reports no statistics")
        return out
    if stats_lag(stats):
        out["reason"] = t(
            "the guest statistics predate the last change: try again in a few seconds"
        )
        return out
    want = positive_int(want_mib, 0)
    if not want:
        out["reason"] = t("unreadable RAM value")
        return out
    plafond = positive_int(max_mib, 0)
    if plafond and want > plafond:
        out["reason"] = (
            t("above the RAM max of the VM") + f" ({fmt_mib(plafond)}) — " + max_hint
        )
        return out
    actual = positive_int(stats.get("actual"), 0) // 1024
    used = max(0, stats.get("actual", 0) - stats.get("usable", 0)) // 1024
    floor = used + LIVE_MARGIN_MIB
    if want < floor:
        out["reason"] = (
            t("below the memory the guest uses, plus a margin")
            + f" ({fmt_mib(used)} + {LIVE_MARGIN_MIB} Mo)"
        )
        return out
    if want == actual:
        out["reason"] = t("Nothing to change.")
        return out
    if want > actual:
        besoin = want - actual + LIVE_MARGIN_MIB
        if positive_int(host_avail_mib, 0) < besoin:
            out["reason"] = (
                t("the host lacks available memory")
                + f" ({fmt_mib(host_avail_mib)} < {fmt_mib(besoin)})"
            )
            return out
    else:
        out["warnings"].append(
            t("the guest gives memory back gradually: the screen follows it")
        )
    out.update(ok=True, what=f"RAM {fmt_mib(actual)} → {fmt_mib(want)}")
    return out


def live_ram_plan(state, stats, want_mib, host_avail_mib, now=None) -> dict:
    """Plan de la RAM d'une VM ALLUMÉE, déplacée par le ballon.

    `state` vient de hw_state (le plafond <memory> et le ballon), `stats` de
    parse_dommemstat, `want_mib` est la cible, `host_avail_mib` la
    MemAvailable de l'hôte. Rend {ok, reason, what, cmd, warnings} ; `cmd`
    n'existe que si `ok`.

    Le ballon déplace la RAM entre ~0 et le plafond fixé au démarrage,
    jamais au-delà. Refusé : ce que refuse _live_guards, puis tout ce que
    refuse _live_ram_bounds.

    « setmem » reçoit la taille suffixée « M » — des mébioctets pour virsh,
    sans suffixe il compterait en KiB — et « --live --config » : la cible
    vaut tout de suite et survit au prochain démarrage.
    """
    refus = _live_guards(state, stats, want_mib, now)
    if refus:
        return {"ok": False, "reason": refus, "what": "", "warnings": []}
    name = state["name"]
    out = _live_ram_bounds(
        stats,
        want_mib,
        state.get("max_mem_mib"),
        host_avail_mib,
        t("raise the max with the VM shut off (hardware form)"),
        now,
    )
    if out["ok"]:
        out["cmd"] = [
            "virsh",
            "--connect",
            CONNECT,
            "setmem",
            name,
            f"{positive_int(want_mib, 0)}M",
            "--live",
            "--config",
        ]
    return out


def pve_ram_line(view) -> str:
    """La ligne d'état de la RAM d'une VM Proxmox.

    `view` vient de proxmox_deploy.balloon_view. La RAM n'y figure que si
    elle est CONNUE : la taille du ballon rendue par QEMU, ou, sans
    périphérique ballon (« balloon: 0 »), toute la RAM max d'une VM allumée
    — status/current ne porte alors ni « balloon » ni « ballooninfo », et
    pve_memory_plan compte de même. Un périphérique présent dont QEMU ne rend
    pas la taille laisse le ballon dans un état inconnu, peut-être gonflé par
    une cible antérieure ; une VM arrêtée entre la liste et la sonde n'a pas
    de RAM : la ligne n'en affiche aucune plutôt qu'une supposition.

    La mémoire occupée par l'invité ne se lit que par les relevés du pilote
    ballon : sans eux elle est omise, et le refus imprimé ensuite dit
    pourquoi. Le « mem » de status/current n'y supplée pas : c'est la mémoire
    du cgroup de QEMU côté hôte, pas celle de l'invité. « RAM max ? » reste
    possible quand ni status/current ni la config ne la donnent.
    """
    ram = positive_int(view.get("actual_mib"), 0)
    if not view.get("device"):
        ram = positive_int(view.get("max_mib"), 0)
    if not view.get("running"):
        ram = 0
    parties = []
    if ram:
        parties.append(f"RAM {fmt_mib(ram)}")
    parties.append(f"{t('RAM max')} {fmt_mib(view.get('max_mib'))}")
    occupee = positive_int(view.get("used_mib"), 0)
    if occupee:
        parties.append(f"{t('used by the guest, cache included')} {fmt_mib(occupee)}")
    if view.get("min_mib"):
        parties.append(f"{t('RAM min')} {fmt_mib(view['min_mib'])}")
    if view.get("hotplug"):
        parties.append(t("memory hotplug"))
    return " · ".join(parties)


def pve_balloon_refusal(view, vmid, now=None) -> str:
    """Pourquoi la RAM de cette VM Proxmox ne se change pas à chaud, ou ''.

    `view` vient de proxmox_deploy.balloon_view, `now` est l'horloge du
    nœud. Refusé, dans cet ordre : une VM qui ne tourne pas ; sans
    périphérique ballon (« balloon: 0 ») ; une VM que gère l'auto-ballooning
    de pvestatd ; sans relevé récent du pilote invité.

    pvestatd gère une VM qui a un minimum (« balloon » > 0) et des
    « shares » non nuls : toutes les 10 s, il la déplace de 100 Mio au plus
    vers son minimum plus sa part, et réécrit ainsi toute cible posée à la
    main. La raison nomme la sortie, « qm set <vmid> --delete balloon »,
    sans jamais la lancer : retirer le minimum ramène aussitôt la VM à sa
    RAM max, et cette hausse doit tenir sur le nœud.
    """
    if not view.get("running"):
        return t("Not running, RAM left untouched:") + f" {int(vmid)}"
    if not view.get("device"):
        return t("this VM has no balloon device") + " (balloon: 0)"
    if view.get("auto"):
        return (
            t("Proxmox auto-ballooning manages this VM")
            + f" (min {fmt_mib(view.get('min_mib'))}) — "
            + t(
                "pvestatd resets its target every 10 s; to set it by hand,"
                " drop the RAM min (the VM returns to its RAM max at once):"
            )
            + f" qm set {int(vmid)} --delete balloon"
        )
    if not guest_reports(view.get("stats") or {}, now):
        return t("the guest balloon driver reports no statistics")
    return ""


def pve_live_ram_plan(view, node, vmid, want_mib, host_avail_mib, now=None):
    """Plan de la RAM d'une VM Proxmox ALLUMÉE, déplacée par le ballon.

    Mêmes chiffres que live_ram_plan : plancher à la mémoire occupée de
    l'invité plus LIVE_MARGIN_MIB, hausse couverte par la MemAvailable du
    NŒUD avec la même marge, jamais au-delà de la RAM max, que le ballon ne
    passe pas : au-dessus, pve_memory_plan branche des modules de mémoire.
    Rend {ok, reason, what, cmd, warnings} ; `cmd` (une commande distante,
    pour pvesh) n'existe que si `ok`.

    La cible n'est pas gardée par Proxmox : au prochain démarrage, la VM
    repart à son minimum s'il existe, à sa RAM max sinon. Un avertissement
    le dit.
    """
    refus = pve_balloon_refusal(view, vmid, now)
    if refus:
        return {"ok": False, "reason": refus, "what": "", "warnings": []}
    out = _live_ram_bounds(
        view.get("stats") or {},
        want_mib,
        view.get("max_mib"),
        host_avail_mib,
        t("the balloon stops there; above it, memory hotplug takes over"),
        now,
    )
    if out["ok"]:
        from script.proxmox import proxmox_deploy as pve

        out["cmd"] = pve.balloon_set_cmd(node, vmid, positive_int(want_mib, 0))
        out["warnings"].append(
            t("Proxmox does not keep this target: the VM restarts at")
            + " "
            + fmt_mib(view.get("min_mib") or view.get("max_mib"))
        )
    return out


def pve_hotplug_refusal(view, vmid, now=None) -> str:
    """Pourquoi la RAM de cette VM Proxmox ne monte pas par des modules à
    chaud, ou '' : les refus de pve_balloon_refusal qui valent aussi pour
    eux.

    Un module se branche sans ballon ni relevé du pilote invité : seuls
    restent une VM qui ne tourne pas et l'auto-ballooning de pvestatd, qui
    réécrit toute cible du ballon posée après les modules."""
    if not view.get("running") or view.get("auto"):
        return pve_balloon_refusal(view, vmid, now)
    return ""


def pve_memory_plan(view, node, vmid, want_mib, host_avail_mib, now=None):
    """Plan de la RAM d'une VM Proxmox ALLUMÉE, ballon ou modules à chaud.

    Rend {ok, reason, what, cmds, warnings, target_mib, memory_mib} : `cmds`
    (commandes distantes, à lancer dans l'ordre) n'est rempli que si `ok`,
    `target_mib` est la RAM que le ballon doit atteindre, 0 sans ballon à
    suivre, et `memory_mib` le « memory » posé, 0 quand il ne change pas.

    Jusqu'à la RAM max, le plan est celui du ballon, pve_live_ram_plan, avec
    tous les refus de pve_balloon_refusal. Au-dessus, la RAM ne monte que
    par des modules pc-dimm, et seulement vers le HAUT : débrancher les
    modules posés au démarrage échoue et laisse la baisse en attente. Refusé
    alors : ce que refuse pve_hotplug_refusal, une entrée de config qui
    l'interdit (hotplug_block), une VM sans mémoire à chaud (la raison nomme
    les deux commandes qui l'ouvrent, sans les lancer), un nœud dont la
    MemAvailable ne couvre pas le total des modules moins la RAM actuelle,
    plus LIVE_MARGIN_MIB.

    « memory » reçoit le total de modules qui atteint la demande (dimm_total)
    — Proxmox arrondit de même —, et il reste après un redémarrage. Le ballon
    garde ses pages après un ajout de modules : la cible est reposée à la
    demande quand le total la dépasse ou que le ballon est gonflé, faute de
    quoi l'invité ne verrait pas la mémoire ajoutée. Sans ballon — pas de
    périphérique, ou une taille que QEMU ne rend pas faute de pilote dans
    l'invité —, l'invité a toute sa RAM max, et reçoit le total des modules.
    """
    from script.proxmox import proxmox_deploy as pve

    out = {
        "ok": False,
        "reason": "",
        "what": "",
        "cmds": [],
        "warnings": [],
        "target_mib": 0,
        "memory_mib": 0,
    }
    want = positive_int(want_mib, 0)
    plafond = positive_int(view.get("max_mib"), 0)
    if not want or not plafond or want <= plafond:
        plan = pve_live_ram_plan(view, node, vmid, want_mib, host_avail_mib, now)
        out.update(plan)
        out["cmds"] = [out.pop("cmd")] if plan["ok"] else []
        out["target_mib"] = want if plan["ok"] else 0
        return out
    refus = pve_hotplug_refusal(view, vmid, now)
    if refus:
        out["reason"] = refus
        return out
    if view.get("hotplug_block"):
        out["reason"] = (
            t("Proxmox refuses memory hotplug on this VM because of")
            + f" « {view['hotplug_block']} »"
        )
        return out
    if not view.get("hotplug"):
        out["reason"] = (
            t("above the RAM max of the VM")
            + f" ({fmt_mib(plafond)}) — "
            + t(
                "memory hotplug is off for this VM; these commands turn it"
                " on, applied at the next restart:"
            )
            + " "
            + " ; ".join(
                pve.memory_hotplug_enable_cmds(
                    vmid, view.get("features"), view.get("conf_mib")
                )
            )
        )
        return out
    modules = pve.dimm_total(want, up=True)
    lu = positive_int(view.get("actual_mib"), 0)
    ballon = bool(view.get("device") and lu)
    actual = lu if ballon else plafond
    besoin = modules - actual + LIVE_MARGIN_MIB
    if positive_int(host_avail_mib, 0) < besoin:
        out["reason"] = (
            t("the host lacks available memory")
            + f" ({fmt_mib(host_avail_mib)} < {fmt_mib(besoin)})"
        )
        return out
    out["cmds"].append(pve.memory_set_cmd(node, vmid, modules))
    gonfle = actual + BALLOON_TOLERANCE_MIB < plafond
    if ballon and (modules != want or gonfle):
        out["cmds"].append(pve.balloon_set_cmd(node, vmid, want))
    vise = want if ballon else modules
    what = f"RAM {fmt_mib(actual)} → {fmt_mib(vise)}"
    what += f" ({t('RAM max')} {fmt_mib(plafond)} → {fmt_mib(modules)}"
    if modules != want:
        what += ", " + t("rounded up to the memory modules")
    out["what"] = what + ")"
    out["warnings"].append(
        t("the RAM max stays at this size after a restart:") + " " + fmt_mib(modules)
    )
    if len(out["cmds"]) > 1:
        out["warnings"].append(
            t("Proxmox does not keep this target: the VM restarts at")
            + " "
            + fmt_mib(view.get("min_mib") or modules)
        )
    out.update(ok=True, target_mib=want if ballon else 0, memory_mib=modules)
    return out


def guest_ram_mib(actual_mib, boot_mib, vmem_current_mib) -> int:
    """RAM de l'invité, en Mio : le ballon et ce que virtio-mem a branché.

    « actual » au-dessus de la RAM de démarrage (à la tolérance près) prouve
    que QEMU y compte déjà la mémoire virtio-mem branchée : elle est alors
    le total. En dessous, rien ne le prouve, et la part branchée
    `vmem_current_mib` s'y ajoute.
    """
    actual = positive_int(actual_mib, 0)
    boot = positive_int(boot_mib, 0)
    if actual > boot + BALLOON_TOLERANCE_MIB:
        return actual
    return actual + positive_int(vmem_current_mib, 0)


def live_memory_state(live: dict, defined: dict) -> dict:
    """L'état qu'attend live_memory_plan, pour une VM ALLUMÉE.

    `live` et `defined` viennent de hw_state, sur le XML vivant et sur la
    définition (« --inactive »). Rend une copie de `live` où :

    - « max_mem_mib », la RAM de démarrage, plafond du ballon, est la plus
      basse des deux vues non nulles : une définition modifiée VM allumée ne
      vaut qu'au prochain démarrage, et « --config » y écrit aussi la cible ;
    - « vmem » garde ce que la vue vivante a branché et demandé, avec la
      plus petite des deux tailles : la définition borne ce que « --config »
      peut y écrire. Un périphérique absent de l'une ou de l'autre vue vaut
      None, et le plan n'y touche pas.

    Ni `live` ni `defined` ne sont modifiés.
    """
    state = dict(live or {})
    defined = defined or {}
    plafonds = [m for m in (state.get("max_mem_mib"), defined.get("max_mem_mib")) if m]
    if plafonds:
        state["max_mem_mib"] = min(plafonds)
    vivant, defini = state.get("vmem"), defined.get("vmem")
    if vivant and defini:
        state["vmem"] = dict(
            vivant, size_mib=min(vivant["size_mib"], defini["size_mib"])
        )
    else:
        state["vmem"] = None
    return state


def fmt_mib_or_zero(mib) -> str:
    """fmt_mib, mais « 0 » pour rien : un virtio-mem vide n'est pas « ? »."""
    return fmt_mib(mib) if positive_int(mib, 0) else "0"


def live_memory_plan(state, stats, want_mib, host_avail_mib, now=None):
    """Plan de la RAM d'une VM ALLUMÉE, par le ballon puis par virtio-mem.

    Rend {ok, reason, what, cmds, warnings, follow, target_mib} : `cmds`
    est la liste des commandes, dans l'ordre, `follow` dit quoi suivre
    ensuite — « balloon » (« actual » vers `target_mib` Mio) ou « vmem »
    (le <current> du périphérique vers `target_mib`, la taille demandée).

    Sans virtio-mem, ou sous la RAM de démarrage quand rien n'y est ni
    demandé ni branché : le plan du ballon, live_ram_plan, tel quel.

    Au-delà, la RAM de démarrage B (le plafond du ballon) plus la taille
    demandée au périphérique fait la cible. La taille demandée s'aligne au
    bloc SUPÉRIEUR — libvirt refuse une taille hors bloc, virsh ne l'aligne
    pas — et ne dépasse jamais la taille du périphérique, elle-même
    alignée. Mêmes refus que le ballon (mémoire occupée de l'invité plus
    LIVE_MARGIN_MIB, MemAvailable de l'hôte), plus : au-dessus de B plus la
    taille du périphérique, et sous B tant que de la mémoire virtio-mem est
    demandée ou branchée — une cible à B la débranche d'abord, le ballon
    descend ensuite. Rien de demandé, un reste branché d'au plus
    BALLOON_TOLERANCE_MIB compte pour débranché : l'invité garde parfois un
    bloc qu'il ne peut pas libérer, et le suivi s'arrête déjà là. Au-delà,
    le refus nomme ce reste, qu'un redémarrage ne rebranche pas.

    Un ballon gonflé garde ses pages quoi que devienne le périphérique : en
    hausse, il retiendrait la mémoire branchée ; en baisse, l'invité
    finirait sous la cible de tout ce qu'il retient, sous sa mémoire
    occupée peut-être. Le plan le dégonfle donc d'abord, hausse comme
    baisse, par « setmem » à la RAM de démarrage : le ballon ne couvre
    qu'elle — « actual » n'y compte pas la part virtio-mem, et libvirt
    refuse un « setmem » au-dessus. La MemAvailable de l'hôte doit couvrir
    le pic, RAM de démarrage plus la plus grande des parts branchée et
    demandée. « --config » garde <currentMemory> à la RAM de démarrage,
    qu'un démarrage suivant ne regonfle pas.

    « update-memory-device » ne nomme pas d'alias : avec « --config »,
    virsh lit la définition, qui n'en a pas, et le plan ne pose jamais plus
    d'un virtio-mem. Il part en deux appels, « --live » puis « --config » :
    réunis, virsh compare le périphérique de la définition, sans adresse, à
    celui de la VM, dont QEMU a fixé l'adresse au démarrage, et libvirt
    refuse (« cannot modify memory address »).
    """
    vmem = state.get("vmem") or {}
    boot = positive_int(state.get("max_mem_mib"), 0)
    want = positive_int(want_mib, 0)
    demande = positive_int(vmem.get("requested_mib"), 0)
    branche = positive_int(vmem.get("current_mib"), 0)
    debranche = not demande and branche <= BALLOON_TOLERANCE_MIB
    if not vmem or (want <= boot and debranche):
        plan = live_ram_plan(state, stats, want_mib, host_avail_mib, now)
        return {
            "ok": plan["ok"],
            "reason": plan["reason"],
            "what": plan["what"],
            "warnings": plan["warnings"],
            "cmds": [plan["cmd"]] if plan.get("cmd") else [],
            "follow": "balloon",
            "target_mib": want,
        }
    name = state.get("name") or ""
    out = {
        "ok": False,
        "reason": "",
        "what": "",
        "warnings": [],
        "cmds": [],
        "follow": "vmem",
        "target_mib": 0,
    }
    out["reason"] = _live_guards(state, stats, want_mib, now)
    if out["reason"]:
        return out
    taille = positive_int(vmem.get("size_mib"), 0)
    bloc = vmem.get("block_kib") or VIRTIO_MEM_BLOCK_KIB
    if want > boot + taille:
        out["reason"] = (
            t("above the virtio-mem ceiling of the VM")
            + f" ({fmt_mib(boot + taille)}) — "
            + t("raise it with the VM shut off (hardware form)")
        )
        return out
    if want < boot and not demande:
        out["reason"] = (
            t("the guest still holds virtio-mem memory it cannot unplug")
            + f" ({fmt_mib(branche)}) — "
            + t("wait for it, or restart the VM")
        )
        return out
    if want < boot:
        out["reason"] = (
            t("below the boot RAM while virtio-mem memory is plugged")
            + f" ({fmt_mib(boot)}) — "
            + t("first bring the RAM to it")
        )
        return out
    req = min(vmem_align_up(want - boot, bloc), vmem_align_down(taille, bloc))
    cible = boot + req
    actual = positive_int(stats.get("actual"), 0) // 1024
    total = guest_ram_mib(actual, boot, branche)
    if stats_lag(stats, total * 1024):
        out["reason"] = t(
            "the guest statistics predate the last change: try again in a few seconds"
        )
        return out
    used = max(0, total - positive_int(stats.get("usable"), 0) // 1024)
    if want < used + LIVE_MARGIN_MIB:
        out["reason"] = (
            t("below the memory the guest uses, plus a margin")
            + f" ({fmt_mib(used)} + {LIVE_MARGIN_MIB} Mo)"
        )
        return out
    if req == demande and abs(total - cible) <= BALLOON_TOLERANCE_MIB:
        out["reason"] = t("Nothing to change.")
        return out
    # « actual » sous la RAM de démarrage : le ballon retient des pages. Le
    # dégonfler mène l'invité à `pic` avant que le périphérique ne bouge.
    degonfle = actual + BALLOON_TOLERANCE_MIB < boot
    pic = boot + max(req, branche) if degonfle else cible
    if pic > total:
        besoin = pic - total + LIVE_MARGIN_MIB
        if positive_int(host_avail_mib, 0) < besoin:
            out["reason"] = (
                t("the host lacks available memory")
                + f" ({fmt_mib(host_avail_mib)} < {fmt_mib(besoin)})"
            )
            return out
    if req < branche:
        out["warnings"].append(
            t("the guest unplugs only the memory blocks it can free: it may stop short")
        )
    if degonfle:
        # « setmem » vise la RAM de démarrage, pas la cible : l'avertissement
        # dit pourquoi la commande montrée porte une autre taille.
        out["warnings"].append(t("the balloon is deflated first"))
        out["cmds"].append(
            [
                "virsh",
                "--connect",
                CONNECT,
                "setmem",
                name,
                f"{boot}M",
                "--live",
                "--config",
            ]
        )
    for portee in ("--live", "--config"):
        out["cmds"].append(
            [
                "virsh",
                "--connect",
                CONNECT,
                "update-memory-device",
                name,
                "--requested-size",
                f"{req}M",
                portee,
            ]
        )
    out.update(
        ok=True,
        what=f"RAM {fmt_mib(total)} → {fmt_mib(cible)}"
        f" (virtio-mem {fmt_mib_or_zero(demande)} → {fmt_mib_or_zero(req)})",
        target_mib=req,
    )
    return out


def cpu_choices(states) -> list:
    """Modes CPU à proposer, le mode courant compris s'il sort de la liste.

    Une VM en mode « custom » ne doit pas voir son réglage disparaître d'une
    liste qui l'ignore : la liste déroulante afficherait alors un autre mode
    que le sien, et valider le formulaire le changerait sans le dire.
    """
    modes = list(CPU_MODES)
    for state in states or ():
        mode = (state or {}).get("cpu")
        if mode and mode not in modes:
            modes.append(mode)
    return modes


def net_choices(states, nets=None) -> list:
    """[(jeton, libellé)] des réseaux proposables, courants inclus."""
    tokens = []
    for token in list(nets or ()):
        if token and token not in tokens:
            tokens.append(token)
    for state in states or ():
        token = (state or {}).get("net")
        if token and token not in tokens:
            tokens.append(token)
    return [(tok, net_label(tok)) for tok in tokens]


def run_hardware_form(rows, node: str = "", nets=None, run_app: bool = True):
    """Formulaire d'ajustement matériel. Renvoie {nom: intention} ou None.

    `rows` est une liste d'états (hw_state), `nets` les réseaux que l'hôte
    peut offrir. `run_app=False` renvoie l'instance sans la lancer — c'est
    ainsi que les tests l'inspectent.
    """
    from textual.app import App, ComposeResult
    from textual.containers import Horizontal, VerticalScroll
    from textual.widgets import (
        Button,
        Checkbox,
        Footer,
        Header,
        Input,
        Select,
        Static,
    )

    states = [dict(r) for r in rows if r]
    cpus = cpu_choices(states)
    reseaux = net_choices(states, nets)

    class HardwareForm(App):
        TITLE = t("VM hardware")
        # L'intention se lit SUR l'instance, pas dans une fermeture : c'est
        # ainsi que les tests montent le formulaire et vérifient ce qu'il
        # rend, sans passer par un terminal.
        want = None
        CSS = """
        #rows { height: 1fr; }
        #host { padding: 0 1; }
        .vm { padding: 1 1 0 1; text-style: bold; }
        .row { height: auto; padding: 0 1; }
        .lbl { width: 7; height: 3; content-align: right middle; }
        .num { width: 10; }
        /* « auto » plutôt qu'une largeur fixe : le libellé traduit change de
           longueur, et une case tronquée ne dit plus ce qu'elle coche. */
        .cb3d { width: auto; margin: 0 2 0 1; }
        .cbauto { width: auto; }
        .warn { padding: 0 3; }
        .sel { width: 22; }
        /* Le réseau porte un suffixe (« br0 (pont) ») : deux colonnes de plus
           que le mode CPU, qui s'affiche en un mot. */
        .selnet { width: 24; }
        .lbl2 { width: 8; height: 3; content-align: right middle; }
        /* 8 et pas 5 : sous cette largeur, Textual dessine le cadre du champ
           mais PAS son contenu — la valeur devient invisible, ce qui est pire
           qu'une troncature (on valide un champ qu'on croit vide). */
        .heads { width: 8; }
        /* « RAM max » tient en neuf colonnes dans les deux langues. */
        .lbl3 { width: 9; height: 3; content-align: right middle; }
        /* « RAM à chaud » : douze colonnes. */
        .lbl4 { width: 12; height: 3; content-align: right middle; }
        .hint { width: 1fr; height: 3; content-align: left middle; }
        #bar { height: auto; padding: 1; }
        """
        BINDINGS = [
            ("ctrl+s", "apply", t("Apply")),
            ("escape", "quit", t("Cancel")),
        ]

        def compose(self) -> ComposeResult:
            yield Header()
            head = t("Host GPU:") + " "
            head += node if node else t("none (software rendering)")
            yield Static(head, id="host")
            with VerticalScroll(id="rows"):
                for i, st in enumerate(states):
                    reason = gpu_allowed(st, node)
                    # Le nom sur SA ligne, avec l'état actuel : les noms du
                    # parc font trente caractères, en colonne ils seraient
                    # tronqués — et c'est le nom qui dit quelle VM on règle.
                    yield Static(
                        f"{st.get('name', '')} — {hw_summary(st)}",
                        classes="vm",
                    )
                    with Horizontal(classes="row"):
                        yield Static("vCPU", classes="lbl")
                        yield Input(
                            value=str(st.get("vcpus") or ""),
                            id=f"vcpus{i}",
                            classes="num",
                        )
                        yield Static("RAM", classes="lbl")
                        yield Input(
                            value=ram_field(st.get("mem_mib")),
                            id=f"ram{i}",
                            classes="num",
                            placeholder="Mo ou G",
                        )
                        yield Checkbox(
                            t("3D"),
                            value=bool(st.get("accel3d")),
                            id=f"gpu{i}",
                            disabled=bool(reason),
                            classes="cb3d",
                        )
                        yield Checkbox(
                            t("Autostart"),
                            value=bool(st.get("autostart")),
                            id=f"auto{i}",
                            classes="cbauto",
                        )
                    with Horizontal(classes="row"):
                        yield Static("CPU", classes="lbl2")
                        yield Select(
                            [(cpu_label(m), m) for m in cpus],
                            value=st.get("cpu") or cpus[0],
                            allow_blank=False,
                            id=f"cpu{i}",
                            classes="sel",
                        )
                        yield Static(t("Screens"), classes="lbl2")
                        yield Input(
                            value=str(st.get("heads") or 1),
                            id=f"heads{i}",
                            classes="heads",
                        )
                        if reseaux:
                            yield Static(t("Network"), classes="lbl2")
                            yield Select(
                                [(lab, tok) for tok, lab in reseaux],
                                value=st.get("net") or reseaux[0][0],
                                allow_blank=False,
                                id=f"net{i}",
                                classes="selnet",
                            )
                    # Le plafond <memory> sur sa propre rangée : la RAM
                    # (<currentMemory>) peut y monter à chaud par le ballon.
                    with Horizontal(classes="row"):
                        yield Static(t("RAM max"), classes="lbl3")
                        yield Input(
                            value=ram_field(st.get("max_mem_mib")),
                            id=f"maxram{i}",
                            classes="num",
                            placeholder="Mo ou G",
                        )
                        yield Static(
                            t("balloon: the guest reserves ~1.6% of the max"),
                            classes="hint",
                        )
                    # La RAM la plus haute atteignable VM allumée, par
                    # virtio-mem. Le champ part VIDE — vide garde la taille
                    # du périphérique, comme l'invite console — et son
                    # indication dit la portée que ce vide garde.
                    with Horizontal(classes="row"):
                        yield Static(t("RAM hotplug"), classes="lbl4")
                        yield Input(
                            value="",
                            id=f"hotram{i}",
                            classes="num",
                            placeholder=ram_field(hotplug_reach(st)) or "Mo ou G",
                        )
                        yield Static(
                            t(
                                "virtio-mem: the most RAM reachable live;"
                                " empty keeps the device, 0 removes it"
                            ),
                            classes="hint",
                        )
                    if reason:
                        yield Static(f"⚠ {reason}", classes="warn")
            with Horizontal(id="bar"):
                yield Button(t("Apply"), variant="primary", id="apply")
                yield Button(t("Cancel"), id="cancel")
            yield Footer()

        def action_apply(self) -> None:
            want = {}
            for i, st in enumerate(states):
                net = st.get("net") or ""
                if reseaux:
                    net = self.query_one(f"#net{i}", Select).value or net
                want[st.get("name", "")] = build_want(
                    st,
                    self.query_one(f"#vcpus{i}", Input).value,
                    self.query_one(f"#ram{i}", Input).value,
                    self.query_one(f"#gpu{i}", Checkbox).value,
                    self.query_one(f"#auto{i}", Checkbox).value,
                    cpu=self.query_one(f"#cpu{i}", Select).value or "",
                    heads=self.query_one(f"#heads{i}", Input).value,
                    net=net,
                    max_ram=self.query_one(f"#maxram{i}", Input).value,
                    hotplug_ram=self.query_one(f"#hotram{i}", Input).value,
                )
            self.want = want
            self.exit()

        def on_input_changed(self, event) -> None:
            # La RAM max déplace la portée qu'un champ « RAM à chaud » vide
            # garde : son indication suit la saisie.
            ident = event.input.id or ""
            if not ident.startswith("maxram"):
                return
            i = int(ident[len("maxram") :])
            portee = ram_field(hotplug_reach(states[i], event.value))
            if portee:
                self.query_one(f"#hotram{i}", Input).placeholder = portee

        def on_button_pressed(self, event) -> None:
            if event.button.id == "apply":
                self.action_apply()
            else:
                self.exit()

    app = HardwareForm()
    if not run_app:
        return app
    app.run()
    return app.want
