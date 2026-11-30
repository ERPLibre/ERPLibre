#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La clé USB ERPLibre installe-t-elle une machine sans réseau ?

Une commande pour tout le chemin d'une clé : l'ISO ERPLibre (donnée, prise
au catalogue, ou construite par build_iso.py), le paquet hors ligne du
profil (donné, pris au catalogue, ou fabriqué par offline_payload.py),
l'ISO dérivée qui les réunit comme le menu Clé USB du TODO la fabrique
(system_usb.plan_remaster), puis une machine QEMU/KVM qui démarre cette
clé et s'installe toute seule, et enfin la cible, jugée deux fois.

LA MACHINE D'INSTALLATION

UEFI (OVMF), la clé en usb-storage sur un contrôleur xhci, en lecture
seule, le disque cible en virtio. Le noyau et l'initramfs du live sont
passés directement, avec la ligne de l'entrée par défaut de la clé
(ligne_noyau) : support trouvé par l'UUID de l'ISO, live copié en mémoire,
console série, réponses « erplibre.answers=b64:… ». Sans réseau
(« -nic none ») par défaut ; « --online » donne le réseau « user » de QEMU
et installe depuis les miroirs, la clé étant alors l'ISO telle quelle.

Le verdict de l'installation est la ligne « __ERPLIBRE_EXIT__ <code> » de
la console série. Le motif exige la fin de ligne : une lecture qui tombe
entre le « 2 » et le « 8 » d'un 28 rendrait sinon 2.

LA CIBLE, JUGÉE DEUX FOIS

1. Éteinte, en lecture seule et sans root : le qcow2 est exposé en image
   brute par qemu-storage-daemon (export FUSE, writable=off), la table de
   partitions lue par sfdisk, la racine ext4 par debugfs à son décalage.
   Rien n'y est monté. Contrôles : aucune ancre ni autorité du paquet dans
   les faisceaux (fonctions du live, erplibre_offline), ni npmrc de
   l'étape, ni variable de mandataire, ni file:// ou adresse locale dans
   pacman.conf et la liste de miroirs ; le mot de passe d'essai et la
   valeur base64 des réponses absents de TOUT le disque, lu là où le
   qcow2 porte des données (qemu-img map).
2. Démarrée seule, sans réseau, par son propre chargeur (OVMF puis
   systemd-boot) : une connexion série naît du crédential systemd
   « getty.ttys.serial » passé en SMBIOS (type 11), la ligne du noyau de
   la cible n'ayant pas de console série. Contrôles :
   « systemctl is-system-running » rend running, aucune unité en échec,
   gdm actif, rien de l'autorité dans « trust list » ; pour odoo18, Odoo
   répond sur 127.0.0.1:8069 et annonce sa version ; pour home,
   l'extension ERPLibre Home est posée et activée.

SCÉNARIOS

« --rtc-offset-days N » recule l'horloge matérielle de la machine
d'installation : un avis d'horloge (clock-from-payload ou clock-from-iso)
est alors EXIGÉ, alors qu'il est refusé sans recul. « --expect-refusal »
répond un autre profil ERPLibre que celui du paquet : le live doit refuser
avant tout effacement (code 28, profile-mismatch), et le disque cible,
marqué de 0x5a sur son premier Mio, ne doit porter rien d'autre que ce
marqué intact.

CE QU'IL CRÉE, ET COMMENT IL LE DÉFAIT

Tout vit sous un dossier de course,
~/.erplibre/longtest/archiso-usb-<horodatage>/, nommé au rapport AVANT
d'être créé, avec chaque processus lancé (QEMU, qemu-storage-daemon). Une
ISO ou un paquet construit ici reste dans le dossier de course et n'entre
jamais dans le catalogue (~/.erplibre/iso et ses paquets hors ligne), que
la course ne fait que LIRE. Une exception, celle de toute construction
par build_iso.py : en mode conteneur, son défaut, « --build-iso » remplit
le cache pacman partagé (~/.erplibre/iso/pkgcache) et peut construire
l'image de construction du jour, en retirant les étiquettes plus
anciennes. Ce sont des caches réutilisés d'une construction à l'autre,
non des produits de la course : ils vivent hors du dossier de course et
« --detruire » n'y touche pas. Un cache propre à la course
retéléchargerait tous les paquets, et une construction interrompue y
laisserait des fichiers aux UID du conteneur, que le compte ne peut pas
effacer.

En fin de course, disques, clé dérivée et extraits partent (sauf
--garder) ; journaux, rapport et ce qui a été construit restent.
« --detruire » retire le dossier entier et arrête ce que le dernier
rapport nomme encore en vie.

Le mot de passe d'essai est tiré à chaque course et ne vit qu'en mémoire
et sur la ligne du noyau ; le journal série de l'installation garde cette
ligne telle que le noyau l'affiche, et ne protège donc que la cible jetable
de la course.

Une seule VM à la fois, et jamais par-dessus la mémoire des autres : chaque
démarrage attend que la RAM disponible couvre la VM et une marge.

  ./long_test/install_archiso_usb.py                     # gnome, hors ligne
  ./long_test/install_archiso_usb.py --profile odoo18
  ./long_test/install_archiso_usb.py --build-iso --build-payload
  ./long_test/install_archiso_usb.py --rtc-offset-days 60
  ./long_test/install_archiso_usb.py --expect-refusal    # 28, disque intact
  ./long_test/install_archiso_usb.py --online
  ./long_test/install_archiso_usb.py --dry-run           # le plan, rien créé
  ./long_test/install_archiso_usb.py --detruire          # défaire la course
"""

import argparse
import base64
import datetime
import importlib
import json
import os
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import time

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)
sys.path.insert(0, os.path.join(RACINE, "long_test"))

from descente import (  # noqa: E402
    autre_descente,
    capacite_hote,
    descente_vivante,
    dire,
)

from script.iso.archlinux import offline_payload as op  # noqa: E402
from script.todo import system_usb as su  # noqa: E402

# La fabrique du paquet met le cœur de l'installateur et le profil machine
# en tête de sys.path à son import : erplibre_offline (le sien) et
# erplibre_installer se chargent ensuite tels que le live les charge, et
# leurs constantes sont celles que ce test vérifie.
hl = op.offline_mod
ins = importlib.import_module("erplibre_installer")

OUTIL = "install_archiso_usb"
NOM_BASE = "archiso-usb"
_DOSSIER_COURSE = re.compile(rf"^{re.escape(NOM_BASE)}-\d{{8}}-\d{{6}}$")

PROFILS = su.PROFILS_ERPLIBRE
PROFIL_DEFAUT = "gnome"

PYTHON_VENV = os.path.join(RACINE, ".venv.erplibre/bin/python")
BUILD_ISO = os.path.join(RACINE, "script/iso/archlinux/build_iso.py")
FABRIQUE_PAQUET = os.path.join(
    RACINE, "script/iso/archlinux/offline_payload.py"
)

# Le noyau et l'initramfs du live dans l'ISO, chemins d'archiso.
NOYAU_ISO = "/arch/boot/x86_64/vmlinuz-linux"
INITRD_ISO = "/arch/boot/x86_64/initramfs-linux.img"

OVMF_CODE = op.OVMF_CODE
OVMF_VARS = op.OVMF_VARS
DISQUE_CIBLE = op.TARGET_DISK
# Le compte que les réponses de la fabrique créent (answers_document).
UTILISATEUR = op.answers_document(PROFIL_DEFAUT, "")["answers"]["user.name"]

MEMOIRE_INSTALL_MIB = op.DEFAULT_MEMORY_MIB
MEMOIRE_CIBLE_MIB = 4096
VCPUS = op.DEFAULT_CPUS
# La RAM disponible que chaque démarrage exige EN PLUS de la VM : la VM
# attend qu'elle se libère plutôt que de pousser l'hôte au swap.
MARGE_RAM_MIB = 1024

GIO = 1024**3
# L'espace libre que la course laisse toujours à l'hôte, quoi qu'elle crée.
GARDE_DISQUE = 25 * GIO
# Ce que l'installation écrit dans le qcow2 cible : 6,3 Gio pour gnome,
# 8 pour home et 16 pour odoo18 à la fin d'une installation hors ligne
# complète, arrondis vers le haut. Un qcow2 creux ne prend que cela, pas
# sa taille virtuelle.
ECRIT_CIBLE = {"gnome": 8 * GIO, "home": 10 * GIO, "odoo18": 20 * GIO}
ECRIT_CIBLE_AUTRE = 20 * GIO
# Une ISO construite pèse moins de 2 Gio ; la place du travail de
# mkarchiso, effacé en fin de construction, est une marge de prudence qui
# couvre aussi ce que le cache pacman partagé gagne d'une construction,
# de l'ordre de la taille de l'ISO quand il part vide.
CONSTRUCTION_ISO = 12 * GIO
TAILLE_ISO_ESTIMEE = 2 * GIO
# L'image d'un paquet fabriqué : 2,3 Gio pour gnome, 2,8 pour home, 25,6
# pour odoo18 ; elle est recopiée dans la clé dérivée.
IMAGE_ESTIMEE = {"gnome": 3 * GIO, "home": 3 * GIO, "odoo18": 26 * GIO}
IMAGE_ESTIMEE_AUTRE = 26 * GIO

DELAI_CONSTRUCTION_ISO = 3600
DELAI_FABRIQUE_MARGE = 1800
DELAI_INSTALLATION_MIN = 90
DELAI_ARRET_VM = 180
DELAI_MEMOIRE = 7200
DELAI_VUE = 60
DELAI_CONNEXION = 900
DELAI_ETAT_SYSTEME = 900
DELAI_ODOO = 900
DELAI_XORRISO = 3600
DELAI_COMMANDE = 300

# Le disque d'un refus : ce motif sur le premier Mio, relu après la
# course, prouve que le live n'a rien effacé.
MOTIF_REFUS = 0x5A
OCTETS_MOTIF = 1024**2

# La raison qu'erplibre_offline.payload_gate rend pour un paquet d'un
# autre profil ; un test unitaire la retrouve dans le module du live.
RAISON_REFUS = "profile-mismatch"
AVIS_HORLOGE = (ins.NOTICE_CLOCK, ins.NOTICE_CLOCK_ISO)

# Ce qui ne doit plus se lire dans la cible : les variables que l'étape
# pose pour son mandataire, son compte et son adresse factice.
MOTIF_ENV = re.compile(
    rb"SSL_CERT_FILE|REQUESTS_CA_BUNDLE|PIP_CERT|NODE_EXTRA_CA_CERTS"
    rb"|UV_NATIVE_TLS|CURL_CA_BUNDLE|erplibre-offline"
    + re.escape(hl.FAKE_ADDR.encode())
)
MOTIF_ENV_SHELL = (
    "SSL_CERT_FILE|REQUESTS_CA_BUNDLE|PIP_CERT|NODE_EXTRA_CA_CERTS"
    "|UV_NATIVE_TLS|CURL_CA_BUNDLE|_proxy="
)
# Une source pacman qui ne mène qu'au live ou au mandataire.
ADRESSES_LOCALES = (
    "file://",
    "localhost",
    "127.0.0.1",
    hl.FAKE_ADDR,
    op.RECORD_GATEWAY,
)
_SERVEUR = re.compile(r"^\s*Server\s*=\s*(\S+)", re.M)

# Les arbres de la racine cible que l'inspection extrait, et les fichiers
# du compte : de quoi juger les faisceaux, l'ancre, le npmrc, pacman et
# l'environnement, sans tirer le checkout ERPLibre du compte.
DOSSIERS_CIBLE = (
    "/etc",
    "/root",
    "/var/log/erplibre-install",
    "/var/lib/erplibre-install",
)
DOSSIERS_COMPTE = (".config/environment.d", ".config/pip")
FICHIERS_COMPTE = (
    ".bashrc",
    ".bash_profile",
    ".profile",
    ".npmrc",
    ".pam_environment",
)
# Ce que restes_environnement ne lit pas : les faisceaux, que
# bundle_hits juge déjà, la base de clés pacman, et les journaux de
# l'installateur, qui NOMMENT le mandataire et ses unités sans rien
# configurer.
EXCLUS_ENVIRONNEMENT = (
    "etc/ca-certificates",
    "etc/ssl",
    "etc/pacman.d/gnupg",
    "var/log",
    "var/lib",
)

EXTENSION_HOME = "erplibre-home@technolibre.ca"
# Odoo sans base répond 303 vers son sélecteur, 200 avec une base.
CODES_HTTP_VIVANTS = ("200", "303")
# Le crédential systemd qui fait naître serial-getty@ttyS0 sur la cible.
CREDENTIEL_GETTY = "io.systemd.credential:getty.ttys.serial=ttyS0"
# Types GPT de l'ESP et d'un système de fichiers Linux.
GPT_ESP = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"

# Le paramètre d'archiso qui garde le support monté au lieu de copier le
# live en mémoire.
COPIE_GARDEE = "copytoram=n"

_REPONSES = re.compile(r"(erplibre\.answers=)\S+")
_SORTIE = re.compile(re.escape(ins.EXIT_MARKER) + r" (\d+)\r?\n")
# Les séquences d'échappement d'un terminal : OSC (« ESC ] … » fermée par
# BEL ou ST), CSI (« ESC [ … » et son octet final), puis tout échappement
# à deux octets.
_ECHAPPEMENT = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b[@-~]"
)
_REFUS = re.compile(r"\[erplibre\] offline refused: (\S+)")
_AVIS = re.compile(r"\[erplibre\] notice: (\S+) ")


class Echec(Exception):
    """Le premier contrôle tombé d'une étape : son nom fait le verdict."""


