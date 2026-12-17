#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""fail2ban d'un hôte : sonde, sources de journal d'Odoo, fichiers gérés.

Ce module n'exécute rien : il rend le texte des fichiers de fail2ban, les
argv de ses commandes et les messages d'état, que plan.py place dans ses
étapes. Sa sonde est un script POSIX envoyé sur stdin, comme FACTS_SCRIPT ;
un champ qu'elle n'a pas pu lire reste None (« inconnu », jamais « non »).

Les fichiers gérés ne touchent pas aux prisons des autres : chaque réglage
est posé dans la section de la prison, jamais dans `[DEFAULT]`.
`jail.d/erplibre.conf` porte sshd, les prisons nginx et recidive ;
`jail.d/erplibre-odoo-<nom>.conf` une prison Odoo par workspace ;
`filter.d/erplibre-odoo.conf` le filtre commun ; `fail2ban.d/erplibre.local`
la seule durée de purge de la base, quand recidive bannit plus longtemps
qu'elle ne garde ses bannissements. Chaque `ignoreip` commence par
`%(known/ignoreip)s`, qui reprend la liste blanche de l'administrateur.

Une prison Odoo n'existe que là où l'adresse journalisée est sûre : derrière
nginx avec proxy_mode et des ports Odoo injoignables sans nginx, ou en git
sans nginx ni proxy_mode. Ailleurs, la prison bannirait l'adresse de nginx,
d'un CDN ou une adresse forgée dans X-Forwarded-For : elle est sautée, avec
un avertissement.

