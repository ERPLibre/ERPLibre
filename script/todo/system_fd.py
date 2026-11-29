#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les descripteurs de fichiers ouverts, processus par processus.

Un processus qui atteint sa limite soft (RLIMIT_NOFILE) reçoit EMFILE à son
prochain open(), socket() ou accept(). Ce module lit, sous une racine
« proc » (par défaut /proc), le nombre de descripteurs de chaque processus,
sa limite soft et hard, et, sur demande, la répartition par type de cible.

Lecture seule, sans phrase ni traduction : le menu met en forme. Les
limites viennent TOUJOURS de <proc>/<pid>/limits (psutil.Process.rlimit
ignore PROCFS_PATH et lirait le vrai système), et starttime TOUJOURS de
<proc>/<pid>/stat. Un processus d'un autre compte, ou non « dumpable »,
refuse la lecture de fd/ : il est rendu avec lisible=False et compté
illisible par lister(), pour que l'appelant dise ce qu'il ne voit pas.

classer, lire_stat, lire_limites, repartition et hidepid n'utilisent que la
bibliothèque standard et ne s'appellent qu'entre elles : leur code peut être
recopié tel quel dans un programme autonome lancé en root.
"""

import os

TYPES = (
    "socket",
    "pipe",
    "file",
    "terminal",
    "gpu",
    "dmabuf",
    "memfd",
    "anon",
    "other",
)


def classer(cible):
    """(type, sous-type) d'une cible de lien /proc/<pid>/fd/N. Le sous-type
    n'existe que pour anon_inode (« eventfd », « sync_file »…), None sinon.
    Ordre : retrait de « (deleted) », socket/pipe, anon_inode, pseudo-chemins
    dmabuf/memfd, terminaux, GPU, puis tout chemin absolu est un fichier."""
    if cible.endswith(" (deleted)"):
        cible = cible[: -len(" (deleted)")]
    if cible.startswith("socket:["):
        return ("socket", None)
    if cible.startswith("pipe:["):
        return ("pipe", None)
    if cible.startswith("anon_inode:"):
        sous = cible[len("anon_inode:") :]
        if sous.startswith("[") and sous.endswith("]"):
            sous = sous[1:-1]
        return ("anon", sous)
    if cible.startswith("/dmabuf:"):
        return ("dmabuf", None)
    if cible.startswith("/memfd:"):
        return ("memfd", None)
    if cible == "/dev/ptmx" or cible.startswith("/dev/pts/"):
        return ("terminal", None)
    if cible.startswith("/dev/dri/"):
        return ("gpu", None)
    if cible.startswith("/"):
        return ("file", None)
    return ("other", None)


def lire_stat(texte):
    """{comm, ppid, starttime} du contenu de /proc/<pid>/stat. Le nom (comm)
    peut contenir espaces et parenthèses : il se découpe entre la première
    « ( » et la DERNIÈRE « ) ». Après elle, le premier champ est l'état
    (3e du fichier), ppid le suivant, starttime le 22e du fichier."""
    debut = texte.index("(")
    fin = texte.rindex(")")
    reste = texte[fin + 1 :].split()
    return {
        "comm": texte[debut + 1 : fin],
        "ppid": int(reste[1]),
        "starttime": int(reste[19]),
    }


def lire_limites(texte):
    """{soft, hard} de la ligne « Max open files » de /proc/<pid>/limits ;
    None pour « unlimited », ou si la ligne manque. Les colonnes sont
    séparées par des suites d'espaces."""
    for ligne in texte.splitlines():
        if not ligne.startswith("Max open files"):
            continue
        champs = ligne[len("Max open files") :].split()
        valeurs = []
        for champ in champs[:2]:
            valeurs.append(None if champ == "unlimited" else int(champ))
        while len(valeurs) < 2:
            valeurs.append(None)
        return {"soft": valeurs[0], "hard": valeurs[1]}
    return {"soft": None, "hard": None}


def repartition(pid, proc="/proc"):
    """{type: nombre} des descripteurs du processus, plus une clé
    « anon:<sous-type> » par sorte d'anon_inode. Un descripteur fermé entre
    le listage et la lecture du lien est ignoré ; un fd/ illisible ou un
    processus disparu donne {}."""
    base = os.path.join(proc, str(pid), "fd")
    try:
        noms = os.listdir(base)
    except OSError:
        return {}
    res = {}
    for nom in noms:
        try:
            cible = os.readlink(os.path.join(base, nom))
        except OSError:
            continue
        genre, sous = classer(cible)
        res[genre] = res.get(genre, 0) + 1
        if sous is not None:
            cle = "anon:" + sous
            res[cle] = res.get(cle, 0) + 1
    return res


def hidepid(proc="/proc"):
    """Vrai si <proc>/self/mountinfo montre la montée de proc avec
    hidepid=1, 2, invisible ou noaccess : les processus des autres comptes
    n'y sont alors pas lisibles, même pour leur nombre."""
    try:
        with open(os.path.join(proc, "self", "mountinfo")) as fh:
            lignes = fh.read().splitlines()
    except OSError:
        return False
    for ligne in lignes:
        gauche, sep, droite = ligne.partition(" - ")
        champs = droite.split()
        if not sep or not champs or champs[0] != "proc":
            continue
        options = gauche.split()[5:6] + champs[2:3]
        for groupe in options:
            for opt in groupe.split(","):
                if opt.startswith("hidepid="):
                    if opt[len("hidepid=") :] in (
                        "1",
                        "2",
                        "invisible",
                        "noaccess",
                    ):
                        return True
    return False


