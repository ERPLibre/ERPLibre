# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Ce qu'on peut savoir d'une instance Odoo sans la démarrer.

À partir de la ligne de commande d'une unité (son ExecStart), de son
dossier de travail et de son fichier de configuration, ce module dit :

- quel fichier de configuration Odoo lira (`trouver_config`) ;
- quelle base viser (`trouver_base`) ;
- sur quelle adresse le serveur écoute (`adresse_http`), et par combien de
  workers prefork (`nombre_de_workers`) ;
- quels dossiers forment l'addons_path, et quels modules y répondent à
  des motifs (`chemins_addons`, `developper_modules`) ;
- si une ligne de commande lance un serveur Odoo (`lance_odoo`) ;
- quels processus Odoo tournent sur une base, par leur `-d`
  (`processus_odoo`) ou, sans `-d`, par le `db_name` et le `db_user` de
  leur configuration (`processus_odoo_sans_base`) ;
- ce qu'un journal a reçu depuis une position (`taille`, `lire_ajout`) ;
- où vit le filestore d'une base (`data_dir`, `filestore`) ;
- si une sauvegarde au format zip d'Odoo est complète
  (`verifier_sauvegarde`) et quels membres en extraire
  (`membres_a_extraire`).

La ligne de commande l'emporte toujours sur la configuration, comme dans
Odoo : une option passée à odoo-bin écrase la valeur du fichier.

Aucune fonction n'écrit quoi que ce soit. Celles qui lisent le système de
fichiers reçoivent leurs chemins ; `lister_processus` reçoit la racine de
/proc, qu'un test remplace par un dossier fabriqué.

Bibliothèque standard seulement.
"""

from __future__ import annotations

import configparser
import fnmatch
import json
import os
import re
import stat
import zipfile
import zlib

PORT_PAR_DEFAUT = 8069
HOTE_LOCAL = "127.0.0.1"
CONFIG_SYSTEME = "/etc/odoo/odoo.conf"

# Motif de module admis : un nom technique Odoo, avec * et ? pour les
# jokers. Rien qu'un shell ou une option interpréterait.
RE_MOTIF_MODULE = re.compile(r"[a-z0-9_*?]+")

# Noms de fichier qui désignent un lanceur d'Odoo dans une ligne de
# commande.
LANCEURS_ODOO = ("odoo-bin", "odoo_bin.sh", "odoo", "run.sh")

# Noms de fichier du serveur lui-même, sans les scripts qui l'enveloppent :
# run.sh et odoo_bin.sh restent dans la liste des processus pendant que
# leur enfant sert, et ce sont les options de cet enfant (`-c`, `-d`
# qu'ajoute run.sh) qui disent quelle configuration et quelle base il sert.
SERVEURS_ODOO = ("odoo-bin", "odoo")

# Taille au-delà de laquelle le fichier de configuration d'un autre
# processus n'est pas lu : un odoo.conf pèse quelques kilooctets.
TAILLE_MAX_CONFIG = 1024 * 1024

# Valeurs de configuration qui veulent dire « non renseigné ».
VIDES = ("", "false", "none")

# Lecture de la partie ajoutée d'un journal : au plus ce volume, pris à
# la fin. Une mise à jour bavarde écrit des mégaoctets, et les erreurs
# qui comptent sont dans ce qu'elle vient d'écrire.
LECTURE_MAX = 8 * 1024 * 1024


class ErreurDetection(Exception):
    """Ce qui manque pour agir. Rien n'a été arrêté ni écrit."""


def valeur_argv(argv, courtes=(), longues=()):
    """La dernière valeur d'une option dans `argv`, ou None.

    Accepte `-d base`, `-dbase`, `--database base` et `--database=base`,
    les quatre formes que l'analyseur d'Odoo (optparse) reconnaît. La
    dernière occurrence l'emporte, comme chez lui.
    """
    trouve = None
    for index, argument in enumerate(argv):
        if argument in courtes or argument in longues:
            if index + 1 < len(argv):
                trouve = argv[index + 1]
            continue
        for longue in longues:
            if argument.startswith(longue + "="):
                trouve = argument.split("=", 1)[1]
        for courte in courtes:
            if argument.startswith(courte) and len(argument) > len(courte):
                trouve = argument[len(courte) :]
    return trouve