Compatible Python 3.8, bibliothèque standard seulement.
"""

from __future__ import annotations

import hashlib
import ipaddress
import posixpath
import re
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from . import firewall
from .common import (
    Message,
    ValidationError,
    check_ip,
    check_workspace_path,
    compose_project_name,
    slug,
)

JAIL_DIR = "/etc/fail2ban/jail.d"
FILTER_DIR = "/etc/fail2ban/filter.d"
ACTION_DIR = "/etc/fail2ban/action.d"
HOST_JAIL_PATH = JAIL_DIR + "/erplibre.conf"
SERVER_LOCAL_PATH = "/etc/fail2ban/fail2ban.d/erplibre.local"
ODOO_FILTER = "erplibre-odoo"
ODOO_FILTER_PATH = FILTER_DIR + "/erplibre-odoo.conf"
# Nom de prison et de fichier : ODOO_JAIL_PREFIX + <nom>.
ODOO_JAIL_PREFIX = "erplibre-odoo-"
# La chaîne iptables « f2b-<prison> » tient en 28 caractères au plus.
ODOO_JAIL_MAX = 24
# Cible de journal par défaut de fail2ban (amont, Debian, Ubuntu, Arch).
FAIL2BAN_LOG = "/var/log/fail2ban.log"
# git au premier plan : LOG_ROOT/<slug>/odoo.log.
LOG_ROOT = "/var/log/erplibre"
# Couvre les journaux d'erreur des vhosts générés (…-error.log).
NGINX_ERROR_LOG = "/var/log/nginx/*error.log"
SSHD_JOURNALMATCH = (
    "_SYSTEMD_UNIT=sshd.service + _SYSTEMD_UNIT=ssh.service"
    " + _COMM=sshd + _COMM=sshd-session"
)
RECIDIVE_JOURNALMATCH = "_SYSTEMD_UNIT=fail2ban.service PRIORITY=5"
JOURNAL_LOGTARGETS = ("SYSTEMD-JOURNAL", "SYSLOG", "STDOUT", "STDERR")
MIN_FAIL2BAN = (0, 10)
ODOO_LOGGER = "odoo.addons.base.models.res_users"
# Le correctif de log_handler que le plan ajoute quand le niveau masque les
# échecs de connexion.
ODOO_LOG_HANDLER = ODOO_LOGGER + ":INFO"
DEFAULTS = {
    "maxretry": 5,
    "findtime": 600,
    "bantime": 3600,
    "recidive_maxretry": 5,
    "recidive_findtime": 86400,
    "recidive_bantime": 604800,
}
# outil -> (action par port, action tous ports).
# firewalld : pas firewallcmd-rich-rules. Ses règles riches vont dans la
# zone par défaut, évaluée APRÈS la policy erplibre (priorité -100), dont
# l'accept met fin à la chaîne : le bannissement ne bloquerait aucun des
# ports qu'elle ouvre. firewallcmd-ipset pose une règle directe (table
# iptables à part, ou chaîne évaluée avant les zones et les policies) :
# son refus l'emporte sur un accept de firewalld. Il lui faut ipset.
BANACTIONS = {
    "ufw": ("ufw", "ufw"),
    "firewalld": (
        "firewallcmd-ipset[actiontype=<multiport>]",
        "firewallcmd-ipset[actiontype=<allports>]",
    ),
    "nftables": ("nftables-multiport", "nftables-allports"),
    "iptables": ("iptables-multiport", "iptables-allports"),
}
# Premier fail2ban dont l'action ufw ajoute par `ufw prepend` (paramètre
# `add`). Avant, elle insère par `ufw insert 1` : ufw refuse une règle IPv6
# à une position tenue par une règle IPv4 (« Invalid position »), et les
# règles ERPLibre de tête en sont une. Une version plus ancienne ou
# inconnue bannit par iptables-*, qui traite les deux familles.
UFW_PREPEND_FAIL2BAN = (1, 0, 1)
# Odoo 12 à 17 : « … res_users: Login failed for db:D login:L from IP ».
# Odoo 18 ajoute le suffixe de performance du fil de la requête
# (« 3 0.004 0.010 », un mode de curseur quand db_replica_host est réglé)
# ou « - - - » ailleurs ; un terminal ajoute des couleurs ANSI ; syslog
# écrit « res_users:Login ». L'ancrage en FIN de ligne, sur le dernier
# « from <ADDR> » suivi du seul suffixe, empêche un identifiant saisi
# « x from 192.0.2.10 » de détourner le bannissement sur UNE ligne.
# Limite : Odoo journalise l'identifiant tel quel, retour à la ligne
# compris, et fail2ban lit ligne par ligne ; un identifiant qui finit par
# « from <adresse> », suffixe imité compris, puis un saut de ligne, écrit
# une première ligne identique à un vrai échec. Aucune expression ligne à
# ligne ne l'écarte : la prison peut bannir une adresse choisie, et seul
# ignoreip protège les adresses qui ne doivent jamais l'être.
ODOO_FAILREGEX = (
    r"^.*\bodoo\.addons\.base\.models\.res_users:\s?"
    r"Login failed for db:\S* login:.* from <ADDR>"
    r"(?:\s+(?:\x1b\[[0-9;]*m)*(?:[\d.]+|-|r[ow](?:->rw)?)"
    r"(?:\x1b\[[0-9;]*m)*){0,4}\s*$"
)
# Tout nom de prison : débannissement, état, sortie de la sonde.
_JAIL_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_BANACTION_RE = re.compile(r"^[A-Za-z0-9_.\-\[\]=<>,]+$")
_VERSION_RE = re.compile(r"^\d+(?:\.\d+)*$")
_UNIT_RE = re.compile(r"^[A-Za-z0-9_.@-]+$")
_PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

MANAGED_HEADER = (
    "# Géré par ERPLibre deploy_local : réécrit à chaque application,"
    " ne pas modifier."
)
# Première ligne d'une prison Odoo : le chemin PHYSIQUE du workspace, relu
# par parse_jail_file pour garder ou oublier la prison d'un workspace que
# la recherche ne voit pas.
WORKSPACE_HEADER = "# erplibre-workspace: "
_WORKSPACE_HEADER_RE = re.compile(r"^#\s*erplibre-workspace:\s*(\S.*?)\s*$")


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
@dataclass
class Fail2banConfig:
    """Ce que l'opérateur demande à fail2ban ; `validate` normalise.

    `odoo` donne une prison par workspace dont la source de journal est
    sûre. `fix_proxy_mode` et `fix_log_source` autorisent le plan à
    corriger un workspace (proxy_mode, pilote de journal, logfile,
    log_handler) puis à le redémarrer. `behind_cdn` saute les prisons nginx
    et Odoo : derrière un proxy de CDN, les deux ne voient que ses adresses.
    `banaction` None laisse choose_banaction décider. `forget` : chemins
    de workspaces dont la prison n'est plus gardée quand la recherche ne
    les voit pas (voir carried_jails).
    """

    install: bool = True
    sshd: bool = True
    odoo: bool = True
    nginx: bool = True
    recidive: bool = True
    maxretry: int = 5
    findtime: int = 600
    bantime: int = 3600
    recidive_bantime: int = 604800
    recidive_findtime: int = 86400
    recidive_maxretry: int = 5
    ignore_ips: List[str] = field(default_factory=list)
    fix_proxy_mode: bool = True
    fix_log_source: bool = True
    behind_cdn: bool = False
    banaction: Optional[str] = None
    forget: List[str] = field(default_factory=list)

    _BOOLS = (
        "install",
        "sshd",
        "odoo",
        "nginx",
        "recidive",
        "fix_proxy_mode",
        "fix_log_source",
        "behind_cdn",
    )
    # nom -> (minimum, maximum) ; -1 (bannissement permanent) est refusé.
    _RANGES = {
        "maxretry": (1, 100),
        "findtime": (60, 604800),
        "bantime": (60, 31536000),
        "recidive_maxretry": (1, 100),
        "recidive_findtime": (60, 31536000),
        "recidive_bantime": (60, 31536000),
    }

    def validate(self) -> "Fail2banConfig":
        """Vérifie chaque réglage, normalise les nombres et les réseaux.

        Un entier peut arriver en texte (« 600 ») ; un booléen n'est pas
        un entier. Les réseaux passent par firewall.check_cidr, sans
        doublon. Lève ValidationError sur la première valeur refusée.
        """

        def bad(name, value):
            return ValidationError(
                "Invalid fail2ban setting {name}: {value}",
                name=name,
                value=value,
            )

        for name in self._BOOLS:
            if not isinstance(getattr(self, name), bool):
                raise bad(name, getattr(self, name))
        for name, (low, high) in self._RANGES.items():
            value = getattr(self, name)
            if isinstance(value, bool):
                raise bad(name, value)
            if isinstance(value, str) and re.match(r"^\s*\d+\s*$", value):
                value = int(value)
            if not isinstance(value, int) or not low <= value <= high:
                raise bad(name, value)
            setattr(self, name, value)
        if not isinstance(self.ignore_ips, (list, tuple)):
            raise bad("ignore_ips", self.ignore_ips)
        networks = []
        for entry in self.ignore_ips:
            network = firewall.check_cidr(entry)
            if network not in networks:
                networks.append(network)
        self.ignore_ips = networks
        if self.banaction is not None:
            text = str(self.banaction).strip()
            if not text:
                self.banaction = None
            elif not _BANACTION_RE.match(text):
                raise bad("banaction", self.banaction)
            else:
                self.banaction = text
        if not isinstance(self.forget, (list, tuple)):
            raise bad("forget", self.forget)
        forget: List[str] = []
        for path in self.forget:
            path = check_workspace_path(path)
            if path not in forget:
                forget.append(path)
        self.forget = forget
        return self

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "Fail2banConfig":
        """Les clés inconnues sont ignorées ; aucune validation ici."""
        data = dict(data or {})
        known = set(cls.__dataclass_fields__)
        values = {k: v for k, v in data.items() if k in known}
        if "ignore_ips" in values:
            values["ignore_ips"] = list(values["ignore_ips"] or [])
        if "forget" in values:
            values["forget"] = [str(v) for v in values["forget"] or []]
        return cls(**values)


# --------------------------------------------------------------------------- #
# Faits et sonde
# --------------------------------------------------------------------------- #
@dataclass
class JailStatus:
    """Une prison telle que `fail2ban-client status <prison>` la décrit.

    `ignoreip` vient de `fail2ban-client get <prison> ignoreip` : None
    quand la liste n'a pas pu être lue, [] quand elle est vide.
    """

    name: str
    currently_failed: Optional[int] = None
    total_failed: Optional[int] = None
    currently_banned: Optional[int] = None
    total_banned: Optional[int] = None
    banned: List[str] = field(default_factory=list)
    ignoreip: Optional[List[str]] = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "JailStatus":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class Fail2banFacts:
    """Ce que la sonde a lu de fail2ban sur l'hôte. None = inconnu.

    `privileged` dit que les lectures réservées à root ont pu se faire
    (root, ou sudo sans mot de passe) : sans elles, `logtarget` ne vient que
    des fichiers, `dbpurgeage` et `jails` restent vides. `actions` liste
    les actions de ACTION_DIR, None quand le répertoire n'existe pas.
    `systemd_module` dit si l'interpréteur de fail2ban-server (python3
    avant l'installation) importe systemd.journal. `ipset` : la commande
    dont l'action firewallcmd-ipset a besoin est présente. `jail_files` :
    le texte de chaque prison Odoo gérée (chemin → contenu, lisible sans
    sudo : jail.d est en 0644). `log_exists` : pour chaque `logpath` de
    ces prisons, s'il existe ; un chemin dont le répertoire n'est pas
    traversable reste absent du dict (inconnu).
    """

    privileged: Optional[bool] = None
    installed: bool = False
    version: Optional[str] = None
    running: Optional[bool] = None
    enabled: Optional[bool] = None
    journal: bool = False
    systemd_module: Optional[bool] = None
    ipset: Optional[bool] = None
    logtarget: Optional[str] = None
    dbpurgeage: Optional[int] = None
    auth_log: Optional[str] = None
    actions: Optional[List[str]] = None
    managed_files: List[str] = field(default_factory=list)
    nginx_error_logs: List[str] = field(default_factory=list)
    limit_req_vhosts: List[str] = field(default_factory=list)
    jails: List[JailStatus] = field(default_factory=list)
    jail_files: Dict[str, str] = field(default_factory=dict)
    log_exists: Dict[str, bool] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "Fail2banFacts":
        data = dict(data or {})
        known = set(cls.__dataclass_fields__)
        values = {k: v for k, v in data.items() if k in known}
        values["jails"] = [
            j if isinstance(j, JailStatus) else JailStatus.from_dict(j)
            for j in values.get("jails") or []
        ]
        return cls(**values)

    def jail(self, name: str) -> Optional[JailStatus]:
        for status in self.jails:
            if status.name == name:
                return status
        return None

    def version_tuple(self) -> Optional[Tuple[int, ...]]:
        """« 1.0.2 » → (1, 0, 2) ; None quand la version est inconnue."""
        if not self.version or not _VERSION_RE.match(self.version):
            return None
        return tuple(int(part) for part in self.version.split("."))


# Un script POSIX sur stdin, une ligne « clé=valeur » par fait ; une clé
# répétée forme une liste. SUDO est vide pour root, « sudo -n » quand sudo
# répond sans mot de passe ; sans l'un ni l'autre, les lectures réservées à
# root (socket de fail2ban) ne sont pas tentées et leurs champs restent
# inconnus. Les fichiers lisibles par tous se lisent sans sudo. Le texte
# brut de `fail2ban-client status <prison>` tient entre les lignes
# jail_begin=<prison> et jail_end=<prison> ; le texte d'une prison Odoo
# gérée entre jfile_begin=<chemin> et jfile_end=<chemin>, suivi d'une
# ligne log_ok= ou log_missing= par logpath (« %% » rendu à « % »), ou
# log_unknown= quand son répertoire n'est pas traversable. Les @CHEMINS@
# sont remplacés par les constantes du module.
_PROBE_TEMPLATE = r"""
t() {
  if command -v timeout >/dev/null 2>&1; then timeout 5 "$@"; else "$@"; fi
}
has() { command -v "$1" >/dev/null 2>&1; }
first() {
  for c in "$@"; do
    if has "$c"; then command -v "$c"; return 0; fi
  done
  return 1
}
SUDO=
priv=0
if [ "$(id -u 2>/dev/null)" = 0 ]; then priv=1
elif sudo -n true >/dev/null 2>&1; then SUDO="sudo -n"; priv=1
fi
echo "priv=$priv"
B=/usr/bin; L=/usr/local/bin
client=$(first fail2ban-client $B/fail2ban-client $L/fail2ban-client)
if [ -n "$client" ]; then
  echo "installed=1"
  v=$(t "$client" --version 2>/dev/null | sed -n \
    -e 's/.*[[:space:]][Vv]\{0,1\}\([0-9][0-9.]*[0-9]\).*/\1/p' \
    -e 's/^\([0-9][0-9.]*[0-9]\)$/\1/p' | head -n 1)
  echo "version=$v"
else
  echo "installed=0"
fi
if has systemctl; then
  echo "running=$(systemctl is-active fail2ban 2>/dev/null)"
  echo "enabled=$(systemctl is-enabled fail2ban 2>/dev/null)"
