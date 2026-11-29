#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Audit de la configuration d'Odoo et de PostgreSQL, sans outil externe.

L'audit lit trois sources, toutes locales :

- le fichier de configuration d'Odoo (`config.conf` du dépôt, ou un chemin
  saisi), section `[options]`, avec les noms d'options de chaque version :
  `xmlrpc_port` et `xmlrpc_interface` valent `http_port` et `http_interface`
  (Odoo 12 à 18 font la même substitution au chargement), et le port gevent
  se lit selon la version : `longpolling_port` de 12 à 15, `gevent_port`
  que `longpolling_port` remplace s'il est posé en 16 et 17, `gevent_port`
  seul en 18 ;
- les sockets en écoute, lues dans `/proc/net/tcp` et `/proc/net/tcp6` ;
- `postgresql.conf`, `postgresql.auto.conf` (que `ALTER SYSTEM` écrit et
  qui l'emporte) et `pg_hba.conf` aux emplacements usuels de chaque
  famille de distribution, lus par `sudo cat` quand le compte ne peut pas
  les lire, après l'accord de l'utilisateur.

Le mot de passe maître n'est jamais affiché ni rangé : seul le verdict
l'est. Le rapport JSON ne garde que les constats — un code, une sévérité,
un contexte sans secret (un port, un chemin, une ligne de `pg_hba.conf`) —
et le texte de chaque constat se traduit à l'affichage, par `catalogue()`.

Les rapports vont dans `private/security/odoo-config/`. Les fonctions du
haut sont pures pour se tester sans système réel ; le mixin du bas porte le
dialogue.
"""

import configparser
import datetime
import glob
import ipaddress
import json
import os
import re
import stat
import sys
from collections import Counter, namedtuple

import click

from script.todo import security_tools, todo_install
from script.todo.todo_i18n import t

OUTIL = "odoo-config"
NOM_JSON = "odoo-config.json"
NOM_MARKDOWN = "odoo-config.md"
VERSION_RAPPORT = 1

CIBLE_DEPOT = "repo"
CIBLE_CHEMIN = "path"

CRITIQUE = "critical"
ATTENTION = "warning"
INFO = "info"
# Du plus grave au moins grave.
SEVERITES = (CRITIQUE, ATTENTION, INFO)

PORT_HTTP_DEFAUT = 8069
PORT_GEVENT_DEFAUT = 8072
PORT_POSTGRESQL = 5432
LONGUEUR_MIN_MOT_DE_PASSE = 12

# Les valeurs qu'un attaquant essaie d'abord, comparées sans égard à la
# casse. Le mot de passe égal au rôle PostgreSQL s'ajoute à l'examen.
MOTS_DE_PASSE_TRIVIAUX = frozenset(
    (
        "admin",
        "administrator",
        "administrateur",
        "password",
        "passwd",
        "motdepasse",
        "odoo",
        "erplibre",
        "postgres",
        "root",
        "toor",
        "secret",
        "changeme",
        "test",
        "demo",
        "qwerty",
        "azerty",
        "letmein",
        "welcome",
        "123456",
        "12345678",
        "123456789",
        "1234567890",
    )
)
# Odoo hache le mot de passe maître au format passlib quand on le change
# depuis le gestionnaire de bases : `$pbkdf2-sha512$<tours>$<sel>$<hachage>`,
# sel et hachage en base64 adaptée. Toute autre valeur, même ouverte par
# `$`, est un mot de passe en clair et se juge comme tel.
_HACHE = re.compile(r"^\$pbkdf2-sha512\$\d+\$[A-Za-z0-9./]+\$[A-Za-z0-9./]+$")

# Odoo renomme ces options au chargement, de la 12 à la 18.
OPTIONS_PERIMEES = {
    "xmlrpc_port": "http_port",
    "xmlrpc_interface": "http_interface",
    "xmlrpc": "http_enable",
}
INTERFACES_TOUTES = ("", "0.0.0.0", "::", "[::]", "*")

FICHIERS_PROC = ("/proc/net/tcp", "/proc/net/tcp6")
# Dans /proc/net/tcp*, l'état 0A est LISTEN.
_ETAT_ECOUTE = "0A"

FICHIERS_NGINX = ("/etc/nginx/nginx.conf",)
DOSSIERS_NGINX = ("/etc/nginx/conf.d", "/etc/nginx/sites-enabled")
# Une cible de proxy_pass, ou un `server` d'un bloc upstream, avec son port.
_CIBLE_NGINX = re.compile(
    r"(?:proxy_pass\s+https?://|^\s*server\s+)[^;\s{]*:(\d+)", re.MULTILINE
)

PG_CONF = "postgresql.conf"
PG_AUTO = "postgresql.auto.conf"
PG_HBA = "pg_hba.conf"
_PG_DONNEES = (PG_CONF, PG_AUTO, PG_HBA)
# (motif de dossier, fichiers qu'il porte), par famille de `todo_install`.
# Debian range la configuration sous /etc/postgresql/<v>/main et le dossier
# de données, qui porte postgresql.auto.conf, sous /var/lib/postgresql ; les
# dépôts PGDG de RHEL rangent tout sous /var/lib/pgsql/<v>/data.
EMPLACEMENTS_POSTGRESQL = {
    "apt-get": (
        ("/etc/postgresql/*/main", (PG_CONF, PG_HBA)),
        ("/var/lib/postgresql/*/main", (PG_AUTO,)),
    ),
    "dnf": (
        ("/var/lib/pgsql/data", _PG_DONNEES),
        ("/var/lib/pgsql/*/data", _PG_DONNEES),
    ),
    "pacman": (("/var/lib/postgres/data", _PG_DONNEES),),
    "zypper": (("/var/lib/pgsql/data", _PG_DONNEES),),
}
ADRESSES_TOUTES_PG = ("*", "0.0.0.0", "::")
ADRESSES_LOCALES_HBA = ("samehost", "localhost")

# Un constat : `code` désigne l'entrée de `catalogue()`, `severite` une des
# SEVERITES, `contexte` une précision sans secret, ou "".
Constat = namedtuple("Constat", ("code", "severite", "contexte"))


# --- Catalogue des contrôles -----------------------------------------------


def catalogue():
    """{code: (titre, explication, correctif)}, traduits dans la langue de
    la session. Une fonction plutôt qu'une constante : la langue se lit à
    l'appel, pas à l'import."""
    correctif_admin = t(
        "Set a long random admin_passwd in the [options] section (in"
        " ERPLibre, EL_SUPERADMIN in env_var.sh before generating"
        " config.conf), then restart Odoo."
    )
    correctif_mode = t(
        "Run chmod 600 on the file (or 640 with a dedicated group), owned by"
        " the account that runs Odoo."
    )
    correctif_ecoute_pg = t(
        "Set listen_addresses = 'localhost' when Odoo runs on the same host;"
        " otherwise list only the needed address and filter the port with a"
        " firewall."
    )
    correctif_workers = t(
        "Set workers (about 2 x CPU + 1) with limit_time_real and"
        " limit_memory_hard, and route /websocket (/longpolling before"
        " Odoo 16) to the gevent port."
    )
    return {
        "admin_passwd_absent": (
            t("Master password (admin_passwd) missing"),
            t(
                "Without admin_passwd, Odoo uses its built-in default"
                " « admin »: anyone who reaches the database manager can"
                " create, copy, drop or restore every database."
            ),
            correctif_admin,
        ),
        "admin_passwd_trivial": (
            t("Master password (admin_passwd) trivial"),
            t(
                "The master password is a well-known value, or equals the"
                " database user: it is the first one tried against the"
                " database manager, which can drop or download every"
                " database."
            ),
            correctif_admin,
        ),
        "admin_passwd_short": (
            t("Master password (admin_passwd) shorter than 12 characters"),
            t(
                "A short master password is within reach of brute force"
                " against the database manager."
            ),
            t(
                "Use at least 12 random characters, ideally 20 or more, then"
                " restart Odoo."
            ),
        ),
        "admin_passwd_empty": (
            t("Master password (admin_passwd) empty"),
            t(
                "An empty master password makes Odoo refuse every database"
                " manager operation: creating, copying, dropping and"
                " restoring databases through the web are disabled."
            ),
            t(
                "Keep it so if nobody manages databases through the web;"
                " otherwise set a long random value."
            ),
        ),
        "admin_passwd_hashed": (
            t("Master password (admin_passwd) stored hashed"),
            t(
                "Odoo stores the master password as a PBKDF2 hash once it is"
                " changed from the database manager: its strength cannot be"
                " judged from the file."
            ),
            t("Nothing to change if it was chosen long and random."),
        ),
        "list_db_enabled": (
            t("Database manager and database list enabled (list_db)"),
            t(
                "With list_db not False, /web/database/manager and"
                " /web/database/selector answer: they list the database"
                " names and offer backup, restore and drop, guarded only by"
                " the master password."
            ),
            t(
                "Set list_db = False in production and manage the databases"
                " from the command line."
            ),
        ),
        "dbfilter_empty": (
            t("No database filter (dbfilter)"),
            t(
                "Without dbfilter, every database of the PostgreSQL server"
                " is reachable from every hostname, through the selector or"
                " the db parameter."
            ),
            t(
                "Set dbfilter to a regular expression that matches only the"
                " databases this server serves."
            ),
        ),
        "proxy_mode_direct": (
            t("proxy_mode enabled while Odoo listens on all interfaces"),
            t(
                "With proxy_mode, Odoo trusts the X-Forwarded-For,"
                " X-Forwarded-Host and X-Forwarded-Proto headers: a client"
                " that reaches Odoo directly forges its address and the"
                " host name Odoo uses."
            ),
            t(
                "Bind Odoo to 127.0.0.1 (http_interface) so only the reverse"
                " proxy reaches it, or disable proxy_mode without a proxy."
            ),
        ),
        "proxy_mode_missing": (
            t("Reverse proxy detected but proxy_mode disabled"),
            t(
                "nginx forwards requests to Odoo while proxy_mode is False:"
                " Odoo sees every client as the proxy itself, and builds"
                " http:// links behind an HTTPS proxy."
            ),
            t(
                "Set proxy_mode = True and have nginx send the X-Forwarded-*"
                " headers."
            ),
        ),
        "http_interface_all": (
            t("Odoo HTTP bound to all interfaces (http_interface)"),
            t(
                "An empty http_interface (or xmlrpc_interface) or a wildcard"
                " address makes Odoo answer on every network interface, in"
                " clear HTTP, around any reverse proxy."
            ),
            t(
                "Behind a reverse proxy, set http_interface = 127.0.0.1;"
                " otherwise filter the port with a firewall."
            ),
        ),
        "db_user_postgres": (
            t(
                "Odoo connects as the PostgreSQL superuser (db_user = postgres)"
            ),
            t(
                "A superuser reads files and runs programs on the database"
                " server: a flaw in any module grants all of it. Odoo itself"
                " refuses to start with this user."
            ),
            t(
                "Create a dedicated role without superuser rights"
                " (createuser --createdb <role>) and set it in db_user."
            ),
        ),
        "secret_readable_others": (
            t("Configuration file with secrets readable by every account"),
            t(
                "The file holds the master password or the database"
                " password, and its mode lets any local account read it."
            ),
            correctif_mode,
        ),
        "secret_readable_group": (
            t("Configuration file with secrets readable by its group"),
            t(
                "The file holds the master password or the database"
                " password, and every member of its group can read it."
            ),
            correctif_mode,
        ),
        "log_level_debug": (
            t("Debug log level (log_level)"),
            t(
                "The debug levels write SQL queries, RPC requests and their"
                " answers to the log, personal data and tokens included."
            ),
            t("Use log_level = info (or warn) in production."),
        ),
        "workers_zero": (
            t("Threaded mode (workers = 0)"),
            t(
                "A single process serves every request: no time or memory"
                " limit stops a runaway request. Fine for development, not"
                " for a production server."
            ),
            correctif_workers,
        ),
        "demo_enabled": (
            t("Demo data allowed (without_demo)"),
            t(
                "Without without_demo, Odoo loads demonstration data into"
                " the modules installed on a new database: fake users,"
                " partners and records."
            ),
            t("Set without_demo = all."),
        ),
        "port_odoo_all": (
            t("Odoo port listening on all interfaces"),
            t(
                "A socket listens on this port on every interface"
                " (/proc/net/tcp and tcp6): Odoo is reachable from the"
                " network unless a firewall stops it."
            ),
            t(
                "Bind Odoo to 127.0.0.1 behind a reverse proxy, or filter"
                " the port with a firewall."
            ),
        ),
        "port_postgresql_all": (
            t("PostgreSQL port 5432 listening on all interfaces"),
            t(
                "PostgreSQL accepts connections from the network: only"
                " pg_hba.conf and the passwords protect the databases."
            ),
            correctif_ecoute_pg,
        ),
        "pg_listen_all": (
            t("PostgreSQL listen_addresses covers all interfaces"),
            t(
                "listen_addresses is '*' or a wildcard address: PostgreSQL"
                " listens on every interface."
            ),
            correctif_ecoute_pg,
        ),
        "pg_hba_trust_host": (
            t("pg_hba.conf: trust authentication over the network"),
            t(
                "A host line with the trust method lets anyone who reaches"
                " the port connect as any role, superuser included, without"
                " a password."
            ),
            t(
                "Replace trust with scram-sha-256, restrict the address to"
                " the Odoo host, then reload PostgreSQL."
            ),
        ),
        "pg_hba_trust_local": (
            t("pg_hba.conf: trust authentication for local connections"),
            t(
                "Every local account can connect as any role, superuser"
                " included, without a password."
            ),
            t(
                "Use peer for local connections and scram-sha-256 for host"
                " lines, then reload PostgreSQL."
            ),
        ),
        "pg_hba_open_address": (
            t("pg_hba.conf: line open to every address"),
            t(
                "The address is all, 0.0.0.0/0 or ::/0: any host may try to"
                " authenticate."
            ),
            t(
                "Restrict the address to the Odoo host, then reload"
                " PostgreSQL."
            ),
        ),
        "pg_files_absent": (
            t("PostgreSQL configuration files not found"),
            t(
                "No postgresql.conf or pg_hba.conf in the usual places of"
                " this distribution: PostgreSQL runs elsewhere (db_host, a"
                " container) or in another data directory."
            ),
            t(
                "Audit them where PostgreSQL runs; SHOW config_file; and"
                " SHOW hba_file; in psql give their paths."
            ),
        ),
        "pg_file_not_read": (
            t("PostgreSQL file not checked"),
            t(
                "The file is not readable by this account, and reading it"
                " with sudo was declined or failed."
            ),
            t(
                "Run the audit again and accept « sudo cat », or check the"
                " file by hand."
            ),
        ),
    }


def textes(code):
    """(titre, explication, correctif) de `code` ; un code inconnu — un
    rapport écrit par une version plus récente — se rend tel quel."""
    return catalogue().get(code, (code, "", ""))


# --- Configuration d'Odoo --------------------------------------------------


def lire_options(texte):
    """Les options de la section `[options]` de `texte`, comme Odoo les lit.

    `True`/`true` et `False`/`false` deviennent des booléens, toute autre
    valeur reste une chaîne ; les options périmées prennent leur nom
    actuel. Une clé répétée garde sa dernière valeur. Lève ValueError, sans
    le texte d'aucune ligne, si le texte n'est pas un fichier INI ; une
    section absente rend {}.
    """
    analyseur = configparser.RawConfigParser(strict=False)
    try:
        analyseur.read_string(texte)
    except configparser.Error as erreur:
        # Le message de configparser recopie la ligne fautive, qui peut
        # porter un mot de passe : seuls le type d'erreur et le numéro de
        # ligne en sortent, sans chaîner l'exception d'origine.
        ligne = getattr(erreur, "lineno", None)
        if ligne is None and getattr(erreur, "errors", None):
            ligne = erreur.errors[0][0]
        nom = type(erreur).__name__
        raise ValueError(f"{nom}, line {ligne}" if ligne else nom) from None
    if not analyseur.has_section("options"):
        return {}
    options = {}
    for nom, valeur in analyseur.items("options"):
        nom = OPTIONS_PERIMEES.get(nom, nom)
        if valeur in ("True", "true"):
            valeur = True
        elif valeur in ("False", "false"):
            valeur = False
        options[nom] = valeur
    return options


def _texte(valeur):
    """Une option en chaîne nettoyée : "" pour False, absente ou vide."""
    if valeur is None or valeur is False:
        return ""
    if valeur is True:
        return "True"
    return str(valeur).strip()


def _entier(valeur, defaut):
    try:
        return int(_texte(valeur))
    except ValueError:
        return defaut


def est_hache(valeur):
    """La valeur est-elle un hachage passlib plutôt qu'un mot de passe ?"""
    return bool(_HACHE.match(_texte(valeur)))


def constats_mot_de_passe(options):
    """Le verdict sur `admin_passwd`, en au plus un constat.

    Absent : Odoo prend « admin ». Vide ou False : Odoo refuse toute
    authentification au gestionnaire de bases. La valeur ne sort jamais de
    cette fonction, ni dans le contexte ni ailleurs.
    """
    if "admin_passwd" not in options:
        return [Constat("admin_passwd_absent", CRITIQUE, "")]
    valeur = options["admin_passwd"]
    if valeur is True:
        valeur = "True"
    if not _texte(valeur):
        return [Constat("admin_passwd_empty", INFO, "")]
    if est_hache(valeur):
        return [Constat("admin_passwd_hashed", INFO, "")]
    brut = str(valeur)
    role = _texte(options.get("db_user")).lower()
    if (
        brut.strip().lower() in MOTS_DE_PASSE_TRIVIAUX
        or (role and brut.strip().lower() == role)
        or len(set(brut)) <= 1
    ):
        return [Constat("admin_passwd_trivial", CRITIQUE, "")]
    if len(brut) < LONGUEUR_MIN_MOT_DE_PASSE:
        return [Constat("admin_passwd_short", ATTENTION, "")]
    return []


def porte_un_secret(options):
    """Le fichier porte-t-il un mot de passe en clair ou haché ?"""
    return bool(
        _texte(options.get("db_password"))
        or _texte(options.get("admin_passwd"))
    )


def constats_mode(options, mode):
    """Le constat sur les droits du fichier, `mode` étant son st_mode."""
    if mode is None or not porte_un_secret(options):
        return []
    if mode & stat.S_IROTH:
        return [Constat("secret_readable_others", CRITIQUE, oct(mode & 0o777))]
    if mode & stat.S_IRGRP:
        return [Constat("secret_readable_group", ATTENTION, oct(mode & 0o777))]
    return []


def actif(options, nom, defaut):
    """L'option `nom` est-elle active, au sens d'Odoo ? Odoo teste la
    valeur lue telle quelle : False et "" la coupent, toute autre chaîne,
    même « 0 », la laisse active."""
    return bool(options.get(nom, defaut))


def ecoute_partout(options):
    """L'interface HTTP d'Odoo couvre-t-elle toutes les interfaces ?"""
    return _texte(options.get("http_interface")) in INTERFACES_TOUTES


def majeure(version):
    """La version majeure d'Odoo d'un texte comme « 18.0 », ou None."""
    trouve = re.match(r"\s*(\d+)", version or "")
    return int(trouve.group(1)) if trouve else None


def ports_odoo(options, version=""):
    """(port HTTP, ports gevent) que la configuration désigne pour la
    version d'Odoo `version`.

    De 12 à 15, seul `longpolling_port` compte ; en 16 et 17,
    `longpolling_port` posé remplace `gevent_port` ; en 18, seul
    `gevent_port` compte. Le défaut est 8072. Sans version connue, chaque
    port possible est retenu : celui des deux noms, et 8072 quand
    `gevent_port` manque.
    """
    http = _entier(options.get("http_port"), PORT_HTTP_DEFAUT)
    gevent = _entier(options.get("gevent_port"), 0)
    longpolling = _entier(options.get("longpolling_port"), 0)
    numero = majeure(version)
    if numero is None:
        ports = {gevent or PORT_GEVENT_DEFAUT, longpolling} - {0}
    elif numero >= 18:
        ports = {gevent or PORT_GEVENT_DEFAUT}
    elif numero >= 16:
        ports = {longpolling or gevent or PORT_GEVENT_DEFAUT}
    else:
        ports = {longpolling or PORT_GEVENT_DEFAUT}
    return http, ports


def indice_production(options, derriere_nginx=False):
    """La configuration a-t-elle l'air d'un serveur de production ?

    Un proxy inverse qui sert Odoo, `proxy_mode`, un `dbfilter` posé ou le
    gestionnaire de bases fermé : chacun est un choix qu'on ne fait pas sur
    un poste de développement.
    """
    return bool(
        derriere_nginx
        or actif(options, "proxy_mode", False)
        or _texte(options.get("dbfilter"))
        or not actif(options, "list_db", True)
    )


def constats_options(options, mode=None, derriere_nginx=False):
    """Les constats sur les options d'Odoo, dans l'ordre du catalogue.

    `mode` est le st_mode du fichier lu, ou None ; `derriere_nginx` dit
    qu'un proxy nginx de la machine vise un port d'Odoo.
    """
    production = indice_production(options, derriere_nginx)
    constats = constats_mot_de_passe(options)
    if actif(options, "list_db", True):
        constats.append(Constat("list_db_enabled", ATTENTION, ""))
    # Sans dbfilter, Odoo n'expose que les bases de db_name quand il est
    # posé.
    if not _texte(options.get("dbfilter")) and not _texte(
        options.get("db_name")
    ):
        constats.append(
            Constat("dbfilter_empty", ATTENTION if production else INFO, "")
        )
    if actif(options, "http_enable", True):
        partout = ecoute_partout(options)
        proxy = actif(options, "proxy_mode", False)
        if proxy and partout:
            constats.append(Constat("proxy_mode_direct", ATTENTION, ""))
        if not proxy and derriere_nginx:
            constats.append(Constat("proxy_mode_missing", ATTENTION, ""))
        if partout:
            constats.append(Constat("http_interface_all", ATTENTION, ""))
    if _texte(options.get("db_user")) == "postgres":
        constats.append(Constat("db_user_postgres", CRITIQUE, ""))
    constats += constats_mode(options, mode)
    niveau_journal = _texte(options.get("log_level")).lower()
    if niveau_journal.startswith("debug"):
        constats.append(Constat("log_level_debug", ATTENTION, niveau_journal))
    if _entier(options.get("workers"), 0) <= 0:
        constats.append(
            Constat("workers_zero", ATTENTION if production else INFO, "")
        )
    if not actif(options, "without_demo", False):
        constats.append(
            Constat("demo_enabled", ATTENTION if production else INFO, "")
        )
    return constats


# --- Sockets en écoute -----------------------------------------------------


def portee_adresse(hexa, ordre=None):
    """ "all", "loopback" ou "other" pour une adresse de /proc/net/tcp*.

    Le noyau écrit chaque mot de 32 bits de l'adresse dans l'ordre d'octets
    de la machine : quatre mots pour IPv6, un pour IPv4. `ordre` vaut
    "little" ou "big", celui de la machine par défaut.
    """
    ordre = ordre or sys.byteorder
    try:
        brut = bytes.fromhex(hexa)
    except ValueError:
        return "other"
    if len(brut) not in (4, 16):
        return "other"
    if ordre == "little":
        brut = b"".join(brut[i : i + 4][::-1] for i in range(0, len(brut), 4))
    adresse = ipaddress.ip_address(brut)
    if getattr(adresse, "ipv4_mapped", None):
        adresse = adresse.ipv4_mapped
    if adresse.is_unspecified:
        return "all"
    if adresse.is_loopback:
        return "loopback"
    return "other"


def sockets_en_ecoute(texte, ordre=None):
    """[(portée, port)] des sockets TCP en écoute d'un /proc/net/tcp*.

    Chaque ligne après l'en-tête porte `sl adresse:port distante:port état
    …`, le port en hexadécimal ; les lignes illisibles sont sautées.
    """
    resultat = []
    for ligne in texte.splitlines()[1:]:
        champs = ligne.split()
        if len(champs) < 4 or champs[3].upper() != _ETAT_ECOUTE:
            continue
        adresse, _, port = champs[1].partition(":")
        try:
            numero = int(port, 16)
        except ValueError:
            continue
        resultat.append((portee_adresse(adresse, ordre=ordre), numero))
    return resultat


def constats_sockets(sockets, ports):
    """Un constat par port d'Odoo de `ports`, et pour 5432, qui écoute sur
    toutes les interfaces. `sockets` vient de `sockets_en_ecoute`."""
    partout = {port for portee, port in sockets if portee == "all"}
    constats = [
        Constat("port_odoo_all", ATTENTION, str(port))
        for port in sorted(set(ports) & partout)
    ]
    if PORT_POSTGRESQL in partout:
        constats.append(
            Constat("port_postgresql_all", ATTENTION, str(PORT_POSTGRESQL))
        )
    return constats


def lire_sockets(fichiers=FICHIERS_PROC):
    """Les sockets en écoute de la machine ; [] si /proc est illisible."""
    sockets = []
    for chemin in fichiers:
        try:
            with open(chemin, encoding="ascii", errors="replace") as f:
                sockets += sockets_en_ecoute(f.read())
        except OSError:
            continue
    return sockets


# --- nginx -----------------------------------------------------------------


def ports_nginx(textes_conf):
    """Les ports que les fichiers nginx de `textes_conf` visent, par
    `proxy_pass` ou par un `server` d'un bloc upstream. Les commentaires
    sont retirés avant la lecture."""
    ports = set()
    for texte in textes_conf:
        sans_commentaires = re.sub(r"#[^\n]*", "", texte)
        ports |= {int(p) for p in _CIBLE_NGINX.findall(sans_commentaires)}
    return ports


def lire_nginx(fichiers=FICHIERS_NGINX, dossiers=DOSSIERS_NGINX):
    """Le texte des fichiers nginx lisibles sans privilège ; les autres
    sont sautés."""
    chemins = list(fichiers)
    for dossier in dossiers:
        try:
            chemins += sorted(
                os.path.join(dossier, nom) for nom in os.listdir(dossier)
            )
        except OSError:
            continue
    textes_conf = []
    for chemin in chemins:
        if not os.path.isfile(chemin):
            continue
        try:
            with open(chemin, encoding="utf-8", errors="replace") as f:
                textes_conf.append(f.read())
        except OSError:
            continue
    return textes_conf


# --- PostgreSQL ------------------------------------------------------------


def listen_addresses(texte):
    """La valeur de `listen_addresses` d'un postgresql.conf, la dernière
    l'emportant comme pour PostgreSQL, le nom lu sans égard à la casse ;
    None si elle n'y est pas (le défaut de PostgreSQL est alors
    `localhost`)."""
    valeur = None
    for ligne in texte.splitlines():
        trouve = re.match(
            r"\s*listen_addresses\s*=?\s*('[^']*'|[^\s#]+)",
            ligne,
            re.IGNORECASE,
        )
        if trouve:
            valeur = trouve.group(1).strip("'")
    return valeur


def constats_postgresql_conf(texte, chemin):
    valeur = listen_addresses(texte)
    if valeur is None:
        return []
    adresses = {a.strip() for a in valeur.split(",")}
    if adresses & set(ADRESSES_TOUTES_PG):
        return [Constat("pg_listen_all", ATTENTION, chemin)]
    return []


def _est_masque(champ):
    """Un masque IPv4 ou IPv6 écrit à part, comme `255.255.255.0`."""
    try:
        ipaddress.ip_address(champ)
    except ValueError:
        return False
    return "/" not in champ


def _champs_hba(ligne):
    """Les champs d'un enregistrement de pg_hba.conf : séparés par des
    espaces ou des tabulations, `#` hors guillemets ouvre un commentaire,
    un champ entre guillemets doubles garde ses espaces et ses guillemets
    (un mot-clé cité, comme "all", perd ainsi son sens spécial)."""
    champs, courant, cite = [], "", False
    for car in ligne:
        if cite:
            courant += car
            cite = car != '"'
        elif car == '"':
            courant += car
            cite = True
        elif car == "#":
            break
        elif car in " \t":
            if courant:
                champs.append(courant)
            courant = ""
        else:
            courant += car
    if courant:
        champs.append(courant)
    return champs


def enregistrements_hba(texte):
    """[(numéro, champs)] d'un pg_hba.conf. Une barre oblique inverse en
    fin de ligne continue l'enregistrement sur la suivante, même dans un
    commentaire ; `numéro` est celui de sa première ligne."""
    resultat = []
    tampon, debut = "", 0
    for numero, ligne in enumerate(texte.splitlines(), 1):
        if not tampon:
            debut = numero
        if ligne.endswith("\\"):
            tampon += ligne[:-1]
            continue
        champs = _champs_hba(tampon + ligne)
        tampon = ""
        if champs:
            resultat.append((debut, champs))
    if tampon and _champs_hba(tampon):
        resultat.append((debut, _champs_hba(tampon)))
    return resultat


def lignes_hba(texte):
    """[(numéro, type, adresse, méthode, ligne normalisée)] d'un
    pg_hba.conf. Les inclusions et les lignes incomplètes sont sautées ;
    `adresse` vaut "" pour une ligne `local`, et une adresse suivie de son
    masque les réunit sous la forme `adresse masque`.

    La ligne normalisée s'arrête à la méthode : les options qui la suivent
    peuvent porter un secret (`ldapbindpasswd`, `radiussecrets`) et ne sont
    ni rendues ni rangées."""
    resultat = []
    for numero, champs in enregistrements_hba(texte):
        if len(champs) < 4 or champs[0].startswith("include"):
            continue
        genre = champs[0].lower()
        if genre == "local":
            adresse, fin = "", 3
        elif genre.startswith("host") and len(champs) >= 5:
            adresse, fin = champs[3], 4
            if len(champs) >= 6 and _est_masque(champs[4]):
                adresse = f"{adresse} {champs[4]}"
                fin = 5
        else:
            continue
        methode = champs[fin].strip('"').lower()
        resultat.append(
            (numero, genre, adresse, methode, " ".join(champs[: fin + 1]))
        )
    return resultat


def _adresse_ouverte(adresse):
    """`all`, un réseau de préfixe nul (`0.0.0.0/0`, `::0/0`) ou un masque
    nul écrit à part : toute adresse correspond."""
    if adresse.lower() == "all":
        return True
    parties = adresse.split()
    try:
        if len(parties) == 2:
            return ipaddress.ip_address(parties[1]).is_unspecified
        if len(parties) == 1 and "/" in parties[0]:
            reseau = ipaddress.ip_network(parties[0], strict=False)
            return reseau.prefixlen == 0
    except ValueError:
        return False
    return False


def _adresse_locale(adresse):
    """`samehost`, `localhost` ou une adresse de bouclage, avec ou sans
    masque."""
    if adresse.lower() in ADRESSES_LOCALES_HBA:
        return True
    try:
        return ipaddress.ip_network(
            adresse.split()[0], strict=False
        ).is_loopback
    except (ValueError, IndexError):
        return False


def constats_pg_hba(texte, chemin):
    """Les constats d'un pg_hba.conf : `trust` sur une ligne `local` ou sur
    une adresse de bouclage (attention), `trust` sur toute autre adresse
    (critique), et toute ligne ouverte à toutes les adresses qui ne la
    rejette pas (attention). Le contexte est `chemin:numéro ligne`."""
    constats = []
    for numero, genre, adresse, methode, ligne in lignes_hba(texte):
        contexte = f"{chemin}:{numero} {ligne}"
        ouverte = genre != "local" and _adresse_ouverte(adresse)
        if methode == "trust":
            if genre == "local" or _adresse_locale(adresse):
                constats.append(
                    Constat("pg_hba_trust_local", ATTENTION, contexte)
                )
            else:
                constats.append(
                    Constat("pg_hba_trust_host", CRITIQUE, contexte)
                )
        elif ouverte and methode != "reject":
            constats.append(
                Constat("pg_hba_open_address", ATTENTION, contexte)
            )
    return constats


def fichiers_postgresql(famille, globber=glob.glob):
    """Les fichiers PostgreSQL candidats pour `famille`, ceux de toutes les
    familles quand elle est inconnue, sans doublon.

    Un dossier sans joker reste candidat même s'il n'existe pas :
    `etat_fichier` tranche ensuite. Un motif à joker dont le parent est
    illisible ne rend rien par `glob`, et ses fichiers ne sont pas
    examinés."""
    if famille in EMPLACEMENTS_POSTGRESQL:
        emplacements = EMPLACEMENTS_POSTGRESQL[famille]
    else:
        emplacements = tuple(
            e for es in EMPLACEMENTS_POSTGRESQL.values() for e in es
        )
    fichiers = []
    for motif, noms in emplacements:
        dossiers = sorted(globber(motif)) if "*" in motif else [motif]
        fichiers += [os.path.join(d, nom) for d in dossiers for nom in noms]
    return list(dict.fromkeys(fichiers))


def etat_fichier(chemin):
    """ "lisible", "illisible" (présent ou derrière un dossier fermé) ou
    "absent"."""
    try:
        os.stat(chemin)
    except PermissionError:
        return "illisible"
    except OSError:
        return "absent"
    return "lisible" if os.access(chemin, os.R_OK) else "illisible"


def commande_sudo_cat(chemin):
    return ["sudo", "cat", "--", chemin]


def constats_fichier_postgresql(chemin, texte):
    """Les constats d'un fichier PostgreSQL, selon son nom : pg_hba.conf,
    ou un fichier de paramètres (postgresql.conf, postgresql.auto.conf)."""
    if os.path.basename(chemin) == PG_HBA:
        return constats_pg_hba(texte, chemin)
    return constats_postgresql_conf(texte, chemin)


# --- Rapports --------------------------------------------------------------


class Rapport:
    """Le JSON d'un audit : `cible`, `date`, `odoo`, `postgresql_lus` et
    `constats`, une liste de dicts {code, severite, contexte}."""

    def __init__(self, donnees, dossier=""):
        self.donnees = donnees if isinstance(donnees, dict) else {}
        self.dossier = dossier

    @classmethod
    def lire(cls, dossier):
        """Le rapport d'un dossier ; lève OSError ou ValueError s'il est
        illisible."""
        donnees = security_tools.lire_json(os.path.join(dossier, NOM_JSON))
        if not isinstance(donnees, dict):
            raise ValueError(NOM_JSON)
        return cls(donnees, dossier=dossier)

    @property
    def nom(self):
        return os.path.basename(self.dossier.rstrip(os.sep))

    @property
    def cible(self):
        return str(self.donnees.get("cible", ""))

    @property
    def date(self):
        return str(self.donnees.get("date", ""))

    @property
    def postgresql_lus(self):
        lus = self.donnees.get("postgresql_lus")
        return [str(c) for c in lus] if isinstance(lus, list) else []

    @property
    def constats(self):
        """Les constats, du plus grave au moins grave ; une entrée mal
        formée est écartée, une sévérité inconnue lue comme `info`, et une
        liste qui n'en est pas une lue comme vide."""
        entrees = self.donnees.get("constats")
        if not isinstance(entrees, list):
            entrees = []
        resultat = []
        for entree in entrees:
            if not isinstance(entree, dict) or not entree.get("code"):
                continue
            severite = entree.get("severite")
            if severite not in SEVERITES:
                severite = INFO
            resultat.append(
                Constat(
                    str(entree["code"]),
                    severite,
                    str(entree.get("contexte") or ""),
                )
            )
        return trier(resultat)


def trier(constats):
    """Du plus grave au moins grave, l'ordre d'origine gardé à sévérité
    égale."""
    return sorted(constats, key=lambda c: SEVERITES.index(c.severite))


def donnees_rapport(cible, constats, postgresql_lus=(), odoo="", date=None):
    """Le dict que l'audit range en JSON : des constats, jamais une valeur
    d'option."""
    date = date or datetime.datetime.now().isoformat(timespec="seconds")
    return {
        "version": VERSION_RAPPORT,
        "date": date,
        "cible": cible,
        "odoo": odoo,
        "postgresql_lus": list(postgresql_lus),
        "constats": [c._asdict() for c in constats],
    }


def compter(constats):
    """{sévérité: nombre}, les trois sévérités toujours présentes."""
    compte = Counter(c.severite for c in constats)
    return {s: compte.get(s, 0) for s in SEVERITES}


def filtrer(constats, severite_min=""):
    """Les constats de sévérité `severite_min` ou plus grave ; tous si elle
    est vide. Lève ValueError pour une sévérité inconnue."""
    severite_min = (severite_min or "").strip().lower()
    if not severite_min:
        return list(constats)
    if severite_min not in SEVERITES:
        raise ValueError(severite_min)
    plafond = SEVERITES.index(severite_min)
    return [c for c in constats if SEVERITES.index(c.severite) <= plafond]


def _cle(constat):
    return (constat.code, constat.contexte)


def comparer(ancien, nouveau):
    """{apparus, resolus} de l'audit `ancien` à l'audit `nouveau`. Un
    constat est le même d'un audit à l'autre à code et contexte égaux ; un
    changement de sévérité seul ne fait rien apparaître."""
    avant = {_cle(c) for c in ancien.constats}
    apres = {_cle(c) for c in nouveau.constats}
    return {
        "apparus": [c for c in nouveau.constats if _cle(c) not in avant],
        "resolus": [c for c in ancien.constats if _cle(c) not in apres],
    }


def libelle_compte(compte):
    return t("%s critical, %s warning(s), %s info") % (
        compte[CRITIQUE],
        compte[ATTENTION],
        compte[INFO],
    )


def en_markdown(rapport):
    """Le rapport en Markdown : en-tête, comptes, puis un tableau des
    constats avec leur explication et leur correctif."""

    def cellule(texte):
        return (texte or "").replace("|", "\\|").replace("\n", " ")

    constats = rapport.constats
    lignes = [
        f"# {t('Odoo and PostgreSQL configuration')} — {rapport.nom}",
        "",
        f"- {t('Date:')} {rapport.date}",
        f"- {t('Target:')} {rapport.cible}",
        f"- {t('Odoo version:')} {rapport.donnees.get('odoo', '')}",
        f"- {t('PostgreSQL files read:')}"
        f" {', '.join(rapport.postgresql_lus) or t('None.')}",
        f"- {libelle_compte(compter(constats))}",
        "",
        f"## {t('Findings')} ({len(constats)})",
        "",
    ]
    if not constats:
        lignes += [t("None."), ""]
        return "\n".join(lignes)
    lignes += [
        f"| {t('Severity')} | {t('Finding')} | {t('Details')} |"
        f" {t('Explanation')} | {t('Solution')} |",
        "|---|---|---|---|---|",
    ]
    for c in constats:
        titre, explication, correctif = textes(c.code)
        lignes.append(
            f"| {c.severite.upper()} | {cellule(titre)}"
            f" | {cellule(c.contexte)} | {cellule(explication)}"
            f" | {cellule(correctif)} |"
        )
    lignes.append("")
    return "\n".join(lignes)


def resume_tableau_de_bord(base=None):
    """La ligne du tableau de bord : le dernier audit rangé, jamais un
    nouvel audit. Critique dès un constat critique, attention dès un
    constat d'attention, sinon ok ; ne lève jamais."""
    nom = t("Odoo and PostgreSQL configuration")
    try:
        executions = security_tools.executions_connues(
            OUTIL, NOM_JSON, base=base
        )
        if not executions:
            return security_tools.resume_jamais(nom, cle=OUTIL)
        dossier = executions[0]
        try:
            rapport = Rapport.lire(dossier)
        except (OSError, ValueError) as erreur:
            return security_tools.resume(
                nom,
                security_tools.ETAT_INCONNU,
                f"{t('Report not readable:')} {erreur}",
                dossier=dossier,
                cle=OUTIL,
            )
        constats = rapport.constats
        compte = compter(constats)
        if compte[CRITIQUE]:
            etat = security_tools.ETAT_CRITIQUE
        elif compte[ATTENTION]:
            etat = security_tools.ETAT_ATTENTION
        else:
            etat = security_tools.ETAT_OK
        details = [
            f"{c.severite.upper()} {textes(c.code)[0]}"
            for c in constats
            if c.severite != INFO
        ][:5]
        return security_tools.resume(
            nom,
            etat,
            libelle_compte(compte),
            dossier=dossier,
            details=details,
            cle=OUTIL,
        )
    except Exception as erreur:  # le tableau de bord ne lève jamais
        return security_tools.resume(
            nom,
            security_tools.ETAT_INCONNU,
            str(erreur) or type(erreur).__name__,
            cle=OUTIL,
        )


def version_odoo(base=None):
    """La version d'Odoo du checkout, lue dans `.odoo-version`, ou ""."""
    chemin = os.path.join(base or security_tools.racine(), ".odoo-version")
    try:
        with open(chemin, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def chemin_saisi_valide(reponse):
    """Le chemin absolu d'un fichier saisi, ou None : vide, ouvert par
    « - » ou absent, il est refusé."""
    reponse = (reponse or "").strip()
    if not reponse or reponse.startswith("-"):
        return None
    chemin = os.path.abspath(os.path.expanduser(reponse))
    return chemin if os.path.isfile(chemin) else None


# --- Menu ------------------------------------------------------------------


class OdooConfigMenuMixin(security_tools.SecurityToolMixin):
    """TODO › Execute › Security › Odoo and PostgreSQL configuration."""

    def prompt_execute_odoo_config(self):
        print(t("Odoo and PostgreSQL configuration audit"))
        choices = [
            {"section": t("Odoo config: audit")},
            {"prompt_description": t("Status of the configuration audits")},
            {"prompt_description": t("Audit the ERPLibre config.conf")},
            {"prompt_description": t("Audit a configuration file by path")},
            {"section": t("Odoo config: analysis")},
            {"prompt_description": t("Summary of a report")},
            {"prompt_description": t("Findings of a report, by severity")},
            {"prompt_description": t("Compare two audits")},
            {"prompt_description": t("Export a report to Markdown")},
            {"prompt_description": t("Explanation of every check")},
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.execute_odoocfg_status()
            elif status == "2":
                self.execute_odoocfg_audit(CIBLE_DEPOT)
            elif status == "3":
                self.execute_odoocfg_audit(CIBLE_CHEMIN)
            elif status == "4":
                self.execute_odoocfg_summary()
            elif status == "5":
                self.execute_odoocfg_findings()
            elif status == "6":
                self.execute_odoocfg_compare()
            elif status == "7":
                self.execute_odoocfg_export()
            elif status == "8":
                self.execute_odoocfg_checks()
            else:
                print(t("Command not found !"))

    def execute_odoocfg_status(self):
        dossier = security_tools.dossier_rapports(OUTIL)
        rapports = security_tools.executions_connues(OUTIL, NOM_JSON)
        print(f"{t('Reports folder:')} {dossier}")
        print(f"{t('Audits kept:')} {len(rapports)}")
        for chemin in rapports[:5]:
            self._odoocfg_ligne_rapport(chemin)

    # --- Audit ---

    def execute_odoocfg_audit(self, cible):
        """Audite le config.conf du dépôt (CIBLE_DEPOT) ou un fichier saisi
        (CIBLE_CHEMIN), puis range le rapport."""
        # La version du checkout ne vaut que pour son propre config.conf :
        # un fichier saisi peut servir une autre version d'Odoo.
        version = ""
        if cible == CIBLE_DEPOT:
            chemin = os.path.join(security_tools.racine(), "config.conf")
            suffixe = CIBLE_DEPOT
            version = version_odoo()
        else:
            reponse = input(f"💬 {t('Configuration file to audit: ')}")
            chemin = chemin_saisi_valide(reponse)
            if not chemin:
                print(f"❌ {t('Path not found:')} {reponse.strip()}")
                return
            suffixe = os.path.basename(chemin)
        print(
            t(
                "The audit reads local files only; nothing leaves this"
                " machine. The sockets and the PostgreSQL files are those"
                " of this machine."
            )
        )
        try:
            with open(chemin, encoding="utf-8", errors="replace") as f:
                texte = f.read()
            mode = os.stat(chemin).st_mode
            options = lire_options(texte)
        except (OSError, ValueError) as erreur:
            print(f"❌ {t('Configuration file not readable:')} {erreur}")
            return
        http, gevent = ports_odoo(options, version=version)
        derriere_nginx = bool(ports_nginx(lire_nginx()) & ({http} | gevent))
        constats = constats_options(
            options, mode=mode, derriere_nginx=derriere_nginx
        )
        constats += constats_sockets(lire_sockets(), {http} | gevent)
        constats_pg, lus = self._odoocfg_postgresql()
        constats += constats_pg
        try:
            dossier = security_tools.creer_dossier(OUTIL, suffixe)
        except OSError as erreur:
            print(f"❌ {t('Cannot create the reports folder:')} {erreur}")
            return
        donnees = donnees_rapport(
            chemin, trier(constats), postgresql_lus=lus, odoo=version
        )
        try:
            security_tools.ecrire_prive(
                os.path.join(dossier, NOM_JSON), json.dumps(donnees, indent=2)
            )
            rapport = Rapport.lire(dossier)
        except (OSError, ValueError) as erreur:
            print(f"❌ {t('Report not readable:')} {erreur}")
            return
        print(f"\n✅ {t('Audit kept in:')} {dossier}")
        self._odoocfg_resume(rapport)

    def _odoocfg_postgresql(self):
        """(constats, fichiers lus) des fichiers PostgreSQL de la machine.

        Les fichiers lisibles se lisent directement ; pour les autres, les
        commandes `sudo cat` s'affichent et une seule question les couvre
        toutes. Un refus ou un échec laisse un constat « non vérifié ».
        """
        candidats = fichiers_postgresql(todo_install.family())
        etats = {c: etat_fichier(c) for c in candidats}
        if all(e == "absent" for e in etats.values()):
            return [Constat("pg_files_absent", INFO, "")], []
        constats, lus, fermes = [], [], []
        for chemin, etat in etats.items():
            if etat == "lisible":
                try:
                    with open(chemin, encoding="utf-8", errors="replace") as f:
                        constats += constats_fichier_postgresql(
                            chemin, f.read()
                        )
                    lus.append(chemin)
                    continue
                except OSError:
                    pass
            if etat != "absent":
                fermes.append(chemin)
        if fermes:
            print(
                t("These PostgreSQL files are not readable by this account:")
            )
            for chemin in fermes:
                security_tools.afficher_commande(commande_sudo_cat(chemin))
            accord = self._is_yes(
                input(f"💬 {t('Read them with sudo? (y/N): ')}")
            )
            for chemin in fermes:
                code, texte = 1, ""
                if accord:
                    # `sortie` décode en texte : un octet hors de l'encodage
                    # local lève UnicodeDecodeError, une ValueError.
                    try:
                        code, texte = security_tools.sortie(
                            commande_sudo_cat(chemin), timeout=120
                        )
                    except ValueError:
                        code, texte = 1, ""
                if code == 0:
                    constats += constats_fichier_postgresql(chemin, texte)
                    lus.append(chemin)
                else:
                    constats.append(Constat("pg_file_not_read", INFO, chemin))
        return constats, lus

    # --- Analyse ---

    def execute_odoocfg_summary(self):
        rapport = self._odoocfg_choisir_rapport()
        if rapport:
            self._odoocfg_resume(rapport)

    def execute_odoocfg_findings(self):
        rapport = self._odoocfg_choisir_rapport()
        if not rapport:
            return
        reponse = input(
            f"💬 {t('Minimum severity: critical, warning, info (Enter: all): ')}"
        )
        try:
            constats = filtrer(rapport.constats, reponse)
        except ValueError:
            print(f"{t('Error, cannot understand value')} '{reponse.strip()}'")
            return
        if not constats:
            print(t("No finding matches."))
            return
        for c in constats:
            self._odoocfg_afficher_constat(c)

    def execute_odoocfg_compare(self):
        if len(security_tools.executions_connues(OUTIL, NOM_JSON)) < 2:
            print(t("Two audits are needed to compare."))
            return
        print(t("Older audit:"))
        ancien = self._odoocfg_choisir_rapport(defaut=1)
        if not ancien:
            return
        print(t("Newer audit:"))
        nouveau = self._odoocfg_choisir_rapport(defaut=0)
        if not nouveau:
            return
        if ancien.cible != nouveau.cible:
            print(
                f"⚠ {t('The two audits do not cover the same file.')}"
                f" ({ancien.cible} → {nouveau.cible})"
            )
        print(
            f"{libelle_compte(compter(ancien.constats))} →"
            f" {libelle_compte(compter(nouveau.constats))}"
        )
        ecart = comparer(ancien, nouveau)
        for titre, constats, signe in (
            (t("New findings"), ecart["apparus"], "+"),
            (t("Resolved findings"), ecart["resolus"], "-"),
        ):
            print(f"\n── {titre} ({len(constats)}) ──")
            for c in constats:
                contexte = f" — {c.contexte}" if c.contexte else ""
                print(
                    f" {signe} [{c.severite.upper()}]"
                    f" {textes(c.code)[0]}{contexte}"
                )

    def execute_odoocfg_export(self):
        rapport = self._odoocfg_choisir_rapport()
        if not rapport:
            return
        cible = os.path.join(rapport.dossier, NOM_MARKDOWN)
        try:
            security_tools.ecrire_prive(cible, en_markdown(rapport))
        except OSError as erreur:
            print(f"❌ {erreur}")
            return
        print(f"✅ {t('Markdown written:')} {cible}")

    def execute_odoocfg_checks(self):
        for titre, explication, correctif in catalogue().values():
            print(f"\n• {titre}")
            print(f"\t{explication}")
            print(f"\t{t('Solution')}: {correctif}")

    # --- Aides ---

    def _odoocfg_choisir_rapport(self, defaut=0):
        """Le rapport choisi parmi les audits gardés, ou None."""
        rapports = security_tools.executions_connues(OUTIL, NOM_JSON)
        if not rapports:
            print(
                t("No audit yet: run « %s » first.")
                % t("Audit the ERPLibre config.conf")
            )
            return None
        for i, chemin in enumerate(rapports, 1):
            self._odoocfg_ligne_rapport(chemin, numero=i)
        index = self._secu_choisir(
            rapports, t("Audit number (default: %s): "), defaut=defaut
        )
        if index is None:
            return None
        try:
            return Rapport.lire(rapports[index])
        except (OSError, ValueError) as erreur:
            print(f"❌ {t('Report not readable:')} {erreur}")
            return None

    def _odoocfg_ligne_rapport(self, chemin, numero=None):
        tete = f"\t{numero}: " if numero else "\t"
        try:
            rapport = Rapport.lire(chemin)
        except (OSError, ValueError) as erreur:
            print(f"{tete}{os.path.basename(chemin)} — {erreur}")
            return
        print(
            f"{tete}{rapport.nom} — "
            f"{libelle_compte(compter(rapport.constats))}"
        )

    def _odoocfg_resume(self, rapport):
        constats = rapport.constats
        print(
            f"\n── {t('Odoo and PostgreSQL configuration')} {rapport.nom} ──"
        )
        print(f"{t('Date:')} {rapport.date}")
        print(f"{t('Target:')} {rapport.cible}")
        print(f"{t('Odoo version:')} {rapport.donnees.get('odoo', '')}")
        print(
            f"{t('PostgreSQL files read:')}"
            f" {', '.join(rapport.postgresql_lus) or t('None.')}"
        )
        print(libelle_compte(compter(constats)))
        for c in constats:
            if c.severite != INFO:
                icone = "🔴" if c.severite == CRITIQUE else "⚠"
                print(f"\t{icone} {textes(c.code)[0]}")

    def _odoocfg_afficher_constat(self, constat):
        titre, explication, correctif = textes(constat.code)
        icone = {CRITIQUE: "🔴", ATTENTION: "⚠"}.get(constat.severite, "💡")
        print(f"\n{icone} [{constat.severite.upper()}] {titre}")
        if constat.contexte:
            print(f"\t{t('Details')}: {constat.contexte}")
        if explication:
            print(f"\t{explication}")
        if correctif:
            print(f"\t{t('Solution')}: {correctif}")
