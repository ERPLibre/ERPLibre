#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Ce qui limite les performances d'un hôte Proxmox VE, ou de tout serveur
Linux : processeur, mémoire, disques, réseau, ZFS et invités, mesurés sur
une durée choisie, puis un verdict par ressource, la réponse à « des
disques SSD sont-ils justifiés ? » et les réglages à envisager.

Ce que l'outil écrit
--------------------
Sans `--apply`, l'outil ne change aucun réglage : chaque réglage proposé
est AFFICHÉ, avec la commande qui le ferait et la raison, et n'est jamais
exécuté. Il n'écrit alors que trois choses, toutes nommées ici :

- le CSV de `--csv`, à l'endroit demandé ;
- en root, son fichier d'état `/var/lib/erplibre-host-audit/state.json`
  (ETAT_DOSSIER, dossier 0700, fichier 0600, remplacé d'un bloc par un
  renommage) : les compteurs qui annoncent une panne — attributs SMART,
  erreurs des pools — gardés d'un passage à l'autre pour en voir la
  hausse. `--no-state` ne le lit ni ne l'écrit, `--remove-state` le
  retire ;
- avec `--io-latency` seulement, `kernel.task_delayacct`, passé à 1 le
  temps de la mesure s'il valait 0, puis remis à 0 par un `finally`,
  même sur Ctrl-C, SIGTERM ou SIGHUP.

`--apply` (root) y ajoute les réglages RÉVERSIBLES pris parmi les conseils
de ce passage, et eux seuls : un sysctl, un paramètre de module, un
ordonnanceur d'E/S (valeurs du noyau en marche, perdues au redémarrage)
et une propriété ZFS de REGLAGES_ZFS, chacun avec sa valeur précédente lue
d'abord. La liste complète est affichée, puis UNE confirmation au
terminal (`--yes` la saute) ; le script d'annulation
(`ETAT_DOSSIER/undo-AAAAMMJJ-HHMMSS.sh`, 0700) est écrit AVANT le premier
changement et son chemin affiché. Un échec arrête la suite et redonne la
commande d'annulation (code CODE_APPLICATION_ECHOUEE). Jamais de
suppression, d'installation de paquet, d'unité systemd ni de fichier de
démarrage (sysctl.d, modprobe.d, initramfs) ; un dataset qui porte le
disque d'un invité en marche, ou dont l'état est inconnu, n'est pas
touché, ni un dataset parent dont un tel disque hérite la propriété.

Aucune
commande de suppression n'est proposée pour les sauvegardes, et aucune
destruction ZFS, même simulée, n'est lancée. Il lit `/proc` et `/sys` à
chaque échantillon (quelques petits fichiers, dont un par dataset ZFS
d'invité), et ne lance qu'UNE fois chacune des commandes `pveversion`,
`zpool`, `zfs` (propriétés, puis liste des instantanés) et `smartctl`
(celle-ci seulement en root), avec un délai ; `zpool iostat -y` tourne en
arrière-plan le temps de la mesure, au pas des échantillons. Il lit aussi,
sans les modifier, la configuration des invités, les stockages et les jobs
de sauvegarde, `/etc/vzdump.conf`, les liens de `/dev/zvol`, l'index des
tâches de Proxmox et, par un parcours borné, les dossiers de sauvegardes ;
`pvesm list` n'est lancé que pour un stockage qui garde des sauvegardes
dans un sous-dossier, et `stat -f` (DELAI_SONDE_S) que pour un stockage
en réseau, avant de parcourir son dossier.

Modes et options qui élargissent la lecture
-------------------------------------------
- `--health` : la santé en quelques secondes, sans mesure (disques et
  hausse de leurs compteurs depuis le passage précédent, pools, RAID,
  messages du noyau, espace, sauvegardes, services d'alerte) ; codes de
  sortie 0 sain, 1 à surveiller, 3 problème (2 reste « impossible »).
- `--raw-state` : l'état brut de l'hôte sur stdout (sorties de commandes
  de lecture, fichiers de configuration, configurations des invités), les
  valeurs d'allure secrète masquées ; rien n'est mesuré.
- `--inside` : un script de lecture lancé dans chaque invité en marche
  (`pct exec`, ou `qm guest exec` quand l'agent est activé), puis les
  compteurs PostgreSQL des conteneurs qui le font tourner, lus au début et
  à la fin de la mesure dans des transactions en lecture seule.
- `--io-latency` : l'attente des E/S bloc par processus et par invité
  (comptabilité des délais du noyau), et les outils eBPF `biolatency` et
  `zfsslower` quand ils sont installés ; sautés proprement sinon.
- `--parent-files` : les fichiers posés à même un dataset parent, hors de
  tout invité, par un parcours borné (FICHIERS_PARENT_ENTREES_MAX entrées
  ou FICHIERS_PARENT_DELAI_S secondes, même système de fichiers, liens non
  suivis).
- `--collect` : les commandes de lecture que le code attache aux conseils
  (des argv construits ici, jamais une chaîne analysée), lancées une fois
  chacune avec un délai, et leur sortie ajoutée au rapport.

Un seul fichier
---------------
Bibliothèque standard seulement, aucun import local, syntaxe Python 3.7 :
le fichier s'envoie tel quel au python3 d'un hôte, sans rien y copier :

    ssh -T hote python3 -I - --duration 10m < host_perf_audit.py

Les messages sont en anglais ; le menu qui le lance est traduit.

Déroulement
-----------
1. L'outil baisse sa propre priorité (`os.nice(10)`, classe d'E/S idle par
   `ionice` s'il existe) ; rien de cela n'est fatal.
2. Les faits lus une fois : noyau, processeur, mémoire, disques (type,
   modèle, ordonnanceur), RAID logiciel, pools ZFS (disques, erreurs,
   âge du scrub), santé et attributs SMART, noms des invités dans
   `/etc/pve`, tâches de l'hôte qui chargent le disque (relues à la fin).
3. Un échantillon toutes les `--interval` secondes pendant `--duration` :
   deux instantanés successifs donnent des taux. Ctrl-C arrête la mesure
   et le rapport porte sur les échantillons pris.
4. L'analyse : verdicts, espace des pools et instantanés anciens,
   datasets PostgreSQL, configuration des invités, sauvegardes vzdump.
5. Le rapport (texte, ou `--json` aux clés stables) ; `--csv FICHIER`
   garde aussi les échantillons bruts.

La progression part sur stderr au moins chaque minute, même sans
terminal : par `ssh -T`, elle garde la connexion vivante, et un processus
distant dont le client est parti reçoit EPIPE à l'écriture suivante et
s'arrête.

Profil d'hôte
-------------
`--profile FICHIER` lit les réglages de la mesure (durée, intervalle,
invités, nombre d'invités affichés, verbosité) dans un profil JSON
`{"version": 1, "host": ..., "host_perf_audit": {...}}`. Aucun profil
n'est cherché sans cette option : un hôte distant n'a pas le fichier, le
menu y développe le profil en arguments explicites. Le lecteur suit les
règles de `script/lib_ops/profil.py` sans l'importer : la ligne de
commande gagne, une clé inconnue est signalée puis ignorée, un fichier
inscriptible par tous, un lien symbolique ou un caractère de contrôle est
refusé.

Codes de sortie : 0 audit mené à terme (y compris interrompu par Ctrl-C,
même sans échantillon) ; 2 impossible (pas un `/proc` Linux, arguments,
profil refusé, CSV non inscriptible, fichier d'état non retiré, `--apply`
hors root, sans terminal pour confirmer ou sans script d'annulation) ;
130 Ctrl-C avant le début de la mesure ou pendant `--apply` ; avec
`--health`, 1 à surveiller et 3 problème ; 4 `--apply` arrêté par un
échec après un premier changement.

L'option cachée `--root DOSSIER` préfixe chaque chemin lu (`/proc`, `/sys`,
`/etc/pve`, `/dev`, `/run`) : elle sert aux tests, qui bâtissent une
arborescence inventée.
"""

from __future__ import annotations

import argparse
import base64
import csv
import datetime
import glob
import json
import math
import os
import re
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time

OUTIL = "host_perf_audit"
SCHEMA = 1

# Durée de mesure admise, en secondes : une seconde suffit à un essai, sept
# jours couvrent un cycle hebdomadaire (sauvegardes du dimanche comprises).
DUREE_MIN_S = 1
DUREE_MAX_S = 7 * 86400
INTERVALLE_DEFAUT_S = 5.0
# Nombre d'échantillons gardés en mémoire au plus : l'intervalle est relevé
# pour que la durée demandée tienne dans cette borne.
ECHANTILLONS_MAX = 2880
# Écart minimal entre deux lignes de progression sur stderr.
PROGRES_MIN_S = 60.0
# Sous cette durée, le rapport rappelle que les pointes quotidiennes
# (sauvegardes, heures chargées) n'ont pas pu être vues.
MESURE_COURTE_S = 1800
DELAI_COMMANDE_S = 20
DELAI_SMART_S = 15
DELAI_IONICE_S = 5
# Attente d'une commande tuée à son délai : au-delà, elle est abandonnée.
ATTENTE_KILL_S = 1
# Lignes gardées de la sortie d'un traceur lu en continu (Vidange) ; les
# suivantes sont comptées, pas gardées.
VIDANGE_LIGNES_MAX = 100000
# Ajoutés au PATH hérité pour trouver une commande : Debian et Proxmox
# installent zpool, zfs et smartctl dans /usr/sbin ou /sbin, absents du
# PATH d'un compte non root et de celui que sshd donne par défaut.
CHEMINS_ADMIN = ("/usr/sbin", "/sbin")

# --- Seuils du verdict --------------------------------------------------
# PSI « some » : % du temps où au moins une tâche attendait la ressource.
# PSI « full » : % du temps où TOUTES les tâches attendaient.
CPU_PSI_ATTN = 10.0  # attente d'un processeur, moyenne
CPU_PSI_LIMITE = 25.0
CPU_OCCUPE_ATTN = 90.0  # % d'occupation au 95e centile
# Charge Linux (loadavg) par cœur, au 95e centile. Elle compte aussi les
# tâches bloquées sur une E/S : signal secondaire, qui ne mène à
# « limiting » que si PSI manque.
CHARGE_PAR_COEUR_ATTN = 1.0
CHARGE_PAR_COEUR_LIMITE = 2.0
VOL_LIMITE = 5.0  # « steal » : temps pris par un autre hyperviseur, %
MEM_PSI_ATTN = 2.0
MEM_PSI_LIMITE = 10.0
MEM_DISPO_MIN_PCT = 5.0  # MemAvailable minimal, en % de MemTotal
# Échange actif : pages lues ET écrites dans le swap, moyenne en Kio/s.
SWAP_ACTIF_KIB_S = 256.0
SWAP_UTILISE_CONSEIL_KIB = 512 * 1024
SWAPPINESS_CIBLE = 10
# Avec une zram, swapper coûte une compression en RAM, moins que de relire
# depuis le disque le cache de pages évincé : 100 pèse les deux à égalité.
# Sous 60, le noyau jette le cache plutôt que de swapper et la zram reste
# presque vide. Mêmes valeurs que « TODO › Execute › System › Swap memory »
# d'ERPLibre, qui règle le poste où il tourne.
SWAPPINESS_ZRAM = 100
SWAPPINESS_ZRAM_MIN = 60
# Les dossiers de sysctl.d dans l'ordre de systemd-sysctl : un nom présent
# dans plusieurs ne compte que dans le premier, puis les noms s'appliquent
# par ordre lexical et le dernier qui fixe une clé l'emporte.
DOSSIERS_SYSCTL = (
    "/etc/sysctl.d",
    "/run/sysctl.d",
    "/usr/local/lib/sysctl.d",
    "/usr/lib/sysctl.d",
    "/lib/sysctl.d",
)
# systemd-sysctl ne lit pas /etc/sysctl.conf : il ne compte au démarrage
# que relié dans sysctl.d (99-sysctl.conf). Sans systemd-sysctl, procps
# l'applique après sysctl.d ; avec, seul « sysctl --system » le lit encore.
SYSCTL_CONF = "/etc/sysctl.conf"
BINAIRES_SYSTEMD_SYSCTL = (
    "/usr/lib/systemd/systemd-sysctl",
    "/lib/systemd/systemd-sysctl",
)
# Le fichier conseillé quand aucun fichier de /etc ne fixe la clé, le même
# que celui de « Swap memory » : « 99-zz- » se classe après les fichiers
# des paquets et les autres « 99- », un « 90- » serait écrasé par lui.
NOM_SYSCTL = "99-zz-swap.conf"
IO_PSI_ATTN = 5.0
IO_PSI_LIMITE = 15.0
IO_FULL_LIMITE = 5.0
# Utilisation d'un disque ROTATIF au 95e centile. Un SSD ou un NVMe sert
# plusieurs requêtes à la fois : 100 % d'utilisation n'y dit pas la
# saturation, il n'est jugé que sur son attente et sur PSI.
UTIL_ATTN = 60.0
UTIL_LIMITE = 85.0
ATTENTE_HDD_LENTE_MS = 25.0  # attente par opération, 95e centile
ATTENTE_SSD_LENTE_MS = 5.0
# Une attente n'est comptée que dans un échantillon qui a eu au moins ce
# nombre d'opérations par seconde : sur une opération isolée elle ne dit
# rien.
OPS_MIN_ATTENTE = 0.5
# Un disque rotatif « porte de la charge » s'il est dans les données d'un
# pool, ou si son utilisation au 95e centile atteint ce seuil.
ACTIVITE_UTIL_P95_MIN = 5.0
# Part de l'utilisation (ou du débit) mesurée que les disques rotatifs
# doivent porter pour que la pression d'E/S de l'hôte leur soit imputée.
PART_ROTATIFS_MAJORITE = 0.5
# ARC de ZFS : part maximale de la RAM quand la mémoire est tendue, cible
# d'une réduction, taux de succès bas, RAM libre jugée large.
ARC_PART_MAX_SI_TENDU = 0.5
ARC_PART_CIBLE_BAISSE = 0.25
ARC_SUCCES_BAS_PCT = 85.0
ARC_DISPO_LARGE = 0.3
ARC_PART_CIBLE_HAUSSE = 0.5
POOL_PLEIN_ATTN = 80  # % utilisé : l'allocation ralentit au-delà
POOL_PLEIN_HAUT = 90
POOL_FRAG_CONSEIL = 50
SYNCQ_LENTE_MS = 20.0  # attente des écritures synchrones d'un pool
# Utilisation d'un lien réseau au 95e centile, en % de sa vitesse.
RESEAU_ATTN_PCT = 70.0
RESEAU_LIMITE_PCT = 90.0
# Au plus ce nombre de conseils de dataset (compression, atime).
CONSEILS_DATASETS_MAX = 6
# Âge maximal du dernier scrub d'un pool, en jours : au-delà, la
# vérification mensuelle n'a pas tourné et une erreur cachée dans un bloc
# rarement lu n'est trouvée qu'au moment où il faut le relire.
SCRUB_AGE_MAX_J = 40
# Attributs SMART dont la valeur brute annonce une panne dès qu'elle quitte
# 0, avant que le verdict global ne passe à FAILED. 197 et 198 comptent des
# secteurs déjà illisibles : leurs données sont peut-être perdues.
ATTRIBUTS_SMART = {
    5: "reallocated sectors",
    187: "reported uncorrectable errors",
    197: "sectors pending reallocation",
    198: "offline uncorrectable sectors",
}
ATTRIBUTS_SMART_GRAVES = (197, 198)
# Attente minimale, en % de son temps, pour nommer « l'invité qui a le plus
# attendu le disque » : en dessous, l'arrondi afficherait 0.0 %.
ATTENTE_INVITE_MIN_PCT = 0.05
# « Pas toute la journée » : une heure compte avec au moins
# HEURE_ECHANTILLONS_MIN échantillons dont les intervalles couvrent
# HEURE_COUVERTURE_MIN de l'heure (une première ou dernière heure entamée
# ne dit rien, et une rafale de quelques secondes y pèserait autant qu'une
# heure entière), il en faut HEURES_MIN, et le pire quart des heures doit
# porter PART_HEURES_CONCENTREES de l'attente pendant que les autres
# restent sous IO_PSI_ATTN.
HEURE_ECHANTILLONS_MIN = 5
HEURE_COUVERTURE_MIN = 0.8
HEURES_MIN = 3
PART_HEURES_CONCENTREES = 0.6
# Sans sauvegarde réussie depuis ce nombre de jours, aucun invité n'a de
# copie récente à restaurer.
SAUVEGARDE_AGE_MAX_J = 7
# Valeurs de « lock: » qu'une tâche interrompue laisse derrière elle. Les
# autres sont des états voulus et durables : « suspended » garde la mémoire
# d'une VM hibernée (le retirer fait démarrer à froid et perd cette
# mémoire), « mounted » suit un `pct mount` jusqu'au `pct unmount`.
VERROUS_DE_TACHE = (
    "backup",
    "snapshot",
    "snapshot-delete",
    "rollback",
    "clone",
    "create",
    "migrate",
    "disk",
    "copy",
    "fstrim",
)
# Tâches de clonage : leur UPID porte l'invité SOURCE, le verrou est posé
# sur la configuration de l'invité cible.
TYPES_TACHES_CLONE = ("qmclone", "vzclone")
# Tâches Proxmox (type de l'UPID) qui lisent ou écrivent des disques entiers.
TYPES_TACHES_DISQUE = (
    "vzdump",
    "vzsnapshot",
    "qmsnapshot",
    "vzdelsnapshot",
    "qmdelsnapshot",
    "vzrestore",
    "qmrestore",
    "qmclone",
    "vzclone",
    "imgcopy",
)
# Processus de l'hôte qui lisent ou écrivent beaucoup quand ils tournent :
# sauvegarde, copie, compression. zfs et zpool ne comptent qu'avec un
# sous-commande qui parcourt des données (send, receive, scrub, destroy).
TACHES_HOTE_CONNUES = (
    "vzdump",
    "rsync",
    "zstd",
    "lzop",
    "pigz",
    "gzip",
    "tar",
    "dd",
    "fstrim",
    "proxmox-backup-client",
    "vma",
    "borg",
    "restic",
    "rclone",
)
# Le noyau tronque /proc/PID/comm à 15 caractères (TASK_COMM_LEN 16) :
# « proxmox-backup-client » s'y lit « proxmox-backup- ». Le nom tronqué
# mène au nom complet.
TACHES_HOTE_PAR_COMM = {n[:15]: n for n in TACHES_HOTE_CONNUES}
RE_ZFS_PARCOURT = re.compile(r"\b(send|receive|recv|scrub|destroy)\b")
RE_VZDUMP_TACHE = re.compile(r":vzdump:(\d*):")
# Les cgroups de premier niveau dont l'attente d'E/S départage les invités
# (lxc, qemu.slice) des services de l'hôte (system.slice, sauvegardes
# comprises) et des sessions (user.slice).
GROUPES_CGROUP = ("lxc", "qemu.slice", "system.slice", "user.slice")
# Un dataset ou un zvol d'invité Proxmox : vm-ID-disk-N, subvol-ID-disk-N,
# base-ID-disk-N (modèle), vm-ID-state-… (état de RAM), vm-ID-cloudinit.
RE_DATASET_INVITE = re.compile(
    r"(?:^|/)(?:vm|subvol|base)-(\d+)-(?:disk|state|cloudinit)"
)
# Les compteurs d'un objset ZFS, dans l'ordre gardé par invité.
CLES_OBJSET = ("reads", "nread", "writes", "nwritten")
# Un compteur de « zpool status » : 0, 12, 1.5K…
RE_COMPTEUR_ZPOOL = re.compile(r"^\d+(?:\.\d+)?[KMGTPE]?$")
# La date de fin d'un scrub, écrite par ctime() : jamais traduite.
RE_SCRUB_FINI = re.compile(
    r"scrub repaired .* on \w{3} (\w{3}) +(\d+) (\d\d):(\d\d):(\d\d) (\d{4})"
)
MOIS = {
    "Jan": 1,
    "Feb": 2,
    "Mar": 3,
    "Apr": 4,
    "May": 5,
    "Jun": 6,
    "Jul": 7,
    "Aug": 8,
    "Sep": 9,
    "Oct": 10,
    "Nov": 11,
    "Dec": 12,
}
# iothread=1 ne donne un fil d'E/S par disque SCSI qu'avec ce contrôleur.
SCSIHW_FIL_PAR_DISQUE = "virtio-scsi-single"
# Un lien de partition d'un zvol dans /dev/zvol : vm-120-disk-0-part1.
RE_PARTITION_ZVOL = re.compile(r"-part\d+$")
# Disque de conteneur presque plein : moins de DISQUE_PART_LIBRE de son
# refquota libre (HIGH sous DISQUE_PART_LIBRE_GRAVE), ou moins de
# DISQUE_LIBRE_MIN_OCTETS et moins de DISQUE_PART_LIBRE_PETIT : un petit
# disque n'a pas besoin d'atteindre 10 % pour arrêter PostgreSQL.
DISQUE_PART_LIBRE = 0.10
DISQUE_PART_LIBRE_GRAVE = 0.05
DISQUE_LIBRE_MIN_OCTETS = 2 * 2**30
DISQUE_PART_LIBRE_PETIT = 0.30
# Agrandissement proposé : un quart du refquota, au moins AGRANDIR_MIN_GIB.
AGRANDIR_PART = 0.25
AGRANDIR_MIN_GIB = 5
# Plus gros datasets montrés par pool, et taille propre minimale.
DATASETS_ESPACE_MAX = 6
DATASET_ESPACE_MIN_OCTETS = 2**30
# Un instantané d'invité plus vieux que ce nombre de jours n'est plus un
# retour en arrière utile, seulement de la place gardée. Les instantanés de
# réplication (« __… ») et « vzdump » appartiennent à leur outil.
INSTANTANE_VIEUX_J = 60
INSTANTANES_COMMANDES_MAX = 10
# PostgreSQL lit et écrit des pages de 8 Kio : un recordsize de 16K évite
# de relire et de réécrire un bloc de 128K pour chaque page modifiée.
PG_RECORDSIZE = 16384
PG_DOSSIER = "/var/lib/postgresql"
# Un fichier de sauvegarde vzdump : type, invité, date locale.
RE_SAUVEGARDE = re.compile(
    r"^vzdump-(lxc|qemu)-(\d+)-(\d{4})_(\d\d)_(\d\d)-(\d\d)_(\d\d)_(\d\d)"
    r"\.(?:tar|vma|tgz)(?:\.\w+)?$"
)
# Parcours d'un dossier de sauvegardes : sous-dossiers jusqu'à cette
# profondeur, au plus ce nombre d'entrées, pour qu'un arbre énorme ne
# charge jamais les disques mesurés.
SAUVEGARDES_PROFONDEUR = 3
SAUVEGARDES_ENTREES_MAX = 20000
# Un autre fichier du dossier de sauvegardes est signalé à partir de cette
# taille (image ISO, copie manuelle).
AUTRE_GROS_FICHIER_OCTETS = 100 * 2**20
# Sans rétention, une sauvegarde par invité au moins à partir de ce nombre
# dans le dossier, ou un pool rempli, donne un conseil.
SAUVEGARDES_SANS_RETENTION_MIN = 4
# Part du pool au-delà de laquelle les sauvegardes « remplissent » un pool
# plein.
SAUVEGARDES_PART_POOL = 0.3
# Sauvegardes au-delà de la rétention : HIGH à partir de cette place.
SAUVEGARDES_EN_TROP_OCTETS = 100 * 2**30
# Un dossier « vzdumptmp… » plus vieux que ce délai vient d'une sauvegarde
# interrompue.
RESTE_ABANDONNE_S = 86400
# Sauvegardes récentes montrées : ce nombre de jours, au plus ce nombre.
TACHES_RECENTES_J = 3
TACHES_RECENTES_MAX = 12
# Chemins montrés par liste (sauvegardes cachées, en trop).
CHEMINS_MONTRES_MAX = 10
# Stockages Proxmox et systèmes de fichiers en réseau (ou FUSE, préfixe
# « fuse. ») : un serveur arrêté sous un montage « hard » bloque sans fin
# toute lecture du dossier, dans un sommeil que rien n'interrompt. Leur
# dossier n'est parcouru qu'après une sonde `stat -f` lancée dans un
# processus enfant et abandonnée après DELAI_SONDE_S.
STOCKAGES_RESEAU = ("nfs", "cifs", "glusterfs", "cephfs")
FS_RESEAU = ("nfs", "nfs4", "cifs", "smb3", "smbfs", "glusterfs", "ceph")
DELAI_SONDE_S = 10
# `pvesm list` interroge chaque stockage : plus lent qu'une commande zpool.
DELAI_PVESM_S = 60
# Invité qui écrit beaucoup sur un pool rotatif : au moins cette part des
# écritures des invités et ce nombre d'écritures par seconde.
ECRIVAIN_PART_MIN = 0.25
ECRIVAIN_OPS_MIN = 5.0
# Mémoire promise aux invités en marche sur un hôte ZFS : au-delà de cette
# part, il reste peu de RAM pour l'ARC, qui rend des HDD supportables.
MEMOIRE_PROMISE_ZFS_PART = 0.8
CT_PETITE_MEMOIRE_MIO = 1024
VM_GROSSE_MEMOIRE_MIO = 16384
# Cartes réseau émulées : virtio coûte moins de processeur à l'hôte.
CARTES_EMULEES = ("e1000", "e1000e", "rtl8139")

# --- État entre deux passages -------------------------------------------
# Le fichier d'état de l'hôte audité, écrit par root seul : dossier 0700,
# fichier 0600. Il garde les compteurs qui annoncent une panne (attributs
# SMART, erreurs READ/WRITE/CKSUM des pools) pour que le passage suivant en
# voie la hausse ; aucune mesure de performance n'y est gardée.
ETAT_DOSSIER = "/var/lib/erplibre-host-audit"
ETAT_FICHIER = "state.json"
ETAT_VERSION = 1
ETAT_TAILLE_MAX = 1024 * 1024
# Attributs SMART suivis par --health et par l'état : ceux d'ATTRIBUTS_SMART,
# plus deux qui ne disent une panne que lorsqu'ils AUGMENTENT (un vieux
# câble a pu laisser des erreurs CRC une fois pour toutes).
ATTRIBUTS_SANTE = {
    5: "reallocated sectors",
    187: "reported uncorrectable errors",
    188: "command timeouts",
    197: "sectors pending reallocation",
    198: "offline uncorrectable sectors",
    199: "interface CRC errors (cable)",
}
ATTRIBUTS_HAUSSE_SEULE = (188, 199)
# Lignes « SMART/Health Information » d'un NVMe : (libellé de smartctl, clé).
CHAMPS_NVME = (
    ("Critical Warning", "critical"),
    ("Media and Data Integrity Errors", "media"),
    ("Percentage Used", "used"),
    ("Available Spare", "spare"),
    ("Power On Hours", "hours"),
    ("Temperature", "temp"),
)
NVME_USURE_PCT = 90
NVME_RESERVE_PCT = 10
DISQUE_CHAUD_C = 55
# Âge d'un disque (heures sous tension) à partir duquel un HDD entre dans
# les années où les pannes deviennent fréquentes : un disque de rechange
# est conseillé.
DISQUE_VIEUX_H = 5 * 8766

# --- Santé (--health) ---------------------------------------------------
NIVEAUX_SANTE = ("ok", "info", "watch", "problem")
CODES_SANTE = {"ok": 0, "info": 0, "watch": 1, "problem": 3}
# Messages du noyau des dernières 24 h qui disent un disque en difficulté
# ou une tâche bloquée sur une E/S.
RE_NOYAU_DISQUE = re.compile(
    r"I/O error|[Mm]edium [Ee]rror|critical (?:target|medium) error"
    r"|ata\d+(?:\.\d+)?: (?:failed command|exception|hard resetting)"
    r"|blocked for more than \d+ seconds|nvme\d+: .*timeout"
    r"|zio pool=.* error=|EXT4-fs error|XFS .*corrupt"
)
RE_NOYAU_GRAVE = re.compile(r"I/O error|[Mm]edium [Ee]rror|critical")
DELAI_JOURNAL_S = 30
RACINE_PART_LIBRE = 0.10
RACINE_PART_LIBRE_GRAVE = 0.05
# Sauvegardes : échecs comptés sur ce nombre de jours, et délai au-delà
# duquel un job actif sans sauvegarde réussie est signalé.
SANTE_ECHECS_J = 3
SANTE_SAUVEGARDE_J = 2
# Services qui surveillent l'hôte entre deux passages : (unité, raison).
SERVICES_ALERTE = (
    (
        "smartmontools",
        "the disks are not watched between two runs of this audit",
    ),
    ("zfs-zed", "ZFS errors are not reported when they happen"),
)

# --- État brut (--raw-state) ----------------------------------------------
# Commandes de lecture : (titre, argv). smartctl s'ajoute par disque en root.
COMMANDES_BRUTES = (
    ("zpool list", ("zpool", "list", "-v")),
    ("zpool status", ("zpool", "status", "-v")),
    ("zpool iostat", ("zpool", "iostat", "-v")),
    ("zfs space", ("zfs", "list", "-o", "space")),
    (
        "zfs snapshots",
        ("zfs", "list", "-t", "snapshot", "-o", "name,used,creation"),
    ),
    ("zfs local properties", ("zfs", "get", "-s", "local", "all")),
    ("df", ("df", "-h")),
    (
        "lsblk",
        ("lsblk", "-o", "NAME,SIZE,TYPE,ROTA,MODEL,FSTYPE,MOUNTPOINT"),
    ),
    ("free", ("free", "-m")),
    ("pvesm status", ("pvesm", "status")),
    ("pct list", ("pct", "list")),
    ("qm list", ("qm", "list")),
    ("timers", ("systemctl", "list-timers", "--all", "--no-pager")),
    (
        "kernel journal, 3 days",
        (
            "journalctl",
            "-k",
            "--since",
            "-3d",
            "-p",
            "warning",
            "-o",
            "short-iso",
            "--no-pager",
        ),
    ),
    (
        "processes",
        (
            "ps",
            "-eo",
            "pid,ppid,stat,ni,pcpu,pmem,rss,etime,comm",
            "--sort=-pcpu",
        ),
    ),
)
FICHIERS_BRUTS = (
    "/proc/mdstat",
    "/proc/pressure/cpu",
    "/proc/pressure/io",
    "/proc/pressure/memory",
    "/proc/spl/kstat/zfs/arcstats",
    "/etc/pve/storage.cfg",
    "/etc/pve/jobs.cfg",
    "/etc/vzdump.conf",
)
# Lignes gardées par section (les dernières pour un journal), et jours de
# tâches Proxmox recopiés.
BRUT_LIGNES_MAX = 300
BRUT_TACHES_J = 7
# Une valeur d'allure secrète : le nom d'un mot de passe, d'un jeton ou
# d'une clé, suivi de « = », « : » ou d'espaces, puis la valeur, masquée :
# entre guillemets jusqu'au guillemet fermant, sinon jusqu'à la fin de la
# ligne, une phrase de passe pouvant contenir des espaces. Les
# identifiants d'une URL (« //compte:mot@ ») le sont aussi.
RE_SECRET = re.compile(
    r"(?i)\b([\w.-]*(?:pass(?:word|wd|phrase)?|secret|token|api[_-]?key"
    r"|private[_-]?key|community|psk|credentials?)[\w.-]*)"
    r"([ \t]*[:=][ \t]*|[ \t]+)(\"[^\"\n]*\"|'[^'\n]*'|\S[^\n]*)"
)
RE_SECRET_URL = re.compile(r"(//)[^/\s:@]+:[^/\s@]+@")
MASQUE = "***"

# --- À l'intérieur des invités (--inside) -------------------------------
# Unités qui échouent dans tout conteneur non privilégié (pas de montage
# noyau, pas d'udev) : écartées des services en échec.
ECHECS_NORMAUX_LXC = (
    "run-rpc_pipefs.mount",
    "sys-kernel-config.mount",
    "sys-kernel-debug.mount",
    "sys-kernel-tracing.mount",
    "sys-fs-fuse-connections.mount",
    "dev-hugepages.mount",
    "dev-mqueue.mount",
    "proc-sys-fs-binfmt_misc.mount",
    "systemd-udev-load-credentials.service",
    "systemd-udev-trigger.service",
    "systemd-udevd.service",
    "systemd-modules-load.service",
    "systemd-sysctl.service",
    "systemd-remount-fs.service",
    "systemd-binfmt.service",
    "systemd-journald-audit.socket",
    "apparmor.service",
    "systemd-networkd-wait-online.service",
)
# Un conteneur ne peut pas régler l'horloge : l'hôte la tient, l'échec de
# ces services y est attendu.
SERVICES_HORLOGE = (
    "chrony.service",
    "chronyd.service",
    "ntp.service",
    "ntpsec.service",
    "systemd-timesyncd.service",
    "openntpd.service",
)
# Pause entre les deux relevés des octets écrits par processus.
INTERIEUR_PAUSE_S = 5
# Le script de lecture lancé dans chaque invité, en sh POSIX : sections
# « @@nom ». HOME est posé pour les outils qui le lisent, absent sous
# `pct exec` ; werkzeug, qui journalise chaque requête HTTP d'Odoo, est
# écarté du compte des lignes de journal.
SCRIPT_INTERIEUR = (
    "HOME=${HOME:-/root}; export HOME\n"
    "w() { for f in /proc/[0-9]*/io; do p=${f%/io};"
    " b=$(sed -n 's/^write_bytes: //p' \"$f\" 2>/dev/null);"
    ' [ -n "$b" ] && echo "${p#/proc/} $b $(cat "$p/comm" 2>/dev/null)";'
    " done; }\n"
    'echo "@@io1"; w\n'
    'echo "@@docker"; command -v docker >/dev/null 2>&1 &&'
    " docker ps -a --format '{{.Names}}|{{.Status}}' 2>/dev/null\n"
    'echo "@@failed"; systemctl --failed --no-legend --plain 2>/dev/null'
    " | head -10\n"
    'echo "@@journal"; journalctl --since -10min -o short 2>/dev/null'
    " | grep -v ' werkzeug: ' | awk '{print $5}' | sed 's/\\[.*//;s/:$//'"
    " | sort | uniq -c | sort -rn | head -5\n"
    'echo "@@jsize"; journalctl --disk-usage 2>/dev/null\n'
    'echo "@@df"; df -P -x tmpfs -x devtmpfs -x overlay -x squashfs'
    " 2>/dev/null | tail -n +2\n"
    'echo "@@pg"; for c in /proc/[0-9]*/comm; do'
    ' [ "$(cat "$c" 2>/dev/null)" = postgres ] && { echo running; break; };'
    " done; command -v psql >/dev/null 2>&1 && echo psql\n"
    "sleep " + str(INTERIEUR_PAUSE_S) + '\necho "@@io2"; w\n'
)
DELAI_INTERIEUR_LXC_S = 60
# `qm guest exec --timeout` borne la commande dans la VM ; le délai local
# laisse à l'agent le temps de répondre.
DELAI_AGENT_S = 50
DELAI_INTERIEUR_VM_S = 70
INTERIEUR_INVITES_MAX = 30
INTERIEUR_BUDGET_S = 900
JOURNAL_LIGNES_10MIN = 300
JOURNAL_TAILLE_GIB = 2.0
DF_PLEIN_PCT = 90
DF_PLEIN_GRAVE_PCT = 97
ECRITURE_KIB_S_MIN = 20.0
# PostgreSQL dans les conteneurs : requêtes en lecture seule (transaction
# read-only imposée par PGOPTIONS), envoyées en base64 sur stdin de psql
# sous le compte postgres. Un nom de base hors de RE_NOM_BASE est sauté.
PG_SQL_BASES = (
    "SELECT datname FROM pg_database WHERE datallowconn AND NOT"
    " datistemplate ORDER BY 1"
)
PG_SQL_REGLAGES = (
    "SELECT current_setting('server_version_num'),"
    " current_setting('track_io_timing'),"
    " current_setting('shared_preload_libraries'),"
    " (SELECT count(*) FROM pg_extension"
    " WHERE extname = 'pg_stat_statements')"
)
PG_SQL_TABLES = (
    "SELECT current_database(), schemaname || '.' || relname,"
    " coalesce(heap_blks_read, 0) + coalesce(idx_blks_read, 0)"
    " + coalesce(toast_blks_read, 0),"
    " coalesce(heap_blks_hit, 0) + coalesce(idx_blks_hit, 0)"
    " + coalesce(toast_blks_hit, 0) FROM pg_statio_user_tables"
)
RE_NOM_BASE = re.compile(r"^[A-Za-z0-9_.-]+$")
PG_BASES_MAX = 20
PG_HAUT = 10
PG_REQUETE_CAR = 120
DELAI_PG_S = 30

# --- Latence des E/S (--io-latency) ---------------------------------------
DELAYACCT = "/proc/sys/kernel/task_delayacct"
# Threads lus au plus pour la comptabilité des délais : un hôte en a
# quelques milliers, la borne garde le balayage court.
ES_THREADS_MAX = 50000
ES_HAUT = 10
# libbpf-tools d'abord : compilés une fois, ils lisent les types du noyau
# dans son BTF, là où bcc compile sa sonde contre les en-têtes du noyau et
# échoue sur un noyau plus récent que lui.
OUTILS_BIOLATENCY = (
    "biolatency-libbpf",
    "biolatency-bpfcc",
    "/usr/share/bcc/tools/biolatency",
    "biolatency",
)
OUTILS_ZFSSLOWER = (
    "zfsslower-bpfcc",
    "/usr/share/bcc/tools/zfsslower",
    "zfsslower",
)
# Seuil de zfsslower, et part des opérations d'un disque à 128 ms ou plus
# au-delà de laquelle biolatency le met « à surveiller ».
ES_SEUIL_MS = 20
ES_LENTE_BAS_MS = 128
ES_LENTES_PCT = 1.0
ATTENTE_ARRET_S = 10
RE_ZFSSLOWER = re.compile(
    r"^\d\d:\d\d:\d\d\s+(\S.{0,15}?)\s+(\d+)\s+([RWOS])\s+(\d+)\s+(\d+)"
    r"\s+([\d.]+)\s+(.*)$"
)
OPERATIONS_ZFS = {"R": "read", "W": "write", "O": "open", "S": "fsync"}
RE_BIO_DISQUE = re.compile(r"^\s*disk\s*=\s*'?(\S+?)'?\s*$")
RE_BIO_LIGNE = re.compile(r"^\s*(\d+)\s*->\s*(\d+)\s*:\s*(\d+)")
MOTS_ERREUR = (
    "error",
    "cannot",
    "failed",
    "failure",
    "not found",
    "permission denied",
)
MOTS_COMPILATION_BCC = (
    "static assertion",
    "include/linux/",
    ".h:",
    "failed to compile",
    "bpf: Failed",
)
RE_CGROUP_LXC = re.compile(r"/lxc(?:\.payload)?[./](\d+)(?:/|$)")
RE_CGROUP_VM = re.compile(r"/qemu\.slice/(\d+)\.scope")

# --- Fichiers posés sur un dataset parent (--parent-files) ---------------
FICHIERS_PARENT_ENTREES_MAX = 60000
FICHIERS_PARENT_DELAI_S = 12
FICHIERS_PARENT_MIN_OCTETS = 2**30
FICHIERS_PARENT_HAUT = 5

# --- Collecte (--collect) -------------------------------------------------
DELAI_COLLECTE_S = 60
COLLECTE_TOTAL_S = 240
COLLECTE_LIGNES = 40

NIVEAUX = ("ok", "watch", "limiting")
PRIORITES = ("high", "medium", "low")
CHAMPS_CPU = (
    "user",
    "nice",
    "system",
    "idle",
    "iowait",
    "irq",
    "softirq",
    "steal",
)
EXCLUS = ("loop", "ram", "zram", "sr", "fd", "nbd")
VIRTUELS = ("dm-", "md", "zd")
DANS_UNE_VM = ("vd", "xvd")
RE_NVME_CHEMIN = re.compile(r"^nvme\d+c\d+n\d+$")
RE_PARTITION_P = re.compile(r"^(nvme\d+n\d+|mmcblk\d+)p\d+$")
RE_PARTITION = re.compile(r"^([a-z]+)\d+$")
INVITES_RESEAU = ("tap", "veth", "fwbr", "fwpr", "fwln")
GROUPE_INVITES = "guest_interfaces"
RE_PSI = re.compile(
    r"^(some|full) avg10=([\d.]+) avg60=([\d.]+) avg300=([\d.]+)"
    r" total=(\d+)",
    re.M,
)
# Le verdict en lettres seules : smartctl écrit « FAILED! » pour un ATA.
RE_SMART = re.compile(
    r"(?:overall-health self-assessment test result|SMART Health"
    r" Status):\s*(\w+)"
)
RE_SMART_VEILLE = re.compile(r"\bin (?:STANDBY|SLEEP)\b", re.I)
RE_DUREE = re.compile(r"(?:(\d+)h)?(?:(\d+)m(?:in)?)?(?:(\d+)s)?")
RE_VDEV_INTERNE = re.compile(
    r"^(mirror|raidz[123]?|draid[123]?|replacing|spare)(?::[^-\s]+)?-\d+$"
)
SECTIONS_VDEV = {
    "logs": "log",
    "cache": "cache",
    "spares": "spare",
    "special": "special",
    "dedup": "special",
}
COLONNES_CSV = (
    "time",
    "epoch",
    "cpu_busy",
    "iowait",
    "steal",
    "psi_cpu",
    "psi_io_some",
    "psi_io_full",
    "psi_mem",
    "mem_available_mb",
    "swap_in_kib_s",
    "swap_out_kib_s",
    "arc_mb",
    "arc_hit",
)
CLES_JSON = (
    "schema",
    "tool",
    "host",
    "started",
    "duration_s",
    "interval_s",
    "samples",
    "interrupted",
    "cost_cpu_s",
    "notes",
    "facts",
    "cpu",
    "memory",
    "disks",
    "io_psi",
    "network",
    "zfs",
    "guests",
    "guests_skipped",
    "guest_config",
    "backups",
    "verdicts",
    "ssd",
    "suggestions",
    "history",
    "inside",
    "io_latency",
    "parent_files",
    "collected",
)


# Propriétés lues une fois par « zfs get » pour chaque dataset et zvol :
# réglages jugés, puis espace (octets avec -p) et point de montage.
PROPRIETES_ZFS = (
    "type,compression,atime,relatime,sync,recordsize,mountpoint,used,"
    "available,referenced,refquota,usedbydataset,usedbysnapshots,"
    "usedbychildren"
)
COMMANDE_INSTANTANES = (
    "zfs",
    "list",
    "-H",
    "-p",
    "-t",
    "snapshot",
    "-o",
    "name,used,creation",
)


# ----------------------------------------------------------------------- #
# Petits outils
# ----------------------------------------------------------------------- #
def chemin(racine, absolu):
    """`absolu` sous `racine` : "" en production, un dossier de test
    sinon."""
    return racine + absolu if racine else absolu


def lire(racine, absolu):
    """Le texte du fichier, ou None s'il est absent ou illisible. PSI
    désactivé au démarrage lève EOPNOTSUPP à la lecture : même None."""
    try:
        with open(chemin(racine, absolu), encoding="utf-8", errors="replace") as f:
            return f.read()
    except (OSError, ValueError):
        return None


def avg(valeurs):
    """Moyenne des valeurs non None, ou None."""
    v = [x for x in valeurs if x is not None]
    return sum(v) / len(v) if v else None


def pct(valeurs, p):
    """Centile `p` au rang le plus proche (rang = ceil(p·n/100), au moins
    1), None ignorés ; None pour une liste vide."""
    v = sorted(x for x in valeurs if x is not None)
    if not v:
        return None
    rang = max(1, int(math.ceil(p * len(v) / 100.0)))
    return v[min(rang, len(v)) - 1]


def maxi(valeurs):
    v = [x for x in valeurs if x is not None]
    return max(v) if v else None


def borner(x, bas=0.0, haut=100.0):
    return max(bas, min(haut, x))


def arrondi(x, chiffres=2):
    return None if x is None else round(x, chiffres)


def fmt(x, motif="{:.1f}", vide="-"):
    return vide if x is None else motif.format(x)


def pire(a, b):
    """Le plus grave de deux niveaux."""
    return a if NIVEAUX.index(a) >= NIVEAUX.index(b) else b


def duree_humaine(secondes):
    s = int(round(secondes))
    if s >= 3600:
        return "%d h %02d min" % (s // 3600, s % 3600 // 60)
    if s >= 60:
        return "%d min %02d s" % (s // 60, s % 60)
    return "%d s" % s


def parse_duration(texte):
    """« 90 », « 90.5 » (tronqué), « 30s », « 10m », « 10min », « 2h »,
    « 1h30m » → secondes (int). ValueError pour toute autre forme."""
    brut = str(texte).strip().lower()
    if re.fullmatch(r"\d+(?:\.\d+)?", brut):
        return int(float(brut))
    m = RE_DUREE.fullmatch(brut)
    if not brut or m is None or not any(m.groups()):
        raise ValueError("unreadable duration: %r" % (texte,))
    heures, minutes, secondes = (int(g or 0) for g in m.groups())
    return heures * 3600 + minutes * 60 + secondes


def duree_valide(texte):
    """Secondes entre DUREE_MIN_S et DUREE_MAX_S, ValueError sinon."""
    secondes = parse_duration(texte)
    if not DUREE_MIN_S <= secondes <= DUREE_MAX_S:
        raise ValueError("duration out of range: %s (1 second to 7 days)" % (texte,))
    return secondes


def choisir_intervalle(duree, demande):
    """(intervalle, note ou None). 5 s par défaut, relevé pour garder au
    plus ECHANTILLONS_MAX échantillons, puis borné entre 1 s et la durée.
    La borne vaut aussi pour un intervalle demandé : elle protège la
    mémoire d'une mesure de plusieurs jours."""
    intervalle = INTERVALLE_DEFAUT_S if demande is None else float(demande)
    note = None
    plancher = float(math.ceil(duree / float(ECHANTILLONS_MAX)))
    if intervalle < plancher:
        note = (
            "interval raised from %g s to %g s so the audit keeps at most"
            " %d samples" % (intervalle, plancher, ECHANTILLONS_MAX)
        )
        intervalle = plancher
    return max(1.0, min(intervalle, float(duree))), note


# ----------------------------------------------------------------------- #
# Lecteurs purs : un texte de /proc ou /sys → des nombres
# ----------------------------------------------------------------------- #
def analyser_stat(texte):
    """Les 8 premiers compteurs de la ligne « cpu » de /proc/stat (une
    ligne courte est complétée par des zéros ; guest et guest_nice sont
    déjà comptés dans user) et « n », le nombre de lignes cpuN. None si
    la première ligne n'est pas « cpu »."""
    if not texte:
        return None
    premiere = texte.split("\n", 1)[0].split()
    if not premiere or premiere[0] != "cpu":
        return None
    try:
        valeurs = [int(x) for x in premiere[1:9]]
    except ValueError:
        return None
    valeurs += [0] * (8 - len(valeurs))
    res = dict(zip(CHAMPS_CPU, valeurs))
    res["n"] = len(re.findall(r"^cpu\d+\s", texte, re.M)) or 1
    return res


def analyser_pression(texte):
    """{"some"|"full": {avg10, avg60, avg300, total (µs)}} d'un fichier de
    /proc/pressure, ou None. Le fichier cpu des noyaux anciens n'a que
    « some »."""
    res = {}
    for m in RE_PSI.finditer(texte or ""):
        res[m.group(1)] = {
            "avg10": float(m.group(2)),
            "avg60": float(m.group(3)),
            "avg300": float(m.group(4)),
            "total": int(m.group(5)),
        }
    return res or None


def analyser_diskstats(texte):
    """{périphérique: compteurs} de /proc/diskstats. Seuls les 14 premiers
    champs sont lus : les noyaux récents en ajoutent (discard, flush)."""
    res = {}
    for ligne in (texte or "").splitlines():
        c = ligne.split()
        if len(c) < 14:
            continue
        try:
            v = [int(x) for x in c[3:14]]
        except ValueError:
            continue
        res[c[2]] = {
            "reads": v[0],
            "rd_sectors": v[2],
            "rd_ms": v[3],
            "writes": v[4],
            "wr_sectors": v[6],
            "wr_ms": v[7],
            "io_ms": v[9],
            "weighted_ms": v[10],
        }
    return res


def analyser_meminfo(texte):
    """{clé: valeur en kB} de /proc/meminfo ; les lignes illisibles sont
    sautées."""
    res = {}
    for ligne in (texte or "").splitlines():
        cle, _, reste = ligne.partition(":")
        try:
            res[cle.strip()] = int(reste.split()[0])
        except (ValueError, IndexError):
            continue
    return res


def analyser_vmstat(texte):
    """pswpin et pswpout (pages lues et écrites dans le swap depuis le
    démarrage) de /proc/vmstat."""
    res = {}
    for ligne in (texte or "").splitlines():
        c = ligne.split()
        if len(c) == 2 and c[0] in ("pswpin", "pswpout") and c[1].isdigit():
            res[c[0]] = int(c[1])
    return res


def analyser_net_dev(texte):
    """{interface: (octets reçus, émis, erreurs, pertes)} de /proc/net/dev,
    deux lignes d'en-tête sautées, lo exclue."""
    res = {}
    for ligne in (texte or "").splitlines()[2:]:
        nom, _, reste = ligne.partition(":")
        nom = nom.strip()
        c = reste.split()
        if len(c) < 16 or nom == "lo":
            continue
        try:
            res[nom] = (
                int(c[0]),
                int(c[8]),
                int(c[2]) + int(c[10]),
                int(c[3]) + int(c[11]),
            )
        except ValueError:
            continue
    return res


def analyser_arcstats(texte):
    """Compteurs de l'ARC (/proc/spl/kstat/zfs/arcstats) : lignes « nom
    type valeur » à valeur entière, en-têtes sautés. None sans ZFS."""
    res = {}
    for ligne in (texte or "").splitlines():
        c = ligne.split()
        if len(c) == 3 and c[2].isdigit():
            res[c[0]] = int(c[2])
    return res or None


def analyser_loadavg(texte):
    try:
        return float(texte.split()[0]) if texte else None
    except (ValueError, IndexError):
        return None


def analyser_cgroup(textes):
    """Compteurs d'un cgroup v2 d'invité à partir de ses fichiers
    {nom: texte} : cpu_usec, mem, mem_max (None pour « max »), octets lus
    et écrits sommés sur tous les périphériques, et « some total » des
    pressions io, cpu et memory.

    io.stat ne compte que la couche bloc : ZFS n'y passe pas, et un
    invité dont les disques sont sur ZFS y reste à zéro. Son débit vient
    alors des compteurs objset de ses datasets (`compteurs_objset`)."""
    res = {}
    m = re.search(r"usage_usec (\d+)", textes.get("cpu.stat") or "")
    res["cpu_usec"] = int(m.group(1)) if m else None
    courant = (textes.get("memory.current") or "").strip()
    res["mem"] = int(courant) if courant.isdigit() else None
    plafond = (textes.get("memory.max") or "").strip()
    res["mem_max"] = int(plafond) if plafond.isdigit() else None
    lus = ecrits = 0
    for cle, valeur in re.findall(
        r"(rbytes|wbytes)=(\d+)", textes.get("io.stat") or ""
    ):
        if cle == "rbytes":
            lus += int(valeur)
        else:
            ecrits += int(valeur)
    res["io_rbytes"], res["io_wbytes"] = lus, ecrits
    for genre in ("io", "cpu", "memory"):
        m = re.search(
            r"^some .*total=(\d+)", textes.get(genre + ".pressure") or "", re.M
        )
        res[genre + "_some_us"] = int(m.group(1)) if m else None
    return res


def analyser_objset(texte):
    """(dataset, [reads, nread, writes, nwritten]) d'un fichier
    /proc/spl/kstat/zfs/<pool>/objset-0x…, ou None sans dataset_name. Un
    compteur absent vaut 0. Ces compteurs sont LOGIQUES : une lecture
    servie par l'ARC y compte, une écriture y compte avant compression."""
    m = re.search(r"^dataset_name\s+\d+\s+(\S.*?)\s*$", texte or "", re.M)
    if not m:
        return None
    valeurs = []
    for cle in CLES_OBJSET:
        v = re.search(r"^%s\s+\d+\s+(\d+)\s*$" % cle, texte, re.M)
        valeurs.append(int(v.group(1)) if v else 0)
    return m.group(1), valeurs


def analyser_mdstat(texte):
    """[{"name", "status"}] des RAID logiciels dégradés de /proc/mdstat :
    une ligne d'état « [U_] » où un « _ » marque un membre absent."""
    res = []
    tableau = ""
    for ligne in (texte or "").splitlines():
        m = re.match(r"^(md\w+)\s*:", ligne)
        if m:
            tableau = m.group(1)
            continue
        etat = re.search(r"\[([U_]*_[U_]*)\]", ligne)
        if tableau and etat:
            res.append({"name": tableau, "status": "[%s]" % etat.group(1)})
            tableau = ""
    return res


def analyser_attributs_smart(texte):
    """{id: valeur brute} des ATTRIBUTS_SMART de la table de « smartctl -A »
    (ID# ATTRIBUTE_NAME FLAG VALUE WORST THRESH TYPE UPDATED WHEN_FAILED
    RAW_VALUE) ; un NVMe, sans cette table, rend {}."""
    res = {}
    for ligne in (texte or "").splitlines():
        c = ligne.split()
        if len(c) < 10 or not c[0].isdigit() or not c[9].isdigit():
            continue
        if int(c[0]) in ATTRIBUTS_SMART:
            res[int(c[0])] = int(c[9])
    return res


def analyser_details_smart(texte):
    """{"counters": {"id": brute}, "hours", "temp", "nvme": {...}} de
    « smartctl -A » : les ATTRIBUTS_SANTE de la table ATA, l'âge (attribut
    9, heures) et la température (194), puis pour un NVMe les lignes de
    CHAMPS_NVME (valeur décimale, avec ses séparateurs de milliers, ou
    hexadécimale). hours et temp valent None quand rien ne les donne."""
    res = {"counters": {}, "hours": None, "temp": None, "nvme": {}}
    for ligne in (texte or "").splitlines():
        c = ligne.split()
        if len(c) < 10 or not c[0].isdigit() or not c[9].isdigit():
            continue
        ident, brute = int(c[0]), int(c[9])
        if ident in ATTRIBUTS_SANTE:
            res["counters"][str(ident)] = brute
        elif ident == 9:
            res["hours"] = brute
        elif ident == 194:
            res["temp"] = brute
    for libelle, cle in CHAMPS_NVME:
        m = re.search(
            r"^%s:\s+(0x[0-9a-fA-F]+|[\d,.]+)" % re.escape(libelle),
            texte or "",
            re.M,
        )
        if not m:
            continue
        brut = m.group(1)
        try:
            if brut.startswith("0x"):
                valeur = int(brut, 16)
            else:
                valeur = int(brut.replace(",", "").replace(".", ""))
        except ValueError:
            continue
        if cle in ("hours", "temp"):
            if res[cle] is None:
                res[cle] = valeur
        else:
            res["nvme"][cle] = valeur
    return res


def analyser_taches_pve(texte):
    """[(début, fin, type, id, statut)] des lignes terminées d'un index de
    tâches Proxmox (/var/log/pve/tasks/index*) : « UPID:nœud:pid:pstart:
    début:type:id:compte: fin statut », temps en hexadécimal."""
    res = []
    for ligne in (texte or "").splitlines():
        parties = ligne.split()
        u = parties[0].split(":") if parties else []
        if len(u) < 8 or u[0] != "UPID" or len(parties) < 3:
            continue
        try:
            debut, fin = int(u[4], 16), int(parties[1], 16)
        except ValueError:
            continue
        res.append((debut, fin, u[5], u[6], " ".join(parties[2:])[:60]))
    return res


def analyser_sections_pve(texte):
    """[(type, nom, {clé: valeur})] d'un fichier de sections Proxmox
    (jobs.cfg, storage.cfg) : « type: nom » puis des lignes indentées
    « clé valeur »."""
    sections = []
    for ligne in (texte or "").splitlines():
        m = re.match(r"^(\w[\w-]*):\s*(\S+)\s*$", ligne)
        if m:
            sections.append((m.group(1), m.group(2), {}))
        elif sections and ligne[:1] in (" ", "\t") and ligne.strip():
            parties = ligne.split(None, 1)
            sections[-1][2][parties[0]] = parties[1].strip() if len(parties) > 1 else ""
    return sections


def age_scrub(scan, maintenant):
    """(état, âge en jours ou None) de la ligne « scan: » d'un pool :
    running (scrub ou resilver en cours), done (dernier scrub fini, avec
    son âge), resilver (le dernier parcours est une reconstruction : l'âge
    du scrub est inconnu), never (aucun scrub mené à terme : ligne absente,
    « none requested » ou scrub annulé). La date de ctime() est lue mois
    par mois, sans dépendre de la locale."""
    if re.search(r"(scrub|resilver) (in progress|paused)", scan or ""):
        return "running", None
    m = RE_SCRUB_FINI.search(scan or "")
    if m and m.group(1) in MOIS:
        fin = time.mktime(
            (
                int(m.group(6)),
                MOIS[m.group(1)],
                int(m.group(2)),
                int(m.group(3)),
                int(m.group(4)),
                int(m.group(5)),
                0,
                0,
                -1,
            )
        )
        return "done", max(0.0, (maintenant - fin) / 86400.0)
    if re.search(r"\bresilver", scan or ""):
        return "resilver", None
    return "never", None


# ----------------------------------------------------------------------- #
# Disques : classement, parenté, chemins des vdev ZFS
# ----------------------------------------------------------------------- #
class Blocs:
    """Classement des périphériques de /sys/block, gardé en cache.

    `info(nom)` rend None pour ce qui n'est pas un disque entier (loop,
    RAM, CD-ROM, réseau, chemin multiple NVMe, partition), sinon
    {kind, physical, rotational} :
    - dm-, md et zd : « virtual », non physiques ;
    - vd* et xvd* (disques vus DEPUIS une VM) : « virtual » quel que soit
      rotational, que virtio annonce à 1 ;
    - sinon physique s'il a une entrée `device` ; NVMe par son nom, HDD
      ou SSD par queue/rotational, « ? » s'il manque.
    """

    def __init__(self, racine):
        self.racine = racine
        self.cache = {}

    def info(self, nom):
        if nom not in self.cache:
            self.cache[nom] = self._classer(nom)
        return self.cache[nom]

    def _classer(self, nom):
        if nom.startswith(EXCLUS) or RE_NVME_CHEMIN.match(nom):
            return None
        base = chemin(self.racine, "/sys/block/" + nom)
        if not os.path.isdir(base):
            return None
        if nom.startswith(VIRTUELS):
            return {"kind": "virtual", "physical": False, "rotational": None}
        physique = os.path.isdir(os.path.join(base, "device"))
        texte = lire(self.racine, "/sys/block/%s/queue/rotational" % nom)
        rotatif = None if texte is None else texte.strip() == "1"
        if nom.startswith(DANS_UNE_VM) or not physique:
            genre = "virtual"
        elif nom.startswith("nvme"):
            genre = "NVMe"
        elif rotatif is None:
            genre = "?"
        else:
            genre = "HDD" if rotatif else "SSD"
        return {"kind": genre, "physical": physique, "rotational": rotatif}

    def parent(self, nom):
        """Le disque entier qui porte la partition `nom`, ou None : par
        /sys/block/*/<nom>/partition, sinon par la forme du nom (nvme0n1p3
        → nvme0n1, sda3 → sda) si ce disque existe."""
        motif = chemin(self.racine, "/sys/block/*/%s/partition" % nom)
        for trouve in glob.glob(motif):
            return os.path.basename(os.path.dirname(os.path.dirname(trouve)))
        m = RE_PARTITION_P.match(nom) or RE_PARTITION.match(nom)
        if m and os.path.isdir(chemin(self.racine, "/sys/block/" + m.group(1))):
            return m.group(1)
        return None

    def physiques(self, nom, profondeur=0):
        """Les disques physiques sous `nom` (liste triée) : une partition
        mène à son disque, dm- et md à leurs `slaves`, suivis jusqu'au
        bout."""
        if not nom or profondeur > 8:
            return []
        info = self.info(nom)
        if info is None:
            return self.physiques(self.parent(nom), profondeur + 1)
        if nom.startswith(("dm-", "md")):
            res = set()
            motif = chemin(self.racine, "/sys/block/%s/slaves/*" % nom)
            for esclave in glob.glob(motif):
                res.update(self.physiques(os.path.basename(esclave), profondeur + 1))
            return sorted(res)
        return [nom] if info["physical"] else []

    def vdev(self, chemin_vdev):
        """Les disques physiques d'un vdev de « zpool status -P -L » : un
        chemin /dev (un lien by-id restant est résolu sous la racine) ou
        un nom nu. [] pour un vdev fichier ou un chemin inconnu."""
        if "/" not in chemin_vdev:
            return self.physiques(chemin_vdev)
        if not chemin_vdev.startswith("/dev/"):
            return []
        complet = chemin(self.racine, chemin_vdev)
        if os.path.lexists(complet):
            nom = os.path.basename(os.path.realpath(complet))
        else:
            nom = os.path.basename(chemin_vdev)
        return self.physiques(nom)


# ----------------------------------------------------------------------- #
# Le monde extérieur, remplacé par les tests
# ----------------------------------------------------------------------- #
def trouver_binaire(nom, path=None):
    """Chemin absolu de la commande `nom`, ou None. Cherche dans `path`
    (le PATH hérité par défaut) puis dans CHEMINS_ADMIN : la commande
    trouvée là est lancée par ce chemin absolu, sans dépendre du PATH."""
    if path is None:
        path = os.environ.get("PATH", "")
    dossiers = [d for d in path.split(os.pathsep) if d]
    for admin in CHEMINS_ADMIN:
        if admin not in dossiers:
            dossiers.append(admin)
    return shutil.which(nom, path=os.pathsep.join(dossiers))


def baisser_priorite(nice=None, which=None, run=None, pid=None):
    """nice 10, puis classe d'E/S idle par le binaire `ionice` s'il existe.
    Chaque étape ignore ses erreurs et `ionice` a un délai : la mesure ne
    doit jamais échouer pour avoir voulu se faire discrète."""
    nice = nice or os.nice
    which = which or trouver_binaire
    run = run or subprocess.run
    try:
        nice(10)
    except OSError:
        pass
    ionice = which("ionice")
    if not ionice:
        return
    try:
        run(
            [ionice, "-c3", "-p", str(pid or os.getpid())],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=DELAI_IONICE_S,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def abandonner(proc):
    """KILL, puis une attente bornée à ATTENTE_KILL_S : un enfant en
    sommeil non interruptible survit au KILL et serait attendu sans fin.
    Le tube est fermé de notre côté dans tous les cas, sauf celui qu'une
    Vidange lit : son fil le ferme à la fin de la sortie, et le fermer
    sous une lecture en cours bloquerait ici."""
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=ATTENTE_KILL_S)
    except (subprocess.TimeoutExpired, OSError):
        pass
    lu = getattr(proc, "vidange", None) is not None
    for tube in (proc.stdout, proc.stderr):
        if tube is not None and not (lu and tube is proc.stdout):
            try:
                tube.close()
            except OSError:
                pass


class Vidange:
    """Lit la sortie d'une commande d'arrière-plan au fil de l'eau, dans un
    fil à part : le tube ne se remplit jamais, et la commande, qui écrit
    une ligne par événement (zfsslower), ne bloque jamais sur son écriture
    au point de perdre les événements suivants. `maxi` lignes sont
    gardées (VIDANGE_LIGNES_MAX par défaut), les suivantes comptées dans
    `coupees`."""

    def __init__(self, tube, maxi=None):
        self.lignes = []
        self.coupees = 0
        self.maxi = VIDANGE_LIGNES_MAX if maxi is None else maxi
        self.fil = threading.Thread(target=self._lire, args=(tube,))
        self.fil.daemon = True
        self.fil.start()

    def _lire(self, tube):
        try:
            for ligne in tube:
                if len(self.lignes) < self.maxi:
                    self.lignes.append(ligne)
                else:
                    self.coupees += 1
        except (OSError, ValueError):
            pass
        finally:
            try:
                tube.close()
            except OSError:
                pass

    def texte(self, delai):
        """La sortie lue, après une attente de la fin du fil bornée à
        `delai` : un petit-enfant qui garde le tube ouvert ne retient pas
        l'audit."""
        self.fil.join(delai)
        return "".join(list(self.lignes))


class Systeme:
    """Commandes, horloges, identité et priorité du processus. Les tests
    en donnent un faux : aucune commande réelle, aucun sommeil, aucune
    baisse de priorité du lanceur de tests.

    `sans_reponse` liste les commandes abandonnées à leur délai, pour une
    note du rapport. `popen` remplace subprocess.Popen dans les tests."""

    def __init__(self, bavard=False, erreur=None, popen=None):
        self.bavard = bavard
        self.erreur = erreur or sys.stderr
        self.popen = popen or subprocess.Popen
        self.sans_reponse = []

    def which(self, nom):
        return trouver_binaire(nom)

    def lancer(self, argv, delai=DELAI_COMMANDE_S):
        """(code, sortie et erreurs mêlées) ; (None, "") si le binaire
        manque, échoue à démarrer ou dépasse son délai.

        Le délai tient même pour un enfant en sommeil non interruptible
        (`zpool status` d'un pool suspendu, `smartctl` d'un disque qui
        lâche) : SIGKILL ne l'atteint pas et il garde le tube ouvert, là
        où `subprocess.run` attendrait sa fin sans limite après l'avoir
        tué. Ici, après le KILL, l'attente est bornée à ATTENTE_KILL_S,
        puis l'enfant est laissé derrière.

        argv[0] est résolu par trouver_binaire et lancé par son chemin
        absolu ; `sans_reponse` garde l'argv tel que donné."""
        binaire = self.which(argv[0])
        if not binaire:
            return None, ""
        absolu = [binaire] + list(argv[1:])
        if self.bavard:
            print(
                "+ " + " ".join(shlex.quote(a) for a in absolu),
                file=self.erreur,
            )
        try:
            proc = self.popen(
                absolu,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                universal_newlines=True,
                errors="replace",
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            return None, ""
        try:
            sortie, _rien = proc.communicate(timeout=delai)
        except subprocess.TimeoutExpired:
            abandonner(proc)
            self.sans_reponse.append((list(argv), delai))
            return None, ""
        except (OSError, ValueError, subprocess.SubprocessError):
            abandonner(proc)
            return None, ""
        return proc.returncode, sortie or ""

    def demarrer(self, argv, continu=False):
        """La commande `argv` lancée en arrière-plan, sortie captée, ou
        None si son binaire manque ou ne démarre pas. `recolter` la lit,
        `arreter` l'abandonne. `continu` lit sa sortie au fil de l'eau
        (Vidange, attachée au processus) pour une commande dont la sortie
        dépasse la contenance d'un tube."""
        binaire = self.which(argv[0])
        if not binaire:
            return None
        absolu = [binaire] + list(argv[1:])
        if self.bavard:
            print(
                "+ " + " ".join(shlex.quote(a) for a in absolu) + " &",
                file=self.erreur,
            )
        try:
            proc = self.popen(
                absolu,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                universal_newlines=True,
                errors="replace",
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        if continu:
            proc.vidange = Vidange(proc.stdout)
        return proc

    def recolter(self, proc, argv, delai=DELAI_COMMANDE_S):
        """(code, sortie) d'une commande de `demarrer`, attendue au plus
        `delai` secondes ; (None, "") au-delà, la commande abandonnée et
        notée dans `sans_reponse` sous `argv`. La sortie d'une commande
        lue en continu vient de sa Vidange."""
        vidange = getattr(proc, "vidange", None)
        try:
            if vidange is None:
                sortie, _rien = proc.communicate(timeout=delai)
            else:
                proc.wait(timeout=delai)
                sortie = vidange.texte(ATTENTE_KILL_S)
        except subprocess.TimeoutExpired:
            abandonner(proc)
            self.sans_reponse.append((list(argv), delai))
            return None, ""
        except (OSError, ValueError, subprocess.SubprocessError):
            abandonner(proc)
            return None, ""
        return proc.returncode, sortie or ""

    def arreter(self, proc):
        abandonner(proc)

    def terminer(self, proc, argv, delai=ATTENTE_ARRET_S):
        """(code, sortie) d'une commande de `demarrer` qui tourne jusqu'à
        ce qu'on l'arrête (traceur eBPF) : SIGINT, sur lequel elle écrit
        son bilan, puis `recolter` borné à `delai`."""
        try:
            proc.send_signal(signal.SIGINT)
        except OSError:
            pass
        return self.recolter(proc, argv, delai)

    def espace(self, chemin_fs):
        """(octets libres pour un compte, octets en tout) du système de
        fichiers de `chemin_fs`, ou None."""
        try:
            st = os.statvfs(chemin_fs)
        except OSError:
            return None
        return st.f_bavail * st.f_frsize, st.f_blocks * st.f_frsize

    def ticks_par_s(self):
        try:
            return os.sysconf("SC_CLK_TCK")
        except (ValueError, OSError, AttributeError):
            return 100

    def euid(self):
        return os.geteuid()

    def horloge(self):
        return time.monotonic()

    def maintenant(self):
        return time.time()

    def dormir(self, secondes):
        time.sleep(secondes)

    def temps_cpu(self):
        """Processeur consommé par l'outil et ses enfants, en secondes."""
        t = os.times()
        return t.user + t.system + t.children_user + t.children_system

    def nom_hote(self):
        return socket.gethostname()

    def noyau(self):
        return os.uname().release

    def page_kib(self):
        try:
            return os.sysconf("SC_PAGE_SIZE") / 1024.0
        except (ValueError, OSError, AttributeError):
            return 4.0

    def baisser_priorite(self):
        baisser_priorite()


# ----------------------------------------------------------------------- #
# Faits lus une fois
# ----------------------------------------------------------------------- #
def lire_swaps(texte):
    """/proc/swaps -> [{"path", "type"}]. type vaut « zram » pour
    /dev/zramN, que le noyau dit « partition », sinon celui du noyau
    (« file », « partition »). Le chemin reste échappé comme le noyau
    l'écrit (« \\040 » pour une espace)."""
    swaps = []
    for ligne in (texte or "").splitlines()[1:]:
        champs = ligne.split()
        if len(champs) < 5:
            continue
        nom = champs[0]
        genre = "zram" if re.fullmatch(r"/dev/zram\d+", nom) else champs[-4]
        swaps.append({"path": nom, "type": genre})
    return swaps


def valeur_sysctl(texte, cle):
    """La dernière valeur que le texte d'un fichier sysctl donne à `cle`
    (« vm.swappiness »), ou None. « vm/swappiness » désigne la même clé, un
    « - » de tête (échec toléré) ne la change pas ; les lignes vides, # et ;
    sont ignorées."""
    valeur = None
    for ligne in (texte or "").splitlines():
        ligne = ligne.strip()
        if not ligne or ligne[0] in "#;":
            continue
        nom, egal, reste = ligne.partition("=")
        if not egal:
            continue
        nom = nom.strip().lstrip("-").strip().replace("/", ".")
        if nom == cle:
            valeur = reste.strip()
    return valeur


def _reel(racine, absolu):
    """Le chemin, absolu sous `racine`, du fichier que `absolu` désigne au
    bout de ses liens : éditer un lien par « sed -i » le remplacerait par
    un fichier."""
    reel = os.path.realpath(chemin(racine, absolu))
    if racine:
        base = os.path.realpath(racine)
        if reel == base or reel.startswith(base + os.sep):
            return reel[len(base) :] or "/"
        return absolu
    return reel


def _ordre_sysctl(racine):
    """Les fichiers réels de sysctl.d dans l'ordre où le démarrage les
    applique, puis /etc/sysctl.conf quand procps l'applique en dernier :
    sans lien de sysctl.d qui y mène et sans systemd-sysctl. Rend
    (ordre, hors_demarrage) : hors_demarrage dit que /etc/sysctl.conf,
    non relié, n'est lu que par « sysctl --system »."""
    par_nom = {}
    for dossier in DOSSIERS_SYSCTL:
        for trouve in glob.glob(chemin(racine, dossier + "/*.conf")):
            nom = os.path.basename(trouve)
            par_nom.setdefault(nom, dossier + "/" + nom)
    ordre = [_reel(racine, par_nom[nom]) for nom in sorted(par_nom)]
    if SYSCTL_CONF in ordre:
        return ordre, False
    systemd = any(os.path.exists(chemin(racine, b)) for b in BINAIRES_SYSTEMD_SYSCTL)
    if not systemd:
        ordre.append(SYSCTL_CONF)
    return ordre, systemd


def source_sysctl(racine, cle):
    """{"path", "value"} : le fichier qui fixe `cle` au démarrage, le
    dernier appliqué dans l'ordre de DOSSIERS_SYSCTL, et la valeur qu'il
    donne ; None si aucun ne la fixe. path est le fichier réel, liens
    suivis."""
    ordre, _ = _ordre_sysctl(racine)
    retenu = None
    for absolu in ordre:
        valeur = valeur_sysctl(lire(racine, absolu), cle)
        if valeur is not None:
            retenu = {"path": absolu, "value": valeur}
    return retenu


def sysctl_hors_demarrage(racine, cle):
    """{"path", "value"} quand /etc/sysctl.conf fixe `cle` sans compter
    au démarrage (systemd-sysctl présent, aucun lien de sysctl.d) : seul
    « sysctl --system » l'applique, après tous les autres. None sinon."""
    _, hors_demarrage = _ordre_sysctl(racine)
    if not hors_demarrage:
        return None
    valeur = valeur_sysctl(lire(racine, SYSCTL_CONF), cle)
    if valeur is None:
        return None
    return {"path": SYSCTL_CONF, "value": valeur}


def faits_hote(racine, systeme, blocs):
    """Noyau, Proxmox, processeur, mémoire, réglages, et les disques
    entiers (sans les zd, trop nombreux et décrits par leur pool)."""
    stat = analyser_stat(lire(racine, "/proc/stat")) or {}
    mem = analyser_meminfo(lire(racine, "/proc/meminfo"))
    code, sortie = systeme.lancer(["pveversion"])
    pve = ""
    if code == 0 and sortie.strip():
        pve = sortie.strip().splitlines()[0]
    m = re.search(r"^model name\s*:\s*(.+)$", lire(racine, "/proc/cpuinfo") or "", re.M)
    thp = re.search(
        r"\[(\w+)\]",
        lire(racine, "/sys/kernel/mm/transparent_hugepage/enabled") or "",
    )
    ksm_run = (lire(racine, "/sys/kernel/mm/ksm/run") or "").strip()
    partage = (lire(racine, "/sys/kernel/mm/ksm/pages_sharing") or "").strip()
    disques = {}
    for trouve in sorted(glob.glob(chemin(racine, "/sys/block/*"))):
        nom = os.path.basename(trouve)
        info = blocs.info(nom)
        if info is None or nom.startswith("zd"):
            continue
        base = "/sys/block/" + nom
        ordo = re.search(r"\[(\S+)\]", lire(racine, base + "/queue/scheduler") or "")
        taille = (lire(racine, base + "/size") or "").strip()
        modele = lire(racine, base + "/device/model") or ""
        disques[nom] = {
            "kind": info["kind"],
            "rotational": info["rotational"],
            "model": " ".join(modele.split()),
            "scheduler": ordo.group(1) if ordo else "",
            "size_bytes": int(taille) * 512 if taille.isdigit() else None,
            "smart": "",
            "smart_attributes": {},
            "physical": info["physical"],
        }
    arc_max = (lire(racine, "/sys/module/zfs/parameters/zfs_arc_max") or "").strip()
    return {
        "kernel": systeme.noyau(),
        "pve": pve,
        "cpu_model": " ".join(m.group(1).split()) if m else "",
        "cores": stat.get("n") or os.cpu_count() or 1,
        "mem_total_kib": mem.get("MemTotal"),
        "swappiness": (lire(racine, "/proc/sys/vm/swappiness") or "").strip(),
        "swappiness_source": source_sysctl(racine, "vm.swappiness"),
        "swappiness_outside_boot": sysctl_hors_demarrage(racine, "vm.swappiness"),
        "swaps": lire_swaps(lire(racine, "/proc/swaps")),
        "governor": (
            lire(racine, "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor") or ""
        ).strip(),
        "thp": thp.group(1) if thp else "",
        "ksm": {
            "run": ksm_run == "1" if ksm_run else None,
            "shared_mib": (int(partage) * 4 // 1024 if partage.isdigit() else None),
        },
        "arc_max_param": int(arc_max) if arc_max.isdigit() else None,
        "zfs_loaded": zfs_charge(racine),
        "in_container": os.path.exists(chemin(racine, "/run/systemd/container")),
        "cgroup_v2": os.path.exists(
            chemin(racine, "/sys/fs/cgroup/cgroup.controllers")
        ),
        "root": systeme.euid() == 0,
        "md_degraded": analyser_mdstat(lire(racine, "/proc/mdstat")),
        "disks": disques,
        "zvols": noms_zvol(racine),
    }


def sante_smart(systeme, disques, details=None):
    """`smartctl -n standby -H -A` de chaque disque physique, seulement en
    root et si smartctl existe : sans root, chaque appel échoue après une
    attente. `-n standby` laisse dormir un disque en veille : sans lui,
    la question réveille un HDD arrêté. Écrit PASSED, FAILED, OK,
    STANDBY (disque en veille, non interrogé) ou "" dans
    disques[nom]["smart"], et les ATTRIBUTS_SMART lus dans
    disques[nom]["smart_attributes"] ({"5": valeur brute, …}). Un dict
    `details` reçoit en plus, par disque, analyser_details_smart de la
    même sortie : aucune seconde question au disque."""
    if systeme.euid() != 0 or not systeme.which("smartctl"):
        return
    for nom, info in sorted(disques.items()):
        if not info["physical"] or info["kind"] == "virtual":
            continue
        code, sortie = systeme.lancer(
            ["smartctl", "-n", "standby", "-H", "-A", "/dev/" + nom],
            DELAI_SMART_S,
        )
        if details is not None:
            details[nom] = analyser_details_smart(sortie)
        info["smart_attributes"] = {
            str(ident): brute
            for ident, brute in sorted(analyser_attributs_smart(sortie).items())
        }
        m = RE_SMART.search(sortie)
        if m:
            info["smart"] = m.group(1).upper()
        elif code is not None and code & 2 and RE_SMART_VEILLE.search(sortie):
            # Bit 1 du code : ouverture impossible OU disque en veille ;
            # seul le message de smartctl distingue le mode veille.
            info["smart"] = "STANDBY"
        else:
            info["smart"] = ""


def analyser_zpool_list(texte):
    """Pools de « zpool list -H -p -o name,size,alloc,free,frag,cap,health ».
    frag vaut None pour « - » ; free_bytes est la colonne FREE, celle que
    « zpool list » montre après un nettoyage."""
    pools = {}
    for ligne in (texte or "").splitlines():
        c = ligne.split("\t")
        if len(c) < 7:
            continue
        frag = c[4].rstrip("%")
        cap = c[5].rstrip("%")
        pools[c[0]] = {
            "size_bytes": int(c[1]) if c[1].isdigit() else None,
            "alloc_bytes": int(c[2]) if c[2].isdigit() else None,
            "free_bytes": int(c[3]) if c[3].isdigit() else None,
            "cap_pct": int(cap) if cap.isdigit() else None,
            "frag_pct": int(frag) if frag.isdigit() else None,
            "health": c[6].strip(),
        }
    return pools


def analyser_zpool_status(texte):
    """Par pool : la ligne de scrub ou de resilver en cours, la ligne
    « scan: », les types de vdev de données, les feuilles (chemins ou
    noms) de chaque section — data (vdev de données, miroir, raidz, draid
    ou disque seul), log, cache, special (dedup compris) et spare —, les
    lignes de la configuration dont un compteur READ, WRITE ou CKSUM n'est
    pas nul (pool, vdev ou feuille), et le texte de la ligne « errors: »
    quand il n'est pas « No known data errors ».

    La configuration commence après la ligne « NAME STATE ». La première
    ligne est le pool, jamais une section : un pool peut s'appeler
    « cache » ou « logs ». Une ligne suivante à SA hauteur ouvre une
    section (logs, cache…) ; plus bas, un nom comme mirror-0 est un vdev
    intérieur, tout le reste une feuille. Un compteur abrégé (1.5K) reste
    du texte ; une ligne sans trois compteurs (spare AVAIL ou INUSE) n'en
    a pas."""
    pools = {}
    courant = None
    nom_pool = ""
    dans_config = False
    marge_pool = None
    section = "data"
    for ligne in (texte or "").splitlines():
        m = re.match(r"^\s*pool:\s*(\S+)", ligne)
        if m:
            nom_pool = m.group(1)
            courant = {
                "scrub": "",
                "scan": "",
                "device_errors": [],
                "data_errors": "",
                "vdev_types": [],
                "feuilles": {
                    "data": [],
                    "log": [],
                    "cache": [],
                    "special": [],
                    "spare": [],
                },
                "sections": [],
            }
            pools[nom_pool] = courant
            dans_config, marge_pool, section = False, None, "data"
            continue
        if courant is None:
            continue
        m = re.match(r"^\s*scan:\s*(.*)$", ligne)
        if m:
            courant["scan"] = m.group(1).strip()
        if re.search(r"(scrub|resilver) in progress", ligne):
            courant["scrub"] = ligne.strip()
            continue
        m = re.match(r"^\s*errors:\s*(.*)$", ligne)
        if m:
            dans_config = False
            if m.group(1).strip() and not m.group(1).startswith("No known data errors"):
                courant["data_errors"] = m.group(1).strip()
            continue
        if re.match(r"^\s*NAME\s+STATE", ligne):
            dans_config = True
            continue
        if not dans_config or not ligne.strip():
            continue
        etendue = ligne.expandtabs(8)
        marge = len(etendue) - len(etendue.lstrip())
        jetons = etendue.split()
        jeton = jetons[0]
        compteurs = jetons[2:5]
        if (
            len(compteurs) == 3
            and all(RE_COMPTEUR_ZPOOL.match(x) for x in compteurs)
            and any(x != "0" for x in compteurs)
        ):
            courant["device_errors"].append(
                {
                    "device": jeton,
                    "state": jetons[1],
                    "read": compteurs[0],
                    "write": compteurs[1],
                    "cksum": compteurs[2],
                }
            )
        if marge_pool is None:
            marge_pool, section = marge, "data"
            continue
        if marge <= marge_pool:
            if jeton in SECTIONS_VDEV:
                section = SECTIONS_VDEV[jeton]
                courant["sections"].append(section)
            else:
                section = "data"
            continue
        m = RE_VDEV_INTERNE.match(jeton)
        if m:
            genre = m.group(1)
            if genre in ("raidz", "draid"):
                genre += "1"
            if section == "data" and genre not in ("replacing", "spare"):
                courant["vdev_types"].append(genre)
            continue
        courant["feuilles"][section].append(jeton)
    return pools


def _ponderee(paires):
    """Moyenne de [(valeur, poids)] pondérée, valeurs None écartées ; la
    moyenne simple quand tous les poids sont nuls ; None sans valeur."""
    retenues = [(v, p) for v, p in paires if v is not None]
    if not retenues:
        return None
    total = sum(p for _v, p in retenues)
    if total <= 0:
        return avg([v for v, _p in retenues])
    return sum(v * p for v, p in retenues) / total


def analyser_iostat(texte):
    """Attentes en ms de « zpool iostat -y -l -H -p PAS NOMBRE » (ns),
    une ligne par pool et par intervalle, au moins 15 colonnes (0.8 ajoute
    trim) : name alloc free rops wops rbytes wbytes total_r total_w disk_r
    disk_w syncq_r syncq_w asyncq_r asyncq_w.

    Par pool : la moyenne de chaque attente sur la mesure, pondérée par
    les opérations de l'intervalle (lectures pour total_r et disk_r,
    écritures pour les autres), soit l'attente moyenne d'une opération ;
    `intervals`, le nombre d'intervalles lus ; `read_p95` et `read_max`,
    centile et pic de total_r parmi les intervalles qui ont lu ;
    `write_max`, pic de total_w."""
    lus = {}

    def ms(x):
        return int(x) / 1e6 if x.isdigit() else None

    def ops(x):
        try:
            return float(x)
        except ValueError:
            return 0.0

    for ligne in (texte or "").splitlines():
        c = ligne.split("\t")
        if len(c) < 15:
            continue
        lus.setdefault(c[0], []).append(
            {
                "rops": ops(c[3]),
                "wops": ops(c[4]),
                "total_r": ms(c[7]),
                "total_w": ms(c[8]),
                "disk_r": ms(c[9]),
                "disk_w": ms(c[10]),
                "syncq_w": ms(c[12]),
                "asyncq_w": ms(c[14]),
            }
        )
    res = {}
    for nom, lignes in lus.items():
        attentes = {}
        for cle in ("total_r", "disk_r"):
            attentes[cle] = _ponderee([(x[cle], x["rops"]) for x in lignes])
        for cle in ("total_w", "disk_w", "syncq_w", "asyncq_w"):
            attentes[cle] = _ponderee([(x[cle], x["wops"]) for x in lignes])
        lectures = [
            x["total_r"] for x in lignes if x["total_r"] is not None and x["rops"] > 0
        ]
        ecritures = [x["total_w"] for x in lignes if x["total_w"] is not None]
        attentes.update(
            {
                "intervals": len(lignes),
                "read_p95": pct(lectures, 95),
                "read_max": maxi(lectures),
                "write_max": maxi(ecritures),
            }
        )
        res[nom] = attentes
    return res


def analyser_zfs_get(texte):
    """{dataset: {propriété: (valeur, source)}} de « zfs get -H -p -o
    name,property,value,source »."""
    res = {}
    for ligne in (texte or "").splitlines():
        c = ligne.split("\t")
        if len(c) == 4:
            res.setdefault(c[0], {})[c[1]] = (c[2], c[3])
    return res


def analyser_instantanes(texte):
    """[(nom, used en octets, création en epoch)] de « zfs list -H -p -t
    snapshot -o name,used,creation » ; une ligne illisible est sautée."""
    res = []
    for ligne in (texte or "").splitlines():
        c = ligne.split("\t")
        if len(c) == 3 and "@" in c[0] and c[1].isdigit() and c[2].isdigit():
            res.append((c[0], int(c[1]), int(c[2])))
    return res


def zfs_charge(racine):
    """Vrai si le module noyau ZFS est chargé : /sys/module/zfs ou les
    compteurs de l'ARC existent, que zpool soit utilisable ou non."""
    return os.path.isdir(chemin(racine, "/sys/module/zfs")) or os.path.exists(
        chemin(racine, "/proc/spl/kstat/zfs/arcstats")
    )


def noms_zvol(racine):
    """{zdN: dataset} des liens de /dev/zvol (tank/vm-120-disk-0 → zd16) :
    le tableau des disques nomme ainsi le volume et son invité. Les liens
    de partition (-partN) et ce qui n'est pas un lien sont écartés."""
    res = {}
    base = chemin(racine, "/dev/zvol")
    for lien in glob.glob(os.path.join(base, "**", "*"), recursive=True):
        if RE_PARTITION_ZVOL.search(lien) or not os.path.islink(lien):
            continue
        try:
            cible = os.path.basename(os.readlink(lien))
        except OSError:
            continue
        if re.match(r"^zd\d+$", cible):
            res[cible] = os.path.relpath(lien, base)
    return res


def faits_zfs(racine, systeme, blocs, notes):
    """Pools (taille, remplissage, fragmentation, santé, ashift, erreurs,
    âge du scrub) et leurs disques, dérivés des chemins de vdev de
    « zpool status -P -L » : un disque de l'hôte n'est un disque du pool
    que s'il y figure. Chaque commande tourne une fois. None sans zpool,
    avec une note si le module ZFS est chargé ; une note aussi si zpool
    existe mais refuse (droits).

    `latency_ms` reste vide ici : les attentes des pools viennent de
    « zpool iostat -y » lancé pendant la mesure (`_mesurer`), jamais des
    moyennes depuis l'import du pool.

    `datasets` porte aussi les colonnes d'espace, recordsize et mountpoint ;
    `snapshots` liste (nom, used, création) des instantanés, ou None si
    `zfs list` manque ou refuse : leur absence n'est alors pas affirmée."""
    if not systeme.which("zpool"):
        if zfs_charge(racine):
            notes.append(
                "ZFS is loaded but zpool was not found (PATH, %s): pools"
                " and their disks are not reported, the ARC from /proc"
                " still is" % ", ".join(CHEMINS_ADMIN)
            )
        return None
    code, sortie = systeme.lancer(
        [
            "zpool",
            "list",
            "-H",
            "-p",
            "-o",
            "name,size,alloc,free,frag,cap,health",
        ]
    )
    if code != 0:
        notes.append(
            "zpool not usable (root?): pools are not reported, the ARC"
            " from /proc still is"
        )
        return None
    pools = analyser_zpool_list(sortie)
    _code, status = systeme.lancer(["zpool", "status", "-P", "-L"])
    _code, resume = systeme.lancer(["zpool", "status", "-x"])
    _code, ashifts = systeme.lancer(
        ["zpool", "get", "-H", "-p", "-o", "name,value", "ashift"]
    )
    zget = ""
    if systeme.which("zfs"):
        _code, zget = systeme.lancer(
            [
                "zfs",
                "get",
                "-H",
                "-p",
                "-o",
                "name,property,value,source",
                "-t",
                "filesystem,volume",
                PROPRIETES_ZFS,
            ]
        )
    instantanes = None
    if systeme.which("zfs"):
        code_snap, sortie_snap = systeme.lancer(list(COMMANDE_INSTANTANES))
        if code_snap == 0:
            instantanes = analyser_instantanes(sortie_snap)
    etats = analyser_zpool_status(status)
    valeurs_ashift = {}
    for ligne in (ashifts or "").splitlines():
        c = ligne.split("\t")
        if len(c) == 2:
            valeurs_ashift[c[0]] = "auto" if c[1] == "0" else c[1]
    maintenant = systeme.maintenant()
    for nom, pool in pools.items():
        etat = etats.get(nom)
        if etat is None:
            # Pool absent de « zpool status » (sortie vide ou refusée) :
            # rien n'est su de son scrub, il n'est pas dit « jamais ».
            etat = {
                "scrub": "",
                "scan": None,
                "device_errors": [],
                "data_errors": "",
                "vdev_types": [],
                "feuilles": {},
                "sections": [],
            }
        if etat["scan"] is None:
            etat_scrub, age = "unknown", None
        else:
            etat_scrub, age = age_scrub(etat["scan"], maintenant)
        disques = {
            "data": set(),
            "log": set(),
            "cache": set(),
            "special": set(),
            "spare": set(),
        }
        non_resolus = []
        for section, feuilles in etat["feuilles"].items():
            for feuille in feuilles:
                trouves = blocs.vdev(feuille)
                if trouves:
                    disques[section].update(trouves)
                else:
                    non_resolus.append(feuille)
        medias = set()
        for disque in disques["data"]:
            info = blocs.info(disque) or {}
            medias.add(info.get("kind", "?"))
        pool.update(
            {
                "ashift": valeurs_ashift.get(nom, ""),
                "scrub": etat["scrub"],
                "scrub_state": etat_scrub,
                "scrub_age_days": age,
                "device_errors": etat["device_errors"],
                "data_errors": etat["data_errors"],
                "vdev_types": sorted(set(etat["vdev_types"])),
                "data_disks": sorted(disques["data"]),
                "log_disks": sorted(disques["log"]),
                "cache_disks": sorted(disques["cache"]),
                "special_disks": sorted(disques["special"]),
                "spare_disks": sorted(disques["spare"]),
                "has_log": "log" in etat["sections"],
                "has_special": "special" in etat["sections"],
                "unresolved_vdevs": non_resolus,
                "media": sorted(medias),
                "latency_ms": {},
            }
        )
    lignes = [x for x in (resume or "").splitlines() if x.strip()]
    return {
        "pools": pools,
        "summary": lignes[0].strip() if lignes else "",
        "datasets": analyser_zfs_get(zget),
        "snapshots": instantanes,
    }


def noms_invites(racine, base="/etc/pve"):
    """{vmid: (genre « lxc » | « vm », nom, texte principal)} des
    configurations sous `base` (base/lxc, base/qemu-server ; un motif glob
    est admis). Seule la partie avant la première section « [instantané] »
    est lue : un instantané garde l'ancien nom."""
    res = {}
    for genre, dossier, cle in (
        ("lxc", "lxc", "hostname"),
        ("vm", "qemu-server", "name"),
    ):
        motif = chemin(racine, "%s/%s/*.conf" % (base, dossier))
        for trouve in sorted(glob.glob(motif)):
            vmid = os.path.basename(trouve)[: -len(".conf")]
            try:
                with open(trouve, encoding="utf-8", errors="replace") as f:
                    texte = f.read()
            except OSError:
                continue
            principal = texte.split("\n[", 1)[0]
            m = re.search(r"^%s:\s*(\S+)" % cle, principal, re.M)
            res[vmid] = (genre, m.group(1) if m else "", principal)
    return res


def cgroups_invites(racine):
    """{vmid: (genre, dossier)} des invités EN MARCHE (cgroup v2) :
    /sys/fs/cgroup/lxc/<id> et /sys/fs/cgroup/qemu.slice/<id>.scope. Relu
    à chaque échantillon : un invité démarré pendant la mesure y entre,
    un invité arrêté en sort."""
    res = {}
    base = chemin(racine, "/sys/fs/cgroup")
    for trouve in glob.glob(os.path.join(base, "lxc", "*")):
        nom = os.path.basename(trouve)
        if nom.isdigit():
            res[nom] = ("lxc", trouve)
    for trouve in glob.glob(os.path.join(base, "qemu.slice", "*.scope")):
        vmid = os.path.basename(trouve)[: -len(".scope")]
        if vmid.isdigit():
            res[vmid] = ("vm", trouve)
    return res


def compteurs_cgroup(dossier):
    textes = {}
    for nom in (
        "cpu.stat",
        "memory.current",
        "memory.max",
        "io.stat",
        "io.pressure",
        "cpu.pressure",
        "memory.pressure",
    ):
        textes[nom] = lire("", os.path.join(dossier, nom))
    return analyser_cgroup(textes)


def _objsets_invites(racine):
    """[(pool, vmid, compteurs)] des objsets ZFS qui portent un dataset ou
    un zvol d'invité (RE_DATASET_INVITE), un petit fichier par dataset ;
    le pool est le premier composant du nom du dataset."""
    res = []
    motif = chemin(racine, "/proc/spl/kstat/zfs/*/objset-0x*")
    for trouve in glob.glob(motif):
        lu = analyser_objset(lire("", trouve))
        if lu is None:
            continue
        m = RE_DATASET_INVITE.search(lu[0])
        if m:
            res.append((lu[0].split("/", 1)[0], m.group(1), lu[1]))
    return res


def compteurs_objset(racine):
    """{vmid: [reads, nread, writes, nwritten]} sommés sur les datasets et
    zvols de chaque invité : quatre entiers par invité, quel que soit son
    nombre de disques. {} sans ZFS."""
    res = {}
    for _pool, vmid, valeurs in _objsets_invites(racine):
        somme = res.setdefault(vmid, [0, 0, 0, 0])
        for i, valeur in enumerate(valeurs):
            somme[i] += valeur
    return res


def pools_invites(racine):
    """{vmid: [pools]} : les pools qui portent les disques de chaque
    invité, triés."""
    res = {}
    for pool, vmid, _valeurs in _objsets_invites(racine):
        res.setdefault(vmid, set()).add(pool)
    return {vmid: sorted(pools) for vmid, pools in res.items()}


def pression_groupes(racine):
    """{groupe: « some total » en µs} de io.pressure pour chaque cgroup de
    GROUPES_CGROUP présent : un entier par groupe."""
    res = {}
    for groupe in GROUPES_CGROUP:
        texte = lire(racine, "/sys/fs/cgroup/%s/io.pressure" % groupe)
        m = re.search(r"^some .*total=(\d+)", texte or "", re.M)
        if m:
            res[groupe] = int(m.group(1))
    return res


def taches_hote(racine):
    """Les processus de l'hôte qui lisent ou écrivent beaucoup quand ils
    tournent, en descriptions courtes triées : « vzdump 101 » pour la
    sauvegarde d'un invité (la tâche Proxmox, que son nom de commande
    tronque en « task UPID:… »), la sous-commande de zfs ou zpool qui
    parcourt des données (tronquée à 50 caractères), sinon le nom de
    TACHES_HOTE_CONNUES, reconnu sur son « comm » tronqué à 15 caractères.
    La ligne de commande n'est lue que pour ces processus-là."""
    res = set()
    for dossier in glob.glob(chemin(racine, "/proc/[0-9]*")):
        comm = (lire("", os.path.join(dossier, "comm")) or "").strip()
        tache = comm.startswith("task UPID")
        if not (tache or comm in ("zfs", "zpool") or comm in TACHES_HOTE_PAR_COMM):
            continue
        brute = lire("", os.path.join(dossier, "cmdline")) or ""
        commande = " ".join(brute.replace("\0", " ").split())
        m = RE_VZDUMP_TACHE.search(commande)
        if m or comm == "vzdump":
            res.add("vzdump" + (" " + m.group(1) if m and m.group(1) else ""))
        elif comm in ("zfs", "zpool"):
            if RE_ZFS_PARCOURT.search(commande):
                res.add(commande[:50])
        elif not tache:
            res.add(TACHES_HOTE_PAR_COMM[comm])
    return sorted(res)


def taches_pve(racine):
    """[(début, fin, type, id, statut)] des tâches Proxmox terminées, lues
    dans /var/log/pve/tasks/index* et triées par début ; None si aucun
    index n'est lisible (pas root, pas un hôte Proxmox) : l'absence d'une
    sauvegarde ne peut alors pas être affirmée."""
    textes = [
        lire("", trouve)
        for trouve in sorted(glob.glob(chemin(racine, "/var/log/pve/tasks/index*")))
    ]
    textes = [t for t in textes if t is not None]
    if not textes:
        return None
    res = []
    for texte in textes:
        res.extend(analyser_taches_pve(texte))
    return sorted(res)


def taches_actives(racine):
    """{vmid: [types]} des tâches Proxmox en cours (/var/log/pve/tasks/
    active : l'UPID seul ou suivi du drapeau 0|1 d'enregistrement, sans
    heure de fin, dont le processus vit encore) ; None si le fichier est
    illisible : un verrou ne peut alors pas être dit « laissé par une tâche
    interrompue ». Une tâche sans invité dans son UPID (vzdump de plusieurs
    invités, par exemple) est rangée sous la clé ""."""
    texte = lire(racine, "/var/log/pve/tasks/active")
    if texte is None:
        return None
    res = {}
    for ligne in texte.splitlines():
        parties = ligne.split()
        u = parties[0].split(":") if parties else []
        en_cours = len(parties) == 1 or (len(parties) == 2 and parties[1] in ("0", "1"))
        if not en_cours or len(u) < 8 or u[0] != "UPID":
            continue
        try:
            pid = int(u[2], 16)
        except ValueError:
            continue
        if os.path.exists(chemin(racine, "/proc/%d" % pid)):
            res.setdefault(u[6], []).append(u[5])
    return res


# ----------------------------------------------------------------------- #
# Instantanés et taux
# ----------------------------------------------------------------------- #
def instantane(racine, systeme, blocs, avec_invites):
    """Tous les compteurs à cet instant. Les disques gardés sont ceux que
    `blocs` classe (disques entiers, physiques ou virtuels). Chaque invité
    en marche porte, sous "zfs", les quatre compteurs objset sommés de ses
    datasets (None s'il n'en a aucun) ; "cg_io" garde l'attente d'E/S
    cumulée des cgroups de premier niveau."""
    pressions = {}
    for genre in ("cpu", "io", "memory"):
        valeur = analyser_pression(lire(racine, "/proc/pressure/" + genre))
        if valeur:
            pressions[genre] = valeur
    disques = {
        nom: c
        for nom, c in analyser_diskstats(lire(racine, "/proc/diskstats")).items()
        if blocs.info(nom) is not None
    }
    vm = analyser_vmstat(lire(racine, "/proc/vmstat"))
    invites = {}
    if avec_invites:
        en_marche = cgroups_invites(racine)
        objsets = compteurs_objset(racine) if en_marche else {}
        for vmid, (genre, dossier) in en_marche.items():
            compteurs = compteurs_cgroup(dossier)
            compteurs["kind"] = genre
            compteurs["zfs"] = objsets.get(vmid)
            invites[vmid] = compteurs
    return {
        "t": systeme.horloge(),
        "wall": systeme.maintenant(),
        "cpu": analyser_stat(lire(racine, "/proc/stat")),
        "psi": pressions,
        "disks": disques,
        "mem": analyser_meminfo(lire(racine, "/proc/meminfo")),
        "swap": vm,
        "net": analyser_net_dev(lire(racine, "/proc/net/dev")),
        "arc": analyser_arcstats(lire(racine, "/proc/spl/kstat/zfs/arcstats")),
        "load": analyser_loadavg(lire(racine, "/proc/loadavg")),
        "cg_io": pression_groupes(racine),
        "guests": invites,
    }


def _taux_cpu(ca, cb):
    """% de chaque état du processeur ; None si aucun tick n'a passé (pas
    de faux 100 %) ou si un compteur recule."""
    if not ca or not cb:
        return None
    deltas = {f: cb[f] - ca[f] for f in CHAMPS_CPU}
    total = sum(deltas.values())
    if total <= 0 or min(deltas.values()) < 0:
        return None
    d = {f: 100.0 * deltas[f] / total for f in CHAMPS_CPU}
    return {
        "busy": 100.0 - d["idle"] - d["iowait"],
        "user": d["user"] + d["nice"],
        "system": d["system"] + d["irq"] + d["softirq"],
        "iowait": d["iowait"],
        "steal": d["steal"],
    }


def _taux_psi(pa, pb, dt):
    """{genre: {"some", "full"}} en % du temps : Δtotal (µs) / dt, borné
    entre 0 et 100."""
    res = {}
    for genre, vb in pb.items():
        va = pa.get(genre) or {}
        r = {}
        for cle in ("some", "full"):
            if cle in va and cle in vb:
                delta = vb[cle]["total"] - va[cle]["total"]
                if delta >= 0:
                    r[cle] = borner(delta / 1e6 / dt * 100.0)
        if r:
            res[genre] = r
    return res


def _taux_disques(da, db, dt):
    """Utilisation = Δio_ms / (dt·10) ; Kio/s = Δsecteurs / 2 / dt ;
    attente = Δms / Δopérations quand il y en a eu."""
    res = {}
    for dev, vb in db.items():
        va = da.get(dev)
        if not va:
            continue
        d = {cle: vb[cle] - va[cle] for cle in vb}
        if min(d.values()) < 0:
            continue
        res[dev] = {
            "util": borner(d["io_ms"] / (dt * 10.0)),
            "r_s": d["reads"] / dt,
            "w_s": d["writes"] / dt,
            "rkb_s": d["rd_sectors"] / 2.0 / dt,
            "wkb_s": d["wr_sectors"] / 2.0 / dt,
            "r_await": d["rd_ms"] / d["reads"] if d["reads"] > 0 else None,
            "w_await": d["wr_ms"] / d["writes"] if d["writes"] > 0 else None,
            "queue": d["weighted_ms"] / (dt * 1000.0),
        }
    return res


def _taux_reseau(na, nb, dt):
    """{interface: {rx_kib_s, tx_kib_s, errors, pertes}} sur l'intervalle.

    Les interfaces d'invités (INVITES_RESEAU, une à quatre par carte
    d'invité) sont sommées dès l'échantillon dans la seule ligne
    GROUPE_INVITES : sur un hyperviseur chargé, elles se comptent par
    centaines, et chaque échantillon garde ainsi une taille bornée par
    les interfaces de l'hôte. Le nom du groupe dépasse les 15 caractères
    d'un nom d'interface Linux : aucune ne le porte. Une interface dont
    un compteur recule est retirée avant la somme."""
    res = {}
    groupe = None
    for nom, vb in nb.items():
        va = na.get(nom)
        if not va:
            continue
        d = [vb[i] - va[i] for i in range(4)]
        if min(d) < 0:
            continue
        ligne = {
            "rx_kib_s": d[0] / 1024.0 / dt,
            "tx_kib_s": d[1] / 1024.0 / dt,
            "errors": d[2],
            "drops": d[3],
        }
        if not nom.startswith(INVITES_RESEAU):
            res[nom] = ligne
            continue
        if groupe is None:
            groupe = dict.fromkeys(ligne, 0)
        for cle in groupe:
            groupe[cle] += ligne[cle]
    if groupe is not None:
        res[GROUPE_INVITES] = groupe
    return res


def _rapport_succes(succes, echecs):
    """% de succès, ou None sans activité ou si un compteur recule."""
    if succes < 0 or echecs < 0 or succes + echecs <= 0:
        return None
    return 100.0 * succes / (succes + echecs)


def _taux_arc(aa, ab):
    """Taux de succès de l'ARC (et du L2ARC) sur l'intervalle ; tailles
    lues au second instantané."""
    if not aa or not ab:
        return None

    def delta(cle):
        return ab.get(cle, 0) - aa.get(cle, 0)

    return {
        "hit": _rapport_succes(delta("hits"), delta("misses")),
        "size": ab.get("size", 0),
        "c_max": ab.get("c_max", 0),
        "c_min": ab.get("c_min", 0),
        "throttle": max(0, delta("memory_throttle_count")),
        "l2_hit": _rapport_succes(delta("l2_hits"), delta("l2_misses")),
    }


def _taux_objset(za, zb, dt):
    """(lectures/s, octets lus/s, écritures/s, octets écrits/s) entre deux
    jeux de compteurs objset, ou None si l'un manque ou si un compteur
    recule (disque retiré de l'invité entre les deux)."""
    if not za or not zb:
        return None
    deltas = [b - a for a, b in zip(za, zb)]
    if min(deltas) < 0:
        return None
    return tuple(d / dt for d in deltas)


def _taux_invites(ia, ib, dt):
    """Par invité : processeur (100 % = un cœur), débit disque du cgroup
    (io.stat), opérations et débit LOGIQUES de ses datasets ZFS (None
    sans dataset), attente du disque (PSI de son cgroup) ; mémoire lue au
    second instantané."""
    res = {}
    for vmid, gb in ib.items():
        ga = ia.get(vmid)
        if not ga or gb.get("cpu_usec") is None or ga.get("cpu_usec") is None:
            continue
        dcpu = gb["cpu_usec"] - ga["cpu_usec"]
        dlu = gb["io_rbytes"] - ga["io_rbytes"]
        decrit = gb["io_wbytes"] - ga["io_wbytes"]
        if dcpu < 0 or dlu < 0 or decrit < 0:
            continue
        attente = None
        if (
            gb.get("io_some_us") is not None
            and ga.get("io_some_us") is not None
            and gb["io_some_us"] >= ga["io_some_us"]
        ):
            delta = gb["io_some_us"] - ga["io_some_us"]
            attente = borner(delta / 1e6 / dt * 100.0)
        zfs = _taux_objset(ga.get("zfs"), gb.get("zfs"), dt)
        res[vmid] = {
            "kind": gb.get("kind", "?"),
            "cpu": dcpu / 1e6 / dt * 100.0,
            "mem": gb.get("mem"),
            "mem_max": gb.get("mem_max"),
            "io": (dlu + decrit) / dt,
            "io_some": attente,
            "zfs_r_s": zfs[0] if zfs else None,
            "zfs_w_s": zfs[2] if zfs else None,
            "zfs_bytes_s": zfs[1] + zfs[3] if zfs else None,
        }
    return res


def _taux_groupes(ga, gb, dt):
    """{groupe: % du temps où une tâche du cgroup attendait le disque} sur
    l'intervalle, par le delta de « some total » ; un groupe dont le
    compteur recule est sauté."""
    res = {}
    for groupe, vb in gb.items():
        va = ga.get(groupe)
        if va is not None and vb >= va:
            res[groupe] = borner((vb - va) / 1e6 / dt * 100.0)
    return res


def taux(a, b, page_kib=4.0):
    """Différence de deux instantanés (b après a) : pourcentages et taux
    sur l'intervalle, ressource par ressource.

    Un compteur qui RECULE (invité relancé, tap recréée sous le même nom,
    disque rebranché) retire ce périphérique ou cet invité de
    l'échantillon : jamais de taux négatif.
    """
    dt = max(b["t"] - a["t"], 1e-6)
    res = {
        "dt": dt,
        "wall": b["wall"],
        "cpu": _taux_cpu(a.get("cpu"), b.get("cpu")),
        "psi": _taux_psi(a.get("psi") or {}, b.get("psi") or {}, dt),
        "disks": _taux_disques(a.get("disks") or {}, b.get("disks") or {}, dt),
        "net": _taux_reseau(a.get("net") or {}, b.get("net") or {}, dt),
        "arc": _taux_arc(a.get("arc"), b.get("arc")),
        "mem": b.get("mem") or {},
        "load": b.get("load"),
        "swap_in": None,
        "swap_out": None,
        "cg_io": _taux_groupes(a.get("cg_io") or {}, b.get("cg_io") or {}, dt),
        "guests": _taux_invites(a.get("guests") or {}, b.get("guests") or {}, dt),
    }
    sa, sb = a.get("swap") or {}, b.get("swap") or {}
    for cle, sortie in (("pswpin", "swap_in"), ("pswpout", "swap_out")):
        if cle in sa and cle in sb and sb[cle] >= sa[cle]:
            res[sortie] = (sb[cle] - sa[cle]) * page_kib / dt
    return res


def disque_le_plus_occupe(r):
    """(périphérique, % d'utilisation) le plus occupé d'un taux, ou
    (None, 0.0)."""
    if not r.get("disks"):
        return None, 0.0
    dev = max(r["disks"], key=lambda d: r["disks"][d]["util"])
    return dev, r["disks"][dev]["util"]


class CumulVirtuels:
    """Les périphériques virtuels non physiques (zd, dm-, md) résumés au
    fil de la mesure : nombre d'échantillons, sommes et maximum, et non
    un taux par échantillon. Un hyperviseur en porte un par disque
    d'invité, des centaines parfois : gardés échantillon par échantillon,
    ils feraient grossir l'outil sur l'hôte même dont il mesure la
    mémoire. Leurs E/S sont déjà comptées sur les disques physiques, et
    ils ne sont jamais jugés. Par invité, un zvol (zd) est compté par les
    compteurs objset de son dataset, jamais par l'io.stat du cgroup, que
    ZFS ne traverse pas ; un volume dm- ou md l'est par io.stat.

    `retirer(r)` les enlève de r["disks"] et les cumule. Un centile
    demande toutes les valeurs : leurs colonnes de 95e centile (util,
    attentes) restent None."""

    CLES = ("util", "r_s", "w_s", "rkb_s", "wkb_s")

    def __init__(self, blocs):
        self.blocs = blocs
        self.cumuls = {}

    def _resume(self, dev):
        info = self.blocs.info(dev)
        return info is not None and info["kind"] == "virtual" and not info["physical"]

    def retirer(self, r):
        disques = r.get("disks") or {}
        for dev in [d for d in disques if self._resume(d)]:
            v = disques.pop(dev)
            c = self.cumuls.get(dev)
            if c is None:
                c = dict.fromkeys(self.CLES, 0.0)
                c.update({"n": 0, "util_max": 0.0})
                self.cumuls[dev] = c
            c["n"] += 1
            for cle in self.CLES:
                c[cle] += v[cle]
            c["util_max"] = max(c["util_max"], v["util"])

    def lignes(self):
        """{dev: ligne d'analyser_disques} des périphériques restés à 1 %
        d'utilisation ou plus à un moment de la mesure."""
        res = {}
        for dev, c in sorted(self.cumuls.items()):
            if c["util_max"] < 1:
                continue
            n = float(c["n"])
            res[dev] = {
                "kind": "virtual",
                "util_avg": c["util"] / n,
                "util_p95": None,
                "util_max": c["util_max"],
                "r_s_avg": c["r_s"] / n,
                "w_s_avg": c["w_s"] / n,
                "rkb_s_avg": c["rkb_s"] / n,
                "wkb_s_avg": c["wkb_s"] / n,
                "r_await_p95": None,
                "w_await_p95": None,
                "level": None,
            }
        return res


# ----------------------------------------------------------------------- #
# CSV des échantillons bruts
# ----------------------------------------------------------------------- #
def entete_csv(disques):
    return (
        list(COLONNES_CSV)
        + [d + "_util" for d in disques]
        + [d + "_r_await" for d in disques]
        + [d + "_w_await" for d in disques]
    )


def ligne_csv(r, disques):
    """Une ligne par échantillon. Les colonnes de disques sont fixées
    avant la mesure : une valeur absente est une cellule vide."""

    def v(x, motif="{:.2f}"):
        return "" if x is None else motif.format(x)

    c = r.get("cpu") or {}
    psi = r.get("psi") or {}
    arc = r.get("arc")
    dispo = (r.get("mem") or {}).get("MemAvailable")
    horodatage = datetime.datetime.fromtimestamp(r["wall"]).astimezone()
    disques_r = r.get("disks") or {}
    return (
        [
            horodatage.isoformat(timespec="seconds"),
            str(int(r["wall"])),
            v(c.get("busy")),
            v(c.get("iowait")),
            v(c.get("steal")),
            v(psi.get("cpu", {}).get("some")),
            v(psi.get("io", {}).get("some")),
            v(psi.get("io", {}).get("full")),
            v(psi.get("memory", {}).get("some")),
            v(dispo / 1024.0 if dispo is not None else None, "{:.0f}"),
            v(r.get("swap_in")),
            v(r.get("swap_out")),
            v(arc["size"] / 1048576.0 if arc else None, "{:.0f}"),
            v(arc.get("hit") if arc else None),
        ]
        + [v((disques_r.get(d) or {}).get("util")) for d in disques]
        + [v((disques_r.get(d) or {}).get("r_await")) for d in disques]
        + [v((disques_r.get(d) or {}).get("w_await")) for d in disques]
    )


class EcrivainCsv:
    """Les échantillons bruts dans `fichier`, une ligne écrite et vidée
    par échantillon.

    Une erreur d'écriture (disque plein, quota, E/S) ne remonte jamais :
    elle part en une ligne sur `erreur`, est gardée dans `panne`, et les
    écritures suivantes sont sautées. La mesure continue et le rapport
    sort ; le fichier garde les lignes écrites avant la panne."""

    def __init__(self, fichier, disques, erreur=None):
        self.fichier = fichier
        self.disques = list(disques)
        self.erreur = erreur or sys.stderr
        self.panne = None
        self.ecrivain = csv.writer(fichier)
        self._ecrire(entete_csv(self.disques))

    def _ecrire(self, ligne):
        if self.panne is not None:
            return
        try:
            self.ecrivain.writerow(ligne)
            self.fichier.flush()
        except OSError as err:
            self._en_panne(err)

    def _en_panne(self, err):
        self.panne = str(err)
        print(
            "CSV disabled: %s (the measurement goes on)" % self.panne,
            file=self.erreur,
            flush=True,
        )

    def ecrire(self, r):
        self._ecrire(ligne_csv(r, self.disques))

    def fermer(self):
        """Ferme le fichier ; une erreur au dernier vidage devient la
        panne, si aucune ne l'a précédée. Un fichier déjà en panne garde
        des données non vidées : sa fermeture échoue de nouveau, et
        l'erreur est la même."""
        try:
            self.fichier.close()
        except OSError as err:
            if self.panne is None:
                self._en_panne(err)


# ----------------------------------------------------------------------- #
# Boucle d'échantillonnage
# ----------------------------------------------------------------------- #
def echantillonner(
    racine,
    systeme,
    blocs,
    duree,
    intervalle,
    avec_invites,
    ecrivain,
    erreur,
    cumul=None,
):
    """(échantillons, interrompu, début mur). Un échantillon toutes les
    `intervalle` secondes jusqu'à `duree` ; Ctrl-C arrête la mesure et
    garde ce qui a été pris. Une ligne de progression part sur stderr
    toutes les max(PROGRES_MIN_S, intervalle) secondes. Avec `cumul`
    (CumulVirtuels), les périphériques virtuels quittent chaque
    échantillon pour leur résumé."""
    echantillons = []
    interrompu = False
    page_kib = systeme.page_kib()
    precedent = instantane(racine, systeme, blocs, avec_invites)
    debut, debut_mur = precedent["t"], precedent["wall"]
    fin = debut + duree
    pas_progres = max(PROGRES_MIN_S, intervalle)
    dernier_progres = debut
    try:
        while True:
            reste = fin - systeme.horloge()
            if reste <= 0:
                break
            systeme.dormir(min(intervalle, reste))
            courant = instantane(racine, systeme, blocs, avec_invites)
            r = taux(precedent, courant, page_kib)
            precedent = courant
            if cumul is not None:
                cumul.retirer(r)
            echantillons.append(r)
            if ecrivain is not None:
                ecrivain.ecrire(r)
            if courant["t"] - dernier_progres >= pas_progres:
                dernier_progres = courant["t"]
                dev, util = disque_le_plus_occupe(r)
                psi = r["psi"]
                print(
                    "  [%s / %s] sample %d: CPU %s %% - busiest disk %s %.0f %%"
                    " - I/O wait %s %% - memory wait %s %%"
                    % (
                        duree_humaine(courant["t"] - debut),
                        duree_humaine(duree),
                        len(echantillons),
                        fmt((r["cpu"] or {}).get("busy"), "{:.0f}"),
                        dev or "-",
                        util,
                        fmt(psi.get("io", {}).get("some")),
                        fmt(psi.get("memory", {}).get("some")),
                    ),
                    file=erreur,
                    flush=True,
                )
    except KeyboardInterrupt:
        interrompu = True
        print(
            "\nMeasurement interrupted (Ctrl-C) after %d sample(s): the"
            " report covers what was measured." % len(echantillons),
            file=erreur,
            flush=True,
        )
    return echantillons, interrompu, debut_mur


# ----------------------------------------------------------------------- #
# Analyse
# ----------------------------------------------------------------------- #
class Conseils:
    """Réglages suggérés : priorité, identifiant stable, texte, et les
    commandes qui les feraient — affichées, jamais exécutées.

    `lectures` garde à part les argv de LECTURE que le code attache à un
    conseil ([{"id", "argv"}]) : `--collect` les lance, aucun n'est tiré
    du texte d'une commande affichée. `reglages` garde de même les
    réglages réversibles d'un conseil (dictionnaires de `reglage_*`,
    complétés de son "id") : `--apply` ne connaît qu'eux."""

    def __init__(self):
        self.liste = []
        self.lectures = []
        self.reglages = []

    def ajouter(self, priorite, ident, texte, commandes=(), lectures=(), reglages=()):
        self.liste.append(
            {
                "priority": priorite,
                "id": ident,
                "text": texte,
                "commands": list(commandes),
            }
        )
        for argv in lectures:
            self.lectures.append({"id": ident, "argv": list(argv)})
        for reglage in reglages:
            self.reglages.append(dict(reglage, id=ident))

    def tries(self):
        return sorted(self.liste, key=lambda c: PRIORITES.index(c["priority"]))


def choisir(candidats):
    """(niveau, raison) le plus grave d'une liste, le premier à égalité."""
    retenu = candidats[0]
    for niveau, raison in candidats:
        if NIVEAUX.index(niveau) > NIVEAUX.index(retenu[0]):
            retenu = (niveau, raison)
    return retenu


def analyser_cpu(ech, faits, conseils):
    occupe = [s["cpu"]["busy"] for s in ech if s["cpu"]]
    vol = [s["cpu"]["steal"] for s in ech if s["cpu"]]
    iowait = [s["cpu"]["iowait"] for s in ech if s["cpu"]]
    psi = [s["psi"].get("cpu", {}).get("some") for s in ech]
    charge = [s.get("load") for s in ech]
    coeurs = faits.get("cores") or 1
    par_coeur = [x / coeurs for x in charge if x is not None]
    res = {
        "busy_avg": avg(occupe),
        "busy_p95": pct(occupe, 95),
        "busy_max": maxi(occupe),
        "iowait_avg": avg(iowait),
        "steal_avg": avg(vol),
        "load_avg": avg(charge),
        "load_p95": pct(charge, 95),
        "load_per_core_p95": pct(par_coeur, 95),
        "psi_some_avg": avg(psi),
        "psi_some_p95": pct(psi, 95),
    }
    candidats = [("ok", "processors are not a limit")]
    a_psi = res["psi_some_avg"]
    if a_psi is not None and a_psi >= CPU_PSI_LIMITE:
        candidats.append(
            (
                "limiting",
                "tasks wait for a processor %.0f %% of the time" % a_psi,
            )
        )
    elif a_psi is not None and a_psi >= CPU_PSI_ATTN:
        candidats.append(
            (
                "watch",
                "tasks wait for a processor %.0f %% of the time" % a_psi,
            )
        )
    if (res["busy_p95"] or 0) >= CPU_OCCUPE_ATTN:
        candidats.append(
            (
                "watch",
                "processors are %.0f %% busy at peaks (95th percentile)"
                % res["busy_p95"],
            )
        )
    par_coeur_p95 = res["load_per_core_p95"]
    if par_coeur_p95 is not None:
        motif = (
            "load %.1f per core at peaks (Linux load also counts tasks"
            " waiting for the disk)" % par_coeur_p95
        )
        if a_psi is None and par_coeur_p95 >= CHARGE_PAR_COEUR_LIMITE:
            candidats.append(("limiting", motif + ", PSI unavailable"))
        elif par_coeur_p95 >= CHARGE_PAR_COEUR_ATTN:
            candidats.append(("watch", motif))
    if (res["steal_avg"] or 0) >= VOL_LIMITE:
        candidats.append(
            (
                "limiting",
                "%.0f %% of processor time is stolen by another hypervisor"
                % res["steal_avg"],
            )
        )
        conseils.ajouter(
            "high",
            "steal",
            "Processor time stolen by another hypervisor (steal %.0f %%):"
            " this host is itself virtualised or overbooked; ask the"
            " provider or move it." % res["steal_avg"],
        )
    niveau, raison = choisir(candidats)
    if faits.get("governor") in ("powersave", "conservative", "ondemand") and (
        niveau != "ok"
    ):
        conseils.ajouter(
            "medium",
            "governor",
            "CPU frequency governor '%s' while the processors are busy:"
            " 'performance' keeps the frequency up (more power used)."
            " Make it permanent with cpufrequtils or a systemd unit."
            % faits["governor"],
            [
                "echo performance | tee"
                " /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor"
            ],
        )
    return res, {"level": niveau, "reason": raison}


def analyser_memoire(ech, faits, conseils):
    """Section mémoire, verdict, conseils swappiness et ARC."""
    total = faits.get("mem_total_kib") or 0
    dispo = [s["mem"].get("MemAvailable") for s in ech]
    swap_utilise = [
        s["mem"]["SwapTotal"] - s["mem"]["SwapFree"]
        for s in ech
        if "SwapTotal" in s["mem"] and "SwapFree" in s["mem"]
    ]
    entree = [s.get("swap_in") for s in ech]
    sortie = [s.get("swap_out") for s in ech]
    echange = [
        (x or 0) + (y or 0)
        for x, y in zip(entree, sortie)
        if x is not None or y is not None
    ]
    psi = [s["psi"].get("memory", {}).get("some") for s in ech]
    psi_full = [s["psi"].get("memory", {}).get("full") for s in ech]
    dispo_valides = [x for x in dispo if x is not None]
    dispo_min = min(dispo_valides) if dispo_valides else None
    res = {
        "total_kib": total or None,
        "available_min_kib": dispo_min,
        "available_avg_kib": avg(dispo),
        "swap_used_kib": maxi(swap_utilise),
        "swap_in_kib_s_avg": avg(entree),
        "swap_out_kib_s_avg": avg(sortie),
        "psi_some_avg": avg(psi),
        "psi_full_avg": avg(psi_full),
    }
    candidats = [("ok", "memory is not a limit")]
    a_psi = res["psi_some_avg"]
    if a_psi is not None and a_psi >= MEM_PSI_LIMITE:
        candidats.append(
            (
                "limiting",
                "tasks wait for memory (reclaim, swap) %.0f %% of the time" % a_psi,
            )
        )
    elif a_psi is not None and a_psi >= MEM_PSI_ATTN:
        candidats.append(("watch", "tasks wait for memory %.1f %% of the time" % a_psi))
    if (
        dispo_min is not None
        and total
        and dispo_min < total * MEM_DISPO_MIN_PCT / 100.0
    ):
        candidats.append(
            (
                "watch",
                "available memory fell under %.0f %% of the RAM" % MEM_DISPO_MIN_PCT,
            )
        )
    if (avg(echange) or 0) >= SWAP_ACTIF_KIB_S:
        candidats.append(
            (
                "watch",
                "active swapping (%.0f KiB/s in and out on average)" % avg(echange),
            )
        )
    niveau, raison = choisir(candidats)
    conseil_swappiness(res, faits, conseils)
    return res, {"level": niveau, "reason": raison}


def sed_swappiness(valeur, path):
    """La commande « sed -i -E » qui donne `valeur` à chaque ligne active
    de `path` qui fixe vm.swappiness, sous la forme pointée ou en chemin,
    avec ou sans « - » de tête suivi ou non d'espaces ; le « - » et les
    espaces autour du « = » restent."""
    return (
        "sed -i -E 's/^([[:space:]]*-?[[:space:]]*vm[./]swappiness"
        "[[:space:]]*=[[:space:]]*).*$/\\1%d/' %s" % (valeur, shlex.quote(path))
    )


def commandes_swappiness(valeur, source, hors_demarrage=None):
    """`sysctl -w`, puis la ligne qui garde `valeur` au démarrage : le
    fichier de /etc qui fixe déjà la clé est modifié sur place ; sinon
    /etc/sysctl.d/NOM_SYSCTL est créé, classé après les autres. Un
    /etc/sysctl.conf hors démarrage (`hors_demarrage`) est modifié aussi :
    « sysctl --system », qui l'applique en dernier, rend la même valeur
    que le démarrage."""
    commandes = ["sysctl -w vm.swappiness=%d" % valeur]
    path = (source or {}).get("path") or ""
    if path == SYSCTL_CONF or path.startswith("/etc/sysctl.d/"):
        commandes.append(sed_swappiness(valeur, path))
    else:
        commandes.append(
            "echo 'vm.swappiness = %d' > /etc/sysctl.d/%s" % (valeur, NOM_SYSCTL)
        )
    if hors_demarrage and path != SYSCTL_CONF:
        commandes.append(sed_swappiness(valeur, SYSCTL_CONF))
    return commandes


def conseil_swappiness(res, faits, conseils):
    """Le conseil `swappiness`. Une zram active dans /proc/swaps appelle
    SWAPPINESS_ZRAM dès que la valeur passe sous SWAPPINESS_ZRAM_MIN,
    utilisée ou non ; un swap sur disque seul appelle SWAPPINESS_CIBLE
    quand il sert à plus de SWAP_UTILISE_CONSEIL_KIB. Le texte nomme le
    fichier qui fixe la valeur au démarrage."""
    swappiness = faits.get("swappiness") or ""
    if not swappiness.isdigit():
        return
    actuelle = int(swappiness)
    zram = any(s.get("type") == "zram" for s in faits.get("swaps") or [])
    if zram:
        if actuelle >= SWAPPINESS_ZRAM_MIN:
            return
        cible = SWAPPINESS_ZRAM
        priorite = "low"
        texte = (
            "zram serves as swap with vm.swappiness=%d: under %d the"
            " kernel drops page cache rather than swap and the zram stays"
            " nearly unused; %d weighs compression in RAM against"
            " re-reading from disk." % (actuelle, SWAPPINESS_ZRAM_MIN, SWAPPINESS_ZRAM)
        )
    else:
        if (res["swap_used_kib"] or 0) <= SWAP_UTILISE_CONSEIL_KIB:
            return
        if actuelle <= SWAPPINESS_CIBLE:
            return
        cible = SWAPPINESS_CIBLE
        priorite = "medium"
        texte = (
            "Swap in use (%.1f GiB) with vm.swappiness=%d: on a ZFS host, %d"
            " keeps the guests in RAM."
            % (res["swap_used_kib"] / 1048576.0, actuelle, SWAPPINESS_CIBLE)
        )
    source = faits.get("swappiness_source")
    if source:
        texte += " Set at boot by %s (%s)." % (source["path"], source["value"])
    else:
        texte += " No sysctl file sets it at boot."
    hors_demarrage = faits.get("swappiness_outside_boot")
    if hors_demarrage:
        texte += (
            " %s sets it too (%s), but only sysctl --system reads it, not"
            " the boot." % (hors_demarrage["path"], hors_demarrage["value"])
        )
    texte += (
        " With ERPLibre, TODO > Execute > System > Swap memory applies it"
        " on its own machine."
    )
    conseils.ajouter(
        priorite,
        "swappiness",
        texte,
        commandes_swappiness(cible, source, hors_demarrage),
        reglages=[reglage_sysctl("vm.swappiness", cible)],
    )


def reglage_arc(octets):
    """Le réglage réversible de commandes_arc : la valeur du module en
    marche seulement, sans modprobe.d ni initramfs."""
    return reglage_module("zfs", "zfs_arc_max", octets)


def commandes_arc(octets):
    return [
        "echo %d > /sys/module/zfs/parameters/zfs_arc_max" % octets,
        "echo 'options zfs zfs_arc_max=%d' > /etc/modprobe.d/zfs.conf" % octets,
        "update-initramfs -u -k all",
    ]


def analyser_arc(ech, memoire, niveau_memoire, conseils):
    """Section ARC et conseils de taille maximale. Réduire quand la
    mémoire est tendue et que l'ARC peut en prendre plus de la moitié ;
    agrandir quand tout va bien, que le taux de succès est bas et que la
    RAM reste largement libre."""
    arcs = [s["arc"] for s in ech if s.get("arc")]
    if not arcs:
        return None
    succes = [x["hit"] for x in arcs]
    res = {
        "size_bytes": arcs[-1]["size"],
        "c_max_bytes": arcs[-1]["c_max"],
        "hit_avg": avg(succes),
        "hit_p5": pct(succes, 5),
        "throttle": sum(x.get("throttle", 0) for x in arcs),
    }
    total_kib = memoire.get("total_kib") or 0
    total_gib = total_kib / 1048576.0
    cmax_gib = res["c_max_bytes"] / float(2**30)
    plafond = (
        "The second command replaces /etc/modprobe.d/zfs.conf: merge it by"
        " hand if that file holds other options. The last one is needed"
        " when the root file system is on ZFS."
    )
    if (
        niveau_memoire != "ok"
        and total_gib
        and cmax_gib > total_gib * ARC_PART_MAX_SI_TENDU
    ):
        cible = max(2, int(total_gib * ARC_PART_CIBLE_BAISSE))
        conseils.ajouter(
            "high",
            "arc_max_lower",
            "Memory is short while the ZFS ARC may take up to %.0f GiB:"
            " limit it to about %d GiB so the guests keep their memory. %s"
            % (cmax_gib, cible, plafond),
            commandes_arc(cible * 2**30),
            reglages=[reglage_arc(cible * 2**30)],
        )
    elif (
        niveau_memoire == "ok"
        and res["hit_avg"] is not None
        and res["hit_avg"] < ARC_SUCCES_BAS_PCT
        and (memoire.get("available_avg_kib") or 0) > total_kib * ARC_DISPO_LARGE
    ):
        cible = int(min(total_gib * ARC_PART_CIBLE_HAUSSE, cmax_gib * 2 + 2))
        if cible > cmax_gib + 1:
            conseils.ajouter(
                "high",
                "arc_max_raise",
                "ARC hit ratio only %.0f %% while %.1f GiB of RAM stay free:"
                " a larger ARC (%d GiB) serves more reads from RAM, the"
                " cheapest way to make rotational disks feel faster. %s"
                % (
                    res["hit_avg"],
                    (memoire.get("available_avg_kib") or 0) / 1048576.0,
                    cible,
                    plafond,
                ),
                commandes_arc(cible * 2**30),
                reglages=[reglage_arc(cible * 2**30)],
            )
    return res


def juger_disque(genre, u95, r95, w95):
    """Niveau d'un disque. Rotatif : utilisation et attente. SSD, NVMe :
    attente seulement. Type inconnu : attente, au seuil des rotatifs.
    Virtuel : None, jamais jugé."""
    if genre == "virtual":
        return None
    lente = max(r95 or 0, w95 or 0)
    if genre == "HDD":
        lent = lente >= ATTENTE_HDD_LENTE_MS
        u95 = u95 or 0
        if u95 >= UTIL_LIMITE or (u95 >= UTIL_ATTN and lent):
            return "limiting"
        if u95 >= UTIL_ATTN or lent:
            return "watch"
        return "ok"
    seuil = ATTENTE_HDD_LENTE_MS if genre == "?" else ATTENTE_SSD_LENTE_MS
    return "watch" if lente >= seuil else "ok"


def analyser_disques(ech, faits, blocs, conseils, cumul=None):
    """Par disque vu dans les échantillons : utilisation, opérations,
    débits, attente au 95e centile (échantillons actifs seulement) et
    niveau. Un périphérique virtuel resté sous 1 % est caché. Les
    périphériques résumés par `cumul` (CumulVirtuels) s'y ajoutent."""
    res = cumul.lignes() if cumul is not None else {}
    for dev in sorted({d for s in ech for d in s["disks"]}):
        valeurs = [s["disks"][dev] for s in ech if dev in s["disks"]]
        info = blocs.info(dev) or {"kind": "?", "physical": False}
        util = [v["util"] for v in valeurs]
        if info["kind"] == "virtual" and not info["physical"]:
            if (maxi(util) or 0) < 1:
                continue
        lect = [
            v["r_await"]
            for v in valeurs
            if v["r_await"] is not None and v["r_s"] >= OPS_MIN_ATTENTE
        ]
        ecr = [
            v["w_await"]
            for v in valeurs
            if v["w_await"] is not None and v["w_s"] >= OPS_MIN_ATTENTE
        ]
        ligne = {
            "kind": info["kind"],
            "util_avg": avg(util),
            "util_p95": pct(util, 95),
            "util_max": maxi(util),
            "r_s_avg": avg([v["r_s"] for v in valeurs]),
            "w_s_avg": avg([v["w_s"] for v in valeurs]),
            "rkb_s_avg": avg([v["rkb_s"] for v in valeurs]),
            "wkb_s_avg": avg([v["wkb_s"] for v in valeurs]),
            "r_await_p95": pct(lect, 95),
            "w_await_p95": pct(ecr, 95),
        }
        ligne["level"] = juger_disque(
            info["kind"],
            ligne["util_p95"],
            ligne["r_await_p95"],
            ligne["w_await_p95"],
        )
        res[dev] = ligne
    for nom, info in sorted(faits["disks"].items()):
        if info.get("smart") == "FAILED":
            conseils.ajouter(
                "high",
                "smart_failed",
                "%s: SMART health FAILED; replace this disk before anything"
                " else (a failing disk retries and slows its whole pool)." % nom,
                ["smartctl -a /dev/%s" % nom],
                [["smartctl", "-n", "standby", "-a", "/dev/" + nom]],
            )
        else:
            conseil_attributs_smart(nom, info.get("smart_attributes") or {}, conseils)
        if info.get("scheduler") in ("cfq", "bfq") and info["kind"] in (
            "SSD",
            "NVMe",
        ):
            conseils.ajouter(
                "low",
                "scheduler",
                "%s (%s) uses the '%s' I/O scheduler: 'none' or"
                " 'mq-deadline' suit flash storage better."
                % (nom, info["kind"], info["scheduler"]),
                ["echo none > /sys/block/%s/queue/scheduler" % nom],
                reglages=[reglage_ordonnanceur(nom, "none")],
            )
    for tableau in faits.get("md_degraded") or []:
        conseils.ajouter(
            "high",
            "md_degraded",
            "Software RAID %s is degraded %s: a member left the array and"
            " its redundancy is reduced; replace the missing one."
            % (tableau["name"], tableau["status"]),
            ["cat /proc/mdstat", "mdadm --detail /dev/%s" % tableau["name"]],
            [["mdadm", "--detail", "/dev/" + tableau["name"]]],
        )
    return res


def conseil_attributs_smart(nom, attributs, conseils):
    """Un conseil pour le disque `nom` dont un des ATTRIBUTS_SMART
    ({"5": valeur brute, …}) n'est pas nul : high si des secteurs sont
    déjà illisibles (ATTRIBUTS_SMART_GRAVES), medium sinon. Rien quand
    tous valent 0."""
    signes = [
        (int(ident), brute)
        for ident, brute in sorted(attributs.items(), key=lambda x: int(x[0]))
        if brute
    ]
    if not signes:
        return
    grave = any(ident in ATTRIBUTS_SMART_GRAVES for ident, _b in signes)
    conseils.ajouter(
        "high" if grave else "medium",
        "smart_attributes",
        "%s: SMART %s; a failure announced before the overall health turns"
        " FAILED, %s."
        % (
            nom,
            ", ".join(
                "%s %d (attribute %d)" % (ATTRIBUTS_SMART[i], b, i) for i, b in signes
            ),
            "plan its replacement now"
            if grave
            else "a count that grows means a replacement",
        ),
        [
            "smartctl -a /dev/%s" % nom,
            "smartctl -t long /dev/%s" % nom,
        ],
        [["smartctl", "-n", "standby", "-a", "/dev/" + nom]],
    )


def analyser_io_psi(ech, taches=None):
    """Attente d'E/S de l'hôte (PSI io), puis par cgroup de premier niveau
    (moyenne sur la mesure, du delta de « some total ») et les tâches de
    l'hôte qui chargent le disque, vues au début ou à la fin de la mesure
    (`taches`)."""
    some = [s["psi"].get("io", {}).get("some") for s in ech]
    full = [s["psi"].get("io", {}).get("full") for s in ech]
    groupes = {}
    for groupe in GROUPES_CGROUP:
        valeurs = [s["cg_io"][groupe] for s in ech if groupe in (s.get("cg_io") or {})]
        if valeurs:
            groupes[groupe] = avg(valeurs)
    return {
        "some_avg": avg(some),
        "some_p95": pct(some, 95),
        "some_max": maxi(some),
        "full_avg": avg(full),
        "groups": groupes,
        "host_tasks": list(taches or []),
    }


def verdict_disques(disques, io_psi, zfs=None):
    """Le verdict des disques : PSI io, disques saturés ou lents, et les
    pools de `zfs` dont 5 % des intervalles de « zpool iostat -y » ont fait
    attendre une lecture ATTENTE_HDD_LENTE_MS ou plus (watch)."""
    some = io_psi["some_avg"]
    full = io_psi["full_avg"]
    candidats = [("ok", "disks are not a limit")]
    if some is not None and some >= IO_PSI_LIMITE:
        candidats.append(
            (
                "limiting",
                "tasks wait for the disks %.0f %% of the time" % some,
            )
        )
    elif some is not None and some >= IO_PSI_ATTN:
        candidats.append(
            ("watch", "tasks wait for the disks %.1f %% of the time" % some)
        )
    if full is not None and full >= IO_FULL_LIMITE:
        candidats.append(
            (
                "limiting",
                "all tasks wait for the disks %.0f %% of the time" % full,
            )
        )
    for dev, ligne in sorted(disques.items()):
        if ligne["level"] in ("watch", "limiting"):
            candidats.append(
                (
                    ligne["level"],
                    "%s (%s) is %s"
                    % (
                        dev,
                        ligne["kind"],
                        "saturated"
                        if ligne["level"] == "limiting"
                        else "busy or slow at times",
                    ),
                )
            )
    for nom, p in sorted(((zfs or {}).get("pools") or {}).items()):
        p95 = (p.get("latency_ms") or {}).get("read_p95")
        if p95 is not None and p95 >= ATTENTE_HDD_LENTE_MS:
            candidats.append(
                (
                    "watch",
                    "pool %s: reads waited %.0f ms or more in 5 %% of the"
                    " intervals" % (nom, p95),
                )
            )
    niveau, raison = choisir(candidats)
    return {"level": niveau, "reason": raison}


def analyser_zfs(zfs, io_psi, conseils):
    """Conseils par pool (scrub, santé, remplissage, fragmentation, ashift,
    SLOG, special) et par dataset (compression, atime, sync). Le support
    d'un pool est celui de SES disques de données. Chaque nom de pool ou
    de dataset passe par shlex.quote dans les commandes : ZFS admet une
    espace dans un nom, et `zfs set` prend plusieurs datasets."""
    if not zfs:
        return
    some = io_psi.get("some_avg") or 0
    for nom, p in sorted(zfs["pools"].items()):
        if p["scrub"]:
            conseils.ajouter(
                "medium",
                "scrub_running",
                "Pool %s: scrub or resilver in progress during the"
                " measurement (%s); it slows everything down, measure again"
                " after it ends." % (nom, p["scrub"]),
                ["zpool status %s" % shlex.quote(nom)],
            )
        if p["health"] != "ONLINE":
            conseils.ajouter(
                "high",
                "pool_health",
                "Pool %s is %s: find and replace the faulty device first."
                % (nom, p["health"]),
                ["zpool status -v %s" % shlex.quote(nom)],
                [["zpool", "status", "-v", nom]],
            )
        conseils_sante_pool(nom, p, conseils)
        cap = p["cap_pct"]
        if cap is not None and cap >= POOL_PLEIN_ATTN:
            conseils.ajouter(
                "high" if cap >= POOL_PLEIN_HAUT else "medium",
                "pool_capacity",
                "Pool %s is %d %% full: ZFS slows down strongly beyond %d %%"
                " (block allocation); free space or add disks."
                % (nom, cap, POOL_PLEIN_ATTN),
                ["zfs list -o space -r %s" % shlex.quote(nom)],
                [["zfs", "list", "-o", "space", "-r", nom]],
            )
        frag = p["frag_pct"]
        if frag is not None and frag >= POOL_FRAG_CONSEIL:
            conseils.ajouter(
                "low",
                "pool_fragmentation",
                "Pool %s: free space fragmentation %d %%; writes get slower,"
                " and only a copy to a new pool (zfs send / receive) removes"
                " it." % (nom, frag),
            )
        if p["ashift"] == "9" and set(p["media"]) & {"HDD", "SSD"}:
            conseils.ajouter(
                "medium",
                "pool_ashift",
                "Pool %s: ashift=9 (512-byte sectors) on disks with 4K"
                " sectors; each small write costs a read-modify-write, and"
                " only a new pool (ashift=12) fixes it." % nom,
            )
        attente = (p.get("latency_ms") or {}).get("syncq_w")
        if (
            attente is not None
            and attente >= SYNCQ_LENTE_MS
            and not p["log_disks"]
            and not p.get("has_log")
        ):
            conseils.ajouter(
                "medium",
                "slog",
                "Pool %s: synchronous writes wait %.0f ms on average"
                " (PostgreSQL commits, NFS): a small mirrored SSD log device"
                " (SLOG) makes them fast without replacing the data disks."
                " Replace the placeholders with the SSD devices." % (nom, attente),
                ["zpool add %s log mirror <ssd-1> <ssd-2>" % shlex.quote(nom)],
            )
        if (
            "HDD" in p["media"]
            and not p["special_disks"]
            and not p.get("has_special")
            and some >= IO_PSI_ATTN
        ):
            conseils.ajouter(
                "medium",
                "special_vdev",
                "Pool %s stores its data on rotational disks without a"
                " special device: two small mirrored SSD as special vdev"
                " hold the metadata and small blocks, so most random reads"
                " of PostgreSQL hit flash; an intermediate step before"
                " replacing the disks. Replace the placeholders with the"
                " SSD devices." % nom,
                [
                    "zpool add %s special mirror <ssd-1> <ssd-2>" % shlex.quote(nom),
                    "zfs set special_small_blocks=16K %s" % shlex.quote(nom),
                ],
            )
    analyser_datasets(zfs, conseils)


def conseils_sante_pool(nom, p, conseils):
    """Les alertes de « zpool status » d'un pool, quel que soit son état :
    compteurs READ, WRITE ou CKSUM non nuls, fichiers endommagés (ligne
    « errors: »), dernier scrub de plus de SCRUB_AGE_MAX_J jours ou aucun
    scrub mené à terme. Un pool ONLINE peut porter les deux premières."""
    cite = shlex.quote(nom)
    erreurs = p.get("device_errors") or []
    if erreurs:
        conseils.ajouter(
            "high",
            "pool_device_errors",
            "Pool %s: errors on %s; the disk, its cable or its controller is"
            " failing, and ZFS repairs only while redundancy remains."
            % (
                nom,
                ", ".join(
                    "%s (read %s, write %s, checksum %s)"
                    % (e["device"], e["read"], e["write"], e["cksum"])
                    for e in erreurs[:4]
                ),
            ),
            [
                "zpool status -v %s" % cite,
                "zpool events -v %s | tail -40" % cite,
                "zpool clear %s   # once the cause is fixed" % cite,
            ],
            [["zpool", "status", "-v", nom]],
        )
    if p.get("data_errors"):
        conseils.ajouter(
            "high",
            "pool_data_errors",
            "Pool %s: %s; files are damaged, restore them from a backup"
            " (the list comes with -v)." % (nom, p["data_errors"]),
            ["zpool status -v %s" % cite],
            [["zpool", "status", "-v", nom]],
        )
    etat, age = p.get("scrub_state"), p.get("scrub_age_days")
    if etat == "done" and age is not None and age > SCRUB_AGE_MAX_J:
        conseils.ajouter(
            "medium",
            "pool_scrub_old",
            "Pool %s: last scrub %.0f days ago; the monthly check did not"
            " run, and an error in a block rarely read is found only when"
            " that block is needed." % (nom, age),
            ["zpool scrub %s" % cite],
        )
    elif etat == "never":
        conseils.ajouter(
            "medium",
            "pool_scrub_old",
            "Pool %s: no completed scrub; an error in a block rarely read is"
            " found only when that block is needed." % nom,
            ["zpool scrub %s" % cite],
        )


def _signale(datasets, nom, propriete, mauvaise):
    """True si `nom` porte `mauvaise` pour `propriete` et en est la source :
    valeur locale, ou plus haut dataset d'une chaîne (son parent n'a pas
    cette valeur). Un héritier n'est jamais signalé : le conseil porte
    sur la source."""
    valeur, source = datasets[nom].get(propriete, ("", ""))
    if valeur != mauvaise or source.startswith("inherited"):
        return False
    if source == "local":
        return True
    parent = nom.rsplit("/", 1)[0] if "/" in nom else ""
    if parent and parent in datasets:
        return datasets[parent].get(propriete, ("", ""))[0] != mauvaise
    return True


def analyser_datasets(zfs, conseils):
    """Conseils par dataset (compression, atime, sync) ; le conseil de
    sync=standard garde la réserve SLOG d'un pool rotatif sans log."""
    datasets = zfs.get("datasets") or {}
    pools = zfs.get("pools") or {}
    signales = []
    nombre = 0
    for nom in sorted(datasets):
        genre = datasets[nom].get("type", ("", ""))[0]
        if _signale(datasets, nom, "compression", "off"):
            signales.append({"dataset": nom, "property": "compression", "value": "off"})
            if nombre < CONSEILS_DATASETS_MAX:
                nombre += 1
                conseils.ajouter(
                    "medium",
                    "zfs_compression",
                    "Dataset %s: compression off; lz4 costs almost no"
                    " processor and reduces disk reads and writes (new data"
                    " only)." % nom,
                    ["zfs set compression=lz4 %s" % shlex.quote(nom)],
                    reglages=[reglage_zfs(nom, "compression", "lz4")],
                )
        if (
            genre == "filesystem"
            and _signale(datasets, nom, "atime", "on")
            and datasets[nom].get("relatime", ("", ""))[0] != "on"
        ):
            signales.append({"dataset": nom, "property": "atime", "value": "on"})
            if nombre < CONSEILS_DATASETS_MAX:
                nombre += 1
                conseils.ajouter(
                    "medium",
                    "zfs_atime",
                    "Dataset %s: atime=on without relatime; every read"
                    " writes the access time, atime=off removes these"
                    " writes." % nom,
                    ["zfs set atime=off %s" % shlex.quote(nom)],
                    reglages=[reglage_zfs(nom, "atime", "off")],
                )
        if _signale(datasets, nom, "sync", "disabled"):
            signales.append({"dataset": nom, "property": "sync", "value": "disabled"})
            texte = (
                "Dataset %s: sync=disabled; fast, but an outage can lose"
                " the last seconds of committed transactions (PostgreSQL)."
                " Use 'standard' unless this is deliberate." % nom
            )
            commandes = ["zfs set sync=standard %s" % shlex.quote(nom)]
            reglages = [reglage_zfs(nom, "sync", "standard")]
            nom_pool = nom.split("/", 1)[0]
            p = pools.get(nom_pool)
            if (
                p
                and "HDD" in (p.get("media") or [])
                and not p.get("log_disks")
                and not p.get("has_log")
            ):
                # Sans SLOG, chaque commit attend l'écriture sur les
                # disques rotatifs : le conseil seul ferait chuter la
                # latence des commits.
                texte += (
                    " Pool %s stores its data on rotational disks without a"
                    " log device: with 'standard' every commit waits for"
                    " them, so add a mirrored SSD log device (SLOG) first."
                    " Replace the placeholders with the SSD devices." % nom_pool
                )
                commandes.insert(
                    0,
                    "zpool add %s log mirror <ssd-1> <ssd-2>" % shlex.quote(nom_pool),
                )
                # Le SLOG passe d'abord : --apply ne pose pas seul un
                # réglage dont le conseil exige un ajout de disques.
                reglages = []
            conseils.ajouter(
                "high", "sync_disabled", texte, commandes, reglages=reglages
            )
    zfs["datasets_flagged"] = signales


def genre_interface(racine, nom):
    """guest (tap, veth, pare-feu Proxmox), bridge, physical, bond ou
    other, d'après /sys/class/net."""
    if nom.startswith(INVITES_RESEAU):
        return "guest"
    base = chemin(racine, "/sys/class/net/" + nom)
    if os.path.isdir(os.path.join(base, "bridge")):
        return "bridge"
    if os.path.exists(os.path.join(base, "device")):
        return "physical"
    if os.path.isdir(os.path.join(base, "bonding")):
        return "bond"
    return "other"


def vitesse_lien(racine, nom):
    """Vitesse du lien en Mb/s, ou None (-1, lien coupé, illisible)."""
    texte = (lire(racine, "/sys/class/net/%s/speed" % nom) or "").strip()
    try:
        valeur = int(texte)
    except ValueError:
        return None
    return valeur if valeur > 0 else None


def analyser_reseau(ech, racine):
    """Par interface physique, pont ou lien agrégé, et un total des
    interfaces d'invités : débits, erreurs, pertes, vitesse et niveau.
    Une interface restée sous 1 Kio/s sans erreur ni perte est cachée.

    Niveau : utilisation du lien au 95e centile (le plus grand de
    réception et émission) contre sa vitesse ; des erreurs pendant la
    mesure → watch. Les pertes sont une information."""
    genres = {GROUPE_INVITES: "guest"}
    series = {}
    for s in ech:
        groupe = None
        for nom, v in s.get("net", {}).items():
            if nom not in genres:
                genres[nom] = genre_interface(racine, nom)
            if genres[nom] == "guest":
                if groupe is None:
                    groupe = {
                        "rx_kib_s": 0.0,
                        "tx_kib_s": 0.0,
                        "errors": 0,
                        "drops": 0,
                    }
                for cle in groupe:
                    groupe[cle] += v[cle]
                continue
            series.setdefault(nom, []).append(v)
        if groupe is not None:
            series.setdefault(GROUPE_INVITES, []).append(groupe)
    res = {}
    candidats = [("ok", "network links are not a limit")]
    for nom in sorted(series):
        valeurs = series[nom]
        rx = [v["rx_kib_s"] for v in valeurs]
        tx = [v["tx_kib_s"] for v in valeurs]
        erreurs = sum(v["errors"] for v in valeurs)
        pertes = sum(v["drops"] for v in valeurs)
        if max(rx + tx + [0]) < 1 and not erreurs and not pertes:
            continue
        genre = genres.get(nom, "other")
        vitesse = vitesse_lien(racine, nom) if genre == "physical" else None
        niveau = "ok"
        utilisation = None
        if vitesse:
            pic = pct([max(x, y) for x, y in zip(rx, tx)], 95) or 0
            utilisation = pic * 1024 * 8 / 1e6 / vitesse * 100.0
            if utilisation >= RESEAU_LIMITE_PCT:
                niveau = "limiting"
            elif utilisation >= RESEAU_ATTN_PCT:
                niveau = "watch"
            if niveau != "ok":
                candidats.append(
                    (
                        niveau,
                        "%s uses %.0f %% of its %d Mb/s link at peaks"
                        % (nom, utilisation, vitesse),
                    )
                )
        if erreurs and genre != "guest":
            niveau = pire(niveau, "watch")
            candidats.append(
                (
                    "watch",
                    "%s counted %d error(s) during the measurement" % (nom, erreurs),
                )
            )
        res[nom] = {
            "kind": genre,
            "rx_kib_s_avg": avg(rx),
            "rx_kib_s_max": maxi(rx),
            "tx_kib_s_avg": avg(tx),
            "tx_kib_s_max": maxi(tx),
            "errors": erreurs,
            "drops": pertes,
            "speed_mbps": vitesse,
            "link_util_p95": utilisation,
            "level": niveau,
        }
    niveau, raison = choisir(candidats)
    return res, {"level": niveau, "reason": raison}


def analyser_invites(ech, noms, pools=None):
    """Une ligne par invité mesuré : processeur (100 % = un cœur),
    mémoire, débit disque, opérations disque et attente du disque vue DE
    L'INTÉRIEUR, et les pools qui portent ses disques (`pools`, {vmid:
    [pools]}).

    Un invité aux datasets ZFS prend son débit et ses opérations de leurs
    compteurs objset (io_source « zfs ») : logiques, succès de l'ARC
    compris et avant compression, ce que l'invité demande au pool. Les
    autres gardent l'io.stat de leur cgroup (io_source « cgroup »), sans
    opérations. Tri : opérations décroissantes quand un invité en a, les
    invités sans opérations ensuite, par débit décroissant."""
    pools = pools or {}
    lignes = []
    for vmid in sorted(
        {g for s in ech for g in s.get("guests", {})},
        key=lambda x: int(x) if x.isdigit() else 0,
    ):
        valeurs = [s["guests"][vmid] for s in ech if vmid in s.get("guests", {})]
        genre, nom, _texte = noms.get(vmid, (valeurs[-1].get("kind", "?"), "", ""))
        cpu = [v["cpu"] for v in valeurs]
        attente = [v["io_some"] for v in valeurs]
        avec_zfs = [v for v in valeurs if v.get("zfs_bytes_s") is not None]
        if avec_zfs:
            source = "zfs"
            debit = avg([v["zfs_bytes_s"] for v in avec_zfs])
            lectures = avg([v["zfs_r_s"] for v in avec_zfs])
            ecritures = avg([v["zfs_w_s"] for v in avec_zfs])
        else:
            source = "cgroup"
            debit = avg([v["io"] for v in valeurs])
            lectures = ecritures = None
        lignes.append(
            {
                "vmid": vmid,
                "kind": genre,
                "name": nom,
                "cpu_avg": avg(cpu),
                "cpu_max": maxi(cpu),
                "mem_bytes": valeurs[-1].get("mem"),
                "mem_max_bytes": valeurs[-1].get("mem_max"),
                "io_bytes_s_avg": debit,
                "io_source": source,
                "reads_s_avg": lectures,
                "writes_s_avg": ecritures,
                "io_psi_some_avg": avg(attente),
                "io_psi_some_max": maxi(attente),
                "pools": pools.get(vmid, []),
            }
        )
    lignes.sort(
        key=lambda g: (
            -_operations(g),
            -(g["io_bytes_s_avg"] or 0),
        )
    )
    return lignes


def _operations(g):
    """Opérations disque par seconde d'une ligne d'invité, 0 sans
    compteurs ZFS."""
    return (g.get("reads_s_avg") or 0) + (g.get("writes_s_avg") or 0)


def conseils_config_vm(noms, conseils):
    """Conseils tirés des configurations de VM de /etc/pve, jamais
    appliqués (un redémarrage de la VM est nécessaire). Rend l'ensemble
    des VM dont un disque est en cache=unsafe (perte de données)."""
    graves = set()
    for vmid, (genre, nom, texte) in sorted(
        noms.items(), key=lambda x: int(x[0]) if x[0].isdigit() else 0
    ):
        if genre != "vm":
            continue
        qui = "VM %s (%s)" % (vmid, nom or "?")
        controleur = re.search(r"^scsihw:\s*(\S+)", texte, re.M)
        # Sans scsihw, Proxmox prend le contrôleur LSI : un seul fil d'E/S.
        controleur = controleur.group(1) if controleur else "lsi"
        sans_fil = []
        for m in re.finditer(r"^((scsi|virtio|sata|ide)\d+):\s*(\S+)\s*$", texte, re.M):
            disque, bus, options = m.group(1), m.group(2), m.group(3)
            if "media=cdrom" in options:
                continue
            if bus in ("sata", "ide"):
                conseils.ajouter(
                    "medium",
                    "vm_bus",
                    "%s: disk %s on the emulated %s bus, which is slow;"
                    " VirtIO SCSI single with iothread=1 is faster (the"
                    " guest needs the driver)." % (qui, disque, bus.upper()),
                )
            if bus == "scsi" and "iothread=1" not in options:
                sans_fil.append((disque, options))
            cache = re.search(r"cache=(\w+)", options)
            if cache and cache.group(1) in ("writeback", "unsafe"):
                sure = options.replace("cache=" + cache.group(1), "cache=none")
                commande = "qm set %s --%s %s" % (
                    vmid,
                    disque,
                    shlex.quote(sure),
                )
                if cache.group(1) == "unsafe":
                    graves.add(vmid)
                    conseils.ajouter(
                        "high",
                        "vm_cache_unsafe",
                        "%s: disk %s uses cache 'unsafe'; the writes the VM"
                        " believes done are lost at a crash or a power cut"
                        " of the host, its file systems and databases with"
                        " them. 'none' is the usual choice on ZFS; takes"
                        " effect after a VM restart." % (qui, disque),
                        [commande],
                    )
                else:
                    conseils.ajouter(
                        "low",
                        "vm_cache",
                        "%s: disk %s uses cache 'writeback'; on ZFS it"
                        " doubles the ARC, 'none' is the usual choice." % (qui, disque),
                        [commande],
                    )
        _conseil_iothread(vmid, qui, controleur, sans_fil, conseils)
        if re.search(r"^cpu:\s*kvm64\b", texte, re.M):
            conseils.ajouter(
                "low",
                "vm_cpu_type",
                "%s: CPU type kvm64 hides the instructions of the real"
                " processor; 'host' is faster when live migration to a"
                " different processor is not needed." % qui,
                ["qm set %s --cpu host" % vmid],
            )
    return graves


def _conseil_iothread(vmid, qui, controleur, sans_fil, conseils):
    """iothread=1 pour les disques SCSI `sans_fil` [(disque, options)]
    d'une VM. Il ne donne un fil d'E/S par disque qu'avec le contrôleur
    SCSIHW_FIL_PAR_DISQUE : avec un autre (`controleur`, lu dans scsihw),
    un seul conseil par VM change d'abord le contrôleur, puis pose
    iothread=1 sur chaque disque."""
    if not sans_fil:
        return
    commandes = [
        "qm set %s --%s %s" % (vmid, disque, shlex.quote(options + ",iothread=1"))
        for disque, options in sans_fil
    ]
    if controleur == SCSIHW_FIL_PAR_DISQUE:
        for (disque, _options), commande in zip(sans_fil, commandes):
            conseils.ajouter(
                "low",
                "vm_iothread",
                "%s: SCSI disk %s without iothread=1; with the 'VirtIO"
                " SCSI single' controller each disk gets its own I/O"
                " thread. Takes effect after a VM restart." % (qui, disque),
                [commande],
            )
        return
    conseils.ajouter(
        "low",
        "vm_scsihw",
        "%s: SCSI controller '%s' (scsihw) and disk(s) %s without"
        " iothread=1; iothread=1 gives each disk its own I/O thread only"
        " with the 'VirtIO SCSI single' controller, so change the"
        " controller first (the guest needs the virtio-scsi driver). Takes"
        " effect after a VM restart."
        % (qui, controleur, ", ".join(d for d, _o in sans_fil)),
        ["qm set %s --scsihw %s" % (vmid, SCSIHW_FIL_PAR_DISQUE)] + commandes,
    )


def _ids(texte):
    """L'ensemble des identifiants d'une liste « 101,102 » ou « 101 102 »."""
    return set(re.split(r"[,; ]+", texte or "")) - {""}


def jobs_sauvegarde(racine):
    """Les jobs vzdump actifs, [{"all", "vmid", "exclude", "pool", "node"}] :
    /etc/pve/jobs.cfg (Proxmox 7 et plus, « enabled 0 » écarté) et
    /etc/pve/vzdump.cron (plus ancien : les identifiants avant la première
    option, puis --all, --exclude, --pool, --node). "node" vide : le job
    tourne sur tous les nœuds."""
    jobs = []
    for genre, _nom, o in analyser_sections_pve(lire(racine, "/etc/pve/jobs.cfg")):
        if genre != "vzdump" or o.get("enabled") == "0":
            continue
        jobs.append(
            {
                "all": o.get("all") == "1",
                "vmid": _ids(o.get("vmid")),
                "exclude": _ids(o.get("exclude")),
                "pool": o.get("pool", ""),
                "node": o.get("node", ""),
            }
        )
    for ligne in (lire(racine, "/etc/pve/vzdump.cron") or "").splitlines():
        mots = ligne.split()
        if not mots or mots[0].startswith("#") or "vzdump" not in mots:
            continue
        reste = mots[mots.index("vzdump") + 1 :]
        ids, options, cle = set(), {}, None
        for mot in reste:
            if mot.startswith("--"):
                cle = mot[2:]
                options[cle] = ""
            elif cle is None:
                ids.add(mot)
            else:
                options[cle] = mot
                cle = None
        jobs.append(
            {
                "all": options.get("all") in ("1", ""),
                "vmid": ids,
                "exclude": _ids(options.get("exclude")),
                "pool": options.get("pool", ""),
                "node": options.get("node", ""),
            }
        )
    return jobs


def nom_noeud(racine):
    """Le nom du nœud Proxmox (nom d'hôte court) : /etc/hostname, sinon,
    hors d'une racine de test, le nom du noyau ; "" s'il est inconnu."""
    texte = lire(racine, "/etc/hostname")
    if texte and texte.split():
        return texte.split()[0].split(".")[0]
    return "" if racine else os.uname().nodename.split(".")[0]


def dans_un_job(vmid, jobs, noeud=""):
    """Vrai si un job vzdump couvre l'invité : nommé, « all » sans
    l'exclure, ou un job par pool de ressources, dont les membres ne se
    lisent pas ici et qui est supposé le couvrir. Un job réservé à un
    autre nœud que `noeud` (option node) ne couvre rien ici ; `noeud` vide
    (inconnu) ne l'écarte pas."""
    for job in jobs:
        if noeud and job.get("node") and job["node"] != noeud:
            continue
        if job["pool"] or vmid in job["vmid"]:
            return True
        if job["all"] and vmid not in job["exclude"]:
            return True
    return False


def _cle_config(texte, cle, defaut=""):
    m = re.search(r"^%s:\s*(.+?)\s*$" % cle, texte, re.M)
    return m.group(1) if m else defaut


def _conseils_disques_hors_sauvegarde(vmid, qui, genre, texte, conseils):
    """Les disques d'un invité que ses sauvegardes ne contiennent pas : un
    point de montage mpN de conteneur sans backup=1 (seul rootfs est
    sauvegardé par défaut ; un dossier de l'hôte, monté par chemin, n'est
    jamais sauvegardé par Proxmox et n'est pas jugé ici), un disque de VM
    en backup=0. Rend True si l'invité a un tel disque."""
    trouve = False
    if genre == "lxc":
        for m in re.finditer(r"^(mp\d+):\s*([^,\s]+)(?:,(\S*))?\s*$", texte, re.M):
            cle, volume, options = m.group(1), m.group(2), m.group(3) or ""
            if volume.startswith("/") or re.search(r"(?:^|,)backup=1(?:,|$)", options):
                continue
            ou = re.search(r"(?:^|,)mp=([^,]+)", options)
            garde = [o for o in options.split(",") if o and o != "backup=0"]
            trouve = True
            conseils.ajouter(
                "high",
                "guest_mountpoint_no_backup",
                "%s: mount point %s (%s) is NOT in the backups (backup=1"
                " missing); a restore brings back the system without the"
                " data of this mount point." % (qui, cle, ou.group(1) if ou else "?"),
                [
                    "pct set %s --%s %s"
                    % (
                        vmid,
                        cle,
                        shlex.quote(",".join([volume] + garde + ["backup=1"])),
                    )
                ],
            )
        return trouve
    for m in re.finditer(r"^((?:scsi|virtio|sata|ide)\d+):\s*(\S+)\s*$", texte, re.M):
        disque, options = m.group(1), m.group(2)
        if "media=cdrom" in options or options.startswith("none"):
            continue
        if not re.search(r"(?:^|,)backup=0(?:,|$)", options):
            continue
        trouve = True
        conseils.ajouter(
            "high",
            "vm_disk_no_backup",
            "%s: disk %s is excluded from the backups (backup=0); a restore"
            " brings the VM back without it." % (qui, disque),
            [
                "qm set %s --%s %s"
                % (
                    vmid,
                    disque,
                    shlex.quote(
                        ",".join(o for o in options.split(",") if o != "backup=0")
                    ),
                )
            ],
        )
    return trouve


def _conseil_verrou(vmid, qui, genre, texte, actives, conseils):
    """Un invité verrouillé (lock:) sans tâche en cours : sauvegarde ou
    instantané interrompu, `pct|qm unlock` proposé. Seuls les verrous de
    VERROUS_DE_TACHE sont jugés. Rien n'est proposé quand les tâches en
    cours sont illisibles (`actives` à None), pendant une tâche de cet
    invité, pendant une tâche disque sans invité dans son UPID (un vzdump
    de plusieurs invités verrouille chacun à son tour) ni pendant un
    clonage, dont le verrou est sur l'invité cible."""
    verrou = _cle_config(texte, "lock")
    if verrou not in VERROUS_DE_TACHE or actives is None or actives.get(vmid):
        return
    if any(t in TYPES_TACHES_DISQUE for t in actives.get("", ())) or any(
        t in TYPES_TACHES_CLONE for types in actives.values() for t in types
    ):
        return
    outil = "pct" if genre == "lxc" else "qm"
    conseils.ajouter(
        "low",
        "guest_locked",
        "%s: locked (%s) and no task of it is running; a backup or a"
        " snapshot was interrupted, and backups and changes are refused"
        " while the lock stays." % (qui, verrou),
        [
            "%s unlock %s   # only when no backup or snapshot of it is running"
            % (outil, vmid)
        ],
    )


def _sauvegarde_recente(taches, maintenant):
    """Vrai si une tâche vzdump a réussi (OK ou WARNINGS) dans les
    SAUVEGARDE_AGE_MAX_J derniers jours."""
    depuis = maintenant - SAUVEGARDE_AGE_MAX_J * 86400
    return any(
        t[2] == "vzdump"
        and t[1] >= depuis
        and (t[4].startswith("OK") or t[4].startswith("WARNINGS"))
        for t in taches
    )


def conseils_perte_donnees(racine, noms, faits, conseils, maintenant, taches):
    """Ce qui, dans la configuration des invités de /etc/pve, perd des
    données à la première panne, chaque correction AFFICHÉE et jamais
    lancée : disques hors des sauvegardes, invité en marche hors de tout
    job vzdump, aucune sauvegarde réussie depuis SAUVEGARDE_AGE_MAX_J
    jours, mémoire promise aux invités en marche au-delà de la RAM, et
    verrou laissé par une tâche interrompue. Les modèles (template: 1) sont
    ignorés. `taches` (taches_pve) à None : l'absence de sauvegarde n'est
    pas affirmée. Les invités en marche viennent des cgroups v2 ; sans
    eux, les contrôles qui en dépendent sont sautés. Rend l'ensemble des
    invités dont un disque ou l'absence de job perd des données."""
    en_marche = set(cgroups_invites(racine)) if faits.get("cgroup_v2") else None
    jobs = jobs_sauvegarde(racine)
    noeud = nom_noeud(racine)
    actives = taches_actives(racine)
    promis_mio = 0
    invites = 0
    graves = set()
    for vmid, (genre, nom, texte) in sorted(
        noms.items(), key=lambda x: int(x[0]) if x[0].isdigit() else 0
    ):
        if re.search(r"^template:\s*1\b", texte, re.M):
            continue
        invites += 1
        qui = "%s %s (%s)" % (
            "Container" if genre == "lxc" else "VM",
            vmid,
            nom or "?",
        )
        if _conseils_disques_hors_sauvegarde(vmid, qui, genre, texte, conseils):
            graves.add(vmid)
        _conseil_verrou(vmid, qui, genre, texte, actives, conseils)
        if en_marche is None or vmid not in en_marche:
            continue
        memoire = re.search(r"^memory:\s*(?:current=)?(\d+)", texte, re.M)
        promis_mio += int(memoire.group(1)) if memoire else 512
        if jobs and not dans_un_job(vmid, jobs, noeud):
            graves.add(vmid)
            conseils.ajouter(
                "high",
                "guest_no_backup_job",
                "%s: running and in no scheduled backup job; nothing to"
                " restore if its disk is lost." % qui,
                ["cat /etc/pve/jobs.cfg"],
            )
    if not invites or (en_marche is not None and not en_marche):
        return graves
    commandes = [
        "cat /etc/pve/jobs.cfg",
        "tail -n 20 /var/log/pve/tasks/index",
    ]
    if taches is None:
        if not jobs:
            conseils.ajouter(
                "high",
                "backups_none_recent",
                "Host: no scheduled backup job; whether a backup ran"
                " recently is unknown, the task index"
                " (/var/log/pve/tasks/index) could not be read.",
                commandes,
            )
    elif not _sauvegarde_recente(taches, maintenant):
        conseils.ajouter(
            "high",
            "backups_none_recent",
            "Host: %s and no successful backup in the last %d days; nothing"
            " recent to restore for any guest."
            % (
                "backup jobs are scheduled" if jobs else "no scheduled backup job",
                SAUVEGARDE_AGE_MAX_J,
            ),
            commandes,
        )
    total_mio = (faits.get("mem_total_kib") or 0) // 1024
    if total_mio and promis_mio > total_mio:
        conseils.ajouter(
            "high",
            "guests_memory_overcommit",
            "Host: the running guests are promised %.1f GiB of memory for"
            " %.1f GiB in the machine (%d %%); when they use it, the host"
            " kills processes (OOM) or swaps."
            % (
                promis_mio / 1024.0,
                total_mio / 1024.0,
                promis_mio * 100 // total_mio,
            ),
        )
    return graves


def _cle_vmid(paire):
    """Clé de tri numérique d'une paire (vmid, …) ; 0 pour un vmid non
    numérique."""
    return int(paire[0]) if paire[0].isdigit() else 0


def _modele(texte):
    """Vrai pour la configuration d'un modèle (template: 1)."""
    return bool(re.search(r"^template:\s*1\b", texte, re.M))


def _octets(datasets, nom, cle):
    """La propriété `cle` du dataset `nom` en entier (octets avec -p), 0
    si elle manque ou n'est pas un nombre (« - », « none »)."""
    valeur = (datasets.get(nom) or {}).get(cle, ("", ""))[0]
    return int(valeur) if valeur.isdigit() else 0


def _qui(vmid, genre, nom):
    return "%s %s (%s)" % (
        "Container" if genre == "lxc" else "VM",
        vmid,
        nom or "?",
    )


def espace_zfs(zfs, noms, conseils):
    """{pool: espace} : libre et utilisé (dataset racine), place des
    instantanés (somme des usedbysnapshots, nombre, le plus ancien) et les
    plus gros datasets par place propre (usedbydataset, au moins
    DATASET_ESPACE_MIN_OCTETS). `snapshots` vaut None quand la liste des
    instantanés n'a pas pu être lue. Ajoute le conseil des disques de
    conteneur presque pleins (_conseils_disques_pleins)."""
    datasets = zfs.get("datasets") or {}
    instantanes = zfs.get("snapshots")
    res = {}
    for pool in sorted(zfs.get("pools") or {}):
        membres = {n for n in datasets if n == pool or n.startswith(pool + "/")}
        if not membres or not _octets(datasets, pool, "used"):
            continue
        siens = [x for x in instantanes or [] if x[0].split("@", 1)[0] in membres]
        ancien = min(siens, key=lambda x: (x[2], x[0])) if siens else None
        gros = []
        for nom in sorted(
            membres, key=lambda n: (-_octets(datasets, n, "usedbydataset"), n)
        )[:DATASETS_ESPACE_MAX]:
            propre = _octets(datasets, nom, "usedbydataset")
            if propre < DATASET_ESPACE_MIN_OCTETS:
                break
            gros.append(
                {
                    "dataset": nom,
                    "used_bytes": propre,
                    "snapshots_bytes": _octets(datasets, nom, "usedbysnapshots"),
                    "refquota_bytes": _octets(datasets, nom, "refquota") or None,
                    "available_bytes": _octets(datasets, nom, "available"),
                }
            )
        res[pool] = {
            "available_bytes": _octets(datasets, pool, "available"),
            "used_bytes": _octets(datasets, pool, "used"),
            "snapshots_bytes": sum(
                _octets(datasets, n, "usedbysnapshots") for n in membres
            ),
            "snapshots": None if instantanes is None else len(siens),
            "oldest_snapshot": (
                {"name": ancien[0], "created": ancien[2]} if ancien else None
            ),
            "largest_datasets": gros,
        }
    _conseils_disques_pleins(datasets, noms, conseils)
    return res


def _disque_conteneur(texte, base):
    """(clé rootfs|mpN, point de montage) du volume `base` dans la
    configuration d'un conteneur, ou ("", "")."""
    for m in re.finditer(r"^(rootfs|mp\d+):\s*([^,\s]+)(?:,(\S*))?\s*$", texte, re.M):
        if m.group(2).split(":", 1)[-1] != base:
            continue
        if m.group(1) == "rootfs":
            return "rootfs", "/"
        point = re.search(r"(?:^|,)mp=([^,]+)", m.group(3) or "")
        return m.group(1), point.group(1) if point else "?"
    return "", ""


def _peu_libre(libre, quota):
    """Vrai quand `libre` octets sur un refquota de `quota` font un disque
    presque plein : moins de DISQUE_PART_LIBRE, ou moins de
    DISQUE_LIBRE_MIN_OCTETS et de DISQUE_PART_LIBRE_PETIT."""
    return libre < quota * DISQUE_PART_LIBRE or (
        libre < DISQUE_LIBRE_MIN_OCTETS and libre < quota * DISQUE_PART_LIBRE_PETIT
    )


def _conseils_disques_pleins(datasets, noms, conseils):
    """Un dataset à refquota presque plein (_peu_libre) : un disque de
    conteneur plein arrête PostgreSQL et Odoo. ZFS donne pour `available`
    le plus petit de (refquota - referenced) et de l'espace libre du pool :
    la place laissée par le quota se calcule donc depuis `referenced`.

    Quand le quota est en cause, le disque d'un conteneur connu reçoit la
    commande `pct resize ID CLÉ +NG`, affichée ; un autre dataset, la
    commande qui montre son espace. Quand seul le pool manque de place
    (son quota en laisse assez), agrandir le disque ne libère rien : ces
    disques sont regroupés en un conseil par pool, qui renvoie à l'espace
    du pool. Sans `referenced`, `available` sert pour les deux."""
    par_pool = {}
    for nom in sorted(datasets):
        quota = _octets(datasets, nom, "refquota")
        libre = _octets(datasets, nom, "available")
        if not quota or not _peu_libre(libre, quota):
            continue
        brut = (datasets.get(nom) or {}).get("referenced", ("", ""))[0]
        laisse = max(0, quota - int(brut)) if brut.isdigit() else libre
        if not _peu_libre(laisse, quota):
            par_pool.setdefault(nom.split("/", 1)[0], []).append((nom, libre, quota))
            continue
        base = nom.rsplit("/", 1)[-1]
        m = re.match(r"^subvol-(\d+)-disk-\d+$", base)
        vmid = m.group(1) if m else ""
        genre, nom_invite, texte = noms.get(vmid, ("", "", ""))
        cle, point = _disque_conteneur(texte, base) if genre == "lxc" else ("", "")
        if cle:
            qui = "%s: disk %s mounted on %s (%s)" % (
                _qui(vmid, genre, nom_invite),
                base,
                point,
                cle,
            )
            plus = max(AGRANDIR_MIN_GIB, int(round(quota / 2.0**30 * AGRANDIR_PART)))
            commandes = ["pct resize %s %s +%dG" % (vmid, cle, plus)]
        else:
            qui = "Dataset %s" % nom
            commandes = ["zfs list -o space %s" % shlex.quote(nom)]
        conseils.ajouter(
            "high" if libre < quota * DISQUE_PART_LIBRE_GRAVE else "medium",
            "guest_disk_full",
            "%s has only %s free of %s; a full disk stops PostgreSQL and"
            " Odoo: free space inside the guest, or enlarge the disk."
            % (qui, taille(libre), taille(quota)),
            commandes,
            [["zfs", "list", "-o", "space", nom]],
        )
    for pool, disques in sorted(par_pool.items()):
        conseils.ajouter(
            "high"
            if any(x[1] < x[2] * DISQUE_PART_LIBRE_GRAVE for x in disques)
            else "medium",
            "guest_disk_full",
            "Pool %s: %d disk(s) with a quota have little room only because"
            " the pool itself is nearly full (%s); enlarging a disk frees"
            " nothing: free space in the pool (old snapshots, backups,"
            " unused disks)."
            % (
                pool,
                len(disques),
                ", ".join(
                    "%s %s free of %s" % (x[0], taille(x[1]), taille(x[2]))
                    for x in disques[:4]
                )
                + (" and %d more" % (len(disques) - 4) if len(disques) > 4 else ""),
            ),
            [
                "zpool list -o name,size,alloc,free,cap %s" % shlex.quote(pool),
                "zfs list -o space -S used -r %s | head -15" % shlex.quote(pool),
            ],
        )


def sections_instantanes(racine, noms):
    """{vmid: {noms des sections « [instantané] »}} des configurations de
    `noms` (/etc/pve/lxc ou /etc/pve/qemu-server) : les seuls instantanés
    que Proxmox connaît, et donc les seuls que `pct|qm delsnapshot`
    accepte. Une configuration illisible donne un ensemble vide."""
    res = {}
    for vmid, (genre, _nom, _texte) in noms.items():
        texte = lire(
            racine,
            "/etc/pve/%s/%s.conf" % ("lxc" if genre == "lxc" else "qemu-server", vmid),
        )
        res[vmid] = set(re.findall(r"^\[([^\]\n]+)\]\s*$", texte or "", re.M))
    return res


def instantanes_anciens(zfs, noms, maintenant, sections):
    """{vmid: {"pool", "snapshots": [{"name", "created"}],
    "reclaim_min_bytes", "other_snapshots": [{"name", "created", "used"}]}}
    des instantanés d'invités (non modèles) plus vieux que
    INSTANTANE_VIEUX_J jours, ceux de réplication (« __ ») et « vzdump »
    exclus. `snapshots` ne garde que ceux que la configuration de l'invité
    connaît (`sections`, sections_instantanes) ; les autres, faits hors de
    Proxmox (zfs snapshot à la main, outil d'instantanés automatiques),
    vont dans `other_snapshots`, nom complet dataset@nom : Proxmox refuse
    de les supprimer et un autre outil peut s'en servir comme base
    incrémentale. La place libérée est la somme des « used » de
    `snapshots`, plus l'image mémoire vm-ID-state-NOM d'un instantané de
    VM en marche : un MINIMUM, car le « used » d'un instantané ne compte
    que ce qu'il est seul à garder, et en supprimer plusieurs libère aussi
    ce qu'ils partagent. Rien n'est demandé à ZFS : aucune commande de
    destruction, même en simulation, ne part de l'audit."""
    limite = maintenant - INSTANTANE_VIEUX_J * 86400
    datasets = zfs.get("datasets") or {}
    res = {}
    for nom, used, cree in zfs.get("snapshots") or []:
        dataset, _a, instant = nom.partition("@")
        m = RE_DATASET_INVITE.search(dataset)
        if (
            not m
            or cree >= limite
            or instant.startswith("__")
            or instant == "vzdump"
            or m.group(1) not in noms
            or _modele(noms[m.group(1)][2])
        ):
            continue
        g = res.setdefault(
            m.group(1),
            {
                "pool": dataset.split("/", 1)[0],
                "snapshots": {},
                "reclaim_min_bytes": 0,
                "other_snapshots": [],
            },
        )
        if instant not in sections.get(m.group(1), ()):
            g["other_snapshots"].append({"name": nom, "created": cree, "used": used})
            continue
        g["snapshots"][instant] = min(cree, g["snapshots"].get(instant, cree))
        g["reclaim_min_bytes"] += used
    for vmid, g in res.items():
        for dataset in datasets:
            m = re.search(r"(?:^|/)vm-%s-state-(.+)$" % vmid, dataset)
            if m and m.group(1) in g["snapshots"]:
                g["reclaim_min_bytes"] += _octets(datasets, dataset, "used")
        g["snapshots"] = [
            {"name": n, "created": c}
            for n, c in sorted(g["snapshots"].items(), key=lambda x: (x[1], x[0]))
        ]
        g["other_snapshots"].sort(key=lambda x: (x["created"], x["name"]))
    return res


def conseils_instantanes(anciens, noms, zfs, conseils):
    """Un conseil par invité aux instantanés Proxmox anciens : noms et
    dates, place libérée donnée comme minimum, une commande
    `pct|qm delsnapshot` par instantané (INSTANTANES_COMMANDES_MAX au plus,
    aucune pour un invité verrouillé), puis `zpool list` à comparer avec la
    colonne FREE d'avant. Les instantanés faits hors de Proxmox reçoivent
    un conseil à part, sans commande de suppression : `zfs list` de leurs
    datasets seulement. Les commandes sont affichées, jamais lancées."""
    pools = zfs.get("pools") or {}
    for vmid, g in sorted(anciens.items(), key=_cle_vmid):
        genre, nom, texte = noms[vmid]
        if g["snapshots"]:
            _conseil_instantanes_proxmox(vmid, g, genre, nom, texte, pools, conseils)
        autres = g.get("other_snapshots") or []
        if not autres:
            continue
        datasets = sorted({x["name"].split("@", 1)[0] for x in autres})
        conseils.ajouter(
            "low",
            "guest_old_snapshots",
            "%s: %d ZFS snapshot(s) older than %d days that the guest"
            " configuration does not list: %s; `%s delsnapshot` refuses"
            " them, and another tool (replication, automatic snapshots) may"
            " have made them and use them as an incremental base: check with"
            " that tool before removing any. They hold at least %s."
            % (
                _qui(vmid, genre, nom),
                len(autres),
                INSTANTANE_VIEUX_J,
                ", ".join(x["name"] for x in autres[:4])
                + (" and %d more" % (len(autres) - 4) if len(autres) > 4 else ""),
                "pct" if genre == "lxc" else "qm",
                taille(sum(x["used"] for x in autres)),
            ),
            [
                "zfs list -t snapshot -o name,used,creation %s" % shlex.quote(d)
                for d in datasets[:3]
            ],
        )


def _conseil_instantanes_proxmox(vmid, g, genre, nom, texte, pools, conseils):
    """Le conseil des instantanés Proxmox anciens d'un invité
    (conseils_instantanes)."""
    outil = "pct" if genre == "lxc" else "qm"
    verrou = _cle_config(texte, "lock")
    liste = ", ".join(
        "%s (%s)"
        % (
            x["name"],
            datetime.date.fromtimestamp(x["created"]).isoformat(),
        )
        for x in g["snapshots"][:6]
    )
    reste = len(g["snapshots"]) - 6
    if reste > 0:
        liste += " and %d more" % reste
    texte_conseil = (
        "%s: %d snapshot(s) older than %d days: %s; deleting them frees at"
        " least %s in pool %s (the sum of their 'used', each counting only"
        " what it alone holds), and a rollback to one of them would erase"
        " everything done since."
        % (
            _qui(vmid, genre, nom),
            len(g["snapshots"]),
            INSTANTANE_VIEUX_J,
            liste,
            taille(g["reclaim_min_bytes"]),
            g["pool"],
        )
    )
    commandes = []
    if verrou:
        texte_conseil += (
            " The guest is locked (%s): run the audit again once it is"
            " unlocked to get the commands." % verrou
        )
    else:
        commandes = [
            "%s delsnapshot %s %s" % (outil, vmid, shlex.quote(x["name"]))
            for x in g["snapshots"][:INSTANTANES_COMMANDES_MAX]
        ]
        if len(g["snapshots"]) > INSTANTANES_COMMANDES_MAX:
            commandes.append(
                "%s listsnapshot %s   # %d more"
                % (
                    outil,
                    vmid,
                    len(g["snapshots"]) - INSTANTANES_COMMANDES_MAX,
                )
            )
    libre = (pools.get(g["pool"]) or {}).get("free_bytes")
    commandes.append(
        "zpool list -o name,alloc,free,cap %s   # after: compare%s"
        % (
            shlex.quote(g["pool"]),
            " with %s free before" % taille(libre) if libre else "",
        )
    )
    conseils.ajouter("medium", "guest_old_snapshots", texte_conseil, commandes)


def _dossier_reel(base, relatif):
    """Vrai si `relatif` (« /var/lib/postgresql ») est, sous le dossier
    `base`, un vrai dossier dont aucune partie n'est un lien. `base` est le
    point de montage d'un dataset, fixé par l'hôte ; ce qui est dessous
    appartient à l'invité, qui peut y poser un lien absolu : suivi par
    l'audit, il serait résolu depuis la racine de l'HÔTE. Chaque partie
    est donc lue par lstat, sans jamais suivre de lien."""
    if not os.path.isdir(base):
        return False
    courant = base
    for partie in [x for x in relatif.split("/") if x]:
        courant = os.path.join(courant, partie)
        try:
            info = os.lstat(courant)
        except OSError:
            return False
        if not stat.S_ISDIR(info.st_mode):
            return False
    return True


def datasets_postgresql(racine, zfs, noms):
    """[{"vmid", "name", "dataset", "mountpoint", "recordsize", "ok"}] des
    conteneurs LXC (non modèles) dont le dossier PostgreSQL (PG_DOSSIER)
    est sur un dataset ZFS. Les mpN montés SOUS ce dossier (le dossier de
    données d'une version, « /var/lib/postgresql/16/main ») portent les
    données : chacun donne sa ligne. Sans eux, le point de montage le plus
    long parmi rootfs et mpN qui contient ce dossier donne la seule ligne.
    Le dossier vu de l'hôte (lu sous `racine`) doit exister, sans lien
    (_dossier_reel). `ok` : recordsize vaut PG_RECORDSIZE."""
    datasets = zfs.get("datasets") or {}
    res = []
    for vmid, (genre, nom, texte) in sorted(noms.items(), key=_cle_vmid):
        if genre != "lxc" or _modele(texte):
            continue
        montages = {}
        for m in re.finditer(r"^(rootfs|mp\d+):\s*([^,\s]+)(\S*)\s*$", texte, re.M):
            volume = m.group(2).split(":", 1)[-1]
            if m.group(1) == "rootfs":
                montages["/"] = volume
                continue
            point = re.search(r"(?:^|,)mp=([^,\s]+)", m.group(3))
            if point:
                montages[point.group(1).rstrip("/") or "/"] = volume
        dessous = sorted(p for p in montages if p.startswith(PG_DOSSIER + "/"))
        porteurs = [
            p
            for p in montages
            if p in ("/", PG_DOSSIER) or PG_DOSSIER.startswith(p + "/")
        ]
        if dessous:
            choisis = [(p, "") for p in dessous]
        elif porteurs:
            point = max(porteurs, key=len)
            choisis = [
                (
                    point,
                    PG_DOSSIER if point == "/" else PG_DOSSIER[len(point) :],
                )
            ]
        else:
            continue
        for point, dedans in choisis:
            volume = montages[point]
            dataset = next(
                (
                    d
                    for d in sorted(datasets)
                    if d == volume or d.endswith("/" + volume)
                ),
                None,
            )
            if not dataset:
                continue
            monte = datasets[dataset].get("mountpoint", ("", ""))[0]
            if not monte.startswith("/") or not _dossier_reel(
                chemin(racine, monte.rstrip("/") or "/"), dedans
            ):
                continue
            brut = datasets[dataset].get("recordsize", ("", ""))[0]
            res.append(
                {
                    "vmid": vmid,
                    "name": nom,
                    "dataset": dataset,
                    "mountpoint": point,
                    "recordsize": int(brut) if brut.isdigit() else None,
                    "ok": brut == str(PG_RECORDSIZE),
                }
            )
    return res


def conseils_postgresql(lignes, conseils):
    """recordsize=16K pour chaque dataset PostgreSQL de `lignes`
    (datasets_postgresql) qui n'y est pas ; il ne vaut que pour les
    fichiers écrits ensuite."""
    for x in lignes:
        if x["ok"]:
            continue
        conseils.ajouter(
            "medium",
            "zfs_recordsize_postgresql",
            "Container %s (%s): PostgreSQL (%s) is on dataset %s with"
            " recordsize %s; 16K matches its 8 KiB pages and avoids rewriting"
            " a large block for each page. It applies to files written"
            " afterwards only (a dump and restore rewrites them)."
            % (
                x["vmid"],
                x["name"] or "?",
                x["mountpoint"]
                if x["mountpoint"].startswith(PG_DOSSIER + "/")
                else PG_DOSSIER,
                x["dataset"],
                _recordsize(x["recordsize"]),
            ),
            ["zfs set recordsize=16K %s" % shlex.quote(x["dataset"])],
            reglages=[
                reglage_zfs(x["dataset"], "recordsize", PG_RECORDSIZE, invite=x["vmid"])
            ],
        )


def _recordsize(octets):
    """128K, 16K… ; « ? » inconnu."""
    if not octets:
        return "?"
    if octets % 1024 == 0:
        return "%dK" % (octets // 1024)
    return str(octets)


def nommer_zvols(disques, zvols, noms):
    """Pose sur chaque ligne zdN de `disques` son dataset (`zvol`), son
    invité (`guest`, vmid ou None) et le nom de celui-ci (`guest_name`),
    d'après les liens de /dev/zvol (noms_zvol)."""
    for dev, ligne in disques.items():
        dataset = (zvols or {}).get(dev)
        if not dataset:
            continue
        m = RE_DATASET_INVITE.search(dataset)
        vmid = m.group(1) if m else None
        ligne["zvol"] = dataset
        ligne["guest"] = vmid
        ligne["guest_name"] = noms.get(vmid, ("", "", ""))[1] if vmid else ""


# ----------------------------------------------------------------------- #
# Sauvegardes vzdump
# ----------------------------------------------------------------------- #
def lire_vzdump_conf(racine):
    """{clé: valeur} de /etc/vzdump.conf (« clé: valeur »)."""
    return dict(
        re.findall(
            r"^\s*([\w-]+):\s*(\S.*?)\s*$",
            lire(racine, "/etc/vzdump.conf") or "",
            re.M,
        )
    )


def retention(options):
    """La rétention lue dans les options d'un stockage, d'un job ou de
    vzdump.conf : « keep-last=3,keep-daily=7 », « maxfiles=2 », ou "" sans
    rétention (tout est gardé : keep-all=1, ou rien)."""
    gardes = [
        k.strip()
        for k in options.get("prune-backups", "").split(",")
        if k.strip()
        and k.strip() != "keep-all=1"
        and not re.match(r"^keep-[\w-]+=0$", k.strip())
    ]
    if gardes:
        return ",".join(gardes)
    maximum = options.get("maxfiles", "0")
    return "maxfiles=%s" % maximum if maximum not in ("0", "") else ""


def _retention_fixee(options):
    """retention(options) quand ces options en fixent une (prune-backups ou
    maxfiles), "" compris pour keep-all=1 ou maxfiles=0 ; None quand elles
    n'en disent rien et laissent la place à la suivante."""
    if options.get("prune-backups", "").strip() or "maxfiles" in options:
        return retention(options)
    return None


def _cible_du_job(options, general):
    """Où écrit un job vzdump, dans l'ordre de vzdump : ("storage", nom) ou
    ("dumpdir", dossier) du job, sinon ceux de vzdump.conf (`general`),
    sinon le stockage « local »."""
    for source in (options, general):
        if source.get("storage"):
            return ("storage", source["storage"])
        if source.get("dumpdir"):
            return ("dumpdir", source["dumpdir"].rstrip("/"))
    return ("storage", "local")


def retention_en_vigueur(cible, options_stockage, general, jobs):
    """La rétention appliquée aux sauvegardes de `cible` (_cible_du_job),
    dans l'ordre de vzdump : celle du job, sinon celle du stockage, sinon
    celle de vzdump.conf ; "" quand tout est gardé. Un job à keep-all=1
    garde tout, quoi que dise le stockage. Les jobs désactivés ne comptent
    pas ; sans job actif vers `cible` (sauvegarde à la main, Prune du
    stockage), le stockage puis vzdump.conf décident. Plusieurs jobs actifs
    aux rétentions différentes : leurs rétentions jointes par « | », que
    derniers_gardes ne lit pas (aucune liste « au-delà de la rétention »)."""
    repli = _retention_fixee(options_stockage)
    if repli is None:
        repli = _retention_fixee(general)
    if repli is None:
        repli = ""
    valeurs = set()
    for o in jobs:
        if o.get("enabled") == "0" or _cible_du_job(o, general) != cible:
            continue
        propre = _retention_fixee(o)
        valeurs.add(repli if propre is None else propre)
    if not valeurs:
        return repli
    if len(valeurs) == 1:
        return valeurs.pop()
    return " | ".join(sorted(v or "keep-all=1" for v in valeurs))


def derniers_gardes(texte):
    """Le nombre de sauvegardes gardées par invité quand la rétention est
    « keep-last=N » ou « maxfiles=N » seul ; None pour toute autre."""
    m = re.match(r"^(?:keep-last|maxfiles)=(\d+)$", (texte or "").strip())
    return int(m.group(1)) if m else None


def noms_du_cluster(racine, noms):
    """`noms` complété des invités des autres nœuds du cluster
    (/etc/pve/nodes/*/lxc et qemu-server) : /etc/pve/lxc et
    /etc/pve/qemu-server ne montrent que ceux du nœud local, alors qu'un
    stockage partagé garde les sauvegardes de tout le cluster. Une entrée
    de `noms` l'emporte sur celle d'un nœud."""
    res = noms_invites(racine, "/etc/pve/nodes/*")
    res.update(noms)
    return res


def lire_montages(racine):
    """[(point de montage, type, source)] de /proc/mounts, les caractères
    échappés en octal (« \\040 » pour une espace) décodés ; [] s'il est
    illisible. Lire cette table ne touche aucun système de fichiers."""

    def decoder(texte):
        return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), texte)

    res = []
    for ligne in (lire(racine, "/proc/mounts") or "").splitlines():
        c = ligne.split()
        if len(c) >= 3:
            res.append((decoder(c[1]), c[2], decoder(c[0])))
    return res


def montage_du_dossier(dossier, montages):
    """(type, source) du montage qui porte `dossier` : le plus long point
    de montage qui le contient, le dernier listé à longueur égale (un
    montage posé par-dessus cache le précédent) ; ("", "") sans table."""
    meilleur = None
    for point, genre, source in montages:
        if (dossier.rstrip("/") + "/").startswith(point.rstrip("/") + "/") and (
            meilleur is None or len(point) >= len(meilleur[0])
        ):
            meilleur = (point, genre, source)
    return meilleur[1:] if meilleur else ("", "")


def parcourir_sauvegardes(racine, dossier):
    """(sauvegardes [(vmid, octets, epoch, chemin, protégée)], autres gros
    fichiers [(octets, chemin)], dossiers restés d'une sauvegarde
    interrompue [(mtime, chemin)], complet) sous `dossier`, sous-dossiers
    compris jusqu'à SAUVEGARDES_PROFONDEUR, au plus SAUVEGARDES_ENTREES_MAX
    entrées (complet faux au-delà). Une sauvegarde est protégée quand un
    fichier « NOM.protected » l'accompagne : Proxmox ne l'élague jamais et
    ne la compte pas dans keep-last. Aucun lien n'est suivi. Les chemins
    rendus sont ceux de l'hôte, sans `racine`."""
    base = chemin(racine, dossier)
    sauvegardes, autres, restes = [], [], []
    pile = [(base, 0)]
    vues = 0
    while pile:
        courant, niveau = pile.pop()
        try:
            entrees = sorted(os.scandir(courant), key=lambda e: e.name)
        except OSError:
            continue
        presents = {e.name for e in entrees}
        for entree in entrees:
            vues += 1
            if vues > SAUVEGARDES_ENTREES_MAX:
                return sauvegardes, autres, restes, False
            try:
                info = entree.stat(follow_symlinks=False)
            except OSError:
                continue
            hote = dossier + entree.path[len(base) :]
            if entree.is_dir(follow_symlinks=False):
                if entree.name.startswith("vzdumptmp") or entree.name.endswith(".tmp"):
                    restes.append((info.st_mtime, hote))
                elif niveau < SAUVEGARDES_PROFONDEUR:
                    pile.append((entree.path, niveau + 1))
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            m = RE_SAUVEGARDE.match(entree.name)
            if m:
                g = [int(x) for x in m.groups()[2:8]]
                quand = time.mktime((g[0], g[1], g[2], g[3], g[4], g[5], 0, 0, -1))
                sauvegardes.append(
                    (
                        m.group(2),
                        info.st_size,
                        quand,
                        hote,
                        entree.name + ".protected" in presents,
                    )
                )
            elif info.st_size >= AUTRE_GROS_FICHIER_OCTETS and not (
                entree.name.endswith((".log", ".notes"))
            ):
                autres.append((info.st_size, hote))
    return sauvegardes, autres, restes, True


def _pool_du_dossier(dossier, montages):
    """Le pool qui porte `dossier` : celui du dataset monté là
    (montage_du_dossier, type zfs) ; "" pour tout autre système de
    fichiers, un NFS sous la racine ZFS d'un hôte compris, ou sans table
    des montages."""
    genre, source = montage_du_dossier(dossier, montages)
    return source.split("/", 1)[0] if genre == "zfs" else ""


def _raison_de_sauter(systeme, genre, options, sonde, dossier, montages):
    """ "" quand `dossier` peut être parcouru ; sinon pourquoi il ne l'est
    pas, pour la ligne du rapport. Un stockage désactivé est sauté. Un
    stockage en réseau (STOCKAGES_RESEAU, ou `dossier` sur un montage
    FS_RESEAU ou FUSE) n'est parcouru qu'après une sonde `stat -f` de
    `sonde` qui répond en DELAI_SONDE_S : la sonde bloquée reste dans un
    processus enfant laissé derrière, jamais dans l'audit. Sans `systeme`
    ni `stat`, rien ne sonde et le dossier n'est pas parcouru."""
    if options.get("disable", "0") in ("", "1"):
        return "storage disabled"
    fs, _source = montage_du_dossier(dossier, montages)
    if (
        genre not in STOCKAGES_RESEAU
        and fs not in FS_RESEAU
        and not fs.startswith("fuse.")
    ):
        return ""
    if systeme is None or not systeme.which("stat"):
        return "network storage, not probed"
    code, _sortie = systeme.lancer(["stat", "-f", "-c", "%T", sonde], DELAI_SONDE_S)
    if code is None:
        return "network storage that did not answer within %d s" % (DELAI_SONDE_S)
    if code != 0:
        return "network storage not readable"
    return ""


def _vus_par_proxmox(systeme, stockage):
    """Le nombre de sauvegardes que `pvesm list` voit dans `stockage`, ou
    None (pas de système, commande absente ou refusée)."""
    if systeme is None:
        return None
    code, sortie = systeme.lancer(
        ["pvesm", "list", stockage, "--content", "backup"], DELAI_PVESM_S
    )
    if code != 0:
        return None
    return max(0, len([x for x in sortie.splitlines() if x.strip()]) - 1)


def _par_invite(sauvegardes):
    """{vmid: [(epoch, octets, chemin, protégée)]} triées de la plus
    récente à la plus ancienne."""
    res = {}
    for vmid, octets, quand, chemin_s, protegee in sauvegardes:
        res.setdefault(vmid, []).append((quand, octets, chemin_s, protegee))
    for liste in res.values():
        liste.sort(reverse=True)
    return res


def _dossier_de_sauvegardes(
    racine, systeme, nom, dossier, garde, noms, datasets, montages, saut=""
):
    """La ligne d'un dossier de sauvegardes : comptes par invité (dont les
    protégées), autres gros fichiers, dossiers restés, rétention ; et, pour
    un stockage Proxmox, les sauvegardes cachées dans un sous-dossier (que
    `pvesm list` ne voit pas et où la rétention ne s'applique jamais),
    celles au-delà d'une rétention keep-last (les protégées jamais), celles
    d'invités inconnus du cluster (`noms`, noms_du_cluster). `saut`
    (_raison_de_sauter) non vide : le dossier n'est pas lu, la ligne le
    dit dans `skipped`."""
    if saut:
        sauvegardes, autres, restes, complet = [], [], [], False
    else:
        sauvegardes, autres, restes, complet = parcourir_sauvegardes(racine, dossier)
    par = _par_invite(sauvegardes)
    pool = _pool_du_dossier(dossier, montages)
    caches = [x[3] for x in sauvegardes if os.path.dirname(x[3]) != dossier]
    ligne = {
        "storage": nom,
        "path": dossier,
        "skipped": saut or None,
        "backups": len(sauvegardes),
        "bytes": sum(x[1] for x in sauvegardes) + sum(x[0] for x in autres),
        "oldest": min([x[2] for x in sauvegardes] or [None]),
        "newest": max([x[2] for x in sauvegardes] or [None]),
        "retention": garde,
        "complete": complet,
        "pool": pool,
        "pool_has_guests": bool(pool)
        and any(
            RE_DATASET_INVITE.search(n) for n in datasets if n.startswith(pool + "/")
        ),
        "per_guest": [
            {
                "vmid": vmid,
                "name": noms.get(vmid, ("", "", ""))[1],
                "count": len(liste),
                "protected": len([x for x in liste if x[3]]),
                "bytes": sum(x[1] for x in liste),
                "last": liste[0][0],
            }
            for vmid, liste in sorted(
                par.items(), key=lambda x: -sum(y[1] for y in x[1])
            )
        ],
        "other_files": [
            {"path": p, "bytes": b} for b, p in sorted(autres, reverse=True)
        ],
        "leftovers": [{"path": p, "mtime": t} for t, p in sorted(restes)],
        "hidden": None,
        "beyond_retention": [],
        "gone": [],
    }
    if nom == "dumpdir" or not sauvegardes:
        return ligne
    if caches:
        vus = _vus_par_proxmox(systeme, nom)
        if vus is None or vus < len(sauvegardes):
            ligne["hidden"] = {
                "count": len(caches),
                "seen_by_proxmox": vus,
                "folders": sorted(
                    {os.path.relpath(os.path.dirname(p), dossier) for p in caches}
                ),
                "paths": sorted(caches)[:CHEMINS_MONTRES_MAX],
            }
    n_garde = derniers_gardes(garde)
    for vmid, liste in sorted(par.items(), key=_cle_vmid):
        libres = [x for x in liste if not x[3]]
        if vmid not in noms:
            ligne["gone"].append(
                {
                    "vmid": vmid,
                    "count": len(liste),
                    "bytes": sum(x[1] for x in liste),
                }
            )
        elif n_garde is not None and len(libres) > n_garde:
            trop = libres[n_garde:]
            ligne["beyond_retention"].append(
                {
                    "vmid": vmid,
                    "name": noms[vmid][1],
                    "count": len(trop),
                    "bytes": sum(x[1] for x in trop),
                    "paths": [x[2] for x in trop][:CHEMINS_MONTRES_MAX],
                }
            )
    return ligne


def sauvegardes(racine, systeme, noms, zfs, taches, maintenant):
    """La section des sauvegardes vzdump, lue sans rien changer : les
    stockages de /etc/pve/storage.cfg qui portent des sauvegardes (dossier
    « dump » de leur chemin), les dumpdir des jobs et de /etc/vzdump.conf,
    les jobs de /etc/pve/jobs.cfg et les sauvegardes des TACHES_RECENTES_J
    derniers jours (`taches`, taches_pve). None quand rien de cela
    n'existe. `systeme` lance `pvesm list` (lecture) pour un stockage qui
    a des sauvegardes dans un sous-dossier, et la sonde `stat -f` d'un
    stockage en réseau (_raison_de_sauter) ; None évite les deux, et le
    stockage en réseau n'est alors pas parcouru."""
    general = lire_vzdump_conf(racine)
    stockages = [
        (genre, nom, o)
        for genre, nom, o in analyser_sections_pve(lire(racine, "/etc/pve/storage.cfg"))
        if o.get("path") and "backup" in o.get("content", "")
    ]
    jobs = [
        (nom, o)
        for genre, nom, o in analyser_sections_pve(lire(racine, "/etc/pve/jobs.cfg"))
        if genre == "vzdump"
    ]
    depuis = maintenant - TACHES_RECENTES_J * 86400
    recentes = [x for x in taches or [] if x[2] == "vzdump" and x[0] >= depuis]
    if not stockages and not jobs and not recentes:
        return None
    datasets = (zfs or {}).get("datasets") or {}
    montages = lire_montages(racine)
    dossiers = [
        (nom, os.path.join(o["path"], "dump"), o, genre, o["path"])
        for genre, nom, o in stockages
    ]
    connus = {x[1] for x in dossiers}
    for autre in sorted(
        {o.get("dumpdir", "") for _n, o in jobs} | {general.get("dumpdir", "")}
    ):
        if autre and autre.rstrip("/") not in connus:
            dossiers.append(
                ("dumpdir", autre.rstrip("/"), {}, "dir", autre.rstrip("/"))
            )
            connus.add(autre.rstrip("/"))
    tous = noms_du_cluster(racine, noms)
    options_jobs = [o for _n, o in jobs]
    lignes = []
    for nom, dossier, options, genre, sonde in dossiers:
        cible = ("dumpdir", dossier) if nom == "dumpdir" else ("storage", nom)
        lignes.append(
            _dossier_de_sauvegardes(
                racine,
                systeme,
                nom,
                dossier,
                retention_en_vigueur(cible, options, general, options_jobs),
                tous,
                datasets,
                montages,
                _raison_de_sauter(systeme, genre, options, sonde, dossier, montages),
            )
        )
    return {
        "storages": lignes,
        "jobs": [
            {
                "id": nom,
                "schedule": o.get("schedule", ""),
                "storage": o.get("storage") or o.get("dumpdir") or "",
                "guests": "all" if o.get("all") == "1" else o.get("vmid", ""),
                "mode": o.get("mode", "snapshot"),
                "compress": o.get("compress", ""),
                "retention": retention(o),
                "enabled": o.get("enabled") != "0",
            }
            for nom, o in jobs
        ],
        "recent": [
            {"start": x[0], "end": x[1], "vmid": x[3], "status": x[4]}
            for x in recentes[-TACHES_RECENTES_MAX:]
        ],
    }


def conseils_sauvegardes(section, noms, zfs, conseils, maintenant):
    """Les conseils de la section des sauvegardes. Chaque commande est une
    lecture (liste, recherche de ce qui déplace les fichiers) : aucune
    suppression, ni groupée ni une à une, n'est proposée ; la rétention se
    règle dans Proxmox (Datacenter > Backup > Retention, puis Prune)."""
    if not section:
        return
    pools = (zfs or {}).get("pools") or {}
    for s in section["storages"]:
        nom, dossier = s["storage"], s["path"]
        cite = shlex.quote(dossier)
        garde = s["retention"] or "none"
        cache = s["hidden"]
        if cache:
            premier = os.path.join(dossier, cache["folders"][0])
            conseils.ajouter(
                "high",
                "backup_retention_hidden",
                "Storage %s: %d backup(s) under %s but Proxmox sees %s; %d are"
                " in sub-folder(s) (%s) where the retention (%s) never"
                " applies, so they are kept for ever."
                % (
                    nom,
                    s["backups"],
                    dossier,
                    "?"
                    if cache["seen_by_proxmox"] is None
                    else cache["seen_by_proxmox"],
                    cache["count"],
                    ", ".join(cache["folders"][:3]),
                    garde,
                ),
                [
                    "pvesm list %s --content backup | head -5" % shlex.quote(nom),
                    "ls -l -a %s" % cite,
                    "ls -1t %s | head -12" % shlex.quote(premier),
                    "grep -n -i -e dumpdir -e script -e hook /etc/vzdump.conf"
                    " /etc/pve/jobs.cfg 2>/dev/null",
                    "crontab -l 2>/dev/null | grep -v '^#'",
                    "systemctl list-timers --all --no-pager | head -25",
                ],
            )
        trop = s["beyond_retention"]
        if trop:
            total = sum(x["bytes"] for x in trop)
            conseils.ajouter(
                "high" if total >= SAUVEGARDES_EN_TROP_OCTETS else "medium",
                "backup_beyond_retention",
                "Storage %s: %d backup(s) beyond the retention (%s, the %d"
                " newest of each guest kept); deleting them frees %s: %s. The"
                " paths are in the BACKUPS section; remove them from Proxmox"
                " (Prune) or one by one after checking each."
                % (
                    nom,
                    sum(x["count"] for x in trop),
                    garde,
                    derniers_gardes(s["retention"]) or 0,
                    taille(total),
                    ", ".join(
                        "%s (%s): %d (%s)"
                        % (
                            x["vmid"],
                            x["name"] or "?",
                            x["count"],
                            taille(x["bytes"]),
                        )
                        for x in sorted(trop, key=lambda y: -y["bytes"])[:6]
                    ),
                ),
                ["pvesm list %s --content backup" % shlex.quote(nom)],
            )
        if s["gone"]:
            conseils.ajouter(
                "low",
                "backup_guest_gone",
                "Storage %s: backups of guests that no longer exist are kept:"
                " %s; delete them by hand once they are no longer needed."
                % (
                    nom,
                    ", ".join(
                        "%s: %d (%s)" % (x["vmid"], x["count"], taille(x["bytes"]))
                        for x in s["gone"]
                    ),
                ),
                [
                    "ls -lh %s/vzdump-*-%s-* 2>/dev/null | head" % (cite, x["vmid"])
                    for x in s["gone"][:3]
                ],
            )
        pool = pools.get(s["pool"]) or {}
        cap = pool.get("cap_pct")
        plein = cap is not None and cap >= POOL_PLEIN_ATTN
        plus = max([x["count"] for x in s["per_guest"]] or [0])
        if (
            s["bytes"]
            and not s["retention"]
            and (plus >= SAUVEGARDES_SANS_RETENTION_MIN or plein)
        ):
            conseils.ajouter(
                "high" if plein else "medium",
                "backup_no_retention",
                "Storage %s: %d backup file(s) (%s) and no retention%s; set a"
                " retention on the backup job (Datacenter > Backup >"
                " Retention, e.g. keep-last=2, keep-daily=7, keep-weekly=4),"
                " then remove the old ones with Prune."
                % (
                    nom,
                    s["backups"] + len(s["other_files"]),
                    taille(s["bytes"]),
                    " and they fill pool %s (used %d %%)" % (s["pool"], cap)
                    if plein
                    else "",
                ),
                [
                    "ls -lhS %s | head -40" % cite,
                    "grep -A8 vzdump /etc/pve/jobs.cfg",
                ],
            )
        elif (
            s["bytes"]
            and plein
            and pool.get("size_bytes")
            and s["bytes"] >= pool["size_bytes"] * SAUVEGARDES_PART_POOL
        ):
            conseils.ajouter(
                "high",
                "backup_fill_pool",
                "Storage %s: the backups (%s) are the largest part of pool %s"
                " (used %d %%) with retention %s; keep fewer of them, or move"
                " them to another disk."
                % (nom, taille(s["bytes"]), s["pool"], cap, garde),
            )
        if s["bytes"] and s["pool_has_guests"]:
            conseils.ajouter(
                "medium",
                "backup_same_pool",
                "Storage %s: the backups are on pool %s, with the disks of the"
                " guests; a failure of the pool loses the guests AND their"
                " backups, and each backup competes with the guests for the"
                " same disks: another disk, a NAS or Proxmox Backup Server."
                % (nom, s["pool"]),
            )
        for reste in s["leftovers"]:
            if maintenant - reste["mtime"] > RESTE_ABANDONNE_S:
                conseils.ajouter(
                    "low",
                    "backup_leftover",
                    "%s: folder left by an interrupted backup (%s); remove it"
                    " when no backup is running."
                    % (
                        reste["path"],
                        datetime.date.fromtimestamp(reste["mtime"]).isoformat(),
                    ),
                    ["ls -l -a %s" % shlex.quote(reste["path"])],
                )


# ----------------------------------------------------------------------- #
# Invités : écrivains, configuration au-delà de la perte de données
# ----------------------------------------------------------------------- #
def _agent_actif(texte):
    return bool(re.search(r"^agent:\s*(?:enabled=)?1\b", texte, re.M))


def conseils_ecrivains(invites, zfs, io_psi, noms, conseils):
    """Un invité qui fait au moins ECRIVAIN_PART_MIN des écritures des
    invités (et ECRIVAIN_OPS_MIN par seconde, compteurs objset), sur un
    pool dont les disques de données sont rotatifs, pendant que l'hôte
    attend le disque (IO_PSI_ATTN) : les lectures des autres invités
    attendent derrière. La commande qui trouve l'écrivain à l'intérieur
    est affichée (pct exec, qm guest exec avec l'agent, sinon à lancer
    dans la VM)."""
    some = io_psi.get("some_avg") or 0
    lignes = [g for g in invites or [] if g.get("io_source") == "zfs"]
    total = sum(g.get("writes_s_avg") or 0 for g in lignes)
    if some < IO_PSI_ATTN or total < ECRIVAIN_OPS_MIN:
        return
    rotatifs = {
        nom
        for nom, p in ((zfs or {}).get("pools") or {}).items()
        if "HDD" in (p.get("media") or [])
    }
    regarde = (
        "pidstat -d 10 3 2>/dev/null || iotop -boPa -n 3 -d 10; journalctl --disk-usage"
    )
    for g in sorted(lignes, key=lambda x: -(x.get("writes_s_avg") or 0)):
        ecritures = g.get("writes_s_avg") or 0
        part = ecritures / total
        if part < ECRIVAIN_PART_MIN or ecritures < ECRIVAIN_OPS_MIN:
            break
        sur = sorted(set(g.get("pools") or []) & rotatifs)
        if not sur:
            continue
        vmid = g["vmid"]
        texte = noms.get(vmid, ("", "", ""))[2]
        if g["kind"] == "lxc":
            commande = "pct exec %s -- sh -c %s" % (vmid, shlex.quote(regarde))
        elif _agent_actif(texte):
            commande = "qm guest exec %s --timeout 60 -- sh -c %s" % (
                vmid,
                shlex.quote(regarde),
            )
        else:
            commande = regarde + "   # inside the VM"
        conseils.ajouter(
            "medium",
            "guest_heavy_writer",
            "%s makes %.0f %% of the writes of the guests (%.0f per second) on"
            " the rotational pool %s while the tasks wait for the disk %.1f %%"
            " of the time; the reads of the other guests wait behind these"
            " writes. Find the writer inside it; monitoring and logs are the"
            " usual cause (journald: SystemMaxUse=)."
            % (
                _qui(vmid, g["kind"], g.get("name")),
                part * 100,
                ecritures,
                ", ".join(sur),
                some,
            ),
            [commande],
        )


def _carte_virtio(options):
    """Les options d'une carte réseau émulée avec le modèle remplacé par
    virtio et l'adresse MAC gardée : « e1000=AA:…,bridge=vmbr0 » →
    « virtio=AA:…,bridge=vmbr0 »."""
    modele, _egal, reste = options.partition("=")
    return "virtio=" + reste if modele in CARTES_EMULEES else options


def _config_conteneur(vmid, qui, texte, memoire, conseils, notes, bons):
    """Les constats d'un conteneur hors perte de données."""
    if _cle_config(texte, "unprivileged", "0") != "1":
        conseils.ajouter(
            "low",
            "ct_privileged",
            "%s: privileged container (unprivileged: 1 missing); root inside"
            " it is root on the host if it escapes. The conversion goes"
            " through a backup and a restore with --unprivileged." % qui,
        )
    else:
        bons.append("unprivileged")
    for m in re.finditer(r"^(lxc\.[\w.]+):\s*(.+?)\s*$", texte, re.M):
        if "apparmor" in m.group(1) and "unconfined" in m.group(2):
            conseils.ajouter(
                "medium",
                "ct_apparmor_unconfined",
                "%s: AppArmor disabled (%s: %s); the container is no longer"
                " confined by the host." % (qui, m.group(1), m.group(2)),
                ["grep -n apparmor /etc/pve/lxc/%s.conf" % vmid],
            )
    for m in re.finditer(r"^(mp\d+):\s*(/[^,\s]*)(?:,(\S*))?\s*$", texte, re.M):
        point = re.search(r"(?:^|,)mp=([^,]+)", m.group(3) or "")
        notes.append(
            "%s: %s (%s) is a folder of the host (%s), never in the backups"
            " of the container: back it up on the host."
            % (qui, m.group(1), point.group(1) if point else "?", m.group(2))
        )
    if not _cle_config(texte, "cores") and not _cle_config(texte, "cpulimit"):
        notes.append(
            "%s: no processor limit (cores); it can use every core of the host." % qui
        )
    if _cle_config(texte, "swap", "512") == "0" and memoire < CT_PETITE_MEMOIRE_MIO:
        notes.append(
            "%s: %d MiB of memory and no swap; a peak kills its processes"
            " (OOM)." % (qui, memoire)
        )


def _config_vm(vmid, qui, texte, memoire, sur_zfs, conseils, notes, bons):
    """Les constats d'une VM hors perte de données. `sur_zfs(volume)` dit
    si un volume « stockage:image » est sur un pool ZFS local : seul un tel
    disque rend au pool la place libérée par discard."""
    if _agent_actif(texte):
        bons.append("guest agent enabled")
    else:
        conseils.ajouter(
            "low",
            "vm_no_agent",
            "%s: QEMU guest agent not enabled; backups cannot freeze its"
            " file systems, so they are less consistent." % qui,
            [
                "qm set %s --agent enabled=1" % vmid,
                "apt install -y qemu-guest-agent   # inside the VM, then stop"
                " and start the VM",
            ],
        )
    sans_discard = []
    for m in re.finditer(
        r"^((scsi|virtio)\d+):\s*([^,\s]+)(?:,(\S*))?\s*$", texte, re.M
    ):
        disque, volume, options = m.group(1), m.group(3), m.group(4) or ""
        if (
            "media=cdrom" in options
            or volume == "none"
            or "cloudinit" in volume
            or re.search(r"(?:^|,)discard=on(?:,|$)", options)
            or not sur_zfs(volume)
        ):
            continue
        # Une option discard déjà présente (discard=ignore) est retirée :
        # qm set refuse une clé répétée.
        sans_discard.append(
            (
                disque,
                ",".join(
                    [volume]
                    + [
                        o
                        for o in options.split(",")
                        if o and not o.startswith("discard=")
                    ]
                ),
            )
        )
    if sans_discard:
        conseils.ajouter(
            "low",
            "vm_disk_no_discard",
            "%s: disk(s) %s without discard=on; the room freed inside the VM"
            " is never given back to the pool."
            % (qui, ", ".join(d for d, _o in sans_discard)),
            [
                "qm set %s --%s %s   # applied at the next stop and start of"
                " the VM" % (vmid, disque, shlex.quote(options + ",discard=on"))
                for disque, options in sans_discard
            ]
            + [
                (
                    "qm guest exec %s -- fstrim -av" % vmid
                    if _agent_actif(texte)
                    else "fstrim -av   # inside the VM"
                )
                + "   # after that start: gives back the room already freed"
            ],
        )
    for m in re.finditer(r"^(net\d+):\s*(\S+)\s*$", texte, re.M):
        modele = m.group(2).split("=", 1)[0]
        if modele in CARTES_EMULEES:
            conseils.ajouter(
                "low",
                "vm_nic_emulated",
                "%s: network card %s emulated (%s); virtio is faster and costs"
                " the host less processor (the guest needs the driver). Takes"
                " effect after a VM restart." % (qui, m.group(1), modele),
                [
                    "qm set %s --%s %s"
                    % (
                        vmid,
                        m.group(1),
                        shlex.quote(_carte_virtio(m.group(2))),
                    )
                ],
            )
    if _cle_config(texte, "balloon") == "0" and memoire >= VM_GROSSE_MEMOIRE_MIO:
        notes.append(
            "%s: %d GiB of memory without ballooning; all of it stays taken"
            " from the host once the VM touched it." % (qui, memoire // 1024)
        )


def config_invites(racine, noms, faits, zfs, conseils, graves, anciens):
    """La configuration des invités au-delà de la perte de données
    (conseils_perte_donnees), lue dans /etc/pve sans rien changer : invité
    en marche sans onboot, conteneur privilégié ou hors AppArmor, VM sans
    agent QEMU, disque de VM sans discard=on sur ZFS, carte réseau émulée,
    plus de MEMOIRE_PROMISE_ZFS_PART de la RAM promise sur un hôte ZFS. Les
    constats sans réglage clair restent des notes : dossier de l'hôte
    monté, disques inutilisés, aucune limite de cœurs, petit conteneur
    sans swap, grosse VM sans ballooning, verrou tenu par une tâche en
    cours. Les modèles sont ignorés.

    Rend {"checked", "notes": [texte], "ok": [texte]} : une ligne « ok »
    par invité sain, qui dit ce qui a été vérifié, sauf pour les invités de
    `graves` (perte de données déjà signalée). `anciens`
    (instantanes_anciens) ou la liste des instantanés illisible : « no old
    snapshot » n'est pas affirmé."""
    en_marche = set(cgroups_invites(racine)) if faits.get("cgroup_v2") else None
    jobs = jobs_sauvegarde(racine)
    noeud = nom_noeud(racine)
    actives = taches_actives(racine) or {}
    instantanes_lus = (zfs or {}).get("snapshots") is not None
    stockages_zfs = {
        nom
        for genre, nom, _o in analyser_sections_pve(
            lire(racine, "/etc/pve/storage.cfg")
        )
        if genre == "zfspool"
    }
    datasets = (zfs or {}).get("datasets") or {}

    def sur_zfs(volume):
        """Vrai pour un volume d'un stockage zfspool, ou dont l'image est
        un dataset connu ; jamais sans ZFS."""
        stockage, _deux, image = volume.partition(":")
        return bool(zfs) and (
            stockage in stockages_zfs
            or any(d == image or d.endswith("/" + image) for d in datasets)
        )

    notes, bons_invites = [], []
    promis_mio = 0
    verifies = 0
    for vmid, (genre, nom, texte) in sorted(noms.items(), key=_cle_vmid):
        if _modele(texte):
            continue
        verifies += 1
        qui = _qui(vmid, genre, nom)
        outil = "pct" if genre == "lxc" else "qm"
        brut = _cle_config(texte, "memory", "512")
        memoire = int(brut) if brut.isdigit() else 512
        bons = []
        marche = en_marche is not None and vmid in en_marche
        if marche:
            promis_mio += memoire
            if _cle_config(texte, "onboot", "0") == "1":
                bons.append("starts with the host")
            else:
                conseils.ajouter(
                    "medium",
                    "guest_no_onboot",
                    "%s: running but does not start with the host (onboot"
                    " missing); after a restart or a power cut of the host it"
                    " stays stopped." % qui,
                    ["%s set %s --onboot 1" % (outil, vmid)],
                )
            if jobs and dans_un_job(vmid, jobs, noeud):
                bons.append("in a backup job")
        verrou = _cle_config(texte, "lock")
        if verrou and actives.get(vmid):
            notes.append(
                "%s: locked (%s) by a task running now (%s); normal, its"
                " snapshots and changes wait for the end of the task."
                % (qui, verrou, ", ".join(sorted(set(actives[vmid]))))
            )
        inutiles = re.findall(r"^(unused\d+):\s*(\S+)", texte, re.M)
        if inutiles:
            notes.append(
                "%s: %d unused disk(s) kept (%s); they still take room in the"
                " pool." % (qui, len(inutiles), ", ".join(v for _k, v in inutiles[:3]))
            )
        if genre == "lxc":
            _config_conteneur(vmid, qui, texte, memoire, conseils, notes, bons)
        else:
            _config_vm(vmid, qui, texte, memoire, sur_zfs, conseils, notes, bons)
        if vmid not in graves:
            bons.append(
                "every disk in the backups"
                + ("" if genre == "lxc" else ", none with an unsafe cache")
            )
        if instantanes_lus and vmid not in anciens:
            bons.append("no old snapshot")
        if bons and vmid not in graves:
            bons_invites.append("%s: %s" % (qui, ", ".join(bons)))
    total_mio = (faits.get("mem_total_kib") or 0) // 1024
    if zfs and total_mio and promis_mio:
        part = promis_mio / float(total_mio)
        if MEMOIRE_PROMISE_ZFS_PART < part <= 1:
            conseils.ajouter(
                "low",
                "guests_memory_high_zfs",
                "Host: the running guests are promised %d %% of the memory"
                " (%.1f of %.1f GiB); little is left for the ZFS cache (ARC),"
                " which is what keeps rotational disks bearable."
                % (part * 100, promis_mio / 1024.0, total_mio / 1024.0),
            )
    return {"checked": verifies, "notes": notes, "ok": bons_invites}


def heures_attente(ech):
    """[(début de l'heure, « AAAA-MM-JJ HHh », moyenne de PSI io some)] des
    heures de l'horloge locale de la mesure, attente décroissante. Une
    heure de moins de HEURE_ECHANTILLONS_MIN échantillons, ou dont les
    intervalles (« dt » de chaque échantillon, qui finit à « wall ») couvrent
    moins de HEURE_COUVERTURE_MIN de ses 3600 s, est écartée."""
    heures = {}
    for s in ech:
        valeur = s.get("psi", {}).get("io", {}).get("some")
        if valeur is None or not s.get("wall"):
            continue
        debut = datetime.datetime.fromtimestamp(s["wall"]).replace(
            minute=0, second=0, microsecond=0
        )
        heures.setdefault(debut, []).append((valeur, s.get("dt") or 0))
    res = [
        (
            time.mktime(debut.timetuple()),
            debut.strftime("%Y-%m-%d %Hh"),
            sum(x[0] for x in v) / len(v),
        )
        for debut, v in heures.items()
        if len(v) >= HEURE_ECHANTILLONS_MIN
        and sum(x[1] for x in v) >= HEURE_COUVERTURE_MIN * 3600
    ]
    return sorted(res, key=lambda x: (-x[2], x[0]))


def attente_concentree(ech):
    """(pire quart des heures, part de l'attente qu'il porte, moyenne des
    autres heures), ou None : moins de HEURES_MIN heures complètes, ou
    aucune attente. Le pire quart compte au moins une heure."""
    heures = heures_attente(ech)
    if len(heures) < HEURES_MIN:
        return None
    total = sum(h[2] for h in heures)
    if total <= 0:
        return None
    k = max(1, len(heures) // 4)
    pires, autres = heures[:k], heures[k:]
    return (
        pires,
        sum(h[2] for h in pires) / total,
        sum(h[2] for h in autres) / len(autres),
    )


def invite_le_plus_charge(invites, pools_rotatifs, pools_rapides=()):
    """Le vmid de l'invité qui demande le plus aux disques, ou None quand
    aucun n'a d'activité mesurée. `invites` est déjà trié (opérations,
    puis débit). Un invité dont tous les pools sont dans `pools_rapides`
    (SSD ou NVMe seulement) est écarté : il ne profiterait pas d'un SSD.
    Un invité sur un pool rotatif (`pools_rotatifs`) reste candidat, comme
    un invité sans pool ZFS, qui peut vivre sur des disques rotatifs hors
    ZFS (LVM, dossier) ; le tri par opérations place d'abord les invités
    ZFS mesurés."""
    rapides = set(pools_rapides) - set(pools_rotatifs)
    actifs = [
        g
        for g in invites
        if (_operations(g) > 0 or (g["io_bytes_s_avg"] or 0) > 0)
        and not (g.get("pools") and set(g["pools"]) <= rapides)
    ]
    return actifs[0]["vmid"] if actifs else None


def _taches_dans(heures, taches):
    """« type id HH:MM-HH:MM » des tâches Proxmox de TYPES_TACHES_DISQUE
    qui recouvrent une des `heures` [(début, libellé, moyenne)], triées et
    sans doublon."""
    res = set()
    for debut, _libelle, _moyenne in heures:
        for a, b, genre, ident, _statut in taches or ():
            if genre not in TYPES_TACHES_DISQUE:
                continue
            if a < debut + 3600 and b > debut:
                res.add(
                    "%s%s %s-%s"
                    % (
                        genre,
                        " " + ident if ident else "",
                        datetime.datetime.fromtimestamp(a).strftime("%H:%M"),
                        datetime.datetime.fromtimestamp(b).strftime("%H:%M"),
                    )
                )
    return sorted(res)


def reponse_ssd(faits, disques, zfs, io_psi, invites, ech=None, taches=None):
    """« Des disques SSD sont-ils justifiés ? »

    Candidats : les disques physiques rotatifs qui PORTENT de la charge
    (dans les données d'un pool, ou actifs au 95e centile). Aucun →
    not_applicable. yes : un candidat à « limiting », ou une pression
    d'E/S forte alors que les rotatifs portent la majorité de
    l'utilisation ou du débit mesurés ; une pression due à un pool SSD
    ne vise donc pas un disque rotatif oisif. not_yet : un candidat à
    « watch », ou une pression modérée imputable aux rotatifs. no sinon.

    not_whole_day remplace yes quand, sur une mesure d'au moins HEURES_MIN
    heures (`ech`), le pire quart des heures porte
    PART_HEURES_CONCENTREES de l'attente et que les autres heures restent
    sous IO_PSI_ATTN : sauvegardes ou vérifications nocturnes, que des SSD
    ne changeraient pas pour les heures d'usage. "hours" liste ces heures,
    "tasks" les tâches Proxmox (`taches`, taches_pve) qui y ont tourné.

    "guest" nomme l'invité qui demande le plus aux pools rotatifs, ou
    None. `zfs` à None alors que faits["zfs_loaded"] est vrai : les pools
    n'ont pas pu être lus, l'appartenance d'un disque à un pool est
    inconnue et la raison le dit au lieu d'affirmer qu'il n'en a aucun.
    """
    rotatifs = sorted(
        nom
        for nom, info in faits["disks"].items()
        if info["physical"] and info["kind"] == "HDD"
    )
    dans_pools = set()
    for p in ((zfs or {}).get("pools") or {}).values():
        dans_pools.update(p["data_disks"])
    actifs = [
        d
        for d in rotatifs
        if d in dans_pools
        or ((disques.get(d) or {}).get("util_p95") or 0) >= ACTIVITE_UTIL_P95_MIN
    ]
    res = {
        "answer": "not_applicable",
        "rotational_disks": actifs,
        "reason": "",
        "steps": [],
        "guest": None,
        "hours": [],
        "tasks": [],
    }
    if not rotatifs:
        res["reason"] = "no rotational (HDD) disk on this host"
        return res
    if not actifs:
        if zfs is None and faits.get("zfs_loaded"):
            res["reason"] = (
                "the rotational disks (%s) carry no measured load; whether"
                " they belong to a ZFS pool is unknown, the pools could not"
                " be read (see notes)" % ", ".join(rotatifs)
            )
        else:
            res["reason"] = (
                "the rotational disks (%s) carry no measured load and belong"
                " to no ZFS pool" % ", ".join(rotatifs)
            )
        return res
    physiques = [
        d
        for d, ligne in disques.items()
        if (faits["disks"].get(d) or {}).get("physical") and ligne["kind"] != "virtual"
    ]

    def part(cles):
        total = sum(sum(disques[d][c] or 0 for c in cles) for d in physiques)
        rot = sum(sum(disques[d][c] or 0 for c in cles) for d in actifs if d in disques)
        return rot / total if total > 0 else 0.0

    majorite = (
        part(("util_avg",)) >= PART_ROTATIFS_MAJORITE
        or part(("rkb_s_avg", "wkb_s_avg")) >= PART_ROTATIFS_MAJORITE
    )
    some = io_psi.get("some_avg") or 0
    full = io_psi.get("full_avg") or 0
    limites = [d for d in actifs if (disques.get(d) or {}).get("level") == "limiting"]
    surveilles = [d for d in actifs if (disques.get(d) or {}).get("level") == "watch"]
    pools_rotatifs = {
        nom
        for nom, p in ((zfs or {}).get("pools") or {}).items()
        if "HDD" in (p.get("media") or [])
    }
    pools_rapides = {
        nom
        for nom, p in ((zfs or {}).get("pools") or {}).items()
        if p.get("media") and set(p["media"]) <= {"SSD", "NVMe"}
    }
    res["guest"] = invite_le_plus_charge(invites, pools_rotatifs, pools_rapides)
    goulot = limites or (majorite and (some >= IO_PSI_LIMITE or full >= IO_FULL_LIMITE))
    concentree = attente_concentree(ech or []) if goulot else None
    if (
        concentree
        and concentree[1] >= PART_HEURES_CONCENTREES
        and concentree[2] < IO_PSI_ATTN
    ):
        pires, part_pires, autres = concentree
        res["answer"] = "not_whole_day"
        res["hours"] = [
            {"hour": libelle, "io_some_avg": moyenne}
            for _debut, libelle, moyenne in pires
        ]
        res["tasks"] = _taches_dans(pires, taches)
        res["reason"] = (
            "the waits for the rotational disks (%s) are concentrated in a"
            " few hours: %.0f %% of the wait in %s; the other hours %.1f %%"
            " on average (all tasks over the whole measurement %.1f %%)."
            " Move or lighten the work of those hours (backups to another"
            " disk or a Proxmox Backup Server, dumps at other times) instead"
            " of buying SSD, and measure the busy hours of the day before"
            " deciding"
            % (
                ", ".join(actifs),
                part_pires * 100,
                ", ".join(
                    "%s (%.1f %%)" % (libelle, moyenne)
                    for _debut, libelle, moyenne in pires
                ),
                autres,
                full,
            )
        )
    elif goulot:
        res["answer"] = "yes"
        res["reason"] = (
            "the rotational disks (%s) are a measured bottleneck: tasks"
            " waited for the disks %.1f %% of the time (all tasks %.1f %%)"
            % (", ".join(actifs), some, full)
        )
        if limites:
            ligne = disques[limites[0]]
            res["reason"] += ", %s busy %s %% with %s ms per operation" % (
                limites[0],
                fmt(ligne["util_p95"], "{:.0f}"),
                fmt(
                    max(ligne["r_await_p95"] or 0, ligne["w_await_p95"] or 0),
                    "{:.0f}",
                ),
            )
        etapes = []
        if zfs:
            etapes.append("a larger ZFS ARC if the RAM allows it")
            if any("HDD" in p["media"] for p in zfs["pools"].values()):
                etapes.append(
                    "a mirrored SSD 'special' vdev (metadata and small blocks)"
                )
                etapes.append("a mirrored SSD log device (SLOG) for synchronous writes")
        etapes.append(
            "then SSD storage for the busiest guest%s"
            % (" (%s)" % res["guest"] if res["guest"] else "")
        )
        res["steps"] = etapes
    elif surveilles or (majorite and some >= IO_PSI_ATTN):
        res["answer"] = "not_yet"
        res["reason"] = (
            "the rotational disks slow things down only at peaks (disk wait"
            " %.1f %% on average); measure over a full day (--duration 24h)"
            " including backups and busy hours" % some
        )
    else:
        res["answer"] = "no"
        res["reason"] = (
            "the rotational disks are not a limit for this load (disk wait"
            " %.1f %% on average, no disk saturated); slow first page loads"
            " after a restart come from a cold cache, not the disk type" % some
        )
    return res


def analyser(
    ech,
    faits,
    zfs,
    blocs,
    noms,
    racine,
    invites_ignores,
    cumul=None,
    maintenant=None,
    taches_vues=None,
    systeme=None,
    etat_avant=None,
    supplements=None,
    details=None,
):
    """Toutes les sections du rapport, au format du JSON (sans l'en-tête).
    `maintenant` (epoch, l'horloge murale par défaut) date la fin de la
    mesure ; `taches_vues` liste les tâches de l'hôte qui chargeaient le
    disque au début ou à la fin (taches_hote). Les tâches Proxmox
    (taches_pve) sont lues ici, une fois, pour la réponse SSD et les
    sauvegardes. `systeme` lance `pvesm list` (lecture) quand un stockage
    garde des sauvegardes dans un sous-dossier ; None l'évite.

    `etat_avant` (document de lire_etat, None sans état) donne la section
    `history` : les compteurs de panne qui ont augmenté depuis le passage
    précédent, chacun en conseil ; `details` (détails SMART par disque,
    sante_smart) y ajoute ATTRIBUTS_SANTE et les erreurs de média NVMe,
    comme dans l'état que _main réécrit. `supplements(conseils)` ajoute ceux des
    options (`--inside`, `--io-latency`, `--parent-files`) avant le tri.
    `_reads` porte les lectures attachées aux conseils, pour `--collect`,
    et `_tunings` leurs réglages réversibles, pour `--apply` ; ni l'une ni
    l'autre ne sort dans le JSON."""
    if maintenant is None:
        maintenant = time.time()
    conseils = Conseils()
    cpu, v_cpu = analyser_cpu(ech, faits, conseils)
    memoire, v_mem = analyser_memoire(ech, faits, conseils)
    arc = analyser_arc(ech, memoire, v_mem["level"], conseils)
    disques = analyser_disques(ech, faits, blocs, conseils, cumul)
    nommer_zvols(disques, faits.get("zvols"), noms)
    io_psi = analyser_io_psi(ech, taches_vues)
    v_disques = verdict_disques(disques, io_psi, zfs)
    reseau, v_reseau = analyser_reseau(ech, racine)
    analyser_zfs(zfs, io_psi, conseils)
    taches = taches_pve(racine) if noms else None
    invites = None
    if not invites_ignores:
        invites = analyser_invites(ech, noms, pools_invites(racine))
    graves = conseils_config_vm(noms, conseils)
    if noms:
        graves |= conseils_perte_donnees(
            racine, noms, faits, conseils, maintenant, taches
        )
    anciens, postgresql, espace = {}, [], {}
    if zfs:
        espace = espace_zfs(zfs, noms, conseils)
        anciens = instantanes_anciens(
            zfs, noms, maintenant, sections_instantanes(racine, noms)
        )
        conseils_instantanes(anciens, noms, zfs, conseils)
        postgresql = datasets_postgresql(racine, zfs, noms)
        conseils_postgresql(postgresql, conseils)
    conseils_ecrivains(invites, zfs, io_psi, noms, conseils)
    config = None
    if noms:
        config = config_invites(racine, noms, faits, zfs, conseils, graves, anciens)
    section_sauvegardes = sauvegardes(racine, systeme, noms, zfs, taches, maintenant)
    conseils_sauvegardes(section_sauvegardes, noms, zfs, conseils, maintenant)
    section_zfs = None
    if zfs is not None or arc is not None:
        section_zfs = {
            "arc": arc,
            "pools": (zfs or {}).get("pools") or {},
            "summary": (zfs or {}).get("summary", ""),
            "datasets_flagged": (zfs or {}).get("datasets_flagged") or [],
            "space": espace,
            "old_snapshots": anciens,
            "postgresql": postgresql,
        }
    historique = None
    if etat_avant is not None:
        changements = comparer_etats(
            etat_avant, etat_courant(faits, zfs, maintenant, details)
        )
        conseils_hausses(changements, conseils)
        historique = {
            "previous": _date_iso(etat_avant.get("saved")),
            "changes": changements,
        }
    if supplements is not None:
        supplements(conseils)
    ssd = reponse_ssd(faits, disques, zfs, io_psi, invites or [], ech, taches)
    verdicts = {
        "cpu": v_cpu,
        "memory": v_mem,
        "disks": v_disques,
        "network": v_reseau,
    }
    if not ech:
        verdicts = {}
        ssd = {
            "answer": "not_applicable",
            "rotational_disks": [],
            "reason": "no sample taken",
            "steps": [],
            "guest": None,
            "hours": [],
            "tasks": [],
        }
    return {
        "cpu": cpu,
        "memory": memoire,
        "disks": disques,
        "io_psi": io_psi,
        "network": reseau,
        "zfs": section_zfs,
        "guests": invites,
        "guest_config": config,
        "backups": section_sauvegardes,
        "verdicts": verdicts,
        "ssd": ssd,
        "suggestions": conseils.tries(),
        "history": historique,
        "_reads": conseils.lectures,
        "_tunings": conseils.reglages,
    }


def arrondir(objet):
    """Les flottants du rapport à deux décimales, récursivement."""
    if isinstance(objet, float):
        return round(objet, 2)
    if isinstance(objet, dict):
        return {k: arrondir(v) for k, v in objet.items()}
    if isinstance(objet, (list, tuple)):
        return [arrondir(v) for v in objet]
    return objet


# ----------------------------------------------------------------------- #
# Rapport texte
# ----------------------------------------------------------------------- #
class Rendu:
    """Étiquettes de niveau, en couleur sur un terminal sans NO_COLOR."""

    COULEURS = {"ok": "32", "watch": "33", "limiting": "31"}

    def __init__(self, couleur):
        self.couleur = couleur

    def colorer(self, code, texte):
        return "\x1b[%sm%s\x1b[0m" % (code, texte) if self.couleur else texte

    def etiquette(self, niveau):
        if niveau is None:
            return "[-]"
        return self.colorer(self.COULEURS[niveau], "[%s]" % niveau.upper())


def go(octets):
    return "-" if octets is None else "%.1f GiB" % (octets / float(2**30))


def taille(octets):
    """Des octets dans la plus grande unité binaire : 1.5 TiB, 12.0 GiB,
    640 MiB ; « - » pour None."""
    if octets is None:
        return "-"
    for unite, valeur in (("TiB", 2**40), ("GiB", 2**30)):
        if octets >= valeur:
            return "%.1f %s" % (octets / float(valeur), unite)
    return "%.0f MiB" % (octets / float(2**20))


def _texte_entete(r, faits):
    plateforme = faits["pve"] or "Linux " + faits["kernel"]
    out = [
        "PERFORMANCE OF %s - %s - %d sample(s) from %s over %s"
        % (
            r["host"],
            plateforme,
            r["samples"],
            r["started"],
            duree_humaine(r["duration_s"]),
        )
    ]
    avec_psi = (
        r["cpu"]["psi_some_avg"] is not None or r["io_psi"]["some_avg"] is not None
    )
    out.append(
        "  (waiting times from %s; this program used %.2f s of processor in"
        " all)" % ("/proc/pressure" if avec_psi else "unavailable", r["cost_cpu_s"])
    )
    out.extend("  Note: " + note for note in r["notes"])
    out.append("")
    if not r["samples"]:
        out.append("No sample taken: nothing to analyse (interrupted too early).")
    return out


def _texte_cpu(c, faits):
    out = [
        "PROCESSOR - %s, %s logical core(s), governor %s"
        % (
            faits["cpu_model"] or "?",
            faits["cores"],
            faits["governor"] or "?",
        ),
        "  busy: average %s %%, 95 %% of the time under %s %%, peak %s %%"
        " - iowait %s %% - steal %s %%"
        % (
            fmt(c["busy_avg"], "{:.0f}"),
            fmt(c["busy_p95"], "{:.0f}"),
            fmt(c["busy_max"], "{:.0f}"),
            fmt(c["iowait_avg"]),
            fmt(c["steal_avg"]),
        ),
        "  load: average %s, 95th percentile %s (%s per core); Linux load"
        " also counts tasks waiting for the disk"
        % (
            fmt(c["load_avg"]),
            fmt(c["load_p95"]),
            fmt(c["load_per_core_p95"], "{:.2f}"),
        ),
    ]
    if c["psi_some_avg"] is not None:
        out.append(
            "  waiting for a processor (PSI cpu some): average %s %%, 95 %% of"
            " the time under %s %%" % (fmt(c["psi_some_avg"]), fmt(c["psi_some_p95"]))
        )
    out.append("")
    return out


def _kio_en_octets(x):
    return None if x is None else x * 1024


def _texte_memoire(m, arc, faits, rendu):
    out = [
        "MEMORY - %s total, available at least %s (average %s) - swap used"
        " %s - swappiness %s - KSM %s"
        % (
            go(_kio_en_octets(m["total_kib"])),
            go(_kio_en_octets(m["available_min_kib"])),
            go(_kio_en_octets(m["available_avg_kib"])),
            go(_kio_en_octets(m["swap_used_kib"])),
            faits["swappiness"] or "?",
            "on" if faits["ksm"].get("run") else "off",
        ),
        "  swap in %s KiB/s, swap out %s KiB/s on average"
        % (fmt(m["swap_in_kib_s_avg"]), fmt(m["swap_out_kib_s_avg"])),
    ]
    if m["psi_some_avg"] is not None:
        out.append(
            "  waiting for memory (PSI memory): some %s %%, full %s %% on"
            " average (reclaim, swap)"
            % (fmt(m["psi_some_avg"]), fmt(m["psi_full_avg"]))
        )
    if arc:
        part = None
        if m["total_kib"]:
            part = 100.0 * arc["c_max_bytes"] / (m["total_kib"] * 1024)
        out.append(
            "  ZFS ARC: %s used, maximum %s (%s %% of the RAM) - hit ratio"
            " %s %% (95 %% of the samples above %s %%)"
            % (
                go(arc["size_bytes"]),
                go(arc["c_max_bytes"]),
                fmt(part, "{:.0f}"),
                fmt(arc["hit_avg"]),
                fmt(arc["hit_p5"], "{:.0f}"),
            )
        )
        if arc["throttle"]:
            out.append(
                "  %s ARC memory throttle: %d time(s), the ARC had to give"
                " memory back under pressure"
                % (rendu.etiquette("watch"), arc["throttle"])
            )
    out.append("")
    return out


def _mo(kio):
    return None if kio is None else kio / 1024.0


def _texte_disques(disques, io_psi, faits, rendu):
    gabarit = "  %-10s %-7s %8s %5s %5s  %7s %7s  %6s %6s  %7s %7s  %-10s %s"
    out = [
        "DISKS - % of the time busy, operations and throughput per second,"
        " wait per operation (ms)",
        gabarit
        % (
            "disk",
            "type",
            "util avg",
            "p95",
            "max",
            "read/s",
            "write/s",
            "MB/s r",
            "MB/s w",
            "wait r",
            "wait w",
            "level",
            "model",
        ),
    ]
    for dev, d in sorted(disques.items()):
        info = faits["disks"].get(dev) or {}
        modele = info.get("model", "")
        if d.get("zvol"):
            modele = d["zvol"]
            if d.get("guest"):
                modele += ", guest %s" % d["guest"]
                if d.get("guest_name"):
                    modele += " (%s)" % d["guest_name"]
        out.append(
            gabarit
            % (
                dev,
                d["kind"],
                fmt(d["util_avg"], "{:.0f}%"),
                fmt(d["util_p95"], "{:.0f}%"),
                fmt(d["util_max"], "{:.0f}%"),
                fmt(d["r_s_avg"]),
                fmt(d["w_s_avg"]),
                fmt(_mo(d["rkb_s_avg"])),
                fmt(_mo(d["wkb_s_avg"])),
                fmt(d["r_await_p95"]),
                fmt(d["w_await_p95"]),
                rendu.etiquette(d["level"]),
                modele,
            )
        )
        if info.get("smart") == "FAILED":
            out.append(
                "  %s %s: SMART health FAILED" % (rendu.etiquette("limiting"), dev)
            )
        signes = {
            int(i): b for i, b in (info.get("smart_attributes") or {}).items() if b
        }
        if signes:
            out.append(
                "  %s %s: SMART %s"
                % (
                    rendu.etiquette(
                        "limiting"
                        if set(signes) & set(ATTRIBUTS_SMART_GRAVES)
                        else "watch"
                    ),
                    dev,
                    ", ".join(
                        "%s %d" % (ATTRIBUTS_SMART[i], b)
                        for i, b in sorted(signes.items())
                    ),
                )
            )
    for tableau in faits.get("md_degraded") or []:
        out.append(
            "  %s software RAID %s degraded %s"
            % (rendu.etiquette("limiting"), tableau["name"], tableau["status"])
        )
    out.append(
        "  (wait = 95th percentile of the samples with activity; utilisation"
        " is judged on rotational disks only, flash serves requests in"
        " parallel)"
    )
    if io_psi["some_avg"] is not None:
        out.append(
            "  waiting for the disks (PSI io): some %s %% (95 %% under %s %%,"
            " peak %s %%), full %s %%"
            % (
                fmt(io_psi["some_avg"]),
                fmt(io_psi["some_p95"]),
                fmt(io_psi["some_max"], "{:.0f}"),
                fmt(io_psi["full_avg"]),
            )
        )
    groupes = io_psi.get("groups") or {}
    if groupes:
        out.append(
            "  disk wait by group (cgroup io.pressure): "
            + ", ".join(
                "%s %.1f %%" % (g, groupes[g]) for g in GROUPES_CGROUP if g in groupes
            )
            + " (lxc, qemu.slice: the guests; system.slice: services of the"
            " host, backups included; user.slice: sessions)"
        )
    if io_psi.get("host_tasks"):
        out.append(
            "  host tasks loading the disks, seen at the start or the end of"
            " the measurement: " + ", ".join(io_psi["host_tasks"])
        )
    out.append("")
    return out


LIBELLES_ATTENTE = (
    ("total_r", "total read"),
    ("total_w", "total write"),
    ("disk_r", "disk read"),
    ("disk_w", "disk write"),
    ("syncq_w", "sync queue write"),
    ("asyncq_w", "async queue write"),
)


def _texte_pool(nom, pool, rendu):
    taille = pool["size_bytes"] / 1e12 if pool["size_bytes"] else None
    out = [
        "  pool %s - %s TB, used %s %%, fragmentation %s %%, %s, ashift %s,"
        " vdevs %s"
        % (
            nom,
            fmt(taille, "{:.2f}"),
            fmt(pool["cap_pct"], "{}"),
            fmt(pool["frag_pct"], "{}"),
            pool["health"],
            pool["ashift"] or "?",
            ", ".join(pool["vdev_types"]) or "single disk(s)",
        ),
        "    data disks: %s (%s) - log: %s - cache: %s - special: %s"
        % (
            ", ".join(pool["data_disks"]) or "-",
            ", ".join(pool["media"]) or "?",
            ", ".join(pool["log_disks"]) or "-",
            ", ".join(pool["cache_disks"]) or "-",
            ", ".join(pool["special_disks"]) or "-",
        ),
    ]
    if pool["unresolved_vdevs"]:
        out.append(
            "    vdevs not mapped to a disk: " + ", ".join(pool["unresolved_vdevs"])
        )
    attentes = pool.get("latency_ms") or {}
    parties = [
        "%s %.1f ms" % (libelle, attentes[cle])
        for cle, libelle in LIBELLES_ATTENTE
        if attentes.get(cle) is not None
    ]
    if parties:
        ligne = "    average waits during the measurement (zpool iostat -y%s): " % (
            ", %d interval(s)" % attentes["intervals"]
            if attentes.get("intervals")
            else ""
        ) + ", ".join(parties)
        if attentes.get("read_p95") is not None:
            ligne += (
                "; reads: 95 %% of the intervals under %.1f ms, peak"
                % (attentes["read_p95"])
                + " %.1f ms" % attentes["read_max"]
            )
        out.append(ligne)
        if (
            attentes.get("read_p95") is not None
            and attentes["read_p95"] >= ATTENTE_HDD_LENTE_MS
        ):
            out.append(
                "    %s reads waited %.0f ms or more in 5 %% of the intervals"
                % (rendu.etiquette("watch"), attentes["read_p95"])
            )
    if pool["scrub"]:
        out.append("    %s %s" % (rendu.etiquette("watch"), pool["scrub"]))
    for e in pool.get("device_errors") or []:
        out.append(
            "    %s errors on %s (%s): read %s, write %s, checksum %s"
            % (
                rendu.etiquette("limiting"),
                e["device"],
                e["state"],
                e["read"],
                e["write"],
                e["cksum"],
            )
        )
    if pool.get("data_errors"):
        out.append(
            "    %s errors: %s" % (rendu.etiquette("limiting"), pool["data_errors"])
        )
    etat, age = pool.get("scrub_state"), pool.get("scrub_age_days")
    if etat == "done" and age is not None:
        out.append(
            "    %slast scrub %.0f days ago"
            % (
                rendu.etiquette("watch") + " " if age > SCRUB_AGE_MAX_J else "",
                age,
            )
        )
    elif etat == "never":
        out.append("    %s no completed scrub" % rendu.etiquette("watch"))
    return out


def _texte_espace(espace):
    """Les lignes d'espace d'un pool (espace_zfs), ou []."""
    if not espace:
        return []
    ligne = "    space - %s free, %s used, snapshots %s" % (
        taille(espace["available_bytes"]),
        taille(espace["used_bytes"]),
        taille(espace["snapshots_bytes"]),
    )
    ancien = espace.get("oldest_snapshot")
    if espace.get("snapshots"):
        ligne += " (%d snapshot(s)" % espace["snapshots"]
        if ancien:
            ligne += ", the oldest of %s: %s" % (
                datetime.date.fromtimestamp(ancien["created"]).isoformat(),
                ancien["name"],
            )
        ligne += ")"
    out = [ligne]
    for d in espace["largest_datasets"]:
        texte = "      %-38s %10s" % (d["dataset"], taille(d["used_bytes"]))
        if d["snapshots_bytes"] >= 2**20:
            texte += " + %s of snapshots" % taille(d["snapshots_bytes"])
        if d["refquota_bytes"]:
            texte += ", %s free of %s" % (
                taille(d["available_bytes"]),
                taille(d["refquota_bytes"]),
            )
        out.append(texte)
    return out


def _texte_zfs(z, rendu):
    if z is None:
        return []
    out = ["ZFS" + (" - " + z["summary"] if z.get("summary") else "")]
    espaces = z.get("space") or {}
    for nom, pool in sorted(z["pools"].items()):
        out.extend(_texte_pool(nom, pool, rendu))
        out.extend(_texte_espace(espaces.get(nom)))
    anciens = z.get("old_snapshots") or {}
    if anciens:
        out.append(
            "  guest snapshots older than %d days: %d, at least %s to free"
            " (see the suggestions)"
            % (
                INSTANTANE_VIEUX_J,
                sum(len(g["snapshots"]) for g in anciens.values()),
                taille(sum(g["reclaim_min_bytes"] for g in anciens.values())),
            )
        )
        autres = sum(len(g.get("other_snapshots") or []) for g in anciens.values())
        if autres:
            out.append(
                "  and %d made outside Proxmox, unknown to the guest"
                " configurations (no delete command)" % autres
            )
    postgresql = z.get("postgresql") or []
    for x in postgresql:
        out.append(
            "  PostgreSQL of container %s (%s): dataset %s, recordsize %s %s"
            % (
                x["vmid"],
                x["name"] or "?",
                x["dataset"],
                _recordsize(x["recordsize"]),
                rendu.etiquette("ok" if x["ok"] else "watch"),
            )
        )
    if not postgresql:
        out.append(
            "  (a PostgreSQL dataset suits recordsize=16K for its 8 KiB"
            " pages; it applies to new files only, so set it before a"
            " restore)"
        )
    out.append("")
    return out


def _texte_config_invites(config, rendu):
    """La section des configurations d'invités : les invités sains, puis
    les notes ; les réglages à faire sont dans les conseils."""
    if not config:
        return []
    out = [
        "GUEST CONFIGURATIONS - %d container(s) and VM(s) checked in"
        " /etc/pve; the settings to change are in the suggestions" % config["checked"]
    ]
    out.extend("  %s %s" % (rendu.etiquette("ok"), x) for x in config["ok"])
    out.extend("  note: " + x for x in config["notes"])
    out.append("")
    return out


def _date(epoch):
    return "-" if epoch is None else datetime.date.fromtimestamp(epoch).isoformat()


def _texte_sauvegardes(section, rendu):
    """La section des sauvegardes vzdump (sauvegardes)."""
    if not section:
        return []
    out = ["BACKUPS (vzdump)"]
    for s in section["storages"]:
        if s.get("skipped"):
            out.append(
                "  storage %s (%s) - not walked: %s"
                % (s["storage"], s["path"], s["skipped"])
            )
            continue
        ligne = "  storage %s (%s) - %d backup(s), %s" % (
            s["storage"],
            s["path"],
            s["backups"],
            taille(s["bytes"]),
        )
        if s["backups"]:
            ligne += ", the oldest of %s, the newest of %s" % (
                _date(s["oldest"]),
                _date(s["newest"]),
            )
        ligne += " - retention: %s" % (s["retention"] or "none (everything is kept)")
        if not s["complete"]:
            ligne += " (partial: more than %d entries)" % SAUVEGARDES_ENTREES_MAX
        out.append(ligne)
        for x in s["per_guest"][:8]:
            out.append(
                "    %5s %-22s %3d backup(s) %10s, the last of %s%s"
                % (
                    x["vmid"],
                    (x["name"] or "")[:22],
                    x["count"],
                    taille(x["bytes"]),
                    _date(x["last"]),
                    ", %d protected" % x["protected"] if x.get("protected") else "",
                )
            )
        if s["other_files"]:
            out.append(
                "    other big files: %d, %s; the largest: %s"
                % (
                    len(s["other_files"]),
                    taille(sum(x["bytes"] for x in s["other_files"])),
                    ", ".join(
                        "%s (%s)"
                        % (
                            os.path.relpath(x["path"], s["path"]),
                            taille(x["bytes"]),
                        )
                        for x in s["other_files"][:3]
                    ),
                )
            )
        cache = s["hidden"]
        if cache:
            out.append(
                "    %s %d backup(s) in sub-folder(s) that Proxmox does not see"
                " (%s): the retention never applies there"
                % (
                    rendu.etiquette("limiting"),
                    cache["count"],
                    ", ".join(cache["folders"]),
                )
            )
            out.extend("      " + p for p in cache["paths"])
        for x in s["beyond_retention"]:
            out.append(
                "    beyond the retention: %s (%s), %d backup(s), %s"
                % (x["vmid"], x["name"] or "?", x["count"], taille(x["bytes"]))
            )
            out.extend("      " + p for p in x["paths"])
        for x in s["leftovers"]:
            out.append(
                "    folder left by an interrupted backup: %s (%s)"
                % (x["path"], _date(x["mtime"]))
            )
    for j in section["jobs"]:
        out.append(
            "  job %s: schedule %s, storage %s, guests %s, mode %s,"
            " compression %s, retention %s%s"
            % (
                j["id"],
                j["schedule"] or "?",
                j["storage"] or "?",
                "all of them" if j["guests"] == "all" else j["guests"] or "?",
                j["mode"],
                j["compress"] or "none",
                j["retention"] or "none (everything is kept)",
                "" if j["enabled"] else " (disabled)",
            )
        )
    if section["recent"]:
        out.append(
            "  backups of the last %d days (compare these hours with the slow"
            " hours of the sites):" % TACHES_RECENTES_J
        )
        for x in section["recent"]:
            out.append(
                "    %s -> %s (%s) guest %s - %s"
                % (
                    datetime.datetime.fromtimestamp(x["start"]).strftime(
                        "%Y-%m-%d %H:%M"
                    ),
                    datetime.datetime.fromtimestamp(x["end"]).strftime("%H:%M"),
                    duree_humaine(max(0, x["end"] - x["start"])),
                    x["vmid"] or "all of them",
                    x["status"],
                )
            )
    out.append("")
    return out


def _texte_reseau(reseau, rendu):
    out = ["NETWORK"]
    if not reseau:
        out.append("  no traffic measured")
    for nom, n in sorted(reseau.items()):
        ligne = "  %-16s %-8s received %s MB/s (peak %s), sent %s MB/s (peak %s)" % (
            "guest interfaces" if nom == GROUPE_INVITES else nom,
            n["kind"],
            fmt(_mo(n["rx_kib_s_avg"]), "{:.2f}"),
            fmt(_mo(n["rx_kib_s_max"]), "{:.2f}"),
            fmt(_mo(n["tx_kib_s_avg"]), "{:.2f}"),
            fmt(_mo(n["tx_kib_s_max"]), "{:.2f}"),
        )
        if n["speed_mbps"]:
            ligne += ", link %d Mb/s, %s %% used at peaks" % (
                n["speed_mbps"],
                fmt(n["link_util_p95"], "{:.0f}"),
            )
        if n["errors"] or n["drops"]:
            ligne += ", errors %d, drops %d" % (n["errors"], n["drops"])
        if n["level"] != "ok":
            ligne += " " + rendu.etiquette(n["level"])
        out.append(ligne)
    out.append("")
    return out


def _texte_invites(invites, ignores, top):
    if ignores == "cgroup_v1":
        return [
            "GUESTS - skipped: this host uses cgroup v1, read here as v2 only",
            "",
        ]
    if not invites:
        return []
    avec_zfs = any(g.get("io_source") == "zfs" for g in invites)
    gabarit = "  %5s %-4s %-22s %8s %6s  %10s  %9s  %8s %7s  %9s %6s"
    out = [
        "GUESTS - the %d busiest on the disks (cgroup of each running"
        " container or VM%s)"
        % (
            min(top, len(invites)),
            ", ZFS counters of its datasets" if avec_zfs else "",
        ),
        gabarit
        % (
            "id",
            "type",
            "name",
            "CPU avg",
            "peak",
            "memory",
            "disk MB/s",
            "writes/s",
            "reads/s",
            "disk wait",
            "peak",
        ),
    ]
    for g in invites[:top]:
        debit = g["io_bytes_s_avg"]
        out.append(
            gabarit
            % (
                g["vmid"],
                g["kind"],
                (g["name"] or "")[:22],
                fmt(g["cpu_avg"], "{:.0f}%"),
                fmt(g["cpu_max"], "{:.0f}%"),
                go(g["mem_bytes"]),
                fmt(None if debit is None else debit / 1048576.0, "{:.2f}"),
                fmt(g.get("writes_s_avg")),
                fmt(g.get("reads_s_avg")),
                fmt(g["io_psi_some_avg"], "{:.1f}%"),
                fmt(g["io_psi_some_max"], "{:.0f}%"),
            )
        )
    out.append(
        "  (CPU: 100 % = one full core; disk wait: % of the time the"
        " guest's tasks waited for the disk, the latency felt inside it)"
    )
    if avec_zfs:
        out.append(
            "  (MB/s, writes/s, reads/s: logical operations on the guest's"
            " ZFS datasets, ARC hits included and before compression, what"
            " it asks of the pool; '-': not on ZFS, MB/s from its cgroup)"
        )
    out.append("")
    return out


TITRES_SSD = {
    "yes": ("1;31", "YES"),
    "not_whole_day": ("1;33", "NOT FOR THE WHOLE DAY"),
    "not_yet": ("1;33", "NOT YET"),
    "no": ("1;32", "NO"),
    "not_applicable": ("0", "NOT APPLICABLE"),
}


def _texte_verdict_ssd(r, rendu):
    out = ["VERDICT - what limits the performance"]
    if not r["verdicts"]:
        out.append("  no verdict without samples")
    for cle, libelle in (
        ("cpu", "Processors"),
        ("memory", "RAM"),
        ("disks", "Disks"),
        ("network", "Network"),
    ):
        v = r["verdicts"].get(cle)
        if v:
            out.append(
                "  %-11s %-11s %s" % (rendu.etiquette(v["level"]), libelle, v["reason"])
            )
    out.append("")
    s = r["ssd"]
    code, titre = TITRES_SSD[s["answer"]]
    out.append("ARE SSD DISKS JUSTIFIED?")
    out.append("  %s: %s." % (rendu.colorer(code, titre), s["reason"]))
    if s.get("steps"):
        out.append("  Cheaper steps first, in order: " + "; ".join(s["steps"]) + ".")
    if s.get("tasks"):
        out.append("  Proxmox tasks in those hours: " + ", ".join(s["tasks"]) + ".")
    out.extend(_texte_invite_en_attente(r))
    out.append("")
    return out


def _texte_invite_en_attente(r):
    """L'invité qui a le plus attendu le disque, à partir de
    ATTENTE_INVITE_MIN_PCT ; sinon, quand l'hôte attend (IO_PSI_ATTN)
    alors que des invités sont mesurés, la phrase qui place l'attente dans
    les tâches de l'hôte, nommées si elles ont été vues."""
    invites = r["guests"] or []
    attentes = [
        g for g in invites if (g["io_psi_some_avg"] or 0) >= ATTENTE_INVITE_MIN_PCT
    ]
    if attentes:
        g = max(attentes, key=lambda x: x["io_psi_some_avg"])
        return [
            "  Guest that waited most for the disk: %s %s (%.1f %% of its"
            " time)." % (g["vmid"], g["name"], g["io_psi_some_avg"])
        ]
    if invites and (r["io_psi"].get("some_avg") or 0) >= IO_PSI_ATTN:
        taches = r["io_psi"].get("host_tasks") or []
        return [
            "  No guest waited for the disk during this measurement: the"
            " wait is in the tasks of the host itself (backup, copy, scrub,"
            " ZFS)%s." % (" - seen running: " + ", ".join(taches) if taches else "")
        ]
    return []


def _texte_conseils(r):
    out = ["SUGGESTED SETTINGS (read-only audit: nothing below was run)"]
    if not r["suggestions"]:
        out.append("  none: nothing to change according to these measurements.")
    for i, c in enumerate(r["suggestions"], 1):
        out.append("  %d. [%s] %s" % (i, c["priority"].upper(), c["text"]))
        out.extend("       $ " + commande for commande in c["commands"])
    if r["duration_s"] < MESURE_COURTE_S:
        out.append("")
        out.append(
            "  Short measurement (%s): to see the daily peaks (backups, busy"
            " hours), run it for hours, e.g. --duration 24h."
            % duree_humaine(r["duration_s"])
        )
    return out


def rapport_texte(r, faits, rendu, top=8):
    """Les lignes du rapport texte, depuis le dictionnaire du JSON ; `top`
    borne le tableau des invités. Chaque commande suggérée a sa ligne."""
    return (
        _texte_entete(r, faits)
        + _texte_cpu(r["cpu"], faits)
        + _texte_memoire(r["memory"], (r["zfs"] or {}).get("arc"), faits, rendu)
        + _texte_disques(r["disks"], r["io_psi"], faits, rendu)
        + _texte_zfs(r["zfs"], rendu)
        + _texte_reseau(r["network"], rendu)
        + _texte_invites(r["guests"], r["guests_skipped"], top)
        + _texte_config_invites(r.get("guest_config"), rendu)
        + _texte_sauvegardes(r.get("backups"), rendu)
        + _texte_interieur(r.get("inside"))
        + _texte_latence(r.get("io_latency"))
        + _texte_fichiers_parents(r.get("parent_files"))
        + _texte_historique(r.get("history"))
        + _texte_verdict_ssd(r, rendu)
        + _texte_conseils(r)
        + _texte_collecte(r.get("collected"))
    )


# ----------------------------------------------------------------------- #
# État entre deux passages
# ----------------------------------------------------------------------- #
RE_CONTROLE_SAUF_TAB = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")


def _propre(texte):
    """`texte` sur une ligne, chaque caractère de contrôle sauf la
    tabulation remplacé par « ? » : une sortie venue d'un invité ou d'une
    commande ne pilote pas le terminal qui lit le rapport."""
    return RE_CONTROLE_SAUF_TAB.sub("?", texte or "")


def _dict(valeur):
    """`valeur` si c'est un dict, sinon {} : un état écrit à la main ou
    abîmé ne fait pas lever la comparaison."""
    return valeur if isinstance(valeur, dict) else {}


def _entier(valeur):
    """Vrai pour un entier JSON, booléen exclu."""
    return isinstance(valeur, int) and not isinstance(valeur, bool)


def _date_iso(epoch):
    """L'epoch en date ISO locale à la seconde, ou None."""
    if not isinstance(epoch, (int, float)) or isinstance(epoch, bool):
        return None
    try:
        return (
            datetime.datetime.fromtimestamp(epoch)
            .astimezone()
            .isoformat(timespec="seconds")
        )
    except (OverflowError, OSError, ValueError):
        return None


def chemin_etat(racine):
    """Le fichier d'état sous `racine`."""
    return chemin(racine, ETAT_DOSSIER + "/" + ETAT_FICHIER)


def lire_etat(racine):
    """Le document d'état du passage précédent, ou {} : absent, illisible,
    lien symbolique (O_NOFOLLOW), fichier non régulier, plus de
    ETAT_TAILLE_MAX octets, JSON invalide ou d'une autre ETAT_VERSION. Ne
    lève jamais : un état perdu prive seulement de comparaison."""
    try:
        fd = os.open(
            chemin_etat(racine),
            os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
        )
    except OSError:
        return {}
    morceaux, lus = [], 0
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return {}
        while lus <= ETAT_TAILLE_MAX:
            bloc = os.read(fd, 65536)
            if not bloc:
                break
            morceaux.append(bloc)
            lus += len(bloc)
    except OSError:
        return {}
    finally:
        os.close(fd)
    if lus > ETAT_TAILLE_MAX:
        return {}
    try:
        doc = json.loads(
            b"".join(morceaux).decode("utf-8"),
            parse_constant=_refuser_constante,
        )
    except ValueError:
        return {}
    if not isinstance(doc, dict) or doc.get("version") != ETAT_VERSION:
        return {}
    return doc


def _dossier_etat_sur(dossier):
    """ "" quand `dossier` est un vrai dossier (pas un lien) de ce compte,
    fermé aux autres (remis en 0700 au besoin), sinon la raison du
    refus."""
    try:
        info = os.lstat(dossier)
    except OSError as err:
        return err.strerror or str(err)
    if not stat.S_ISDIR(info.st_mode):
        return "%s is not a directory" % dossier
    if info.st_uid != os.geteuid():
        return "%s belongs to another account" % dossier
    if info.st_mode & 0o077:
        try:
            os.chmod(dossier, 0o700)
        except OSError as err:
            return err.strerror or str(err)
    return ""


def ecrire_etat(racine, doc):
    """Écrit `doc` dans le fichier d'état ; rend "" ou la raison de
    l'échec, sans lever.

    Le dossier est créé en 0700 ; un dossier qui est un lien symbolique ou
    qui appartient à un autre compte est refusé. Le texte part dans un
    fichier temporaire 0600 du même dossier (O_EXCL, O_NOFOLLOW),
    synchronisé, puis renommé par-dessus l'ancien : un passage interrompu
    laisse l'état précédent entier."""
    dossier = chemin(racine, ETAT_DOSSIER)
    try:
        os.makedirs(dossier, mode=0o700, exist_ok=True)
    except OSError as err:
        return err.strerror or str(err)
    refus = _dossier_etat_sur(dossier)
    if refus:
        return refus
    temporaire = os.path.join(dossier, ".%s.%d" % (ETAT_FICHIER, os.getpid()))
    donnees = (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8")
    try:
        os.unlink(temporaire)
    except FileNotFoundError:
        pass
    except OSError as err:
        return err.strerror or str(err)
    try:
        fd = os.open(
            temporaire,
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | os.O_NOFOLLOW
            | getattr(os, "O_CLOEXEC", 0),
            0o600,
        )
    except OSError as err:
        return err.strerror or str(err)
    try:
        try:
            vue = memoryview(donnees)
            while vue:
                vue = vue[os.write(fd, vue) :]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temporaire, os.path.join(dossier, ETAT_FICHIER))
    except OSError as err:
        try:
            os.unlink(temporaire)
        except OSError:
            pass
        return err.strerror or str(err)
    return ""


def retirer_etat(racine):
    """(retiré, raison) : retire le fichier d'état, sans suivre un lien
    qui serait à sa place, puis son dossier s'il est vide ; (False, "")
    quand il n'y avait rien."""
    try:
        os.unlink(chemin_etat(racine))
    except FileNotFoundError:
        return False, ""
    except OSError as err:
        return False, err.strerror or str(err)
    try:
        os.rmdir(chemin(racine, ETAT_DOSSIER))
    except OSError:
        pass
    return True, ""


def _compteur_zpool(texte):
    """Un compteur de « zpool status » en entier (12 ; 1.5K → 1500), 0
    pour un texte illisible."""
    m = re.match(r"^(\d+(?:\.\d+)?)([KMGTPE]?)$", texte or "")
    if not m:
        return 0
    facteur = 1000 ** ("KMGTPE".index(m.group(2)) + 1) if m.group(2) else 1
    return int(float(m.group(1)) * facteur)


def etat_courant(faits, zfs, maintenant, details=None):
    """Le document d'état de ce passage : par disque interrogé, son modèle
    et ses compteurs de panne (ATTRIBUTS_SMART de `smart_attributes`, plus
    ATTRIBUTS_SANTE et les erreurs de média NVMe de `details`) ; par pool,
    la somme de ses compteurs READ, WRITE et CKSUM. Un disque sans
    compteur lu n'y figure pas."""
    disques = {}
    for nom, info in sorted((faits.get("disks") or {}).items()):
        compteurs = {
            str(k): v
            for k, v in (info.get("smart_attributes") or {}).items()
            if _entier(v)
        }
        d = _dict((details or {}).get(nom))
        compteurs.update(_dict(d.get("counters")))
        media = _dict(d.get("nvme")).get("media")
        if _entier(media):
            compteurs["nvme_media"] = media
        if compteurs:
            disques[nom] = {
                "model": info.get("model", ""),
                "counters": compteurs,
            }
    pools = {}
    for nom, p in sorted(((zfs or {}).get("pools") or {}).items()):
        totaux = {"read": 0, "write": 0, "cksum": 0}
        for erreur in p.get("device_errors") or []:
            for cle in totaux:
                totaux[cle] += _compteur_zpool(erreur.get(cle))
        pools[nom] = totaux
    return {
        "version": ETAT_VERSION,
        "tool": OUTIL,
        "saved": int(maintenant),
        "disks": disques,
        "pools": pools,
    }


def fusionner_etats(avant, courant):
    """`courant`, complété des disques et des pools du passage précédent
    que celui-ci n'a pas lus (disque en veille, compte non root) : leur
    référence n'est pas perdue."""
    res = dict(courant)
    for cle in ("disks", "pools"):
        fusion = dict(_dict(_dict(avant).get(cle)))
        fusion.update(courant.get(cle) or {})
        res[cle] = fusion
    return res


def comparer_etats(avant, apres):
    """[{"kind": "smart" | "pool", "name", "counter", "before", "after"}]
    des compteurs qui ont augmenté depuis `avant`. Un disque dont le modèle
    a changé (nom donné à un autre disque) n'est pas comparé, ni un
    compteur absent de l'un des deux passages ; une baisse (zpool clear,
    disque remplacé) ne dit rien."""
    res = []
    anciens = _dict(_dict(avant).get("disks"))
    for nom, d in sorted((apres.get("disks") or {}).items()):
        a = _dict(anciens.get(nom))
        if not a or a.get("model") != d.get("model"):
            continue
        precedents = _dict(a.get("counters"))
        for cle, valeur in sorted(d["counters"].items()):
            ancien = precedents.get(cle)
            if _entier(ancien) and _entier(valeur) and valeur > ancien:
                res.append(
                    {
                        "kind": "smart",
                        "name": nom,
                        "counter": cle,
                        "before": ancien,
                        "after": valeur,
                    }
                )
    anciens = _dict(_dict(avant).get("pools"))
    for nom, p in sorted((apres.get("pools") or {}).items()):
        a = _dict(anciens.get(nom))
        for cle in ("read", "write", "cksum"):
            ancien = a.get(cle)
            if _entier(ancien) and p.get(cle, 0) > ancien:
                res.append(
                    {
                        "kind": "pool",
                        "name": nom,
                        "counter": cle,
                        "before": ancien,
                        "after": p[cle],
                    }
                )
    return res


def libelle_compteur(changement):
    """Le nom lisible d'un compteur de comparer_etats."""
    cle = changement["counter"]
    if changement["kind"] == "pool":
        return {"read": "read errors", "write": "write errors"}.get(
            cle, "checksum errors"
        )
    if cle == "nvme_media":
        return "NVMe media errors"
    if cle.isdigit() and int(cle) in ATTRIBUTS_SANTE:
        return "%s (attribute %s)" % (ATTRIBUTS_SANTE[int(cle)], cle)
    return cle


def conseils_hausses(changements, conseils):
    """Un conseil high par disque ou pool dont un compteur de panne a
    augmenté depuis le passage précédent : une hausse est une panne qui
    progresse, quel que soit le seuil."""
    groupes = {}
    for c in changements:
        groupes.setdefault((c["kind"], c["name"]), []).append(c)
    for (genre, nom), liste in sorted(groupes.items()):
        detail = ", ".join(
            "%s %d -> %d" % (libelle_compteur(c), c["before"], c["after"])
            for c in liste
        )
        if genre == "smart":
            conseils.ajouter(
                "high",
                "smart_counter_grew",
                "%s: failure counters grew since the previous run (%s); the"
                " disk is failing now, plan its replacement." % (nom, detail),
                ["smartctl -a /dev/%s" % nom],
                [["smartctl", "-n", "standby", "-a", "/dev/" + nom]],
            )
        else:
            conseils.ajouter(
                "high",
                "pool_errors_grew",
                "Pool %s: error counters grew since the previous run (%s);"
                " a disk, its cable or its controller is failing." % (nom, detail),
                ["zpool status -v %s" % shlex.quote(nom)],
                [["zpool", "status", "-v", nom]],
            )


def suivre_etat(racine, systeme, avant, courant, notes):
    """Écrit l'état fusionné (fusionner_etats) quand le compte est root,
    et rend {"path", "saved"} ; une note dit pourquoi il n'est pas écrit."""
    chemin_fichier = chemin_etat(racine)
    if systeme.euid() != 0:
        notes.append(
            "state file not written (not root): the next run cannot compare"
            " the failure counters with this one"
        )
        return {"path": chemin_fichier, "saved": False}
    erreur = ecrire_etat(racine, fusionner_etats(avant, courant))
    if erreur:
        notes.append("state file %s not written: %s" % (chemin_fichier, erreur))
    return {"path": chemin_fichier, "saved": not erreur}


# ----------------------------------------------------------------------- #
# Santé sans mesure (--health)
# ----------------------------------------------------------------------- #
class Sante:
    """Les constats de --health : niveau (NIVEAUX_SANTE), identifiant,
    texte et commandes AFFICHÉES."""

    def __init__(self):
        self.constats = []

    def ajouter(self, niveau, ident, texte, commandes=()):
        self.constats.append(
            {
                "level": niveau,
                "id": ident,
                "text": texte,
                "commands": list(commandes),
            }
        )

    def depuis_conseils(self, conseils, suffixe=""):
        """Reprend les conseils de l'audit : high devient problem, les
        autres watch ; `suffixe` distingue l'identifiant (« :rpool »)."""
        for c in conseils.tries():
            self.ajouter(
                "problem" if c["priority"] == "high" else "watch",
                c["id"] + suffixe,
                c["text"],
                c["commands"],
            )

    def statut(self):
        """Le pire niveau : ok, watch ou problem (info compte pour ok)."""
        pire = "ok"
        for c in self.constats:
            if NIVEAUX_SANTE.index(c["level"]) > NIVEAUX_SANTE.index(pire):
                pire = c["level"]
        return "ok" if pire == "info" else pire

    def tries(self):
        """Les constats, le plus grave d'abord, dans l'ordre d'ajout à
        égalité."""
        return sorted(self.constats, key=lambda c: -NIVEAUX_SANTE.index(c["level"]))


def sante_disques(sante, faits, details, avant):
    """Un constat par disque interrogé par smartctl : FAILED ; compteurs de
    panne (5 et 187 dès qu'ils quittent 0, 197 et 198 graves, 188 et 199
    seulement quand ils augmentent) ; signes NVMe (avertissement critique,
    erreurs de média, usure, réserve) ; température ; sinon l'âge. La
    hausse se lit contre `avant` (lire_etat) pour le même modèle."""
    anciens = _dict(_dict(avant).get("disks"))
    for nom, info in sorted(faits["disks"].items()):
        if nom not in details:
            continue
        d = details[nom]
        lecture = ["smartctl -a /dev/%s" % nom]
        if info.get("smart") == "STANDBY":
            sante.ajouter(
                "info",
                "smart_standby:" + nom,
                "%s: in standby, left asleep (SMART not read)." % nom,
            )
            continue
        if info.get("smart") == "FAILED":
            sante.ajouter(
                "problem",
                "smart_failed:" + nom,
                "%s: SMART health FAILED; the disk announces its own failure,"
                " replace it now." % nom,
                lecture,
            )
            continue
        if not info.get("smart") and not d["counters"] and not d["nvme"]:
            sante.ajouter(
                "info",
                "smart_unread:" + nom,
                "%s: smartctl gave no health verdict." % nom,
                lecture,
            )
            continue
        ancien = _dict(anciens.get(nom))
        precedents = {}
        if ancien.get("model") == info.get("model", ""):
            precedents = _dict(ancien.get("counters"))
        signes, grave = [], False
        for ident, libelle in sorted(ATTRIBUTS_SANTE.items()):
            brute = d["counters"].get(str(ident))
            if not brute:
                continue
            avant_v = precedents.get(str(ident))
            hausse = _entier(avant_v) and brute > avant_v
            if ident in ATTRIBUTS_HAUSSE_SEULE and not hausse:
                continue
            signes.append(
                "%s %d%s (attribute %d)"
                % (
                    libelle,
                    brute,
                    " (was %d)" % avant_v if hausse else "",
                    ident,
                )
            )
            if ident in ATTRIBUTS_SMART_GRAVES or (hausse and ident in (5, 187)):
                grave = True
        nvme = d.get("nvme") or {}
        if nvme.get("critical"):
            signes.append("NVMe critical warning 0x%02x" % nvme["critical"])
            grave = True
        if nvme.get("media"):
            signes.append("NVMe media errors %d" % nvme["media"])
            grave = True
        if (nvme.get("used") or 0) >= NVME_USURE_PCT:
            signes.append("NVMe wear %d %% of its rated life" % nvme["used"])
        if nvme.get("spare") is not None and nvme["spare"] <= NVME_RESERVE_PCT:
            signes.append("NVMe spare blocks %d %% left" % nvme["spare"])
        if signes:
            sante.ajouter(
                "problem" if grave else "watch",
                "smart_signs:" + nom,
                "%s: %s; %s."
                % (
                    nom,
                    "; ".join(signes),
                    "plan its replacement now"
                    if grave
                    else "a count that grows means a replacement",
                ),
                lecture + ["smartctl -t long /dev/%s" % nom],
            )
        elif d.get("temp") is not None and d["temp"] >= DISQUE_CHAUD_C:
            sante.ajouter(
                "watch",
                "smart_temperature:" + nom,
                "%s: %d C, too hot for a disk (cooling, dust)." % (nom, d["temp"]),
                lecture,
            )
        else:
            texte = "%s: SMART passed, no failure counter" % nom
            if d.get("hours"):
                texte += ", %d h powered on (%.1f years)" % (
                    d["hours"],
                    d["hours"] / 8766.0,
                )
                if info.get("kind") == "HDD" and d["hours"] >= DISQUE_VIEUX_H:
                    texte += "; past the age when HDD start to fail, keep a spare"
            sante.ajouter("ok", "smart:" + nom, texte + ".")


def sante_pools(sante, zfs):
    """Par pool : état, compteurs d'erreurs, fichiers endommagés, âge du
    scrub (conseils_sante_pool) et remplissage ; une ligne ok sans
    constat."""
    for nom, p in sorted(((zfs or {}).get("pools") or {}).items()):
        conseils = Conseils()
        if p.get("health") and p["health"] != "ONLINE":
            conseils.ajouter(
                "high",
                "pool_health",
                "Pool %s is %s: a device is missing or faulted, its"
                " redundancy is reduced." % (nom, p["health"]),
                ["zpool status -v %s" % shlex.quote(nom)],
            )
        conseils_sante_pool(nom, p, conseils)
        cap = p.get("cap_pct")
        if cap is not None and cap >= POOL_PLEIN_ATTN:
            conseils.ajouter(
                "high" if cap >= POOL_PLEIN_HAUT else "medium",
                "pool_capacity",
                "Pool %s is %d %% full: ZFS slows down strongly beyond %d %%,"
                " and a full pool stops every guest." % (nom, cap, POOL_PLEIN_ATTN),
                ["zfs list -o space -r %s" % shlex.quote(nom)],
            )
        if conseils.liste:
            sante.depuis_conseils(conseils, ":" + nom)
        else:
            sante.ajouter(
                "ok",
                "pool:" + nom,
                "Pool %s: %s, no error%s."
                % (
                    nom,
                    p.get("health") or "?",
                    ", %d %% used" % cap if cap is not None else "",
                ),
            )


def sante_noyau(sante, systeme):
    """Les messages du noyau des dernières 24 h qui disent un disque en
    difficulté ou une tâche bloquée (RE_NOYAU_DISQUE) ; problem pour une
    erreur d'E/S ou de média."""
    code, sortie = systeme.lancer(
        [
            "journalctl",
            "-k",
            "--since",
            "-24h",
            "-p",
            "warning",
            "-o",
            "short-iso",
            "--no-pager",
        ],
        DELAI_JOURNAL_S,
    )
    if code is None:
        return
    lignes = [x for x in sortie.splitlines() if RE_NOYAU_DISQUE.search(x)]
    if not lignes:
        return
    sante.ajouter(
        "problem" if any(RE_NOYAU_GRAVE.search(x) for x in lignes) else "watch",
        "kernel_disk",
        "Kernel: %d disk or blocked-task message(s) in 24 hours; the last"
        " one: %s" % (len(lignes), _propre(lignes[-1])[:160]),
        ["journalctl -k --since -24h -p warning --no-pager | tail -40"],
    )


def sante_racine(sante, racine, systeme):
    """La racine de l'hôte presque pleine : un / plein arrête Proxmox."""
    espace = getattr(systeme, "espace", None)
    mesure = espace(chemin(racine, "/")) if espace else None
    if not mesure or not mesure[1]:
        return
    libre, total = mesure
    if libre >= total * RACINE_PART_LIBRE:
        return
    sante.ajouter(
        "problem" if libre < total * RACINE_PART_LIBRE_GRAVE else "watch",
        "root_full",
        "The root file system of the host has %s free of %s: a full root"
        " stops Proxmox and its services." % (taille(libre), taille(total)),
        ["df -h /", "du -xh --max-depth=2 / 2>/dev/null | sort -h | tail -20"],
    )


def sante_sauvegardes(sante, racine, taches, maintenant):
    """Sauvegardes vzdump : échecs des SANTE_ECHECS_J derniers jours, et
    aucune réussite depuis SANTE_SAUVEGARDE_J jours alors qu'un job est
    actif. Une fin « WARNINGS » a produit sa sauvegarde : elle compte comme
    réussie. Rien sans index de tâches lisible."""
    if taches is None:
        return
    vzdump = [t for t in taches if t[2] == "vzdump"]
    echecs = [
        t
        for t in vzdump
        if t[1] >= maintenant - SANTE_ECHECS_J * 86400
        and not t[4].startswith(("OK", "WARNINGS"))
    ]
    if echecs:
        dernier = echecs[-1]
        sante.ajouter(
            "watch",
            "backups_failed",
            "Backups: %d failed in %d days; the last one: guest %s on %s, %s."
            % (
                len(echecs),
                SANTE_ECHECS_J,
                dernier[3] or "all",
                _date(dernier[0]),
                _propre(dernier[4]),
            ),
            ["tail -n 20 /var/log/pve/tasks/index"],
        )
    reussies = [
        t
        for t in vzdump
        if t[4].startswith(("OK", "WARNINGS"))
        and maintenant - t[1] < SANTE_SAUVEGARDE_J * 86400
    ]
    if jobs_sauvegarde(racine) and not reussies:
        sante.ajouter(
            "watch",
            "backups_none_recent",
            "Backups: a backup job is active but no backup succeeded in the"
            " last %d days." % SANTE_SAUVEGARDE_J,
            [
                "tail -n 20 /var/log/pve/tasks/index",
                "systemctl status pvescheduler --no-pager | head -15",
            ],
        )


def sante_services(sante, systeme, faits, zfs):
    """Les services qui surveillent l'hôte entre deux passages
    (SERVICES_ALERTE) : inactifs, ils laissent une panne sans alerte.
    smartmontools ne compte qu'avec un disque physique, zfs-zed qu'avec un
    pool."""
    disques = any(
        i["physical"] and i["kind"] != "virtual" for i in faits["disks"].values()
    )
    for unite, raison in SERVICES_ALERTE:
        if (unite == "zfs-zed" and not zfs) or (
            unite == "smartmontools" and not disques
        ):
            continue
        code, sortie = systeme.lancer(["systemctl", "is-active", unite], DELAI_SMART_S)
        lignes = (sortie or "").strip().splitlines()
        etat = lignes[-1].strip() if lignes else ""
        if code is not None and etat in ("inactive", "failed", "dead"):
            sante.ajouter(
                "watch",
                "service_inactive:" + unite,
                "Service %s is %s: %s." % (unite, etat, raison),
                ["systemctl enable --now %s" % unite],
            )


def verifier_sante(args, racine, systeme, contexte, notes):
    """(Sante, historique, intérieur) de --health ; `contexte` porte (faits,
    zfs, noms, details SMART). L'état est lu puis réécrit comme par
    l'audit ; --inside ajoute les constats de l'intérieur des invités."""
    faits, zfs, noms, details = contexte
    sante = Sante()
    maintenant = systeme.maintenant()
    avant = None if args.no_state else lire_etat(racine)
    if faits["root"] and not systeme.which("smartctl"):
        if any(
            i["physical"] and i["kind"] != "virtual" for i in faits["disks"].values()
        ):
            sante.ajouter(
                "watch",
                "smart_missing",
                "smartctl not found: the health of the disks is not checked.",
                ["apt install smartmontools"],
            )
    sante_disques(sante, faits, details, avant)
    for tableau in faits.get("md_degraded") or []:
        sante.ajouter(
            "problem",
            "md_degraded:" + tableau["name"],
            "Software RAID %s is degraded %s: a member left the array."
            % (tableau["name"], tableau["status"]),
            ["cat /proc/mdstat", "mdadm --detail /dev/%s" % tableau["name"]],
        )
    sante_pools(sante, zfs)
    sante_noyau(sante, systeme)
    sante_racine(sante, racine, systeme)
    if zfs and zfs.get("datasets"):
        conseils = Conseils()
        _conseils_disques_pleins(zfs["datasets"], noms, conseils)
        sante.depuis_conseils(conseils)
    if noms:
        sante_sauvegardes(sante, racine, taches_pve(racine), maintenant)
    sante_services(sante, systeme, faits, zfs)
    historique = None
    if avant is not None:
        courant = etat_courant(faits, zfs, maintenant, details)
        changements = comparer_etats(avant, courant)
        for c in changements:
            if c["kind"] == "pool":
                sante.ajouter(
                    "problem",
                    "pool_errors_grew:" + c["name"],
                    "Pool %s: %s grew since the previous run (%d -> %d)."
                    % (
                        c["name"],
                        libelle_compteur(c),
                        c["before"],
                        c["after"],
                    ),
                    ["zpool status -v %s" % shlex.quote(c["name"])],
                )
        historique = {
            "previous": _date_iso(avant.get("saved")),
            "changes": changements,
        }
        historique.update(suivre_etat(racine, systeme, avant, courant, notes))
    interieur = None
    if args.inside:
        interieur = examiner_interieurs(racine, systeme, noms, notes)
        for c in interieur["findings"]:
            sante.ajouter(c["level"], c["id"], c["text"], c["commands"])
    return sante, historique, interieur


def rapport_sante(r):
    """Les lignes du rapport texte de --health."""
    out = [
        "HOST HEALTH - %s - %s (no measurement)" % (r["host"], r["checked"]),
        "",
    ]
    for c in r["findings"]:
        out.append("  [%s] %s" % (c["level"].upper(), c["text"]))
        out.extend("       $ " + commande for commande in c["commands"])
    if not r["findings"]:
        out.append(
            "  no finding: no disk, pool or service could be checked (see the notes)."
        )
    historique = r.get("history")
    if historique:
        out.append("")
        out.append(
            "  Previous run: %s; state file %s%s."
            % (
                historique.get("previous") or "none",
                historique.get("path"),
                "" if historique.get("saved") else " (not written)",
            )
        )
    if r["notes"]:
        out.append("")
        out.append("Notes:")
        out.extend("  - " + n for n in r["notes"])
    out.append("")
    out.append("Status: %s (exit code %d)" % (r["status"], CODES_SANTE[r["status"]]))
    return out


# ----------------------------------------------------------------------- #
# État brut (--raw-state)
# ----------------------------------------------------------------------- #
def masquer(texte):
    """`texte` dont les valeurs d'allure secrète sont remplacées par
    MASQUE : la valeur qui suit un nom de mot de passe, de jeton ou de clé
    (RE_SECRET), et les identifiants d'une URL (RE_SECRET_URL)."""
    texte = RE_SECRET_URL.sub(r"\1" + MASQUE + "@", texte or "")
    return RE_SECRET.sub(lambda m: m.group(1) + m.group(2) + MASQUE, texte)


def bloc_brut(titre, texte, dernieres=False):
    """Une section Markdown de l'état brut : le titre, puis `texte` masqué
    et sans caractère de contrôle dans un bloc ```text, borné à
    BRUT_LIGNES_MAX lignes (les dernières avec `dernieres`)."""
    lignes = masquer(texte).splitlines()
    coupees = len(lignes) - BRUT_LIGNES_MAX
    if coupees > 0:
        if dernieres:
            lignes = ["... %d earlier line(s)" % coupees] + lignes[-BRUT_LIGNES_MAX:]
        else:
            lignes = lignes[:BRUT_LIGNES_MAX] + ["... %d more line(s)" % coupees]
    lignes = [_propre(x).replace("```", "'''") for x in lignes]
    return ["", "## " + titre, "", "```text"] + (lignes or ["(empty)"]) + ["```"]


def taches_recentes(racine, maintenant, jours=BRUT_TACHES_J):
    """Les lignes des index de tâches Proxmox commencées depuis `jours`
    jours (début de l'UPID, hexadécimal)."""
    lignes = []
    for trouve in sorted(glob.glob(chemin(racine, "/var/log/pve/tasks/index*"))):
        for ligne in (lire("", trouve) or "").splitlines():
            u = (ligne.split() or [""])[0].split(":")
            try:
                debut = int(u[4], 16) if len(u) >= 8 else None
            except ValueError:
                debut = None
            if debut is not None and debut >= maintenant - jours * 86400:
                lignes.append((debut, ligne))
    return [ligne for _d, ligne in sorted(lignes)]


def etat_brut(racine, systeme, faits, noms, maintenant):
    """Les lignes Markdown de --raw-state : chaque commande de
    COMMANDES_BRUTES (une commande absente ou trop lente le dit), smartctl
    de chaque disque physique en root, les FICHIERS_BRUTS, les paramètres
    du module ZFS, les tâches Proxmox de BRUT_TACHES_J jours, la
    configuration de chaque invité et le fichier d'état. Tout passe par
    masquer() ; rien n'est écrit."""
    out = [
        "# Raw state of %s" % _propre(systeme.nom_hote()),
        "",
        "Collected %s by host_perf_audit.py --raw-state: read-only commands"
        " and files, values that look like secrets masked (%s). It"
        " describes the host, its guests and their configuration: keep it"
        " private." % (_date_iso(maintenant) or "-", MASQUE),
    ]
    for titre, argv in COMMANDES_BRUTES:
        code, sortie = systeme.lancer(list(argv))
        if code is None and not sortie:
            sortie = "(not available: %s missing, refused or too slow)" % argv[0]
        out += bloc_brut(
            "%s - %s" % (titre, " ".join(argv)),
            sortie,
            dernieres=argv[0] == "journalctl",
        )
    if faits["root"] and systeme.which("smartctl"):
        for nom, info in sorted(faits["disks"].items()):
            if not info["physical"] or info["kind"] == "virtual":
                continue
            argv = ["smartctl", "-n", "standby", "-a", "/dev/" + nom]
            _code, sortie = systeme.lancer(argv, DELAI_SMART_S)
            out += bloc_brut(" ".join(argv), sortie)
    for absolu in FICHIERS_BRUTS:
        texte = lire(racine, absolu)
        if texte is not None:
            out += bloc_brut(absolu, texte)
    parametres = sorted(glob.glob(chemin(racine, "/sys/module/zfs/parameters/*")))
    if parametres:
        out += bloc_brut(
            "ZFS module parameters",
            "\n".join(
                "%s=%s" % (os.path.basename(p), (lire("", p) or "").strip())
                for p in parametres
            ),
        )
    taches = taches_recentes(racine, maintenant)
    if taches:
        out += bloc_brut(
            "Proxmox tasks, %d days" % BRUT_TACHES_J,
            "\n".join(taches),
            dernieres=True,
        )
    for vmid, (genre, nom, texte) in sorted(noms.items(), key=_cle_vmid):
        out += bloc_brut(_qui(vmid, genre, nom), texte)
    precedent = lire_etat(racine)
    if precedent:
        out += bloc_brut(
            "State file %s" % chemin_etat(racine),
            json.dumps(precedent, indent=1, sort_keys=True),
        )
    return out


# ----------------------------------------------------------------------- #
# À l'intérieur des invités (--inside)
# ----------------------------------------------------------------------- #
def lancer_interieur(systeme, vmid, genre):
    """La sortie de SCRIPT_INTERIEUR lancé dans l'invité, ou "" : `pct
    exec` pour un conteneur, l'agent QEMU (`qm guest exec`, réponse JSON
    dont `out-data` porte la sortie) pour une VM. Le script est une
    constante de ce fichier : rien de ce qu'un invité répond n'est
    exécuté."""
    if genre == "lxc":
        _code, sortie = systeme.lancer(
            ["pct", "exec", vmid, "--", "sh", "-c", SCRIPT_INTERIEUR],
            DELAI_INTERIEUR_LXC_S,
        )
        return sortie if "@@io1" in (sortie or "") else ""
    code, sortie = systeme.lancer(
        [
            "qm",
            "guest",
            "exec",
            vmid,
            "--timeout",
            str(DELAI_AGENT_S),
            "--",
            "sh",
            "-c",
            SCRIPT_INTERIEUR,
        ],
        DELAI_INTERIEUR_VM_S,
    )
    if code != 0:
        return ""
    try:
        doc = json.loads(sortie)
    except ValueError:
        return ""
    texte = doc.get("out-data", "") if isinstance(doc, dict) else ""
    return texte if isinstance(texte, str) and "@@io1" in texte else ""


def sections_interieur(texte):
    """{nom: [lignes non vides]} des sections « @@nom » d'une sortie de
    SCRIPT_INTERIEUR."""
    parts = {}
    for bloc in (texte or "").split("@@")[1:]:
        titre, _nl, corps = bloc.partition("\n")
        parts[titre.strip()] = [x for x in corps.splitlines() if x.strip()]
    return parts


def _ecritures(parts):
    """{commande: Kio/s} des processus qui écrivent au moins
    ECRITURE_KIB_S_MIN entre les relevés io1 et io2."""
    avant = {}
    for ligne in parts.get("io1", []):
        c = ligne.split(None, 2)
        if len(c) >= 2 and c[1].isdigit():
            avant[c[0]] = int(c[1])
    res = {}
    for ligne in parts.get("io2", []):
        c = ligne.split(None, 2)
        if len(c) < 2 or not c[1].isdigit() or c[0] not in avant:
            continue
        debit = (int(c[1]) - avant[c[0]]) / float(INTERIEUR_PAUSE_S) / 1024
        if debit >= ECRITURE_KIB_S_MIN:
            nom = _propre(c[2] if len(c) > 2 else c[0])
            res[nom] = res.get(nom, 0.0) + debit
    return res


def analyser_interieur(vmid, genre, nom, parts):
    """[{"level", "id", "text", "commands"}] de ce que l'hôte ne voit pas
    de l'extérieur : conteneur Docker qui redémarre en boucle ou vient
    d'échouer, services en échec (sans ECHECS_NORMAUX_LXC ni
    SERVICES_HORLOGE dans un conteneur), unité qui écrit
    JOURNAL_LIGNES_10MIN lignes de journal en 10 minutes, journal de
    JOURNAL_TAILLE_GIB Gio, système de fichiers plein, processus qui
    écrivent le plus. Chaque nom venu de l'invité passe par _propre, et
    par shlex.quote dans une commande."""
    qui = _qui(vmid, genre, nom)
    if genre == "lxc":
        prefixe = "pct exec %s --" % vmid
    else:
        prefixe = "qm guest exec %s --timeout %d --" % (vmid, DELAI_AGENT_S)
    res = []

    def ajouter(niveau, ident, texte, commandes=()):
        res.append(
            {
                "level": niveau,
                "id": "%s:%s" % (ident, vmid),
                "text": texte,
                "commands": list(commandes),
            }
        )

    for ligne in parts.get("docker", []):
        conteneur, _sep, etat = ligne.partition("|")
        conteneur, etat = _propre(conteneur), _propre(etat)
        cite = shlex.quote(conteneur)
        if etat.startswith("Restarting"):
            ajouter(
                "problem",
                "inside_docker_restarting",
                "%s: Docker container %s restarts in a loop (%s); it fails at"
                " each start, and each start reads and writes its data again."
                % (qui, conteneur, etat),
                ["%s docker logs --tail 30 %s" % (prefixe, cite)],
            )
        elif (
            etat.startswith("Exited")
            and not etat.startswith("Exited (0)")
            and re.search(r"(second|minute)s? ago", etat)
        ):
            ajouter(
                "watch",
                "inside_docker_exited",
                "%s: Docker container %s just stopped on an error (%s)."
                % (qui, conteneur, etat),
                ["%s docker logs --tail 30 %s" % (prefixe, cite)],
            )
    echecs = []
    for ligne in parts.get("failed", []):
        # La puce « ● » (ou « * ») de systemctl est parfois suivie d'une
        # espace : elle ne doit pas prendre la place du nom de l'unité.
        jetons = ligne.lstrip(" \t●*").split()
        if jetons:
            echecs.append(_propre(jetons[0]))
    normaux = [u for u in echecs if genre == "lxc" and u in ECHECS_NORMAUX_LXC]
    horloge = [u for u in echecs if genre == "lxc" and u in SERVICES_HORLOGE]
    reels = [u for u in echecs if u not in normaux and u not in horloge]
    if reels:
        ajouter(
            "watch",
            "inside_failed_services",
            "%s: failed services: %s%s."
            % (
                qui,
                ", ".join(reels[:6]),
                " (%d failure(s) normal in a container left out)" % len(normaux)
                if normaux
                else "",
            ),
            [
                "%s systemctl status %s --no-pager -n 15" % (prefixe, shlex.quote(u))
                for u in reels[:3]
            ],
        )
    if horloge:
        ajouter(
            "info",
            "inside_clock_services",
            "%s: %s failed, as expected in a container: the host keeps the"
            " time; disable it." % (qui, ", ".join(horloge)),
            [
                "%s systemctl disable --now %s"
                % (prefixe, " ".join(shlex.quote(u) for u in horloge))
            ],
        )
    for ligne in parts.get("journal", [])[:2]:
        c = ligne.split()
        if len(c) >= 2 and c[0].isdigit() and int(c[0]) >= JOURNAL_LIGNES_10MIN:
            unite = _propre(c[1])
            ajouter(
                "watch",
                "inside_journal_flood",
                "%s: %s wrote %s lines to the journal in 10 minutes (%.1f per"
                " second), usually the same error repeated; each line is a"
                " write on the disks of the host."
                % (qui, unite, c[0], int(c[0]) / 600.0),
                [
                    "%s journalctl --since -2min -t %s --no-pager -o cat"
                    " | tail -15" % (prefixe, shlex.quote(unite))
                ],
            )
    m = re.search(r"take up ([\d.]+)([KMGT])", " ".join(parts.get("jsize", [])))
    if m:
        gib = (
            float(m.group(1))
            * {
                "K": 1.0 / 2**20,
                "M": 1.0 / 1024,
                "G": 1.0,
                "T": 1024.0,
            }[m.group(2)]
        )
        if gib >= JOURNAL_TAILLE_GIB:
            ajouter(
                "watch",
                "inside_journal_size",
                "%s: the journal takes %.1f GiB; cap it with SystemMaxUse=500M"
                " in /etc/systemd/journald.conf." % (qui, gib),
                ["%s journalctl --vacuum-size=500M" % prefixe],
            )
    for ligne in parts.get("df", []):
        c = ligne.split()
        if len(c) < 6 or not c[4].rstrip("%").isdigit():
            continue
        plein = int(c[4].rstrip("%"))
        if plein < DF_PLEIN_PCT:
            continue
        point = _propre(" ".join(c[5:]))
        libre = int(c[3]) // 1024 if c[3].isdigit() else 0
        ajouter(
            "problem" if plein >= DF_PLEIN_GRAVE_PCT else "watch",
            "inside_disk_full",
            "%s: %s is %d %% full (%d MiB free)." % (qui, point, plein, libre),
            [
                "%s sh -c %s"
                % (
                    prefixe,
                    shlex.quote(
                        "du -xh --max-depth=2 %s 2>/dev/null | sort -h"
                        " | tail -15" % shlex.quote(point)
                    ),
                )
            ],
        )
    ecrivains = _ecritures(parts)
    if ecrivains:
        haut = sorted(ecrivains.items(), key=lambda x: -x[1])[:4]
        ajouter(
            "info",
            "inside_writers",
            "%s: processes that write the most: %s."
            % (qui, ", ".join("%s %.0f KiB/s" % (n, d) for n, d in haut)),
        )
    return res


def examiner_interieurs(racine, systeme, noms, notes):
    """{"guests": [{"vmid", "kind", "name", "answered", "postgresql"}],
    "findings": [...]} : SCRIPT_INTERIEUR dans chaque invité en marche
    (cgroups_invites), INTERIEUR_INVITES_MAX au plus, dans un budget de
    INTERIEUR_BUDGET_S secondes. Une VM sans agent activé n'est pas
    appelée ; `postgresql` dit qu'un conteneur fait tourner postgres et a
    psql."""
    res = {"guests": [], "findings": [], "postgresql": {}}
    en_marche = cgroups_invites(racine)
    if not en_marche:
        notes.append(
            "--inside: no running guest found (cgroup v2), nothing checked inside"
        )
        return res
    ordre = sorted(en_marche.items(), key=_cle_vmid)
    if len(ordre) > INTERIEUR_INVITES_MAX:
        notes.append(
            "--inside: only the first %d running guests are checked inside"
            % INTERIEUR_INVITES_MAX
        )
    debut = systeme.horloge()
    for vmid, (genre, _dossier) in ordre[:INTERIEUR_INVITES_MAX]:
        if systeme.horloge() - debut > INTERIEUR_BUDGET_S:
            notes.append(
                "--inside: stopped after %d s, the remaining guests are not"
                " checked inside" % INTERIEUR_BUDGET_S
            )
            break
        _g, nom, conf = noms.get(vmid, (genre, "", ""))
        qui = _qui(vmid, genre, nom)
        entree = {
            "vmid": vmid,
            "kind": genre,
            "name": nom,
            "answered": False,
            "postgresql": False,
        }
        res["guests"].append(entree)
        if genre == "vm" and not _agent_actif(conf):
            res["findings"].append(
                {
                    "level": "info",
                    "id": "inside_no_agent:%s" % vmid,
                    "text": "%s: the QEMU guest agent is not enabled; the"
                    " inside of this VM is not visible from the host." % qui,
                    "commands": [
                        "qm set %s --agent enabled=1   # on the host" % vmid,
                        "apt install qemu-guest-agent   # inside the VM",
                    ],
                }
            )
            continue
        sortie = lancer_interieur(systeme, vmid, genre)
        if not sortie:
            res["findings"].append(
                {
                    "level": "info",
                    "id": "inside_no_answer:%s" % vmid,
                    "text": "%s: no answer from inside%s."
                    % (
                        qui,
                        " (is qemu-guest-agent running in the VM?)"
                        if genre == "vm"
                        else "",
                    ),
                    "commands": [],
                }
            )
            continue
        entree["answered"] = True
        parts = sections_interieur(sortie)
        res["findings"].extend(analyser_interieur(vmid, genre, nom, parts))
        pg = parts.get("pg", [])
        entree["postgresql"] = genre == "lxc" and "running" in pg and "psql" in pg
    return res


def conseils_interieur(interieur, conseils):
    """Les constats de --inside en conseils : problem → high, watch →
    medium, info → low ; puis, par conteneur PostgreSQL, les réglages qui
    manquent à la lecture des E/S (affichés, jamais appliqués)."""
    priorites = {"problem": "high", "watch": "medium", "info": "low"}
    for c in interieur.get("findings") or []:
        conseils.ajouter(
            priorites.get(c["level"], "low"),
            c["id"].split(":", 1)[0],
            c["text"],
            c["commands"],
        )
    for vmid, pg in sorted((interieur.get("postgresql") or {}).items()):
        if pg.get("enable"):
            conseils.ajouter(
                "low",
                "inside_postgresql_io",
                "Container %s: PostgreSQL does not time its reads or keep"
                " statement statistics (track_io_timing,"
                " pg_stat_statements): the tables and queries that read the"
                " disk cannot be named. shared_preload_libraries needs a"
                " restart of PostgreSQL." % vmid,
                [
                    "pct exec %s -- su postgres -s /bin/sh -c %s"
                    % (vmid, shlex.quote("psql -c " + shlex.quote(sql)))
                    for sql in pg["enable"]
                ],
            )


def commande_pg(sql, base="postgres"):
    """La commande sh, lancée DANS le conteneur, qui envoie `sql` à psql
    sous le compte postgres : la requête passe en base64 sur l'entrée
    standard (aucune citation à risquer), PGOPTIONS impose une transaction
    en lecture seule, la sortie est sans alignement, champs séparés par
    \\x1f.

    `pct exec` garde le dossier courant de l'appelant (/root pour un audit
    lancé en root par ssh) : psql jusqu'à PostgreSQL 15 y revient et, sans
    droit d'y entrer sous postgres, écrit un avertissement avant les
    lignes. La commande part donc de /."""
    code64 = base64.b64encode(sql.encode("utf-8")).decode("ascii")
    psql = (
        "PGOPTIONS='-c default_transaction_read_only=on' psql -X -A -t -q"
        " -v ON_ERROR_STOP=1 -F \"$(printf '\\037')\" -d " + shlex.quote(base)
    )
    return "cd / && echo %s | base64 -d | su postgres -s /bin/sh -c %s" % (
        code64,
        shlex.quote(psql),
    )


def lancer_pg(systeme, vmid, sql, base="postgres"):
    """Les lignes (champs séparés) de `sql` dans le conteneur `vmid`, ou
    None si psql refuse ou ne répond pas."""
    code, sortie = systeme.lancer(
        ["pct", "exec", vmid, "--", "sh", "-c", commande_pg(sql, base)],
        DELAI_PG_S,
    )
    if code != 0:
        return None
    return [x.split("\x1f") for x in (sortie or "").splitlines() if x.strip()]


def sql_requetes(version):
    """La requête de pg_stat_statements : blocs lus depuis le disque et
    temps passé à les lire (renommé en PostgreSQL 17), le texte normalisé
    (constantes en $1) tronqué à PG_REQUETE_CAR caractères."""
    lecture = "shared_blk_read_time" if version >= 170000 else "blk_read_time"
    return (
        "SELECT d.datname, s.queryid, s.calls, s.shared_blks_read, s."
        + lecture
        + ", regexp_replace(left(s.query, %d), '\\s+', ' ', 'g')"
        " FROM pg_stat_statements s JOIN pg_database d ON d.oid = s.dbid"
        " WHERE s.shared_blks_read > 0" % PG_REQUETE_CAR
    )


def reglages_pg(systeme, vmid):
    """{"version", "track_io_timing", "preloaded", "extension", "enable"}
    du PostgreSQL du conteneur, ou None s'il ne répond pas. `enable` liste
    le SQL qui activerait ce qui manque, à afficher seulement. La ligne
    de résultat est la première à quatre champs : un avertissement de psql
    ou de su, mêlé à la sortie, n'en a qu'un.

    shared_preload_libraries est une liste citée (GUC_LIST_QUOTE) : chaque
    bibliothèque y est un littéral distinct, sinon « 'a,b' » devient UNE
    bibliothèque nommée « a,b » et PostgreSQL ne redémarre plus."""
    lignes = [x for x in lancer_pg(systeme, vmid, PG_SQL_REGLAGES) or [] if len(x) >= 4]
    if not lignes:
        return None
    version, tio, prechargees, extension = lignes[0][:4]
    try:
        version = int(version)
    except ValueError:
        return None
    res = {
        "version": version,
        "track_io_timing": tio.strip() == "on",
        "preloaded": "pg_stat_statements" in prechargees,
        "extension": extension.strip() not in ("", "0"),
        "enable": [],
    }
    if not res["track_io_timing"]:
        res["enable"] += [
            "ALTER SYSTEM SET track_io_timing = on",
            "SELECT pg_reload_conf()",
        ]
    if not res["preloaded"]:
        libs = [x.strip().strip('"') for x in prechargees.split(",")]
        res["enable"].append(
            "ALTER SYSTEM SET shared_preload_libraries = "
            + ", ".join(
                "'%s'" % x.replace("'", "''")
                for x in [x for x in libs if x] + ["pg_stat_statements"]
            )
        )
    if not res["extension"]:
        res["enable"].append("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
    return res


def instantane_pg(systeme, vmid, reglages):
    """{"tables": {(base, table): (lus, en cache)}, "statements":
    {(base, queryid): (appels, lus, ms de lecture, texte)}} : les
    compteurs de pg_statio_user_tables de chaque base (PG_BASES_MAX au
    plus, nom conforme à RE_NOM_BASE), puis pg_stat_statements quand
    l'extension est chargée et créée."""
    res = {"tables": {}, "statements": {}}
    bases = [
        r[0].strip()
        for r in lancer_pg(systeme, vmid, PG_SQL_BASES) or []
        if r and RE_NOM_BASE.match(r[0].strip())
    ][:PG_BASES_MAX]
    for base in bases:
        for r in lancer_pg(systeme, vmid, PG_SQL_TABLES, base) or []:
            if len(r) >= 4 and r[2].isdigit() and r[3].isdigit():
                res["tables"][(r[0], r[1])] = (int(r[2]), int(r[3]))
    if reglages["preloaded"] and reglages["extension"]:
        for r in lancer_pg(systeme, vmid, sql_requetes(reglages["version"])) or []:
            if len(r) < 6:
                continue
            try:
                res["statements"][(r[0], r[1])] = (
                    int(r[2]),
                    int(r[3]),
                    float(r[4] or 0),
                    r[5],
                )
            except ValueError:
                continue
    return res


def difference_pg(avant, apres):
    """(tables, requêtes) qui ont le plus lu le disque ENTRE les deux
    instantanés (blocs de 8 Kio), PG_HAUT de chaque au plus."""
    tables = []
    for (base, table), (lus, cache) in apres["tables"].items():
        l0, c0 = avant["tables"].get((base, table), (0, 0))
        if lus - l0 > 0:
            tables.append(
                {
                    "db": _propre(base),
                    "table": _propre(table),
                    "read_blocks": lus - l0,
                    "hit_blocks": max(0, cache - c0),
                }
            )
    tables.sort(key=lambda x: -x["read_blocks"])
    requetes = []
    for (base, _ident), (appels, lus, ms, texte) in apres["statements"].items():
        a0, l0, m0, _t = avant["statements"].get((base, _ident), (0, 0, 0.0, ""))
        if lus - l0 > 0:
            requetes.append(
                {
                    "db": _propre(base),
                    "calls": appels - a0,
                    "read_blocks": lus - l0,
                    "read_ms": ms - m0,
                    "query": _propre(texte),
                }
            )
    requetes.sort(key=lambda x: (-x["read_ms"], -x["read_blocks"]))
    return tables[:PG_HAUT], requetes[:PG_HAUT]


def pg_avant(systeme, interieur):
    """{vmid: (réglages, instantané)} des conteneurs PostgreSQL vus par
    --inside, lus avant la mesure ; un PostgreSQL muet est noté."""
    res = {}
    for g in interieur.get("guests") or []:
        if not g.get("postgresql"):
            continue
        reglages = reglages_pg(systeme, g["vmid"])
        if reglages is None:
            interieur["findings"].append(
                {
                    "level": "info",
                    "id": "inside_postgresql_silent:%s" % g["vmid"],
                    "text": "Container %s: PostgreSQL did not answer a"
                    " read-only query as postgres; its I/O counters are not"
                    " read." % g["vmid"],
                    "commands": [],
                }
            )
            continue
        res[g["vmid"]] = (
            reglages,
            instantane_pg(systeme, g["vmid"], reglages),
        )
    return res


def pg_apres(systeme, avant, interieur):
    """Relit chaque conteneur de `avant` et range dans
    interieur["postgresql"] ses tables et requêtes qui ont lu le disque
    pendant la mesure."""
    for vmid, (reglages, instantane) in sorted(avant.items()):
        tables, requetes = difference_pg(
            instantane, instantane_pg(systeme, vmid, reglages)
        )
        interieur["postgresql"][vmid] = {
            "version": reglages["version"],
            "track_io_timing": reglages["track_io_timing"],
            "statements_available": reglages["preloaded"] and reglages["extension"],
            "tables": tables,
            "statements": requetes,
            "enable": reglages["enable"],
        }


# ----------------------------------------------------------------------- #
# Latence des E/S (--io-latency)
# ----------------------------------------------------------------------- #
def ecrire_parametre(racine, absolu, valeur):
    """Écrit `valeur` dans le paramètre noyau `absolu` (/proc/sys/…, ou
    /sys/… pour --apply) ; True si l'écriture passe. Jamais d'O_CREAT : un paramètre absent n'est
    pas créé, et un lien n'est pas suivi."""
    try:
        fd = os.open(
            chemin(racine, absolu),
            os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
        )
    except OSError:
        return False
    try:
        os.write(fd, (valeur + "\n").encode("ascii"))
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


def invite_du_processus(racine, pid):
    """« lxc 105 », « vm 120 » ou « host » d'après /proc/PID/cgroup ;
    None quand le processus a disparu."""
    texte = lire(racine, "/proc/%s/cgroup" % pid)
    if texte is None:
        return None
    m = RE_CGROUP_LXC.search(texte)
    if m:
        return "lxc " + m.group(1)
    m = RE_CGROUP_VM.search(texte)
    if m:
        return "vm " + m.group(1)
    return "host"


def ticks_blkio(racine, maxi=ES_THREADS_MAX):
    """{pid: (comm, ticks)} : l'attente des E/S bloc de chaque thread
    (champ 42 de /proc/PID/task/TID/stat, delayacct_blkio_ticks), sommée
    par processus ; `maxi` threads lus au plus. Le nom vient du thread
    principal."""
    res = {}
    base = chemin(racine, "/proc/")
    motif = chemin(racine, "/proc/[0-9]*/task/[0-9]*/stat")
    for rang, trouve in enumerate(glob.iglob(motif)):
        if rang >= maxi:
            break
        texte = lire("", trouve)
        if not texte:
            continue
        gauche, droite = texte.find("("), texte.rfind(")")
        if gauche < 0 or droite < 0:
            continue
        champs = texte[droite + 2 :].split()
        if len(champs) < 40 or not champs[39].isdigit():
            continue
        pid = trouve[len(base) :].split("/", 1)[0]
        comm, total = res.get(pid, (None, 0))
        if comm is None or trouve.endswith("/task/%s/stat" % pid):
            comm = texte[gauche + 1 : droite]
        res[pid] = (comm, total + int(champs[39]))
    return res


def analyser_biolatency(texte):
    """{disque: [(bas ms, haut ms, nombre)]} de « biolatency -D -m », un
    histogramme par disque."""
    res, disque = {}, None
    for ligne in (texte or "").splitlines():
        m = RE_BIO_DISQUE.match(ligne)
        if m:
            disque = m.group(1)
            res.setdefault(disque, [])
            continue
        m = RE_BIO_LIGNE.match(ligne)
        if m and disque:
            res[disque].append((int(m.group(1)), int(m.group(2)), int(m.group(3))))
    return res


def resume_latence(lignes):
    """{"ops", "pct_16ms", "pct_128ms", "worst", "level"} d'un histogramme
    de biolatency (paliers en puissances de 2) : watch quand ES_LENTES_PCT
    % des opérations ou plus prennent ES_LENTE_BAS_MS ou plus."""
    total = sum(n for _b, _h, n in lignes)
    if not total:
        return {
            "ops": 0,
            "pct_16ms": 0.0,
            "pct_128ms": 0.0,
            "worst": "",
            "level": "ok",
        }
    lentes = sum(n for bas, _h, n in lignes if bas >= ES_LENTE_BAS_MS)
    pire = max(((b, h) for b, h, n in lignes if n), default=(0, 0))
    pct_lentes = lentes * 100.0 / total
    return {
        "ops": total,
        "pct_16ms": sum(n for b, _h, n in lignes if b >= 16) * 100.0 / total,
        "pct_128ms": pct_lentes,
        "worst": "%d-%d" % pire,
        "level": "watch" if pct_lentes >= ES_LENTES_PCT else "ok",
    }


def analyser_zfsslower(texte):
    """(nombre, [{"comm", "op", "file", "count", "total_ms", "max_ms"}]) :
    les opérations ZFS plus lentes que le seuil, regroupées par
    processus, opération et fichier, les plus coûteuses d'abord."""
    groupes, nombre = {}, 0
    for ligne in (texte or "").splitlines():
        m = RE_ZFSSLOWER.match(ligne.rstrip("\n"))
        if not m:
            continue
        nombre += 1
        cle = (
            _propre(m.group(1).strip()),
            OPERATIONS_ZFS.get(m.group(3), m.group(3)),
            _propre(m.group(7).strip()),
        )
        lat = float(m.group(6))
        g = groupes.setdefault(cle, [0, 0.0, 0.0])
        g[0] += 1
        g[1] += lat
        g[2] = max(g[2], lat)
    fichiers = [
        {
            "comm": c,
            "op": op,
            "file": f,
            "count": g[0],
            "total_ms": g[1],
            "max_ms": g[2],
        }
        for (c, op, f), g in groupes.items()
    ]
    fichiers.sort(key=lambda x: -x["total_ms"])
    return nombre, fichiers[:ES_HAUT]


def erreur_traceur(texte):
    """La raison d'un traceur qui n'a rien rendu : l'échec de compilation
    de bcc contre le noyau en marche est expliqué, sinon la première ligne
    d'erreur ; "" sans erreur reconnue."""
    texte = texte or ""
    if any(mot in texte for mot in MOTS_COMPILATION_BCC):
        return (
            "bcc cannot compile its probe for this kernel; libbpf-tools"
            " (biolatency-libbpf) reads the running kernel's types instead"
        )
    for ligne in texte.splitlines():
        if any(mot in ligne.lower() for mot in MOTS_ERREUR):
            return _propre(ligne.strip())[:160]
    return ""


class LatenceEs:
    """--io-latency : comptabilité des délais du noyau et traceurs eBPF le
    temps de la mesure.

    `demarrer` passe kernel.task_delayacct à 1 s'il valait 0 (root
    seulement) et relève l'attente de chaque processus, puis lance les
    traceurs trouvés (biolatency, zfsslower avec ZFS) ; `relever` relit
    l'attente À LA FIN de la mesure, avant toute remise ; `restaurer`
    remet le paramètre à sa valeur d'avant et peut être appelée plusieurs
    fois (finally, gestionnaire de signal) ; `recolter` lit les traceurs
    et rend la section du rapport ; `abandonner` tue ceux que `recolter`
    n'a pas lus (mesure sortie sur une exception) : zfsslower tourne
    jusqu'à ce qu'on l'arrête et survivrait à l'audit."""

    def __init__(self, racine, systeme, duree, notes):
        self.racine = racine
        self.systeme = systeme
        self.duree = max(1, int(duree))
        self.notes = notes
        self.delayacct = "unavailable"
        self.a_remettre = None
        self.avant = {}
        self.apres = {}
        self.traceurs = {}
        self.recoltes = set()

    def demarrer(self):
        if self.systeme.euid() != 0:
            self.delayacct = "not_root"
            self.notes.append(
                "--io-latency needs root: the per-process I/O wait and the"
                " eBPF tools are skipped"
            )
            return
        valeur = (lire(self.racine, DELAYACCT) or "").strip()
        if valeur == "1":
            self.delayacct = "on"
        elif valeur == "0":
            # La remise est armée AVANT l'écriture : un signal qui tombe
            # juste après la trouve. Remettre 0 sur 0 est sans effet.
            self.a_remettre = "0"
            if ecrire_parametre(self.racine, DELAYACCT, "1"):
                self.delayacct = "enabled"
            else:
                self.a_remettre = None
        if self.delayacct in ("on", "enabled"):
            self.avant = ticks_blkio(self.racine)
        else:
            self.notes.append(
                "kernel.task_delayacct is unavailable: the per-process I/O"
                " wait is not measured"
            )
        self._demarrer_traceurs()

    def _demarrer_traceurs(self):
        demarrer = getattr(self.systeme, "demarrer", None)
        absents = []
        for nom, outils, suite in (
            (
                "biolatency",
                OUTILS_BIOLATENCY,
                ["-D", "-m", str(self.duree), "1"],
            ),
            ("zfsslower", OUTILS_ZFSSLOWER, [str(ES_SEUIL_MS)]),
        ):
            if nom == "zfsslower" and not zfs_charge(self.racine):
                continue
            outil = next((o for o in outils if self.systeme.which(o)), None)
            if outil is None or demarrer is None:
                absents.append(nom)
                self.traceurs[nom] = None
                continue
            argv = [outil] + suite
            # zfsslower écrit une ligne par opération lente : sa sortie est
            # lue au fil de l'eau pour que le tube ne la bloque pas.
            proc = (
                demarrer(argv, continu=True) if nom == "zfsslower" else demarrer(argv)
            )
            self.traceurs[nom] = (proc, argv) if proc is not None else None
        if absents:
            self.notes.append(
                "eBPF tools not found (%s): skipped; they come with"
                " libbpf-tools or bpfcc-tools (apt install libbpf-tools)"
                % ", ".join(absents)
            )

    def relever(self):
        if self.delayacct in ("on", "enabled"):
            self.apres = ticks_blkio(self.racine)

    def abandonner(self):
        arreter = getattr(self.systeme, "arreter", None)
        for nom, entree in sorted(self.traceurs.items()):
            if entree is None or nom in self.recoltes or arreter is None:
                continue
            self.recoltes.add(nom)
            arreter(entree[0])

    def restaurer(self):
        if self.a_remettre is None:
            return
        valeur, self.a_remettre = self.a_remettre, None
        if not ecrire_parametre(self.racine, DELAYACCT, valeur):
            self.notes.append(
                "kernel.task_delayacct could not be set back to %s: run"
                " sysctl -w kernel.task_delayacct=%s" % (valeur, valeur)
            )

    def _attentes(self):
        """(processus, invités) : l'attente de chaque processus présent au
        début et à la fin de la mesure, en secondes, ES_HAUT au plus, puis
        sa somme par invité."""
        ticks = float(getattr(self.systeme, "ticks_par_s", lambda: 100)())
        processus = []
        for pid, (comm, fin) in self.apres.items():
            debut = self.avant.get(pid)
            if debut is None or fin <= debut[1]:
                continue
            processus.append(
                {
                    "pid": pid,
                    "comm": _propre(comm),
                    "guest": invite_du_processus(self.racine, pid) or "?",
                    "wait_s": (fin - debut[1]) / ticks,
                }
            )
        par_invite = {}
        for p in processus:
            par_invite[p["guest"]] = par_invite.get(p["guest"], 0.0) + p["wait_s"]
        processus.sort(key=lambda p: -p["wait_s"])
        invites = [
            {"guest": g, "wait_s": s}
            for g, s in sorted(par_invite.items(), key=lambda x: -x[1])
        ]
        return processus[:ES_HAUT], invites[:ES_HAUT]

    def recolter(self, interrompu):
        """La section `io_latency` du rapport. Un biolatency interrompu
        avec la mesure, et zfsslower qui tourne jusqu'à l'arrêt, reçoivent
        SIGINT (`terminer`) : ils écrivent leur bilan en sortant."""
        processus, invites = self._attentes()
        res = {
            "delayacct": self.delayacct,
            "processes": processus,
            "guests": invites,
            "biolatency": None,
            "zfsslower": None,
        }
        terminer = getattr(self.systeme, "terminer", None)
        for nom, entree in sorted(self.traceurs.items()):
            if entree is None:
                res[nom] = {"tool": None, "error": "not found"}
                continue
            proc, argv = entree
            self.recoltes.add(nom)
            if (nom == "biolatency" and not interrompu) or terminer is None:
                _code, sortie = self.systeme.recolter(proc, argv)
            else:
                _code, sortie = terminer(proc, argv)
            vidange = getattr(proc, "vidange", None)
            coupees = vidange.coupees if vidange is not None else 0
            if coupees:
                self.notes.append(
                    "%s printed more than %d lines: %d later line(s) are"
                    " not analysed, its counts are a lower bound"
                    % (nom, vidange.maxi, coupees)
                )
            if nom == "biolatency":
                disques = {
                    d: resume_latence(lignes)
                    for d, lignes in sorted(analyser_biolatency(sortie).items())
                }
                res[nom] = {
                    "tool": argv[0],
                    "disks": disques,
                    "error": "" if disques else erreur_traceur(sortie),
                }
            else:
                nombre, fichiers = analyser_zfsslower(sortie)
                res[nom] = {
                    "tool": argv[0],
                    "threshold_ms": ES_SEUIL_MS,
                    "count": nombre,
                    "files": fichiers,
                    "dropped_lines": coupees,
                    "error": "" if nombre else erreur_traceur(sortie),
                }
        return res


def armer_restauration(restaurer):
    """Installe pour SIGTERM et SIGHUP un gestionnaire qui appelle
    `restaurer()` tout de suite puis lève KeyboardInterrupt : la mesure
    s'arrête comme sur Ctrl-C et les `finally` remettent le reste. Rend la
    fonction qui remet les gestionnaires d'avant ; hors du fil principal,
    rien n'est installé."""
    precedents = {}

    def gestionnaire(_numero, _cadre):
        restaurer()
        raise KeyboardInterrupt

    for numero in (signal.SIGTERM, getattr(signal, "SIGHUP", None)):
        if numero is None:
            continue
        try:
            precedents[numero] = signal.signal(numero, gestionnaire)
        except (ValueError, OSError):
            pass

    def desarmer():
        for numero, ancien in precedents.items():
            try:
                signal.signal(numero, ancien)
            except (ValueError, OSError, TypeError):
                pass

    return desarmer


def conseils_latence(latence, conseils):
    """Un conseil medium par disque que biolatency met « à surveiller »."""
    bio = (latence or {}).get("biolatency") or {}
    for disque, r in sorted((bio.get("disks") or {}).items()):
        if r["level"] != "watch":
            continue
        conseils.ajouter(
            "medium",
            "io_latency_disk",
            "%s: %.1f %% of its operations took %d ms or more during the"
            " measurement (worst bucket %s ms); the disk or its queue makes"
            " every guest on it wait."
            % (_propre(disque), r["pct_128ms"], ES_LENTE_BAS_MS, r["worst"]),
            ["smartctl -a /dev/%s" % shlex.quote(disque)],
        )


# ----------------------------------------------------------------------- #
# Fichiers posés sur un dataset parent (--parent-files)
# ----------------------------------------------------------------------- #
def _parcourir_parent(dossier, exclus, vus, debut, horloge):
    """({premier composant: octets alloués}, entrées vues au total,
    partiel) des fichiers réguliers sous `dossier` : même système de
    fichiers, liens non suivis, dossiers de `exclus` (points de montage
    d'autres datasets) sautés. S'arrête, partiel, au-delà de
    FICHIERS_PARENT_ENTREES_MAX entrées ou FICHIERS_PARENT_DELAI_S
    secondes depuis `debut`, `vus` compris."""
    try:
        appareil = os.lstat(dossier).st_dev
    except OSError:
        return {}, vus, False
    tailles = {}
    pile = [(dossier, None)]
    while pile:
        courant, tete = pile.pop()
        try:
            entrees = os.scandir(courant)
        except OSError:
            continue
        with entrees:
            for e in entrees:
                vus += 1
                if (
                    vus > FICHIERS_PARENT_ENTREES_MAX
                    or horloge() - debut > FICHIERS_PARENT_DELAI_S
                ):
                    return tailles, vus, True
                try:
                    info = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if info.st_dev != appareil:
                    continue
                nom = tete or e.name
                if stat.S_ISDIR(info.st_mode):
                    if e.path not in exclus:
                        pile.append((e.path, nom))
                elif stat.S_ISREG(info.st_mode):
                    tailles[nom] = tailles.get(nom, 0) + info.st_blocks * 512
    return tailles, vus, False


def fichiers_parents(racine, zfs, horloge):
    """[{"dataset", "mountpoint", "bytes", "top": [[nom, octets]],
    "partial"}] des datasets parents (qui ont des enfants) hors invités
    dont la place propre (`usedbydataset`) atteint
    FICHIERS_PARENT_MIN_OCTETS : des fichiers y sont posés à même le
    dataset. Le parcours borné (_parcourir_parent, budget commun) dit où ;
    les plus gros d'abord."""
    datasets = (zfs or {}).get("datasets") or {}
    montages = {}
    for nom, props in datasets.items():
        point = (props.get("mountpoint") or ("", ""))[0]
        if point.startswith("/"):
            montages[nom] = point
    candidats = []
    for nom in sorted(datasets):
        if RE_DATASET_INVITE.search(nom) or nom not in montages:
            continue
        if (datasets[nom].get("type") or ("", ""))[0] != "filesystem":
            continue
        propre = _octets(datasets, nom, "usedbydataset")
        if not _octets(datasets, nom, "usedbychildren"):
            continue
        if propre >= FICHIERS_PARENT_MIN_OCTETS:
            candidats.append((propre, nom))
    res, vus, debut = [], 0, horloge()
    for propre, nom in sorted(candidats, reverse=True):
        exclus = {
            chemin(racine, point) for autre, point in montages.items() if autre != nom
        }
        tailles, vus, partiel = _parcourir_parent(
            chemin(racine, montages[nom]), exclus, vus, debut, horloge
        )
        haut = sorted(tailles.items(), key=lambda x: -x[1])
        res.append(
            {
                "dataset": nom,
                "mountpoint": montages[nom],
                "bytes": propre,
                "top": [[_propre(n), o] for n, o in haut[:FICHIERS_PARENT_HAUT]],
                "partial": partiel,
            }
        )
        if partiel:
            break
    return res


def conseils_fichiers_parents(lignes, conseils):
    """Un conseil low par dataset parent qui porte des fichiers hors des
    disques d'invités."""
    for ligne in lignes:
        haut = ", ".join("%s %s" % (n, taille(o)) for n, o in ligne["top"])
        conseils.ajouter(
            "low",
            "dataset_parent_files",
            "Dataset %s holds %s directly, outside any guest disk%s%s:"
            " files left there (ISO images, copies, old backups) take room"
            " from the guests."
            % (
                ligne["dataset"],
                taille(ligne["bytes"]),
                " (largest: %s)" % haut if haut else "",
                " (partial walk)" if ligne["partial"] else "",
            ),
            [
                "du -xsh %s/* 2>/dev/null | sort -h | tail -15"
                % shlex.quote(ligne["mountpoint"])
            ],
        )


# ----------------------------------------------------------------------- #
# Collecte des lectures attachées aux conseils (--collect)
# ----------------------------------------------------------------------- #
def collecter(systeme, lectures, conseils_retenus=None):
    """[{"command", "for", "code", "output"}] : chaque argv de `lectures`
    (Conseils.lectures) lancé une fois, doublons retirés, DELAI_COLLECTE_S
    chacun et COLLECTE_TOTAL_S en tout, les COLLECTE_LIGNES dernières
    lignes gardées. `conseils_retenus` (identifiants) écarte les lectures
    d'un conseil absent. Ces argv sont construits par le code : aucune
    chaîne n'est analysée pour décider de ce qui s'exécute."""
    uniques = []
    index = {}
    for lecture in lectures:
        if conseils_retenus is not None and lecture["id"] not in conseils_retenus:
            continue
        cle = tuple(lecture["argv"])
        if cle not in index:
            index[cle] = len(uniques)
            uniques.append((cle, []))
        ids = uniques[index[cle]][1]
        if lecture["id"] not in ids:
            ids.append(lecture["id"])
    res, debut = [], systeme.horloge()
    for argv, ids in uniques:
        commande = " ".join(shlex.quote(a) for a in argv)
        if systeme.horloge() - debut > COLLECTE_TOTAL_S:
            res.append(
                {
                    "command": commande,
                    "for": ids,
                    "code": None,
                    "output": [
                        "skipped: the collection already took %d s" % COLLECTE_TOTAL_S
                    ],
                }
            )
            continue
        code, sortie = systeme.lancer(list(argv), DELAI_COLLECTE_S)
        lignes = [_propre(x) for x in (sortie or "").splitlines()]
        res.append(
            {
                "command": commande,
                "for": ids,
                "code": code,
                "output": lignes[-COLLECTE_LIGNES:],
            }
        )
    return res


# ----------------------------------------------------------------------- #
# Réglages réversibles (--apply)
# ----------------------------------------------------------------------- #
# Les seules propriétés ZFS que --apply change : chacune revient à sa
# valeur précédente par « zfs set » ou à l'héritage par « zfs inherit », et
# aucune ne réécrit les données déjà sur le disque.
REGLAGES_ZFS = ("compression", "atime", "sync", "recordsize")
GENRES_REGLAGE = ("sysctl", "module", "scheduler", "zfs")
# Sources d'une propriété ZFS que le script d'annulation sait remettre.
SOURCES_ZFS_REMISES = ("local", "default", "received")
# Code de sortie d'un --apply arrêté par un échec après au moins un
# changement : le script d'annulation remet les valeurs précédentes.
CODE_APPLICATION_ECHOUEE = 4
# Réponses qui confirment ; toute autre, la réponse vide comprise, refuse.
REPONSES_OUI = ("y", "yes", "o", "oui")
# Le disque d'un invité au nommage de Proxmox (vm-ID-disk-N,
# subvol-ID-disk-N, base-ID-disk-N), ou un dataset sous lui.
RE_DISQUE_INVITE = re.compile(r"(?:^|/)(?:vm|subvol|base)-(\d+)-disk-\d+(?:/|$)")
RE_CLE_SYSCTL = re.compile(r"[a-z0-9_]+(?:\.[A-Za-z0-9_-]+)+")
RE_NOM_NOYAU = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]*")
RE_VALEUR_REGLAGE = re.compile(r"[A-Za-z0-9_.-]+")
ANNULATION_MOTIF = "undo-%s.sh"


def reglage_sysctl(cle, valeur):
    """Un réglage réversible : la valeur EN MARCHE de la clé sysctl `cle`
    (/proc/sys), sans fichier de démarrage."""
    return {
        "kind": "sysctl",
        "target": cle,
        "property": "",
        "value": "%s" % valeur,
    }


def reglage_module(module, parametre, valeur):
    """La valeur en marche du paramètre `parametre` du module `module`
    (/sys/module/…/parameters), sans modprobe.d."""
    return {
        "kind": "module",
        "target": module,
        "property": parametre,
        "value": "%s" % valeur,
    }


def reglage_ordonnanceur(disque, valeur):
    """L'ordonnanceur d'E/S en marche du disque `disque`."""
    return {
        "kind": "scheduler",
        "target": disque,
        "property": "scheduler",
        "value": valeur,
    }


def reglage_zfs(dataset, propriete, valeur, invite=None):
    """La propriété `propriete` (REGLAGES_ZFS) du dataset `dataset` ;
    `invite` nomme le conteneur qui l'utilise quand le nom du dataset ne le
    dit pas (RE_DISQUE_INVITE)."""
    reglage = {
        "kind": "zfs",
        "target": dataset,
        "property": propriete,
        "value": "%s" % valeur,
    }
    if invite:
        reglage["guest"] = "%s" % invite
    return reglage


def fichier_reglage(r):
    """Le fichier du noyau qui porte le réglage `r`, ou "" pour ZFS."""
    if r["kind"] == "sysctl":
        return "/proc/sys/" + r["target"].replace(".", "/")
    if r["kind"] == "module":
        return "/sys/module/%s/parameters/%s" % (r["target"], r["property"])
    if r["kind"] == "scheduler":
        return "/sys/block/%s/queue/scheduler" % r["target"]
    return ""


def libelle_reglage(r):
    """Le nom lisible du réglage `r`, sur une ligne."""
    genre, cible, propriete = r.get("kind"), r.get("target"), r.get("property")
    if genre == "sysctl":
        texte = "sysctl %s" % cible
    elif genre == "module":
        texte = "module %s parameter %s" % (cible, propriete)
    elif genre == "scheduler":
        texte = "I/O scheduler of %s" % cible
    elif genre == "zfs":
        texte = "ZFS %s of %s" % (propriete, cible)
    else:
        texte = "%s %s" % (genre, cible)
    return _propre(texte)


def refus_reglage(r):
    """La raison qui écarte le réglage `r`, ou "" : un genre hors de
    GENRES_REGLAGE, une propriété ZFS hors de REGLAGES_ZFS, un nom qui
    sortirait de son dossier du noyau, une valeur qui n'est pas un seul
    mot simple. Les réglages viennent du code ; ce contrôle garde que
    rien d'autre n'atteigne une écriture."""
    genre = r.get("kind")
    cible = "%s" % (r.get("target") or "")
    propriete = "%s" % (r.get("property") or "")
    if genre not in GENRES_REGLAGE:
        return "not a reversible tuning"
    if not RE_VALEUR_REGLAGE.fullmatch("%s" % (r.get("value") or "")):
        return "value refused"
    if genre == "sysctl":
        valide = bool(RE_CLE_SYSCTL.fullmatch(cible))
    elif genre == "module":
        valide = bool(
            RE_NOM_NOYAU.fullmatch(cible) and RE_NOM_NOYAU.fullmatch(propriete)
        )
    elif genre == "scheduler":
        valide = bool(RE_NOM_NOYAU.fullmatch(cible)) and ".." not in cible
    else:
        if propriete not in REGLAGES_ZFS:
            return "ZFS property %s is not among the reversible ones" % propriete
        valide = (
            bool(cible)
            and not cible.startswith(("-", "/"))
            and "@" not in cible
            and not RE_CONTROLE.search(cible)
        )
    return "" if valide else "name refused"


def lire_valeur(racine, systeme, r):
    """(valeur, source) du réglage `r` tel qu'il est maintenant, ou
    (None, raison). La source ne vaut que pour ZFS (« local », « default »,
    « inherited from … », « received ») ; l'ordonnanceur est le mot entre
    crochets, ou le seul mot du fichier."""
    if r["kind"] == "zfs":
        code, sortie = systeme.lancer(
            [
                "zfs",
                "get",
                "-H",
                "-p",
                "-o",
                "value,source",
                r["property"],
                r["target"],
            ]
        )
        lignes = (sortie or "").splitlines() if code == 0 else []
        champs = lignes[0].split("\t") if lignes else []
        if len(champs) != 2 or not champs[0]:
            return None, "zfs get gave no value"
        return champs[0], champs[1]
    absolu = fichier_reglage(r)
    texte = lire(racine, absolu)
    if texte is None:
        return None, "%s is unreadable" % absolu
    texte = texte.strip()
    if r["kind"] == "scheduler":
        m = re.search(r"\[(\S+)\]", texte)
        if m:
            return m.group(1), ""
    if not texte or len(texte.split()) != 1:
        return None, "%s does not hold a single value" % absolu
    return texte, ""


def invites_en_marche(racine, faits):
    """Les vmid des invités en marche (cgroups_invites), ou None quand on
    ne peut pas le savoir (pas de cgroup v2)."""
    if not faits.get("cgroup_v2"):
        return None
    return set(cgroups_invites(racine))


def heritiers_invites(systeme, r):
    """Les vmid des disques d'invités SOUS le dataset du réglage ZFS `r`
    qui héritent sa propriété : son changement les atteint aussi. None
    quand la liste ne se lit pas (`zfs get -r` sans la ligne du dataset
    lui-même). Un descendant est atteint quand sa valeur vient du défaut,
    du dataset lui-même ou d'un dataset au-dessus de lui ; une valeur
    locale, reçue ou temporaire, ou héritée d'un dataset intermédiaire,
    l'en sépare."""
    cible = r["target"]
    code, sortie = systeme.lancer(
        [
            "zfs",
            "get",
            "-H",
            "-r",
            "-t",
            "filesystem,volume",
            "-o",
            "name,source",
            r["property"],
            cible,
        ]
    )
    if code != 0:
        return None
    vus, atteints = False, []
    for ligne in (sortie or "").splitlines():
        champs = ligne.split("\t")
        if len(champs) != 2:
            continue
        nom, source = champs
        if nom == cible:
            vus = True
            continue
        if not nom.startswith(cible + "/"):
            continue
        if source.startswith("inherited from "):
            origine = source[len("inherited from ") :]
            if origine.startswith(cible + "/"):
                continue
        elif source != "default":
            continue
        m = RE_DISQUE_INVITE.search(nom)
        if m and m.group(1) not in atteints:
            atteints.append(m.group(1))
    return atteints if vus else None


def raison_heritiers(systeme, r, en_marche):
    """La raison qui écarte le réglage ZFS `r` parce que son changement
    atteint, par héritage, le disque d'un invité en marche — ou de tout
    invité quand `en_marche` vaut None —, ou "" ."""
    atteints = heritiers_invites(systeme, r)
    if atteints is None:
        return (
            "datasets under it unknown (zfs get -r gave nothing): never"
            " changed without knowing which guest disk inherits it"
        )
    for vmid in atteints:
        if en_marche is None:
            return (
                "inherited by the disk of guest %s, whose state is unknown"
                " without cgroup v2: never changed while it may run" % vmid
            )
        if vmid in en_marche:
            return (
                "inherited by the disk of running guest %s: never changed"
                " while it runs" % vmid
            )
    return ""


def _est_arc_max(r):
    return (
        r.get("kind") == "module"
        and r.get("target") == "zfs"
        and r.get("property") == "zfs_arc_max"
    )


def limite_arc_en_marche(racine):
    """La limite de l'ARC EN VIGUEUR (c_max d'arcstats), en octets, en
    texte, ou "" quand elle ne se lit pas. zfs_arc_max à 0 dit « défaut »
    et le module garde alors la limite courante : écrire 0 ne remet pas
    la limite d'avant, écrire c_max la remet."""
    compteurs = analyser_arcstats(lire(racine, "/proc/spl/kstat/zfs/arcstats"))
    c_max = (compteurs or {}).get("c_max")
    return "%d" % c_max if c_max else ""


def invite_du_reglage(r):
    """Le vmid de l'invité dont le dataset du réglage porte un disque, ou
    "" (réglage du noyau, dataset hors de tout invité)."""
    if r.get("kind") != "zfs":
        return ""
    if r.get("guest"):
        return r["guest"]
    m = RE_DISQUE_INVITE.search(r.get("target") or "")
    return m.group(1) if m else ""


def ligne_annulation(racine, c):
    """La ligne de shell qui remet la valeur précédente du changement `c`
    (plan_reglages) : `zfs set` d'une valeur locale, `zfs inherit` d'une
    valeur par défaut ou héritée, `zfs inherit -S` d'une valeur reçue ;
    printf dans le fichier du noyau, sous `racine`, pour les autres, de
    `restore` quand il est posé (la limite de l'ARC en vigueur), sinon de
    la valeur précédente."""
    if c["kind"] == "zfs":
        source = c["source"]
        if source == "local":
            argv = [
                "zfs",
                "set",
                "%s=%s" % (c["property"], c["previous"]),
                c["target"],
            ]
        elif source.startswith("received"):
            argv = ["zfs", "inherit", "-S", c["property"], c["target"]]
        else:
            argv = ["zfs", "inherit", c["property"], c["target"]]
        return " ".join(shlex.quote(a) for a in argv)
    return "printf '%%s\\n' %s > %s" % (
        shlex.quote(c.get("restore") or c["previous"]),
        shlex.quote(chemin(racine, fichier_reglage(c))),
    )


def _source_remise(source):
    return source in SOURCES_ZFS_REMISES or source.startswith(
        ("inherited from ", "received")
    )


def plan_reglages(racine, systeme, reglages, en_marche):
    """Les changements que ferait --apply, un par réglage distinct (genre,
    cible, propriété), dans l'ordre des conseils : chacun avec `label`,
    `previous` et `source` lus maintenant, `restore` (la limite de l'ARC
    en vigueur pour zfs_arc_max, "" sinon), `undo` (ligne_annulation),
    `status` « apply » ou « skip » et la `reason` d'un écart. Écartés : un
    réglage refusé (refus_reglage), le disque d'un invité en marche — ou
    de tout invité quand `en_marche` vaut None —, un dataset dont un tel
    disque hérite la propriété (raison_heritiers), une valeur précédente
    illisible, une limite de l'ARC en vigueur illisible, une source ZFS
    qu'on ne sait pas remettre, une valeur déjà en place. Ne lance que des
    lectures."""
    plan, vus = [], set()
    for r in reglages:
        cle = (r.get("kind"), r.get("target"), r.get("property"))
        if cle in vus:
            continue
        vus.add(cle)
        c = dict(
            r,
            label=libelle_reglage(r),
            previous=None,
            source="",
            restore="",
            undo="",
            status="skip",
            reason=refus_reglage(r),
        )
        invite = "" if c["reason"] else invite_du_reglage(r)
        if invite and en_marche is None:
            c["reason"] = (
                "disk of guest %s, whose state is unknown without cgroup v2:"
                " never changed while it may run" % invite
            )
        elif invite and invite in en_marche:
            c["reason"] = (
                "disk of running guest %s: never changed while it runs" % invite
            )
        if not c["reason"] and r["kind"] == "zfs":
            c["reason"] = raison_heritiers(systeme, r, en_marche)
        if not c["reason"]:
            valeur, source = lire_valeur(racine, systeme, r)
            limite = limite_arc_en_marche(racine) if _est_arc_max(r) else ""
            if valeur is None:
                c["reason"] = "previous value unknown (%s)" % source
            elif valeur == r["value"]:
                c["reason"] = "already %s" % valeur
            elif r["kind"] == "zfs" and not _source_remise(source):
                c["reason"] = "source %s cannot be put back" % (source or "-")
            elif _est_arc_max(r) and not limite:
                c["reason"] = (
                    "ARC limit in force unknown (arcstats c_max): the undo"
                    " could not put it back"
                )
            else:
                c.update(
                    previous=valeur,
                    source=source,
                    restore=limite,
                    status="apply",
                )
                c["undo"] = ligne_annulation(racine, c)
        plan.append(c)
    return plan


def _empreinte_plan(plan):
    return [
        (
            c["kind"],
            c["target"],
            c["property"],
            c["status"],
            c["previous"],
            c["source"],
            c["restore"],
        )
        for c in plan
    ]


def texte_plan(plan):
    """Les lignes de la liste : les changements numérotés (valeur
    précédente -> nouvelle), puis les réglages écartés et leur raison."""
    out = []
    a_faire = [c for c in plan if c["status"] == "apply"]
    for numero, c in enumerate(a_faire, 1):
        avant = _propre(c["previous"])
        if c.get("restore") and c["restore"] != c["previous"]:
            avant += " (limit in force %s)" % c["restore"]
        out.append(
            "  %d. [%s] %s: %s -> %s"
            % (numero, c.get("id", "?"), c["label"], avant, c["value"])
        )
    ecartes = [c for c in plan if c["status"] != "apply"]
    if ecartes:
        out.append("  Not changed:")
        for c in ecartes:
            out.append(
                "  - [%s] %s: %s" % (c.get("id", "?"), c["label"], _propre(c["reason"]))
            )
    return out


def script_annulation(a_faire, quand):
    """Le texte du script d'annulation des changements `a_faire` : sh,
    dernier changement d'abord, une ligne par valeur, remise qu'elle ait
    changé ou non ; un échec est dit sur stderr et la ligne suivante
    s'exécute quand même, le code de sortie le signale."""
    lignes = [
        "#!/bin/sh",
        "# Undo of host_perf_audit.py --apply (%s): puts back the values" % quand,
        "# read before the change, last change first. Run it as root.",
        "PATH=/usr/sbin:/sbin:/usr/bin:/bin",
        "status=0",
    ]
    for c in reversed(a_faire):
        lignes.append(
            "%s || { echo %s >&2; status=1; }"
            % (c["undo"], shlex.quote("failed: " + c["label"]))
        )
    lignes.extend(['exit "$status"', ""])
    return "\n".join(lignes)


def chemin_annulation(racine, maintenant):
    """Le chemin du script d'annulation d'un passage commencé à
    `maintenant` (epoch), sous ETAT_DOSSIER."""
    horodatage = time.strftime("%Y%m%d-%H%M%S", time.localtime(maintenant))
    return chemin(racine, ETAT_DOSSIER + "/" + ANNULATION_MOTIF % horodatage)


def ecrire_annulation(chemin_script, texte):
    """Écrit le script d'annulation ; rend "" ou la raison de l'échec, sans
    lever. Le dossier est celui de l'état (0700, ni lien ni autre
    compte) ; le fichier est créé en 0700 (O_EXCL, O_NOFOLLOW : jamais
    par-dessus un fichier existant), synchronisé, et retiré s'il n'a pas
    pu être écrit en entier : un script tronqué ne remettrait qu'une
    partie des valeurs."""
    dossier = os.path.dirname(chemin_script)
    try:
        os.makedirs(dossier, mode=0o700, exist_ok=True)
    except OSError as err:
        return err.strerror or str(err)
    refus = _dossier_etat_sur(dossier)
    if refus:
        return refus
    try:
        fd = os.open(
            chemin_script,
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | os.O_NOFOLLOW
            | getattr(os, "O_CLOEXEC", 0),
            0o700,
        )
    except OSError as err:
        return err.strerror or str(err)
    try:
        try:
            # Le masque de création ne retire rien : 0700, ni plus ni moins.
            os.fchmod(fd, 0o700)
            vue = memoryview(texte.encode("utf-8"))
            while vue:
                vue = vue[os.write(fd, vue) :]
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError as err:
        try:
            os.unlink(chemin_script)
        except OSError:
            pass
        return err.strerror or str(err)
    return ""


def appliquer_reglage(racine, systeme, c):
    """Fait le changement `c` puis relit la valeur ; rend "" ou la raison
    de l'échec. Une propriété ZFS passe par `zfs set`, un réglage du noyau
    par ecrire_parametre (jamais de création de fichier)."""
    if c["kind"] == "zfs":
        code, sortie = systeme.lancer(
            ["zfs", "set", "%s=%s" % (c["property"], c["value"]), c["target"]]
        )
        if code != 0:
            derniere = [x for x in (sortie or "").splitlines() if x.strip()]
            return _propre(derniere[-1]) if derniere else "zfs set failed"
    elif not ecrire_parametre(racine, fichier_reglage(c), c["value"]):
        return "%s refused the value" % fichier_reglage(c)
    valeur, _source = lire_valeur(racine, systeme, c)
    if valeur != c["value"]:
        return "read back %s instead of %s" % (
            _propre(valeur) if valeur is not None else "nothing",
            c["value"],
        )
    return ""


def demander_au_terminal(question, erreur):
    """La ligne tapée en réponse à `question` (écrite sur `erreur`), ou
    None sans terminal : stdin quand c'en est un, sinon /dev/tty, car par
    ssh stdin porte le script lui-même."""
    try:
        if sys.stdin is not None and sys.stdin.isatty():
            erreur.write(question)
            erreur.flush()
            return sys.stdin.readline()
        with open("/dev/tty", encoding="utf-8", errors="replace") as tty:
            erreur.write(question)
            erreur.flush()
            return tty.readline()
    except (OSError, ValueError):
        return None


def _appliquer_main(args, racine, systeme, contexte, flux, demander):
    """--apply, après le rapport : la liste des changements sur `flux`,
    UNE confirmation par `demander(question)` (sautée par --yes), une
    relecture qui refuse si une valeur a bougé pendant l'attente, le
    script d'annulation écrit, puis les changements un par un. Rend 0
    (fait, refusé ou rien à faire), 2 (sans terminal, valeur changée,
    script impossible : rien n'est changé), 130 (Ctrl-C, SIGTERM ou
    SIGHUP pendant les changements) ou CODE_APPLICATION_ECHOUEE ; les deux derniers
    redonnent le chemin du script. `contexte` = (faits, réglages des
    conseils, mesure interrompue)."""
    faits, reglages, interrompu = contexte

    def dire(texte=""):
        flux.write(texte + "\n")
        flux.flush()

    dire()
    dire("REVERSIBLE TUNINGS (--apply)")
    if interrompu:
        dire("  Measurement interrupted (Ctrl-C): nothing is applied.")
        return 0
    plan = plan_reglages(racine, systeme, reglages, invites_en_marche(racine, faits))
    for ligne in texte_plan(plan):
        dire(ligne)
    a_faire = [c for c in plan if c["status"] == "apply"]
    if not a_faire:
        dire(
            "  Nothing to apply: no reversible tuning among the suggestions"
            " changes a value."
        )
        return 0
    script = chemin_annulation(racine, systeme.maintenant())
    dire("  Undo script, written before the first change: %s" % script)
    dire(
        "  Kernel values (sysctl, module parameter, I/O scheduler) last"
        " until the next boot, ZFS properties stay; no boot file is"
        " written."
    )
    if args.yes:
        dire("  Confirmed by --yes.")
    else:
        reponse = demander("Apply these %d change(s)? [y/N] " % len(a_faire))
        if reponse is None:
            dire(
                "  No terminal to confirm: nothing was changed. Read the list"
                " above, then run again with --apply --yes."
            )
            return 2
        if reponse.strip().lower() not in REPONSES_OUI:
            dire("  Nothing was changed.")
            return 0
        relu = plan_reglages(
            racine, systeme, reglages, invites_en_marche(racine, faits)
        )
        if _empreinte_plan(relu) != _empreinte_plan(plan):
            dire(
                "  A value or a guest changed while waiting for the answer:"
                " nothing was changed; run the audit again."
            )
            return 2
    raison = ecrire_annulation(
        script, script_annulation(a_faire, _date_iso(systeme.maintenant()))
    )
    if raison:
        dire(
            "  Cannot write the undo script %s: %s; nothing was changed."
            % (script, raison)
        )
        return 2
    # SIGTERM et SIGHUP (délai du menu, session ssh perdue) arrêtent les
    # changements comme Ctrl-C : le chemin du script d'annulation suit.
    numero = 1
    desarmer = armer_restauration(lambda: None)
    try:
        for numero, c in enumerate(a_faire, 1):
            raison = appliquer_reglage(racine, systeme, c)
            if raison:
                dire(
                    "  Change %d failed (%s): stopped there. Restore the"
                    " previous values with: %s" % (numero, raison, script)
                )
                return CODE_APPLICATION_ECHOUEE
            dire("  Changed %d: %s = %s" % (numero, c["label"], c["value"]))
    except KeyboardInterrupt:
        dire(
            "  Interrupted during change %d: restore the previous values"
            " with: %s" % (numero, script)
        )
        return 130
    finally:
        desarmer()
    dire(
        "  %d change(s) applied. Restore the previous values with: %s"
        % (len(a_faire), script)
    )
    return 0


# ----------------------------------------------------------------------- #
# Rapport texte des options
# ----------------------------------------------------------------------- #
def _texte_historique(historique):
    if not historique:
        return []
    out = ["HISTORY (state file of the host)"]
    if historique.get("previous"):
        out.append("  previous run: %s" % historique["previous"])
    else:
        out.append("  first run with a state file: nothing to compare yet")
    for c in historique.get("changes") or []:
        out.append(
            "  %s %s: %s %d -> %d"
            % (
                "disk" if c["kind"] == "smart" else "pool",
                c["name"],
                libelle_compteur(c),
                c["before"],
                c["after"],
            )
        )
    if historique.get("previous") and not historique.get("changes"):
        out.append("  no failure counter grew")
    out.append(
        "  state file: %s%s"
        % (
            historique.get("path"),
            "" if historique.get("saved") else " (not written)",
        )
    )
    return out + [""]


def _texte_interieur(interieur):
    if not interieur:
        return []
    out = ["INSIDE THE GUESTS (read-only script, --inside)"]
    for g in interieur.get("guests") or []:
        out.append(
            "  %s: %s%s"
            % (
                _qui(g["vmid"], g["kind"], g["name"]),
                "answered" if g["answered"] else "no answer",
                ", PostgreSQL" if g.get("postgresql") else "",
            )
        )
    for vmid, pg in sorted((interieur.get("postgresql") or {}).items()):
        out.append("  PostgreSQL in container %s, read during the measurement:" % vmid)
        for t in pg["tables"]:
            out.append(
                "    table %s.%s: %d blocks read from the disk, %d from the cache"
                % (t["db"], t["table"], t["read_blocks"], t["hit_blocks"])
            )
        for q in pg["statements"]:
            out.append(
                "    query in %s: %d call(s), %d blocks read, %.0f ms reading: %s"
                % (
                    q["db"],
                    q["calls"],
                    q["read_blocks"],
                    q["read_ms"],
                    q["query"],
                )
            )
        if not pg["tables"] and not pg["statements"]:
            out.append("    nothing read from the disk")
    if not interieur.get("guests"):
        out.append("  no running guest checked")
    return out + [""]


def _texte_latence(latence):
    if not latence:
        return []
    out = [
        "I/O LATENCY (--io-latency, kernel.task_delayacct: %s)" % latence["delayacct"]
    ]
    for p in latence.get("processes") or []:
        out.append(
            "  %-16s pid %-7s %-9s waited %.1f s for the disks"
            % (p["comm"], p["pid"], p["guest"], p["wait_s"])
        )
    for g in latence.get("guests") or []:
        out.append("  %s: %.1f s waited in all" % (g["guest"], g["wait_s"]))
    bio = latence.get("biolatency") or {}
    for disque, r in sorted((bio.get("disks") or {}).items()):
        out.append(
            "  %s: %d op(s), %.1f %% at 16 ms or more, %.1f %% at %d ms or"
            " more, worst %s ms [%s]"
            % (
                disque,
                r["ops"],
                r["pct_16ms"],
                r["pct_128ms"],
                ES_LENTE_BAS_MS,
                r["worst"],
                r["level"],
            )
        )
    lent = latence.get("zfsslower") or {}
    for f in lent.get("files") or []:
        out.append(
            "  slow ZFS %s by %s on %s: %d over %d ms, %.0f ms in all, max"
            " %.0f ms"
            % (
                f["op"],
                f["comm"],
                f["file"],
                f["count"],
                lent.get("threshold_ms", ES_SEUIL_MS),
                f["total_ms"],
                f["max_ms"],
            )
        )
    for nom in ("biolatency", "zfsslower"):
        erreur = (latence.get(nom) or {}).get("error")
        if erreur and erreur != "not found":
            out.append("  %s: %s" % (nom, erreur))
    return out + [""]


def _texte_fichiers_parents(lignes):
    if lignes is None:
        return []
    out = ["FILES ON PARENT DATASETS (--parent-files)"]
    for ligne in lignes:
        out.append(
            "  %s (%s): %s outside any guest%s"
            % (
                ligne["dataset"],
                ligne["mountpoint"],
                taille(ligne["bytes"]),
                ", partial walk" if ligne["partial"] else "",
            )
        )
        for nom, octets in ligne["top"]:
            out.append("    %s %s" % (taille(octets), nom))
    if not lignes:
        out.append("  none above %s" % taille(FICHIERS_PARENT_MIN_OCTETS))
    return out + [""]


def _texte_collecte(collecte):
    if not collecte:
        return []
    out = ["", "COLLECTED (read-only commands run for the suggestions)"]
    for c in collecte:
        out.append(
            "  $ %s   # %s, code %s"
            % (
                c["command"],
                ", ".join(c["for"]),
                "-" if c["code"] is None else c["code"],
            )
        )
        out.extend("    " + ligne for ligne in c["output"])
    return out


# ----------------------------------------------------------------------- #
# Ligne de commande
# ----------------------------------------------------------------------- #
def _type_duree(texte):
    try:
        return duree_valide(texte)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err))


def _type_positif(texte):
    try:
        valeur = int(texte)
    except ValueError:
        raise argparse.ArgumentTypeError("expected a whole number: %r" % texte)
    if valeur < 1:
        raise argparse.ArgumentTypeError("expected at least 1: %r" % texte)
    return valeur


# ----------------------------------------------------------------------- #
# Profil d'hôte : les règles de script/lib_ops/profil.py, sans l'importer
# ----------------------------------------------------------------------- #
PROFIL_VERSION = 1
PROFIL_GROUPE = OUTIL
PROFIL_TAILLE_MAX = 256 * 1024
# Clés de premier niveau qui ne sont pas des groupes, puis les groupes de
# tous les outils : ceux des autres outils sont ignorés sans message. Un
# test les compare aux tables de lib_ops/profil.
PROFIL_CLES_DOCUMENT = ("version", "service", "host")
PROFIL_GROUPES = (
    "instance",
    "update_module",
    "backup",
    "backup_timer",
    "log_check",
    "mail_retry",
    "health_check",
    "warmup",
    "warmup_unit",
    "odoo_conf",
    "health_timer",
    "orphan_tables",
    PROFIL_GROUPE,
)
# Les champs du groupe, dans l'ordre du catalogue, et les options exclues
# avec leur raison : une sortie ou un mode se choisit à chaque lancement,
# l'état brut montre l'hôte et ses invités, `--apply` et `--yes` changent
# des réglages et ne sont jamais persistés, `--root` ne sert qu'aux tests.
PROFIL_CHAMPS = (
    "duration",
    "interval",
    "no_guests",
    "top",
    "verbose",
    "no_state",
    "parent_files",
    "collect",
)
PROFIL_EXCLUES = {
    "csv": "output format set by the caller",
    "json": "output format set by the caller",
    "root": "test option",
    "health": "mode chosen at each run",
    "inside": "mode chosen at each run",
    "io_latency": "mode chosen at each run",
    "remove_state": "mode chosen at each run",
    "raw_state": "shows the host and its guests: asked at each run",
    "apply": "changes settings: asked at each run, never persisted",
    "yes": "skips the confirmation: never persisted",
    "help": "shows the help",
    "profile": "profile option",
}
RE_CONTROLE = re.compile(r"[\x00-\x1f\x7f]")


class ProfilRefuse(Exception):
    """Un profil refusé ; `cle` nomme l'endroit en cause (`groupe.cle`),
    jamais la valeur, ou vaut ""."""

    def __init__(self, message, cle=""):
        super().__init__(message)
        self.cle = cle


class _PrepasseEchouee(Exception):
    """La pré-passe a rencontré l'aide, une erreur ou une sortie."""


def _refuser_constante(nom):
    raise ValueError("%s is not a JSON number" % nom)


def _sans_controle(valeur, cle=""):
    """Lève ProfilRefuse sur un caractère de contrôle dans une clé, une
    chaîne ou un élément de liste ; `cle` nomme l'endroit."""
    if isinstance(valeur, str):
        if RE_CONTROLE.search(valeur):
            raise ProfilRefuse("control character in a key or a value", cle)
    elif isinstance(valeur, dict):
        for nom, sous_valeur in valeur.items():
            if RE_CONTROLE.search(nom):
                raise ProfilRefuse("control character in a key or a value", cle)
            _sans_controle(sous_valeur, "%s.%s" % (cle, nom) if cle else nom)
    elif isinstance(valeur, list):
        for element in valeur:
            _sans_controle(element, cle)


def lire_profil(chemin):
    """Le document JSON du profil d'hôte `chemin`.

    Lève ProfilRefuse pour : un lien symbolique en dernier composant
    (`O_NOFOLLOW`), un fichier non régulier ou inscriptible par tous, plus
    de `PROFIL_TAILLE_MAX` octets, autre chose qu'un objet JSON, un
    caractère de contrôle, une `version` absente ou plus récente que
    `PROFIL_VERSION`, un groupe qui n'est pas un objet. Le champ `host`
    n'est pas contrôlé : il nomme l'hôte pour le lecteur du fichier."""
    try:
        fd = os.open(
            chemin,
            os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
        )
    except FileNotFoundError:
        raise ProfilRefuse("file not found")
    except OSError as err:
        if os.path.islink(chemin):
            raise ProfilRefuse("symbolic link refused")
        raise ProfilRefuse("cannot read: %s" % err.strerror)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ProfilRefuse("not a regular file")
        if info.st_mode & stat.S_IWOTH:
            raise ProfilRefuse("writable by every account: refused")
        morceaux, taille = [], 0
        while taille <= PROFIL_TAILLE_MAX:
            bloc = os.read(fd, 65536)
            if not bloc:
                break
            morceaux.append(bloc)
            taille += len(bloc)
    finally:
        os.close(fd)
    if taille > PROFIL_TAILLE_MAX:
        raise ProfilRefuse("larger than %d KiB" % (PROFIL_TAILLE_MAX // 1024))
    try:
        doc = json.loads(
            b"".join(morceaux).decode("utf-8"),
            parse_constant=_refuser_constante,
        )
    except ValueError as err:
        raise ProfilRefuse("invalid JSON: %s" % err)
    if not isinstance(doc, dict):
        raise ProfilRefuse("a JSON object is expected")
    _sans_controle(doc)
    version = doc.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ProfilRefuse("invalid version: %s" % (version,), "version")
    if version > PROFIL_VERSION:
        raise ProfilRefuse(
            "profile written by a newer ERPLibre (version %d)" % version,
            "version",
        )
    for groupe in PROFIL_GROUPES:
        if groupe in doc and not isinstance(doc[groupe], dict):
            raise ProfilRefuse("a group is a JSON object", groupe)
    return doc


def _prepasse(parseur, argv):
    """Le namespace des seules options présentes dans `argv`, défauts
    suspendus et sorties muettes, ou None si argparse aurait imprimé ou
    quitté (aide, valeur invalide) : la passe finale le refera, une seule
    fois. Le parseur est rendu intact dans tous les cas."""
    defauts = [(action, action.default) for action in parseur._actions]
    defauts_parseur = parseur._defaults
    remplaces = {
        nom: parseur.__dict__.get(nom) for nom in ("error", "exit", "_print_message")
    }

    def refuser(*_args, **_kwargs):
        raise _PrepasseEchouee()

    try:
        for action, _defaut in defauts:
            action.default = argparse.SUPPRESS
        parseur._defaults = {}
        parseur.error = refuser
        parseur.exit = refuser
        parseur._print_message = lambda *_args, **_kwargs: None
        try:
            return parseur.parse_known_args(argv)[0]
        except (Exception, SystemExit):
            return None
    finally:
        for action, defaut in defauts:
            action.default = defaut
        parseur._defaults = defauts_parseur
        for nom, valeur in remplaces.items():
            if valeur is None:
                parseur.__dict__.pop(nom, None)
            else:
                parseur.__dict__[nom] = valeur


def _convertir_profil(action, cle, brut):
    """La valeur `brut` du profil convertie comme argparse le ferait de la
    ligne de commande : un booléen JSON pour un drapeau, sinon le `type` de
    l'action appliqué à `str(brut)`. Lève ProfilRefuse."""
    if isinstance(action, argparse._StoreTrueAction):
        if not isinstance(brut, bool):
            raise ProfilRefuse("expected true or false", cle)
        return brut
    if isinstance(brut, bool) or not isinstance(brut, (str, int, float)):
        raise ProfilRefuse("expected a string or a number", cle)
    texte = str(brut)
    try:
        return action.type(texte) if callable(action.type) else texte
    except argparse.ArgumentTypeError as err:
        raise ProfilRefuse(str(err), cle)
    except (TypeError, ValueError):
        raise ProfilRefuse("invalid value: %s" % texte, cle)


def _collecter_profil(parseur, doc, presents):
    """(retenues, avertissements) : `retenues` liste `(dest, option, brut,
    converti)` des champs du profil absents de la ligne de commande, dans
    l'ordre de `PROFIL_CHAMPS` ; une clé inconnue, une option exclue ou
    une valeur que la ligne de commande remplace donne un avertissement."""
    actions = {action.dest: action for action in parseur._actions}
    avertissements = [
        "unknown key %s, ignored" % nom
        for nom in doc
        if nom not in PROFIL_CLES_DOCUMENT and nom not in PROFIL_GROUPES
    ]
    groupe = doc.get(PROFIL_GROUPE) or {}
    for cle in groupe:
        ici = "%s.%s" % (PROFIL_GROUPE, cle)
        if cle in PROFIL_EXCLUES:
            avertissements.append(
                "%s is not a profile setting (%s), ignored" % (ici, PROFIL_EXCLUES[cle])
            )
        elif cle not in PROFIL_CHAMPS:
            avertissements.append("unknown key %s, ignored" % ici)
    retenues = []
    for cle in PROFIL_CHAMPS:
        if cle not in groupe:
            continue
        action = actions[cle]
        option = max(action.option_strings, key=len)
        if cle in presents:
            avertissements.append("%s: the command line wins over the profile" % option)
            continue
        ici = "%s.%s" % (PROFIL_GROUPE, cle)
        converti = _convertir_profil(action, ici, groupe[cle])
        retenues.append((cle, option, groupe[cle], converti))
    return retenues, avertissements


def _appliquer_profil(parseur, argv):
    """`argv` analysé par `parseur`, puis complété par le profil d'hôte de
    `--profile`.

    Une pré-passe silencieuse trouve les options présentes et le profil ;
    son échec (aide, valeur invalide) saute le profil. La passe finale
    garde les défauts normaux, puis chaque valeur retenue du profil est
    posée par `setattr` : la ligne de commande gagne toujours.
    `args.profil` vaut None sans profil, sinon `{"path", "values"
    [(option, brut)], "warnings"}`. Un profil refusé sort par
    `parseur.error` (code 2)."""
    argv = list(sys.argv[1:] if argv is None else argv)
    pre = _prepasse(parseur, argv)
    chemin = getattr(pre, "profile", None) if pre is not None else None
    retenues, avertissements = [], []
    if chemin:
        chemin = os.path.abspath(chemin)
        try:
            doc = lire_profil(chemin)
            retenues, avertissements = _collecter_profil(
                parseur, doc, frozenset(vars(pre))
            )
        except ProfilRefuse as err:
            parseur.error(
                "Profile %s: %s%s" % (chemin, err.cle + ": " if err.cle else "", err)
            )
    args = parseur.parse_args(argv)
    for dest, _option, _brut, converti in retenues:
        setattr(args, dest, converti)
    args.profil = None
    if chemin:
        args.profil = {
            "path": chemin,
            "values": [(option, brut) for _d, option, brut, _c in retenues],
            "warnings": avertissements,
        }
    return args


def lire_arguments(argv=None):
    """Les arguments de l'audit : `argv` (`sys.argv[1:]` par défaut) par
    `construire_parseur()`, complétés par le profil d'hôte de `--profile`
    (voir `_appliquer_profil`). SystemExit sur l'aide ou une erreur."""
    return _appliquer_profil(construire_parseur(), argv)


def lignes_profil(profil):
    """Les lignes qui annoncent le profil sur stderr : l'en-tête, une ligne
    par valeur retenue (`--duration 600 (profile)`), un avertissement par
    clé ignorée. Aucune sans profil."""
    if not profil:
        return []
    lignes = ["Profile: %s - %d value(s)" % (profil["path"], len(profil["values"]))]
    for option, brut in profil["values"]:
        if brut is True:
            lignes.append("  %s (profile)" % option)
        else:
            lignes.append(
                "  %s %s (profile)" % (option, "false" if brut is False else brut)
            )
    lignes.extend("Warning: " + texte for texte in profil["warnings"])
    return lignes


def construire_parseur():
    parseur = argparse.ArgumentParser(
        prog="host_perf_audit.py",
        description=(
            "Audit of what limits the performance of a Proxmox VE host or"
            " any Linux server: processor, memory, disks, network, ZFS and"
            " guests, measured over a chosen duration, with a verdict per"
            " resource, the answer to 'are SSD disks justified?' and the"
            " settings to consider, printed as commands. Without --apply it"
            " changes no setting; it writes only its own state file, and"
            " kernel.task_delayacct for the measurement with --io-latency."
        ),
        epilog=(
            "Exit codes: 0 audit completed (also when stopped by Ctrl-C),"
            " 2 could not run, 130 interrupted before measuring; with"
            " --health, 0 healthy, 1 something to watch, 3 a problem; with"
            " --apply, 4 stopped by a failure after a first change (run the"
            " undo script printed)."
            " Written on the host: the CSV file asked for, and as root the"
            " state file %s/%s (0600) that compares a run with the previous"
            " one; with --apply, the confirmed changes and their undo script"
            " next to it. Remote use: ssh -T HOST python3 -I - --duration 10m"
            " < host_perf_audit.py (no terminal there: --apply needs --yes)"
            % (ETAT_DOSSIER, ETAT_FICHIER)
        ),
    )
    parseur.add_argument(
        "--duration",
        type=_type_duree,
        default=60,
        metavar="TIME",
        help="length of the measurement: 90 (seconds), 30s, 10m, 2h, 1h30m;"
        " 1 second to 7 days (default: 60)",
    )
    parseur.add_argument(
        "--interval",
        type=float,
        default=None,
        metavar="SECONDS",
        help="seconds between two samples (default: 5, raised so that at"
        " most %d samples are kept)" % ECHANTILLONS_MAX,
    )
    parseur.add_argument(
        "--csv",
        metavar="FILE",
        help="also write every raw sample to this CSV file",
    )
    parseur.add_argument(
        "--json",
        action="store_true",
        help="print the report as JSON on stdout (messages go to stderr)",
    )
    parseur.add_argument(
        "--no-guests",
        action="store_true",
        help="do not measure each container and VM",
    )
    parseur.add_argument(
        "--top",
        type=_type_positif,
        default=8,
        metavar="N",
        help="number of guests shown in the text report, busiest on the"
        " disks first: operations on their ZFS datasets, else throughput"
        " (default: 8)",
    )
    parseur.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="show each external command run",
    )
    parseur.add_argument(
        "--no-state",
        action="store_true",
        help="neither read nor write the state file (%s/%s) that compares"
        " the failure counters of this run with the previous one"
        % (ETAT_DOSSIER, ETAT_FICHIER),
    )
    parseur.add_argument(
        "--parent-files",
        action="store_true",
        help="look for files stored directly on parent ZFS datasets,"
        " outside any guest disk, by a bounded walk (%d entries or %d s,"
        " same file system, links not followed)"
        % (FICHIERS_PARENT_ENTREES_MAX, FICHIERS_PARENT_DELAI_S),
    )
    parseur.add_argument(
        "--collect",
        action="store_true",
        help="run the read-only commands attached to the suggestions"
        " (zpool status, smartctl, zfs list...) and add their output to"
        " the report (%d s each, %d s in all)" % (DELAI_COLLECTE_S, COLLECTE_TOTAL_S),
    )
    parseur.add_argument(
        "--inside",
        action="store_true",
        help="also run a read-only script inside each running guest (pct"
        " exec, or qm guest exec when the agent is enabled), and read the"
        " PostgreSQL I/O counters of containers in read-only transactions"
        " at the start and the end of the measurement; root on a Proxmox"
        " host",
    )
    parseur.add_argument(
        "--io-latency",
        action="store_true",
        help="also measure who waits for the disks: the block I/O wait of"
        " each process and guest (kernel.task_delayacct is set to 1 for the"
        " measurement, then back to 0), and the eBPF tools biolatency and"
        " zfsslower when installed; root only",
    )
    parseur.add_argument(
        "--health",
        action="store_true",
        help="quick health check without measurement: disks (SMART counters"
        " compared with the previous run), pools, software RAID, kernel"
        " messages of 24 h, space, backups, alert services; exit code 0"
        " healthy, 1 something to watch, 3 a problem",
    )
    parseur.add_argument(
        "--raw-state",
        action="store_true",
        help="print the raw state of the host on stdout (read-only command"
        " outputs, configuration files, guest configurations, Markdown),"
        " values that look like secrets masked; nothing is measured. It"
        " describes the host: keep it private",
    )
    parseur.add_argument(
        "--remove-state",
        action="store_true",
        help="remove the state file of the audit and exit",
    )
    parseur.add_argument(
        "--apply",
        action="store_true",
        help="after the report, apply the reversible tunings among the"
        " suggestions: sysctl, module parameter and I/O scheduler (running"
        " values, lost at reboot), ZFS compression, atime, sync and"
        " recordsize; each previous value is read first, every change is"
        " listed and confirmed once on the terminal, and an undo script"
        " (%s/undo-*.sh, 0700) is written before the first change. Never a"
        " deletion, a package, a systemd unit or a boot file, nor the disk"
        " of a running guest or a dataset it inherits from; root only" % ETAT_DOSSIER,
    )
    parseur.add_argument(
        "--yes",
        action="store_true",
        help="with --apply, skip the confirmation (read the list of a"
        " previous run first)",
    )
    parseur.add_argument(
        "--profile",
        metavar="FILE",
        help="read the measurement settings (duration, interval, guests,"
        " top, verbose, state, parent files, collect) from this host"
        " profile (JSON), for example private/production/host/local.json;"
        " the command line wins over it. No profile is read without this"
        " option",
    )
    parseur.add_argument("--root", default="", help=argparse.SUPPRESS)
    return parseur


def _silencer_sortie():
    """Après un tube rompu : la sortie standard pointe sur /dev/null, pour
    que la fermeture de l'interpréteur n'écrive plus rien."""
    try:
        nul = os.open(os.devnull, os.O_WRONLY)
        os.dup2(nul, sys.stdout.fileno())
    except (OSError, ValueError, AttributeError):
        pass


def main(
    argv=None,
    systeme=None,
    sortie=None,
    erreur=None,
    priorite_basse=True,
    demander=None,
):
    """Code de sortie. `systeme`, `sortie`, `erreur` et `demander` (la
    confirmation de --apply, demander_au_terminal par défaut) sont
    remplacés par les tests ; `priorite_basse=False` évite de toucher à la
    priorité du processus qui appelle."""
    sortie = sortie or sys.stdout
    erreur = erreur or sys.stderr
    if demander is None:

        def demander(question):
            return demander_au_terminal(question, erreur)

    try:
        return _main(argv, systeme, sortie, erreur, priorite_basse, demander)
    except BrokenPipeError:
        if sortie is sys.stdout:
            _silencer_sortie()
        return 0
    except KeyboardInterrupt:
        # Hors de la boucle de mesure (qui garde ses échantillons), un
        # Ctrl-C arrête tout sans trace.
        print("\nInterrupted (Ctrl-C).", file=erreur)
        return 130


def _collecter_faits(racine, systeme, blocs, notes, details=None):
    """(faits, zfs, noms des invités) : tout ce qui se lit une fois ;
    `details` reçoit les détails SMART de chaque disque (sante_smart)."""
    faits = faits_hote(racine, systeme, blocs)
    zfs = faits_zfs(racine, systeme, blocs, notes)
    sante_smart(systeme, faits["disks"], details)
    noms = {}
    if os.path.isdir(chemin(racine, "/etc/pve")):
        noms = noms_invites(racine)
    return faits, zfs, noms


def _noter(args, racine, faits, notes, systeme):
    """Ajoute les notes de contexte et rend la raison pour laquelle les
    invités ne sont pas mesurés (None s'ils le sont)."""
    for argv_lent, delai in systeme.sans_reponse:
        notes.append(
            "%s did not answer within %d s and was abandoned (suspended"
            " pool or failing disk?): its results are missing"
            % (" ".join(shlex.quote(x) for x in argv_lent), delai)
        )
    if not faits["root"]:
        notes.append(
            "not root: SMART health and some ZFS details are unavailable"
            " (sudo for a complete report)"
        )
    elif not systeme.which("smartctl") and any(
        d["physical"] and d["kind"] != "virtual" for d in faits["disks"].values()
    ):
        notes.append(
            "smartctl not found: the SMART health of the disks is not"
            " checked (install it with: apt install smartmontools)"
        )
    if not faits["pve"]:
        notes.append("not a Proxmox VE host (pveversion not found)")
    if faits["in_container"]:
        notes.append(
            "running inside a container: the disks shown are not the real"
            " ones, run it on the host"
        )
    if analyser_pression(lire(racine, "/proc/pressure/io")) is None:
        notes.append(
            "PSI unavailable (/proc/pressure missing or disabled): the"
            " verdicts rely on the other signals"
        )
    if args.no_guests:
        return "disabled"
    if not os.path.isdir(chemin(racine, "/etc/pve")):
        return "no_pve"
    if not faits["cgroup_v2"]:
        notes.append(
            "guests skipped: the host uses cgroup v1 (or hybrid), the"
            " per-guest counters are read from cgroup v2 only"
        )
        return "cgroup_v1"
    return None


def _noter_fin(args, notes, interrompu, nombre, panne_csv):
    """Les notes que seule la fin de la mesure connaît : CSV en panne,
    Ctrl-C, aucun échantillon."""
    if panne_csv:
        notes.append(
            "CSV file %s incomplete: writing failed (%s); the report still"
            " covers every sample" % (args.csv, panne_csv)
        )
    if interrompu:
        notes.append("measurement interrupted (Ctrl-C) after %d sample(s)" % nombre)
    if not nombre:
        notes.append("no sample: nothing measured")


def commande_iostat(duree, intervalle=None):
    """« zpool iostat -y -l -H -p PAS NOMBRE » : une ligne par pool toutes
    les PAS secondes (l'intervalle des échantillons, entier, au moins 1),
    NOMBRE fois dans la durée de la mesure, avec les attentes de chaque
    intervalle ; -y omet la ligne des moyennes depuis l'import du pool.
    Sans `intervalle`, une seule fenêtre couvre toute la durée."""
    duree = max(1, int(duree))
    pas = duree if intervalle is None else int(round(float(intervalle)))
    pas = max(1, min(pas, duree))
    return [
        "zpool",
        "iostat",
        "-y",
        "-l",
        "-H",
        "-p",
        str(pas),
        str(max(1, duree // pas)),
    ]


def _iostat_demarrer(args, systeme, zfs, intervalle=None):
    """(processus, argv) de commande_iostat lancée en arrière-plan pour la
    durée de la mesure, ou (None, None) sans pool ou sans `demarrer`."""
    demarrer = getattr(systeme, "demarrer", None)
    if not (zfs or {}).get("pools") or demarrer is None:
        return None, None
    argv = commande_iostat(args.duration, intervalle)
    return demarrer(argv), argv


def _iostat_recolter(systeme, proc, argv, zfs, notes):
    """Les attentes de la fenêtre dans pool["latency_ms"] ; une commande
    sans réponse ni ligne lisible laisse une note. Une mesure interrompue
    a déjà abandonné la commande, dont la fenêtre n'est pas finie."""
    if proc is None:
        return
    _code, sortie = systeme.recolter(proc, argv, DELAI_COMMANDE_S)
    attentes = analyser_iostat(sortie)
    for nom, pool in zfs["pools"].items():
        pool["latency_ms"] = attentes.get(nom, {})
    if not attentes:
        notes.append(
            "zpool iostat gave no reading over the measurement: the pool"
            " waits are missing"
        )


def _mesurer(args, racine, systeme, blocs, contexte, fichier_csv, erreur):
    """(échantillons, interrompu, début mur, panne du CSV ou None) ; le
    CSV est fermé à la fin, quelle qu'elle soit, sans que son erreur
    n'empêche le rapport. « zpool iostat -y » tourne en arrière-plan
    pendant la mesure (commande_iostat), au pas des échantillons : ses
    attentes portent sur la même fenêtre."""
    faits, zfs, invites_ignores, intervalle, cumul, notes = contexte
    disques_csv = sorted(n for n, i in faits["disks"].items() if i["physical"])
    pools = sorted((zfs or {}).get("pools") or {})
    ecrivain = None
    if fichier_csv is not None:
        ecrivain = EcrivainCsv(fichier_csv, disques_csv, erreur)
    iostat, argv_iostat = None, None
    interrompu = True
    try:
        iostat, argv_iostat = _iostat_demarrer(args, systeme, zfs, intervalle)
        print(
            "Measuring for %s, one sample every %g s (%d disk(s)%s) - Ctrl-C"
            " stops early and still gives the report."
            % (
                duree_humaine(args.duration),
                intervalle,
                len(disques_csv),
                ", ZFS pool(s): " + ", ".join(pools) if pools else "",
            ),
            file=erreur,
            flush=True,
        )
        ech, interrompu, debut_mur = echantillonner(
            racine,
            systeme,
            blocs,
            args.duration,
            intervalle,
            invites_ignores is None,
            ecrivain,
            erreur,
            cumul,
        )
    finally:
        if ecrivain is not None:
            ecrivain.fermer()
        if iostat is not None and interrompu:
            systeme.arreter(iostat)
            iostat = None
    _iostat_recolter(systeme, iostat, argv_iostat, zfs, notes)
    return ech, interrompu, debut_mur, ecrivain and ecrivain.panne


def _publier(args, resultat, faits, sortie, csv_complet=True):
    """Le rapport sur `sortie` : le JSON seul, ou le texte."""
    if args.json:
        sortie.write(json.dumps(resultat, indent=2) + "\n")
    else:
        couleur = (
            hasattr(sortie, "isatty")
            and sortie.isatty()
            and not os.environ.get("NO_COLOR")
        )
        for ligne in rapport_texte(resultat, faits, Rendu(couleur), args.top):
            sortie.write(ligne + "\n")
        if args.csv and csv_complet:
            sortie.write("\nSamples written to %s.\n" % args.csv)
    sortie.flush()


def conflit_modes(args):
    """Le message qui refuse une combinaison d'options, ou "" : un seul
    mode parmi --health, --raw-state et --remove-state ; --io-latency et
    --apply vont avec une mesure ; --yes va avec --apply ; --inside ne va
    ni avec --raw-state ni avec --remove-state. --parent-files et --collect, champs du profil, sont
    ignorés sans mesure : un profil qui les pose ne refuse pas un mode."""
    modes = [
        option
        for option, actif in (
            ("--health", args.health),
            ("--raw-state", args.raw_state),
            ("--remove-state", args.remove_state),
        )
        if actif
    ]
    if len(modes) > 1:
        return "%s cannot be combined" % " and ".join(modes)
    if args.yes and not args.apply:
        return "--yes goes with --apply"
    if not modes:
        return ""
    if args.apply:
        return "--apply goes with a measurement, not %s" % modes[0]
    if args.io_latency:
        return "--io-latency goes with a measurement, not %s" % modes[0]
    if args.inside and not args.health:
        return "--inside cannot be combined with %s" % modes[0]
    return ""


def _retirer_etat(racine, erreur):
    """--remove-state : 0 fichier retiré ou absent, 2 refus (droits)."""
    retire, raison = retirer_etat(racine)
    if raison:
        print(
            "Cannot remove the state file %s: %s (root?)"
            % (chemin_etat(racine), raison),
            file=erreur,
        )
        return 2
    print(
        "State file %s %s."
        % (
            chemin_etat(racine),
            "removed" if retire else "absent: nothing to do",
        ),
        file=erreur,
    )
    return 0


def _etat_brut_main(args, racine, systeme, sortie):
    """--raw-state : l'état brut sur `sortie`, code 0."""
    blocs = Blocs(racine)
    faits = faits_hote(racine, systeme, blocs)
    noms = {}
    if os.path.isdir(chemin(racine, "/etc/pve")):
        noms = noms_invites(racine)
    for ligne in etat_brut(racine, systeme, faits, noms, systeme.maintenant()):
        sortie.write(ligne + "\n")
    sortie.flush()
    return 0


def _sante_main(args, racine, systeme, sortie, notes):
    """--health : les constats sur `sortie` (texte ou JSON) ; le code de
    sortie suit le pire niveau (CODES_SANTE)."""
    blocs = Blocs(racine)
    details = {}
    faits, zfs, noms = _collecter_faits(racine, systeme, blocs, notes, details)
    _noter(args, racine, faits, notes, systeme)
    sante, historique, interieur = verifier_sante(
        args, racine, systeme, (faits, zfs, noms, details), notes
    )
    statut = sante.statut()
    resultat = {
        "schema": SCHEMA,
        "tool": OUTIL,
        "mode": "health",
        "host": systeme.nom_hote(),
        "checked": _date_iso(systeme.maintenant()),
        "status": statut,
        "findings": sante.tries(),
        "history": historique,
        "inside": interieur,
        "notes": notes,
    }
    if args.json:
        sortie.write(json.dumps(arrondir(resultat), indent=2) + "\n")
    else:
        for ligne in rapport_sante(resultat):
            sortie.write(ligne + "\n")
    sortie.flush()
    return CODES_SANTE[statut]


def _main(argv, systeme, sortie, erreur, priorite_basse, demander):
    try:
        args = lire_arguments(argv)
    except SystemExit as fin:
        return fin.code if isinstance(fin.code, int) else 2
    for ligne in lignes_profil(args.profil):
        print(ligne, file=erreur)
    racine = args.root
    message = conflit_modes(args)
    if message:
        print("Cannot run: %s." % message, file=erreur)
        return 2
    if args.remove_state:
        return _retirer_etat(racine, erreur)
    if args.apply and racine and systeme is None:
        # --root ne redirige que les fichiers : `zfs get` et `zfs set`
        # atteindraient l'hôte réel, jugés sur les invités d'un faux arbre.
        print(
            "Cannot run: --apply changes the real host, not a --root tree.",
            file=erreur,
        )
        return 2
    systeme = systeme or Systeme(bavard=args.verbose, erreur=erreur)
    if args.apply and systeme.euid() != 0:
        # Refusé avant la mesure : une longue mesure ne finit pas sur un
        # refus de droits.
        print(
            "Cannot run: --apply changes kernel and ZFS settings, run it as root.",
            file=erreur,
        )
        return 2
    intervalle, note_intervalle = choisir_intervalle(args.duration, args.interval)
    if analyser_stat(lire(racine, "/proc/stat")) is None:
        print(
            "Cannot run: %s is unreadable or is not a Linux processor"
            " counter file (not Linux /proc?)." % chemin(racine, "/proc/stat"),
            file=erreur,
        )
        return 2
    if (args.raw_state or args.health) and priorite_basse:
        systeme.baisser_priorite()
    if args.raw_state:
        return _etat_brut_main(args, racine, systeme, sortie)
    notes = []
    if args.health:
        try:
            return _sante_main(args, racine, systeme, sortie, notes)
        except KeyboardInterrupt:
            print("\nInterrupted (Ctrl-C).", file=erreur)
            return 130
    if args.profil:
        # Le rapport garde la trace des réglages qui ne viennent pas de la
        # ligne de commande.
        notes.append(
            "settings from the profile %s: %s"
            % (
                args.profil["path"],
                ", ".join(o for o, _b in args.profil["values"]) or "none",
            )
        )
    if note_intervalle:
        notes.append(note_intervalle)
        print("Note: " + note_intervalle, file=erreur)
    fichier_csv = None
    if args.csv:
        try:
            fichier_csv = open(args.csv, "w", encoding="utf-8", newline="")
        except OSError as err:
            print(
                "Cannot write the CSV file %s: %s" % (args.csv, err),
                file=erreur,
            )
            return 2
    blocs = Blocs(racine)
    details = {}
    try:
        if priorite_basse:
            systeme.baisser_priorite()
        debut_cpu = systeme.temps_cpu()
        faits, zfs, noms = _collecter_faits(racine, systeme, blocs, notes, details)
        etat_avant = None if args.no_state else lire_etat(racine)
        interieur, pg_debut = None, {}
        if args.inside:
            interieur = examiner_interieurs(racine, systeme, noms, notes)
            pg_debut = pg_avant(systeme, interieur)
    except KeyboardInterrupt:
        if fichier_csv is not None:
            fichier_csv.close()
        print(
            "\nInterrupted (Ctrl-C) before the measurement started.",
            file=erreur,
        )
        return 130
    invites_ignores = _noter(args, racine, faits, notes, systeme)
    cumul = CumulVirtuels(blocs)
    taches_vues = set(taches_hote(racine))
    latence = None
    if args.io_latency:
        latence = LatenceEs(racine, systeme, args.duration, notes)
    desarmer = armer_restauration(latence.restaurer) if latence else None
    section_latence = None
    try:
        try:
            if latence is not None:
                latence.demarrer()
            echantillons, interrompu, debut_mur, panne_csv = _mesurer(
                args,
                racine,
                systeme,
                blocs,
                (faits, zfs, invites_ignores, intervalle, cumul, notes),
                fichier_csv,
                erreur,
            )
            if latence is not None:
                latence.relever()
        finally:
            # task_delayacct revient à sa valeur avant tout le reste, même
            # sur une exception ou un signal.
            if latence is not None:
                latence.restaurer()
        if latence is not None:
            section_latence = latence.recolter(interrompu)
    finally:
        # Les traceurs que `recolter` n'a pas lus (exception, tube rompu,
        # signal) sont tués : aucun ne survit à l'audit.
        if latence is not None:
            latence.abandonner()
        if desarmer is not None:
            desarmer()
    if pg_debut:
        pg_apres(systeme, pg_debut, interieur)
    cout = systeme.temps_cpu() - debut_cpu
    _noter_fin(args, notes, interrompu, len(echantillons), panne_csv)
    parents = None
    if args.parent_files:
        parents = fichiers_parents(racine, zfs, systeme.horloge)

    def supplements(conseils):
        if interieur is not None:
            conseils_interieur(interieur, conseils)
        conseils_latence(section_latence, conseils)
        conseils_fichiers_parents(parents or [], conseils)

    try:
        taches_vues.update(taches_hote(racine))
        sections = analyser(
            echantillons,
            faits,
            zfs,
            blocs,
            noms,
            racine,
            invites_ignores,
            cumul,
            maintenant=systeme.maintenant(),
            taches_vues=sorted(taches_vues),
            systeme=systeme,
            etat_avant=etat_avant,
            supplements=supplements,
            details=details,
        )
        collecte = None
        if args.collect:
            collecte = collecter(
                systeme,
                sections["_reads"],
                {c["id"] for c in sections["suggestions"]},
            )
    except KeyboardInterrupt:
        print("\nInterrupted (Ctrl-C) while analysing.", file=erreur)
        return 130
    if sections["history"] is not None:
        sections["history"].update(
            suivre_etat(
                racine,
                systeme,
                etat_avant,
                etat_courant(faits, zfs, systeme.maintenant(), details),
                notes,
            )
        )
    sections.update(
        {
            "inside": interieur,
            "io_latency": section_latence,
            "parent_files": parents,
            "collected": collecte,
        }
    )
    resultat = {
        "schema": SCHEMA,
        "tool": OUTIL,
        "host": systeme.nom_hote(),
        "started": datetime.datetime.fromtimestamp(debut_mur)
        .astimezone()
        .isoformat(timespec="seconds"),
        "duration_s": round(
            echantillons[-1]["wall"] - debut_mur if echantillons else 0.0, 1
        ),
        "interval_s": intervalle,
        "samples": len(echantillons),
        "interrupted": interrompu,
        "cost_cpu_s": round(cout, 2),
        "notes": notes,
        "facts": faits,
        "guests_skipped": invites_ignores,
    }
    resultat.update(sections)
    _publier(
        args,
        arrondir({cle: resultat[cle] for cle in CLES_JSON}),
        faits,
        sortie,
        not panne_csv,
    )
    if args.apply:
        return _appliquer_main(
            args,
            racine,
            systeme,
            (faits, sections["_tunings"], interrompu),
            erreur if args.json else sortie,
            demander,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