fi
if has journalctl; then echo "journal=1"; else echo "journal=0"; fi
if first ipset /usr/sbin/ipset /sbin/ipset >/dev/null; then echo "ipset=1"
else echo "ipset=0"; fi
srv=$(first fail2ban-server $B/fail2ban-server $L/fail2ban-server)
py=
if [ -n "$srv" ] && [ -r "$srv" ]; then
  set -- $(head -n 1 "$srv" | sed -n 's/^#![[:space:]]*//p')
  py=${1:-}
  case "$py" in
    */env)
      [ $# -gt 0 ] && shift
      while [ $# -gt 0 ] && [ "${1#-}" != "$1" ]; do shift; done
      py=${1:-} ;;
  esac
fi
if [ -z "$py" ]; then py=python3; fi
if has "$py"; then
  if t "$py" -c 'import systemd.journal' >/dev/null 2>&1; then
    echo "systemd_module=1"; else echo "systemd_module=0"; fi
fi
E=/etc/fail2ban
lt=
for f in $E/fail2ban.conf $E/fail2ban.d/*.conf \
    $E/fail2ban.local $E/fail2ban.d/*.local; do
  [ -r "$f" ] || continue
  v=$(sed -n 's/^[[:space:]]*logtarget[[:space:]]*=[[:space:]]*//p' "$f" \
    | sed 's/[[:space:]].*//' | tail -n 1)
  if [ -n "$v" ]; then lt=$v; fi
done
echo "logtarget_conf=$lt"
for f in /var/log/auth.log /var/log/secure; do
  if [ -e "$f" ]; then echo "auth_log=$f"; break; fi
done
if [ -d @ACTION_DIR@ ]; then
  echo "actions_dir=1"
  for f in @ACTION_DIR@/*.conf; do
    [ -e "$f" ] || continue
    b=${f##*/}; echo "action=${b%.conf}"
  done
fi
for f in @JAIL_DIR@/erplibre*.conf @FILTER_DIR@/erplibre-*.conf \
    @SERVER_LOCAL_PATH@; do
  if [ -e "$f" ]; then echo "managed=$f"; fi
done
for f in @JAIL_DIR@/@ODOO_JAIL_PREFIX@*.conf; do
  [ -r "$f" ] || continue
  echo "jfile_begin=$f"
  cat -- "$f" 2>/dev/null
  echo ""
  echo "jfile_end=$f"
  sed -n 's/^[[:space:]]*logpath[[:space:]]*=[[:space:]]*//p' "$f" \
    2>/dev/null | while IFS= read -r l; do
    l=$(printf '%s\n' "$l" | sed -e 's/%%/%/g' -e 's/[[:space:]]*$//')
    [ -n "$l" ] || continue
    if [ -e "$l" ]; then echo "log_ok=$l"
    elif [ -x "$(dirname -- "$l")" ]; then echo "log_missing=$l"
    else echo "log_unknown=$l"; fi
  done
done
$SUDO sh -c 'for f in @NGINX_ERROR_LOG@; do
  if [ -e "$f" ]; then echo "nginx_error_log=$f"; fi; done' 2>/dev/null
N=/etc/nginx
$SUDO sh -c 'grep -l -E "^[[:space:]]*limit_req[[:space:]]" "$@" \
  2>/dev/null' sh $N/nginx.conf $N/sites-enabled/* $N/conf.d/*.conf \
  2>/dev/null | sed 's/^/limit_req=/'
if [ "$priv" = 1 ] && [ -n "$client" ]; then
  v=$(t $SUDO "$client" get logtarget 2>/dev/null \
    | sed -n 's/^`- *//p' | head -n 1)
  if [ -n "$v" ]; then echo "logtarget_live=$v"; fi
  v=$(t $SUDO "$client" get dbpurgeage 2>/dev/null \
    | sed -n 's/^`- *\([0-9][0-9]*\).*/\1/p' | head -n 1)
  if [ -n "$v" ]; then echo "dbpurgeage=$v"; fi
  list=$(t $SUDO "$client" status 2>/dev/null \
    | sed -n 's/.*Jail list:[[:space:]]*//p' | tr ',' ' ')
  for j in $list; do
    case "$j" in *[!A-Za-z0-9_.-]*) continue ;; esac
    echo "jail_begin=$j"
    t $SUDO "$client" status "$j" 2>/dev/null
    echo ""
    echo "jail_end=$j"
    if ig=$(t $SUDO "$client" get "$j" ignoreip 2>/dev/null); then
      echo "jail_ignore_read=$j"
      printf '%s\n' "$ig" \
        | sed -n "s/^[|\`]- *\([^[:space:]]\{1,\}\).*/jail_ignoreip=$j:\1/p"
    fi
  done
fi
true
"""

PROBE_SCRIPT = (
    _PROBE_TEMPLATE.replace("@ACTION_DIR@", ACTION_DIR)
    .replace("@JAIL_DIR@", JAIL_DIR)
    .replace("@FILTER_DIR@", FILTER_DIR)
    .replace("@SERVER_LOCAL_PATH@", SERVER_LOCAL_PATH)
    .replace("@ODOO_JAIL_PREFIX@", ODOO_JAIL_PREFIX)
    .replace("@NGINX_ERROR_LOG@", NGINX_ERROR_LOG)
)

_MULTI = (
    "action",
    "managed",
    "nginx_error_log",
    "limit_req",
    "jail_ignoreip",
    "jail_ignore_read",
    "log_ok",
    "log_missing",
)


def _int(value) -> Optional[int]:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _flag(single: dict, key: str) -> Optional[bool]:
    """« 1 » → True, autre valeur → False, clé absente ou vide → None."""
    value = single.get(key)
    if value is None or value == "":
        return None
    return value == "1"


def parse_probe(text: str) -> Fail2banFacts:
    """Fail2banFacts lus dans la sortie de PROBE_SCRIPT. Ne lève jamais.

    Une ligne qui n'a pas la forme « clé=valeur » est ignorée, sauf entre
    jail_begin et jail_end, où elle appartient à l'état brut de la prison,
    et entre jfile_begin et jfile_end, où elle appartient au fichier lu.
    Un bloc sans fin court jusqu'à la fin du texte.
    """
    single: Dict[str, str] = {}
    multi: Dict[str, List[str]] = {key: [] for key in _MULTI}
    blocks: Dict[str, List[str]] = {}
    order: List[str] = []
    files: Dict[str, List[str]] = {}
    current: Optional[str] = None
    current_file: Optional[str] = None
    for raw in (text or "").splitlines():
        line = raw.rstrip("\r")
        if current is not None:
            if line.strip() == "jail_end=" + current:
                current = None
            else:
                blocks[current].append(line)
            continue
        if current_file is not None:
            if line.strip() == "jfile_end=" + current_file:
                current_file = None
            else:
                files[current_file].append(line)
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if key == "jfile_begin":
            if _is_odoo_jail_file(value) and value not in files:
                current_file = value
                files[value] = []
            continue
        if key == "jail_begin":
            if _JAIL_RE.match(value) and value not in blocks:
                current = value
                blocks[value] = []
                order.append(value)
            continue
        if key in multi:
            if value:
                multi[key].append(value)
        else:
            single[key] = value

    f2b = Fail2banFacts()
    f2b.privileged = _flag(single, "priv")
    f2b.installed = single.get("installed") == "1"
    version = single.get("version") or ""
    f2b.version = version if _VERSION_RE.match(version) else None
    if single.get("running"):
        f2b.running = single["running"] == "active"
    if single.get("enabled"):
        f2b.enabled = single["enabled"] == "enabled"
    f2b.journal = single.get("journal") == "1"
    f2b.systemd_module = _flag(single, "systemd_module")
    f2b.ipset = _flag(single, "ipset")
    f2b.logtarget = (
        single.get("logtarget_live") or single.get("logtarget_conf") or None
    )
    f2b.dbpurgeage = _int(single.get("dbpurgeage"))
    f2b.auth_log = single.get("auth_log") or None
    if single.get("actions_dir") == "1":
        f2b.actions = sorted(set(multi["action"]))
    f2b.managed_files = sorted(set(multi["managed"]))
    f2b.nginx_error_logs = sorted(set(multi["nginx_error_log"]))
    f2b.limit_req_vhosts = sorted(set(multi["limit_req"]))
    ignored: Dict[str, List[str]] = {}
    for item in multi["jail_ignoreip"]:
        name, _sep, entry = item.partition(":")
        if entry:
            ignored.setdefault(name, []).append(entry)
    read = set(multi["jail_ignore_read"])
    for name in order:
        status = parse_jail_status(name, "\n".join(blocks[name]))
        if name in read:
            status.ignoreip = ignored.get(name, [])
        f2b.jails.append(status)
    for path, lines in files.items():
        # La ligne vide ajoutée après `cat` n'appartient pas au fichier.
        if lines and lines[-1] == "":
            lines = lines[:-1]
        f2b.jail_files[path] = "\n".join(lines) + "\n" if lines else ""
    for path in multi["log_ok"]:
        f2b.log_exists[path] = True
    for path in multi["log_missing"]:
        f2b.log_exists.setdefault(path, False)
    return f2b


def _is_odoo_jail_file(path: str) -> bool:
    """Un chemin de JAIL_DIR dont le nom est celui d'une prison Odoo."""
    directory, name = posixpath.split(path or "")
    return (
        directory == JAIL_DIR
        and name.startswith(ODOO_JAIL_PREFIX)
        and name.endswith(".conf")
        and "/" not in name
    )


