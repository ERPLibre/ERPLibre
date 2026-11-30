#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les entrées/sorties : la pression d'IO, les débits des disques et ceux
des processus.

La pression vient de <proc>/pressure/io (PSI) : la part du temps où au
moins une tâche (« some ») ou toutes (« full ») attendent une IO. Les débits
sont des différences de compteurs sur un intervalle : secteurs de 512
octets de <proc>/diskstats pour les disques, read_bytes et write_bytes de
<proc>/<pid>/io pour les processus.

Lecture seule, sans phrase ni traduction : le menu met en forme et traduit
les codes. Un /proc/<pid>/io d'un autre compte, ou d'un processus non
« dumpable » du compte, est refusé : le processus est compté illisible.

_lire, _uid, _proprietaire, io_stdlib, echantillon, _genre, disques et
releve n'utilisent que la bibliothèque standard et ne s'appellent qu'entre
elles : code_sudo() recopie leur code tel quel dans un programme autonome
lancé en root.
"""

import inspect
import json
import os
import shutil
import stat as _stat
import subprocess
import sys
import time

from script.todo.system_fd import ErreurSudo, _lire, _uid

SECTEUR = 512

# (outil, arguments) des moniteurs externes, dans l'ordre de préférence.
OUTILS = (
    ("iotop-c", ["-o"]),
    ("iotop", ["-o"]),
    ("pidstat", ["-d", "1"]),
    ("iostat", ["-x", "1"]),
    ("btop", []),
)

_GESTIONNAIRES = ("apt", "dnf", "pacman", "zypper", "nix")

# Nom du paquet par gestionnaire, au format de system_cpu.PAQUETS. sysstat
# fournit pidstat et iostat.
PAQUETS = {
    "iotop-c": dict.fromkeys(_GESTIONNAIRES, "iotop-c"),
    "iotop": dict.fromkeys(_GESTIONNAIRES, "iotop"),
    "pidstat": dict.fromkeys(_GESTIONNAIRES, "sysstat"),
    "iostat": dict.fromkeys(_GESTIONNAIRES, "sysstat"),
    "btop": dict.fromkeys(_GESTIONNAIRES, "btop"),
}

# Les outils qui exigent root : iotop lit la comptabilité des tâches par
# netlink, que le noyau réserve à CAP_NET_ADMIN.
RACINE = {"iotop", "iotop-c"}

# Les seuls dossiers où un outil de RACINE se cherche : ceux du système,
# que root seul écrit. Le PATH du compte n'y entre pas : un dossier qu'il
# peut écrire, placé devant (venv, ~/.local/bin, shims), ferait lancer son
# fichier par root.
DOSSIERS_RACINE = ("/usr/sbin", "/usr/bin", "/sbin", "/bin")


def chemin_racine(nom, dossiers=DOSSIERS_RACINE):
    """Le chemin de l'outil `nom` dans `dossiers` seulement, ou None."""
    return shutil.which(nom, path=os.pathsep.join(dossiers))


def _parents(chemin):
    """`chemin` puis chacun de ses dossiers parents, jusqu'à « / »."""
    vus = [chemin]
    while True:
        parent = os.path.dirname(chemin)
        if parent == chemin:
            return vus
        vus.append(parent)
        chemin = parent


def refus_racine(chemin, stat=os.stat, realpath=os.path.realpath):
    """None si root peut lancer `chemin` ; sinon (code, chemin fautif).

    Le fichier, sa cible une fois les liens résolus, et chacun de leurs
    dossiers parents doivent appartenir à root, sans droit d'écriture pour
    le groupe ni pour les autres : quiconque peut écrire l'un d'eux peut
    remplacer ce que root lance. Codes : not-root, writable, unreadable
    (stat lève OSError)."""
    examines = []
    for depart in (chemin, realpath(chemin)):
        for p in _parents(depart):
            if p not in examines:
                examines.append(p)
    for p in examines:
        try:
            st = stat(p)
        except OSError:
            return ("unreadable", p)
        if st.st_uid != 0:
            return ("not-root", p)
        if st.st_mode & (_stat.S_IWGRP | _stat.S_IWOTH):
            return ("writable", p)
    return None


def pression(proc="/proc"):
    """{"some": {avg10, avg60, avg300, total}, "full": {…}} de
    <proc>/pressure/io ; les avg sont des pourcentages (float), total un
    cumul en µs (int). None si le fichier manque ou ne se lit pas (PSI
    absent du noyau, psi=0, conteneur) : le menu l'affiche sous le code
    psi-unavailable."""
    texte = _lire(os.path.join(proc, "pressure", "io"))
    res = {}
    for ligne in (texte or "").splitlines():
        champs = ligne.split()
        if not champs or champs[0] not in ("some", "full"):
            continue
        valeurs = {}
        for champ in champs[1:]:
            cle, sep, valeur = champ.partition("=")
            if not sep:
                continue
            try:
                valeurs[cle] = int(valeur) if cle == "total" else float(valeur)
            except ValueError:
                continue
        res[champs[0]] = valeurs
    return res or None


