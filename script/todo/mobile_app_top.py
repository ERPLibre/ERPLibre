#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le classement des applications d'un téléphone Android par mémoire vive et
par processeur, lu par adb.

La mémoire vient de `dumpsys meminfo`, sa section « Total PSS by process »,
sinon « Total RSS by process » : selon la version, Android imprime l'une,
l'autre ou les deux, en `123,456K: <processus> (pid 1234 / activities)` ou
en `123456 kB: …` ; les deux formes sont lues sur toute version. Le PSS partage chaque
page commune entre les processus qui la portent, le RSS la compte entière
dans chacun : la somme du PSS approche la mémoire réellement prise, celle
du RSS la dépasse. Le PSS passe donc d'abord quand les deux sections
existent. « Total RAM » et « Used RAM » se lisent dans la même sortie.

Le processeur vient d'une seule itération de `top -b -n 1` (toybox, Android
7 et suivants), aux colonnes imposées par `-o` : un instantané, en pour cent
d'un cœur, la ligne `800%cpu` disant la capacité de tout le téléphone.
Quand top refuse ces options, ou ne rend aucune ligne de processus,
`dumpsys cpuinfo` sert de repli : la moyenne de la dernière fenêtre de mesure
d'Android, et non un instantané.

Chaque processus se replie sur son paquet : `com.exemple.app:remote` compte
pour `com.exemple.app`. Un processus natif (`surfaceflinger`, `system`)
garde son nom.

`dumpsys meminfo` fait relever à system_server le PSS de chaque processus en
parcourant ses `/proc/<pid>/smaps` : c'est la part coûteuse d'une lecture,
pour le téléphone. top ne lit que `/proc/<pid>/stat`. top passe donc avant
meminfo, pour que ce parcours ne paraisse pas dans l'instantané du
processeur, et `read` mesure la durée de chacune des deux lectures.

Les fonctions `parse_*` et `by_package` travaillent sur des chaînes, sans
I/O ; `read` passe par mobile_adb et son exécuteur injectable. Aucune phrase
affichée : mobile_menu traduit.
"""

import dataclasses
import re
import time

from script.todo import mobile_adb

#: Le nombre de lignes de chaque classement affiché.
TOP_N = 15

TOP_ARGS = ["shell", "top", "-b", "-n", "1", "-o", "PID,USER,%CPU,%MEM,RES,NAME"]
CPUINFO_ARGS = ["shell", "dumpsys", "cpuinfo"]
MEMINFO_ARGS = ["shell", "dumpsys", "meminfo"]

#: dumpsys meminfo parcourt chaque processus : plus long que la valeur par
#: défaut de mobile_adb.lancer sur un téléphone chargé.
MEMINFO_TIMEOUT = 60

_RE_SECTION = re.compile(r"^Total (PSS|RSS) by process:$")
_RE_MEMOIRE = re.compile(r"^\s*([\d,]+)\s*(?:K|kB):\s+(.+?)\s+\(pid\s+(\d+)")
_RE_TOTAL_RAM = re.compile(r"^\s*Total RAM:\s+([\d,]+)\s*(?:K|kB)\b")
_RE_USED_RAM = re.compile(r"^\s*Used RAM:\s+([\d,]+)\s*(?:K|kB)\b")
_RE_CAPACITE = re.compile(r"^\s*(\d+)%cpu\b")
# « 12% 1234/com.exemple.app:remote: 8% user + 4% kernel » ; `+` marque un
# processus né pendant la fenêtre, `-` un processus mort. Le nom s'arrête
# au premier « : » suivi d'un blanc, un « : » collé faisant partie du nom.
_RE_CPUINFO = re.compile(r"^\s*[+-]?(\d+(?:\.\d+)?)%\s+(\d+)/(.+?):(?:\s|$)")


@dataclasses.dataclass
class Rang:
    """Une ligne d'un classement : le paquet (ou le processus natif), la
    valeur additionnée sur ses processus, kB ou %CPU, et leur nombre."""

    package: str
    value: float
    processes: int


@dataclasses.dataclass
class Lecture:
    """Une lecture des deux classements.

    `ram_kind` vaut "PSS", "RSS" ou None quand aucune section de meminfo ne
    s'est lue ; `cpu_source` vaut "top", "cpuinfo" ou None. Les totaux et la
    capacité valent None quand la sortie ne les donne pas ; `ram_sum_kb`
    additionne tous les processus lus, au-delà du classement. `ram_s` et
    `cpu_s` sont les durées des lectures, en secondes. `error` porte le
    dernier message d'adb d'une lecture qui n'a rien donné."""

    ram_kind: str = None
    ram: list = dataclasses.field(default_factory=list)
    total_ram_kb: int = None
    used_ram_kb: int = None
    ram_sum_kb: int = 0
    cpu_source: str = None
    cpu: list = dataclasses.field(default_factory=list)
    cpu_capacity: int = None
    cpu_s: float = 0.0
    ram_s: float = 0.0
    error: str = ""