# ---------------------------------------------------------------------------
# Les parties pures : noms, chemins, argv, lectures, verdicts.
# ---------------------------------------------------------------------------


def dossier_longtest():
    """~/.erplibre/longtest, le « ~ » résolu à l'appel : un test change
    HOME."""
    return os.path.expanduser("~/.erplibre/longtest")


def chemins_de_course(horodatage=None):
    """(journal, rapport, horodatage, dossier de course) sous
    dossier_longtest(), préfixés de NOM_BASE. Seul le dossier qui porte
    les journaux est créé ; le dossier de course l'est par la course."""
    horodatage = horodatage or time.strftime("%Y%m%d-%H%M%S")
    base = os.path.join(dossier_longtest(), f"{NOM_BASE}-{horodatage}")
    os.makedirs(os.path.dirname(base), exist_ok=True)
    return base + ".log", base + ".json", horodatage, base


def noms(horodatage):
    """Les noms QEMU (-name) des deux machines d'une course : ils
    identifient ses processus dans /proc pour le défaire."""
    return {
        "installation": f"{NOM_BASE}-{horodatage}-installation",
        "cible": f"{NOM_BASE}-{horodatage}-cible",
    }


def fichiers(dossier):
    """Les chemins d'une course sous son `dossier`."""
    vm = os.path.join(dossier, "vm")
    return {
        "dossier": dossier,
        "iso": os.path.join(dossier, "iso"),
        "iso_travail": os.path.join(dossier, "iso-travail"),
        "paquet": os.path.join(dossier, "paquet"),
        "cle": os.path.join(dossier, "cle"),
        "vm": vm,
        "noyau": os.path.join(vm, "boot", "vmlinuz-linux"),
        "initrd": os.path.join(vm, "boot", "initramfs-linux.img"),
        "vars": os.path.join(vm, "ovmf_vars.fd"),
        "cible": os.path.join(vm, "cible.qcow2"),
        "serie_installation": os.path.join(vm, "serie-installation.log"),
        "qemu_installation": os.path.join(vm, "qemu-installation.log"),
        "pid_installation": os.path.join(vm, "installation.pid"),
        "vue": os.path.join(vm, "vue.raw"),
        "pid_vue": os.path.join(vm, "vue.pid"),
        "journal_vue": os.path.join(vm, "vue.log"),
        "copie": os.path.join(vm, "copie.raw"),
        "extrait": os.path.join(vm, "extrait"),
        "debugfs": os.path.join(vm, "debugfs.txt"),
        "socket_cible": os.path.join(vm, "cible.sock"),
        "serie_cible": os.path.join(vm, "serie-cible.log"),
        "pilote_cible": os.path.join(vm, "serie-cible-pilote.log"),
        "qemu_cible": os.path.join(vm, "qemu-cible.log"),
        "pid_cible": os.path.join(vm, "cible.pid"),
    }


# Ce que la fin de course retire sauf --garder : ce qui pèse et se refait.
JETABLES = ("cible", "copie", "vue", "extrait", "cle", "noyau", "initrd")


def options_incompatibles(args):
    """Les combinaisons d'options refusées, en phrases ; [] si aucune."""
    refus = []
    if args.online:
        for option, valeur in (
            ("--payload", args.payload),
            ("--build-payload", args.build_payload),
            ("--expect-refusal", args.expect_refusal),
            ("--rtc-offset-days", args.rtc_offset_days),
        ):
            if valeur:
                refus.append(f"{option} n'a de sens qu'hors ligne")
    if args.iso and args.build_iso:
        refus.append("--iso et --build-iso s'excluent")
    if args.payload and args.build_payload:
        refus.append("--payload et --build-payload s'excluent")
    if args.expect_refusal and args.rtc_offset_days:
        refus.append("--expect-refusal refuse avant l'étape d'horloge")
    if args.rtc_offset_days is not None and args.rtc_offset_days < 1:
        refus.append("--rtc-offset-days attend un nombre de jours positif")
    return refus


def profil_de_refus(profil, profils=PROFILS):
    """Le profil ERPLibre que les réponses demandent pour qu'un paquet de
    `profil` soit refusé : odoo18, ou gnome quand le paquet est odoo18."""
    autre = "odoo18" if profil != "odoo18" else "gnome"
    return (
        autre if autre in profils else next(p for p in profils if p != profil)
    )


def reponses(profil, mot_de_passe, en_ligne=False, refus=False):
    """Le document de réponses du cœur, celui de la fabrique
    (answers_document) : profil machine generic, disque vda confirmé,
    compte UTILISATEUR. `refus` demande un autre profil que `profil`
    (celui du paquet) ; `en_ligne` installe depuis les miroirs."""
    demande = profil_de_refus(profil) if refus else profil
    doc = op.answers_document(demande, mot_de_passe, disk=DISQUE_CIBLE)
    doc["offline"] = not en_ligne
    return doc