def _genre(nom, entier, sys="/sys"):
    """Le genre d'un périphérique de diskstats. dm-*, loop* et zram* se
    reconnaissent à leur nom ; un disque entier a <sys>/block/<nom>/device ;
    une partition a <sys>/class/block/<nom>/partition ; le reste (md, …)
    vaut « autre »."""
    for prefixe, genre in (("dm-", "dm"), ("loop", "loop"), ("zram", "zram")):
        if nom.startswith(prefixe):
            return genre
    if entier:
        return "disque"
    if os.path.exists(os.path.join(sys, "class", "block", nom, "partition")):
        return "partition"
    return "autre"


def disques(proc="/proc", sys="/sys"):
    """[{nom, lus_secteurs, ecrits_secteurs, entier, genre}] de
    <proc>/diskstats, dans l'ordre du fichier. Les secteurs lus et écrits
    sont ses 6e et 10e colonnes ; une ligne plus courte est ignorée.
    entier est vrai si <sys>/block/<nom>/device existe : seuls ces disques
    s'additionnent, une partition, un dm, un loop ou un zram compterait
    deux fois les octets de son disque."""
    res = []
    for ligne in (_lire(os.path.join(proc, "diskstats")) or "").splitlines():
        champs = ligne.split()
        if len(champs) < 10:
            continue
        try:
            lus, ecrits = int(champs[5]), int(champs[9])
        except ValueError:
            continue
        nom = champs[2]
        entier = os.path.exists(os.path.join(sys, "block", nom, "device"))
        res.append(
            {
                "nom": nom,
                "lus_secteurs": lus,
                "ecrits_secteurs": ecrits,
                "entier": entier,
                "genre": _genre(nom, entier, sys),
            }
        )
    return res


def debits(avant, apres, secondes):
    """[{nom, genre, entier, lus_s, ecrits_s}] en octets par seconde entre
    deux relevés de disques(), sur une base de 512 octets par secteur, puis
    une dernière ligne {nom: None, genre: "total", entier: None, …} qui
    n'additionne que les disques entiers.

    Un disque absent du premier relevé, ou dont un compteur a reculé
    (retiré puis rebranché), est omis. ValueError si secondes n'est pas
    positif."""
    if secondes <= 0:
        raise ValueError(secondes)
    precedents = {d["nom"]: d for d in avant}
    res = []
    total_lus = total_ecrits = 0.0
    for d in apres:
        p = precedents.get(d["nom"])
        if p is None:
            continue
        lus = d["lus_secteurs"] - p["lus_secteurs"]
        ecrits = d["ecrits_secteurs"] - p["ecrits_secteurs"]
        if lus < 0 or ecrits < 0:
            continue
        ligne = {
            "nom": d["nom"],
            "genre": d["genre"],
            "entier": d["entier"],
            "lus_s": lus * SECTEUR / secondes,
            "ecrits_s": ecrits * SECTEUR / secondes,
        }
        res.append(ligne)
        if d["entier"]:
            total_lus += ligne["lus_s"]
            total_ecrits += ligne["ecrits_s"]
    res.append(
        {
            "nom": None,
            "genre": "total",
            "entier": None,
            "lus_s": total_lus,
            "ecrits_s": total_ecrits,
        }
    )
    return res


def io_processus(pid, proc="/proc", psutil_ok=True):
    """{read_bytes, write_bytes} de <proc>/<pid>/io : les octets que le
    processus a fait lire ou écrire au stockage, cache de pages exclu.
    « illisible » si io est refusé ou mal formé ; None si le processus a
    disparu.

    Avec psutil, la lecture passe par Process.io_counters() sous
    psutil.PROCFS_PATH = proc, restauré dans un finally, comme
    system_fd.compter. Sans psutil, ou s'il échoue autrement que par un
    refus ou une disparition, c'est io_stdlib()."""
    if psutil_ok:
        try:
            return _io_psutil(pid, proc)
        except PermissionError:
            return "illisible"
        except ProcessLookupError:
            return None
        except Exception:
            pass
    return io_stdlib(pid, proc)


def io_stdlib(pid, proc="/proc", psutil_ok=False):
    """io_processus() sans psutil : la lecture de <proc>/<pid>/io. Le
    paramètre psutil_ok n'est là que pour qu'echantillon() l'appelle comme
    io_processus()."""
    try:
        with open(
            os.path.join(proc, str(pid), "io"),
            encoding="ascii",
            errors="replace",
        ) as fh:
            texte = fh.read()
    except PermissionError:
        return "illisible"
    except OSError:
        return None
    valeurs = {}
    for ligne in texte.splitlines():
        cle, sep, valeur = ligne.partition(":")
        if sep and cle in ("read_bytes", "write_bytes"):
            try:
                valeurs[cle] = int(valeur)
            except ValueError:
                pass
    if len(valeurs) != 2:
        return "illisible"
    return valeurs