def package_of(nom):
    """Le paquet d'un nom de processus : ce qui précède le premier « : »."""
    return nom.split(":", 1)[0].strip()


def _kb(texte):
    return int(texte.replace(",", ""))


def parse_meminfo(texte):
    """(genre, [(processus, pid, kB)]) lus dans `dumpsys meminfo`.

    Le genre vaut "PSS" quand sa section porte au moins une ligne, sinon
    "RSS", sinon None avec une liste vide. Une section finit à la première
    ligne qui n'est pas un processus (ligne vide, section suivante)."""
    sections = {}
    courante = None
    for ligne in (texte or "").splitlines():
        entete = _RE_SECTION.match(ligne.strip())
        if entete:
            courante = sections.setdefault(entete.group(1), [])
            continue
        if courante is None:
            continue
        trouve = _RE_MEMOIRE.match(ligne)
        if not trouve:
            courante = None
            continue
        courante.append((trouve.group(2), int(trouve.group(3)), _kb(trouve.group(1))))
    for genre in ("PSS", "RSS"):
        if sections.get(genre):
            return genre, sections[genre]
    return None, []


def parse_total_ram(texte):
    """(Total RAM, Used RAM) en kB lus dans `dumpsys meminfo`, chacun None
    quand sa ligne manque."""
    total = utilise = None
    for ligne in (texte or "").splitlines():
        trouve = _RE_TOTAL_RAM.match(ligne)
        if trouve and total is None:
            total = _kb(trouve.group(1))
        trouve = _RE_USED_RAM.match(ligne)
        if trouve and utilise is None:
            utilise = _kb(trouve.group(1))
    return total, utilise


def _entete_top(ligne):
    """Vrai pour la ligne d'en-tête de top. toybox encadre la colonne de tri
    de crochets, collés aux voisines (« USER[%CPU]%MEM »)."""
    mots = re.sub(r"[\[\]]", " ", ligne).split()
    return "PID" in mots and "%CPU" in mots


def parse_top(texte):
    """([(processus, pid, %CPU)], capacité) lus dans la sortie de TOP_ARGS ;
    la liste vaut None sans ligne d'en-tête, ce que rend un top qui refuse
    `-o` ou `-b`.

    Les colonnes suivent l'ordre de `-o` : PID, USER, %CPU, %MEM, RES puis
    NAME, le seul qui puisse porter des blancs. La capacité est celle de la
    ligne `800%cpu` (100 par cœur), None quand elle manque."""
    capacite = None
    lignes = None
    for ligne in (texte or "").splitlines():
        if lignes is None:
            trouve = _RE_CAPACITE.match(ligne)
            if trouve:
                capacite = int(trouve.group(1))
            elif _entete_top(ligne):
                lignes = []
            continue
        morceaux = ligne.split()
        if len(morceaux) < 6 or not morceaux[0].isdigit():
            continue
        try:
            cpu = float(morceaux[2])
        except ValueError:
            continue
        lignes.append((" ".join(morceaux[5:]), int(morceaux[0]), cpu))
    return lignes, capacite