def gather(runner, privileged: bool = False) -> Fail2banFacts:
    """Lance PROBE_SCRIPT par `runner` (local ou SSH) et lit sa sortie.

    `privileged` lance le script lui-même sous sudo : à réserver au menu et
    à la ligne de commande, qui peuvent demander un mot de passe. Le runner
    n'est vu que par sa méthode `capture`.
    """
    _rc, out = runner.capture(
        ["sh", "-s"], stdin=PROBE_SCRIPT, sudo=privileged, timeout=30
    )
    return parse_probe(out)


def parse_status(text: str) -> List[str]:
    """Les prisons de `fail2ban-client status` (« Jail list:\tsshd, … »)."""
    for line in (text or "").splitlines():
        match = re.search(r"Jail list:\s*(.*)$", line)
        if match:
            names = re.split(r"[,\s]+", match.group(1).strip())
            return [n for n in names if n and _JAIL_RE.match(n)]
    return []


_STATUS_FIELDS = {
    "currently failed": "currently_failed",
    "total failed": "total_failed",
    "currently banned": "currently_banned",
    "total banned": "total_banned",
}


def parse_jail_status(name: str, text: str) -> JailStatus:
    """JailStatus lu dans `fail2ban-client status <prison>`. Ne lève jamais.

    Les lignes portent un préfixe d'arbre (« |  |- », « `- ») puis
    « Libellé:\tvaleur » ; un libellé inconnu est ignoré.
    """
    status = JailStatus(name=name)
    for line in (text or "").splitlines():
        match = re.match(r"^[\s|`-]*([A-Za-z][A-Za-z ]*?):\s*(.*)$", line)
        if not match:
            continue
        label, value = match.group(1).strip().lower(), match.group(2)
        if label in _STATUS_FIELDS:
            setattr(status, _STATUS_FIELDS[label], _int(value))
        elif label == "banned ip list":
            status.banned = value.split()
    return status


def check_version(f2b: Fail2banFacts) -> None:
    """Refuse un fail2ban installé plus ancien que MIN_FAIL2BAN."""
    version = f2b.version_tuple()
    if f2b.installed and version is not None and version < MIN_FAIL2BAN:
        raise ValidationError(
            "fail2ban {version} is too old: 0.10 or newer is needed",
            version=f2b.version,
        )


def ignores(
    f2b: Fail2banFacts, jail: str, ip: Optional[str]
) -> Optional[bool]:
    """`ip` est-elle dans la liste ignoreip de la prison ?

    None quand la prison ou sa liste est inconnue (fail2ban arrêté, sonde
    sans privilège) ou que `ip` n'est pas une adresse. Une entrée qui n'est
    pas un réseau (nom d'hôte) ne compte pas.
    """
    address = firewall.normalize_ip(ip)
    status = f2b.jail(jail)
    if address is None or status is None or status.ignoreip is None:
        return None
    addr = ipaddress.ip_address(address)
    for entry in status.ignoreip:
        try:
            network = ipaddress.ip_network(entry.strip(), strict=False)
        except ValueError:
            continue
        if network.version == addr.version and addr in network:
            return True
    return False


# --------------------------------------------------------------------------- #
# Cibles Odoo et sources de journal
# --------------------------------------------------------------------------- #
def odoo_jail_name(path: str, taken: Iterable[str] = ()) -> str:
    """Le nom court d'un workspace, partagé par sa prison et son fichier.

    slug du dernier composant du chemin, coupé pour que ODOO_JAIL_PREFIX +
    nom tienne en ODOO_JAIL_MAX caractères (10 pour le nom). Sur une
    collision avec `taken` (noms courts ou noms de prison), le nom se
    raccourcit pour porter « -2 », « -3 »…
    """
    room = ODOO_JAIL_MAX - len(ODOO_JAIL_PREFIX)
    base = slug(posixpath.basename((path or "").rstrip("/")))
    taken = set(taken or ())

    def free(name: str) -> bool:
        return name not in taken and ODOO_JAIL_PREFIX + name not in taken

    name = base[:room].rstrip("_") or "workspace"[:room]
    index = 2
    while not free(name):
        suffix = "-%d" % index
        name = base[: room - len(suffix)].rstrip("_") + suffix
        index += 1
    return name


def default_logfile(path: str) -> str:
    """Le journal d'un workspace git au premier plan :
    LOG_ROOT/<slug>-<empreinte>/odoo.log.

    L'empreinte (6 caractères hexadécimaux du sha1 du chemin complet)
    sépare deux workspaces de même nom de dossier : sans elle, leurs Odoo
    écriraient dans un même fichier et chaque prison compterait les échecs
    de l'autre. Elle se calcule sans connaître les autres workspaces : la
    normalisation de DeployConfig et la source de la prison tombent sur le
    même fichier.
    """
    clean = (path or "").rstrip("/")
    name = slug(posixpath.basename(clean))
    digest = hashlib.sha1(clean.encode("utf-8")).hexdigest()[:6]
    return f"{LOG_ROOT}/{name}-{digest}/odoo.log"


def _ports_of(ports) -> List[int]:
    """Les ports non nuls d'un Ports, d'un dict ou d'une liste."""
    if ports is None:
        return []
    if hasattr(ports, "as_dict"):
        ports = ports.as_dict()
    if isinstance(ports, dict):
        ports = ports.values()
    return [int(p) for p in ports if p]


@dataclass
class OdooTarget:
    """Un workspace vu par fail2ban : où Odoo écrit, qui il croit.

    `public_bind` dit qu'Odoo écoute ailleurs qu'en boucle locale.
    `ports_closed` est posé par le plan quand les ports Odoo sont
    injoignables sans nginx (règles actives ou pare-feu du même plan).
    """

    path: str
    name: str
    mode: str
    run_mode: Optional[str] = None
    unit: Optional[str] = None
    unit_scope: str = "system"
    compose_project: Optional[str] = None
    config_method: Optional[str] = None
    log_driver: Optional[str] = None
    logfile: Optional[str] = None
    log_level: Optional[str] = None
    log_handler: List[str] = field(default_factory=list)
    syslog: Optional[bool] = None
    behind_nginx: bool = False
    proxy_mode: Optional[bool] = None
    ports: List[int] = field(default_factory=list)
    public_bind: bool = True
    ports_closed: bool = False
    runtime: Optional[str] = None
    rootless: Optional[bool] = None

    @classmethod
    def from_record(
        cls, record, facts, taken: Iterable[str] = ()
    ) -> "OdooTarget":
        """La cible d'un WorkspaceRecord de la découverte.

        Chaque champ ajouté au record par l'incrément de sécurité se lit par
        getattr : un record plus ancien les laisse à None. `taken` évite
        qu'un autre workspace porte déjà le même nom de prison.
        """
        mode = getattr(record, "mode", None) or "unknown"
        service = getattr(record, "service", None) or {}
        if not isinstance(service, dict):
            service = {}
        settings = getattr(record, "compose_settings", None) or {}
        docker = mode == "docker"
        return cls(
            path=record.path,
            name=odoo_jail_name(record.path, taken),
            mode=mode,
            run_mode=(
                "compose" if docker else getattr(record, "run_mode", None)
            ),
            unit=service.get("unit") or None,
            unit_scope=service.get("scope") or "system",
            compose_project=getattr(record, "compose_project", None),
            config_method=getattr(record, "config_method", None),
            log_driver=settings.get("log_driver") or None,
            logfile=getattr(record, "logfile", None) or None,
            log_level=getattr(record, "log_level", None),
            log_handler=list(getattr(record, "log_handler", None) or []),
            syslog=getattr(record, "syslog", None),
            behind_nginx=bool(getattr(record, "nginx", None)),
            proxy_mode=getattr(record, "proxy_mode", None),
            ports=_ports_of(getattr(record, "ports", None)),
            public_bind=not firewall.is_loopback(
                getattr(record, "bind", None)
            ),
            runtime=(
                getattr(facts, "container_runtime", None) if docker else None
            ),
            rootless=getattr(facts, "rootless", None) if docker else None,
        )

    @classmethod
    def from_config(
        cls, cfg, facts, taken: Iterable[str] = ()
    ) -> "OdooTarget":
        """La cible d'une DeployConfig normalisée, celle qu'on déploie.

        Les champs de même nom ; un champ absent vaut None. L'unité est
        `service_name`, en portée système.
        """
        mode = getattr(cfg, "mode", None) or "unknown"
        docker = mode == "docker"
        unit = getattr(cfg, "service_name", None)
        return cls(
            path=cfg.workspace,
            name=odoo_jail_name(cfg.workspace, taken),
            mode=mode,
            run_mode="compose" if docker else getattr(cfg, "run_mode", None),
            unit=unit or None,
            unit_scope="system",
            compose_project=getattr(cfg, "compose_project", None),
            config_method=getattr(cfg, "config_method", None),
            log_driver=getattr(cfg, "log_driver", None),
            logfile=getattr(cfg, "logfile", None) or None,
            log_level=getattr(cfg, "log_level", None),
            log_handler=list(getattr(cfg, "log_handler", None) or []),
            syslog=getattr(cfg, "syslog", None),
            behind_nginx=bool(getattr(cfg, "nginx", None)),
            proxy_mode=getattr(cfg, "proxy_mode", None),
            ports=_ports_of(getattr(cfg, "ports", None)),
            public_bind=not firewall.is_loopback(getattr(cfg, "bind", None)),
            runtime=(
                getattr(facts, "container_runtime", None) if docker else None
            ),
            rootless=getattr(facts, "rootless", None) if docker else None,
        )

    def jail(self) -> str:
        return ODOO_JAIL_PREFIX + self.name


