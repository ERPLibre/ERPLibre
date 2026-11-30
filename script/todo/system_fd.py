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
refuse la lecture de fd/ (ou de stat, sous hidepid=1) : il est rendu avec
lisible=False et compté illisible par lister(), pour que l'appelant dise ce
qu'il ne voit pas.

classer, lire_stat, lire_limites, repartition, hidepid, _lire,
compter_stdlib, _uid, processus, _entier et lister n'utilisent que la
bibliothèque standard et ne s'appellent qu'entre elles : code_sudo() recopie
leur code tel quel dans un programme autonome lancé en root.
"""

import hashlib
import inspect
import json
import os
import subprocess
import sys

from script.todo import system_conf, system_cpu, system_plan

# Noms nus : test_system_fd_menu relit les codes dans l'AST par func.id.
from script.todo.system_plan import refus, resultat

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
    return compter_stdlib(pid, proc)


def compter_stdlib(pid, proc="/proc", psutil_ok=False):
    """compter() sans psutil : un listdir de fd/. None si refusé ou
    illisible, ProcessLookupError si le processus a disparu. Le paramètre
    psutil_ok n'est là que pour que processus() l'appelle comme compter()."""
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
    avec detail. Un stat refusé (PermissionError, ce que fait hidepid=1
    aux autres comptes) rend lisible=False avec tous les champs à None,
    sauf pid et uid, pris au propriétaire du dossier <proc>/<pid>."""
    base = os.path.join(proc, str(pid))
    try:
        with open(os.path.join(base, "stat"), encoding="utf-8", errors="replace") as fh:
            brut = fh.read()
    except PermissionError:
        try:
            uid = os.stat(base).st_uid
        except FileNotFoundError:
            return None
        except OSError:
            uid = None
        return {
            "pid": pid,
            "nom": None,
            "uid": uid,
            "ppid": None,
            "starttime": None,
            "ouverts": None,
            "soft": None,
            "hard": None,
            "pourcentage": None,
            "lisible": False,
            "types": {},
        }
    except OSError:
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


def nr_open(proc="/proc"):
    """fs.nr_open, le plafond du noyau pour la limite d'un processus, lu
    dans <proc>/sys/fs/nr_open ; None quand il ne se lit pas."""
    return _entier(os.path.join(proc, "sys", "fs", "nr_open"))


