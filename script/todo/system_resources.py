#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les ressources du poste, en jauges : processeur, mémoire, disques,
réseau, températures, carte graphique, descripteurs de fichiers (FD) des
processus du compte, profil d'énergie.

Partagé par TODO (todo_telemetry.system_snapshot) et par le programme du
deck (page « Resources »), qui l'importe depuis la racine du dépôt :
bibliothèque standard seulement, aucune traduction, aucun sous-processus
sur le chemin chaud. Sampler.sample() ne lit que /proc et /sys ; les
lectures qui lancent une commande, nvidia_metrics(), internet_metric(),
power_profile_metric() et set_power_profile(), sont faites pour un fil
lent, à part.

Details donne les lignes d'une page de détail, une par capteur, swap,
disque ou processus, pour les familles de DETAIL_KINDS : sans
`commands`, lui aussi ne lit que /proc et /sys.

Une métrique est un dict :

- id : identifiant stable, « cpu », « ram », « disk:/home », « io:sda »… ;
- kind : la famille, l'une de ORDER, ou pour une ligne de détail
  « temp », « process », « swap », « disk » ;
- label : libellé court, en anglais, que l'appelant traduit ;
- value, low, high : la valeur et les bornes de la jauge, dans l'unité
  `unit` ; value None quand la métrique n'est pas lisible cette fois-ci ;
- unit : « % », « B », « B/s », « °C », « MHz », « W », ou "" ;
- text : la valeur mise en forme pour une touche (« 42% », « 61° ») ;
- available : faux quand la source existe mais ne se lit pas cette
  fois-ci (premier échantillon, fichier illisible) : l'appelant affiche
  « N/A » ; une source qui n'existe pas sur le poste ne rend aucune
  métrique ;
- device : le périphérique ou le point de montage, "" quand il n'y en a
  qu'un.

Une métrique peut porter ses propres seuils de couleur, « warn » et
« crit » en part de la jauge ; sans eux, WARN et CRIT s'appliquent.
fraction() et level() donnent la part remplie de la jauge et sa couleur,
les mêmes pour tous les appelants.
"""

import os
import re
import shutil
import subprocess
import time

from script.todo import system_diagnostic

# Ordre de priorité des familles, quand les touches manquent.
ORDER = (
    "cpu",
    "ram",
    "disk",
    "net",
    "io",
    "cpu_temp",
    "gpu",
    "gpu_mem",
    "gpu_temp",
    "internet",
    "fd",
    "power",
    "swap",
    "gpu_power",
)

# Seuils de couleur, en part de la jauge : vert en dessous de WARN, orange
# jusqu'à CRIT, rouge au-delà.
WARN = 0.60
CRIT = 0.85

# Seuils de la jauge FD, la part de sa limite soft qu'a ouverte le
# processus le plus chargé du compte : rouge dès FD_CRIT, l'alerte qui
# invite à relever sa limite. FD_SEC espace deux relevés, chacun lisant le
# dossier fd/ de tous les processus du compte.
FD_WARN = 0.60
FD_CRIT = 0.80
FD_SEC = 10.0

# Bornes d'une température plausible, en °C : un capteur absent rend 0, un
# capteur débranché −274 ou 255, une limite critique factice 128 ou plus.
TEMP_MIN = 1.0
TEMP_MAX = 150.0
TEMP_CRIT_DEFAULT = 100.0
# Écart, en °C, sous lequel une zone thermique et le capteur hwmon du même
# nom sont une seule lecture.
TEMP_SAME = 1.0
# Zone thermique, une par paquet, qui lit le même registre que les
# capteurs « Package id <N> » de coretemp, eux aussi un par paquet ; les
# deux pilotes ne relisent pas le registre au même moment, l'écart passe
# TEMP_SAME.
PKG_ZONE = "x86_pkg_temp"
# Zones thermiques sans rapport avec le processeur : capteur de
# plateforme qui rend une constante, carte sans fil.
DUMMY_ZONES = ("INT3400 Thermal", "iwlwifi", "iwlwifi_1")
# Pilotes hwmon des capteurs du processeur.
CPU_HWMON = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "cpu-thermal")
CPU_ZONES = ("x86_pkg_temp", "cpu-thermal", "cpu_thermal", "soc_thermal")

# Disques virtuels que /proc/diskstats liste avec les disques réels.
VIRTUAL_DISKS = re.compile(r"^(loop|ram|zram|dm-|md|sr|fd|nbd)")
# /proc/diskstats compte en secteurs de 512 octets, quelle que soit la
# taille physique des secteurs du disque.
SECTOR = 512

# Plafond du réseau sans vitesse de lien (Wi-Fi, interface virtuelle) :
# le pic observé, qui décroît de PEAK_DECAY par seconde sans descendre
# sous PEAK_FLOOR octets/s (1 Mbit/s), pour qu'un lien au repos ne
# remplisse pas la jauge.
PEAK_DECAY = 0.99
PEAK_FLOOR = 125_000.0

# Fabricants PCI des cartes graphiques lues ici.
VENDOR_AMD = "0x1002"
VENDOR_INTEL = "0x8086"
VENDOR_NVIDIA = "0x10de"

NVIDIA_TIMEOUT = 5
NMCLI_TIMEOUT = 5
NVIDIA_FIELDS = "index,name,utilization.gpu,memory.used,memory.total,temperature.gpu"
# temperature.gpu.tlimit n'existe que sur les pilotes récents : un pilote
# qui ne le connaît pas refuse la requête entière, refaite sans lui.
NVIDIA_QUERY = (
    "nvidia-smi",
    "--query-gpu=" + NVIDIA_FIELDS + ",temperature.gpu.tlimit",
    "--format=csv,noheader,nounits",
)
NVIDIA_QUERY_OLD = (
    "nvidia-smi",
    "--query-gpu=" + NVIDIA_FIELDS,
    "--format=csv,noheader,nounits",
)
NMCLI_CONNECTIVITY = ("nmcli", "networking", "connectivity")
NVIDIA_APPS = (
    "nvidia-smi",
    "--query-compute-apps=pid,process_name,used_memory",
    "--format=csv,noheader,nounits",
)

# Familles dont la touche ouvre une page de détail (Details.read).
DETAIL_KINDS = ("cpu", "ram", "cpu_temp", "gpu_temp", "swap", "gpu", "gpu_mem", "disk")
# Processus montrés au plus par une page de détail : la liste de tous
# les processus ne tient sur aucun écran.
PROCESS_TOP = 24
# Indicateur PF_KTHREAD du champ flags de /proc/<pid>/stat : un fil du
# noyau, qui n'a ni mémoire à lui ni ligne de commande.
PF_KTHREAD = 0x00200000
# Longueur d'un libellé de ligne de détail, ce qu'une touche affiche.
LABEL_MAX = 8
# La jauge de mémoire graphique lit le fdinfo des descripteurs DRM de
# chaque processus : au plus une fois toutes les GPU_SEC secondes.
GPU_SEC = 5.0
# Unités des valeurs mémoire de fdinfo (« 393324 KiB »), en octets.
FDINFO_UNITS = {"": 1, "B": 1, "KiB": 1 << 10, "MiB": 1 << 20, "GiB": 1 << 30}
# Catégories mémoire de fdinfo, par préférence : la mémoire résidente,
# sinon le total alloué, sinon la forme ancienne d'amdgpu (drm-memory-*).
FDINFO_CATEGORIES = ("resident", "total", "memory")

# Profils d'énergie de power-profiles-daemon, du plus sobre au plus
# rapide, et leur libellé court en anglais, que l'appelant traduit.
POWER_PROFILES = ("power-saver", "balanced", "performance")
POWER_SHORT = {"power-saver": "ECO", "balanced": "BAL", "performance": "PERF"}
# Valeur de la jauge par profil : vert, vert, orange sous WARN et CRIT.
POWER_VALUE = {"power-saver": 0, "balanced": 50, "performance": 75}
POWERPROFILESCTL = "powerprofilesctl"


# ------------------------------------------------------------------ #
# Mise en forme et couleur


def metric(
    ident,
    kind,
    label,
    value,
    low=0.0,
    high=100.0,
    unit="%",
    text=None,
    device="",
    **extra,
):
    """Une métrique dans la forme du module ; `text` None la met en forme
    d'après `unit`. available suit value."""
    disponible = value is not None
    if text is None:
        text = fmt_value(value, unit, low, high) if disponible else "N/A"
    return {
        "id": ident,
        "kind": kind,
        "label": label,
        "value": value,
        "low": low,
        "high": high,
        "unit": unit,
        "text": text,
        "available": disponible,
        "device": device,
        **extra,
    }