# Le init_logger d'Odoo : niveaux reconnus par getattr(logging, NOM), en
# majuscules (« info » tombe sur le défaut INFO), RUNBOT = 25.
_LEVELS = {
    "CRITICAL": 50,
    "FATAL": 50,
    "ERROR": 40,
    "WARNING": 30,
    "WARN": 30,
    "RUNBOT": 25,
    "INFO": 20,
    "DEBUG": 10,
    "NOTSET": 0,
}
_DEFAULT_LOG_CONFIGURATION = (
    "odoo.http.rpc.request:INFO",
    "odoo.http.rpc.response:INFO",
    ":INFO",
)
_PSEUDOCONFIG_MAPPER = {
    "debug_rpc_answer": (
        "odoo:DEBUG",
        "odoo.sql_db:INFO",
        "odoo.http.rpc:DEBUG",
    ),
    "debug_rpc": (
        "odoo:DEBUG",
        "odoo.sql_db:INFO",
        "odoo.http.rpc.request:DEBUG",
    ),
    "debug": ("odoo:DEBUG", "odoo.sql_db:INFO"),
    "debug_sql": ("odoo.sql_db:DEBUG",),
    "info": (),
    "runbot": ("odoo:RUNBOT", "werkzeug:WARNING"),
    "warn": ("odoo:WARNING", "werkzeug:WARNING"),
    "error": ("odoo:ERROR", "werkzeug:ERROR"),
    "critical": ("odoo:CRITICAL", "werkzeug:CRITICAL"),
}


def login_logged(log_level: Optional[str], log_handler: List[str]) -> bool:
    """Odoo écrit-il les échecs de connexion (INFO de ODOO_LOGGER) ?

    Rejoue l'init_logger d'Odoo : les entrées par défaut, puis celles que
    `log_level` ajoute, puis `log_handler`, la dernière entrée d'un logger
    l'emportant. Le niveau effectif est celui de l'ancêtre listé le plus
    proche (« » ou « root » = la racine) ; NOTSET renvoie au parent.
    """
    entries = list(_DEFAULT_LOG_CONFIGURATION)
    entries += _PSEUDOCONFIG_MAPPER.get((log_level or "").strip(), ())
    for item in log_handler or []:
        entries += str(item).split(",")
    levels: Dict[str, int] = {}
    for entry in entries:
        entry = entry.strip()
        if ":" not in entry:
            continue
        name, level = entry.rsplit(":", 1)
        name = name.strip()
        if name == "root":
            name = ""
        levels[name] = _LEVELS.get(level.strip(), 20)
    parts = ODOO_LOGGER.split(".")
    for size in range(len(parts), -1, -1):
        level = levels.get(".".join(parts[:size]))
        if level:
            return level <= 20
    return True


@dataclass
class LogSource:
    """Où la prison Odoo d'un workspace lit ses échecs de connexion.

    `kind` : journal, file ou none. `fixes` : ce que le plan doit corriger
    avant que la prison fonctionne (log_driver, logfile, log_handler,
    proxy_mode). `utc` : fichier écrit par Odoo, dont l'heure est UTC
    (odoo-bin force TZ=UTC). `user_journal` : les lignes vont au journal
    de l'utilisateur, que fail2ban n'ouvre pas par défaut.
    """

    kind: str
    journalmatch: Optional[str] = None
    logpath: Optional[str] = None
    utc: bool = False
    fixes: List[str] = field(default_factory=list)
    warnings: List[Message] = field(default_factory=list)
    user_journal: bool = False


def _unit_name(unit: str) -> str:
    """« erplibre_demo » → « erplibre_demo.service » ; un suffixe reste."""
    tail = unit.rsplit(".", 1)
    if len(tail) == 2 and tail[1] in ("service", "scope"):
        return unit
    return unit + ".service"


def _clean_path(path: Optional[str]) -> bool:
    """Un chemin absolu que fail2ban lit comme UN seul fichier."""
    return bool(path) and path.startswith("/") and not re.search(r"\s", path)