def valeur_reponses(doc):
    """La valeur de « erplibre.answers » telle que ligne_noyau la
    compose, sans « b64: » : ce que l'inspection cherche aussi sur le
    disque brut."""
    return base64.b64encode(
        json.dumps(doc, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")


def ligne_noyau(uuid, doc):
    """La ligne du noyau de la machine d'installation : celle de la
    fabrique (op.kernel_cmdline), réponses `doc` comprises, sans
    « copytoram=n », comme l'entrée par défaut de la clé.

    Le paquet est la partition 3 du MÊME périphérique que l'ISO. Support
    gardé monté, le disque entier reste réclamé par iso9660 et le montage
    de la partition échoue (« Can't open blockdev », refus 28
    mount-failed) ; sans le paramètre, archiso copie le live en mémoire et
    rend le support."""
    return " ".join(
        x for x in op.kernel_cmdline(uuid, doc).split() if x != COPIE_GARDEE
    )


def base_rtc(maintenant, jours):
    """La date de départ de l'horloge matérielle (-rtc base=, UTC),
    `jours` avant `maintenant` ; None sans recul."""
    if not jours:
        return None
    return (maintenant - datetime.timedelta(days=jours)).strftime(
        "%Y-%m-%dT%H:%M:%S"
    )


def _pflash(vars_fd):
    return [
        "-drive",
        f"if=pflash,format=raw,readonly=on,file={OVMF_CODE}",
        "-drive",
        f"if=pflash,format=raw,file={vars_fd}",
    ]


def argv_installation(
    c, cmdline, nom, memoire, vcpus, en_ligne=False, rtc=None
):
    """La machine d'installation : UEFI, noyau du live passé directement
    avec `cmdline`, clé `c["cle_image"]` en usb-storage sur xhci et en
    lecture seule, disque cible virtio, console série dans un fichier,
    arrêt au lieu de redémarrer. `rtc` (base_rtc) recule l'horloge
    matérielle."""
    argv = [
        "qemu-system-x86_64",
        "-name",
        nom,
        "-machine",
        "q35,accel=kvm",
        "-cpu",
        "host",
        "-m",
        str(memoire),
        "-smp",
        str(vcpus),
        *_pflash(c["vars"]),
        "-kernel",
        c["noyau"],
        "-initrd",
        c["initrd"],
        "-append",
        cmdline,
        "-device",
        "qemu-xhci,id=xhci",
        "-drive",
        f"if=none,id=cle,file={c['cle_image']},format=raw,readonly=on",
        "-device",
        "usb-storage,bus=xhci.0,drive=cle,serial=BOOT0001,removable=on",
        "-drive",
        f"if=virtio,file={c['cible']},format=qcow2",
        "-nic",
        "user,model=virtio-net-pci" if en_ligne else "none",
    ]
    if rtc:
        argv += ["-rtc", f"base={rtc}"]
    argv += [
        "-vga",
        "std",
        "-display",
        "none",
        "-serial",
        f"file:{c['serie_installation']}",
        "-pidfile",
        c["pid_installation"],
        "-no-reboot",
    ]
    return argv


def argv_cible(c, nom, memoire, vcpus):
    """La cible seule : UEFI avec les variables que l'installation a
    écrites (entrée de systemd-boot), son disque, sans réseau. La console
    série est une socket (journal en `serie_cible`) ; le crédential SMBIOS
    CREDENTIEL_GETTY y fait naître une connexion."""
    return [
        "qemu-system-x86_64",
        "-name",
        nom,
        "-machine",
        "q35,accel=kvm",
        "-cpu",
        "host",
        "-m",
        str(memoire),
        "-smp",
        str(vcpus),
        *_pflash(c["vars"]),
        "-drive",
        f"if=virtio,file={c['cible']},format=qcow2",
        "-nic",
        "none",
        "-smbios",
        f"type=11,value={CREDENTIEL_GETTY}",
        "-vga",
        "std",
        "-display",
        "none",
        "-chardev",
        f"socket,id=s0,path={c['socket_cible']},server=on,wait=off,"
        f"logfile={c['serie_cible']}",
        "-serial",
        "chardev:s0",
        "-pidfile",
        c["pid_cible"],
        "-no-reboot",
    ]


def argv_vue(qcow2, vue, pidfile):
    """qemu-storage-daemon qui expose `qcow2` en image brute sur le
    fichier `vue` (export FUSE), lecture seule de bout en bout."""
    return [
        "qemu-storage-daemon",
        "--blockdev",
        f"driver=file,node-name=fichier,filename={qcow2},read-only=on",
        "--blockdev",
        "driver=qcow2,node-name=disque,file=fichier,read-only=on",
        "--export",
        f"type=fuse,id=vue,node-name=disque,mountpoint={vue},"
        "writable=off,allow-other=off",
        "--pidfile",
        pidfile,
    ]


def argv_copie(qcow2, brut):
    """Le repli sans FUSE : une copie brute et creuse de `qcow2`."""
    return ["qemu-img", "convert", "-f", "qcow2", "-O", "raw", qcow2, brut]


def argv_construction_iso(c, branche=None):
    """build_iso.py, sortie et travail sous le dossier de course : jamais
    dans le catalogue. Le cache pacman reste le défaut partagé de
    build_iso (voir la docstring du module, « CE QU'IL CRÉE »)."""
    argv = [
        PYTHON_VENV,
        BUILD_ISO,
        "--output-dir",
        c["iso"],
        "--work-dir",
        c["iso_travail"],
    ]
    if branche:
        argv += ["--branch", branche]
    return argv


def argv_fabrique(c, profil, iso, branche=None, graine=None):
    """offline_payload.py build, sortie sous le dossier de course."""
    argv = [
        PYTHON_VENV,
        FABRIQUE_PAQUET,
        "build",
        "--profile",
        profil,
        "--iso",
        iso,
        "--out",
        c["paquet"],
    ]
    if graine:
        argv += ["--seed-git-mirrors", graine]
    if branche:
        argv += ["--branch", branche]
    return argv


def masquer(argv):
    """`argv` pour le journal : la valeur des réponses (mot de passe
    compris) remplacée."""
    return [_REPONSES.sub(r"\1<masqué>", a) for a in argv]


def code_de_sortie(texte):
    """Le code de la première ligne « __ERPLIBRE_EXIT__ <code> »
    COMPLÈTE de `texte`, ou None. Un code sans fin de ligne peut être
    coupé par la lecture ; il n'est pas rendu."""
    m = _SORTIE.search(texte or "")
    return int(m.group(1)) if m else None


def raison_de_refus(texte):
    """La raison de la première ligne « offline refused: » du journal du
    cœur, ou None."""
    m = _REFUS.search(texte or "")
    return m.group(1) if m else None


def avis_horloge(texte):
    """Les codes d'avis d'horloge (AVIS_HORLOGE) que le cœur a journalisés
    dans `texte`, dans l'ordre, sans doublon."""
    vus = []
    for code in _AVIS.findall(texte or ""):
        if code in AVIS_HORLOGE and code not in vus:
            vus.append(code)
    return vus


def juger_installation(code, raison, avis, refus_attendu, avis_attendu):
    """Le nom du premier écart de l'installation, ou None.

    `avis_attendu` : True exige un avis d'horloge, False le refuse, None
    ne juge pas. Un refus attendu exige EXIT_OFFLINE et RAISON_REFUS."""
    if code is None:
        return "no-exit-marker"
    if refus_attendu:
        if code != ins.EXIT_OFFLINE:
            return f"exit-{code}-not-{ins.EXIT_OFFLINE}"
        if raison != RAISON_REFUS:
            return f"refusal-{raison or 'unknown'}"
        return None
    if code != ins.EXIT_OK:
        return f"exit-{code}" + (f"-{raison}" if raison else "")
    if avis_attendu is True and not avis:
        return "clock-notice-missing"
    if avis_attendu is False and avis:
        return "clock-notice-unexpected"
    return None


def etendues_donnees(carte):
    """Les (début, longueur) qui portent des données dans la sortie JSON
    de « qemu-img map », fusionnées quand elles se touchent."""
    brutes = sorted(
        (int(e["start"]), int(e["length"]))
        for e in carte or []
        if e.get("data") and int(e.get("length") or 0) > 0
    )
    fusion = []
    for debut, longueur in brutes:
        if fusion and debut <= fusion[-1][0] + fusion[-1][1]:
            fin = max(fusion[-1][0] + fusion[-1][1], debut + longueur)
            fusion[-1] = (fusion[-1][0], fin - fusion[-1][0])
        else:
            fusion.append((debut, longueur))
    return fusion


def disque_intact(etendues, borne=OCTETS_MOTIF):
    """Vrai quand aucune donnée ne dépasse les `borne` premiers octets :
    le disque d'un refus ne porte que son marqué."""
    return all(debut + longueur <= borne for debut, longueur in etendues)


def motif_relu(sortie_qemu_io, code):
    """Vrai quand « qemu-io read -P » a relu le motif sans écart."""
    return code == 0 and "Pattern verification failed" not in (
        sortie_qemu_io or ""
    )


def motifs_trouves(chemin, etendues, motifs, bloc=16 * 1024**2):
    """Les indices des `motifs` (octets) présents dans le fichier `chemin`,
    lu seulement sur `etendues` (etendues_donnees). Hors d'elles le disque
    ne rend que des zéros, qu'aucun motif ne contient. Un recouvrement de
    la longueur du plus long motif garde ceux qui chevauchent deux blocs."""
    motifs = [m for m in motifs if m]
    if not motifs:
        return []
    garde = max(len(m) for m in motifs) - 1
    trouves = set()
    with open(chemin, "rb") as fh:
        for debut, longueur in etendues:
            fh.seek(debut)
            reste = longueur
            queue = b""
            while reste > 0:
                morceau = fh.read(min(bloc, reste))
                if not morceau:
                    break
                reste -= len(morceau)
                fenetre = queue + morceau
                for i, m in enumerate(motifs):
                    if i not in trouves and m in fenetre:
                        trouves.add(i)
                if len(trouves) == len(motifs):
                    return sorted(trouves)
                queue = fenetre[-garde:] if garde else b""
    return sorted(trouves)


def partitions_brutes(table):
    """[{"node", "debut", "octets", "type"}] d'une sortie de sfdisk -J,
    octets comptés en secteurs de la table, type en minuscules."""
    racine = (table or {}).get("partitiontable") or {}
    secteur = int(racine.get("sectorsize") or 512)
    return [
        {
            "node": str(p.get("node") or ""),
            "debut": int(p.get("start") or 0) * secteur,
            "octets": int(p.get("size") or 0) * secteur,
            "type": str(p.get("type") or "").lower(),
        }
        for p in racine.get("partitions") or []
    ]


def lire_export_blkid(texte):
    """Le dict de « blkid -o export » (« CLÉ=valeur » par ligne)."""
    champs = {}
    for ligne in (texte or "").splitlines():
        cle, egal, valeur = ligne.partition("=")
        if egal:
            champs[cle.strip()] = valeur.strip()
    return champs


def choisir_partitions(parts, types):
    """(racine, esp, défaut) de la cible : `types` donne le TYPE blkid de
    chaque partition par son node. La racine est la plus grande partition
    ext4 ; défaut nomme ce qui manque (« esp-missing », « root-missing »,
    « root-not-ext4-<type> » quand la plus grande partition Linux porte
    un autre système), None sinon."""
    esp = next(
        (
            p
            for p in parts
            if p["type"] == GPT_ESP or types.get(p["node"]) == "vfat"
        ),
        None,
    )
    ext4 = [p for p in parts if types.get(p["node"]) == "ext4"]
    if not ext4:
        autres = sorted(
            (p for p in parts if p is not esp),
            key=lambda p: p["octets"],
            reverse=True,
        )
        if autres and types.get(autres[0]["node"]):
            return None, esp, f"root-not-ext4-{types[autres[0]['node']]}"
        return None, esp, "root-missing"
    racine = max(ext4, key=lambda p: p["octets"])
    return racine, esp, None if esp else "esp-missing"


def plan_extraction(dest, utilisateur=UTILISATEUR):
    """(dossiers à créer, lignes debugfs) qui recopient sous `dest` les
    arbres DOSSIERS_CIBLE et ceux du compte, puis ses FICHIERS_COMPTE.
    « rdump D P » écrit P/<nom de D> : le parent de chaque arbre est donc
    créé d'abord, à son chemin relatif sous `dest`."""
    a_creer, lignes = [], []

    def parent_de(chemin):
        return os.path.normpath(
            os.path.join(dest, os.path.dirname(chemin).lstrip("/"))
        )

    maison = f"/home/{utilisateur}"
    for d in DOSSIERS_CIBLE + tuple(f"{maison}/{x}" for x in DOSSIERS_COMPTE):
        parent = parent_de(d)
        if parent not in a_creer:
            a_creer.append(parent)
        lignes.append(f'rdump "{d}" "{parent}"')
    for nom in FICHIERS_COMPTE:
        source = f"{maison}/{nom}"
        parent = parent_de(source)
        if parent not in a_creer:
            a_creer.append(parent)
        lignes.append(
            f'dump -p "{source}" "{os.path.join(dest, source.lstrip("/"))}"'
        )
    return a_creer, lignes


def source_debugfs(vue, decalage):
    """Le périphérique que debugfs ouvre : `vue` au `decalage` de la
    partition (option « offset » du gestionnaire d'E/S unix)."""
    return f"{vue}?offset={int(decalage)}"


def type_debugfs(sortie):
    """« symlink », « directory », « regular »… du « stat » de debugfs,
    None si le chemin n'existe pas."""
    m = re.search(r"Type:\s*(\w+)", sortie or "")
    return m.group(1) if m else None


def sans_echappements(texte):
    """`texte` sans séquences d'échappement de terminal (_ECHAPPEMENT) ni
    retours chariot : la sortie d'une commande telle qu'elle se juge."""
    return _ECHAPPEMENT.sub("", texte or "").replace("\r", "")


def lire_texte(chemin):
    try:
        with open(chemin, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def controle_pacman(conf, liste):
    """(vrai, preuve) quand pacman.conf `conf` et la liste de miroirs
    `liste` (textes) ne mènent qu'à de vrais miroirs : au moins un
    « Server », et aucune ADRESSES_LOCALES dans un « Server » ni un
    « Include » de l'un ou l'autre."""
    if conf is None or liste is None:
        return False, "pacman.conf ou mirrorlist illisible"
    serveurs = _SERVEUR.findall(liste)
    if not serveurs:
        return False, "mirrorlist sans Server"
    sources = _SERVEUR.findall(conf) + serveurs
    sources += re.findall(r"^\s*Include\s*=\s*(\S+)", conf, re.M)
    locales = [s for s in sources if any(a in s for a in ADRESSES_LOCALES)]
    if locales:
        return False, "source locale : " + ", ".join(sorted(set(locales))[:5])
    return True, f"{len(serveurs)} miroirs"


def restes_environnement(racine, exclus=EXCLUS_ENVIRONNEMENT):
    """Les fichiers de l'arbre extrait `racine` (chemins relatifs, triés)
    qui portent encore MOTIF_ENV. Les liens ne sont pas suivis ; un
    fichier illisible est passé."""
    trouves = []
    for dossier, sous, noms_fichiers in os.walk(racine):
        rel = os.path.relpath(dossier, racine)
        sous[:] = [
            s
            for s in sous
            if os.path.normpath(os.path.join(rel, s)) not in exclus
        ]
        for nom in noms_fichiers:
            chemin = os.path.join(dossier, nom)
            if os.path.islink(chemin) or not os.path.isfile(chemin):
                continue
            try:
                with open(chemin, "rb") as fh:
                    if MOTIF_ENV.search(fh.read()):
                        trouves.append(os.path.relpath(chemin, racine))
            except OSError:
                continue
    return sorted(trouves)


def statut_etape(texte):
    """Le dict « rc=…/profile=… » de /var/lib/erplibre-install/status."""
    return lire_export_blkid(texte)


def controles_inspection(racine, ca_pem, en_ligne, avis_attendu):
    """Les contrôles de l'arbre extrait `racine`, {nom: (vrai, preuve)},
    dans l'ordre du verdict. `ca_pem` est l'autorité du paquet (None en
    ligne) ; `avis_attendu` comme pour juger_installation."""
    res = {}
    conf = lire_texte(os.path.join(racine, "etc/pacman.conf"))
    res["extraction"] = (conf is not None, "etc/pacman.conf")
    restes = hl.target_residues(racine, ca_pem=ca_pem)
    res["offline-residues"] = (not restes, ", ".join(restes) or "aucun")
    if ca_pem:
        ders = hl.pem_ders(ca_pem)
        touches = hl.bundle_hits(racine, ders[0]) if ders else ["ca-illisible"]
        res["bundles-clean"] = (not touches, ", ".join(touches[:5]) or "aucun")
    liste = lire_texte(os.path.join(racine, "etc/pacman.d/mirrorlist"))
    res["pacman-mirrors"] = controle_pacman(conf, liste)
    env = restes_environnement(racine)
    res["no-proxy-env"] = (not env, ", ".join(env[:5]) or "aucun")
    statut = lire_texte(
        os.path.join(racine, "var/lib/erplibre-install/status")
    )
    if statut is not None:
        rc = statut_etape(statut).get("rc")
        res["stage-status"] = (rc == "0", f"rc={rc}")
    if not en_ligne and avis_attendu is not None:
        journal = lire_texte(
            os.path.join(racine, "var/log/erplibre-install/installer.log")
        )
        avis = avis_horloge(journal)
        ok = bool(avis) if avis_attendu else not avis
        res["clock-notice-target"] = (ok, ", ".join(avis) or "aucun avis")
    return res


def premier_echec(controles):
    """Le nom du premier contrôle faux de {nom: (vrai, preuve)}, ou None."""
    return next((nom for nom, (ok, _p) in controles.items() if not ok), None)


def derniere_ligne(texte):
    lignes = [x.strip() for x in (texte or "").splitlines() if x.strip()]
    return lignes[-1] if lignes else ""


def version_odoo(texte):
    """La « server_version » du JSON-RPC version_info, ou ""."""
    try:
        doc = json.loads(texte or "")
    except ValueError:
        return ""
    resultat = doc.get("result") if isinstance(doc, dict) else None
    return str((resultat or {}).get("server_version") or "")


def version_attendue(profil):
    """« 18.0 » pour odoo18, None pour un profil sans Odoo."""
    m = re.fullmatch(r"odoo(\d+)", profil or "")
    return f"{m.group(1)}.0" if m else None


def controles_demarrage(
    serie, profil, pause=time.sleep, horloge=time.monotonic
):
    """Les contrôles de la cible démarrée, {nom: (vrai, preuve)}, par
    `serie` (Serie connectée au compte). Odoo est attendu jusqu'à
    DELAI_ODOO ; `pause` et `horloge` sont injectées pour les tests."""
    res = {}
    _rc, sortie = serie.commande(
        "systemctl is-system-running --wait", DELAI_ETAT_SYSTEME
    )
    etat = derniere_ligne(sortie)
    res["system-running"] = (etat == "running", etat or "rien")
    _rc, sortie = serie.commande("systemctl --failed --no-legend --plain")
    unites = [x.split()[0] for x in sortie.splitlines() if x.strip()]
    res["no-failed-unit"] = (not unites, ", ".join(unites[:5]) or "aucune")
    _rc, sortie = serie.commande("systemctl is-active gdm")
    res["gdm-active"] = (
        derniere_ligne(sortie) == "active",
        derniere_ligne(sortie),
    )
    _rc, sortie = serie.commande(f"env | grep -E '{MOTIF_ENV_SHELL}'")
    res["no-proxy-env-session"] = (not sortie.strip(), sortie.strip()[:120])
    # Le compte n'est imprimé que si « trust list » réussit et liste
    # quelque chose : un trust absent, en échec ou un magasin vide laissent
    # la dernière ligne à son message ou à l'écho de la commande, jamais à
    # « 0 ». grep -c seul imprimerait 0 sur une entrée vide.
    _rc, sortie = serie.commande(
        'l=$(trust list) && [ -n "$l" ]'
        " && printf '%s\\n' \"$l\" | grep -ci erplibre"
    )
    compte = derniere_ligne(sortie)
    res["trust-clean"] = (
        compte == "0",
        f"{compte} entrée(s) ERPLibre"
        if compte.isdigit()
        else f"trust list illisible : {compte[:100]}",
    )
    attendue = version_attendue(profil)
    if attendue:
        _rc, sortie = serie.commande("systemctl is-active erplibre postgresql")
        etats = [x.strip() for x in sortie.splitlines() if x.strip()]
        res["odoo-services"] = (
            etats == ["active", "active"],
            " ".join(etats) or "rien",
        )
        fin = horloge() + DELAI_ODOO
        code = ""
        while True:
            _rc, sortie = serie.commande(
                "curl -s -o /dev/null -w '%{http_code}' -m 10"
                " http://127.0.0.1:8069/web/login"
            )
            code = derniere_ligne(sortie)
            if code in CODES_HTTP_VIVANTS or horloge() >= fin:
                break
            pause(10)
        res["odoo-http"] = (
            code in CODES_HTTP_VIVANTS,
            f"HTTP {code or '000'}",
        )
        _rc, sortie = serie.commande(
            "curl -s -m 30 http://127.0.0.1:8069/web/webclient/version_info"
            " -H 'Content-Type: application/json'"
            ' -d \'{"jsonrpc":"2.0","method":"call","params":{}}\''
        )
        version = version_odoo(derniere_ligne(sortie))
        res["odoo-version"] = (version.startswith(attendue), version or "rien")
    if profil == "home":
        lien = f"~/.local/share/gnome-shell/extensions/{EXTENSION_HOME}"
        _rc, sortie = serie.commande(f"readlink -e {lien}")
        res["home-extension"] = (bool(sortie.strip()), sortie.strip()[:120])
        _rc, sortie = serie.commande(
            "gsettings get org.gnome.shell enabled-extensions"
        )
        res["home-extension-enabled"] = (
            EXTENSION_HOME in sortie,
            sortie.strip()[:120],
        )
    return res


def espace_requis(
    profil,
    octets_iso,
    octets_image,
    construire_iso,
    construire_paquet,
    en_ligne,
):
    """Les octets libres que la course exige au départ, GARDE_DISQUE
    compris : la cible, la clé dérivée (ISO et image recopiées), et ce
    que les constructions demandées écrivent."""
    besoin = ECRIT_CIBLE.get(profil, ECRIT_CIBLE_AUTRE) + GARDE_DISQUE
    if construire_iso:
        besoin += CONSTRUCTION_ISO
        octets_iso = octets_iso or TAILLE_ISO_ESTIMEE
    if construire_paquet:
        besoin += su.FABRIQUE.get(profil, {}).get("espace", 64 * GIO)
        octets_image = octets_image or IMAGE_ESTIMEE.get(
            profil, IMAGE_ESTIMEE_AUTRE
        )
    if not en_ligne:
        besoin += su.taille_derive(octets_iso or 0, octets_image or 0)
    return besoin


def disque_virtuel_gib(profil, demande=None):
    """La taille virtuelle du qcow2 cible : `demande`, sinon celle que la
    fabrique donne à sa propre installation de référence."""
    return demande or op.PROFILE_DISK_GIB.get(profil, op.DEFAULT_DISK_GIB)


def ligne_etape(etape, verdict, detail="", duree=0.0):
    return {
        "etape": etape,
        "verdict": verdict,
        "detail": detail,
        "duree_s": round(duree, 1),
    }


def verdict_texte(ligne):
    """« PASSED », « FAILED(contrôle) » ou « SKIPPED(raison) »."""
    if ligne.get("detail"):
        return f"{ligne['verdict']}({ligne['detail']})"
    return ligne["verdict"]


def resume(etapes):
    """Le tableau de fin de course, une chaîne par ligne."""
    lignes = [f"  {'étape':<20} {'durée':>8}  verdict"]
    for e in etapes:
        duree = f"{e.get('duree_s', 0):>7.1f}s"
        lignes.append(f"  {e['etape']:<20} {duree}  {verdict_texte(e)}")
    return lignes


def code_sortie(etapes):
    """0 quand chaque étape a réussi ou a été sautée par le scénario
    (SKIPPED) ; 1 sinon, nettoyage compris. Une course sans étape n'a rien
    prouvé : 1."""
    if not etapes:
        return 1
    return (
        0 if all(e["verdict"] in ("PASSED", "SKIPPED") for e in etapes) else 1
    )


def dossier_sur(chemin, racine=None):
    """Vrai quand `chemin` est un dossier de course que --detruire peut
    retirer : enfant direct de `racine` (dossier_longtest()), au nom
    « archiso-usb-AAAAMMJJ-hhmmss », réel et non un lien."""
    racine = os.path.realpath(racine or dossier_longtest())
    if not chemin or os.path.islink(chemin):
        return False
    reel = os.path.realpath(chemin)
    return os.path.dirname(reel) == racine and bool(
        _DOSSIER_COURSE.match(os.path.basename(reel))
    )


def processus_est_le_notre(arguments, marque):
    """Vrai quand la ligne de commande `arguments` (liste) porte `marque`
    — le -name d'une VM, la vue d'un qemu-storage-daemon — en argument
    entier ou dans une option « clé=valeur,… »."""
    if not marque:
        return False
    for a in arguments:
        if a == marque or marque in re.split(r"[=,]", a):
            return True
    return False


def cmdline_de(pid, proc="/proc"):
    """Les arguments de /proc/<pid>/cmdline, [] si illisible."""
    try:
        with open(f"{proc}/{int(pid)}/cmdline", "rb") as fh:
            brut = fh.read()
    except (OSError, ValueError, TypeError):
        return []
    return [os.fsdecode(a) for a in brut.split(b"\0") if a]


def vue_montee(vue, mountinfo="/proc/self/mountinfo"):
    """Vrai quand le fichier `vue` est un point de montage (export FUSE)."""
    texte = lire_texte(mountinfo) or ""
    cible = os.path.realpath(vue).replace(" ", "\\040")
    return any(
        len(champs) > 4 and champs[4] == cible
        for champs in (ligne.split() for ligne in texte.splitlines())
    )


def a_defaire(rapport, proc="/proc"):
    """Vrai quand `rapport` nomme encore quelque chose : son dossier de
    course, ou un de ses processus en vie."""
    if rapport.get("defait"):
        return False
    if rapport.get("dossier") and os.path.isdir(rapport["dossier"]):
        return True
    return any(
        processus_est_le_notre(cmdline_de(p.get("pid"), proc), p.get("marque"))
        for p in rapport.get("processus") or []
    )


def dernier_rapport_a_defaire(dossier=None):
    """(chemin, rapport) du rapport le plus récent de cette pile qui nomme
    quelque chose à défaire, ou ("", {}). Un rapport à blanc n'a rien créé ;
    celui d'une course VIVANTE est écarté : défaire sous elle couperait la
    VM qu'elle juge."""
    dossier = dossier or dossier_longtest()
    try:
        noms_fichiers = sorted(
            f
            for f in os.listdir(dossier)
            if f.startswith(NOM_BASE + "-") and f.endswith(".json")
        )
    except OSError:
        return "", {}
    for nom in reversed(noms_fichiers):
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


def retirer_arbre(chemin):
    """Retire `chemin` (fichier ou arbre). Un dossier recopié par debugfs
    peut garder un mode sans écriture : les droits du propriétaire sont
    rendus avant d'effacer. Rend vrai quand plus rien n'existe."""
    if not os.path.lexists(chemin):
        return True
    if os.path.isdir(chemin) and not os.path.islink(chemin):
        for dossier, sous, _f in os.walk(chemin):
            for s in sous:
                p = os.path.join(dossier, s)
                if not os.path.islink(p):
                    try:
                        os.chmod(p, stat.S_IRWXU)
                    except OSError:
                        pass
        try:
            os.chmod(chemin, stat.S_IRWXU)
        except OSError:
            pass
        shutil.rmtree(chemin, ignore_errors=True)
    else:
        try:
            os.unlink(chemin)
        except OSError:
            pass
    return not os.path.lexists(chemin)


# ---------------------------------------------------------------------------
# La console série de la cible.
# ---------------------------------------------------------------------------


class Serie:
    """Une console série par socket : connexion au compte, puis commandes
    dont la sortie se lit jusqu'à un jeton suivi de leur code.

    Le jeton exige sa fin de ligne, comme le marqueur de sortie : un code
    coupé par la lecture ne se rend pas. `sock` a recv/sendall/settimeout ;
    `pause` est injectée pour les tests."""

    def __init__(self, sock, journal=None, pause=time.sleep):
        self.sock = sock
        self.journal = journal
        self.pause = pause
        self.tampon = ""
        self._n = 0
        self.sock.settimeout(0.5)

    @classmethod
    def ouvrir(cls, chemin, journal=None, delai=60):
        fin = time.monotonic() + delai
        while True:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.connect(chemin)
                return cls(s, journal)
            except OSError:
                s.close()
                if time.monotonic() >= fin:
                    raise
                time.sleep(1)

    def lire(self):
        try:
            donnees = self.sock.recv(65536)
        except socket.timeout:
            return ""
        texte = donnees.decode("utf-8", "replace")
        if self.journal:
            self.journal.write(texte)
            self.journal.flush()
        self.tampon += texte
        return texte

    def attendre(self, motif, delai):
        """Le texte du tampon jusqu'à la fin de `motif` (retiré du
        tampon) ; TimeoutError au bout de `delai` secondes."""
        rx = re.compile(motif)
        fin = time.monotonic() + delai
        while True:
            m = rx.search(self.tampon)
            if m:
                avant = self.tampon[: m.end()]
                self.tampon = self.tampon[m.end() :]
                return avant
            if time.monotonic() >= fin:
                raise TimeoutError(motif)
            self.lire()

    def envoyer(self, texte):
        self.sock.sendall(texte.encode("utf-8"))

    def connexion(self, utilisateur, mot_de_passe, delai=DELAI_CONNEXION):
        """Ouvre une session sur l'invite « login: ». L'historique du shell
        est coupé et l'écho retiré : ni le mot de passe ni les commandes
        ne s'écrivent dans la cible ou dans le journal. L'invite est vidée,
        PS0 et PROMPT_COMMAND retirés : rien ne s'écrit plus entre deux
        commandes, ni l'invite d'après le jeton, qui arriverait sinon en
        tête de la sortie suivante, ni les marques de contexte OSC 3008 que
        le profil de systemd pose autour de chaque commande. ValueError si
        la connexion est refusée, TimeoutError sans invite."""
        fin = time.monotonic() + delai
        while True:
            self.envoyer("\r")
            try:
                self.attendre(r"login: ", 5)
                break
            except TimeoutError:
                if time.monotonic() >= fin:
                    raise
        self.envoyer(utilisateur + "\r")
        self.attendre(r"[Pp]assword: ", 30)
        self.envoyer(mot_de_passe + "\r")
        texte = self.attendre(r"\$ |Login incorrect", 90)
        if "Login incorrect" in texte:
            raise ValueError("login-refused")
        self.envoyer(
            "unset HISTFILE PROMPT_COMMAND PS0; bind 'set enable-bracketed-paste"
            " off' 2>/dev/null; stty -echo cols 250 rows 50;"
            " export TERM=dumb PS1='' SYSTEMD_COLORS=0 SYSTEMD_PAGER=cat\r"
        )
        self.pause(1)
        self.lire()
        self.tampon = ""

    def vider(self):
        """Lit ce que la console écrit encore, jusqu'à un silence d'une
        lecture, puis l'oublie : la fin d'une commande (une séquence
        d'échappement coupée par le jeton) n'entre pas dans la sortie de
        la suivante."""
        while self.lire():
            pass
        self.tampon = ""

    def commande(self, ligne, delai=DELAI_COMMANDE):
        """(code, sortie) de `ligne` dans la session, sortie lavée par
        sans_echappements."""
        self._n += 1
        jeton = f"FIN{self._n}x{secrets.token_hex(4)}"
        self.vider()
        self.envoyer(f"{ligne}; echo {jeton} $?\r")
        texte = self.attendre(rf"{jeton} (\d+)\r?\n", delai)
        code = int(re.search(rf"{jeton} (\d+)", texte).group(1))
        sortie = sans_echappements(texte[: texte.rfind(jeton)])
        return code, sortie


# ---------------------------------------------------------------------------
# La course : ce qui touche à l'hôte.
# ---------------------------------------------------------------------------


class Course:
    """Le rapport, le journal et le dossier d'une course, et ce qu'elle
    lance.

    Le rapport nomme le dossier de course et chaque processus AVANT de
    les créer ou dès qu'ils existent : une course qui meurt laisse de quoi
    la défaire. Il ne porte jamais le mot de passe d'essai."""

    def __init__(self, args, journal, chemin, horodatage, dossier):
        self.args = args
        self.journal = journal
        self.chemin = chemin
        self.c = fichiers(dossier)
        self.noms = noms(horodatage)
        self.mot_de_passe = secrets.token_urlsafe(18)
        # La valeur base64 des réponses que la ligne du noyau a portées :
        # l'inspection la cherche aussi sur le disque brut.
        self.valeur_reponses = ""
        self.iso = None
        self.paquet = None
        self.ca_pem = None
        self.vue = None
        self.rapport = {
            "outil": OUTIL,
            "dry_run": args.dry_run,
            "pid": os.getpid(),
            "horodatage": horodatage,
            "dossier": dossier,
            "profil": args.profile,
            "mode": "online" if args.online else "offline",
            "refus_attendu": bool(args.expect_refusal),
            "rtc_offset_days": args.rtc_offset_days,
            "sources": {},
            "alertes": [],
            "processus": [],
            "etapes": [],
            "controles": {},
            "defait": False,
        }

    def ecrire(self):
        with open(self.chemin, "w", encoding="utf-8") as fh:
            json.dump(self.rapport, fh, indent=2, ensure_ascii=False)

    def dire(self, message):
        dire(message, self.journal)

    def inscrire(self, role, pid, marque):
        self.rapport["processus"].append(
            {"role": role, "pid": pid, "marque": marque}
        )
        self.ecrire()

    def lancer(self, argv, delai=DELAI_COMMANDE, journal=False):
        """(code, sortie) de `argv`. `journal` vrai envoie la sortie au
        journal au lieu de la capturer (constructions longues). Un délai
        dépassé ou une commande absente rend 124 ou 127."""
        try:
            if journal:
                with open(self.journal, "a", encoding="utf-8") as fh:
                    fini = subprocess.run(
                        argv,
                        stdout=fh,
                        stderr=subprocess.STDOUT,
                        stdin=subprocess.DEVNULL,
                        timeout=delai,
                    )
                return fini.returncode, ""
            fini = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                errors="replace",
                stdin=subprocess.DEVNULL,
                timeout=delai,
            )
            return fini.returncode, (fini.stdout or "") + (fini.stderr or "")
        except subprocess.TimeoutExpired:
            return 124, f"délai de {delai} s dépassé"
        except OSError as souci:
            return 127, str(souci)

    def controles(self, etape, resultats):
        """Écrit chaque contrôle au journal et au rapport ; lève Echec sur
        le premier faux."""
        self.rapport["controles"][etape] = {
            nom: {"ok": ok, "preuve": preuve}
            for nom, (ok, preuve) in resultats.items()
        }
        self.ecrire()
        for nom, (ok, preuve) in resultats.items():
            marque = "réussi" if ok else "ÉCHEC"
            self.dire(f"      ── contrôle {nom} : {marque} — {preuve}")
        echec = premier_echec(resultats)
        if echec:
            raise Echec(echec)

    def attendre_memoire(self, besoin_mib):
        """Attend que la RAM disponible couvre `besoin_mib` et
        MARGE_RAM_MIB ; Echec("memory") au bout de DELAI_MEMOIRE."""
        fin = time.monotonic() + DELAI_MEMOIRE
        dit = 0.0
        while True:
            _c, ram, _d = capacite_hote()
            if ram >= besoin_mib + MARGE_RAM_MIB:
                return
            if time.monotonic() >= fin:
                raise Echec("memory")
            if time.monotonic() - dit >= 300:
                self.dire(
                    f"      ⏳ {ram} Mio disponibles, il en faut"
                    f" {besoin_mib + MARGE_RAM_MIB} : attente"
                )
                dit = time.monotonic()
            time.sleep(30)

    def demarrer(self, role, argv, sortie_erreurs):
        """Lance une VM (ou le démon de la vue) et l'inscrit au rapport."""
        self.dire("      $ " + " ".join(masquer(argv)))
        with open(sortie_erreurs, "ab") as err:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=err,
                start_new_session=True,
            )
        self.inscrire(role, proc.pid, self.noms.get(role, self.c["vue"]))
        return proc


def arreter(proc, delai=60):
    """Arrête `proc` (SIGTERM, puis SIGKILL au bout de `delai`)."""
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=delai)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def lire_ca_image(image, run=subprocess.run):
    """Le certificat de l'autorité du paquet (texte PEM), lu dans l'image
    ext4 par debugfs, sans montage ; "" si illisible."""
    try:
        fini = run(
            ["debugfs", "-R", "cat /ca/ca.crt", image],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    texte = fini.stdout or ""
    return texte if "BEGIN CERTIFICATE" in texte else ""


def etape_iso(course):
    a = course.args
    if a.build_iso:
        argv = argv_construction_iso(course.c, a.branch)
        course.dire("      $ " + " ".join(argv))
        code, _ = course.lancer(argv, DELAI_CONSTRUCTION_ISO, journal=True)
        if code:
            raise Echec(f"build-iso-{code}")
        course.iso = su.iso_erplibre_locale(course.c["iso"])
        if not course.iso:
            raise Echec("build-iso-no-output")
    course.rapport["sources"]["iso"] = course.iso
    course.rapport["sources"]["iso_construite"] = bool(a.build_iso)
    course.rapport["sources"]["iso_uuid"] = su.lire_uuid_iso(course.iso)
    return os.path.basename(course.iso)


def etape_paquet(course):
    a = course.args
    if a.online:
        return None
    if a.build_payload:
        graine = su.GRAINE_GIT if os.path.isdir(su.GRAINE_GIT) else None
        argv = argv_fabrique(course.c, a.profile, course.iso, a.branch, graine)
        course.attendre_memoire(op.DEFAULT_MEMORY_MIB)
        course.dire("      $ " + " ".join(argv))
        delai = op.DEFAULT_TIMEOUT_MIN * 60 + DELAI_FABRIQUE_MARGE
        code, _ = course.lancer(argv, delai, journal=True)
        if code:
            raise Echec(f"build-payload-{code}")
        faits = su.paquets_hors_ligne(course.c["paquet"])
        if not faits:
            raise Echec("build-payload-no-output")
        course.paquet = faits[0]["dossier"]
    p = su.paquet_hors_ligne(course.paquet)
    if p is None:
        raise Echec("payload-missing")
    if p["erreurs"]:
        raise Echec(f"payload-{p['erreurs'][0]}")
    if p["profil"] != a.profile:
        raise Echec(f"payload-profile-{p['profil']}")
    if su.sha256_fichier(p["image"]) != p["sha256"]:
        raise Echec("payload-sha256")
    course.ca_pem = lire_ca_image(p["image"])
    if not course.ca_pem:
        raise Echec("payload-ca-unreadable")
    alertes = su.alertes_paquet(
        p, su.lire_pkglist(course.iso), su.lire_uuid_iso(course.iso)
    )
    course.rapport["alertes"] = alertes
    course.rapport["sources"].update(
        paquet=p["dossier"],
        paquet_construit=bool(a.build_payload),
        image=p["image"],
        image_sha256=p["sha256"],
    )
    course.paquet = p
    for alerte in alertes:
        course.dire(f"      ⚠ {alerte['code']} {json.dumps(alerte)}")
    return os.path.basename(p["dossier"])


def etape_cle(course):
    if course.args.online:
        course.c["cle_image"] = course.iso
        return "l'ISO telle quelle"
    p = course.paquet
    os.makedirs(course.c["cle"], exist_ok=True)
    sha_base = su.sha256_fichier(course.iso)
    derive = su.chemin_derive(course.c["cle"], sha_base, None, p["sha256"])
    date = su.lire_volume_date(course.iso)
    plan = su.plan_remaster(
        course.iso, None, derive, date, image_paquet=p["image"]
    )
    if not plan["ok"]:
        raise Echec(f"derive-{plan['reason']}")
    for argv in plan["plan"]:
        course.dire("      $ " + " ".join(argv))
        code, sortie = course.lancer(argv, DELAI_XORRISO)
        if code:
            course.dire("      " + sortie[-600:])
            raise Echec(f"xorriso-{code}")
    defauts = su.defauts_derive(
        su.lire_faits_derive(derive), date, os.path.getsize(p["image"])
    )
    if defauts:
        raise Echec(f"derive-{defauts[0]}")
    course.c["cle_image"] = derive
    course.rapport["sources"]["cle"] = derive
    return os.path.basename(derive)


def attendre_fin(course, proc, delai):
    """(code, texte de la console) de la machine d'installation : le code
    du marqueur, None si la VM s'arrête ou si `delai` passe sans lui. Les
    lignes « [erplibre] » nouvelles vont au journal."""
    serie = course.c["serie_installation"]
    fin = time.monotonic() + delai
    vu = 0
    while True:
        texte = lire_texte(serie) or ""
        for ligne in texte[vu:].splitlines():
            if "[erplibre]" in ligne:
                course.dire("      vm: " + ligne.strip()[:160])
        vu = len(texte)
        code = code_de_sortie(texte)
        if code is not None:
            return code, texte
        if proc.poll() is not None or time.monotonic() >= fin:
            texte = lire_texte(serie) or texte
            return code_de_sortie(texte), texte
        time.sleep(5)


def etape_installation(course):
    a, c = course.args, course.c
    uuid = su.lire_uuid_iso(c["cle_image"])
    if not uuid:
        raise Echec("key-uuid")
    os.makedirs(os.path.dirname(c["noyau"]), exist_ok=True)
    code, _ = course.lancer(
        [
            "xorriso",
            "-osirrox",
            "on",
            "-indev",
            c["cle_image"],
            "-extract",
            NOYAU_ISO,
            c["noyau"],
            "-extract",
            INITRD_ISO,
            c["initrd"],
        ],
        DELAI_XORRISO,
    )
    if code or not (
        os.path.isfile(c["noyau"]) and os.path.isfile(c["initrd"])
    ):
        raise Echec("kernel-extract")
    taille = disque_virtuel_gib(a.profile, a.disk_gib)
    code, sortie = course.lancer(
        ["qemu-img", "create", "-q", "-f", "qcow2", c["cible"], f"{taille}G"]
    )
    if code:
        raise Echec("target-create")
    if a.expect_refusal:
        code, sortie = course.lancer(
            [
                "qemu-io",
                "-f",
                "qcow2",
                "-c",
                f"write -P {MOTIF_REFUS:#x} 0 {OCTETS_MOTIF}",
                c["cible"],
            ]
        )
        if code:
            raise Echec("target-mark")
    shutil.copyfile(OVMF_VARS, c["vars"])
    doc = reponses(a.profile, course.mot_de_passe, a.online, a.expect_refusal)
    course.valeur_reponses = valeur_reponses(doc)
    rtc = base_rtc(
        datetime.datetime.now(datetime.timezone.utc), a.rtc_offset_days
    )
    argv = argv_installation(
        c,
        ligne_noyau(uuid, doc),
        course.noms["installation"],
        a.memory,
        VCPUS,
        en_ligne=a.online,
        rtc=rtc,
    )
    course.attendre_memoire(a.memory)
    debut = time.monotonic()
    proc = course.demarrer("installation", argv, c["qemu_installation"])
    try:
        code, texte = attendre_fin(course, proc, a.timeout_min * 60)
        try:
            proc.wait(timeout=DELAI_ARRET_VM)
        except subprocess.TimeoutExpired:
            pass
    finally:
        arreter(proc)
    raison = raison_de_refus(texte)
    avis = avis_horloge(texte)
    avis_attendu = None if a.online else bool(a.rtc_offset_days)
    course.rapport.update(
        code_installation=code,
        raison_refus=raison,
        avis_horloge=avis,
        secondes_installation=round(time.monotonic() - debut),
    )
    course.ecrire()
    course.dire(
        f"      code {code}, raison {raison or '—'}, avis {avis or '—'},"
        f" {course.rapport['secondes_installation']} s"
    )
    ecart = juger_installation(
        code, raison, avis, bool(a.expect_refusal), avis_attendu
    )
    if ecart:
        raise Echec(ecart)
    return f"code {code}"


def etape_disque_intact(course):
    c = course.c
    code, sortie = course.lancer(
        [
            "qemu-io",
            "-f",
            "qcow2",
            "-r",
            "-U",
            "-c",
            f"read -P {MOTIF_REFUS:#x} 0 {OCTETS_MOTIF}",
            c["cible"],
        ]
    )
    code_carte, carte = course.lancer(
        ["qemu-img", "map", "-U", "--output=json", c["cible"]]
    )
    try:
        etendues = (
            etendues_donnees(json.loads(carte)) if not code_carte else None
        )
    except ValueError:
        etendues = None
    course.controles(
        "disk-intact",
        {
            "mark-intact": (
                motif_relu(sortie, code),
                (sortie.strip().splitlines() or [""])[0][:120],
            ),
            "nothing-else-written": (
                etendues is not None and disque_intact(etendues),
                f"{len(etendues or [])} étendue(s) de données",
            ),
        },
    )
    return "marqué intact, rien d'autre d'écrit"


def ouvrir_vue(course):
    """Le chemin d'une image brute de la cible, en lecture seule : l'export
    FUSE de qemu-storage-daemon, sinon une copie creuse quand l'espace le
    permet. Echec("raw-view") sinon."""
    c = course.c
    with open(c["vue"], "wb"):
        pass
    proc = course.demarrer(
        "vue", argv_vue(c["cible"], c["vue"], c["pid_vue"]), c["journal_vue"]
    )
    fin = time.monotonic() + DELAI_VUE
    while time.monotonic() < fin and proc.poll() is None:
        if vue_montee(c["vue"]):
            course.vue = proc
            course.rapport["vue"] = "fuse"
            return c["vue"]
        time.sleep(1)
    arreter(proc)
    course.dire("      ⚠ export FUSE indisponible : copie brute creuse")
    code_info, info = course.lancer(
        ["qemu-img", "info", "-U", "--output=json", c["cible"]]
    )
    try:
        ecrit = int(json.loads(info).get("actual-size") or 0)
    except (ValueError, AttributeError):
        ecrit = 0
    libre = su.espace_libre(c["vm"])
    if code_info or libre is None or libre < ecrit + GARDE_DISQUE:
        raise Echec("raw-view")
    code, _ = course.lancer(argv_copie(c["cible"], c["copie"]), 3600)
    if code:
        raise Echec("raw-copy")
    course.rapport["vue"] = "copie"
    return c["copie"]


def fermer_vue(course):
    c = course.c
    if vue_montee(c["vue"]):
        course.lancer(["fusermount3", "-u", c["vue"]], 60)
    arreter(course.vue)
    course.vue = None


def etape_inspection(course):
    a, c = course.args, course.c
    vue = ouvrir_vue(course)
    try:
        code, sortie = course.lancer(["sfdisk", "-J", vue], 60)
        try:
            parts = partitions_brutes(json.loads(sortie)) if not code else []
        except ValueError:
            parts = []
        types = {}
        for p in parts:
            _c, export = course.lancer(
                ["blkid", "-p", "-O", str(p["debut"]), "-o", "export", vue], 60
            )
            types[p["node"]] = lire_export_blkid(export).get("TYPE", "")
        racine, _esp, defaut = choisir_partitions(parts, types)
        if defaut:
            raise Echec(defaut)
        source = source_debugfs(vue, racine["debut"])
        a_creer, lignes = plan_extraction(c["extrait"])
        for d in a_creer:
            os.makedirs(d, exist_ok=True)
        commandes = os.path.join(c["vm"], "debugfs.cmd")
        with open(commandes, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lignes) + "\n")
        _c, trace = course.lancer(["debugfs", "-f", commandes, source], 1800)
        with open(c["debugfs"], "a", encoding="utf-8") as fh:
            fh.write(trace)
        extension = None
        if a.profile == "home":
            lien = (
                f"/home/{UTILISATEUR}/.local/share/gnome-shell/extensions/"
                f"{EXTENSION_HOME}"
            )
            _c, sortie = course.lancer(
                ["debugfs", "-R", f"stat {lien}", source]
            )
            extension = type_debugfs(sortie)
        _c, carte = course.lancer(
            ["qemu-img", "map", "-U", "--output=json", c["cible"]], 600
        )
        try:
            etendues = etendues_donnees(json.loads(carte))
        except ValueError:
            etendues = None
        motifs = [
            course.mot_de_passe.encode(),
            course.valeur_reponses.encode(),
        ]
        trouves = motifs_trouves(vue, etendues, motifs) if etendues else None
    finally:
        fermer_vue(course)
    avis_attendu = None if a.online else bool(a.rtc_offset_days)
    res = controles_inspection(
        c["extrait"], course.ca_pem, a.online, avis_attendu
    )
    res["secret-absent-raw"] = (
        trouves == [],
        "illisible"
        if trouves is None
        else (
            "absent" if not trouves else f"trouvé ({len(trouves)} motif(s))"
        ),
    )
    if a.profile == "home":
        res["home-extension-link"] = (
            extension in ("symlink", "directory"),
            extension or "absent",
        )
    course.controles("inspection", res)
    return f"racine {racine['node']}, {len(etendues or [])} étendue(s) lues"


