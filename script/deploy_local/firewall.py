#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Pare-feu de l'hôte : faits, règles ERPLibre, rendu par outil, garde SSH.

Ce module rend du texte, des argv et des données ; il n'exécute rien. Le
plan (plan.py) en fait des étapes, le runner les lance.

**Ce qui est géré.** Trois outils : ufw, firewalld et nftables. Les règles
ERPLibre ferment en entrée tout ce qui n'est pas ouvert : SSH, 80/443 quand
nginx sert un workspace, les ports d'un Odoo servi sans nginx ; les ports
Odoo d'un workspace placé derrière nginx sont refusés explicitement.

**Comment nos règles se reconnaissent**, par outil, pour qu'un retrait ne
touche qu'elles :

- ufw : chaque règle porte le commentaire
  `erplibre:<rôle>:<action>:<proto>/<port>:<source>` ;
- firewalld : un seul objet policy `erplibre`, fichier XML à nous, de
  priorité -100 (évalué avant toute zone) ;
- nftables : une seule table `inet erplibre`, chargée depuis notre fichier
  par notre unité.

STATE_PATH garde ce qui a changé hors de ces objets : ufw activé par nous,
la politique d'entrée d'avant, les règles étrangères gardées à la place des
nôtres.

**Règles ufw étrangères équivalentes.** ufw compare deux règles par leur
sens (proto, port, source), sans l'action ni le commentaire : envoyer la
nôtre renommerait ou écraserait celle de l'administrateur. Une règle
étrangère de même sens et de même action est donc gardée, et notée
`kept_foreign` ; de même sens et d'action différente, le plan s'arrête.
Toute autre règle nôtre est insérée en tête (`ufw prepend`), dans l'ordre
inverse, et passe ainsi avant les règles étrangères. Une règle gardée
qu'une des nôtres, insérée au-dessus d'elle, annulerait (un accès SSH
restreint sous notre refus SSH) arrête aussi le plan.

**La garde SSH.** Avant le premier changement, un script de remise en état
et un instantané des fichiers de l'outil sont posés, puis armés deux fois :
un minuteur transitoire (`systemd-run --on-active`) et une unité de
démarrage persistante, qui rejoue la remise en état au prochain démarrage
tant que le marqueur GUARD_PENDING existe (un redémarrage tue le minuteur).
Une NOUVELLE connexion SSH, sans la connexion maîtresse partagée, confirme
ensuite l'accès et désarme. Le script de remise en état retire `pending` en
premier et pose GUARD_FIRED en dernier : un désarmement qui trouve `fired`
sait que la remise en état a déjà eu lieu.