def lance_run_sh(argv):
    """True si la ligne de commande passe par le run.sh d'ERPLibre."""
    return any(os.path.basename(a) == "run.sh" for a in argv)


# Caractères de shell qui collent à un mot du script d'un `sh -c`.
PONCTUATION_SHELL = "'\";&|()`"


def lance_odoo(argv):
    """True si la ligne de commande lance un lanceur d'Odoo
    (`LANCEURS_ODOO`), lui-même ou par un interpréteur : chaque argument
    est découpé aux espaces, ce qui couvre le script d'un `bash -c`.

    Un mot qui commence par un tiret n'est jamais un programme
    (`--dest=/srv/odoo`). Le mot qui suit une option longue peut être sa
    valeur (`--dest /srv/odoo`, `--db odoo`) ou le programme qu'un
    lanceur exécute après une option sans valeur (`authbind --deep
    /opt/odoo/odoo-bin`) : il compte quand il nomme odoo-bin, odoo_bin.sh
    ou run.sh, ou un `odoo` rangé dans un dossier `bin`, jamais quand il
    n'est qu'un `odoo` nu ou un dossier qui porte ce nom. Une unité qui
    lance `odoo_backup.py` ou `warmup_http.py` n'est donc pas un serveur
    Odoo, même quand ses chemins portent le mot « odoo »."""
    precedent = ""
    for argument in argv:
        for mot in argument.split():
            mot = mot.strip(PONCTUATION_SHELL)
            nom = os.path.basename(mot)
            if mot and not mot.startswith("-") and nom in LANCEURS_ODOO:
                valeur_longue = precedent.startswith("--") and precedent != "--"
                programme = nom != "odoo" or (
                    os.path.basename(os.path.dirname(mot)) == "bin"
                )
                if not valeur_longue or programme:
                    return True
            precedent = mot
    return False


def _absolu(chemin, dossier):
    if not chemin:
        return chemin
    chemin = os.path.expanduser(chemin)
    if os.path.isabs(chemin):
        return chemin
    return os.path.normpath(os.path.join(dossier, chemin))


def present_ou_cache(chemin):
    """Vrai quand `chemin` est un fichier ordinaire, ou quand un dossier
    parent que le compte courant ne traverse pas le cache (stat refusé) :
    le fichier y est peut-être, et seul un compte qui le lit tranche."""
    try:
        return stat.S_ISREG(os.stat(chemin).st_mode)
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False


def trouver_config(
    argv,
    dossier,
    env_unite=None,
    explicite=None,
    existe=present_ou_cache,
):
    """Le fichier de configuration que l'instance lit : (chemin, origine).

    Ordre : `explicite` (doit exister) ; `-c`/`--config` de la ligne de
    commande ; si elle passe par run.sh, `dossier/config.conf` puis
    /etc/odoo/odoo.conf — l'ordre de run.sh lui-même ; sinon ODOO_RC de
    l'environnement de l'unité, `dossier/config.conf`, /etc/odoo/odoo.conf.
    Un chemin relatif se lit depuis `dossier`. Un candidat qu'un dossier
    non traversable cache est retenu (`present_ou_cache`) : sa lecture
    échoue alors pour sa vraie cause, au lieu de passer au suivant.

    `origine` nomme la source retenue ("--odoo-conf", "argv", "run.sh",
    "ODOO_RC", "workdir", "system"). ErreurDetection si rien n'existe.
    """
    if explicite:
        chemin = _absolu(explicite, os.getcwd())
        if not existe(chemin):
            raise ErreurDetection(chemin)
        return chemin, "--odoo-conf"
    depuis_argv = valeur_argv(argv, ("-c",), ("--config",))
    if depuis_argv:
        return _absolu(depuis_argv, dossier), "argv"
    local = os.path.join(dossier, "config.conf") if dossier else ""
    if lance_run_sh(argv):
        candidats = ((local, "run.sh"), (CONFIG_SYSTEME, "run.sh"))
    else:
        rc = (env_unite or {}).get("ODOO_RC", "")
        candidats = (
            (_absolu(rc, dossier), "ODOO_RC"),
            (local, "workdir"),
            (CONFIG_SYSTEME, "system"),
        )
    for chemin, origine in candidats:
        if chemin and existe(chemin):
            return chemin, origine
    raise ErreurDetection("config")