def _io_psutil(pid, proc):
    """La lecture d'io_processus() par psutil. PermissionError pour un
    refus, ProcessLookupError pour une disparition ; toute autre exception
    veut dire « psutil inutilisable »."""
    import psutil
    from psutil import _pslinux

    ancien = psutil.PROCFS_PATH
    psutil.PROCFS_PATH = proc
    try:
        io = _pslinux.Process(pid).io_counters()
    except (psutil.NoSuchProcess, FileNotFoundError):
        raise ProcessLookupError(pid)
    except psutil.AccessDenied:
        raise PermissionError(pid)
    finally:
        psutil.PROCFS_PATH = ancien
    return {"read_bytes": io.read_bytes, "write_bytes": io.write_bytes}


def _proprietaire(base):
    """L'uid réel du processus de <proc>/<pid> d'après status ; sous
    hidepid, où status est refusé, le propriétaire du dossier. None s'il a
    disparu."""
    uid = _uid(_lire(os.path.join(base, "status")))
    if uid is not None:
        return uid
    try:
        return os.stat(base).st_uid
    except OSError:
        return None


def echantillon(proc="/proc", uid=None, psutil_ok=True):
    """{"processus": {pid: (nom, lus, ecrits)}, "illisibles": N} : les
    compteurs read_bytes et write_bytes de chaque processus de la racine
    proc, à cet instant. uid=None prend tous les processus visibles ; sinon
    seuls ceux de cet uid sont lus. Un processus dont io est refusé est
    compté dans « illisibles » ; un processus disparu n'est ni l'un ni
    l'autre. nom est le comm du processus, None s'il ne se lit pas."""
    try:
        pids = sorted(int(n) for n in os.listdir(proc) if n.isdigit())
    except OSError:
        pids = []
    processus = {}
    illisibles = 0
    for pid in pids:
        base = os.path.join(proc, str(pid))
        if uid is not None and _proprietaire(base) != uid:
            continue
        io = io_processus(pid, proc, psutil_ok)
        if io is None:
            continue
        if io == "illisible":
            illisibles += 1
            continue
        nom = (_lire(os.path.join(base, "comm")) or "").strip() or None
        processus[pid] = (nom, io["read_bytes"], io["write_bytes"])
    return {"processus": processus, "illisibles": illisibles}


def releve(
    proc="/proc",
    sysfs="/sys",
    secondes=5,
    uid=None,
    psutil_ok=True,
    dormir=time.sleep,
    horloge=time.monotonic,
):
    """Deux échantillons des processus et des disques séparés de
    `secondes` : {avant, apres, disques_avant, disques_apres, secondes}.
    secondes y est l'intervalle mesuré par l'horloge monotone entre les
    débuts des deux lectures, et non la durée demandée : chaque compteur
    se lit au même décalage dans les deux relevés. Un Ctrl-C pendant
    l'attente remonte tel quel (KeyboardInterrupt) à l'appelant."""
    t0 = horloge()
    avant = echantillon(proc, uid, psutil_ok)
    disques_avant = disques(proc, sysfs)
    dormir(secondes)
    t1 = horloge()
    apres = echantillon(proc, uid, psutil_ok)
    disques_apres = disques(proc, sysfs)
    return {
        "avant": avant,
        "apres": apres,
        "disques_avant": disques_avant,
        "disques_apres": disques_apres,
        "secondes": t1 - t0,
    }


def palmares(e1, e2, secondes, n=15):
    """{"lecteurs", "ecrivains", "illisibles"} entre deux echantillon() :
    les N processus qui lisent le plus, puis les N qui écrivent le plus,
    chacun {pid, nom, lus_s, ecrits_s} en octets par seconde, du plus fort
    au plus faible. Un débit nul n'y figure pas. Seul un pid présent dans
    les deux échantillons sous le même nom, aux compteurs qui n'ont pas
    reculé, compte : un pid réutilisé change de nom ou repart de zéro.
    illisibles est celui du second échantillon. ValueError si secondes
    n'est pas positif."""
    if secondes <= 0:
        raise ValueError(secondes)
    lignes = []
    for pid, (nom, lus, ecrits) in e2["processus"].items():
        precedent = e1["processus"].get(pid)
        if precedent is None or precedent[0] != nom:
            continue
        delta_lus, delta_ecrits = lus - precedent[1], ecrits - precedent[2]
        if delta_lus < 0 or delta_ecrits < 0:
            continue
        lignes.append(
            {
                "pid": pid,
                "nom": nom,
                "lus_s": delta_lus / secondes,
                "ecrits_s": delta_ecrits / secondes,
            }
        )

    def tete(cle):
        actifs = [x for x in lignes if x[cle] > 0]
        actifs.sort(key=lambda x: (-x[cle], x["pid"]))
        return actifs[:n]

    return {
        "lecteurs": tete("lus_s"),
        "ecrivains": tete("ecrits_s"),
        "illisibles": e2["illisibles"],
    }


