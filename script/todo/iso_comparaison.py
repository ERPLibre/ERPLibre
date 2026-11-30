#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Ce que contient une ISO archiso, comparé à une autre : l'ISO ERPLibre
face à l'image officielle d'Arch Linux.

Trois niveaux, du plus large au plus fin :

- les paquets du live, lus dans /arch/pkglist.x86_64.txt ;
- les fichiers du support ISO 9660 (amorçage, noyau, image du live),
  avec leur taille, par « xorriso -find … -exec report_lba » ;
- les fichiers du système live qu'AUCUN paquet ne possède : la liste
  complète de l'image squashfs moins les fichiers que nomme la base
  pacman du live. Ce qui reste est ce que le profil archiso a posé, plus
  ce que les crochets des paquets ont généré. Comparer ces seuls fichiers
  écarte les dizaines de milliers qui ne diffèrent que par la version d'un
  paquet.

unsquashfs lit l'image squashfs DANS l'ISO, à son décalage (-o) : rien
n'est extrait sur disque. Sans unsquashfs sur l'hôte, il tourne dans
l'image de construction de l'ISO (container_build.IMAGE_REPO), qui le
porte ; sans l'un ni l'autre, le troisième niveau est absent et le dit.

Ce fichier rend des faits ; system_usb_menu les met en phrases.
"""

import os
import re
import shutil
import subprocess

from script.todo import system_usb as su

BLOC_ISO = 2048
CHEMIN_PKGLIST = "/arch/pkglist.x86_64.txt"
# L'image du live d'archiso : airootfs.sfs (squashfs) ou airootfs.erofs.
MOTIF_IMAGE_VIVANT = re.compile(r"^/arch/[^/]+/airootfs\.(sfs|erofs)$")
# Les fichiers de la base pacman du live. Le « -* » écarte
# ALPM_DB_VERSION, qui n'est pas un dossier de paquet.
MOTIF_BASE_PACMAN = "var/lib/pacman/local/*-*/files"
BASE_PACMAN = "/var/lib/pacman/local/"

# Ce qui change d'une construction à l'autre sans rien dire du contenu :
# le fichier qui porte l'UUID du volume, et le dossier des modules qui
# porte la version du noyau.
NORMALISATIONS_SUPPORT = (
    (re.compile(r"^/boot/[0-9-]+\.uuid$"), "/boot/*.uuid"),
)
NORMALISATIONS_VIVANT = (
    (re.compile(r"^/usr/lib/modules/[^/]+/"), "/usr/lib/modules/*/"),
)

_LIGNE_LBA = re.compile(
    r"^File data lba:\s*\d+\s*,\s*(\d+)\s*,\s*\d+\s*,\s*(\d+)\s*,\s*'(.*)'$"
)
_LIGNE_PVD = re.compile(r"^(Volume Id|Creation Time)\s*:\s*(.*?)\s*$")
# « -llc -UTC » : type et droits, propriétaire, taille (« majeur, mineur »
# pour un périphérique), date, heure, chemin (« -> cible » pour un lien).
_LIGNE_LLC = re.compile(
    r"^(\S)\S*\s+\S+\s+(\d+|\d+,\s*\d+)\s+\d{4}-\d\d-\d\d\s+\d\d:\d\d(?::\d\d)?\s(.+)$"
)

# Délais : la liste complète d'une image d'un Go prend une dizaine de
# secondes, davantage quand le moteur de conteneur démarre à froid.
DELAI_XORRISO = 120
DELAI_LISTE = 600
DELAI_BASE = 300


def lancer(argv, timeout, codes_ok=(0,)):
    """La sortie de `argv` décodée en UTF-8 (un octet invalide devient
    U+FFFD), ou None si la commande manque, dépasse `timeout` ou sort sur
    un code hors de `codes_ok`."""
    if shutil.which(argv[0]) is None:
        return None
    try:
        res = subprocess.run(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode not in codes_ok:
        return None
    return res.stdout.decode("utf-8", errors="replace")


# Lecture des sorties


def parse_support(texte):
    """La sortie de « xorriso -pvd_info -find / -type f -exec report_lba »
    en (volume, date, fichiers) : l'identifiant de volume, la date de
    création du PVD (« AAAAMMJJhhmmsscc ») et {chemin: (lba, taille)}."""
    volume = date = None
    fichiers = {}
    for ligne in (texte or "").splitlines():
        m = _LIGNE_LBA.match(ligne.strip())
        if m:
            fichiers[m.group(3)] = (int(m.group(1)), int(m.group(2)))
            continue
        m = _LIGNE_PVD.match(ligne.strip())
        if m and m.group(1) == "Volume Id":
            volume = m.group(2) or None
        elif m:
            date = m.group(2) or None
    return volume, date, fichiers


def parse_pkglist(texte):
    """Un pkglist d'archiso (« nom version-pkgrel » par ligne) en
    {nom: version-pkgrel}."""
    paquets = {}
    for ligne in (texte or "").splitlines():
        morceaux = ligne.split()
        if len(morceaux) == 2:
            paquets[morceaux[0]] = morceaux[1]
    return paquets


def parse_liste_vivant(texte):
    """La sortie de « unsquashfs -llc -UTC -d '' » en {chemin: (type,
    taille)}. Le type est le premier caractère des droits (« - » fichier,
    « l » lien, « d » dossier vide, « c »/« b » périphérique, dont la
    taille vaut 0). Une ligne illisible est ignorée."""
    entrees = {}
    for ligne in (texte or "").splitlines():
        m = _LIGNE_LLC.match(ligne)
        if not m:
            continue
        genre, taille, reste = m.groups()
        chemin = reste.split(" -> ", 1)[0] if genre == "l" else reste
        entrees[chemin] = (genre, int(taille) if taille.isdigit() else 0)
    return entrees


def parse_fichiers_pacman(texte):
    """Les chemins absolus que nomment les sections %FILES% de fichiers
    « files » de la base pacman, mis bout à bout. Les dossiers (« / »
    final) et les autres sections (%BACKUP%) sont écartés."""
    possedes = set()
    section = None
    for ligne in (texte or "").splitlines():
        ligne = ligne.strip()
        if ligne.startswith("%") and ligne.endswith("%"):
            section = ligne
        elif section == "%FILES%" and ligne and not ligne.endswith("/"):
            possedes.add("/" + ligne)
    return possedes


def normaliser(chemin, regles):
    for motif, remplacement in regles:
        chemin = motif.sub(remplacement, chemin)
    return chemin


def hors_paquets(entrees, possedes):
    """Les entrées du live qu'aucun paquet ne possède, en {chemin
    normalisé: taille}. Les dossiers vides et la base pacman elle-même
    (déjà comparée par les paquets) sont écartés."""
    reste = {}
    for chemin, (genre, taille) in entrees.items():
        if genre == "d" or chemin in possedes:
            continue
        if chemin.startswith(BASE_PACMAN):
            continue
        reste[normaliser(chemin, NORMALISATIONS_VIVANT)] = taille
    return reste


# Lecteur squashfs


def lecteur_squashfs(which=shutil.which, fiches=None):
    """Comment lancer unsquashfs : {"source": "hote"} s'il est sur
    l'hôte ; sinon {"source": "conteneur", "fiche", "image"} avec le
    moteur que choisirait la construction de l'ISO ; None si aucun moteur
    ne répond. Que l'image soit présente ne se sait qu'en la lançant
    (--pull=never : jamais téléchargée)."""
    if which("unsquashfs"):
        return {"source": "hote"}
    from script.iso.archlinux import container_build

    if fiches is None:
        from script.todo import container_runtime

        fiches = container_runtime.etats()
    fiche = container_build.pick_runtime(fiches)
    if fiche is None:
        return None
    return {
        "source": "conteneur",
        "fiche": fiche,
        "image": container_build.image_ref(container_build.LATEST_TAG),
    }


def argv_unsquashfs(lecteur, iso, options, noms=()):
    """La commande unsquashfs qui lit `iso` avec `options`, puis les
    `noms` de fichiers visés. En conteneur, l'ISO est montée en lecture
    seule sur /iso."""
    if lecteur["source"] == "hote":
        return ["unsquashfs", *options, iso, *noms]
    from script.todo import container_runtime

    return container_runtime.commande(
        lecteur["fiche"],
        [
            "run",
            "--rm",
            "--pull=never",
            "--security-opt",
            "label=disable",
            "-v",
            f"{os.path.abspath(iso)}:/iso:ro",
            lecteur["image"],
            "unsquashfs",
            *options,
            "/iso",
            *noms,
        ],
    )


# Les faits d'une ISO


def lire_iso(iso, lecteur, executer=lancer, pkglist=su.lire_pkglist):
    """Les faits de `iso` : chemin, taille, volume, date, paquets,
    support ({chemin normalisé: taille}), image (chemin de l'image du
    live dans l'ISO) et vivant ({chemin: taille} des fichiers hors
    paquets, ou None), plus erreur_vivant quand vivant manque :
    « no-image », « erofs », « no-reader » ou « unreadable »."""
    sortie = executer(
        [
            "xorriso",
            "-indev",
            iso,
            "-pvd_info",
            "-find",
            "/",
            "-type",
            "f",
            "-exec",
            "report_lba",
            "--",
        ],
        DELAI_XORRISO,
    )
    volume, date, fichiers = parse_support(sortie)
    faits = {
        "chemin": iso,
        "taille": os.path.getsize(iso),
        "volume": volume,
        "date": date,
        "paquets": parse_pkglist(pkglist(iso)),
        "support": {
            normaliser(c, NORMALISATIONS_SUPPORT): taille
            for c, (_, taille) in fichiers.items()
        },
        "image": None,
        "vivant": None,
        "erreur_vivant": None,
    }
    images = [c for c in fichiers if MOTIF_IMAGE_VIVANT.match(c)]
    if not images:
        faits["erreur_vivant"] = "no-image" if sortie else "unreadable"
        return faits
    faits["image"] = images[0]
    if images[0].endswith(".erofs"):
        faits["erreur_vivant"] = "erofs"
        return faits
    if lecteur is None:
        faits["erreur_vivant"] = "no-reader"
        return faits
    decalage = ["-o", str(fichiers[images[0]][0] * BLOC_ISO)]
    liste = executer(
        argv_unsquashfs(lecteur, iso, decalage + ["-llc", "-UTC", "-d", ""]),
        DELAI_LISTE,
    )
    # unsquashfs sort sur 2 quand une erreur ne l'arrête pas.
    base = executer(
        argv_unsquashfs(
            lecteur, iso, decalage + ["-cat"], [MOTIF_BASE_PACMAN]
        ),
        DELAI_BASE,
        codes_ok=(0, 2),
    )
    if not liste or "%FILES%" not in (base or ""):
        faits["erreur_vivant"] = "unreadable"
        return faits
    faits["vivant"] = hors_paquets(
        parse_liste_vivant(liste), parse_fichiers_pacman(base)
    )
    return faits


# La comparaison


def ecarts(a, b):
    """Les écarts entre deux dictionnaires {clé: valeur} : (ajoutés,
    retirés, changés), triés par clé. Ajoutés et retirés sont des
    (clé, valeur) ; changés des (clé, valeur dans a, valeur dans b)."""
    ajoutes = [(k, a[k]) for k in sorted(set(a) - set(b))]
    retires = [(k, b[k]) for k in sorted(set(b) - set(a))]
    changes = [
        (k, a[k], b[k]) for k in sorted(set(a) & set(b)) if a[k] != b[k]
    ]
    return ajoutes, retires, changes


def comparer(a, b):
    """Ce que `a` a de plus, de moins ou d'autre que `b` (deux faits de
    lire_iso) : paquets, support et vivant, chacun en {"ajoutes",
    "retires", "changes"} ; vivant vaut None si l'une des deux listes
    manque."""

    def section(x, y):
        ajoutes, retires, changes = ecarts(x, y)
        return {"ajoutes": ajoutes, "retires": retires, "changes": changes}

    vivant = None
    if a["vivant"] is not None and b["vivant"] is not None:
        vivant = section(a["vivant"], b["vivant"])
    return {
        "a": a,
        "b": b,
        "paquets": section(a["paquets"], b["paquets"]),
        "support": section(a["support"], b["support"]),
        "vivant": vivant,
    }


def regrouper(entrees, limite=12):
    """Des (chemin, taille) résumés en au plus `limite` lignes, sous la
    forme (chemin, nombre, taille totale) : un dossier (chemin terminé par
    « / ») tient pour tous les fichiers qu'il contient, un fichier vaut
    1. On part de la racine et on ouvre toujours le groupe le plus
    peuplé, tant que ses enfants tiennent dans la limite ; un groupe qui
    n'a qu'un enfant s'ouvre sans coût."""
    entrees = list(entrees)

    def enfants(prefixe):
        groupes = {}
        for chemin, taille in entrees:
            if not chemin.startswith(prefixe):
                continue
            reste = chemin[len(prefixe) :]
            tete, sep, _ = reste.partition("/")
            cle = prefixe + tete + sep
            nombre, total = groupes.get(cle, (0, 0))
            groupes[cle] = (nombre + 1, total + taille)
        return groupes

    groupes = enfants("/")
    while True:
        ouvrables = sorted(
            (g for g in groupes if g.endswith("/")),
            key=lambda g: (-groupes[g][0], g),
        )
        ouvert = False
        for g in ouvrables:
            dedans = enfants(g)
            if len(dedans) == 1 or len(groupes) - 1 + len(dedans) <= limite:
                del groupes[g]
                groupes.update(dedans)
                ouvert = True
                break
        if not ouvert:
            break
    return [(g, n, s) for g, (n, s) in sorted(groupes.items())]