def lire_config(chemin):
    """La section [options] du fichier, en dict.

    {} si le fichier n'existe pas ou n'a pas de section [options].
    PermissionError remonte : un fichier présent mais illisible n'est pas
    un fichier vide, et l'appelant doit le dire. Il en va de même d'un
    fichier qu'un dossier parent non traversable cache : stat refusé n'est
    pas un fichier absent.

    Lecture tolérante, pour la détection : une clé répétée garde sa
    dernière valeur, et un fichier que configparser refuse rend {}. Odoo,
    lui, refuse ces fichiers ; un geste qui arrête l'instance les valide
    d'abord par `odoo_conf.verifier`.
    """
    if not chemin:
        return {}
    try:
        etat = os.stat(chemin)
    except (FileNotFoundError, NotADirectoryError):
        return {}
    if not stat.S_ISREG(etat.st_mode):
        return {}
    with open(chemin, encoding="utf-8", errors="replace") as fichier:
        return _options(fichier.read())


def lire_config_bornee(chemin, limite=TAILLE_MAX_CONFIG):
    """`lire_config` d'un fichier que nomme la ligne de commande d'un
    AUTRE processus : {} pour tout ce qui n'est pas un fichier ordinaire
    d'au plus `limite` octets.

    Le fichier est ouvert sans bloquer (une FIFO ne suspend pas la
    lecture), puis examiné par `fstat` sur le descripteur ouvert, ce qui
    ferme la fenêtre entre un test sur le nom et l'ouverture. Seuls
    `limite` + 1 octets sont lus : un fichier plus gros est écarté sans
    être chargé. OSError remonte."""
    if not chemin:
        return {}
    try:
        fd = os.open(chemin, os.O_RDONLY | os.O_NONBLOCK)
    except FileNotFoundError:
        return {}
    try:
        etat = os.fstat(fd)
        if not stat.S_ISREG(etat.st_mode) or etat.st_size > limite:
            return {}
        morceaux, reste = [], limite + 1
        while reste > 0:
            morceau = os.read(fd, reste)
            if not morceau:
                break
            morceaux.append(morceau)
            reste -= len(morceau)
    finally:
        os.close(fd)
    brut = b"".join(morceaux)
    if len(brut) > limite:
        return {}
    return _options(brut.decode("utf-8", "replace"))


def _options(texte):
    """La section [options] de `texte`, en dict ; {} quand configparser
    le refuse ou qu'elle manque."""
    parser = configparser.RawConfigParser(strict=False)
    try:
        parser.read_string(texte)
    except configparser.Error:
        return {}
    if not parser.has_section("options"):
        return {}
    return dict(parser.items("options"))


def _renseigne(valeur):
    valeur = str(valeur if valeur is not None else "").strip()
    return "" if valeur.lower() in VIDES else valeur


def trouver_base(explicite, argv, config):
    """La base à viser : (nom, origine) ou (None, None).

    Ordre : `explicite` ; `-d`/`--database` de la ligne de commande ;
    `db_name` de la configuration, sauf vide, False ou liste à virgules
    (Odoo y accepte plusieurs bases, ce qui ne désigne pas UNE base).
    """
    if explicite:
        return explicite, "--db"
    depuis_argv = valeur_argv(argv, ("-d",), ("--database",))
    if depuis_argv:
        return depuis_argv, "argv"
    db_name = _renseigne(config.get("db_name"))
    if db_name and "," not in db_name:
        return db_name, "db_name"
    return None, None


def adresse_http(argv, config):
    """(hôte, port) où l'instance écoute, tels qu'un client local les joint.

    Port : `-p`/`--http-port`/`--xmlrpc-port` de la ligne de commande,
    puis `http_port`, puis `xmlrpc_port` (le nom qu'écrit
    generate_config.sh, alias du premier), puis 8069. Interface : même
    ordre. Une interface vide ou « toutes » (0.0.0.0, ::) se joint par
    127.0.0.1.
    """
    port = valeur_argv(argv, ("-p",), ("--http-port", "--xmlrpc-port"))
    if not (port and port.isdigit()):
        port = _renseigne(config.get("http_port")) or _renseigne(
            config.get("xmlrpc_port")
        )
    port = int(port) if port and port.isdigit() else PORT_PAR_DEFAUT

    hote = valeur_argv(argv, (), ("--http-interface", "--xmlrpc-interface"))
    if not hote:
        hote = _renseigne(config.get("http_interface")) or _renseigne(
            config.get("xmlrpc_interface")
        )
    if not hote or hote in ("0.0.0.0", "::"):
        hote = HOTE_LOCAL
    return hote, port


