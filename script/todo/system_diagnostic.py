#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les faits d'un poste : identité, matériel, disques, charge, ERPLibre.

Lecture seule, jamais sudo : tout vient de /proc, de /etc/os-release et de
commandes qu'un utilisateur lance sans privilège (hostnamectl, lscpu,
lspci, lsblk). Une commande absente ou muette rend None, et la valeur
correspondante manque : l'appelant dit « indisponible » au lieu d'afficher
une ligne vide ou de lever.

Ce module ne rend que des FAITS — des nombres, des chaînes lues —, jamais
une phrase : la mise en forme et la langue appartiennent au menu.

Les commandes sont lancées sous LC_ALL=C : lscpu et hostnamectl traduisent
leurs libellés, et ce sont ces libellés qu'on lit.

Deux contrôles de sécurité, en lecture seule eux aussi (`securite`) : les
mises à jour de sécurité en attente, comptées par la SIMULATION d'apt
(`apt-get -s`, sans verrou ni root), et le redémarrage requis, lu dans
`/var/run/reboot-required` (Debian, Ubuntu) ou déduit des noyaux installés
sous `/lib/modules`.
"""

import json
import os
import platform
import re
import shutil
import subprocess
import threading

# Les systèmes de fichiers qui portent des données ; les autres entrées de
# /proc/mounts (proc, tmpfs, cgroup, overlay…) ne sont pas des disques.
FS_DISQUES = {
    "ext2",
    "ext3",
    "ext4",
    "xfs",
    "btrfs",
    "zfs",
    "f2fs",
    "vfat",
    "exfat",
    "ntfs",
    "ntfs3",
    "fuseblk",
    "reiserfs",
    "jfs",
}


def commande(args, timeout=5, codes_ok=(0,)):
    """La sortie de `args`, ou None si la commande manque, ou sort sur un
    code hors de `codes_ok`."""
    if shutil.which(args[0]) is None:
        return None
    try:
        res = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return res.stdout if res.returncode in codes_ok else None


def lire(chemin):
    """Le contenu d'un fichier texte, ou None."""
    try:
        with open(chemin, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def os_release(chemin="/etc/os-release"):
    """{CLÉ: valeur} de /etc/os-release."""
    valeurs = {}
    for ligne in (lire(chemin) or "").splitlines():
        cle, egal, valeur = ligne.partition("=")
        if egal:
            valeurs[cle.strip()] = valeur.strip().strip('"')
    return valeurs


def identite():
    """Nom, système, noyau, architecture, virtualisation, matériel.

    hostnamectl en JSON d'abord ; à défaut, /etc/os-release et uname, qui
    ne disent rien du matériel."""
    brut = commande(["hostnamectl", "--json=short"])
    donnees = {}
    if brut:
        try:
            donnees = json.loads(brut)
        except ValueError:
            donnees = {}
    osr = os_release()
    # Le fabricant et le modèle se lisent tels quels dans /sys, sans
    # privilège ; hostnamectl remplace leurs parenthèses par des soulignés.
    dmi = "/sys/class/dmi/id"
    fabricant = (lire(f"{dmi}/sys_vendor") or "").strip()
    modele = (lire(f"{dmi}/product_name") or "").strip()
    virtualisation = donnees.get("Virtualization")
    if not virtualisation:
        # « none » sur une machine physique : c'est une réponse, pas un
        # manque, que systemd-detect-virt donne pourtant avec le code 1.
        virtualisation = (
            commande(["systemd-detect-virt"], codes_ok=(0, 1)) or ""
        ).strip()
    return {
        "hostname": donnees.get("StaticHostname")
        or donnees.get("Hostname")
        or platform.node()
        or None,
        "os": donnees.get("OperatingSystemPrettyName") or osr.get("PRETTY_NAME"),
        "kernel": " ".join(
            x
            for x in (
                donnees.get("KernelName") or platform.system(),
                donnees.get("KernelRelease") or platform.release(),
            )
            if x
        )
        or None,
        "architecture": platform.machine() or None,
        "chassis": donnees.get("Chassis"),
        "virtualization": virtualisation or None,
        "vendor": fabricant or donnees.get("HardwareVendor"),
        "model": modele or donnees.get("HardwareModel"),
    }


def processeur():
    """Modèle, cœurs logiques et physiques (ou None pour ce qu'on ignore)."""
    champs = {}
    brut = commande(["lscpu", "--json"])
    if brut:
        try:
            for entree in json.loads(brut).get("lscpu", []):
                champs[entree["field"].rstrip(":").strip()] = entree["data"]
        except (ValueError, KeyError, AttributeError):
            champs = {}
    modele = champs.get("Model name")
    if not modele:
        for ligne in (lire("/proc/cpuinfo") or "").splitlines():
            if ligne.startswith("model name"):
                modele = ligne.partition(":")[2].strip()
                break
    physiques = None
    try:
        physiques = int(champs["Core(s) per socket"]) * int(champs.get("Socket(s)", 1))
    except (KeyError, ValueError):
        pass
    return {
        "model": modele or None,
        "logical": os.cpu_count(),
        "physical": physiques,
    }


def memoire(chemin="/proc/meminfo"):
    """Octets : total, disponible, swap total, swap libre."""
    kio = {}
    for ligne in (lire(chemin) or "").splitlines():
        cle, _, reste = ligne.partition(":")
        morceaux = reste.split()
        if morceaux and morceaux[0].isdigit():
            kio[cle] = int(morceaux[0]) * 1024
    return {
        "total": kio.get("MemTotal"),
        "available": kio.get("MemAvailable"),
        "swap_total": kio.get("SwapTotal"),
        "swap_free": kio.get("SwapFree"),
    }


def cartes_graphiques():
    """Les lignes lspci des contrôleurs d'affichage ; None sans lspci."""
    brut = commande(["lspci"])
    if brut is None:
        return None
    return [
        ligne.split(": ", 1)[-1]
        for ligne in brut.splitlines()
        if any(m in ligne for m in ("VGA", "3D controller", "Display controller"))
    ]


def desechapper(texte):
    """« /mnt/a\\040b » -> « /mnt/a b » : /proc/mounts et mountinfo écrivent
    en octal l'espace, la tabulation, le saut de ligne et la barre oblique
    inverse d'un point de montage."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), texte)


def partitions(racine=".", chemin_mounts="/proc/mounts"):
    """Les systèmes de fichiers de données, un par appareil, avec leur
    espace, celui de `racine` marqué.

    Un même appareil monté en plusieurs points — sous-volumes btrfs, bind
    mounts — est UNE ligne, ses autres points dans « autres » : additionner
    les lignes ne compte alors chaque disque qu'une fois. Un point monté
    deux fois garde la dernière ligne, celle qui recouvre l'autre. Un
    fichier monté (/etc/hosts dans un conteneur) n'est pas un disque.

    Le dépôt est cherché parmi TOUS les montages : sur NFS, virtiofs ou
    l'overlay d'un conteneur, absents de FS_DISQUES, son système de
    fichiers est ajouté plutôt que d'en marquer un parent."""
    racine = os.path.realpath(racine)
    montes = {}
    for ligne in (lire(chemin_mounts) or "").splitlines():
        champs = ligne.split()
        if len(champs) < 3:
            continue
        montes[desechapper(champs[1])] = (champs[0], champs[2])
    contenants = [
        p for p in montes if racine == p or racine.startswith(p.rstrip("/") + "/")
    ]
    point_depot = max(contenants, key=len) if contenants else None
    par_appareil = {}
    for point in sorted(montes):
        appareil, fstype = montes[point]
        if fstype not in FS_DISQUES and point != point_depot:
            continue
        if not os.path.isdir(point):
            continue
        try:
            usage = shutil.disk_usage(point)
        except OSError:
            continue
        entree = par_appareil.get(appareil)
        if entree is None:
            entree = par_appareil[appareil] = {
                "device": appareil,
                "mountpoint": point,
                "others": [],
                "fstype": fstype,
                "total": usage.total,
                "used": usage.used,
                "free": usage.free,
                "repo": False,
            }
        else:
            entree["others"].append(point)
        if point == point_depot:
            entree["repo"] = True
    return sorted(par_appareil.values(), key=lambda p: p["mountpoint"])


def charge():
    """Charge sur 1, 5 et 15 minutes, et secondes depuis le démarrage."""
    moyennes = (lire("/proc/loadavg") or "").split()[:3]
    uptime = (lire("/proc/uptime") or "").split()[:1]
    try:
        moyennes = [float(x) for x in moyennes]
    except ValueError:
        moyennes = []
    try:
        secondes = float(uptime[0]) if uptime else None
    except ValueError:
        secondes = None
    return {"load": moyennes or None, "uptime": secondes}


def erplibre(racine="."):
    """Versions déclarées par le checkout, et les venvs présents."""

    def version(nom):
        texte = lire(os.path.join(racine, nom))
        return texte.strip() if texte else None

    try:
        venvs = sorted(
            n
            for n in os.listdir(racine)
            if n.startswith(".venv.") and os.path.isdir(os.path.join(racine, n))
        )
    except OSError:
        venvs = []
    actif = version(".erplibre-version")
    return {
        "erplibre": version(".erplibre-semver-version"),
        "odoo": version(".odoo-version"),
        "python": version(".python-odoo-version"),
        "active_venv": f".venv.{actif}" if actif else None,
        "venvs": venvs,
    }


# Le délai de chaque lecture de surveillance, en secondes.
DELAI_LECTURE = 5


def avec_delai(lecture, delai=DELAI_LECTURE):
    """Le résultat de `lecture()`, ou None si elle lève ou dépasse `delai`.

    La lecture tourne dans un fil démon : un délai dépassé abandonne son
    résultat sans bloquer l'appelant, et le fil ne retient pas la sortie du
    programme."""
    boite = []

    def courir():
        try:
            boite.append(lecture())
        except Exception:  # noqa: BLE001 - toute panne se lit « inconnu »
            pass

    fil = threading.Thread(target=courir, daemon=True)
    fil.start()
    fil.join(delai)
    return boite[0] if boite else None


def _borner(lancer):
    """Un `subprocess.run` dont le délai ne dépasse jamais DELAI_LECTURE."""

    def borne(cmd, **kw):
        kw["timeout"] = min(kw.get("timeout") or DELAI_LECTURE, DELAI_LECTURE)
        return lancer(cmd, **kw)

    return borne


def processus_proche_limite(lister=None, uid=None):
    """{nom, pourcentage} du processus du compte le plus proche de sa
    limite de descripteurs, ou None s'il n'y en a pas de lisible ou si la
    lecture échoue. `uid` vaut par défaut celui du compte courant.

    Les modules de lecture s'importent à l'appel : system_cpu importe
    system_diagnostic, et un import en tête fermerait le cycle."""

    def lire():
        from script.todo import system_fd

        nonlocal lister
        lister = lister or system_fd.lister
        liste = lister(uid=os.getuid() if uid is None else uid)["processus"]
        for p in liste:
            if p["pourcentage"] is not None:
                return {"nom": p["nom"], "pourcentage": p["pourcentage"]}
        return None

    return avec_delai(lire)


def plantages_7_jours(lister=None, lancer=subprocess.run):
    """Le nombre de plantages des 7 derniers jours, ou None si coredumpctl
    manque ou échoue."""

    def lire():
        from script.todo import system_crash

        liste = (lister or system_crash.lister)("-7d", lancer=_borner(lancer))
        return None if liste is None else len(liste)

    return avec_delai(lire)


def journal_persistant(etat_persistance=None, persistant=None, lancer=subprocess.run):
    """Vrai si le journal survit au redémarrage, faux s'il est volatil, None
    si son état ne se lit pas."""

    def lire():
        from script.todo import system_journal

        etat = (etat_persistance or system_journal.etat_persistance)(
            lancer=_borner(lancer)
        )
        return (persistant or system_journal.persistant)(etat)

    return avec_delai(lire)


def surveillance(lire_etat=None, lancer=subprocess.run):
    """{installee, active, perimee} de la surveillance en arrière-plan, ou
    None si son état ne se lit pas. installee et perimee sont
    system_watch_service.installe et perimee, les définitions que partagent
    le menu, le Bilan de santé et la question d'ouverture ; active : le
    minuteur répond « active ».

    L'état vient de system_watch_service.etat (`lire_etat`), ses commandes
    bornées à DELAI_LECTURE s chacune, la lecture entière aussi."""

    def lire():
        from script.todo import system_watch_service

        etat = (lire_etat or system_watch_service.etat)(lancer=_borner(lancer))
        return {
            "installee": system_watch_service.installe(etat),
            "active": bool(etat["actif"]),
            "perimee": system_watch_service.perimee(etat),
        }

    return avec_delai(lire)


# Ce que Debian et Ubuntu posent quand un paquet installé demande un
# redémarrage, avec la liste de ces paquets à côté.
FICHIER_REDEMARRAGE = "/var/run/reboot-required"
DOSSIER_MODULES = "/lib/modules"
# `apt-get -s upgrade` lit les index sans rien télécharger ; sur un poste
# lent, la résolution prend quelques secondes.
DELAI_APT = 60


def mises_a_jour_securite():
    """Le nombre de paquets que `apt-get upgrade` installerait depuis une
    archive de sécurité, ou None sans apt-get ou si la simulation échoue.

    `-s` simule sans root ; `Debug::NoLocking` n'attend pas le verrou
    d'une installation en cours. Une ligne `Inst` porte, entre
    parenthèses après le nom du paquet, la version candidate et les
    archives d'où elle vient (`Debian-Security`, `jammy-security`…) : on
    compte celles dont cette partie nomme une archive de sécurité, jamais
    le nom du paquet (`libapache2-mod-security2` d'une archive ordinaire
    ne compte pas). Les index sont ceux de la dernière `apt update` : un
    poste qui ne les rafraîchit plus sous-estime."""
    sortie = commande(
        ["apt-get", "-s", "-o", "Debug::NoLocking=1", "upgrade"],
        timeout=DELAI_APT,
    )
    if sortie is None:
        return None
    return sum(
        1
        for ligne in sortie.splitlines()
        if ligne.startswith("Inst ") and "security" in ligne.partition("(")[2].lower()
    )


def cle_version(texte):
    """Clé de tri d'une version de noyau, comme `sort -V` : les nombres
    comparés en nombres, le reste en texte."""
    return [
        (0, int(morceau)) if morceau.isdigit() else (1, morceau)
        for morceau in re.findall(r"\d+|[^\d.+~-]+", texte)
    ]


# Le début numérique d'une version de noyau (`6.8.0-45`, `6.6.31`) ; ce
# qui suit est sa variante (`-generic`, `-rt-amd64`, `+rpt-rpi-2712`).
RE_VERSION_NOYAU = re.compile(r"\d+(?:\.\d+)*(?:-\d+)*")


def variante_noyau(version):
    """Ce qui suit le début numérique de `version` : `-generic` pour
    `6.8.0-45-generic`, `+rpt-rpi-v8` pour `6.6.31+rpt-rpi-v8`, "" pour
    `6.6.1`."""
    debut = RE_VERSION_NOYAU.match(version)
    return version[debut.end() :] if debut else version


def redemarrage(
    fichier=FICHIER_REDEMARRAGE, dossier_modules=DOSSIER_MODULES, noyau=None
):
    """Le redémarrage requis : {"required": True, False ou None,
    "packages": [...], "running": noyau en marche, "newest": noyau le plus
    récent installé, "container": bool}.

    Le fichier de Debian et Ubuntu décide d'abord, avec ses paquets
    (`<fichier>.pkgs`). Sans lui, un noyau installé plus récent que celui
    qui tourne, ou les modules du noyau en marche retirés par une mise à
    jour, le demandent aussi. Seuls se comparent les noyaux de la variante
    de celui qui tourne : `-lowlatency` à côté de `-generic`, ou
    `+rpt-rpi-v8` à côté de `+rpt-rpi-2712`, ne sont pas « plus récents ».
    Un conteneur n'a pas de noyau à lui : son
    redémarrage se décide sur l'hôte, et la réponse vaut None, comme
    quand `/lib/modules` est illisible."""
    noyau = noyau or platform.release()
    resultat = {
        "required": False,
        "packages": [],
        "running": noyau or None,
        "newest": None,
        "container": False,
    }
    if os.path.exists(fichier):
        paquets = (lire(fichier + ".pkgs") or "").split()
        resultat["required"] = True
        resultat["packages"] = sorted(set(paquets))
        return resultat
    conteneur = commande(["systemd-detect-virt", "--container"], codes_ok=(0, 1))
    if conteneur and conteneur.strip() not in ("", "none"):
        resultat["container"] = True
        resultat["required"] = None
        return resultat
    try:
        installes = [
            nom
            for nom in os.listdir(dossier_modules)
            if os.path.isdir(os.path.join(dossier_modules, nom))
        ]
    except OSError:
        installes = []
    if not installes or not noyau:
        resultat["required"] = None
        return resultat
    variante = variante_noyau(noyau)
    meme_variante = [nom for nom in installes if variante_noyau(nom) == variante]
    if meme_variante:
        resultat["newest"] = max(meme_variante, key=cle_version)
    resultat["required"] = noyau not in installes or (
        resultat["newest"] is not None
        and cle_version(resultat["newest"]) > cle_version(noyau)
    )
    return resultat


def securite():
    """Les deux contrôles de sécurité : mises à jour en attente et
    redémarrage requis."""
    return {
        "security_updates": mises_a_jour_securite(),
        "reboot": redemarrage(),
    }


def collecter(racine=".", lecteurs=None):
    """Tout le diagnostic, section par section.

    `lecteurs` remplace les quatre lectures de surveillance par des
    fonctions sans argument, sous les clés fd_proche, crashes_7j,
    journal_persistant et surveillance."""
    lecteurs = lecteurs or {}
    return {
        "identity": identite(),
        "cpu": processeur(),
        "memory": memoire(),
        "gpu": cartes_graphiques(),
        "partitions": partitions(racine),
        "load": charge(),
        "erplibre": erplibre(racine),
        "fd_proche": lecteurs.get("fd_proche", processus_proche_limite)(),
        "crashes_7j": lecteurs.get("crashes_7j", plantages_7_jours)(),
        "journal_persistant": lecteurs.get("journal_persistant", journal_persistant)(),
        "surveillance": lecteurs.get("surveillance", surveillance)(),
        "security": securite(),
    }
