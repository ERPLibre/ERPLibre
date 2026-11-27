# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Lire une unité systemd, l'arrêter, la démarrer, lire son journal.

Ce module ne crée, ne modifie ni ne supprime aucune unité : il lit ce que
`systemctl show` en dit et passe par `systemctl stop` / `start` /
`restart` / `is-active`. Le contenu de l'unité reste l'affaire de qui l'a
installée.

Chaque fonction reçoit un `lanceur` : `lanceur(argv, timeout) -> (code,
sortie)`, qui ne lève jamais. Par défaut c'est `lancer`, qui exécute
vraiment ; un test passe le sien et aucun systemctl réel n'est appelé.

Bibliothèque standard seulement.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import time

from script.lib_ops import odoo_instance

# Nom d'unité admis : ce que systemd accepte, sans rien qu'un shell
# interpréterait.
RE_NOM_UNITE = re.compile(r"[A-Za-z0-9@_.:-]+")

# Unités candidates à l'auto-détection : celles qu'ERPLibre ou un paquet
# Odoo installent.
RE_CANDIDATE = re.compile(r"(erplibre|odoo)[A-Za-z0-9@_.:-]*\.service")

# Unités du serveur PostgreSQL : `postgresql.service` des paquets, qui
# sous Debian ne fait que regrouper les grappes `postgresql@<ver>-<nom>`,
# et `postgresql-<ver>.service` des paquets du PGDG.
RE_POSTGRESQL = re.compile(r"postgresql(?:-[0-9.]+)?(?:@[A-Za-z0-9_.:-]+)?\.service")
UNITE_POSTGRESQL = "postgresql.service"

# LogNamespace (systemd 245+) range le journal de l'unité dans un journal
# à part, que `journalctl -u` seul ne lit pas ; un systemd plus ancien ne
# connaît pas la propriété et `lire_proprietes` la rend vide.
PROPRIETES = (
    "LoadState",
    "ActiveState",
    "User",
    "WorkingDirectory",
    "ExecStart",
    "Environment",
    "LogNamespace",
)

# Nom de namespace admis : les caractères qu'un nom d'instance d'unité
# admet pour systemd (`unit_instance_is_valid`), « @ » et la barre
# oblique inverse des noms échappés compris, puisque le namespace devient
# l'instance de `systemd-journald@.service`. Le nom part dans un seul
# argument, sans shell : aucun ne s'y interprète.
RE_NAMESPACE = re.compile(r"[A-Za-z0-9@_.:\\-]+")

# Les ActiveState d'une unité dont plus aucun processus ne tourne.
ETATS_ARRETES = ("inactive", "failed")

# La date et l'heure locales d'un horodatage de `systemctl show`.
RE_HORODATAGE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)")


class ErreurUnite(Exception):
    """L'unité ne peut pas être déterminée ou lue. Rien n'a été arrêté.

    `candidates` porte les noms entre lesquels le choix n'a pas pu se
    faire, pour que le message les cite.
    """

    def __init__(self, message, candidates=()):
        super().__init__(message)
        self.candidates = list(candidates)


def lancer(argv, timeout=60):
    """Exécute `argv` et rend (code, sortie). Ne lève jamais.

    La sortie est stdout ; stderr s'y ajoute seulement quand le code est
    non nul, pour que le message d'erreur reste lisible sans polluer ce
    que l'appelant analyse (`KEY=VALUE` de `systemctl show`). Un binaire
    absent rend 127, un délai dépassé 124.
    """
    try:
        fin = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except OSError as err:
        return 127, str(err)
    sortie = fin.stdout or ""
    if fin.returncode != 0 and fin.stderr:
        sortie += fin.stderr
    return fin.returncode, sortie