def nombre_de_workers(argv, config):
    """Le nombre de workers prefork de l'instance : `--workers` de la ligne
    de commande, puis `workers` de la configuration ; 0 pour le mode
    threadé, une valeur absente ou illisible comprise.

    En prefork, chaque worker a son registre et ses caches : réveiller ou
    préchauffer l'instance, c'est atteindre chacun d'eux."""
    valeur = valeur_argv(argv, (), ("--workers",))
    if valeur is None:
        valeur = config.get("workers", "")
    valeur = str(valeur if valeur is not None else "").strip()
    return int(valeur) if valeur.isdigit() else 0


def fichier_journal(argv, config, dossier):
    """Le fichier où Odoo écrit son journal, ou None s'il écrit sur stderr.

    `--logfile` de la ligne de commande, puis `logfile` de la
    configuration ; un chemin relatif se lit depuis `dossier`.
    """
    valeur = valeur_argv(argv, (), ("--logfile",))
    if not valeur:
        valeur = _renseigne(config.get("logfile"))
    return _absolu(valeur, dossier) if valeur else None


def chemins_addons(config, dossier):
    """Les dossiers de l'addons_path qui existent, dans l'ordre.

    Un chemin relatif se lit depuis `dossier`, le dossier de travail de
    l'unité, comme Odoo le lit depuis le sien.
    """
    chemins = []
    for brut in str(config.get("addons_path", "") or "").split(","):
        brut = brut.strip()
        if not brut:
            continue
        chemin = _absolu(brut, dossier)
        if os.path.isdir(chemin) and chemin not in chemins:
            chemins.append(chemin)
    return chemins


def motif_valide(motif):
    """True si `motif` est un nom technique, jokers * et ? permis."""
    return bool(motif) and RE_MOTIF_MODULE.fullmatch(motif) is not None


def _est_module(dossier):
    return os.path.isfile(os.path.join(dossier, "__manifest__.py"))


def developper_modules(motifs, chemins):
    """Développe les motifs sur les dossiers : (modules, absents, vides).

    Seul compte un dossier qui porte un `__manifest__.py`. L'ordre suit
    les motifs, puis l'addons_path, puis l'ordre alphabétique ; un module
    n'apparaît qu'une fois.

    `absents` : les noms EXACTS (sans joker) introuvables. `vides` : les
    motifs à jokers qui ne désignent rien.
    """
    modules, absents, vides = [], [], []
    for motif in motifs:
        joker = any(c in motif for c in "*?")
        trouves = []
        for chemin in chemins:
            if not joker:
                if _est_module(os.path.join(chemin, motif)):
                    trouves.append(motif)
                continue
            try:
                noms = sorted(os.listdir(chemin))
            except OSError:
                continue
            for nom in fnmatch.filter(noms, motif):
                if _est_module(os.path.join(chemin, nom)):
                    trouves.append(nom)
        if not trouves:
            (vides if joker else absents).append(motif)
        for nom in trouves:
            if nom not in modules:
                modules.append(nom)
    return modules, absents, vides


def lister_processus(racine="/proc"):
    """[(pid, argv)] des processus visibles sous `racine`.

    Un processus qui disparaît pendant la lecture, ou dont la ligne de
    commande est illisible, est simplement absent de la liste.
    """
    processus = []
    try:
        entrees = os.listdir(racine)
    except OSError:
        return processus
    for entree in entrees:
        if not entree.isdigit():
            continue
        try:
            with open(os.path.join(racine, entree, "cmdline"), "rb") as f:
                brut = f.read()
        except OSError:
            continue
        argv = [
            morceau.decode("utf-8", "replace")
            for morceau in brut.split(b"\0")
            if morceau
        ]
        if argv:
            processus.append((int(entree), argv))
    return processus