**Conteneurs.** Un moteur rootful (Docker, Podman/netavark) publie ses
ports par DNAT et FORWARD : ni ufw, ni firewalld, ni une règle INPUT ne les
filtrent. Un moteur rootless (rootlesskit, pasta, slirp4netns) ouvre de
vraies sockets de l'hôte, que les règles INPUT filtrent. Un workspace
Docker derrière nginx se publie donc sur 127.0.0.1 ; sans nginx, un moteur
rootful vaut un avertissement (la chaîne DOCKER-USER n'est que citée).

Compatible Python 3.8, bibliothèque standard seulement.
"""

from __future__ import annotations

import ipaddress
import json
import posixpath
import re
import shlex
from dataclasses import asdict, dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple
from xml.sax.saxutils import escape, quoteattr

from .common import (
    HostFacts,
    Message,
    MissingDependency,
    ValidationError,
    check_workspace_path,
    is_valid_port,
)

# --------------------------------------------------------------------------- #
# Constantes
# --------------------------------------------------------------------------- #
BACKENDS = ("ufw", "firewalld", "nftables")
BACKEND_CHOICES = ("auto",) + BACKENDS
COMMENT_PREFIX = "erplibre"
STATE_PATH = "/etc/erplibre/firewall.json"
NFT_TABLE = "erplibre"  # table inet erplibre
NFT_FILE = "/etc/erplibre/firewall.nft"
NFT_UNIT = "erplibre-firewall.service"
NFT_UNIT_PATH = "/etc/systemd/system/erplibre-firewall.service"
FIREWALLD_POLICY = "erplibre"
FIREWALLD_POLICY_PATH = "/etc/firewalld/policies/erplibre.xml"
SNAPSHOT_SCRIPT_PATH = "/etc/erplibre/firewall-snapshot.sh"
ROLLBACK_SCRIPT_PATH = "/etc/erplibre/firewall-rollback.sh"
SNAPSHOT_DIR = "/var/lib/erplibre/firewall-rollback"
GUARD_PENDING = SNAPSHOT_DIR + "/pending"  # armé, pas encore confirmé
GUARD_FIRED = SNAPSHOT_DIR + "/fired"  # la remise en état a tourné
# Sérialise la remise en état et le désarmement (flock).
GUARD_LOCK = SNAPSHOT_DIR + "/lock"
# Argument du minuteur : ne rien faire si la garde a été désarmée.
GUARD_IF_PENDING = "--if-pending"
GUARD_UNIT = "erplibre-firewall-rollback"  # .timer + .service transitoires
GUARD_BOOT_UNIT = "erplibre-firewall-guard.service"  # persistante
GUARD_BOOT_UNIT_PATH = "/etc/systemd/system/" + GUARD_BOOT_UNIT
GUARD_MINUTES, GUARD_MIN, GUARD_MAX = 5, 2, 60
# sudo demande un mot de passe à chaque étape lancée par SSH : la saisie
# allonge la fenêtre entre l'armement et la confirmation.
GUARD_MIN_TTY = 10
WEB_PORTS = (80, 443)
UDP_CLIENT_PORTS = (68, 546)  # clients DHCP : jamais signalés
BRIDGE_PREFIXES = (
    "docker",
    "br-",
    "virbr",
    "lxdbr",
    "incusbr",
    "podman",
    "cni-",
)
MIN_UFW = (0, 36)  # ufw prepend
MIN_FIREWALLD = (0, 9)  # objets policy, priorité des règles riches
# Les rôles d'une règle, et aussi leur ordre d'application.
ROLES = ("odoo-closed", "ssh", "ssh-deny", "web", "odoo-direct")
ACTIONS = ("allow", "deny")

# L'en-tête de chaque fichier rendu ici.
MANAGED_HEADER = (
    "Géré par ERPLibre deploy_local : réécrit à chaque application, ne pas"
    " modifier."
)

# Les fichiers d'ufw qu'un instantané copie : (chemin, nom dans
# SNAPSHOT_DIR). user.rules et user6.rules portent les règles,
# /etc/default/ufw la politique par défaut, ufw.conf l'activation.
_UFW_FILES = (
    ("/etc/ufw/user.rules", "ufw_user.rules"),
    ("/etc/ufw/user6.rules", "ufw_user6.rules"),
    ("/etc/ufw/ufw.conf", "ufw_ufw.conf"),
    ("/etc/default/ufw", "default_ufw"),
)
_FIREWALLD_COPY = "firewalld_policy.xml"
_NFT_COPY = "firewall.nft"

# Le PATH des scripts lancés par root : systemd et sudo en donnent un, un
# shell de connexion non root n'a pas toujours les sbin.
_ROOT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


# --------------------------------------------------------------------------- #
# Validation et paquets
# --------------------------------------------------------------------------- #
def check_cidr(value) -> str:
    """Une adresse ou un réseau, rendu sous la forme CIDR canonique.

    Une adresse nue devient /32 ou /128 ; des bits d'hôte posés sont
    remis à zéro (strict=False). Lève ValidationError sinon.
    """
    try:
        net = ipaddress.ip_network(str(value).strip(), strict=False)
    except ValueError:
        raise ValidationError(
            "Invalid IP address or network: {value}", value=value
        ) from None
    return str(net)


def normalize_ip(value: Optional[str]) -> Optional[str]:
    """L'adresse IP canonique de `value`, ou None.

    Retire des crochets englobants et un suffixe de zone (« fe80::1%eth0 »
    → « fe80::1 ») ; une IPv4 encapsulée « ::ffff:a.b.c.d » rend
    « a.b.c.d ». Tout ce qui n'est pas une adresse rend None.
    """
    if value is None:
        return None
    text = str(value).strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    text = text.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None
    if ip.version == 6 and ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    return str(ip)


def address_family(value: Optional[str]) -> Optional[int]:
    """4, 6 ou None, après normalize_ip."""
    ip = normalize_ip(value)
    if ip is None:
        return None
    return ipaddress.ip_address(ip).version


def package_manager(facts: HostFacts) -> Optional[str]:
    """apt, dnf, pacman, zypper ou None, d'après os_id puis os_like."""
    ids = [(getattr(facts, "os_id", "") or "").lower()] + [
        str(x).lower() for x in (getattr(facts, "os_like", None) or [])
    ]
    for value in ids:
        if value in ("debian", "ubuntu"):
            return "apt"
        if value in ("fedora", "rhel", "centos", "rocky", "almalinux", "ol"):
            return "dnf"
        if value in ("arch", "manjaro"):
            return "pacman"
        if value in ("sles", "suse") or value.startswith("opensuse"):
            return "zypper"
    return None


# Le nom d'un paquet quand une distribution le nomme autrement.
PACKAGE_NAMES = {"python3-systemd": {"pacman": "python-systemd"}}
# Paquets qui viennent d'EPEL sur la famille RHEL.
EPEL_PACKAGES = (
    "fail2ban",
    "ufw",
    "certbot",
    "python3-certbot-nginx",
    "python3-certbot-dns-cloudflare",
)
# Ces distributions livrent epel-release dans leurs propres dépôts.
EPEL_OS = ("rocky", "almalinux", "centos", "ol")


def install_argv(facts: HostFacts, packages: List[str]) -> List[str]:
    """L'argv (à lancer avec sudo) qui installe `packages`.

    Les noms passent par PACKAGE_NAMES. Sous apt, la liste des paquets est
    rafraîchie d'abord, sans question. Sur une distribution de EPEL_OS, un
    paquet d'EPEL_PACKAGES fait installer epel-release avant. Les noms
    vont en arguments positionnels du `sh -c`, jamais dans son texte.
    Gestionnaire inconnu : MissingDependency.
    """
    manager = package_manager(facts)
    if manager is None:
        raise MissingDependency(
            "{packages} not installed and no known package manager:"
            " install it first",
            packages=" ".join(packages),
        )
    names = [PACKAGE_NAMES.get(p, {}).get(manager, p) for p in packages]
    if manager == "apt":
        return [
            "sh",
            "-c",
            "apt-get update -qq && DEBIAN_FRONTEND=noninteractive"
            ' apt-get install -y "$@"',
            "sh",
        ] + names
    if manager == "dnf":
        os_id = (getattr(facts, "os_id", "") or "").lower()
        if os_id in EPEL_OS and any(p in EPEL_PACKAGES for p in packages):
            return [
                "sh",
                "-c",
                'dnf install -y epel-release && dnf install -y "$@"',
                "sh",
            ] + names
        return ["dnf", "install", "-y"] + names
    if manager == "pacman":
        return ["pacman", "-S", "--needed", "--noconfirm"] + names
    return ["zypper", "--non-interactive", "install"] + names


def install_notes(facts: HostFacts, packages: List[str]) -> List[Message]:
    """Les avertissements d'une installation : EPEL à activer sur RHEL.

    RHEL n'a pas epel-release dans ses propres dépôts : install_argv ne
    peut pas l'installer, l'administrateur active EPEL lui-même.
    """
    os_id = (getattr(facts, "os_id", "") or "").lower()
    wanted = [p for p in packages if p in EPEL_PACKAGES]
    if os_id == "rhel" and wanted:
        return [
            Message(
                "On RHEL, {packages} comes from EPEL: enable EPEL first if"
                " the install fails",
                {"packages": " ".join(wanted)},
            )
        ]
    return []


# --------------------------------------------------------------------------- #
# Faits et sonde
# --------------------------------------------------------------------------- #
@dataclass
class FirewallFacts:
    """L'état du pare-feu de l'hôte, lu par PROBE_SCRIPT.

    Un champ None veut dire « indéterminé », jamais « non » : une lecture
    qui demande root et n'a pas pu se faire laisse None. `privileged` dit
    si les lectures root ont réussi. `listen` et `udp_listen` portent des
    couples (adresse sans crochets, port). `ssh_logins` : les adresses des
    sessions ouvertes à distance que liste `who`, lues même quand
    SSH_CONNECTION manque (`sudo -i`, `su -`, screen repris par SSH).
    """

    privileged: Optional[bool] = None
    # ufw
    ufw: bool = False
    ufw_version: Optional[str] = None
    ufw_enabled: Optional[bool] = None
    ufw_active: Optional[bool] = None
    ufw_default_incoming: Optional[str] = None
    ufw_ipv6: Optional[bool] = None
    ufw_added: List[str] = field(default_factory=list)
    # firewalld
    firewalld: bool = False
    firewalld_version: Optional[str] = None
    firewalld_running: Optional[bool] = None
    firewalld_zone: Optional[str] = None
    firewalld_zone_target: Optional[str] = None
    firewalld_zone_services: List[str] = field(default_factory=list)
    firewalld_zone_ports: List[str] = field(default_factory=list)
    firewalld_policy: Optional[bool] = None
    firewalld_runtime_differs: Optional[bool] = None
    # nftables
    nft: bool = False
    nft_path: Optional[str] = None
    nft_table: Optional[bool] = None
    nft_unit: Optional[str] = None
    nft_unit_active: Optional[str] = None
    iptables: bool = False
    systemd_run: bool = False
    # ssh
    sshd_ports: List[int] = field(default_factory=list)
    sshd_config_ports: List[int] = field(default_factory=list)
    ssh_socket_ports: List[int] = field(default_factory=list)
    sshd_listen_ports: List[int] = field(default_factory=list)
    ssh_client: Optional[str] = None
    ssh_server_addr: Optional[str] = None
    ssh_server_port: Optional[int] = None
    ssh_logins: List[str] = field(default_factory=list)
    listen: List[Tuple[str, int]] = field(default_factory=list)
    udp_listen: List[Tuple[str, int]] = field(default_factory=list)
    bridges: List[str] = field(default_factory=list)
    state: Optional[dict] = None
    rollback_armed: Optional[bool] = None
    guard_pending: Optional[bool] = None
    guard_fired: Optional[bool] = None
    raw_status: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["listen"] = [list(item) for item in self.listen]
        data["udp_listen"] = [list(item) for item in self.udp_listen]
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "FirewallFacts":
        known = set(cls.__dataclass_fields__)
        values = {k: v for k, v in (data or {}).items() if k in known}
        for name in ("listen", "udp_listen"):
            if name in values:
                values[name] = [
                    (str(item[0]), int(item[1])) for item in values[name] or []
                ]
        return cls(**values)

    def version_tuple(self, name: str) -> Optional[Tuple[int, ...]]:
        """La version de « ufw » ou de « firewalld » en tuple d'entiers."""
        text = {
            "ufw": self.ufw_version,
            "firewalld": self.firewalld_version,
        }.get(name)
        return _version_tuple(text)


def _version_tuple(text: Optional[str]) -> Optional[Tuple[int, ...]]:
    match = re.match(r"^\s*(\d+(?:\.\d+)*)", text or "")
    if not match:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def status_argv(backend: str) -> List[List[str]]:
    """Les argv (sudo) qui affichent l'état de `backend`."""
    if backend == "ufw":
        return [["ufw", "status", "verbose"]]
    if backend == "firewalld":
        return [
            ["firewall-cmd", "--state"],
            ["firewall-cmd", "--info-policy=" + FIREWALLD_POLICY],
            ["firewall-cmd", "--list-all"],
        ]
    if backend == "nftables":
        return [["nft", "list", "table", "inet", NFT_TABLE]]
    return []


def _status_block(backend: str) -> str:
    # Les lignes d'état brutes d'un outil, préfixées « fw_status= ».
    commands = "; ".join(
        "r " + " ".join(shlex.quote(a) for a in argv)
        for argv in status_argv(backend)
    )
    return "{ %s; } 2>/dev/null | sed 's/^/fw_status=/'" % commands


# Le script de sonde, POSIX, envoyé sur stdin (`sh -s`). Une ligne
# « clé=valeur » par fait ; une clé répétée forme une liste. SUDO est vide
# sous root, « sudo -n » sinon : aucune lecture ne demande de mot de passe.
# `r` lance une lecture root, et ne lance rien quand priv vaut 0 : le champ
# reste alors absent, donc None. Chaque commande passe par `timeout 5`
# quand il existe, et LC_ALL=C fixe la langue des sorties analysées
# (« Status: active » est traduit par ufw). Les sbin rejoignent le PATH :
# sshd, ufw et nft y vivent, hors du PATH d'un compte ordinaire.
_PROBE_TEMPLATE = r"""
PATH="$PATH:/usr/local/sbin:/usr/sbin:/sbin"; export PATH
LC_ALL=C; export LC_ALL
t() {
  if command -v timeout >/dev/null 2>&1; then timeout 5 "$@"; else "$@"; fi
}
has() { command -v "$1" >/dev/null 2>&1; }
if [ "$(id -u 2>/dev/null)" = 0 ]; then SUDO=; priv=1
elif t sudo -n true >/dev/null 2>&1; then SUDO="sudo -n"; priv=1
else SUDO="sudo -n"; priv=0
fi
echo "priv=$priv"
r() { [ "$priv" = 1 ] || return 1; t $SUDO env LC_ALL=C "$@"; }
ver() { sed -n 's/^[^0-9]*\([0-9][0-9.]*\).*/\1/p' | head -n 1; }
ufw_on=0; fwd_on=0; nft_on=0
if has ufw; then
  echo "ufw=1"
  v=$(t ufw version 2>/dev/null | ver)
  [ -n "$v" ] || v=$(r ufw version 2>/dev/null | ver)
  echo "ufw_version=$v"
  if [ -r /etc/ufw/ufw.conf ]; then
    e=$(sed -n 's/^[[:space:]]*ENABLED=//p' /etc/ufw/ufw.conf | tail -n 1)
    case "$e" in
      yes|\"yes\") echo "ufw_enabled=1" ;;
      *) echo "ufw_enabled=0" ;;
    esac
  fi
  if [ -r /etc/default/ufw ]; then
    sed -n 's/^DEFAULT_INPUT_POLICY="*\([A-Za-z]*\)"*.*/ufw_default_in=\1/p' \
      /etc/default/ufw | tail -n 1
    sed -n 's/^IPV6="*\([A-Za-z]*\)"*.*/ufw_ipv6=\1/p' /etc/default/ufw \
      | tail -n 1
  fi
  if [ "$priv" = 1 ]; then
    case "$(r ufw status 2>/dev/null | head -n 1)" in
      "Status: active") echo "ufw_active=1"; ufw_on=1 ;;
      "Status: inactive") echo "ufw_active=0" ;;
    esac
    r ufw show added 2>/dev/null | sed -n 's/^\(ufw .*\)$/ufw_added=\1/p'
  fi
else
  echo "ufw=0"
fi
if has firewall-cmd; then
  echo "firewalld=1"
  echo "firewalld_version=$(t firewall-cmd --version 2>/dev/null | ver)"
  case "$(t firewall-cmd --state 2>&1)" in
    running) fwd_on=1 ;;
    "not running") fwd_on=0 ;;
    *)
      case "$(systemctl is-active firewalld 2>/dev/null)" in
        active) fwd_on=1 ;;
        inactive|failed) fwd_on=0 ;;
        *) fwd_on=x ;;
      esac ;;
  esac
  [ "$fwd_on" = x ] || echo "firewalld_state=$fwd_on"
  z=
  if [ "$fwd_on" = 1 ]; then z=$(t firewall-cmd --get-default-zone 2>/dev/null)
  fi
  if [ -z "$z" ] && [ -r /etc/firewalld/firewalld.conf ]; then
    z=$(sed -n 's/^DefaultZone=//p' /etc/firewalld/firewalld.conf | tail -n 1)
  fi
  [ -n "$z" ] && echo "firewalld_zone=$z"
  q=
  if [ "$fwd_on" = 1 ]; then q="firewall-cmd --permanent"
  elif has firewall-offline-cmd; then q=firewall-offline-cmd
  fi
  if [ -n "$z" ] && [ -n "$q" ] && [ "$priv" = 1 ]; then
    v=$(r $q --zone="$z" --get-target 2>/dev/null | head -n 1)
    [ -n "$v" ] && echo "firewalld_target=$v"
    for s in $(r $q --zone="$z" --list-services 2>/dev/null); do
      echo "firewalld_service=$s"
    done
    for p in $(r $q --zone="$z" --list-ports 2>/dev/null); do
      echo "firewalld_port=$p"
    done
  fi
  if [ "$priv" = 1 ]; then
    if r test -e @POLICY_PATH@; then echo "firewalld_policy=1"
    else echo "firewalld_policy=0"; fi
  elif [ -e @POLICY_PATH@ ]; then echo "firewalld_policy=1"
  elif [ -x @POLICY_DIR@ ]; then echo "firewalld_policy=0"
  fi
  if [ "$priv" = 1 ] && [ "$fwd_on" = 1 ]; then
    a=$(r firewall-cmd --list-all 2>/dev/null | sed '1d' \
      | grep -v '^[[:space:]]*interfaces:')
    b=$(r firewall-cmd --permanent --list-all 2>/dev/null | sed '1d' \
      | grep -v '^[[:space:]]*interfaces:')
    if [ -n "$a" ] && [ -n "$b" ]; then
      if [ "$a" = "$b" ]; then echo "firewalld_runtime_differs=0"
      else echo "firewalld_runtime_differs=1"; fi
    fi
  fi
else
  echo "firewalld=0"
fi
if has nft; then
  echo "nft=1"
  echo "nft_path=$(command -v nft)"
  if [ "$priv" = 1 ]; then
    if r nft list table inet @NFT_TABLE@ >/dev/null 2>&1; then
      echo "nft_table=1"; nft_on=1
    else
      echo "nft_table=0"
    fi
  fi
else
  echo "nft=0"; echo "nft_table=0"
fi
if has systemctl; then
  u=$(systemctl is-enabled @NFT_UNIT@ 2>/dev/null | head -n 1)
  [ -n "$u" ] && echo "nft_unit=$u"
  u=$(systemctl is-active @NFT_UNIT@ 2>/dev/null | head -n 1)
  [ -n "$u" ] && echo "nft_unit_active=$u"
fi
if has iptables; then echo "iptables=1"; else echo "iptables=0"; fi
if has systemd-run; then echo "systemd_run=1"; else echo "systemd_run=0"; fi
if has sshd && [ "$priv" = 1 ]; then
  r sshd -T 2>/dev/null | awk '$1 == "port" {print "sshd_t_port=" $2}'
fi
for f in /etc/ssh/sshd_config /etc/ssh/sshd_config.d/*.conf; do
  [ -e "$f" ] || continue
  { cat "$f" 2>/dev/null || r cat "$f" 2>/dev/null; } \
    | awk 'tolower($1) == "port" {print "sshd_conf_port=" $2}'
done
if has systemctl; then
  for s in ssh.socket sshd.socket; do
    if systemctl is-active --quiet "$s" 2>/dev/null; then
      systemctl show -p Listen "$s" 2>/dev/null \
        | grep -o '[0-9][0-9]* (Stream)' | awk '{print "ssh_socket=" $1}'
    fi
  done
fi
if has ss; then
  if [ "$priv" = 1 ]; then
    r ss -ltnpH 2>/dev/null \
      | awk '/"sshd"/ {n = split($4, a, ":"); print "sshd_listen=" a[n]}'
  fi
  ss -ltnH 2>/dev/null | awk '{print "listen=" $4}'
  ss -lunH 2>/dev/null | awk '{print "udp_listen=" $4}'
fi
if has who; then
  who 2>/dev/null | sed -n 's/.*(\([^()]*\))[[:space:]]*$/ssh_login=\1/p'
fi
if has ip; then
  ip -o link show type bridge 2>/dev/null \
    | awk -F': ' '{split($2, a, "@"); print "bridge=" a[1]}'
fi
if [ -r @STATE_PATH@ ]; then
  printf 'state_json=%s\n' "$(tr -d '\n' < @STATE_PATH@)"
elif [ "$priv" = 1 ]; then
  s=$(r cat @STATE_PATH@ 2>/dev/null | tr -d '\n')
  [ -n "$s" ] && printf 'state_json=%s\n' "$s"
fi
if has systemctl; then
  if systemctl is-active --quiet @GUARD_UNIT@.timer 2>/dev/null; then
    echo "rollback_armed=1"
  else
    echo "rollback_armed=0"
  fi
fi
if [ "$priv" = 1 ]; then
  if r test -e @GUARD_PENDING@; then echo "guard_pending=1"
  else echo "guard_pending=0"; fi
  if r test -e @GUARD_FIRED@; then echo "guard_fired=1"
  else echo "guard_fired=0"; fi
  if [ "$ufw_on" = 1 ]; then @STATUS_UFW@
  elif [ "$fwd_on" = 1 ]; then @STATUS_FIREWALLD@
  elif [ "$nft_on" = 1 ]; then @STATUS_NFTABLES@
  fi
fi
true
"""


def _fill(template: str, values: Dict[str, str]) -> str:
    for name, value in values.items():
        template = template.replace("@%s@" % name, value)
    return template


PROBE_SCRIPT = _fill(
    _PROBE_TEMPLATE,
    {
        "POLICY_PATH": FIREWALLD_POLICY_PATH,
        "POLICY_DIR": posixpath.dirname(FIREWALLD_POLICY_PATH),
        "NFT_TABLE": NFT_TABLE,
        "NFT_UNIT": NFT_UNIT,
        "STATE_PATH": STATE_PATH,
        "GUARD_UNIT": GUARD_UNIT,
        "GUARD_PENDING": GUARD_PENDING,
        "GUARD_FIRED": GUARD_FIRED,
        "STATUS_UFW": _status_block("ufw"),
        "STATUS_FIREWALLD": _status_block("firewalld"),
        "STATUS_NFTABLES": _status_block("nftables"),
    },
)

# Lu SANS sudo : sudo remet l'environnement à zéro et perd SSH_CONNECTION.
SSH_CONNECTION_ARGV = [
    "sh",
    "-c",
    'printf "ssh_connection=%s\\n" "$SSH_CONNECTION"',
]

_PROBE_LISTS = (
    "ufw_added",
    "firewalld_service",
    "firewalld_port",
    "sshd_t_port",
    "sshd_conf_port",
    "ssh_socket",
    "sshd_listen",
    "listen",
    "udp_listen",
    "bridge",
    "ssh_login",
    "fw_status",
)

# DEFAULT_INPUT_POLICY d'ufw → le mot de `ufw default … incoming`.
_UFW_POLICIES = {"DROP": "deny", "REJECT": "reject", "ACCEPT": "allow"}


def _flag(single: dict, key: str) -> Optional[bool]:
    """« 1 » → True, « 0 » → False ; absente ou autre valeur → None."""
    value = single.get(key)
    if value == "1":
        return True
    if value == "0":
        return False
    return None


def _ports(values: List[str]) -> List[int]:
    ports = set()
    for value in values:
        text = value.strip()
        if text.isdigit() and is_valid_port(text):
            ports.add(int(text))
    return sorted(ports)


def _endpoint(value: str) -> Optional[Tuple[str, int]]:
    """« [::]:22 » → (« :: », 22) ; « *:80 » → (« * », 80) ; sinon None.

    Le port suit le dernier deux-points ; l'adresse perd ses crochets et
    garde un éventuel suffixe d'interface (« 127.0.0.53%lo »).
    """
    if ":" not in value:
        return None
    address, port = value.rsplit(":", 1)
    if not port.isdigit():
        return None
    if address.startswith("[") and address.endswith("]"):
        address = address[1:-1]
    return address, int(port)


def parse_probe(text: str) -> FirewallFacts:
    """FirewallFacts lus dans la sortie de PROBE_SCRIPT et de
    SSH_CONNECTION_ARGV. Ne lève jamais : une ligne illisible est
    ignorée."""
    single: Dict[str, str] = {}
    multi: Dict[str, List[str]] = {key: [] for key in _PROBE_LISTS}
    for line in (text or "").splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key in multi:
            if key == "fw_status":
                multi[key].append(value.rstrip())
            elif value.strip():
                multi[key].append(value.strip())
        else:
            single[key] = value.strip()

    fw = FirewallFacts()
    fw.privileged = _flag(single, "priv")
    fw.ufw = single.get("ufw") == "1"
    fw.ufw_version = single.get("ufw_version") or None
    fw.ufw_enabled = _flag(single, "ufw_enabled")
    fw.ufw_active = _flag(single, "ufw_active")
    policy = (single.get("ufw_default_in") or "").upper()
    fw.ufw_default_incoming = _UFW_POLICIES.get(policy)
    ipv6 = (single.get("ufw_ipv6") or "").lower()
    fw.ufw_ipv6 = {"yes": True, "no": False}.get(ipv6)
    fw.ufw_added = list(multi["ufw_added"])
    fw.firewalld = single.get("firewalld") == "1"
    fw.firewalld_version = single.get("firewalld_version") or None
    fw.firewalld_running = _flag(single, "firewalld_state")
    fw.firewalld_zone = single.get("firewalld_zone") or None
    fw.firewalld_zone_target = single.get("firewalld_target") or None
    fw.firewalld_zone_services = list(multi["firewalld_service"])
    fw.firewalld_zone_ports = list(multi["firewalld_port"])
    fw.firewalld_policy = _flag(single, "firewalld_policy")
    fw.firewalld_runtime_differs = _flag(single, "firewalld_runtime_differs")
    fw.nft = single.get("nft") == "1"
    fw.nft_path = single.get("nft_path") or None
    fw.nft_table = _flag(single, "nft_table")
    fw.nft_unit = single.get("nft_unit") or None
    fw.nft_unit_active = single.get("nft_unit_active") or None
    fw.iptables = single.get("iptables") == "1"
    fw.systemd_run = single.get("systemd_run") == "1"
    fw.sshd_ports = _ports(multi["sshd_t_port"])
    fw.sshd_config_ports = _ports(multi["sshd_conf_port"])
    fw.ssh_socket_ports = _ports(multi["ssh_socket"])
    fw.sshd_listen_ports = _ports(multi["sshd_listen"])
    words = (single.get("ssh_connection") or "").split()
    if len(words) >= 4:
        fw.ssh_client = normalize_ip(words[0])
        fw.ssh_server_addr = normalize_ip(words[2])
        if words[3].isdigit() and is_valid_port(words[3]):
            fw.ssh_server_port = int(words[3])
    logins = []
    for value in multi["ssh_login"]:
        address = normalize_ip(value)
        if address and not is_loopback(address) and address not in logins:
            logins.append(address)
    fw.ssh_logins = logins
    for name in ("listen", "udp_listen"):
        seen = []
        for value in multi[name]:
            item = _endpoint(value)
            if item and item not in seen:
                seen.append(item)
        setattr(fw, name, seen)
    fw.bridges = sorted(set(multi["bridge"]))
    fw.state = parse_state(single.get("state_json"))
    fw.rollback_armed = _flag(single, "rollback_armed")
    fw.guard_pending = _flag(single, "guard_pending")
    fw.guard_fired = _flag(single, "guard_fired")
    fw.raw_status = list(multi["fw_status"])
    return fw


def gather(runner, privileged: bool = False) -> FirewallFacts:
    """Les faits du pare-feu de la cible de `runner`.

    `runner` est pris par son interface (`capture`), sans import de
    runner.py. SSH_CONNECTION se lit sans sudo ; la sonde passe sous sudo
    quand `privileged` est vrai (menu, CLI, configuration), sinon elle
    lance `sudo -n` elle-même et laisse None ce qu'elle n'a pas pu lire.
    """
    _rc, conn = runner.capture(SSH_CONNECTION_ARGV)
    _rc, out = runner.capture(
        ["sh", "-s"], stdin=PROBE_SCRIPT, sudo=privileged, timeout=30
    )
    return parse_probe((out or "") + "\n" + (conn or ""))


# --------------------------------------------------------------------------- #
# Outil, ports SSH, mode de garde
# --------------------------------------------------------------------------- #
def is_active(fw: FirewallFacts, backend: str) -> Optional[bool]:
    """L'outil filtre-t-il en ce moment ? None : indéterminé.

    ufw : `ufw status` (root), sinon ENABLED de ufw.conf ; firewalld : le
    démon tourne ; nftables : NOTRE table est chargée (root), sinon NOTRE
    unité active, qui la charge ; une unité inactive laisse None : la
    table a pu être chargée sans elle.
    """
    if backend == "ufw":
        if fw.ufw_active is not None:
            return fw.ufw_active
        return fw.ufw_enabled
    if backend == "firewalld":
        return fw.firewalld_running
    if backend == "nftables":
        if fw.nft_table is not None:
            return fw.nft_table
        return True if fw.nft_unit_active == "active" else None
    return None


def _check_version(fw: FirewallFacts, backend: str) -> None:
    if backend == "ufw":
        version = fw.version_tuple("ufw")
        if version is not None and version < MIN_UFW:
            raise ValidationError(
                "ufw {version} is too old: 0.36 or newer is needed",
                version=fw.ufw_version,
            )
    elif backend == "firewalld":
        version = fw.version_tuple("firewalld")
        if version is not None and version < MIN_FIREWALLD:
            raise ValidationError(
                "firewalld {version} is too old: 0.9 or newer is needed",
                version=fw.firewalld_version,
            )


def detect_backend(
    fw: FirewallFacts, facts: HostFacts, forced: str = "auto"
) -> Tuple[str, List[Message]]:
    """(outil, avertissements). Lève ValidationError quand rien ne va.

    Forcé : cet outil, avec un avertissement pour chaque autre outil
    actif. Automatique, dans l'ordre : firewalld qui tourne, ufw activé,
    ufw installé, firewalld installé, nft présent ; rien d'installé :
    l'outil habituel du gestionnaire de paquets (apt → ufw, dnf →
    firewalld, pacman et zypper → nftables). ufw activé ET firewalld qui
    tourne est refusé. Les versions trop anciennes, quand elles sont
    connues, sont refusées.
    """
    warnings: List[Message] = []
    if forced and forced != "auto":
        if forced not in BACKENDS:
            raise ValidationError(
                "Unknown firewall backend: {backend}", backend=forced
            )
        backend = forced
        for other in BACKENDS:
            if other != backend and is_active(fw, other) is True:
                warnings.append(
                    Message(
                        "{tool} is also active: its rules still apply",
                        {"tool": other},
                    )
                )
    else:
        ufw_on = fw.ufw_enabled is True or fw.ufw_active is True
        firewalld_on = fw.firewalld_running is True
        if ufw_on and firewalld_on:
            raise ValidationError(
                "Two firewalls are active: {first} and {second}; choose one",
                first="firewalld",
                second="ufw",
            )
        if firewalld_on:
            backend = "firewalld"
        elif ufw_on or fw.ufw:
            backend = "ufw"
        elif fw.firewalld:
            backend = "firewalld"
        elif fw.nft:
            backend = "nftables"
        else:
            backend = {
                "apt": "ufw",
                "dnf": "firewalld",
                "pacman": "nftables",
                "zypper": "nftables",
            }.get(package_manager(facts))
            if backend is None:
                raise ValidationError(
                    "No firewall tool on the host and none can be"
                    " installed: install ufw, firewalld or nftables"
                )
    _check_version(fw, backend)
    return backend, warnings


def installed(fw: FirewallFacts, backend: str) -> bool:
    """L'outil de `backend` est-il présent sur l'hôte ?"""
    return {
        "ufw": fw.ufw,
        "firewalld": fw.firewalld,
        "nftables": fw.nft,
    }.get(backend, False)


def ssh_ports(
    fw: FirewallFacts, configured: Optional[List[int]] = None
) -> Tuple[List[int], List[Message]]:
    """(ports SSH à garder ouverts, avertissements).

    Une liste donnée l'emporte, validée, mais garde toujours le port de la
    connexion en cours, ajouté avec un avertissement ; une liste qui ne
    contient aucun des ports où sshd écoute (`sshd -T`, sockets ssh,
    écoutes de sshd) est refusée : le refus par défaut fermerait SSH.
    Sinon l'union de tout ce que la sonde a vu : le port de la connexion
    en cours, `sshd -T`, les sockets ssh actives, les écoutes de sshd et
    les lignes Port de la configuration. Rien de vu : 22, avec un
    avertissement.
    """
    if configured:
        ports = set()
        for port in configured:
            if isinstance(port, bool) or not is_valid_port(port):
                raise ValidationError(
                    "Invalid port for {role}: {port}", role="ssh", port=port
                )
            ports.add(int(port))
        notes: List[Message] = []
        live = fw.ssh_server_port
        if live and live not in ports:
            ports.add(live)
            notes.append(
                Message(
                    "SSH port {port} of the current connection is kept open",
                    {"port": live},
                )
            )
        listening = set(fw.sshd_ports)
        listening.update(fw.ssh_socket_ports)
        listening.update(fw.sshd_listen_ports)
        if listening and not ports & listening:
            raise ValidationError(
                "None of the SSH ports {ports} is one sshd listens on: the"
                " firewall would close SSH",
                ports=", ".join(str(p) for p in sorted(ports)),
            )
        return sorted(ports), notes
    found = set(fw.sshd_ports)
    found.update(fw.ssh_socket_ports)
    found.update(fw.sshd_listen_ports)
    found.update(fw.sshd_config_ports)
    if fw.ssh_server_port:
        found.add(fw.ssh_server_port)
    if not found:
        return [22], [Message("SSH port not detected: 22 assumed")]
    return sorted(found), []


def guard_mode(target: str, fw: FirewallFacts) -> str:
    """« ssh » sur une cible SSH ; « prompt » sur la cible locale atteinte
    par SSH (l'opérateur confirme lui-même) ; « none » à la console.

    SSH_CONNECTION absent ne prouve pas la console : `sudo -i`, `su -` et
    un screen repris par SSH le perdent. Une session ouverte à distance
    (`who`) donne donc aussi « prompt ».
    """
    if (target or "").startswith("ssh:"):
        return "ssh"
    if fw.ssh_client or fw.ssh_logins:
        return "prompt"
    return "none"


def operator_ip(fw: FirewallFacts) -> Optional[str]:
    """L'adresse de l'opérateur : le client de SSH_CONNECTION, sinon la
    seule session ouverte à distance (`who`) ; None quand il y en a
    plusieurs, l'opérateur ne s'y distingue pas des autres."""
    client = normalize_ip(fw.ssh_client)
    if client:
        return client
    if len(fw.ssh_logins) == 1:
        return fw.ssh_logins[0]
    return None


def _sudo_asks(facts: HostFacts, mode: str) -> bool:
    # Sur une cible SSH sans sudo sans mot de passe, SshRunner lance chaque
    # étape sudo par un terminal qui demande le mot de passe.
    return mode == "ssh" and getattr(facts, "sudo_nopasswd", None) is not True


def guard_delay(cfg: "FirewallConfig", facts: HostFacts, mode: str) -> int:
    """Le délai, en minutes, avant la remise en état automatique.

    Le délai de `cfg` quand il est donné ; sinon GUARD_MIN_TTY quand sudo
    demande un mot de passe à chaque étape SSH, GUARD_MINUTES sinon. Un
    délai donné sous GUARD_MIN_TTY dans ce même cas est refusé : la saisie
    des mots de passe ferait expirer la garde au milieu de l'application.
    """
    asks = _sudo_asks(facts, mode)
    if cfg.guard_minutes is not None:
        minutes = int(cfg.guard_minutes)
        if asks and minutes < GUARD_MIN_TTY:
            raise ValidationError(
                "A sudo password is asked at each step: the SSH guard needs"
                " at least {minutes} minutes",
                minutes=GUARD_MIN_TTY,
            )
        return minutes
    return GUARD_MIN_TTY if asks else GUARD_MINUTES


def require_privileged(fw: FirewallFacts) -> None:
    """Refuse des faits lus sans root : inconnu n'est jamais inactif."""
    if fw.privileged is not True:
        raise ValidationError("Reading the firewall state needs sudo")


def require_no_pending_guard(fw: FirewallFacts) -> None:
    """Refuse un plan tant qu'une garde SSH attend : son instantané est la
    seule base saine, un nouvel instantané capturerait l'état non
    confirmé."""
    if fw.rollback_armed is True:
        raise ValidationError(
            "An SSH guard rollback is pending: wait for it or roll back now"
        )


def closed_ports(fw: FirewallFacts) -> List[int]:
    """Les ports refusés par nos règles « odoo-closed » ENREGISTRÉES, quand
    l'outil du fichier d'état filtre en ce moment ; sinon []."""
    state = fw.state or {}
    backend = state.get("backend")
    if not backend or is_active(fw, backend) is not True:
        return []
    ports = set()
    for item in state.get("rules") or []:
        if isinstance(item, dict) and item.get("role") == "odoo-closed":
            try:
                ports.add(int(item.get("port")))
            except (TypeError, ValueError):
                continue
    return sorted(ports)


def foreign_ssh_open(
    fw: FirewallFacts, backend: str, ssh: List[int]
) -> Optional[bool]:
    """Une règle qui n'est PAS à nous ouvre-t-elle chaque port SSH à tous ?

    ufw : une ligne étrangère allow ou limit, tcp ou tout proto, sans
    source, par port ; ou le profil d'application OpenSSH pour 22. None
    quand les règles ufw n'ont pas pu être lues. firewalld : le service
    ssh de la zone par défaut pour 22, ou « p/tcp » dans ses ports.
    nftables : True, notre table porte le seul refus par défaut et son
    retrait rouvre tout.
    """
    if backend == "ufw":
        if fw.privileged is not True:
            return None
        lines = [
            line
            for line in parse_ufw_added("\n".join(fw.ufw_added))
            if not line.ours() and line.action in ("allow", "limit")
        ]

        def covered(port: int) -> bool:
            for line in lines:
                if line.app == "OpenSSH" and port == 22:
                    return True
                key = line.key
                if (
                    key
                    and key[0] in ("tcp", "any")
                    and key[1:]
                    == (
                        port,
                        None,
                    )
                ):
                    return True
            return False

        return all(covered(p) for p in ssh)
    if backend == "firewalld":
        services = set(fw.firewalld_zone_services)
        ports = set(fw.firewalld_zone_ports)
        return all(
            (p == 22 and "ssh" in services) or ("%d/tcp" % p) in ports
            for p in ssh
        )
    if backend == "nftables":
        return True
    return None


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
def _bool(value, default: bool) -> bool:
    if value is None:
        return default
    return bool(value)


@dataclass
class FirewallConfig:
    """Ce que l'opérateur demande au pare-feu.

    `ssh_allow` vide : SSH ouvert à tous (la restriction est désactivée
    par défaut). `web` None : 80/443 ouverts quand il le faut (voir
    build_rules). `guard_minutes` None : guard_delay choisit. `forget` :
    chemins de workspaces dont les ports fermés ne sont plus reportés
    (voir carried_closed), même quand la recherche ne les voit pas.
    """

    backend: str = "auto"
    install: bool = True
    ssh_ports: List[int] = field(default_factory=list)
    ssh_allow: List[str] = field(default_factory=list)
    web: Optional[bool] = None
    close_odoo_ports: bool = True
    allow_direct_odoo: bool = True
    docker_bind_loopback: bool = True
    ssh_guard: bool = True
    guard_minutes: Optional[int] = None
    forget: List[str] = field(default_factory=list)

    def validate(self) -> "FirewallConfig":
        """Rend self, normalisé sur place ; lève ValidationError.

        Les réseaux de `ssh_allow` passent par check_cidr puis sont
        fusionnés par famille (un réseau contenu dans un autre
        disparaît), IPv4 d'abord : les ensembles nftables n'admettent
        aucun chevauchement.
        """
        if self.backend not in BACKEND_CHOICES:
            raise ValidationError(
                "Unknown firewall backend: {backend}", backend=self.backend
            )
        ports = []
        for port in self.ssh_ports or []:
            if isinstance(port, bool) or not is_valid_port(port):
                raise ValidationError(
                    "Invalid port for {role}: {port}", role="ssh", port=port
                )
            if int(port) not in ports:
                ports.append(int(port))
        self.ssh_ports = sorted(ports)
        nets = [
            ipaddress.ip_network(check_cidr(v)) for v in self.ssh_allow or []
        ]
        v4 = ipaddress.collapse_addresses(n for n in nets if n.version == 4)
        v6 = ipaddress.collapse_addresses(n for n in nets if n.version == 6)
        self.ssh_allow = [str(n) for n in list(v4) + list(v6)]
        if self.guard_minutes is not None:
            value = self.guard_minutes
            try:
                minutes = int(str(value).strip())
            except (TypeError, ValueError):
                minutes = None
            if (
                isinstance(value, bool)
                or minutes is None
                or not GUARD_MIN <= minutes <= GUARD_MAX
            ):
                raise ValidationError(
                    "Invalid guard delay: {value} minutes (2 to 60)",
                    value=value,
                )
            self.guard_minutes = minutes
        forget: List[str] = []
        for path in self.forget or []:
            path = check_workspace_path(path)
            if path not in forget:
                forget.append(path)
        self.forget = forget
        return self

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "FirewallConfig":
        """Un FirewallConfig lu d'un dict JSON ; clés inconnues ignorées."""
        data = data or {}
        cfg = cls()
        if "backend" in data:
            cfg.backend = str(data["backend"] or "auto")
        for name in (
            "install",
            "close_odoo_ports",
            "allow_direct_odoo",
            "docker_bind_loopback",
            "ssh_guard",
        ):
            if name in data:
                setattr(cfg, name, _bool(data[name], getattr(cfg, name)))
        if "ssh_ports" in data:
            cfg.ssh_ports = list(data["ssh_ports"] or [])
        if "ssh_allow" in data:
            cfg.ssh_allow = [str(v) for v in data["ssh_allow"] or []]
        if "web" in data:
            cfg.web = None if data["web"] is None else bool(data["web"])
        if "guard_minutes" in data:
            cfg.guard_minutes = data["guard_minutes"]
        if "forget" in data:
            cfg.forget = [str(v) for v in data["forget"] or []]
        return cfg


# --------------------------------------------------------------------------- #
# Modèle des règles
# --------------------------------------------------------------------------- #
def is_loopback(address: Optional[str]) -> bool:
    """L'adresse est-elle de bouclage ? Une valeur qui n'est pas une
    adresse (nom d'hôte, « * ») rend False : inconnu vaut public."""
    if address is None:
        return False
    if str(address).strip().lower() == "localhost":
        return True
    ip = normalize_ip(address)
    if ip is None:
        return False
    return ipaddress.ip_address(ip).is_loopback


@dataclass(frozen=True)
class FirewallRule:
    """Une règle d'entrée ERPLibre.

    `source` est un CIDR normalisé, None pour « depuis partout ».
    """

    role: str
    action: str
    port: int
    proto: str = "tcp"
    source: Optional[str] = None

    def family(self) -> Optional[int]:
        if self.source is None:
            return None
        return ipaddress.ip_network(self.source, strict=False).version

    def key(self) -> Tuple[str, int, Optional[str]]:
        """(proto, port, source) : ce qu'ufw compare pour dire « même
        règle », sans l'action ni le commentaire."""
        return (self.proto, self.port, self.source)

    def comment(self) -> str:
        return "%s:%s:%s:%s/%d:%s" % (
            COMMENT_PREFIX,
            self.role,
            self.action,
            self.proto,
            self.port,
            self.source or "any",
        )

    def line(self) -> str:
        """La règle lisible, technique : non traduite."""
        return "%s %s/%d from %s (%s)" % (
            self.action,
            self.proto,
            self.port,
            self.source or "any",
            self.role,
        )

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "FirewallRule":
        return cls(
            role=str(data["role"]),
            action=str(data["action"]),
            port=int(data["port"]),
            proto=str(data.get("proto") or "tcp"),
            source=data.get("source") or None,
        )


def _port_list(ports) -> List[int]:
    if not ports:
        return []
    values = ports.values() if hasattr(ports, "values") else ports
    return [int(p) for p in values if p]


@dataclass
class WorkspaceExposure:
    """Ce que le pare-feu doit savoir d'un workspace.

    `ports` : ports de l'HÔTE (http, longpolling, xmlrpcs s'il est posé).
    `bind` : ERPLIBRE_BIND en docker, http_interface en git ; None veut
    dire toutes les adresses. `runtime` et `rootless` ne sont remplis
    qu'en docker.
    """

    path: str
    mode: str
    ports: List[int]
    behind_nginx: bool
    bind: Optional[str] = None
    runtime: Optional[str] = None
    rootless: Optional[bool] = None

    @classmethod
    def from_record(cls, record, facts=None) -> "WorkspaceExposure":
        """D'un WorkspaceRecord de la découverte.

        Derrière nginx seulement quand un de ses vhosts le mandate en
        boucle locale : un vhost vers une autre adresse au même numéro de
        port (une autre machine, l'adresse LAN de l'hôte) ne survit ni à
        la publication sur 127.0.0.1 ni à la fermeture des ports.
        """
        mode = getattr(record, "mode", None) or "unknown"
        ports = _port_list(getattr(record, "ports", None))
        return cls(
            path=record.path,
            mode=mode,
            ports=ports,
            behind_nginx=_loopback_vhost(
                getattr(record, "nginx", None), ports
            ),
            bind=getattr(record, "bind", None),
            **_engine(mode, facts),
        )

    @classmethod
    def from_config(cls, cfg, facts=None) -> "WorkspaceExposure":
        """D'un DeployConfig (workspace, mode, ports, nginx, bind)."""
        mode = getattr(cfg, "mode", None) or "unknown"
        return cls(
            path=cfg.workspace,
            mode=mode,
            ports=_port_list(getattr(cfg, "ports", None)),
            behind_nginx=bool(getattr(cfg, "nginx", None)),
            bind=getattr(cfg, "bind", None),
            **_engine(mode, facts),
        )

    def public(self) -> bool:
        return not is_loopback(self.bind)

    def bypasses_firewall(self) -> bool:
        """Le moteur publie-t-il ses ports hors des règles INPUT ?

        Un rootless inconnu compte pour rootful : c'est la lecture prudente
        quand il s'agit d'avertir.
        """
        return self.mode == "docker" and self.rootless is not True


def _loopback_vhost(vhosts, ports: List[int]) -> bool:
    """Un des vhosts (VhostInfo.to_dict) mandate-t-il l'un de `ports` en
    boucle locale ? Un vhost sans `local_ports` (index plus ancien, ou
    valeur qui n'est pas un dict) compte, comme avant."""
    wanted = set(ports)
    for vhost in vhosts or []:
        local = vhost.get("local_ports") if isinstance(vhost, dict) else None
        if local is None or wanted.intersection(local):
            return True
    return False


def _engine(mode: str, facts) -> dict:
    if mode != "docker" or facts is None:
        return {}
    return {
        "runtime": getattr(facts, "container_runtime", None),
        "rootless": getattr(facts, "rootless", None),
    }


@dataclass
class RuleSet:
    """Les règles à appliquer, dans l'ordre de ROLES, puis par port et
    source.

    `closed_paths` : {chemin du workspace: ports Odoo refusés}, ceux des
    workspaces vus derrière nginx et ceux reportés d'un état précédent ;
    l'état enregistré le garde pour la prochaine application.
    """

    backend: str
    ssh_ports: List[int]
    rules: List[FirewallRule]
    web: bool
    closed_paths: Dict[str, List[int]] = field(default_factory=dict)

    def lines(self) -> List[str]:
        return [rule.line() for rule in self.rules]

    def to_dict(self) -> dict:
        return {
            "backend": self.backend,
            "ssh_ports": list(self.ssh_ports),
            "rules": [rule.to_dict() for rule in self.rules],
            "web": self.web,
            "closed_paths": {
                path: list(ports)
                for path, ports in sorted(self.closed_paths.items())
            },
        }


def _norm_path(path) -> str:
    return posixpath.normpath(str(path)) if path else ""


def recorded_closed(state: Optional[dict]) -> Dict[str, List[int]]:
    """Les `closed_paths` d'un fichier d'état, assainis : chemin → ports
    valides triés ; une entrée illisible est sautée, un état sans la clé
    rend {}."""
    closed = (state or {}).get("closed_paths")
    if not isinstance(closed, dict):
        return {}
    result: Dict[str, List[int]] = {}
    for path, ports in closed.items():
        if not isinstance(path, str) or not path.startswith("/"):
            continue
        if not isinstance(ports, (list, tuple)):
            continue
        valid = sorted(
            {
                int(p)
                for p in ports
                if not isinstance(p, bool) and is_valid_port(p)
            }
        )
        if valid:
            result[_norm_path(path)] = valid
    return result


def carried_closed(
    state: Optional[dict],
    workspaces: List["WorkspaceExposure"],
    forget: Iterable[str] = (),
    keep_open: Iterable[int] = (),
) -> Tuple[Dict[str, List[int]], List[Message]]:
    """({chemin: ports}, avertissements) des refus Odoo à garder pour les
    workspaces que cette recherche ne voit pas.

    Pris dans `state["closed_paths"]` (chemin ENREGISTRÉ, jamais un nom
    recalculé) ; un chemin vu (`ws.path`) ou oublié (`forget`) n'est pas
    reporté, ni un port qu'un workspace vu déclare (ses propres règles
    décident) ou que `keep_open` garde ouvert (SSH, 80/443). Fermer reste
    le défaut sûr : un report ne fait que maintenir un refus déjà posé.
    Chaque chemin reporté vaut un avertissement qui porte `path`.
    """
    seen = {_norm_path(ws.path) for ws in workspaces or []}
    seen_ports = {int(p) for ws in workspaces or [] for p in ws.ports}
    forgotten = {_norm_path(p) for p in forget or () if p}
    kept_open = {int(p) for p in keep_open or ()}
    carried: Dict[str, List[int]] = {}
    warnings: List[Message] = []
    for path, ports in sorted(recorded_closed(state).items()):
        if path in seen or path in forgotten:
            continue
        ports = [p for p in ports if p not in seen_ports | kept_open]
        if not ports:
            continue
        carried[path] = ports
        warnings.append(
            Message(
                "Odoo ports {ports} stay closed for {path}, which this"
                " search does not see",
                {"ports": ", ".join(str(p) for p in ports), "path": path},
            )
        )
    return carried, warnings


def _rule_order(rule: FirewallRule):
    # Sans source d'abord, puis IPv4 avant IPv6, puis par réseau : deux
    # réseaux de familles différentes ne se comparent pas entre eux.
    if rule.source is None:
        source = (0, 0, 0, 0)
    else:
        net = ipaddress.ip_network(rule.source, strict=False)
        source = (1, net.version, int(net.network_address), net.prefixlen)
    return (
        ROLES.index(rule.role) if rule.role in ROLES else len(ROLES),
        rule.port,
        source,
        rule.proto,
        rule.action,
    )


def build_rules(
    cfg: FirewallConfig,
    fw: FirewallFacts,
    backend: str,
    workspaces: List[WorkspaceExposure],
    ssh: List[int],
    carried: Optional[Dict[str, List[int]]] = None,
) -> Tuple[RuleSet, List[Message]]:
    """(règles, avertissements) pour `backend`.

    - odoo-closed : refus de chaque port d'un workspace derrière nginx
      (close_odoo_ports), et de chaque port de `carried` (carried_closed :
      workspaces qu'une recherche plus étroite ne voit pas) ;
    - ssh : chaque port SSH, depuis chaque réseau de ssh_allow ou de
      partout ; ssh-deny : refus de ces ports, seulement avec ssh_allow
      (une règle étrangère qui ouvre SSH passe après) ;
    - web : 80 et 443, quand cfg.web est vrai, ou quand il est None et
      qu'un workspace est derrière nginx ou que quelque chose écoute déjà
      sur 80/443 hors bouclage ;
    - odoo-direct : les ports d'un workspace sans nginx qui écoute hors
      bouclage (allow_direct_odoo).

    Les avertissements disent ce que le refus par défaut fermera, ce
    qu'il ne filtre pas (moteur rootful, y compris un Docker derrière
    nginx laissé hors bouclage quand docker_bind_loopback est faux), et
    les pièges propres à l'outil.
    """
    rules: List[FirewallRule] = []
    warnings: List[Message] = []

    def add(rule: FirewallRule) -> None:
        if rule not in rules:
            rules.append(rule)

    closed_paths: Dict[str, List[int]] = {}
    if cfg.close_odoo_ports:
        for ws in workspaces:
            if ws.behind_nginx:
                for port in ws.ports:
                    add(FirewallRule("odoo-closed", "deny", port))
                if ws.ports:
                    path = _norm_path(ws.path)
                    closed_paths[path] = sorted(
                        set(closed_paths.get(path, [])) | set(ws.ports)
                    )
        for path, ports in sorted((carried or {}).items()):
            for port in ports:
                add(FirewallRule("odoo-closed", "deny", int(port)))
            closed_paths.setdefault(path, sorted(int(p) for p in ports))
    sources = list(cfg.ssh_allow) or [None]
    for port in ssh:
        for source in sources:
            add(FirewallRule("ssh", "allow", port, source=source))
    if cfg.ssh_allow:
        for port in ssh:
            add(FirewallRule("ssh-deny", "deny", port))
    if cfg.web is None:
        web = any(ws.behind_nginx for ws in workspaces) or any(
            port in WEB_PORTS and not is_loopback(address)
            for address, port in fw.listen
        )
    else:
        web = bool(cfg.web)
    if web:
        for port in WEB_PORTS:
            add(FirewallRule("web", "allow", port))
    for ws in workspaces:
        if ws.behind_nginx and not cfg.docker_bind_loopback:
            # Laissé hors bouclage : le refus « odoo-closed » ne l'atteint
            # pas, la publication passe avant INPUT.
            if ws.public() and ws.bypasses_firewall():
                for port in ws.ports:
                    warnings.append(_publish_warning(ws, port))
            continue
        if ws.behind_nginx or not ws.public():
            continue
        if cfg.allow_direct_odoo:
            for port in ws.ports:
                add(FirewallRule("odoo-direct", "allow", port))
                warnings.append(
                    Message(
                        "Odoo port {port} of {path} is opened directly (no"
                        " nginx in front)",
                        {"port": port, "path": ws.path},
                    )
                )
        if ws.mode == "docker" and ws.bypasses_firewall():
            for port in ws.ports:
                warnings.append(_publish_warning(ws, port))
    rules.sort(key=_rule_order)

    allowed = {r.port for r in rules if r.action == "allow"}
    bypass = {
        p for ws in workspaces if ws.bypasses_firewall() for p in ws.ports
    }
    seen = set()
    for address, port in fw.listen:
        if is_loopback(address) or port in allowed or port in bypass:
            continue
        if port in seen:
            continue
        seen.add(port)
        warnings.append(
            Message(
                "Port {port} listens on {address} and will be closed by the"
                " firewall",
                {"port": port, "address": address},
            )
        )
    seen = set()
    for address, port in fw.udp_listen:
        if is_loopback(address) or port in UDP_CLIENT_PORTS or port in seen:
            continue
        seen.add(port)
        warnings.append(
            Message(
                "UDP port {port} listens on {address} and will be closed by"
                " the firewall",
                {"port": port, "address": address},
            )
        )
    for iface in fw.bridges:
        if iface.startswith(BRIDGE_PREFIXES):
            warnings.append(
                Message(
                    "Traffic from the local bridge {iface} to this host will"
                    " be dropped (VMs/containers using host services)",
                    {"iface": iface},
                )
            )
    if backend == "ufw":
        if is_active(fw, "ufw") is not True and any(
            not iface.startswith(("docker", "br-")) for iface in fw.bridges
        ):
            warnings.append(
                Message(
                    "ufw sets the FORWARD policy to DROP: LXD/libvirt guests"
                    " may lose their network"
                )
            )
        if fw.ufw_ipv6 is False:
            warnings.append(
                Message("ufw does not filter IPv6 on this host (IPV6=no)")
            )
    if backend == "firewalld":
        target = (fw.firewalld_zone_target or "").upper()
        if target == "ACCEPT":
            warnings.append(
                Message(
                    "The default zone {zone} accepts all traffic: the"
                    " firewall closes nothing",
                    {"zone": fw.firewalld_zone or ""},
                )
            )
        if fw.firewalld_runtime_differs is True:
            warnings.append(
                Message(
                    "firewalld runtime rules differ from the permanent ones:"
                    " a reload drops them"
                )
            )
    if cfg.ssh_allow:
        warnings.append(
            Message(
                "SSH access is restricted to {sources}: check that every"
                " address you connect from is listed",
                {"sources": ", ".join(cfg.ssh_allow)},
            )
        )
        if backend == "ufw":
            warnings.extend(_foreign_ssh_warnings(fw, rules, ssh))
    ruleset = RuleSet(backend, list(ssh), rules, web, closed_paths)
    return ruleset, warnings


def _publish_warning(ws: WorkspaceExposure, port: int) -> Message:
    address = ws.bind or "0.0.0.0"
    if ws.runtime == "podman":
        return Message(
            "Podman publishes port {port} of {path} on {address}: the"
            " firewall does not filter it",
            {"port": port, "path": ws.path, "address": address},
        )
    return Message(
        "Docker publishes port {port} of {path} on {address}: the firewall"
        " does not filter it (DOCKER-USER chain)",
        {"port": port, "path": ws.path, "address": address},
    )


def _foreign_ssh_warnings(
    fw: FirewallFacts, rules: List[FirewallRule], ssh: List[int]
) -> List[Message]:
    # Une ligne étrangère qui ouvre un port SSH sans être équivalente à
    # l'une des nôtres (proto any, profil d'application, autre source) :
    # nos règles passent avant elle et la restreignent.
    keys = {rule.key() for rule in rules}
    found = []
    for line in parse_ufw_added("\n".join(fw.ufw_added)):
        if line.ours() or line.action not in ("allow", "limit"):
            continue
        opens = (line.app == "OpenSSH" and 22 in ssh) or (
            line.key is not None
            and line.key[1] in ssh
            and line.key[0] in ("tcp", "any")
            and line.key not in keys
        )
        if opens:
            found.append(
                Message(
                    "A rule that is not ours also opens SSH: {rule} (the"
                    " ERPLibre rules come first and restrict it)",
                    {"rule": "ufw " + line.spec},
                )
            )
    return found


def _allowed(address: str, networks: List[str]) -> bool:
    ip = ipaddress.ip_address(address)
    return any(
        ip in ipaddress.ip_network(net, strict=False) for net in networks
    )


def check_lockout(
    cfg: FirewallConfig, fw: FirewallFacts, mode: str, backend: str
) -> None:
    """Refuse une restriction SSH qui exclurait l'opérateur.

    L'adresse du client SSH est normalisée (IPv4 encapsulée, zone,
    crochets). Inconnue sur une cible SSH : refus, la restriction ne se
    vérifie pas. Inconnue en local avec des sessions ouvertes à distance
    (`who`) : l'opérateur est l'une d'elles, chacune doit être dans la
    liste. Hors de chaque réseau autorisé : refus. ufw sans IPv6
    (IPV6=no) ne peut pas appliquer une source IPv6 : refus.
    """
    if cfg.ssh_allow:
        client = normalize_ip(fw.ssh_client)
        if client is None:
            if mode == "ssh":
                raise ValidationError(
                    "Your SSH address is unknown: the SSH restriction cannot"
                    " be checked"
                )
            outside = [
                ip for ip in fw.ssh_logins if not _allowed(ip, cfg.ssh_allow)
            ]
            if outside:
                raise ValidationError(
                    "SSH sessions from {ips} are open and not in the allowed"
                    " list: the firewall could lock them out",
                    ips=", ".join(outside),
                )
        else:
            ip = ipaddress.ip_address(client)
            inside = any(
                ip in ipaddress.ip_network(net, strict=False)
                for net in cfg.ssh_allow
            )
            if not inside:
                raise ValidationError(
                    "Your SSH address {ip} is not in the allowed list: the"
                    " firewall would lock you out",
                    ip=client,
                )
    if backend == "ufw" and fw.ufw_ipv6 is False:
        for source in cfg.ssh_allow:
            if ipaddress.ip_network(source, strict=False).version == 6:
                raise ValidationError(
                    "ufw does not filter IPv6 on this host (IPV6=no):"
                    " remove {source}",
                    source=source,
                )


def docker_bind_targets(
    workspaces: List[WorkspaceExposure],
) -> List[WorkspaceExposure]:
    """Les workspaces docker derrière nginx publiés hors bouclage, dans
    l'ordre donné : ceux que ERPLIBRE_BIND=127.0.0.1 referme."""
    return [
        ws
        for ws in workspaces
        if ws.mode == "docker" and ws.behind_nginx and ws.public()
    ]


# --------------------------------------------------------------------------- #
# ufw
# --------------------------------------------------------------------------- #
def ufw_rule_argv(rule: FirewallRule) -> List[str]:
    """L'argv (sudo) qui insère `rule` en tête des règles ufw."""
    return [
        "ufw",
        "prepend",
        rule.action,
        "proto",
        rule.proto,
        "from",
        rule.source or "any",
        "to",
        "any",
        "port",
        str(rule.port),
        "comment",
        rule.comment(),
    ]


@dataclass(frozen=True)
class UfwLine:
    """Une ligne de `ufw show added`, à nous ou non.

    `spec` : la ligne sans « ufw » de tête ni « comment '…' » final.
    `key` : (proto, port, source) d'une règle d'entrée simple sur un port,
    None pour toute autre forme (profil d'application, sortie, interface,
    destination, plage ou liste de ports) : une telle ligne n'est jamais
    rapprochée d'une des nôtres.
    """

    spec: str
    comment: Optional[str]
    action: Optional[str]
    key: Optional[Tuple[str, int, Optional[str]]]
    app: Optional[str] = None

    def ours(self) -> bool:
        return bool(self.comment) and self.comment.startswith(
            COMMENT_PREFIX + ":"
        )


_UFW_COMMENT = re.compile(r"^(?P<spec>.*?)\s+comment\s+'(?P<c>[^']*)'\s*$")
_UFW_SIMPLE_PORT = re.compile(r"^(\d+)(?:/(tcp|udp))?$")
_UFW_ACTIONS = ("allow", "deny", "reject", "limit")


def _ufw_key(
    rest: List[str],
) -> Tuple[Optional[Tuple[str, int, Optional[str]]], Optional[str]]:
    """(clé, application) des mots qui suivent l'action."""
    if rest and rest[0] == "in":
        rest = rest[1:]
    if not rest or "out" in rest or "on" in rest:
        return None, None
    if len(rest) == 1:
        match = _UFW_SIMPLE_PORT.match(rest[0])
        if match:
            port = int(match.group(1))
            if not is_valid_port(port):
                return None, None
            return (match.group(2) or "any", port, None), None
        if rest[0] in ("from", "to", "proto", "port", "log", "log-all"):
            return None, None
        return None, rest[0]
    proto = None
    source = None
    dest = None
    dport = None
    app = None
    last = None
    i = 0
    while i < len(rest):
        word = rest[i]
        if word not in ("proto", "from", "to", "port", "app"):
            return None, None
        if i + 1 >= len(rest):
            return None, None
        value = rest[i + 1]
        if word == "proto":
            proto = value
        elif word == "from":
            source, last = value, "from"
        elif word == "to":
            dest, last = value, "to"
        elif word == "app":
            if last != "to":
                return None, None
            app = value
        elif last != "to":
            # Un port de source : forme que nos règles n'emploient jamais.
            return None, None
        else:
            dport = value
        i += 2
    if app is not None:
        return None, app
    if dest not in (None, "any") or dport is None:
        return None, None
    if not dport.isdigit() or not is_valid_port(dport):
        return None, None
    if source in (None, "any"):
        src = None
    else:
        try:
            src = check_cidr(source)
        except ValidationError:
            return None, None
    return (proto or "any", int(dport), src), None


def parse_ufw_added(text: str) -> List[UfwLine]:
    """Chaque ligne de règle de `ufw show added`, à nous ou non.

    Les lignes qui ne commencent pas par « ufw » (titre, « (None) ») sont
    ignorées.
    """
    lines: List[UfwLine] = []
    for raw in (text or "").splitlines():
        raw = raw.strip()
        if not raw.startswith("ufw "):
            continue
        body = raw[4:].strip()
        comment = None
        match = _UFW_COMMENT.match(body)
        if match:
            body = match.group("spec").strip()
            comment = match.group("c")
        try:
            words = shlex.split(body)
        except ValueError:
            words = body.split()
        action = words[0] if words and words[0] in _UFW_ACTIONS else None
        key, app = (None, None)
        if action:
            key, app = _ufw_key(words[1:])
        lines.append(UfwLine(body, comment, action, key, app))
    return lines


def ufw_partition(
    lines: List[UfwLine], rules: List[FirewallRule]
) -> Tuple[List[FirewallRule], List[UfwLine]]:
    """(règles à envoyer, lignes étrangères gardées à leur place).

    Une règle voulue dont la clé égale celle d'une ligne ÉTRANGÈRE : même
    action, elle n'est pas envoyée et la ligne est gardée ; autre action,
    ValidationError. ufw rapproche deux règles sans regarder l'action ni le
    commentaire : envoyer la nôtre renommerait la règle étrangère, ou en
    changerait l'action sur place.

    L'ordre final se raisonne ensuite : les règles envoyées passent toutes
    en tête, une ligne gardée reste sous elles. Une règle envoyée qui suit,
    dans `rules`, celle qu'une ligne gardée remplace, et qui en contredit
    l'action sur des paquets communs (_shadows), passerait donc AVANT elle
    et l'annulerait — un accès SSH restreint de l'administrateur sous
    notre refus SSH ferme le réseau autorisé : ValidationError.
    """
    foreign = [line for line in lines if not line.ours() and line.key]
    send: List[FirewallRule] = []
    kept: List[UfwLine] = []
    replaced: List[Tuple[int, UfwLine]] = []
    for index, rule in enumerate(rules):
        match = next((ln for ln in foreign if ln.key == rule.key()), None)
        if match is None:
            send.append(rule)
            continue
        if match.action != rule.action:
            raise ValidationError(
                "A rule that is not ours conflicts with an ERPLibre rule:"
                " {rule} (delete it by hand first)",
                rule="ufw " + match.spec,
            )
        replaced.append((index, match))
        if match not in kept:
            kept.append(match)
    for index, match in replaced:
        for later in rules[index + 1 :]:
            if later in send and _shadows(later, rules[index]):
                raise ValidationError(
                    "A rule that is not ours, {rule}, would come after the"
                    " ERPLibre rule {ours} and lose its effect: delete it"
                    " by hand first, ERPLibre adds it in the right place",
                    rule="ufw " + match.spec,
                    ours=" ".join(ufw_rule_argv(later)[2:-2]),
                )
    return send, kept


def _shadows(first: FirewallRule, second: FirewallRule) -> bool:
    """`first`, placée avant `second`, en décide-t-elle des paquets ?
    Oui quand l'action diffère et qu'un paquet peut répondre aux deux :
    même port, protocole commun, sources qui se recouvrent (None : toute
    source)."""
    if first.action == second.action or first.port != second.port:
        return False
    if "any" not in (first.proto, second.proto):
        if first.proto != second.proto:
            return False
    if first.source is None or second.source is None:
        return True
    a = ipaddress.ip_network(first.source, strict=False)
    b = ipaddress.ip_network(second.source, strict=False)
    return a.version == b.version and a.overlaps(b)


def ufw_sync_commands(
    added_text: str, rules: List[FirewallRule]
) -> Tuple[List[List[str]], List[str]]:
    """(argv à lancer sous sudo, specs des lignes étrangères gardées).

    Rien à lancer quand nos commentaires, dans l'ordre et sans doublon,
    sont exactement ceux des règles à envoyer, dans l'ordre d'affichage
    d'ufw : `ufw show added` liste les règles IPv4 et doubles, puis celles
    qui n'existent qu'en IPv6 (source IPv6). Sinon chacune de nos lignes
    est supprimée, puis chaque règle à envoyer est insérée en tête dans
    l'ordre INVERSE : l'ordre final est celui de `rules`. `rules` vide (un
    retrait) : seulement les suppressions. Une ligne étrangère n'est
    jamais supprimée.
    """
    lines = parse_ufw_added(added_text)
    send, kept = ufw_partition(lines, rules)
    ours = [line for line in lines if line.ours()]
    current: List[str] = []
    for line in ours:
        if line.comment not in current:
            current.append(line.comment)
    shown = [r for r in send if r.family() != 6]
    shown += [r for r in send if r.family() == 6]
    if current == [rule.comment() for rule in shown]:
        return [], [line.spec for line in kept]
    commands: List[List[str]] = []
    done = set()
    for line in ours:
        if line.spec in done:
            continue
        done.add(line.spec)
        try:
            words = shlex.split(line.spec)
        except ValueError:
            words = line.spec.split()
        commands.append(["ufw", "--force", "delete"] + words)
    for rule in reversed(send):
        commands.append(ufw_rule_argv(rule))
    return commands, [line.spec for line in kept]


# --------------------------------------------------------------------------- #
# firewalld
# --------------------------------------------------------------------------- #
def _xml_port(port: int, proto: str) -> str:
    return "<port port=%s protocol=%s/>" % (
        quoteattr(str(port)),
        quoteattr(proto),
    )


def render_firewalld_policy(ruleset: RuleSet) -> str:
    """Le XML de la policy `erplibre` : de toute zone vers l'hôte.

    Priorité -100 : évaluée avant toute zone ; cible CONTINUE : un paquet
    qu'elle ne décide pas poursuit vers la zone. Les règles riches de
    priorité négative passent avant les ports ouverts de la policy : les
    sources SSH acceptées (-30), puis le refus SSH (-20), puis les ports
    Odoo fermés (-10). SSH sans restriction, web et Odoo direct sont des
    ports ouverts. Même entrée, même texte.
    """
    body = [
        '<?xml version="1.0" encoding="utf-8"?>',
        "<!-- %s -->" % MANAGED_HEADER,
        '<policy target="CONTINUE" priority="-100">',
        "  <short>%s</short>" % escape(FIREWALLD_POLICY),
        "  <description>%s</description>" % escape(MANAGED_HEADER),
        '  <ingress-zone name="ANY"/>',
        '  <egress-zone name="HOST"/>',
    ]
    for rule in ruleset.rules:
        if rule.action == "allow" and rule.source is None:
            body.append("  " + _xml_port(rule.port, rule.proto))
    rich = []
    for rule in ruleset.rules:
        port = _xml_port(rule.port, rule.proto)
        if rule.action == "allow" and rule.source is not None:
            family = "ipv%d" % rule.family()
            rich.append(
                (
                    -30,
                    '  <rule priority="-30" family=%s>'
                    "<source address=%s/>%s<accept/></rule>"
                    % (quoteattr(family), quoteattr(rule.source), port),
                )
            )
        elif rule.role == "ssh-deny":
            rich.append(
                (-20, '  <rule priority="-20">%s<reject/></rule>' % port)
            )
        elif rule.action == "deny":
            rich.append(
                (-10, '  <rule priority="-10">%s<reject/></rule>' % port)
            )
    # Tri stable : par priorité, puis dans l'ordre des règles.
    body += [text for _priority, text in sorted(rich, key=lambda x: x[0])]
    body.append("</policy>")
    return "\n".join(body) + "\n"


def unchanged_argv(content: str, path: str) -> List[str]:
    """argv d'un skip_if (sudo) : code 0 quand `path` porte exactement
    `content`. Le contenu passe en argument positionnel, jamais dans le
    texte du script."""
    return [
        "sh",
        "-c",
        'printf %s "$1" | cmp -s - "$2"',
        "sh",
        content,
        path,
    ]


# --------------------------------------------------------------------------- #
# nftables
# --------------------------------------------------------------------------- #
def render_nftables(ruleset: RuleSet) -> str:
    """Le fichier de la table `inet erplibre`.

    « table / delete table / table { … } » remplace la table d'un bloc
    (création à vide pour que la suppression réussisse toujours). La
    chaîne input a la politique drop : un drop dans une chaîne de base est
    définitif, quelle que soit la table qui accepte ailleurs. Les
    ensembles de sources SSH n'existent que s'ils servent ; leurs éléments
    sont déjà fusionnés par FirewallConfig.validate. Le refus SSH explicite
    n'est pas rendu : la politique drop le fait. Les règles suivent
    l'ordre de `ruleset.rules`, donc celui de ROLES.
    """
    v4: List[str] = []
    v6: List[str] = []
    for rule in ruleset.rules:
        if rule.role == "ssh" and rule.source:
            target = v4 if rule.family() == 4 else v6
            if rule.source not in target:
                target.append(rule.source)
    lines = [
        "#!/usr/sbin/nft -f",
        "# " + MANAGED_HEADER,
        "table inet %s" % NFT_TABLE,
        "delete table inet %s" % NFT_TABLE,
        "table inet %s {" % NFT_TABLE,
    ]
    for name, kind, elements in (
        ("ssh_allow_v4", "ipv4_addr", v4),
        ("ssh_allow_v6", "ipv6_addr", v6),
    ):
        if elements:
            lines += [
                "\tset %s {" % name,
                "\t\ttype %s" % kind,
                "\t\tflags interval",
                "\t\telements = { %s }" % ", ".join(elements),
                "\t}",
            ]
    lines += [
        "\tchain input {",
        "\t\ttype filter hook input priority filter; policy drop;",
        '\t\tiif "lo" accept',
        "\t\tct state established,related accept",
        "\t\tct state invalid drop",
        "\t\tmeta l4proto { icmp, ipv6-icmp } accept",
        "\t\tudp dport 546 ip6 saddr fe80::/10 accept",
    ]
    done = set()
    for rule in ruleset.rules:
        head = "\t\t%s dport %d" % (rule.proto, rule.port)
        if rule.role == "odoo-closed":
            lines.append(head + " drop")
        elif rule.role == "ssh" and rule.source is None:
            lines.append(head + " accept")
        elif rule.role == "ssh" and (rule.proto, rule.port) not in done:
            # Une ligne par port et par famille, qui vise l'ensemble.
            done.add((rule.proto, rule.port))
            if v4:
                lines.append(head + " ip saddr @ssh_allow_v4 accept")
            if v6:
                lines.append(head + " ip6 saddr @ssh_allow_v6 accept")
        elif rule.role == "web" and "web" not in done:
            done.add("web")
            ports = ", ".join(
                str(r.port) for r in ruleset.rules if r.role == "web"
            )
            lines.append("\t\ttcp dport { %s } accept" % ports)
        elif rule.role == "odoo-direct":
            lines.append(head + " accept")
    lines += ["\t}", "}"]
    return "\n".join(lines) + "\n"


def render_nft_unit(nft_path: str) -> str:
    """L'unité qui charge la table au démarrage.

    L'ordre est celui de l'unité nftables des distributions : chargée
    avant network-pre.target, sans dépendances par défaut (pas de cycle).
    `systemctl reload nftables` lance `flush ruleset` sur Debian et Arch :
    ReloadPropagatedFrom recharge alors notre table aussi.
    """
    return "\n".join(
        [
            "# " + MANAGED_HEADER,
            "[Unit]",
            "Description=ERPLibre firewall (table inet %s)" % NFT_TABLE,
            "DefaultDependencies=no",
            "Wants=network-pre.target",
            "Before=network-pre.target shutdown.target",
            "Conflicts=shutdown.target",
            "After=nftables.service",
            "PartOf=nftables.service",
            "ReloadPropagatedFrom=nftables.service",
            "",
            "[Service]",
            "Type=oneshot",
            "RemainAfterExit=yes",
            "ExecStart=%s -f %s" % (nft_path, NFT_FILE),
            "ExecReload=%s -f %s" % (nft_path, NFT_FILE),
            "ExecStop=%s delete table inet %s" % (nft_path, NFT_TABLE),
            "",
            "[Install]",
            "WantedBy=multi-user.target",
            "",
        ]
    )


# --------------------------------------------------------------------------- #
# Garde SSH, état, affichage
# --------------------------------------------------------------------------- #
def _script_head() -> List[str]:
    return [
        "#!/bin/sh",
        "# " + MANAGED_HEADER,
        "PATH=%s; export PATH" % _ROOT_PATH,
        "D=%s" % SNAPSHOT_DIR,
        'has() { command -v "$1" >/dev/null 2>&1; }',
    ]


def render_snapshot_script(backend: str) -> str:
    """Le script (root) qui photographie l'outil avant tout changement.

    Il vide SNAPSHOT_DIR (un ancien `fired` part avec), copie les fichiers
    de l'outil qui existent, puis écrit `active` (1 : l'outil filtrait, 0
    sinon ou absent) et, pour nftables, `enabled` (notre unité activée au
    démarrage). Une copie qui échoue arrête le script en erreur : le plan
    s'arrête avant l'armement. Il n'écrit jamais `pending`.
    """
    lines = _script_head() + [
        'rm -rf "$D"',
        'mkdir -p "$(dirname "$D")" || exit 1',
        'mkdir -m 0700 "$D" || exit 1',
    ]
    if backend == "ufw":
        for path, name in _UFW_FILES:
            lines.append(
                'if [ -e %s ]; then cp -p %s "$D/%s" || exit 1; fi'
                % (path, path, name)
            )
        lines.append(
            "if has ufw && ufw status 2>/dev/null"
            " | grep -q '^Status: active'; then a=1; else a=0; fi"
        )
    elif backend == "firewalld":
        lines.append(
            'if [ -e %s ]; then cp -p %s "$D/%s" || exit 1; fi'
            % (FIREWALLD_POLICY_PATH, FIREWALLD_POLICY_PATH, _FIREWALLD_COPY)
        )
        lines.append(
            'if has firewall-cmd && [ "$(firewall-cmd --state 2>&1)"'
            " = running ]; then a=1; else a=0; fi"
        )
    elif backend == "nftables":
        lines.append(
            'if [ -e %s ]; then cp -p %s "$D/%s" || exit 1; fi'
            % (NFT_FILE, NFT_FILE, _NFT_COPY)
        )
        lines.append(
            "if has nft && nft list table inet %s >/dev/null 2>&1;"
            " then a=1; else a=0; fi" % NFT_TABLE
        )
        lines.append(
            'if [ "$(systemctl is-enabled %s 2>/dev/null)" = enabled ];'
            " then e=1; else e=0; fi" % NFT_UNIT
        )
        lines.append('echo "$e" > "$D/enabled" || exit 1')
    else:
        lines.append("a=0")
    lines.append('echo "$a" > "$D/active" || exit 1')
    lines.append("exit 0")
    return "\n".join(lines) + "\n"


def render_rollback_script(backend: str) -> str:
    """Le script (root) qui remet l'outil dans l'état de l'instantané.

    Lancé par le minuteur, par une étape `fw-guard-fire-*` ou par l'unité
    de démarrage. Il se relance sous `flock GUARD_LOCK`, le verrou que
    prend aussi le désarmement : les deux ne se croisent jamais ; sans
    flock, ou si le verrou ne s'ouvre pas, il tourne sans lui plutôt que
    pas du tout. Avec GUARD_IF_PENDING (minuteur, unité de démarrage), il
    ne fait rien quand GUARD_PENDING a disparu : la garde a été désarmée
    pendant qu'il attendait le verrou. Il retire GUARD_PENDING en premier
    et pose GUARD_FIRED en dernier. Chaque commande finit par `|| true` :
    une remise en état ne s'arrête jamais à mi-chemin. Un outil absent
    (installé pendant la fenêtre, ou pas du tout) est sauté par
    `command -v`.

    ufw : fichiers restaurés, puis `ufw reload` s'il filtrait, sinon
    désactivé. firewalld : policy restaurée, ou retirée si elle n'existait
    pas ; rechargé s'il tournait, sinon arrêté et désactivé ; fail2ban
    redémarré (un rechargement perd ses bannissements). nftables : s'il
    filtrait et qu'une copie existe, le fichier est restauré et rechargé ;
    sinon la table est supprimée ; l'unité est désactivée si elle ne
    l'était pas.
    """
    lines = _script_head() + [
        'if [ -z "$ERPLIBRE_GUARD_LOCKED" ] && has flock; then',
        "  ERPLIBRE_GUARD_LOCKED=1; export ERPLIBRE_GUARD_LOCKED",
        '  mkdir -p -m 0700 "$D" 2>/dev/null',
        '  if flock %s /bin/sh "$0" "$@"; then exit 0; fi' % GUARD_LOCK,
        "fi",
        'if [ "$1" = %s ] && [ ! -e %s ]; then exit 0; fi'
        % (GUARD_IF_PENDING, GUARD_PENDING),
        "rm -f %s || true" % GUARD_PENDING,
        "a=0",
        'if [ -r "$D/active" ]; then a=$(cat "$D/active"); fi',
    ]
    if backend == "ufw":
        for path, name in _UFW_FILES:
            lines.append(
                'if [ -e "$D/%s" ]; then cp -p "$D/%s" %s || true; fi'
                % (name, name, path)
            )
        lines += [
            "if has ufw; then",
            '  if [ "$a" = 1 ]; then ufw reload || true',
            "  else ufw --force disable || true; fi",
            "fi",
        ]
    elif backend == "firewalld":
        lines += [
            'if [ -e "$D/%s" ]; then' % _FIREWALLD_COPY,
            '  cp -p "$D/%s" %s || true'
            % (_FIREWALLD_COPY, FIREWALLD_POLICY_PATH),
            "else",
            "  rm -f -- %s || true" % FIREWALLD_POLICY_PATH,
            "fi",
            'if [ "$a" = 1 ]; then',
            "  if has firewall-cmd; then firewall-cmd --reload || true; fi",
            "else",
            "  if has systemctl; then",
            "    systemctl disable --now firewalld || true",
            "  fi",
            "fi",
            "if has systemctl; then",
            "  systemctl try-restart fail2ban || true",
            "fi",
        ]
    elif backend == "nftables":
        lines += [
            'if [ "$a" = 1 ] && [ -e "$D/%s" ]; then' % _NFT_COPY,
            '  cp -p "$D/%s" %s || true' % (_NFT_COPY, NFT_FILE),
            "  if has nft; then nft -f %s || true; fi" % NFT_FILE,
            "else",
            "  if has nft; then nft delete table inet %s || true; fi"
            % NFT_TABLE,
            "fi",
            "e=1",
            'if [ -r "$D/enabled" ]; then e=$(cat "$D/enabled"); fi',
            'if [ "$e" = 0 ] && has systemctl; then',
            "  systemctl disable %s || true" % NFT_UNIT,
            "fi",
        ]
    lines += [
        'mkdir -p -m 0700 "$D" || true',
        "touch %s || true" % GUARD_FIRED,
        "exit 0",
    ]
    return "\n".join(lines) + "\n"


def render_guard_boot_unit() -> str:
    """L'unité persistante qui rejoue la remise en état au démarrage.

    Le minuteur transitoire meurt avec un redémarrage ; cette unité tourne
    au démarrage suivant tant que GUARD_PENDING existe, APRÈS les services
    des pare-feu : leurs commandes de rechargement ou d'arrêt ont besoin
    d'eux.
    """
    return "\n".join(
        [
            "# " + MANAGED_HEADER,
            "[Unit]",
            "Description=ERPLibre firewall rollback of an unconfirmed change",
            "ConditionPathExists=%s" % GUARD_PENDING,
            "RequiresMountsFor=%s" % SNAPSHOT_DIR,
            "After=ufw.service firewalld.service nftables.service %s"
            % NFT_UNIT,
            "",
            "[Service]",
            "Type=oneshot",
            "ExecStart=/bin/sh %s %s"
            % (ROLLBACK_SCRIPT_PATH, GUARD_IF_PENDING),
            "",
            "[Install]",
            "WantedBy=multi-user.target",
            "",
        ]
    )


def guard_reset_argv() -> List[str]:
    """Efface l'échec d'une garde passée, qui bloquerait `systemd-run`
    sous le même nom d'unité."""
    return [
        "systemctl",
        "reset-failed",
        GUARD_UNIT + ".timer",
        GUARD_UNIT + ".service",
    ]


def guard_arm_argv(minutes: int) -> List[str]:
    """Arme le minuteur, puis pose GUARD_PENDING s'il a été créé.

    Type=oneshot : `systemctl start` du service attend la fin de la
    remise en état (guard_fire_argv).
    """
    return [
        "sh",
        "-c",
        'systemd-run "$@" && touch ' + GUARD_PENDING,
        "sh",
        "--unit=" + GUARD_UNIT,
        "--description=ERPLibre firewall rollback",
        "--on-active=%d" % (int(minutes) * 60),
        "--timer-property=AccuracySec=1s",
        "--property=Type=oneshot",
        "/bin/sh",
        ROLLBACK_SCRIPT_PATH,
        GUARD_IF_PENDING,
    ]


def guard_fire_argv() -> List[str]:
    """La remise en état tout de suite, par le script lui-même.

    Pas par l'unité transitoire : une fois le minuteur échu, systemd
    décharge le minuteur et son service, et un `systemctl start` ne les
    trouve plus. Le minuteur est arrêté d'abord ; un service déjà lancé
    par lui attend sur le verrou, puis repasse le même instantané.
    """
    return [
        "sh",
        "-c",
        "systemctl stop %s.timer >/dev/null 2>&1; exec /bin/sh %s"
        % (GUARD_UNIT, ROLLBACK_SCRIPT_PATH),
    ]


def guard_check_argv() -> List[str]:
    """Code 0 tant que la garde est armée (GUARD_PENDING présent)."""
    return ["test", "-e", GUARD_PENDING]


def guard_disarm_argv() -> List[str]:
    """Arrête le minuteur et retire GUARD_PENDING ; code 1 quand
    GUARD_FIRED existe (le minuteur a tiré pendant une application lente) :
    l'appelant n'enregistre alors pas l'état.

    Le retrait et le test se font sous GUARD_LOCK : une remise en état
    déjà lancée par le minuteur finit avant eux (GUARD_FIRED posé, code
    1), et une remise en état qui attend le verrou trouve ensuite
    GUARD_PENDING absent et ne fait rien. Sans flock, sans verrou.
    """
    body = "rm -f %s; test ! -e %s" % (GUARD_PENDING, GUARD_FIRED)
    return [
        "sh",
        "-c",
        "systemctl stop %s.timer; c='%s'; if command -v flock >/dev/null"
        ' 2>&1; then flock %s sh -c "$c"; else sh -c "$c"; fi'
        % (GUARD_UNIT, body, GUARD_LOCK),
    ]


_SSH_REACHABLE = (
    "Permission denied",
    "Too many authentication failures",
    "Authentication failed",
    "Host key verification failed",
    "no matching host key",
)
_SSH_BLOCKED = (
    "timed out",
    "Connection refused",
    "No route to host",
    "Network is unreachable",
)


def classify_ssh_probe(rc: int, output: str) -> str:
    """Le verdict d'une connexion SSH neuve : ok, reachable, blocked,
    unknown.

    Une authentification refusée prouve que le port répond : « reachable »
    confirme autant que « ok ». Seuls ces deux verdicts confirment.
    """
    text = output or ""
    if rc == 0:
        return "ok"
    if rc == 255 and any(marker in text for marker in _SSH_REACHABLE):
        return "reachable"
    if rc == 124 or any(marker in text for marker in _SSH_BLOCKED):
        return "blocked"
    return "unknown"


def state_content(
    ruleset: RuleSet, fw: FirewallFacts, kept_foreign: List[str]
) -> str:
    """Le JSON de STATE_PATH. Sans horodatage : même entrée, même texte.

    `closed_paths` garde, par workspace, les ports Odoo refusés : la
    prochaine application les reporte pour un workspace qu'elle ne voit
    pas (carried_closed). Un lecteur tolère son absence (schéma 1).
    `enabled_by_us` reste vrai d'une application à l'autre, et devient
    vrai quand l'outil était vu inactif avant celle-ci, ou absent : le
    plan l'installe puis l'active. Un outil installé d'état inconnu
    (None) ne compte pas : on ne désactive jamais ce qu'on n'a pas vu
    désactivé. `previous_default_incoming` (ufw) garde la première valeur
    vue, avant que nous la passions à deny.
    """
    prev = fw.state if fw.state else None
    if prev is not None and prev.get("backend") != ruleset.backend:
        prev = None
    enabled_by_us = (
        bool(prev and prev.get("enabled_by_us"))
        or is_active(fw, ruleset.backend) is False
        or not installed(fw, ruleset.backend)
    )
    previous = prev.get("previous_default_incoming") if prev else None
    if previous is None and ruleset.backend == "ufw":
        previous = fw.ufw_default_incoming
    data = {
        "schema": 1,
        "backend": ruleset.backend,
        "ssh_ports": list(ruleset.ssh_ports),
        "rules": [rule.to_dict() for rule in ruleset.rules],
        "kept_foreign": list(kept_foreign),
        "enabled_by_us": enabled_by_us,
        "previous_default_incoming": previous,
        "closed_paths": {
            path: sorted(ports)
            for path, ports in sorted(ruleset.closed_paths.items())
        },
    }
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def parse_state(text: Optional[str]) -> Optional[dict]:
    """Le fichier d'état lu, ou None s'il est illisible ou d'un autre
    schéma."""
    if not text:
        return None
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("schema") != 1:
        return None
    return data


def state_rules(state: Optional[dict]) -> List[FirewallRule]:
    """Les règles d'un fichier d'état ; une entrée illisible est sautée."""
    rules = []
    for item in (state or {}).get("rules") or []:
        try:
            rules.append(FirewallRule.from_dict(item))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return rules


def shown_backend(fw: FirewallFacts) -> Optional[str]:
    """L'outil à décrire : celui du fichier d'état, sinon le premier qui
    filtre, sinon le premier installé ; None quand aucun n'est là."""
    backend = (fw.state or {}).get("backend")
    if backend in BACKENDS:
        return backend
    for name in BACKENDS:
        if is_active(fw, name) is True:
            return name
    for name in BACKENDS:
        if installed(fw, name):
            return name
    return None


def _our_rule_count(fw: FirewallFacts, backend: str) -> Optional[int]:
    if backend == "ufw":
        if fw.privileged is not True:
            return None
        comments = {
            line.comment
            for line in parse_ufw_added("\n".join(fw.ufw_added))
            if line.ours()
        }
        return len(comments)
    present = fw.firewalld_policy if backend == "firewalld" else fw.nft_table
    if present is None:
        return None
    if not present:
        return 0
    state = fw.state or {}
    if state.get("backend") != backend:
        return 0
    return len(state_rules(state))


def status_lines(fw: FirewallFacts) -> List[Message]:
    """L'état du pare-feu en messages non traduits."""
    backend = shown_backend(fw)
    if backend is None:
        return [Message("Firewall: none detected")]
    active = is_active(fw, backend)
    if active is True:
        lines = [Message("Firewall: {backend}, active", {"backend": backend})]
    elif active is False:
        lines = [
            Message("Firewall: {backend}, inactive", {"backend": backend})
        ]
    else:
        lines = [
            Message(
                "Firewall: {backend}, state unknown (needs sudo)",
                {"backend": backend},
            )
        ]
    count = _our_rule_count(fw, backend)
    if count is not None:
        lines.append(
            Message("ERPLibre firewall rules: {count}", {"count": count})
        )
    for path, ports in sorted(recorded_closed(fw.state).items()):
        lines.append(
            Message(
                "Odoo ports closed for {path}: {ports}",
                {"path": path, "ports": ", ".join(str(p) for p in ports)},
            )
        )
    if fw.rollback_armed is True:
        lines.append(Message("An SSH guard rollback is pending"))
    elif fw.guard_pending is True:
        lines.append(
            Message(
                "An unconfirmed firewall change will be rolled back at the"
                " next boot"
            )
        )
    if fw.guard_fired is True:
        lines.append(
            Message(
                "The SSH guard rolled the firewall back after the last change"
            )
        )
    return lines
