#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""L'audit de performance d'un hôte : lecteurs de /proc et /sys, taux,
verdicts, réponse « SSD ? », disques et santé des pools ZFS, RAID logiciel,
attributs SMART, invités (compteurs objset, configuration qui perd des
données), durée, boucle, sorties texte, JSON et CSV, et les gardes du
fichier unique Python 3.7.

Rien n'est mesuré sur la machine de test, hormis un essai de fumée d'une
seconde dans un processus enfant : chaque arborescence /proc, /sys,
/etc/pve, /var/log/pve et /dev est inventée sous un dossier temporaire
passé en racine, et les commandes (zpool, zfs, pveversion, smartctl)
passent par un faux système qui compte ses appels, celles d'arrière-plan
comprises. La priorité du lanceur de tests n'est jamais touchée.
"""

import ast
import base64
import datetime
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

RACINE_DEPOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE_DEPOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from profil_isole import profil_isole, tearDownModule  # noqa: E402,F401

from script.lib_ops import profil  # noqa: E402
from script.proxmox import host_perf_audit as hpa  # noqa: E402

FICHIER = os.path.join(RACINE_DEPOT, "script", "proxmox", "host_perf_audit.py")
GIB = 2**30


def setUpModule():
    """Les profils de ce module vivent sous un dossier temporaire : le vrai
    `private/production` n'est jamais lu ni écrit."""
    profil_isole()


# ----------------------------------------------------------------------- #
# Arborescences inventées
# ----------------------------------------------------------------------- #
class Arbre:
    """Un faux système de fichiers sous un dossier temporaire."""

    def __init__(self, test):
        self.racine = tempfile.mkdtemp(prefix="test-hpa-")
        test.addCleanup(shutil.rmtree, self.racine, True)

    def chemin(self, rel):
        return os.path.join(self.racine, rel.lstrip("/"))

    def ecrire(self, rel, texte):
        p = self.chemin(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(texte)

    def dossier(self, rel):
        os.makedirs(self.chemin(rel), exist_ok=True)

    def lien(self, rel, cible):
        p = self.chemin(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        os.symlink(cible, p)

    def disque(self, nom, rotatif=None, modele="", physique=True):
        self.dossier("/sys/block/%s/queue" % nom)
        if physique:
            self.dossier("/sys/block/%s/device" % nom)
        if rotatif is not None:
            self.ecrire(
                "/sys/block/%s/queue/rotational" % nom,
                "1\n" if rotatif else "0\n",
            )
        if modele:
            self.ecrire("/sys/block/%s/device/model" % nom, modele + "\n")
        self.ecrire("/sys/block/%s/size" % nom, "7814037168\n")
        self.ecrire("/sys/block/%s/queue/scheduler" % nom, "[mq-deadline] none\n")

    def partition(self, disque, nom):
        self.ecrire("/sys/block/%s/%s/partition" % (disque, nom), "1\n")


def ligne_disque(nom, v, champs=14):
    """Une ligne de /proc/diskstats : `v` = 11 compteurs (champs 3 à 13),
    complétés à `champs` champs."""
    valeurs = list(v) + [0] * (champs - 3 - len(v))
    return "   8       0 %s %s\n" % (nom, " ".join(map(str, valeurs)))


def ecrire_compteurs(arbre, k):
    """Compteurs d'un hôte au k-ième instantané, croissant linéairement :
    entre deux instantanés espacés de 10 s, CPU 50 % occupé dont 10 %
    iowait, sda 80 % utilisé (20 ms en lecture, 40 ms en écriture),
    PSI io 20 %, invités à 50 % d'un cœur."""
    ticks = [1000 + 400 * k, 0, 500 + 100 * k, 8000 + 400 * k, 100 + 100 * k]
    arbre.ecrire(
        "/proc/stat",
        "cpu  %s 0 0 0\ncpu0 1 1 1 1 1 0 0 0\ncpu1 1 1 1 1 1 0 0 0\n"
        % " ".join(map(str, ticks)),
    )
    for genre in ("cpu", "memory"):
        arbre.ecrire(
            "/proc/pressure/%s" % genre,
            "some avg10=0.00 avg60=0.00 avg300=0.00 total=0\n"
            "full avg10=0.00 avg60=0.00 avg300=0.00 total=0\n",
        )
    io_total = 2000000 * k
    arbre.ecrire(
        "/proc/pressure/io",
        "some avg10=1.00 avg60=1.00 avg300=1.00 total=%d\n"
        "full avg10=0.00 avg60=0.00 avg300=0.00 total=%d\n" % (io_total, io_total // 4),
    )
    sda = [
        100 + 100 * k,
        0,
        800 + 800 * k,
        2000 * k,
        100 * k,
        0,
        400 + 400 * k,
        4000 * k,
        0,
        8000 * k,
        9000 * k,
    ]
    nvme = [
        10 * k,
        0,
        80 * k,
        5 * k,
        10 * k,
        0,
        80 * k,
        5 * k,
        0,
        50 * k,
        60 * k,
    ]
    arbre.ecrire(
        "/proc/diskstats",
        ligne_disque("sda", sda)
        + "   8       1 sda1 1 0 1 1 1 0 1 1 0 1 1\n"
        + ligne_disque("nvme0n1", nvme, 20)
        + "   7       0 loop0 1 0 1 1 1 0 1 1 0 1 1 0 0 0\n",
    )
    arbre.ecrire(
        "/proc/meminfo",
        "MemTotal:       32768000 kB\nMemAvailable:   16000000 kB\n"
        "SwapTotal:      8000000 kB\nSwapFree:       7000000 kB\n",
    )
    arbre.ecrire("/proc/vmstat", "pswpin %d\npswpout %d\n" % (10 * k, 20 * k))
    arbre.ecrire(
        "/proc/net/dev",
        "Inter-|   Receive\n face |bytes packets errs drop fifo frame"
        " compressed multicast|bytes packets errs drop\n"
        "    lo: 10 1 0 0 0 0 0 0 10 1 0 0 0 0 0 0\n"
        "  eno1: %d 10 0 0 0 0 0 0 %d 20 0 0 0 0 0 0\n"
        "vmbr0: %d 10 0 0 0 0 0 0 %d 20 0 0 0 0 0 0\n"
        "tap120i0: %d 1 0 0 0 0 0 0 %d 1 0 0 0 0 0 0\n"
        % (
            10485760 * k,
            1048576 * k,
            10485760 * k,
            1048576 * k,
            102400 * k,
            102400 * k,
        ),
    )
    arbre.ecrire("/proc/loadavg", "0.50 0.40 0.30 1/200 12345\n")
    arbre.ecrire(
        "/proc/spl/kstat/zfs/arcstats",
        "13 1 0x01 1 2 3 4\nname type data\nhits 4 %d\nmisses 4 %d\n"
        "size 4 %d\nc_max 4 %d\nc_min 4 %d\n"
        % (9000 + 900 * k, 1000 + 100 * k, 8 * GIB, 16 * GIB, GIB),
    )
    for chemin_cg in ("lxc/101", "qemu.slice/120.scope"):
        base = "/sys/fs/cgroup/" + chemin_cg
        arbre.ecrire(base + "/cpu.stat", "usage_usec %d\n" % (5000000 * k))
        arbre.ecrire(base + "/memory.current", "%d\n" % (2 * GIB))
        arbre.ecrire(base + "/memory.max", "max\n")
        arbre.ecrire(
            base + "/io.stat",
            "8:0 rbytes=%d wbytes=%d rios=1 wios=1\n"
            "259:0 rbytes=%d wbytes=0\n" % (1048576 * k, 1048576 * k, 1048576 * k),
        )
        arbre.ecrire(
            base + "/io.pressure",
            "some avg10=0.00 avg60=0.00 avg300=0.00 total=%d\n"
            "full avg10=0.00 avg60=0.00 avg300=0.00 total=0\n" % (1000000 * k),
        )


def hote_complet(test, cgroup_v2=True, pve=True):
    """Un hôte Proxmox inventé : un HDD (sda) et un NVMe, deux invités."""
    a = Arbre(test)
    a.disque("sda", rotatif=True, modele="EXAMPLE-HDD-4T")
    a.partition("sda", "sda1")
    a.disque("nvme0n1", rotatif=False, modele="EXAMPLE-SSD-1T")
    a.dossier("/sys/block/loop0")
    a.ecrire("/proc/cpuinfo", "model name\t: Example CPU 8-Core\n")
    a.ecrire("/proc/sys/vm/swappiness", "60\n")
    a.dossier("/sys/class/net/eno1/device")
    a.ecrire("/sys/class/net/eno1/speed", "1000\n")
    a.dossier("/sys/class/net/vmbr0/bridge")
    if cgroup_v2:
        a.ecrire("/sys/fs/cgroup/cgroup.controllers", "cpu io memory\n")
    if pve:
        a.ecrire(
            "/etc/pve/lxc/101.conf",
            "hostname: ct-web\nmemory: 2048\n\n[snap1]\nhostname: old-name\n",
        )
        a.ecrire(
            "/etc/pve/qemu-server/120.conf",
            "name: vm-demo\nscsi0: local-zfs:vm-120-disk-0,size=32G\n",
        )
    ecrire_compteurs(a, 0)
    return a


class FauxSysteme:
    """Commandes simulées (comptées), horloge et sommeil sans attente."""

    def __init__(
        self,
        sorties=None,
        binaires=(),
        uid=1000,
        temps=(1.0, 1.12),
        interrompre_dormir=None,
        interrompre_lancer=False,
        apres_dormir=None,
        muettes=(),
    ):
        self.sorties = sorties or {}
        self.muettes = set(muettes)
        self.sans_reponse = []
        self.binaires = set(binaires)
        self.uid = uid
        self.temps = list(temps)
        self.interrompre_dormir = interrompre_dormir
        self.interrompre_lancer = interrompre_lancer
        self.apres_dormir = apres_dormir
        self.t = 1000.0
        self.mur = 1790000000.0
        self.appels = []
        self.recoltes = []
        self.delais_recolte = []
        self.arretes = []
        self.continus = []
        self.dormis = []
        self.priorite = 0

    def which(self, nom):
        return "/usr/bin/" + nom if nom in self.binaires else None

    def lancer(self, argv, delai=20):
        self.appels.append(list(argv))
        if self.interrompre_lancer:
            raise KeyboardInterrupt
        if argv[0] not in self.binaires:
            return None, ""
        if tuple(argv) in self.muettes:
            self.sans_reponse.append((list(argv), delai))
            return None, ""
        return self.sorties.get(tuple(argv), (0, ""))

    def demarrer(self, argv, continu=False):
        """Une commande d'arrière-plan : comptée avec les autres, sa sortie
        rendue par `recolter`. `continu` (lecture au fil de l'eau) est
        noté dans `continus`."""
        self.appels.append(list(argv))
        if continu:
            self.continus.append(tuple(argv))
        if argv[0] not in self.binaires:
            return None
        return ("arriere-plan", tuple(argv))

    def recolter(self, proc, argv, delai=20):
        self.recoltes.append(tuple(argv))
        self.delais_recolte.append(delai)
        return self.sorties.get(proc[1], (0, ""))

    def arreter(self, proc):
        self.arretes.append(proc[1])

    def euid(self):
        return self.uid

    def horloge(self):
        return self.t

    def maintenant(self):
        return self.mur

    def dormir(self, secondes):
        self.dormis.append(secondes)
        if self.interrompre_dormir == len(self.dormis):
            raise KeyboardInterrupt
        self.t += secondes
        self.mur += secondes
        if self.apres_dormir:
            self.apres_dormir(len(self.dormis))

    def temps_cpu(self):
        return self.temps.pop(0) if self.temps else 0.0

    def nom_hote(self):
        return "pve-example"

    def noyau(self):
        return "6.8.0-example"

    def page_kib(self):
        return 4.0

    def baisser_priorite(self):
        self.priorite += 1


def lancer_main(test, arbre, args, systeme=None, compteurs=True):
    """main() sur l'arborescence ; rend (code, sortie, erreur, systeme)."""
    systeme = systeme or FauxSysteme()
    if compteurs and systeme.apres_dormir is None:
        systeme.apres_dormir = lambda k: ecrire_compteurs(arbre, k)
    sortie, erreur = io.StringIO(), io.StringIO()
    with mock.patch.object(hpa.os, "nice") as nice:
        code = hpa.main(
            ["--root", arbre.racine] + args,
            systeme=systeme,
            sortie=sortie,
            erreur=erreur,
        )
    test.assertFalse(nice.called)
    return code, sortie.getvalue(), erreur.getvalue(), systeme


def ech(
    cpu=None,
    psi=None,
    disks=None,
    mem=None,
    load=None,
    arc=None,
    net=None,
    swap_in=None,
    swap_out=None,
    guests=None,
):
    """Un échantillon de taux synthétique."""
    return {
        "dt": 10.0,
        "wall": 0.0,
        "cpu": cpu,
        "psi": psi or {},
        "disks": disks or {},
        "net": net or {},
        "arc": arc,
        "mem": mem or {},
        "load": load,
        "swap_in": swap_in,
        "swap_out": swap_out,
        "guests": guests or {},
    }


def cpu(busy=10.0, steal=0.0, iowait=0.0):
    return {
        "busy": busy,
        "user": busy,
        "system": 0.0,
        "iowait": iowait,
        "steal": steal,
    }


def dsk(util, attente=1.0, ops=10.0, kib=100.0):
    return {
        "util": util,
        "r_s": ops,
        "w_s": ops,
        "rkb_s": kib,
        "wkb_s": kib,
        "r_await": attente,
        "w_await": attente,
        "queue": 0.0,
    }


def faits(**kw):
    base = {
        "kernel": "6.8.0-example",
        "pve": "",
        "cpu_model": "Example CPU 8-Core",
        "cores": 8,
        "mem_total_kib": 32 * 1048576,
        "swappiness": "60",
        "governor": "",
        "thp": "",
        "ksm": {"run": None, "shared_mib": None},
        "arc_max_param": None,
        "in_container": False,
        "cgroup_v2": True,
        "root": False,
        "disks": {},
    }
    base.update(kw)
    return base


def info_disque(genre, physique=True):
    return {
        "kind": genre,
        "rotational": genre == "HDD",
        "model": "",
        "scheduler": "mq-deadline",
        "size_bytes": None,
        "smart": "",
        "physical": physique,
    }


class FauxBlocs:
    def __init__(self, types):
        self.types = types

    def info(self, nom):
        genre = self.types.get(nom)
        if genre is None:
            return None
        physique = not nom.startswith(("dm-", "md", "zd"))
        return {"kind": genre, "physical": physique, "rotational": None}


def niveau_cpu(echantillons, **kw):
    conseils = hpa.Conseils()
    _res, verdict = hpa.analyser_cpu(echantillons, faits(**kw), conseils)
    return verdict, conseils


# ----------------------------------------------------------------------- #
# 1-6. Lecteurs
# ----------------------------------------------------------------------- #
class TestLecteurs(unittest.TestCase):
    def test_stat_8_et_10_champs_donnent_les_memes_valeurs(self):
        huit = "cpu  1 2 3 4 5 6 7 8\ncpu0 1\ncpu1 1\ncpu2 1\n"
        dix = "cpu  1 2 3 4 5 6 7 8 9 10\ncpu0 1\ncpu1 1\ncpu2 1\n"
        a, b = hpa.analyser_stat(huit), hpa.analyser_stat(dix)
        self.assertEqual(a, b)
        self.assertEqual(a["n"], 3)
        self.assertEqual(a["steal"], 8)

    def test_stat_courte_completee_de_zeros(self):
        r = hpa.analyser_stat("cpu  1 2 3 4 5 6 7\ncpu0 1\n")
        self.assertEqual(r["steal"], 0)
        self.assertEqual(r["softirq"], 7)

    def test_stat_qui_n_est_pas_linux(self):
        self.assertIsNone(hpa.analyser_stat(""))
        self.assertIsNone(hpa.analyser_stat(None))
        self.assertIsNone(hpa.analyser_stat("intr 1 2 3\ncpu 1 2\n"))

    def test_main_sort_en_2_sans_proc_linux(self):
        a = Arbre(self)
        a.ecrire("/proc/stat", "not a stat file\n")
        code, sortie, erreur, systeme = lancer_main(
            self, a, ["--duration", "5"], compteurs=False
        )
        self.assertEqual(code, 2)
        self.assertIn("not Linux /proc", erreur)
        self.assertEqual(sortie, "")
        self.assertEqual(systeme.appels, [])

    def test_pression_some_et_full(self):
        r = hpa.analyser_pression(
            "some avg10=1.50 avg60=2.00 avg300=3.00 total=1234\n"
            "full avg10=0.10 avg60=0.20 avg300=0.30 total=99\n"
        )
        self.assertEqual(r["some"]["total"], 1234)
        self.assertEqual(r["full"]["avg60"], 0.20)

    def test_pression_some_seul(self):
        r = hpa.analyser_pression("some avg10=0.00 avg60=0.00 avg300=0.00 total=5\n")
        self.assertEqual(list(r), ["some"])

    def test_pression_absente_ou_illisible(self):
        self.assertIsNone(hpa.analyser_pression(None))
        a = Arbre(self)
        self.assertIsNone(hpa.lire(a.racine, "/proc/pressure/io"))
        with mock.patch("builtins.open", side_effect=OSError(95, "nope")):
            self.assertIsNone(hpa.lire("", "/proc/pressure/io"))

    def test_main_note_psi_indisponible(self):
        a = hote_complet(self)
        shutil.rmtree(a.chemin("/proc/pressure"))
        code, sortie, _err, _s = lancer_main(
            self, a, ["--duration", "10", "--interval", "10", "--json"]
        )
        self.assertEqual(code, 0)
        donnees = json.loads(sortie)
        self.assertTrue(any("PSI unavailable" in n for n in donnees["notes"]))
        self.assertIsNone(donnees["cpu"]["psi_some_avg"])

    def test_diskstats_14_18_20_champs_et_classement(self):
        a = Arbre(self)
        a.disque("sda", rotatif=True)
        a.partition("sda", "sda1")
        a.disque("nvme0n1", rotatif=False)
        a.partition("nvme0n1", "nvme0n1p3")
        a.disque("nvme0c0n1", rotatif=False)
        a.dossier("/sys/block/loop0")
        a.disque("dm-0", physique=False)
        a.disque("md0", physique=False)
        a.disque("zd0", physique=False)
        a.disque("vda", rotatif=True)
        v = list(range(1, 12))
        texte = "".join(
            ligne_disque(nom, v, champs)
            for nom, champs in (
                ("sda", 14),
                ("sda1", 14),
                ("nvme0n1", 18),
                ("nvme0n1p3", 20),
                ("nvme0c0n1", 20),
                ("loop0", 14),
                ("dm-0", 14),
                ("md0", 14),
                ("zd0", 14),
                ("vda", 20),
            )
        )
        lus = hpa.analyser_diskstats(texte)
        self.assertEqual(lus["sda"]["reads"], 1)
        self.assertEqual(lus["sda"]["weighted_ms"], 11)
        self.assertEqual(lus["nvme0n1p3"]["io_ms"], 10)
        blocs = hpa.Blocs(a.racine)
        gardes = sorted(n for n in lus if blocs.info(n) is not None)
        self.assertEqual(gardes, ["dm-0", "md0", "nvme0n1", "sda", "vda", "zd0"])
        physiques = sorted(n for n in gardes if blocs.info(n)["physical"])
        self.assertEqual(physiques, ["nvme0n1", "sda", "vda"])
        self.assertEqual(blocs.info("vda")["kind"], "virtual")
        for nom in ("dm-0", "md0", "zd0"):
            self.assertEqual(blocs.info(nom)["kind"], "virtual")
            self.assertFalse(blocs.info(nom)["physical"])

    def test_diskstats_ligne_trop_courte_ignoree(self):
        self.assertEqual(hpa.analyser_diskstats("8 0 sda 1 2 3\n"), {})

    def test_rotational_donne_le_type(self):
        a = Arbre(self)
        a.disque("sda", rotatif=True)
        a.disque("sdb", rotatif=False)
        a.disque("sdc", rotatif=None)
        a.disque("nvme0n1", rotatif=False)
        blocs = hpa.Blocs(a.racine)
        self.assertEqual(blocs.info("sda")["kind"], "HDD")
        self.assertEqual(blocs.info("sdb")["kind"], "SSD")
        self.assertEqual(blocs.info("sdc")["kind"], "?")
        self.assertEqual(blocs.info("nvme0n1")["kind"], "NVMe")

    def test_meminfo_vmstat_net_loadavg_arcstats(self):
        mem = hpa.analyser_meminfo(
            "MemTotal:  100 kB\nbizarre\nHugePages_Total:   0\nX: abc kB\n"
        )
        self.assertEqual(mem, {"MemTotal": 100, "HugePages_Total": 0})
        self.assertEqual(
            hpa.analyser_vmstat("pgfault 1\npswpin 7\npswpout 9\n"),
            {"pswpin": 7, "pswpout": 9},
        )
        net = hpa.analyser_net_dev(
            "Inter-|\n face |\n    lo: 1 1 0 0 0 0 0 0 1 1 0 0 0 0 0 0\n"
            "  eno1: 100 1 2 3 0 0 0 0 200 1 4 5 0 0 0 0\n"
        )
        self.assertEqual(net, {"eno1": (100, 200, 6, 8)})
        self.assertEqual(hpa.analyser_loadavg("1.25 1 1 1/2 3\n"), 1.25)
        self.assertIsNone(hpa.analyser_loadavg(""))
        arc = hpa.analyser_arcstats(
            "13 1 0x01 1 2 3 4\nname type data\nhits 4 10\nmisses 4 2\n"
        )
        self.assertEqual(arc, {"hits": 10, "misses": 2})
        self.assertIsNone(hpa.analyser_arcstats(None))

    def test_interfaces_vitesse_et_genre(self):
        a = Arbre(self)
        a.dossier("/sys/class/net/eno1/device")
        a.ecrire("/sys/class/net/eno1/speed", "1000\n")
        a.dossier("/sys/class/net/eno2/device")
        a.ecrire("/sys/class/net/eno2/speed", "-1\n")
        a.dossier("/sys/class/net/vmbr0/bridge")
        self.assertEqual(hpa.vitesse_lien(a.racine, "eno1"), 1000)
        self.assertIsNone(hpa.vitesse_lien(a.racine, "eno2"))
        self.assertIsNone(hpa.vitesse_lien(a.racine, "eno3"))
        self.assertEqual(hpa.genre_interface(a.racine, "eno1"), "physical")
        self.assertEqual(hpa.genre_interface(a.racine, "vmbr0"), "bridge")
        for nom in ("tap120i0", "veth101i0", "fwbr120i0", "fwpr1", "fwln1"):
            self.assertEqual(hpa.genre_interface(a.racine, nom), "guest")


# ----------------------------------------------------------------------- #
# 7-12. Taux
# ----------------------------------------------------------------------- #
def instant(t, **kw):
    base = {
        "t": t,
        "wall": t,
        "cpu": None,
        "psi": {},
        "disks": {},
        "mem": {},
        "swap": {},
        "net": {},
        "arc": None,
        "load": None,
        "guests": {},
    }
    base.update(kw)
    return base


def stat(*ticks):
    r = dict(zip(hpa.CHAMPS_CPU, list(ticks) + [0] * (8 - len(ticks))))
    r["n"] = 2
    return r


def compteurs_disque(reads, rd_ms, writes, wr_ms, io_ms, secteurs=0):
    return {
        "reads": reads,
        "rd_sectors": secteurs,
        "rd_ms": rd_ms,
        "writes": writes,
        "wr_sectors": secteurs,
        "wr_ms": wr_ms,
        "io_ms": io_ms,
        "weighted_ms": 0,
    }


class TestTaux(unittest.TestCase):
    def test_cpu_occupe_et_iowait(self):
        a = instant(0, cpu=stat(1000, 0, 500, 8000, 100))
        b = instant(10, cpu=stat(1400, 0, 600, 8400, 200, 0, 0, 0))
        r = hpa.taux(a, b)
        self.assertAlmostEqual(r["cpu"]["busy"], 50.0, places=3)
        self.assertAlmostEqual(r["cpu"]["iowait"], 10.0, places=3)

    def test_cpu_figee_ne_donne_pas_100(self):
        a = instant(0, cpu=stat(1000, 0, 500, 8000, 100))
        b = instant(10, cpu=stat(1000, 0, 500, 8000, 100))
        self.assertIsNone(hpa.taux(a, b)["cpu"])

    def test_vol_calcule(self):
        a = instant(0, cpu=stat(0, 0, 0, 0, 0, 0, 0, 0))
        b = instant(10, cpu=stat(50, 0, 0, 40, 0, 0, 0, 10))
        self.assertAlmostEqual(hpa.taux(a, b)["cpu"]["steal"], 10.0)

    def test_disque_util_et_attentes(self):
        a = instant(0, disks={"sda": compteurs_disque(0, 0, 0, 0, 0, 0)})
        b = instant(
            10,
            disks={"sda": compteurs_disque(100, 2000, 100, 4000, 8000, 2048)},
        )
        d = hpa.taux(a, b)["disks"]["sda"]
        self.assertAlmostEqual(d["util"], 80.0)
        self.assertAlmostEqual(d["r_await"], 20.0)
        self.assertAlmostEqual(d["w_await"], 40.0)
        self.assertAlmostEqual(d["rkb_s"], 2048 / 2.0 / 10)

    def test_sans_lecture_pas_d_attente(self):
        a = instant(0, disks={"sda": compteurs_disque(0, 0, 0, 0, 0)})
        b = instant(10, disks={"sda": compteurs_disque(0, 0, 10, 50, 100)})
        self.assertIsNone(hpa.taux(a, b)["disks"]["sda"]["r_await"])

    def test_psi_et_bornes(self):
        def psi(total):
            return {"io": {"some": {"total": total}, "full": {"total": 0}}}

        r = hpa.taux(instant(0, psi=psi(0)), instant(10, psi=psi(2000000)))
        self.assertAlmostEqual(r["psi"]["io"]["some"], 20.0)
        r = hpa.taux(instant(0, psi=psi(0)), instant(10, psi=psi(99 * 10**6)))
        self.assertEqual(r["psi"]["io"]["some"], 100.0)

    def test_compteur_qui_recule_retire_l_element(self):
        a = instant(
            0,
            disks={"sda": compteurs_disque(500, 0, 0, 0, 900)},
            net={"tap120i0": (5000, 5000, 0, 0), "eno1": (0, 0, 0, 0)},
            guests={
                "101": {
                    "cpu_usec": 9000000,
                    "io_rbytes": 0,
                    "io_wbytes": 0,
                    "io_some_us": None,
                },
            },
        )
        b = instant(
            10,
            disks={"sda": compteurs_disque(10, 0, 0, 0, 10)},
            net={"tap120i0": (100, 100, 0, 0), "eno1": (1024, 0, 0, 0)},
            guests={
                "101": {
                    "cpu_usec": 1000,
                    "io_rbytes": 0,
                    "io_wbytes": 0,
                    "io_some_us": None,
                },
            },
        )
        r = hpa.taux(a, b)
        self.assertEqual(r["disks"], {})
        self.assertEqual(list(r["net"]), ["eno1"])
        self.assertEqual(r["guests"], {})

    def test_arc(self):
        a = instant(0, arc={"hits": 9000, "misses": 1000, "size": 1})
        b = instant(
            10,
            arc={
                "hits": 9900,
                "misses": 1100,
                "size": 5,
                "c_max": 8,
                "memory_throttle_count": 2,
            },
        )
        r = hpa.taux(a, b)["arc"]
        self.assertAlmostEqual(r["hit"], 90.0)
        self.assertEqual(r["size"], 5)
        self.assertEqual(r["throttle"], 2)
        self.assertIsNone(r["l2_hit"])
        immobile = hpa.taux(a, instant(10, arc=dict(a["arc"])))["arc"]
        self.assertIsNone(immobile["hit"])
        l2 = hpa.taux(
            instant(0, arc={"l2_hits": 10, "l2_misses": 10}),
            instant(10, arc={"l2_hits": 40, "l2_misses": 20}),
        )["arc"]
        self.assertAlmostEqual(l2["l2_hit"], 75.0)

    def test_swap_en_kio_par_seconde(self):
        a = instant(0, swap={"pswpin": 0, "pswpout": 100})
        b = instant(10, swap={"pswpin": 250, "pswpout": 600})
        r = hpa.taux(a, b, page_kib=4.0)
        self.assertAlmostEqual(r["swap_in"], 100.0)
        self.assertAlmostEqual(r["swap_out"], 200.0)

    def test_invite(self):
        commun = {"io_rbytes": 0, "io_wbytes": 0, "mem": 7, "mem_max": None}
        a = instant(0, guests={"101": dict(commun, cpu_usec=0, io_some_us=0)})
        b = instant(
            10,
            guests={
                "101": dict(
                    commun,
                    cpu_usec=5000000,
                    io_some_us=1000000,
                    io_rbytes=1024,
                    io_wbytes=1024,
                )
            },
        )
        g = hpa.taux(a, b)["guests"]["101"]
        self.assertAlmostEqual(g["cpu"], 50.0)
        self.assertAlmostEqual(g["io"], 204.8)
        self.assertAlmostEqual(g["io_some"], 10.0)


# ----------------------------------------------------------------------- #
# 13. Centiles et moyennes
# ----------------------------------------------------------------------- #
class TestCentiles(unittest.TestCase):
    def test_rang_le_plus_proche(self):
        vingt = list(range(1, 21))
        self.assertEqual(hpa.pct(vingt, 95), 19)
        self.assertEqual(hpa.pct(vingt, 5), 1)
        self.assertEqual(hpa.pct(list(range(1, 41)), 95), 38)
        self.assertEqual(hpa.pct([None, 3, None, 1], 100), 3)
        self.assertIsNone(hpa.pct([], 95))
        self.assertIsNone(hpa.pct([None], 95))

    def test_moyenne_ignore_none(self):
        self.assertEqual(hpa.avg([None, 2, 4]), 3)
        self.assertIsNone(hpa.avg([None]))


# ----------------------------------------------------------------------- #
# 14-18. Verdicts
# ----------------------------------------------------------------------- #
def psi_cpu(some):
    return {"cpu": {"some": some}}


class TestVerdictCpu(unittest.TestCase):
    def test_seuils_psi(self):
        for some, attendu in ((9.9, "ok"), (10, "watch"), (25, "limiting")):
            with self.subTest(some=some):
                v, _c = niveau_cpu([ech(cpu=cpu(), psi=psi_cpu(some))])
                self.assertEqual(v["level"], attendu)

    def test_occupation_p95(self):
        v, _c = niveau_cpu([ech(cpu=cpu(busy=90), psi=psi_cpu(0))])
        self.assertEqual(v["level"], "watch")

    def test_vol(self):
        v, c = niveau_cpu([ech(cpu=cpu(steal=5), psi=psi_cpu(0))])
        self.assertEqual(v["level"], "limiting")
        self.assertEqual([x["id"] for x in c.liste], ["steal"])

    def test_gouverneur(self):
        _v, c = niveau_cpu([ech(cpu=cpu(), psi=psi_cpu(12))], governor="powersave")
        self.assertIn("governor", [x["id"] for x in c.liste])
        _v, c = niveau_cpu([ech(cpu=cpu(), psi=psi_cpu(0))], governor="powersave")
        self.assertEqual(c.liste, [])

    def test_charge_sans_psi(self):
        v, _c = niveau_cpu([ech(cpu=cpu(), load=12.0)], cores=8)
        self.assertEqual(v["level"], "watch")
        self.assertIn("load", v["reason"])
        v, _c = niveau_cpu([ech(cpu=cpu(), load=20.0)], cores=8)
        self.assertEqual(v["level"], "limiting")
        v, _c = niveau_cpu([ech(cpu=cpu(), load=20.0, psi=psi_cpu(0))], cores=8)
        self.assertEqual(v["level"], "watch")


def mem(dispo=16 * 1048576, swap_libre=8 * 1048576):
    m = {
        "MemTotal": 32 * 1048576,
        "SwapTotal": 8 * 1048576,
        "SwapFree": swap_libre,
    }
    if dispo is not None:
        m["MemAvailable"] = dispo
    return m


def niveau_memoire(echantillons, **kw):
    conseils = hpa.Conseils()
    res, verdict = hpa.analyser_memoire(echantillons, faits(**kw), conseils)
    return res, verdict, conseils


class TestVerdictMemoire(unittest.TestCase):
    def test_seuils(self):
        for some, attendu in ((1.9, "ok"), (2, "watch"), (10, "limiting")):
            with self.subTest(some=some):
                _r, v, _c = niveau_memoire(
                    [ech(mem=mem(), psi={"memory": {"some": some}})]
                )
                self.assertEqual(v["level"], attendu)

    def test_disponible_minimal(self):
        _r, v, _c = niveau_memoire([ech(mem=mem(dispo=1048576))])
        self.assertEqual(v["level"], "watch")

    def test_memavailable_absent_partout(self):
        r, v, _c = niveau_memoire([ech(mem=mem(dispo=None))] * 3)
        self.assertIsNone(r["available_min_kib"])
        self.assertEqual(v["level"], "ok")

    def test_swappiness(self):
        swap = mem(swap_libre=8 * 1048576 - 600 * 1024)
        _r, _v, c = niveau_memoire([ech(mem=swap)], swappiness="60")
        conseil = [x for x in c.liste if x["id"] == "swappiness"]
        self.assertEqual(len(conseil), 1)
        self.assertTrue(any("vm.swappiness=10" in x for x in conseil[0]["commands"]))
        _r, _v, c = niveau_memoire([ech(mem=swap)], swappiness="10")
        self.assertEqual(c.liste, [])

    def test_echange_actif(self):
        _r, v, _c = niveau_memoire([ech(mem=mem(), swap_in=200.0, swap_out=100.0)])
        self.assertEqual(v["level"], "watch")


SWAPS_ZRAM = (
    "Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n"
    "/dev/zram0                              partition\t8388604\t\t"
    "614400\t\t100\n"
)
SWAPS_DISQUE = (
    "Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n"
    "/swap/fichier\\040exemple                 file\t\t8388604\t\t"
    "614400\t\t-2\n"
)


class TestSwappinessZramEtSysctl(unittest.TestCase):
    """Le conseil de swappiness suit le genre de swap et nomme le fichier
    qui fixe la valeur au démarrage. Les fichiers sont inventés."""

    SWAP = mem(swap_libre=8 * 1048576 - 600 * 1024)

    def conseil(self, **kw):
        _r, _v, c = niveau_memoire([ech(mem=self.SWAP)], **kw)
        return [x for x in c.liste if x["id"] == "swappiness"]

    def test_lire_swaps(self):
        self.assertEqual(
            hpa.lire_swaps(SWAPS_ZRAM),
            [{"path": "/dev/zram0", "type": "zram"}],
        )
        self.assertEqual(
            hpa.lire_swaps(SWAPS_DISQUE),
            [{"path": "/swap/fichier\\040exemple", "type": "file"}],
        )
        self.assertEqual(hpa.lire_swaps(None), [])
        self.assertEqual(hpa.lire_swaps("Filename Type\n/dev/sdz1 x\n"), [])

    def test_valeur_sysctl(self):
        texte = (
            "# vm.swappiness = 1\n; autre\n-vm/swappiness = 30\n"
            "vm.swappiness_bis = 2\nvm.swappiness=40\nsans_egal\n"
        )
        self.assertEqual(hpa.valeur_sysctl(texte, "vm.swappiness"), "40")
        self.assertIsNone(hpa.valeur_sysctl("", "vm.swappiness"))
        self.assertIsNone(hpa.valeur_sysctl(None, "vm.swappiness"))

    def test_le_dernier_nom_par_ordre_lexical_l_emporte(self):
        a = Arbre(self)
        a.ecrire("/etc/sysctl.d/90-swappiness.conf", "vm.swappiness = 10\n")
        a.ecrire("/etc/sysctl.d/99-zz-swap.conf", "vm.swappiness = 100\n")
        a.ecrire("/usr/lib/sysctl.d/50-exemple.conf", "vm.swappiness = 60\n")
        self.assertEqual(
            hpa.source_sysctl(a.racine, "vm.swappiness"),
            {"path": "/etc/sysctl.d/99-zz-swap.conf", "value": "100"},
        )

    def test_etc_masque_le_meme_nom_ailleurs(self):
        a = Arbre(self)
        a.ecrire("/etc/sysctl.d/70-exemple.conf", "kernel.exemple = 1\n")
        a.ecrire("/usr/lib/sysctl.d/70-exemple.conf", "vm.swappiness = 5\n")
        self.assertIsNone(hpa.source_sysctl(a.racine, "vm.swappiness"))

    def test_sysctl_conf_relie_compte_a_son_nom(self):
        a = Arbre(self)
        a.ecrire("/etc/sysctl.conf", "vm.swappiness = 20\n")
        a.lien("/etc/sysctl.d/99-sysctl.conf", "../sysctl.conf")
        a.ecrire("/etc/sysctl.d/99-zz-swap.conf", "vm.swappiness = 100\n")
        self.assertEqual(
            hpa.source_sysctl(a.racine, "vm.swappiness")["path"],
            "/etc/sysctl.d/99-zz-swap.conf",
        )

    def test_sans_systemd_sysctl_conf_seul_se_lit_en_dernier(self):
        a = Arbre(self)
        a.ecrire("/etc/sysctl.conf", "vm.swappiness = 20\n")
        a.ecrire("/etc/sysctl.d/99-zz-swap.conf", "vm.swappiness = 100\n")
        self.assertEqual(
            hpa.source_sysctl(a.racine, "vm.swappiness"),
            {"path": "/etc/sysctl.conf", "value": "20"},
        )
        self.assertIsNone(hpa.sysctl_hors_demarrage(a.racine, "vm.swappiness"))

    def test_systemd_sysctl_ne_lit_pas_sysctl_conf_seul(self):
        """systemd-sysctl applique sysctl.d sans /etc/sysctl.conf : le
        fichier non relié reste hors démarrage, lu par sysctl --system."""
        for binaire in hpa.BINAIRES_SYSTEMD_SYSCTL:
            with self.subTest(binaire=binaire):
                a = Arbre(self)
                a.ecrire(binaire, "")
                a.ecrire("/etc/sysctl.conf", "vm.swappiness = 30\n")
                a.ecrire("/etc/sysctl.d/90-x.conf", "vm.swappiness = 60\n")
                self.assertEqual(
                    hpa.source_sysctl(a.racine, "vm.swappiness"),
                    {"path": "/etc/sysctl.d/90-x.conf", "value": "60"},
                )
                self.assertEqual(
                    hpa.sysctl_hors_demarrage(a.racine, "vm.swappiness"),
                    {"path": "/etc/sysctl.conf", "value": "30"},
                )

    def test_systemd_sysctl_conf_relie_n_est_pas_hors_demarrage(self):
        a = Arbre(self)
        a.ecrire("/usr/lib/systemd/systemd-sysctl", "")
        a.ecrire("/etc/sysctl.conf", "vm.swappiness = 20\n")
        a.lien("/etc/sysctl.d/99-sysctl.conf", "../sysctl.conf")
        self.assertEqual(
            hpa.source_sysctl(a.racine, "vm.swappiness"),
            {"path": "/etc/sysctl.conf", "value": "20"},
        )
        self.assertIsNone(hpa.sysctl_hors_demarrage(a.racine, "vm.swappiness"))

    def test_un_lien_est_suivi_jusqu_au_fichier_reel(self):
        a = Arbre(self)
        a.ecrire("/etc/exemple/swap.conf", "vm.swappiness = 30\n")
        a.lien("/etc/sysctl.d/80-swap.conf", "../exemple/swap.conf")
        self.assertEqual(
            hpa.source_sysctl(a.racine, "vm.swappiness")["path"],
            "/etc/exemple/swap.conf",
        )

    def test_zram_ne_conseille_jamais_10(self):
        conseil = self.conseil(
            swappiness="10", swaps=[{"path": "/dev/zram0", "type": "zram"}]
        )
        self.assertEqual(len(conseil), 1)
        self.assertEqual(conseil[0]["priority"], "low")
        self.assertIn("sysctl -w vm.swappiness=100", conseil[0]["commands"])
        self.assertFalse(
            any(
                "swappiness=10\n" in x or x.endswith("=10")
                for x in conseil[0]["commands"]
            )
        )
        self.assertIn("Swap memory", conseil[0]["text"])

    def test_zram_a_60_ou_plus_rien_a_dire(self):
        for valeur in ("60", "100", "150"):
            with self.subTest(valeur=valeur):
                self.assertEqual(
                    self.conseil(
                        swappiness=valeur,
                        swaps=[{"path": "/dev/zram0", "type": "zram"}],
                    ),
                    [],
                )

    def test_zram_et_disque_suivent_la_zram(self):
        """Comme le menu Swap memory : une zram active suffit."""
        swaps = [
            {"path": "/dev/zram0", "type": "zram"},
            {"path": "/dev/sdz2", "type": "partition"},
        ]
        self.assertEqual(self.conseil(swappiness="60", swaps=swaps), [])

    def test_disque_sans_fichier_cree_99_zz(self):
        conseil = self.conseil(
            swappiness="60", swaps=[{"path": "/dev/sdz2", "type": "partition"}]
        )
        self.assertEqual(conseil[0]["priority"], "medium")
        self.assertEqual(
            conseil[0]["commands"],
            [
                "sysctl -w vm.swappiness=10",
                "echo 'vm.swappiness = 10' > /etc/sysctl.d/99-zz-swap.conf",
            ],
        )
        self.assertIn("No sysctl file sets it at boot", conseil[0]["text"])

    def test_disque_modifie_le_fichier_de_etc_qui_la_fixe(self):
        source = {"path": "/etc/sysctl.d/80-exemple.conf", "value": "60"}
        conseil = self.conseil(swappiness="60", swappiness_source=source)
        self.assertIn("/etc/sysctl.d/80-exemple.conf (60)", conseil[0]["text"])
        derniere = conseil[0]["commands"][-1]
        self.assertTrue(derniere.startswith("sed -i -E "))
        self.assertTrue(derniere.endswith(" /etc/sysctl.d/80-exemple.conf"))
        self.assertIn("/\\110/", derniere)

    def test_sed_garde_le_tiret_et_les_espaces(self):
        """sed réel sur un fichier d'exemple : « - vm.swappiness » compte
        comme valeur_sysctl le lit, le « - » et l'espacement restent."""
        if not shutil.which("sed"):
            self.skipTest("sed absent")
        a = Arbre(self)
        a.ecrire(
            "/etc/sysctl.d/80-a.conf",
            "- vm.swappiness = 60\n# vm.swappiness = 1\n"
            "vm.swappiness_bis = 2\n  vm/swappiness=60\n",
        )
        fichier = a.racine + "/etc/sysctl.d/80-a.conf"
        subprocess.run(hpa.sed_swappiness(10, fichier), shell=True, check=True)
        with open(fichier, encoding="utf-8") as f:
            texte = f.read()
        self.assertEqual(
            texte,
            "- vm.swappiness = 10\n# vm.swappiness = 1\n"
            "vm.swappiness_bis = 2\n  vm/swappiness=10\n",
        )
        self.assertEqual(hpa.valeur_sysctl(texte, "vm.swappiness"), "10")

    def test_sysctl_conf_hors_demarrage_modifie_aussi(self):
        source = {"path": "/etc/sysctl.d/90-x.conf", "value": "60"}
        hors = {"path": "/etc/sysctl.conf", "value": "30"}
        conseil = self.conseil(
            swappiness="60",
            swappiness_source=source,
            swappiness_outside_boot=hors,
        )
        self.assertIn("/etc/sysctl.d/90-x.conf (60)", conseil[0]["text"])
        self.assertIn("only sysctl --system reads it", conseil[0]["text"])
        commandes = conseil[0]["commands"]
        self.assertEqual(len(commandes), 3)
        self.assertTrue(commandes[1].endswith(" /etc/sysctl.d/90-x.conf"))
        self.assertTrue(commandes[2].endswith(" /etc/sysctl.conf"))

    def test_fichier_hors_de_etc_jamais_modifie(self):
        source = {"path": "/usr/lib/sysctl.d/50-exemple.conf", "value": "60"}
        conseil = self.conseil(swappiness="60", swappiness_source=source)
        self.assertIn("50-exemple.conf", conseil[0]["text"])
        self.assertTrue(
            conseil[0]["commands"][-1].endswith("/etc/sysctl.d/99-zz-swap.conf")
        )

    def test_faits_hote_lit_swaps_et_source(self):
        a = hote_complet(self)
        a.ecrire("/proc/swaps", SWAPS_ZRAM)
        a.ecrire("/etc/sysctl.d/99-zz-swap.conf", "vm.swappiness = 100\n")
        faits_lus = hpa.faits_hote(a.racine, FauxSysteme(), hpa.Blocs(a.racine))
        self.assertEqual(faits_lus["swaps"][0]["type"], "zram")
        self.assertEqual(
            faits_lus["swappiness_source"]["path"],
            "/etc/sysctl.d/99-zz-swap.conf",
        )


def arc_ech(c_max_gib, hit, dispo_gib=16):
    return ech(
        mem=mem(dispo=dispo_gib * 1048576),
        arc={
            "hit": hit,
            "size": 4 * GIB,
            "c_max": c_max_gib * GIB,
            "c_min": GIB,
            "throttle": 0,
            "l2_hit": None,
        },
    )


class TestArc(unittest.TestCase):
    def conseils(self, echantillons, niveau):
        c = hpa.Conseils()
        memoire, _v = hpa.analyser_memoire(echantillons, faits(), c)
        c.liste = []
        with (
            mock.patch.object(hpa.subprocess, "run") as run,
            mock.patch("builtins.open") as ouvrir,
        ):
            hpa.analyser_arc(echantillons, memoire, niveau, c)
        self.assertFalse(run.called)
        self.assertFalse(ouvrir.called)
        return c.liste

    def test_baisse_quand_la_memoire_est_tendue(self):
        liste = self.conseils([arc_ech(20, 95)], "watch")
        self.assertEqual([x["id"] for x in liste], ["arc_max_lower"])
        self.assertIn("8 GiB", liste[0]["text"])
        commandes = " ".join(liste[0]["commands"])
        self.assertIn(str(8 * GIB), commandes)
        self.assertIn("zfs_arc_max", commandes)
        self.assertIn("/etc/modprobe.d", commandes)

    def test_hausse_quand_le_cache_rate(self):
        liste = self.conseils([arc_ech(8, 80)], "ok")
        self.assertEqual([x["id"] for x in liste], ["arc_max_raise"])
        self.assertIn("16 GiB", liste[0]["text"])

    def test_pas_de_hausse_sans_marge(self):
        self.assertEqual(self.conseils([arc_ech(15, 80)], "ok"), [])


def disques_juges(types, echantillons, faits_disques=None):
    c = hpa.Conseils()
    res = hpa.analyser_disques(
        echantillons,
        faits(disks=faits_disques or {}),
        FauxBlocs(types),
        c,
    )
    return res, c


class TestVerdictDisques(unittest.TestCase):
    def niveau(self, genre, util, attente, ops=10.0):
        res, _c = disques_juges(
            {"sdx": genre}, [ech(disks={"sdx": dsk(util, attente, ops)})]
        )
        return res["sdx"]["level"]

    def test_rotatif(self):
        self.assertEqual(self.niveau("HDD", 92, 1), "limiting")
        self.assertEqual(self.niveau("HDD", 65, 30), "limiting")
        self.assertEqual(self.niveau("HDD", 65, 10), "watch")
        self.assertEqual(self.niveau("HDD", 10, 30), "watch")
        self.assertEqual(self.niveau("HDD", 10, 10), "ok")

    def test_ssd_jugee_sur_l_attente(self):
        self.assertEqual(self.niveau("SSD", 95, 1), "ok")
        self.assertEqual(self.niveau("NVMe", 99, 1), "ok")
        self.assertEqual(self.niveau("SSD", 10, 6), "watch")

    def test_type_inconnu_au_seuil_des_rotatifs(self):
        self.assertEqual(hpa.juger_disque("?", 0, 10, 0), "ok")
        self.assertEqual(hpa.juger_disque("?", 0, 30, 0), "watch")
        self.assertEqual(hpa.juger_disque("?", 99, 1, 1), "ok")

    def test_attentes_sans_activite_ignorees(self):
        self.assertEqual(self.niveau("HDD", 10, 300, ops=0.2), "ok")

    def test_virtuel_jamais_juge_et_cache_s_il_dort(self):
        res, _c = disques_juges(
            {"zd0": "virtual", "dm-0": "virtual"},
            [ech(disks={"zd0": dsk(0.5), "dm-0": dsk(50)})],
        )
        self.assertNotIn("zd0", res)
        self.assertIsNone(res["dm-0"]["level"])

    def test_pression_de_l_hote(self):
        for psi, attendu in (
            ({"some": 15, "full": 0}, "limiting"),
            ({"some": 0, "full": 5}, "limiting"),
            ({"some": 6, "full": 0}, "watch"),
        ):
            with self.subTest(psi=psi):
                io_psi = hpa.analyser_io_psi([ech(psi={"io": psi})])
                v = hpa.verdict_disques({}, io_psi)
                self.assertEqual(v["level"], attendu)

    def test_smart_et_ordonnanceur(self):
        defaillant = dict(info_disque("HDD"), smart="FAILED")
        ssd = dict(info_disque("SSD"), scheduler="bfq")
        _res, c = disques_juges({}, [], {"sda": defaillant, "sdb": ssd})
        ids = {x["id"]: x for x in c.liste}
        self.assertEqual(ids["smart_failed"]["priority"], "high")
        self.assertEqual(ids["scheduler"]["priority"], "low")


class TestVerdictReseau(unittest.TestCase):
    def setUp(self):
        self.a = Arbre(self)
        self.a.dossier("/sys/class/net/eno1/device")
        self.a.ecrire("/sys/class/net/eno1/speed", "1000\n")
        self.a.dossier("/sys/class/net/eno2/device")
        self.a.ecrire("/sys/class/net/eno2/speed", "-1\n")

    def juger(self, net):
        return hpa.analyser_reseau([ech(net=net)], self.a.racine)

    def lien(self, pct, erreurs=0):
        kib = pct / 100.0 * 1000 * 1e6 / 8 / 1024
        return {
            "rx_kib_s": kib,
            "tx_kib_s": 0.0,
            "errors": erreurs,
            "drops": 0,
        }

    def test_utilisation_du_lien(self):
        res, v = self.juger({"eno1": self.lien(95)})
        self.assertEqual(res["eno1"]["level"], "limiting")
        self.assertEqual(v["level"], "limiting")
        res, v = self.juger({"eno1": self.lien(75)})
        self.assertEqual(v["level"], "watch")

    def test_vitesse_inconnue(self):
        res, v = self.juger({"eno2": self.lien(95)})
        self.assertIsNone(res["eno2"]["speed_mbps"])
        self.assertEqual(v["level"], "ok")

    def test_erreurs(self):
        _res, v = self.juger({"eno1": self.lien(1, erreurs=3)})
        self.assertEqual(v["level"], "watch")

    def test_interface_oisive_cachee_et_invites_groupees(self):
        oisive = {"rx_kib_s": 0.1, "tx_kib_s": 0.1, "errors": 0, "drops": 0}
        tap = {"rx_kib_s": 50.0, "tx_kib_s": 5.0, "errors": 0, "drops": 0}
        res, _v = self.juger({"eno1": oisive, "tap120i0": tap, "veth101i0": tap})
        self.assertEqual(list(res), [hpa.GROUPE_INVITES])
        self.assertAlmostEqual(res[hpa.GROUPE_INVITES]["rx_kib_s_avg"], 100.0)


# ----------------------------------------------------------------------- #
# 19-22. « Des SSD ? »
# ----------------------------------------------------------------------- #
def ligne(genre, util, niveau, kib=100.0):
    return {
        "kind": genre,
        "util_avg": util,
        "util_p95": util,
        "util_max": util,
        "r_s_avg": 1.0,
        "w_s_avg": 1.0,
        "rkb_s_avg": kib,
        "wkb_s_avg": kib,
        "r_await_p95": 30.0,
        "w_await_p95": 30.0,
        "level": niveau,
    }


def pool(donnees, medias, special=()):
    return {
        "data_disks": list(donnees),
        "media": list(medias),
        "special_disks": list(special),
        "log_disks": [],
        "has_log": False,
        "has_special": bool(special),
        "scrub": "",
        "health": "ONLINE",
        "cap_pct": 40,
        "frag_pct": 10,
        "ashift": "12",
        "latency_ms": {},
    }


class TestReponseSsd(unittest.TestCase):
    def test_disque_rotatif_sature(self):
        zfs = {"pools": {"tank": pool(["sda"], ["HDD"])}}
        r = hpa.reponse_ssd(
            faits(disks={"sda": info_disque("HDD")}),
            {"sda": ligne("HDD", 92, "limiting")},
            zfs,
            {"some_avg": 20, "full_avg": 6},
            [],
        )
        self.assertEqual(r["answer"], "yes")
        etapes = " ".join(r["steps"])
        self.assertIn("special", etapes)
        self.assertIn("SLOG", etapes)
        self.assertIn("ARC", etapes)

    def test_rotatif_calme(self):
        r = hpa.reponse_ssd(
            faits(disks={"sda": info_disque("HDD")}),
            {"sda": ligne("HDD", 20, "ok")},
            None,
            {"some_avg": 1, "full_avg": 0},
            [],
        )
        self.assertEqual(r["answer"], "no")
        self.assertIn("cold cache", r["reason"])

    def test_rotatif_oisif_pools_illisibles(self):
        """Pools non lus alors que ZFS est chargé : la raison ne prétend
        pas que le disque n'appartient à aucun pool."""
        disques = {"sda": ligne("HDD", 1, "ok")}
        inconnu = hpa.reponse_ssd(
            faits(disks={"sda": info_disque("HDD")}, zfs_loaded=True),
            disques,
            None,
            {"some_avg": 0, "full_avg": 0},
            [],
        )
        self.assertEqual(inconnu["answer"], "not_applicable")
        self.assertIn("unknown", inconnu["reason"])
        self.assertNotIn("belong to no ZFS pool", inconnu["reason"])
        sans_zfs = hpa.reponse_ssd(
            faits(disks={"sda": info_disque("HDD")}, zfs_loaded=False),
            disques,
            None,
            {"some_avg": 0, "full_avg": 0},
            [],
        )
        self.assertIn("belong to no ZFS pool", sans_zfs["reason"])

    def test_pointes_seulement(self):
        r = hpa.reponse_ssd(
            faits(disks={"sda": info_disque("HDD")}),
            {"sda": ligne("HDD", 30, "ok")},
            None,
            {"some_avg": 6, "full_avg": 0},
            [],
        )
        self.assertEqual(r["answer"], "not_yet")
        self.assertIn("24h", r["reason"])

    def test_pool_nvme_sature_et_hdd_oisif_hors_pool(self):
        """La pression d'E/S d'un pool NVMe saturé n'est pas imputée à un
        HDD oisif hors de tout pool : pas de réponse « SSD »."""
        disques_faits = {
            "nvme0n1": info_disque("NVMe"),
            "nvme1n1": info_disque("NVMe"),
            "sdb": info_disque("HDD"),
        }
        zfs = {"pools": {"rpool": pool(["nvme0n1", "nvme1n1"], ["NVMe"])}}
        mesures = {
            "nvme0n1": ligne("NVMe", 99, "ok", kib=50000),
            "nvme1n1": ligne("NVMe", 99, "ok", kib=50000),
            "sdb": ligne("HDD", 0, "ok", kib=0),
        }
        io_psi = {"some_avg": 20, "full_avg": 0}
        r = hpa.reponse_ssd(faits(disks=disques_faits), mesures, zfs, io_psi, [])
        self.assertEqual(r["answer"], "not_applicable")
        c = hpa.Conseils()
        hpa.analyser_zfs(dict(zfs, datasets={}), io_psi, c)
        self.assertNotIn("special_vdev", [x["id"] for x in c.liste])
        self.assertFalse(any("rotational" in x["text"] for x in c.liste))

    def test_toutes_les_taches_attendent_et_les_rotatifs_portent_le_debit(
        self,
    ):
        """PSI full seul suffit, et la majorité du débit suffit quand
        l'utilisation mesurée est surtout celle du flash."""
        disques_faits = {
            "sda": info_disque("HDD"),
            "nvme0n1": info_disque("NVMe"),
        }
        zfs = {"pools": {"tank": pool(["sda"], ["HDD"])}}
        mesures = {
            "sda": ligne("HDD", 2, "ok", kib=90000),
            "nvme0n1": ligne("NVMe", 90, "ok", kib=10),
        }
        r = hpa.reponse_ssd(
            faits(disks=disques_faits),
            mesures,
            zfs,
            {"some_avg": 0, "full_avg": 6},
            [],
        )
        self.assertEqual(r["answer"], "yes")

    def test_pression_imputee_aux_rotatifs_seulement_s_ils_portent_la_charge(
        self,
    ):
        disques_faits = {
            "sda": info_disque("HDD"),
            "nvme0n1": info_disque("NVMe"),
        }
        zfs = {"pools": {"tank": pool(["sda"], ["HDD"])}}
        mesures = {
            "sda": ligne("HDD", 2, "ok", kib=10),
            "nvme0n1": ligne("NVMe", 90, "ok", kib=90000),
        }
        r = hpa.reponse_ssd(
            faits(disks=disques_faits),
            mesures,
            zfs,
            {"some_avg": 20, "full_avg": 0},
            [],
        )
        self.assertEqual(r["answer"], "no")


# ----------------------------------------------------------------------- #
# 23-29. ZFS
# ----------------------------------------------------------------------- #
STATUS = """  pool: rpool
 state: ONLINE
config:

\tNAME                STATE     READ WRITE CKSUM
\trpool               ONLINE       0     0     0
\t  mirror-0          ONLINE       0     0     0
\t    /dev/nvme1n1p3  ONLINE       0     0     0
\t    /dev/dm-1       ONLINE       0     0     0

errors: No known data errors

  pool: tank
 state: DEGRADED
  scan: scrub in progress since Sun Oct 11 00:24:01 2026
config:

\tNAME                STATE     READ WRITE CKSUM
\ttank                DEGRADED     0     0     0
\t  raidz1-0          DEGRADED     0     0     0
\t    /dev/sda3       ONLINE       0     0     0
\t    /dev/sdb3       ONLINE       0     0     0
\t    /dev/sdc        ONLINE       0     0     0
\t    /var/tmp/x.img  ONLINE       0     0     0
\tlogs
\t  /dev/nvme0n1p1    ONLINE       0     0     0
\tcache
\t  /dev/nvme0n1p2    ONLINE       0     0     0
\tspares
\t  /dev/sdd          AVAIL

errors: No known data errors
"""

LISTE = (
    "rpool\t1000000000000\t400\t600\t-\t40\tONLINE\n"
    "tank\t4000000000000\t3400\t600\t55\t85\tDEGRADED\n"
)
ASHIFT = "rpool\t0\ntank\t9\n"
IOSTAT = (
    "rpool\t1\t2\t3\t4\t5\t6\t100000\t200000\t1\t1\t-\t40000000\t-\t1\t0\n"
    "tank\t1\t2\t3\t4\t5\t6\t1\t1\t1\t1\t-\t40000000\t-\t1\t0\t0\t0\n"
)
ZFS_GET = (
    "rpool\ttype\tfilesystem\t-\n"
    "rpool\tcompression\ton\tdefault\n"
    "rpool\tatime\toff\tlocal\n"
    "rpool\tsync\tstandard\tdefault\n"
    "tank\ttype\tfilesystem\t-\n"
    "tank\tcompression\ton\tdefault\n"
    "tank/data\ttype\tfilesystem\t-\n"
    "tank/data\tcompression\toff\tlocal\n"
    "tank/data/a\ttype\tfilesystem\t-\n"
    "tank/data/a\tcompression\toff\tinherited from tank/data\n"
    "tank/data/b\ttype\tfilesystem\t-\n"
    "tank/data/b\tcompression\toff\tinherited from tank/data\n"
    "tank/vol\ttype\tvolume\t-\n"
    "tank/vol\tatime\ton\tlocal\n"
    "tank/fast\ttype\tfilesystem\t-\n"
    "tank/fast\tsync\tdisabled\tlocal\n"
)
CMD_LIST = (
    "zpool",
    "list",
    "-H",
    "-p",
    "-o",
    "name,size,alloc,free,frag,cap,health",
)
CMD_STATUS = ("zpool", "status", "-P", "-L")
CMD_ASHIFT = ("zpool", "get", "-H", "-p", "-o", "name,value", "ashift")
# Mesure de 30 s, un échantillon toutes les 10 s : trois intervalles.
CMD_IOSTAT = ("zpool", "iostat", "-y", "-l", "-H", "-p", "10", "3")
CMD_STATUS_X = ("zpool", "status", "-x")
CMD_ZFS_GET = (
    "zfs",
    "get",
    "-H",
    "-p",
    "-o",
    "name,property,value,source",
    "-t",
    "filesystem,volume",
    hpa.PROPRIETES_ZFS,
)
CMD_SNAPSHOTS = hpa.COMMANDE_INSTANTANES


def arbre_zfs(test):
    a = Arbre(test)
    for nom in ("sda", "sdb", "sdc", "sdd"):
        a.disque(nom, rotatif=True, modele="EXAMPLE-HDD-4T")
    a.partition("sda", "sda3")
    a.partition("sdb", "sdb3")
    for nom in ("nvme0n1", "nvme1n1", "nvme2n1"):
        a.disque(nom, rotatif=False, modele="EXAMPLE-SSD-1T")
    a.partition("nvme0n1", "nvme0n1p1")
    a.partition("nvme0n1", "nvme0n1p2")
    a.partition("nvme1n1", "nvme1n1p3")
    a.partition("nvme2n1", "nvme2n1p3")
    a.disque("dm-1", physique=False)
    a.dossier("/sys/block/dm-1/slaves/nvme2n1p3")
    return a


def sorties_zfs(status=STATUS):
    return {
        CMD_LIST: (0, LISTE),
        CMD_STATUS: (0, status),
        CMD_STATUS_X: (0, "pool 'tank' is degraded\n"),
        CMD_ASHIFT: (0, ASHIFT),
        CMD_IOSTAT: (0, IOSTAT),
        CMD_ZFS_GET: (0, ZFS_GET),
    }


def latences(z, sortie=IOSTAT):
    """Les attentes de « zpool iostat -y » posées sur les pools de `z`,
    comme à la fin d'une mesure de 30 s."""
    systeme = FauxSysteme({CMD_IOSTAT: (0, sortie)}, binaires=("zpool",))
    notes = []
    proc = systeme.demarrer(list(CMD_IOSTAT))
    hpa._iostat_recolter(systeme, proc, list(CMD_IOSTAT), z, notes)
    return notes


class TestZfs(unittest.TestCase):
    def faits_zfs(self, arbre, systeme=None):
        systeme = systeme or FauxSysteme(sorties_zfs(), binaires=("zpool", "zfs"))
        notes = []
        z = hpa.faits_zfs(arbre.racine, systeme, hpa.Blocs(arbre.racine), notes)
        return z, notes, systeme

    def test_disques_des_pools_par_leurs_vdevs(self):
        z, _notes, _s = self.faits_zfs(arbre_zfs(self))
        tank, rpool = z["pools"]["tank"], z["pools"]["rpool"]
        self.assertEqual(tank["data_disks"], ["sda", "sdb", "sdc"])
        self.assertEqual(tank["log_disks"], ["nvme0n1"])
        self.assertEqual(tank["cache_disks"], ["nvme0n1"])
        self.assertEqual(tank["spare_disks"], ["sdd"])
        self.assertEqual(tank["media"], ["HDD"])
        self.assertEqual(tank["vdev_types"], ["raidz1"])
        self.assertEqual(tank["unresolved_vdevs"], ["/var/tmp/x.img"])
        self.assertEqual(rpool["data_disks"], ["nvme1n1", "nvme2n1"])
        self.assertEqual(rpool["media"], ["NVMe"])
        self.assertEqual(rpool["vdev_types"], ["mirror"])
        self.assertEqual(z["summary"], "pool 'tank' is degraded")

    def test_lien_by_id_resolu_sous_la_racine(self):
        a = arbre_zfs(self)
        a.lien("/dev/disk/by-id/ata-EXAMPLE-part3", "../../sda3")
        blocs = hpa.Blocs(a.racine)
        self.assertEqual(blocs.vdev("/dev/disk/by-id/ata-EXAMPLE-part3"), ["sda"])
        self.assertEqual(blocs.vdev("sdb3"), ["sdb"])
        self.assertEqual(blocs.vdev("/dev/inconnu"), [])

    def test_regles_des_pools(self):
        z, _notes, _s = self.faits_zfs(arbre_zfs(self))
        self.assertEqual(z["pools"]["rpool"]["latency_ms"], {})
        self.assertEqual(latences(z), [])
        self.assertEqual(z["pools"]["rpool"]["ashift"], "auto")
        self.assertIsNone(z["pools"]["rpool"]["frag_pct"])
        self.assertAlmostEqual(z["pools"]["rpool"]["latency_ms"]["syncq_w"], 40.0)
        c = hpa.Conseils()
        hpa.analyser_zfs(z, {"some_avg": 0}, c)
        par_id = {}
        for x in c.liste:
            par_id.setdefault(x["id"], []).append(x)
        self.assertIn("scrub_running", par_id)
        self.assertEqual(par_id["pool_health"][0]["priority"], "high")
        self.assertEqual(par_id["pool_capacity"][0]["priority"], "medium")
        self.assertEqual(par_id["pool_fragmentation"][0]["priority"], "low")
        self.assertEqual(len(par_id["pool_fragmentation"]), 1)
        self.assertEqual(len(par_id["pool_ashift"]), 1)
        self.assertIn("tank", par_id["pool_ashift"][0]["text"])
        slog = par_id["slog"]
        self.assertEqual(len(slog), 1)
        self.assertIn("rpool", slog[0]["text"])

    def test_remplissage_haut(self):
        z, _notes, _s = self.faits_zfs(arbre_zfs(self))
        z["pools"]["tank"]["cap_pct"] = 92
        c = hpa.Conseils()
        hpa.analyser_zfs(z, {"some_avg": 0}, c)
        cap = [x for x in c.liste if x["id"] == "pool_capacity"]
        self.assertEqual(cap[0]["priority"], "high")

    def test_iostat_tiret_et_colonnes(self):
        r = hpa.analyser_iostat(
            "p\t1\t2\t3\t4\t5\t6\t-\t-\t-\t-\t-\t-\t-\t-\ncourt\t1\t2\t3\n"
        )
        self.assertEqual(list(r), ["p"])
        self.assertIsNone(r["p"]["syncq_w"])

    def test_datasets(self):
        z, _notes, _s = self.faits_zfs(arbre_zfs(self))
        c = hpa.Conseils()
        hpa.analyser_datasets(z, c)
        compression = [x for x in c.liste if x["id"] == "zfs_compression"]
        self.assertEqual(len(compression), 1)
        self.assertEqual(
            compression[0]["commands"], ["zfs set compression=lz4 tank/data"]
        )
        self.assertEqual([x for x in c.liste if x["id"] == "zfs_atime"], [])
        sync = [x for x in c.liste if x["id"] == "sync_disabled"]
        self.assertEqual(sync[0]["priority"], "high")
        self.assertEqual(len(z["datasets_flagged"]), 2)

    def test_pool_hdd_sans_special(self):
        z, _notes, _s = self.faits_zfs(arbre_zfs(self))
        c = hpa.Conseils()
        hpa.analyser_zfs(z, {"some_avg": 6}, c)
        special = [x for x in c.liste if x["id"] == "special_vdev"]
        self.assertEqual(len(special), 1)
        self.assertIn("tank", special[0]["text"])

    def test_zpool_absent_l_arc_reste(self):
        a = hote_complet(self)
        code, sortie, _e, _s = lancer_main(
            self, a, ["--duration", "10", "--interval", "10", "--json"]
        )
        self.assertEqual(code, 0)
        donnees = json.loads(sortie)
        self.assertEqual(donnees["zfs"]["pools"], {})
        self.assertIsNotNone(donnees["zfs"]["arc"])
        self.assertAlmostEqual(donnees["zfs"]["arc"]["hit_avg"], 90.0)

    def test_sans_arc_ni_zpool_zfs_est_null(self):
        a = hote_complet(self)
        os.remove(a.chemin("/proc/spl/kstat/zfs/arcstats"))
        systeme = FauxSysteme(
            apres_dormir=lambda k: (
                ecrire_compteurs(a, k),
                os.remove(a.chemin("/proc/spl/kstat/zfs/arcstats")),
            )
        )
        code, sortie, _e, _s = lancer_main(
            self,
            a,
            ["--duration", "10", "--interval", "10", "--json"],
            systeme,
        )
        self.assertEqual(code, 0)
        self.assertIsNone(json.loads(sortie)["zfs"])

    def test_zpool_introuvable_module_charge_note(self):
        """ZFS chargé mais zpool introuvable : une note le dit, au lieu
        d'une section des pools qui disparaît sans un mot."""
        for trace in ("/sys/module/zfs", "/proc/spl/kstat/zfs/arcstats"):
            with self.subTest(trace=trace):
                a = arbre_zfs(self)
                if trace.startswith("/sys"):
                    a.dossier(trace)
                else:
                    a.ecrire(trace, "")
                z, notes, _s = self.faits_zfs(a, FauxSysteme(binaires=()))
                self.assertIsNone(z)
                self.assertEqual(len(notes), 1, notes)
                self.assertIn("zpool was not found", notes[0])
                self.assertIn("/usr/sbin", notes[0])

    def test_zpool_introuvable_sans_zfs_aucune_note(self):
        z, notes, _s = self.faits_zfs(arbre_zfs(self), FauxSysteme(binaires=()))
        self.assertIsNone(z)
        self.assertEqual(notes, [])

    def test_zpool_refuse(self):
        systeme = FauxSysteme({CMD_LIST: (1, "permission denied")}, binaires=("zpool",))
        z, notes, _s = self.faits_zfs(arbre_zfs(self), systeme)
        self.assertIsNone(z)
        self.assertTrue(any("zpool not usable" in n for n in notes))

    def test_chaque_commande_une_seule_fois(self):
        a = hote_complet(self)
        sorties = sorties_zfs()
        sorties[("pveversion",)] = (0, "pve-manager/8.2.2 (running kernel)\n")
        systeme = FauxSysteme(
            sorties,
            binaires=("zpool", "zfs", "pveversion", "smartctl"),
            uid=0,
        )
        code, _o, _e, systeme = lancer_main(
            self, a, ["--duration", "30", "--interval", "10"], systeme
        )
        self.assertEqual(code, 0)
        vus = [tuple(x) for x in systeme.appels]
        for commande in (
            CMD_LIST,
            CMD_STATUS,
            CMD_STATUS_X,
            CMD_ASHIFT,
            CMD_IOSTAT,
            CMD_ZFS_GET,
            CMD_SNAPSHOTS,
            ("pveversion",),
        ):
            self.assertEqual(vus.count(commande), 1, commande)
        # Aucun stockage de sauvegardes : pvesm n'est jamais lancé.
        self.assertFalse(any(x[0] == "pvesm" for x in vus))
        self.assertEqual(systeme.recoltes, [CMD_IOSTAT])
        self.assertEqual(systeme.delais_recolte, [hpa.DELAI_COMMANDE_S])
        smart = [x for x in vus if x[0] == "smartctl"]
        self.assertEqual(
            sorted(smart),
            [
                ("smartctl", "-n", "standby", "-H", "-A", "/dev/nvme0n1"),
                ("smartctl", "-n", "standby", "-H", "-A", "/dev/sda"),
            ],
        )
        # L'audit ne lance que des lectures : l'ensemble exact des
        # commandes, aucune autre (ni destroy, ni snapshot, ni prune).
        self.assertEqual(
            set(vus),
            {
                CMD_LIST,
                CMD_STATUS,
                CMD_STATUS_X,
                CMD_ASHIFT,
                CMD_IOSTAT,
                CMD_ZFS_GET,
                CMD_SNAPSHOTS,
                ("pveversion",),
            }
            | set(smart),
        )

    def test_pool_nomme_comme_une_section(self):
        """La ligne du pool n'ouvre jamais une section : un pool nommé
        « logs » ou « cache » garde ses disques de données."""
        for nom in ("logs", "cache", "special", "dedup", "spares"):
            with self.subTest(nom=nom):
                texte = (
                    "  pool: %s\n state: ONLINE\nconfig:\n\n"
                    "\tNAME          STATE     READ WRITE CKSUM\n"
                    "\t%-13s ONLINE       0     0     0\n"
                    "\t  mirror-0    ONLINE       0     0     0\n"
                    "\t    /dev/sda1 ONLINE       0     0     0\n"
                    "\t    /dev/sdb1 ONLINE       0     0     0\n"
                    "\nerrors: No known data errors\n" % (nom, nom)
                )
                p = hpa.analyser_zpool_status(texte)[nom]
                self.assertEqual(p["feuilles"]["data"], ["/dev/sda1", "/dev/sdb1"])
                self.assertEqual(p["vdev_types"], ["mirror"])
                self.assertEqual(p["sections"], [])

    def test_special_dedup_draid_et_remplacement(self):
        """Un vdev special ou dedup n'est pas un disque de données ; draid,
        spare-N et replacing-N sont des vdevs intérieurs, et seul le type
        des vdevs de données est compté."""
        a = Arbre(self)
        for nom in ("sda", "sdb", "sdc", "sdd", "sde", "sdf", "sdg"):
            a.disque(nom, rotatif=True)
        for nom in ("nvme0n1", "nvme1n1", "nvme2n1"):
            a.disque(nom, rotatif=False)
            a.partition(nom, nom + "p1")
        texte = (
            "  pool: big\n state: DEGRADED\nconfig:\n\n"
            "\tNAME                   STATE     READ WRITE CKSUM\n"
            "\tbig                    DEGRADED     0     0     0\n"
            "\t  draid2:4d:1s:7c-0    DEGRADED     0     0     0\n"
            "\t    /dev/sda           ONLINE       0     0     0\n"
            "\t    /dev/sdb           ONLINE       0     0     0\n"
            "\t    spare-2            DEGRADED     0     0     0\n"
            "\t      /dev/sdc         FAULTED      0     0     0\n"
            "\t      draid2-0-0       ONLINE       0     0     0\n"
            "\t    /dev/sdd           ONLINE       0     0     0\n"
            "\t  mirror-1             ONLINE       0     0     0\n"
            "\t    replacing-0        ONLINE       0     0     0\n"
            "\t      /dev/sde         ONLINE       0     0     0\n"
            "\t      /dev/sdf         ONLINE       0     0     0\n"
            "\t    /dev/sdg           ONLINE       0     0     0\n"
            "\tspecial\n"
            "\t  mirror-2             ONLINE       0     0     0\n"
            "\t    /dev/nvme0n1p1     ONLINE       0     0     0\n"
            "\t    /dev/nvme1n1p1     ONLINE       0     0     0\n"
            "\tdedup\n"
            "\t  /dev/nvme2n1p1       ONLINE       0     0     0\n"
            "\tspares\n"
            "\t  draid2-0-0           INUSE     currently in use\n"
            "\nerrors: No known data errors\n"
        )
        sorties = {
            CMD_LIST: (0, "big\t7000\t100\t6900\t1\t10\tDEGRADED\n"),
            CMD_STATUS: (0, texte),
        }
        z, _notes, _s = self.faits_zfs(a, FauxSysteme(sorties, binaires=("zpool",)))
        big = z["pools"]["big"]
        self.assertEqual(
            big["data_disks"],
            ["sda", "sdb", "sdc", "sdd", "sde", "sdf", "sdg"],
        )
        self.assertEqual(big["special_disks"], ["nvme0n1", "nvme1n1", "nvme2n1"])
        self.assertEqual(big["media"], ["HDD"])
        self.assertTrue(big["has_special"])
        self.assertEqual(big["vdev_types"], ["draid2", "mirror"])
        self.assertEqual(sorted(set(big["unresolved_vdevs"])), ["draid2-0-0"])
        c = hpa.Conseils()
        hpa.analyser_zfs(z, {"some_avg": 20}, c)
        self.assertNotIn("special_vdev", [x["id"] for x in c.liste])

    def test_atime_sans_relatime(self):
        z = {
            "datasets": hpa.analyser_zfs_get(
                "tank/home\ttype\tfilesystem\t-\n"
                "tank/home\tatime\ton\tlocal\n"
                "tank/home\trelatime\toff\tdefault\n"
                "tank/logs\ttype\tfilesystem\t-\n"
                "tank/logs\tatime\ton\tlocal\n"
                "tank/logs\trelatime\ton\tlocal\n"
            )
        }
        c = hpa.Conseils()
        hpa.analyser_datasets(z, c)
        atime = [x for x in c.liste if x["id"] == "zfs_atime"]
        self.assertEqual(len(atime), 1)
        self.assertEqual(atime[0]["commands"], ["zfs set atime=off tank/home"])
        self.assertEqual(
            z["datasets_flagged"],
            [{"dataset": "tank/home", "property": "atime", "value": "on"}],
        )

    def test_plafond_des_conseils_de_datasets(self):
        texte = "".join(
            "tank/d%d\ttype\tfilesystem\t-\n"
            "tank/d%d\tcompression\toff\tlocal\n" % (i, i)
            for i in range(hpa.CONSEILS_DATASETS_MAX + 2)
        )
        z = {"datasets": hpa.analyser_zfs_get(texte)}
        c = hpa.Conseils()
        hpa.analyser_datasets(z, c)
        compression = [x for x in c.liste if x["id"] == "zfs_compression"]
        self.assertEqual(len(compression), hpa.CONSEILS_DATASETS_MAX)
        self.assertEqual(len(z["datasets_flagged"]), hpa.CONSEILS_DATASETS_MAX + 2)

    def test_noms_avec_espace_cites_dans_les_commandes(self):
        """ZFS admet une espace dans un nom ; `zfs set` prend plusieurs
        datasets : un nom non cité viserait un autre dataset."""
        z = {
            "datasets": hpa.analyser_zfs_get(
                "tank/vm data\ttype\tfilesystem\t-\n"
                "tank/vm data\tcompression\toff\tlocal\n"
                "tank/vm data\tatime\ton\tlocal\n"
                "tank/vm data\tsync\tdisabled\tlocal\n"
            ),
            "pools": {
                "my pool": dict(
                    pool(["sda"], ["HDD"]),
                    scrub="scrub in progress",
                    health="DEGRADED",
                    cap_pct=95,
                    latency_ms={"syncq_w": 50.0},
                )
            },
        }
        c = hpa.Conseils()
        hpa.analyser_zfs(z, {"some_avg": 20}, c)
        commandes = [cmd for x in c.liste for cmd in x["commands"]]
        for attendu in (
            "zfs set compression=lz4 'tank/vm data'",
            "zfs set atime=off 'tank/vm data'",
            "zfs set sync=standard 'tank/vm data'",
            "zpool status 'my pool'",
            "zpool status -v 'my pool'",
            "zfs list -o space -r 'my pool'",
            "zpool add 'my pool' log mirror <ssd-1> <ssd-2>",
            "zpool add 'my pool' special mirror <ssd-1> <ssd-2>",
            "zfs set special_small_blocks=16K 'my pool'",
        ):
            self.assertIn(attendu, commandes)

    def test_faits_lus_des_commandes(self):
        """pveversion, smartctl et /proc/stat nourrissent les faits ; un
        SMART FAILED, dans sa forme ATA, mène au conseil prioritaire."""
        a = hote_complet(self)
        sorties = {
            ("pveversion",): (0, "pve-manager/8.2.2 (running kernel)\n"),
            ("smartctl", "-n", "standby", "-H", "-A", "/dev/sda"): (
                8,
                "SMART overall-health self-assessment test result: FAILED!\n",
            ),
            ("smartctl", "-n", "standby", "-H", "-A", "/dev/nvme0n1"): (
                0,
                "SMART Health Status: OK\n",
            ),
        }
        systeme = FauxSysteme(sorties, binaires=("pveversion", "smartctl"), uid=0)
        code, sortie, _e, _s = lancer_main(
            self,
            a,
            ["--duration", "10", "--interval", "10", "--json"],
            systeme,
        )
        self.assertEqual(code, 0)
        donnees = json.loads(sortie)
        f = donnees["facts"]
        self.assertEqual(f["pve"], "pve-manager/8.2.2 (running kernel)")
        self.assertEqual(f["cores"], 2)
        self.assertEqual(f["disks"]["sda"]["smart"], "FAILED")
        self.assertEqual(f["disks"]["nvme0n1"]["smart"], "OK")
        self.assertFalse(any("not a Proxmox VE host" in n for n in donnees["notes"]))
        smart = [x for x in donnees["suggestions"] if x["id"] == "smart_failed"]
        self.assertEqual(len(smart), 1)
        self.assertEqual(smart[0]["priority"], "high")
        self.assertIn("sda", smart[0]["text"])

    def test_sante_smart_veille_et_disques_ignores(self):
        """`-n standby` : un disque en veille n'est pas réveillé, et le
        rapport dit STANDBY ; une ouverture impossible (même bit du code)
        reste vide ; un disque virtuel ou non physique n'est pas
        interrogé."""
        disques = {
            "sda": info_disque("HDD"),
            "sdb": info_disque("HDD"),
            "sdc": info_disque("SSD"),
            "dm-0": info_disque("virtual", physique=False),
            "vda": info_disque("virtual"),
            "sdz": info_disque("HDD", physique=False),
        }

        def cmd(nom):
            return ("smartctl", "-n", "standby", "-H", "-A", "/dev/" + nom)

        systeme = FauxSysteme(
            {
                cmd("sda"): (2, "Device is in STANDBY mode, exit(2)\n"),
                cmd("sdb"): (2, "Smartctl open device: /dev/sdb failed\n"),
                cmd("sdc"): (
                    0,
                    "SMART overall-health self-assessment test result: PASSED\n",
                ),
            },
            binaires=("smartctl",),
            uid=0,
        )
        hpa.sante_smart(systeme, disques)
        self.assertEqual(
            sorted(tuple(x) for x in systeme.appels),
            [cmd("sda"), cmd("sdb"), cmd("sdc")],
        )
        self.assertEqual(disques["sda"]["smart"], "STANDBY")
        self.assertEqual(disques["sdb"]["smart"], "")
        self.assertEqual(disques["sdc"]["smart"], "PASSED")

    def test_smartctl_ni_sans_root_ni_absent(self):
        a = hote_complet(self)
        for systeme in (
            FauxSysteme(binaires=("smartctl",), uid=1000),
            FauxSysteme(binaires=(), uid=0),
        ):
            _c, _o, _e, systeme = lancer_main(
                self, a, ["--duration", "10", "--interval", "10"], systeme
            )
            self.assertFalse(any(x[0] == "smartctl" for x in systeme.appels))


# ----------------------------------------------------------------------- #
# 30-33. Invités
# ----------------------------------------------------------------------- #
class TestInvites(unittest.TestCase):
    def test_noms(self):
        a = Arbre(self)
        a.ecrire(
            "/etc/pve/lxc/101.conf",
            "hostname: ct-web\n\n[snap1]\nhostname: old-name\n",
        )
        a.ecrire("/etc/pve/qemu-server/120.conf", "name: vm-demo\n")
        a.ecrire("/etc/pve/qemu-server/121.conf", "memory: 1024\n")
        noms = hpa.noms_invites(a.racine)
        self.assertEqual(noms["101"][:2], ("lxc", "ct-web"))
        self.assertEqual(noms["120"][:2], ("vm", "vm-demo"))
        self.assertEqual(noms["121"][1], "")

    def test_compteurs_cgroup(self):
        c = hpa.analyser_cgroup(
            {
                "cpu.stat": "usage_usec 5000000\nuser_usec 1\n",
                "memory.current": "1024\n",
                "memory.max": "max\n",
                "io.stat": "8:0 rbytes=10 wbytes=20\n259:0 rbytes=1 wbytes=2\n",
                "io.pressure": "some avg10=0.00 avg60=0.00 avg300=0.00 total=77\n",
            }
        )
        self.assertEqual(c["cpu_usec"], 5000000)
        self.assertIsNone(c["mem_max"])
        self.assertEqual((c["io_rbytes"], c["io_wbytes"]), (11, 22))
        self.assertEqual(c["io_some_us"], 77)

    def test_mesure_et_invite_arrive_en_cours(self):
        a = hote_complet(self)

        def apres(k):
            ecrire_compteurs(a, k)
            if k == 2:
                base = "/sys/fs/cgroup/qemu.slice/130.scope/"
                a.ecrire(base + "cpu.stat", "usage_usec 0\n")
            if k == 3:
                base = "/sys/fs/cgroup/qemu.slice/130.scope/"
                a.ecrire(base + "cpu.stat", "usage_usec 1000000\n")

        systeme = FauxSysteme(apres_dormir=apres)
        echantillons, interrompu, _debut = hpa.echantillonner(
            a.racine,
            systeme,
            hpa.Blocs(a.racine),
            30,
            10.0,
            True,
            None,
            io.StringIO(),
        )
        self.assertFalse(interrompu)
        self.assertEqual(len(echantillons), 3)
        g = echantillons[0]["guests"]
        self.assertAlmostEqual(g["101"]["cpu"], 50.0)
        self.assertEqual(g["120"]["kind"], "vm")
        self.assertIsNone(g["101"]["mem_max"])
        self.assertNotIn("130", echantillons[1]["guests"])
        self.assertAlmostEqual(echantillons[2]["guests"]["130"]["cpu"], 10.0)

    def test_noms_dans_le_json(self):
        a = hote_complet(self)
        code, sortie, _e, _s = lancer_main(
            self, a, ["--duration", "20", "--interval", "10", "--json"]
        )
        self.assertEqual(code, 0)
        donnees = json.loads(sortie)
        noms = {g["vmid"]: g["name"] for g in donnees["guests"]}
        self.assertEqual(noms, {"101": "ct-web", "120": "vm-demo"})
        self.assertIsNone(donnees["guests_skipped"])

    def test_raisons_de_ne_pas_mesurer(self):
        for options, attendu, kw in (
            ([], "cgroup_v1", {"cgroup_v2": False}),
            ([], "no_pve", {"pve": False}),
            (["--no-guests"], "disabled", {}),
        ):
            with self.subTest(attendu=attendu):
                a = hote_complet(self, **kw)
                code, sortie, _e, _s = lancer_main(
                    self,
                    a,
                    ["--duration", "10", "--interval", "10", "--json"] + options,
                )
                self.assertEqual(code, 0)
                donnees = json.loads(sortie)
                self.assertIsNone(donnees["guests"])
                self.assertEqual(donnees["guests_skipped"], attendu)
        a = hote_complet(self, cgroup_v2=False)
        _c, sortie, _e, _s = lancer_main(
            self, a, ["--duration", "10", "--interval", "10", "--json"]
        )
        self.assertTrue(any("cgroup v1" in n for n in json.loads(sortie)["notes"]))
        a = hote_complet(self)
        _c, texte, _e, _s = lancer_main(
            self, a, ["--duration", "10", "--interval", "10", "--no-guests"]
        )
        self.assertNotIn("GUESTS", texte)

    def test_conseils_de_configuration_de_vm(self):
        noms = {
            "120": (
                "vm",
                "vm-demo",
                "name: vm-demo\nsata1: local:vm-120-disk-1,size=8G\n"
                "scsihw: virtio-scsi-single\n"
                "scsi0: local-zfs:vm-120-disk-0,cache=writeback,size=32G\n"
                "ide2: local:iso/example.iso,media=cdrom\ncpu: kvm64\n",
            ),
            "101": ("lxc", "ct-web", "hostname: ct-web\ncpu: kvm64\n"),
        }
        c = hpa.Conseils()
        hpa.conseils_config_vm(noms, c)
        ids = sorted(x["id"] for x in c.liste)
        self.assertEqual(ids, ["vm_bus", "vm_cache", "vm_cpu_type", "vm_iothread"])
        cache = [x for x in c.liste if x["id"] == "vm_cache"][0]
        self.assertEqual(cache["priority"], "low")
        self.assertIn("cache=none", cache["commands"][0])
        self.assertTrue(all("ide2" not in x["text"] for x in c.liste))

    def test_iothread_seulement_avec_le_controleur_a_un_fil_par_disque(self):
        """iothread=1 sans « VirtIO SCSI single » n'a pas l'effet annoncé :
        un seul conseil par VM change d'abord le contrôleur (lu dans
        scsihw, LSI sans la clé), puis pose iothread=1 sur chaque disque."""
        for scsihw, nom in (("scsihw: lsi\n", "lsi"), ("", "lsi")):
            with self.subTest(scsihw=scsihw):
                noms = {
                    "130": (
                        "vm",
                        "vm-essai",
                        "name: vm-essai\n"
                        + scsihw
                        + "scsi0: tank:vm-130-disk-0,size=8G\n"
                        "scsi1: tank:vm-130-disk-1,iothread=1,size=8G\n"
                        "scsi2: tank:vm-130-disk-2,size=8G\n",
                    )
                }
                c = hpa.Conseils()
                hpa.conseils_config_vm(noms, c)
                self.assertEqual([x["id"] for x in c.liste], ["vm_scsihw"])
                conseil = c.liste[0]
                self.assertIn("'%s'" % nom, conseil["text"])
                self.assertIn("scsi0, scsi2", conseil["text"])
                self.assertEqual(
                    conseil["commands"],
                    [
                        "qm set 130 --scsihw virtio-scsi-single",
                        "qm set 130 --scsi0 tank:vm-130-disk-0,size=8G,iothread=1",
                        "qm set 130 --scsi2 tank:vm-130-disk-2,size=8G,iothread=1",
                    ],
                )

    def test_cache_unsafe_releve_en_high(self):
        noms = {
            "131": (
                "vm",
                "vm-essai",
                "name: vm-essai\nscsihw: virtio-scsi-single\n"
                "scsi0: tank:vm-131-disk-0,cache=unsafe,iothread=1,size=8G\n",
            )
        }
        c = hpa.Conseils()
        hpa.conseils_config_vm(noms, c)
        self.assertEqual([x["id"] for x in c.liste], ["vm_cache_unsafe"])
        self.assertEqual(c.liste[0]["priority"], "high")
        self.assertIn("lost", c.liste[0]["text"])
        self.assertEqual(
            c.liste[0]["commands"],
            ["qm set 131 --scsi0 tank:vm-131-disk-0,cache=none,iothread=1,size=8G"],
        )


# ----------------------------------------------------------------------- #
# 34-35. Durée, intervalle, arguments
# ----------------------------------------------------------------------- #
class TestDuree(unittest.TestCase):
    def test_formes_admises(self):
        for texte, attendu in (
            ("90", 90),
            ("90.5", 90),
            ("30s", 30),
            ("10m", 600),
            ("10min", 600),
            ("2h", 7200),
            ("1h30m", 5400),
            (" 1H ", 3600),
        ):
            with self.subTest(texte=texte):
                self.assertEqual(hpa.parse_duration(texte), attendu)

    def test_formes_refusees(self):
        for texte in ("", "soon", "-5", "10m; touch x", "1d", "m"):
            with self.subTest(texte=texte):
                with self.assertRaises(ValueError):
                    hpa.parse_duration(texte)

    def test_bornes(self):
        a = hote_complet(self)
        for duree in ("0", "8d", "604801"):
            with self.subTest(duree=duree):
                with mock.patch("sys.stderr", io.StringIO()):
                    code, _o, _e, systeme = lancer_main(
                        self, a, ["--duration", duree], compteurs=False
                    )
                self.assertEqual(code, 2)
                self.assertEqual(systeme.dormis, [])

    def test_intervalle(self):
        self.assertEqual(hpa.choisir_intervalle(60, None), (5.0, None))
        self.assertEqual(hpa.choisir_intervalle(3, None)[0], 3.0)
        self.assertEqual(hpa.choisir_intervalle(60, 0.2)[0], 1.0)
        self.assertEqual(hpa.choisir_intervalle(60, 600)[0], 60.0)
        intervalle, note = hpa.choisir_intervalle(7 * 86400, None)
        self.assertLessEqual(7 * 86400 / intervalle, hpa.ECHANTILLONS_MAX)
        self.assertIn("raised", note)
        intervalle, note = hpa.choisir_intervalle(7 * 86400, 1.0)
        self.assertGreaterEqual(intervalle, 210.0)
        self.assertLessEqual(7 * 86400 / intervalle, hpa.ECHANTILLONS_MAX)
        self.assertIn("raised from 1 s", note)


# ----------------------------------------------------------------------- #
# 36-41. Boucle, Ctrl-C, priorité, coût, progression
# ----------------------------------------------------------------------- #
class TestBoucle(unittest.TestCase):
    def test_ctrl_c_garde_le_rapport(self):
        a = hote_complet(self)
        code, sortie, erreur, _s = lancer_main(
            self,
            a,
            ["--duration", "60", "--interval", "10", "--json"],
            FauxSysteme(interrompre_dormir=3),
        )
        self.assertEqual(code, 0)
        donnees = json.loads(sortie)
        self.assertEqual(donnees["samples"], 2)
        self.assertTrue(donnees["interrupted"])
        self.assertIn("interrupted", erreur)

    def test_ctrl_c_avant_le_premier_echantillon(self):
        a = hote_complet(self)
        code, sortie, _e, _s = lancer_main(
            self,
            a,
            ["--duration", "60", "--interval", "10"],
            FauxSysteme(interrompre_dormir=1),
        )
        self.assertEqual(code, 0)
        self.assertIn("No sample taken", sortie)
        self.assertIn("no sample", sortie)

    def test_ctrl_c_avant_le_premier_echantillon_json(self):
        a = hote_complet(self)
        code, sortie, _e, _s = lancer_main(
            self,
            a,
            ["--duration", "60", "--interval", "10", "--json"],
            FauxSysteme(interrompre_dormir=1),
        )
        self.assertEqual(code, 0)
        donnees = json.loads(sortie)
        self.assertEqual(donnees["samples"], 0)
        self.assertEqual(donnees["verdicts"], {})

    def test_ctrl_c_pendant_les_faits(self):
        a = hote_complet(self)
        code, _o, erreur, systeme = lancer_main(
            self,
            a,
            ["--duration", "60"],
            FauxSysteme(interrompre_lancer=True),
        )
        self.assertEqual(code, 130)
        self.assertEqual(systeme.dormis, [])

    def test_ctrl_c_au_premier_instantane(self):
        a = hote_complet(self)
        systeme = FauxSysteme()
        systeme.horloge = mock.Mock(side_effect=KeyboardInterrupt)
        code, _o, erreur, _s = lancer_main(self, a, ["--duration", "60"], systeme)
        self.assertEqual(code, 130)
        self.assertIn("Interrupted", erreur)

    def test_priorite_baissee_par_le_systeme_injecte(self):
        a = hote_complet(self)
        _c, _o, _e, systeme = lancer_main(
            self, a, ["--duration", "10", "--interval", "10"]
        )
        self.assertEqual(systeme.priorite, 1)
        sans = FauxSysteme()
        with mock.patch.object(hpa.os, "nice") as nice:
            hpa.main(
                ["--root", a.racine, "--duration", "10"],
                systeme=sans,
                sortie=io.StringIO(),
                erreur=io.StringIO(),
                priorite_basse=False,
            )
        self.assertEqual(sans.priorite, 0)
        self.assertFalse(nice.called)

    def test_fonction_de_priorite_ne_casse_jamais(self):
        appels = []
        hpa.baisser_priorite(
            nice=appels.append,
            which=lambda nom: None,
            run=lambda *a, **k: appels.append("run"),
            pid=4242,
        )
        self.assertEqual(appels, [10])

        def nice_refuse(_n):
            raise OSError("refused")

        for erreur in (OSError("x"), subprocess.TimeoutExpired("ionice", 5)):
            with self.subTest(erreur=type(erreur).__name__):
                vus = []

                def run(argv, **kw):
                    vus.append((argv, kw))
                    raise erreur

                hpa.baisser_priorite(
                    nice=nice_refuse,
                    which=lambda nom: "/usr/bin/ionice",
                    run=run,
                    pid=4242,
                )
                self.assertEqual(vus[0][0], ["/usr/bin/ionice", "-c3", "-p", "4242"])
                self.assertIn("timeout", vus[0][1])

    def test_cout(self):
        a = hote_complet(self)
        code, sortie, _e, _s = lancer_main(
            self,
            a,
            ["--duration", "10", "--interval", "10"],
            FauxSysteme(temps=(1.00, 1.12)),
        )
        self.assertEqual(code, 0)
        self.assertIn("used 0.12 s of processor", sortie)
        _c, sortie, _e, _s = lancer_main(
            self,
            a,
            ["--duration", "10", "--interval", "10", "--json"],
            FauxSysteme(temps=(1.00, 1.12)),
        )
        self.assertEqual(json.loads(sortie)["cost_cpu_s"], 0.12)

    def test_progression_sur_stderr_sans_terminal(self):
        a = hote_complet(self)
        _c, _o, erreur, _s = lancer_main(
            self, a, ["--duration", "130", "--interval", "10", "--json"]
        )
        self.assertEqual(len(re.findall(r"sample \d+: CPU", erreur)), 2)
        _c, _o, erreur, _s = lancer_main(
            self, a, ["--duration", "300", "--interval", "100", "--json"]
        )
        self.assertEqual(len(re.findall(r"sample \d+: CPU", erreur)), 3)

    def test_tube_rompu_sans_trace(self):
        class Rompu(io.StringIO):
            def write(self, _texte):
                raise BrokenPipeError

        a = hote_complet(self)
        for cote in ("sortie", "erreur"):
            with self.subTest(cote=cote):
                flux = {"sortie": io.StringIO(), "erreur": io.StringIO()}
                flux[cote] = Rompu()
                systeme = FauxSysteme(apres_dormir=lambda k: ecrire_compteurs(a, k))
                code = hpa.main(
                    [
                        "--root",
                        a.racine,
                        "--duration",
                        "120",
                        "--interval",
                        "60",
                    ],
                    systeme=systeme,
                    priorite_basse=False,
                    **flux,
                )
                self.assertEqual(code, 0)


# ----------------------------------------------------------------------- #
# 42-45. Sorties
# ----------------------------------------------------------------------- #
class TestSorties(unittest.TestCase):
    def test_json(self):
        a = hote_complet(self)
        code, sortie, erreur, _s = lancer_main(
            self, a, ["--duration", "30", "--interval", "10", "--json"]
        )
        self.assertEqual(code, 0)
        donnees = json.loads(sortie)
        self.assertEqual(list(donnees), list(hpa.CLES_JSON))
        self.assertEqual(
            set(donnees),
            {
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
            },
        )
        for cle in ("inside", "io_latency", "parent_files", "collected"):
            self.assertIsNone(donnees[cle], cle)
        self.assertEqual(donnees["history"]["changes"], [])
        self.assertIsNone(donnees["history"]["previous"])
        self.assertIs(donnees["history"]["saved"], False)
        self.assertEqual(donnees["schema"], 1)
        self.assertEqual(donnees["tool"], "host_perf_audit")
        self.assertEqual(donnees["samples"], 3)
        self.assertEqual(donnees["duration_s"], 30.0)
        self.assertEqual(
            set(donnees["verdicts"]), {"cpu", "memory", "disks", "network"}
        )
        for v in donnees["verdicts"].values():
            self.assertIn(v["level"], ("ok", "watch", "limiting"))
        self.assertIn(
            donnees["ssd"]["answer"],
            ("yes", "not_yet", "no", "not_applicable"),
        )
        for c in donnees["suggestions"]:
            self.assertEqual(set(c), {"priority", "id", "text", "commands"})
        sda = donnees["disks"]["sda"]
        self.assertEqual(sda["kind"], "HDD")
        self.assertAlmostEqual(sda["util_avg"], 80.0)
        self.assertEqual(sda["level"], "limiting")
        self.assertEqual(donnees["ssd"]["answer"], "yes")
        self.assertAlmostEqual(donnees["cpu"]["busy_avg"], 50.0)
        self.assertAlmostEqual(donnees["io_psi"]["some_avg"], 20.0)
        self.assertEqual(donnees["facts"]["disks"]["sda"]["model"], "EXAMPLE-HDD-4T")
        self.assertIn("eno1", donnees["network"])
        self.assertIn(hpa.GROUPE_INVITES, donnees["network"])
        self.assertNotIn("Measuring", sortie)
        self.assertIn("Measuring", erreur)

    def test_texte(self):
        a = hote_complet(self)
        code, sortie, _e, _s = lancer_main(
            self, a, ["--duration", "30", "--interval", "10"]
        )
        self.assertEqual(code, 0)
        for section in (
            "PROCESSOR",
            "MEMORY",
            "DISKS",
            "ZFS",
            "NETWORK",
            "GUESTS",
            "VERDICT",
            "ARE SSD DISKS JUSTIFIED?",
            "SUGGESTED SETTINGS",
            "Short measurement",
        ):
            self.assertIn(section, sortie)
        self.assertNotIn("--apply", sortie)
        self.assertNotIn("\x1b[", sortie)
        self.assertIn("ct-web", sortie)
        lignes = sortie.splitlines()
        commandes = [x for x in lignes if x.strip().startswith("$ ")]
        self.assertTrue(commandes)

    def test_chaque_commande_sur_sa_ligne(self):
        r = {
            "suggestions": [
                {
                    "priority": "medium",
                    "id": "swappiness",
                    "text": "t",
                    "commands": ["sysctl -w vm.swappiness=10", "echo x"],
                }
            ],
            "duration_s": 4000,
        }
        lignes = hpa._texte_conseils(r)
        self.assertIn("       $ sysctl -w vm.swappiness=10", lignes)
        self.assertIn("       $ echo x", lignes)

    def test_csv(self):
        a = hote_complet(self)
        chemin_csv = os.path.join(a.racine, "echantillons.csv")

        def apres(k):
            ecrire_compteurs(a, k)
            if k == 2:
                with open(a.chemin("/proc/diskstats")) as f:
                    texte = f.read()
                a.ecrire(
                    "/proc/diskstats",
                    "".join(x for x in texte.splitlines(True) if " nvme0n1 " not in x),
                )

        code, _o, _e, _s = lancer_main(
            self,
            a,
            ["--duration", "30", "--interval", "10", "--csv", chemin_csv],
            FauxSysteme(apres_dormir=apres),
        )
        self.assertEqual(code, 0)
        import csv

        with open(chemin_csv, newline="") as f:
            lignes = list(csv.reader(f))
        entete = lignes[0]
        self.assertEqual(
            entete,
            [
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
                "nvme0n1_util",
                "sda_util",
                "nvme0n1_r_await",
                "sda_r_await",
                "nvme0n1_w_await",
                "sda_w_await",
            ],
        )
        self.assertEqual(len(lignes), 4)
        self.assertTrue(all(len(x) == len(entete) for x in lignes))
        self.assertEqual(lignes[2][entete.index("nvme0n1_util")], "")
        self.assertRegex(lignes[1][0], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]")
        self.assertTrue(lignes[1][1].isdigit())

    def test_csv_non_inscriptible(self):
        a = hote_complet(self)
        code, _o, erreur, systeme = lancer_main(
            self,
            a,
            ["--duration", "30", "--csv", a.chemin("/absent/x/y.csv")],
        )
        self.assertEqual(code, 2)
        self.assertIn("CSV", erreur)
        self.assertEqual(systeme.dormis, [])
        self.assertEqual(systeme.appels, [])

    def test_fumee_dans_un_processus_enfant(self):
        """Le vrai Systeme dans un enfant, sous un PATH vide : `--root` ne
        redirige que les lectures, et ni zpool, ni zfs, ni pveversion, ni
        smartctl, ni ionice de la machine de test ne sont atteints."""
        a = hote_complet(self)
        vide = tempfile.mkdtemp(prefix="test-hpa-path-")
        self.addCleanup(shutil.rmtree, vide, True)
        fini = subprocess.run(
            [
                sys.executable,
                "-I",
                FICHIER,
                "--root",
                a.racine,
                "--duration",
                "1",
                "--interval",
                "1",
                "--json",
                "--no-guests",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            env={"PATH": vide, "LANG": "C"},
        )
        self.assertEqual(fini.returncode, 0, fini.stderr)
        donnees = json.loads(fini.stdout)
        self.assertEqual(donnees["schema"], 1)
        self.assertEqual(donnees["facts"]["pve"], "")
        self.assertIn("not a Proxmox VE host (pveversion not found)", donnees["notes"])
        self.assertEqual((donnees["zfs"] or {}).get("pools", {}), {})

    def test_top_limite_les_invites(self):
        a = hote_complet(self)
        code, sortie, _e, _s = lancer_main(
            self, a, ["--duration", "20", "--interval", "10", "--top", "1"]
        )
        self.assertEqual(code, 0)
        lignes = sortie.splitlines()
        debut = next(i for i, x in enumerate(lignes) if x.startswith("GUESTS"))
        fin = lignes.index("", debut)
        section = lignes[debut:fin]
        self.assertIn("the 1 busiest", section[0])
        noms = [x for x in section if "ct-web" in x or "vm-demo" in x]
        self.assertEqual(len(noms), 1)

    def test_aide(self):
        sortie = io.StringIO()
        with mock.patch("sys.stdout", sortie):
            self.assertEqual(hpa.main(["--help"]), 0)
        self.assertIn("--duration", sortie.getvalue())
        self.assertNotIn("--root", sortie.getvalue())
        self.assertIn(
            "Without --apply it changes no setting",
            " ".join(sortie.getvalue().split()),
        )


# ----------------------------------------------------------------------- #
# 45. Robustesse : CSV en panne, commandes sans réponse, mémoire bornée
# ----------------------------------------------------------------------- #
class FichierQuiLache:
    """Un fichier dont l'écriture lève OSError (disque plein) à partir de
    la `bonnes + 1`-ième ; sa fermeture échoue aussi tant qu'une écriture
    a échoué, comme un tampon qui ne se vide plus."""

    def __init__(self, bonnes=0):
        self.bonnes = bonnes
        self.lignes = []
        self.echec = False
        self.ferme = False

    def write(self, texte):
        if len(self.lignes) >= self.bonnes:
            self.echec = True
            raise OSError(28, "No space left on device")
        self.lignes.append(texte)
        return len(texte)

    def flush(self):
        if self.echec:
            raise OSError(28, "No space left on device")

    def close(self):
        self.ferme = True
        if self.echec:
            raise OSError(28, "No space left on device")


class TestCsvEnPanne(unittest.TestCase):
    def lancer(self, fichier, args=("--json",)):
        a = hote_complet(self)
        chemin_csv = os.path.join(a.racine, "x.csv")
        vrai_open = open

        def ouvrir(chemin, mode="r", *reste, **nommes):
            if chemin == chemin_csv:
                self.assertEqual(mode, "w")
                return fichier
            return vrai_open(chemin, mode, *reste, **nommes)

        with mock.patch.object(hpa, "open", ouvrir, create=True):
            return lancer_main(
                self,
                a,
                ["--duration", "30", "--interval", "10", "--csv", chemin_csv]
                + list(args),
            )

    def test_panne_en_cours_de_mesure_le_rapport_sort(self):
        fichier = FichierQuiLache(bonnes=2)
        code, sortie, erreur, systeme = self.lancer(fichier)
        self.assertEqual(code, 0)
        donnees = json.loads(sortie)
        self.assertEqual(donnees["samples"], 3)
        self.assertEqual(len(systeme.dormis), 3)
        self.assertEqual(erreur.count("CSV disabled"), 1)
        self.assertTrue(
            any("CSV file" in n and "incomplete" in n for n in donnees["notes"])
        )
        self.assertEqual(len(fichier.lignes), 2)
        self.assertTrue(fichier.ferme)

    def test_panne_des_l_entete(self):
        fichier = FichierQuiLache(bonnes=0)
        code, sortie, erreur, _s = self.lancer(fichier, args=())
        self.assertEqual(code, 0)
        self.assertIn("VERDICT", sortie)
        self.assertNotIn("Samples written to", sortie)
        self.assertIn("incomplete", sortie)
        self.assertEqual(erreur.count("CSV disabled"), 1)

    def test_panne_a_la_fermeture_seulement(self):
        class FermetureEnPanne(FichierQuiLache):
            def close(self):
                self.ferme = True
                raise OSError(5, "Input/output error")

        fichier = FermetureEnPanne(bonnes=100)
        code, sortie, erreur, _s = self.lancer(fichier)
        self.assertEqual(code, 0)
        self.assertEqual(len(fichier.lignes), 4)
        self.assertTrue(any("incomplete" in n for n in json.loads(sortie)["notes"]))
        self.assertEqual(erreur.count("CSV disabled"), 1)

    def test_la_mesure_continue_sans_le_csv(self):
        a = hote_complet(self)
        erreur = io.StringIO()
        ecrivain = hpa.EcrivainCsv(FichierQuiLache(bonnes=1), ["sda"], erreur)
        systeme = FauxSysteme(apres_dormir=lambda k: ecrire_compteurs(a, k))
        echantillons, interrompu, _d = hpa.echantillonner(
            a.racine,
            systeme,
            hpa.Blocs(a.racine),
            40,
            10,
            False,
            ecrivain,
            erreur,
        )
        self.assertEqual(len(echantillons), 4)
        self.assertFalse(interrompu)
        self.assertIn("No space left", ecrivain.panne)
        self.assertEqual(erreur.getvalue().count("CSV disabled"), 1)


class FauxPopen:
    """Un enfant qui ne répond pas : communicate dépasse son délai, et
    l'attente après KILL aussi, comme un processus en sommeil non
    interruptible."""

    def __init__(self, sortie=None, immortel=True):
        self.sortie = sortie
        self.immortel = immortel
        self.returncode = None
        self.tue = False
        self.attentes = []
        self.stdout = io.StringIO()
        self.stderr = None

    def __call__(self, argv, **options):
        self.argv = argv
        self.options = options
        return self

    def communicate(self, timeout=None):
        self.attentes.append(("communicate", timeout))
        if self.sortie is None:
            raise subprocess.TimeoutExpired(self.argv, timeout)
        self.returncode = 0
        return self.sortie, None

    def kill(self):
        self.tue = True

    def wait(self, timeout=None):
        self.attentes.append(("wait", timeout))
        if self.immortel:
            raise subprocess.TimeoutExpired(self.argv, timeout)
        self.returncode = -9
        return -9


class TestRechercheBinaires(unittest.TestCase):
    """zpool, zfs et smartctl vivent dans /usr/sbin ou /sbin, hors du PATH
    d'un compte non root : ces dossiers sont ajoutés à la recherche et la
    commande est lancée par son chemin absolu."""

    def executable(self, dossier, nom):
        p = os.path.join(dossier, nom)
        with open(p, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n")
        os.chmod(p, 0o755)
        return p

    def dossiers(self, n):
        res = []
        for _i in range(n):
            d = tempfile.mkdtemp(prefix="test-hpa-bin-")
            self.addCleanup(shutil.rmtree, d, True)
            res.append(d)
        return res

    def test_dossiers_d_administration_par_defaut(self):
        self.assertEqual(hpa.CHEMINS_ADMIN, ("/usr/sbin", "/sbin"))

    def test_trouve_hors_du_path_herite(self):
        path, admin = self.dossiers(2)
        attendu = self.executable(admin, "zpool")
        with mock.patch.object(hpa, "CHEMINS_ADMIN", (admin,)):
            self.assertEqual(hpa.trouver_binaire("zpool", path), attendu)
            self.assertEqual(hpa.trouver_binaire("zpool", ""), attendu)
            self.assertIsNone(hpa.trouver_binaire("smartctl", path))

    def test_le_path_herite_passe_d_abord(self):
        path, admin = self.dossiers(2)
        attendu = self.executable(path, "zpool")
        self.executable(admin, "zpool")
        with mock.patch.object(hpa, "CHEMINS_ADMIN", (admin,)):
            self.assertEqual(hpa.trouver_binaire("zpool", path), attendu)

    def test_path_herite_par_defaut(self):
        path, admin = self.dossiers(2)
        attendu = self.executable(admin, "zpool")
        with mock.patch.object(hpa, "CHEMINS_ADMIN", (admin,)):
            with mock.patch.dict(os.environ, {"PATH": path}):
                self.assertEqual(hpa.trouver_binaire("zpool"), attendu)
            with mock.patch.dict(os.environ, clear=True):
                self.assertEqual(hpa.trouver_binaire("zpool"), attendu)

    def test_systeme_lance_le_chemin_absolu(self):
        path, admin = self.dossiers(2)
        attendu = self.executable(admin, "zpool")
        faux = FauxPopen(sortie="tank\n")
        systeme = hpa.Systeme(popen=faux)
        with mock.patch.object(hpa, "CHEMINS_ADMIN", (admin,)):
            with mock.patch.dict(os.environ, {"PATH": path}):
                self.assertEqual(systeme.which("zpool"), attendu)
                self.assertEqual(
                    systeme.lancer(["zpool", "list", "-H"], 5),
                    (0, "tank\n"),
                )
        self.assertEqual(faux.argv, [attendu, "list", "-H"])

    def test_introuvable_rien_n_est_lance(self):
        (path,) = self.dossiers(1)
        faux = FauxPopen(sortie="")
        systeme = hpa.Systeme(popen=faux)
        with mock.patch.object(hpa, "CHEMINS_ADMIN", (path,)):
            with mock.patch.dict(os.environ, {"PATH": path}):
                self.assertEqual(systeme.lancer(["zpool", "list"]), (None, ""))
        self.assertFalse(hasattr(faux, "argv"))


class TestCommandeBornee(unittest.TestCase):
    def test_enfant_sans_reponse_abandonne_apres_une_attente_bornee(self):
        faux = FauxPopen()
        systeme = hpa.Systeme(popen=faux)
        argv = [sys.executable, "status"]
        self.assertEqual(systeme.lancer(argv, 20), (None, ""))
        self.assertTrue(faux.tue)
        self.assertEqual(
            faux.attentes,
            [("communicate", 20), ("wait", hpa.ATTENTE_KILL_S)],
        )
        self.assertTrue(faux.stdout.closed)
        self.assertEqual(systeme.sans_reponse, [(argv, 20)])

    def test_reponse_dans_le_delai(self):
        faux = FauxPopen(sortie="ONLINE\n")
        systeme = hpa.Systeme(popen=faux)
        self.assertEqual(systeme.lancer([sys.executable, "x"], 5), (0, "ONLINE\n"))
        self.assertFalse(faux.tue)
        self.assertEqual(faux.attentes, [("communicate", 5)])
        self.assertEqual(faux.options["stdin"], subprocess.DEVNULL)
        self.assertEqual(systeme.sans_reponse, [])

    def test_arriere_plan_sans_reponse_abandonne_et_note(self):
        faux = FauxPopen()
        systeme = hpa.Systeme(popen=faux)
        argv = [sys.executable, "iostat"]
        proc = systeme.demarrer(argv)
        self.assertIs(proc, faux)
        self.assertEqual(faux.argv[1:], ["iostat"])
        self.assertEqual(faux.options["stdin"], subprocess.DEVNULL)
        self.assertEqual(systeme.recolter(proc, argv, 20), (None, ""))
        self.assertTrue(faux.tue)
        self.assertEqual(
            faux.attentes,
            [("communicate", 20), ("wait", hpa.ATTENTE_KILL_S)],
        )
        self.assertEqual(systeme.sans_reponse, [(argv, 20)])

    def test_arriere_plan_reponse_dans_le_delai(self):
        faux = FauxPopen(sortie="tank 1 2\n")
        systeme = hpa.Systeme(popen=faux)
        argv = [sys.executable, "iostat"]
        proc = systeme.demarrer(argv)
        self.assertEqual(systeme.recolter(proc, argv), (0, "tank 1 2\n"))
        self.assertEqual(faux.attentes, [("communicate", hpa.DELAI_COMMANDE_S)])
        self.assertFalse(faux.tue)
        self.assertEqual(systeme.sans_reponse, [])

    def test_arriere_plan_arrete_ou_absent(self):
        faux = FauxPopen(immortel=False)
        systeme = hpa.Systeme(popen=faux)
        systeme.arreter(systeme.demarrer([sys.executable, "iostat"]))
        self.assertTrue(faux.tue)
        self.assertEqual(faux.attentes, [("wait", hpa.ATTENTE_KILL_S)])
        self.assertTrue(faux.stdout.closed)

        def refuse(argv, **options):
            raise OSError("exec format error")

        self.assertIsNone(
            hpa.Systeme(popen=refuse).demarrer([sys.executable, "iostat"])
        )
        rien = FauxPopen()
        with mock.patch.object(hpa, "trouver_binaire", return_value=None):
            self.assertIsNone(hpa.Systeme(popen=rien).demarrer(["zpool", "iostat"]))
        self.assertFalse(hasattr(rien, "argv"))

    def test_terminer_envoie_sigint_puis_lit(self):
        faux = FauxPopen(sortie="bilan\n")
        signaux = []
        faux.send_signal = signaux.append
        systeme = hpa.Systeme(popen=faux)
        argv = [sys.executable, "traceur"]
        proc = systeme.demarrer(argv)
        self.assertEqual(systeme.terminer(proc, argv, 7), (0, "bilan\n"))
        self.assertEqual(signaux, [signal.SIGINT])
        self.assertEqual(faux.attentes, [("communicate", 7)])
        muet = FauxPopen()
        muet.send_signal = signaux.append
        systeme.popen = muet
        proc = systeme.demarrer(argv)
        self.assertEqual(systeme.terminer(proc, argv), (None, ""))
        self.assertTrue(muet.tue)
        self.assertEqual(muet.attentes[0], ("communicate", hpa.ATTENTE_ARRET_S))

    def test_lecture_continue_ne_bloque_pas_la_commande(self):
        """Une commande qui écrit plus qu'un tube n'en contient finit sans
        être lue par `recolter` : sa Vidange vide le tube pendant qu'elle
        tourne. Au-delà de `maxi`, les lignes sont comptées."""
        systeme = hpa.Systeme()
        code = (
            "import sys\n"
            "for i in range(4000):\n"
            "    sys.stdout.write('%05d ' % i + 'x' * 60 + '\\n')\n"
        )
        argv = [sys.executable, "-I", "-c", code]
        with mock.patch.object(hpa, "VIDANGE_LIGNES_MAX", 3000):
            proc = systeme.demarrer(argv, continu=True)
        self.addCleanup(hpa.abandonner, proc)
        # Sans lecture en continu, 260 Kio bloqueraient l'enfant ici.
        self.assertEqual(proc.wait(timeout=30), 0)
        code_sortie, sortie = systeme.recolter(proc, argv, 5)
        self.assertEqual(code_sortie, 0)
        lignes = sortie.splitlines()
        self.assertEqual(len(lignes), 3000)
        self.assertTrue(lignes[0].startswith("00000 "))
        self.assertEqual(proc.vidange.coupees, 1000)

    def test_lecture_continue_sans_reponse_abandonnee(self):
        faux = FauxPopen()
        systeme = hpa.Systeme(popen=faux)
        argv = [sys.executable, "traceur"]
        proc = systeme.demarrer(argv, continu=True)
        self.assertIsInstance(proc.vidange, hpa.Vidange)
        self.assertEqual(systeme.recolter(proc, argv, 3), (None, ""))
        self.assertTrue(faux.tue)
        self.assertEqual(faux.attentes[0], ("wait", 3))
        self.assertEqual(systeme.sans_reponse, [(argv, 3)])

    def test_note_du_rapport(self):
        a = hote_complet(self)
        systeme = FauxSysteme(
            {("pveversion",): (0, "pve-manager/8.2.2\n")},
            binaires=("zpool", "pveversion"),
            muettes=(CMD_LIST,),
        )
        code, sortie, _e, _s = lancer_main(
            self,
            a,
            ["--duration", "10", "--interval", "10", "--json"],
            systeme,
        )
        self.assertEqual(code, 0)
        notes = json.loads(sortie)["notes"]
        self.assertTrue(
            any(
                n.startswith("zpool list -H") and "did not answer within 20 s" in n
                for n in notes
            ),
            notes,
        )


class TestMemoireBornee(unittest.TestCase):
    """Sur un hyperviseur chargé, les interfaces d'invités et les volumes
    zd se comptent par centaines : un échantillon garde une taille bornée
    par les interfaces et disques de l'hôte."""

    def instantanes(self, k):
        net = {"eno1": (1024 * k, 0, 0, 0)}
        disques = {"sda": compteurs_disque(10 * k, 10 * k, 0, 0, 100 * k)}
        for i in range(100):
            for prefixe in ("tap", "fwbr", "fwpr", "fwln"):
                net["%s%di0" % (prefixe, 100 + i)] = (1024 * k, 0, k, 0)
        for i in range(200):
            disques["zd%d" % (16 * i)] = compteurs_disque(k, k, 0, 0, 100 * k * (i % 2))
        return instant(10 * k, net=net, disks=disques)

    def test_un_echantillon_ne_grossit_pas_avec_les_invites(self):
        types = {"sda": "HDD"}
        types.update({"zd%d" % (16 * i): "virtual" for i in range(200)})
        cumul = hpa.CumulVirtuels(FauxBlocs(types))
        echantillons = []
        for k in range(1, 4):
            r = hpa.taux(self.instantanes(k - 1), self.instantanes(k))
            cumul.retirer(r)
            echantillons.append(r)
            self.assertEqual(sorted(r["net"]), ["eno1", hpa.GROUPE_INVITES])
            self.assertEqual(list(r["disks"]), ["sda"])
            groupe = r["net"][hpa.GROUPE_INVITES]
            self.assertAlmostEqual(groupe["rx_kib_s"], 400 / 10.0)
            self.assertEqual(groupe["errors"], 400)
        self.assertEqual(len(cumul.cumuls), 200)
        self.assertEqual(cumul.cumuls["zd16"]["n"], 3)
        res = hpa.analyser_disques(
            echantillons, faits(), FauxBlocs(types), hpa.Conseils(), cumul
        )
        self.assertNotIn("zd0", res)
        self.assertAlmostEqual(res["zd16"]["util_avg"], 1.0)
        self.assertIsNone(res["zd16"]["util_p95"])
        self.assertIsNone(res["zd16"]["level"])
        self.assertEqual(len(res), 101)

    def test_la_boucle_resume_les_volumes_zd(self):
        a = hote_complet(self)
        a.disque("zd0", physique=False)

        def zd(k):
            with open(a.chemin("/proc/diskstats"), "a") as f:
                f.write(
                    ligne_disque("zd0", [k, 0, 8 * k, k, 0, 0, 0, 0, 0, 500 * k, 0])
                )

        zd(0)
        systeme = FauxSysteme(apres_dormir=lambda k: (ecrire_compteurs(a, k), zd(k)))
        blocs = hpa.Blocs(a.racine)
        cumul = hpa.CumulVirtuels(blocs)
        echantillons, _i, _d = hpa.echantillonner(
            a.racine,
            systeme,
            blocs,
            20,
            10,
            False,
            None,
            io.StringIO(),
            cumul,
        )
        self.assertEqual(len(echantillons), 2)
        self.assertFalse(any("zd0" in r["disks"] for r in echantillons))
        self.assertTrue(all("sda" in r["disks"] for r in echantillons))
        self.assertEqual(cumul.cumuls["zd0"]["n"], 2)
        self.assertAlmostEqual(cumul.lignes()["zd0"]["util_avg"], 5.0)

    def test_le_groupe_d_invites_reste_une_ligne_d_invites(self):
        """Les erreurs comptées sur les interfaces d'invités ne relèvent
        jamais le verdict du réseau."""
        r = hpa.taux(self.instantanes(0), self.instantanes(1))
        res, verdict = hpa.analyser_reseau([r], Arbre(self).racine)
        self.assertEqual(res[hpa.GROUPE_INVITES]["kind"], "guest")
        self.assertEqual(res[hpa.GROUPE_INVITES]["errors"], 400)
        self.assertEqual(res[hpa.GROUPE_INVITES]["level"], "ok")
        self.assertEqual(verdict["level"], "ok")


# ----------------------------------------------------------------------- #
# 46. Fichier unique, Python 3.7
# ----------------------------------------------------------------------- #
STDLIB_37 = {
    "__future__",
    "argparse",
    "base64",
    "csv",
    "datetime",
    "glob",
    "json",
    "math",
    "os",
    "re",
    "shlex",
    "shutil",
    "signal",
    "socket",
    "stat",
    "subprocess",
    "sys",
    "threading",
    "time",
}


class TestFichierUnique(unittest.TestCase):
    def setUp(self):
        with open(FICHIER, encoding="utf-8") as f:
            self.source = f.read()
        self.arbre = ast.parse(self.source)

    def test_imports_de_la_bibliotheque_standard_seulement(self):
        modules = set()
        for noeud in ast.walk(self.arbre):
            if isinstance(noeud, ast.Import):
                modules.update(a.name.split(".")[0] for a in noeud.names)
            elif isinstance(noeud, ast.ImportFrom):
                self.assertEqual(noeud.level, 0)
                modules.add((noeud.module or "").split(".")[0])
        self.assertLessEqual(modules, STDLIB_37)
        self.assertFalse(any(m.startswith("script") for m in modules))
        self.assertNotIn("todo_i18n", self.source)

    def test_aucun_travail_a_l_import(self):
        """Le menu importe le module pour valider une durée : au niveau du
        module, rien que des définitions, la docstring et le garde
        `__main__`."""
        permis = (
            ast.Import,
            ast.ImportFrom,
            ast.Assign,
            ast.FunctionDef,
            ast.ClassDef,
        )
        for noeud in self.arbre.body[1:-1]:
            self.assertIsInstance(noeud, permis, ast.dump(noeud)[:80])
        self.assertIsInstance(self.arbre.body[-1], ast.If)

    def appelants(self, nom):
        """Les fonctions et méthodes du module qui appellent `nom`."""
        trouves = set()
        for noeud in ast.walk(self.arbre):
            if not isinstance(noeud, ast.FunctionDef):
                continue
            for appel in ast.walk(noeud):
                if isinstance(appel, ast.Call) and (
                    getattr(appel.func, "id", "") == nom
                    or getattr(appel.func, "attr", "") == nom
                ):
                    trouves.add(noeud.name)
        return trouves

    def test_lecture_seule(self):
        """Sans --apply, aucun réglage n'est écrit : un seul open() en
        écriture (le CSV demandé) ; les écritures de réglages
        (`appliquer_reglage`, `ecrire_annulation`) ne partent que de
        `_appliquer_main`, appelé une seule fois, sous `if args.apply`, et
        `ecrire_parametre` ne sert ailleurs qu'à task_delayacct. Le
        comportement le confirme : TestApplication.test_sans_apply_rien_
        n_est_ecrit et test_apply_sans_confirmation_rien_n_est_ecrit."""
        ouvertures = re.findall(r"open\([^)]*\"w\"", self.source)
        self.assertEqual(len(ouvertures), 1)
        self.assertEqual(self.appelants("appliquer_reglage"), {"_appliquer_main"})
        self.assertEqual(self.appelants("ecrire_annulation"), {"_appliquer_main"})
        self.assertEqual(
            self.appelants("ecrire_parametre"),
            {"appliquer_reglage", "demarrer", "restaurer"},
        )
        self.assertEqual(self.appelants("_appliquer_main"), {"_main"})
        gardes = [
            n
            for n in ast.walk(self.arbre)
            if isinstance(n, ast.If)
            and isinstance(n.test, ast.Attribute)
            and n.test.attr == "apply"
            and getattr(n.test.value, "id", "") == "args"
            and any(
                isinstance(a, ast.Call)
                and getattr(a.func, "id", "") == "_appliquer_main"
                for a in ast.walk(n)
            )
        ]
        self.assertEqual(len(gardes), 1)
        self.assertEqual(self.source.count("_appliquer_main("), 2)

    def test_ecritures_nommees(self):
        """Les seules fonctions qui écrivent : le CSV demandé (_main), le
        fichier d'état et son dossier, un paramètre du noyau
        (task_delayacct, ou un réglage de --apply), le script
        d'annulation de --apply, et /dev/null mis à la place d'une sortie
        standard rompue. Une
        écriture ajoutée ailleurs fait échouer ce test : elle doit être
        décidée, documentée dans l'en-tête, puis ajoutée ici."""
        gestes = {
            "O_WRONLY",
            "O_RDWR",
            "O_CREAT",
            "replace",
            "rename",
            "unlink",
            "remove",
            "rmdir",
            "chmod",
            "chown",
            "makedirs",
            "mkdir",
            "rmtree",
            "symlink",
            "truncate",
        }
        ecrivains = set()
        for fonction in self.arbre.body:
            if isinstance(fonction, ast.ClassDef):
                corps = [n for n in fonction.body if isinstance(n, ast.FunctionDef)]
            elif isinstance(fonction, ast.FunctionDef):
                corps = [fonction]
            else:
                continue
            for f in corps:
                for noeud in ast.walk(f):
                    ecrit = (
                        isinstance(noeud, ast.Attribute)
                        and noeud.attr in gestes
                        and getattr(noeud.value, "id", "") in ("os", "shutil")
                    )
                    if (
                        isinstance(noeud, ast.Call)
                        and getattr(noeud.func, "id", "") == "open"
                    ):
                        modes = [
                            a.value
                            for a in noeud.args[1:]
                            if isinstance(a, ast.Constant)
                        ]
                        ecrit = ecrit or any(
                            isinstance(m, str) and set(m) & set("wax+") for m in modes
                        )
                    if ecrit:
                        ecrivains.add(f.name)
        self.assertEqual(
            ecrivains,
            {
                "_main",
                "_silencer_sortie",
                "ecrire_etat",
                "_dossier_etat_sur",
                "retirer_etat",
                "ecrire_parametre",
                "ecrire_annulation",
            },
        )

    def test_entete_et_executable(self):
        self.assertTrue(self.source.startswith("#!/usr/bin/env python3\n"))
        self.assertIn("TechnoLibre", self.source.splitlines()[1])
        self.assertTrue(os.access(FICHIER, os.X_OK))


# ----------------------------------------------------------------------- #
# Profil d'hôte : --profile, lecteur interne, parité avec lib_ops/profil
# ----------------------------------------------------------------------- #
PROFIL_COMPLET = {
    "version": 1,
    "host": "local",
    "host_perf_audit": {
        "duration": "10m",
        "interval": 2.5,
        "no_guests": True,
        "top": 3,
        "verbose": False,
    },
}

# Les `dest` propres à l'audit : celles que la parité compare.
DESTS_AUDIT = sorted(
    action.dest
    for action in hpa.construire_parseur()._actions
    if action.dest not in ("help", "profile")
)


class ProfilCase(unittest.TestCase):
    def setUp(self):
        # Sous la couture armée par setUpModule : jamais le vrai dossier.
        self.dossier = tempfile.mkdtemp(prefix="host-", dir=profil.racine_profils())
        self.addCleanup(shutil.rmtree, self.dossier, True)

    def ecrire(self, doc, nom="local.json", mode=0o644):
        chemin = os.path.join(self.dossier, nom)
        with open(chemin, "w", encoding="utf-8") as f:
            f.write(doc if isinstance(doc, str) else json.dumps(doc))
        os.chmod(chemin, mode)
        return chemin

    def lire(self, argv):
        """(args, stderr) de `lire_arguments(argv)`."""
        erreur = io.StringIO()
        with mock.patch("sys.stderr", erreur):
            args = hpa.lire_arguments(argv)
        return args, erreur.getvalue()

    def refus(self, argv):
        """Le message d'un refus en code 2."""
        erreur = io.StringIO()
        with mock.patch("sys.stderr", erreur):
            with self.assertRaises(SystemExit) as fin:
                hpa.lire_arguments(argv)
        self.assertEqual(fin.exception.code, 2)
        return erreur.getvalue()


class TestProfil(ProfilCase):
    def test_valeurs_du_profil_appliquees(self):
        chemin = self.ecrire(PROFIL_COMPLET)
        args, _e = self.lire(["--profile", chemin])
        self.assertEqual(args.duration, 600)
        self.assertEqual(args.interval, 2.5)
        self.assertIs(args.no_guests, True)
        self.assertEqual(args.top, 3)
        self.assertIs(args.verbose, False)
        self.assertEqual(args.profil["path"], chemin)
        self.assertEqual(
            args.profil["values"],
            [
                ("--duration", "10m"),
                ("--interval", 2.5),
                ("--no-guests", True),
                ("--top", 3),
                ("--verbose", False),
            ],
        )
        self.assertEqual(args.profil["warnings"], [])

    def test_nombres_en_texte_ou_en_json(self):
        chemin = self.ecrire(
            {"version": 1, "host_perf_audit": {"duration": 90, "top": "4"}}
        )
        args, _e = self.lire(["--profile", chemin])
        self.assertEqual((args.duration, args.top), (90, 4))

    def test_la_ligne_de_commande_gagne(self):
        chemin = self.ecrire(PROFIL_COMPLET)
        args, _e = self.lire(["--duration", "30", "--profile", chemin, "--top=5"])
        self.assertEqual((args.duration, args.top), (30, 5))
        self.assertEqual(args.interval, 2.5)
        self.assertIn(
            "--duration: the command line wins over the profile",
            args.profil["warnings"],
        )
        self.assertNotIn("--top", [option for option, _b in args.profil["values"]])

    def test_valeur_remplacee_non_validee(self):
        """Une valeur que la ligne de commande remplace n'est pas
        convertie : elle ne peut pas faire échouer la commande."""
        chemin = self.ecrire({"version": 1, "host_perf_audit": {"top": 0}})
        args, _e = self.lire(["--profile", chemin, "--top", "2"])
        self.assertEqual(args.top, 2)

    def test_options_exclues_ignorees(self):
        chemin = self.ecrire(
            {
                "version": 1,
                "host_perf_audit": {
                    "json": True,
                    "csv": "/var/tmp/exemple.csv",
                    "root": "/srv/arbre",
                },
            }
        )
        args, _e = self.lire(["--profile", chemin])
        self.assertIs(args.json, False)
        self.assertIsNone(args.csv)
        self.assertEqual(args.root, "")
        self.assertEqual(args.profil["values"], [])
        for cle in ("json", "csv", "root"):
            with self.subTest(cle=cle):
                self.assertTrue(
                    any(
                        texte.startswith(
                            "host_perf_audit.%s is not a profile setting" % cle
                        )
                        for texte in args.profil["warnings"]
                    )
                )

    def test_cle_inconnue_signalee_puis_ignoree(self):
        chemin = self.ecrire(
            {
                "version": 1,
                "host": "local",
                "host_perf_audit": {"duree": "10m", "top": 2},
                "host_perf_audti": {"top": 9},
                "backup": {"keep_daily": 10},
                "instance": {"db": "exemple_db"},
            }
        )
        args, _e = self.lire(["--profile", chemin])
        self.assertEqual(args.top, 2)
        self.assertEqual(args.duration, 60)
        self.assertEqual(
            args.profil["warnings"],
            [
                "unknown key host_perf_audti, ignored",
                "unknown key host_perf_audit.duree, ignored",
            ],
        )

    def test_refus_inscriptible_par_tous(self):
        chemin = self.ecrire(PROFIL_COMPLET, mode=0o646)
        self.assertIn("writable by every account", self.refus(["--profile", chemin]))

    def test_refus_lien_symbolique(self):
        cible = self.ecrire(PROFIL_COMPLET)
        lien = os.path.join(self.dossier, "lien.json")
        os.symlink(cible, lien)
        self.assertIn("symbolic link refused", self.refus(["--profile", lien]))

    def test_refus_caractere_de_controle_sans_citer_la_valeur(self):
        chemin = self.ecrire(
            {"version": 1, "host_perf_audit": {"duration": "10m\x1b[2J"}}
        )
        message = self.refus(["--profile", chemin])
        self.assertIn("host_perf_audit.duration: control character", message)
        self.assertNotIn("10m", message)
        chemin = self.ecrire({"version": 1, "host": "lo\ncal"}, "hote.json")
        self.assertIn("host: control character", self.refus(["--profile", chemin]))

    def test_refus_du_document(self):
        for nom, contenu, attendu in (
            ("recent", {"version": 2}, "newer ERPLibre (version 2)"),
            ("sans_version", {"host_perf_audit": {}}, "invalid version"),
            ("version_bool", {"version": True}, "invalid version"),
            ("liste", "[1]", "a JSON object is expected"),
            ("json", "{version: 1}", "invalid JSON"),
            ("nan", '{"version": 1, "x": NaN}', "invalid JSON"),
            (
                "groupe",
                {"version": 1, "host_perf_audit": [1]},
                "host_perf_audit: a group is a JSON object",
            ),
            ("absent", None, "file not found"),
        ):
            with self.subTest(nom=nom):
                chemin = os.path.join(self.dossier, nom + ".json")
                if contenu is not None:
                    chemin = self.ecrire(contenu, nom + ".json")
                message = self.refus(["--profile", chemin])
                self.assertIn("Profile %s: " % chemin, message)
                self.assertIn(attendu, message)

    def test_refus_valeur_invalide_nomme_la_cle(self):
        for doc, attendu in (
            ({"top": 0}, "host_perf_audit.top: expected at least 1"),
            ({"duration": "1d"}, "host_perf_audit.duration: "),
            ({"interval": "vite"}, "host_perf_audit.interval: invalid value"),
            ({"no_guests": "yes"}, "host_perf_audit.no_guests: expected true"),
            ({"top": [3]}, "host_perf_audit.top: expected a string"),
            ({"top": True}, "host_perf_audit.top: expected a string"),
        ):
            with self.subTest(doc=doc):
                chemin = self.ecrire({"version": 1, "host_perf_audit": doc})
                self.assertIn(attendu, self.refus(["--profile", chemin]))

    def test_trop_gros(self):
        chemin = self.ecrire(
            '{"version": 1, "host": "%s"}' % ("a" * hpa.PROFIL_TAILLE_MAX)
        )
        self.assertIn("larger than 256 KiB", self.refus(["--profile", chemin]))

    def test_sans_profile_aucun_profil(self):
        """Aucune découverte : un `host/local.json` sous la racine des
        profils n'est pas lu sans `--profile`, et l'audit n'a pas de
        `--no-profile`."""
        dossier = os.path.join(profil.racine_profils(), "host")
        os.makedirs(dossier, exist_ok=True)
        self.addCleanup(shutil.rmtree, dossier, True)
        with open(os.path.join(dossier, "local.json"), "w") as f:
            json.dump(PROFIL_COMPLET, f)
        args, erreur = self.lire([])
        self.assertIsNone(args.profil)
        self.assertEqual((args.duration, args.top), (60, 8))
        self.assertEqual(erreur, "")
        self.assertEqual(hpa.lignes_profil(args.profil), [])
        self.assertIn("unrecognized arguments", self.refus(["--no-profile"]))
        self.assertIn("unrecognized arguments", self.refus(["--profile-unset", "top"]))

    def test_profile_vide(self):
        args, _e = self.lire(["--profile", ""])
        self.assertIsNone(args.profil)

    def test_aide_et_erreur_passent_avant_le_profil(self):
        """Une pré-passe en échec saute le profil : l'aide s'imprime même
        avec un profil refusé, et une erreur de la ligne de commande sort
        une seule fois, sous le message d'argparse."""
        chemin = self.ecrire(PROFIL_COMPLET, mode=0o646)
        sortie = io.StringIO()
        with mock.patch("sys.stdout", sortie):
            with self.assertRaises(SystemExit) as fin:
                hpa.lire_arguments(["--profile", chemin, "--help"])
        self.assertEqual(fin.exception.code, 0)
        self.assertIn("--profile FILE", sortie.getvalue())
        message = self.refus(["--profile", chemin, "--top", "0"])
        self.assertIn("argument --top", message)
        self.assertNotIn("Profile", message)
        self.assertEqual(message.count("error:"), 1)

    def test_parseur_rendu_intact(self):
        parseur = hpa.construire_parseur()
        chemin = self.ecrire(PROFIL_COMPLET)
        avant = [(a.dest, a.default) for a in parseur._actions]
        with mock.patch("sys.stderr", io.StringIO()):
            hpa._appliquer_profil(parseur, ["--profile", chemin])
        self.assertEqual([(a.dest, a.default) for a in parseur._actions], avant)
        self.assertNotIn("error", parseur.__dict__)
        self.assertNotIn("exit", parseur.__dict__)

    def test_lignes_profil(self):
        chemin = self.ecrire(
            {
                "version": 1,
                "host_perf_audit": {
                    "duration": "10m",
                    "no_guests": True,
                    "verbose": False,
                    "x": 1,
                },
            }
        )
        args, _e = self.lire(["--profile", chemin])
        self.assertEqual(
            hpa.lignes_profil(args.profil),
            [
                "Profile: %s - 3 value(s)" % chemin,
                "  --duration 10m (profile)",
                "  --no-guests (profile)",
                "  --verbose false (profile)",
                "Warning: unknown key host_perf_audit.x, ignored",
            ],
        )


class TestProfilDansMain(ProfilCase):
    def test_origine_annoncee_et_valeurs_mesurees(self):
        a = hote_complet(self)
        chemin = self.ecrire(
            {
                "version": 1,
                "host": "local",
                "host_perf_audit": {
                    "duration": 20,
                    "interval": 10,
                    "no_guests": True,
                    "top": 99,
                    "unknown": 1,
                },
            }
        )
        code, sortie, erreur, _s = lancer_main(
            self, a, ["--profile", chemin, "--json", "--top", "1"]
        )
        self.assertEqual(code, 0, erreur)
        self.assertIn("Profile: %s - 3 value(s)" % chemin, erreur)
        self.assertIn("  --duration 20 (profile)", erreur)
        self.assertIn("  --interval 10 (profile)", erreur)
        self.assertIn("  --no-guests (profile)", erreur)
        self.assertIn("Warning: --top: the command line wins", erreur)
        self.assertIn("Warning: unknown key host_perf_audit.unknown", erreur)
        # Les annonces précèdent la mesure.
        self.assertLess(erreur.index("Profile:"), erreur.index("Measuring"))
        donnees = json.loads(sortie)
        self.assertEqual(donnees["interval_s"], 10.0)
        self.assertEqual(donnees["guests_skipped"], "disabled")
        self.assertIn(
            "settings from the profile %s: --duration, --interval,"
            " --no-guests" % chemin,
            donnees["notes"],
        )

    def test_profil_refuse_code_2_sans_mesure(self):
        a = hote_complet(self)
        chemin = self.ecrire({"version": 9})
        with mock.patch("sys.stderr", io.StringIO()) as erreur:
            code, _o, _e, systeme = lancer_main(
                self, a, ["--profile", chemin], compteurs=False
            )
        self.assertEqual(code, 2)
        self.assertEqual(systeme.dormis, [])
        self.assertIn("newer ERPLibre", erreur.getvalue())


class TestParite(ProfilCase):
    """Le lecteur interne et `lib_ops/profil` donnent les mêmes valeurs aux
    `dest` de l'audit, et refusent les mêmes profils en code 2."""

    def par_lib(self, argv):
        parseur = hpa.construire_parseur()
        with mock.patch("sys.stderr", io.StringIO()):
            args, _application = profil.analyser(
                parseur,
                argv,
                profil.GROUPE_HOTE,
                lambda texte: texte,
                profil.RACINE,
                utilise_service=profil.outil("host_perf_audit").avec_service,
            )
        return {dest: getattr(args, dest) for dest in DESTS_AUDIT}

    def par_audit(self, argv):
        args, _e = self.lire(argv)
        return {dest: getattr(args, dest) for dest in DESTS_AUDIT}

    def test_memes_valeurs(self):
        docs = (
            PROFIL_COMPLET,
            {"version": 1, "host": "pve-exemple"},
            {
                "version": 1,
                "host_perf_audit": {
                    "duration": 90,
                    "top": "4",
                    "no_guests": False,
                    "verbose": True,
                    "json": True,
                    "inconnue": 1,
                },
                "backup": {"keep_daily": 3},
            },
        )
        argvs = (
            [],
            ["--top", "5"],
            ["--duration", "30", "--json", "--no-guests"],
            ["--interval", "1", "-v", "--csv", "/var/tmp/exemple.csv"],
        )
        for i, doc in enumerate(docs):
            chemin = self.ecrire(doc, "doc%d.json" % i)
            for argv in argvs:
                argv = ["--profile", chemin] + argv
                with self.subTest(doc=i, argv=argv):
                    self.assertEqual(self.par_audit(argv), self.par_lib(argv))
        self.assertEqual(self.par_audit([]), self.par_lib([]))

    def test_memes_refus(self):
        cas = (
            ({"version": 2}, 0o644),
            ({"version": 1, "host_perf_audit": {"top": 0}}, 0o644),
            ({"version": 1, "host_perf_audit": {"no_guests": 1}}, 0o644),
            ({"version": 1, "host_perf_audit": {"duration": "x"}}, 0o644),
            ({"version": 1, "host_perf_audit": {"top": "\x07"}}, 0o644),
            ({"version": 1, "host_perf_audit": []}, 0o644),
            ("[]", 0o644),
            (PROFIL_COMPLET, 0o646),
        )
        for i, (doc, mode) in enumerate(cas):
            chemin = self.ecrire(doc, "refus%d.json" % i, mode)
            with self.subTest(cas=i):
                self.refus(["--profile", chemin])
                with self.assertRaises(SystemExit) as fin:
                    self.par_lib(["--profile", chemin])
                self.assertEqual(fin.exception.code, 2)
        cible = self.ecrire(PROFIL_COMPLET, "cible.json")
        lien = os.path.join(self.dossier, "lien.json")
        os.symlink(cible, lien)
        self.refus(["--profile", lien])
        with self.assertRaises(SystemExit) as fin:
            self.par_lib(["--profile", lien])
        self.assertEqual(fin.exception.code, 2)

    def test_tables_alignees_sur_la_bibliotheque(self):
        self.assertEqual(hpa.PROFIL_CHAMPS, tuple(profil.CHAMPS[profil.GROUPE_HOTE]))
        self.assertEqual(hpa.PROFIL_GROUPE, profil.GROUPE_HOTE)
        self.assertEqual(hpa.PROFIL_GROUPES, tuple(profil.CHAMPS))
        self.assertEqual(hpa.PROFIL_CLES_DOCUMENT, profil.CLES_DOCUMENT)
        self.assertEqual(hpa.PROFIL_VERSION, profil.VERSION)
        self.assertEqual(hpa.PROFIL_TAILLE_MAX, profil.TAILLE_MAX)
        self.assertEqual(hpa.RE_CONTROLE.pattern, profil.RE_CONTROLE.pattern)
        # Toute option du parser est classée, et les exclues le sont aussi
        # dans la bibliothèque.
        parseur = hpa.construire_parseur()
        for action in parseur._actions:
            with self.subTest(dest=action.dest):
                classe = profil.classer(profil.GROUPE_HOTE, action.dest)
                if action.dest in hpa.PROFIL_CHAMPS:
                    self.assertEqual(classe, "F")
                else:
                    self.assertIn(action.dest, hpa.PROFIL_EXCLUES)
                    self.assertEqual(classe, "X")
        self.assertLessEqual(
            set(hpa.PROFIL_EXCLUES), {a.dest for a in parseur._actions}
        )


# ----------------------------------------------------------------------- #
# Invités sur ZFS : compteurs objset, tri, invité nommé pour le SSD
# ----------------------------------------------------------------------- #
def ecrire_objset(arbre, pool_, numero, dataset, compteurs=(0, 0, 0, 0)):
    """Un fichier objset-0x… inventé : `compteurs` = (reads, nread, writes,
    nwritten), écrits dans l'ordre du noyau (writes d'abord)."""
    reads, nread, writes, nwritten = compteurs
    arbre.ecrire(
        "/proc/spl/kstat/zfs/%s/objset-0x%x" % (pool_, numero),
        "38 1 0x01 7 2160 5278429380 7461316066\n"
        "name                            type data\n"
        "dataset_name                    7    %s\n"
        "writes                          4    %d\n"
        "nwritten                        4    %d\n"
        "reads                           4    %d\n"
        "nread                           4    %d\n"
        "nunlinks                        4    0\n"
        "nunlinked                       4    0\n"
        % (dataset, writes, nwritten, reads, nread),
    )


def compteurs_invite(cpu_usec, zfs=None, octets=0):
    return {
        "kind": "lxc",
        "cpu_usec": cpu_usec,
        "mem": GIB,
        "mem_max": None,
        "io_rbytes": octets,
        "io_wbytes": 0,
        "io_some_us": 0,
        "zfs": zfs,
    }


class TestObjsetInvites(unittest.TestCase):
    """io.stat ne voit rien de ZFS : le débit et les opérations d'un invité
    viennent des compteurs objset de ses datasets."""

    def test_lecteur_objset(self):
        a = Arbre(self)
        ecrire_objset(a, "tank", 0x36, "tank/vm-120-disk-0", (1, 2, 3, 4))
        with open(a.chemin("/proc/spl/kstat/zfs/tank/objset-0x36")) as f:
            texte = f.read()
        self.assertEqual(
            hpa.analyser_objset(texte), ("tank/vm-120-disk-0", [1, 2, 3, 4])
        )
        self.assertIsNone(hpa.analyser_objset("name type data\n"))

    def test_sommes_par_invite_et_pools(self):
        a = Arbre(self)
        ecrire_objset(a, "tank", 0x36, "tank/vm-120-disk-0", (10, 100, 20, 200))
        ecrire_objset(a, "tank", 0x37, "tank/vm-120-disk-1", (1, 10, 2, 20))
        ecrire_objset(a, "rpool", 0x40, "rpool/data/subvol-101-disk-0", (5, 50, 6, 60))
        ecrire_objset(
            a, "rpool", 0x41, "rpool/data/vm-120-state-avant", (0, 0, 1, 1000)
        )
        ecrire_objset(a, "rpool", 0x42, "rpool/ROOT/pve-1", (9, 9, 9, 9))
        ecrire_objset(a, "rpool", 0x43, "rpool/data/vm-1200", (9, 9, 9, 9))
        self.assertEqual(
            hpa.compteurs_objset(a.racine),
            {"120": [11, 110, 23, 1220], "101": [5, 50, 6, 60]},
        )
        self.assertEqual(
            hpa.pools_invites(a.racine),
            {"120": ["rpool", "tank"], "101": ["rpool"]},
        )

    def test_quatre_entiers_par_invite_quel_que_soit_le_nombre_de_disques(
        self,
    ):
        a = hote_complet(self)
        for i in range(30):
            ecrire_objset(a, "tank", 0x100 + i, "tank/vm-120-disk-%d" % i, (1, 1, 1, 1))
        r = hpa.instantane(a.racine, FauxSysteme(), hpa.Blocs(a.racine), True)
        self.assertEqual(r["guests"]["120"]["zfs"], [30, 30, 30, 30])
        self.assertIsNone(r["guests"]["101"]["zfs"])
        sans = hpa.instantane(a.racine, FauxSysteme(), hpa.Blocs(a.racine), False)
        self.assertEqual(sans["guests"], {})

    def test_taux_tri_et_colonnes(self):
        avant = {
            "101": compteurs_invite(0),
            "120": compteurs_invite(0, [0, 0, 0, 0]),
            "130": compteurs_invite(0, [0, 0, 0, 0]),
        }
        apres = {
            "101": compteurs_invite(10**6, octets=50 * 2**20),
            "120": compteurs_invite(10**6, [100, 10 * 2**20, 300, 30 * 2**20]),
            "130": compteurs_invite(10**6, [10, 2**20, 10, 2**20]),
        }
        r = hpa._taux_invites(avant, apres, 10.0)
        self.assertAlmostEqual(r["120"]["zfs_r_s"], 10.0)
        self.assertAlmostEqual(r["120"]["zfs_w_s"], 30.0)
        self.assertAlmostEqual(r["120"]["zfs_bytes_s"], 4 * 2**20)
        self.assertIsNone(r["101"]["zfs_bytes_s"])
        lignes = hpa.analyser_invites([ech(guests=r)], {}, {"120": ["tank"]})
        # 101 a le plus gros débit, mais sans opérations il passe après.
        self.assertEqual([x["vmid"] for x in lignes], ["120", "130", "101"])
        par = {x["vmid"]: x for x in lignes}
        self.assertEqual(par["120"]["io_source"], "zfs")
        self.assertAlmostEqual(par["120"]["writes_s_avg"], 30.0)
        self.assertEqual(par["120"]["pools"], ["tank"])
        self.assertEqual(par["101"]["io_source"], "cgroup")
        self.assertIsNone(par["101"]["writes_s_avg"])
        self.assertAlmostEqual(par["101"]["io_bytes_s_avg"], 5 * 2**20)
        self.assertEqual(par["101"]["pools"], [])
        texte = "\n".join(hpa._texte_invites(lignes, None, 8))
        self.assertIn("writes/s", texte)
        self.assertIn("ZFS counters of its datasets", texte)
        self.assertIn("ARC hits included", texte)

    def test_compteur_objset_qui_recule_garde_l_invite(self):
        r = hpa._taux_invites(
            {"120": compteurs_invite(0, [10, 10, 10, 10])},
            {"120": compteurs_invite(10**6, [5, 10, 10, 10])},
            10.0,
        )
        self.assertAlmostEqual(r["120"]["cpu"], 10.0)
        self.assertIsNone(r["120"]["zfs_bytes_s"])

    def test_reponse_ssd_nomme_l_invite_du_pool_rotatif(self):
        disques_faits = {
            "sda": info_disque("HDD"),
            "nvme0n1": info_disque("NVMe"),
        }
        zfs = {
            "pools": {
                "tank": pool(["sda"], ["HDD"]),
                "rpool": pool(["nvme0n1"], ["NVMe"]),
            }
        }

        def invite(vmid, ops, pools, octets=None):
            return {
                "vmid": vmid,
                "reads_s_avg": ops,
                "writes_s_avg": None if ops is None else 0.0,
                "io_bytes_s_avg": (ops or 0) * 4096 if octets is None else octets,
                "pools": pools,
            }

        for invites, attendu in (
            (
                [
                    invite("130", 500.0, ["rpool"]),
                    invite("120", 50.0, ["tank"]),
                ],
                "120",
            ),
            (
                [invite("130", 0.0, ["tank"]), invite("120", 0.0, ["tank"])],
                None,
            ),
            ([invite("140", None, [], octets=1e6)], "140"),
            (
                [
                    invite("130", 500.0, ["rpool"]),
                    invite("140", None, [], octets=1e6),
                ],
                "140",
            ),
            ([], None),
        ):
            with self.subTest(attendu=attendu, n=len(invites)):
                r = hpa.reponse_ssd(
                    faits(disks=disques_faits),
                    {"sda": ligne("HDD", 92, "limiting")},
                    zfs,
                    {"some_avg": 20, "full_avg": 6},
                    invites,
                )
                self.assertEqual(r["answer"], "yes")
                self.assertEqual(r["guest"], attendu)
                if attendu:
                    self.assertIn("(%s)" % attendu, r["steps"][-1])
                else:
                    self.assertNotIn("(", r["steps"][-1])

    def test_hdd_hors_zfs_et_pool_nvme(self):
        """Disques rotatifs hors ZFS (LVM) et un pool ZFS NVMe : l'invité
        du pool NVMe, bien que le plus actif, n'est pas nommé."""
        invites = [
            {
                "vmid": "201",
                "reads_s_avg": 60.0,
                "writes_s_avg": 0.0,
                "io_bytes_s_avg": 1e5,
                "pools": ["rapide"],
            },
            {
                "vmid": "202",
                "reads_s_avg": None,
                "writes_s_avg": None,
                "io_bytes_s_avg": 5e7,
                "pools": [],
            },
        ]
        self.assertEqual(hpa.invite_le_plus_charge(invites, set(), {"rapide"}), "202")
        r = hpa.reponse_ssd(
            faits(
                disks={
                    "sda": info_disque("HDD"),
                    "nvme0n1": info_disque("NVMe"),
                }
            ),
            {"sda": ligne("HDD", 92, "limiting")},
            {"pools": {"rapide": pool(["nvme0n1"], ["NVMe"])}},
            {"some_avg": 20, "full_avg": 6},
            invites,
        )
        self.assertEqual(r["answer"], "yes")
        self.assertEqual(r["guest"], "202")

    def test_mesure_complete_lit_les_datasets(self):
        a = hote_complet(self)

        def apres(k):
            ecrire_compteurs(a, k)
            ecrire_objset(
                a,
                "tank",
                0x36,
                "tank/vm-120-disk-0",
                (100 * k, 1048576 * k, 300 * k, 2097152 * k),
            )

        apres(0)
        code, sortie, _e, _s = lancer_main(
            self,
            a,
            ["--duration", "20", "--interval", "10", "--json"],
            FauxSysteme(apres_dormir=apres),
        )
        self.assertEqual(code, 0)
        par = {g["vmid"]: g for g in json.loads(sortie)["guests"]}
        self.assertEqual(par["120"]["io_source"], "zfs")
        self.assertAlmostEqual(par["120"]["reads_s_avg"], 10.0)
        self.assertAlmostEqual(par["120"]["writes_s_avg"], 30.0)
        self.assertAlmostEqual(par["120"]["io_bytes_s_avg"], 3 * 104857.6)
        self.assertEqual(par["120"]["pools"], ["tank"])
        self.assertEqual(par["101"]["io_source"], "cgroup")
        self.assertEqual(list(par)[0], "120")


# ----------------------------------------------------------------------- #
# Santé : zpool status, scrub, RAID logiciel, attributs SMART
# ----------------------------------------------------------------------- #
STATUS_ERREURS = """  pool: tank
 state: ONLINE
status: One or more devices has experienced an error resulting in data
\tcorruption.  Applications may be affected.
  scan: scrub repaired 0B in 01:02:03 with 2 errors on Sun Jul  5 00:24:01 2026
config:

\tNAME                STATE     READ WRITE CKSUM
\ttank                ONLINE       0     0     0
\t  mirror-0          ONLINE       0     0     0
\t    /dev/sda3       ONLINE       0     0    12
\t    /dev/sdb3       ONLINE    1.5K     0     0
\tspares
\t  /dev/sdd          AVAIL
\t  draid2-0-0        INUSE     currently in use

errors: 2 data errors, use '-v' for a list
"""


def date_ctime(epoch):
    """La date comme ctime() l'écrit, en anglais quelle que soit la
    locale : « Sun Jul  5 00:24:01 2026 »."""
    t = time.localtime(epoch)
    return "%s %s %2d %02d:%02d:%02d %d" % (
        ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[t.tm_wday],
        list(hpa.MOIS)[t.tm_mon - 1],
        t.tm_mday,
        t.tm_hour,
        t.tm_min,
        t.tm_sec,
        t.tm_year,
    )


class TestSantePools(unittest.TestCase):
    def test_compteurs_et_ligne_errors_lus(self):
        p = hpa.analyser_zpool_status(STATUS_ERREURS)["tank"]
        self.assertEqual(
            p["device_errors"],
            [
                {
                    "device": "/dev/sda3",
                    "state": "ONLINE",
                    "read": "0",
                    "write": "0",
                    "cksum": "12",
                },
                {
                    "device": "/dev/sdb3",
                    "state": "ONLINE",
                    "read": "1.5K",
                    "write": "0",
                    "cksum": "0",
                },
            ],
        )
        self.assertEqual(p["data_errors"], "2 data errors, use '-v' for a list")
        self.assertTrue(p["scan"].startswith("scrub repaired"))
        sain = hpa.analyser_zpool_status(STATUS)["rpool"]
        self.assertEqual(sain["device_errors"], [])
        self.assertEqual(sain["data_errors"], "")

    def test_pool_online_avec_erreurs_donne_des_constats(self):
        systeme = FauxSysteme(
            {
                CMD_LIST: (0, "tank\t4000\t100\t3900\t5\t10\tONLINE\n"),
                CMD_STATUS: (0, STATUS_ERREURS),
            },
            binaires=("zpool",),
        )
        z, _notes, _s = TestZfs.faits_zfs(self, arbre_zfs(self), systeme)
        tank = z["pools"]["tank"]
        self.assertEqual(tank["scrub_state"], "done")
        fin = time.mktime((2026, 7, 5, 0, 24, 1, 0, 0, -1))
        self.assertAlmostEqual(tank["scrub_age_days"], (systeme.mur - fin) / 86400.0)
        c = hpa.Conseils()
        hpa.analyser_zfs(z, {"some_avg": 0}, c)
        par_id = {x["id"]: x for x in c.liste}
        self.assertNotIn("pool_health", par_id)
        erreurs = par_id["pool_device_errors"]
        self.assertEqual(erreurs["priority"], "high")
        self.assertIn("/dev/sda3 (read 0, write 0, checksum 12)", erreurs["text"])
        self.assertIn("/dev/sdb3 (read 1.5K", erreurs["text"])
        self.assertNotIn("draid2-0-0", erreurs["text"])
        self.assertIn("zpool status -v tank", erreurs["commands"])
        self.assertEqual(par_id["pool_data_errors"]["priority"], "high")
        self.assertIn("2 data errors", par_id["pool_data_errors"]["text"])
        vieux = par_id["pool_scrub_old"]
        self.assertEqual(vieux["priority"], "medium")
        self.assertIn("%.0f days" % tank["scrub_age_days"], vieux["text"])
        self.assertEqual(vieux["commands"], ["zpool scrub tank"])
        texte = "\n".join(hpa._texte_pool("tank", tank, hpa.Rendu(False)))
        self.assertIn("[LIMITING] errors on /dev/sda3 (ONLINE)", texte)
        self.assertIn("[LIMITING] errors: 2 data errors", texte)
        self.assertIn("[WATCH] last scrub", texte)

    def test_age_du_scrub(self):
        maintenant = time.mktime((2026, 9, 20, 12, 0, 0, 0, 0, -1))
        fini = "scrub repaired 0B in 00:10:12 with 0 errors on %s"
        for scan, etat, age in (
            (fini % date_ctime(maintenant - 7 * 86400), "done", 7.0),
            (fini % date_ctime(maintenant - 79 * 86400), "done", 79.0),
            (
                "scrub in progress since Sun Sep 20 01:00:00 2026",
                "running",
                None,
            ),
            ("scrub paused since Sun Sep 20 01:00:00 2026", "running", None),
            (
                "resilvered 1.2G in 00:05:00 with 0 errors on Sun Sep 13 12:00:00 2026",
                "resilver",
                None,
            ),
            ("none requested", "never", None),
            ("", "never", None),
            ("scrub canceled on Sun Sep 13 12:00:00 2026", "never", None),
        ):
            with self.subTest(scan=scan):
                lu = hpa.age_scrub(scan, maintenant)
                self.assertEqual(lu[0], etat)
                if age is None:
                    self.assertIsNone(lu[1])
                else:
                    self.assertAlmostEqual(lu[1], age, delta=0.05)

    def test_scrub_jamais_fait_ou_inconnu(self):
        """Un pool sans ligne « scan: » n'a jamais fini de scrub ; un pool
        absent de « zpool status » reste inconnu, sans conseil ; un scrub
        en cours n'en donne pas non plus."""
        z, _notes, _s = TestZfs.faits_zfs(self, arbre_zfs(self))
        self.assertEqual(z["pools"]["rpool"]["scrub_state"], "never")
        self.assertEqual(z["pools"]["tank"]["scrub_state"], "running")
        c = hpa.Conseils()
        hpa.analyser_zfs(z, {"some_avg": 0}, c)
        vieux = [x for x in c.liste if x["id"] == "pool_scrub_old"]
        self.assertEqual(len(vieux), 1)
        self.assertIn("rpool: no completed scrub", vieux[0]["text"])
        seul_tank = STATUS[STATUS.index("  pool: tank") :]
        sorties = sorties_zfs(seul_tank)
        z, _notes, _s = TestZfs.faits_zfs(
            self,
            arbre_zfs(self),
            FauxSysteme(sorties, binaires=("zpool", "zfs")),
        )
        self.assertEqual(z["pools"]["rpool"]["scrub_state"], "unknown")
        c = hpa.Conseils()
        hpa.analyser_zfs(z, {"some_avg": 0}, c)
        self.assertNotIn("pool_scrub_old", [x["id"] for x in c.liste])

    def test_seuil_d_age_du_scrub(self):
        """Un scrub fini depuis moins de SCRUB_AGE_MAX_J jours ne donne
        aucun conseil ; au-delà, un conseil moyen."""
        for age, conseil in (
            (hpa.SCRUB_AGE_MAX_J - 1, False),
            (hpa.SCRUB_AGE_MAX_J + 1, True),
        ):
            with self.subTest(age=age):
                z, _notes, _s = TestZfs.faits_zfs(self, arbre_zfs(self))
                for p in z["pools"].values():
                    p["scrub_state"] = "done"
                    p["scrub_age_days"] = float(age)
                c = hpa.Conseils()
                hpa.analyser_zfs(z, {"some_avg": 0}, c)
                vieux = [x for x in c.liste if x["id"] == "pool_scrub_old"]
                self.assertEqual(bool(vieux), conseil)
                for x in vieux:
                    self.assertEqual(x["priority"], "medium")

    def test_latences_sur_la_fenetre_de_mesure(self):
        z, _notes, _s = TestZfs.faits_zfs(self, arbre_zfs(self))
        self.assertEqual(latences(z), [])
        self.assertAlmostEqual(z["pools"]["rpool"]["latency_ms"]["syncq_w"], 40.0)
        texte = "\n".join(
            hpa._texte_pool("rpool", z["pools"]["rpool"], hpa.Rendu(False))
        )
        self.assertIn("average waits during the measurement", texte)
        self.assertNotIn("since the pool was imported", texte)
        z, _notes, _s = TestZfs.faits_zfs(self, arbre_zfs(self))
        notes = latences(z, sortie="")
        self.assertEqual(z["pools"]["rpool"]["latency_ms"], {})
        self.assertTrue(any("zpool iostat" in n for n in notes), notes)

    def test_iostat_abandonne_quand_la_mesure_est_interrompue(self):
        a = hote_complet(self)
        systeme = FauxSysteme(
            sorties_zfs(), binaires=("zpool", "zfs"), interrompre_dormir=2
        )
        code, sortie, _e, systeme = lancer_main(
            self,
            a,
            ["--duration", "30", "--interval", "10", "--json"],
            systeme,
        )
        self.assertEqual(code, 0)
        self.assertEqual(systeme.arretes, [CMD_IOSTAT])
        self.assertEqual(systeme.recoltes, [])
        pools = json.loads(sortie)["zfs"]["pools"]
        self.assertEqual(pools["rpool"]["latency_ms"], {})

    def test_raid_logiciel_degrade(self):
        mdstat = (
            "Personalities : [raid1]\n"
            "md0 : active raid1 sdb1[1] sda1[0]\n"
            "      976630464 blocks super 1.2 [2/2] [UU]\n\n"
            "md1 : active raid1 sdc1[0]\n"
            "      976630464 blocks super 1.2 [2/1] [U_]\n"
            "      bitmap: 3/8 pages [12KB], 65536KB chunk\n\n"
            "unused devices: <none>\n"
        )
        self.assertEqual(
            hpa.analyser_mdstat(mdstat), [{"name": "md1", "status": "[U_]"}]
        )
        self.assertEqual(hpa.analyser_mdstat(None), [])
        a = hote_complet(self)
        a.ecrire("/proc/mdstat", mdstat)
        code, sortie, _e, _s = lancer_main(
            self, a, ["--duration", "10", "--interval", "10", "--json"]
        )
        self.assertEqual(code, 0)
        donnees = json.loads(sortie)
        self.assertEqual(
            donnees["facts"]["md_degraded"],
            [{"name": "md1", "status": "[U_]"}],
        )
        md = [x for x in donnees["suggestions"] if x["id"] == "md_degraded"]
        self.assertEqual(md[0]["priority"], "high")
        self.assertIn("mdadm --detail /dev/md1", md[0]["commands"])
        _c, texte, _e, _s = lancer_main(
            self, a, ["--duration", "10", "--interval", "10"]
        )
        self.assertIn("software RAID md1 degraded [U_]", texte)


SMART_A = (
    "SMART overall-health self-assessment test result: PASSED\n\n"
    "ID# ATTRIBUTE_NAME          FLAG     VALUE WORST THRESH TYPE"
    "      UPDATED  WHEN_FAILED RAW_VALUE\n"
    "  5 Reallocated_Sector_Ct   0x0033   100   100   010    Pre-fail"
    "  Always       -       %d\n"
    "  9 Power_On_Hours          0x0032   070   070   000    Old_age"
    "   Always       -       26280\n"
    "187 Reported_Uncorrect      0x0032   100   100   000    Old_age"
    "   Always       -       0\n"
    "194 Temperature_Celsius     0x0022   064   052   000    Old_age"
    "   Always       -       36 (Min/Max 18/48)\n"
    "197 Current_Pending_Sector  0x0012   100   100   000    Old_age"
    "   Always       -       %d\n"
    "198 Offline_Uncorrectable   0x0010   100   100   000    Old_age"
    "   Offline      -       0\n"
)


class TestAttributsSmart(unittest.TestCase):
    def test_lecteur(self):
        self.assertEqual(
            hpa.analyser_attributs_smart(SMART_A % (8, 0)),
            {5: 8, 187: 0, 197: 0, 198: 0},
        )
        self.assertEqual(hpa.analyser_attributs_smart("SMART Health Status: OK\n"), {})

    def test_conseils_selon_la_gravite(self):
        def cmd(nom):
            return ("smartctl", "-n", "standby", "-H", "-A", "/dev/" + nom)

        disques = {
            "sda": info_disque("HDD"),
            "sdb": info_disque("HDD"),
            "sdc": info_disque("HDD"),
        }
        systeme = FauxSysteme(
            {
                cmd("sda"): (0, SMART_A % (8, 0)),
                cmd("sdb"): (0, SMART_A % (0, 3)),
                cmd("sdc"): (0, SMART_A % (0, 0)),
            },
            binaires=("smartctl",),
            uid=0,
        )
        hpa.sante_smart(systeme, disques)
        self.assertEqual(disques["sda"]["smart"], "PASSED")
        self.assertEqual(
            disques["sda"]["smart_attributes"],
            {"5": 8, "187": 0, "197": 0, "198": 0},
        )
        c = hpa.Conseils()
        hpa.analyser_disques([], faits(disks=disques), FauxBlocs({}), c)
        par_disque = {
            x["text"].split(":")[0]: x for x in c.liste if x["id"] == "smart_attributes"
        }
        self.assertEqual(sorted(par_disque), ["sda", "sdb"])
        self.assertEqual(par_disque["sda"]["priority"], "medium")
        self.assertIn("reallocated sectors 8 (attribute 5)", par_disque["sda"]["text"])
        self.assertEqual(par_disque["sdb"]["priority"], "high")
        self.assertIn("smartctl -a /dev/sdb", par_disque["sdb"]["commands"])
        texte = "\n".join(
            hpa._texte_disques(
                {"sda": ligne("HDD", 5, "ok"), "sdb": ligne("HDD", 5, "ok")},
                {"some_avg": None},
                faits(disks=disques),
                hpa.Rendu(False),
            )
        )
        self.assertIn("[WATCH] sda: SMART reallocated sectors 8", texte)
        self.assertIn("[LIMITING] sdb: SMART sectors pending reallocation 3", texte)

    def test_un_disque_failed_ne_double_pas_le_conseil(self):
        info = dict(info_disque("HDD"), smart="FAILED")
        info["smart_attributes"] = {"5": 8}
        c = hpa.Conseils()
        hpa.analyser_disques([], faits(disks={"sda": info}), FauxBlocs({}), c)
        self.assertEqual([x["id"] for x in c.liste], ["smart_failed"])


# ----------------------------------------------------------------------- #
# Verdict SSD : seuil d'attente d'un invité, « pas toute la journée »
# ----------------------------------------------------------------------- #
def rapport_ssd(invites, some=0.0, taches=()):
    return {
        "verdicts": {},
        "ssd": {
            "answer": "yes",
            "rotational_disks": ["sda"],
            "reason": "r",
            "steps": [],
            "guest": None,
            "hours": [],
            "tasks": [],
        },
        "guests": invites,
        "io_psi": {"some_avg": some, "host_tasks": list(taches)},
    }


def invite_attente(vmid, attente):
    return {"vmid": vmid, "name": "ct-%s" % vmid, "io_psi_some_avg": attente}


class TestVerdictSsdTexte(unittest.TestCase):
    def test_invite_qui_a_le_plus_attendu_a_partir_du_seuil(self):
        texte = "\n".join(
            hpa._texte_verdict_ssd(
                rapport_ssd([invite_attente("101", 0.2)]), hpa.Rendu(False)
            )
        )
        self.assertIn("Guest that waited most for the disk: 101 ct-101 (0.2 %", texte)

    def test_sous_le_seuil_l_attente_est_dans_l_hote(self):
        """Sous 0,05 %, « 0.0 % of its time » contredirait un verdict
        LIMITING : l'attente est placée dans les tâches de l'hôte."""
        rendu = hpa.Rendu(False)
        sous = [invite_attente("101", 0.01), invite_attente("120", None)]
        texte = "\n".join(
            hpa._texte_verdict_ssd(
                rapport_ssd(sous, some=20.0, taches=["vzdump 120"]), rendu
            )
        )
        self.assertNotIn("Guest that waited most", texte)
        self.assertNotIn("0.0 %", texte)
        self.assertIn("No guest waited for the disk", texte)
        self.assertIn("seen running: vzdump 120", texte)
        calme = "\n".join(hpa._texte_verdict_ssd(rapport_ssd(sous, some=1.0), rendu))
        self.assertNotIn("No guest waited", calme)
        self.assertNotIn("Guest that waited most", calme)


def echantillons_par_heure(debut, attentes, par_heure=12):
    """`par_heure` échantillons par heure à partir de `debut` (epoch), PSI
    io some = attentes[h] pendant l'heure h."""
    res = []
    for h, valeur in enumerate(attentes):
        for i in range(par_heure):
            s = ech(psi={"io": {"some": valeur, "full": 0.0}})
            s["dt"] = 3600.0 / par_heure
            s["wall"] = debut + h * 3600 + i * 3600.0 / par_heure
            res.append(s)
    return res


class TestPasTouteLaJournee(unittest.TestCase):
    """Une attente concentrée sur quelques heures (sauvegarde nocturne)
    donne « pas toute la journée » au lieu de « oui »."""

    def setUp(self):
        self.debut = time.mktime((2026, 9, 20, 1, 0, 0, 0, 0, -1))
        self.zfs = {"pools": {"tank": pool(["sda"], ["HDD"])}}
        self.faits = faits(disks={"sda": info_disque("HDD")})
        self.disques = {"sda": ligne("HDD", 92, "limiting")}

    def repondre(self, attentes, taches=None, par_heure=12):
        ech_ = echantillons_par_heure(self.debut, attentes, par_heure)
        io_psi = hpa.analyser_io_psi(ech_)
        return hpa.reponse_ssd(
            self.faits, self.disques, self.zfs, io_psi, [], ech_, taches
        )

    def heure(self, h, minute=0):
        return datetime.datetime.fromtimestamp(
            self.debut + h * 3600 + minute * 60
        ).strftime("%H:%M")

    def test_attente_concentree_la_nuit(self):
        taches = [
            (self.debut + 600, self.debut + 3000, "vzdump", "120", "OK"),
            (self.debut + 7800, self.debut + 8400, "vzdump", "101", "OK"),
            (self.debut + 900, self.debut + 960, "qmstart", "130", "OK"),
        ]
        r = self.repondre([30.0, 1.0, 1.0, 1.0], taches)
        self.assertEqual(r["answer"], "not_whole_day")
        self.assertEqual(len(r["hours"]), 1)
        self.assertEqual(
            r["hours"][0]["hour"],
            datetime.datetime.fromtimestamp(self.debut).strftime("%Y-%m-%d %Hh"),
        )
        self.assertAlmostEqual(r["hours"][0]["io_some_avg"], 30.0)
        self.assertEqual(
            r["tasks"],
            ["vzdump 120 %s-%s" % (self.heure(0, 10), self.heure(0, 50))],
        )
        self.assertIn("91 % of the wait", r["reason"])
        self.assertEqual(r["steps"], [])
        rapport = rapport_ssd([])
        rapport["ssd"] = r
        texte = "\n".join(hpa._texte_verdict_ssd(rapport, hpa.Rendu(False)))
        self.assertIn("NOT FOR THE WHOLE DAY:", texte)
        self.assertIn("Proxmox tasks in those hours: vzdump 120", texte)

    def test_attente_etalee_ou_mesure_courte_reste_oui(self):
        for attentes, par_heure in (
            ([30.0, 6.0, 6.0, 6.0], 12),
            ([10.0, 4.0, 4.0, 4.0], 12),
            ([30.0, 1.0], 12),
            ([30.0, 1.0, 1.0, 1.0], 4),
        ):
            with self.subTest(attentes=attentes, par_heure=par_heure):
                r = self.repondre(attentes, par_heure=par_heure)
                self.assertEqual(r["answer"], "yes")
                self.assertEqual(r["hours"], [])

    def test_heures_entamees_ecartees(self):
        """Une mesure de 2 h à pas de 5 s qui déborde de 30 s sur deux
        heures voisines : ces heures entamées, même chargées, ne comptent
        pas, et la réponse reste oui."""
        ech_ = []
        debut = self.debut - 30
        for i in range(int((2 * 3600 + 60) / 5)):
            wall = debut + 5 * (i + 1)
            fin_proche = wall > self.debut + 2 * 3600
            s = ech(psi={"io": {"some": 60.0 if fin_proche else 0.5}})
            s["dt"] = 5.0
            s["wall"] = wall
            ech_.append(s)
        self.assertEqual(len(hpa.heures_attente(ech_)), 2)
        self.assertIsNone(hpa.attente_concentree(ech_))
        r = hpa.reponse_ssd(
            self.faits,
            self.disques,
            self.zfs,
            hpa.analyser_io_psi(ech_),
            [],
            ech_,
        )
        self.assertEqual(r["answer"], "yes")

    def test_titre_et_json(self):
        self.assertIn("not_whole_day", hpa.TITRES_SSD)
        self.assertEqual(hpa.TITRES_SSD["not_whole_day"][1], "NOT FOR THE WHOLE DAY")

    def test_taches_lues_dans_l_index_de_proxmox(self):
        a = Arbre(self)
        debut = int(self.debut)
        a.ecrire(
            "/var/log/pve/tasks/index",
            "UPID:pve-exemple:00001005:0001F00D:%X:vzdump:120:root@pam: %X OK\n"
            "ligne illisible\n" % (debut + 600, debut + 3000),
        )
        a.ecrire(
            "/var/log/pve/tasks/index.1",
            "UPID:pve-exemple:00001006:0001F00E:%X:qmsnapshot:130:root@pam: %X"
            " snapshot failed\n" % (debut - 600, debut - 300),
        )
        self.assertEqual(
            hpa.taches_pve(a.racine),
            [
                (
                    debut - 600,
                    debut - 300,
                    "qmsnapshot",
                    "130",
                    "snapshot failed",
                ),
                (debut + 600, debut + 3000, "vzdump", "120", "OK"),
            ],
        )
        self.assertIsNone(hpa.taches_pve(Arbre(self).racine))


# ----------------------------------------------------------------------- #
# Tâches de l'hôte et attente par cgroup de premier niveau
# ----------------------------------------------------------------------- #
class TestTachesEtGroupes(unittest.TestCase):
    def processus(self, arbre, pid, comm, *argv):
        arbre.ecrire("/proc/%d/comm" % pid, comm + "\n")
        arbre.ecrire("/proc/%d/cmdline" % pid, "\0".join(argv) + "\0")

    def test_taches_de_l_hote(self):
        a = Arbre(self)
        self.processus(
            a,
            4101,
            "task UPID:pve-e",
            "task UPID:pve-exemple:00001005:0001F00D:6543210F:vzdump:120:root@pam:",
        )
        self.processus(a, 4102, "zfs", "zfs", "send", "-R", "tank/vm-120-disk-0@s1")
        self.processus(a, 4103, "zfs", "zfs", "list")
        self.processus(a, 4104, "rsync", "rsync", "-a", "/srv/", "/sauvegarde/")
        self.processus(a, 4105, "bash", "bash", "-c", "valeur-inventee")
        self.processus(
            a,
            4107,
            "proxmox-backup-",
            "proxmox-backup-client",
            "backup",
            "racine.pxar:/",
        )
        self.processus(
            a,
            4106,
            "task UPID:pve-e",
            "task UPID:pve-exemple:1:2:3:qmstart:130:root@pam:",
        )
        self.assertEqual(
            hpa.taches_hote(a.racine),
            [
                "proxmox-backup-client",
                "rsync",
                "vzdump 120",
                "zfs send -R tank/vm-120-disk-0@s1",
            ],
        )

    def test_attente_par_groupe_sur_le_delta(self):
        def instantane_groupes(k):
            i = instant(10 * k)
            i["cg_io"] = {
                "lxc": 1000000 * k,
                "system.slice": 3000000 * k,
                "user.slice": 0,
            }
            if k == 2:
                del i["cg_io"]["user.slice"]
            return i

        echantillons = [
            hpa.taux(instantane_groupes(k - 1), instantane_groupes(k)) for k in (1, 2)
        ]
        self.assertAlmostEqual(echantillons[0]["cg_io"]["system.slice"], 30.0)
        io_psi = hpa.analyser_io_psi(echantillons, ["vzdump 120"])
        self.assertAlmostEqual(io_psi["groups"]["lxc"], 10.0)
        self.assertAlmostEqual(io_psi["groups"]["system.slice"], 30.0)
        self.assertAlmostEqual(io_psi["groups"]["user.slice"], 0.0)
        self.assertNotIn("qemu.slice", io_psi["groups"])
        self.assertEqual(io_psi["host_tasks"], ["vzdump 120"])
        io_psi.update(some_avg=20.0, some_p95=20.0, some_max=20.0, full_avg=1.0)
        texte = "\n".join(hpa._texte_disques({}, io_psi, faits(), hpa.Rendu(False)))
        self.assertIn(
            "disk wait by group (cgroup io.pressure): lxc 10.0 %,"
            " system.slice 30.0 %, user.slice 0.0 %",
            texte,
        )
        self.assertIn(
            "seen at the start or the end of the measurement: vzdump 120",
            texte,
        )

    def test_mesure_complete(self):
        a = hote_complet(self)

        def apres(k):
            ecrire_compteurs(a, k)
            a.ecrire(
                "/sys/fs/cgroup/system.slice/io.pressure",
                "some avg10=0.00 avg60=0.00 avg300=0.00 total=%d\n"
                "full avg10=0.00 avg60=0.00 avg300=0.00 total=0\n" % (500000 * k),
            )

        apres(0)
        self.processus(a, 4102, "zfs", "zfs", "scrub", "tank")
        code, sortie, _e, _s = lancer_main(
            self,
            a,
            ["--duration", "20", "--interval", "10", "--json"],
            FauxSysteme(apres_dormir=apres),
        )
        self.assertEqual(code, 0)
        io_psi = json.loads(sortie)["io_psi"]
        self.assertEqual(io_psi["groups"], {"system.slice": 5.0})
        self.assertEqual(io_psi["host_tasks"], ["zfs scrub tank"])


# ----------------------------------------------------------------------- #
# Réserve SLOG du conseil sync=standard, smartctl absent en root
# ----------------------------------------------------------------------- #
class TestReservesDesConseils(unittest.TestCase):
    def conseil_sync(self, pool_):
        z = {
            "datasets": hpa.analyser_zfs_get(
                "tank/pg\ttype\tfilesystem\t-\ntank/pg\tsync\tdisabled\tlocal\n"
            ),
            "pools": {"tank": pool_},
        }
        c = hpa.Conseils()
        hpa.analyser_datasets(z, c)
        return [x for x in c.liste if x["id"] == "sync_disabled"][0]

    def test_sync_standard_sur_hdd_sans_slog(self):
        sans_log = self.conseil_sync(pool(["sda"], ["HDD"]))
        self.assertEqual(sans_log["priority"], "high")
        self.assertIn("add a mirrored SSD log device (SLOG) first", sans_log["text"])
        self.assertEqual(
            sans_log["commands"],
            [
                "zpool add tank log mirror <ssd-1> <ssd-2>",
                "zfs set sync=standard tank/pg",
            ],
        )
        for pool_ in (
            dict(pool(["sda"], ["HDD"]), log_disks=["nvme0n1"], has_log=True),
            pool(["nvme0n1"], ["NVMe"]),
        ):
            with self.subTest(media=pool_["media"]):
                c = self.conseil_sync(pool_)
                self.assertNotIn("SLOG", c["text"])
                self.assertEqual(c["commands"], ["zfs set sync=standard tank/pg"])

    def test_smartctl_absent_en_root_donne_une_note(self):
        a = hote_complet(self)
        for systeme, attendue in (
            (FauxSysteme(binaires=(), uid=0), True),
            (FauxSysteme(binaires=(), uid=1000), False),
            (FauxSysteme(binaires=("smartctl",), uid=0), False),
        ):
            with self.subTest(uid=systeme.uid, binaires=systeme.binaires):
                _c, sortie, _e, _s = lancer_main(
                    self,
                    a,
                    ["--duration", "10", "--interval", "10", "--json"],
                    systeme,
                )
                notes = json.loads(sortie)["notes"]
                vue = [n for n in notes if "smartctl not found" in n]
                self.assertEqual(bool(vue), attendue, notes)
                if attendue:
                    self.assertIn("apt install smartmontools", vue[0])


# ----------------------------------------------------------------------- #
# Configuration des invités : ce qui perd des données
# ----------------------------------------------------------------------- #
JOBS = (
    "vzdump: backup-exemple-1\n"
    "\tschedule 02:00\n"
    "\tvmid 101,120\n"
    "\tstorage sauvegardes\n"
    "\tmode snapshot\n\n"
    "vzdump: backup-exemple-2\n"
    "\tschedule sat 03:00\n"
    "\tall 1\n"
    "\tenabled 0\n"
)


class TestPerteDeDonnees(unittest.TestCase):
    def setUp(self):
        self.a = Arbre(self)
        self.maintenant = 1790000000.0
        a = self.a
        a.ecrire(
            "/etc/pve/lxc/101.conf",
            "hostname: ct-web\nmemory: 2048\n"
            "rootfs: tank:subvol-101-disk-0,size=8G\n"
            "mp0: tank:subvol-101-disk-1,mp=/srv/donnees,size=32G\n"
            "mp1: tank:subvol-101-disk-2,mp=/srv/cache,backup=1,size=4G\n"
            "mp2: /srv/partage,mp=/mnt/partage\n",
        )
        a.ecrire(
            "/etc/pve/qemu-server/120.conf",
            "name: vm-demo\nmemory: 4096\n"
            "scsi0: tank:vm-120-disk-0,size=32G\n"
            "scsi1: tank:vm-120-disk-1,backup=0,size=64G\n"
            "ide2: none,media=cdrom\n",
        )
        a.ecrire(
            "/etc/pve/qemu-server/9000.conf",
            "name: modele\ntemplate: 1\nscsi0: tank:base-9000-disk-0,backup=0\n",
        )
        a.ecrire(
            "/etc/pve/lxc/102.conf",
            "hostname: ct-essai\nmemory: 1024\nlock: backup\n"
            "rootfs: tank:subvol-102-disk-0,size=8G\n",
        )
        a.ecrire(
            "/etc/pve/qemu-server/121.conf",
            "name: vm-arretee\nlock: snapshot\nscsi0: tank:vm-121-disk-0\n",
        )
        for chemin_cg in ("lxc/101", "lxc/102", "qemu.slice/120.scope"):
            a.dossier("/sys/fs/cgroup/" + chemin_cg)
        a.ecrire("/etc/pve/jobs.cfg", JOBS)
        a.ecrire(
            "/var/log/pve/tasks/active",
            "UPID:pve-exemple:00001005:0001F00D:6543210F:vzdump:102:root@pam:\n",
        )
        a.dossier("/proc/%d" % 0x1005)
        self.index(self.maintenant - 86400)

    def index(self, fin, statut="OK"):
        self.a.ecrire(
            "/var/log/pve/tasks/index",
            "UPID:pve-exemple:00000F00:0001F000:%X:vzdump::root@pam: %X %s\n"
            % (int(fin) - 3600, int(fin), statut),
        )

    def conseils(self, mem_gib=32, cgroup_v2=True):
        c = hpa.Conseils()
        hpa.conseils_perte_donnees(
            self.a.racine,
            hpa.noms_invites(self.a.racine),
            faits(mem_total_kib=mem_gib * 1048576, cgroup_v2=cgroup_v2),
            c,
            self.maintenant,
            hpa.taches_pve(self.a.racine),
        )
        return c.liste

    def par_id(self, liste):
        res = {}
        for x in liste:
            res.setdefault(x["id"], []).append(x)
        return res

    def test_disques_hors_sauvegarde_job_et_verrous(self):
        par = self.par_id(self.conseils())
        self.assertEqual(
            sorted(par),
            [
                "guest_locked",
                "guest_mountpoint_no_backup",
                "guest_no_backup_job",
                "vm_disk_no_backup",
            ],
        )
        mp = par["guest_mountpoint_no_backup"]
        self.assertEqual(len(mp), 1)
        self.assertEqual(mp[0]["priority"], "high")
        self.assertIn("mount point mp0 (/srv/donnees)", mp[0]["text"])
        self.assertEqual(
            mp[0]["commands"],
            [
                "pct set 101 --mp0"
                " tank:subvol-101-disk-1,mp=/srv/donnees,size=32G,backup=1"
            ],
        )
        disque = par["vm_disk_no_backup"]
        self.assertEqual(len(disque), 1)
        self.assertIn("VM 120 (vm-demo): disk scsi1", disque[0]["text"])
        self.assertEqual(
            disque[0]["commands"],
            ["qm set 120 --scsi1 tank:vm-120-disk-1,size=64G"],
        )
        hors_job = par["guest_no_backup_job"]
        self.assertEqual(len(hors_job), 1)
        self.assertIn("Container 102", hors_job[0]["text"])
        verrou = par["guest_locked"]
        self.assertEqual(len(verrou), 1)
        self.assertEqual(verrou[0]["priority"], "low")
        self.assertIn("VM 121", verrou[0]["text"])
        self.assertTrue(verrou[0]["commands"][0].startswith("qm unlock 121"))
        self.assertTrue(all("9000" not in x["text"] for x in self.conseils()))

    def test_jamais_d_unlock_pendant_une_tache_ni_sans_les_taches(self):
        textes = [x["text"] for x in self.conseils()]
        self.assertFalse(any("Container 102" in t and "locked" in t for t in textes))
        # Fichier des tâches en cours absent : rien n'est affirmé.
        os.remove(self.a.chemin("/var/log/pve/tasks/active"))
        self.assertNotIn("guest_locked", self.par_id(self.conseils()))
        # La tâche de 102 reste dans le fichier, son processus est mort :
        # elle ne protège plus le verrou.
        self.a.ecrire(
            "/var/log/pve/tasks/active",
            "UPID:pve-exemple:00002002:0001F00D:6543210F:vzdump:102:root@pam: 0\n",
        )
        self.assertFalse(os.path.exists(self.a.chemin("/proc/%d" % 0x2002)))
        locked = self.par_id(self.conseils())["guest_locked"]
        self.assertIn(
            "Container 102 (ct-essai)",
            [x["text"].split(":")[0] for x in locked],
        )
        # Aucune tâche en cours.
        self.a.ecrire("/var/log/pve/tasks/active", "")
        locked = self.par_id(self.conseils())["guest_locked"]
        self.assertEqual(
            sorted(x["text"].split(":")[0] for x in locked),
            ["Container 102 (ct-essai)", "VM 121 (vm-arretee)"],
        )
        commande = [x for x in locked if "102" in x["text"]][0]["commands"][0]
        self.assertTrue(commande.startswith("pct unlock 102   # only when"))

    def test_jamais_d_unlock_pendant_un_vzdump_de_plusieurs_invites(self):
        """Un vzdump de plusieurs invités n'a pas d'invité dans son UPID ;
        tant que son processus vit, aucun verrou n'est dit interrompu.
        L'UPID suivi du drapeau 0 compte aussi comme en cours."""
        for ligne_active in (
            "UPID:pve-exemple:00001005:0001F00D:6543210F:vzdump::root@pam:",
            "UPID:pve-exemple:00001005:0001F00D:6543210F:vzdump::root@pam: 0",
        ):
            with self.subTest(ligne=ligne_active):
                self.a.ecrire("/var/log/pve/tasks/active", ligne_active + "\n")
                self.assertEqual(hpa.taches_actives(self.a.racine), {"": ["vzdump"]})
                self.assertNotIn("guest_locked", self.par_id(self.conseils()))
        self.a.ecrire(
            "/var/log/pve/tasks/active",
            "UPID:pve-exemple:00001005:0001F00D:6543210F:qmclone:120:root@pam:"
            "\nUPID:pve-exemple:00001006:0001F00E:6543210F:vzdump::root@pam:"
            " 1 65432200 OK\n",
        )
        self.assertEqual(hpa.taches_actives(self.a.racine), {"120": ["qmclone"]})
        self.assertNotIn("guest_locked", self.par_id(self.conseils()))

    def test_verrous_d_etat_voulu_sans_unlock(self):
        """« suspended » (VM hibernée) et « mounted » (pct mount) ne sont
        pas laissés par une tâche interrompue : aucun unlock proposé."""
        self.a.ecrire("/var/log/pve/tasks/active", "")
        self.a.ecrire(
            "/etc/pve/qemu-server/121.conf",
            "name: vm-arretee\nlock: suspended\nvmstate: tank:vm-121-state\n"
            "scsi0: tank:vm-121-disk-0\n",
        )
        self.a.ecrire(
            "/etc/pve/lxc/102.conf",
            "hostname: ct-essai\nmemory: 1024\nlock: mounted\n"
            "rootfs: tank:subvol-102-disk-0,size=8G\n",
        )
        self.assertNotIn("guest_locked", self.par_id(self.conseils()))

    def test_job_reserve_a_un_autre_noeud(self):
        self.a.ecrire("/etc/hostname", "pve-a\n")
        self.a.ecrire(
            "/etc/pve/jobs.cfg",
            "vzdump: backup-exemple-4\n\tall 1\n\tnode pve-b\n",
        )
        hors = self.par_id(self.conseils())["guest_no_backup_job"]
        self.assertEqual(
            sorted(x["text"].split(":")[0] for x in hors),
            [
                "Container 101 (ct-web)",
                "Container 102 (ct-essai)",
                "VM 120 (vm-demo)",
            ],
        )
        self.a.ecrire(
            "/etc/pve/jobs.cfg",
            "vzdump: backup-exemple-4\n\tall 1\n\tnode pve-a\n",
        )
        self.assertNotIn("guest_no_backup_job", self.par_id(self.conseils()))
        os.remove(self.a.chemin("/etc/pve/jobs.cfg"))
        self.a.ecrire(
            "/etc/pve/vzdump.cron",
            "0 2 * * * root vzdump --all 1 --node pve-b --quiet 1\n",
        )
        self.assertEqual(len(self.par_id(self.conseils())["guest_no_backup_job"]), 3)

    def test_job_par_pool_et_sauvegarde_avec_avertissements(self):
        self.a.ecrire("/etc/pve/jobs.cfg", "vzdump: backup-exemple-3\n\tpool exemple\n")
        self.assertNotIn("guest_no_backup_job", self.par_id(self.conseils()))
        self.index(self.maintenant - 86400, statut="WARNINGS: 1")
        self.assertNotIn("backups_none_recent", self.par_id(self.conseils()))

    def test_sauvegardes_recentes(self):
        self.assertNotIn("backups_none_recent", self.par_id(self.conseils()))
        self.index(self.maintenant - 8 * 86400)
        vieux = self.par_id(self.conseils())["backups_none_recent"][0]
        self.assertEqual(vieux["priority"], "high")
        self.assertIn("backup jobs are scheduled", vieux["text"])
        self.index(self.maintenant - 86400, statut="job errors")
        self.assertIn("backups_none_recent", self.par_id(self.conseils()))
        os.remove(self.a.chemin("/etc/pve/jobs.cfg"))
        self.index(self.maintenant - 8 * 86400)
        sans_job = self.par_id(self.conseils())
        self.assertIn(
            "no scheduled backup job",
            sans_job["backups_none_recent"][0]["text"],
        )
        self.assertNotIn("guest_no_backup_job", sans_job)
        os.remove(self.a.chemin("/var/log/pve/tasks/index"))
        inconnu = self.par_id(self.conseils())["backups_none_recent"][0]
        self.assertIn("unknown", inconnu["text"])

    def test_ancien_format_vzdump_cron(self):
        os.remove(self.a.chemin("/etc/pve/jobs.cfg"))
        self.a.ecrire(
            "/etc/pve/vzdump.cron",
            "# commentaire\n"
            'PATH="/usr/sbin:/usr/bin"\n'
            "0 2 * * 6 root vzdump --all 1 --exclude 102 --mode snapshot"
            " --quiet 1\n",
        )
        hors = self.par_id(self.conseils())["guest_no_backup_job"]
        self.assertEqual(
            [x["text"].split(":")[0] for x in hors],
            ["Container 102 (ct-essai)"],
        )
        self.a.ecrire(
            "/etc/pve/vzdump.cron",
            "0 2 * * * root vzdump 101 102 120 --quiet 1\n",
        )
        self.assertNotIn("guest_no_backup_job", self.par_id(self.conseils()))

    def test_memoire_promise_au_dela_de_la_ram(self):
        self.assertNotIn("guests_memory_overcommit", self.par_id(self.conseils()))
        trop = self.par_id(self.conseils(mem_gib=6))["guests_memory_overcommit"][0]
        self.assertEqual(trop["priority"], "high")
        self.assertIn("promised 7.0 GiB of memory for 6.0 GiB", trop["text"])
        self.assertIn("(116 %)", trop["text"])

    def test_sans_cgroup_v2_les_controles_des_invites_en_marche_sautent(self):
        par = self.par_id(self.conseils(mem_gib=1, cgroup_v2=False))
        self.assertNotIn("guest_no_backup_job", par)
        self.assertNotIn("guests_memory_overcommit", par)
        self.assertIn("guest_mountpoint_no_backup", par)

    def test_dans_le_rapport(self):
        a = hote_complet(self)
        a.ecrire(
            "/etc/pve/lxc/101.conf",
            "hostname: ct-web\nmemory: 2048\n"
            "mp0: local-zfs:subvol-101-disk-1,mp=/srv/donnees\n",
        )
        code, sortie, _e, _s = lancer_main(
            self, a, ["--duration", "10", "--interval", "10", "--json"]
        )
        self.assertEqual(code, 0)
        ids = [x["id"] for x in json.loads(sortie)["suggestions"]]
        self.assertIn("guest_mountpoint_no_backup", ids)
        self.assertEqual(ids[0], "guest_mountpoint_no_backup")


# ----------------------------------------------------------------------- #
# Espace des pools, instantanés anciens, PostgreSQL, zvols nommés
# ----------------------------------------------------------------------- #
MAINTENANT = 1790000000.0
JOUR = 86400


def zget(lignes):
    """La sortie de « zfs get » pour {dataset: {propriété: valeur}}, la
    source « local » partout."""
    return {
        nom: {cle: (str(v), "local") for cle, v in props.items()}
        for nom, props in lignes.items()
    }


def zfs_espace(datasets, instantanes=(), pools=None):
    return {
        "pools": pools
        or {
            "tank": {
                "size_bytes": 4000 * GIB,
                "free_bytes": 600 * GIB,
                "cap_pct": 85,
                "media": ["HDD"],
            }
        },
        "datasets": zget(datasets),
        "snapshots": None if instantanes is None else list(instantanes),
    }


NOMS_ESPACE = {
    "101": (
        "lxc",
        "ct-web",
        "hostname: ct-web\nrootfs: tank:subvol-101-disk-0,size=8G\n"
        "mp0: tank:subvol-101-disk-1,mp=/var/lib/postgresql,size=40G\n",
    ),
    "120": ("vm", "vm-demo", "name: vm-demo\nscsi0: tank:vm-120-disk-0\n"),
    "9000": ("vm", "modele", "name: modele\ntemplate: 1\n"),
}


class TestEspaceZfs(unittest.TestCase):
    DATASETS = {
        "tank": {
            "used": 3400 * GIB,
            "available": 500 * GIB,
            "usedbysnapshots": 0,
            "usedbydataset": 1 * 2**20,
        },
        "tank/subvol-101-disk-0": {
            "used": 7 * GIB,
            "available": GIB // 4,
            "refquota": 8 * GIB,
            "usedbydataset": 7 * GIB,
            "usedbysnapshots": 0,
        },
        "tank/subvol-101-disk-1": {
            "used": 30 * GIB,
            "available": 10 * GIB,
            "refquota": 40 * GIB,
            "usedbydataset": 25 * GIB,
            "usedbysnapshots": 5 * GIB,
        },
        "tank/vm-120-disk-0": {
            "used": 200 * GIB,
            "usedbydataset": 180 * GIB,
            "usedbysnapshots": 20 * GIB,
            "refquota": "-",
        },
        "tank/divers": {
            "used": GIB,
            "available": 100 * 2**20,
            "refquota": GIB,
            "usedbydataset": GIB // 2,
            "usedbysnapshots": 0,
        },
    }
    INSTANTANES = (
        (
            "tank/vm-120-disk-0@avant-maj",
            20 * GIB,
            int(MAINTENANT) - 90 * JOUR,
        ),
        ("tank/subvol-101-disk-1@hier", 5 * GIB, int(MAINTENANT) - JOUR),
    )

    def test_espace_par_pool(self):
        conseils = hpa.Conseils()
        z = zfs_espace(self.DATASETS, self.INSTANTANES)
        espace = hpa.espace_zfs(z, NOMS_ESPACE, conseils)["tank"]
        self.assertEqual(espace["available_bytes"], 500 * GIB)
        self.assertEqual(espace["used_bytes"], 3400 * GIB)
        self.assertEqual(espace["snapshots_bytes"], 25 * GIB)
        self.assertEqual(espace["snapshots"], 2)
        self.assertEqual(
            espace["oldest_snapshot"]["name"], "tank/vm-120-disk-0@avant-maj"
        )
        self.assertEqual(
            [d["dataset"] for d in espace["largest_datasets"]],
            [
                "tank/vm-120-disk-0",
                "tank/subvol-101-disk-1",
                "tank/subvol-101-disk-0",
            ],
        )
        texte = "\n".join(hpa._texte_espace(espace))
        self.assertIn("500.0 GiB free, 3.3 TiB used, snapshots 25.0 GiB", texte)
        self.assertIn("+ 20.0 GiB of snapshots", texte)
        self.assertIn("10.0 GiB free of 40.0 GiB", texte)

    def test_liste_des_instantanes_illisible(self):
        z = zfs_espace(self.DATASETS, None)
        espace = hpa.espace_zfs(z, NOMS_ESPACE, hpa.Conseils())["tank"]
        self.assertIsNone(espace["snapshots"])
        self.assertIsNone(espace["oldest_snapshot"])

    def test_disque_de_conteneur_presque_plein(self):
        conseils = hpa.Conseils()
        hpa.espace_zfs(zfs_espace(self.DATASETS), NOMS_ESPACE, conseils)
        pleins = [c for c in conseils.liste if c["id"] == "guest_disk_full"]
        self.assertEqual(len(pleins), 2)
        divers, racine_ct = pleins
        self.assertEqual(divers["priority"], "medium")
        self.assertIn("Dataset tank/divers has only 100 MiB free", divers["text"])
        self.assertEqual(divers["commands"], ["zfs list -o space tank/divers"])
        self.assertEqual(racine_ct["priority"], "high")
        self.assertIn(
            "Container 101 (ct-web): disk subvol-101-disk-0 mounted on /"
            " (rootfs) has only 256 MiB free of 8.0 GiB",
            racine_ct["text"],
        )
        self.assertEqual(racine_ct["commands"], ["pct resize 101 rootfs +5G"])
        # 10 Gio libres sur 40 : 25 %, rien.
        self.assertFalse(any("subvol-101-disk-1" in c["text"] for c in pleins))

    def test_agrandissement_d_un_point_de_montage(self):
        datasets = dict(self.DATASETS)
        datasets["tank/subvol-101-disk-1"] = {
            "refquota": 40 * GIB,
            "available": 3 * GIB,
            "used": 37 * GIB,
        }
        conseils = hpa.Conseils()
        hpa.espace_zfs(zfs_espace(datasets), NOMS_ESPACE, conseils)
        mp = [c for c in conseils.liste if "subvol-101-disk-1" in c["text"]][0]
        self.assertIn("mounted on /var/lib/postgresql (mp0)", mp["text"])
        self.assertEqual(mp["commands"], ["pct resize 101 mp0 +10G"])

    def test_petit_disque_et_pool_plein(self):
        """Un petit disque à 25 % libre mais sous 2 Gio est signalé. Un
        disque dont le quota laisse de la place (refquota - referenced)
        mais que le pool plein limite n'a pas de `pct resize`, qui ne
        libérerait rien : un seul conseil pour le pool."""
        datasets = {
            "tank/petit": {
                "refquota": 6 * GIB,
                "available": 3 * GIB // 2,
                "referenced": 9 * GIB // 2,
            },
            "tank/subvol-101-disk-0": {
                "refquota": 100 * GIB,
                "available": GIB,
                "referenced": 10 * GIB,
            },
            "tank/subvol-101-disk-1": {
                "refquota": 40 * GIB,
                "available": GIB,
                "referenced": 20 * GIB,
            },
        }
        conseils = hpa.Conseils()
        hpa.espace_zfs(zfs_espace(datasets), NOMS_ESPACE, conseils)
        pleins = [c for c in conseils.liste if c["id"] == "guest_disk_full"]
        self.assertEqual(len(pleins), 2)
        petit, pool = pleins
        self.assertEqual(petit["priority"], "medium")
        self.assertIn(
            "Dataset tank/petit has only 1.5 GiB free of 6.0 GiB",
            petit["text"],
        )
        self.assertIn("Pool tank: 2 disk(s)", pool["text"])
        self.assertIn("enlarging a disk frees nothing", pool["text"])
        self.assertEqual(pool["priority"], "high")
        self.assertFalse(any("pct resize" in x for c in pleins for x in c["commands"]))


class TestInstantanesAnciens(unittest.TestCase):
    INSTANTANES = (
        (
            "tank/vm-120-disk-0@avant-maj",
            20 * GIB,
            int(MAINTENANT) - 90 * JOUR,
        ),
        ("tank/vm-120-disk-1@avant-maj", 2 * GIB, int(MAINTENANT) - 90 * JOUR),
        ("tank/vm-120-disk-0@essai", GIB, int(MAINTENANT) - 70 * JOUR),
        ("tank/vm-120-disk-0@recent", GIB, int(MAINTENANT) - 10 * JOUR),
        (
            "tank/vm-120-disk-0@__replicate_120-0_1700000000__",
            GIB,
            int(MAINTENANT) - 100 * JOUR,
        ),
        ("tank/vm-120-disk-0@vzdump", GIB, int(MAINTENANT) - 100 * JOUR),
        ("tank/subvol-101-disk-0@ancien", GIB, int(MAINTENANT) - 80 * JOUR),
        ("tank/base-9000-disk-0@modele", GIB, int(MAINTENANT) - 300 * JOUR),
        ("tank/vm-777-disk-0@disparu", GIB, int(MAINTENANT) - 300 * JOUR),
        ("tank/donnees@manuel", GIB, int(MAINTENANT) - 300 * JOUR),
        (
            "tank/vm-120-disk-0@auto-mensuel-01",
            3 * GIB,
            int(MAINTENANT) - 95 * JOUR,
        ),
    )
    # Les sections « [nom] » des configurations : auto-mensuel-01 n'y est
    # pas, il vient d'un outil hors de Proxmox.
    SECTIONS = {"120": {"avant-maj", "essai", "recent"}, "101": {"ancien"}}

    def zfs(self):
        return zfs_espace(
            {"tank/vm-120-state-avant-maj": {"used": 4 * GIB}},
            self.INSTANTANES,
        )

    def test_selection_et_minimum(self):
        noms = dict(NOMS_ESPACE)
        anciens = hpa.instantanes_anciens(self.zfs(), noms, MAINTENANT, self.SECTIONS)
        self.assertEqual(sorted(anciens), ["101", "120"])
        vm = anciens["120"]
        self.assertEqual([x["name"] for x in vm["snapshots"]], ["avant-maj", "essai"])
        # 20 + 2 + 1 Gio d'instantanés, plus l'image mémoire de 4 Gio.
        self.assertEqual(vm["reclaim_min_bytes"], 27 * GIB)
        self.assertEqual(vm["pool"], "tank")

    def test_commandes_affichees_jamais_de_destruction(self):
        z = self.zfs()
        anciens = hpa.instantanes_anciens(z, NOMS_ESPACE, MAINTENANT, self.SECTIONS)
        conseils = hpa.Conseils()
        hpa.conseils_instantanes(anciens, NOMS_ESPACE, z, conseils)
        par = {
            c["text"].split(":")[0]: c
            for c in conseils.liste
            if c["priority"] == "medium"
        }
        vm = par["VM 120 (vm-demo)"]
        self.assertEqual(vm["id"], "guest_old_snapshots")
        self.assertIn("2 snapshot(s) older than 60 days", vm["text"])
        self.assertIn("frees at least 27.0 GiB in pool tank", vm["text"])
        self.assertEqual(
            vm["commands"],
            [
                "qm delsnapshot 120 avant-maj",
                "qm delsnapshot 120 essai",
                "zpool list -o name,alloc,free,cap tank   # after: compare"
                " with 600.0 GiB free before",
            ],
        )
        self.assertEqual(
            par["Container 101 (ct-web)"]["commands"][0],
            "pct delsnapshot 101 ancien",
        )
        for c in conseils.liste:
            for commande in c["commands"]:
                self.assertNotIn("destroy", commande)

    def test_invite_verrouille_sans_commande_de_suppression(self):
        noms = dict(NOMS_ESPACE)
        noms["120"] = ("vm", "vm-demo", "name: vm-demo\nlock: backup\n")
        z = self.zfs()
        anciens = hpa.instantanes_anciens(z, noms, MAINTENANT, self.SECTIONS)
        conseils = hpa.Conseils()
        hpa.conseils_instantanes(anciens, noms, z, conseils)
        vm = [c for c in conseils.liste if "VM 120" in c["text"]][0]
        self.assertIn("locked (backup)", vm["text"])
        self.assertEqual(len(vm["commands"]), 1)
        self.assertTrue(vm["commands"][0].startswith("zpool list"))

    def test_au_plus_dix_commandes(self):
        instantanes = [
            ("tank/vm-120-disk-0@s%02d" % i, GIB, int(MAINTENANT) - 90 * JOUR)
            for i in range(13)
        ]
        z = zfs_espace({}, instantanes)
        sections = {"120": {"s%02d" % i for i in range(13)}}
        anciens = hpa.instantanes_anciens(z, NOMS_ESPACE, MAINTENANT, sections)
        conseils = hpa.Conseils()
        hpa.conseils_instantanes(anciens, NOMS_ESPACE, z, conseils)
        commandes = conseils.liste[0]["commands"]
        self.assertEqual(len(commandes), hpa.INSTANTANES_COMMANDES_MAX + 2)
        self.assertEqual(commandes[-2], "qm listsnapshot 120   # 3 more")
        self.assertIn("and 7 more", conseils.liste[0]["text"])

    def test_instantane_hors_proxmox_sans_delsnapshot(self):
        """Un instantané absent des sections de la configuration n'a pas
        de commande delsnapshot, que Proxmox refuserait."""
        z = self.zfs()
        anciens = hpa.instantanes_anciens(z, NOMS_ESPACE, MAINTENANT, self.SECTIONS)
        self.assertEqual(
            [x["name"] for x in anciens["120"]["other_snapshots"]],
            ["tank/vm-120-disk-0@auto-mensuel-01"],
        )
        # Sa place n'entre pas dans le minimum libéré par delsnapshot.
        self.assertEqual(anciens["120"]["reclaim_min_bytes"], 27 * GIB)
        conseils = hpa.Conseils()
        hpa.conseils_instantanes(anciens, NOMS_ESPACE, z, conseils)
        autres = [c for c in conseils.liste if c["priority"] == "low"]
        self.assertEqual(len(autres), 1)
        self.assertIn("auto-mensuel-01", autres[0]["text"])
        self.assertEqual(
            autres[0]["commands"],
            ["zfs list -t snapshot -o name,used,creation tank/vm-120-disk-0"],
        )
        for c in conseils.liste:
            for commande in c["commands"]:
                self.assertNotIn("auto-mensuel-01", commande)

    def test_sections_lues_dans_la_configuration(self):
        a = Arbre(self)
        a.ecrire(
            "/etc/pve/qemu-server/120.conf",
            "name: vm-demo\n\n[avant-maj]\nname: vm-demo\n\n[essai]\n",
        )
        sections = hpa.sections_instantanes(
            a.racine, {"120": NOMS_ESPACE["120"], "101": NOMS_ESPACE["101"]}
        )
        self.assertEqual(sections, {"120": {"avant-maj", "essai"}, "101": set()})


class TestPostgresqlRecordsize(unittest.TestCase):
    def setUp(self):
        self.a = Arbre(self)
        self.a.dossier("/tank/subvol-101-disk-1")
        self.a.dossier("/tank/subvol-102-disk-0/var/lib/postgresql")
        self.noms = {
            "101": NOMS_ESPACE["101"],
            "102": (
                "lxc",
                "ct-base",
                "hostname: ct-base\nrootfs: tank:subvol-102-disk-0,size=8G\n",
            ),
            "103": (
                "lxc",
                "ct-vide",
                "hostname: ct-vide\nrootfs: tank:subvol-103-disk-0,size=8G\n",
            ),
            "120": NOMS_ESPACE["120"],
        }
        self.z = zfs_espace(
            {
                "tank/subvol-101-disk-0": {
                    "mountpoint": "/tank/subvol-101-disk-0",
                    "recordsize": 131072,
                },
                "tank/subvol-101-disk-1": {
                    "mountpoint": "/tank/subvol-101-disk-1",
                    "recordsize": 131072,
                },
                "tank/subvol-102-disk-0": {
                    "mountpoint": "/tank/subvol-102-disk-0",
                    "recordsize": 16384,
                },
                "tank/subvol-103-disk-0": {
                    "mountpoint": "/tank/subvol-103-disk-0",
                    "recordsize": 131072,
                },
            }
        )

    def test_point_de_montage_le_plus_long(self):
        lignes = hpa.datasets_postgresql(self.a.racine, self.z, self.noms)
        self.assertEqual(
            [(x["vmid"], x["dataset"], x["mountpoint"], x["ok"]) for x in lignes],
            [
                (
                    "101",
                    "tank/subvol-101-disk-1",
                    "/var/lib/postgresql",
                    False,
                ),
                ("102", "tank/subvol-102-disk-0", "/", True),
            ],
        )

    def test_conseil_et_texte(self):
        lignes = hpa.datasets_postgresql(self.a.racine, self.z, self.noms)
        conseils = hpa.Conseils()
        hpa.conseils_postgresql(lignes, conseils)
        self.assertEqual(len(conseils.liste), 1)
        c = conseils.liste[0]
        self.assertEqual(c["id"], "zfs_recordsize_postgresql")
        self.assertIn("recordsize 128K", c["text"])
        self.assertEqual(
            c["commands"], ["zfs set recordsize=16K tank/subvol-101-disk-1"]
        )
        z = {"pools": {}, "postgresql": lignes, "summary": ""}
        texte = "\n".join(hpa._texte_zfs(z, hpa.Rendu(False)))
        self.assertIn("recordsize 16K [OK]", texte)
        self.assertIn("recordsize 128K [WATCH]", texte)
        self.assertNotIn("suits recordsize=16K", texte)
        z["postgresql"] = []
        texte = "\n".join(hpa._texte_zfs(z, hpa.Rendu(False)))
        self.assertIn("suits recordsize=16K", texte)

    def test_dossier_de_donnees_monte_plus_bas(self):
        """Un mpN monté sous /var/lib/postgresql porte les données : c'est
        lui qui est jugé, pas le rootfs qui contient son point de
        montage."""
        a = Arbre(self)
        a.dossier("/tank/subvol-104-disk-0/var/lib/postgresql/16")
        a.dossier("/tank/subvol-104-disk-1")
        noms = {
            "104": (
                "lxc",
                "ct-pg",
                "hostname: ct-pg\nrootfs: tank:subvol-104-disk-0,size=8G\n"
                "mp0: tank:subvol-104-disk-1,mp=/var/lib/postgresql/16/main,"
                "size=40G\n",
            )
        }
        z = zfs_espace(
            {
                "tank/subvol-104-disk-0": {
                    "mountpoint": "/tank/subvol-104-disk-0",
                    "recordsize": 131072,
                },
                "tank/subvol-104-disk-1": {
                    "mountpoint": "/tank/subvol-104-disk-1",
                    "recordsize": 16384,
                },
            }
        )
        lignes = hpa.datasets_postgresql(a.racine, z, noms)
        self.assertEqual(
            [(x["dataset"], x["mountpoint"], x["ok"]) for x in lignes],
            [("tank/subvol-104-disk-1", "/var/lib/postgresql/16/main", True)],
        )
        conseils = hpa.Conseils()
        hpa.conseils_postgresql(lignes, conseils)
        self.assertEqual(conseils.liste, [])

    def test_lien_pose_par_l_invite_jamais_suivi(self):
        """/var/lib/postgresql remplacé par un lien dans le conteneur :
        l'audit ne le suit pas, aucune ligne ni conseil."""
        a = Arbre(self)
        a.dossier("/tank/subvol-103-disk-0/var/lib")
        a.dossier("/ailleurs")
        a.lien("/tank/subvol-103-disk-0/var/lib/postgresql", a.chemin("/ailleurs"))
        lignes = hpa.datasets_postgresql(a.racine, self.z, {"103": self.noms["103"]})
        self.assertEqual(lignes, [])
        a2 = Arbre(self)
        a2.dossier("/tank/subvol-103-disk-0/vrai/lib/postgresql")
        a2.lien("/tank/subvol-103-disk-0/var", "vrai")
        self.assertEqual(
            hpa.datasets_postgresql(a2.racine, self.z, {"103": self.noms["103"]}),
            [],
        )


class TestZvolsNommes(unittest.TestCase):
    def test_liens_de_dev_zvol(self):
        a = Arbre(self)
        a.lien("/dev/zvol/tank/vm-120-disk-0", "../../zd16")
        a.lien("/dev/zvol/tank/vm-120-disk-0-part1", "../../zd16p1")
        a.lien("/dev/zvol/tank/data/vm-130-disk-1", "../../../zd32")
        a.ecrire("/dev/zvol/tank/pas-un-lien", "")
        self.assertEqual(
            hpa.noms_zvol(a.racine),
            {"zd16": "tank/vm-120-disk-0", "zd32": "tank/data/vm-130-disk-1"},
        )

    def test_tableau_des_disques(self):
        disques = {
            "zd16": {
                "kind": "virtual",
                "util_avg": 3.0,
                "util_p95": None,
                "util_max": 9.0,
                "r_s_avg": 1.0,
                "w_s_avg": 2.0,
                "rkb_s_avg": 10.0,
                "wkb_s_avg": 20.0,
                "r_await_p95": None,
                "w_await_p95": None,
                "level": None,
            }
        }
        hpa.nommer_zvols(disques, {"zd16": "tank/vm-120-disk-0"}, NOMS_ESPACE)
        self.assertEqual(disques["zd16"]["guest"], "120")
        texte = "\n".join(
            hpa._texte_disques(
                disques,
                {"some_avg": None},
                faits(md_degraded=[]),
                hpa.Rendu(False),
            )
        )
        self.assertIn("tank/vm-120-disk-0, guest 120 (vm-demo)", texte)


class TestZfsDansLeRapport(unittest.TestCase):
    """main --json sur un hôte ZFS inventé : l'espace, les instantanés
    anciens, PostgreSQL et les zvols nommés arrivent jusqu'au rapport."""

    def test_rapport_json(self):
        a = hote_complet(self)
        a.ecrire(
            "/etc/pve/lxc/101.conf",
            "hostname: ct-web\nmemory: 2048\nrootfs: tank:subvol-101-disk-0,size=8G\n",
        )
        a.ecrire(
            "/etc/pve/qemu-server/120.conf",
            "name: vm-demo\nscsi0: tank:vm-120-disk-0,size=32G\n"
            "\n[avant-maj]\nname: vm-demo\n",
        )
        a.dossier("/tank/subvol-101-disk-0/var/lib/postgresql")
        a.disque("zd16", physique=False)
        a.lien("/dev/zvol/tank/vm-120-disk-0", "../../zd16")

        def compteurs(k):
            ecrire_compteurs(a, k)
            with open(a.chemin("/proc/diskstats"), "a") as f:
                f.write(
                    ligne_disque(
                        "zd16", [100 * k, 0, 800 * k, 0] * 2 + [0, 5000 * k, 0]
                    )
                )

        compteurs(0)
        cree = int(MAINTENANT) - 90 * JOUR
        zget = "".join(
            "%s\t%s\t%s\tlocal\n" % (nom, cle, valeur)
            for nom, cle, valeur in (
                ("tank", "type", "filesystem"),
                ("tank", "mountpoint", "/tank"),
                ("tank", "used", 3000 * GIB),
                ("tank", "available", 500 * GIB),
                ("tank/subvol-101-disk-0", "type", "filesystem"),
                (
                    "tank/subvol-101-disk-0",
                    "mountpoint",
                    "/tank/subvol-101-disk-0",
                ),
                ("tank/subvol-101-disk-0", "recordsize", 131072),
                ("tank/subvol-101-disk-0", "refquota", 8 * GIB),
                ("tank/subvol-101-disk-0", "available", GIB // 4),
                ("tank/subvol-101-disk-0", "referenced", 8 * GIB - GIB // 4),
                ("tank/subvol-101-disk-0", "usedbydataset", 7 * GIB),
                ("tank/vm-120-disk-0", "type", "volume"),
                ("tank/vm-120-disk-0", "usedbysnapshots", 20 * GIB),
            )
        )
        sorties = sorties_zfs()
        sorties[CMD_ZFS_GET] = (0, zget)
        sorties[CMD_SNAPSHOTS] = (
            0,
            "tank/vm-120-disk-0@avant-maj\t%d\t%d\n" % (20 * GIB, cree),
        )
        systeme = FauxSysteme(
            sorties, binaires=("zpool", "zfs"), apres_dormir=compteurs
        )
        code, sortie, _e, systeme = lancer_main(
            self,
            a,
            ["--duration", "10", "--interval", "10", "--json"],
            systeme,
        )
        self.assertEqual(code, 0)
        donnees = json.loads(sortie)
        zfs = donnees["zfs"]
        self.assertEqual(zfs["space"]["tank"]["available_bytes"], 500 * GIB)
        self.assertEqual(
            [x["name"] for x in zfs["old_snapshots"]["120"]["snapshots"]],
            ["avant-maj"],
        )
        self.assertEqual(
            [(x["vmid"], x["ok"]) for x in zfs["postgresql"]], [("101", False)]
        )
        ids = {x["id"] for x in donnees["suggestions"]}
        for attendu in (
            "guest_disk_full",
            "guest_old_snapshots",
            "zfs_recordsize_postgresql",
        ):
            self.assertIn(attendu, ids)
        self.assertEqual(donnees["disks"]["zd16"]["guest"], "120")
        self.assertEqual(donnees["disks"]["zd16"]["zvol"], "tank/vm-120-disk-0")


# ----------------------------------------------------------------------- #
# Attentes des pools par intervalle (zpool iostat -y)
# ----------------------------------------------------------------------- #
def ligne_iostat(pool_, rops, wops, total_r, total_w, syncq_w=0):
    ns = lambda ms: str(int(ms * 1e6)) if ms is not None else "-"  # noqa: E731
    return (
        "\t".join(
            [
                pool_,
                "1",
                "2",
                str(rops),
                str(wops),
                "0",
                "0",
                ns(total_r),
                ns(total_w),
                ns(total_r),
                ns(total_w),
                "-",
                ns(syncq_w),
                "-",
                "0",
            ]
        )
        + "\n"
    )


class TestIostatParIntervalle(unittest.TestCase):
    def test_commande(self):
        self.assertEqual(hpa.commande_iostat(30, 10)[-2:], ["10", "3"])
        self.assertEqual(hpa.commande_iostat(600, 2.5)[-2:], ["2", "300"])
        self.assertEqual(hpa.commande_iostat(1, 5)[-2:], ["1", "1"])
        self.assertEqual(hpa.commande_iostat(45)[-2:], ["45", "1"])

    def test_moyenne_ponderee_centile_et_pic(self):
        sortie = "".join(
            [ligne_iostat("tank", 10, 1, 2.0, 1.0)] * 18
            + [
                ligne_iostat("tank", 30, 3, 60.0, 9.0),
                ligne_iostat("tank", 0, 1, None, 3.0),
                ligne_iostat("rpool", 5, 5, 0.5, 0.5),
            ]
        )
        res = hpa.analyser_iostat(sortie)
        tank = res["tank"]
        self.assertEqual(tank["intervals"], 20)
        # (18 × 10 × 2 + 30 × 60) / (180 + 30)
        self.assertAlmostEqual(tank["total_r"], 2160 / 210.0)
        self.assertAlmostEqual(tank["read_max"], 60.0)
        self.assertAlmostEqual(tank["read_p95"], 60.0)
        self.assertAlmostEqual(tank["write_max"], 9.0)
        self.assertEqual(res["rpool"]["intervals"], 1)

    def test_verdict_watch_et_texte(self):
        sortie = "".join(
            [ligne_iostat("tank", 10, 1, 2.0, 1.0)] * 3
            + [ligne_iostat("tank", 10, 1, 40.0, 1.0)]
        )
        z = {"pools": {"tank": {"latency_ms": hpa.analyser_iostat(sortie)["tank"]}}}
        verdict = hpa.verdict_disques({}, {"some_avg": 0.0, "full_avg": 0.0}, z)
        self.assertEqual(verdict["level"], "watch")
        self.assertIn("pool tank: reads waited", verdict["reason"])
        pool_ = {
            "size_bytes": None,
            "cap_pct": None,
            "frag_pct": None,
            "health": "ONLINE",
            "ashift": "12",
            "vdev_types": [],
            "data_disks": [],
            "media": [],
            "log_disks": [],
            "cache_disks": [],
            "special_disks": [],
            "unresolved_vdevs": [],
            "scrub": "",
            "latency_ms": z["pools"]["tank"]["latency_ms"],
        }
        texte = "\n".join(hpa._texte_pool("tank", pool_, hpa.Rendu(False)))
        self.assertIn("(zpool iostat -y, 4 interval(s))", texte)
        self.assertIn("[WATCH] reads waited", texte)
        z["pools"]["tank"]["latency_ms"] = hpa.analyser_iostat(
            ligne_iostat("tank", 10, 1, 2.0, 1.0)
        )["tank"]
        verdict = hpa.verdict_disques({}, {"some_avg": 0.0, "full_avg": 0.0}, z)
        self.assertEqual(verdict["level"], "ok")


# ----------------------------------------------------------------------- #
# Sauvegardes vzdump : section, rétention qui ne s'applique pas
# ----------------------------------------------------------------------- #
STORAGE_CFG = (
    "dir: local\n\tpath /var/lib/vz\n\tcontent iso,vztmpl\n\n"
    "dir: sauvegardes\n\tpath /tank/sauvegardes\n\tcontent backup\n"
    "\tprune-backups keep-last=2\n\n"
    "zfspool: tank\n\tpool tank\n\tcontent images,rootdir\n"
)
JOBS_SAUVEGARDE = (
    "vzdump: backup-exemple-1\n\tschedule 02:00\n\tall 1\n"
    "\tstorage sauvegardes\n\tmode snapshot\n\tcompress zstd\n"
)

# Table des montages : racine ZFS, pool tank, un NFS (adresse RFC 5737).
MONTAGES = (
    "rpool/ROOT/pve-1 / zfs rw,relatime,xattr,noacl 0 0\n"
    "proc /proc proc rw,nosuid,nodev,noexec,relatime 0 0\n"
    "tank /tank zfs rw,xattr,noacl 0 0\n"
    "192.0.2.10:/export/sauvegardes /mnt/pve/nas nfs4 rw,hard 0 0\n"
    "/dev/sdz1 /mnt/disque\\040usb ext4 rw,relatime 0 0\n"
)


def nom_sauvegarde(genre, vmid, jours):
    """Le nom vzdump d'une sauvegarde faite `jours` avant MAINTENANT, et
    son epoch (heure locale, comme Proxmox l'écrit)."""
    t = time.localtime(MAINTENANT - jours * JOUR)
    nom = "vzdump-%s-%s-%04d_%02d_%02d-%02d_%02d_%02d.tar.zst" % (
        genre,
        vmid,
        t.tm_year,
        t.tm_mon,
        t.tm_mday,
        t.tm_hour,
        t.tm_min,
        t.tm_sec,
    )
    return nom, time.mktime(t)


class FauxPvesm(FauxSysteme):
    def __init__(self, vus):
        super().__init__(
            {
                ("pvesm", "list", "sauvegardes", "--content", "backup"): (
                    0,
                    "Volid Format Type Size VMID\n"
                    + "".join("ligne %d\n" % i for i in range(vus)),
                )
            },
            binaires=("pvesm",),
        )


class TestSauvegardes(unittest.TestCase):
    def setUp(self):
        a = self.a = Arbre(self)
        a.ecrire("/etc/pve/storage.cfg", STORAGE_CFG)
        a.ecrire("/etc/pve/jobs.cfg", JOBS_SAUVEGARDE)
        a.ecrire("/etc/vzdump.conf", "# defaults\nbwlimit: 0\n")
        a.ecrire("/proc/mounts", MONTAGES)
        dump = "/tank/sauvegardes/dump"
        for genre, vmid, jours, ou in (
            ("lxc", "101", 1, ""),
            ("lxc", "101", 2, ""),
            ("lxc", "101", 3, "/latest"),
            ("lxc", "101", 4, "/latest"),
            ("qemu", "120", 1, ""),
            ("qemu", "555", 30, "/latest"),
        ):
            nom, _t = nom_sauvegarde(genre, vmid, jours)
            a.ecrire(dump + ou + "/" + nom, "x" * 1000)
        a.ecrire(dump + "/notes.log", "journal")
        a.dossier(dump + "/vzdumptmp1234_101")
        os.utime(
            a.chemin(dump + "/vzdumptmp1234_101"),
            (MAINTENANT - 3 * JOUR, MAINTENANT - 3 * JOUR),
        )
        self.noms = {
            "101": ("lxc", "ct-web", "hostname: ct-web\n"),
            "120": ("vm", "vm-demo", "name: vm-demo\n"),
        }
        self.taches = [
            (
                int(MAINTENANT) - JOUR - 600,
                int(MAINTENANT) - JOUR,
                "vzdump",
                "",
                "OK",
            ),
            (
                int(MAINTENANT) - 9 * JOUR,
                int(MAINTENANT) - 9 * JOUR + 60,
                "vzdump",
                "101",
                "OK",
            ),
            (
                int(MAINTENANT) - JOUR,
                int(MAINTENANT) - JOUR + 5,
                "qmstart",
                "120",
                "OK",
            ),
        ]
        self.z = zfs_espace(
            {
                "tank": {"mountpoint": "/tank", "used": 3000 * GIB},
                "tank/subvol-101-disk-0": {"mountpoint": "/tank/subvol-101-disk-0"},
            }
        )

    def section(self, vus=3, systeme=True):
        return hpa.sauvegardes(
            self.a.racine,
            FauxPvesm(vus) if systeme else None,
            self.noms,
            self.z,
            self.taches,
            MAINTENANT,
        )

    def test_section(self):
        section = self.section()
        self.assertEqual(len(section["storages"]), 1)
        s = section["storages"][0]
        self.assertEqual(s["storage"], "sauvegardes")
        self.assertEqual(s["path"], "/tank/sauvegardes/dump")
        self.assertEqual(s["backups"], 6)
        self.assertEqual(s["retention"], "keep-last=2")
        self.assertEqual(s["pool"], "tank")
        self.assertTrue(s["pool_has_guests"])
        self.assertTrue(s["complete"])
        compte = {x["vmid"]: x["count"] for x in s["per_guest"]}
        self.assertEqual(compte, {"101": 4, "120": 1, "555": 1})
        self.assertEqual(
            [x["path"] for x in s["leftovers"]],
            ["/tank/sauvegardes/dump/vzdumptmp1234_101"],
        )
        self.assertEqual(
            section["jobs"][0],
            {
                "id": "backup-exemple-1",
                "schedule": "02:00",
                "storage": "sauvegardes",
                "guests": "all",
                "mode": "snapshot",
                "compress": "zstd",
                "retention": "",
                "enabled": True,
            },
        )
        self.assertEqual(
            [(x["vmid"], x["status"]) for x in section["recent"]], [("", "OK")]
        )

    def test_retention_qui_ne_s_applique_pas(self):
        s = self.section(vus=3)["storages"][0]
        self.assertEqual(s["hidden"]["count"], 3)
        self.assertEqual(s["hidden"]["seen_by_proxmox"], 3)
        self.assertEqual(s["hidden"]["folders"], ["latest"])
        self.assertTrue(
            all(
                p.startswith("/tank/sauvegardes/dump/latest/vzdump-")
                for p in s["hidden"]["paths"]
            )
        )
        trop = s["beyond_retention"]
        self.assertEqual([(x["vmid"], x["count"]) for x in trop], [("101", 2)])
        self.assertTrue(all("/latest/" in p for p in trop[0]["paths"]))
        self.assertEqual([x["vmid"] for x in s["gone"]], ["555"])

    def test_tout_vu_par_proxmox_ou_sans_sous_dossier(self):
        s = self.section(vus=6)["storages"][0]
        self.assertIsNone(s["hidden"])
        shutil.rmtree(self.a.chemin("/tank/sauvegardes/dump/latest"))
        systeme = FauxPvesm(0)
        hpa.sauvegardes(self.a.racine, systeme, self.noms, self.z, [], MAINTENANT)
        self.assertEqual(systeme.appels, [])

    def test_conseils_en_lecture_seule(self):
        section = self.section()
        conseils = hpa.Conseils()
        hpa.conseils_sauvegardes(section, self.noms, self.z, conseils, MAINTENANT)
        par = {c["id"]: c for c in conseils.liste}
        self.assertEqual(
            sorted(par),
            [
                "backup_beyond_retention",
                "backup_guest_gone",
                "backup_leftover",
                "backup_retention_hidden",
                "backup_same_pool",
            ],
        )
        cache = par["backup_retention_hidden"]
        self.assertEqual(cache["priority"], "high")
        self.assertIn(
            "6 backup(s) under /tank/sauvegardes/dump but Proxmox sees 3",
            cache["text"],
        )
        self.assertIn("sub-folder(s) (latest)", cache["text"])
        self.assertIn(
            "ls -1t /tank/sauvegardes/dump/latest | head -12",
            cache["commands"],
        )
        self.assertIn("101 (ct-web): 2", par["backup_beyond_retention"]["text"])
        for c in conseils.liste:
            for commande in c["commands"]:
                self.assertIsNone(
                    re.search(r"(^|[\s;|&])(rm|xargs|unlink)\s", commande),
                    commande,
                )
                self.assertNotIn("prune-backups", commande)

    def test_sans_retention(self):
        self.a.ecrire(
            "/etc/pve/storage.cfg",
            STORAGE_CFG.replace("\tprune-backups keep-last=2\n", ""),
        )
        for jours in (5, 6):
            nom, _t = nom_sauvegarde("lxc", "101", jours)
            self.a.ecrire("/tank/sauvegardes/dump/" + nom, "x")
        section = self.section(vus=8)
        s = section["storages"][0]
        self.assertEqual(s["retention"], "")
        self.assertEqual(s["beyond_retention"], [])
        conseils = hpa.Conseils()
        hpa.conseils_sauvegardes(section, self.noms, self.z, conseils, MAINTENANT)
        sans = [c for c in conseils.liste if c["id"] == "backup_no_retention"]
        self.assertEqual(sans[0]["priority"], "high")
        self.assertIn("fill pool tank (used 85 %)", sans[0]["text"])

    def test_retentions(self):
        self.assertEqual(hpa.retention({"prune-backups": "keep-all=1"}), "")
        self.assertEqual(
            hpa.retention({"prune-backups": "keep-daily=7, keep-weekly=0"}),
            "keep-daily=7",
        )
        self.assertEqual(hpa.retention({"maxfiles": "3"}), "maxfiles=3")
        self.assertEqual(hpa.derniers_gardes("maxfiles=3"), 3)
        self.assertIsNone(hpa.derniers_gardes("keep-last=2,keep-daily=7"))

    def test_dumpdir_d_un_job_et_texte(self):
        self.a.ecrire("/etc/vzdump.conf", "dumpdir: /mnt/externe/\n")
        nom, _t = nom_sauvegarde("qemu", "120", 1)
        self.a.ecrire("/mnt/externe/" + nom, "x")
        section = self.section()
        externe = section["storages"][1]
        self.assertEqual(
            (externe["storage"], externe["path"], externe["backups"]),
            ("dumpdir", "/mnt/externe", 1),
        )
        self.assertIsNone(externe["hidden"])
        texte = "\n".join(hpa._texte_sauvegardes(section, hpa.Rendu(False)))
        self.assertIn("BACKUPS (vzdump)", texte)
        self.assertIn(
            "storage sauvegardes (/tank/sauvegardes/dump) - 6 backup(s)",
            texte,
        )
        self.assertIn("retention: keep-last=2", texte)
        self.assertIn(
            "[LIMITING] 3 backup(s) in sub-folder(s) that Proxmox does not"
            " see (latest)",
            texte,
        )
        self.assertIn("beyond the retention: 101 (ct-web), 2 backup(s)", texte)
        self.assertIn(
            "job backup-exemple-1: schedule 02:00, storage sauvegardes,"
            " guests all of them",
            texte,
        )
        self.assertIn("backups of the last 3 days", texte)

    def test_rien_a_dire_sans_stockage_ni_job(self):
        a = Arbre(self)
        self.assertIsNone(hpa.sauvegardes(a.racine, None, {}, None, None, MAINTENANT))

    def test_parcours_borne(self):
        with mock.patch.object(hpa, "SAUVEGARDES_ENTREES_MAX", 3):
            s = self.section()["storages"][0]
        self.assertFalse(s["complete"])

    def test_profondeur_et_liens_jamais_suivis(self):
        dump = "/tank/sauvegardes/dump"
        nom3, _t = nom_sauvegarde("qemu", "120", 5)
        nom4, _t = nom_sauvegarde("qemu", "120", 6)
        self.a.ecrire(dump + "/a/b/c/" + nom3, "x")
        self.a.ecrire(dump + "/a/b/c/d/" + nom4, "x")
        self.a.lien(dump + "/boucle", "..")
        self.a.lien(dump + "/autre", self.a.chemin("/tank"))
        s = self.section(vus=3)["storages"][0]
        self.assertEqual(s["backups"], 7)
        chemins = s["hidden"]["paths"] + [
            p for x in s["beyond_retention"] for p in x["paths"]
        ]
        self.assertIn(dump + "/a/b/c/" + nom3, chemins)
        self.assertFalse(
            any("/d/" in p or "boucle" in p or "autre" in p for p in chemins)
        )

    def test_retention_du_job_avant_celle_du_stockage(self):
        """Ordre de vzdump : le job, puis le stockage, puis vzdump.conf.
        Un job à keep-all=1 garde tout ; deux jobs aux rétentions
        différentes ne donnent aucune liste au-delà de la rétention."""
        job = JOBS_SAUVEGARDE + "\tprune-backups %s\n"
        cas = (
            (job % "keep-last=5", "keep-last=5", 0),
            (job % "keep-all=1", "", 0),
            (
                job
                % "keep-last=1"
                + "\nvzdump: backup-exemple-2\n\tschedule sun 03:00\n"
                "\tvmid 101\n\tstorage sauvegardes\n"
                "\tprune-backups keep-last=5\n",
                "keep-last=1 | keep-last=5",
                0,
            ),
            # Un job désactivé n'élague rien : le stockage décide.
            (job % "keep-last=5" + "\tenabled 0\n", "keep-last=2", 2),
        )
        for jobs, attendu, en_trop in cas:
            with self.subTest(attendu=attendu):
                self.a.ecrire("/etc/pve/jobs.cfg", jobs)
                s = self.section()["storages"][0]
                self.assertEqual(s["retention"], attendu)
                self.assertEqual(
                    sum(x["count"] for x in s["beyond_retention"]), en_trop
                )
        self.a.ecrire("/etc/pve/jobs.cfg", JOBS_SAUVEGARDE)
        self.a.ecrire("/etc/vzdump.conf", "prune-backups: keep-last=1\n")
        self.assertEqual(self.section()["storages"][0]["retention"], "keep-last=2")

    def test_invite_d_un_autre_noeud_pas_disparu(self):
        self.a.ecrire(
            "/etc/pve/nodes/autre/qemu-server/555.conf", "name: vm-ailleurs\n"
        )
        s = self.section()["storages"][0]
        self.assertEqual(s["gone"], [])
        noms = {x["vmid"]: x["name"] for x in s["per_guest"]}
        self.assertEqual(noms["555"], "vm-ailleurs")

    def test_sauvegarde_protegee_jamais_au_dela(self):
        recente, _t = nom_sauvegarde("lxc", "101", 1)
        ancienne, _t = nom_sauvegarde("lxc", "101", 4)
        self.a.ecrire("/tank/sauvegardes/dump/%s.protected" % recente, "")
        section = self.section()
        s = section["storages"][0]
        trop = s["beyond_retention"]
        self.assertEqual([(x["vmid"], x["count"]) for x in trop], [("101", 1)])
        self.assertTrue(trop[0]["paths"][0].endswith("/" + ancienne))
        par = {x["vmid"]: x for x in s["per_guest"]}
        self.assertEqual(par["101"]["protected"], 1)
        texte = "\n".join(hpa._texte_sauvegardes(section, hpa.Rendu(False)))
        self.assertIn("1 protected", texte)

    def test_pool_lu_dans_la_table_des_montages(self):
        montages = hpa.lire_montages(self.a.racine)
        self.assertEqual(
            hpa._pool_du_dossier("/tank/sauvegardes/dump", montages), "tank"
        )
        # Sous la racine ZFS d'un hôte, un NFS ou un disque ext4 n'est sur
        # aucun pool.
        self.assertEqual(hpa._pool_du_dossier("/mnt/pve/nas/dump", montages), "")
        self.assertEqual(hpa._pool_du_dossier("/mnt/disque usb/dump", montages), "")
        self.assertEqual(hpa._pool_du_dossier("/var/lib/vz/dump", montages), "rpool")
        self.assertEqual(hpa._pool_du_dossier("/tank/x", []), "")

    def test_stockage_en_reseau_ou_desactive_non_parcouru(self):
        self.a.ecrire(
            "/etc/pve/storage.cfg",
            STORAGE_CFG + "\nnfs: nas\n\tpath /mnt/pve/nas\n\tserver 192.0.2.10\n"
            "\texport /export/sauvegardes\n\tcontent backup\n"
            "\ndir: ancien\n\tpath /srv/ancien\n\tcontent backup\n\tdisable\n",
        )
        nom, _t = nom_sauvegarde("lxc", "101", 1)
        self.a.ecrire("/mnt/pve/nas/dump/" + nom, "x")
        self.a.ecrire("/srv/ancien/dump/" + nom, "x")
        sonde = ("stat", "-f", "-c", "%T", "/mnt/pve/nas")
        cas = (
            (FauxSysteme(binaires=("pvesm",)), "network storage, not probed"),
            (
                FauxSysteme(binaires=("pvesm", "stat"), muettes=(sonde,)),
                "network storage that did not answer within 10 s",
            ),
            (
                FauxSysteme({sonde: (1, "")}, binaires=("pvesm", "stat")),
                "network storage not readable",
            ),
            (
                FauxSysteme({sonde: (0, "nfs\n")}, binaires=("pvesm", "stat")),
                None,
            ),
        )
        for systeme, raison in cas:
            with self.subTest(raison=raison):
                section = hpa.sauvegardes(
                    self.a.racine, systeme, self.noms, self.z, [], MAINTENANT
                )
                par = {s["storage"]: s for s in section["storages"]}
                self.assertEqual(par["nas"]["skipped"], raison)
                self.assertEqual(par["nas"]["backups"], 0 if raison else 1)
                self.assertEqual(par["ancien"]["skipped"], "storage disabled")
                self.assertEqual(par["ancien"]["backups"], 0)
                if systeme.which("stat"):
                    self.assertIn(list(sonde), systeme.appels)
                texte = "\n".join(hpa._texte_sauvegardes(section, hpa.Rendu(False)))
                self.assertIn(
                    "storage ancien (/srv/ancien/dump) - not walked: storage disabled",
                    texte,
                )

    def test_pool_rempli_et_reste_recent(self):
        os.utime(
            self.a.chemin("/tank/sauvegardes/dump/vzdumptmp1234_101"),
            (MAINTENANT - 3600, MAINTENANT - 3600),
        )
        section = self.section()
        z = zfs_espace(
            {"tank/subvol-101-disk-0": {"mountpoint": "/tank/x"}},
            pools={"tank": {"size_bytes": 10000, "cap_pct": 90}},
        )
        conseils = hpa.Conseils()
        hpa.conseils_sauvegardes(section, self.noms, z, conseils, MAINTENANT)
        ids = [c["id"] for c in conseils.liste]
        self.assertIn("backup_fill_pool", ids)
        self.assertNotIn("backup_no_retention", ids)
        # Un vzdumptmp d'une heure appartient à une sauvegarde en cours.
        self.assertNotIn("backup_leftover", ids)

    def test_dans_le_rapport_json(self):
        a = hote_complet(self)
        a.ecrire("/etc/pve/storage.cfg", STORAGE_CFG)
        a.ecrire("/etc/pve/jobs.cfg", JOBS_SAUVEGARDE)
        nom, _t = nom_sauvegarde("lxc", "101", 1)
        a.ecrire("/tank/sauvegardes/dump/latest/" + nom, "x")
        systeme = FauxPvesm(0)
        code, sortie, _e, systeme = lancer_main(
            self,
            a,
            ["--duration", "10", "--interval", "10", "--json"],
            systeme,
        )
        self.assertEqual(code, 0)
        donnees = json.loads(sortie)
        s = donnees["backups"]["storages"][0]
        self.assertEqual(s["hidden"]["seen_by_proxmox"], 0)
        self.assertEqual(
            [x for x in systeme.appels if x[0] == "pvesm"],
            [["pvesm", "list", "sauvegardes", "--content", "backup"]],
        )
        ids = [x["id"] for x in donnees["suggestions"]]
        self.assertIn("backup_retention_hidden", ids)
        self.assertEqual(donnees["guest_config"]["checked"], 2)


# ----------------------------------------------------------------------- #
# Invité qui écrit beaucoup sur un pool rotatif
# ----------------------------------------------------------------------- #
def ligne_invite(vmid, genre, ecritures, pools_):
    return {
        "vmid": vmid,
        "kind": genre,
        "name": "invite-%s" % vmid,
        "io_source": "zfs",
        "writes_s_avg": ecritures,
        "reads_s_avg": 1.0,
        "pools": pools_,
    }


class TestEcrivains(unittest.TestCase):
    ZFS = {
        "pools": {
            "tank": {"media": ["HDD"]},
            "rapide": {"media": ["NVMe"]},
        }
    }

    def conseils(self, invites, some=8.0, noms=None):
        conseils = hpa.Conseils()
        hpa.conseils_ecrivains(
            invites, self.ZFS, {"some_avg": some}, noms or {}, conseils
        )
        return conseils.liste

    def test_ecrivain_sur_pool_rotatif(self):
        liste = self.conseils(
            [
                ligne_invite("101", "lxc", 30.0, ["tank"]),
                ligne_invite("120", "vm", 15.0, ["tank"]),
                ligne_invite("130", "vm", 5.0, ["rapide"]),
            ],
            noms={"120": ("vm", "vm-demo", "name: vm-demo\nagent: 1\n")},
        )
        self.assertEqual([c["id"] for c in liste], ["guest_heavy_writer"] * 2)
        ct, vm = liste
        self.assertIn("Container 101 (invite-101) makes 60 %", ct["text"])
        self.assertIn("rotational pool tank", ct["text"])
        self.assertTrue(ct["commands"][0].startswith("pct exec 101 -- sh -c "))
        self.assertTrue(
            vm["commands"][0].startswith("qm guest exec 120 --timeout 60 --")
        )

    def test_pool_rapide_attente_basse_ou_peu_d_ecritures(self):
        rapide = [ligne_invite("130", "vm", 50.0, ["rapide"])]
        self.assertEqual(self.conseils(rapide), [])
        tank = [ligne_invite("101", "vm", 50.0, ["tank"])]
        self.assertEqual(self.conseils(tank, some=1.0), [])
        self.assertEqual(self.conseils([ligne_invite("101", "vm", 3.0, ["tank"])]), [])
        sans_agent = self.conseils(tank)
        self.assertTrue(sans_agent[0]["commands"][0].endswith("# inside the VM"))

    def test_part_minimale_des_ecritures(self):
        """Sous ECRIVAIN_PART_MIN des écritures des invités, aucun conseil,
        même au-dessus de ECRIVAIN_OPS_MIN par seconde sur un pool
        rotatif."""
        liste = self.conseils(
            [
                ligne_invite("101", "lxc", 40.0, ["tank"]),
                ligne_invite("120", "vm", 14.0, ["tank"]),
                ligne_invite("140", "vm", 6.0, ["tank"]),
            ]
        )
        self.assertEqual(len(liste), 1)
        self.assertIn("Container 101", liste[0]["text"])


# ----------------------------------------------------------------------- #
# Configuration des invités au-delà de la perte de données
# ----------------------------------------------------------------------- #
class TestConfigInvites(unittest.TestCase):
    def setUp(self):
        a = self.a = Arbre(self)
        a.ecrire(
            "/etc/pve/lxc/101.conf",
            "hostname: ct-web\nmemory: 2048\nonboot: 1\nunprivileged: 1\n"
            "cores: 2\nrootfs: tank:subvol-101-disk-0,size=8G\n",
        )
        a.ecrire(
            "/etc/pve/lxc/102.conf",
            "hostname: ct-essai\nmemory: 512\nswap: 0\n"
            "rootfs: tank:subvol-102-disk-0,size=8G\n"
            "mp0: /srv/partage,mp=/mnt/partage\n"
            "lxc.apparmor.profile: unconfined\nlock: backup\n"
            "unused0: tank:subvol-102-disk-9\n",
        )
        a.ecrire(
            "/etc/pve/qemu-server/120.conf",
            "name: vm-demo\nmemory: 16384\nballoon: 0\nonboot: 1\n"
            "scsi0: tank:vm-120-disk-0,size=32G\n"
            "scsi1: tank:vm-120-disk-1,discard=on,size=8G\n"
            "ide2: tank:vm-120-cloudinit,media=cdrom\n"
            "net0: e1000=BC:24:11:00:00:01,bridge=vmbr0\n",
        )
        a.ecrire(
            "/etc/pve/qemu-server/121.conf",
            "name: vm-saine\nmemory: 2048\nonboot: 1\nagent: 1\n"
            "scsi0: tank:vm-121-disk-0,discard=on,size=32G\n"
            "net0: virtio=BC:24:11:00:00:02,bridge=vmbr0\n",
        )
        a.ecrire(
            "/etc/pve/qemu-server/9000.conf",
            "name: modele\ntemplate: 1\nscsi0: tank:base-9000-disk-0\n",
        )
        for chemin_cg in (
            "lxc/101",
            "lxc/102",
            "qemu.slice/120.scope",
            "qemu.slice/121.scope",
        ):
            a.dossier("/sys/fs/cgroup/" + chemin_cg)
        a.ecrire("/etc/pve/jobs.cfg", JOBS_SAUVEGARDE)
        a.ecrire("/etc/pve/storage.cfg", STORAGE_CFG)
        a.ecrire(
            "/var/log/pve/tasks/active",
            "UPID:pve-exemple:00001005:0001F00D:6543210F:vzdump:102:root@pam:\n",
        )
        a.dossier("/proc/%d" % 0x1005)

    def config(self, mem_gib=64, graves=(), zfs=None, anciens=None):
        conseils = hpa.Conseils()
        res = hpa.config_invites(
            self.a.racine,
            hpa.noms_invites(self.a.racine),
            faits(mem_total_kib=mem_gib * 1048576),
            {"pools": {}, "snapshots": []} if zfs is None else zfs,
            conseils,
            set(graves),
            anciens or {},
        )
        return res, {c["id"]: c for c in conseils.liste}, conseils.liste

    def test_constats(self):
        res, par, _liste = self.config()
        self.assertEqual(res["checked"], 4)
        self.assertEqual(
            sorted(par),
            [
                "ct_apparmor_unconfined",
                "ct_privileged",
                "guest_no_onboot",
                "vm_disk_no_discard",
                "vm_nic_emulated",
                "vm_no_agent",
            ],
        )
        self.assertEqual(par["guest_no_onboot"]["commands"], ["pct set 102 --onboot 1"])
        self.assertEqual(
            par["vm_nic_emulated"]["commands"],
            ["qm set 120 --net0 virtio=BC:24:11:00:00:01,bridge=vmbr0"],
        )
        discard = par["vm_disk_no_discard"]
        self.assertIn("disk(s) scsi0 without discard=on", discard["text"])
        self.assertEqual(
            discard["commands"][0],
            "qm set 120 --scsi0 tank:vm-120-disk-0,size=32G,discard=on"
            "   # applied at the next stop and start of the VM",
        )
        # Sans agent, fstrim se lance dans la VM, pas par qm guest exec.
        self.assertTrue(
            discard["commands"][-1].startswith("fstrim -av   # inside the VM")
        )
        self.assertTrue(all("9000" not in c["text"] for c in par.values()))

    def test_notes_et_lignes_ok(self):
        res, _par, _liste = self.config()
        notes = "\n".join(res["notes"])
        for attendu in (
            "Container 102 (ct-essai): locked (backup) by a task running now (vzdump)",
            "1 unused disk(s) kept (tank:subvol-102-disk-9)",
            "mp0 (/mnt/partage) is a folder of the host (/srv/partage)",
            "Container 102 (ct-essai): no processor limit",
            "512 MiB of memory and no swap",
            "VM 120 (vm-demo): 16 GiB of memory without ballooning",
        ):
            self.assertIn(attendu, notes)
        ok = {x.split(":")[0]: x for x in res["ok"]}
        self.assertIn(
            "starts with the host, in a backup job, guest agent enabled,"
            " every disk in the backups, none with an unsafe cache, no old"
            " snapshot",
            ok["VM 121 (vm-saine)"],
        )
        self.assertIn("unprivileged", ok["Container 101 (ct-web)"])

    def test_invite_avec_perte_de_donnees_sans_ligne_ok(self):
        res, _par, _l = self.config(graves={"121"}, anciens={"101": {}})
        ok = {x.split(":")[0]: x for x in res["ok"]}
        self.assertNotIn("VM 121 (vm-saine)", ok)
        self.assertNotIn("no old snapshot", ok["Container 101 (ct-web)"])
        res, _par, _l = self.config(zfs={"pools": {}, "snapshots": None})
        self.assertFalse(any("no old snapshot" in x for x in res["ok"]))

    def test_sans_zfs_pas_de_discard(self):
        _res, par, _l = self.config(zfs={})
        self.assertNotIn("vm_disk_no_discard", par)

    def test_discard_ignore_remplace_et_stockage_hors_zfs(self):
        """discard=ignore est remplacé, jamais doublé (qm set refuse une
        clé répétée) ; un disque d'un stockage hors ZFS n'est pas
        signalé, même sur un hôte qui a un pool."""
        self.a.ecrire(
            "/etc/pve/qemu-server/120.conf",
            "name: vm-demo\nmemory: 2048\nonboot: 1\nagent: 1\n"
            "scsi0: tank:vm-120-disk-0,discard=ignore,size=32G\n"
            "scsi1: local-lvm:vm-120-disk-1,size=8G\n",
        )
        _res, par, _l = self.config()
        discard = par["vm_disk_no_discard"]
        self.assertIn("disk(s) scsi0 without discard=on", discard["text"])
        self.assertEqual(
            discard["commands"][0],
            "qm set 120 --scsi0 tank:vm-120-disk-0,size=32G,discard=on"
            "   # applied at the next stop and start of the VM",
        )
        self.assertFalse(any("scsi1" in c for c in discard["commands"]))

    def test_memoire_promise_sur_zfs(self):
        # 2 + 0.5 + 16 + 2 Gio promis pour 24 Gio : 85 %.
        _res, par, _l = self.config(mem_gib=24)
        self.assertIn(
            "promised 85 % of the memory",
            par["guests_memory_high_zfs"]["text"],
        )
        _res, par, _l = self.config(mem_gib=64)
        self.assertNotIn("guests_memory_high_zfs", par)
        # Au-delà de la RAM : conseils_perte_donnees le dit déjà.
        _res, par, _l = self.config(mem_gib=16)
        self.assertNotIn("guests_memory_high_zfs", par)

    def test_texte_de_la_section(self):
        res, _par, _l = self.config()
        texte = "\n".join(hpa._texte_config_invites(res, hpa.Rendu(False)))
        self.assertIn("GUEST CONFIGURATIONS - 4 container(s) and VM(s)", texte)
        self.assertIn("[OK] VM 121 (vm-saine)", texte)
        self.assertIn("note: VM 120 (vm-demo): 16 GiB", texte)

    def test_ensemble_des_invites_graves(self):
        self.a.ecrire(
            "/etc/pve/qemu-server/122.conf",
            "name: vm-risquee\nscsi0: tank:vm-122-disk-0,cache=unsafe\n",
        )
        graves = hpa.conseils_config_vm(hpa.noms_invites(self.a.racine), hpa.Conseils())
        self.assertEqual(graves, {"122"})


# ----------------------------------------------------------------------- #
# État entre deux passages : fichier 0600 de root, comparaison, retrait
# ----------------------------------------------------------------------- #
def cmd_smart(nom):
    return ("smartctl", "-n", "standby", "-H", "-A", "/dev/" + nom)


def smart_ata(verdict="PASSED", **valeurs):
    """Une sortie de « smartctl -H -A » d'un disque ATA inventé : la table
    porte un attribut par `a<ID>=valeur brute`."""
    lignes = [
        "SMART overall-health self-assessment test result: %s" % verdict,
        "",
        "ID# ATTRIBUTE_NAME          FLAG     VALUE WORST THRESH TYPE"
        "      UPDATED  WHEN_FAILED RAW_VALUE",
    ]
    for cle, brute in sorted(valeurs.items(), key=lambda x: int(x[0][1:])):
        lignes.append(
            "%3d Exemple_Attribut        0x0032   100   100   000    Old_age"
            "   Always       -       %d" % (int(cle[1:]), brute)
        )
    return "\n".join(lignes) + "\n"


def systeme_root(sorties=None, binaires=("smartctl",), **kw):
    base = {cmd_smart("sda"): (0, smart_ata(a5=0, a187=0, a197=0, a198=0))}
    base.update(sorties or {})
    return FauxSysteme(base, binaires=binaires, uid=0, **kw)


def lire_json_etat(arbre):
    with open(hpa.chemin_etat(arbre.racine), encoding="utf-8") as f:
        return json.load(f)


class TestEtatEntrePassages(unittest.TestCase):
    def doc(self, **disques):
        return {
            "version": hpa.ETAT_VERSION,
            "tool": hpa.OUTIL,
            "saved": 1790000000,
            "disks": disques,
            "pools": {},
        }

    def test_ecrire_puis_lire_en_0600_sous_un_dossier_0700(self):
        a = Arbre(self)
        doc = self.doc(sda={"model": "EXAMPLE-HDD-4T", "counters": {"5": 0}})
        self.assertEqual(hpa.ecrire_etat(a.racine, doc), "")
        fichier = hpa.chemin_etat(a.racine)
        self.assertTrue(fichier.startswith(a.racine + hpa.ETAT_DOSSIER))
        self.assertEqual(os.stat(fichier).st_mode & 0o777, 0o600)
        dossier = os.path.dirname(fichier)
        self.assertEqual(os.stat(dossier).st_mode & 0o777, 0o700)
        self.assertEqual(hpa.lire_etat(a.racine), doc)
        # Le fichier temporaire est renommé, jamais laissé.
        self.assertEqual(os.listdir(dossier), [hpa.ETAT_FICHIER])
        doc["saved"] += 1
        self.assertEqual(hpa.ecrire_etat(a.racine, doc), "")
        self.assertEqual(hpa.lire_etat(a.racine)["saved"], 1790000001)

    def test_dossier_trop_ouvert_refermé(self):
        a = Arbre(self)
        a.dossier(hpa.ETAT_DOSSIER)
        os.chmod(a.chemin(hpa.ETAT_DOSSIER), 0o755)
        self.assertEqual(hpa.ecrire_etat(a.racine, self.doc()), "")
        self.assertEqual(os.stat(a.chemin(hpa.ETAT_DOSSIER)).st_mode & 0o777, 0o700)

    def test_dossier_lien_symbolique_refuse(self):
        a = Arbre(self)
        cible = a.chemin("/ailleurs")
        os.makedirs(cible)
        a.lien(hpa.ETAT_DOSSIER, cible)
        raison = hpa.ecrire_etat(a.racine, self.doc())
        self.assertIn("is not a directory", raison)
        self.assertEqual(os.listdir(cible), [])

    def test_dossier_d_un_autre_compte_refuse(self):
        a = Arbre(self)
        a.dossier(hpa.ETAT_DOSSIER)
        dossier = a.chemin(hpa.ETAT_DOSSIER)
        os.chmod(dossier, 0o700)
        autre = os.stat(dossier).st_uid + 1
        with mock.patch.object(hpa.os, "geteuid", return_value=autre):
            raison = hpa.ecrire_etat(a.racine, self.doc())
        self.assertIn("belongs to another account", raison)
        self.assertEqual(os.listdir(dossier), [])

    def test_lecture_refuse_sans_lever(self):
        a = Arbre(self)
        self.assertEqual(hpa.lire_etat(a.racine), {})
        fichier = hpa.chemin_etat(a.racine)
        for contenu in ("{pas du json", "[1]", '{"version": 99}', "NaN"):
            with self.subTest(contenu=contenu):
                a.ecrire(fichier[len(a.racine) :], contenu)
                self.assertEqual(hpa.lire_etat(a.racine), {})
        a.ecrire(fichier[len(a.racine) :], json.dumps(self.doc()))
        with mock.patch.object(hpa, "ETAT_TAILLE_MAX", 10):
            self.assertEqual(hpa.lire_etat(a.racine), {})
        os.unlink(fichier)
        cible = a.chemin("/autre.json")
        with open(cible, "w") as f:
            json.dump(self.doc(), f)
        os.symlink(cible, fichier)
        self.assertEqual(hpa.lire_etat(a.racine), {})

    def test_retirer(self):
        a = Arbre(self)
        self.assertEqual(hpa.retirer_etat(a.racine), (False, ""))
        hpa.ecrire_etat(a.racine, self.doc())
        self.assertEqual(hpa.retirer_etat(a.racine), (True, ""))
        self.assertFalse(os.path.exists(a.chemin(hpa.ETAT_DOSSIER)))

    def test_comparer(self):
        avant = self.doc(
            sda={"model": "M1", "counters": {"5": 0, "197": 2}},
            sdb={"model": "M2", "counters": {"5": 0}},
            sdc={"model": "M3", "counters": {"5": 9}},
        )
        avant["pools"] = {"tank": {"read": 0, "write": 0, "cksum": 3}}
        apres = self.doc(
            sda={"model": "M1", "counters": {"5": 8, "197": 2, "188": 4}},
            sdb={"model": "AUTRE", "counters": {"5": 50}},
            sdc={"model": "M3", "counters": {"5": 1}},
        )
        apres["pools"] = {"tank": {"read": 0, "write": 0, "cksum": 15}}
        self.assertEqual(
            hpa.comparer_etats(avant, apres),
            [
                {
                    "kind": "smart",
                    "name": "sda",
                    "counter": "5",
                    "before": 0,
                    "after": 8,
                },
                {
                    "kind": "pool",
                    "name": "tank",
                    "counter": "cksum",
                    "before": 3,
                    "after": 15,
                },
            ],
        )
        for abime in ({"disks": []}, {"disks": {"sda": "x"}}, {}):
            with self.subTest(abime=abime):
                self.assertEqual(hpa.comparer_etats(abime, apres), [])

    def test_fusion_garde_les_disques_non_lus(self):
        avant = self.doc(sdz={"model": "M", "counters": {"5": 1}})
        courant = self.doc(sda={"model": "M", "counters": {"5": 0}})
        fusion = hpa.fusionner_etats(avant, courant)
        self.assertEqual(sorted(fusion["disks"]), ["sda", "sdz"])

    def test_compteurs_des_pools_sommes(self):
        z = {
            "pools": {
                "tank": {
                    "device_errors": [
                        {"read": "0", "write": "0", "cksum": "12"},
                        {"read": "1.5K", "write": "0", "cksum": "0"},
                    ]
                }
            }
        }
        etat = hpa.etat_courant(faits(), z, 1790000000.5)
        self.assertEqual(etat["pools"]["tank"], {"read": 1500, "write": 0, "cksum": 12})
        self.assertEqual(etat["saved"], 1790000000)

    def test_l_audit_root_ecrit_puis_compare(self):
        a = hote_complet(self)
        argv = ["--duration", "20", "--interval", "10", "--json"]
        code, sortie, erreur, _s = lancer_main(self, a, argv, systeme_root())
        self.assertEqual(code, 0, erreur)
        premier = json.loads(sortie)["history"]
        self.assertIsNone(premier["previous"])
        self.assertIs(premier["saved"], True)
        self.assertEqual(premier["path"], hpa.chemin_etat(a.racine))
        etat = lire_json_etat(a)
        self.assertEqual(
            etat["disks"]["sda"],
            {
                "model": "EXAMPLE-HDD-4T",
                "counters": {"5": 0, "187": 0, "197": 0, "198": 0},
            },
        )
        ecrire_compteurs(a, 0)
        systeme = systeme_root(
            {cmd_smart("sda"): (0, smart_ata(a5=8, a187=0, a197=0, a198=0))}
        )
        code, sortie, _e, _s = lancer_main(self, a, argv, systeme)
        donnees = json.loads(sortie)
        self.assertEqual(
            donnees["history"]["changes"],
            [
                {
                    "kind": "smart",
                    "name": "sda",
                    "counter": "5",
                    "before": 0,
                    "after": 8,
                }
            ],
        )
        self.assertIsNotNone(donnees["history"]["previous"])
        grew = [c for c in donnees["suggestions"] if c["id"] == "smart_counter_grew"]
        self.assertEqual(len(grew), 1)
        self.assertEqual(grew[0]["priority"], "high")
        self.assertIn("reallocated sectors (attribute 5) 0 -> 8", grew[0]["text"])
        self.assertEqual(lire_json_etat(a)["disks"]["sda"]["counters"]["5"], 8)

    def test_hausse_nvme_et_188_dans_l_audit_mesure(self):
        """L'audit mesuré compare aussi les compteurs des détails SMART :
        erreurs de média d'un NVMe (sans table ATA) et attribut 188."""
        a = hote_complet(self)
        argv = ["--duration", "20", "--interval", "10", "--json"]

        def nvme(media):
            return (
                0,
                "SMART overall-health self-assessment test result: PASSED\n"
                "Media and Data Integrity Errors:    %d\n" % media,
            )

        code, _o, erreur, _s = lancer_main(
            self,
            a,
            argv,
            systeme_root(
                {
                    cmd_smart("nvme0n1"): nvme(0),
                    cmd_smart("sda"): (0, smart_ata(a5=0, a188=0)),
                }
            ),
        )
        self.assertEqual(code, 0, erreur)
        self.assertEqual(
            lire_json_etat(a)["disks"]["nvme0n1"]["counters"],
            {"nvme_media": 0},
        )
        ecrire_compteurs(a, 0)
        code, sortie, erreur, _s = lancer_main(
            self,
            a,
            argv,
            systeme_root(
                {
                    cmd_smart("nvme0n1"): nvme(5),
                    cmd_smart("sda"): (0, smart_ata(a5=0, a188=3)),
                }
            ),
        )
        self.assertEqual(code, 0, erreur)
        donnees = json.loads(sortie)
        self.assertEqual(
            sorted(
                (c["name"], c["counter"], c["before"], c["after"])
                for c in donnees["history"]["changes"]
            ),
            [("nvme0n1", "nvme_media", 0, 5), ("sda", "188", 0, 3)],
        )
        grew = {
            c["text"].split(":", 1)[0]
            for c in donnees["suggestions"]
            if c["id"] == "smart_counter_grew"
        }
        self.assertEqual(grew, {"nvme0n1", "sda"})

    def test_texte_de_l_historique(self):
        a = hote_complet(self)
        code, sortie, _e, _s = lancer_main(
            self, a, ["--duration", "20", "--interval", "10"], systeme_root()
        )
        self.assertEqual(code, 0)
        self.assertIn("HISTORY (state file of the host)", sortie)
        self.assertIn("first run with a state file", sortie)

    def test_sans_root_rien_n_est_ecrit(self):
        a = hote_complet(self)
        code, sortie, _e, _s = lancer_main(
            self, a, ["--duration", "20", "--interval", "10", "--json"]
        )
        donnees = json.loads(sortie)
        self.assertIs(donnees["history"]["saved"], False)
        self.assertTrue(
            any("state file not written (not root)" in n for n in donnees["notes"])
        )
        self.assertFalse(os.path.exists(a.chemin(hpa.ETAT_DOSSIER)))

    def test_no_state_ni_lu_ni_ecrit(self):
        a = hote_complet(self)
        hpa.ecrire_etat(a.racine, self.doc())
        avant = lire_json_etat(a)
        code, sortie, _e, _s = lancer_main(
            self,
            a,
            ["--duration", "20", "--interval", "10", "--json", "--no-state"],
            systeme_root(),
        )
        self.assertEqual(code, 0)
        self.assertIsNone(json.loads(sortie)["history"])
        self.assertEqual(lire_json_etat(a), avant)

    def test_remove_state(self):
        a = hote_complet(self)
        hpa.ecrire_etat(a.racine, self.doc())
        code, sortie, erreur, systeme = lancer_main(
            self, a, ["--remove-state"], compteurs=False
        )
        self.assertEqual(code, 0)
        self.assertEqual(sortie, "")
        self.assertIn("removed", erreur)
        self.assertFalse(os.path.exists(hpa.chemin_etat(a.racine)))
        self.assertEqual(systeme.appels, [])
        code, _o, erreur, _s = lancer_main(self, a, ["--remove-state"], compteurs=False)
        self.assertEqual(code, 0)
        self.assertIn("absent: nothing to do", erreur)

    @unittest.skipIf(os.geteuid() == 0, "root passe outre les droits")
    def test_remove_state_refuse_code_2(self):
        a = hote_complet(self)
        hpa.ecrire_etat(a.racine, self.doc())
        dossier = a.chemin(hpa.ETAT_DOSSIER)
        os.chmod(dossier, 0o500)
        self.addCleanup(os.chmod, dossier, 0o700)
        code, _o, erreur, _s = lancer_main(self, a, ["--remove-state"], compteurs=False)
        self.assertEqual(code, 2)
        self.assertIn("Cannot remove the state file", erreur)


# ----------------------------------------------------------------------- #
# Santé sans mesure (--health)
# ----------------------------------------------------------------------- #
class FauxSystemeEspace(FauxSysteme):
    def __init__(self, *args, espace=None, **kw):
        super().__init__(*args, **kw)
        self._espace = espace

    def espace(self, _chemin):
        return self._espace


CMD_JOURNAL = (
    "journalctl",
    "-k",
    "--since",
    "-24h",
    "-p",
    "warning",
    "-o",
    "short-iso",
    "--no-pager",
)


def ligne_tache(debut, fin, genre, vmid, statut):
    return "UPID:pve-exemple:0000ABCD:00000000:%08X:%s:%s:root@pam: %08X %s\n" % (
        debut,
        genre,
        vmid,
        fin,
        statut,
    )


class TestDetailsSmart(unittest.TestCase):
    def test_ata(self):
        texte = smart_ata(a5=0, a9=26280, a188=4, a194=41, a199=2)
        self.assertEqual(
            hpa.analyser_details_smart(texte),
            {
                "counters": {"5": 0, "188": 4, "199": 2},
                "hours": 26280,
                "temp": 41,
                "nvme": {},
            },
        )

    def test_nvme(self):
        texte = (
            "SMART overall-health self-assessment test result: PASSED\n"
            "Critical Warning:                   0x04\n"
            "Temperature:                        48 Celsius\n"
            "Available Spare:                    7%\n"
            "Percentage Used:                    93%\n"
            "Power On Hours:                     12,345\n"
            "Media and Data Integrity Errors:    3\n"
        )
        d = hpa.analyser_details_smart(texte)
        self.assertEqual(d["hours"], 12345)
        self.assertEqual(d["temp"], 48)
        self.assertEqual(d["nvme"], {"critical": 4, "media": 3, "used": 93, "spare": 7})


class TestSante(unittest.TestCase):
    def sante(self, systeme, args=("--json",), arbre=None):
        a = arbre or hote_complet(self)
        code, sortie, erreur, systeme = lancer_main(
            self, a, ["--health"] + list(args), systeme, compteurs=False
        )
        self.assertEqual(systeme.dormis, [])
        return code, sortie, erreur, a

    def constats(self, sortie):
        return {c["id"]: c for c in json.loads(sortie)["findings"]}

    def test_sain_code_0(self):
        code, sortie, _e, a = self.sante(systeme_root(), args=())
        self.assertEqual(code, 0)
        self.assertIn("HOST HEALTH - pve-example", sortie)
        self.assertIn("[OK] sda: SMART passed, no failure counter", sortie)
        self.assertIn("[INFO] nvme0n1: smartctl gave no health verdict.", sortie)
        self.assertIn("Status: ok (exit code 0)", sortie)
        # L'état est écrit comme par l'audit.
        self.assertIn("sda", lire_json_etat(a)["disks"])

    def test_json(self):
        code, sortie, _e, _a = self.sante(systeme_root())
        donnees = json.loads(sortie)
        self.assertEqual(
            set(donnees),
            {
                "schema",
                "tool",
                "mode",
                "host",
                "checked",
                "status",
                "findings",
                "history",
                "inside",
                "notes",
            },
        )
        self.assertEqual(donnees["mode"], "health")
        self.assertEqual(donnees["status"], "ok")

    def test_secteurs_illisibles_code_3(self):
        systeme = systeme_root({cmd_smart("sda"): (0, smart_ata(a5=0, a197=3, a198=0))})
        code, sortie, _e, _a = self.sante(systeme)
        self.assertEqual(code, 3)
        c = self.constats(sortie)["smart_signs:sda"]
        self.assertEqual(c["level"], "problem")
        self.assertIn("sectors pending reallocation 3 (attribute 197)", c["text"])

    def test_crc_compte_seulement_en_hausse(self):
        systeme = systeme_root({cmd_smart("sda"): (0, smart_ata(a5=0, a199=4))})
        code, sortie, _e, a = self.sante(systeme)
        self.assertEqual(code, 0)
        self.assertNotIn("smart_signs:sda", self.constats(sortie))
        etat = lire_json_etat(a)
        etat["disks"]["sda"]["counters"]["199"] = 1
        hpa.ecrire_etat(a.racine, etat)
        systeme = systeme_root({cmd_smart("sda"): (0, smart_ata(a5=0, a199=4))})
        code, sortie, _e, _a = self.sante(systeme, arbre=a)
        self.assertEqual(code, 1)
        c = self.constats(sortie)["smart_signs:sda"]
        self.assertEqual(c["level"], "watch")
        self.assertIn("interface CRC errors (cable) 4 (was 1)", c["text"])

    def test_hausse_de_5_grave(self):
        a = hote_complet(self)
        hpa.ecrire_etat(
            a.racine,
            {
                "version": hpa.ETAT_VERSION,
                "saved": 1789990000,
                "disks": {"sda": {"model": "EXAMPLE-HDD-4T", "counters": {"5": 2}}},
                "pools": {},
            },
        )
        systeme = systeme_root({cmd_smart("sda"): (0, smart_ata(a5=6))})
        code, sortie, _e, _a = self.sante(systeme, arbre=a)
        self.assertEqual(code, 3)
        donnees = json.loads(sortie)
        self.assertEqual(donnees["history"]["changes"][0]["after"], 6)
        self.assertIn("(was 2)", self.constats(sortie)["smart_signs:sda"]["text"])

    def test_smart_failed(self):
        systeme = systeme_root({cmd_smart("sda"): (0, smart_ata("FAILED!"))})
        code, sortie, _e, _a = self.sante(systeme)
        self.assertEqual(code, 3)
        self.assertEqual(self.constats(sortie)["smart_failed:sda"]["level"], "problem")

    def test_nvme_use(self):
        texte = (
            "SMART overall-health self-assessment test result: PASSED\n"
            "Percentage Used:                    95%\n"
        )
        systeme = systeme_root({cmd_smart("nvme0n1"): (0, texte)})
        code, sortie, _e, _a = self.sante(systeme)
        self.assertEqual(code, 1)
        self.assertIn(
            "NVMe wear 95 %",
            self.constats(sortie)["smart_signs:nvme0n1"]["text"],
        )

    def test_sans_smartctl_en_root(self):
        code, sortie, _e, _a = self.sante(FauxSysteme(uid=0))
        self.assertEqual(code, 1)
        self.assertEqual(
            self.constats(sortie)["smart_missing"]["commands"],
            ["apt install smartmontools"],
        )

    def test_pools(self):
        sorties = sorties_zfs()
        systeme = systeme_root(sorties, binaires=("smartctl", "zpool", "zfs"))
        code, sortie, _e, _a = self.sante(systeme)
        self.assertEqual(code, 3)
        c = self.constats(sortie)
        self.assertEqual(c["pool_health:tank"]["level"], "problem")
        self.assertEqual(c["pool_scrub_old:rpool"]["level"], "watch")
        self.assertEqual(c["pool_capacity:tank"]["level"], "watch")

    def test_journal_du_noyau(self):
        systeme = systeme_root(
            {
                CMD_JOURNAL: (
                    0,
                    "2026-11-20T10:00:00 pve-exemple kernel: blk_update_request:"
                    " I/O error, dev sda, sector 1234\n"
                    "2026-11-20T10:00:01 pve-exemple kernel: autre chose\n",
                )
            },
            binaires=("smartctl", "journalctl"),
        )
        code, sortie, _e, _a = self.sante(systeme)
        self.assertEqual(code, 3)
        c = self.constats(sortie)["kernel_disk"]
        self.assertIn("1 disk or blocked-task message(s)", c["text"])
        self.assertIn("I/O error, dev sda", c["text"])

    def test_racine_presque_pleine(self):
        base = systeme_root()
        systeme = FauxSystemeEspace(
            base.sorties,
            binaires=("smartctl",),
            uid=0,
            espace=(5 * GIB, 100 * GIB),
        )
        code, sortie, _e, _a = self.sante(systeme)
        self.assertEqual(code, 1)
        self.assertIn(
            "5.0 GiB free of 100.0 GiB",
            self.constats(sortie)["root_full"]["text"],
        )
        systeme._espace = (4 * GIB, 100 * GIB)
        code, sortie, _e, _a = self.sante(systeme)
        self.assertEqual(self.constats(sortie)["root_full"]["level"], "problem")

    def test_sauvegardes(self):
        a = hote_complet(self)
        mur = 1790000000
        a.ecrire(
            "/var/log/pve/tasks/index",
            ligne_tache(mur - 9 * 86400, mur - 9 * 86400 + 60, "vzdump", "101", "OK")
            + ligne_tache(mur - 3600, mur - 3500, "vzdump", "101", "job errors"),
        )
        a.ecrire(
            "/etc/pve/jobs.cfg",
            "vzdump: sauvegarde-exemple\n\tall 1\n\tschedule 02:00\n",
        )
        code, sortie, _e, _a = self.sante(systeme_root(), arbre=a)
        self.assertEqual(code, 1)
        c = self.constats(sortie)
        self.assertIn("1 failed in 3 days", c["backups_failed"]["text"])
        self.assertIn("job errors", c["backups_failed"]["text"])
        self.assertIn("backups_none_recent", c)

    def test_service_inactif(self):
        systeme = systeme_root(
            {("systemctl", "is-active", "smartmontools"): (3, "inactive\n")},
            binaires=("smartctl", "systemctl"),
        )
        code, sortie, _e, _a = self.sante(systeme)
        self.assertEqual(code, 1)
        self.assertEqual(
            self.constats(sortie)["service_inactive:smartmontools"]["commands"],
            ["systemctl enable --now smartmontools"],
        )

    def test_modes_incompatibles(self):
        a = hote_complet(self)
        for argv in (
            ["--health", "--raw-state"],
            ["--health", "--remove-state"],
            ["--io-latency", "--health"],
            ["--inside", "--raw-state"],
            ["--inside", "--remove-state"],
        ):
            with self.subTest(argv=argv):
                code, sortie, erreur, systeme = lancer_main(
                    self, a, argv, compteurs=False
                )
                self.assertEqual(code, 2)
                self.assertIn("Cannot run:", erreur)
                self.assertEqual(systeme.appels, [])

    def test_options_du_profil_ignorees_sans_mesure(self):
        code, _o, _e, _a = self.sante(
            systeme_root(), args=("--json", "--parent-files", "--collect")
        )
        self.assertEqual(code, 0)


# ----------------------------------------------------------------------- #
# État brut (--raw-state)
# ----------------------------------------------------------------------- #
class TestEtatBrut(unittest.TestCase):
    def test_masquer(self):
        for texte, attendu in (
            ("\tpassword s3cr3t-exemple", "\tpassword ***"),
            ("cipassword: $5$exemple", "cipassword: ***"),
            ("token=abc123 reste", "token=***"),
            (
                "#Admin password: cheval correct pile agrafe",
                "#Admin password: ***",
            ),
            ('password = "deux mots" ; suite', "password = *** ; suite"),
            ("secret: 'trois mots ici'", "secret: ***"),
            ('psk "non fermé reste', "psk ***"),
            ("api_key: cle-exemple", "api_key: ***"),
            (
                "url https://compte:mot@example.org/x",
                "url https://***@example.org/x",
            ),
            ("keyboard: fr", "keyboard: fr"),
            ("password\nsuite visible", "password\nsuite visible"),
        ):
            with self.subTest(texte=texte):
                self.assertEqual(hpa.masquer(texte), attendu)

    def test_bloc_borne_et_propre(self):
        texte = "\n".join("ligne %d" % i for i in range(350))
        bloc = hpa.bloc_brut("titre", texte)
        self.assertEqual(bloc[:4], ["", "## titre", "", "```text"])
        self.assertEqual(bloc[-2], "... 50 more line(s)")
        self.assertEqual(bloc[-1], "```")
        self.assertEqual(len(bloc), 4 + hpa.BRUT_LIGNES_MAX + 2)
        dernieres = hpa.bloc_brut("journal", texte, dernieres=True)
        self.assertEqual(dernieres[4], "... 50 earlier line(s)")
        self.assertEqual(dernieres[-2], "ligne 349")
        bloc = hpa.bloc_brut("x", "a\x1b[2Jb\tc ```")
        self.assertEqual(bloc[4], "a?[2Jb\tc '''")

    def test_main(self):
        a = hote_complet(self)
        a.ecrire(
            "/etc/pve/storage.cfg",
            "cifs: partage-exemple\n\tserver 192.0.2.10\n"
            "\tusername lecteur\n\tpassword s3cr3t-exemple\n",
        )
        a.ecrire("/proc/mdstat", "Personalities : [raid1]\n")
        a.ecrire("/sys/module/zfs/parameters/zfs_arc_max", "0\n")
        mur = 1790000000
        a.ecrire(
            "/var/log/pve/tasks/index",
            ligne_tache(mur - 30 * 86400, mur - 30 * 86400, "vzdump", "101", "OK")
            + ligne_tache(mur - 3600, mur - 3500, "vzdump", "120", "OK"),
        )
        # En root, avec un fichier d'état d'un passage précédent : il est
        # montré (masqué), jamais réécrit.
        hpa.ecrire_etat(
            a.racine,
            {
                "version": hpa.ETAT_VERSION,
                "tool": hpa.OUTIL,
                "saved": mur - 86400,
                "disks": {"sda": {"model": "EXAMPLE-HDD-4T", "counters": {"5": 0}}},
                "pools": {},
            },
        )
        fichier_etat = hpa.chemin_etat(a.racine)
        with open(fichier_etat, "rb") as f:
            contenu_etat = f.read()
        os.utime(fichier_etat, (mur - 86400, mur - 86400))
        systeme = FauxSysteme(
            {("df", "-h"): (0, "Filesystem Size\n/dev/exemple 10G\n")},
            binaires=("df",),
            uid=0,
        )
        code, sortie, erreur, systeme = lancer_main(
            self, a, ["--raw-state"], systeme, compteurs=False
        )
        self.assertEqual(code, 0, erreur)
        self.assertEqual(systeme.dormis, [])
        self.assertTrue(sortie.startswith("# Raw state of pve-example\n"))
        self.assertIn("keep it private", sortie)
        self.assertIn("## df - df -h", sortie)
        self.assertIn("/dev/exemple 10G", sortie)
        self.assertIn("(not available: zpool missing", sortie)
        self.assertIn("\tpassword ***", sortie)
        self.assertNotIn("s3cr3t-exemple", sortie)
        self.assertIn("## /proc/mdstat", sortie)
        self.assertIn("zfs_arc_max=0", sortie)
        self.assertIn(":vzdump:120:", sortie)
        self.assertNotIn(":vzdump:101:", sortie)
        self.assertIn("## Container 101 (ct-web)", sortie)
        self.assertIn("## VM 120 (vm-demo)", sortie)
        self.assertIn("## State file %s" % fichier_etat, sortie)
        self.assertIn('"EXAMPLE-HDD-4T"', sortie)
        with open(fichier_etat, "rb") as f:
            self.assertEqual(f.read(), contenu_etat)
        self.assertEqual(os.stat(fichier_etat).st_mtime, mur - 86400)
        self.assertEqual(os.listdir(a.chemin(hpa.ETAT_DOSSIER)), [hpa.ETAT_FICHIER])


# ----------------------------------------------------------------------- #
# À l'intérieur des invités (--inside), PostgreSQL des conteneurs
# ----------------------------------------------------------------------- #
SORTIE_INTERIEUR = (
    "@@io1\n10 1000 worker\n11 0 postgres\n"
    "@@docker\nweb-exemple|Restarting (1) 5 seconds ago\n"
    "ancien|Exited (1) 2 minutes ago\nsain|Up 3 hours\n"
    "@@failed\n"
    "● nginx.service loaded failed failed Serveur web\n"
    "● sys-kernel-debug.mount loaded failed failed Kernel Debug\n"
    "● systemd-timesyncd.service loaded failed failed Heure\n"
    "@@journal\n    450 dockerd\n     20 cron\n"
    "@@jsize\nArchived and active journals take up 2.5G in the file system.\n"
    "@@df\n/dev/loop0 1000000 950000 49152 95% /\n"
    "/dev/loop1 1000000 100000 900000 10% /srv\n"
    "@@pg\nrunning\npsql\n"
    "@@io2\n10 1048576000 worker\n11 0 postgres\n"
)
CMD_PCT_101 = ("pct", "exec", "101", "--", "sh", "-c", hpa.SCRIPT_INTERIEUR)


def cmd_pg(sql, base="postgres"):
    return ("pct", "exec", "101", "--", "sh", "-c", hpa.commande_pg(sql, base))


class TestInterieur(unittest.TestCase):
    def test_constats(self):
        parts = hpa.sections_interieur(SORTIE_INTERIEUR)
        constats = {
            c["id"]: c for c in hpa.analyser_interieur("101", "lxc", "ct-web", parts)
        }
        self.assertEqual(
            sorted(constats),
            sorted(
                x + ":101"
                for x in (
                    "inside_docker_restarting",
                    "inside_docker_exited",
                    "inside_failed_services",
                    "inside_clock_services",
                    "inside_journal_flood",
                    "inside_journal_size",
                    "inside_disk_full",
                    "inside_writers",
                )
            ),
        )
        self.assertEqual(constats["inside_docker_restarting:101"]["level"], "problem")
        self.assertEqual(
            constats["inside_docker_restarting:101"]["commands"],
            ["pct exec 101 -- docker logs --tail 30 web-exemple"],
        )
        echecs = constats["inside_failed_services:101"]["text"]
        self.assertIn("nginx.service", echecs)
        self.assertNotIn("sys-kernel-debug", echecs)
        self.assertIn("1 failure(s) normal in a container left out", echecs)
        self.assertIn(
            "systemd-timesyncd.service",
            constats["inside_clock_services:101"]["text"],
        )
        self.assertIn(
            "dockerd wrote 450 lines",
            constats["inside_journal_flood:101"]["text"],
        )
        self.assertIn("2.5 GiB", constats["inside_journal_size:101"]["text"])
        self.assertIn(
            "/ is 95 % full (48 MiB free)",
            constats["inside_disk_full:101"]["text"],
        )
        self.assertIn("worker 204800 KiB/s", constats["inside_writers:101"]["text"])

    def test_noms_venus_de_l_invite_neutralises(self):
        parts = {"docker": ["web \x1b[31mrouge|Restarting (1) 1 second ago"]}
        c = hpa.analyser_interieur("120", "vm", "vm-demo", parts)[0]
        self.assertNotIn("\x1b", c["text"])
        self.assertIn("web ?[31mrouge", c["text"])
        self.assertEqual(
            c["commands"],
            [
                "qm guest exec 120 --timeout 50 -- docker logs --tail 30"
                " 'web ?[31mrouge'"
            ],
        )

    def systeme_pg(self, avant=True):
        lus, appels, octets, ms = (100, 10, 50, 12.5) if avant else (400, 15, 80, 20.0)
        return {
            CMD_PCT_101: (0, SORTIE_INTERIEUR),
            cmd_pg(hpa.PG_SQL_REGLAGES): (
                0,
                "160004\x1foff\x1fpg_stat_statements\x1f1\n",
            ),
            cmd_pg(hpa.PG_SQL_BASES): (0, "exemple_db\nbase invalide;\n"),
            cmd_pg(hpa.PG_SQL_TABLES, "exemple_db"): (
                0,
                "exemple_db\x1fpublic.exemple_table\x1f%d\x1f1000\n" % lus,
            ),
            cmd_pg(hpa.sql_requetes(160004)): (
                0,
                "exemple_db\x1f42\x1f%d\x1f%d\x1f%s\x1fSELECT * FROM"
                " exemple_table WHERE id = $1\n" % (appels, octets, ms),
            ),
        }

    def test_main_inside(self):
        a = hote_complet(self)
        systeme = FauxSysteme(self.systeme_pg(), binaires=("pct", "qm"), uid=0)

        def apres(k):
            ecrire_compteurs(a, k)
            systeme.sorties.update(self.systeme_pg(avant=False))

        systeme.apres_dormir = apres
        code, sortie, erreur, _s = lancer_main(
            self,
            a,
            ["--duration", "20", "--interval", "10", "--json", "--inside"],
            systeme,
        )
        self.assertEqual(code, 0, erreur)
        donnees = json.loads(sortie)
        interieur = donnees["inside"]
        self.assertEqual(
            interieur["guests"],
            [
                {
                    "vmid": "101",
                    "kind": "lxc",
                    "name": "ct-web",
                    "answered": True,
                    "postgresql": True,
                },
                {
                    "vmid": "120",
                    "kind": "vm",
                    "name": "vm-demo",
                    "answered": False,
                    "postgresql": False,
                },
            ],
        )
        pg = interieur["postgresql"]["101"]
        self.assertEqual(
            pg["tables"],
            [
                {
                    "db": "exemple_db",
                    "table": "public.exemple_table",
                    "read_blocks": 300,
                    "hit_blocks": 0,
                }
            ],
        )
        self.assertEqual(pg["statements"][0]["calls"], 5)
        self.assertEqual(pg["statements"][0]["read_blocks"], 30)
        self.assertEqual(pg["statements"][0]["read_ms"], 7.5)
        ids = {c["id"]: c for c in donnees["suggestions"]}
        self.assertEqual(ids["inside_docker_restarting"]["priority"], "high")
        self.assertEqual(ids["inside_no_agent"]["priority"], "low")
        activer = ids["inside_postgresql_io"]["commands"]
        self.assertTrue(any("track_io_timing = on" in c for c in activer))
        # Le SQL d'activation est affiché, jamais lancé ; aucune base au nom
        # suspect n'est interrogée.
        lances = " ".join(" ".join(x) for x in systeme.appels)
        self.assertNotIn("ALTER", base64_decode_all(systeme.appels))
        self.assertNotIn("invalide", lances)
        # L'agent n'est pas appelé pour une VM qui ne l'active pas.
        self.assertFalse(any(x[:2] == ["qm", "guest"] for x in systeme.appels))

    def test_vm_avec_agent(self):
        a = hote_complet(self)
        a.ecrire(
            "/etc/pve/qemu-server/120.conf",
            "name: vm-demo\nagent: 1\nscsi0: local-zfs:vm-120-disk-0\n",
        )
        argv = (
            "qm",
            "guest",
            "exec",
            "120",
            "--timeout",
            "50",
            "--",
            "sh",
            "-c",
            hpa.SCRIPT_INTERIEUR,
        )
        reponse = json.dumps({"exitcode": 0, "out-data": SORTIE_INTERIEUR})
        systeme = FauxSysteme({argv: (0, reponse)}, binaires=("qm",), uid=0)
        code, sortie, _e, _s = lancer_main(
            self,
            a,
            ["--health", "--inside", "--json"],
            systeme,
            compteurs=False,
        )
        donnees = json.loads(sortie)
        vm = [g for g in donnees["inside"]["guests"] if g["vmid"] == "120"][0]
        self.assertTrue(vm["answered"])
        self.assertFalse(vm["postgresql"])
        ids = {c["id"] for c in donnees["findings"]}
        self.assertIn("inside_docker_restarting:120", ids)
        self.assertEqual(code, 3)

    def test_commande_pg_lecture_seule(self):
        commande = hpa.commande_pg("SELECT 1", "exemple_db")
        # Partir de / : psql ne revient pas dans un dossier fermé au
        # compte postgres (le /root de l'appelant de pct exec).
        self.assertTrue(commande.startswith("cd / && echo "))
        code64 = commande.split()[4]
        self.assertEqual(base64.b64decode(code64).decode(), "SELECT 1")
        self.assertIn("default_transaction_read_only=on", commande)
        self.assertIn("su postgres -s /bin/sh -c", commande)
        self.assertIn("-d exemple_db", commande)

    def test_reglages_apres_un_avertissement(self):
        """Un avertissement de psql mêlé à la sortie précède la ligne de
        résultat ; la liste des bibliothèques à précharger garde un
        littéral par bibliothèque (liste citée de PostgreSQL)."""
        sortie = (
            'could not change directory to "/exemple": Permission denied\n'
            '150004\x1foff\x1fauto_explain, "lib exemple"\x1f0\n'
        )
        systeme = FauxSysteme(
            {cmd_pg(hpa.PG_SQL_REGLAGES): (0, sortie)},
            binaires=("pct",),
            uid=0,
        )
        res = hpa.reglages_pg(systeme, "101")
        self.assertEqual(res["version"], 150004)
        self.assertFalse(res["preloaded"])
        self.assertIn(
            "ALTER SYSTEM SET shared_preload_libraries = 'auto_explain',"
            " 'lib exemple', 'pg_stat_statements'",
            res["enable"],
        )
        vide = "150004\x1fon\x1f\x1f1\n"
        systeme.sorties[cmd_pg(hpa.PG_SQL_REGLAGES)] = (0, vide)
        self.assertEqual(
            hpa.reglages_pg(systeme, "101")["enable"],
            ["ALTER SYSTEM SET shared_preload_libraries = 'pg_stat_statements'"],
        )
        systeme.sorties[cmd_pg(hpa.PG_SQL_REGLAGES)] = (0, "avertissement\n")
        self.assertIsNone(hpa.reglages_pg(systeme, "101"))

    def test_sans_invite_en_marche(self):
        a = Arbre(self)
        notes = []
        res = hpa.examiner_interieurs(a.racine, FauxSysteme(uid=0), {}, notes)
        self.assertEqual(res["guests"], [])
        self.assertIn("no running guest found", notes[0])


def base64_decode_all(appels):
    """Le SQL décodé de chaque commande psql lancée : la requête y voyage en
    base64."""
    textes = []
    for argv in appels:
        for mot in " ".join(argv).split():
            if len(mot) > 8 and re.fullmatch(r"[A-Za-z0-9+/=]+", mot):
                try:
                    textes.append(base64.b64decode(mot).decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    pass
    return " ".join(textes)


# ----------------------------------------------------------------------- #
# Latence des E/S (--io-latency) : task_delayacct remis dans tous les cas
# ----------------------------------------------------------------------- #
def ecrire_thread(arbre, pid, tid, ticks, comm="exemple"):
    champs = ["S"] + ["0"] * 38 + [str(ticks)] + ["0"] * 5
    arbre.ecrire(
        "/proc/%s/task/%s/stat" % (pid, tid),
        "%s (%s) %s\n" % (tid, comm, " ".join(champs)),
    )


BIOLATENCY = (
    "Tracing block device I/O... Hit Ctrl-C to end.\n\n"
    "disk = 'sda'\n"
    "     msecs               : count     distribution\n"
    "         0 -> 1          : 900      |*****|\n"
    "         2 -> 3          : 50       |*|\n"
    "       128 -> 255        : 30       |*|\n"
    "       512 -> 1023       : 20       |*|\n"
    "disk = 'nvme0n1'\n"
    "         0 -> 1          : 1000     |*****|\n"
)
CMD_BIOLATENCY = ("biolatency-bpfcc", "-D", "-m", "20", "1")


ZFSSLOWER = (
    "TIME     COMM           PID    T BYTES   OFF_KB   LAT(ms) FILENAME\n"
    "10:00:01 postgres       4242   W 8192    16       25.50 0000000100\n"
    "10:00:02 postgres       4242   W 8192    24       30.00 0000000100\n"
    "10:00:03 rsync          5151   R 131072  0        80.00 exemple.iso\n"
)
CMD_ZFSSLOWER = ("zfsslower-bpfcc", str(hpa.ES_SEUIL_MS))


class FauxSystemeTraceurs(FauxSysteme):
    """FauxSysteme avec `terminer` (SIGINT puis lecture), noté dans
    `termines`."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.termines = []

    def terminer(self, proc, argv, delai=10):
        self.termines.append(tuple(argv))
        return self.sorties.get(proc[1], (0, ""))


class TestLatence(unittest.TestCase):
    def arbre(self, valeur="0"):
        a = hote_complet(self)
        a.ecrire(hpa.DELAYACCT, valeur + "\n")
        ecrire_thread(a, 321, 321, 100, "pg-exemple")
        ecrire_thread(a, 321, 322, 0, "fil")
        a.ecrire("/proc/321/cgroup", "0::/lxc/101/ns/system.slice\n")
        return a

    def valeur(self, a):
        with open(a.chemin(hpa.DELAYACCT)) as f:
            return f.read().strip()

    def test_ticks_par_processus(self):
        a = self.arbre()
        ecrire_thread(a, 321, 322, 7, "fil")
        self.assertEqual(hpa.ticks_blkio(a.racine), {"321": ("pg-exemple", 107)})
        self.assertEqual(hpa.invite_du_processus(a.racine, "321"), "lxc 101")
        self.assertIsNone(hpa.invite_du_processus(a.racine, "999"))

    def test_active_puis_remet_une_seule_fois(self):
        a = self.arbre()
        notes = []
        latence = hpa.LatenceEs(a.racine, FauxSysteme(uid=0), 20, notes)
        latence.demarrer()
        self.assertEqual(self.valeur(a), "1")
        self.assertEqual(latence.delayacct, "enabled")
        latence.restaurer()
        self.assertEqual(self.valeur(a), "0")
        a.ecrire(hpa.DELAYACCT, "1\n")
        latence.restaurer()
        self.assertEqual(self.valeur(a), "1")

    def test_deja_actif_jamais_touche(self):
        a = self.arbre("1")
        latence = hpa.LatenceEs(a.racine, FauxSysteme(uid=0), 20, [])
        latence.demarrer()
        latence.restaurer()
        self.assertEqual(latence.delayacct, "on")
        self.assertEqual(self.valeur(a), "1")

    def test_sans_root_rien(self):
        a = self.arbre()
        code, sortie, _e, _s = lancer_main(
            self,
            a,
            ["--duration", "20", "--interval", "10", "--json", "--io-latency"],
        )
        donnees = json.loads(sortie)
        self.assertEqual(donnees["io_latency"]["delayacct"], "not_root")
        self.assertEqual(self.valeur(a), "0")
        self.assertTrue(any("--io-latency needs root" in n for n in donnees["notes"]))

    def test_main_mesure_et_remet(self):
        a = self.arbre()
        systeme = FauxSysteme(
            {CMD_BIOLATENCY: (0, BIOLATENCY)},
            binaires=("biolatency-bpfcc",),
            uid=0,
        )

        def apres(k):
            ecrire_compteurs(a, k)
            ecrire_thread(a, 321, 321, 100 + 500 * k, "pg-exemple")
            # Pendant la mesure, le paramètre vaut 1.
            self.assertEqual(self.valeur(a), "1")

        systeme.apres_dormir = apres
        code, sortie, erreur, _s = lancer_main(
            self,
            a,
            ["--duration", "20", "--interval", "10", "--json", "--io-latency"],
            systeme,
        )
        self.assertEqual(code, 0, erreur)
        self.assertEqual(self.valeur(a), "0")
        latence = json.loads(sortie)["io_latency"]
        self.assertEqual(latence["delayacct"], "enabled")
        self.assertEqual(
            latence["processes"],
            [
                {
                    "pid": "321",
                    "comm": "pg-exemple",
                    "guest": "lxc 101",
                    "wait_s": 10.0,
                }
            ],
        )
        self.assertEqual(latence["guests"], [{"guest": "lxc 101", "wait_s": 10.0}])
        sda = latence["biolatency"]["disks"]["sda"]
        self.assertEqual(
            (sda["ops"], sda["level"], sda["worst"]),
            (1000, "watch", "512-1023"),
        )
        self.assertEqual(sda["pct_128ms"], 5.0)
        self.assertEqual(latence["biolatency"]["disks"]["nvme0n1"]["level"], "ok")
        ids = {c["id"]: c for c in json.loads(sortie)["suggestions"]}
        self.assertEqual(ids["io_latency_disk"]["priority"], "medium")
        self.assertIn(CMD_BIOLATENCY, systeme.recoltes)

    def test_remis_sur_une_exception(self):
        a = self.arbre()
        with mock.patch.object(hpa, "_mesurer", side_effect=RuntimeError("panne")):
            with self.assertRaises(RuntimeError):
                lancer_main(
                    self,
                    a,
                    ["--duration", "20", "--io-latency"],
                    FauxSysteme(uid=0),
                )
        self.assertEqual(self.valeur(a), "0")

    def test_remis_sur_sigterm(self):
        a = self.arbre()
        avant = signal.getsignal(signal.SIGTERM)

        def signal_pendant_la_mesure(*_a, **_k):
            self.assertEqual(self.valeur(a), "1")
            try:
                signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
            except KeyboardInterrupt:
                # Remis par le gestionnaire lui-même, avant tout finally.
                self.assertEqual(self.valeur(a), "0")
                raise

        with mock.patch.object(hpa, "_mesurer", side_effect=signal_pendant_la_mesure):
            code, _o, _e, _s = lancer_main(
                self,
                a,
                ["--duration", "20", "--io-latency"],
                FauxSysteme(uid=0),
            )
        self.assertEqual(code, 130)
        self.assertEqual(self.valeur(a), "0")
        self.assertEqual(signal.getsignal(signal.SIGTERM), avant)

    def test_remise_armee_avant_l_ecriture(self):
        """Un signal juste après l'écriture de 1 trouve la remise armée ;
        une écriture refusée ne laisse rien à remettre."""
        a = self.arbre()
        latence = hpa.LatenceEs(a.racine, FauxSysteme(uid=0), 20, [])
        vu = []
        vraie = hpa.ecrire_parametre

        def ecrire(racine, absolu, valeur):
            if valeur == "1":
                vu.append(latence.a_remettre)
            return vraie(racine, absolu, valeur)

        with mock.patch.object(hpa, "ecrire_parametre", side_effect=ecrire):
            latence.demarrer()
        self.assertEqual(vu, ["0"])
        latence.restaurer()
        self.assertEqual(self.valeur(a), "0")
        refus = hpa.LatenceEs(a.racine, FauxSysteme(uid=0), 20, [])
        with mock.patch.object(hpa, "ecrire_parametre", return_value=False):
            refus.demarrer()
        self.assertIsNone(refus.a_remettre)
        self.assertEqual(refus.delayacct, "unavailable")

    def test_parametre_absent_ou_lien_jamais_ecrit(self):
        a = self.arbre()
        os.unlink(a.chemin(hpa.DELAYACCT))
        latence = hpa.LatenceEs(a.racine, FauxSysteme(uid=0), 20, [])
        latence.demarrer()
        self.assertEqual(latence.delayacct, "unavailable")
        self.assertFalse(os.path.exists(a.chemin(hpa.DELAYACCT)))
        self.assertFalse(hpa.ecrire_parametre(a.racine, hpa.DELAYACCT, "1"))
        self.assertFalse(os.path.exists(a.chemin(hpa.DELAYACCT)))
        a.ecrire("/ailleurs/cible", "0\n")
        a.lien(hpa.DELAYACCT, a.chemin("/ailleurs/cible"))
        self.assertFalse(hpa.ecrire_parametre(a.racine, hpa.DELAYACCT, "1"))
        with open(a.chemin("/ailleurs/cible")) as f:
            self.assertEqual(f.read(), "0\n")

    def systeme_traceurs(self, a, **kw):
        """Un hôte ZFS avec biolatency et zfsslower ; `terminer` (SIGINT)
        est noté dans `termines`."""
        a.dossier("/sys/module/zfs")
        systeme = FauxSystemeTraceurs(
            {
                CMD_BIOLATENCY: (0, BIOLATENCY),
                CMD_ZFSSLOWER: (0, ZFSSLOWER),
            },
            binaires=("biolatency-bpfcc", "zfsslower-bpfcc"),
            uid=0,
            **kw,
        )
        return systeme

    def test_zfsslower_arrete_par_sigint_et_lu_en_continu(self):
        a = self.arbre()
        systeme = self.systeme_traceurs(a)
        systeme.apres_dormir = lambda k: ecrire_compteurs(a, k)
        code, sortie, erreur, _s = lancer_main(
            self,
            a,
            ["--duration", "20", "--interval", "10", "--json", "--io-latency"],
            systeme,
        )
        self.assertEqual(code, 0, erreur)
        self.assertEqual(systeme.termines, [CMD_ZFSSLOWER])
        self.assertEqual(systeme.recoltes, [CMD_BIOLATENCY])
        self.assertEqual(systeme.continus, [CMD_ZFSSLOWER])
        self.assertEqual(systeme.arretes, [])
        lent = json.loads(sortie)["io_latency"]["zfsslower"]
        self.assertEqual(lent["count"], 3)
        self.assertEqual(lent["files"][0]["file"], "exemple.iso")
        self.assertEqual(lent["dropped_lines"], 0)

    def test_biolatency_interrompu_arrete_par_sigint(self):
        a = self.arbre()
        systeme = self.systeme_traceurs(a, interrompre_dormir=1)
        code, sortie, erreur, _s = lancer_main(
            self,
            a,
            ["--duration", "20", "--interval", "10", "--json", "--io-latency"],
            systeme,
        )
        self.assertEqual(code, 0, erreur)
        self.assertEqual(sorted(systeme.termines), [CMD_BIOLATENCY, CMD_ZFSSLOWER])
        self.assertEqual(systeme.recoltes, [])
        self.assertEqual(self.valeur(a), "0")

    def test_traceurs_tues_sur_un_tube_rompu(self):
        a = self.arbre()
        systeme = self.systeme_traceurs(a)
        with mock.patch.object(hpa, "_mesurer", side_effect=BrokenPipeError()):
            code, _o, _e, _s = lancer_main(
                self, a, ["--duration", "20", "--io-latency"], systeme
            )
        self.assertEqual(code, 0)
        self.assertEqual(sorted(systeme.arretes), [CMD_BIOLATENCY, CMD_ZFSSLOWER])
        self.assertEqual(systeme.termines + systeme.recoltes, [])
        self.assertEqual(self.valeur(a), "0")

    def test_traceurs_tues_sur_un_signal_apres_la_mesure(self):
        a = self.arbre()
        systeme = self.systeme_traceurs(a)
        systeme.apres_dormir = lambda k: ecrire_compteurs(a, k)
        with mock.patch.object(hpa.LatenceEs, "relever", side_effect=KeyboardInterrupt):
            code, _o, _e, _s = lancer_main(
                self,
                a,
                ["--duration", "20", "--interval", "10", "--io-latency"],
                systeme,
            )
        self.assertEqual(code, 130)
        self.assertEqual(sorted(systeme.arretes), [CMD_BIOLATENCY, CMD_ZFSSLOWER])
        self.assertEqual(self.valeur(a), "0")

    def test_gestionnaire(self):
        appels = []
        avant = signal.getsignal(signal.SIGTERM)
        desarmer = hpa.armer_restauration(lambda: appels.append(1))
        try:
            with self.assertRaises(KeyboardInterrupt):
                signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        finally:
            desarmer()
        self.assertEqual(appels, [1])
        self.assertEqual(signal.getsignal(signal.SIGTERM), avant)

    def test_outils_absents_ou_bcc_qui_ne_compile_pas(self):
        a = self.arbre()
        notes = []
        latence = hpa.LatenceEs(a.racine, FauxSysteme(uid=0), 20, notes)
        latence.demarrer()
        latence.relever()
        latence.restaurer()
        res = latence.recolter(False)
        self.assertEqual(res["biolatency"], {"tool": None, "error": "not found"})
        self.assertTrue(any("eBPF tools not found (biolatency" in n for n in notes))
        systeme = FauxSysteme(
            {
                CMD_BIOLATENCY: (
                    1,
                    "In file included from include/linux/fs.h:1\n"
                    "static assertion failed\n",
                )
            },
            binaires=("biolatency-bpfcc",),
            uid=0,
        )
        latence = hpa.LatenceEs(a.racine, systeme, 20, [])
        latence.demarrer()
        latence.restaurer()
        res = latence.recolter(False)
        self.assertIn("libbpf-tools", res["biolatency"]["error"])

    def test_zfsslower(self):
        texte = (
            "TIME     COMM           PID    T BYTES   OFF_KB   LAT(ms) FILENAME\n"
            "10:00:01 postgres       4242   W 8192    16       25.50 0000000100\n"
            "10:00:02 postgres       4242   W 8192    24       30.00 0000000100\n"
            "10:00:03 rsync          5151   R 131072  0        80.00 exemple.iso\n"
        )
        nombre, fichiers = hpa.analyser_zfsslower(texte)
        self.assertEqual(nombre, 3)
        self.assertEqual(fichiers[0]["file"], "exemple.iso")
        self.assertEqual(fichiers[1]["count"], 2)
        self.assertEqual(fichiers[1]["max_ms"], 30.0)
        self.assertEqual(fichiers[1]["op"], "write")


# ----------------------------------------------------------------------- #
# Fichiers posés sur un dataset parent (--parent-files)
# ----------------------------------------------------------------------- #
def zfs_parents():
    def props(point, propre, enfants):
        return {
            "type": ("filesystem", "-"),
            "mountpoint": (point, "local"),
            "usedbydataset": (str(propre), "-"),
            "usedbychildren": (str(enfants), "-"),
        }

    return {
        "pools": {},
        "datasets": {
            "tank/exemple": props("/srv/exemple", 3 * GIB, 1000),
            "tank/exemple/enfant": props("/srv/exemple/enfant", 5 * GIB, 0),
            "tank/subvol-101-disk-0": props("/tank/subvol-101-disk-0", 9 * GIB, 1),
            "tank/petit": props("/srv/petit", 1000, 1000),
        },
    }


class TestFichiersParents(unittest.TestCase):
    def arbre(self):
        a = Arbre(self)
        a.ecrire("/srv/exemple/iso/a.img", "x" * 65536)
        a.ecrire("/srv/exemple/iso/sous/b.img", "x" * 8192)
        a.ecrire("/srv/exemple/copie.tar", "x" * 32768)
        a.ecrire("/srv/exemple/enfant/dans-l-enfant.img", "x" * 65536)
        # Le lien vise un gros fichier inventé, hors du dataset mais dans
        # l'arborescence de test : le suivre se verrait sans rien lire de
        # l'hôte.
        a.ecrire("/ailleurs/gros.img", "x" * 131072)
        a.lien("/srv/exemple/lien", a.chemin("/ailleurs"))
        return a

    def test_parcours(self):
        a = self.arbre()
        res = hpa.fichiers_parents(a.racine, zfs_parents(), lambda: 0.0)
        self.assertEqual(len(res), 1)
        ligne = res[0]
        self.assertEqual(ligne["dataset"], "tank/exemple")
        self.assertEqual(ligne["bytes"], 3 * GIB)
        self.assertFalse(ligne["partial"])
        self.assertEqual({n for n, _o in ligne["top"]}, {"iso", "copie.tar"})
        c = hpa.Conseils()
        hpa.conseils_fichiers_parents(res, c)
        self.assertIn("Dataset tank/exemple holds 3.0 GiB directly", c.liste[0]["text"])
        self.assertEqual(
            c.liste[0]["commands"],
            ["du -xsh /srv/exemple/* 2>/dev/null | sort -h | tail -15"],
        )

    def test_borne(self):
        a = self.arbre()
        with mock.patch.object(hpa, "FICHIERS_PARENT_ENTREES_MAX", 2):
            res = hpa.fichiers_parents(a.racine, zfs_parents(), lambda: 0.0)
        self.assertTrue(res[0]["partial"])
        horloge = iter([0.0] + [100.0] * 50)
        res = hpa.fichiers_parents(a.racine, zfs_parents(), lambda: next(horloge))
        self.assertTrue(res[0]["partial"])

    def test_texte(self):
        a = self.arbre()
        texte = "\n".join(
            hpa._texte_fichiers_parents(
                hpa.fichiers_parents(a.racine, zfs_parents(), lambda: 0.0)
            )
        )
        self.assertIn("tank/exemple (/srv/exemple): 3.0 GiB outside any guest", texte)


# ----------------------------------------------------------------------- #
# Collecte des lectures attachées aux conseils (--collect)
# ----------------------------------------------------------------------- #
class FauxSystemeLent(FauxSysteme):
    def horloge(self):
        self.t += 200.0
        return self.t


class TestCollecte(unittest.TestCase):
    def test_lectures_hors_du_json(self):
        c = hpa.Conseils()
        c.ajouter(
            "high",
            "x",
            "texte",
            ["zpool status -v tank"],
            [["zpool", "status", "-v", "tank"]],
        )
        self.assertEqual(set(c.liste[0]), {"priority", "id", "text", "commands"})
        self.assertEqual(
            c.lectures,
            [{"id": "x", "argv": ["zpool", "status", "-v", "tank"]}],
        )

    def test_doublons_lignes_et_conseils_retenus(self):
        argv = ["zpool", "status", "-v", "tank"]
        systeme = FauxSysteme(
            {tuple(argv): (0, "\n".join("l%d" % i for i in range(50)))},
            binaires=("zpool", "smartctl"),
        )
        res = hpa.collecter(
            systeme,
            [
                {"id": "a", "argv": argv},
                {"id": "b", "argv": list(argv)},
                {"id": "c", "argv": ["smartctl", "-a", "/dev/sda"]},
            ],
            {"a", "b"},
        )
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["for"], ["a", "b"])
        self.assertEqual(res[0]["command"], "zpool status -v tank")
        self.assertEqual(len(res[0]["output"]), hpa.COLLECTE_LIGNES)
        self.assertEqual(res[0]["output"][-1], "l49")
        self.assertEqual(systeme.appels, [argv])

    def test_budget_total(self):
        systeme = FauxSystemeLent(binaires=("zpool",))
        res = hpa.collecter(
            systeme,
            [
                {"id": "a", "argv": ["zpool", "status", "-v", "a"]},
                {"id": "b", "argv": ["zpool", "status", "-v", "b"]},
            ],
        )
        self.assertEqual(res[0]["code"], 0)
        self.assertIsNone(res[1]["code"])
        self.assertIn("skipped", res[1]["output"][0])

    def test_main_collect(self):
        a = hote_complet(self)
        sorties = {
            CMD_LIST: (0, "tank\t4000\t100\t3900\t5\t10\tONLINE\n"),
            CMD_STATUS: (0, STATUS_ERREURS),
            ("zpool", "status", "-v", "tank"): (0, "pool: tank\nerrors: 2\n"),
        }
        systeme = FauxSysteme(sorties, binaires=("zpool",))
        code, sortie, _e, _s = lancer_main(
            self,
            a,
            ["--duration", "20", "--interval", "10", "--json", "--collect"],
            systeme,
        )
        self.assertEqual(code, 0)
        collecte = json.loads(sortie)["collected"]
        self.assertEqual(collecte[0]["command"], "zpool status -v tank")
        self.assertIn("pool_device_errors", collecte[0]["for"])
        self.assertEqual(collecte[0]["output"], ["pool: tank", "errors: 2"])
        ecrire_compteurs(a, 0)
        code, sortie, _e, _s = lancer_main(
            self,
            a,
            ["--duration", "20", "--interval", "10", "--collect"],
            FauxSysteme(sorties, binaires=("zpool",)),
        )
        self.assertIn("COLLECTED (read-only commands run for the suggestions)", sortie)
        self.assertIn("  $ zpool status -v tank   # pool_device_errors", sortie)


# ----------------------------------------------------------------------- #
# --apply : réglages réversibles, une confirmation, script d'annulation
# ----------------------------------------------------------------------- #
class FauxZfs(FauxSysteme):
    """Un faux système dont `zfs get -H -p -o value,source`, `zfs get -H -r
    -o name,source` et `zfs set` lisent et changent `proprietes`
    ({(dataset, propriété): (valeur, source)}) ; `refus` liste les
    (dataset, propriété) dont le set échoue, `sans_liste` les datasets
    dont `zfs get -r` échoue, `pendant_set(numéro)` est appelé avant
    chaque set."""

    def __init__(self, proprietes, refus=(), sans_liste=(), pendant_set=None, **kw):
        kw.setdefault("binaires", ("zfs",))
        kw.setdefault("uid", 0)
        super().__init__(**kw)
        self.proprietes = dict(proprietes)
        self.refus = set(refus)
        self.sans_liste = set(sans_liste)
        self.pendant_set = pendant_set
        self.sets = 0

    def lancer(self, argv, delai=20):
        if argv[:6] == ["zfs", "get", "-H", "-p", "-o", "value,source"]:
            self.appels.append(list(argv))
            valeur = self.proprietes.get((argv[7], argv[6]))
            if valeur is None:
                return 1, "cannot open '%s': dataset does not exist\n" % argv[7]
            return 0, "%s\t%s\n" % valeur
        if argv[:4] == ["zfs", "get", "-H", "-r"]:
            self.appels.append(list(argv))
            propriete, cible = argv[-2], argv[-1]
            lignes = [
                "%s\t%s\n" % (nom, source)
                for (nom, prop), (_v, source) in sorted(self.proprietes.items())
                if prop == propriete and (nom == cible or nom.startswith(cible + "/"))
            ]
            if cible in self.sans_liste or not lignes:
                return 1, "cannot open '%s': dataset does not exist\n" % cible
            return 0, "".join(lignes)
        if argv[:2] == ["zfs", "set"]:
            self.appels.append(list(argv))
            self.sets += 1
            if self.pendant_set:
                self.pendant_set(self.sets)
            propriete, valeur = argv[2].split("=", 1)
            if (argv[3], propriete) in self.refus:
                return (
                    1,
                    "cannot set property for '%s': permission denied\n" % (argv[3]),
                )
            self.proprietes[(argv[3], propriete)] = (valeur, "local")
            return 0, ""
        return super().lancer(argv, delai)


def hote_a_regler(test):
    """hote_complet, plus un NVMe sous l'ordonnanceur bfq : le passage
    conseille vm.swappiness=10 (swap utilisé, swappiness 60) et
    l'ordonnanceur none, deux réglages réversibles."""
    a = hote_complet(test)
    a.ecrire("/sys/block/nvme0n1/queue/scheduler", "[bfq] mq-deadline none\n")
    return a


def photo(arbre):
    """{chemin relatif: (mode, contenu)} de tout l'arbre : la moindre
    écriture, création ou changement de droits s'y voit, d'un fichier
    comme d'un dossier (clé finie par « / », contenu None) ; un lien
    garde sa cible, sans être suivi."""
    res = {}
    for dossier, sous, fichiers in os.walk(arbre.racine):
        relatif = os.path.relpath(dossier, arbre.racine)
        res[relatif + "/"] = (os.lstat(dossier).st_mode, None)
        for nom in sous + fichiers:
            p = os.path.join(dossier, nom)
            mode = os.lstat(p).st_mode
            if os.path.islink(p):
                res[os.path.relpath(p, arbre.racine)] = (mode, os.readlink(p))
            elif nom in fichiers:
                with open(p, "rb") as f:
                    res[os.path.relpath(p, arbre.racine)] = (mode, f.read())
    return res


def contenu(chemin_fichier):
    with open(chemin_fichier, encoding="utf-8") as f:
        return f.read()


class TestApplication(unittest.TestCase):
    def lancer(self, arbre, args, reponses=(), systeme=None):
        """main() sans compteurs qui bougent (l'arbre ne change que par
        l'audit) ; rend (code, sortie, erreur, systeme, questions)."""
        systeme = systeme or FauxSysteme(uid=0)
        questions = []
        restantes = list(reponses)

        def demander(question):
            questions.append(question)
            return restantes.pop(0)

        sortie, erreur = io.StringIO(), io.StringIO()
        with mock.patch.object(hpa.os, "nice"):
            code = hpa.main(
                [
                    "--root",
                    arbre.racine,
                    "--duration",
                    "20",
                    "--interval",
                    "10",
                ]
                + args,
                systeme=systeme,
                sortie=sortie,
                erreur=erreur,
                demander=demander,
            )
        return code, sortie.getvalue(), erreur.getvalue(), systeme, questions

    def scripts(self, arbre):
        dossier = arbre.chemin(hpa.ETAT_DOSSIER)
        try:
            return sorted(n for n in os.listdir(dossier) if n.startswith("undo-"))
        except FileNotFoundError:
            return []

    def test_sans_apply_rien_n_est_ecrit(self):
        a = hote_a_regler(self)
        avant = photo(a)
        code, sortie, _e, systeme, questions = self.lancer(a, ["--no-state"])
        self.assertEqual(code, 0)
        self.assertEqual(photo(a), avant)
        self.assertEqual(questions, [])
        self.assertNotIn("REVERSIBLE TUNINGS", sortie)
        self.assertIn("$ sysctl -w vm.swappiness=10", sortie)
        self.assertFalse(any(x[:2] == ["zfs", "set"] for x in systeme.appels))

    def test_apply_sans_confirmation_rien_n_est_ecrit(self):
        """Une réponse négative, vide ou l'absence de terminal : la liste
        est affichée, rien n'est écrit, pas même le script."""
        for reponse, attendu in (("n", 0), ("", 0), ("non\n", 0), (None, 2)):
            with self.subTest(reponse=reponse):
                a = hote_a_regler(self)
                avant = photo(a)
                code, sortie, _e, _s, questions = self.lancer(
                    a, ["--no-state", "--apply"], [reponse]
                )
                self.assertEqual(code, attendu)
                self.assertEqual(photo(a), avant)
                self.assertEqual(questions, ["Apply these 2 change(s)? [y/N] "])
                self.assertIn(
                    "  1. [swappiness] sysctl vm.swappiness: 60 -> 10", sortie
                )
                self.assertIn(
                    "  2. [scheduler] I/O scheduler of nvme0n1: bfq -> none",
                    sortie,
                )
                if reponse is None:
                    self.assertIn("No terminal to confirm", sortie)
                else:
                    self.assertIn("Nothing was changed.", sortie)

    def test_confirme_script_puis_changements_puis_annulation(self):
        a = hote_a_regler(self)
        code, sortie, _e, _s, questions = self.lancer(
            a, ["--no-state", "--apply"], ["y\n"]
        )
        self.assertEqual(code, 0, sortie)
        self.assertEqual(len(questions), 1)
        self.assertEqual(contenu(a.chemin("/proc/sys/vm/swappiness")), "10\n")
        self.assertEqual(
            contenu(a.chemin("/sys/block/nvme0n1/queue/scheduler")),
            "none\n",
        )
        (nom,) = self.scripts(a)
        script = os.path.join(a.chemin(hpa.ETAT_DOSSIER), nom)
        self.assertEqual(os.stat(script).st_mode & 0o777, 0o700)
        self.assertRegex(nom, r"^undo-\d{8}-\d{6}\.sh$")
        self.assertIn(
            "Undo script, written before the first change: %s" % script, sortie
        )
        self.assertIn(
            "2 change(s) applied. Restore the previous values with: %s" % script,
            sortie,
        )
        texte = contenu(script)
        self.assertTrue(texte.startswith("#!/bin/sh\n"))
        # Dernier changement d'abord.
        self.assertLess(texte.index("bfq"), texte.index("swappiness"))
        # Le script remet les valeurs lues avant.
        subprocess.run(["sh", script], check=True)
        self.assertEqual(contenu(a.chemin("/proc/sys/vm/swappiness")), "60\n")
        self.assertEqual(
            contenu(a.chemin("/sys/block/nvme0n1/queue/scheduler")),
            "bfq\n",
        )

    def test_yes_saute_la_question(self):
        a = hote_a_regler(self)
        code, sortie, _e, _s, questions = self.lancer(
            a, ["--no-state", "--apply", "--yes"]
        )
        self.assertEqual(code, 0)
        self.assertEqual(questions, [])
        self.assertIn("Confirmed by --yes.", sortie)
        self.assertEqual(len(self.scripts(a)), 1)

    def test_json_garde_stdout_pour_le_document(self):
        a = hote_a_regler(self)
        code, sortie, erreur, _s, _q = self.lancer(
            a, ["--no-state", "--json", "--apply", "--yes"]
        )
        self.assertEqual(code, 0)
        json.loads(sortie)
        self.assertNotIn("_tunings", sortie)
        self.assertIn("REVERSIBLE TUNINGS (--apply)", erreur)

    def test_refus_avant_la_mesure(self):
        a = hote_a_regler(self)
        for args, systeme, message in (
            (["--apply"], FauxSysteme(uid=1000), "run it as root"),
            (["--yes"], FauxSysteme(uid=0), "--yes goes with --apply"),
            (
                ["--apply", "--health"],
                FauxSysteme(uid=0),
                "--apply goes with a measurement, not --health",
            ),
        ):
            with self.subTest(args=args):
                avant = photo(a)
                code, _o, erreur, systeme, _q = self.lancer(a, args, (), systeme)
                self.assertEqual(code, 2)
                self.assertIn(message, erreur)
                self.assertEqual(systeme.dormis, [])
                self.assertEqual(photo(a), avant)

    def test_apply_refuse_sous_root_sur_le_systeme_reel(self):
        """--root ne redirige que les fichiers : avec le vrai système, zfs
        atteindrait l'hôte réel, jugé sur les invités d'un faux arbre.
        Refusé avant de créer le système ou de lire quoi que ce soit."""
        a = hote_a_regler(self)
        avant = photo(a)
        erreur = io.StringIO()
        with mock.patch.object(
            hpa, "Systeme", side_effect=AssertionError("vrai système")
        ):
            code = hpa.main(
                ["--root", a.racine, "--apply", "--yes"],
                sortie=io.StringIO(),
                erreur=erreur,
            )
        self.assertEqual(code, 2)
        self.assertIn(
            "--apply changes the real host, not a --root tree",
            erreur.getvalue(),
        )
        self.assertEqual(photo(a), avant)

    def test_mesure_interrompue_rien_n_est_applique(self):
        a = hote_a_regler(self)
        avant = photo(a)
        code, sortie, _e, _s, questions = self.lancer(
            a,
            ["--no-state", "--apply", "--yes"],
            systeme=FauxSysteme(uid=0, interrompre_dormir=1),
        )
        self.assertEqual(code, 0)
        self.assertEqual(questions, [])
        self.assertIn("Measurement interrupted (Ctrl-C): nothing is applied.", sortie)
        self.assertEqual(photo(a), avant)

    def test_rien_a_appliquer(self):
        a = hote_complet(self)
        a.ecrire("/proc/sys/vm/swappiness", "10\n")
        code, sortie, _e, _s, questions = self.lancer(a, ["--no-state", "--apply"])
        self.assertEqual(code, 0)
        self.assertEqual(questions, [])
        self.assertIn("Nothing to apply", sortie)
        self.assertEqual(self.scripts(a), [])

    def test_valeur_changee_pendant_la_question(self):
        a = hote_a_regler(self)

        def reponse_tardive(question):
            a.ecrire("/proc/sys/vm/swappiness", "30\n")
            return "y"

        sortie = io.StringIO()
        with mock.patch.object(hpa.os, "nice"):
            code = hpa.main(
                [
                    "--root",
                    a.racine,
                    "--duration",
                    "20",
                    "--interval",
                    "10",
                    "--no-state",
                    "--apply",
                ],
                systeme=FauxSysteme(uid=0),
                sortie=sortie,
                erreur=io.StringIO(),
                demander=reponse_tardive,
            )
        self.assertEqual(code, 2)
        self.assertIn("changed while waiting", sortie.getvalue())
        self.assertEqual(self.scripts(a), [])
        self.assertEqual(contenu(a.chemin("/proc/sys/vm/swappiness")), "30\n")

    def test_script_impossible_rien_n_est_change(self):
        a = hote_a_regler(self)
        cible = a.chemin("/ailleurs")
        os.makedirs(cible)
        a.lien(hpa.ETAT_DOSSIER, cible)
        code, sortie, _e, _s, _q = self.lancer(a, ["--no-state", "--apply", "--yes"])
        self.assertEqual(code, 2)
        self.assertIn("Cannot write the undo script", sortie)
        self.assertEqual(os.listdir(cible), [])
        self.assertEqual(contenu(a.chemin("/proc/sys/vm/swappiness")), "60\n")

    # -- Plan et changements, réglage par réglage ------------------------
    def test_plan_des_quatre_genres(self):
        a = Arbre(self)
        a.ecrire("/proc/sys/vm/swappiness", "60\n")
        a.ecrire("/sys/module/zfs/parameters/zfs_arc_max", "0\n")
        a.ecrire(
            "/proc/spl/kstat/zfs/arcstats",
            "13 1 0x01 2 96 1 1\nname type data\nc_max 4 %d\n" % (16 * GIB),
        )
        a.ecrire("/sys/block/sda/queue/scheduler", "mq-deadline [bfq] none\n")
        systeme = FauxZfs(
            {
                ("tank/data", "compression"): ("off", "local"),
                ("tank/data/a", "atime"): ("on", "default"),
                ("tank/data/b", "sync"): (
                    "disabled",
                    "inherited from tank/data",
                ),
                ("tank/recu", "recordsize"): ("131072", "received"),
            }
        )
        reglages = [
            dict(hpa.reglage_sysctl("vm.swappiness", 10), id="swappiness"),
            dict(
                hpa.reglage_module("zfs", "zfs_arc_max", 4 * GIB),
                id="arc_max_lower",
            ),
            dict(hpa.reglage_ordonnanceur("sda", "none"), id="scheduler"),
            dict(
                hpa.reglage_zfs("tank/data", "compression", "lz4"),
                id="zfs_compression",
            ),
            dict(hpa.reglage_zfs("tank/data/a", "atime", "off"), id="zfs_atime"),
            dict(
                hpa.reglage_zfs("tank/data/b", "sync", "standard"),
                id="sync_disabled",
            ),
            dict(
                hpa.reglage_zfs("tank/recu", "recordsize", 16384),
                id="zfs_recordsize_postgresql",
            ),
            # Doublon d'un conseil précédent : une seule ligne.
            dict(hpa.reglage_sysctl("vm.swappiness", 10), id="swappiness"),
        ]
        plan = hpa.plan_reglages(a.racine, systeme, reglages, set())
        self.assertEqual([c["status"] for c in plan], ["apply"] * 7)
        self.assertEqual(
            [c["undo"] for c in plan],
            [
                "printf '%%s\\n' 60 > %s" % a.chemin("/proc/sys/vm/swappiness"),
                # 0 laisserait la limite posée : le script remet c_max.
                "printf '%%s\\n' %d > %s"
                % (
                    16 * GIB,
                    a.chemin("/sys/module/zfs/parameters/zfs_arc_max"),
                ),
                "printf '%%s\\n' bfq > %s" % a.chemin("/sys/block/sda/queue/scheduler"),
                "zfs set compression=off tank/data",
                "zfs inherit atime tank/data/a",
                "zfs inherit sync tank/data/b",
                "zfs inherit -S recordsize tank/recu",
            ],
        )
        self.assertFalse(any(x[:2] == ["zfs", "set"] for x in systeme.appels))
        for c in plan:
            with self.subTest(reglage=c["label"]):
                self.assertEqual(hpa.appliquer_reglage(a.racine, systeme, c), "")
        self.assertEqual(
            contenu(a.chemin("/sys/module/zfs/parameters/zfs_arc_max")),
            "%d\n" % (4 * GIB),
        )
        self.assertEqual(
            systeme.proprietes[("tank/recu", "recordsize")], ("16384", "local")
        )

    def test_ecartes_et_leur_raison(self):
        a = Arbre(self)
        a.ecrire("/sys/block/sda/queue/scheduler", "[none] mq-deadline\n")
        a.lien("/sys/block/sdb/queue/scheduler", "/nulle-part")
        systeme = FauxZfs(
            {
                ("tank/subvol-101-disk-0", "atime"): ("on", "local"),
                ("tank/vm-120-disk-0", "compression"): ("off", "local"),
                ("tank/tmp", "atime"): ("on", "temporary"),
            }
        )
        reglages = [
            dict(hpa.reglage_ordonnanceur("sda", "none"), id="scheduler"),
            dict(hpa.reglage_ordonnanceur("sdb", "none"), id="scheduler"),
            dict(hpa.reglage_ordonnanceur("../sda", "none"), id="scheduler"),
            dict(
                hpa.reglage_zfs("tank/subvol-101-disk-0", "atime", "off"),
                id="zfs_atime",
            ),
            dict(
                hpa.reglage_zfs("tank/vm-120-disk-0", "compression", "lz4"),
                id="zfs_compression",
            ),
            dict(hpa.reglage_zfs("tank/tmp", "atime", "off"), id="zfs_atime"),
            dict(hpa.reglage_zfs("tank/data", "volsize", "1G"), id="x"),
            dict(hpa.reglage_zfs("tank/data@instantane", "atime", "off"), id="x"),
            {
                "kind": "zpool",
                "target": "tank",
                "property": "",
                "value": "x",
                "id": "x",
            },
        ]
        plan = hpa.plan_reglages(a.racine, systeme, reglages, {"101"})
        raisons = [c["reason"] for c in plan]
        self.assertEqual(
            [c["status"] for c in plan],
            ["skip"] * 4 + ["apply"] + ["skip"] * 4,
        )
        self.assertEqual(raisons[0], "already none")
        self.assertIn("previous value unknown", raisons[1])
        self.assertEqual(raisons[2], "name refused")
        self.assertEqual(
            raisons[3],
            "disk of running guest 101: never changed while it runs",
        )
        # La VM 120 est arrêtée : son disque reste réglable.
        self.assertEqual(plan[4]["undo"], "zfs set compression=off tank/vm-120-disk-0")
        self.assertEqual(raisons[5], "source temporary cannot be put back")
        self.assertIn("not among the reversible ones", raisons[6])
        self.assertEqual(raisons[7], "name refused")
        self.assertEqual(raisons[8], "not a reversible tuning")
        self.assertFalse(any(x[:2] == ["zfs", "set"] for x in systeme.appels))
        # Sans cgroup v2, l'état d'un invité est inconnu : son disque
        # n'est jamais touché.
        plan = hpa.plan_reglages(a.racine, systeme, reglages[4:5], None)
        self.assertIn("whose state is unknown", plan[0]["reason"])

    def test_invite_arrete_change_et_conteneur_nomme(self):
        """Une VM arrêtée garde ses réglages possibles ; le dataset
        PostgreSQL d'un conteneur en marche, nommé par le conseil, est
        écarté même quand son nom ne le dit pas."""
        a = Arbre(self)
        systeme = FauxZfs(
            {
                ("tank/vm-120-disk-0", "compression"): ("off", "local"),
                ("tank/pgdata", "recordsize"): ("131072", "default"),
            }
        )
        reglages = [
            dict(
                hpa.reglage_zfs("tank/vm-120-disk-0", "compression", "lz4"),
                id="zfs_compression",
            ),
            dict(
                hpa.reglage_zfs("tank/pgdata", "recordsize", 16384, invite="101"),
                id="zfs_recordsize_postgresql",
            ),
        ]
        plan = hpa.plan_reglages(a.racine, systeme, reglages, {"101"})
        self.assertEqual([c["status"] for c in plan], ["apply", "skip"])
        self.assertIn("running guest 101", plan[1]["reason"])

    def test_echec_au_milieu_arrete_et_redonne_l_annulation(self):
        a = hote_a_regler(self)
        ecrire = hpa.ecrire_parametre

        def ecrire_sauf_ordonnanceur(racine, absolu, valeur):
            # Le noyau refuse la valeur de l'ordonnanceur (EINVAL).
            if absolu.endswith("/queue/scheduler"):
                return False
            return ecrire(racine, absolu, valeur)

        with mock.patch.object(
            hpa, "ecrire_parametre", side_effect=ecrire_sauf_ordonnanceur
        ):
            code, texte, _e, _s, _q = self.lancer(a, ["--no-state", "--apply"], ["y"])
        (nom,) = self.scripts(a)
        script = os.path.join(a.chemin(hpa.ETAT_DOSSIER), nom)
        self.assertEqual(code, hpa.CODE_APPLICATION_ECHOUEE)
        self.assertIn("Changed 1: sysctl vm.swappiness = 10", texte)
        self.assertIn(
            "Change 2 failed (%s refused the value): stopped there. Restore"
            " the previous values with: %s"
            % ("/sys/block/nvme0n1/queue/scheduler", script),
            texte,
        )
        self.assertEqual(contenu(a.chemin("/proc/sys/vm/swappiness")), "10\n")

    def test_echec_zfs_s_arrete_au_premier(self):
        a = Arbre(self)
        systeme = FauxZfs(
            {
                ("tank/a", "atime"): ("on", "local"),
                ("tank/b", "atime"): ("on", "local"),
                ("tank/c", "atime"): ("on", "local"),
            },
            refus={("tank/b", "atime")},
        )
        reglages = [
            dict(hpa.reglage_zfs("tank/%s" % x, "atime", "off"), id="zfs_atime")
            for x in "abc"
        ]
        args = hpa.lire_arguments(["--apply", "--yes"])
        sortie = io.StringIO()
        code = hpa._appliquer_main(
            args,
            a.racine,
            systeme,
            ({"cgroup_v2": True}, reglages, False),
            sortie,
            None,
        )
        self.assertEqual(code, hpa.CODE_APPLICATION_ECHOUEE)
        self.assertIn("permission denied", sortie.getvalue())
        self.assertEqual(systeme.proprietes[("tank/a", "atime")][0], "off")
        self.assertEqual(systeme.proprietes[("tank/c", "atime")][0], "on")
        poses = [x for x in systeme.appels if x[:2] == ["zfs", "set"]]
        self.assertEqual(len(poses), 2)

    def appliquer(self, systeme, reglages, args, demander=None, a=None):
        """_appliquer_main sur l'arbre `a` (vide par défaut) ; rend (code,
        sortie, arbre)."""
        a = a or Arbre(self)
        sortie = io.StringIO()
        code = hpa._appliquer_main(
            hpa.lire_arguments(args),
            a.racine,
            systeme,
            ({"cgroup_v2": True}, reglages, False),
            sortie,
            demander,
        )
        return code, sortie.getvalue(), a

    def test_zfs_jamais_pose_sans_oui(self):
        """La liste porte le changement ZFS ; une réponse négative, vide ou
        l'absence de terminal ne lance ni `zfs set` ni `zfs inherit`, et
        n'écrit rien, pas même le dossier du script."""
        reglages = [
            dict(
                hpa.reglage_zfs("tank/data", "compression", "lz4"),
                id="zfs_compression",
            )
        ]
        for reponse, attendu in (("n", 0), ("", 0), ("non\n", 0), (None, 2)):
            with self.subTest(reponse=reponse):
                a = Arbre(self)
                avant = photo(a)
                systeme = FauxZfs({("tank/data", "compression"): ("off", "local")})
                questions = []

                def demander(question, reponse=reponse):
                    questions.append(question)
                    return reponse

                code, sortie, _a = self.appliquer(
                    systeme, reglages, ["--apply"], demander, a
                )
                self.assertEqual(code, attendu)
                self.assertEqual(questions, ["Apply these 1 change(s)? [y/N] "])
                self.assertIn(
                    "  1. [zfs_compression] ZFS compression of tank/data: off -> lz4",
                    sortie,
                )
                self.assertFalse(
                    any(
                        x[:2] in (["zfs", "set"], ["zfs", "inherit"])
                        for x in systeme.appels
                    )
                )
                self.assertEqual(photo(a), avant)
                self.assertEqual(
                    systeme.proprietes[("tank/data", "compression")],
                    ("off", "local"),
                )

    def test_parent_d_un_disque_en_marche_ecarte(self):
        """Un dataset dont le disque d'un invité en marche hérite la
        propriété est écarté ; un disque qui a sa propre valeur, ou qui
        l'hérite d'un dataset intermédiaire, ne l'est pas, ni celui d'un
        invité arrêté."""
        systeme = FauxZfs(
            {
                ("tank/data", "sync"): ("disabled", "local"),
                ("tank/data/vm-101-disk-0", "sync"): (
                    "disabled",
                    "inherited from tank/data",
                ),
                ("tank/data/subvol-120-disk-0", "sync"): (
                    "disabled",
                    "inherited from tank/data",
                ),
                ("tank/data/autre", "sync"): ("standard", "local"),
                ("tank/data/autre/vm-130-disk-0", "sync"): (
                    "standard",
                    "inherited from tank/data/autre",
                ),
                ("tank/data/vm-140-disk-0", "sync"): ("standard", "local"),
            }
        )
        reglage = dict(
            hpa.reglage_zfs("tank/data", "sync", "standard"),
            id="sync_disabled",
        )
        a = Arbre(self)
        for en_marche, statut, raison in (
            (
                {"101"},
                "skip",
                "inherited by the disk of running guest 101: never changed"
                " while it runs",
            ),
            (
                {"120"},
                "skip",
                "inherited by the disk of running guest 120: never changed"
                " while it runs",
            ),
            ({"130", "140"}, "apply", ""),
            (set(), "apply", ""),
        ):
            with self.subTest(en_marche=en_marche):
                (c,) = hpa.plan_reglages(a.racine, systeme, [reglage], en_marche)
                self.assertEqual((c["status"], c["reason"]), (statut, raison))
        (c,) = hpa.plan_reglages(a.racine, systeme, [reglage], None)
        self.assertIn("inherited by the disk of guest 120", c["reason"])
        self.assertIn("whose state is unknown", c["reason"])
        # Un défaut au-dessus du parent atteint aussi le disque.
        systeme.proprietes[("tank/data", "sync")] = ("disabled", "default")
        systeme.proprietes[("tank/data/vm-101-disk-0", "sync")] = (
            "disabled",
            "default",
        )
        (c,) = hpa.plan_reglages(a.racine, systeme, [reglage], {"101"})
        self.assertEqual(c["status"], "skip")
        # Sans la liste des descendants, rien n'est changé.
        systeme.sans_liste.add("tank/data")
        (c,) = hpa.plan_reglages(a.racine, systeme, [reglage], set())
        self.assertEqual(c["status"], "skip")
        self.assertIn("datasets under it unknown", c["reason"])
        self.assertFalse(any(x[:2] == ["zfs", "set"] for x in systeme.appels))

    def test_arc_a_zero_l_annulation_remet_la_limite_en_vigueur(self):
        """zfs_arc_max à 0 (défaut) : le script d'annulation écrit c_max,
        car écrire 0 laisse en place la limite posée ; sans arcstats
        lisible, le réglage est écarté."""
        a = Arbre(self)
        a.ecrire("/sys/module/zfs/parameters/zfs_arc_max", "0\n")
        reglage = dict(hpa.reglage_arc(2 * GIB), id="arc_max_lower")
        (c,) = hpa.plan_reglages(a.racine, FauxSysteme(), [reglage], set())
        self.assertEqual(c["status"], "skip")
        self.assertIn("ARC limit in force unknown", c["reason"])
        a.ecrire(
            "/proc/spl/kstat/zfs/arcstats",
            "name type data\nc_max 4 %d\nsize 4 %d\n" % (32 * GIB, GIB),
        )
        (c,) = hpa.plan_reglages(a.racine, FauxSysteme(), [reglage], set())
        self.assertEqual((c["status"], c["previous"]), ("apply", "0"))
        self.assertEqual(c["restore"], str(32 * GIB))
        self.assertEqual(
            c["undo"],
            "printf '%%s\\n' %d > %s"
            % (32 * GIB, a.chemin("/sys/module/zfs/parameters/zfs_arc_max")),
        )
        self.assertIn(
            "  1. [arc_max_lower] module zfs parameter zfs_arc_max: 0 (limit"
            " in force %d) -> %d" % (32 * GIB, 2 * GIB),
            hpa.texte_plan([c]),
        )

    def test_interruption_pendant_les_changements_redonne_l_annulation(self):
        """Ctrl-C, ou SIGTERM changé en Ctrl-C le temps des changements,
        pendant le deuxième `zfs set` : code 130 et le chemin du script,
        qui existe en 0700 ; le gestionnaire d'avant revient ensuite."""
        reglages = [
            dict(hpa.reglage_zfs("tank/%s" % x, "atime", "off"), id="zfs_atime")
            for x in "ab"
        ]

        def ctrl_c(numero):
            if numero == 2:
                raise KeyboardInterrupt

        def sigterm(numero):
            if numero == 2:
                gestionnaire = signal.getsignal(signal.SIGTERM)
                self.assertTrue(callable(gestionnaire))
                gestionnaire(signal.SIGTERM, None)

        avant = signal.getsignal(signal.SIGTERM)
        for nom, pendant_set in (("ctrl_c", ctrl_c), ("sigterm", sigterm)):
            with self.subTest(nom):
                systeme = FauxZfs(
                    {
                        ("tank/a", "atime"): ("on", "local"),
                        ("tank/b", "atime"): ("on", "local"),
                    },
                    pendant_set=pendant_set,
                )
                code, sortie, a = self.appliquer(
                    systeme, reglages, ["--apply", "--yes"]
                )
                script = hpa.chemin_annulation(a.racine, systeme.maintenant())
                self.assertEqual(code, 130)
                self.assertIn(
                    "Interrupted during change 2: restore the previous values"
                    " with: %s" % script,
                    sortie,
                )
                self.assertEqual(os.stat(script).st_mode & 0o777, 0o700)
                self.assertIn("zfs set atime=on tank/a", contenu(script))
                self.assertEqual(signal.getsignal(signal.SIGTERM), avant)

    def test_conseils_porteurs_de_reglages(self):
        """Le conseil sync=standard d'un pool rotatif sans SLOG n'a pas de
        réglage : son conseil exige d'abord des disques."""
        conseils = hpa.Conseils()
        zfs = {
            "pools": {"tank": {"media": ["HDD"], "log_disks": [], "has_log": False}},
            "datasets": {
                "tank/fast": {
                    "type": ("filesystem", "-"),
                    "sync": ("disabled", "local"),
                    "compression": ("off", "local"),
                }
            },
        }
        hpa.analyser_datasets(zfs, conseils)
        self.assertEqual(
            [(r["id"], r["property"]) for r in conseils.reglages],
            [("zfs_compression", "compression")],
        )
        zfs["pools"]["tank"]["has_log"] = True
        conseils = hpa.Conseils()
        hpa.analyser_datasets(zfs, conseils)
        self.assertEqual(
            [(r["id"], r["property"], r["value"]) for r in conseils.reglages],
            [
                ("zfs_compression", "compression", "lz4"),
                ("sync_disabled", "sync", "standard"),
            ],
        )

    def test_arc_porte_la_valeur_du_module_seule(self):
        """Le réglage du conseil ARC est la valeur du module en marche ;
        modprobe.d et initramfs restent des commandes affichées."""
        c = hpa.Conseils()
        echantillons = [arc_ech(20, 95)]
        memoire, _v = hpa.analyser_memoire(echantillons, faits(), c)
        c = hpa.Conseils()
        hpa.analyser_arc(echantillons, memoire, "watch", c)
        self.assertEqual(
            c.reglages,
            [
                {
                    "kind": "module",
                    "target": "zfs",
                    "property": "zfs_arc_max",
                    "value": str(8 * GIB),
                    "id": "arc_max_lower",
                }
            ],
        )

    def test_demander_sans_terminal(self):
        with (
            mock.patch.object(hpa.sys, "stdin", io.StringIO("y\n")),
            mock.patch("builtins.open", side_effect=OSError("no tty")),
        ):
            self.assertIsNone(hpa.demander_au_terminal("?", io.StringIO()))


if __name__ == "__main__":
    unittest.main()