def _ident(kind, device):
    """L'identifiant d'une métrique de famille `kind` : la famille seule
    pour un périphérique unique, « famille:périphérique » sinon."""
    return f"{kind}:{device}" if device else kind


def fraction(m):
    """La part remplie de la jauge de `m`, bornée à [0, 1] ; None quand la
    valeur ou les bornes manquent."""
    v, bas, haut = m.get("value"), m.get("low"), m.get("high")
    if v is None or bas is None or haut is None or haut <= bas:
        return None
    return max(0.0, min(1.0, (v - bas) / (haut - bas)))


def level(m):
    """« ok », « warn » ou « crit » d'après fraction() et les seuils
    « warn » / « crit » de `m`, WARN / CRIT quand elle n'en porte pas ;
    « na » quand la jauge ne se remplit pas."""
    part = fraction(m)
    if part is None:
        return "na"
    crit = m.get("crit")
    warn = m.get("warn")
    if part >= (CRIT if crit is None else crit):
        return "crit"
    if part >= (WARN if warn is None else warn):
        return "warn"
    return "ok"


def fmt_bytes(n):
    """« 3.2G », « 512M », « 12K », « 80B » : une touche n'a pas la place
    d'une unité plus longue."""
    if n is None:
        return "N/A"
    for unite, div in (("T", 1 << 40), ("G", 1 << 30), ("M", 1 << 20)):
        if n >= div:
            return f"{n / div:.1f}{unite}"
    if n >= 1024:
        return f"{n / 1024:.0f}K"
    return f"{n:.0f}B"


def fmt_rate(bps):
    """Un débit en octets/s, « 3.2M/s »."""
    return "N/A" if bps is None else fmt_bytes(bps) + "/s"


def fmt_value(value, unit, low=0.0, high=100.0):
    """Le texte d'une touche pour `value` dans `unit`. Une valeur en
    octets s'écrit en pourcentage de sa borne haute quand elle en a une."""
    if value is None:
        return "N/A"
    if unit == "%":
        return f"{value:.0f}%"
    if unit == "°C":
        return f"{value:.0f}°"
    if unit == "B":
        if high and high > low:
            return f"{100 * (value - low) / (high - low):.0f}%"
        return fmt_bytes(value)
    if unit == "B/s":
        return fmt_rate(value)
    if unit == "MHz":
        return f"{value:.0f}"
    if unit == "W":
        return f"{value:.0f}W"
    return f"{value:g}"


def sort_metrics(metrics):
    """`metrics` triées selon ORDER, l'ordre d'arrivée gardé au sein d'une
    famille ; une famille inconnue va à la fin."""
    rang = {k: i for i, k in enumerate(ORDER)}
    return sorted(metrics, key=lambda m: rang.get(m["kind"], len(ORDER)))


# ------------------------------------------------------------------ #
# Lectures brutes, racines injectables


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def _int(path):
    texte = _read(path)
    try:
        return int(texte.strip()) if texte is not None else None
    except ValueError:
        return None


def read_cpu_times(proc="/proc"):
    """(inactif, total) en jiffies, de la ligne « cpu » de /proc/stat ;
    iowait compte comme inactif. None quand elle ne se lit pas."""
    texte = _read(os.path.join(proc, "stat"))
    if not texte:
        return None
    try:
        vals = [int(x) for x in texte.splitlines()[0].split()[1:]]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    except (ValueError, IndexError):
        return None
    return idle, sum(vals)


def cpu_percent(prev, cur):
    """L'occupation en % entre deux read_cpu_times(), entière, bornée ;
    None sans les deux lectures ou sans temps écoulé."""
    if not prev or not cur or cur[1] <= prev[1]:
        return None
    part = 1 - (cur[0] - prev[0]) / (cur[1] - prev[1])
    return max(0, min(100, round(100 * part)))


def read_meminfo(proc="/proc"):
    """{clé: octets} de /proc/meminfo ; {} quand il ne se lit pas."""
    info = {}
    for ligne in (_read(os.path.join(proc, "meminfo")) or "").splitlines():
        cle, _, reste = ligne.partition(":")
        morceaux = reste.split()
        if morceaux and morceaux[0].isdigit():
            info[cle.strip()] = int(morceaux[0]) * 1024
    return info


def memory_used(info):
    """(total, utilisé) en octets, utilisé = total − MemAvailable
    (MemFree sur un noyau qui ne publie pas MemAvailable) ; None sans
    MemTotal."""
    total = info.get("MemTotal")
    if not total:
        return None
    libre = info.get("MemAvailable", info.get("MemFree", 0))
    return total, total - libre


def read_net_dev(proc="/proc"):
    """{interface: (octets reçus, octets émis)} de /proc/net/dev, lo
    compris."""
    compteurs = {}
    texte = _read(os.path.join(proc, "net", "dev")) or ""
    for ligne in texte.splitlines()[2:]:
        nom, _, reste = ligne.partition(":")
        cols = reste.split()
        if not nom.strip() or len(cols) < 9:
            continue
        try:
            compteurs[nom.strip()] = (int(cols[0]), int(cols[8]))
        except ValueError:
            continue
    return compteurs


def default_route_iface(proc="/proc"):
    """L'interface de la route par défaut IPv4 de /proc/net/route, celle de
    plus petite métrique parmi les routes actives ; None sans route par
    défaut."""
    meilleure = None
    texte = _read(os.path.join(proc, "net", "route")) or ""
    for ligne in texte.splitlines()[1:]:
        champs = ligne.split()
        if len(champs) < 7 or champs[1] != "00000000":
            continue
        try:
            drapeaux = int(champs[3], 16)
            metrique = int(champs[6])
        except ValueError:
            continue
        if not drapeaux & 0x1:
            continue
        if meilleure is None or metrique < meilleure[0]:
            meilleure = (metrique, champs[0])
    return meilleure[1] if meilleure else None


def physical_ifaces(names, sys="/sys"):
    """Les interfaces de `names` adossées à un périphérique (un lien
    /sys/class/net/<if>/device) : pont, veth, tun et interfaces des VM
    n'en ont pas, et leur trafic passe déjà par une interface physique ou
    ne quitte pas le poste. lo n'y est jamais."""
    return [
        n
        for n in names
        if n != "lo" and os.path.exists(os.path.join(sys, "class", "net", n, "device"))
    ]


def link_speed(iface, sys="/sys"):
    """La vitesse du lien de `iface` en octets/s, d'après
    /sys/class/net/<if>/speed en Mbit/s ; None quand elle est inconnue
    (Wi-Fi, lien tombé, −1)."""
    mbit = _int(os.path.join(sys, "class", "net", iface, "speed"))
    if mbit is None or mbit <= 0:
        return None
    return mbit * 125_000.0


def net_totals(proc="/proc", sys="/sys"):
    """(reçus, émis) cumulés des interfaces physiques, sans double compte
    du trafic des ponts et des VM ; sans interface physique lisible, ceux
    de la route par défaut, sinon de toutes sauf lo. None quand
    /proc/net/dev ne se lit pas."""
    compteurs = read_net_dev(proc)
    if not compteurs:
        return None
    noms = physical_ifaces(sorted(compteurs), sys)
    if not noms:
        defaut = default_route_iface(proc)
        noms = [defaut] if defaut in compteurs else []
    if not noms:
        noms = [n for n in compteurs if n != "lo"]
    rx = sum(compteurs[n][0] for n in noms)
    tx = sum(compteurs[n][1] for n in noms)
    return rx, tx