def etape_demarrage(course):
    a, c = course.args, course.c
    argv = argv_cible(c, course.noms["cible"], MEMOIRE_CIBLE_MIB, VCPUS)
    course.attendre_memoire(MEMOIRE_CIBLE_MIB)
    proc = course.demarrer("cible", argv, c["qemu_cible"])
    try:
        with open(c["pilote_cible"], "a", encoding="utf-8") as pilote:
            try:
                serie = Serie.ouvrir(c["socket_cible"], pilote)
            except OSError as souci:
                raise Echec("target-serial") from souci
            try:
                serie.connexion(UTILISATEUR, course.mot_de_passe)
            except TimeoutError as souci:
                raise Echec("target-login-prompt") from souci
            except ValueError as souci:
                raise Echec("target-login-refused") from souci
            try:
                res = controles_demarrage(serie, a.profile)
            except TimeoutError as souci:
                raise Echec("target-command-timeout") from souci
    finally:
        arreter(proc)
    course.controles("target-boot", res)
    return ", ".join(n for n in res)


ETAPES = (
    ("iso", etape_iso),
    ("payload", etape_paquet),
    ("key", etape_cle),
    ("install", etape_installation),
    ("disk-intact", etape_disque_intact),
    ("inspection", etape_inspection),
    ("target-boot", etape_demarrage),
)