def code_sudo():
    """Le programme que lecture_sudo() fait lire en root sur son entrée
    standard : releve() et ce qu'elle appelle, recopiés tels quels, sans
    psutil. Il écrit son résultat en JSON.

    Il se suffit à lui-même — json, os, sys et time seulement —, pour que
    « python3 -I - » le lance sans le venv ni le dépôt dans son chemin
    d'import : root n'exécute que ce texte. Ses arguments sont la durée en
    secondes (5 par défaut), la racine proc et la racine sys."""
    morceaux = ["import json, os, sys, time"]
    for fonction in (
        _lire,
        _uid,
        _proprietaire,
        io_stdlib,
        echantillon,
        _genre,
        disques,
        releve,
    ):
        morceaux.append(inspect.getsource(fonction))
    morceaux.append("io_processus = io_stdlib")
    morceaux.append(
        "_args = sys.argv[1:] + [None] * 3\n"
        "print(json.dumps(releve(\n"
        '    _args[1] or "/proc",\n'
        '    _args[2] or "/sys",\n'
        '    float(_args[0] or "5"),\n'
        "    psutil_ok=False,\n"
        ")))"
    )
    return "\n\n".join(morceaux)


def _echantillon_json(e):
    """Un echantillon() relu du JSON : les pid redeviennent des entiers et
    les valeurs des triplets. TypeError, ValueError ou KeyError si la forme
    ne tient pas."""
    processus = {}
    for pid, valeur in e["processus"].items():
        nom, lus, ecrits = valeur
        processus[int(pid)] = (nom, int(lus), int(ecrits))
    return {"processus": processus, "illisibles": int(e["illisibles"])}


def lecture_sudo(secondes=5, proc="/proc", sysfs="/sys", lancer=subprocess.run):
    """releve() lancée en root par sudo, ou None si sudo est refusé,
    interrompu (Ctrl-C au mot de passe ou pendant la mesure), absent ou trop
    lent. Rend le dict de releve(), échantillons relus par
    _echantillon_json, plus « sudo »: True.

    Deux temps, comme system_fd.lister_sudo. « sudo -v » authentifie en
    interactif, sur le terminal, sans délai ni capture. Puis « sudo -n --
    python3 -I - » mesure, avec 30 s de plus que la durée demandée : le
    programme passe par l'entrée standard, seule la sortie standard, le
    JSON, est capturée, et la sortie d'erreur l'est aussi pour distinguer
    un refus de sudo (sortie vide, aucune trace) d'un plantage du programme
    (system_fd.ErreurSudo) ; elle est ensuite réécrite sur sys.stderr. Un
    Ctrl-C que seul le programme root reçoit (code -2 ou 130, ou trace
    KeyboardInterrupt) est une interruption et rend None. Une sortie qui
    ne se décode pas ou n'a pas la forme de releve() rend None."""
    try:
        if lancer(["sudo", "-v"]).returncode != 0:
            return None
    except (OSError, KeyboardInterrupt):
        return None
    args = ["sudo", "-n", "--", "python3", "-I", "-"]
    args += [f"{secondes:g}", proc, sysfs]
    try:
        res = lancer(
            args,
            input=code_sudo(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            timeout=30 + secondes,
        )
    except (
        OSError,
        KeyboardInterrupt,
        subprocess.TimeoutExpired,
        UnicodeDecodeError,
    ):
        return None
    if res.stderr:
        sys.stderr.write(res.stderr)
    if not res.stdout and res.returncode != 0:
        erreur = res.stderr or ""
        if res.returncode in (-2, 130) or "KeyboardInterrupt" in erreur:
            return None
        if any(m in erreur for m in ("Traceback", 'File "<stdin>"', "SyntaxError")):
            raise ErreurSudo(res.stderr)
        return None
    try:
        lu = json.loads(res.stdout)
        resultat = {
            "avant": _echantillon_json(lu["avant"]),
            "apres": _echantillon_json(lu["apres"]),
            "disques_avant": list(lu["disques_avant"]),
            "disques_apres": list(lu["disques_apres"]),
            "secondes": float(lu["secondes"]),
        }
    except (ValueError, TypeError, KeyError, AttributeError):
        return None
    resultat["sudo"] = True
    return resultat