def read_diskstats(proc="/proc", sys="/sys"):
    """{disque: (io_ticks ms, secteurs lus, secteurs écrits)} des disques
    entiers de /proc/diskstats. Un disque entier a son dossier
    /sys/block/<nom> ; quand /sys/block ne se lit pas, le nom seul trie
    (sda, nvme0n1, mmcblk0, vda). Les disques virtuels (VIRTUAL_DISKS) ne
    comptent pas : leur activité est déjà celle d'un disque réel."""
    bloc = os.path.join(sys, "block")
    entiers = set(os.listdir(bloc)) if os.path.isdir(bloc) else None
    disques = {}
    for ligne in (_read(os.path.join(proc, "diskstats")) or "").splitlines():
        champs = ligne.split()
        if len(champs) < 13:
            continue
        nom = champs[2]
        if VIRTUAL_DISKS.match(nom):
            continue
        if entiers is not None and nom not in entiers:
            continue
        if entiers is None and re.search(r"(\d+|p\d+)$", nom):
            if not re.match(r"^(nvme\d+n\d+|mmcblk\d+)$", nom):
                continue
        try:
            disques[nom] = (int(champs[12]), int(champs[5]), int(champs[9]))
        except ValueError:
            continue
    return disques


def hwmon_sensors(sys="/sys"):
    """Les capteurs de température de /sys/class/hwmon : [{sensor, chip,
    label, input, crit}] en °C, sensor étant « hwmon<N>/temp<M> », crit
    None sans limite plausible. Une valeur hors de [TEMP_MIN, TEMP_MAX]
    est écartée ; une limite critique hors de la même plage ne compte
    pas, et _max la remplace quand elle est plausible. Une limite que la valeur atteint ou dépasse est gardée :
    fraction() plafonne à 1, ce qui rend la jauge rouge."""
    capteurs = []
    base = os.path.join(sys, "class", "hwmon")
    try:
        puces = sorted(os.listdir(base))
    except OSError:
        return capteurs
    for puce in puces:
        dossier = os.path.join(base, puce)
        nom = (_read(os.path.join(dossier, "name")) or "").strip()
        try:
            fichiers = sorted(os.listdir(dossier))
        except OSError:
            continue
        for fichier in fichiers:
            m = re.match(r"^(temp\d+)_input$", fichier)
            if not m:
                continue
            racine = os.path.join(dossier, m.group(1))
            brut = _int(racine + "_input")
            if brut is None:
                continue
            valeur = brut / 1000.0
            if not TEMP_MIN <= valeur <= TEMP_MAX:
                continue
            crit = None
            for suffixe in ("_crit", "_max"):
                limite = _int(racine + suffixe)
                if limite is None:
                    continue
                limite /= 1000.0
                if TEMP_MIN < limite <= TEMP_MAX:
                    crit = limite
                    break
            capteurs.append(
                {
                    "sensor": f"{puce}/{m.group(1)}",
                    "chip": nom,
                    "label": (_read(racine + "_label") or "").strip(),
                    "input": valeur,
                    "crit": crit,
                }
            )
    return capteurs


def thermal_zones(sys="/sys"):
    """Les zones de /sys/class/thermal : [{sensor, type, input, crit}] en
    °C, sensor étant le nom du dossier (« thermal_zone<N> »),
    zones factices (DUMMY_ZONES) et valeurs hors plage écartées ; crit est
    le point de déclenchement « critical », sinon « hot », gardé même
    quand la valeur l'atteint ou le dépasse."""
    zones = []
    base = os.path.join(sys, "class", "thermal")
    try:
        noms = sorted(n for n in os.listdir(base) if n.startswith("thermal"))
    except OSError:
        return zones
    for nom in noms:
        dossier = os.path.join(base, nom)
        genre = (_read(os.path.join(dossier, "type")) or "").strip()
        if genre in DUMMY_ZONES:
            continue
        brut = _int(os.path.join(dossier, "temp"))
        if brut is None or not TEMP_MIN <= brut / 1000.0 <= TEMP_MAX:
            continue
        valeur = brut / 1000.0
        limites = {}
        for i in range(16):
            t_type = _read(os.path.join(dossier, f"trip_point_{i}_type"))
            if t_type is None:
                break
            t_val = _int(os.path.join(dossier, f"trip_point_{i}_temp"))
            if t_val is not None and TEMP_MIN < t_val / 1000.0 <= TEMP_MAX:
                limites.setdefault(t_type.strip(), t_val / 1000.0)
        crit = limites.get("critical") or limites.get("hot")
        zones.append({"sensor": nom, "type": genre, "input": valeur, "crit": crit})
    return zones


def cpu_temperature(sys="/sys"):
    """(°C, limite critique) du processeur : le plus chaud des capteurs
    hwmon d'un pilote de CPU_HWMON, sinon des zones thermiques de
    CPU_ZONES, sinon de toutes les zones restantes. La limite manquante
    vaut TEMP_CRIT_DEFAULT. None sans aucun capteur plausible."""
    capteurs = [c for c in hwmon_sensors(sys) if c["chip"] in CPU_HWMON]
    if not capteurs:
        zones = thermal_zones(sys)
        capteurs = [z for z in zones if z["type"] in CPU_ZONES] or zones
    if not capteurs:
        return None
    chaud = max(capteurs, key=lambda c: c["input"])
    return chaud["input"], chaud["crit"] or TEMP_CRIT_DEFAULT


def drm_cards(sys="/sys"):
    """[(dossier de la carte, fabricant PCI)] de /sys/class/drm/card<N>,
    les connecteurs (card0-eDP-1) écartés, triés par numéro."""
    cartes = []
    base = os.path.join(sys, "class", "drm")
    try:
        noms = os.listdir(base)
    except OSError:
        return cartes
    for nom in sorted(
        (n for n in noms if re.match(r"^card\d+$", n)),
        key=lambda n: int(n[4:]),
    ):
        dossier = os.path.join(base, nom)
        vendeur = (_read(os.path.join(dossier, "device", "vendor")) or "").strip()
        cartes.append((dossier, vendeur))
    return cartes


def has_nvidia(sys="/sys"):
    """Vrai quand une carte NVIDIA est sous /sys/class/drm : la seule
    chose que nvidia_metrics() lit autrement que par un sous-processus."""
    return any(v == VENDOR_NVIDIA for _d, v in drm_cards(sys))


def _hwmon_of(dossier_carte):
    """Le premier dossier hwmon de la carte, ou None."""
    base = os.path.join(dossier_carte, "device", "hwmon")
    try:
        noms = sorted(os.listdir(base))
    except OSError:
        return None
    return os.path.join(base, noms[0]) if noms else None


def amd_metrics(dossier, device):
    """Les métriques d'une carte amdgpu : occupation (gpu_busy_percent),
    VRAM, température et puissance par son hwmon. Un fichier absent ne
    rend pas sa métrique ; un fichier présent mais illisible la rend
    indisponible."""
    dev = os.path.join(dossier, "device")
    res = []
    occupe = os.path.join(dev, "gpu_busy_percent")
    if os.path.exists(occupe):
        res.append(
            metric(
                _ident("gpu", device),
                "gpu",
                "GPU",
                _int(occupe),
                device=device,
            )
        )
    total_f = os.path.join(dev, "mem_info_vram_total")
    if os.path.exists(total_f):
        total = _int(total_f)
        used = _int(os.path.join(dev, "mem_info_vram_used"))
        res.append(
            metric(
                _ident("gpu_mem", device),
                "gpu_mem",
                "VRAM",
                used if total else None,
                0,
                total or 0,
                "B",
                device=device,
            )
        )
    hw = _hwmon_of(dossier)
    if hw and os.path.exists(os.path.join(hw, "temp1_input")):
        brut = _int(os.path.join(hw, "temp1_input"))
        valeur = brut / 1000.0 if brut is not None else None
        if valeur is not None and not TEMP_MIN <= valeur <= TEMP_MAX:
            valeur = None
        crit = _int(os.path.join(hw, "temp1_crit"))
        crit = crit / 1000.0 if crit else None
        if crit is None or not TEMP_MIN < crit <= TEMP_MAX:
            crit = TEMP_CRIT_DEFAULT
        res.append(
            metric(
                _ident("gpu_temp", device),
                "gpu_temp",
                "GPU °C",
                valeur,
                0,
                crit,
                "°C",
                device=device,
            )
        )
    for nom in ("power1_average", "power1_input"):
        chemin = os.path.join(hw, nom) if hw else None
        if chemin and os.path.exists(chemin):
            brut = _int(chemin)
            cap = _int(os.path.join(hw, "power1_cap"))
            res.append(
                metric(
                    _ident("gpu_power", device),
                    "gpu_power",
                    "GPU W",
                    brut / 1e6 if brut is not None else None,
                    0,
                    cap / 1e6 if cap else None,
                    "W",
                    device=device,
                )
            )
            break
    return res


