#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les plantages enregistrés par systemd-coredump : disponibilité, liste,
désignation précise d'un plantage, descripteurs ouverts au moment du
plantage et place pour le déboguer.

Le module ne contient aucune phrase affichée : il rend des faits et des
argv, le menu traduit et affiche. Rien n'y tourne en root ni ne modifie le
système.

Un plantage se désigne par l'intervalle d'une seconde de part et d'autre de
son `time` et par `COREDUMP_PID=` : le pid seul se réutilise sur une longue
période, et `COREDUMP_TIMESTAMP=<time>` ne correspond à aucune entrée, car
`time` est l'horodatage de l'entrée du journal et non celui du signal.
"""

import json
import os
import re
import shutil
import signal
import subprocess
from datetime import datetime

from script.todo import system_conf, system_cpu, system_fd, system_journal

_DELAI_LECTURE = 30
_MICRO = 1_000_000

# Les unités de format_bytes() de systemd, en multiples de 1024.
_UNITES = {
    "B": 1,
    "K": 1024,
    "M": 1024**2,
    "G": 1024**3,
    "T": 1024**4,
    "P": 1024**5,
    "E": 1024**6,
}
_RE_TAILLE = re.compile(r"([0-9]+(?:\.[0-9]+)?)([BKMGTPE])")
_RE_FD = re.compile(r"^([0-9]+):(.*)$")


def disponibilite(racine="/", lancer=subprocess.run):
    """Les trois conditions d'une liste utile, lues sous `racine` :
    `binaire` (chemin de coredumpctl ou None), `core_pattern` (le motif du
    noyau, ou None s'il est illisible), `par_systemd` (le motif passe par
    systemd-coredump ; sinon le noyau n'enregistre rien chez lui, même
    outil installé), `storage` (Storage= de coredump.conf effectif ; « none »
    garde les entrées sans fichier core, donc sans `debug`), et `nix`.
    `lancer` n'est pas appelé : tout se lit dans des fichiers."""
    sous = system_conf._sous
    try:
        with open(
            sous(racine, "/proc/sys/kernel/core_pattern"),
            encoding="utf-8",
            errors="replace",
        ) as f:
            motif = f.read().strip()
    except OSError:
        motif = None
    stor = system_conf.setters(racine, "systemd/coredump.conf", "Coredump", "Storage")
    return {
        "binaire": shutil.which("coredumpctl"),
        "core_pattern": motif,
        "par_systemd": bool(
            motif and motif.startswith("|") and "systemd-coredump" in motif
        ),
        "storage": system_conf.valeur(stor),
        "nix": system_cpu.gestionnaire(sous(racine, "/etc/os-release")) == "nix",
    }


def nom_signal(numero):
    """Le nom du signal `numero` (« SIGABRT »), ou None s'il est inconnu
    du module `signal` de la plateforme."""
    try:
        return signal.Signals(numero).name
    except (TypeError, ValueError):
        return None


def _numero_signal(texte):
    """Le numéro d'un signal écrit en chiffres ou par son nom, ou None."""
    if texte.isdigit():
        return int(texte)
    try:
        return signal.Signals[texte].value
    except KeyError:
        return None


def _entier(valeur):
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


def _entree(time, pid, uid, gid, sig, corefile, exe, size):
    """Une entrée de lister() : les entiers convertis, le nom du signal
    ajouté."""
    sig = _entier(sig)
    return {
        "time": _entier(time),
        "pid": _entier(pid),
        "uid": _entier(uid),
        "gid": _entier(gid),
        "sig": sig,
        "signal": nom_signal(sig),
        "corefile": corefile,
        "exe": exe,
        "size": _entier(size),
    }


def _depuis_json(donnees):
    """Les entrées d'un tableau `--json=short` ; un élément qui n'est pas
    un objet, ou sans `time` ni `pid` entiers, est ignoré : il ne se
    désignerait pas par correspondance()."""
    res = [
        _entree(
            d.get("time"),
            d.get("pid"),
            d.get("uid"),
            d.get("gid"),
            d.get("sig"),
            d.get("corefile"),
            d.get("exe"),
            d.get("size"),
        )
        for d in donnees
        if isinstance(d, dict)
    ]
    return [e for e in res if e["time"] is not None and e["pid"] is not None]


def _octets(texte):
    """Les octets d'une taille de format_bytes() (« 1.5M », « 512B »), ou
    None pour « - », « n/a » ou tout autre texte."""
    m = _RE_TAILLE.fullmatch(texte)
    if not m:
        return None
    return int(float(m.group(1)) * _UNITES[m.group(2)])


