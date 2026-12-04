#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le journal systemd : construction des requêtes journalctl, lecture des
entrées JSON, filtre et regroupement.

Le module ne contient aucune phrase affichée : le menu traduit et affiche.
Les lectures sont paresseuses, une entrée à la fois, pour qu'un démon qui
inonde le journal ne charge pas toute la sortie en mémoire."""

import json
import os
import re
import subprocess
from datetime import datetime

from script.todo import system_conf, system_cpu, system_plan

# Noms nus, comme system_fd : un test qui relit les codes dans l'AST les
# trouve par func.id.
from script.todo.system_plan import refus, resultat

RECHERCHES = {
    "oom": (
        "Out of memory|oom-kill|invoked oom-killer|Killed process|"
        "due to memory pressure|oom_reaper|OOM killer"
    ),
    "fd": "Too many open files|Trop de fichiers ouverts|EMFILE|ENFILE",
    "crash": "segfault|SIGSEGV|SIGABRT|core dumped|general protection",
}

PERIODES = ("1h", "24h", "today", "boot", "prev-boot", "range")

_LIGNES_DEFAUT = 200
_DELAI_SONDE = 5
# La correspondance qui retient les messages du noyau, sur toute période.
_NOYAU = "_TRANSPORT=kernel"


def lire_date(texte, maintenant):
    """Lit `AAAA-MM-JJ HH:MM` ou `HH:MM` (le jour de `maintenant`) et rend
    `AAAA-MM-JJ HH:MM:00`, ou None si le texte n'est pas une date valide."""
    texte = (texte or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%H:%M"):
        try:
            d = datetime.strptime(texte, fmt)
        except ValueError:
            continue
        if fmt == "%H:%M":
            d = d.replace(
                year=maintenant.year,
                month=maintenant.month,
                day=maintenant.day,
            )
        return d.strftime("%Y-%m-%d %H:%M:00")
    return None


def _argv(params, grep_ok, sortie):
    """Assemble la commande : portée, période, priorité, puis sortie et
    recherche, enfin `--no-pager -q`. `sortie` vaut `json` ou `short-iso`.

    La portée noyau est la correspondance `_TRANSPORT=kernel` et non `-k` :
    `-k` implique `-b`, et une période plus longue que le démarrage en
    cours y serait ignorée sans un mot.

    Lève ValueError pour la période « range » sans `debut` et la recherche
    « app » sans `app` : la valeur manquante s'écrirait sinon « None »
    dans l'argv."""
    if params.get("periode") == "range" and not params.get("debut"):
        raise ValueError("range without a start")
    if params.get("recherche") == "app" and not params.get("app"):
        raise ValueError("app search without a program")
    a = ["journalctl"]
    portee = params.get("portee")
    if portee == "user":
        a.append("--user")
    elif portee == "kernel":
        a.append(_NOYAU)
    periode = params.get("periode")
    if periode == "1h":
        a.append("--since=-1h")
    elif periode == "24h":
        a.append("--since=-24h")
    elif periode == "today":
        a.append("--since=today")
    elif periode == "boot":
        a.append("-b")
    elif periode == "prev-boot":
        a += ["-b", "-1"]
    elif periode == "range":
        a.append("--since=%s" % params.get("debut"))
        if params.get("fin"):
            a.append("--until=%s" % params["fin"])
    if params.get("priorite"):
        a += ["-p", params["priorite"]]
    recherche = params.get("recherche")
    if not recherche:
        a += ["-o", sortie, "-n", str(params.get("lignes") or _LIGNES_DEFAUT)]
    else:
        a += ["-o", sortie]
        motif = None
        if recherche == "app":
            a.append("SYSLOG_IDENTIFIER=%s" % params.get("app"))
        elif recherche == "libre":
            motif = params.get("motif")
        else:
            motif = RECHERCHES[recherche]
        if motif is not None and grep_ok:
            # --grep est sensible à la casse dès qu'une majuscule paraît
            # dans le motif ; --case-sensitive=no uniformise.
            a += ["--grep=%s" % motif, "--case-sensitive=no"]
    a += ["--no-pager", "-q"]
    return a


def argv(params, grep_ok):
    """Commande journalctl exécutée : sans recherche, une sortie `short-iso`
    bornée par `lignes` ; avec recherche, une sortie JSON que `entrees`
    relit. Sans `--grep` disponible, le motif reste à appliquer par
    `filtrer`."""
    return _argv(params, grep_ok, "json" if params.get("recherche") else "short-iso")


def argv_lisible(params):
    """La même commande en `short-iso`, avec `--grep` : celle que
    l'utilisateur peut recopier dans un terminal."""
    return _argv(params, True, "short-iso")


def grep_disponible(lancer=subprocess.run):
    """Vrai si journalctl sait filtrer par motif. Une build sans PCRE2 le
    dit sur stderr ; le code de sortie ne départage pas, car « aucune
    correspondance » rend aussi 1."""
    cmd = [
        "journalctl",
        "--user",
        "-q",
        "--no-pager",
        "--grep=x",
        "--since=now",
        "--until=now",
    ]
    env = dict(os.environ, LC_ALL="C")
    try:
        r = lancer(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            env=env,
            timeout=_DELAI_SONDE,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    err = (r.stderr or "").lower()
    return "without pattern matching" not in err and "pcre" not in err


def _message(valeur):
    """MESSAGE vaut un texte, une liste d'octets (contenu non UTF-8) ou
    None (champ au-delà de la taille maximale)."""
    if valeur is None:
        return ""
    if isinstance(valeur, list):
        try:
            return bytes(valeur).decode("utf-8", errors="replace")
        except (TypeError, ValueError):
            return ""
    return str(valeur)


def entrees(lignes):
    """Itère les entrées d'une sortie `-o json` (un objet par ligne), avec
    MESSAGE normalisé en texte. Une ligne illisible est ignorée."""
    for brut in lignes:
        brut = brut.strip()
        if not brut:
            continue
        try:
            e = json.loads(brut)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        e["MESSAGE"] = _message(e.get("MESSAGE"))
        yield e


def filtrer(entrees, regex):
    """Écarte les lignes du service de surveillance (identifiant syslog
    system_watch.IDENT : elles citent les motifs recherchés), puis garde
    celles dont MESSAGE correspond à `regex` (sans tenir compte de la
    casse). La regex est compilée une fois ; une regex invalide lève
    `re.error`, que l'appelant attrape."""
    # Import à l'appel : system_watch importe system_crash, qui importe ce
    # module ; au premier niveau, la boucle laisserait system_crash à
    # moitié défini.
    from script.todo import system_watch

    motif = re.compile(regex, re.IGNORECASE) if regex else None
    for e in entrees:
        if e.get("SYSLOG_IDENTIFIER") == system_watch.IDENT:
            continue
        if motif is not None and not motif.search(e.get("MESSAGE") or ""):
            continue
        yield e


def _micros(valeur):
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


def regrouper(entrees):
    """Regroupe par (programme, pid) en un seul passage, à mémoire bornée
    par le nombre de groupes. Chaque groupe rend nombre, première et
    dernière date (µs, None si aucune entrée du groupe n'en porte) et le
    premier message, toujours du texte, même pour une entrée que `entrees`
    n'a pas normalisée ; tri par nombre décroissant, puis programme."""
    groupes = {}
    for e in entrees:
        programme = e.get("SYSLOG_IDENTIFIER") or e.get("_COMM") or ""
        cle = (programme, e.get("_PID"))
        t = _micros(e.get("__REALTIME_TIMESTAMP"))
        g = groupes.get(cle)
        if g is None:
            groupes[cle] = {
                "programme": programme,
                "pid": e.get("_PID"),
                "nombre": 1,
                "premiere": t,
                "derniere": t,
                "exemple": _message(e.get("MESSAGE")),
            }
            continue
        g["nombre"] += 1
        if t is not None:
            if g["premiere"] is None or t < g["premiere"]:
                g["premiere"] = t
            if g["derniere"] is None or t > g["derniere"]:
                g["derniere"] = t
    return sorted(groupes.values(), key=lambda g: (-g["nombre"], g["programme"]))


# Ce que journalctl écrit, sous LC_ALL=C, à un compte hors des groupes
# adm, systemd-journal et wheel : il ne lit que ses propres fichiers, et
# sort pourtant avec le code 0. `-q` masque cette ligne.
_INDICE_PARTIEL = "not seeing messages from other users"


def droits(lancer=subprocess.run, portee=None):
    """Dit quels journaux l'utilisateur courant lit : {portée: bool} pour
    la seule `portee` donnée (« user », « system » ou « kernel »), pour les
    trois sans elle. `journalctl -n1` sous LC_ALL=C : une erreur, un délai
    dépassé ou un code non nul veut dire illisible. Le système et le noyau
    se sondent sans `-q`, et la mention « not seeing messages from other
    users » (sortie ou erreur, sans tenir compte de la casse) veut dire
    illisible malgré un code 0 : le compte ne voit alors que ses propres
    entrées. Le journal --user est toujours le sien : la mention n'y
    compte pas."""
    sondes = {
        "user": ["--user", "-q"],
        "system": [],
        "kernel": [_NOYAU],
    }
    if portee is not None:
        sondes = {portee: sondes[portee]}
    env = dict(os.environ, LC_ALL="C")
    res = {}
    for nom, opts in sondes.items():
        cmd = ["journalctl"] + opts + ["-n1", "--no-pager"]
        try:
            r = lancer(
                cmd,
                capture_output=True,
                text=True,
                errors="replace",
                env=env,
                timeout=_DELAI_SONDE,
            )
        except (OSError, subprocess.SubprocessError):
            res[nom] = False
            continue
        texte = f"{r.stdout or ''}\n{r.stderr or ''}".lower()
        partiel = nom != "user" and _INDICE_PARTIEL in texte
        res[nom] = r.returncode == 0 and not partiel
    return res


DROPIN_STORAGE = "/etc/systemd/journald.conf.d/erplibre-persistent.conf"
DROPIN_TAILLE = "/etc/systemd/journald.conf.d/erplibre-size.conf"

_PRINCIPAL = "systemd/journald.conf"
_UNITES = {"B": 1, "K": 2**10, "M": 2**20, "G": 2**30, "T": 2**40}
_PLAFOND_DEFAUT = 4 * 2**30
_RE_TAILLE = re.compile(r"^([0-9]+)([KMG])$")
_RE_USAGE = re.compile(r"take up ([0-9]+(?:\.[0-9]+)?)([BKMGT])\b")
_RESTART = ["sudo", "systemctl", "restart", "systemd-journald"]


def _octets_usage(texte):
    """Les octets de « take up 1.2G in the file system » (multiples de
    1024, décimales permises), ou None si la taille n'y figure pas."""
    m = _RE_USAGE.search(texte or "")
    if not m:
        return None
    return int(float(m.group(1)) * _UNITES[m.group(2)])


def _sonde(lancer, args):
    """La sortie standard de `journalctl <args>` sous LC_ALL=C, ou None
    sur erreur, délai dépassé ou code non nul."""
    cmd = ["journalctl", "--no-pager", "-q"] + args
    try:
        r = lancer(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            env=dict(os.environ, LC_ALL="C"),
            timeout=_DELAI_SONDE,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _compter_boots(listing):
    """Le nombre de lignes de `--list-boots` dont le premier mot est un
    entier, l'IDX : l'en-tête et le pied que certaines versions écrivent
    malgré `-q` ne comptent pas. `--no-legend` les retirerait, mais des
    versions récentes de journalctl refusent cette option."""
    n = 0
    for ligne in listing.splitlines():
        mots = ligne.split()
        if mots and re.fullmatch(r"[+-]?[0-9]+", mots[0]):
            n += 1
    return n


def etat_persistance(racine="/", lancer=subprocess.run):
    """L'état de la persistance du journal sous `racine` : dossier
    /var/log/journal, Storage et son fichier, nombre de boots, usage en
    octets, espace libre et taille du système de fichiers de /var/log,
    max_defaut (min de 10 % du système de fichiers et 4 Gio),
    SystemMaxUse effectif et nix. storage_setters et max_use_setters sont
    les fichiers qui fixent Storage et SystemMaxUse, de system_conf.setters.
    Une sonde qui échoue donne None ; rien ne lève."""
    sous = system_conf._sous
    stor = system_conf.setters(racine, _PRINCIPAL, "Journal", "Storage")
    taille = system_conf.setters(racine, _PRINCIPAL, "Journal", "SystemMaxUse")
    listing = _sonde(lancer, ["--list-boots"])
    usage = _sonde(lancer, ["--disk-usage"])
    libre = taille_fs = max_defaut = None
    for chemin in (sous(racine, "/var/log"), racine):
        try:
            st = os.statvfs(chemin)
        except OSError:
            continue
        libre = st.f_bavail * st.f_frsize
        taille_fs = st.f_blocks * st.f_frsize
        max_defaut = min(taille_fs // 10, _PLAFOND_DEFAUT)
        break
    return {
        "dossier": os.path.isdir(sous(racine, "/var/log/journal")),
        "storage": system_conf.valeur(stor),
        "storage_source": stor[-1]["path"] if stor else None,
        "storage_setters": stor,
        "boots": None if listing is None else _compter_boots(listing),
        "usage": None if usage is None else _octets_usage(usage),
        "libre": libre,
        "taille_fs": taille_fs,
        "max_defaut": max_defaut,
        "max_use": system_conf.valeur(taille),
        "max_use_setters": taille,
        "nix": system_cpu.gestionnaire() == "nix",
        "racine": racine,
    }


def persistant(etat):
    """Vrai quand le journal survit au redémarrage : Storage=persistent,
    ou Storage absent ou auto avec /var/log/journal présent."""
    storage = etat.get("storage")
    return storage == "persistent" or (
        storage in (None, "auto") and bool(etat.get("dossier"))
    )


def _posterieur(setters, dropin):
    """Le premier fichier de `setters` (de system_conf.setters) qui
    s'applique après le drop-in `dropin` : un drop-in de journald.conf.d,
    d'un répertoire quelconque, dont le nom trie après le sien ; None
    sinon. Le fichier principal s'applique avant tout drop-in, et un
    fichier de même nom dans un autre répertoire est masqué par celui de
    /etc."""
    nom = os.path.basename(dropin)
    for setter in setters or ():
        dossier, fichier = os.path.split(setter["path"])
        if dossier.endswith("/journald.conf.d") and fichier > nom:
            return setter["path"]
    return None


def plan_persistance(etat, max_use="500M", *, dossier_tmp, stamp):
    """Plan qui rend le journal persistant et en plafonne la taille, au
    format de system_plan. `dossier_tmp` reçoit les fichiers que « sudo
    install » relit : l'appelant le crée privé, jamais dans le /tmp
    partagé où son chemin se devinerait. `stamp` date les sauvegardes
    `.bak-`. `max_use` suit `^[0-9]+[KMG]$`, sinon reason
    « bad-size ». Storage volatile ou none : drop-in Storage=persistent ;
    sinon, sauf déjà persistant, mkdir et systemd-tmpfiles du dossier. Le
    drop-in SystemMaxUse suit. journald ne lit ses drop-ins qu'à son
    démarrage : le plan finit toujours par un restart de journald, puis
    par `journalctl --flush`, qui verse le journal de /run dans /var une
    fois la persistance appliquée. Avertissements,
    dans l'ordre : already-persistent ; low-space (libre < 4 × max_use),
    ou space-unknown quand l'espace libre n'a pu se lire ; puis, hors
    NixOS, overridden (avec key et path) pour chaque clé écrite par un
    drop-in d'ERPLibre qu'un drop-in trié après le sien refixe : Storage
    si le plan l'écrit, SystemMaxUse toujours. Sous NixOS, reason
    « nixos » et nix porte l'extrait."""
    m = _RE_TAILLE.match(max_use or "")
    if not m:
        return refus("bad-size")
    octets = int(m.group(1)) * _UNITES[m.group(2)]
    alertes = []
    if persistant(etat):
        alertes.append({"code": "already-persistent"})
    libre = etat.get("libre")
    if libre is None:
        alertes.append({"code": "space-unknown"})
    elif libre < 4 * octets:
        alertes.append({"code": "low-space"})
    if etat.get("nix"):
        return resultat(
            True,
            "nixos",
            warnings=alertes,
            nix=(
                'services.journald.storage = "persistent";\n'
                f'services.journald.extraConfig = "SystemMaxUse={max_use}";'
            ),
        )
    plan, files = [], {}
    ecrit = etat.get("storage") in ("volatile", "none")
    for cle, setters, dropin, compte in (
        ("Storage", etat.get("storage_setters"), DROPIN_STORAGE, ecrit),
        ("SystemMaxUse", etat.get("max_use_setters"), DROPIN_TAILLE, True),
    ):
        chemin = _posterieur(setters, dropin) if compte else None
        if chemin:
            alertes.append({"code": "overridden", "key": cle, "path": chemin})
    if ecrit:
        p, f = system_plan.installer_fichier(
            etat,
            dossier_tmp,
            os.path.basename(DROPIN_STORAGE),
            DROPIN_STORAGE,
            "[Journal]\nStorage=persistent\n",
            stamp,
        )
        plan += p
        files.update(f)
    elif not persistant(etat):
        plan.append(["sudo", "mkdir", "-p", "/var/log/journal"])
        plan.append(
            [
                "sudo",
                "systemd-tmpfiles",
                "--create",
                "--prefix",
                "/var/log/journal",
            ]
        )
    p, f = system_plan.installer_fichier(
        etat,
        dossier_tmp,
        os.path.basename(DROPIN_TAILLE),
        DROPIN_TAILLE,
        f"[Journal]\nSystemMaxUse={max_use}\n",
        stamp,
    )
    plan += p
    files.update(f)
    plan.append(list(_RESTART))
    plan.append(["sudo", "journalctl", "--flush"])
    return resultat(True, plan=plan, files=files, warnings=alertes)


def plan_annuler_persistance(etat):
    """Plan qui retire les deux drop-ins présents sous la racine de
    `etat`, puis redémarre journald si l'un d'eux a été retiré ; aucun
    présent donne un plan vide. Sous NixOS, reason « nixos » et nix porte
    l'extrait qui rend les défauts."""
    if etat.get("nix"):
        return resultat(
            True,
            "nixos",
            nix=(
                "# Remove services.journald.storage and "
                "services.journald.extraConfig to restore the defaults."
            ),
        )
    plan = [
        ["sudo", "rm", "-f", d]
        for d in (DROPIN_STORAGE, DROPIN_TAILLE)
        if system_plan.existe(etat, d)
    ]
    if plan:
        plan.append(list(_RESTART))
    return resultat(True, plan=plan)