def intel_metrics(dossier, device):
    """La fréquence courante d'une carte Intel rapportée à sa fréquence
    maximale (RP0), « GPU MHz » : i915 ne publie ni occupation ni
    température sans privilège. Les deux formes de sysfs sont lues,
    gt_act_freq_mhz à la racine de la carte et gt/gt0/rps_act_freq_mhz ;
    rien quand aucune n'existe (pilote xe)."""
    for act, rp0 in (
        ("gt_act_freq_mhz", "gt_RP0_freq_mhz"),
        ("gt/gt0/rps_act_freq_mhz", "gt/gt0/rps_RP0_freq_mhz"),
    ):
        chemin = os.path.join(dossier, act)
        if os.path.exists(chemin):
            maxi = _int(os.path.join(dossier, rp0))
            return [
                metric(
                    _ident("gpu", device),
                    "gpu",
                    "GPU MHz",
                    _int(chemin) if maxi else None,
                    0,
                    maxi or 0,
                    "MHz",
                    device=device,
                )
            ]
    return []


def gpu_metrics(sys="/sys"):
    """Les métriques des cartes AMD et Intel ; une carte NVIDIA n'a rien
    ici (nvidia_metrics(), fil lent). `device` est le nom de la carte
    (« card1 ») quand le poste en a plusieurs, "" sinon."""
    cartes = [
        (d, v)
        for d, v in drm_cards(sys)
        if v in (VENDOR_AMD, VENDOR_INTEL, VENDOR_NVIDIA)
    ]
    res = []
    for dossier, vendeur in cartes:
        device = os.path.basename(dossier) if len(cartes) > 1 else ""
        if vendeur == VENDOR_AMD:
            res.extend(amd_metrics(dossier, device))
        elif vendeur == VENDOR_INTEL:
            res.extend(intel_metrics(dossier, device))
    return res


def fd_soft_limit(texte):
    """La limite soft de la ligne « Max open files » du contenu de
    /proc/<pid>/limits ; None quand elle est « unlimited », que la ligne
    manque ou que `texte` est None. La même lecture que
    system_fd.lire_limites, que ce module n'importe pas pour ne charger
    que system_diagnostic."""
    for ligne in (texte or "").splitlines():
        if ligne.startswith("Max open files"):
            champs = ligne[len("Max open files") :].split()
            if champs and champs[0].isdigit():
                return int(champs[0])
            return None
    return None


def proc_comm(texte):
    """Le nom (comm) du contenu de /proc/<pid>/stat, entre la première
    « ( » et la DERNIÈRE « ) », un nom pouvant contenir l'une et l'autre,
    comme le lit system_fd.lire_stat ; None quand `texte` n'a pas cette
    forme."""
    if not texte:
        return None
    debut, fin = texte.find("("), texte.rfind(")")
    if debut < 0 or fin < debut:
        return None
    return texte[debut + 1 : fin]


def fd_metric(proc="/proc", uid=None):
    """La métrique « fd » : parmi les processus de `uid` (par défaut le
    compte courant) sous la racine `proc`, le plus haut pourcentage de
    descripteurs ouverts sur sa limite soft (« Max open files » de
    <proc>/<pid>/limits), borné à 100. Un processus appartient à `uid`
    quand son dossier <proc>/<pid> en est la propriété. Sont écartés : un
    processus disparu en cours de lecture, un fd/ illisible, une limite
    soft illimitée ou nulle. device est le nom (comm) du processus
    retenu ; pid, opened et soft le décrivent ; warn et crit valent
    FD_WARN et FD_CRIT. value None (indisponible) quand aucun processus ne
    se lit. Le premier pid dans l'ordre numérique l'emporte à égalité."""
    if uid is None:
        uid = os.getuid()
    try:
        pids = sorted(int(n) for n in os.listdir(proc) if n.isdigit())
    except OSError:
        pids = []
    meilleur = None
    for pid in pids:
        base = os.path.join(proc, str(pid))
        try:
            if os.stat(base).st_uid != uid:
                continue
            soft = fd_soft_limit(_read(os.path.join(base, "limits")))
            if not soft:
                continue
            ouverts = len(os.listdir(os.path.join(base, "fd")))
            nom = proc_comm(_read(os.path.join(base, "stat")))
        except OSError:
            continue
        if nom is None:
            continue
        pct = min(100.0, 100.0 * ouverts / soft)
        if meilleur is None or pct > meilleur[0]:
            meilleur = (pct, pid, nom, ouverts, soft)
    seuils = {"warn": FD_WARN, "crit": FD_CRIT}
    if meilleur is None:
        return metric(
            "fd", "fd", "FD", None, pid=None, opened=None, soft=None, **seuils
        )
    pct, pid, nom, ouverts, soft = meilleur
    return metric(
        "fd",
        "fd",
        "FD",
        pct,
        device=nom,
        pid=pid,
        opened=ouverts,
        soft=soft,
        **seuils,
    )


def _fdinfo_bytes(texte):
    """Les octets d'une valeur de fdinfo, « 393324 KiB », « 1 MiB » ou
    « 0 » ; None quand elle n'a pas cette forme."""
    morceaux = (texte or "").split()
    if not morceaux or not morceaux[0].isdigit():
        return None
    unite = FDINFO_UNITS.get(morceaux[1] if len(morceaux) > 1 else "")
    return None if unite is None else int(morceaux[0]) * unite


def parse_drm_fdinfo(texte):
    """Le client DRM du contenu d'un /proc/<pid>/fdinfo/<fd> : {driver,
    pdev, client, memory} ; None quand le fichier ne décrit pas un client
    DRM (pas de « drm-driver »). memory est la somme, sur toutes les
    régions, de la première catégorie de FDINFO_CATEGORIES présente :
    drm-resident-<région> (i915, xe, amdgpu récent), sinon
    drm-total-<région>, sinon drm-memory-<région> (amdgpu ancien). Le
    nom de région (system0, stolen-system0, vram0, gtt) n'importe pas."""
    champs = {}
    for ligne in (texte or "").splitlines():
        cle, sep, valeur = ligne.partition(":")
        if sep:
            champs[cle.strip()] = valeur.strip()
    if "drm-driver" not in champs:
        return None
    par_categorie = {}
    for cle, valeur in champs.items():
        m = re.match(r"^drm-(total|resident|memory)-(.+)$", cle)
        octets = _fdinfo_bytes(valeur) if m else None
        if octets is not None:
            par_categorie.setdefault(m.group(1), []).append(octets)
    memoire = 0
    for categorie in FDINFO_CATEGORIES:
        if categorie in par_categorie:
            memoire = sum(par_categorie[categorie])
            break
    return {
        "driver": champs["drm-driver"],
        "pdev": champs.get("drm-pdev", ""),
        "client": champs.get("drm-client-id"),
        "memory": memoire,
    }