def sautee(course, etape):
    """La raison de sauter `etape` dans ce scénario, ou None."""
    a = course.args
    if etape == "payload" and a.online:
        return "--online"
    if etape == "disk-intact" and not a.expect_refusal:
        return "no refusal"
    if etape in ("inspection", "target-boot") and a.expect_refusal:
        return "--expect-refusal"
    return None


def mener_etapes(course):
    """Chaque étape dans l'ordre ; la première qui tombe arrête la suite,
    marquée SKIPPED(after-<étape>)."""
    tombee = None
    for nom, fonction in ETAPES:
        raison = sautee(course, nom) or (f"after-{tombee}" if tombee else None)
        if raison:
            course.rapport["etapes"].append(
                ligne_etape(nom, "SKIPPED", raison)
            )
            continue
        course.dire(f"  ── {nom}")
        debut = time.monotonic()
        try:
            detail = fonction(course)
            ligne = ligne_etape(nom, "PASSED", "", time.monotonic() - debut)
            if detail:
                course.dire(f"  ✅ {nom} : {detail}")
        except Echec as echec:
            ligne = ligne_etape(
                nom, "FAILED", str(echec), time.monotonic() - debut
            )
            course.dire(f"  ❌ {nom} : {verdict_texte(ligne)}")
            tombee = nom
        except Exception as souci:  # noqa: BLE001
            # Une panne de l'outillage (fichier, sous-processus) est un
            # verdict de l'étape, pas une trace qui remplacerait le résumé.
            ligne = ligne_etape(
                nom,
                "FAILED",
                f"error-{type(souci).__name__}",
                time.monotonic() - debut,
            )
            course.dire(f"  ❌ {nom} : {verdict_texte(ligne)} : {souci}")
            tombee = nom
        course.rapport["etapes"].append(ligne)
        course.ecrire()