def parse_cpuinfo(texte):
    """[(processus, pid, %CPU)] lus dans `dumpsys cpuinfo` ; la ligne TOTAL,
    sans pid, n'en fait pas partie."""
    lignes = []
    for ligne in (texte or "").splitlines():
        trouve = _RE_CPUINFO.match(ligne)
        if trouve:
            lignes.append(
                (trouve.group(3), int(trouve.group(2)), float(trouve.group(1)))
            )
    return lignes


def by_package(entrees, limite=TOP_N):
    """Les `limite` premiers Rang des `entrees` (processus, pid, valeur)
    repliées par paquet : la plus grande valeur d'abord, le nom départageant
    les égalités."""
    sommes = {}
    nombres = {}
    for nom, _pid, valeur in entrees:
        paquet = package_of(nom)
        if not paquet:
            continue
        sommes[paquet] = sommes.get(paquet, 0) + valeur
        nombres[paquet] = nombres.get(paquet, 0) + 1
    rangs = [Rang(p, sommes[p], nombres[p]) for p in sommes]
    rangs.sort(key=lambda r: (-r.value, r.package))
    return rangs[:limite]


def read(serial, adb="adb", run=None, horloge=None, limite=TOP_N):
    """Une Lecture de `serial` : top (ou dumpsys cpuinfo en repli), puis
    dumpsys meminfo. Un appareil qui refuse adb (débranché, non autorisé)
    rend des classements vides et le message d'adb dans `error`, sans
    lancer meminfo quand les deux lectures du processeur ont échoué ; un
    processus à 0 % ne figure pas au classement du processeur. La sortie
    d'erreur est lue avec la sortie standard : elle porte ce message, et ses
    lignes ne ressemblent à aucune ligne de processus.
    `horloge` (défaut time.monotonic) sert les tests."""
    horloge = horloge or time.monotonic
    lecture = Lecture()
    debut = horloge()
    code, sortie = mobile_adb.lancer(adb, ["-s", serial] + TOP_ARGS, run=run)
    shell_repond = code == 0
    lignes, capacite = parse_top(sortie) if code == 0 else (None, None)
    if lignes:
        lecture.cpu_source = "top"
        lecture.cpu_capacity = capacite
    else:
        code, sortie = mobile_adb.lancer(adb, ["-s", serial] + CPUINFO_ARGS, run=run)
        shell_repond = shell_repond or code == 0
        lignes = parse_cpuinfo(sortie) if code == 0 else []
        if lignes:
            lecture.cpu_source = "cpuinfo"
    lecture.cpu = by_package([e for e in lignes or [] if e[2] > 0], limite)
    lecture.cpu_s = horloge() - debut
    if not shell_repond:
        # Ni top ni dumpsys ne répondent : le shell de l'appareil ne répond
        # pas, meminfo n'y répondrait pas davantage. Un top qui répond sans
        # ligne de processus, suivi d'un cpuinfo en échec, laisse lire la RAM.
        lecture.error = sortie.strip()
        return lecture
    debut = horloge()
    code, sortie = mobile_adb.lancer(
        adb,
        ["-s", serial] + MEMINFO_ARGS,
        timeout=MEMINFO_TIMEOUT,
        run=run,
    )
    lecture.ram_s = horloge() - debut
    if code != 0:
        lecture.error = sortie.strip() or lecture.error
        return lecture
    genre, processus = parse_meminfo(sortie)
    lecture.ram_kind = genre
    lecture.ram = by_package(processus, limite)
    lecture.ram_sum_kb = sum(kb for _nom, _pid, kb in processus)
    lecture.total_ram_kb, lecture.used_ram_kb = parse_total_ram(sortie)
    return lecture