def _depuis_texte(texte):
    """Les entrées de la sortie en colonnes, sous LC_ALL=C : TIME (jour,
    date, heure, fuseau), PID, UID, GID, SIG, COREFILE, EXE et, si l'en-tête
    ou la forme de la dernière colonne l'annonce, SIZE. L'heure est locale :
    elle se convertit par l'heure locale du processus, à la seconde. Une
    ligne qui ne se lit pas (en-tête, pied) est ignorée."""
    res = []
    avec_taille = None
    for ligne in texte.splitlines():
        mots = ligne.split()
        if mots and mots[0] == "TIME":
            avec_taille = mots[-1] == "SIZE"
            continue
        if len(mots) < 10:
            continue
        try:
            quand = datetime.strptime(mots[1] + " " + mots[2], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if not (mots[4].isdigit() and mots[5].isdigit()):
            continue
        reste = mots[9:]
        taille = None
        if len(reste) > 1 and (
            avec_taille
            or (
                avec_taille is None
                and (reste[-1] in ("-", "n/a") or _octets(reste[-1]) is not None)
            )
        ):
            taille = _octets(reste[-1])
            reste = reste[:-1]
        res.append(
            _entree(
                int(quand.timestamp()) * _MICRO,
                mots[4],
                mots[5],
                mots[6],
                _numero_signal(mots[7]),
                mots[8],
                " ".join(reste),
                taille,
            )
        )
    return res


def _lancer(lancer, cmd, delai=_DELAI_LECTURE):
    """Le résultat de `cmd` sous LC_ALL=C avec `delai` secondes au plus, le
    délai d'une lecture par défaut, ou None si la commande ne se lance pas
    ou dépasse le délai."""
    try:
        return lancer(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            env=dict(os.environ, LC_ALL="C"),
            timeout=delai,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _option_refusee(stderr):
    """Vrai quand coredumpctl dit ne pas connaître `--json` : un systemd
    trop ancien, dont la liste se relit en texte."""
    err = (stderr or "").lower()
    return "json" in err and (
        "unrecognized option" in err
        or "invalid option" in err
        or "unknown option" in err
    )


def _aucun(stderr):
    """Vrai quand un code 1 sans sortie veut dire « aucun plantage » :
    stderr vide (sous `-q`) ou qui le dit. Une autre erreur, un journal
    illisible par exemple, reste une erreur."""
    err = (stderr or "").strip().lower()
    return not err or "no coredumps found" in err


def lister(depuis, jusqua=None, lancer=subprocess.run, delai=None):
    """Les plantages depuis `depuis` (et jusqu'à `jusqua`), au format
    temporel de systemd (« -24h », « AAAA-MM-JJ HH:MM:SS »), du plus ancien
    au plus récent : [{time (µs), pid, uid, gid, sig, signal, corefile, exe,
    size}], size valant None si elle est inconnue.

    Aucun plantage : code 1 et stdout VIDE, qui rend [] ; json.loads ne
    reçoit jamais un texte vide. Une sortie qui n'est pas du JSON se lit en
    colonnes, et un coredumpctl qui refuse `--json` se relance sans
    l'option. Toute autre erreur rend None.

    `delai`, une fonction sans argument, donne le délai de chaque appel de
    coredumpctl au moment de le lancer : un appelant qui partage une
    échéance entre plusieurs lectures y rend le temps restant. Sans elle,
    chaque appel a _DELAI_LECTURE."""
    if delai is None:

        def delai():
            return _DELAI_LECTURE

    periode = ["--since=%s" % depuis]
    if jusqua:
        periode.append("--until=%s" % jusqua)
    base = ["coredumpctl", "list"]
    fin = ["--no-pager", "-q"] + periode
    r = _lancer(lancer, base + ["--json=short"] + fin, delai())
    if r is None:
        return None
    sortie = r.stdout or ""
    if r.returncode == 1 and not sortie.strip() and _option_refusee(r.stderr):
        r = _lancer(lancer, base + fin, delai())
        if r is None:
            return None
        sortie = r.stdout or ""
    if r.returncode == 1 and not sortie.strip():
        return [] if _aucun(r.stderr) else None
    if r.returncode != 0:
        return None
    if not sortie.strip():
        return []
    try:
        donnees = json.loads(sortie)
    except ValueError:
        return _depuis_texte(sortie)
    return _depuis_json(donnees) if isinstance(donnees, list) else None


def correspondance(entree):
    """Les arguments qui désignent ce plantage et lui seul, pour
    coredumpctl comme pour journalctl : la seconde de son `time`, plus ou
    moins une, et son pid."""
    s = entree["time"] // _MICRO
    return [
        "--since=@%d" % (s - 1),
        "--until=@%d" % (s + 1),
        "COREDUMP_PID=%d" % entree["pid"],
    ]


def argv_info(entree):
    """`coredumpctl info` du plantage, sans pager."""
    return ["coredumpctl", "info", "--no-pager"] + correspondance(entree)


def argv_debug(entree):
    """`coredumpctl debug` du plantage : interactif, il ne tourne que sous
    le compte de l'utilisateur."""
    return ["coredumpctl", "debug"] + correspondance(entree)


def argv_descripteurs(entree):
    """La lecture de l'entrée du journal du plantage, en JSON. Sans
    `--user` ni `--system`, journalctl fusionne tous les journaux que le
    compte peut lire.

    Sans `--all`, `-o json` écrit null tout champ de plus de 4096 octets ;
    `COREDUMP_OPEN_FDS` y passe dès quelques dizaines de descripteurs,
    c'est-à-dire justement quand un processus en manque. `--output-fields`
    restreint la sortie aux deux champs lus : sous `Storage=journal`, le
    champ `COREDUMP` porte le core entier, que `--all` recopierait sinon
    dans le JSON."""
    return [
        "journalctl",
        "-q",
        "--no-pager",
        "-o",
        "json",
        "--all",
        "--output-fields=COREDUMP_OPEN_FDS,COREDUMP_PROC_LIMITS",
        "-n1",
    ] + correspondance(entree)


def lire_descripteurs(champs):
    """{ouverts, soft, hard, types} d'une entrée de journal de plantage
    déjà décodée, ou None sans `COREDUMP_OPEN_FDS`.

    `COREDUMP_OPEN_FDS` porte, par descripteur, une ligne `N:cible` suivie
    de lignes `pos:`, `flags:`, `mnt_id:`… : seules les lignes `N:` comptent
    et leur cible se classe par system_fd.classer. Les limites viennent de
    la ligne « Max open files » de `COREDUMP_PROC_LIMITS`. Un champ vaut un
    texte, une liste d'octets (contenu non UTF-8) ou None (champ de plus
    de 4096 octets lu sans `--all`, voir argv_descripteurs)."""
    if champs.get("COREDUMP_OPEN_FDS") is None:
        return None
    fds = system_journal._message(champs.get("COREDUMP_OPEN_FDS"))
    limites = system_fd.lire_limites(
        system_journal._message(champs.get("COREDUMP_PROC_LIMITS"))
    )
    ouverts = 0
    types = {}
    for ligne in fds.splitlines():
        m = _RE_FD.match(ligne)
        if not m:
            continue
        ouverts += 1
        genre = system_fd.classer(m.group(2))[0]
        types[genre] = types.get(genre, 0) + 1
    return {
        "ouverts": ouverts,
        "soft": limites["soft"],
        "hard": limites["hard"],
        "types": types,
    }


def descripteurs_au_plantage(entree, lancer=subprocess.run):
    """Les descripteurs ouverts au plantage, de lire_descripteurs(), lus
    par argv_descripteurs() sous LC_ALL=C. None si la lecture échoue, ne
    trouve pas l'entrée ou que l'entrée ne porte pas les descripteurs."""
    r = _lancer(lancer, argv_descripteurs(entree))
    if r is None or r.returncode != 0:
        return None
    for champs in system_journal.entrees((r.stdout or "").splitlines()):
        return lire_descripteurs(champs)
    return None


def place_debug(entree, racine="/"):
    """{taille, libre_var_tmp, assez} : `coredumpctl debug` décompresse le
    core dans /var/tmp, lu sous `racine`. `assez` est vrai quand l'espace
    libre dépasse deux fois la taille, None quand la taille ou l'espace
    libre est inconnu."""
    taille = entree.get("size")
    try:
        st = os.statvfs(system_conf._sous(racine, "/var/tmp"))
        libre = st.f_bavail * st.f_frsize
    except OSError:
        libre = None
    assez = None
    if taille is not None and libre is not None:
        assez = libre > 2 * taille
    return {"taille": taille, "libre_var_tmp": libre, "assez": assez}