def processus_vivants(rapport, proc="/proc"):
    """Les processus du rapport encore en vie, et bien les siens."""
    return [
        p
        for p in rapport.get("processus") or []
        if processus_est_le_notre(
            cmdline_de(p.get("pid"), proc), p.get("marque")
        )
    ]


def tuer(pid):
    try:
        os.kill(int(pid), 15)
    except (OSError, ValueError, TypeError):
        return
    for _ in range(60):
        if not os.path.exists(f"/proc/{int(pid)}"):
            return
        time.sleep(1)
    try:
        os.kill(int(pid), 9)
    except OSError:
        pass


def defaire_processus(rapport, journal=None):
    """Arrête les processus du rapport encore en vie, démonte la vue ;
    rend ce qui reste debout."""
    for p in processus_vivants(rapport):
        dire(f"    arrêt {p['role']} ({p['pid']})", journal)
        tuer(p["pid"])
    vue = fichiers(rapport.get("dossier") or "")["vue"]
    if rapport.get("dossier") and vue_montee(vue):
        subprocess.run(["fusermount3", "-u", vue], capture_output=True)
    debout = [f"{p['role']} {p['pid']}" for p in processus_vivants(rapport)]
    if rapport.get("dossier") and vue_montee(vue):
        debout.append(f"vue {vue}")
    return debout


