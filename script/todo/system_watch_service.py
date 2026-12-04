#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le service systemd utilisateur de la surveillance : ses chemins, le
texte de ses deux unités, le choix de l'interpréteur qui lance la copie
figée, la lecture de son état et les plans qui l'installent, la régénèrent
ou la désinstallent.

Les unités vivent dans $XDG_CONFIG_HOME/systemd/user, la copie dans
$XDG_DATA_HOME/erplibre ; l'état et les réglages sont ceux que la copie lit
(system_watch_copie.chemins_surveillance). Le minuteur lance le service
2 min après le démarrage du gestionnaire utilisateur, puis 60 s après la
fin de chaque passage, à 10 s près.

Les plans ont la forme de system_plan et ne demandent jamais sudo : tout
s'écrit sous le compte. Ce module ne rend que des faits, des codes et des
argv, jamais une phrase ; seuls etat() et choisir_python() lancent des
commandes, par le `lancer` qu'on leur passe.
"""

import json
import os
import re
import subprocess

from script.todo import (
    system_cpu,
    system_plan,
    system_watch,
    system_watch_copie,
)

UNITE = system_watch.IDENT
SERVICE = UNITE + ".service"
TIMER = UNITE + ".timer"
COPIE = "system_watch.py"

PYTHONS = ("/usr/bin/python3", "/usr/local/bin/python3")
VERSION_MIN = (3, 8)
CODE_VERSION = "import sys; print(sys.version_info[:2])"
# Les dossiers qui trahissent un interpréteur d'environnement : un venv, un
# gestionnaire de versions ou un shim, qui ne tiennent que dans un shell
# préparé.
DOSSIERS_REFUSES = ("venv", ".venv", "shims", "mise", "pyenv", ".pyenv")

DELAI_SONDE = 5
DELAI_LECTURE = 30
# Le temps accordé à un passage (TimeoutStartSec) : les lectures de la copie
# partagent une échéance de system_watch.BUDGET_LECTURES_S, le reste couvre
# l'écriture de l'état et les envois.
DELAI_PASSAGE_S = 60
NB_ALERTES = 10
# La copie fait moins de 128 Kio : la lecture s'arrête bien au-delà.
TAILLE_MAX_LUE = 1 << 20

_RE_VERSION = re.compile(r"\((\d+), (\d+)\)")
# Ce qui oblige à mettre un argument d'ExecStart entre guillemets.
_RE_A_QUOTER = re.compile(r"[\s\"'\\;]")


def _base(environ, variable, defaut):
    """$variable si elle est absolue, sinon $HOME/defaut."""
    valeur = environ.get(variable) or ""
    if os.path.isabs(valeur):
        return valeur
    home = environ.get("HOME") or os.path.expanduser("~")
    return os.path.join(home, *defaut)


def chemins(environ=os.environ):
    """{copie, service, timer, etat, reglages} : la copie sous
    $XDG_DATA_HOME/erplibre, les unités sous $XDG_CONFIG_HOME/systemd/user,
    l'état et les réglages là où la copie les lit. Une variable XDG absente,
    vide ou relative prend son défaut sous $HOME."""
    donnees = _base(environ, "XDG_DATA_HOME", (".local", "share"))
    unites = os.path.join(
        _base(environ, "XDG_CONFIG_HOME", (".config",)), "systemd", "user"
    )
    res = {
        "copie": os.path.join(donnees, "erplibre", COPIE),
        "service": os.path.join(unites, SERVICE),
        "timer": os.path.join(unites, TIMER),
    }
    res.update(system_watch_copie.chemins_surveillance(environ))
    return res


# --- Les unités -------------------------------------------------------------


def argument_unite(valeur, executable=False):
    """`valeur` écrite comme un mot d'une ligne de commande d'unité : « % »
    doublé, pour que systemd n'y voie pas de spécificateur, et « $ »
    doublé hors de l'`executable`, seul mot où systemd ne substitue pas de
    variable ; puis des guillemets, avec « \\ » et « " » échappés, si un
    blanc, un guillemet, « \\ » ou « ; » s'y trouve. Un caractère de
    contrôle lève ValueError : il ouvrirait une nouvelle ligne du
    fichier."""
    if any(not c.isprintable() for c in valeur):
        raise ValueError(valeur)
    mot = valeur.replace("%", "%%")
    if not executable:
        mot = mot.replace("$", "$$")
    if _RE_A_QUOTER.search(mot):
        mot = '"' + mot.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return mot


def exec_start(python, copie):
    """La valeur d'ExecStart : `python -I copie --once`."""
    return " ".join(
        [
            argument_unite(python, executable=True),
            "-I",
            argument_unite(copie),
            "--once",
        ]
    )