def _pids(proc):
    """Les pid de `proc`, triés ; [] quand il ne se liste pas."""
    try:
        return sorted(int(n) for n in os.listdir(proc) if n.isdigit())
    except OSError:
        return []


def gpu_clients(proc="/proc"):
    """Les clients DRM des processus lisibles sous `proc` : [{pid, comm,
    driver, pdev, client, memory}], memory en octets selon
    parse_drm_fdinfo(). Seuls les descripteurs dont la cible est sous
    /dev/dri/ sont lus. Un même client (drm-pdev + drm-client-id) ouvert
    par plusieurs descripteurs ou processus (fork, dup) compte une fois,
    au plus petit pid qui le tient ; un client sans drm-client-id compte
    par descripteur. Un processus disparu ou d'un autre compte (fd/
    illisible sans privilège) est sauté, sans erreur."""
    vus = set()
    clients = []
    for pid in _pids(proc):
        base = os.path.join(proc, str(pid))
        try:
            fds = os.listdir(os.path.join(base, "fd"))
        except OSError:
            continue
        nom = None
        for fd in sorted(fds, key=lambda n: int(n) if n.isdigit() else -1):
            try:
                cible = os.readlink(os.path.join(base, "fd", fd))
            except OSError:
                continue
            if not cible.startswith("/dev/dri/"):
                continue
            client = parse_drm_fdinfo(_read(os.path.join(base, "fdinfo", fd)))
            if client is None:
                continue
            cle = (
                (client["pdev"], client["client"])
                if client["client"] is not None
                else (pid, fd)
            )
            if cle in vus:
                continue
            vus.add(cle)
            if nom is None:
                nom = proc_comm(_read(os.path.join(base, "stat"))) or str(pid)
            clients.append(dict(client, pid=pid, comm=nom))
    return clients


def card_pdev(dossier_carte):
    """L'adresse PCI (« 0000:00:02.0 ») d'une carte de drm_cards(), le
    nom du dossier que désigne son lien device, comme drm-pdev l'écrit."""
    return os.path.basename(os.path.realpath(os.path.join(dossier_carte, "device")))


def gpu_memory_metrics(sys="/sys", proc="/proc", deja=(), clients=None):
    """La jauge « gpu_mem » des cartes AMD et Intel qui n'en ont pas déjà
    une (`deja`, les identifiants rendus par gpu_metrics()) : i915 et xe
    ne publient pas de VRAM, leur mémoire est celle du poste. value est la
    somme de la mémoire des clients DRM lisibles (gpu_clients(), ou
    `clients` déjà lus) de la carte, high MemTotal : la part de la RAM
    qu'occupe le graphisme. Avec une seule carte, tous les clients
    comptent ; avec plusieurs, ceux dont drm-pdev est l'adresse de la
    carte. Une carte NVIDIA n'en a pas : ses pilotes ne publient pas
    cette mémoire, nvidia_metrics() la donne."""
    cartes = [
        (d, v)
        for d, v in drm_cards(sys)
        if v in (VENDOR_AMD, VENDOR_INTEL, VENDOR_NVIDIA)
    ]
    sans_vram = []
    for dossier, vendeur in cartes:
        device = os.path.basename(dossier) if len(cartes) > 1 else ""
        ident = _ident("gpu_mem", device)
        if vendeur != VENDOR_NVIDIA and ident not in deja:
            sans_vram.append((dossier, device, ident))
    if not sans_vram:
        return []
    if clients is None:
        clients = gpu_clients(proc)
    ram = memory_used(read_meminfo(proc))
    total = ram[0] if ram else 0
    res = []
    for dossier, device, ident in sans_vram:
        pdev = card_pdev(dossier)
        somme = sum(
            c["memory"] for c in clients if len(cartes) == 1 or c["pdev"] == pdev
        )
        res.append(
            metric(
                ident,
                "gpu_mem",
                "GPU MEM",
                somme,
                0,
                total,
                "B",
                text=fmt_bytes(somme),
                device=device,
            )
        )
    return res


# ------------------------------------------------------------------ #
# Lectures lentes : un sous-processus chacune, pour un fil à part


def _run(argv, timeout):
    """(code, sortie) de `argv` sans shell ; (None, "") quand la commande
    manque, échoue à se lancer ou dépasse `timeout` secondes."""
    try:
        fini = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, ""
    return fini.returncode, fini.stdout


def _float(texte):
    try:
        return float(texte.strip())
    except (ValueError, AttributeError):
        return None


def parse_nvidia_csv(text):
    """Les métriques des lignes de NVIDIA_QUERY : occupation, mémoire et
    température par carte. Un champ « [N/A] » ou « [Not Supported] »
    rend sa métrique indisponible ; temperature.gpu.tlimit est l'écart à
    la limite de ralentissement, et la limite vaut valeur + écart, sinon
    TEMP_CRIT_DEFAULT."""
    lignes = [ligne for ligne in (text or "").splitlines() if ligne.strip()]
    res = []
    for ligne in lignes:
        champs = [c.strip() for c in ligne.split(",")]
        if len(champs) < 6:
            continue
        index = champs[0]
        device = f"nvidia{index}" if len(lignes) > 1 else ""
        occupe = _float(champs[2])
        utilise, total = _float(champs[3]), _float(champs[4])
        temp = _float(champs[5])
        ecart = _float(champs[6]) if len(champs) > 6 else None
        crit = temp + ecart if temp is not None and ecart else None
        if crit is None or not TEMP_MIN < crit <= TEMP_MAX:
            crit = TEMP_CRIT_DEFAULT
        res.append(metric(_ident("gpu", device), "gpu", "GPU", occupe, device=device))
        res.append(
            metric(
                _ident("gpu_mem", device),
                "gpu_mem",
                "VRAM",
                utilise * 1024 * 1024 if utilise is not None and total else None,
                0,
                (total or 0) * 1024 * 1024,
                "B",
                device=device,
            )
        )
        res.append(
            metric(
                _ident("gpu_temp", device),
                "gpu_temp",
                "GPU °C",
                temp,
                0,
                crit,
                "°C",
                device=device,
            )
        )
    return res


def nvidia_metrics(run=None, timeout=NVIDIA_TIMEOUT, which=shutil.which):
    """Les métriques des cartes NVIDIA par nvidia-smi : None quand
    nvidia-smi manque (rien à montrer), [] quand il échoue ou dépasse
    `timeout` (l'appelant garde ses métriques et les dit indisponibles).
    Une requête refusée est refaite sans temperature.gpu.tlimit. Lent,
    jusqu'à `timeout` secondes par requête : à lancer depuis un fil à
    part. `run(argv, timeout)` rend (code, sortie)."""
    if which(NVIDIA_QUERY[0]) is None:
        return None
    run = run or _run
    code, sortie = run(NVIDIA_QUERY, timeout)
    if code not in (0, None):
        code, sortie = run(NVIDIA_QUERY_OLD, timeout)
    if code != 0:
        return []
    return parse_nvidia_csv(sortie)


# Réponses de « nmcli networking connectivity » -> (texte de la touche,
# part de la jauge en %).
CONNECTIVITY = {
    "full": ("OK", 0),
    "limited": ("LIMITED", 70),
    "portal": ("PORTAL", 70),
    "none": ("OFFLINE", 100),
}


def internet_metric(run=None, timeout=NMCLI_TIMEOUT, which=shutil.which):
    """La connectivité d'après NetworkManager, une métrique « internet » :
    value 0 quand elle est complète, 70 limitée ou derrière un portail, 100
    hors ligne, de sorte que level() la colore comme une jauge ; « state »
    porte la réponse brute. None sans nmcli ; indisponible quand nmcli
    échoue ou répond « unknown ». À lancer depuis un fil à part."""
    if which(NMCLI_CONNECTIVITY[0]) is None:
        return None
    code, sortie = (run or _run)(NMCLI_CONNECTIVITY, timeout)
    etat = (sortie or "").strip().lower() if code == 0 else ""
    texte, valeur = CONNECTIVITY.get(etat, ("N/A", None))
    return metric("internet", "internet", "WEB", valeur, text=texte, state=etat)