def nettoyer(course):
    """Le verdict « cleanup » : processus et vue arrêtés, puis (sauf
    --garder) les JETABLES retirés ; journaux, rapport et constructions
    restent pour --detruire."""
    debut = time.monotonic()
    course.dire("  ── cleanup")
    if course.vue is not None:
        fermer_vue(course)
    restes = defaire_processus(course.rapport, course.journal)
    if not course.args.garder:
        for cle in JETABLES:
            chemin = course.c.get(cle)
            if chemin and not retirer_arbre(chemin):
                restes.append(chemin)
    ligne = ligne_etape(
        "cleanup",
        "FAILED" if restes else "PASSED",
        ", ".join(restes)[:200],
        time.monotonic() - debut,
    )
    course.rapport["etapes"].append(ligne)
    course.ecrire()
    marque = "✅" if ligne["verdict"] == "PASSED" else "❌"
    course.dire(f"  {marque} cleanup : {verdict_texte(ligne)}")


def detruire(journal, dry_run=False):
    """--detruire : arrête ce que le dernier rapport nomme encore en vie
    et retire son dossier de course, après une confirmation « OUI ». Le
    catalogue n'est jamais touché : seul un dossier que dossier_sur()
    reconnaît part."""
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
    dossier = rapport.get("dossier") or ""
    for p in processus_vivants(rapport):
        dire(f"    processus {p['role']} ({p['pid']})", journal)
    sur = dossier_sur(dossier)
    if os.path.isdir(dossier):
        if sur:
            dire(f"    dossier   {dossier}", journal)
        else:
            dire(
                f"    ⛔ {dossier} n'est pas un dossier de course : gardé",
                journal,
            )
    if dry_run:
        dire("\n  --dry-run : rien ne sera défait.", journal)
        return 0
    if input("\n  Défaire tout cela ? (tapez OUI) : ").strip() != "OUI":
        dire("  annulé.", journal)
        return 1
    debout = defaire_processus(rapport, journal)
    if sur and not retirer_arbre(dossier):
        debout.append(dossier)
    if not sur and os.path.isdir(dossier):
        debout.append(dossier)
    if not debout:
        rapport["defait"] = True
        with open(chemin, "w", encoding="utf-8") as fh:
            json.dump(rapport, fh, indent=2, ensure_ascii=False)
        dire("\n  tout est défait.", journal)
        return 0
    dire(f"\n  ⚠ encore debout : {', '.join(debout)}", journal)
    return 1


