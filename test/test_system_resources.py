#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les jauges de system_resources, sur des arborescences /proc et /sys
jetables aux valeurs inventées.

Ce que ces tests gardent :

- le Sampler calcule processeur, entrées-sorties et réseau par
  différence avec l'échantillon précédent, et le premier sample() en a
  déjà une ;
- les disques virtuels (loop, zram, dm) et les partitions n'entrent pas
  dans les entrées-sorties ;
- le réseau suit l'interface de la route par défaut ; son plafond est la
  vitesse du lien, sinon le pic observé, qui décroît sans descendre sous
  PEAK_FLOOR ;
- les totaux de TODO ne comptent que les interfaces physiques, pas le
  pont ni les interfaces des VM qui portent le même trafic ;
- une température absurde, une zone factice ou une limite critique
  invraisemblable sont écartées ; une limite que la valeur dépasse est
  gardée, et la jauge est rouge ;
- AMD donne occupation, VRAM et température ; Intel, sa fréquence
  rapportée à RP0 ; NVIDIA et la connectivité passent par une commande,
  hors du Sampler ;
- une source absente ne rend aucune métrique, une source illisible rend
  une métrique indisponible ;
- level() colore vert, orange, rouge selon WARN et CRIT, ou selon les
  seuils « warn » / « crit » que porte la métrique ;
- la jauge FD rend le plus haut pourcentage ouverts/soft des seuls
  processus du compte, écarte l'illimité et l'illisible, et le Sampler ne
  la relit qu'une fois par FD_SEC ;
- les pages de détail listent toutes les températures sans doublon,
  chaque swap et chaque zram (un zram servant de swap une fois), chaque
  disque, et les processus les plus gourmands : processeur par
  différence entre deux lectures, fils du noyau et zombies écartés ;
- la mémoire graphique d'un processus vient du fdinfo de ses
  descripteurs DRM, un client partagé comptant une fois, quelle que soit
  la forme des clés (i915, xe, amdgpu) ; une carte sans VRAM gagne la
  jauge « gpu_mem » ;
- le profil d'énergie se lit d'une commande et ne s'écrit qu'avec un
  nom connu ;
- le module ne charge que la bibliothèque standard : le deck l'importe
  avec son propre interpréteur.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.todo import system_resources as res  # noqa: E402
from script.todo import todo_telemetry  # noqa: E402

GIO = 1 << 30


def stat(idle, total):
    """Une ligne « cpu » de /proc/stat dont l'inactif (idle + iowait) et
    le total valent `idle` et `total`."""
    user = total - idle
    return "cpu  %d 0 0 %d 0 0 0 0 0 0\ncpu0 1 0 0 1 0 0 0 0 0 0\n" % (
        user,
        idle,
    )


def net_dev(compteurs):
    lignes = [
        "Inter-|   Receive                |  Transmit",
        " face |bytes    packets errs drop fifo frame compressed multicast"
        "|bytes    packets errs drop fifo colls carrier compressed",
    ]
    for nom, (rx, tx) in compteurs.items():
        lignes.append("%6s: %d 0 0 0 0 0 0 0 %d 0 0 0 0 0 0 0" % (nom, rx, tx))
    return "\n".join(lignes) + "\n"


def diskstats(disques):
    """{nom: (secteurs lus, secteurs écrits, io_ticks)}."""
    return "".join(
        "   8 0 %s 1 0 %d 0 1 0 %d 0 0 %d 0\n" % (nom, lus, ecrits, ticks)
        for nom, (lus, ecrits, ticks) in disques.items()
    )


ROUTE = (
    "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
    "eth9\t00000000\t0100000A\t0003\t0\t0\t100\t00000000\n"
    "wl9\t00000000\t0100000A\t0003\t0\t0\t600\t00000000\n"
    "br9\t0000000A\t00000000\t0001\t0\t0\t0\t00FFFFFF\n"
)

MEMINFO = (
    "MemTotal:       8000000 kB\n"
    "MemFree:        1000000 kB\n"
    "MemAvailable:   2000000 kB\n"
    "SwapTotal:      1000000 kB\n"
    "SwapFree:        750000 kB\n"
)


class Poste:
    """Un /proc et un /sys sous un dossier temporaire."""

    def __init__(self, racine):
        self.racine = Path(racine)
        self.proc = self.racine / "proc"
        self.sys = self.racine / "sys"
        (self.proc / "net").mkdir(parents=True)
        self.sys.mkdir()

    def ecrire(self, relatif, texte):
        chemin = self.racine / relatif
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(texte)
        return chemin

    def interface(self, nom, physique=True, vitesse=None):
        dossier = self.sys / "class/net" / nom
        dossier.mkdir(parents=True)
        if physique:
            (dossier / "device").mkdir()
        if vitesse is not None:
            (dossier / "speed").write_text("%d\n" % vitesse)

    def disque(self, nom):
        (self.sys / "block" / nom).mkdir(parents=True)

    def hwmon(self, numero, nom, capteurs):
        """`capteurs` : {indice: {suffixe: valeur}}."""
        dossier = self.sys / "class/hwmon" / ("hwmon%d" % numero)
        dossier.mkdir(parents=True)
        (dossier / "name").write_text(nom + "\n")
        for indice, fichiers in capteurs.items():
            for suffixe, valeur in fichiers.items():
                (dossier / ("temp%d_%s" % (indice, suffixe))).write_text(
                    "%s\n" % valeur
                )

    def carte(self, nom, vendeur, fichiers):
        dossier = self.sys / "class/drm" / nom
        (dossier / "device").mkdir(parents=True)
        (dossier / "device/vendor").write_text(vendeur + "\n")
        for relatif, valeur in fichiers.items():
            chemin = dossier / relatif
            chemin.parent.mkdir(parents=True, exist_ok=True)
            chemin.write_text("%s\n" % valeur)
        return dossier