def lister(proc="/proc", uid=None, detail=False, psutil_ok=True):
    """Les processus de la racine proc, du plus proche de sa limite soft au
    plus loin ; ceux sans limite soft ferment la liste. uid=None prend tous
    les processus visibles.

    Rend {processus, illisibles, hidepid, systeme}. Un processus dont fd/
    ou stat est refusé n'est pas dans « processus » : il est compté dans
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


class ErreurSudo(Exception):
    """Le programme lancé en root a planté : trace porte sa trace Python."""

    def __init__(self, trace):
        super().__init__(trace)
        self.trace = trace


def code_sudo():
    """Le programme que lister_sudo() fait lire en root sur son entrée
    standard : les fonctions de lecture de ce module, recopiées telles
    quelles, et lister() sans psutil. Il écrit son résultat en JSON.

    Il se suffit à lui-même — os, json et sys seulement —, pour que
    « python3 -I - » le lance sans le venv ni le dépôt dans son chemin
    d'import : root n'exécute que ce texte. La racine proc est son premier
    argument, « /proc » par défaut."""
    morceaux = ["import json, os, sys", "TYPES = %r" % (TYPES,)]
    for fonction in (
        classer,
        lire_stat,
        lire_limites,
        repartition,
        hidepid,
        _lire,
        compter_stdlib,
        _uid,
        processus,
        _entier,
        lister,
    ):
        morceaux.append(inspect.getsource(fonction))
    morceaux.append("compter = compter_stdlib")
    morceaux.append(
        'print(json.dumps(lister((sys.argv[1:2] or ["/proc"])[0], psutil_ok=False)))'
    )
    return "\n\n".join(morceaux)


def lister_sudo(proc="/proc", lancer=subprocess.run):
    """lister() relue en root par sudo, ou None si sudo est refusé,
    interrompu (Ctrl-C au mot de passe ou pendant la lecture), absent ou
    trop lent.

    Deux temps. « sudo -v » authentifie en interactif, sur le terminal de
    l'appelant, sans délai ni capture : la saisie du mot de passe n'est pas
    comptée, et rien ne s'exécute en root. Puis « sudo -n -- python3 -I - »
    lit, avec 30 s au plus : un délai écoulé tue sudo, ce qu'on ne veut pas
    faire au milieu de l'invite du mot de passe. Le programme passe par
    l'entrée standard : il ne figure pas dans la liste des processus. Seule
    la sortie standard, le JSON, est capturée, et la sortie d'erreur l'est
    aussi pour distinguer un refus de sudo (sortie vide, aucune trace)
    d'un plantage du programme (ErreurSudo : « Traceback », ou, pour une
    SyntaxError qui n'en imprime pas, « File "<stdin>" » ou
    « SyntaxError ») ; elle est ensuite réécrite sur sys.stderr. Un Ctrl-C
    que seul le programme root reçoit (code -2 ou 130, ou trace
    KeyboardInterrupt) est un abandon et rend None. Une sortie
    qui ne se décode pas rend None. Rend le dict de lister() plus
    « sudo »: True."""
    try:
        if lancer(["sudo", "-v"]).returncode != 0:
            return None
    except (OSError, KeyboardInterrupt):
        return None
    args = ["sudo", "-n", "--", "python3", "-I", "-"]
    if proc != "/proc":
        args.append(proc)
    try:
        res = lancer(
            args,
            input=code_sudo(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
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
    except ValueError:
        return None
    if not isinstance(lu, dict) or "processus" not in lu:
        return None
    lu["sudo"] = True
    return lu


def tendance(echantillons, soft):
    """{pente_min, eta_s} d'une série de (secondes monotones, ouverts).

    pente_min est la pente des moindres carrés en descripteurs par minute ;
    eta_s est le temps restant avant d'atteindre soft au rythme de cette
    pente. Les deux valent None sous 2 échantillons ou à dates identiques ;
    eta_s vaut aussi None si la pente n'est pas positive ou sans limite
    soft."""
    n = len(echantillons)
    if n < 2:
        return {"pente_min": None, "eta_s": None}
    moy_t = sum(t for t, _ in echantillons) / n
    moy_o = sum(o for _, o in echantillons) / n
    var = sum((t - moy_t) ** 2 for t, _ in echantillons)
    if var == 0:
        return {"pente_min": None, "eta_s": None}
    pente_s = sum((t - moy_t) * (o - moy_o) for t, o in echantillons) / var
    eta = None
    if soft is not None and pente_s > 0:
        eta = max(0.0, (soft - echantillons[-1][1]) / pente_s)
    return {"pente_min": pente_s * 60.0, "eta_s": eta}


def meme_processus(cible, proc="/proc"):
    """Vrai si le pid de cible désigne encore le même processus : un pid
    recyclé garde son numéro mais change de starttime, et un exec change
    comm. Un stat absent ou illisible vaut faux."""
    brut = _lire(os.path.join(proc, str(cible["pid"]), "stat"))
    if brut is None:
        return False
    try:
        st = lire_stat(brut)
    except (ValueError, IndexError):
        return False
    return st["starttime"] == cible["starttime"] and st["comm"] == cible["nom"]


def _plus_grand(a, b):
    "a > b où None (illimité) est infiniment grand."
    if a is None:
        return b is not None
    if b is None:
        return False
    return a > b


def soft_minimale(ouverts):
    """La plus petite soft que plan_prlimit accepte pour un processus qui a
    `ouverts` descripteurs ouverts : ouverts plus une marge de 64, ou de
    25 % arrondi au-dessus si c'est plus."""
    return ouverts + max(64, -(-ouverts // 4))


def soft_suggeree(ouverts, soft, hard, nr_open):
    """La soft à proposer pour un processus du compte sans toucher à sa
    hard : le double de la soft actuelle, relevé à soft_minimale(ouverts),
    puis borné par la hard (None : illimitée) et par fs.nr_open. Rend None
    quand cette borne tombe sous le minimum ou n'élève pas la soft : seule
    une hard plus haute, donc sudo, aiderait alors. Toute valeur rendue
    passe plan_prlimit(cible, valeur, None, nr_open, uid du processus)."""
    minimum = soft_minimale(ouverts)
    valeur = max(2 * soft, minimum)
    plafond = nr_open if hard is None else min(hard, nr_open)
    valeur = min(valeur, plafond)
    if valeur < minimum or valeur <= soft:
        return None
    return valeur


def plan_prlimit(cible, soft, hard, nr_open, uid_courant):
    """Plan d'un « prlimit --nofile » sur un processus, au format de
    system_plan. hard=None laisse la hard en place. None (illimité) compte
    comme infiniment grand dans toute comparaison.

    Refus, dans l'ordre : pid-1, kernel-thread, unknown-open (ouverts
    illisible, marge incalculable), soft-above-hard, above-nr-open,
    below-margin (soft sous ouverts + max(64, 25 %)), lower-other-account
    (baisser la limite d'un autre compte, refusé même en root). Élever la
    hard, ou agir sur un autre compte, passe par sudo, sauf quand
    uid_courant vaut 0 : la commande est alors déjà lancée en root."""
    details = {
        "pid": cible["pid"],
        "nom": cible["nom"],
        "soft": soft,
        "hard": hard,
    }

    actuel_soft, actuel_hard = cible["soft"], cible["hard"]
    effective = actuel_hard if hard is None else hard
    if cible["pid"] == 1:
        return refus("pid-1", details)
    if cible["ppid"] == 2:
        return refus("kernel-thread", details)
    ouverts = cible["ouverts"]
    if ouverts is None:
        return refus("unknown-open", details)
    if effective is not None and soft > effective:
        return refus("soft-above-hard", details)
    if soft > nr_open or (hard is not None and hard > nr_open):
        details["max"] = nr_open
        return refus("above-nr-open", details)
    minimum = soft_minimale(ouverts)
    if soft < minimum:
        details["min"] = minimum
        return refus("below-margin", details)
    baisse_hard = hard is not None and _plus_grand(actuel_hard, hard)
    autre = cible["uid"] != uid_courant
    if autre and (_plus_grand(actuel_soft, soft) or baisse_hard):
        return refus("lower-other-account", details)
    argv = ["prlimit", "--pid", str(cible["pid"])]
    argv.append(f"--nofile={soft}:" if hard is None else f"--nofile={soft}:{hard}")
    eleve_hard = hard is not None and _plus_grand(hard, actuel_hard)
    if uid_courant != 0 and (autre or eleve_hard):
        argv = ["sudo", "--"] + argv
    warnings = []
    if baisse_hard:
        warnings.append({"code": "lower-hard"})
    if soft > 1048576 or (hard is not None and hard > 1048576):
        warnings.append({"code": "above-1m"})
    warnings.append({"code": "lost-on-restart"})
    return resultat(details=details, plan=[argv], warnings=warnings)


DROPIN_SESSION = "/etc/systemd/user.conf.d/99-erplibre-nofile.conf"
PLANCHER_SOFT = 1024
PLANCHER_HARD = 4096


def _sonde(lancer, cmd):
    """Sortie standard de `cmd` (LC_ALL=C, 5 s), ou None si la commande est
    absente, trop lente ou rend un code non nul."""
    env = dict(os.environ, LC_ALL="C")
    try:
        res = lancer(cmd, capture_output=True, text=True, env=env, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return res.stdout or ""


def _limite_systemctl(texte):
    """{clé: valeur} des lignes « Clé=valeur » de systemctl show ;
    « infinity » vaut None."""
    res = {}
    for ligne in (texte or "").splitlines():
        cle, sep, valeur = ligne.partition("=")
        if not sep:
            continue
        valeur = valeur.strip()
        try:
            res[cle] = int(valeur)
        except ValueError:
            res[cle] = None
    return res


def _pid_gestionnaire(proc, uid):
    """Le pid du premier « systemd --user » de l'uid sous proc (comm
    « systemd », « --user » dans cmdline), ou None."""
    try:
        noms = sorted(os.listdir(proc))
    except OSError:
        return None
    for nom in noms:
        if not nom.isdigit():
            continue
        base = os.path.join(proc, nom)
        if _uid(_lire(os.path.join(base, "status"))) != uid:
            continue
        if (_lire(os.path.join(base, "comm")) or "").strip() != "systemd":
            continue
        args = (_lire(os.path.join(base, "cmdline")) or "").split("\0")
        if "--user" in args:
            return int(nom)
    return None


def _manager_hard(proc, uid):
    """La limite hard du « systemd --user » de l'uid, d'après
    <proc>/<pid>/limits ; None s'il n'y en a pas ou si elle est illimitée."""
    pid = _pid_gestionnaire(proc, uid)
    if pid is None:
        return None
    texte = _lire(os.path.join(proc, str(pid), "limits"))
    return lire_limites(texte)["hard"] if texte else None


def limites_gestionnaire(proc="/proc", uid=None):
    """{pid, ligne} du « systemd --user » de uid (le compte courant par
    défaut) : ligne est la ligne « Max open files » de son limits, espaces
    resserrés, None si elle ne se lit pas. None sans gestionnaire."""
    uid = os.getuid() if uid is None else uid
    pid = _pid_gestionnaire(proc, uid)
    if pid is None:
        return None
    ligne = None
    texte = _lire(os.path.join(proc, str(pid), "limits")) or ""
    for brute in texte.splitlines():
        if brute.startswith("Max open files"):
            ligne = " ".join(brute.split())
            break
    return {"pid": pid, "ligne": ligne}


def etat_session(racine="/", proc="/proc", lancer=subprocess.run, home=None):
    """L'état de la limite par défaut des services de la session :
    soft/hard (DefaultLimitNOFILE du gestionnaire utilisateur), manager_hard
    (la hard du processus « systemd --user », plafond de ce qu'un drop-in
    peut accorder), setters (les fichiers qui fixent la clé, dans l'ordre
    d'application), sessions (les sessions de l'uid, hors « manager »),
    lecture_ok (systemctl a répondu ; sinon soft/hard sont inconnus), linger, nix, racine et home.
    Une sonde qui échoue laisse son champ à None, sans exception."""
    import pwd

    home = os.path.expanduser("~") if home is None else home
    uid = os.getuid()
    lues = _limite_systemctl(
        _sonde(
            lancer,
            [
                "systemctl",
                "--user",
                "show",
                "-p",
                "DefaultLimitNOFILESoft",
                "-p",
                "DefaultLimitNOFILE",
            ],
        )
    )
    sessions = _sonde(lancer, ["loginctl", "list-sessions", "--no-legend"])
    nombre = 0  # logind liste aussi une session « manager » par gestionnaire
    for ligne in (sessions or "").splitlines():
        champs = ligne.split()
        if len(champs) > 1 and champs[1] == str(uid):
            if not {"manager", "manager-early"} & set(champs):
                nombre += 1
    try:
        nom = pwd.getpwuid(uid).pw_name
    except KeyError:
        nom = None
    linger = nom is not None and os.path.exists(
        os.path.join(racine, "var/lib/systemd/linger", nom)
    )
    return {
        "lecture_ok": "DefaultLimitNOFILESoft" in lues and "DefaultLimitNOFILE" in lues,
        "soft": lues.get("DefaultLimitNOFILESoft"),
        "hard": lues.get("DefaultLimitNOFILE"),
        "manager_hard": _manager_hard(proc, uid),
        "setters": system_conf.setters(
            racine,
            "systemd/user.conf",
            "Manager",
            "DefaultLimitNOFILE",
            utilisateur=home,
        ),
        "sessions": nombre,
        "linger": linger,
        "nix": system_cpu.gestionnaire() == "nix",
        "racine": racine,
        "home": home,
    }


def en_vigueur(etat, soft, hard):
    """Vrai si etat (lu à neuf) porte exactement soft et hard."""
    return etat["soft"] == soft and etat["hard"] == hard


def plan_recharger():
    "Les commandes qui font relire sa configuration au gestionnaire."
    return [["systemctl", "--user", "daemon-reload"]]


def _chemin_posterieur(etat):
    """Le premier setter qui s'applique après DROPIN_SESSION, comme si le
    drop-in existait déjà : un drop-in système dont le nom de fichier trie
    après le sien, ou un fichier du répertoire personnel ; None sinon."""
    nom = os.path.basename(DROPIN_SESSION)
    home = (etat.get("home") or "").rstrip("/")
    for setter in etat.get("setters", []):
        chemin = setter["path"]
        dossier, fichier = os.path.split(chemin)
        if dossier.endswith("/user.conf.d") and fichier > nom:
            return chemin
        if home and chemin.startswith(home + "/"):
            return chemin
    return None


def sans_gestionnaire(etat):
    """Vrai quand aucun gestionnaire utilisateur ne tourne : systemctl
    --user ne répond pas ET aucun processus « systemd --user » n'est
    trouvé. Un drop-in de user.conf.d n'y serait lu par personne."""
    return etat.get("lecture_ok") is False and etat.get("manager_hard") is None


def plan_session(etat, soft, hard, dossier_tmp, stamp):
    """Plan d'un drop-in systemd --user qui fixe DefaultLimitNOFILE=soft:hard,
    au format de system_plan. Il ne vaut que pour les sessions ouvertes
    après coup.

    Refus, dans l'ordre : bad-value (soft ou hard None), no-user-manager
    (sans_gestionnaire), below-floor (soft < 1024 ou hard < 4096),
    soft-above-hard, above-manager-hard (details.max). Avertissements :
    lower-session ou unknown-current, manager-unknown (la hard du
    gestionnaire ne se lit pas : un dépassement serait rabattu sans
    refus), select-soft (soft > 1024 : select() casse), big-soft (soft >
    65536), overridden (details path : un fichier postérieur l'emporte),
    open-sessions, linger (le gestionnaire survit aux sessions), puis
    relogin. details.revert défait le drop-in. Sous NixOS, reason vaut
    « nixos » et nix porte l'extrait."""
    details = {"soft": soft, "hard": hard}

    if soft is None or hard is None:
        return refus("bad-value", details)
    if sans_gestionnaire(etat):
        return refus("no-user-manager", details)
    if soft < PLANCHER_SOFT or hard < PLANCHER_HARD:
        return refus("below-floor", details)
    if soft > hard:
        return refus("soft-above-hard", details)
    plafond = etat.get("manager_hard")
    if plafond is not None and hard > plafond:
        details["max"] = plafond
        return refus("above-manager-hard", details)
    alertes = []
    if etat.get("lecture_ok") is False:
        alertes.append({"code": "unknown-current"})
    elif _plus_grand(etat.get("soft"), soft) or _plus_grand(etat.get("hard"), hard):
        alertes.append({"code": "lower-session"})
    if plafond is None:
        alertes.append({"code": "manager-unknown"})
    if soft > 1024:
        alertes.append({"code": "select-soft"})
    if soft > 65536:
        alertes.append({"code": "big-soft"})
    posterieur = _chemin_posterieur(etat)
    if posterieur:
        alertes.append({"code": "overridden", "path": posterieur})
    if etat.get("sessions", 0) > 1:
        alertes.append({"code": "open-sessions"})
    if etat.get("linger"):
        alertes.append({"code": "linger"})
    alertes.append({"code": "relogin"})
    contenu = f"[Manager]\nDefaultLimitNOFILE={soft}:{hard}\n"
    if etat.get("nix"):
        return resultat(
            True,
            "nixos",
            details,
            warnings=alertes,
            nix=(f'systemd.user.extraConfig = "DefaultLimitNOFILE={soft}:{hard}";'),
        )
    plan, files = system_plan.installer_fichier(
        etat,
        dossier_tmp,
        os.path.basename(DROPIN_SESSION),
        DROPIN_SESSION,
        contenu,
        stamp,
    )
    details["revert"] = [["sudo", "rm", "-f", DROPIN_SESSION]]
    if system_plan.existe(etat, DROPIN_SESSION):
        details["revert"].append(
            ["sudo", "mv", f"{DROPIN_SESSION}.bak-{stamp}", DROPIN_SESSION]
        )
    return resultat(details=details, plan=plan, files=files, warnings=alertes)


# Limite d'une application : une copie, dans les données du compte, du
# fichier qui la lance, où chaque commande passe par prlimit. Le bus de
# session et les menus du bureau lisent le dossier du compte avant celui du
# système ; un nom en double dans un dossier suivant est ignoré.
PRLIMIT = "/usr/bin/prlimit"
# Début de la première ligne de toute copie écrite ici : elle reconnaît les
# copies d'ERPLibre, à marquer et à retirer, parmi celles faites à la main.
# Une copie du fichier du système y ajoute « sha256=<empreinte> » de ce
# fichier : une mise à jour du paquet qui le change se voit.
MARQUE_APPLI = "# erplibre-nofile: prlimit --nofile"
RECHARGER_BUS = [
    "busctl",
    "--user",
    "call",
    "org.freedesktop.DBus",
    "/org/freedesktop/DBus",
    "org.freedesktop.DBus",
    "ReloadConfig",
]
_APPLICATIONS = "/usr/share/applications"
_SERVICES = "/usr/share/dbus-1/services"


def _donnees(home):
    """Le dossier des données du compte : <home>/.local/share quand home
    est donné, sinon $XDG_DATA_HOME, sinon ~/.local/share."""
    if home is not None:
        return os.path.join(home, ".local", "share")
    return os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")


def _groupe(texte, groupe):
    """{clé: valeur} du groupe [groupe] d'un fichier .desktop ou .service ;
    la première occurrence d'une clé l'emporte."""
    valeurs, dedans = {}, False
    for ligne in (texte or "").splitlines():
        ligne = ligne.strip()
        if ligne.startswith("["):
            dedans = ligne == f"[{groupe}]"
        elif dedans and "=" in ligne and not ligne.startswith("#"):
            cle, _, valeur = ligne.partition("=")
            valeurs.setdefault(cle.strip(), valeur.strip())
    return valeurs


def _vrai(valeurs, cle):
    "Vrai si la clé booléenne `cle` vaut « true »."
    return valeurs.get(cle, "").lower() == "true"


def _id_valide(app_id):
    """Vrai si `app_id` nomme un fichier d'un dossier, sans en sortir."""
    return bool(app_id) and "/" not in app_id and not app_id.startswith(".")


def _enveloppe(exec_):
    "Vrai si la commande `exec_` commence déjà par prlimit."
    mots = exec_.split()
    return bool(mots) and os.path.basename(mots[0]) == "prlimit"


def _source(nom, dossier_compte, dossier_systeme, racine):
    """(chemin, texte) du fichier `nom` de l'application : celui du compte
    d'abord, puis celui du système sous racine ; (None, None) sans
    fichier lisible."""
    for chemin in (
        os.path.join(dossier_compte, nom),
        system_plan.sous(racine, os.path.join(dossier_systeme, nom)),
    ):
        texte = _lire(chemin)
        if texte is not None:
            return chemin, texte
    return None, None


def _empreinte(texte):
    "Le sha256 hexadécimal de `texte` encodé en UTF-8."
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


def _marque(texte):
    """Ce que dit la première ligne d'une copie : None si elle n'est pas
    d'ERPLibre (pas de MARQUE_APPLI), sinon l'empreinte de sa source
    système (« sha256=… »), ou "" sans empreinte."""
    if texte is None:
        return None
    ligne = texte.split("\n", 1)[0]
    if ligne == MARQUE_APPLI:
        return ""
    if not ligne.startswith(MARQUE_APPLI + " "):
        return None
    for mot in ligne[len(MARQUE_APPLI) :].split():
        if mot.startswith("sha256="):
            return mot[len("sha256=") :]
    return ""


def _notre_copie(app_id, donnees):
    """Le chemin de la copie d'ERPLibre de l'application (service D-Bus ou
    .desktop du compte, première ligne MARQUE_APPLI), ou None."""
    for chemin in (
        os.path.join(donnees, "dbus-1", "services", f"{app_id}.service"),
        os.path.join(donnees, "applications", f"{app_id}.desktop"),
    ):
        if _marque(_lire(chemin)) is not None:
            return chemin
    return None


def _source_changee(copie, racine):
    """Vrai si la copie d'ERPLibre `copie` porte l'empreinte de sa source
    système et que ce fichier, sous `racine`, diffère désormais ou a
    disparu : la copie masque alors la mise à jour du paquet. Faux sans
    empreinte (copie du fichier du compte, ou d'avant l'empreinte)."""
    attendue = _marque(_lire(copie))
    if not attendue:
        return False
    dossier = _SERVICES if copie.endswith(".service") else _APPLICATIONS
    systeme = _lire(
        system_plan.sous(racine, os.path.join(dossier, os.path.basename(copie)))
    )
    return systeme is None or _empreinte(systeme) != attendue


def _nom(entree, langue):
    """Le nom d'une entrée .desktop dans la langue `langue` (« fr_CA »,
    « fr » ou None) : Name[<langue>], puis Name[<langue courte>], puis
    Name ; None sans aucun."""
    cles = []
    if langue:
        cles.append(f"Name[{langue}]")
        court = langue.split("_")[0]
        if court != langue:
            cles.append(f"Name[{court}]")
    cles.append("Name")
    for cle in cles:
        if entree.get(cle):
            return entree[cle]
    return None


def applications(racine="/", home=None, langue=None):
    """Les applications visibles, triées par nom sans casse : une liste de
    {id, nom, dbus, enveloppee}. Un .desktop du compte cache celui du
    système de même id ; NoDisplay ou Hidden l'excluent, comme un Type
    autre qu'Application. nom est le Name de `langue` (_nom), à défaut
    l'id. dbus dit si l'application est activée par son service D-Bus,
    enveloppee si une copie d'ERPLibre la lance, source_changee si le
    fichier système copié a changé depuis (_source_changee)."""
    donnees = _donnees(home)
    fichiers = {}
    for dossier in (
        system_plan.sous(racine, _APPLICATIONS),
        os.path.join(donnees, "applications"),
    ):
        try:
            noms = os.listdir(dossier)
        except OSError:
            continue
        for nom in noms:
            if nom.endswith(".desktop"):
                fichiers[nom[: -len(".desktop")]] = os.path.join(dossier, nom)
    apps = []
    for app_id, chemin in fichiers.items():
        entree = _groupe(_lire(chemin), "Desktop Entry")
        if not entree or _vrai(entree, "NoDisplay") or _vrai(entree, "Hidden"):
            continue
        if entree.get("Type", "Application") != "Application":
            continue
        service, _ = _source(
            f"{app_id}.service",
            os.path.join(donnees, "dbus-1", "services"),
            _SERVICES,
            racine,
        )
        copie = _notre_copie(app_id, donnees)
        apps.append(
            {
                "id": app_id,
                "nom": _nom(entree, langue) or app_id,
                "dbus": _vrai(entree, "DBusActivatable") and bool(service),
                "enveloppee": copie is not None,
                "source_changee": copie is not None and _source_changee(copie, racine),
            }
        )
    return sorted(apps, key=lambda a: (a["nom"].casefold(), a["id"]))


def _prefixer(texte, soft, empreinte=None):
    """`texte` précédé de MARQUE_APPLI, suivie de « sha256=empreinte »
    quand elle est donnée, la commande de chaque clé Exec, espaces autour
    de « = » compris, préfixée de « PRLIMIT --nofile=soft: »."""
    marque = MARQUE_APPLI
    if empreinte:
        marque += f" sha256={empreinte}"
    lignes = [marque]
    for ligne in texte.splitlines():
        cle, sep, commande = ligne.partition("=")
        if sep and cle.strip() == "Exec":
            ligne = f"Exec={PRLIMIT} --nofile={soft}: {commande.strip()}"
        lignes.append(ligne)
    return "\n".join(lignes) + "\n"


def plan_appli(app_id, soft, racine, home, dossier_tmp, stamp, hard=None):
    """Plan qui lance toujours l'application `app_id` sous la limite soft
    `soft`, au format de system_plan, sans sudo ni /etc : tout s'écrit dans
    les données du compte (_donnees(home)), et se défait en supprimant le
    fichier.

    Une application DBusActivatable dont le service D-Bus existe ignore
    l'Exec= de son .desktop : la copie est alors celle du service, dans
    dbus-1/services, et le bus est rechargé. Sinon c'est le .desktop, dans
    applications. Un fichier du compte déjà en place, qui n'est pas d'ERPLibre,
    est gardé de côté (.bak-<stamp>) et sert de source. La copie commence
    par MARQUE_APPLI, suivie de l'empreinte de la source quand c'est le
    fichier du système (voir _source_changee).

    Refus, dans l'ordre : no-desktop (pas de .desktop lisible pour cet id,
    ou sans commande), already-wrapped (copie d'ERPLibre, ou commande qui
    commence déjà par prlimit), systemd-service (le service est lancé par
    son unité systemd, qui ignore Exec=), below-floor (soft < 1024),
    soft-above-hard (soft au-delà de `hard`, la hard dont l'application
    hérite, quand elle est donnée : prlimit refuserait de la lancer).
    Mises en garde : close-all-windows, puis select-soft (soft > 1024).
    details.revert défait la copie."""
    details = {"id": app_id, "soft": soft}
    if not _id_valide(app_id):
        return refus("no-desktop", details)
    donnees = _donnees(home)
    if _notre_copie(app_id, donnees):
        return refus("already-wrapped", details)
    chemin_desktop, desktop = _source(
        f"{app_id}.desktop",
        os.path.join(donnees, "applications"),
        _APPLICATIONS,
        racine,
    )
    entree = _groupe(desktop, "Desktop Entry")
    dossier_services = os.path.join(donnees, "dbus-1", "services")
    chemin_service, service = _source(
        f"{app_id}.service", dossier_services, _SERVICES, racine
    )
    dbus = _vrai(entree, "DBusActivatable") and service is not None
    if dbus:
        valeurs = _groupe(service, "D-BUS Service")
        texte, dossier, nom = service, dossier_services, f"{app_id}.service"
        source = chemin_service
    else:
        valeurs = entree
        texte, nom = desktop, f"{app_id}.desktop"
        dossier = os.path.join(donnees, "applications")
        source = chemin_desktop
    if not valeurs.get("Exec"):
        return refus("no-desktop", details)
    if _enveloppe(valeurs["Exec"]):
        return refus("already-wrapped", details)
    if dbus and valeurs.get("SystemdService"):
        return refus("systemd-service", details)
    if soft < PLANCHER_SOFT:
        return refus("below-floor", details)
    if hard is not None and soft > hard:
        return refus("soft-above-hard", details)
    dest = os.path.join(dossier, nom)
    tmp = os.path.join(dossier_tmp, nom)
    # Seule une source système reçoit son empreinte : le fichier du compte,
    # gardé de côté, n'a pas de mise à jour de paquet à signaler.
    empreinte = None if source == dest else _empreinte(texte)
    plan, revert = [], [["rm", "-f", dest]]
    if os.path.lexists(dest):
        plan.append(["cp", "-a", dest, f"{dest}.bak-{stamp}"])
        revert.append(["mv", f"{dest}.bak-{stamp}", dest])
    plan.append(["install", "-D", "-m", "0644", tmp, dest])
    if dbus:
        plan.append(RECHARGER_BUS)
        revert.append(RECHARGER_BUS)
    details.update(path=dest, revert=revert)
    alertes = [{"code": "close-all-windows"}]
    if soft > 1024:
        alertes.append({"code": "select-soft"})
    return resultat(
        details=details,
        plan=plan,
        files={tmp: _prefixer(texte, soft, empreinte)},
        warnings=alertes,
    )


def plan_retrait_appli(app_id, home=None):
    """Plan qui retire la copie d'ERPLibre de l'application `app_id` et
    remet en place le dernier fichier gardé de côté (.bak-*), puis recharge
    le bus pour un service D-Bus. Sans copie d'ERPLibre, le plan est vide."""
    details = {"id": app_id}
    chemin = _notre_copie(app_id, _donnees(home)) if _id_valide(app_id) else None
    if chemin is None:
        return resultat(details=details)
    plan = [["rm", "-f", chemin]]
    dossier, nom = os.path.split(chemin)
    try:
        gardes = sorted(f for f in os.listdir(dossier) if f.startswith(nom + ".bak-"))
    except OSError:
        gardes = []
    if gardes:
        plan.append(["mv", os.path.join(dossier, gardes[-1]), chemin])
    if chemin.endswith(".service"):
        plan.append(RECHARGER_BUS)
    details["path"] = chemin
    return resultat(
        details=details, plan=plan, warnings=[{"code": "close-all-windows"}]
    )