def lancer_entree(argv, donnees, timeout=60):
    """Exécute `argv` avec les octets `donnees` sur son entrée standard et
    rend (code, sortie), comme `lancer`. Ne lève jamais.

    Un secret passe ainsi à `systemd-creds` sans paraître sur la ligne de
    commande ni dans l'environnement ; la sortie rendue est celle de la
    commande, jamais `donnees`."""
    try:
        fin = subprocess.run(
            argv,
            input=donnees,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except OSError as err:
        return 127, str(err)
    sortie = (fin.stdout or b"").decode("utf-8", "replace")
    if fin.returncode != 0 and fin.stderr:
        sortie += fin.stderr.decode("utf-8", "replace")
    return fin.returncode, sortie


# La première ligne de `systemctl --version` : `systemd 252 (252.39-1…)`.
RE_VERSION = re.compile(r"systemd (\d+)\b")


def version(lanceur=lancer):
    """La version de systemd (entier) lue dans `systemctl --version`, ou
    None si la commande échoue ou répond autre chose."""
    code, sortie = lanceur(["systemctl", "--version"], 30)
    if code != 0:
        return None
    trouve = RE_VERSION.match((sortie or "").lstrip())
    return int(trouve.group(1)) if trouve else None


def nom_unite(nom):
    """Le nom complet de l'unité : `.service` ajouté à un nom sans point.

    ValueError sur un nom vide ou hors de `RE_NOM_UNITE`.
    """
    nom = (nom or "").strip()
    if not nom or RE_NOM_UNITE.fullmatch(nom) is None:
        raise ValueError(nom)
    if "." not in nom:
        nom += ".service"
    return nom


def lire_proprietes(unite, noms=PROPRIETES, lanceur=lancer):
    """Les propriétés `noms` de l'unité, en dict {nom: valeur}.

    Une propriété absente de la sortie vaut "". ErreurUnite si systemctl
    ne répond pas.
    """
    argv = ["systemctl", "show"]
    for nom in noms:
        argv += ["-p", nom]
    argv += ["--", unite]
    code, sortie = lanceur(argv, 30)
    if code != 0:
        raise ErreurUnite(sortie.strip() or f"systemctl show {unite}")
    valeurs = {nom: "" for nom in noms}
    for ligne in sortie.splitlines():
        cle, egal, valeur = ligne.partition("=")
        if egal and cle in valeurs:
            valeurs[cle] = valeur
    return valeurs


def _decouper(texte):
    """shlex.split, avec repli sur un découpage aux espaces quand les
    guillemets ne s'équilibrent pas."""
    try:
        return shlex.split(texte)
    except ValueError:
        return texte.split()


def argv_execstart(valeur):
    """Le premier `argv[]=` de la propriété ExecStart, en liste.

    systemctl le présente sous la forme
    `{ path=/bin/bash ; argv[]=/bin/bash /x/run.sh -d base ; ignore… }`.
    Une valeur vide rend [].
    """
    debut = valeur.find("argv[]=")
    if debut < 0:
        return []
    reste = valeur[debut + len("argv[]=") :]
    fin = reste.find(" ;")
    if fin >= 0:
        reste = reste[:fin]
    return _decouper(reste.strip())


def environnement(valeur):
    """La propriété Environment en dict {nom: valeur}.

    Les affectations sont séparées par des espaces ; systemd met entre
    guillemets celles qui en contiennent.
    """
    resultat = {}
    for morceau in _decouper(valeur or ""):
        nom, egal, val = morceau.partition("=")
        if egal and nom:
            resultat[nom] = val
    return resultat


def dossier_de_travail(valeur, home=None):
    """WorkingDirectory sans ses préfixes systemd.

    `-` (ignorer s'il manque) est retiré ; `~` désigne le dossier personnel
    de l'utilisateur de l'unité, passé dans `home`. Rend "" si la valeur
    est vide ou ne se résout pas.
    """
    valeur = (valeur or "").strip()
    if valeur.startswith(("-", "!")):
        valeur = valeur[1:]
    if valeur == "~":
        return home or ""
    return valeur


def lister_unites(lanceur=lancer):
    """[(nom, actif)] de toutes les unités de service connues."""
    code, sortie = lanceur(
        [
            "systemctl",
            "list-units",
            "--type=service",
            "--all",
            "--no-legend",
            "--plain",
        ],
        30,
    )
    if code != 0:
        return []
    unites = []
    for ligne in sortie.splitlines():
        colonnes = ligne.replace("●", " ").split()
        if len(colonnes) >= 3:
            unites.append((colonnes[0], colonnes[2] == "active"))
    return unites


def lance_un_serveur(nom, lanceur=lancer):
    """False quand l'ExecStart de l'unité `nom` se lit et ne lance pas
    Odoo (`odoo_instance.lance_odoo`) : une unité auxiliaire du même
    checkout, comme `erplibre-backup-<base>.service` qui lance
    `odoo_backup.py`. True quand il lance Odoo, ou qu'il ne se lit pas
    (systemctl en échec, ExecStart vide) : l'unité reste candidate."""
    try:
        valeurs = lire_proprietes(nom, ("ExecStart",), lanceur)
    except ErreurUnite:
        return True
    argv = argv_execstart(valeurs["ExecStart"])
    return not argv or odoo_instance.lance_odoo(argv)


def deviner_unite(racine, lanceur=lancer):
    """L'unité qui fait tourner ce checkout : (nom, raison).

    Les candidates sont les unités `erplibre…` / `odoo…` dont l'ExecStart
    lance Odoo (`lance_un_serveur`, lu seulement pour celles qui restent
    en lice). On retient d'abord celles dont WorkingDirectory est
    `racine` ; à défaut, la seule active. `raison` vaut "workdir" ou
    "active".

    ErreurUnite si aucune candidate ne convient, ou si plusieurs restent
    à égalité — `candidates` les nomme.
    """
    candidates = [
        (nom, actif)
        for nom, actif in lister_unites(lanceur)
        if RE_CANDIDATE.fullmatch(nom)
    ]
    if not candidates:
        raise ErreurUnite("no candidate")
    cible = os.path.realpath(racine)
    ici = []
    for nom, actif in candidates:
        try:
            wd = lire_proprietes(nom, ("WorkingDirectory",), lanceur)
        except ErreurUnite:
            continue
        dossier = dossier_de_travail(wd["WorkingDirectory"])
        if dossier and os.path.realpath(dossier) == cible:
            ici.append((nom, actif))
    ici = [(nom, actif) for nom, actif in ici if lance_un_serveur(nom, lanceur)]
    if len(ici) == 1:
        return ici[0][0], "workdir"
    if ici:
        actives = [nom for nom, actif in ici if actif]
        if len(actives) == 1:
            return actives[0], "workdir"
        raise ErreurUnite("ambiguous", [nom for nom, _ in ici])
    actives = [
        nom for nom, actif in candidates if actif and lance_un_serveur(nom, lanceur)
    ]
    if len(actives) == 1:
        return actives[0], "active"
    raise ErreurUnite(
        "ambiguous" if actives else "none active",
        actives or [nom for nom, _ in candidates],
    )


def est_actif(unite, lanceur=lancer):
    """True si `systemctl is-active` répond `active`."""
    _code, sortie = lanceur(["systemctl", "is-active", "--", unite], 30)
    return sortie.strip().splitlines()[:1] == ["active"]


def etat(unite, lanceur=lancer):
    """L'ActiveState de l'unité (`active`, `inactive`, `failed`,
    `activating`, `deactivating`, `reloading`…), ou "" quand systemctl ne
    donne pas de réponse exploitable — délai dépassé, code non nul, sortie
    vide. "" se lit « état inconnu », jamais « arrêté »."""
    try:
        valeurs = lire_proprietes(unite, ("ActiveState",), lanceur)
    except ErreurUnite:
        return ""
    return valeurs["ActiveState"].strip()


def est_arrete(valeur):
    """True si l'ActiveState `valeur` dit l'unité arrêtée pour de bon :
    `inactive` ou `failed`. `deactivating` ne l'est pas encore."""
    return valeur in ETATS_ARRETES


def arreter(unite, lanceur=lancer, timeout=300):
    """`systemctl stop` ; rend (code, sortie)."""
    return lanceur(["systemctl", "stop", "--", unite], timeout)


def demarrer(unite, lanceur=lancer, timeout=300):
    """`systemctl start` ; rend (code, sortie)."""
    return lanceur(["systemctl", "start", "--", unite], timeout)


def redemarrer(unite, lanceur=lancer, timeout=300):
    """`systemctl restart` ; rend (code, sortie)."""
    return lanceur(["systemctl", "restart", "--", unite], timeout)


def unite_postgresql(lanceur=lancer):
    """L'unité qui fait tourner le serveur PostgreSQL de ce poste.

    La seule unité active propre à une grappe ou à une version
    (`postgresql@<version>-<grappe>.service`,
    `postgresql-<version>.service`) ; à défaut,
    `postgresql.service` active. ErreurUnite quand plusieurs grappes
    tournent (« ambiguous », `candidates` les nomme) ou qu'aucune unité
    PostgreSQL n'est active (« none active »)."""
    unites = [
        (nom, actif)
        for nom, actif in lister_unites(lanceur)
        if RE_POSTGRESQL.fullmatch(nom)
    ]
    propres = [nom for nom, actif in unites if actif and nom != UNITE_POSTGRESQL]
    if len(propres) == 1:
        return propres[0]
    if propres:
        raise ErreurUnite("ambiguous", propres)
    if (UNITE_POSTGRESQL, True) in unites:
        return UNITE_POSTGRESQL
    raise ErreurUnite("none active", [nom for nom, _actif in unites])


def epoque_systemctl(valeur):
    """Les secondes Unix d'un horodatage de `systemctl show`, ou None.

    systemctl écrit `Www AAAA-MM-JJ hh:mm:ss ZONE` en heure locale (la
    zone n'est qu'une abréviation, qui ne se lit pas de façon sûre), ou
    `@E` avec `--timestamp=unix` ; vide ou `n/a` quand l'unité n'a jamais
    atteint cet état."""
    valeur = (valeur or "").strip()
    if valeur.startswith("@"):
        try:
            return float(valeur[1:])
        except ValueError:
            return None
    trouve = RE_HORODATAGE.search(valeur)
    if trouve is None:
        return None
    try:
        return time.mktime(time.strptime(trouve.group(1), "%Y-%m-%d %H:%M:%S"))
    except (ValueError, OverflowError):
        return None


def actif_depuis(unite, lanceur=lancer):
    """L'heure (secondes Unix) où l'unité est devenue active pour la
    dernière fois (`ActiveEnterTimestamp`), ou None : unité jamais
    démarrée, arrêtée ou en échec (`ETATS_ARRETES`), valeur illisible ou
    systemctl muet. systemd garde l'horodatage après l'arrêt : seul
    `ActiveState`, lu dans le même appel, dit qu'elle tourne encore."""
    try:
        valeurs = lire_proprietes(
            unite, ("ActiveState", "ActiveEnterTimestamp"), lanceur
        )
    except ErreurUnite:
        return None
    if valeurs["ActiveState"] in ETATS_ARRETES:
        return None
    return epoque_systemctl(valeurs["ActiveEnterTimestamp"])


def namespace_valide(nom):
    """True si `nom` peut passer à `journalctl --namespace=` : non vide,
    dans `RE_NAMESPACE`, et ni « . » ni « .. »."""
    return (
        bool(nom) and RE_NAMESPACE.fullmatch(nom) is not None and nom not in (".", "..")
    )


def option_namespace(namespace):
    """`["--namespace=NOM"]` pour un namespace, [] sans namespace. Le nom
    et l'option forment un seul argument : un nom ne se lit jamais comme
    une option de journalctl. ValueError sur un nom invalide."""
    if not namespace:
        return []
    if not namespace_valide(namespace):
        raise ValueError(namespace)
    return [f"--namespace={namespace}"]


def journal_depuis(unite, epoque, lanceur=lancer, namespace=""):
    """Les lignes du journal de l'unité depuis `epoque` (secondes Unix).

    `-o cat` rend le message brut, tel qu'Odoo l'a écrit, ce qui permet de
    lui appliquer le même filtre qu'à un fichier de journal. `namespace`
    (LogNamespace= de l'unité) fait lire le journal de ce namespace. Rend
    "" si journalctl ne répond pas.
    """
    code, sortie = lanceur(
        [
            "journalctl",
            *option_namespace(namespace),
            "-u",
            unite,
            "--since",
            f"@{int(epoque)}",
            "-o",
            "cat",
            "--no-pager",
        ],
        60,
    )
    return sortie if code == 0 else ""


def commande_journal(
    unite,
    depuis_epoque=None,
    jusqu_epoque=None,
    curseur=None,
    sortie="short-iso",
    namespace="",
):
    """La commande journalctl d'une lecture du journal de l'unité.

    `-o short-iso` préfixe chaque ligne de son heure locale avec décalage
    et de son identifiant ; `--show-cursor` termine la sortie par
    `-- cursor: …`, la position d'où reprendre (`--after-cursor`). Avec un
    `curseur`, la lecture reprend juste après lui et `depuis_epoque` est
    ignoré : un enregistrement n'est jamais lu deux fois. Les bornes sont
    des secondes Unix (`@E`), sans dépendre du fuseau ni de la langue.
    Sans `-q` : l'avertissement d'un compte qui ne voit pas le journal du
    système doit rester sur stderr. `namespace` (LogNamespace= de
    l'unité) fait lire le journal de ce namespace ; un curseur ne vaut
    que dans le journal qui l'a donné.
    """
    argv = ["journalctl", *option_namespace(namespace)]
    argv += ["-u", unite, "-o", sortie, "--no-pager"]
    if curseur:
        argv += ["--after-cursor", curseur]
    elif depuis_epoque is not None:
        argv += ["--since", f"@{int(depuis_epoque)}"]
    if jusqu_epoque is not None:
        argv += ["--until", f"@{int(jusqu_epoque)}"]
    return argv + ["--show-cursor"]


def unites_sauvegarde(base):
    """(service, minuterie) de la sauvegarde planifiée de `base`, telles
    que `install_backup_timer.py` les nomme. ValueError sur un nom de
    base qui ne fait pas un nom d'unité (`nom_unite`)."""
    return (
        nom_unite(f"erplibre-backup-{base}.service"),
        nom_unite(f"erplibre-backup-{base}.timer"),
    )