def log_source(
    target: OdooTarget,
    f2b: Fail2banFacts,
    fix: bool = True,
    behind_cdn: bool = False,
    *,
    fix_proxy: Optional[bool] = None,
    install: bool = False,
) -> LogSource:
    """La source de journal de la prison Odoo, ou none et la raison.

    D'abord la confiance dans l'adresse journalisée (CDN, Docker publié en
    direct, proxy_mode sans nginx, port Odoo joignable sans nginx), puis la
    source : syslog, logfile, journal de l'unité, journald du conteneur.
    `fix` autorise les corrections de la source (pilote journald, logfile,
    log_handler) ; `fix_proxy` celle de proxy_mode (None : comme `fix`).
    `install` : le plan installe python3-systemd pour une prison qui lit
    le journal, son absence n'écarte alors pas le journal (même règle que
    render_host_jails). Une prison sautée ne garde aucune correction : le
    plan ne redémarre pas Odoo pour une prison qui n'existera pas.
    """
    path = target.path
    fix_proxy = fix if fix_proxy is None else fix_proxy
    fixes: List[str] = []
    notes: List[Message] = []
    announces: List[Message] = []

    def skip(key: str, **params) -> LogSource:
        params.setdefault("path", path)
        return LogSource("none", warnings=notes + [Message(key, params)])

    def no_source(reason: str) -> LogSource:
        return skip(
            "{path}: no log source for the Odoo jail ({reason})",
            reason=reason,
        )

    docker = target.mode == "docker"
    if target.behind_nginx and behind_cdn:
        return skip(
            "{path}: the sites go through a CDN proxy: Odoo sees its"
            " addresses, the Odoo jail is skipped"
        )
    if docker and not target.behind_nginx:
        if target.rootless is True:
            return skip(
                "{path}: rootless containers may hide the client address:"
                " the Odoo jail is skipped"
            )
        return skip(
            "{path}: Docker publishes Odoo directly: a ban does not block"
            " it, the Odoo jail is skipped"
        )
    if not docker and not target.behind_nginx and target.proxy_mode is True:
        return skip(
            "{path}: proxy_mode is on without nginx: anyone can forge the"
            " logged address, the Odoo jail is skipped"
        )
    if target.behind_nginx and target.public_bind and not target.ports_closed:
        return skip(
            "{path}: the Odoo port is reachable without nginx and"
            " proxy_mode trusts X-Forwarded-For: the Odoo jail is skipped"
            " (close the Odoo ports with the firewall)"
        )
    if target.behind_nginx and target.proxy_mode is not True:
        if not fix_proxy:
            return skip(
                "{path}: proxy_mode is off behind nginx: Odoo logs the"
                " address of nginx, the Odoo jail is skipped"
            )
        fixes.append("proxy_mode")
        announces.append(
            Message(
                "{path}: proxy_mode is off behind nginx: the plan turns it"
                " on and restarts Odoo",
                {"path": path},
            )
        )

    source = LogSource("none")
    git_systemd = (
        not docker and target.run_mode == "systemd" and bool(target.unit)
    )
    if target.syslog is True:
        if not git_systemd:
            return skip(
                "{path}: Odoo logs to syslog: the Odoo jail is skipped"
            )
        source = LogSource("journal")
    elif target.logfile:
        if docker:
            return skip(
                "{path}: Odoo writes its log inside the container"
                " ({logfile}): the Odoo jail is skipped",
                logfile=target.logfile,
            )
        if not _clean_path(target.logfile):
            return no_source("logfile")
        source = LogSource("file", logpath=target.logfile, utc=True)
    elif git_systemd:
        source = LogSource("journal")
    elif not docker and target.run_mode == "systemd":
        return no_source("systemd")
    elif not docker:
        if not fix:
            return no_source("logfile")
        logfile = default_logfile(path)
        fixes.append("logfile")
        announces.append(
            Message(
                "Foreground mode: Odoo now writes its log to {path}, not to"
                " the terminal",
                {"path": logfile},
            )
        )
        source = LogSource("file", logpath=logfile, utc=True)
    else:
        project = target.compose_project or compose_project_name(
            posixpath.basename(path.rstrip("/"))
        )
        if not _PROJECT_RE.match(project):
            return no_source("COMPOSE_PROJECT_NAME")
        if target.log_driver != "journald":
            if not fix:
                return no_source("log_driver")
            fixes.append("log_driver")
        source = LogSource(
            "journal",
            journalmatch=f"CONTAINER_TAG=erplibre-{project}",
            user_journal=target.rootless is True,
        )
        if target.rootless is True:
            notes.append(
                Message(
                    "{path}: rootless containers log to the user's journal;"
                    " check the jail with the status",
                    {"path": path},
                )
            )

    if source.kind == "journal" and source.journalmatch is None:
        if not _UNIT_RE.match(target.unit or ""):
            return no_source("systemd")
        field_name = (
            "_SYSTEMD_USER_UNIT"
            if target.unit_scope == "user"
            else "_SYSTEMD_UNIT"
        )
        source.journalmatch = f"{field_name}={_unit_name(target.unit)}"
        source.user_journal = target.unit_scope == "user"

    if not login_logged(target.log_level, target.log_handler):
        if not fix:
            return skip(
                "{path}: the log level hides failed logins: the Odoo jail is"
                " skipped"
            )
        fixes.append("log_handler")

    if source.kind == "journal":
        if not f2b.journal:
            return no_source("journalctl")
        if f2b.systemd_module is False and not install:
            return no_source("python3-systemd")

    source.fixes = fixes
    source.warnings = notes + announces
    return source


# --------------------------------------------------------------------------- #
# Rendu
# --------------------------------------------------------------------------- #
def _action_bases(pair: Tuple[str, str]) -> List[str]:
    """Les fichiers d'action qu'une paire exige (nom avant « [ »)."""
    bases = []
    for action in pair:
        base = action.split("[", 1)[0]
        if base not in bases:
            bases.append(base)
    return bases


def choose_banaction(
    cfg: Fail2banConfig,
    f2b: Fail2banFacts,
    fw: "firewall.FirewallFacts",
    planned: Optional[str],
) -> Tuple[Tuple[str, str], List[str], List[Message]]:
    """(paire d'actions, paquets à installer en plus, avertissements).

    La paire est (action par port, action tous ports, pour recidive). Une
    action imposée par `cfg.banaction` sert aux deux. Sinon l'outil est
    celui que le même plan configure (`planned`), puis le premier pare-feu
    actif, puis nftables ou iptables présents, puis nftables à installer.
    ufw cède la place à iptables quand fail2ban précède
    UFW_PREPEND_FAIL2BAN ou que sa version est inconnue. Un outil dont
    l'action manque d'un ACTION_DIR connu cède la place à nftables, puis à
    iptables.
    """
    warnings: List[Message] = []
    known = f2b.actions
    if cfg.banaction:
        base = cfg.banaction.split("[", 1)[0]
        if known is not None and base not in known:
            warnings.append(
                Message(
                    "fail2ban action {action} is not installed",
                    {"action": base},
                )
            )
        return (cfg.banaction, cfg.banaction), [], warnings

    tool = planned
    if not tool:
        for backend in ("firewalld", "ufw", "nftables"):
            if firewall.is_active(fw, backend) is True:
                tool = backend
                break
    if not tool:
        if getattr(fw, "nft", False):
            tool = "nftables"
        elif getattr(fw, "iptables", False):
            tool = "iptables"
        else:
            tool = "nftables"
    if tool == "ufw":
        version = f2b.version_tuple()
        if version is None or version < UFW_PREPEND_FAIL2BAN:
            tool = "iptables"

    def pair_of(name: str) -> Tuple[str, str]:
        return BANACTIONS[name]

    candidates = []
    for name in (tool, "nftables", "iptables"):
        if name in BANACTIONS and name not in candidates:
            candidates.append(name)
    chosen = candidates[0]
    if known is not None:
        for name in candidates:
            if all(b in known for b in _action_bases(pair_of(name))):
                chosen = name
                break
        else:
            for base in _action_bases(pair_of(chosen)):
                if base not in known:
                    warnings.append(
                        Message(
                            "fail2ban action {action} is not installed",
                            {"action": base},
                        )
                    )
    extra: List[str] = []
    if chosen != planned:
        if chosen == "nftables" and not getattr(fw, "nft", False):
            extra = ["nftables"]
        elif chosen == "iptables" and not getattr(fw, "iptables", False):
            extra = ["iptables"]
    if chosen == "firewalld" and f2b.ipset is False:
        extra = ["ipset"]
    return pair_of(chosen), extra, warnings


def ignore_ips(cfg: Fail2banConfig, controller_ip: Optional[str]) -> List[str]:
    """La valeur ignoreip de chaque prison gérée, sans doublon.

    `%(known/ignoreip)s` en tête garde la liste blanche de
    [DEFAULT]/jail.local, qu'un ignoreip de section remplacerait sinon.
    Puis la boucle locale, l'adresse du client SSH qui pilote (en /32 ou
    /128, pour ne pas s'auto-bannir) et les réseaux de `cfg.ignore_ips`.
    """
    items = ["%(known/ignoreip)s", "127.0.0.1/8", "::1"]
    controller = firewall.normalize_ip(controller_ip)
    if controller and not firewall.is_loopback(controller):
        items.append(str(ipaddress.ip_network(controller)))
    items += list(cfg.ignore_ips or [])
    result: List[str] = []
    for item in items:
        if item not in result:
            result.append(item)
    return result


def _value(value) -> str:
    """Une valeur de fichier de fail2ban, sur une seule ligne."""
    text = str(value)
    if any(c in text for c in "\r\n\x00"):
        raise ValidationError("A value cannot contain a line break")
    return text


def _path_value(path: str) -> str:
    """Un chemin, « % » doublé : fail2ban interpole « %(…)s »."""
    return _value(path).replace("%", "%%")


def _section(name: str, items: List[Tuple[str, object]]) -> str:
    lines = [f"[{name}]"]
    lines += [f"{key} = {_value(value)}".rstrip() for key, value in items]
    return "\n".join(lines)


def _document(sections: List[str], comment: Optional[str] = None) -> str:
    head = [MANAGED_HEADER]
    if comment:
        head.append(comment)
    return "\n".join(head) + "\n\n" + "\n\n".join(sections) + "\n"


def _jail_tail(
    action: str, maxretry: int, findtime: int, bantime: int, ignoreip
) -> List[Tuple[str, object]]:
    return [
        ("banaction", action),
        ("maxretry", maxretry),
        ("findtime", findtime),
        ("bantime", bantime),
        ("ignoreip", " ".join(ignoreip)),
    ]


def render_filter() -> str:
    """filter.d/erplibre-odoo.conf : ODOO_FAILREGEX, date en tête de ligne."""
    sections = [
        _section("INCLUDES", [("before", "common.conf")]),
        _section(
            "Definition",
            [
                ("failregex", ODOO_FAILREGEX),
                ("ignoreregex", ""),
                ("datepattern", "{^LN-BEG}"),
            ],
        ),
    ]
    return _document(sections)