def _lire(chemin):
    try:
        with open(chemin, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def compter(pid, proc="/proc", psutil_ok=True):
    """Nombre de descripteurs ouverts du processus ; None si fd/ est refusé
    (PermissionError) ; ProcessLookupError si le processus a disparu.

    Avec psutil, le décompte passe par Process.num_fds() sous
    psutil.PROCFS_PATH = proc, restauré dans un finally. Le Process du
    backend Linux est pris directement : psutil.Process() lirait boot_time
    et testerait le vrai pid, ce qu'un arbre fabriqué ne permet pas.
    Sans psutil, ou s'il manque, c'est un listdir de fd/."""
    if psutil_ok:
        try:
            return _compter_psutil(pid, proc)
        except PermissionError:
            return None
        except ProcessLookupError:
            raise
        except Exception:
            pass
    try:
        return len(os.listdir(os.path.join(proc, str(pid), "fd")))
    except PermissionError:
        return None
    except (FileNotFoundError, ProcessLookupError):
        raise ProcessLookupError(pid)
    except OSError:
        return None


def _compter_psutil(pid, proc):
    """Le décompte de compter() par psutil ; toute exception autre que
    ProcessLookupError (disparu) ou PermissionError (refusé) signifie « psutil
    inutilisable » et laisse l'appelant se rabattre sur listdir."""
    import psutil
    from psutil import _pslinux

    ancien = psutil.PROCFS_PATH
    psutil.PROCFS_PATH = proc
    try:
        return _pslinux.Process(pid).num_fds()
    except (psutil.NoSuchProcess, FileNotFoundError):
        raise ProcessLookupError(pid)
    except psutil.AccessDenied:
        raise PermissionError(pid)
    finally:
        psutil.PROCFS_PATH = ancien


def _uid(texte):
    """Le uid réel du champ « Uid: » de /proc/<pid>/status, ou None."""
    for ligne in (texte or "").splitlines():
        if ligne.startswith("Uid:"):
            try:
                return int(ligne.split()[1])
            except (IndexError, ValueError):
                return None
    return None


def processus(pid, proc="/proc", detail=False, psutil_ok=True):
    """{pid, nom, uid, ppid, starttime, ouverts, soft, hard, pourcentage,
    lisible, types} du processus, ou None s'il a disparu.

    ouverts et pourcentage valent None si fd/ est refusé (lisible=False) ;
    pourcentage vaut None aussi sans limite soft. types n'est rempli que
    avec detail."""
    base = os.path.join(proc, str(pid))
    brut = _lire(os.path.join(base, "stat"))
    if brut is None:
        return None
    try:
        st = lire_stat(brut)
    except (ValueError, IndexError):
        return None
    try:
        ouverts = compter(pid, proc, psutil_ok)
    except ProcessLookupError:
        return None
    try:
        lim = lire_limites(_lire(os.path.join(base, "limits")) or "")
    except ValueError:
        lim = {"soft": None, "hard": None}
    pourcentage = None
    if ouverts is not None and lim["soft"]:
        pourcentage = round(100.0 * ouverts / lim["soft"], 1)
    types = {}
    if detail and ouverts is not None:
        types = repartition(pid, proc)
    return {
        "pid": pid,
        "nom": st["comm"],
        "uid": _uid(_lire(os.path.join(base, "status"))),
        "ppid": st["ppid"],
        "starttime": st["starttime"],
        "ouverts": ouverts,
        "soft": lim["soft"],
        "hard": lim["hard"],
        "pourcentage": pourcentage,
        "lisible": ouverts is not None,
        "types": types,
    }


def _entier(chemin, rang=0):
    champs = (_lire(chemin) or "").split()
    try:
        return int(champs[rang])
    except (IndexError, ValueError):
        return None


def lister(proc="/proc", uid=None, detail=False, psutil_ok=True):
    """Les processus de la racine proc, du plus proche de sa limite soft au
    plus loin ; ceux sans limite soft ferment la liste. uid=None prend tous
    les processus visibles.

    Rend {processus, illisibles, hidepid, systeme}. Un processus dont fd/
    est refusé n'est pas dans « processus » : il est compté dans
    « illisibles ». Un processus disparu en cours de lecture n'est ni l'un
    ni l'autre. systeme = {alloues, max, nr_open} de fs/file-nr et
    fs/nr_open."""
    try:
        pids = sorted(int(n) for n in os.listdir(proc) if n.isdigit())
    except OSError:
        pids = []
    liste = []
    illisibles = 0
    for pid in pids:
        p = processus(pid, proc, detail, psutil_ok)
        if p is None:
            continue
        if uid is not None and p["uid"] != uid:
            continue
        if not p["lisible"]:
            illisibles += 1
            continue
        liste.append(p)
    liste.sort(
        key=lambda p: (
            p["pourcentage"] is None,
            -(p["pourcentage"] or 0),
            p["pid"],
        )
    )
    fs = os.path.join(proc, "sys", "fs")
    return {
        "processus": liste,
        "illisibles": illisibles,
        "hidepid": hidepid(proc),
        "systeme": {
            "alloues": _entier(os.path.join(fs, "file-nr"), 0),
            "max": _entier(os.path.join(fs, "file-nr"), 2),
            "nr_open": _entier(os.path.join(fs, "nr_open")),
        },
    }