def texte_service(python, copie):
    """Le texte de l'unité service : un passage de la copie par `python`,
    à basse priorité, borné en mémoire et en durée, sa sortie dans le
    journal sous l'identifiant de la surveillance. ValueError si un chemin
    porte un caractère de contrôle.

    Les entrées/sorties sont en best-effort au niveau le plus bas (7), et
    non en idle : sous une charge disque soutenue, celle que la
    vérification IO signale, la classe idle affame les lectures du journal
    jusqu'à l'expiration du passage."""
    return (
        "[Unit]\n"
        "Description=ERPLibre system watch\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={exec_start(python, copie)}\n"
        f"SyslogIdentifier={system_watch.IDENT}\n"
        "Nice=19\n"
        "IOSchedulingClass=best-effort\n"
        "IOSchedulingPriority=7\n"
        "CPUSchedulingPolicy=idle\n"
        "MemoryMax=100M\n"
        f"TimeoutStartSec={DELAI_PASSAGE_S}s\n"
    )


def texte_timer():
    """Le texte de l'unité minuteur. OnStartupSec compte depuis le
    démarrage du gestionnaire utilisateur (OnBootSec, compté depuis celui
    de la machine, serait déjà échu), OnUnitInactiveSec depuis la fin du
    passage précédent ; AccuracySec ramène l'écart à 10 s, contre une
    minute par défaut."""
    return (
        "[Unit]\n"
        "Description=ERPLibre system watch timer\n"
        "\n"
        "[Timer]\n"
        "OnStartupSec=2min\n"
        "OnUnitInactiveSec=60s\n"
        "AccuracySec=10s\n"
        "\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def lire_exec_start(texte):
    """La valeur de la première ligne ExecStart= de `texte`, ou None."""
    if not isinstance(texte, str):
        return None
    for ligne in texte.splitlines():
        cle, sep, valeur = ligne.strip().partition("=")
        if sep and cle.strip() == "ExecStart":
            return valeur.strip()
    return None


def mots_exec_start(valeur):
    """Les mots d'une valeur d'ExecStart, l'inverse d'argument_unite : un
    mot entre guillemets va jusqu'au guillemet non échappé, « \\x » y vaut
    « x » ; « %% » redevient « % », et « $$ » « $ » hors du premier
    mot."""
    mots, i, n = [], 0, len(valeur)
    while i < n:
        if valeur[i].isspace():
            i += 1
            continue
        mot = []
        if valeur[i] == '"':
            i += 1
            while i < n and valeur[i] != '"':
                if valeur[i] == "\\" and i + 1 < n:
                    i += 1
                mot.append(valeur[i])
                i += 1
            i += 1
        else:
            while i < n and not valeur[i].isspace():
                mot.append(valeur[i])
                i += 1
        mot = "".join(mot).replace("%%", "%")
        mots.append(mot.replace("$$", "$") if mots else mot)
    return mots


# --- L'interpréteur ---------------------------------------------------------


def _sous(chemin, dossier):
    dossier = dossier.rstrip(os.sep)
    return bool(dossier) and (chemin == dossier or chemin.startswith(dossier + os.sep))


def _environnement(reel):
    """Vrai si `reel` vit dans un venv (un dossier ou un pyvenv.cfg à côté
    de bin/) ou sous un gestionnaire de versions."""
    if set(reel.split(os.sep)) & set(DOSSIERS_REFUSES):
        return True
    racine = os.path.dirname(os.path.dirname(reel))
    return os.path.exists(os.path.join(racine, "pyvenv.cfg"))


def _version(lancer, reel):
    """(majeure, mineure) que rend `reel`, ou None."""
    try:
        r = lancer(
            [reel, "-I", "-c", CODE_VERSION],
            capture_output=True,
            text=True,
            errors="replace",
            env=dict(os.environ, LC_ALL="C"),
            timeout=DELAI_SONDE,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    m = _RE_VERSION.search(r.stdout or "") if r.returncode == 0 else None
    return (int(m.group(1)), int(m.group(2))) if m else None


def choisir_python(candidats=PYTHONS, home=None, lancer=subprocess.run):
    """Le premier candidat dont le chemin réel (realpath) est un exécutable
    qui ne vit ni sous `home` (mise, pyenv), ni dans un venv, ni sous un
    gestionnaire de versions ou un shim, et qui rend une version d'au moins
    3.8 en DELAI_SONDE s. None si aucun ne convient.

    Les vérifications portent sur le chemin réel, mais le candidat est
    rendu tel quel (/usr/bin/python3) : ExecStart ne fige pas une version
    mineure (python3.12), qu'une mise à jour de la distribution efface. Le
    gestionnaire utilisateur lance ce chemin sans le PATH ni
    l'environnement d'un shell."""
    home = os.path.expanduser("~") if home is None else home
    homes = {home, os.path.realpath(home)}
    for candidat in candidats:
        reel = os.path.realpath(candidat)
        if not (os.path.isfile(reel) and os.access(reel, os.X_OK)):
            continue
        if any(_sous(reel, h) for h in homes) or _environnement(reel):
            continue
        version = _version(lancer, reel)
        if version is not None and version >= VERSION_MIN:
            return candidat
    return None


# --- L'état -----------------------------------------------------------------


def _lancer(lancer, environ, cmd, delai):
    """Le résultat de `cmd` sous LC_ALL=C, ou None si elle ne se lance pas
    ou dépasse `delai`."""
    try:
        return lancer(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            env=dict(environ, LC_ALL="C"),
            timeout=delai,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _systemctl(lancer, environ, *args):
    """La sortie de `systemctl --user args`, sans blancs autour, ou None si
    la commande ne se lance pas. Un code non nul garde sa sortie :
    is-active et is-system-running disent l'état par leur texte aussi."""
    r = _lancer(lancer, environ, ["systemctl", "--user", *args], DELAI_SONDE)
    return None if r is None else (r.stdout or "").strip()


def _entier(valeur):
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


def _dernier(sortie):
    """{fin, code, resultat, duree_s} du dernier passage lu dans la sortie
    de `systemctl show` ; fin vaut None si le service n'a jamais fini.

    duree_s (en secondes) est l'écart des horodatages monotones de début
    et de fin du processus principal (µs) ; None si l'un manque ou vaut 0,
    ou si la fin précède le début : un passage en cours a commencé après
    la fin du précédent."""
    valeurs = {}
    for ligne in (sortie or "").splitlines():
        cle, sep, valeur = ligne.partition("=")
        if sep:
            valeurs[cle] = valeur.strip()
    if not valeurs:
        return None
    debut = _entier(valeurs.get("ExecMainStartTimestampMonotonic"))
    fin = _entier(valeurs.get("ExecMainExitTimestampMonotonic"))
    duree = None
    if debut and fin and fin >= debut:
        duree = (fin - debut) / 1e6
    return {
        "fin": valeurs.get("ExecMainExitTimestamp") or None,
        "code": _entier(valeurs.get("ExecMainStatus")),
        "resultat": valeurs.get("Result") or None,
        "duree_s": duree,
    }


def _alertes(sortie):
    """[{temps_us, message}] des entrées JSON du journal, une par ligne,
    dans leur ordre ; une ligne illisible est sautée. Un MESSAGE binaire
    (liste d'octets) se décode en UTF-8 avec remplacement."""
    res = []
    for ligne in (sortie or "").splitlines():
        try:
            entree = json.loads(ligne)
        except ValueError:
            continue
        if not isinstance(entree, dict):
            continue
        message = entree.get("MESSAGE")
        if isinstance(message, list):
            try:
                message = bytes(message).decode("utf-8", "replace")
            except (TypeError, ValueError):
                continue
        if not isinstance(message, str):
            continue
        try:
            temps = int(entree.get("__REALTIME_TIMESTAMP"))
        except (TypeError, ValueError):
            temps = None
        res.append({"temps_us": temps, "message": message})
    return res[-NB_ALERTES:]


def _lire_debut(chemin):
    try:
        with open(chemin, encoding="utf-8", errors="replace") as fh:
            return fh.read(TAILLE_MAX_LUE)
    except OSError:
        return None


def _linger(racine):
    import pwd

    try:
        nom = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return False
    return system_plan.existe(
        {"racine": racine}, os.path.join("/var/lib/systemd/linger", nom)
    )


def etat_fichiers(environ=os.environ):
    """La part de l'état qui se lit dans les fichiers, sans aucune
    commande : chemins ; service_present, timer_present ; copie_presente
    et copie_perimee (system_watch_copie.perimee, None sans copie) ;
    exec_start (la valeur lue dans l'unité installée), python (son premier
    mot) et python_present (None sans unité). installe() et perimee() s'y
    appliquent."""
    c = chemins(environ)
    service_present = os.path.isfile(c["service"])
    copie_presente = os.path.isfile(c["copie"])
    valeur = lire_exec_start(_lire_debut(c["service"])) if service_present else None
    mots = mots_exec_start(valeur) if valeur else []
    python = mots[0] if mots else None
    return {
        "chemins": c,
        "service_present": service_present,
        "timer_present": os.path.isfile(c["timer"]),
        "copie_presente": copie_presente,
        "copie_perimee": (
            system_watch_copie.perimee(_lire_debut(c["copie"]))
            if copie_presente
            else None
        ),
        "exec_start": valeur,
        "python": python,
        "python_present": (
            None if not service_present else bool(python) and os.access(python, os.X_OK)
        ),
    }


def installe(etat):
    """Vrai si la surveillance est installée : l'unité du service ou celle
    du minuteur existe. La définition qu'appliquent le menu, le Bilan de
    santé, le Diagnostic et la question d'ouverture de TODO ; une copie
    seule n'est lancée par rien."""
    return bool(etat.get("service_present") or etat.get("timer_present"))


def perimee(etat):
    """Vrai si la copie de la surveillance est à régénérer : elle manque,
    ou system_watch_copie.perimee la dit périmée. Ne dit rien de
    l'installation : les appelants le combinent avec installe()."""
    return not etat.get("copie_presente") or bool(etat.get("copie_perimee"))


def etat(lancer=subprocess.run, environ=os.environ, racine="/"):
    """L'état de la surveillance installée, lu sans rien changer.

    Les clés d'etat_fichiers, puis : actif (le minuteur répond
    « active ») ; dernier ({fin, code, resultat, duree_s} du dernier
    passage, None si systemctl ne répond pas) ; linger (le fichier de
    /var/lib/systemd/linger, sous `racine`) ; systemd_utilisateur
    (is-system-running rend running ou degraded) ; nix ; alertes (les
    NB_ALERTES dernières lignes de la surveillance dans le journal, dont
    le message vient du journal tel quel).

    Les commandes passent par `lancer` sous LC_ALL=C, avec DELAI_SONDE s
    pour systemctl et DELAI_LECTURE s pour journalctl ; une commande qui ne
    se lance pas laisse sa valeur par défaut."""
    res = etat_fichiers(environ)
    show = _lancer(
        lancer,
        environ,
        [
            "systemctl",
            "--user",
            "show",
            SERVICE,
            "-p",
            "ExecMainExitTimestamp",
            "-p",
            "ExecMainStatus",
            "-p",
            "Result",
            "-p",
            "ExecMainStartTimestampMonotonic",
            "-p",
            "ExecMainExitTimestampMonotonic",
        ],
        DELAI_SONDE,
    )
    journal = _lancer(
        lancer,
        environ,
        [
            "journalctl",
            "--user",
            "-t",
            system_watch.IDENT,
            "-n",
            str(NB_ALERTES),
            "-o",
            "json",
            "--no-pager",
        ],
        DELAI_LECTURE,
    )
    res.update(
        {
            "actif": _systemctl(lancer, environ, "is-active", TIMER) == "active",
            "dernier": None if show is None else _dernier(show.stdout),
            "linger": _linger(racine),
            "systemd_utilisateur": _systemctl(lancer, environ, "is-system-running")
            in ("running", "degraded"),
            "nix": system_cpu.systeme(system_plan.sous(racine, "/etc/os-release"))[0]
            == "nixos",
            "alertes": [] if journal is None else _alertes(journal.stdout),
        }
    )
    return res


# --- Les plans --------------------------------------------------------------


def _chaine_nix(valeur):
    """`valeur` dans une chaîne Nix entre guillemets : « \\ », « " » et
    « ${ » échappés."""
    return valeur.replace("\\", "\\\\").replace('"', '\\"').replace("${", "\\${")


def extrait_nix(copie):
    """Les unités en configuration.nix, la copie lancée par le python3 de
    nixpkgs, avec les valeurs de texte_service. Le chemin de la copie passe
    par argument_unite, puis par l'échappement Nix : la chaîne Nix devient
    telle quelle la ligne ExecStart de l'unité. ValueError si ce chemin
    porte un caractère de contrôle."""
    return (
        f"systemd.user.services.{UNITE} = {{\n"
        '  description = "ERPLibre system watch";\n'
        "  serviceConfig = {\n"
        '    Type = "oneshot";\n'
        '    ExecStart = "${pkgs.python3}/bin/python3 -I '
        f'{_chaine_nix(argument_unite(copie))} --once";\n'
        f'    SyslogIdentifier = "{system_watch.IDENT}";\n'
        "    Nice = 19;\n"
        '    IOSchedulingClass = "best-effort";\n'
        "    IOSchedulingPriority = 7;\n"
        '    CPUSchedulingPolicy = "idle";\n'
        '    MemoryMax = "100M";\n'
        f'    TimeoutStartSec = "{DELAI_PASSAGE_S}s";\n'
        "  };\n"
        "};\n"
        f"systemd.user.timers.{UNITE} = {{\n"
        '  wantedBy = [ "timers.target" ];\n'
        "  timerConfig = {\n"
        '    OnStartupSec = "2min";\n'
        '    OnUnitInactiveSec = "60s";\n'
        '    AccuracySec = "10s";\n'
        "  };\n"
        "};"
    )


def _plan_ecrire(etat, python, texte_copie, dossier_tmp, activer):
    """Le plan commun d'installation et de régénération, `activer` étant
    sa dernière commande.

    Sur NixOS, les unités se déclarent dans configuration.nix : le plan
    n'écrit que la copie, sous le compte, et details["extrait_nix"] porte
    l'extrait des unités, que l'appelant affiche une fois la copie écrite.
    Sa passe à blanc n'a lieu que si `python` est connu.

    Ailleurs, refus dans l'ordre : no-python, no-user-systemd, bad-path (un
    chemin qu'une unité ne peut pas porter, refusé sur NixOS aussi).
    Avertissements : no-linger (le minuteur ne tourne que pendant une
    session ouverte), replace (ancien et nouveau ExecStart, si une unité
    service existe déjà avec un autre ExecStart).

    Le plan lance d'abord une passe à blanc de la copie temporaire par
    `python` : un échec l'arrête avant toute écriture. Puis install -D
    place la copie (0755) et les deux unités (0644), et daemon-reload les
    fait relire."""
    c = etat["chemins"]
    details = {
        "python": python,
        "copie": c["copie"],
        "service": c["service"],
        "timer": c["timer"],
    }
    tmp_copie = os.path.join(dossier_tmp, COPIE)
    passe_a_blanc = [python, "-I", tmp_copie, "--once", "--dry-run"]
    poser_copie = ["install", "-D", "-m", "0755", tmp_copie, c["copie"]]
    if etat.get("nix"):
        try:
            details["extrait_nix"] = extrait_nix(c["copie"])
        except ValueError:
            return system_plan.refus("bad-path", details)
        return system_plan.resultat(
            details=details,
            plan=([passe_a_blanc] if python else []) + [poser_copie],
            files={tmp_copie: texte_copie},
            warnings=[] if etat.get("linger") else [{"code": "no-linger"}],
        )
    if not python:
        return system_plan.refus("no-python", details)
    if not etat.get("systemd_utilisateur"):
        return system_plan.refus("no-user-systemd", details)
    try:
        service = texte_service(python, c["copie"])
    except ValueError:
        return system_plan.refus("bad-path", details)
    alertes = []
    if not etat.get("linger"):
        alertes.append({"code": "no-linger"})
    nouveau = exec_start(python, c["copie"])
    if etat.get("service_present") and etat.get("exec_start") != nouveau:
        alertes.append(
            {
                "code": "replace",
                "ancien": etat.get("exec_start"),
                "nouveau": nouveau,
            }
        )
    tmp_service = os.path.join(dossier_tmp, SERVICE)
    tmp_timer = os.path.join(dossier_tmp, TIMER)
    plan = [
        passe_a_blanc,
        poser_copie,
        ["install", "-D", "-m", "0644", tmp_service, c["service"]],
        ["install", "-D", "-m", "0644", tmp_timer, c["timer"]],
        ["systemctl", "--user", "daemon-reload"],
        activer,
    ]
    files = {
        tmp_copie: texte_copie,
        tmp_service: service,
        tmp_timer: texte_timer(),
    }
    return system_plan.resultat(
        details=details, plan=plan, files=files, warnings=alertes
    )


def plan_installer(etat, python, texte_copie, dossier_tmp):
    """Le plan qui installe la copie `texte_copie` et ses unités, puis
    active le minuteur (enable --now). Voir _plan_ecrire pour les refus,
    les avertissements et la passe à blanc."""
    return _plan_ecrire(
        etat,
        python,
        texte_copie,
        dossier_tmp,
        ["systemctl", "--user", "enable", "--now", TIMER],
    )


def plan_regenerer(etat, python, texte_copie, dossier_tmp):
    """Le plan qui remplace la copie et les unités, puis relance le
    minuteur s'il tourne (try-restart) : un minuteur arrêté le reste, et
    son activation ne change pas."""
    return _plan_ecrire(
        etat,
        python,
        texte_copie,
        dossier_tmp,
        ["systemctl", "--user", "try-restart", TIMER],
    )


def plan_desinstaller(etat, effacer_etat=False):
    """Le plan qui arrête et désactive le minuteur, efface les deux unités
    et la copie, fait relire le gestionnaire, puis oublie l'échec du
    dernier passage ; avec `effacer_etat`, efface aussi l'état et les
    réglages.

    Le plan s'arrête à sa première commande en échec : disable ne figure
    que si l'unité minuteur existe, et reset-failed que si le dernier
    passage a échoué : un service en échec reste chargé une fois son unité
    effacée, alors que reset-failed échoue sur un service déchargé."""
    c = etat["chemins"]
    plan = []
    if etat.get("timer_present"):
        plan.append(["systemctl", "--user", "disable", "--now", TIMER])
    plan.append(["rm", "-f", c["service"], c["timer"], c["copie"]])
    plan.append(["systemctl", "--user", "daemon-reload"])
    dernier = etat.get("dernier") or {}
    if dernier.get("resultat") not in (None, "success"):
        plan.append(["systemctl", "--user", "reset-failed", SERVICE])
    if effacer_etat:
        plan.append(["rm", "-f", c["etat"], c["reglages"]])
    return system_plan.resultat(details=dict(c), plan=plan)


def ecrire_reglages(chemin, reglages):
    """Écrit `reglages` dans `chemin`, en JSON 0600, d'un seul coup
    (system_watch.ecrire_json_atomique). Lève OSError en cas d'échec."""
    system_watch.ecrire_json_atomique(chemin, reglages)