def render_server_local(
    cfg: Fail2banConfig, f2b: Fail2banFacts
) -> Optional[str]:
    """fail2ban.d/erplibre.local, ou None quand il n'est pas nécessaire.

    fail2ban restaure les bannissements de sa base au redémarrage, et la
    purge par défaut (un jour) oublie un bannissement de recidive plus
    long. Le fichier porte max(recidive_bantime, valeur lue), si bien
    qu'une valeur plus grande de l'administrateur est gardée. Le fichier
    déjà là reste tant que recidive bannit plus d'un jour : sans quoi la
    valeur lue, qui est la sienne, le ferait retirer à l'application
    suivante.
    """
    if not cfg.recidive:
        return None
    probed = f2b.dbpurgeage
    ours = SERVER_LOCAL_PATH in (f2b.managed_files or [])
    needed = cfg.recidive_bantime > (probed or 86400) or (
        ours and cfg.recidive_bantime > 86400
    )
    if not needed:
        return None
    value = max(cfg.recidive_bantime, probed or 0)
    return _document([_section("Definition", [("dbpurgeage", value)])])


def _logtarget_kind(f2b: Fail2banFacts) -> str:
    """journal, file ou unknown, selon la cible de journal de fail2ban."""
    target = (f2b.logtarget or "").strip()
    if not target:
        return "unknown"
    if target.split("[", 1)[0].strip().upper() in JOURNAL_LOGTARGETS:
        return "journal"
    if target.startswith("/"):
        return "file"
    return "unknown"


def _recidive_source(
    f2b: Fail2banFacts,
) -> Tuple[Optional[List[Tuple[str, object]]], Optional[str], List[Message]]:
    """(réglages de source de recidive ou None, fichier lu, avertissements).

    recidive lit les bannissements que fail2ban journalise : dans le
    journal quand sa cible y écrit, dans le fichier cible sinon, dans
    FAIL2BAN_LOG quand la cible est encore inconnue.
    """
    kind = _logtarget_kind(f2b)
    if kind == "journal":
        if f2b.journal:
            return (
                [
                    ("backend", "systemd"),
                    ("journalmatch", RECIDIVE_JOURNALMATCH),
                ],
                None,
                [],
            )
        return (
            None,
            None,
            [
                Message(
                    "fail2ban logs to {target} without a journal: the"
                    " recidive jail is skipped",
                    {"target": f2b.logtarget},
                )
            ],
        )
    if kind == "file" and _clean_path(f2b.logtarget):
        path = f2b.logtarget
        return (
            [("backend", "auto"), ("logpath", _path_value(path))],
            path,
            [],
        )
    return (
        [("backend", "auto"), ("logpath", FAIL2BAN_LOG)],
        FAIL2BAN_LOG,
        [
            Message(
                "fail2ban's log target is unknown before its installation:"
                " recidive reads {path}; run Configure again after the"
                " install to check it",
                {"path": FAIL2BAN_LOG},
            )
        ],
    )


def recidive_logpath(cfg: Fail2banConfig, f2b: Fail2banFacts) -> Optional[str]:
    """Le fichier que recidive lit quand il lit un fichier, sinon None.

    Le plan le crée s'il manque : `fail2ban-client -t` refuse une prison
    dont le fichier de journal n'existe pas.
    """
    if not cfg.recidive:
        return None
    return _recidive_source(f2b)[1]


def render_host_jails(
    cfg: Fail2banConfig,
    f2b: Fail2banFacts,
    banaction: Tuple[str, str],
    ssh_ports: List[int],
    ignoreip: List[str],
    nginx_planned: bool = False,
) -> Tuple[Optional[str], List[str], List[Message]]:
    """jail.d/erplibre.conf : (texte ou None, prisons, avertissements).

    sshd lit le journal quand journalctl existe et que le module systemd
    de python est là ou sera installé (`cfg.install`), sinon auth.log ou
    secure. Les prisons nginx lisent NGINX_ERROR_LOG, et seulement quand
    un tel fichier existe, ou que le même plan installe nginx et écrit un
    vhost (`nginx_planned`, le plan s'assure alors qu'un fichier existe
    avant le test) : un motif qui ne désigne rien fait échouer
    `fail2ban-client -t`. nginx-limit-req s'ajoute quand un vhost porte
    limit_req. recidive bannit sur tous les ports.
    """
    warnings: List[Message] = []
    sections: List[str] = []
    names: List[str] = []
    journal_ok = f2b.journal and (
        f2b.systemd_module is not False or cfg.install
    )

    def tail(action=None):
        return _jail_tail(
            action or banaction[0],
            cfg.maxretry,
            cfg.findtime,
            cfg.bantime,
            ignoreip,
        )

    if cfg.sshd:
        port = ",".join(str(p) for p in ssh_ports or []) or "ssh"
        if journal_ok:
            source = [
                ("backend", "systemd"),
                ("journalmatch", SSHD_JOURNALMATCH),
            ]
        elif f2b.auth_log:
            source = [
                ("backend", "auto"),
                ("logpath", _path_value(f2b.auth_log)),
            ]
        else:
            source = None
            warnings.append(
                Message("No SSH log source: the sshd jail is skipped")
            )
        if source:
            items = [("enabled", "true"), ("port", port)] + source
            sections.append(_section("sshd", items + tail()))
            names.append("sshd")
    elif f2b.auth_log is None and f2b.journal:
        warnings.append(
            Message(
                "The stock sshd jail reads a log file that does not exist"
                " here: fail2ban may not start; keep the ERPLibre sshd jail"
            )
        )

    if cfg.nginx:
        if cfg.behind_cdn:
            warnings.append(
                Message(
                    "The sites go through a CDN proxy: nginx sees its"
                    " addresses, the nginx jails are skipped"
                )
            )
        elif not f2b.nginx_error_logs and not nginx_planned:
            warnings.append(
                Message("No nginx error log yet: the nginx jails are skipped")
            )
        else:
            jails = ["nginx-botsearch", "nginx-http-auth"]
            if f2b.limit_req_vhosts:
                jails.append("nginx-limit-req")
            for name in jails:
                items = [
                    ("enabled", "true"),
                    ("port", "http,https"),
                    ("backend", "auto"),
                    ("logpath", NGINX_ERROR_LOG),
                ]
                sections.append(_section(name, items + tail()))
                names.append(name)

    if cfg.recidive:
        source, _path, notes = _recidive_source(f2b)
        warnings += notes
        if source:
            items = [("enabled", "true")] + source
            items += _jail_tail(
                banaction[1],
                cfg.recidive_maxretry,
                cfg.recidive_findtime,
                cfg.recidive_bantime,
                ignoreip,
            )
            sections.append(_section("recidive", items))
            names.append("recidive")

    if not sections:
        return None, [], warnings
    return _document(sections), names, warnings


def render_odoo_jail(
    target: OdooTarget,
    source: LogSource,
    cfg: Fail2banConfig,
    banaction: Tuple[str, str],
    ignoreip: List[str],
) -> str:
    """jail.d/erplibre-odoo-<nom>.conf, pour une source journal ou file.

    `usedns = no` : Odoo journalise une adresse, jamais un nom, et aucune
    recherche DNS ne doit partir d'une ligne de journal. Derrière nginx, le
    bannissement porte sur 80/443 ; sans nginx, sur les ports d'Odoo.
    """
    if target.behind_nginx or not target.ports:
        port = "http,https"
    else:
        port = ",".join(str(p) for p in target.ports)
    items: List[Tuple[str, object]] = [
        ("enabled", "true"),
        ("filter", ODOO_FILTER),
        ("usedns", "no"),
        ("port", port),
    ]
    if source.kind == "journal":
        backend = (
            "systemd[journalflags=0]" if source.user_journal else ("systemd")
        )
        items += [
            ("backend", backend),
            ("journalmatch", source.journalmatch),
        ]
    else:
        items += [
            ("backend", "auto"),
            ("logpath", _path_value(source.logpath)),
        ]
        if source.utc:
            items.append(("logtimezone", "UTC"))
    items += _jail_tail(
        banaction[0], cfg.maxretry, cfg.findtime, cfg.bantime, ignoreip
    )
    head = WORKSPACE_HEADER + _value(target.path)
    return head + "\n" + _document([_section(target.jail(), items)])


@dataclass
class ManagedFile:
    path: str
    content: str
    jails: List[str] = field(default_factory=list)