def _run_all(argv, timeout):
    """(code, sortie et erreurs) de `argv` sans shell, comme _run() :
    l'erreur d'une commande qui change un réglage dit pourquoi."""
    try:
        fini = subprocess.run(
            list(argv),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, ""
    return fini.returncode, fini.stdout


def parse_power_profiles(texte):
    """(profils, actif) de la sortie de « powerprofilesctl list » : les
    noms des blocs « <nom>: » dans l'ordre affiché, l'actif étant celui
    que précède « * » ; les lignes en retrait (« CpuDriver: … ») sont
    ignorées. actif vaut "" quand aucun bloc n'est marqué."""
    profils, actif = [], ""
    for ligne in (texte or "").splitlines():
        m = re.match(r"^(\*?)\s{0,3}([A-Za-z][\w-]*):\s*$", ligne)
        if not m:
            continue
        profils.append(m.group(2))
        if m.group(1):
            actif = m.group(2)
    return profils, actif


def power_profile_metric(run=None, timeout=NMCLI_TIMEOUT, which=shutil.which):
    """Le profil d'énergie de power-profiles-daemon, une métrique
    « power » lue par « powerprofilesctl list », qui donne d'une seule
    commande les profils offerts et l'actif. text est POWER_SHORT de
    l'actif, value POWER_VALUE (0 sobre, 50 équilibré, 75 performance)
    pour que level() le colore ; state porte le nom brut de l'actif,
    profiles les noms dans l'ordre de la commande (POWER_PROFILES quand
    elle n'en liste aucun). None sans powerprofilesctl ; indisponible
    quand la commande échoue ou ne marque aucun actif. À lancer depuis un
    fil à part."""
    if which(POWERPROFILESCTL) is None:
        return None
    code, sortie = (run or _run)((POWERPROFILESCTL, "list"), timeout)
    profils, actif = parse_power_profiles(sortie) if code == 0 else ([], "")
    if not actif:
        return metric(
            "power",
            "power",
            "POWER",
            None,
            state="",
            profiles=profils or list(POWER_PROFILES),
        )
    return metric(
        "power",
        "power",
        "POWER",
        POWER_VALUE.get(actif, 50),
        text=POWER_SHORT.get(actif, actif[:LABEL_MAX].upper()),
        state=actif,
        profiles=profils,
    )


def set_power_profile(name, run=None, timeout=NMCLI_TIMEOUT):
    """Active le profil `name` par « powerprofilesctl set » (polkit
    l'autorise sans sudo à la session active). None quand c'est fait,
    sinon la raison en une ligne. Un nom hors de POWER_PROFILES est
    refusé sans rien lancer. À lancer depuis un fil à part."""
    if name not in POWER_PROFILES:
        return f"unknown power profile: {name}"
    code, sortie = (run or _run_all)((POWERPROFILESCTL, "set", name), timeout)
    if code == 0:
        return None
    if code is None:
        return f"{POWERPROFILESCTL} unavailable or timed out"
    lignes = [ligne.strip() for ligne in (sortie or "").splitlines() if ligne.strip()]
    return lignes[-1] if lignes else f"{POWERPROFILESCTL} set {name}: code {code}"


# ------------------------------------------------------------------ #
# L'échantillonneur


class Sampler:
    """Les métriques du chemin chaud, échantillon après échantillon.

    Les débits (processeur, disques, réseau) se calculent par différence
    avec l'échantillon précédent, que l'objet garde : la construction en
    prend un premier, si bien que le premier sample() a déjà une
    différence. `proc` et `sys` sont les racines lues, `repo_root` le
    dépôt dont system_diagnostic.partitions() marque le disque, `clock`
    une horloge monotone en secondes. La métrique « fd » se relit au plus
    toutes les FD_SEC secondes de `clock` ; entre deux relevés, sample()
    rend la dernière ; la mémoire graphique des cartes sans VRAM
    (gpu_memory_metrics()), au plus toutes les GPU_SEC secondes. Aucun
    sous-processus."""

    def __init__(
        self,
        proc="/proc",
        sys="/sys",
        repo_root=".",
        clock=time.monotonic,
    ):
        self.proc = proc
        self.sys = sys
        self.repo_root = repo_root
        self.clock = clock
        self._cpu = None
        self._disks = {}
        self._net = None
        self._iface = None
        self._t = None
        self._peak = PEAK_FLOOR
        self._fd = None
        self._fd_t = None
        self._gpu = None
        self._gpu_t = None
        self._prime()

    def _prime(self):
        self._cpu = read_cpu_times(self.proc)
        self._disks = read_diskstats(self.proc, self.sys)
        self._iface = default_route_iface(self.proc)
        self._net = read_net_dev(self.proc).get(self._iface)
        self._t = self.clock()

    def sample(self):
        """Les métriques du poste, triées par sort_metrics()."""
        maintenant = self.clock()
        dt = maintenant - self._t if self._t is not None else 0
        res = []
        cpu = read_cpu_times(self.proc)
        res.append(metric("cpu", "cpu", "CPU", cpu_percent(self._cpu, cpu)))
        self._cpu = cpu
        res.extend(self._memory())
        res.extend(self._disk_usage())
        res.extend(self._io(dt))
        res.extend(self._network(dt))
        temp = cpu_temperature(self.sys)
        if temp is not None:
            res.append(
                metric("cpu_temp", "cpu_temp", "TEMP", temp[0], 0, temp[1], "°C")
            )
        cartes = gpu_metrics(self.sys)
        res.extend(cartes)
        if self._gpu is None or maintenant - self._gpu_t >= GPU_SEC:
            deja = {m["id"] for m in cartes}
            self._gpu = gpu_memory_metrics(self.sys, self.proc, deja)
            self._gpu_t = maintenant
        res.extend(dict(m) for m in self._gpu)
        if self._fd is None or maintenant - self._fd_t >= FD_SEC:
            self._fd = fd_metric(self.proc)
            self._fd_t = maintenant
        res.append(dict(self._fd))
        self._t = maintenant
        return sort_metrics(res)

    def _memory(self):
        info = read_meminfo(self.proc)
        ram = memory_used(info)
        res = [
            metric(
                "ram",
                "ram",
                "RAM",
                ram[1] if ram else None,
                0,
                ram[0] if ram else 0,
                "B",
            )
        ]
        total = info.get("SwapTotal")
        if total:
            libre = info.get("SwapFree", total)
            res.append(metric("swap", "swap", "SWAP", total - libre, 0, total, "B"))
        return res

    def _disk_usage(self):
        """Un disque par périphérique, comme system_diagnostic.partitions()
        les compte : les sous-volumes et bind mounts d'un même appareil
        sont une seule jauge."""
        parts = system_diagnostic.partitions(
            self.repo_root, os.path.join(self.proc, "mounts")
        )
        return [
            metric(
                f"disk:{p['mountpoint']}",
                "disk",
                "DISK",
                p["used"],
                0,
                p["total"],
                "B",
                device=p["mountpoint"] if len(parts) > 1 else "",
            )
            for p in parts
        ]

    def _io(self, dt):
        """Par disque entier : l'occupation en % d'après io_ticks, et le
        débit lu + écrit dans « rate » et le texte."""
        disques = read_diskstats(self.proc, self.sys)
        res = []
        for nom, (ticks, lus, ecrits) in sorted(disques.items()):
            avant = self._disks.get(nom)
            device = nom if len(disques) > 1 else ""
            if avant is None or dt <= 0:
                res.append(metric(f"io:{nom}", "io", "IO", None, device=device))
                continue
            occupe = max(0.0, min(100.0, (ticks - avant[0]) / (dt * 10.0)))
            debit = max(0, (lus - avant[1]) + (ecrits - avant[2])) * SECTOR / dt
            res.append(
                metric(
                    f"io:{nom}",
                    "io",
                    "IO",
                    occupe,
                    text=fmt_rate(debit),
                    device=device,
                    rate=debit,
                )
            )
        self._disks = disques
        return res

    def _network(self, dt):
        """L'interface de la route par défaut : value est le plus grand des
        deux débits, plafonné par la vitesse du lien, sinon par le pic
        observé qui décroît de PEAK_DECAY par seconde ; « rx » et « tx »
        portent les deux débits. Rien sans route par défaut."""
        iface = default_route_iface(self.proc)
        if iface is None:
            self._iface, self._net = None, None
            return []
        cur = read_net_dev(self.proc).get(iface)
        avant = self._net if iface == self._iface else None
        self._iface, self._net = iface, cur
        if cur is None or avant is None or dt <= 0:
            return [metric("net", "net", "NET", None, unit="B/s", device=iface)]
        rx = max(0, cur[0] - avant[0]) / dt
        tx = max(0, cur[1] - avant[1]) / dt
        valeur = max(rx, tx)
        plafond = link_speed(iface, self.sys)
        if plafond is None:
            self._peak = max(valeur, PEAK_FLOOR, self._peak * (PEAK_DECAY**dt))
            plafond = self._peak
        return [
            metric(
                "net",
                "net",
                "NET",
                valeur,
                0,
                plafond,
                "B/s",
                text=fmt_rate(rx + tx),
                device=iface,
                rx=rx,
                tx=tx,
            )
        ]


# ------------------------------------------------------------------ #
# Les pages de détail


def _short(texte):
    """Un libellé de ligne de détail : `texte` réduit à LABEL_MAX
    caractères, « Package id 0 » devenant « Pkg 0 », sans « _ » ni « - »
    pendant en fin de coupe (« iwlwifi_1 » donne « iwlwifi »)."""
    texte = re.sub(r"^Package id\s*", "Pkg ", (texte or "").strip())
    texte = re.sub(r"_(temp|thermal)$", "", texte)
    return texte[:LABEL_MAX].strip().rstrip("_-")


def parse_swaps(texte):
    """[(chemin, taille, utilisé)] en octets du contenu de /proc/swaps,
    l'en-tête sauté ; « \\040 » dans un chemin redevient une espace."""
    res = []
    for ligne in (texte or "").splitlines()[1:]:
        champs = ligne.split()
        if len(champs) < 4 or not (champs[2].isdigit() and champs[3].isdigit()):
            continue
        chemin = champs[0].replace("\\040", " ")
        res.append((chemin, int(champs[2]) * 1024, int(champs[3]) * 1024))
    return res


def zram_devices(sys="/sys"):
    """Les périphériques zram configurés de /sys/block : [{name, disksize,
    orig, compressed, ram, algorithm}] en octets, d'après disksize et les
    trois premiers champs de mm_stat (données stockées, leur taille
    compressée, la RAM réellement prise). algorithm est l'entrée entre
    crochets de comp_algorithm. Un zram de taille nulle n'est pas
    configuré et n'apparaît pas."""
    base = os.path.join(sys, "block")
    try:
        noms = sorted(n for n in os.listdir(base) if re.match(r"^zram\d+$", n))
    except OSError:
        return []
    res = []
    for nom in noms:
        dossier = os.path.join(base, nom)
        taille = _int(os.path.join(dossier, "disksize"))
        if not taille:
            continue
        champs = (_read(os.path.join(dossier, "mm_stat")) or "").split()
        valeurs = [int(c) if c.isdigit() else None for c in champs[:3]]
        valeurs += [None] * (3 - len(valeurs))
        algo = _read(os.path.join(dossier, "comp_algorithm")) or ""
        m = re.search(r"\[([^\]]+)\]", algo)
        res.append(
            {
                "name": nom,
                "disksize": taille,
                "orig": valeurs[0],
                "compressed": valeurs[1],
                "ram": valeurs[2],
                "algorithm": m.group(1) if m else algo.strip(),
            }
        )
    return res


def parse_nvidia_apps(text):
    """[(pid, nom, octets)] des lignes de NVIDIA_APPS (mémoire en Mio) ;
    une ligne sans pid ou à la mémoire « [N/A] » est sautée."""
    res = []
    for ligne in (text or "").splitlines():
        champs = [c.strip() for c in ligne.split(",")]
        if len(champs) < 3 or not champs[0].isdigit():
            continue
        memoire = _float(champs[2])
        if memoire is None:
            continue
        res.append((int(champs[0]), champs[1], int(memoire * 1024 * 1024)))
    return res


class Details:
    """Les lignes des pages de détail, une métrique par ligne, dans la
    forme de metric() : chaque ligne a un « id » stable, un « label »
    court (LABEL_MAX), « device » quand il sert, et value/low/high/unit
    pour que level() et fraction() la colorent et la remplissent.

    L'objet garde, d'un read() à l'autre, le temps processeur de chaque
    processus : le pourcentage processeur est la différence avec le
    read() précédent de CET objet, sur l'horloge `clock`. `proc` et `sys`
    sont les racines lues, `run(argv, timeout)` et `which(nom)` servent à
    nvidia-smi, `repo_root` aux disques. read() sans `commands` ne lit
    que /proc et /sys ; avec, il peut lancer une commande
    (needs_command())."""

    def __init__(
        self,
        proc="/proc",
        sys="/sys",
        clock=time.monotonic,
        run=None,
        which=shutil.which,
        repo_root=".",
    ):
        self.proc = proc
        self.sys = sys
        self.clock = clock
        self.run = run
        self.which = which
        self.repo_root = repo_root
        self._ticks = {}
        self._t = None
        try:
            self._hz = os.sysconf("SC_CLK_TCK")
        except (AttributeError, ValueError, OSError):
            self._hz = 100
        try:
            self._page = os.sysconf("SC_PAGE_SIZE")
        except (AttributeError, ValueError, OSError):
            self._page = 4096

    def sorts(self, kind):
        """Les clés de tri que la page de `kind` peut offrir."""
        return ("cpu", "mem") if kind in ("cpu", "ram") else ()

    def needs_command(self, kind):
        """Vrai quand read(kind, commands=True) peut ajouter des lignes
        qu'une commande donne : les processus d'une carte NVIDIA, par
        nvidia-smi. L'appelant fait alors cette lecture hors de son fil
        principal."""
        return kind in ("gpu", "gpu_mem") and self.which(NVIDIA_APPS[0]) is not None

    def read(self, kind, sort=None, commands=False):
        """Les lignes de la page de `kind`, [] pour une famille inconnue.
        `sort` (« cpu » ou « mem ») remplace le tri par défaut des
        processus. Une entrée disparue ou illisible est sautée, sans
        erreur."""
        if kind in ("cpu_temp", "gpu_temp"):
            return self._temperatures()
        if kind == "swap":
            return self._swaps()
        if kind in ("cpu", "ram"):
            if sort not in ("cpu", "mem"):
                sort = "cpu" if kind == "cpu" else "mem"
            return self._processes(sort)
        if kind in ("gpu", "gpu_mem"):
            return self._gpu(commands)
        if kind == "disk":
            return self._disks()
        return []

    def _temperatures(self):
        """Toutes les températures, la plus chaude d'abord : les capteurs
        hwmon, puis les zones thermiques non factices. Une zone dont le
        type est le nom d'une puce hwmon (le noyau y change « - » en
        « _ ») et la valeur à TEMP_SAME près l'une des siennes est le
        même capteur, montré une fois (acpitz, pch_*) : les deux fichiers
        ne se lisent pas au même instant. Les zones PKG_ZONE sont sautées
        quand coretemp donne ses capteurs « Package id ». La limite est
        celle du capteur, sinon TEMP_CRIT_DEFAULT."""
        lignes = []
        vus = {}
        paquets = False
        for c in hwmon_sensors(self.sys):
            vus.setdefault(c["chip"], []).append(c["input"])
            if c["chip"] == "coretemp" and c["label"].startswith("Package id"):
                paquets = True
            lignes.append(
                metric(
                    "temp:" + c["sensor"],
                    "temp",
                    _short(c["label"] or c["chip"]),
                    c["input"],
                    0,
                    c["crit"] or TEMP_CRIT_DEFAULT,
                    "°C",
                    device=c["chip"],
                )
            )
        for z in thermal_zones(self.sys):
            if paquets and z["type"] == PKG_ZONE:
                continue
            pareils = vus.get(z["type"].replace("-", "_"), ())
            if any(abs(z["input"] - v) <= TEMP_SAME for v in pareils):
                continue
            lignes.append(
                metric(
                    "temp:" + z["sensor"],
                    "temp",
                    _short(z["type"]),
                    z["input"],
                    0,
                    z["crit"] or TEMP_CRIT_DEFAULT,
                    "°C",
                    device=z["type"],
                )
            )
        lignes.sort(key=lambda m: -m["value"])
        return lignes

    def _swaps(self):
        """Une ligne par entrée de /proc/swaps, utilisé sur taille, puis
        une par zram configuré : value les données stockées, high sa
        taille, « ram » la mémoire qu'il prend réellement, « compressed »,
        « ratio » (stocké / compressé) et « algorithm ». Un zram servant
        de swap n'a qu'une ligne, la sienne, qui porte aussi « swap_used »
        et « swap_size »."""
        zrams = {z["name"]: z for z in zram_devices(self.sys)}
        swaps = {}
        lignes = []
        for chemin, taille, utilise in parse_swaps(
            _read(os.path.join(self.proc, "swaps"))
        ):
            nom = os.path.basename(chemin)
            if nom in zrams and chemin.startswith("/dev/"):
                swaps[nom] = (taille, utilise)
                continue
            lignes.append(
                metric(
                    "swap:" + chemin,
                    "swap",
                    "ZRAM" if nom.startswith("zram") else "SWAP",
                    utilise,
                    0,
                    taille,
                    "B",
                    device=nom,
                )
            )
        for nom, z in zrams.items():
            orig, comp = z["orig"], z["compressed"]
            taille, utilise = swaps.get(nom, (None, None))
            lignes.append(
                metric(
                    "zram:" + nom,
                    "swap",
                    "ZRAM",
                    orig,
                    0,
                    z["disksize"],
                    "B",
                    text=fmt_bytes(orig),
                    device=nom,
                    compressed=comp,
                    ram=z["ram"],
                    ratio=orig / comp if orig is not None and comp else None,
                    algorithm=z["algorithm"],
                    swap_used=utilise,
                    swap_size=taille,
                )
            )
        return lignes

    def _proc_rows(self):
        """{pid: (nom, ticks utime+stime, starttime, rss)} des processus
        sous `proc`, fils du noyau (PF_KTHREAD ou sans RSS) et zombies
        écartés."""
        lignes = {}
        for pid in _pids(self.proc):
            base = os.path.join(self.proc, str(pid))
            texte = _read(os.path.join(base, "stat"))
            nom = proc_comm(texte)
            if nom is None:
                continue
            champs = texte[texte.rfind(")") + 1 :].split()
            try:
                etat, flags = champs[0], int(champs[6])
                ticks = int(champs[11]) + int(champs[12])
                debut = int(champs[19])
                rss = int((_read(os.path.join(base, "statm")) or "").split()[1])
            except (ValueError, IndexError):
                continue
            if etat == "Z" or flags & PF_KTHREAD or rss <= 0:
                continue
            lignes[pid] = (nom, ticks, debut, rss * self._page)
        return lignes

    def _processes(self, sort):
        """Les PROCESS_TOP processus de tous les comptes (stat et statm se
        lisent sans privilège), triés par processeur (« cpu ») ou par
        mémoire résidente (« mem »). Le pourcentage processeur est le
        temps utime + stime écoulé depuis le read() précédent, sur
        SC_CLK_TCK, rapporté au temps écoulé : 100 vaut un cœur plein, la
        jauge s'arrête là. Un pid réutilisé (starttime changé) repart de
        rien. Au premier read(), cpu vaut None partout et le tri par
        processeur suit la mémoire. Une ligne « cpu » montre son
        pourcentage, une ligne « mem » ses octets sur MemTotal ; toutes
        portent pid, cpu et rss."""
        maintenant = self.clock()
        dt = maintenant - self._t if self._t is not None else 0
        lignes = self._proc_rows()
        avant = self._ticks
        self._ticks = {pid: (t, d) for pid, (_n, t, d, _r) in lignes.items()}
        self._t = maintenant
        ram = memory_used(read_meminfo(self.proc))
        total = ram[0] if ram else 0
        rangs = []
        for pid, (nom, ticks, debut, rss) in lignes.items():
            cpu = None
            prec = avant.get(pid)
            if prec is not None and prec[1] == debut and dt > 0:
                cpu = max(0.0, 100.0 * (ticks - prec[0]) / self._hz / dt)
            rangs.append((pid, nom, cpu, rss))
        if sort == "cpu" and any(r[2] is not None for r in rangs):
            rangs.sort(key=lambda r: (-(r[2] or 0.0), -r[3], r[0]))
        else:
            rangs.sort(key=lambda r: (-r[3], r[0]))
        res = []
        for pid, nom, cpu, rss in rangs[:PROCESS_TOP]:
            commun = {"device": nom, "pid": pid, "cpu": cpu, "rss": rss}
            if sort == "cpu":
                res.append(metric(f"pid:{pid}", "process", _short(nom), cpu, **commun))
            else:
                res.append(
                    metric(
                        f"pid:{pid}",
                        "process",
                        _short(nom),
                        rss,
                        0,
                        total,
                        "B",
                        text=fmt_bytes(rss),
                        **commun,
                    )
                )
        return res

    def _gpu(self, commands):
        """Les processus qui tiennent la carte graphique, la mémoire de
        leurs clients DRM additionnée (gpu_clients()), la plus grosse
        d'abord, PROCESS_TOP au plus ; un processus sans mémoire est
        sauté. device est le pilote. high est MemTotal : la part de la
        mémoire du poste, celle qu'une carte intégrée partage. Avec
        `commands` et nvidia-smi présent, les processus de NVIDIA_APPS
        s'ajoutent (pilote « nvidia »), sauf un pid déjà compté."""
        par_pid = {}
        for c in gpu_clients(self.proc):
            entree = par_pid.setdefault(c["pid"], [c["comm"], c["driver"], 0])
            entree[2] += c["memory"]
        if commands and self.which(NVIDIA_APPS[0]) is not None:
            code, sortie = (self.run or _run)(NVIDIA_APPS, NVIDIA_TIMEOUT)
            if code == 0:
                for pid, nom, octets in parse_nvidia_apps(sortie):
                    if pid not in par_pid:
                        nom = os.path.basename(nom) or str(pid)
                        par_pid[pid] = [nom, "nvidia", octets]
        ram = memory_used(read_meminfo(self.proc))
        total = ram[0] if ram else 0
        rangs = sorted(
            ((pid, *v) for pid, v in par_pid.items() if v[2] > 0),
            key=lambda r: (-r[3], r[0]),
        )
        return [
            metric(
                f"pid:{pid}",
                "process",
                _short(nom),
                octets,
                0,
                total,
                "B",
                text=fmt_bytes(octets),
                device=pilote,
                pid=pid,
                cpu=None,
                rss=octets,
            )
            for pid, nom, pilote, octets in rangs[:PROCESS_TOP]
        ]

    def _disks(self):
        """Chaque système de fichiers réel monté, un par appareil, comme
        les jauges « disk » du Sampler, utilisé sur taille ; label est le
        dernier élément du point de montage, device le point entier."""
        parts = system_diagnostic.partitions(
            self.repo_root, os.path.join(self.proc, "mounts")
        )
        return [
            metric(
                f"disk:{p['mountpoint']}",
                "disk",
                _short(os.path.basename(p["mountpoint"]) or "/"),
                p["used"],
                0,
                p["total"],
                "B",
                device=p["mountpoint"],
            )
            for p in parts
        ]