# ---------------------------------------------------------------------------
# Le plan, les prérequis, la course.
# ---------------------------------------------------------------------------


OUTILS = (
    "qemu-system-x86_64",
    "qemu-img",
    "qemu-io",
    "qemu-storage-daemon",
    "fusermount3",
    "debugfs",
    "xorriso",
    "blkid",
    "sfdisk",
)


def resoudre_sources(course):
    """Pose course.iso et course.paquet (dossier) : l'option, sinon le
    plus récent du catalogue, lu seulement. Rend les raisons de ne pas
    partir."""
    a = course.args
    raisons = []
    if not a.build_iso:
        course.iso = a.iso or su.iso_erplibre_locale()
        if not course.iso or not os.path.isfile(course.iso):
            raisons.append("aucune ISO ERPLibre : --iso ou --build-iso")
    if not a.online and not a.build_payload:
        if a.payload:
            course.paquet = a.payload
        else:
            valides = [
                p
                for p in su.paquets_hors_ligne()
                if p["profil"] == a.profile and not p["erreurs"]
            ]
            course.paquet = valides[0]["dossier"] if valides else None
        if not course.paquet:
            raisons.append(
                f"aucun paquet hors ligne {a.profile} valide :"
                " --payload ou --build-payload"
            )
    return raisons


def annoncer(course):
    a = course.args
    course.dire(f"  journal : {course.journal}")
    course.dire(f"  dossier de course : {course.c['dossier']}")
    course.dire(
        f"  profil {a.profile}, {'en ligne' if a.online else 'hors ligne'}"
        + (", refus attendu" if a.expect_refusal else "")
        + (
            f", horloge reculée de {a.rtc_offset_days} j"
            if a.rtc_offset_days
            else ""
        )
    )
    course.dire(
        "  ISO : "
        + ("construite par build_iso.py" if a.build_iso else str(course.iso))
    )
    if not a.online:
        course.dire(
            "  paquet : "
            + (
                "fabriqué par offline_payload.py"
                if a.build_payload
                else str(course.paquet)
            )
        )
    course.dire(
        f"  VM : {a.memory} Mio, {VCPUS} vCPU, cible"
        f" {disque_virtuel_gib(a.profile, a.disk_gib)} Gio qcow2, UEFI"
    )


def montrer_commandes(course):
    """Les commandes du plan, réponses masquées ; rien n'est lancé."""
    a, c = course.args, dict(course.c)
    if a.build_iso:
        course.dire("  $ " + " ".join(argv_construction_iso(c, a.branch)))
    if a.build_payload:
        graine = su.GRAINE_GIT if os.path.isdir(su.GRAINE_GIT) else None
        iso = course.iso or os.path.join(c["iso"], "<iso>")
        course.dire(
            "  $ "
            + " ".join(argv_fabrique(c, a.profile, iso, a.branch, graine))
        )
    c["cle_image"] = (
        course.iso if a.online else os.path.join(c["cle"], "<dérivée>.iso")
    )
    doc = reponses(a.profile, "<mot-de-passe>", a.online, a.expect_refusal)
    rtc = base_rtc(
        datetime.datetime.now(datetime.timezone.utc), a.rtc_offset_days
    )
    argv = argv_installation(
        c,
        ligne_noyau("<uuid>", doc),
        course.noms["installation"],
        a.memory,
        VCPUS,
        en_ligne=a.online,
        rtc=rtc,
    )
    course.dire("  $ " + " ".join(masquer(argv)))
    if not a.expect_refusal:
        course.dire(
            "  $ " + " ".join(argv_vue(c["cible"], c["vue"], c["pid_vue"]))
        )
        course.dire(
            "  $ "
            + " ".join(
                argv_cible(c, course.noms["cible"], MEMOIRE_CIBLE_MIB, VCPUS)
            )
        )


def prerequis(course):
    """Les raisons de ne pas partir ; [] si la course peut partir. Rien
    n'est créé ici."""
    a = course.args
    raisons = []
    autres = autre_descente()
    if autres:
        raisons.append(
            f"un autre test long tourne ({', '.join(map(str, autres))})"
        )
    manquants = [o for o in OUTILS if not shutil.which(o)]
    if manquants:
        raisons.append("outils absents : " + ", ".join(manquants))
    if not os.access("/dev/kvm", os.R_OK | os.W_OK):
        raisons.append("/dev/kvm inaccessible")
    for f in (OVMF_CODE, OVMF_VARS):
        if not os.path.isfile(f):
            raisons.append(f"OVMF absent : {f}")
    if "," in course.c["dossier"] or " " in course.c["dossier"]:
        raisons.append(
            "le dossier de course ne doit porter ni virgule ni espace"
        )
    octets_iso = (
        os.path.getsize(course.iso)
        if course.iso and os.path.isfile(course.iso)
        else 0
    )
    octets_image = 0
    if course.paquet and not a.build_payload:
        p = su.paquet_hors_ligne(course.paquet)
        if p is None:
            raisons.append(f"{course.paquet} : aucune image de paquet")
        else:
            if p["erreurs"]:
                raisons.append(f"paquet invalide : {', '.join(p['erreurs'])}")
            if p["profil"] != a.profile:
                raisons.append(
                    f"paquet du profil {p['profil']}, pas {a.profile}"
                )
            octets_image = p["taille"]
    besoin = espace_requis(
        a.profile,
        octets_iso,
        octets_image,
        a.build_iso,
        a.build_payload,
        a.online,
    )
    libre = su.espace_libre(dossier_longtest())
    if libre is not None and libre < besoin:
        raisons.append(
            f"{libre // GIO} Gio libres, il en faut {besoin // GIO}"
            f" (dont {GARDE_DISQUE // GIO} laissés à l'hôte)"
        )
    return raisons


def _parseur():
    parseur = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parseur.add_argument("--profile", choices=PROFILS, default=PROFIL_DEFAUT)
    parseur.add_argument(
        "--iso", help="ISO ERPLibre (défaut : la plus récente du catalogue)"
    )
    parseur.add_argument(
        "--build-iso",
        action="store_true",
        help="construire l'ISO (build_iso.py)",
    )
    parseur.add_argument(
        "--payload", help="dossier du paquet hors ligne (défaut : catalogue)"
    )
    parseur.add_argument(
        "--build-payload",
        action="store_true",
        help="fabriquer le paquet (offline_payload.py)",
    )
    parseur.add_argument("--branch", help="branche ERPLibre des constructions")
    parseur.add_argument(
        "--online", action="store_true", help="installer depuis les miroirs"
    )
    parseur.add_argument(
        "--rtc-offset-days",
        type=int,
        help="reculer l'horloge matérielle : l'avis d'horloge devient exigé",
    )
    parseur.add_argument(
        "--expect-refusal",
        action="store_true",
        help="répondre un autre profil : refus 28 attendu, disque intact",
    )
    parseur.add_argument("--memory", type=int, default=MEMOIRE_INSTALL_MIB)
    parseur.add_argument(
        "--disk-gib", type=int, help="taille virtuelle du disque cible"
    )
    parseur.add_argument(
        "--timeout-min", type=int, default=DELAI_INSTALLATION_MIN
    )
    parseur.add_argument(
        "--garder", action="store_true", help="garder disques et clé"
    )
    parseur.add_argument("--dry-run", action="store_true")
    parseur.add_argument("--detruire", action="store_true")
    return parseur


def mener(argv):
    parseur = _parseur()
    args = parseur.parse_args(argv)
    refus = options_incompatibles(args)
    if refus:
        parseur.error("; ".join(refus))

    journal, chemin, horodatage, dossier = chemins_de_course()
    if args.detruire:
        return detruire(journal, dry_run=args.dry_run)

    if args.dry_run:
        chemin = chemin[:-5] + "-dryrun.json"
    course = Course(args, journal, chemin, horodatage, dossier)
    raisons = resoudre_sources(course)
    annoncer(course)
    if args.dry_run:
        montrer_commandes(course)
        for raison in raisons:
            course.dire(f"  ⚠ {raison}")
        course.ecrire()
        course.dire(f"  rapport : {chemin}")
        course.dire("  --dry-run : rien n'a été créé.")
        return 0

    raisons += prerequis(course) if not raisons else []
    if raisons:
        for raison in raisons:
            course.dire(f"  ✗ {raison}")
        course.dire("  la course ne part pas : rien n'a été touché.")
        return 1
    # Le rapport nomme le dossier AVANT qu'il existe : une course tuée
    # pendant sa création laisse quand même de quoi la défaire.
    course.ecrire()
    os.makedirs(course.c["vm"], exist_ok=True)
    course.dire(f"  rapport : {chemin}")
    try:
        mener_etapes(course)
    finally:
        nettoyer(course)
    for ligne in resume(course.rapport["etapes"]):
        course.dire(ligne)
    code = code_sortie(course.rapport["etapes"])
    course.dire(
        f"  {'✅ OK' if code == 0 else '❌ KO'} — {OUTIL} {args.profile}"
    )
    if args.garder:
        course.dire("  disques et clé gardés : --detruire les retire")
    return code


if __name__ == "__main__":
    sys.exit(mener(sys.argv[1:]))