def dossier_processus(pid, racine="/proc"):
    """Le dossier courant du processus `pid` (lien `cwd` sous `racine`),
    ou "" quand il ne se lit pas : processus parti, ou d'un autre compte
    pour qui n'est pas root."""
    try:
        return os.readlink(os.path.join(racine, str(pid), "cwd"))
    except OSError:
        return ""


def uid_processus(pid, racine="/proc"):
    """L'uid effectif du processus `pid` (propriétaire de son dossier sous
    `racine`), ou None quand il ne se lit pas : processus parti."""
    try:
        return os.stat(os.path.join(racine, str(pid))).st_uid
    except OSError:
        return None


# État LISTEN d'une socket dans /proc/net/tcp et tcp6 (colonne `st`).
ETAT_LISTEN = "0A"


def uids_a_l_ecoute(port, racine="/proc"):
    """Les uid des sockets TCP en écoute sur `port`, IPv4 et IPv6, lus dans
    `net/tcp` et `net/tcp6` sous `racine` (espace réseau du processus
    courant). Un fichier illisible ne compte pas : rien de lisible rend un
    ensemble vide."""
    uids = set()
    for nom in ("tcp", "tcp6"):
        try:
            with open(os.path.join(racine, "net", nom)) as f:
                lignes = f.read().splitlines()[1:]
        except OSError:
            continue
        for ligne in lignes:
            colonnes = ligne.split()
            if len(colonnes) < 8 or colonnes[3] != ETAT_LISTEN:
                continue
            _adresse, _sep, port_hex = colonnes[1].rpartition(":")
            try:
                if int(port_hex, 16) == port:
                    uids.add(int(colonnes[7]))
            except ValueError:
                continue
    return uids


def processus_odoo(base, processus, exclus=()):
    """Les processus de `processus` qui lancent Odoo sur `base`.

    Un processus compte s'il nomme un lanceur d'Odoo (odoo-bin,
    odoo_bin.sh, odoo, run.sh) ET la même base par `-d`/`--database`. Une
    instance d'une autre base n'est pas une gêne. `exclus` : pids à
    ignorer (le processus courant, son parent).
    """
    trouves = []
    for pid, argv in processus:
        if pid in exclus:
            continue
        if not any(os.path.basename(a) in LANCEURS_ODOO for a in argv):
            continue
        if valeur_argv(argv, ("-d",), ("--database",)) == base:
            trouves.append((pid, argv))
    return trouves


def config_du_processus(argv, dossier):
    """Le fichier de configuration qu'un serveur Odoo lit, quand sa ligne
    de commande le désigne par `-c`/`--config` (un chemin relatif se lit
    depuis `dossier`, le dossier courant du processus). None sinon : un
    odoo-bin sans `-c` lit l'ODOO_RC de son environnement ou le
    `~/.odoorc` de son compte, que la ligne de commande ne nomme pas.
    run.sh passe toujours `-c` au serveur qu'il lance, le repli sur
    /etc/odoo/odoo.conf compris."""
    depuis_argv = valeur_argv(argv, ("-c",), ("--config",))
    if not depuis_argv:
        return None
    if not os.path.isabs(os.path.expanduser(depuis_argv)) and not dossier:
        return None
    return _absolu(depuis_argv, dossier)


def vise_base(config, base, db_user=""):
    """True si une instance de configuration `config` (section [options])
    peut servir `base` : `db_name` égal à `base`, ou liste à virgules qui
    la contient ; ou `db_name` vide, qui ouvre toutes les bases du rôle,
    crons compris — sauf quand son `db_user` et `db_user`, celui de
    l'instance de `base`, sont tous deux renseignés et diffèrent : Odoo ne
    liste que les bases dont son rôle est propriétaire."""
    valeur = _renseigne(config.get("db_name"))
    if valeur:
        return base in [nom.strip() for nom in valeur.split(",")]
    son_role = _renseigne(config.get("db_user"))
    mon_role = _renseigne(db_user)
    return not (son_role and mon_role and son_role != mon_role)


