#!/usr/bin/env python3
"""Déploiement rapide de VM Linux (Ubuntu/Debian/Fedora) via cloud-image + qemu-img + cloud-init + virt-install.

Choisissez la distribution avec --distro (ubuntu par défaut, debian, fedora)
et la version avec --version. « --list-images » affiche tout le catalogue et
les specs minimales. Reprend le workflow des notes :
  1. Télécharge l'image cloud (si absente du cache -> pas de double téléchargement).
  2. Convertit/copie l'image en un qcow2 de travail dédié à la VM.
  3. Redimensionne le disque virtuel.
  4. Génère user-data / meta-data et construit le seed.iso (cidata).
  5. Lance virt-install en important le disque + le seed en CD-ROM.

Exemples
--------
    # Le plus simple : image téléchargée automatiquement (chemin déduit de
    # --distro/--version, mis en cache dans /var/lib/libvirt/images/iso) et
    # outils manquants installés après confirmation.
    ./script/qemu/deploy_qemu.py --name test-vm --version 24.04 \\
        --ssh-key ~/.ssh/id_ed25519.pub

    # Debian 12 / Fedora 44 (mêmes options, --distro change la source d'image)
    ./script/qemu/deploy_qemu.py --distro debian --version 12 \\
        --name deb12 --ssh-key ~/.ssh/id_ed25519.pub
    ./script/qemu/deploy_qemu.py --distro fedora --version 44 \\
        --name fed44 --ssh-key ~/.ssh/id_ed25519.pub

    # Voir tout le catalogue (distros, versions, specs minimales)
    ./script/qemu/deploy_qemu.py --list-images

    # Télécharger (et vérifier) une image, sans créer de VM
    ./script/qemu/deploy_qemu.py --download-only --version 24.04 --verify

    # Déploiement minimal en fournissant explicitement le chemin d'image
    ./qemu-deploy.py /var/lib/libvirt/images/iso/noble.img \\
        --name test-vm --ssh-key ~/.ssh/id_ed25519.pub

    # Reproduction fidèle des notes (8 Go RAM, 8 vCPU, mot de passe demandé)
    ./qemu-deploy.py /var/lib/libvirt/images/iso/noble.img \\
        --name test-vm --memory 8192 --vcpus 8 --disk-size 120G --ask-password

    # Voir ce qui serait fait, sans rien exécuter
    ./qemu-deploy.py /var/lib/libvirt/images/iso/noble.img --name test-vm --dry-run

    ./script/qemu/deploy_qemu.py /var/lib/libvirt/images/iso/noble.img --name test-vm --memory 8192 --vcpus 8 --disk-size 120G --ask-password --force
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import fcntl
import getpass
import grp
import gzip
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import pwd
import re
import secrets
import shlex
import shutil
import signal
import socket
import ssl
import stat as stat_mod
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import urllib.error
import urllib.request
import warnings
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

# --------------------------------------------------------------------------- #
# Registre des distributions : version -> (code, --osinfo, RAM min Mo, disque).
# Le « code » est le nom de code (Ubuntu/Debian) ou le numéro de release
# (Fedora). RAM/disque minimaux proviennent de libosinfo (osinfo-db) : ce sont
# les seuils sous lesquels virt-install avertit. Ils servent de valeurs PAR
# DÉFAUT — la VM démarre au plus juste sans gaspiller la RAM de l'hôte.
# --codename / --osinfo / --memory / --disk-size surchargent au besoin.
# --------------------------------------------------------------------------- #
# NB : les versions intermédiaires (non-LTS) sont RETIRÉES du miroir
# cloud-images une fois EOL (leur /current/ renvoie 404). On ne garde donc
# que les LTS + les intermédiaires encore publiées. À réviser au fil du temps.
# Disque MINIMUM = 20G partout : un ERPLibre + Odoo installé occupe ~11G, et
# l'installation (caches pip, sync repo, sources Odoo) en consomme plus en
# transitoire. Un VM à 10G tombait « Poetry installation error » (disque
# plein). Le qcow2 est CREUX (sparse) : une taille virtuelle plus grande ne
# consomme rien tant qu'elle n'est pas remplie -> 20G sans surcoût réel.
#
# 20.04 et 22.04 ne sont plus proposées : leur chaîne d'outils ne suffit plus à
# ERPLibre. Le mur le plus net est pikepdf, qui réclame qpdf >= 12.2, lui-même
# en C++20 — focal livre GCC 9. S'y ajoutaient Python 3.8 à l'amorçage, node 10,
# cargo 0.67 et OpenSSL 1.1.1. Chacun avait son contournement ; l'accumulation,
# non.
UBUNTU_VERSIONS: dict[str, tuple[str, str, int, str]] = {
    "24.04": ("noble", "ubuntu24.04", 3072, "20G"),
    "25.10": ("questing", "ubuntu25.10", 3072, "20G"),
    "26.04": ("resolute", "ubuntu26.04", 3072, "20G"),
}
DEBIAN_VERSIONS: dict[str, tuple[str, str, int, str]] = {
    "12": ("bookworm", "debian12", 1024, "20G"),
    "13": ("trixie", "debian13", 1024, "20G"),
}
# Fedora : les versions encore maintenues. Une version en fin de vie quitte
# releases/ pour archive/ sur le serveur maître, et resolve_fedora_url ne lit
# que releases/ : la garder au catalogue la rendrait introuvable.
# osinfo : un id absent d'un osinfo-db plus ancien (« fedora45 ») replie sur le
# dernier id connu de cette table, d'où l'ordre croissant, puis sur
# « fedora-unknown » quand la base n'en connaît aucun.
FEDORA_VERSIONS: dict[str, tuple[str, str, int, str]] = {
    "44": ("44", "fedora44", 2048, "20G"),
    "45": ("45", "fedora45", 2048, "20G"),
}
# Dérivés RHEL. Le second champ est l'identifiant libosinfo : « almalinux9 » et
# « almalinux10 » figurent dans osinfo-db, « rocky10 » n'y est pas encore sur
# les hôtes 24.04 — osinfo_arg() replie alors sur une valeur connue.
# RAM : libosinfo demande 1,5 Gio en x86_64 ; on retient 2048 comme Fedora.
ALMALINUX_VERSIONS: dict[str, tuple[str, str, int, str]] = {
    "9": ("9", "almalinux9", 2048, "20G"),
    "10": ("10", "almalinux10", 2048, "20G"),
}
ROCKY_VERSIONS: dict[str, tuple[str, str, int, str]] = {
    "9": ("9", "rocky9", 2048, "20G"),
    "10": ("10", "rocky10", 2048, "20G"),
}
# openSUSE, deux produits distincts et pas deux versions du même.
#   Leap       NUMÉROTÉ, base SLE, ~2 ans de support. C'est le défaut, et le
#              seul des deux à proposer pour une installation qui doit durer.
#   Tumbleweed ROLLING, sans numéro. Gardé comme banc d'essai des ruptures à
#              venir, pas comme cible. Sa dérive d'instantanés est réelle : deux
#              VM déployées le même jour ont vu git-daemon 2.54 sur s390x et
#              2.55 sur amd64, et l'image livrée est toujours en retard sur les
#              dépôts, d'où le « zypper dup » obligatoire avant toute install.
#
# Les deux dépassent le seuil qpdf de pikepdf : aucune compilation de qpdf, ce
# qui change tout sous émulation s390x.
#
# osinfo : « opensuse16.0 » n'est pas encore dans osinfo-db, qui s'arrête à
# 15.6. osinfo_arg() replie sur le DERNIER id connu de la table — d'où l'ordre,
# Tumbleweed en second servant de repli à Leap.
OPENSUSE_VERSIONS: dict[str, tuple[str, str, int, str]] = {
    "16.0": ("16.0", "opensuse16.0", 2048, "20G"),
    "tumbleweed": ("tumbleweed", "opensusetumbleweed", 2048, "20G"),
}
# Arch est en rolling release : une seule « version » (latest).
ARCH_VERSIONS: dict[str, tuple[str, str, int, str]] = {
    "latest": ("latest", "archlinux", 1024, "20G"),
}

# Proxmox VE ne publie AUCUNE image cloud : son ISO est un installateur, et la
# voie que l'amont documente pour tout le reste est « Proxmox VE sur Debian ».
# La base est donc l'image cloud Debian, que les paquets pve transforment en
# hyperviseur. Le numéro est celui de PROXMOX, pas de Debian : PVE 9 = trixie.
#
# arm64 est officiel depuis PVE 9 — vérifié dans le dépôt amont, dont le
# Release de trixie annonce « amd64 arm64 » et dont l'index arm64 sert bien
# proxmox-ve. bookworm (PVE 8), lui, est amd64 seulement : d'où une seule
# version au catalogue, celle qui couvre les deux architectures.
#
# s390x n'y figure pas et n'y figurera pas par cette voie : l'index
# « binary-s390x » du dépôt répond 404. Ce n'est pas une difficulté, c'est une
# absence — et ARCH_DISTRO_SUPPORT la dit à la place d'un échec au montage.
#
# RAM/disque : 4 Gio et 32 Go, pas les 1 Gio/20 Go de Debian. Proxmox demande
# 2 Gio pour lui seul, et l'installation télécharge son propre noyau ; 20 Go ne
# laisseraient pas la place d'une seule VM invitée.
PROXMOX_VERSIONS: dict[str, tuple[str, str, int, str]] = {
    "9": ("trixie", "debian13", 4096, "32G"),
}

# Version Debian dont l'image sert de base à chaque version de Proxmox.
PROXMOX_DEBIAN_BASE: dict[str, str] = {"9": "13"}

# distro -> (table des versions, version par défaut).
# NixOS ne publie AUCUNE image cloud : sa page de téléchargement offre des ISO,
# des AMI Amazon et Docker, rien d'autre. L'image vient donc d'un tiers qui la
# reconstruit depuis nixpkgs — d'où le TAG épinglé et la somme figée plus bas,
# et d'où image_source_note(), qui le dit à l'écran avant de déployer.
#
# 40 Go et 2 Go de RAM là où Arch demande 20 et 1 : le store Nix garde chaque
# génération du système et ne se purge qu'à la main (nix-collect-garbage).
NIXOS_VERSIONS: dict[str, tuple[str, str, int, str]] = {
    "25.11": ("25.11", "nixos-25.11", 2048, "40G"),
}

DISTROS: dict[str, tuple[dict[str, tuple[str, str, int, str]], str]] = {
    "ubuntu": (UBUNTU_VERSIONS, "24.04"),
    "debian": (DEBIAN_VERSIONS, "12"),
    "fedora": (FEDORA_VERSIONS, "44"),
    "almalinux": (ALMALINUX_VERSIONS, "9"),
    "rocky": (ROCKY_VERSIONS, "10"),
    "opensuse": (OPENSUSE_VERSIONS, "16.0"),
    "arch": (ARCH_VERSIONS, "latest"),
    "nixos": (NIXOS_VERSIONS, "25.11"),
    "proxmox": (PROXMOX_VERSIONS, "9"),
}

# Traduction de l'arch générique (amd64/arm64) vers le nom propre à la distro.
# s390x s'écrit « s390x » partout (identité), donc aucune entrée n'est requise.
ARCH_ALIASES: dict[str, dict[str, str]] = {
    "fedora": {"amd64": "x86_64", "arm64": "aarch64"},
    "almalinux": {"amd64": "x86_64", "arm64": "aarch64"},
    "rocky": {"amd64": "x86_64", "arm64": "aarch64"},
    "opensuse": {"amd64": "x86_64", "arm64": "aarch64"},
    "arch": {"amd64": "x86_64", "arm64": "aarch64"},
}

# Architectures non-x86 nécessitant une machine/un amorçage spécifiques (voir
# virt_install). Émulées en TCG (pas de KVM), donc LENTES, quand elles
# diffèrent de l'architecture de l'hôte.
NON_X86_ARCHES: tuple[str, ...] = ("arm64", "s390x")

# Distros déployables par architecture :
# - s390x (IBM Z)  : la liste ci-dessous ; Debian par debian-installer, faute
#   d'image cloud ; Arch par son portage communautaire. Ni NixOS, ni Proxmox.
# - arm64/aarch64  : voir ARM64_DISTROS (Arch : pas d'image cloud officielle
#   aarch64 sur geo.mirror.pkgbuild.com).
S390X_DISTROS: tuple[str, ...] = (
    "ubuntu",
    "almalinux",
    "rocky",
    "fedora",
    "opensuse",
    # Arch ne publie AUCUNE image s390x : geo.mirror.pkgbuild.com ne sert que
    # x86_64. Celle-ci vient du portage communautaire archlinux-s390x, qui la
    # bâtit avec cloud-init — donc elle se déploie comme toutes les autres,
    # sans voie particulière. Son adresse se règle par EL_ARCH_S390X_BASE,
    # obligatoire : voir arch_s390x_base().
    "arch",
    # Debian n'a PAS d'image cloud s390x, et n'en aura pas par cette voie :
    # vérifié sur cloud.debian.org, les arborescences bookworm et trixie ne
    # publient que amd64, arm64, ppc64el et riscv64. Le port s390x existe
    # pourtant — « binary-s390x » répond 200 — et debian-installer livre
    # kernel + initrd pour les deux versions. On y passe donc par
    # l'INSTALLATEUR au lieu d'un qcow2 tout fait : voir uses_installer().
    "debian",
)

# Une distro peut ne publier qu'une PARTIE de ses versions sur une
# architecture. Déclaration POSITIVE : hors de cette table, toutes les versions
# du catalogue sont réputées disponibles.
#
# Fedora publie s390x sur une arborescence à part (« fedora-secondary »),
# d'où une liste tenue à la main : une version ajoutée au catalogue n'y est
# proposée qu'une fois son image Cloud s390x constatée sur le serveur maître.
ARCH_ONLY_VERSIONS: dict[str, dict[str, tuple[str, ...]]] = {
    # Debian sur s390x passe par debian-installer, dont les images sont
    # publiées pour bookworm et trixie — vérifié.
    "s390x": {"fedora": ("44", "45"), "debian": ("12", "13")},
}

# Distros installées par debian-installer plutôt que depuis une image cloud.
# La différence n'est pas cosmétique : pas de qcow2 à convertir, pas de seed
# cloud-init, un disque VIERGE et un amorçage kernel+initrd.
INSTALLER_COMBOS: tuple[tuple[str, str], ...] = (("debian", "s390x"),)

# Plancher mémoire de l'installateur : il déplie un système de fichiers entier
# en RAM, là où une image cloud arrive déjà installée.
INSTALLER_MIN_RAM = 2048

# kernel.debian / initrd.debian du port s390x. « current » suit les mises à
# jour de l'installateur sans figer un numéro qui périmerait.
INSTALLER_URL = (
    "https://deb.debian.org/debian/dists/{code}/main/installer-s390x"
    "/current/images/generic/{fichier}"
)


def uses_installer(distro: str, arch: str) -> bool:
    """Vrai si cette combinaison s'installe par debian-installer."""
    return (distro, arch) in INSTALLER_COMBOS


# RAM par défaut d'une VM s390x, en Mio. Le catalogue donne le minimum pour
# DÉMARRER la distribution ; sur s390x, PyPI n'a presque aucune roue et
# l'installation d'ERPLibre compile tout, et un seul cc1plus demande jusqu'à
# 2,5 Gio. Les autres architectures gardent le minimum du catalogue.
S390X_DEFAULT_RAM = 4096


def default_ram(arch: str, catalogue_ram: int) -> int:
    """RAM par défaut, en Mio, d'une VM de cette architecture.

    `catalogue_ram` est le minimum de la version, tiré de son catalogue. Un
    réglage explicite de l'utilisateur ne passe jamais par ici."""
    if arch == "s390x":
        return max(catalogue_ram, S390X_DEFAULT_RAM)
    return catalogue_ram


def arch_versions(distro: str, arch: str, versions) -> list[str]:
    """Versions de `distro` réellement publiées pour `arch`."""
    only = ARCH_ONLY_VERSIONS.get(arch, {}).get(distro)
    return [v for v in versions if only is None or v in only]


ARM64_DISTROS: tuple[str, ...] = (
    "ubuntu",
    "debian",
    "fedora",
    "almalinux",
    "rocky",
    "opensuse",
    "proxmox",
)


# arch générique -> distros la publiant (pour valider --arch tôt).
ARCH_DISTRO_SUPPORT: dict[str, tuple[str, ...]] = {
    "s390x": S390X_DISTROS,
    "arm64": ARM64_DISTROS,
}


def host_arch() -> str:
    """Architecture de l'hôte en jeton générique (amd64/arm64/s390x)."""
    try:
        machine = os.uname().machine
    except (AttributeError, OSError):
        machine = ""
    return {
        "x86_64": "amd64",
        "amd64": "amd64",
        "aarch64": "arm64",
        "arm64": "arm64",
        "s390x": "s390x",
    }.get(machine, "amd64")


# Nœud de rendu DRM : le fichier que le processus QEMU ouvre pour créer un
# contexte OpenGL (virgl) et donner la 3D à la VM. Un hôte sans GPU — ou
# lui-même virtualisé sans GPU transmis — n'expose AUCUN « renderD* », et
# aucune option de ligne de commande ne peut y suppléer : la VM retombe alors
# sur le rendu logiciel. On teste donc la présence du nœud, pas nos droits
# dessus : l'accès est accordé par libvirt au démarrage du domaine (cgroup +
# étiquette), et un test de lecture sous notre propre compte rejetterait à
# tort un hôte où seul le groupe « render » entre.
HOST_DRI_DIR = Path("/dev/dri")


def host_render_nodes(directory=HOST_DRI_DIR) -> list[str]:
    """Nœuds de rendu de l'hôte, triés (ex. ['/dev/dri/renderD128'])."""
    directory = Path(directory)
    try:
        names = sorted(p.name for p in directory.iterdir())
    except OSError:
        return []
    return [str(directory / n) for n in names if n.startswith("renderD")]


def host_gpu_node(directory=HOST_DRI_DIR) -> str:
    """Nœud de rendu à confier à QEMU, ou '' si l'hôte n'a pas de GPU.

    Le premier de la liste : sur une machine à plusieurs cartes, renderD128
    est le nœud du GPU primaire. --gpu-node force un autre choix.
    """
    nodes = host_render_nodes(directory)
    return nodes[0] if nodes else ""


def gpu_decision(mode: str, node: str, screen: bool) -> tuple[bool, str]:
    """(3D activée, message à dire) pour un mode --gpu et un nœud donnés.

    Séparée du reste pour être vérifiable sans hôte : c'est ici que se décide
    « par défaut avec GPU s'il existe », et le silence n'est pas une option —
    une VM en rendu logiciel doit dire pourquoi.
    """
    mode = (mode or "auto").lower()
    if mode == "off":
        return False, ""
    if not screen and mode != "on":
        # Sans écran virtuel, « auto » s'abstient : une VM serveur n'a pas
        # demandé de périphérique vidéo, et lui en poser un d'office change
        # son matériel sans qu'on l'ait voulu.
        return False, ""
    if not node:
        if mode == "on":
            return (
                False,
                "  ⚠ GPU demandé mais l'hôte n'a aucun nœud de rendu"
                " (/dev/dri/renderD*) : la VM démarrerait sans écran."
                " Rendu logiciel.",
            )
        return (
            False,
            "  GPU : aucun sur l'hôte, rendu logiciel (virgl absent).",
        )
    if not screen:
        # 3D demandée sur une VM sans console : le virtio-gpu est POSÉ quand
        # même, et « egl-headless » n'ouvre aucun port — l'invité reçoit un
        # périphérique DRM accéléré sans écran à regarder. C'est ce qui sert
        # au rendu hors écran et à un émulateur qui tourne dans la VM.
        return (
            True,
            f"  GPU : 3D activée par {node} sans écran virtuel"
            " (virtio-gpu accéléré, aucun port ouvert).",
        )
    return True, f"  GPU : 3D activée par {node} (virtio-gpu + egl-headless)."


# Ce que QEMU écrit quand le nœud de rendu existe mais qu'EGL n'y démarre
# pas. Le fichier /dev/dri/renderD* est alors bien là — un GPU virtuel sans
# pile EGL, un pilote sans GBM, une carte que Mesa ne sait pas ouvrir : la
# présence du nœud ne prouve donc PAS que la 3D fonctionne, et rien ne le dit
# avant que QEMU n'essaie.
EGL_ECHEC = (
    "eglInitialize failed",
    "render node init failed",
    "EGL_NOT_INITIALIZED",
)


def egl_failed(output: str) -> bool:
    """La sortie de virt-install accuse-t-elle un EGL inutilisable ?"""
    return any(marque in (output or "") for marque in EGL_ECHEC)


def gpu_apply(
    video: list, mode: str, node: str, screen: bool
) -> tuple[list, list, str]:
    """(video, arguments 3D, message) — pour virt-install.

    Renvoie le `--video` à garder : celui de la 3D REMPLACE le simple
    « --video virtio », il ne s'y ajoute pas. Deux --video donneraient deux
    écrans à la VM, et l'invité n'afficherait le bureau que sur un seul.
    """
    use_gpu, message = gpu_decision(mode, node, screen)
    if not use_gpu:
        return video, [], message
    return [], gpu_install_args(node), message


def gpu_install_args(node: str) -> list[str]:
    """Arguments virt-install qui donnent la 3D à la VM.

    Deux pièces indissociables : l'accélération sur le virtio-gpu, et un
    affichage capable de contexte GL. « egl-headless » joue ce second rôle
    SANS remplacer la console VNC — il n'ouvre aucun port, il n'existe que
    pour porter le contexte OpenGL. C'est la recette documentée pour associer
    3D et VNC, là où <gl enable/> ne vaut que pour SPICE.
    """
    return [
        "--video",
        "model.type=virtio,model.acceleration.accel3d=on",
        "--graphics",
        f"type=egl-headless,gl.rendernode={node}",
    ]


# --------------------------------------------------------------------------- #
# USB : périphériques de l'hôte passés à la VM dès sa création
# --------------------------------------------------------------------------- #
# La lecture de sysfs et des sélecteurs vit dans script/todo/qemu_usb.py, que
# le menu TODO utilise aussi. Ce script tourne hors de tout paquet Python
# (lancé par son chemin, souvent sous sudo) : le module est chargé par son
# chemin, et seulement quand une option USB est donnée.
QEMU_USB_PATH = Path(__file__).resolve().parent.parent / "todo" / "qemu_usb.py"
_QEMU_USB = {}

# L'affichage que la redirection USB SPICE demande. Sur la boucle locale,
# comme le VNC : virt-viewer y arrive par qemu+ssh, qui tunnelle jusqu'au
# port de l'hyperviseur ; « listen=none » ne s'ouvre qu'en local.
SPICE_USBREDIR_GRAPHICS = "spice,listen=127.0.0.1"

# Architectures où virt-install pose les emplacements <redirdev spicevmc>
# d'un affichage SPICE : x86 seulement.
SPICE_USBREDIR_ARCHES = ("amd64", "x86_64")


def qemu_usb():
    """Le module qemu_usb.py, chargé une fois par son chemin."""
    if "mod" not in _QEMU_USB:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "erplibre_qemu_usb", QEMU_USB_PATH
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _QEMU_USB["mod"] = mod
    return _QEMU_USB["mod"]


def usb_selector(text: str) -> str:
    """Type argparse de --usb-hostdev : « VID:PID » ou « BUS.DEV ».

    Seule la FORME est vérifiée ici ; la présence du périphérique l'est au
    moment de virt-install (usb_hostdev_args), où son absence n'arrête rien.
    """
    try:
        lisible = qemu_usb().parse_selector(text) is not None
    except Exception as exc:  # module introuvable ou illisible
        raise argparse.ArgumentTypeError(
            f"lecture USB impossible ({QEMU_USB_PATH}) : {exc}"
        ) from exc
    if not lisible:
        raise argparse.ArgumentTypeError(
            f"« {text} » : attendu VID:PID (ex. 0fd9:0080) ou BUS.DEV (ex. 3.5)"
        )
    return text.strip()


def usb_host_devices() -> list:
    """Les périphériques USB passables de l'hôte (sysfs, sans privilège)."""
    return qemu_usb().host_usb_devices()


def usb_hostdev_args(selectors, devs) -> tuple[list[str], list[str]]:
    """(arguments « --hostdev » de virt-install, lignes à afficher).

    virt-install cherche le périphérique au moment de créer la VM, et échoue
    s'il est absent (« Did not find a matching node device ») ou si deux
    branchés répondent au même VID:PID (« corresponds to multiple node
    devices »). Chaque sélecteur est donc confronté d'abord à `devs`
    (host_usb_devices) :

    - absent : ignoré avec un avertissement ; la VM est créée sans lui ;
    - unique par son VID:PID : passé par VID:PID, forme qui survit au
      rebranchement ;
    - ambigu : chaque périphérique désigné est épinglé par « bus.dev », sans
      zéros de tête (libvirt lirait « 008 » comme un octal invalide).

    Un périphérique désigné par deux sélecteurs n'est passé qu'une fois.
    « source.startupPolicy=optional » laisse la VM démarrer plus tard sans
    lui : un Stream Deck débranché n'empêche pas le démarrage.
    """
    qu = qemu_usb()
    args, lignes, vus = [], [], set()
    for sel in selectors or ():
        crit = qu.parse_selector(sel)
        if crit is None:
            lignes.append(f"  ⚠ USB : sélecteur illisible « {sel} », ignoré.")
            continue
        trouves = qu.find_devices(devs, **crit)
        if not trouves:
            lignes.append(
                f"  ⚠ USB : {sel} n'est pas branché sur l'hôte — ignoré, la"
                " VM est créée sans lui."
            )
            continue
        for dev in trouves:
            cle = (dev["busnum"], dev["devnum"])
            if cle in vus:
                continue
            vus.add(cle)
            epingle = qu.ambiguous(devs, dev["vid"], dev["pid"])
            source = (
                f"{dev['busnum']}.{dev['devnum']}"
                if epingle
                else f"{dev['vid']}:{dev['pid']}"
            )
            args += ["--hostdev", f"{source},source.startupPolicy=optional"]
            note = (
                " (épinglé par son adresse : plusieurs identiques branchés)"
                if epingle
                else ""
            )
            lignes.append(
                f"  USB : {qu.device_label(dev)} [{source}] passé à la VM{note}."
            )
    return args, lignes


def _graphics_type(graphics: str) -> str:
    """« vnc,listen=… » ou « type=vnc,… » -> « vnc »."""
    tete = (graphics or "").split(",", 1)[0].strip()
    return tete.split("=", 1)[1] if tete.startswith("type=") else tete


def usb_refusal(args: argparse.Namespace) -> str:
    """Pourquoi les options USB ne s'appliquent pas à cette VM ; "" si
    elles s'appliquent.

    --spice-usbredir demande un écran (une VM sans affichage n'a pas de
    session SPICE où brancher quoi que ce soit) et une VM x86 : ailleurs,
    virt-install ne pose aucun emplacement de redirection. --usb-hostdev
    est refusé sur s390x, qui n'a pas de bus USB.
    """
    arch = getattr(args, "arch", "amd64")
    if getattr(args, "usb_hostdev", None) and arch == "s390x":
        return "--usb-hostdev : s390x n'a pas de bus USB."
    if not getattr(args, "spice_usbredir", False):
        return ""
    if arch not in SPICE_USBREDIR_ARCHES:
        return (
            f"--spice-usbredir : VM x86_64 seulement ({arch} demandée) —"
            " virt-install n'y pose aucun emplacement de redirection USB."
        )
    if not args.desktop and _graphics_type(args.graphics) == "none":
        return (
            "--spice-usbredir : la VM n'a pas d'écran. Ajouter --desktop"
            " (ou un --graphics) : la redirection passe par la session"
            " SPICE de virt-viewer."
        )
    return ""


def spice_usbredir_graphics(args: argparse.Namespace, graphics: str) -> list:
    """Le « --graphics spice » à poser AVANT l'affichage `graphics`, ou [].

    virt-viewer ouvre le PREMIER affichage du domaine, et seul SPICE offre
    son menu « USB device selection » : SPICE passe donc devant. Le VNC
    reste derrière, pour les tunnels SSH et le diagnostic de console. Dès
    qu'un affichage SPICE est présent, virt-install ajoute de lui-même deux
    <redirdev type='spicevmc'>, le canal de l'agent et le son.
    """
    if not getattr(args, "spice_usbredir", False):
        return []
    if getattr(args, "arch", "amd64") not in SPICE_USBREDIR_ARCHES:
        return []
    if _graphics_type(graphics) in ("none", "spice"):
        return []
    return ["--graphics", SPICE_USBREDIR_GRAPHICS]


ARCH_CLOUD_BASE = "https://geo.mirror.pkgbuild.com/images/latest"

# L'image s390x d'Arch n'existe pas en amont : elle est produite par le
# portage archlinux-s390x, avec cloud-init, et servie par l'hôte qui en
# héberge les artefacts. Aucune adresse par défaut : EL_ARCH_S390X_BASE
# désigne ce serveur, et son absence arrête le déploiement d'Arch sur s390x
# avant tout téléchargement (voir arch_s390x_refusal).
ARCH_S390X_ENV = "EL_ARCH_S390X_BASE"
ARCH_S390X_IMAGE = "Arch-Linux-s390x-cloudimg.qcow2"


def arch_s390x_base() -> str:
    """URL de base qui sert ARCH_S390X_IMAGE, lue dans EL_ARCH_S390X_BASE au
    moment de l'appel ; "" quand la variable est absente ou vide.

    Lue à l'appel et non à l'import : importer le module, lister les distros
    ou déployer une autre image ne dépend jamais de la variable. La barre
    oblique finale est retirée, pour que « …/images » et « …/images/ »
    donnent la même URL d'image."""
    return os.environ.get(ARCH_S390X_ENV, "").strip().rstrip("/")


def arch_s390x_refusal(distro: str, arch: str) -> str:
    """Pourquoi Arch s390x ne peut pas être déployée ; "" sinon.

    Ne concerne que le couple (arch, s390x) : toute autre distribution ou
    architecture rend "" sans lire l'environnement."""
    if distro != "arch" or arch != "s390x" or arch_s390x_base():
        return ""
    return (
        f"Erreur : {ARCH_S390X_ENV} n'est pas défini.\n"
        "  Arch Linux ne publie aucune image s390x : celle-ci vient du"
        " portage archlinux-s390x.\n"
        f"  {ARCH_S390X_ENV} doit donner l'URL de base d'un serveur qui"
        f" sert {ARCH_S390X_IMAGE},\n"
        f"  par exemple : {ARCH_S390X_ENV}=http://<hôte>:<port>/images"
    )


# Image NixOS : release ÉPINGLÉE d'un tiers, jamais « latest ». Une release
# qui bouge changerait le système de base d'un déploiement à l'autre, et
# celle-ci n'est signée par personne — la somme ci-dessous est donc la nôtre,
# relevée une fois à la revue, et vérifiée à chaque téléchargement.
NIXOS_IMAGE_TAG = "2026.01.18-0057"
NIXOS_IMAGE_BASE = "https://github.com/cloudnull/nixos-openstack/releases/download"
NIXOS_IMAGE_SHA256 = "9c7df1786106b3bcbed514d5c16e05b735a42642d3de0c51a690e7d8aba4ebc4"

CLOUD_IMG_BASE = "https://cloud-images.ubuntu.com"
# Debian : cloud.debian.org est un redirecteur qui, selon le réseau, peut
# renvoyer vers un miroir injoignable. On essaie donc plusieurs bases dans
# l'ordre (le premier miroir qui répond gagne). Les deux acc.umu.se sont des
# miroirs Debian officiels de repli.
DEBIAN_CLOUD_BASES: tuple[str, ...] = (
    "https://cloud.debian.org/images/cloud",
    "https://gemmei.ftp.acc.umu.se/cdimage/cloud",
    "https://laotzu.ftp.acc.umu.se/cdimage/cloud",
)
ALMALINUX_CLOUD_BASE = "https://repo.almalinux.org/almalinux"
OPENSUSE_BASE = "https://download.opensuse.org"
ROCKY_CLOUD_BASE = "https://dl.rockylinux.org/pub/rocky"
FEDORA_BASE = "https://download.fedoraproject.org/pub/fedora/linux/releases"
# Serveur MAÎTRE (pas de redirection MirrorManager) : repli fiable quand le
# redirecteur envoie sur un miroir incomplet (fréquent en déploiement
# PARALLÈLE : chaque requête peut tomber sur un miroir différent/désynchronisé).
FEDORA_BASE_MASTER = "https://dl.fedoraproject.org/pub/fedora/linux/releases"
# s390x est une architecture SECONDAIRE chez Fedora : ses images ne sont PAS
# sous /pub/fedora/linux/ mais sous /pub/fedora-secondary/, et seule la
# version courante y est construite.
FEDORA_SECONDARY = "https://download.fedoraproject.org/pub/fedora-secondary/releases"
FEDORA_SECONDARY_MASTER = "https://dl.fedoraproject.org/pub/fedora-secondary/releases"

# Répertoire de cache par défaut des images cloud (cohérent avec --disk-dir /
# --seed-dir). Il appartient à root : quand il est la cible d'un pool libvirt,
# le déploiement y écrit par l'API des volumes, sans root (voir Depot).
# Surchargez avec --image-dir au besoin.
# Le pool par défaut de libvirt, et son sous-répertoire de cache d'images.
# Nommés ici et non dans argparse : sudo_facts() doit constater les droits du
# répertoire que le déploiement utilisera VRAIMENT, et deux écritures du même
# chemin divergent dès qu'on en change une.
DEFAULT_DISK_DIR = Path("/var/lib/libvirt/images")
DEFAULT_IMAGE_DIR = DEFAULT_DISK_DIR / "iso"

# Emplacements de la base osinfo-db (détection d'un --osinfo connu).
OSINFO_DB_DIRS: tuple[str, ...] = (
    "/usr/share/osinfo/os",
    "/usr/local/share/osinfo/os",
    os.path.expanduser("~/.local/share/osinfo/os"),
)


def distro_arch(distro: str, arch: str) -> str:
    """Nom d'architecture attendu par la distro (Fedora utilise x86_64)."""
    return ARCH_ALIASES.get(distro, {}).get(arch, arch)


# Versions Debian dont l'image « genericcloud » reste servie à côté de
# « generic ». Déclaration POSITIVE : une version absente d'ici, présente ou
# future, prend « generic », la seule variante que toutes publient.
DEBIAN_GENERICCLOUD_VERSIONS: tuple[str, ...] = ("12",)


def debian_variant(version: str, desktop: bool = False) -> str:
    """Variante d'image Debian : « generic » ou « genericcloud ».

    « genericcloud » embarque le noyau cloud, compilé sans DRM : ni
    virtio-gpu, ni aucun autre pilote d'affichage. Une VM graphique y démarre
    sur un écran que GDM et LightDM ne savent pas ouvrir. Il est aussi
    compilé sans USB : un périphérique passé à la VM n'y apparaît pas, d'où
    `desktop` vrai aussi pour une VM qui reçoit un périphérique USB
    (wants_full_kernel). « generic » porte le noyau standard, avec le même
    cloud-init et le même fichier SHA512SUMS dans le même répertoire.
    « genericcloud », plus léger, ne sert donc qu'à un serveur, et seulement
    là où il est encore publié.
    """
    if desktop or version not in DEBIAN_GENERICCLOUD_VERSIONS:
        return "generic"
    return "genericcloud"


def wants_full_kernel(args) -> bool:
    """Vrai quand la VM exige le noyau standard plutôt que le noyau cloud
    de Debian : bureau (DRM), --usb-hostdev ou --spice-usbredir. Le noyau
    cloud est compilé sans USB (CONFIG_USB_SUPPORT absent) : un
    périphérique passé à la VM, par l'hôte comme par virt-viewer, n'y
    apparaîtrait jamais. Rend la valeur `desktop` de debian_variant."""
    return (
        bool(getattr(args, "desktop", False))
        or bool(getattr(args, "usb_hostdev", None))
        or bool(getattr(args, "spice_usbredir", False))
    )


def image_url(
    distro: str, code: str, arch: str, version: str, desktop: bool = False
) -> str:
    """URL directe (primaire) de l'image cloud (Ubuntu/Debian)."""
    return image_candidates(distro, code, arch, version, dry_run=True, desktop=desktop)[
        0
    ]


def image_candidates(
    distro: str,
    code: str,
    arch: str,
    version: str,
    dry_run: bool = False,
    desktop: bool = False,
) -> list[str]:
    """Liste ordonnée d'URL candidates pour l'image cloud. Plusieurs miroirs
    pour Debian ; une seule URL pour Ubuntu/Fedora.

    `desktop` ne change que l'image Debian (voir debian_variant) : les autres
    distributions publient une seule image, qui sait déjà afficher."""
    a = distro_arch(distro, arch)
    if distro == "ubuntu":
        # /releases/<version>/release/ : présent pour toutes les versions
        # publiées (redirige vers l'image datée), contrairement à /current/
        # qui disparaît quand une version intermédiaire devient EOL.
        return [
            f"{CLOUD_IMG_BASE}/releases/{version}/release/"
            f"ubuntu-{version}-server-cloudimg-{a}.img"
        ]
    if distro == "debian":
        variante = debian_variant(version, desktop)
        return [
            f"{base}/{code}/latest/debian-{version}-{variante}-{a}.qcow2"
            for base in DEBIAN_CLOUD_BASES
        ]
    if distro == "proxmox":
        # C'est bien l'image DEBIAN qu'on télécharge : « proxmox-ve », posé
        # dessus, en fait l'hyperviseur. Le miroir ne connaît que le numéro de
        # Debian, jamais celui de Proxmox.
        return image_candidates(
            "debian",
            code,
            arch,
            PROXMOX_DEBIAN_BASE[version],
            dry_run,
            desktop,
        )
    if distro == "fedora":
        return [resolve_fedora_url(version, arch, dry_run)]
    if distro == "almalinux":
        # Contrairement à Fedora, AlmaLinux publie un lien « latest » STABLE
        # par majeure et par architecture : aucun index HTML à analyser. On
        # vise l'arbre de la MAJEURE (9/, 10/), qui suit la mineure courante —
        # les répertoires mineurs périmés sont retirés du miroir.
        return [
            f"{ALMALINUX_CLOUD_BASE}/{version}/cloud/{a}/images/"
            f"AlmaLinux-{version}-GenericCloud-latest.{a}.qcow2"
        ]
    if distro == "rocky":
        # Même principe : l'alias « .latest » suit le point release courant, et
        # les précédents partent au vault — une URL figée casserait.
        return [
            f"{ROCKY_CLOUD_BASE}/{version}/images/{a}/"
            f"Rocky-{version}-GenericCloud.latest.{a}.qcow2"
        ]
    if distro == "opensuse":
        # zsystems DOUBLE l'architecture dans le nom du fichier — irrégularité
        # vérifiée dans l'index, pas déduite : « .s390x-s390x-Cloud » contre
        # « .x86_64-Cloud ». Elle vaut pour les DEUX produits.
        tag = f"{a}-{a}" if arch == "s390x" else a
        if version == "tumbleweed":
            # Tumbleweed sépare les architectures secondaires sous /ports/.
            port = {"s390x": "ports/zsystems/", "arm64": "ports/aarch64/"}.get(arch, "")
            return [
                f"{OPENSUSE_BASE}/{port}tumbleweed/appliances/"
                f"openSUSE-Tumbleweed-Minimal-VM.{tag}-Cloud.qcow2"
            ]
        # Leap, lui, publie TOUTES les architectures dans un seul répertoire :
        # les chemins /ports/ équivalents rendent 404. x86_64, aarch64 et s390x
        # y sont côte à côte (relevé dans l'index de 16.0, les trois en 200).
        return [
            f"{OPENSUSE_BASE}/distribution/leap/{version}/appliances/"
            f"Leap-{version}-Minimal-VM.{tag}-Cloud.qcow2"
        ]
    if distro == "arch":
        if arch == "s390x":
            # Pas d'amont : voir arch_s390x_base(). Sans la variable, cet
            # appel s'arrête plutôt que de rendre une URL sans hôte.
            refus = arch_s390x_refusal(distro, arch)
            if refus:
                sys.exit(refus)
            return [f"{arch_s390x_base()}/{ARCH_S390X_IMAGE}"]
        # Rolling release : image « latest » officielle (cloud-init inclus).
        return [f"{ARCH_CLOUD_BASE}/Arch-Linux-{a}-cloudimg.qcow2"]
    if distro == "nixos":
        # Un seul asset, sans architecture dans son nom : le tiers ne publie
        # que x86_64, ce que ARCH_DISTRO_SUPPORT borne déjà.
        return [f"{NIXOS_IMAGE_BASE}/{NIXOS_IMAGE_TAG}/nixos.qcow2"]
    raise ValueError(f"URL indisponible pour la distro {distro!r}")


def resolve_fedora_url(version: str, arch: str, dry_run: bool) -> str:
    """Résout l'URL du qcow2 « Fedora Cloud Base Generic » depuis l'index
    HTML des releases (Fedora ne publie pas de lien « latest »). ROBUSTE :
    plusieurs tentatives sur le redirecteur puis repli sur le serveur maître
    (dl.fedoraproject.org) — sinon, en déploiement parallèle, une requête
    tombée sur un miroir incomplet faisait échouer la VM (« image introuvable »)
    alors que l'image existe bel et bien."""
    a = distro_arch("fedora", arch)
    pattern = re.compile(rf"Fedora-Cloud-Base-Generic-{version}-[0-9.]+\.{a}\.qcow2")
    # Architecture secondaire (s390x, ppc64le) : autre arborescence.
    primary, master = (
        (FEDORA_SECONDARY, FEDORA_SECONDARY_MASTER)
        if arch == "s390x"
        else (FEDORA_BASE, FEDORA_BASE_MASTER)
    )
    if dry_run:
        index = f"{primary}/{version}/Cloud/{a}/images/"
        return index + f"Fedora-Cloud-Base-Generic-{version}-<build>.{a}.qcow2"
    # On essaie le redirecteur (2 fois : chaque requête peut viser un miroir
    # différent) puis le serveur maître (toujours complet).
    bases = [primary, primary, master]
    last_err = ""
    for base in bases:
        index = f"{base}/{version}/Cloud/{a}/images/"
        try:
            with urllib.request.urlopen(index, timeout=30) as resp:  # noqa: S310
                html = resp.read().decode(errors="replace")
        except Exception as exc:  # pragma: no cover - dépend du réseau
            last_err = str(exc)
            continue
        names = sorted(set(pattern.findall(html)))
        if names:
            return index + names[-1]
    sys.exit(
        "Aucune image « Fedora-Cloud-Base-Generic » trouvée pour "
        f"Fedora {version} ({a}) après plusieurs miroirs"
        + (f" (dernière erreur : {last_err})" if last_err else "")
    )


def image_source_note(distro: str) -> tuple[str, str] | None:
    """(url, tag) quand l'image ne vient PAS de la distribution elle-même.

    None pour tout le reste : on ne commente que ce qui sort de l'ordinaire,
    et commenter chaque image noierait la seule qui le mérite.

    NixOS ne publie aucune image cloud — sa page de téléchargement n'offre que
    des ISO, des AMI Amazon et Docker. Celle-ci est donc reconstruite par un
    tiers, à partir de nixpkgs. Ça se dit AVANT de déployer, pas après : le
    système de base d'une VM n'est pas un détail d'implémentation.
    """
    if distro != "nixos":
        return None
    return (
        f"{NIXOS_IMAGE_BASE}/{NIXOS_IMAGE_TAG}/nixos.qcow2",
        NIXOS_IMAGE_TAG,
    )


def default_image_name(
    distro: str, code: str, arch: str, version: str, desktop: bool = False
) -> str:
    """Nom de fichier local pour le cache d'image.

    Le nom Debian porte sa variante, comme l'URL : deux variantes sous un même
    nom feraient réutiliser l'image sans écran pour une VM graphique, et la
    somme publiée ne correspondrait plus au fichier en cache."""
    a = distro_arch(distro, arch)
    if distro == "ubuntu":
        return f"ubuntu-{version}-server-cloudimg-{a}.img"
    if distro == "debian":
        return f"debian-{version}-{debian_variant(version, desktop)}-{a}.qcow2"
    if distro == "proxmox":
        # Le fichier téléchargé EST celui de Debian : lui donner le même nom
        # de cache fait qu'un déploiement Debian 13 et un Proxmox se
        # PARTAGENT le téléchargement au lieu d'en faire deux. Sans cette
        # branche, le repli de fin la nommerait « fedora-cloud-9 » et la
        # téléchargerait une seconde fois.
        return default_image_name(
            "debian", code, arch, PROXMOX_DEBIAN_BASE[version], desktop
        )
    if distro == "arch":
        return f"arch-linux-{a}-cloudimg.qcow2"
    if distro == "nixos":
        # Le TAG est dans le nom : changer NIXOS_IMAGE_TAG retélécharge, au
        # lieu de réutiliser une image qui ne répond plus à sa somme.
        return f"nixos-{NIXOS_IMAGE_TAG}-{a}.qcow2"
    if distro == "opensuse":
        if version == "tumbleweed":
            return f"opensuse-tumbleweed-minimal-vm-{a}.qcow2"
        return f"opensuse-leap-{version}-minimal-vm-{a}.qcow2"
    if distro in ("almalinux", "rocky"):
        # « latest » est MUTABLE : le nom de cache porte donc la majeure, et
        # une image déjà téléchargée sera réutilisée telle quelle. C'est voulu
        # (reproductibilité d'un déploiement à l'autre) ; supprimer le fichier
        # du cache suffit à repartir sur le build courant.
        return f"{distro}-{version}-genericcloud-{a}.qcow2"
    return f"fedora-cloud-{version}-{a}.qcow2"


def osinfo_known(short_id: str) -> bool:
    """Vrai si l'id osinfo (ex. « ubuntu26.04 ») figure dans osinfo-db."""
    needle = f"<short-id>{short_id}</short-id>"
    for base in OSINFO_DB_DIRS:
        if not os.path.isdir(base):
            continue
        for root, _dirs, files in os.walk(base):
            for fn in files:
                if not fn.endswith(".xml"):
                    continue
                try:
                    with open(
                        os.path.join(root, fn),
                        encoding="utf-8",
                        errors="replace",
                    ) as fh:
                        if needle in fh.read():
                            return True
                except OSError:
                    continue
    return False


def osinfo_arg(osinfo: str, distro: str = "") -> str:
    """Valeur --osinfo résiliente à un osinfo-db périmé. Si l'id est connu on
    l'utilise ; sinon on retombe sur le DERNIER osinfo connu de la même distro
    (meilleures perfs que « generic », pas d'avertissement) ; puis sur l'id de
    famille « <distro>-unknown » (fedora, rocky, opensuse, nixos en ont un),
    qui couvre un catalogue dont TOUTES les versions sont plus récentes que
    la base locale ; en dernier recours, détection best-effort. Utile pour une
    version plus récente que la base locale (ex. ubuntu26.04, fedora45)."""
    if "=" in osinfo or "," in osinfo:
        return osinfo  # forme avancée déjà fournie par l'utilisateur
    if osinfo_known(osinfo):
        return osinfo
    # Repli 1 : dernier osinfo connu de la même distro (ordre de la table).
    versions = DISTROS.get(distro, ({}, ""))[0]
    known = [v[1] for v in versions.values() if osinfo_known(v[1])]
    if known:
        fallback = known[-1]
        print(
            f"  osinfo « {osinfo} » inconnu (osinfo-db) — repli sur "
            f"« {fallback} » (proche). « sudo apt upgrade osinfo-db » pour "
            "l'entrée exacte."
        )
        return fallback
    # Repli 2 : l'id de famille, sans version.
    famille = f"{distro}-unknown" if distro else ""
    if famille and osinfo_known(famille):
        print(
            f"  osinfo « {osinfo} » inconnu (osinfo-db) — repli sur "
            f"« {famille} » (famille). « sudo apt upgrade osinfo-db » pour "
            "l'entrée exacte."
        )
        return famille
    # Repli 3 : détection best-effort (évite l'échec, peut donner generic).
    print(
        f"  osinfo « {osinfo} » inconnu de la base locale (osinfo-db) — repli "
        "sur la détection auto (detect=on,require=off).\n"
        "  Astuce : « sudo apt upgrade osinfo-db » pour des métadonnées à jour."
    )
    return "detect=on,require=off"


def list_images() -> None:
    """Affiche toutes les distros/versions et leurs specs (--list-images)."""
    print("Images cloud disponibles (distro / version / specs) :\n")
    for distro, (versions, default) in DISTROS.items():
        print(f"  {distro}  (défaut : {default})")
        for v, (code, osinfo, ram, disk) in versions.items():
            star = "*" if v == default else " "
            note = "" if osinfo_known(osinfo) else "  [osinfo local absent → auto]"
            print(
                f"   {star} {v:<7} {code:<10} osinfo={osinfo:<12} "
                f"RAM≥{ram}Mo disque≥{disk}{note}"
            )
        print()
    print("Exemple : deploy_qemu.py --distro debian --version 12 --name vm1")


# --------------------------------------------------------------------------- #
# Utilitaires d'exécution
def repertoire_a_root(chemin: Path) -> tuple | None:
    """(chemin, propriétaire, mode) si l'écriture y est refusée, sinon None.

    L'écriture se TESTE, elle ne se déduit pas du mode : une ACL ou un groupe
    peut l'accorder là où « drwxr-xr-x root root » la refuse en apparence, et
    l'inverse existe aussi. Le propriétaire et le mode ne sont lus qu'ENSUITE,
    pour dire au lecteur ce qui bloque.
    """
    try:
        if not chemin.is_dir() or os.access(chemin, os.W_OK):
            return None
        infos = chemin.stat()
    except OSError:
        return None
    try:
        utilisateur = pwd.getpwuid(infos.st_uid).pw_name
    except (KeyError, OSError):
        utilisateur = str(infos.st_uid)
    try:
        groupe = grp.getgrgid(infos.st_gid).gr_name
    except (KeyError, OSError):
        groupe = str(infos.st_gid)
    return (
        str(chemin),
        f"{utilisateur}:{groupe}",
        stat_mod.filemode(infos.st_mode),
    )


def sudo_facts(disk_dir: Path | None = None, image_dir: Path | None = None):
    """Pourquoi root est nécessaire ici : des FAITS, constatés sur la machine.

    Rend une liste de couples (clé, valeurs) et non des phrases : ce script
    les dit en français, le menu TODO les traduit, et la vérification ne vit
    qu'à un endroit.

    Deux clés. « ecriture » : un répertoire où le déploiement doit écrire et
    ne peut pas — c'est le vrai motif, et il tient au RÉPERTOIRE, pas à
    libvirt. « socket » : qemu:///system répond-il sans sudo, ce qui dit ce
    que le groupe libvirt couvre RÉELLEMENT — appartenir au groupe et en
    disposer dans la session courante sont deux choses.

    Le tout parce que sudo demande un mot de passe sans jamais dire ce qu'il
    sert à faire : l'invite tombe entre deux lignes de journal, et on la subit
    sans savoir si elle porte sur libvirt, sur un paquet ou sur un fichier.
    """
    faits = []
    vus = set()
    # Trois valeurs et non deux : « absent » quand virsh n'est pas là. Rendre
    # « non » y ferait accuser le groupe libvirt d'un défaut qui n'est pas le
    # sien — il n'y a simplement rien à joindre encore.
    if shutil.which("virsh") is None:
        socket_etat = "absent"
    else:
        socket_etat = "ok" if libvirt_ready(False) else "non"
    for chemin in (
        disk_dir or DEFAULT_DISK_DIR,
        image_dir or DEFAULT_IMAGE_DIR,
    ):
        bloque = repertoire_a_root(Path(chemin))
        # Un répertoire de root qui est la cible d'un pool libvirt n'est pas
        # un motif : le déploiement y écrit par l'API des volumes (Depot), et
        # la socket ouverte au groupe suffit.
        if bloque and socket_etat == "ok" and pool_for_dir(Path(chemin)):
            continue
        if bloque and bloque[0] not in vus:
            vus.add(bloque[0])
            faits.append(("ecriture", bloque))
    faits.append(("socket", (socket_etat,)))
    return faits


def sudo_lignes_reservation() -> list[str]:
    """Pourquoi root en mode --ip-reservation-only, en français.

    Ce mode ne lance que virsh, sur qemu:///system, et n'écrit dans aucun
    répertoire : le motif d'écriture que constate sudo_facts() y serait faux.
    Quand qemu:///system répond déjà sans sudo — groupe libvirt actif dans
    la session —, la dernière ligne dit que --no-sudo suffit.
    """
    lignes = [
        "lire le bail et la MAC de la VM (virsh domifaddr, domiflist)",
        "poser la réservation DHCP dans le réseau libvirt"
        " (virsh net-dumpxml, net-update)",
    ]
    if libvirt_ready(False):
        lignes.append(
            "qemu:///system répond déjà sans sudo : --no-sudo suffit à ce mode"
        )
    return lignes


def sudo_lignes(faits) -> list[str]:
    """Les faits mis en phrases, en français, pour ce script."""
    lignes = []
    for cle, valeurs in faits:
        if cle == "ecriture":
            chemin, proprio, mode = valeurs
            lignes.append(
                f"écrire dans {chemin} — vérifié : {proprio} {mode},"
                " écriture refusée à cet utilisateur"
            )
    if any(cle == "ecriture" for cle, _v in faits):
        lignes.append(
            "le groupe libvirt ouvre la socket qemu:///system, pas ce répertoire"
        )
    else:
        lignes.append("les gestes système du script (service, groupe)")
    for cle, valeurs in faits:
        if cle == "socket" and valeurs[0] == "non":
            lignes.append(
                "la socket libvirt ne répond pas non plus sans sudo :"
                " groupe absent de cette session, ou libvirt pas démarré"
            )
    return lignes


# Commandes de paquets Debian qui, sur un terminal, le manipulent et peuvent y
# rester suspendues. apt-get remet en fin de course les réglages du terminal
# qu'il a pris au départ (tcsetattr) : s'il n'est plus au premier plan à cet
# instant — un script de mainteneur, un systemctl lancé par un déclencheur,
# peut l'avoir pris —, le noyau le suspend (SIGTTOU) et l'appelant attend
# indéfiniment un processus qui ne reprendra jamais seul. dpkg lance les mêmes
# scripts de mainteneur.
APT_TERMINAL_COMMANDS = frozenset({"apt-get", "dpkg"})

# Sans pseudo-terminal entre apt-get et dpkg, apt-get n'a aucun réglage de
# terminal à prendre ni à rendre.
APT_NO_PTY = ["-o", "Dpkg::Use-Pty=0"]

# Sans terminal, dpkg ne peut plus demander quoi faire d'un fichier de
# configuration modifié localement : la question lirait la fin de /dev/null et
# dpkg échouerait (« EOF on stdin at conffile prompt »). La réponse est fixée
# d'avance — la version locale est gardée, la nouvelle est posée à côté en
# .dpkg-dist ; un fichier jamais modifié prend la version du paquet.
DPKG_KEEP_CONF = ["--force-confdef", "--force-confold"]
APT_KEEP_CONF = [
    arg for opt in DPKG_KEEP_CONF for arg in ("-o", f"Dpkg::Options::={opt}")
]


def detach_from_terminal(cmd: list[str]) -> tuple[list[str], int | None]:
    """Rend (commande, stdin) pour lancer `cmd` hors du terminal si besoin.

    apt-get et dpkg reçoivent /dev/null pour entrée : ni eux ni les scripts
    de mainteneur qu'ils lancent n'héritent du terminal, donc rien ne peut y
    être suspendu ni attendre une saisie. apt-get reçoit en plus APT_NO_PTY,
    et tous deux la réponse aux questions sur les fichiers de configuration.
    Toute autre commande est rendue telle quelle, avec un stdin None
    (hérité). La sortie, elle, reste sur le terminal. La liste reçue n'est
    jamais modifiée.
    """
    if not cmd or cmd[0] not in APT_TERMINAL_COMMANDS:
        return cmd, None
    if cmd[0] == "apt-get":
        extra = [*APT_NO_PTY, *APT_KEEP_CONF]
    else:
        extra = DPKG_KEEP_CONF
    return [cmd[0], *extra, *cmd[1:]], subprocess.DEVNULL


# Un processus arrêté par le noyau (état T de /proc/<pid>/stat) ne reprend
# que sur SIGCONT : l'attendre, c'est attendre sans fin. Le délai de grâce
# couvre la reprise d'un Ctrl+Z (« fg » relance tout le groupe, mais sudo
# relaie la reprise à son pseudo-terminal un instant plus tard).
STOPPED_GRACE_S = 30.0
STOPPED_POLL_S = 2.0
PROC_ROOT = Path("/proc")


def parse_proc_stat(text: str) -> tuple[int, str, str, int] | None:
    """(pid, comm, état, ppid) lus dans le texte de /proc/<pid>/stat.

    comm peut contenir espaces et parenthèses : la coupe se fait sur la
    DERNIÈRE « ) ». Rend None si le texte est malformé.
    """
    head, sep, tail = text.rpartition(")")
    pid_s, sep2, comm = head.partition(" (")
    fields = tail.split()
    if not sep or not sep2 or len(fields) < 2:
        return None
    try:
        return int(pid_s), comm, fields[0], int(fields[1])
    except ValueError:
        return None


def proc_watch_supported(proc_root: Path = PROC_ROOT) -> bool:
    """Vrai sous Linux avec un /proc lisible ; ailleurs, rien n'est surveillé."""
    return sys.platform.startswith("linux") and proc_root.is_dir()


def stopped_descendants(
    root_pid: int, proc_root: Path = PROC_ROOT
) -> list[tuple[int, str]]:
    """[(pid, comm)] des processus à l'état « T » parmi root_pid et ses
    descendants, du plus profond au moins profond.

    Le plus profond, souvent le vrai fautif, vient d'abord. « t » (tracé par
    un débogueur) n'en est pas. Une entrée qui disparaît ou se refuse
    pendant la lecture est ignorée ; un /proc illisible rend []. Seuls les
    processus joignables depuis root_pid par leur ppid comptent, et un
    ensemble des pid vus empêche de boucler sur un pid réutilisé.
    """
    try:
        entrees = list(proc_root.iterdir())
    except OSError:
        return []
    enfants: dict[int, list[int]] = {}
    infos: dict[int, tuple[str, str]] = {}
    for d in entrees:
        if not d.name.isdigit():
            continue
        try:
            lu = parse_proc_stat((d / "stat").read_text(errors="replace"))
        except OSError:
            continue
        if lu is None:
            continue
        pid, comm, etat, ppid = lu
        infos[pid] = (comm, etat)
        enfants.setdefault(ppid, []).append(pid)
    trouves: list[tuple[int, int, str]] = []
    vus = {root_pid}
    niveau = [root_pid]
    profondeur = 0
    while niveau:
        suivant = []
        for pid in niveau:
            info = infos.get(pid)
            if info and info[1] == "T":
                trouves.append((profondeur, pid, info[0]))
            for enfant in enfants.get(pid, ()):
                if enfant not in vus:
                    vus.add(enfant)
                    suivant.append(enfant)
        niveau = suivant
        profondeur += 1
    trouves.sort(key=lambda t: -t[0])
    return [(pid, comm) for _p, pid, comm in trouves]


def _proc_cmdline(pid: int, proc_root: Path) -> str:
    """Ligne de commande de `pid` (/proc/<pid>/cmdline, séparée par NUL).

    Rend "" si elle est illisible.
    """
    try:
        brut = (proc_root / str(pid) / "cmdline").read_bytes()
    except OSError:
        return ""
    return " ".join(p.decode(errors="replace") for p in brut.split(b"\0") if p)


def _proc_foreign(pid: int, proc_root: Path) -> bool:
    """Vrai si `pid` appartient à un autre utilisateur : le signaler exige sudo."""
    try:
        return (proc_root / str(pid)).stat().st_uid != os.getuid()
    except OSError:
        return False


def _in_background() -> bool:
    """Vrai si ce programme n'a pas le premier plan de son terminal.

    Faux sans terminal.
    """
    try:
        return os.getpgrp() != os.tcgetpgrp(sys.stdin.fileno())
    except (OSError, ValueError, AttributeError):
        return False


def stopped_message(
    pid: int,
    comm: str,
    cmdline: str,
    *,
    waited: float,
    foreign: bool,
    background: bool,
    label: str,
) -> str:
    """Le message, une seule fois par arrêt : qui, pourquoi, comment
    reprendre ou abandonner. `foreign` préfixe les kill de « sudo »,
    `background` ajoute le conseil « fg »."""
    s = "sudo " if foreign else ""
    lignes = [
        "",
        f"  ⚠ Processus arrêté par le noyau depuis {int(waited)} s :"
        f" pid {pid} ({comm})",
        f"    {cmdline or comm}",
        "    Cause probable : il a voulu lire le terminal ou en changer les réglages",
        "    sans en avoir le premier plan (SIGTTIN/SIGTTOU). Il ne reprendra"
        " pas seul,",
        "    et une reprise sans rendre le terminal le suspend aussitôt de nouveau.",
    ]
    if background:
        lignes.append(
            "    Ce programme tourne en arrière-plan : « fg » dans son shell"
            " le ramène au premier plan."
        )
    lignes += [
        f"    Reprendre : {s}kill -CONT {pid}",
        f"    Abandonner : Ctrl+C ici, ou {s}kill {pid}",
        f"    Commande lancée : {label}",
    ]
    return "\n".join(lignes)


class StoppedChildWatch:
    """Surveille les descendants d'un processus et signale, une fois par
    arrêt, celui qui reste à l'état T plus de `grace` secondes.

    Le délai compte depuis le premier relevé qui voit l'arrêt, sur une
    horloge monotone. Un processus qui quitte l'état T ouvre un nouvel
    épisode : l'arrêt suivant a son propre délai et son propre message.
    Rien n'est jamais envoyé au processus : la surveillance ne fait que dire.
    """

    def __init__(
        self,
        root_pid: int,
        label: str,
        *,
        grace: float = STOPPED_GRACE_S,
        proc_root: Path = PROC_ROOT,
        now=time.monotonic,
        out=None,
    ) -> None:
        self.root_pid = root_pid
        self.label = label
        self.grace = grace
        self.proc_root = proc_root
        self.now = now
        # out(message) ; par défaut, affiché aussitôt, même dans un tube.
        self.out = out or (lambda msg: print(msg, flush=True))
        self._first: dict[int, float] = {}
        self._reported: set[int] = set()

    def check(self) -> list[int]:
        """Une lecture de /proc ; rend les pid annoncés par CET appel."""
        if not proc_watch_supported(self.proc_root):
            return []
        stopped = dict(stopped_descendants(self.root_pid, self.proc_root))
        t = self.now()
        for pid in list(self._first):
            if pid not in stopped:
                del self._first[pid]
                self._reported.discard(pid)
        nouveaux = []
        for pid, comm in stopped.items():
            first = self._first.setdefault(pid, t)
            if pid in self._reported or t - first < self.grace:
                continue
            self._reported.add(pid)
            nouveaux.append(pid)
            self.out(
                stopped_message(
                    pid,
                    comm,
                    _proc_cmdline(pid, self.proc_root),
                    waited=t - first,
                    foreign=_proc_foreign(pid, self.proc_root),
                    background=_in_background(),
                    label=self.label,
                )
            )
        return nouveaux


def run_watched(
    cmd: list[str],
    *,
    stdin=None,
    capture: bool = False,
    label: str = "",
    poll: float | None = None,
    grace: float | None = None,
    proc_root: Path | None = None,
    now=time.monotonic,
    out=None,
) -> tuple[int, str]:
    """Lance `cmd` et attend sa fin en surveillant ses descendants arrêtés.

    Rend (code, sortie) ; sortie vaut "" sans `capture`. Avec `capture`,
    stdout et stderr sont réunis dans un tube vidé à chaque tour d'attente :
    communicate() relancé après TimeoutExpired ne perd rien, et une sortie
    volumineuse ne bloque pas l'enfant. Une interruption (Ctrl+C compris)
    tue l'enfant puis remonte, comme subprocess.run. Les valeurs par défaut
    sont lues à l'appel, depuis les constantes STOPPED_* et PROC_ROOT.
    """
    poll = STOPPED_POLL_S if poll is None else poll
    grace = STOPPED_GRACE_S if grace is None else grace
    proc_root = PROC_ROOT if proc_root is None else proc_root
    with subprocess.Popen(
        cmd,
        stdin=stdin,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.STDOUT if capture else None,
        text=True,
    ) as proc:
        watch = StoppedChildWatch(
            proc.pid,
            label or " ".join(cmd),
            grace=grace,
            proc_root=proc_root,
            now=now,
            out=out,
        )
        try:
            while True:
                try:
                    sortie, _ = proc.communicate(timeout=poll)
                    break
                except subprocess.TimeoutExpired:
                    watch.check()
        except:  # noqa: E722 — KeyboardInterrupt compris, comme subprocess.run
            arreter_enfant(proc)
            raise
    return proc.returncode, sortie or ""


def arreter_enfant(proc: subprocess.Popen, delai: float = 10) -> None:
    """Arrête `proc` : SIGTERM, puis SIGKILL après `delai` secondes.

    SIGTERM d'abord, parce que « timeout » et sudo le relaient à leur enfant
    et le laissent sortir : un SIGKILL direct tuerait sudo ou timeout seuls,
    et la commande qu'ils lancent (virsh, virt-install) continuerait sans
    parent. SIGCONT suit SIGTERM : un processus arrêté par le noyau (état T)
    ne recevrait le SIGTERM qu'une fois relancé. SIGCONT passe par
    send_signal, qui ne signale pas un enfant déjà récupéré : son pid, libre,
    peut appartenir à un autre processus. Une seconde interruption pendant
    l'attente envoie SIGKILL tout de suite, puis remonte. Un processus qu'on
    n'a pas le droit de signaler, ou déjà parti, est laissé tel quel :
    l'exception en cours prime.
    """
    try:
        proc.terminate()
        try:
            proc.send_signal(signal.SIGCONT)
        except OSError:
            pass
        try:
            proc.wait(timeout=delai)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        except BaseException:
            try:
                proc.kill()
            except OSError:
                pass
            raise
    except OSError:
        pass


# --------------------------------------------------------------------------- #
def terminal_present() -> bool:
    """Un humain peut-il répondre à une invite de mot de passe ?"""
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def sudo_argv() -> list[str]:
    """Le préfixe d'une commande qui exige root.

    « sudo » devant un terminal : il peut demander le mot de passe, et c'est
    LA commande qui en a besoin qui le demande. « sudo -n » sinon : sans
    personne pour taper, une invite bloquerait jusqu'au délai de l'appelant ;
    -n échoue tout de suite, et Runner.run dit alors quoi faire.
    """
    return ["sudo"] if terminal_present() else ["sudo", "-n"]


# Réponse du sondage de la socket, gardée pour le processus. Même question que
# script/todo/qemu_privilege.needs_sudo(), recopiée ici parce que ce fichier
# est aussi déposé SEUL sur des hôtes distants (long_test/deep_qemu.py) et ne
# peut rien importer du dépôt.
_LIBVIRT_SUDO: bool | None = None


def libvirt_needs_sudo() -> bool:
    """Faut-il sudo pour joindre qemu:///system ? Tranché en ESSAYANT.

    Faux pour root, et faux sans virsh — rien à préfixer, la commande
    échouera sur « introuvable » plutôt que sur une invite inutile. Sinon,
    vrai seulement si la socket ne répond pas à l'utilisateur : le groupe
    libvirt ACTIF dans la session suffit à tout ce que fait virsh ici.
    """
    global _LIBVIRT_SUDO
    if _LIBVIRT_SUDO is None:
        _LIBVIRT_SUDO = (
            os.geteuid() != 0
            and shutil.which("virsh") is not None
            and not libvirt_ready(False)
        )
    return _LIBVIRT_SUDO


def libvirt_sudo_reset() -> None:
    """Oublie le sondage. À appeler quand le démon vient d'être démarré."""
    global _LIBVIRT_SUDO
    _LIBVIRT_SUDO = None


def system_path(path: str = "") -> str:
    """PATH sans les répertoires d'un venv ni ceux de l'utilisateur.

    Le « bin » d'un venv, en tête du PATH quand ce script y est lancé,
    contient un « python3 ». virt-install, amorcé par
    « #!/usr/bin/env python3 », y prendrait cet interpréteur, où PyGObject
    n'existe pas, et mourrait sur « No module named 'gi' ». Le HOME porte
    les mêmes interpréteurs (~/.local/bin, ~/.pyenv/shims) : tout ce qui
    est sous lui part aussi, comme les entrées relatives. Sous sudo, le
    « secure_path » faisait ce ménage ; sans sudo, il est à faire ici.
    """
    path = path or os.environ.get("PATH", "")
    venv = os.path.normpath(os.environ.get("VIRTUAL_ENV", "") or "/nonexistent")
    maison = os.path.normpath(os.path.expanduser("~"))
    # Un HOME à la racine engloberait tout : il ne filtre alors rien.
    exclus = [venv] + ([maison] if maison != os.sep else [])
    gardees = []
    for entree in path.split(os.pathsep):
        if not entree or not os.path.isabs(entree):
            continue
        propre = os.path.normpath(entree)
        if any(propre == ex or propre.startswith(ex + os.sep) for ex in exclus) or any(
            part.startswith(".venv") for part in propre.split(os.sep)
        ):
            continue
        gardees.append(entree)
    return os.pathsep.join(gardees) or "/usr/local/bin:/usr/bin:/bin"


class Runner:
    """Exécute (ou affiche, en dry-run) les commandes, avec sudo au besoin.

    Deux familles de commandes, deux règles :

    - `libvirt=True` (virsh, virt-install) : sudo seulement si la socket
      qemu:///system ne répond pas sans lui — voir libvirt_needs_sudo().
    - `privileged=True` (paquets, service, groupe, nftables, écriture dans un
      répertoire de root qui n'est pas un pool libvirt) : sudo, demandé par
      cette commande-là et aucune autre.

    `use_sudo` dit si sudo est PERMIS : faux pour root et sous --no-sudo.
    `libvirt_sudo` force la décision de la première famille (tests).
    """

    def __init__(
        self,
        use_sudo: bool,
        dry_run: bool,
        raisons: Callable[[], list[str]] | None = None,
        libvirt_sudo: bool | None = None,
    ) -> None:
        self.use_sudo = use_sudo
        self.dry_run = dry_run
        self._libvirt_sudo = libvirt_sudo
        # L'explication n'est due qu'UNE fois : sudo garde sa réponse quelques
        # minutes, et la répéter à chaque étape noierait le journal.
        self._sudo_dit = False
        # Les raisons de root, appelées au moment de l'annonce seulement :
        # sudo_facts() interroge la machine. Un mode qui sait d'avance ce
        # qu'il fait sous sudo passe les siennes.
        self._raisons = raisons or (lambda: sudo_lignes(sudo_facts()))

    @property
    def libvirt_sudo(self) -> bool:
        """Les commandes libvirt doivent-elles passer par sudo ?"""
        if self._libvirt_sudo is not None:
            return self._libvirt_sudo
        return self.use_sudo and libvirt_needs_sudo()

    @property
    def probe_sudo(self) -> bool:
        """sudo pour une LECTURE de libvirt que Python lance lui-même.

        Ces lectures (virsh_out, pool_for_dir, static_net_plan) s'exécutent
        même à blanc, puisque l'aperçu en a besoin pour décider. À blanc,
        elles partent donc sans sudo : un --dry-run ne pose jamais de question
        de mot de passe. Une socket qui refuse l'utilisateur rend alors une
        lecture vide, et l'aperçu montre la voie root au lieu de la voie
        volume.
        """
        return self.libvirt_sudo and not self.dry_run

    def _annoncer_sudo(self) -> None:
        """Dit pourquoi root, AVANT que sudo ne réclame le mot de passe.

        Avant et non après : sudo n'explique jamais ce qu'il sert à faire, et
        un mot de passe tapé sans savoir ce qu'il autorise est donné à
        l'aveugle. Par défaut, les raisons sont constatées sur la machine, pas
        affirmées — voir sudo_facts(). Sans terminal, aucune invite ne
        viendra : -n échoue ou passe, et l'annonce le dit.
        """
        if self._sudo_dit:
            return
        self._sudo_dit = True
        if terminal_present():
            print("\n🔑 sudo va demander votre mot de passe, pour :")
        else:
            print("\n🔑 sudo -n (sans terminal, aucun mot de passe), pour :")
        for ligne in self._raisons():
            print(f"     {ligne}")

    def run(
        self,
        cmd: list[str],
        *,
        privileged: bool = False,
        libvirt: bool = False,
        check: bool = True,
        capture: bool = False,
        echo: bool = True,
    ):
        """Lance la commande. `capture` rend (code, sortie) au lieu de sortir.

        Sans `capture`, un échec termine le programme : c'est le comportement
        voulu partout où il n'y a rien à rattraper. Avec, l'appelant décide —
        seul l'appel qui SAIT réessayer autrement doit le demander. Un
        descendant arrêté par le noyau est signalé, jamais relancé : voir
        run_watched(). `echo` à False tait la sortie capturée : l'appelant
        la reçoit et décide de l'afficher.
        """
        cmd, stdin = detach_from_terminal(cmd)
        if libvirt:
            avec_sudo = self.libvirt_sudo
        else:
            avec_sudo = privileged and self.use_sudo
        if avec_sudo:
            self._annoncer_sudo()
            cmd = [*sudo_argv(), *cmd]
        printable = " ".join(cmd)
        if self.dry_run:
            print(f"  [dry-run] {printable}")
            return (0, "") if capture else None
        print(f"  $ {printable}")
        code, sortie = run_watched(cmd, stdin=stdin, capture=capture, label=printable)
        if capture:
            # La sortie est réaffichée telle quelle : le journal garde tout,
            # et l'appelant peut lire ce que l'outil a dit.
            if sortie and echo:
                print(sortie, end="")
            return code, sortie
        if check and code != 0:
            # Sortie propre plutôt qu'une trace Python illisible.
            sys.exit(
                f"\nÉchec de la commande (code {code}) :\n"
                f"  {printable}" + sudo_n_hint(cmd)
            )


def sudo_n_hint(cmd: list[str]) -> str:
    """Ce qu'il faut faire quand « sudo -n » a pu être la cause de l'échec.

    -n ne distingue pas son refus de l'échec de la commande par le code de
    retour : la phrase nomme donc la commande et les deux issues, sans
    affirmer laquelle s'est produite.
    """
    if cmd[:2] != ["sudo", "-n"]:
        return ""
    return (
        "\n  Cette commande exige root et aucun terminal n'était là pour le"
        " mot de passe.\n  Relancez depuis un terminal, ou autorisez-la sans"
        f" mot de passe (sudoers) : {' '.join(cmd[2:])}"
    )


def need_tool(name: str) -> None:
    if shutil.which(name) is None:
        sys.exit(f"Erreur : outil requis introuvable dans le PATH : {name!r}")


# --------------------------------------------------------------------------- #
# Écriture dans les répertoires du déploiement
# --------------------------------------------------------------------------- #
# Cible de pool déjà résolue, par répertoire : chaque Depot la demande, et
# deux virsh par pool à chaque fois se verraient dans le journal.
_POOLS: dict[str, str] = {}
# Pools déjà rafraîchis par ce processus.
_POOLS_RAFRAICHIS: set[str] = set()


def pool_for_dir(directory: Path, use_sudo: bool = False) -> str:
    """Le nom du pool libvirt ACTIF dont la cible est `directory`, ou "".

    Un pool ne couvre que son propre répertoire, pas ses sous-répertoires :
    /var/lib/libvirt/images/iso n'est servi que par un pool qui le vise
    lui-même. La comparaison porte sur les chemins résolus.
    """
    cible = os.path.realpath(str(directory))
    if cible in _POOLS:
        return _POOLS[cible]
    trouve = ""
    for nom in virsh_out(["pool-list", "--name"], use_sudo).split():
        xml = virsh_out(["pool-dumpxml", nom], use_sudo)
        m = re.search(r"<target>.*?<path>([^<]+)</path>", xml, re.DOTALL)
        if m and os.path.realpath(m.group(1).strip()) == cible:
            trouve = nom
            break
    _POOLS[cible] = trouve
    return trouve


def refresh_pool(runner: Runner, pool: str) -> None:
    """Fait relire son répertoire à un pool, une fois par processus.

    Un fichier posé hors libvirt (par root, par un ancien passage sous sudo)
    n'est pas un volume tant que le pool ne l'a pas relu : vol-delete et
    vol-create-from le disent alors introuvable.
    """
    if pool in _POOLS_RAFRAICHIS:
        return
    _POOLS_RAFRAICHIS.add(pool)
    runner.run(
        ["virsh", "-c", LIBVIRT_URI, "pool-refresh", pool],
        libvirt=True,
        check=False,
    )


def image_format(chemin: Path) -> str:
    """« qcow2 » si le fichier en porte la signature, « raw » sinon."""
    try:
        with open(chemin, "rb") as fh:
            return "qcow2" if fh.read(4) == b"QFI\xfb" else "raw"
    except OSError:
        return "raw"


def _inscriptible(directory: Path) -> bool:
    """L'utilisateur peut-il écrire dans `directory`, ou le créer ?

    Un répertoire absent se juge sur son premier ancêtre existant : c'est là
    que mkdir écrira.
    """
    chemin = Path(directory)
    while not chemin.exists() and chemin != chemin.parent:
        chemin = chemin.parent
    return os.access(chemin, os.W_OK)


def staging_dir() -> Path:
    """Répertoire de l'utilisateur où un fichier se prépare avant publication."""
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(
        os.path.expanduser("~"), ".cache"
    )
    return Path(base) / "erplibre" / "qemu-staging"


def volume_xml(nom: str, capacite: str, fmt: str, mode: str = "") -> str:
    """XML d'un volume libvirt. `capacite` : « 8G », « 512M » ou des octets.

    Les unités de libvirt (K, M, G, T) sont des puissances de 1024, comme
    celles de qemu-img : « 8G » vaut la même taille des deux côtés.
    `mode` vide garde le défaut de libvirt, 0600.
    """
    m = re.fullmatch(r"(\d+)([KMGT]?)i?B?", str(capacite).strip(), re.I)
    valeur, unite = (m.group(1), m.group(2).upper()) if m else ("0", "")
    droits = f"<permissions><mode>{mode}</mode></permissions>" if mode else ""
    return (
        f"<volume><name>{xml_escape(nom)}</name>"
        f"<capacity unit='{unite or 'bytes'}'>{valeur}</capacity>"
        f"<target><format type='{fmt}'/>{droits}</target></volume>"
    )


class Depot:
    """Écrire dans un répertoire du déploiement avec le moins de droits.

    Trois voies, choisies une fois par répertoire :

    - « direct » : le répertoire, ou son premier ancêtre existant, est
      inscriptible — root, ou un --disk-dir/--image-dir de l'utilisateur.
      Python et les outils y écrivent eux-mêmes.
    - « volume » : le répertoire est la cible d'un pool libvirt actif.
      libvirtd, qui tourne en root, écrit pour l'appelant par l'API des
      volumes : la socket qemu:///system suffit, aucun sudo.
    - « root » : ni l'un ni l'autre. Seule la commande qui écrit reçoit sudo.

    Un fichier publié par la voie volume reste un fichier ordinaire : il se
    LIT directement (exists, stat, somme), seule l'écriture passe par virsh.
    """

    def __init__(self, directory: Path, runner: Runner) -> None:
        self.directory = Path(directory)
        self.runner = runner
        self.pool = ""
        if _inscriptible(self.directory):
            self.mode = "direct"
            return
        self.pool = pool_for_dir(self.directory, runner.probe_sudo)
        self.mode = "volume" if self.pool else "root"
        if self.pool:
            refresh_pool(runner, self.pool)

    def virsh(self, *args: str, check: bool = True):
        """Lance un virsh sur qemu:///system, sudo seulement si la socket
        l'exige."""
        return self.runner.run(
            ["virsh", "-c", LIBVIRT_URI, *args], libvirt=True, check=check
        )

    def staging(self, dest: Path) -> Path:
        """Où préparer `dest` avant de le publier.

        À côté de la destination en voie directe : le renommage final y est
        atomique. Ailleurs, dans un répertoire de l'utilisateur, le seul où
        il peut écrire sans droit.
        """
        if self.mode == "direct":
            return dest.with_suffix(dest.suffix + ".part")
        return staging_dir() / (dest.name + ".part")

    def _temoin(self, dest: Path) -> Path:
        """Le témoin d'une publication en cours de `dest`, chez l'utilisateur.

        Hors voie directe, la publication écrit `dest` sous son nom final
        (vol-create puis vol-upload, ou install sous sudo) : rien n'y est
        atomique. Le témoin est posé avant la première écriture et retiré
        après la dernière ; un processus tué entre les deux (SIGKILL compris)
        le laisse, et le passage suivant sait que `dest` est incomplet.
        """
        return staging_dir() / (dest.name + ".publication")

    def publication_interrompue(self, dest: Path) -> bool:
        """Vrai si `dest` est le reste d'une publication qui n'a pas fini."""
        return self.mode != "direct" and self._temoin(dest).exists()

    def _retirer_reste(self, dest: Path) -> bool:
        """Retire un `dest` à moitié écrit, sans jamais sortir. Rend le
        succès : appelé pendant qu'une exception remonte, un sys.exit ici
        remplacerait l'erreur d'origine par la sienne."""
        if self.mode == "volume":
            cmd = ["virsh", "-c", LIBVIRT_URI, "vol-delete"]
            cmd += ["--pool", self.pool, dest.name]
            code, _out = self.runner.run(cmd, libvirt=True, capture=True)
        else:
            code, _out = self.runner.run(
                ["rm", "-f", str(dest)], privileged=True, capture=True
            )
        return code == 0 or not dest.exists()

    def publish(self, src: Path, dest: Path) -> None:
        """Copie `src` sur `dest`, lisible par tous (0644). `src` reste.

        Une destination existante est remplacée. En voie volume, le format
        inscrit au volume est celui du CONTENU (qcow2 ou raw) : vol-upload
        copie les octets tels quels, et vol-create-from convertit ensuite
        selon ce format déclaré — un qcow2 déclaré raw donnerait un disque
        illisible.

        Hors voie directe, un échec en cours de route (commande en erreur,
        Ctrl-C) retire ce qui a été écrit avant de laisser remonter
        l'exception ; le témoin de `_temoin` couvre ce qu'aucune exception ne
        signale.
        """
        if self.mode == "direct":
            self.runner.run(
                ["install", "-D", "-m", "0644", str(src), str(dest)]
            )
            return
        if self.mode == "volume":
            # vol-create refuse un nom déjà pris ; install, lui, remplace.
            self.delete(dest)
        temoin = self._temoin(dest)
        if not self.runner.dry_run:
            temoin.parent.mkdir(parents=True, exist_ok=True)
            temoin.touch()
        try:
            if self.mode == "volume":
                taille = src.stat().st_size if src.exists() else 0
                fmt = image_format(src)
                with fichier_xml_temporaire(
                    volume_xml(dest.name, str(taille), fmt, mode="0644"),
                    prefixe="erplibre-vol-",
                ) as xml:
                    self.virsh("vol-create", self.pool, xml)
                self.virsh(
                    "vol-upload", "--pool", self.pool, dest.name, str(src)
                )
            else:
                self.runner.run(
                    ["install", "-D", "-m", "0644", str(src), str(dest)],
                    privileged=True,
                )
        except BaseException:
            if self._retirer_reste(dest) and not self.runner.dry_run:
                temoin.unlink(missing_ok=True)
            raise
        if not self.runner.dry_run:
            temoin.unlink(missing_ok=True)

    def delete(self, dest: Path) -> None:
        """Retire `dest` s'il existe, et le témoin d'une publication de
        `dest` restée en plan : une fois `dest` retiré, il n'y a plus rien
        d'incomplet à signaler."""
        if self.mode == "volume":
            if dest.exists():
                self.virsh("vol-delete", "--pool", self.pool, dest.name)
        elif self.mode == "root":
            self.runner.run(["rm", "-f", str(dest)], privileged=True)
        elif not self.runner.dry_run:
            dest.unlink(missing_ok=True)
        if self.mode != "direct" and not self.runner.dry_run:
            self._temoin(dest).unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# Détection et installation des dépendances système
# --------------------------------------------------------------------------- #
# Outils indispensables au déploiement complet (le mode --download-only n'en
# requiert aucun).
# URI libvirt visée par TOUS les clients (virsh, virt-install). À ne jamais
# laisser implicite : pour un utilisateur non root, libvirt choisit
# « qemu:///session », où le réseau « default » N'EXISTE PAS — virt-install
# échoue alors sur « --network network=default » de façon incompréhensible.
# Appartenir au groupe libvirt donne le DROIT d'accéder à qemu:///system mais
# ne change PAS l'URI par défaut : il faut l'imposer.
LIBVIRT_URI = "qemu:///system"

REQUIRED_TOOLS: tuple[str, ...] = ("qemu-img", "virt-install", "virsh")
# Pour construire le seed cloud-init il faut AU MOINS un de ces outils.
SEED_TOOLS: tuple[str, ...] = ("cloud-localds", "genisoimage")

# outil -> nom de paquet, selon le gestionnaire de paquets détecté.
TOOL_PACKAGES: dict[str, dict[str, str]] = {
    "apt": {
        "qemu-img": "qemu-utils",
        "virt-install": "virtinst",
        "virsh": "libvirt-clients",
        "cloud-localds": "cloud-image-utils",
        "genisoimage": "genisoimage",
        "openssl": "openssl",
    },
    "dnf": {
        "qemu-img": "qemu-img",
        "virt-install": "virt-install",
        "virsh": "libvirt-client",
        "cloud-localds": "cloud-utils",
        "genisoimage": "genisoimage",
        "openssl": "openssl",
    },
    "pacman": {
        "qemu-img": "qemu-img",
        "virt-install": "virt-install",
        "virsh": "libvirt",
        "cloud-localds": "cloud-image-utils",
        "genisoimage": "cdrtools",
        "openssl": "openssl",
    },
    "zypper": {
        "qemu-img": "qemu-tools",
        "virt-install": "virt-install",
        "virsh": "libvirt-client",
        "cloud-localds": "cloud-utils-cloud-localds",
        "genisoimage": "genisoimage",
        "openssl": "openssl",
    },
    "brew": {
        "qemu-img": "qemu",
        "virt-install": "virt-manager",
        "virsh": "libvirt",
        "cloud-localds": "cdrtools",
        "genisoimage": "cdrtools",
        "openssl": "openssl",
    },
}

# Paquets fournissant le démon libvirt + l'émulateur QEMU système. Ils sont
# INDISPENSABLES pour exécuter la VM : virsh/virt-install (clients) seuls ne
# créent pas le socket /var/run/libvirt/libvirt-sock.
# On inclut le firmware UEFI (OVMF/edk2) : le boot par défaut est UEFI
# (indispensable pour Debian 13+ ; les images récentes n'ont plus de BIOS).
DAEMON_PACKAGES: dict[str, list[str]] = {
    "apt": ["libvirt-daemon-system", "qemu-system-x86", "ovmf"],
    "dnf": ["libvirt-daemon-kvm", "qemu-kvm", "edk2-ovmf"],
    "pacman": ["libvirt", "qemu-desktop", "dnsmasq", "edk2-ovmf"],
    "zypper": [
        "libvirt-daemon",
        "libvirt-daemon-qemu",
        "qemu-kvm",
        "qemu-ovmf-x86_64",
    ],
    "brew": [],
}

# Émulateurs QEMU système pour architectures non-x86, requis pour --arch
# <arch> sur un hôte d'architecture différente (émulation TCG). Par arch puis
# par gestionnaire de paquets. NB apt : qemu-system-misc ne contient PAS s390x
# (alpha/avr/… seulement) -> paquet dédié qemu-system-s390x ; qemu-system-arm
# fournit qemu-system-aarch64 ; l'arm64 exige aussi le firmware UEFI AAVMF.
EMULATOR_PACKAGES: dict[str, dict[str, list[str]]] = {
    "s390x": {
        "apt": ["qemu-system-s390x"],
        "dnf": ["qemu-system-s390x"],
        "pacman": ["qemu-emulators-full"],
        "zypper": ["qemu-s390"],
        "brew": [],
    },
    "arm64": {
        "apt": ["qemu-system-arm", "qemu-efi-aarch64"],
        "dnf": ["qemu-system-aarch64", "edk2-aarch64"],
        "pacman": ["qemu-emulators-full", "edk2-aarch64"],
        "zypper": ["qemu-arm", "qemu-uefi-aarch64"],
        "brew": [],
    },
}

# Binaire émulateur par arch (détection de présence).
EMULATOR_BINARY: dict[str, str] = {
    "s390x": "qemu-system-s390x",
    "arm64": "qemu-system-aarch64",
}

# Firmwares UEFI AAVMF possibles (arm64) : au moins un doit exister.
AARCH64_FIRMWARE_PATHS: tuple[str, ...] = (
    "/usr/share/AAVMF/AAVMF_CODE.fd",
    "/usr/share/AAVMF/AAVMF_CODE.no-secboot.fd",
    "/usr/share/edk2/aarch64/QEMU_EFI.fd",
    "/usr/share/edk2/aarch64/QEMU_EFI-silent.fd",
    "/usr/share/qemu-efi-aarch64/QEMU_EFI.fd",
    "/usr/share/edk2-armvirt/aarch64/QEMU_EFI.fd",
)

# Gestionnaires de paquets, dans l'ordre de préférence :
# (clé TOOL_PACKAGES, binaire à détecter, commande d'installation, sudo, refresh)
PKG_MANAGERS: tuple[tuple[str, str, list[str], bool, list[str] | None], ...] = (
    (
        "apt",
        "apt-get",
        ["apt-get", "install", "-y"],
        True,
        ["apt-get", "update"],
    ),
    ("dnf", "dnf", ["dnf", "install", "-y"], True, None),
    (
        "pacman",
        "pacman",
        ["pacman", "-S", "--needed", "--noconfirm"],
        True,
        None,
    ),
    (
        "zypper",
        "zypper",
        ["zypper", "--non-interactive", "install"],
        True,
        None,
    ),
    ("brew", "brew", ["brew", "install"], False, None),
)

# Réinstallation forcée (--setup-host --force-reinstall), par gestionnaire.
# La commande d'installation ordinaire saute ce qui est déjà posé
# (« --needed », « déjà la version la plus récente »), y compris un paquet
# dont l'installation a été interrompue et dont il manque des fichiers.
#
# pacman : « --overwrite * » parce qu'un pacman tué pendant l'extraction
# laisse des fichiers sur le disque que sa base ne connaît pas encore, et le
# pacman suivant refuse alors le paquet (« exists in filesystem »). Le joker
# ne vaut que pour les fichiers des paquets de la transaction.
REINSTALL_COMMANDS: dict[str, list[str]] = {
    "apt": ["apt-get", "install", "-y", "--reinstall"],
    "dnf": ["dnf", "reinstall", "-y"],
    "pacman": ["pacman", "-S", "--noconfirm", "--overwrite", "*"],
    "zypper": ["zypper", "--non-interactive", "install", "--force"],
    "brew": ["brew", "reinstall"],
}

# Commandes passées AVANT la réinstallation, chacune suivie de la liste des
# paquets. dnf et brew refusent de réinstaller un paquet absent : installer
# d'abord. dnf refuse aussi de réinstaller une version que ses dépôts ne
# servent plus (ils ne gardent que la dernière) : mettre à jour ensuite, pour
# que la version installée soit celle qu'il peut retélécharger.
REINSTALL_PREPARE: dict[str, list[list[str]]] = {
    "dnf": [["dnf", "install", "-y"], ["dnf", "upgrade", "-y"]],
    "brew": [["brew", "install"]],
}

# Paquets qui PORTENT les binaires, sous les métapaquets de DAEMON_PACKAGES :
# une réinstallation n'agit que sur les paquets nommés, jamais sur leurs
# dépendances déjà posées. Réinstaller « qemu-desktop » (pacman) ou
# « libvirt-daemon-system » (apt) ne répare ni l'émulateur ni libvirtd. Seuls
# ceux que le gestionnaire connaît sur cet hôte sont ajoutés : un nom absent
# d'une version de la distribution ferait échouer toute la commande.
REINSTALL_EXTRA: dict[str, list[str]] = {
    "apt": [
        "libvirt-daemon",
        "libvirt-daemon-driver-qemu",
        "libvirt0",
        "qemu-system-x86",
        "qemu-system-common",
        "qemu-system-data",
    ],
    "dnf": [
        "libvirt-daemon",
        "libvirt-daemon-driver-qemu",
        "libvirt-libs",
        "qemu-system-x86-core",
        "qemu-common",
    ],
    "pacman": ["qemu-system-x86", "qemu-base", "qemu-common"],
    "zypper": [
        "libvirt-daemon-driver-qemu",
        "libvirt-libs",
        "qemu-x86",
        "qemu",
    ],
    "brew": [],
}

# Fichiers dont le paquet propriétaire est ajouté à la réinstallation, quel
# que soit son nom sur cette version de la distribution. Complète
# REINSTALL_EXTRA quand un paquet a été renommé ou scindé.
REINSTALL_KEY_FILES: tuple[str, ...] = (
    "qemu-system-x86_64",
    "libvirtd",
    "virsh",
    "qemu-img",
    "virt-install",
)

# Verrou de la base pacman. Un pacman tué en pleine transaction le laisse
# derrière lui, et tout pacman suivant échoue sur « unable to lock database ».
PACMAN_LOCK = "/var/lib/pacman/db.lck"
# Base locale de pacman : un répertoire par paquet installé, qui reçoit son
# « desc » une fois les fichiers extraits. Un répertoire sans « desc » est une
# installation interrompue, et pacman refuse toute transaction qui le touche.
PACMAN_LOCAL_DB = "/var/lib/pacman/local"


def detect_pkg_manager() -> tuple[str, list[str], bool, list[str] | None] | None:
    """Retourne (clé, cmd d'install, use_sudo, cmd de refresh) ou None."""
    for key, binary, install_cmd, use_sudo, refresh in PKG_MANAGERS:
        if shutil.which(binary):
            return key, install_cmd, use_sudo, refresh
    return None


def missing_tools() -> list[str]:
    """Binaires requis absents du PATH (dont un outil de seed si aucun présent)."""
    missing = [t for t in REQUIRED_TOOLS if shutil.which(t) is None]
    if not any(shutil.which(t) for t in SEED_TOOLS):
        missing.append(SEED_TOOLS[0])  # on installera cloud-localds
    return missing


def prompt_yes_no(question: str, default: bool = True) -> bool:
    """Question oui/non. Lit /dev/tty pour rester visible même si stdout est
    redirigé (cas d'un lancement depuis le menu todo)."""
    suffix = " [O/n] " if default else " [o/N] "
    prompt = question + suffix
    try:
        with open("/dev/tty", "r+") as tty:
            tty.write(prompt)
            tty.flush()
            ans = tty.readline().strip().lower()
    except OSError:
        try:
            ans = input(prompt).strip().lower()
        except EOFError:
            return default
    if not ans:
        return default
    return ans in ("o", "oui", "y", "yes")


def daemon_missing() -> bool:
    """Vrai si le démon libvirt OU l'émulateur QEMU système est absent."""
    libvirtd = shutil.which("libvirtd") or any(
        os.path.exists(p) for p in ("/usr/sbin/libvirtd", "/usr/bin/libvirtd")
    )
    emulator = (
        shutil.which("qemu-system-x86_64")
        or shutil.which("qemu-system-x86")
        or shutil.which("kvm")
    )
    return not (libvirtd and emulator)


def libvirt_ready(use_sudo: bool) -> bool:
    """Vrai si l'hyperviseur qemu:///system répond (démon libvirt démarré)."""
    if shutil.which("virsh") is None:
        return False
    cmd = (sudo_argv() if use_sudo else []) + [
        "virsh",
        "-c",
        "qemu:///system",
        "version",
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def ensure_libvirt_service(runner: Runner) -> None:
    """S'assure que le démon libvirt tourne ; sinon le démarre puis vérifie."""
    if libvirt_ready(runner.libvirt_sudo):
        return
    if shutil.which("systemctl"):
        print("  Démarrage du démon libvirt (systemctl enable --now libvirtd)…")
        runner.run(
            ["systemctl", "enable", "--now", "libvirtd"],
            privileged=True,
            check=False,
        )
        runner.run(
            ["systemctl", "start", "libvirtd.socket"],
            privileged=True,
            check=False,
        )
    # Le socket peut mettre un instant à apparaître. Tant qu'il manque, le
    # sondage de libvirt_needs_sudo() conclut « sudo », à tort : il est
    # refait à chaque tour, sans sudo d'abord, et oublié une fois le démon
    # joint, pour que la suite le refasse sur un démon qui répond.
    for _ in range(10):
        libvirt_sudo_reset()
        if libvirt_ready(runner.libvirt_sudo):
            libvirt_sudo_reset()
            return
        time.sleep(1)
    sys.exit(
        "Erreur : impossible de se connecter à l'hyperviseur libvirt"
        " (/var/run/libvirt/libvirt-sock).\n"
        "  Le démon libvirtd n'est pas démarré. Essayez :\n"
        "    sudo systemctl enable --now libvirtd\n"
        "  puis vérifiez : sudo virsh -c qemu:///system version"
    )


def invoking_user() -> str:
    """Utilisateur réel derrière l'appel, même sous sudo."""
    return os.environ.get("SUDO_USER") or getpass.getuser()


def ensure_libvirt_group(runner: Runner) -> bool:
    """Ajoute l'utilisateur au groupe libvirt. Renvoie True s'il l'était déjà.

    SANS ce groupe, les clients libvirt d'un utilisateur non root retombent sur
    « qemu:///session », où le réseau « default » N'EXISTE PAS : virt-install
    échoue alors sur « --network network=default » alors que tous les paquets
    sont pourtant installés. C'est le trou qui manquait au profil
    « ERPLibre Déploiement » : il installait QEMU sans jamais rendre
    qemu:///system accessible.
    """
    user = invoking_user()
    if user == "root":
        return True
    lst_group = []
    for group in ("libvirt", "kvm"):
        try:
            grp.getgrnam(group)
        except KeyError:
            continue  # groupe absent sur cette distro
        try:
            if user in grp.getgrnam(group).gr_mem:
                continue
        except KeyError:
            pass
        lst_group.append(group)
    if not lst_group:
        print(f"  Utilisateur « {user} » déjà dans les groupes libvirt/kvm.")
        return True
    for group in lst_group:
        print(f"  Ajout de « {user} » au groupe « {group} »…")
        runner.run(["usermod", "-aG", group, user], privileged=True, check=False)
    return False


def kernel_modules_stale() -> str:
    """Renvoie un message si les modules du noyau EN COURS ont disparu.

    Sur une distro roulante, « make install_os » met le noyau à jour et le
    gestionnaire de paquets SUPPRIME /lib/modules/<noyau en cours>. Tant qu'on
    n'a pas redémarré, « modprobe bridge » échoue et libvirt ne peut pas créer
    virbr0 : « Unable to create bridge virbr0: Package not installed ». Aucun
    paquet ne corrige ça, seul un redémarrage le fait — d'où ce diagnostic.
    """
    if not shutil.which("uname"):
        return ""
    running = os.uname().release
    path_module = f"/lib/modules/{running}"
    if os.path.isdir(path_module):
        return ""
    return (
        f"Le noyau en cours ({running}) n'a plus ses modules "
        f"({path_module} absent) : il a été mis à jour depuis le démarrage.\n"
        "  libvirt ne pourra pas créer le pont virbr0 tant que la machine\n"
        "  n'aura pas REDÉMARRÉ. Redémarrez, puis relancez --setup-host."
    )


def ensure_ssh_key(runner: Runner) -> None:
    """Garantit que l'utilisateur possède une clé publique SSH.

    Sans clé, cloud-init ne peut en injecter aucune dans la VM créée : elle
    démarre sans accès SSH et l'orchestrateur ne peut plus vérifier son état.
    On en génère donc une (ed25519, sans passphrase) quand il n'y en a pas.

    La clé doit appartenir à l'UTILISATEUR, pas à root : sous sudo, « ~ »
    désigne /root et la clé y serait inutilisable.
    """
    user = invoking_user()
    home = os.path.expanduser(f"~{user}")
    ssh_dir = os.path.join(home, ".ssh")
    for name in ("id_ed25519.pub", "id_rsa.pub"):
        path_pub = os.path.join(ssh_dir, name)
        if os.path.exists(path_pub):
            print(f"  Clé SSH déjà présente : {path_pub}")
            return

    path_key = os.path.join(ssh_dir, "id_ed25519")
    print(f"  Génération d'une clé SSH ed25519 pour « {user} »…")
    # sudo -u : on exécute EN TANT QUE l'utilisateur, pour que la clé et le
    # répertoire lui appartiennent même quand --setup-host tourne sous sudo.
    prefix = ["sudo", "-u", user] if os.geteuid() == 0 and user != "root" else []
    runner.run(prefix + ["mkdir", "-p", "-m", "700", ssh_dir], check=False)
    runner.run(
        prefix
        + [
            "ssh-keygen",
            "-t",
            "ed25519",
            "-N",
            "",
            "-q",
            "-f",
            path_key,
            "-C",
            f"erplibre-deploy@{socket.gethostname()}",
        ],
        check=False,
    )
    if not runner.dry_run and os.path.exists(f"{path_key}.pub"):
        print(f"  Clé créée : {path_key}.pub")


def schedule_reboot(runner: Runner) -> None:
    """Programme un redémarrage DIFFÉRÉ et détaché de la session courante.

    Un « systemctl reboot » immédiat tuerait le SSH de l'installation, et
    l'orchestrateur compterait la VM en échec alors que tout s'est bien passé.
    On laisse donc quelques secondes pour que la commande distante rende la
    main proprement.
    """
    if shutil.which("systemd-run"):
        runner.run(
            ["systemd-run", "--on-active=5", "systemctl", "reboot"],
            privileged=True,
            check=False,
        )
        return
    runner.run(["shutdown", "-r", "+1"], privileged=True, check=False)


def setup_host(
    runner: Runner,
    assume_yes: bool,
    no_install: bool,
    reboot_if_needed: bool = False,
    assume_yes_reboot: bool = False,
    force_reinstall: bool = False,
) -> None:
    """Prépare l'hôte à faire tourner des VM : paquets, démon, groupe, réseau.

    Point d'entrée unique du profil d'installation « ERPLibre Déploiement ».
    Il réutilise les mêmes fonctions que le déploiement, donc les noms de
    paquets restent définis à UN SEUL endroit (TOOL_PACKAGES /
    DAEMON_PACKAGES) et restent valides pour apt, dnf, pacman, zypper et brew.

    `force_reinstall` réinstalle d'abord tous ces paquets, même présents :
    une installation interrompue laisse des binaires en place et passe pour
    complète. Incompatible avec `no_install`, qui interdit toute installation.
    """
    print("\n== Préparation de l'hôte pour QEMU/libvirt ==")
    if force_reinstall:
        if no_install:
            sys.exit(
                "Erreur : --force-reinstall et --no-install-deps se"
                " contredisent ; retirez l'une des deux options."
            )
        reinstall_host_packages(runner, assume_yes)
    # ensure_tools installe les clients ET, si le démon manque, les paquets de
    # DAEMON_PACKAGES (qemu système + libvirt + firmware UEFI), puis démarre le
    # service. ensure_emulator ne sert QU'À l'émulation croisée (arm64 sur x86)
    # et n'a pas de clé pour l'architecture hôte.
    ensure_tools(runner, assume_yes, no_install, force_daemon=True)
    ensure_libvirt_service(runner)
    already_in_group = ensure_libvirt_group(runner)
    ensure_ssh_key(runner)
    # Diagnostiqué AVANT le réseau : sans les modules du noyau en cours, le
    # pont virbr0 est impossible et l'erreur de virsh est indéchiffrable.
    stale = kernel_modules_stale()
    if stale:
        print(f"\n⚠ {stale}")
    ensure_network("default", runner)

    if runner.dry_run:
        print("\n[dry-run] Rien n'a été modifié, vérification ignorée.")
        return

    print("\n== Vérification ==")
    ok = libvirt_ready(runner.libvirt_sudo)
    print(f"  hyperviseur qemu:///system : {'OK' if ok else 'INJOIGNABLE'}")
    active, autostart = network_state("default", runner.libvirt_sudo)
    # Le sous-réseau est dit ICI parce que c'est de lui que les VM tireront
    # leur adresse : déplacé, il n'est plus celui que la documentation de
    # libvirt fait attendre.
    cidr = network_cidr("default", runner.libvirt_sudo)
    print(
        f"  réseau libvirt « default »  : "
        f"{'actif' if active else 'INACTIF'}"
        f" / {'autostart' if autostart else 'PAS autostart'}"
        + (f" / {cidr}" if cidr else "")
    )
    if not active and stale:
        # Le réseau est déjà « autostart » : après le redémarrage, libvirt le
        # monte tout seul avec les modules du nouveau noyau. Un seul reboot
        # suffit donc à rendre l'hôte utilisable, sans repasser par ici.
        if reboot_if_needed:
            # Le consentement à installer des paquets ne vaut PAS consentement
            # à redémarrer : assume_yes couvre pacman, jamais la machine de
            # celui qui l'a tapé. Une provision sans personne devant l'écran
            # passe --assume-yes-reboot, qui dit explicitement l'autre chose.
            if assume_yes_reboot or prompt_yes_no(
                "\n↻ Redémarrer MAINTENANT ? C'est la seule façon de"
                " retrouver les modules du noyau. Au retour, le réseau"
                " « default » démarrera seul (autostart déjà actif).",
                default=False,
            ):
                print("\n↻ Redémarrage programmé (dans quelques secondes).")
                schedule_reboot(runner)
                return
            sys.exit(
                "Erreur : l'hôte n'est pas prêt, redémarrage refusé.\n"
                f"  {stale}\n"
                "  Redémarrez quand vous le voudrez, puis relancez"
                " --setup-host."
            )
        sys.exit(f"Erreur : l'hôte n'est pas prêt.\n  {stale}")

    if not (ok and active):
        sys.exit(
            "Erreur : l'hôte n'est pas prêt.\n"
            + (f"  {stale}\n" if stale else "")
            + "  Sinon vérifiez :\n"
            "    sudo systemctl enable --now libvirtd\n"
            "    sudo virsh -c qemu:///system net-start default"
        )
    if not already_in_group:
        print(
            f"\n⚠ « {invoking_user()} » vient d'être ajouté au groupe libvirt."
            " Les groupes ne s'appliquent qu'aux NOUVELLES sessions :"
            " reconnectez-vous (ou « newgrp libvirt »), sinon virt-install"
            " continuera d'utiliser qemu:///session et le réseau « default »"
            " restera introuvable."
        )
    print("\nHôte prêt.")


def ensure_tools(
    runner: Runner,
    assume_yes: bool,
    no_install: bool,
    force_daemon: bool = False,
) -> None:
    """Vérifie outils, démon libvirt et émulateur ; installe/démarre ce qui
    manque, puis vérifie la connexion à l'hyperviseur.

    `force_daemon` passe DAEMON_PACKAGES à l'installation ordinaire même quand
    le démon répond déjà : un libvirt posé sans dnsmasq fait répondre
    daemon_missing() faux, et dnsmasq ne s'installe jamais -> « Failed to
    start network default ». L'installation ordinaire saute ce qui est déjà
    là, ce qui rend l'appel bon marché ; c'est aussi pourquoi elle ne répare
    pas un paquet présent mais incomplet — reinstall_host_packages() le fait.
    """
    missing = missing_tools()
    need_daemon = daemon_missing() or force_daemon

    # Tout est là et l'hyperviseur répond : rien à faire.
    if not missing and not need_daemon and libvirt_ready(runner.libvirt_sudo):
        return

    pm = detect_pkg_manager()
    if pm is None:
        sys.exit(
            "  Gestionnaire de paquets non reconnu "
            "(apt/dnf/pacman/zypper/brew).\n"
            "  Installez manuellement : " + ", ".join(missing)
        )
    pm_key, install_cmd, use_sudo, refresh = pm

    pkg_map = TOOL_PACKAGES[pm_key]
    packages = [pkg_map.get(t, t) for t in missing]
    if need_daemon:
        packages += DAEMON_PACKAGES.get(pm_key, [])
    packages = list(dict.fromkeys(packages))  # dédoublonne, ordre gardé

    if packages:
        label = list(missing)
        if need_daemon:
            label.append("démon libvirt / émulateur QEMU")
        print("  Composants manquants : " + ", ".join(label))

        if no_install:
            sys.exit(
                "  Installation automatique désactivée (--no-install-deps).\n"
                "  Installez manuellement : " + " ".join(packages)
            )

        full_cmd = install_cmd + packages
        printable = " ".join(full_cmd)
        if use_sudo and runner.use_sudo:
            printable = "sudo " + printable

        print(f"  Gestionnaire détecté : {pm_key}")
        print(f"  Commande d'installation : {printable}")

        if not assume_yes and not prompt_yes_no(
            "  Installer ces dépendances maintenant ?"
        ):
            sys.exit("  Installation refusée.\n  Commande manuelle : " + printable)

        if refresh:
            runner.run(refresh, privileged=use_sudo, check=False)
        runner.run(full_cmd, privileged=use_sudo)

        still = missing_tools()
        # Repli : si seul l'outil de seed manque encore (le nom du paquet
        # cloud-localds varie selon la distro), tente genisoimage.
        if still == [SEED_TOOLS[0]]:
            alt = pkg_map.get("genisoimage", "genisoimage")
            print(f"  Repli sur {alt} (autre outil de seed cloud-init)…")
            runner.run(install_cmd + [alt], privileged=use_sudo, check=False)
            still = missing_tools()
        if still:
            sys.exit(
                "  Outils toujours absents après installation : "
                + ", ".join(still)
                + f"\n  Essayez manuellement : {printable}"
            )
        print("  Dépendances installées avec succès.")

    # Démarre le démon (si nécessaire) et vérifie l'accès à l'hyperviseur.
    ensure_libvirt_service(runner)


def _query(cmd: list[str]) -> tuple[int, str]:
    """(code, stdout) d'une requête en lecture au gestionnaire de paquets.

    Sans sudo : interroger la base des paquets ne demande aucun droit. Un
    outil absent rend (127, "") plutôt que de lever.
    """
    try:
        res = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except OSError:
        return 127, ""
    return res.returncode, res.stdout


def package_known(pm_key: str, pkg: str) -> bool:
    """Vrai si le gestionnaire tient ce paquet pour posé, même à moitié.

    Sous apt, « half-installed » et « unpacked » comptent : ce sont justement
    les paquets qu'une installation interrompue laisse derrière elle. Un
    paquet retiré dont il ne reste que la configuration ne compte pas.
    """
    if pm_key == "apt":
        code, out = _query(["dpkg-query", "-W", "-f=${db:Status-Status}", pkg])
        return code == 0 and out.strip() not in (
            "",
            "not-installed",
            "config-files",
        )
    if pm_key == "pacman":
        return _query(["pacman", "-Q", pkg])[0] == 0
    if pm_key in ("dnf", "zypper"):
        return _query(["rpm", "-q", pkg])[0] == 0
    return False


def file_owner(pm_key: str, path: str) -> list[str]:
    """Paquets propriétaires de ce fichier selon la base du gestionnaire.

    Liste vide quand la base ne le connaît pas ou que le gestionnaire n'a pas
    de requête par fichier (brew). La sortie de dpkg peut nommer plusieurs
    paquets, porter l'architecture — « a:amd64, b: /chemin » — et ajouter
    des lignes de détournement, qui ne nomment aucun propriétaire.
    """
    if pm_key == "apt":
        code, out = _query(["dpkg-query", "-S", path])
        if code != 0:
            return []
        noms = []
        for ligne in out.splitlines():
            # « diversion by X from: » et « diversion by X to: » décrivent
            # un détournement, pas un propriétaire.
            if ligne.startswith("diversion by "):
                continue
            tete = ligne.rsplit(": ", 1)[0]
            noms += [n.strip().split(":")[0] for n in tete.split(",")]
        return [n for n in noms if n]
    if pm_key == "pacman":
        code, out = _query(["pacman", "-Qqo", path])
    elif pm_key in ("dnf", "zypper"):
        code, out = _query(["rpm", "-qf", "--qf", "%{NAME}\n", path])
    else:
        return []
    return out.split() if code == 0 else []


def _key_file_paths() -> list[str]:
    """Chemins présents des binaires de REINSTALL_KEY_FILES.

    Le chemin tel que trouvé et sa cible réelle : sous usrmerge, la base de
    dpkg peut connaître l'un sans l'autre. libvirtd vit souvent dans
    /usr/sbin, hors du PATH d'un utilisateur ordinaire.
    """
    chemins = []
    for nom in REINSTALL_KEY_FILES:
        trouve = shutil.which(nom) or next(
            (p for p in (f"/usr/sbin/{nom}", f"/usr/bin/{nom}") if os.path.exists(p)),
            None,
        )
        if trouve:
            chemins += [trouve, os.path.realpath(trouve)]
    return list(dict.fromkeys(chemins))


def host_packages(pm_key: str) -> list[str]:
    """Paquets QEMU/libvirt de l'hôte pour ce gestionnaire, sans doublon.

    Les clients de REQUIRED_TOOLS, UN outil de seed — celui qui est déjà
    présent, sinon le premier de SEED_TOOLS — et DAEMON_PACKAGES. Le seed
    présent est gardé tel quel : réinstaller l'autre poserait un paquet que
    l'hôte n'a jamais choisi.

    S'y ajoutent les paquets qui portent réellement les binaires : ceux de
    REINSTALL_EXTRA que le gestionnaire connaît ici, et les propriétaires des
    REINSTALL_KEY_FILES présents. Un paquet porteur absent n'est pas nommé :
    l'installation de son métapaquet le tire comme dépendance.
    """
    pkg_map = TOOL_PACKAGES[pm_key]
    seed = next((s for s in SEED_TOOLS if shutil.which(s)), SEED_TOOLS[0])
    tools = [*REQUIRED_TOOLS, seed]
    packages = [pkg_map.get(t, t) for t in tools]
    packages += DAEMON_PACKAGES.get(pm_key, [])
    packages += [p for p in REINSTALL_EXTRA.get(pm_key, []) if package_known(pm_key, p)]
    for chemin in _key_file_paths():
        packages += file_owner(pm_key, chemin)
    return list(dict.fromkeys(packages))


def pacman_lock_stale() -> bool:
    """Vrai si le verrou pacman existe sans aucun processus pacman vivant.

    Le verrou d'un pacman en cours est légitime : le retirer corromprait sa
    transaction. Seul le verrou sans propriétaire est orphelin.
    """
    if not os.path.exists(PACMAN_LOCK):
        return False
    res = subprocess.run(
        ["pgrep", "-x", "pacman"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return res.returncode != 0


def pacman_broken_entries() -> list[str]:
    """Entrées de la base locale pacman sans « desc » : installations
    interrompues pendant l'extraction. Liste vide si la base est lisible."""
    try:
        noms = sorted(os.listdir(PACMAN_LOCAL_DB))
    except OSError:
        return []
    return [
        os.path.join(PACMAN_LOCAL_DB, n)
        for n in noms
        if os.path.isdir(os.path.join(PACMAN_LOCAL_DB, n))
        and not os.path.exists(os.path.join(PACMAN_LOCAL_DB, n, "desc"))
    ]


def check_pacman_state() -> None:
    """Refuse, avec la commande qui répare, un pacman hors d'état de servir.

    Rien n'est retiré d'office. Un verrou orphelin peut appartenir à un autre
    client de libalpm (pamac, une mise à jour graphique) que pgrep ne voit
    pas ; une entrée de base interrompue ne se retire que si l'opérateur sait
    qu'aucune transaction n'est en cours. Les deux, seul l'opérateur le sait.
    """
    if os.path.exists(PACMAN_LOCK):
        if not pacman_lock_stale():
            sys.exit(
                "  Un pacman est en cours d'exécution : attendez sa fin, puis relancez."
            )
        sys.exit(
            f"  Verrou pacman orphelin : {PACMAN_LOCK}\n"
            "  Aucun pacman ne tourne. Si aucun autre gestionnaire de"
            " paquets (pamac, mise à jour graphique) n'est ouvert,"
            " retirez-le puis relancez :\n"
            f"    sudo rm {PACMAN_LOCK}"
        )
    casses = pacman_broken_entries()
    if casses:
        sys.exit(
            "  Base pacman : installation interrompue, pacman refusera toute"
            " transaction qui touche ces paquets :\n"
            + "".join(f"    {c}\n" for c in casses)
            + "  Retirez ces entrées (les fichiers seront réécrits par la"
            " réinstallation), puis relancez :\n"
            + "".join(f"    sudo rm -r {shlex.quote(c)}\n" for c in casses)
        )


def reinstall_host_packages(runner: Runner, assume_yes: bool) -> None:
    """Réinstalle TOUS les paquets QEMU/libvirt de l'hôte, même présents.

    Répare une installation interrompue que la détection ordinaire, fondée
    sur la présence des binaires, tient pour complète. Remet d'abord en état
    le gestionnaire lui-même : dpkg interrompu sous apt ; sous pacman, un
    verrou orphelin ou une entrée de base interrompue arrête tout avec la
    commande qui répare — sans quoi la réinstallation échoue avant d'avoir
    commencé.
    """
    pm = detect_pkg_manager()
    if pm is None:
        sys.exit(
            "  Gestionnaire de paquets non reconnu "
            "(apt/dnf/pacman/zypper/brew) : réinstallation impossible."
        )
    pm_key, _install_cmd, use_sudo, refresh = pm

    print("\n== Réinstallation forcée des paquets QEMU/libvirt ==")
    if pm_key == "pacman":
        check_pacman_state()
    packages = host_packages(pm_key)

    full_cmd = REINSTALL_COMMANDS[pm_key] + packages
    printable = " ".join(shlex.quote(a) for a in full_cmd)
    if use_sudo and runner.use_sudo:
        printable = "sudo " + printable
    print(f"  Gestionnaire détecté : {pm_key}")
    print(f"  Commande de réinstallation : {printable}")
    if not assume_yes and not prompt_yes_no("  Réinstaller ces paquets maintenant ?"):
        sys.exit("  Réinstallation refusée.\n  Commande manuelle : " + printable)

    if pm_key == "apt":
        # Un dpkg interrompu bloque tout apt-get suivant (« dpkg was
        # interrupted ») ; les dépendances à moitié posées se complètent
        # ensuite. Sans échec fatal : la réinstallation qui suit peut réparer
        # le paquet dont le postinst a échoué.
        runner.run(["dpkg", "--configure", "-a"], privileged=use_sudo, check=False)
        runner.run(
            ["apt-get", "install", "-f", "-y"],
            privileged=use_sudo,
            check=False,
        )
    if refresh:
        runner.run(refresh, privileged=use_sudo, check=False)
    for prep in REINSTALL_PREPARE.get(pm_key, []):
        runner.run(prep + packages, privileged=use_sudo)
    runner.run(full_cmd, privileged=use_sudo)
    print("  Paquets réinstallés.")


def emulator_ready(arch: str) -> bool:
    """Vrai si l'émulateur (et, pour arm64, un firmware UEFI AAVMF) est là."""
    if shutil.which(EMULATOR_BINARY[arch]) is None:
        return False
    if arch == "arm64":
        return any(os.path.exists(p) for p in AARCH64_FIRMWARE_PATHS)
    return True


def ensure_emulator(
    arch: str, runner: Runner, assume_yes: bool, no_install: bool
) -> None:
    """Vérifie l'émulateur QEMU système pour `arch` (et le firmware UEFI pour
    arm64), requis quand on émule une architecture différente de l'hôte ;
    l'installe au besoin via le gestionnaire de paquets."""
    binary = EMULATOR_BINARY[arch]
    if emulator_ready(arch):
        return
    pm = detect_pkg_manager()
    if pm is None:
        sys.exit(
            f"  Émulateur {arch} introuvable ({binary}) et gestionnaire de "
            "paquets non reconnu.\n  Installez-le manuellement."
        )
    pm_key, install_cmd, use_sudo, refresh = pm
    packages = EMULATOR_PACKAGES.get(arch, {}).get(pm_key, [])
    if not packages:
        sys.exit(
            f"  Émulateur {arch} introuvable ({binary}) : installez le paquet "
            "QEMU système correspondant de votre distribution "
            "(+ firmware UEFI pour arm64)."
        )
    full_cmd = install_cmd + packages
    printable = ("sudo " if use_sudo and runner.use_sudo else "") + " ".join(full_cmd)
    print(f"  Émulateur {arch} manquant ({binary}).")
    print(f"  Commande d'installation : {printable}")
    if no_install:
        sys.exit(
            "  Installation automatique désactivée (--no-install-deps).\n"
            "  Installez manuellement : " + printable
        )
    if not assume_yes and not prompt_yes_no(
        f"  Installer l'émulateur {arch} maintenant ?"
    ):
        sys.exit("  Installation refusée.\n  Commande manuelle : " + printable)
    if refresh:
        runner.run(refresh, privileged=use_sudo, check=False)
    runner.run(full_cmd, privileged=use_sudo)
    if not emulator_ready(arch):
        sys.exit(
            f"  Émulateur {arch} ({binary}) ou firmware toujours absent après "
            f"installation.\n  Essayez manuellement : {printable}"
        )
    print(f"  Émulateur {arch} installé avec succès.")


# --------------------------------------------------------------------------- #
# Étapes
# --------------------------------------------------------------------------- #
# Délai (s) par opération réseau : au-delà, on abandonne le miroir courant.
# Sans lui, un miroir injoignable ferait pendre le téléchargement à l'infini.
DOWNLOAD_TIMEOUT = 30


# Reprises d'un transfert COUPÉ, sur le même miroir, avant d'en changer.
# Une image de VM pèse un demi-gigaoctet : une coupure y est bien plus
# probable que sur une page, et repartir de zéro à chaque fois peut ne jamais
# aboutir. Trois essais, puis le miroir suivant.
REPRISES_MAX = 3

# Pause (s) avant de réessayer après une erreur réseau PASSAGÈRE, multipliée
# par le rang de l'essai : 5 s, puis 10 s. Un miroir qui rend 503 ou un lien
# qui flanche se remet rarement dans la seconde ; réessayer aussitôt brûlerait
# les essais pendant la panne même. Une coupure en cours de transfert, elle,
# se reprend sans attendre : le serveur répondait l'instant d'avant.
PAUSE_RESEAU = 5

# Codes HTTP qui disent « pas maintenant » plutôt que « jamais » : ils se
# réessayent sur le même miroir. Tout autre code — 404 en tête — décrit le
# miroir lui-même, et l'on passe au suivant.
HTTP_PASSAGERS = {408, 425, 429, 500, 502, 503, 504}

# Verrous d'image tenus par CE processus, par fil d'exécution : un fil qui
# tient déjà le verrou d'une image le reprend sans attendre. Sans cela,
# verify_sha256 — qui retélécharge sous le verrou — se bloquerait sur le sien.
_VERROUS_TENUS: dict[tuple[int, str], int] = {}


@contextlib.contextmanager
def verrou_image(dest: Path, dry_run: bool = False):
    """Tient le verrou exclusif de l'image `dest` le temps du bloc.

    Plusieurs installations lancées ensemble visent la MÊME image en cache.
    Sans verrou, chacune la constate absente, la télécharge en entier dans le
    même `.part`, et la première à finir le renomme sous le nez des autres :
    elles échouent sur un « No such file or directory » après avoir chacune
    tiré tout le fichier. Sous le verrou, une seule télécharge ; les autres
    attendent, puis trouvent l'image en place.

    Le verrou est un `flock` sur `<dest>.lock`, à côté de l'image : il tombe
    avec le descripteur, donc aussi à la mort du processus, et le fichier
    vide qui reste ne se supprime pas — l'effacer pendant qu'un autre le tient
    rouvrirait la course. flock ne demande aucun droit d'écriture : un
    `.lock` laissé en 0644 par un autre compte — root, souvent — s'ouvre en
    lecture seule et verrouille tout autant. Un fichier ni ouvrable ni
    créable se remplace par `<nom>.lock` dans staging_dir() : un cache qui
    est un pool libvirt n'accepte aucun fichier de l'utilisateur, et ce
    verrou-là exclut au moins les installations du même compte. En voie
    volume, vol-create réserve l'image à pleine taille AVANT que vol-upload
    ne la remplisse : sans verrou, une installation lancée à cet instant la
    verrait complète et vérifierait des octets à moitié écrits. Aucun des
    deux ouvrable : suite sans verrou, avec un avertissement, comme sur un
    système de fichiers sans flock. `dry_run` ne verrouille rien.
    """
    if dry_run:
        yield
        return
    cle = (threading.get_ident(), str(dest))
    if cle in _VERROUS_TENUS:
        _VERROUS_TENUS[cle] += 1
        try:
            yield
        finally:
            _VERROUS_TENUS[cle] -= 1
        return
    chemin = f"{dest}.lock"
    fd = _ouvre_verrou(chemin, staging_dir() / f"{dest.name}.lock")
    if fd is None:
        print(
            f"  ⚠ verrou {chemin} inaccessible : suite SANS verrou, une"
            " installation simultanée sur la même image pourrait la"
            " télécharger en même temps.",
            flush=True,
        )
        yield
        return
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(
                "  Une autre installation télécharge ou vérifie déjà"
                f" {dest.name} : attente de sa fin...",
                flush=True,
            )
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError:
            pass
        _VERROUS_TENUS[cle] = 1
        try:
            yield
        finally:
            del _VERROUS_TENUS[cle]
    finally:
        os.close(fd)


def _ouvre_verrou(chemin: str, repli: Path) -> int | None:
    """Descripteur du fichier de verrou : `chemin` en écriture (créé au
    besoin), sinon en lecture seule s'il existe, sinon `repli` créé dans un
    répertoire de l'utilisateur. None quand aucun ne s'ouvre."""
    try:
        return os.open(chemin, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError:
        pass
    try:
        return os.open(chemin, os.O_RDONLY)
    except OSError:
        pass
    try:
        repli.parent.mkdir(parents=True, exist_ok=True)
        return os.open(repli, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError:
        return None


def erreur_passagere(exc: BaseException) -> bool:
    """L'échec `exc` vaut-il un nouvel essai sur le MÊME miroir ?

    Oui pour ce que le réseau fait subir sans que le miroir y soit pour
    rien : délai dépassé, connexion refusée ou coupée, nom qui ne se résout
    pas, réponse HTTP mal formée ou tronquée, et les codes de HTTP_PASSAGERS.
    Non pour un code HTTP qui décrit le miroir (404, 403...), et non pour une
    erreur LOCALE — disque plein, droits — qu'aucune attente ne corrige.

    Non encore pour ce qui tient à l'URL ou au certificat : une URLError dont
    la raison est un texte vient d'urllib lui-même (« unknown url type »,
    « no host given ») et ne décrit aucun échange réseau ; une InvalidURL non
    plus ; un certificat refusé le sera au prochain essai. Seule exception
    côté TLS : SSLEOFError et SSLZeroReturnError disent une connexion fermée
    en pleine session, une coupure comme une autre. La règle TLS s'applique à
    l'erreur ssl levée seule comme à celle qu'une URLError enveloppe.
    """
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in HTTP_PASSAGERS
    if isinstance(exc, http.client.InvalidURL):
        return False
    raison = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(raison, ssl.SSLError):
        return isinstance(raison, (ssl.SSLEOFError, ssl.SSLZeroReturnError))
    if isinstance(exc, urllib.error.URLError):
        return not isinstance(raison, str)
    return isinstance(
        exc,
        (
            TimeoutError,
            ConnectionError,
            http.client.HTTPException,
        ),
    )


class TelechargementTronque(OSError):
    """Le serveur a annoncé une taille, et la connexion a coupé avant.

    Distinguée d'une erreur réseau ordinaire parce qu'elle se REPREND : les
    octets déjà écrits restent bons, et un « Range » demande la suite."""


def _download_one(url: str, tmp: Path, timeout: int, depuis: int = 0) -> None:
    """Télécharge url -> tmp en streaming, avec timeout et barre de %.

    `depuis` reprend un .part laissé par une coupure. Lève une exception en
    cas d'échec réseau (miroir suivant à essayer)."""
    is_tty = sys.stdout.isatty()
    last_pct = -1
    entetes = {"User-Agent": "erplibre-qemu-deploy"}
    if depuis > 0:
        entetes["Range"] = f"bytes={depuis}-"
    req = urllib.request.Request(url, headers=entetes)
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        # Un serveur qui IGNORE le Range rend 200 et le fichier ENTIER : on
        # repart alors de zéro, sans quoi les octets déjà là seraient doublés
        # et l'image illisible.
        reprise = depuis > 0 and getattr(resp, "status", 200) == 206
        done = depuis if reprise else 0
        total = int(resp.headers.get("Content-Length", 0) or 0)
        if total > 0:
            # En reprise, l'en-tête ne compte que ce qui RESTE.
            total += done
        with open(tmp, "ab" if reprise else "wb") as fh:
            while True:
                chunk = resp.read(1 << 16)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if total <= 0:
                    continue
                pct = min(100, done * 100 // total)
                if pct == last_pct:
                    continue
                last_pct = pct
                # TTY : une ligne réécrite (\r) ; sinon (capturé par le menu
                # todo) au plus 101 lignes, jamais de flot infini.
                if is_tty:
                    print(f"\r    {pct:3d}%", end="", flush=True)
                else:
                    print(f"    {pct:3d}%", flush=True)
    if is_tty:
        print()
    # Vérifie la COMPLÉTUDE : si le serveur a annoncé une taille et qu'on a
    # reçu moins (connexion coupée), le .part est TRONQUÉ. Sans ce contrôle,
    # il était validé comme « complet » -> qcow2 valide mais VIDE (juste
    # l'en-tête) -> VM qui ne boote pas, et cache empoisonné réutilisé ensuite.
    if total > 0 and done < total:
        raise TelechargementTronque(
            f"téléchargement incomplet : {done}/{total} octets reçus "
            "(connexion interrompue)"
        )


def image_en_cache(dest: Path) -> bool:
    """Vrai si `dest` est une image que download_image garderait sans la
    retélécharger : présente et non vide."""
    try:
        return dest.stat().st_size > 0
    except OSError:
        return False


def download_image(
    urls,
    dest: Path,
    dry_run: bool,
    timeout: int = DOWNLOAD_TIMEOUT,
    *,
    remplace: bool = False,
    controle=None,
    runner: Runner | None = None,
    depot: Depot | None = None,
) -> bool:
    """Télécharge l'image (essaie chaque miroir dans l'ordre) si absente du
    cache. Échoue proprement — jamais de blocage infini — grâce au timeout.

    Le téléchargement se fait sous verrou_image : des installations lancées
    ensemble ne tirent l'image qu'une fois, les autres la trouvent en place.

    `remplace` retélécharge une image PRÉSENTE : le transfert va au `.part`,
    renommé par-dessus l'ancienne une fois complet. Le chemin `dest` existe
    donc pendant tout le transfert, et un échec y laisse l'ancienne image.
    L'appelant tient alors déjà le verrou, et juge lui-même de l'image
    présente : aucune revue « déjà là » ne l'en dispense.

    `controle(chemin) -> bool` juge le fichier COMPLET avant qu'il ne prenne
    la place de `dest` : refusé, il est effacé, `dest` reste tel quel — absent
    ou ancienne image — et la fonction rend False sans essayer d'autre miroir.
    Elle rend True dans tous les autres cas où elle revient.

    Un cache qui est un pool libvirt (`depot` en voie volume) reçoit l'image
    par vol-upload, sans root : le transfert va dans `depot.staging(dest)`,
    et l'ancien volume n'est retiré qu'au moment de publier le nouveau,
    transfert achevé et jugé. Un autre répertoire de cache où cet
    utilisateur n'écrit pas — root:root 0755, le cas par défaut — passe par
    `runner` et sudo pour les seuls gestes qui demandent ce droit : voir
    FichierPartiel. Sans sudo possible, le refus se dit AVANT le moindre
    octet tiré, et non comme une panne de réseau."""
    if isinstance(urls, str):
        urls = [urls]
    # Un fichier présent n'est une image complète que si sa publication a
    # fini : un vol-upload coupé laisse un volume de la bonne taille, rempli
    # de zéros ou d'un en-tête qcow2 vide, que rien d'autre ne distingue.
    interrompue = (
        depot is not None
        and dest.exists()
        and depot.publication_interrompue(dest)
    )
    if interrompue:
        print(
            f"  Image en cache incomplète (publication interrompue) :"
            f" retirée, nouveau téléchargement : {dest}",
            flush=True,
        )
        depot.delete(dest)
    if not remplace and not interrompue and image_en_cache(dest):
        size_mb = dest.stat().st_size / 1024 / 1024
        print(
            f"  Image déjà présente ({size_mb:.0f} Mo), téléchargement ignoré : {dest}",
            flush=True,
        )
        return True
    if dry_run:
        print(f"  [dry-run] téléchargement {urls[0]} -> {dest}", flush=True)
        return True

    volume = depot is not None and depot.mode == "volume"
    cible = depot.staging(dest).parent if volume else dest.parent
    try:
        cible.mkdir(parents=True, exist_ok=True)
    except PermissionError:
        # Un répertoire de cache absent, sous un parent de root, se crée
        # avec le même droit que le reste du dépôt de l'image : sudo quand il
        # est permis. En voie volume, libvirtd reçoit l'image et rien ne se
        # crée ici avec sudo.
        if not volume and runner is not None and runner.use_sudo:
            runner.run(["mkdir", "-p", "--", str(cible)], privileged=True)
        else:
            sys.exit(
                f"\nPermission refusée pour écrire dans {cible}.\n"
                "  Relancez avec sudo, ou choisissez --image-dir vers un"
                " dossier accessible en écriture."
            )
    # En voie volume, libvirtd écrit pour l'appelant : ni sudo, ni verrou
    # posé à côté de l'image (verrou_image se replie dans staging_dir()).
    if not volume and not os.access(dest.parent, os.W_OK):
        _exige_sudo(dest, runner, remplace)
        # Le verrou se crée ici avec le même droit que le reste : sans lui,
        # deux installations sans droit d'écriture viseraient ensemble le
        # même `.part`. touch ne remplace pas un fichier existant, donc pas
        # l'inode qu'un autre processus tient peut-être déjà.
        verrou = Path(f"{dest}.lock")
        if not verrou.exists():
            runner.run(["touch", "--", str(verrou)], privileged=True)
    with verrou_image(dest):
        # Revue SOUS le verrou : l'installation qui le tenait vient peut-être
        # de poser l'image. Le .part, lui, n'est jamais visé par deux
        # processus à la fois.
        if not remplace and image_en_cache(dest):
            print(
                f"  Image posée entre-temps par une autre installation : {dest}",
                flush=True,
            )
            return True
        return _telecharge_miroirs(
            urls,
            dest,
            timeout,
            remplace=remplace,
            controle=controle,
            runner=runner,
            depot=depot,
        )


def _exige_sudo(dest: Path, runner: Runner | None, remplace: bool) -> None:
    """Quitte avec un message clair quand l'écriture dans le répertoire de
    `dest` est refusée et qu'aucun sudo ne peut s'en charger.

    Sans ce contrôle, l'ouverture du `.part` échoue sur « Permission
    denied », comptée comme l'échec du miroir : le message final invite à
    vérifier la connectivité, alors que le remède est le droit d'écrire."""
    if runner is not None and runner.use_sudo:
        return
    bloque = repertoire_a_root(dest.parent)
    detail = f" ({bloque[1]} {bloque[2]})" if bloque else ""
    garde = f"\n  L'ancienne image reste en place : {dest}" if remplace else ""
    sys.exit(
        f"\nÉcriture refusée dans {dest.parent}{detail} : l'image ne peut"
        " pas y être posée.\n"
        "  Relancez avec sudo (et sans --no-sudo), ou choisissez --image-dir"
        " vers un dossier accessible en écriture." + garde
    )


class FichierPartiel:
    """Le fichier où arrive le transfert (`chemin`), et ce qu'il subit : être
    vidé, mesuré, posé à la place de l'image, ou retiré.

    Répertoire accessible en écriture : `<image>.part`, effacé en arrivant.
    Un `.part` qui ne s'efface pas — laissé par un autre compte dans un
    répertoire à sticky bit, ou devenu un répertoire — ne bloque rien : le
    transfert part vers un nom neuf du même répertoire (mkstemp), et le
    renommage final reste atomique, sur le même système de fichiers.

    Répertoire refusé à cet utilisateur : sudo crée le `.part` vide à son nom
    à lui (install -o), le transfert s'y écrit sans aucun droit de plus, et
    sudo fait le reste — le chown vers le propriétaire du répertoire, puis le
    mv, atomique lui aussi. Le `.part` d'un autre compte s'efface alors avec
    ce même droit avant d'être recréé. Tout se trace par Runner : la commande
    s'affiche, et la raison de sudo se dit avant l'invite.

    Cache qui est un pool libvirt (`depot` en voie volume) : le transfert
    s'écrit dans `depot.staging(dest)`, un répertoire de l'utilisateur, et
    se pose par `depot.publish` — vol-create puis vol-upload, sans root."""

    def __init__(
        self,
        dest: Path,
        runner: Runner | None = None,
        depot: Depot | None = None,
    ) -> None:
        self.dest = dest
        self.chemin = dest.with_suffix(dest.suffix + ".part")
        self.runner = None
        self.depot = None
        if depot is not None and depot.mode == "volume":
            self.depot = depot
            self.chemin = depot.staging(dest)
            self.chemin.unlink(missing_ok=True)
        elif os.access(dest.parent, os.W_OK):
            self._prend_direct()
        else:
            self.runner = runner
            self._sudo(["rm", "-f", "--", str(self.chemin)])
            self._sudo(
                [
                    "install",
                    "-m",
                    "0644",
                    "-o",
                    str(os.getuid()),
                    "-g",
                    str(os.getgid()),
                    "/dev/null",
                    str(self.chemin),
                ]
            )

    def _sudo(self, cmd: list[str], check: bool = True) -> None:
        self.runner.run(cmd, privileged=True, check=check)

    def _prend_direct(self) -> None:
        try:
            self.chemin.unlink(missing_ok=True)
        except OSError as exc:
            fd, nom = tempfile.mkstemp(
                prefix=f"{self.dest.name}.",
                suffix=".part",
                dir=self.dest.parent,
            )
            os.close(fd)
            print(
                f"  ⚠ {self.chemin.name} ne s'efface pas"
                f" ({exc.strerror or exc}) : transfert vers {Path(nom).name},"
                " le reste est à retirer avec le droit de qui l'a créé.",
                flush=True,
            )
            self.chemin = Path(nom)

    @property
    def direct(self) -> bool:
        """Vrai quand cet utilisateur écrit lui-même l'image à sa place."""
        return self.runner is None and self.depot is None

    def vide(self) -> None:
        """Ramène le transfert à zéro octet : un nouveau miroir ne reprend
        jamais les octets d'un autre."""
        if self.runner is None:
            self.chemin.unlink(missing_ok=True)
        else:
            os.truncate(self.chemin, 0)

    def taille(self) -> int:
        return self.chemin.stat().st_size if self.chemin.exists() else 0

    def pose(self) -> None:
        """Renomme le fichier complet par-dessus `dest` ; en voie volume, le
        publie par vol-upload puis retire la copie de l'utilisateur."""
        if self.depot is not None:
            try:
                self.depot.publish(self.chemin, self.dest)
            finally:
                # Réussie ou non, l'étape ne resservira pas : chaque passage
                # retélécharge depuis zéro, et elle pèse la taille de
                # l'image.
                self.chemin.unlink(missing_ok=True)
            return
        if self.runner is None:
            self.chemin.replace(self.dest)
            return
        infos = self.dest.parent.stat()
        self._sudo(["chown", f"{infos.st_uid}:{infos.st_gid}", "--", str(self.chemin)])
        self._sudo(["mv", "-f", "--", str(self.chemin), str(self.dest)])

    def retire(self) -> None:
        if self.runner is None:
            self.chemin.unlink(missing_ok=True)
        else:
            self._sudo(["rm", "-f", "--", str(self.chemin)], check=False)


def _motif(exc: BaseException) -> str:
    """Une ligne qui dit l'échec : « HTTP 404 » plutôt que la représentation
    complète de HTTPError, et le nom de la classe quand le message est vide
    (certaines coupures n'en portent aucun)."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    return str(exc) or type(exc).__name__


def _telecharge_miroirs(
    urls,
    dest: Path,
    timeout: int,
    *,
    remplace: bool = False,
    controle=None,
    runner: Runner | None = None,
    depot: Depot | None = None,
) -> bool:
    """Essaie chaque miroir de `urls` dans l'ordre jusqu'à poser `dest`, par
    `depot` en voie volume (voir download_image).

    Appelée sous verrou_image. Sur chaque miroir, REPRISES_MAX essais : une
    coupure en cours de transfert se reprend aussitôt par « Range », une
    erreur passagère (erreur_passagere) attend PAUSE_RESEAU s fois le rang de
    l'essai, puis reprend aussi là où le .part s'est arrêté. Un échec qui
    décrit le miroir — 404 en tête — passe au suivant sans insister. Quitte
    le processus (sys.exit) quand aucun miroir n'a abouti ; `remplace` (voir
    download_image) n'y change que la commande manuelle proposée. Rend False
    quand `controle` refuse le fichier complet, True quand il est posé."""
    part = FichierPartiel(dest, runner, depot)
    errors = []
    had_404 = False
    for i, url in enumerate(urls, 1):
        tag = "" if len(urls) == 1 else f" (miroir {i}/{len(urls)})"
        print(f"  Téléchargement{tag} : {url}", flush=True)
        # Le .part survit entre deux essais d'un même miroir : les octets
        # déjà écrits restent bons. Il part dès qu'on abandonne le miroir, un
        # autre serveur n'ayant aucune raison de servir les mêmes octets. Un
        # .part trouvé en arrivant est le reste d'un processus mort — sous le
        # verrou, personne d'autre ne l'écrit : un essai qui échoue avant
        # d'avoir rien écrit en reprendrait sinon les octets au suivant.
        part.vide()
        for essai in range(1, REPRISES_MAX + 1):
            depuis = part.taille()
            try:
                _download_one(url, part.chemin, timeout, depuis if essai > 1 else 0)
                # Jugé AVANT le renommage : refusé, il n'a jamais remplacé
                # l'image en place. Un autre miroir n'est pas essayé, la
                # somme publiée étant la même pour tous.
                if controle is None or controle(part.chemin):
                    part.pose()
                    return True
            except Exception as exc:
                # Une HTTPError porte la réponse ouverte : la fermer avant de
                # réessayer, sans quoi chaque essai laisse une socket derrière.
                if isinstance(exc, urllib.error.HTTPError):
                    exc.close()
                tronque = isinstance(exc, TelechargementTronque)
                if essai < REPRISES_MAX and (tronque or erreur_passagere(exc)):
                    recus = part.taille()
                    if tronque:
                        print(
                            f"\n  Coupé à {recus} octets, reprise"
                            f" {essai}/{REPRISES_MAX - 1}...",
                            flush=True,
                        )
                    else:
                        pause = PAUSE_RESEAU * essai
                        print(
                            f"\n  Erreur passagère : {_motif(exc)} — nouvel"
                            f" essai {essai}/{REPRISES_MAX - 1} dans"
                            f" {pause} s...",
                            flush=True,
                        )
                        time.sleep(pause)
                    continue
                part.vide()
                if isinstance(exc, urllib.error.HTTPError):
                    had_404 = had_404 or exc.code == 404
                print(f"\n  Échec : {_motif(exc)}", flush=True)
                errors.append(f"{url} -> {_motif(exc)}")
                break
            part.retire()
            return False
    part.retire()
    hint = (
        "\n  Image introuvable (404) : cette version est probablement EOL et"
        " a été retirée du miroir. Choisissez une version LTS encore"
        " supportée (voir --list-images)."
        if had_404
        else "\n  Vérifiez la connectivité (IPv6 ?), réessayez plus tard, ou"
        " fournissez un chemin d'image local en argument positionnel."
    )
    # Chemin visé + commande prête à copier pour reprendre le téléchargement
    # manuellement, puis relancer le déploiement (l'image complète en cache
    # sera réutilisée). curl -C - reprend un fichier partiel, -f échoue
    # proprement sur une erreur HTTP. En mode `remplace`, `dest` porte
    # encore l'ancienne image ENTIÈRE : -C - y ajouterait la fin de la
    # nouvelle, d'où un curl sans -C -, qui réécrit le fichier depuis zéro.
    #
    # En voie volume, `dest` n'est pas inscriptible par l'utilisateur :
    # l'image se télécharge chez lui, et se passe au déploiement comme
    # image locale, qu'il convertit et téléverse sans root. Ailleurs, sudo
    # seulement quand l'utilisateur n'écrit pas dans le cache.
    sudo = "" if part.direct else "sudo "
    if part.depot is not None:
        locale = staging_dir() / dest.name
        resume = (
            f"\n  Destination : {dest}"
            f"\n  Télécharger l'image manuellement, sans droit particulier :"
            f"\n    curl -fL -C - -o {locale} \\\n"
            f"      {urls[0]}"
            f"\n  puis relancez le déploiement avec {locale} en argument"
            " positionnel."
        )
    elif remplace:
        resume = (
            f"\n  Destination : {dest} (ancienne image laissée en place)"
            f"\n  La remplacer manuellement :"
            f"\n    {sudo}curl -fL -o {dest} \\\n      {urls[0]}"
            "\n  puis relancez le déploiement (l'image sera revérifiée)."
        )
    else:
        resume = (
            f"\n  Destination : {dest}"
            f"\n  Reprendre le téléchargement manuellement :"
            f"\n    {sudo}curl -fL -C - -o {dest} \\\n      {urls[0]}"
            "\n  puis relancez le déploiement (l'image en cache sera"
            " réutilisée)."
        )
    sys.exit(
        "\nÉchec du téléchargement depuis tous les miroirs :\n  "
        + "\n  ".join(errors)
        + hint
        + resume
    )


def pinned_sha256(distro: str) -> str:
    """La somme que le DÉPÔT porte pour l'image de `distro`, ou "".

    Lue par les deux chemins de déploiement : celui de qemu vérifie le
    fichier qu'il vient de télécharger, celui de Proxmox fait vérifier sur
    l'hôte distant. Deux copies de la somme dériveraient, et la copie oubliée
    serait celle qui laisse passer une image que personne n'a regardée.
    """
    return NIXOS_IMAGE_SHA256 if distro == "nixos" else ""


def verify_pinned_sha256(
    distro: str, image: Path, dry_run: bool, urls: tuple = ()
) -> None:
    """Vérifie une image contre la somme que le DÉPÔT porte pour elle.

    Sans rapport avec --verify, qui lit un SHA256SUMS publié par la
    distribution : ici l'amont n'en publie aucun, la somme a été relevée une
    fois à la revue, et c'est la seule chose qui distingue l'image revue de
    n'importe quel fichier servi sous la même URL. Elle se vérifie donc
    TOUJOURS, sans drapeau à passer.

    Une somme qui ne correspond pas ARRÊTE le déploiement : continuer
    reviendrait à installer un système que personne n'a regardé.
    """
    attendu = pinned_sha256(distro)
    if not attendu or dry_run:
        return
    digest = hashlib.sha256()
    with open(image, "rb") as fh:
        for morceau in iter(lambda: fh.read(1 << 20), b""):
            digest.update(morceau)
    obtenu = digest.hexdigest()
    if obtenu != attendu:
        # Le remède ORDINAIRE ne suffit pas derrière le cache : effacer le
        # fichier le fait retélécharger, et c'est le cache qui resservira les
        # mêmes octets, indéfiniment. Son entrée se retire d'abord — ni
        # « --purge », qui efface tout, ni « --purge-older-than », qu'un objet
        # servi ne vieillit jamais assez pour atteindre.
        remede = ""
        if urls:
            lignes = "\n".join(f"GET {u}" for u in urls)
            remede = (
                "\n\n  Si un cache de téléchargement est en place, effacer le "
                "fichier ne suffit pas : retirez-en l'entrée d'abord.\n"
                f"    printf '%s\\n' {shlex.quote(lignes)} \\\n"
                "      | sudo erplibre_go_qemu_cache --oublie"
            )
        sys.exit(
            f"Erreur : l'image {image} ne correspond pas à la somme que le "
            f"dépôt porte pour elle.\n"
            f"  attendu : {attendu}\n"
            f"  obtenu  : {obtenu}\n"
            "  Supprimez le fichier pour le retélécharger. S'il revient "
            "différent, l'amont a republié sous le même tag : le relire "
            "avant de figer la nouvelle somme." + remede
        )
    print(f"  Somme sha256 conforme à celle du dépôt ({attendu[:12]}…).")


# Où chaque distribution publie la somme de ses images, et avec quel
# algorithme.
#
# Relevé sur les dépôts eux-mêmes, pas déduit. Les FORMATS se ressemblent —
# « <empreinte>  <nom> », l'astérisque d'Ubuntu en plus — mais ni le nom du
# fichier ni l'algorithme ne se devinent : Debian publie du sha512 quand tout
# le reste est en sha256, les familles RHEL nomment leur fichier « CHECKSUM »
# sans dire l'algorithme, et Arch comme openSUSE posent une somme PAR image
# plutôt qu'un fichier de répertoire.
#
# « {image} » dans le nom désigne la somme voisine ; sans lui, le fichier est
# cherché dans le répertoire de l'image.
#
# Fedora n'y est pas : son image porte un numéro de construction dans son
# nom, et le fichier de sommes le porte aussi — il ne se déduit pas de l'URL
# de l'image. Le dire plutôt que de vérifier à moitié.
SUMS_SOURCE: dict[str, tuple[str, str]] = {
    "ubuntu": ("SHA256SUMS", "sha256"),
    "debian": ("SHA512SUMS", "sha512"),
    "almalinux": ("CHECKSUM", "sha256"),
    "rocky": ("CHECKSUM", "sha256"),
    "opensuse": ("{image}.sha256", "sha256"),
    "arch": ("{image}.SHA256", "sha256"),
}


def sums_url_for(url: str, distro: str) -> tuple[str, str]:
    """(URL du fichier de sommes, algorithme) pour cette image, ou ("", "")."""
    source = SUMS_SOURCE.get(distro)
    if not source:
        return "", ""
    nom, algo = source
    repertoire, image = url.rsplit("/", 1)
    if "{image}" in nom:
        return f"{repertoire}/{nom.format(image=image)}", algo
    return f"{repertoire}/{nom}", algo


def expected_sum(sums: str, filename: str) -> str:
    """L'empreinte que `sums` donne pour `filename`, ou "".

    Le nom est comparé au DERNIER champ, et en entier. Les six formats du
    catalogue s'écrivent « <empreinte>  <nom> » — Ubuntu met une étoile
    devant le sien, que l'on retire. Une comparaison par suffixe confondrait
    « …-amd64.qcow2 » avec « …-ext4-amd64.qcow2 », qui vivent dans le même
    fichier chez AlmaLinux : on rendrait alors la somme d'une autre image, et
    la vérification échouerait en accusant l'image juste.

    DEUX formes, et la seconde ne se devine pas : Rocky publie « SHA256
    (<nom>) = <empreinte> », la forme des outils BSD, là où les cinq autres
    écrivent l'empreinte en tête. Ne lire que la première rendait "" pour
    Rocky, donc une image jamais vérifiée sans que rien ne le dise.

    Un fichier signé porte aussi ses lignes de PGP, et le CHECKSUM de Rocky
    des lignes de commentaire donnant la taille : ni les unes ni les autres
    n'ont la forme attendue, et elles tombent d'elles-mêmes.
    """
    for ligne in sums.splitlines():
        champs = ligne.split()
        if len(champs) == 2:
            empreinte, nom = champs
            if nom.lstrip("*") == filename:
                return empreinte
        elif len(champs) == 4 and champs[2] == "=":
            if champs[1].strip("()") == filename:
                return champs[3]
    return ""


def verify_sha256(
    url: str,
    image: Path,
    dry_run: bool,
    distro: str = "ubuntu",
    urls: tuple[str, ...] = (),
    runner: Runner | None = None,
    frais: bool = False,
    depot: Depot | None = None,
) -> None:
    """Vérifie l'empreinte via les sommes que la distribution publie.

    `depot` : celui qui a publié l'image, et qui seul peut la retirer d'un
    cache où l'utilisateur n'écrit pas. Sans lui, suppression directe.

    UN ÉCHEC DE RÉCUPÉRATION N'ARRÊTE PAS le déploiement, un écart si. Les
    deux ne disent pas la même chose : un fichier de sommes injoignable est
    une panne de disponibilité — miroir en travaux, réseau coupé — et refuser
    de déployer pour cela rendrait la vérification plus coûteuse que le risque
    qu'elle couvre. Une empreinte qui ne correspond PAS est une panne
    d'intégrité, et elle arrête tout.

    `runner` sert au seul retéléchargement, dans un cache où cet utilisateur
    n'écrit pas : voir download_image.

    `frais` dit que l'image vient d'être téléchargée par l'appelant, et non
    trouvée en cache : un écart la condamne alors sans reprise, comme une
    image absente que cette fonction télécharge elle-même. Faux par défaut,
    l'image présente est tenue pour gardée d'un essai antérieur.
    """
    if dry_run:
        print("  [dry-run] vérification des sommes ignorée")
        return
    sums_url, algo = sums_url_for(url, distro)
    if not sums_url:
        print(f"  Note : {distro} ne publie pas de sommes lisibles d'ici.")
        return
    filename = url.rsplit("/", 1)[1]
    print(f"  Vérification {algo} via {sums_url}")
    try:
        with urllib.request.urlopen(  # noqa: S310
            sums_url, timeout=DOWNLOAD_TIMEOUT
        ) as resp:
            sums = resp.read().decode()
    except Exception as exc:  # pragma: no cover
        print(f"  ⚠ sommes injoignables, image NON vérifiée : {exc}")
        return

    expected = expected_sum(sums, filename)
    if not expected:
        print(f"  ⚠ empreinte absente pour {filename}, image NON vérifiée")
        return

    def empreinte(chemin: Path = image) -> str:
        h = hashlib.new(algo)
        with chemin.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()

    # Le fichier téléchargé se juge AVANT de prendre la place de l'image :
    # `controle` en garde l'empreinte, que le refus cite et qu'un succès
    # dispense de recalculer.
    mesure: dict[str, str] = {}

    def controle(chemin: Path) -> bool:
        mesure["obtenu"] = empreinte(chemin)
        return mesure["obtenu"] == expected

    def telecharge(miroirs, remplace: bool) -> bool:
        mesure.clear()
        return download_image(
            miroirs,
            image,
            dry_run,
            remplace=remplace,
            controle=controle,
            runner=runner,
            depot=depot,
        )

    def ecart(titre: str, obtenu: str, suite: str) -> None:
        sys.exit(
            f"{titre}\n  attendu : {expected}\n  obtenu  : {obtenu}"
            + (f"\n{suite}" if suite else "")
        )

    # Empreinte et reprise forment UN bloc sous verrou_image : des
    # installations lancées ensemble sur une image périmée la jugeraient
    # chacune à reprendre, et chacune remplacerait celle que la précédente
    # vient de poser. Sous le verrou, la première la reprend ; les suivantes
    # en calculent l'empreinte après elle, et la trouvent conforme.
    with verrou_image(image):
        # Absente ici, l'image a été effacée entre son téléchargement et ce
        # bloc. Elle se retélécharge plutôt que de lever sur un fichier
        # manquant, et ces octets-là sont frais : un écart les condamne sans
        # seconde reprise.
        absente = not image.exists()
        frais = frais or absente
        if absente and not telecharge(list(urls) or [url], remplace=False):
            ecart(
                f"Somme {algo} NON conforme sur l'image téléchargée : elle"
                f" est écartée, rien n'a été posé à {image}.",
                mesure.get("obtenu", ""),
                "  Le miroir sert peut-être une image en cours de"
                " publication : réessayez plus tard.",
            )
        obtenu = mesure.pop("obtenu", "") or empreinte()
        # Un écart sur une image GARDÉE ne prouve pas une substitution : le
        # répertoire « latest » d'une distribution avance à chaque version
        # mineure, et la somme publiée cesse alors de décrire celle du
        # disque. L'image est reprise UNE fois ; un second écart, lui, porte
        # sur des octets fraîchement téléchargés et arrête tout.
        #
        # La reprise REMPLACE l'image sans l'effacer d'abord, et seulement
        # une fois la nouvelle jugée conforme : une autre installation qui la
        # convertit (prepare_disk, sans verrou) lirait sinon un chemin absent
        # pendant tout le transfert, et une reprise refusée ne laisse jamais
        # le cache vide. Le renommage final laisse à un lecteur déjà ouvert
        # l'ancien inode entier.
        if obtenu != expected and urls and not frais:
            print(
                f"  Image en cache périmée : sa somme {algo} ne correspond"
                " plus à celle publiée (une image « latest » republiée en"
                " amont, le plus souvent).\n  Nouveau téléchargement ;"
                " l'ancienne image reste en place tant que la nouvelle n'est"
                " pas vérifiée.",
                flush=True,
            )
            if not telecharge(list(urls), remplace=True):
                ecart(
                    f"Somme {algo} NON conforme, y compris sur l'image"
                    " retéléchargée : celle-ci est écartée.",
                    mesure.get("obtenu", ""),
                    f"  L'ancienne image reste en place, NON conforme elle"
                    f" aussi : {image}\n  Le miroir sert peut-être une image"
                    " en cours de publication : réessayez plus tard.",
                )
            obtenu = mesure.pop("obtenu", "") or empreinte()
        if obtenu != expected:
            # Des octets frais, ou une image sans miroir à qui la redemander,
            # partent : laissés en cache, ils resserviraient tels quels au
            # prochain essai, et sans un mot sous --no-verify. Un cache où
            # l'utilisateur n'écrit pas se vide par `depot`, seul à pouvoir
            # y retirer l'image : vol-delete, ou rm sous sudo.
            try:
                if depot is not None and depot.mode != "direct":
                    depot.delete(image)
                else:
                    image.unlink(missing_ok=True)
                sort = f"Image supprimée : {image}"
            except OSError as exc:
                sort = (
                    f"Image NON supprimée ({exc.strerror or exc}) :"
                    f"\n    sudo rm -f -- {shlex.quote(str(image))}"
                )
            ecart(f"Somme {algo} NON conforme ! {sort}", obtenu, "")
    print(f"  Somme {algo} conforme.")


def hash_password(plain: str) -> str:
    """Hash SHA-512 crypt ($6$...) via crypt (< 3.13) ou openssl en repli."""
    try:
        with warnings.catch_warnings():
            # crypt est déprécié (retiré en 3.13) : on masque l'avertissement,
            # le repli openssl couvre les versions récentes de Python.
            warnings.simplefilter("ignore", DeprecationWarning)
            import crypt

        return crypt.crypt(plain, crypt.mksalt(crypt.METHOD_SHA512))
    except (ImportError, AttributeError):
        need_tool("openssl")
        out = subprocess.run(
            ["openssl", "passwd", "-6", "-stdin"],
            input=plain + "\n",
            capture_output=True,
            text=True,
            check=True,
        )
        return out.stdout.strip()


def password_matches_hash(plain: str, digest: str) -> bool:
    """Vrai si `plain` est le mot de passe de l'empreinte SHA-512 crypt
    `digest` ($6$sel$…), recalculée avec le même sel.

    Mêmes moyens que hash_password : crypt, ou openssl en repli. Une
    empreinte d'une autre forme, dont « rounds= » qu'openssl ne sait pas
    rejouer, rend faux. La comparaison est à temps constant."""
    if not plain or not digest.startswith("$6$"):
        return False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            import crypt

        calcul = crypt.crypt(plain, digest)
    except (ImportError, AttributeError):
        parts = digest.split("$")
        if len(parts) != 4 or parts[2].startswith("rounds="):
            return False
        need_tool("openssl")
        out = subprocess.run(
            ["openssl", "passwd", "-6", "-salt", parts[2], "-stdin"],
            input=plain + "\n",
            capture_output=True,
            text=True,
            check=False,
        )
        calcul = out.stdout.strip() if out.returncode == 0 else ""
    return bool(calcul) and hmac.compare_digest(calcul, digest)


# Miroirs apt, du plus rapide au dernier recours. cloud-init prend le PREMIER
# joignable de la liste « search » : l'ordre est donc la priorité.
#
# Le miroir officiel des « ports » vient en dernier recours : plus lent que
# les deux miroirs qui le précèdent pour le même index, il reste la référence
# quand ceux-ci ne répondent pas.
#
# Le chemin diffère selon l'architecture : les arches « ports » (s390x, arm64,
# ppc64el, riscv64) ne sont PAS sur archive.ubuntu.com, et amd64 n'est pas sur
# ports.ubuntu.com. Une seule liste servirait donc la moitié des cas en 404.
APT_MIRRORS_PORTS = [
    "http://mirror.csclub.uwaterloo.ca/ubuntu-ports",
    "http://mirror.us.leaseweb.net/ubuntu-ports",
    "http://ports.ubuntu.com/ubuntu-ports",
]
APT_MIRRORS_MAIN = [
    "http://mirror.csclub.uwaterloo.ca/ubuntu",
    "http://mirror.us.leaseweb.net/ubuntu",
    "http://archive.ubuntu.com/ubuntu",
]
PORTS_ARCHES = ("s390x", "arm64", "aarch64", "ppc64el", "riscv64")


def apt_mirror_lines(
    arch: str, override: str | None = None, fixe: bool = False
) -> list[str]:
    """Bloc « apt: » du cloud-config, ou [] si rien à écrire.

    Ubuntu seulement : Debian, Fedora et Arch ont leurs propres dépôts, et
    « search » y écrirait des URI qui n'existent pas.

    Un miroir imposé (« override »), ou le premier de la liste quand « fixe »
    est vrai, s'écrit « uri: » et non « search: ». La recherche de cloud-init
    écarte tout miroir dont le nom se résout comme un nom inexistant :
    derrière un résolveur qui répond à tout nom, elle les écarte tous et
    retombe sur le dépôt officiel. Le cache range les index sous leur hôte,
    si bien qu'une VM derrière lui doit tirer du même miroir que les
    précédentes pour retrouver ce qu'elles ont gardé, en ligne comme hors
    ligne.
    """
    mirrors = (
        [override]
        if override
        else (APT_MIRRORS_PORTS if arch in PORTS_ARCHES else APT_MIRRORS_MAIN)
    )

    def bloc(nom):
        tete = [f"  {nom}:", "    - arches: [default]"]
        if override or fixe:
            return tete + [f"      uri: {mirrors[0]}"]
        return tete + ["      search:"] + [f"        - {m}" for m in mirrors]

    # La sécurité suit le même dépôt pour les arches ports ; sur amd64 elle a
    # son propre hôte, que les miroirs répliquent sous le même chemin.
    return ["apt:"] + bloc("primary") + bloc("security")


def kvm_available() -> bool:
    """L'accélération matérielle est-elle réellement utilisable ici ?

    « Même architecture que l'hôte » ne suffit PAS à conclure à KVM : dans une
    VM sans virtualisation imbriquée, libvirt bascule SILENCIEUSEMENT en TCG.
    Sur un hôte lui-même invité KVM sans imbrication, une VM de même
    architecture sort en « <domain type='qemu'> », soit de l'émulation
    intégrale — un démarrage en minutes au lieu de quelques dizaines de
    secondes, sans que rien ne le signale.

    /dev/kvm est le test que fait QEMU lui-même. Mais l'ACCÈS n'est concluant
    que si on est root : libvirt, lui, tourne en root et se moque de notre
    appartenance au groupe kvm. Tester nos propres droits en non-root ferait
    crier « pas de KVM » à un utilisateur simplement hors du groupe.
    """
    if not os.path.exists("/dev/kvm"):
        return False
    if os.geteuid() == 0:
        return os.access("/dev/kvm", os.R_OK | os.W_OK)
    return True


def nested_module() -> str:
    """Module noyau portant le paramètre « nested » sur CET hôte.

    Le nom change selon l'architecture, et se tromper de module fait lire un
    « 0 » rassurant sur un fichier qui ne commande rien : s390x et arm64
    l'exposent sur « kvm », x86 sur « kvm_intel » ou « kvm_amd » selon le
    fabricant — et /sys/module/kvm/parameters/nested n'y existe même pas.
    """
    arch = host_arch()
    if arch != "amd64":
        return "kvm"
    try:
        info = Path("/proc/cpuinfo").read_text(errors="replace")
    except OSError:
        return "kvm_intel"
    return "kvm_amd" if " svm" in info else "kvm_intel"


def hostname_valide(nom: str) -> str:
    """Un nom d'hôte acceptable, tiré du nom de la VM.

    Tout ce qui n'est ni lettre, ni chiffre, ni tiret devient un tiret ; les
    tirets de tête et de queue tombent, un nom d'hôte ne pouvant pas en porter.
    Vide au bout du compte, « vm » sert de repli plutôt que de laisser passer
    un nom que l'invité refusera.
    """
    propre = re.sub(r"[^A-Za-z0-9-]", "-", nom).strip("-")
    propre = re.sub(r"-{2,}", "-", propre)
    return propre[:63] or "vm"


# La table des alias de fuseaux, telle que tzdata la publie. Nommée ici pour
# qu'un test puisse en fournir une autre sans dépendre du tzdata de la machine
# qui l'exécute.
TZ_ALIASES = "/usr/share/zoneinfo/tzdata.zi"


# Le firmware IMPOSÉ par l'image, sur x86, distribution par distribution.
#
# UNE table et deux valeurs, parce que les deux voies de déploiement partent
# de défauts OPPOSÉS : celle de libvirt amorce en UEFI pour tout le monde,
# celle de Proxmox part en SeaBIOS. Chaque valeur écarte donc un défaut
# différent, et chacune nomme un fait de l'IMAGE — pas une préférence.
#
# « bios » — la chaîne UEFI de l'image ne démarre pas sur les OVMF courants.
# Celle de Fedora charge et DÉMARRE son chargeur — le micrologiciel l'annonce
# — puis se fige sans écrire un octet sur le disque. La même image en BIOS
# démarre son noyau normalement : ce n'est donc ni l'image, ni la partition
# EFI, dont le chemin de repli est bien là. Ni l'entropie ni la machine q35 n'y
# changent rien.
#
# « uefi » — l'image n'a AUCUN secteur d'amorçage BIOS. Mesuré sur un
# Proxmox 9 : en SeaBIOS, une VM NixOS se déclare « running » et sa console
# reste muette ; la même en OVMF démarre — systemd, cloud-init, réseau.
#
# Le symptôme est muet des deux côtés : aucune console, aucun bail DHCP, une
# VM « en cours d'exécution » qui ne fait rien. D'où cette table plutôt qu'un
# diagnostic à refaire.
#
# Elle reste COURTE plutôt que de renverser un défaut pour tous : Debian 13,
# mesurée sur le même hôte, démarre en SeaBIOS sans rien devoir à l'UEFI.
#
# AVEUGLE À L'ARCHITECTURE : elle ne vaut que sur x86. Sur arm64 il n'y a pas
# de SeaBIOS, et virt_install tranche par l'architecture avant d'arriver ici ;
# la lecture Proxmox, elle, ne crée que des VM x86.
FIRMWARE_IMPOSE: dict[str, str] = {"fedora": "bios", "nixos": "uefi"}

# Démarrage UEFI des VM, x86 comme arm64. Secure Boot désactivé : voir
# virt_install(). « loader.type=pflash » restreint la sélection
# automatique de libvirt aux firmwares en flash, avec leurs variables NVRAM.
# Sans elle, libvirt parcourt les descripteurs de /usr/share/qemu/firmware/
# par ordre de nom et retient le premier qui convient : un firmware chargé en
# mémoire (type « rom », celui d'AMD SEV ou d'Intel TDX) peut passer avant
# le firmware ordinaire — « 60-edk2-x86_64-amdsev.json » se trie avant
# « 60-edk2-x86_64.json ». virt-aa-helper refuse alors ce chemin
# (« skipped restricted file »), le profil AppArmor ne se charge pas, la VM
# ne démarre pas et son disque reste sans domaine.
UEFI_BOOT = (
    "uefi,firmware.feature0.name=secure-boot,"
    "firmware.feature0.enabled=no,loader.type=pflash"
)

# Dossiers des descripteurs de firmware QEMU, du plus prioritaire au moins
# prioritaire : le démon système de libvirt lit sysconfdir puis datadir. Le
# dossier XDG de l'utilisateur ne sert qu'à qemu:///session, et le
# déploiement passe par qemu:///system.
FIRMWARE_DIRS: tuple[str, ...] = (
    "/etc/qemu/firmware",
    "/usr/share/qemu/firmware",
)

# Jeton d'architecture du script → architecture telle que l'écrivent QEMU et
# les descripteurs de firmware (« targets[].architecture »).
QEMU_ARCH = {"amd64": "x86_64", "arm64": "aarch64", "s390x": "s390x"}

# Sonde de firmware : un domaine jetable, sans disque ni réseau, démarré
# avant tout téléchargement pour prouver que libvirt accepte les réglages
# d'amorçage du déploiement. Le préfixe permet au nettoyage du menu QEMU de
# retrouver un domaine de sonde resté défini quand le processus est tué avant
# son « finally ».
SONDE_PREFIXE = "erplibre-fwprobe-"
SONDE_MEMOIRE = 512  # Mio
# Plafond, en secondes, de CHAQUE appel virt-install/virsh de la sonde, posé
# par « timeout » de coreutils.
SONDE_DELAI = 60
# Pauses, en secondes, avant chaque lecture de « virsh domstate » qui suit un
# « define » borné ou interrompu : libvirtd peut finir d'enregistrer le
# domaine après la mort du client virsh, et c'est justement quand il est
# lent que le define dépasse son délai.
SONDE_RELECTURES = (0, 2, 5)
# libvirt garde le journal QEMU d'un domaine après « undefine ». Le nvram
# qu'un démarrage UEFI crée suit le nom du domaine, et reste aussi quand le
# démarrage échoue : virt-install retire alors le domaine, pas son nvram.
SONDE_JOURNAL = "/var/log/libvirt/qemu/{nom}.log"
# Son extension suit le format du descripteur de firmware que libvirt
# retient : « .qcow2 » pour un descripteur au format qcow2, « .fd » sinon.
# Elle ne se connaît qu'après le démarrage, d'où les deux noms candidats.
NVRAM_DOMAINE = (
    "/var/lib/libvirt/qemu/nvram/{nom}_VARS.fd",
    "/var/lib/libvirt/qemu/nvram/{nom}_VARS.qcow2",
)

# Marque ajoutée à la sortie d'un appel de sonde tué par « timeout » (code
# 124, ou 137 après SIGKILL) ; sonde_cause() la reconnaît.
SONDE_DEPASSEE = "(délai dépassé)"


def _descripteur_vide(fichier: str, chemin: str) -> dict:
    """Un descripteur aux champs neutres : chaque entrée porte toutes les
    clés, si bien qu'un lecteur n'a jamais à tester leur présence."""
    return {
        "fichier": fichier,
        "chemin": chemin,
        "device": "",
        "mode": "",
        "executable": "",
        "interfaces": [],
        "archs": [],
        "machines": [],
        "features": [],
        "masque": False,
        "erreur": "",
    }


def descripteurs_firmware(
    dossiers: tuple[str, ...] = FIRMWARE_DIRS,
) -> list[dict]:
    """Les descripteurs de firmware QEMU, fusionnés comme libvirt les fusionne.

    Un même nom de fichier dans un dossier plus prioritaire cache celui des
    dossiers suivants. Un fichier de taille nulle masque le descripteur : il
    reste dans la liste avec masque=True, pour que le rapport puisse le dire,
    mais il ne compte plus. Le résultat est trié par nom de fichier, ordre
    dans lequel libvirt essaie les descripteurs.

    Clés : fichier, chemin, device (« flash », « memory », « kernel » ou
    « »), mode (mapping.mode, « split » par défaut pour un flash),
    executable (le fichier de code chargé), interfaces, archs, machines,
    features, masque, erreur (« » ou le message d'un fichier illisible).
    Ne lève jamais : un dossier absent est sauté, un fichier illisible ou
    un JSON invalide — imbriqué au-delà de la limite de récursion compris —
    devient une entrée dont « erreur » est remplie.
    """
    retenus: dict[str, str] = {}
    for dossier in dossiers:
        try:
            noms = os.listdir(dossier)
        except OSError:
            continue
        for nom in noms:
            if nom.endswith(".json"):
                retenus.setdefault(nom, os.path.join(dossier, nom))
    descs = []
    for fichier in sorted(retenus):
        chemin = retenus[fichier]
        d = _descripteur_vide(fichier, chemin)
        descs.append(d)
        try:
            if os.path.getsize(chemin) == 0:
                d["masque"] = True
                continue
            with open(chemin, encoding="utf-8") as fh:
                brut = json.load(fh)
            if not isinstance(brut, dict):
                raise ValueError("objet JSON attendu")
            mapping = brut.get("mapping") or {}
            device = str(mapping.get("device") or "")
            if device == "flash":
                code = (mapping.get("executable") or {}).get("filename")
            else:
                code = mapping.get("filename")
            cibles = [c for c in brut.get("targets") or [] if isinstance(c, dict)]
            d.update(
                device=device,
                mode=str(mapping.get("mode") or ("split" if device == "flash" else "")),
                executable=str(code or ""),
                interfaces=[str(i) for i in brut.get("interface-types") or []],
                archs=[str(c.get("architecture", "")) for c in cibles],
                machines=[str(m) for c in cibles for m in c.get("machines") or []],
                features=[str(f) for f in brut.get("features") or []],
            )
        except (
            OSError,
            ValueError,
            TypeError,
            AttributeError,
            RecursionError,
        ) as exc:
            d["erreur"] = str(exc) or type(exc).__name__
    return descs


def firmware_probable(
    descs: list[dict], arch: str, pflash_only: bool = False
) -> dict | None:
    """Le descripteur que libvirt retiendrait pour un amorçage UEFI sans
    Secure Boot, ou None.

    `arch` s'écrit comme QEMU l'écrit (x86_64, aarch64). Le premier
    descripteur, dans l'ordre reçu, qui est lisible, non masqué, d'interface
    « uefi », de cette architecture et sans « secure-boot » — le déploiement
    désactive Secure Boot, voir UEFI_BOOT. `pflash_only` ajoute la condition
    de « loader.type=pflash » : un firmware en flash.

    C'est une approximation : libvirt compare aussi les motifs de type de
    machine, les exigences SMM et les fonctions d'informatique
    confidentielle, ce que ce choix ne fait pas.
    """
    for d in descs:
        if d.get("erreur") or d.get("masque"):
            continue
        if "uefi" not in d.get("interfaces", ()):
            continue
        if arch not in d.get("archs", ()):
            continue
        if "secure-boot" in d.get("features", ()):
            continue
        if pflash_only and d.get("device") != "flash":
            continue
        return d
    return None


def ordre_firmware_lignes(descs: list[dict], arch: str) -> list[str]:
    """L'ordre des descripteurs de `arch` (jeton du script : amd64, arm64…),
    une ligne par descripteur, prête à afficher.

    Les descripteurs masqués sont écartés : libvirt ne les voit plus. Un
    descripteur qui n'est pas en flash et se trie AVANT le premier en flash
    porte une marque en fin de ligne : c'est lui que la sélection
    automatique peut retenir à la place du firmware ordinaire. Sans
    descripteur pour `arch`, une seule ligne le dit, en nommant les
    dossiers lus.
    """
    cible = QEMU_ARCH.get(arch, arch)
    retenus = [d for d in descs if cible in d.get("archs", ()) and not d.get("masque")]
    if not retenus:
        return [
            f"  (aucun descripteur de firmware pour {arch} dans"
            f" {', '.join(FIRMWARE_DIRS)})"
        ]
    lignes = []
    flash_vu = False
    for rang, d in enumerate(retenus, 1):
        device = d.get("device") or "?"
        ligne = (
            f"  {rang:>2}. {d.get('fichier', '')}  [{device}]"
            f"  {', '.join(d.get('features', ()))}"
        )
        if device == "flash":
            flash_vu = True
        elif not flash_vu:
            ligne += "  ← chargé en mémoire, passe avant le firmware en flash"
        lignes.append(ligne)
    return lignes


def emulation(arch: str) -> tuple[bool, bool]:
    """(émulée, kvm_manquant) pour une VM de l'architecture `arch`.

    Deux causes d'émulation, à ne pas confondre : une architecture étrangère
    (voulue, on la choisit), et une absence de KVM (subie, et invisible). La
    seconde ne se déduit PAS de l'architecture — dans une VM sans
    virtualisation imbriquée, libvirt retombe en TCG sans rien dire.
    `kvm_manquant` ne vaut que pour l'architecture native : c'est lui qui
    appelle un avertissement. Sans effet de bord.
    """
    native = arch == host_arch()
    kvm_manquant = native and not kvm_available()
    return (not native or kvm_manquant), kvm_manquant


def amorcage_args(arch: str, bios: bool, emulated: bool) -> list[str]:
    """Les arguments virt-install d'architecture, de machine et d'amorçage.

    Partagés par virt_install() et la sonde de firmware, pour que la sonde
    prouve exactement ce que la VM recevra. L'ordre est celui de la ligne de
    commande : la tranche que le repli EGL recopie en dépend.
    """
    if arch == "s390x":
        # s390x (IBM Z) : machine s390-ccw-virtio, amorçage IPL/zipl depuis le
        # disque (ni BIOS ni UEFI/OVMF -> aucun --boot).
        args = ["--arch", "s390x", "--machine", "s390-ccw-virtio"]
    elif arch == "arm64":
        # arm64/aarch64 : machine « virt » + UEFI (firmware AAVMF). Les images
        # cloud arm64 n'ont pas de BIOS -> UEFI obligatoire. Secure Boot
        # DÉSACTIVÉ (comme x86) : sinon libvirt sélectionne l'AAVMF « secure »
        # à clés Microsoft enrôlées et la VM RESTE FIGÉE au firmware (aucun
        # boot, aucune IP). secure-boot=no -> AAVMF non-SB, boot OK.
        args = [
            "--arch",
            "aarch64",
            "--machine",
            "virt",
            "--boot",
            UEFI_BOOT,
        ]
    elif not bios:
        # Boot UEFI par défaut (x86) : Debian 13 (trixie) et les images cloud
        # récentes n'embarquent plus le chargeur BIOS/GRUB-pc et partent en
        # boucle « Booting... » en SeaBIOS. --bios force l'ancien BIOS, que
        # certaines distributions exigent — voir FIRMWARE_IMPOSE.
        # Secure Boot DÉSACTIVÉ : le chargeur d'Arch (GRUB) n'est pas signé et
        # OVMF Secure Boot le refuse (« Access Denied » -> pas de boot).
        args = ["--boot", UEFI_BOOT]
    else:
        args = []
    if emulated:
        # Architecture différente de l'hôte, ou KVM absent -> émulation
        # logicielle TCG. LENT.
        args += ["--virt-type", "qemu"]
    return args


def amorcage_bios(distro: str, demande: bool) -> bool:
    """Faut-il amorcer en BIOS hérité ?

    La demande explicite l'emporte, SAUF sur une image sans secteur
    d'amorçage BIOS : « --bios » ne peut pas en inventer un, et la VM se
    déclarerait « running » avec une console muette. Un fait physique ne se
    force pas ; l'appelant en est averti.
    """
    impose = FIRMWARE_IMPOSE.get(distro)
    if impose == "uefi":
        return False
    return bool(demande) or impose == "bios"


def requiert_uefi(distro: str) -> bool:
    """L'image de `distro` refuse-t-elle un amorçage BIOS hérité ?

    Lue par la voie Proxmox, qui part en SeaBIOS et doit donc savoir à qui
    poser « --bios ovmf » et un disque EFI.
    """
    return FIRMWARE_IMPOSE.get(distro) == "uefi"


def canonical_timezone(tz: str, table: str = TZ_ALIASES) -> str:
    """Le nom canonique d'un fuseau, quand le système sait le dire.

    Un alias hérité comme « Canada/Eastern » n'existe plus dans le tzdata de
    plusieurs distributions récentes, qui l'ont relégué à un paquet séparé. La
    VM refuse alors le fuseau, cloud-init marque son exécution en erreur et la
    machine reste en UTC — ce qui ne se voit qu'après coup, sur des horodatages
    à +0000.

    La table des alias est « /usr/share/zoneinfo/tzdata.zi », dont chaque ligne
    de lien s'écrit « L <canonique> <alias> ». Absente ou illisible, le nom est
    rendu tel quel : un fuseau non traduit vaut mieux qu'un déploiement refusé.
    Elle est lue de l'HÔTE plutôt que recopiée ici, et suit donc les mises à
    jour de tzdata sans qu'on s'en occupe ; « table » n'existe que pour qu'un
    test en fournisse une autre sans dépendre du tzdata de sa machine.

    DEUX tours, et non un seul. Le format AUTORISE qu'un lien désigne un
    autre lien, et un seul tour rendrait alors un nom qui reste un alias —
    le défaut même qu'on répare. Le tzdata publié n'en contient aucune : tous
    ses liens visent une zone. Le second tour est donc une assurance, au prix
    d'une recherche dans un dictionnaire. Au-delà de deux, la table est
    incohérente et le nom d'origine vaut mieux qu'une boucle.

    L'INVARIANT que la fonction tient, et que le nombre de tours sert : le nom
    rendu n'est pas lui-même un alias de la table.
    """
    if not tz:
        return tz
    alias = {}
    try:
        with open(table, encoding="utf-8") as fh:
            for ligne in fh:
                champs = ligne.split()
                if len(champs) >= 3 and champs[0] == "L":
                    alias[champs[2]] = champs[1]
    except (OSError, UnicodeDecodeError):
        # Le décodage aussi : un octet hors UTF-8 dans le fichier ferait
        # échouer le déploiement ENTIER pour une traduction de confort.
        return tz
    for _ in range(2):
        tz = alias.get(tz, tz)
    return tz


def host_timezone() -> str:
    """Fuseau de l'hôte, au format zoneinfo (« America/Montreal »).

    Défaut des VM déployées : une VM qui hérite du fuseau de la machine qui la
    crée horodate ses journaux, ses commits et ses bases comme son opérateur.
    Sans cela elle démarre en UTC, ce qui ne se voit qu'après coup — des commits
    à +0000 alors que tout le reste du dépôt est en -0400.

    Trois sources, de la plus fiable à la plus rustique ; « UTC » en dernier
    recours plutôt qu'une exception, car un fuseau indéterminable ne doit pas
    empêcher un déploiement.
    """
    try:
        out = subprocess.run(
            ["timedatectl", "show", "-p", "Timezone", "--value"],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
        if out:
            return canonical_timezone(out)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        tz = Path("/etc/timezone").read_text(encoding="utf-8").strip()
        if tz:
            return canonical_timezone(tz)
    except OSError:
        pass
    try:
        # /etc/localtime est un lien vers /usr/share/zoneinfo/<Zone>
        target = Path("/etc/localtime").resolve()
        parts = target.parts
        if "zoneinfo" in parts:
            return canonical_timezone("/".join(parts[parts.index("zoneinfo") + 1 :]))
    except OSError:
        pass
    return "UTC"


# Groupes qui donnent accès au GPU DANS L'INVITÉ. Le nœud de rendu y
# appartient à « root:render » en 0660, et le compte créé par cloud-init n'en
# fait pas partie : toute application GL retombe alors sur le rendu logiciel,
# alors même que la négociation VIRGL entre l'hôte et l'invité a réussi. Rien
# ne le signale — le matériel virtuel est bien accéléré, seul l'accès manque.
#
# En session graphique locale, logind pose une ACL sur le nœud pour
# l'utilisateur du siège actif et la question ne se pose pas. En SSH ou en
# tty — le cas d'une VM de ce parc — personne ne la pose.
GPU_GROUPS = ("render", "video")


def gpu_group_block() -> list[str]:
    """Bloc « groups: » qui CRÉE les groupes GPU avant leur usage.

    « useradd -G » échoue sur un nom de groupe inconnu, et cloud-init ne crée
    alors pas l'utilisateur du tout : ni mot de passe ni clé SSH, la VM démarre
    et reste inaccessible. « render » est récent et manque des images les plus
    anciennes, donc l'ajouter sans précaution rejouerait cette panne.

    Le déclarer ici le rend certain d'exister : cloud-init crée les groupes
    AVANT les comptes, et passe sans erreur sur ceux qui existent déjà. Le
    groupe est retrouvé par NOM par les règles udev, donc un GID choisi par
    cloud-init plutôt que par la distribution ne change rien.
    """
    return ["groups:"] + [f"  - {nom}" for nom in GPU_GROUPS]


def user_groups(distro: str, gpu: bool = False) -> str:
    """Groupes secondaires du compte créé par cloud-init.

    Le nom du groupe d'administration change d'une famille à l'autre, et un
    nom INCONNU fait échouer « useradd -G » : l'utilisateur n'est alors pas
    créé du tout, donc ni mot de passe ni clé SSH, et la VM démarre
    inaccessible. Le privilège vient de toute façon de la directive « sudo: »
    du cloud-config, pas du groupe — celui-ci n'est qu'une commodité.

    - Debian, Ubuntu : « sudo ».
    - Famille RHEL (AlmaLinux, Rocky, CentOS, Fedora), Arch : « wheel ».
    - openSUSE : aucun. Son cloud-init par défaut n'en met pas, et rien ne
      garantit « wheel » sur une image Minimal-VM — dans le doute on s'abstient
      plutôt que de risquer un compte non créé."""
    if distro in ("ubuntu", "debian"):
        noms = ["users", "sudo"]
    elif distro == "opensuse":
        noms = ["users"]
    else:
        noms = ["users", "wheel"]
    if gpu:
        noms += list(GPU_GROUPS)
    return ", ".join(noms)


def user_shell(distro: str) -> str:
    """Shell de connexion du compte créé par cloud-init.

    sshd REFUSE un compte dont le shell n'existe pas — « User <x> not allowed
    because shell /bin/bash does not exist », avant même l'authentification,
    et la VM est alors inaccessible bien qu'elle démarre et porte la clé.

    NixOS ne peuple pas /bin : il n'y met que « sh », lui-même lien vers le
    bash du store. C'est donc bash qu'on obtient, en mode POSIX, et non dash.
    Ailleurs /bin/bash existe et reste préférable : sur Debian et Ubuntu,
    /bin/sh EST dash, sans historique ni complétion.
    """
    return "/bin/sh" if distro == "nixos" else "/bin/bash"


# --------------------------------------------------------------------------- #
# Guide de connexion (/etc/motd ou profile.d) et identité git de la VM
# --------------------------------------------------------------------------- #
# Le catalogue couvre quatre gestionnaires de paquets, et l'opérateur change de
# distribution d'un déploiement à l'autre. Le guide met SOUS LES YEUX, à la
# connexion, les commandes de la machine où l'on vient d'entrer : apt là où
# c'est apt, zypper là où c'est zypper.
#
# Le mécanisme est /etc/motd, sauf sur une VM à bureau (plus bas). Vérifié dans
# les images cloud elles-mêmes, montées en lecture seule : sshd y est en
# « PrintMotd no » et c'est pam_motd qui affiche le fichier. Trois conséquences
# tenues pour acquises ici :
#   - il suffit d'ÉCRIRE /etc/motd. Ajouter « PrintMotd yes » afficherait le
#     guide DEUX FOIS — sshd lit /etc/motd en dur, PAM le lit aussi ;
#   - « ssh hôte 'commande' » ne l'affiche PAS (openssh coupe les deux chemins
#     dès qu'une commande est passée), donc le suivi d'installation reste net.
#     Un « ssh hôte < script » l'afficherait, lui : aucun n'est utilisé ici ;
#   - openSUSE ajoute son « Have a lot of fun... » APRÈS le guide : il vient de
#     /usr/lib/motd.d/welcome, que pam_motd lit après le fichier. On le laisse.
#
# Une VM à BUREAU n'a pas /etc/motd : pam_motd figure dans la pile PAM
# générique de connexion, donc GDM reçoit le guide comme message PAM et le
# laisse à l'écran un temps proportionnel à sa longueur (de l'ordre de 50 ms
# par caractère) AVANT d'ouvrir la session. Le guide est alors écrit dans
# LOGIN_GUIDE_PATH et un fragment profile.d (LOGIN_GUIDE_SNIPPET) l'affiche
# aux seuls shells de connexion interactifs d'une session SSH. Rien n'y est
# affiché pour un terminal du bureau, une commande distante, scp ou sftp. Une
# VM serveur n'a pas de gestionnaire graphique et garde /etc/motd. NixOS aussi,
# bureau compris : son sshd lit /etc/motd (PrintMotd), il n'a pas de pam_motd,
# donc GDM n'est pas retardé, et son /etc/profile ne source pas profile.d.
#
# Ubuntu n'a PAS de /etc/motd (son postinst base-files ne le crée pas, à la
# différence de Debian) : le fichier est donc créé, pas remplacé. Sur Debian il
# écrase les cinq lignes de base-files, ce qui ne fâche pas dpkg — /etc/motd n'y
# est ni un conffile ni même un fichier du paquet.

LOGIN_GUIDE_PATH = "/etc/erplibre-login-guide"
LOGIN_GUIDE_SNIPPET_PATH = "/etc/profile.d/erplibre-login-guide.sh"
# POSIX sh, sourcé par les shells de connexion : pas de « exit » (il fermerait
# la session), silencieux hors shell interactif ou hors SSH, et de statut nul
# quand il n'affiche rien : un « set -e » du profil ne doit pas s'y arrêter.
LOGIN_GUIDE_SNIPPET = (
    "case $- in\n"
    "    *i*)\n"
    '        if [ -n "${SSH_CONNECTION:-}" ] && [ -r %s ]; then\n'
    "            cat %s\n"
    "        fi\n"
    "        ;;\n"
    "esac\n"
) % (LOGIN_GUIDE_PATH, LOGIN_GUIDE_PATH)

# Étiquette lisible d'une distribution. openSUSE livre DEUX produits sous un
# seul nom de distro (Leap, numéroté ; Tumbleweed, rolling) : la version tranche.
DISTRO_LABELS: dict[str, str] = {
    "ubuntu": "Ubuntu",
    "debian": "Debian",
    "fedora": "Fedora",
    "almalinux": "AlmaLinux",
    "rocky": "Rocky Linux",
    "opensuse": "openSUSE",
    "arch": "Arch Linux",
    "nixos": "NixOS",
    "proxmox": "Proxmox VE",
}

# Gestionnaire de paquets de chaque distribution du catalogue.
DISTRO_PKG: dict[str, str] = {
    "ubuntu": "apt",
    "debian": "apt",
    "fedora": "dnf",
    "almalinux": "dnf",
    "rocky": "dnf",
    "opensuse": "zypper",
    "arch": "pacman",
    "nixos": "nix",
    # Debian dessous : c'est apt qui sert, et le guide de connexion le dit.
    "proxmox": "apt",
}


def distro_label(distro: str, version: str) -> str:
    """« Ubuntu 24.04 », « openSUSE Leap 16.0 », « Arch Linux »…"""
    name = DISTRO_LABELS.get(distro, distro)
    if distro == "opensuse":
        if version == "tumbleweed":
            return f"{name} Tumbleweed"
        return f"{name} Leap {version}"
    if distro == "arch":
        # Rolling release : « latest » n'apprend rien à personne.
        return name
    return f"{name} {version}"


# Aide-mémoire par gestionnaire de paquets : (commande, glose fr, glose en).
# Chaque ligne vient du manuel amont de l'outil, pas de mémoire, et doit
# fonctionner TELLE QUELLE — c'est un guide, pas une piste à vérifier.
#
# dnf : les formes écrites ici valent pour dnf4 (AlmaLinux/Rocky 9 ET 10, tous
# deux en dnf 4.x) comme pour dnf5 (Fedora 41+). Les raccourcis de dnf4 ont
# disparu de dnf5 : « dnf history » seul, « grouplist », « whatprovides »,
# « list installed » sans tirets y échouent tous. Les formes longues passent
# partout, et ne coûtent rien.
PKG_GUIDE: dict[str, tuple[tuple[str, str, str], ...]] = {
    # Rien ne s'y installe « pour de bon » par une commande : ce qui doit
    # rester se DÉCLARE, et le guide le dit dans cet ordre.
    "nix": (
        (
            "nix-shell -p <paquet>",
            "essayer, le temps d'un shell",
            "try it, for one shell",
        ),
        (
            "/etc/nixos/configuration.nix",
            "y déclarer ce qui reste",
            "declare there what stays",
        ),
        (
            "sudo nixos-rebuild switch",
            "appliquer la déclaration",
            "apply the declaration",
        ),
        (
            "sudo nix-collect-garbage -d",
            "libérer les générations",
            "free the generations kept",
        ),
    ),
    "apt": (
        ("sudo apt update", "rafraîchir l'index", "refresh the index"),
        (
            "sudo apt upgrade",
            "mettre à jour le système",
            "upgrade the system",
        ),
        ("sudo apt install <paquet>", "installer", "install"),
        ("sudo apt remove <paquet>", "retirer", "remove"),
        ("apt search <motif>", "chercher", "search"),
        ("apt show <paquet>", "détails d'un paquet", "package details"),
        ("apt list --installed", "lister l'installé", "list installed"),
        ("sudo apt autoremove", "purger les orphelins", "purge orphans"),
    ),
    "dnf": (
        (
            "sudo dnf upgrade",
            "mettre à jour le système",
            "upgrade the system",
        ),
        ("sudo dnf install <paquet>", "installer", "install"),
        ("sudo dnf remove <paquet>", "retirer", "remove"),
        ("dnf check-update", "mises à jour disponibles", "available updates"),
        ("dnf search <motif>", "chercher", "search"),
        ("dnf info <paquet>", "détails d'un paquet", "package details"),
        ("dnf list --installed", "lister l'installé", "list installed"),
        ("dnf history list", "journal des opérations", "transaction log"),
    ),
    "pacman": (
        (
            "sudo pacman -Syu",
            "mettre à jour le système",
            "upgrade the system",
        ),
        # Jamais « -Sy » seul : la base de paquets serait à jour et le système
        # non, donc une installation tirerait des binaires liés à des
        # bibliothèques absentes. Arch ne supporte que la mise à jour complète,
        # d'où la forme « -Syu <paquet> » pour installer.
        (
            "sudo pacman -Syu <paquet>",
            "installer (jamais « -Sy » seul)",
            "install (never a bare « -Sy »)",
        ),
        ("sudo pacman -Rns <paquet>", "retirer", "remove"),
        ("pacman -Ss <motif>", "chercher", "search"),
        ("pacman -Si <paquet>", "détails d'un paquet", "package details"),
        ("pacman -Q", "lister l'installé", "list installed"),
        ("pacman -Qdtq", "orphelins", "orphans"),
        ("sudo pacman -Sc", "nettoyer le cache", "clean the cache"),
    ),
}


# Assistant AUR posé sur l'invité Arch par l'amorçage d'installation. Les
# formes viennent du manuel de yay : il reprend les options de pacman, sauf
# « -Yc » qui lui est propre. Jamais sous sudo — yay appelle sudo lui-même
# pour la seule étape qui en a besoin, et le lancer en root fait échouer
# makepkg, qui refuse de construire sous cet utilisateur.
AUR_GUIDE: tuple[tuple[str, str, str], ...] = (
    ("yay -Syu", "mettre à jour dépôts + AUR", "upgrade repos and AUR"),
    ("yay -S <paquet>", "installer depuis l'AUR", "install from the AUR"),
    ("yay -Ss <motif>", "chercher dans l'AUR", "search the AUR"),
    ("yay -Yc", "retirer les orphelins", "remove orphans"),
)


# Ce que NixOS change pour ERPLibre, et qu'aucune autre distribution ne
# demande.
#
# Le piège est la deuxième ligne : /etc/nixos/erplibre.nix est RÉÉCRIT à
# chaque « make install_os » — le script le pose par « sed | tee » depuis le
# dépôt. Ce qu'on y ajoute disparaît à la mise à jour suivante, sans un mot,
# et l'on cherche alors pourquoi une dépendance déclarée ne l'est plus. Le
# fichier où l'on écrit SES déclarations est l'autre.
#
# « systemctl cat » plutôt qu'une ligne disant de ne pas faire : l'unité est
# un lien vers le store, et la voir une fois dit mieux que toute explication
# pourquoi « systemctl enable » n'a rien à faire ici.
#
# « --rollback » est ce qui rend l'édition SÛRE, et ne se devine pas : une
# déclaration fautive se défait par une commande, là où les autres
# distributions laissent un système à réparer à la main.
#
# « ls /bin » est le piège inverse d'une commande utile — il rend VIDE, et
# pourtant /bin/bash s'exécute. envfs résout un nom à la demande sans jamais
# énumérer, donc tout ce qui cherche par motif ne trouve rien, quand le nom
# exact marche. Le Makefile tient par là (« SHELL := /bin/bash »), et une
# sonde écrite en glob conclut à tort que l'interpréteur manque.
#
# Ce que ce bloc ne reprend PAS : nix-shell, nixos-rebuild switch et
# nix-collect-garbage sont déjà dans le bloc du gestionnaire de paquets, qui
# dit comment poser un logiciel. Ici on ne parle que de ce qu'ERPLibre change
# à NixOS, et de ce que NixOS change à ERPLibre.
NIXOS_GUIDE: tuple[tuple[str, str, str], ...] = (
    (
        "{el_dir}/conf/nixos/erplibre.nix",
        "la déclaration, dans le dépôt",
        "the declaration, in the checkout",
    ),
    (
        "/etc/nixos/erplibre.nix",
        "RÉÉCRITE par make install_os",
        "REWRITTEN by make install_os",
    ),
    (
        "/etc/nixos/configuration.nix",
        "make install_os n'y touche pas",
        "make install_os never touches it",
    ),
    (
        "sudo nixos-rebuild switch --rollback",
        "revenir à la génération d'avant",
        "back to the previous generation",
    ),
    (
        "nixos-version",
        "version du système",
        "the system version",
    ),
    (
        "systemctl cat erplibre",
        "vient du store, pas de /etc",
        "from the store, not from /etc",
    ),
    (
        "ls /bin",
        "vide ; envfs résout sans lister",
        "empty; envfs resolves, no list",
    ),
)


def nixos_rows(el_dir: str) -> tuple[tuple[str, str, str], ...]:
    """Le guide NixOS, sa racine d'installation substituée.

    Le chemin du dépôt est le SEUL du bloc à ne pas être absolu, et le guide
    est lu par quelqu'un qui vient d'entrer en ssh, donc posé dans son foyer.
    Un chemin relatif l'envoie chercher un fichier là où il n'est pas.
    """
    return tuple(
        (cmd.replace("{el_dir}", el_dir or "~/git/erplibre"), fr, en)
        for cmd, fr, en in NIXOS_GUIDE
    )


# Les outils posés DANS la VM, et les quelques commandes qu'on tape en
# entrant. Une entrée par clé du catalogue de script/todo/qemu_install.py ;
# un test garde que toute clé d'ici y existe, sans quoi le guide annoncerait
# un outil que le menu ne sait pas poser.
#
# Le TITRE de bloc est celui du guide, et non le libellé du catalogue : le
# second nomme une case de menu, en anglais, quand le premier est lu dans la
# langue de la VM.
#
# CE QUI EST ÉCRIT ICI DOIT ÊTRE VRAI SUR LA MACHINE. Le guide est lu par
# quelqu'un qui vient d'entrer en ssh et qui va TAPER ces lignes : une
# commande absente envoie chercher un binaire qui n'existe pas, ce qui coûte
# plus qu'un guide muet. Chaque ligne a été confrontée au code qui l'installe.
#
# « {el_dir} » est remplacé par la racine de l'installation, comme dans le
# bloc ERPLibre.
TOOL_GUIDE: dict[str, tuple[str, tuple[tuple[str, str, str], ...]]] = {
    # nix POSÉ SUR UNE AUTRE DISTRIBUTION, et non NixOS : il n'y a ici ni
    # /etc/nixos ni nixos-rebuild, et les lignes de NIXOS_GUIDE n'y valent
    # pas. « profile add » et non « install » : l'alias est déprécié depuis
    # nix 2.30, et l'installateur amont sert une version postérieure.
    "nixanywhere": (
        "nix + nixos-anywhere",
        (
            (
                "/etc/nix/nix.conf",
                "nix-command et flakes, activés",
                "nix-command and flakes, enabled",
            ),
            (
                "nix shell nixpkgs#<paquet>",
                "essayer, le temps d'un shell",
                "try it, for one shell",
            ),
            (
                "nix profile add nixpkgs#<paquet>",
                "l'ajouter à son profil",
                "add it to your profile",
            ),
            (
                "nixos-anywhere -f .#<hôte> root@<cible>",
                "installer NixOS à distance",
                "install NixOS remotely",
            ),
        ),
    ),
    "pycharm": (
        "PyCharm",
        (
            (
                "pycharm {el_dir}",
                "ouvrir le dépôt dans l'IDE",
                "open the checkout in the IDE",
            ),
            (
                "make pycharm_configure",
                "rejouer exécutions et exclusions du .idea",
                "replay the .idea run configs and exclusions",
            ),
        ),
    ),
    "android": (
        "Android Studio",
        (
            (
                "studio",
                "lancer Android Studio (alias : android-studio)",
                "start Android Studio (alias: android-studio)",
            ),
            (
                "grep -cE 'vmx|svm' /proc/cpuinfo",
                "0 : pas de KVM imbriqué, l'émulateur ne tournera pas",
                "0: no nested KVM, the emulator will not run",
            ),
        ),
    ),
    "avd": (
        "Émulateur Android",
        (
            (
                "~/android/emulator/emulator -avd erplibre",
                "ouvrir l'AVD (par ssh -XC)",
                "open the AVD (over ssh -XC)",
            ),
            (
                "~/android/platform-tools/adb devices",
                "voir l'émulateur en marche",
                "see the running emulator",
            ),
            (
                "id -nG | grep -w kvm",
                "groupe kvm, sinon pas d'émulateur",
                "kvm group, or no emulator",
            ),
        ),
    ),
    "mobile": (
        "ERPLibre mobile",
        (
            (
                "cd {el_dir}/mobile/erplibre_home_mobile",
                "le dépôt de l'application mobile",
                "the mobile app checkout",
            ),
            (
                "npm test",
                "rejouer les tests Vitest",
                "replay the Vitest tests",
            ),
            (
                "npm start",
                "servir l'application sans Android ni émulateur",
                "serve the app without Android or emulator",
            ),
            (
                "tail -40 ~/erplibre-mobile-build.log",
                "le journal détaillé de la compilation",
                "the detailed build log",
            ),
        ),
    ),
    "forgejo": (
        "Forgejo",
        (
            (
                "http://<ip>:3000",
                "forge git, compte et mot de passe erplibre",
                "git forge, account and password erplibre",
            ),
            (
                "sudo systemctl status forgejo",
                "état du service",
                "the service's state",
            ),
            (
                "sudo journalctl -u forgejo -f",
                "suivre son journal",
                "follow its log",
            ),
        ),
    ),
    "gnome_ext": (
        "Extensions GNOME",
        (
            (
                "{ext_app}",
                "le gestionnaire d'extensions, sur le bureau",
                "the extension manager, on the desktop",
            ),
            (
                "gnome-extensions enable <uuid>",
                "activer depuis le bureau",
                "enable from the desktop",
            ),
            (
                "dbus-run-session -- gnome-extensions enable <uuid>",
                "activer depuis ssh",
                "enable over ssh",
            ),
        ),
    ),
    "aidev": (
        "Outils d'IA",
        (
            ("claude", "lancer l'agent de code", "start the coding agent"),
            (
                "ls ~/.claude/commands",
                "les commandes /commit et /todo_* posées",
                "the /commit and /todo_* commands installed",
            ),
            (
                "rtk gain",
                "les tokens économisés jusqu'ici",
                "tokens saved so far",
            ),
            (
                "starship --version",
                "l'invite du shell, accrochée au démarrage",
                "the shell prompt, hooked at startup",
            ),
        ),
    ),
}


# Gestionnaire d'extensions GNOME posé par chaque famille de paquets. Fedora
# n'empaquette pas « extension-manager » : sa liste installe
# gnome-extensions-app, et le guide doit nommer la commande présente.
GNOME_EXT_APP: dict[str, str] = {"dnf": "gnome-extensions-app"}


def tool_rows(cle: str, el_dir: str, mgr: str = "") -> tuple[str, tuple]:
    """(libellé, lignes) d'un outil, ses gabarits substitués.

    « {el_dir} » devient la racine d'installation ; « {ext_app} », le
    gestionnaire d'extensions que la famille `mgr` (apt, dnf…) installe.
    """
    entree = TOOL_GUIDE.get(cle)
    if not entree:
        return "", ()
    libelle, lignes = entree
    ext_app = GNOME_EXT_APP.get(mgr, "extension-manager")
    return libelle, tuple(
        (
            cmd.replace("{el_dir}", el_dir or "~/git/erplibre").replace(
                "{ext_app}", ext_app
            ),
            fr,
            en,
        )
        for cmd, fr, en in lignes
    )


def zypper_guide(rolling: bool) -> tuple[tuple[str, str, str], ...]:
    """Aide-mémoire zypper. `rolling` : Tumbleweed plutôt que Leap.

    La ligne de mise à jour n'est PAS la même, et ce n'est pas une préférence de
    style : « up » sur Leap, dont la version est figée, et « dup » sur
    Tumbleweed, où chaque mise à jour est un instantané complet de la
    distribution. La doc amont est catégorique — « on Tumbleweed you will never
    have to use zypper-up » — et « up » y laisse traîner des paquets retirés des
    dépôts, donc des dépendances bancales. Le déploiement sait laquelle des deux
    il installe : autant que le guide le sache aussi.
    """
    upgrade = (
        ("sudo zypper dup", "mettre à jour (rolling)", "upgrade (rolling)")
        if rolling
        else (
            "sudo zypper up",
            "mettre à jour le système",
            "upgrade the system",
        )
    )
    return (
        ("sudo zypper ref", "rafraîchir les dépôts", "refresh the repos"),
        upgrade,
        ("sudo zypper in <paquet>", "installer", "install"),
        ("sudo zypper rm <paquet>", "retirer", "remove"),
        ("zypper se <motif>", "chercher", "search"),
        ("zypper info <paquet>", "détails d'un paquet", "package details"),
        ("zypper se -i", "lister l'installé", "list installed"),
        ("zypper lu", "mises à jour disponibles", "available updates"),
        (
            "sudo zypper ps -s",
            "à redémarrer après MAJ",
            "restart after upgrade",
        ),
    )


# Lignes valables partout, quelle que soit la distribution.
SYSTEM_GUIDE: tuple[tuple[str, str, str], ...] = (
    ("hostname -I", "adresse IP de la VM", "the VM's IP address"),
    ("df -h /", "espace disque", "disk space"),
    ("free -h", "mémoire", "memory"),
)
# Ajoutées SEULEMENT quand il n'y a pas de section ERPLibre : celle-ci montre
# déjà les deux commandes, sur un service qui existe vraiment. Sur une VM
# déployée sans ERPLibre, elles manqueraient.
SERVICE_GUIDE: tuple[tuple[str, str, str], ...] = (
    ("systemctl status <service>", "état d'un service", "a service's state"),
    ("journalctl -u <service> -f", "suivre son journal", "follow its log"),
)


# N'apparaît que sur une VM déployée AVEC un bureau. Un gestionnaire de
# connexion installé après que graphical.target est atteinte ne démarre pas de
# lui-même : une cible active ne rattrape pas un service ajouté après coup, et
# « enable » seul ne démarre rien. « display-manager » est l'alias que GDM et
# LightDM posent tous deux, d'où une seule ligne pour GNOME comme pour
# Cinnamon ; « restart » démarre aussi une unité arrêtée.
#
# L'accès distant passe par RDP sur 3389 — GNOME Remote Desktop, ou xrdp —
# sauf Cinnamon sur Arch, servi par TigerVNC sur 5901 (_QEMU_DESKTOP_REMOTE,
# dans script/todo/qemu_install.py). Le guide ne sait pas quelle saveur a été
# posée, d'où une seule ligne qui nomme les deux. L'adresse de la VM n'est
# routée que depuis l'hôte libvirt : le tunnel part donc du poste de travail,
# à travers cet hôte.
DESKTOP_GUIDE: tuple[tuple[str, str, str], ...] = (
    (
        "systemctl status display-manager",
        "état du bureau graphique",
        "graphical desktop state",
    ),
    (
        "sudo systemctl restart display-manager",
        "(re)démarrer l'écran de connexion",
        "(re)start the login screen",
    ),
    (
        "ssh -L 3390:<ip>:3389 <hote-libvirt>",
        "depuis le poste : client RDP sur localhost:3390, compte et mot de "
        "passe de la VM (Cinnamon sur Arch : VNC, 5901 au lieu de 3389)",
        "from the workstation: RDP client on localhost:3390, the VM's user "
        "and password (Cinnamon on Arch: VNC, 5901 instead of 3389)",
    ),
)


def erplibre_guide(
    el_dir: str, el_make: str = "", editor: str = ""
) -> tuple[tuple[str, str, str], ...]:
    """Commandes ERPLibre de la VM.

    `el_dir` : racine de l'installation (~/git/erplibre en développement,
    /opt/erplibre en production). Toutes les autres lignes sont relatives à ce
    répertoire, d'où le « cd » en tête.

    `el_make` : cible make qui a installé la VM, réutilisée pour la mettre à
    jour. Vide, le guide s'arrête à « git pull » plutôt que d'annoncer une cible
    qui n'est pas celle du profil retenu.

    `editor` : éditeur de l'hôte, quand il a pu être déterminé. Sans lui on
    nomme le fichier de configuration sans nommer d'éditeur — « vi » n'est pas
    garanti sur toutes les images cloud, et un guide qui propose une commande
    absente est pire que muet.
    """
    rows = [
        (f"cd {el_dir}", "aller au dépôt", "go to the checkout"),
        ("make todo", "menu ERPLibre (TODO)", "ERPLibre menu (TODO)"),
    ]
    if editor:
        rows.append(
            (
                f"{editor} config.conf",
                "éditer le serveur",
                "edit the server",
            )
        )
    else:
        rows.append(
            (
                "config.conf",
                "configuration du serveur",
                "the server's config",
            )
        )
    rows += [
        (
            "sudo systemctl restart erplibre",
            "redémarrer le serveur",
            "restart the server",
        ),
        ("systemctl status erplibre", "état du serveur", "server state"),
        ("journalctl -u erplibre -f", "suivre son journal", "follow its log"),
        ("./run.sh -d <base>", "lancer à la main", "run it by hand"),
        (
            "./script/addons/update_addons_all.sh <base>",
            "mise à jour des modules",
            "update the modules",
        ),
        (
            f"git pull && make {el_make}" if el_make else "git pull",
            ("mise à jour ERPLibre/Odoo" if el_make else "mettre à jour le dépôt"),
            "update ERPLibre/Odoo" if el_make else "update the checkout",
        ),
        ("http://<ip>:8069", "interface web", "web interface"),
    ]
    return tuple(rows)


# Plancher de largeur de l'encadré. Au-dessus, il SUIT le contenu : un cadre
# plus étroit que ce qu'il encadre serait pire qu'un cadre large. C'est au
# contenu de rester sous 80 colonnes — un guide qui se replie sur un terminal
# standard est illisible, et un test le vérifie pour les sept distributions.
MOTD_MIN_WIDTH = 62


def _pick(pair: tuple[str, str], lang: str) -> str:
    """Membre fr ou en d'un couple de libellés."""
    return pair[1] if lang == "en" else pair[0]


def gloss_col(*blocks: tuple[tuple[str, str, str], ...]) -> int:
    """Colonne où commencent les gloses de ces blocs : la commande la plus
    longue, plus deux espaces."""
    return max(len(cmd) for rows in blocks for cmd, _fr, _en in rows) + 2


def motd_block(
    title: str, rows: tuple[tuple[str, str, str], ...], lang: str, col: int
) -> list[str]:
    """Un bloc du guide : un titre, puis « commande <espaces> glose » alignées.

    `col` est donné plutôt que déduit du bloc : les blocs de commandes courtes
    partagent une colonne commune, sans quoi le bloc « système » se tasserait à
    treize caractères là où celui des paquets en occupe trente. Le bloc
    ERPLibre, lui, garde la sienne — sa commande la plus longue fait
    43 caractères, et l'imposer au guide entier ferait déborder les lignes de
    80 colonnes.
    """
    out = [f"  {title}"]
    for cmd, gloss_fr, gloss_en in rows:
        out += _lignes_glose(cmd, _pick((gloss_fr, gloss_en), lang), col)
    return out


# La largeur du cadre, bordure comprise. Un guide plus large qu'un terminal
# ordinaire se replie tout seul, n'importe où, et l'alignement en deux
# colonnes — la seule chose qui le rend lisible d'un coup d'œil — disparaît.
MOTD_MAX_WIDTH = 80
# Ce qui reste au contenu : build_motd ajoute quatre colonnes de cadre.
MOTD_TEXT_WIDTH = MOTD_MAX_WIDTH - 4
# En deçà, replier la glose en colonne donnerait des bribes de trois mots.
MOTD_GLOSE_MIN = 24


def _lignes_glose(cmd: str, glose: str, col: int) -> list[str]:
    """Les lignes d'UNE entrée, repliées pour tenir dans MOTD_MAX_WIDTH.

    DEUX MISES EN PAGE, et la place restante décide. Tant qu'il reste de quoi
    écrire, la glose garde sa colonne et ses suites s'alignent dessous :
    c'est cet alignement qui fait lire un bloc d'un coup d'œil. Quand la
    commande est longue au point qu'il ne reste plus rien, la garder
    donnerait des bribes — la glose passe alors sous sa commande, indentée de
    six, et retrouve toute la largeur.

    L'INDENTATION APPARTIENT À CETTE FONCTION. La laisser à l'appelant, qui
    alignait toute suite sur la tête, annulait le second cas : la glose
    repliée repartait à la colonne d'où elle venait d'être chassée.

    Une glose vide ne rend que la commande : le bloc du système en a.
    """
    tete = f"    {cmd.ljust(col)}"
    if not glose.strip():
        return [tete.rstrip()]
    place = MOTD_TEXT_WIDTH - len(tete)
    if place >= MOTD_GLOSE_MIN:
        morceaux = textwrap.wrap(glose, place)
        return [tete + morceaux[0]] + [" " * len(tete) + m for m in morceaux[1:]]
    return [tete.rstrip()] + [
        "      " + m for m in textwrap.wrap(glose, MOTD_TEXT_WIDTH - 6)
    ]


def build_motd(
    distro: str,
    version: str,
    arch: str,
    lang: str = "fr",
    el_dir: str = "",
    el_make: str = "",
    editor: str = "",
    desktop: bool = False,
    tools: tuple = (),
) -> str:
    """Texte du /etc/motd de la VM. Fonction PURE : aucun I/O, donc testable.

    La section ERPLibre n'apparaît qu'avec `el_dir` : une VM déployée sans
    installation ne doit pas annoncer un dépôt et un service qui n'existent pas.
    Le bloc « Bureau » suit la même règle avec `desktop` : sur un serveur, ces
    deux commandes ne mèneraient à aucune unité.
    """
    body: list[str] = []
    mgr = DISTRO_PKG.get(distro, "")
    if mgr == "zypper":
        pkg_rows = zypper_guide(version == "tumbleweed")
    else:
        pkg_rows = PKG_GUIDE.get(mgr, ())
    sys_rows = SYSTEM_GUIDE if el_dir else SYSTEM_GUIDE + SERVICE_GUIDE
    narrow = gloss_col(pkg_rows or sys_rows, sys_rows)
    if pkg_rows:
        body += motd_block(
            f"{_pick(('Paquets', 'Packages'), lang)} — {mgr}",
            pkg_rows,
            lang,
            narrow,
        )
    # yay arrive avec l'amorçage d'installation, pas avec l'image : une VM
    # déployée sans installation n'annonce donc pas une commande absente.
    # C'est la règle du bloc ERPLibre ci-dessous, appliquée au même signal.
    if mgr == "pacman" and el_dir:
        body.append("")
        body += motd_block("AUR — yay", AUR_GUIDE, lang, narrow)
    if el_dir:
        body.append("")
        el_rows = erplibre_guide(el_dir, el_make, editor)
        body += motd_block("ERPLibre", el_rows, lang, gloss_col(el_rows))
    # UN BLOC PAR OUTIL POSÉ, titré de son libellé. La liste vient de
    # l'appelant, filtrée par la machine : annoncer un outil que l'
    # architecture ou l'absence de bureau écarte enverrait chercher une
    # commande qui ne sera jamais là. L'ordre est celui de la table, pour que
    # deux VM au même équipement rendent le même guide.
    for cle in TOOL_GUIDE:
        if cle not in (tools or ()):
            continue
        libelle, lignes = tool_rows(cle, el_dir, mgr)
        if not lignes:
            continue
        body.append("")
        body += motd_block(libelle, lignes, lang, gloss_col(lignes))
    # Même règle que le bloc AUR : il ne paraît qu'avec une installation,
    # parce que c'est elle qui pose le module dont ces lignes parlent.
    if mgr == "nix" and el_dir:
        body.append("")
        body += motd_block(
            _pick(("NixOS — déclaratif", "NixOS — declarative"), lang),
            nixos_rows(el_dir),
            lang,
            gloss_col(nixos_rows(el_dir)),
        )
    if desktop:
        body.append("")
        body += motd_block(
            _pick(("Bureau", "Desktop"), lang),
            DESKTOP_GUIDE,
            lang,
            gloss_col(DESKTOP_GUIDE),
        )
    body.append("")
    body += motd_block(_pick(("Système", "System"), lang), sys_rows, lang, narrow)
    title = f"ERPLibre · {distro_label(distro, version)} · {arch}"
    width = max(MOTD_MIN_WIDTH, max([len(line) for line in body] + [len(title)]) + 4)
    head = [
        "╭" + "─" * (width - 2) + "╮",
        "│ " + title.ljust(width - 4) + " │",
        "╰" + "─" * (width - 2) + "╯",
    ]
    foot = [
        "",
        "  "
        + _pick(
            (
                "Guide écrit au déploiement par",
                "Guide written at deploy time by",
            ),
            lang,
        )
        + " script/qemu/deploy_qemu.py",
    ]
    return "\n".join(head + [""] + body + foot) + "\n"


def invoking_home() -> Path:
    """Foyer de l'utilisateur qui a lancé le script, sudo compris.

    Le script tourne sous sudo : `Path.home()` y renvoie /root, où il n'y a
    aucune configuration git à reprendre.
    """
    try:
        return Path(os.path.expanduser(f"~{invoking_user()}"))
    except (KeyError, RuntimeError):
        return Path.home()


def _git_global(key: str, home: Path) -> str:
    """Valeur d'une clé de la configuration git GLOBALE de `home`.

    HOME est forcé plutôt que de lire ~/.gitconfig à la main : git accepte DEUX
    emplacements pour sa configuration globale (~/.gitconfig et
    ~/.config/git/config), et lui poser la question évite de trancher à sa place.
    """
    try:
        res = subprocess.run(
            ["git", "config", "--global", "--get", key],
            capture_output=True,
            text=True,
            timeout=5,
            env=dict(os.environ, HOME=str(home)),
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return res.stdout.strip() if res.returncode == 0 else ""


def host_editor(home: Path) -> str:
    """Éditeur que l'hôte utilise, dans l'ordre où git le résout lui-même.

    core.editor, puis $VISUAL/$EDITOR, puis /usr/bin/editor — le lien des
    alternatives Debian, qui est LA réponse à « quel éditeur ce système
    utilise-t-il » quand rien n'est configuré. Ailleurs ce lien n'existe pas et
    on ne devine pas : mieux vaut ne rien écrire que d'imposer un éditeur.

    GIT_EDITOR est volontairement IGNORÉ. Les outils qui appellent git sans
    interaction le posent à « true » pour empêcher toute ouverture d'éditeur ;
    le recopier dans la VM y désactiverait silencieusement l'éditeur de git.
    """
    editor = _git_global("core.editor", home)
    if not editor:
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or ""
    if not editor:
        try:
            editor = Path("/usr/bin/editor").resolve(strict=True).name
        except OSError:
            editor = ""
    return editor.strip()


def editor_binary(editor: str) -> str:
    """Binaire seul d'une commande d'éditeur (« code --wait » -> « code »).

    Le guide affiche le binaire, pas la commande complète : les options de git
    (attente de fermeture, fichier temporaire) n'ont pas de sens pour ouvrir un
    fichier de configuration à la main.
    """
    if not editor.strip():
        return ""
    return editor.split()[0].rsplit("/", 1)[-1]


# Éditeurs que la VM sait se donner : binaire de l'hôte -> (paquet, binaire dans
# la VM). Le nom du paquet est le MÊME sur apt, dnf, zypper et pacman pour ces
# trois-là — vérifié pour chacun ; « vi » est fourni par vim, et le paquet
# neovim installe « nvim ».
#
# Cette table est la SEULE autorité, et elle décide de trois choses à la fois :
# le paquet que l'installation ajoute, la commande que le guide affiche, et la
# valeur de core.editor dans la VM. Les tenir liées est le point : un
# « core.editor = code » pointant un binaire absent fait échouer « git commit »
# (« cannot run code »), et un guide qui nomme une commande absente est pire que
# muet. Un éditeur hors de cette table est donc ignoré — pas deviné.
EDITOR_PACKAGES: dict[str, tuple[str, str]] = {
    "vim": ("vim", "vim"),
    "vi": ("vim", "vim"),
    "nvim": ("neovim", "nvim"),
    "neovim": ("neovim", "nvim"),
    "nano": ("nano", "nano"),
}


def vm_editor(home: Path) -> tuple[str, str]:
    """(paquet, binaire) de l'éditeur à donner à la VM, ou deux chaînes vides."""
    return EDITOR_PACKAGES.get(editor_binary(host_editor(home)), ("", ""))


def build_gitconfig(name: str, email: str, editor: str) -> str:
    """~/.gitconfig de la VM. Chaîne vide si l'hôte n'a rien à transmettre.

    Une VM de développement sert à produire des commits, et un commit sans
    identité est refusé par git (« Please tell me who you are ») : reprendre
    celle de l'hôte évite de la retaper sur chaque machine, et surtout évite les
    commits signés d'un « erplibre@<nom-de-vm> » que personne ne reconnaît.

    INDENTATION EN ESPACES, jamais en tabulation. git accepte les deux, mais ce
    texte part dans un scalaire bloc YAML où une tabulation en tête de ligne est
    une erreur FATALE : cloud-init rejette alors le user-data en entier et la VM
    démarre sans utilisateur ni clé SSH, donc inaccessible.
    """
    lines: list[str] = []
    if name or email:
        lines.append("[user]")
        if name:
            lines.append(f"    name = {name}")
        if email:
            lines.append(f"    email = {email}")
    if editor:
        lines += ["[core]", f"    editor = {editor}"]
    return "\n".join(lines) + "\n" if lines else ""


# Les images cloud dont le module « keyboard » de cloud-init ne peut pas
# aboutir : il finit par « systemctl restart console-setup », service qui
# n'existe que si le paquet console-setup est installé, et les images
# cloud de Debian ne le portent pas. Le réglage EST écrit avant cet
# échec — dans /etc/default/keyboard, que localed et X relisent — mais
# cloud-init se déclare en erreur, et ce mot masque les vraies pannes dans le
# compte-rendu de déploiement. « proxmox » part de la même image Debian
# (image_candidates) : l'hyperviseur s'installe PAR-DESSUS, une fois
# cloud-init passé, et hérite donc du même échec.
DISTROS_CLAVIER_PAR_FICHIER = ("debian", "proxmox")

# Un locale se génère à partir de /etc/locale.gen et de nulle part ailleurs :
# « locale-gen xx_YY.UTF-8 » ne prend pas son argument pour une demande, il
# ne relit que ce fichier. Une famille qui n'a pas ce fichier — Fedora, la
# famille RHEL, openSUSE — embarque ses locales déjà générées.
LOCALE_A_GENERER = re.compile(r"^[a-z]{2,3}_[A-Z]{2}(\.|@|$)")


def locale_bootcmd_lines(locale: str) -> list[str]:
    """« bootcmd » qui GÉNÈRE le locale avant que cloud-init ne l'applique.

    Sur Debian, « update-locale LANG=xx_YY.UTF-8 » refuse un locale absent de
    ceux qui sont générés — « invalid locale settings » — et le module
    « locale » se solde par une erreur : la VM reste en C.UTF-8, sans autre
    signe que le compte-rendu de cloud-init, et le décalage ne se voit qu'aux
    messages, longtemps après.

    « bootcmd » et non « runcmd » : il tourne à l'étape init, AVANT les
    modules de configuration dont « locale » fait partie. runcmd viendrait
    après, et n'aurait plus rien à rattraper.

    Il tourne aussi à CHAQUE démarrage, d'où le premier grep : sans lui,
    /etc/locale.gen s'allonge d'une ligne identique par boot.

    La ligne est DÉCOMMENTÉE plutôt qu'ajoutée : le fichier porte déjà le
    catalogue entier en commentaires, et l'ajouter en produirait un doublon —
    cloud-init décommente ensuite la même, à l'étape d'après. Le doublon est
    inoffensif mais il ment sur qui a écrit quoi. L'ajout reste le recours
    pour un locale que le catalogue ne porte pas.
    """
    if not locale or not LOCALE_A_GENERER.match(locale):
        return []
    ligne = f"{locale} UTF-8"
    corps = (
        "[ -f /etc/locale.gen ] || exit 0; "
        f"grep -qxF '{ligne}' /etc/locale.gen && exit 0; "
        f"sed -i 's/^#[[:space:]]*{ligne}$/{ligne}/' /etc/locale.gen; "
        f"grep -qxF '{ligne}' /etc/locale.gen "
        f"|| echo '{ligne}' >> /etc/locale.gen; locale-gen"
    )
    return ["bootcmd:", f'  - [ sh, -c, "{corps}" ]']


def keyboard_lines(distro: str, layout: str, variant: str) -> list[str]:
    """Bloc « keyboard » de cloud-init, ou rien là où il échouerait."""
    if distro in DISTROS_CLAVIER_PAR_FICHIER:
        return []
    return ["keyboard:", f"  layout: {layout}", f"  variant: {variant}"]


def keyboard_files(
    distro: str, layout: str, variant: str
) -> list[tuple[str, str, str, str]]:
    """/etc/default/keyboard écrit directement, là où cloud-init échoue.

    C'est le fichier que le module de cloud-init aurait écrit, et celui que
    localed et X relisent : le clavier d'une VM graphique est le même,
    l'erreur de déploiement en moins.

    La disposition de la CONSOLE texte n'est perdue pour personne : sur cette
    image, ni console-setup ni systemd-vconsole-setup n'existent, et aucun
    des deux chemins ne l'appliquait. Ce que cloud-init y écrivait était une
    valeur que rien ne lisait.
    """
    if distro not in DISTROS_CLAVIER_PAR_FICHIER:
        return []
    contenu = f"XKBMODEL=pc105\nXKBLAYOUT={layout}\nXKBVARIANT={variant}\nXKBOPTIONS=\n"
    return [("/etc/default/keyboard", "0644", contenu, "")]


def write_files_lines(
    entries: list[tuple[str, str, str, str]],
) -> list[str]:
    """Bloc « write_files » de cloud-init pour des fichiers TEXTE.

    entries : (chemin, mode, contenu, propriétaire) ; propriétaire vide = root.

    Deux règles YAML dont le non-respect coûte TOUTE la configuration — une
    erreur de syntaxe fait rejeter le user-data en ENTIER, sans message sur la
    console : la VM démarre nue, sans utilisateur ni clé SSH, inaccessible.
      - Le mode est une CHAÎNE, entre guillemets. « permissions: 644 » non quoté
        est lu comme 644 DÉCIMAL et appliqué tel quel, soit 0o1204 soit le bit
        setuid allumé et des droits absurdes, sans le moindre avertissement.
      - Le contenu est un scalaire bloc « | » indenté de six espaces, dont la
        PREMIÈRE ligne non vide fixe l'indentation de référence : les suivantes
        doivent être au moins aussi indentées. Les caractères d'encadrement
        UTF-8 passent sans échappement.

    Un propriétaire impose « defer: true » : write_files tourne à l'étape init,
    AVANT la création des utilisateurs, donc le chown vers le compte de la VM
    échouerait. Reporté à l'étape finale, il passe — et le suivi d'installation
    attend de toute façon la fin de cloud-init avant de se connecter.
    """
    out = ["write_files:"]
    for path, mode, content, owner in entries:
        out.append(f"  - path: {path}")
        out.append(f"    permissions: '{mode}'")
        if owner:
            out.append(f"    owner: {owner}:{owner}")
            out.append("    defer: true")
        out.append("    content: |")
        # textwrap.indent laisse les lignes vides VIDES : six espaces résiduels
        # survivraient au scalaire bloc et se retrouveraient dans le fichier,
        # invisibles en revue et bien présents à l'écran.
        out += textwrap.indent(content.rstrip("\n"), "      ").split("\n")
    return out


# Préfixe des fichiers d'accueil embarqués dans l'initrd de l'installateur.
# Un préfixe, et non un répertoire : le cpio est déplié séquentiellement et les
# répertoires parents manquants ne sont pas créés — une entrée
# « erplibre/etc-motd » sans entrée « erplibre » ferait échouer le dépliage de
# l'initrd ENTIER, donc l'installation. Les fichiers restent à la racine.
INSTALLER_GUIDE_PREFIX = "erplibre-"


def installer_guide_name(path: str) -> str:
    """Nom dans l'initrd du fichier destiné au chemin `path` de la VM.

    « /etc/motd » -> « erplibre-etc-motd ». Un nom PLAT, dérivé du chemin : les
    deux fonctions qui s'en servent (le preseed qui copie, l'initrd qui range)
    le calculent de la même façon, donc elles ne peuvent pas diverger.
    """
    return INSTALLER_GUIDE_PREFIX + path.strip("/").replace("/", "-")


# Où chaque famille de distribution range ses ancres de confiance, et par
# quelle commande elle les relit. La même table vit dans
# script/qemu_cache/rules.go, côté cache ; un test les compare, la dérive
# entre deux copies étant le seul risque de cette duplication.
#
# Les familles portent le nom de leur gestionnaire de paquets, comme
# « _QEMU_DISTRO_FAMILY » du menu.
# Trois valeurs par famille : où poser l'ancre, quelle commande relit le
# magasin, et quel FAISCEAU cette commande régénère.
CACHE_TRUST = {
    "pacman": (
        "/etc/ca-certificates/trust-source/anchors",
        "trust extract-compat",
        "/etc/ssl/certs/ca-certificates.crt",
    ),
    "apt": (
        "/usr/local/share/ca-certificates",
        "update-ca-certificates",
        "/etc/ssl/certs/ca-certificates.crt",
    ),
    "dnf": (
        "/etc/pki/ca-trust/source/anchors",
        "update-ca-trust",
        "/etc/pki/tls/certs/ca-bundle.crt",
    ),
    # openSUSE n'écrit aucun « /etc/ssl/certs/ca-certificates.crt » : son
    # faisceau est « ca-bundle.pem ». Une variable qui vise un fichier absent
    # fait échouer pip sur « Could not find a suitable TLS CA certificate
    # bundle », en ligne comme hors ligne.
    "zypper": (
        "/etc/pki/trust/anchors",
        "update-ca-certificates",
        "/etc/ssl/ca-bundle.pem",
    ),
}

# pip embarque son propre jeu de certificats et IGNORE le magasin système ;
# npm fait de même. Poser l'autorité suffit à pacman et à apt, pas à eux.
#
# Les variables visent le FAISCEAU, non le certificat du cache : pointer
# celui-là ferait perdre à pip toutes les autres autorités — il échouerait sur
# le premier hôte que le cache ne déchiffre pas, et le jour où le cache
# disparaît alors que la VM garde sa variable.
CACHE_ENV_VARS = ("PIP_CERT", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS")

# Les faisceaux connus, essayés dans cet ordre quand celui de la famille
# manque. Une image ne porte pas toujours le chemin canonique de sa
# distribution : sur une Fedora récente, « /etc/pki/tls/certs/ca-bundle.crt »
# peut ne pas exister alors que le faisceau extrait, lui, est là. Or une
# variable qui vise un fichier ABSENT fait échouer pip sur « Could not find a
# suitable TLS CA certificate bundle » — tout casse, au lieu de rien.
CA_BUNDLE_CANDIDATS = (
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/ssl/ca-bundle.pem",
)

# Ce qu'une VM déployée l'amont du cache coupé reçoit en plus. L'audit de npm
# interroge un service distant qu'aucun cache ne peut rejouer : hors ligne il
# échoue à chaque installation sans rien vérifier. La variable reste dans la
# VM après son installation ; un « npm config set audit true » la contredit.
# Séparée de CACHE_ENV_VARS, que le binaire du cache recopie et que le test
# d'accord avec le Go compare.
OFFLINE_ENV_VARS = (("NPM_CONFIG_AUDIT", "false"),)

# Ce qu'une VM déployée l'amont coupé exécute tôt au démarrage. Une image qui
# active systemd-time-wait-sync — celle d'Arch — retient time-sync.target
# jusqu'à la première synchronisation NTP, et « cloud-final » est ordonné
# après : sans serveur de temps joignable, l'étape finale ne démarre jamais, ni
# les clés d'hôte ssh qu'elle génère, et la VM reste sans ssh. L'arrêter lève
# l'attente ; une image qui ne l'active pas n'en voit aucun effet. « bootcmd »
# tourne à l'étape réseau de cloud-init, avant l'étape finale.
OFFLINE_BOOTCMD = [
    "bootcmd:",
    "  - systemctl stop --no-block systemd-time-wait-sync.service || true",
]

# NixOS n'a pas d'ancre de confiance PAR FICHIER : /etc est généré depuis le
# store et monté en lecture seule, donc la forme de CACHE_TRUST — un
# répertoire où déposer, une commande qui relit — n'y existe pas. Le
# téléchargeur n'est pas non plus le même : mesuré, une LECTURE passe par le
# client et honore une variable de session, mais RÉALISER une dérivation
# passe par nix-daemon, qui ne la voit pas. Seul un fragment systemd
# l'atteint.
#
# /run/systemd/system est un tmpfs, donc inscriptible quand /etc ne l'est
# pas : le fragment y vit, et il prend effet sans reconstruction — ce qui est
# tout l'enjeu, la première reconstruction étant elle-même le premier
# téléchargement.
#
# Le faisceau est la CONCATÉNATION de celui du système et de l'autorité :
# donner l'autorité seule ferait cesser d'approuver tout le reste.
NIX_CA_DIR = "/var/lib/erplibre"
NIX_CA_BUNDLE = f"{NIX_CA_DIR}/ca-bundle.crt"
NIX_CA_SYSTEME = "/etc/ssl/certs/ca-certificates.crt"
NIX_DROPIN = "/run/systemd/system/nix-daemon.service.d/10-erplibre-cache.conf"

# Les variables qui portent le faisceau aux consommateurs d'une SESSION.
#
# Elles sont la seule voie ici : les quatre familles impératives déposent
# l'autorité dans le magasin du système, que tout lit sans qu'on demande, et
# qui SURVIT à sudo puisque ce n'est pas un environnement. NixOS n'a pas ce
# magasin — /etc/ssl/certs est un lien vers le store — donc chaque
# consommateur doit être pointé, et sudo les efface tous.
NIX_CA_VARS = (
    "SSL_CERT_FILE",
    "CURL_CA_BUNDLE",
    "GIT_SSL_CAINFO",
    "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
    "PIP_CERT",
)


def nix_trust_commands() -> list[str]:
    """Ce qui fait approuver l'autorité du cache par nix, sans reconstruire.

    Mesuré sur une VM interceptée : sans cela « nix-shell -p hello » échoue
    sur « self-signed certificate in certificate chain » ; avec, la dérivation
    est réalisée depuis cache.nixos.org à travers le cache, et le magasin
    garde ses .narinfo — ce qui rend le hors ligne possible ensuite.
    """
    dossier = NIX_DROPIN.rsplit("/", 1)[0]
    return [
        f"mkdir -p {NIX_CA_DIR} {dossier}",
        f"cat {NIX_CA_SYSTEME} {NIX_CA_DIR}/{CACHE_CERT_NAME} > {NIX_CA_BUNDLE}",
        f"printf '[Service]\\nEnvironment=NIX_SSL_CERT_FILE=%s\\n"
        f"Environment=CURL_CA_BUNDLE=%s\\n' {NIX_CA_BUNDLE} {NIX_CA_BUNDLE}"
        f" > {NIX_DROPIN}",
        "systemctl daemon-reload",
        # Socket-activé : arrêter les deux fait reprendre l'environnement à
        # la prochaine connexion.
        "systemctl stop nix-daemon 2>/dev/null || true",
        "systemctl restart nix-daemon.socket 2>/dev/null || true",
        # ET sudo, sans quoi rien de ce que la commande exporte ne survit :
        # « sudo nixos-rebuild switch » évalue la configuration en allant
        # chercher des centaines de narinfo, et les demandait toutes sans
        # l'autorité. Les autres familles n'en ont pas besoin pour la même
        # raison qu'elles n'ont pas besoin des variables : leur magasin
        # système n'est pas un environnement.
        commande_sudoers(NIX_CA_VARS),
    ]


CACHE_CERT_NAME = "erplibre-cache.crt"

# Les familles à qui AUCUN des trois gestes de CACHE_TRUST ne s'applique.
#
# « nix » en est une : NixOS n'a pas de dossier d'ancres inscriptible — /usr
# n'y existe qu'en lecture seule et /etc est produit par le système —, aucune
# commande de mise à jour du magasin, et son faisceau est un lien du store que
# seule une reconstruction change. Y recopier une ligne calquée sur apt
# rendrait le contrôle vert sans rien poser : la VM resterait interceptée et
# sans autorité, c'est-à-dire muette sur chaque téléchargement HTTPS.
#
# Le détournement, lui, porte sur tout le pont. Une VM de ces familles doit
# donc en être SOUSTRAITE, faute de quoi elle ne télécharge plus rien — et le
# message qu'elle rendrait, « self-signed certificate in certificate chain »,
# ne dit rien d'une famille sans magasin.
# Plus aucune famille n'y figure. « nix » y était tant qu'on ne savait pas
# lui donner l'autorité : il l'a désormais par un fragment systemd, mesuré.
# La table reste, et le repli avec elle — une famille future sans magasin
# retomberait dessus plutôt que d'être interceptée sans rien.
CACHE_SANS_AUTORITE: frozenset = frozenset()


def cache_sans_autorite(distro: str) -> bool:
    """La VM de `distro` peut-elle recevoir l'autorité du cache ?

    Non quand sa famille n'a pas de magasin de certificats où l'écrire. Le
    déploiement l'exempte alors du détournement plutôt que de la laisser
    échouer sur un certificat qu'elle ne peut pas apprendre.
    """
    famille = cache_family(distro)
    return bool(famille) and famille in CACHE_SANS_AUTORITE


def cache_family(distro: str) -> str:
    """Famille de gestionnaire de paquets d'un système du catalogue.

    Lue de DISTRO_PKG, qui est LA table du catalogue, plutôt que recopiée
    ici : une copie dérive, et le système qu'elle oublie est déployé SANS
    l'autorité du cache, alors que le détournement, lui, porte sur tout le
    pont. Chaque téléchargement HTTPS y échoue sur « self-signed certificate
    in certificate chain », message qui ne dit rien d'une table incomplète.
    """
    return DISTRO_PKG.get(distro, "")


# ---------------------------------------------------------------------------
# Soustraire une VM au cache : l'exception par adresse MAC
# ---------------------------------------------------------------------------

# Le détournement du cache est TRANSPARENT et vaut pour tout le pont. Ne pas
# donner l'autorité à une VM ne la dispense donc pas d'être interceptée : elle
# reçoit un certificat qu'elle ne reconnaît pas et échoue sur « self-signed
# certificate in certificate chain ». La seule exception qui vaille est posée
# sur l'HÔTE, et elle a besoin d'un identifiant stable — l'adresse MAC, fixée
# dans la définition du domaine, là où l'adresse IP vient d'un bail.
#
# D'où l'ordre imposé ici : la MAC est CHOISIE avant la création, l'exception
# est posée, et la VM démarre ensuite. L'inverse — créer puis lire la MAC —
# laisserait la fenêtre où cloud-init télécharge déjà.
CACHE_BIN = "/usr/local/bin/erplibre_go_qemu_cache"
CACHE_SERVICE = "erplibre-go-qemu-cache.service"
# La table nft que le service pose au démarrage et retire à l'arrêt : sa
# présence dit que l'ensemble des exceptions s'applique en ce moment.
CACHE_TABLE = "erplibre_qemu_cache"

# Le préfixe que QEMU/KVM se voit attribuer. S'en écarter ferait passer la VM
# pour une machine d'un autre constructeur auprès de ce qui lit les OUI.
MAC_PREFIXE = "52:54:00"


def mac_du_network(network: str) -> str:
    """La MAC déjà demandée dans l'argument --network, ou "".

    Une MAC posée à la main l'emporte : l'appelant sait ce qu'il veut, et lui
    en substituer une autre casserait une réservation DHCP.
    """
    for champ in network.split(","):
        cle, _, valeur = champ.partition("=")
        if cle.strip() == "mac":
            return valeur.strip()
    return ""


def macs_deja_prises(runner: Runner) -> set[str]:
    """Les MAC que portent les domaines existants, en minuscules.

    Libvirt refuse une MAC en double, mais l'erreur arrive au moment de la
    création, après le téléchargement de l'image. La lire avant coûte deux
    appels et rend le refus immédiat.
    """
    code, sortie = runner.run(
        ["virsh", "-c", LIBVIRT_URI, "list", "--all", "--name"],
        libvirt=True,
        check=False,
        capture=True,
    )
    if code:
        return set()
    prises: set[str] = set()
    for nom in (sortie or "").split("\n"):
        nom = nom.strip()
        if not nom:
            continue
        code, xml = runner.run(
            ["virsh", "-c", LIBVIRT_URI, "domiflist", nom],
            libvirt=True,
            check=False,
            capture=True,
        )
        if code:
            continue
        prises.update(
            m.lower()
            for m in re.findall(
                r"\b([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})\b", xml or ""
            )
        )
    return prises


def mac_neuve(prises: set[str]) -> str:
    """Une MAC du préfixe QEMU qu'aucun domaine ne porte.

    Le tirage est aléatoire sur trois octets : la collision est improbable,
    mais elle n'apparaîtrait qu'à la création, une fois l'image téléchargée.
    Une poignée d'essais suffit à la rendre impossible en pratique.
    """
    for _ in range(64):
        octets = [secrets.randbelow(256) for _ in range(3)]
        mac = MAC_PREFIXE + ":" + ":".join(f"{o:02x}" for o in octets)
        if mac not in prises:
            return mac
    raise RuntimeError("aucune adresse MAC libre après 64 tirages")


def network_avec_mac(network: str, mac: str) -> str:
    """Ajoute « mac=… » à l'argument --network, sans toucher au reste."""
    if mac_du_network(network):
        return network
    return f"{network},mac={mac}"


def cache_bypass_apply(args: argparse.Namespace, runner: Runner) -> str:
    """Pose l'exception et rend la MAC retenue, ou "" si rien n'est à faire.

    Rend "" sans se plaindre quand le cache n'est pas là ou ne tourne pas :
    dans ce cas rien n'intercepte, et la VM télécharge en direct — ce que
    l'appelant demandait. Se plaindre alors serait exiger d'installer un cache
    pour pouvoir s'en passer.

    L'exception est écrite dans un fichier ET posée à chaud dans l'ensemble
    nftables. Le fichier la fait survivre au redémarrage du service ;
    l'ensemble évite d'avoir à reposer les règles, ce qui couperait les
    téléchargements des autres VM en cours.

    Une exception DEMANDÉE et refusée termine le programme, avant la
    création de la VM : sans elle, la VM traverserait le cache. main()
    l'appelle dans son bloc `Defaire` : cette sortie y retire ce que le
    lancement a créé (disque, seed ou initrd) ; un fichier présent avant
    (--force) reste.
    """
    if not getattr(args, "cache_bypass", False):
        return ""
    if not os.path.isfile(CACHE_BIN):
        print("  cache absent de cet hôte : rien n'intercepte, rien à excepter")
        return ""
    code, _ = runner.run(
        ["systemctl", "is-active", "--quiet", CACHE_SERVICE],
        check=False,
        capture=True,
    )
    if code and not args.dry_run:
        print("  cache arrêté : rien n'intercepte, rien à excepter")
        return ""

    mac = mac_du_network(args.network) or mac_neuve(macs_deja_prises(runner))
    args.network = network_avec_mac(args.network, mac)

    langue = langue_des_messages(args)
    geste = (
        f"{shlex.quote(CACHE_BIN)} --bypass-add {shlex.quote(mac)}"
        f" --bypass-name {shlex.quote(args.name)}"
        # La commande passe par sudo, qui retire EL_LANG : la langue du
        # message du binaire va donc en option.
        f" --lang {shlex.quote(langue)}"
    )
    avec_nft = bool(shutil.which("nft"))
    # Le binaire écrit le fichier et rend sur sa sortie le geste à chaud.
    # Sans nft, les règles sont des « -A » iptables sans ensemble nommé :
    # l'exception ne peut entrer qu'en reposant la chaîne entière, ce que
    # fait le redémarrage du service.
    code, _ = runner.run(
        ["sh", "-c", shell_bypass(geste) if avec_nft else geste],
        privileged=True,
        check=False,
        capture=True,
    )
    if code:
        # Continuer ferait créer une VM qui traverse le cache alors que
        # l'appelant a demandé le contraire, sans que rien ne le dise plus
        # loin. Arrêter ici, avant virt-install, ne laisse aucun domaine : un
        # SystemExit non nul, que `Defaire` traite comme tout échec. Le motif
        # du refus vient d'être affiché par le binaire.
        sys.exit(
            _pick(
                (
                    f"Erreur : exception au cache non posée pour {args.name}"
                    f" ({mac}), déploiement arrêté avant la création de la"
                    " VM.",
                    f"Error: cache exception not set for {args.name}"
                    f" ({mac}), deployment stopped before the VM is"
                    " created.",
                ),
                langue,
            )
        )
    if not avec_nft:
        runner.run(["systemctl", "restart", CACHE_SERVICE], privileged=True)
    print(f"  VM soustraite au cache : {mac}")
    return mac


def shell_bypass(geste: str, nft: str = "nft") -> str:
    """Ligne sh qui lance `geste` et passe sa sortie à « nft -f - ».

    Rend un code non nul si le BINAIRE échoue, et non seulement si nft
    échoue. Un tube direct « geste | nft -f - » rend le code de son dernier
    membre, et nft réussit sur une entrée vide : un refus du binaire y
    passerait pour un succès. La sortie transite donc par une variable, dont
    l'affectation rend le code de la substitution ; nft n'est pas lancé.

    `nft` est la commande qui lance nft, privilège compris (« sudo nft »)
    quand la ligne ne tourne pas déjà en root. Sert à la pose d'une
    exception, et au retrait quand la table du cache est posée
    (shell_bypass_retrait).
    """
    return f'regle=$({geste}) && printf "%s\\n" "$regle" | {nft} -f -'


def shell_bypass_retrait(geste: str, sudo: str = "sudo") -> str:
    """Ligne sh qui retire une exception par `geste` (« … --bypass-del »),
    du fichier ET des règles qui s'appliquent, selon ce que l'hôte a posé.

    Rend un code non nul seulement si l'exception reste active quelque part,
    et rend 0 si elle ne l'est plus nulle part. Un retrait réussi ne passe
    donc pas pour un échec sur un hôte dont le service est arrêté, ni sur un
    hôte sans nft.

    - Table nft du cache présente : le geste rendu va à « nft -f - » par
      shell_bypass. L'ensemble garde l'exception tant que nft ne l'a pas
      retirée : un échec de nft est un échec du retrait.
    - Pas de table, service actif : règles iptables, sans ensemble nommé. Le
      service s'arrête AVANT le geste, son arrêt ne défaisant que les règles
      des MAC encore dans le fichier ; il repart quel que soit le sort du
      geste, et la ligne rend le code du geste.
    - Service arrêté : aucune règle ne s'applique et le fichier suffit. nft
      n'est pas lancé : faute de table, il échouerait sur une exception bel
      et bien retirée.

    `sudo` préfixe chaque commande privilégiée (« sudo », « sudo -n ») ;
    `geste` porte déjà le sien. La sortie du geste n'est lue que par nft, et
    va à /dev/null dans les deux autres cas ; son message reste sur stderr.
    """
    return (
        f"if {sudo} nft list table ip {CACHE_TABLE} >/dev/null 2>&1; then"
        f" {shell_bypass(geste, nft=f'{sudo} nft')};"
        f" elif systemctl is-active --quiet {CACHE_SERVICE}; then"
        f" {sudo} systemctl stop {CACHE_SERVICE}"
        f" && {{ {geste} >/dev/null; code=$?;"
        f" {sudo} systemctl start {CACHE_SERVICE}; [ $code -eq 0 ]; }};"
        f" else {geste} >/dev/null; fi"
    )


def langue_des_messages(args: argparse.Namespace) -> str:
    """La langue des messages : --lang du déploiement, sinon celle de todo.py,
    sinon le français. Rend toujours « fr » ou « en »."""
    langue = (getattr(args, "lang", "") or "").strip().lower()
    if not langue:
        try:
            from script.todo.todo_i18n import get_lang

            langue = get_lang()
        except Exception:
            langue = "fr"
    return "en" if langue.startswith("en") else "fr"


def cache_files(args: argparse.Namespace) -> list[tuple[str, str, str, str]]:
    """L'autorité du cache, posée par cloud-init à l'étape init.

    Rend une liste vide quand aucune autorité n'est demandée, ou quand la
    distribution n'est pas dans la table : mieux vaut une VM qui télécharge
    en direct qu'une VM dont le magasin de confiance a reçu un fichier au
    mauvais endroit, où il ne servirait à rien sans que rien ne le dise.

    Le fichier est écrit à l'étape INIT, donc avant « runcmd » et avant tout
    téléchargement : ce dépôt n'installe aucun paquet par cloud-init et laisse
    « package_update » à faux, si bien que rien ne sort sur le réseau entre le
    démarrage et la commande de confiance.
    """
    if not args.cache_ca:
        return []
    # Les deux ensemble n'ont pas de sens : une VM exceptée ne rencontre
    # jamais le cache, et lui faire approuver cette autorité poserait dans son
    # magasin une signature dont rien ne se sert. L'exception l'emporte, étant
    # la demande la plus précise.
    if getattr(args, "cache_bypass", False):
        return []
    famille = cache_family(args.distro)
    if famille != "nix" and famille not in CACHE_TRUST:
        return []
    try:
        with open(args.cache_ca, encoding="utf-8") as fh:
            pem = fh.read()
    except OSError:
        # Une autorité illisible ne doit pas faire échouer un déploiement :
        # sans elle, la VM télécharge en direct, ce qui marche.
        return []
    if "BEGIN CERTIFICATE" not in pem:
        return []
    anchors = NIX_CA_DIR if famille == "nix" else CACHE_TRUST[famille][0]
    return [(f"{anchors}/{CACHE_CERT_NAME}", "0644", pem, "")]


def cache_commands(args: argparse.Namespace) -> list[str]:
    """Ce qui rend l'autorité effective, et ce que pip et npm exigent en plus.

    Des commandes SHELL, dans cet ordre : relire le magasin de confiance, puis
    écrire les variables dans /etc/environment — que PAM lit pour TOUTE
    session ssh, interactive ou non, ce qui est la seule façon d'atteindre le
    bootstrap d'installation lancé par commande distante.

    Du shell et non du YAML : cloud-init n'est pas la seule voie de livraison.
    Une VM née sur un hôte Proxmox reçoit les mêmes gestes par ssh, « qm set »
    ne sachant écrire aucun fichier. Une source unique, deux emballages.

    Chaque commande est tolérante à son propre échec : une autorité déjà
    approuvée, ou une variable déjà écrite, n'est pas une raison d'arrêter.
    """
    if not cache_files(args):
        return []
    famille = cache_family(args.distro)
    # NixOS ne relit pas un magasin : il n'en a pas de la forme attendue. Ses
    # gestes bâtissent un faisceau, le donnent au démon qui télécharge, et
    # font traverser sudo aux variables qui le désignent. Pas /etc/environment
    # en revanche : son pam_env porte « readenv=0 » et son fichier de
    # configuration est un lien vers le store.
    if famille == "nix":
        return nix_trust_commands()
    _, commande, faisceau = CACHE_TRUST[famille]
    commandes = [f"{commande} || true"]
    # Le faisceau de la famille d'abord, les autres connus ensuite : aucun
    # trouvé, aucune variable écrite, et pip garde alors son propre jeu de
    # certificats plutôt que de refuser tout téléchargement.
    candidats = " ".join(dict.fromkeys((faisceau,) + CA_BUNDLE_CANDIDATS))
    for var in CACHE_ENV_VARS:
        commandes.append(
            f'sh -c \'for f in {candidats}; do [ -r "$f" ] || continue;'
            f" grep -q ^{var}= /etc/environment"
            f" || echo {var}=$f >> /etc/environment; break; done'"
        )
    gardees = list(CACHE_ENV_VARS)
    if getattr(args, "offline", False):
        for var, valeur in OFFLINE_ENV_VARS:
            commandes.append(
                f"sh -c 'grep -q ^{var}= /etc/environment"
                f" || echo {var}={valeur} >> /etc/environment'"
            )
            gardees.append(var)
    commandes.append(commande_sudoers(gardees))
    return commandes


CACHE_SUDOERS = "/etc/sudoers.d/erplibre-cache"


# Où le late_command de debian-installer dépose, puis efface, les gestes de
# cache_commands : un script, et non une suite d'« in-target sh -c '…' »,
# parce que ces gestes portent eux-mêmes des guillemets simples et que le
# late_command tient sur UNE ligne de preseed.
CACHE_INSTALLER_SCRIPT = "/tmp/erplibre-cache-trust.sh"


def installer_cache_files(
    args: argparse.Namespace,
) -> list[tuple[str, str, str, str]]:
    """L'autorité du cache et le script qui l'approuve, pour debian-installer.

    Le pendant de ce que cloud-init écrit et exécute ailleurs : sans eux, une
    VM installée par d-i est interceptée par le cache sans connaître son
    autorité, et chaque téléchargement HTTPS — le clone d'ERPLibre le
    premier — échoue sur « certificate signer not trusted ». Liste vide
    quand cache_files n'a rien à poser."""
    files = cache_files(args)
    if not files:
        return []
    script = "#!/bin/sh\n" + "\n".join(cache_commands(args)) + "\n"
    return files + [(CACHE_INSTALLER_SCRIPT, "0700", script, "")]


def commande_sudoers(variables, fichier: str = CACHE_SUDOERS) -> str:
    """La commande qui fait traverser « sudo » aux variables du cache.

    sudo remet l'environnement à zéro. Seul un module PAM qui relit
    /etc/environment pour sudo y ramène les variables, et toutes les
    distributions ne le configurent pas : sans lui, « sudo npm install -g »
    rejette l'autorité du cache sur « self-signed certificate in certificate
    chain », quand le même npm sans sudo l'accepte. « env_keep » les garde
    partout, pourvu que la session appelante les porte — ce que
    cache_env_reload lui assure.

    Le fichier est écrit sous un nom à point, que sudo ignore, vérifié par
    « visudo -c », puis renommé : un fichier invalide dans sudoers.d rendrait
    sudo inutilisable sur toute la machine. Un échec — visudo absent, pas de
    répertoire sudoers.d — retire le temporaire et ne fait pas échouer la
    commande. Une variable par ligne, sans guillemets : la commande passe
    telle quelle dans un « runcmd » YAML comme dans un « sh -c » par ssh.

    LE PROFIL DU SYSTÈME EST AJOUTÉ AU PATH. cloud-init ne donne à son
    « runcmd » que le PATH de son propre service, et sur une distribution
    déclarative celui-ci est une liste de chemins du store qui ne contient
    pas sudo : visudo est alors introuvable, la vérification échoue, et le
    garde-fou efface le fichier au lieu de le poser — sans rien dire, puisque
    c'est précisément sa dégradation prévue. Le répertoire n'existe pas sur
    les quatre familles impératives, où l'ajout ne change rien.
    """
    dossier, nom = fichier.rsplit("/", 1)
    tmp = f"{dossier}/.{nom}"
    return (
        f"sh -c 'PATH=$PATH:/run/current-system/sw/bin;"
        f" for v in {' '.join(variables)};"
        f" do echo Defaults env_keep += $v; done > {tmp}"
        f" && chmod 0440 {tmp} && visudo -cf {tmp} && mv {tmp} {fichier}"
        f' || (rm -f {tmp}; echo "   ⚠ {t_sudoers_manque()}")\''
    )


def t_sudoers_manque() -> str:
    """Ce que dit un sudoers non posé.

    L'échec est VOLONTAIREMENT sans conséquence sur le déploiement — un
    sudoers.d absent ne vaut pas de tout arrêter. Mais muet, il se paie plus
    tard et ailleurs, sur un « self-signed certificate » que rien ne relie à
    ce geste. La ligne nomme le seul effet qui compte, et ce qu'il faut
    regarder.

    TROIS CARACTÈRES INTERDITS, et chacun casse ailleurs. L'apostrophe ferme
    la quote simple qui enveloppe toute la commande, et le shell distant
    meurt sur « unexpected EOF ». « : » suivi d'une espace, une accolade ou un
    crochet font lire au YAML de « runcmd » autre chose qu'un scalaire
    simple. Le message ne les porte donc pas, et un test le vérifie.
    """
    return "sudoers non posé — visudo introuvable, sudo perdra le faisceau du cache"


def cache_runcmd(args: argparse.Namespace) -> list[str]:
    """Les mêmes gestes, emballés en éléments de « runcmd » pour cloud-init."""
    return [f"  - {c}" for c in cache_commands(args)]


def cache_env_reload(fichier: str = "/etc/environment") -> str:
    """Relit les variables du cache dans la session shell EN COURS.

    PAM lit /etc/environment à l'ouverture d'une session, jamais après. Une
    commande distante qui attend cloud-init s'ouvre AVANT que runcmd n'y écrive
    les variables : sa session ne les reçoit pas, alors que chaque « sudo », qui
    rouvre une session PAM, les voit. Un « npm install » lancé sans sudo rejette
    alors l'autorité du cache — « self-signed certificate in certificate chain »
    — là où « sudo npm install -g » réussit une ligne plus haut.

    Seules les variables du cache sont exportées : relire le fichier entier
    remplacerait aussi le PATH de la session. Rend une instruction shell sans
    séparateur final, sans effet quand le fichier est absent ou ne les porte
    pas, et qui ne fait pas échouer une commande sous « set -e ».
    """
    motif = "|".join(CACHE_ENV_VARS + tuple(v for v, _ in OFFLINE_ENV_VARS))
    return (
        f'if [ -r {fichier} ]; then eval "$(grep -E "^({motif})=" {fichier}'
        ' | sed "s/^/export /")"; fi'
    )


def attente_cloud_final(bornes: int = 150) -> str:
    """Attend que l'ÉTAPE FINALE de cloud-init ait fini d'écrire.

    « cloud-init status --wait » rend la main dès que cloud-init se déclare en
    ERREUR, et un module accessoire suffit à l'y mettre — une locale que
    l'invité ne connaît pas, par exemple. Son étape finale, elle, continue :
    c'est elle qui pose l'autorité du cache, les variables de /etc/environment
    et le fichier sudoers. Une session ouverte dans cette seconde-là vit sans
    ces variables pour toute sa durée — PAM ne relit plus le fichier — et
    « sudo » n'a alors rien à conserver, si bien qu'un npm lancé par sudo
    rejette l'autorité du cache sur « self-signed certificate in certificate
    chain ».

    L'unité tranche, mais PAS par « is-active » : cloud-final est un service
    « oneshot » qui reste ACTIF une fois terminé — is-active y est vrai pour
    toujours, et attendre là-dessus coûte la borne entière à chaque VM, sans
    rien détecter. Seul « activating » dit que l'étape écrit encore.

    Bornée à `bornes` tours de deux secondes. Sans effet là où l'unité n'existe
    pas : « show » y rend un état vide ou « inactive », jamais « activating » —
    une image sans cloud-init, ou une VM déjà installée, n'attendent rien.
    """
    return (
        'n=0; while [ "$(systemctl show -p ActiveState --value'
        ' cloud-final.service 2>/dev/null)" = activating ]; do n=$((n+1));'
        f" [ $n -ge {bornes} ] && break; sleep 2; done"
    )


def guide_files(args: argparse.Namespace) -> list[tuple[str, str, str, str]]:
    """Fichiers d'accueil de la VM : le guide de connexion, l'identité git.

    Le guide va dans /etc/motd sur un serveur ; sur une VM à bureau, dans
    /etc/erplibre-login-guide que profile.d n'affiche qu'en SSH interactif.
    Une seule source pour les deux voies de déploiement — cloud-init l'écrit
    par write_files, l'installateur Debian par son late_command.
    """
    home = invoking_home()
    editor = "" if args.no_git_identity else vm_editor(home)[1]
    guide = build_motd(
        args.distro,
        args.version,
        args.arch,
        args.lang,
        args.erplibre_dir,
        args.erplibre_make,
        editor,
        bool(args.desktop),
        # « getattr » et non « args.vm_tools » : la voie Proxmox
        # bâtit ses arguments à la main, et un champ qui lui manque
        # ferait avaler le guide par son « except Exception ».
        tuple(c.strip() for c in getattr(args, "vm_tools", "").split(",") if c.strip()),
    )
    if args.desktop and args.distro != "nixos":
        # Voir « Guide de connexion » : /etc/motd retarderait GDM.
        files = [
            (LOGIN_GUIDE_PATH, "0644", guide, ""),
            (LOGIN_GUIDE_SNIPPET_PATH, "0644", LOGIN_GUIDE_SNIPPET, ""),
        ]
    else:
        files = [("/etc/motd", "0644", guide, "")]
    if args.no_git_identity:
        return files
    # Ce que le formulaire a saisi PRIME sur l'identité de l'hôte, champ par
    # champ : remplir le seul courriel ne doit pas effacer le nom. Vide, on
    # retombe sur l'hôte, qui reste le comportement par défaut.
    gitconfig = build_gitconfig(
        getattr(args, "git_name", "") or _git_global("user.name", home),
        getattr(args, "git_email", "") or _git_global("user.email", home),
        editor,
    )
    if gitconfig:
        files.append((f"/home/{args.user}/.gitconfig", "0644", gitconfig, args.user))
    return files


def build_cloud_config(
    args: argparse.Namespace, pw_hash: str | None, ssh_keys: list[str]
) -> str:
    """Construit le contenu #cloud-config (user-data)."""
    lines: list[str] = ["#cloud-config", f"hostname: {args.hostname}"]

    # « off » est le seul refus explicite ; « auto » laisse l'hôte décider
    # s'il accélère, mais l'invité porte un virtio-gpu dans les deux cas et
    # l'appartenance aux groupes ne coûte rien quand elle ne sert pas.
    gpu = (getattr(args, "gpu", "auto") or "auto").lower() != "off"
    if gpu:
        lines += gpu_group_block()

    user_block = [
        "users:",
        f"  - name: {args.user}",
        "    sudo: ALL=(ALL) NOPASSWD:ALL",
        # Le groupe d'administration N'A PAS le même nom partout, et un nom
        # inconnu fait échouer « useradd -G » : l'utilisateur n'est alors jamais
        # créé, donc ni mot de passe ni clé SSH — la VM démarre et reste
        # inaccessible. C'était déjà la cause du « Debian ne marche pas »
        # (« admin » n'existe pas sur Debian) ; la famille RHEL et Arch ont le
        # même écart, elles n'ont pas de groupe « sudo » mais « wheel ».
        # Le privilège lui-même vient de la ligne « sudo: » ci-dessus, pas du
        # groupe : celui-ci n'est qu'une commodité.
        f"    groups: {user_groups(args.distro, gpu)}",
        f"    shell: {user_shell(args.distro)}",
        "    lock_passwd: false" if pw_hash else "    lock_passwd: true",
    ]
    if pw_hash:
        user_block.append(f'    passwd: "{pw_hash}"')
    if ssh_keys:
        user_block.append("    ssh_authorized_keys:")
        user_block += [f"      - {k}" for k in ssh_keys]
    lines += user_block

    lines.append(f"ssh_pwauth: {'true' if pw_hash else 'false'}")
    lines.append(f"locale: {args.locale}")
    # Canonicalisé ICI, au plus près de l'écriture : un fuseau passé
    # explicitement en ligne de commande mérite la même traduction que celui
    # de l'hôte.
    lines.append(f"timezone: {canonical_timezone(args.timezone)}")
    if getattr(args, "distro", "ubuntu") == "ubuntu":
        lines += apt_mirror_lines(
            getattr(args, "arch", "amd64"),
            getattr(args, "apt_mirror", None),
            fixe=bool(getattr(args, "cache_ca", None)),
        )
    distro = getattr(args, "distro", "ubuntu")
    lines += locale_bootcmd_lines(args.locale)
    lines += keyboard_lines(distro, args.keyboard_layout, args.keyboard_variant)
    # Guide de connexion et identité git : posés par cloud-init, donc présents
    # dès le PREMIER boot. C'est le point : ils sont là avant l'installation
    # d'ERPLibre, et encore là si elle échoue — le moment où l'on se connecte
    # justement à la main.
    # Quatre sources pour un seul bloc « write_files » : le guide de
    # connexion, le clavier là où cloud-init ne sait pas le poser, les
    # fichiers du cache et le script du bail gardé. write_files_lines
    # reçoit UNE liste et n'émet qu'une clé : les concaténer ne peut pas
    # produire le doublon qui ferait perdre le premier bloc en silence.
    lines += write_files_lines(
        guide_files(args)
        + keyboard_files(distro, args.keyboard_layout, args.keyboard_variant)
        + cache_files(args)
        + keep_lease_files(args)
    )
    # apt update/upgrade désactivés par défaut : sur un réseau lent/instable
    # ils font pendre cloud-init au 1er boot (et retardent la dispo SSH). SSH
    # est déjà présent dans les images cloud ; on l'active via runcmd sans apt.
    # --apt-update réactive apt update (+ upgrade, sauf --no-upgrade).
    do_update = args.apt_update
    do_upgrade = args.apt_update and not args.no_upgrade
    lines.append(f"package_update: {'true' if do_update else 'false'}")
    lines.append(f"package_upgrade: {'true' if do_upgrade else 'false'}")

    # On n'installe AUCUN paquet via cloud-init : cela exige le réseau au 1er
    # boot et peut bloquer longtemps (dnf/apt/pacman lents sur réseau lent) —
    # cloud-init reste alors « running » et tout ce qui suit attend. sshd est
    # DÉJÀ présent dans toutes les images cloud (Ubuntu/Debian/Fedora/Arch) ;
    # on l'active seulement (runcmd). Les outils nécessaires (curl/git/make…)
    # sont installés — avec dépôts optimisés — par le bootstrap d'installation.
    packages = list(dict.fromkeys(args.package))  # seulement --package
    if packages:
        lines.append("packages:")
        lines += [f"  - {p}" for p in packages]
    # Active et démarre SSH quel que soit le nom du service (ssh sur
    # Debian/Ubuntu, sshd sur Fedora/Arch) — sans quoi la VM peut booter
    # sans SSH accessible.
    if getattr(args, "offline", False):
        lines += OFFLINE_BOOTCMD
    lines += ["runcmd:"]
    # En TÊTE : ce qui suit peut télécharger, et sans magasin de confiance à
    # jour un invité rejette le certificat que le cache présente.
    lines += cache_runcmd(args)
    lines += keep_lease_runcmd(args)
    lines += [
        "  - systemctl enable --now ssh 2>/dev/null"
        " || systemctl enable --now sshd 2>/dev/null || true",
        # Getty sur la console qui EXISTE VRAIMENT.
        #
        # Sur s390x, l'image attend /dev/ttysclp0 (généré depuis la ligne de
        # commande noyau) alors que le périphérique réellement présent porte un
        # autre nom : « Timed out waiting for device dev-ttysclp0.device », puis
        # « Dependency failed for serial-getty@ttysclp0 ». La console affiche
        # donc tout le démarrage mais n'offre AUCUNE invite de connexion — elle
        # est en lecture seule par accident, et c'est justement le seul recours
        # quand SSH ne répond pas. On active le getty sur le premier
        # périphérique console présent. Ailleurs (x86/arm64) ttyS0 existe et son
        # getty tourne déjà : « enable --now » n'y change rien.
        "  - for d in ttysclp0 sclp_line0 hvc0 ttyS0; do"
        " test -c /dev/$d && systemctl enable --now serial-getty@$d.service"
        " 2>/dev/null && break; done || true",
        # Même défaut d'image, autre victime : une ligne de commande noyau qui
        # désigne une console absente (« console=ttyS0 » sur s390x, sans port
        # série ISA) fait échouer systemd-firstboot au premier démarrage, sur
        # « Failed to set up standard input ». Le système reste alors
        # « degraded » et chaque connexion affiche « Failed Units ». Ce service
        # ne sert à rien ici — cloud-init pose déjà locale, clavier et fuseau —
        # et ne tourne qu'au premier démarrage : on efface son échec. Sans
        # échec à effacer, la commande ne fait rien.
        "  - systemctl reset-failed systemd-firstboot.service 2>/dev/null || true",
        # qemu-guest-agent : installé APRÈS sshd, et surtout HORS de cloud-init.
        #
        # Son installation tire plusieurs paquets de virtualisation, et sur une
        # architecture émulée elle tient cloud-final une dizaine de minutes. Or
        # le suivi d'installation attend « cloud-init status: done » : autant
        # d'attente pour un paquet accessoire, avant même de commencer le
        # travail utile.
        #
        # systemd-run --no-block rend la main tout de suite : cloud-init termine
        # en quelques secondes et l'agent apparaît quand il apparaît. On saute
        # aussi l'installation quand qemu-ga est déjà là, ce qui est le cas de
        # beaucoup d'images. Repli en ligne si systemd-run manque.
        #
        # Chaque branche de gestionnaire est entre accolades. Sans elles, « && »
        # et « || » se lisent à égalité de gauche à droite : une pose apt
        # réussie enchaîne sur « dnf install », puis sur le « command -v »
        # d'un gestionnaire absent, qui rend 127 sous dash — et le service
        # finit en échec après avoir posé l'agent. Le nom du service est celui
        # qu'attend _qemu_cloud_init_wait, côté hôte.
        #
        # L'agent est DÉMARRÉ une fois posé. Son service est statique : udev le
        # lance quand le port virtio org.qemu.guest_agent.0 apparaît, et ce
        # port existait avant le paquet. Les « systemctl enable/restart » qui
        # suivent passent, eux, avant la fin de l'installation : sans ce
        # démarrage, l'agent n'existe qu'au redémarrage suivant.
        "  - command -v qemu-ga >/dev/null 2>&1 ||"
        " systemd-run --no-block --unit=erplibre-qga --collect"
        " /bin/sh -c '{ { command -v apt-get >/dev/null && { apt-get update -qq"
        " || true; apt-get install -y qemu-guest-agent; }; }"
        " || { command -v dnf >/dev/null && dnf install -y qemu-guest-agent; }"
        " || { command -v pacman >/dev/null && pacman -Sy --noconfirm"
        " qemu-guest-agent; }; } && { systemctl start qemu-guest-agent"
        " 2>/dev/null || systemctl start qemu-ga 2>/dev/null || true; }'"
        " 2>/dev/null"
        " || (command -v apt-get >/dev/null && (timeout 120 apt-get update -qq"
        " || true; timeout 300 apt-get install -y qemu-guest-agent)) ||"
        " (command -v dnf >/dev/null && timeout 300 dnf install -y"
        " qemu-guest-agent) || (command -v pacman >/dev/null && timeout 300"
        " pacman -Sy --noconfirm qemu-guest-agent) || true",
        # Autorise guest-exec (bloqué par défaut sur certaines distros).
        # On VIDE la liste de blocage (block-rpcs/blacklist) plutôt que
        # d'utiliser allow-rpcs (liste BLANCHE : casserait les autres RPC).
        # Les deux clés couvrent les versions anciennes (blacklist) et
        # récentes (block-rpcs) de qemu-ga.
        "  - mkdir -p /etc/qemu && printf '[general]\\nblock-rpcs=\\n"
        "blacklist=\\n' > /etc/qemu/qemu-ga.conf || true",
        # Fedora/RHEL bloquent guest-exec via /etc/sysconfig/qemu-ga.
        # « test -f » et NON « [ -f … ] » : en YAML, «  - [ » démarre une
        # séquence en flux -> user-data invalide -> cloud-init rejeté (aucun
        # utilisateur créé, VM figée, login console impossible).
        "  - test -f /etc/sysconfig/qemu-ga && sed -i"
        " 's/^BLACKLIST_RPC=.*/BLACKLIST_RPC=/'"
        " /etc/sysconfig/qemu-ga || true",
        "  - systemctl enable qemu-guest-agent 2>/dev/null"
        " || systemctl enable qemu-ga 2>/dev/null || true",
        # restart (et non enable --now) : recharge la config si l'agent était
        # déjà démarré par l'image cloud.
        "  - systemctl restart qemu-guest-agent 2>/dev/null"
        " || systemctl restart qemu-ga 2>/dev/null || true",
    ]
    return "\n".join(lines) + "\n"


# network-config (cloud-init v2) : DHCP sur toute interface « e* ». Les images
# cloud Debian ne configurent pas toujours le réseau sans ça (le NIC
# reste down -> pas d'IP), contrairement à Ubuntu. Inoffensif pour Ubuntu.
# La clé n'est pas partout un nom d'interface. Les renderers netplan et ENI
# (Ubuntu, Debian) la tiennent pour une étiquette et désignent l'interface par
# le « match » ; le renderer networkd (Arch, NixOS) IGNORE le « match » et
# écrit la clé telle quelle en « Name= ». L'image Arch nomme son NIC eth0, ce
# que la clé couvre ; une image qui le nomme enp0s2 reçoit un « Name=eth0 »
# qui ne correspond à rien, systemd-networkd-wait-online attend alors sans
# fin, et TOUT ce qui suit network-online.target reste en file — sshd-keygen,
# cloud-init.service, cloud-config.service, sshd lui-même. La VM démarre,
# applique la clé SSH, et n'est jamais joignable.
#
# Un glob en clé réglerait networkd et CASSERAIT netplan, qui refuse net :
# « Definition ID 'e*' must not use globbing », cloud-init.service en échec,
# aucun compte créé. Aucune valeur ne contente les deux renderers, d'où
# network_config_for().
NETWORK_CONFIG = (
    "version: 2\n"
    "ethernets:\n"
    "  eth0:\n"
    "    match:\n"
    '      name: "e*"\n'
    "    dhcp4: true\n"
    "    dhcp6: false\n"
)


# Les distributions dont cloud-init doit produire le réseau lui-même.
SANS_DOCUMENT_RESEAU = ("nixos", "almalinux", "rocky")


def network_config_for(distro: str) -> str | None:
    """Le network-config à mettre dans le seed, ou None pour n'en pas mettre.

    None n'est pas « pas de réseau » : privée de configuration réseau par sa
    source de données, cloud-init produit son repli — DHCP sur la première
    interface trouvée, désignée par son VRAI nom. C'est ce qu'il faut là où
    le renderer prend la clé pour un nom d'interface et où ce nom n'est pas
    connu d'avance.

    NixOS est dans ce cas : son image nomme le NIC selon la machine émulée
    (enp0s2 en q35, ens3 en i440fx). Arch a le même renderer mais nomme le
    sien eth0, ce que la clé du document couvre : il garde donc le document,
    et son réseau ne change pas.

    AlmaLinux et Rocky aussi : le renderer NetworkManager ignore le « match »
    comme networkd et écrit la clé en « interface-name=eth0 ». Sur un NIC
    nommé enp1s0, ce profil ne s'applique jamais ; seul le DHCP automatique
    de NetworkManager donne une IP, et NetworkManager-config-server, que tire
    le groupe « Server with GUI », le coupe (« no-auto-default=* ») : la VM
    perd le réseau au redémarrage qui suit le bureau.
    """
    return None if distro in SANS_DOCUMENT_RESEAU else NETWORK_CONFIG


def build_seed(
    cloud_cfg: str,
    hostname: str,
    seed_dest: Path,
    runner: Runner,
    network_config: str | None = NETWORK_CONFIG,
    depot: Depot | None = None,
) -> None:
    """Génère le seed.iso (cidata) et le copie vers seed_dest.

    L'ISO se construit dans un répertoire temporaire de l'utilisateur, puis
    `depot` le publie — par vol-upload quand seed_dest est dans un pool
    libvirt. Un seed existant est remplacé.

    `network_config` à None n'écrit PAS de document réseau dans le seed, et
    c'est un réglage à part entière : cloud-init produit alors son repli,
    DHCP sur la première interface trouvée. Voir network_config_for().
    """
    meta_data = f"instance-id: {hostname}\nlocal-hostname: {hostname}\n"

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        ud = tmp_path / "user-data"
        md = tmp_path / "meta-data"
        nc = tmp_path / "network-config"
        local_iso = tmp_path / "seed.iso"

        if runner.dry_run:
            print("  [dry-run] user-data qui serait généré :")
            print(textwrap.indent(cloud_cfg, "      "))
            print("  [dry-run] network-config :")
            print(
                textwrap.indent(network_config, "      ")
                if network_config
                else "      (aucun : repli DHCP de cloud-init)"
            )
        else:
            ud.write_text(cloud_cfg)
            md.write_text(meta_data)
            if network_config:
                nc.write_text(network_config)

        if runner.dry_run or shutil.which("cloud-localds"):
            reseau = ["--network-config", str(nc)] if network_config else []
            runner.run(
                [
                    "cloud-localds",
                    *reseau,
                    str(local_iso),
                    str(ud),
                    str(md),
                ]
            )
        else:
            need_tool("genisoimage")
            runner.run(
                [
                    "genisoimage",
                    "-output",
                    str(local_iso),
                    "-volid",
                    "cidata",
                    "-joliet",
                    "-rock",
                    str(ud),
                    str(md),
                    str(nc),
                ]
            )

        (depot or Depot(seed_dest.parent, runner)).publish(local_iso, seed_dest)


def prepare_disk(
    image: Path,
    disk: Path,
    size: str,
    runner: Runner,
    force: bool,
    depot: Depot | None = None,
) -> None:
    """Copie l'image cloud en un qcow2 de travail, puis le redimensionne.

    Une COPIE complète et non un overlay : l'image du cache est remplacée
    quand « latest » avance, et une VM adossée à elle perdrait son disque de
    fond.

    Voie volume : l'image est elle-même un volume (pool du cache) et libvirt
    copie de pool à pool (vol-create-from), puis agrandit (vol-resize) — la
    capacité écrite dans l'XML n'est pas appliquée par vol-create-from. Une
    image hors pool est convertie et agrandie dans un répertoire de
    l'utilisateur, puis téléversée. Ailleurs, qemu-img écrit lui-même, sous
    sudo seulement en voie root.
    """
    depot = depot or Depot(disk.parent, runner)
    if disk.exists():
        if not force:
            sys.exit(f"Le disque {disk} existe déjà. Utilisez --force pour l'écraser.")
        depot.delete(disk)
    if depot.mode == "volume":
        source = pool_for_dir(image.parent, runner.probe_sudo)
        if source:
            refresh_pool(runner, source)
            with fichier_xml_temporaire(
                volume_xml(disk.name, size, "qcow2"), prefixe="erplibre-vol-"
            ) as xml:
                depot.virsh(
                    "vol-create-from",
                    depot.pool,
                    xml,
                    "--inputpool",
                    source,
                    image.name,
                )
            depot.virsh("vol-resize", "--pool", depot.pool, disk.name, size)
            return
        tmp = depot.staging(disk)
        if not runner.dry_run:
            tmp.parent.mkdir(parents=True, exist_ok=True)
        try:
            runner.run(
                ["qemu-img", "convert", "-f", "qcow2", "-O", "qcow2"]
                + [str(image), str(tmp)]
            )
            runner.run(["qemu-img", "resize", str(tmp), size])
            depot.publish(tmp, disk)
        finally:
            if not runner.dry_run:
                tmp.unlink(missing_ok=True)
        return
    root = depot.mode == "root"
    runner.run(
        [
            "qemu-img",
            "convert",
            "-f",
            "qcow2",
            "-O",
            "qcow2",
            str(image),
            str(disk),
        ],
        privileged=root,
    )
    runner.run(["qemu-img", "resize", str(disk), size], privileged=root)


def _ip_taken(ip: str) -> bool:
    """Adresse déjà occupée, même par une machine qui ne parle pas SSH.

    Un simple essai sur le port 22 ne suffit pas : il laisse passer toute
    machine éteinte au moment du choix, ou dont sshd est filtré. Vécu — une
    adresse attribuée à une VM Debian neuve appartenait déjà à une machine du
    parc, et l'installation ERPLibre s'est déroulée SUR CETTE DERNIÈRE. Le
    journal ne le disait qu'à demi-mot : « git is already the newest
    version », impossible sur un système que d-i vient de poser.

    On interroge donc trois choses : le voisinage ARP de l'hôte, qui connaît
    ce qui a parlé récemment ; ICMP, qui répond même sans service ; puis SSH.
    """
    try:
        neigh = subprocess.run(
            ["ip", "neigh", "show", ip],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
        # « FAILED » signifie justement que personne n'a répondu.
        if ip in neigh and "FAILED" not in neigh:
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        if (
            subprocess.run(
                ["ping", "-c", "1", "-W", "1", ip],
                capture_output=True,
                timeout=5,
            ).returncode
            == 0
        ):
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    return _ip_reachable(ip, port=22, timeout=1.5)


def static_net_plan(
    net: str | None, use_sudo: bool, name: str
) -> dict[str, str] | None:
    """Adresse fixe libre pour une VM installée par debian-installer.

    L'initrd s390x ne contient QUE « netcfg-static » : le journal de d-i
    montre « Menu item 'netcfg-static' selected », jamais netcfg-dhcp, puis
    « Taking down interface enc1 ». Aucun DHCP n'est tenté — c'est la
    convention IBM Z, où la configuration réseau se donne au parmfile. Il
    faut donc fournir une adresse, et elle doit être libre.

    On la prend en HAUT de la plage : dnsmasq attribue depuis le bas, donc
    les collisions avec un bail futur sont les plus improbables là.
    """
    if not net:
        return None
    cmd = (sudo_argv() if use_sudo else []) + [
        "virsh",
        "-c",
        LIBVIRT_URI,
        "net-dumpxml",
        net,
    ]
    try:
        xml = subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"<ip address='([\d.]+)' netmask='([\d.]+)'", xml)
    if not m:
        return None
    gateway, netmask = m.group(1), m.group(2)
    base = gateway.rsplit(".", 1)[0]
    taken = {gateway}
    lease_cmd = (sudo_argv() if use_sudo else []) + [
        "virsh",
        "-c",
        LIBVIRT_URI,
        "net-dhcp-leases",
        net,
    ]
    try:
        out = subprocess.run(
            lease_cmd, capture_output=True, text=True, timeout=20
        ).stdout
        taken |= set(re.findall(r"(\d+\.\d+\.\d+\.\d+)/\d+", out))
    except (OSError, subprocess.SubprocessError):
        pass
    # Départ DÉTERMINISTE, tiré du nom de la VM. Un simple « première libre
    # en partant du haut » donne la MÊME adresse à deux VM déployées en
    # parallèle : aucune des deux n'est encore montée quand l'autre cherche,
    # donc aucune ne voit l'autre. Vécu — debian-12 et debian-13 ont tous
    # deux pris .250 et se sont disputé l'adresse, une seule survivant.
    # Le nom, lui, diffère toujours, et le tirage reste stable d'un
    # redéploiement à l'autre.
    start = zlib.crc32(name.encode()) % 50
    for offset in range(50):
        last = 200 + (start + offset) % 50
        ip = f"{base}.{last}"
        if ip in taken or _ip_taken(ip):
            continue
        return {
            "ip": ip,
            "netmask": netmask,
            "gateway": gateway,
            "dns": gateway,
        }
    return None


def build_preseed(
    args: argparse.Namespace,
    pw_hash: str | None,
    ssh_keys: list[str],
    static: dict[str, str] | None = None,
) -> str:
    """Preseed debian-installer équivalent au cloud-config des autres distros.

    Il doit couvrir EXACTEMENT ce que cloud-init fait ailleurs : nom d'hôte,
    utilisateur, clés SSH, sudo sans mot de passe, fuseau, paquets de base.
    Tout ce qui manque ici devient une question posée à l'écran, et
    l'installation s'arrête sur une console que personne ne regarde.

    « priority=critical » suffit à ne pas poser les questions restantes ; il
    ne dispense PAS de répondre à celles qui n'ont pas de défaut, d'où le
    partitionnement et le miroir écrits explicitement.
    """
    user = args.user
    # Sans mot de passe utilisable, d-i s'arrête sur la création du compte :
    # « ! » est un hachage volontairement invalide — la connexion se fera par
    # clé, comme le cloud-config le prévoit lui aussi.
    crypted = pw_hash or "!"
    lines = [
        "d-i debian-installer/locale string en_US.UTF-8",
        "d-i keyboard-configuration/xkb-keymap select us",
        # Question propre à s390x, posée par le udeb « s390-netdevice » et
        # inexistante ailleurs : le matériel Z offre ctc, qeth, iucv ou
        # virtio, et d-i ne devine pas. Elle n'a AUCUNE valeur par défaut,
        # donc « priority=critical » ne la saute pas — l'installation se
        # figeait dessus, sur le premier choix de la liste (ctc), en
        # n'affichant rien d'autre qu'un écran bleu. Mesuré.
        "d-i s390-netdevice/choose_networktype select virtio",
        # « auto » évite la question du choix d'interface : sous virtio-ccw
        # elle s'appelle enc1 et non eth0, et le nom n'est pas devinable.
        f"d-i netcfg/get_hostname string {args.hostname}",
        # Adresse fixe : sans elle, netcfg-static pose la question a l'ecran
        # et l'installation s'arrete la, indefiniment.
        *(
            [
                "d-i netcfg/disable_autoconfig boolean true",
                "d-i netcfg/disable_dhcp boolean true",
                f"d-i netcfg/get_ipaddress string {static['ip']}",
                f"d-i netcfg/get_netmask string {static['netmask']}",
                f"d-i netcfg/get_gateway string {static['gateway']}",
                f"d-i netcfg/get_nameservers string {static['dns']}",
                "d-i netcfg/confirm_static boolean true",
            ]
            if static
            else []
        ),
        "d-i netcfg/get_domain string localdomain",
        "d-i netcfg/hostname string " + args.hostname,
        "d-i mirror/country string manual",
        "d-i mirror/http/hostname string deb.debian.org",
        "d-i mirror/http/directory string /debian",
        "d-i mirror/http/proxy string",
        "d-i passwd/root-login boolean false",
        "d-i passwd/user-fullname string ERPLibre",
        f"d-i passwd/username string {user}",
        f"d-i passwd/user-password-crypted password {crypted}",
        # network-console : sur IBM Z, d-i propose systématiquement de
        # poursuivre par SSH — la console y est historiquement limitée. Il
        # refuse un mot de passe vide et bloque l'installation non assistée.
        # Ce secret ne vit QUE le temps de l'installateur, sur le réseau
        # libvirt, et disparaît avec lui : il ne donne accès à rien ensuite.
        "d-i network-console/password password erplibre",
        "d-i network-console/password-again password erplibre",
        "d-i clock-setup/utc boolean true",
        f"d-i time/zone string {canonical_timezone(args.timezone)}",
        "d-i clock-setup/ntp boolean true",
        # Le disque est nommé : sur s390x virtio-ccw il n'y en a qu'un, mais
        # d-i pose quand même la question quand rien ne le désigne.
        # Ce que partman voit reellement, ecrit sur la console : « No root
        # file system is defined » ne distingue pas « disque absent » de
        # « recette non appliquee », et les deux se corrigent differemment.
        # Toute commande preseedee DOIT rendre 0 : d-i bloque sur « Failed to
        # run preseeded command » sinon, et le diagnostic devient le blocage.
        # Vecu — un « ls /dev/dasd* » sans correspondance suffisait.
        "d-i partman/early_command string cat /proc/partitions > /dev/console"
        " ; ls /lib/partman/automatically_partition/ > /dev/console 2>&1"
        " ; true",
        # partman-auto RECLAME explicitement : il n'est pas tire d'office sur
        # s390x, ou la voie attendue est le partitionnement DASD manuel.
        # Mesure dans l'installateur : « /lib/partman/automatically_partition/
        # No such file or directory », et la liste des udebs recuperes montre
        # partman-base, -utils, -partitioning, -target… mais jamais -auto.
        # Sans lui, aucune recette ne s'applique et partman s'arrete sur
        # « No root file system is defined ».
        "d-i anna/choose_modules string partman-auto",
        "d-i partman-auto/disk string /dev/vda",
        "d-i partman-auto/method string regular",
        "d-i partman-auto/choose_recipe select atomic",
        "d-i partman/default_filesystem string ext4",
        "d-i partman-partitioning/confirm_write_new_label boolean true",
        "d-i partman/choose_partition select finish",
        "d-i partman/confirm boolean true",
        "d-i partman/confirm_nooverwrite boolean true",
        "tasksel tasksel/first multiselect ssh-server",
        "d-i pkgsel/include string openssh-server sudo python3"
        " qemu-guest-agent ca-certificates",
        "d-i pkgsel/upgrade select none",
        "popularity-contest popularity-contest/participate boolean false",
        "d-i finish-install/reboot_in_progress note",
    ]
    # late_command : tout ce que le preseed ne sait pas exprimer. « in-target »
    # exécute DANS le système installé ; les redirections, elles, restent dans
    # l'installateur et doivent donc viser /target.
    post = [
        f"in-target usermod -aG sudo {user}",
        f"echo '{user} ALL=(ALL) NOPASSWD:ALL' > /target/etc/sudoers.d/{user}",
        f"chmod 440 /target/etc/sudoers.d/{user}",
    ]
    # Accès au GPU, comme le cloud-config le donne aux autres distributions :
    # sans ces groupes, toute application GL de l'invité retombe sur le rendu
    # logiciel. « groupadd -f » ne fait rien si le groupe existe et ne rend
    # jamais d'erreur, là où « usermod -aG » sur un nom inconnu échoue.
    if (getattr(args, "gpu", "auto") or "auto").lower() != "off":
        post += [f"in-target groupadd -f {nom}" for nom in GPU_GROUPS]
        post.append(f"in-target usermod -aG {','.join(GPU_GROUPS)} {user}")
    if ssh_keys:
        post.append(f"mkdir -p /target/home/{user}/.ssh")
        for key in ssh_keys:
            post.append(f"echo '{key}' >> /target/home/{user}/.ssh/authorized_keys")
        post += [
            f"in-target chown -R {user}:{user} /home/{user}/.ssh",
            f"chmod 700 /target/home/{user}/.ssh",
            f"chmod 600 /target/home/{user}/.ssh/authorized_keys",
        ]
    # Guide de connexion et identité git : les mêmes fichiers que sur les autres
    # distributions, mais ici il n'y a pas de cloud-init pour les écrire. Ils
    # voyagent DANS l'initrd, à côté du preseed, et le late_command ne fait que
    # les copier.
    #
    # Pourquoi pas leur contenu dans le preseed : la valeur d'une question tient
    # sur UNE ligne, et celle-ci fait déjà 1165 caractères avec une clé RSA-4096.
    # Y ajouter 1,2 Kio de guide — encodé ou en trente echo, la longueur est la
    # même — doublerait une ligne dont aucune limite n'est documentée pour
    # cdebconf. Et une troncature ne coûterait pas le guide : elle couperait le
    # late_command au milieu, donc ni sudoers ni clé SSH, donc une VM
    # inaccessible.
    for path, mode, _content, owner in guide_files(args):
        src = "/" + installer_guide_name(path)
        post.append(f"cp {src} /target{path} || true")
        post.append(f"chmod {mode} /target{path} || true")
        if owner:
            post.append(f"in-target chown {owner}:{owner} {path} || true")
    # L'autorité du cache : le même trajet que le guide, puis les gestes qui
    # la rendent effective, exécutés DANS le système installé.
    cache = installer_cache_files(args)
    for path, mode, _content, _owner in cache:
        src = "/" + installer_guide_name(path)
        post.append(f"mkdir -p /target{os.path.dirname(path)}")
        post.append(f"cp {src} /target{path} || true")
        post.append(f"chmod {mode} /target{path} || true")
    if cache:
        post.append(f"in-target sh {CACHE_INSTALLER_SCRIPT} || true")
        post.append(f"rm -f /target{CACHE_INSTALLER_SCRIPT}")
    # Le code de sortie du late_command est celui de sa DERNIÈRE commande, et
    # d-i s'arrête sur « Failed to run preseeded command » dès qu'il n'est pas
    # nul. Sans ce « true », un chmod qui échoue bloque l'installation sur un
    # écran que personne ne regarde — c'est déjà la garde de
    # partman/early_command, quelques lignes plus haut.
    post.append("true")
    # Diagnostic réseau, écrit sur la console AVANT que netcfg ne décide.
    # netcfg n'essaie aucun DHCP sur s390x et tombe droit sur l'adressage
    # statique ; ses propres traces vont dans le syslog INTERNE de d-i, qu'on
    # ne peut lire qu'en ouvrant un shell à la main. Ces quelques lignes
    # atterrissent, elles, dans le journal de console — donc dans un fichier
    # qu'il suffit de lire après coup. La sonde DHCP est celle de busybox,
    # bornée à trois essais, et ne configure rien de durable.
    early = [
        # LE correctif, pas un diagnostic : on ALLUME la carte.
        #
        # Mesuré dans l'installateur : « enc1: <BROADCAST,MULTICAST> …
        # qdisc noop » — ni UP ni LOWER_UP — alors qu'un udhcpc manuel
        # obtenait un bail en deux secondes. Le réseau n'a jamais été en
        # cause ; netcfg teste l'état du lien AVANT d'essayer, ne le voit
        # pas, saute le DHCP et demande une adresse statique.
        #
        # Sur s390x c'est le udeb s390-netdevice qui active le périphérique.
        # En preseedant sa question pour qu'il ne s'affiche plus, on
        # court-circuite aussi cette activation. On la refait donc ici, avant
        # que netcfg ne décide.
        "ip link set enc1 up > /dev/console 2>&1",
        "echo '=== EL: enc1 activee avant netcfg ===' > /dev/console",
        "ip -o link show enc1 > /dev/console 2>&1",
        # Même garde que partman/early_command : « ip -o link show » rend 1
        # quand l'interface n'existe pas, et le code de sortie du early_command
        # est celui de sa dernière commande. Une ligne de DIAGNOSTIC bloquait
        # donc l'installation qu'elle devait servir à comprendre.
        "true",
    ]
    lines.append("d-i preseed/early_command string " + " ; ".join(early))
    lines.append("d-i preseed/late_command string " + " ; ".join(post))
    return "\n".join(lines) + "\n"


def build_installer_initrd(
    preseed: str,
    initrd_src: Path,
    out: Path,
    runner: Runner,
    guide: list[tuple[str, str, str, str]] | None = None,
    depot: Depot | None = None,
) -> None:
    """Glisse le preseed DANS l'initrd de l'installateur.

    Servir le preseed en HTTP est l'autre voie documentée, mais elle ajoute un
    serveur à faire vivre pendant toute l'installation et une dépendance à
    l'ordre d'obtention de l'adresse. Embarquer le fichier ne dépend de rien :
    d-i lit « /preseed.cfg » à la racine de l'initrd avant même le réseau.

    La méthode est celle de la documentation Debian — décompresser, ajouter le
    fichier au cpio, recompresser — et non une concaténation d'archives, que
    le noyau accepte mais que d-i ne parcourt pas de la même façon.

    `guide` : les fichiers d'accueil de la VM (guide de connexion, identité
    git), rangés à côté du preseed. L'initrd EST le système de fichiers de
    l'installateur : le late_command n'a plus qu'à les copier vers /target,
    sans avoir à transporter leur contenu dans une valeur de preseed.
    """
    if runner.dry_run:
        print(f"[dry-run] preseed -> {out}")
        for path, _mode, _content, _owner in guide or []:
            print(f"[dry-run]   + {installer_guide_name(path)} -> {path}")
        return
    if not shutil.which("cpio"):
        sys.exit(
            "cpio est requis pour embarquer le preseed dans l'initrd.\n"
            "  Debian/Ubuntu : sudo apt-get install cpio"
        )
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        # Le mot de passe utilisateur y est HACHÉ (user-password-crypted).
        # Reste celui de network-console, une valeur fixe et publique dont
        # le composant est désactivé plus bas. Le répertoire temporaire est
        # déjà en 0700 ; le mode explicite vaut pour qui lirait ce code.
        cfg = work / "preseed.cfg"
        cfg.touch(mode=0o600)
        cfg.write_text(preseed, encoding="utf-8")
        members = ["preseed.cfg"]
        for path, _mode, content, _owner in guide or []:
            name = installer_guide_name(path)
            (work / name).write_text(content, encoding="utf-8")
            members.append(name)
        # network-console DÉSACTIVÉ, par le levier que d-i prévoit pour cela.
        #
        # Sur IBM Z, d-i propose de poursuivre par SSH — la console y est
        # historiquement limitée. Ce n'est pas une question à laquelle
        # répondre : le composant démarre sshd puis ATTEND une connexion de
        # l'utilisateur « installer », indéfiniment. Preseeder son mot de
        # passe le fait avancer d'un écran, pas davantage — mesuré.
        #
        # Un composant dont « .isinstallable » sort en erreur est retiré du
        # menu. L'original le fait déjà quand sshd tourne ; on le remplace par
        # un refus inconditionnel. Le fichier ajouté APRÈS l'original prend sa
        # place : le noyau déplie le cpio séquentiellement et le dernier
        # écrit gagne.
        gate = work / "var/lib/dpkg/info"
        gate.mkdir(parents=True, exist_ok=True)
        target = gate / "network-console.isinstallable"
        target.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        target.chmod(0o755)
        plain = work / "initrd"
        with gzip.open(initrd_src, "rb") as src, open(plain, "wb") as dst:
            shutil.copyfileobj(src, dst)
        members.append("var/lib/dpkg/info/network-console.isinstallable")
        subprocess.run(
            ["cpio", "-H", "newc", "-o", "-A", "-F", str(plain)],
            input="\n".join(members) + "\n",
            text=True,
            cwd=work,
            check=True,
            capture_output=True,
        )
        # Recompressé dans le répertoire de travail, puis publié : le cache
        # peut être un pool libvirt où l'utilisateur n'écrit pas.
        pret = work / "initrd.gz"
        with open(plain, "rb") as src, gzip.open(pret, "wb") as dst:
            shutil.copyfileobj(src, dst)
        (depot or Depot(out.parent, runner)).publish(pret, out)
    print(f"  preseed embarqué dans {out} ({out.stat().st_size} octets)")


# Espace libre exigé, avant toute création de disque, sur le système de
# fichiers qui portera le qcow2 de la VM. Un disque hôte plein met en pause,
# sur erreur d'E/S, TOUTES les VM qui y écrivent, pas seulement la nouvelle ;
# une VM ERPLibre installée occupe environ VM_INSTALLED_GIB. --min-free-disk
# l'emporte sur EL_QEMU_MIN_FREE_GIB, qui l'emporte sur le défaut ; 0
# désactive. Un lot de VM créées ensemble exige en plus VM_INSTALLED_GIB par
# autre VM du lot : chacune ne mesure que le libre du moment, et un qcow2
# creux n'occupe sa place qu'une fois l'invité installé.
MIN_FREE_ENV = "EL_QEMU_MIN_FREE_GIB"
MIN_FREE_DEFAULT_GIB = 20.0
VM_INSTALLED_GIB = 15.0
GIB = 1024**3


def min_free_gib(option: float | None) -> float:
    """Le seuil d'espace libre en Gio : l'option, sinon la variable, sinon
    MIN_FREE_DEFAULT_GIB. Une valeur illisible ou négative arrête le
    programme en nommant sa source, plutôt que de retomber sur le défaut."""
    if option is not None:
        source, brut = "--min-free-disk", str(option)
    else:
        brut = os.environ.get(MIN_FREE_ENV, "").strip()
        if not brut:
            return MIN_FREE_DEFAULT_GIB
        source = MIN_FREE_ENV
    try:
        valeur = float(brut.replace(",", "."))
    except ValueError:
        valeur = -1.0
    if valeur < 0 or valeur != valeur:
        sys.exit(
            f"Erreur : {source}={brut!r} n'est pas un nombre de Gio positif"
            " ou nul (0 désactive la vérification d'espace libre)."
        )
    return valeur


def point_de_montage(chemin: str) -> str:
    """Le point de montage du système de fichiers qui contient `chemin`."""
    courant = os.path.realpath(chemin)
    while not os.path.ismount(courant) and courant != os.path.dirname(courant):
        courant = os.path.dirname(courant)
    return courant


def espace_libre(directory: Path, runner: Runner) -> tuple[str, int] | None:
    """(point de montage, octets libres pour un non-root) du système de
    fichiers qui portera `directory`, ou None si rien ne permet de le lire.

    Un répertoire absent se juge sur son premier ancêtre existant, là où
    mkdir l'écrira. os.statvfs ne demande que la traversée du chemin, pas sa
    lecture : il suffit pour un pool libvirt en 0711. Sur un refus, « df »
    passe par le Runner sous sudo, jamais à blanc : un --dry-run ne demande
    pas de mot de passe, et rend alors None. Les octets sont f_bavail, ceux
    que df affiche en « Disponible », hors réserve de root : qemu écrit le
    disque d'une VM sous un compte non root.
    """
    chemin = Path(directory)
    while True:
        try:
            st = os.statvfs(chemin)
            return point_de_montage(str(chemin)), st.f_bavail * st.f_frsize
        except (FileNotFoundError, NotADirectoryError):
            if chemin == chemin.parent:
                return None
            chemin = chemin.parent
        except PermissionError:
            break
        except OSError:
            return None
    if not runner.use_sudo or runner.dry_run:
        return None
    code, sortie = runner.run(
        ["df", "-P", "-B1", str(chemin)],
        privileged=True,
        capture=True,
        echo=False,
    )
    lignes = sortie.strip().splitlines() if code == 0 else []
    champs = lignes[-1].split() if len(lignes) >= 2 else []
    if len(champs) < 6 or not champs[3].isdigit():
        return None
    return " ".join(champs[5:]), int(champs[3])


def octets_recuperes(disk: Path, force: bool) -> int:
    """Ce que libère le remplacement de `disk` sous --force : ses blocs
    réellement alloués (un qcow2 est creux), 0 sans --force ou illisible."""
    if not force:
        return 0
    try:
        return os.stat(disk).st_blocks * 512
    except OSError:
        return 0


def disk_space_refusal(
    directory: Path,
    seuil_gib: float,
    runner: Runner,
    recupere: int = 0,
    autres_vms: int = 0,
) -> str:
    """Pourquoi le système de fichiers de `directory` est trop plein pour y
    créer un disque de VM ; "" s'il a au moins `seuil_gib` Gio libres, si le
    seuil vaut 0, ou si l'espace libre ne se lit pas (un état inconnu ne
    bloque pas, il est signalé). `recupere` : octets que libère le disque
    remplacé, comptés comme libres. `autres_vms` : VM créées dans le même
    lot sur ce système de fichiers, qui ajoutent chacune VM_INSTALLED_GIB
    au seuil."""
    if seuil_gib <= 0:
        return ""
    requis_gib = seuil_gib + max(autres_vms, 0) * VM_INSTALLED_GIB
    mesure = espace_libre(directory, runner)
    if mesure is None:
        print(
            f"  ⚠ Espace libre de {directory} illisible : la vérification"
            f" du seuil ({seuil_gib:g} Gio) est sautée."
        )
        return ""
    montage, libre = mesure
    libre += recupere
    if libre >= requis_gib * GIB:
        return ""
    if autres_vms > 0:
        sujet = f"les disques de {autres_vms + 1} VM"
        exige = (
            f"requis : {requis_gib:g} Gio (seuil {seuil_gib:g} Gio"
            f" + {autres_vms} autres VM × {VM_INSTALLED_GIB:g} Gio)"
        )
    else:
        sujet = "le disque de la VM"
        exige = f"seuil : {seuil_gib:g} Gio"
    return (
        f"Erreur : espace disque insuffisant pour créer {sujet}.\n"
        f"  Système de fichiers : {montage} (répertoire {directory})\n"
        f"  Libre : {libre / GIB:.1f} Gio, {exige}.\n"
        "  Un disque hôte plein met en pause toutes les VM qui y écrivent ;"
        f" une VM ERPLibre installée occupe environ {VM_INSTALLED_GIB:g} Gio.\n"
        "  Libérez de la place, choisissez un autre --disk-dir, ou changez le"
        f" seuil : --min-free-disk GIO ou {MIN_FREE_ENV}=GIO (0 désactive)."
    )


def create_blank_disk(
    disk: Path,
    size: str,
    runner: Runner,
    force: bool,
    depot: Depot | None = None,
) -> None:
    """Disque VIERGE : l'installateur écrit tout, il n'y a rien à convertir.

    Dans un pool libvirt, « vol-create-as » le crée sans root.
    """
    depot = depot or Depot(disk.parent, runner)
    if disk.exists():
        if not force:
            sys.exit(f"Le disque {disk} existe déjà. Utilisez --force pour l'écraser.")
        depot.delete(disk)
    if depot.mode == "volume":
        depot.virsh(
            "vol-create-as",
            depot.pool,
            disk.name,
            size,
            "--format",
            "qcow2",
        )
        return
    runner.run(
        ["qemu-img", "create", "-f", "qcow2", str(disk), size],
        privileged=depot.mode == "root",
    )


# --------------------------------------------------------------------------- #
# Annulation d'un déploiement raté
# --------------------------------------------------------------------------- #
def chemin_present(path: Path, use_sudo: bool) -> bool | None:
    """True/False quand l'existence de `path` est établie, None sinon.

    os.lstat et non Path.exists() : ce dernier rend False sur PermissionError,
    et un fichier rangé dans un répertoire illisible passerait pour absent —
    donc pour créé par ce lancement, donc bon à retirer. lstat et non stat :
    un lien symbolique brisé est une entrée qui existe ; stat le dirait
    absent, et le rm de l'annulation retirerait le lien d'avant en laissant
    sa cible, écrite à travers lui. Sur un refus, avec sudo, « sudo -n test
    -e P -o -L P » tranche de même sans jamais demander de mot de passe ; un
    sudo qui parle (mot de passe requis) ou qui échoue autrement laisse
    l'existence inconnue.
    """
    try:
        os.lstat(path)
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False
    except PermissionError:
        if not use_sudo:
            return None
    try:
        res = subprocess.run(
            ["sudo", "-n", "test", "-e", str(path), "-o", "-L", str(path)],
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode == 0:
        return True
    if res.returncode == 1 and not res.stderr.strip():
        return False
    return None


def domaine_present(name: str, use_sudo: bool) -> bool | None:
    """True si un domaine `name` existe (persistant ou transitoire).

    False seulement quand virsh dit expressément qu'il n'existe pas ; None
    quand on ne peut pas l'établir (libvirt injoignable, sudo qui réclame un
    mot de passe). virsh_out ne convient pas : il rend '' pour « absent »
    comme pour « injoignable », ce qui ne peut pas fonder une suppression.
    « sudo -n » et non « sudo » : la vérification ne bloque jamais sur une
    invite de mot de passe invisible. Quand « sudo -n » ne tranche pas (pas
    de jeton sudo en cache, cas courant d'un lancement sans root), virsh est
    relancé sans sudo : un membre du groupe libvirt lit qemu:///system sans
    privilège. stdin fermé : ni sudo ni l'agent polkit de virsh ne posent de
    question.
    """
    virsh = ["virsh", "-c", LIBVIRT_URI, "domstate", name]
    essais = [["sudo", "-n", *virsh], virsh] if use_sudo else [virsh]
    for cmd in essais:
        try:
            res = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=20,
                env=c_locale_env(),
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if res.returncode == 0:
            return True
        if re.search(
            r"failed to get domain|domain not found",
            (res.stdout or "") + (res.stderr or ""),
            re.IGNORECASE,
        ):
            return False
    return None


class _SortieTolerante:
    """Enveloppe de sys.stdout dont l'écriture n'échoue jamais.

    Après un SIGHUP, le terminal n'existe souvent plus : écrire sur stdout
    lève OSError (EIO, EPIPE). Pendant l'annulation, un message perdu ne
    coûte rien, alors qu'une écriture qui lève empêcherait le rm et
    remplacerait l'exception d'origine. Couvre aussi les « $ cmd » que
    Runner.run affiche avant de lancer.
    """

    def __init__(self, flux) -> None:
        self._flux = flux

    def write(self, texte: str) -> int:
        try:
            return self._flux.write(texte)
        except (OSError, ValueError):
            return len(texte)

    def flush(self) -> None:
        try:
            self._flux.flush()
        except (OSError, ValueError):
            pass

    def __getattr__(self, nom):
        return getattr(self._flux, nom)


@contextlib.contextmanager
def sortie_tolerante():
    """Le temps du bloc, sys.stdout est une _SortieTolerante.

    Pour ce qui s'exécute pendant une annulation ou un retrait : un message
    perdu sur un terminal fermé ne doit ni empêcher le nettoyage, ni
    remplacer l'exception en route. Rend sys.stdout tel qu'il était.
    """
    stdout = sys.stdout
    if stdout is not None and not isinstance(stdout, _SortieTolerante):
        sys.stdout = _SortieTolerante(stdout)
    try:
        yield
    finally:
        sys.stdout = stdout


def ignorer_signaux(anciens: dict) -> None:
    """Passe à SIG_IGN les signaux de `anciens` (clé = numéro)."""
    for num in anciens:
        try:
            signal.signal(num, signal.SIG_IGN)
        except (ValueError, OSError):
            pass


def rendre_signaux(anciens: dict) -> None:
    """Remet les gestionnaires de `anciens` ; None redevient SIG_DFL."""
    for num, ancien in anciens.items():
        try:
            signal.signal(num, signal.SIG_DFL if ancien is None else ancien)
        except (ValueError, OSError):
            pass


class Defaire:
    """Défait ce que CE lancement a créé s'il s'arrête avant le domaine.

    Gestionnaire de contexte : `noter(path)` retient un chemin juste avant
    son écriture, à condition qu'il soit absent à cet instant. Si le bloc
    sort sur une exception (SystemExit non nul, KeyboardInterrupt, erreur
    système, SIGTERM/SIGHUP changés en SystemExit), les chemins retenus sont
    retirés — seulement si virsh affirme qu'aucun domaine de ce nom
    n'existe. Un chemin présent avant le lancement (--force), un état de
    domaine illisible ou un domaine existant gardent tout. L'exception
    d'origine est toujours relevée telle quelle : le code de sortie et le
    message d'échec restent ceux de l'étape fautive.
    """

    def __init__(self, name: str, runner: Runner) -> None:
        self.name = name
        self.runner = runner
        # Dans l'ordre de création.
        self.crees: list[Path] = []
        self._signaux: dict = {}

    def noter(self, path: Path) -> bool:
        """Retient `path` s'il est ABSENT maintenant ; rend True s'il l'est.

        En dry-run, rien n'est écrit, donc rien n'est retenu. Une existence
        inconnue n'est pas retenue : dans le doute, le fichier reste.
        """
        if self.runner.dry_run:
            return False
        if chemin_present(path, self.runner.use_sudo) is False:
            self.crees.append(path)
            return True
        return False

    def __enter__(self) -> "Defaire":
        self._signaux = self._poser_signaux()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        """Annule sur échec, puis rend les signaux ; ne masque jamais `exc`.

        Pendant l'annulation, SIGHUP et SIGTERM sont ignorés : fermer un
        terminal en envoie souvent deux (noyau, puis shell), et le second
        tuerait le processus avant le rm. Les gestionnaires d'avant ne
        reviennent qu'à la fin, dans le finally.
        """
        try:
            if exc_type is None:
                return False
            if issubclass(exc_type, SystemExit) and exc.code in (0, None):
                return False
            self._ignorer_signaux()
            stdout = sys.stdout
            if stdout is not None:
                sys.stdout = _SortieTolerante(stdout)
            try:
                self._annuler()
            except BaseException:
                # Un second Ctrl+C, un rm qui sort : l'erreur d'origine prime.
                print("  ↩ Annulation interrompue : fichiers conservés.")
            finally:
                sys.stdout = stdout
            return False
        finally:
            self._rendre_signaux()

    @staticmethod
    def _poser_signaux(releve: list | None = None) -> dict:
        """Fait de SIGHUP et SIGTERM un SystemExit(128 + signal).

        Le premier signal lève, les suivants sont sans effet ; __exit__ les
        ignore ensuite pendant l'annulation. Un signal déjà ignoré le reste
        (« nohup »). Hors du fil principal, signal.signal lève ValueError :
        rien n'est posé. Même geste que TODO._qemu_signaux_de_sortie, recopié
        parce que ce script reste autonome.

        `releve`, une liste à un élément, d'abord None : dès que l'appelant y
        pose une liste, chaque signal y est ajouté au lieu de lever. Une seule
        affectation bascule ainsi les deux signaux à la fois ; un échange de
        gestionnaires laisserait entre deux appels à signal.signal une
        fenêtre où le signal lève encore.
        """
        if threading.current_thread() is not threading.main_thread():
            return {}
        deja: list[int] = []

        def sortir(signum, _frame):
            if releve is not None and releve[0] is not None:
                releve[0].append(signum)
                return
            if deja:
                return
            deja.append(signum)
            raise SystemExit(128 + signum)

        anciens = {}
        for nom in ("SIGHUP", "SIGTERM"):
            num = getattr(signal, nom, None)
            if num is None or signal.getsignal(num) == signal.SIG_IGN:
                continue
            try:
                anciens[num] = signal.signal(num, sortir)
            except (ValueError, OSError):
                continue
        return anciens

    def _ignorer_signaux(self) -> None:
        """Passe à SIG_IGN les signaux que __enter__ a pris en charge."""
        ignorer_signaux(self._signaux)

    def _rendre_signaux(self) -> None:
        """Remet les gestionnaires d'avant ; None redevient SIG_DFL."""
        rendre_signaux(self._signaux)
        self._signaux = {}

    def _annuler(self) -> None:
        """Retire les chemins retenus si aucun domaine ne les utilise.

        Trois ou quatre lignes au plus : l'appelant n'affiche souvent que la
        fin d'un échec, et le message de l'étape fautive doit y rester.
        check=False : un rm qui échoue ne doit pas remplacer l'erreur
        d'origine par la sienne.
        """
        if not self.crees:
            return
        etat = domaine_present(self.name, self.runner.libvirt_sudo)
        if etat is True:
            print(
                f"  ↩ Le domaine « {self.name} » existe : rien n'est retiré"
                f" (virsh undefine {self.name} pour repartir)."
            )
            return
        if etat is None:
            print(
                "  ↩ État du domaine illisible : conservés "
                + " ".join(str(p) for p in self.crees)
            )
            return
        print("  ↩ Déploiement raté : retrait de ce que ce lancement a créé")
        for p in self.crees:
            print(f"    - {p}")
        self.runner.run(
            ["rm", "-f", "--", *map(str, self.crees)],
            privileged=True,
            check=False,
        )


def network_name(network_arg: str) -> str | None:
    """Extrait NAME de « network=NAME,... » ; None si c'est un bridge, etc."""
    for part in network_arg.split(","):
        if part.strip().startswith("network="):
            return part.split("=", 1)[1].strip()
    return None


def c_locale_env() -> dict[str, str]:
    """L'environnement des commandes dont on PARSE la sortie.

    virsh TRADUIT ses étiquettes : sous une locale française, « net-info »
    répond « Actif : non » et « Démarrage automatique : oui », où un motif
    « Active: yes » lit toujours faux. Un réseau démarré passait alors pour
    éteint, l'hôte était déclaré « pas prêt » quel que soit son état, et le
    message invitait à redémarrer pour rien. Le même geste, pour la même
    raison, est dans script/todo/qemu_manage.py.
    """
    return {**os.environ, "LC_ALL": "C", "LANG": "C"}


def virsh_out(args: list[str], use_sudo: bool, timeout: int = 20) -> str:
    """La sortie d'un virsh, en anglais, ou '' s'il n'a rien pu dire."""
    cmd = (sudo_argv() if use_sudo else []) + ["virsh", "-c", LIBVIRT_URI, *args]
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=c_locale_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return res.stdout if res.returncode == 0 else ""


def network_state(name: str, use_sudo: bool) -> tuple[bool, bool]:
    """(actif, autostart) d'un réseau libvirt, via « virsh net-info »."""
    out = virsh_out(["net-info", name], use_sudo, timeout=15)
    active = bool(re.search(r"Active:\s*yes", out, re.IGNORECASE))
    autostart = bool(re.search(r"Autostart:\s*yes", out, re.IGNORECASE))
    return (active, autostart)


# Le troisième octet où commence la recherche d'un /24 libre. 122 est celui du
# « default » de libvirt, 123 celui de beaucoup d'installations toutes faites :
# partir au-dessus des deux coûte un octet. long_test/deep_qemu.py part du même
# nombre, en le déduisant de la profondeur là où il ne peut pas sonder.
LIBVIRT_NET_BASE = 131


def interface_de_ligne(ligne: str) -> str:
    """L'interface que porte une ligne de « ip route » ou « ip -o addr ».

    Deux grammaires pour une seule question. Une route nomme son interface
    après « dev » ; « ip -o -4 addr » la donne en deuxième champ, la ligne
    commençant par son index (« 3: virbr0    inet … »). Le « -o » est ce qui
    rend la seconde lisible : sans lui, l'interface est sur une ligne et ses
    adresses sur les suivantes, plus rattachables l'une à l'autre.
    """
    mots = ligne.split()
    if "dev" in mots:
        i = mots.index("dev")
        if i + 1 < len(mots):
            return mots[i + 1]
    if len(mots) >= 2 and mots[0].rstrip(":").isdigit():
        # « eth0@if12 » sur une interface appairée : le nom est avant l'arobase.
        return mots[1].rstrip(":").split("@")[0]
    return ""


def host_networks(exclure_ponts=()) -> list[ipaddress.IPv4Network]:
    """Les réseaux IPv4 que l'hôte porte ou route déjà.

    Les deux, adresses ET routes : une interface peut router un réseau sans y
    porter d'adresse, et c'est la ROUTE qui décide où part un paquet.

    `exclure_ponts` écarte les interfaces dont le réseau EST celui qu'on
    examine. Un réseau libvirt actif porte son propre /24 sur son pont, et le
    route : compté comme « déjà pris par l'hôte », il se trouve en collision
    avec lui-même. Le verdict était alors le même sur toute machine où le
    réseau tournait, quel que soit son sous-réseau — d'où un déplacement là où
    rien n'entrait en conflit, sous des VM qui perdaient leur passerelle. La
    question posée est « quelqu'un D'AUTRE occupe-t-il ce /24 », et le pont du
    réseau examiné n'est pas quelqu'un d'autre.
    """
    # Un nom vide n'exclut RIEN : network_bridge rend '' quand le XML est
    # illisible, et le garder dans l'ensemble écarterait toute ligne dont
    # l'interface ne se lit pas — soit, sur une grammaire inattendue, la
    # totalité de ce que l'hôte occupe.
    exclure = {pont for pont in (exclure_ponts or ()) if pont}
    vus: list[ipaddress.IPv4Network] = []
    commandes = (
        ["ip", "-4", "route", "show"],
        # « -o » : une adresse par ligne, sinon l'interface est sur la ligne
        # d'en-tête et l'adresse sur la suivante, donc plus rattachables.
        ["ip", "-o", "-4", "addr", "show"],
    )
    for args in commandes:
        try:
            out = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=10,
                env=c_locale_env(),
            ).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        for ligne in out.splitlines():
            if interface_de_ligne(ligne) in exclure:
                continue
            for cidr in re.findall(r"\b(\d+\.\d+\.\d+\.\d+/\d+)\b", ligne):
                try:
                    vus.append(ipaddress.ip_network(cidr, strict=False))
                except ValueError:
                    continue
    return vus


def network_cidr(name: str, use_sudo: bool) -> str:
    """Le réseau servi par un réseau libvirt (« 192.168.122.0/24 »), ou ''."""
    return cidr_from_network_xml(virsh_out(["net-dumpxml", name], use_sudo))


def bridge_from_network_xml(xml: str) -> str:
    """Le pont déclaré par un XML de réseau libvirt (« virbr0 »), ou ''."""
    m = re.search(r"<bridge[^>]*name='([^']+)'", xml)
    return m.group(1) if m else ""


def network_bridge(name: str, use_sudo: bool) -> str:
    """Le pont que ce réseau libvirt monte, ou ''.

    C'est l'interface qui portera son adresse .1 une fois le réseau démarré :
    la seule que la recherche de collision doit s'interdire de compter.
    """
    return bridge_from_network_xml(virsh_out(["net-dumpxml", name], use_sudo))


def cidr_from_network_xml(xml: str) -> str:
    """Le réseau déclaré par un XML de réseau libvirt, ou ''.

    Le masque est écrit en quatre octets (« 255.255.255.0 ») et non en
    longueur de préfixe : ipaddress accepte les deux formes, le reste du code
    n'en manipule qu'une.
    """
    m = re.search(r"<ip address='([\d.]+)' netmask='([\d.]+)'", xml)
    if not m:
        return ""
    try:
        return str(ipaddress.ip_network(f"{m.group(1)}/{m.group(2)}", strict=False))
    except ValueError:
        return ""


def network_collision(cidr: str, hote: list) -> str:
    """Ce que l'hôte route déjà dans ce réseau, ou '' s'il est libre.

    Le « default » de libvirt sert 192.168.122.0/24. Une machine qui VIT dans
    ce réseau — toute VM déployée par ce dépôt en sert une — ne peut pas le
    servir à son tour : l'adresse .1 du pont est celle de sa propre
    passerelle. virsh refuse d'ailleurs le démarrage (« Network is already in
    use by interface eth0 »), mais seulement quand la route est LÀ : au
    démarrage de la machine, libvirtd monte ses réseaux avant que le bail DHCP
    ne soit arrivé, plus rien ne signale la collision, et l'hôte perd sa
    passerelle au profit du pont.
    """
    if not cidr:
        return ""
    try:
        mien = ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        return ""
    for autre in hote:
        if mien.overlaps(autre):
            return str(autre)
    return ""


def libvirt_networks_cidrs(name: str, use_sudo: bool) -> list:
    """Les réseaux servis par les AUTRES réseaux libvirt de l'hôte.

    Un réseau inactif ne route rien : il n'apparaît donc pas dans host_networks
    et rien n'empêcherait de lui reprendre son sous-réseau, pour buter dessus
    au premier démarrage des deux.
    """
    out = []
    for autre in virsh_out(["net-list", "--all", "--name"], use_sudo).split():
        if autre == name:
            continue
        cidr = network_cidr(autre, use_sudo)
        if cidr:
            try:
                out.append(ipaddress.ip_network(cidr, strict=False))
            except ValueError:
                pass
    return out


def free_subnet(pris: list) -> str:
    """Un préfixe « 192.168.X » qu'aucun réseau connu ne recouvre, ou ''."""
    for troisieme in range(LIBVIRT_NET_BASE, 255):
        candidat = ipaddress.ip_network(f"192.168.{troisieme}.0/24")
        if not any(candidat.overlaps(autre) for autre in pris):
            return f"192.168.{troisieme}"
    return ""


def moved_network_xml(xml: str, ancien: str, nouveau: str) -> str:
    """Le XML du réseau, son sous-réseau déplacé, le reste INTACT.

    Réécrit plutôt que reconstruit : l'UUID, le nom du pont et son adresse
    MAC restent en place, si bien que le réseau garde son identité au lieu
    d'en prendre une nouvelle — et les domaines qui le nomment le retrouvent.
    """
    return xml.replace(f"{ancien}.", f"{nouveau}.")


@contextlib.contextmanager
def fichier_xml_temporaire(contenu: str, prefixe: str = "erplibre-net-"):
    """Un XML posé sur le disque le temps d'un « virsh net-define », puis ôté.

    Créé par mkstemp, donc à un nom que personne ne peut prédire, et retiré à
    la sortie même si virsh échoue. Un nom composé — d'un nom de réseau, par
    exemple — est un chemin PRÉVISIBLE dans un répertoire où tout le monde
    écrit : qui l'occupe d'avance par un lien symbolique choisit ce que root
    va définir, et le laisser derrière donne à lire la configuration du parc.

    Le fichier est lisible par tous : virsh le lit sous root, et le fichier
    d'un utilisateur non privilégié ne l'est pas toujours. Ce qu'il contient
    ne sort pas de la définition du réseau, que « net-dumpxml » rend à qui
    peut déjà joindre libvirt.
    """
    fd, chemin = tempfile.mkstemp(prefix=prefixe, suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(contenu)
        os.chmod(chemin, 0o644)
        yield chemin
    finally:
        try:
            os.unlink(chemin)
        except OSError:
            pass


def define_network_xml(xml: str, runner: Runner) -> None:
    """Redéfinit un réseau libvirt à partir de son XML."""
    with fichier_xml_temporaire(xml) as chemin:
        runner.run(
            ["virsh", "-c", LIBVIRT_URI, "net-define", chemin],
            libvirt=True,
            check=False,
        )


def move_network(name: str, cidr: str, collision: str, runner: Runner) -> str:
    """Redéfinit le réseau sur un /24 libre. Rend le nouveau préfixe, ou ''.

    Une REDÉFINITION et non un démarrage : elle ne demande ni pont ni module
    du noyau, donc elle réussit même sur une machine dont le noyau a été
    remplacé depuis le démarrage. C'est ce qui permet d'armer l'autostart
    avant le redémarrage sans armer une collision.
    """
    xml = virsh_out(["net-dumpxml", name], runner.libvirt_sudo)
    if not xml:
        print(f"  ⚠ réseau « {name} » illisible : rien n'est déplacé.")
        return ""
    ancien = cidr.rsplit(".", 1)[0].rsplit("/", 1)[0]
    libre = free_subnet(
        host_networks(exclure_ponts=[bridge_from_network_xml(xml)])
        + libvirt_networks_cidrs(name, runner.libvirt_sudo)
    )
    if not libre:
        print("  ⚠ aucun /24 libre en 192.168.x : rien n'est déplacé.")
        return ""
    print(f"  Le réseau « {name} » sert {cidr}, que l'hôte route déjà ({collision}).")
    print(
        f"  Déplacé sur {libre}.0/24 : sinon le pont prendrait l'adresse de"
        " la passerelle de cette machine, qui perdrait son accès au réseau"
        " au prochain démarrage."
    )
    define_network_xml(moved_network_xml(xml, ancien, libre), runner)
    return libre


def ensure_network(name: str | None, runner: Runner) -> None:
    """Rend le réseau libvirt utilisable, et SÛR pour le prochain démarrage.

    Trois gestes, et leur ordre est tout :

    0. ABATTRE un réseau actif qui recouvre une route de l'hôte : c'est la
       machine déjà cassée, et son pont porte l'adresse de la passerelle.
    1. DÉPLACER le réseau s'il recouvre ce que l'hôte route déjà. Le
       « default » de libvirt sert 192.168.122.0/24, et toute VM déployée par
       ce dépôt vit dans ce réseau : son pont y prendrait l'adresse .1, celle
       de sa propre passerelle. La redéfinition ne demande ni pont ni module
       du noyau, donc elle passe même quand le démarrage, lui, ne passe pas.
    2. DÉMARRER, puis relire l'état plutôt que de croire le code de retour.
    3. ARMER l'autostart SEULEMENT si le sous-réseau est libre de collision.
       C'est le geste qui cassait la machine : armé sur un réseau en
       collision, libvirtd le monte au démarrage AVANT que le bail DHCP de
       l'hôte ne soit là — plus aucune route ne signale la collision, virbr0
       prend l'adresse de la passerelle, et l'hôte n'a plus de réseau. Un
       réseau qui n'a pas pu démarrer faute de modules du noyau reste, lui,
       armé : c'est ce qui rend l'hôte utilisable en UN seul redémarrage.
    """
    if not name:
        return
    if runner.dry_run:
        print(f"  [dry-run] réseau libvirt '{name}' vérifié et activé")
        print("  [dry-run] sous-réseau déplacé s'il entre en collision")
        runner.run(
            ["virsh", "-c", LIBVIRT_URI, "net-start", name],
            libvirt=True,
            check=False,
        )
        runner.run(
            ["virsh", "-c", LIBVIRT_URI, "net-autostart", name],
            libvirt=True,
            check=False,
        )
        return
    active, autostart = network_state(name, runner.libvirt_sudo)
    cidr = network_cidr(name, runner.libvirt_sudo)
    # Son propre pont ne compte pas : un réseau démarré porte et route son /24
    # là, et se verrait sinon en collision avec lui-même sur toute machine.
    pont = network_bridge(name, runner.libvirt_sudo)
    collision = network_collision(cidr, host_networks(exclure_ponts=[pont]))

    if collision:
        # Un réseau ACTIF en collision est la machine DÉJÀ privée de réseau :
        # libvirt refuse ce démarrage quand la route est là, donc le pont a
        # pris l'adresse de la passerelle AVANT elle, au démarrage. L'abattre
        # est ce qui rend l'accès au réseau à l'hôte, et tout de suite.
        if active:
            print(
                f"  ⚠ le réseau « {name} » est actif SUR {collision}, que"
                " cette machine route : son pont porte l'adresse de la"
                " passerelle. Arrêté pour rendre l'accès au réseau."
            )
            runner.run(
                ["virsh", "-c", LIBVIRT_URI, "net-destroy", name],
                libvirt=True,
                check=False,
            )
            active = False
        libre = move_network(name, cidr, collision, runner)
        if libre:
            cidr = network_cidr(name, runner.libvirt_sudo)
            collision = network_collision(cidr, host_networks(exclure_ponts=[pont]))

    if active and autostart and not collision:
        print(f"  Réseau libvirt '{name}' déjà actif.")
        return

    if not active:
        print(f"  Configuration du réseau libvirt '{name}'…")
        runner.run(
            ["virsh", "-c", LIBVIRT_URI, "net-start", name],
            libvirt=True,
            check=False,
        )
        active, autostart = network_state(name, runner.libvirt_sudo)

    if collision:
        # Rien n'a pu le rendre sûr : le désarmer est la seule chose qui
        # protège le prochain démarrage.
        if autostart:
            print(
                f"  ⚠ autostart RETIRÉ au réseau « {name} » : il recouvre"
                f" {collision}, et le monter au démarrage priverait cette"
                " machine de sa passerelle."
            )
            runner.run(
                [
                    "virsh",
                    "-c",
                    LIBVIRT_URI,
                    "net-autostart",
                    "--disable",
                    name,
                ],
                libvirt=True,
                check=False,
            )
        return

    if not autostart:
        runner.run(
            ["virsh", "-c", LIBVIRT_URI, "net-autostart", name],
            libvirt=True,
            check=False,
        )


# Où virtinst_env() crée le répertoire de chaque appel virt-install.
VIRTINST_RACINE = "/var/tmp"


@contextlib.contextmanager
def virtinst_env(runner: Runner):
    """Rend le préfixe « env … » qui donne à UN appel virt-install son propre
    répertoire de cache écrivable, retiré à la sortie du bloc.

    virtinst écrit un journal de debug dans $XDG_CACHE_HOME/virt-manager, à
    défaut ~/.cache ; sous sudo, ce HOME peut être inaccessible -> l'écriture
    échoue et Python déverse un « Logging error » (le pavé « Fetched domain
    capabilities … »). « env VAR=… » traverse sudo et pointe XDG_CACHE_HOME
    et HOME vers un répertoire écrivable, où le journal s'écrit en silence.

    Un répertoire par appel, créé par mkdtemp (0700, nom imprévisible) :
    partagé entre déploiements parallèles, il ferait se disputer la rotation
    du journal (RotatingFileHandler, 5 × 1 Mio), dont le renommage échoue sur
    un fichier qu'un autre processus vient de déplacer ; le « Logging error »
    qui en résulte s'intercale dans la sortie capturée. Partagé entre
    utilisateurs, il finirait créé par root sous sudo, puis illisible pour
    l'utilisateur (« No write access to … /virt-manager »). Le répertoire ne
    porte que ce journal et, quand /var/lib/libvirt/boot est inutilisable,
    le noyau et l'initrd temporaires que virt-install efface lui-même : aucun
    téléchargement ne s'y réutilise d'un appel à l'autre.

    Le retrait essaie shutil.rmtree, silencieux ; ce que virt-install a
    écrit sous sudo appartient à root, et un « rm -rf » privilégié finit
    alors le travail, check=False pour ne jamais masquer l'erreur de
    virt-install, et sous sortie_tolerante(). Sans répertoire créable, le
    préfixe ne porte que le PATH : virt-install garde son HOME.
    """
    try:
        dossier = tempfile.mkdtemp(prefix="erplibre-virtinst-", dir=VIRTINST_RACINE)
    except OSError:
        yield ["env", f"PATH={system_path()}"]
        return
    try:
        # PATH assaini : virt-install est un script Python du système, et le
        # venv en tête du PATH lui donnerait un interpréteur sans PyGObject —
        # voir system_path().
        yield [
            "env",
            f"PATH={system_path()}",
            f"XDG_CACHE_HOME={dossier}",
            f"HOME={dossier}",
        ]
    finally:
        try:
            shutil.rmtree(dossier)
        except OSError:
            # Le bloc peut finir sur un SIGHUP, terminal déjà fermé : le
            # « $ rm » affiché ne doit ni empêcher le rm, ni remplacer
            # l'exception en route.
            with sortie_tolerante():
                runner.run(
                    ["rm", "-rf", "--", dossier],
                    privileged=True,
                    check=False,
                    capture=True,
                )


def sonde_nom() -> str:
    """Un nom de domaine de sonde, tiré au hasard : deux déploiements
    parallèles ne se disputent jamais le même."""
    return SONDE_PREFIXE + secrets.token_hex(4)


def sonde_borne(cmd: list[str], delai: int = SONDE_DELAI) -> list[str]:
    """`cmd` borné dans le temps par « timeout » de coreutils, s'il existe.

    Le « timeout » se place DANS la commande, donc derrière le sudo que
    Runner ajoute : virsh reçoit lui-même SIGTERM, puis SIGKILL 5 s plus
    tard. Un délai côté Python tuerait sudo et laisserait virsh orphelin.
    Sans « timeout » dans le PATH, la commande part sans borne.
    """
    if shutil.which("timeout"):
        return ["timeout", "--kill-after=5", str(delai), *cmd]
    return list(cmd)


def sonde_xml_cmd(nom: str, osinfo: str, amorcage: list[str]) -> list[str]:
    """La commande « virt-install --print-xml » du domaine de sonde.

    Ni disque, ni réseau, ni affichage : la sonde ne prouve que le firmware
    et son profil AppArmor. `osinfo` est celui de la VM, car il fixe le type
    de machine (q35 ou i440fx), donc les descripteurs qui conviennent ;
    `amorcage` est celui d'amorcage_args(), recopié tel quel en fin de ligne.
    """
    return [
        "virt-install",
        "--connect",
        LIBVIRT_URI,
        "--name",
        nom,
        "--memory",
        str(SONDE_MEMOIRE),
        "--vcpus",
        "1",
        "--import",
        "--disk",
        "none",
        "--osinfo",
        osinfo,
        "--network",
        "none",
        "--graphics",
        "none",
        "--print-xml",
        *amorcage,
    ]


# Le XML d'un domaine tel que l'écrit « virt-install --print-xml » : la
# balise ouvrante en tête de ligne, jusqu'à la première balise fermante qui
# termine une ligne. Ces deux ancrages écartent le XML qu'un message de
# stderr cite : un « --- Logging error --- » de virtinst cite les capacités
# du domaine (« <domainCapabilities>…<domain>kvm</domain>… ») en repr
# Python, sur une seule ligne qui commence par « Arguments: » et dont les
# fins de ligne sont échappées.
XML_DOMAINE = re.compile(r"^<domain\b.*?</domain>$", re.M | re.S)


def xml_du_domaine(sortie: str) -> str:
    """Le premier XML « <domain …>…</domain> » de `sortie`, ou ''.

    Runner, en capture, mêle stderr à stdout : un avertissement ou une trace
    de virt-install peut entourer le XML, et virsh refuserait le tout
    (« Extra content at the end of the document »). Seul le bloc décrit par
    XML_DOMAINE est rendu.
    """
    trouve = XML_DOMAINE.search(sortie)
    return trouve.group(0) if trouve else ""


def sonde_cause(sortie: str) -> str:
    """La cause d'un échec de sonde, lue dans la sortie de libvirt.

    « apparmor » quand virt-aa-helper ou AppArmor est en cause,
    « firmware » quand le firmware, son chargeur ou son nvram l'est,
    « delai » quand la sonde a marqué un dépassement de délai, '' sinon.
    """
    bas = sortie.lower()
    if any(m in bas for m in ("virt-aa-helper", "apparmor", "skipped restricted file")):
        return "apparmor"
    if any(m in bas for m in ("firmware", "nvram", "loader")):
        return "firmware"
    if SONDE_DEPASSEE in sortie:
        return "delai"
    return ""


def derniere_ligne(sortie: str) -> str:
    """La dernière ligne non vide de `sortie`, sans ses blancs ; '' sinon.

    En capture, Runner mêle stderr à stdout : un avertissement de sudo
    (« unable to resolve host », « setrlimit ») précède alors la réponse de
    la commande, qui reste la dernière ligne.
    """
    lignes = [ligne.strip() for ligne in sortie.splitlines() if ligne.strip()]
    return lignes[-1] if lignes else ""


def sonde_firmware(
    osinfo: str, amorcage: list[str], runner: Runner
) -> tuple[bool, str]:
    """Démarre un domaine jetable avec `amorcage`, puis le retire.

    Rend (True, '') quand libvirt le met en marche, (False, sortie) sinon,
    `sortie` étant ce que l'outil fautif a répondu. Trois étapes :
    « virt-install --print-xml », « virsh define », « virsh start », puis
    « virsh domstate » sous locale C, dont la dernière ligne doit être
    running ou paused.

    Le retrait — destroy, « undefine --nvram », rm du journal QEMU — a lieu
    si « define » a réussi, ou s'il a été interrompu ou borné par le délai
    et que « virsh domstate » trouve ensuite le domaine : libvirt a pu
    l'enregistrer. Un « define » refusé (domaine homonyme) ne retire rien.
    Le retrait tourne dans un « finally », donc après un échec, Ctrl+C,
    SIGTERM ou SIGHUP : ces deux signaux deviennent SystemExit(128 + n)
    pendant la sonde ; reçus pendant le retrait, ils sont notés et relevés
    à sa fin. Sans sudo ni root, le journal QEMU, à root, n'est pas
    supprimable : il reste, et le menu de nettoyage QEMU le propose. En
    dry-run, seule la première commande est affichée, et rien n'est retiré.
    """
    nom = sonde_nom()
    virsh = ["virsh", "--connect", LIBVIRT_URI]
    defini = False
    # Vrai pendant un « define » dont l'issue reste à constater.
    define_incertain = False

    def lancer(
        cmd: list[str],
        delai: int = SONDE_DELAI,
        check: bool = True,
        echo: bool = True,
    ):
        return runner.run(
            sonde_borne(cmd, delai),
            libvirt=True,
            check=check,
            capture=True,
            echo=echo,
        )

    def depasse(code: int) -> str:
        return f"\n{SONDE_DEPASSEE}" if code in (124, 137) else ""

    # bascule[0] passe de None à la liste des signaux reçus au début du
    # retrait : à partir de là, ils sont notés au lieu de lever.
    bascule: list = [None]
    signaux = Defaire._poser_signaux(bascule)
    # Vrai quand une exception sort du corps : un signal noté pendant le
    # retrait ne la remplace pas.
    en_route = False
    try:
        # Le XML du domaine jetable, une centaine de lignes, ne s'affiche
        # que si virt-install échoue : c'est alors l'explication.
        with virtinst_env(runner) as env:
            code, out = lancer(env + sonde_xml_cmd(nom, osinfo, amorcage), echo=False)
        if runner.dry_run:
            return True, ""
        xml = xml_du_domaine(out)
        if code != 0 or not xml:
            if out:
                print(out, end="" if out.endswith("\n") else "\n")
            return False, out + depasse(code)
        with fichier_xml_temporaire(xml, prefixe=SONDE_PREFIXE) as chemin:
            define_incertain = True
            code, out = lancer(virsh + ["define", chemin])
        # Un refus net de libvirt n'a rien enregistré ; un délai dépassé,
        # peut-être. « defini » se pose AVANT que « define_incertain » tombe :
        # à tout instant, l'un des deux couvre un domaine enregistré.
        defini = code == 0
        define_incertain = code in (124, 137)
        if code != 0:
            return False, out + depasse(code)
        code, out = lancer(virsh + ["start", nom])
        if code != 0:
            return False, out + depasse(code)
        # virsh traduit l'état : « running » n'est lisible que sous locale C.
        code, etat = lancer(["env", "LC_ALL=C", "LANG=C"] + virsh + ["domstate", nom])
        if code != 0 or derniere_ligne(etat) not in ("running", "paused"):
            return False, etat + depasse(code)
        return True, ""
    except BaseException:
        en_route = True
        raise
    finally:
        # Un signal reçu pendant le retrait ne le coupe pas : il est noté,
        # puis relevé une fois le retrait fini, si aucune exception n'est
        # déjà en route. La bascule est la PREMIÈRE instruction du bloc, sans
        # appel : aucun gestionnaire ne s'exécute entre la fin du corps et
        # elle. Un terminal fermé ne fait pas échouer le retrait sur un
        # « $ cmd » affiché.
        bascule[0] = recus = []
        try:
            with sortie_tolerante():
                sonde_retirer(nom, defini, define_incertain, runner, lancer)
        finally:
            rendre_signaux(signaux)
        if recus and not en_route:
            raise SystemExit(128 + recus[0])


def sonde_retirer(nom, defini, define_incertain, runner, lancer) -> None:
    """Le retrait du domaine de sonde `nom`, sans jamais lever.

    `define_incertain` : « define » interrompu ou borné ; le domaine n'est
    retiré que si « virsh domstate » le trouve, relu après chaque pause de
    SONDE_RELECTURES. Un enregistrement plus tardif encore laisse le
    domaine, que le menu de nettoyage QEMU retrouve. Une erreur pendant le
    retrait l'abandonne en silence : l'issue de la sonde prime, et le menu
    de nettoyage QEMU retrouve les domaines de sonde restés définis. Un
    Ctrl+C, lui, remonte : l'utilisateur veut s'arrêter.
    """
    virsh = ["virsh", "--connect", LIBVIRT_URI]
    try:
        if not defini and define_incertain and not runner.dry_run:
            for pause in SONDE_RELECTURES:
                time.sleep(pause)
                code, _ = lancer(virsh + ["domstate", nom], 20, check=False, echo=False)
                if code == 0:
                    defini = True
                    break
        if not defini:
            return
        lancer(virsh + ["destroy", nom], 20, check=False)
        # --nvram retire le fichier de variables UEFI que libvirt connaît,
        # quel que soit son format. Le rm qui suit couvre aussi les deux noms
        # de NVRAM_DOMAINE : un démarrage échoué peut laisser le fichier hors
        # de ce que libvirt rattache encore au domaine.
        lancer(virsh + ["undefine", nom, "--nvram"], 20, check=False)
        journal = SONDE_JOURNAL.format(nom=nom)
        if runner.use_sudo or os.geteuid() == 0:
            runner.run(
                [
                    "rm",
                    "-f",
                    journal,
                    *(modele.format(nom=nom) for modele in NVRAM_DOMAINE),
                ],
                privileged=True,
                check=False,
                capture=True,
            )
        elif os.path.exists(journal):
            print(
                f"  Journal de sonde laissé (root requis) : {journal}"
                " — le menu de nettoyage QEMU le propose."
            )
    except Exception:
        pass


def preflight_firmware(args: argparse.Namespace, osinfo: str, runner: Runner) -> None:
    """Prouve, avant tout téléchargement, que libvirt démarre un domaine avec
    les réglages d'amorçage de cette VM ; sinon termine le programme.

    Sautée sans « --boot » (s390x, --bios) : libvirt ne choisit alors aucun
    firmware UEFI, il n'y a rien à prouver. Sautée aussi avec
    --no-preflight. L'échec affiche la cause lue dans la sortie de libvirt
    et, pour une cause de firmware ou d'AppArmor, l'ordre des descripteurs
    que libvirt parcourt. La sortie de libvirt elle-même est déjà à l'écran :
    Runner la réaffiche.
    """
    if getattr(args, "no_preflight", False):
        print("  Préflight firmware : désactivé (--no-preflight).")
        return
    emulated, _ = emulation(args.arch)
    amorcage = amorcage_args(args.arch, args.bios, emulated)
    if "--boot" not in amorcage:
        return
    print("\n== 0/5 Préflight firmware (démarrage d'un domaine jetable) ==")
    ok, sortie = sonde_firmware(osinfo, amorcage, runner)
    if ok:
        print("  libvirt démarre un domaine avec ces réglages d'amorçage.")
        return
    cause = sonde_cause(sortie)
    lignes = [
        "",
        "  ⚠ ÉCHEC : préflight firmware — libvirt ne démarre pas un domaine avec",
        f"    --boot {UEFI_BOOT}",
        "    Aucune image téléchargée, aucun disque créé.",
    ]
    if cause in ("apparmor", "firmware"):
        lignes += [
            "",
            "  Ordre des descripteurs de firmware (libvirt retient le premier"
            " qui convient) :",
            *ordre_firmware_lignes(descripteurs_firmware(), args.arch),
            "",
            "  Un descripteur de même nom, VIDE, dans /etc/qemu/firmware/ le masque.",
        ]
    elif cause == "delai":
        lignes.append(f"    La sonde n'a pas répondu en {SONDE_DELAI} s.")
    lignes += ["", "  Passer outre : --no-preflight"]
    sys.exit("\n".join(lignes))


# Bloc virtio-mem, en KiB : la taille des pages énormes transparentes sur
# x86_64, le plus petit bloc que libvirt accepte. La taille du périphérique
# en est un multiple, arrondi vers le bas : libvirt arrondirait vers le haut,
# au-delà de <maxMemory>.
VIRTIO_MEM_BLOCK_KIB = 2048


def virtio_mem_size(boot: int, hotplug: int | None) -> int:
    """Taille du périphérique virtio-mem, en Mo : l'écart entre `hotplug`
    et la RAM de démarrage `boot`, aligné au bloc inférieur ; 0 sans
    `hotplug`, ou quand l'écart tient sous un bloc."""
    if not hotplug or hotplug <= boot:
        return 0
    bloc = VIRTIO_MEM_BLOCK_KIB // 1024
    return (hotplug - boot) // bloc * bloc


def memory_args(
    memory: int,
    max_memory: int | None = None,
    hotplug_memory: int | None = None,
    vcpus: int = 1,
) -> list[str]:
    """Arguments mémoire de virt-install.

    Sans plafond, ou un plafond qui ne dépasse pas la RAM : « --memory N »,
    la forme historique, inchangée. Au-dessus : virtinst lit
    « memory=MAX,currentMemory=MEM » comme les deux valeurs du XML —
    <memory>, le plafond fixé au démarrage, et <currentMemory>, la cible du
    ballon — et un ballon virtio explicite les sépare. virt-install en pose
    déjà un par défaut sur les machines qu'il connaît ; l'écrire le garantit
    ailleurs, et le XML produit est le même élément, auquel libvirt ajoute
    lui-même freePageReporting.

    `hotplug_memory` au-dessus de la RAM de démarrage (le plafond, ou
    --memory sans lui) ajoute un périphérique virtio-mem, vide au
    démarrage, que l'invité branche VM allumée. libvirt l'exige dans une
    cellule NUMA — écrite ici, en Mio, avec tous les vCPU — et sous un
    <maxMemory> à un emplacement. currentMemory reste explicite : sans lui,
    virtinst y recopierait memory=.
    """
    boot = max(memory, max_memory or 0)
    size = virtio_mem_size(boot, hotplug_memory)
    if not size:
        if not max_memory or max_memory <= memory:
            return ["--memory", str(memory)]
        return [
            "--memory",
            f"memory={max_memory},currentMemory={memory}",
            "--memballoon",
            "model=virtio",
        ]
    cpus = "0" if vcpus <= 1 else f"0-{vcpus - 1}"
    args = [
        "--memory",
        f"memory={boot},currentMemory={memory}"
        f",maxMemory={boot + size},maxMemory.slots=1",
    ]
    if boot > memory:
        args += ["--memballoon", "model=virtio"]
    return args + [
        "--cpu",
        f"numa.cell0.id=0,numa.cell0.cpus={cpus}"
        f",numa.cell0.memory={boot},numa.cell0.unit=MiB",
        "--memdev",
        f"virtio-mem,target.node=0,target.size={size}"
        f",target.block={VIRTIO_MEM_BLOCK_KIB},target.requested=0",
    ]


def virt_install(
    args: argparse.Namespace,
    disk: Path,
    seed: Path,
    osinfo: str,
    runner: Runner,
    installer: tuple[Path, Path] | None = None,
) -> None:
    emulated, kvm_manquant = emulation(args.arch)
    if kvm_manquant:
        print("⚠  KVM indisponible (/dev/kvm) : cette VM sera ÉMULÉE, donc TRÈS lente.")
        print(
            "   Cause habituelle : l'hôte est lui-même une VM sans"
            " virtualisation imbriquée."
        )
        print(
            "   Vérifier :  systemd-detect-virt  et"
            '  virsh capabilities | grep "domain type"'
        )
    # s390x n'a pas de port série ISA : la console est SCLP (ttysclp0), et non
    # ttyS0. Ailleurs (x86/arm64), console série classique.
    console_target = "sclp" if args.arch == "s390x" else "serial"
    console_log = f"/var/log/libvirt/qemu/{args.name}-console.log"
    # Écran virtuel pour une VM graphique. s390x en est écarté : QEMU y expose
    # bien « virtio-gpu-ccw », mais rien ne garantit que le noyau s390x de la
    # distribution embarque le pilote DRM virtio-gpu — la VM démarrerait alors
    # sur un écran noir. Le bureau distant, lui, marche partout : c'est la voie
    # retenue pour cette architecture, et le message le dit.
    graphics = args.graphics
    video = []
    if args.desktop and graphics == "none":
        if args.arch == "s390x":
            print(
                "\n  s390x : pas d'écran virtuel (pilote DRM non garanti)."
                "\n  Le bureau sera accessible à distance, par le réseau."
            )
        else:
            # VNC sur la boucle locale, PAS « spice,listen=none ».
            #
            # « listen=none » est le défaut de virt-install et il n'expose
            # rien : QEMU crée l'affichage mais n'ouvre AUCUN socket TCP, seul
            # le canal libvirt y mène. Un virt-manager tournant sur la machine
            # même y accède ; rien d'autre. Or l'hôte QEMU est lui-même une VM
            # ici — la console était donc inatteignable par construction, et
            # aucun « ssh -L » ne pouvait y remédier : il n'y avait pas de port
            # où aboutir.
            #
            # 127.0.0.1 n'expose rien au réseau non plus : le port n'est
            # joignable que depuis l'hôte, donc à travers un tunnel SSH. VNC
            # plutôt que SPICE parce qu'il tient en UN port — un seul « -L »
            # suffit, avec n'importe quel client. Pour revenir au comportement
            # d'avant : --graphics spice,listen=none
            graphics = "vnc,listen=127.0.0.1"
            video = ["--video", "virtio"]
    # 3D : allumée d'office quand l'hôte a un GPU (--gpu auto). Une VM
    # graphique sans accélération rend tout par le processeur — le bureau
    # comme l'émulateur Android qui tourne dedans — et c'est le défaut le plus
    # coûteux qu'on puisse laisser en place sans le dire.
    gpu_node = args.gpu_node or host_gpu_node()
    video_sans_3d = list(video)
    video, gpu_args, gpu_msg = gpu_apply(video, args.gpu, gpu_node, graphics != "none")
    if gpu_msg:
        print(gpu_msg)
    cmd = [
        "virt-install",
        # Sans --connect, un utilisateur non root vise qemu:///session : le
        # réseau « default » n'y existe pas et la création échoue même quand
        # tous les paquets sont installés et le réseau actif côté système.
        "--connect",
        LIBVIRT_URI,
        "--name",
        args.name,
        *memory_args(
            args.memory,
            getattr(args, "max_memory", None),
            getattr(args, "hotplug_memory", None),
            args.vcpus,
        ),
        "--vcpus",
        str(args.vcpus),
    ]
    if installer:
        kernel, initrd = installer
        # « --install » et non « --boot » : virt-install écrit alors DEUX
        # configurations — celle de l'installation, transitoire, et celle du
        # système installé. Avec « --boot kernel=… » la VM repartirait sur
        # l'installateur à chaque démarrage, indéfiniment.
        #
        # console=ttysclp0 : s390x n'a pas de port série ISA. Sans cet
        # argument l'installateur tourne sur une console invisible, et un
        # échec ne laisse aucune trace lisible.
        cmd += [
            "--install",
            f"kernel={kernel},initrd={initrd},"
            # PAS de « auto=true » : il vise le preseed par URL et réordonne
            # l'installation pour monter le réseau AVANT tout le reste. Le
            # nôtre est local, il n'y a rien à aller chercher — et c'est
            # précisément là que netcfg dérapait.
            "kernel_args=priority=critical "
            "preseed/file=/preseed.cfg console=ttysclp0",
        ]
    else:
        cmd.append("--import")
    # discard=unmap : un bloc que l'invité libère (fstrim, ou btrfs monté
    # avec discard) est rendu au qcow2, donc à l'hôte. Sans lui, le qcow2 ne
    # fait que grossir jusqu'à sa taille virtuelle, quoi que l'invité efface,
    # et remplit le disque de l'hôte pendant une longue installation.
    cmd += [
        "--disk",
        f"path={disk},format=qcow2,bus=virtio,discard=unmap",
    ]
    # Le seed n'existe QUE sur la voie image cloud. Sous debian-installer, le
    # preseed voyage dans l'initrd et un second disque ne ferait qu'ajouter un
    # /dev/vdb dont partman-auto devrait être protégé.
    if not installer:
        # Seed cloud-init attaché comme DISQUE virtio en lecture seule (et non
        # en CD-ROM) : le pilote virtio-blk est dans l'initramfs, donc le
        # volume « cidata » est visible dès init-local et cloud-init le lit.
        # En CD-ROM, l'initramfs Debian ne charge pas sr_mod à temps -> le
        # seed n'est pas vu et rien ne s'applique (Ubuntu, lui, tolère le CD).
        # Sur s390x, bus=virtio est mappé en virtio-ccw par libvirt.
        cmd += ["--disk", f"path={seed},readonly=on,bus=virtio"]
    cmd += [
        "--osinfo",
        osinfo,
        "--network",
        args.network,
        "--console",
        # Journal de console, pour toutes les voies. Une console « pty » seule
        # ne garde rien : quand d-i échoue, ou qu'une image cloud reste bloquée
        # avant son serveur ssh, la VM l'écrit à un écran que personne ne
        # regarde, et il ne reste RIEN à lire ensuite. Le fichier, lui, survit
        # à l'arrêt du domaine.
        f"pty,target_type={console_target},log.file={console_log}",
        # Canal virtio de l'agent invité (org.qemu.guest_agent.0) : permet à
        # virsh de piloter la VM SANS réseau (ex. étendre le FS invité après
        # un redimensionnement de disque). Inoffensif si l'agent est absent.
        "--channel",
        "unix,target.type=virtio,target.name=org.qemu.guest_agent.0",
    ]
    # « --graphics none » dit « aucun affichage » : le poser à côté d'un
    # « egl-headless », qui EST un affichage, se contredit. Sur une VM sans
    # console dont la 3D est demandée, egl-headless reste donc le seul.
    graphics_omis = bool(gpu_args) and graphics == "none"
    if not graphics_omis:
        # SPICE avant l'affichage demandé : il est avant la tranche 3D, que
        # le repli EGL est seul à retirer, et y survit donc.
        spice = spice_usbredir_graphics(args, graphics)
        if spice:
            print(
                "  USB : affichage SPICE posé AVANT le VNC (virt-viewer ouvre"
                " le premier), avec ses emplacements de redirection USB."
            )
        cmd += spice + ["--graphics", graphics]
    i_gpu = len(cmd)
    cmd += video + gpu_args
    # Les périphériques USB de l'hôte, APRÈS la tranche 3D : le repli EGL
    # recopie tout ce qui la suit, le --hostdev compris.
    usb_selectors = getattr(args, "usb_hostdev", None) or ()
    if usb_selectors:
        hostdev, lignes = usb_hostdev_args(usb_selectors, usb_host_devices())
        for ligne in lignes:
            print(ligne)
        cmd += hostdev
    cmd += amorcage_args(args.arch, args.bios, emulated)
    if not args.attach_console:
        cmd.append("--noautoconsole")
        if installer:
            # Sans « --wait 0 », virt-install RESTE au premier plan jusqu'à la
            # fin de l'installation. Sous émulation s390x elle se compte en
            # heures, et le déploiement parallèle attendrait chaque VM l'une
            # après l'autre. La configuration finale est déjà écrite : rendre
            # la main n'abandonne rien.
            cmd += ["--wait", "0"]
    with virtinst_env(runner) as log_env:
        if not gpu_args:
            runner.run(log_env + cmd, libvirt=True)
            return
        # La 3D est le SEUL argument dont l'échec se rattrape : le nœud de rendu
        # existe, mais QEMU n'arrive pas à y démarrer EGL. Rien ne permet de le
        # savoir avant d'essayer, donc on essaie, et on retire la 3D si c'est
        # elle qui a fait tomber le domaine.
        code, sortie = runner.run(log_env + cmd, libvirt=True, capture=True)
        if code == 0:
            return
        if not egl_failed(sortie):
            sys.exit(
                f"\nÉchec de la commande (code {code}) :\n  {' '.join(log_env + cmd)}"
            )
        # Le repli vaut AUSSI pour « --gpu on ». Une VM qu'on n'a pas est pire
        # qu'une VM sans 3D, et le repli n'est pas silencieux : il le dit, en
        # nommant ce qui a été demandé et ce qui a été obtenu.
        demande = (args.gpu or "auto").lower() == "on"
        print(
            f"\n  ⚠ EGL ne démarre pas sur {gpu_node} :"
            f" {'la 3D DEMANDÉE' if demande else 'la 3D'} est retirée"
            "\n    et la VM recréée en rendu logiciel."
            " « --gpu off » évite cet essai."
        )
        # Rendre l'affichage écarté plus haut : sans lui, la VM repartirait
        # sans « --graphics none », donc avec le défaut de virt-install, qui
        # n'est pas ce qu'on avait demandé.
        rendu = [] if not graphics_omis else ["--graphics", graphics]
        cmd_sans_3d = (
            cmd[:i_gpu]
            + rendu
            + video_sans_3d
            + cmd[i_gpu + len(video) + len(gpu_args) :]
        )
        # Le domaine défini par l'essai raté doit partir : sans quoi
        # virt-install refuse le nom, et la VM resterait celle qui ne démarre
        # pas.
        runner.run(
            [
                "virsh",
                "--connect",
                LIBVIRT_URI,
                "undefine",
                args.name,
                "--nvram",
            ],
            libvirt=True,
            check=False,
        )
        runner.run(log_env + cmd_sans_3d, libvirt=True)


def watch_and_restart(name: str, runner: Runner) -> None:
    """Rallume la VM quand debian-installer a fini et l'a éteinte.

    virt-install mène l'installation en DEUX temps : un amorçage transitoire
    sur kernel+initrd, puis la configuration définitive, qui démarre sur le
    disque. Le passage de l'un à l'autre se fait par un arrêt — l'installateur
    redémarre, libvirt détruit le domaine transitoire — et c'est virt-install
    qui rallume ensuite. Avec « --wait 0 » il est déjà parti : le domaine
    reste « shut off », disque installé et XML correct, mais éteint.

    On ne peut pas pour autant laisser virt-install attendre : sous émulation
    l'installation dure des heures, et le déploiement rendrait la main à ce
    rythme-là. Un veilleur détaché fait donc le dernier geste.
    """
    if runner.dry_run:
        print(f"[dry-run] veilleur de redémarrage pour {name}")
        return
    # Le veilleur survit au processus et ne dispose d'aucun terminal : un
    # sudo y serait « -n », jamais une invite.
    sudo = "sudo -n " if runner.libvirt_sudo else ""
    # 6 h de garde : bien au-delà d'une installation émulée, et le veilleur
    # meurt de lui-même si quelque chose a mal tourné.
    script = (
        f"for i in $(seq 1 720); do "
        f"  s=$({sudo}virsh -c {LIBVIRT_URI} domstate {name} 2>/dev/null); "
        f'  if [ "$s" = "shut off" ]; then '
        f"    {sudo}virsh -c {LIBVIRT_URI} start {name} >/dev/null 2>&1; "
        f"    exit 0; "
        f"  fi; "
        f"  sleep 30; "
        f"done"
    )
    try:
        subprocess.Popen(
            ["/bin/sh", "-c", script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"  ⚠ veilleur non lancé ({exc}) ; démarrer à la main :")
        print(f"      virsh -c {LIBVIRT_URI} start {name}")
        return
    print(
        f"  Veilleur lancé : {name} sera rallumée dès que l'installateur"
        " l'aura éteinte."
    )


def _ip_reachable(ip: str, port: int = 22, timeout: float = 3) -> bool:
    """Vrai si le port SSH répond (distingue le bail actif du bail périmé)."""
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


class DomaineDisparu(Exception):
    """Le domaine dont on attend le bail n'existe plus."""


def wait_for_ip(name: str, use_sudo: bool, timeout: int) -> str | None:
    """Interroge les baux DHCP libvirt jusqu'à obtenir l'IPv4 de la VM. Une VM
    peut avoir PLUSIEURS baux (l'image demande d'abord une IP avec le hostname
    par défaut « ubuntu », puis cloud-init fixe le vrai hostname -> 2e bail) :
    on renvoie une IP JOIGNABLE (sshd up), sinon la plus récente, jamais
    aveuglément la 1re (souvent le bail précoce périmé, « No route to host »).

    Lève DomaineDisparu dès que le domaine n'existe plus : sans cela, la
    boucle interroge virsh toutes les 3 s jusqu'au délai — 30 min pour le
    processus détaché de ip_reserve_later —, et chaque appel sous sudo laisse
    une entrée au journal. Un échec de « domifaddr » ne suffit pas à le
    conclure : un domaine éteint, un libvirt momentanément injoignable le font
    échouer aussi. Seul domaine_present rendant False l'établit ; None,
    indéterminé, laisse la boucle continuer.
    """
    # L'URI est imposée comme pour domaine_present : sans elle, un compte non
    # root sous --no-sudo interroge qemu:///session, où le domaine n'existe
    # pas, et les deux lectures se contrediraient.
    base = (sudo_argv() if use_sudo else []) + [
        "virsh",
        "-c",
        LIBVIRT_URI,
        "domifaddr",
        name,
        "--source",
        "lease",
    ]
    deadline = time.time() + timeout
    ips: list[str] = []
    while time.time() < deadline:
        res = subprocess.run(base, capture_output=True, text=True)
        if res.returncode != 0 and domaine_present(name, use_sudo) is False:
            raise DomaineDisparu(name)
        ips = re.findall(r"(\d+\.\d+\.\d+\.\d+)", res.stdout)
        for ip in ips:
            if _ip_reachable(ip):
                return ip
        time.sleep(3)
    return ips[-1] if ips else None


# --------------------------------------------------------------------------- #
# Adresse stable : réservation DHCP sur l'hôte, bail gardé dans l'invité
# --------------------------------------------------------------------------- #
# Deux mécanismes indépendants, actifs par défaut tous les deux, qui ferment
# la même porte par ses deux côtés.
#
# Côté HÔTE, une réservation MAC -> IP dans le réseau libvirt de la VM. Le
# dnsmasq de libvirt ne rend alors à cette MAC que cette adresse, et ne la
# donne à aucune autre, quel que soit l'identifiant de client que présente
# l'invité — un initrd et le système installé n'envoient pas le même. Elle
# est posée d'après le PREMIER bail joignable, et retirée par les chemins de
# suppression du dépôt (ip_release_shell).
#
# Côté INVITÉ, le bail est gardé à l'arrêt. systemd-networkd envoie par défaut
# un DHCPRELEASE en s'arrêtant : dnsmasq oublie alors le bail, et l'adresse
# qu'il offre au démarrage suivant n'est plus garantie. NetworkManager, lui,
# laisse ses connexions en place à l'arrêt et redemande la même adresse au
# démarrage : il n'a besoin de rien. Le bail gardé suffit tant que personne ne
# prend l'adresse pendant que la VM est éteinte ; la réservation tient même
# alors, mais n'existe que sur l'hôte qui l'a posée.

# Le script posé dans l'invité. Il cherche, pour chaque lien Ethernet que
# systemd-networkd gère, le fichier .network qui s'y applique, et lui ajoute
# un fichier complémentaire « SendRelease=no ». Le nom du fichier n'est pas
# deviné : il dépend du générateur (netplan, le rendu networkd de cloud-init)
# et, sur certaines images, du nom réel de l'interface. Sans systemd-networkd
# — NetworkManager —, « networkctl list » ne rend rien et le script ne fait
# rien. « networkctl reload » applique le complément à chaud : le client DHCP
# est reconfiguré et redemande la même adresse, sans relâcher la sienne.
KEEP_LEASE_SCRIPT = "/usr/local/sbin/erplibre-keep-lease"
KEEP_LEASE_DROPIN = "50-erplibre-keep-lease.conf"
KEEP_LEASE_BODY = f"""#!/bin/sh
# Garde le bail DHCP à l'arrêt : un complément SendRelease=no pour chaque
# fichier .network que systemd-networkd applique à un lien Ethernet.
# Posé par cloud-init ; se relance sans effet de bord.
command -v networkctl >/dev/null 2>&1 || exit 0
for lien in $(networkctl list --no-legend 2>/dev/null \\
    | awk '$3 == "ether" {{print $2}}'); do
  fichier=$(networkctl status "$lien" 2>/dev/null \\
    | sed -n 's/^ *Network File:[[:space:]]*//p')
  case "$fichier" in /*.network) ;; *) continue ;; esac
  dossier="/etc/systemd/network/${{fichier##*/}}.d"
  mkdir -p "$dossier" || continue
  printf '[DHCPv4]\\nSendRelease=no\\n' > "$dossier/{KEEP_LEASE_DROPIN}"
done
networkctl reload 2>/dev/null || true
"""


def keep_lease_files(
    args: argparse.Namespace,
) -> list[tuple[str, str, str, str]]:
    """Le script du bail gardé, pour write_files ; vide sans --keep-lease.

    L'attribut absent vaut « non » : un appelant qui bâtit ses arguments à la
    main — la voie Proxmox — n'en reçoit pas sans l'avoir demandé. L'option
    de la ligne de commande, elle, est active par défaut.
    """
    if not getattr(args, "keep_lease", False):
        return []
    return [(KEEP_LEASE_SCRIPT, "0755", KEEP_LEASE_BODY, "")]


def keep_lease_runcmd(args: argparse.Namespace) -> list[str]:
    """L'appel du script, en élément de runcmd ; vide avec --no-keep-lease.

    « || true » : un invité sans systemd-networkd, ou dont /etc/systemd/network
    n'est pas modifiable, garde son comportement sans faire échouer runcmd.
    """
    if not getattr(args, "keep_lease", False):
        return []
    return [f"  - {KEEP_LEASE_SCRIPT} || true"]


def dhcp_hosts(xml: str) -> list[dict[str, str]]:
    """Les réservations IPv4 d'un réseau libvirt : [{mac, name, ip}].

    Lit les <host> sous <ip><dhcp> des seules adresses IPv4 : une réservation
    IPv6 se désigne par « id », pas par MAC, et n'est jamais touchée ici.
    Un XML illisible rend une liste vide.
    """
    import xml.etree.ElementTree as ET

    try:
        racine = ET.fromstring(xml)
    except ET.ParseError:
        return []
    hotes = []
    for ip in racine.findall("ip"):
        if (ip.get("family") or "ipv4") != "ipv4":
            continue
        for hote in ip.findall("dhcp/host"):
            hotes.append(
                {
                    "mac": (hote.get("mac") or "").lower(),
                    "name": hote.get("name") or "",
                    "ip": hote.get("ip") or "",
                }
            )
    return hotes


def dhcp_host_xml(mac: str, name: str = "", ip: str = "") -> str:
    """L'élément <host> que prend « virsh net-update … ip-dhcp-host ».

    Le nom et l'adresse sont facultatifs : une suppression se désigne par la
    MAC seule. Les valeurs sont échappées pour un attribut XML.
    """
    from xml.sax.saxutils import quoteattr

    attrs = f"mac={quoteattr(mac.lower())}"
    if name:
        attrs += f" name={quoteattr(name)}"
    if ip:
        attrs += f" ip={quoteattr(ip)}"
    return f"<host {attrs}/>"


def reservation_plan(
    hosts: list[dict[str, str]],
    mac: str,
    name: str,
    ip: str,
    domain_macs: set[str],
) -> tuple[list[dict[str, str]], bool, str]:
    """Ce qu'il faut faire pour que `mac` -> `ip` soit réservée sous `name`.

    Rend (à_retirer, à_ajouter, conflit). libvirt refuse d'ajouter une
    réservation qui partage la MAC, le nom OU l'adresse d'une autre : chaque
    réservation qui en partage un est examinée.

      - déjà exacte (même MAC, même adresse, même nom) : rien à faire ;
      - même MAC : c'est celle de cette VM — libvirt refuse deux domaines à la
        même MAC —, périmée : retirée puis remplacée ;
      - même nom ou même adresse, MAC qu'aucun domaine ne porte : restée
        d'une VM disparue sans passer par le ménage : retirée ;
      - même nom ou même adresse, MAC d'un AUTRE domaine existant : conflit.
        Rien n'est retiré ni ajouté ; `conflit` le décrit.

    `domain_macs` : les MAC de tous les domaines définis, en minuscules.
    """
    mac = mac.lower()
    a_retirer: list[dict[str, str]] = []
    for hote in hosts:
        meme_mac = hote["mac"] == mac
        meme_nom = bool(name) and hote["name"] == name
        meme_ip = bool(ip) and hote["ip"] == ip
        if not (meme_mac or meme_nom or meme_ip):
            continue
        if meme_mac and meme_ip and hote["name"] == name:
            return [], False, ""
        if meme_mac or hote["mac"] not in domain_macs:
            a_retirer.append(hote)
            continue
        quoi = f"l'adresse {ip} est" if meme_ip else f"le nom {name} est"
        return (
            [],
            False,
            f"{quoi} déjà réservé pour {hote['mac']}"
            f" ({hote['name'] or '?'} -> {hote['ip'] or '?'}),"
            " que porte un autre domaine",
        )
    return a_retirer, True, ""


def net_update_cmd(network: str, action: str, host_xml: str, active: bool) -> list[str]:
    """La commande « virsh net-update » d'une réservation.

    Sur un réseau actif, « --live --config » change dnsmasq tout de suite ET la
    définition persistante. Sur un réseau arrêté, « --live » est refusé : la
    définition seule est changée, et dnsmasq la lira à son démarrage.
    """
    portee = ["--live", "--config"] if active else ["--config"]
    return [
        "virsh",
        "-c",
        LIBVIRT_URI,
        "net-update",
        network,
        action,
        "ip-dhcp-host",
        host_xml,
        *portee,
    ]


def domain_macs(use_sudo: bool) -> set[str]:
    """Les MAC de tous les domaines définis, en minuscules, sans rien afficher.

    Même lecture que macs_deja_prises, mais muette : elle sert à départager
    des réservations, pas à montrer les commandes au lecteur.
    """
    macs: set[str] = set()
    for nom in virsh_out(["list", "--all", "--name"], use_sudo).split():
        macs.update(
            m.lower()
            for m in re.findall(
                r"\b([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})\b",
                virsh_out(["domiflist", nom], use_sudo),
            )
        )
    return macs


def domain_mac_on(name: str, network: str, use_sudo: bool) -> str:
    """La MAC de l'interface du domaine `name` branchée sur `network`, ou "".

    Lue dans « virsh domiflist », dont les colonnes sont Interface, Type,
    Source, Modèle, MAC ; l'en-tête, traduit selon la locale, ne porte pas
    « network » en deuxième colonne et se trouve écarté par le filtre.
    """
    for ligne in virsh_out(["domiflist", name], use_sudo).splitlines():
        champs = ligne.split()
        if len(champs) >= 5 and champs[1] == "network" and champs[2] == network:
            return champs[4].lower()
    return ""


@dataclass(frozen=True)
class IssueReservation:
    """Ce qu'a donné une demande de réservation.

    `tient` : la réservation est en place. `texte` : l'issue en une ligne,
    celle que le journal du processus détaché garde. Vraie si elle tient,
    si bien qu'un appelant qui ne veut qu'un booléen la teste telle quelle.
    """

    tient: bool
    texte: str

    def __bool__(self) -> bool:
        return self.tient


def ip_reserve(
    network: str, name: str, mac: str, ip: str, runner: Runner
) -> IssueReservation:
    """Réserve `ip` pour `mac` dans `network`. Vraie si la réservation tient.

    Idempotente : relancée sur une réservation déjà exacte, elle ne change
    rien et le dit. Une réservation périmée de la même VM ou d'une VM
    disparue est remplacée ; celle d'un autre domaine existant est laissée,
    et le conflit est dit sans rien changer.
    """
    actif, _ = network_state(network, runner.libvirt_sudo)
    xml = virsh_out(["net-dumpxml", network], runner.libvirt_sudo)
    if not xml and not runner.dry_run:
        print(f"  ⚠ réseau « {network} » illisible : aucune réservation.")
        return IssueReservation(False, f"échec : réseau « {network} » illisible")
    hotes = dhcp_hosts(xml)
    # Les MAC des domaines ne départagent que les réservations qui partagent
    # le nom ou l'adresse sous une AUTRE MAC : les lire coûte un virsh par
    # domaine, inutile dans le cas courant.
    autres = [
        h
        for h in hotes
        if h["mac"] != mac.lower()
        and ((name and h["name"] == name) or (ip and h["ip"] == ip))
    ]
    a_retirer, a_ajouter, conflit = reservation_plan(
        hotes, mac, name, ip, domain_macs(runner.libvirt_sudo) if autres else set()
    )
    if conflit:
        print(f"  ⚠ Réservation DHCP non posée : {conflit}.")
        return IssueReservation(False, f"échec : {conflit}")
    for hote in a_retirer:
        runner.run(
            net_update_cmd(network, "delete", dhcp_host_xml(hote["mac"]), actif),
            libvirt=True,
            check=False,
            capture=True,
        )
    if a_ajouter:
        code, _ = runner.run(
            net_update_cmd(network, "add", dhcp_host_xml(mac, name, ip), actif),
            libvirt=True,
            check=False,
            capture=True,
        )
        if code:
            print("  ⚠ Réservation DHCP refusée par libvirt.")
            return IssueReservation(
                False, f"échec : libvirt refuse {mac} -> {ip} (réseau {network})"
            )
    print(f"  Réservation DHCP : {mac} -> {ip} (réseau {network})")
    quoi = "réservée" if a_ajouter else "déjà réservée"
    return IssueReservation(True, f"{quoi} : {mac} -> {ip} (réseau {network})")


def ip_reserve_for(
    name: str, network: str | None, ip: str, runner: Runner
) -> IssueReservation:
    """Réserve l'adresse `ip`, déjà obtenue par bail, pour la VM `name`.

    Sans réseau libvirt — un pont de l'hôte, où dnsmasq n'est pas celui de
    libvirt —, il n'y a rien à réserver ici. L'adresse doit répondre sur le
    port SSH : un bail précoce, pris par l'image avant que cloud-init ne lui
    donne son nom, peut encore figurer dans la table et ne mène nulle part.
    """
    if not network:
        print("  Réservation DHCP : sans objet hors d'un réseau libvirt.")
        return IssueReservation(False, "sans objet : hors d'un réseau libvirt")
    if not _ip_reachable(ip):
        print(f"  ⚠ {ip} ne répond pas : réservation DHCP non posée.")
        return IssueReservation(False, f"échec : {ip} ne répond pas en SSH")
    # Une MAC lue prouve que le domaine existait à cet instant ; sans elle,
    # domaine_present départage la VM supprimée de la lecture ratée.
    mac = domain_mac_on(name, network, runner.libvirt_sudo)
    if not mac and domaine_present(name, runner.libvirt_sudo) is False:
        print(f"  ⚠ {name} n'existe plus : réservation DHCP non posée.")
        return IssueReservation(False, ISSUE_DOMAINE_DISPARU.format(nom=name))
    if not mac:
        print(f"  ⚠ MAC de {name} sur « {network} » illisible : rien posé.")
        return IssueReservation(
            False, f"échec : MAC de {name} sur « {network} » illisible"
        )
    return ip_reserve(network, name, mac, ip, runner)


# Ce que le processus détaché attend le premier bail. Une VM dont l'image
# démarre lentement — émulée, ou qui télécharge au premier démarrage — met
# plusieurs minutes à répondre en SSH.
IP_RESERVE_TIMEOUT = 1800

# L'issue « domaine disparu », la même que la VM disparaisse pendant l'attente
# du bail ou entre le bail et la lecture de sa MAC.
ISSUE_DOMAINE_DISPARU = "domaine disparu : {nom} n'existe plus, rien n'est réservé"


def ip_reservation_log(name: str) -> Path:
    """Le journal du processus détaché qui réserve l'adresse de `name`.

    Rangé avec les journaux de déploiement du menu, dans
    ~/.erplibre/qemu-install du compte qui a lancé le script, sudo compris :
    le menu lance le déploiement sous « sudo -n », et un journal rangé chez
    root échapperait à qui l'a demandé. Un fichier par nom de VM, ouvert en
    ajout : un redéploiement sous le même nom y ajoute son passage au lieu
    d'effacer le précédent. Les caractères hors [A-Za-z0-9._-] du nom
    deviennent « _ », comme pour « <vm>-create.log ».
    """
    sur = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)
    return invoking_home() / ".erplibre" / "qemu-install" / f"{sur}-ip-reservation.log"


def open_user_log(chemin: Path):
    """Ouvre `chemin` en ajout ; le crée, lui et ses répertoires, au besoin.

    Sous sudo (root, SUDO_UID et SUDO_GID posés), ce qui est créé ici — le
    fichier et les répertoires qui manquaient — est rendu au compte qui a
    lancé sudo : sans cela, un répertoire de son foyer appartiendrait à root
    et le menu, qui y range ses propres journaux, ne pourrait plus y écrire.
    Un répertoire qui existait déjà garde son propriétaire. Lève OSError.
    """
    manquants = [d for d in (chemin.parent.parent, chemin.parent) if not d.exists()]
    chemin.parent.mkdir(parents=True, exist_ok=True)
    flux = open(chemin, "a", encoding="utf-8")
    uid, gid = os.environ.get("SUDO_UID"), os.environ.get("SUDO_GID")
    if os.geteuid() == 0 and uid and gid:
        try:
            for objet in (*manquants, chemin):
                os.chown(objet, int(uid), int(gid))
        except (OSError, ValueError):
            pass
    return flux


def horodatage() -> str:
    """L'instant présent, en heure locale avec son décalage, pour un journal."""
    return time.strftime("%Y-%m-%d %H:%M:%S %z")


class ReservationInterrompue(Exception):
    """Un signal d'arrêt est arrivé pendant l'attente du bail."""


def reservation_only(args: argparse.Namespace, runner: Runner) -> IssueReservation:
    """Le travail du mode --ip-reservation-only : attendre le bail, réserver.

    Rend l'issue, jamais une exception : un domaine disparu, un délai
    dépassé, une erreur imprévue, un SIGTERM — l'arrêt de l'hôte — et un
    Ctrl+C en deviennent une, que l'appelant écrit en dernière ligne. Le
    gestionnaire de SIGTERM ne se pose que dans le fil principal, le seul où
    Python l'accepte, et l'ancien est remis en sortant.
    """

    def termine(_signum, _frame):
        raise ReservationInterrompue("SIGTERM")

    try:
        precedent = signal.signal(signal.SIGTERM, termine)
    except ValueError:
        precedent = None
    # Passé l'attente, virsh net-update a pu agir : un arrêt n'y garantit
    # plus que rien n'est réservé.
    en_reservation = False
    try:
        # wait_for_ip lance sudo hors de Runner.run : l'annonce le précède.
        if runner.use_sudo:
            runner._annoncer_sudo()
        try:
            ip = wait_for_ip(args.name, runner.use_sudo, args.ip_timeout)
        except DomaineDisparu:
            return IssueReservation(False, ISSUE_DOMAINE_DISPARU.format(nom=args.name))
        if not ip:
            return IssueReservation(
                False,
                f"délai dépassé : aucun bail pour {args.name} en"
                f" {args.ip_timeout} s, rien n'est réservé",
            )
        en_reservation = True
        return ip_reserve_for(args.name, network_name(args.network), ip, runner)
    except (ReservationInterrompue, KeyboardInterrupt) as exc:
        signal_recu = str(exc) or "SIGINT"
        if en_reservation:
            return IssueReservation(
                False,
                f"interrompu : {signal_recu} reçu pendant la réservation,"
                f" état incertain : virsh net-dumpxml"
                f" {network_name(args.network)}",
            )
        return IssueReservation(
            False, f"interrompu : {signal_recu} reçu, rien n'est réservé"
        )
    except (Exception, SystemExit) as exc:
        return IssueReservation(False, f"échec : {type(exc).__name__}: {exc}")
    finally:
        if precedent is not None:
            signal.signal(signal.SIGTERM, precedent)


def sudo_without_prompt() -> bool:
    """Vrai si sudo accorde root sans mot de passe à un processus détaché.

    Le processus détaché n'a pas de terminal : un sudo qui demande un mot de
    passe y échoue à chaque appel. La sonde tourne dans une nouvelle session,
    sans terminal elle non plus, et « -k » écarte le ticket en cache : un
    ticket lié au terminal n'y est pas visible, et un ticket global peut
    expirer pendant l'attente. Seul un sudoers sans mot de passe la rend
    vraie. Joint à une commande, « -k » n'invalide pas le ticket existant.
    """
    try:
        res = subprocess.run(
            ["sudo", "-n", "-k", "true"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0


def ip_reserve_later(args: argparse.Namespace) -> None:
    """Pose la réservation en arrière-plan, quand la VM aura son bail.

    Sert « --no-wait-ip » : le déploiement rend la main tout de suite, et un
    processus détaché attend le premier bail joignable, puis réserve. C'est ce
    même script, relancé en mode --ip-reservation-only, si bien que la règle
    de réservation n'existe qu'une fois.

    Hors root et sans --no-sudo, le processus n'est lancé que si sudo répond
    sans mot de passe : sinon chacun de ses virsh échoue, il attend en vain
    jusqu'au délai et ne réserve rien, sans que personne ne le voie. La
    commande à lancer soi-même est affichée à la place.

    Sa sortie va, en ajout, dans ip_reservation_log(nom), dont le chemin est
    affiché : le processus y écrit son début, ses commandes et, en dernière
    ligne horodatée, son issue. Un journal impossible à ouvrir ne l'empêche
    pas de partir, sortie perdue ; l'avertissement le dit.
    """
    if not args.no_sudo and os.geteuid() != 0 and not sudo_without_prompt():
        manuel = [
            str(Path(__file__).resolve()),
            "--ip-reservation-only",
            "--name",
            args.name,
            "--network",
            args.network,
        ]
        print(
            "  ⚠ Réservation DHCP non programmée : sudo demande un mot de"
            " passe, qu'un processus détaché ne peut pas saisir.\n"
            "    Une fois la VM démarrée, la poser par :\n"
            f"      {shlex.join(manuel)}"
        )
        return
    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--ip-reservation-only",
        "--name",
        args.name,
        "--network",
        args.network,
        "--ip-timeout",
        str(IP_RESERVE_TIMEOUT),
    ]
    if args.no_sudo:
        cmd.append("--no-sudo")
    journal = ip_reservation_log(args.name)
    try:
        flux = open_user_log(journal)
    except OSError as exc:
        print(f"  ⚠ journal {journal} impossible à ouvrir ({exc}).")
        flux = None
    try:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=flux or subprocess.DEVNULL,
            stderr=subprocess.STDOUT if flux else subprocess.DEVNULL,
            start_new_session=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"  ⚠ réservation DHCP non programmée ({exc}).")
        return
    finally:
        # L'enfant a sa propre copie du descripteur.
        if flux:
            flux.close()
    print(
        "  Réservation DHCP : posée en arrière-plan dès le premier bail"
        f" (au plus {IP_RESERVE_TIMEOUT // 60} min)."
    )
    if flux:
        print(f"    Issue, en dernière ligne de : {journal}")


def ip_release_shell(name: str, virsh: str) -> str:
    """La commande shell qui retire les réservations DHCP du domaine `name`.

    `virsh` : le préfixe de la commande, sudo et URI compris (ex.
    « sudo virsh --connect qemu:///system »). Pour chaque interface du domaine
    branchée sur un réseau libvirt, la réservation de sa MAC est retirée de
    ce réseau, à chaud puis dans la définition, ou dans la définition seule
    quand le réseau est arrêté.

    À lancer AVANT « undefine » : ensuite, plus rien ne dit quelles MAC le
    domaine portait. Sans réservation, ou sans domaine, la commande ne fait
    rien et rend 0 — elle ne bloque jamais la suppression qui la suit.
    """
    q = shlex.quote(name)
    return (
        f"for r in $({virsh} domiflist {q} 2>/dev/null"
        ' | awk \'$2 == "network" {print $3 "/" $5}\'); do'
        f" h=\"<host mac='${{r#*/}}'/>\";"
        f' {virsh} net-update "${{r%/*}}" delete ip-dhcp-host "$h"'
        " --live --config >/dev/null 2>&1"
        f' || {virsh} net-update "${{r%/*}}" delete ip-dhcp-host "$h"'
        " --config >/dev/null 2>&1; done; true"
    )


# Répertoire des journaux que libvirt garde d'un domaine, même après
# « undefine » : « <nom>.log », le journal QEMU, et « <nom>-console.log », la
# console série que virt_install y fait écrire. virtlogd ou logrotate les font
# tourner en « .N » puis « .N.gz ». Lu à chaque appel : un test le déplace.
LIBVIRT_LOG_DIR = "/var/log/libvirt/qemu"
CONSOLE_LOG_SUFFIX = "-console"
_LOG_FORME = re.compile(r"(.+)\.log(?:\.[0-9]{1,2}(?:\.gz)?)?")

# Le shell, joué en root, qui efface les journaux d'UN domaine. $1 : le
# répertoire ; $2 : le nom ; $3 : les domaines encore définis, un par ligne.
# Un nom vide, caché ou qui porte « / » n'efface rien. « a-console.log » est
# à la fois la console du domaine « a » et le journal QEMU du domaine
# « a-console » : il reste en place quand l'autre domaine est défini. Le nom
# est comparé littéralement (entre guillemets dans « case »), jamais en motif.
_LOGS_REMOVE_SH = (
    "d=$1 n=$2 noms=$3; "
    'case $n in ""|.*|*/*) exit 0 ;; esac; '
    'defini() { printf "%s\\n" "$noms" | grep -qxF -- "$1"; }; '
    # Encore listé après undefine : le domaine tourne en transitoire (son
    # destroy a échoué), QEMU écrit toujours dans ses journaux.
    'defini "$n" && exit 0; '
    "journal() { case $1 in "
    '"$2"|"$2".[0-9]|"$2".[0-9].gz|"$2".[0-9][0-9]|"$2".[0-9][0-9].gz)'
    " return 0 ;; esac; return 1; }; "
    'cd "$d" 2>/dev/null || exit 0; '
    "for f in *; do "
    'if journal "$f" "$n.log"; then '
    'case $n in *?-console) defini "${n%-console}" && continue ;; esac; '
    'elif journal "$f" "$n-console.log"; then '
    'defini "$n-console" && continue; '
    "else continue; fi; "
    'rm -f -- "$f"; done; exit 0'
)


def log_owners(filename: str) -> set[str]:
    """Les domaines dont `filename`, nom nu d'un fichier de LIBVIRT_LOG_DIR,
    peut être un journal ; l'ensemble vide pour tout autre fichier.

    « a-console.log » rend {"a-console", "a"} : journal QEMU du premier, ou
    console série du second, le nom seul ne tranche pas. Un nom caché n'a
    aucun propriétaire. Même forme que celle qu'efface logs_remove_shell.
    """
    forme = _LOG_FORME.fullmatch(filename)
    if not forme or filename.startswith("."):
        return set()
    base = forme.group(1)
    proprietaires = {base}
    if base.endswith(CONSOLE_LOG_SUFFIX) and len(base) > len(CONSOLE_LOG_SUFFIX):
        proprietaires.add(base[: -len(CONSOLE_LOG_SUFFIX)])
    return proprietaires


def log_orphans(filenames, domain_names: set[str]) -> list[str]:
    """Ceux de `filenames` qui sont un journal libvirt dont AUCUN propriétaire
    possible n'est dans `domain_names`, les domaines définis. Un fichier
    d'une autre forme n'en est jamais un.

    Un fichier dont le nom porte « <domaine défini>- » en tête ou après un
    « - » reste aussi : les démons d'appoint de libvirt (virtiofsd,
    « <id>-<nom>-<alias>-virtiofsd.log ») écrivent dans le même répertoire
    sous un nom qui embarque celui de la VM, et leur journal est vivant. Le
    journal d'une VM supprimée dont le nom prolonge celui d'une VM définie
    reste donc aussi : l'erreur va du côté qui ne détruit rien."""
    embarques = [
        re.compile(rf"(?:^|-){re.escape(nom)}-") for nom in domain_names if nom
    ]
    return [
        f
        for f in filenames
        if (proprietaires := log_owners(f))
        and not proprietaires & domain_names
        and not any(e.search(f) for e in embarques)
    ]


def logs_remove_shell(name: str, virsh: str, sudo: str = "") -> str:
    """La commande shell qui efface les journaux libvirt du domaine `name`.

    `virsh` : le préfixe qui lit les domaines définis, sudo et URI compris.
    `sudo` : le préfixe, avec son espace, qui donne root à l'effacement
    (LIBVIRT_LOG_DIR appartient à root) ; vide quand la commande tourne déjà
    en root. Efface « <nom>.log », « <nom>-console.log » et leurs rotations,
    rien d'autre ; voir _LOGS_REMOVE_SH.

    À lancer APRÈS un « undefine » réussi, derrière « && » : un undefine
    refusé ou en échec laisse les journaux. Une liste de domaines illisible
    n'efface rien. La commande est un bloc « { …; } » qui rend toujours 0.
    Un nom vide, qui commence par « . » ou qui porte « / » donne « : ».
    """
    if not name or name.startswith(".") or "/" in name:
        return ":"
    return (
        f"{{ _noms=$({virsh} list --all --name 2>/dev/null)"
        f" && {sudo}sh -c {shlex.quote(_LOGS_REMOVE_SH)} sh"
        f' {shlex.quote(LIBVIRT_LOG_DIR)} {shlex.quote(name)} "$_noms"; true; }}'
    )


def orphan_reservations(
    xml: str, domain_names: set[str], domain_macs: set[str]
) -> list[dict[str, str]]:
    """Les réservations IPv4 de `xml` qu'aucun domaine défini ne porte.

    `xml` : la sortie de « virsh net-dumpxml » d'un réseau. `domain_names` :
    les noms de tous les domaines définis ; `domain_macs` : leurs MAC, en
    minuscules. Une réservation est orpheline quand NI sa MAC NI son nom
    n'appartiennent à un domaine : c'est ce que laisse une VM retirée par
    « virsh undefine » hors des chemins de suppression du dépôt. Une
    réservation au nom d'une VM existante sous une autre MAC n'en est pas :
    le prochain déploiement ou --ip-reservation-only la remplace.

    Une réservation sans MAC n'est pas rendue : ce dépôt n'en pose pas, et
    son retrait se désigne par la MAC.
    """
    return [
        h
        for h in dhcp_hosts(xml)
        if h["mac"]
        and h["mac"] not in domain_macs
        and not (h["name"] and h["name"] in domain_names)
    ]


def reservation_delete_shell(network: str, mac: str, active: bool, virsh: str) -> str:
    """La commande shell qui retire la réservation de `mac` dans `network`.

    `virsh` : le préfixe de la commande, sudo et URI compris. Sur un réseau
    actif, le retrait vaut à chaud et dans la définition, avec repli sur la
    définition seule quand le dnsmasq courant ne porte pas la réservation.
    Sur un réseau arrêté, « --live » est refusé : la définition seule. Le
    code rendu est celui de la dernière tentative.
    """
    base = (
        f"{virsh} net-update {shlex.quote(network)} delete ip-dhcp-host"
        f" {shlex.quote(dhcp_host_xml(mac))}"
    )
    if not active:
        return f"{base} --config"
    return f"{base} --live --config || {base} --config"


def ssh_command(user: str, ip: str, has_key: bool) -> str:
    """Commande SSH adaptée : clé -> connexion simple ; mot de passe seul ->
    force le mot de passe pour éviter « Too many authentication failures »."""
    if has_key:
        return f"ssh {user}@{ip}"
    return f"ssh -o IdentitiesOnly=yes -o PreferredAuthentications=password {user}@{ip}"


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    versions_help = "\n".join(
        f"    {distro:<7} {default:<7} (défaut)   versions : " + ", ".join(versions)
        for distro, (versions, default) in DISTROS.items()
    )
    p = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
        epilog="Distros et versions (--distro / --version), specs via "
        "--list-images :\n" + versions_help,
    )
    p.add_argument(
        "image_path",
        type=Path,
        nargs="?",
        default=None,
        help="Chemin de cache de l'image cloud. Optionnel : si absent, il est "
        "déduit de --distro/--version/--codename + --arch dans --image-dir. "
        "Si le fichier existe, il n'est PAS re-téléchargé.",
    )

    g_img = p.add_argument_group("Image")
    g_img.add_argument(
        "--distro",
        default="ubuntu",
        choices=DISTROS,
        help="Distribution : ubuntu, debian ou fedora (défaut : ubuntu).",
    )
    g_img.add_argument(
        "--version",
        default=None,
        help="Version de la distro (défaut : la version par défaut de la "
        "distro). Voir --list-images pour la liste complète.",
    )
    g_img.add_argument(
        "--codename",
        help="Force le nom de code / la release (surcharge --version).",
    )
    g_img.add_argument(
        "--arch",
        default="amd64",
        help="Architecture de l'image (défaut : amd64). amd64/x86_64, "
        "arm64/aarch64 ou s390x, selon la distribution (voir --list-images). "
        "Toute arch différente de l'hôte est ÉMULÉE (TCG, lente).",
    )
    g_img.add_argument(
        "--image-dir",
        type=Path,
        default=DEFAULT_IMAGE_DIR,
        help="Répertoire de cache des images cloud quand image_path est "
        f"omis (défaut : {DEFAULT_IMAGE_DIR}).",
    )
    g_img.add_argument(
        "--verify",
        action="store_true",
        help="Sans effet : la vérification est désormais le DÉFAUT pour "
        "toute distribution qui publie ses sommes. Gardé pour que les "
        "commandes déjà écrites continuent de marcher.",
    )
    g_img.add_argument(
        "--no-verify",
        action="store_true",
        help="Ne vérifie PAS l'image contre les sommes publiées par sa "
        "distribution. À réserver aux essais hors ligne : une image "
        "substituée sur un miroir passerait alors sans un mot.",
    )

    g_vm = p.add_argument_group("VM")
    g_vm.add_argument(
        "--name",
        help="Nom de la VM (virsh). Requis pour déployer ; inutile avec "
        "--download-only.",
    )
    g_vm.add_argument("--hostname", help="Nom d'hôte interne (défaut : --name).")
    g_vm.add_argument(
        "--memory",
        type=int,
        default=None,
        help="RAM en Mo (défaut : minimum requis par la version choisie, "
        "voir --list-images ; au moins 4096 sur s390x, où tout se compile).",
    )
    g_vm.add_argument(
        "--max-memory",
        type=int,
        default=None,
        help="Plafond de RAM en Mo, pour le ballon virtio (défaut : égal à "
        "--memory). Au-dessus de --memory, la VM démarre avec --memory et "
        "peut monter jusqu'à ce plafond sans redémarrer. Pas gratuit : "
        "l'invité réserve ~1,6 %% du plafond pour ses tables de pages.",
    )
    g_vm.add_argument(
        "--hotplug-memory",
        type=int,
        default=None,
        help="RAM la plus haute atteignable VM allumée, en Mo, par un "
        "périphérique virtio-mem (défaut : aucun). Au-dessus de "
        "--max-memory, ou de --memory sans lui, la VM y monte sans "
        "redémarrer ; l'hôte ne réserve rien tant que la mémoire n'est pas "
        "branchée. Invité Linux 5.8 ou plus ; x86_64 (amd64) seulement.",
    )
    g_vm.add_argument(
        "--vcpus", type=int, default=2, help="Nombre de vCPU (défaut : 2)."
    )
    g_vm.add_argument(
        "--disk-size",
        default=None,
        help="Taille du disque virtuel, ex. 120G (défaut : minimum requis "
        "par la version choisie, voir --list-images).",
    )
    g_vm.add_argument(
        "--disk-dir",
        type=Path,
        default=DEFAULT_DISK_DIR,
        help=f"Répertoire du qcow2 de travail (défaut : {DEFAULT_DISK_DIR}).",
    )
    g_vm.add_argument(
        "--seed-dir",
        type=Path,
        default=DEFAULT_IMAGE_DIR,
        help=f"Répertoire du seed.iso (défaut : {DEFAULT_IMAGE_DIR}).",
    )
    g_vm.add_argument(
        "--network",
        default="network=default,model=virtio",
        help="Argument --network de virt-install.",
    )
    g_vm.add_argument(
        "--ip-reservation",
        dest="ip_reservation",
        action="store_true",
        default=True,
        help="Réserve dans le réseau libvirt l'adresse du premier bail de la "
        "VM (MAC -> IP), pour qu'elle la retrouve à chaque démarrage. C'est "
        "le défaut. Retirée quand la VM est supprimée par le menu TODO. Sans "
        "objet hors d'un réseau libvirt.",
    )
    g_vm.add_argument(
        "--no-ip-reservation",
        dest="ip_reservation",
        action="store_false",
        help="Ne pose aucune réservation DHCP sur l'hôte.",
    )
    g_vm.add_argument(
        "--ip-reservation-only",
        action="store_true",
        help="Pose seulement la réservation DHCP de la VM --name, déjà "
        "définie, d'après son bail (attendu au plus --ip-timeout s), puis "
        "quitte. Sert aussi aux VM déployées avant l'option.",
    )
    g_vm.add_argument(
        "--graphics",
        default="none",
        help="Argument --graphics (défaut : none).",
    )
    g_vm.add_argument(
        "--desktop",
        action="store_true",
        help="VM graphique : écran virtio-gpu servi en VNC sur 127.0.0.1 "
        "(tunnel SSH), là où l'architecture le permet ; sur Debian, image "
        "« generic » au noyau capable d'afficher. Les paquets du bureau sont "
        "posés par la commande d'installation, pas ici.",
    )
    g_vm.add_argument(
        "--vm-tools",
        default="",
        help="Clés des outils que la commande d'installation va poser, "
        "séparées par des virgules. Ils ne sont PAS installés ici : la liste "
        "ne sert qu'au guide de connexion, qui les annonce et donne les "
        "quelques commandes dont on a besoin en entrant.",
    )
    g_vm.add_argument(
        "--gpu",
        choices=("auto", "on", "off"),
        default="auto",
        help="Accélération 3D par le GPU de l'hôte : auto (défaut, activée "
        "si un /dev/dri/renderD* existe), on (forcer), off (rendu logiciel).",
    )
    g_vm.add_argument(
        "--gpu-node",
        default="",
        help="Nœud de rendu à utiliser (défaut : le premier trouvé). Utile "
        "sur un hôte à plusieurs cartes.",
    )
    g_vm.add_argument(
        "--usb-hostdev",
        action="append",
        default=[],
        type=usb_selector,
        metavar="VID:PID|BUS.DEV",
        help="Périphérique USB de l'hôte passé à la VM (répétable), ex. "
        "0fd9:0080 pour un Stream Deck. Absent de l'hôte : ignoré avec un "
        "avertissement, la VM est créée quand même. Plusieurs identiques "
        "branchés : chacun est épinglé par bus.dev. La VM démarre aussi "
        "quand il est débranché (startupPolicy=optional).",
    )
    g_vm.add_argument(
        "--spice-usbredir",
        action="store_true",
        help="Ajoute un affichage SPICE AVANT le VNC, avec ses emplacements "
        "de redirection USB : virt-viewer, qui ouvre le premier affichage, "
        "offre alors son menu « USB device selection ». VM graphique x86_64 "
        "seulement ; le VNC reste pour les tunnels SSH.",
    )
    g_vm.add_argument("--osinfo", help="Force la valeur --osinfo (sinon déduite).")
    g_vm.add_argument(
        "--attach-console",
        action="store_true",
        help="Attache la console série (sinon --noautoconsole).",
    )
    g_vm.add_argument(
        "--bios",
        action="store_true",
        help="Force l'amorçage BIOS hérité au lieu d'UEFI. UEFI est le "
        "défaut, sauf pour les distributions dont la chaîne UEFI ne démarre "
        "pas (Fedora), où le BIOS est retenu d'office.",
    )

    g_cloud = p.add_argument_group("cloud-init")
    g_cloud.add_argument(
        "--user",
        default="erplibre",
        help="Utilisateur créé (défaut : erplibre).",
    )
    g_cloud.add_argument(
        "--password", help="Mot de passe en clair (déconseillé : visible)."
    )
    g_cloud.add_argument(
        "--ask-password",
        action="store_true",
        help="Demande le mot de passe de façon interactive (sûr).",
    )
    g_cloud.add_argument(
        "--password-hash",
        help="Empreinte $6$... déjà calculée (openssl passwd -6).",
    )
    g_cloud.add_argument(
        "--ssh-key",
        action="append",
        default=[],
        metavar="FICHIER",
        help="Fichier de clé publique SSH à injecter (répétable).",
    )
    g_cloud.add_argument(
        "--locale",
        default="fr_CA.UTF-8",
        help="Locale (défaut : fr_CA.UTF-8).",
    )
    g_cloud.add_argument(
        "--apt-mirror",
        metavar="URI",
        help=(
            "Miroir apt unique (Ubuntu). Par défaut, cloud-init essaie dans"
            " l'ordre les miroirs les plus rapides mesurés puis le dépôt"
            " officiel."
        ),
    )
    g_cloud.add_argument(
        "--timezone",
        default=host_timezone(),
        metavar="ZONE",
        help=(
            "Fuseau horaire de la VM, au format zoneinfo "
            f"(défaut : celui de l'hôte, {host_timezone()})."
        ),
    )
    g_cloud.add_argument(
        "--keyboard-layout",
        default="ca",
        help="Disposition clavier (défaut : ca).",
    )
    g_cloud.add_argument(
        "--keyboard-variant",
        default="multix",
        help="Variante clavier (défaut : multix).",
    )
    g_cloud.add_argument(
        "--package",
        action="append",
        default=[],
        metavar="PKG",
        help="Paquet APT additionnel (répétable).",
    )
    g_cloud.add_argument(
        "--no-upgrade",
        action="store_true",
        help="N'exécute pas package_upgrade au premier boot.",
    )
    g_cloud.add_argument(
        "--lang",
        choices=("fr", "en"),
        default="fr",
        help="Langue du guide affiché à la connexion SSH (défaut : fr). "
        "todo.py passe la langue de son menu.",
    )
    g_cloud.add_argument(
        "--erplibre-dir",
        default="",
        metavar="CHEMIN",
        help="Racine d'ERPLibre dans la VM (~/git/erplibre en dev, "
        "/opt/erplibre en prod). Ajoute la section ERPLibre au guide de "
        "connexion. Vide, elle est omise : une VM déployée sans installation "
        "n'annonce pas un dépôt et un service qui n'existent pas.",
    )
    g_cloud.add_argument(
        "--erplibre-make",
        default="",
        metavar="CIBLE",
        help="Cible make qui a installé la VM (ex. install_odoo_18), reprise "
        "dans le guide pour la mettre à jour. Vide : le guide s'arrête à "
        "« git pull » plutôt que d'annoncer une cible qui n'est pas la bonne.",
    )
    g_cloud.add_argument(
        "--git-name",
        default="",
        help="Nom pour le ~/.gitconfig de la VM (défaut : celui de l'hôte).",
    )
    g_cloud.add_argument(
        "--git-email",
        default="",
        help="Courriel pour le ~/.gitconfig de la VM (défaut : l'hôte).",
    )
    g_cloud.add_argument(
        "--no-git-identity",
        action="store_true",
        help="N'injecte pas l'identité git de l'hôte (user.name, user.email, "
        "core.editor) dans le ~/.gitconfig de la VM.",
    )
    g_cloud.add_argument(
        "--cache-ca",
        default="",
        help="Chemin, SUR L'HÔTE, du certificat de l'autorité du cache de "
        "téléchargement (erplibre_go_qemu_cache). Fourni, la VM approuve "
        "cette autorité dès son premier démarrage et ses téléchargements "
        "passent par le cache. Absent, rien n'est posé.",
    )
    g_cloud.add_argument(
        "--offline",
        action="store_true",
        help="La VM est déployée l'amont du cache coupé : ce qu'aucun cache ne "
        "peut rejouer y est désactivé, l'audit de npm d'abord. Sans effet "
        "sans --cache-ca.",
    )
    g_cloud.add_argument(
        "--cache-bypass",
        action="store_true",
        help="Soustrait CETTE VM au cache de téléchargement : une exception "
        "par adresse MAC est posée sur l'hôte avant la création, et la VM "
        "télécharge en direct. Sans cela, retirer --cache-ca ne suffit pas — "
        "le détournement est transparent et la VM échouerait sur un "
        "certificat inconnu.",
    )
    g_cloud.add_argument(
        "--keep-lease",
        dest="keep_lease",
        action="store_true",
        default=True,
        help="L'invité garde son bail DHCP à l'arrêt : systemd-networkd "
        "n'envoie plus de DHCPRELEASE, et le serveur offre la même adresse au "
        "démarrage suivant. C'est le défaut. Sans effet sous NetworkManager, "
        "qui ne relâche pas son bail à l'arrêt.",
    )
    g_cloud.add_argument(
        "--no-keep-lease",
        dest="keep_lease",
        action="store_false",
        help="Laisse l'invité relâcher son bail à l'arrêt, comme son image.",
    )
    g_cloud.add_argument(
        "--apt-update",
        action="store_true",
        help="Exécute « apt update » au 1er boot (package_update). Désactivé "
        "par défaut : évite que cloud-init se bloque sur un miroir lent/"
        "injoignable (SSH est déjà présent dans les images cloud).",
    )

    g_run = p.add_argument_group("Exécution")
    g_run.add_argument(
        "--no-sudo",
        action="store_true",
        help="N'utilise pas sudo pour les étapes privilégiées.",
    )
    g_run.add_argument(
        "--force",
        action="store_true",
        help=(
            "Écrase le qcow2 de travail existant. Un disque présent avant"
            " le lancement n'est jamais retiré après un échec ; un domaine libvirt existant est refusé, même avec --force, dès que virsh peut le lire (jeton sudo ou groupe libvirt)."
        ),
    )
    g_run.add_argument(
        "--no-preflight",
        action="store_true",
        help=(
            "N'essaie pas, avant de télécharger quoi que ce soit, de démarrer"
            " un domaine jetable avec les réglages d'amorçage de la VM. Ce"
            " préflight prouve en quelques secondes que libvirt accepte le"
            " firmware UEFI retenu."
        ),
    )
    g_run.add_argument(
        "--min-free-disk",
        type=float,
        default=None,
        metavar="GIO",
        help=(
            "Espace libre exigé, en Gio, sur le système de fichiers de"
            " --disk-dir avant de créer le disque (défaut :"
            f" ${MIN_FREE_ENV}, sinon {MIN_FREE_DEFAULT_GIB:g}). 0 désactive."
        ),
    )
    g_run.add_argument(
        "--no-wait-ip",
        action="store_true",
        help="N'attend pas l'attribution de l'IP à la fin.",
    )
    g_run.add_argument(
        "--ip-timeout",
        type=int,
        default=90,
        metavar="SEC",
        help="Délai max d'attente de l'IP DHCP (défaut : 90 s).",
    )
    g_run.add_argument(
        "--dry-run",
        action="store_true",
        help="Affiche les commandes et le user-data sans rien exécuter.",
    )
    g_run.add_argument(
        "--download-only",
        action="store_true",
        help="Télécharge (et vérifie si --verify) l'image cloud puis quitte, "
        "sans créer de VM. --name n'est pas requis.",
    )
    g_run.add_argument(
        "-y",
        "--assume-yes",
        action="store_true",
        help="Accepte automatiquement l'installation des dépendances manquantes.",
    )
    g_run.add_argument(
        "--no-install-deps",
        action="store_true",
        help="N'installe jamais les dépendances manquantes (échoue si absentes).",
    )
    g_run.add_argument(
        "--setup-host",
        action="store_true",
        help="Prépare l'hôte (paquets QEMU/libvirt, démon, groupe libvirt, "
        "réseau default) puis quitte. Ne déploie aucune VM.",
    )
    g_run.add_argument(
        "--reboot-if-needed",
        action="store_true",
        help="Avec --setup-host : PROPOSE un redémarrage si le noyau a été "
        "mis à jour depuis le démarrage (sinon libvirt ne peut pas créer "
        "virbr0). La question est posée sur /dev/tty et vaut non par défaut.",
    )
    g_run.add_argument(
        "--assume-yes-reboot",
        action="store_true",
        help="Redémarre sans poser la question. Réservé à une provision "
        "sans personne devant l'écran ; --assume-yes ne l'implique pas.",
    )
    g_run.add_argument(
        "--force-reinstall",
        action="store_true",
        help="Avec --setup-host : réinstalle TOUS les paquets QEMU/libvirt, "
        "même présents. Répare une installation interrompue que la "
        "détection, fondée sur la présence des binaires, croit complète.",
    )
    g_run.add_argument(
        "--list-images",
        action="store_true",
        help="Liste les distros/versions disponibles et leurs specs, puis quitte.",
    )
    return p


def resolve_password(args: argparse.Namespace) -> str | None:
    if args.password_hash:
        return args.password_hash
    if args.ask_password:
        pw = getpass.getpass("Mot de passe pour l'utilisateur : ")
        if pw != getpass.getpass("Confirmer : "):
            sys.exit("Les mots de passe ne correspondent pas.")
        return hash_password(pw)
    if args.password:
        return hash_password(args.password)
    return None


def load_ssh_keys(paths: list[str]) -> list[str]:
    keys: list[str] = []
    for path in paths:
        p = Path(path).expanduser()
        if not p.exists():
            sys.exit(f"Clé SSH introuvable : {p}")
        keys.append(p.read_text().strip())
    return keys


def main() -> None:
    # Sortie ligne par ligne même quand stdout est un tube (menu todo) : sinon
    # les en-têtes restent bufferisés et le déploiement paraît « gelé ».
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except (AttributeError, ValueError):
        pass

    parser = build_parser()
    args = parser.parse_args()
    if args.force_reinstall and not args.setup_host:
        # Un déploiement n'installe que ce qui manque : ignorer l'option en
        # silence laisserait croire que la réinstallation a eu lieu.
        parser.error("--force-reinstall exige --setup-host")

    if args.list_images:
        list_images()
        return

    # Préparation de l'hôte : aucune image, aucune distro cible, aucun --name.
    # Traité AVANT la résolution de version/image pour rester utilisable seul.
    if args.setup_host:
        setup_host(
            Runner(
                use_sudo=not args.no_sudo and os.geteuid() != 0,
                dry_run=args.dry_run,
            ),
            args.assume_yes,
            args.no_install_deps,
            args.reboot_if_needed,
            args.assume_yes_reboot,
            args.force_reinstall,
        )
        return

    # Réservation seule d'une VM existante : ni image ni distro, seulement le
    # bail que libvirt connaît.
    if args.ip_reservation_only:
        if not args.name:
            sys.exit("Erreur : --ip-reservation-only demande --name.")
        runner = Runner(
            use_sudo=not args.no_sudo and os.geteuid() != 0,
            dry_run=args.dry_run,
            raisons=sudo_lignes_reservation,
        )
        # Sortie ligne à ligne : redirigée vers le journal, elle serait
        # sinon tamponnée, et stdout comme stderr y arrivent dans l'ordre.
        for flux in (sys.stdout, sys.stderr):
            with contextlib.suppress(AttributeError, ValueError):
                flux.reconfigure(line_buffering=True)
        print(
            f"{horodatage()} début : attente du premier bail de {args.name}"
            f" (au plus {args.ip_timeout} s, réseau"
            f" {network_name(args.network) or '-'})"
        )
        issue = reservation_only(args, runner)
        # La dernière ligne de chaque passage, celle que le menu relit.
        print(f"{horodatage()} {issue.texte}", flush=True)
        sys.exit(0 if issue else 1)

    versions, default_version = DISTROS[args.distro]
    if args.version is None:
        args.version = default_version
    if args.version not in versions:
        sys.exit(
            f"Version {args.version!r} inconnue pour {args.distro}. "
            f"Choix : {', '.join(versions)} (voir --list-images)."
        )
    # Certaines architectures ne sont publiées que par une partie des distros
    # (voir ARCH_DISTRO_SUPPORT) : on valide tôt plutôt qu'échouer au download.
    supported = ARCH_DISTRO_SUPPORT.get(args.arch)
    if supported is not None and args.distro not in supported:
        sys.exit(
            f"Architecture {args.arch} indisponible pour {args.distro!r} : "
            f"images cloud publiées seulement pour {', '.join(supported)}."
        )
    # Arch s390x n'a pas d'amont : sans EL_ARCH_S390X_BASE, main() s'arrête
    # ici, avant toute création de disque ou de VM.
    refus_arch = arch_s390x_refusal(args.distro, args.arch)
    if refus_arch:
        sys.exit(refus_arch)
    # Toutes les versions d'une distro ne sont pas publiées sur toutes les
    # architectures : le dire ici plutôt que d'échouer au téléchargement.
    ok_versions = arch_versions(args.distro, args.arch, versions)
    if args.version not in ok_versions:
        sys.exit(
            f"{args.distro} {args.version} n'est pas publié en {args.arch}.\n"
            f"  Versions disponibles : {', '.join(ok_versions) or 'aucune'}."
        )
    # Refusé avant toute image téléchargée : l'option ne changerait rien à la
    # VM, et le dire après une heure d'installation ne sert plus.
    refus_usb = usb_refusal(args)
    if refus_usb:
        sys.exit(refus_usb)
    code, default_osinfo, min_ram, min_disk = versions[args.version]
    if args.codename:
        code = args.codename
    osinfo = args.osinfo or default_osinfo
    # Dimensionnement par défaut = minimum requis par la version (libosinfo),
    # relevé sur s390x par default_ram.
    if args.memory is None:
        args.memory = default_ram(args.arch, min_ram)
    # Vérifié une fois --memory résolu : sans lui, c'est le minimum du
    # catalogue qui fait foi. currentMemory au-dessus de memory est refusé
    # par libvirt, autant le dire avant de télécharger quoi que ce soit.
    if args.max_memory is not None and args.max_memory < args.memory:
        parser.error(
            f"--max-memory ({args.max_memory}) doit être >= --memory ({args.memory})."
        )
    # Mêmes raisons, pour virtio-mem : x86_64 seulement (seule machine
    # vérifiée), et au-dessus de la RAM de démarrage, sans quoi il n'ajoute
    # rien.
    if args.hotplug_memory is not None:
        if args.arch not in ("amd64", "x86_64"):
            parser.error("--hotplug-memory : x86_64 (amd64) seulement.")
        boot = max(args.memory, args.max_memory or 0)
        if args.hotplug_memory < boot:
            parser.error(
                f"--hotplug-memory ({args.hotplug_memory}) doit être >="
                f" {boot} (--memory, ou --max-memory s'il est donné)."
            )
    if args.disk_size is None:
        args.disk_size = min_disk
    # Un nombre nu (« 30 ») serait pris pour des OCTETS par qemu-img et ferait
    # échouer le resize : on suppose des Go par défaut (« 30 » -> « 30G »).
    if re.fullmatch(r"\d+", str(args.disk_size)):
        args.disk_size = f"{args.disk_size}G"
    full_kernel = wants_full_kernel(args)
    urls = image_candidates(
        args.distro,
        code,
        args.arch,
        args.version,
        args.dry_run,
        full_kernel,
    )
    url = urls[0]
    # PAR DÉFAUT, et pour toute distribution qui publie ses sommes. C'était
    # un drapeau, et réservé à Ubuntu : les huit autres images arrivaient
    # sans que rien ne les vérifie, alors que leurs éditeurs publient tous
    # une somme à côté. Le coût est une lecture du fichier téléchargé ; le
    # risque couvert est une image substituée sur un miroir.
    do_verify = not args.no_verify and args.distro in SUMS_SOURCE
    if not args.no_verify and not do_verify:
        print(f"  Note : aucune somme publiée n'est lisible d'ici pour {args.distro}.")

    # Chemin de l'image : déduit automatiquement si non fourni.
    if args.image_path is None:
        args.image_path = args.image_dir / default_image_name(
            args.distro, code, args.arch, args.version, full_kernel
        )

    runner = Runner(
        use_sudo=not args.no_sudo and os.geteuid() != 0, dry_run=args.dry_run
    )

    # -- Mode téléchargement seul : aucun outil ni VM requis. --------------
    if args.download_only:
        print(
            f"\n== Téléchargement image cloud "
            f"({args.distro} {args.version} / {code}) =="
        )
        print(f"  Destination : {args.image_path}")
        image_depot = Depot(args.image_path.parent, runner)
        with verrou_image(args.image_path, args.dry_run):
            frais = not image_en_cache(args.image_path)
            download_image(
                urls,
                args.image_path,
                args.dry_run,
                runner=runner,
                depot=image_depot,
            )
            verify_pinned_sha256(
                args.distro, args.image_path, args.dry_run, tuple(urls)
            )
            if do_verify:
                verify_sha256(
                    url,
                    args.image_path,
                    args.dry_run,
                    args.distro,
                    tuple(urls),
                    runner=runner,
                    frais=frais,
                    depot=image_depot,
                )
        print("\nTerminé (téléchargement seul).")
        return

    # -- Déploiement complet -----------------------------------------------
    if not args.name:
        sys.exit(
            "Erreur : --name est requis pour déployer une VM "
            "(ou utilisez --download-only)."
        )
    # Un nom d'hôte ne connaît que lettres, chiffres et tirets : le souligné
    # y est refusé, et la VM garde alors le nom générique de son image sans que
    # rien d'autre qu'un avertissement de cloud-init ne le dise. Le nom de
    # DOMAINE, lui, peut le porter — les deux ne se ressemblent qu'en général.
    args.hostname = args.hostname or hostname_valide(args.name)
    demande_bios = args.bios
    args.bios = amorcage_bios(args.distro, args.bios)
    if demande_bios and not args.bios:
        print(
            f"\n  --bios ignoré : l'image {args.distro} n'a pas de secteur"
            " d'amorçage BIOS. Forcé, elle se déclarerait « running » avec"
            " une console muette."
        )

    disk = args.disk_dir / f"{args.name}.qcow2"
    seed = args.seed_dir / f"{args.name}-seed.iso"

    # Avant l'invite du mot de passe, les paquets, le téléchargement et toute
    # écriture de disque. À blanc, le refus s'affiche sans arrêter : l'aperçu
    # reste complet.
    refus_espace = disk_space_refusal(
        args.disk_dir,
        min_free_gib(args.min_free_disk),
        runner,
        octets_recuperes(disk, args.force),
    )
    if refus_espace and args.dry_run:
        print(f"\n  [dry-run] {refus_espace}")
    elif refus_espace:
        sys.exit(refus_espace)

    pw_hash = resolve_password(args)
    ssh_keys = load_ssh_keys(args.ssh_key)
    if not pw_hash and not ssh_keys:
        print(
            "ATTENTION : ni mot de passe ni clé SSH -> connexion impossible à la VM.\n"
            "            Ajoutez --ssh-key, --ask-password ou --password-hash.\n",
            file=sys.stderr,
        )

    if not args.dry_run:
        ensure_tools(runner, args.assume_yes, args.no_install_deps)
        # Émulation requise si l'arch diffère de l'hôte : installe l'émulateur
        # QEMU système adéquat (+ firmware UEFI pour arm64) et prévient de la
        # lenteur.
        if args.arch in EMULATOR_BINARY and args.arch != host_arch():
            ensure_emulator(args.arch, runner, args.assume_yes, args.no_install_deps)
            print(
                f"  Note : {args.arch} est ÉMULÉ (TCG) sur cet hôte "
                f"({host_arch()}) — le boot et l'installation seront "
                "nettement plus lents que l'architecture native."
            )

    # Avant toute écriture de disque, même avec --force : virt-install
    # refuserait ce nom de toute façon, une fois le disque du domaine écrasé.
    # Un état inconnu (libvirt injoignable) ne bloque pas.
    if not args.dry_run and domaine_present(args.name, runner.libvirt_sudo) is True:
        sys.exit(
            f"Le domaine « {args.name} » existe déjà : son disque n'est pas"
            f" écrasé.\n  virsh undefine {args.name} (puis --force) pour le"
            " remplacer."
        )

    # Calculé ici, une fois : la sonde de firmware et virt-install reçoivent
    # le même --osinfo, qui fixe le type de machine, donc le firmware retenu.
    resolved_osinfo = osinfo_arg(osinfo, args.distro)
    # Avant tout téléchargement et toute écriture de disque : un firmware que
    # libvirt refuse ne laisse alors rien derrière lui.
    if not args.dry_run:
        preflight_firmware(args, resolved_osinfo, runner)

    # Un Depot par répertoire, décidé APRÈS ensure_tools : la voie volume
    # demande virsh. Le seed et le cache partagent d'ordinaire le même
    # répertoire, et le même pool.
    image_depot = Depot(args.image_path.parent, runner)
    disk_depot = Depot(args.disk_dir, runner)
    seed_depot = Depot(args.seed_dir, runner)

    # Du premier fichier écrit jusqu'à virt-install : un échec retire ce que
    # ce lancement a créé. Le suivi de l'installateur reste dehors, le
    # domaine existe alors.
    with Defaire(args.name, runner) as defaire:
        installer: tuple[Path, Path] | None = None
        if uses_installer(args.distro, args.arch):
            # Voie debian-installer : aucune image cloud n'existe pour cette
            # combinaison, on télécharge l'installateur et on part d'un disque nu.
            cache = args.image_path.parent
            kernel = cache / f"debian-{args.version}-s390x-kernel"
            initrd_src = cache / f"debian-{args.version}-s390x-initrd.gz"
            initrd = cache / f"{args.name}-initrd.gz"
            # Le dimensionnement du catalogue vient des images cloud, où le
            # système est DÉJÀ installé. debian-installer, lui, déplie un système
            # de fichiers complet en mémoire avant d'écrire quoi que ce soit :
            # 1024 Mio est le plancher annoncé par Debian, sans marge, et un
            # manque de mémoire s'y manifeste par un écran figé sans message.
            # On relève le plancher, en le disant — un réglage explicite plus haut
            # n'est jamais abaissé.
            if args.memory < INSTALLER_MIN_RAM:
                print(
                    f"  Mémoire portée à {INSTALLER_MIN_RAM} Mio pour"
                    f" l'installateur (catalogue : {args.memory})."
                )
                args.memory = INSTALLER_MIN_RAM
            print(f"\n== 1/5 Installateur Debian {args.version} ({code}) s390x ==")
            for fichier, cible in (
                ("kernel.debian", kernel),
                ("initrd.debian", initrd_src),
            ):
                with verrou_image(cible, args.dry_run):
                    download_image(
                        [INSTALLER_URL.format(code=code, fichier=fichier)],
                        cible,
                        args.dry_run,
                        runner=runner,
                        depot=image_depot,
                    )

            print(f"\n== 2-3/5 Disque vierge {disk} ({args.disk_size}) ==")
            defaire.noter(disk)
            create_blank_disk(
                disk, args.disk_size, runner, args.force, depot=disk_depot
            )

            print(f"\n== 4/5 Preseed embarqué dans l'initrd ==")
            static = static_net_plan(
                network_name(args.network), runner.probe_sudo, args.name
            )
            if static:
                print(
                    f"  Adresse fixe retenue : {static['ip']}"
                    f" (passerelle {static['gateway']})"
                )
            else:
                print(
                    "  ⚠ Aucune adresse fixe déterminée : netcfg-static posera"
                    " la question à l'écran et l'installation s'arrêtera."
                )
            # Les fichiers que le late_command copie vers /target voyagent dans
            # l'initrd : sans eux, ses « cp » échouent en silence (« || true »).
            defaire.noter(initrd)
            build_installer_initrd(
                build_preseed(args, pw_hash, ssh_keys, static),
                initrd_src,
                initrd,
                runner,
                guide=guide_files(args) + installer_cache_files(args),
                depot=image_depot,
            )
            installer = (kernel, initrd)
        else:
            print(f"\n== 1/5 Image cloud ({args.distro} {args.version} / {code}) ==")
            with verrou_image(args.image_path, args.dry_run):
                frais = not image_en_cache(args.image_path)
                download_image(
                    urls,
                    args.image_path,
                    args.dry_run,
                    runner=runner,
                    depot=image_depot,
                )
                verify_pinned_sha256(
                    args.distro, args.image_path, args.dry_run, tuple(urls)
                )
                if do_verify:
                    verify_sha256(
                        url,
                        args.image_path,
                        args.dry_run,
                        args.distro,
                        tuple(urls),
                        runner=runner,
                        frais=frais,
                        depot=image_depot,
                    )

                print(f"\n== 2-3/5 Disque de travail {disk} ({args.disk_size}) ==")
                # Sous le verrou : la copie lit l'image que la vérification
                # d'un autre déploiement pourrait retirer.
                defaire.noter(disk)
                prepare_disk(
                    args.image_path,
                    disk,
                    args.disk_size,
                    runner,
                    args.force,
                    depot=disk_depot,
                )

            print(f"\n== 4/5 Seed cloud-init {seed} ==")
            cloud_cfg = build_cloud_config(args, pw_hash, ssh_keys)
            defaire.noter(seed)
            build_seed(
                cloud_cfg,
                args.hostname,
                seed,
                runner,
                network_config_for(args.distro),
                depot=seed_depot,
            )

        print(f"\n== 5/5 virt-install (--osinfo {resolved_osinfo}) ==")
        ensure_network(network_name(args.network), runner)
        # Avant la création, et non après : la VM télécharge dès cloud-init.
        # Une famille sans magasin de certificats ne peut pas apprendre
        # l'autorité du cache : on l'en SOUSTRAIT plutôt que de la laisser buter
        # sur un certificat inconnu à chaque téléchargement. Décidé ici et non
        # demandé à l'opérateur — c'est le catalogue qui sait.
        #
        # JAMAIS HORS LIGNE, et c'est la même raison que sur la voie Proxmox :
        # l'amont est alors coupé et le magasin est la SEULE source. Soustraire
        # la VM ne la ferait pas télécharger en direct — cela ne lui laisserait
        # RIEN. Les deux issues échouent pour une distribution sans magasin de
        # certificats : exceptée, elle n'a plus de source ; interceptée, elle bute
        # sur un certificat qu'elle ne reconnaît pas. Le dire AVANT vaut mieux
        # qu'une heure d'installation pour y arriver.
        sans_magasin = cache_sans_autorite(getattr(args, "distro", ""))
        if sans_magasin and getattr(args, "offline", False):
            print(
                f"\n  ⚠ {args.distro} n'a pas de magasin de certificats, et"
                " l'amont du cache est coupé."
                "\n    Aucune source ne lui reste : l'exception la priverait du"
                " magasin, et sans elle"
                "\n    chaque téléchargement bute sur un certificat inconnu."
            )
        elif sans_magasin and not getattr(args, "cache_bypass", False):
            args.cache_bypass = True
            print(
                f"\n  {args.distro} n'a pas de magasin de certificats :"
                " la VM est soustraite au cache et téléchargera en direct."
            )
        cache_bypass_apply(args, runner)
        # Un démarrage UEFI raté laisse le nvram sans domaine : il part avec
        # le disque et le seed, s'il n'existait pas avant.
        if "--boot" in amorcage_args(args.arch, args.bios, False):
            for modele in NVRAM_DOMAINE:
                defaire.noter(Path(modele.format(nom=args.name)))
        virt_install(args, disk, seed, resolved_osinfo, runner, installer)
    if installer:
        watch_and_restart(args.name, runner)

    has_key = bool(ssh_keys)
    print("\nTerminé. Suivi :")
    print("  virsh list --all")
    print(f"  virsh console {args.name}   # Ctrl+] pour quitter")

    # La réservation suit l'adresse d'un BAIL : l'installateur Debian pose
    # une adresse fixe et n'en prend aucun.
    reserver = args.ip_reservation and not installer
    if args.dry_run:
        print("\n  Connexion SSH (IP attribuée au 1er boot) :")
        print(f"    {ssh_command(args.user, '<IP>', has_key)}")
        if reserver and network_name(args.network):
            print(
                "  Réservation DHCP : posée au premier bail, dans le réseau"
                f" « {network_name(args.network)} »."
            )
        return
    if args.no_wait_ip:
        print(f"\n  Récupérer l'IP : virsh domifaddr {args.name} --source lease")
        if reserver and network_name(args.network):
            ip_reserve_later(args)
        return

    print(f"\n  Attente de l'IP (bail DHCP, max {args.ip_timeout} s)…")
    try:
        ip = wait_for_ip(args.name, runner.libvirt_sudo, args.ip_timeout)
    except DomaineDisparu:
        print(f"  {args.name} n'existe plus : attente de l'IP arrêtée.")
        return
    if ip and reserver:
        ip_reserve_for(args.name, network_name(args.network), ip, runner)
    if ip:
        print(f"  IP : {ip}")
        print("  Connexion SSH :")
        print(f"    {ssh_command(args.user, ip, has_key)}")
    else:
        print("  IP non obtenue dans le délai (cloud-init encore en cours ?).")
        print(f"  Réessayez : virsh domifaddr {args.name} --source lease")


if __name__ == "__main__":
    main()