def odoo_source(
    cfg: Fail2banConfig, target: OdooTarget, f2b: Fail2banFacts
) -> LogSource:
    """log_source avec les autorisations de correction et d'installation
    de `cfg`."""
    return log_source(
        target,
        f2b,
        fix=cfg.fix_log_source,
        behind_cdn=cfg.behind_cdn,
        fix_proxy=cfg.fix_proxy_mode,
        install=cfg.install,
    )


def parse_jail_file(
    text: Optional[str],
) -> Tuple[Optional[str], List[str], str]:
    """(chemin enregistré, logpaths, backend) d'une prison Odoo gérée.

    Le chemin vient de la ligne WORKSPACE_HEADER (None sans elle : prison
    d'avant l'en-tête) ; chaque `logpath` perd le « %% » de _path_value ;
    `backend` est la valeur brute (« auto », « systemd[…] »), « » sans
    elle. Ne lève jamais.
    """
    recorded: Optional[str] = None
    logpaths: List[str] = []
    backend = ""
    for line in (text or "").splitlines():
        found = _WORKSPACE_HEADER_RE.match(line)
        if found and recorded is None:
            recorded = found.group(1)
            continue
        found = re.match(r"^\s*(logpath|backend)\s*=\s*(.*?)\s*$", line)
        if not found:
            continue
        if found.group(1) == "backend":
            backend = found.group(2)
        elif found.group(2):
            logpaths.append(found.group(2).replace("%%", "%"))
    return recorded, logpaths, backend


def _jail_of(path: str) -> str:
    """Le nom de la prison d'un fichier jail.d/<prison>.conf."""
    name = posixpath.basename(path)
    return name[: -len(".conf")] if name.endswith(".conf") else name


def carried_jails(
    existing: Optional[Dict[str, str]],
    seen_paths: Optional[Set[str]],
    log_exists: Optional[Callable[[str], bool]] = None,
    forget: Iterable[str] = (),
) -> Tuple[Dict[str, str], List[Message]]:
    """({fichier de prison: chemin enregistré}, avertissements) des prisons
    Odoo à garder pour les workspaces que cette recherche ne voit pas.

    Gardée : une prison Odoo de `existing` dont l'en-tête nomme un chemin
    ni vu (`seen_paths`) ni oublié (`forget`), et dont chaque `logpath`
    existe (`log_exists`) — un backend systemd lit le journal et n'en a
    pas. Un journal disparu empêcherait fail2ban de charger TOUTES ses
    prisons, sshd comprise : cette prison-là part, avec un avertissement.
    La décision suit le chemin ENREGISTRÉ, jamais odoo_jail_name, qui
    dépend des autres noms et coupe le nom à 10 caractères.
    `seen_paths` None : rien n'est gardé (ancien comportement).
    """
    if seen_paths is None:
        return {}, []
    exists = log_exists or (lambda _path: True)
    seen = {posixpath.normpath(p) for p in seen_paths if p}
    forgotten = {posixpath.normpath(p) for p in forget or () if p}
    kept: Dict[str, str] = {}
    warnings: List[Message] = []
    for path, content in sorted((existing or {}).items()):
        if not _is_odoo_jail_file(path):
            continue
        recorded, logpaths, backend = parse_jail_file(content)
        if not recorded:
            continue
        recorded = posixpath.normpath(recorded)
        if recorded in seen or recorded in forgotten:
            continue
        jail = _jail_of(path)
        if not backend.startswith("systemd"):
            dead = [log for log in logpaths if not exists(log)]
            if dead:
                warnings.append(
                    Message(
                        "fail2ban jail {jail} is removed: its log file {log}"
                        " no longer exists",
                        {"jail": jail, "log": dead[0], "path": recorded},
                    )
                )
                continue
        kept[path] = recorded
        warnings.append(
            Message(
                "fail2ban jail {jail} is kept for {path}, which this search"
                " does not see",
                {"jail": jail, "path": recorded},
            )
        )
    return kept, warnings


def build_files(
    cfg: Fail2banConfig,
    f2b: Fail2banFacts,
    banaction: Tuple[str, str],
    targets: List[OdooTarget],
    ssh_ports: List[int],
    controller_ip: Optional[str],
    nginx_planned: bool = False,
    existing: Optional[Dict[str, str]] = None,
    seen_paths: Optional[Set[str]] = None,
    log_exists: Optional[Callable[[str], bool]] = None,
    forget: Iterable[str] = frozenset(),
) -> Tuple[List[ManagedFile], List[str], List[Message]]:
    """(fichiers à écrire, fichiers gérés périmés à retirer, avertissements).

    Ordre d'écriture : filtre Odoo, prisons de l'hôte, prisons Odoo,
    fichier local du serveur. Une prison Odoo n'existe que pour une source
    journal ou file, corrections prévues comprises (odoo_source). Le
    filtre n'est écrit qu'avec une prison Odoo, écrite ou gardée. Périmé :
    un fichier de `f2b.managed_files` que ce rendu n'écrit plus et que
    carried_jails ne garde pas (`existing`, `seen_paths`, `log_exists`,
    `forget` ; rien n'est gardé sans `cfg.odoo`). `nginx_planned` : voir
    render_host_jails.
    """
    warnings: List[Message] = []
    ignoreip = ignore_ips(cfg, controller_ip)
    odoo_files: List[ManagedFile] = []
    if cfg.odoo:
        for target in targets:
            source = odoo_source(cfg, target, f2b)
            warnings += source.warnings
            if source.kind not in ("journal", "file"):
                continue
            text = render_odoo_jail(target, source, cfg, banaction, ignoreip)
            path = f"{JAIL_DIR}/{target.jail()}.conf"
            odoo_files.append(ManagedFile(path, text, [target.jail()]))
    kept: Dict[str, str] = {}
    if cfg.odoo:
        kept, notes = carried_jails(existing, seen_paths, log_exists, forget)
        # Un fichier réécrit ce passage-ci appartient désormais à la cible
        # qui l'écrit : ni gardé, ni annoncé.
        rewritten = {f.path for f in odoo_files}
        kept = {p: r for p, r in kept.items() if p not in rewritten}
        for message in notes:
            jail = str(message.params.get("jail"))
            if posixpath.join(JAIL_DIR, jail + ".conf") not in rewritten:
                warnings.append(message)
    files: List[ManagedFile] = []
    if odoo_files or kept:
        files.append(ManagedFile(ODOO_FILTER_PATH, render_filter(), []))
    host, names, notes = render_host_jails(
        cfg, f2b, banaction, ssh_ports, ignoreip, nginx_planned
    )
    warnings += notes
    if host is not None:
        files.append(ManagedFile(HOST_JAIL_PATH, host, names))
    files += odoo_files
    local = render_server_local(cfg, f2b)
    if local is not None:
        files.append(ManagedFile(SERVER_LOCAL_PATH, local, []))
    written = {f.path for f in files}
    stale = [
        p
        for p in f2b.managed_files or []
        if p not in written and p not in kept
    ]
    return files, stale, warnings


# --------------------------------------------------------------------------- #
# Commandes et état
# --------------------------------------------------------------------------- #
def check_jail_name(name) -> str:
    text = str(name or "").strip()
    if not _JAIL_RE.match(text):
        raise ValidationError("Invalid jail name: {name}", name=name)
    return text


def test_argv() -> List[str]:
    """Vérifie toute la configuration de fail2ban sans la charger."""
    return ["fail2ban-client", "-t"]


def unban_argv(ip: str, jail: Optional[str] = None) -> List[str]:
    """Débannit `ip` de toutes les prisons, ou de la seule `jail`."""
    address = check_ip(ip)
    if jail is None:
        return ["fail2ban-client", "unban", address]
    return [
        "fail2ban-client",
        "set",
        check_jail_name(jail),
        "unbanip",
        address,
    ]


def status_lines(f2b: Fail2banFacts) -> List[Message]:
    """L'état du service, puis, par prison connue, ses bannissements."""
    if not f2b.installed:
        return [Message("fail2ban: not installed")]
    if f2b.running is True:
        lines = [Message("fail2ban: running")]
    elif f2b.running is False:
        lines = [Message("fail2ban: stopped")]
    else:
        lines = [Message("fail2ban: state unknown (needs sudo)")]
    for status in f2b.jails:
        banned = status.currently_banned
        total = status.total_banned
        lines.append(
            Message(
                "Jail {jail}: {banned} banned ({total} in total)",
                {
                    "jail": status.name,
                    "banned": "?" if banned is None else banned,
                    "total": "?" if total is None else total,
                },
            )
        )
        if status.banned:
            lines.append(
                Message(
                    "Banned in {jail}: {ips}",
                    {"jail": status.name, "ips": ", ".join(status.banned)},
                )
            )
    return lines