def processus_odoo_sans_base(
    base,
    processus,
    exclus=(),
    dossier_de=None,
    lire=None,
    db_user="",
    uid_de=None,
    uids=None,
):
    """Les serveurs Odoo SANS `-d` dont la configuration peut viser
    `base` (`vise_base`, `db_user` étant celui de l'instance de `base`) :
    un serveur multi-bases y lance ses crons, ou sert la base à qui la
    demande.

    Seul le serveur lui-même est jugé (`SERVEURS_ODOO`), jamais run.sh ni
    odoo_bin.sh : ils ne portent pas le `-d` que run.sh ajoute à son
    enfant, et cet enfant, qui le porte, est dans `processus` lui aussi.

    `uids` : quand il est donné, seuls comptent les processus dont
    `uid_de(pid)` y figure. La configuration d'un processus d'un autre
    compte n'est alors pas lue : sa ligne de commande ne choisit pas ce
    que lit l'appelant, et ses sessions sur la base paraissent dans
    `pg_stat_activity`.

    `dossier_de(pid)` rend le dossier courant du processus ("" s'il ne se
    lit pas) ; `lire(chemin)` la section [options] (`lire_config_bornee`
    par défaut). Un processus dont la configuration n'est pas désignée par
    sa ligne de commande (`config_du_processus`), ou ne se lit pas, n'est
    pas compté : la lecture de `pg_stat_activity` après l'arrêt voit ses
    sessions, s'il en a sur la base."""
    lire = lire or lire_config_bornee
    trouves = []
    for pid, argv in processus:
        if pid in exclus:
            continue
        if not any(os.path.basename(a) in SERVEURS_ODOO for a in argv):
            continue
        if valeur_argv(argv, ("-d",), ("--database",)):
            continue
        if uids is not None and (uid_de(pid) if uid_de else None) not in uids:
            continue
        dossier = dossier_de(pid) if dossier_de else ""
        chemin = config_du_processus(argv, dossier)
        if not chemin:
            continue
        try:
            config = lire(chemin)
        except OSError:
            continue
        if config and vise_base(config, base, db_user):
            trouves.append((pid, argv))
    return trouves


def taille(chemin):
    """La taille du fichier en octets, 0 s'il n'existe pas."""
    try:
        return os.path.getsize(chemin) if chemin else 0
    except OSError:
        return 0


def lire_ajout(chemin, depuis):
    """Ce qui a été écrit dans `chemin` après l'octet `depuis`.

    Un fichier devenu plus court a été renouvelé (rotation) : il est lu
    depuis le début. Au plus `LECTURE_MAX` octets, pris à la fin. Rend ""
    si le fichier est absent ou illisible.
    """
    if not chemin:
        return ""
    try:
        with open(chemin, "rb") as fichier:
            fichier.seek(0, os.SEEK_END)
            fin = fichier.tell()
            debut = depuis if 0 <= depuis <= fin else 0
            debut = max(debut, fin - LECTURE_MAX)
            fichier.seek(debut)
            return fichier.read().decode("utf-8", "replace")
    except OSError:
        return ""


# Dossier de données d'Odoo quand le compte n'a pas de dossier personnel :
# le repli d'appdirs que reprend `odoo.tools.config`.
DATA_DIR_SANS_HOME = "/var/lib/odoo"

# La dernière ligne utile d'un dump au format texte. pg_dump récent écrit
# encore `\unrestrict <clé>` après elle : on la cherche dans la fin du
# fichier, pas sur sa dernière ligne.
FIN_DE_DUMP = b"PostgreSQL database dump complete"
TAILLE_FIN = 4096
BLOC = 1024 * 1024