class Horloge:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class Base(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.poste = Poste(dossier.name)
        self.horloge = Horloge()

    def sampler(self):
        return res.Sampler(
            proc=str(self.poste.proc),
            sys=str(self.poste.sys),
            repo_root=str(self.poste.racine),
            clock=self.horloge,
        )

    def par_id(self, metriques):
        return {m["id"]: m for m in metriques}


class LeProcesseurEtLaMemoire(Base):
    def test_cpu_is_a_difference_between_two_samples(self):
        self.poste.ecrire("proc/stat", stat(900, 1000))
        s = self.sampler()
        self.poste.ecrire("proc/stat", stat(1150, 2000))
        self.horloge.t += 2
        cpu = self.par_id(s.sample())["cpu"]
        self.assertEqual(75, cpu["value"])
        self.assertEqual("75%", cpu["text"])
        self.assertEqual("warn", res.level(cpu))

    def test_an_unreadable_stat_is_unavailable_not_absent(self):
        s = self.sampler()
        cpu = self.par_id(s.sample())["cpu"]
        self.assertFalse(cpu["available"])
        self.assertEqual("N/A", cpu["text"])
        self.assertEqual("na", res.level(cpu))

    def test_ram_and_swap_from_meminfo(self):
        self.poste.ecrire("proc/meminfo", MEMINFO)
        m = self.par_id(self.sampler().sample())
        self.assertEqual(8000000 * 1024, m["ram"]["high"])
        self.assertEqual(6000000 * 1024, m["ram"]["value"])
        self.assertEqual("75%", m["ram"]["text"])
        self.assertEqual("25%", m["swap"]["text"])

    def test_no_swap_configured_gives_no_swap_key(self):
        self.poste.ecrire(
            "proc/meminfo", MEMINFO.replace("1000000 kB\nSwapFree", "0 kB\nX")
        )
        self.assertNotIn("swap", self.par_id(self.sampler().sample()))


class LesDisques(Base):
    def test_io_skips_virtual_disks_and_partitions(self):
        for nom in ("sdz", "loop7", "zram3", "dm-4"):
            self.poste.disque(nom)
        avant = {
            "sdz": (0, 0, 0),
            "sdz1": (0, 0, 0),
            "loop7": (0, 0, 0),
            "zram3": (0, 0, 0),
            "dm-4": (0, 0, 0),
        }
        self.poste.ecrire("proc/diskstats", diskstats(avant))
        s = self.sampler()
        apres = {n: (2048, 2048, 500) for n in avant}
        self.poste.ecrire("proc/diskstats", diskstats(apres))
        self.horloge.t += 1
        io = [m for m in s.sample() if m["kind"] == "io"]
        self.assertEqual(["io:sdz"], [m["id"] for m in io])
        self.assertEqual(50.0, io[0]["value"])
        self.assertEqual(2 * 1024 * 1024, io[0]["rate"])
        self.assertEqual("2.0M/s", io[0]["text"])

    def test_without_sys_block_names_decide(self):
        self.poste.ecrire(
            "proc/diskstats",
            diskstats(
                {
                    "nvme9n1": (0, 0, 0),
                    "nvme9n1p2": (0, 0, 0),
                    "sdy": (0, 0, 0),
                    "sdy3": (0, 0, 0),
                }
            ),
        )
        self.assertEqual(
            ["nvme9n1", "sdy"],
            sorted(res.read_diskstats(str(self.poste.proc), "/absent")),
        )

    def test_disk_usage_follows_partitions(self):
        """Un même appareil monté deux fois est une seule jauge."""
        a = self.poste.racine / "donnees"
        b = self.poste.racine / "donnees_bis"
        a.mkdir()
        b.mkdir()
        self.poste.ecrire(
            "proc/mounts",
            "/dev/vdz1 %s ext4 rw 0 0\n/dev/vdz1 %s ext4 rw 0 0\n" % (a, b),
        )
        faux = mock.Mock(return_value=mock.Mock(total=4 * GIO, used=GIO, free=3 * GIO))
        with mock.patch.object(res.system_diagnostic.shutil, "disk_usage", faux):
            disques = [m for m in self.sampler().sample() if m["kind"] == "disk"]
        self.assertEqual(["disk:%s" % a], [m["id"] for m in disques])
        self.assertEqual("25%", disques[0]["text"])


class LeReseau(Base):
    def setUp(self):
        super().setUp()
        self.poste.ecrire("proc/net/route", ROUTE)

    def test_default_route_takes_the_lowest_metric(self):
        self.assertEqual("eth9", res.default_route_iface(str(self.poste.proc)))

    def test_rate_is_capped_by_the_link_speed(self):
        self.poste.interface("eth9", vitesse=100)
        self.poste.ecrire("proc/net/dev", net_dev({"eth9": (0, 0)}))
        s = self.sampler()
        self.poste.ecrire("proc/net/dev", net_dev({"eth9": (2_500_000, 500_000)}))
        self.horloge.t += 2
        net = self.par_id(s.sample())["net"]
        self.assertEqual(12_500_000.0, net["high"])
        self.assertEqual(1_250_000.0, net["value"])
        self.assertEqual(250_000.0, net["tx"])
        self.assertEqual("eth9", net["device"])
        self.assertEqual(0.1, res.fraction(net))

    def test_without_link_speed_the_peak_decays_to_its_floor(self):
        self.poste.interface("eth9", vitesse=-1)
        self.poste.ecrire("proc/net/dev", net_dev({"eth9": (0, 0)}))
        s = self.sampler()
        self.poste.ecrire("proc/net/dev", net_dev({"eth9": (8_000_000, 0)}))
        self.horloge.t += 1
        net = self.par_id(s.sample())["net"]
        self.assertEqual(8_000_000.0, net["high"])
        self.assertEqual("crit", res.level(net))
        self.horloge.t += 60
        net = self.par_id(s.sample())["net"]
        self.assertEqual(0.0, net["value"])
        self.assertAlmostEqual(8_000_000.0 * 0.99**60, net["high"], places=3)
        self.horloge.t += 3600
        self.assertEqual(res.PEAK_FLOOR, self.par_id(s.sample())["net"]["high"])

    def test_no_default_route_gives_no_network_key(self):
        self.poste.ecrire("proc/net/route", ROUTE.splitlines()[0] + "\n")
        self.assertNotIn("net", self.par_id(self.sampler().sample()))

    def test_todo_totals_count_physical_interfaces_only(self):
        """Le trafic d'une VM traverse vnet, le pont et la carte : seule la
        carte compte."""
        self.poste.interface("eth9")
        self.poste.interface("br9", physique=False)
        self.poste.interface("vnet9", physique=False)
        self.poste.ecrire(
            "proc/net/dev",
            net_dev(
                {
                    "lo": (999, 999),
                    "eth9": (100, 10),
                    "br9": (100, 10),
                    "vnet9": (100, 10),
                }
            ),
        )
        self.assertEqual(
            (100, 10),
            res.net_totals(str(self.poste.proc), str(self.poste.sys)),
        )

    def test_todo_snapshot_keeps_its_shape(self):
        metriques, prev = todo_telemetry.system_snapshot(None, full=False)
        self.assertEqual(
            {
                "cpu",
                "net",
                "mem",
                "disk",
                "battery",
                "temp",
                "uptime",
                "load",
                "ncpu",
            },
            set(metriques),
        )
        self.assertEqual(3, len(prev))
        metriques, _ = todo_telemetry.system_snapshot(prev, full=False)
        if metriques["mem"] is not None:
            self.assertEqual(2, len(metriques["mem"]))


class LesTemperatures(Base):
    def test_cpu_hwmon_wins_and_absurd_values_go(self):
        self.poste.hwmon(
            0,
            "coretemp",
            {
                1: {"input": 61000, "crit": 100000, "label": "Package id 0"},
                2: {"input": 255000, "crit": 100000},
            },
        )
        self.poste.hwmon(1, "acpitz", {1: {"input": 90000, "crit": 128000}})
        m = self.par_id(self.sampler().sample())["cpu_temp"]
        self.assertEqual((61.0, 100.0), (m["value"], m["high"]))
        self.assertEqual("61°", m["text"])

    def test_an_implausible_crit_takes_max_or_the_default(self):
        self.poste.hwmon(0, "k10temp", {1: {"input": 50000, "crit": 0, "max": 90000}})
        self.assertEqual((50.0, 90.0), res.cpu_temperature(str(self.poste.sys)))
        self.poste.hwmon(1, "zenpower", {1: {"input": 40000}})
        self.assertEqual((50.0, 90.0), res.cpu_temperature(str(self.poste.sys)))

    def test_a_value_past_its_crit_keeps_the_crit_and_is_red(self):
        """Au-delà de sa limite critique, le capteur la garde : la jauge
        est pleine et rouge, pas rapportée à TEMP_CRIT_DEFAULT."""
        self.poste.hwmon(
            0, "coretemp", {1: {"input": 78000, "crit": 72000, "max": 70000}}
        )
        m = self.par_id(self.sampler().sample())["cpu_temp"]
        self.assertEqual((78.0, 72.0), (m["value"], m["high"]))
        self.assertEqual("crit", res.level(m))

    def test_a_zone_past_its_critical_trip_keeps_it(self):
        base = "sys/class/thermal/thermal_zone0/"
        self.poste.ecrire(base + "type", "x86_pkg_temp\n")
        self.poste.ecrire(base + "temp", "91000\n")
        self.poste.ecrire(base + "trip_point_0_type", "critical\n")
        self.poste.ecrire(base + "trip_point_0_temp", "88000\n")
        self.assertEqual((91.0, 88.0), res.cpu_temperature(str(self.poste.sys)))

    def test_thermal_zones_without_dummy_ones(self):
        base = "sys/class/thermal/"
        self.poste.ecrire(base + "thermal_zone0/type", "INT3400 Thermal\n")
        self.poste.ecrire(base + "thermal_zone0/temp", "95000\n")
        self.poste.ecrire(base + "thermal_zone1/type", "x86_pkg_temp\n")
        self.poste.ecrire(base + "thermal_zone1/temp", "47000\n")
        self.poste.ecrire(base + "thermal_zone1/trip_point_0_type", "passive\n")
        self.poste.ecrire(base + "thermal_zone1/trip_point_0_temp", "80000\n")
        self.poste.ecrire(base + "thermal_zone1/trip_point_1_type", "critical\n")
        self.poste.ecrire(base + "thermal_zone1/trip_point_1_temp", "105000\n")
        self.poste.ecrire(base + "thermal_zone2/type", "acpitz\n")
        self.poste.ecrire(base + "thermal_zone2/temp", "-274000\n")
        self.assertEqual((47.0, 105.0), res.cpu_temperature(str(self.poste.sys)))

    def test_no_sensor_gives_no_temperature_key(self):
        self.assertNotIn("cpu_temp", self.par_id(self.sampler().sample()))


class LesCartesGraphiques(Base):
    def test_amd_busy_vram_temperature_power(self):
        self.poste.carte(
            "card0",
            res.VENDOR_AMD,
            {
                "device/gpu_busy_percent": 90,
                "device/mem_info_vram_total": 8 * GIO,
                "device/mem_info_vram_used": 2 * GIO,
                "device/hwmon/hwmon5/temp1_input": 70000,
                "device/hwmon/hwmon5/temp1_crit": 100000,
                "device/hwmon/hwmon5/power1_average": 45_000_000,
                "device/hwmon/hwmon5/power1_cap": 150_000_000,
            },
        )
        self.poste.carte("card0-DP-1", "", {})
        m = self.par_id(res.gpu_metrics(str(self.poste.sys)))
        self.assertEqual(["gpu", "gpu_mem", "gpu_temp", "gpu_power"], list(m))
        self.assertEqual("crit", res.level(m["gpu"]))
        self.assertEqual("25%", m["gpu_mem"]["text"])
        self.assertEqual("70°", m["gpu_temp"]["text"])
        self.assertEqual(45.0, m["gpu_power"]["value"])

    def test_intel_shows_its_frequency_against_rp0(self):
        self.poste.carte(
            "card1",
            res.VENDOR_INTEL,
            {"gt/gt0/rps_act_freq_mhz": 300, "gt/gt0/rps_RP0_freq_mhz": 1200},
        )
        (gpu,) = res.gpu_metrics(str(self.poste.sys))
        self.assertEqual(
            ("gpu", "GPU MHz", "MHz"), (gpu["id"], gpu["label"], gpu["unit"])
        )
        self.assertEqual(0.25, res.fraction(gpu))

    def test_two_cards_are_named_and_nvidia_left_to_its_thread(self):
        self.poste.carte(
            "card0",
            res.VENDOR_INTEL,
            {"gt_act_freq_mhz": 100, "gt_RP0_freq_mhz": 1000},
        )
        self.poste.carte("card1", res.VENDOR_NVIDIA, {})
        ids = [m["id"] for m in res.gpu_metrics(str(self.poste.sys))]
        self.assertEqual(["gpu:card0"], ids)
        self.assertTrue(res.has_nvidia(str(self.poste.sys)))

    def test_nvidia_csv_and_its_missing_fields(self):
        appels = []

        def run(argv, timeout):
            appels.append(argv)
            if "temperature.gpu.tlimit" in argv[1]:
                return 6, ""
            return 0, "0, Carte Essai, 40, 1024, 4096, 65\n"

        m = self.par_id(res.nvidia_metrics(run=run, which=lambda n: "/x/" + n))
        self.assertEqual(2, len(appels))
        self.assertEqual(40.0, m["gpu"]["value"])
        self.assertEqual("25%", m["gpu_mem"]["text"])
        self.assertEqual(res.TEMP_CRIT_DEFAULT, m["gpu_temp"]["high"])
        ligne = "0, Carte Essai, [N/A], 1024, 4096, 65, 20\n"
        m = self.par_id(res.parse_nvidia_csv(ligne))
        self.assertFalse(m["gpu"]["available"])
        self.assertEqual(85.0, m["gpu_temp"]["high"])

    def test_nvidia_absent_or_failing(self):
        self.assertIsNone(res.nvidia_metrics(which=lambda n: None))
        self.assertEqual(
            [],
            res.nvidia_metrics(run=lambda a, t: (None, ""), which=lambda n: "/x/" + n),
        )


LIMITS = (
    "Limit                     Soft Limit           Hard Limit           Units\n"
    "Max cpu time              unlimited            unlimited            seconds\n"
    "Max open files            %s                 524288               files\n"
)


class LesDescripteurs(Base):
    def processus(self, pid, nom, ouverts, soft):
        """Un <proc>/<pid> inventé : `ouverts` fichiers dans fd/, une
        limite soft `soft` (« unlimited » permis), un stat au nom `nom`."""
        base = "proc/%d/" % pid
        self.poste.ecrire(base + "stat", "%d (%s) S 1 %d 0 0\n" % (pid, nom, pid))
        self.poste.ecrire(base + "limits", LIMITS % soft)
        fd = self.poste.proc / str(pid) / "fd"
        fd.mkdir()
        for i in range(ouverts):
            (fd / str(i)).write_text("")

    def fd(self, uid=None):
        return res.fd_metric(str(self.poste.proc), os.getuid() if uid is None else uid)

    def test_highest_percentage_wins(self):
        self.processus(300, "leger", 10, 1024)
        self.processus(301, "lourd (bis)", 40, 50)
        self.processus(302, "moyen", 30, 100)
        m = self.fd()
        self.assertEqual(80.0, m["value"])
        self.assertEqual("80%", m["text"])
        self.assertEqual("lourd (bis)", m["device"])
        self.assertEqual((301, 40, 50), (m["pid"], m["opened"], m["soft"]))
        self.assertEqual(
            ("fd", "fd", "FD", "%"), (m["id"], m["kind"], m["label"], m["unit"])
        )
        self.assertEqual("crit", res.level(m))

    def test_unlimited_and_unreadable_are_skipped(self):
        self.processus(300, "compte", 5, 100)
        self.processus(301, "illimite", 900, "unlimited")
        # Un fd/ qui ne se liste pas : un fichier à sa place.
        self.poste.ecrire("proc/302/stat", "302 (illisible) S 1 302 0 0\n")
        self.poste.ecrire("proc/302/limits", LIMITS % 10)
        self.poste.ecrire("proc/302/fd", "")
        m = self.fd()
        self.assertEqual((300, 5.0), (m["pid"], m["value"]))
        self.assertEqual("ok", res.level(m))

    def test_only_the_processes_of_the_account(self):
        self.processus(300, "mien", 5, 100)
        self.processus(301, "autre", 99, 100)
        vrai = os.stat

        def faux(chemin, *a, **k):
            st = vrai(chemin, *a, **k)
            if os.path.basename(chemin) == "301":
                return mock.Mock(st_uid=st.st_uid + 1)
            return st

        with mock.patch.object(res.os, "stat", side_effect=faux):
            m = self.fd()
        self.assertEqual("mien", m["device"])

    def test_nothing_readable_is_unavailable(self):
        self.processus(300, "mien", 5, 100)
        m = self.fd(uid=os.getuid() + 1)
        self.assertIsNone(m["value"])
        self.assertFalse(m["available"])
        self.assertIsNone(m["pid"])
        self.assertEqual("N/A", m["text"])
        self.assertEqual("na", res.level(m))

    def test_sampler_rereads_fd_only_every_fd_sec(self):
        self.processus(300, "mien", 5, 100)
        s = self.sampler()
        self.assertEqual(5.0, self.par_id(s.sample())["fd"]["value"])
        (self.poste.proc / "300/fd/9").write_text("")
        self.horloge.t += res.FD_SEC - 1
        self.assertEqual(5.0, self.par_id(s.sample())["fd"]["value"])
        self.horloge.t += 1
        self.assertEqual(6.0, self.par_id(s.sample())["fd"]["value"])


class LaConnectivite(unittest.TestCase):
    def test_states(self):
        cas = {
            "full\n": ("OK", "ok"),
            "portal\n": ("PORTAL", "warn"),
            "none\n": ("OFFLINE", "crit"),
            "unknown\n": ("N/A", "na"),
        }
        for sortie, (texte, couleur) in cas.items():
            with self.subTest(sortie=sortie):
                m = res.internet_metric(
                    run=lambda a, t, s=sortie: (0, s),
                    which=lambda n: "/x/" + n,
                )
                self.assertEqual((texte, couleur), (m["text"], res.level(m)))

    def test_no_nmcli_no_key(self):
        self.assertIsNone(res.internet_metric(which=lambda n: None))


class LaMiseEnForme(unittest.TestCase):
    def test_levels_at_the_thresholds(self):
        for valeur, couleur in ((59, "ok"), (60, "warn"), (85, "crit")):
            with self.subTest(valeur=valeur):
                m = res.metric("x", "cpu", "CPU", valeur)
                self.assertEqual(couleur, res.level(m))

    def test_levels_follow_the_thresholds_of_the_metric(self):
        for valeur, couleur in ((59, "ok"), (60, "warn"), (79, "warn"), (80, "crit")):
            with self.subTest(valeur=valeur):
                m = res.metric("fd", "fd", "FD", valeur, warn=0.60, crit=0.80)
                self.assertEqual(couleur, res.level(m))
        # Sans seuils propres, 80 % reste orange : CRIT vaut 0.85.
        self.assertEqual("warn", res.level(res.metric("x", "cpu", "CPU", 80)))

    def test_fd_comes_after_internet_before_swap(self):
        kinds = ["swap", "fd", "internet"]
        trie = res.sort_metrics([res.metric(k, k, k, 1) for k in kinds])
        self.assertEqual(["internet", "fd", "swap"], [m["kind"] for m in trie])

    def test_order_follows_the_priority(self):
        kinds = ["internet", "gpu", "swap", "cpu", "disk", "ram", "zz"]
        trie = res.sort_metrics([res.metric(k, k, k, 1) for k in kinds])
        self.assertEqual(
            ["cpu", "ram", "disk", "gpu", "internet", "swap", "zz"],
            [m["kind"] for m in trie],
        )

    def test_byte_formats(self):
        self.assertEqual("3.0G", res.fmt_bytes(3 * GIO))
        self.assertEqual("12K", res.fmt_bytes(12 * 1024))
        self.assertEqual("80B/s", res.fmt_rate(80))


class LesTemperaturesEnDetail(Base):
    def test_every_sensor_hottest_first_without_duplicates(self):
        self.poste.hwmon(
            0,
            "coretemp",
            {
                1: {"input": 61000, "crit": 100000, "label": "Package id 0"},
                2: {"input": 55000, "crit": 100000, "label": "Core 0"},
            },
        )
        self.poste.hwmon(1, "acpitz", {1: {"input": 40000}})
        self.poste.hwmon(2, "wifi_9", {1: {"input": 300000}})
        self.poste.hwmon(3, "wlanpci_3", {1: {"input": 30000}})
        self.poste.hwmon(4, "soc_thermal", {1: {"input": 50000}})
        base = "sys/class/thermal/"
        for i, (genre, temp) in enumerate(
            (
                ("acpitz", 41000),
                ("INT3400 Thermal", 20000),
                ("x86_pkg_temp", 66000),
                ("pch_virtuel", 47000),
                ("soc-thermal", 50500),
            )
        ):
            self.poste.ecrire(base + "thermal_zone%d/type" % i, genre + "\n")
            self.poste.ecrire(base + "thermal_zone%d/temp" % i, "%d\n" % temp)
        d = res.Details(proc=str(self.poste.proc), sys=str(self.poste.sys))
        lignes = d.read("cpu_temp")
        self.assertEqual(
            [
                ("Pkg 0", 61.0),
                ("Core 0", 55.0),
                ("soc", 50.0),
                ("pch_virt", 47.0),
                ("acpitz", 40.0),
                ("wlanpci", 30.0),
            ],
            [(m["label"], m["value"]) for m in lignes],
        )
        self.assertEqual(len(lignes), len({m["id"] for m in lignes}))
        self.assertEqual(
            [100.0, 100.0] + [res.TEMP_CRIT_DEFAULT] * 4,
            [m["high"] for m in lignes],
        )
        self.assertEqual("coretemp", lignes[0]["device"])
        self.assertEqual("61°", lignes[0]["text"])
        self.assertEqual(lignes, d.read("gpu_temp"))

    def test_nothing_detected_gives_no_row(self):
        d = res.Details(proc=str(self.poste.proc), sys=str(self.poste.sys))
        self.assertEqual([], d.read("cpu_temp"))


class LeSwapEnDetail(Base):
    def zram(self, nom, taille, mm_stat="", algo="lzo [zstd] lz4\n"):
        base = "sys/block/%s/" % nom
        self.poste.ecrire(base + "disksize", "%d\n" % taille)
        self.poste.ecrire(base + "mm_stat", mm_stat)
        self.poste.ecrire(base + "comp_algorithm", algo)

    def test_a_file_and_a_zram_used_as_swap(self):
        self.poste.ecrire(
            "proc/swaps",
            "Filename\tType\tSize\tUsed\tPriority\n"
            "/var/swap\\040bis.img file 4096 1024 -2\n"
            "/dev/zram0 partition 2048 512 100\n",
        )
        self.zram("zram0", 2 * GIO, "%d %d %d 0 0 0 0 0\n" % (GIO, GIO // 4, 300))
        self.zram("zram1", 0)
        d = res.Details(proc=str(self.poste.proc), sys=str(self.poste.sys))
        fichier, z = d.read("swap")
        self.assertEqual(
            ("SWAP", "swap bis.img", 1024 * 1024, 4096 * 1024),
            (fichier["label"], fichier["device"], fichier["value"], fichier["high"]),
        )
        self.assertEqual("25%", fichier["text"])
        self.assertEqual(
            ("zram:zram0", "ZRAM", "zram0", GIO, 2 * GIO),
            (z["id"], z["label"], z["device"], z["value"], z["high"]),
        )
        self.assertEqual("1.0G", z["text"])
        self.assertEqual((GIO // 4, 300, 4.0), (z["compressed"], z["ram"], z["ratio"]))
        self.assertEqual("zstd", z["algorithm"])
        self.assertEqual((512 * 1024, 2048 * 1024), (z["swap_used"], z["swap_size"]))

    def test_a_zram_not_used_as_swap_and_an_unreadable_mm_stat(self):
        self.zram("zram3", GIO)
        d = res.Details(proc=str(self.poste.proc), sys=str(self.poste.sys))
        (z,) = d.read("swap")
        self.assertIsNone(z["value"])
        self.assertIsNone(z["ratio"])
        self.assertIsNone(z["swap_used"])
        self.assertEqual("N/A", z["text"])


def stat_pid(pid, nom, ticks, debut=1000, etat="S", flags=0):
    """Un /proc/<pid>/stat : utime + stime valent `ticks`, starttime
    `debut`."""
    champs = [etat, "1", str(pid), str(pid), "0", "-1", str(flags)]
    champs += ["0"] * 4 + [str(ticks), "0", "0", "0", "20", "0", "1", "0"]
    champs += [str(debut), "0", "0"]
    return "%d (%s) %s\n" % (pid, nom, " ".join(champs))


class LesProcessus(Base):
    def setUp(self):
        super().setUp()
        self.poste.ecrire("proc/meminfo", MEMINFO)
        self.page = os.sysconf("SC_PAGE_SIZE")
        self.hz = os.sysconf("SC_CLK_TCK")

    def processus(self, pid, nom, ticks, pages, **k):
        base = "proc/%d/" % pid
        self.poste.ecrire(base + "stat", stat_pid(pid, nom, ticks, **k))
        self.poste.ecrire(base + "statm", "%d %d 0 0 0 0 0\n" % (pages * 2, pages))
        self.poste.ecrire(base + "status", "Name:\t%s\n" % nom)
        self.poste.ecrire(base + "cmdline", nom + "\0" if pages else "")

    def details(self):
        return res.Details(
            proc=str(self.poste.proc), sys=str(self.poste.sys), clock=self.horloge
        )

    def peupler(self):
        self.processus(2, "kfil", 999, 0, flags=res.PF_KTHREAD)
        self.processus(3, "kfil_bis", 999, 0)
        self.processus(10, "gros (lent)", 10, 5000)
        self.processus(11, "rapide", 10, 100)
        self.processus(12, "zombie", 10, 900, etat="Z")
        # Un processus disparu en cours de lecture : un dossier vide.
        (self.poste.proc / "13").mkdir()

    def test_first_read_has_no_cpu_and_follows_memory(self):
        self.peupler()
        lignes = self.details().read("cpu")
        self.assertEqual([10, 11], [m["pid"] for m in lignes])
        self.assertEqual([None, None], [m["cpu"] for m in lignes])
        self.assertEqual("N/A", lignes[0]["text"])
        self.assertEqual(
            ("gros (le", "gros (lent)"), (lignes[0]["label"], lignes[0]["device"])
        )
        self.assertEqual(5000 * self.page, lignes[0]["rss"])

    def test_second_read_gives_the_cpu_percent(self):
        self.peupler()
        d = self.details()
        d.read("cpu")
        self.horloge.t += 2.0
        self.processus(11, "rapide", 10 + self.hz, 100)
        self.processus(10, "gros (lent)", 10 + self.hz // 10, 5000)
        lignes = d.read("cpu")
        self.assertEqual([11, 10], [m["pid"] for m in lignes])
        self.assertAlmostEqual(50.0, lignes[0]["value"])
        self.assertEqual(
            ("50%", "%", 100.0), tuple(lignes[0][k] for k in ("text", "unit", "high"))
        )
        # Le tri par mémoire garde le pourcentage calculé.
        self.horloge.t += 1.0
        par_mem = d.read("cpu", sort="mem")
        self.assertEqual([10, 11], [m["pid"] for m in par_mem])
        self.assertEqual(0.0, par_mem[1]["cpu"])
        self.assertEqual("B", par_mem[0]["unit"])

    def test_a_reused_pid_starts_over(self):
        self.processus(11, "avant", 10, 100)
        d = self.details()
        d.read("cpu")
        self.horloge.t += 1.0
        self.processus(11, "apres", 500, 100, debut=2000)
        self.assertIsNone(d.read("cpu")[0]["cpu"])

    def test_ram_sorts_by_memory_and_cpu_overrides(self):
        self.peupler()
        d = self.details()
        lignes = d.read("ram")
        self.assertEqual([10, 11], [m["pid"] for m in lignes])
        m = lignes[0]
        self.assertEqual((5000 * self.page, 8000000 * 1024), (m["value"], m["high"]))
        self.assertEqual(res.fmt_bytes(5000 * self.page), m["text"])
        self.horloge.t += 1.0
        self.processus(11, "rapide", 10 + self.hz, 100)
        self.assertEqual([11, 10], [m["pid"] for m in d.read("ram", sort="cpu")])
        self.assertEqual(("cpu", "mem"), d.sorts("ram"))
        self.assertEqual(("cpu", "mem"), d.sorts("cpu"))
        self.assertEqual((), d.sorts("swap"))

    def test_only_the_top_processes(self):
        for pid in range(100, 140):
            self.processus(pid, "p%d" % pid, 0, pid)
        lignes = self.details().read("ram")
        self.assertEqual(res.PROCESS_TOP, len(lignes))
        self.assertEqual(139, lignes[0]["pid"])

    def test_an_unreadable_proc_and_an_unknown_kind(self):
        d = res.Details(proc="/absent", sys="/absent")
        for kind in res.DETAIL_KINDS:
            with self.subTest(kind=kind):
                self.assertEqual([], d.read(kind))
        self.assertEqual([], self.details().read("inconnu"))


def fdinfo(pilote, client, memoire, pdev="0000:00:02.0"):
    lignes = ["pos:\t0", "flags:\t02100002", "drm-driver:\t" + pilote]
    if pdev:
        lignes.append("drm-pdev:\t" + pdev)
    if client is not None:
        lignes.append("drm-client-id:\t%d" % client)
    lignes += ["%s:\t%s" % kv for kv in memoire.items()]
    lignes.append("drm-engine-render:\t123 ns")
    return "\n".join(lignes) + "\n"


I915_A = {
    "drm-total-system0": "8000 KiB",
    "drm-shared-system0": "100 KiB",
    "drm-resident-system0": "4096 KiB",
    "drm-purgeable-system0": "1 MiB",
    "drm-total-stolen-system0": "0",
    "drm-resident-stolen-system0": "1 MiB",
}


class LaMemoireGraphique(Base):
    def setUp(self):
        super().setUp()
        self.poste.ecrire("proc/meminfo", MEMINFO)

    def client(self, pid, nom, fd, contenu, cible="/dev/dri/renderD128"):
        base = self.poste.proc / str(pid)
        if not (base / "stat").exists():
            self.poste.ecrire("proc/%d/stat" % pid, stat_pid(pid, nom, 0))
        (base / "fd").mkdir(exist_ok=True)
        os.symlink(cible, base / "fd" / str(fd))
        self.poste.ecrire("proc/%d/fdinfo/%d" % (pid, fd), contenu)

    def peupler(self):
        # Le client 9 est tenu par deux descripteurs de 30 et, par
        # héritage, par 31 : il compte une fois, à 30.
        self.client(30, "compositeur", 3, fdinfo("i915", 9, I915_A))
        self.client(30, "compositeur", 4, fdinfo("i915", 9, I915_A))
        self.client(31, "enfant", 5, fdinfo("i915", 9, I915_A))
        self.client(31, "enfant", 6, fdinfo("i915", 12, {"drm-total-system0": "2 MiB"}))
        self.client(
            32,
            "jeu",
            3,
            fdinfo(
                "amdgpu",
                4,
                {"drm-memory-vram": "3 MiB", "drm-memory-gtt": "1 MiB"},
                "0000:03:00.0",
            ),
        )
        self.client(
            33,
            "rendu",
            3,
            fdinfo(
                "xe",
                1,
                {"drm-resident-vram0": "5 MiB", "drm-total-vram0": "9 MiB"},
                "0000:04:00.0",
            ),
        )
        self.client(34, "vide", 3, fdinfo("i915", 20, {"drm-total-system0": "0"}))
        # Pas un descripteur DRM : son fdinfo n'est pas lu.
        self.client(35, "autre", 3, fdinfo("i915", 21, I915_A), cible="/dev/null")
        # Un fd/ qui ne se liste pas (un autre compte, sans privilège).
        self.poste.ecrire("proc/36/stat", stat_pid(36, "etranger", 0))
        self.poste.ecrire("proc/36/fd", "")

    def test_fdinfo_variants(self):
        self.assertEqual(
            5 * 1024 * 1024, res.parse_drm_fdinfo(fdinfo("i915", 1, I915_A))["memory"]
        )
        ancien = fdinfo(
            "amdgpu", 1, {"drm-memory-vram": "3 MiB", "drm-memory-gtt": "1 MiB"}
        )
        self.assertEqual(4 * 1024 * 1024, res.parse_drm_fdinfo(ancien)["memory"])
        self.assertIsNone(res.parse_drm_fdinfo("pos:\t0\nflags:\t0\n"))
        self.assertIsNone(res.parse_drm_fdinfo(None))

    def test_one_client_counts_once_at_the_lowest_pid(self):
        self.peupler()
        clients = res.gpu_clients(str(self.poste.proc))
        self.assertEqual(
            [(30, "9"), (31, "12"), (32, "4"), (33, "1"), (34, "20")],
            [(c["pid"], c["client"]) for c in clients],
        )
        self.assertEqual("compositeur", clients[0]["comm"])

    def test_detail_rows_by_memory(self):
        self.peupler()
        d = res.Details(
            proc=str(self.poste.proc), sys=str(self.poste.sys), which=lambda n: None
        )
        lignes = d.read("gpu")
        mio = 1024 * 1024
        self.assertEqual(
            [
                ("composit", "i915", 5 * mio),
                ("rendu", "xe", 5 * mio),
                ("jeu", "amdgpu", 4 * mio),
                ("enfant", "i915", 2 * mio),
            ],
            [(m["label"], m["device"], m["value"]) for m in lignes],
        )
        # À égalité, le plus petit pid d'abord.
        self.assertEqual(8000000 * 1024, lignes[0]["high"])
        self.assertEqual("5.0M", lignes[0]["text"])
        self.assertEqual(lignes, d.read("gpu_mem"))
        self.assertFalse(d.needs_command("gpu"))

    def test_nvidia_processes_through_the_command(self):
        appels = []

        def run(argv, timeout):
            appels.append(argv)
            return 0, "77, /opt/jeu/bin/moteur, 300\n78, calcul, [N/A]\n"

        d = res.Details(
            proc=str(self.poste.proc),
            sys=str(self.poste.sys),
            run=run,
            which=lambda n: "/x/" + n,
        )
        self.assertTrue(d.needs_command("gpu_mem"))
        self.assertFalse(d.needs_command("cpu"))
        self.assertEqual([], d.read("gpu"))
        self.assertEqual([], appels)
        (m,) = d.read("gpu", commands=True)
        self.assertEqual([res.NVIDIA_APPS], appels)
        self.assertEqual(
            (77, "moteur", "nvidia", 300 * 1024 * 1024),
            (m["pid"], m["label"], m["device"], m["value"]),
        )

    def test_sampler_adds_gpu_mem_for_an_integrated_card(self):
        self.poste.carte(
            "card1", "0x8086", {"gt_act_freq_mhz": 300, "gt_RP0_freq_mhz": 1100}
        )
        self.client(30, "compositeur", 3, fdinfo("i915", 9, I915_A))
        s = self.sampler()
        m = self.par_id(s.sample())["gpu_mem"]
        self.assertEqual(
            ("gpu_mem", "GPU MEM", "B", 5 * 1024 * 1024, 8000000 * 1024),
            (m["kind"], m["label"], m["unit"], m["value"], m["high"]),
        )
        self.assertEqual("5.0M", m["text"])
        self.client(31, "autre", 3, fdinfo("i915", 10, I915_A))
        self.horloge.t += res.GPU_SEC - 1
        self.assertEqual(5 * 1024 * 1024, self.par_id(s.sample())["gpu_mem"]["value"])
        self.horloge.t += 1
        self.assertEqual(10 * 1024 * 1024, self.par_id(s.sample())["gpu_mem"]["value"])

    def test_a_card_with_vram_keeps_its_own_gauge(self):
        self.poste.carte(
            "card0",
            "0x1002",
            {"device/mem_info_vram_total": 8 * GIO, "device/mem_info_vram_used": GIO},
        )
        self.client(32, "jeu", 3, fdinfo("amdgpu", 4, {"drm-memory-vram": "3 MiB"}))
        gpu_mem = [m for m in self.sampler().sample() if m["kind"] == "gpu_mem"]
        self.assertEqual(
            [("gpu_mem", "VRAM")], [(m["id"], m["label"]) for m in gpu_mem]
        )

    def test_two_cards_match_their_pci_address(self):
        """Avec deux cartes, un client compte pour la carte dont l'adresse
        PCI est son drm-pdev, le nom du dossier que désigne device."""
        for nom, vendeur, pdev in (
            ("card0", "0x8086", "0000:00:02.0"),
            ("card1", "0x8086", "0000:05:00.0"),
        ):
            reel = self.poste.sys / "devices" / pdev
            reel.mkdir(parents=True)
            (reel / "vendor").write_text(vendeur + "\n")
            dossier = self.poste.sys / "class/drm" / nom
            dossier.mkdir(parents=True)
            os.symlink(reel, dossier / "device")
        self.client(30, "a", 3, fdinfo("i915", 1, I915_A, "0000:00:02.0"))
        self.client(
            31, "b", 3, fdinfo("xe", 1, {"drm-total-vram0": "7 MiB"}, "0000:05:00.0")
        )
        par_id = self.par_id(
            res.gpu_memory_metrics(str(self.poste.sys), str(self.poste.proc))
        )
        self.assertEqual(
            {"gpu_mem:card0": 5 * 1024 * 1024, "gpu_mem:card1": 7 * 1024 * 1024},
            {k: m["value"] for k, m in par_id.items()},
        )

    def test_nvidia_alone_gets_no_fdinfo_gauge(self):
        self.poste.carte("card0", "0x10de", {})
        self.assertEqual(
            [], res.gpu_memory_metrics(str(self.poste.sys), str(self.poste.proc))
        )


class LesDisquesEnDetail(Base):
    def test_every_filesystem(self):
        a = self.poste.racine / "donnees"
        b = self.poste.racine / "archives"
        a.mkdir()
        b.mkdir()
        self.poste.ecrire(
            "proc/mounts",
            "/dev/vdz1 %s ext4 rw 0 0\n/dev/vdz2 %s ext4 rw 0 0\n" % (a, b),
        )
        faux = mock.Mock(return_value=mock.Mock(total=4 * GIO, used=GIO, free=3 * GIO))
        d = res.Details(
            proc=str(self.poste.proc),
            sys=str(self.poste.sys),
            repo_root=str(self.poste.racine),
        )
        with mock.patch.object(res.system_diagnostic.shutil, "disk_usage", faux):
            lignes = d.read("disk")
        self.assertEqual(
            [("archives", str(b), "25%"), ("donnees", str(a), "25%")],
            [(m["label"], m["device"], m["text"]) for m in lignes],
        )


LISTE = (
    "  performance:\n"
    "    CpuDriver:\tintel_pstate\n"
    "    Degraded:   no\n"
    "\n"
    "* balanced:\n"
    "    CpuDriver:\tintel_pstate\n"
    "    PlatformDriver:\tplaceholder\n"
    "\n"
    "  power-saver:\n"
    "    CpuDriver:\tintel_pstate\n"
)


class LeProfilDEnergie(unittest.TestCase):
    def lire(self, code, sortie):
        appels = []

        def run(argv, timeout):
            appels.append(argv)
            return code, sortie

        m = res.power_profile_metric(run=run, which=lambda n: "/x/" + n)
        self.assertEqual([("powerprofilesctl", "list")], appels)
        return m

    def test_active_profile_and_its_colour(self):
        m = self.lire(0, LISTE)
        self.assertEqual(
            ("power", "power", "POWER", "BAL", "balanced", 50),
            (m["id"], m["kind"], m["label"], m["text"], m["state"], m["value"]),
        )
        self.assertEqual(["performance", "balanced", "power-saver"], m["profiles"])
        self.assertEqual("ok", res.level(m))
        for nom, (texte, couleur) in {
            "performance": ("PERF", "warn"),
            "power-saver": ("ECO", "ok"),
        }.items():
            with self.subTest(nom=nom):
                sortie = LISTE.replace("* balanced", "  balanced").replace(
                    "  " + nom + ":", "* " + nom + ":"
                )
                m = self.lire(0, sortie)
                self.assertEqual((texte, couleur), (m["text"], res.level(m)))

    def test_failure_is_unavailable(self):
        for code, sortie in ((1, LISTE), (None, ""), (0, "rien\n")):
            with self.subTest(code=code):
                m = self.lire(code, sortie)
                self.assertIsNone(m["value"])
                self.assertEqual("N/A", m["text"])
                self.assertEqual(list(res.POWER_PROFILES), m["profiles"])

    def test_no_command_no_key(self):
        self.assertIsNone(res.power_profile_metric(which=lambda n: None))

    def test_set_refuses_an_unknown_name_without_running(self):
        run = mock.Mock()
        self.assertIn("turbo", res.set_power_profile("turbo", run=run))
        run.assert_not_called()

    def test_set_success_and_failure(self):
        run = mock.Mock(return_value=(0, ""))
        self.assertIsNone(res.set_power_profile("power-saver", run=run))
        run.assert_called_once_with(
            ("powerprofilesctl", "set", "power-saver"), res.NMCLI_TIMEOUT
        )
        echec = mock.Mock(return_value=(1, "\nNot authorized\n"))
        self.assertEqual("Not authorized", res.set_power_profile("balanced", run=echec))
        absent = mock.Mock(return_value=(None, ""))
        self.assertIn("unavailable", res.set_power_profile("balanced", run=absent))

    def test_power_comes_after_fd_before_swap(self):
        kinds = ["swap", "power", "fd"]
        trie = res.sort_metrics([res.metric(k, k, k, 1) for k in kinds])
        self.assertEqual(["fd", "power", "swap"], [m["kind"] for m in trie])


class LImportParLeDeck(unittest.TestCase):
    def test_only_the_standard_library_is_imported(self):
        """Le deck importe le module avec son propre interpréteur, sans les
        paquets de .venv.erplibre : rien d'autre que la bibliothèque
        standard et system_diagnostic ne doit se charger."""
        import subprocess

        code = (
            "import sys; sys.path.insert(0, %r); avant = set(sys.modules);"
            "from script.todo import system_resources;"
            "print('\\n'.join(sorted(set(sys.modules) - avant)))"
        ) % str(RACINE)
        fini = subprocess.run(
            [sys.executable, "-I", "-c", code],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(0, fini.returncode, fini.stderr)
        tiers = [
            m
            for m in fini.stdout.split()
            if m.split(".")[0] not in sys.stdlib_module_names
            and m not in ("script", "script.todo")
            and m
            not in (
                "script.todo.system_resources",
                "script.todo.system_diagnostic",
            )
        ]
        self.assertEqual([], tiers)


if __name__ == "__main__":
    unittest.main()