def data_dir(argv, config, home, dossier, env_unite=None, existe=None):
    """Le dossier de données qu'Odoo utilise : (chemin, origine).

    Ordre d'Odoo : `-D`/`--data-dir` de la ligne de commande ; `data_dir`
    de la configuration ; sinon appdirs `user_data_dir("Odoo")`, qui suit
    `XDG_DATA_HOME` de l'environnement de l'unité, puis
    `<home>/.local/share/Odoo` ; `/var/lib/odoo` quand `home` n'existe pas.
    `~` se développe avec `home`, le dossier personnel du COMPTE de l'unité
    et non de celui qui lance l'outil ; un chemin relatif se lit depuis
    `dossier`, le dossier de travail de l'unité.

    `origine` vaut "argv", "data_dir", "XDG_DATA_HOME", "home" ou "default".
    `existe` (os.path.isdir par défaut) teste le dossier personnel.
    """
    existe = existe or os.path.isdir

    def resoudre(valeur):
        if valeur == "~" or valeur.startswith("~/"):
            valeur = (home or "") + valeur[1:]
        if os.path.isabs(valeur):
            return os.path.normpath(valeur)
        return os.path.normpath(os.path.join(dossier or "/", valeur))

    depuis_argv = valeur_argv(argv, ("-D",), ("--data-dir",))
    if depuis_argv:
        return resoudre(depuis_argv), "argv"
    valeur = _renseigne(config.get("data_dir"))
    if valeur:
        return resoudre(valeur), "data_dir"
    xdg = _renseigne((env_unite or {}).get("XDG_DATA_HOME"))
    if xdg and os.path.isabs(xdg):
        return os.path.join(xdg, "Odoo"), "XDG_DATA_HOME"
    if home and existe(home):
        return os.path.join(home, ".local", "share", "Odoo"), "home"
    return DATA_DIR_SANS_HOME, "default"


def filestore(dossier_donnees, base):
    """Le filestore de `base` : `<data_dir>/filestore/<base>`."""
    return os.path.join(dossier_donnees, "filestore", base)


def _lire_membre(archive, nom, fin=0):
    """Lit le membre `nom` en entier — le CRC est vérifié en fin de
    lecture, BadZipFile s'il ne correspond pas — et rend ses `fin`
    derniers octets."""
    queue = b""
    with archive.open(nom) as membre:
        while True:
            bloc = membre.read(BLOC)
            if not bloc:
                break
            if fin:
                queue = (queue + bloc)[-fin:]
    return queue


def verifier_sauvegarde(chemin):
    """Relit une sauvegarde Odoo au format zip : (ok, problèmes).

    Chaque membre est relu en entier, ce qui vérifie son CRC (l'équivalent
    de `testzip`). `dump.sql` doit se terminer par la marque de fin de
    pg_dump, et `manifest.json` être un objet JSON : sans eux, il n'y a
    rien à restaurer, et `ok` est False. Un filestore absent n'est qu'un
    problème signalé (une base sans pièce jointe n'en a pas), `ok` reste
    True. `chemin` peut être un chemin ou un fichier ouvert.
    """
    try:
        with zipfile.ZipFile(chemin) as archive:
            noms = archive.namelist()
            problemes = [n for n in ("dump.sql", "manifest.json") if n not in noms]
            if problemes:
                return False, problemes
            for nom in noms:
                if nom == "dump.sql":
                    queue = _lire_membre(archive, nom, TAILLE_FIN)
                    if FIN_DE_DUMP not in queue:
                        problemes.append("dump.sql incomplete")
                elif nom == "manifest.json":
                    try:
                        manifeste = json.loads(archive.read(nom).decode())
                    except ValueError:
                        manifeste = None
                    if not isinstance(manifeste, dict):
                        problemes.append("manifest.json unreadable")
                else:
                    _lire_membre(archive, nom)
    except (
        OSError,
        zipfile.BadZipFile,
        zlib.error,
        EOFError,
        RuntimeError,
    ):
        return False, ["unreadable"]
    if problemes:
        return False, problemes
    if not any(n.startswith("filestore/") for n in noms):
        return True, ["filestore"]
    return True, []


def membre_dangereux(nom):
    """True si le nom de membre sortirait du dossier d'extraction : chemin
    absolu, composant `..`, barre oblique inverse (séparateur sous
    Windows), octet nul."""
    if not nom or "\\" in nom or "\0" in nom or nom.startswith("/"):
        return True
    return ".." in nom.split("/")


def membres_a_extraire(noms):
    """(à extraire, dangereux) : `dump.sql` et les fichiers de
    `filestore/`, les seuls membres qu'Odoo extrait d'une sauvegarde ; et
    les noms qui sortiraient du dossier d'extraction. Les autres membres
    (manifest.json compris) ne sont pas extraits."""
    dangereux = [nom for nom in noms if membre_dangereux(nom)]
    extraire = [
        nom
        for nom in noms
        if nom not in dangereux
        and (
            nom == "dump.sql"
            or (nom.startswith("filestore/") and not nom.endswith("/"))
        )
    ]
    return extraire, dangereux
